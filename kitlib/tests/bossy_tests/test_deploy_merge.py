"""deploy merge (bossy/lib/deploy_merge.py): the MR title on every path; a resumed, resolved worktree opens its deploy MR. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-merge. Exit codes: pytest's (0 pass, 1 a test failed).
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
    """A resumed, resolved deploy worktree opens its deploy MR under the default title."""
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
    """An earlier merge's clean worktree on the deploy branch is reset, never checked out anew; dirty or own commits: not reused."""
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
    """A squash-merged deploy (its commit on origin/<br>, not in origin/<to>) is reset, never REFUSED; an unpushed resolution still is."""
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
    """deploy schedule: a target only a person deploys (awsStack, no template; ssh, no command or branch) is left out on a MANUAL line and never gates its consumer."""
    import json
    from bossy.lib import deploy_schedule as ds
    kit_conf({'repos': [{'name': 'svc', 'role': 'producer', 'deploys': [{'target': 'env-a', 'awsStack': 'stack-a'}]},
                        {'name': 'web', 'role': 'consumer', 'deploys': [{'target': 'env-a', 'branch': 'stage'}]}]})
    ds.schedule(['env-a'], [], [], [], [], '', '', json_=True)
    doc = json.loads(capsys.readouterr().out)
    assert [(i['name'], i['gates']) for i in doc['items']] == [('web', [])] and [(x['name'], x['manual']) for x in doc['leftOut']] == [('svc', True)]
    assert ds.manual_why({'target': 'env-a', 'awsStack': 'stack-a', 'template': 'stack.yml'}) == ''
    assert ds.manual_why({'target': 'e', 'ssh': {'host': 'h'}}) and not ds.manual_why({'target': 'e', 'ssh': {'host': 'h'}, 'branch': 'b'})   # ssh: a command or a merge branch


def test_plan_lists_riding_mrs_tracked_or_not(kit_env, monkeypatch):
    """deploy plan riding: every MR of the first-parent log between the deploy branch and the pin, tracked or not."""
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


def test_config_refusals_exit_1(kit_env, kit_conf, capsys, tmp_path, monkeypatch):
    """A config or state refusal prints REFUSED <verb> and exits 1 (2 = usage only): deploy merge without a deploys[].branch, a schedule with nothing to deploy."""
    from bossy.lib import deploy_merge as dm, deploy_schedule as ds
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'env-a', 'awsStack': 'stack-a'}]}]})
    assert dm.deploy_merge(repo=str(tmp_path), to='env-a') == 1 and capsys.readouterr().out.startswith('REFUSED deploy merge: deploys[] target env-a has no branch')
    assert ds.schedule(['env-a'], [], [], [], [], '', '') == 1 and 'REFUSED deploy schedule: nothing for an agent' in capsys.readouterr().out
    assert ds.schedule(['env-a'], [], [], [], [], '', 'dec-nope') == 1 and 'REFUSED deploy schedule: decision dec-nope not found' in capsys.readouterr().out
    # deploy run / merge with no -Decision: only the standing auto word is checked (decide check, no -Id); production needs its own key
    from types import SimpleNamespace as NS
    from bossy.lib import deploys
    kit_conf({'deploy': {'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-a', 'branch': 'a'}, {'target': 'svc-p', 'production': True, 'branch': 'p'}]}]})
    seen = []
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: seen.append(a) or NS(out='NO-WORD deploy', code=1))
    assert [deploys.deploy_run(t, '', [], '', '') for t in ('svc-a', 'svc-p')] == [1, 1] and 'REFUSED deploy run -To svc-p' in capsys.readouterr().out
    assert [dm.deploy_merge(repo='/r', to=t, from_='main') for t in ('svc-a', 'svc-p')] == [1, 1] and 'REFUSED deploy merge -To svc-p' in capsys.readouterr().out
    assert dm.deploy_pick(repo='/r', to='svc-p', mrs=['svc!9'], from_='main') == 1 and 'REFUSED deploy pick -To svc-p' in capsys.readouterr().out
    assert seen == [['decide', 'check', '-Gate', 'deploy', '-Item', 'svc-a']] * 2
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: NS(out='', code=1))
    assert dm.deploy_word('dec-x', 'svc-a')   # no output: never a word
    # deploys[].inTest: a production target deploy intest probes; plan, triggers and words still see production
    import re
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'crit', 'production': True, 'inTest': True}, {'target': 'prod', 'production': True}]}]})
    assert deploys.intest_targets() == {'crit'} and re.search(deploys.no_test_rx(), 'crit') and re.search(deploys.no_test_rx(True), 'crit')
    assert not re.search(deploys.no_test_rx(intest=True), 'crit') and re.search(deploys.no_test_rx(intest=True), 'prod')


def test_watch_skip_lifts_the_gate(kit_env, capsys):
    """deploy watch -Finished <name>=skipped -Note <why>: its consumer starts; recorded as skipped, never success.
    A strict gate (breaking migration) waits for the producer's success, never its predicted clock; a p50 edge starts on it."""
    import datetime, json, os.path as osp
    from _kit import jsonio, paths
    from bossy.lib import deploy_schedule as ds
    t = {'p50': 20.0, 'p90': 28.0, 'min': 15.0, 'lock': '', 'after': [], 'strict': []}
    sh = ds.shape([{**t, 'name': 'api'}, {**t, 'name': 'web', 'strict': ['api'], 'p50': 10.0}, {**t, 'name': 'app', 'after': ['api'], 'p50': 10.0}])
    assert [(i['name'], i['start'], [g['kind'] for g in i['gates']]) for i in sh['items']] == [('api', 0.0, []), ('web', 20.0, ['strict']), ('app', 12.0, ['left'])]
    sv = ds.shape([{**t, 'name': 'api'}, {**t, 'name': 'svc'}, {**t, 'name': 'web', 'strict': ['api']}], 'serial')['items'][2]['gates']
    assert [(g['on'], g['kind']) for g in sv] == [('svc', 'live'), ('api', 'strict')]   # serial keeps the strict producer gated
    now = datetime.datetime.now(datetime.timezone.utc)
    api = {'name': 'api', 'status': 'running', 'p50': 20.0, 'p90': 28.0, 'startedAt': (now - datetime.timedelta(minutes=19)).isoformat()}
    assert not ds.gate_ok({'on': 'api', 'kind': 'strict', 'lead': None}, api, now)['ok'] and not ds.gate_ok({'on': 'api', 'kind': 'left90', 'lead': 13}, api, now)['ok']
    assert ds.gate_ok({'on': 'api', 'kind': 'left', 'lead': 8}, api, now)['ok'] and ds.gate_ok({'on': 'api', 'kind': 'strict'}, dict(api, status='success'), now)['ok']
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-a.json')
    item = {'target': 'env-a', 'kind': 'ci-job', 'branch': 'stage', 'checkout': '', 'mrs': [], 'status': 'pending', 'gates': []}
    jsonio.write_atomic(f, json.dumps({'envs': ['env-a'], 'decision': '', 'pin': '', 'maxParallel': 0, 'items': [
        {**item, 'name': 'svc', 'repo': 'svc', 'kind': 'awsStack', 'branch': ''}, {**item, 'name': 'web', 'repo': 'web', 'gates': [{'on': 'svc', 'kind': 'live', 'lead': None}]}]}))
    assert ds.watch(['env-a'], [], ['svc=skipped'], 0) == 2
    ds.watch(['env-a'], [], ['svc=skipped'], 0, note='no change since the last deploy')
    assert 'START web -> env-a' in capsys.readouterr().out
    assert [i['status'] for i in jsonio.read_json(f)['items']] == ['skipped', 'pending']


