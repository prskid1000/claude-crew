"""Supervise tiers, ACT wake state, waiter, land-queue reap guard, tick.py pid reuse (area supervise).
Usage: python -X utf8 -m pytest tests/py -m supervise (through crafty.py gate). Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, subprocess, sys, threading, time
import os.path as osp

import pytest

SKILLS = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'skills')
sys.path.insert(0, SKILLS)
from bossy.lib import supervise_resources as sr  # noqa: E402
from bossy.lib import supervise_tick as tk  # noqa: E402


def test_tiers_disjoint():
    assert not set(tk.ESSENTIAL) & set(tk.HEAVY)


def test_due_tiers():
    now = 10_000.0
    assert tk.due_tiers({}, now, 20) == ('essential', 'heavy')
    st = {'heavyAt': '1970-01-01T02:40:00Z'}   # 9600 s: 400 s ago
    assert tk.due_tiers(st, now, 20) == ('essential',)
    assert tk.due_tiers(st, now, 5) == ('essential', 'heavy')
    assert tk.due_tiers(st, now, 20, force_full=True) == ('essential', 'heavy')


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
    th = threading.Thread(target=lambda: out.append(tk.wait(poll=0.05, max_seconds=10, out=out.append)))
    th.start()
    time.sleep(0.3)
    tk.write_wake(['[ACT] a -> b'])
    th.join(5)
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
    assert not sr.reap_ok({'name': 'kitty'}, land, cmd='cd /d/wt/kitty-7 && python -X utf8 tests/kit_tests.py', dirs=keep)
    assert not sr.reap_ok({'name': 'kitty'}, land, cmd='python D:/wt/devy-2/tests/kit_tests.py', dirs=keep)
    for c in ("cd '/d/wt/kitty-7' && python tests/kit_tests.py", 'cd /d/wt/kitty-7;python x.py', 'x=$(cd /d/wt/kitty-7&&pwd)',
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
    procs = [cli, sh(11, 'python own.py'), sh(12, 'cd /d/wt/land-1 && python tests/kit_tests.py'), sh(13, 'python D:/wt/devy-2/x.py'),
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


def test_land_kept_while_dir_tests_run(tmp_path):
    from bossy.lib import kit_admin
    (tmp_path / 'tests').mkdir()
    assert not kit_admin.dir_tests_running(str(tmp_path))
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)', str(tmp_path / 'tests' / 'kit_tests.py')])
    try:
        h = {'graceLeft': 3, 'graceMin': 10}
        assert kit_admin.dir_tests_running(str(tmp_path), h) and h['graceLeft'] is None
    finally:
        p.kill()
        p.wait(5)


def test_tick_pid_alive_checks_start():
    sys.path.insert(0, osp.join(SKILLS, 'bossy'))
    import tick
    from _kit import proc
    me = os.getpid()
    assert tick.pid_alive(me) and tick.pid_alive(me, proc.pid_start(me))
    assert not tick.pid_alive(me, '2001-01-01T00:00:00Z')
    assert tick.holder_alive({'holderPid': me, 'holderStart': '2001-01-01T00:00:00Z', 'pid': me}) is False


def test_sweep_skipped_sections_go_first_next_round(kit_env):
    from bossy.lib import supervise as sv
    st = {'sweep': {'v': 2, 'cost': {'stats': 30, 'tags': 5, 'storage': 15}, 'starved': []}}
    sw = sv.Sweep(time.time(), st, ('essential', 'heavy'), budget=40)
    sw.deadline = time.time() + 20
    assert not sw.within('stats') and sw.within('tags') and sw.within('board')   # stats' 30 s does not fit
    sw.deadline = time.time() - 1
    assert not sw.within('scope') and not sw.within('board')
    st['sweep'] = sw.learn()
    assert st['sweep']['starved'] == ['stats', 'scope', 'board']
    sw = sv.Sweep(time.time(), st, ('essential', 'heavy'), budget=40)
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
    sw = sv.Sweep(time.time(), {'sweep': nx}, ('essential',), budget=40)
    assert not sw.within('scope') and sw.learn()['starved'] == ['storage', 'scope']   # heavy not due: both kept


def test_dashboard_page_outside_budget(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    sw = sv.Sweep(time.time(), {}, ('essential',), budget=40)
    assert sv.page_due(sw)   # never written
    sw.state['pageAt'] = sv.stamp(sw.now - 60)
    assert not sv.page_due(sw) and sv.page_due(sv.Sweep(time.time(), sw.state, ('essential', 'heavy')))
    sw.state['pageAt'] = sv.stamp(sw.now - 3600)
    assert sv.page_due(sw)
    monkeypatch.setattr(sv, 'SECTIONS', [])
    monkeypatch.setattr(sv, 'sec_dashboard', lambda s: s.state.__setitem__('pageAt', sv.stamp(s.now)))
    sw = sv.sweep(('essential', 'heavy'), write=False, budget=0)   # budget spent before the page
    assert 'dashboard data' in sw.ran and sw.state['pageAt']

    def boom(s):
        raise OSError('disk full')
    monkeypatch.setattr(sv, 'sec_dashboard', boom)
    sw = sv.sweep(('essential', 'heavy'), write=False, budget=0)
    assert 'dashboard data' in sw.learn()['starved'] and any(f['what'].startswith('dashboard data section failed') for f in sw.flags)


def test_supervise_verb_runs(run):
    r = run('bossy', 'supervise', '-Json')
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert o['tiers'] == ['essential', 'heavy'] and not any(x.startswith('pending port:') for x in o['summary'])   # every section helper resolves
    r2 = run('bossy', 'supervise')
    assert r2.returncode == 0 and r2.stdout.startswith('=== supervise') and 'NEXT ' in r2.stdout
    assert json.loads(run('bossy', 'supervise', '-Json').stdout)['tiers'] == ['essential']   # heavy ran a moment ago
