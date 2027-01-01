"""pipes (crafty/lib/pipes.py): -Repo -Branch reads the branch's newest pipeline and names its failed job; -Branch alone = usage.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area pipes. Exit codes: pytest's (0 pass, 1 a test failed)."""

import os

import pytest

from helpers import _patch_all, kitfn


# ---- pipes -Repo -Branch reads the branch's newest pipeline and names its failed job; -Branch alone = usage
@pytest.mark.smoke
@pytest.mark.real
def test_pipes_branch_names_newest_failed_job(kit_env, monkeypatch, capsys, run):
    """pipes -Repo -Branch reads the branch's newest pipeline and names its failed job; -Branch alone prints usage."""
    from _kit import host as khost
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append(f"CALL {verb} {a.get('repo')} {a.get('ref') or ''}".strip())
        return {'ci.runs': [{'id': 6, 'sha': 'aaa111', 'state': 'success'}, {'id': 7, 'sha': 'bbb222', 'state': 'failed'}],
                'ci.jobs': [{'id': 9, 'name': 'deploy-stg', 'status': 'failed'}], 'ci.log': 'ok\nERROR: rollout timed out'}.get(verb)
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    monkeypatch.setattr(khost, 'host_project', lambda repo, raw=False: repo, raising=False)
    pipes = kitfn('crafty.lib.pipes', 'pipes')
    assert pipes(repo='shop', branch='staging', sha='bbb', max_minutes=1) == 1   # a red pipeline: exit 1 (0 green, 4 still running)
    assert pipes(repo='shop', branch='staging', sha='bbb', max_minutes=1, findings=True) == 0
    pb = capsys.readouterr().out
    pu = run('crafty', 'pipes', '-Branch', 'staging')
    assert '"done":true' in pb and '"mr":"branch:shop@staging","status":"failed","job":"deploy-stg","reason":"","infra":false,"error":"ERROR: rollout timed out"' in pb
    assert 'CALL ci.runs shop staging' in calls and '-Branch needs -Repo' in pu.stdout + pu.stderr
    assert '"findings":[{"mr":"branch:shop@staging","file":"CI job deploy-stg","severity":"blocking","problem":"The MR pipeline failed in job deploy-stg:\\nERROR: rollout timed out"' in pb
    quota = {'ci.runs': [{'id': 7, 'sha': 'bbb222', 'state': 'failed'}], 'ci.log': '',   # a CI quota stop: no log, its failure_reason only
             'ci.jobs': [{'id': 9, 'name': 'unit', 'status': 'failed', 'failure_reason': 'ci_quota_exceeded', 'reason': 'infra'}]}
    _patch_all(monkeypatch, khost, 'invoke', lambda verb, a=None, no_memo=False: quota.get(verb))
    pipes(repo='shop', branch='staging', sha='bbb', max_minutes=1, findings=True)
    assert 'INFRA ci_quota_exceeded: no code fault. The MR pipeline failed in job unit:\\nfailure_reason ci_quota_exceeded' in capsys.readouterr().out
    import importlib
    state = importlib.import_module('crafty.lib.pipes').pipe_state
    for hp, want in ((None, 'no-ci'), ({'id': None, 'status': 'unknown'}, 'unknown')):   # a CI that could not be read is not "no CI"
        _patch_all(monkeypatch, khost, 'invoke', lambda verb, a=None, no_memo=False: {'state': 'opened', 'head_pipeline': hp} if verb == 'mr.get' else False)
        assert state('https://github.com/o/r/pull/7', mr_ci=['r'])['status'] == ('unknown' if hp else 'no-pipeline')   # ci.mrPipelines true: an external CI that has not reported
        assert state('https://github.com/o/r/pull/7')['status'] == want and state('https://github.com/o/r/pull/7', '', False, ['r'])['status'] == 'no-ci'
    _patch_all(monkeypatch, khost, 'invoke', lambda verb, a=None, no_memo=False: {'state': 'opened'} if verb == 'mr.get' else False)
    for on, code in ((True, 4), (False, 0)):   # the config's word reaches the verb's exit code
        monkeypatch.setattr(importlib.import_module('crafty.lib.pipes').config, 'value', lambda k, d=None, *a: [{'name': 'r', 'ci': {'mrPipelines': on}}] if k == 'repos' else d)
        assert pipes(mrs=['https://github.com/o/r/pull/7'], max_minutes=-1) == code
    run_ = {'id': 7, 'sha': 'bbb222', 'state': 'failed'}
    monkeypatch.setattr(importlib.import_module('crafty.lib.pipes').config, 'value', lambda k, d=None, *a: [{'name': 'shop', 'deploys': [{'branch': 'staging', 'job': 'deploy*'}]}] if k == 'repos' else d)
    for runs, down, want in ((None, False, 'unknown'), ([], False, 'no-pipeline'), ([run_], True, 'unknown'), ([run_], False, 'failed')):   # a lost list is not "none"; a CI without a job list: its pipeline
        _patch_all(monkeypatch, khost, 'invoke', lambda verb, a=None, no_memo=False: runs if verb == 'ci.runs' else khost._fail('x', down))
        assert state('branch:shop@staging')['status'] == want, (runs, down)
    monkeypatch.setattr(importlib.import_module('crafty.lib.pipes'), 'pipe_state', lambda u, *a: {'mr': u, 'status': 'failed' if u == 'u1' else 'running'})
    assert pipes(mrs=['u1', 'u2'], until_merged=True, max_minutes=1) == 1   # red beats one still running: no "run it again"
    monkeypatch.setattr(khost, 'invoke', lambda verb, a=None, no_memo=False: f"u{a['n']}" if verb == 'mr.url' else None)
    assert '\'nope\' is no pipes argument' in (lambda r: r.stdout + r.stderr)(run('crafty', 'pipes', 'nope'))
    assert pipes('wait', mrs=['shop:1'], until_merged=True, max_minutes=1) == 1   # `pipes wait`; <repo>:<iid> is <repo>!<iid>: u1 is red


