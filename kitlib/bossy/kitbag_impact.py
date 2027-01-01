"""kitbag_impact.py (plugin): the blast radius of a kit change - the impact query, the branch receipt the git hooks check, the
test-area pick per changed file and its coverage gap (moved from kitbag_flow.py and kitbag_tests.py; both re-export the names).

  python -X utf8 kitlib/bossy/kitbag.py flow [<kit>] --impact <x> | --impact-diff [--all]   # --all: every row, else the rest in a file; kitbag_flow.py cmd_flow runs it (usage there)

kitbag.py loads it and shares its own names; kitbag_flow.py lends STR, TESTF, page_data, short; kitbag_tests.py lends CODE_EXT,
keep_reasons, load_map.
Sections: L21-140 impact · L142-663 receipt · L666-876 coverage
Exit codes: 0 ok · 1 --impact: no match · 2 usage error.
"""
import ast, contextlib, io, json, os, re, sys, tokenize
import os.path as osp
from collections import Counter, defaultdict, deque
from _kit import fmt, proc

_FL, _TS = plugin('flow'), plugin('tests')
STR, TESTF, page_data, short = _FL.STR, _FL.TESTF, _FL.page_data, _FL.short
CODE_EXT, keep_reasons, load_map = _TS.CODE_EXT, _TS.keep_reasons, _TS.load_map
WHY_ACT = re.compile(r'WARN |NO OWN AREA |GAP |RENAME ')   # a pick reason the author acts on

# ---- impact: the blast radius of one part, from the model (kitty step 0, revy kind kit)
def impact_seeds(data, q):
    """Node indexes a query names + how it matched: a file (its parts too), an exact id or label, else a substring of either."""
    nodes, files = data['nodes'], [f['id'] for f in data['files']]
    ql = q.replace('\\', '/').strip().lower()
    fhit = [n for n, f in enumerate(files) if f.lower() == ql or osp.basename(f).lower() == ql]
    if fhit:
        return [n for n, nd in enumerate(nodes) if nd[2] in fhit], 'file'
    exact = [n for n, nd in enumerate(nodes) if ql in (str(nd[5]).lower(), str(nd[0]).lower(), str(nd[5]).lower().split(':')[-1])]
    if exact:
        return exact, 'name'
    return [n for n, nd in enumerate(nodes) if ql in str(nd[5]).lower() or ql in str(nd[0]).lower()], 'substring'

def impact(data, q, depth=2, texts=None):
    """{query, matched, seeds, upstream, downstream, tests, areas, broken, cycles}: rows = {node, depth, via, edge}; containment
    ('has') is never walked; a seed's own file parts are not its neighbours."""
    nodes, edges, files = data['nodes'], data['edges'], [f['id'] for f in data['files']]
    seeds, how = impact_seeds(data, q)
    ss = set(seeds)
    out, inn = defaultdict(list), defaultdict(list)
    for e in edges:
        if e[2] != 'has':
            out[e[0]].append((e[1], e)); inn[e[1]].append((e[0], e))
    def walk(adj):
        seen, rows, q2 = dict.fromkeys(seeds, 0), [], deque(seeds)
        while q2:
            u = q2.popleft()
            if seen[u] >= depth:
                continue
            for v, e in adj[u]:
                if v not in seen:
                    seen[v] = seen[u] + 1
                    rows.append({'node': v, 'depth': seen[v], 'via': u, 'edge': e[2], 'why': e[3]})
                    q2.append(v)
        return rows
    up, down = walk(inn), walk(out)
    desc = lambda n: {'id': nodes[n][5], 'label': nodes[n][0], 'kind': nodes[n][1], 'file': files[nodes[n][2]], 'line': nodes[n][3]}
    show = lambda rows: [dict(desc(r['node']), depth=r['depth'], edge=r['edge'], via=nodes[r['via']][0], why=r['why']) for r in rows]
    touched = ss | {r['node'] for r in up} | {r['node'] for r in down}
    tfiles = sorted({files[nodes[n][2]] for n in touched if TESTF.search(files[nodes[n][2]])})
    sfiles = sorted({files[nodes[n][2]] for n in seeds if not files[nodes[n][2]].startswith('(')})
    # an area that names the file (a file query) or the part (a name query) tests it; a part's file named everywhere is no evidence
    code, rxs = area_texts(texts or {}), [(s, file_rx(s, files)) for s in sfiles] if how == 'file' else []
    for f, t in (texts or {}).items():
        t = code.get(area_of(f), t) if AREA_RX.match(f) else t
        if TESTF.search(f) and (any(rx.search(t) for s, rx in rxs if s != f) if how == 'file' else any(part_hit(nodes[n], t) for n in seeds)):
            tfiles = sorted(set(tfiles) | {f})
    areas = sorted({area_of(f) for f in tfiles if AREA_RX.match(f)})
    broken = [it for it in data['issues'] + data.get('deliberate', []) if it.get('node') in touched or q.lower() in str(it.get('text', '')).lower()]
    entry = ('event', 'slash', 'human', 'timer', 'row', 'cmd', 'file', 'config', 'state', 'ext', 'outcome')
    orphan = [desc(n) for n in seeds if not inn[n] and nodes[n][1] not in entry and how != 'file']
    deaf = [desc(n) for n in seeds if nodes[n][1] in ('event', 'timer', 'slash') and not out[n]]
    cyc = [{'label': c['label'], 'kind': c['kind'], 'bound': c.get('bound', ''), 'nodes': len(c['nodes'])} for c in data['cycles'] if ss & set(c['nodes'])]
    return {'query': q, 'matched': how, 'depth': depth, 'seeds': [desc(n) for n in seeds], 'files': sfiles, 'upstream': show(up), 'downstream': show(down),
            'tests': tfiles, 'areas': areas, 'broken': [{'code': it['code'], 'text': it['text']} for it in broken],
            'unreachable': orphan, 'unhandled': deaf, 'cycles': cyc}

def by_file(rows, cap=8):
    """'a.py 3, b.py 1, + N file(s)': impact rows counted per file, the most first."""
    n = Counter(x['file'] for x in rows).most_common()
    return ', '.join(f'{f} {c}' for f, c in n[:cap]) + (f', + {len(n) - cap} file(s)' if len(n) > cap else '')

def print_impact(r, rep, cap=12):
    """Prints an impact: a file's callers and callees counted per file, a part's as rows (cap a side); every row goes to the report file."""
    if not r['seeds']:
        print(f"impact {r['query']}: no node matches (a file path or name, a function, a command such as 'bossy.py supervise', a config key, a hook or an event)")
        return 1
    print(f"impact {r['query']}: {len(r['seeds'])} node(s) by {r['matched']} in {', '.join(r['files'][:6]) or '(pseudo)'}{' ...' if len(r['files']) > 6 else ''}; depth {r['depth']}")
    for title, rows, top in (('upstream (what triggers, calls or reads it)', r['upstream'], 8), ('downstream (what it calls, writes or affects)', r['downstream'], 3)):
        whole = r['matched'] == 'file' or len(rows) > cap
        rep.say(f'{title}: {len(rows)}' + (f": {by_file(rows, top)}" if whole and rows else ''))   # callers are what a change breaks
        for x in sorted(rows, key=lambda x: (x['depth'], x['file'], x['line'])):
            (rep.keep if whole else rep.say)(f"  {x['depth']} {x['kind']} {x['label']} ({x['file']}:{x['line']}) {x['edge']} · via {x['via']}")
    rep.say(f"tests: {len(r['tests'])} file(s){': python -X utf8 kitlib/tests/kit_tests.py --area ' + ','.join(r['areas']) if r['areas'] else ''}")
    say_why(rep, r.get('why', []))
    for x in [t for t in r['tests'] if not AREA_RX.match(t)][:8]:
        rep.say(f'  {x}')
    for title, rows, fmt in (('broken chains', r['broken'], lambda x: f"{x['code']} {x['text']}"),
                             ('unreachable (nothing triggers it)', r['unreachable'], lambda x: f"{x['kind']} {x['label']} ({x['file']}:{x['line']})"),
                             ('a trigger with no handler', r['unhandled'], lambda x: f"{x['kind']} {x['label']} ({x['file']}:{x['line']})"),
                             ('cycles through it', r['cycles'], lambda x: f"{x['kind']} {x['label']}{' bound ' + x['bound'] if x['bound'] else ''} ({x['nodes']} nodes)")):
        (rep.say if rows else rep.keep)(f'{title}: {len(rows)}')
        for i, x in enumerate(rows):
            (rep.say if i < cap else rep.keep)('  ' + fmt(x))
    return 0

