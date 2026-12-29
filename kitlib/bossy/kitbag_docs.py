"""kitbag_docs.py (plugin): the document engine. One definition per kind (skills/bossy/assets/formats.json: kind -> definition); agents fill data,
the engine renders it (owner 2026-12-01: generic formats, continuous detail, skipped sections, append-only on a person's text).

  python -X utf8 kitlib/bossy/kitbag.py doc schema <kind> [--detail <0-100> | --level <preset>] [--data <json>] [--render]   # the fields an agent fills (input), else those detail and the data need
  python -X utf8 kitlib/bossy/kitbag.py doc fill <kind> [--json <file>] [--set key=value ...] [--out <data.json>] [--render]   # validate (one error per field), write the data
  python -X utf8 kitlib/bossy/kitbag.py doc render <kind> --data <json> [--as markdown|html] [--detail n | --level p] [--skip b,..] [--add b,..]
      [--into <existing file> [--origin kit|person]] [--out <file>] [--to <destination> --id <ref>] [--code-ok "<owner's words>"]   # refused: code over docs.<kind>.code
  python -X utf8 kitlib/bossy/kitbag.py doc diagram <src.mmd | src.dot> [--out <png>]   # docs.diagram image: the source rendered (docs.diagramCommands), then attach + link
  python -X utf8 kitlib/bossy/kitbag.py doc read <kind> <file> [--fields a,b]   # the data a rendered doc carries (its kit:data marker) as JSON
  python -X utf8 kitlib/bossy/kitbag.py doc check [--update]   # every definition valid; every fixture renders to its goldens (skills/bossy/tests/formats.json)
  python -X utf8 kitlib/bossy/kitbag.py doc stale [<docs dir> ...] [--repo <name | checkout>]   # reference docs' cited files / classes missing from their repo
      (repo: each doc's header 'Org reference (<what>, `<repo>/<path>`)'; dirs: <org>/projects/**); a signal, exit 0 (/learny prep)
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
Sections: L38-70 existing · L73-140 tests · L143-485 commands
"""
import json, os, re, shutil, subprocess, sys
import os.path as osp

from _kit.docs import (BLOCK_TYPES, FIELD_TYPES, FORMATS_FILE, _esc, _registry, _safe_url, complexity, cond, detail_of, doc_def,   # noqa: F401  (_esc, _safe_url: plugin('docs') readers)
                       doc_kinds, empty, fill, get, render, render_block, scaled, shown, step_conf)
from _kit.jsonio import loads_or_text
FIXTURES_FILE = 'skills/bossy/tests/formats.json'   # kind -> fixture {data, points, as, golden}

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


def _text(path, enc='utf-8'):
    """A file's text, the handle closed (a missing file raises, as the CLI did)."""
    with open(path, encoding=enc) as fh:
        return fh.read()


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
            print(_text(path))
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
    return next((f for t in tg if (f := plugin('prose').code_findings(kind, text, DEST_TARGET.get(t, t)))), [])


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


REF_HEAD_RX = re.compile(r'Org reference \([^)`]*`(?P<repo>[^`/\s]+)(?:/[^`]*)?`')   # a reference doc's header: the repo it describes
REF_PATH_RX = re.compile(r'`([^`\s]+\.(?:java|kt|xml|ya?ml|properties|json|md|mdc|ts|tsx|js|jsx|py|cs|go|rb|sql|html|scss|css|png|svg))`')
REF_CLASS_RX = re.compile(r'`([A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+)(?:[.<(][^`]*)?`')   # PascalCase with 2+ humps: a class, not a word
REF_PLACEHOLDER = ('<', '*', '{', 'Xxx', 'Widget', 'Foo')


