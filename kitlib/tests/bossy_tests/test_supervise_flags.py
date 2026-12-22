"""Supervise flags: QA QUESTION only for a held run; page renderers smoke; the server sweep's
auto-fixes (left-out MR links, failed-testing routes, memory restarts, parked rows) (area supervise).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-flags. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, glob, json, os, time
import os.path as osp

import pytest
from _kit import paths

from bossy.lib import supervise_resources as sr
from bossy.lib import supervise_stats as ss   # supervise_stats.py: its page CSS is checked by ui-check, not here


def test_supervise_days_and_cpu_stats_with_no_stats_reset(kit_env):
    """With no stats reset, the day list starts today with no failures and the CPU stats still update."""
    # no stats reset = datetime.min (astimezone: Errno 22 on Windows); the sweep's aware time vs naive stamps
    at = datetime.datetime.now().astimezone()
    days = sr.supervise_days([], at, days=2, stats_from=datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    assert [d['day'] for d in days][0] == at.strftime('%Y-%m-%d') and all(d['failed'] is None for d in days)
    prior = {'at': ss.dt(at - datetime.timedelta(minutes=5)).isoformat(), 'samples': [{'at': ss.dt(at).isoformat()}]}
    assert isinstance(ss.update_cpu_stats(prior, at, dirs=[]), dict)


def test_builds_over_rate_skips_finished_agents(kit_env, monkeypatch):
    """BUILDS over gate.buildsPerHour: a live builder over the cap is named; a finished board agent or one under it is not; a run-named owner (no board row) is."""
    monkeypatch.setattr(sr, '_live', lambda o: o['agent'] not in ('done-1', 'run-1'))
    monkeypatch.setattr(sr.util, 'read_json_files', lambda d: [{'agent': 'live-1'}, {'agent': 'done-1'}])
    ends = [{'owner': a, 'event': 'end', 'code': 0, 'sec': 60} for a, n in (('live-1', 3), ('done-1', 3), ('run-1', 3), ('slow-1', 1)) for _ in range(n)]
    assert [b['name'] for b in sr.builds_over(ends, 2)] == ['live-1', 'run-1'] and sr.builds_over(ends, 0) == []


def test_flag_hours_add_the_current_hour_bucket():
    """A flag goes into a new bucket for this hour; older buckets are kept."""
    at = datetime.datetime.now().astimezone()
    old = {'h': (ss.dt(at) - datetime.timedelta(hours=2)).strftime('%Y%m%d%H'), 'f': []}
    out = ss.update_flag_hours([old], at, [{'level': 'WATCH', 'what': 'DEMO thing broke'}])
    assert [b['h'] for b in out] == [old['h'], ss.dt(at).strftime('%Y%m%d%H')] and out[-1]['f'][0]['l'] == 'WATCH'


def test_guard_flag_counts_one_agents_same_rule_again():
    """GUARD wasted trips: denied again = the same agent and rule within 5 min; other agents or rules are no repeat."""
    row = lambda a, w, m: {'session': 's1', 'agentId': a, 'why': f'kit guard: x ({w})', 'at': f'2026-12-09T10:{m:02d}:00+00:00'}
    d = [row('a', 'base-tool grep', 0), row('b', 'base-tool grep', 1), row('a', 'base-tool chain', 2), row('a', 'base-tool grep', 3), row('a', 'base-tool grep', 9)]
    assert sr.wasted_trips(d, []) == 'session s1 5 (1 denied again)'
    g = sr.guard_rule   # the WATCH's top rules and audit -Stream guard's [rule]
    assert [g('x (base-tool grep; AGENTS.md)'), g('y (script-fault path-missing) (faults 2026-12-08)'), g('z (rule write-place)'), g(None)] == ['base-tool grep', 'script-fault path-missing', 'write-place', '']
    assert g('kit guard: Read from line 2 of D:/a/b.py') == g('kit guard: Read from line 7 of D:/c.py')   # untagged: one key, no paths


def test_audit_stream_guard_lists_blocks_alone(kit_env, capsys):
    import pytest
    from _kit import cli, log
    from bossy.lib import report
    log.write_log('guard', 'deny', {'session': 's1', 'tool': 'Bash', 'why': 'kit guard: x (base-tool grep; AGENTS.md)', 'cmd': 'grep -r foo .'})
    log.write_log('calls', 'error', {'error': 'noise'})
    assert report.audit(since='1h', stream='guard') == 0
    out = capsys.readouterr().out
    assert '[base-tool grep] -> grep -r foo .' in out and 'noise' not in out and '1 events' in out
    with pytest.raises(cli.Stop) as e:   # a -Since it cannot read: usage, never a silent last day
        report.audit(since='2w')
    assert e.value.code == 2


def test_auto_deploy_due_only_for_auto_targets_past_the_lag(kit_env, kit_conf, monkeypatch):
    """READY auto-word targets lagging past deploy.autoDueMinutes: ACT; an ask target never; production only under its own key; a hold or a person-deployed row: none."""
    import json
    from types import SimpleNamespace
    from _kit import paths
    from bossy.lib import deploys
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
        res = deploys.supervise_flags_deploys(sw=sw)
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
    act = [r['action'] for r in deploys.supervise_flags_deploys(sw=sw) if r.get('what', '').startswith('AUTO DEPLOY DUE')]
    assert len(act) == 1 and 'deploy merge -Repo svc -To svc-staging -Mr' in act[0] and 'deploy run' not in act[0]   # its row's own verb: a branch deploy merges
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'target': 'main', 'deploys': [
        {'target': 'svc-staging', 'ssh': {'host': 'h'}}, {'target': 'svc-prod', 'production': True}]}]})
    os.remove(pc)
    res = deploys.supervise_flags_deploys(sw=sw)
    assert not [r for r in res if r.get('what', '').startswith('AUTO DEPLOY DUE')]   # no deployCmd, no branch: a person deploys, no opsy word
    assert any('svc-staging' in r.get('info', '') and "waits for a person's deploy" in r['info'] for r in res)


def _question(run_id):
    from _kit import paths
    d = osp.join(paths.kit_path('qa-runs'), run_id)
    os.makedirs(d, exist_ok=True)
    t = datetime.datetime.now() - datetime.timedelta(hours=2)
    with open(osp.join(d, 'lead-notes.md'), 'w', encoding='utf-8') as f:
        f.write(f"- {t:%H}:{t:%M} T1: which tenant?\n")


def test_qa_question_only_for_a_held_run(kit_env, monkeypatch):
    monkeypatch.setattr(sr, '_p', lambda k, d=0.0: {'qa.questionWatchMinutes': 30, 'supervise.windowHours': 48}.get(k, d))
    _question('testy-parity-3')
    assert list(sr.qa_question_flags(held=lambda run: False)) == []   # stopped run, no board row: dropped
    fl = list(sr.qa_question_flags(held=lambda run: run == 'testy-parity-3'))
    assert len(fl) == 1 and fl[0]['kind'] == 'QA QUESTION'
    assert list(sr.qa_question_flags()) == []   # default: no board row, no launch record
    naive = datetime.datetime.now()   # the sweep's sw.dt: naive local (TypeError vs the aware file time)
    assert len(list(sr.qa_question_flags(naive, held=lambda run: True))) == 1   # hit
    assert list(sr.qa_question_flags(naive, held=lambda run: False)) == []   # miss


def test_left_out_rechecks_the_live_task(kit_env, monkeypatch):
    import json
    from _kit import paths, tracker
    from pokey.lib import prepare
    d = osp.join(paths.kit_path('qa-runs'), 'testy-lo-1')
    os.makedirs(d, exist_ok=True)
    left = [{'id': 'A1', 'reason': 'no "Testing doc (human):" link', 'fix': 'devy'}, {'id': 'B2', 'reason': 'no MRs (tracking or task links)', 'fix': 'devy'},
            {'id': 'C3', 'reason': 'no MRs (tracking or task links)', 'fix': 'devy'}]
    with open(osp.join(d, 'run.json'), 'w', encoding='utf-8') as f:
        json.dump({'started': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'items': [], 'left': left}, f)
    monkeypatch.setattr(sr, '_p', lambda k, d=0.0: {'qa.untestedHours': 9999}.get(k, d))
    assert [x['who'] for x in sr.qa_left_out_flags(cleared=lambda i, r: False)] == ['A1 (testy-lo-1)', 'B2 (testy-lo-1)', 'C3 (testy-lo-1)']   # real gaps flag
    assert [x['who'] for x in sr.qa_left_out_flags(cleared=lambda i, r: i == 'B2')] == ['A1 (testy-lo-1)', 'C3 (testy-lo-1)']
    # the real check: MRs in the tracking file / links in the text, doc link in the text
    monkeypatch.setattr(prepare, 'guide_doc_spec', lambda: {'rx': r'Testing doc \(human\)', 'label': 'Testing doc (human)', 'key': 'human', 'legacy': 'human'})
    live = {'A1': {'name': 'a', 'description': '**Testing doc (human):** [open](https://h/1)\nhttps://git.x/g/repo-a/-/merge_requests/7'},
            'B2': {'name': 'b', 'description': 'no links'}, 'C3': {'name': 'c', 'description': 'https://git.x/g/repo-a/-/merge_requests/9'}}
    monkeypatch.setattr(tracker, 'get_task', lambda i: live.get(i))
    why = {'A1': left[0]['reason'], 'B2': left[1]['reason'], 'C3': left[0]['reason']}
    assert prepare.left_out_cleared('A1', why['A1']) is True       # doc + MR now there
    assert prepare.left_out_cleared('B2', why['B2']) is False      # still no MRs
    assert prepare.left_out_cleared('C3', why['C3']) is False      # MR, still no doc
    assert prepare.left_out_cleared('A1', 'not live on rm-staging') is False
    live['B2']['description'] = 'https://git.x/g/repo-a/-/merge_requests/9'
    assert prepare.left_out_cleared('B2', why['B2']) is False      # MRs now, doc still missing: prepare would leave it out again
    assert len(list(sr.qa_left_out_flags(cleared=lambda i, r: 1 / 0))) == 3   # tracker error keeps the flags
    assert [x['who'] for x in sr.qa_left_out_flags()] == ['B2 (testy-lo-1)', 'C3 (testy-lo-1)']   # default wiring: A1 cleared live
    views = []
    monkeypatch.setattr(tracker, 'get_task', lambda i: views.append(i) or live.get(i))
    assert len(list(sr.qa_left_out_flags())) == 2 and views == []   # A1 cleared, B2, C3 'still left out' within the hour: no view
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=61)
    assert len(list(sr.qa_left_out_flags(now=later))) == 2 and views == ['B2', 'C3']   # the hour is over: asked again
    live['B2']['status'] = 'Closed'
    assert prepare.left_out_cleared('B2', why['B2']) is True       # closed: nothing to test
    seen = []
    assert len(list(sr.qa_left_out_flags(cleared=lambda i, r: seen.append(i) or True, room=lambda: 1 - len(seen)))) == 2   # 1 call left: A1 only
    assert seen == ['A1']


def test_land_gone_holder(kit_env):
    from bossy.lib import supervise as sv
    now = datetime.datetime.now(datetime.timezone.utc)
    at = lambda m: (now - datetime.timedelta(minutes=m)).isoformat()
    held = {'holder': 'kitty-9', 'session': 's9', 'dir': 'D:/w', 'at': at(12)}
    rows = [{'session': 's9', 'status': 'active'}]
    t, no = now.timestamp(), (lambda d: False)
    assert sv.land_gone(None, rows, t, lambda e: 99, no, False) is None
    assert sv.land_gone(held, rows, t, lambda e: 1, no, False) is None          # beats: live
    assert sv.land_gone(held, rows, t, lambda e: 30, no, False) == 12          # turn ended before HELD: gone since HELD
    assert sv.land_gone(held, rows, t, lambda e: 30, lambda d: d == 'D:/w', False) is None   # its kit-tests run
    assert sv.land_gone(dict(held, at=at(2)), rows, t, lambda e: 30, no, False) is None      # HELD 2 min ago: not yet
    assert sv.land_gone(held, [dict(rows[0], status='left')], t, lambda e: 1, no, False) == 12   # left the board
    assert sv.land_gone(held, [{'session': 's10', 'agent': 'kitty-9', 'status': 'active'}], t, lambda e: 1, no, False) is None   # re-joined
    train = {'holder': 'land-train', 'at': at(8)}
    assert sv.land_gone(train, [], t, lambda e: 0, no, True) is None and sv.land_gone(train, [], t, lambda e: 0, no, False) == 8


def test_workflows_skip_torn_lines_and_closed_runs(kit_env, monkeypatch, tmp_path):
    """A torn journal line is skipped, never fails the section; a run launch -Done closed raises no DECISION LOOP."""
    from _kit import status as kstatus
    from bossy.lib import outcomes, supervise as sv
    dirs = []
    for name in ('wf_open', 'wf_done'):
        d = tmp_path / name
        d.mkdir()
        ev = [{'type': 'started', 'agentId': 'a1', 'label': 'build:p3'}, {'type': 'completed'}]
        (d / 'journal.jsonl').write_text('\n'.join(json.dumps(e) for e in ev) + '\n{"type": "res', encoding='utf-8')
        dirs.append(str(d))
    _launch('done', runId='wf_done', completed='2026-12-21T16:40:56Z')
    monkeypatch.setattr(kstatus, 'recent_workflow_dirs', lambda scope='': dirs)
    monkeypatch.setattr(outcomes, 'decision_loops', lambda ev, w: [{'label': 'build:p3', 'created': None, 'what': f'DECISION LOOP {osp.basename(w)}', 'action': 'x'}])
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {})
    sv.sec_workflows(sw)
    assert [f['what'] for f in sw.flags if 'LOOP' in f['what']] == ['DECISION LOOP wf_open']
    from crafty.lib.supervise_report import running_now
    st = [{'agentId': a, 'label': l} for a, l in (('v0', 'verify:T1'), ('v1', 'verify:T1~retry1'), ('c0', 'close:T1'), ('c1', 'close-retry:T1'),
                                                   ('v2', 'verify:T1'), ('v3', 'verify:T2~retry1'), ('v4', 'verify:T2~retry2'))]
    from _kit import status as kst   # run_state / run_closeable count through journal_running
    assert [s['agentId'] for s in running_now(st, ['v2', 'c1'])] == ['v4'] == [s['agentId'] for s in kst.journal_running(st, ['v2', 'c1'])]   # a superseded retry is no running step: never STUCK
    st = [{'agentId': a, 'label': l} for a, l in (('s0', 'ship:A1'), ('s1', 'ship:A1@redo'), ('s2', 'ship:A1@redo2'))]
    assert [s['agentId'] for s in running_now(st, ['s0'])] == ['s2'] == [s['agentId'] for s in kst.journal_running(st, ['s0'])]   # a live run's newest redo stays running


def test_retro_counts_finished_runs_in_spaced_journals(kit_env, monkeypatch, tmp_path):
    """A journal json.dumps wrote ('"label": "build:') counts as a finished dev run; no model override adds no args text."""
    from bossy.lib import outcomes, usage, supervise as sv
    (tmp_path / 'journal.jsonl').write_text(json.dumps({'type': 'started', 'label': 'build:p1'}) + '\n', encoding='utf-8')
    monkeypatch.setattr(outcomes, 'retro_since', lambda: None)
    monkeypatch.setattr(outcomes, 'retro_due', lambda run_finished=False: '3 signal(s)' if run_finished else None)
    monkeypatch.setattr(usage, 'model_arg', lambda: None)
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {})
    sw.wf_dirs = [str(tmp_path)]
    sv.sec_retro(sw)
    assert [f['what'][:10] for f in sw.flags] == ['retro due:'] and 'None' not in sw.flags[0]['action']


def test_track_lines_skip_held_and_closed_tasks(kit_env, monkeypatch):
    """track run lines read the task store: a held promotion's LAG and a closed track's LAG (an older background result) are dropped."""
    from _kit import jsonio
    from bossy.lib import supervise as sv
    from crafty.lib import task_items
    monkeypatch.setattr(task_items, 'track_line_stale', lambda l: False)
    jsonio.update_tracking(lambda t: t['tasks'].update({k: dict(v, task=k) for k, v in (('T1', {'done': True}), ('T2', {'holdPromotion': 'x'}), ('T3', {}))}))
    skip = sv.track_skip(sv.tracking().get('tasks') or {})
    lines = [f"LAG {t}: all MRs merged at 10:00, status still 'review'" for t in ('T1', 'T2', 'T3')] + ['ATTENTION T1: grp/web!1 opened (conflict)']
    assert [l for l in lines if not skip(l)] == lines[2:]


def test_section_act_survives_a_skipped_section(kit_env, monkeypatch):
    """An ACT a section adds records its section: a later sweep that skips that section keeps the ACT, never drops or re-wakes it."""
    from bossy.lib import supervise as sv, supervise_tick as tk
    from crafty.lib import task_items
    monkeypatch.setattr(task_items, 'naming_on', lambda: True)
    monkeypatch.setattr(task_items, 'tag_gap_flag', lambda: {'level': 'ACT', 'what': 'TAGS: 2 branches have no task tag', 'action': 'Rename them.', 'kind': 'TAGS'})
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {})
    sw.cur = 'tags'
    sv.sec_tags(sw)
    st = {}
    assert len(tk.update_acts(st, sw.flags, sw.now, {'tags'}, sw.act_sec)) == 1 and sw.flags[0]['kind'] == 'TAGS'
    assert tk.update_acts(st, [], sw.now + 60, set(), {}) == [] and [o['section'] for o in st['wake'].values()] == ['tags']


def test_agent_builds_match_whole_folders(monkeypatch, tmp_path):
    """release stops the builds inside an agent's worktree: kitty-1 and its subfolders, never kitty-10."""
    w = tmp_path / 'kitty-1'
    rows = [{'owner': 'a', 'dir': str(tmp_path / 'kitty-10')}, {'owner': 'b', 'dir': str(w / 'sub')}, {'owner': 'c', 'dir': str(w) + os.sep}, {'owner': 'd'}]
    monkeypatch.setattr(sr, '_ledger_entries', lambda live: rows)
    assert [t['owner'] for t in sr.agent_builds('nobody', [str(w)])] == ['b', 'c']


