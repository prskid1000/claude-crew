"""_kit.gate, _kit.os_, _kit.leases (_kit OS, gate, GPU, locks, leases) + the skeleton's config / jsonio / paths helpers;
crafty local run's seat lease and its cloud fallback.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area gate-os-leases. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt
import json
import os
import os.path as osp
import sys

import pytest

from _kit import config, gate, jsonio, leases, os_, paths

DEAD = 2 ** 22 + 7   # a pid no process holds here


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
    assert {'TotalGB', 'AvailGB', 'FreeGB'} <= set(m) and m['TotalGB'] > 0 and gate.gate_avail_gb(m) > 0 and gate.free_gb() > 0
    monkeypatch.delenv('CLAUDE_GATE_KEEP_FREE_GB', raising=False)
    monkeypatch.setattr(gate, 'setting', lambda k, d=None: d)   # gate.keepFreeGB unset: max(6, 15 % of RAM)
    assert gate.keep_free_gb({'TotalGB': 16}) == 6.0 and gate.keep_free_gb({'TotalGB': 64}) == 10.0
    monkeypatch.setattr(gate, 'setting', lambda k, d=None: 0)   # a set 0 is kept, never the default
    assert gate.keep_free_gb({'TotalGB': 64}) == 0.0
    monkeypatch.setenv('CLAUDE_GATE_KEEP_FREE_GB', '3.5')
    assert gate.keep_free_gb({'TotalGB': 64}) == 3.5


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


def test_os_files_links_memo_procs(kit_env, tmp_path):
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
    os_.dir_link(ln, str(tmp_path / 'tgt'))
    assert osp.isfile(osp.join(ln, 'f')) and os_.dir_links(str(tmp_path / 'tree')) == [ln]
    os_.remove_dir_link(ln)
    assert not osp.lexists(ln) and (tmp_path / 'tgt' / 'f').exists()   # the target's content stays
    cache, calls = {}, []
    get = lambda: calls.append(1) or 5   # noqa: E731
    assert os_.memo(cache, 'k', 60, get) == 5 and os_.memo(cache, 'k', 60, get) == 5 and len(calls) == 1
    assert os_.memo(cache, 'n', 60, lambda: None) is None and 'n' not in cache
    snap = {'procs': {1: 1 << 30, 2: 1 << 30, 3: 1 << 29}, 'kids': {1: [2], 2: [3, 1]}, 'names': {}}
    assert os_.tree_gb(1, snap) == 2.5   # a loop back to the root counts once
    s = os_.proc_snap()
    assert os.getpid() in s['procs'] and os_.sys_procs(no_command_line=True)
    if os.name == 'nt':
        assert all({'LocalPort', 'State', 'OwningProcess'} <= set(r) for r in os_.tcp_rows())
    assert os_.resolve_tool('no-such-tool-xyz', 'python', 'python3') and os_.resolve_tool('no-such-tool-xyz') is None


@pytest.mark.real   # a real process tree
@pytest.mark.skipif(os.name != 'nt', reason='Windows only')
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


def test_read_json_files_max_age(tmp_path):
    import time
    from _kit.status import read_json_files as rd
    (tmp_path / 'old.json').write_text('{"id":"old"}')
    (tmp_path / 'new.json').write_text('{"id":"new"}')
    t = time.time() - 9 * 3600
    os.utime(tmp_path / 'old.json', (t, t))
    assert [x['id'] for x in rd(str(tmp_path), '*.json', 6)] == ['new'] and sorted(x['id'] for x in rd(str(tmp_path))) == ['new', 'old']
    real = os.stat   # a file removed between the listing and its stat is skipped
    gone = lambda p, *a, **k: (_ for _ in ()).throw(FileNotFoundError(p)) if str(p).endswith('old.json') else real(p, *a, **k)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, 'stat', gone)
        assert [x['id'] for x in rd(str(tmp_path))] == ['new']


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


def test_coordinator_lease_lives_on_coord_at_not_mtime(kit_env, monkeypatch):
    """The server's sweep writes supervise-state too: only the heartbeat's coordAt keeps a main / coordinator lease live."""
    f = paths.kit_path('supervise-state', create=True)
    l = {'agent': 'coordinator', 'holderPid': 999999}
    monkeypatch.setattr(leases, 'holder_alive', lambda l: False)
    for at, want in (('2020-01-01T00:00:00Z', False), (leases._now().isoformat(), True)):
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump({'coordAt': at}, fh)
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


def test_slot_kept_while_its_board_row_beats(kit_env):
    now = dt.datetime.now(dt.timezone.utc)
    ago = lambda m: paths.kit_stamp('stored', now - dt.timedelta(minutes=m))   # noqa: E731
    row = {'agent': 'devy-a', 'session': 'sA', 'status': 'working', 'holderPid': os.getpid(), 'beat': ago(40), 'joined': ago(90)}
    rf = osp.join(paths.kit_path('board', create=True), 'sA.json')
    slot = lambda: {'slot': 'repo·Osprey', 'path': 'D:/wt/repo-osprey', 'agent': 'devy-a', 'session': 'sA', 'holderPid': DEAD, 'seen': ago(30), 'graceMin': 10}  # noqa: E731
    jsonio.write_atomic(rf, json.dumps(row))
    assert leases.update_lease(slot()) is True   # quiet past the grace, its row not left: never re-leased
    jsonio.write_atomic(rf, json.dumps(dict(row, beat=ago(26 * 60))))
    assert leases.update_lease(slot()) is False   # last beat older than board.rowHours
    jsonio.write_atomic(rf, json.dumps(dict(row, status='left')))
    assert leases.update_lease(slot()) is False


def test_skeleton_config_jsonio_paths(kit_env):
    assert paths.fnv('abc é') == 'e7f29488' and paths.hash_text('x') == '2D711642B726B04401627CA9FBAC32F5C8530FB1903CC4DB02258717921A4881'
    assert paths.task_id_ok('CU-1') and not paths.task_id_ok('--help') and not paths.task_id_ok(' x')
    o = {}
    config.set_cfg_at(o, 'a.b.c', 1)
    assert config.cfg_at(o, 'a.b.c') == 1 and config.cfg_at(o, 'a.x.c') is None
    config.set_cfg_at(o, 'a.b.c', None)
    assert o == {'a': {'b': {}}} and config._empty('') and config._empty([]) and not config._empty(0) and not config._empty(False)
    assert config.merge_config({'r': [{'name': 'x', 'a': 1}], 'k': 1}, {'r': [{'name': 'x', 'b': 2}, {'name': 'y'}]}) == {'r': [{'name': 'x', 'a': 1, 'b': 2}, {'name': 'y'}], 'k': 1}
    assert config.resolve_config({'t': 1, '_locks': {'t': True}}, None, {'t': 2, 'u': 3}) == {'t': 1, '_locks': {'t': True}, 'u': 3}
    assert config.split_list(["'a b', 'c'", 'd,e']) == ['a b', 'c', 'd', 'e']
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        json.dump({'tracker': {'type': 'local'}, 'guard': {'envChangeCommands': ['kubectl apply']}}, fh)
    config.reload()
    assert dict(config.layers())['machine']['tracker']['type'] == 'local' and config.setting('tracker.type') == 'local'
    assert isinstance(config.vocab(osp.dirname(osp.dirname(osp.dirname(osp.abspath(config.__file__))))), dict)
    assert 'kubectl apply' in jsonio.env_change_rx()
    f = osp.join(kit_env, 'x.json')
    open(f, 'w').close()
    assert jsonio.bak_name(f) == f + '.bak'
    open(f + '.bak', 'w').close()
    jsonio.bak_name(f)
    assert osp.exists(f + '.bak.prev') and not osp.exists(f + '.bak')
    jsonio.update_tracking(lambda t: t['tasks'].update({'T1': {'mrs': ['r!1']}, 'T2': {}}))
    jsonio.set_task_fields('T1', {'state': 'done'})
    t = jsonio.read_tracking()
    assert t['tasks']['T1'] == {'mrs': ['r!1'], 'state': 'done'} and 'T2' in t['tasks']
    assert not jsonio.remove_gone_task('T2', 'timeout') and jsonio.remove_gone_task('T2', 'HTTP 404: task not found')
    assert 'T2' not in jsonio.read_tracking()['tasks'] and jsonio.read_state(paths.task_file('T2'))['task'] == 'T2'   # docs stay
    with pytest.raises(ValueError):
        jsonio.update_task_index('-x', lambda x: None)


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
    pytest.importorskip('cryptography')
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


def test_local_run_falls_back_to_the_cloud_on_every_failure(kit_env, tmp_path, monkeypatch):
    """crafty local run (the local-model seat lease): down, no seat, slow, a reply the schema cannot take: exit 3 FALLBACK, logged;
    one ackable WATCH (no overflow); no schema: never starts; the probe runs before the RAM check; seat waits are learned."""
    from _kit import cli
    from _kit.proc import ExeResult
    from crafty.lib import local_model as lm, video
    logged, real_state = [], video.local_ai_state
    monkeypatch.setattr(lm, 'resolve_run_on', lambda u: {'unit': u, 'on': 'local', 'why': 'models.runOn', 'mode': 'mixed'})
    monkeypatch.setattr(lm, 'add_run_on_fallback', lambda u, w, kind='fallback', **k: kind == 'fallback' and logged.append(w))
    jf, job = str(tmp_path / 'job.json'), {'unit': 'steppy:ci', 'agentType': 'steppy', 'prompt': 'STEP: x', 'schema': {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok', 'output']}}

    def run(res, dl=0, jb=None):   # the job's files go with each run: written again
        with open(jf, 'w', encoding='utf-8') as h:
            h.write(json.dumps(job if jb is None else jb))
        seen['n'] = 0
        monkeypatch.setattr(lm, 'kit_cmd', lambda *a, **k: seen.update(a=a, n=seen['n'] + 1) or res)
        try:
            return lm._run_job(jf, '', dl, 'a1')
        except cli.Stop as e:
            return (e.code, e.msg)
    seen = {}
    assert run(None, jb=[1]) == (3, 'FALLBACK cloud: ? the job file is no JSON object') and not osp.exists(jf)   # a bad job file: cloud, removed
    with pytest.raises(cli.Stop) as gone:
        lm._run_job(str(tmp_path / 'none.json'), '', 0, 'a1')
    assert gone.value.code == 3 and gone.value.msg.startswith('FALLBACK cloud: ?') and len(logged) == 2
    logged.clear()   # the launcher cases below count their own fallbacks
    down = run(ExeResult(1, 'REFUSED local claude: no local model server at http://localhost:1 (refused)', ''))
    assert down[0] == 3 and down[1].startswith('FALLBACK cloud: steppy:ci launcher exit 1')
    assert run(ExeResult(3, 'OVERFLOW cloud: local model seats full (1/1: b) -> run this step on the cloud', ''))[1].startswith('FALLBACK cloud: ')
    assert run(ExeResult(124, '', '', True))[1].startswith('FALLBACK cloud (started): steppy:ci no answer in 540 s')
    half = run(ExeResult(0, json.dumps({'result': '{"ok": "true", "output": "x"}'}), ''))   # every schema rule, not only the required keys
    assert half[0] == 3 and 'schema invalid: $.ok: expected boolean' in half[1] and half[1].startswith('FALLBACK cloud (started)')
    assert 'no JSON answer (sorry)' in run(ExeResult(0, json.dumps({'result': 'sorry'}), ''))[1]
    rep = run(ExeResult(0, json.dumps({'structured_output': {'ok': True, 'output': 'done'}}), ''))
    assert rep.split(' ', 2)[:2] == ['REPLY', lm.paths.fnv(rep.split(' ', 2)[2])] and json.loads(rep.split(' ', 2)[2]) == {'ok': True, 'output': 'done'} and not osp.exists(jf)
    run(ExeResult(3, 'QUEUED: seats full after 1 min -> rerun', ''), 360)
    a = list(seen['a'])
    assert float(a[a.index('-WaitMinutes') + 1]) == 1.0 and '-SchemaFile' in a and '-DeadlineSec' in a   # (360 - 300) / 60: the answer keeps 5 min
    assert len(logged) == 6 and logged[-1].startswith('launcher exit 3: QUEUED')
    cut = run(ExeResult(0, json.dumps({'result': '', 'stop_reason': 'max_tokens', 'num_turns': 4}), ''))   # out of tokens: a failed answer, the cloud redoes it
    assert cut[1].startswith('FALLBACK cloud (started): steppy:ci token limit')
    blip = run(ExeResult(11, json.dumps({'is_error': True, 'num_turns': 1, 'result': 'API Error: 400 bad'}), ''))   # refused before any tool: once more, then not started
    assert seen['n'] == 2 and blip[1].startswith('FALLBACK cloud: steppy:ci client exit 11')
    monkeypatch.setenv('KIT_SMOKE_NONCE', '')
    monkeypatch.setattr(lm, 'kit_cmd', lambda *a, **k: ExeResult(0, json.dumps({'structured_output': {'ok': True, 'output': os.environ['KIT_SMOKE_NONCE']}}), ''))
    assert lm._smoke('a1').startswith('SMOKE ok')   # the shell value came back: Bash ran in a step with a schema
    monkeypatch.setattr(lm, 'kit_cmd', lambda *a, **k: ExeResult(0, json.dumps({'structured_output': {'ok': True, 'output': 'guess'}}), ''))
    with pytest.raises(cli.Stop, match='SMOKE failed: the answer lacks the shell value'):
        lm._smoke('a1')
    del logged[6:]
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [{'why': w} for w in logged])
    fl = video.local_fallback_flag()
    assert len(fl) == 1 and fl[0]['level'] == 'WATCH' and '6 runOn step(s)' in fl[0]['what'] and 'Kinds: broken reply, seat wait, seats full, server down, too slow.' in fl[0]['action']
    from crafty.lib.supervise_report import flag_key
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [{'why': logged[1]}])
    assert flag_key(video.local_fallback_flag()[0]['what']) == flag_key(fl[0]['what'])   # other count and kinds: one ack holds
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [])
    assert video.local_fallback_flag() == []
    monkeypatch.setattr(lm, 'run_on_fallbacks', lambda h=24.0: [{'why': logged[0]}])
    monkeypatch.setattr(lm, 'local_model_seats', lambda: {'mode': 'mixed', 'max': 1, 'used': 0, 'waiting': 0, 'holders': []})
    monkeypatch.setattr(video, 'local_ai_state', lambda n: {'leases': [], 'waiting': []})
    monkeypatch.setattr(video, 'local_ai_file', lambda n: str(tmp_path / f'{n}.json'))
    assert [x['level'] for x in video.supervise_guard_local_ai() if isinstance(x, dict)] == ['WATCH']   # once a sweep
    # no schema: never free-text local, and no fallback logged
    assert run(None, jb={'unit': 'steppy:ci', 'agentType': 'steppy', 'prompt': 'STEP: x'})[1].startswith('FALLBACK cloud: steppy:ci has no schema') and len(logged) == 6
    pf = str(tmp_path / 'p.md')
    open(pf, 'w').write('x')
    monkeypatch.setattr(lm, 'resolve_local_model_exe', lambda c, cfg: 'claude.exe')
    monkeypatch.setattr(lm, 'local_model_served', lambda cfg, tok: {'up': False, 'ids': [], 'error': 'refused'})
    monkeypatch.setattr(lm, 'local_model_ram', lambda *a: (_ for _ in ()).throw(AssertionError('RAM before the probe')))
    st = lambda at, sf, w=-1: lm._start('claude', [], {**lm.local_model_config(), 'overflow': 'cloud', 'defaultModel': 'm', 'forbidden': []}, '', '', False, False, False, pf, sf, at, 'a1', '', w)
    with pytest.raises(cli.Stop, match='no local model server'):
        st('', '')
    with pytest.raises(cli.Stop, match='without -SchemaFile'):   # a crew agent never runs free-text local
        st('revy', '')
    monkeypatch.setattr(lm, 'local_model_served', lambda cfg, tok: {'up': True, 'ids': ['m'], 'error': ''})
    monkeypatch.setattr(lm, 'local_model_ram', lambda *a: {'ok': True})
    monkeypatch.setattr(lm, 'local_model_ctx', lambda *a: 0)
    waits, learned = [], []
    monkeypatch.setattr(lm, 'use_local_ai', lambda *a, **k: waits.append(k['wait_minutes']) or k['wait_minutes'] == 1)
    monkeypatch.setattr(lm.params, 'add_elapsed', lambda k, s, **kw: learned.append(k))
    monkeypatch.setattr(lm, 'model_mode', lambda: 'mixed')
    with pytest.raises(cli.Stop, match='OVERFLOW cloud'):   # overflow cloud waits briefly (0.5 min), whatever -WaitMinutes says
        st('', '', 4)
    monkeypatch.setattr(lm, 'model_mode', lambda: 'local')
    monkeypatch.setattr(lm, 'remove_local_ai', lambda n: None)
    monkeypatch.setattr(lm.subprocess, 'Popen', lambda *a, **k: type('P', (), {'returncode': 0, 'pid': 1, 'communicate': lambda s, i=None, timeout=None: ('', '')})())
    assert st('', '', 1) == 0 and waits == [0.5, 1] and learned == ['models.local.queueMinutes', 'models.local.answerSec']   # a capped wait that got a seat, the answer time: learned
    monkeypatch.setattr(lm, 'use_local_ai', lambda *a, **k: True)
    assert st('', '', 0) == 0 and learned == ['models.local.queueMinutes', 'models.local.answerSec']   # -WaitMinutes 0 (bench) is never learned
    monkeypatch.setattr(video, 'local_ai_state', real_state)   # one seat pool for every caller (steps, agents, bench): 6 at once on 5 seats
    monkeypatch.setattr(lm, 'use_local_ai', video.use_local_ai)
    got = [video.use_local_ai('local-model', agent=f'a{i}', wait_minutes=0, max_=5) for i in range(5)]
    monkeypatch.setattr(lm, 'model_mode', lambda: 'mixed')
    with pytest.raises(cli.Stop, match=r'OVERFLOW cloud: local model seats full \(5/5'):   # the 6th: the cloud, said
        lm._start('claude', [], {**lm.local_model_config(), 'overflow': 'cloud', 'defaultModel': 'm', 'forbidden': [], 'maxConcurrent': 5}, '', '', False, False, False, pf, '', '', 'a6', '', 0)
    assert got == [True] * 5 and len(real_state('local-model')['leases']) == 5
    video.remove_local_ai('local-model')
    pc, cf = osp.join(lm.paths.kit_path('cache'), 'local-probe.json'), lm.local_model_config()   # a real request's server failure marks the probe down
    monkeypatch.setattr(lm, '_get', lambda *a: (_ for _ in ()).throw(AssertionError('probed')))
    for res in (ExeResult(124, '', '', True), ExeResult(11, '', 'connect ECONNREFUSED 127.0.0.1:1235')):
        os.path.exists(pc) and os.remove(pc)
        run(res, jb={'unit': 'steppy:ci', 'agentType': 'steppy', 'prompt': 'STEP: x', 'schema': {'type': 'object'}})
        assert lm.probe(cf, '')['up'] is False   # read from the cache: no probe
    sf = lambda r: lm.server_failed(json.dumps({'is_error': True, 'api_error_status': None, 'result': r}), '')   # captured result-line shapes
    assert not sf('the connect() pool leaks') and not sf('API Error: 400 {"type":"error","error":{"status":400}}')
    assert not sf('API Error: {"type":"error","error":{"type":"upstream_error","status":500,"message":"Failed to parse tool call arguments"}}')
    assert sf('API Error: Connection error.') and sf('API Error: Request timed out.') and sf('API Error: {"type":"error","error":{"type":"upstream_error","status":503}}')


def test_local_probe_is_one_per_window_for_every_caller(kit_env, monkeypatch):
    """20 parallel callers in one window: 1 probe of /v1/models; down: no probe inside its window (doubled on a repeat);
    a failed real request marks it down; status forces one."""
    import threading, time
    from crafty.lib import local_model as lm
    gets, up = [], [True]

    def get(url, tok):
        gets.append(url)
        if not up[0]:
            raise OSError('refused')
        return {'data': [{'id': 'm'}]} if url.endswith('/v1/models') else {}
    monkeypatch.setattr(lm, '_get', get)
    cfg = {**lm.local_model_config(), 'baseUrl': 'http://probe.test'}
    ts = [threading.Thread(target=lm.local_model_served, args=(cfg, '')) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(u.endswith('/v1/models') for u in gets) == 1 and lm.local_model_ctx(cfg, '', 'm') == 0 and len(gets) == 3
    lm.mark_down(cfg, 'ECONNREFUSED')
    assert lm.local_model_served(cfg, '') == {'up': False, 'ids': [], 'error': 'request failed: ECONNREFUSED'} and len(gets) == 3
    up[0] = False
    assert not lm.local_model_served(cfg, '', force=True)['up'] and len(gets) == 4   # status: fresh
    c = lm.probe(cfg, '')
    assert c['downs'] == 2 and c['until'] - time.time() > lm.params.num('models.local.probeDownSec') * 1.5 and len(gets) == 4
    # one request's context: a slot's share (conversation_ctx, else the window over total_slots)
    monkeypatch.setattr(lm, 'probe', lambda *a, **k: {'active': {'active_model': 'm', 'ctx_size': 1000000, 'conversation_ctx': 125000}})
    assert lm.local_model_ctx(cfg, '', 'm') == 125000
    monkeypatch.setattr(lm, 'probe', lambda *a, **k: {'props': {'n_ctx': 800, 'total_slots': 8}})
    assert lm.local_model_ctx(cfg, '', 'm') == 100
    # the child env: a User-Agent naming the kit merged with other header lines, the config's mode kept, background calls pinned
    monkeypatch.setenv('ANTHROPIC_CUSTOM_HEADERS', 'User-Agent: me')
    ev = lm.local_model_env('claude', {**cfg, 'env': {'ANTHROPIC_CUSTOM_HEADERS': 'X-A: 1'}}, '', 'm')
    assert ev['ANTHROPIC_CUSTOM_HEADERS'].split('\n') == ['User-Agent: me kit-local', 'X-A: 1'] and 'KIT_MODEL_MODE' not in ev and ev['ANTHROPIC_SMALL_FAST_MODEL'] == 'm'
    os.makedirs(osp.join(lm.paths.KIT_DIR, 'agents'), exist_ok=True)
    with open(osp.join(lm.paths.KIT_DIR, 'agents', 'checky.md'), 'w', encoding='utf-8') as h:
        h.write('---\ntools: Bash, Agent, Monitor\n---\nx')
    assert json.loads(lm.local_model_agent_json('checky', lm.DROP_TOOLS))['checky']['tools'] == ['Bash', 'StructuredOutput']   # a subagent would hold no seat
    # runOn local takes effect only on production-shape evidence
    ro = {'a:x': 'local', 'a:y': {'on': 'local', 'evidence': {'s': {'shape': 'replay', 'qualifies': True, 'n': 50}}},
          'a:z': {'on': 'local', 'evidence': {'s': {'shape': 'production', 'qualifies': True, 'n': 12}}}}
    monkeypatch.setattr(lm, 'setting', lambda k, d=None: {'models.runOn': ro, 'models.mode': 'mixed'}.get(k, d))
    monkeypatch.delenv('KIT_MODEL_MODE', raising=False)
    assert [lm.resolve_run_on(u)['on'] for u in ro] == ['cloud', 'cloud', 'local'] and 'no production-shape' in lm.resolve_run_on('a:x')['why']
