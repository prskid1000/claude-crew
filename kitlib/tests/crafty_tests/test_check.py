"""check: crafty.py check -Step test on folders, scripts, mixed lists and bare spec names (crafty check -Show). Usage: python -X utf8 kitlib/tests/kit_tests.py --area check. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp
import shutil
import subprocess

import pytest

from helpers import _py, save_git_repo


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
    # an ng target with an own include (render specs): the other specs go to the repo's test:unit
    (tmp_path / 'angular.json').write_text('{"projects": {"a": {"root": "", "architect": {"test": {"builder": "x:unit-test", "options": {"include": ["src/**/*.render.spec.ts"]}}}}}}')
    (tmp_path / 'package.json').write_text('{"scripts": {"test:unit": "node unit.js"}}')
    (tmp_path / 'yarn.lock').write_text('')
    (tmp_path / 'src').mkdir()
    for n in ('a.spec.ts', 'b.render.spec.ts'):
        (tmp_path / 'src' / n).write_text('')
    show = lambda t: [ln[len('test : '):] for ln in _check_show(module_kit, str(tmp_path), t).splitlines() if ln.startswith('test : ')]
    assert show('src/a.spec.ts,src/b.render.spec.ts') == ['yarn test:unit src/a.spec.ts', 'ng test --include src/b.render.spec.ts']
    assert show('src/a.spec.ts') == ['yarn test:unit src/a.spec.ts'] and show('src/b.render.spec.ts') == ['ng test --include src/b.render.spec.ts']
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    for t in ('./src/b.render.spec.ts', 'src\\b.render.spec.ts', str(tmp_path / 'src' / 'b.render.spec.ts'), 'b.render.spec.ts'):   # any spelling of a spec the include has stays with ng
        assert len(got := show(t)) == 1 and got[0].startswith('ng test --include '), (t, got)
    assert show('src') == ['yarn test:unit src/a.spec.ts', 'ng test --include src/b.render.spec.ts']   # a folder: each spec to its own runner
    (tmp_path / 'angular.json').write_text('{"projects": {"a": {"root": "./", "architect": {"test": {"options": {"include": ["src"]}}}}}}')
    assert show('src/a.spec.ts') == ['ng test --include src/a.spec.ts']   # an include may name a folder
    (tmp_path / 'angular.json').write_text('{"projects": {"a": {"root": "", "sourceRoot": "src", "architect": {"test": {"options": {"include": ["*.render.spec.ts"]}}}}}}')
    assert show('src/a.spec.ts,src/b.render.spec.ts') == ['yarn test:unit src/a.spec.ts', 'ng test --include src/b.render.spec.ts']   # and is read from sourceRoot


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


@pytest.mark.real
def test_full_suite_of_an_app_is_recorded_for_its_commit(kit_env, tmp_path, monkeypatch, capsys):
    """-Full: only an app of repos[].ci.fullTests, on a clean head; green, or red with the failed names, counts for that commit alone and against the commit it branched from."""
    import importlib, os, subprocess
    gate, ck = importlib.import_module('crafty.lib.gate'), importlib.import_module('crafty.lib.check')
    from _kit import cli
    from crafty.lib import pipes
    repo = tmp_path / 'repo'
    (repo / 'app').mkdir(parents=True)
    git = lambda *a: subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True, text=True).stdout.strip()
    rows = [{'dir': 'app', 'cmd': '{python} -m pytest tests -q', 'env': {'KIT_T_STUB': '{top}/stub'}}]
    monkeypatch.setattr(ck, 'check_repo', lambda d: {'top': str(repo), 'conf': {'ci': {'fullTests': rows}}})
    said, ran = [0, ''], []

    def fake(cmd='', dir='', log='', **k):
        ran.append((cmd, os.environ.get('KIT_T_STUB')))
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, 'w') as f:
            f.write(said[1])
        if said[2:]:
            (repo / 'app' / 'new.py').write_text('x')
        return said[0] + 0
    monkeypatch.setattr(gate, 'gate', fake)
    git('init', '-q', '-b', 'main')
    for n in ('app/requirements.txt', 'requirements.txt'):
        (repo / n).write_text('x')
    git('add', '-A'), git('commit', '-qm', 'base'), git('update-ref', 'refs/remotes/origin/main', 'HEAD'), git('checkout', '-qb', 'f/x')
    base = git('rev-parse', 'HEAD')
    (repo / 'app' / 'a.py').write_text('A = 1')
    git('add', '-A'), git('commit', '-qm', 'one')
    head = git('rev-parse', 'HEAD')
    full = lambda: ck.check(dir=str(repo / 'app'), step='test', full=True)
    lacks = lambda c=head: pipes.full_missing(str(repo), c, 'main', rows)
    assert lacks() == [('app', 'no full test run', head)]
    for said[:] in ([0, 'ran'], [1, 'boom'], [1, 'FAILED tests/test_a.py::test_a - x\n2 failed in 1s'], [2, 'ERROR tests/test_a.py\n1 error in 1s'],
                    [1, '== short test summary info ==\n2 failed in 1s\n== short test summary info ==\nFAILED tests/test_a.py::test_a\n1 failed in 1s'],   # two sessions, the first names nothing
                    [1, 'ERROR app.py:12 boom\n== short test summary info ==\n1 failed in 1s']):   # no count, no names, fewer names than failures, a broken run
        assert full() and ' does not count: ' in lacks()[0][1] and ('no test ran' if not said[0] else f'exit {said[0]}, ') in lacks()[0][1], said
    said[:] = [None, '']   # cut: the kit's process dies in the run
    with pytest.raises(TypeError):
        full()
    assert 'cut, or still running' in lacks()[0][1]
    said[:] = [3, '']
    assert full() == 3 and 'did not start, was stopped or broke off' in lacks()[0][1]
    said[:] = [0, '11 passed in 3.1s', 'dirty']
    assert full() == 5 and 'files changed during the run' in lacks()[0][1]
    (repo / 'app' / 'new.py').unlink()
    said[:] = [1, 'FAILED tests/test_a.py::test_a[x - y] - Error: z\nFAILED tests/test_b.py::test_b\n2 failed, 9 passed in 3.1s']
    assert full() == 1 and lacks()[0][2] == base and 'no full run of the commit it branched from' in lacks()[0][1]
    git('switch', '-q', '--detach', base)
    said[1] = 'FAILED tests/test_b.py::test_b\n1 failed, 9 passed in 3.1s'
    assert full() == 1 and lacks()[0][1:] == ('1 test(s) fail that pass without this change: tests/test_a.py::test_a[x - y]', '')
    said[1] = 'FAILED tests/test_b.py::test_b\nFAILED tests/test_a.py::test_a[x - q] - Error: z\n2 failed, 9 passed in 3.1s'
    assert full() == 1 and lacks()   # another parameter is another test
    said[1] = 'FAILED tests/test_b.py::test_b\nERROR tests/test_b.py::test_b - teardown\n1 failed, 10 passed, 1 error in 3.1s'   # one test, counted twice
    assert full() == 1
    git('switch', '-q', 'f/x')
    said[1] = 'FAILED tests/test_b.py::test_b\n1 failed, 10 passed in 3.1s'
    assert full() == 1 and lacks() == [] and pipes.proof_missing(str(repo), head) != []
    said[:] = [0, '11 passed in 3.1s']
    assert full() == 0 and lacks() == [] and 'targeted tests' not in pipes.proof_missing(str(repo), head)
    said[:] = [1, 'boom']
    assert full() == 1 and lacks() == []   # one that does not count hides none that does
    said[:] = [0, '11 passed in 3.1s']
    assert ran[-1][0].endswith('-m pytest tests -q') and '{' not in ran[-1][0] and ran[-1][1].endswith('/stub') and 'KIT_T_STUB' not in os.environ
    assert 'another command' in pipes.full_missing(str(repo), head, 'main', [{**rows[0], 'cmd': 'other'}])[0][1]   # another suite since
    two = '== short test summary info ==\nFAILED a/test_a.py::test_a\n1 failed in 1s\n== short test summary info ==\nFAILED b/test_b.py::test_b\n1 failed in 1s'
    assert pipes.failed_tests(two) == ['a/test_a.py::test_a', 'b/test_b.py::test_b']
    assert [pipes.failed_tests(two.replace('1s\n==', f'1s\n{x}\n==', 1)) for x in ('4 passed, 2 failed', 'FAILED 3 failed, 2 passed', '1 failed, 4 passed, 5 errors in 1s', '4 passed, 1 xfailed, 5 errors in 1s', '4 passed, 2 rerun, 5 errors in 1s', '4 passed, 3 subtests passed, 5 errors in 1s', '0 failed, 5 errors')] == [None] * 7   # a run between them names nothing
    one = "== short test summary info ==\nFAILED a/test_a.py::t - assert '2 errors found' == 'ok'\n1 failed in 1s"   # a message with a count
    assert pipes.failed_tests(one) == ['a/test_a.py::t']
    assert pipes.failed_tests('  FAILED c/x.py\n3 passed, 1 failed\n' + one) == ['a/test_a.py::t', 'c/x.py'] and pipes.failed_tests('3 passed, 1 failed\n' + one) is None   # a runner without the header first
    (repo / 'app' / 'requirements.txt').unlink()   # the app's stack lies at the top, its row is written another way
    git('commit', '-qam', 'two')
    rows[0]['dir'] = './app/'
    assert full() == 0 and pipes.full_missing(str(repo), git('rev-parse', 'HEAD'), 'main', pipes.full_rows({'ci': {'fullTests': rows}})) == []
    rows[0]['dir'] = 'app'
    (repo / 'app' / 'a.py').write_text('A = 2')
    n = len(ran)
    with pytest.raises(cli.Stop):   # not the commit
        full()
    git('commit', '-qam', 'two')
    assert lacks(git('rev-parse', 'HEAD')) and not lacks()
    with pytest.raises(cli.Stop):   # no app of the list
        ck.check(dir=str(repo), step='test', full=True)
    assert len(ran) == n


@pytest.mark.real
def test_touched_picks_the_tests_that_name_a_changed_class(tmp_path, monkeypatch):
    import contextlib, io, os, subprocess
    from crafty.lib import check as ck
    git = lambda *a: subprocess.run(['git', '-C', str(tmp_path), *a], check=True, capture_output=True, text=True)
    git('init', '-q')
    for n, text in {'CreateByTextTest': 'new Maker(); Maker x;', 'OtherTest': 'new MakerFactory()', 'MakerTest': 'Maker', 'FlowIT': 'Maker', 'Helper': 'Maker'}.items():
        (tmp_path / f'{n}.java').write_text(text)
    git('add', '-A')
    names = lambda r: ([os.path.basename(f) for f in r[0]], r[1])
    have = {os.path.abspath(tmp_path / 'MakerTest.java')}
    assert names(ck.naming_tests(str(tmp_path), ['Maker'], have)) == (['CreateByTextTest.java', 'FlowIT.java'], 0)
    monkeypatch.setattr(ck, 'TOUCHED_MAX', 1)
    assert len(ck.naming_tests(str(tmp_path), ['Maker'], have)[0]) == 1 and ck.naming_tests(str(tmp_path), ['Maker'], have)[1] == 1
    assert ck.naming_tests(str(tmp_path), [], have) == ([], 0)
    (tmp_path / 'pom.xml').write_text('<project/>')
    monkeypatch.setattr(ck, 'TOUCHED_MAX', 20)
    monkeypatch.setattr(ck, 'changed_files', lambda d: [str(tmp_path / 'Maker.java')])
    with contextlib.redirect_stdout(io.StringIO()) as out:
        ck.check(dir=str(tmp_path), step='test', touched=True, show=True)
    assert all(n in out.getvalue() for n in ('MakerTest', 'CreateByTextTest', 'FlowIT')) and 'OtherTest' not in out.getvalue()


def test_angular_with_jest_runs_jest_and_a_path_is_no_jest(tmp_path):
    from crafty.lib.gate import rewrite_cmd
    from crafty.lib.stack import find_stack
    (tmp_path / 'angular.json').write_text('{}')
    (tmp_path / 'package.json').write_text('{"devDependencies": {"jest": "29"}}')
    assert find_stack(str(tmp_path))[0]['commands']['test'].startswith('npx jest ')
    from crafty.lib.stack_presets import jest_cmd
    assert jest_cmd({'jest_cfg': 'j.js'}).startswith('npx jest --config j.js {tests}')
    (tmp_path / 'angular.json').write_text('{"projects": {"a": {"architect": {"test": {"builder": "x:karma"}}}}}')
    assert find_stack(str(tmp_path))[0]['commands']['test'].startswith('npx ng test ')
    assert 'maxWorkers' not in rewrite_cmd('python D:/wt/kitty-jest-proof/x.py test_a.py')


@pytest.mark.real
def test_cmd_run_is_the_proof_only_with_a_test_count(kit_env, tmp_path, monkeypatch, capsys):
    '''-Cmd: the kit runs one runner command on a clean head; no count or 0 tests leaves no record.'''
    import importlib, json, os, subprocess
    gate = importlib.import_module('crafty.lib.gate')
    from crafty.lib.check import check
    from _kit import cli
    from crafty.lib import pipes
    repo = tmp_path / 'repo'
    repo.mkdir()
    git = lambda *a: subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True, text=True).stdout.strip()
    said = ['']

    def fake(cmd='', dir='', log='', **k):
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, 'w') as f:
            f.write(said[0])
        return 0
    monkeypatch.setattr(gate, 'gate', fake)
    git('init', '-q', '-b', 'main')
    (repo / 'requirements.txt').write_text('x')
    git('add', '-A'), git('commit', '-qm', 'base')
    lacks = lambda: pipes.proof_missing(str(repo), git('rev-parse', 'HEAD'))
    run = lambda c: check(dir=str(repo), step='test', cmd=c)
    for said[0] in ('done', 'Tests:       2 skipped, 2 total', 'Ran 0 tests in 0.1s'):
        assert run('npx jest a.spec.ts') == 5 and 'targeted tests' in lacks()
    said[0] = 'Tests:       13 passed, 13 total'
    assert run('npx jest a.spec.ts') == 0 and 'targeted tests' not in lacks()
    row = lambda d: json.loads(open(pipes._proof_file(pipes.work_tree(str(d)))).read())['modules']['.']['test']
    rec = row(repo)
    assert (rec['cmd'], rec['exit'], rec['tests']) == ('npx jest a.spec.ts', 0, 13)
    assert run('mvn test') == 0 and run('npx jest -c D:/w/jest.config.js a') == 0
    for bad in ('echo 13 passed', 'python -c "print(1)" pytest', 'npx jest a && echo 1 passed', 'python D:/x/fake.py pytest', 'node D:/x/fake.js --test', 'npx cowsay "13 passing" jest',
                'node -pe "1" jest', 'npx jest $(x)', 'mvn -f D:/other/pom.xml test'):
        with pytest.raises(cli.Stop):
            run(bad)
    ng = tmp_path / 'ng'   # the unit runner names a spec it cannot run and exits 0: no pass, no proof
    (ng / 'src').mkdir(parents=True)
    for f, t in {'.claude-stack.json': '{"stack": "angular", "commands": {"test": "ng test --include {tests}"}}', 'package.json': '{"scripts": {"test:unit": "node unit.js"}}', 'yarn.lock': '', 'src/a.spec.ts': '',
                 'angular.json': '{"projects": {"a": {"root": "", "architect": {"test": {"options": {"include": ["src/**/*.render.spec.ts"]}}}}}}'}.items():
        (ng / f).write_text(t)
    for said[0], rc in (('20 passed, 0 failed, 2 not run', 5), ('20 passed, 0 failed, 0 not run', 0)):
        assert check(dir=str(ng), step='test', tests='src/a.spec.ts') == rc
    subprocess.run(['git', 'init', '-q', str(ng)], check=True)   # the proof says what was left out
    monkeypatch.setattr(importlib.import_module('crafty.lib.container_tests'), 'leave_known_bugs', lambda cmd, *a: (cmd, '3 left out'))
    assert check(dir=str(ng), step='test', tests='src/a.spec.ts') == 0 and row(ng)['left_out'] == '3 left out'
    (repo / 'dirty.py').write_text('x')
    with pytest.raises(cli.Stop):
        run('npx jest a.spec.ts')


@pytest.mark.real
def test_jest_and_pytest_runs_the_step_repairs(tmp_path, monkeypatch):
    import os, os.path as osp, subprocess, sys
    from crafty.lib import check as C
    slot = tmp_path / '.worktrees' / 'web'
    (slot / 'node_modules' / 'canvas').mkdir(parents=True)
    (slot / 'jest.config.js').write_text("module.exports = { testMatch: ['<rootDir>/src/**/*.spec.ts'] }")
    want = ' --testMatch "**/src/**/*.spec.ts"' if os.name == 'nt' else ''
    assert C.dot_folder_match(str(slot), 'npx jest --config jest.config.js a') == want
    assert C.dot_folder_match(str(tmp_path), 'npx jest a') == ''
    (slot / 'jest.config.cjs').write_text("module.exports = { testMatch: [\n // 'old/*.js', the first\n '<rootDir>/src/**/*.spec.ts', /* two */\n '**/*.[jt]s',\n ] }")
    assert C.dot_folder_match(str(slot), 'npx jest -c jest.config.cjs a') == (want + ' "**/*.[jt]s"' if want else '')
    subprocess.run(['git', 'init', '-q', str(slot)], check=True)
    (tmp_path / 'test_else.py').write_text('')
    assert C.outside_path(str(slot), 'python -m pytest jest.config.js') == ''
    assert C.outside_path(str(slot), f'"{sys.executable}" -m pytest -c "{slot / "jest.config.js"}" ../../test_else.py::test_a') == '../../test_else.py::test_a'
    store = tmp_path / 'store'
    store.mkdir()
    (store / 'x.js').write_text('')
    if os.name == 'nt':
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(slot / 'linked'), str(store)], check=True, capture_output=True)
    else:
        os.symlink(store, slot / 'linked')
    assert C.outside_path(str(slot), 'node linked/x.js') == ''   # as written: inside the checkout
    assert C.outside_path(str(slot), f'node "{tmp_path / "kitlib" / "crafty" / "spec.mjs"}" a.spec.ts') == ''  # ref-ok: a kit path built in a temp folder
    assert C.outside_path(str(slot), 'python -m pytest -s ../../test_else.py') == '../../test_else.py'
    kit, venv = tmp_path / 'kitsite', tmp_path / 'proj'
    kit.mkdir(), venv.mkdir()
    (kit / 'onlykit.py').write_text('')
    (kit / 'pytest.py').write_text('def main(a):\n    import importlib.util as u\n    return 1 if u.find_spec("onlykit") else 0\n')
    (kit / 'packaging').mkdir()
    for n in ('__init__', 'version', 'requirements'):
        (kit / 'packaging' / f'{n}.py').write_text('')
    run = osp.join(osp.dirname(C.__file__), osp.pardir, 'borrowed_pytest.py')
    assert subprocess.run([sys.executable, '-S', run, str(kit)], cwd=venv).returncode == 0   # a package the venv lacks stays missing
    monkeypatch.setenv('NODE_OPTIONS', '')
    C.hide_unbuilt_canvas(str(slot))
    assert 'no-canvas.js' in os.environ['NODE_OPTIONS']
    monkeypatch.setenv('NODE_OPTIONS', '')
    (slot / 'node_modules' / 'canvas' / 'build' / 'Release').mkdir(parents=True)
    (slot / 'node_modules' / 'canvas' / 'build' / 'Release' / 'canvas.node').write_text('')
    C.hide_unbuilt_canvas(str(slot))
    assert os.environ['NODE_OPTIONS'] == ''
    (tmp_path / 'test_fn.py').write_text('def test_a():\n    pass\n')
    (tmp_path / 'test_cls.py').write_text('class A(TestCase):\n    def test_a(self):\n        pass\n')
    assert 'borrowed_pytest.py' in C.borrowed_pytest(str(tmp_path), ['test_fn.py'])
    assert C.borrowed_pytest(str(tmp_path), ['test_cls.py']) == ''


# ---- type check: old and new errors
def test_a_type_error_the_merge_base_does_not_have_fails_in_any_file(kit_env, tmp_path, monkeypatch, capsys):
    """Old errors elsewhere pass by the merge base's list (made once, line numbers ignored), a new one fails, no list = unrun."""
    from crafty.lib import check as C, ts_typecheck as ts
    d, runs, old = str(tmp_path), [], 'src/b.ts(9,2): error TS2322: old'
    project = (str(tmp_path / 'tsconfig.json'), str(tmp_path / 'node_modules' / '.bin' / 'tsc'), '5.0')
    monkeypatch.setattr(C, 'changed_files', lambda d: [str(tmp_path / 'src' / 'a.ts')])
    monkeypatch.setattr(C, 'merge_base', lambda d: 'f' * 40)

    def lister(text, code=0):
        def gate(cmd, **k):
            runs.append(cmd)
            with open(cmd.split('> "')[1].split('"')[0], 'w', encoding='utf-8') as f:
                f.write(text)
            return code
        monkeypatch.setattr('crafty.lib.gate.gate', gate)
    split = lambda *lines: ts.split_errors(list(lines), 2 if lines else 0, '', None, {'dir': d}, str(tmp_path / 'tc.log'), project)   # noqa: E731
    lister('Cannot find module typescript', 1)
    assert split(old) == 'unrun' and 'were NOT checked' in capsys.readouterr().out   # no list: never a pass, and nothing is kept
    lister('', 3)
    assert split(old) == 3   # the gate did not start it: a retry, not unrun
    lister(f'{old}\nTS-ERRORS 1\n')
    assert split('src/b.ts(12,2): error TS2322: old') == 0 and split(old) == 0 and len(runs) == 3   # listed once per merge base
    assert split(old, 'src/b.ts(20,2): error TS2322: old') == 1   # the same text a second time is new
    capsys.readouterr()
    assert split(old, "src/c.ts(1,1): error TS2305: no exported member 'X'") == 1
    out = capsys.readouterr().out
    assert 'src/c.ts(1,1)' in out and 'src/b.ts' not in out and '1 new errors in files you did not change' in out
    assert split('src/a.ts(1,1): error TS2322: x') == 1 and split() == 0


