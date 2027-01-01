"""runner: kitlib/tests/kit_tests.py (the port of kitlib/tests/kit_tests.py): area names, rule-full-near refusal, junit tables, the failed-area log
(<runtime>/logs/kit-tests-fail, newest 20), receipts, and one end-to-end run on a throw-away kit.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kit-tests-runner. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib, importlib.util, json, os, re, shutil, subprocess, sys, time
import os.path as osp
from pathlib import Path

import pytest

from conftest import SRC, clean_env
from helpers import DonePlugin, git


@pytest.fixture(scope='module')
def kt():
    spec = importlib.util.spec_from_file_location('kit_tests_runner', osp.join(SRC, 'kitlib', 'tests', 'kit_tests.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_area_names_from_files_classnames_and_node_ids(kt, tmp_path):
    (tmp_path / 'crafty').mkdir()
    (tmp_path / 'crafty' / 'test_crafty_check.py').write_text('')
    (tmp_path / 'refs').mkdir()
    (tmp_path / 'refs' / 'test_tools.py').write_text('')
    assert kt.area_files(str(tmp_path)) == {'crafty-check': ['kitlib/tests/crafty/test_crafty_check.py'], 'tools': ['kitlib/tests/refs/test_tools.py']}
    assert kt.area_of('tests.py.crafty.test_crafty_check') == 'crafty-check'
    assert kt.area_of('kitlib/tests/refs/test_tools.py::test_x[a]') == 'tools' and kt.area_of('tests.py.refs.test_tools.TestK') == 'tools'
    have, ext, ess = set(kt.area_files()), set(kt.EXTENDED), set(kt.ESSENTIAL)   # each area is in exactly one set, each listed name has a test file
    assert (sorted(have - ext - ess), sorted(ext & ess), sorted((ext | ess) - have)) == ([], [], [])


def test_real_smokes_of_the_picked_marker_folders_only(kt, tmp_path, monkeypatch):
    """owner 2026-12-04: an area's code change also runs that marker folder's `smoke` tests (never a real-only test, the picked files twice or another folder)."""
    monkeypatch.delenv('KIT_TESTS_SLOW', raising=False)   # a --slow run sets it for its tests
    for d, f, src in (('core', 'test_a.py', ''), ('core', 'test_b.py', 'import pytest\n@pytest.mark.smoke\n@pytest.mark.real\ndef test_w():\n    pass\n'
                                                                       '@pytest.mark.real\ndef test_l():\n    pass\n'),
                      ('core', 'test_c.py', 'import pytest\npytestmark = [pytest.mark.real, pytest.mark.smoke]\ndef test_x():\n    pass\n'),
                      ('refs', 'test_d.py', 'import pytest\n@pytest.mark.smoke\ndef test_y():\n    pass\n')):
        (tmp_path / d).mkdir(exist_ok=True)
        (tmp_path / d / f).write_text(src)
    assert kt.real_smokes(['kitlib/tests/core/test_a.py'], str(tmp_path)) == {'b': ['kitlib/tests/core/test_b.py::test_w'], 'c': ['kitlib/tests/core/test_c.py']}
    assert kt.real_smokes(['kitlib/tests/core/test_b.py'], str(tmp_path)) == {'c': ['kitlib/tests/core/test_c.py']}
    assert kt.real_smokes(['kitlib/tests/core/test_a.py'], str(tmp_path), skip={'kitlib/tests/core/test_c.py'}) == {'b': ['kitlib/tests/core/test_b.py::test_w']}   # a reused area's
    assert kt.real_smokes(['kitlib/tests/core/test_a.py', 'kitlib/tests/core/test_b.py'], str(tmp_path), own={'kitlib/tests/core/test_a.py'}) == \
        {'b': ['kitlib/tests/core/test_b.py::test_w'], 'c': ['kitlib/tests/core/test_c.py']}   # b changed but reused: its smoke runs
    (tmp_path / 'core' / 'test_s.py').write_text('import pytest\n@pytest.mark.slow\n@pytest.mark.smoke\ndef test_z():\n    pass\n')
    assert 's' not in kt.real_smokes(['kitlib/tests/core/test_a.py'], str(tmp_path))   # deselected without --slow: no result read as red
    have = {'a': ['kitlib/tests/core/test_a.py'], 'd': ['kitlib/tests/refs/test_d.py']}
    assert kt.smoke_areas(['kitlib/tests/core/test_b.py::test_w'], ['a', 'd'], have) == ['a']   # a red core smoke fails core's picked areas only


def test_run_restores_kit_tests_slow_after_a_slow_run(kt, monkeypatch):   # an in-process caller must not leak --slow
    monkeypatch.delenv('KIT_TESTS_SLOW', raising=False)
    monkeypatch.setattr(kt, '_run', lambda argv, out: os.environ.__setitem__('KIT_TESTS_SLOW', '1') or 0)
    assert kt.run(['--slow'], out=lambda s: None) == 0 and 'KIT_TESTS_SLOW' not in os.environ
    monkeypatch.setenv('KIT_TESTS_SLOW', '0')
    assert kt.run(['--slow'], out=lambda s: None) == 0 and os.environ['KIT_TESTS_SLOW'] == '0'


def test_wide_runs_refused_without_kit_tests_wide(kt, monkeypatch):
    """rule-full-near (owner 2026-12-01): --full, --set, a marker run and an area list over kitTests.maxAreas need KIT_TESTS_WIDE=1 (an agent: and KIT_DECISION)."""
    from _kit import paths
    assert 'refused (rule-full-near)' in kt.refuse_wide(True, '', 0, False, env={})
    assert 'refused (rule-full-near)' in kt.refuse_wide(False, 'essential', 0, False, env={})
    assert 'refused (rule-full-near)' in kt.refuse_wide(False, '', 0, True, env={})
    assert 'refused (rule-full-near)' in kt.refuse_wide(False, '', 99, False, env={})
    from bossy.lib import decide   # an agent's wide run passes only on a person's fresh full-suite yes
    from _kit import decisions
    monkeypatch.setattr(decisions, 'unlogged', lambda d, kit=None: bool(d.get('hand')))   # what counts as logged: test_decide_ask.py
    agent = {'KIT_TESTS_WIDE': '1', 'CLAUDECODE': '1', 'KIT_DECISION': 'dec-full'}
    for rec, ok in (({'by': 'owner', 'answer': 'yes'}, True), ({'by': 'owner', 'answer': 'yes', 'hand': True}, False), ({'by': 'owner', 'answer': 'no'}, False), ({'by': 'kitty-1', 'answer': 'yes'}, False),
                    ({'by': 'owner', 'answer': 'yes', 'item': 'other'}, False), ({'by': 'owner', 'answer': 'yes', 'answeredAt': '2020-01-01T00:00:00Z'}, False)):
        monkeypatch.setattr(decide, '_get', lambda d, i, r=rec: {'item': 'full-suite', 'gate': 'other', 'status': 'answered', 'answeredAt': paths.kit_stamp(), **r} if i == 'dec-full' else None)
        assert (kt.refuse_wide(True, '', 0, False, env=agent) == '') is ok, rec
    from crafty.lib import guard_localenv as gl   # the guard: only a kit run passes on the yes; an agent never records it
    hook = {'hook': {'agent_id': 'a-1'}}
    monkeypatch.setattr(decide, '_get', lambda d, i: {'item': 'full-suite', 'gate': 'other', 'status': 'answered', 'answeredAt': paths.kit_stamp(), 'by': 'owner', 'answer': 'yes'} if i == 'dec-full' else None)
    assert gl.check_full_tests({**hook, 'cmd': 'KIT_DECISION="dec-full" KIT_TESTS_WIDE=1 python kitlib/tests/kit_tests.py --full'}) is None
    for cmd in ('KIT_DECISION=dec-full python crafty.py check -AllTests', 'KIT_DECISION=dec-nope KIT_TESTS_WIDE=1 python kitlib/tests/kit_tests.py --full',
                'python kitlib/bossy/bossy.py decide record -Gate other -Item full-suite -Question q -Answer yes -Source chat'):
        assert 'rule-full-near' in gl.check_full_tests({**hook, 'cmd': cmd}), cmd
    assert kt.refuse_wide(True, '', 0, False, env={'KIT_TESTS_WIDE': '1'}) == '' and kt.refuse_wide(False, '', 2, False, env={}) == ''
    assert 'refused' in kt.refuse_wide(False, '', 99, False, env={'KIT_TESTS_WIDE': '1', 'CLAUDECODE': '1'})   # never an agent session's
    assert kt.refuse_wide(True, '', 0, False, env={'KIT_TESTS_WIDE': 'idle', 'CLAUDECODE': '1'}) == ''   # the idle run's


def test_a_run_that_selects_no_test_fails(kt, monkeypatch):
    """Exit 2 and "nothing ran" for every way to select; 0 only where nothing is right: the plain pick of a change no area tests."""
    picked, said = [], []
    for name, fake in {'root_line': lambda: 'root', 'wide_ok': lambda *a: True, 'area_files': lambda: {'usage': []}, 'pick': lambda: (picked[-1], [], 1, 'b')}.items():
        monkeypatch.setattr(kt, name, fake)
    for argv, areas, code in ((['--area', ''], [], 2), (['--area', ','], [], 2), (['--marker', ''], [], 2), (['--marker', 'core'], [], 2), (['--set', 'essential'], [], 2),
                              ([], ['gone'], 2), (['--test', ','], [], 2), (['--mutants', ''], [], 2), (['--area', 'usage', '--marker', 'core'], [], 2), ([], [], 0)):
        picked.append(areas)
        said.clear()
        assert kt.run(argv, out=said.append) == code and ('nothing ran' in said[-1]) == bool(code) and 'red test' not in said[-1], (argv, said)


def test_coverage_capture_per_check_feeds_the_map(kt, tmp_path, monkeypatch, kitbag):
    """tests.policy.kit: a wide run (or KIT_TESTS_COVERAGE=1) captures each check's kit functions; the map replaces the areas run and drops checks whose code is gone."""
    assert [kt.cov_wanted(k, e) for k, e in (('full', {}), ('set', {}), ('pick', {}), ('pick', {'KIT_TESTS_COVERAGE': '1'}), ('full', {'KIT_TESTS_COVERAGE': '0'}),
                                              ('full', {'KIT_COV_DIR': 'x'}))] == [True, True, False, True, False, False]   # the last: a nested run
    raw, kit = tmp_path / 'cov', tmp_path / 'k'
    raw.mkdir()
    (kit / 'kitlib' / 'bossy').mkdir(parents=True)
    (kit / 'kitlib' / 'bossy' / 'a.py').write_text('def f():\n    pass\n', encoding='utf-8')
    for k in kt.COV_ENV:   # set, then delete: teardown removes what logstart writes
        monkeypatch.setenv(k, '')
        monkeypatch.delenv(k)
    cp, nid = kt.CovPlugin(str(raw), monitor=False), 'kitlib/tests/core/test_a_area.py::test_x[p]'   # the hooks alone: no tool id taken here
    cp.pytest_runtest_logstart(nid, None)
    assert clean_env(str(tmp_path / 'h'))['KIT_COV_SEG'] == cp.seg   # a child kitbag.py's hits count for this check
    cp.seen.update({(str(tmp_path / 'copy' / 'kitlib' / 'bossy' / 'a.py'), 'f'), (str(tmp_path / 'py' / 'json' / 'x.py'), 'g'),
                    (str(tmp_path / 'copy' / 'kitlib' / 'tests' / 'core' / 'test_a_area.py'), 't')})
    from _kit import proc
    cp.seen.add((proc.git.__code__.co_filename, 'git'))   # as this test process loaded it: pytest.ini's path goes over kitlib/tests/..
    cp.pytest_runtest_logfinish(nid, None)
    assert sorted(ln.split('\t')[2] for ln in Path(raw, f'py-w{os.getpid()}.tsv').read_text(encoding='utf-8').splitlines()) == ['f', 'git']   # stdlib and test code: not written
    ktb = kitbag.plugin('tests')
    mp = tmp_path / 'map.json'
    old = {'v': ktb.MAP_V, 'tree': 't9', 'trees': {'b': 't0'}, 'units': ['kitlib/gone.py#F', 'kitlib/bossy/a.py#old'], 'tests': {'o1': [0], 'o2': [1], 'o3': []}, 'area': {'o1': 'old', 'o2': 'b', 'o3': 'b'}, 'names': {}}
    mp.write_text(json.dumps(old), encoding='utf-8')
    monkeypatch.setattr(ktb, 'map_path', lambda project='kit', kit=None: str(mp))
    monkeypatch.setattr(ktb, 'policy', lambda project='kit', kit=None: {'on': True, 'coverage': ['python']})
    monkeypatch.setattr(ktb, 'kit_files', lambda kit: ['kitlib/bossy/a.py', 'kitlib/_kit/proc.py'])   # no git: a temp folder inside a repo lists nothing
    m = ktb.build_map(str(raw), 'x', 'abc', str(kit), known=set())
    assert (m['trees']['a-area'], m['trees']['b']) == ('abc', 't0')   # b's rows are that old
    new = ktb.check_id('a-area', 'test_x[p]')
    assert sorted(m['tests']) == sorted([new, 'o2', 'o3']) and sorted(m['units'][u] for u in m['tests'][new]) == ['kitlib/_kit/proc.py#git', 'kitlib/bossy/a.py#f']   # o1: its code is gone
    mp.write_text(json.dumps({**old, 'v': 1}), encoding='utf-8')   # its runs lost hits: the areas not run since stay late, also after the next run
    for _ in range(2):
        m = ktb.build_map(str(raw), 'x', 'abc', str(kit), known=set())
        assert sorted(m['tests']) == sorted([new, 'o2', 'o3']) and m['late'] == ['b']
    assert ktb.load_map('kit', str(kit))['late'] == {'b'}