def stale_refs(doc_dirs=(), repo=''):
    """Reference docs whose backticked file names or PascalCase class names match no file of the repo they describe -> lines
    'STALE <doc>: <citation>' / 'SKIP <doc>: <why>'. Repo: --repo (a name or checkout), else each doc's first-10-lines header
    'Org reference (<what>, `<repo>/<path>`)'; dirs: given, else every folder under <org>/projects holding such docs."""
    from _kit import config, host, proc
    org = config.org_dir()
    if not doc_dirs:
        doc_dirs = sorted({r for r, _d, fs in os.walk(osp.join(org, 'projects')) for f in fs if f.endswith('.md')}) if osp.isdir(osp.join(org, 'projects')) else []
    files_of, out, classes = {}, [], {}   # classes: repo -> {class: [doc, ...]}, checked in one git grep per repo

    def repo_files(name):
        if name not in files_of:
            co = name if (osp.isabs(name) or '/' in name or os.sep in name) and osp.isdir(name) else host.repo_conf(name, 'checkout', None) or osp.join(config.conf().repos_root or '', name)
            r = proc.git(co, 'ls-files') if co and osp.isdir(co) else None
            names = {osp.basename(x) for x in r.out.splitlines()} if r is not None and not r.code else None
            files_of[name] = (names, {osp.splitext(x)[0] for x in names} if names else set(), co)
        return files_of[name]
    for d in doc_dirs:
        for f in sorted(x for x in os.listdir(d) if x.endswith('.md')) if osp.isdir(d) else []:
            p = osp.join(d, f)
            text = _text(p)
            rel = (osp.relpath(p, org) if p.startswith(org + os.sep) else p).replace(os.sep, '/')
            m = None if repo else REF_HEAD_RX.search('\n'.join(text.splitlines()[:10]))
            if not (repo or m):
                continue   # no header: not a reference doc
            rn = repo or m.group('repo')
            names, stems, _co = repo_files(rn)
            if names is None:
                out.append(f'SKIP {rel}: repo {rn} has no checkout (repos[].checkout, reposRoot)')
                continue
            cites = [t for t in sorted(set(REF_PATH_RX.findall(text))) if osp.basename(t) not in names and osp.basename(t) not in os.listdir(d)]   # a sibling doc is no repo file
            out += [f'STALE {rel}: {c}' for c in cites if not any(x in c for x in REF_PLACEHOLDER) and not c.startswith('http')]
            for c in set(REF_CLASS_RX.findall(text)) - stems - {osp.splitext(osp.basename(t))[0] for t in REF_PATH_RX.findall(text)}:   # a cited file is checked as a file
                if not any(x in c for x in REF_PLACEHOLDER):
                    classes.setdefault(rn, {}).setdefault(c, []).append(rel)
    for rn, cs in classes.items():   # a class no file is named after and no file's text names (a library class in use passes)
        seen = set(proc.git(repo_files(rn)[2], 'grep', '-o', '-h', '-w', '-F', *[a for c in cs for a in ('-e', c)]).out.split())
        out += [f'STALE {rel}: {c}' for c in sorted(cs) if c not in seen for rel in cs[c]]
    return sorted(out, key=lambda x: (x.split(':')[0], x))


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
        print(json.dumps(test_plan(json.loads(_text(_opt(rest, '--data'))) if _opt(rest, '--data') else {}, _opt(rest, '--strategy'),
                                   float(det) if det is not None else None), indent=1, ensure_ascii=False))
        return 0
    if verb == 'diagram':
        return diagram(rest[0], _opt(rest, '--out')) if rest else 2
    if verb == 'stale':   # a signal for /learny prep: exit 0 with findings, never a failed build
        dirs = [x for i, x in enumerate(rest) if not x.startswith('--') and (i == 0 or rest[i - 1] != '--repo')]
        found = stale_refs(dirs, _opt(rest, '--repo') or '')
        print('\n'.join(found + [f"doc stale: {sum(x.startswith('STALE') for x in found)} stale citation(s)"]))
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
    load = lambda p: json.loads(_text(p)) if p else {}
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
        data, fl = read_doc(_text(rest[1])), [f for f in (_opt(rest, '--fields') or '').split(',') if f]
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
