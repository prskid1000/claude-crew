"""kitbag_tests.py lint checks: TEST-REAL (a spawning test carries @pytest.mark.real) and NAME-TESTPREFIX (kitlib/tests mirrors kitlib,
tests named test_<unit>_<behaviour>, no test_* helper, no stale EXTENDED area).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-tests. Exit codes: pytest's (0 pass, 1 a test failed)."""
from helpers import kit_import_path

kit_import_path('bossy')
import kitbag_tests as t  # noqa: E402


def test_lint_test_real_flags_unmarked_spawning_tests():
    """TEST-REAL (owner 2026-12-04): run / cli / git_kit / mysqld args or an entry() call without @pytest.mark.real; pytestmark covers a module."""
    src = ('import pytest\ndef test_a(run):\n    pass\n@pytest.mark.real\ndef test_b(cli):\n    pass\ndef test_c(x):\n    entry(x)\n'
           'def test_d(kit_env, fake_exe):\n    pass\ndef test_e(git_kit, mysqld):\n    pass\n')
    assert t.unmarked_real_tests(src) == {'test_a': 2, 'test_c': 7, 'test_e': 11}
    assert t.unmarked_real_tests('import pytest\npytestmark = [pytest.mark.real]\n' + src) == {} and t.unmarked_real_tests('def (') == {}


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
