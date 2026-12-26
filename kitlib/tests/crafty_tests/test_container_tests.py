"""container_tests (crafty/lib/container_tests.py): the container-engine gate before Testcontainers tests (tests.containerWhen, a leased
runtime, docker / podman info), the reactor walk, the Java incremental plan and its dependants (subclasses, class-file users, alwaysWith).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area container-tests. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os
import os.path as osp
import subprocess
from types import SimpleNamespace as NS

import pytest

from crafty.lib import container_tests as ct
from helpers import git


def _ck(tmp_path, tests='', changed=(), **kw):
    top = tmp_path / 'shop'
    (top / 'svc').mkdir(parents=True, exist_ok=True)
    return {'dir': str(top / 'svc'), 'tests': tests, 'repo': lambda: {'top': str(top), 'conf': {'name': 'shop'}},
            'changed': lambda: [str(top / c) for c in changed], **kw}


def test_container_gate_runs_container_tests_only_on_a_persistence_change(kit_conf, tmp_path, capsys):
    """tests.containerWhen: a diff touching a listed path runs them; else NOT RUN (exit 0) when only container tests are named, a note
    when unit tests ride along; -Force, -Show, no rule or an unlisted module leave them to the engine check."""
    kit_conf({'tests': {'containerWhen': {'shop/svc': ['**/repo/**']}}})
    ct.exit_container_local(True, _ck(tmp_path, changed=['svc/src/main/java/repo/R.java']))
    assert 'the diff touches persistence (svc/src/main/java/repo/R.java)' in capsys.readouterr().out
    ct.exit_container_local(False, _ck(tmp_path, changed=['svc/src/main/java/web/W.java']))
    assert 'container tests named with unit tests' in capsys.readouterr().out
    with pytest.raises(SystemExit) as ex:
        ct.exit_container_local(True, _ck(tmp_path, changed=['svc/src/main/java/web/W.java']))
    assert ex.value.code == 0 and "NOT RUN: container / integration tests left to CI" in capsys.readouterr().out
    for only, ck in ((True, _ck(tmp_path, force=True)), (True, _ck(tmp_path, show=True)), (True, {**_ck(tmp_path), 'dir': str(tmp_path / 'shop')})):
        assert ct.exit_container_local(only, ck) is None   # forced, shown, or a module no rule names: no verdict here
    assert ct.exit_container_local(True, _ck(tmp_path, tests='OrderIT', named='OrderIT')) is None   # -Tests names it (a brief): it runs; -Touched's own pick does not
    assert 'container tests run here: -Tests names them (OrderIT)' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        ct.exit_container_local(True, _ck(tmp_path, tests='OrderIT', named=''))
    kit_conf({})
    assert ct.exit_container_local(True, _ck(tmp_path)) is None


def test_container_engine_check_needs_an_engine_only_for_container_tests(kit_conf, tmp_path, monkeypatch, capsys):
    """0 with no container test (a name, the build file's testcontainers and the source's @Testcontainers decide); a configured runtime
    is leased; else docker / podman info answers (0) or the check stops with 4 and how to start one."""
    kit_conf({})
    ck = _ck(tmp_path, tests='com.x.UserServiceTest')
    infos = []
    monkeypatch.setattr(ct, 'which', lambda x: x == 'podman')
    monkeypatch.setattr(ct, 'run_exe', lambda x, a, t: infos.append(x) or NS(code=1, out='', err='Cannot connect\n'))
    assert ct.test_docker_for_container_tests(ck) == 0 and not infos   # a unit test name, no testcontainers build file
    svc = tmp_path / 'shop' / 'svc'
    (svc / 'pom.xml').write_text('<dependency>org.testcontainers</dependency>', encoding='utf-8')
    (svc / 'src' / 'test').mkdir(parents=True)
    (svc / 'src' / 'test' / 'UserServiceTest.java').write_text('@Testcontainers class UserServiceTest {}', encoding='utf-8')
    assert ct.test_docker_for_container_tests(ck) == 4 and infos == ['podman']
    assert "none answers (podman info failed: Cannot connect)" in capsys.readouterr().out
    monkeypatch.setattr(ct, 'run_exe', lambda x, a, t: NS(code=0, out='', err=''))
    assert ct.test_docker_for_container_tests(_ck(tmp_path, tests='OrderIT')) == 0 and 'podman is running' in capsys.readouterr().out
    kit_conf({'runtimes': {'docker': {'isUp': 'docker info'}}})
    from crafty.lib import runtimes
    monkeypatch.setattr(runtimes, 'use_runtime', lambda x, who: f'{x}: started')
    assert ct.test_docker_for_container_tests(_ck(tmp_path, tests='OrderIT')) == 0 and 'runtime release -Name docker' in capsys.readouterr().out


@pytest.mark.real   # git grep over a real repo
def test_java_dependants_follow_subclasses_users_and_always_with(kit_env, tmp_path):
    """The changed source, a transitive subclass, a file naming either (or its metamodel X_), a class file built from one, alwaysWith matches."""
    w, src = str(tmp_path), 'src/main/java'
    for f, body in (('Base.java', 'class Base {}'), ('Mid.java', 'class Mid extends Base {}'), ('Leaf.java', 'class Leaf extends Mid {}'),
                    ('User.java', 'class User { Leaf l; Base_ m; }'), ('Gen.java', 'class Gen {}'), ('Map.java', '@Mapper interface Map {}'),
                    ('Other.java', 'class Other {}')):
        os.makedirs(osp.join(w, src), exist_ok=True)
        with open(osp.join(w, src, f), 'w', encoding='utf-8') as fh:
            fh.write(body)
    for c in (['init', '-q'], ['add', '-A'], ['commit', '-q', '-m', 'x']):
        git(w, *c)
    cls = osp.join(w, 'target', 'classes')
    os.makedirs(cls)
    with open(osp.join(cls, 'Gen.class'), 'wb') as fh:
        fh.write(b'\x00uses Mid\x00')
    io = {}
    got = ct.java_dependants(w, src, [f'{src}/Base.java'], '@Mapper([^A-Za-z0-9_]|$)', cls, io)
    assert sorted(got) == sorted(f'{src}/{n}.java' for n in ('Base', 'Mid', 'Leaf', 'User', 'Gen', 'Map'))
    assert sorted(io['hier']) == sorted(f'{src}/{n}.java' for n in ('Base', 'Mid', 'Leaf'))
    assert ct.java_dependants(w, src, [f'{src}/Other.java'], '', None) == [f'{src}/Other.java']


@pytest.mark.real
def test_java_inc_plan_an_input_the_last_build_used_is_no_change(tmp_path):
    """An uncommitted .proto or deletion the last good build compiled is no clean compile again (a full build per check, 12-17)."""
    w = str(tmp_path)
    for f, body in (('pom.xml', '<project/>'), ('src/main/proto/x.proto', 'a'), ('src/main/java/A.java', 'class A {}'), ('src/main/java/B.java', 'class B {}')):
        os.makedirs(osp.dirname(osp.join(w, f)) or w, exist_ok=True)
        open(osp.join(w, f), 'w', encoding='utf-8').write(body)
    for c in (['init', '-q'], ['add', '-A'], ['commit', '-q', '-m', 'x']):
        git(w, *c)
    os.makedirs(osp.join(w, 'target/classes'))
    open(osp.join(w, 'target/classes/A.class'), 'w').write('')
    open(osp.join(w, 'src/main/proto/x.proto'), 'w', encoding='utf-8').write('b')
    os.remove(osp.join(w, 'src/main/java/B.java'))
    head = subprocess.run(['git', '-C', w, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    pb = subprocess.run(['git', '-C', w, 'hash-object', 'src/main/proto/x.proto'], capture_output=True, text=True).stdout.strip()
    o = {'fullEvery': 9, 'alwaysWith': '', 'maxFiles': 99}
    def plan(sums):   # each from a good last build: classes there, no pending full run
        open(osp.join(w, 'target/classes/A.class'), 'w').write('')
        if osp.exists(osp.join(w, 'target/javainc-full.pending')):
            os.remove(osp.join(w, 'target/javainc-full.pending'))
        return ct.java_inc_plan(w, w, 'mvn test', o, {'sha': head, 'sums': sums}, '')
    assert plan({'src/main/proto/x.proto': pb, 'src/main/java/B.java': '-'})['mode'] == 'incremental'
    assert plan({'src/main/java/B.java': '-'})['why'] == 'build input changed: src/main/proto/x.proto'
    assert plan({'src/main/proto/x.proto': pb})['why'] == '1 deleted source(s)'   # deleted since the last build: a change
    subprocess.run(['git', '-C', w, 'checkout', '-q', '--', 'src/main/proto/x.proto'], check=True)   # used edited, now reverted
    assert plan({'src/main/proto/x.proto': pb, 'src/main/java/B.java': '-'})['why'] == 'build input changed: src/main/proto/x.proto'


def test_tests_ran_needs_a_fresh_report_of_the_module_or_one_below(tmp_path):
    """-Dtest=<no such class> passes in Maven with no report written: no test ran."""
    rep = tmp_path / 'core' / 'target' / 'surefire-reports'
    rep.mkdir(parents=True)
    (tmp_path / 'pom.xml').write_text('<project><modules><module>core</module></modules></project>', encoding='utf-8')
    assert not ct.tests_ran(str(tmp_path), 0)
    (rep / 'TEST-a.xml').write_text('x', encoding='utf-8')
    os.utime(rep / 'TEST-a.xml', (1000, 1000))
    assert ct.tests_ran(str(tmp_path), 999) and not ct.tests_ran(str(tmp_path), 1001)


def test_reactor_between_keeps_a_changed_module_whatever_its_slashes():
    """A module named by a layer's changed files (backslash dir) still joins the reactor beside the walk's mixed-slash dir."""
    need = {'core': {'dir': osp.join('wt', 'common/core'), 'deps': []}, 'api': {'dir': osp.join('wt', 'api'), 'deps': ['g|core']}}
    assert sorted(ct.reactor_between(need, {'core': {'dir': osp.join('wt', 'common', 'core')}})) == ['api', 'core']
