"""mutants.py: kit_tests.py --mutants <spec.json>: does a test notice each small change (mutant) of the kit's code? Per mutant only the tests that ran
its function (the coverage map, kitbag.py tests coverage), then the test files the branch changed, up to the first failure, in one test slot
and one temp folder removed at the end. No file on disk changes; no receipt.
Usage: python -X utf8 <worktree>/kitlib/tests/kit_tests.py --mutants <spec.json> [--area a[,b]] (only tests of these areas; needed when the mutants reach over kitTests.maxAreas)
Inputs: spec = [{"name", "file": "kitlib/...py", "old": <text found once>, "new"}]; more tests for one: "tests": ["kitlib/tests/...py::test_x"].
Outputs: a line per mutant: KILLED by <test, or the time limit> | SURVIVED <n> passed | NOT REACHED (only a child process runs that code, unchanged);
  a survivor's line also counts the covering tests that did not run the change and those outside --area.
Exit codes: 0 all killed · 1 one survived, not reached, or a killing test fails without a mutant too · 2 a bad spec, too many areas.
Sections: L15-50 plugin · L52-175 run"""
import json, os, re, sys
import os.path as osp

LIMIT = 600   # s per mutant: one may loop for ever
ENV = 'KIT_MUTANT'   # a mutant as JSON: this module is then pytest's plugin (-p mutants)
# ---- plugin: compiles one kit file with the change in memory, notes the tests that ran the changed function
SEEN, OPEN = set(), open   # a test may patch open


def hit(mark):
    """The changed function runs now: its test's id goes to the file mark, once."""
    test = os.environ.get('PYTEST_CURRENT_TEST', '')
    if (mark, test) not in SEEN:
        SEEN.add((mark, test))
        with OPEN(mark, 'a', encoding='utf-8') as fh:
            fh.write(test + '\n')


def mutate(m):
    import ast
    from importlib.machinery import SourceFileLoader as L
    whole = L.get_code

    def get_code(loader, name):
        if osp.normcase(osp.abspath(loader.path)) != osp.normcase(osp.abspath(m['path'])):
            return whole(loader, name)
        with OPEN(loader.path, encoding='utf-8') as fh:
            tree = ast.parse(fh.read().replace(m['old'], m['new']))
        here = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == m['around'][0]]
        if here:
            f = min(here, key=lambda n: abs(n.lineno - m['line']))
            f.body.insert(int(ast.get_docstring(f) is not None), ast.parse(f"__import__('mutants').hit({m['mark']!r})").body[0])
        else:   # top-level code runs at the import
            hit(m['mark'])
        return compile(tree, loader.path, 'exec')
    L.get_code = get_code


if os.environ.get(ENV):   # before any kit import; no test's child inherits it
    mutate(json.loads(os.environ.pop(ENV)))


# ---- run: spec -> tests per mutant -> kit_tests.run_pytest
def functions(text, at):
    """[(name, line)] of the functions around offset at, innermost first; none: top-level code."""
    import ast
    line = text.count('\n', 0, at) + 1
    fs = [n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.lineno <= line <= n.end_lineno]
    return [(n.name, n.lineno) for n in sorted(fs, key=lambda n: -n.lineno)] or [('(main)', 0)]


def covering(file, names, cov, files, have):
    """(the node ids of the tests that ran the innermost function the map knows, more: from each test file that runs this file, the tests
    newer than the map; a function newer than the map: the test files that name it). files: {area: [test file]}; have: {test file: text}."""
    by = (cov or {}).get('by') or {}
    ids = lambda i: [f"{f}::{cov['names'][i].split('[')[0]}" for f in files.get(cov['area'][i], [])]
    known = {n for i in (cov or {}).get('names') or () for n in ids(i)}
    runs = {n.split('::')[0] for u, tests in by.items() if u.startswith(file + '#') for i in tests for n in ids(i)}
    defs = {f'{f}::{n}' for f, s in have.items() for n in re.findall(r'(?m)^(?:async )?def (test_\w+)', s)}
    unit = next((u for u in (f'{file}#{n}' for n in names) if u in by), '')
    first = sorted(defs & {n for i in by.get(unit, ()) for n in ids(i)})
    named = [] if unit.endswith(f'#{names[0]}') else sorted(f for f, s in have.items() if re.search(rf'\b{re.escape(names[0])}\b', s))
    return first, [*sorted(n for n in defs - known if n.split('::')[0] in runs), *named]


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
            around = functions(text, text.index(m['old']) + len(m['old']) - len(m['old'].lstrip()))
            m['around'], m['line'] = [n for n, _ in around], around[0][1]
            compile(text.replace(m['old'], m['new']), m['file'], 'exec')
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as e:
        return [], f'{type(e).__name__}: {e}'
    return spec, '' if spec else 'the spec holds no mutant'


