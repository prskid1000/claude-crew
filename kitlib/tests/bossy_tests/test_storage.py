"""storage (bossy/lib/storage.py): the disk verdict's trend.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area storage. Exit codes: pytest's (0 pass, 1 a test failed)."""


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
