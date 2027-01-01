"""supervise report (bossy/lib/supervise_report.py): the brief names every group, per-task flags as one watch group, merged items finish a quiet row, tick.py pid reuse, the crafty path's re-exports. Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-report. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, pathlib, time, types
import os.path as osp

import pytest

from helpers import kit_import_path


def test_brief_names_every_group_to_account_for():   # bossy/lib/supervise_report.py format_supervise_out: the heartbeat reply covers each group
    from bossy.lib.supervise_report import format_supervise_out
    d = {'at': '2026-12-14T10:00:00', 'rows': [], 'flags': [{'level': 'ACT', 'kind': 'deploy', 'what': 'x', 'action': 'y'},
                                                          {'level': 'WATCH', 'kind': 'env', 'what': 'a'}, {'level': 'WATCH', 'kind': 'env', 'what': 'b'}]}
    out = format_supervise_out(d, d, 'x')
    assert any(x.startswith('ACCOUNT FOR · 2 group(s): ACT deploy x1, WATCH env x2') for x in out)
    assert any(x.startswith('ACCOUNT FOR · 2 group(s)') for x in format_supervise_out(d, d, ''))   # the chat route too
    assert not any('ACCOUNT FOR' in x for x in format_supervise_out({**d, 'flags': []}, d, 'x'))   # nothing to account for: no line
    from bossy.lib import supervise as sv   # the heartbeat reads the saved report: its rows under 'agents', both routes
    saved = sv.saved_rows({'at': d['at'], 'flags': [], 'agents': [{'state': 'ACTIVE', 'name': 'k1 (kitty)'}, {'state': 'FINISHED'}]})
    assert format_supervise_out(saved, saved, 'x')[-1].startswith('1 agent(s) active')
    from bossy.lib import supervise_report as srep
    assert srep.report_data(saved)['status'][0]['agent'] != '—'
    ci = [{'level': 'WATCH', 'kind': 'CI', 'what': f'CI pipeline {n} failed: quota'} for n in (11, 12, 13)]   # one alert per pipeline: one line
    area = {'level': 'WATCH', 'kind': 'AREA', 'what': 'AREA a!1 (2 outside x/y/**, x/z/**: x/q.ts, x/r.ts, x/s.ts)', 'action': 'ask a/b, a/c'}
    out = format_supervise_out({**d, 'flags': ci + [area]}, d, 'x')
    assert out[1:3] == ['WATCH · CI · CI pipeline 11 failed: quota (x3 alike, also: 12, 13)', 'WATCH · AREA · AREA a!1 (2 outside x/y/** +1 more: x/q.ts +2 more) -> ask a/b, a/c']
    retry = [{**f, 'action': f"retry {f['what'].split()[2]}"} for f in ci]   # different actions never merge
    assert sum(x.startswith('WATCH · CI') for x in format_supervise_out({**d, 'flags': retry}, d, 'x')) == 3
    from bossy.lib.supervise_report import acked
    assert acked(area, ['AREA · AREA a!1 (2 outside x/y/** +1 more: x/q.ts +2 more)']) and acked(ci[0], [out[1].split(' · ', 1)[1]])   # a pasted brief line acks its flag
    assert not acked({**area, 'what': 'AREA a!1 (2 outside x/y/**, x/z/**: x/q.ts, x/r.ts, x/s.ts, x/t.ts)'}, ['AREA · AREA a!1 (2 outside x/y/** +1 more: x/q.ts +2 more)'])   # a grown list is a new flag
    assert [acked(f, [out[1].split(' · ', 1)[1]]) for f in ci + [{**ci[0], 'what': 'CI pipeline 14 failed: quota'}]] == [True, True, True, False]   # a merged line acks each listed flag, not a new one
    stuck = [{'level': 'WATCH', 'kind': 'STUCK', 'what': f'STUCK {t}: no beat 40 min (retry {r})'} for t, r in (('T15', 3), ('T16', 4))]
    line = format_supervise_out({**d, 'flags': stuck}, d, 'x')[1].split(' · ', 1)[1]
    assert 'x2 alike' in line and all(acked(f, [line]) for f in stuck), line


def test_per_task_flags_count_as_one_watch_group():   # supervise_report.flag_groups: brief, ACCOUNT FOR, dashboard chip and table agree
    from bossy.lib import supervise_report as srep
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
    many = [one(f'T{i}') for i in range(1, 9)]   # 88 ids were a fifth of the brief: five and the count, the pasted line still acks each
    ml = next(x for x in srep.format_supervise_out({**d, 'flags': many}, d, 'x') if x.startswith('WATCH · IN TEST UNTESTED'))
    assert ml.endswith('T1, T2, T3, T4, T5 +3 more: the report') and all(srep.acked(f, [ml]) for f in many)
    line = next(x for x in out if x.startswith('WATCH · IN TEST UNTESTED'))
    assert all(srep.acked(f, [line]) for f in fl[:3]) and not srep.acked(fl[3], [line])   # the pasted group line hides the group only
    assert srep.acked(fl[1], ['IN TEST UNTESTED T2']) and not srep.acked(fl[0], ['IN TEST UNTESTED T2']) and srep.acked(fl[2], ['IN TEST UNTESTED'])   # -Ack: one task, or the group


def test_merged_items_finish_a_quiet_row():   # bossy/lib/supervise_report.py merged_at: FINISHED, never STUCK
    from bossy.lib.supervise_report import merged_at
    j = datetime.datetime(2026, 12, 6, 10, 0)
    trk = {'T1': {'mergedSeenAt': '2026-12-06T11:00:00'}, 'T2': {'done': True, 'doneAt': '2026-12-06T12:00:00'}, 'T3': {'mergedSeenAt': '2026-12-06T09:00:00'}}
    assert merged_at(trk, 'T1, T2', j) == datetime.datetime(2026, 12, 6, 12, 0)
    assert merged_at(trk, 'T1 T9', j) is None and merged_at(trk, '', j) is None   # one not merged / no items
    assert merged_at(trk, 'T3', j) is None   # merged before it joined: a fix round
    assert merged_at({'T4': {'mergedSeenAt': '2026-12-06T11:00:00', 'reopenedAt': '2026-12-06T12:00:00'}}, 'T4', j) is None   # reopened after


def test_crafty_path_reexports():   # KA8-73b move: crafty callers (checkpoint, gate, guard, runtimes, wt_pool) reach every name at the old path
    import pytest
    from bossy.lib import supervise_report as srep
    from crafty.lib import supervise_report as old
    assert all(getattr(old, n) is getattr(srep, n) for n in old._MOVED['bossy.lib.supervise_report'])
    from crafty.lib.supervise_report import inbox_file, send_board_msg   # from-import reaches them too
    assert inbox_file.__module__ == send_board_msg.__module__ == 'bossy.lib.supervise_report'
    with pytest.raises(AttributeError):
        old.no_such_name


def test_old_autofix_cron_names_the_new_prompt(kit_env, capsys):
    from bossy.lib import supervise as sv, sessions
    assert sv.supervise(auto_fix=True, brief=True) == 2
    o = capsys.readouterr().out.strip()
    assert '\n' not in o and o.startswith('WATCH · heartbeat cron prompt is old') and sessions.beat_prompt() in o and '-AutoFix -Brief' not in sessions.beat_prompt()


def test_tick_pid_alive_checks_start(monkeypatch):
    kit_import_path('bossy')
    import tick
    from _kit import proc
    me, proc_start = os.getpid(), proc.pid_start(os.getpid())
    assert tick.pid_alive(me) and tick.pid_alive(me, proc.pid_start(me))
    assert not tick.pid_alive(me, '2001-01-01T00:00:00Z')
    import psutil
    for bad in (psutil.AccessDenied(me), OSError('busy')):   # a refused read proves no death
        with monkeypatch.context() as m:
            m.setattr(psutil.Process, 'create_time', lambda self, bad=bad: (_ for _ in ()).throw(bad))
            assert proc.pid_alive(me, proc_start) and not proc.pid_alive(2 ** 22 + 7, proc_start)
    assert tick.holder_alive({'holderPid': me, 'holderStart': '2001-01-01T00:00:00Z', 'pid': me}) is False
    import psutil, sys
    sys.modules['psutil'] = None   # a bare python: the OS answers
    try:
        assert proc.pid_alive(me) and not proc.pid_alive('x')
    finally:
        sys.modules['psutil'] = psutil


def test_an_open_landing_job_keeps_the_server_up(kit_env, monkeypatch):
    kit_import_path('bossy')
    import tick
    from bossy.lib import land_jobs
    monkeypatch.setattr(tick, 'claude_running', lambda: False)
    jobs = []
    monkeypatch.setattr(land_jobs, 'jobs', lambda *a: jobs)
    for jobs[:], want in (([], ''), ([{'id': 'j', 'held': 'by a person'}], ''), ([{'id': 'j'}], 'an open landing job')):
        assert tick.live_reason(time.time()) == want


def test_a_stopped_agent_is_not_at_work():
    from bossy.lib import supervise_report as srep
    assert srep.active([{'state': s} for s in ('RUNNING', 'QUIET', 'STOPPED', 'FINISHED')]) == 2 and srep.active(None) == 0


def test_only_a_quiet_agent_has_its_files_asked(kit_env, monkeypatch):
    """Each sweep ran git in every agent's worktree, also for agents that had just written; a quiet one's newer file still counts."""
    from _kit import paths
    from bossy.lib import supervise_report as srep
    from crafty.lib import wt_pool
    now = datetime.datetime.now().astimezone()
    ago, asked = lambda m: (now - datetime.timedelta(minutes=m)).isoformat(), []
    for a, m in (('devy-between', 25), ('devy-busy', 1), ('devy-quiet', 200)):
        with open(osp.join(paths.kit_path('board', create=True), f'{a}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'agent': a, 'type': 'devy', 'session': a, 'run': 'r', 'status': 'working', 'beat': ago(m), 'joined': ago(300)}, fh)
    monkeypatch.setattr(wt_pool, 'agent_progress_at', lambda e, st: asked.append(e['agent']) or ago(2))
    num = srep.pnum
    monkeypatch.setattr(srep, 'pnum', lambda k, *a: 30 if k == 'supervise.stuckMinutes' else num(k, *a))   # over idle.beatMinutes: at 20 a silent row can be marked left
    rows = {r['name'].split()[0]: r['state'] for r in srep.status_rows()}
    assert sorted(asked) == ['devy-between', 'devy-quiet'] and set(rows) == {'devy-between', 'devy-busy', 'devy-quiet'} and not any('STUCK' in s for s in rows.values()), rows


def test_a_progress_look_reads_a_commit_without_git(kit_env, monkeypatch, tmp_path):
    """A commit in a linked worktree is progress; its log is found by the worktree's .git file."""
    from crafty.lib import wt_pool
    wt, gd = tmp_path / 'wt', tmp_path / 'gd'
    (gd / 'logs').mkdir(parents=True), wt.mkdir()
    (wt / '.git').write_text(f'gitdir: {gd}')
    (gd / 'logs' / 'HEAD').write_text('x')
    calls = []
    monkeypatch.setattr(wt_pool, 'git', lambda *a, **k: calls.append(a) or type('R', (), {'out': ''}))
    at = wt_pool.agent_progress_at({'agent': 'devy-p', 'run': 'r', 'worktrees': [str(wt)]}, None)
    assert at and abs(at.timestamp() - (gd / 'logs' / 'HEAD').stat().st_mtime) < 1 and len(calls) == 1
    (wt / '.git').write_text('')   # git gives no git dir: never the current folder's own log
    monkeypatch.chdir(gd)
    assert wt_pool.agent_progress_at({'agent': 'devy-q', 'run': 'r', 'worktrees': [str(wt)]}, None) is None


