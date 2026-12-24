"""the fix loop of the kit tests (fixloop.py): kit_tests.py --test / --failed run only the named or the still red tests and record no area.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area fixloop. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os

from helpers import write_tree


def test_the_fix_loop_runs_only_the_named_or_red_tests_and_records_no_area(tmp_path, monkeypatch):
    import types
    import fixloop, kit_tests
    A, B = 'kitlib/tests/core/test_a.py', 'kitlib/tests/core/test_b.py'
    write_tree(tmp_path, {A: 'def test_f(): pass\n\n\ndef test_same(): pass\n', B: 'def test_same(): pass\n'})
    have, log, trees, ran = {'a': [A], 'b': [B]}, str(tmp_path / 'x-kit-tests-last.txt'), [], []
    red = lambda: fixloop.read_red(log)  # noqa: E731

    def no_record(*a, **k):
        raise AssertionError('a fix loop records nothing')
    for name, fake in {'KIT': str(tmp_path), 'area_files': lambda: have, 'last_log': lambda *a: log, 'work_tree': lambda: (trees.pop() if trees else 't', False), 'run_temp': lambda: str(tmp_path / 'rt'),
                       'Slots': lambda *a, **k: types.SimpleNamespace(take=lambda *a: None, release=lambda: None, dirs=['s']), 'write_receipt': no_record, 'record_history': no_record, 'Saves': no_record}.items():
        monkeypatch.setattr(kit_tests, name, fake)

    def pytest_run(args, out, **kw):
        ran.append([a.replace('\\', '/').split(tmp_path.name + '/')[-1] for a in args if 'test_' in a and '.py' in a])
        tags = {'F': '<failure>why</failure>', 'S': '<skipped message="m"/>', 'P': ''}
        rows = ''.join(f'<testcase classname="kitlib.tests.core.test_{m}" name="{n}" time="1">{tags[r]}</testcase>' for m, n, r in cases)
        write_tree(tmp_path, {'rt/junit.xml': f'<testsuite>{rows}</testsuite>'})
        return types.SimpleNamespace(returncode=int(any(r == 'F' for *_, r in cases)) if cases else 5, stdout='', stderr='')
    monkeypatch.setattr(kit_tests, 'run_pytest', pytest_run)
    monkeypatch.setenv('KIT_TESTS_WORKERS', '3')
    for argv, moved, cases, code, ids, left, text in (
            (['--failed'], 0, [], 2, None, [], 'no red test noted'),
            (['--test', 'test_gone,test_f'], 0, [], 2, None, [], 'no test test_gone'),
            (['--test', 'test_f', '--area', 'a'], 0, [], 2, None, [], 'go alone'),
            (['--test', 'test_f[a,b],core/test_b.py::test_same'], 0, [('a', 'test_f[x]', 'F'), ('a', 'test_f[a,b]', 'P'), ('b', 'test_same', 'P')], 1, [A + '::test_f', B + '::test_same'], [A + '::test_f'], '1 failed'),
            (['--test', 'test_same'], 0, [('a', 'test_same', 'F'), ('b', 'test_same', 'P')], 1, [A + '::test_same', B + '::test_same'], [A + '::test_f', A + '::test_same'], '1 failed'),
            (['--failed'], 0, [('a', 'test_f', 'P'), ('a', 'test_same', 'S')], 1, [A + '::test_f', A + '::test_same'], [A + '::test_same'], 'did not run'),   # a skip is no pass
            (['--failed'], 0, [], 1, [A + '::test_same'], [A + '::test_same'], 'did not run'),
            (['--failed'], 1, [('a', 'test_same', 'F')], 5, [A + '::test_same'], [A + '::test_same'], 'TREE-MOVED'),
            (['--failed'], 0, [('a', 'test_same', 'P')], 0, [A + '::test_same'], [], 'final committed sha: python -X utf8'),
            (['--test', 'test_b.py'], 0, [('b', 'test_same', 'P')], 0, [B], [], 'no area counts as green')):
        said, n = [], len(ran)
        trees[:] = ['moved', 't'] if moved else []
        assert kit_tests.run(argv, out=said.append) == code and text in '\n'.join(said) and red() == left, (argv, said, red())
        assert ran[n:] == ([ids] if ids else []) and os.environ['KIT_TESTS_WORKERS'] == '3', (argv, ran[n:])
    fixloop.note(log, 'no.xml', have, ['b'])   # an area without a result: its file; loadable again, its tests speak
    assert red() == [B]
    cases = [('b', 'test_same', 'P')]
    assert kit_tests.run(['--failed'], out=said.append) == 0 and red() == []
