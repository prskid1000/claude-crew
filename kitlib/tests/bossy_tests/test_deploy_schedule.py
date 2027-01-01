"""deploy schedule (bossy/lib/deploy_schedule.py): manual targets, gates, watch, parallel mode, start pattern, an ssh run's own clock. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-schedule. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, time, types
import os.path as osp

import pytest


def test_schedule_manual_target_gates_nothing(kit_env, kit_conf, capsys):
    """deploy schedule: a target only a person deploys (awsStack, no template; ssh, no command or branch) is left out on a MANUAL line and never gates its consumer."""
    from bossy.lib import deploy_schedule as ds
    kit_conf({'repos': [{'name': 'svc', 'role': 'producer', 'deploys': [{'target': 'env-a', 'awsStack': 'stack-a'}]},
                        {'name': 'web', 'role': 'consumer', 'deploys': [{'target': 'env-a', 'branch': 'stage'}]}]})
    ds.schedule(['env-a'], [], [], [], [], '', '', json_=True)
    doc = json.loads(capsys.readouterr().out)
    assert [(i['name'], i['gates']) for i in doc['items']] == [('web', [])] and [(x['name'], x['manual']) for x in doc['leftOut']] == [('svc', True)]
    assert ds.manual_why({'target': 'env-a', 'awsStack': 'stack-a', 'template': 'stack.yml'}) == ''
    assert ds.manual_why({'target': 'e', 'ssh': {'host': 'h'}}) and not ds.manual_why({'target': 'e', 'ssh': {'host': 'h'}, 'branch': 'b'})   # ssh: a command or a merge branch


def test_watch_skip_lifts_the_gate(kit_env, capsys):
    """deploy watch -Finished <name>=skipped -Note <why>: its consumer starts; recorded as skipped, never success.
    A strict gate (breaking migration) waits for the producer's success, never its predicted clock; a p50 edge starts on it."""
    import datetime, os.path as osp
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
    import datetime, os.path as osp
    from types import SimpleNamespace as NS
    from _kit import jsonio, log, paths
    from bossy.lib import deploy_plan, deploy_schedule as ds, deploy_supervise, deploys, waits
    full, old = 'abc123'.ljust(40, '0'), 'd' * 40
    kit_conf({'repos': [{'name': 'mc', 'deploys': [{'target': 'env-s', 'branch': 'staging/x', 'ssh': {'host': 'u@box', 'shaFile': '/srv/mc/.sha', 'repoDir': '/srv/mc'}},
                                                   {'target': 'env-c', 'branch': 'main-c', 'job': 'deploy*'}, {'target': 'env-m', 'manual': True}]}]})
    from pokey.lib import deployed
    marks, live = [], []
    with monkeypatch.context() as mp:
        mp.setattr(deploys.util, 'kit_cmd', lambda *a, **k: NS(out='WORD config (deploy env-s): auto', code=0))
        mp.setattr(deploy_supervise, 'auto_word', lambda t: True)
        mp.setattr(deployed, '_merge', lambda a, push=False: live.append(deploy_plan.deploy_running('env-s')) or 'MERGED mc!7')   # in flight: its running file reads alive
        mp.setattr(ds, 'mark_run', lambda *a: marks.append(a))
        assert deploys.deploy_run('env-s', 'mc', [], '', '') == 0
        assert 'DEPLOY mc -> env-s (ssh): MERGED mc!7' in (o := capsys.readouterr().out) and 'Next: bossy.py deploy watch -Env env-s -Started mc=<merge sha>' in o and not marks
        assert live == [True] and not deploy_plan.deploy_running('env-s')
        mp.setattr(deployed, '_merge', lambda a, push=False: 1 / 0)
        assert deploys.deploy_run('env-s', 'mc', [], '', '') == 1 and 'FAILED mc -> env-s' in capsys.readouterr().out
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-s.json')
    it = {'target': 'env-s', 'kind': 'ssh', 'branch': 'staging/x', 'checkout': '', 'mrs': [], 'gates': [], 'status': 'running', 'startedAt': '2026-11-27T10:00:00+05:30'}
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'py', 'repo': 'py'}, {**it, 'name': 'mc', 'repo': 'mc'}]}))
    assert ds.watch(['env-s'], ['env-s=abc'], [], 0) == 2   # a target with two items: refused, its item names listed
    ds.mark_run('env-s', 'py', '2026-12-02T18:00:00+05:30', True)
    got = []
    monkeypatch.setattr(log, 'write_log', lambda n, e, o: got.append(o) if n != 'params' else None)   # a slow git adds a params row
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
    row = {'repo': 'grp/mc', 'd': {'branch': 'main-c'}}
    with monkeypatch.context() as mp:   # the deploy job of an older run without the commit ran again later: a rollback, not live
        day = '2026-12-10T%s:00+05:30'
        runs = [{'sha': full, 'id': 9, 'status': 'success', 'updated_at': day % '10:05'}, {'sha': old, 'id': 8, 'status': 'success', 'updated_at': day % '11:01'}]
        jobs = lambda a: [{'name': 'deploy-stg', 'status': 'success', 'finished_at': day % ('10:04' if a['id'] == 9 else '11:00')}]
        real = ds.host.invoke
        mp.setattr(ds.host, 'invoke', lambda v, a, **k: runs if v == 'ci.runs' else jobs(a) if v == 'ci.jobs' else real(v, a))
        assert (back := deployed.commit_live('mc', 'env-c', 'abc123'))[0] == 'NOT-DEPLOYED' and 'rolled back' in back[1]
        assert deployed._ci_last({**row, 'd': {'branch': 'main-c', 'job': 'deploy*'}}, None)['at'] == datetime.datetime.fromisoformat(day % '11:00')
        both = ds.host.invoke
        mp.setattr(ds.host, 'invoke', lambda v, a, **k: ds.host._fail('x', True) if v == 'ci.jobs' and a['id'] == 8 else both(v, a))
        assert deployed.commit_live('mc', 'env-c', 'abc123')[0] == 'UNKNOWN'   # its jobs lost on the network: maybe a rollback
        mp.setattr(ds.host, 'invoke', both)
        runs[1]['updated_at'] = day % '09:00'
        assert deployed.commit_live('mc', 'env-c', 'abc123')[0] == 'DEPLOYED'
    with monkeypatch.context() as mp:   # a lost list is not "none"; a refused one or a CI without a job list says as before
        for verb, down, word in (('ci.jobs', True, 'UNKNOWN'), ('ci.jobs', False, 'NOT-DEPLOYED'), ('ci.runs', True, 'UNKNOWN'), ('ci.runs', False, 'NOT-DEPLOYED')):
            real = ds.host.invoke
            mp.setattr(ds.host, 'invoke', lambda v, a, real=real, **k: ds.host._fail('x', down) if v == verb else real(v, a))
            assert deployed.commit_live('mc', 'env-c', 'abc123')[0] == word, (verb, down)
            mp.setattr(ds.host, 'invoke', real)
        mp.setattr(ds.host, 'invoke', lambda v, a, **k: None)
        assert [deployed.run_deploy_kind({'kind': k, **row['d']}, 'isRunning', row) for k in ('ci-job', 'branch-mr')] == [None, None]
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
    tf = osp.join(paths.kit_path('cache', create=True), 'deploy-timings.json')
    jsonio.write_atomic(tf, json.dumps({'web|stage|deploy*|5': {'at': '2026-12-16T10:00:00+05:30'}}))   # an old-format row: read again once, then kept
    assert ds.history('web', {'target': 'env-s', 'branch': 'stage', 'kind': 'ci-job', 'job': 'deploy*'})[0]['total'] == 13.0
    assert jsonio.read_json(tf)['web|stage|deploy*|5']['v'] == 3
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
    for other, want in (({'status': 'pending'}, 'START api'), ({'status': 'failed', 'recorded': False}, 'FAILED api')):   # the same look also judges the other items
        jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'web', 'repo': 'web', 'kind': 'ci-job', 'job': 'deploy*', 'sha': full}, {**it, 'name': 'api', 'repo': 'api', 'kind': 'ci-job', 'mrs': [], 'gates': [], **other}]}))
        ds.watch(['env-s'], [], [], 0)
        assert 'NO JOB web' in (o := capsys.readouterr().out) and want in o and jsonio.read_json(f)['items'][0]['noJob'], o
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: [{'name': 'build', 'status': 'failed'}, {'id': 3, 'name': 'deploy-stg', 'status': 'skipped'}] if verb == 'ci.jobs' else [{**run, 'status': 'failed'}])
    ds.watch(['env-s'], [], [], 0)   # a build failed before the deploy job: FAILED, never NO JOB
    assert 'FAILED web -> env-s' in (o := capsys.readouterr().out) and 'NO JOB' not in o
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: jobs if verb == 'ci.jobs' else [run])
    assert ds.run_split('grp/mc', run, {})['total'] == 90.0   # no deploy job named: the whole pipeline, as before
    done = {**run, 'status': 'success'}
    assert ds.run_split('grp/mc', done, {'job': 'deploy*'}).get('v') == 3
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: None)   # its jobs could not be read: never cached as final
    assert 'v' not in ds.run_split('grp/mc', done, {'job': 'deploy*'})
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: jobs if verb == 'ci.jobs' else [run])
    jobs[1:1] = [{'name': 'deploy-rollback', 'status': 'manual'}]   # a never-started manual job is no live step
    assert ds.run_split('grp/mc', run, {'job': 'deploy*'})['total'] == 13.0 and ds.run_split('grp/mc', run, {'job': 'nope*'})['total'] == 90.0   # a job not in the run: the whole pipeline
    jobs[2]['status'] = 'failed'   # the deploy job failed while the pipeline still runs: FAILED now
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**it, 'name': 'web', 'repo': 'web', 'kind': 'ci-job', 'job': 'deploy*', 'sha': full}]}))
    web = {**it, 'name': 'web', 'repo': 'web', 'kind': 'ci-job', 'job': 'deploy*', 'sha': full}
    for down, st, old, want in ((True, 'failed', {}, 'running'), (True, 'running', {'noJob': 'old', 'pipeline': 4, 'jobIds': [3]}, 'running'), (False, 'failed', {}, 'failed'), (False, 'success', {}, 'success')):
        # its jobs lost on the network: asked again, an old NO JOB forgotten; no job list (Jenkins freestyle, a ci command): the pipeline decides
        jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [{**web, **old}]}))
        monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: (ds.host._fail('lost', down), None)[1] if verb == 'ci.jobs' else [{**run, 'status': st}])
        capsys.readouterr()
        ds.watch(['env-s'], [], [], 0)
        row = jsonio.read_json(f)['items'][0]
        assert (row['status'], 'noJob' in row, 'NO JOB' in capsys.readouterr().out, down and 'jobIds' in row) == (want, False, False, False), (down, st)   # nor the old pipeline's job ids
    jsonio.write_atomic(f, json.dumps({'envs': ['env-s'], 'items': [web]}))
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: jobs if verb == 'ci.jobs' else [run])
    capsys.readouterr()
    assert ds.watch(['env-s'], [], [], 0, json_=True) == 0
    assert 'FAILED web' in capsys.readouterr().out
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: [] if verb == 'ci.jobs' else [{**run, 'status': 'failed'}] * 5 + [{**run, 'status': sixth}])
    ra = {'repo': 'grp/mc', 'd': {'branch': 'main-c', 'job': 'deploy*'}}   # 10 asked, 5 judged: a sixth run counts nowhere
    sixth = 'success'
    assert deployed._ci_last(ra, None) is None
    sixth = 'running'
    assert deployed._ci_running(ra, None) is False
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: jobs if verb == 'ci.jobs' else [run])
    jobs[2]['status'] = 'success'
    # plan: not DEPLOYING once the deploy job is green; last deploy = that job's end
    assert deployed._ci_running(ra, None) is False and (deployed._ci_last(ra, None)['at'] - datetime.datetime.fromisoformat('2026-12-16T10:13:00+05:30')).total_seconds() == 0