def say_why(rep, why):
    """A pick's reasons: what the author must act on is printed, one plain reason per file goes to the report file."""
    for w in why:
        (rep.say if WHY_ACT.match(w) else rep.keep)(f'  {w}')

def cmd_impact(kit, flags):
    """Execute `--impact` / `--impact-diff` query against kit flow graph and write branch receipt."""
    try:
        depth = int(flags.get('--depth') or 2)
    except ValueError:
        print('flow --impact: --depth takes a number', file=sys.stderr)
        return 2
    k = load(kit)
    data, texts = page_data(k, []), {f: k.texts.get(f, '') for f in k.files}
    if not flags.get('--depth') and impact_seeds(data, flags['--impact'])[1] == 'file':
        depth = 1   # a whole file at depth 2 reaches most of the suite (buildy.js: 60 of 71 areas)
    r = impact(data, flags['--impact'], max(1, depth), texts)
    # a part (function, verb) covers no whole file: only a file query or --impact-diff writes a receipt; a file's areas: pick_areas
    note = 'receipt: none (a part, not a file: --impact <file> or --impact-diff)'
    if r['matched'] == 'file':
        mb, picks = merge_base(kit), {}
        for f in r['files']:
            picks[f] = pick_areas(kit, data, texts, f, mb)
        r['areas'], r['why'] = sorted({a for p in picks.values() for a in p[0]}), [w for p in picks.values() for w in p[1]]
        note = NO_RECEIPT if '--no-receipt' in flags else write_receipt(kit, r['query'], {f: p[0] for f, p in picks.items()}, r['downstream'])
    if '--json' in flags:
        print(json.dumps(dict(r, receipt=note), indent=1))
        return 0 if r['seeds'] else 1
    rep = Report('impact-' + r['query'], kit, '--all' in flags)   # the whole path: every skill has a SKILL.md
    rc = print_impact(r, rep)
    if rc == 0 or r['matched'] == 'file':
        rep.say(note)
    rep.end()
    return rc

# ---- receipt: what the kit's git hooks check (.githooks; bossy kit-admin.md "Before every push")
NO_RECEIPT = 'receipt: none (--no-receipt: a reviewer\'s query never writes the author\'s branch receipt)'

def receipt_file(kit, branch):
    return osp.join(kit_path('work', kit=main_clone(kit)), 'impact', re.sub(r'[^\w.-]', '-', branch) + '.json')

def blobs(kit, paths):
    """{path: the blob git add would store ('' = deleted)}."""
    have = [p for p in paths if osp.isfile(osp.join(kit, p))]
    rc, out, _ = run(['git', '-C', kit, 'hash-object', '--stdin-paths'], stdin='\n'.join(have)) if have else (0, '', '')
    ids = dict(zip(have, out.split())) if rc == 0 else {}
    return {p: ids.get(p, '') for p in paths}