@pytest.mark.real
def test_old_type_errors_stay_old_in_a_second_worktree_and_with_a_longer_text(kit_env, tmp_path, monkeypatch, capsys):
    """A list is shared by the worktrees of a merge base: repo paths outside the project too; another package install lists again."""
    from crafty.lib import check as C, ts_typecheck as ts
    one, two, runs = tmp_path / 'one', tmp_path / 'two', []
    (one / 'app' / 'web').mkdir(parents=True)
    (one / 'node_modules' / '.bin').mkdir(parents=True)
    (one / 'node_modules' / '.yarn-integrity').write_text('1')
    for f, t in (('.gitignore', 'node_modules\n'), ('app/web/b.ts', 'b\n'), ('app/web/c.ts', 'c\n'), ('yarn.lock', 'l\n')):
        (one / f).write_text(t)
    save_git_repo(str(one), 'base')
    subprocess.run(['git', '-C', str(one), 'worktree', 'add', '-q', '--detach', str(two)], check=True, capture_output=True)
    shutil.copytree(one / 'node_modules', two / 'node_modules')   # a worktree links the same packages
    (two / 'app' / 'web' / 'c.ts').write_text('c2\n')
    monkeypatch.setattr(C, 'merge_base', lambda d: subprocess.run(['git', '-C', str(one), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip())
    monkeypatch.setattr(C, 'changed_files', lambda d: [])
    old = ("../../common/x.ts(3,1): error TS2322: old", "b.ts(4,2): error TS2740: Type 'O' is missing: id, and 4 more.", "c.ts(4,2): error TS2740: Type 'O' is missing: id, and 4 more.")

    def gate(cmd, **k):
        runs.append(cmd)
        with open(cmd.split('> "')[1].split('"')[0], 'w', encoding='utf-8') as f:
            f.write('\n'.join(old) + '\nTS-ERRORS 3\n')
        return 0
    monkeypatch.setattr('crafty.lib.gate.gate', gate)

    def split(w, *lines):
        project = (str(w / 'app' / 'web' / 'tsconfig.json'), str(one / 'node_modules' / '.bin' / 'tsc'), '')
        return ts.split_errors(list(lines), 2, '', None, {'dir': str(w / 'app' / 'web')}, str(tmp_path / 'tc.log'), project)
    monkeypatch.setenv('KIT_PARAM_CHECK_TYPECHECKUNRUNABOVE', '2')   # many old errors are compared too
    assert split(one, *old) == 0 and split(two, *old) == 0 and len(runs) == 1, capsys.readouterr().out
    assert split(two, old[1].replace('4 more', '5 more')) == 0   # same place, same code: its text prints a type that grew
    assert split(two, old[1].replace('4 more', '5 more').replace('(4,', '(7,')) == 1 == split(two, old[2].replace('4 more', '5 more'))   # another place; a file that changed
    (one / 'node_modules' / '.yarn-integrity').write_text('2')
    assert split(one, *old) == 0 and len(runs) == 2
    (one / 'yarn.lock').write_text('l2\n')   # the list is made with the packages installed now: an upgrade's own errors are in it
    capsys.readouterr()
    assert split(one, *old) == 'unrun' and 'yarn.lock' in capsys.readouterr().out
    assert split(one, 'd.ts(1,1): error TS2305: new') == 1


def test_a_type_check_the_lister_cannot_repeat_is_unrun():
    from crafty.lib import ts_typecheck as ts
    assert [ts.project_of(c) for c in ('npx tsc --noEmit', 'tsc -p "a/tsconfig.app.json"', 'tsc --project b.json --noEmit')] == ['tsconfig.json', 'a/tsconfig.app.json', 'b.json']
    assert [ts.project_of(c) for c in ('vue-tsc --noEmit', 'tsc -b', 'tsc --build x', 'tsc -p a && tsc -p b')] == [None] * 4


@pytest.mark.real
def test_ts_errors_reads_the_project_as_it_was_at_the_commit(tmp_path):
    """ts-errors.js: a changed and a deleted file come from git, an added one is absent; the tree is not touched."""
    from _kit import paths
    from crafty.lib.gate import gate_kind
    tool = osp.join(osp.dirname(osp.dirname(osp.abspath(paths.__file__))), 'crafty', 'ts-errors.js')
    assert gate_kind(f'node "{tool}" ts tsconfig.json abc') == 'typecheck'   # learned memory need of a type check
    ts = tmp_path / 'ts'   # a stand-in compiler: prints what its host lets it read
    ts.mkdir()
    (ts / 'index.js').write_text("""const fs = require('fs'), path = require('path')
const ls = (d) => fs.readdirSync(d).filter((f) => f.endsWith('.ts')).map((f) => path.join(d, f))
module.exports = { DiagnosticCategory: { Error: 1 }, flattenDiagnosticMessageText: String,
  sys: { useCaseSensitiveFileNames: true, fileExists: fs.existsSync, readFile: (p) => fs.readFileSync(p, 'utf8'), directoryExists: fs.existsSync, readDirectory: ls },
  matchFiles: (root, e, x, i, c, cwd, depth, entries) => entries(root).files.map((f) => path.join(root, f)),
  getParsedCommandLineOfConfigFile: (c, o, h) => ({ errors: [], options: o, fileNames: h.readDirectory(path.dirname(c)) }),
  createCompilerHost: () => ({ fileExists: fs.existsSync, readFile: (p) => fs.readFileSync(p, 'utf8'), directoryExists: fs.existsSync }),
  createProgram: (o) => o, getPreEmitDiagnostics: (p) => p.rootNames.map((f) => ({ category: 1, text: path.basename(f) + '=' + p.host.readFile(f).trim() })),
  sortAndDeduplicateDiagnostics: (l) => l, formatDiagnostics: (l) => l.map((d) => d.text + '\\n').sort().join('') }
""", encoding='utf-8')
    app = tmp_path / 'repo' / 'app'
    app.mkdir(parents=True)
    for n in ('same', 'changed', 'deleted'):
        (app / f'{n}.ts').write_text(f'{n} old\n', encoding='utf-8')
    top = str(tmp_path / 'repo')
    save_git_repo(top, 'base')
    (app / 'changed.ts').write_text('changed new\n', encoding='utf-8')
    (app / 'deleted.ts').unlink()
    (app / 'added.ts').write_text('added new\n', encoding='utf-8')
    r = subprocess.run([shutil.which('node'), tool, str(ts), 'tsconfig.json', 'HEAD', '5.0'], cwd=str(app), capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0 and r.stdout.split('\n') == ['changed.ts=changed old', 'deleted.ts=deleted old', 'same.ts=same old', 'TS-ERRORS 3', ''], r.stdout + r.stderr
    assert not (app / 'deleted.ts').exists()


@pytest.mark.real
def test_a_git_that_fails_is_not_nothing_changed(monkeypatch, tmp_path):
    """changed_files ends the check with 5 when git gives no answer; a folder in no repo has no change, a repo without a commit has all."""
    import os
    import subprocess
    ck = __import__('importlib').import_module('crafty.lib.check')
    (tmp_path / 'a.py').write_text('1')
    outside = subprocess.run(['git', '-C', str(tmp_path), 'rev-parse'], capture_output=True).returncode
    with monkeypatch.context() as mp:   # the runner's temp folder stands below the kit's own .git
        mp.setattr(ck, 'walk_up', lambda d: [d])
        assert not outside or ck.changed_files(str(tmp_path)) == []
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    assert [os.path.basename(f) for f in ck.changed_files(str(tmp_path))] == ['a.py']
    real = ck._git
    for verb, code in (('diff', 128), ('ls-files', -1), ('merge-base', -1), ('rev-parse', -1), ('symbolic-ref', -1), ('--git-dir', -1)):
        monkeypatch.setattr(ck, '_git', lambda d, *a, verb=verb, code=code: (code, '') if verb in a else real(d, *a))
        with pytest.raises(SystemExit) as e:
            ck.changed_files(str(tmp_path))
        assert e.value.code == 5, verb
    monkeypatch.setattr(ck, '_git', lambda d, *a: (-1, '') if 'grep' in a else real(d, *a))
    with pytest.raises(SystemExit):
        ck.naming_tests(str(tmp_path), ['A'], set())
    monkeypatch.setattr(ck, '_git', real)
    assert ck.naming_tests(str(tmp_path), ['A'], set()) == ([], 0)   # no match is an answer
    # a pushed branch is not compared with its own copy
    git = lambda *a: subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True)
    git('add', '-A'), git('commit', '-qm', 'one'), git('update-ref', 'refs/remotes/origin/main', 'HEAD'), git('switch', '-qc', 'f')
    (tmp_path / 'b.py').write_text('1')
    git('add', '-A'), git('commit', '-qm', 'two'), git('update-ref', 'refs/remotes/origin/f', 'HEAD')
    git('config', 'remote.origin.url', 'x'), git('config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*'), git('config', 'branch.f.remote', 'origin'), git('config', 'branch.f.merge', 'refs/heads/f')
    assert [os.path.basename(f) for f in ck.changed_files(str(tmp_path))] == ['b.py']
    git('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/master')   # a default branch that is gone
    assert [os.path.basename(f) for f in ck.changed_files(str(tmp_path))] == ['b.py']
    with monkeypatch.context() as mp:   # no main at all: the repo's configured target
        git('update-ref', 'refs/remotes/origin/develop', 'refs/remotes/origin/main'), git('update-ref', '-d', 'refs/remotes/origin/main')
        mp.setattr(ck, 'check_repo', lambda d: {'conf': {'target': 'develop'}})
        assert [os.path.basename(f) for f in ck.changed_files(str(tmp_path))] == ['b.py']
        git('update-ref', 'refs/remotes/origin/main', 'refs/remotes/origin/develop')
    (tmp_path / 'requirements.txt').write_text('x')
    monkeypatch.setattr(ck, '_git', lambda d, *a: (-1, '') if 'ls-files' in a and '--others' not in a else real(d, *a))
    with pytest.raises(SystemExit) as e:   # -Touched: the test files are unknown
        ck.check(dir=str(tmp_path), step='test', touched=True, show=True)
    assert e.value.code == 5


@pytest.mark.real
def test_known_bug_tests_are_left_out_and_counted(tmp_path, monkeypatch):
    """repos[].ci.knownBugGroups: the check leaves them out as the project's CI does, and says how many."""
    import subprocess
    from crafty.lib.container_tests import leave_known_bugs as leave
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    java = {'ATest': '@Tag("container") class ATest {\n @Test @Tag("open-bug") void a() {}\n @Test void b() {}\n}',
            'BTest': '@Tag("open-bug")\nclass BTest {\n @Test void a() {}\n @ParameterizedTest void b() {}\n}', 'CTest': 'class CTest { @Test void a() {} }'}
    for n, t in java.items():
        (tmp_path / f'{n}.java').write_text(t)
    d, g = str(tmp_path), ['open-bug']
    cmd, said = leave('mvn -B test', d, g)
    assert cmd.split() == ['mvn', '-DexcludedGroups=open-bug', '-B', 'test'] and said.startswith('3 test(s)') and '-KnownBugs' in said
    assert leave('mvn test', d, g, ['a.b.ATest#a'])[1].startswith('1 test(s)') and leave('mvn test', d, g, ['CTest'])[1] == ''
    assert leave('mvn -DexcludedGroups=slow test', d, g)[0] == 'mvn -DexcludedGroups=open-bug,slow test'
    assert leave('mvn test', d, None) == ('mvn test', '') and leave('npx jest', d, g) == ('npx jest', '')
    (tmp_path / 'NTest.java').write_text('class NTest {\n @Nested @Tag("open-bug") class In { @Test void a() {}\n @Test void b() {} }\n}')
    assert leave('mvn test', d, g, ['NTest'])[1].startswith('at least 1 test(s)')
    (tmp_path / 'NTest.java').unlink()
    (tmp_path / 'pom.xml').write_text('<project><properties><excludedGroups>slow,open-bug</excludedGroups></properties></project>')   # the flag replaces it
    sub = tmp_path / 'sub'
    sub.mkdir()
    for pom, more in (('', ',slow'), ('<properties><excludedGroups/></properties>', ''), ('<properties><excludedGroups>db</excludedGroups></properties>', ',db'),
                      ('<!-- <excludedGroups>x</excludedGroups> --><profiles><profile><properties><excludedGroups>x</excludedGroups></properties></profile></profiles>', ',slow')):
        (sub / 'pom.xml').write_text(f'<project xmlns="http://maven.apache.org/POM/4.0.0">{pom}</project>')   # the nearest property counts, a profile's or a comment's does not
        assert leave('mvn test', str(sub), g)[0] == f'mvn -DexcludedGroups=open-bug{more} test', pom
    (tmp_path / 'DTest.java').write_text('@Tag(Tags.OPEN_BUG) class DTest { @Test void a() {} }')
    assert leave('mvn test', d, g)[1].startswith('at least 3 test(s)') and 'a tag is a constant' in leave('mvn test', d, g, ['DTest'])[1]
    import contextlib, importlib, io   # the check itself: -KnownBugs keeps them, -Full runs its command as written
    ck = importlib.import_module('crafty.lib.check')
    monkeypatch.setattr(ck, 'check_repo', lambda _: {'top': d, 'conf': {'ci': {'knownBugGroups': g, 'fullTests': [{'dir': '.', 'cmd': 'mvn -B test'}]}}})

    def shown(**k):
        with contextlib.redirect_stdout(io.StringIO()) as b:
            assert ck.check(dir=d, step='test', show=True, **k) == 0
        return b.getvalue().strip().splitlines()[-1]
    assert '-DexcludedGroups=open-bug,slow' in shown(tests='ATest') and 'excludedGroups' not in shown(tests='ATest', known_bugs=True)
    assert shown(full=True) == 'test : mvn -B test'
    from _kit import proc
    monkeypatch.setattr(proc, 'git', lambda *a, **k: proc.ExeResult(-1, '', ''))
    assert 'no answer' in leave('mvn test', d, g)[1]


@pytest.mark.real
def test_a_named_java_class_without_a_report_fails_unless_it_has_none_by_design(kit_env, tmp_path, monkeypatch, capsys):
    import importlib, subprocess
    gate = importlib.import_module('crafty.lib.gate')
    ck = importlib.import_module('crafty.lib.check')
    (tmp_path / 'pom.xml').write_text('<project/>', encoding='utf-8')
    (tmp_path / 'BaseTest.java').write_text('public abstract class BaseTest {}', encoding='utf-8')
    (tmp_path / 'PlainTest.java').write_text('class PlainTest {}', encoding='utf-8')
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)

    def fake(cmd='', dir='', log='', **k):
        (tmp_path / 'target' / 'surefire-reports').mkdir(parents=True, exist_ok=True)
        (tmp_path / 'target' / 'surefire-reports' / 'TEST-p.PlainTest.xml').write_text('<testsuite tests="1"/>', encoding='utf-8')
        with open(log, 'w', encoding='utf-8') as f:
            f.write('Tests run: 1, Failures: 0, Errors: 0, Skipped: 0')
        return 0
    monkeypatch.setattr(gate, 'gate', fake)
    monkeypatch.setattr(ck, 'gate', fake, raising=False)
    ck.check(dir=str(tmp_path), step='test', tests='BaseTest,PlainTest')
    assert 'no such test class' not in capsys.readouterr().out
    assert ck.check(dir=str(tmp_path), step='test', tests='BaseTest,PlainTest,GoneTest', force=True) == 5
    assert 'no test ran for GoneTest:' in capsys.readouterr().out