@pytest.mark.parametrize('rows, status', [
    ([{'event': 'record', 'mrs': ['w!1']}], 'WAIT'), ([{'event': 'timing', 'repo': 'w', 'status': 'success'}], 'WAIT'), ([{'event': 'record', 'mrs': []}], 'WAIT'),
    ([{'event': 'timing', 'repo': 'w', 'status': 'failed'}], 'ASK'), ([{'event': 'skip', 'repo': 'w'}], 'ASK'), ([{'event': 'restart'}], 'ASK'),
    ([{'event': 'record', 'mrs': ['v!1']}, {'event': 'timing', 'repo': 'v', 'status': 'success'}], 'ASK')])
def test_only_a_deploy_of_its_own_repo_makes_a_repo_wait(kit_env, monkeypatch, capsys, rows, status):
    """N39: a failed, skipped or restarted deploy, or another repo's, counted as the last deploy: up to 4 hours of silent waiting."""
    from _kit import jsonio, log, paths
    from bossy.lib import deploy_plan
    monkeypatch.setenv('KIT_PARAM_DEPLOY_MININTERVALHOURS', '4')
    monkeypatch.setattr(deploy_plan.config, 'deploy_trigger', lambda t: 'ask')
    monkeypatch.setattr(deploy_plan.config, 'repos', lambda kit=None: [{'name': n, 'target': 'main', 'deploys': [{'target': 'stage'}]} for n in 'wv'])
    fx = paths.kit_path('deploys', create=True) + '/fx.json'
    jsonio.write_atomic(fx, json.dumps({'mrs': {'w!5': {'rows': [{'target': 'stage', 'state': 'NOT-DEPLOYED'}]}}}))
    for r in rows:
        log.write_log('deploy-log', r['event'], {'target': 'stage', **{k: v for k, v in r.items() if k != 'event'}})
    capsys.readouterr()
    deploy_plan.plan('plan', ['stage'], ['w!5'], '', '', '', True, fx, 14, True, 60)
    assert json.loads(capsys.readouterr().out)[0]['status'] == status