def test_parallel_mode_and_start_pattern():
    """Mode parallel: a p50 edge starts together (a WHY names -Strict for a contract), a strict one still waits.
    PATTERN: past consumer starts paired with the nearest producer start; the mode's expected shape agrees or differs."""
    import datetime
    from bossy.lib import deploy_schedule as ds
    t = {'p50': 20.0, 'p90': 28.0, 'min': 15.0, 'lock': '', 'after': [], 'strict': []}
    sh = ds.shape([{**t, 'name': 'api'}, {**t, 'name': 'web', 'after': ['api'], 'p50': 10.0}, {**t, 'name': 'app', 'strict': ['api'], 'p50': 10.0}], 'parallel')
    assert [(i['name'], i['start']) for i in sh['items']] == [('api', 0.0), ('web', 0.0), ('app', 20.0)]
    assert any('-Strict web=api' in w for w in sh['why'])
    at = lambda h, m: datetime.datetime(2026, 12, 10, h, m, tzinfo=datetime.timezone.utc)
    prod, cons = [at(10, 4), at(8, 30), at(2, 4)], [at(9, 34), at(9, 0), at(2, 38)]   # consumer first, then producer first twice
    r = ds.start_pattern(prod, cons, 'parallel')
    assert (r['offsets'], r['state'], r['seen']) == ([-30.0, 30.0, 34.0], 'differs', 'producer first')
    assert ds.start_pattern(prod, cons, 'auto')['state'] == 'agrees'
    assert ds.start_pattern([at(9, 0), at(2, 0), at(5, 0)], [at(9, 2), at(2, 1), at(5, 4)], 'parallel')['state'] == 'agrees'
    assert ds.start_pattern(prod[:1], cons[:1], 'parallel')['state'] == 'too little data'
    one = ds.start_pattern([at(9, 0)], [at(9, 1), at(9, 3)], 'parallel')   # one to one: a consumer retry is alone
    assert (one['offsets'], one['alone']) == ([1.0], 1)
    near = ds.start_pattern([at(9, 0), at(9, 10)], [at(9, 9)], 'parallel')   # nearest first; the other producer start is alone
    assert (near['offsets'], near['alone']) == ([-1.0], 1)


