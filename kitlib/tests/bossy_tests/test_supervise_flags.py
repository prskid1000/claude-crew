"""Supervise flags: QA QUESTION only for a held run; the server sweep's
auto-fixes (left-out MR links, failed-testing routes, memory restarts, parked rows) (area supervise).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-flags. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, glob, json, os, time, types
import os.path as osp

import pytest

from _kit import paths

from bossy.lib import release_cleanup, stop, supervise_flags as sfl, supervise_resources as sr
from bossy.lib import supervise_stats as ss   # supervise_stats.py: its page CSS is checked by ui-check, not here


def test_a_stopped_agent_is_no_live_opsy_and_no_land_holder_to_wake(kit_env, tmp_path, monkeypatch):   # waits.deploy_idle, supervise.sec_board
    from bossy.lib import land_train, supervise, util, waits
    tx, now = tmp_path / 'agent-a000000000001.jsonl', util.now()
    row = {'agent': 'opsy-7', 'type': 'opsy', 'run': 'r1', 'session': 's7', 'status': 'working', 'joined': now.isoformat(), 'beat': now.isoformat(), 'transcript': str(tx)}
    done = {'name': 'mc', 'target': 'env-s', 'status': 'success', 'finishedAt': (now - datetime.timedelta(minutes=30)).isoformat()}
    for d, n, v in (('board', 's7', row), ('deploys', 'schedule-x', {'items': [done]})):
        with open(osp.join(paths.kit_path(d, create=True), f'{n}.json'), 'w', encoding='utf-8') as fh:
            json.dump(v, fh)
    monkeypatch.setattr(land_train, 'train_state', dict)
    monkeypatch.setattr(land_train, '_with_main', lambda f: {'held': {land_train.LAND: {'holder': 'opsy-7', 'session': 's7', 'branch': 'kit/x'}}})
    monkeypatch.setattr(supervise, 'land_gone', lambda *a: 12)
    for text, who, says in (('go on', 'opsy-7', 'Wake it ('), ('[Request interrupted by user]', 'no live opsy', 'Free the queue')):
        tx.write_text(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': text}]}}) + '\n', encoding='utf-8')
        sw = supervise.Sweep(time.time(), {}, False, 'server')
        supervise.sec_board(sw)
        land = str(next(f for f in sw.flags if f.get('kind') == 'LAND HELD'))
        assert waits.deploy_idle(now, 10)[0]['agent'] == who and says in land and ('Wake it' in land) == ('NOT NOW' not in land) == (text == 'go on'), land


def test_supervise_days_and_cpu_stats_with_no_stats_reset(kit_env, monkeypatch):
    """With no stats reset, the day list starts today with no failures and the CPU stats still update."""
    # no stats reset = datetime.min (astimezone: Errno 22 on Windows); the sweep's aware time vs naive stamps
    at = datetime.datetime.now().astimezone()
    days = sr.supervise_days([], at, days=2, stats_from=datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    assert [d['day'] for d in days][0] == at.strftime('%Y-%m-%d') and all(d['failed'] is None for d in days)
    prior = {'at': ss.dt(at - datetime.timedelta(minutes=5)).isoformat(), 'samples': [{'at': ss.dt(at).isoformat()}]}
    assert isinstance(ss.update_cpu_stats(prior, at, dirs=[]), dict)
    cores = ss.os.cpu_count() or 1
    monkeypatch.setattr(ss, 'cpu_groups', lambda: [])
    monkeypatch.setattr(ss, 'sweep_procs', lambda: [{'Id': 0, 'Name': 'Idle', 'ParentId': 0, 'Cpu': 90.0 * cores}, {'Id': 7, 'Name': 'java', 'ParentId': 1, 'Cpu': 100 + 40.0 * cores}])
    now = datetime.datetime(2026, 12, 25, 12)
    prior = {'at': (now - datetime.timedelta(seconds=100)).isoformat(), 'acc': {'7|': 100.0, 'idle': 0.0}}
    assert ss.update_cpu_stats(prior, now, dirs=[])['samples'][-1]['all'] == 40.0   # the idle counter says 10 %, its processes used 40 %


def test_a_failed_phone_release_is_told(kit_env, monkeypatch):
    """A finished agent's phone the sweep could not free is a WATCH with the command, never 'reclaimed'."""
    from types import SimpleNamespace as NS
    from _kit import jsonio
    jsonio.write_atomic(osp.join(paths.kit_path('phones', create=True), 'p1.json'), json.dumps({'lane': 'pixel', 'agent': 'checky-7', 'since': '2026-12-25T00:00:00Z'}))
    monkeypatch.setattr(sfl, '_update_lease', lambda ls: False)
    monkeypatch.setattr(sfl, 'kit_cmd', lambda n: True)
    got = []
    for code in (1, 0):
        monkeypatch.setattr(sfl, 'run_cmd', lambda *a, code=code, **k: NS(code=code, out='adb gone', err=''))
        got += [(f['level'], f['action']) for f in sfl.supervise_guard_resources(auto_fix=True) if isinstance(f, dict) and 'phone pixel' in f.get('what', '')]
    assert got == [('WATCH', 'phoney.py release -Agent checky-7'), ('INFO', 'Nothing to do.')]


def test_a_timed_out_env_status_waits_no_longer_for_a_held_pipe(kit_env, monkeypatch):
    import subprocess
    from types import SimpleNamespace as NS
    from bossy.lib import localenv_supervise as le
    def held(timeout):
        raise subprocess.TimeoutExpired('envy', timeout)
    monkeypatch.setattr(le, '_RUN', {'key': 'k', 'h': NS(pid=0, communicate=held)})
    monkeypatch.setattr(le.proc, 'kill_tree', lambda pid: None)
    assert le.read_env_status().timed_out


