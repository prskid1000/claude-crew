"""runner: kitlib/tests/kit_tests.py (the port of kitlib/tests/kit_tests.py): area names, rule-full-near refusal, junit tables, the failed-area log
(<runtime>/logs/kit-tests-fail, newest 20), receipts, and one end-to-end run on a throw-away kit.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kit-tests-runner. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib.util, json, os, re, shutil, subprocess, sys, time
import os.path as osp
from pathlib import Path

import pytest

from conftest import SRC, clean_env
from helpers import git, write_tree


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
    agent = {'KIT_TESTS_WIDE': '1', 'CLAUDECODE': '1', 'KIT_DECISION': 'dec-full'}
    for rec, ok in (({'by': 'owner', 'answer': 'yes'}, True), ({'by': 'owner', 'answer': 'no'}, False), ({'by': 'kitty-1', 'answer': 'yes'}, False),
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
    cp.pytest_runtest_logfinish(nid, None)
    assert [ln.split('\t')[2] for ln in Path(raw, f'py-w{os.getpid()}.tsv').read_text(encoding='utf-8').splitlines()] == ['f']   # stdlib and test code: not written
    ktb = kitbag.plugin('tests')
    mp = tmp_path / 'map.json'
    mp.write_text(json.dumps({'units': ['kitlib/gone.py#F', 'kitlib/bossy/a.py#old'], 'tests': {'o1': [0], 'o2': [1], 'o3': []},
                              'area': {'o1': 'old', 'o2': 'b', 'o3': 'b'}, 'names': {}}), encoding='utf-8')
    monkeypatch.setattr(ktb, 'map_path', lambda project='kit', kit=None: str(mp))
    monkeypatch.setattr(ktb, 'policy', lambda project='kit', kit=None: {'on': True, 'coverage': ['python']})
    monkeypatch.setattr(ktb, 'kit_files', lambda kit: ['kitlib/bossy/a.py'])   # no git: a temp folder inside a repo lists nothing
    m = ktb.build_map(str(raw), 'x', 'abc', str(kit), known=set())
    new = ktb.check_id('a-area', 'test_x[p]')
    assert sorted(m['tests']) == sorted([new, 'o2', 'o3']) and [m['units'][u] for u in m['tests'][new]] == ['kitlib/bossy/a.py#f']   # o1: its code is gone


def test_pick_over_cap_runs_in_area_chunks(kt, tmp_path, monkeypatch):
    """A pick over kitTests.maxAreas runs in chunks; the pick's real smokes run once; a red chunk stops nothing; --no-reuse reuses no green area."""
    import types
    monkeypatch.setenv('KIT_PARAM_KITTESTS_MAXAREAS', '2')
    monkeypatch.setattr(kt, 'work_tree', lambda: ('t', True))
    monkeypatch.setattr(kt, 'new_files', lambda *a: new.pop() if new else [])
    new, said, calls, o = [[], ['skills/x.py'], ['skills/x.py']], [], [], types.SimpleNamespace(slow=False, detail=True, no_reuse=True)
    assert kt.run_chunks(list('abcdef'), o, said.append, lambda argv, out: calls.append(argv) or 0) == 5 and len(calls) == 2 and said[-1].endswith('not run: e,f')   # added to git between two chunks: chunk 1's smokes never saw it
    calls.clear()
    assert kt.run_chunks(list('abcde'), o, lambda s: None, lambda argv, out: calls.append(argv) or 0) == 0
    f = ['--detail', '--no-reuse']
    f = ['--tree', 't', *f]
    assert calls == [['--area', 'a,b', '--smoke', 'a,b,c,d,e', *f], ['--area', 'c,d', '--smoke', '', *f], ['--area', 'e', '--smoke', '', *f]]   # the pick's real smokes once
    for name, fake in (('area_files', lambda: {'a': ['f']}), ('root_line', lambda: ''), ('work_tree', lambda: ('t', True)), ('head_line', lambda: ('main', 's')),
                       ('tested_hint', lambda *a: ''), ('write_receipt', lambda *a, **k: None), ('reusable', lambda t, areas: dict.fromkeys(areas, 'abc123def')), ('param_overrides', list),
                       ('refuse_wide', lambda full, s, n, m, env=None: f'left {n}' if n else '')):   # stops right after the reuse step
        monkeypatch.setattr(kt, name, fake)
    log = tmp_path / 'last.txt'
    monkeypatch.setattr(kt, 'last_log', lambda *a: str(log))
    for argv, want in ((['--area', 'a'], '0 failure(s) in 0 area(s), 1 reused'), (['--area', 'a', '--no-reuse'], 'left 1')):   # a flake proof reruns a green area
        seen = []
        kt.run(argv, out=seen.append)
        assert want in seen and ('1 area reused as green from abc123def: a' in seen) == ('--no-reuse' not in argv), (argv, seen)
    assert kt.reused_lines({'b': 's1', 'a': 's1', 'c': 'tree t2'}) == ['2 areas reused as green from s1: a, b', '1 area reused as green from tree t2: c']
    log.write_text('chunk 1\n', encoding='utf-8')
    seen = []
    assert kt.run(['--area', 'a', '--smoke', ''], out=seen.append) == 0 and seen[-1] == f'full: {log}'
    assert log.read_text(encoding='utf-8').startswith('chunk 1\n') and '1 area reused as green from abc123def: a' in log.read_text(encoding='utf-8')   # a chunk adds its rows
    calls.clear()
    assert kt.run_chunks(list('abcde'), o, lambda s: None, lambda argv, out: calls.append(argv) or out('0 failure(s) in 0 area(s), 2 reused') or 0) == 0
    assert [c[3] for c in calls] == ['a,b,c,d,e'] * 3   # a chunk all reused meanwhile ran no smokes: the next one does
    calls.clear()
    monkeypatch.setattr(kt, 'area_files', lambda: {**{a: [f'kitlib/tests/{"m1" if a in "ac" else "m2"}/test_{a}.py'] for a in 'abcde'}, 's': ['kitlib/tests/m1/test_s.py']})

    def red(argv, out):
        calls.append(argv)
        out(f'  [{argv[1][0]}] test_x')
        if len(calls) == 1:
            out('== s real smoke (1 s): 0 passed, 1 failed')
        return 1
    said = []
    assert kt.run_chunks(list('abcde'), o, said.append, red) == 1 and len(calls) == 3   # every chunk runs, all failures at the end
    assert said[-5:] == ['All failures of the 3 chunks:', '  [a] test_x', '== s real smoke (1 s): 0 passed, 1 failed', '  [c] test_x', '  [e] test_x']
    assert '--smoke-red' not in calls[0] and [c[c.index('--smoke-red') + 1] for c in calls[1:]] == ['a,c'] * 2   # its folder's areas stay red
    for stop in (3, 5):   # queued out or files changed: the later chunks cannot count
        calls.clear()
        assert kt.run_chunks(list('abcde'), o, lambda s: None, lambda argv, out, stop=stop: calls.append(argv) or stop) == stop and len(calls) == 1
    said.clear()
    assert kt.run(['--area', 'a', '--smoke', '', '--tree', 'old'], out=said.append) == 5 and said[-1].startswith('TREE-MOVED')   # files changed since chunk 1: its smokes do not count for the new tree
    monkeypatch.setattr(kt, 'param_overrides', lambda: ['KIT_PARAM_X'])   # an override run takes no default pass
    monkeypatch.setenv('KIT_PARAM_X', '1')
    monkeypatch.delenv('KIT_TESTS_WIDE', raising=False)
    said.clear()
    kt.run(['--area', 'a'], out=said.append)
    assert 'left 1' in said and any(x.startswith('NO-RECEIPT') for x in said)