def test_a_migration_git_cannot_show_is_unknown_never_harmless(monkeypatch, tmp_path):
    from bossy.lib import deploy_schedule as ds
    fs = [f'db/changelog/{n}.xml' for n in range(150)]
    drop, bad = 120, None

    def git(*a, cwd=None, **k):
        three, names = [x for x in a if '...' in x], [x for x in a if x.endswith('.xml')]
        if '--name-only' in a:
            return types.SimpleNamespace(code=int(bad == ('three' if three else 'two')), out='\n'.join(fs))
        assert len(names) <= 100
        return types.SimpleNamespace(code=int(bad == 'text'), out='' if bad == 'text' else '\n'.join('+<dropTable/>' if n == fs[drop] else '+<createTable/>' for n in names))
    monkeypatch.setattr(ds.util, 'git', git)
    monkeypatch.setattr(ds.host, 'git_fetch', lambda *a: None)
    kind = lambda: ds.migration_kind(str(tmp_path), 'stage', 'origin/main')
    assert kind()['kind'] == 'breaking'   # in the second group of 100
    for bad in ('two', 'three', 'text'):
        assert (r := kind())['kind'] == '' and 'failed' in r['note'], bad
    bad, drop = None, -1000
    fs = fs[:3]
    monkeypatch.setattr(ds.util, 'git', lambda *a, **k: types.SimpleNamespace(code=0, out='\n'.join(fs) if '--name-only' in a else '+<createTable/>'))
    assert kind()['kind'] == 'additive'