def test_ssh_deploy_run_times_itself(kit_env, kit_conf, monkeypatch, capsys):
    """deploy run (ssh, no CI run): the schedule item takes the run's own clock; a hand -Finished is no timing sample.
    A branch row with no deployCmd merges: Next names watch, the schedule untouched. Watch: DONE only once commit_live holds the sha."""
    import datetime, json, os.path as osp
    from types import SimpleNamespace as NS
    from _kit import jsonio, log, paths
    from bossy.lib import deploy_schedule as ds, deploys, waits
    full, old = 'abc123'.ljust(40, '0'), 'd' * 40
    kit_conf({'repos': [{'name': 'mc', 'deploys': [{'target': 'env-s', 'branch': 'staging/x', 'ssh': {'host': 'u@box', 'shaFile': '/srv/mc/.sha', 'repoDir': '/srv/mc'}},
                                                   {'target': 'env-c', 'branch': 'main-c', 'job': 'deploy*'}, {'target': 'env-m', 'manual': True}]}]})
    from pokey.lib import deployed
    marks = []
    with monkeypatch.context() as mp:
        mp.setattr(deploys.util, 'kit_cmd', lambda *a, **k: NS(out='WORD deploy auto', code=0))
        mp.setattr(deploys, 'auto_word', lambda t: True)
        mp.setattr(deployed, '_merge', lambda a, push=False: 'MERGED mc!7')
        mp.setattr(ds, 'mark_run', lambda *a: marks.append(a))
        assert deploys.deploy_run('env-s', 'mc', [], '', '') == 0
        assert 'DEPLOY mc -> env-s (ssh): MERGED mc!7' in (o := capsys.readouterr().out) and 'Next: bossy.py deploy watch -Env env-s -Started mc=<merge sha>' in o and not marks
        mp.setattr(deployed, '_merge', lambda a, push=False: 1 / 0)
        assert deploys.deploy_run('env-s', 'mc', [], '', '') == 1 and 'FAILED mc -> env-s' in capsys.readouterr().out
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-s.json')
    it = {'target': 'env-s', 'kind': 'ssh', 'branch': 'staging/x', 'checkout': '', 'mrs': [], 'gates': [], 'status': 'running', 'startedAt': '2026-11-27T10:00:00+05:30'}
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'py', 'repo': 'py'}, {**it, 'name': 'mc', 'repo': 'mc'}]}))
    assert ds.watch(['env-s'], ['env-s=abc'], [], 0) == 2   # a target with two items: refused, its item names listed
    ds.mark_run('env-s', 'py', '2026-12-02T18:00:00+05:30', True)
    got = []
    monkeypatch.setattr(log, 'write_log', lambda n, e, o: got.append(o))
    assert ds.watch(['env-s'], [], ['mc=success'], 0) == 0   # all finished: 0; still open: 1
    assert [(o['repo'], o['measured']) for o in got] == [('py', True), ('mc', False)]
    assert [i['status'] for i in jsonio.read_json(f)['items']] == ['success', 'success']
    # an ssh row merged to its branch: -Started <target>=<sha> maps to its one item and polls the branch pipeline (tidy-27)
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'mc', 'repo': 'mc', 'status': 'pending'}]}))
    hv = {'repo.commit': lambda a: {'id': full}, 'repo.base': lambda a: {'id': old if a['b'] == old else a['a']},
          'ci.jobs': lambda a: [{'name': 'deploy-stg', 'status': 'success', 'finished_at': '10:04'}]}
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: hv.get(verb, lambda a: [{'sha': full, 'id': 9, 'status': 'success', 'updated_at': '2026-12-10T10:05:00+05:30'}])(a))
    monkeypatch.setattr(ds.host, 'host_project', lambda *a, **k: 'grp/mc')
    real_split = ds.run_split
    monkeypatch.setattr(ds, 'run_split', lambda *a: {'total': 5.0})
    dsha = [old]   # the host's shaFile: the old deploy until the new one lands
    monkeypatch.setattr(deployed, 'bounded_ssh', lambda args, sec: [f'HEAD={old[:7]} 2026-12-10', f'DSHA={dsha[0]}', 'ANC=no', 'RC=0', 'FILES=1'])
    capsys.readouterr()
    ds.watch(['env-s'], ['env-s=abc123'], [], 0)   # green, host unchanged: never DONE
    assert 'NOT LIVE mc' in capsys.readouterr().out and jsonio.read_json(f)['items'][0]['status'] == 'running'
    idle = waits.supervise_flags_waits(at=datetime.datetime.fromisoformat('2026-12-10T10:35:00+05:30'))   # 30 min green, not live: nagged as not live, never "record"
    assert [r['what'] for r in idle if r['kind'] == 'DEPLOY IDLE'] == [f'DEPLOY IDLE: mc -> env-s pipeline green 30 min ago, not live: deployed commit dddddddd (/srv/mc/.sha) lacks abc12300; staging/x is at abc12300: a deploy pending or failed (agent: no live opsy)']
    assert len([r for r in waits.supervise_flags_waits(at=datetime.datetime.fromisoformat('2026-12-12T10:35:00+05:30')) if r['kind'] == 'DEPLOY IDLE']) == 1   # still not live after a day: the stuck case stays flagged
    dsha[0] = full
    ds.watch(['env-s'], [], [], 0)
    assert [(i['status'], i['sha']) for i in jsonio.read_json(f)['items']] == [('success', 'abc123')]
    idle = waits.supervise_flags_waits(at=datetime.datetime.fromisoformat('2026-12-10T10:35:00+05:30'))   # live, no record yet: the plain row
    assert [r['what'] for r in idle if r['kind'] == 'DEPLOY IDLE'] == ['DEPLOY IDLE: mc -> env-s finished 30 min ago, no deploy record (agent: no live opsy)']
    assert not [r for r in waits.supervise_flags_waits(at=datetime.datetime.fromisoformat('2026-12-12T10:35:00+05:30')) if r['kind'] == 'DEPLOY IDLE']   # a finish over a day old is an earlier batch's: no nag
    assert [deployed.commit_live('mc', t, 'abc123')[0] for t in ('env-c', 'env-m', 'env-x')] == ['DEPLOYED', 'CANNOT', 'UNKNOWN']   # ci-job: a green deploy job holds it
    ds.watch(['env-s'], ['env-s=abc123'], [], 0)   # the same sha again: its finished run kept, no second sample
    assert (kept := jsonio.read_json(f))['items'][0]['status'] == 'success'
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'mc', 'repo': 'mc', 'status': 'success'}]}))   # an old plan's success, no sha
    ds.watch(['env-s'], ['env-s=fff111'], [], 0)
    assert [(i['status'], i['sha']) for i in jsonio.read_json(f)['items']] == [('running', 'fff111')]
    jsonio.write_atomic(f, json.dumps(kept))
    ds.mark_run('env-s', 'mc', '2026-12-10T10:06:00+05:30', False)   # the later deploy run's result and clock win over its pipeline's
    assert [(i['status'], i['startedAt'], i['recorded']) for i in jsonio.read_json(f)['items']] == [('failed', '2026-12-10T10:06:00+05:30', False)]
    held = {**it, 'name': 'web', 'repo': 'web', 'status': 'held', 'gates': [{'on': 'mc', 'kind': 'live'}]}   # the next deploy's sha: never the old pipeline; what it held waits again
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': jsonio.read_json(f)['items'] + [held]}))
    ds.watch(['env-s'], ['mc=def456'], [], 0)
    assert [(i['status'], i.get('sha')) for i in jsonio.read_json(f)['items']] == [('running', 'def456'), ('pending', None)]
    # a failed pipeline, a live ssh deploy: the run's success wins and its held dependent waits again; a pipeline row 6 h+ old is never matched
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'mc', 'repo': 'mc', 'status': 'failed', 'byPipeline': True, 'finishedAt': '2026-12-10T10:05:00+05:30'},
                                                                    {**it, 'name': 'web', 'repo': 'web', 'status': 'held', 'gates': [{'on': 'mc', 'kind': 'live'}]},
                                                                    {**it, 'name': 'app', 'repo': 'app', 'status': 'held', 'gates': [{'on': 'web', 'kind': 'live'}]},
                                                                    {**it, 'name': 'db', 'repo': 'db', 'status': 'failed'},
                                                                    {**it, 'name': 'both', 'repo': 'both', 'status': 'held', 'gates': [{'on': 'mc', 'kind': 'live'}, {'on': 'db', 'kind': 'live'}]}]}))
    ds.mark_run('env-s', 'mc', '2026-12-10T20:00:00+05:30', True)
    assert [i['status'] for i in jsonio.read_json(f)['items']] == ['failed', 'held', 'held', 'failed', 'held']
    ds.mark_run('env-s', 'mc', '2026-12-10T10:06:00+05:30', True)   # 'both' stays held: its other producer failed
    assert [i['status'] for i in jsonio.read_json(f)['items']] == ['success', 'pending', 'pending', 'failed', 'held']
    # the run ends while watch polls: its result on disk wins over the failed pipeline watch holds in memory
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'mc', 'repo': 'mc', 'sha': 'abc123'},
                                                                    {**it, 'name': 'web', 'repo': 'web', 'status': 'pending', 'gates': [{'on': 'mc', 'kind': 'live'}]}]}))
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: ds.mark_run('env-s', 'mc', '2026-12-10T10:06:00+05:30', True) or
                        [{'sha': 'abc123', 'status': 'failed', 'updated_at': '2026-12-10T10:05:00+05:30'}])
    capsys.readouterr()
    ds.watch(['env-s'], [], [], 0)
    o = capsys.readouterr().out
    assert 'FAILED mc' not in o and 'HELD web' not in o and 'DONE mc -> env-s: its deploy run succeeded' in o
    got_items = jsonio.read_json(f)['items']
    assert [i['status'] for i in got_items] == ['success', 'pending'] and 'byPipeline' not in got_items[0]
    import os
    done = {'envs': ['env-s'], 'items': [{**it, 'name': 'mc', 'repo': 'mc', 'status': 'success', 'recorded': True, 'sha': 'abc123'}]}
    jsonio.write_atomic(f, json.dumps(done))
    os.utime(f, (1000, 1000))
    ds.watch(['env-s'], [], [], 0)   # nothing changed: the plan file is not rewritten (owner 12-09)
    assert os.stat(f).st_mtime == 1000
    # mark_run picks the newest plan by its `at`, not its mtime
    g = osp.join(osp.dirname(f), 'schedule-zz.json')
    pend = {**it, 'name': 'mc', 'repo': 'mc', 'status': 'pending'}
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'at': '2026-12-01T10:00:00+05:30', 'items': [pend]}))
    jsonio.write_atomic(g, json.dumps({'envs': ['zz'], 'at': '2026-12-10T10:00:00+05:30', 'items': [pend]}))
    os.utime(g, (1000, 1000))   # the old plan was touched last
    ds.mark_run('env-s', 'mc', '2026-12-10T10:06:00+05:30', True)
    assert (jsonio.read_json(f)['items'][0]['status'], jsonio.read_json(g)['items'][0]['status']) == ('pending', 'success')
    os.remove(g)
    rows = [{'event': 'timing', 'repo': 'py', 'target': 'env-s', 'status': 'success', 'sha': str(n), 'totalMin': t, **m} for n, (t, m) in enumerate(
        [(3.2, {'measured': True}), (7679.4, {}), (22.7, {'measured': False})])]
    monkeypatch.setattr(log, 'read_log', lambda names, since: rows)
    assert [h['total'] for h in ds.history('py', {'target': 'env-s', 'kind': 'ssh'})] == [3.2]   # unflagged old ssh samples dropped
    # a CI row: live = its deploy job done; the running e2e behind it is reported apart, never waited, never a timing (owner 12-16)
    run = {'id': 5, 'sha': full, 'status': 'running', 'created_at': '2026-12-16T10:00:00+05:30', 'updated_at': '2026-12-16T11:30:00+05:30'}
    jobs = [{'name': 'build', 'status': 'success', 'finished_at': '2026-12-16T10:05:00+05:30'}, {'id': 7, 'name': 'deploy-stg', 'status': 'success', 'finished_at': '2026-12-16T10:13:00+05:30'},
            {'name': 'e2e', 'status': 'running'}]
    monkeypatch.setattr(ds, 'run_split', real_split)
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: jobs if verb == 'ci.jobs' else [run])
    monkeypatch.setattr(deployed, 'commit_live', lambda *a: ('DEPLOYED', ''))
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'web', 'repo': 'web', 'kind': 'ci-job', 'job': 'deploy*', 'sha': full, 'p50': 15.0, 'p90': 20.0}]}))
    got.clear()
    capsys.readouterr()
    ds.watch(['env-s'], [], [], 0)
    assert 'DONE web -> env-s in 13 min' in (o := capsys.readouterr().out) and 'pipeline running after the deploy job' in o and 'pipeline 5, job deploy* 7' in o
    assert [(g['totalMin'], g['live'], g['buildMin']) for g in got] == [(13.0, 'job', 5.0)]
    # the deploy job manual (or absent): NO JOB with the ids, returned at once, never timed by the whole pipeline's e2e
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: [{'id': 8, 'name': 'deploy-stg', 'status': 'manual'}, {'id': 9, 'name': 'e2e', 'status': 'running'}] if verb == 'ci.jobs' else [run])
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'web', 'repo': 'web', 'kind': 'ci-job', 'job': 'deploy*', 'sha': full}]}))
    assert ds.watch(['env-s'], [], [], 5) == 1
    assert 'NO JOB web -> env-s: pipeline 5, job deploy* not started (8 manual)' in capsys.readouterr().out and jsonio.read_json(f)['items'][0]['status'] == 'running'
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: [{'name': 'build', 'status': 'failed'}, {'id': 3, 'name': 'deploy-stg', 'status': 'skipped'}] if verb == 'ci.jobs' else [{**run, 'status': 'failed'}])
    ds.watch(['env-s'], [], [], 0)   # a build failed before the deploy job: FAILED, never NO JOB
    assert 'FAILED web -> env-s' in (o := capsys.readouterr().out) and 'NO JOB' not in o
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: jobs if verb == 'ci.jobs' else [run])
    assert ds.run_split('grp/mc', run, {})['total'] == 90.0   # no deploy job named: the whole pipeline, as before
    jobs[1:1] = [{'name': 'deploy-rollback', 'status': 'manual'}]   # a never-started manual job is no live step
    assert ds.run_split('grp/mc', run, {'job': 'deploy*'})['total'] == 13.0 and ds.run_split('grp/mc', run, {'job': 'nope*'})['total'] == 90.0   # a job not in the run: the whole pipeline
    jobs[2]['status'] = 'failed'   # the deploy job failed while the pipeline still runs: FAILED now
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'web', 'repo': 'web', 'kind': 'ci-job', 'job': 'deploy*', 'sha': full}]}))
    capsys.readouterr()
    assert ds.watch(['env-s'], [], [], 0, json_=True) == 0
    assert 'FAILED web' in capsys.readouterr().out
    jobs[2]['status'] = 'success'
    ra = {'repo': 'grp/mc', 'd': {'branch': 'main-c', 'job': 'deploy*'}}   # plan: not DEPLOYING once the deploy job is green; last deploy = that job's end
    assert deployed._ci_running(ra, None) is False and (deployed._ci_last(ra, None)['at'] - datetime.datetime.fromisoformat('2026-12-16T10:13:00+05:30')).total_seconds() == 0