@pytest.mark.real
def test_the_coverage_hook_writes_its_hits_without_an_error(tmp_path, kitbag):
    """A function that first runs while the hits are written (the writer's own generator) grew the set it read (full run 2026-12-26)."""
    hooked = tmp_path / 'hooked'
    hooked.mkdir()
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', 'import sys; sys.path.insert(0, sys.argv[1]); import kitbag', str(Path(kitbag.__file__).parent)],
                       env={**os.environ, 'KIT_COV_DIR': str(hooked), 'KIT_COV_SEG': 's'}, capture_output=True, encoding='utf-8', timeout=60)
    assert r.returncode == 0 and r.stderr == '' and any(ln.startswith('s\t') for f in hooked.iterdir() for ln in f.read_text(encoding='utf-8').splitlines()), r.stderr


def test_pick_over_cap_runs_as_one_pytest_over_the_slots(kt, tmp_path, monkeypatch):
    """N663: a pick or a land train over kitTests.maxAreas runs side by side in one pytest (xdist over the test slots), never chunk after chunk; no -x; an agent's --area over the cap stays refused."""
    monkeypatch.setenv('KIT_PARAM_KITTESTS_MAXAREAS', '2')
    monkeypatch.delenv('KIT_TESTS_WIDE', raising=False)
    monkeypatch.setenv('KIT_TESTS_RUNNER_OUTER', '1')   # no slot of the machine's pool
    ran, branch = [], ['main']
    have = {a: [f'kitlib/tests/m/test_{a}.py'] for a in 'abc'}

    def pytest_run(args, out, **kw):
        ran.append(args)
        raise KeyboardInterrupt   # the command line is the proof: nothing after it
    for name, fake in (('area_files', lambda: have), ('root_line', lambda: ''), ('work_tree', lambda: ('t', True)), ('new_files', lambda *a: []), ('head_line', lambda: (branch[0], 's')),
                       ('tested_hint', lambda *a: ''), ('param_overrides', list), ('reusable', lambda t, areas: {}), ('real_smokes', lambda *a, **k: {}), ('run_pytest', pytest_run),
                       ('pick', lambda *a: (list('abc'), [], 3, 'origin/main')), ('run_temp', lambda *a, **k: str(tmp_path)), ('last_log', lambda *a: str(tmp_path / 'x-kit-tests-last.txt'))):
        monkeypatch.setattr(kt, name, fake)

    def files():
        return [osp.basename(x) for x in ran[-1] if x.endswith('.py') and 'test_' in x]
    said = []
    with pytest.raises(KeyboardInterrupt):
        kt.run([], out=said.append)
    assert len(ran) == 1 and files() == ['test_a.py', 'test_b.py', 'test_c.py'] and '-x' not in ran[-1], (ran, said)
    assert kt.run(['--area', 'a,b,c'], out=said.append) == 2 and len(ran) == 1 and 'refused (rule-full-near)' in said[-1]
    branch[0] = 'kit/train'
    with pytest.raises(KeyboardInterrupt):
        kt.run(['--area', 'a,b,c', '--smoke', ''], out=said.append)
    assert len(ran) == 2 and files() == ['test_a.py', 'test_b.py', 'test_c.py']
    for name, fake in (('write_receipt', lambda *a, **k: None), ('reusable', lambda t, areas: dict.fromkeys(areas, 'abc123def'))):
        monkeypatch.setattr(kt, name, fake)
    branch[0] = 'main'
    for argv, n in ((['--area', 'a'], 2), (['--area', 'a', '--no-reuse'], 3)):   # a flake proof reruns a green area
        seen = []
        with contextlib.suppress(KeyboardInterrupt):
            kt.run(argv, out=seen.append)
        assert len(ran) == n and ('1 area reused as green from abc123def: a' in seen) == ('--no-reuse' not in argv), (argv, seen)
    assert kt.reused_lines({'b': 's1', 'a': 's1', 'c': 'tree t2'}) == ['2 areas reused as green from s1: a, b', '1 area reused as green from tree t2: c']


