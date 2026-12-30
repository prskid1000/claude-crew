"""deploys (bossy/lib/deploys.py, deploy_intest.py, deploy_plan.py, deploy_supervise.py): the plan's riding MRs, deploy intest on fix MRs, auto deploys due past the lag,
the split modules' re-exports. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploys. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, types
import os.path as osp

import pytest

from _kit.proc import ExeResult


def test_plan_lists_riding_mrs_tracked_or_not(kit_env, monkeypatch):
    """deploy plan riding: every MR of the first-parent log between the deploy branch and the pin, tracked or not."""
    from bossy.lib import deploy_plan, util
    seen = []
    log = ('\x1eMerge branch \'fix-totals\' into \'main\'\n\nfix: totals (#34)\n\nCloses #34\n\nSee merge request grp/svc!12\n'
           '\x1eFix the totals (#78)\n\n\x1eMerge pull request #56 from x/y\n\x1eSync\n\nMerge pull request #57 from x/z\n\x1ePlain commit\n')
    monkeypatch.setattr(util, 'git', lambda *a, cwd=None, **k: seen.append(a) or ExeResult(0, log, ''))
    monkeypatch.setattr('_kit.host.host_type', lambda *a, **k: 'gitlab')
    got = deploy_plan.riding_mrs('svc', '/co', 'stage', 'abc123', {'svc!12'})   # GitLab: '(#N)' is an issue, never an MR
    assert [(x['mr'], x['tracked']) for x in got] == [('svc!12', True)]
    assert seen[0][:2] == ('log', '--first-parent') and seen[0][-1] == 'origin/stage..abc123'
    got = deploy_plan.riding_mrs('svc', '/co', 'stage', 'abc123', set(), github=True)   # each host's own text: a GitLab line is no PR, a body merge line is
    assert [x['mr'] for x in got] == ['svc!78', 'svc!56', 'svc!57']
    # a deploy with paths: only the MRs whose main-line diff touches them ride (an HM app MR never rides the RM app build)
    log = '\x1eMerge a\n\nSee merge request grp/svc!21\n\x1f\nhm/app/x.ts\n\x1eMerge b\n\nSee merge request grp/svc!22\n\x1f\nrm/app/y.ts\n'
    got = deploy_plan.riding_mrs('svc', '/co', 'stage', 'abc123', set(), dep={'paths': ['rm/app/**']})
    assert [x['mr'] for x in got] == ['svc!22'] and '--name-only' in seen[-1]


def test_live_plan_reads_each_deploy_row_in_order(kit_env, monkeypatch, capsys):
    """The live plan's side-by-side reads: isRunning before lastDeploy per row, a row that fails is no deploy, an unanswered scope check is said."""
    from _kit import host, log
    from bossy.lib import deploy_plan, deploys, util
    from pokey.lib import deployed
    asked = []

    def kind(d, verb, a=None):
        asked.append((d['target'], verb))
        if d['target'] == 'env-b':
            raise RuntimeError('host down')
        return True if verb == 'isRunning' else {'at': '2026-12-25T01:00:00Z', 'source': 'host'}
    monkeypatch.setattr(deploys, '_MR_TB', {})
    monkeypatch.setattr(deploy_plan.config, 'repos', lambda kit=None: [{'name': 'w', 'target': 'main', 'deploys': [{'target': 'env-a'}, {'target': 'env-b'}]}])
    monkeypatch.setattr(deploy_plan, '_probe_plan', lambda cand, repos, targets, t_of, days, sec, js, rows, fail: rows.update(
        {'w!5': [{'mr': 'w!5', 'target': t, 'state': 'NOT-DEPLOYED'} for t in targets]}) or {})
    monkeypatch.setattr(deploy_plan, 'plan_riding', lambda *a: None)
    monkeypatch.setattr(host, 'invoke', lambda verb, a=None, **k: {'target_branch': 'main'})
    monkeypatch.setattr(deployed, 'run_deploy_kind', kind)
    monkeypatch.setattr(util, 'kit_cmd', lambda *a, **k: ExeResult(-1, '', 'timed out', True))
    log.write_log('scope-log', 'area', {'mr': 'w!5', 'globs': ['src/**']})
    deploy_plan.plan('plan', [], ['w!5'], '', '', '', True, None, 14, True, 60)
    o = capsys.readouterr()
    a, b = json.loads(o.out)
    assert (a['status'], a['lastSource'], a['scopeUnchecked']) == ('DEPLOYING', 'host', 1) and b['status'] != 'DEPLOYING' and not b['last']
    assert [v for t, v in asked if t == 'env-a'] == ['isRunning', 'lastDeploy'] and ('env-b', 'lastDeploy') not in asked
    assert 'OUT-OF-AREA not checked for 1 MR(s)' in o.err


