"""supervise_stats (bossy/lib/supervise_stats.py): the build gate per group (running, queued, done, waits, hours, owners), lease waits per
resource and clock hour (the statistics reset clips them), the disk-write tracer CSV and the hourly write history; write classes and the
tracer share: test_supervise_flags.py. Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-stats. Exit codes: pytest's."""
import datetime
import json
import os

from bossy.lib import supervise_stats as ss

NOW = datetime.datetime(2026, 12, 23, 12, 0)   # naive local, as ss.dt reads stored stamps
at = lambda h, m=0, d=23: f'2026-12-{d}T{h:02d}:{m:02d}:00'   # noqa: E731


def test_gate_stats_groups_builds_by_kind_with_waits_and_owners(kit_env, monkeypatch):
    """Ends today count done / failed / waits / minutes per group, every end its clock hour; a running build adds RAM and owner, a queued one
    its group; QA seat rows never count; browsers and emulators come from the resources."""
    from _kit import log, proc
    monkeypatch.setattr(ss, '_GATE_LABELS', [])
    monkeypatch.setattr(proc, 'pid_alive', lambda *a: True)
    monkeypatch.setattr(ss, 'json_dir', lambda d, skip=(): [{'kind': 'web-build', 'owner': 'devy-2'}] if d.endswith('queue') else
                        [{'pid': 1, 'kind': 'maven-test', 'owner': 'devy-1', 'need': 4, 'started': at(11, 30), 'dir': 'D:/w'}])
    rows = [{'event': 'end', 'kind': 'maven-test', 'owner': 'devy-4', 'project': 'shop', 'at': at(10), 'sec': 600, 'waitSec': 120, 'code': 1},
            {'event': 'end', 'kind': 'maven-test', 'owner': 'devy-5', 'project': 'shop', 'at': at(20, d=22), 'sec': 60, 'waitSec': 0, 'code': 0},
            {'event': 'end', 'kind': 'web-build', 'owner': 'checky-1', 'project': 'D:/k/.state/qa-seats', 'at': at(10), 'sec': 60},
            {'event': 'start', 'kind': 'maven-test', 'owner': 'devy-4', 'project': 'shop', 'at': at(9, 50), 'needGB': 6}]
    monkeypatch.setattr(log, 'read_log', lambda names, since: [r for r in rows if r['at'] >= since.strftime('%Y-%m-%dT%H:%M:%S')])
    g = ss.gate_stats(NOW, [{'name': 'browser web-1', 'gb': 1.5}, {'name': 'phone pixel'}])
    by = {r['name']: r for r in g['rows']}
    mt = by['maven test']
    assert (mt['running'], mt['done'], mt['failed'], mt['ram'], mt['peakGB'], mt['min'], mt['waitAvg']) == (1, 1, 1, 4, 6, 10, 2.0)
    assert mt['owners'] == ['devy-4', 'devy-1'] and mt['hours'][21][0] == 1 and mt['hours'][7][0] == 1   # yesterday 20:00 is hour 7 of 24
    assert by['web build']['queued'] == 1 and by['web build']['done'] == 0   # the QA seat's end is no build
    assert (g['running'], g['queued'], g['today'], g['waitMax'], g['browsers'], g['browserGB'], g['emulators']) == (1, 1, 1, 2.0, 1, 1.5, 1)
    assert g['owners'] == [{'name': 'devy-4', 'n': 1, 'min': 10, 'failed': 1}]


def test_lease_waits_per_resource_and_hour_from_the_reset(kit_env, tmp_path, monkeypatch):
    """Lease acquires (phone lanes, tabs), gate starts that waited 30 s+, env train waits, open lock waits: minutes per resource and clock
    hour with who waited; under 30 s, build / env kinds and waits before the statistics reset do not count."""
    from _kit import gate
    src = {('leases', '"event":"acquire"'): [{'kind': 'lane', 'name': 'pixel', 'since': at(11), 'at': at(11, 20), 'agent': 'checky-1'},
                                             {'kind': 'tab', 'name': 't', 'since': at(11), 'at': at(11, 0) + '.2', 'agent': 'x'},
                                             {'kind': 'build', 'name': 'b', 'since': at(8), 'at': at(9), 'agent': 'x'}],
           ('builds', '"event":"start"'): [{'at': at(10, 30), 'waitSec': 600, 'owner': 'devy-1'}, {'at': at(10, 30), 'waitSec': 10, 'owner': 'x'}],
           ('env', '"event":"lease-wait"'): [{'env': 'shop', 'services': ['api'], 'min': 5, 'at': at(9), 'holders': ['devy-2']}]}
    def grep(f, pat, h0):   # the audit day folders: today's only (yesterday's hold nothing here)
        f = f.replace('\\', '/')
        return next((v for (k, p), v in src.items() if p == pat and f.rsplit('/', 1)[-1].startswith(k) and (k == 'leases' or '/2026-12-23/' in f)), [])
    monkeypatch.setattr(ss, '_grep_json', grep)
    monkeypatch.setattr(ss, 'json_dir', lambda d, skip=(): [])
    monkeypatch.setattr(gate, 'lock_state', lambda: {'waiting': [{'lock': 'tests', 'at': at(11, 50), 'holder': 'devy-3'}]})
    rows = {r['name']: r for r in ss.lease_waits(NOW)['rows']}
    assert sorted(rows) == ['build gate', 'lock tests', 'phone pixel', 'shop · api']
    assert (rows['phone pixel']['n'], rows['phone pixel']['min'], rows['phone pixel']['hours'][22]) == (1, 20.0, [1, 20.0, 20.0, 'checky-1'])
    assert rows['build gate']['min'] == 10.0 and rows['lock tests']['hours'][23][3] == 'devy-3' and rows['shop · api']['hours'][20][3] == 'train (devy-2)'
    assert 'shop · api' not in {r['name'] for r in ss.lease_waits(NOW, datetime.datetime(2026, 12, 23, 10))['rows']}   # before the reset
    lane = src[('leases', '"event":"acquire"')][0]
    lane.update(since=at(11, d=22), at=at(14, d=22))   # begun before the 24 hours the card shows
    row = next(r for r in ss.lease_waits(NOW)['rows'] if r['name'] == 'phone pixel')
    assert row['min'] == sum(h[1] for h in row['hours']) < row['max'] == 180.0
    wd = tmp_path / 'wait'
    wd.mkdir()
    monkeypatch.setattr(ss.paths, 'kit_path', lambda n, *a, **k: str(tmp_path))
    monkeypatch.setattr(ss.os, 'listdir', lambda d: ['gone.json'])   # a phone taken between the listing and the read: the card stays
    assert len(ss.lease_waits(NOW)['rows']) == 4


