"""runner: kitlib/tests/kit_tests.py (the port of kitlib/tests/kit_tests.py): area names, rule-full-near refusal, junit tables, the failed-area log
(<runtime>/logs/kit-tests-fail, newest 20), receipts, and one end-to-end run on a throw-away kit.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kit-tests-runner. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib.util, json, os, re, shutil, subprocess, sys, time
import os.path as osp
from pathlib import Path

import pytest

from conftest import SRC, clean_env
from helpers import git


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


def test_real_smokes_of_the_picked_marker_folders_only(kt, tmp_path):
    """owner 2026-12-04: an area's code change also runs that marker folder's `real` tests (never the picked files twice, never another folder)."""
    for d, f, src in (('core', 'test_a.py', ''), ('core', 'test_b.py', 'import pytest\n@pytest.mark.real\ndef test_w():\n    pass\ndef test_l():\n    pass\n'),
                      ('core', 'test_c.py', 'import pytest\npytestmark = [pytest.mark.real]\ndef test_x():\n    pass\n'),
                      ('refs', 'test_d.py', 'import pytest\n@pytest.mark.real\ndef test_y():\n    pass\n')):
        (tmp_path / d).mkdir(exist_ok=True)
        (tmp_path / d / f).write_text(src)
    assert kt.real_smokes(['kitlib/tests/core/test_a.py'], str(tmp_path)) == {'b': ['kitlib/tests/core/test_b.py::test_w'], 'c': ['kitlib/tests/core/test_c.py']}
    assert kt.real_smokes(['kitlib/tests/core/test_b.py'], str(tmp_path)) == {'c': ['kitlib/tests/core/test_c.py']}
    assert kt.real_smokes(['kitlib/tests/core/test_a.py'], str(tmp_path), skip={'kitlib/tests/core/test_c.py'}) == {'b': ['kitlib/tests/core/test_b.py::test_w']}   # a reused area's
    (tmp_path / 'core' / 'test_s.py').write_text('import pytest\n@pytest.mark.slow\n@pytest.mark.real\ndef test_z():\n    pass\n')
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


def test_pick_over_cap_runs_in_area_chunks(kt, monkeypatch):
    """A pick over kitTests.maxAreas runs in chunks; the pick's real smokes run once; it stops at the first red chunk; --no-reuse reuses no green area."""
    import types
    monkeypatch.setenv('KIT_PARAM_KITTESTS_MAXAREAS', '2')
    calls, o = [], types.SimpleNamespace(slow=False, detail=True, no_reuse=True)
    assert kt.run_chunks(list('abcde'), o, lambda s: None, lambda argv, out: calls.append(argv) or 0) == 0
    f = ['--detail', '--no-reuse']
    assert calls == [['--area', 'a,b', '--smoke', 'a,b,c,d,e', *f], ['--area', 'c,d', '--smoke', '', *f], ['--area', 'e', '--smoke', '', *f]]   # the pick's real smokes once
    for name, fake in (('area_files', lambda: {'a': ['f']}), ('root_line', lambda: ''), ('work_tree', lambda: ('t', True)), ('head_line', lambda: ('main', 's')),
                       ('tested_hint', lambda *a: ''), ('write_receipt', lambda *a, **k: None), ('reusable', lambda t, areas: list(areas)),
                       ('refuse_wide', lambda full, s, n, m, env=None: f'left {n}' if n else '')):   # stops right after the reuse step
        monkeypatch.setattr(kt, name, fake)
    for argv, want in ((['--area', 'a'], '0 failure(s) in 0 area(s), 1 reused'), (['--area', 'a', '--no-reuse'], 'left 1')):   # a flake proof reruns a green area
        seen = []
        kt.run(argv, out=seen.append)
        assert want in seen, (argv, seen)
    calls.clear()
    assert kt.run_chunks(list('abcde'), o, lambda s: None, lambda argv, out: calls.append(argv) or out('0 failure(s) in 0 area(s), 2 reused') or 0) == 0
    assert [c[3] for c in calls] == ['a,b,c,d,e'] * 3   # a chunk all reused meanwhile ran no smokes: the next one does
    calls.clear()
    assert kt.run_chunks(list('abcde'), o, lambda s: None, lambda argv, out: calls.append(argv) or 1) == 1 and len(calls) == 1   # stops at the first red chunk
    calls.clear()

    def mysqld_only(argv, out):   # a run-level failure line still runs the later chunks
        calls.append(argv)
        out('== a (1 s): 3 passed')
        if len(calls) > 1:
            return 0
        out('TEST-MYSQLD this run started the test mysqld 2 times')
        return 1
    assert kt.run_chunks(list('abcde'), o, lambda s: None, mysqld_only) == 1 and len(calls) == 3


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
                 '<testcase classname="tests.py.refs.test_tools" name="test_c" time="0"><skipped type="pytest.xfail" message="awaiting core porter"/></testcase>'
                 '</testsuite></testsuites>', encoding='utf-8')
    a = kt.parse_junit(str(x))['tools']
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