def test_process_gate_reads_steps_policy_gates(monkeypatch):
    """steps.policy.gates.<gate> is read; the old process.gates is no longer."""
    from _kit import config
    from crafty.lib import process_gates as pg
    ly = {'org': {'steps': {'policy': {'gates': {'merge': 'builtin:none-such'}}}, 'process': {'gates': {'merge': 'builtin:old'}}}, 'user': {}, 'machine': {}}
    monkeypatch.setattr(config, 'layers', lambda kit=None: list(ly.items()))
    monkeypatch.setattr(pg, 'get_step', lambda *a, **k: 'block')
    assert pg.process_gate('merge')['how'] == 'builtin:none-such'


def test_wait_backoff_takes_a_datetime_end(monkeypatch):
    """wait_backoff takes the end as a datetime or an epoch float; each sleep stays bounded."""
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
    """A fresh deploy MR is merged only once the host has computed mergeability."""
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


def test_cherry_pick_mr_on_the_deploy_branch_merges_as_is(kit_env, monkeypatch, capsys):
    """-Mrs targeting the deploy branch itself: every commit needs an equal patch on the source line (a trailer is no proof), at or before a commit-pinned word; the head must not move."""
    from bossy.lib import deploy_merge as dm, util
    from crafty.lib import process_gates as pg
    st = {'cherry': {'origin/main': '- h1', 'aaaaaaa1': '- h1'}, 'sha': 'h1', 'merged': []}

    def git(*a, cwd=None, **k):
        out = {'rev-list': 'h1', 'cherry': st['cherry'].get(a[1], ''), 'rev-parse': 'aaaaaaa1', 'remote': 'https://h/g/java.git'}.get(a[0], '')
        return ExeResult(0, out, '')

    def invoke(verb, a=None, no_memo=False):
        if verb == 'mr.merge':
            st['merged'].append(a['sha'])
            return {'state': 'merged', 'merge_commit_sha': 'abcdef12'}
        return {'state': 'opened', 'sha': st['sha'], 'target_branch': 'prod', 'source_branch': 'pick', 'web_url': 'u', 'detailed_merge_status': 'mergeable'}
    cfg = {'repos': [{'name': 'java', 'checkout': '/repo', 'ci': {'mrPipelines': False}, 'deploys': [{'target': 'prod', 'branch': 'prod'}]}]}
    monkeypatch.setattr(util, 'git', git)
    monkeypatch.setattr(dm.khost, 'invoke', invoke)
    monkeypatch.setattr(dm.config, 'value', lambda k, d=None, *a: cfg.get(k, d))
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/java', 'type': 'gitlab'})
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'mrs': ['java!9']})
    monkeypatch.setattr(pg, 'deploy_pin_covers', lambda wp, m: True)
    monkeypatch.setattr(util, 'kit_cmd', lambda *a, **k: ExeResult(0, 'WORD ok', ''))
    go = lambda **k: dm.deploy_merge(repo='/repo', to='prod', from_='main', mr=True, mrs=['java!9'], decision='d', **k)
    assert go() == 0 and st['merged'] == ['h1']
    assert dm._direct_mrs({'repo': 'g/java'}, {'name': 'java'}, ['web!9'], 'prod') == ({}, False)   # another repo's ref is no MR of this checkout
    assert go(check='x') == 1 and st['merged'] == ['h1']   # -Check has no worktree on this route
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'mrs': ['java!9'], 'commit': 'p1'})
    st['cherry']['aaaaaaa1'] = '+ h1'   # a pick not at or before the word's commit
    assert go() == 1 and st['merged'] == ['h1'] and 'pinned at p1' in capsys.readouterr().out
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {'pinned': True, 'mrs': ['java!9']})
    st['cherry']['origin/main'] = '+ h1'   # no equal patch (a forged trailer proves nothing): refused
    assert go() == 1 and st['merged'] == ['h1'] and 'no equal patch' in capsys.readouterr().out
    cfg['repos'][0]['deploys'][0]['branch'] = 'deploy-prod'   # no -Commit, no -Mrs: the source line's head merges
    monkeypatch.setattr(dm, 'decision_pin', lambda i: {})
    monkeypatch.setattr(dm, '_branch', lambda c: 7 if (c['src'], c['pin']) == ('origin/main', '') else 1)
    assert dm.deploy_merge(repo='/repo', to='prod', from_='main', decision='d') == 7


