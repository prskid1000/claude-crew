"""deploy merge (bossy/lib/deploy_merge.py): the MR title on every path; a resumed, resolved worktree opens its deploy MR (2026-12-04:
lib/deploy_merge.py crashed on the unset template there and the MR was opened by hand). Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-merge. Exit codes: pytest's (0 pass, 1 a test failed).
Folder bossy_tests: a kitlib/tests/bossy folder shadows the skills/bossy package under --import-mode=importlib."""
import pytest

from _kit.proc import ExeResult

pytestmark = pytest.mark.bossy


def _ctx(**kw):
    c = dict(repo='/repo', rc={'name': 'web', 'ci': {'mrPipelines': False}}, dep={'target': 'staging', 'branch': 'staging'}, from_='main',
             to='staging', src='origin/main', pin='', env_name='staging', env_slug='staging', bp='deploy/', dmm='merge',
             dmm_text='a merge commit, squash off', ha={'repo': 'g/web', 'type': 'gitlab'}, mr=True, mrs=[], decision='', check='',
             history=300, prose_ok='', wait_minutes=0)
    c.update(kw)
    return c


def test_title_without_template(kit_env):
    from bossy.lib import deploy_merge as dm
    assert dm.mr_title({}, 'main', 'staging', 'staging') == 'chore(deploy): main into staging (staging)'
    assert dm.mr_title({'commitTemplate': 'merge {from} into {to}'}, 'main', 'prod', 'live') == 'main into prod (live)'


def test_prose_ok_is_its_own_flag(kit_env):
    from bossy.lib import deploy_merge as dm
    a = dm.commit_args('/wt', 'chore(deploy): merge main into staging', 'long deploy body')
    assert a[a.index('-Message') + 1] == 'chore(deploy): merge main into staging'
    assert a[a.index('-ProseOk') + 1] == 'long deploy body'
    assert '-ProseOk' not in dm.commit_args('/wt', 'x')


def test_resume_opens_the_mr(kit_env, monkeypatch, capsys):
    from bossy.lib import deploy_merge as dm, util
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append((verb, dict(a or {})))
        return {'mr.create': {'iid': 7045, 'web_url': 'https://h/g/web/-/merge_requests/7045'}, 'mr.get': {'state': 'merged'}}.get(verb)
    monkeypatch.setattr(dm, 'deploy_resolved', lambda *a: '/wt')
    monkeypatch.setattr(util, 'git', lambda *a, **k: ExeResult(0, '3', ''))
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    assert dm._branch(_ctx()) == 0
    made = [a for v, a in calls if v == 'mr.create']
    assert made and made[0]['title'] == 'chore(deploy): main into staging (staging)' and made[0]['source'] == 'deploy/staging'
    out = capsys.readouterr().out
    assert 'resumed' in out and 'deploy MR: https://h/g/web/-/merge_requests/7045' in out


def test_merge_reuses_its_clean_worktree(kit_env, monkeypatch, tmp_path):
    """An earlier merge's clean worktree on the deploy branch is reset, never checked out anew (0.6 GB a deploy, 2026-12-08); dirty or own commits: not reused."""
    from bossy.lib import deploy_merge as dm, util
    seen, state = [], {'status': '', 'own': '0'}

    def git(*a, cwd=None, **k):
        seen.append(a)
        out = {'worktree': f'worktree {tmp_path}\nbranch refs/heads/deploy/staging', 'status': state['status'], 'rev-list': state['own']}.get(a[0], '')
        return ExeResult(0, out, '')
    monkeypatch.setattr(util, 'git', git)
    monkeypatch.setattr(util, 'kit_cmd', lambda *a, **k: seen.append(('kit_cmd',) + tuple(a[1])) or ExeResult(0, '', ''))
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == str(tmp_path)
    assert dm._branch(_ctx(mr=False)) == 0   # ahead 0: nothing to merge, the worktree stays
    assert not [x for x in seen if x[0] == 'kit_cmd'] and ('reset', '-q', '--hard', 'origin/staging') in seen
    state['status'] = ' M a.py'
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == ''
    state.update(status='', own='2')
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == ''