def test_only_a_unit_test_job_is_started_by_the_kit():
    from crafty.lib.pipes import startable
    row = {'deploys': [{'job': 'unit-test-ship'}]}
    assert all(startable(row, j) for j in ('unit-test-api', 'unit-test-shop-mr', 'unit_tests'))
    assert not any(startable(row, j) for j in ('deploy-shop', 'unit-test-deploy', 'release-unit', 'e2e', 'test-shop', 'build-community', 'unit-test-ship', 'migrate',
                                              'unit-migrate-prod', 'unit-seed-staging', 'unit-promote', 'unit-destroy', 'business-unit-sync'))
    from crafty.lib.pipes import required_jobs
    asked = []
    ask = lambda verb, **a: asked.append(verb) or ([{'name': 'e2e', 'status': 'manual', 'id': 1}] if verb == 'ci.jobs' else {'changes': []})
    got = required_jobs({'ci': {'requiredJobs': [{'job': 'e2e'}]}}, {'head_pipeline': {'id': 5}}, ask)
    assert got == [{'job': 'e2e', 'status': 'manual'}] and 'ci.play' not in asked


def test_a_required_job_nobody_started_is_no_green(kit_env, monkeypatch, capsys):
    """repos[].ci.requiredJobs: an MR into the main line whose diff touches the paths needs that job green; a manual one is started; a green
    pipeline without it reads running, manual (it cannot be started) or failed; other paths and other targets need nothing."""
    from _kit import host as khost
    from crafty.lib import pipes as P
    row = {'name': 'shop', 'target': 'main', 'ci': {'requiredJobs': [{'job': 'unit-test-api', 'paths': ['api/**']}]}}
    monkeypatch.setattr(P.config, 'value', lambda k, d=None, *a: [row] if k == 'repos' else d)
    w = {'job': 'manual', 'play': {'id': 9}, 'files': ['api/A.java'], 'target': 'main', 'pipe': 'success', 'more': {}}
    played = []

    def invoke(verb, a=None, no_memo=False):
        if verb == 'ci.play':
            played.append(a['id'])
        return {'mr.get': {'iid': 7, 'state': 'opened', 'target_branch': w['target'], 'head_pipeline': {'id': 5, 'status': w['pipe']}},
                'mr.changes': {'changes': [{'new_path': f, 'old_path': f} for f in w['files']], **w['more']},
                'ci.jobs': [{'id': 9, 'name': 'unit-test-api', 'status': w['job']}, {'id': 8, 'name': 'build', 'status': 'success'}] if w['job'] else [{'id': 8, 'name': 'build', 'status': 'success'}],
                'ci.play': w['play'], 'ci.log': 'x\nERROR: AddTest failed'}.get(verb)
    _patch_all(monkeypatch, khost, 'invoke', invoke)

    def state(**k):
        w.update({'job': 'manual', 'play': {'id': 9}, 'files': ['api/A.java'], 'target': 'main', 'pipe': 'success', 'more': {}, **k})
        played.clear()
        return P.pipe_state('https://gitlab.com/g/shop/-/merge_requests/7')
    o = state()
    assert (o['status'], o['required'], played) == ('running', ['unit-test-api pending'], [9])
    assert (state(play=None)['status'], played) == ('manual', [9])   # the host refused the start: a person's turn
    url = 'https://gitlab.com/g/shop/-/merge_requests/7'
    capsys.readouterr()
    assert P.pipes(mrs=[url], max_minutes=1) == 1 and P.pipes(mrs=[url], max_minutes=1, findings=True) == 0   # not green: exit 1, a finding for the fix round
    assert '"file":"CI job unit-test-api manual","severity":"blocking"' in capsys.readouterr().out
    from _kit import stops

    def stopped(verb, a=None, no_memo=False):
        if verb == 'ci.play':
            raise stops.Stopped('the owner stopped it')
        return invoke(verb, a, no_memo)
    _patch_all(monkeypatch, khost, 'invoke', stopped)
    assert state()['required'] == ['unit-test-api manual'] and 'not started: the owner stopped it' in capsys.readouterr().err   # the sweep goes on
    _patch_all(monkeypatch, khost, 'invoke', invoke)
    assert state(job='')['status'] == 'manual' and state(job='')['required'] == ['unit-test-api missing'] and not played
    assert state(pipe='skipped', job='')['status'] == 'manual'
    red = state(job='failed')
    assert (red['status'], red['job']) == ('failed', 'unit-test-api') and 'AddTest failed' in red['error']
    assert state(job='success') == {'mr': 'https://gitlab.com/g/shop/-/merge_requests/7', 'status': 'success'}
    for k in ({'files': ['web/a.ts']}, {'target': 'staging'}, {'pipe': 'failed'}):
        assert 'required' not in state(**k) and not played, k
    assert state(files=['web/a.ts'], more={'overflow': True})['required'] == ['unit-test-api pending']   # a cut diff proves nothing