def test_a_held_test_item_is_flagged_until_it_is_published(tmp_path, monkeypatch):   # N566
    from bossy.lib import supervise as sv
    from crafty.lib import process_gates as pg
    for c, name in (('T1', 'held.json'), ('T2', 'held.json'), ('T2', 'finalize.json')):
        (tmp_path / 'qa-9' / c).mkdir(parents=True, exist_ok=True)
        (tmp_path / 'qa-9' / c / name).write_text('{}', encoding='utf-8')
    monkeypatch.setattr(pg, 'QA_BUGS', {'on': 1, 'recent': [{'dir': str(tmp_path / 'qa-9'), 'j': {'items': [{'code': c} for c in ('T1', 'T2', 'T3')]}}]})
    sw = sv.Sweep(0, {})
    sw.within = lambda name: False
    sv.sec_qa_bugs(sw)
    assert [f['what'] for f in sw.flags if 'HELD' in f['what']] == ['HELD test items of qa-9 never published: T1']


def _sweep():
    from bossy.lib import supervise as sv
    return sv, sv.Sweep(time.time(), {}, True, 'server')


def test_waiting_tracker_writes_are_told_as_long_as_they_wait(kit_env, monkeypatch):
    from _kit import clock, paths
    sv, sw = _sweep()
    box = pathlib.Path(kit_env, 'outbox.jsonl')
    monkeypatch.setattr(sv.paths, 'kit_path', lambda n, create=False, real=paths.kit_path: str(box) if n == 'outbox' else real(n, create=create))
    row = lambda m, i: json.dumps({'at': clock.stored(sw.now - m * 60), 'op': 'status', 'id': i, 'arg': 'done', 'tries': 3, 'why': 'HTTP 401'}) + '\n'
    box.write_text(row(5, 'T2') + row(50, 'T1'), encoding='utf-8')
    for _ in range(2):   # the second sweep finds as many as the first
        sw.flags, sw.tool_err, sw.err_run = [], 0, ''
        sv.sec_anomalies(sw)
        said = [f['what'] for f in sw.flags]
        assert len(said) == 1 and '2 write(s) not sent' in said[0] and '50 min' in said[0] and 'status T1: HTTP 401' in said[0], said
    box.write_text(row(5, 'T2'), encoding='utf-8')
    sw.flags = []
    sv.sec_anomalies(sw)
    assert not sw.flags


