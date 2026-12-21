"""kitbag_docs.py (plugin): the document engine. One definition per kind (skills/bossy/assets/formats.json: kind -> definition); agents fill data,
the engine renders it (owner 2026-12-01: generic formats, continuous detail, skipped sections, append-only on a person's text).

  python -X utf8 kitlib/bossy/kitbag.py doc schema <kind> [--detail <0-100> | --level <preset>] [--data <json>] [--render]   # the fields an agent fills (input), else those detail and the data need
  python -X utf8 kitlib/bossy/kitbag.py doc fill <kind> [--json <file>] [--set key=value ...] [--out <data.json>] [--render]   # validate (one error per field), write the data
  python -X utf8 kitlib/bossy/kitbag.py doc render <kind> --data <json> [--as markdown|html] [--detail n | --level p] [--skip b,..] [--add b,..]
      [--into <existing file> [--origin kit|person]] [--out <file>] [--to <destination> --id <ref>] [--code-ok "<owner's words>"]   # refused: code over docs.<kind>.code
  python -X utf8 kitlib/bossy/kitbag.py doc diagram <src.mmd | src.dot> [--out <png>]   # docs.diagram image: the source rendered (docs.diagramCommands), then attach + link
  python -X utf8 kitlib/bossy/kitbag.py doc read <kind> <file> [--fields a,b]   # the data a rendered doc carries (its kit:data marker) as JSON
  python -X utf8 kitlib/bossy/kitbag.py doc check [--update]   # every definition valid; every fixture renders to its goldens (skills/bossy/tests/formats.json)
  python -X utf8 kitlib/bossy/kitbag.py doc batch --data <json [{kind, data, detail}]>   # code callers (_kit.decisions._doc): a JSON list of texts
  python -X utf8 kitlib/bossy/kitbag.py doc testplan --data <json> [--strategy regression|scenario|full|smoke] [--detail n]   # the checks to run + coverage
      data: kind, items [{id, area, flow, target, risks, edge}], repro {target}, impact [{target, direct}], prior [{target, failures}], risks, smoke

Definition: kind, enabled, title, fields {name: {type string|text|number|bool|enum|list|object|any, max (words; list: items), enum,
required, of: {fields of a list item}}}, blocks [{id, type heading|text|table|list|checklist|kv|code|link|marker|each, title, h,
head (a literal head line), headGap, glue (the separator before it, in an each too), raw (columnsFrom cells as given), source, text, item, bullet, inline (a list on one line, this separator), columns [{label, source | text}],
when / needs (relevance), minDetail, words {min, max, curve linear|sqrt|step}, collapseBelow + collapse, empty hide | 'why: <text>',
gate, off; each: blocks per source item, join, sep}], labels, detail {offset, min, max}, join, trim, end, markers, dataMarker,
destinations, origin {title, body}, input {fields, via} (what an agent fills, then the command that reads it: doc schema / fill use it; --render: the render data). Overrides: kit.local.json formats.<kind> (blocks by id) and skills/bossy/formats.local/<kind>.json (machine).
Conditions: `f` (non-empty) · `!f` · `f == v` · `f != v` · `count(f) > n` (> >= < <= ==) · `&&` · `||`. Placeholders: {{f}},
{{f|default}}, {{label:k}}, {{count:f}}, {{join:f:sep}}, {{if:<condition>:<text; $ = the field, $$ = $>}}. Detail: --detail, else --level (docs.presets), else the data's complexity (docs.weights),
a data shape (docs.shapes: small compact, medium detailed, large full), plus the kind's offset, clamped to its min / max. A block shows when detail >= minDetail, its needs hold and its data is not empty;
a gate block always shows (empty: its why). Existing text (--into): origin kit = replaced; origin person = untouched, the kit's
region (<!-- kit:<kind> --> ... <!-- /kit:<kind> -->) updated in place or appended (formats.origin.body: append-blocks | comment-only | off).
Exit codes: 0 ok · 1 invalid data / definition, a golden differs · 2 usage error.
Sections: L36-101 model · L104-166 conditions · L169-219 detail · L222-334 render · L337-369 existing · L372-439 tests ·
  L442-730 commands
"""
import json, math, os, re, shutil, subprocess, sys
import os.path as osp
from html import escape as html_escape   # render_block's html flag shadows the module name

from _kit.jsonio import loads_or_text

# ---- model: definitions, overrides, data
FORMATS_FILE = 'skills/bossy/assets/formats.json'   # kind -> definition (one registry)
FIXTURES_FILE = 'skills/bossy/tests/formats.json'   # kind -> fixture {data, points, as, golden}


def _registry(kit, rel):
    d, err = load_json(osp.join(kit or KIT_DIR, rel))
    return d if isinstance(d, dict) and not err else {}
PRESETS = {'compact': 15, 'detailed': 50, 'full': 85}   # docs.presets: a preset = its centre on the dial
SHAPES = {'small': 'compact', 'medium': 'detailed', 'large': 'full'}   # docs.shapes: a task shape -> its preset (tracker -Shape, task spec shape)
WEIGHTS = {'items': 6, 'areas': 15, 'repos': 15, 'files': 1, 'migrations': 25, 'risks': 20, 'decisions': 5, 'bump': 1}   # docs.weights
BLOCK_TYPES = ('heading', 'text', 'table', 'list', 'checklist', 'kv', 'code', 'link', 'marker', 'each')
FIELD_TYPES = ('string', 'text', 'number', 'scalar', 'bool', 'enum', 'list', 'object', 'any')


