"""The document engine core: definitions (skills/bossy/assets/formats.json + overrides), conditions, the detail dial and
render (markdown | html). Commands, existing-text merges and golden checks: kitlib/bossy/kitbag_docs.py (`kitbag.py doc`).
Sections: L14-103 model · L106-168 conditions · L171-221 detail · L224-336 render
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import json, math, re
import os.path as osp
from html import escape as html_escape   # render_block's html flag shadows the module name

from .config import cfg_at, effective
from .jsonio import read_json

KIT_DIR = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))   # the definitions ship with this code (a test's paths.KIT_DIR has none)

# ---- model: definitions, overrides, data
FORMATS_FILE = 'skills/bossy/assets/formats.json'   # kind -> definition (one registry)


def _registry(kit, rel):
    d = read_json(osp.join(kit or KIT_DIR, rel))
    return d if isinstance(d, dict) else {}


PRESETS = {'compact': 15, 'detailed': 50, 'full': 85}   # docs.presets: a preset = its centre on the dial
SHAPES = {'small': 'compact', 'medium': 'detailed', 'large': 'full'}   # docs.shapes: a task shape -> its preset (tracker -Shape, task spec shape)
WEIGHTS = {'items': 6, 'areas': 15, 'repos': 15, 'files': 1, 'migrations': 25, 'risks': 20, 'decisions': 5, 'bump': 1}   # docs.weights
BLOCK_TYPES = ('heading', 'text', 'table', 'list', 'checklist', 'kv', 'code', 'link', 'marker', 'each')
# a PASS row whose text waives a defect, not data that was there before (crafty finish, pokey finalize)
PRE_EXISTING = re.compile(r'(?i)\b(known|ignored?|waived?|accepted|not (our|my|this)|out of scope)\b.{0,40}pre-?existing|pre-?existing\b.{0,30}\b(bug|defect|issue|'
                          r'failure|error|overlap|problem|broken|behaviou?r)|\b(unrelated to|not caused by) (this|the) (change|task)\b')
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
    loc = read_json(osp.join(kit, 'skills', 'bossy', 'formats.local', f'{kind}.json'))
    return _merge(_merge(base, loc if isinstance(loc, dict) else {}), ((effective(kit).get('formats') or {}).get(kind)) or {})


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


def writing_standards(kit=None):
    """templates.md "Writing standards" -> ({kind: {purpose, format, limits, required}}, [banned regex]): kitbag.py prose, finalize caps."""
    try:
        with open(osp.join(kit or KIT_DIR, 'skills', 'crafty', 'references', 'templates.md'), encoding='utf-8', errors='replace', newline='') as fh:
            t = fh.read().replace('\r\n', '\n')
    except OSError:
        t = ''
    m = re.search(r'^##\s+Writing standards.*?$(.*?)(?=^##\s|\Z)', t, re.S | re.M)
    sec, kinds = m.group(1) if m else '', {}
    for row in sec.split('\n'):
        c = [x.strip() for x in row.strip().strip('|').split('|')]
        if len(c) == 5 and c[0] not in ('Kind', '---') and not c[0].startswith('-'):
            kinds[c[0]] = {'purpose': c[1], 'format': c[2], 'limits': c[3], 'required': [] if c[4] in ('—', '-', '') else c[4].split()}
    m = re.search(r'Banned everywhere:(.*?)(?:\n\n|\n\|)', sec, re.S)
    banned = [r'\b' + re.escape(b) + r'\b' for b in re.findall(r'"([^"]+)"', m.group(1))] if m else []
    if m and 'greetings' in m.group(1):
        banned += [r'^\s*(?:hi|hello|hey|dear)\b', r'\bthank(?:s| you)\b']
    return kinds, banned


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
    return cfg_at(effective(KIT_DIR), path)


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