def test_write_tracer_reads_disk_rows_in_the_window(kit_env, tmp_path, monkeypatch):
    """The tracer CSV (named columns, quoted cells): disk rows in (since, now], process without .exe, folder slashes; other kinds and a
    half-written line skipped; a stale tracer or a missing column reads as none."""
    monkeypatch.setattr(ss, 'param', lambda k, d=None, c='': 30)
    f = tmp_path / 'writes.csv'
    f.write_text('Time,Kind,Process,Folder,TopFile,WriteMB\n'
                 f'{at(10, 0)},disk,old.exe,D:/a,x,9\n{at(11, 30)},disk,git.exe,"D:/w/kit/...",a.txt,12.5\n'
                 f'{at(11, 40)},cache,git.exe,D:/w,b,3\n{at(11, 50)},disk,node.exe,D:/n,c,\n', encoding='utf-8')
    r = ss.read_write_tracer(str(f), NOW)
    assert r['rows'] == [{'t': datetime.datetime(2026, 12, 23, 11, 30), 'p': 'git', 'f': 'D:\\w\\kit', 'x': 'a.txt', 'mb': 12.5}]
    assert r['newest'] == datetime.datetime(2026, 12, 23, 11, 50) and len(r['flushes']) == 4
    assert ss.read_write_tracer(str(f), NOW + datetime.timedelta(hours=2)) is None   # newest older than writes.tracerFreshMinutes
    f.write_text('Time,Process\n' + at(11) + ',git\n', encoding='utf-8')
    assert ss.read_write_tracer(str(f), NOW) is None and ss.read_write_tracer(str(tmp_path / 'none.csv'), NOW) is None


def test_a_write_row_keeps_every_owner_that_counts():
    o = {f'o{i}': 1.0 - i / 10 for i in range(8)} | {'small': 0.05}
    assert list(ss.write_row(NOW, {'m': 5, 'k': 3, 'o': o})['o']) == [f'o{i}' for i in range(8)]
    assert list(ss.write_row(NOW, {'m': 5, 'k': 3, 'o': {'a': 0.05, 'b': 0.001}})['o']) == ['a']


def test_write_history_appends_closed_hours_once(kit_env, tmp_path):
    """Samples spread their GB over the clock hours they span; only closed hours after the last row are appended, a second call adds none."""
    hist = str(tmp_path / 'write-history.jsonl')
    sample = {'at': at(11, 30), 's': 5400, 'm': 3.0, 'w': [{'n': 'mysql (devy-1)', 'g': 1.5, 'k': 1}, {'n': 'git pid 7', 'g': 0.6, 'c': 'git gc'}]}
    ss.update_write_history(hist, [sample], NOW)
    rows = [json.loads(x) for x in open(hist, encoding='utf-8')]
    assert [ss.dt(r['at']).hour for r in rows] == [10, 11] and [r['m'] for r in rows] == [2.0, 1.0]   # 10:00-11:30, 90 min: 60 + 30
    assert rows[0]['k'] == 1.0 and rows[0]['o']['mysql (devy-1)'] == 1.0
    ss.update_write_history(hist, [sample], NOW)
    assert len(open(hist, encoding='utf-8').read().splitlines()) == 2


def test_a_code_page_ini_names_its_umlaut_write_folder(tmp_path):
    ini = tmp_path / 'my.ini'
    ini.write_bytes('[mysqld]\ndatadir=D:/w/Bj\u00f6rn/data\n'.encode('mbcs' if os.name == 'nt' else 'utf-8'))
    assert ss.write_dirs(f'mysqld --defaults-file="{ini}"') == ['D:\\w\\Bj\u00f6rn\\data']
