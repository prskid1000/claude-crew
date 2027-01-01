"""_kit.gate, _kit.os_, _kit.leases (_kit OS, gate, GPU, locks, leases); _kit.test_slots (the train first, grant order, a dead runner freed, prune).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area gate-os-leases. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib
import datetime as dt
import itertools
import json
import os
import os.path as osp
import re
import sys
import time
import types

import pytest

from _kit import gate, jsonio, leases, os_, paths
from conftest import SRC

DEAD = 2 ** 22 + 7   # a pid no process holds here


def test_read_for_write_never_loses_what_a_file_held(tmp_path, monkeypatch):
    f = tmp_path / 's.json'
    assert jsonio.read_for_write(str(f)) == {}
    f.write_text('{"a":1')
    assert jsonio.read_for_write(str(f)) == {} and jsonio.read_text(f'{f}.bad') == '{"a":1'
    def refused(read, path):
        raise PermissionError(13, 'held', path)
    monkeypatch.setattr(jsonio, 'unheld', refused)
    with pytest.raises(PermissionError):
        jsonio.read_for_write(str(tmp_path / 's.json'))


def test_gate_pure_and_tickets(monkeypatch):
    assert gate.gate_start_ok(10, 8, 0, 32) and not gate.gate_start_ok(4, 8, 5, 32) and gate.gate_start_ok(4, 8, 25, 32)
    assert not gate.gate_start_ok(2, 8, 25, 32)   # the hard floor max(3 GB, 5 %)
    assert gate.gate_ahead([{'sec': 90}, {'sec': 40}, {'sec': 600}], 2) == 3 and gate.gate_ahead([], 0) == 0
    monkeypatch.delenv('KIT_PRIORITY', raising=False)
    monkeypatch.delenv('KIT_GATE_SINCE', raising=False)
    assert gate.gate_ticket('local-ai', 'x')['prio'] == 2 and gate.gate_ticket('build', 'x #qa-seat')['prio'] == 1
    t = gate.gate_ticket('build', 'mvn', -1)
    assert t['prio'] == 0 and t['sec'] == 600 and t['since'].endswith('Z')
    monkeypatch.setenv('KIT_PRIORITY', 'high')
    t2 = gate.gate_ticket('build', 'x', 30)   # one ticket compared (two calls straddled a clock tick: tidy-27 flaky)
    assert t2 == dict(t, prio=-1, sec=30, since=t2['since'])
    monkeypatch.setattr(gate, 'high_agents', lambda: ['boss'])
    now = dt.datetime(2026, 12, 4, 12, tzinfo=dt.timezone.utc)
    old = (now - dt.timedelta(minutes=30)).isoformat()
    tk = [{'id': 'a', 'prio': 1, 'owner': 'x', 'sec': 10, 'since': now.isoformat()}, {'id': 'b', 'prio': 1, 'owner': 'boss', 'sec': 99, 'since': now.isoformat()},
          {'id': 'c', 'prio': 2, 'owner': 'y', 'sec': 5, 'since': old}, {'id': 'd', 'prio': 2, 'owner': 'z', 'sec': 5, 'since': now.isoformat()}]
    assert [x['id'] for x in gate.gate_order(tk, {'x': 0}, now)] == ['b', 'a', 'c', 'd']
    m = gate.sys_mem()
    assert {'TotalGB', 'AvailGB', 'FreeGB'} <= set(m) and m['TotalGB'] > 0 and m['AvailGB'] >= 0
    monkeypatch.setattr(gate, 'sys_mem', lambda: {'TotalGB': 64, 'AvailGB': 13.6, 'FreeGB': 13.6})   # not the live one: a loaded machine has none to spare
    assert gate.free_gb() == 13.6
    monkeypatch.delenv('CLAUDE_GATE_KEEP_FREE_GB', raising=False)
    monkeypatch.setattr(gate, 'setting', lambda k, d=None: d)   # gate.keepFreeGB unset: max(6, 15 % of RAM)
    assert gate.keep_free_gb({'TotalGB': 16}) == 6.0 and gate.keep_free_gb({'TotalGB': 64}) == 10.0
    monkeypatch.setattr(gate, 'setting', lambda k, d=None: 0)   # a set 0 is kept, never the default
    assert gate.keep_free_gb({'TotalGB': 64}) == 0.0
    monkeypatch.setenv('CLAUDE_GATE_KEEP_FREE_GB', '3.5')
    assert gate.keep_free_gb({'TotalGB': 64}) == 3.5
    monkeypatch.setenv('CLAUDE_GATE_KEEP_FREE_GB', 'six')   # a text never stops the build gate
    monkeypatch.setattr(gate, 'setting', lambda k, d=None: 'six')
    assert gate.keep_free_gb({'TotalGB': 64}) == 10.0
    sys.path.insert(0, osp.join(SRC, 'kitlib', 'bossy'))
    import kitbag_settings
    assert 'not a number' in kitbag_settings.value_problem('gate.keepFreeGB', 'six')
    assert kitbag_settings.value_problem('gate.keepFreeGB', 6) == '' == kitbag_settings.value_problem('localEnv.keepFreeGB', None)


@pytest.mark.parametrize('case', ['cache', 'commit', 'free commit'])
def test_gate_avail_gb(case, monkeypatch, capsys, kit_env, tmp_path):
    av = gate.gate_avail_gb
    if case == 'cache':
        assert av({'AvailGB': 13.6, 'CacheGB': 21, 'TotalGB': 64, 'CommitGB': 0}) == pytest.approx(24.1)   # sys_mem() always has all four keys
    elif case == 'free commit':   # 30 Dec: 0.7 GB commit free with 12.3 GB RAM free: a build started and ran out of memory
        monkeypatch.delenv('CLAUDE_GATE_KEEP_FREE_GB', raising=False)
        monkeypatch.setattr(gate, 'setting', lambda k, d=None: d)
        m = {'AvailGB': 12.3, 'CacheGB': 2, 'TotalGB': 64, 'CommitGB': 40}
        left = lambda free: av(dict(m, CommitFreeGB=free)) - gate.keep_free_gb(m)   # the gate starts what fits into this
        assert (left(0.7), left(7.5), left(30)) == (pytest.approx(-5.3), pytest.approx(1.5), pytest.approx(3.3)) and gate.ram_avail_gb(m) == av(m) == 13.3
        assert gate.commit_low(dict(m, CommitFreeGB=0.7)) == ' (free commit 0.7 GB, floor 6)' and gate.commit_low(m) == gate.commit_low(dict(m, CommitFreeGB=9)) == ''
        assert gate.commit_low(dict(m, CommitFreeGB=9), 4) and (os.name != 'nt' or gate.sys_mem()['CommitFreeGB'] >= 0)
        from bossy.lib import supervise as sup
        monkeypatch.setattr(sup.hooks, 'run', lambda *a, **k: [])
        for free, red in ((9.0, ['RAM: 40.0 GB free < floor 10 + the largest waiting build 4 GB (free commit 9 GB, floor 6)']), (12.0, [])):   # the dashboard's RAM flag
            got = []
            sup.sec_flags(types.SimpleNamespace(auto_fix=False, phase=lambda n: None, ram_need=4, keep_free=10, res=[], mem={'AvailGB': 40.0, 'CommitFreeGB': free}, flag=lambda lv, text, act: got.append(text)))
            assert got == red
        low = dict(m, CommitFreeGB=9.0)   # 3 GB over the floor
        assert gate.commit_ok(low, 3, 10) and not gate.commit_ok(low, 3.5, 10) and gate.commit_ok(m, 99, 10)
        assert av(low, 3.2) - 3.2 == pytest.approx(3.0)   # a caller with a lower RAM floor of its own gets no more commit
        from envy.lib import procs
        monkeypatch.setattr(procs, 'need_gb', lambda e, s: 3.5)
        monkeypatch.setattr(procs, 'keep_free_gb', lambda: 3.2)
        for free, ok in ((9.0, False), (9.5, True)):
            monkeypatch.setattr(gate, 'sys_mem', lambda free=free: dict(m, CommitFreeGB=free))
            assert procs.test_room('e', {}, 0) == procs.test_room('e', {}, 99) == ok   # no long wait lowers it
        from crafty.lib import gate as builds
        from pokey.lib import seat
        monkeypatch.setattr(gate, 'sys_mem', lambda: dict(low, AvailGB=40.0, FreeGB=40.0))
        monkeypatch.setattr(gate, 'disk_hold', lambda *a, **k: None)
        monkeypatch.setenv('KIT_GATE_SINCE', (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=25)).isoformat())
        assert builds.gate('echo hi', dir=str(tmp_path), wait_minutes=0.02, need_gb=3.5, keep_free_gb=10.0) == 3   # nor in the build gate
        monkeypatch.setattr(seat, 'sys_mem', gate.sys_mem)
        monkeypatch.setattr(seat, 'free_gb', lambda: 40.0)
        capsys.readouterr()
        seat.seat('capacity', keep_free_gb_=10.0)
        assert capsys.readouterr().out.startswith('CAPACITY web 2 ')
        monkeypatch.setenv('CLAUDE_GATE_KEEP_FREE_GB', '-1000')
        assert av(dict(m, CommitFreeGB=0.7)) == 13.3   # the memory check switched off: both floors
    else:   # commit over gate.commitRatio (0.95) x RAM counts as used
        assert av({'AvailGB': 13.6, 'CacheGB': 21, 'TotalGB': 64, 'CommitGB': 70.8}) == pytest.approx(14.1)
        assert av({'AvailGB': 13.6, 'CacheGB': 21, 'TotalGB': 64, 'CommitGB': 40}) == pytest.approx(24.1)


@pytest.mark.smoke
@pytest.mark.real
def test_proc_git_lines_and_merge_base(tmp_path):
    """merge_base: the sha when the base resolves, the fallback when it does not (no fetch yet); git_lines: [] on a failed git."""
    from _kit import proc
    d = str(tmp_path)
    assert proc.git(d, 'init', '-q').code == 0
    assert proc.git(d, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'one').code == 0
    head = proc.git_out(d, 'rev-parse', 'HEAD')
    assert proc.merge_base(d, 'HEAD') == head and proc.git_lines(d, 'rev-parse', 'HEAD') == [head]
    assert proc.merge_base(d) == '' and proc.merge_base(d, 'origin/main', fallback='HEAD') == 'HEAD'
    assert proc.git_lines(d, 'rev-parse', 'origin/main') == []
    assert proc.git(d, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'two').code == 0
    assert (proc.behind(d, 'HEAD', head), proc.behind(d, head), proc.behind(d, 'origin/main')) == (1, 0, None)   # None: unread, never "up to date"


def test_gate_locks_and_gpu_state(kit_env):
    assert gate.gate_ledger() == paths.kit_path('build-gate') and gate.lock_file() == paths.kit_path('locks')
    me = {'lock': 'db', 'holder': 'me', 'pid': os.getpid(), 'at': paths.kit_stamp()}
    gone = {'lock': 'old', 'holder': 'ghost', 'pid': DEAD, 'at': paths.kit_stamp()}
    assert gate.lock_holder_ok(me) and not gate.lock_holder_ok(gone) and gate.lock_holder_ok({'holder': 'nopid'})
    tk = osp.join(gate.gate_ledger(), 'tk.json')   # a dead holder's live gated build keeps the lock
    os.makedirs(gate.gate_ledger(), exist_ok=True)
    jsonio.write_atomic(tk, json.dumps({'gate': DEAD, 'pid': os.getpid(), 'start': leases.pid_start(os.getpid())}))
    assert gate.lock_holder_ok(gone)
    os.remove(tk)
    jsonio.write_atomic(gate.lock_file(), json.dumps({'held': {'db': me, 'old': gone}, 'waiting': [gone, me]}))
    st = gate.lock_state()
    assert list(st['held']) == ['db'] and st['waiting'] == [me]
    gate.save_lock_state(st)
    assert list(jsonio.read_json(gate.lock_file())['held']) == ['db'] and 'lock|old' in leases.lease_last()
    gate.remove_lock('db')
    assert jsonio.read_json(gate.lock_file())['held'] == {} and 'lock|db' in leases.lease_last()
    f = gate.gpu_file()
    jsonio.write_atomic(f, json.dumps({'leases': [{'kind': 'emu', 'holder': 'a', 'pid': os.getpid()}, {'kind': 'emu', 'holder': 'b', 'pid': DEAD}], 'waiting': [None]}))
    s = gate.gpu_state()
    assert [x['holder'] for x in s['leases']] == ['a'] and s['waiting'] == []
    gate.save_gpu_state(f, s)
    assert len(jsonio.read_json(f)['leases']) == 1 and gate.gpu_holders(s) == []   # gpu.exclusive unset: none


@pytest.mark.parametrize('age, rec, free_now, held', [
    (5, {'root': '/x', 'free': 15.4}, 15.6, True),    # still under rescue free + scanDropGB (16.4)
    (5, {'root': '/x', 'free': 15.4}, 22.3, False),   # swap swing gone: released before holdMinutes
    (5, {'root': '/x', 'free': 4.0}, 9.5, True),      # under rescueFloorGB (10): still held
    (5, {}, 99, True),                                # a record without root / free: held for holdMinutes
    (61, {'root': '/x', 'free': 15.4}, 1, False)])    # past holdMinutes (60)
def test_gate_disk_hold(kit_env, age, rec, free_now, held):
    at = paths.kit_stamp('stored', leases._now() - dt.timedelta(minutes=age))
    h = dict({'drive': '/', 'kit': True, 'at': at, 'reason': 'disk /: 15.4 GB free, filling 36.8 GB/h, full in 0.4 h'}, **rec)
    os.makedirs(paths.kit_path('storage'), exist_ok=True)
    jsonio.write_atomic(osp.join(paths.kit_path('storage'), 'state.json'), json.dumps({'rescues': {'/': h}}))
    dh = gate.disk_hold(free_gb=lambda root: free_now)
    assert bool(dh) == held
    if rec and age == 5 and free_now == 22.3:   # ended, not paused: a dip after the release holds nothing
        assert gate.disk_hold(free_gb=lambda root: 16.0) is None
    if dh and rec:
        gate.end_hold(dict(h, at='2026-01-01T00:00:00Z'))   # an older record never ends a newer rescue
        assert gate.disk_hold(free_gb=lambda root: free_now)
        txt = gate.hold_text(dh)   # the queue / wait line names the hold, its numbers and its end
        assert 'disk-rescue hold on / since' in txt and '15.4 GB free' in txt and ' ends ' in txt and f"at {dh['release']:g} GB free" in txt


def test_use_lock_waiter_keeps_its_queue_slot(kit_env, monkeypatch):
    """A waiting use_lock holds one queue slot behind earlier waiters and leaves the queue at its wait cap."""
    from crafty.lib import check
    held = {'lock': 'db', 'holder': 'h', 'pid': os.getpid(), 'at': paths.kit_stamp()}
    jsonio.write_atomic(gate.lock_file(), json.dumps({'held': {'db': held}, 'waiting': []}))
    seen, save = [], gate.save_lock_state

    def spy(st):
        save(st)
        seen.append([w['holder'] for w in st['waiting']])
        if len(seen) == 1:   # a later waiter queues behind
            jsonio.write_atomic(gate.lock_file(), json.dumps(dict(st, waiting=st['waiting'] + [dict(held, holder='y', at='9999')])))
    monkeypatch.setattr(gate, 'save_lock_state', spy)
    monkeypatch.setattr(check.time, 'sleep', lambda s: None)
    assert check.use_lock('db', 'w', wait_minutes=0.005, pid=os.getppid()) is False
    assert seen[0] == ['w'] and len(seen) > 3 and all(s == ['w', 'y'] for s in seen[1:-1]) and seen[-1] == ['y']   # last: remove_lock at the cap


@pytest.mark.real
def test_gate_run_heap_and_stored_command(kit_env, tmp_path, monkeypatch):
    """gate(): a lone peak lifts the heap cap of the command that made it; history keeps the command as typed, not the heap edit."""
    from crafty.lib import build_heap, gate as g
    from helpers import git
    for k, v in (('CLAUDE_GATE_KEEP_FREE_GB', '-1000'), ('KIT_PARAM_GATE_HEAPMINGB', '1'), ('GRADLE_OPTS', 'x')):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(build_heap, '_SCALE', [1.0])
    monkeypatch.setattr(os_, 'tree_gb', lambda *a, **k: 1.0)   # over 0.2 GB: the run stores a sample
    out, cmd = [], 'echo gradlew build && ' + ('ping -n 2 127.0.0.1' if os.name == 'nt' else 'sleep 1')   # alive at the first poll
    monkeypatch.setattr(g, '_say', lambda t, *a, **k: out.append(t))
    git(tmp_path, 'init', '-q', str(tmp_path / 'mod'))   # history key: gradle|mod
    hist = osp.join(gate.gate_ledger(), 'history.json')
    os.makedirs(osp.dirname(hist), exist_ok=True)
    with open(hist, 'w', encoding='utf-8') as fh:
        json.dump({'gradle|mod': [{'gb': gb, 'sec': 1, 'cmd': c} for gb, c in ((1, 'x'), (1, 'x'), (9, cmd))]}, fh)
    assert g.gate(cmd, dir=str(tmp_path / 'mod')) == 0
    with open(hist, encoding='utf-8') as fh:
        runs = json.load(fh)['gradle|mod']
    assert any('heap cap 12' in x for x in out), out
    assert len(runs) == 4 and runs[-1]['cmd'] == cmd, runs


def test_os_files_links_memo_procs(kit_env, tmp_path, monkeypatch):
    assert os_.exe_name('git') == ('git.exe' if os.name == 'nt' else 'git')
    t = os_.new_temp_file('.md')
    assert osp.isfile(t) and t.startswith(os_.temp_dir()) and t.endswith('.md')
    src, dst, peer = tmp_path / 's.txt', tmp_path / 'd.txt', tmp_path / 'p.txt'
    src.write_text('hello', encoding='utf-8')
    assert os_.copy_file(str(src), str(dst)) == 'copied' and os_.copy_file(str(src), str(dst)) == 'same'
    peer.write_text('hello', encoding='utf-8')
    os.remove(dst)
    assert os_.copy_file(str(src), str(dst), [str(peer)]) in ('linked', 'copied') and dst.read_text(encoding='utf-8') == 'hello'
    (tmp_path / 'tgt').mkdir()
    (tmp_path / 'tgt' / 'f').write_text('x', encoding='utf-8')
    (tmp_path / 'tree').mkdir()
    ln = str(tmp_path / 'tree' / 'ln')
    os_.dir_link(ln.replace(os.sep, '/'), str(tmp_path / 'tgt').replace(os.sep, '/'))
    assert osp.isfile(osp.join(ln, 'f')) and os_.dir_links(str(tmp_path / 'tree')) == [ln]
    (tmp_path / 'tree' / 'sub').mkdir()
    (tmp_path / 'tree' / 'sub' / 'g').write_bytes(b'x' * 7)
    up = str(tmp_path / 'tree' / 'sub' / 'up')
    os_.dir_link(up, str(tmp_path / 'tree'))   # a link to its own parent: the walk ends
    assert os_.tree_size(str(tmp_path / 'tree')) == 7   # a linked folder's files are not its own
    assert list(itertools.islice(os_.walk(str(tmp_path / 'tree')), 9)) == [(str(tmp_path / 'tree'), ['sub'], []), (str(tmp_path / 'tree' / 'sub'), [], ['g'])]
    os_.remove_dir_link(up)

    def broken():
        raise OSError('loop')
    with monkeypatch.context() as m:
        m.setattr(os_.os, 'scandir', lambda d: contextlib.nullcontext([types.SimpleNamespace(name='me', path='x/me', is_dir=broken)]))
        assert list(os_.walk('x')) == [('x', [], ['me'])]   # a link to itself never hides the folder's other files
    os_.remove_dir_link(ln)
    assert not osp.lexists(ln) and (tmp_path / 'tgt' / 'f').exists()   # the target's content stays
    odd = tmp_path / 'R&D 100%TEMP%'
    odd.mkdir()
    os_.dir_link(str(odd / 'l'), str(tmp_path / 'tgt'))
    assert (odd / 'l' / 'f').exists()
    os_.remove_dir_link(str(odd / 'l').replace(os.sep, '/'))
    assert not osp.lexists(odd / 'l')
    with pytest.raises(OSError):   # what cannot be taken away is said
        os_.remove_dir_link(str(tmp_path / 'tgt'))
    cache, calls = {}, []
    get = lambda: calls.append(1) or 5   # noqa: E731
    assert os_.memo(cache, 'k', 60, get) == 5 and os_.memo(cache, 'k', 60, get) == 5 and len(calls) == 1
    assert os_.memo(cache, 'n', 60, lambda: None) is None and 'n' not in cache
    snap = {'procs': {1: 1 << 30, 2: 1 << 30, 3: 1 << 29}, 'kids': {1: [2], 2: [3, 1]}, 'names': {}}
    assert os_.tree_gb(1, snap) == 2.5   # a loop back to the root counts once
    at = lambda s: s if s is None else dt.datetime(2026, 1, 1, 12) + dt.timedelta(seconds=s)
    row = lambda i, up, born: {'Id': i, 'ParentId': up, 'Name': '', 'WorkingSet': 1, 'Created': at(born)}
    with monkeypatch.context() as m:
        m.setattr(os_, 'sys_procs', lambda **k: [row(1, 0, 5000), row(2, 1, 4999), row(3, 1, 1400), row(4, 1, None)])
        assert os_.proc_snap()['kids'][1] == [2, 4]   # 3 is an hour older than 1: a reused parent pid
    from crafty.lib.gate import need_estimate
    assert need_estimate(1.0, [0.5, 0.55, 18.5], 64) == need_estimate(1.0, [0.5, 0.55], 64) < need_estimate(1.0, [0.5, 18.5, 18.5], 64)
    assert need_estimate(1.0, [0.5, 0.55, 18.5], 64, [18.5]) == need_estimate(1.0, [0.5, 18.5], 64) == 21.3   # this command made it; two samples
    assert (need_estimate(1.0, [1, 1, 3.9], 64), need_estimate(1.0, [1, 1, 4.1], 64)) == (4.5, 1.1)
    from crafty.lib import build_heap
    monkeypatch.setattr(build_heap, '_SCALE', [1.0])
    monkeypatch.setenv('GRADLE_OPTS', 'x')   # gate_heap sets it when empty
    cap = lambda peaks, *same: build_heap.gate_heap('maven', peaks, 0, 1.0, *same)['heap']
    assert cap([1, 1, 9]) == cap([1, 1]) < cap([1, 1, 9], [9])   # the heap follows the need's rule
    s = os_.proc_snap()
    assert os.getpid() in s['procs'] and os_.sys_procs(no_command_line=True)
    if os.name == 'nt':
        assert all({'LocalPort', 'State', 'OwningProcess'} <= set(r) for r in os_.tcp_rows())
    assert os_.resolve_tool('no-such-tool-xyz', 'python', 'python3') and os_.resolve_tool('no-such-tool-xyz') is None


def test_os_start_detached_routes(kit_env, tmp_path, monkeypatch):
    """start_detached: Windows or an open stdout spawns hidden (log takes stderr too), breakaway retries without the flag when the
    job refuses it; POSIX without stdout runs sh (setsid when present, nohup) into the log, a temp log by default."""
    import subprocess
    calls = []

    def spawn(argv, extra=0, **k):
        calls.append((argv, extra, k['stdout'], k['stderr']))
        if extra and refuse:
            raise OSError('access denied')
        return type('P', (), {'pid': 7})()
    monkeypatch.setattr(os_, 'spawn_hidden', spawn)
    refuse, fh = False, open(tmp_path / 'out.txt', 'w')
    try:
        monkeypatch.setattr(os_.os, 'name', 'posix')
        assert os_.start_detached('adb', ['shell', 1], stdout=fh) == 7 and calls[-1] == (['adb', 'shell', '1'], 0, fh, subprocess.STDOUT)
        monkeypatch.setattr(os_.os, 'name', 'nt')
        assert os_.start_detached('adb', stdout=fh) == 7 and calls[-1][2:] == (fh, subprocess.DEVNULL)
        os_.start_detached('x.exe')
        assert calls[-1][2:] == (subprocess.DEVNULL, subprocess.DEVNULL)   # no stdout, no log: nothing kept
        log = str(tmp_path / 'x.log')
        os_.start_detached('x.exe', log=log)
        assert calls[-1][3] == subprocess.STDOUT and calls[-1][2].name == log
        calls[-1][2].close()
        n = len(calls)
        assert os_.start_detached('emu', breakaway=True) == 7 and [c[1] for c in calls[n:]] == [0x01000000]
        refuse = True
        assert os_.start_detached('emu', breakaway=True) == 7 and [c[1] for c in calls[n + 1:]] == [0x01000000, 0]   # refused: plain start
    finally:
        fh.close()
    popen, envs = [], []
    monkeypatch.setattr(os_.subprocess, 'Popen', lambda argv, env=None: popen.append(argv) or envs.append(env) or type('P', (), {'pid': 9, 'wait': lambda s: 0})())
    monkeypatch.setattr(os_.os, 'name', 'posix')
    assert os_.start_detached('/usr/bin/tool', ['a'], cwd='/w') == 9 and len(calls) == n + 3
    sh, _, script, _, cwd, log, *argv = popen[-1]
    assert sh == '/bin/sh' and 'command -v setsid' in script and '$s nohup "$@" >"$log" 2>&1 </dev/null &' in script
    assert cwd == '/w' and argv == ['/usr/bin/tool', 'a'] and log == osp.join(os_.temp_dir(), f'kit-bg-tool-{os.getpid()}.log')
    os_.start_detached('/usr/bin/tool', log='/l/t.log', env={'A': '1'})
    assert popen[-1][5] == '/l/t.log' and envs == [None, {'A': '1'}]


@pytest.mark.real   # a real process tree
@pytest.mark.skipif(os.name != 'nt', reason='never here: Windows only')
def test_kill_tree_child_first():
    import psutil, subprocess, time
    from _kit import proc
    root = subprocess.Popen([sys.executable, '-c', 'import subprocess,sys; subprocess.run([sys.executable, "-c", "import time; time.sleep(60)"])'],
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    for _ in range(150):
        kids = psutil.Process(root.pid).children()
        if kids:
            break
        time.sleep(0.2)
    child = kids[0]
    proc.kill_tree(root.pid)
    root.wait(10)
    gone, alive = psutil.wait_procs([child], timeout=10)
    assert root.poll() is not None and not alive


def test_read_json_files_raises_on_an_unreadable_folder(monkeypatch, tmp_path):
    """No folder is no rows; one it may not read is never an empty board."""
    from _kit import status

    def refuse(d):
        raise PermissionError(13, 'denied', str(d))
    assert status.read_json_files(tmp_path / 'none') == []
    monkeypatch.setattr(status.os, 'scandir', refuse)
    with pytest.raises(PermissionError):
        status.read_json_files(tmp_path)


def test_read_json_files_max_age(tmp_path):
    import time
    from _kit.status import read_json_files as rd
    (tmp_path / 'old.json').write_text('{"id":"old"}')
    (tmp_path / 'new.json').write_text('{"id":"new"}')
    t = time.time() - 9 * 3600
    os.utime(tmp_path / 'old.json', (t, t))
    assert [x['id'] for x in rd(str(tmp_path), '*.json', 6)] == ['new'] and sorted(x['id'] for x in rd(str(tmp_path))) == ['new', 'old']
    real = open   # a file removed between the listing and its read is skipped
    gone = lambda p, *a, **k: (_ for _ in ()).throw(FileNotFoundError(p)) if str(p).endswith('old.json') else real(p, *a, **k)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr('builtins.open', gone)
        assert [x['id'] for x in rd(str(tmp_path))] == ['new']


def test_a_link_farm_gets_a_package_installed_later(tmp_path):
    src, store, wt = tmp_path / 'src', tmp_path / 'store', tmp_path / 'wt'
    for d in (src / 'pkgs' / 'own', store / 'lib', wt / 'pkgs' / 'own'):
        d.mkdir(parents=True)
    os_.dir_link(str(store / 'own'), str(src / 'pkgs' / 'own'))
    farm = lambda: os_.set_node_modules(str(wt / 'node_modules'), str(store), str(src), str(wt))
    assert farm() and not farm()
    (store / 'late').mkdir()
    assert farm() and (wt / 'node_modules' / 'late').is_dir() and not farm()
    os_.remove_node_modules(str(wt / 'node_modules'))
    assert not (wt / 'node_modules').exists() and (store / 'late').is_dir()


def test_os_spend_prose_auth_mark(kit_env, tmp_path, monkeypatch, capsys):
    tx = tmp_path / 't.jsonl'
    tx.write_text('\n'.join([json.dumps({'message': {'model': 'm1', 'usage': {'input_tokens': 10, 'output_tokens': 5, 'cache_read_input_tokens': 100}}}),
                             json.dumps({'type': 'user'})]) + '\n', encoding='utf-8')
    assert os_.spend(str(tx)) == {'spend': 115, 'model': 'm1'} and os_.spend(str(tmp_path / 'none')) is None
    tx.write_text('{"type":"user","text":"' + 'a' * 400 + '"}\n', encoding='utf-8')
    assert os_.spend(str(tx))['estimated']
    assert os_.prose_check('commit', 'some text', warn_skip=True) == [] and 'not checked' in capsys.readouterr().err   # temp kit: no kitbag.py
    monkeypatch.setenv('KIT_T_TOKEN', 'abc')
    assert os_.auth('KIT_T_TOKEN') == {'Authorization': 'Bearer abc'} and os_.auth('KIT_T_TOKEN', 'token') == {'Authorization': 'token abc'}
    assert os_.auth('KIT_T_TOKEN', 'basic') == {'Authorization': 'Basic OmFiYw=='} and os_.auth('KIT_T_NONE') == {}
    monkeypatch.setenv('KIT_RUN', 'r1')
    monkeypatch.setenv('KIT_AGENT', 'a b')
    m = os_.test_mark()
    assert m['id'] == 'r1/a-b' and m['headers'] == {'X-Kit-Test': 'r1/a-b'} and '(r1/a-b)' in m['ua']
    monkeypatch.delenv('CLAUDE_AGENT', raising=False)   # agent_id: CLAUDE_AGENT, else KIT_AGENT, else the caller's default
    assert os_.agent_id('main') == 'a b'
    monkeypatch.setenv('CLAUDE_AGENT', 'devy-1')
    assert os_.agent_id() == 'devy-1'   # both set: CLAUDE_AGENT wins
    monkeypatch.delenv('KIT_AGENT')
    monkeypatch.delenv('CLAUDE_AGENT')
    assert os_.agent_id('main') == 'main'


def test_coordinator_lease_lives_on_coord_at_not_mtime(kit_env, monkeypatch):
    """The server's sweep writes supervise-state too: only the heartbeat's coordAt keeps a main / coordinator lease live."""
    f = paths.kit_path('supervise-state', create=True)
    l = {'agent': 'coordinator', 'holderPid': 999999}
    monkeypatch.setattr(leases, 'holder_alive', lambda l: False)
    for at, want in (('2020-01-01T00:00:00Z', False), (leases._now().isoformat(), True)):
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump({'coordAt': at}, fh)
        assert leases.live(l) is want
    os.remove(f)   # between two heartbeats (2 h): the session whose `wake wait` ran last keeps it, a dead one does not
    monkeypatch.setattr(leases, 'holder_alive', lambda o: bool(o) and o.get('holderPid') == 1)
    for pid, want in ((1, True), (2, False)):
        with open(osp.join(paths.kit_path('wake', create=True), '.wait-coordinator.lock.json'), 'w', encoding='utf-8') as fh:
            json.dump({'holderPid': pid}, fh)
        leases.LIVE_CACHE.clear()
        assert leases.live(l) is want


def test_leases_log_beats_pauses(kit_env, monkeypatch):
    assert leases.holder_alive({}) is None and leases.holder_alive({'holderPid': os.getpid()}) is True
    assert leases.pause_covers({'run': 'r1'}, 'r1') and not leases.pause_covers({'run': 'r1'}, 'r2')
    assert leases.pause_covers({'run': '*'}, 'p1') and not leases.pause_covers({'run': '*', 'released': ['p1']}, 'p1')
    assert not leases.pause_covers({'run': '*', 'kind': 'product'}, 'kitty-x') and not leases.pause_covers({'run': '*', 'kind': 'kit'}, 'p1')
    assert leases.pause_covers({'run': 'r9', 'agents': [{'agent': 'a1'}]}, 'r1', 'a1') and not leases.pause_covers({'run': 'r9', 'agents': [{'agent': 'a1', 'run': 'r2'}]}, 'r1', 'a1')   # a listed row
    assert not leases.pause_covers({'run': '*', 'released': ['r1'], 'agents': [{'agent': 'a1'}]}, 'r1', 'a1') and not leases.pause_covers({'run': ''}, '')   # released wins; no run, no match
    assert isinstance(leases.boot_time(), dt.datetime)
    monkeypatch.setenv('KIT_RUN', 'run-1')
    l = leases.new_lease('ag', 'sess', owner_minutes=5, pid=os.getpid())
    assert l['agent'] == 'ag' and l['owner'] and l['run'] == 'run-1' and l['pid'] == os.getpid() and leases.live(l) is True
    past = dict(l, until=paths.kit_stamp('stored', dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)))
    assert leases.live(past) is False and leases.update_lease(past) is False
    with leases.lease_reason('reclaim: test'):
        leases.write_lease_log('release', 'env', 'db', {'agent': 'ag', 'at': '2026-12-04T10:00:00.000Z'})
    assert 'KIT_LEASE_REASON' not in os.environ
    last = leases.lease_last()['env|db']
    assert last['event'] == 'reclaim' and leases.format_lease_last(last).endswith('by ag (reclaim: test)') and leases.format_lease_last(None) == 'never'
    leases.release_lease('ag', {'at': '2026-12-04T10:00:00Z', 'quiet': 3, 'grace': 10})
    assert jsonio.read_json(paths.kit_path('param-state'))['released']['ag']['grace'] == 10
    leases.lease_back('ag')
    assert 'ag' not in jsonio.read_json(paths.kit_path('param-state'))['released']
    assert leases.beat_minutes() > 0 and 'supervise -Brief' in leases.beat_prompt()
    assert leases.beat_prompt().startswith('Run python -X utf8 ') and 'bossy.py supervise' in leases.beat_prompt()   # a python launcher, no call operator
    assert 'EVERY ACT and WATCH' in leases.beat_prompt() and 'held (why, until when)' in leases.beat_prompt() and '1-4 lines' not in leases.beat_prompt()


def test_beat_prompt_one_source():
    from bossy.lib import sessions
    assert sessions.beat_prompt() == leases.beat_prompt() and '/kitlib/bossy/bossy.py supervise' in leases.beat_prompt()


def test_next_beat_pace_and_live_cache(kit_env):
    nb = leases.next_beat
    assert nb(15, 15, 1, 0, False, 0, 2, 1, 1) == {'min': 5, 'why': 'fast pace: 1 new ACT'}
    assert nb(15, 15, 0, 2, False, 0, 2, 1, 1)['why'] == 'fast pace: 2 new ENV-FIX'
    assert nb(15, 16, 0, 0, True, 0, 2, 1, 1) == {'min': 8, 'why': 'quick pace: storage anomaly'}
    assert nb(15, 15, 0, 0, False, 0, 0, 0, 0) == {'min': 30, 'why': 'slow pace: nothing runs'}
    assert nb(15, 15, 0, 0, False, 0, 2, 0, 1)['why'] == 'slow pace: every agent idle'
    assert nb(15, 15, 0, 0, False, 0, 2, 1, 1) == {'min': 15, 'why': 'normal pace'}
    assert nb(25, 15, 0, 0, False, 0, 2, 1, 1) == {'min': 20, 'why': 'easing back to 15 min'}
    assert leases.live_cached('k', lambda: 1) == 1 and leases.live_cached('k', lambda: 2) == 1
    assert leases.live_cached('n', lambda: None) is None and leases.live_cached('n', lambda: 2) is None   # a None answer is cached too


def test_the_grace_starts_at_the_first_dead_look(kit_env, monkeypatch):
    """Kit review N206: looks are 10-15 min apart, so a grace counted from the last live look was over at the first dead one."""
    alive = {'v': False}
    monkeypatch.setattr(leases, 'live', lambda l: alive['v'])
    monkeypatch.setenv('KIT_PARAM_IDLE_GRACEMINUTES', '10')

    def look(minute):   # a caller that saves nothing at a dead look
        monkeypatch.setattr(leases, '_now', lambda: dt.datetime(2026, 1, 1, 3, minute, tzinfo=dt.timezone.utc))
        return leases.update_lease({'agent': 'devy-a', 'holderPid': DEAD, 'at': '2026-01-01T00:00:00Z', 'seen': '2026-01-01T00:00:00Z'})
    assert [look(0), look(9), look(11)] == [True, True, False]
    alive['v'] = True
    assert look(12) is True
    alive['v'] = False
    assert [look(13), look(22), look(24)] == [True, True, False]   # a live look in between: a new grace
    old = {'agent': 'e'}
    leases._dead_since(old, dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
    assert leases.update_lease({'agent': 'e'}) is True   # a later holder of the same name has its own


def test_slot_kept_while_its_board_row_beats(kit_env, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    ago = lambda m: paths.kit_stamp('stored', now - dt.timedelta(minutes=m))   # noqa: E731
    row = {'agent': 'devy-a', 'session': 'sA', 'status': 'working', 'holderPid': os.getpid(), 'beat': ago(40), 'joined': ago(90)}
    rf = osp.join(paths.kit_path('board', create=True), 'sA.json')
    slot = lambda: {'slot': 'repo·Osprey', 'path': 'D:/wt/repo-osprey', 'agent': 'devy-a', 'session': 'sA', 'holderPid': DEAD, 'seen': ago(30), 'graceMin': 10}  # noqa: E731
    monkeypatch.setattr(leases, '_dead_since', lambda l, now, alive=False: now - dt.timedelta(minutes=30))
    jsonio.write_atomic(rf, json.dumps(row))
    assert leases.update_lease(slot()) is True   # quiet past the grace, its row not left: never re-leased
    jsonio.write_atomic(rf, json.dumps(dict(row, beat=ago(26 * 60))))
    assert leases.update_lease(slot()) is False   # last beat older than board.rowHours
    jsonio.write_atomic(rf, json.dumps(dict(row, status='left')))
    assert leases.update_lease(slot()) is False


def test_sweep_memo_serves_one_process_scan(kit_env, monkeypatch):
    import types
    import psutil
    from _kit import status
    scans = []
    monkeypatch.setattr(os_, 'IS_WINDOWS', False)
    procs = [types.SimpleNamespace(info={'pid': pid, 'ppid': 1, 'name': n, 'cmdline': [n, arg], 'memory_info': None})
             for pid, n, arg in ((7, 'node', 'app.js'), (8, 'python', 'x.py'))]
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs, **kw: scans.append(attrs) or procs)
    monkeypatch.setattr(os_, 'PROC_MEMO', None)
    monkeypatch.setattr(status, '_JSON_MEMO', None)
    os_.sys_procs(), os_.sys_procs()
    assert len(scans) == 2   # no memo: each call scans
    scans.clear()
    status.sweep_memo()   # Start-KitSweepMemo: one snapshot for the whole sweep
    assert os_.PROC_MEMO == {} and status._JSON_MEMO == {}
    assert [p['Id'] for p in os_.sys_procs('node', no_command_line=True)] == [7] and [p['Name'] for p in os_.sys_procs()] == ['node', 'python']
    assert len(scans) == 1 and 'cmdline' in scans[0] and os_.PROC_MEMO['all'][0]['CommandLine'] == 'node app.js'   # a memo scan always has command lines
    os_.stop_process(DEAD)   # a kill drops the snapshot: the next call scans again
    os_.sys_procs()
    assert len(scans) == 2


@pytest.mark.parametrize('short', [False, True])
def test_windows_scan_takes_the_numbers_from_one_system_call(kit_env, monkeypatch, short):
    import types
    import psutil
    row = lambda start, ws=10: {'ppid': 1, 'name': 'x', 'ws': ws, 'private': 5, 'start': 133444736000000000 + start, 'cpu': 1.5}   # noqa: E731
    maps, asked, cleared = [{7: row(1), 8: row(1), 9: row(1)}, {7: row(1, 20), 8: row(2), 10: row(3)}], [], []

    def scan(attrs, **kw):
        asked.append(attrs)
        return [types.SimpleNamespace(info={k: v for k, v in {'pid': n, 'name': 'x', 'cmdline': ['x', 'a b']}.items() if k in attrs}) for n in (7, 8, 9, 10)]
    scan.cache_clear = lambda: cleared.append(1)
    monkeypatch.setattr(os_, 'IS_WINDOWS', True)
    monkeypatch.setattr(os_, 'PROC_MEMO', None)
    monkeypatch.setattr(os_, '_nt_procs', lambda: maps.pop(0))
    monkeypatch.setattr(psutil, 'process_iter', scan)
    p, = os_.sys_procs(no_command_line=short)   # 8: its pid was reused during the scan, 9 ended, 10 started
    assert (p['Id'], p['ParentId'], p['WorkingSet'], p['Private'], p['Cpu'], p['CommandLine']) == (7, 1, 20.0, 5.0, 1.5, None if short else 'x "a b"')
    assert maps == [] and set(asked[0]) <= {'pid', 'name', 'cmdline', 'exe'} and cleared == [1]   # any other field: psutil reads the whole list per protected process


@pytest.mark.skipif(os.name != 'nt', reason='never here: Windows only')
def test_windows_scan_agrees_with_psutil():
    import psutil
    me, p = psutil.Process(), next(r for r in os_.sys_procs() if r['Id'] == os.getpid())
    assert (p['ParentId'], p['Name'], p['Path'], p['Created'].timestamp()) == (me.ppid(), me.name(), me.exe(), pytest.approx(me.create_time(), abs=0.01))
    m, t = me.memory_info(), me.cpu_times()
    assert abs(p['WorkingSet'] - m.rss) < 64 * 2 ** 20 and abs(p['Private'] - m.private) < 64 * 2 ** 20 and 0 < p['Cpu'] <= t.user + t.system


def test_os_flagged_verbs(kit_env, tmp_path, monkeypatch):
    src, to = tmp_path / 'rel', tmp_path / 'apps' / 'v1'
    (src / 'sub').mkdir(parents=True)
    (src / 'a.dll').write_bytes(b'A')
    (src / 'sub' / 'b.dll').write_bytes(b'A')
    (src / 'app.aot').write_bytes(b'X')
    os_.link_files(str(src), str(to))
    libs = json.loads((to / '.libs.json').read_text(encoding='utf-8'))
    h = os_._sha1(str(src / 'a.dll')).upper()
    assert libs['a.dll'] == libs[osp.join('sub', 'b.dll')] == h and len(libs) == 3   # one stored copy per content hash
    assert (tmp_path / 'apps' / '_lib' / f'{h}.dll').read_bytes() == b'A' and (to / 'sub' / 'b.dll').read_bytes() == b'A'
    os_.link_files(str(src), str(tmp_path / 'rel2'), release=True)
    assert not (tmp_path / 'rel2' / 'app.aot').exists() and (tmp_path / 'rel2' / 'sub' / 'b.dll').read_bytes() == b'A'
    assert not (tmp_path / 'rel2' / '.libs.json').exists()
    z, s, back = tmp_path / 'b.zip', tmp_path / 'b.kcb', tmp_path / 'back.zip'
    z.write_bytes(b'zip bytes' * 50)
    pytest.importorskip('cryptography', reason='never here: no cryptography')
    monkeypatch.delenv('KIT_BACKUP_PASSPHRASE', raising=False)
    with pytest.raises(ValueError, match='no passphrase'):
        os_.seal(str(z), str(s))
    monkeypatch.setenv('KIT_BACKUP_PASSPHRASE', 'pw one')
    os_.seal(str(z), str(s))
    b = s.read_bytes()
    assert b[:4] == b'KCB1' and len(b) == 48 + 450
    os_.unseal(str(s), str(back))
    assert back.read_bytes() == z.read_bytes()
    monkeypatch.setenv('KIT_BACKUP_PASSPHRASE', 'wrong')
    with pytest.raises(ValueError, match='wrong passphrase'):
        os_.unseal(str(s), str(back))
    with pytest.raises(ValueError, match='KCB1'):
        os_.unseal(str(z), str(back))
    assert os_.unsafe_flag('Claude') == '--dangerously-skip-permissions' and os_.unsafe_flag('x') == ''


@pytest.mark.real   # the OS change event and an ended pid
def test_wait_change_wakes_on_a_rename_and_ends_at_its_time(tmp_path, monkeypatch):
    import threading
    import time
    monkeypatch.delenv('KIT_POLL_MS', raising=False)
    f = tmp_path / 'rec.json'

    def write():
        time.sleep(0.5)
        (tmp_path / 'rec.tmp').write_text('{}')
        os.replace(tmp_path / 'rec.tmp', f)
    threading.Thread(target=write).start()
    t0 = time.time()
    poll = 20 if os.name == 'nt' else 0.2   # other OS: no event source, the poll
    assert os_.wait_change(lambda: f.exists() and 'seen', [str(tmp_path)], 20, poll) == 'seen' and time.time() - t0 < 5   # Windows: the event, not the poll
    calls = []
    assert os_.wait_change(lambda: calls.append(1), [str(tmp_path)], 0.3, 0.1) is None and len(calls) >= 2   # checked again at its end
    import subprocess
    p = subprocess.Popen([sys.executable, '-c', 'pass'])
    p.wait()
    calls.clear()
    os_.wait_change(lambda: calls.append(1), [str(tmp_path)], 1, 1, pids=[p.pid])
    assert len(calls) <= 3   # an ended pid fires once, never a 10 Hz spin


CONTEND = r'''
import json, sys, time
from _kit import test_slots
kind, want, hold, out, rt = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]   # hold: seconds, or the file it waits for
got = test_slots.acquire(kind, want, wait_minutes=3, say=lambda s: None, rt=rt, poll=0.05)
import os
from _kit import paths
led = paths.kit_path('build-gate')
rec = {'kind': kind, 'got': got, 'gotAt': time.time(), 'ledger': json.load(open(os.path.join(led, f'{os.getpid()}.json')))['need']}
open(out, 'w').write(json.dumps(rec))
end = time.time() + (120 if hold.endswith('.json') else float(hold))
while time.time() < end and not os.path.isfile(hold):
    time.sleep(0.05)
freed = time.time()   # before the release: the next one may have it at once
test_slots.release(got, rt=rt)
open(out, 'w').write(json.dumps({**rec, 'freedAt': freed}))
'''


def _contender(tmp_path, rt, name, kind, want, hold):
    import subprocess
    env = {**os.environ, 'PYTHONPATH': osp.join(SRC, 'kitlib'), 'CLAUDE_RUNTIME': str(tmp_path / 'runtime'), 'KIT_PARAM_KITTESTS_SLOTS': '3'}
    return subprocess.Popen([sys.executable, '-X', 'utf8', '-c', CONTEND, kind, str(want), str(hold), str(tmp_path / f'{name}.json'), rt], env=env)


def _record(tmp_path, name, key, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        with __import__('contextlib').suppress(OSError, ValueError):
            r = json.loads((tmp_path / f'{name}.json').read_text())
            if key in r:
                return r
        time.sleep(0.05)
    raise AssertionError(f'{name}: no {key} in {timeout} s')


@pytest.mark.smoke
@pytest.mark.real   # real processes contend for one pool
def test_test_slots_serve_the_train_first_and_leave_nothing(tmp_path):   # owner 2026-12-09: the train never waits behind agent runs
    rt = str(tmp_path / 'slots')
    blocker = _contender(tmp_path, rt, 'blocker', 'agent', 3, tmp_path / 'train.json')   # until the train has its slot
    b = _record(tmp_path, 'blocker', 'gotAt')
    assert b['got'] == [1, 2]   # agent runs share all but one slot (3 slots)
    agent = _contender(tmp_path, rt, 'agent', 'agent', 2, 0.2)
    qf = osp.join(rt, 'queue', f'{agent.pid}.json')
    for _ in range(1200):   # the agent run queues first
        if osp.isfile(qf):
            break
        time.sleep(0.05)
    assert osp.isfile(qf), 'the agent run never queued'
    train = _contender(tmp_path, rt, 'train', 'train', 3, 3)
    t = _record(tmp_path, 'train', 'gotAt')
    for p in (blocker, agent, train):
        assert p.wait(60) == 0
    b, a, t = (_record(tmp_path, n, 'freedAt') for n in ('blocker', 'agent', 'train'))
    assert (b['ledger'], t['ledger'], a['ledger']) == (1.0, 0.5, 1.0)   # the gate counts each run's slots (SLOT_GB each)
    assert t['got'] == [3] and t['gotAt'] < b['freedAt']   # the kept slot: the train never waits behind agent runs
    assert a['gotAt'] > t['freedAt'] and len(a['got']) == 2   # the earlier queued agent run waits while the train runs
    ledger = osp.join(tmp_path, 'runtime', 'work', 'build-gate')   # the children's runtime
    assert not [n for n in os.listdir(rt) if n.endswith('.json')] and not os.listdir(osp.join(rt, 'queue'))   # no lease or queue entry left
    assert not osp.isdir(ledger) or not [f for f in os.listdir(ledger) if f.endswith('.json')]


# a runner (argv: job | plain) -> its child (no mark) -> a grandchild with the runner's mark; each prints its pid
RUNNER = r'''
import os, subprocess, sys, time
from _kit import proc, test_slots
if sys.argv[1] == 'job':
    proc.children_end_with_me()
sleep = 'import time; time.sleep(60)'
env = {**os.environ, test_slots.RUN_ENV: test_slots.run_mark(os.getpid(), proc.pid_start(os.getpid()))}
mid = f'import subprocess, sys, time; print(subprocess.Popen([sys.executable, "-c", {sleep!r}]).pid, flush=True); time.sleep(60)'
c = subprocess.Popen([sys.executable, '-c', mid], env=env, stdout=subprocess.PIPE, text=True)
print(proc.pid_start(os.getpid()), c.pid, c.stdout.readline().strip(), flush=True)
time.sleep(60)
'''


def _runner(mode):
    """(Popen, its lease, child pid, grandchild pid) of a live runner."""
    import subprocess
    p = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', RUNNER, mode], env={**os.environ, 'PYTHONPATH': osp.join(SRC, 'kitlib')}, stdout=subprocess.PIPE, text=True)
    start, child, grand = p.stdout.readline().split()
    return p, {'slot': 1, 'kind': 'agent', 'pid': p.pid, 'pidStart': start, 'at': start}, int(child), int(grand)


def _gone(pid, timeout=20):
    from _kit import proc
    end = time.time() + timeout
    while proc.pid_alive(pid) and time.time() < end:
        time.sleep(0.05)
    return not proc.pid_alive(pid)


@pytest.mark.real   # a real process that outlives its limit
def test_a_timed_out_program_returns_though_its_pipes_stay_open(monkeypatch):
    from _kit import proc
    kill, left = proc.kill_tree, []
    monkeypatch.setattr(proc, 'kill_tree', left.append)
    t = time.time()
    try:
        r = proc.run_exe(sys.executable, ['-c', 'import time; time.sleep(30)'], timeout=1)
        assert r.timed_out and time.time() - t < 15
    finally:
        kill(left[0])


@pytest.mark.real   # real process trees
def test_test_slot_is_freed_when_its_runner_and_all_it_started_are_gone(tmp_path):
    """No child: freed at once. A living child or grandchild (its parent dead) holds the slot. A reused pid and its children are not the old run."""
    import psutil
    from _kit import proc, test_slots
    rt, f = str(tmp_path / 'slots'), tmp_path / 'slots' / '1.json'
    os.makedirs(rt)
    dead = {'slot': 1, 'kind': 'agent', 'pid': 2 ** 22 + 7, 'pidStart': proc.pid_start(os.getpid()), 'at': '2020-01-01T00:00:00Z'}
    f.write_text(json.dumps(dead), encoding='utf-8')
    assert test_slots.held(rt, write=False) == {} and f.exists()   # a reader removes nothing
    assert test_slots.held(rt) == {} and not f.exists()
    p, lease, child, grand = _runner('plain')
    try:
        f.write_text(json.dumps(lease), encoding='utf-8')
        assert test_slots.held(rt)[1]['orphans'] == []   # its runner lives
        reused = {**dead, 'pid': os.getpid(), 'pidStart': '2020-01-01T00:00:00.0000000Z'}   # this process has the old runner's pid now, and living children
        assert not {p.pid, child, grand} & set(test_slots.runner_children(reused))
        p.kill()
        p.wait(20)
        assert test_slots.held(rt)[1]['orphans'] == [child, grand] and f'freed when process {child}, {grand} ends' in test_slots.lines(rt)[1]
        psutil.Process(child).kill()
        assert _gone(child) and test_slots.held(rt)[1]['orphans'] == [grand]   # only its mark tells whose it is
        psutil.Process(grand).kill()
        assert _gone(grand) and test_slots.held(rt) == {} and not f.exists()
    finally:
        for x in (p.pid, child, grand):
            proc.kill_tree(x)


def test_a_process_below_the_runners_old_pid_is_not_its_child_and_a_runner_is_looked_at_once(tmp_path, monkeypatch):
    """pid 1000 went to another program that started 9002 and ended; a runner that ends between two looks still has its child looked for."""
    import psutil
    from types import SimpleNamespace
    from _kit import os_, status, test_slots
    o = {'slot': 1, 'kind': 'agent', 'pid': 1000, 'pidStart': '2026-01-01T00:00:00.0000000Z', 'at': '2026-01-01T00:00:00Z'}
    mark = test_slots.run_mark(o['pid'], o['pidStart'])

    def fake(env, kids=()):
        return SimpleNamespace(environ=lambda: env, children=lambda recursive: [SimpleNamespace(pid=k) for k in kids])
    procs = {9001: fake({test_slots.RUN_ENV: mark}, [9003]), 9002: fake({}), 9003: fake({})}
    monkeypatch.setattr(os_, 'proc_starts', lambda: {**{pid: (4e9 + pid, 'x') for pid in procs}, 1000: (1.0, 'x')})   # 1000 started before the run: never opened
    monkeypatch.setattr(psutil, 'Process', procs.__getitem__)
    assert test_slots.runner_children(o) == [9001, 9003]
    monkeypatch.undo()
    assert abs(os_.proc_starts()[os.getpid()][0] - psutil.Process().create_time()) < 1   # the real list
    monkeypatch.setattr(os_, 'proc_starts', lambda: {1: (5e8, 'Claude.exe'), 2: (0, 'claude'), 3: (5e8, 'node.exe')})
    assert [t.timestamp() for t in status.claude_starts()] == [5e8]
    monkeypatch.setattr(test_slots, 'runner_children', lambda o: [9001, 9003])
    looks = iter([True, False])
    monkeypatch.setattr(test_slots, 'pid_alive', lambda pid, start=None: next(looks))
    (tmp_path / '1.json').write_text(json.dumps(o), encoding='utf-8')
    assert test_slots.held(str(tmp_path))[1]['orphans'] == []
    assert test_slots.held(str(tmp_path))[1]['orphans'] == [9001, 9003]


@pytest.mark.real   # a real job object
@pytest.mark.skipif(os.name != 'nt', reason='never here: job objects are Windows; elsewhere SIGTERM ends the tree')
def test_a_killed_runner_takes_its_children_down():
    from _kit import proc
    p, _, child, grand = _runner('job')
    try:
        assert proc.pid_alive(child) and proc.pid_alive(grand)
        p.kill()   # as TaskStop does: no clean-up code of its own runs
        p.wait(20)
        assert _gone(child) and _gone(grand)
    finally:
        for x in (p.pid, child, grand):
            proc.kill_tree(x)


@pytest.mark.real   # two real waiters
def test_one_of_two_waiters_gets_a_freed_test_slot(tmp_path):
    from _kit import proc, test_slots
    rt = tmp_path / 'slots'
    rt.mkdir()
    p, lease, child, grand = _runner('plain')
    mine = {'slot': 2, 'kind': 'agent', 'pid': os.getpid(), 'pidStart': proc.pid_start(os.getpid()), 'at': lease['at']}   # 3 slots, one kept for the train
    try:
        for o in (lease, mine):
            (rt / f"{o['slot']}.json").write_text(json.dumps(o), encoding='utf-8')
        waiters = [_contender(tmp_path, str(rt), n, 'agent', 2, 1) for n in ('w1', 'w2')]
        end = time.time() + 60
        while len(os.listdir(rt / 'queue') if (rt / 'queue').is_dir() else []) < 2 and time.time() < end:
            time.sleep(0.05)
        p.kill()
        time.sleep(1)
        assert not list(tmp_path.glob('w*.json'))   # its children still run: nobody gets it
        proc.kill_tree(child)
        assert [w.wait(200) for w in waiters] == [0, 0]
        first, second = sorted((_record(tmp_path, n, 'freedAt') for n in ('w1', 'w2')), key=lambda r: r['gotAt'])
        assert first['got'] == second['got'] == [1] and second['gotAt'] >= first['freedAt']   # one after the other
    finally:
        for x in (p.pid, child, grand):
            proc.kill_tree(x)
    assert list(test_slots.held(str(rt))) == [2]


W = lambda pid, agent: {'kind': 'agent', 'pid': pid, 'agent': agent, 'at': f'2026-01-01T00:00:0{pid}Z', 'want': 5}   # a waiting run, by age


@pytest.mark.parametrize('me,live,waiting,want', [
    ({'kind': 'agent', 'pid': 1, 'want': 3}, {}, [{'kind': 'hold', 'pid': 9}, {'kind': 'agent', 'pid': 1}], []),   # a train's turn queues agent runs
    ({'kind': 'agent', 'pid': 1, 'want': 3}, {1: {'kind': 'train'}}, [{'kind': 'agent', 'pid': 1}], []),   # a running train too
    ({'kind': 'wide', 'pid': 1, 'want': 3}, {1: {'kind': 'agent'}}, [{'kind': 'wide', 'pid': 1}], []),   # a wide run waits for agent runs
    ({'kind': 'agent', 'pid': 2, 'want': 5}, {1: {'agent': 'c'}}, [W(1, 'a'), W(2, 'b')], []),   # one free slot: the oldest
    ({'kind': 'agent', 'pid': 1, 'want': 5}, {}, [W(1, 'a')], [1, 2]),   # alone: every free slot but the train's
    ({'kind': 'agent', 'pid': 1, 'want': 1}, {}, [{**W(1, 'a'), 'want': 1}], [1]),   # no more than it asks for (high RAM, KIT_TESTS_WORKERS)
    ({'kind': 'agent', 'pid': 1, 'want': 5}, {}, [W(1, 'a'), W(2, 'b')], [1]),   # another waits: shared
    ({'kind': 'agent', 'pid': 2, 'want': 1}, {4: {'agent': 'b'}}, [W(1, 'a'), {**W(2, 'b'), 'want': 1, 'landing': True}], [1]),   # a landing job's run first, even the youngest
    ({'kind': 'agent', 'pid': 1, 'want': 5}, {4: {'agent': 'b'}}, [W(1, 'a'), {**W(2, 'b'), 'want': 1, 'landing': True}], []),
    ({'kind': 'agent', 'pid': 1, 'want': 5}, {4: {'agent': 'a'}}, [W(1, 'a'), W(2, 'b')], []),   # the agent holding the fewest, not the oldest run
    ({'kind': 'agent', 'pid': 2, 'want': 5}, {4: {'agent': 'a'}}, [W(1, 'a'), W(2, 'b')], [1]),
    ({'kind': 'agent', 'pid': 2, 'want': 5}, {1: {'agent': 'c'}}, [{**W(1, 'w'), 'kind': 'wide'}, W(2, 'b')], []),   # nobody passes a wide run whose turn it is
    ({'kind': 'agent', 'pid': 2, 'want': 5}, {}, [{'kind': 'agent', 'pid': 1, 'want': 5}, W(2, 'b')], []),   # an older checkout's run (no agent) first: nobody passes it
    ({'kind': 'agent', 'pid': 1, 'want': 5}, {}, [W(1, 'a'), {'kind': 'agent', 'pid': 2, 'want': 5}], [1, 2]),   # behind: no slot waits for it
    ({'kind': 'train', 'pid': 9, 'want': 3}, {i: {'kind': 'agent'} for i in (1, 2, 3)}, [{'kind': 'train', 'pid': 9}], [4]),   # a set number under the held slots
    ({'kind': 'agent', 'pid': 1, 'want': 5}, {1: {'agent': 'c'}, 2: {'agent': 'c'}, 3: {'agent': 'd'}}, [W(1, 'a')], []),   # more held than the count: none
    ({'kind': 'train', 'pid': 1, 'want': 3}, {1: {'kind': 'agent'}, 2: {'kind': 'agent'}}, [{'kind': 'hold', 'pid': 9}, {'kind': 'train', 'pid': 1}], [3]),
])
def test_test_slot_grant_order(me, live, waiting, want):
    from _kit import test_slots
    assert test_slots._grant(me, live, waiting, 3) == want


@pytest.mark.parametrize('held,waiting,want', [   # a set number of 12: 11 for agent runs
    (0, 'a', 3),
    (7, 'a', 3),   # others at work: as many as alone, never fewer while they are free
    (10, 'a', 1),   # the last one but the train's
    (0, 'abcdef', 2),
])
def test_a_run_leaves_test_slots_for_the_next_ones(held, waiting, want):   # owner 2026-12-24: each agent has its own slot
    from _kit import test_slots
    live = {i: {'kind': 'agent', 'agent': f'h{i}'} for i in range(20, 20 + held)}
    runs = [W(i, a) for i, a in enumerate(waiting, 1)]
    assert len(test_slots._grant(runs[0], live, runs, 12, cap=True)) == want


def test_a_landing_run_takes_the_first_free_slot_not_all(tmp_path, monkeypatch):
    from _kit import test_slots
    runs = [W(1, 'a'), W(2, 'b'), {**W(3, 'c'), 'landing': True}]
    assert [len(test_slots._grant(r, {}, runs, 4)) for r in runs] == [1, 1, 1] and [len(test_slots._grant(r, {}, runs, 2)) for r in runs] == [0, 0, 1]
    seen = []
    monkeypatch.setattr(test_slots, '_grant', lambda me, *a, **k: seen.append(me['landing']) or [1])
    monkeypatch.setattr(test_slots, 'fixed', lambda: 3)
    monkeypatch.setattr(test_slots, '_ledger', lambda *a, **k: None)
    for mark in ('1', ''):
        monkeypatch.setenv('KIT_TESTS_LANDING', mark)
        test_slots.acquire('agent', 1, rt=str(tmp_path / f's{mark}'))
    assert seen == [True, False]


def test_a_waiting_run_follows_a_changed_slot_setting(tmp_path, monkeypatch):
    """Queued under auto on a busy machine, the file then says 12: capped, no more samples. Back on auto: uncapped."""
    from _kit import config, proc, test_slots
    conf, rt, load, seen = tmp_path / 'kit.local.json', tmp_path / 'slots', [_load(99)], []
    put = lambda v: conf.write_text(json.dumps({'kitTests': {'slots': v}}), encoding='utf-8')
    monkeypatch.delenv('KIT_PARAM_KITTESTS_SLOTS', raising=False)
    monkeypatch.setattr(config, 'config_file', lambda kit=None: str(conf))
    monkeypatch.setattr(test_slots, '_ledger', lambda *a, **k: None)
    monkeypatch.setattr(test_slots, 'maximum', lambda: 8)
    rt.mkdir()
    for n in (1, 2):
        (rt / f'{n}.json').write_text(json.dumps({'slot': n, 'kind': 'agent', 'agent': 'b', 'pid': os.getpid(), 'pidStart': proc.pid_start(os.getpid())}), encoding='utf-8')

    def sample():
        seen.append(1)
        if load[0]['cpu'] == 99:
            put(12)
        return load[0]
    monkeypatch.setattr(test_slots, 'sample', sample)
    ask = lambda: test_slots.acquire('agent', 8, rt=str(rt), agent='a', say=lambda s: None, wait_minutes=0.5, poll=0.01)
    put('auto')
    config.reload()
    try:
        assert ask() == [3, 4, 6] and len(seen) == 1   # 9 free for agent runs: RUN_SLOTS
        test_slots.release([1, 2, 3, 4, 6], rt=str(rt))
        put('auto')
        load[0] = _load(10)
        assert ask() == [1, 2, 3, 4, 6, 7]   # auto: no cap
    finally:
        monkeypatch.undo()
        config.reload()


def test_agent_runs_leave_the_slot_number_an_older_train_looks_for():
    from _kit import test_slots
    assert test_slots._grant({'kind': 'agent', 'pid': 1, 'want': 8}, {}, [{**W(1, 'a'), 'want': 8}], 8) == [1, 2, 3, 4, 6, 7, 8]


def _load(cpu, at=1000.0, free=30.0):
    return {'at': at, 'cpu': cpu, 'freeGB': free, 'keep': 9.0, 'cores': 24}


def _held(n):
    return {i: {'kind': 'agent', 'agent': 'a'} for i in range(1, n + 1)}


@pytest.mark.parametrize('st,load,held,want', [   # 24 cores: one slot = 12.5 %; most 8
    ({}, _load(10), 0, (7, True)),   # an empty pool: all that fits the free CPU
    ({}, _load(60), 0, (3, True)),
    ({}, _load(75), 0, (2, False)),   # others' load: the floor
    ({}, _load(10, free=9.2), 0, (2, False)),   # no memory
    ({}, None, 0, (5, False)),   # unreadable
    ({'n': 8, 'grow': True}, None, 7, (8, False)),   # unreadable: the train's slot stays kept
    ({'n': 4, 'grow': True, 'at': 900.0}, _load(40), 3, (5, True)),   # room: one more, not all that fits
    ({'n': 5, 'grow': True, 'at': 900.0}, _load(40), 3, (5, True)),   # the last new slot is still free
    ({'n': 4, 'grow': True, 'at': 980.0}, _load(40), 3, (4, True)),   # the last one's load has not shown yet
    ({'n': 4, 'grow': True, 'at': 1002.0}, _load(40), 3, (4, True)),   # granted while this run was sampling
    ({'n': 4, 'grow': True, 'at': 90000.0}, _load(40), 3, (5, True)),   # the clock was set back
    ({'n': 6, 'grow': True, 'at': 900.0}, _load(90), 3, (4, False)),   # busy: freed slots stay free, the running three go on
    ({'n': 4, 'grow': False, 'at': 900.0}, _load(72), 3, (4, False)),   # closed: opens under the start limit only
    ({'n': 4, 'grow': True, 'at': 900.0}, _load(72), 3, (5, True)),   # open: goes on to the stop limit
    ({'n': 8, 'grow': True, 'at': 900.0}, _load(10), 7, (8, True)),   # never over the maximum
])
def test_auto_slot_count_follows_the_load(st, load, held, want):
    from _kit import test_slots
    got = test_slots._auto(st, load, _held(held), 8)
    assert (got['n'], got['grow']) == want


def test_auto_slots_grant_one_new_slot_per_settle_time(tmp_path, monkeypatch):
    """Three agents ask in turn on a machine with room: the first takes what fits, each later one waits for the last one's load to show; the maximum
    follows cores and memory; a set number samples nothing."""
    import types
    from _kit import gate, proc, test_slots
    rt, clock, seen = str(tmp_path / 'slots'), [1000.0], []
    monkeypatch.setattr(test_slots, 'fixed', lambda: 0)
    monkeypatch.setattr(gate, 'sys_mem', lambda: {'TotalGB': 64.0, 'AvailGB': 30.0})
    monkeypatch.setattr(gate, 'keep_free_gb', lambda m=None: 10.0)
    monkeypatch.setattr(os, 'cpu_count', lambda: 24)
    assert test_slots.maximum() == 8
    monkeypatch.setattr(os, 'cpu_count', lambda: 4)
    assert test_slots.maximum() == 2
    monkeypatch.setattr(os, 'cpu_count', lambda: None)
    assert test_slots.maximum() == 5
    monkeypatch.setattr(os, 'cpu_count', lambda: 24)
    monkeypatch.setattr(test_slots, '_ledger', lambda *a, **k: None)
    monkeypatch.setattr(test_slots, 'time', types.SimpleNamespace(time=lambda: clock[0], sleep=lambda s: None, strftime=time.strftime, localtime=time.localtime))

    def sample():
        seen.append(clock[0])
        clock[0] += 5
        return _load(60, at=seen[-1])
    monkeypatch.setattr(test_slots, 'sample', sample)
    ask = lambda who: test_slots.acquire('agent', 8, rt=rt, agent=who, say=lambda s: None, wait_minutes=5)
    assert ask('a') == [1, 2] and len(seen) == 1   # 60 % used: two more slots fit
    assert ask('b') == [3] and clock[0] - 1005 >= 30
    t = clock[0]
    assert ask('c') == [4] and clock[0] - t >= 30
    assert test_slots.lines(rt)[0].startswith('  test slots: 4 of 5 held (auto, at most 8; CPU 60%, 30.0 GB free at ')
    test_slots.release([1, 2, 3, 4], rt=rt)
    monkeypatch.setattr(test_slots, 'fixed', lambda: 3)
    seen.clear()
    assert ask('a') == [1, 2] and not seen and test_slots.status(rt)['auto'] == ''


def test_test_slot_prune_drops_broken_extra_and_old_slots_never_a_leased_one(tmp_path):   # /learny: a broken slot is rebuilt on its next lease
    from _kit import paths, proc, test_slots
    rt, past = tmp_path / 'slots', str(test_slots.maximum() + 1)
    for n in ('1', '2', past, '0-kit'):
        (rt / n / 'git' / '.claude' / '.git' / 'objects' / 'info').mkdir(parents=True)
        (rt / n / 'git' / '.claude' / '.git' / 'objects' / 'info' / 'alternates').write_text(str(tmp_path / 'gone') + '\n', encoding='utf-8')
    os.utime(rt / '0-kit', (1, 1))
    (rt / '2.json').write_text(json.dumps({'slot': 2, 'kind': 'agent', 'pid': os.getpid(), 'pidStart': proc.pid_start(os.getpid()), 'at': paths.kit_stamp()}), encoding='utf-8')
    gone = []
    test_slots.prune(lambda p, why: gone.append((re.sub(r'[.]\d{10,}(?=[.]dead$)', '', osp.basename(p)), why)), rt=str(rt))   # the time in the name
    assert sorted(n for n, _ in gone) == ['0-kit', '1.dead', f'{past}.dead'] and 'alternate object store' in dict(gone)['1.dead'] and 'past kitTests.slots' in dict(gone)[f'{past}.dead']
    assert test_slots.lines(str(rt))[1].startswith('  test slot 2: agent')


def test_a_run_of_seconds_does_not_count_against_its_owner():
    from crafty.lib.gate import recent_starts
    ev = [{'event': e, 'owner': o, 'sec': n} for e, o, n in (('start', 'a', 0), ('end', 'a', 5), ('start', 'a', 0), ('end', 'a', 90), ('start', 'b', 0), ('end', 'c', 3))]
    assert recent_starts(ev) == {'a': 1, 'b': 1}


@pytest.mark.real
@pytest.mark.parametrize('why', ['disk', 'mem', 'parallel'])
def test_a_gate_ticket_says_which_limit_holds_it(kit_env, monkeypatch, tmp_path, why):
    """envy stops idle services for a memory wait only, so the ticket names the limit."""
    import glob
    from _kit import proc
    from crafty.lib import gate as g
    monkeypatch.setenv('CLAUDE_GATE_KEEP_FREE_GB', '100000' if why == 'mem' else '-1000')
    monkeypatch.setattr(gate, 'disk_hold', lambda *a, **k: {'root': 'x'} if why == 'disk' else None)
    monkeypatch.setattr(gate, 'hold_text', lambda dh: 'disk hold')
    if why == 'parallel':   # one build already runs: this process
        os.makedirs(gate.gate_ledger(), exist_ok=True)
        with open(osp.join(gate.gate_ledger(), f'{os.getpid()}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'pid': os.getpid(), 'start': proc.pid_start(os.getpid()), 'gate': os.getpid(), 'owner': 'x', 'need': 0.1, 'kind': 'x', 'cmd': 'x', 'dir': str(tmp_path), 'started': ''}, fh)

    class Seen(Exception):
        pass

    def say(text, *a, **k):
        if '[gate] waiting' in text:
            got = [jsonio.read_json(f).get('wait') for f in glob.glob(osp.join(gate.gate_ledger(), 'queue', '*.json'))]
            raise Seen(got)
    monkeypatch.setattr(g, '_say', say)
    with pytest.raises(Seen) as seen:
        g.gate('echo x', dir=str(tmp_path), max_parallel=1 if why == 'parallel' else 0, wait_minutes=1)
    assert seen.value.args[0] == [why]