def test_root_line_warns_when_run_from_another_kit_checkout(kt, tmp_path):
    """A run from another kit checkout warns; the kit itself or a product repo prints only the root."""
    live, wt = tmp_path / 'live', tmp_path / 'wt'
    for d in (live, wt):
        (d / 'kitlib' / 'tests').mkdir(parents=True)
        (d / 'kitlib' / 'tests' / 'kit_tests.py').write_text('')
    assert kt.root_line(str(live), str(live)) == f'root: {live}' and kt.root_line(str(live), '') == f'root: {live}'
    assert 'WARN your folder is the kit checkout' in kt.root_line(str(live), str(wt)) and kt.root_line(str(live), str(tmp_path)) == f'root: {live}'   # a product repo: no warn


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


def test_a_test_file_is_done_only_when_every_test_ended_green(kt, tmp_path):
    """DonePlugin: a failure in any phase or a crashed worker ('???') keeps the file out."""
    import types
    runs, done = dict(a=['', ''], b=['call', ''], c=['teardown'], d=['???'], e=['gh is not logged in'], f=['never here: no cv2']), tmp_path / 'done'
    pl, node = kt.DonePlugin(str(done)), 'crafty/test_{}.py::t{}'.format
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
    for obj, name, val, want in ((None, 'KIT_PARAM_X', '1', []), (None, 'KIT_AGENT', 'kitty-next', ['a']), (kt.sys, 'version', 'other', [])):   # another agent goes on with it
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
    for add in ({'sa': row}, {}):   # a later chunk after a red smoke (--smoke-red): saved or run green, the receipt keeps it red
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
    for n, why, want in (('sb', 'gh is not logged in', {'sb': 'fail'}), ('sb', 'never here: no cv2', {'sb': 'pass'}), ('sm', 'gh is not logged in', {'sa': 'fail'})):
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
    assert '--basetemp=' + osp.join(d1, 'tmp') in kt.pytest_args(['a'], ['f.py'], [], False, False, 'j.xml', basetemp=osp.join(d1, 'tmp'))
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