def test_api_beat_ledger_counts_adapter_calls(kit_env, monkeypatch):
    from _kit import adapters, params
    from crafty.lib import process_gates as pg
    from _kit import tracker as T
    adapters.register('tracker', 'apifake', {'view': lambda a, v: {'id': a.get('id'), 'name': 'n'}, 'url': lambda a, v: 'u'})
    cfg = {'supervise.apiCallsPerBeat': 2, 'supervise.apiCacheMinutes': 25}
    monkeypatch.setattr(params, 'num', lambda k, d=None, c='': cfg.get(k, d))
    monkeypatch.setattr(params, 'add_obs', lambda *a, **k: None)
    for k in ('KIT_API_LEDGER', 'KIT_API_BEAT', 'KIT_API_WHO'):
        monkeypatch.delenv(k, raising=False)   # start_api_beat sets them: undone after the test
    adapters.invoke('tracker', 'apifake', 'view', {'id': 1})   # no beat: nothing recorded
    assert pg.api_calls() == [] and pg.api_room() == 2
    ld = pg.start_api_beat()
    monkeypatch.setenv('KIT_API_WHO', 'flags')   # setenv: undone after the test (delenv of an unset name records nothing)
    for i in range(3):
        adapters.invoke('tracker', 'apifake', 'view', {'id': i})
    adapters.invoke('tracker', 'apifake', 'url', {'id': 1})   # no call made: not counted
    assert pg.api_calls() == ['tracker view flags'] * 3 and pg.api_room() == 0
    f = pg.api_beat_flag()
    assert f['level'] == 'WATCH' and 'API budget: 3 ' in f['what'] and 'flags (view) 3' in f['what']
    assert not osp.exists(ld) and 'KIT_API_LEDGER' not in os.environ and 'KIT_API_BEAT' not in os.environ
    monkeypatch.setenv('KIT_API_LEDGER', ld)   # a detached child of the ended beat
    adapters.invoke('tracker', 'apifake', 'view', {'id': 9})
    assert not osp.exists(ld)
    pg.start_api_beat()
    assert pg.api_beat_flag() is None   # under the cap
    monkeypatch.setattr(T, '_ensure', lambda: 'apifake')   # a later beat reuses a view (supervise.apiCacheMinutes); a kit write, fresh or age refetch
    racing = []   # a kit write that lands during the view: that view is not kept
    monkeypatch.setattr(T, '_view', lambda x: (racing and (T.clear_memo(x), racing.pop()), adapters.invoke('tracker', 'apifake', 'view', {'id': x}))[-1])

    def beat(step=lambda: None, fresh=False):
        pg.start_api_beat(), T._MEMO.clear(), step(), T.get_task('P1', fresh=fresh)
        n = len(pg.api_calls())
        pg.api_beat_flag()
        return n
    old = lambda: [os.utime(f, (0, time.time() - 26 * 60)) for f in glob.glob(osp.join(paths.kit_path('cache'), 'api-memo', 'ttl', '*'))]
    assert [beat(), beat(), beat(lambda: T.clear_memo('P1')), beat(fresh=True), beat(old), beat()] == [1, 0, 1, 1, 1, 0]
    assert [beat(lambda: (T.clear_memo('P1'), racing.append(1))), beat(), beat()] == [1, 1, 0]
    cfg['supervise.apiCacheMinutes'] = 0   # off: every beat views again
    assert [beat(), beat()] == [1, 1]
    cfg['supervise.apiCacheMinutes'] = 25
    beat(), T._MEMO.clear(), monkeypatch.setenv('KIT_API_LEDGER', ld)   # a child of an ended beat: no copy read
    monkeypatch.setattr(adapters, 'invoke', lambda *a: racing.append('view') or {'id': 'P1', 'name': 'n'})
    T.get_task('P1')
    assert racing == ['view']