def test_pushed_merge_is_reused_not_refused(kit_env, monkeypatch, tmp_path):
    """A squash-merged deploy (its commit on origin/<br>, not in origin/<to>) is reset, never REFUSED; an unpushed resolution still is (revy F1)."""
    from bossy.lib import deploy_merge as dm, util
    pushed = {'v': '0'}

    def git(*a, cwd=None, **k):
        if a[0] == 'merge-base':
            return ExeResult(1, '', '')
        out = {'worktree': f'worktree {tmp_path}\nbranch refs/heads/deploy/staging', 'rev-list': pushed['v'] if 'origin/deploy/staging..HEAD' in a else '1'}.get(a[0], '')
        return ExeResult(0, out, '')
    monkeypatch.setattr(util, 'git', git)
    assert dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging') == ''
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == str(tmp_path)
    pushed['v'] = '1'
    assert dm.deploy_resolved('/repo', 'deploy/staging', 'origin/main', 'staging').startswith('REFUSED')
    assert dm.deploy_reusable('/repo', 'deploy/staging', 'staging') == ''


def test_schedule_manual_target_gates_nothing(kit_env, kit_conf, capsys):
    """deploy schedule: a target only a person deploys (awsStack, no template) is left out on a MANUAL line and never gates its consumer."""
    import json
    from bossy.lib import deploy_schedule as ds
    kit_conf({'repos': [{'name': 'svc', 'role': 'producer', 'deploys': [{'target': 'env-a', 'awsStack': 'stack-a'}]},
                        {'name': 'web', 'role': 'consumer', 'deploys': [{'target': 'env-a', 'branch': 'stage'}]}]})
    ds.schedule(['env-a'], [], [], [], [], '', '', json_=True)
    doc = json.loads(capsys.readouterr().out)
    assert [(i['name'], i['gates']) for i in doc['items']] == [('web', [])] and [(x['name'], x['manual']) for x in doc['leftOut']] == [('svc', True)]
    assert ds.manual_why({'target': 'env-a', 'awsStack': 'stack-a', 'template': 'stack.yml'}) == ''


def test_plan_lists_riding_mrs_tracked_or_not(kit_env, monkeypatch):
    """deploy plan riding (opsy 2026-12-09): every MR of the first-parent log between the deploy branch and the pin, tracked or not."""
    from bossy.lib import deploys, util
    seen = []
    log = ('\x1eMerge branch \'fix-totals\' into \'main\'\n\nfix: totals (#34)\n\nCloses #34\n\nSee merge request grp/svc!12\n'
           '\x1eFix the totals (#78)\n\n\x1eMerge pull request #56 from x/y\n\x1ePlain commit\n')
    monkeypatch.setattr(util, 'git', lambda *a, cwd=None, **k: seen.append(a) or ExeResult(0, log, ''))
    got = deploys.riding_mrs('svc', '/co', 'stage', 'abc123', {'svc!12'})   # GitLab: '(#N)' is an issue, never an MR
    assert [(x['mr'], x['tracked']) for x in got] == [('svc!12', True)]
    assert seen[0][:2] == ('log', '--first-parent') and seen[0][-1] == 'origin/stage..abc123'
    got = deploys.riding_mrs('svc', '/co', 'stage', 'abc123', set(), github=True)
    assert [x['mr'] for x in got] == ['svc!12', 'svc!78', 'svc!56']


def test_config_refusals_exit_1(kit_env, kit_conf, capsys, tmp_path):
    """A config or state refusal prints REFUSED <verb> and exits 1 (2 = usage only): deploy merge without a deploys[].branch, a schedule with nothing to deploy."""
    from bossy.lib import deploy_merge as dm, deploy_schedule as ds
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'env-a', 'awsStack': 'stack-a'}]}]})
    assert dm.deploy_merge(repo=str(tmp_path), to='env-a') == 1 and capsys.readouterr().out.startswith('REFUSED deploy merge: deploys[] target env-a has no branch')
    assert ds.schedule(['env-a'], [], [], [], [], '', '') == 1 and 'REFUSED deploy schedule: nothing for an agent' in capsys.readouterr().out
    assert ds.schedule(['env-a'], [], [], [], [], '', 'dec-nope') == 1 and 'REFUSED deploy schedule: decision dec-nope not found' in capsys.readouterr().out


