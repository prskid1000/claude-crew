"""fixloop.py: kit_tests.py --test <name>[,<name>] | --failed: only these tests, or only this worktree's red ones, in one test slot, to check a fix.
A fix loop only: no area counts as green from it (no receipt, save or history); the plain kit_tests.py run on the final sha stays the gate.
Usage: python -X utf8 <worktree>/kitlib/tests/kit_tests.py --test test_x[,<folder>/test_a.py::test_y] | --failed [--slow] [--agent <you>]
Inputs: a function name (every test file that has it), a node id (all its parameter cases run) or a test file.
Outputs: the failures, "did not run" per test without a result, a total; <check-logs>/<kit folder>-kit-tests-red.json: the tests still red here, which every
  kit_tests.py run updates (a red one goes in, a passed one out; an area without a result: its test files).
Exit codes: 0 all passed · 1 one failed or did not run · 2 an unknown name, no red test noted, too many areas · 3 queued · 5 files changed mid-run."""
import contextlib, os, re
import os.path as osp
import xml.etree.ElementTree as ET


def red_file(log):
    return log.removesuffix('last.txt') + 'red.json'


def read_red(log):
    from _kit import jsonio
    got = jsonio.read_json(red_file(log))
    return [x for x in got if isinstance(x, str)] if isinstance(got, list) else []


def results(junit, have):
    """{node id of a test function: 'fail' | 'skip' | 'pass'}: the worst of its cases."""
    try:
        cases = list(ET.parse(junit).getroot().iter('testcase'))
    except (OSError, ET.ParseError):
        return {}
    files, out = {tuple(f[:-3].split('/')[-2:]): f for fs in have.values() for f in fs}, {}   # the kit has no test classes
    for tc in cases:
        if file := files.get(tuple(tc.get('classname', '').split('.')[-2:])):
            node = f"{file}::{tc.get('name', '').split('[')[0]}"
            got = 'fail' if tc.find('failure') is not None or tc.find('error') is not None else 'skip' if tc.find('skipped') is not None else 'pass'
            out[node] = min(got, out.get(node, got), key=('fail', 'skip', 'pass').index)
    return out


def note(log, junit, have, lost=()):
    """Updates the red list beside log (kit_tests.last_log) from a run's junit -> results(); lost: the areas it was to run and has no result of."""
    from _kit import jsonio, locks
    res = results(junit, have)
    ran = {n.split('::')[0] for n in res}   # a file on the list could not be loaded: once it can, its tests speak for themselves
    new = [n for n, r in res.items() if r == 'fail'] + [f for a in lost for f in have.get(a, [])]
    with contextlib.suppress(OSError), locks.locked(red_file(log), stale=10):
        old = read_red(log)
        now = list(dict.fromkeys([*(n for n in old if res.get(n) != 'pass' and n not in ran), *new]))
        if now != old:
            jsonio.write_atomic(red_file(log), jsonio.dumps(now))
    return res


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
    if bad:
        out(f'kit_tests.py: no test {", ".join(bad)} in kitlib/tests' + (' any more: not run' if o.failed else ''))
    if bad and not o.failed or not ids:
        out('nothing ran' if bad else 'no red test noted for this worktree: nothing ran')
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
        r = kt.run_pytest(kt.pytest_args([], ids, [], o.slow, o.detail, junit, basetemp=osp.join(rt, 'tmp')), out, cwd=kt.KIT, env=kt.pytest_env(rt, slots, tree))
        res = note(kt.last_log(), junit, have)
        for a, x in kt.parse_junit(junit).items():
            for line in kt.area_print(x['out'], a, None if o.detail else kt.AREA_PRINT_LINES) if x['fail'] else []:
                out(line)
        if r.returncode not in (0, 1, 5):
            out((r.stdout + r.stderr).strip()[-1500:])
        got = {i: [v for n, v in res.items() if n == i or n.startswith(i + '::')] for i in ids}
        silent = [i for i, vs in got.items() if not vs or 'skip' in vs]
        for i in silent:
            out(f'did not run (skipped, or slow: --slow): {i}')
        red = [n for n, v in res.items() if v == 'fail']
        out(f'{len(red)} failed, {len(silent)} did not run, {sum(v == "pass" for v in res.values())} passed')
        if (kt.work_tree()[0] or None) != tree:
            out('TREE-MOVED the files changed during the run: run it again')
            rc = 5
        else:
            rc = int(bool(red or silent or r.returncode))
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
