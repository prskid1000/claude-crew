"""fixloop.py: kit_tests.py --test <name>[,<name>] | --failed: only these tests, or only this worktree's red ones, in one test slot, to check a fix.
A fix loop only: no area counts as green from it (no receipt, save or history); the plain kit_tests.py run on the final sha stays the gate.
Usage: python -X utf8 <worktree>/kitlib/tests/kit_tests.py --test test_x[,<folder>/test_a.py::test_y] | --failed [--slow] [--agent <you>]
Inputs: a function name (every test file that has it), a node id (all its parameter cases run) or a test file.
Outputs: the failures, "did not run" per test without a result, a total; <check-logs>/<kit folder>-kit-tests-red.json: the tests still red here, which every
  kit_tests.py run updates (a red one goes in, a passed one out; an area without a result: its test files). Unsure (files changed mid-run, KIT_PARAM_*
  set, a stopped or partial run): it stays in. A red test whose name is gone: its whole file runs.
Exit codes: 0 all passed · 1 one failed or did not run (a file's slow tests without --slow too) · 2 an unknown name, no red test noted, too many areas · 3 queued · 5 files changed mid-run."""
import ast, contextlib, os, re
import os.path as osp
import xml.etree.ElementTree as ET


def red_file(log):
    return log.removesuffix('last.txt') + 'red.json'


def read_red(log):
    from _kit import jsonio
    got = jsonio.read_json(red_file(log))
    return [x for x in got if isinstance(x, str)] if isinstance(got, list) else []


def results(junit, have):
    """{node id of a test function: 'fail' | 'skip' | 'pass' | 'off' (a service did not answer: no news of it) | 'never' (all its cases: this machine never runs them)}: the worst of its cases."""
    from helpers import OFFLINE, runs_again
    try:
        cases = list(ET.parse(junit).getroot().iter('testcase'))
    except (OSError, ET.ParseError):
        return {}
    files, out = {tuple(f[:-3].split('/')[-2:]): f for fs in have.values() for f in fs}, {}   # the kit has no test classes
    for tc in cases:
        mod, name = tc.get('classname', ''), tc.get('name', '')
        if file := files.get(tuple((mod or name).split('.')[-2:])):
            node = f"{file}::{name.split('[')[0]}" if mod else file   # no class name: the file did not load
            got = 'fail' if tc.find('failure') is not None or tc.find('error') is not None else 'pass' if (s := tc.find('skipped')) is None else 'skip' if runs_again(why := f"{s.get('message')} {s.text}") else 'off' if OFFLINE in why else 'never'
            out[node] = min(got, out.get(node, got), key=('fail', 'skip', 'off', 'pass', 'never').index)
    return out


def ended(ids, code, done=''):
    """The ids of a run (test files, node ids) that count as run to their end: none under KIT_PARAM_* settings or after a pytest crash; done (DonePlugin's file, a
    run stopped at its first failure): only those of a file that ended green."""
    import kit_tests as kt
    if kt.param_overrides() or not done and code not in (0, 1):
        return []
    green = ''
    with contextlib.suppress(OSError), open(done or os.devnull, encoding='utf-8') as fh:
        green = fh.read()
    return [i for i in ids if not done or kt.file_key(i) in green.splitlines()]


def note(log, junit, have, lost=(), done=(), gone=(), slow=False, out=print):
    """Updates the red list beside log (kit_tests.last_log) from a run's junit -> results(); lost: the areas it was to run and has no result of; only an id of
    done (ended) clears a red one: it passed, its file loads again, or (gone) no test has its name now. The last two only when all of the file ran: no test
    of it skipped, no slow one left out."""
    import kit_tests as kt
    from _kit import jsonio, locks
    res, left = results(junit, have), {i.split('::')[0] for i in slow_in([] if slow else [x for x in done if '::' not in x])}
    ran = {n.split('::')[0] for n in res if '::' in n} - {n.split('::')[0] for n, r in res.items() if r in ('skip', 'off')} - left
    new = [n for n, r in res.items() if r in ('fail', 'skip')] + [f for a in lost for f in have.get(a, [])]

    def over(n):
        file = n.split('::')[0]
        return n in gone and n in done or (n in done or file in done) and (res.get(n) in ('pass', 'never') or file in ran and (n == file or n in gone))
    try:
        with locks.locked(red_file(log), stale=10):
            old = read_red(log)
            now = list(dict.fromkeys([*(n for n in old if not over(n)), *new]))
            if now != old:
                jsonio.write_atomic(red_file(log), jsonio.dumps(now))
    except OSError as e:   # TimeoutError too
        out(f'kit-tests: the red list was not written ({type(e).__name__}: {e}): --failed runs the older one')
    return res


def slow_tests(text):
    """The names of the tests in a test file's text that only --slow runs ([]: a file that does not parse fails its run anyway)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    marked = lambda xs: any('mark.slow' in ast.unparse(x) for x in xs)  # noqa: E731
    whole = marked(n.value for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'pytestmark' for t in n.targets))
    return [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith('test_') and (whole or marked(n.decorator_list))]


def slow_in(files):
    """['<file>::<test>'] of the test files' slow tests; a file that is gone has none."""
    import kit_tests as kt
    out = []
    for f in files:
        with contextlib.suppress(OSError), open(osp.join(kt.KIT, f), encoding='utf-8') as fh:
            out += [f'{f}::{n}' for n in slow_tests(fh.read())]
    return out