@pytest.mark.parametrize('err, cut', [('track FAILED: KeyError: x (at track.py:12)', True), ('Traceback (most recent call last):\n  File "a.py"\nValueError: y', True), ('NOTE 3 rows FAILED: see the log', False),
                                      ('Exception ignored in: <x>\nTraceback (most recent call last):\nOSError: z', False), ('', False),
                                      ('track FAILED: RuntimeError: git said:\nfatal: bad object (at track.py:12)', True), ('track FAILED: X: y' + 900 * '\n z' + ' (at track.py:12)', True), ('track FAILED: host login expired', True),
                                      ('Exception in thread Thread-1 (_readerthread):\nTraceback (most recent call last):\nOSError: z', False)])
def test_a_background_check_that_crashed_half_way_is_told(kit_env, monkeypatch, err, cut):
    from _kit import paths, proc
    from bossy.lib import supervise_report as srep
    base = os.path.join(paths.kit_path('background', create=True), paths.slug('job'))
    for ext, text in (('.json', json.dumps({'pid': 999999999, 'at': paths.kit_stamp()})), ('.out', 'DONE T1\n'), ('.err', err)):
        with open(base + ext, 'w', encoding='utf-8') as fh:
            fh.write(text)
    monkeypatch.setattr(proc, 'spawn_hidden', lambda *a, **k: types.SimpleNamespace(pid=999999999))
    out = srep.background_call('job', 'x.py', [])
    assert out[0] == 'DONE T1' and [x.startswith('WATCH background job failed part way') for x in out[1:]] == [True] * cut and len(''.join(out)) < 1500, out


