"""Supervise routing (server sweeps, heartbeat reads), ACT wake state, waiter, land-queue reap guard, land train (order, bisect, area reuse, wait not step time), tick.py pid reuse (area supervise).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-tick. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, subprocess, sys, time
import os.path as osp

import pytest

from bossy.lib import supervise_resources as sr
from bossy.lib import supervise_tick as tk
from helpers import git, kit_import_path


def test_routing_server_sweeps_heartbeat_reads(kit_env, monkeypatch):
    """Owner 2026-12-07: -Collect (the server) runs the sweep; the session's heartbeat runs no section."""
    from bossy.lib import supervise as sv
    calls = []
    monkeypatch.setattr(sv, 'server_sweep', lambda json_=False: calls.append('server') or 0)
    monkeypatch.setattr(sv, 'heartbeat', lambda brief=False, json_=False: calls.append(('beat', brief)) or 0)
    assert sv.supervise(collect=True) == 0 and sv.supervise(brief=True) == 0 and sv.supervise() == 0
    assert calls == ['server', ('beat', True), ('beat', False)]


def test_heartbeat_reads_the_server_sweep_and_restarts_a_late_one(kit_env, monkeypatch, capsys):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv, 'sweep', lambda *a, **k: pytest.fail('the heartbeat ran a sweep'))
    monkeypatch.setattr(sv, 'ensure_server', lambda: 'RESTARTED: its last sweep is 30 min old')
    owner = [act('DECISION dec-a-2, dec-b-6 (blocking, oldest 9 min): x?', 'DECISION'), act('DECISION dec-c-1 (blocking, oldest 9 min): y?', 'DECISION'),
             act('DECISION dec-j-2, dec-k-9 (blocking, oldest 70 min; 1 more next): z?', 'DECISION'),   # its named ids answered, one more waits
             act('SETTINGS OVERRIDE: steps.dev.merge auto in your user layer', 'SETTINGS')]   # answered between sweeps: only dec-c-1 stays open
    stuck = [dict(act(f'STUCK {a} (checky) ({r}): no progress', 'STUCK'), run=r, session=s) for a, r, s in
             (('t1', 'qa-9', 's1'), ('t2', 'qa-9', 's2'), ('t5', 'qa-5', None), ('t6', 'testy-hm', None), ('t8', 'qa-8', None))]
    bd = sv.paths.kit_path('board', create=True)   # board rows: s1 left since the sweep, s2 of the same run still open
    for s, st in (('s1', 'left'), ('s2', 'working')):
        with open(osp.join(bd, f'{s}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'session': s, 'run': 'qa-9', 'status': st}, fh)
    ld = sv.paths.kit_path('launches', create=True)   # steps: launch -Done after the sweep closed qa-5 (runDir) and a testy-hm; another testy-hm runs
    for n, (rn, rd, done) in enumerate((('testy-rm', 'D:/x/qa-runs/qa-5', '2026-12-07T08:05:00Z'), ('testy-hm', '', '2026-12-07T08:05:00Z'), ('testy-hm', '', None),
                                         ('testy-ab', 'D:/x/qa-runs/qa-8', '2026-12-07T07:55:00Z'))):   # qa-8 closed before the sweep: kept
        with open(osp.join(ld, f'self-testy-{n}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'run': rn, 'runDir': rd, 'completed': done}, fh)
    monkeypatch.setattr(sv, 'last_report', lambda: {'at': '2026-12-07T08:00:00Z', 'flags': [act('HANDOFF devy-1 (r1) 20 min ago, no fresh agent yet')] + owner + stuck})
    monkeypatch.setattr(sv, 'pending_decisions', lambda: [{'id': 'dec-c-1', 'question': 'ship c-1?'}, {'id': 'dec-q-3', 'question': 'ship q-3?'}])
    from bossy.lib import kit_admin
    monkeypatch.setattr(kit_admin, 'supervise_flags_settings', lambda auto_fix=False: [])
    monkeypatch.setattr(sv, 'dash_shell_path', lambda: '')
    assert sv.heartbeat(brief=True) == 0
    o = capsys.readouterr()
    assert o.out.startswith('SERVER RESTARTED: its last sweep is 30 min old') and 'HANDOFF' in o.out and 'NEXT=' in o.err
    assert 'ship c-1? / ship q-3?' in o.out and 'dec-a-2' not in o.out and 'dec-j-2' not in o.out and 'more next' not in o.out and 'SETTINGS OVERRIDE' not in o.out
    assert 't2 (checky)' in o.out and 't6 (checky)' in o.out and 't8 (checky)' in o.out and 't1 (checky)' not in o.out and 't5 (checky)' not in o.out
    assert sv.jsonio.read_json(sv.state_file())['coordAt']   # health OVERDUE reads the coordinator's mark
    from crafty.lib import supervise_report as srep
    srep.add_flag_ack('DECISION dec-c-1, dec-q-3', 'owner asked')   # a rebuilt line keeps the sweep's ack filter
    assert sv.heartbeat(brief=True) == 0 and 'ship c-1?' not in capsys.readouterr().out
    assert sv.heartbeat(brief=True) == 0   # the same lines again: heads only, the cron prompt not repeated; -Full: whole
    o = capsys.readouterr()
    assert '(unchanged since ' in o.out and 'supervise -Brief -Full prints them whole' in o.out and 'HEARTBEAT_PROMPT=' not in o.err and 'HEARTBEAT_PROMPT unchanged' in o.err
    assert sv.heartbeat(brief=True, full=True) == 0
    o = capsys.readouterr()
    assert '(unchanged since ' not in o.out and 'HEARTBEAT_PROMPT=' in o.err
    ls, seen = sv.brief_repeats(['ACT · A · x -> fix it', 'ACT · B · y -> fix it', 'report: u'], {}, '10:00')
    assert ls == ['ACT · A · x -> fix it', 'ACT · B · y -> the fix above', 'report: u'] and set(seen.values()) == {'10:00'}
    assert sv.supervise(ack='') == 2 and "-Ack '<flag start>'" in capsys.readouterr().out   # a bare -Ack names the form, no report (learn 2026-12-22)


@pytest.mark.real
def test_server_sweep_fixes_unless_paused(kit_env, monkeypatch, capsys):
    from bossy.lib import supervise as sv
    from crafty.lib import supervise_report as srep
    got = []

    def fake(**k):
        got.append(k['auto_fix'])
        s = sv.Sweep(time.time(), {}, k['auto_fix'])
        s.lines, s.wake, s.next_line = ['sweep: 1 s'], [], ''
        return s
    monkeypatch.setattr(sv, 'sweep', fake)
    monkeypatch.setattr(srep, 'write_supervise_report', lambda *a: None)
    pd = sv.paths.kit_path('pauses', create=True)
    assert sv.server_sweep() == 0
    for i, kind in enumerate(('kit', 'product')):   # a kind kit pause stops fixes as a product one does (real pause files)
        with open(osp.join(pd, f'p{i}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'run': '*', 'kind': kind, 'state': 'paused', 'at': '2026-12-07T08:00:00Z', 'reason': f'{kind} pause'}, fh)
        assert sv.server_sweep() == 0
        os.remove(osp.join(pd, f'p{i}.json'))
    assert got == [True, False, False] and 'paused (kit pause): flags only, no fixes' in capsys.readouterr().out
    lk = osp.join(sv.paths.kit_path('cache', create=True), 'supervise-sweep.lock')   # an orphaned sweep child: another process (POSIX locks are per process)
    kid = subprocess.Popen([sys.executable, '-c', 'import sys; sys.path[:0] = [sys.argv[2]]; from _kit import locks; locks.try_hold(sys.argv[1]); print(1, flush=True); sys.stdin.read()',
                            lk, sv.paths.KITLIB], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert kid.stdout.readline().strip() == '1'
        assert sv.server_sweep() == 3 and capsys.readouterr().out.strip() == 'skipped: another sweep runs' and len(got) == 3
    finally:
        kid.stdin.close()
        kid.wait(10)


def test_mac_sweep_lock_removed_after_and_stale_taken(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv.sys, 'platform', 'darwin')
    monkeypatch.setattr(sv, '_server_sweep', lambda j: 0)
    lk = osp.join(sv.paths.kit_path('cache', create=True), 'supervise-sweep.lock')
    assert sv.server_sweep() == 0 and not osp.exists(lk)
    open(lk, 'w').close()
    os.utime(lk, (time.time() - 1000,) * 2)   # a crashed sweep's file: stale after 900 s
    assert sv.server_sweep() == 0 and not osp.exists(lk)
    open(lk, 'w').close()
    assert sv.server_sweep() == 3 and osp.exists(lk)


def test_ram_cleanup_timeout_flags(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    from _kit import proc
    sw = sv.Sweep(time.time(), {}, True, 'server')
    sw.pct, sw.stale = 99, []
    monkeypatch.setattr(sv, 'tracking', lambda: {})
    monkeypatch.setattr(sw, 'bounded', lambda skill, a: [])
    monkeypatch.setattr(sv.proc, 'run_exe', lambda *a, **k: proc.ExeResult(-1, '', '', timed_out=True))
    import _kit.tracker as ktr
    from bossy.lib import kit_admin
    monkeypatch.setattr(ktr, 'flush_outbox', lambda: [])
    monkeypatch.setattr(kit_admin, 'weekly_tests', lambda idle: [])
    sv.sec_tracker_checks(sw)
    assert [f['what'] for f in sw.flags if f['level'] == 'WATCH'] == ['RAM 99%: bossy.py cleanup timed out']


def test_old_autofix_cron_names_the_new_prompt(kit_env, capsys):
    from bossy.lib import supervise as sv, sessions
    assert sv.supervise(auto_fix=True, brief=True) == 2
    o = capsys.readouterr().out.strip()
    assert '\n' not in o and o.startswith('WATCH · heartbeat cron prompt is old') and sessions.beat_prompt() in o and '-AutoFix -Brief' not in sessions.beat_prompt()


def test_sweep_state_write_keeps_a_beat_and_an_ack_made_during_it(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv, 'next_beat', lambda sw: (15, 'base'))
    monkeypatch.setattr(sv, 'sec_dashboard', lambda sw: sw.state.update(pageAt='x'))
    old = {'coordAt': '2026-12-07T08:00:00Z', 'acks': {}}
    sw = sv.Sweep(time.time(), dict(old), True, 'server')
    with open(sv.state_file(), 'w', encoding='utf-8') as fh:   # the heartbeat and an -Ack wrote while the sweep ran
        json.dump({'coordAt': sv.paths.kit_stamp(), 'acks': {'disk 9': {'at': sv.paths.kit_stamp()}}}, fh)
    sv._finish(sw, sw.state, sw.now, True)
    st = sv.jsonio.read_json(sv.state_file())
    assert st['coordAt'] != old['coordAt'] and 'disk 9' in st['acks'] and st['report']


def act(what, kind=''):
    return {'level': 'ACT', 'what': what, 'action': 'do it', **({'kind': kind} if kind else {})}


def test_coordinator_act_wakes_twice_then_red(kit_env):
    st = {}
    assert len(tk.update_acts(st, [act('step failed: run r1 step build:A')], 0, {'workflows'})) == 1
    assert len(tk.update_acts(st, [act('step failed: run r1 step build:A')], 300, {'workflows'})) == 1
    f = act('step failed: run r1 step build:A')
    assert tk.update_acts(st, [f], 600, {'workflows'}) == [] and f['red'] is True
    assert tk.update_acts(st, [], 900, {'workflows'}) == [] and st['wake'] == {}   # gone -> dropped


def test_owner_act_rechecked_every_n_hours(kit_env):
    st, d = {}, act('DECISION dec-1 (blocking, oldest 3 min): ship?', 'DECISION')
    assert len(tk.update_acts(st, [d], 0, {'decisions'}, owner_recheck_hours=2)) == 1
    assert tk.update_acts(st, [dict(d)], 3600, {'decisions'}, owner_recheck_hours=2) == []
    assert len(tk.update_acts(st, [dict(d)], 7300, {'decisions'}, owner_recheck_hours=2)) == 1
    assert not st['wake'][tk.flag_key(d['what'])]['red']


def test_watch_never_wakes_and_unrun_section_keeps_act(kit_env):
    st = {}
    assert tk.update_acts(st, [{'level': 'WATCH', 'what': 'x', 'action': 'y'}], 0, {'board'}) == []
    tk.update_acts(st, [act('kit tests failed: 3 checks')], 0, {'kit tests'}, {tk.flag_key('kit tests failed: 3 checks'): 'kit tests'})
    assert tk.update_acts(st, [], 300, {'board'}) == [] and len(st['wake']) == 1   # heavy section did not run: kept
    tk.update_acts(st, [], 600, {'kit tests'})
    assert st['wake'] == {}


def test_flag_key_sorts_lists_and_numbers():
    assert tk.flag_key('DECISION b, a (12 min)') == tk.flag_key('decision a, b (7 min)')


def test_wake_file_and_waiter(kit_env):
    assert tk.write_wake([]) is None and tk.read_wake() == (0, [])
    out = []
    tk.write_wake(['[ACT] a -> b'])   # a wake past the waiter's since: no thread, no sleep
    out.append(tk.wait(poll=0.05, max_seconds=10, since=0, out=out.append))
    assert out[0] == '[ACT] a -> b' and out[1].startswith('WAKE seq 1') and out[-1] == 0
    assert not osp.exists(tk.waiter_file())


def test_waiter_expires(kit_env):
    out = []
    assert tk.wait(poll=0.05, max_seconds=0.2, out=out.append) == 0 and out[-1].startswith('WAITER expired')


def test_reap_guard_land_queue(kit_env):
    st = {'held': {'kit-land': {'agent': 'kitty-7', 'session': 's7'}}, 'waiting': [{'lock': 'kit-land', 'agent': 'kitty-8', 'session': 's8', 'at': '2026-12-04T01:00:00Z'}]}
    land = sr.land_agents(st)
    assert not sr.reap_ok({'name': 'kitty-7'}, land) and not sr.reap_ok({'name': 'x', 'session': 's8'}, land)
    assert sr.reap_ok({'name': 'devy-1'}, land)
    assert not sr.reap_ok({'name': 'devy-1'}, land, pid=os.getpid(), made='2001-01-01T00:00:00Z')   # PID reuse: another start
    # a subagent's shell (name 'kitty', no session) working in the land holder's or a live board row's worktree stays
    st['held']['kit-land']['dir'] = 'D:\\wt\\kitty-7'
    keep = sr.held_dirs([{'status': 'working', 'worktrees': ['D:/wt/devy-2']}, {'status': 'left', 'worktrees': ['D:/wt/old']}], st)
    assert not sr.reap_ok({'name': 'kitty'}, land, cmd='cd /d/wt/kitty-7 && python -X utf8 kitlib/tests/kit_tests.py', dirs=keep)
    assert not sr.reap_ok({'name': 'kitty'}, land, cmd='python D:/wt/devy-2/kitlib/tests/kit_tests.py', dirs=keep)
    for c in ("cd '/d/wt/kitty-7' && python kitlib/tests/kit_tests.py", 'cd /d/wt/kitty-7;python x.py', 'x=$(cd /d/wt/kitty-7&&pwd)',
              'a >/d/wt/kitty-7/log', 'pushd /D/WT/KITTY-7>nul'):
        assert not sr.reap_ok({'name': 'kitty'}, land, cmd=c, dirs=keep), c
    assert sr.reap_ok({'name': 'kitty'}, land, cmd='cd /d/wt/kitty-70 && python x.py', dirs=keep)
    assert sr.reap_ok({'name': 'kitty'}, land, cmd='cd /d/wt/old && python x.py', dirs=keep)


def test_leave_stops_only_own_shells(kit_env, tmp_path, monkeypatch):
    import datetime
    tx, other = str(tmp_path / 'p' / 'agent-a1.jsonl'), str(tmp_path / 'p' / 'agent-b2.jsonl')
    now = datetime.datetime.now(datetime.timezone.utc)
    cli = {'pid': 1, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude'}
    sh = lambda pid, cmd, age=0: {'pid': pid, 'ppid': 1, 'name': 'bash.exe', 'cmd': f"bash -c eval '{cmd}'", 'created': now - datetime.timedelta(minutes=age)}
    procs = [cli, sh(11, 'python own.py'), sh(12, 'cd /d/wt/land-1 && python kitlib/tests/kit_tests.py'), sh(13, 'python D:/wt/devy-2/x.py'),
             sh(14, 'python before.py', age=30), sh(15, 'python theirs.py')]
    hits = {str(p): {'file': tx, 'bg': True} for p in (11, 12, 13, 14)} | {'15': {'file': other, 'bg': True}}
    me = {'agent': 'kitty-9', 'session': 's9', 'transcript': tx, 'joined': (now - datetime.timedelta(minutes=10)).isoformat()}
    board = [dict(me, status='left'), {'agent': 'devy-2', 'session': 's2', 'status': 'working', 'transcript': other, 'worktrees': ['D:/wt/devy-2']}]
    land = {'held': {'kit-land': {'agent': 'kitty-1', 'session': 's1', 'dir': 'D:\\wt\\land-1'}}}
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: True)
    killed = []
    sr.stop_left_shells(me, procs=procs, hits=hits, kill=killed.append, board=board, land_state=land)
    assert killed == [11]   # land holder's dir, another row's worktree, older than the join, another transcript: kept
    killed.clear()
    board.append({'agent': 'kitty-10', 'session': 's10', 'status': 'working', 'transcript': tx})   # a shared transcript
    sr.stop_left_shells(me, procs=procs, hits=hits, kill=killed.append, board=board, land_state=land)
    assert killed == [] and sr.stop_left_shells(dict(me, session=''), procs=procs, hits=hits, kill=killed.append, board=[]) == []
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: made is None)   # pid 11 reused since its start
    assert sr.stop_left_shells(me, procs=procs, hits=hits, kill=killed.append, board=board[:2], land_state=land) == [] and killed == []
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: True)
    monkeypatch.setattr(sr, '_transcript_root', lambda kind: {'dir': str(tmp_path / 'p')})   # tx is the coordinator's transcript
    assert sr.stop_left_shells(me, procs=procs, hits=hits, kill=killed.append, board=board[:2], land_state=land) == [] and killed == []


def test_leave_shell_by_holder_process_and_unshared_command(kit_env, monkeypatch):
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    tx = 'D:/p/s/agent-a1.jsonl'
    procs = [{'pid': 1, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude'}, {'pid': 2, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude'},
             {'pid': 11, 'ppid': 1, 'name': 'bash.exe', 'cmd': "bash -c 'python x.py'", 'created': now}]
    me = {'agent': 'kitty-9', 'session': 's9', 'transcript': tx, 'joined': (now - datetime.timedelta(minutes=5)).isoformat()}
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: True)
    monkeypatch.setattr(sr, '_transcript_root', lambda kind: {'dir': 'D:/p'})
    go = lambda e, h: (lambda k: (sr.stop_left_shells(e, procs=procs, hits={'11': h}, kill=k.append, board=[]), k)[1])([])  # noqa: E731
    assert go(dict(me, holderPid=1), {'file': tx, 'bg': True}) == [11]   # child of its holder: stopped
    assert go(dict(me, holderPid=2), {'file': tx, 'bg': True}) == []     # another agent process's shell
    assert go(dict(me, holderPid=1), {'file': tx, 'bg': True, 'shared': True}) == []   # same command in another transcript
    assert go(dict(me, holderPid=77), {'file': tx, 'bg': True}) == [11]   # holder is no agent CLI: transcript match decides


def test_shell_transcripts_flag_a_shared_command(kit_env, tmp_path, monkeypatch):
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    line = lambda: json.dumps({'timestamp': now.isoformat().replace('+00:00', 'Z'), 'message': {'content': [  # noqa: E731
        {'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'python -X utf8 long_job.py --all', 'run_in_background': True}}]}})
    monkeypatch.setattr(sr, '_transcript_root', lambda kind: {'dir': str(tmp_path), 'filter': '*.jsonl'})
    (tmp_path / 'a.jsonl').write_text(line() + '\n', encoding='utf-8')
    want = {'11': {'cmd': 'python -X utf8 long_job.py --all', 'created': now}}
    assert sr.find_shell_transcripts(want)['11']['shared'] is False
    (tmp_path / 'b.jsonl').write_text(line() + '\n', encoding='utf-8')
    assert sr.find_shell_transcripts(want)['11']['shared'] is True


@pytest.mark.real
def test_land_kept_while_dir_tests_run(tmp_path):
    from bossy.lib import kit_admin
    (tmp_path / 'kitlib' / 'tests').mkdir(parents=True)
    assert not kit_admin.dir_tests_running(str(tmp_path))
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)', str(tmp_path / 'kitlib' / 'tests' / 'kit_tests.py')])   # hidden-ok: the runner's console
    try:
        h = {'graceLeft': 3, 'graceMin': 10}
        assert kit_admin.dir_tests_running(str(tmp_path), h) and h['graceLeft'] is None
    finally:
        p.kill()
        p.wait(5)


def test_train_order_alone_and_after():
    from bossy.lib import kit_admin as ka
    e = [{'branch': 'kit/a', 'at': '1', 'after': ['kit/c']}, {'branch': 'kit/b', 'at': '2'}, {'branch': 'kit/c', 'at': '3'}, {'branch': 'kit/d', 'at': '0', 'after': ['kit/gone']}]
    assert [x['branch'] for x in ka.train_order(e)] == ['kit/d', 'kit/b', 'kit/c', 'kit/a']   # an unboarded dep is ignored
    assert [x['branch'] for x in ka.next_train(e + [{'branch': 'kit/split', 'at': '9', 'alone': True}])] == ['kit/split']


def test_train_bisect_blames_only_the_culprit():
    from bossy.lib import kit_admin as ka
    e = [{'b': n, 'areas': ar} for n, ar in (('a', {'x'}), ('b', {'y'}), ('c', {'x'}), ('d', {'x'}), ('e', {'x'}))]
    runs = []

    def retest(sub, areas, bad='d'):
        runs.append([x['b'] for x in sub])
        return set(areas) if any(x['b'] == bad for x in sub) else set()
    assert ka.train_bisect(e, {'x'}, lambda x: x['areas'], retest)['b'] == 'd' and all('b' in r for r in runs)   # y-only branch always kept
    assert ka.train_bisect(e, {'x'}, lambda x: x['areas'], lambda s, a: set(a)) is None   # fails without any suspect: main red, nobody bounced
    assert ka.train_bisect(e, {'z'}, lambda x: x['areas'], retest) is None


def test_red_areas_reuse_green_of_untouched_tree(tmp_path):
    from bossy.lib import kit_admin as ka
    recs = [{'tree': 'T0', 'areas': {'a': 'pass', 'b': 'pass', 'c': 'fail'}}]
    diff = lambda t1, t2: (0, ['skills/x.py'])   # main or another boarded branch changed x.py, which area b covers
    assert ka._red_areas(str(tmp_path), ['a', 'b', 'c'], {'skills/x.py': ['b']}, 'T1', recs=recs, diff=diff) == ['b', 'c']
    assert ka._red_areas(str(tmp_path), ['a'], {}, 'T0', recs=recs, diff=diff) == []
    assert ka._red_areas(str(tmp_path), ['a'], {}, 'T0', recs=[{**recs[0], 'reused': ['a']}], diff=diff) == ['a']   # a copied pass is no run
    (tmp_path / 'kitlib' / 'tests' / 'core').mkdir(parents=True)
    (tmp_path / 'kitlib' / 'tests' / 'core' / 'test_a.py').write_text("f = kitfn('crafty.lib.gate', 'x')\nfrom _kit import clock, paths\n", encoding='utf-8')
    for f, red in (('kitlib/crafty/lib/gate.py', ['a']), ('kitlib/_kit/paths.py', ['a']), ('kitlib/crafty/lib/wt.py', [])):   # a module the test imports by name
        assert ka._red_areas(str(tmp_path), ['a'], {}, 'T1', recs=recs, diff=lambda t1, t2: (0, [f])) == red, f
    unmapped = lambda t1, t2: (0, ['kitlib/crafty/lib/wt.py'])   # a rebase brought a kit file the pick never mapped
    assert ka._red_areas(str(tmp_path), ['a'], {}, 'T1', recs=recs, diff=unmapped, strict=True) == ['a']
    assert ka._red_areas(str(tmp_path), ['a'], {'kitlib/crafty/lib/wt.py': ['b']}, 'T1', recs=recs, diff=unmapped, strict=True) == []
    hit = lambda f: ['a', 'x']   # the blast-radius pick of the unmapped file: only the areas it hits re-run, the rest are reused
    assert ka._red_areas(str(tmp_path), ['a', 'b'], {}, 'T1', recs=[{'tree': 'T0', 'areas': {'a': 'pass', 'b': 'pass'}}], diff=unmapped, strict=True, pick=hit) == ['a']
    assert ka._red_areas(str(tmp_path), ['b'], {}, 'T1', recs=[{'tree': 'T0', 'areas': {'b': 'pass'}}], diff=unmapped, strict=True, pick=lambda f: None) == ['b']   # a failed pick blocks


def test_reusable_areas_picks_unmapped_file(monkeypatch):
    from _kit import paths
    from bossy.lib import kit_admin as ka
    root, seen = os.path.dirname(paths.KITLIB), {}
    monkeypatch.setattr(ka, 'branch_receipts', lambda br: [{'fileAreas': {}}])
    monkeypatch.setattr(ka, '_red_areas', lambda r, need, fa, tree, strict, pick: seen.update(a=pick('kitlib/bossy/lib/kit_admin.py'), b=pick('kitlib/bossy/lib/kit_admin.py'),
                                                                                             hub=pick('kitlib/bossy/kitbag.py'), edited=pick('kitlib/bossy/kitbag_x.py')) or [])
    monkeypatch.syspath_prepend(os.path.join(paths.KITLIB, 'bossy'))
    import kitbag
    fl = kitbag.plugin('flow')
    real = fl.pick_areas   # the hub's hunks faked: no live git diff decides the case
    hunks = {'kitlib/bossy/kitbag.py': ([], []), 'kitlib/bossy/kitbag_x.py': (['area-x'], [])}
    monkeypatch.setattr(fl, 'pick_areas', lambda kit, data, texts, f, mb, **k: hunks[f] if f in hunks else real(kit, data, texts, f, mb, **k))
    assert ka.reusable_areas(root, ['x'], 'T', 'kit/none') == ['x']
    assert 'supervise-tick' in seen['a'] and seen['a'] == seen['b']   # the unmapped file's blast radius, from one loaded model
    assert seen['hub'] is None and seen['edited'] == ['area-x']   # an unchanged hub picks no area (no hunk since the merge-base): unknown, blocks reuse


def test_lander_red_accepts_a_reusable_area(monkeypatch):
    from bossy.lib import kit_admin as ka
    monkeypatch.setattr(ka, '_git', lambda *a, root=None: (0, ['x.py']))
    monkeypatch.setattr(ka, '_git1', lambda *a, root=None: 'T')
    monkeypatch.setattr(ka, 'receipt_cover', lambda br, pb: ([], ['a', 'b'], {}, []))
    monkeypatch.setattr(ka, '_red_areas', lambda *a, **k: ['a', 'b'])
    monkeypatch.setattr(ka, 'reusable_areas', lambda root, areas, tree, br: ['a'])   # kit_tests.py's reuse rule keeps `a`
    assert ka.lander_red('w', 'kit/x') == (['b'], [])


def test_land_wait_is_no_step_time(kit_env, monkeypatch):
    from _kit import gate
    from bossy.lib import kit_admin as ka, sessions, util
    with open(gate.lock_file(), 'w', encoding='utf-8') as fh:
        json.dump({'held': {'kit-land': {'lock': 'kit-land', 'agent': 'k1', 'session': 's1'}}, 'waiting': [{'lock': 'kit-land', 'agent': 'k2', 'session': 's2'}]}, fh)
    from _kit import paths
    now = paths.kit_stamp()
    ka.train_state(lambda s: s.update(boarded=[{'agent': 'k3', 'session': 's3', 'branch': 'kit/k3'}],
                                      trains=[{'id': 't', 'at': 't', 'branches': [{'agent': 'k4', 'session': 's4', 'result': 'LANDED', 'at': now}]}]))
    assert ka.land_waiting('k2', 's2') is True and ka.land_waiting('k3', 's3') is True and not ka.land_waiting('k1', 's1')   # the solo holder works
    assert ka.land_waiting('k4', 's4') == now   # landed: step time counts again from the train's word
    monkeypatch.setattr(util, 'fparam', lambda k, *a, **kw: 2.0)
    monkeypatch.setattr(util, 'checkpoint', lambda *a: {'updated': '2026-01-01T00:00:00Z'})
    m = {'agent': 'k2', 'joined': '2026-01-01T00:00:00Z', 'run': 'r'}
    assert sessions.step_age_handoff(m, 's2') is None and 'HANDOFF' in sessions.step_age_handoff(dict(m, agent='k1'), 's1')
    assert sessions.step_age_handoff(dict(m, agent='k4'), 's4') is None


@pytest.mark.parametrize('guard', ['', 'pid', 'tests', 'nocap', 'alone'])
def test_land_turn_over_hold_cap_goes_to_line_end(kit_env, monkeypatch, guard):
    """Over kitTests.landHoldMinutes with a waiter: to the line's end; kept: the train (pid), a running kit_tests, cap 0, nobody waiting."""
    from _kit import gate, paths
    from bossy.lib import kit_admin as ka, util
    old, now, sent = '2026-01-01T00:00:00Z', paths.kit_stamp(), []
    held = {'lock': 'kit-land', 'agent': 'k1', 'holder': 'k1', 'session': 's1', 'at': old, 'seen': now, **({'pid': os.getpid()} if guard == 'pid' else {})}
    waiting = [] if guard == 'alone' else [{'lock': 'kit-land', 'agent': 'k2', 'holder': 'k2', 'session': 's2', 'at': old, 'seen': now}]
    with open(gate.lock_file(), 'w', encoding='utf-8') as fh:
        json.dump({'held': {'kit-land': held}, 'waiting': waiting}, fh)
    monkeypatch.setattr(gate, 'lock_holder_ok', lambda *a, **kw: True, raising=False)
    from crafty.lib import supervise_report
    monkeypatch.setattr(supervise_report, 'send_board_msg', lambda *a: sent.append(a))
    monkeypatch.setattr(ka, 'dir_tests_running', lambda *a, **kw: guard == 'tests')
    if guard == 'nocap':
        fp = util.fparam
        monkeypatch.setattr(util, 'fparam', lambda k, *a, **kw: 0 if k == 'kitTests.landHoldMinutes' else fp(k, *a, **kw))
    line = ka.update_land('sweep', 'k3', 's3')
    if guard:
        assert line[0].get('holder') == 'k1' and not any('LAND REQUEUED' in str(a) for a in sent)
    else:
        assert [x.get('holder') for x in line] == ['k2', 'k1'] and line[1].get('requeued') == 1
        assert any('LAND REQUEUED' in str(a) and 'k1' in a for a in sent) and any('LAND HELD' in str(a) and 'k2' in a for a in sent)


def test_land_take_needs_the_board_session(kit_env):
    """board_session_refusal: land take / board -Session is the agent's live board SESSION; no live board row: no check."""
    from _kit import paths
    from bossy.lib import kit_admin as ka
    with open(osp.join(paths.kit_path('board', create=True), 'k9.json'), 'w', encoding='utf-8') as fh:
        json.dump({'agent': 'k9', 'session': 'k9-abc12345', 'status': 'working'}, fh)
    assert ka.board_session_refusal('k9', 'k9-abc12345') == '' and ka.board_session_refusal('k8', 's1') == ''
    assert 'pass -Session k9-abc12345' in ka.board_session_refusal('k9', 's21720')


def test_land_log_row_without_queue_entry_is_gone(kit_env):
    """A land acquire row whose agent left the lock state (land release found nothing) is stale, not a live hold."""
    from _kit import gate, leases, paths
    with open(gate.lock_file(), 'w', encoding='utf-8') as fh:
        json.dump({'held': {}, 'waiting': []}, fh)
    leases.write_lease_log('acquire', 'land', 'kit-land', {'agent': 'k1', 'session': 's1', 'at': paths.kit_stamp()})
    row = next(r for r in sr.resource_rows() if r['key'] == 'land|kit-land')
    assert row['agents'] == ['k1'] and sr.land_log_gone(row, sr.land_line(sr.lock_state())) == ['k1']
    assert sr.land_log_gone(row, [{'agent': 'k1'}]) == []


@pytest.mark.parametrize('err,calls,code', [('fatal: Could not resolve host: github.com', 3, 0), ('! [remote rejected] HEAD -> main (pre-receive hook declined)', 1, 1),
                                             ('error: RPC failed; HTTP 403 curl 22 The requested URL returned error: 403', 1, 1)])
def test_train_push_retries_a_network_error_only(kit_env, monkeypatch, err, calls, code):
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin as ka
    seen, waits = [], []
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **kw: seen.append(a) or (NS(code=0, out='', err='') if len(seen) == 3 else NS(code=1, out='', err=err)))
    monkeypatch.setattr(ka.time, 'sleep', waits.append)
    r = ka.train_push('wt')
    assert len(seen) == calls and r.code == code and waits == list(ka.PUSH_BACKOFF_SEC[:calls - 1])


def test_train_carries_a_boarded_impact_ok(kit_env, monkeypatch):
    """A boarded impactOk rides its own train and reaches the push as KIT_IMPACT_OK."""
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin as ka
    kept = [{'branch': 'kit/a', 'files': ['a.py']}, {'branch': 'kit/b', 'files': ['b.py'], 'impactOk': 'dec-1'}]
    assert ka.train_impact_ok(kept, ['x', 'y'], {'a.py': ['x'], 'b.py': ['y']}) == ('dec-1', ['x'])
    assert ka.train_impact_ok(kept[:1], ['x'], {'a.py': ['x']}) == ('', ['x'])
    assert [e['branch'] for e in ka.next_train(kept)] == ['kit/b']   # an owner skip rides alone
    envs = []
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **kw: envs.append(kw.get('env')) or NS(code=0, out='', err=''))
    ka.train_push('wt', 'dec-1')
    assert envs[0]['KIT_IMPACT_OK'] == 'dec-1'


def test_push_gate_areas_bisect_to_the_culprit(kit_env):
    """A refused push names red areas: every branch is a suspect; only the one that turns them red bounces, main red bounces none."""
    from bossy.lib import kit_admin as ka
    txt = 'IMPACT      no green kit-tests run of this tree for area(s) supervise-flags, supervise-owner-of: python -X utf8 kitlib/tests/kit_tests.py'
    gated = ka.gate_areas(txt)
    assert gated == ['supervise-flags', 'supervise-owner-of'] and ka.gate_areas('! [rejected] main (fetch first)') == []
    a, b, c = ({'branch': f'kit/{x}'} for x in 'abc')
    red = lambda es, ar: set(ar) if b in es else set()
    assert ka.train_bisect([a, b, c], gated, lambda e: set(gated), red) is b


@pytest.mark.real
def test_train_build_bounces_a_conflict_and_status(kit_env, monkeypatch, capsys, origin_clone):
    from bossy.lib import kit_admin as ka
    g = lambda d, *a: git(d, *a).stdout.strip()
    _, w = origin_clone()
    g(w, 'checkout', '-q', '-b', 'main')
    (w / 'f.txt').write_text('base\n')
    g(w, 'add', '.'), g(w, 'commit', '-qm', 'base'), g(w, 'push', '-q', 'origin', 'main')
    heads = {}
    for b, txt in (('kit/a', 'a\n'), ('kit/b', 'b\n'), ('kit/c', None)):
        g(w, 'checkout', '-q', '-b', b, 'origin/main')
        (w / ('f.txt' if txt else 'c.txt')).write_text(txt or 'c\n')
        g(w, 'add', '.'), g(w, 'commit', '-qm', b)
        heads[b] = g(w, 'rev-parse', 'HEAD')
    ents = [{'branch': b, 'head': h} for b, h in heads.items()]
    out = ka.train_build(str(w), ents)
    assert [e['branch'] for e, _ in out] == ['kit/b'] and 'conflict' in out[0][1]   # b conflicts with a: only b bounces
    assert ents[2]['files'] == ['c.txt'] and g(w, 'rev-parse', 'HEAD') == ents[2]['tip'] and g(w, 'show', 'HEAD~1:f.txt') == 'a'
    for b, f, txt, frm in (('kit/p', 'p.txt', 'one\n', 'origin/main'), ('kit/q', 'q.txt', 'q\n', None), ('kit/p', 'p.txt', 'two\n', 'p')):
        g(w, 'checkout', '-q', *(['-B', b, frm] if frm == 'origin/main' else ['-b', b] if not frm else [b]))
        (w / f).write_text(txt)
        g(w, 'add', '.'), g(w, 'commit', '-qm', f'{b} {txt.strip()}')
        heads[b] = g(w, 'rev-parse', 'HEAD')
    st = [{'branch': 'kit/p', 'head': heads['kit/p']}, {'branch': 'kit/q', 'head': heads['kit/q']}]   # q stacked on p's first commit (-After)
    assert ka.train_build(str(w), st) == [] and st[1]['files'] == ['q.txt'] and len(st[1]['commits']) == 1   # p's first commit is not picked again
    ka.train_state(lambda s: s.update(boarded=[dict(ents[0], agent='k', session='s', dir=str(w), at='2026-12-04T10:00:00Z')],
                                      trains=[{'at': '2026-12-04T08:00:00Z', 'minutes': 3, 'branches': [{'branch': 'kit/a', 'result': 'BOUNCED', 'why': 'red'},
                                                                                                      {'branch': 'kit/z', 'result': 'LANDED', 'sha': 'old'}]},
                                              {'at': '2026-12-04T09:00:00Z', 'minutes': 3, 'branches': [{'branch': 'kit/z', 'result': 'BOUNCED', 'why': 'conflict'}]}]))
    lines = ka.train_lines()   # newest line per branch: a boarded branch shows no older result
    assert any(x.startswith('BOARDED #1 k kit/a') for x in lines) and [x.split(' (')[0] for x in lines if not x.startswith('BOARDED')] == ['BOUNCED kit/z conflict'], lines
    dirs, brs = ka.land_busy()
    assert osp.normcase(str(w)) in dirs and {'kit/a', ka.TRAIN_BRANCH} <= brs
    rf = osp.join(ka.main_path('work'), 'impact', 'kit-a.json')
    os.makedirs(osp.dirname(rf), exist_ok=True)
    with open(rf, 'w', encoding='utf-8') as fh:
        json.dump({'receipts': [{'files': {'x.py': 'b1'}, 'fileAreas': {'x.py': ['sessions']}, 'areas': ['sessions']}]}, fh)
    assert ka.receipt_cover('kit/a', {'x.py': 'b1', 'y.py': 'b2'})[1:] == (['sessions'], {'x.py': ['sessions']}, ['y.py'])
    g(w, 'checkout', '-q', '-f', 'kit/c')
    assert ka.lander_red(str(w), 'kit/c') == ([], ['c.txt'])   # no receipt: not ready
    with monkeypatch.context() as mp:   # impact_gate: a file back at its base blob, or added then deleted, has no net diff (impact-diff skips it)
        mp.setattr(ka, '_root', lambda: str(w))
        assert ka.impact_gate('commit', {'f.txt': g(w, 'rev-parse', 'origin/main:f.txt'), 'gone.py': ''}) == []
        assert any(x.startswith('IMPACT') for x in ka.impact_gate('commit', {'f.txt': g(w, 'rev-parse', 'kit/a:f.txt')}))
    g(w, 'checkout', '-q', '-f', 'kit/q')
    assert sorted(ka.lander_red(str(w), 'kit/q', ['kit/p', ''])[1]) == ['p.txt', 'q.txt']   # p not boarded: the full diff
    keep = ka.train_state().get('boarded')
    ka.train_state(lambda s: s.update(boarded=[{'branch': 'kit/p', 'head': heads['kit/p']}]))
    assert ka.lander_red(str(w), 'kit/q', ['kit/p'])[1] == ['q.txt']   # -After a boarded producer: its own files
    ka.train_state(lambda s: s.update(boarded=keep))
    g(w, 'checkout', '-q', '-f', 'kit/c')
    assert ka.land_board('k', 's', str(w), 'kit/c', [], False) == 1 and 'kit/c' not in {e['branch'] for e in ka.train_state()['boarded']}
    monkeypatch.setenv('KIT_ORG_TERMS', 'acme')
    g(w, 'checkout', '-q', '-B', 'kit/o', 'origin/main')
    (w / 'o.txt').write_text('acme\n')
    g(w, 'add', '.'), g(w, 'commit', '-qm', 'o')
    capsys.readouterr()
    assert ka.land_board('k', 's', str(w), 'kit/o', [], False) == 1 and 'org term' in capsys.readouterr().out   # refused before it boards
    assert 'kit/o' not in {e['branch'] for e in ka.train_state()['boarded']}
    with monkeypatch.context() as mp:   # boarded: the wake-up line names the inbox push, never a Monitor
        mp.setenv('KIT_ORG_TERMS', 'zzqq')
        mp.setattr(ka, 'lander_red', lambda *a: ([], [])), mp.setattr(ka, 'ensure_conductor', lambda: '')
        capsys.readouterr()
        assert ka.land_board('k', 's', str(w), 'kit/o', [], False) == 0
        out = capsys.readouterr().out
        assert 'LAND BOARDED' in out and 'a board msg wakes you' in out and 'Monitor or poll needed' in out and 'arm a Monitor' not in out
        ka.train_state(lambda s: s.update(boarded=[x for x in s['boarded'] if x['branch'] != 'kit/o']))
    spawned = []   # land conduct by hand: the stop clears, the detached conductor starts (never in the caller's shell)
    monkeypatch.delenv(ka.CONDUCTOR_ENV, raising=False)
    monkeypatch.setattr(ka, 'ensure_conductor', lambda: spawned.append(1) or ' (conductor started)')
    ka.train_state(lambda s: s.update(stopped={'why': 'x'}, run={}))
    assert ka.land('conduct') == 0 and spawned and 'stopped' not in ka.train_state()
    g(w, 'push', '-q', 'origin', f"{ents[2]['tip']}:main")   # a and c land as cherry-picks (new shas): their boarded entries are stale
    monkeypatch.setattr(ka, 'main_root', lambda: str(w))
    ka.train_state(lambda s: s.update(boarded=[dict(e, agent=e['branch'][-1]) for e in ents], stopped={'why': 'x'}))
    assert [ka.on_main(e, str(w)) for e in ents] == [True, False, True]
    assert not ka.on_main(dict(ents[0], head='0' * 40), str(w)) and not ka.on_main(dict(ents[0], head=''), str(w))   # unknown head: kept
    assert ka.land_unboard() == 0 and [e['branch'] for e in ka.train_state()['boarded']] == ['kit/b'] and ka.train_state()['stopped']
    told = []
    monkeypatch.setattr(ka, '_notify', lambda e, t: told.append((e.get('agent'), t)))
    assert ka.land_unboard('b', 'org term') == 0 and not ka.train_state()['boarded'] and 'stopped' not in ka.train_state()   # empty: the stop goes
    row = ka.train_state()['trains'][-1]['branches'][-1]   # never silent: a BOUNCED line with the why, the owner told
    assert (row['branch'], row['result']) == ('kit/b', 'BOUNCED') and 'org term' in row['why'] and told[0][0] == 'b' and told[0][1].startswith('BOUNCED kit/b')
    g(w, 'checkout', '-q', '-B', 'redo', 'origin/main')
    (w / 'f.txt').write_text('b, redone\n')
    g(w, 'commit', '-qam', 'kit/b'), g(w, 'push', '-q', 'origin', 'redo:main'), g(w, 'fetch', '-q')
    assert ka.on_main(ents[1], str(w))   # re-made on a moved main (other patch): same subject and files


def test_train_test_runs_kitlib_runner_and_stops_with_stderr(kit_env, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin as ka
    seen = []
    monkeypatch.setattr(ka.proc, 'run_exe', lambda exe, args, **k: seen.append(args[2]) or NS(code=2, out='', err="python: can't open file 'x'"))
    with pytest.raises(ka.TrainStop, match="can't open file"):
        ka.train_test(str(tmp_path), ['a'])
    assert seen == [osp.join(str(tmp_path), 'kitlib', 'tests', 'kit_tests.py')]
    lf = osp.join(ka.main_path('logs'), 'kit-tests-areas.jsonl')   # a torn row (a writer cut mid-line) keeps the train
    os.makedirs(osp.dirname(lf), exist_ok=True)
    with open(lf, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'branch': ka.TRAIN_BRANCH, 'areas': {'a': 'pass', 'b': 'fail'}}) + '\n{"branch": "kit/x", "are\n')
    monkeypatch.setattr(ka.proc, 'run_exe', lambda exe, args, **k: NS(code=1, out='', err=''))
    assert ka.train_test(str(tmp_path), ['a', 'b']) == {'b'}


def test_train_and_reuse_count_an_area_as_the_push_gate_does(kit_env, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin as ka
    real_run = ka.proc.run_exe
    lf = osp.join(ka.main_path('logs'), 'kit-tests-areas.jsonl')
    os.makedirs(osp.dirname(lf), exist_ok=True)
    with open(lf, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'tree': 'T1', 'branch': 'kit/a', 'areas': {'a': 'pass'}}) + '\n')   # a ran green on branch a alone
    rc = {'files': {'d.md': 'b1', 'x.py': 'b2'}, 'fileAreas': {'d.md': [], 'x.py': ['a']}, 'areas': ['a']}   # branch b brought d.md
    monkeypatch.setattr(ka, 'branch_receipts', lambda br: [rc])
    monkeypatch.setattr(ka, '_git', lambda *a, **k: (0, ['d.md']))   # T1 vs the train tree T2
    monkeypatch.setattr(ka, '_git1', lambda *a, **k: 'T2')
    monkeypatch.setattr(ka, 'push_blobs', lambda base, head, root=None: dict(rc['files']))
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=0, out='{"areas": ["a"]}', err=''))
    wt = str(tmp_path)
    assert ka._red_areas(wt, ['a'], rc['fileAreas'], 'T2') == []   # the bare pick reused a ...
    assert ka._red_areas(wt, *ka.receipt_cover(ka.TRAIN_BRANCH, rc['files'])[1:3], 'T2') == ['a']   # ... the gate does not
    assert ka.train_areas(wt, local=True) == (['a'], rc['fileAreas'])   # the train runs it on the merged tree
    assert ka.reusable_areas(wt, ['a'], 'T2', ka.TRAIN_BRANCH) == []   # and kit_tests --area runs it, never copies the pass
    rs = [{'files': {'skills/x/SKILL.md': 's1', 'kitlib/y.py': 'y1'}, 'fileAreas': {'skills/x/SKILL.md': [], 'kitlib/y.py': ['a']}, 'areas': ['a', 'b']},
          {'files': {'kitlib/y.py': 'y1'}, 'fileAreas': {'kitlib/y.py': ['a']}, 'areas': ['a']}]   # a newer one-file receipt drops SKILL.md
    with open(lf, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'tree': 'T1', 'branch': 'kit/b', 'areas': {'b': 'pass'}}) + '\n')
    monkeypatch.setattr(ka, 'branch_receipts', lambda br: rs)
    monkeypatch.setattr(ka, '_git', lambda *a, **k: (0, ['skills/x/SKILL.md']))
    monkeypatch.setattr(ka, 'push_blobs', lambda base, head, root=None: dict(rs[0]['files']))
    assert ka.reusable_areas(wt, ['b'], 'T2', 'kit/b') == []   # the gate's per-blob map (the older receipt) still counts
    seen = []   # newest matching run decides, older trees never diffed (500 records x every diff file hung land board and the push)
    recs = [{'tree': 'T0', 'areas': {'a': 'fail'}}, {'tree': 'T1', 'areas': {'a': 'fail'}}, {'tree': 'T2', 'areas': {'a': 'pass'}}]
    assert ka._red_areas(wt, ['a'], {}, 'T9', recs=recs, diff=lambda t1, t2: seen.append(t1) or (0, [])) == [] and seen == ['T2']
    two = [{'tree': 'T0', 'areas': {'a': 'pass'}}, {'tree': 'T1', 'areas': {'a': 'fail'}}]
    assert ka._red_areas(wt, ['a'], {}, 'T9', recs=two, diff=lambda t1, t2: (0, [])) == ['a']   # the newest matching run fails: red
    assert ka._red_areas(wt, ['a'], {'x.py': ['a']}, 'T9', recs=two, diff=lambda t1, t2: (0, ['x.py'] if t1 == 'T1' else [])) == []   # T1 touches a: T0's pass
    own = [{'sha': 'h1', 'clean': True, 'branch': 'kit/a', 'areas': {'a': 'pass', 'b': 'pass', 'c': 'pass'}, 'at': 't1'},
           {'sha': 'h1', 'clean': True, 'branch': 'kit/a', 'areas': {'b': 'fail'}}, {'sha': 'h1', 'clean': False, 'branch': 'kit/a', 'areas': {'d': 'pass'}}]
    assert ka.head_passes('h1', 'kit/a', own) == {'a': 't1', 'c': 't1'} and ka.head_passes('h2', 'kit/a', own) == {}   # newest clean run; a new sha: none
    kept = [{'branch': 'kit/a', 'head': 'h1', 'files': ['x.py']}, {'branch': 'kit/b', 'head': 'h9', 'files': ['y.py']}]
    monkeypatch.setattr(ka, '_git1', lambda *a, **k: 'T5')
    assert ka.train_reuse(wt, kept, ['a', 'c', 'e'], {'x.py': ['a', 'c', 'e'], 'y.py': ['c']}, own) == (['c', 'e'], {'kit/a': ['a']})   # c: two branches, e: never run
    row = ka.area_recs()[-1]
    assert row['tree'] == 'T5' and row['from'] == {'kit/a': 'h1'} and row['fromAreas'] == {'a': 'pass'} and row['areas'] == {}   # old readers see no run
    assert ka._red_areas(wt, ['a'], {}, 'T5', recs=[row]) == [] and ka._red_areas(wt, ['a'], {}, 'T6', recs=[row], diff=lambda t1, t2: (0, [])) == ['a']   # exact tree only
    assert ka._red_areas(wt, ['a'], {}, 'T5', recs=[row], strict=True) == ['a']   # kit_tests reuse never copies it
    kept[1]['files'] = ['kitlib/tests/conftest.py']   # shared test code touches every area: two branches, it runs
    assert ka.train_reuse(wt, kept, ['a'], {'x.py': ['a']}, own) == (['a'], {})
    monkeypatch.setattr(ka.proc, 'run_exe', real_run)   # the train tree's own gate code decides (a real child), not the live clone's
    lib = tmp_path / 'kitlib' / 'bossy' / 'lib'
    lib.mkdir(parents=True)
    (lib / 'kit_admin.py').write_text('def train_areas(wt, local=False):\n    return (["from-train", wt, local], {"x.py": ["b"]})\n', encoding='utf-8')
    assert ka.train_areas(wt) == (['from-train', wt, True], {'x.py': ['b']})
    (lib / 'kit_admin.py').write_text('raise SystemExit(3)\n', encoding='utf-8')
    assert ka.train_areas(wt) == (None, {})   # no result: the train stops


def test_run_train_retries_bisects_bounces_then_pushes(kit_env, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin as ka
    cur, sent, push = [], [], {'code': 0}
    ents = [{'branch': 'kit/a', 'head': 'ha', 'f': ['x.py'], 'agent': 'ka', 'dir': str(tmp_path / 'none')},
            {'branch': 'kit/b', 'head': 'hb', 'f': ['y.py'], 'agent': 'kb', 'dir': str(tmp_path / 'none')}]

    def build(wt, es):
        cur[:] = [e['branch'] for e in es]
        for e in es:
            e.update(tip=e['head'] * 6, files=e['f'])
        return []
    monkeypatch.setattr(ka, '_train_wt', lambda: str(tmp_path))
    monkeypatch.setattr(ka, '_git', lambda *a, **k: (0, []))
    monkeypatch.setattr(ka, '_git1', lambda *a, **k: 'same')
    monkeypatch.setattr(ka, 'train_build', build)
    monkeypatch.setattr(ka, 'train_areas', lambda wt: (['X', 'Y'], {'x.py': ['X'], 'y.py': ['Y']}))
    monkeypatch.setattr(ka, 'train_test', lambda wt, areas: {'X'} & set(areas) if 'kit/a' in cur else set())
    monkeypatch.setattr(ka, '_notify', lambda e, t: sent.append(t.split(':')[0]))
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=push['code'], out='', err='rejected'))
    ka.train_state(lambda s: s.update(boarded=[dict(e) for e in ents]))
    assert ka.run_train([dict(e) for e in ents]) is True
    assert sent == ['BOUNCED kit/a', 'LANDED kit/b hbhbhbhbhbhb'] and not ka.train_state()['boarded']   # a retried once, then blamed alone
    assert [x['result'] for x in ka.train_state()['trains'][-1]['branches']] == ['BOUNCED', 'LANDED']
    push['code'], sent[:] = 1, []
    ka.train_state(lambda s: s.update(boarded=[dict(ents[1])]))
    assert ka.run_train([dict(ents[1])]) is False and 'push refused' in ka.train_state()['stopped']['why'] and ka.train_state()['boarded']   # a gate refusal: stop, keep boarded
    org = 'pre-push: BLOCKED - 3 problem(s):\n  ORG TERM    x.py: contains org term "acme"\n  ORG TERM    commit abcdef12 adds "acme": +x\n  LOCAL FILE  x.py is git-ignored'
    ln = [x.strip() for x in org.splitlines()]
    assert ka.gate_culprits(org, [dict(ents[0], files=['x.py']), dict(ents[1], files=['y.py'], commits=['abcdef12ff'])]) == \
        {'kit/b': [ln[2]], 'kit/a': [ln[3]]}   # the tree-wide ORG TERM <path> line blames nobody
    calls = iter([1, 0])   # a's local file refuses the push: a bounces with the gate line, b lands on the rebuilt train
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=next(calls), out=org, err=''))
    monkeypatch.setattr(ka, 'train_test', lambda wt, areas: set())
    sent[:] = []
    ka.train_state(lambda s: s.update(boarded=[dict(e) for e in ents], stopped=None))
    assert ka.run_train([dict(e) for e in ents]) is True and sent == ['BOUNCED kit/a', 'LANDED kit/b hbhbhbhbhbhb']
    assert 'LOCAL FILE  x.py' in ka.train_state()['trains'][-1]['branches'][0]['why']
    ran = []   # the author's green run of the boarded head: its area is not run again, the LANDED line says so
    monkeypatch.setattr(ka, 'train_reuse', lambda wt, kept, red, f_area: ([a for a in red if a != 'Y'], {'kit/b': ['Y']}))
    monkeypatch.setattr(ka, 'train_test', lambda wt, areas: ran.extend(areas) or set())
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=0, out='', err=''))
    ka.train_state(lambda s: s.update(boarded=[dict(ents[1])], stopped=None))
    assert ka.run_train([dict(ents[1])]) is True and ran == ['X'] and any('LANDED kit/b hbhbhbhbhbhb (author run reused: Y)' in x for x in ka.train_lines())


