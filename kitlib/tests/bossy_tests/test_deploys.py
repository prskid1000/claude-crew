"""deploys (bossy/lib/deploys.py, deploy_intest.py, deploy_plan.py, deploy_supervise.py): the plan's riding MRs, deploy intest on fix MRs, auto deploys due past the lag,
the split modules' re-exports. Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploys. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os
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
    # its subtask moved in the same run rolls the held parent up: MARKED, not HELD
    subs['H1'][1]['status'], st['H1'] = 'promoted', 'blocked'
    jsonio.update_tracking(lambda t: t['tasks'].update({'S4': {'task': 'S4', 'mrs': ['w!10'], 'done': True}}))
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': (st.__setitem__('H1', 'in test') if i == 'S4' else None) or sets.append((i, s, back)) or 'ok')
    deploy_intest.mark_in_test(apply=True, task=['H1'])
    assert 'MARKED  H1  in test (its open subtasks moved it)' in (o := capsys.readouterr().out) and 'HELD  H1' not in o and 'held' not in o
    # the dry run says what -Apply does: a parent that follows a lagging subtask is KEPT, and the summary counts every outcome
    jsonio.update_tracking(lambda t: t['tasks'].update({'K1': {'task': 'K1', 'mrs': ['w!9'], 'done': True}}))
    st['K1'], subs['K1'] = 'promoted', [{'id': 'S2', 'status': 'in progress'}]
    deploy_intest.mark_in_test(task=['K1'])
    o = capsys.readouterr().out
    assert 'KEPT  K1  would keep it: not set to inTest: it follows its 1 open subtask(s)' in o and '1 kept (follows its subtasks)' in o and 'MARK  K1' not in o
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


def test_intest_proves_untracked_tasks_and_subtasks(kit_env, monkeypatch, capsys):
    """deploy intest, no kit record: links, the parent's merged MRs or a named commit prove a task live; each one that stays says why."""
    from _kit import config, jsonio, tracker
    from bossy.lib import deploy_intest as di
    P, L = 'promoted', 'see https://git.example.com/grp/w/-/merge_requests/'
    desc = {'A': L + '10 replaces w!11', 'A1': 'w!11', 'A3': L + '10', 'B': 'w!20 and w!21', 'C': 'w!30', 'D': 'w!10', 'E': 'w!10', 'F': 'w!41', 'G': 'w!10', 'H': 'w!11', 'R': 'w!10'}
    parent = {'A1': 'A', 'A2': 'A', 'A3': 'A', 'A4': 'A', 'B1': 'B', 'N1': 'N', 'E1': 'E', 'R1': 'R', 'G1': 'G'}
    st = {**dict.fromkeys(['A', 'B', 'C', 'D', 'F', 'G', 'H', 'E', 'N', 'K', 'K2', 'T', 'R', *parent], P), 'R1': 'in review', 'G1': 'blocked', 'E': 'closed', 'B': 'in progress', 'N': 'closed'}
    notes = {'A': [('2026-12-20T09:00:00', 'Not built: part 2.'), ('2026-12-23T09:00:00', 'Docs done. A4 cases still open, so wait.')],   # the first is older than the merge
             'E1': [('2026-12-01T09:00:00', 'Investigation: not fixed yet, no cause')], 'D': [('2026-12-24T09:00:00', 'w!10 is not done')],
             'K': [('2026-12-24T09:00:00', 'No new code: already fixed on main by abcdef1234 (T9): x')], 'K2': [('2026-12-24T09:00:00', 'already fixed on main by abcdef9999.')]}
    subs = lambda i: [{'id': k, 'status': st[k]} for k, p in parent.items() if p == i]
    state = {'w!11': ('NOT-MERGED', 'closed'), 'w!20': ('DEPLOYED', ''), 'w!21': ('NOT-DEPLOYED', 'not on stage yet'), 'w!30': ('NOT-MERGED', 'opened'), 'w!41': ('DEPLOYED', '')}
    asked, sets = [], []

    class _Child:
        def __init__(self, skill, args):
            asked.append(args[2])
            self.err, self.out = [], [json.dumps({'mr': m, 'state': s, 'detail': d, 'target': 'stage', **({} if s == 'NOT-MERGED' else {'mergedAt': '2026-12-22T10:00:00+00:00', 'source': 'f/T-ZZ-x' if m == 'w!41' else 'f/x'})})
                                      for m in args[2].split(',') for s, d in [state.get(m, ('DEPLOYED', ''))]]

        def wait(self, cap):
            return True
    monkeypatch.setattr(di, 'Child', _Child)
    monkeypatch.setattr(config, 'repos', lambda kit=None: [{'name': 'w', 'deploys': [{'target': 'stage', 'branch': 'stage'}]}])
    monkeypatch.setattr(di.host, 'invoke', lambda *a, **k: {})
    monkeypatch.setattr(di.util, 'task_tag_rx', lambda: r'T-(?P<id>\w+?)-')
    mr_of_sha = di._mr_of_sha
    monkeypatch.setattr(di, '_mr_of_sha', lambda s: 'w!10' if s == 'abcdef1234' else '')
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'id': i, 'name': 'x', 'status': st[i], 'parent': parent.get(i), 'description': desc.get(i, ''), 'subtasks': subs(i)})
    monkeypatch.setattr(tracker, 'get_comments', lambda i: 1 / 0 if i == 'T' else [{'date': d, 'text': t} for d, t in notes.get(i, [])])
    monkeypatch.setattr(tracker, 'get_tasks', lambda l='', s='', mine=None, everywhere=False: [{'id': k, 'name': 'x'} for k in st if st[k] == P] if everywhere else [])
    real_set = tracker.set_status
    monkeypatch.setattr(tracker, 'set_status', lambda i, s, back='', dep='': sets.append(i) or st.__setitem__(i, 'in test') or 'ok')
    di.mark_in_test()   # the sweep: the whole tracker's promoted tasks, subtasks too
    o = capsys.readouterr().out
    assert {x.split()[1] for x in o.splitlines() if x.startswith('MARK ')} == {'A1', 'A2', 'A3', 'K'} and len(asked) == 1, o   # one probe: the parents' MRs are in it
    for ln in ('MARK  A1  would set in test (by its parent A: w!10 on stage)', 'MARK  K  would set in test (already fixed by abcdef1234: w!10 on stage)',
               'KEPT  A4  live (by its parent A: w!10 on stage) but a comment on its parent A of 2026-12-23 says: "A4 cases still open',
               'KEPT  A  live (w!10 on stage) but a comment of 2026-12-23' , 'KEPT  D  live (w!10 on stage) but a comment of 2026-12-24 says: "w!10 is not done"',
               'KEPT  E1  live (by its parent E: w!10 on stage) but a comment of 2026-12-01 says: "Investigation: not fixed yet', 'WAIT  B1  by its parent B: w!21 not live on: any test env',
               'WAIT  C  w!30 not live on', 'WAIT  F  no proof: w!41 on stage: MR(s) of another task', 'WAIT  H  no merged MR: w!11 closed', 'SKIP  N1  no MRs found: none tagged',
               'none on its parent N', 'SKIP  K2  no MRs found: no checkout or MR holds commit abcdef9999', 'SKIP  T  not checked: ',
               "KEPT  R  would keep it: not set to inTest: it follows its 1 open subtask(s); live: w!10 on stage; not in test: R1 'in review': a person decides",
               "KEPT  G  it follows its open subtask(s); live: w!10 on stage; not in test: G1 'blocked'"):
        assert ln in o, (ln, o)
    jsonio.update_tracking(lambda t: t['tasks'].update({'Z': {'task': 'Z', 'mrs': ['w!10'], 'done': True, 'doneAt': '2099-01-01T00:00:00Z'}}))
    st['Z'] = 'closed'
    di.mark_in_test()   # the next run: the promoted ones again and before the kit's own done task, whatever the last page did
    o = capsys.readouterr().out
    assert 'MARK  A1' in o and o.index('SKIP  K2') < o.index('SKIP  Z')
    # a tracked task: a closed duplicate beside a live MR never holds it, a hold on its record does; the parent follows subtasks moved in this run
    jsonio.update_tracking(lambda t: t['tasks'].update({'C': {'task': 'C', 'mrs': ['w!11', 'w!10']}, 'D': {'task': 'D', 'mrs': ['w!10'], 'holdPromotion': 'part 2'}}))
    notes.update(A=[], D=[])
    di.mark_in_test(apply=True, task=['A', 'C', 'D'])
    o = capsys.readouterr().out
    assert sets == ['A1', 'A2', 'A3', 'A4', 'A', 'C'], o
    assert 'KEPT  D  promotion held: part 2' in o
    # what looks proven and is not: an old record's own MR, a parent's link to another task's MR, an own MR beside a closed recorded one, a newer
    # linked fix beside 'already fixed by', a link to a repo nothing deploys, each way to say held; a parent with no MR follows its subtasks
    held = {'h1': 'Held: part 2 waits for the owner', 'h2': "Part 2 isn't done", 'h3': 'Not all done: part 2 left', 'h4': 'on-hold for now'}
    monkeypatch.setattr(config, 'repos', lambda kit=None: [{'name': 'w', 'deploys': [{'target': 'stage', 'branch': 'stage'}]}, {'name': 'docs'}])
    state['docs!5'], state['w!42'] = ('N/A', ''), ('DEPLOYED', '')
    desc.update({'U': 'w!10', 'V': 'w!41', 'W': 'w!10', 'W1': 'w!21', 'X': 'w!10', 'Y': 'docs!5', 'OK2': 'w!10', **dict.fromkeys(held, 'w!10')})
    parent.update(V1='V', W1='W', Q1='Q', OK='W', OK3='W')
    st.update({**dict.fromkeys(['U', 'V1', 'W1', 'X', 'Y', 'Q', 'OK', 'OK2', 'OK3', *held], P), 'V': 'in progress', 'W': 'in progress', 'Q1': 'in test'})
    notes.update({k: [('2026-12-24T09:00:00', t)] for k, t in {**held, 'OK2': 'Part 2 is held for owner approval'}.items()})
    notes['OK3'] = [('2026-12-20T09:00:00', 'Held for approval, part 2 is not done')]   # its own word holds it, older than its parent's merge too
    notes['X'] = [('2026-12-23T09:00:00', 'already fixed by abcdef1234'), ('2026-12-24T09:00:00', 'Reopened: the real fix is w!21')]
    jsonio.update_tracking(lambda t: t['tasks'].update({'U': {'task': 'U', 'mrs': ['w!21'], 'done': True, 'doneAt': '2020-01-01T00:00:00Z'},
                                                        'V1': {'task': 'V1', 'mrs': ['w!11']}, 'W1': {'task': 'W1', 'mrs': ['w!11']}}))
    di.mark_in_test()
    o = capsys.readouterr().out
    ids = {'U', 'V1', 'W1', 'X', 'Y', 'Q', 'OK', 'OK2', 'OK3', *held}
    assert 'KEPT  OK2  live (w!10 on stage) but a comment' in o and 'KEPT  OK3  live (by its parent W: w!10 on stage) but a comment' in o, o
    assert {x.split()[1] for x in o.splitlines() if x.startswith('MARK ')} & ids == {'Q', 'OK'}, o
    for ln in ('WAIT  U  w!21 not live on', 'WAIT  V1  by its parent V: no proof: w!41', 'WAIT  W1  w!21 not live on', 'WAIT  X  w!21 not live on', 'WAIT  Y  no proof: docs!5 n/a',
               *(f'KEPT  {k}  live (w!10 on stage) but a comment of 2026-12-24 says: "{t}' for k, t in held.items())):
        assert ln in o, (ln, o)
    di.mark_in_test(task=['OK'])   # a named subtask: its parent is named too, whatever its status
    assert "SKIP  W  status 'in progress'" in capsys.readouterr().out
    # the record lacks an MR: a merged one that names the task and is not live holds it (12-24: 1 of 8 recorded, 2 not on stage); an open one, one of
    # another task or a live one does not
    state.update({'w!43': ('NOT-MERGED', 'opened'), 'w!44': ('NOT-DEPLOYED', '')})
    st.update(Y1=P, Y2=P)
    jsonio.update_tracking(lambda t: t['tasks'].update({k: {'task': k, 'mrs': ['w!10']} for k in ('Y1', 'Y2')}))
    desc.update(Y1='w!10, then w!21', Y2='w!43, w!41, w!20')
    listed = di._Facts._listed
    for tagged, want in (([], {'Y2'}), (['w!44', 'w!21'], set())):   # w!44: only its title names the task
        monkeypatch.setattr(di._Facts, '_listed', lambda self, i, tagged=tagged: tagged if i == 'Y2' else [])
        di.mark_in_test(task=['Y1', 'Y2'])
        o = capsys.readouterr().out
        assert {x.split()[1] for x in o.splitlines() if x.startswith('MARK ')} == want and 'WAIT  Y1  w!21 not live on: any test env' in o and (want or any('WAIT  Y2  w!' in x and 'w!44 not live on: ' in x and 'w!21 not live on: ' in x for x in o.splitlines())), o
    monkeypatch.setattr(di._Facts, '_listed', listed)
    # the real status write: a moved subtask does not pull up its promoted parent, whose own MR is not live
    parent.update(J1='J', J2='J1', M1='M', M2='M1')   # on three levels too; M1 and M have no MR: they follow, deepest first, brought by the named M2
    desc.update(J1='w!10', J2='w!10', M2='w!10')
    st.update(J=P, J1=P, J2=P, M=P, M1=P, M2=P)
    jsonio.update_tracking(lambda t: t['tasks'].update({'J': {'task': 'J', 'mrs': ['w!21']}}))
    monkeypatch.setattr(tracker, 'set_status', real_set)
    monkeypatch.setattr(tracker, '_set_status_raw', lambda i, s, scope='': st.__setitem__(i, tracker.resolve_status(s)) or 'ok')
    di.mark_in_test(apply=True, task=['J2', 'M2'])
    o = capsys.readouterr().out
    assert [st[k] for k in ('J2', 'J1', 'J', 'M2', 'M1', 'M')] == ['in test', 'in test', P, *['in test'] * 3] and 'WAIT  J  w!21 not live on' in o and 'MARKED  M ' in o, o
    from crafty.lib import task_status
    roll = lambda i, s: st.__setitem__(i, s) or task_status.sync_tracker_parent(parent_id=i) and st[i]
    assert roll('J', P) is None and roll('M', P) is None   # track run's rollup: a promoted parent, with a record or none
    capsys.readouterr()
    hold = tracker.resolve_status('onHold')
    for s in ('in progress', hold):   # its own recorded MR is not live
        assert roll('J', s) is None and "parent J kept '" in capsys.readouterr().out, s
    assert roll('M', hold) == 'in test'   # no MR of its own: it follows its subtasks (owner 2026-12-21)
    st['J'] = 'in progress'
    tracker.set_status('J', 'promoted')
    assert st['J'] == P   # not past it
    from _kit import tracker as tk
    assert task_status.send_queued_status('J', 'inTest').startswith('dropped: J') and st['J'] == P   # a replayed write proves nothing
    jsonio.update_tracking(lambda t: t['tasks']['J'].update(done=True, doneAt='2020-01-01T00:00:00Z'))
    st['J'], state['w!21'] = 'in progress', ('DEPLOYED', '')
    di.mark_in_test(apply=True, task=['J'])   # in progress with everything live: maybe reopened by hand, so named with the way out, never moved
    assert st['J'] == 'in progress' and 'crafty.py tracker status J promoted' in capsys.readouterr().out
    tracker.set_status('J', 'promoted')
    di.mark_in_test(apply=True, task=['J'])
    assert st['J'] == 'in test' and 'MARKED  J ' in capsys.readouterr().out
    # failed testing, its fix MR live, the write queued: no move, the fix MR stays for the next run
    st['J'] = tracker.resolve_status('failedTesting')
    jsonio.update_tracking(lambda t: t['tasks']['J'].update(routedMrs=['w!10']))
    with monkeypatch.context() as mp:
        mp.setattr(tk, 'write', lambda *a, **k: 'QUEUED: net')
        di.mark_in_test(apply=True, task=['J'])
    o = capsys.readouterr().out
    assert 'MARKED  J ' not in o and 'STALE J ' in o and jsonio.read_tracking()['tasks']['J']['routedMrs'] == ['w!10'], o
    di.mark_in_test(apply=True, task=['J'])
    assert st['J'] == 'in test' and 'MARKED  J ' in capsys.readouterr().out
    st.update(M=P, M1='in test')   # by hand on a parent without MRs: said once, as queued when it was
    from _kit import log
    log.write_log('deploy-log', 'record', {'target': 'stage', 'mrs': []})
    real_write = tk.write
    for q in (False, True):
        st['M'] = P
        monkeypatch.setattr(tk, 'write', (lambda *a, **k: 'QUEUED: net') if q else real_write)
        capsys.readouterr()
        tk.set_status('M', 'inTest', '', 'stage')
        assert capsys.readouterr().out.count(f"M no merge request recorded: {'queued' if q else 'moved'} without a deploy proof") == 1, q
    monkeypatch.setattr(tk, 'write', real_write)
    # the merged MRs tagged with the exact id; a list that was not read is no 'none'. A commit: the oldest merge above it that names an MR
    facts, rows = di._Facts({}, P), [{'iid': 1, 'title': 't-AB: x'}, {'iid': 2, 'source_branch': 'f/T-abc'}, {'iid': 3, 'title': 'xT-ab'}]
    facts.conf = type('C', (), {'tracker_tag': 'T-', 'tracker_repos': ['w']})
    monkeypatch.setattr(di.host, 'invoke', lambda *a, **k: rows)
    assert facts._listed('ab') == ['w!1']
    rows = None
    with pytest.raises(RuntimeError, match='the merged MRs of ab in w were not read'):
        facts._listed('ab')
    monkeypatch.setattr(config, 'repos', lambda kit=None: [{'name': 'gone', 'checkout': '/no/dir'}, {'name': 'w', 'checkout': str(kit_env)}])
    log = {'-1': 'fix: x\x1f\x1e', '--merges': 'Merge main\x1f\x1eMerge f\x1fSee merge request grp/w!9\x1e'}
    monkeypatch.setattr(di.util, 'git', lambda *a, cwd=None: ExeResult(0 if a[0] == 'log' or a[2].startswith('abc') else 1, log.get(a[2], ''), ''))
    monkeypatch.setattr('_kit.host.host_type', lambda *a, **k: 'gitlab')
    assert (mr_of_sha('abcdef1234'), mr_of_sha('fffffff')) == ('w!9', '')
    monkeypatch.setattr(di.util, 'git', lambda *a, cwd=None: ExeResult(124 if a[0] == 'log' else 0, '', ''))
    with pytest.raises(RuntimeError, match='git log of commit'):
        mr_of_sha('abcdef1234')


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
    plan = lambda m: json.dumps([{'target': t, 'status': 'READY', 'mrs': [{'mr': f'{r}!2', 'mergedAt': ago(m)}, {'mr': f'{r}!1', 'mergedAt': ago(m - 5)}],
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