def test_a_finished_background_check_is_read_without_starting_another(kit_env, monkeypatch):
    from _kit import paths, proc
    from bossy.lib import supervise_report as srep
    base, ran = os.path.join(paths.kit_path('background', create=True), paths.slug('job')), []
    for ext, text in (('.json', json.dumps({'pid': 999999999, 'at': paths.kit_stamp()})), ('.out', 'DONE T1\n')):
        with open(base + ext, 'w', encoding='utf-8') as fh:
            fh.write(text)
    monkeypatch.setattr(proc, 'spawn_hidden', lambda *a, **k: ran.append(a) or types.SimpleNamespace(pid=999999999))
    assert srep.background_call('job', 'x.py', [], start=False) == ['DONE T1'] == srep.background_call('job', 'x.py', [], start=False) and not ran
    for ext, text in (('.out', ''), ('.err', 'OSError: z\n')):
        with open(base + ext, 'w', encoding='utf-8') as fh:
            fh.write(text)
    assert srep.background_call('job', 'x.py', [], start=False)[0].startswith('WATCH background job failed') and len(ran) == 1   # a failed job starts again
    look = lambda name: srep.background_call(name, 'x.py', [], start=None)   # never starts one
    assert look('new') == [] and len(ran) == 1
    base = os.path.join(paths.kit_path('background'), paths.slug('said'))
    for ext, text in (('.json', json.dumps({'pid': 999999999, 'at': paths.kit_stamp()})), ('.out', 'DONE T1\n')):
        with open(base + ext, 'w', encoding='utf-8') as fh:
            fh.write(text)
    assert look('said') == ['DONE T1'] and look('said') == [] and len(ran) == 1   # once
    assert srep.background_call('said', 'x.py', []) == [] and len(ran) == 2   # the next start gives it no second time
    with open(os.path.join(paths.kit_path('background'), paths.slug('gone')) + '.json', 'w', encoding='utf-8') as fh:
        json.dump({'pid': 999999999, 'at': paths.kit_stamp()}, fh)
    assert look('gone') == [] and len(ran) == 2   # a lost launch: the next start says it
    assert 'launch failed' in srep.background_call('gone', 'x.py', [])[0] and len(ran) == 3