def run(path, out, agent='', areas=(), slow=False):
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
    area = {f: a for a, fs in files.items() for f in fs}
    for f in {f for fs in files.values() for f in fs}:
        with open(osp.join(kt.KIT, f), encoding='utf-8') as fh:
            have[f] = fh.read()
    changed = [f for f in proc.git_lines(kt.KIT, 'diff', '--name-only', 'origin/main...HEAD', '--', 'kitlib/tests') if f in have and (not areas or area[f] in areas)]
    for m in spec:
        ran, more = covering(m['file'], m['around'], cov, files, have)
        of = lambda t: area[t.split('::')[0]]  # noqa: E731
        inside = [t for t in [*ran, *more] if not areas or of(t) in areas]
        left = [t for t in [*ran, *more] if areas and of(t) not in areas]
        m['ran'] = [t for t in ran if t in inside]
        m['left'] = f"; {len(left)} test(s) or file(s) outside --area not run: {', '.join(sorted({of(t) for t in left}))}" if left else ''
        m['run'] = list(dict.fromkeys([*m.get('tests', []), *inside, *changed]))
        if not m['run']:
            out(f"mutants: {m['name']}: no test ran {m['file']} {m['around'][0]}: name one (tests){m['left']}")
            return 2
    every = sorted({t for m in spec for t in m['run']})
    if msg := kt.refuse_wide(False, '', len({t.split('::')[0] for t in every}), False):
        out(msg)
        return 2
    os.environ['KIT_TESTS_WORKERS'] = '0'   # one slot, no xdist: the order is the ranking
    tree, slots, bad = kt.work_tree()[0], kt.Slots('', wide=False), 0
    slots.take(out, lambda s: None, agent)
    rt = kt.run_temp()
    mark = osp.join(rt, 'hits')

    def one(m, tests, limit=LIMIT):
        """(exit code, its FAILED / ERROR lines and total, the tests that ran the change; None: it never ran); exit code None: stopped at the limit."""
        def hits():
            if not osp.exists(mark):
                return None
            with open(mark, encoding='utf-8') as fh:
                return {x.split('[')[0].rsplit(' (', 1)[0] for x in fh.read().splitlines()}
        if osp.exists(mark):
            os.remove(mark)
        args = kt.pytest_args([], tests, [], slow, False, osp.join(rt, 'junit.xml'), first_fail=True, basetemp=osp.join(rt, 'tmp'))
        env = {**kt.pytest_env(rt, slots, tree), **({ENV: json.dumps({**m, 'mark': mark})} if m else {})}
        try:
            r = kt.run_pytest([*args, '-p', 'mutants'], lambda s: None, beat=5, limit=limit, cwd=kt.KIT, env=env)
        except TimeoutError:
            return None, [f'the {limit} s limit'], hits()
        lines = (r.stdout + r.stderr).splitlines()
        told = [x[:400] for x in lines if re.match(r'(FAILED|ERROR) ', x) or re.search(r'\d+ (passed|failed|error)', x)]
        return r.returncode, told or lines[-6:] or ['no output'], hits()
    killers = set()
    try:
        for m in spec:
            rc, told, hits = one(m, m['run'])
            hit = re.match(r'(?:FAILED|ERROR) (.+?)(?: - |$)', told[0])
            file, sep, name = hit[1].partition('::') if hit else ('', '', '')
            test, dead = file.replace('\\', '/') + sep + name, hits is not None and rc not in (0, 5)   # 5: no test ran
            killers |= ({test.split('[')[0]} if test else set(m['run'])) if dead else set()   # no test named (time limit, a crash at import): all must pass without it
            bad += not dead
            away = [t for t in m['ran'] if t.removeprefix('kitlib/tests/') not in hits] if hits and m['line'] else []   # line 0: top-level code
            missed = f"; {len(away)} covering test(s) did not run it here (in a child, slow or skipped): {', '.join(away[:5])}" if away else ''
            out(f"{m['name']}: " + ('NOT REACHED (no test ran the change in its own process; a child runs the code unchanged)' + m['left'] if rc == 0 and hits is None else f'KILLED by {test or told[-1]}' if dead
                                    else f'SURVIVED {told[-1]}{missed}{m["left"]}' if rc == 0 else f'pytest exit {rc}: {" | ".join(told)}'))
        rc, told, _ = one({}, sorted(killers), LIMIT * len(spec)) if killers else (0, [], False)
        if rc is None:
            out(f'mutants: the check without a mutant hit {told[0]}: the kills are not confirmed')
            return 1
        if rc != 0:
            out('\n'.join(['mutants: a test that killed one fails without a mutant too, its kills prove nothing:', *told]))
            return 1
    finally:
        slots.release()
        kt.rm_tree(rt)
    out(f'{len(spec) - bad} of {len(spec)} killed')
    return int(bool(bad))