def test_ancestry_fetches_the_deploy_branches_only(kit_env, tmp_path, monkeypatch):
    """12-25: one stacked MR's deleted target in the fetch list failed the whole fetch, so every MR was judged on an old deploy branch."""
    from _kit import host, proc
    from bossy.lib import deploys
    fetched, asked = [], []
    monkeypatch.setattr(host, 'merged_since', lambda p, after, *a: asked.append(after) or {'7': {'iid': 7, 'sha': 'c7', 'target_branch': 'gone-branch'}})
    monkeypatch.setattr(host, 'git_fetch', lambda d, timeout, refs: fetched.append(refs))
    monkeypatch.setattr(host, 'invoke', lambda verb, a: [{'id': 1, 'sha': 'dep1'}] if verb == 'ci.runs' else [{'name': 'ship', 'status': 'success'}])
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: ExeResult(0, 'c7 commit 9\n' if a[0] == 'cat-file' else '', ''))
    repo = {'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'env-s', 'branch': 'stage', 'job': 'ship'}]}
    assert list(deploys.deployed_by_ancestry(['svc!7'], [repo], ['env-s'])) == ['svc!7|env-s'] and fetched == [['stage']]
    monkeypatch.setattr(host, 'merged_since', lambda p, after, end: asked.append(after) or {})   # a later plan: only since the last whole read
    assert list(deploys.deployed_by_ancestry(['svc!7'], [repo], ['env-s'])) == ['svc!7|env-s'] and asked[1] > asked[0]   # the kept MR counts


def test_ancestry_keeps_only_a_whole_merge_read(kit_env, tmp_path, monkeypatch):
    """landed-<repo>.json: written after a whole read only; a refused write, a cut read or a bad file never ends the plan."""
    import time
    from _kit import host, jsonio, paths, proc
    from bossy.lib import deploys, util
    pages, after = [], []
    ago = lambda **k: (util.now() - datetime.timedelta(**k)).strftime('%Y-%m-%dT%H:%M:%SZ')

    def invoke(verb, a, **k):
        if verb != 'mr.list':
            return [{'id': 1, 'sha': 'dep1'}] if verb == 'ci.runs' else [{'name': 'ship', 'status': 'success'}]
        after.append(a['updated_after'])
        return pages[0](a['page'])
    monkeypatch.setattr(host, 'invoke', invoke)
    monkeypatch.setattr(host, 'git_fetch', lambda *a: None)
    monkeypatch.setattr(proc, 'git', lambda d, *a, **k: ExeResult(0, 'c7 commit 9\n' if a[0] == 'cat-file' else '', ''))
    repo = {'name': 'svc', 'checkout': str(tmp_path), 'deploys': [{'target': 'env-s', 'branch': 'stage', 'job': 'ship'}]}
    keep = osp.join(paths.kit_path('deploys', create=True), 'landed-svc.json')
    plan = lambda f, sec=30: pages.__setitem__(slice(None), [f]) or list(deploys.deployed_by_ancestry(['svc!7'], [repo], ['env-s'], until=util.now() + datetime.timedelta(seconds=sec)))
    one = lambda pg: [{'iid': 7, 'sha': 'c7'}]
    for cut in (lambda pg: host._fail('lost'), lambda pg: {}['raised'], lambda pg: [{'iid': pg * 1000 + i, 'sha': 'c'} for i in range(100)],
                lambda pg: time.sleep(1.2) or one(pg)):
        plan(cut, 1)
        assert not osp.exists(keep)
    for kept in ({'after': ago(days=5), 'shas': {}}, {'after': ago(days=40), 'shas': {}}, {'after': ago(days=16), 'shas': 'text'}):
        jsonio.write_atomic(keep, json.dumps({**kept, 'at': ago(minutes=1)}))
        assert plan(one) == ['svc!7|env-s'] and ago(days=16) < after[-1] < ago(days=14)   # the whole window again
        assert jsonio.read_json(keep)['at'] < ago(minutes=5)
    monkeypatch.setattr(jsonio, 'write_atomic', lambda *a, **k: (_ for _ in ()).throw(PermissionError('held')))
    assert plan(one) == ['svc!7|env-s']


@pytest.mark.parametrize('host_rows, later, said', [
    ([('w!21', 'fix: later (CU-U1)')], 'NOT-DEPLOYED', 'WAIT  U1  w!21 not live on: any test env'),
    ([('w!21', 'fix: later (CU-U1)')], 'DEPLOYED', 'MARKED  U1'),
    ([('w!21', 'fix: another task (CU-U12)')], 'NOT-DEPLOYED', 'MARKED  U1'),
    ([('w!20', 'fix: recorded (CU-U1)'), ('w!22', 'fix: taken off (CU-U1)')], 'NOT-DEPLOYED', 'MARKED  U1'),
    (None, 'DEPLOYED', 'WAIT  U1  its merged MRs were not read'),
    (None, '', 'WAIT  U1  its merged MRs were not read'),
    ([], 'SLOW', 'MARKED  U1')], ids=['not-live', 'live', 'other-tag', 'known', 'host-down', 'host-down-none-recorded', 'first-probe-took-the-budget'])
def test_intest_checks_merged_mrs_the_record_lacks(failed_task, monkeypatch, capsys, host_rows, later, said):
    """A task that would move: a merged MR with its tag that its record lacks must be live too; no search for a task that waits anyway."""
    from _kit import jsonio
    from bossy.lib import deploy_intest
    _, _, sets = failed_task
    jsonio.update_tracking(lambda t: t['tasks'].update({'U1': {'task': 'U1', 'mrs': ['w!20'] if later else [], 'done': True, 'removed': [{'mr': 'w!22'}]},
                                                        'U2': {'task': 'U2', 'mrs': ['w!30'], 'done': True}}))
    asked, state = [], {'w!20': 'DEPLOYED', 'w!30': 'NOT-DEPLOYED'}

    class _Child:
        def __init__(self, skill, args):
            self.out, self.err = [json.dumps({'mr': m, 'state': state.get(m, later), 'target': 'stage'}) for m in args[2].split(',')], []

        def wait(self, cap):
            clock[0] += 9999 if later == 'SLOW' else 1
            return True
    clock = [1000.0]
    monkeypatch.setattr(deploy_intest, 'time', types.SimpleNamespace(time=lambda: clock[0]))

    def invoke(verb, a=None, no_memo=False):
        if verb != 'mr.list':
            return {}
        asked.extend([a['search']] if 'search' in a else [])
        return None if host_rows is None else [{'iid': r.split('!')[1], 'title': t, 'source_branch': 'x', 'state': 'merged'} for r, t in host_rows]
    monkeypatch.setattr(deploy_intest, 'Child', _Child)
    monkeypatch.setattr(deploy_intest.host, 'invoke', invoke)
    monkeypatch.setattr(deploy_intest.config.conf(), 'tracker_repos', ['w'])
    monkeypatch.setattr(deploy_intest.config.conf(), 'tracker_tag', 'CU-')
    deploy_intest.mark_in_test(apply=True, task=['U1', 'U2'])
    o = capsys.readouterr().out
    assert said in o and (('U1', 'inTest', '') in sets) == said.startswith('MARKED'), o
    assert 'WAIT  U2' in o and asked == ['CU-U1']


@pytest.mark.parametrize('down', [False, True])
def test_intest_sweep_views_only_what_may_move(failed_task, kit_conf, monkeypatch, capsys, down):
    """A sweep's closed and in-test tasks come from one read; any other task, and each one when that read fails, is viewed."""
    from _kit import clock, jsonio, tracker
    from bossy.lib import deploy_intest
    st, _, _ = failed_task
    kit_conf({'trackerLists': ['L']})
    ids = [f'D{n}' for n in range(25)]
    now = {**dict.fromkeys(ids, 'closed'), 'D0': 'promoted', 'D1': 'in test'}   # D2: not in the read
    st.update(now)
    jsonio.update_tracking(lambda t: t['tasks'].update({i: {'task': i, 'mrs': [], 'done': True, 'doneAt': clock.stamp()} for i in ids}))
    viewed, view = [], tracker.get_task

    def bulk(verb, a=None):
        if down:
            raise RuntimeError('cut after 0 tasks')
        return [{'id': i, 'name': i, 'status': s, 'list': 'L'} for i, s in now.items() if i != 'D2']
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: viewed.append(i) or view(i))
    monkeypatch.setattr(tracker, 'tr_can', lambda c: c == 'updated')
    monkeypatch.setattr(tracker, 'tr_a', bulk)
    monkeypatch.setattr(tracker, 'get_tasks', lambda *a: [])
    monkeypatch.setattr(deploy_intest.host, 'invoke', lambda *a, **k: {})
    deploy_intest.mark_in_test()
    o = capsys.readouterr()
    assert {i for i in viewed if i in ids} == (set(ids) if down else {'D0', 'D2'}) and ('each task is viewed' in o.err) == down
    assert "SKIP  D1  status 'in test'" in o.out and "SKIP  D9  status 'closed'" in o.out