def test_brief_names_every_group_to_account_for():   # crafty/lib/supervise_report.py format_supervise_out: the heartbeat reply covers each group
    from crafty.lib.supervise_report import format_supervise_out
    d = {'at': '2026-12-14T10:00:00', 'rows': [], 'flags': [{'level': 'ACT', 'kind': 'deploy', 'what': 'x', 'action': 'y'},
                                                          {'level': 'WATCH', 'kind': 'env', 'what': 'a'}, {'level': 'WATCH', 'kind': 'env', 'what': 'b'}]}
    out = format_supervise_out(d, d, 'x')
    assert any(x.startswith('ACCOUNT FOR · 2 group(s): ACT deploy x1, WATCH env x2') for x in out)
    assert any(x.startswith('ACCOUNT FOR · 2 group(s)') for x in format_supervise_out(d, d, ''))   # the chat route too
    assert not any('ACCOUNT FOR' in x for x in format_supervise_out({**d, 'flags': []}, d, 'x'))   # nothing to account for: no line
    from bossy.lib import supervise as sv   # the heartbeat reads the saved report: its rows under 'agents', both routes
    saved = sv.saved_rows({'at': d['at'], 'flags': [], 'agents': [{'state': 'ACTIVE', 'name': 'k1 (kitty)'}, {'state': 'FINISHED'}]})
    assert format_supervise_out(saved, saved, 'x')[-1].startswith('1 agent(s) active')
    from crafty.lib import supervise_report as srep
    assert srep.report_data(saved)['status'][0]['agent'] != '—'
    ci = [{'level': 'WATCH', 'kind': 'CI', 'what': f'CI pipeline {n} failed: quota'} for n in (11, 12, 13)]   # one alert per pipeline: one line
    area = {'level': 'WATCH', 'kind': 'AREA', 'what': 'AREA a!1 (2 outside x/y/**, x/z/**: x/q.ts, x/r.ts, x/s.ts)', 'action': 'ask a/b, a/c'}
    out = format_supervise_out({**d, 'flags': ci + [area]}, d, 'x')
    assert out[1:3] == ['WATCH · CI · CI pipeline 11 failed: quota (x3 alike, also: 12, 13)', 'WATCH · AREA · AREA a!1 (2 outside x/y/** +1 more: x/q.ts +2 more) -> ask a/b, a/c']
    retry = [{**f, 'action': f"retry {f['what'].split()[2]}"} for f in ci]   # different actions never merge
    assert sum(x.startswith('WATCH · CI') for x in format_supervise_out({**d, 'flags': retry}, d, 'x')) == 3
    from crafty.lib.supervise_report import acked
    assert acked(area, ['AREA · AREA a!1 (2 outside x/y/** +1 more: x/q.ts +2 more)']) and acked(ci[0], [out[1].split(' · ', 1)[1]])   # a pasted brief line acks its flag
    assert not acked({**area, 'what': 'AREA a!1 (2 outside x/y/**, x/z/**: x/q.ts, x/r.ts, x/s.ts, x/t.ts)'}, ['AREA · AREA a!1 (2 outside x/y/** +1 more: x/q.ts +2 more)'])   # a grown list is a new flag
    assert [acked(f, [out[1].split(' · ', 1)[1]]) for f in ci + [{**ci[0], 'what': 'CI pipeline 14 failed: quota'}]] == [True, True, True, False]   # a merged line acks each listed flag, not a new one
    stuck = [{'level': 'WATCH', 'kind': 'STUCK', 'what': f'STUCK {t}: no beat 40 min (retry {r})'} for t, r in (('T15', 3), ('T16', 4))]
    line = format_supervise_out({**d, 'flags': stuck}, d, 'x')[1].split(' · ', 1)[1]
    assert 'x2 alike' in line and all(acked(f, [line]) for f in stuck), line