def test_a_deploy_repaired_by_hand_frees_what_it_held(kit_env, capsys):
    from _kit import jsonio, paths
    from bossy.lib import deploy_schedule as ds
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-r.json')
    row = {'target': 'env-r', 'kind': 'ci-job', 'branch': 'stage', 'checkout': '', 'mrs': [], 'gates': []}
    items = [{**row, 'name': 'java', 'repo': 'java', 'status': 'failed', 'recorded': True}, {**row, 'name': 'web', 'repo': 'web', 'status': 'held', 'gates': [{'on': 'java', 'kind': 'live'}]}]
    for v, note in (('success', ''), ('skipped', 'not needed')):
        jsonio.write_atomic(f, json.dumps({'envs': ['env-r'], 'items': items}))
        assert ds.watch(['env-r'], [], [f'java={v}'], 0, note=note) == 1
        assert 'START web -> env-r now' in (o := capsys.readouterr().out) and 'all finished' not in o, v
    jsonio.write_atomic(f, json.dumps({'envs': ['env-r'], 'items': items}))
    ds.watch(['env-r'], [], [], 0)
    assert 'all finished' not in (o := capsys.readouterr().out) and '-Finished <name>=success' in o   # held: not finished


def test_a_deploy_job_played_again_counts_from_its_own_start_and_teaches_nothing(kit_env, monkeypatch):
    from bossy.lib import deploy_schedule as ds
    run = {'id': 5, 'sha': 'a' * 40, 'status': 'success', 'created_at': '2026-12-16T10:00:00Z', 'updated_at': '2026-12-16T13:00:00Z'}
    job = {'name': 'deploy-stg', 'status': 'success', 'created_at': '2026-12-16T10:00:00Z', 'finished_at': '2026-12-16T12:58:00Z'}
    kind = 'gitlab'
    monkeypatch.setattr(ds.host, 'host_type', lambda: kind)
    monkeypatch.setattr(ds.host, 'invoke', lambda verb, a, **k: [job] if verb == 'ci.jobs' else [run])
    row = {'target': 'env-s', 'branch': 'stage', 'kind': 'ci-job', 'job': 'deploy*'}
    assert ds.run_split('g/w', run, row)['total'] == 178.0 and 'again' not in ds.run_split('g/w', run, row)
    job['created_at'] = '2026-12-16T12:50:00Z'
    assert (s := ds.run_split('g/w', run, row))['total'] == 8.0 and s['again']
    assert ds.history('web', row) == []
    kind = 'github'   # its jobs are made one after another: only a new attempt is a repeat
    assert 'again' not in ds.run_split('g/w', run, row)
    run.update(run_attempt=2, run_started_at='2026-12-16T12:48:00Z')
    assert ds.run_split('g/w', run, row)['total'] == 10.0