# ---- local proof: a passed build + test of the head's tree stands in for the MR pipeline
@pytest.mark.real
def test_local_proof_is_by_tree(kit_env, tmp_path, monkeypatch):
    """A record made on the working tree counts for the commit of the same content, and for no other commit."""
    import subprocess
    tmp_path = tmp_path / 'repo'   # kit_env keeps its state under tmp_path
    tmp_path.mkdir()
    from crafty.lib.pipes import proof_missing, record_proof, work_tree
    git = lambda *a: subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True, text=True).stdout.strip()
    git('init', '-q')
    (tmp_path / 'a.py').write_text('1')
    git('add', '-A'), git('commit', '-qm', 'one')
    (tmp_path / 'a.py').write_text('2')
    (tmp_path / 'new.py').write_text('n')
    tree = work_tree(str(tmp_path))
    record_proof(str(tmp_path), tree, 'test', True)
    assert git('status', '--porcelain').split() == ['M', 'a.py', '??', 'new.py']   # the checkout's index is untouched
    git('add', '-A'), git('commit', '-qm', 'two')
    head = git('rev-parse', 'HEAD')
    assert proof_missing(str(tmp_path), head) == ['build']
    record_proof(str(tmp_path), tree, 'compile', True)
    assert proof_missing(str(tmp_path), head) == []
    assert proof_missing(str(tmp_path), git('rev-parse', 'HEAD~1')) == ['build', 'targeted tests']
    # one module's pass clears no other one; a record of a folder above counts
    from crafty.lib.pipes import changed_modules
    for m in ('api', 'web'):
        (tmp_path / m / 'src').mkdir(parents=True)
        (tmp_path / m / 'requirements.txt').write_text('x')
        (tmp_path / m / 'src/a.py').write_text('1')
    (tmp_path / 'requirements.txt').write_text('x')
    git('add', '-A'), git('commit', '-qm', 'modules')
    head, tree = git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')
    assert changed_modules(str(tmp_path), ['api/src/a.py', 'web/gone/b.py', 'web/README.md']) == ['api', 'web'] and changed_modules(str(tmp_path), ['notes.txt', 'api/README.md']) == ['.']
    record_proof(str(tmp_path / 'api'), tree, 'compile', True)
    record_proof(str(tmp_path / 'web'), tree, 'test', True)
    lacks = lambda *m: proof_missing(str(tmp_path), head, *m)
    assert (lacks('api'), lacks('web'), lacks()) == (['targeted tests'], ['build'], [])
    record_proof(str(tmp_path), tree, 'compile', True), record_proof(str(tmp_path), tree, 'test', True)
    assert lacks('api') == lacks('web') == []
    # a root of another stack ran nothing in a module; a module only the MR has is asked for from an older checkout too; no answer from git records nothing
    from _kit import proc
    git('switch', '-qc', 'more')
    (tmp_path / 'requirements.txt').unlink()
    (tmp_path / 'package.json').write_text('{"name": "x", "scripts": {"test": "jest"}}')
    (tmp_path / 'lib').mkdir()
    (tmp_path / 'lib/requirements.txt').write_text('x')
    git('add', '-A'), git('commit', '-qm', 'lib')
    head, tree = git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')
    record_proof(str(tmp_path), tree, 'test', False)
    assert lacks('.') == [] and lacks('api') == ['build', 'targeted tests']
    git('switch', '-q', '-')
    assert changed_modules(str(tmp_path), ['api/src/a.py', 'lib/requirements.txt'], head) == ['api', 'lib'] and lacks('lib') == ['build', 'targeted tests']
    # the older checkout: folders and stacks are the commit's (a new one below a module, no stack, another stack in a folder it has)
    git('switch', '-q', 'more')
    (tmp_path / 'package.json').unlink()
    (tmp_path / 'requirements.txt').write_text('x')
    (tmp_path / 'Dockerfile').write_text('x')
    (tmp_path / 'web/package.json').write_text('{"name": "x", "scripts": {"test": "jest"}}')
    (tmp_path / 'web/requirements.txt').unlink()
    for f in ('api/pkg/c.py', 'lib/src/a.py'):
        (tmp_path / f).parent.mkdir()
        (tmp_path / f).write_text('1')
    git('add', '-A'), git('commit', '-qm', 'more')
    head, tree = git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')
    for m in ('', 'api', 'lib'):
        record_proof(str(tmp_path / m), tree, 'compile', True), record_proof(str(tmp_path / m), tree, 'test', True)
    files = ['api/pkg/c.py', 'Dockerfile', 'lib/src/a.py', 'web/package.json']
    at_head = {m: lacks(m) for m in changed_modules(str(tmp_path), files, head)}
    git('switch', '-q', '-')
    assert {m: lacks(m) for m in changed_modules(str(tmp_path), files, head)} == at_head == {'.': [], 'api': [], 'lib': [], 'web': ['build', 'targeted tests']}
    real = proc.git
    trees = []
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: trees.append(a) or real(d, *a, **k) if 'ls-tree' in a else real(d, *a, **k))
    assert changed_modules(str(tmp_path), [*files, 'api/src/a.py', 'web/src/a.py'], head) == ['.', 'api', 'lib', 'web'] and len(trees) == 1   # one listing for all folders
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: proc.ExeResult(-1, '', '') if 'ls-tree' in a else real(d, *a, **k))
    assert changed_modules(str(tmp_path), ['web/package.json'], head) == ['web'] and lacks('web') == ['build', 'targeted tests']   # a silent git clears nothing
    monkeypatch.setattr(proc, 'git', real)
    # an Android root proof: the manifest stands below the module folder
    git('switch', '-q', 'more')
    (tmp_path / 'app/src/main').mkdir(parents=True)
    for f in ('build.gradle', 'app/build.gradle', 'app/src/main/AndroidManifest.xml', 'app/src/main/A.java'):
        (tmp_path / f).write_text('')
    (tmp_path / 'requirements.txt').unlink()
    git('add', '-A'), git('commit', '-qm', 'app')
    head, tree = git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')
    record_proof(str(tmp_path), tree, 'compile', True), record_proof(str(tmp_path), tree, 'test', True)
    assert lacks('app') == []
    git('switch', '-q', '-')
    assert changed_modules(str(tmp_path), ['app/src/main/A.java'], head) == ['app'] and lacks('app') == []
    # a broken stack file ends the walk, at the head and from the older checkout
    git('switch', '-q', 'more')
    (tmp_path / 'web/.claude-stack.json').write_text('[1]')
    git('add', '-A'), git('commit', '-qm', 'broken')
    head = git('rev-parse', 'HEAD')
    assert changed_modules(str(tmp_path), ['web/a.js'], head) == []
    git('switch', '-q', '-')
    assert changed_modules(str(tmp_path), ['web/a.js'], head) == []
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: proc.ExeResult(-1, '', '') if '--show-prefix' in a else real(d, *a, **k))
    record_proof(str(tmp_path / 'api'), 'f' * 40, 'test', True)
    monkeypatch.setattr(proc, 'git', real)
    from crafty.lib import pipes
    assert not os.path.exists(pipes._proof_file('f' * 40))


