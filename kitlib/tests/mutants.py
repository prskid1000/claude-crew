"""mutants.py: kit_tests.py --mutants <spec.json>: does a test notice each small change (mutant) of the kit's code? Per mutant only the tests that ran
its function (the coverage map, kitbag.py tests coverage), then the test files the branch changed, up to the first failure, in one test slot
and one temp folder removed at the end. The change is in memory only; pytest itself cannot write to a kit checkout,
a child's write to this one is reported (TREE-MOVED). A file git shows changed in another kit checkout since the start: a notice, the exit code
stays (other sessions work there). Not seen: a child's write to a git-ignored file, one undone or committed before the end,
one in a worktree added during the run, one outside the kit's checkouts. No receipt.
Usage: python -X utf8 <worktree>/kitlib/tests/kit_tests.py --mutants <spec.json> [--area a[,b]] (only tests of these areas; needed when the mutants reach over kitTests.maxAreas)
Inputs: spec = [{"name", "file": "kitlib/...py", "old": <text found once>, "new"}]; more tests for one: "tests": ["kitlib/tests/...py::test_x"].
Outputs: a line per mutant: KILLED by <test, or the time limit> | SURVIVED <n> passed | NOT REACHED (only a child process runs that code, unchanged) |
  NOT PROVEN (the write guard stopped a write to a kit checkout in the killing test or any test's setup or teardown: the mutant's, or a test is not isolated);
  a survivor's line also counts the covering tests that did not run the change and those outside --area.
Exit codes: 0 all killed · 1 one survived, not reached, not proven, TREE-MOVED, or a killing test fails without a mutant too · 2 a bad spec, too many areas.
Sections: L19-79 plugin · L82-258 run"""
import contextlib, json, os, re, sys
import os.path as osp

LIMIT = 600   # s per mutant: one may loop for ever
ENV = 'KIT_MUTANT'   # a mutant as JSON: this module is then pytest's plugin (-p mutants)
# ---- plugin: compiles one kit file with the change in memory, notes the tests that ran the changed function
SEEN, OPEN = set(), open   # a test may patch open


def hit(mark, what=''):
    """The changed function runs now (or guard stops a write to what): its test's id goes to the file mark, once."""
    test = os.environ.get('PYTEST_CURRENT_TEST', '')
    if (mark, test, what) not in SEEN:
        SEEN.add((mark, test, what))
        with OPEN(mark, 'a', encoding='utf-8') as fh:
            fh.write(f'{test}\t{what}\n')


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


