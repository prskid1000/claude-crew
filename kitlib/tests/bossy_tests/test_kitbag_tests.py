"""kitbag_tests.py: the history's stability judge, rotation and stable tier; lint checks TEST-REAL (a spawning test carries
@pytest.mark.real), NAME-TESTPREFIX (kitlib/tests mirrors kitlib, tests named test_<unit>_<behaviour>, no test_* helper, no stale
EXTENDED area), TEST-BUGNAME (no test named for one bug).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-tests. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import importlib
import json

from helpers import kit_import_path

kit_import_path('bossy')
import kitbag_tests as t  # noqa: E402

NOW = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
ago = lambda d: NOW - datetime.timedelta(days=d)


def test_history_judge_and_stem_classify_runs():
    w = {'runs': 3, 'days': 2}
    assert t.judge([], w, NOW) == ('young', [])
    assert t.judge([(ago(1), 'a', True), (ago(0.5), 'a', False), (ago(0), 'b', True)], w, NOW)[0] == 'flaky'
    assert t.judge([(ago(3), 'a', True), (ago(2), 'b', True), (ago(0), 'c', False)], w, NOW)[0] == 'failing'
    assert t.judge([(ago(3), 'a', False), (ago(2), 'b', True), (ago(0), 'c', True)], w, NOW)[0] == 'active'
    assert t.judge([(ago(1), 'a', True), (ago(0), 'b', True)], w, NOW)[0] == 'young'
    assert t.judge([(ago(1), 'a', True), (ago(0.5), 'b', True), (ago(0), 'c', True)], w, NOW)[0] == 'young'   # under stableDays of history
    state, win = t.judge([(ago(9), 'a', False), (ago(3), 'b', True), (ago(2), 'c', True), (ago(0), 'd', True)], w, NOW)
    assert state == 'stable' and len(win) == 3   # the old failure left the window
    assert t.stem('Expect x (3 of 4)') == 'Expect x' and t.stem('Expect x (cut at 200') == 'Expect x' and t.stem('(only)') == '(only)'
    assert t.check_id('a', 'Expect X (1)') == t.check_id('a', 'expect  x (2)')


def test_history_rotate_ages_rows_and_carries_names(tmp_path):
    p = tmp_path / 'history.jsonl'
    w = {'daysCeil': 10, 'runsCeil': 1}
    rows = [{'at': ago(30).isoformat(), 'a': 'x', 'c': 'id1:5', 'n': {'id1': 'one'}}, {'at': ago(20).isoformat(), 'a': 'y', 'c': 'id2:4'},
            {'at': ago(0).isoformat(), 'a': 'x', 'c': 'id1:3'}]
    keep = t.rotate(str(p), rows, w, NOW)
    assert keep == [{'at': ago(20).isoformat(), 'a': 'y'}, {'at': ago(0).isoformat(), 'a': 'x', 'c': 'id1:3', 'n': {'id1': 'one'}}]
    assert [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] == keep and not list(tmp_path.glob('*.tmp'))
    assert t.rotate(str(p), keep, w, NOW) is keep   # nothing aged out: no rewrite


def test_history_stats_tiers_stable_areas_only(tmp_path, monkeypatch):
    """The tier: stable, names a code file, not kept (a guard test); a flaky area stays out."""
    kb = importlib.import_module('kitbag')
    tp = kb.plugin('tests')
    (tmp_path / 'kitlib' / 'tests' / 'a_tests').mkdir(parents=True)
    for name, body in (('foo', 'def test_foo_runs():\n    """foo.py"""\n'), ('bar', 'def test_bar_guard():\n    """foo.py"""\n'),
                       ('baz', 'def test_baz_runs():\n    """foo.py"""\n')):
        (tmp_path / 'kitlib' / 'tests' / 'a_tests' / f'test_{name}.py').write_text(body, encoding='utf-8')
    monkeypatch.setattr(tp, 'kit_files', lambda kit: ['kitlib/foo.py'])
    monkeypatch.setattr(tp, 'main_clone', lambda kit: str(tmp_path))
    monkeypatch.setattr(tp, 'policy', lambda *a, **k: {'on': False})   # its config read spawns git
    w = tp.window()
    n, span = w['runs'] + 1, w['days'] + 1
    rows = [{'at': ago(span * (n - i) / n).isoformat(), 'tr': f't{i}', 'a': a, 's': 1} for i in range(n) for a in ('foo', 'bar', 'baz')]
    rows += [{'at': ago(0.1).isoformat(), 'tr': f't{n - 1}', 'a': 'baz', 'x': 1}]
    s = tp.stats(str(tmp_path), rows, NOW)
    assert s['tier'] == ['foo'] and s['kept'] == {'bar': 'holds a guard test'} and [f['area'] for f in s['fix']] == ['baz']


def test_lint_test_real_flags_unmarked_spawning_tests():
    """TEST-REAL (owner 2026-12-04): run / cli / git_kit / mysqld args or an entry() call without @pytest.mark.real; pytestmark covers a module."""
    src = ('import pytest\ndef test_a(run):\n    pass\n@pytest.mark.real\ndef test_b(cli):\n    pass\ndef test_c(x):\n    entry(x)\n'
           'def test_d(kit_env, fake_exe):\n    pass\ndef test_e(git_kit, mysqld):\n    pass\n')
    assert t.unmarked_real_tests(src) == {'test_a': 2, 'test_c': 7, 'test_e': 11}
    assert t.unmarked_real_tests('import pytest\npytestmark = [pytest.mark.real]\n' + src) == {} and t.unmarked_real_tests('def (') == {}
    more = ('async def test_f(run):\n    pass\nclass TestG:\n    def test_h(self, cli):\n        pass\n@pytest.mark.real\nclass TestI:\n'
            '    def test_j(self, cli):\n        pass\n')
    assert t.unmarked_real_tests(more) == {'test_f': 1, 'test_h': 4}
    # wide (warn_hook until KA8-60): kit copies, subprocess / proc.git, one fixture or helper level, conftest names
    wide = ('@pytest.fixture\ndef waiver(cli):\n    pass\ndef test_k(waiver):\n    pass\ndef test_l(kit):\n    pass\n'
            'def test_m():\n    subprocess.run(["git"])\ndef test_n():\n    proc.git(".", "status")\ndef test_o():\n    slot_git(1)\n'
            'def test_p(kit_env):\n    pass\ndef test_q(git_tree):\n    pass\ndef test_r():\n    def run(x):\n        return x\n    run(1)\n'
            'from helpers import slot_git\n')
    assert t.unmarked_real_tests(wide) == {}
    assert t.unmarked_real_tests(wide, True, {'git_tree'}, {'slot_git', 'run'}) == {
        'test_k': 4, 'test_l': 6, 'test_m': 8, 'test_n': 10, 'test_o': 12, 'test_q': 16}   # test_r's run is its own fake


def test_lint_test_bugname_flags_tests_named_or_described_for_one_bug():
    """TEST-BUGNAME: a regression / issue / id / date name, or a docstring led by an incident date or run id; a feature
    word (fix round, bug report) or an 'owner <date>' spec citation passes."""
    src = ('def test_regression_lane():\n    pass\ndef test_issue_412_seed():\n    pass\ndef test_fix_round_keeps_verdict():\n    pass\n'
           'def test_bug_report_marks_frame():\n    pass\ndef test_a_b():\n    """2026-12-08: x printed y."""\n'
           'def test_c_d():\n    """faults 2026-12-08: KeyError."""\ndef test_e_f():\n    """kitty-fix-15: refused."""\n'
           'def test_g_h():\n    """owner 2026-12-04: logic tests fake."""\ndef test_http_404_maps_to_none():\n    pass\n'
           'def test_tracker_issue_create():\n    pass\ndef test_i_j():\n    """utf-8: decoded."""\ndef test_k_l():\n    """S-1: rule."""\n'
           'def test_m_n():\n    """Regression: x."""\ndef test_cap_2048_rows():\n    pass\ndef test_seed_2026_12_08():\n    pass\n')
    assert t.bug_named_tests(src) == {'test_regression_lane': 1, 'test_issue_412_seed': 3, 'test_a_b': 9, 'test_c_d': 11, 'test_e_f': 13,
                                      'test_m_n': 25, 'test_seed_2026_12_08': 29}
    assert t.bug_named_tests('def (') == {}


def test_lint_name_testprefix_flags_layout_names_and_stale_areas():
    code = ['kitlib/_kit/host.py', 'kitlib/_kit/os_.py', 'kitlib/bossy/lib/board.py', 'kitlib/tests/mysqld.py']
    tests = {'kitlib/tests/core/test_host_generic.py': 'def test_mr_list_pages():\n    pass\ndef test_caps():\n    pass\n',
             'kitlib/tests/core/test_os_timer.py': '', 'kitlib/tests/test_loose.py': '',
             'kitlib/tests/bossy_tests/test_board.py': '', 'kitlib/tests/runner/test_mysqld.py': '', 'kitlib/tests/compare/test_compare.py': '',
             'kitlib/tests/bossy_tests/test_usage.py': '', 'kitlib/tests/refs/test_board.py': '',
             'kitlib/tests/helpers.py': 'def test_bound():\n    pass\n'}
    got = t.prefix_problems(code + list(tests), tests, "EXTENDED = ('host-generic', 'gone')\n")
    assert {(c, w.split(':')[0] if w.count(':') == 1 else w) for c, w, _ in got} == {
        ('NAME-TESTPREFIX', 'kitlib/tests/core/test_host_generic.py'), ('NAME-TESTPREFIX', 'kitlib/tests/bossy_tests/test_usage.py'),
        ('NAME-TESTPREFIX', 'kitlib/tests/refs/test_board.py'), ('NAME-TESTPREFIX', 'kitlib/tests/helpers.py'),
        ('NAME-TESTPREFIX', 'kitlib/tests/kit_tests.py'), ('NAME-TESTPREFIX', 'kitlib/tests/test_loose.py')}
    assert [w for _, w, _ in got if w.endswith(':3')] == ['kitlib/tests/core/test_host_generic.py:3']