def test_kit_template_links_stay_read_only_after_a_reset(tmp_path):   # a chmod through one link is the shared pristine's
    from conftest import KitTemplate, _build_once
    pr = tmp_path / 'pr'
    pr.mkdir()
    (pr / 'a.py').write_text('keep', encoding='utf-8')
    os.chmod(pr / 'a.py', 0o444)
    tpl = KitTemplate(str(pr))
    d1, d2 = tpl.fresh(str(tmp_path / 'd1')), tpl.fresh(str(tmp_path / 'd2'))
    os.rename(osp.join(d1, 'a.py'), osp.join(d1, 'b.py'))
    tpl.fresh(d1)
    with pytest.raises(PermissionError):
        open(osp.join(d2, 'a.py'), 'w')
    assert (pr / 'a.py').read_text(encoding='utf-8') == 'keep' and osp.isfile(osp.join(d1, 'a.py'))

    def boom(d):
        raise OSError('disk full')
    with pytest.raises(OSError):
        _build_once(str(tmp_path), 'tpl', boom)
    t0 = time.time()
    with pytest.raises(RuntimeError, match='disk full'):
        _build_once(str(tmp_path), 'tpl', boom)
    assert time.time() - t0 < 5   # waiters fail at once


def test_kit_template_links_writable_files_and_catches_an_in_place_write(tmp_path):   # 0.8 MB of .json / .md copied per kit
    from conftest import KitTemplate
    pr = tmp_path / 'pr'
    pr.mkdir()
    (pr / 'a.json').write_text('{}', encoding='utf-8')
    tpl = KitTemplate(str(pr))
    d1 = tpl.fresh(str(tmp_path / 'd1'))
    assert os.stat(osp.join(d1, 'a.json')).st_nlink == 2
    os.utime(osp.join(d1, 'a.json'), (1, 1))   # write_atomic's same-text touch: no change
    tpl.check()
    with open(osp.join(d1, 'a.json'), 'w', encoding='utf-8') as fh:
        fh.write('{"x": 1}')
    with pytest.raises(AssertionError, match='a.json: the kit template changed'):
        tpl.check()
    tpl.check()   # put back: only the writer's test fails
    assert (pr / 'a.json').read_text(encoding='utf-8') == '{}' and tpl.fresh(d1) and open(osp.join(d1, 'a.json')).read() == '{}'