def test_root_line_warns_when_run_from_another_kit_checkout(kt, tmp_path):
    """A run from another kit checkout warns; the kit itself or a product repo prints only the root."""
    live, wt = tmp_path / 'live', tmp_path / 'wt'
    for d in (live, wt):
        (d / 'kitlib' / 'tests').mkdir(parents=True)
        (d / 'kitlib' / 'tests' / 'kit_tests.py').write_text('')
    assert kt.root_line(str(live), str(live)) == f'root: {live}' and kt.root_line(str(live), '') == f'root: {live}'
    assert 'WARN your folder is the kit checkout' in kt.root_line(str(live), str(wt)) and kt.root_line(str(live), str(tmp_path)) == f'root: {live}'   # a product repo: no warn


@pytest.mark.real
def test_whose_side_fault_it_is(kt):
    import mysqld
    assert kt.named_in_kit('kit_tests', kt.KIT) and not kt.named_in_kit('zq' + 'x7' * 9, kt.KIT)
    assert mysqld.started_after('7:2000', 1) and not mysqld.started_after('7:2000', 9) and mysqld.started_after('7', 9)   # ended before it was asked: still its start time


def test_junit_tables_and_pending(kt, tmp_path):
    x = tmp_path / 'j.xml'
    x.write_text('<testsuites><testsuite>'
                 '<testcase classname="tests.py.refs.test_tools" name="test_a" time="1.5"/>'
                 '<testcase classname="tests.py.refs.test_tools" name="test_b" time="0.5"><failure message="boom">trace</failure></testcase>'
                 '<testcase classname="tests.py.refs.test_tools" name="test_c" time="0"><skipped type="pytest.xfail" message="never here: no core port"/></testcase>'
                 '<testcase classname="tests.py.refs.test_gh" name="test_d" time="0"><skipped type="pytest.skip" message="gh is not logged in">f.py:3: gh is not logged in</skipped></testcase>'
                 '<testcase classname="" name="tests.py.refs.test_cv" time="0"><skipped type="pytest.skip" message="collection skipped">(f.py, 9, Skipped: never here: no cv2)</skipped></testcase>'
                 '</testsuite></testsuites>', encoding='utf-8')
    got = kt.parse_junit(str(x))
    a, gh, cv = got['tools'], got['gh'], got['cv']
    assert (gh['fail'], gh['pending'], gh['unrun']) == (1, 0, 1) and 'did not run: gh is not logged in' in gh['out'][0]   # it may run next time: not green
    assert (cv['fail'], cv['pending']) == (0, 1) and 'no cv2' in cv['waits'][0][1]
    assert kt.not_run({'tools': a, 'x': {'waits': [('test_e', '')]}}) == ['tools::test_c (never here: no core port)', 'x::test_e (no reason given)']
    assert (a['pass'], a['fail'], a['pending'], round(a['s'], 1)) == (1, 1, 1, 2.0) and a['out'][0].startswith('FAIL test_b') and a['checks'][1] == (0.5, 'F', 'test_b')


def test_area_print_caps_lines_and_points_to_the_logs(kt):
    text = ['FAIL t\n' + '\n'.join('x' * 300 for _ in range(50))]
    capped = kt.area_print(text, 'c')
    assert len(capped) == kt.AREA_PRINT_LINES + 1 and len(capped[1]) == 200 and '11 more line(s) of c' in capped[-1]
    assert len(kt.area_print(text, 'c', None)) == 51


def test_failed_area_log_header_rows_and_prune(kt, tmp_path):
    """A failed area keeps <area>-<yyyyMMdd-HHmmss>-<pid>.txt: header (seconds, RAM, slot), holders, rows, output; newest 20 stay."""
    d = tmp_path / 'kit-tests-fail'
    d.mkdir()
    for i in range(1, 22):
        p = d / f'old-{i}.txt'
        p.write_text('x')
        t = time.time() - i * 86400
        os.utime(p, (t, t))
    info = {'s': 3.2, 'fail': 1, 'checks': [(1.0, 'P', 'ok one'), (2.2, 'F', 'boom')], 'out': ['FAIL boom\ntrace']}
    path = kt.write_fail_log(str(d), 'c', info, {'seconds': 9, 'tree': 'abc', 'slot': 2, 'par': 3, 'ram_start': 41.5, 'ram_end': None, 'holders': ['run.lock.2.holder: pid 1']})
    assert re.fullmatch(r'c-\d{8}-\d{6}-\d+\.txt', osp.basename(path)) and len(list(d.iterdir())) == 20 and not (d / 'old-21.txt').exists()
    body = Path(path).read_text(encoding='utf-8')
    assert re.match(r'(?s)area c: exit 1, 3 s of a 9 s run, tree abc, slot 2 of 3, RAM 41% at start / not measured at end.*slot holders:\nrun\.lock\.2\.holder: pid 1\n'
                    r'seconds, result, check:\n1\.0\tP\tok one\n2\.2\tF\tboom\noutput:\nFAIL boom', body)
    assert 'no slot' in Path(kt.write_fail_log(str(d), 'c', info, {'seconds': 1})).read_text(encoding='utf-8')