def test_tick_pid_alive_checks_start():
    kit_import_path('bossy')
    import tick
    from _kit import proc
    me = os.getpid()
    assert tick.pid_alive(me) and tick.pid_alive(me, proc.pid_start(me))
    assert not tick.pid_alive(me, '2001-01-01T00:00:00Z')
    assert tick.holder_alive({'holderPid': me, 'holderStart': '2001-01-01T00:00:00Z', 'pid': me}) is False
    import psutil, sys
    sys.modules['psutil'] = None   # a bare python: the OS answers
    try:
        assert proc.pid_alive(me) and not proc.pid_alive('x')
    finally:
        sys.modules['psutil'] = psutil


def test_os_beat_reregisters_a_moved_tick_script(kit_env, monkeypatch):
    from _kit import jsonio
    from bossy.lib import os_timer as ot
    tp = ot.beat_args(5)['script']
    old = tp.replace(osp.join('kitlib', 'bossy', 'tick.py'), osp.join('skills', 'bossy', 'tick.py'))
    assert ot.stale_script(f'conhost --headless "py" -X utf8 "{old}"', tp) and not ot.stale_script(f'"py" -X utf8 "{tp}"', tp)
    assert not ot.stale_script('', tp)   # no command known: left alone
    from bossy.lib import scheduler_windows as sw
    csv_row = '"PC","\\x","12/22/2026 8:05:15 AM","Bereit","Nur interaktiv","12/22/2026 8:00:16 AM","0","N/A","conhost --headless "py" -X"'
    monkeypatch.setattr(ot, 'sched_cmd', lambda exe, args=(), stdin=None: {'code': 0, 'out': csv_row if 'CSV' in args else
                                                                             f'<Command>conhost</Command><Arguments>&quot;py&quot; &quot;{old}&quot;</Arguments>'})
    st = sw.status({'name': 'x'})
    assert st['command'] == f'conhost "py" "{old}"' and st['state'] == 'Bereit' and st['lastResult'] == '0' and st['lastRun'].minute == 0   # by column, no label
    jsonio.write_state(ot.beat_file(), {'installed': True, 'gate': 'tick-py', 'lastTick': ot.paths.kit_stamp('stored', ot.util.now() - ot.datetime.timedelta(minutes=20))})
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'windows')
    monkeypatch.setattr(ot.adapters, 'invoke', lambda *a: {'installed': True, 'state': 'Ready', 'command': ''})
    assert 'stale' in ot.os_beat_health()   # no minutes stored: osTimerTickMinutes (5) -> stale after 12 min, not heartbeatMinutes' 32
    jsonio.write_state(ot.beat_file(), {'installed': True, 'gate': 'tick-py', 'minutes': 5, 'lastTick': '2026-01-01T00:00:00Z'})
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'windows')
    monkeypatch.setattr(ot, '_is_worktree', lambda: False)
    monkeypatch.setattr(ot.adapters, 'invoke', lambda *a: {'installed': True, 'state': 'Ready', 'command': f'"py" "{old}"'})
    seen = []
    monkeypatch.setattr(ot, 'set_beat', lambda on, m=0: seen.append(on) or 'installed: x')
    assert 'moved tick.py' in ot.os_beat_health() and seen == [True]