def test_slot_kit_reuses_one_copy_and_resets_only_what_a_test_changed(tmp_path):
    """A slot kit is reused across tests; only what a test changed is reset."""
    from conftest import KitTemplate, slot_kit
    pr = tmp_path / 'pr'
    (pr / 'sub').mkdir(parents=True)
    (pr / 'a.json').write_text('{}', encoding='utf-8')
    (pr / 'sub' / 'b.md').write_text('b', encoding='utf-8')
    tpl, slot = KitTemplate(str(pr)), str(tmp_path / 'slot')
    run1 = slot_kit(tpl, slot, str(tmp_path / 't1' / '.claude'))
    os.makedirs(tmp_path / 't1')
    k1 = next(run1)
    os.makedirs(osp.join(k1, '.state'))
    os.remove(osp.join(k1, 'sub', 'b.md'))
    next(run1, None)
    assert osp.isdir(osp.join(slot, '.state')) and not osp.exists(k1)   # moved back as left
    keep = os.stat(osp.join(slot, 'a.json')).st_ino
    os.makedirs(tmp_path / 't2')
    run2 = slot_kit(tpl, slot, str(tmp_path / 't2' / '.claude'))
    k2 = next(run2)
    assert not osp.exists(osp.join(k2, '.state')) and open(osp.join(k2, 'sub', 'b.md')).read() == 'b'
    assert os.stat(osp.join(k2, 'a.json')).st_ino == keep and not osp.exists(slot)   # the untouched link kept: no new entry
    next(run2, None)
    assert osp.isdir(slot)


def test_slot_template_keeps_unchanged_files_across_runs(tmp_path, monkeypatch):
    """The next run's sync writes only what differs: same file kept, changed one new (the store's old version untouched), a removed one gone."""
    import conftest
    src, tpl, store = tmp_path / 'src', str(tmp_path / 'slot' / 'tpl'), str(tmp_path / 'store')
    write_tree(src, {'kitlib/a.py': 'x = 1', 'kitlib/b.py': 'y = 1', 'kitlib/old/c.py': 'z = 1', 'd.md': 'd'})
    monkeypatch.setattr(conftest, 'tracked', lambda src: ['d.md'])
    conftest.sync_template(tpl, None, store, src=str(src))
    ino = {n: os.stat(osp.join(tpl, n)).st_ino for n in ('kitlib/a.py', 'kitlib/b.py', 'd.md')}
    assert os.stat(osp.join(tpl, 'kitlib/a.py')).st_nlink == 2 and not os.access(osp.join(tpl, 'kitlib/a.py'), os.W_OK)
    (src / 'kitlib' / 'b.py').write_text('y = 2', encoding='utf-8')
    (src / 'kitlib' / 'old' / 'c.py').unlink()
    chmod, raced = os.chmod, []

    def another_worker_protects(p, mode):   # its link of the same file is read-only again before our remove
        if mode & 0o200 and p not in raced:
            return raced.append(p)
        chmod(p, mode)
    monkeypatch.setattr(os, 'chmod', another_worker_protects)
    conftest.sync_template(tpl, None, store, src=str(src))
    assert len(raced) == 2
    assert [os.stat(osp.join(tpl, n)).st_ino == i for n, i in ino.items()] == [True, False, True] and not osp.exists(osp.join(tpl, 'kitlib', 'old'))
    assert Path(tpl, 'kitlib', 'b.py').read_text(encoding='utf-8') == 'y = 2'
    assert sorted(p.read_text(encoding='utf-8') for p in Path(store).rglob('*.py')) == ['x = 1', 'y = 1', 'y = 2', 'z = 1']
    assert not [p for p in Path(store).rglob('*.py') if os.access(p, os.W_OK)]   # a removed link leaves the other runs' copies read-only


