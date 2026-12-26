"""pipes (crafty/lib/pipes.py): -Repo -Branch reads the branch's newest pipeline and names its failed job; -Branch alone = usage.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area pipes. Exit codes: pytest's (0 pass, 1 a test failed)."""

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
