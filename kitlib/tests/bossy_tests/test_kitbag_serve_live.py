"""/api/live sweep data (kitbag_serve.py live_data, owner 2026-12-04): stale = report older than 2 x heartbeat, osNext carried, a
section's checked never older than the sweep; /events sends a live event on a section write; the collector gathers only for a
viewer and a changed Runs source; dash_live's rows. Data only: UI changes are proved by kitbag.py ui-check (owner 2026-12-04).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-serve-live. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib.util, json, sys
import os.path as osp

import pytest
from conftest import SRC



def _kb():
    if 'kitbag' not in sys.modules:   # by path: skills/bossy on sys.path would shadow the bossy package with bossy.py
        spec = importlib.util.spec_from_file_location('kitbag', osp.join(SRC, 'kitlib', 'bossy', 'kitbag.py'))
        sys.modules['kitbag'] = m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    return sys.modules['kitbag']


@pytest.fixture
def sv(kit_env, tmp_path, monkeypatch):
    s = _kb().plugin('serve')
    rd = tmp_path / 'reports'
    rd.mkdir()
    monkeypatch.setattr(s, 'report_dir', lambda: str(rd))
    monkeypatch.setitem(s._COLL, 'checked', {})
    monkeypatch.setattr(s, '_SWEEP_SEEN', {'key': None, 'at': None, 'os': None, 'next': None})
    s.rd = rd
    return s


def test_sweep_stale_osnext_and_checked(sv):
    assert tuple(sv.SECTIONS) == ('head', 'flags', 'runs', 'machine', 'trends', 'settings')
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': '2020-01-01T00:00:00Z'}), encoding='utf-8')
    sw0 = sv.live_data()['sweep']
    assert sw0['stale'] and sw0['age'] > 3600
    now = _kb().kit_stamp()
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': now, 'osNext': now, 'next': 'NEXT 5 min (x)'}), encoding='utf-8')
    sv._COLL['checked']['head'] = '2020-01-01T00:00:00Z'
    lv = sv.live_data()
    assert not lv['sweep']['stale'] and lv['sweep']['osNext'] == now and lv['sweep']['hb'] >= 5
    assert lv['checked']['head'] == lv['sweep']['at']


def test_dash_files_take_a_datetime_as_iso(tmp_path):
    """write_supervise_html's data (dash_live _js, every section file): a datetime a source hands over is ISO, never a crash."""
    import datetime
    _kb()
    from bossy.lib.dash_live import _js, _iso
    t = datetime.datetime(2026, 12, 4, 15, 39, tzinfo=datetime.timezone.utc)
    assert json.loads(_js({'at': t, 'day': t.date()})) == {'at': '2026-12-04T15:39:00+00:00', 'day': '2026-12-04'}
    assert _iso(t.date()) == '2026-12-04'
    with pytest.raises(TypeError):
        _js({'x': object()})


def test_page_lib_import_failure_is_a_watch(kit_env, monkeypatch):
    """write_supervise_html: a page library that fails to import becomes a flag, never a crash."""
    _kb()
    import bossy.lib
    from bossy.lib import supervise_resources as sr
    monkeypatch.delattr(bossy.lib, 'testplan', raising=False)
    monkeypatch.setitem(sys.modules, 'bossy.lib.testplan', None)
    d = {'at': None, 'flags': []}
    assert sr.write_supervise_html(d, [], '') == '' and d['flags'][-1]['what'].startswith('supervise page failed: ')


def test_events_stream_sends_live_on_section_write(sv, monkeypatch):
    import http.client, threading, time
    (sv.rd / 'supervise-data').mkdir()
    monkeypatch.setitem(sv._EV, 'ver', None)
    srv = sv.make_server(port=0)
    threading.Thread(target=sv.serve, args=(srv,), kwargs={'state': False, 'collect': False, 'tick': 5.0}, daemon=True).start()
    c = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=10)
    try:
        c.request('GET', '/events')
        r = c.getresponse()
        assert r.status == 200 and r.getheader('Content-Type') == 'text/event-stream'
        def event():
            lines = []
            for _ in range(20):
                ln = r.fp.readline().decode().strip()
                if not ln and lines:
                    break
                lines += [ln] if ln else []
            return lines
        assert event() == ['retry: 3000'] and event()[0].startswith('id: ')
        assert sv._EV['clients'] == 1
        time.sleep(0.2)
        (sv.rd / 'supervise-data' / 'runs.js').write_text('x', encoding='utf-8')
        ev = event()
        assert ev[0].startswith('id: ') and json.loads(ev[1][6:])['sections']['runs'][1] == 1
    finally:
        c.close()
        srv.shutdown()