def test_slot_kit_copy_matches_the_next_runs_template(tmp_path):
    """A slot copy whose files match the next run's template is not relinked; writable files stay guarded."""
    import shutil
    from conftest import KitTemplate
    a = str(tmp_path / 'slot' / 'kit')
    src = tmp_path / 'src'
    src.mkdir()
    (src / 'a.json').write_text('{}', encoding='utf-8')
    (src / 'a.py').write_text('x = 1', encoding='utf-8')
    for run in ('r1', 'r2'):   # each run builds its template as copy_kit does: the source's time kept
        os.makedirs(tmp_path / run)
        shutil.copy2(src / 'a.json', tmp_path / run / 'a.json')
        os.link(src / 'a.py', tmp_path / run / 'a.py')   # .py: one store file per content
    KitTemplate(str(tmp_path / 'r1')).fresh(a)
    t2 = KitTemplate(str(tmp_path / 'r2'))
    ino = os.stat(osp.join(a, 'a.py')).st_ino
    t2.fresh(a)
    assert os.stat(osp.join(a, 'a.py')).st_ino == ino   # the next run's template matches: not relinked
    assert osp.samefile(osp.join(a, 'a.json'), tmp_path / 'r2' / 'a.json')   # writable: this run's pristine, check() guards it
    with open(osp.join(a, 'a.json'), 'w', encoding='utf-8') as fh:
        fh.write('{"x": 1}')
    with pytest.raises(AssertionError):
        t2.check()


def test_store_link_writes_a_py_version_once(tmp_path):
    """Each version of a file is stored once, read-only; a store entry written through a link is never reused."""
    from conftest import store_link, store_prune
    src, store, used = tmp_path / 'm.py', str(tmp_path / 'store'), set()
    src.write_text('X = 1\n', encoding='utf-8')
    a, b = str(tmp_path / 'a' / 'm.py'), str(tmp_path / 'b' / 'm.py')
    os.makedirs(osp.dirname(a)), os.makedirs(osp.dirname(b))
    assert store_link(str(src), a, store, used) and store_link(str(src), b, store, used)
    assert osp.samefile(a, b) and not os.access(b, os.W_OK)
    key = next(iter(used))
    os.chmod(osp.join(store, key, 'm.py'), 0o666)   # a write through a link (a cleanup left it writable): never trusted again
    with open(a, 'w', encoding='utf-8') as fh:
        fh.write('X = 2\n')
    c = str(tmp_path / 'c' / 'm.py')
    os.makedirs(osp.dirname(c))
    assert store_link(str(src), c, store) is False and not osp.exists(c)
    store_prune(store, set(), days=0)
    assert osp.isdir(osp.join(store, key))   # still linked by a and b: kept
    for p in (a, b):
        os.chmod(p, 0o666)
        os.remove(p)
    store_prune(store, {key}, days=0)
    assert osp.isdir(osp.join(store, key))   # this tree's version: kept
    store_prune(store, set(), days=0)
    assert not osp.exists(osp.join(store, key))
    assert store_link(str(src), str(tmp_path / 'none' / 'm.py'), store) is False   # no target folder: the caller copies


def _git_src(tmp_path):
    """A tiny kit source repo (files staged, nothing committed) and a git runner -> (src, git, tree)."""
    src = tmp_path / 'src'
    (src / 'kitlib').mkdir(parents=True)
    for f, t in (('a.md', 'a'), ('gone.md', 'x'), ('kitlib/b.json', '{}')):
        (src / f).write_text(t, encoding='utf-8')
    g = lambda d, *a: git(d, *a).stdout.strip()
    g(src, 'init', '-q')
    g(src, 'add', '-A')
    return src, g, g(src, 'write-tree')


@pytest.mark.real   # real git
def test_a_test_repo_holds_no_hook_samples(tmp_path):   # the test process's own git and a child's (clean_env)
    git(tmp_path, 'init', '-q', 'own')
    subprocess.run(['git', 'init', '-q', str(tmp_path / 'child')], env=clean_env(str(tmp_path / 'home')), check=True)
    for d in ('own', 'child'):
        assert not os.listdir(tmp_path / d / '.git' / 'hooks') and (tmp_path / d / '.git' / 'info' / 'exclude').is_file()