def _merge(base, over):
    """over wins; blocks merge by id (a new id appends), dicts merge deep."""
    out = dict(base)
    for k, v in (over or {}).items():
        if k == 'blocks' and isinstance(v, list):
            ids = {b.get('id'): i for i, b in enumerate(out.get('blocks') or [])}
            bl = [dict(b) for b in out.get('blocks') or []]
            for b in v:
                if b.get('id') in ids:
                    bl[ids[b['id']]] = {**bl[ids[b['id']]], **b}
                else:
                    bl.append(b)
            out['blocks'] = bl
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def doc_def(kind, kit=None, local=True):
    """The kind's definition: the kit's file < formats.local/<kind>.json < kit.local.json formats.<kind> (local=False: the kit's own); None when unknown."""
    kit = kit or KIT_DIR
    base = _registry(kit, FORMATS_FILE).get(kind)
    if not isinstance(base, dict) or not local:
        return base if isinstance(base, dict) else None
    loc = load_json(osp.join(kit, 'skills', 'bossy', 'formats.local', f'{kind}.json'))[0]
    return _merge(_merge(base, loc if isinstance(loc, dict) else {}), ((local_config(kit, 'kit.local.json').get('formats') or {}).get(kind)) or {})


def doc_kinds(kit=None):
    return sorted(_registry(kit, FORMATS_FILE))


def get(data, path):
    """A dotted path in the data (list index by number); None when missing."""
    cur = data
    for p in str(path or '').split('.'):
        if p == '':
            continue
        if isinstance(cur, list) and p.isdigit() and int(p) < len(cur):
            cur = cur[int(p)]
        elif isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def empty(v):
    return v is None or v == '' or v == [] or v == {}


# ---- conditions: relevance rules (`when` / `needs`) on the data, no code
COND = re.compile(r'^\s*(?:(?P<neg>!)\s*(?P<nf>[\w.]+)|count\((?P<cf>[\w.]+)\)\s*(?P<cop>>=|<=|==|>|<)\s*(?P<cn>\d+)|(?P<f>[\w.]+)\s*(?P<op>==|!=)\s*(?P<v>.+?)|(?P<pf>[\w.]+))\s*$')


def cond(expr, data):
    """True when expr holds on data; an empty expr holds; a malformed atom raises ValueError (doc check names it)."""
    if not str(expr or '').strip():
        return True
    for alt in str(expr).split('||'):
        if all(_atom(a, data) for a in alt.split('&&')):
            return True
    return False


def _atom(a, data):
    m = COND.match(a)
    if not m:
        raise ValueError(f'condition {a.strip()!r}: use f, !f, f == v, f != v, count(f) > n')
    if m['nf']:
        return empty(v := get(data, m['nf'])) or v is False
    if m['cf']:
        v = get(data, m['cf'])
        n, k = len(v) if isinstance(v, (list, dict)) else (0 if empty(v) else 1), int(m['cn'])
        return {'>': n > k, '>=': n >= k, '<': n < k, '<=': n <= k, '==': n == k}[m['cop']]
    if m['f']:
        v, want = get(data, m['f']), m['v'].strip().strip('\'"')
        same = str(v).lower() == want.lower() if isinstance(v, bool) else str(v) == want
        return same if m['op'] == '==' else not same
    return not empty(v := get(data, m['pf'])) and v is not False   # a false flag: not needed


def fill(text, data, labels=None):
    """{{f}}, {{f|default}}, {{label:k}}, {{count:f}}, {{join:f:<sep>}}, {{if:<condition>:<text, $ = the field>}} -> text; a list joins with ', '."""
    def one(m):
        if m.group(1).startswith('if:'):   # an optional fragment: ' (pick $)' only when pick is set
            c, _, txt = m.group(1)[3:].partition(':')
            v = get(data, c.strip()) if re.fullmatch(r'\s*[\w.]+\s*', c) else ''
            sv = '' if empty(v) else ', '.join(map(str, v)) if isinstance(v, list) else str(v).lower() if isinstance(v, bool) else str(v)
            return re.sub(r'\$(\$)?', lambda q: '$' if q.group(1) else sv, txt.rstrip()) if cond(c, data) else ''   # $$: a literal $
        key, _, dflt = m.group(1).partition('|')
        if key.startswith('label:'):
            return str((labels or {}).get(key[6:], key[6:]))
        if key.startswith('count:'):
            v = get(data, key[6:])
            return str(len(v) if isinstance(v, (list, dict)) else 0)
        if key.startswith('join:'):   # {{join:f:<sep>}}: a list joined by sep (spaces kept)
            f, _, sep = m.group(1)[m.group(1).index('join:') + 5:].partition(':')
            v = get(data, f.strip())
            return sep.join(map(str, v)) if isinstance(v, list) else '' if empty(v) else str(v)
        v = get(data, key.strip())
        return dflt if empty(v) else ', '.join(map(str, v)) if isinstance(v, list) else str(v)
    return re.sub(r'\{\{\s*(join:[^{}:]+:[^{}]*|if:[^{}]*|[^{}]+?)\s*\}\}', one, str(text or ''))


def fill_tidy(text, data, labels=None):
    """A one-line format (titles, subjects; devtools_render.py fmt_line): an empty placeholder's () and dangling ' -' dropped, spaces squeezed."""
    keep = []
    def one(m):
        v = fill(m.group(0), data, labels)
        return (keep.append(v) or f'\x00{len(keep) - 1}\x00') if v else ''
    out = re.sub(r'\{\{[^{}]+\}\}', one, str(text or ''))
    out = re.sub(r'\s{2,}', ' ', re.sub(r'\s+-\s*(?=\(|$)', ' ', re.sub(r'\s*\(\s*\)', '', out))).strip()
    return re.sub(r'\x00(\d+)\x00', lambda m: keep[int(m.group(1))], out)


# ---- detail: one dial 0-100 (owner 2026-12-01: continuous, presets are marks on it)
def complexity(data):
    """Weighted task facts -> 0-100 (docs.weights): items, areas, repos, files, migrations, risks, decisions, bump."""
    w = {**WEIGHTS, **(step_conf('docs.weights') or {})}
    n = lambda k: (len(v) if isinstance(v := get(data, k), (list, dict)) else (v if isinstance(v, (int, float)) and not isinstance(v, bool) else (0 if empty(v) else 1)))
    s = sum(float(w.get(k, 0)) * n(k) for k in WEIGHTS if k != 'bump') + float(get(data, 'bump') or 0) * float(w.get('bump', 1))
    return max(0, min(100, round(s)))


