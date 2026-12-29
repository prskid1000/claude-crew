"""check: crafty.py check -Step test on folders, scripts, mixed lists and bare spec names (crafty check -Show). Usage: python -X utf8 kitlib/tests/kit_tests.py --area check. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from helpers import _py


# ---- python -Tests <folder>: its test_*.py scripts run directly, never `unittest <folder>` (0 tests, exit 5)
@pytest.fixture(scope='module')
def py_val(tmp_path_factory):
    d = tmp_path_factory.mktemp('pyval')
    (d / 'validation').mkdir()
    (d / 'requirements.txt').write_text('x==1\n')
    (d / 'validation' / 'test_alpha.py').write_text('print("ok")\n')
    (d / 'validation' / 'helper.py').write_text('print("ok")\n')
    (d / 'cases' / 'sub').mkdir(parents=True)
    (d / 'cases' / 'sub' / 'test_c.py').write_text('import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n')
    return str(d)


def _check_show(module_kit, d, tests):
    return _py(module_kit, 'kitlib/crafty/crafty.py', 'check', '-Dir', d, '-Step', 'test', '-Tests', tests, '-Show').out


@pytest.mark.real
def test_check_tests_mixed_list_and_bare_ng_specs(module_kit, py_val, tmp_path):
    out = _check_show(module_kit, py_val, 'validation/test_alpha.py,cases/sub/test_c.py')
    cmd = next(ln for ln in out.splitlines() if ln.startswith('test : '))
    first, _, rest = cmd.partition(' && ')
    assert 'test_alpha.py' in first and 'test_c.py' in rest and 'test_alpha.py' not in rest, out
    (tmp_path / '.claude-stack.json').write_text('{"stack": "angular", "commands": {"test": "ng test --include {tests}"}}')
    out = _check_show(module_kit, str(tmp_path), 'foo.component,src/a.spec.ts')
    assert '**/foo.component.spec.ts' in out and 'src/a.spec.ts' in out, out


@pytest.mark.real   # crafty.py check -Show end to end
def test_check_tests_folder_cases(module_kit, py_val):
    import re
    out = _check_show(module_kit, py_val, 'cases')
    assert re.search(r'test\s*:.*\bcases\b', out) and 'test_c.py' not in out, out
    names = [f'cases/sub/t_{n:03}_{"x" * 30}.py' for n in range(300)]
    out = _check_show(module_kit, py_val, ','.join(names))   # over cmd.exe's 8,191 chars: batched
    cmds = [ln[len('test : '):] for ln in out.splitlines() if ln.startswith('test : ')]
    assert len(cmds) == 3 and 'test batch 3/3' in out and max(map(len, cmds)) <= 7000, out[-800:]
    assert [w for c in cmds for w in c.split() if w.startswith('cases/')] == names


@pytest.mark.real
def test_check_tests_folder_scripts(module_kit, py_val):
    import re
    out = _check_show(module_kit, py_val, 'validation')
    assert re.search(r'test\s*:.*"validation/test_alpha\.py"', out) and not re.search(r'unittest|helper\.py', out), out
    out = _check_show(module_kit, f'{py_val}/validation', 'test_alpha.py')   # a -Tests path relative to a -Dir below the stack root
    assert re.search(r'test\s*:.*"validation/test_alpha\.py"', out), out
    out = _check_show(module_kit, f'{py_val}/cases', 'sub/test_c.py::T::test_a')   # a node id keeps its ::name after the rebase
    assert 'cases/sub/test_c.py::T::test_a' in out, out


def test_a_unittest_file_that_calls_pytests_main_is_no_script(tmp_path):
    from crafty.lib.check import script_test
    f = tmp_path / 'test_a.py'
    for head, call, script in (('import pytest', 'pytest.main()', False), ('import pytest as pt', 'pt.main()', False), ('from pytest import main', 'main()', False),
                               ('from pytest import fixture, main as run', 'run()', False), ('import sys, pytest as pt', 'pt.main()', False), ('from pytest import (\n    main,\n)', 'main()', False),
                               ('from pytest import main', 'sys.exit(main())', True), ('import pytest', 'test_a()', True)):
        f.write_text(f"{head}\ndef test_a():\n    pass\nif __name__ == '__main__':\n    {call}\n", encoding='utf-8')
        assert script_test(str(f), True) is script, (head, call)


# ---- merge proof: check records the head's tree (devtools.py merge asks it when the repo has no MR CI)
@pytest.mark.real
def test_check_records_merge_proof(kit_env, tmp_path, monkeypatch):
    """quick + test on a changed, committed checkout leave nothing missing for HEAD, on a stamp skip too; a failed run leaves it missing."""
    import importlib, os, subprocess
    gate = importlib.import_module('crafty.lib.gate')
    from crafty.lib.check import check
    from crafty.lib.pipes import proof_missing
    repo = tmp_path / 'repo'
    repo.mkdir()
    git = lambda *a: subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True, text=True).stdout.strip()
    rc = [0]

    def fake(cmd='', dir='', log='', **k):
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, 'w') as f:
            f.write('ran')
        return rc[0]
    monkeypatch.setattr(gate, 'gate', fake)
    monkeypatch.setattr(importlib.import_module('crafty.lib.check'), 'gate', fake, raising=False)
    git('init', '-q', '-b', 'main')
    (repo / 'requirements.txt').write_text('x')
    (repo / 'test_a.py').write_text('import unittest')
    git('add', '-A'), git('commit', '-qm', 'base'), git('update-ref', 'refs/remotes/origin/main', 'HEAD'), git('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main'), git('checkout', '-qb', 'f/x')
    head = lambda: git('rev-parse', 'HEAD')

    def commit(text):
        (repo / 'a.py').write_text(text)
        git('add', '-A'), git('commit', '-qm', text)
    commit('A = 1')
    run = lambda: [check(dir=str(repo), step='quick'), check(dir=str(repo), step='test', tests='test_a.py')]
    run()
    assert proof_missing(str(repo), head()) == []
    from _kit.paths import kit_path
    for f in os.listdir(kit_path('check-stamps')):
        if f.startswith('tree-'):
            os.remove(os.path.join(kit_path('check-stamps'), f))
    run()   # unchanged sources: the stamps skip the steps, the proof is written again
    assert proof_missing(str(repo), head()) == []
    rc[0] = 1
    commit('A = 2')
    run()
    assert proof_missing(str(repo), head()) == ['build', 'targeted tests']
    rc[0] = 0
    git('checkout', '-qb', 'f/y', 'main')   # nothing to compile: still a build record
    (repo / 'conf.json').write_text('{}')
    git('add', '-A'), git('commit', '-qm', 'conf')
    (repo / '.localenv-reactor-1.xml').write_text('x')   # never committed: not in the proof's tree
    run()
    assert proof_missing(str(repo), head()) == []
    commit('A = 3')

    def writes(**k):
        (repo / 'made.txt').write_text(os.urandom(4).hex())
        return fake(**k)
    monkeypatch.setattr(gate, 'gate', writes)
    monkeypatch.setattr(importlib.import_module('crafty.lib.check'), 'gate', writes, raising=False)
    run()   # the run changed the files: no proof
    assert proof_missing(str(repo), head()) == ['build', 'targeted tests']