def test_failed_area_log_write_error_is_a_line_never_a_failure(kt, tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    msg = kt.write_fail_log(str(blocker / 'sub'), 'c', {'s': 1, 'fail': 1, 'checks': [], 'out': []}, {'seconds': 1})
    assert msg.startswith('failed area log not written: ')


def test_receipt_appends_then_keeps_the_newest_rows(kt, tmp_path, monkeypatch):   # a whole rewrite per run: 150 KB each
    monkeypatch.setattr(kt, 'param_overrides', list)   # the caller's own settings
    rows = lambda: [json.loads(x)['tree'] for x in (tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()]
    for i in range(11):
        kt.write_receipt(str(tmp_path), f't{i}', True, 'main', {'a': 'pass' if i else 'fail', 'b': 'pass'}, keep=10, reused=['b'] if i == 2 else ())
    assert rows() == [f't{i}' for i in range(11)]   # under keep + 10 %: appended
    with open(tmp_path / 'kit-tests-areas.jsonl', 'a', encoding='utf-8') as fh:   # a torn row, then a newer fail on t1
        fh.write('{"tree":"t1","are\n' + json.dumps({'tree': 't1', 'areas': {'b': 'fail'}}) + '\n')
    assert kt.same_tree_passes('t1', ['a', 'b'], str(tmp_path)) == ['a']
    (tmp_path / 'kit-tests-areas.jsonl').write_text('\n'.join((tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[:11]) + '\n', encoding='utf-8')
    assert kt.same_tree_passes('t2', ['a', 'b', 'c'], str(tmp_path)) == ['a'] and kt.same_tree_passes('t0', ['a'], str(tmp_path)) == []   # a reuse is no run
    kt.write_receipt(str(tmp_path), 't11', True, 'main', {'a': 'pass'}, keep=10, sha='s1')
    assert rows() == [f't{i}' for i in range(2, 12)]
    kt.write_receipt(str(tmp_path), 't12', False, 'main', {'a': 'pass'}, keep=10, sha='s2', pending=['a::test_x (no gh)'])   # a dirty checkout: no sha, never reused by the train
    assert json.loads((tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-1])['pending'] == ['a::test_x (no gh)']
    with open(tmp_path / 'kit-tests-areas.jsonl', 'a', encoding='utf-8') as fh:   # a train reuse row is no run
        fh.write(json.dumps({'tree': 't13', 'areas': {}, 'fromAreas': {'a': 'pass'}, 'from': {'kit/x': 's1'}}) + '\n')
    shas = [json.loads(x).get('sha') for x in (tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-3:]]
    assert shas == ['s1', None, None] and kt.same_tree_passes('t13', ['a'], str(tmp_path)) == []
    last = lambda: json.loads((tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-1])
    monkeypatch.setattr(kt, 'new_files', lambda *a: ['skills/y.py'])
    for tree, state, new, passed in (('t14', 'pass', (), []), ('t14', 'pass', ['skills/x.py'], []), ('t15', 'pass', None, ['a']), ('t15', 'fail', (), []), ('t15', 'pass', (), [])):   # a file git did not track voids a pass, never a fail
        kt.write_receipt(str(tmp_path), tree, new is None, 'main', {'a': state}, new=new or ())
        assert last().get('untracked') == (None if new is None else sorted({*new, 'skills/y.py'})) and kt.same_tree_passes(tree, ['a'], str(tmp_path)) == passed, (tree, state, new)
    from _kit import jsonio, locks
    write, lock, seen = jsonio.write_atomic, locks.locked, []

    @contextlib.contextmanager
    def locked(f, **k):
        with lock(f, **k):
            yield seen.append('in')
        seen.append('out')
    monkeypatch.setattr(locks, 'locked', locked)
    monkeypatch.setattr(jsonio, 'write_atomic', lambda f, text: (seen.append('cut'), write(f, text)))
    kt.write_receipt(str(tmp_path), 'cut', True, 'main', {'a': 'pass'}, keep=3)
    assert seen == ['in', 'cut', 'out'] and len(rows()) == 3 and rows()[-1] == 'cut'   # another run's row is never lost to the cut

    def busy(*a, **k):
        raise TimeoutError
    monkeypatch.setattr(locks, 'locked', busy)
    kt.write_receipt(str(tmp_path), 'late', True, 'main', {'a': 'fail'}, keep=2)
    assert rows()[-2:] == ['cut', 'late'] and seen == ['in', 'cut', 'out']   # no lock: the row is added, nothing is cut
    monkeypatch.undo()
    assert kt.new_files(str(tmp_path / 'no-such-repo')) == ['?']   # git failed: unknown, never none


def test_a_run_under_param_overrides_is_no_proof_for_the_defaults(kt, tmp_path, monkeypatch):
    """KIT_PARAM_* set: no receipt row, so gate, reuse and train run the area again; the train's and the idle runs drop them."""
    for k in (*kt.param_overrides(), 'KIT_TESTS_WIDE'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('KIT_PARAM_KITTESTS_SLOTS', '5')
    kt.write_receipt(str(tmp_path), 't', True, 'kit/x', {'a': 'pass'}, sha='s')
    assert not os.listdir(tmp_path)
    seen = []
    monkeypatch.setattr(kt, '_run', lambda argv, out: seen.append(kt.param_overrides()) or 0)
    for br in ('kit/x', 'kit/train'):
        monkeypatch.setattr(kt, 'head_line', lambda br=br: (br, 's'))
        kt.run([])
    monkeypatch.setattr(kt, 'head_line', lambda: ('kit/x', 's'))
    monkeypatch.setenv('KIT_TESTS_WIDE', 'idle')
    kt.run([])
    assert seen == [['KIT_PARAM_KITTESTS_SLOTS'], [], []] and os.environ['KIT_PARAM_KITTESTS_SLOTS'] == '5'
    for k in ('KIT_API_BEAT', 'KIT_API_LEDGER', 'KIT_API_WHO'):   # a supervise beat starts the idle run: its shared answers and ledger are not the tests'
        monkeypatch.setenv(k, 'x')
    assert not [k for k in kt.pytest_env(str(tmp_path / 'a' / 'b' / 'c'), None, 't') if k.startswith('KIT_API_')]


def test_a_test_file_is_done_only_when_every_test_ended_green(kt, tmp_path):
    """DonePlugin: a failure in any phase or a crashed worker ('???') keeps the file out."""
    import types
    runs, done = dict(a=['', ''], b=['call', ''], c=['teardown'], d=['???'], e=['gh is not logged in'], f=['never here: no cv2']), tmp_path / 'done'
    pl, node = DonePlugin(str(done)), 'crafty/test_{}.py::t{}'.format
    for _worker in range(2):   # each reports the same list
        pl.pytest_xdist_node_collection_finished(None, [node(f, i) for f, ts in runs.items() for i in range(len(ts))])
    for f, ts in runs.items():
        for i, bad in enumerate(ts):
            for when in ('???',) if bad == '???' else ('setup', 'call', 'teardown'):
                pl.pytest_runtest_logreport(types.SimpleNamespace(nodeid=node(f, i), when=when, failed=when == bad, skipped=when == 'setup' and ' ' in bad, longrepr=bad))
    assert done.read_text(encoding='utf-8').splitlines() == ['crafty/test_a.py', '!crafty/test_b.py', '!crafty/test_c.py', '!crafty/test_d.py', '!crafty/test_e.py', 'crafty/test_f.py']


@pytest.mark.real   # git's list of tracked files
def test_a_saved_pass_counts_for_the_same_code_and_settings_only(kt, tmp_path, monkeypatch):
    """Saves: a changed file, --slow, env setting, config layer or Python voids the save; a cut or broken file counts as not run; an edit mid-run saves nothing."""
    from _kit import config
    kit, saved, tree, layers = tmp_path / 'kit', tmp_path / 'x-kit-tests-saved.json', ['t1'], {'pin': 1}
    kit.mkdir()
    git(kit, 'init', '-q')
    git(kit, 'read-tree', '--empty')   # an index
    assert kt.work_tree(str(kit))[1]
    git(kit, 'config', 'status.showUntrackedFiles', 'bogus')   # git status fails: never a clean checkout
    assert not kt.work_tree(str(kit))[1]
    git(kit, 'config', '--unset', 'status.showUntrackedFiles')
    monkeypatch.setattr(kt, 'last_log', lambda kit=None: str(tmp_path / 'x-kit-tests-last.txt'))
    monkeypatch.setattr(kt, 'work_tree', lambda kit=None: (tree[0], True))
    monkeypatch.setattr(config, 'layers', lambda kit=None: [('machine', dict(layers))])
    new = lambda t='t1', slow=False: kt.Saves(t, slow, str(kit))

    def ended(s, *files):   # one sweep of a run of the areas a, b (two files) and c
        s.done, s.need, s.open = str(tmp_path / 'done'), {'a': {'crafty/test_a.py'}, 'b': {'crafty/test_b.py', 'envy/test_b.py'}, 'c': {'envy/test_c.py'}}, ['a']
        (tmp_path / 'done').write_text(''.join(f'{f}\n' for f in files), encoding='utf-8')
        s.sweep()
    ended(new(), 'crafty/test_a.py', 'crafty/test_b.py')
    assert {a: r['smoke'] for a, r in new().read().items()} == {'a': True}   # b: its second file still runs
    assert new('t2').read() == new(slow=True).read() == new('').read() == {}
    layers['pin'] = 2
    assert new().read() == {}
    layers['pin'] = 1
    for obj, name, val, want in ((None, 'KIT_PARAM_X', '1', []), (None, 'KIT_AGENT', 'kitty-next', ['a']), (None, 'KIT_API_BEAT', 'b2', ['a']), (kt.sys, 'version', 'other', [])):   # another agent goes on with it
        with monkeypatch.context() as m:
            m.setattr(obj, name, val) if obj else m.setenv(name, val)
            assert list(new().read()) == want, name
    s = new()
    for tree[0] in ('t2', 't1'):   # an edit while c ran, then taken back: this run saves nothing more
        ended(s, 'envy/test_c.py')
    assert s.moved and list(new().read()) == ['a']
    ended(new(), 'envy/test_c.py')
    assert sorted(new().read()) == ['a', 'c']
    ended(new(), 'envy/test_c.py', '!crafty/test_a.py')   # a second run of this checkout fails a and is cut
    assert sorted(new().read()) == ['c']
    ended(new(), 'crafty/test_a.py')
    (kit / 'new.md').write_text('x', encoding='utf-8')
    assert sorted(new().read()) == ['a', 'c']
    git(kit, 'add', 'new.md')   # the same tree id, but the kit copies hold the file only now
    assert new().read() == {}
    git(kit, 'rm', '-q', '--cached', 'new.md')

    def held(kit=None):
        raise PermissionError('index held')
    with monkeypatch.context() as m:
        m.setattr(kt, 'work_tree', held)
        s = new()
        ended(s, 'crafty/test_b.py', 'envy/test_b.py')
    assert 'index held' in s.err and not s.moved
    s.sweep()   # tried again
    assert sorted(new().read()) == ['a', 'b', 'c']
    new().change(drop=['b'])
    new().change(drop=['a'])   # a runs again: its old pass goes first
    whole = saved.read_bytes()
    for cut in (whole[:len(whole) // 2], b'', b'\0' * len(whole), whole.replace(b'"c"', b'"d"')):
        saved.write_bytes(cut)
        assert new().read() == {}, cut[:20]
    saved.unlink()   # only the older copy is left: it still names a
    assert new().read() == {}
    new().change(add={'c': {'at': 'x', 'smoke': False}})
    new().change(drop=['c'])
    assert sorted(p.name for p in tmp_path.iterdir()) == ['done', 'kit']   # nothing saved: no file


def test_a_stopped_pick_keeps_saved_areas_until_their_smokes_ran(kt, tmp_path, monkeypatch):
    """A pick with sa in the save and red sb (-x): no receipt for sa, the next pick runs sa's smoke; --no-reuse takes nothing; a full run takes only rows with their coverage."""
    import types
    have = {'sa': ['kitlib/tests/crafty/test_sa.py'], 'sb': ['kitlib/tests/envy_tests/test_sb.py']}
    smoke = {'sm': ['kitlib/tests/crafty/test_sm.py::test_s']}
    ran, built, bad, skip = [], [], ['sb'], {}
    for name, fake in {
            'area_files': lambda: have, 'pick': lambda: (['sa', 'sb'], [], 1, 'b'), 'work_tree': lambda kit=None: ('t1', True), 'head_line': lambda *a: ('kit/x', 's'),
            'new_files': lambda *a: [],   # a stray untracked file of the real checkout: its smokes' pass would not count
            'root_line': lambda: '', 'tested_hint': lambda *a: '', 'reusable': lambda t, a: {}, 'real_smokes': lambda files, skip=(): smoke if have['sa'][0] in files else {},
            'run_temp': lambda keep=(): str(tmp_path), 'last_log': lambda *a: str(tmp_path / 'x-kit-tests-last.txt'), 'logs_dir': lambda *a: str(tmp_path), 'drive_roots': lambda: {},
            'record_history': lambda *a: '', 'rm_tree': lambda d: None, 'cov_start': lambda k, rt, out: '', 'cov_build': lambda d, t, out: built.append(d)}.items():
        monkeypatch.setattr(kt, name, fake)
    monkeypatch.setitem(sys.modules, 'mysqld', None)   # never the outer run's server
    for k in ('KIT_COV_DIR', 'KIT_TESTS_COVERAGE'):   # a capture run around this test
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('KIT_TESTS_RUNNER_OUTER', '1')
    monkeypatch.setenv('KIT_TESTS_WIDE', 'idle')

    def pytest_run(args, out, **kw):   # -x: the first failure ends it
        names = [re.search(r'test_(\w+)\.py', a)[1] for a in args if '.py' in a and 'test_' in a]
        ran.append(names)
        rows, red = '', False
        for n in names:
            red = n in bad
            rows += f'<testcase classname="{"envy_tests" if n == "sb" else "crafty"}.test_{n}" name="t" time="1">' + ('<failure>x</failure>' if red else f'<skipped message="{skip[n]}"/>' if n in skip else '') + '</testcase>'
            if red and '-x' in args:
                break
        Path(tmp_path, 'junit.xml').write_text(f'<testsuite>{rows}</testsuite>', encoding='utf-8')
        return types.SimpleNamespace(returncode=int(red), stdout='', stderr='')
    monkeypatch.setattr(kt, 'run_pytest', pytest_run)
    receipt = lambda: json.loads((tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-1])['areas']
    row = {'at': 'x', 'smoke': True, 'cov': None}
    saves = lambda: kt.Saves('t1', False)
    saves().change(add={'sa': row})
    seen = []
    assert kt.run([], out=seen.append) == 1 and ran[-1] == ['sb', 'sm'], seen
    assert receipt() == {'sb': 'fail'} and list(saves().read()) == ['sa']
    assert kt.run(['--no-reuse'], out=seen.append) == 1 and 'sa' in ran[-1]
    saves().change(add={'sa': row})
    bad.clear()
    assert kt.run([], out=seen.append) == 0 and ran[-1] == ['sb', 'sm'] and receipt() == {'sa': 'pass', 'sb': 'pass'} and saves().read() == {}
    owed, start = [], kt.Saves.start
    monkeypatch.setattr(kt.Saves, 'start', lambda self, done, need, open_, cov=None: (owed.append(list(open_)), start(self, done, need, open_, cov))[1])
    for add in ({'sa': row}, {}):   # a conductor older than N663 (--smoke-red): saved or run green, the receipt keeps it red
        saves().change(add=add)
        n = len(ran)
        kt.run(['--area', 'sa', '--smoke', '', '--smoke-red', 'sa'], out=seen.append)
        assert receipt() == {'sa': 'fail'} and saves().read() == {} and len(ran) == n + (not add), (add, seen)
    assert 'sa' in owed[-1]   # cut here, the saved area still owes the red smoke
    bad.append('sb')
    noted = lambda: json.loads((tmp_path / 'x-kit-tests-red.json').read_text(encoding='utf-8'))   # what --failed runs
    for red, smokes, want, kept in ((['sb'], {}, {'sa': 'pass', 'sb': 'fail'}, []),   # no smoke of its folder is open: its green outlives the stop and the fix of sb
                                    (['sb'], smoke, {'sb': 'fail'}, ['sa']),   # this run owes its folder's smoke, which never ran
                                    (['sm'], smoke, {'sa': 'fail'}, [])):   # ... which is red
        bad[:] = red
        monkeypatch.setattr(kt, 'real_smokes', lambda files, skip=(), smokes=smokes: smokes)
        saves().change(add={'sa': {**row, 'smoke': False}})
        assert kt.run([], out=seen.append) == 1 and receipt() == want and list(saves().read()) == kept, (red, smokes, seen)
        assert noted() == ['kitlib/tests/envy_tests/test_sb.py::t']   # a stopped run clears only files that ended green
    for bad[:], want in ((['sm'], 'fail'), ([], 'pass')):   # the smoke is still red on this tree: the area alone runs it too, its own pass is no proof
        kt.run(['--area', 'sa'], out=seen.append)
        assert ran[-1] == ['sa', 'sm'] and receipt() == {'sa': want}, (want, seen)
    kt.run(['--area', 'sa'], out=seen.append)
    assert ran[-1] == ['sa']   # green again: no smoke owed
    with monkeypatch.context() as m:   # the land train: its changed areas' smokes with no area left to run, or beside one reused meanwhile
        m.setattr(kt, 'reusable', lambda t, a: dict.fromkeys(a, 's'))
        m.setitem(have, 'sm', ['kitlib/tests/crafty/test_sm.py'])   # sm is a changed area too, but reused: its smoke runs all the same
        m.setattr(kt, 'real_smokes', lambda files, skip=(), own=None: smoke if have['sm'][0] not in (files if own is None else own) else {})
        reused = ['sa', 'sm']
        (tmp_path / 'kit-tests-areas.jsonl').unlink()   # sm ran green on this tree above
        m.setattr(kt, 'reusable', lambda t, a: {x: 's' for x in a if x in reused})
        for own, left, bad[:], want in (('', reused, ['sm'], {'sa': 'fail', 'sm': 'fail'}), ('sm', reused, ['sm'], {'sa': 'fail', 'sm': 'fail'})):   # sm: a bisect names it, the smaller tree reuses it
            assert kt.run(['--smoke', 'sa,sm', '--smoke-own', own], out=seen.append) == 1 and ran[-1] == ['sm'] and receipt() == want, (own, seen)
        reused.remove('sm')
        (tmp_path / 'kit-tests-areas.jsonl').unlink()
        assert kt.run(['--area', 'sa', '--smoke', 'sa,sm', '--smoke-own', 'sa,sm'], out=seen.append) == 0 and receipt() == {'sa': 'pass'}   # sm runs as an area in a later chunk
        (tmp_path / 'kit-tests-areas.jsonl').write_text('', encoding='utf-8')
        m.delitem(have, 'sm')
        m.setattr(kt, 'real_smokes', lambda files, skip=(): smoke if have['sa'][0] in files else {})
        m.setattr(kt, 'reusable', lambda t, a: dict.fromkeys(a, 's'))
        for argv, green in ((['--smoke', 'sa,sb'], {}), (['--area', 'sa', '--smoke', 'sa'], {'sa': 'pass'})):
            (tmp_path / 'kit-tests-areas.jsonl').unlink()
            for bad[:], want in ((['sm'], {'sa': 'fail'}), ([], green)):
                (tmp_path / 'x-kit-tests-last.txt').write_text('older run', encoding='utf-8')
                assert kt.run(argv, out=seen.append) == int('fail' in want.values()) and ran[-1] == ['sm'] and receipt() == want, (argv, seen)
                assert 'older run' not in (tmp_path / 'x-kit-tests-last.txt').read_text(encoding='utf-8')
            for more, tree, again in (([], 't1', 0), (['--no-reuse'], 't1', 1), ([], 't2', 1)):   # green on exactly this tree (the author's plain run): not run again
                m.setattr(kt, 'work_tree', lambda kit=None, tree=tree: (tree, True))
                n = len(ran)
                assert kt.run([*argv, *more], out=seen.append) == 0 and len(ran) == n + again, (argv, more, tree)
            m.setattr(kt, 'work_tree', lambda kit=None: ('t1', True))
    with monkeypatch.context() as m:   # the red smoke's own area named too: the red stays on sa
        m.setitem(have, 'sm', ['kitlib/tests/crafty/test_sm.py'])
        m.setattr(kt, 'real_smokes', lambda files, skip=(): smoke if have['sa'][0] in files and have['sm'][0] not in skip else {})
        both = ['--area', 'sa,sm']
        for argv, bad[:], want in (([], ['sm'], {'sa': 'fail'}), *[(both, ['sm'], {'sa': 'fail', 'sm': 'fail'})] * 2, (both, [], {'sa': 'pass', 'sm': 'pass'})):
            assert kt.run(argv, out=seen.append) == int('fail' in want.values()) and {a: receipt()[a] for a in want} == want, (argv, seen)
        import fixloop
        slow = []
        m.setattr(fixloop, 'note', lambda *a, **k: slow.append(k['slow']))
        kt.run(['--area', 'sb', '--slow'], out=seen.append)
        assert slow == [True]   # the red list hears of --slow: a slow test that passed leaves it
        m.setattr(fixloop, 'slow_in', lambda files: [f'{f}::t_slow' for f in files])
        for more, told in (([], True), (['--slow'], False)):
            kt.run(['--area', 'sb', *more], out=(lines := []).append)
            assert ('1 slow test(s) not run (--slow): test_sb.py::t_slow' in lines) == told, lines
    with monkeypatch.context() as m:   # a green receipt of a run without its slow tests is no answer to --slow
        m.setattr(kt, 'reusable', lambda t, a: dict.fromkeys(a, 's'))
        for more, again in ([], 0), (['--slow'], 1):
            n = len(ran)
            assert kt.run(['--area', 'sb', *more], out=seen.append) == 0 and len(ran) == n + again, more
    with monkeypatch.context() as m:   # the run's own side fault leaves no area green; another program's folder is a warning
        for mine, want in ((True, 'fail'), (False, 'pass')):
            m.setattr(kt, 'drive_roots', lambda: {str(tmp_path / 'root'): set()})
            m.setattr(kt, 'named_in_kit', lambda name, kit, mine=mine: mine)
            (tmp_path / 'root' / 'repo').mkdir(parents=True, exist_ok=True)
            assert kt.run(['--area', 'sb', '--no-reuse'], out=(lines := []).append) == int(mine) and receipt() == {'sb': want}, lines
            assert any(x.startswith('TEST-ROOT') and ('a warning only' in x) != mine for x in lines), lines
        m.setattr(kt, 'named_in_kit', lambda name, kit: True)   # only its smokes ran: the fault still leaves nothing green
        m.delitem(have, 'sm', raising=False)
        m.setattr(kt, 'real_smokes', lambda files, skip=(): smoke if have['sa'][0] in files else {})
        m.setattr(kt, 'reusable', lambda t, a: dict.fromkeys(a, 's'))
        (tmp_path / 'kit-tests-areas.jsonl').unlink()
        assert kt.run(['--area', 'sa', '--smoke', 'sa'], out=(lines := []).append) == 1 and receipt() == {'sa': 'fail'}, lines
        assert set(json.loads((tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-1])['smokes'].values()) == {'fail'}
    for n, why, want in (('sb', 'gh is not logged in', {'sb': 'fail'}), ('sb', 'never here: no cv2', {'sb': 'pass'}), ('sb', 'not reachable now: github: x', {'sb': 'pass'}), ('sm', 'gh is not logged in', {'sa': 'fail'})):
        skip.clear()
        skip[n] = why
        assert kt.run(['--area', 'sb'] if n == 'sb' else [], out=seen.append) == int('fail' in want.values()) and {a: receipt()[a] for a in want} == want, (n, why, seen)
        assert (have['sb'][0] + '::t' in noted()) == (want.get('sb') == 'fail'), noted()
    skip.clear()
    new = [['skills/x.py']]   # untracked as the run began, committed by its end: the row keeps it
    monkeypatch.setattr(kt, 'new_files', lambda *a: new.pop() if new else [])
    monkeypatch.setattr(kt, 'work_tree', lambda kit=None: ('t1', False))
    bad.clear()
    assert kt.run(['--area', 'sa,sb', '--no-reuse'], out=seen.append) == 0 and json.loads((tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-1])['untracked'] == ['skills/x.py']
    assert noted() == []
    last = lambda: json.loads((tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-1])
    trees = []

    def tree_now(kit=None):   # git status hides the file or failed (clean): it counts all the same; read before the tree: a git add meanwhile hides it
        new.clear()
        return trees.pop() if trees else 't1', True
    monkeypatch.setattr(kt, 'work_tree', tree_now)
    for add in ({}, {a: {**row, 'smoke': False} for a in have}):   # run now; all from the save (no pytest)
        saves().change(add=add)
        new[:], n = [['skills/x.py']], len(ran)
        assert kt.run(['--area', 'sa,sb'], out=seen.append) == 0 and last().get('untracked') == ['skills/x.py'] and 'sha' not in last() and len(ran) == n + (not add), add
    red_file, t = tmp_path / 'x-kit-tests-red.json', have['sb'][0] + '::t'
    red_file.write_text(json.dumps([t]), encoding='utf-8')
    trees[:] = ['t2', 't1']   # files changed during the run: its passes clear nothing
    assert kt.run(['--area', 'sb', '--no-reuse'], out=seen.append) == 5 and noted() == [t]
    red_file.unlink()
    with monkeypatch.context() as m:   # a smoke without a result is red
        m.setitem(have, 'sm', ['kitlib/tests/crafty/test_sm.py'])
        m.setattr(kt, 'run_pytest', lambda args, out, **kw: pytest_run([a for a in args if 'test_sm' not in a], out, **kw))
        assert kt.run([], out=seen.append) == 1 and have['sm'][0] in noted()
    for rc, skip['sb'] in ((3, 'never here: x'), (1, 'never here: x'), (1, 'gh is not logged in')):   # pytest itself crashed, or ended early (pytest.exit, exit 1 without a failed test): what ran of an area is no pass
        with monkeypatch.context() as m:
            m.setattr(kt, 'run_pytest', lambda args, out, rc=rc, **kw: pytest_run(args, out, **kw) and types.SimpleNamespace(returncode=rc, stdout='INTERNALERROR', stderr=''))
            assert kt.run(['--area', 'sa,sb', '--no-reuse'], out=seen.append) == 1 and receipt() == {'sa': 'fail', 'sb': 'fail'}, (rc, skip)
    skip.clear()
    red_file.unlink()
    saves().change(drop=have)
    monkeypatch.setattr(kt, 'run_pytest', lambda *a, **kw: Path(tmp_path, 'junit.xml').write_text('<testsuite><testcase classname="" name="envy_tests.test_sb" time="0"><error message="collection failure">ImportError: gone</error></testcase></testsuite>', encoding='utf-8')
                        and types.SimpleNamespace(returncode=2, stdout='', stderr=''))
    seen.clear()
    assert kt.run([], out=seen.append) == 1 and 'ImportError: gone' in seen and noted() == have['sb'] and receipt() == {'sb': 'fail'}   # a file that does not load
    monkeypatch.setattr(kt, 'run_pytest', pytest_run)
    for cov, names, build in ((None, ['sa', 'sb'], []), (str(tmp_path / 'gone'), ['sa', 'sb'], []), ('', ['sb'], []), (str(tmp_path), ['sb'], [str(tmp_path)])):
        saves().change(add={'sa': {**row, 'smoke': False, 'cov': cov}})
        built.clear()
        assert kt.run(['--full'], out=seen.append) == 0 and ran[-1] == names and built == build, (cov, ran[-1], built)
    # a cut run on another tree (t0): its pass is in the receipt before reuse is asked, and this run's save says what it ran on
    log = tmp_path / 'kit-tests-areas.jsonl'
    old = kt.Saves('t0', False)
    old.of = {'tree': 't0', 'clean': True, 'branch': 'kit/x', 'sha': 's0', 'new': []}
    handed = lambda: any(r['tree'] == 't0' for r in map(json.loads, log.read_text(encoding='utf-8').splitlines()))
    monkeypatch.setattr(kt, 'reusable', lambda t, a: {'sa': 'tree t0'} if 'sa' in a and handed() else {})
    monkeypatch.setattr(kt, 'real_smokes', lambda files, skip=(): {})
    seen_of = []
    monkeypatch.setattr(kt.Saves, 'start', lambda self, *a, **k: (seen_of.append(self.of), start(self, *a, **k))[1])
    bad[:] = []
    for argv, want in ((['--no-reuse'], ['sa', 'sb']), ([], ['sb'])):
        log.unlink()
        log.write_text('', encoding='utf-8')
        old.change(add={'sa': {**row, 'smoke': False}})
        assert kt.run(argv, out=seen.append) == 0 and ran[-1] == want and handed() == (not argv), (argv, seen)
    assert seen_of[-1] == {'tree': 't1', 'clean': True, 'branch': 'kit/x', 'sha': 's', 'new': []}


def test_tested_hint_names_a_head_already_green(kt, monkeypatch):
    from bossy.lib import kit_admin
    monkeypatch.setattr(kit_admin, 'head_passes', lambda sha, br: {'a': '2026-12-11T09:00', 'b': '2026-12-11T10:00'} if sha == 's1' else {})
    assert kt.tested_hint('s1', 'kit/x', ['a', 'b'], True).startswith('hint: HEAD s1 already ran these 2 area(s) green (2026-12-11T10:00)')
    assert kt.tested_hint('s1', 'kit/x', ['a', 'c'], True) == kt.tested_hint('s1', 'kit/x', ['a'], False) == kt.tested_hint('s2', 'kit/x', ['a'], True) == ''


def test_the_run_mark_is_the_lease_and_reaches_a_test_child(tmp_path, monkeypatch):
    from _kit import leases, proc, test_slots
    lease, mark = leases.new_lease('t', pid=os.getpid()), test_slots.run_mark(os.getpid(), proc.pid_start(os.getpid()))
    assert mark == test_slots.run_mark(lease['pid'], lease['pidStart'])
    monkeypatch.setenv(test_slots.RUN_ENV, mark)
    assert clean_env(str(tmp_path / 'h'))[test_slots.RUN_ENV] == mark


@pytest.mark.real   # real processes: a stopped run and what a test left
def test_a_run_ends_what_it_started_before_its_slots_are_freed(kt, monkeypatch):
    """A child whose parent has ended is ended too, on a normal end and on a stop; the shared mysqld is spared (end_children)."""
    from _kit import proc, test_slots
    env = {**os.environ, test_slots.RUN_ENV: test_slots.run_mark(os.getpid(), proc.pid_start(os.getpid()))}
    left = 'import subprocess, sys; print(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid, flush=True)'
    monkeypatch.setattr(proc, 'children_end_with_me', lambda on=True: True)   # this worker joins no job
    r = kt.run_pytest([sys.executable, '-c', left], lambda s: None, env=env)
    assert r.returncode == 0 and not proc.pid_alive(int(r.stdout))
    seen = []

    def stop(line):   # the first progress line: Ctrl-C
        seen.extend(test_slots.runner_children({'pid': os.getpid(), 'pidStart': proc.pid_start(os.getpid())}))
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        kt.run_pytest([sys.executable, '-c', left + '; import time; time.sleep(60)'], stop, beat=2, env=env)
    assert len(seen) >= 2 and not [p for p in seen if proc.pid_alive(p)]
    seen.clear()
    with pytest.raises(TimeoutError):
        kt.run_pytest([sys.executable, '-c', left + '; import time; time.sleep(60)'],
                      lambda s: seen.extend(test_slots.runner_children({'pid': os.getpid(), 'pidStart': proc.pid_start(os.getpid())})), beat=1, limit=4, env=env)
    assert seen and not [p for p in seen if proc.pid_alive(p)]


@pytest.mark.real
@pytest.mark.skipif(os.name == 'nt', reason='never here: Windows: a kill, see test_a_killed_runner_takes_its_children_down')
def test_sigterm_ends_the_pytest_tree(mini_kit, tmp_path):
    import signal
    from _kit import proc, test_slots
    slow = Path(mini_kit, 'kitlib', 'tests', 'crafty', 'test_slow_stop.py')
    slow.write_text('import time\n\n\ndef test_s():\n    time.sleep(60)\n', encoding='utf-8')
    p = subprocess.Popen([sys.executable, '-X', 'utf8', osp.join(mini_kit, 'kitlib', 'tests', 'kit_tests.py'), '--area', 'slow-stop'], cwd=mini_kit,
                         env=clean_env(str(tmp_path / 'home'), {'KIT_TESTS_WORKERS': '0'}), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lease, end = {'pid': p.pid, 'pidStart': proc.pid_start(p.pid)}, time.time() + 60
    while not test_slots.runner_children(lease) and time.time() < end:
        time.sleep(0.2)
    kids = test_slots.runner_children(lease)
    p.send_signal(signal.SIGTERM)
    p.wait(60)
    slow.unlink()
    assert kids and not [k for k in kids if proc.pid_alive(k)]


def test_run_temp_is_kit_owned_and_old_kept_ones_pruned(kt, tmp_path, monkeypatch):
    from _kit import paths
    monkeypatch.setattr(paths, 'kit_path', lambda name, create=False, kit=None: str(tmp_path / '.runtime' / name))   # never the caller's runtime
    d1 = kt.run_temp(str(tmp_path))
    assert osp.isdir(d1) and osp.basename(osp.dirname(d1)) == 'kit-tests' and str(tmp_path) in d1
    assert '--basetemp=' + osp.join(d1, 'tmp') in kt.pytest_args(['f.py'], [], False, 'j.xml', basetemp=osp.join(d1, 'tmp'))
    os.utime(d1, (0, 0))   # a failed run's folder past FAIL_TEMP_HOURS
    d2 = kt.run_temp(str(tmp_path))
    assert not osp.exists(d1) and osp.isdir(d2)
    os.rmdir(d2)   # out of the newest-2 window below
    monkeypatch.setattr(kt, 'run_alive', lambda pid, stamp: pid == 111)   # read-only files are pruned too; a live run is spared
    root = tmp_path / '.runtime' / 'tmp' / 'kit-tests'
    names = ('20261206-100000-111-a', '20261206-100001-222-b', '20261206-100002-333-c', '20261206-100003-444-d')
    for i, n in enumerate(names):
        (root / n / 'o').mkdir(parents=True)
        (root / n / 'o' / 'x').write_text('x', encoding='utf-8')
        os.chmod(root / n / 'o' / 'x', 0o444)
        t = time.time() - 600 + i
        os.utime(root / n, (t, t))
    kt.run_temp(str(tmp_path))
    assert [n for n in names if (root / n).exists()] == [names[0], names[2], names[3]]   # 111 live, 222 removed read-only and all

    def mtime(p, real=osp.getmtime):
        if p.endswith(names[3]):
            raise FileNotFoundError(p)   # a run that ends removes its folder between the listing and here
        return real(p)
    monkeypatch.setattr(osp, 'getmtime', mtime)
    assert osp.isdir(kt.run_temp(str(tmp_path)))


@pytest.fixture(scope='module')
def mini_kit(tmp_path_factory):
    """A throw-away kit with the runner, _kit and two areas: g (green) and c (fails); a git repo so the receipt has a tree."""
    base = tmp_path_factory.mktemp('rk') / '.claude'
    for rel in ('kitlib/tests/kit_tests.py', 'kitlib/tests/mysqld.py', 'kitlib/tests/helpers.py', 'kitlib/tests/conftest.py', 'kitlib/tests/pytest.ini', 'kitlib/crafty/kit.example.json', '.gitignore'):   # .gitignore: run files stay out of the receipt's tree
        os.makedirs(osp.dirname(base / rel), exist_ok=True)
        shutil.copyfile(osp.join(SRC, rel), base / rel)
    shutil.copytree(osp.join(SRC, 'kitlib', '_kit'), base / 'kitlib' / '_kit', ignore=shutil.ignore_patterns('__pycache__'))
    (base / 'kitlib' / 'tests' / 'crafty').mkdir()
    (base / 'kitlib' / 'tests' / 'crafty' / 'test_g.py').write_text('import os\n\n\ndef test_ok():\n    assert os.environ["KIT_TESTS_RUN"].startswith(os.environ["KIT_TESTS_RUNNER"] + "|")\n', encoding='utf-8')
    (base / 'kitlib' / 'tests' / 'crafty' / 'test_c.py').write_text('def test_boom():\n    assert False, "boom"\n', encoding='utf-8')
    (base / 'kitlib' / 'tests' / 'crafty' / 'test_m.py').write_text('import pathlib, subprocess, sys\n\n\ndef test_edits():\n    subprocess.run([sys.executable, "-c", "import sys; open(sys.argv[1], \'w\').close()", pathlib.Path(__file__).with_name("m.txt")], check=True)\n', encoding='utf-8')   # an edit mid-run by another process (the guard refuses the test's own)
    (base / 'kitlib' / 'tests' / 'crafty' / 'test_k.py').write_text(ENDS, encoding='utf-8')
    for a in (['init', '-q', '-b', 'main'], ['add', '-A'], ['commit', '-q', '-m', 'base']):
        git(base, *a)
    return str(base)


ENDS = '''import pytest


@pytest.fixture
def ends(request, tmp_path):
    (tmp_path / 'made.txt').write_text('x')
    assert 'setup' not in request.node.name
    yield
    assert 'teardown' not in request.node.name


def test_pass_1(ends): pass
def test_pass_2(ends): pass
def test_red_setup(ends): pass
def test_red_body(ends): assert False
def test_red_skip(ends): pytest.skip('later')
def test_red_teardown(ends): pass
'''


def _run(mini_kit, tmp_path, *args, workers='0'):
    env = clean_env(str(tmp_path / 'home'), {'KIT_TESTS_WORKERS': workers, 'KIT_TESTS_QUEUE_MINUTES': '1'})
    env.pop('KIT_TESTS_RUNNER', None)
    return subprocess.run([sys.executable, '-X', 'utf8', osp.join(mini_kit, 'kitlib', 'tests', 'kit_tests.py'), *args], capture_output=True, text=True, encoding='utf-8',
                          cwd=mini_kit, env=env, timeout=170)


@pytest.mark.slow
@pytest.mark.smoke
@pytest.mark.real   # the area's smoke: kit_tests.py as git and the gate call it
def test_end_to_end_green_writes_no_fail_log_red_keeps_one(mini_kit, tmp_path):
    fail_dir = osp.join(mini_kit, '.runtime', 'logs', 'kit-tests-fail')
    green = _run(mini_kit, tmp_path, '--area', 'g')
    assert green.returncode == 0, green.stdout + green.stderr
    assert '0 failure(s) in 1 area(s), 1 passed' in green.stdout and '== g ' not in green.stdout and not osp.exists(fail_dir)   # a green row: only in the log it names
    last = re.search(r'(?m)^full: (.+)$', green.stdout).group(1)
    assert re.search(r'(?m)^== g \(\d+ s\): 1 passed$', Path(last).read_text(encoding='utf-8'))
    assert 'TREE-MOVED' not in green.stdout
    temps = osp.join(mini_kit, '.runtime', 'tmp', 'kit-tests')
    assert os.listdir(temps) == []   # a passed run's pytest temp is gone
    red = _run(mini_kit, tmp_path, '--area', 'c')
    assert red.returncode == 1, red.stdout + red.stderr
    assert len(os.listdir(temps)) == 1 and 'pytest temp kept' in red.stdout
    logs = [f for f in os.listdir(fail_dir) if re.fullmatch(r'c-\d{8}-\d{6}-\d+\.txt', f)]
    assert len(logs) == 1 and 'failed area log: ' in red.stdout and '[c] test_boom' in red.stdout and 'assert False' in red.stdout and re.search(r'(?m)^== c \(\d+ s\): 0 passed, 1 failed$', red.stdout)
    body = Path(fail_dir, logs[0]).read_text(encoding='utf-8')
    assert re.match(r'area c: exit 1, \d+ s of a \d+ s run, .*RAM (\d+%|not measured) at start / (\d+%|not measured) at end', body) and 'FAIL test_boom' in body
    receipts = [json.loads(x) for x in Path(mini_kit, '.runtime', 'logs', 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()]
    assert receipts[-1]['areas'] == {'c': 'fail'} and receipts[0]['areas'] == {'g': 'pass'}
    moved = _run(mini_kit, tmp_path, '--area', 'm')   # its test edits the kit: the green it ran belongs to no tree
    assert moved.returncode == 5 and 'TREE-MOVED' in moved.stdout, moved.stdout + moved.stderr
    assert len(Path(mini_kit, '.runtime', 'logs', 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()) == len(receipts)
    again = _run(mini_kit, tmp_path, '--area', 'g', '--no-reuse', '--smoke-red', 'g')   # each run writes its own log; an old conductor's red smoke still fails
    assert again.returncode == 0 and re.findall(r'(?m)^== (\w) \(', Path(last).read_text(encoding='utf-8')) == ['g'], again.stdout + again.stderr
    assert json.loads(Path(mini_kit, '.runtime', 'logs', 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-1])['areas'] == {'g': 'fail'}


@pytest.mark.real   # two whole runs of the mini kit, one with xdist's workers
@pytest.mark.parametrize('workers', ['0', '2'])
def test_only_a_failed_test_keeps_its_temp_folder(mini_kit, tmp_path, workers):
    temps = Path(mini_kit, '.runtime', 'tmp', 'kit-tests')
    kept = lambda: {d.name: sorted(p.parent.name for p in d.rglob('made.txt')) for d in (temps.iterdir() if temps.is_dir() else [])}
    red, was = ['test_red_body0', 'test_red_setup0', 'test_red_skip0', 'test_red_teardown0'], kept()
    for n in (1, 2):   # the rerun has its own folders, the first run's stay
        r = _run(mini_kit, tmp_path, '--area', 'k', '--no-reuse', workers=workers)
        new = {k: v for k, v in kept().items() if k not in was}
        assert r.returncode == 1 and list(new.values()) == [red] * n, r.stdout + r.stderr
        assert all(any((temps / k / 'tmp').glob('popen-gw*')) == (workers == '2') for k in new)


@pytest.mark.slow
@pytest.mark.real   # a killed process tree and what the next run reads
def test_end_to_end_a_cut_run_goes_on_with_the_rest(mini_kit, tmp_path):
    """Killed after area sa: the next run runs only sb and the smoke of sa's folder, a red smoke fails the saved sa; changed code runs sa again."""
    import psutil
    tests, flags, logs = Path(mini_kit, 'kitlib', 'tests'), tmp_path / 'flags', Path(mini_kit, '.runtime', 'logs')
    flags.mkdir(parents=True)
    save = logs / 'check-logs' / '.claude-kit-tests-saved.json'

    def area(rel, name, body='', mark=''):
        (tests / rel).parent.mkdir(exist_ok=True)
        (tests / rel).write_text(f'import pathlib, time\nimport pytest\nD = pathlib.Path({str(flags)!r})\n\n\n{mark}def test_x():\n    with open(D / "ran", "a") as fh:\n'
                                 f'        fh.write("{name} ")\n{body}', encoding='utf-8')
    area('crafty/test_sa.py', 'sa')
    area('crafty/test_sm.py', 'sm', '    assert not (D / "red").exists()\n', '@pytest.mark.smoke\n')
    hold = '    while (D / "hold").exists():\n        time.sleep(0.1)\n'
    area('envy_tests/test_sb.py', 'sb', hold)
    rows = lambda: [x['areas'] for x in map(json.loads, (logs / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines())] if (logs / 'kit-tests-areas.jsonl').exists() else []
    argv = ['--area', 'sa,sb', '--smoke', 'sa,sb']   # as a pick's first chunk

    def ran():
        names = (flags / 'ran').read_text().split()
        (flags / 'ran').unlink()
        return names

    def cut():
        (flags / 'hold').touch()
        env = clean_env(str(tmp_path / 'home'), {'KIT_TESTS_WORKERS': '0', 'KIT_TESTS_QUEUE_MINUTES': '1'})
        p = subprocess.Popen([sys.executable, '-X', 'utf8', str(tests / 'kit_tests.py'), *argv], cwd=mini_kit, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            end = time.time() + 90
            while not (save.exists() and (flags / 'ran').read_text().split() == ['sa', 'sb']) and time.time() < end:
                time.sleep(0.1)
        finally:
            for c in [*psutil.Process(p.pid).children(recursive=True), p]:
                c.kill()
            p.wait(30)
            (flags / 'hold').unlink()
        assert save.exists() and ran() == ['sa', 'sb']
    before = rows()
    cut()
    assert rows() == before   # no gate counts the saved area yet
    (flags / 'red').touch()
    r = _run(mini_kit, tmp_path, *argv)
    assert r.returncode == 1 and ran() == ['sb', 'sm'], r.stdout + r.stderr
    assert re.search(r'(?m)^from the save, not run now: 1 area\(s\).*: sa \(.*\); running now: sb$', r.stdout) and '1 area(s) from the save' in r.stdout
    assert rows()[-1] == {'sa': 'fail', 'sb': 'pass'} and not save.exists()
    (flags / 'red').unlink()
    area('envy_tests/test_sb.py', 'sb', hold + '    assert D\n')   # other code: sb's receipt no longer covers it
    cut()
    area('crafty/test_sa.py', 'sa2')
    r = _run(mini_kit, tmp_path, *argv)
    assert r.returncode == 0 and ran() == ['sa2', 'sb', 'sm'] and 'from the save' not in r.stdout, r.stdout + r.stderr


@pytest.mark.real
def test_end_to_end_wide_refused_exit_2(mini_kit, tmp_path):
    r = _run(mini_kit, tmp_path, '--full')
    assert r.returncode == 2 and 'refused (rule-full-near)' in r.stdout




def test_a_run_that_finishes_no_test_for_long_is_killed(monkeypatch, tmp_path, kt):
    """One hung test held a slot for up to 6 h: no finished test for KIT_TESTS_STALL_MIN ends the run."""
    monkeypatch.setenv('KIT_TESTS_STALL_MIN', '0.01')
    with pytest.raises(TimeoutError, match='no test finished'):
        kt.run_pytest([sys.executable, '-c', 'import time; time.sleep(30)'], lambda s: None, beat=1, env={**os.environ, 'KIT_TESTS_DONE': str(tmp_path / 'done.txt')})


def test_a_cut_runs_passes_become_the_receipt_of_their_own_tree(kt, tmp_path, monkeypatch):
    saves = kt.Saves('', False)
    saves.file, saves.key, saves.of = str(tmp_path / 'saved.json'), 'k1', {'tree': 't1', 'clean': True, 'branch': 'b', 'sha': 's1'}
    saves.change(add={'sa': {'smoke': False}, 'sb': {'smoke': True}})
    receipts = tmp_path / 'kit-tests-areas.jsonl'
    saves.hand_over('t1', str(tmp_path))   # the same tree: the save still counts
    assert not receipts.exists() and os.path.exists(saves.file)
    saves.hand_over('t2', str(tmp_path))
    row = json.loads(receipts.read_text(encoding='utf-8'))
    assert (row['tree'], row['areas'], row['sha']) == ('t1', {'sa': 'pass'}, 's1') and not os.path.exists(saves.file)
    saves.of = {'tree': 't1', 'clean': False, 'branch': 'b', 'sha': 's1', 'new': ['x.py']}   # untracked in that run, added since
    saves.change(add={'sa': {'smoke': False}})
    receipts.unlink()
    monkeypatch.setattr(kt, 'new_files', lambda *a: [])
    saves.hand_over('t2', str(tmp_path))
    assert json.loads(receipts.read_text(encoding='utf-8'))['untracked'] == ['x.py']