@pytest.fixture
def two_servers(kit_env, monkeypatch, capsys):
    """plan(): the states of a repo with two servers; a request for one MR of no tracked task."""
    from _kit import jsonio, paths
    from bossy.lib import deploy_plan as dp
    monkeypatch.setattr(dp.config, 'deploy_trigger', lambda t: 'ask')
    monkeypatch.setattr(dp.config, 'repos', lambda kit=None: [{'name': 'w', 'target': 'main', 'deploys': [{'target': t} for t in ('s1', 's2')]}])
    d = paths.kit_path('deploys', create=True)
    jsonio.write_atomic(d + '/fx.json', json.dumps({'mrs': {'w!5': {'rows': [{'target': t, 'state': 'NOT-DEPLOYED'} for t in ('s1', 's2')]}}}))
    jsonio.write_atomic(d + '/pending.json', json.dumps({'requests': [{'at': paths.kit_stamp(), 'run': 'r', 'mrs': ['w!5']}]}))

    def plan(fx=True):
        capsys.readouterr()
        dp.plan('plan', [], [], '', '', '', True, d + '/fx.json' if fx else '', 14, True, 60)
        return {p['target']: p for p in json.loads(capsys.readouterr().out)}
    return types.SimpleNamespace(plan=plan, dp=dp, pending=lambda: jsonio.read_json(d + '/pending.json')['requests'])