def step_conf(path):
    return _dot(local_config(KIT_DIR, 'kit.local.json'), path)


def detail_of(d, data, detail=None, level=None):
    """--detail, else the --level preset's centre, else the data's complexity; + the kind's offset, within its min / max."""
    presets = {**PRESETS, **(step_conf('docs.presets') or {})}
    if detail is None and not level and (sh := str((data or {}).get('shape') or '')):
        level = {**SHAPES, **(step_conf('docs.shapes') or {})}.get(sh)
    if detail is None and level:
        if level not in presets:
            raise SystemExit(f'--level {level}: one of {", ".join(presets)} (docs.presets)')
        detail = presets[level]
    base = float(detail) if detail is not None else complexity(data) + float((d.get('detail') or {}).get('offset', 0))
    dd = d.get('detail') or {}
    return max(float(dd.get('min', 0)), min(float(dd.get('max', 100)), base))


def scaled(lim, detail):
    """A {min, max, curve} limit at this detail (detail 0 -> min, 100 -> max); a number stays."""
    if not isinstance(lim, dict):
        return lim
    lo, hi, x = float(lim.get('min', lim.get('max', 0))), float(lim.get('max', lim.get('min', 0))), max(0.0, min(1.0, detail / 100))
    f = {'sqrt': math.sqrt(x), 'step': (0 if x < 1 / 3 else 0.5 if x < 2 / 3 else 1)}.get(lim.get('curve'), x)
    return int(round(lo + (hi - lo) * f))


def shown(b, data, detail, skip=(), add=()):
    """(show, why): detail, relevance, data; a gate block always shows."""
    if b.get('id') in add:
        return True, 'added'
    if b.get('off') or b.get('id') in skip:
        return (bool(b.get('gate')), 'gate')
    if b.get('gate') or b.get('always'):
        return (True, 'gate') if b.get('gate') or float(b.get('minDetail', 0)) <= detail else (False, 'detail')
    if detail < float(b.get('minDetail', 0)):
        return False, 'detail'
    if not cond(b.get('needs') or b.get('when'), data):
        return False, 'not needed'
    if b.get('source') and empty(get(data, b['source'])) and b.get('type') not in ('heading', 'marker') and not b.get('keepEmpty'):   # keepEmpty: a table's head alone
        return False, 'empty'
    return True, ''


# ---- render: one walk, two outputs (markdown: tracker, MR, chat, files, gdoc via devtools.py doc; html: dashboard)
def _esc(s):
    """HTML text: escaped, then the inline markdown templates use (**b**, `code`, [label](url))."""
    t = str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    t = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', t)
    t = re.sub(r'`([^`]+)`', r'<code>\1</code>', t)
    return re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', lambda m: f'<a href="{m[2].replace(chr(34), "&quot;")}">{m[1]}</a>' if _safe_url(m[2]) else m[1], t)   # a " never ends the href


def _safe_url(u):
    """http(s), mailto or relative: a javascript: / data: href never goes live (read as browsers do: tabs and line breaks dropped,
    leading controls and spaces stripped)."""
    u = re.sub(r'[\t\n\r]', '', str(u)).lstrip(''.join(map(chr, range(33))))
    return not re.match(r'[A-Za-z][\w+.-]*:', u) or bool(re.match(r'(?i)(https?|mailto):', u))


def _cell(v):
    """A table cell: one line, pipes escaped (devtools_render.py _cell)."""
    return re.sub(r'\s*\n\s*', ' ', ' · '.join(map(str, v)) if isinstance(v, list) else str(v if v is not None else '')).replace('|', '\\|').strip()


def _row_vals(cols, row, data, labels):
    return [fill(c['text'], {**data, **(row if isinstance(row, dict) else {'value': row})}, labels) if c.get('text') else
            _cell(get(row, c.get('source')) if isinstance(row, dict) else row) for c in cols]