def test_collect_tick_sweeps_without_a_viewer_runs_only_with_one(sv, monkeypatch):
    import time
    now = time.time()
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': _kb().kit_stamp()}), encoding='utf-8')
    monkeypatch.setattr(sv, '_COLL', {'viewer': 0.0, 'full': now, 'runs': 0.0, 'checked': {}, 'last': ''})
    ran = []
    run = lambda args, limit: ran.append(args) or 0
    monkeypatch.setattr(sv, 'viewers', lambda now=None: 0)
    assert sv.collect_tick(now, run) == ''   # nobody watching: no Runs refresh, the sweep not due
    monkeypatch.setattr(sv, 'viewers', lambda now=None: 1)
    assert sv.collect_tick(now, run, dirty=False) == ''   # nothing changed, the sweep not due
    assert sv.collect_tick(now, run, dirty=True) == 'runs' and ran == [['-Sections', 'runs']]
    sv._COLL['full'] = 0.0
    monkeypatch.setattr(sv, '_SWEEP_SEEN', {'key': None, 'at': None, 'os': None, 'next': None})
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': '2020-01-01T00:00:00Z'}), encoding='utf-8')
    monkeypatch.setattr(sv, 'viewers', lambda now=None: 0)
    assert sv.collect_tick(now, run, dirty=False) == 'full' and ran[-1] == []   # the sweep runs page open or not


def test_failed_sweep_keeps_its_stderr_a_runs_skip_not(sv, monkeypatch):
    import types
    err = osp.join(sv.kit_path('cache'), 'dash-sweep.err')
    code = {'n': 1}
    monkeypatch.setattr(sv.subprocess, 'run', lambda *a, **k: types.SimpleNamespace(returncode=code['n'], stderr=b'Traceback: boom'))
    assert sv._run_collect([], 5) == 1
    with open(err, 'rb') as fh:
        first = fh.read()
    assert b' full exit 1\n' in first and first.endswith(b'Traceback: boom')
    code['n'] = 3
    assert sv._run_collect(['-Sections', 'runs'], 5) == 3   # a Runs SKIP: the last failure's tail stays
    with open(err, 'rb') as fh:
        assert fh.read() == first


def test_ensure_starts_a_down_server_restarts_a_late_sweep(sv, monkeypatch):
    import time
    did = []
    monkeypatch.setattr(sv, 'start', lambda wait=True: did.append('start') or 'STARTING')
    monkeypatch.setattr(sv, 'stop', lambda: did.append('stop') or True)
    monkeypatch.setattr(sv, 'server_url', lambda: '')
    assert sv.ensure() == 'STARTED: it was down' and did == ['start']
    up = iter(['http://x/', 'http://x/'] + [''] * 5)
    monkeypatch.setattr(sv, 'server_url', lambda: next(up, ''))
    monkeypatch.setattr(sv, '_state', lambda: {'started': '2020-01-01T00:00:00Z'})
    lim = sv._intervals()[0] + sv.SWEEP_LIMIT + 60
    monkeypatch.setattr(sv, '_sweep_end', lambda: time.time() - lim - 30)
    did.clear()
    assert sv.ensure(wait_stop=1).startswith('RESTARTED: its last sweep ended') and did == ['stop', 'start']
    monkeypatch.setattr(sv, 'server_url', lambda: 'http://x/')
    monkeypatch.setattr(sv, 'stop', lambda: False)
    assert sv.ensure().startswith('RESTART FAILED: ')   # a refused stop is said, never a RESTARTED
    monkeypatch.setattr(sv, '_sweep_end', lambda: time.time() - lim + 30)   # a sweep running its whole limit: on time
    assert sv.ensure() == 'UP http://x/'
    monkeypatch.setattr(sv, '_sweep_end', lambda: None)
    monkeypatch.setattr(sv, '_state', lambda: {'started': _kb().kit_stamp()})
    assert sv.sweep_late(time.time()) == ''   # a fresh server sweeps first


def test_dash_live_keeps_board_keys_and_the_usage_window(monkeypatch):
    _kb()
    from bossy.lib import dash_live, usage
    monkeypatch.setattr(usage, 'board_live', lambda: [{'agent': 'a-1', 'run': 'r', 'beat': 'b', 'secret': 'x'}])
    monkeypatch.setattr(usage, 'read_usage_result', lambda: {'days': [1, 2]})
    monkeypatch.setattr(usage, 'stats_cutoff', lambda: 'cut')
    monkeypatch.setattr(usage, 'usage_since', lambda res, cut: {'from': res, 'cut': cut})
    dl = dash_live.dash_live()
    assert dl['boardLive'] == [{'agent': 'a-1', 'type': None, 'run': 'r', 'area': None, 'transcript': None, 'joined': None, 'beat': 'b', 'spend': None, 'tool': None, 'session': None}]
    assert dl['usage'] == {'from': {'days': [1, 2]}, 'cut': 'cut'}