def write_receipt(kit, query, file_areas, downstream, gap=None):
    """Appends {at, head, query, files: {path: blob}, fileAreas: {path: [area]}, downstream, areas[, gap]} to the branch's receipt file (last 60 kept)."""
    rc, branch, _ = git(kit, 'rev-parse', '--abbrev-ref', 'HEAD', timeout=kit_param('flow.gitTimeoutSec'))
    files = [f for f in file_areas if not f.startswith('(')]
    areas = sorted({a for f in files for a in file_areas[f]})
    if rc or branch in ('', 'HEAD') or not files:
        return 'receipt: none (no branch or no file)'
    p = receipt_file(kit, branch)
    old, _ = load_json(p)
    rows = (old or {}).get('receipts') or []
    rows.append({'at': kit_stamp(), 'head': git(kit, 'rev-parse', 'HEAD', timeout=kit_param('flow.gitTimeoutSec'))[1], 'query': query, 'files': blobs(kit, files), 'fileAreas': {f: file_areas[f] for f in files},
                 'downstream': [f"{x['kind']} {x['label']} ({x['file']}:{x['line']})" for x in downstream[:60]], 'areas': areas})
    if gap:
        rows[-1]['gap'] = {k: v for k, v in gap.items() if k != 'units'} | {'units': gap['units'][:30]}
    os.makedirs(osp.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as fh:
        json.dump({'branch': branch, 'receipts': rows[-60:]}, fh, indent=1)
    return f"receipt: {p} ({len(files)} file(s))"

def cmd_impact_diff(kit, flags):
    """--impact-diff [--base <ref>] [--json] [--no-receipt (a reviewer; the guard adds it for revy)]: every file changed since the merge-base (+ untracked), one receipt, its picked areas
    (pick_areas; kitlib/tests/kit_tests.py with no --area runs them)."""
    base = flags.get('--base') or 'origin/main'
    rc, mb, err = git(kit, 'merge-base', 'HEAD', base, timeout=kit_param('flow.gitTimeoutSec'))
    mb, fb = mb.strip(), []
    if rc:   # no base ref (a fresh clone, no fetch): the working-tree diff against HEAD, said once (kitty-kit-5)
        if git(kit, 'rev-parse', '--verify', 'HEAD', timeout=kit_param('flow.gitTimeoutSec'))[0]:
            print(f'flow --impact-diff: no merge-base with {base} and no HEAD: {err[:200]}', file=sys.stderr)
            return 2
        mb, fb = 'HEAD', [f'WARN no merge-base with {base} ({err.strip()[:120]}): picked from the working-tree diff against HEAD']
        base = f'HEAD (no {base})'
    changed = sorted(set(git(kit, '-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', mb)[1].split('\n') +
                         git(kit, '-c', 'core.quotepath=off', 'ls-files', '--others', '--exclude-standard')[1].split('\n')) - {''})
    if not changed:
        print(json.dumps({'base': base, 'changed': 0, 'areas': [], 'why': fb, 'receipt': ''}) if '--json' in flags else f'impact-diff: nothing changed since {base}')
        return 0
    k = load(kit)
    data, texts = page_data(k, []), {f: k.texts.get(f, '') for f in k.files}
    fa, why, down = {}, list(fb), []
    for f in changed:
        r = impact(data, f, 1, texts)
        fa[f], w = pick_areas(kit, data, texts, f, mb, r)
        why += w
        down += r['downstream']
    areas = sorted({a for x in fa.values() for a in x})
    try:   # tests.policy gap check (crafty testing.md Test policy): changed code lines no check runs or names; the push gate reads it
        gap = diff_gap(kit, data, texts, changed, mb)
    except (OSError, ImportError, AttributeError, KeyError, ValueError, IndexError, TypeError):
        gap = None
    if gap and gap.get('renamed'):   # a rename's one-time proof: this pick's green run, no new test
        why.append(f"RENAME {gap['renamed']} changed line(s) only rename what they call ({len(gap['renames'])} def rename(s)"
                   + ''.join(f', {o} -> {n}' for o, n in list(gap['renames'].items())[:6]) + ', or by-name lookups made direct): proof = these areas green')
    if gap and gap['gap']:
        why.append(f"GAP {gap['gap']} of {gap['lines']} changed code line(s) no check runs or names ({gap['pct']} % covered): "
                   + ', '.join(gap['units'][:8]) + ': add a case to the area that owns each')
    note = NO_RECEIPT if '--no-receipt' in flags else write_receipt(kit, f'diff {base}', fa, down, gap)
    if '--json' in flags:
        print(json.dumps({'base': base, 'changed': len(changed), 'areas': areas, 'why': why, 'receipt': note, 'gap': gap}))
        return 0
    rep = Report('impact-diff', kit, '--all' in flags)
    rep.say(f"impact-diff: {len(changed)} file(s) since {base}; downstream {len(down)}; tests (kitlib/tests/kit_tests.py picks them): {fmt.names(areas) or 'no area'}")
    if len(areas) > 6:
        rep.keep(f"areas: {','.join(areas)}")
    say_why(rep, why)
    rep.say(note)
    rep.end()
    return 0

def is_doc(path):
    """A doc-only file (.md, kit.example.json): read by many parts, run by none."""
    return path.endswith('.md') or osp.basename(path) == 'kit.example.json'

AREA_RX = re.compile(r'kitlib/tests/[^/]+/test_(\w+)\.py$')   # an area = kitlib/tests/<marker>/test_<name>.py, named <name> with _ as -
LIST_AREA = 'kit-tests-runner'   # checks that kit_tests.py lists every area
_AREA_TEXTS = {}

def area_texts(texts):
    """{area: its test file's code}: the header comment dropped (every header's Usage line names kitlib/tests/kit_tests.py, no use of it)."""
    if _AREA_TEXTS.get('of') is not texts:   # one cache per texts dict (held, so its id is never reused)
        _AREA_TEXTS.update({'of': texts, 'code': {area_of(f): re.sub(r'\A\s*("""|\'\'\').*?\1', '', t, count=1, flags=re.S)
                                                  for f, t in texts.items() if AREA_RX.match(f)},
                            'path': {area_of(f): f for f in texts if AREA_RX.match(f)}, 'mods': _TS.pkg_modules(texts)})
    return _AREA_TEXTS['code']

def area_of(path):
    """The area of a test file (test_local_env_2.py -> local-env-2), else None."""
    m = AREA_RX.match(path)
    return m.group(1).replace('_', '-') if m else None

def area_path(texts, a):
    """The test file of area a ('' when none)."""
    area_texts(texts)
    return _AREA_TEXTS['path'].get(a, '')

def file_rx(path, files):
    """How a test names a file: its basename, or dir/basename when another kit file shares the basename (SKILL.md, reference.md)."""
    b = osp.basename(path)
    tail = '/'.join(path.split('/')[-2:]) if sum(1 for f in files if osp.basename(f) == b) > 1 else b
    return re.compile(r'(?<![\w.-])' + re.escape(tail) + r'(?![\w-])')

_low = functools.lru_cache(512)(str.lower)

def part_hit(nd, text):
    """A test names a part: a verb as `<script> <verb>` / `$Script <verb>` with the script named, a python function as name(, else its label.
    A plain `in` first: a pick asks this some 100,000 times, and most answers are no."""
    lab = str(nd[0])
    if lab[:-1] not in text if lab.endswith('()') and ' ' not in lab else any(w not in _low(text) for w in lab.lower().split(' ', 1)):
        return False
    if nd[1] == 'cmd' and ' ' in lab:
        s, v = lab.split(' ', 1)
        return bool(re.search(r'(?<![\w.-])' + re.escape(s) + r'(?![\w-])', text, re.I) and
                    re.search(r'(?:\$\w+|' + re.escape(s) + r"""['"]?\)?)\s+""" + re.escape(v) + r'(?![\w-])', text, re.I))
    if lab.endswith('()'):
        return bool(re.search(r'(?<![\w-])' + re.escape(lab[:-2]) + r'\(', text))   # t.sec_check( in a test's python
    return bool(re.search(r'(?<![\w.-])' + re.escape(lab) + r'(?![\w-])', text, re.I))

def named_areas(texts, path):
    """The test areas whose file names path (file_rx) or is it (a removed or renamed test file: none, its area is gone)."""
    rx = file_rx(path, list(texts))
    return sorted({area_of(path)} if AREA_RX.match(path) and path in texts else set()) + sorted({a for a, t in area_texts(texts).items() if osp.basename(path) in t and area_path(texts, a) != path and rx.search(t)})

def is_code(path):
    """A code file outside kitlib/tests, as the push gate counts them (kit_admin.impact_gate)."""
    return (path.endswith((*CODE_EXT, '.mjs', '.cjs')) or path.startswith('.githooks/')) and not path.startswith('kitlib/tests/')   # ref-ok: file endings, no script path

def topic_areas(texts, path):
    """The areas named after code file path: test_<module>[_<topic>].py of its package (lint NAME-TESTPREFIX's rule)."""
    at = area_texts(texts)
    mods, p = _AREA_TEXTS['mods'], path.split('/')
    mine = (p[1], p[-1][:-3].strip('_')) if path in texts and path.endswith('.py') and len(p) > 2 else None
    return sorted(a for a in at if mine and mine[1] in mods.get(mine[0], ()) and _TS.tested_module(area_path(texts, a), mods) == mine)

def own_areas(texts, path):
    """The areas that test code file path itself: those named after it, else those whose test loads it or names the file ([]: none)."""
    from bossy.lib.kit_admin import loads_module
    return topic_areas(texts, path) or sorted({a for a, t in area_texts(texts).items() if loads_module(path, t)} | set(named_areas(texts, path)))

_LOADS = {}

def _loads(texts):
    """{file: (the kit .py files it imports anywhere, those it imports at its top, those it names as a whole string: a script it starts,
    kitfn / importorskip / plugin by name)} of every python text, read from its syntax tree."""
    if _LOADS.get('of') is texts:
        return _LOADS['by']
    import ast
    code = [f for f in texts if f.endswith('.py') and not AREA_RX.match(f)]
    mods, names = defaultdict(set), defaultdict(set)
    for f in code:
        parts = f[:-3].removesuffix('/__init__').split('/')
        for i in range(len(parts)):   # every dotted tail: a test and a skill script put different folders on sys.path
            mods['.'.join(parts[i:])].add(f)
        names[osp.basename(f)].add(f)
    by = {}
    for f, t in texts.items():
        if not f.endswith('.py'):
            continue
        try:
            tree = ast.parse(t)
        except (SyntaxError, ValueError):
            continue

        def imported(nodes, f=f):
            out = set()
            for n in nodes:
                if isinstance(n, ast.Import):
                    for a in n.names:
                        out |= mods.get(a.name, set())
                elif isinstance(n, ast.ImportFrom):
                    base = f.split('/')[:-n.level] if n.level else []
                    base = '.'.join([*base, *([n.module] if n.module else [])])
                    for name in (base, *(f'{base}.{a.name}' for a in n.names)):
                        out |= mods.get(name, set())
            return out
        said = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and 0 < len(n.value) < 120 and ' ' not in n.value:
                v = n.value.replace('\\', '/')
                got = names.get(v.rsplit('/', 1)[-1], set())
                said |= {g for g in got if g.endswith(v)} if '/' in v else got
                if '.' in v:   # 'pkg.lib.mod' and a hook table's 'pkg.lib.mod:function'
                    said |= mods.get(v.partition(':')[0], set())
                if AREA_RX.match(f):   # a test that puts a folder on sys.path names the bare module
                    said |= names.get(f'{v}.py', set())
                said |= {g for g in names.get(f'kitbag_{v}.py', ())}
        by[f] = imported(ast.walk(tree)), imported(tree.body), said
    _LOADS.update({'of': texts, 'by': by})
    return by

def load_readers(texts, path):
    """The areas whose test can load path: what it imports or names, every import below that, and the scripts those name (their imports too).
    None: unknown, so the wide rule holds (not python, an adapter or vendor picked by name, shared test setup loads it, nothing names it)."""
    if not path.endswith('.py') or path.startswith('kitlib/tests/') or re.search(r'(^|/)(adapters|vendors)/', path):
        return None
    by = _loads(texts)

    def below(start):
        seen, todo = set(), list(start)
        while todo:
            f = todo.pop()
            if f not in seen:
                seen.add(f)
                todo += by.get(f, ((), (), ()))[0]
        return seen
    shared = below({g for f, v in by.items() if f.startswith('kitlib/tests/') and not AREA_RX.match(f) for g in v[1]})
    if path in shared or not any(path in v[0] or path in v[2] for f, v in by.items() if f != path):
        return None
    got = set()
    for f, v in by.items():
        if not AREA_RX.match(f):
            continue
        direct = below(v[0] | v[2])
        if path in direct or path in below({g for d in direct for g in by.get(d, ((), (), ()))[2]}):
            got.add(area_of(f))
    return got

def reach_areas(kit, data, texts, path, mb):
    """Every area a change of path since mb can reach, never cut to kitTests.maxAreas (the reuse key: kit_admin._change_pick); None: any area.
    Shared by all: kitlib/_kit but its vendors, a .json _kit loads (config defaults, registries), a code file over the cap's own areas. Else who names,
    loads or calls it, the areas whose test can load it (load_readers; unknown: its callers and every area with real tests), who the coverage map saw run a changed part (a part it lacks: any part of the file) and, for an area or a file the
    map never captured or captured with another test file, who reaches it over two calls."""
    lib = [f for f in texts if f.startswith('kitlib/_kit/') and '/vendors/' not in f]
    if path in lib or path.startswith('kitlib/_kit/') and path not in texts or path.endswith('.json') and any(osp.basename(path) in texts[f] for f in lib):
        return None
    if path.endswith('.md') or path.startswith('kitlib/tests/'):
        return []
    own = {*own_areas(texts, path), *named_areas(texts, path)} if is_code(path) else set(named_areas(texts, path))
    if is_code(path) and len(own) > int(kit_param('kitTests.maxAreas')):
        return None
    far, m = set(impact(data, path, 2, texts)['areas']), load_map('kit', kit)
    readers = load_readers(texts, path) if is_code(path) else None
    if readers is None:
        near = own | set(impact(data, path, 1, texts)['areas'])
        if is_code(path):   # a real test may start a child process, which the coverage map does not trace
            near |= {a for a, t in area_texts(texts).items() if 'mark.real' in t}
    else:   # N656: only what an area's test can load, so a leaf file of another skill keeps the other areas' green runs
        ran_any = {m['area'][i] for u, ids in m['by'].items() if u.startswith(path + '#') for i in ids} if m else set()
        near = own | readers | (ran_any & set(area_texts(texts)))   # and who was seen running any part of it
    if not m or not is_code(path):
        return sorted(near | far)
    cu = changed_units(kit, data, path, mb)
    us = cu if all(u in m['by'] for u in cu) else [u for u in m['by'] if u.startswith(path + '#')]
    ran = {m['area'][i] for u in us for i in m['by'][u]} & set(area_texts(texts))
    if us and far - near - ran:   # an area whose test file changed since the map was built: its row is another test's
        held = {}   # the tree their rows ran on -> areas
        for a in (far - near - ran) & set(m['area'].values()) - set(m.get('late') or ()):
            held.setdefault((m.get('trees') or {}).get(a), set()).add(a)
        for t, them in held.items():
            rc, out, _ = git(kit, 'diff', '--name-only', t, '--', 'kitlib/tests') if t else (1, '', '')
            far -= set() if rc else them - {area_of(f) for f in out.split('\n') if AREA_RX.match(f)}
    return sorted(near | ran | far)

def merge_base(kit, base='origin/main', fallback=''):
    return proc.merge_base(kit, base, fallback=fallback, timeout=kit_param('flow.gitTimeoutSec'))

_RENAMES = {}

def renamed_from(kit, mb, path):
    """The old path of a file git sees as renamed since mb (a moved file: only its edited lines count as changed), else ''."""
    if (kit, mb) not in _RENAMES:
        out = git(kit, '-c', 'core.quotepath=off', 'diff', '--name-status', '-M', '-C', mb)[1] if mb else ''
        _RENAMES[(kit, mb)] = {p[2]: p[1] for p in (ln.split('\t') for ln in out.split('\n')) if len(p) == 3 and p[0][:1] in 'RC'}   # C: moved, the old path kept as a forwarder
    return _RENAMES[(kit, mb)].get(path, '')

def diff_u0(kit, mb, path):
    """git diff -U0 of path since mb; a renamed file is diffed against its old path."""
    old = renamed_from(kit, mb, path) if mb else ''
    out = git(kit, '-c', 'core.quotepath=off', 'diff', '-U0', *(['-M', '-C', mb, '--', old, path] if old else ['--no-renames', mb, '--', path]))[1] if mb else ''
    return ''.join(s for s in re.split(r'(?m)^(?=diff --git )', out) if re.search(r'(?m)^\+\+\+ b/' + re.escape(path) + r'$', s)) if old else out   # the old path's own edit (a forwarder) is not this file's

def hunks(diff):
    """[(new start, new count)] of the @@ hunk headers of a diff (no count: 1)."""
    return [(int(m.group(1)), int(m.group(2) or 1)) for m in re.finditer(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', diff or '', re.M)]

def hunk_lines(kit, mb, path):
    """The new-side lines git diff -U0 changes in path since mb (a pure deletion: the line before it, git's +N,0)."""
    return [ln for s, n in hunks(diff_u0(kit, mb, path)) for ln in range(s, s + max(1, n))]

DEF_LINE = re.compile(r'^[-+]\s*(?:async\s+)?def\s+(\w+)\s*(\(.*?)\s*$')

def def_dumps(src):
    """{name: ast dump of its args + body} of every function in a python text ({} when it does not parse)."""
    import ast
    try:
        tree = ast.parse(src or '')
    except (SyntaxError, ValueError):
        return {}
    return {n.name: ast.dump(n.args) + ast.dump(ast.Module(n.body, [])) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

def diff_renames(kit, mb, paths):
    """{old: new} python function renames since mb: one file's diff removes `def old(<sig>` and adds `def new(<sig>` (same signature,
    one of each per signature) and both bodies match once every found rename is swapped (new logic under a new name is no rename)."""
    cand, dumps = {}, {}
    for p in (p for p in paths if p.endswith('.py')):
        gone, made = defaultdict(list), defaultdict(list)
        for ln in diff_u0(kit, mb, p).split('\n'):
            if (m := DEF_LINE.match(ln)) and not ln.startswith(('---', '+++')):
                (gone if ln[0] == '-' else made)[m.group(2)].append(m.group(1))
        for sig, olds in gone.items():
            o, n = [x for x in olds if x not in made[sig]], [x for x in made[sig] if x not in olds]
            if len(o) == 1 and len(n) == 1:
                cand[o[0]] = n[0]
                if p not in dumps:
                    dumps[p] = (def_dumps(git(kit, 'show', f'{mb}:{renamed_from(kit, mb, p) or p}')[1]), def_dumps(read(osp.join(kit, p))))
                dumps.setdefault('of', {})[o[0]] = p
    rx = re.compile("'(" + '|'.join(map(re.escape, cand)) + ")'") if cand else None
    out = {}
    for o, n in cand.items():
        was, now = dumps[dumps['of'][o]]
        if o in was and n in now and rx.sub(lambda x: f"'{cand[x.group(1)]}'", was[o]) == now[n]:
            out[o] = n
    return out

def rename_lines(diff, renames):
    """New-side line numbers of a -U0 diff whose change only renames what it calls: an added line equal to a removed line of its
    hunk once every old name ({old: new}, word-bounded) is swapped."""
    rx = re.compile(r'(?<![\w-])(' + '|'.join(map(re.escape, sorted(renames, key=len, reverse=True))) + r')(?!\w)') if renames else None
    out = set()
    for h in re.split(r'(?m)^(?=@@ )', diff):
        if not (m := re.match(r'@@ -\S+ \+(\d+)(?:,\d+)? @@', h)):
            continue
        body = h.split('\n')[1:]
        old = [rx.sub(lambda x: renames[x.group(1)], x[1:]) if rx else x[1:] for x in body if x.startswith('-')]
        raw = [x[1:] for x in body if x.startswith('-')]
        for j, b in enumerate(x[1:] for x in body if x.startswith('+')):
            i = next((i for i, a in enumerate(old) if a is not None and raw[i] != b and a == b), None)
            if i is not None:   # each removed line twins one added line
                old[i] = None
                out.add(int(m.group(1)) + j)
    return out

def json_keys(text, lines):
    """The dotted key paths of a pretty-printed JSON text that hold the given lines (a key's line: that key; an array item: its key)."""
    want, out, stack, depth = set(lines), set(), [], 0   # stack: (depth, key); an array adds depth, never a key
    for i, line in enumerate(text.split('\n'), 1):
        m = re.match(r'\s*"([^"]+)"\s*:', line)
        stack = [(d, k) for d, k in stack if d < depth] + ([(depth, m.group(1))] if m else [])
        if i in want and stack:
            out.add('.'.join(k for _, k in stack))
        bare = STR.sub('""', line)
        depth += bare.count('{') + bare.count('[') - bare.count('}') - bare.count(']')
    return out

def key_areas(kit, texts, path, mb, cap):
    """A config defaults file: per changed key path, the areas naming it (or its last two segments) plus the areas of the non-hub code
    files reading it; a key every area uses: its cap smallest areas."""
    text = texts.get(path) or read(osp.join(kit, path))
    names, why = {}, []
    for key in sorted(json_keys(text, hunk_lines(kit, mb, path))):
        segs, hit = key.split('.'), set()
        for n in range(len(segs), 0, -1):   # the key, else its nearest parent some test or reader names
            p = segs[:n]
            # a lone top-level name only when distinctive (worktreeRoots, not tests)
            rxs = [re.compile(r'(?<![\w.-])' + re.escape(x) + r'(?![\w-])') for x in {'.'.join(p), '.'.join(p[-2:])} if '.' in x or re.search(r'[a-z][A-Z_]', x)]
            hit = {(len(t), a) for a, t in area_texts(texts).items() if rxs and any(x.search(t) for x in rxs)}
            for f, t in texts.items():
                if rxs and not TESTF.search(f) and not is_doc(f) and f != path and any(x.search(t) for x in rxs) and len(na := named_areas(texts, f)) <= cap:
                    hit |= {(len(texts.get(area_path(texts, a), '')), a) for a in na}
            if hit:
                key = '.'.join(p)
                break
        if hit:
            names[key + (f' (smallest {cap} of {len(hit)})' if len(hit) > cap else '')] = {a for _, a in sorted(hit)[:cap]}
    picked = sorted({a for s in names.values() for a in s})
    why.append(f"{path}: {len(names)} changed key(s): " + ('; '.join(f"{k} -> {','.join(sorted(s))}" for k, s in sorted(names.items())) or 'no area names them'))
    return picked, why

DOC_NAME = r'(?:(?:[\w.-]+/)*[\w.-]+\.md(?:#[\w-]+)?|\b(?:README|AGENTS|ROUTER|LESSONS|SETUP|CLAUDE|STATE)\b)'
POINTER = re.compile(r'\[[^\]\n]*\]\((?:https?://|#|[\w./-]+\.md)[^)\n]*\)|' + DOC_NAME + r'''(?:[ \t]*,?[ \t]*("{1,2}|')[^"'\n]{1,60}\1|[ \t]+[A-Z][\w-]*(?:[ \t]+[a-z][\w-]*){0,2})*''')
PATH_LIT = re.compile(r'''(["'])(?:[\w./-]+/)?[\w.-]+\.md\1''')   # a doc path as a whole string literal: code opens that file

def pointer_bare(x):
    """A line with its pointers out (with up to 2 words after one, an emptied bracket or separator), spacing collapsed."""
    s = re.sub(r'\(\s*[;,]?\s*\)|\s*[;,]\s*(?=\))', '', re.sub(r'\x00(?:[ \t]+[a-z][\w-]*){0,2}', '', POINTER.sub('\x00', x)))
    return re.sub(r'\s+([:;,.)])', r'\1', re.sub(r'\s+', ' ', s)).strip()

def pointer_lines(old, new):
    """The pointers old -> new lines change when they change nothing else (a doc path literal is code: None), else None."""
    if not new or len(old) != len(new) or any(PATH_LIT.search(x) for x in old + new) or sorted(map(pointer_bare, old)) != sorted(map(pointer_bare, new)):
        return None
    return {m.group(0) for x in old + new for m in POINTER.finditer(x)}

def pointer_edit(kit, mb, path):
    """pointer_lines of path's diff since mb."""
    out = diff_u0(kit, mb, path)
    return pointer_lines([ln[1:] for ln in out.split('\n') if ln.startswith('-') and not ln.startswith('---')],
                         [ln[1:] for ln in out.split('\n') if ln.startswith('+') and not ln.startswith('+++')])

def inbound(data):
    """{node: the nodes with an edge into it} (has edges left out), built once per page data (pick_areas, kitbag_tests.py diff_gap)."""
    if '_inn' not in data:
        data['_inn'] = defaultdict(set)
        for e in data['edges']:
            if e[2] != 'has':
                data['_inn'][e[1]].add(e[0])
    return data['_inn']

def fns_of(nodes, fi):
    """The node ids of file fi's functions with an end line."""
    return [n for n, nd in enumerate(nodes) if nd[2] == fi and nd[1] == 'fn' and nd[6]]

def fns_at(nodes, fns, ln):
    """The functions of fns (node ids) whose lines hold line ln."""
    return [n for n in fns if nodes[n][3] <= ln <= nodes[n][6]]

def innermost(nodes, hold):
    """The shortest function of hold (node ids): the innermost one holding a line."""
    return min(hold, key=lambda n: nodes[n][6] - nodes[n][3])

def pick_areas(kit, data, texts, path, mb, r=None, stable=None, cover=True):
    """([area], [why line]) to run for one changed file: change_areas plus the file's own areas (own_areas) on every path, over
    kitTests.maxAreas too (_kit/proc.py). A code file only the graph ties to a test: a NO OWN AREA line."""
    got, why = change_areas(kit, data, texts, path, mb, r, stable, cover)
    if AREA_RX.match(path) and path in texts and LIST_AREA in area_texts(texts) and LIST_AREA not in got and git(kit, 'cat-file', '-e', f'{mb}:{path}')[0]:
        got, why = sorted({*got, LIST_AREA}), why + [f'{path}: a new test file: {LIST_AREA} checks that a set lists its area']
    if not is_code(path) or path not in texts or BUNDLE_SRC.match(path) or path == plugin('scaffold').SHARED:
        return got, why
    own = own_areas(texts, path)
    if not own and got:
        why = why + [f'NO OWN AREA {path}: no test is named after it, loads it or names it; only its callers\' areas run: {fmt.names(got)}']
    if not set(own) - set(got):
        return got, why
    return sorted({*got, *own}), why + [f'{path}: own area(s): {",".join(own)}']

def change_areas(kit, data, texts, path, mb, r=None, stable=None, cover=True):
    """([area], [why line]) a changed file's diff asks for: with a coverage map (cover, kitbag_tests.py cover_pick) the areas whose checks
    ran each changed function + guards; else the areas naming it or its graph neighbours (impact depth 1; a stable-tier area,
    kitbag_tests.py, only when it names the file: stable None = the live tier, set() = none); a hub (more than
    kitTests.maxAreas of them) narrows to its changed functions: diff hunks -> the functions holding them -> the areas naming those, their
    direct callers and the verbs they serve. A doc, or a code file whose diff only rewrites pointers (pointer_edit): only the areas
    naming it (over the cap: those quoting a changed pointer); kit.example.json: its changed keys (key_areas). A non-.md
    file or hunk no area names: a WARN line (add a case to the area that owns it)."""
    cap = int(kit_param('kitTests.maxAreas'))
    if (m := BUNDLE_SRC.match(path)):   # a workflow source: the areas of its bundle (rebuilt in the same change: lint BUNDLE-STALE)
        return pick_areas(kit, data, texts, f'workflows/{m.group(1)}.js', mb, stable=stable, cover=cover)
    sc = plugin('scaffold')
    if path == sc.SHARED:   # the shared prelude: the areas of every workflow that carries it (kitbag.py bundle refills them)
        areas, wfs, why = set(), sorted(sc.bundle_sources(kit)), []
        for wf in wfs:
            a, w = pick_areas(kit, data, texts, wf, mb, stable=stable, cover=cover)
            areas |= set(a)
            why += w
        return sorted(areas), [f'{path}: shared by {len(wfs)} workflow(s)'] + why
    if osp.basename(path) == 'kit.example.json':
        return key_areas(kit, texts, path, mb, cap)
    if not is_doc(path) and (ptr := pointer_edit(kit, mb, path)) is not None:   # a pointer rewrite runs no code: the areas naming the file, else those quoting a pointer
        na = named_areas(texts, path)
        if len(na) > cap:
            na = sorted(a for a, t in area_texts(texts).items() if any(p in t for p in ptr) or AREA_RX.match(path) and area_path(texts, a) == path)[:cap]
        return na, [f'{path}: pointer-only edit ({len(ptr)} pointer(s)): {len(na)} area(s) ' + ('name it or quote a pointer' if na else '(lint checks the pointers)')]
    graph = [] if is_doc(path) else (r or impact(data, path, 1, texts))['areas']   # a doc's graph reaches most of the suite
    named = set(named_areas(texts, path))
    whole = sorted(set(graph) | named)
    if cover and not is_doc(path):   # tests.policy kit (crafty testing.md Test policy): the checks that ran the changed functions + guards
        try:
            cov = cover_pick(kit, data, texts, path, mb, cap, whole, r, stable)
        except (OSError, ImportError, AttributeError, KeyError, ValueError, IndexError, TypeError):   # a broken map never narrows a pick
            cov = None
        if cov and not (load_map('kit', kit) or {}).get('late', set()) & set(area_texts(texts)):   # a removed area is never run again
            return cov
        if cov:   # some areas' rows are older and lost hits: the map adds areas, it leaves out none
            got, why = change_areas(kit, data, texts, path, mb, r, stable, cover=False)
            return sorted({*got, *cov[0]}), why + cov[1]
    if len(whole) <= cap:
        if stable is None:
            try:
                stable = plugin('tests').stable_tier(kit)
            except (OSError, ImportError, AttributeError):   # no kitbag_tests.py (a bare copy): no tier
                stable = set()
        held = sorted((set(graph) - named) & set(stable))   # graph only: the weekly full run covers a stable area (owner 2026-12-03)
        held = held if len(held) < len(whole) else []   # never no area for a file (the push gate: IMPACT no test area)
        whole = [a for a in whole if a not in held]
        return whole, ([f'{path}: {len(whole)} area(s) name or reach it'] if whole else [] if path.endswith('.md') else [f'WARN {path}: no area names it: add a case to the area that owns it']) + \
            ([f'{path}: stable tier, graph only, weekly full run: {",".join(held)}'] if held else [])
    if path.endswith('.md'):
        return [], [f'{path}: a doc {len(whole)} areas name (over kitTests.maxAreas {cap}): no area picked; lint checks it at commit']
    nodes, files = data['nodes'], [f['id'] for f in data['files']]
    fi = files.index(path) if path in files else -1
    fns = fns_of(nodes, fi)
    inn, parts, top, picked = inbound(data), set(), [], set()
    for ln in hunk_lines(kit, mb, path):
        hold = fns_at(nodes, fns, ln)
        if not hold:
            top.append(ln)
            continue
        # a nested helper (js_tdz's kind / scope / walk) is its outer function's part: its bare name pulled 9 areas (tidy-24)
        hold = [n for n in hold if not any(m != n and nodes[m][3] <= nodes[n][3] and nodes[n][6] <= nodes[m][6] for m in hold)] or hold
        inner = innermost(nodes, hold)
        parts |= set(hold) | {u for u in inn[inner] if nodes[u][1] in ('fn', 'cmd')}
    parts |= {u for p in list(parts) for u in inn[p] if nodes[u][1] == 'cmd' and nodes[u][2] == fi}   # the verbs a changed handler serves
    why, names = [], {}
    short = {p for p in parts if nodes[p][1] == 'fn' and len(str(nodes[p][0]).removesuffix('()')) < 5}   # walk( / run( match unrelated code: only when nothing else names a part
    for p in sorted(parts - short) + sorted(short):
        if p in short and any(names.values()):
            break
        hit = sorted((len(t), a) for a, t in area_texts(texts).items() if part_hit(nodes[p], t))
        if hit:   # a part every area uses (New-TestKit): its cap smallest areas, the idle essential run covers the rest
            names[str(nodes[p][0]) + (f' (smallest {cap} of {len(hit)})' if len(hit) > cap else '')] = {a for _, a in hit[:cap]}
    if top:   # lines outside a function (a script's main flow): the areas whose code names the file, its cap smallest
        hit = sorted((len(area_texts(texts).get(a, '')), a) for a in named_areas(texts, path))
        names[f"lines {','.join(map(str, sorted(set(top))[:6]))}" + (f' (smallest {cap} of {len(hit)})' if len(hit) > cap else '')] = {a for _, a in hit[:cap]}
    st_rx = re.compile(rf'{re.escape(osp.basename(path))}\W{{0,6}}selftest\b')   # the file's own selftest runs every gate it holds (learny-11: 24 FAIL drifted unpicked)
    if (parts or top) and (st := {a for a, t in area_texts(texts).items() if st_rx.search(t)}):
        names['selftest'] = st
    picked = sorted({a for s in names.values() for a in s})
    why.append(f"{path}: hub ({len(whole)} areas name it): {len(picked)} area(s) name its changed parts "
               + ('; '.join(f"{n} -> {','.join(sorted(s))}" for n, s in sorted(names.items()) if s) or '(none)'))
    if not picked:
        why.append(f'WARN {path}: no area names its changed parts: a case in the area that owns it')
    return picked, why


# ---- coverage: the coverage-map pick for one file and the diff's test gap (tests.policy; kitbag_tests.py builds the map)
def changed_units(kit, data, path, mb, skip=()):
    """{unit: changed line count} of one code file since mb (lines in skip left out): each line's innermost function (flow graph),
    else '(main)'."""
    files = [f['id'] for f in data['files']]
    fi = files.index(path) if path in files else -1
    nodes = data['nodes']
    fns = fns_of(nodes, fi)
    out = {}
    for ln in (x for x in hunk_lines(kit, mb, path) if x not in skip):
        hold = fns_at(nodes, fns, ln)
        u = f"{path}#{str(nodes[innermost(nodes, hold)][0]).removesuffix('()')}" if hold else f'{path}#(main)'
        out[u] = out.get(u, 0) + 1
    return out

def doc_lines(text):
    """Line numbers of a Python text that hold only a docstring, a comment or nothing: no code, so the gap never counts them."""
    norm = text.replace('\r\n', '\n')
    try:
        tree = ast.parse(norm)
    except SyntaxError:
        return set()
    lines = norm.split('\n')
    blines = [ln.encode('utf-8') for ln in lines]   # ast col_offset is UTF-8 byte offset
    doc_lns, code_lns = set(), set()
    for n in [tree] + [x for x in ast.walk(tree) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]:
        d = n.body[0] if n.body else None
        if isinstance(d, ast.Expr) and isinstance(d.value, ast.Constant) and isinstance(d.value.value, str) \
                and not blines[d.lineno - 1][:d.col_offset].strip() and blines[d.end_lineno - 1][d.end_col_offset:].strip()[:1] in (b'', b'#'):
            doc_lns.update(range(d.lineno, d.end_lineno + 1))
    skip_tok = (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER)
    try:
        for t in tokenize.generate_tokens(io.StringIO(norm).readline):
            if t.type in skip_tok or (t.type == tokenize.STRING and set(range(t.start[0], t.end[0] + 1)) <= doc_lns):
                continue
            code_lns.update(range(t.start[0], t.end[0] + 1))
    except tokenize.TokenError:
        return set()
    return (set(range(1, len(lines) + 1)) - code_lns) | doc_lns


def doc_skip(new_src, old_src, diff_u0):
    """New-side hunk lines in diff_u0 whose change only touches docstrings, comments or blanks (deleted / replaced code never skips)."""
    new_doc, old_doc = doc_lines(new_src), doc_lines(old_src)
    skip = set()
    for m in re.finditer(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', diff_u0, re.M):
        os_, oc = int(m.group(1)), 1 if m.group(2) is None else int(m.group(2))
        ns, nc = int(m.group(3)), 1 if m.group(4) is None else int(m.group(4))
        if set(range(os_, os_ + oc)) <= old_doc:
            if nc == 0:
                skip.add(ns)
            else:
                skip.update(ln for ln in range(ns, ns + nc) if ln in new_doc)
    return skip

_GUARD = {}

def guard_areas(kit):
    """Areas never tiered or removed: guard areas, a guard check, a check citing an owner or hard rule (once per process)."""
    key = osp.normcase(kit)
    if key not in _GUARD:
        _GUARD[key] = {a for a, why in keep_reasons(kit).items() if why != 'names no code file'}
    return _GUARD[key]

def cover_pick(kit, data, texts, path, mb, cap, whole=(), r=None, stable=None):
    """Coverage selection for one code file: (areas, why) when every changed unit has covering checks: those areas + the guard
    areas naming the file + the name / graph areas (whole) the map never ran (a partial map); else None (the name / graph pick)."""
    m = load_map('kit', kit)
    if not m or not path.endswith(CODE_EXT) or path.startswith('kitlib/tests/'):
        return None
    cu = changed_units(kit, data, path, mb)
    if not cu or any(u not in m['by'] for u in cu):
        return None
    hit = sorted({m['area'][i] for u in cu for i in m['by'][u]} & {a for f in texts if (a := area_of(f))})
    named = set(named_areas(texts, path))   # coverage drops only graph-only areas (a child process run is not traced)
    un = sorted(set(whole) - set(m['area'].values()))
    if not hit or len(un) > cap:   # nothing ran it / most areas never captured: the name / graph pick
        return None
    g = sorted((named | set(whole)) & guard_areas(kit))   # guards never drop out: a guard the graph reaches stays (child process runs are not traced)
    if len(hit) > cap:   # a hub: the name / graph pick, filled up to the cap with areas that ran it: those naming the file, guards, then the smallest
        got, why = change_areas(kit, data, texts, path, mb, r, stable, cover=False)
        at = area_texts(texts)
        add = sorted(set(hit) - set(got), key=lambda a: (a not in named, a not in g, len(at.get(a, '')), a))[:max(0, cap - len(got))]
        return sorted({*got, *add}), why + ([f"{path}: coverage: {len(hit)} areas ran its changed parts, added {','.join(sorted(add))}"] if add else [])
    return sorted(set(hit) | named | set(un) | set(g)), [f"{path}: coverage: {len(cu)} changed part(s) run by {len(hit)} area(s)"
                                                 + (f'; guards {",".join(g)}' if g else '') + (f'; not in the map {",".join(un)}' if un else '')]

_tree = functools.lru_cache(32)(ast.parse)   # a diff's units ask the same few files again and again

def def_source(src, fn):
    """The dedented source of the first def / class named fn (its last dotted part) in a Python text; '' = none or no parse."""
    norm = (src or '').replace('\r\n', '\n')
    try:
        tree = _tree(norm)
    except SyntaxError:
        return ''
    kinds, n = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef), tree
    for part in fn.split('.'):   # K.f: f in K's body, never a module-level f
        n = next((x for x in getattr(n, 'body', []) if isinstance(x, kinds) and x.name == part), None) if n else None
    n = n or next((x for x in py_nodes(tree) if isinstance(x, kinds) and x.name == fn.split('.')[-1]), None) if '.' not in fn else n
    lines = norm.split('\n')
    return '\n'.join(ln[n.col_offset:] for ln in lines[n.lineno - 1:n.end_lineno]) if n else ''


def moved_unit(kit, mb, m, f, fn, new_src):
    """'<old path>#fn' the map holds when fn came unchanged from another file at mb (a split: devtools.py -> devtools_render.py); else ''."""
    body = def_source(new_src, fn) if f.endswith('.py') and fn != '(main)' else ''
    for u in [u for u in (m or {}).get('by') or {} if body and u.endswith(f'.py#{fn}') and not u.startswith(f'{f}#')]:
        op = osp.join(kit, u.split('#', 1)[0])
        with contextlib.suppress(OSError), open(op, encoding='utf-8-sig', errors='replace') as fh:
            if def_source(fh.read(), fn):   # still defined there: a copy, never covered by the original's checks
                continue
        if def_source(git(kit, 'show', f"{mb}:{u.split('#', 1)[0]}")[1], fn) == body:
            return u
    return ''


def moved_as_is(kit, mb, changed, f, fn, new_src, cache):
    """True when fn's body (signature too) stood the same at mb in a changed .py file, f included: a pure move or de-dup, no new code
    (a move the coverage map never saw: moved_unit needs a map entry). cache: {path: source at mb}."""
    body = def_source(new_src, fn) if f.endswith('.py') and fn != '(main)' else ''
    for o in [x for x in changed if x.endswith('.py')] if body else []:
        if o != f:
            with contextlib.suppress(OSError), open(osp.join(kit, o), encoding='utf-8-sig', errors='replace') as fh:
                if def_source(fh.read(), fn):
                    continue   # still defined there: a copy, never a move
        if o not in cache:
            cache[o] = git(kit, 'show', f'{mb}:{renamed_from(kit, mb, o) or o}')[1]
        if def_source(cache[o], fn) == body:
            return True
    return False


def verb_runs(data, fi, fn, src, at):
    """True when a test runs a verb within 3 call hops of fn (calls / impl upstream; fn passed as a value, as timed(.., fn) or a
    module-level RULES = [fn]: the functions of its file naming it or that name): a subprocess run the coverage capture never traces."""
    nodes, inn = data['nodes'], data['_inn']
    own = {k for k, nd in enumerate(nodes) if nd[2] == fi and nd[1] == 'fn' and str(nd[0]).removesuffix('()') == fn}
    todo = {c for k in own for c in inn.get(k, ()) if nodes[c][1] in ('fn', 'cmd')}
    if own and not todo:
        lines, rx = (src or '').replace('\r\n', '\n').split('\n'), re.compile(r'(?<![\w.])' + re.escape(fn) + r'(?!\w)')
        refs = [i for i, ln in enumerate(lines, 1) if rx.search(ln.split('#', 1)[0]) and not re.match(r'\s*(async\s+)?def\s', ln)]
        for i in [i for i in refs if (m := re.match(r'([A-Z_][A-Z0-9_]*)\s*=', lines[i - 1]))]:   # RULES = [fn]: the readers of RULES
            refs += [j for j, ln in enumerate(lines, 1) if j != i and re.search(r'(?<![\w.])' + m.group(1) + r'(?!\w)', ln.split('#', 1)[0])]
        fns = [k for k in fns_of(nodes, fi) if k not in own]
        todo = {innermost(nodes, hold) for ln in refs if (hold := fns_at(nodes, fns, ln))}
    seen, depth = set(), {k: 1 for k in todo}
    while todo and len(seen) < 400:
        k = todo.pop()
        seen.add(k)
        if nodes[k][1] == 'cmd':
            if any(part_hit(nodes[k], t) for t in at.values()):
                return True
            continue
        if depth[k] < 3:   # a verb further up is no proof it runs fn
            up = {c for c in inn.get(k, ()) if nodes[c][1] in ('fn', 'cmd')} - seen
            depth.update({c: depth[k] + 1 for c in up if c not in depth})
            todo |= up
    return False


def diff_gap(kit, data, texts, changed, mb):
    """Changed code lines: covered (a check ran the function, or ran it under its old name), named (no map entry: a test names it, a
    direct caller or the verb it serves: the hub pick's rule, kitbag_flow.py pick_areas; a map built before the function cannot hold
    it; a tested verb upstream: verb_runs), renamed (the line only applies function renames, kitbag_flow.py diff_renames: no new test; the impact pick's green run is
    the rename's one-time proof), gap (none of these). Docstring, comment and blank lines are no code lines (doc_lines)."""
    m = load_map('kit', kit)
    at, nodes, files = area_texts(texts), data['nodes'], [x['id'] for x in data['files']]
    inn = inbound(data)
    out = {'lines': 0, 'covered': 0, 'named': 0, 'renamed': 0, 'moved': 0, 'gap': 0, 'units': [], 'renames': {}}
    code = [f for f in changed if f.endswith(CODE_EXT) and not f.startswith('kitlib/tests/') and osp.isfile(osp.join(kit, f))]
    was_src = {}
    rn = diff_renames(kit, mb, code) if mb else {}
    was = {v: k for k, v in rn.items()}
    for f in code:
        fi = files.index(f) if f in files else -1
        old = renamed_from(kit, mb, f)   # a moved file: the map knows its units by the old path
        diff = diff_u0(kit, mb, f) if mb else ''
        rl = rename_lines(diff, rn) if mb else set()
        if rl:
            out['lines'] += len(rl)
            out['renamed'] += len(rl)
            out['renames'] = rn
        with open(osp.join(kit, f), encoding='utf-8-sig', errors='replace') as fh:
            new_src = fh.read()
            old_src = git(kit, 'show', f'{mb}:{old or f}')[1] if mb and f.endswith('.py') else ''
            doc = doc_skip(new_src, old_src, diff) if f.endswith('.py') else set()   # docstring / comment lines: no code to cover
        hk = hunks(diff)
        gone = {s for s, n in hk if not n} - {ln for s, n in hk if n for ln in range(s, s + n)}
        # a pure deletion of whole defs adds no code line; one inside a surviving body removes logic: still counted
        cut = {s for s in gone if not any(nd[3] <= s < nd[6] for nd in nodes if nd[2] == fi and nd[1] == 'fn' and nd[6])}
        for u, n in changed_units(kit, data, f, mb, rl | doc | cut).items():
            fn = u.split('#', 1)[1]
            out['lines'] += n
            callers = [nodes[c] for k, nd in enumerate(nodes) if nd[2] == fi and nd[1] == 'fn' and str(nd[0]).removesuffix('()') == fn
                       for c in inn[k] if nodes[c][1] in ('fn', 'cmd')] if fn != '(main)' else []
            if m and (u in m['by'] or old and f'{old}#{fn}' in m['by'] or fn in was and f'{old or f}#{was[fn]}' in m['by']
                      or (mb and moved_unit(kit, mb, m, f, fn, new_src))):   # moved unchanged from another file: covered under its old path
                out['covered'] += n
            elif (fn == '(main)' and named_areas(texts, f)) or (fn != '(main)' and any(re.search(r'(?<![\w$.-])' + re.escape(fn) + r'(?![\w-])', t) for t in at.values())) \
                    or any(part_hit(c, t) for c in callers for t in at.values()):
                out['named'] += n
            elif mb and moved_as_is(kit, mb, changed, f, fn, new_src, was_src):
                out['moved'] += n
            elif fn != '(main)' and verb_runs(data, fi, fn, new_src, at):
                out['named'] += n
            else:
                out['gap'] += n
                out['units'].append(u)
    out['pct'] = round(100 * (out['lines'] - out['gap']) / out['lines'], 1) if out['lines'] else 100.0
    return out