def test_a_late_background_check_is_ended_at_the_second_look(kit_env, monkeypatch):
    """The machine slept: the clock says hung, the job goes on. Two looks 5 minutes apart must both find it late."""
    from _kit import paths, proc
    from bossy.lib import supervise_report as srep
    f = os.path.join(paths.kit_path('background', create=True), paths.slug('job') + '.json')
    killed, ago = [], lambda m: (datetime.datetime.now() - datetime.timedelta(minutes=m)).isoformat()
    monkeypatch.setattr(proc, 'kill_tree', killed.append)
    monkeypatch.setattr(proc, 'pid_alive', lambda *a: True)
    monkeypatch.setattr(proc, 'pid_start', lambda p: '')
    monkeypatch.setattr(proc, 'spawn_hidden', lambda *a, **k: types.SimpleNamespace(pid=2))
    for more, n in (({}, 0), ({'late': ago(2)}, 0), ({'late': ago(6)}, 1)):
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump({'pid': 1, 'at': ago(400), **more}, fh)
        assert srep.background_call('job', 'x.py', [], start=None) == [] and not killed, more   # a look leaves it to the next start
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump({'pid': 1, 'at': ago(400), **more}, fh)
        out = srep.background_call('job', 'x.py', [])
        assert len(killed) == n and ('hung' in ''.join(out)) is bool(n), more
        assert n or json.load(open(f, encoding='utf-8'))['late']


def test_every_caller_of_a_background_check_tells_its_crash(monkeypatch):
    import inspect
    from bossy.lib import localenv_supervise as le, supervise as sv, supervise_report as srep
    monkeypatch.setattr(srep, 'background_call', lambda *a, **k: ['WATCH background x failed: y', '[rm] drop z'])
    out = []
    assert le._background('x', 'envy', [], out) == ['[rm] drop z'] and [(f['level'], f['what']) for f in out] == [('WATCH', 'background x failed: y')]
    calls = [ln.strip() for ln in inspect.getsource(sv).splitlines() if '.bounded(' in ln and 'def ' not in ln]
    assert len(calls) > 7 and not [ln for ln in calls if 'background_flags(' not in ln and not ln.startswith('for ')], calls   # a loop reads the lines itself


