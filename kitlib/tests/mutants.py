"""mutants.py: kit_tests.py --mutants <spec.json>: does a test notice each small change (mutant) of the kit's code? Per mutant only the tests that ran
its function (the coverage map, kitbag.py tests coverage), then the test files the branch changed, up to the first failure, in one test slot
and one temp folder removed at the end. No file on disk changes; no receipt.
Usage: python -X utf8 <worktree>/kitlib/tests/kit_tests.py --mutants <spec.json> [--area a[,b]] (only tests of these areas; needed when the mutants reach over kitTests.maxAreas)
Inputs: spec = [{"name", "file": "kitlib/...py", "old": <text found once>, "new"}]; more tests for one: "tests": ["kitlib/tests/...py::test_x"].
Outputs: a line per mutant: KILLED by <test, or the time limit> | SURVIVED <n> passed | NOT LOADED (only a child process runs that code, it runs unchanged there).
Exit codes: 0 all killed · 1 one survived, not loaded, or a killing test fails without a mutant too · 2 a bad spec, too many areas.
Sections: L14-41 plugin · L44-135 run"""
import json, os, re, sys
import os.path as osp

LIMIT = 600   # s per mutant: one may loop for ever
ENV = 'KIT_MUTANT'   # a mutant as JSON: this module is then pytest's plugin (-p mutants)
# ---- plugin: compiles one kit file with the change in memory, runs the covering tests first


class Plugin:
    def __init__(self, m):
        from importlib.machinery import SourceFileLoader as L
        self.first, whole = m['first'], L.get_code

        def get_code(loader, name):
            if not m.get('file') or osp.normcase(osp.abspath(loader.path)) != osp.normcase(osp.abspath(m['path'])):
                return whole(loader, name)
            with open(loader.path, encoding='utf-8') as fh:
                text = fh.read()
            with open(m['mark'], 'w', encoding='utf-8'):   # the change was loaded
                pass
            return compile(text.replace(m['old'], m['new']), loader.path, 'exec')
        L.get_code = get_code

    def pytest_collection_modifyitems(self, items):
        rank = {n: i for i, n in enumerate(self.first)}
        items.sort(key=lambda t: rank.get(t.nodeid.split('[')[0].replace('\\', '/'), len(rank)))


def pytest_configure(config):
    if PLUGIN and not config.pluginmanager.hasplugin('kit-mutant'):
        config.pluginmanager.register(PLUGIN, 'kit-mutant')


PLUGIN = Plugin(json.loads(os.environ.pop(ENV))) if os.environ.get(ENV) else None   # before any kit import; no test's child inherits it


# ---- run: spec -> tests per mutant -> kit_tests.run_pytest
def functions(text, at):
    """The names of the functions around offset at, innermost first; none: top-level code."""
    import ast
    line = text.count('\n', 0, at) + 1
    fs = [n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.lineno <= line <= n.end_lineno]
    return [n.name for n in sorted(fs, key=lambda n: -n.lineno)] or ['(main)']


def covering(file, names, cov, files, have):
    """The node ids of the tests that ran the innermost function the map knows, then, from each test file that runs this file, the tests
    newer than the map. A function newer than the map: the test files that name it. files: {area: [test file]}; have: {test file: text}."""
    by = (cov or {}).get('by') or {}
    ids = lambda i: [f"{f}::{cov['names'][i].split('[')[0]}" for f in files.get(cov['area'][i], [])]
    known = {n for i in (cov or {}).get('names') or () for n in ids(i)}
    runs = {n.split('::')[0] for u, tests in by.items() if u.startswith(file + '#') for i in tests for n in ids(i)}
    defs = {f'{f}::{n}' for f, s in have.items() for n in re.findall(r'(?m)^(?:async )?def (test_\w+)', s)}
    unit = next((u for u in (f'{file}#{n}' for n in names) if u in by), '')
    first = sorted(defs & {n for i in by.get(unit, ()) for n in ids(i)})
    named = [] if unit.endswith(f'#{names[0]}') else sorted(f for f, s in have.items() if re.search(rf'\b{re.escape(names[0])}\b', s))
    return [*first, *sorted(n for n in defs - known if n.split('::')[0] in runs), *named]


