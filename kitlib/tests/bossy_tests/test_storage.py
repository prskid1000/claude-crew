"""storage (bossy/lib/storage.py): the disk verdict's trend, the unheld test mysqld.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area storage. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os, time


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
    assert run([60.0 - 8 * i for i in range(5)], 300, 231)['rescue']                    # steady fill at the real 231 s beat gap
    assert run([400.0 - 2 * i for i in range(36)], 950)['anomaly']                      # roomy drive, 35 min sustained fill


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