def test_no_line_of_a_track_run_that_tells_of_trouble_is_dropped(kit_env):
    from bossy.lib import flag_words, supervise as sv
    def said(line):
        got = []
        sv.track_flag(types.SimpleNamespace(flag=lambda lvl, what, *a, **k: got.append((lvl, flag_words.plain({'what': what})[2])), entries=[], now=time.time()), line)
        return got
    for line in ('DANGLING T1: routed to r9, which no run or task holds: re-route', 'BADREF T1: web is no <repo>!<iid> ref', 're-armed merge-when-green for web!7 (it was dropped): FAILED - check the MR',
                 "HOLD web!7: its checks are green, the host did not merge it (403)", 'HOLD T1: its change was taken out by web!9: it goes on',
                 'HOLD web!7: it is in conflict with main: rebase it; not merged', 'MERGE-AFTER T1: web!1 merged -> web!2 : timed out after 900 s',
                 'MERGE-AFTER T1: web!1 merged -> web!2 : no checkout at D:/x - set repos[].checkout in kit.local.json', 'MERGE-AFTER T1: web!1 merged -> web!2 : HEAD MOVED: x · NOT_MERGED'):
        assert said(line) == [('ACT', True)], line
    for line in ('WARNING SHARED T1: x', 'ROLLUP hook failed: x', 'ROLLUP T1: tracker read failed, nothing written', 'ITEMS T1 failed: x', 'DOCLINKS T1: FAILED x', 'NOTE: web!7: its scheduled merge could NOT be cancelled (x)',
                 'HOLD T1: its only MRs are closed and ignored (bossy.py track remove x)', 'HOLD T1: its status was not read (web!9, which takes its change out): it goes on once it is read',
                 'HOLD T1: web!4 could not be read, so it may be a revert: asked again next run'):
        assert said(line) == [('WATCH', True)], line
    for line in ('merged web!7: its checks are green', 're-armed merge-when-green for web!7 (it was dropped): scheduled', 'ROLLUP T1: 3 failed, 2 passed', 'tracking T1 : web!7', 'MERGE-AFTER T1: web!1 merged -> web!2 : MERGED',
                 'MERGE-AFTER T1: web!1 merged -> web!2 : merged !2 · MERGED · [cli] x: exit -1: error: timed out after 180 s', 'MERGE-AFTER T1: web!1 merged -> web!2 : SCHEDULED · git fetch in D:/x timed out after 60 s (skipped)'):
        assert said(line) == [], line


def test_an_answered_decision_loop_is_no_open_question(kit_env, monkeypatch):
    from bossy.lib import flag_words, outcomes, supervise_report
    wf = pathlib.Path(kit_env, 'wf_1')
    wf.mkdir()
    now, ev = time.time(), []
    for n, i, lab in ((1, 'a1', 'build:web'), (2, 'a2', 'fix:web'), (3, 'a3', 'build:api')):
        (wf / f'agent-{i}.jsonl').write_text('{}\n', encoding='utf-8')
        os.utime(wf / f'agent-{i}.jsonl', (now - 3600, now - 3600) if n < 3 else (now, now))   # another area writes on
        ev += [{'type': 'started', 'agentId': i, 'label': lab}, {'type': 'result', 'agentId': i, 'result': {'needsDecision': [] if n > 2 else [{'decisionId': 'dec-x', 'item': 'web', 'question': 'May I?'}]}}]
    rows = [{'id': 'dec-x', 'status': 'asked'}]
    monkeypatch.setattr(outcomes, '_json_files', lambda n: rows)
    monkeypatch.setattr(supervise_report, 'running_now', lambda st, done: [])
    one = outcomes.decision_loops(ev, str(wf))
    assert len(one) == 1 and 'May I?' in one[0]['what'] and not one[0].get('answered') and flag_words.plain(one[0])[2]
    rows[0]['answeredAt'] = outcomes.paths.kit_stamp('stored', outcomes.datetime.datetime.fromtimestamp(now - 1800).astimezone())
    one = outcomes.decision_loops(ev, str(wf))
    assert len(one) == 1 and one[0]['answered'] and one[0]['what'].startswith('Answered, not yet carried out: area web') and 'May I?' not in one[0]['what'] and flag_words.plain(one[0])[2] and not one[0]['again']
    rows[0]['answeredAt'] = outcomes.paths.kit_stamp('stored', outcomes.datetime.datetime.fromtimestamp(now - 3660).astimezone())   # asked again after the answer
    one = outcomes.decision_loops(ev, str(wf))
    assert one[0]['answered'] and one[0]['again'] and 'never reached' in one[0]['action'] and 'May I?' not in one[0]['what']