def render_block(b, data, detail, labels, html=False):
    """One block -> its lines (markdown) or html; [] when it renders nothing."""
    t, src = b.get('type', 'text'), get(data, b.get('source')) if b.get('source') else None
    head = fill(b.get('title', ''), data, labels)
    h = int(b.get('h', 2))
    out = ([f'<h{h}>{_esc(head)}</h{h}>'] if html else [f'{"#" * h} {head}' + b.get('headGap', '')]) if head and t != 'heading' else []
    if b.get('head'):   # a literal head line instead of a # heading (e.g. **Items:**)
        out = [f'<p>{_esc(fill(b["head"], data, labels))}</p>'] if html else [fill(b['head'], data, labels) + b.get('headGap', '')]
    if (b.get('gate') or b.get('always')) and b.get('source') and empty(src):   # shown when empty: its empty text says why
        why = fill(b.get('empty') if b.get('empty') not in (None, 'hide') else 'n/a — not given', data, labels)
        return out + ([f'<p>{_esc(why)}</p>'] if html else [why])
    if t == 'each':   # its blocks once per item of source (item fields over the data), items joined by sep
        parts = []
        for r in (src if isinstance(src, list) else []):
            dd = {**data, **(r if isinstance(r, dict) else {'value': r})}
            sub = [(c.get('glue'), x) for c in b.get('blocks') or [] if shown(c, dd, detail)[0] and (x := render_block(c, dd, detail, labels, html))]
            parts.append(''.join(('' if i == 0 else '\n' if html else b.get('join', '\n\n') if g is None else g) + '\n'.join(x) for i, (g, x) in enumerate(sub)))   # glue: as at the top level
        return out + ['\n'.join(parts) if html else b.get('sep', '\n\n').join(parts)] if parts else out
    if t == 'heading':
        return [f'<h{h}>{_esc(head)}</h{h}>'] if html else [f'{"#" * h} {head}']
    if t == 'marker':
        return [f'<!-- kit:{b.get("id")} -->']
    if t == 'text':
        txt = (fill_tidy if b.get('tidy') else fill)(b['text'], data, labels) if b.get('text') else _cell(src)
        return out + ([f'<p>{_esc(txt)}</p>'] if html else [txt])
    if t == 'code':
        return out + ([f'<pre>{_esc(_cell(src))}</pre>'] if html else [f'```{b.get("lang", "")}', _cell(src), '```'])
    if t == 'link':
        url, lab = fill(b.get('url', '{{' + str(b.get('source')) + '}}'), data, labels), fill(b.get('label', head or 'link'), data, labels)
        return ([f'<p><a href="{html_escape(url, quote=True)}">{_esc(lab)}</a></p>'] if _safe_url(url) else [f'<p>{_esc(lab)}</p>']) if html else [f'[{lab}]({url})']
    rows = src if isinstance(src, list) else [src] if isinstance(src, dict) and t != 'kv' else []
    if t in ('table', 'list', 'checklist') and float(b.get('collapseBelow', -1)) > detail:
        txt = fill(b.get('collapse', '{{count:' + str(b.get('source')) + '}} ' + (head or b.get('id', ''))), data, labels)
        return [f'<p>{_esc(txt)}</p>'] if html else [txt]
    if t == 'table':
        cols = b.get('columns') or []
        labs = [fill(c.get('label', ''), data, labels) for c in cols]
        vals = [_row_vals(cols, r, data, labels) for r in rows]
        if b.get('columnsFrom'):   # labels from the data (a configured column set), rows as lists in that order
            labs, vals = [str(x) for x in get(data, b['columnsFrom']) or get({'labels': labels}, b['columnsFrom']) or []], [[str(x) if b.get('raw') else _cell(x) for x in r] for r in rows]   # raw: cells the caller cut and escaped
        if html:
            return out + ['<table><tr>' + ''.join(f'<th>{_esc(x)}</th>' for x in labs) + '</tr>'] + ['<tr>' + ''.join(f'<td>{_esc(x)}</td>' for x in v) + '</tr>' for v in vals] + ['</table>']
        return out + [b.get('headerRow') or '| ' + ' | '.join(labs) + ' |', '|' + '---|' * len(labs)] + ['| ' + ' | '.join(v) + ' |' for v in vals]   # headerRow: a literal head row
    if t in ('list', 'checklist'):
        def it(r):   # item: a template, or [{when, text}]: the first whose when holds on the row
            rd = {**data, **(r if isinstance(r, dict) else {'value': r})}
            tp = next((v.get('text', '') for v in b['item'] if cond(v.get('when'), rd)), '') if isinstance(b.get('item'), list) else b.get('item')
            return fill(tp, rd, labels) if tp else _cell(r.get('text') if isinstance(r, dict) else r)
        txt = [it(r) for r in rows]
        done = [bool(r.get('done')) if isinstance(r, dict) else False for r in rows]
        if html:
            return out + ['<ul>'] + [f'<li>{"&#9745; " if t == "checklist" and d else "&#9744; " if t == "checklist" else ""}{_esc(x)}</li>' for x, d in zip(txt, done)] + ['</ul>']
        if b.get('inline') is not None:   # one line: items joined by inline (a list inside a sentence)
            return out + [b['inline'].join(txt)]
        return out + [(f'- [{"x" if d else " "}] ' if t == 'checklist' else b.get('bullet', '- ')) + x for x, d in zip(txt, done)]
    if t == 'kv':
        cols = b.get('columns') or [{'label': k, 'source': k} for k in (src or {})] if isinstance(src, dict) or b.get('columns') else []
        base = src if isinstance(src, dict) else data
        pairs = [(fill(c.get('label', ''), data, labels), fill(c['text'], data, labels) if c.get('text') else _cell(get(base, c.get('source')))) for c in cols]
        pairs = [(k, v) for k, v in pairs if v != '']
        return out + ([f'<p><b>{_esc(k)}:</b> {_esc(v)}</p>' for k, v in pairs] if html else [f'**{k}:** {v}' for k, v in pairs])
    raise ValueError(f'block {b.get("id")}: type {t!r} (one of {", ".join(BLOCK_TYPES)})')


def render(kind, data, as_='markdown', detail=None, level=None, skip=(), add=(), d=None):
    """The document text; blocks the detail, relevance or data leave out render nothing (no empty heading)."""
    d = d or doc_def(kind)
    if not d:
        raise SystemExit(f'doc: no definition {kind} in {FORMATS_FILE}')
    if d.get('enabled') is False:
        return ''
    html, lab = as_ == 'html', d.get('labels') or {}
    dt = detail_of(d, data, detail, level)
    parts = []
    if d.get('title'):
        t = fill(d['title'], data, lab)
        parts.append((None, [f'<h1>{_esc(t)}</h1>'] if html else [f'# {t}']))
    for b in d.get('blocks') or []:
        if shown(b, data, dt, skip, add)[0] and (lines := render_block(b, data, dt, lab, html)):
            parts.append((b.get('glue') if parts and b.get('glue') is not None else None, lines))   # glue: this block's separator before it
    sep = '\n' if html else d.get('join', '\n\n')
    body = ''.join(('' if i == 0 else sep if g is None or html else g) + '\n'.join(p) for i, (g, p) in enumerate(parts))
    body = (body.rstrip() if d.get('trim') else body) + ('' if html else d.get('end', ''))
    meta = [f'<!-- kit:data {json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace(">", chr(92) + "u003e")} -->'] if d.get('dataMarker') else []
    if d.get('markers'):
        return '\n'.join([f'<!-- kit:{kind} -->', *meta, body, f'<!-- /kit:{kind} -->'])
    return '\n'.join([*meta, body]) if meta else body


# ---- existing: append, never rewrite a person's text (owner 2026-12-01)
def region_rx(kind):
    return re.compile(rf'<!-- kit:{re.escape(kind)} -->[\s\S]*?<!-- /kit:{re.escape(kind)} -->')


def origin_of(text, creator='', treat_as_kit=()):
    """kit: the kit's created marker, or the creator is the kit / in origin.treatAsKit; else person."""
    return 'kit' if '<!-- kit:meta created -->' in str(text or '') or (creator and creator in treat_as_kit) else 'person'