def test_sweep_skipped_sections_go_first_next_round(kit_env):
    from bossy.lib import supervise as sv
    st = {'sweep': {'v': 2, 'cost': {'stats': 30, 'tags': 5, 'storage': 15}, 'starved': []}}
    sw = sv.Sweep(time.time(), st, budget=40)
    sw.deadline = time.time() + 20
    assert not sw.within('stats') and sw.within('tags') and sw.within('board')   # stats' 30 s does not fit
    sw.deadline = time.time() - 1
    assert not sw.within('scope') and not sw.within('board')
    st['sweep'] = sw.learn()
    assert st['sweep']['starved'] == ['stats', 'scope', 'board']
    sw = sv.Sweep(time.time(), st, budget=40)
    sw.deadline = time.time() + 25
    assert not sw.within('storage') and sw.within('tags')   # 15 s + the starved reserve min(12.5, 30) > 25; 5 + 12.5 fits
    sw.cur, sw.deadline = 'tags', time.time() + 1
    assert sw.within('tags')   # a step inside the running section: time left is enough
    sw.cur = ''
    sw.deadline = time.time() - 5
    assert sw.within('stats') and sw.within('board')   # starved: up to 10 s past the deadline
    sw.ran.update({'stats': 10.0, 'board': 1.0})
    nx = sw.learn()
    assert nx['starved'] == ['storage', 'scope'] and nx['cost']['stats'] == 24.0   # scope not reached: kept