def test_watch_skip_lifts_the_gate(kit_env, capsys):
    """deploy watch -Finished <name>=skipped -Note <why>: its consumer starts; recorded as skipped, never success."""
    import json, os.path as osp
    from _kit import jsonio, paths
    from bossy.lib import deploy_schedule as ds
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-a.json')
    item = {'target': 'env-a', 'kind': 'ci-job', 'branch': 'stage', 'checkout': '', 'mrs': [], 'status': 'pending', 'gates': []}
    jsonio.write_atomic(f, json.dumps({'envs': ['env-a'], 'decision': '', 'pin': '', 'maxParallel': 0, 'items': [
        {**item, 'name': 'svc', 'repo': 'svc', 'kind': 'awsStack', 'branch': ''}, {**item, 'name': 'web', 'repo': 'web', 'gates': [{'on': 'svc', 'kind': 'live', 'lead': None}]}]}))
    assert ds.watch(['env-a'], [], ['svc=skipped'], 0) == 2
    ds.watch(['env-a'], [], ['svc=skipped'], 0, note='no change since the last deploy')
    assert 'START web -> env-a' in capsys.readouterr().out
    assert [i['status'] for i in jsonio.read_json(f)['items']] == ['skipped', 'pending']


def test_ssh_deploy_run_times_itself(kit_env, monkeypatch):
    """deploy run (ssh, no CI run): the schedule item takes the run's own clock; a hand -Finished is no timing sample."""
    import json, os.path as osp
    from _kit import jsonio, log, paths
    from bossy.lib import deploy_schedule as ds
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-s.json')
    it = {'target': 'env-s', 'kind': 'ssh', 'branch': 'staging/x', 'checkout': '', 'mrs': [], 'gates': [], 'status': 'running', 'startedAt': '2026-11-27T10:00:00+05:30'}
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'py', 'repo': 'py'}, {**it, 'name': 'mc', 'repo': 'mc'}]}))
    ds.mark_run('env-s', 'py', '2026-12-02T18:00:00+05:30', True)
    got = []
    monkeypatch.setattr(log, 'write_log', lambda n, e, o: got.append(o))
    ds.watch(['env-s'], [], ['mc=success'], 0)
    assert [(o['repo'], o['measured']) for o in got] == [('py', True), ('mc', False)]
    assert [i['status'] for i in jsonio.read_json(f)['items']] == ['success', 'success']
    rows = [{'event': 'timing', 'repo': 'py', 'target': 'env-s', 'status': 'success', 'sha': str(n), 'totalMin': t, **m} for n, (t, m) in enumerate(
        [(3.2, {'measured': True}), (7679.4, {}), (22.7, {'measured': False})])]
    monkeypatch.setattr(log, 'read_log', lambda names, since: rows)
    assert [h['total'] for h in ds.history('py', {'target': 'env-s', 'kind': 'ssh'})] == [3.2]   # unflagged old ssh samples dropped


def test_wait_backoff_takes_a_datetime_end(monkeypatch):
    """deploy watch passed a datetime end: 'datetime minus float' (process_gates.wait_backoff); both forms sleep bounded."""
    import datetime, time
    from crafty.lib import process_gates as pg
    slept = []
    monkeypatch.setattr(time, 'sleep', slept.append)
    monkeypatch.setattr(pg.params, 'num', lambda k, *a, **kw: 300)
    end = time.time() + 5
    pg.wait_backoff({}, 'a', 30, datetime.datetime.fromtimestamp(end))
    pg.wait_backoff({}, 'a', 30, end)
    assert len(slept) == 2 and all(1 <= s <= 6 for s in slept)


def test_merge_waits_until_mergeable(kit_env, monkeypatch, capsys):
    """A fresh deploy MR is merged only once the host has computed mergeability; merging first printed FAILED (2026-11-13)."""
    from bossy.lib import deploy_merge as dm
    from crafty.lib import process_gates as pg
    reads, calls = iter(['checking', 'unchecked', 'mergeable']), []

    def invoke(verb, a=None, no_memo=False):
        calls.append(verb)
        if verb == 'mr.merge':
            return {'state': 'merged', 'merge_commit_sha': 'abcdef12'} if calls.count('mr.get') == 3 else {'state': 'opened'}
        return {'state': 'opened', 'sha': 's', 'detailed_merge_status': next(reads)}
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(pg, 'wait_backoff', lambda *a: None)
    assert dm._merge_on_green(_ctx(wait_minutes=1), 7, 'u', {}, 0) == 0
    assert calls == ['mr.get'] * 3 + ['mr.merge'] and 'merged deploy MR u' in capsys.readouterr().out