def resolve(names, have, text):
    """([node id or test file], [unknown name]); text(file): its source."""
    files, ids, bad = [f for fs in have.values() for f in fs], [], []
    for name in names:
        file, _, fn = name.split('[')[0].replace('\\', '/').rpartition('::')
        if fn.endswith('.py'):
            file, fn = fn, ''
        got = [f'{f}::{fn}' if fn else f for f in files if (not file or f'/{f}'.endswith(f'/{file}'))
               and (not fn or re.search(rf'(?m)^(?:async )?def {re.escape(fn)}\(', text(f)))]
        ids += got
        bad += [] if got else [name]
    return list(dict.fromkeys(ids)), bad


def run(o, out):
    import kit_tests as kt
    have = kt.area_files()
    plain = f'fix loop only: no area counts as green. For the landing, once, on the final committed sha: python -X utf8 {kt.KIT}/kitlib/tests/kit_tests.py'.replace('\\', '/')

    def text(f):
        with open(osp.join(kt.KIT, f), encoding='utf-8') as fh:
            return fh.read()
    ids, bad = resolve(read_red(kt.last_log()) if o.failed else [x for t in o.test for x in re.split(r',(?![^\[]*\])', t) if x], have, text)
    renamed, lost = [], bad
    if bad and o.failed:   # a red test whose name is gone: its whole file; no such file: it leaves the list, said once
        files = {f for fs in have.values() for f in fs}
        renamed, lost = [n for n in bad if n.split('::')[0] in files], [n for n in bad if n.split('::')[0] not in files]
        ids = [*(whole := list(dict.fromkeys(n.split('::')[0] for n in renamed))), *(i for i in ids if i.split('::')[0] not in whole)]
        if renamed:
            out(f'no test {", ".join(renamed)} any more: its whole file runs')
        note(kt.last_log(), '', have, done=lost, gone=lost, out=out)
    if lost:
        out(f'kit_tests.py: no test {", ".join(lost)} in kitlib/tests' + (' any more: not run, off the red list; check its new place by --test' if o.failed else ''))
    if bad and not o.failed or not ids:
        out('nothing ran (--test takes names with a comma between, no "or")' if o.test else 'nothing ran' if bad else 'no red test noted for this worktree: nothing ran')
        return 2
    if msg := kt.refuse_wide(False, '', len({i.split('::')[0] for i in ids}), False):
        out(msg)
        return 2
    before, tree = os.environ.get('KIT_TESTS_WORKERS'), kt.work_tree()[0]
    os.environ['KIT_TESTS_WORKERS'] = '0'   # one slot, no xdist
    slots, rt, rc = kt.Slots(tree, wide=False), '', 1
    try:
        slots.take(out, lambda s: None, o.agent)
        rt = kt.run_temp()
        junit = osp.join(rt, 'junit.xml')
        r = kt.run_pytest(kt.pytest_args(ids, [], o.slow, junit, basetemp=osp.join(rt, 'tmp')), out, cwd=kt.KIT, env=kt.pytest_env(rt, slots, tree))
        moved = (kt.work_tree()[0] or None) != tree
        slow = [] if o.slow else [i for i in slow_in(dict.fromkeys(i.split('::')[0] for i in ids)) if i in ids or i.split('::')[0] in ids]
        res = note(kt.last_log(), junit, have, done=[] if moved else ended(ids, r.returncode), gone=renamed, slow=o.slow, out=out)
        for a, x in kt.parse_junit(junit).items():
            for line in kt.area_print(x['out'], a, None if o.detail else kt.AREA_PRINT_LINES) if x['fail'] else []:
                out(line)
        if r.returncode not in (0, 1, 5):
            out((r.stdout + r.stderr).strip()[-1500:])
        got = {i: [v for n, v in res.items() if n == i or n.startswith(i + '::')] for i in ids}
        silent = list(dict.fromkeys([*(i for i, vs in got.items() if not vs or {'skip', 'off'} & {*vs} or {*vs} == {'never'}), *slow]))
        if off := kt.param_overrides():
            out(f'{", ".join(off)} set: it proves nothing for the defaults, no test leaves the red list')
        for i in silent:
            out(f'did not run (skipped, or slow: --slow): {i}')
        red = [n for n, v in res.items() if v == 'fail']
        out(f'{len(red)} failed, {len(silent)} did not run, {sum(v == "pass" for v in res.values())} passed')
        if moved:
            out('TREE-MOVED the files changed during the run: run it again')
            rc = 5
        else:
            rc = int(bool(red or silent or lost or r.returncode))
        out('fix loop only: no area counts as green; the red tests again: kit_tests.py --failed' if rc else plain)
        return rc
    finally:
        slots.release()
        if before is None:
            os.environ.pop('KIT_TESTS_WORKERS', None)
        else:
            os.environ['KIT_TESTS_WORKERS'] = before
        if rt and not rc:
            kt.rm_tree(rt)