def test_pick_makes_the_cherry_pick_mr(kit_env, kit_conf, monkeypatch, capsys, tmp_path):
    """deploy pick: a merged main-line MR's squash commit lands on the deploy branch tip (no worktree), pushed as deploy/<env>-pick-<iid>,
    the MR into the deploy branch opened and handed to deploy merge's cherry-pick path; a commit that does not apply is refused, nothing pushed."""
    import subprocess
    from bossy.lib import deploy_merge as dm
    g = lambda *a, d=None: subprocess.run(['git', '-C', str(d or co), *a], capture_output=True, text=True, check=True).stdout.strip()   # noqa: E731
    o, co = tmp_path / 'o.git', tmp_path / 'co'
    subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(o)], check=True)
    subprocess.run(['git', 'clone', '-q', str(o), str(co)], check=True, capture_output=True)
    g('config', 'user.email', 't@t'), g('config', 'user.name', 't')

    def put(name, text, msg):
        (co / name).write_text(text, encoding='utf-8')
        g('add', name), g('commit', '-q', '-m', msg)
        return g('rev-parse', 'HEAD')
    base = put('a.txt', 'l1\nl2\nl3\nl4\nl5\n', 'base')
    g('push', '-q', 'origin', 'HEAD:main', 'HEAD:crit')
    put('b.txt', 'other\n', 'feat: not picked')
    fix = put('a.txt', 'l1\nl2\nl3\nl4\nfix\n', 'fix: the one fix')
    g('push', '-q', 'origin', 'HEAD:main')
    kit_conf({'repos': [{'name': 'svc', 'checkout': str(co), 'target': 'main', 'deploys': [{'target': 'crit', 'branch': 'crit', 'production': True}]}]})
    made, handed = [], []
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    reply = {'mr.get': {'state': 'merged', 'target_branch': 'main', 'squash_commit_sha': fix}, 'mr.list': []}
    monkeypatch.setattr(dm.khost, 'invoke', lambda verb, a=None, **k: reply[verb] if verb in reply else made.append(a) or {'iid': 50, 'web_url': 'u50'})
    monkeypatch.setattr(dm, 'deploy_merge', lambda **k: handed.append(k) or 0)
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: '')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0
    head = g('rev-parse', 'origin/deploy/crit-pick-9')
    assert g('rev-parse', f'{head}^') == g('rev-parse', 'origin/crit') and g('show', f'{head}:a.txt').endswith('l4\nfix') and 'b.txt' not in g('ls-tree', '--name-only', head)
    assert [(m['source'], m['target']) for m in made] == [('deploy/crit-pick-9', 'crit')] and handed[0]['mrs'] == ['svc!50'] and handed[0]['picks'] == {'svc!50': ['svc!9']}
    for ref in (head, fix):   # live already, as a pick or by ancestry: nothing to pick
        g('push', '-q', 'origin', '-f', f'{ref}:crit')
        assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and 'nothing to pick' in capsys.readouterr().out
    g('checkout', '-q', '-b', 'c', base), put('a.txt', 'l1\nl2\ncrit\nl4\nl5\n', 'crit'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 0 and len(made) == 2   # a diverged context line: a clean pick still passes
    put('a.txt', 'l1\nl2\ncrit\nl4\nown\n', 'crit own'), g('push', '-q', 'origin', '-f', 'HEAD:crit')
    assert dm.deploy_pick(repo=str(co), to='crit', mrs=['svc!9']) == 1 and 'does not apply cleanly' in capsys.readouterr().out and len(made) == 2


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
    assert track.norm_ref('https://gitlab.example/g/shop-web/merge_requests/71') == track.norm_ref('https://gitlab.example/g/shop-web/-/merge_requests/71')   # both forms: one key
    (tmp_path / 'run-live.json').write_text('{}', encoding='utf-8')
    err = {'run-old': RuntimeError('HTTP 404: task not found'), 'run-ended-b': tracker.TaskGone('HTTP 401 Team not authorized'), 'T2': RuntimeError('timed out')}
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'name': 'x'} if i == 'T1' else (_ for _ in ()).throw(err[i]))
    w = str(tmp_path)
    assert track.route_target_live(w, {'to': 'run-live', 'kind': 'run'}) and not track.route_target_live(w, {'to': 'run-gone', 'kind': 'run'})
    assert track.route_target_live(w, {'to': 'T1', 'kind': 'task'}) and not track.route_target_live(w, {'to': 'run-ended-b', 'kind': 'task'})
    assert not track.route_target_live(w, {'to': 'run-old', 'kind': 'task'}) and track.route_target_live(w, {'to': 'T2', 'kind': 'task'})   # network: not gone
    import json
    from _kit import status
    (tmp_path / 'journal.jsonl').write_text('\n'.join(json.dumps({'type': 'result', 'result': r}) for r in (
        {'done': True, 'mrs': True, 'needsLiveCheck': True}, {'done': ['T9 shipped'], 'needsLiveCheck': ['open the card']})), encoding='utf-8')
    monkeypatch.setattr(status, 'workflow_dirs', lambda: [w])
    assert track._Track.live_steps({'task': 'T9', 'mrs': []}) == ['open the card']   # bool fields in a journal result are skipped
    calls, newest = [], [{'iid': 4, 'title': '#T7 fix', 'source_branch': 'x', 'state': 'opened'}, {'iid': 5, 'title': 'y', 'source_branch': 'fix/#T7-a', 'state': 'merged'}]
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    monkeypatch.setattr(track.host, 'invoke', lambda v, a: calls.append(a.get('search', '')) or ([] if a.get('search') else newest))
    monkeypatch.setattr(track.config.conf(), 'tracker_tag', '#', raising=False)
    assert track.find_task_mrs('T7', ['w'], recent=True) == ['w!4', 'w!5'] and calls == ['']   # a rediscovery: the shared newest list, no per-task search
    assert track.find_task_mrs('T7', ['w']) == ['w!4', 'w!5'] and calls[1:] == ['#T7', '']


def test_merge_commit_prose_passes():
    """kitbag.py prose: a long git merge subject (kind merge-commit) and the rendered conflict commit (kind commit) both pass."""
    import os.path as osp, subprocess, sys
    kb = [sys.executable, '-X', 'utf8', osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib', 'bossy', 'kitbag.py')]
    run = lambda a, s: subprocess.run(kb + a, input=s, capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert run(['prose', '--kind', 'merge-commit', '-'], "Merge branch 'feature/long-branch-name-for-testing' into deploy/staging-longer-name").returncode == 0
    body = run(['doc', 'render', 'merge-commit', '--set', 'from=master', '--set', 'to=falcon-staging-mobile-support-shop-app', '--set', 'conflicts=true'], None)
    r = run(['prose', '--kind', 'commit', '-'], body.stdout)
    assert body.returncode == 0 and r.returncode == 0, r.stdout + r.stderr


@pytest.fixture
def failed_task(kit_env, monkeypatch):
    """F1 failed testing with merged w!1; tracker writes recorded; MR states from the dict returned."""
    from _kit import jsonio, tracker
    from crafty.lib import process_gates
    from bossy.lib import track
    st, mrs, sets = {'F1': 'failed testing'}, {'w!1': 'merged'}, []
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st.get(i, 'promoted')})
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': sets.append((i, s, back)) or st.__setitem__(i, s) or 'ok')
    monkeypatch.setattr(track._Track, '_mr_state', staticmethod(lambda r: mrs.get(r, 'opened')))
    monkeypatch.setattr(track._Track, 'set_items', lambda self, i: None)
    monkeypatch.setattr(track, 'task_of_mr', lambda r: '')
    monkeypatch.setattr(process_gates, 'process_gate', lambda *a, **k: {'ok': True})
    monkeypatch.setattr(process_gates, 'task_doc_link', lambda t: True)
    jsonio.update_tracking(lambda t: t['tasks'].update({'F1': {'task': 'F1', 'mrs': ['w!1'], 'onMerged': ['promoted'], 'done': False}}))
    return st, mrs, sets


def test_failed_task_follows_its_fix_mrs(failed_task, monkeypatch):
    """A failed-testing task follows its fix MRs: none marked: stays; one open: review; all merged: promoted (due for its in-test check);
    old merged MRs alone never promote it."""
    from _kit import jsonio, tracker
    from bossy.lib import track
    from crafty.lib import task_items
    st, mrs, sets = failed_task
    fake = tracker.set_status
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': fake(i, s, back) and task_items.complete_status_write(i, s, 'ok', {}, back) or 'ok')
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    t.promote(t.load('F1'), [])
    assert 'no fix MR marked' in t.out[-1] and not sets
    out = track.run_track('add', task='F1', mrs=['w!2'])
    assert jsonio.read_tracking()['tasks']['F1']['routedMrs'] == ['w!2'] and any('fix MRs: w!2' in x for x in out)
    track.run_track('run', task='F1', detail=True)   # its fix MR open: review
    assert sets[-1][:2] == ('F1', 'review') and 'fix MR open' in sets[-1][2]
    assert jsonio.read_tracking()['tasks']['F1']['mergedMrs'] == ['w!1']   # a merged MR is kept on the record
    assert t.task_mr_state({'task': 'F1', 'mergedMrs': ['w!1']}, 'w!1') == 'merged'   # answered from the record
    mrs['w!2'], mrs['w!1'], st['F1'] = 'merged', 'opened', 'failed testing'   # w!1 now answers 'opened': a re-asked call would block the promote
    jsonio.update_tracking(lambda x: x['tasks']['F1'].update(lagAt='2000-01-01T00:00:00Z'))
    track.run_track('run', task='F1', detail=True)   # all merged: promoted
    assert sets[-1][:2] == ('F1', 'promoted') and 'fixed by w!2' in sets[-1][2]
    assert jsonio.read_tracking()['tasks']['F1'].get('inTestDue')   # the promote's hook mark survives the run's save