def test_the_qa_ack_command_holds_its_count(kit_env, monkeypatch, tmp_path):
    from bossy.lib import supervise
    from crafty.lib import process_gates
    f = tmp_path / 'r1' / 'i1' / 'finalize.json'
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({'watch': [{'id': 'C1'}, {'id': 'C2'}]}), encoding='utf-8')
    monkeypatch.setattr(process_gates, 'qa_run_files', lambda *a: [str(f)])
    sw = supervise.Sweep(time.time(), {}, False, 'server')
    supervise.sec_failed_testing(sw)
    assert "-Ack '2 unproven QA finding(s)" in next(x['action'] for x in sw.flags if 'unproven QA' in x['what'])


def test_an_unread_page_source_is_named(kit_env, monkeypatch):
    from types import SimpleNamespace as NS
    from bossy.lib import outcomes, testplan
    fail = lambda *a, **k: 1 / 0   # noqa: E731
    monkeypatch.setattr(ss, 'lease_waits', fail)
    monkeypatch.setattr(ss, 'write_view', fail)
    monkeypatch.setattr(outcomes, 'qa_days', fail)
    monkeypatch.setattr(testplan, 'plan_days', fail)
    monkeypatch.setattr(sr.proc, 'kit_script', lambda *a, **k: NS(code=0, out='{}', err=''))
    os.makedirs(paths.kit_path('cache'), exist_ok=True)
    with open(osp.join(paths.kit_path('cache'), 'supervise-writes.json'), 'w', encoding='utf-8') as fh:
        json.dump({'at': '2026-12-25T00:00:00Z'}, fh)
    d = {'at': datetime.datetime.now().astimezone(), 'flags': [], 'info': [], 'rows': [], 'resources': [], 'shells': []}
    sr.write_supervise_html(d, [], '')
    said = next((x['what'] for x in d['flags'] if 'not updated this sweep' in x['what']), str(d['flags']))
    assert all(f'{n}: ' in said or f'{n} ' in said for n in ('waits', 'qa', 'plan', 'writes')), said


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
    from _kit import cli, log
    from bossy.lib import report
    log.write_log('guard', 'deny', {'session': 's1', 'tool': 'Bash', 'why': 'kit guard: x (base-tool grep; AGENTS.md)', 'cmd': 'grep -r foo .'})
    log.write_log('calls', 'error', {'error': 'noise'})
    assert report.audit(since='1h', stream='guard') == 0
    out = capsys.readouterr().out
    assert '[base-tool grep] -> grep -r foo .' in out and 'noise' not in out and '1 events' in out
    for i in range(250):
        log.write_log('params', 'obs', {'key': 'k', 'value': i})
        log.write_log('calls', 'error', {'error': f'fault {i}'})
    report.audit(since='1h')   # the text is bounded and says so; a learned value is no event
    ls = capsys.readouterr().out.splitlines()
    report.audit(since='1h', stream='calls')   # a filtered call: every row
    assert len(capsys.readouterr().out.splitlines()) == 252
    assert ': 252 events' in ls[0] and ls[1].startswith('the last 200 of them') and len(ls) == 202 and 'fault 249' in ls[-1] and not any('params' in x for x in ls[2:])
    with pytest.raises(cli.Stop) as e:   # a -Since it cannot read: usage, never a silent last day
        report.audit(since='2w')
    assert e.value.code == 2


def _question(run_id):
    from _kit import paths
    d = osp.join(paths.kit_path('qa-runs'), run_id)
    os.makedirs(d, exist_ok=True)
    t = datetime.datetime.now() - datetime.timedelta(hours=2)
    with open(osp.join(d, 'lead-notes.md'), 'w', encoding='utf-8') as f:
        f.write(f"- {t:%H}:{t:%M} T1: which tenant?\n")


def test_qa_question_only_for_a_held_run(kit_env, monkeypatch):
    monkeypatch.setattr(sfl, '_p', lambda k, d=0.0: {'qa.questionWatchMinutes': 30, 'supervise.windowHours': 48}.get(k, d))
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
    monkeypatch.setattr(sfl, '_p', lambda k, d=0.0: {'qa.untestedHours': 9999}.get(k, d))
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
    with open(osp.join(d, 'run.json'), 'w', encoding='utf-8') as f:   # many at once: a beat spends at most LEFT_CALLS, however much room there is
        json.dump({'started': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'items': [], 'left': [{'id': f'M{n}', 'reason': 'no MRs', 'fix': 'devy'} for n in range(40)]}, f)
    seen.clear()
    assert len(list(sr.qa_left_out_flags(cleared=lambda i, r: seen.append(i) and False, room=lambda: 70 - len(seen)))) == 40 and len(seen) == sfl.LEFT_CALLS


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
    from bossy.lib.supervise_report import running_now
    st = [{'agentId': a, 'label': l} for a, l in (('v0', 'verify:T1'), ('v1', 'verify:T1~retry1'), ('c0', 'close:T1'), ('c1', 'close-retry:T1'),
                                                   ('v2', 'verify:T1'), ('v3', 'verify:T2~retry1'), ('v4', 'verify:T2~retry2'))]
    from _kit import status as kst   # run_state / run_closeable count through journal_running
    assert [s['agentId'] for s in running_now(st, ['v2', 'c1'])] == ['v4'] == [s['agentId'] for s in kst.journal_running(st, ['v2', 'c1'])]   # a superseded retry is no running step: never STUCK
    st = [{'agentId': a, 'label': l} for a, l in (('s0', 'ship:A1'), ('s1', 'ship:A1@redo'), ('s2', 'ship:A1@redo2'))]
    assert [s['agentId'] for s in running_now(st, ['s0'])] == ['s2'] == [s['agentId'] for s in kst.journal_running(st, ['s0'])]   # a live run's newest redo stays running


