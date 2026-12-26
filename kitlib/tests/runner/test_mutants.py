"""kit_tests.py --mutants (mutants.py): a mutant is judged by its covering tests, changed in memory only, and its run writes nothing in the kit.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area mutants. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, sys
from pathlib import Path

import pytest

from helpers import write_tree


def test_mutants_are_judged_by_their_covering_tests_through_the_runner(tmp_path, monkeypatch, kitbag):
    import types
    import kit_tests, mutants
    from _kit import proc
    write_tree(tmp_path, {'kitlib/a.py': 'def f():\n    return 1\n\n\ndef g():\n    return 2\n',
                          'kitlib/tests/core/test_a.py': 'def test_f(): pass\n\n\ndef test_new(): pass\n', 'kitlib/tests/core/test_b.py': 'def test_b(): pass\n'})
    T = 'kitlib/tests/core/test_a.py::'
    cov = {'names': {'0': 'test_f[x]', '1': 'test_b'}, 'area': {'0': 'a', '1': 'b'}, 'by': {'kitlib/a.py#f': ['0'], 'kitlib/a.py#g': ['1']}}
    monkeypatch.setattr(kit_tests, 'KIT', str(tmp_path))
    monkeypatch.setattr(kit_tests, 'area_files', lambda: {'a': ['kitlib/tests/core/test_a.py'], 'b': ['kitlib/tests/core/test_b.py']})
    monkeypatch.setattr(kit_tests, 'work_tree', lambda: (trees.pop() if trees else 't', True))
    monkeypatch.setattr(kit_tests, 'run_temp', lambda: str(tmp_path / 'rt'))
    monkeypatch.setattr(kit_tests, 'Slots', lambda *a, **k: types.SimpleNamespace(take=lambda *a: None, release=lambda: None, dirs=['s']))
    monkeypatch.setattr(kitbag, 'plugin', lambda n: types.SimpleNamespace(load_map=lambda *a: cov))
    monkeypatch.setitem(sys.modules, 'kitbag', kitbag)
    monkeypatch.setenv('KIT_TESTS_WORKERS', '2')
    changed, trees = [], []
    live, status = str(tmp_path / 'live'), [0, ' M x.py\0']   # another checkout of the kit, its git status
    write_tree(tmp_path, {'live/x.py': 'changed before the run'})
    monkeypatch.setattr(proc, 'git', lambda kit, *a: types.SimpleNamespace(code=status[0], out=status[1] if {'-z', '-uall'} <= {*a} else ''))
    monkeypatch.setattr(proc, 'git_lines', lambda kit, *a: changed if a[0] == 'diff' else ['worktree /other/tree', 'HEAD 1', f'worktree {live}'])
    ran, broken, limits = [], [], []
    left = tmp_path / 'kit-tests-rt-x'   # conftest's folder of a pytest killed at the limit

    def pytest_run(args, out, env, **kw):
        m = json.loads(env.get(mutants.ENV, '{}'))
        name = m.get('name', '')
        assert '/other/tree' in m['roots']
        limits.append((name, kw['limit']))
        ran.append((name, [a.replace('\\', '/').split(tmp_path.name + '/')[-1] for a in args if '::' in a]))
        os.makedirs(tmp_path / 'rt', exist_ok=True)
        if name not in ('', 'child'):
            Path(m['mark']).write_text('core/test_a.py::test_new (call)\t\n', encoding='utf-8')
        if 'live' in broken:   # a child process or another session, nobody knows
            Path(live, 'x.py').write_text(name or 'check', encoding='utf-8')
        if 'new' in broken:   # clean before the run
            status[1] = '?? y.py\0'
        if 'commit' in broken:   # dirty before the run
            status[1] = ''
        for phase in {'(setup)', '(call)', '(teardown)'} & {*broken}:   # of a test before the killer
            Path(m['mark'] + '-wrote').write_text(f'core/test_b.py::test_b {phase}\t/kit/a\n', encoding='utf-8')
        if 'guard' in broken:   # without a mutant too: that excuses no kill
            Path(m['mark'] + '-wrote').write_text('core/test_a.py::test_f[x] (call)\t/kit/a\n', encoding='utf-8')
        if name in ('loops', 'exits') or (not name and 'slow' in broken):
            left.mkdir(exist_ok=True)
            Path(m['mark'] + '-runtime').write_text(str(left), encoding='utf-8')
            if name != 'exits':
                raise TimeoutError
        said = {'exits': (3, '..'), 'dead': (1, f'ERROR 123  printed by the test\n=== short test summary info ===\nFAILED {T.replace("/", os.sep)}test_f[a\\b - c] - assert\n1 failed'), 'none': (5, '1 deselected in 0.1s')}.get(name)
        rc, text = said or ((1, f'ERROR 123  printed by the test\n=== short test summary info ===\nFAILED {T}test_f - assert') if not name and 'red' in broken else (0, '1 passed in 1s'))
        return types.SimpleNamespace(returncode=rc, stdout=text, stderr='')
    monkeypatch.setattr(kit_tests, 'run_pytest', pytest_run)
    spec, said = tmp_path / 's.json', []
    row = lambda name, old='return 1', new='return 3': {'name': name, 'file': 'kitlib/a.py', 'old': old, 'new': new}  # noqa: E731
    go = lambda rows, areas=(): (said.clear(), spec.write_text(json.dumps(rows), encoding='utf-8'), mutants.run(str(spec), said.append, areas=areas))[2]  # noqa: E731
    A, B = [T + 'test_f', T + 'test_new'], ['kitlib/tests/core/test_b.py::test_b', T + 'test_new']   # test_new: newer than the map
    assert go([row('dead'), row('alive', 'return 2'), row('child'), row('none')]) == 1
    assert ran == [('dead', A), ('alive', B), ('child', A), ('none', A), ('', [T + 'test_f'])]   # the check without a mutant: all cases of the killer
    assert [x.split(' (no')[0] for x in said] == [f'dead: KILLED by {T}test_f[a\\b', f'alive: SURVIVED 1 passed in 1s; 1 covering test(s) did not run it here (in a child, slow or skipped): {B[0]}',
                                                  'child: NOT REACHED', 'none: pytest exit 5: 1 deselected in 0.1s', '1 of 4 killed']
    assert not (tmp_path / 'rt').exists()
    assert go([row('dead')]) == 0
    assert go([row('loops')]) == 0 and 's limit' in said[0] and ran[-1] == ('', A)   # no test named: all must pass without it
    assert go([row('loops'), row('dead')]) == 0 and limits[-2:] == [('', 2 * mutants.LIMIT), ('', mutants.LIMIT)]   # a time limit's own check: no longer than the mutant had
    assert not left.exists()
    assert go([row('exits')]) == 0 and 'exit 3' in said[0] and not left.exists() and ran[-1] == ('', A)
    trees[:] = ['moved', 't']
    assert go([row('dead')]) == 1 and any('TREE-MOVED' in x for x in said)
    broken.append('guard')   # the write guard failed the killer, no test noticed
    assert go([row('dead')]) == 1 and 'NOT PROVEN' in said[0] and '/kit/a' in said[0]
    broken[:] = []
    assert go([row('dead')]) == 0 and not any('note:' in x for x in said)   # dirty before, untouched during the run
    broken[:] = ['live']
    assert go([row('dead')]) == 0 and any(x.startswith('mutants: note: 1 file(s) changed') and 'another session' in x and x.endswith(': x.py') for x in said)
    broken[:] = ['commit']
    assert go([row('dead')]) == 0 and any(x.startswith('mutants: note: 1 file(s) changed or were committed') and x.endswith(': x.py') for x in said)
    status[1], broken[:] = '', ['new']
    assert go([row('dead')]) == 0 and any(x.startswith('mutants: note: 1 file(s) changed') and x.endswith(': y.py') for x in said)
    for phase in ('(setup)', '(teardown)'):   # maybe a shared fixture's: it can fail the killer
        broken[:] = [phase]
        assert go([row('dead')]) == 1 and 'NOT PROVEN' in said[0] and "or in a test's setup or teardown before it" in said[0], phase
    broken[:] = ['(call)']
    assert go([row('dead')]) == 0 and 'KILLED' in said[0]
    status[:] = [128, '']
    assert go([row('dead')]) == 0 and any('not compared' in x for x in said)
    status[:] = [0, '']
    broken[:] = ['red']
    assert go([row('dead')]) == go([row('loops')]) == 1 and 'fails without a mutant too' in said[-1]   # a red test's kill proves nothing
    broken.append('slow')
    assert go([row('dead')]) == 1 and 'not confirmed' in said[-1]
    changed.append('kitlib/tests/core/test_b.py')   # changed by the branch, not in area a
    assert go([row('alive', 'return 2')], ['a']) == 1 and ran[-1] == ('alive', [T + 'test_new']) and said[0].endswith('; 1 test(s) or file(s) outside --area not run: b')
    n = len(ran)
    assert go([row('x', 'return')]) == 2 and '2 times' in said[0] and 'spec = [' in said[0]
    assert go([row('dead')], ['none']) == 2 and 'unknown area(s) none; known: a, b' in said[0]
    assert go([{k: v for k, v in row('x').items() if k != 'name'}]) == 2 and "KeyError: 'name'" in said[0]
    assert go([{**row('x'), 'file': 'kitlib/tests/core/test_a.py'}]) == 2 and 'never runs' in said[0]
    monkeypatch.setattr(kit_tests, 'refuse_wide', lambda *a: 'refused')
    assert go([row('dead')]) == 2 and len(ran) == n


def test_a_mutant_changes_the_module_in_memory_and_notes_who_ran_it(tmp_path, monkeypatch):
    import importlib
    from importlib.machinery import SourceFileLoader
    import mutants
    monkeypatch.setattr(SourceFileLoader, 'get_code', SourceFileLoader.get_code)
    monkeypatch.setenv('PYTEST_CURRENT_TEST', 'core/test_x.py::test_x (call)')
    monkeypatch.syspath_prepend(str(tmp_path))
    text = 'X = 1\n\n\ndef f():\n    """doc"""\n    return 1\n'
    f = tmp_path / 'mutant_probe_mod.py'
    f.write_text(text, encoding='utf-8')

    def load(old, new, around, line):
        sys.modules.pop('mutant_probe_mod', None)
        mark = tmp_path / f'hits-{line}'
        mutants.mutate({'path': str(f), 'old': old, 'new': new, 'around': [around], 'line': line, 'mark': str(mark)})
        return importlib.import_module('mutant_probe_mod'), mark
    whole = SourceFileLoader.get_code
    mod, mark = load('return 1', 'return 2', 'f', 4)
    assert not mark.exists()   # imported only: a child may be the one that runs f
    assert (mod.f(), mod.f(), mod.f.__doc__) == (2, 2, 'doc') and mark.read_text(encoding='utf-8') == 'core/test_x.py::test_x (call)\t\n'
    monkeypatch.setattr(SourceFileLoader, 'get_code', whole)
    mod, mark = load('X = 1', 'X = 2', '(main)', 0)
    assert mod.X == 2 and mark.exists() and f.read_text(encoding='utf-8') == text
    sys.modules.pop('mutant_probe_mod')


def test_a_mutants_run_writes_nothing_in_the_kit(tmp_path, monkeypatch):
    import mutants
    hooks, kit = [], str(tmp_path / 'kit')
    monkeypatch.setattr(sys, 'addaudithook', hooks.append)   # a real one stays for the whole process
    mutants.guard([kit], [kit + '/tmp'], str(tmp_path / 'hits'))
    r, w = os.O_RDONLY, os.O_WRONLY | os.O_CREAT
    for event, *args in (('open', kit + '/a', 'r', r), ('open', kit + '/tmp/a', 'w', w), ('open', kit + '-other', 'w', w), ('open', 3, 'w', w), ('os.remove', kit + '/tmp/a', -1),
                         ('_winapi.CopyFile2', kit + '/a', kit + '/tmp/a', 0)):
        hooks[0](event, args)
    for event, *args in (('open', kit + '/a', 'w', w), ('open', kit + '/tmp/../a', None, w), ('os.remove', kit + '/a', -1), ('os.rename', kit + '/tmp/a', kit + '/a', -1, -1), ('os.mkdir', kit + '/d', 511, -1),
                         ('_winapi.CopyFile2', kit + '/tmp/a', kit + '/a', 0)):
        with pytest.raises(PermissionError, match='may not write'):
            hooks[0](event, args)
    assert (tmp_path / 'hits-wrote').exists()   # run() then says NOT PROVEN, never KILLED