def test_per_task_flags_count_as_one_watch_group():   # supervise_report.flag_groups: brief, ACCOUNT FOR, dashboard chip and table agree
    from crafty.lib import supervise_report as srep
    one = lambda t: {'level': 'WATCH', 'kind': 'IN TEST UNTESTED', 'who': t, 'problem': 'no QA run covers it', 'what': f'IN TEST UNTESTED {t}: 9 h', 'group': 'tasks in test with no QA run'}
    fl = [one('T1'), one('T2'), one('T3'), {'level': 'WATCH', 'kind': 'env', 'what': 'a'}]
    d = {'at': '2026-12-14T10:00:00', 'rows': [], 'flags': fl}
    assert [len(g) for g in srep.flag_groups(fl)] == [3, 1]   # every task stays inside its group
    out = srep.format_supervise_out(d, d, 'x')
    assert any(x.startswith('WATCH · IN TEST UNTESTED · 3 tasks in test with no QA run · T1, T2, T3') for x in out)
    assert any('ACCOUNT FOR · 2 group(s): WATCH IN TEST UNTESTED x1, WATCH env x1' in x for x in out) and any(x.endswith('0 ACT · 2 WATCH') for x in out)
    assert [r['who'] for r in srep.report_data(d)['flags']] == ['T1, T2, T3', 'coordinator']   # the chat table: one row per group
    two = [{'level': 'ACT', 'kind': 'HANDOFF', 'who': w, 'problem': 'over budget', 'action': f'brief {w}', 'what': f'HANDOFF {w}'} for w in ('a', 'b')]
    assert [len(g) for g in srep.flag_groups(two)] == [1, 1]   # no group noun: different actions never merge
    line = next(x for x in out if x.startswith('WATCH · IN TEST UNTESTED'))
    assert all(srep.acked(f, [line]) for f in fl[:3]) and not srep.acked(fl[3], [line])   # the pasted group line hides the group only
    assert srep.acked(fl[1], ['IN TEST UNTESTED T2']) and not srep.acked(fl[0], ['IN TEST UNTESTED T2']) and srep.acked(fl[2], ['IN TEST UNTESTED'])   # -Ack: one task, or the group


def test_in_test_untested_skips_closed_and_live_run_items(kit_env, monkeypatch):   # supervise_resources.qa_left_out_flags
    import json
    from _kit import jsonio, paths, tracker
    long_ago = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=30)).isoformat()
    for t in ('U1', 'U2', 'U3'):
        jsonio.update_task_index(t, lambda x: x.__setitem__('inTestAt', long_ago))
    d = osp.join(paths.kit_path('qa-runs'), 'testy-live-1')
    os.makedirs(d, exist_ok=True)
    with open(osp.join(d, 'run.json'), 'w', encoding='utf-8') as f:   # started before U3 entered test again: only a live run covers it
        json.dump({'started': (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=40)).isoformat(), 'items': [{'task': 'U3'}], 'left': []}, f)
    monkeypatch.setattr(sr, '_p', lambda k, d=0.0: {'qa.untestedHours': 8}.get(k, d))
    status = {'U1': 'Closed', 'U2': 'in test', 'U3': 'in test'}
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'name': i, 'status': status[i]})
    real_hook = tracker.hook
    monkeypatch.setattr(tracker, 'hook', lambda n: (lambda s, scope='': {'Closed': 'closed', 'in test': 'inTest'}.get(s, '')) if n == 'tracker_status_key' else real_hook(n))
    monkeypatch.setattr(tracker, 'statuses', lambda: {'closed': ['Closed'], 'inTest': ['in test']})
    who = lambda **k: [x['who'] for x in sr.qa_left_out_flags(room=lambda: 9, **k) if x.get('kind') == 'IN TEST UNTESTED']
    assert who(held=lambda r: False) == ['U2', 'U3']   # U1 closed in the tracker: no flag, inTestAt dropped
    assert 'inTestAt' not in jsonio.read_state(paths.task_file('U1'))
    assert who(held=lambda r: True) == ['U2']          # U3 is an item of a live run
    status['U2'] = 'Closed'
    assert who(held=lambda r: False) == ['U2', 'U3']   # U2 was seen in test a minute ago: asked again only after an hour
    calls = []
    status['U4'] = 'blocked'   # no kit role: the flag stays, and one view an hour
    jsonio.update_task_index('U4', lambda x: x.__setitem__('inTestAt', long_ago))
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: calls.append(i) or {'name': i, 'status': status[i]})
    assert 'U4' in who(held=lambda r: False) and 'U4' in who(held=lambda r: False) and calls.count('U4') == 1


def test_merged_items_finish_a_quiet_row():   # crafty/lib/supervise_report.py merged_at: FINISHED, never STUCK
    from crafty.lib.supervise_report import merged_at
    j = datetime.datetime(2026, 12, 6, 10, 0)
    trk = {'T1': {'mergedSeenAt': '2026-12-06T11:00:00'}, 'T2': {'done': True, 'doneAt': '2026-12-06T12:00:00'}, 'T3': {'mergedSeenAt': '2026-12-06T09:00:00'}}
    assert merged_at(trk, 'T1, T2', j) == datetime.datetime(2026, 12, 6, 12, 0)
    assert merged_at(trk, 'T1 T9', j) is None and merged_at(trk, '', j) is None   # one not merged / no items
    assert merged_at(trk, 'T3', j) is None   # merged before it joined: a fix round
    assert merged_at({'T4': {'mergedSeenAt': '2026-12-06T11:00:00', 'reopenedAt': '2026-12-06T12:00:00'}}, 'T4', j) is None   # reopened after


def test_stop_learn_signals_findings_once_per_run(kit_env, monkeypatch, tmp_path):
    """Text and dict findings become signals; a second record of the same run adds none."""
    import json
    from _kit import log, status
    wf = tmp_path / 'wf_x'
    wf.mkdir()
    rows = [{'type': 'started', 'agentId': 'a1', 'label': 'review:x'},
            {'type': 'result', 'agentId': 'a1', 'result': {'findings': ['plain text', {'severity': 'blocking', 'problem': 'p'}], 'checks': ['c']}},
            {'type': 'result', 'agentId': 'a1', 'result': 'a plain string result'}]   # a paused run's agents return strings
    (wf / 'journal.jsonl').write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
    rec = tmp_path / 'rec.json'
    rec.write_text('{}', encoding='utf-8')
    got = []
    monkeypatch.setattr(status, 'workflow_dirs', lambda: [str(wf)])
    monkeypatch.setattr(log, 'write_log', lambda *a, **k: got.append(a[2]))
    monkeypatch.setattr(sr, 'run_cmd', lambda *a, **k: '')
    from bossy.lib import launch, recover
    for mod, fn in ((launch, 'stopped_runs'), (launch, 'resolve_run_id'), (recover, 'set_launch_field'), (recover, 'wt_state')):
        monkeypatch.setattr(mod, fn, lambda *a, **k: None)
    sr.stop_learn({'run': 'testy-x', 'runId': 'wf_x', 'file': str(rec), 'leaf': ''}, 'pause')
    assert any(g['kind'] == 'defect-missed' for g in got)
    n, rec2 = len(got), tmp_path / 'rec2.json'
    rec2.write_text('{}', encoding='utf-8')
    assert sr.stop_learn({'run': 'testy-x', 'runId': 'wf_x', 'file': str(rec2), 'leaf': ''}, 'launch -Done') == [] and len(got) == n