@pytest.mark.parametrize('mrs', [['w!5'], []])
def test_a_request_waits_until_every_server_of_its_repo_is_recorded(two_servers, mrs):
    e = two_servers
    rec = lambda t: e.dp.plan('record', [t], mrs, '', '', 'me', False, '', 14, True, 60)
    assert [p['status'] for p in e.plan().values()] == ['ASK', 'ASK']
    rec('s1')
    got = e.plan()
    assert [len(got[t]['mrs']) for t in ('s1', 's2')] == [0, 1]
    e.dp.plan('request', [], ['w!5'], 'r', '', '', False, '', 14, True, 60)   # asked again after one server: planned, not 'already requested'
    assert [len(p['mrs']) for p in e.plan().values()] == [1, 1]
    rec('s1')
    rec('s2')
    assert e.pending() == []


@pytest.mark.parametrize('mrs, feeds, by_branch, left', [(['w!5'], ['s1'], ['s1', 's2'], 0), (['w!5'], [], [], 1), (['w!5'], [], ['s1', 's2'], 0), ([], [], ['s1', 's2'], 0)])   # a feature branch may reach the other server later, docs never
def test_a_request_waits_only_for_the_servers_its_mr_feeds(two_servers, monkeypatch, mrs, feeds, by_branch, left):
    e = two_servers
    monkeypatch.setattr(e.dp, 'mr_deploy_targets', lambda *a, no_paths=False, **k: by_branch if no_paths else feeds)
    e.dp.plan('record', ['s1'], mrs, '', '', 'me', False, '', 14, True, 60)
    assert len(e.pending()) == left


def test_a_running_state_that_cannot_be_read_is_unknown_never_an_ask(two_servers, monkeypatch):
    from pokey.lib import deployed
    e = two_servers

    def kind(d, v, ka):
        if v == 'isRunning' and d['target'] == 's1' or v == 'lastDeploy' and d['target'] == 's2':
            raise OSError('login refused')
    rows, read = [{'target': t, 'state': 'NOT-DEPLOYED'} for t in ('s1', 's2')], deployed.run_deploy_kind
    monkeypatch.setattr(deployed, 'run_deploy_kind', kind)
    monkeypatch.setattr(e.dp, '_probe_plan', lambda cand, repos, targets, t_of, days, sec, j, out, fail: out.update({m: rows for m in cand}) or {})
    monkeypatch.setattr(e.dp, 'mr_deploy_targets', lambda *a, **k: ['s1', 's2'])
    monkeypatch.setattr(e.dp, 'mr_tb_memo', dict)
    monkeypatch.setattr(e.dp, 'mr_target_branch', lambda *a: 'main')
    monkeypatch.setattr(e.dp, 'plan_riding', lambda *a: None)
    got = e.plan(fx=False)
    assert got['s1']['status'] == 'UNKNOWN' and 'login refused' in got['s1']['why'] and got['s2']['status'] == 'ASK'
    monkeypatch.setattr(deployed, 'run_deploy_kind', read)   # the real handlers: a failed read gives None; a kind with no such check is no failure
    monkeypatch.setattr(deployed.host, 'invoke', lambda *a, **k: None)
    monkeypatch.setattr(e.dp.config, 'repos', lambda kit=None: [{'name': 'w', 'target': 'main', 'deploys': [{'target': 's1', 'branch': 'stage', 'job': 'd'}, {'target': 's2', 'manual': 'ring ops'}]}])
    got = e.plan(fx=False)
    assert got['s1']['status'] == 'UNKNOWN' and 'no answer' in got['s1']['why'] and got['s2']['status'] == 'ASK'

    def late(d, v, ka):   # the first read gave none, the second raised
        if v == 'lastDeploy':
            raise OSError('spawn failed')
    monkeypatch.setattr(deployed, 'run_deploy_kind', late)
    got = e.plan(fx=False)
    assert [got[t]['status'] for t in ('s1', 's2')] == ['UNKNOWN', 'ASK']