def test_a_resumed_agent_counts_as_one_step(kit_env, monkeypatch, tmp_path, capsys):
    """Its journal holds two start lines: the status row, the sweep's line and the audit show one step."""
    from _kit import status as kstatus
    from bossy.lib import report, supervise as sv, supervise_report
    d = tmp_path / 'wf_twice'
    d.mkdir()
    ev = [{'type': 'started', 'agentId': a, 'label': f'dev:{a}'} for a in ('p1', 'p2')] * 2 + [{'type': 'result', 'agentId': a, 'result': {'status': 'pass'}} for a in ('p1', 'p2')]
    (d / 'journal.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in ev), encoding='utf-8')
    now = datetime.datetime.now().astimezone().isoformat()
    for a in ('p1', 'p2'):
        (d / f'agent-{a}.jsonl').write_text(json.dumps({'timestamp': now}, separators=(',', ':')) + '\n', encoding='utf-8')
    monkeypatch.setattr(kstatus, 'recent_workflow_dirs', lambda *a, **k: [str(d)])
    monkeypatch.setattr(kstatus, 'workflow_dirs', lambda *a, **k: [str(d)])
    row = next(x for x in supervise_report.status_rows() if 'wf_twice' in str(x.get('name')))
    assert 'steps 2/2' in row['task'], row
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {})
    sv.sec_workflows(sw)
    assert any(x.startswith('workflow wf_twice: 2 agents, 2 finished') for x in sw.lines), sw.lines
    capsys.readouterr()
    report.audit(run='wf_twice')
    out = capsys.readouterr().out
    assert out.count('step dev:p1') == 1 and out.count('step dev:p2') == 1, out
    with open(d / 'journal.jsonl', 'a', encoding='utf-8') as fh:
        fh.write('{"type": "finished"}\n')
    row = next(x for x in supervise_report.status_rows() if 'wf_twice' in str(x.get('name')))
    assert row['done'] == '2/2 steps', row


def test_a_workflow_flag_names_the_run_it_was_launched_as(kit_env, monkeypatch, tmp_path):
    """The crash gate knows runs by their launched name, not by the workflow folder: each flag that would redo or resume a step carries that name."""
    from _kit import status as kstatus
    from bossy.lib import outcomes, supervise as sv, supervise_stats
    start = lambda i, label: {'type': 'started', 'agentId': i, 'label': label}
    journals = {'wf_1': [start('a1', 'build:p1'), start('a2', 'build:p2'), start('a3', 'build:p3'), {'type': 'failed', 'agentId': 'a1'},
                         {'type': 'result', 'agentId': 'a2', 'result': {'summary': 'halted: another agent is editing the same files'}}],
                'wf_2': [start('b1', 'build:q1'), {'type': 'result', 'agentId': 'b1', 'result': {'mrs': [], 'summary': 'not done'}}, {'type': 'completed'}]}
    for name, ev in journals.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / 'journal.jsonl').write_text('\n'.join(json.dumps(e) for e in ev) + '\n', encoding='utf-8')
    _launch('one', runId='wf_1', run='wave')
    _launch('second', runId='wf_2')
    monkeypatch.setattr(kstatus, 'recent_workflow_dirs', lambda scope='': [str(tmp_path / n) for n in journals])
    monkeypatch.setattr(outcomes, 'decision_loops', lambda ev, w: [{'label': 'build:p9', 'created': None, 'what': f'DECISION LOOP {osp.basename(w)}', 'action': 'x'}])
    monkeypatch.setattr(supervise_stats, 'silent_run', lambda name, *a: {'flag': {'level': 'ACT', 'what': f'silent {name}', 'action': 'x'}})
    sw = sv.Sweep(datetime.datetime.now().timestamp(), {})
    sv.sec_workflows(sw)
    got = {f['what'].split()[0] + '/' + f['gate']['run'] for f in sw.flags if f.get('gate')}
    assert got == {'silent/wave', 'step/wave', 'build:p2/wave', 'DECISION/wave', 'DECISION/second', 'build:q1/second'}


def test_retro_counts_finished_runs_in_spaced_journals(kit_env, monkeypatch, tmp_path):
    """A journal json.dumps wrote ('"label": "build:') counts as a finished dev run; no model override adds no args text."""
    from bossy.lib import budget, outcomes, supervise as sv
    (tmp_path / 'journal.jsonl').write_text(json.dumps({'type': 'started', 'label': 'build:p1'}) + '\n', encoding='utf-8')
    monkeypatch.setattr(outcomes, 'retro_since', lambda: None)
    monkeypatch.setattr(outcomes, 'retro_due', lambda run_finished=False: '3 signal(s)' if run_finished else None)
    monkeypatch.setattr(budget, 'model_arg', lambda: None)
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
    monkeypatch.setattr(release_cleanup, '_ledger_entries', lambda live: rows)
    assert [t['owner'] for t in sr.agent_builds('nobody', [str(w)])] == ['b', 'c']