def test_mr_ci_off(monkeypatch):
    from crafty.lib import pipes
    rows = [{'name': 'shop-web', 'aliases': ['web'], 'ci': {'mrPipelines': False}}, {'name': 'x', 'ci': {'mrPipelines': True}}, {'name': 'y'}]
    monkeypatch.setattr(pipes.config, 'value', lambda k, d=None: rows if k == 'repos' else d)
    assert [pipes.mr_ci_off(r) for r in ('g/shop-web', 'Web', 'g/x', 'y', 'z')] == [True, True, False, False, False]


def test_full_asked_knows_a_repo_by_name_alias_and_path(monkeypatch):
    from crafty.lib import pipes
    full = {'ci': {'fullTests': [{'dir': 'a', 'cmd': 'x'}]}}
    rows = [{'name': 'shop-web', 'aliases': ['web'], **full}, {'name': 'team/api', **full}, {'name': 'x'}]
    monkeypatch.setattr(pipes.config, 'value', lambda k, d=None: rows if k == 'repos' else d)
    assert [pipes.full_asked(r) for r in ('g/shop-web', 'Web', 'g/team/api', 'g/myweb', 'g/x')] == [True, True, True, False, False]


def test_test_count_reads_each_runner():
    from crafty.lib.pipes import test_count as count
    seen = {'Tests:       13 passed, 13 total': 13, 'Tests:       1 skipped, 1 total': 0, ' Tests  4 passed (4)': 4, '[node-spec] 963 passed, 0 failed, 0 skipped': 963,
            '53 passed in 0.19s': 53, '=== 2 skipped in 0.10s ===': 0, 'Ran 53 tests in 1.9s\n\nOK (skipped=3)': 50, 
            'BUILD SUCCESS in 3s': None, '': None,
            'Tests run: 7, Failures: 0, Errors: 0, Skipped: 0': 7, '[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 3': 0,
            'Tests run: 3, Failures: 3, Errors: 0, Skipped: 0\nBUILD SUCCESS': 0, 'No tests found, exiting with code 0': 0, 'No test files found, exiting with code 0': 0,
            'ok  \tm/a\t0.1s [no tests to run]': 0, 'No tests were found!!!': 0,
            'ok  \tm/a\t0.1s [no tests to run]\nok  \tm/b\t0.2s': None}
    assert {t: count(t) for t in seen} == seen