def read_spec(path, kit):
    """(mutants, '') or ([], why)."""
    try:
        with open(path, encoding='utf-8') as fh:
            spec = json.load(fh)
        for m in spec:
            m['path'] = osp.join(kit, m['file'])
            with open(m['path'], encoding='utf-8') as fh:
                text = fh.read()
            if text.count(m['old']) != 1 or m['old'] == m['new']:
                return [], f"{m['name']}: old is in {m['file']} {text.count(m['old'])} times (need 1) or equals new"
            m['around'] = functions(text, text.index(m['old']) + len(m['old']) - len(m['old'].lstrip()))
            compile(text.replace(m['old'], m['new']), m['file'], 'exec')
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as e:
        return [], f'{type(e).__name__}: {e}'
    return spec, '' if spec else 'the spec holds no mutant'


def run(path, out, agent='', areas=()):
    import kit_tests as kt
    from _kit import proc
    spec, why = read_spec(path, kt.KIT)
    if not spec:
        out(f'mutants: {why}\n{__doc__.split("Outputs:")[0].strip()}')
        return 2
    sys.path.insert(1, osp.join(kt.KIT, 'kitlib', 'bossy'))
    import kitbag
    cov, files, have = kitbag.plugin('tests').load_map('kit', kt.KIT), kt.area_files(), {}
    if unknown := [a for a in areas if a not in files]:
        out(f'mutants: unknown area(s) {", ".join(unknown)}')
        return 2
    files = {a: files[a] for a in areas or files}
    for f in {f for fs in files.values() for f in fs}:
        with open(osp.join(kt.KIT, f), encoding='utf-8') as fh:
            have[f] = fh.read()
    changed = [f for f in proc.git_lines(kt.KIT, 'diff', '--name-only', 'origin/main...HEAD', '--', 'kitlib/tests') if f in have]
    for m in spec:
        m['first'] = [*m.get('tests', []), *covering(m['file'], m['around'], cov, files, have)]
        m['run'] = list(dict.fromkeys([*m['first'], *changed]))
        if not m['run']:
            out(f"mutants: {m['name']}: no test ran {m['file']} {m['around'][0]}: name one (tests)")
            return 2
    every = sorted({t for m in spec for t in m['run']})
    if msg := kt.refuse_wide(False, '', len({t.split('::')[0] for t in every}), False):
        out(msg)
        return 2
    os.environ['KIT_TESTS_WORKERS'] = '0'   # one slot, no xdist: the order is the ranking
    tree, slots, bad = kt.work_tree()[0], kt.Slots('', wide=False), 0
    slots.take(out, lambda s: None, agent)
    rt = kt.run_temp()
    mark = osp.join(rt, 'loaded')

    def one(m, tests):
        """(exit code, its FAILED / ERROR lines and total, loaded); None: stopped at the time limit."""
        if osp.exists(mark):
            os.remove(mark)
        args = kt.pytest_args([], tests, [], False, False, osp.join(rt, 'junit.xml'), first_fail=True, basetemp=osp.join(rt, 'tmp'))
        env = {**kt.pytest_env(rt, slots, tree), ENV: json.dumps({'first': [], **m, 'mark': mark})}
        try:
            r = kt.run_pytest([*args, '-p', 'mutants'], lambda s: None, beat=5, limit=LIMIT, cwd=kt.KIT, env=env)
        except TimeoutError:
            return None, [f'the {LIMIT} s limit'], osp.exists(mark)
        lines = (r.stdout + r.stderr).splitlines()
        told = [x[:400] for x in lines if re.match(r'(FAILED|ERROR) ', x) or re.search(r'\d+ (passed|failed|error)', x)]
        return r.returncode, told or lines[-6:] or ['no output'], osp.exists(mark)
    killers = set()
    try:
        for m in spec:
            rc, told, loaded = one(m, m['run'])
            hit = re.match(r'(?:FAILED|ERROR) (.+?)(?: - |$)', told[0])
            test, dead = hit[1].replace('\\', '/') if hit else '', loaded and rc != 0
            killers |= ({test} if test else set(m['run'])) if dead else set()   # no test named (time limit, a crash at import): all must pass without it
            bad += not dead
            out(f"{m['name']}: " + ('NOT LOADED (a child process runs it, unchanged)' if rc == 0 and not loaded else f'KILLED by {test or told[-1]}' if dead
                                    else f'SURVIVED {told[-1]}' if rc == 0 else f'pytest exit {rc}: {" | ".join(told)}'))
        rc, told, _ = one({}, sorted(killers)) if killers else (0, [], False)
        if rc != 0:
            out('\n'.join(['mutants: a test that killed one fails without a mutant too, its kills prove nothing:', *told]))
            return 1
    finally:
        slots.release()
        kt.rm_tree(rt)
    out(f'{len(spec) - bad} of {len(spec)} killed')
    return int(bool(bad))