def test_pause_holds_name_the_resume_command_and_keep_the_pause(monkeypatch, tmp_path):
    """A paused run's hold names `bossy.py resume -Run <run>` and leaves the pause file paused."""
    import json
    from _kit import paths
    f = tmp_path / 'pause-x.json'
    f.write_text(json.dumps({'run': 'testy-9', 'state': 'paused', 'reason': 'owner'}), encoding='utf-8')
    monkeypatch.setattr(paths, 'kit_path', lambda *a, **k: str(tmp_path))
    out = sr.pause_holds_for('testy-9')
    assert len(out) == 1 and 'bossy.py resume -Run testy-9' in out[0] and json.loads(f.read_text(encoding='utf-8'))['state'] == 'paused'


def test_qa_parent_views_run_a_few_at_a_time(monkeypatch, tmp_path):
    """The QA-parent prefetch keeps QA_VIEW_PARALLEL tracker views running; the parent asked for always starts; supervise reads QA_BUGS;
    QA findings Items get one ACT per task until bugbrief or track route takes them (qaBriefed)."""
    from _kit import net
    from crafty.lib import process_gates as pg
    class P:
        pid = 7

        def poll(self):
            return None
    started = []
    monkeypatch.setattr(net, 'start_exe', lambda exe, args: started.append(args[-1] if '-Full' in args else 'no -Full') or {'p': P()})   # the parse needs the whole task
    monkeypatch.setattr(pg, 'QA_BUGS', {'views': {}, 'pending': [f'T{i}' for i in range(9)]})
    pg._fill_views()
    assert started == ['T0', 'T1', 'T2', 'T3'] and len(pg.QA_BUGS['pending']) == 5
    pg._fill_views('T7')
    assert started[-1] == 'T7' and 'T7' not in pg.QA_BUGS['pending']
    from _kit import proc
    from bossy.lib import supervise as sv
    idx, killed, left = {f'T{i}': {'at': 'x'} for i in range(9)}, [], iter([True, False])
    monkeypatch.setattr(net, 'receive_exe', lambda h, t: net.ExeResult(0, '{"subtasks": []}', '', False))
    monkeypatch.setattr(proc, 'kill_tree', killed.append)
    monkeypatch.setattr(pg, 'update_qa_parents', lambda change: change(idx))
    monkeypatch.setattr(sv, 'tracking', lambda: {})
    monkeypatch.setattr(pg, 'QA_BUGS', {'recent': [], 'parents': list(idx), 'pending': list(idx), 'views': {}})
    fin = tmp_path / 'finalize.json'
    fin.write_text(json.dumps({'subtasks': [{'id': 'A', 'findings': ['QA1', 'QA2']}, {'id': 'B', 'findings': ['QA1']}, {'id': 'C', 'bug': 'B-1'}]}), encoding='utf-8')
    monkeypatch.setattr(pg, 'qa_run_files', lambda name, days=0: [str(fin)])
    from _kit import jsonio
    monkeypatch.setattr(jsonio, 'read_state', lambda f: {'qaBriefed': ['QA1']} if str(f).endswith(('A.json', 'B.json')) else {})
    started.clear()
    pg._fill_views()
    sw = sv.Sweep(0, {})
    sw.within = lambda name: next(left)   # the budget ends after the first parent
    sv.sec_qa_bugs(sw)
    assert started == ['T0', 'T1', 'T2', 'T3'] and killed == [7] * 4   # no second prefetch, no view outlives the section
    assert [k for k, o in idx.items() if o.get('seen')] == ['T0']   # only the parent read is stamped
    assert [f['what'] for f in sw.flags if 'QA findings' in f['what']] == ['QA findings on A not being fixed: QA2']   # B's only Item was briefed


def test_write_budget_names_only_kit_writers(monkeypatch):
    monkeypatch.setattr(ss, 'param', lambda k, d=0: 10)
    rows = [{'n': 'NTFS metadata C:', 'a': 'tracer', 'k': 0, 'day': 18.0}, {'n': 'kit files · a / b', 'a': 'tracer', 'k': 1, 'day': 7.0},
            {'n': 'python · bossy.py', 'a': 'kit', 'k': 1, 'day': 1.5}]
    fl = ss.write_budget_flag({'days': [{'k': 14.0, 'm': 70.0}], 'rows': rows, 'more': []})
    assert 'kit files · a / b (tracer) 7 GB' in fl['what'] and 'NTFS' not in fl['what']
    cls = [ss.write_class({'f': f, 'p': 'git', 'x': 'a.txt'}, ['D:/work/kit', 'D:/work/wts']) for f in
           ('D:\\work\\kit\\rt\\tmp\\kit-tests\\20261210-130536-x\\tmp', 'D:\\work\\kit', 'D:\\work\\wts\\a-repo\\src', 'D:\\work\\kit\\st\\qa-runs\\bugfix-x')]   # the kit's sub-folder, never a run
    assert cls == [['kit files · work / kit · rt/tmp/kit-tests', 1], ['kit files · work / kit', 1], ['kit files · work / wts', 1], ['kit files · work / kit · st/qa-runs', 1]]


def test_write_history_error_is_a_watch(kit_env, monkeypatch):
    for n, f in {'write_owners': lambda *a: {}, 'write_tracer_conf': lambda: None, 'read_write_tracer': lambda *a: None, 'write_procs': lambda: [],
                 'disk_written': lambda: {}, 'kit_dirs': lambda: [], 'write_budget_flag': lambda v: None, 'write_view': lambda *a: {},
                 'update_write_stats': lambda *a: {'at': 'x', 'acc': {}, 'samples': [{'at': 'x', 's': 60}], 'hour': {}, 'redo': [], 'flags': []},
                 'update_write_history': lambda *a: 1 / 0}.items():
        monkeypatch.setattr(ss, n, f)
    monkeypatch.setattr(ss, 'IS_WIN', True)
    ss.jsonio.write_atomic(ss.osp.join(ss.paths.kit_path('cache', create=True), 'supervise-writes.json'), '{"samples":[{"at":"x","s":60}]}')
    fl = ss.supervise_flags_writes()   # a cached sample's bad `at` is skipped, the history error is a WATCH
    assert [(f['level'], f['what']) for f in fl] == [('WATCH', 'disk writes write history: ZeroDivisionError: division by zero')]
    assert ss.dt('12/04/2026 10:30:00') == datetime.datetime(2026, 12, 4, 10, 30) and ss.dt('x') is None   # clock.parse: a ps1 stamp reads


def test_tracer_share_keeps_ntfs_metadata_writes_in_one_row():
    """$Mft writes form one NTFS-metadata row; real file writes split by I/O share."""
    t = datetime.datetime(2026, 12, 8, 19)
    procs = [{'n': 'python · test_a.py', 'c': 'python -m pytest test_a.py', 'g': 9.0, 'k': 1}, {'n': 'python · b.py', 'c': 'python b.py', 'g': 1.0, 'k': 1}]
    rows = [{'t': t, 'p': 'python', 'f': 'D:\\$Mft', 'x': '', 'mb': 1024.0}, {'t': t, 'p': 'python', 'f': 'D:\\w', 'x': 'a', 'mb': 512.0}]
    out = ss.tracer_share({'rows': rows}, t - datetime.timedelta(hours=1), t, procs)
    assert out['NTFS metadata D: · python'] == 1.0 and out['@new']['NTFS metadata D: · python'] == 1
    assert (out['python · test_a.py'], out['python · b.py']) == (0.45, 0.05)   # real file writes still split by I/O share


def test_dep_source_flags_name_each_missing_path(monkeypatch, tmp_path):
    """A linkFrom list flags each missing path by name; paths that exist are not flagged."""
    from _kit import config
    from bossy.lib import localenv_supervise as ls
    from crafty.lib import wt_pool
    have, gone = str(tmp_path), str(tmp_path / 'gone')
    monkeypatch.setattr(config, 'value', lambda k, d=None: [{'name': 'web', 'linkFromByTarget': {'main': [have, gone], 'rel': have}}] if k == 'repos' else d)
    monkeypatch.setattr(wt_pool, 'dep_stores_unnamed', lambda: [])
    assert [f['what'].split(' (')[0] for f in ls.dep_source_flags()] == [f'DEP SOURCE MISSING: web {gone}']   # a list names paths, not its repr