def test_a_busy_host_waits_instead_of_a_failed_deploy(kit_env, kit_conf, monkeypatch, capsys):
    """N417: a deploy to a busy host sat 22 min in its own job, then counted as a plain FAILED. The busy check now runs before each start,
    and a failure on a busy host names it; a check without an answer starts nothing silently."""
    from _kit import jsonio, paths
    from bossy.lib import deploy_schedule as ds
    from pokey.lib import deployed
    kit_conf({'repos': [{'name': 'api', 'deploys': [{'target': 'env-h', 'branch': 'stage', 'ssh': {'host': 'h1', 'busy': 'ps | grep turn'}}]}]})
    f = osp.join(paths.kit_path('deploys', create=True), 'schedule-env-h.json')
    row = {'name': 'api', 'repo': 'api', 'target': 'env-h', 'kind': 'ci-job', 'branch': 'stage', 'checkout': '', 'mrs': [], 'status': 'pending', 'gates': []}
    plan = lambda **k: jsonio.write_atomic(f, json.dumps({'envs': ['env-h'], 'decision': '', 'pin': '', 'maxParallel': 0, 'items': [{**row, **k}]}))
    says, asked = [], []
    monkeypatch.setattr(deployed, 'bounded_ssh', lambda args, sec: asked.append((args, sec)) or says[min(len(asked), len(says)) - 1])

    def watch(answers, minutes=0):
        says[:], asked[:] = answers, []
        ds.watch(['env-h'], [], [], minutes)
        return capsys.readouterr().out
    busy = ['BUSY=1', 'LIVE=turn 7']
    for answer, want in ((busy, 'start when its host is free'), (['IDLE=1'], 'start now')):   # the first start too
        says[:], asked[:] = [answer], []
        ds.schedule(['env-h'], [], [], [], [], '', '')
        out = capsys.readouterr().out
        assert f'api -> env-h: {want}' in out and ('HOST BUSY env-h' in out) == (answer is busy), out
    plan()
    out = watch([busy])
    assert re.search(r'HOST BUSY env-h, retry \d\d:\d\d: live work on h1 \(turn 7\)', out) and 'START' not in out and len(asked) == 1 and asked[0][1] <= 60 and 'h1' in asked[0][0], out
    assert jsonio.read_json(f)['items'][0]['status'] == 'pending'
    from crafty.lib import process_gates
    now = [time.time()]
    monkeypatch.setattr(ds, 'time', types.SimpleNamespace(time=lambda: now[0], strftime=time.strftime, localtime=time.localtime))
    monkeypatch.setattr(process_gates, 'wait_backoff', lambda *a: now.__setitem__(0, now[0] + 30))
    out = watch([busy, ['IDLE=1']], 30)   # one watch looks again at the retry time and starts it
    assert 'START api -> env-h now' in out and 'HOST BUSY' not in out and len(asked) == 2, out
    out = watch([['CHECKFAIL=127 1']])
    assert 'START api' in out and 'busy check' in out and '127 1' in out, out
    assert 'busy check' in watch([[]])   # no answer
    plan(status='failed', recorded=False, startedAt='2026-12-30T10:00:00+00:00', finishedAt='2026-12-30T10:22:36+00:00')
    out = watch([busy])
    assert 'HOST BUSY env-h, retry' in out and 'failed after 22.6 min' in out and not out.startswith('FAILED'), out
    plan(status='failed', recorded=False, startedAt='2026-12-30T10:00:00+00:00', finishedAt='2026-12-30T10:22:36+00:00')
    assert watch([['IDLE=1']]).startswith('FAILED api -> env-h after 22.6 min')
