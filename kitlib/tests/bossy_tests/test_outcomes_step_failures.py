"""Failed / stopped / waited workflow steps grouped by type for the learny prep digest (bossy/lib/learny.py step_failure_groups),
and which step results count as failed (bossy/lib/outcomes.py step_outcome, retried_ok); QA days, crew -By, MR ref forms, task outcome rows (outcomes.py).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area outcomes-step-failures. Exit codes: pytest's (0 pass, 1 a test failed)."""
import re

from bossy.lib import outcomes, usage


def _st(res, typ, role, err='', at='2026-12-05T10:00', mrs=()):
    return {'result': res, 'type': typ, 'label': f'{typ}:a', 'role': role, 'err': err, 'at': at, 'mrAll': list(mrs)}


def test_step_failure_groups_types_and_actions():
    term = "The term 'D:/k/tools/run.cmd' is not recognized as a name of a cmdlet, function, script file, or executable program."
    runs = [{'run': 'b-1', 'kind': 'build', 'mrAll': ['shop-web!7'], 'steps': [
        _st('wait', 'decide', 'steppy', 'PENDING dec-a-1 (no answer within 9 min; wait again)'),
        _st('wait', 'decide', 'steppy', 'PENDING dec-b (no answer within 9 min; wait again)', at='2026-12-05T11:00'),
        _st('fail', 'release', 'steppy', 'Exit code 1\n&: ' + term),
        _st('fail', 'track', 'steppy', term, mrs=['https://gitlab.com/g/shop-api/-/merge_requests/3']),
        _st('fail', 'close', 'checky', 'T1 not published: results.json does not exist.'),
        _st('fail', 'close-retry', 'checky', 'Nothing was published for T1.'),
        _st('stopped', 'handoff', 'devy'),
        _st('pass', 'build', 'devy'),
        _st('fail', 'order', 'steppy', 'x', at='2026-11-01T00:00')]}]   # before since: out
    gs = {(g['result'], g['sig']): g for g in outcomes.step_failure_groups(runs, outcomes._at('2026-12-01T00:00Z'))}
    assert len(gs) == 4 and gs[('wait', 'PENDING')]['n'] == 2 and gs[('wait', 'PENDING')]['action'].startswith('lesson:')
    t = next(g for (r, s), g in gs.items() if 'is not recognized' in s)
    assert t['n'] == 2 and t['kinds'] == 'release 1 track 1' and t['repos'] == 'shop-web 1 shop-api 1' and t['action'].startswith('SCRIPT-FAULTS: class not-found')
    c = gs[('fail', "checky close: the agent's summary")]   # an agent's prose: one type per role and step kind (a retry folds in)
    assert c['n'] == 2 and c['action'].startswith('lesson: bossy.py learn -Skill checky') and 'Nothing was published' not in c['sig']
    assert gs[('stopped', 'no result: the run ended or stopped first')]['action'] == 'kit fix item: the resume / handoff path in workflows/buildy.js'
    two = [{'run': 'b-2', 'steps': [_st('fail', 'check', 'steppy', 'FAILED: kit-tests area red'), _st('fail', 'check', 'steppy', 'FAILED: shop-api build broke')]}]
    assert len(outcomes.step_failure_groups(two)) == 2   # only kit decide words fold to one type
    assert list(gs.values())[0]['n'] >= list(gs.values())[-1]['n'] and outcomes._mr_repo('org/shop-app#12') == 'shop-app'
    # agents' own summaries sharing one guard deny (by agentId) -> one deny group, a kit fix; a classed tool error -> SCRIPT-FAULTS owns it
    dn = [{'agentId': f'a{i}', 'why': f'kit guard: skills/tool/tool.py moved to kitlib/tool/tool.py ({i} calls)'} for i in range(3)]
    j = [{'run': 't-3', 'kind': 'test', 'steps': [dict(_st('fail', 'close', 'checky', f'T{i} not finished, in my words {i}'), aid=f'a{i}', label=f'close:T{i}') for i in range(3)]
          + [dict(_st('fail', 'track', 'steppy', 'bash: -c: line 1: unexpected EOF while looking for matching quote'), aid='a0')]}]   # its own tool error wins over a0's deny
    gj = outcomes.step_failure_groups(j, denies=dn)
    d = next(g for g in gj if g['sig'].startswith('guard deny:'))
    assert len(gj) == 2 and d['n'] == 3 and d['action'].startswith('kit fix item when the deny') and '(+2: t-3 close:T' in d['example'] and not d['owner']
    assert next(g for g in gj if g['owner'] == 'faults')['action'].startswith('SCRIPT-FAULTS: class sh-quote')