def test_intest_moves_a_failed_task_on_its_fix_mrs(failed_task, monkeypatch, capsys):
    """deploy intest: a failed task whose fix MRs are live moves to inTest; every skipped task is printed with its reason."""
    from _kit import jsonio, paths, tracker
    from bossy.lib import deploy_intest, deploy_plan
    st, mrs, sets = failed_task
    jsonio.update_tracking(lambda t: t['tasks'].update({'F2': {'task': 'F2', 'mrs': ['w!3'], 'done': False}}))
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routedMrs=['w!2']))
    st['F2'] = 'failed testing'

    class _Child:
        def __init__(self, skill, args):
            self.out, self.err = [json.dumps({'mr': m, 'state': 'DEPLOYED', 'target': 'stage'}) for m in args[2].split(',')], []

        def wait(self, cap):
            return True
    monkeypatch.setattr(deploy_intest, 'Child', _Child)
    monkeypatch.setattr(deploy_intest.host, 'invoke', lambda *a, **k: {})
    monkeypatch.setattr(tracker, 'me', lambda: None)
    deploy_intest.mark_in_test(apply=True, task=['F1', 'F2'])
    o = capsys.readouterr().out
    assert ('F1', 'inTest', '') in sets and 'MARKED  F1' in o and 'w!2 on stage' in o
    assert "SKIP  F2  status 'failed testing'" in o and 'no fix MR marked' in o
    st['F1'] = 'failed testing'   # fails again: its old fix MR is retired, never moves it twice
    deploy_intest.mark_in_test(apply=True, task=['F1'])
    assert 'MARKED' not in capsys.readouterr().out and jsonio.read_tracking()['tasks']['F1']['fixedMrs'] == ['w!2']
    # only a fix MR merged after the newest failing QA result (or its parent's) moves it; an unread one never
    qa = lambda t, *rs: jsonio.update_task_index(t, lambda x: x.update(envRuns=[{'env': 'stage', 'fail': f, 'tested': at} for f, at in rs]))
    merged = {'2': '2026-01-02T10:00:00Z', '21': '2026-01-04T10:00:00Z'}
    rows = jsonio.read_tracking()['tasks']
    put = lambda i, f, **k: jsonio.update_tracking(lambda t: t['tasks'].update({i: {'task': i, 'mrs': f, 'done': True, **k}}))
    with monkeypatch.context() as mp:
        mp.setattr('bossy.lib.track.proj_path', lambda r: r)
        mp.setattr(deploy_intest.host, 'invoke', lambda op, a=None, **k: {'state': 'merged', 'merged_at': merged[str(a['n'])]} if op == 'mr.get' else {})
        qa('F1', (1, '2026-01-03T15:30:00+05:30'), (0, '2026-01-05T10:00:00Z'))
        jsonio.update_task_index('K1', lambda x: x.update(parent='F1'))
        off = tracker.status_off
        for id_, was in (('F1', 'failed testing'), ('K1', 'failed testing'), ('F1', 'in progress')):
            mp.setattr(tracker, 'status_off', lambda r, *a, w=was: r in ('promoted', 'review') if w == 'in progress' else off(r, *a))
            for fixes, moves in ((['w!2'], False), (['w!22'], False), (['w!2', 'w!21'], True)):
                st[id_] = was
                put(id_, fixes, routedMrs=fixes)
                deploy_intest.mark_in_test(apply=True, task=[id_])
                o = capsys.readouterr().out
                assert (f'MARKED  {id_}' in o) == moves == (st[id_] == 'inTest') and (moves or was == 'in progress' or 'no fix MR marked' in o), o
        mp.setattr(tracker, 'status_off', off)
        for mrs, live in ((['w!2'], False), (['w!21'], True)):   # same for LIVE
            st['F1'] = 'in progress'
            put('F1', mrs, liveOn=['stage'])
            deploy_intest.mark_in_test(apply=True, task=['F1'])
            assert ('LIVE  F1' in (o := capsys.readouterr().out)) == live and (live or 'no fix MR marked' in o), o
    st['F1'] = 'failed testing'
    qa('F1')
    jsonio.update_tracking(lambda t: t['tasks'].update(rows))
    # live only on a production target: a deploys[].inTest one moves it, another one never
    jsonio.update_tracking(lambda t: t['tasks'].update({'C1': {'task': 'C1', 'mrs': ['w!95'], 'done': False}}))

    class _Crit(_Child):
        def __init__(self, skill, args):
            self.out, self.err = [json.dumps({'mr': 'w!95', 'state': 'DEPLOYED', 'target': 'crit'})], []
    was = (deploy_intest.no_test_rx, deploy_intest.intest_targets)
    monkeypatch.setattr(deploy_intest, 'Child', _Crit)
    monkeypatch.setattr(deploy_intest, 'no_test_rx', lambda lanes=False, intest=False: '^()$' if intest else '^(crit)$')
    for hot, moved in ((set(), False), ({'crit'}, True)):
        monkeypatch.setattr(deploy_intest, 'intest_targets', lambda h=hot: h)
        deploy_intest.mark_in_test(apply=True, task=['C1'])
        assert ('MARKED  C1' in (o := capsys.readouterr().out)) == moved and (not moved or 'w!95 on crit' in o)
    monkeypatch.setattr(deploy_intest, 'Child', _Child)
    monkeypatch.setattr(deploy_intest, 'no_test_rx', was[0])
    monkeypatch.setattr(deploy_intest, 'intest_targets', was[1])
    # n/a on every test target moves it only when no product target owns its files (a product with no deploys[] row builds nothing)
    from bossy.lib import deploys
    jsonio.update_tracking(lambda t: t['tasks'].update({'N1': {'task': 'N1', 'mrs': ['w!96'], 'done': True}}))

    class _NA(_Child):
        def __init__(self, skill, args):
            self.out, self.err = [json.dumps({'mr': 'w!96', 'state': 'N/A', 'target': 'stage'})], []
    cv = deploy_intest.config.value
    with monkeypatch.context() as mp:
        mp.setattr(deploy_intest, 'Child', _NA)
        mp.setattr(deploy_intest.config, 'value', lambda k, d=None, kit=None: [{'pathRegex': '^app/', 'targetRegex': '^app-', 'label': 'app env'}] if k == 'productTargets' else cv(k, d, kit))
        app = [{'target': 'app-stage', 'branch': 'app', 'paths': ['app/src/**']}]   # the product has a row whose paths leave the file out: moves
        for f, extra, moved, why, cut in (('app/x.ts', [], False, 'not live on: app env', 0), ('docs/x.md', [], True, 'n/a on every test target', 0),
                                          ('app/x.ts', app, True, 'n/a on every test target', 0), ('', [], False, 'not live on: any test env', 0),
                                          ('docs/x.md', [], False, 'not live on: any test env', 1)):   # '': lookup failed; cut: overflowed list (rows without paths)
            base = {'target': 'stage', 'branch': 'stage', **({'paths': ['web/**']} if f and not cut else {})}
            mp.setattr(deploy_intest.config, 'repos', lambda kit=None, e=extra, b=base: [{'name': 'w', 'deploys': [b] + e}])
            for mod in (deploy_intest, deploys):
                mp.setattr(mod, 'mr_changes', lambda c, f=f, k=cut: {'changes': [{'new_path': f}], 'overflow': bool(k)} if f else {})
            st['N1'] = 'promoted'
            deploy_intest.mark_in_test(apply=True, task=['N1'])
            o = capsys.readouterr().out
            assert ('MARKED  N1' in o) == moved and f'w!96 {why}' in o, o
    jsonio.update_tracking(lambda t: t['tasks']['F1'].update(routedMrs=['w!4']))
    monkeypatch.setattr(tracker, 'set_status', lambda *a, **k: 'SKIPPED: F1 kept: no inTest here')
    deploy_intest.mark_in_test(apply=True, task=['F1'])
    assert 'STALE F1  failed testing, fix MRs deployed' in capsys.readouterr().out
    # an MR tracked while the probe runs: the task waits for the next run, never moves on its older MRs
    jsonio.update_tracking(lambda t: t['tasks'].update({'L1': {'task': 'L1', 'mrs': ['w!7'], 'done': True}}))
    st['L1'] = 'promoted'

    class _Late(_Child):
        def __init__(self, skill, args):
            super().__init__(skill, args)
            jsonio.update_tracking(lambda t: t['tasks']['L1']['mrs'].append('w!8'))
    monkeypatch.setattr(deploy_intest, 'Child', _Late)
    deploy_intest.mark_in_test(apply=True, task=['L1'])
    assert 'WAIT  L1  w!8 tracked since this check began' in (o := capsys.readouterr().out) and 'KEPT  L1' not in o
    monkeypatch.setattr(deploy_intest, 'Child', _Child)
    # a named parent brings its promoted subtasks into the same probe; a done task live on a test env, never promoted: LIVE
    live = {'task': '', 'mrs': ['w!6'], 'done': True, 'liveOn': ['stage']}   # O2 failed testing, P2 follows its open subtask: no LIVE
    jsonio.update_tracking(lambda t: t['tasks'].update({'S1': {'task': 'S1', 'mrs': ['w!5'], 'done': True}, **{k: {**live, 'task': k} for k in ('O1', 'O2', 'P2')}}))
    st.update({'P1': 'promoted', 'S1': 'promoted', 'S2': 'in progress', 'O1': 'Open', 'O2': 'failed testing', 'P2': 'in progress'})
    subs = {'P1': [{'id': 'S1', 'status': 'promoted'}, {'id': 'S2', 'status': 'in progress'}], 'P2': [{'id': 'S2', 'status': 'in progress'}]}
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st[i], 'subtasks': subs.get(i, [])})
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': sets.append((i, s, back)) or 'ok')
    deploy_intest.mark_in_test(apply=True, task=['P1', 'O1', 'O2', 'P2'])
    o = capsys.readouterr().out
    assert ('S1', 'inTest', '') in sets and '  S2  ' not in o and "LIVE  O1  status 'Open', every MR live on stage, not promoted" in o
    assert 'LIVE  O2' not in o and 'LIVE  P2' not in o and "SKIP  P2  status 'in progress'" in o and "it follows its 1 open subtask(s): S2 'in progress'" in o
    # a held parent: HELD while an open subtask lags, never moved on its own; to inTest once every open subtask is in test
    st.update({'H1': 'blocked', 'S3': 'for test', 'S4': 'promoted', 'H2': 'paused'})
    subs['H1'] = [{'id': 'S3', 'status': 'for test'}, {'id': 'S4', 'status': 'promoted'}]
    deploy_intest.mark_in_test(apply=True, task=['H1', 'H2'])
    o = capsys.readouterr().out
    assert "HELD  H1  status 'blocked': open subtask(s) not in test: S4 'promoted'" in o and ('H1', 'inTest', '') not in sets
    assert "HELD  H2  status 'paused': no MRs and no open subtask to prove it live" in o and '2 held (onHold)' in o
    subs['H1'][1]['status'] = 'in test'
    deploy_intest.mark_in_test(apply=True, task=['H1'])
    assert 'MARKED  H1  in test (2 open subtask(s) in test)' in capsys.readouterr().out and ('H1', 'inTest', '') in sets
    # a status a tester changes while the probe runs stays (read again past the memo, right before the write); a failed read: no write
    jsonio.update_tracking(lambda t: t['tasks'].update({k: {'task': k, 'mrs': ['w!12'], 'done': True} for k in ('T1', 'T2', 'T3')}))
    st.update({'T1': 'promoted', 'T2': 'blocked', 'T3': 'promoted'})

    class _Moved(_Child):
        def __init__(self, skill, args):
            super().__init__(skill, args)
            st.update(T1='failed testing', T2='in progress')
            st.pop('T3')
    with monkeypatch.context() as mp:
        cleared = []
        mp.setattr(deploy_intest, 'Child', _Moved)
        mp.setattr(tracker, 'clear_memo', lambda i='': cleared.append(i))
        deploy_intest.mark_in_test(apply=True, task=['T1', 'T2', 'T3'])
    o = capsys.readouterr().out
    assert not [x for x in sets if x[0] in ('T1', 'T2', 'T3')] and cleared == ['T1', 'T2', 'T3'] and 'ERROR T3' in o
    assert "WAIT  T1  status 'promoted' -> 'failed testing' since this check began" in o and "WAIT  T2  status 'blocked' -> 'in progress'" in o
    # its subtask moved in the same run rolls the held parent up: MARKED, not HELD
    subs['H1'][1]['status'], st['H1'] = 'promoted', 'blocked'
    jsonio.update_tracking(lambda t: t['tasks'].update({'S4': {'task': 'S4', 'mrs': ['w!10'], 'done': True}}))
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': (st.__setitem__('H1', 'in test') if i == 'S4' else None) or sets.append((i, s, back)) or 'ok')
    deploy_intest.mark_in_test(apply=True, task=['H1'])
    assert 'MARKED  H1  in test (its open subtasks moved it)' in (o := capsys.readouterr().out) and 'HELD  H1' not in o and 'held' not in o
    st['H1'] = 'blocked'   # a hold on its own record too: that is the reason said; its subtask still moves
    jsonio.update_tracking(lambda t: t['tasks'].update({'H1': {'task': 'H1', 'mrs': [], 'done': True, 'holdPromotion': 'G1'}}))
    deploy_intest.mark_in_test(apply=True, task=['H1'])
    o = capsys.readouterr().out
    assert 'KEPT  H1  not set to inTest: promotion held: G1' in o and 'HELD  H1' not in o and 'MARKED  S4' in o
    # the dry run says what -Apply does: a parent that follows a lagging subtask is KEPT, and the summary counts every outcome
    jsonio.update_tracking(lambda t: t['tasks'].update({'K1': {'task': 'K1', 'mrs': ['w!9'], 'done': True}}))
    st['K1'], subs['K1'] = 'promoted', [{'id': 'S2', 'status': 'in progress'}]
    deploy_intest.mark_in_test(task=['K1'])
    o = capsys.readouterr().out
    assert 'KEPT  K1  would keep it: not set to inTest: it follows its 1 open subtask(s)' in o and '1 kept (follows its subtasks)' in o and 'MARK  K1' not in o
    # a hold on the parent's own record: KEPT with the reason, whatever its subtasks say
    jsonio.update_tracking(lambda t: t['tasks']['K1'].update(holdPromotion='G1'))
    for k in ('in test', 'closed'):
        subs['K1'] = [{'id': 'S3', 'status': k}]
        deploy_intest.mark_in_test(task=['K1'])
        o = capsys.readouterr().out
        assert 'KEPT  K1  would keep it: not set to inTest: promotion held: G1' in o and '1 kept (promotion held)' in o and 'MARK  K1' not in o
    # a list with no inTest status: the dry run and -Apply both say KEPT and count it
    from crafty.lib import task_items
    jsonio.update_tracking(lambda t: t['tasks'].update({'K2': {'task': 'K2', 'mrs': ['w!11'], 'done': True}}))
    st['K2'] = 'promoted'
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st[i], 'subtasks': subs.get(i, []), 'list': 'L7' if i == 'K2' else ''})
    monkeypatch.setattr(task_items, 'role_names', lambda role, scope='': [] if scope == 'L7' else ['x'])
    deploy_intest.mark_in_test(task=['K2'])
    o = capsys.readouterr().out
    assert 'KEPT  K2  would keep it: scope L7 has no inTest status' in o and '1 kept (its scope has no inTest status)' in o and 'MARK  K2' not in o
    monkeypatch.setattr(tracker, 'set_status', lambda *a, **k: "SKIPPED: K2 kept 'promoted': scope L7 has no inTest status (step skipped)")
    deploy_intest.mark_in_test(apply=True, task=['K2'])
    assert '1 kept (its scope has no inTest status)' in capsys.readouterr().out
    # -Env, no -Mrs: the env's recent deploy records name the MRs; a record with none (deploy record without -Mrs) checks every task
    from _kit import log
    log.write_log('deploy-log', 'record', {'target': 'stage', 'mrs': ['w!5']})
    deploy_intest.mark_in_test(env=['stage'])
    assert 'MAP   w!5 -> S1' in capsys.readouterr().out
    log.write_log('deploy-log', 'record', {'target': 'stage', 'mrs': []})
    deploy_intest.mark_in_test(env=['stage'])
    o = capsys.readouterr().out
    assert 'MAP' not in o and 'task(s) checked (' in o and 'promoted by the kit in 14 d' in o   # the full sweep, never only the older record's MRs
    # deploy record without -Mrs records the pending requests it clears as its batch: -Env checks their tasks, not the full sweep
    monkeypatch.setattr(deploy_plan.config, 'repos', lambda kit=None: [{'name': 'w', 'deploys': [{'target': 'stage'}]}])
    deploy_plan.plan('request', [], ['w!5'], 'r1', '', '', False, None, 14, True, 60)
    deploy_plan.plan('record', ['stage'], [], '', '', '', False, None, 14, True, 60)
    deploy_intest.mark_in_test(env=['stage'])
    o = capsys.readouterr().out
    assert 'recorded as the batch (w!5)' in o and 'MAP   w!5 -> S1' in o
    assert [r.get('mrs') for r in log.read_log(['deploy-log']) if r.get('batch')] == [[]]   # a batch is no deploy proof (the probe still runs)
    log.write_log('deploy-log', 'record', {'target': 'other', 'mrs': []})
    deploy_intest.mark_in_test(env=['stage', 'other'])
    assert 'MAP' not in capsys.readouterr().out   # one env's newest record names nothing: the full sweep
    # deploy plan: a kit deploy record inside deploy.minIntervalHours (a record-only target) gives WAIT from the kit log
    monkeypatch.setenv('KIT_PARAM_DEPLOY_MININTERVALHOURS', '4')
    monkeypatch.setattr(deploy_plan.config, 'deploy_trigger', lambda t: 'ask')
    fx = paths.kit_path('deploys') + '/fx.json'
    monkeypatch.setattr(deploy_plan.config, 'repos', lambda kit=None: [{'name': 'w', 'target': 'main', 'deploys': [{'target': 'stage'}]}])
    nd = {'rows': [{'target': 'stage', 'state': 'NOT-DEPLOYED'}]}
    jsonio.write_atomic(fx, json.dumps({'mrs': {'w!5': nd, 'w!13': {**nd, 'targetBranch': 'f/x'}}}))
    deploy_plan.plan('plan', ['stage'], ['w!5', 'w!13'], '', '', '', True, fx, 14, True, 60)
    o = capsys.readouterr()
    p = json.loads(o.out)[0]
    assert (p['status'], p['lastSource'][:7]) == ('WAIT', 'kit log')
    # an MR merged into a feature branch: no ask, one line
    assert [b['mr'] for b in p['mrs']] == ['w!5'] and o.err.count('deploy plan: w!13 merged into f/x, not on main: no deploy ask') == 1


