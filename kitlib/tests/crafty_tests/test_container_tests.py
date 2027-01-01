"""container_tests (crafty/lib/container_tests.py): the container-engine gate before Testcontainers tests (tests.containerWhen, a leased
runtime, docker / podman info), the reactor walk, the Java incremental plan and its dependants (subclasses, class-file users, alwaysWith).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area container-tests. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os, json, shutil
import os.path as osp
import subprocess
import time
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
    kit_conf({'repos': [{'name': 'shop', 'ci': {'mrPipelines': False}}], 'tests': {'containerWhen': {'shop/svc': ['**/repo/**']}}})
    with pytest.raises(SystemExit) as ex:   # nobody would run them: not run, never a pass
        ct.exit_container_local(True, _ck(tmp_path, changed=['svc/src/main/java/web/W.java']))
    assert ex.value.code == 5 and 'no pipeline runs them' in capsys.readouterr().out
    kit_conf({})
    assert ct.exit_container_local(True, _ck(tmp_path)) is None


@pytest.mark.parametrize('repo, code', [({'name': 'shop'}, 0), ({'name': 'shop', 'ci': {'mrPipelines': False}}, 5)])
def test_a_step_left_to_ci_is_no_pass_where_no_pipeline_runs(kit_conf, tmp_path, capsys, repo, code):
    from crafty.lib import check_stamps as cs
    kit_conf({'repos': [repo], 'tests': {'ciRuns': ['shop/**']}})
    with pytest.raises(SystemExit) as ex:
        cs.exit_ci_runs(_ck(tmp_path), 'build')
    assert ex.value.code == code and ('NOT RUN: build of shop/svc' in capsys.readouterr().out) == bool(code)
    assert cs.exit_ci_runs(_ck(tmp_path, force=True), 'build') is None


@pytest.mark.real
def test_the_kits_own_texts_are_test_sources(tmp_path):
    """A changed skill text makes an old kit test result stale; a product repo's docs do not."""
    from crafty.lib import check_stamps as cs
    for name, kit in (('shop', False), ('kit', True)):
        w = tmp_path / name
        (w / 'kitlib/crafty').mkdir(parents=True)
        (w / 'AGENTS.md').write_text('a', encoding='utf-8')
        (w / ('kitlib/crafty/crafty.py' if kit else 'a.py')).write_text('', encoding='utf-8')
        for c in (['init', '-q'], ['add', '-A'], ['commit', '-q', '-m', 'x']):
            git(str(w), *c)
        was = cs.source_key(str(w))
        (w / 'AGENTS.md').write_text('b', encoding='utf-8')
        assert was and (cs.source_key(str(w)) != was) == kit, name


def test_the_main_build_stamp_is_no_key_file(tmp_path, monkeypatch):
    """A *.key file counts as a private key: the guard refused reads by name beside it. An old stamp keeps its content under the new name."""
    from crafty.lib import check_stamps as cs
    monkeypatch.setattr(cs, 'source_key', lambda *a: 'k')
    monkeypatch.setattr(cs, 'main_mark', lambda d: 'm')
    monkeypatch.delenv('JAVA_HOME', raising=False)
    (tmp_path / 'target/classes').mkdir(parents=True)
    (tmp_path / 'pom.xml').write_text('<project/>', encoding='utf-8')
    (tmp_path / 'target/kit-main.key').write_text('k\nm\n', encoding='utf-8')
    assert cs.main_skip(str(tmp_path), 'mvn test') == '-Dmaven.main.skip=true'
    assert [x.name for x in (tmp_path / 'target').glob('kit-main.*')] == ['kit-main.stamp']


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