def test_merged_task_promotes_past_a_closed_duplicate(failed_task, tmp_path):
    """All merged: promoted past a closed duplicate; a lone closed MR: ATTENTION. A deferred hold clears when a newer wave lists each item
    done; a launched run with no wave file is a run."""
    import json, os
    from _kit import jsonio, paths
    from bossy.lib import track
    st, mrs, sets = failed_task
    st['F1'], mrs['w!3'] = 'review', 'closed'
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(mrs=['w!1', 'w!3']))
    track.run_track('run', task='F1', detail=True)
    assert sets[-1][:2] == ('F1', 'promoted') and jsonio.read_tracking()['tasks']['F1']['done']
    mrs['x!4'] = 'merged'   # a closed MR alone in its repo is no duplicate: ATTENTION
    jsonio.update_tracking(lambda t: t['tasks'].update({'F2': {'task': 'F2', 'mrs': ['w!3', 'x!4'], 'onMerged': ['promoted'], 'done': False}}))
    st['F2'] = 'review'
    assert any('ATTENTION F2: w!3 closed' in x for x in track.run_track('run', task='F2', detail=True))
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    os.makedirs(t.waves, exist_ok=True)
    with open(os.path.join(t.waves, 'wf-0.json'), 'w', encoding='utf-8') as fh:
        json.dump({'agents': {'a': {'done': ['F2 J4-1', 'F2 J4-2']}}}, fh)   # an older round's: never releases a later hold
    track.run_track('add', task='F2', mrs=['w!3'], holdpromotion='deferred items: F2 J4-1, J4-2')
    o = jsonio.read_tracking()['tasks']['F2']
    assert o['holdSkip'] == ['wf-0.json']
    with open(os.path.join(t.waves, 'wf-0.json'), 'w', encoding='utf-8') as fh:
        json.dump({'agents': {'a': {'done': ['F2 J4-1', 'F2 J4-2']}}}, fh)   # rewritten: still skipped
    assert t.clear_stale_hold(o) == '' and t.clear_stale_hold({k: v for k, v in o.items() if k != 'holdSkip'}) == ''
    with open(os.path.join(t.waves, 'wf-a.json'), 'w', encoding='utf-8') as fh:
        json.dump({'agents': {'a': {'done': ['F2 J4-1']}}}, fh)
    assert t.clear_stale_hold(o) == '' and o['holdPromotion']   # J4-2 not done yet
    with open(os.path.join(t.waves, 'wf-b.json'), 'w', encoding='utf-8') as fh:
        json.dump({'agents': {'b': {'done': [{'id': 'f2  j4-2'}]}}}, fh)
    t.memo.clear()
    assert t.clear_stale_hold(o).startswith('RELEASED F2:') and 'holdPromotion' not in o and 'holdSkip' not in jsonio.read_tracking()['tasks']['F2']
    os.makedirs(paths.kit_path('launches'), exist_ok=True)
    with open(os.path.join(paths.kit_path('launches'), 'self-buildy-bugfix-q1-ab.json'), 'w', encoding='utf-8') as fh:
        json.dump({'run': 'bugfix-q1'}, fh)
    with open(os.path.join(paths.kit_path('launches'), 'self-buildy-fix_q_2-ab.json'), 'w', encoding='utf-8') as fh:
        json.dump({'run': 'fix q/2'}, fh)   # launch.py's file name form
    assert track.run_known(t.waves, 'fix q/2') and track.run_known(t.waves, 'bugfix-q1') and not track.run_known(t.waves, 'bugfix-q') and not track.run_known(t.waves, 'F2')


def test_parent_promotes_on_its_subtasks_docs(kit_env, monkeypatch):
    """A parent without testing-doc links: promoted with its subtasks' links once every MR sits on a subtask that has them."""
    from _kit import config, jsonio, tracker
    from crafty.lib import process_gates as pg
    from bossy.lib import track
    monkeypatch.setattr(config.conf(), 'tracker_type', 'clickup')   # the promote gate runs only with a tracker (conf() is cached)
    lb = [d['label'] for d in pg.process_docs() if d['required']]
    line = lambda n: ''.join(f'**{x}:** [open](https://docs/{n}{i})\n\n' for i, x in enumerate(lb))
    own = f'**{lb[0]}:** own\n\nBody' if len(lb) > 1 else 'Body'   # its own doc line stays
    desc, sets = {'P1': own, 'S1': line('a'), 'S2': line('b'), 'S3': ''}, []
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': 'review', 'description': desc[i],
                                                                     'subtasks': [{'id': s} for s in ('S1', 'S2', 'S3')] if i == 'P1' else []})
    monkeypatch.setattr(tracker, 'set_description', lambda i, d, resolved=False: desc.__setitem__(i, d))
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': sets.append((i, s)) or 'ok')
    monkeypatch.setattr(pg, 'process_gate', lambda g, p: {'ok': pg.task_doc_link(p['task']) is True, 'how': 'builtin:testingDocs'})
    monkeypatch.setattr(track._Track, 'set_items', lambda self, i: None)
    jsonio.update_tracking(lambda t: t['tasks'].update({'P1': {'task': 'P1', 'mrs': ['w!1', 'w!2'], 'onMerged': ['promoted'], 'done': False},
                                                        'S1': {'task': 'S1', 'mrs': ['w!1', 'w!3']}, 'S3': {'task': 'S3', 'mrs': ['w!2']}}))
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    t.promote(t.load('P1'), [])
    assert not sets and 'no testing-doc link' in t.out[-1] and desc['P1'] == own   # w!2 only on S3, which has no docs
    jsonio.update_tracking(lambda t: t['tasks'].update({'S2': {'task': 'S2', 'mrs': ['w!2']}}))
    t.promote(t.load('P1'), [])
    i = len(lb) - 1
    assert sets == [('P1', 'promoted')] and desc['P1'].endswith(own) and f'[S1](https://docs/a{i}) · [S2](https://docs/b{i})' in desc['P1']


def test_area_items_reach_every_task(kit_env, monkeypatch):
    """An area's short item refs ('6d9r') name tracked tasks; the launch moves a failed one to inProgress."""
    from _kit import jsonio, tracker
    from bossy.lib import outcomes, util
    jsonio.update_tracking(lambda t: t['tasks'].update({'xyzw6d9r': {}, 'xyzw6d4x': {}, 'ab16d9r': {}}))
    known = list(jsonio.read_tracking()['tasks'])
    assert util.short_task_refs('6d4x, C6, X1, 6d9r, B25, (T4', known) == ['xyzw6d4x']   # 6d9r ends two ids: none
    assert util.short_task_refs('4521 rows', ['abc4521']) == []   # a number is no task ref
    jsonio.update_tracking(lambda t: t['tasks'].update({'w!12a4': {}}))
    assert 'w!12a4' not in outcomes.tracked_ids()
    assert outcomes.agent_tasks({'task': 'T-1', 'tasks': ['xyzw6d9r'], 'items': '6d4x, K14'}, known) == ['T-1', 'xyzw6d9r', 'xyzw6d4x']
    sets = []
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'status': 'failed testing' if i == 'xyzw6d4x' else 'in progress'})
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='': sets.append((i, s)) or 'ok')
    out = outcomes.start_failed_tasks({'agents': [{'id': 'a', 'task': 'T-1', 'items': '6d4x'}]}, 'run-1')
    assert sets == [('xyzw6d4x', 'inProgress')] and out == ['FIX ROUND xyzw6d4x: failed testing -> in progress']
    monkeypatch.setattr(tracker, 'get_task', lambda i: (_ for _ in ()).throw(RuntimeError('HTTP 401 ' + 'x' * 300)))   # unreadable tasks: one line
    out = outcomes.start_failed_tasks({'agents': [{'id': 'a', 'task': 'T-1', 'tasks': ['xyzw6d9r']}]}, 'run-1')
    assert len(out) == 1 and out[0].startswith('FIX ROUND T-1, xyzw6d9r: status not set: HTTP 401') and out[0].endswith('...')