def test_dashboard_page_outside_budget(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv, 'SECTIONS', [])
    monkeypatch.setattr(sv, 'sec_dashboard', lambda s: s.state.__setitem__('pageAt', sv.stored(s.now)))
    sw = sv.sweep(budget=0)   # budget spent before the page: written every sweep
    assert 'dashboard data' in sw.ran and sw.state['pageAt']

    def boom(s):
        raise OSError('disk full')
    monkeypatch.setattr(sv, 'sec_dashboard', boom)
    sw = sv.sweep(budget=0)
    assert 'dashboard data' in sw.learn()['starved'] and any(f['what'].startswith('dashboard data section failed') for f in sw.flags)
    from _kit import log
    hit = [r for r in log.read_log(['calls']) or [] if r.get('event') == 'section-failed']
    assert hit and hit[-1]['section'] == 'dashboard data' and 'in boom' in hit[-1]['stack']   # the WATCH's "calls log has the stack" holds


def test_sweep_calls_process_scanner_once(kit_env, monkeypatch):
    import types
    import psutil
    from _kit import os_
    from bossy.lib import supervise as sv, supervise_resources as sr, supervise_stats as sstats
    scans, got = [], {}
    fake_p = types.SimpleNamespace(info={'pid': 7, 'ppid': 1, 'name': 'node.exe', 'cmdline': ['node.exe', 'app.js'],
                                         'exe': 'node.exe', 'create_time': 1700000000.0, 'memory_info': types.SimpleNamespace(rss=1024, private=512),
                                         'cpu_times': types.SimpleNamespace(user=1.0, system=0.5)})
    monkeypatch.setattr(psutil, 'process_iter', lambda *a, **kw: scans.append(1) or [fake_p])

    def readers(s):   # _run turns an exception into a flag: collect here, assert after the sweep
        got.update(r=sr.sweep_procs(), s=sstats.sweep_procs(), o=os_.sys_procs())
        got['f'] = sr.sweep_procs(fresh=True)

    monkeypatch.setattr(sv, 'SECTIONS', [('readers', readers)])
    monkeypatch.setattr(sv, 'sec_dashboard', lambda s: None)
    sv.sweep(write=False)
    assert len(scans) == 2 and os_.PROC_MEMO is None   # three readers share one scan, fresh=True rescans; cleared after sweep
    r, st = got['r'][0], got['s'][0]
    assert set(r) == {'pid', 'ppid', 'name', 'cmd', 'created', 'ws', 'cpu'} and r['created'].tzinfo is not None and r['cpu'] == 1.5
    assert set(st) == {'Id', 'ParentId', 'Name', 'CommandLine', 'Created', 'Cpu', 'WorkingSet'} and st['Created'].tzinfo is None
    assert st['Name'] == 'node' and st['WorkingSet'] == 1024 and len(got['o']) == 1 and len(got['f']) == 1
    sv.sweep(write=False)
    assert len(scans) == 4   # never cached across sweeps