def guard(roots, free, mark):
    """This process writes, renames and removes nothing below roots, except below free: a mutant can break a test's isolation."""
    paths = {**dict.fromkeys(('open', 'os.remove', 'os.truncate', 'os.mkdir', 'os.rmdir', 'os.chmod'), (0,)), 'os.rename': (0, 1), 'os.link': (0, 1),
             'os.symlink': (1,), '_winapi.CreateJunction': (1,), '_winapi.CopyFile2': (1,)}   # event: the args it writes
    low = lambda p: osp.normcase(osp.abspath(os.fsdecode(p).removeprefix('\\\\?\\'))) + os.sep  # noqa: E731
    roots, free = tuple(map(low, roots)), tuple(map(low, free))

    def hook(event, args):
        if event not in paths or event == 'open' and not (args[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
            return
        for p in (args[i] for i in paths[event]):
            if isinstance(p, (str, bytes, os.PathLike)) and (f := low(p)).startswith(roots) and not f.startswith(free) and '__pycache__' not in f:
                hit(mark + '-wrote', f)
                raise PermissionError(f'a --mutants run may not write {f}')
    sys.addaudithook(hook)


if os.environ.get(ENV):   # before any kit import; no test's child inherits it
    import pytest
    ME = json.loads(os.environ.pop(ENV))
    guard(ME['roots'], ME['free'], ME['mark'])
    if 'file' in ME:
        mutate(ME)

    @pytest.hookimpl(trylast=True)
    def pytest_configure(config):   # after conftest's: a killed pytest leaves this folder, run() removes it
        with OPEN(ME['mark'] + '-runtime', 'w', encoding='utf-8') as fh:
            fh.write(getattr(config, '_kit_runtime', ''))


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
            m['name'], base = m['name'], osp.basename(m['file'])   # no name: a KeyError here, before any test runs
            if base in ('conftest.py', 'mutants.py') or base.startswith('test_'):
                return [], f"{m['name']}: pytest loads {m['file']} itself, a mutant of it never runs"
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


def dirty(kits):
    """{kit checkout: {file git shows as changed or new: (state, mtime, size)}, None when git cannot say}; takes no git lock."""
    from concurrent.futures import ThreadPoolExecutor
    from _kit import proc

    def one(kit):
        r = proc.git(kit, '--no-optional-locks', 'status', '--porcelain', '-z', '-uall', '--no-renames')
        if r.code != 0:
            return None
        seen = {}
        for x in filter(None, r.out.split('\0')):
            seen[x[3:]] = (x[:2],)
            with contextlib.suppress(OSError):   # a deleted file
                st = os.stat(osp.join(kit, x[3:]))
                seen[x[3:]] += (st.st_mtime_ns, st.st_size)
        return seen
    with ThreadPoolExecutor(8) as pool:
        return dict(zip(kits, pool.map(one, kits)))


def run(path, out, agent='', areas=(), slow=False):
    import kit_tests as kt
    from _kit import paths, proc
    spec, why = read_spec(path, kt.KIT)
    if not spec:
        out(f'mutants: nothing ran: {why}\n{__doc__.split("Outputs:")[0].strip()}')
        return 2
    sys.path.insert(1, osp.join(kt.KIT, 'kitlib', 'bossy'))
    import kitbag
    cov, files, have = kitbag.plugin('tests').load_map('kit', kt.KIT), kt.area_files(), {}
    if unknown := [a for a in areas if a not in files]:
        out(f'mutants: unknown area(s) {", ".join(unknown)}; known: {", ".join(sorted(files))}')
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
    trees = [x.removeprefix('worktree ') for x in proc.git_lines(kt.KIT, 'worktree', 'list', '--porcelain') if x.startswith('worktree ')]
    keep = {'mark': mark, 'roots': [kt.KIT, paths.main_clone(kt.KIT), *trees], 'free': [osp.dirname(osp.dirname(rt)), *slots.dirs, *filter(None, [sys.pycache_prefix])]}

    def notes(file):
        """{(test, what)} as hit wrote them; None: no file. A guarded write in a setup or teardown names no test: a shared fixture may fail a later one."""
        if not osp.exists(file):
            return None
        shared = lambda t: file.endswith('-wrote') and t.endswith((' (setup)', ' (teardown)'))  # noqa: E731
        with open(file, encoding='utf-8') as fh:
            return {('' if shared(t) else t.split('[')[0].rsplit(' (', 1)[0], what) for t, _, what in (x.rpartition('\t') for x in fh.read().splitlines())}

    def one(m, tests, limit=LIMIT):
        """(exit code, its FAILED / ERROR lines and total, the tests that ran the change; None: it never ran); exit code None: stopped at the limit."""
        for f in (mark, mark + '-wrote'):
            if osp.exists(f):
                os.remove(f)
        args = kt.pytest_args(tests, [], slow, osp.join(rt, 'junit.xml'), first_fail=True, basetemp=osp.join(rt, 'tmp'))
        env = {**kt.pytest_env(rt, slots, tree), ENV: json.dumps({**m, **keep})}
        try:
            r = kt.run_pytest([*args, '-p', 'mutants'], lambda s: None, beat=5, limit=limit, cwd=kt.KIT, env=env)
        except TimeoutError:
            return None, [f'the {limit} s limit'], notes(mark)
        finally:   # a pytest that ended hard leaves its runtime folder
            with contextlib.suppress(OSError), open(mark + '-runtime', encoding='utf-8') as fh:
                if osp.basename(left := fh.read()).startswith('kit-tests-rt-') and osp.isdir(left):
                    kt.rm_tree(left)
        lines = (r.stdout + r.stderr).splitlines()
        at = max((i for i, x in enumerate(lines) if re.match(r'=+ short test summary info', x)), default=0)   # a test prints such lines too
        told = [x[:400] for x in lines[at:] if at and re.match(r'(FAILED|ERROR) ', x) or re.search(r'\d+ (passed|failed|error)', x)]
        return r.returncode, told or lines[-6:] or ['no output'], notes(mark)
    same = lambda p: osp.normcase(osp.abspath(p))  # noqa: E731
    others = {same(d): d for d in keep['roots'] if osp.isdir(d) and same(d) != same(kt.KIT)}
    killers, timed, before = set(), [], {}
    try:
        before = dirty([*others.values()])
        for m in spec:
            rc, told, hits = one(m, m['run'])
            hit = re.match(r'(?:FAILED|ERROR) (.+?)(?: - |$)', told[0])
            file, sep, name = hit[1].partition('::') if hit else ('', '', '')
            test, dead = file.replace('\\', '/') + sep + name, hits is not None and rc not in (0, 5)   # 5: no test ran
            whole = test.split('[')[0]
            # guard, not a test, may have ended it; so too where the test always writes there: the mutant may change how that error is handled
            stopped = dead and sorted({w for t, w in notes(mark + '-wrote') or () if not whole or t in ('', whole.removeprefix('kitlib/tests/'))})
            dead = dead and not stopped
            if dead and rc is None:
                timed.append(m['run'])   # must end within the same limit without the mutant
            elif dead:
                killers |= {whole} if test else set(m['run'])   # no test named (a crash at import): all must pass without it
            bad += not dead
            away = [t for t in m['ran'] if t.removeprefix('kitlib/tests/') not in {h for h, _ in hits}] if hits and m['line'] else []   # line 0: top-level code
            missed = f"; {len(away)} covering test(s) did not run it here (in a child, slow or skipped): {', '.join(away[:5])}" if away else ''
            out(f"{m['name']}: " + (f'NOT PROVEN (the write guard stopped a write to {stopped[0]} in {test or "pytest"} or in a test\'s setup or teardown before it: the change, or a test that is not isolated)' if stopped else 'NOT REACHED (no test ran the change in its own process; a child runs the code unchanged)' + m['left'] if rc == 0 and hits is None else f'KILLED by {test or (told[0] if rc is None else f"a pytest crash, exit {rc}")}' if dead
                                    else f'SURVIVED {told[-1]}{missed}{m["left"]}' if rc == 0 else f'pytest exit {rc}: {" | ".join(told)}'))
        for tests, limit in [*([(sorted(killers), LIMIT * len(spec))] if killers else []), *((t, LIMIT) for t in timed)]:
            rc, told, _ = one({}, tests, limit)
            if rc is None:
                out(f'mutants: the check without a mutant hit {told[0]}: the kills are not confirmed')
                return 1
            if rc != 0:
                out('\n'.join(['mutants: a test that killed one fails without a mutant too, its kills prove nothing:', *told]))
                return 1
    finally:
        slots.release()
        kt.rm_tree(rt)
        if moved := (kt.work_tree()[0] or None) != tree:
            out("mutants: TREE-MOVED the kit files changed during the run (a mutant's child, or an edit): check git status; the results prove nothing")
        for kit, now in dirty([*before]).items():
            if now is None or before[kit] is None:
                out(f'mutants: note: {kit}: git status failed, not compared')
            elif files := sorted(f for f in {*now, *before[kit]} if now.get(f) != before[kit].get(f)):
                out(f'mutants: note: {len(files)} file(s) changed or were committed in {kit} during the run: another session\'s work or a write by a test\'s child process, '
                    f'this run cannot tell which: {", ".join(files[:5])}')
    out(f'{len(spec) - bad} of {len(spec)} killed')
    return int(bool(bad or moved))
