"""the fix loop of the kit tests (fixloop.py): kit_tests.py --test / --failed run only the named or the still red tests and record no area.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area fixloop. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os

from helpers import write_tree


def test_the_fix_loop_runs_only_the_named_or_red_tests_and_records_no_area(tmp_path, monkeypatch):
    import types
    import fixloop, kit_tests
    A, B = 'kitlib/tests/core/test_a.py', 'kitlib/tests/core/test_b.py'
    write_tree(tmp_path, {A: 'def test_f(): pass\n\n\ndef test_same(): pass\n', B: 'def test_same(): pass\n'})
    have, log, trees, ran, shell = {'a': [A], 'b': [B]}, str(tmp_path / 'x-kit-tests-last.txt'), [], [], []
    red = lambda: fixloop.read_red(log)  # noqa: E731

    def no_record(*a, **k):
        raise AssertionError('a fix loop records nothing')
    real_overrides, branch = kit_tests.param_overrides, ['kit/x']   # not the branch this test itself runs on: the train and an idle run take KIT_PARAM_* off
    for k in (*real_overrides(), 'KIT_TESTS_WIDE'):
        monkeypatch.delenv(k, raising=False)
    for name, fake in {'KIT': str(tmp_path), 'head_line': lambda *a: (branch[0], 's'), 'param_overrides': list, 'area_files': lambda: have, 'last_log': lambda *a: log, 'work_tree': lambda: (trees.pop() if trees else 't', False), 'run_temp': lambda: str(tmp_path / 'rt'),
                       'Slots': lambda *a, **k: types.SimpleNamespace(take=lambda *a: None, release=lambda: None, dirs=['s']), 'write_receipt': no_record, 'record_history': no_record, 'Saves': no_record}.items():
        monkeypatch.setattr(kit_tests, name, fake)

    def pytest_run(args, out, **kw):
        shell.append(os.environ.get('KIT_PARAM_X'))
        ran.append([a.replace('\\', '/').split(tmp_path.name + '/')[-1] for a in args if 'test_' in a and '.py' in a])
        tags = {'F': '<failure>why</failure>', 'S': '<skipped message="m"/>', 'N': '<skipped message="never here: no cv2"/>', 'O': '<skipped message="not reachable now: github"/>', 'P': ''}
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
    C, gone = 'kitlib/tests/core/test_c.py', 'kitlib/tests/core/test_gone.py::t'
    have['c'] = [C]
    write_tree(tmp_path, {C: 'import pytest\n\n\n@pytest.mark.slow\ndef test_slow(): pass\n\n\ndef test_q(): pass\n'})
    ok_a, ok_b, ok_c = [('a', 'test_f', 'P'), ('a', 'test_same', 'P')], [('b', 'test_same', 'P')], [('c', 'test_q', 'P')]
    monkeypatch.setenv('KIT_TESTS_SLOW', '')   # --slow sets it
    for argv, before, moved, param, cases, code, ids, left, text in (
            (['--test', 'core/test_b.py::test_same'], [B], 0, 0, ok_b, 0, [B + '::test_same'], [B], ''),   # B did not load: one test is not the file
            (['--failed'], [B], 1, 0, ok_b, 5, [B], [B], 'TREE-MOVED'),   # a run that proves nothing clears nothing
            (['--failed'], [B], 0, 1, ok_b, 0, [B], [B], 'KIT_PARAM_X'),
            (['--failed'], [B], 0, 0, ok_b, 0, [B], [], ''),   # it loads again: its tests speak
            (['--test', 'test_c.py'], [], 0, 0, ok_c, 1, [C], [], f'--slow): {C}::test_slow'),   # left out: named
            (['--failed'], [A + '::test_old'], 0, 0, ok_a, 0, [A], [], 'test_old'),   # renamed: its whole file
            (['--failed'], [C + '::test_old'], 0, 0, ok_c, 1, [C], [C + '::test_old'], C + '::test_slow'),
            (['--failed', '--slow'], [C + '::test_old'], 0, 0, [*ok_c, ('c', 'test_slow', 'P')], 0, [C], [], ''),
            (['--failed'], [C], 0, 0, ok_c, 1, [C], [C], C + '::test_slow'),   # C did not load: its slow test is still unknown
            (['--failed'], [A + '::test_old'], 0, 0, [('a', 'test_f', 'P'), ('a', 'test_same', 'S')], 1, [A], [A + '::test_old', A + '::test_same'], 'did not run'),   # its new name may be the skipped one
            (['--failed'], [A + '::test_f'], 0, 0, [('a', 'test_f', 'N')], 1, [A + '::test_f'], [], 'did not run'),   # this machine never runs it: off the list, no pass
            (['--failed'], [A + '::test_f'], 0, 0, [('a', 'test_f', 'O')], 1, [A + '::test_f'], [A + '::test_f'], 'did not run'),   # its service gave no answer: still red
            (['--test', 'test_a.py'], [], 0, 0, [('a', 'test_f', 'O'), ('a', 'test_same', 'P')], 1, [A], [], 'did not run'),   # ... and never red because of it
            (['--failed'], [gone], 0, 0, [], 2, None, [], gone),   # its file is gone too: said once
            (['--failed'], [gone, B], 0, 0, ok_b, 1, [B], [], gone)):
        said, n = [], len(ran)
        trees[:] = ['moved', 't'] if moved else []
        write_tree(tmp_path, {'x-kit-tests-red.json': json.dumps(before)})
        monkeypatch.setattr(kit_tests, 'param_overrides', lambda param=param: ['KIT_PARAM_X'] * param)
        assert kit_tests.run(argv, out=said.append) == code and text in '\n'.join(said) and red() == left, (argv, before, said, red())
        assert ran[n:] == ([ids] if ids else []), (argv, before, ran[n:])
    monkeypatch.setattr(kit_tests, 'param_overrides', real_overrides)
    monkeypatch.setenv('KIT_PARAM_X', '1')
    cases, branch[0] = ok_b, 'kit/train'
    write_tree(tmp_path, {'x-kit-tests-red.json': json.dumps([B])})
    assert kit_tests.run(['--failed'], out=[].append) == 0 and red() == []   # the train tests the defaults
    assert shell[-1] is None and os.environ['KIT_PARAM_X'] == '1'   # off during the run, back after
    assert fixloop.ended([A], 3) == [] and fixloop.slow_tests('pytestmark = pytest.mark.slow\ndef test_x(): pass') == ['test_x']   # 3: pytest itself crashed
    assert fixloop.slow_tests('def (') == []  # a file that does not parse still gets its result noted
    write_tree(tmp_path, {'x-kit-tests-red.json': json.dumps([C]), 'j.xml': '<testsuite><testcase classname="core.test_c" name="test_q" time="1"/></testsuite>'})
    monkeypatch.setenv('KIT_TESTS_SLOW', '1')   # a shell's own: only --slow runs them
    for slow, left in ((False, [C]), (True, [])):   # an --area run's call: the slow test it left out is still unknown
        fixloop.note(log, str(tmp_path / 'j.xml'), have, done=[C], slow=slow)
        assert red() == left, slow
    from _kit import jsonio

    def refuse(*a, **k):
        raise PermissionError('held')
    monkeypatch.setattr(jsonio, 'write_atomic', refuse)
    fixloop.note(log, 'no.xml', have, ['b'], out=said.append)
    assert 'held' in said[-1]