def test_area_mr_tracks_under_every_item_task(failed_task):
    """An area MR tracks under every task its area's items name, once."""
    import json, os.path as osp
    from _kit import jsonio, paths
    from bossy.lib import track
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(task='zz9f1a'))   # keyed F1: a short ref needs a long id
    jsonio.update_tracking(lambda t: t['tasks'].update({'zz9f1a': {**t['tasks'].pop('F1'), 'done': True}}))
    failed_task[0]['zz9f1a'] = 'in progress'   # the launch started its fix round
    for d, n, body in (('launches', 'self-buildy-r1-1.json', {'run': 'r1', 'wfDir': 'C:/wf/wf_1', 'args': {'run': 'r1', 'agents': [{'id': 'web', 'task': 'P-1', 'items': '9f1a, K14'}]}}),
                       ('waves', 'wf_1.json', {'run': 'wf_1', 'agents': {'web': {'mrs': ['https://git.example/g/w/-/merge_requests/2']}}})):
        with open(osp.join(paths.kit_path(d, create=True), n), 'w', encoding='utf-8') as fh:
            json.dump(body, fh)
    out = track._Track(dict(track._FLAGS), {}, []).share_area_mrs()
    fix = jsonio.read_tracking()['tasks']['zz9f1a']['routedMrs']
    assert out[0].startswith(f'SHARED {fix[0]} -> zz9f1a') and len(fix) == 1 and fix[0].endswith('w!2')
    assert not track._Track(dict(track._FLAGS), {}, []).share_area_mrs()   # once


def test_intest_moves_a_failed_task_on_its_fix_mrs(failed_task, monkeypatch, capsys):
    """deploy intest: a failed task whose fix MRs are live moves to inTest; every skipped task is printed with its reason."""
    import json
    from _kit import jsonio, paths, tracker
    from bossy.lib import deploys
    st, mrs, sets = failed_task
    jsonio.update_tracking(lambda t: t['tasks'].update({'F2': {'task': 'F2', 'mrs': ['w!3'], 'done': False}}))
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routedMrs=['w!2']))
    st['F2'] = 'failed testing'

    class _Child:
        def __init__(self, skill, args):
            self.out, self.err = [json.dumps({'mr': m, 'state': 'DEPLOYED', 'target': 'stage'}) for m in args[2].split(',')], []

        def wait(self, cap):
            return True
    monkeypatch.setattr(deploys, 'Child', _Child)
    monkeypatch.setattr(deploys.host, 'invoke', lambda *a, **k: {})
    monkeypatch.setattr(tracker, 'me', lambda: None)
    deploys.mark_in_test(apply=True, task=['F1', 'F2'])
    o = capsys.readouterr().out
    assert ('F1', 'inTest', '') in sets and 'MARKED  F1' in o and 'w!2 on stage' in o
    assert "SKIP  F2  status 'failed testing'" in o and 'no fix MR marked' in o
    st['F1'] = 'failed testing'   # fails again: its old fix MR is retired, never moves it twice
    deploys.mark_in_test(apply=True, task=['F1'])
    assert 'MARKED' not in capsys.readouterr().out and jsonio.read_tracking()['tasks']['F1']['fixedMrs'] == ['w!2']
    # live only on a production target: a deploys[].inTest one moves it, another one never
    jsonio.update_tracking(lambda t: t['tasks'].update({'C1': {'task': 'C1', 'mrs': ['w!95'], 'done': False}}))

    class _Crit(_Child):
        def __init__(self, skill, args):
            self.out, self.err = [json.dumps({'mr': 'w!95', 'state': 'DEPLOYED', 'target': 'crit'})], []
    was = (deploys.no_test_rx, deploys.intest_targets)
    monkeypatch.setattr(deploys, 'Child', _Crit)
    monkeypatch.setattr(deploys, 'no_test_rx', lambda lanes=False, intest=False: '^()$' if intest else '^(crit)$')
    for hot, moved in ((set(), False), ({'crit'}, True)):
        monkeypatch.setattr(deploys, 'intest_targets', lambda h=hot: h)
        deploys.mark_in_test(apply=True, task=['C1'])
        assert ('MARKED  C1' in (o := capsys.readouterr().out)) == moved and (not moved or 'w!95 on crit' in o)
    monkeypatch.setattr(deploys, 'Child', _Child)
    monkeypatch.setattr(deploys, 'no_test_rx', was[0])
    monkeypatch.setattr(deploys, 'intest_targets', was[1])
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routedMrs=['w!4']))
    monkeypatch.setattr(tracker, 'set_status', lambda *a, **k: 'SKIPPED: F1 kept: no inTest here')
    deploys.mark_in_test(apply=True, task=['F1'])
    assert 'STALE F1  failed testing, fix MRs deployed' in capsys.readouterr().out
    # an MR tracked while the probe runs: the task waits for the next run, never moves on its older MRs
    jsonio.update_tracking(lambda t: t['tasks'].update({'L1': {'task': 'L1', 'mrs': ['w!7'], 'done': True}}))
    st['L1'] = 'promoted'

    class _Late(_Child):
        def __init__(self, skill, args):
            super().__init__(skill, args)
            jsonio.update_tracking(lambda t: t['tasks']['L1']['mrs'].append('w!8'))
    monkeypatch.setattr(deploys, 'Child', _Late)
    deploys.mark_in_test(apply=True, task=['L1'])
    assert 'WAIT  L1  w!8 tracked since this check began' in (o := capsys.readouterr().out) and 'KEPT  L1' not in o
    monkeypatch.setattr(deploys, 'Child', _Child)
    # a named parent brings its promoted subtasks into the same probe; a done task live on a test env, never promoted: LIVE
    live = {'task': '', 'mrs': ['w!6'], 'done': True, 'liveOn': ['stage']}   # O2 failed testing, P2 follows its open subtask: no LIVE
    jsonio.update_tracking(lambda t: t['tasks'].update({'S1': {'task': 'S1', 'mrs': ['w!5'], 'done': True}, **{k: {**live, 'task': k} for k in ('O1', 'O2', 'P2')}}))
    st.update({'P1': 'promoted', 'S1': 'promoted', 'S2': 'in progress', 'O1': 'Open', 'O2': 'failed testing', 'P2': 'in progress'})
    subs = {'P1': [{'id': 'S1', 'status': 'promoted'}, {'id': 'S2', 'status': 'in progress'}], 'P2': [{'id': 'S2', 'status': 'in progress'}]}
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st[i], 'subtasks': subs.get(i, [])})
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': sets.append((i, s, back)) or 'ok')
    deploys.mark_in_test(apply=True, task=['P1', 'O1', 'O2', 'P2'])
    o = capsys.readouterr().out
    assert ('S1', 'inTest', '') in sets and 'S2' not in o and "LIVE  O1  status 'Open', every MR live on stage, not promoted" in o
    assert 'LIVE  O2' not in o and 'LIVE  P2' not in o and "SKIP  P2  status 'in progress'" in o
    # a held parent: HELD while an open subtask lags, never moved on its own; to inTest once every open subtask is in test
    st.update({'H1': 'blocked', 'S3': 'for test', 'S4': 'promoted', 'H2': 'paused'})
    subs['H1'] = [{'id': 'S3', 'status': 'for test'}, {'id': 'S4', 'status': 'promoted'}]
    deploys.mark_in_test(apply=True, task=['H1', 'H2'])
    o = capsys.readouterr().out
    assert "HELD  H1  status 'blocked': open subtask(s) not in test: S4 'promoted'" in o and ('H1', 'inTest', '') not in sets
    assert "HELD  H2  status 'paused': no MRs and no open subtask to prove it live" in o and '2 held (onHold)' in o
    subs['H1'][1]['status'] = 'in test'
    deploys.mark_in_test(apply=True, task=['H1'])
    assert 'MARKED  H1  in test (2 open subtask(s) in test)' in capsys.readouterr().out and ('H1', 'inTest', '') in sets
    # its subtask moved in the same run rolls the held parent up: MARKED, not HELD
    subs['H1'][1]['status'], st['H1'] = 'promoted', 'blocked'
    jsonio.update_tracking(lambda t: t['tasks'].update({'S4': {'task': 'S4', 'mrs': ['w!10'], 'done': True}}))
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': (st.__setitem__('H1', 'in test') if i == 'S4' else None) or sets.append((i, s, back)) or 'ok')
    deploys.mark_in_test(apply=True, task=['H1'])
    assert 'MARKED  H1  in test (its open subtasks moved it)' in (o := capsys.readouterr().out) and 'HELD  H1' not in o and 'held' not in o
    # the dry run says what -Apply does: a parent that follows a lagging subtask is KEPT, and the summary counts every outcome
    jsonio.update_tracking(lambda t: t['tasks'].update({'K1': {'task': 'K1', 'mrs': ['w!9'], 'done': True}}))
    st['K1'], subs['K1'] = 'promoted', [{'id': 'S2', 'status': 'in progress'}]
    deploys.mark_in_test(task=['K1'])
    o = capsys.readouterr().out
    assert 'KEPT  K1  would keep it: not set to inTest: it follows its 1 open subtask(s)' in o and '1 kept (follows its subtasks)' in o and 'MARK  K1' not in o
    # a list with no inTest status: the dry run and -Apply both say KEPT and count it
    from crafty.lib import task_items
    jsonio.update_tracking(lambda t: t['tasks'].update({'K2': {'task': 'K2', 'mrs': ['w!11'], 'done': True}}))
    st['K2'] = 'promoted'
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st[i], 'subtasks': subs.get(i, []), 'list': 'L7' if i == 'K2' else ''})
    monkeypatch.setattr(task_items, 'role_names', lambda role, scope='': [] if scope == 'L7' else ['x'])
    deploys.mark_in_test(task=['K2'])
    o = capsys.readouterr().out
    assert 'KEPT  K2  would keep it: scope L7 has no inTest status' in o and '1 kept (its scope has no inTest status)' in o and 'MARK  K2' not in o
    monkeypatch.setattr(tracker, 'set_status', lambda *a, **k: "SKIPPED: K2 kept 'promoted': scope L7 has no inTest status (step skipped)")
    deploys.mark_in_test(apply=True, task=['K2'])
    assert '1 kept (its scope has no inTest status)' in capsys.readouterr().out
    # -Env, no -Mrs: the env's recent deploy records name the MRs; a record with none (deploy record without -Mrs) checks every task
    from _kit import log
    log.write_log('deploy-log', 'record', {'target': 'stage', 'mrs': ['w!5']})
    deploys.mark_in_test(env=['stage'])
    assert 'MAP   w!5 -> S1' in capsys.readouterr().out
    log.write_log('deploy-log', 'record', {'target': 'stage', 'mrs': []})
    deploys.mark_in_test(env=['stage'])
    o = capsys.readouterr().out
    assert 'MAP' not in o and 'task(s) checked (' in o and 'promoted by the kit in 14 d' in o   # the full sweep, never only the older record's MRs
    # deploy record without -Mrs records the pending requests it clears as its batch: -Env checks their tasks, not the full sweep
    monkeypatch.setattr(deploys, '_repos', lambda: [{'name': 'w', 'deploys': [{'target': 'stage'}]}])
    deploys.plan('request', [], ['w!5'], 'r1', '', '', False, None, 14, True, 60)
    deploys.plan('record', ['stage'], [], '', '', '', False, None, 14, True, 60)
    deploys.mark_in_test(env=['stage'])
    o = capsys.readouterr().out
    assert 'recorded as the batch (w!5)' in o and 'MAP   w!5 -> S1' in o
    assert [r.get('mrs') for r in log.read_log(['deploy-log']) if r.get('batch')] == [[]]   # a batch is no deploy proof (the probe still runs)
    log.write_log('deploy-log', 'record', {'target': 'other', 'mrs': []})
    deploys.mark_in_test(env=['stage', 'other'])
    assert 'MAP' not in capsys.readouterr().out   # one env's newest record names nothing: the full sweep
    # deploy plan: a kit deploy record inside deploy.minIntervalHours (a record-only target) gives WAIT from the kit log
    monkeypatch.setenv('KIT_PARAM_DEPLOY_MININTERVALHOURS', '4')
    monkeypatch.setattr(deploys.config, 'deploy_trigger', lambda t: 'ask')
    fx = paths.kit_path('deploys') + '/fx.json'
    jsonio.write_atomic(fx, json.dumps({'mrs': {'w!5': {'rows': [{'target': 'stage', 'state': 'NOT-DEPLOYED'}]}}}))
    deploys.plan('plan', ['stage'], ['w!5'], '', '', '', True, fx, 14, True, 60)
    p = json.loads(capsys.readouterr().out)[0]
    assert (p['status'], p['lastSource'][:7]) == ('WAIT', 'kit log')