def test_a_deployed_answer_counts_for_the_task_it_names(kit_env, monkeypatch):
    """12-26: the job of one round was read as the next round's first task's answer: a task was live on what another one had shipped."""
    from types import SimpleNamespace
    from _kit import clock, jsonio
    from bossy.lib import deploy_supervise as ds
    jsonio.update_tracking(lambda t: t['tasks'].update({i: {'task': i, 'mrs': [m], 'done': True, 'doneAt': clock.stamp()} for i, m in (('T1', 'w!1'), ('T2', 'w!2'), ('T3', 'v!3'))}))
    asked, last, heads = [], [''], []
    monkeypatch.setattr(ds, 'deploy_heads', lambda names: heads.append(sorted(set(names))) or {'w': 'h1', 'v': 'h2'})
    monkeypatch.setattr(ds.tracker, 'get_task', lambda i, fresh=False: {'status': 'promoted'})

    def bounded(skill, a):   # detached: the last round's answer comes back, this round's job starts
        if skill != 'pokey':
            return []
        was, last[0] = last[0], json.dumps([{'mr': a[2], 'target': 'stage', 'state': 'DEPLOYED' if a[2] == 'w!1' else 'NOT-DEPLOYED', 'detail': 'lacks it'}])
        asked.append(a[2])
        return was.splitlines()
    sw = SimpleNamespace(within=lambda n: n == 'deploy checks', bounded=bounded)
    for n in (0, 1, 2, 3, 86400, 86401):   # a day later every task is due again
        if n == 86400:   # the first ask had no line: an older job may have given its answer
            assert jsonio.read_tracking()['tasks']['T1']['liveOn'] == ['stage'] and not jsonio.read_tracking()['tasks']['T1']['liveSettled']
        monkeypatch.setenv('KIT_NOW', (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=n)).isoformat())
        ds.supervise_flags_deploys(auto_fix=True, sw=sw)
    t = jsonio.read_tracking()['tasks']
    assert asked[:3] == ['w!1', 'w!2', 'v!3'] and heads[0] == ['v', 'w']
    assert t['T1']['liveOn'] == ['stage'] and t['T1']['liveSettled'] and t['T1']['liveHeads'] == 'w!1|w=h1'
    assert all(t[i].get('liveCheckedAt') and not t[i].get('liveOn') and not t[i]['liveSettled'] for i in ('T2', 'T3'))
    jsonio.update_tracking(lambda t: t['tasks'].update({'T4': {'task': 'T4', 'mrs': ['w!1'], 'done': True, 'doneAt': clock.stamp()}}))   # never asked, shares T1's MR
    was = {i: (x.get('liveAskedAt'), x.get('livePending')) for i, x in jsonio.read_tracking()['tasks'].items()}
    monkeypatch.setattr(ds, 'deploy_heads', lambda names: {'w': 'h8', 'v': 'h9'})
    monkeypatch.setenv('KIT_NOW', (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)).isoformat())
    ds.supervise_flags_deploys(auto_fix=True, sw=SimpleNamespace(within=sw.within, bounded=lambda skill, a: []))   # the job still runs: nothing was asked
    assert {i: (x.get('liveAskedAt'), x.get('livePending')) for i, x in jsonio.read_tracking()['tasks'].items()} == was