def merge_existing(kind, existing, rendered, origin='person', mode=None):
    """origin kit: the new text; person: their text byte for byte, the kit's region replaced in place or appended at the end.
    mode (formats.<kind>.origin.body): append-blocks (default) | comment-only (None: post it as a comment) | off (the text as it was)."""
    if origin == 'kit':
        return rendered
    mode = mode or 'append-blocks'
    if mode == 'off':
        return existing
    if mode == 'comment-only':
        return None
    reg = rendered if region_rx(kind).search(rendered) else f'<!-- kit:{kind} -->\n{rendered}\n<!-- /kit:{kind} -->'
    if region_rx(kind).search(existing or ''):
        return region_rx(kind).sub(lambda _: reg, existing, count=1)
    return (existing or '').rstrip('\n') + ('\n\n' if (existing or '').strip() else '') + reg


def read_doc(text):
    """The data a rendered doc carries (kit:data marker), {} when none."""
    m = re.search(r'<!-- kit:data (\{.*?\}) -->', str(text or ''))   # render writes > as \u003e: no --> inside
    try:
        return json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}


# ---- tests: the test strategy picks what to test (owner 2026-12-01 "Testing depth"); one plan drives the cases spec, docs, loop, testy
STRATEGIES = ('regression', 'scenario', 'full', 'smoke')
RISKS = ('money', 'data-write', 'migration', 'auth', 'multi-tenant', 'deploy-config')   # testing.riskFloor: each adds its own check
DEPTH = {'regression': {'neighbours': {'min': 1, 'max': 4}, 'smoke': {'min': 0, 'max': 2}},   # testing.depth: caps scaled by detail
         'scenario': {'perScenario': {'min': 6, 'max': 3}, 'edges': {'min': 0, 'max': 3}}, 'smoke': {'checks': {'min': 2, 'max': 5}}}


def strategy_of(data, override=None):
    """--strategy, else testing.strategy.<kind> (bug, feature, ...), else testing.strategy.default (full: one check per item)."""
    if override:
        return override
    kind = str(data.get('kind') or 'default')
    return step(f'testing.strategy.{kind}') or step('testing.strategy.default') or 'full'


def test_plan(data, strategy=None, detail=None):
    """{strategy, detail, checks [{id, type, covers, target, why}], coverage {item: [check ids]}, skipped [{what, why}]}: deterministic."""
    st = strategy_of(data, strategy)
    if st not in STRATEGIES:
        raise SystemExit(f'test strategy {st!r}: one of {", ".join(STRATEGIES)}')
    dt = float(detail) if detail is not None else float(complexity(data))
    caps = {**DEPTH, **(step_conf('testing.depth') or {})}
    cap = lambda s, k: scaled((caps.get(s) or {}).get(k, 0), dt)
    items = [i if isinstance(i, dict) else {'id': str(i)} for i in data.get('items') or []]
    impact = [t if isinstance(t, dict) else {'target': str(t)} for t in data.get('impact') or []]
    prior = {p.get('target') for p in data.get('prior') or [] if isinstance(p, dict) and p.get('failures')}
    checks, skipped, n = [], [], [0]

    def add(typ, covers, target, why):
        n[0] += 1
        checks.append({'id': f'{typ[0].upper()}{n[0]}', 'type': typ, 'covers': covers, 'target': target, 'why': why})
    ids = [i['id'] for i in items]
    if st == 'full':
        for i in items:
            add('item', [i['id']], i.get('target') or i.get('area') or '', 'full: one check per item')
    elif st == 'regression':
        add('repro', ids, data.get('repro', {}).get('target', '') if isinstance(data.get('repro'), dict) else '', 'the reported failure is fixed (its repro steps)')
        near = sorted([t for t in impact if t.get('direct', True)], key=lambda t: (t.get('target') not in prior, str(t.get('target'))))
        for t in near[:cap('regression', 'neighbours')]:
            add('neighbour', [], t.get('target', ''), 'a direct neighbour of the changed code' + (' (failed before)' if t.get('target') in prior else ''))
        skipped += [{'what': t.get('target', ''), 'why': 'regression: beyond the neighbour cap'} for t in near[cap('regression', 'neighbours'):]]
        areas = sorted({i.get('area') for i in items if i.get('area')})
        for a in areas[:cap('regression', 'smoke')]:
            add('smoke', [], a, 'smoke of the touched area')
    elif st == 'scenario':
        per = max(1, cap('scenario', 'perScenario'))
        groups = {}
        for i in items:
            groups.setdefault(i.get('flow') or i.get('area') or '', []).append(i['id'])
        for g, gi in sorted(groups.items()):
            for k in range(0, len(gi), per):
                add('scenario', gi[k:k + per], g, 'an end-to-end example walking these items together')
        edgy = [i for i in items if i.get('edge') or set(i.get('risks') or []) & set(RISKS) or i.get('target') in prior]
        for i in edgy[:cap('scenario', 'edges')]:
            add('edge', [i['id']], i.get('target') or '', 'a negative / edge case on a risky item')
    else:   # smoke: no code change (after a deploy)
        tg = list((data.get('smoke') or {}).values())[0] if isinstance(data.get('smoke'), dict) and data['smoke'] else [t.get('target', '') for t in impact]
        tg = [tg] if isinstance(tg, str) else tg   # {"web": "home"}: one check, not one per character
        for t in tg[:cap('smoke', 'checks')]:
            add('smoke', [], t, 'smoke after deploy')
    if step('testing.riskFloor') != 'off':   # class b: an owner word relaxes it
        for i in items:
            r = sorted(set(i.get('risks') or []) & set(RISKS)) or ([] if i.get('risks') else sorted(set(data.get('risks') or []) & set(RISKS)))
            if r and not any(c['type'] in ('item', 'edge') and i['id'] in c['covers'] for c in checks):
                add('risk', [i['id']], i.get('target') or '', f'risk floor: {", ".join(r)}')
    cov = {i: [c['id'] for c in checks if i in c['covers']] for i in ids}
    skipped += [{'what': i, 'why': f'{st}: not covered by rule'} for i, c in cov.items() if not c and st != 'regression']
    return {'strategy': st, 'detail': dt, 'checks': checks, 'coverage': cov, 'skipped': skipped}