def test_release_stops_the_agents_gate_waiters(kit_env, monkeypatch):
    """release ends an agent's running build and its queued one; another agent's stay."""
    from _kit import gate, jsonio
    for d in ('', 'queue'):
        os.makedirs(os.path.join(gate.gate_ledger(), d), exist_ok=True)
        jsonio.write_atomic(os.path.join(gate.gate_ledger(), d, f'{os.getpid()}.json'), json.dumps({'pid': os.getpid(), 'owner': 'ag', 'kind': 'build'}))
    killed = []
    monkeypatch.setattr(release_cleanup.proc, 'kill_tree', killed.append)
    assert not release_cleanup.stop_agent_builds('other', 'left') and len(release_cleanup.stop_agent_builds('ag', 'left')) == 2
    assert killed == [os.getpid()] * 2
    run, q = (os.path.join(gate.gate_ledger(), d, f'{os.getpid()}.json') for d in ('', 'queue'))
    os.remove(run)   # only a waiter now; it starts between the two reads
    real = release_cleanup._ledger_entries

    def starts(queue=False):
        out = real(queue)
        if os.path.exists(q):
            os.replace(q, run)
        return out
    monkeypatch.setattr(release_cleanup, '_ledger_entries', starts)
    assert release_cleanup.stop_agent_builds('ag', 'left')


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
    from bossy.lib import supervise as sup
    sw = sup.Sweep(time.time(), {}, budget=60)   # a flags hook's calls name it: '<section>:<hook>'
    sw.cur = 'flags'
    sw.phase('bossy.lib.deploy_supervise:supervise_flags_deploys')
    adapters.invoke('tracker', 'apifake', 'view', {'id': 7})
    assert pg.api_beat_flag() is None and pg.API_TOP == ['flags:supervise_flags_deploys (view) 1']   # under the cap; every beat's top callers go to the sweep log line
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
    monkeypatch.setattr(sfl, '_p', lambda k, d=0.0: {'qa.untestedHours': 8}.get(k, d))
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
    calls.clear()   # one view of the parent answers its subtasks in test; one that left is viewed itself (12-23: 33 views a beat)
    for t in ('S1', 'S2', 'S3'):
        jsonio.update_task_index(t, lambda x: x.update(inTestAt=long_ago, parent='P1'))
    jsonio.update_task_index('S4', lambda x: x.update(inTestAt=long_ago, parent='P2'))   # its parent cannot be read
    status.update(S3='Closed', S4='in test')
    subs = [{'id': 'S1', 'status': 'in test'}, {'id': 'S2', 'status': 'in test'}, {'id': 'S3', 'status': 'Closed'}]
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: calls.append(i) or ({'name': i, 'status': '', 'subtasks': subs} if i == 'P1' else {'name': i, 'status': status[i]}))
    got = who(held=lambda r: False)
    assert {'S1', 'S2', 'S4'} <= set(got) and 'S3' not in got and calls == ['P1', 'S3', 'P2', 'S4']
    assert calls == ['P1', 'S3', 'P2', 'S4'] and {'S1', 'S2', 'S4'} <= set(who(held=lambda r: False)) and len(calls) == 4   # within the hour: no view
    calls.clear()   # room for one call: the parent's view is it, the task is asked on a later beat
    jsonio.update_task_index('S5', lambda x: x.update(inTestAt=long_ago, parent='P1'))
    status['S5'] = 'Closed'
    assert sfl.still_in_test('S5', sfl.util.now(), 1, lambda: 1 - len(calls)) and calls == ['P1']