def test_supervise_intest_retries_due_tasks_by_name(kit_env):
    """supervise: due tasks run deploy intest by name (the sweep cursor may hold them); a waiting one stays due; LIVE / ERROR: ACT."""
    from types import SimpleNamespace
    from _kit import jsonio, paths
    from bossy.lib import deploys
    from crafty.lib import task_items
    jsonio.update_tracking(lambda t: t['tasks'].update({'T1': {'task': 'T1', 'inTestDue': paths.kit_stamp()}, 'T2': {'task': 'T2'}}))
    task_items.complete_status_write('T2', 'promoted', 'ok', {}, '')   # its promote makes it due (a test run starts no child)
    calls, lines = [], ['WAIT  T1  w!1 not live on: stage | x', "LIVE  O1  status 'Open', every MR live on stage, not promoted", 'ERROR T2  could not set status: 500',
                        'ERROR T3  tracker view failed: 503', "HELD  H1  status 'blocked': open subtask(s) not in test: S4 'promoted' | x"]   # on hold: WATCH each round
    sw = SimpleNamespace(within=lambda n: n != 'deploy plan', bounded=lambda s, a: calls.append(a) or (lines if '-Task' in a else []))
    deploys.supervise_flags_deploys(auto_fix=True, sw=sw)   # one job a round: the overdue sweep first; its lines name no due task
    assert calls == [['deploy', 'intest', '-Apply']] and jsonio.read_tracking()['tasks']['T2'].get('inTestDue')
    res = deploys.supervise_flags_deploys(auto_fix=True, sw=sw)
    assert calls[1:] == [['deploy', 'intest', '-Apply', '-Task', 'T1,T2']]
    acts = [r['what'] for r in res if r.get('level') == 'ACT']
    assert acts == ["LIVE NOT IN TEST O1: status 'Open', every MR live on stage, not promoted", 'LIVE NOT IN TEST T2: every MR live, still promoted: could not set status: 500']
    watch = [r['what'] for r in res if r.get('level') == 'WATCH']
    assert 'STATUS T3: tracker view failed: 503' in watch   # a read error proves nothing live
    assert any(w.startswith("ON HOLD H1: status 'blocked'") for w in watch)
    tk = jsonio.read_tracking()['tasks']
    assert tk['T1'].get('inTestDue') and tk['T2'].get('inTestDue')   # T1 waits on its deploy; T2's error makes it due again
    deploys.supervise_flags_deploys(auto_fix=True, sw=sw)   # inside both intervals: nothing runs
    assert len(calls) == 2
