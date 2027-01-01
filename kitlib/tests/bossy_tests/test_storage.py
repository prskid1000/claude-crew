"""storage (bossy/lib/storage.py): the disk verdict's trend, the unheld test mysqld, the orphan process cleanups.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area storage. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, os, time, types


def test_disk_verdict_trend():
    from bossy.lib import storage
    c = {'minRateGBh': 5, 'factor': 10, 'actHours': 1, 'watchFreeGB': 50, 'actFreeGB': 30, 'scanDropGB': 1, 'trendScans': 4, 'bigFreeGB': 100}

    def run(frees, size, step=60):
        return storage.disk_verdict([{'t': 1000 + i * step, 'free': f, 'size': size} for i, f in enumerate(frees)], c, 0.1)
    spike = [700.0] * 8 + [662.0, 644.0]                  # one 56 GB jump on a roomy drive, 10 scans
    assert run(spike, 950)['level'] == 'OK'
    assert run([90.0] * 9 + [60.0], 300)['level'] == 'OK'                               # one-step burst, tight drive: median step 0
    assert run([60, 54, 48, 42, 36, 30, 24, 40], 300)['rate'] == 0                      # fill then cleanup: rebound cancels it
    assert run([200 - 2 * i for i in range(11)], 700)['level'] == 'OK'                  # roomy: 10 min of fill is not a trend
    assert run([40 - 2 * i for i in range(11)], 300)['anomaly']                         # tight drive, steady fill
    assert run([60, 50, 40], 300, 200)['rate'] == 0                                     # 400 s span but under trendScans samples
    assert run([60.0 - 8 * i for i in range(6)], 300, 231)['rescue']                   # steady fill at the real 231 s beat gap, rescueScans (3) in a row
    assert run([400.0 - 2 * i for i in range(36)], 950)['anomaly']                      # roomy drive, 35 min sustained fill
    assert [run([f] * 20 + [f - d], 950)['scan'] for f, d in ((400.0, 3), (400.0, 150), (90.0, 3))] == [False, True, True]   # a build's 3 GB walks no roomy drive, a big loss does
    swing = [21.8, 21.8, 21.7, 21.6, 21.6, 21.5, 21.4, 21.0, 21.0, 20.6, 20.6]          # 12-26: slow drift, then one swap swing to 15.4
    v = run(swing + [15.4], 500, 130)
    assert v['anomaly'] and not v['rescue']                                             # one fill sample above rescueFloorGB (10): no build hold
    assert run([s - 12 for s in swing] + [6.3], 500, 130)['rescue']                     # the same swing under rescueFloorGB: rescue at once
    assert run([60.0 - 8 * i for i in range(5)], 300, 231)['rescue'] is False          # two fills in a row only
    xs = [{'t': 1000 + i * 130, 'free': f, 'size': 500} for i, f in enumerate(swing + [15.4])]
    xs += [{'t': xs[-1]['t'] + d, 'free': f, 'size': 500} for d, f in ((6, 15.38), (12, 15.36))]
    assert not storage.disk_verdict(xs, c, 0.1)['rescue']                               # forced ticks 6 s apart: one scan, not three


def test_storage_round_hold(kit_env, monkeypatch):
    """A rescue holds builds for holdMinutes, or until free is back at rescue free + scanDropGB (15.4 + 1 = 16.4)."""
    import time
    from bossy.lib import storage
    st = {'normalAt': storage.stamp(), 'scanAt': {'/': storage.stamp()},
          'rescues': {'/': {'drive': '/', 'root': '/', 'free': 15.4, 'kit': True, 'at': storage.stamp(time.time() - 300), 'reason': 'r'}}}
    monkeypatch.setattr(storage, 'storage_state', lambda: st)
    monkeypatch.setattr(storage, 'set_storage_state', lambda fn: fn(st) or True)
    for name, val in (('start_storage_scan', None), ('held_deleted_gb', None), ('folder_growth', [])):
        monkeypatch.setattr(storage, name, lambda *a, val=val, **k: val)

    def act(free):
        v = {'drive': '/', 'root': '/', 'free': free, 'rate': 6.0, 'normal': 0.1, 'ttf': 3.0, 'scan': False, 'rescue': False, 'anomaly': False, 'level': 'WATCH'}
        monkeypatch.setattr(storage, 'storage_tick', lambda force=False: [v])
        return [x for x in storage.storage_round() if isinstance(x, dict)][-1]['action']
    assert 'held until' in act(15.6) and 'or 16.4 GB free' in act(15.6)                # still under the release mark
    assert act(22.3).startswith('Find the writer')                                       # swing gone: released before holdMinutes
    monkeypatch.setattr(storage, 'start_storage_scan', lambda d: began.append(d))
    began, st['trigger'] = [], {'/': 1.0}   # scanned a moment ago, a faster fill than then: no second walk before the pause is over
    v = {'drive': '/', 'root': '/', 'free': 60.0, 'rate': 6.0, 'normal': 0.1, 'ttf': 3.0, 'scan': True, 'rescue': False, 'anomaly': False, 'level': 'WATCH'}
    monkeypatch.setattr(storage, 'storage_tick', lambda force=False: [v])
    storage.storage_round()
    assert began == []
    st['rescues']['/']['released'] = storage.stamp()
    assert act(15.6).startswith('Find the writer')                                       # a dip after it holds nothing


def test_the_pause_between_two_scans_counts_from_the_end(kit_env, monkeypatch):
    from bossy.lib import storage
    st = {'scanAt': {'/': '2026-01-01T00:00:00Z'}}
    monkeypatch.setattr(storage, 'set_storage_state', lambda fn: fn(st) or True)
    monkeypatch.setattr(storage, 'drives', lambda: [])
    storage.storage_scan('/')
    assert storage.mins_since(st['scanAt']['/']) < 1


def test_unheld_test_mysqld_stops_after_the_grace(kit_env, monkeypatch):
    import mysqld
    from _kit import paths
    from bossy.lib import storage
    monkeypatch.delenv('KIT_KEEP_DAEMONS', raising=False)
    sf, me, calls = paths.kit_path('kit-tests-db'), mysqld.proc_stamp(os.getpid()), []
    home = os.path.dirname(sf)
    os.makedirs(home, exist_ok=True)
    monkeypatch.setattr(storage.proc, 'run_exe', lambda exe, a, t=None: calls.append(a[-1]))   # the shutdown hangs: the process is ended
    monkeypatch.setattr(storage.os_, 'stop_process', lambda pid: calls.append(pid))
    ticks = iter(range(0, 10 ** 6, 20))
    clock = type('T', (), {'time': staticmethod(lambda: time.time() + next(ticks)), 'sleep': staticmethod(lambda s: None)})
    monkeypatch.setattr(storage, 'time', clock)

    def sweep(holders, hours):
        mysqld.save_state(home, {'server': me, 'port': 5, 'holders': holders})   # the stamp the test runs write
        os.utime(sf, (time.time() - hours * 3600,) * 2)
        return len(storage.stop_test_mysql_unheld())
    got = [sweep([me], 99), sweep(['1:1'], 0), sweep(['1:1'], 99)]
    held = mysqld.enter_lock(home, 0)   # a run is taking it
    try:
        os.utime(sf, (time.time() - 99 * 3600,) * 2)
        got.append(len(storage.stop_test_mysql_unheld()))
    finally:
        held.release()
    assert got == [0, 0, 1, 0] and calls == ['shutdown', os.getpid()]


# real-shaped _kit.os_.sys_procs rows; 9 hours old unless given
def _row(pid, parent, name, cmd='', age_min=540):
    at = datetime.datetime.now() - datetime.timedelta(minutes=age_min)
    return {'Id': pid, 'ParentId': parent, 'Name': name, 'CommandLine': cmd, 'Path': f'C:/bin/{name}', 'WorkingSet': 1.0, 'Created': at, 'Private': 1.0, 'Cpu': 0.1}


def test_process_cleanups_end_orphans_only(monkeypatch):
    """Both cleanups on real-shaped rows: an orphan goes, nothing while any claude process runs."""
    import psutil
    from _kit import os_, paths
    from bossy.lib import storage
    from crafty.lib import wt_pool
    db = lambda who: f'"C:/my sql/mysqld.exe" --no-defaults "--datadir=D:/w/{paths.MAP['runtimeDir']}/work/agents/{who}/data" --port=1'
    procs = [_row(11, 1, 'bash.exe', age_min=600), _row(12, 11, 'git.exe', 'git fetch'), _row(13, 11, 'mysqld.exe', db('devy-1')),   # a live launcher
             _row(20, 999, 'git.exe', 'git push'), _row(21, 999, 'git.exe', 'git gc', 1), _row(22, 999, 'node.exe', 'node app.js'), _row(23, 24, 'glab.exe', 'glab mr'), _row(24, 1, 'bash.exe', age_min=5),   # 24: a pid reused later
             _row(30, 999, 'mysqld.exe', db('devy-2')), _row(31, 30, 'mysqld.exe', db('devy-2')), _row(32, 999, 'mysqld.exe', db('devy-9')), _row(33, 999, 'mysqld.exe', '--datadir=D:/prod/data'),
             _row(34, 30, 'mysqld.exe', db('devy-9'), 700), dict(_row(35, 30, 'mysqld.exe', db('devy-2')), Created=None)]   # 34: older than 30, its launcher had that pid before; 35: no start time
    ended = []
    monkeypatch.setattr(os_, 'sys_procs', lambda *a, **k: procs)
    monkeypatch.setattr(os_, 'stop_process', ended.append)
    monkeypatch.setattr(storage.util, 'fparam', lambda k, *a: 10)
    monkeypatch.setattr(storage.proc, 'pid_alive', lambda pid, start=None: pid != 31)   # 31: its pid was reused since the scan
    monkeypatch.setattr(wt_pool, 'live_rows', lambda: [{'agent': 'devy-9'}])
    monkeypatch.delenv('KIT_KEEP_DAEMONS', raising=False)
    monkeypatch.setattr(storage, 'IS_WIN', True)
    asked = []
    monkeypatch.setattr(psutil, 'Process', lambda pid: types.SimpleNamespace(status=lambda: asked.append(pid) or (psutil.STATUS_RUNNING if asked.count(23) > 2 else psutil.STATUS_STOPPED)))
    monkeypatch.setattr(storage.time, 'sleep', lambda s: None)
    assert [x.split(' (')[0] for x in storage.stop_suspended_orphans(dry_run=True)] == [f'would stop suspended orphan pid {i}' for i in (20, 23)] and not ended
    assert len(storage.stop_suspended_orphans()) == 1 and ended == [20]   # 23 runs again at the second look
    ended.clear()
    assert 'pid 30+31 ' in storage.stop_scratch_orphans(dry_run=True)[0] and not ended
    assert len(storage.stop_scratch_orphans()) == 1 and ended == [30]
    asked.clear()
    cli = 'node C:/n/@anthropic-ai/claude-code/cli.js -p "--type=x"'
    for w in (('claude.exe', '', 900), ('claude.exe', '', 5), ('claude.exe.old.1.2',), ('node.exe', cli), ('bun.exe', cli), ('node.exe', None),   # 5 min: a resumed window
              ('node.exe', 'node C:/n/@anthropic-ai/claude-agent-sdk/cli.js'), ('node.exe', 'node C:/u/anthropic.claude-code-1/cli.js')):
        procs.append(_row(16, 2, *w))
        assert storage.stop_scratch_orphans() == storage.stop_suspended_orphans() == [], w
        procs.pop()
    assert storage.stop_scratch_orphans() and storage.stop_suspended_orphans()   # the last window gone


def test_a_folder_new_in_the_scan_list_did_not_grow(monkeypatch):
    """N533: a folder first scanned today was reported as grown by its whole size."""
    from bossy.lib import storage
    day = 86400
    scans = [{'t': 0, 'unexplained': 10.0, 'sizes': {'C:/a': 1.0}}, {'t': day, 'unexplained': 10.0, 'sizes': {'C:/a': 2.0, 'C:/b': 5.0}},
             {'t': 2 * day, 'unexplained': 12.0, 'sizes': {'C:/a': 6.0, 'C:/b': 8.0, 'C:/new': 75.0}}]
    monkeypatch.setattr(storage, 'storage_file', lambda *a: 'x')
    monkeypatch.setattr(storage.jsonio, 'read_json', lambda f, *a: {'scans': scans})
    got = {g['path']: (g['grew'], g['perDay'], g['normal']) for g in storage.folder_growth('C:')}
    assert got == {'C:/a': (4.0, 4.0, 2.5), 'C:/b': (3.0, 3.0, 3.0), '<unexplained>': (2.0, 2.0, 1.0)}   # normal of b: from the first scan that has it