def test_stop_learn_signals_findings_once_per_run(kit_env, monkeypatch, tmp_path):
    """Text and dict findings become signals; a second record of the same run adds none."""
    import json
    from _kit import log, status
    wf = tmp_path / 'wf_x'
    wf.mkdir()
    rows = [{'type': 'started', 'agentId': 'a1', 'label': 'review:x'},
            {'type': 'result', 'agentId': 'a1', 'result': {'findings': ['plain text', {'severity': 'blocking', 'problem': 'p'}], 'checks': ['c']}},
            {'type': 'result', 'agentId': 'a1', 'result': 'a plain string result'}]   # a stopped run's agents return strings
    (wf / 'journal.jsonl').write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
    rec = tmp_path / 'rec.json'
    rec.write_text('{}', encoding='utf-8')
    got = []
    monkeypatch.setattr(status, 'workflow_dirs', lambda: [str(wf)])
    monkeypatch.setattr(log, 'write_log', lambda *a, **k: got.append(a[2]))
    monkeypatch.setattr(stop, 'run_cmd', lambda *a, **k: '')
    from bossy.lib import launch, start
    for mod, fn in ((launch, 'stopped_runs'), (launch, 'resolve_run_id'), (start, 'set_launch_field'), (start, 'wt_state')):
        monkeypatch.setattr(mod, fn, lambda *a, **k: None)
    sr.stop_learn({'run': 'testy-x', 'runId': 'wf_x', 'file': str(rec), 'leaf': ''}, 'start')
    assert any(g['kind'] == 'defect-missed' for g in got)
    n, rec2 = len(got), tmp_path / 'rec2.json'
    rec2.write_text('{}', encoding='utf-8')
    assert sr.stop_learn({'run': 'testy-x', 'runId': 'wf_x', 'file': str(rec2), 'leaf': ''}, 'launch -Done') == [] and len(got) == n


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
    idx, killed, left = {f'T{i}': {'at': 'x'} for i in range(9)}, [], iter([True, True, False])
    monkeypatch.setattr(net, 'receive_exe', lambda h, t: net.ExeResult(0, '{"subtasks": [{"id": "B-1", "name": "[Bug] x", "status": "open"}]}', '', False))
    monkeypatch.setattr(proc, 'kill_tree', killed.append)
    monkeypatch.setattr(pg, 'update_qa_parents', lambda change: change(idx))
    monkeypatch.setattr(sv, 'tracking', lambda: {})
    monkeypatch.setattr(pg, 'QA_BUGS', {'recent': [], 'parents': list(idx), 'pending': list(idx), 'views': {}})
    fin = tmp_path / 'finalize.json'
    fin.write_text(json.dumps({'subtasks': [{'id': 'A', 'findings': ['QA1', 'QA2']}, {'id': 'B', 'findings': ['QA1']}, {'id': 'C', 'bug': 'B-1, B-2'}]}), encoding='utf-8')
    monkeypatch.setattr(pg, 'qa_run_files', lambda name, days=0: [str(fin)])
    from _kit import jsonio
    monkeypatch.setattr(jsonio, 'read_state', lambda f: {'qaBriefed': ['QA1']} if str(f).endswith(('A.json', 'B.json')) else {})
    from _kit import tracker
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'id': i, 'name': '[Bug] x', 'status': 'open' if i == 'B-1' else 'closed'})
    monkeypatch.setattr(tracker, 'status_is', lambda st, k: st == k)
    started.clear()
    pg._fill_views()
    sw = sv.Sweep(0, {})
    sw.within = lambda name: next(left)   # the budget ends after T0
    sv.sec_qa_bugs(sw)
    assert started == ['T0', 'T1', 'T2', 'T3'] and killed == [7] * 4   # no second prefetch, no view outlives the section
    assert [k for k, o in idx.items() if o.get('seen')] == ['T0']   # only the parent read is stamped
    assert [f['what'] for f in sw.flags if 'QA findings' in f['what']] == ['QA findings on A not being fixed: QA2']   # B's only Item was briefed
    assert [f['what'] for f in sw.flags if 'QA bug task' in f['what']] == ['1 new QA bug task(s) not being fixed: B-1 [Bug] x']   # told once
    clock, asked = [0.0], []
    monkeypatch.setattr(sv, 'time', types.SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(tracker, 'get_task', lambda i: asked.append(i) or clock.__setitem__(0, clock[0] + min(budget, 20)) or {})
    monkeypatch.setattr(pg, 'QA_BUGS', {'on': 1})
    for budget in (10, 300):   # the deadline, the 20 s cap
        clock[0] = 0
        asked.clear()
        sw = sv.Sweep(0, {}, budget=budget)
        sw.within = lambda name: True
        sv.sec_qa_bugs(sw)
        assert asked == ['B-1']


def test_write_budget_names_only_kit_writers(monkeypatch):
    monkeypatch.setattr(ss, 'param', lambda k, d=0: 10)
    rows = [{'n': 'NTFS metadata C:', 'a': 'tracer', 'k': 0, 'day': 18.0}, {'n': 'kit files · a / b', 'a': 'tracer', 'k': 1, 'day': 7.0},
            {'n': 'python · bossy.py', 'a': 'kit', 'k': 1, 'day': 1.5}]
    fl = ss.write_budget_flag({'days': [{'k': 14.0, 'm': 70.0}], 'rows': rows, 'more': []})
    assert 'kit files · a / b (tracer) 7 GB' in fl['what'] and 'NTFS' not in fl['what']
    cls = [ss.write_class({'f': f, 'p': 'git', 'x': 'a.txt'}, ['D:/work/kit', 'D:/work/wts']) for f in
           ('D:\\work\\kit\\rt\\tmp\\kit-tests\\20261210-130536-x\\tmp', 'D:\\work\\kit', 'D:\\work\\wts\\a-repo\\src', 'D:\\work\\kit\\st\\qa-runs\\bugfix-x')]   # the kit's sub-folder, never a run
    assert cls == [['kit files · work / kit · rt/tmp/kit-tests', 1], ['kit files · work / kit', 1], ['kit files · work / wts', 1], ['kit files · work / kit · st/qa-runs', 1]]


def test_product_tests_in_an_agent_folder_are_their_own_row(kit_env, monkeypatch):
    from _kit import paths
    ag = paths.kit_path('agents', create=True)
    for d in ('bossy/app-tests/src', 'bossy/box/kitlib/_kit', 'bossy/cmp/a/b/kitlib/_kit', 'kitty-3/box', 'revy-9/q'):
        os.makedirs(osp.join(ag, *d.split('/')))
    win = lambda *p: osp.normpath(ag).replace('/', '\\') + ''.join('\\' + x for x in p)
    lb = [ss.product_tests(win(*p)) for p in (('bossy', 'app-tests', 'src'), ('Bossy', 'box', 'kitlib'), ('kitty-3', 'box'), ('revy-9', 'q'), ('bossy',), ('bossy', 'gone'),
                                                   ('bossy', 'cmp', 'a', 'b', 'kitlib'), ('bossy', 'app-tests', 'x', 'y', 'pytest-1', 't0'))]
    assert lb == ['product tests in bossy/app-tests', *[''] * 7] and ss.product_tests('D:\\x') == ''
    t = datetime.datetime(2026, 12, 23, 16)
    rows = [{'t': t, 'p': p, 'f': win('bossy', f), 'x': 'a', 'mb': 1024.0} for p, f in (('System', 'app-tests'), ('node', 'app-tests'), ('node', 'box'))]
    out = ss.tracer_share({'rows': rows}, t - datetime.timedelta(hours=1), t, [{'n': 'shell', 'c': 'node x.js', 'g': 1.0, 'k': 1}])
    assert out == {'@new': {'product tests in bossy/app-tests': 0}, 'shell': 1.0, 'product tests in bossy/app-tests': 2.0}   # whoever wrote it, nothing lost
    monkeypatch.setattr(ss, 'param', lambda k, d=0: 10)
    smp = {'at': ss.stamp(t), 's': 60, 'm': 50.0, 'e': 1, 't': 2, 'w': [{'n': n, 'a': 'tracer', 'g': 20.0, 'c': '', 'k': k} for n, k in (('product tests in bossy/app-tests', 0), ('kit files · a', 1))]}
    fl = ss.update_write_stats({'at': ss.stamp(t), 'acc': {}, 'samples': [smp]}, t + datetime.timedelta(minutes=5), [])['flags']
    assert [(f['level'], f['who']) for f in fl] == [('ACT', 'product tests in bossy/app-tests (tracer)')]   # the hour's flag stays
    fl = ss.write_budget_flag({'days': [{'k': 14.0, 'm': 70.0}], 'rows': [{'n': 'kit files · a', 'k': 1, 'day': 14.0}], 'more': [{'n': 'product tests in bossy/app-tests', 'k': 0, 'day': 50.0}, {'n': 'product builds in x-api', 'k': 0, 'day': 9.0}]})
    assert fl['what'].endswith('top: kit files · a 14 GB; not counted: product tests 50 GB, product builds 9 GB')


@pytest.mark.real
def test_build_output_in_a_product_worktree_is_not_the_kits(tmp_path, monkeypatch):
    from helpers import git
    wts = tmp_path / 'wts'
    for d in ('x-api/app/target/classes', 'x-api/app/src', 'x-api/node_modules/a', 'x-api/.venv/Lib', 'k-.claude/kitlib/_kit', 'k-.claude/target'):
        (wts / d).mkdir(parents=True)
    for d in ('x-api', 'k-.claude'):
        git(wts / d, 'init', '-q')
        (wts / d / '.gitignore').write_text('target/\nnode_modules/\n.venv/\n', encoding='utf-8')
    monkeypatch.setattr(ss.config, 'conf', lambda *a: type('C', (), {'worktree_roots': [wts.as_posix()]})())
    monkeypatch.setattr(ss, 'product_tests', lambda f: '')
    ss.product_builds.cache_clear()
    win = lambda p: str(wts / p).replace('/', '\\')  # noqa: E731
    fs = ['x-api/app/target', 'x-api/app/src', 'x-api/node_modules/a', 'x-api/.venv/Lib', 'x-api', 'k-.claude/target', 'gone-api/target']
    assert [ss.product_builds(win(f)) for f in fs] == ['product builds in x-api', *[''] * 6]
    t = datetime.datetime(2026, 12, 25, 16)
    out = ss.tracer_share({'rows': [{'t': t, 'p': 'System', 'f': win(f), 'x': 'a', 'mb': 1024.0} for f in fs[:2]]}, t - datetime.timedelta(hours=1), t, [], [str(wts)])
    kit = next(k for k in out if k.startswith('kit files'))
    assert out == {'@new': {'product builds in x-api': 0, kit: 1}, 'product builds in x-api': 1.0, kit: 1.0}   # a checkout stays the kit's


def test_whole_machine_writes_are_the_drives_own_in_every_column(tmp_path, monkeypatch):
    """The row's hours, now, peak and average come from the counters its Today and 7 d come from; the process sum only fills an hour no drive covers."""
    now = datetime.datetime(2026, 12, 23, 14, 30)
    f = tmp_path / 'drives.csv'
    f.write_text('Time,Drive,WriteGB\n' + ''.join(f'2026-12-23 {t}:00,{d},{g}\n' for t, d, g in (
        ('12:55', 'X', 2), ('13:05', 'X', 4), ('13:05', 'Y', 1), ('13:55', 'X', 5), ('14:05', 'X', 3), ('14:25', 'Y', 6))), encoding='utf-8')
    monkeypatch.setattr(ss.config, 'setting', lambda k, d=None: {'csv': str(f)} if k == 'writes.drives' else d)
    monkeypatch.setattr(ss, 'param', lambda k, d=0: 7)
    smp = [{'at': f'2026-12-23T{h}:59:00', 's': 60, 'm': 9.0, 'w': []} for h in (11, 13)]
    r = ss.write_view(smp, [], now)['rows'][0]
    assert (r['h'][20:], r['day'], r['d7']) == ([9.0, 4.5, 13.125, 3.375], 21.0, 21.0)   # 11 h: no drive row, the process sum; a row covers the time since its drive's last one (Y: 13:05 to 14:25)
    assert (r['now'], r['peak'], r['avg']) == (9.625, 13.125, 1.25)   # 13:30 to 14:30: 5 x 25/50 + 3 + 6 x 55/80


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
    """$Mft writes form one NTFS-metadata row, nobody's: the process named only flushed it. Real file writes split by I/O share."""
    t = datetime.datetime(2026, 12, 8, 19)
    procs = [{'n': 'python · test_a.py', 'c': 'python -m pytest test_a.py', 'g': 9.0, 'k': 1}, {'n': 'python · b.py', 'c': 'python b.py', 'g': 1.0, 'k': 1}]
    rows = [{'t': t, 'p': 'python', 'f': 'D:\\$Mft', 'x': '', 'mb': 1024.0}, {'t': t, 'p': 'python', 'f': 'D:\\w', 'x': 'a', 'mb': 512.0}]
    out = ss.tracer_share({'rows': rows}, t - datetime.timedelta(hours=1), t, procs)
    assert out['NTFS metadata D:'] == 1.0 and out['@new']['NTFS metadata D:'] == 0
    assert (out['python · test_a.py'], out['python · b.py']) == (0.45, 0.05)   # real file writes still split by I/O share
    old = {'at': ss.stamp(t), 's': 60, 't': 2, 'w': [{'n': 'NTFS metadata D: · python', 'a': 'tracer', 'g': 2.0, 'c': '', 'k': 1}]}
    res = ss.update_write_stats({'at': ss.stamp(t), 'acc': {}, 'samples': [old]}, t + datetime.timedelta(minutes=5), [])
    assert res['redo'] == res['samples'][:1] and [(w['n'], w['k']) for w in res['redo'][0]['w']] == [('NTFS metadata D:', 0)]   # a stored row too


def test_dep_source_flags_name_each_missing_path(monkeypatch, tmp_path):
    """A linkFrom list flags each missing path by name; paths that exist are not flagged."""
    from _kit import config
    from bossy.lib import localenv_supervise as ls
    from crafty.lib import wt_pool
    have, gone = str(tmp_path), str(tmp_path / 'gone')
    monkeypatch.setattr(config, 'value', lambda k, d=None: [{'name': 'web', 'linkFromByTarget': {'main': [have, gone], 'rel': have}}] if k == 'repos' else d)
    monkeypatch.setattr(wt_pool, 'dep_stores_unnamed', lambda: [])
    assert [f['what'].split(' (')[0] for f in ls.dep_source_flags()] == [f'DEP SOURCE MISSING: web {gone}']   # a list names paths, not its repr


# ---- the server sweep's auto-fixes (owner 2026-12-07): AF-LEFTOUT, AF-FAILED, AF-MEMSVC, AF-PARK
def _launch(run_id, **kw):
    import json
    from _kit import paths
    d = paths.kit_path('launches', create=True)
    with open(osp.join(d, f'self-{run_id}.json'), 'w', encoding='utf-8') as f:
        json.dump({'run': run_id, **kw}, f)


def test_af_leftout_links_found_mrs_once_a_day(kit_env, monkeypatch):
    import json
    import pytest
    from _kit import paths, proc
    from bossy.lib import track
    d = osp.join(paths.kit_path('qa-runs'), 'testy-lo-2')
    os.makedirs(d, exist_ok=True)
    with open(osp.join(d, 'run.json'), 'w', encoding='utf-8') as f:
        json.dump({'started': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'items': [],
                   'left': [{'id': 'B2', 'reason': 'no MRs (tracking or task links)', 'fix': 'devy'}, {'id': 'A1', 'reason': 'no "Doc" link', 'fix': 'devy'}]}, f)
    monkeypatch.setattr(sfl, '_p', lambda k, d=0.0: {'qa.untestedHours': 9999}.get(k, d))
    def host_down(t):
        raise OSError('host')
    monkeypatch.setattr(track, 'find_task_mrs', host_down)
    with pytest.raises(OSError):
        sr.left_out_link('B2')
    monkeypatch.setattr(track, 'find_task_mrs', lambda t: ['repo-a!9'])
    assert sr.left_out_link('B2') == []   # asked an hour later, not a day
    real = sfl.time.time
    monkeypatch.setattr(sfl.time, 'time', lambda: real() + 3700)
    with monkeypatch.context() as mp:   # a list not read is no "no MRs": asked again in an hour, not a day
        mp.setattr(track, 'find_task_mrs', lambda t: None)
        assert sr.left_out_link('B3') == []
        seen = json.loads(open(osp.join(paths.kit_path('cache'), 'left-out-links.json'), encoding='utf-8').read())
        assert sfl.time.time() - seen['B3'] > 80000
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


def test_local_env_flag_once_past_an_unread_status(kit_env, monkeypatch):
    """A dead train and expired marks flag once: a status that could not be read between two sweeps does not bring them back."""
    from _kit import jsonio, paths, proc
    from bossy.lib import localenv_supervise as le
    jsonio.write_atomic(osp.join(paths.kit_path('localenv', create=True), 'rm.json'), '{}')
    for n, v in (('_has_local', lambda: True), ('_background', lambda *a: []), ('log_spikes', lambda *a: []), ('dep_source_flags', lambda: [])):
        monkeypatch.setattr(le, n, v)
    good = json.dumps([{'env': 'rm', 'services': [], 'trainDead': {'id': 't1', 'phase': 'build', 'why': 'x'}, 'marks': {'expired': ['m1'], 'baseline': 'b', 'binlogDays': 30}}])
    seen = []
    for out, code in ((good, 0), ('', -1), (good, 0)):
        monkeypatch.setattr(le, 'read_env_status', lambda sw, out=out, code=code: proc.ExeResult(code, out, '', code < 0))
        seen.append([f['what'].split(':')[0] for f in le.supervise_flags_local_env() if 'what' in f])
    assert seen == [['TRAIN STALLED', 'MARKS EXPIRED'], ['LOCAL ENV STATUS unread this sweep'], []]


@pytest.mark.real
def test_a_parked_slot_with_nothing_uncommitted_is_released(kit_env, tmp_path):
    """A slot parked for files that are gone or generated (commit.ignore) is released; a real file keeps it parked."""
    import os, subprocess
    from _kit import jsonio, paths
    from bossy.lib import supervise_flags
    for name in ('clean', 'dirty'):
        d = tmp_path / name
        subprocess.run(['git', 'init', '-q', str(d)], check=True)
        jsonio.write_state(os.path.join(paths.kit_path('wt-slots', create=True), f'{name}.json'), {'slot': name, 'path': str(d), 'parked': True, 'parkedAt': '2026-01-01T00:00:00Z'}, 2)
    (tmp_path / 'dirty' / 'a.txt').write_text('x')
    (tmp_path / 'nogit').mkdir()   # git cannot read it: nothing was seen, so it stays parked
    jsonio.write_state(os.path.join(paths.kit_path('wt-slots'), 'nogit.json'), {'slot': 'nogit', 'path': str(tmp_path / 'nogit'), 'parked': True, 'parkedAt': '2026-01-01T00:00:00Z'}, 2)
    said = [str(f) for f in supervise_flags.supervise_guard_resources()]
    assert any('clean parked with no uncommitted file' in s for s in said) and any('dirty parked' in s and 'h:' in s for s in said)
    assert any('nogit parked' in s and 'h:' in s for s in said)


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
    shells[f'{os.getpid()}@a']['bg'] = False   # started in the foreground, then moved to the background: it still waits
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
    monkeypatch.undo()
    monkeypatch.setattr(sv.hooks, 'targets', lambda p: [(f'm:{p}_x', lambda **k: None)])
    sv.sec_guards(sw)
    assert 'supervise_guard_x' in sw.hook_secs   # the guards too


def test_faults_act_waits_while_the_clone_lags_the_fault_table(kit_env, monkeypatch):
    from types import SimpleNamespace as NS
    lag, seen = ['3'], []
    monkeypatch.setattr(ss, 'kitty_on', lambda *a: False)
    monkeypatch.setattr(ss, '_kitbag', lambda *a, **k: NS(out='data-shape KeyError · 3 hit(s)\nfaults next: 2 open script-fault(s)'))
    monkeypatch.setattr(ss.proc, 'run_exe', lambda exe, args, t=0: seen.append(args) or NS(out='abc\n' if 'rev-parse' in args else lag[0] + '\n'))
    assert [f['level'] for f in ss.supervise_flags_faults(sw=object())] == ['WATCH']   # origin/main changed the fault table (code or rows): its rows may close them
    assert seen[-1][-5:] == ['--count', 'HEAD..origin/main', '--', 'kitlib/bossy/kitbag_faults.py', 'kitlib/bossy/kitbag_faults.json']
    for got in ('0', ''):   # level with origin; a git error fails open
        lag[0] = got
        assert ss.supervise_flags_faults(sw=object())[0]['level'] == 'ACT'   # cached n: same HEAD
    monkeypatch.setattr(ss, '_kitbag', lambda *a, **k: NS(out='', err='Traceback'))   # a scan that failed is no "nothing open"
    monkeypatch.setattr(ss.proc, 'run_exe', lambda *a, **k: NS(out='def\n'))
    from _kit import steps
    monkeypatch.setattr(steps, 'step_on', lambda k: True)
    for f in (ss.supervise_flags_faults, ss.supervise_flags_parity):
        got = f(sw=object())
        assert [x['level'] for x in got] == ['WATCH'] and 'did not run' in got[0]['what']


@pytest.mark.parametrize('free, seats', [(None, 20), (9.0, 2), (0.7, 0)])
def test_qa_seats_line_counts_free_commit(kit_env, monkeypatch, free, seats):
    """The sweep's seat line promises no seat the free commit cannot hold."""
    real = sfl.util.param
    monkeypatch.setattr(sfl.util, 'param', lambda k, *a, **kw: 1.5 if k == 'qa.seatGB' else real(k, *a, **kw))
    mem = {'TotalGB': 64.0, 'AvailGB': 40.0, 'FreeGB': 40.0, 'CacheGB': 0.0, 'CommitGB': 0.0}
    monkeypatch.setattr(sfl, '_mem', lambda: mem if free is None else dict(mem, CommitFreeGB=free))
    monkeypatch.setattr(sfl.gate, 'keep_free_gb', lambda *a: 10.0)
    assert f'qa seats: 0 taken of {seats}' in sfl.supervise_guard_resources()


def test_kit_todo_rings_only_with_no_kitty_live(kit_env):
    """A kitty on the board, or the open landing of one that left it, is live; a stopped landing is not."""
    from bossy.lib import land_jobs, util
    td = osp.join(paths.kit_path('agents', create=True), 'kitty')
    os.makedirs(td, exist_ok=True)
    with open(osp.join(td, 'kit-a.md'), 'w', encoding='utf-8') as f:
        f.write('- [ ] one\n- [x] two\n')
    beat = util.now().isoformat()
    rings = lambda *b: [f['level'] for f in sfl.supervise_flags_kit_todo(board=list(b)) or []]
    assert rings() == rings({'agent': 'kitty-a', 'type': 'kitty', 'status': 'left', 'beat': beat}) == rings({'agent': 'devy-a', 'status': 'working', 'beat': beat}) == ['ACT']
    assert rings({'agent': 'kitty-a', 'type': 'kitty', 'status': 'working', 'beat': beat}) == []
    os.makedirs(land_jobs.folder(), exist_ok=True)
    for status, want in (('open', []), ('stopped', ['ACT'])):
        with open(osp.join(land_jobs.folder(), 'kit-a.json'), 'w', encoding='utf-8') as f:
            json.dump({'id': 'kit-a-1', 'branch': 'kit/a', 'agent': 'kitty-a', 'status': status}, f)
        assert rings() == want, status