def test_manual_pipeline_stops_without_a_mergeability_wait(kit_env, monkeypatch, capsys):
    from bossy.lib import deploy_merge as dm
    calls = []

    def invoke(verb, a=None, no_memo=False):
        calls.append(verb)
        return {'state': 'opened', 'sha': 's', 'detailed_merge_status': 'checking', 'head_pipeline': {'status': 'manual'}}
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    assert dm._merge_on_green(_ctx(wait_minutes=1, rc={'name': 'web', 'ci': {}}), 7, 'u', {}, 0) == 1
    assert calls == ['mr.get'] and 'pipeline manual: not merged' in capsys.readouterr().out


def test_intest_skip_names_the_track_blocker():
    from bossy.lib.deploys import track_blocker
    trk = {'tasks': {'A': {'mrs': ['w!1'], 'holdPromotion': 'deferred G1'}, 'B': {'mrs': []}, 'C': {'mrs': ['w!2', 'j!3']},
                     'D': {'mrs': ['w!4'], 'routes': [{'to': 'run-x'}], 'routedMrs': []}}}
    assert 'promotion held: deferred G1' in track_blocker('A', trk) and 'no MRs tracked' in track_blocker('B', trk)
    assert 'open MR(s): w!2, j!3' in track_blocker('C', trk) and 'routed to run-x, no fix MR yet' in track_blocker('D', trk)
    assert 'not tracked' in track_blocker('Z', trk)


def test_track_refs_and_dangling_routes(kit_env, monkeypatch, tmp_path):
    from _kit import tracker
    from bossy.lib import track
    assert not track.MR_REF.fullmatch(track.norm_ref('https://gitlab.example/-/project/1234/merge_requests/71'))   # refused on add, BADREF on run
    assert track.MR_REF.fullmatch(track.norm_ref('https://gitlab.example/g/shop-web/-/merge_requests/71'))
    (tmp_path / 'run-live.json').write_text('{}', encoding='utf-8')
    err = {'run-old': '404 Not Found', 'run-ended-b': 'ClickUp API error (HTTP 401): {"err":"Team not authorized"}', 'T2': 'timed out'}
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'name': 'x'} if i == 'T1' else (_ for _ in ()).throw(RuntimeError(err[i])))
    w = str(tmp_path)
    assert track.route_target_live(w, {'to': 'run-live', 'kind': 'run'}) and not track.route_target_live(w, {'to': 'run-gone', 'kind': 'run'})
    assert track.route_target_live(w, {'to': 'T1', 'kind': 'task'}) and not track.route_target_live(w, {'to': 'run-ended-b', 'kind': 'task'})
    assert not track.route_target_live(w, {'to': 'run-old', 'kind': 'task'}) and track.route_target_live(w, {'to': 'T2', 'kind': 'task'})   # network: not gone


def test_merge_commit_prose_passes():
    """kitbag.py prose: a long git merge subject (kind merge-commit) and the rendered conflict commit (kind commit) both pass."""
    import os.path as osp, subprocess, sys
    kb = [sys.executable, '-X', 'utf8', osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib', 'bossy', 'kitbag.py')]
    run = lambda a, s: subprocess.run(kb + a, input=s, capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert run(['prose', '--kind', 'merge-commit', '-'], "Merge branch 'feature/long-branch-name-for-testing' into deploy/staging-longer-name").returncode == 0
    body = run(['doc', 'render', 'merge-commit', '--set', 'from=master', '--set', 'to=rm-staging-mobile-support-example-org-2', '--set', 'conflicts=true'], None)
    r = run(['prose', '--kind', 'commit', '-'], body.stdout)
    assert body.returncode == 0 and r.returncode == 0, r.stdout + r.stderr