def test_auto_deploy_due_only_for_auto_targets_past_the_lag(kit_env, kit_conf, monkeypatch):
    """READY auto-word targets lagging past deploy.autoDueMinutes: ACT; an ask target never; production only under its own key; a hold or a person-deployed row: none."""
    import json
    from types import SimpleNamespace
    from _kit import paths
    from bossy.lib import deploy_supervise
    now = datetime.datetime(2026, 1, 5, 12, 0, tzinfo=datetime.timezone.utc)
    monkeypatch.setenv('KIT_NOW', now.isoformat())
    conf = lambda **dp: kit_conf({'deploy': {'trigger': 'ask', **dp}, 'repos': [
        {'name': 'svc', 'target': 'main', 'deploys': [{'target': 'svc-staging', 'branch': 'stg'}, {'target': 'svc-prod', 'production': True, 'branch': 'prod'}]},
        {'name': 'web', 'target': 'dev', 'deploys': [{'target': 'web-staging'}]}]})
    ago = lambda m: (now - datetime.timedelta(minutes=m)).isoformat()
    plan = lambda m: json.dumps([{'target': t, 'status': 'READY', 'scopeUnchecked': 2, 'mrs': [{'mr': f'{r}!2', 'mergedAt': ago(m)}, {'mr': f'{r}!1', 'mergedAt': ago(m - 5)}],
                                  'riding': [{'mr': f'{r}!{i}'} for i in (1, 2, 3)]} for t, r in (('svc-staging', 'svc'), ('svc-prod', 'svc'), ('web-staging', 'web'))])

    def flags(m):
        pc = osp.join(paths.kit_path('deploys', create=True), 'plan-cache.json')
        if osp.exists(pc):
            os.remove(pc)
        sw = SimpleNamespace(within=lambda n: n == 'deploy plan', bounded=lambda s, a: plan(m).splitlines())
        res = deploy_supervise.supervise_flags_deploys(sw=sw)
        return [r['what'] for r in res if r.get('what', '').startswith('AUTO DEPLOY DUE')], [r['info'] for r in res if r.get('info')]
    conf(triggers={'svc': 'auto'})
    assert flags(120)[0] == ['AUTO DEPLOY DUE svc-staging: 3 merged MR(s) on main not deployed for 120 min']   # web: ask; svc-prod: a group key only
    assert flags(10)[0] == []   # under the lag
    conf(triggers={'svc': 'auto', 'svc-prod': 'auto'})
    assert [a.split(':')[0] for a in flags(120)[0]] == ['AUTO DEPLOY DUE svc-staging', 'AUTO DEPLOY DUE svc-prod']
    conf(triggers={'svc': 'auto'}, hold=['svc-staging'])
    acts, info = flags(120)
    assert acts == [] and any(i.startswith('deploy svc-staging') and 'ready' not in i for i in info)   # a hold outranks the auto word; its line stays
    assert any('OUT-OF-AREA not checked for 6 MR x env' in i for i in info)   # the plan's own word reaches the beat
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'target': 'main', 'deploys': [
        {'target': 'svc-staging', 'branch': 'staging', 'ssh': {'host': 'h'}}, {'target': 'svc-prod', 'production': True}]}]})
    sw = SimpleNamespace(within=lambda n: n == 'deploy plan', bounded=lambda s, a: plan(120).splitlines())
    pc = osp.join(paths.kit_path('deploys'), 'plan-cache.json')
    if osp.exists(pc):
        os.remove(pc)
    act = [r['action'] for r in deploy_supervise.supervise_flags_deploys(sw=sw) if r.get('what', '').startswith('AUTO DEPLOY DUE')]
    assert len(act) == 1 and 'deploy merge -Repo svc -To svc-staging -Mr' in act[0] and 'deploy run' not in act[0]   # its row's own verb: a branch deploy merges
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'target': 'main', 'deploys': [
        {'target': 'svc-staging', 'ssh': {'host': 'h'}}, {'target': 'svc-prod', 'production': True}]}]})
    os.remove(pc)
    res = deploy_supervise.supervise_flags_deploys(sw=sw)
    assert not [r for r in res if r.get('what', '').startswith('AUTO DEPLOY DUE')]   # no deployCmd, no branch: a person deploys, no opsy word
    assert any('svc-staging' in r.get('info', '') and "waits for a person's deploy" in r['info'] for r in res)


def test_ssh_last_deploy_names_the_commit_the_host_runs(monkeypatch):
    """shaFile's commit, else the checkout's HEAD; '' when a set shaFile holds none (never a guess from HEAD), and its digits are no time."""
    from pokey.lib import deployed
    sent, says = [], []
    monkeypatch.setattr(deployed, 'bounded_ssh', lambda args, sec: sent.append(args[-1]) or says)
    monkeypatch.setattr(deployed, 'ssh_key', lambda s: '')
    for conf, said, want in (({'shaFile': '/srv/.sha'}, ['1796122800', 'KIT_SHA=deployed 20261223 ' + 'a' * 40], 'a' * 40), ({}, ['HEAD@{1796122800}', 'KIT_SHA=1234567890'], '1234567890'),
                             ({'shaFile': '/srv/.sha'}, ['1796122800', 'KIT_SHA=20261223 ABC1234'], 'abc1234'), ({'shaFile': '/srv/.sha'}, ['1796122800', 'KIT_SHA='], ''), ({'shaFile': '/srv/.sha'}, ['1796122800', 'KIT_SHA=v1.2'], '')):
        says[:] = said
        got = deployed._ssh_last({'d': {'ssh': {'host': 'h', 'repoDir': '/srv', **conf}}}, '')
        assert got['commit'] == want and int(got['at'].timestamp()) == 1796122800, said
        assert ('rev-parse HEAD' in sent[-1]) is not bool(conf), sent[-1]
    says[:] = ['KIT_SHA=1796122800']
    assert deployed._ssh_last({'d': {'ssh': {'host': 'h', 'repoDir': '/srv'}}}, '') is None   # no time: no last deploy


def test_an_unread_change_list_is_asked_again(monkeypatch):
    from bossy.lib import deploys
    says = [None, {'changes': [{'new_path': 'a'}]}]
    monkeypatch.setattr(deploys, '_MR_CH', {})
    monkeypatch.setattr(deploys.host, 'host_project', lambda *a, **k: 'g/r')
    monkeypatch.setattr(deploys.host, 'invoke', lambda v, a, **k: says.pop(0))
    assert deploys.mr_changes('r!1') == {} and deploys.mr_changes('r!1')['changes'] and deploys.mr_changes('r!1')['changes'] and not says