@pytest.mark.smoke
@pytest.mark.real   # real git
def test_slot_git_resets_a_dirty_checkout_to_the_next_tree(tmp_path):   # a 12 MB git kit copy per test, 10.7 MB per worktree add
    from conftest import slot_git
    (src, git, t1), slot = _git_src(tmp_path), str(tmp_path / 'slot')
    kc = slot_git(slot, t1, push=True, src=str(src))
    og = osp.join(slot, 'git', 'origin.git')
    assert git(kc, 'rev-parse', 'HEAD') == git(og, 'rev-parse', 'main') == git(kc, 'rev-parse', 'origin/main')
    keep = os.stat(osp.join(kc, 'kitlib', 'b.json')).st_mtime_ns
    (Path(kc) / 'a.md').write_text('dirty', encoding='utf-8')
    (Path(kc) / 'new.txt').write_text('x', encoding='utf-8')
    (Path(kc) / '.git' / 'hooks' / 'pre-commit').write_text('exit 1', encoding='utf-8')
    git(kc, 'branch', 'extra')
    git(kc, 'remote', 'remove', 'origin')
    exclude = (Path(kc) / '.git' / 'info' / 'exclude').read_text(encoding='utf-8')
    (Path(kc) / '.git' / 'info' / 'exclude').write_text('new.txt\n', encoding='utf-8')
    (Path(kc) / '.git' / 'rebase-merge').mkdir()   # a rebase a test left half done
    git(kc, 'worktree', 'add', '-q', '-b', 'wt2', str(tmp_path / 'wt2'))
    (src / 'a.md').write_text('a2', encoding='utf-8')
    (src / 'gone.md').unlink()
    git(src, 'add', '-A')
    t2 = git(src, 'write-tree')
    assert slot_git(slot, t2, src=str(src)) == kc
    assert (Path(kc) / 'a.md').read_text(encoding='utf-8') == 'a2' and not (Path(kc) / 'gone.md').exists() and not (Path(kc) / 'new.txt').exists()
    assert os.stat(osp.join(kc, 'kitlib', 'b.json')).st_mtime_ns == keep   # an unchanged file is never written again
    assert git(kc, 'for-each-ref', '--format=%(refname)') == 'refs/heads/main' and not git(og, 'for-each-ref')   # push=False: origin empty
    assert not (Path(kc) / '.git' / 'hooks' / 'pre-commit').exists() and git(kc, 'remote') == 'origin' and not git(kc, 'status', '--porcelain')
    assert (Path(kc) / '.git' / 'info' / 'exclude').read_text(encoding='utf-8') == exclude and not (Path(kc) / '.git' / 'rebase-merge').exists()
    assert len(git(kc, 'worktree', 'list').splitlines()) == 1
    head = git(kc, 'rev-parse', 'HEAD')
    assert slot_git(slot, t2, src=str(src)) == kc and git(kc, 'rev-parse', 'HEAD') == head and git(kc, 'rev-list', '--count', 'HEAD') == '1'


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
    (base / 'kitlib' / 'tests' / 'crafty' / 'test_m.py').write_text('import pathlib\n\n\ndef test_edits():\n    pathlib.Path(__file__).with_name("m.txt").write_text("x")\n', encoding='utf-8')   # an edit mid-run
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
    chunk = _run(mini_kit, tmp_path, '--area', 'g', '--no-reuse', '--smoke', '')   # a pick's next chunk adds its rows to the same log
    assert chunk.returncode == 0 and re.findall(r'(?m)^== (\w) \(', Path(last).read_text(encoding='utf-8')) == ['m', 'g'], chunk.stdout + chunk.stderr


@pytest.mark.real   # two whole runs of the mini kit, one with xdist's workers
@pytest.mark.parametrize('workers', ['0', '2'])
def test_only_a_failed_test_keeps_its_temp_folder(mini_kit, tmp_path, workers):
    temps = Path(mini_kit, '.runtime', 'tmp', 'kit-tests')
    kept = lambda: {d.name: sorted(p.parent.name for p in d.rglob('made.txt')) for d in (temps.iterdir() if temps.is_dir() else [])}
    red, was = ['test_red_body0', 'test_red_setup0', 'test_red_teardown0'], kept()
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
    tests, flags, logs = Path(mini_kit, 'kitlib', 'tests'), Path(mini_kit, '.runtime', 'flags'), Path(mini_kit, '.runtime', 'logs')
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