def test_page_renderers_smoke(kit_env):
    now = datetime.datetime.now().replace(microsecond=0)
    h = sr.page_helpers({'at': now.isoformat(), 'next': '15 min'})
    assert 'id=sec-flagmap' in ss.flag_heat(h, [{'h': now.strftime('%Y%m%d%H'), 'f': [{'l': 'ACT', 'k': 'DISK', 'y': 'd', 't': 'DISK D: low'}]}])
    assert 'All clear' in ss.flag_table(h, [], [], [])
    cpu = {'samples': [{'at': (now - datetime.timedelta(minutes=30)).isoformat(), 's': 300, 'all': 40, 'g': {'a · api': 10}, 'm': {'a · api': 1}}]}
    assert 'id=sec-res24' in ss.res_heat(h, cpu, [{'name': 'a · api', 'gb': 1, 'by': 'devy-1'}], [], 16, 8)
    assert "title='it&#39;s'" in __import__('bossy.lib.usage', fromlist=['legend']).legend('k', "it's")   # WebUtility.HtmlEncode, not &#x27;
    assert ss.label_case('<span class=gn>agents failed</span>') == '<span class=gn>Agents failed</span>'


def test_other_processes_rows_by_kind(kit_env):
    now = datetime.datetime.now().replace(microsecond=0)
    h = sr.page_helpers({'at': now.isoformat(), 'next': '15 min'})
    top = [{'n': 'MsMpEng.exe', 'p': 30}, {'n': 'chrome.exe', 'p': 12}] + [{'n': f'tool{i}.exe', 'p': 20 - i} for i in range(7)]
    cpu = {'samples': [{'at': (now - datetime.timedelta(minutes=30)).isoformat(), 's': 300, 'all': 90, 'g': {}, 'm': {}, 'top': top}]}
    out = ss.res_heat(h, cpu, [], [], 16, 8)
    assert [ss.proc_kind(x) for x in ('MsMpEng.exe', 'chrome', 'Code.exe', 'tool1.exe')] == ['op-av', 'op-br', 'op-ide', 'op-oth']
    assert "data-g='rg-op'" in out and '<small>Antivirus / OS</small>' in out and '<small>Browsers</small>' in out and 'tool4.exe' in out and 'tool5.exe' not in out
    assert 'Other &#183; 2 more &#183; by CPU' in out and 'Top other processes' not in out   # tool5 + tool6 summed into one row


# ---- the server sweep's auto-fixes (owner 2026-12-07): AF-LEFTOUT, AF-FAILED, AF-MEMSVC, AF-PARK
def _launch(run_id, **kw):
    import json
    from _kit import paths
    d = paths.kit_path('launches', create=True)
    with open(osp.join(d, f'self-{run_id}.json'), 'w', encoding='utf-8') as f:
        json.dump({'run': run_id, **kw}, f)


def test_af_leftout_links_found_mrs_once_a_day(kit_env, monkeypatch):
    import json
    from _kit import paths, proc
    from bossy.lib import track
    d = osp.join(paths.kit_path('qa-runs'), 'testy-lo-2')
    os.makedirs(d, exist_ok=True)
    with open(osp.join(d, 'run.json'), 'w', encoding='utf-8') as f:
        json.dump({'started': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'items': [],
                   'left': [{'id': 'B2', 'reason': 'no MRs (tracking or task links)', 'fix': 'devy'}, {'id': 'A1', 'reason': 'no "Doc" link', 'fix': 'devy'}]}, f)
    monkeypatch.setattr(sr, '_p', lambda k, d=0.0: {'qa.untestedHours': 9999}.get(k, d))
    monkeypatch.setattr(track, 'find_task_mrs', lambda t: ['repo-a!9'])
    calls = []
    monkeypatch.setattr(proc, 'run_exe', lambda exe, a, timeout=None: calls.append(a[a.index('track'):]) or proc.ExeResult(0, 'ok', ''))
    fl = list(sr.qa_left_out_flags(cleared=lambda i, r: False, room=lambda: 5, link=sr.left_out_link))
    assert [(f['level'], 'B2' in f['what']) for f in fl] == [('WATCH', False), ('INFO', True)]   # A1 is no 'no MRs' gap: it flags
    assert calls == [['track', 'add', '-Task', 'B2', '-Mrs', 'repo-a!9']]
    assert [f['level'] for f in sr.qa_left_out_flags(cleared=lambda i, r: False, room=lambda: 5, link=sr.left_out_link) if 'B2' in f['what']] == ['WATCH']   # once a day
    assert len(calls) == 1


def test_af_failed_routes_to_the_run_whose_brief_names_it(kit_env, monkeypatch, tmp_path):
    from bossy.lib import supervise as sv
    from _kit import paths
    b = tmp_path / 'brief.md'
    b.write_text('items: T-42, T-420 and T-5', encoding='utf-8')
    for run, kw in (('fix-1', {}), ('old-1', {'completed': True}), ('held-1', {'paused': 'x'}), ('nowave-1', {})):
        _launch(run, args={'brief': str(b)}, **kw)
        if run != 'nowave-1':
            os.makedirs(paths.kit_path('waves'), exist_ok=True)
            open(osp.join(paths.kit_path('waves'), f'{run}.json'), 'w').close()
    from _kit import jsonio   # the task store track writes (a legacy tracking.json is gone after the first write)
    jsonio.update_tracking(lambda t: t['tasks'].update({'5': {'task': '5', 'routes': [{'to': 'fix-1', 'at': '2026-12-01T00:00:00Z'}]}}))   # routed before: the ACT stays
    conf = lambda: type('C', (), {'tracker_tag': 'T-'})()
    conf.cache_clear = lambda: None   # the kit_env teardown clears it
    monkeypatch.setattr(sv.config, 'conf', conf)
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server')
    did = []
    assert sv.route_failed(sw, ['42', '4', '7', '5'], route=lambda i, run: did.append((i, run)) or type('R', (), {'code': 0})()) == ['42']
    assert did == [('42', 'fix-1')] and 'routed to run fix-1' in sw.flags[0]['what']


def test_af_memsvc_restarts_once_when_ram_is_free(kit_env, monkeypatch):
    from bossy.lib import localenv_supervise as le
    sw = type('S', (), {'keep_free': 6.0, 'deadline': None})()
    envs = [{'env': 'rm', 'leases': [{'agent': 'devy-1', 'services': ['api']}],
             'services': [{'service': 'api', 'state': 'stopped', 'why': 'memory: 3 GB free', 'gb': 4}, {'service': 'db', 'state': 'stopped', 'why': 'memory'}]}]
    did = []
    ok = lambda env, svc: did.append((env, svc)) or type('R', (), {'code': 0, 'out': ''})()
    assert le.mem_restarts(envs, sw, True, free_gb=8.0, restart=ok) == []            # 8 < 6 + 4: no room yet
    grace = [dict(envs[0], leases=[{'agent': 'devy-1', 'services': ['api'], 'graceLeft': 5}])]
    assert le.mem_restarts(grace, sw, True, free_gb=20.0, restart=ok) == []          # a lease in grace needs nothing
    sw0 = type('S', (), {'keep_free': 0.0})()
    monkeypatch.setattr(le.config, 'setting', lambda k, d=None: 30 if k == 'gate.keepFreeGB' else d)
    assert le.mem_restarts(envs, sw0, True, free_gb=20.0, restart=ok) == []          # no sec_memory floor: the gate's (30 GB)
    assert le.mem_restarts(envs, sw, False, free_gb=20.0, restart=ok) == []          # paused: no fix
    out = le.mem_restarts(envs, sw, True, free_gb=20.0, restart=ok)
    assert did == [('rm', 'api')] and out[0]['level'] == 'INFO' and out[0]['what'].startswith('auto-fixed: rm api')   # db: no holder needs it
    assert le.mem_restarts(envs, sw, True, free_gb=20.0, restart=ok) == [] and len(did) == 1   # once per window
    down = [{'what': 'SERVICE DOWN: rm api is stopped while devy-1 holds it'}, {'what': 'SERVICE DOWN: rm api2 is stopped while devy-1 holds it'},
            {'what': 'SERVICE DOWN: rm db is stopped while devy-1 holds it'}, {'what': None}]
    failed = {'level': 'ACT', 'what': 'SERVICE DOWN: rm db was down for memory; 20.0 GB free now: restarted once - FAILED: x'}
    assert le.drop_restarted(down, out + [failed]) == down[1:]    # restarted api's flag goes; api2 (same prefix) and failed db stay