# ---- commands: schema, fill (validation as code), render, read, check
def schema(d, detail=100.0, data=None):
    """Only the fields the shown blocks need at this detail (and the data's relevance): name, type, cap, required."""
    data = data or {}
    iref = lambda s: {x for c in re.findall(r'\{\{\s*if:([^:{}]*):', s) for x in re.findall(r'(?:count\()?([A-Za-z_][\w]*)', c)} - {'count'}   # every name of an {{if:}} condition
    need = set(re.findall(r'\{\{\s*(?:count:|if:!?)?([\w]+)', str(d.get('title') or ''))) | iref(str(d.get('title') or ''))
    for b in d.get('blocks') or []:
        if detail < float(b.get('minDetail', 0)) and not b.get('gate'):
            continue
        try:
            if not cond(b.get('needs') or b.get('when'), data) and data and not b.get('gate'):
                continue
        except ValueError:
            pass
        refs = {str(b.get('source') or '').split('.')[0]} | set(re.findall(r'\{\{\s*(?:count:|if:!?)?([\w]+)', json.dumps(b))) | iref(json.dumps(b)) \
            | set(re.findall(r'(?:count\()?([A-Za-z_][\w]*)', str(b.get('needs') or b.get('when') or ''))) - {'count'} \
            | ({str(c.get('source') or '').split('.')[0] for c in b.get('columns') or []} if not b.get('source') else set())
        need |= {r for r in refs if r}
    f = d.get('fields') or {}
    need = set(f) if d.get('open') else need   # an input: every field
    out = []
    for name, s in f.items():
        if name not in need and not s.get('required'):
            continue
        cap = scaled(s.get('max'), detail) if s.get('max') is not None else None
        out.append({'field': name, 'type': s.get('type', 'string'), **({'enum': s['enum']} if s.get('enum') else {}), **({'max': cap} if cap else {}),
                    **({'required': True} if s.get('required') else {}), **({'of': list((s.get('of') or {}).keys())} if s.get('of') else {}), **({'doc': s['doc']} if s.get('doc') else {})})
    return out


def validate(d, data, detail=100.0):
    """Exact errors, one per field: 'items[2].title: 140 > 120 words', 'kind: x not in a|b', 'title: required'."""
    errs = []

    def chk(name, s, v, where):
        t = s.get('type', 'string')
        if empty(v):
            if s.get('required'):
                errs.append(f'{where}: required')
            return
        cap = scaled(s.get('max'), detail) if s.get('max') is not None else None
        if t in ('string', 'text') and not isinstance(v, str):
            errs.append(f'{where}: a string')
        elif t == 'number' and (isinstance(v, bool) or not isinstance(v, (int, float))):
            errs.append(f'{where}: a number')
        elif t == 'scalar' and (isinstance(v, bool) or not isinstance(v, (str, int, float))):
            errs.append(f'{where}: a string or a number')
        elif t == 'bool' and not isinstance(v, bool):
            errs.append(f'{where}: true or false')
        elif t == 'enum' and v not in (s.get('enum') or []):
            errs.append(f'{where}: {v} not in {"|".join(map(str, s.get("enum") or []))}')
        elif t == 'list':
            if not isinstance(v, list):
                errs.append(f'{where}: a list')
                return
            if cap and len(v) > cap:
                errs.append(f'{where}: {len(v)} > {cap} items')
            for i, x in enumerate(v):
                if s.get('of') and isinstance(x, dict):
                    for k2, s2 in s['of'].items():
                        chk(k2, s2, x.get(k2), f'{where}[{i}].{k2}')
                elif s.get('of'):
                    errs.append(f'{where}[{i}]: an object with {", ".join(s["of"])}')
        elif t in ('string', 'text') and cap and words(v) > cap:
            errs.append(f'{where}: {words(v)} > {cap} words')
    for name, s in (d.get('fields') or {}).items():
        chk(name, s, data.get(name), name)
    for k in data:
        if k not in (d.get('fields') or {}) and k not in ('bump',) and not d.get('open'):   # an input: its command may read more
            errs.append(f'{k}: not a field of {d.get("kind")} (doc schema {d.get("kind")})')
    return errs