def test_receipt_appends_then_keeps_the_newest_rows(kt, tmp_path):   # a whole rewrite per run: 150 KB each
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
    kt.write_receipt(str(tmp_path), 't12', False, 'main', {'a': 'pass'}, keep=10, sha='s2')   # a dirty checkout: no sha, never reused by the train
    with open(tmp_path / 'kit-tests-areas.jsonl', 'a', encoding='utf-8') as fh:   # a train reuse row is no run
        fh.write(json.dumps({'tree': 't13', 'areas': {}, 'fromAreas': {'a': 'pass'}, 'from': {'kit/x': 's1'}}) + '\n')
    shas = [json.loads(x).get('sha') for x in (tmp_path / 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()[-3:]]
    assert shas == ['s1', None, None] and kt.same_tree_passes('t13', ['a'], str(tmp_path)) == []


def test_tested_hint_names_a_head_already_green(kt, monkeypatch):
    from bossy.lib import kit_admin
    monkeypatch.setattr(kit_admin, 'head_passes', lambda sha, br: {'a': '2026-12-11T09:00', 'b': '2026-12-11T10:00'} if sha == 's1' else {})
    assert kt.tested_hint('s1', 'kit/x', ['a', 'b'], True).startswith('hint: HEAD s1 already ran these 2 area(s) green (2026-12-11T10:00)')
    assert kt.tested_hint('s1', 'kit/x', ['a', 'c'], True) == kt.tested_hint('s1', 'kit/x', ['a'], False) == kt.tested_hint('s2', 'kit/x', ['a'], True) == ''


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
    """Each .py version is stored once and linked with a valid .pyc; a store entry written through a link is never reused."""
    import importlib.util
    from conftest import store_link, store_prune
    src, store, used = tmp_path / 'm.py', str(tmp_path / 'store'), set()
    src.write_text('X = 1\n', encoding='utf-8')
    a, b = str(tmp_path / 'a' / 'm.py'), str(tmp_path / 'b' / 'm.py')
    os.makedirs(osp.dirname(a)), os.makedirs(osp.dirname(b))
    assert store_link(str(src), a, store, used) and store_link(str(src), b, store, used)
    assert osp.samefile(a, b) and osp.samefile(importlib.util.cache_from_source(a), importlib.util.cache_from_source(b))
    with open(importlib.util.cache_from_source(b), 'rb') as fh:   # the linked .pyc is valid for the linked .py: its header names that mtime and size
        head, st = fh.read(16), os.stat(b)
    assert (int.from_bytes(head[8:12], 'little'), int.from_bytes(head[12:16], 'little')) == (int(st.st_mtime) & 0xFFFFFFFF, st.st_size)
    key = next(iter(used))
    os.chmod(osp.join(store, key, 'm.py'), 0o666)   # a write through a link (a cleanup left it writable): never trusted again
    with open(a, 'w', encoding='utf-8') as fh:
        fh.write('X = 2\n')
    c = str(tmp_path / 'c' / 'm.py')
    os.makedirs(osp.dirname(c))
    assert store_link(str(src), c, store) is False and not osp.exists(c)
    store_prune(store, set(), days=0)
    assert osp.isdir(osp.join(store, key))   # still linked by a and b: kept
    for p in (a, b, importlib.util.cache_from_source(a), importlib.util.cache_from_source(b)):
        os.chmod(p, 0o666)
        os.remove(p)
    store_prune(store, {key}, days=0)
    assert osp.isdir(osp.join(store, key))   # this tree's version: kept
    store_prune(store, set(), days=0)
    assert not osp.exists(osp.join(store, key))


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


CONTEND = r'''
import json, sys, time
from _kit import test_slots
kind, want, hold, out, rt = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), sys.argv[4], sys.argv[5]
got = test_slots.acquire(kind, want, wait_minutes=1, say=lambda s: None, rt=rt, poll=0.05)
import os
from _kit import paths
led = paths.kit_path('build-gate')
rec = {'kind': kind, 'got': got, 'gotAt': time.time(), 'ledger': json.load(open(os.path.join(led, f'{os.getpid()}.json')))['need']}
open(out, 'w').write(json.dumps(rec))
time.sleep(hold)
test_slots.release(got, rt=rt)
open(out, 'w').write(json.dumps({**rec, 'freedAt': time.time()}))
'''


def _contender(tmp_path, rt, name, kind, want, hold):
    import subprocess
    env = {**os.environ, 'PYTHONPATH': osp.join(SRC, 'kitlib'), 'CLAUDE_RUNTIME': str(tmp_path / 'runtime'), 'KIT_PARAM_KITTESTS_SLOTS': '3'}
    return subprocess.Popen([sys.executable, '-X', 'utf8', '-c', CONTEND, kind, str(want), str(hold), str(tmp_path / f'{name}.json'), rt], env=env)


def _record(tmp_path, name, key, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        with __import__('contextlib').suppress(OSError, ValueError):
            r = json.loads((tmp_path / f'{name}.json').read_text())
            if key in r:
                return r
        time.sleep(0.05)
    raise AssertionError(f'{name}: no {key} in {timeout} s')


@pytest.mark.real   # real processes contend for one pool
def test_test_slots_serve_the_train_first_and_leave_nothing(tmp_path):   # owner 2026-12-09: the train never waits behind agent runs
    rt = str(tmp_path / 'slots')
    blocker = _contender(tmp_path, rt, 'blocker', 'agent', 3, 3)
    b = _record(tmp_path, 'blocker', 'gotAt')
    assert b['got'] == [1, 2]   # agent runs share all but one slot (3 slots)
    agent = _contender(tmp_path, rt, 'agent', 'agent', 2, 0.2)
    qf = osp.join(rt, 'queue', f'{agent.pid}.json')
    for _ in range(1200):   # the agent run queues first
        if osp.isfile(qf):
            break
        time.sleep(0.05)
    assert osp.isfile(qf), 'the agent run never queued'
    train = _contender(tmp_path, rt, 'train', 'train', 3, 3)
    t = _record(tmp_path, 'train', 'gotAt')
    for p in (blocker, agent, train):
        assert p.wait(60) == 0
    b, a, t = (_record(tmp_path, n, 'freedAt') for n in ('blocker', 'agent', 'train'))
    assert (b['ledger'], t['ledger'], a['ledger']) == (1.0, 0.5, 1.0)   # the gate counts each run's slots (SLOT_GB each)
    assert t['got'] == [3] and t['gotAt'] < b['freedAt']   # the kept slot: the train never waits behind agent runs
    assert a['gotAt'] > t['freedAt'] and len(a['got']) == 2   # the earlier queued agent run waits while the train runs
    ledger = osp.join(tmp_path, 'runtime', 'work', 'build-gate')   # the children's runtime
    assert not [n for n in os.listdir(rt) if n.endswith('.json')] and not os.listdir(osp.join(rt, 'queue'))   # no lease or queue entry left
    assert not osp.isdir(ledger) or not [f for f in os.listdir(ledger) if f.endswith('.json')]


def test_test_slot_of_a_dead_runner_is_freed_after_the_grace(tmp_path, monkeypatch):
    from _kit import test_slots
    rt = str(tmp_path / 'slots')
    os.makedirs(rt)
    dead = {'slot': 1, 'kind': 'agent', 'pid': 2 ** 22 + 7, 'pidStart': '2020-01-01T00:00:00.0000000Z', 'at': '2020-01-01T00:00:00Z'}
    (tmp_path / 'slots' / '1.json').write_text(json.dumps(dead), encoding='utf-8')
    monkeypatch.setenv('KIT_PARAM_IDLE_GRACEMINUTES', '10')
    assert 1 in test_slots.held(rt) and json.loads((tmp_path / 'slots' / '1.json').read_text())['graceLeft'] == 10   # its grace runs
    o = json.loads((tmp_path / 'slots' / '1.json').read_text())
    (tmp_path / 'slots' / '1.json').write_text(json.dumps({**o, 'seen': '2020-01-01T00:00:00.000Z'}), encoding='utf-8')   # first seen dead long ago
    assert test_slots.held(rt) == {} and not (tmp_path / 'slots' / '1.json').exists()
    (tmp_path / 'slots' / '1.json').write_text(json.dumps({**dead, 'branch': 'kit/x'}), encoding='utf-8')
    assert 1 in test_slots.held(rt, branch='kit/y') and test_slots.held(rt, branch='kit/x') == {}   # its own branch acquiring: freed at once


@pytest.mark.parametrize('me,live,waiting,want', [
    ({'kind': 'agent', 'pid': 1, 'want': 3}, {}, [{'kind': 'hold', 'pid': 9}, {'kind': 'agent', 'pid': 1}], []),   # a train's turn queues agent runs
    ({'kind': 'agent', 'pid': 1, 'want': 3}, {1: {'kind': 'train'}}, [{'kind': 'agent', 'pid': 1}], []),   # a running train too
    ({'kind': 'wide', 'pid': 1, 'want': 3}, {1: {'kind': 'agent'}}, [{'kind': 'wide', 'pid': 1}], []),   # a wide run waits for agent runs
    ({'kind': 'agent', 'pid': 2, 'want': 1}, {}, [{'kind': 'agent', 'pid': 1}, {'kind': 'agent', 'pid': 2}], []),   # oldest first
    ({'kind': 'agent', 'pid': 1, 'want': 5}, {}, [{'kind': 'agent', 'pid': 1}], [1, 2]),   # agent runs keep one slot free
    ({'kind': 'train', 'pid': 1, 'want': 3}, {1: {'kind': 'agent'}, 2: {'kind': 'agent'}}, [{'kind': 'hold', 'pid': 9}, {'kind': 'train', 'pid': 1}], [3]),
])
def test_test_slot_grant_order(me, live, waiting, want):
    from _kit import test_slots
    assert test_slots._grant(me, live, waiting, 3) == want


def test_test_slot_prune_drops_broken_extra_and_old_slots_never_a_leased_one(tmp_path):   # /learny: a broken slot is rebuilt on its next lease
    from _kit import paths, proc, test_slots
    rt = tmp_path / 'slots'
    for n in ('1', '2', '7', '0-kit'):
        (rt / n / 'git' / '.claude' / '.git' / 'objects' / 'info').mkdir(parents=True)
        (rt / n / 'git' / '.claude' / '.git' / 'objects' / 'info' / 'alternates').write_text(str(tmp_path / 'gone') + '\n', encoding='utf-8')
    os.utime(rt / '0-kit', (1, 1))
    (rt / '2.json').write_text(json.dumps({'slot': 2, 'kind': 'agent', 'pid': os.getpid(), 'pidStart': proc.pid_start(os.getpid()), 'at': paths.kit_stamp()}), encoding='utf-8')
    gone = []
    test_slots.prune(lambda p, why: gone.append((osp.basename(p), why)), rt=str(rt))
    assert sorted(n for n, _ in gone) == ['0-kit', '1.dead', '7.dead'] and 'alternate object store' in dict(gone)['1.dead'] and 'past kitTests.slots' in dict(gone)['7.dead']
    assert test_slots.lines(str(rt))[0].startswith('  test slot 2: agent')


@pytest.fixture(scope='module')
def mini_kit(tmp_path_factory):
    """A throw-away kit with the runner, _kit and two areas: g (green) and c (fails); a git repo so the receipt has a tree."""
    base = tmp_path_factory.mktemp('rk') / '.claude'
    for rel in ('kitlib/tests/kit_tests.py', 'kitlib/tests/mysqld.py', 'kitlib/tests/helpers.py', 'kitlib/tests/conftest.py', 'kitlib/tests/pytest.ini', 'kitlib/crafty/kit.example.json'):
        os.makedirs(osp.dirname(base / rel), exist_ok=True)
        shutil.copyfile(osp.join(SRC, rel), base / rel)
    shutil.copytree(osp.join(SRC, 'kitlib', '_kit'), base / 'kitlib' / '_kit', ignore=shutil.ignore_patterns('__pycache__'))
    (base / 'kitlib' / 'tests' / 'crafty').mkdir()
    (base / 'kitlib' / 'tests' / 'crafty' / 'test_g.py').write_text('def test_ok():\n    assert True\n', encoding='utf-8')
    (base / 'kitlib' / 'tests' / 'crafty' / 'test_c.py').write_text('def test_boom():\n    assert False, "boom"\n', encoding='utf-8')
    for a in (['init', '-q', '-b', 'main'], ['add', '-A'], ['commit', '-q', '-m', 'base']):
        git(base, *a)
    return str(base)


def _run(mini_kit, tmp_path, *args):
    env = clean_env(str(tmp_path / 'home'), {'KIT_TESTS_WORKERS': '0', 'KIT_TESTS_QUEUE_MINUTES': '1'})
    env.pop('KIT_TESTS_RUNNER', None)
    return subprocess.run([sys.executable, '-X', 'utf8', osp.join(mini_kit, 'kitlib', 'tests', 'kit_tests.py'), *args], capture_output=True, text=True, encoding='utf-8',
                          cwd=mini_kit, env=env, timeout=170)


@pytest.mark.slow
@pytest.mark.real   # the area's smoke: kit_tests.py as git and the gate call it
def test_end_to_end_green_writes_no_fail_log_red_keeps_one(mini_kit, tmp_path):
    fail_dir = osp.join(mini_kit, '.runtime', 'logs', 'kit-tests-fail')
    green = _run(mini_kit, tmp_path, '--area', 'g')
    assert green.returncode == 0, green.stdout + green.stderr
    assert re.search(r'(?m)^== g \(\d+ s\): 1 passed$', green.stdout) and '0 failure(s) in 1 area(s)' in green.stdout and not osp.exists(fail_dir)
    temps = osp.join(mini_kit, '.runtime', 'tmp', 'kit-tests')
    assert os.listdir(temps) == []   # a passed run's pytest temp is gone
    red = _run(mini_kit, tmp_path, '--area', 'c')
    assert red.returncode == 1, red.stdout + red.stderr
    assert len(os.listdir(temps)) == 1 and 'pytest temp kept' in red.stdout
    logs = [f for f in os.listdir(fail_dir) if re.fullmatch(r'c-\d{8}-\d{6}-\d+\.txt', f)]
    assert len(logs) == 1 and 'failed area log: ' in red.stdout and '[c] test_boom' in red.stdout
    body = Path(fail_dir, logs[0]).read_text(encoding='utf-8')
    assert re.match(r'area c: exit 1, \d+ s of a \d+ s run, .*RAM (\d+%|not measured) at start / (\d+%|not measured) at end', body) and 'FAIL test_boom' in body
    receipts = [json.loads(x) for x in Path(mini_kit, '.runtime', 'logs', 'kit-tests-areas.jsonl').read_text(encoding='utf-8').splitlines()]
    assert receipts[-1]['areas'] == {'c': 'fail'} and receipts[0]['areas'] == {'g': 'pass'}


@pytest.mark.real
def test_end_to_end_wide_refused_exit_2(mini_kit, tmp_path):
    r = _run(mini_kit, tmp_path, '--full')
    assert r.returncode == 2 and 'refused (rule-full-near)' in r.stdout


@pytest.mark.real
def test_impact_pick_counts_only_edited_lines_of_a_moved_file(tmp_path, kitbag):
    """kitbag_flow diff_u0: a renamed file, or one copied behind a forwarder at its old path, changes only its edited lines."""
    fl, r = kitbag.plugin('flow'), str(tmp_path)
    g = lambda *a: git(r, *a).stdout
    body = ''.join(f'line {i} of a body long enough to stay similar\n' for i in range(40))
    for n in ('a.py', 'b.py'):
        (tmp_path / n).write_text(body, encoding='utf-8')
    g('init', '-q')
    g('add', '-A')
    g('commit', '-qm', 'base')
    mb = g('rev-parse', 'HEAD').strip()
    (tmp_path / 'lib').mkdir()
    g('mv', 'a.py', 'lib/a.py')
    (tmp_path / 'lib' / 'b.py').write_text(body.replace('line 7 of', 'line seven of'), encoding='utf-8')
    (tmp_path / 'b.py').write_text('forwarder\n', encoding='utf-8')
    g('add', '-A')
    assert fl.renamed_from(r, mb, 'lib/a.py') == 'a.py' and fl.hunk_lines(r, mb, 'lib/a.py') == []
    assert fl.renamed_from(r, mb, 'lib/b.py') == 'b.py' and fl.hunk_lines(r, mb, 'lib/b.py') == [8]


def test_prelude_picks_the_areas_of_every_workflow_carrying_it(monkeypatch, kitbag):
    """A change to the shared prelude picks the areas of every workflow that bundles it."""
    fl, sc = kitbag.plugin('flow'), kitbag.plugin('scaffold')
    monkeypatch.setattr(sc, 'bundle_sources', lambda kit, files=None: {'workflows/b.js': ['workflows/b/p1-m.js'], 'workflows/t.js': []})
    orig, by = fl.pick_areas, {'workflows/b.js': ['buildy', 'shared'], 'workflows/t.js': ['tidy']}
    monkeypatch.setattr(fl, 'pick_areas', lambda kit, data, texts, path, mb, r=None, stable=None, cover=True:
                        orig(kit, data, texts, path, mb, r, stable, cover) if path == sc.SHARED else (by[path], [f'{path}: x']))
    areas, why = fl.pick_areas(SRC, {}, {}, sc.SHARED, 'HEAD')
    assert areas == ['buildy', 'shared', 'tidy'] and why[0] == f'{sc.SHARED}: shared by 2 workflow(s)'


def test_hub_pick_skips_nested_helpers_and_short_names_unless_alone(monkeypatch, kitbag):
    """pick_areas over kitTests.maxAreas: a changed line names its outermost function, never a nested helper; a name under 5
    characters counts only when no other changed part names an area."""
    fl, f = kitbag.plugin('flow'), 'kitlib/x/js_tdz.py'
    monkeypatch.setattr(fl, 'kit_param', lambda k: 2)
    monkeypatch.setattr(fl, 'pointer_edit', lambda *a: None)
    monkeypatch.setattr(fl, 'hunk_lines', lambda *a: [3, 21])
    nodes = [['check_tdz()', 'fn', 0, 1, 0, '', 10], ['walk()', 'fn', 0, 2, 0, '', 5], ['run()', 'fn', 0, 20, 0, '', 25]]
    t = lambda *src: {f: '', **{f'kitlib/tests/core/test_{n}.py': s for n, s in zip(('alpha', 'beta', 'gamma'), src)}}
    pick = lambda texts: fl.pick_areas(SRC, {'nodes': nodes, 'files': [{'id': f}], 'edges': []}, texts, f, 'HEAD', {'areas': ['alpha', 'beta', 'gamma']}, cover=False)[0]
    assert pick(t('walk(x)\n', 'run(y)\n', 'check_tdz(z)\n')) == ['gamma']
    assert pick(t('walk(x)\n', 'run(y)\n', '')) == ['beta']
    assert pick(t('walk(x)\n', 'run(y)\n', "[py, 'js_tdz.py', 'selftest']\n")) == ['beta', 'gamma']   # the file's own selftest rides any change


@pytest.mark.real
def test_gap_counts_a_pure_function_rename_as_renamed(tmp_path, kitbag):
    """kitbag_flow diff_renames / rename_lines: a def renamed with the same signature and its call sites are rename lines (no new
    test asked); a line that also changes logic, or a def whose signature changed, is not."""
    fl, r = kitbag.plugin('flow'), str(tmp_path)
    g = lambda *a: git(r, *a).stdout
    (tmp_path / 'm.py').write_text('def invoke_shell(cmd, log=None):\n    return cmd\n\n\ndef keep(a):\n    return a\n', encoding='utf-8')
    (tmp_path / 'c.py').write_text('import m\nx = m.invoke_shell("a")\ny = m.invoke_shell("b") + 1\nz = "m:invoke_shell_x"\n', encoding='utf-8')
    g('init', '-q')
    g('add', '-A')
    g('commit', '-qm', 'base')
    mb = g('rev-parse', 'HEAD').strip()
    (tmp_path / 'm.py').write_text('def run_shell(cmd, log=None):\n    return cmd\n\n\ndef kept(a, b=0):\n    return a\n', encoding='utf-8')
    (tmp_path / 'c.py').write_text('import m\nx = m.run_shell("a")\ny = m.run_shell("b") + 2\nz = "m:invoke_shell_x"\n', encoding='utf-8')
    rn = fl.diff_renames(r, mb, ['m.py', 'c.py'])
    assert rn == {'invoke_shell': 'run_shell'}   # keep -> kept changed its signature: not a rename
    assert fl.rename_lines(fl.diff_u0(r, mb, 'm.py'), rn) == {1}
    assert fl.rename_lines(fl.diff_u0(r, mb, 'c.py'), rn) == {2}   # line 3 also changes + 1 -> + 2
    assert fl.rename_lines(fl.diff_u0(r, mb, 'c.py'), {}) == set()
    (tmp_path / 'm.py').write_text('def run_shell(cmd, log=None):\n    return cmd + 1\n\n\ndef keep(a):\n    return a\n', encoding='utf-8')
    assert fl.diff_renames(r, mb, ['m.py']) == {}   # same signature, new body: new logic under a new name, no rename
    # a by-name lookup made a direct call: same target (verb_name or name), the rest equal
    lk = "@@ -1,3 +1,4 @@\n-    x = fn('a.b:Get-KitPauseFlags')(1)\n-    y = fn(f'{m}:Close-KitStalePauses')()\n-    z = fn('a.b:Get-KitPauseFlags')(2)\n" \
         "+    from a import b as sr\n+    x = sr.pause_flags(1)\n+    y = sr.close_stale_pauses()\n+    z = sr.other_flags(2)\n"
    assert fl.rename_lines(lk, {}) == {2, 3}   # the import line and a different target (other_flags) are not renames
    assert fl.ps_snake('Get-KitPauseFlags') == 'get_pause_flags'


def test_gap_skips_docstring_and_comment_lines(kitbag):
    """kitbag_tests doc_lines / doc_skip: docstring/comment edits are no code lines; deleted/commented-out code and multi-line strings stay code."""
    kt = kitbag.plugin('tests')
    doc_lines, doc_skip = kt.doc_lines, kt.doc_skip
    src = '"""Mod.\nSections: L4 a"""\nimport os\n# ---- a\ndef f(x):\n    """Why,\n    two lines."""\n    return x  # tail\ndef g(): """same line"""; return 1\n'
    assert doc_lines(src) == {1, 2, 4, 6, 7, 10}   # 9: code before the docstring; 10: the trailing empty line
    assert doc_lines('def (') == set()
    # multi-line string '#' / blank lines stay code; UTF-8 col offsets on docstring line
    s3 = 'def f():\n    "hé"  # \u2014\n    x = """\n# in string\n\n"""\n    return x\n'
    assert doc_lines(s3) == {2, 8}   # 4, 5: inside the multi-line string, so not skipped; 8: trailing empty line
    # deleting code anchored on blank line or turning code into comment is NOT skipped; deleting a docstring IS skipped
    old = 'def f(x):\n    y = 1\n\n    if x: return 0\n    return y\n'
    new_del = 'def f(x):\n    y = 1\n\n    return y\n'
    assert doc_skip(new_del, old, '@@ -4 +3,0 @@\n-    if x: return 0\n') == set()
    new_cmt = 'def f(x):\n    y = 1\n\n    # if x: return 0\n    return y\n'
    assert doc_skip(new_cmt, old, '@@ -4 +4 @@\n-    if x: return 0\n+    # if x: return 0\n') == set()
    assert doc_skip('def f():\n    return 1\n', 'def f():\n    """Old."""\n    return 1\n', '@@ -2 +1,0 @@\n-    """Old."""\n') == {1}


def test_gap_counts_a_function_moved_unchanged_as_covered(monkeypatch, tmp_path, kitbag):
    """kitbag_tests moved_unit: a def moved unchanged into a part file is covered by its old path's map entry; a changed body is not."""
    kt = kitbag.plugin('tests')
    old = 'import os\ndef f(x):\n    return x + 1\n'
    monkeypatch.setattr(kitbag.plugin('flow'), 'git', lambda kit, *a: (0, old) if a[-1] == 'mb:a.py' else (1, ''))
    m = {'by': {'a.py#f': [0], 'a.py#g': [1]}}
    assert kt.def_source('class K:\n    def f(self):\n        return 2\n', 'K.f') == 'def f(self):\n    return 2'
    assert kt.moved_unit('k', 'mb', m, 'a_part.py', 'f', '# part\ndef f(x):\n    return x + 1\n') == 'a.py#f'
    assert kt.moved_unit('k', 'mb', m, 'a_part.py', 'f', 'def f(x):\n    return x + 2\n') == ''
    (tmp_path / 'a.py').write_text(old, encoding='utf-8')   # still defined in a.py: a copy, not a move
    assert kt.moved_unit(str(tmp_path), 'mb', m, 'a_part.py', 'f', old) == ''
    monkeypatch.setattr(kitbag.plugin('flow'), 'renamed_from', lambda *a: '')   # moved_as_is: no map entry, the same body at mb in a changed file
    assert kt.moved_as_is('k', 'mb', ['a.py', 'b.py'], 'b.py', 'f', '# b\ndef f(x):\n    return x + 1\n', {})
    assert not kt.moved_as_is('k', 'mb', ['a.py', 'b.py'], 'b.py', 'f', 'def f(x):\n    return x + 2\n', {})
    assert not kt.moved_as_is('k', 'mb', ['b.py'], 'b.py', 'f', old, {})   # a.py not in the diff
    assert not kt.moved_as_is(str(tmp_path), 'mb', ['a.py', 'b.py'], 'b.py', 'f', old, {})   # still defined in a.py: a copy


def test_gap_counts_a_function_a_tested_verb_runs_as_named(kitbag):
    """kitbag_tests verb_runs: a verb a test runs in a subprocess reaches fn through calls / impl, or a function naming fn as a value."""
    kt = kitbag.plugin('tests')
    nodes = [['x.py check', 'cmd', 0, 1, 0, '', 0], ['check()', 'fn', 0, 1, 0, '', 6], ['r_title()', 'fn', 0, 8, 0, '', 9], ['targets()', 'fn', 0, 11, 0, '', 12],
             ['r_body()', 'fn', 0, 14, 0, '', 15], ['idle()', 'fn', 0, 18, 0, '', 19], ['gone()', 'fn', 0, 21, 0, '', 22]]
    data = {'nodes': nodes, '_inn': {1: {0}, 2: {1}}}
    src = ('def check(c):\n    out = timed(targets, c)\n    for r in RULES:\n        r(c)\n    return out\n\n\ndef r_title(c):\n    return []\n\ndef targets(c):\n'
           '    return []\n\ndef r_body(c):\n    return []\nRULES = [r_body]\n\ndef idle(c):\n    return c  # gone is not used here\n\ndef gone(c):\n    return []\n')
    run = {'a': "sh('x.py check --json')"}
    assert kt.verb_runs(data, 0, 'r_title', src, run)   # calls upstream: check <- x.py check
    assert kt.verb_runs(data, 0, 'targets', src, run)   # no call edge: check names it as a value
    assert kt.verb_runs(data, 0, 'r_body', src, run)   # a module-level RULES = [fn]: check reads RULES
    assert not kt.verb_runs(data, 0, 'gone', src, run)   # a comment naming it is no reference
    assert not kt.verb_runs(data, 0, 'targets', src, {'a': "sh('x.py other')"})