def test_local_env_queued_agent_waits_and_idle_log_spikes(kit_env):
    """status_waits hook: an env-queued agent is WAITING while the controller beats; an idle log keeps its size, so its first errors flag."""
    import time
    from _kit import jsonio, paths, proc
    from bossy.lib import hooks, localenv_supervise as le
    me, d = os.getpid(), paths.kit_path('localenv', create=True)
    st = {'loop': {'beat': paths.kit_stamp(), 'pid': me, 'pstart': proc.pid_start(me)}, 'train': {'id': 't1', 'phase': 'waiting for build'},
          'requests': [{'agent': 'devy-1', 'kind': 'deploy', 'id': 'q1', 'status': 'queued'}, {'agent': 'devy-2', 'kind': 'deploy', 'id': 'q2', 'status': 'done'}]}
    jsonio.write_atomic(osp.join(d, 'rm.json'), json.dumps(st))
    w = hooks.run('status_waits')
    assert [x['agent'] for x in w] == ['devy-1'] and w[0]['why'] == 'rm deploy q1 queued, train t1 waits for build', w
    jsonio.write_atomic(osp.join(d, 'rm.json'), json.dumps({**st, 'loop': {**st['loop'], 'beat': '2020-01-01T00:00:00Z'}}))
    assert hooks.run('status_waits') == []   # no controller beat: STUCK rules again
    lg = osp.join(paths.kit_path('localenv-logs', create=True), 'rm-api.log')
    with open(lg, 'w', encoding='utf-8') as fh:
        fh.write('started\n')
    os.utime(lg, (time.time() - 30 * 86400,) * 2)
    assert le.log_spikes([]) == []   # idle past localEnv.logWindowHours: its size kept
    with open(lg, 'a', encoding='utf-8') as fh:
        fh.write('ERROR boom\n')
    assert [f['what'] for f in le.log_spikes([])] == [f'ERROR SPIKE: 1 new error line(s) in {osp.abspath(lg)}']


def test_af_park_stuck_rows_of_a_paused_run(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    _launch('web-1', paused='2026-12-07T08:00:00Z')
    rows = [{'state': 'STUCK', 'run': 'web-1', 'name': 'devy-1 (devy)', 'task': 'build:devy-1@a · web-1'},
            {'state': 'STUCK', 'run': 'web-1', 'name': 'devy-2 (devy)', 'session': 's2'},
            {'state': 'STUCK', 'run': 'live-1', 'name': 'devy-3 (devy)', 'task': 'build:devy-3 · live-1'}]
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {}, False, 'server')   # a pause: parking still runs
    got = []
    sv.park_paused(sw, rows, leave=lambda a: got.append((a['run'], a['agent'], a['status'])) or 0)
    assert got == [('web-1', 'devy-1', 'parked'), ('web-1', 'devy-2', 'parked')]
    assert [r['state'] for r in rows] == ['WAITING', 'WAITING', 'STUCK'] and not list(sr.stuck_flags(rows[:2], datetime.datetime.now(), 30))
    tx = lambda n: f'C:/p/s/subagents/agent-{n}.jsonl'   # a turn end quiet past idle.beatMinutes: returned, unless its own background shell runs
    shells = {f'{os.getpid()}@a': {'tx': tx('w'), 'bg': True}, '2@a': {'tx': tx('e'), 'bg': True, 'ended': True}, '3@a': {'tx': tx('f'), 'bg': False},
              f'{2 ** 22 + 7}@a': {'tx': tx('f'), 'bg': True}}   # f: its shell's process is gone since the last sweep
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {'shells': shells}, True, 'server')
    sw.entries = [{'session': n, 'agent': n} for n in 'wefx']
    at = lambda h: (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=h)).isoformat()
    rows = [{'session': n, 'done': 'turn complete', 'tx': tx(n), 'last': at(2 if n != 'x' else 0)} for n in 'wefx']
    assert [e['agent'] for e in sv.returned(sw, rows)] == ['e', 'f']
    bd = paths.kit_path('board', create=True)   # sec_board: a quiet row whose run's other agents all left (12-22: kitties left while waiting)
    for n, run, j, st in (('k1', 'r1', 1, 'working'), ('v1', 'r1', .9, 'left'), ('p2', 'r2', 1, 'left'), ('s2', 'r2', .8, 'working'),
                          ('w', 'r3', .8, 'working'), ('v3', 'r3', 1, 'left'),   # quiet 48-60 min: stale, short of the 120 min rule
                          ('k4-old', 'r4', 1, 'left'), ('v4', 'r4', .95, 'left'), ('k4', 'r4', .9, 'working')):   # k4 re-joined after its reviewer
        with open(osp.join(bd, f'{n}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'agent': n.split('-')[0], 'session': n, 'run': run, 'status': st, 'joined': at(j), 'beat': at(j), 'transcript': tx(n)}, fh)
    sv.sec_board(sw)
    left = sorted(n for n in ('k1', 's2', 'w', 'k4') if json.load(open(osp.join(bd, f'{n}.json'), encoding='utf-8'))['status'] == 'left')
    assert left == ['s2']   # k1 owns its run (its reviewer joined later); k4 keeps its first join; w waits on its own background shell


def test_sweep_phase_times_each_flags_hook(monkeypatch):   # Sweep.phase: the calls log's seconds per flags hook
    from bossy.lib import supervise as sv
    sw = sv.Sweep(1000.0, {})
    ticks = iter([10.0, 13.5, 14.0])
    monkeypatch.setattr(sv.time, 'time', lambda: next(ticks))
    for t in ('bossy.lib.orphans:supervise_flags_orphans', 'bossy.lib.waits:supervise_flags_waits', ''):
        sw.phase(t)
    assert sw.hook_secs == {'supervise_flags_orphans': 3.5, 'supervise_flags_waits': 0.5}


def test_context_flags_watch_live_agents_only(kit_env, monkeypatch):   # KA8-25: a left board row flags nothing
    from bossy.lib import usage
    st = {'cx': {**usage.new_context_rec(), 'top': ['90000|1|huge.log'], 'last': 1000, 'add': [0] * 8, 'rr': [0, ''], 'w': [0] * 6}, 'role': 'devy', 'label': 'devy-1', 'tf': 'D:/t/agent-1.jsonl', 'result': 'running'}
    now = datetime.datetime.now(datetime.timezone.utc)
    for status, seen in (('active', True), ('left', False)):
        monkeypatch.setattr(usage, 'read_json_files', lambda *a, s=status: [{'transcript': 'D:\\t\\agent-1.jsonl', 'status': s}])
        assert any('devy-1' in f['what'] for f in usage.context_flags([dict(st)], now)) is seen, status
    big = [{**st, 'label': f'devy-{i}', 'tf': f'D:/t/agent-{i}.jsonl', 'cx': {**st['cx'], 'top': ['90000|5|Bash cd D:/k && python -X utf8 D:/k/w/res.py report']}} for i in range(5)]
    act = ' '.join(f['action'] for f in usage.context_flags(big, now) if 'results over' in f['what'])
    assert 'top: Bash res.py 5' in act, act   # the oversized command named by its script, not 'python'


@pytest.mark.real
def test_reread_meter_counts_unchanged_results_only(kit_env):
    # a re-shot screen under one name and a failed Read are no re-reads (the guard's count); the same body three times is
    import json
    from bossy.lib import usage
    cx = usage.new_context_rec()

    def read(n, body, err=False):
        usage.step_context_line(cx, json.dumps({'type': 'assistant', 'timestamp': '2026-12-09T04:11:21Z', 'message': {'content': [
            {'type': 'tool_use', 'id': f't{n}', 'name': 'Read', 'input': {'file_path': 'D:/q/shot.png', 'limit': 1}}]}}, separators=(',', ':')))
        res = {'type': 'tool_result', 'content': body, 'is_error': True, 'tool_use_id': f't{n}'} if err else {'tool_use_id': f't{n}', 'type': 'tool_result', 'content': body}
        usage.step_context_line(cx, json.dumps({'type': 'user', 'message': {'content': [res]}, 'uuid': f'u{n}', 'timestamp': f'2026-12-09T04:1{n}:00Z'}, separators=(',', ':')))
    for n, body in enumerate(('missing', 'missing'), 1):
        read(n, body, err=True)
    for n, body in enumerate(('shot v1', 'shot v2', 'shot v3'), 3):
        read(n, body)
    assert cx['rmax'][0] == 1
    for n in (6, 7):
        read(n, 'shot v3')
    assert cx['rmax'][0] == 3 and cx['rmax'][1] == 'D:/q/shot.png'
    # a parallel batch: the same body before a normal and before a failed Bash result is still a re-read
    for n, nxt in ((8, {'tool_use_id': 'b8', 'type': 'tool_result', 'content': 'ok'}), (9, {'type': 'tool_result', 'content': 'boom', 'is_error': True, 'tool_use_id': 'b9'})):
        usage.step_context_line(cx, json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': f't{n}', 'name': 'Read', 'input': {'file_path': 'D:/q/shot.png', 'limit': 1}},
                                                                                           {'type': 'tool_use', 'id': f'b{n}', 'name': 'Bash', 'input': {'command': 'ls'}}]}}, separators=(',', ':')))
        usage.step_context_line(cx, json.dumps({'type': 'user', 'message': {'content': [{'tool_use_id': f't{n}', 'type': 'tool_result', 'content': 'shot v3'}, nxt]}}, separators=(',', ':')))
    assert cx['rmax'][0] == 5
    # build category (4): kit_tests.py counts only when python runs it, never as an operand
    assert [usage.context_cmd_cat(c) == 4 for c in ('cd /d/wt && python -X utf8 kitlib/tests/kit_tests.py', '"C:/Py/python.exe" "D:/k t/kit_tests.py" --area x', 'py -3.13 kitlib/tests/kit_tests.py',
                                                    'python -X utf8 kitlib/bossy/kitbag.py flow --impact kitlib/tests/kit_tests.py')] == [True, True, True, False]
    # the build-log meter: a build whose output is cut, filed or silent pastes no log, the rest of the call is another category
    for c in ('python kitbag.py lint 2>&1 | tail -1; python bossy.py resume -All', 'python kitbag.py lint > lint.txt 2>&1; tail -5 lint.txt', 'mvn test &>out.log',
              'for f in a.py; do python -m py_compile $f || echo BAD; done; git add -A'):
        assert usage.context_cmd_cat(c) != 4, c
    for c in ('python kitbag.py lint 2>/dev/null', 'mvn -q test 2>&1', 'mvn test > b.log 2>&1; cat b.log', 'mvn test 2>&1 | grep -v DEBUG'):
        assert usage.context_cmd_cat(c) == 4, c
    # instructions: only the call's own note inject / kit doc reads (CTX-2: a chained board join counted as instructions)
    assert [usage.context_cmd_cat(c) for c in ('cd k && python kitbag.py note inject --role x', 'python kitbag.py note inject --role x; python bossy.py board join -Type x',
                                               'git -C k pull && python kitbag.py note inject', 'python -c "import re; print(open(\'k/SKILL.md\').read()[:900])"')] == [0, 3, 0, 0]
    # an item's guide is task input its tester reads whole (a brief), other run files kit data
    assert [usage.context_path_cat(f'D:/w/.claude/.state/qa-runs/r/{p}', 2) for p in ('guides/T1.md', 'run.json')] == [1, 3]
    # a context fix counts from when this clone's HEAD got it (reflog), not its commit date: older agents ran the old categories
    from helpers import git
    src = osp.join(osp.dirname(kit_env), 'origin')
    g = lambda d, *a, **e: git(d, *a, env=e)
    for d in (src, str(kit_env)):
        os.makedirs(d, exist_ok=True)
        g(d, 'init', '-q')
    for m, at in (('base', '2019-01-01T00:00:00Z'), ('fix(context,tracker): x', '2020-01-01T00:00:00Z')):
        g(src, 'commit', '-q', '--allow-empty', '-m', m, GIT_COMMITTER_DATE=at)
        g(str(kit_env), 'pull', '-q', '--ff-only', src, 'HEAD')   # the clone gets each today
    assert usage._live_since('HEAD') > '2020-01-02' and usage._live_since('HEAD~1').startswith('2019')   # older than the reflog: its commit time
    assert usage._git('log', '-1', '-E', f'--grep={usage.CTX_FIX_GREP}', '--format=%s').strip() == 'fix(context,tracker): x'   # a multi-scope fix counts
    # the hover card draws the carried lines as a table: each parses with the page's ROW regex, a 1B+ value too (today's rows fell back to a list)
    import re
    js = ss.POPOVER_JS_BODY
    row = re.compile(js[js.index('var ROW=/') + 9:js.index('$/,', js.index('var ROW=/')) + 1])
    tip = usage.context_tip({**cx, 'n': 9, 'car': [1.3e9, 3.6e8, 9.3e8, 0, 3.3e5, 3.8e8, 5e4, 1.5e8], 'add': [3.2e7] * 3 + [0] + [3.2e7] * 4}).split('\n')
    lines = tip[tip.index('carried (re-sent each call) · added:') + 1:][:7]
    assert lines[0].startswith('kit instructions 1.3B (') and all(row.match(x) for x in lines), lines
    tile = re.compile(js[js.index('TILE=/') + 6:js.index('$/,', js.index('TILE=/')) + 1])
    assert tile.match('start 1.3B').groups() == ('start ', '1.3B', None, '')   # a stat tile keeps the B in its value