def test_deploy_starts_and_requests_once(kit_env, kit_conf, monkeypatch, capsys):
    """deploy run: the intent (word, target, commit) is on disk before the start and gone at the end; a live run or a cut one that went out,
    or may have, refuses a second start; deploy request: a run's MRs are stored once."""
    from types import SimpleNamespace as NS
    import pytest
    from _kit import jsonio, paths
    from bossy.lib import deploy_plan, deploys
    from pokey.lib import deployed
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-x', 'command': {'deploy': 'x'}}]}, {'name': 'web', 'deploys': [{'target': 'env-x', 'command': {'deploy': 'x'}}]}]})
    word, says, starts, uses = ['dec-1'], {}, [], []
    rf = deploys.run_files('env-x', 'svc')[0]

    def kind(d, verb, a=None):
        if verb == 'deploy':
            starts.append(jsonio.read_json(deploys.run_files('env-x', a['repo']['name'])[0]))
            if says.get('cut'):
                raise KeyboardInterrupt
            return says.get('out') or {'id': 'run-1'}
        return says.get(verb)
    monkeypatch.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: (uses.append(osp.exists(rf)) if '-Use' in a else None) or NS(out=f'WORD {word[0]} (deploy env-x): "yes"', code=0))
    monkeypatch.setattr('bossy.lib.deploy_merge.decision_pin', lambda i: {})
    monkeypatch.setattr('bossy.lib.deploy_merge.unlisted', lambda *a, **k: '')
    monkeypatch.setattr(deployed, 'run_deploy_kind', kind)
    monkeypatch.setattr(deployed, '_head', lambda r, d: 'c0ffee1234')
    monkeypatch.setattr(deploys.host, 'host_project', lambda r, raw=False: f'g/{r}')

    def go(repo='svc', new=True):   # new: the word has deployed nothing yet
        n = len(starts)
        wf = osp.join(paths.kit_path('decisions', create=True), f'{word[0]}.json')
        if new or not osp.exists(wf):
            jsonio.write_atomic(wf, json.dumps({'id': word[0], 'status': 'answered', 'gate': 'deploy', 'item': 'env-x', 'answer': 'yes'}))
        return deploys.deploy_run('env-x', repo, [f'{repo}!4'], word[0], 'opsy-1'), len(starts) - n, capsys.readouterr().out
    assert go()[:2] == (0, 1) and uses == [True] and not osp.exists(rf)   # the word is used while the intent still stands
    assert {k: starts[0][k] for k in ('word', 'target', 'repo', 'commit', 'mrs', 'agent')} == {'word': 'dec-1', 'target': 'env-x', 'repo': 'svc', 'commit': 'c0ffee1234', 'mrs': ['svc!4'], 'agent': 'opsy-1'}
    code, n, o = go(new=False)   # ended well, not recorded yet: the word is spent for this row, another repo's row still goes
    assert (code, n) == (1, 0) and 'one word, one deploy' in o and not osp.exists(rf), o
    assert go('web', new=False)[:2] == (0, 1)
    says['cut'] = True
    with pytest.raises(KeyboardInterrupt):
        go()
    says.pop('cut')
    left = jsonio.read_json(rf)
    code, n, o = go()   # its process alive: already running, whatever the word
    assert (code, n) == (1, 0) and 'already running since' in o and 'word dec-1, agent opsy-1, MRs svc!4' in o and deploy_plan.deploy_running('env-x')
    assert go('web')[:2] == (0, 1)   # another repo of the same target runs beside it
    dead = lambda: jsonio.write_atomic(rf, json.dumps({**left, 'pid': 999999999, 'start': 'gone'}))   # noqa: E731
    t = datetime.datetime.fromisoformat(left['at'])
    for going, last, why in ((True, None, 'in flight'), (None, None, 'it cannot say'), (False, t, f'last deploy: {deploys._hhmm_s(t)}')):   # a dead process proves nothing: its child may still deploy
        dead()
        says.update(isRunning=going, lastDeploy=last and {'at': last, 'source': 'host'})
        code, n, o = go()
        assert (code, n) == (1, 0) and why in o, o
    says.clear()
    with open(rf, 'wb') as fh:   # a power cut left NULs: unknown, no word starts it until a record settles it
        fh.write(b'\0' * 200)
    word[0] = 'dec-2'
    code, n, o = go()
    assert (code, n) == (1, 0) and 'unreadable intent file' in o and f'delete {rf}' in o, o
    deploy_plan.plan('record', ['env-x'], ['svc!4'], '', '', '', False, None, 14, True, 60)
    assert not osp.exists(rf)
    dead()
    word[0], n = 'config', len(starts)   # the standing auto word is no new word: a run cut on dec-1 stays refused
    monkeypatch.setattr('bossy.lib.deploy_supervise.auto_word', lambda e: 'auto')
    assert deploys.deploy_run('env-x', 'svc', ['svc!4'], '', 'opsy-1') == 1 and len(starts) == n and 'a new word from a person' in capsys.readouterr().out
    word[0] = 'dec-2'   # a person's new word starts it
    assert go()[1] == 1
    word[0] = 'dec-1'
    dead()
    deploy_plan.plan('record', ['env-x'], ['web!4', 'svc!9'], '', '', '', False, None, 14, True, 60)
    assert osp.exists(rf)   # another repo's or another MR's record settles nothing here
    deploy_plan.plan('record', ['env-x'], ['svc!4'], '', '', '', False, None, 14, True, 60)
    assert not osp.exists(rf) and go()[1] == 1
    says['out'] = {'note': 'timed out'}   # no known outcome: it may still run
    assert go()[:2] == (1, 1) and osp.exists(rf)
    dead()
    code, n, o = go()
    assert (code, n) == (1, 0) and 'ended without a result' in o, o
    says['out'] = {'notStarted': True, 'note': 'no template'}
    word[0] = 'dec-3'
    assert [go()[1], go(new=False)[1]] == [1, 1] and 'usedAt' not in jsonio.read_json(osp.join(paths.kit_path('decisions'), 'dec-3.json'))   # nothing started: the word is whole
    says.clear()
    real, reads = deploys._read_run, []

    def cut_between(f):   # another start claims and is cut while this one asks the target
        if len(reads) == 1:
            dead()
        reads.append(f)
        return real(f)
    with monkeypatch.context() as mp:
        mp.setattr(deploys, '_read_run', cut_between)
        code, n, o = go()
    assert (code, n) == (1, 0) and 'intent changed' in o, o
    seen = [True, False]   # alive at the first read, killed before the locked one
    with monkeypatch.context() as mp:
        mp.setattr(deploys, 'run_alive', lambda j: seen.pop(0))
        code, n, o = go()
    assert (code, n) == (1, 0) and 'intent changed' in o, o
    os.remove(rf)
    word[0], real_kind = 'dec-5', kind   # the word is withdrawn, or a no comes, while the target is asked: nothing starts

    def withdraws(d, verb, a=None):
        if verb == 'isRunning':
            jsonio.write_atomic(osp.join(paths.kit_path('decisions'), 'dec-5.json'), json.dumps({'id': 'dec-5', 'status': 'withdrawn'}))
        return real_kind(d, verb, a)
    with monkeypatch.context() as mp:
        mp.setattr(deployed, 'run_deploy_kind', withdraws)
        code, n, o = go()
        assert (code, n) == (1, 0) and 'was withdrawn or used while' in o, o
        asked = []
        mp.setattr(deploys.util, 'kit_cmd', lambda s, a, **k: asked.append(a) or NS(out='WORD dec-5 (deploy env-x): "yes"' if len(asked) == 1 else 'NO-WORD dec-6 answered no', code=0))
        code, n, o = go()
    assert (code, n) == (1, 0) and 'dec-6 answered no' in o and not osp.exists(rf), o
    says['out'], word[0] = {'note': 'timed out'}, 'dec-4'   # it may have gone out: its record clears the intent, never the word
    assert go()[:2] == (1, 1)
    os.remove(rf)
    code, n, o = go(new=False)
    assert (code, n) == (1, 0) and 'one word, one deploy' in o, o
    says.clear()
    from _kit import net
    from _kit.proc import ExeResult
    tries, limits = [], []
    monkeypatch.setattr(net, 'run_exe', lambda x, a=(), t=None, **k: limits.append(t) or ExeResult(0, 'ok', ''))
    monkeypatch.setenv('KIT_PARAM_DEPLOY_SSHDEPLOYTIMEOUTSEC', '1234')
    row = {'target': 'env-x', 'command': {'deploy': 'x y'}}
    assert deployed.cmd_deploy({'d': row, 'mrs': []}) == {'id': 'ok'} and limits == [1234]   # its own limit, not the network one
    for r, want in ((ExeResult(-1, '', 'timed out', timed_out=True), ['note']), (ExeResult(1, '', 'connection refused'), ['note']), (ExeResult(1, '', 'http 429'), ['note']), (ExeResult(0, '', ''), ['id'])):
        tries.clear()
        monkeypatch.setattr(net, 'net_exe', lambda x, a=(), r=r, **k: tries.append(x) or r)
        assert list(deployed.cmd_deploy({'d': row, 'mrs': []})) == want and len(tries) == 1   # a deploy command runs once, whatever it says
    assert deployed.cmd_deploy({'d': {'target': 'env-x'}})['notStarted']
    pf = osp.join(paths.kit_path('deploys'), 'pending.json')
    ask = lambda *m, run='r1': deploy_plan.plan('request', [], list(m), run, '', '', False, None, 14, True, 60)   # noqa: E731
    reqs = lambda: [(q['run'], q['mrs']) for q in jsonio.read_json(pf)['requests']]   # noqa: E731
    ask('svc!4', 'web!4')
    was = os.stat(pf).st_mtime_ns
    ask('svc!4', 'web!4')
    assert reqs() == [('r1', ['svc!4', 'web!4'])] and os.stat(pf).st_mtime_ns == was and 'already requested' in capsys.readouterr().out
    ask('svc!4', 'svc!5')
    ask('svc!4', run='r2')
    assert reqs() == [('r1', ['svc!4', 'web!4']), ('r1', ['svc!5']), ('r2', ['svc!4'])]