def test_failed_agent_names_its_last_words(tmp_path):
    """failed_end returns the agent's last text; a missing file gives ''."""
    import json
    f = tmp_path / 'agent-a1.jsonl'
    rows = [{'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'working'}]}}, {'type': 'assistant', 'message': {'content': 'Not logged in · Please run /login'}},
            {'type': 'api-request-blob', 'message': {'role': 'system', 'content': [{'type': 'text', 'text': 'sys'}]}}, {'type': 'user', 'message': {'content': 7}}]
    f.write_text('\n'.join(json.dumps(r) for r in rows) + '\n', encoding='utf-8')
    assert outcomes.failed_end(str(f)) == 'Not logged in · Please run /login' and outcomes.failed_end(str(tmp_path / 'none.jsonl')) == ''
    f.write_text(json.dumps({'type': 'user', 'message': {'content': [{'type': 'text', 'text': '[Request interrupted by user]'}]}}) + '\n', encoding='utf-8')
    assert outcomes.failed_end(str(f)).startswith('[Request interrupted by user')


def test_usage_pass_over_a_workflow_folder_releases_its_lock(kit_env, tmp_path, monkeypatch):
    """get_usage builds a run row (launch keys) and its finally block removes the lock file (a path, not the key list)."""
    import json
    w = tmp_path / 'proj' / 's1' / 'subagents' / 'workflows' / 'wf1'
    w.mkdir(parents=True)
    (w / 'agent-a1.jsonl').write_text('', encoding='utf-8')
    (w / 'journal.jsonl').write_text(json.dumps({'type': 'started', 'agentId': 'a1', 'label': 'build:T1'}) + '\n', encoding='utf-8')
    monkeypatch.setattr(usage, 'transcript_root', lambda: str(tmp_path / 'proj'))
    out = usage.get_usage()
    assert [r['id'] for r in out['runs']] == ['wf1'] and '_lk' not in out['runs'][0] and not list((tmp_path / '.claude').rglob('*.lock'))


def test_step_outcome_probes_waits_and_passed_retries_are_no_failure():
    no = lambda out, typ='': outcomes.step_outcome({'ok': False, 'output': out}, typ)
    assert no('NO-WORD proof B-T1,run-1: no answered record. Relayed text is no word', 'none-word') == 'pass'   # a probe's 'no'
    assert no('devy-a: no lease held\ndevy-a-x: no lease held', 'release') == 'pass' and no('RECORDED buildy.js run-1 (fnv 9d660847)\nSUM ab', 'record-args-retry') == 'pass'
    w = 'WAITING prepare still running (pid 4, log x.log): run the same command again'
    assert no(w) == 'wait' and no('PENDING dec-a (9 min)') == 'wait' and no('NO-WORD id dec-t-2 a,b: no answered record. Relayed', 'none-word') == 'wait'
    for g in ([_st('wait', 'prepare~wait1', 'steppy', w)], [_st('wait', 'prepare~wait1', 'steppy', '[prepare] job queued\n' + w)]):
        assert outcomes.step_failure_groups([{'run': 't-1', 'steps': g}])[0]['action'] == 'none: a wait slice, run again'
    assert no('LIVE 3: the live clone lags origin/main; relaunch once it is pulled', 'record-args') == 'wait' and no('LIVE 3: lags', 'ship') == 'fail'   # deferred, no failure
    assert outcomes._step_sig(outcomes._fault_admin(), 'NOTE: registering under T1 (MR title)\nERROR: publish failed', 'fail') == 'ERROR: publish failed'   # NOTE = info line
    assert no('MISMATCH: the args file differs') == 'fail' and no('release FAILED: no lease held for x', 'release') == 'fail'
    # review 2026-12-09: a probe line beside a real error, a probe of another step, a refused decision id stay failed
    for out, typ in (('devy-a slot: FAILED wt release: dirty tree\ndevy-a-x: no lease held', 'release'), ('FAILED: finish refused\nNO-WORD proof T1', 'none-word'),
                     ('NO-WORD proof T1', 'ship'), ('NO-WORD id dec-9 T1: answered by revy', 'none-word'), ('ERROR: kit-tests red\n' + w, 'check'),
                     ('RECORDED dec-5 (scope T1)\nERROR: publish failed', 'record-args')):
        assert no(out, typ) == 'fail', out
    assert no('OQ1 is still open. It needs the owner answer on dec-run-planner.', 'spike') == 'wait' and no('OQ1 open, no decision', 'spike') == 'fail'
    assert no('1. answered (A)\n2. open: the owner decides on dec-scope-2', 'spike') == 'wait'   # every line answered or waiting on a decision
    assert no('1. not answered: Read denied on the brief path (brief cites dec-scope-1)', 'spike') == 'fail'
    assert outcomes.step_outcome({'ok': False, 'error': 'x', 'output': 'NO-WORD a'}, 'none-word') == 'fail' and outcomes.step_outcome({'ok': True}) == 'empty'
    rs = [{'label': 'close:T1', 'result': 'fail', 'err': 'T1 not published'}, {'label': 'close-retry:T1', 'result': 'pass'},
          {'label': 'close:T2', 'result': 'fail', 'err': 'e'}, {'label': 'close-retry:T2', 'result': 'fail', 'err': 'e'}, {'label': 'close:T3', 'result': 'pass'},
          {'label': 'ship:A1', 'result': 'fail'}, {'label': 'ship:A1@redo2', 'result': 'pass'}, {'label': 'test:T4', 'result': 'fail'}, {'label': 'test:T4~retry1', 'result': 'pass'}]
    assert [s['result'] for s in outcomes.retried_ok(rs)] == ['pass', 'pass', 'fail', 'fail', 'pass', 'pass', 'pass', 'pass', 'pass'] and rs[0]['err'] == ''
    assert rs[0]['retried'] == 'T1 not published' and rs[5]['retried'] == 'fail' and 'retried' not in rs[2]   # the first try's error stays
    lp = outcomes.retried_ok([{'label': 'decide:B1', 'result': 'fail', 'err': 'kit guard crashed'}, {'label': 'decide:B1', 'result': 'wait'}])   # a wait slice ran on
    assert lp[0]['result'] == 'wait' and lp[0]['retried'] == 'kit guard crashed'
    row = lambda i, ss: {'run': 'r', 'id': i, 'label': 'r', 'topic': '', 'mandate': [], 'qaName': '', 'tasks': [], 'mrAll': [], 'kind': 'test', 'started': i, 'status': 'ended',
                         'state': 'ended', 'lastAt': i, 'at': i, 'steps': ss}
    m = outcomes.merge_folders([row('1', [{'label': 'close:T4', 'result': 'fail', 'err': 'e'}]), row('2', [{'label': 'close:T4', 'result': 'pass'}])])   # resumed: a later folder's pass
    assert [s['result'] for s in m['steps']] == ['pass', 'pass'] and m['resumed'] == 1
    f = lambda i, at, lk, rs='': dict(row(i, []), started=at, _lk=lk, _rs=rs)   # a reused run name: one row per launch, its resumes join it
    gl = outcomes.run_launches([f('wf_new', '2026-12-18T10:07', ['self-b']), f('wf_old', '2026-12-14T15:48', ['self-a']), f('wf_res', '2026-12-15T21:04', ['self-a']),
                             f('wf_mid', '2026-12-16T01:00', ['self-c']), f('wf_brief', '2026-12-16T02:00', [], 'wf_old')])
    assert [[r['id'] for r in x] for x in gl] == [['wf_old', 'wf_res', 'wf_brief'], ['wf_mid'], ['wf_new']] and all('_lk' not in r for x in gl for r in x)
    import datetime as dt
    wc, lr = dt.datetime(2026, 12, 14, 15, 48).astimezone(), [{'_file': 'self-x', 'fnv': 'AB', 'run': 'R', 'at': '2026-12-14T15:40:00'}]
    assert outcomes.launch_keys(lr, 'r', 'ab', wc) == ['self-x'] and outcomes.launch_keys([dict(lr[0], at='2026-12-18T10:07:00')], 'r', 'ab', wc) == []   # rewritten by a later launch
    g = outcomes.step_failure_groups([{'run': 't-2', 'steps': [dict(rs[0], role='checky', type='close', at='2026-12-05T10:00')]}])
    assert len(g) == 1 and g[0]['result'] == 'retried' and g[0]['action'].startswith('friction:') and outcomes.failed_steps(outcomes.MIN, [{'steps': [dict(s, at='2026-12-05T10:00') for s in rs]}]) == 5


def test_qa_days_counts_item_and_run_level_results_under_their_run(kit_env):
    """qa_days: <qa-runs>/<run>/<item>/results.json and <qa-runs>/<run>/results.json both count under <run>."""
    import datetime, json, os
    from _kit import paths
    qd = paths.kit_path('qa-runs')
    for rel, res in (('r1', 'PASS'), (os.path.join('r2', 'i1'), 'FAIL')):
        os.makedirs(os.path.join(qd, rel))
        with open(os.path.join(qd, rel, 'results.json'), 'w', encoding='utf-8') as fh:
            json.dump({'at': '2026-12-05T10:00:00Z', 'checks': [{'result': res}]}, fh)
    now = datetime.datetime(2026, 12, 5, 12, tzinfo=datetime.timezone.utc)
    day = next(d for d in outcomes.qa_days(now)['days'] if d['day'] == now.astimezone().strftime('%Y-%m-%d'))
    assert sorted((r['run'], r['pass'], r['fail']) for r in day['runs']) == [('r1', 1, 0), ('r2', 0, 1)]


def test_crew_by_is_a_whole_manifest_name_in_any_case(kit_env, capsys):
    """-By / an answer's by: a crew name or id (any case) is no person; a name that only starts like one is."""
    assert all(outcomes._crew(b) for b in ('Devy', 'devy-api', 'devy_b', 'coordinator', 'STEPPY'))
    assert not any(outcomes._crew(b) for b in ('vidya', 'owner', 'devyn', '', 'standing rule x'))
    from bossy.lib.kit_admin import crew_rx   # rule=True: a standing rule's answer is no person's word either
    assert re.match(crew_rx(rule=True), 'Standing rule rule-x') and not re.match(crew_rx(rule=True), 'standing rules')
    assert outcomes.standing_rules(text='keep x', by='Devy') == 1 and 'REFUSED' in capsys.readouterr().out
    assert outcomes.standing_rules(text='keep x', by='vidya') == 0


def test_mr_refs_read_github_and_gitlab_forms(kit_env, fake_host, monkeypatch):
    """area_mrs and the MR-spread check take repo#n and /pull/ URLs as well as repo!n and merge_requests URLs."""
    import json, os
    from _kit import paths
    wd = paths.kit_path('waves')
    os.makedirs(wd)
    with open(os.path.join(wd, 'w1.json'), 'w', encoding='utf-8') as fh:
        json.dump({'agents': {'api': {'mrs': ['https://github.com/acme/api/pull/7', {'url': 'https://gitlab.com/acme/web/-/merge_requests/3'}]}}}, fh)
    assert outcomes.area_mrs('api') == ['acme/api!7', 'acme/web!3']
    made = {'7': '2026-12-05T10:00:00Z', '3': '2026-12-05T14:00:00Z'}
    fake_host.answers['mr.get'] = lambda a: {'iid': int(a['n']), 'state': 'merged', 'source_branch': 'f', 'target_branch': 'main', 'web_url': 'u', 'created_at': made[str(a['n'])]}
    monkeypatch.setattr(outcomes.jsonio, 'read_tracking', lambda strict=False: {'tasks': {'T1': {'task': 'T1', 'mrs': ['acme/api#7', 'https://github.com/acme/web/pull/3']}}})
    fl = outcomes.mr_spread_flags()
    assert len(fl) == 1 and 'MR-SPREAD T1' in fl[0]['what'] and '240 min' in fl[0]['what']


def test_outcome_rows_stage_came_back_and_monotonic_sweep(kit_env, monkeypatch):
    """task_outcome: stage from the last QA run, else live / done / MRs; came back = own QA fails, else reopened.
    update_outcomes: a row is written only when its signature changes; counters never drop; a quiet stamp skips the read."""
    ctx = {k: {} for k in ('bugs', 'startAt', 'agents', 'local', 'goals', 'review', 'decisions', 'spend')}
    runs = [{'fail': 1, 'failIds': ['C1'], 'bug': 'B9', 'at': '2026-12-02T10:00:00Z'}, {'fail': 0, 'pass': 3, 'notTested': 0, 'at': '2026-12-03T10:00:00Z'}]
    row = outcomes.task_outcome({'task': 'T1', 'envRuns': runs, 'track': {'created': '2026-12-01T10:00:00Z', 'done': True, 'doneAt': '2026-12-01T14:00:00Z'}}, ctx)
    assert (row['stage'], row['qaRuns'], row['qaFirstPass'], row['qaFails'], row['bugs'], row['backWhy'], row['backChecks'], row['hPromoted']) == (
        'passed', 2, False, 1, 1, 'qa', 'C1', 4.0)
    stage = lambda tr, runs=(): outcomes.task_outcome({'task': 'T', 'envRuns': list(runs), 'track': tr}, ctx)
    assert [stage(tr)['stage'] for tr in ({'liveOn': ['staging']}, {'done': True}, {'mrs': ['web!1']}, {})] == ['deployed', 'promoted', 'review', 'open']
    assert stage({}, [{'pass': 0, 'at': '2026-12-02T10:00:00Z'}])['stage'] == 'untested' and stage({'reopenedAt': '2026-12-02T10:00:00Z'})['backWhy'] == 'reopened'
    ix = {'T1': {'task': 'T1', 'track': {'mrs': ['web!1']}}}
    monkeypatch.setattr(outcomes, 'outcome_context', lambda: dict(ctx, ix=ix))
    ctx['spend']['T1'] = 900
    assert outcomes.update_outcomes(all_=True) == 1 and outcomes.update_outcomes(all_=True) == 0
    ctx['spend']['T1'] = 100   # a shorter read of the same task: spend stays 900, nothing new
    assert outcomes.update_outcomes(all_=True) == 0
    ix['T1']['track']['done'] = True
    assert outcomes.update_outcomes(all_=True) == 1
    assert [(r['stage'], r['spend']) for r in outcomes.read_outcome_rows()] == [('review', 900), ('promoted', 900)]
    monkeypatch.setattr(outcomes, 'outcome_context', lambda: 1 / 0)   # nothing changed since the stamp: no read at all
    assert outcomes.update_outcomes() == 0