def _opt(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def _opts(argv, name):
    return [argv[i + 1] for i, x in enumerate(argv) if x == name and i + 1 < len(argv)]


def _detail_args(argv):
    return (float(_opt(argv, '--detail')) if _opt(argv, '--detail') is not None else None), _opt(argv, '--level')


def check_defs(kit=None, update=False):
    """Every definition valid (types, conditions, gate blocks at detail 0); each fixture's goldens equal (--update writes them)."""
    probs, fixtures, changed_any = [], _registry(kit, FIXTURES_FILE), False
    for kind in doc_kinds(kit):
        d = doc_def(kind, kit, local=False)   # goldens test the kit's defaults, never a machine's overrides
        if not d or d.get('kind') != kind:
            probs.append(f'{kind}: definition unreadable or kind differs')
            continue
        flat = lambda bs: [x for b in bs or [] for x in [b, *flat(b.get('blocks'))]]
        for b in flat(d.get('blocks')):
            if b.get('type', 'text') not in BLOCK_TYPES:
                probs.append(f'{kind}.{b.get("id")}: type {b.get("type")!r}')
            if b.get('gate') and float(b.get('minDetail', 0)) > 0:
                probs.append(f'{kind}.{b.get("id")}: DOC-GATE-LEVEL: a gate block needs minDetail 0')
            try:
                cond(b.get('needs') or b.get('when'), {})
            except ValueError as e:
                probs.append(f'{kind}.{b.get("id")}: {e}')
        for where, fs in (('fields', d.get('fields')), ('input', (d.get('input') or {}).get('fields'))):
            for name, s in (fs or {}).items():
                for n2, s2 in [(name, s), *((f'{name}.{k}', v) for k, v in (s.get('of') or {}).items())]:
                    if s2.get('type', 'string') not in FIELD_TYPES:
                        probs.append(f'{kind}.{where}.{n2}: type {s2.get("type")!r}')
        fx = fixtures.get(kind)
        if not isinstance(fx, dict):
            probs.append(f'{kind}: no fixture {kind} in {FIXTURES_FILE}')
            continue
        gold, changed = fx.setdefault('golden', {}), False
        for name, data in (fx.get('data') or {}).items():
            for e in validate(d, data):
                probs.append(f'{kind} fixture {name}: {e}')
            for pt in fx.get('points') or [10, 50, 90]:
                for as_ in fx.get('as') or ['markdown']:
                    key, got = f'{name}@{pt}:{as_}', render(kind, data, as_, pt, d=d)
                    if gold.get(key) != got:
                        if update:
                            gold[key], changed = got, True
                        else:
                            probs.append(f'{kind} {key}: differs from its golden (doc check --update after a deliberate change)')
                    if re.search(r'(?m)^#{1,6} [^\n]*\n*(?=#{1,6} |\Z)', got) and not fx.get('allowBareHeadings'):
                        probs.append(f'{kind} {key}: an empty heading rendered')
                    probs += [f'{kind} {key}: DOC-CODE {e}' for e in (code_check(kind, d, got) if as_ == 'markdown' else [])]
            prev = None
            for pt in sorted(fx.get('points') or [10, 50, 90]):   # more detail never removes a block
                ids = {b.get('id') for b in d.get('blocks') or [] if shown(b, data, pt)[0]}
                if prev is not None and not prev <= ids:
                    probs.append(f'{kind} {name}: detail {pt} drops {", ".join(sorted(prev - ids))} (monotonic)')
                prev = ids
        changed_any = changed_any or changed
    if changed_any:
        with open(osp.join(kit or KIT_DIR, FIXTURES_FILE), 'w', encoding='utf-8', newline='\n') as fh:
            json.dump(dict(sorted(fixtures.items())), fh, indent=1, ensure_ascii=False)
            fh.write('\n')
    return probs


def send(dest, path, ref, kind, code_ok=''):
    """A destination adapter: formats.destinations.<name> = a command ({file} {id} {kind} {kit}); file / stdout built in; code_ok: the
    owner's --code-ok, passed on to the kit's own writers (-CodeOk / --code-ok)."""
    if dest in ('file', 'stdout', 'chat'):
        if dest != 'file':
            print(open(path, encoding='utf-8').read())
        return 0
    tpl = (step_conf('formats.destinations') or {}).get(dest) or DESTINATIONS.get(dest)
    if not tpl:
        raise SystemExit(f'doc: destination {dest!r}: set formats.destinations.{dest} (a command with {{file}} {{id}} {{kind}})')
    argv = [fill(x, {'file': path, 'id': ref, 'kind': kind, 'kit': KIT_DIR}) for x in tpl]
    if code_ok and dest in DESTINATIONS:
        argv += ['-CodeOk' if dest == 'tracker-comment' else '--code-ok', code_ok]
    return subprocess.run(argv, timeout=300).returncode   # param-ok: hang bound


DEST_TARGET = {'tracker-comment': 'tracker', 'stdout': 'file'}   # a destination -> its docs.<target>.code (others: the same name)


def code_check(kind, d, text, dest=None):
    """docs.<kind>.code at render: --to's target, else each of the kind's destinations (the strictest refuses)."""
    tg = [dest] if dest else d.get('destinations') or [None]
    return next((f for t in tg if (f := code_findings(kind, text, DEST_TARGET.get(t, t)))), [])


DIAGRAM_CMDS = {'mermaid': ['mmdc', '-i', '{{in}}', '-o', '{{out}}'], 'dot': ['dot', '-Tpng', '{{in}}', '-o', '{{out}}']}   # docs.diagramCommands.<lang>


def diagram(src, out=None):
    """A Mermaid (.mmd) or dot (.dot / .gv) source -> a PNG next to it (docs.diagram image); exit 1 + why when no renderer runs."""
    lang = 'dot' if src.endswith(('.dot', '.gv')) else 'mermaid'
    out = out or osp.splitext(src)[0] + '.png'
    cmd = [fill(x, {'in': src, 'out': out}) for x in (step_conf(f'docs.diagramCommands.{lang}') or DIAGRAM_CMDS[lang])]
    if not shutil.which(cmd[0]):
        print(f'doc diagram: no {lang} renderer ({cmd[0]} not on PATH): install it or set docs.diagramCommands.{lang} (a command with {{{{in}}}} {{{{out}}}}); '
              'nothing rendered, the source stays out of tracker and doc text', file=sys.stderr)
        return 1
    r = subprocess.run([shutil.which(cmd[0]), *cmd[1:]], capture_output=True, text=True, timeout=120)   # param-ok: hang bound
    if r.returncode or not osp.isfile(out):
        print(f'doc diagram: {cmd[0]} exit {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}', file=sys.stderr)
        return 1
    print(out)
    return 0


DESTINATIONS = {   # built-in adapters: the kit's own writers
    'tracker-comment': [sys.executable, '-X', 'utf8', '{{kit}}/kitlib/crafty/crafty.py', 'tracker', 'comment', '{{id}}', '{{file}}', '-Kind', '{{kind}}'],
    'gdoc': [sys.executable, '-X', 'utf8', '{{kit}}/kitlib/crafty/devtools.py', 'doc', '--key', '{{id}}:{{kind}}', '{{file}}'],
}


def cmd_doc(argv):
    """CLI handler for `kitbag.py doc` (schema, fill, render, read, check, testplan)."""
    verb, rest = (argv[0], argv[1:]) if argv else ('', [])
    if verb == 'check':
        p = check_defs(update='--update' in rest)
        print('\n'.join(p) or f'doc check: {len(doc_kinds())} kind(s) ok')
        return 1 if p else 0
    if verb == 'testplan':
        det = _opt(rest, '--detail')
        print(json.dumps(test_plan(json.load(open(_opt(rest, '--data'), encoding='utf-8')) if _opt(rest, '--data') else {}, _opt(rest, '--strategy'),
                                   float(det) if det is not None else None), indent=1, ensure_ascii=False))
        return 0
    if verb == 'diagram':
        return diagram(rest[0], _opt(rest, '--out')) if rest else 2
    if verb == 'batch':   # code callers: [{kind, data, detail}] -> JSON texts, one process; data computed by code, not validated
        jobs = json.load(open(_opt(rest, '--data'), encoding='utf-8-sig'))
        print(json.dumps([render(j['kind'], j.get('data') or {}, j.get('as') or 'markdown', j.get('detail'), j.get('level')) for j in (jobs if isinstance(jobs, list) else [jobs])]))
        return 0
    if verb not in ('schema', 'fill', 'render', 'read') or not rest:
        print(__doc__.split('\n\n')[1], file=sys.stderr)
        return 2
    kind = rest[0]
    d = doc_def(kind)
    if not d:
        print(f'doc: no definition {kind} in {FORMATS_FILE} (kinds: {", ".join(doc_kinds())})', file=sys.stderr)
        return 2
    if verb == 'render' and _opt(rest, '--to') not in (None, '', 'chat', 'stdout') and not _opt(rest, '--out'):   # send() reads the written file
        print(f'doc render: --to {_opt(rest, "--to")} needs --out <file>', file=sys.stderr)
        return 2
    if verb in ('schema', 'fill') and d.get('input') and '--render' not in rest:   # the agent's form, not the render data
        d = {'kind': kind, 'fields': d['input'].get('fields') or {}, 'open': True, 'via': d['input'].get('via', '')}
    det, lev = _detail_args(rest)
    load = lambda p: json.load(open(p, encoding='utf-8')) if p else {}
    if verb == 'schema':
        data = load(_opt(rest, '--data'))
        dt = detail_of(d, data, det, lev) if (det is not None or lev or data) else 100.0
        sc = schema(d, dt, data)
        if '--json' in rest:
            print(json.dumps({'kind': kind, 'detail': dt, 'fields': sc}))
            return 0
        print((f'{kind}: doc fill {kind} --json <f> --out <f>, then {d["via"]}' if d.get('open') else f'{kind} at detail {dt:g}: doc fill {kind} --set <field>=<value> (lists, objects: JSON)')
              + '; * required, <=N words (a list: items), type string unless named')   # one short line per field: cheap for any model
        for f in sc:
            print(' '.join([f['field'] + ('*' if f.get('required') else '')] + ['|'.join(map(str, f['enum'])) if f.get('enum') else '' if f['type'] == 'string' else f['type']]
                           + ([f'<={f["max"]}'] if f.get('max') else []) + ([f'{{{",".join(f["of"])}}}'] if f.get('of') else []) + ([f'# {f["doc"]}'] if f.get('doc') else [])).replace('  ', ' ').strip())
        return 0
    if verb == 'read':
        if len(rest) < 2:
            return 2
        data, fl = read_doc(open(rest[1], encoding='utf-8').read()), [f for f in (_opt(rest, '--fields') or '').split(',') if f]
        print(json.dumps({f: get(data, f) for f in fl} if fl else data, ensure_ascii=False))
        return 0
    data = load(_opt(rest, '--json') or (_opt(rest, '--data') if verb == 'render' else None))
    for kv in _opts(rest, '--set'):
        k, _, v = kv.partition('=')
        data[k] = loads_or_text(v)
    dt = detail_of(d, data, det, lev)
    errs = validate(d, data, dt)
    if errs:
        print('\n'.join(f'doc {kind}: {e}' for e in errs), file=sys.stderr)
        return 1
    if verb == 'fill':
        out = _opt(rest, '--out')
        txt = json.dumps(data, indent=1, ensure_ascii=False)
        (open(out, 'w', encoding='utf-8').write(txt + '\n') if out else print(txt))
        return 0
    text = render(kind, data, _opt(rest, '--as', 'markdown'), dt, None, (_opt(rest, '--skip') or '').split(','), (_opt(rest, '--add') or '').split(','), d)
    if (cf := code_check(kind, d, text, _opt(rest, '--to'))) and not _opt(rest, '--code-ok'):
        print('\n'.join(f'doc {kind}: {e}' for e in cf), file=sys.stderr)
        return 1
    if _opt(rest, '--code-ok'):   # the owner's "paste it in": this one render, logged
        kitlog('calls', 'code-override', {'kind': kind, 'why': _opt(rest, '--code-ok')})
    if _opt(rest, '--into'):
        old = open(_opt(rest, '--into'), encoding='utf-8').read()
        text = merge_existing(kind, old, text, _opt(rest, '--origin') or origin_of(old), ((d.get('origin') or {}).get('body')))
        if text is None:
            print(f'doc {kind}: origin person, comment-only: post the render as a comment', file=sys.stderr)
            return 1
    out = _opt(rest, '--out')
    if out:
        with open(out, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)
    if _opt(rest, '--to') and not (_opt(rest, '--to') in ('chat', 'stdout') and not out):   # chat: the text printed for the reply
        return send(_opt(rest, '--to'), out or '', _opt(rest, '--id', ''), kind, _opt(rest, '--code-ok') or '')
    if not out:
        print(text)
    return 0


def lint_hook(k, problems, flags):
    """DOC-FORMAT: doc check (definitions, fixtures, goldens) on this kit."""
    for p in check_defs(k.dir):
        problems.append(('DOC-FORMAT', FORMATS_FILE, p))


COMMANDS = {'doc': cmd_doc}
ARGS = {'doc': ({'--update', '--json', '--render'}, {'--strategy', '--detail', '--level', '--data', '--json', '--set', '--out', '--as', '--skip', '--add', '--into', '--origin', '--fields', '--to', '--id', '--code-ok'}, False)}