@pytest.mark.real   # real git for the last table
def test_nothing_starts_past_a_late_no_or_with_a_left_out_mr(kit_env, kit_conf, monkeypatch, capsys, tmp_path):
    """deploy run, deploy merge and deploy pick: a no on the env or on one MR given while they wait stops them; so does code that carries an MR a person
    left out, whatever -Mrs and -Commit name; what is on the deploy branch already, or not in the code, does not."""
    from types import SimpleNamespace as NS
    from helpers import git as repo_git, set_json
    from _kit import paths
    from bossy.lib import deploy_merge as dm, deploys
    run_git = dm.util.git
    monkeypatch.setattr(dm, 'unlisted', lambda *a, **k: '')   # test_deploy_merge.py has its tests
    from bossy.lib.decide import decide
    from pokey.lib import deployed
    kit_conf({'deploy': {'trigger': 'ask'}, 'repos': [{'name': 'svc', 'checkout': '/r', 'ci': {'mrPipelines': False}, 'deploys': [{'target': 'svc-run', 'command': {'deploy': 'x'}}, {'target': 'svc-prod', 'branch': 'p'}]}]})
    dd, now, n = paths.kit_path('decisions', create=True), datetime.datetime.now(datetime.timezone.utc), [0]

    def put(i, item, ans, h):
        at = (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        set_json(osp.join(dd, f'{i}-{n[0]}.json'), {'id': f'{i}-{n[0]}', 'status': 'answered', 'gate': 'deploy', 'item': item, 'question': f'Deploy {item}?', 'answer': ans, 'by': 'owner', 'source': 'chat', 'answeredAt': at, 'mrs': []})

    def fresh():
        for f in os.listdir(dd):
            if f.endswith('.json'):
                os.remove(osp.join(dd, f))
        n[0] += 1
        return f'dec-y-{n[0]}'

    def incheck(s, a, **k):   # the decide check child, in this process
        m = dict(zip([x for x in a[2:] if x != '-Use'][0::2], [x for x in a[2:] if x != '-Use'][1::2]))
        had, rc = capsys.readouterr().out, decide('check', id_=m.get('-Id', ''), gate=m['-Gate'], item=m['-Item'], agent=m.get('-Agent', ''), repo=m.get('-Repo', ''), max_hours=float(m.get('-MaxHours', 12)), use='-Use' in a)
        o = capsys.readouterr().out
        print(had, end='')
        return NS(out=o, code=rc)
    late, starts, calls, code = [], [], [], {'head': set(), 'live': set()}   # code: which refs carry svc!5's commit five5

    def git(*a, **k):
        if a[0] == 'merge-base':
            return NS(out='', err='', code=int(a[2] == 'five5' and not (a[3] in code['live'] if a[3].startswith('origin/p') else code['head'])))
        return NS(out=a[-1].removesuffix('^{commit}') if a[0] == 'rev-parse' else '', err='', code=0)

    def host(verb, a=None, **k):
        calls.append(verb)
        if verb == 'mr.get' and str(a['n']) == '5':
            return {'state': 'merged', 'squash_commit_sha': 'five5'}
        if verb == 'mr.get' and late:
            put('dec-late', *late, -0.01)
        return {'state': 'merged' if verb == 'mr.merge' else 'opened', 'detailed_merge_status': 'mergeable', 'sha': 'head1', 'merge_commit_sha': 'm1'}

    def kind(d, verb, a=None):
        if verb == 'isRunning' and late:
            put('dec-late', *late, -0.01)
        if verb == 'deploy':
            starts.append(1)
            return {'id': 'run-1'}
    monkeypatch.setattr(dm.util, 'kit_cmd', incheck)
    monkeypatch.setattr(dm.util, 'git', git)
    monkeypatch.setattr(dm.khost, 'invoke', host)
    monkeypatch.setattr(dm, '_host_ha', lambda repo, rc: {'repo': 'g/svc', 'type': 'gitlab'})
    monkeypatch.setattr(deployed, 'run_deploy_kind', kind)
    monkeypatch.setattr(deployed, '_head', lambda r, d: 'head1')
    monkeypatch.setattr(deploys.host, 'host_project', lambda r, raw=False: f'g/{r}')

    def run(env, *recs, mrs=('svc!6',)):
        did = fresh()
        put('dec-y', env, 'yes', 3)
        for r in recs:
            put(*r)
        starts.clear()
        return deploys.deploy_run(env, 'svc', list(mrs), did, 'opsy-1'), len(starts)
    for no in ((), ('ENV', 'no'), ('ENV', 'ok, stop'), ('ENV', 'yes, leave svc!5 out'), ('svc!5', 'no'), ('ENV', 'yes but not svc!5')):   # given while the target is asked, or while the MR waits for green
        late[:] = [x.replace('ENV', 'svc-run') for x in no]
        assert run('svc-run', mrs=['svc!5']) == ((1, 0) if no else (0, 1)), (no, capsys.readouterr().out)
        late[:] = [x.replace('ENV', 'svc-prod') for x in no]
        did = fresh()
        put('dec-y', 'svc-prod', 'yes', 3)
        calls.clear()
        c = dict(repo='/r', to='p', from_='main', ha={}, dmm='merge', dmm_text='', rc=deploys.config.repo_row('svc'), env_name='svc-prod', decision=did, agent='opsy-1', wait_minutes=1, mrs=['svc!5'])
        dm._merge_on_green(c, '77', 'u', None, '')
        assert ('mr.merge' in calls) is not bool(no), (no, capsys.readouterr().out)
    late.clear()
    heads = iter(())
    with monkeypatch.context() as mp:   # the branch moves between the stop check and the start: under a stop it starts over, else the intent names what ships
        mp.setattr(deployed, '_head', lambda r, d: next(heads, 'head2'))
        mp.setattr(deploys, '_stopped_in', lambda r, d: '')
        mp.setattr(deploys.jsonio, 'write_atomic', lambda f, t, real=deploys.jsonio.write_atomic: ('running-' in str(f) and intents.append(t), real(f, t))[1])
        for open_, want in (([{'id': 'stop-1'}], (1, 0)), ([], (0, 1))):
            intents, heads = [], iter(('head1',))
            mp.setattr(deploys.stops, 'stops', lambda *a, open_=open_: open_)
            assert run('svc-run') == want, capsys.readouterr().out
            assert not open_ or not intents
        assert '"commit": "head2"' in intents[0]
    left = ('dec-n', 'svc!5', 'no', 1)
    for head, want in ((True, (1, 0)), (False, (0, 1))):   # deploy run -Mrs svc!6: its code carries svc!5 or not
        code['head'] = head
        assert run('svc-run', left) == want, capsys.readouterr().out
    from bossy.lib import deploy_schedule
    monkeypatch.setattr(deploy_schedule, 'up_to_date', lambda *a: '')
    capsys.readouterr()
    deploy_schedule.schedule(['svc-prod'], [], [], [], [], '', '')
    assert 'leaves out' not in capsys.readouterr().out   # a plan with no word starts nothing
    reached = []
    monkeypatch.setattr(dm, '_branch', lambda c: reached.append(c['src']) or 0)
    for head, live, recs, want in ((True, (), (), 1), (True, (), (left,), 0), (True, (), (('dec-n', 'svc-prod', 'yes but not svc!5', 1),), 0), (False, (), (left,), 1), (True, ('origin/p',), (left,), 1)):
        for commit in ('', 'abc'):
            did, code['head'], code['live'] = fresh(), head, set(live)
            put('dec-y', 'svc-prod', 'yes', 3)
            for r in recs:
                put(*r)
            reached.clear()
            capsys.readouterr()
            dm.deploy_merge(repo='/r', to='svc-prod', from_='main', mrs=['svc!6'], decision=did, agent='opsy-1', commit=commit)
            out = capsys.readouterr().out
            assert len(reached) == want and (want or 'carries it' in out), (head, live, recs, commit, out)
    code['head'], code['live'], did = True, set(), fresh()   # the host cannot say: no start
    put('dec-y', 'svc-prod', 'yes', 3)
    put(*left)
    monkeypatch.setattr(dm.khost, 'invoke', lambda *a, **k: None)
    assert 'is unknown (host unreadable)' in dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, '/r', 'main', 'p')
    monkeypatch.setattr(dm.khost, 'invoke', host)
    with monkeypatch.context() as mp:
        mp.setattr(dm.util, 'git', lambda *a, **k: NS(out='', err='', code=1) if a[0] == 'fetch' else git(*a, **k))   # offline: the clone may lack a new merge of it
        assert 'fetch origin p failed' in dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, '/r', 'main', 'p')
        said = {'This reverts commit five5': 'rev1'}
        mp.setattr(dm.util, 'git', lambda *a, **k: NS(out=next((v for t, v in said.items() if f'--grep={t}' in a), ''), err='', code=0) if a[0] == 'log' else git(*a, **k))
        assert not dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, '/r', 'main', 'p')   # merged, then reverted
        said['This reverts commit rev1'] = 'rev2'
        assert 'carries it' in dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, '/r', 'main', 'p')
    # a cherry-pick of it under another sha
    code['head'] = False
    monkeypatch.setattr(dm.util, 'git', lambda *a, **k: NS(out='(cherry picked from commit five5)', err='', code=0) if a[0] == 'log' else NS(out='pick1', err='', code=0) if a[0] == 'rev-list' else git(*a, **k))
    assert 'carries it' in dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, '/r', 'pick1', 'p', picks=True)
    # real git (_moved_in, _side, _shape_in): svc!5 has no commit in what ships, only its change: (live, svc!5, what ships: what each adds to the base's files; why it waits, '' = it goes)
    w = str(tmp_path / 'w')
    repo_git(tmp_path, 'init', '-q', '-b', 'main', 'w')
    for k in ('grep.lineNumber', 'diff.noprefix'):   # a person's own git config changes no verdict
        repo_git(w, 'config', k, 'true')
    base, code = ''.join(f'item{i}\n' for i in range(20)) + 'item5\n', 'def total(xs):\n    return sum(xs) * rate_five\n\n\ndef tax(x):\n    return x * vat_five\n'
    fives, many = 'five_a\nfive_b\n', ''.join(f'row_{x}\n' for x in 'abcdefghijkl')

    def tree(files, parent=()):
        for f in os.listdir(w):
            if f != '.git':
                os.remove(osp.join(w, f))
        for f, text in {'l': base, **files}.items():
            if text:
                with open(osp.join(w, f), 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write(text)
        repo_git(w, 'add', '-A')
        return repo_git(w, 'commit-tree', repo_git(w, 'write-tree').stdout.strip(), *parent, '-m', 'x').stdout.strip()
    start = tree({})
    monkeypatch.setattr(dm.util, 'git', lambda *a, **k: NS(out='', err='', code=0) if a[0] == 'fetch' else run_git(*a, **k))
    for shape, live, mr, ships, want in (
            ('renamed and edited', {}, {'five': code}, {'tax': code + 'more = 1\n'}, '4 of its 4 lines'),
            ('folded into another file', {}, {'five': code}, {'l': base + code}, '4 of its 4 lines'),
            ('moved in the file', {}, {'l': base + fives}, {'l': fives + base}, '2 of its 2 lines'),
            ('half of it back', {}, {'l': base + fives}, {'l': base + 'five_b\n'}, '1 of its 2 lines'),
            ('its binary file', {}, {'pic': 'a\0b'}, {'pic': 'a\0b', 'six': 'six\n'}, 'has its file pic'),
            ('its file, edited', {}, {'five': fives}, {'five': 'other\n'}, 'adds its file five'),
            ('one of its files back', {'fa': 'fa\n'}, {'fa': 'fa\n', 'fb': 'fb\n'}, {'fa': 'fa\n', 'fb': 'fb\n'}, 'adds its file fb'),
            ('it only takes a line out', {}, {'l': base.replace('item5\n', '')}, {'l': base.replace('item5\n', '').replace('item9', 'nine')}, 'takes out its line "item5"'),
            ('it takes a line out of a file not live yet', {'l': ''}, {'l': base.replace('item5\n', '')}, {'l': base.replace('item5\n', '').replace('item9', 'nine')}, 'takes out its line "item5"'),
            ('more shared lines than looked up', {'old': many}, {'l': base + many}, {'l': many + base, 'old': many}, '12 lines shared, more than the 3 looked up'),
            ('live, the other copy goes too', {'l': base.replace('item5\n', '', 1)}, {'l': base.replace('item5\n', '', 1)}, {'l': base.replace('item5\n', '')}, ''),
            ('live, moved since', {'l': base + fives}, {'l': base + fives}, {'l': fives + base}, ''),
            ('boilerplate both put in one file', {}, {'l': base + 'import json\nreturn None\nfive\n'}, {'l': 'import json\nreturn None\n' + base}, ''),
            ('one common line, another file', {}, {'five': 'five\nlog.debug(x)\n'}, {'six': 'six\nlog.debug(x)\n'}, ''),
            ('one line of many', {}, {'l': base + many}, {'l': 'row_c\n' + base}, ''),
            ('five lines of a long one, another file', {}, {'five': many + ''.join(f'fn_{a}_{b}\n' for a in 'abcdefghij' for b in 'abcdefghijkl')}, {'six': 'six\n' + many[:30]}, '5 of its 132 lines'),
            ('one package both took', {}, {'five': code, 'yarn.lock': many}, {'l': base + 'nine\n', 'yarn.lock': many + 'nine\n', 'six': 'six\n'}, ''),
            ('another edit at its place', {}, {'l': base + fives}, {'l': base + 'nine\n'}, '')):
        five, head = tree(mr, ('-p', start)), tree(ships, ('-p', start, '-m', 'ships'))   # never svc!5's own sha
        repo_git(w, 'update-ref', 'refs/remotes/origin/p', tree(live, ('-p', start)))
        monkeypatch.setattr(dm, 'MOVED_CAP', 3 if 'looked up' in shape else 1500)
        for says in ({'state': 'merged', 'squash_commit_sha': five}, {'state': 'opened', 'sha': five}, {'state': 'merged', 'merge_commit_sha': five, 'commits': 1})[:3 if shape == 'renamed and edited' else 1]:
            monkeypatch.setattr(dm.khost, 'invoke', lambda *a, says=says, **k: says)
            why = dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, w, head, 'p')
            assert (want in why) if want else not why, (shape, says, why)
    four = tree({'four': many}, ('-p', start))   # svc!5 on top of svc!4: what ships has svc!4 alone (squashed), or both
    five = tree({'four': many, 'five': code}, ('-p', four))
    landed = tree({'four': many}, ('-p', start, '-m', 'svc!4 squashed'))
    repo_git(w, 'update-ref', 'refs/remotes/origin/p', start)
    for says in ({'state': 'opened', 'sha': five, 'diff_refs': {'base_sha': start}}, {'state': 'merged', 'sha': five, 'merge_commit_sha': five, 'commits': 3}, {'state': 'merged', 'merge_commit_sha': five}):   # the last two: a squash whose start the host does not say
        monkeypatch.setattr(dm.khost, 'invoke', lambda *a, says=says, **k: says)
        for head, want in ((landed, ''), (tree({'four': many, 'tax': code}, ('-p', landed)), '4 of its 4 lines')):
            why = dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, w, head, 'p')
            assert (want in why) if want else not why, (says, head, why)
    for ships, want in ((fives, '2 of its 4 lines'), ('five_a\n', '')):   # what is live is not known: half of it, no less
        monkeypatch.setattr(dm.khost, 'invoke', lambda *a, five=tree({'l': base + fives + 'five_c\nfive_d\n'}, ('-p', start)), **k: {'state': 'opened', 'sha': five})
        why = dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, w, tree({'l': ships + base}, ('-p', start)))
        assert (want in why) if want else not why, why
    monkeypatch.setattr(dm.khost, 'invoke', lambda *a, **k: {'state': 'opened', 'sha': 'f' * 40})
    assert "is unknown (its commit ffffffff is not on the host's git)" in dm.carries_left_out(did, 'svc-prod', {'name': 'svc'}, w, head, 'p')