def test_a_crashed_agent_counts_as_failed(kit_env):
    import datetime
    from _kit import paths
    from bossy.lib import supervise_resources as sr
    now = datetime.datetime.now().astimezone()
    day = now.strftime('%Y-%m-%d')
    os.makedirs(os.path.join(paths.kit_path('audit'), day), exist_ok=True)
    with open(os.path.join(paths.kit_path('audit'), day, 'calls.jsonl'), 'w', encoding='utf-8') as fh:
        for pid, ag, st in ((1, 'devy-a', 'done'), (2, 'devy-b', 'failed')):
            for x in ({'event': 'start', 'args': f'-Status {st}'}, {'event': 'end', 'rc': 0, 'run': 'r', 'agent': ag}):
                fh.write(json.dumps({'verb': 'board leave', 'pid': pid, **x}, separators=(',', ':')) + '\n')
    os.makedirs(paths.kit_path('board'), exist_ok=True)
    for ag in ('devy-b', 'devy-c'):   # b is counted by its leave already
        with open(os.path.join(paths.kit_path('board'), f'{ag}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'agent': ag, 'run': 'r', 'type': 'devy', 'session': ag, 'status': 'left', 'crashed': paths.kit_stamp()}, fh)
    assert [(d['failed'], d['left']) for d in sr.supervise_days([], now, days=1)] == [(2, 2)]


def test_an_alarm_of_one_sweep_stays_until_a_beat_printed_it(kit_env):
    from bossy.lib import supervise as sv
    st, now = {'briefSeen': {'session': 'old'}}, time.time()

    def sweep(seen, at, **first):
        sw = types.SimpleNamespace(state=st, flags=[{'level': 'WATCH', 'what': 'x', 'action': 'a', **first}] if first else [], now=at)
        sv._keep_others(st, {'onceSeen': seen}, at)
        sv._hold_once(sw)
        return [f['what'] for f in sw.flags]
    assert sweep({}, now, once=True) == ['x'] and 'briefSeen' not in st   # cleared by a compaction during the sweep: stays cleared
    assert sweep({}, now + 60) == ['x'] == sweep({}, now + 120)
    assert sweep({'x': now + 130}, now + 180) == [] == sweep({}, now + 240)
    assert sweep({}, now + 300, once=True) == ['x'] and sweep({}, now + 300 + 86400) == []


def test_the_shells_table_holds_no_login(kit_env, monkeypatch):
    from bossy.lib import supervise_shells as shells
    now = datetime.datetime.now().astimezone()
    old = now - datetime.timedelta(hours=3)
    for cmd in ('adb -s emu shell input text hunter2x', 'adb shell input text "a&b;hunter2x"', 'adb shell input keyboard text hunter2x', 'adb shell input -d 0 text hunter2x', 'adb shell input text \\\n hunter2x', 'adb shell input \\\n text hunter2x', 'python x.py -Password hunter2x'):
        procs = [{'pid': 1, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude', 'created': old}, {'pid': 11, 'ppid': 1, 'name': 'bash.exe', 'cmd': f"bash -c eval '{cmd}'", 'created': old, 'cpu': 0.0}]
        monkeypatch.setattr(shells, 'find_shell_transcripts', lambda want: {k: {'file': 'D:/p/a.jsonl', 'bg': True} for k in want})
        r = shells.shell_sweep({}, now, procs=procs, sampler=lambda pids: {}, gap_seconds=0)
        assert len(r['rows']) == 1 and '[redacted]' in r['rows'][0]['cmd'] and 'hunter2x' not in str(r['rows']) + str(r['flags'])
    for v in ('\\$D', '\\"0\\"', '`getid`', '$(get id)', '`get id`', '"$(get id)"', '\\$(get id)', '\\`get id\\`', '"`get id`"', '$(get $(x y))', '0$(b c)', '$(a b)0', '`a b`0', '$(a b)$(c d)', '"$(a)$(b c)"', '$(a $(b $(c d)))', 'longprefix0$(b c)'):   # an escaped or computed display id
        assert 'hunter2x' not in shells.safe_cmd(f'adb shell "input -d {v} text hunter2x"') + shells.safe_cmd(f'adb shell input -d {v} text \\\nhunter2x')
    t0 = time.perf_counter()
    shells.safe_cmd('input -d ' + '\\\n' * 4000 + 'x')   # a value that also took the line break made this minutes long
    assert time.perf_counter() - t0 < 0.5


def test_a_shell_is_shown_without_the_guards_line_cut():
    from bossy.lib import supervise_shells
    from crafty.lib import guard_basetools as gb
    for q in ("'\"'\"'", "'\\''"):
        eval_of = lambda x: supervise_shells.shell_command('bash -c "shopt -u extglob || true && eval \'' + x.replace("'", q) + '\' < /dev/null && pwd -P >| x"')   # noqa: B023, E731
        assert eval_of(f'git log | {gb._told_cut(60)}') == 'git log'   # the guard's own line cut is no part of it
        own_f = 'cd app && egrep() { grep -E "$@"; }; fgrep() { grep -F "$@"; }; egrep -n a b'
        assert eval_of(own_f) == own_f   # the same words typed by the agent stay