@pytest.mark.real
def test_java_inc_a_run_stopped_after_its_compile_is_the_baseline(tmp_path, monkeypatch):
    """A killed test run used to force a clean compile next time; a doubt still does."""
    w = str(tmp_path)
    at = lambda f: osp.join(w, *f.split('/'))

    def put(f, body='', old=False):
        os.makedirs(osp.dirname(at(f)), exist_ok=True)
        open(at(f), 'w', encoding='utf-8').write(body)
        if old:
            os.utime(at(f), (1000, 1000))
    for f, body in (('.gitignore', 'target/'), ('pom.xml', '<project/>'), ('src/main/java/A.java', 'class A {}'), ('src/main/java/B.java', 'class B {}')):
        put(f, body, old=True)
    for c in (['init', '-q'], ['add', '-A'], ['commit', '-q', '-m', 'x']):
        git(w, *c)
    head = subprocess.run(['git', '-C', w, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    o = {'fullEvery': 9, 'alwaysWith': '', 'maxFiles': 99}

    def stopped(report=True, edit=()):
        shutil.rmtree(at('target'), ignore_errors=True)
        for f in ('pom.xml', 'src/main/java/A.java'):
            os.utime(at(f), (1000, 1000))   # an earlier case's edit is no edit of this run
        ct.reset_java_inc_status(w, tests=True)
        put('target/javainc-full.pending', json.dumps(ct.java_inc_pending_record(w, w, head, '')))
        for f in ('A', 'B'):
            put(f'target/classes/{f}.class')
        if report:
            put('target/surefire-reports/TEST-a.xml')
            os.utime(at('target/surefire-reports/TEST-a.xml'), (time.time() + 2,) * 2)   # a real run writes it later; file times are coarse
        for f, body in edit:
            put(f, body)
        return ct.java_inc_plan(w, w, 'mvn test', o, None, '', with_tests=True)
    assert stopped(report=False)['why'] == 'last full run unfinished'   # no sign the compile ended
    assert stopped()['why'] == 'no main source changed' and not osp.exists(at('target/javainc-full.pending'))
    assert stopped(edit=[('src/main/java/A.java', 'class A {}')])['why'] == '1 changed, 1 compiled'   # written since the start: compiled again
    assert stopped(edit=[('target/classes/Gone.class', '')])['why'] == 'last full run unfinished'   # a class of no source
    assert stopped(edit=[('pom.xml', '<project/>')])['why'] == 'last full run unfinished'
    # a generated class resumes only with its own generated source
    for pkg, ok in (('q', False), ('p', True)):
        assert stopped(edit=[('target/classes/p/Gen.class', ''), (f'target/generated-sources/annotations/{pkg}/Gen.java', '')])['why'] == ('no main source changed' if ok else 'last full run unfinished'), pkg
    put('target/javainc-full.pending', json.dumps(ct.java_inc_pending_record(w, w, head, '')))
    put('target/surefire-reports/TEST-a.xml')
    os.utime(at('target/surefire-reports/TEST-a.xml'), (time.time() + 2,) * 2)
    with monkeypatch.context() as no_git:
        real = ct.run_exe
        no_git.setattr(ct, 'run_exe', lambda x, a, *r, **k: NS(code=128, out='', err='index.lock') if {'ls-files', 'diff', 'grep'} & set(a) else real(x, a, *r, **k))
        assert ct.java_inc_resume(w, w) is None   # git failed: unknown is not "nothing edited"
        assert ct.java_inc_pending_record(w, w, head, '') == {}
        os.remove(at('target/javainc-full.pending'))
        put('target/classes/A.class')
        p = ct.java_inc_plan(w, w, 'mvn test', o, {'sha': head, 'sums': {}}, '', with_tests=True)
        assert p['mode'] == 'full' and p['why'] == 'git diff: index.lock'
        from crafty.lib import check_stamps
        from envy.lib import shared_builds as sb   # what a build compiled is unknown: no baseline is kept, here and in the env lane
        put('target/kit-javainc.json', '{"sha": "old"}')
        check_stamps.save_java_inc({'wt': w, 'dir': w, 'file': at('target/kit-javainc.json'), 'mode': 'full', 'head': head, 'deps': ''}, 0, '', True)
        assert not osp.exists(at('target/kit-javainc.json'))
        lane = {'javaInc': {'api': {'sha': 'old'}}}
        no_git.setattr(sb.state, 'update_state', lambda e, ch: ch(lane))
        sb.step_java_inc('a', {'name': 'api'}, {'dir': w, 'wt': w, 'src': 'src/main/java', 'mode': 'full', 'phase': 1, 'head': head}, 0, '')
        assert lane == {'javaInc': {'api': {}}}
    put('target/javainc-full.pending', json.dumps(ct.java_inc_pending_record(w, w, head, '')))
    for f in ('A', 'B'):
        put(f'target/classes/{f}.class')
    assert ct.java_inc_resume(w, w)
    from crafty.lib import check_stamps as cs
    monkeypatch.setattr(cs, 'java_inc_conf', lambda d, ck=None: {'fullEvery': 9})
    monkeypatch.setattr(cs, 'java_inc_deps', lambda d: '')
    ck = {}
    def cut(d):
        raise KeyboardInterrupt
    put('target/kit-javainc.json', json.dumps(ct.java_inc_pending_record(w, w, head, '')))   # an older good baseline
    with monkeypatch.context() as stop:
        stop.setattr(cs, 'java_inc_deps', cut)
        with pytest.raises(KeyboardInterrupt):
            cs.java_inc_check(w, 'mvn test', force=True, ck={})
    cs.java_inc_check(w, 'mvn test', ck=ck)
    assert ck['state']['java_inc']['why'] == 'last full run unfinished'   # a -Force stopped before its clean
    cs.java_inc_check(w, 'mvn test', force=True, ck=ck)   # a full run marks what it started from
    assert ck['state']['java_inc']['mode'] == 'full'   # -Force compiles clean, though the run before it could have resumed
    mark = json.loads(open(at('target/javainc-full.pending'), encoding='utf-8').read())
    assert mark['sha'] == head and mark['at']
    put('target/javainc-full.pending')   # an env build's empty mark
    assert ct.java_inc_plan(w, w, 'mvn test', o, None, '', with_tests=True)['why'] == 'last full run unfinished'


@pytest.mark.real
def test_tests_ran_needs_a_fresh_report_of_the_module_or_one_below(tmp_path):
    """-Dtest=<no such class> passes in Maven with no report written: no test ran."""
    rep = tmp_path / 'core' / 'target' / 'surefire-reports'
    rep.mkdir(parents=True)
    (tmp_path / 'pom.xml').write_text('<project><modules><module>core</module></modules></project>', encoding='utf-8')
    assert not ct.tests_ran(str(tmp_path), 0)
    (rep / 'TEST-a.xml').write_text('x', encoding='utf-8')
    os.utime(rep / 'TEST-a.xml', (1000, 1000))
    assert ct.tests_ran(str(tmp_path), 999) and not ct.tests_ran(str(tmp_path), 1001)
    (rep / 'TEST-p.q.AuthTest$Inner.xml').write_text('x', encoding='utf-8')
    names = ['AuthTest', 'p.q.AuthTest#one', 'Missing*', 'GoneTest']
    assert ct.classes_not_run(str(tmp_path), 0, names) == ['GoneTest']   # every named class needs its own report
    (rep / 'TEST-TestSuite.xml').write_text('<testcase classname="p.SuiteTest"/>', encoding='utf-8')
    assert ct.classes_not_run(str(tmp_path), 0, ['SuiteTest']) == []
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    for n, text in (('BaseTest', 'public abstract class BaseTest {}'), ('BugTest', '@Tag("open-bug") class BugTest {}'), ('PlainTest', 'class PlainTest {}'),
                    ('MixedTest', 'class MixedTest { @Tag("open-bug") @Test void a() {} @Test void b() {} }  // not an abstract class MixedTest'),
                    ('TaggedTest', '@Tag("open-bug") class TaggedTest { @Test void a() {} @Test void b() {} }'),
                    ('EachTest', 'class EachTest { @Tag("open-bug") @Test void a() {} @Tag("open-bug") @Test void b() {} }')):
        (tmp_path / f'{n}.java').write_text(text, encoding='utf-8')
    cmd = 'mvn test -DexcludedGroups=open-bug'
    assert [ct.skipped_by_design(str(tmp_path), n, cmd) for n in ('p.BaseTest', 'BugTest', 'PlainTest', 'NoTest', 'MixedTest', 'TaggedTest', 'EachTest')] == [True, True, False, False, False, True, True]


def test_reactor_between_keeps_a_changed_module_whatever_its_slashes():
    """A module named by a layer's changed files (backslash dir) still joins the reactor beside the walk's mixed-slash dir."""
    need = {'core': {'dir': osp.join('wt', 'common/core'), 'deps': []}, 'api': {'dir': osp.join('wt', 'api'), 'deps': ['g|core']}}
    assert sorted(ct.reactor_between(need, {'core': {'dir': osp.join('wt', 'common', 'core')}})) == ['api', 'core']