def test_a_handoff_with_no_run_closes_when_its_id_rejoins(kit_env, monkeypatch):
    from bossy.lib import usage
    ho = {'agent': 'briefy-5', 'run': '', 'type': 'briefy', 'session': 's1', 'beat': '2026-12-09T11:41:00Z', 'handoffBrief': 'resume-r1.md', 'joined': '2026-12-09T11:00:00Z'}
    nx = {'agent': 'briefy-5', 'run': 'r1', 'type': 'briefy', 'session': 's2', 'beat': '2026-12-10T05:09:00Z', 'joined': '2026-12-10T05:07:00Z'}
    monkeypatch.setattr(usage.util, 'now', lambda: datetime.datetime(2026, 12, 10, 6, tzinfo=datetime.timezone.utc))
    monkeypatch.setattr(usage, 'handoff_done', lambda *a: '')
    for rows, want in (([ho], ['briefy-5']), ([ho, nx], [])):
        monkeypatch.setattr(usage, 'read_json_files', lambda *a, rows=rows: rows)
        assert [h['agent'] for h in usage.handoffs(24)] == want


def test_a_handoff_closes_when_its_items_mrs_all_merged(kit_env):
    from bossy.lib import usage
    ho = {'agent': 'devy-2', 'run': 'r9', 'items': 'T7', 'beat': '2026-12-11T05:00:00Z'}   # tracker not yet promoted: the merge is enough
    assert usage.handoff_done(ho, [ho], {'tasks': {'T7': {'allMergedAt': '2026-12-11T05:30:00Z'}}}) == 'items T7 merged'


def test_faults_act_waits_while_the_clone_lags_the_fault_table(kit_env, monkeypatch):
    from types import SimpleNamespace as NS
    lag, seen = ['3'], []
    monkeypatch.setattr(ss, 'kitty_on', lambda *a: False)
    monkeypatch.setattr(ss, '_kitbag', lambda *a, **k: NS(out='data-shape KeyError · 3 hit(s)\nfaults next: 2 open script-fault(s)'))
    monkeypatch.setattr(ss.proc, 'run_exe', lambda exe, args, t=0: seen.append(args) or NS(out='abc\n' if 'rev-parse' in args else lag[0] + '\n'))
    assert [f['level'] for f in ss.supervise_flags_faults(sw=object())] == ['WATCH']   # origin/main changed kitbag_admin.py: its rows may close them
    assert seen[-1][-4:] == ['--count', 'HEAD..origin/main', '--', 'kitlib/bossy/kitbag_admin.py']
    for got in ('0', ''):   # level with origin; a git error fails open
        lag[0] = got
        assert ss.supervise_flags_faults(sw=object())[0]['level'] == 'ACT'   # cached n: same HEAD