def test_restart_failure_is_never_restarted(kit_env, kit_conf, monkeypatch, capsys):   # deploys.deploy_restart, both command routes
    from _kit import net
    from _kit.proc import ExeResult
    from bossy.lib import deploys
    from pokey.lib import deployed
    kit_conf({'repos': [{'name': 'svc', 'deploys': [
        {'target': 'a', 'command': {'restart': 'x'}}, {'target': 'b', 'branch': 'stg', 'job': 'j', 'command': {'restart': 'x'}}, {'target': 'c', 'command': {'deploy': 'x'}},
        {'target': 'e', 'awsStack': 's', 'ecsService': 'ecs'}]}]})
    runs = []
    for r, code, word in ((ExeResult(-1, 'unit not found', '', timed_out=True), 1, 'FAILED'), (ExeResult(1, '', 'unit not found'), 1, 'FAILED'), (ExeResult(0, 'ok', ''), None, 'RESTARTED')):
        monkeypatch.setattr(net, 'net_exe', lambda x, a=(), r=r, **k: runs.append(x) or r)
        monkeypatch.setattr(deployed, 'which', lambda x: x)
        monkeypatch.setattr(deployed, 'run_exe', lambda *a, r=r, **k: r)
        for t in 'abe':
            runs.clear()
            assert deploys.deploy_restart([t]) == code and len(runs) == (t != 'e')   # once: a slow restart is never run again
            o = capsys.readouterr().out
            assert o.startswith(word) and ('unit not found' in o or 'exit -1' in o) == (code == 1), o
    assert deploys.deploy_restart(['c']) == 2 and 'RESTARTED' not in capsys.readouterr().out   # no restart line: nothing ran


def test_deploy_health_needs_the_api_status(kit_env, kit_conf, monkeypatch, capsys):   # deploy health: a page 2xx, an API its status, none: n/a, no row or URL fails
    from bossy.lib import deploys
    from pokey.lib import deployed
    api = {'url': 'https://api.example/health', 'status': 'UP'}
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'a', 'branch': 'b', 'health': api}, {'target': 'c', 'branch': 'b'}]},
                        {'name': 'web', 'deploys': [{'target': 'a', 'branch': 'b', 'health': 'https://web.example/'}, {'target': 'n', 'branch': 'b', 'health': 'none: no server'},
                                                    {'target': 'p', 'laneApk': True}, {'target': 'q', 'kind': 'laneApk'}]}]})
    for answer, code, word in (((200, '{"status": "UP"}'), 0, 'OK a svc'), ((200, '{"status": "DOWN"}'), 1, 'FAIL a svc'), ((200, '<html>'), 1, 'FAIL a svc'),
                               ((503, ''), 1, 'FAIL a web'), ((0, 'timed out'), 1, 'FAIL a web')):
        monkeypatch.setattr(deployed, 'http_get', lambda u, answer=answer: answer)
        assert deploys.deploy_health(['a']) == code and f'HEALTH {word}' in capsys.readouterr().out, answer
    assert [deploys.deploy_health([t]) for t in 'npq'] == [0, 0, 0]
    assert [deploys.deploy_health([t]) for t in ('c', 'zz')] == [1, 1] and capsys.readouterr().out.count('never a rollback') == 2


def test_split_modules_reexport():   # KA8-73b move: old deploys callers reach the intest, plan and supervise names
    import importlib
    import pytest
    from bossy.lib import deploys
    for mod, names in deploys._MOVED.items():
        m = importlib.import_module(mod)
        assert all(getattr(deploys, n) is getattr(m, n) for n in names), mod
    from bossy.lib.deploys import mark_in_test, plan, supervise_flags_deploys   # from-import reaches them too
    assert [f.__module__ for f in (mark_in_test, plan, supervise_flags_deploys)] == ['bossy.lib.deploy_intest', 'bossy.lib.deploy_plan', 'bossy.lib.deploy_supervise']
    with pytest.raises(AttributeError):
        deploys.no_such_name
