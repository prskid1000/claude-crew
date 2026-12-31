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
