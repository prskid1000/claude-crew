"""A failed agent names its last words, the usage pass releases its lock; QA days, crew -By, MR ref forms, task outcome rows,
an area's short item refs and the launch's fix round (outcomes.py).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area outcomes-step-failures. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os, re, time

from bossy.lib import outcomes, usage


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


def test_a_runs_spend_goes_to_the_tasks_it_names_by_their_whole_id(kit_env, monkeypatch):
    """An id inside a longer id, a commit or a line range names no task; a branch slug after the id does."""
    rows = {'tasks': [{'task': t} for t in ('245', 'T-1', 'T-12')], 'board': [{'items': 'T-12', 'joined': '2026-12-02T10:00:00Z', 'spend': 40, 'type': 'devy', 'status': 'left', 'transcript': 'D:/t/a.jsonl'}],
            'launches': [{'at': '2026-12-01T10:00:00Z', 'script': 'buildy', 'spent': 7, 'wfDir': 'D:/w/wf_1/', 'args': 'b/T-1-fix-login at a245f, lines 245-250'}]}
    monkeypatch.setattr(outcomes, '_json_files', lambda n, *a, **k: rows.get(n, []))
    monkeypatch.setattr(outcomes, '_args_raw', lambda l: l['args'])
    use = {'runs': [{'id': 'wf_1', 'tok': 100, 'status': 'ended'}], 'agentSteps': [{'tf': 'D:\\t\\a.jsonl', 'tok': 40}]}
    monkeypatch.setattr(usage, 'read_usage_result', lambda: use)
    c, tok = outcomes.outcome_context(), lambda: {t: sum(by.values()) for t, by in outcomes.outcome_context()['tokBy'].items()}
    assert tok() == {'T-1': 100, 'T-12': 40} and set(c['startAt']) == {'T-1', 'T-12'}
    for text in ('b/T-1-2fa-login', r'{"brief": "fix\nT-1: login"}'):   # a slug that starts with a digit; a line start in JSON args
        rows['launches'][0]['args'] = text
        assert tok().get('T-1') == 100, text   # N475: the sum of all calls, not the last call's size (spent)
    rows['launches'].append(dict(rows['launches'][0]))   # started again: one run, two records
    assert tok()['T-1'] == 100
    use['runs'][0]['status'], rows['board'][0]['status'] = 'running', 'active'   # still growing: counted once it ends
    assert tok() == {}


def test_outcome_rows_stage_came_back_and_monotonic_sweep(kit_env, monkeypatch):
    """task_outcome: stage from the last QA run, else live / done / MRs; came back = own QA fails, else reopened.
    update_outcomes: a row is written only when its signature changes; counters never drop; a quiet stamp skips the read."""
    ctx = {k: {} for k in ('bugs', 'startAt', 'agents', 'local', 'goals', 'review', 'decisions', 'tokBy')}
    runs = [{'fail': 1, 'failIds': ['C1'], 'bug': 'B9', 'at': '2026-12-02T10:00:00Z'}, {'fail': 0, 'pass': 3, 'notTested': 0, 'at': '2026-12-03T10:00:00Z'}]
    row = outcomes.task_outcome({'task': 'T1', 'envRuns': runs, 'track': {'created': '2026-12-01T13:00:00Z', 'openedAt': '2026-12-01T10:00:00Z', 'done': True, 'doneAt': '2026-12-01T14:00:00Z'}}, ctx)
    assert (row['stage'], row['qaRuns'], row['qaFirstPass'], row['qaFails'], row['bugs'], row['backWhy'], row['backChecks'], row['hPromoted']) == (
        'passed', 2, False, 1, 1, 'qa', 'C1', 4.0)
    stage = lambda tr, runs=(): outcomes.task_outcome({'task': 'T', 'envRuns': list(runs), 'track': tr}, ctx)
    assert [stage(tr)['stage'] for tr in ({'liveOn': ['staging']}, {'done': True}, {'mrs': ['web!1']}, {})] == ['deployed', 'promoted', 'review', 'open']
    assert stage({}, [{'pass': 0, 'at': '2026-12-02T10:00:00Z'}])['stage'] == 'untested' and stage({'reopenedAt': '2026-12-02T10:00:00Z'})['backWhy'] == 'reopened'
    ix = {'T1': {'task': 'T1', 'track': {'mrs': ['web!1']}}}
    monkeypatch.setattr(outcomes, 'outcome_context', lambda: dict(ctx, ix=ix))
    ctx['tokBy']['T1'] = {'wf_1': 900}
    assert outcomes.update_outcomes(all_=True) == 1 and outcomes.update_outcomes(all_=True) == 0
    ctx['tokBy']['T1'] = {'wf_1': 100}   # a shorter read of the same run: its 900 stay, nothing new
    assert outcomes.update_outcomes(all_=True) == 0
    ix['T1']['track']['done'] = True
    ctx['tokBy']['T1'] = {'wf_2': 60}   # over a week later: run 1 is no longer in the usage result, its part stays
    assert outcomes.update_outcomes(all_=True) == 1 and outcomes.update_outcomes(all_=True) == 0
    assert [(r['stage'], r['tok']) for r in outcomes.read_outcome_rows()] == [('review', 900), ('promoted', 960)]
    keep = outcomes.outcome_context
    monkeypatch.setattr(outcomes, 'outcome_context', lambda: 1 / 0)   # nothing changed since the stamp: no read at all
    assert outcomes.update_outcomes() == 0
    monkeypatch.setattr(outcomes, 'outcome_context', keep)
    ctx['tokBy']['T1'] = {'wf_3': 5}
    uf = outcomes.paths.kit_path('usage-cache', create=True).replace('.json', '.result.json')   # its run ended: only the usage result is new
    with open(uf, 'w', encoding='utf-8') as fh:
        fh.write('{}')
    os.utime(uf, (time.time() + 60,) * 2)
    assert outcomes.update_outcomes() == 1 and outcomes.read_outcome_rows()[-1]['tok'] == 965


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


def test_hours_start_at_the_opening_and_every_return_counts(kit_env, monkeypatch):
    """N474: the clock started when the kit first noted the MR, often just before the merge. N476: only the first day a task came back counted."""
    ctx = {k: {} for k in ('bugs', 'startAt', 'agents', 'local', 'goals', 'review', 'decisions', 'tokBy')}
    of = lambda runs=(), **tr: outcomes.task_outcome({'task': 'T1', 'envRuns': list(runs), 'track': {'created': '2026-12-01T13:00:00Z', 'done': True, 'doneAt': '2026-12-01T14:00:00Z', **tr}}, ctx)   # noqa: E731
    assert [of(openedAt=x)['hPromoted'] for x in ('2026-12-01T02:12:00+00:00', '2026-12-01T13:30:00Z', None)] == [11.8, 1.0, None]
    assert of(openedAt='2026-12-01T02:00:00Z')['hStart'] == 12.0 and of()['hStart'] == 1.0
    fail = lambda d: {'fail': 1, 'at': f'2026-12-{d}T10:00:00Z'}   # noqa: E731
    row = of([fail('30'), {'fail': 0, 'pass': 1, 'at': '2026-12-29T10:00:00Z'}, fail('28')], reopenedAt='2026-12-31T10:00:00Z')
    assert row['backAt'][:10] == '2026-12-28' and [x[8:10] for x in row['backMore']] == ['30', '31']
    monkeypatch.setattr(outcomes, 'read_outcome_rows', lambda: [{**row, 'at': '2026-12-31T10:00:00Z', 'area': 'web'}])
    monkeypatch.setattr(outcomes.util, 'now', lambda: outcomes._at('2026-12-31T12:00:00Z'))
    t = outcomes.outcome_stats(7)['tasks'][0]
    assert [x[8:10] for x in t['backs']] == ['28', '30', '31']
    kt = outcomes.perf_day_rows([dict(t, tok=n, done=True, at='2026-12-31T10:00:00Z') for n in (30_000_000, 0)], ['2026-12-31'], now=outcomes._at('2026-12-31T12:00:00Z'))
    cost = next(r for r in kt['usage'] if r['n'] == 'tokens per finished task')
    assert (cost['sub'], cost['t']) == ('1 of 2 tasks', '30.0M')