def test_weekly_tests_ask_full_runs_on_a_green_tree(kit_env, monkeypatch):
    """kit_tests.py --ask-full: an essential run ending keeps the ask; the next idle beat starts the full run on a green-stamped tree; its end answers it."""
    from bossy.lib import kit_admin as ka
    kt = osp.join(ka._root(), 'kitlib', 'tests', 'kit_tests.py')
    os.makedirs(osp.dirname(kt))
    open(kt, 'w').close()
    monkeypatch.delenv('KIT_TESTS_SNAPSHOT', raising=False)
    monkeypatch.setattr(ka, '_git1', lambda *a, **k: 'tree1')
    monkeypatch.setattr(ka, 'green_tree_date', lambda t: '2026-12-09')
    cmds = []
    monkeypatch.setattr(ka.proc, 'spawn_hidden', lambda cmd, **k: cmds.append(cmd) or type('P', (), {'pid': 1})())
    monkeypatch.setattr(ka.proc, 'pid_start', lambda pid: 's')
    monkeypatch.setattr(ka.proc, 'pid_alive', lambda *a: False)
    monkeypatch.setattr(ka.os, 'setpriority', lambda *a: None, raising=False)
    assert ka.weekly_tests(True) == [] and cmds == []   # green tree, no ask: no run
    fs = ka.full_tests_state()
    ka.jsonio.write_atomic(fs['ask'], 'x')
    ka.jsonio.write_atomic(fs['file'], json.dumps({'set': 'essential', 'read': False, 'pid': 1, 'start': 's', 'answers': ''}))
    with open(fs['log'], 'w', encoding='utf-8') as fh:
        fh.write('0 failure(s) in 5 areas\n')
    ka.weekly_tests(True)   # the essential run's end keeps the ask; the same beat starts the full run
    assert cmds and '--full' in cmds[-1] and osp.exists(fs['ask']) and ka.jsonio.read_json(fs['file'])['answers'] == 'x'
    with open(fs['log'], 'w', encoding='utf-8') as fh:
        fh.write('0 failure(s) in 56 areas\n')
    ka.weekly_tests(True)
    assert not osp.exists(fs['ask']) and len(cmds) == 1   # answered: no second run
