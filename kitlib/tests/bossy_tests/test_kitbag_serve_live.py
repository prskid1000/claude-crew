"""/api/live sweep data (kitbag_serve.py live_data, owner 2026-12-04): stale = report older than 2 x heartbeat, osNext carried, a
section's checked never older than the sweep; /events sends a live event on a section write; the collector gathers only for a
viewer and a changed Runs source; dash_live's rows; a section file is never kept by the browser; /api/running is this page's alone. Data only: UI changes are proved by kitbag.py ui-check (owner 2026-12-04).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-serve-live. Exit codes: pytest's (0 pass, 1 a test failed)."""
import inspect
import json, os, sys
import os.path as osp

import pytest


@pytest.fixture
def sv(kit_env, tmp_path, monkeypatch, kitbag):
    s = kitbag.plugin('serve')
    rd = tmp_path / 'reports'
    rd.mkdir()
    monkeypatch.setattr(s, 'report_dir', lambda: str(rd))
    monkeypatch.setitem(s._COLL, 'checked', {})
    monkeypatch.setattr(s, '_SWEEP_SEEN', {'key': None, 'at': None, 'os': None, 'next': None})
    s.rd = rd
    return s


def test_sweep_stale_osnext_and_checked(sv, kitbag):
    assert tuple(sv.SECTIONS) == ('head', 'flags', 'timeline', 'done', 'runs', 'holds', 'machine', 'trends', 'settings')
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': '2020-01-01T00:00:00Z'}), encoding='utf-8')
    sw0 = sv.live_data()['sweep']
    assert sw0['stale'] and sw0['age'] > 3600
    now = kitbag.kit_stamp()
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': now, 'osNext': now, 'next': 'NEXT 5 min (x)'}), encoding='utf-8')
    sv._COLL['checked']['head'] = '2020-01-01T00:00:00Z'
    lv = sv.live_data()
    assert not lv['sweep']['stale'] and lv['sweep']['osNext'] == now and lv['sweep']['hb'] >= 5
    assert lv['checked']['head'] == lv['sweep']['at']


@pytest.mark.usefixtures('kitbag')
def test_dash_files_take_a_datetime_as_iso(tmp_path):
    """write_supervise_html's data (jsonio.compact, every section file): a datetime a source hands over is ISO, never a crash."""
    import datetime
    from _kit.jsonio import compact
    t = datetime.datetime(2026, 12, 4, 15, 39, tzinfo=datetime.timezone.utc)
    assert json.loads(compact({'at': t, 'day': t.date(), 'set': {1}})) == {'at': '2026-12-04T15:39:00+00:00', 'day': '2026-12-04', 'set': [1]}
    assert json.loads(compact({'x': type('Odd', (), {'__str__': lambda s: 'odd'})()})) == {'x': 'odd'}   # any other value: its text


@pytest.mark.real
@pytest.mark.usefixtures('kitbag')
def test_a_failed_page_comes_back_at_a_tab_address(kit_env, monkeypatch):
    """N528: every tab click sets a #tab, and there a meta refresh only jumps to it: the page stayed dead."""
    import bossy.lib
    from bossy.lib import dash_live, supervise_resources as sr
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME:
        pytest.skip('never here: no Chrome')
    monkeypatch.delattr(bossy.lib, 'testplan', raising=False)
    monkeypatch.setitem(sys.modules, 'bossy.lib.testplan', None)
    sr.write_supervise_html({'at': None, 'flags': []}, [], '')
    with open(dash_live.dash_shell(), encoding='utf-8') as fh:
        body = fh.read()
    assert body.count('30000') == 1
    asked = []
    br = ep.playwright().chromium.launch(executable_path=b.CHROME, headless=True)
    try:
        p = br.new_page()
        p.route('**/*', lambda r: (asked.append(1), r.fulfill(body='<title>good</title>' if len(asked) > 1 else body.replace('30000', '300'), content_type='text/html')))
        p.goto('http://localhost/#now')
        p.wait_for_function("document.title == 'good'", timeout=10000)
    finally:
        br.close()


@pytest.mark.usefixtures('kitbag')
def test_page_lib_import_failure_is_a_watch(kit_env, monkeypatch):
    """write_supervise_html: a page library that fails to import becomes a flag, never a crash."""
    import bossy.lib
    from bossy.lib import supervise_resources as sr
    monkeypatch.delattr(bossy.lib, 'testplan', raising=False)
    monkeypatch.setitem(sys.modules, 'bossy.lib.testplan', None)
    d = {'at': None, 'flags': []}
    assert sr.write_supervise_html(d, [], '') == '' and d['flags'][-1]['what'].startswith('supervise page failed: ')
    from bossy.lib import dash_live
    with open(dash_live.dash_shell(), encoding='utf-8') as fh:
        assert '<meta http-equiv=refresh content=30>' in fh.read()   # N528: an open page swapped to it stayed dead until a reload by hand


def test_events_stream_sends_live_on_section_write(sv, monkeypatch):
    import http.client, threading
    (sv.rd / 'supervise-data').mkdir()
    monkeypatch.setitem(sv._EV, 'ver', None)
    srv = sv.make_server(port=0)
    assert sv.stale(srv) == '' and srv.code >= sv.code_mtime()   # a module imported later, older than the start: no restart loop
    threading.Thread(target=sv.serve, args=(srv,), kwargs={'state': False, 'collect': False, 'tick': 5.0}, daemon=True).start()
    c = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=10)
    try:
        for hd in ({'Host': f'evil.example:{srv.server_port}'}, {'Origin': 'http://evil.example'}):   # DNS rebinding, another site's page
            c.request('GET', '/health', headers=hd)
            r = c.getresponse()
            assert r.status == 403 and r.read()
        (sv.rd / sv.SHELL).write_text('page', encoding='utf-8')
        (sv.rd / 'supervise-data' / 'settings.js').write_text('token', encoding='utf-8')
        def get(path, site=None, mode='no-cors', dest='script'):
            c.request('GET', path, headers={'Sec-Fetch-Site': site, 'Sec-Fetch-Mode': mode, 'Sec-Fetch-Dest': dest} if site else {})
            r = c.getresponse()
            return r.status, r.read(), r.getheader('Cross-Origin-Resource-Policy'), r.getheader('Content-Security-Policy')
        own = ('same-origin', "frame-ancestors 'self'")
        for site in ('cross-site', 'same-site'):   # another site's <script>, frame, or link to data: no byte of it; its link to the page opens it
            assert get('/supervise-data/settings.js', site)[0] == get('/api/live', site)[0] == get('/health', site)[0] == 403
            assert get('/', site, 'navigate', 'iframe')[0] == get('/api/live', site, 'navigate', 'document')[0] == 403
            assert get('/', site, 'navigate', 'document') == (200, b'page', *own)
        for site in ('same-origin', 'none', None):   # the page's own parts, a typed address, a script of the kit
            assert get('/supervise-data/settings.js', site) == (200, b'token', *own)
        import os
        assert sv._alive({'port': srv.server_port, 'pid': os.getpid()}, 5) and not sv._alive({'port': srv.server_port, 'pid': -1})   # one /health check (supervise dash_up)
        import socket
        other = socket.socket()
        other.bind(('127.0.0.1', 0))
        other.listen(1)
        held = []   # the peer stays open: a reset would be an OSError, never the BadStatusLine case
        threading.Thread(target=lambda: (held.append(other.accept()[0]), held[0].sendall(b'SSH-2.0-x\r\n')), daemon=True).start()
        try:
            assert not sv._alive({'port': other.getsockname()[1], 'pid': os.getpid()}, 5)   # a non-HTTP program on the port: down, no crash
        finally:
            [s.close() for s in held]
            other.close()
        c.request('GET', '/events')
        r = c.getresponse()
        assert r.status == 200 and r.getheader('Content-Type') == 'text/event-stream' and r.getheader('Cross-Origin-Resource-Policy') == 'same-origin'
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
        (sv.rd / 'supervise-data' / 'runs.js').write_text('x', encoding='utf-8')
        with sv._BUS:   # the watcher's publish: a folder event, else its 5 s tick
            assert sv._BUS.wait_for(lambda: 'runs' in json.loads((sv._EV['ver'] or ['{}'])[0]), 10)
        ev = event()
        assert ev[0].startswith('id: ') and json.loads(ev[1][6:])['sections']['runs'][1] == 1
    finally:
        c.close()
        srv.shutdown()


def test_a_section_file_is_never_kept_and_the_running_list_is_this_pages_alone(sv, monkeypatch):
    """A swap writes into the same document: Chrome takes a script it once loaded without asking, `no-cache` too, and old rows stood as new."""
    import types
    from bossy.lib import thoughts
    (sv.rd / 'supervise-data').mkdir()
    for f in ('supervise-data/runs.js', sv.SHELL):
        (sv.rd / f).write_text('x', encoding='utf-8')
    req = lambda path, **h: types.SimpleNamespace(path=path, headers={k.replace('_', '-'): v for k, v in h.items()})
    keeps = lambda path: sv._file(req(path), path, b'')[3]['Cache-Control']
    assert keeps('/supervise-data/runs.js') == 'no-store' and keeps('/') == 'no-cache'
    monkeypatch.setattr(thoughts, 'running', lambda now=None: {'agents': []})
    monkeypatch.setattr(thoughts, 'panel', lambda i, now=None: {'id': i} if i == 'agent-1' else None)
    ask = lambda path, **h: sv._running(req(path, **h), path, b'')[0]
    assert ask('/api/running', Sec_Fetch_Site='same-origin') == ask('/api/running?id=agent-1') == 200 and ask('/api/running?id=agent-9') == 404
    assert ask('/api/running', Sec_Fetch_Site='cross-site') == ask('/api/running', Sec_Fetch_Site='same-site') == 403


def test_collect_tick_sweeps_without_a_viewer_runs_only_with_one(sv, monkeypatch, kitbag):
    import time
    now = time.time()
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': kitbag.kit_stamp()}), encoding='utf-8')
    monkeypatch.setattr(sv, '_COLL', {'viewer': 0.0, 'full': now, 'runs': 0.0, 'checked': {}, 'last': ''})
    ran = []
    run = lambda args, limit: ran.append(args) or 0
    monkeypatch.setattr(sv, 'viewers', lambda now=None: 0)
    assert sv.collect_tick(now, run) == ''   # nobody watching: no Runs refresh, the sweep not due
    monkeypatch.setattr(sv, 'viewers', lambda now=None: 1)
    assert sv.collect_tick(now, run, dirty=False) == ''   # nothing changed, the sweep not due
    assert sv.collect_tick(now, run, dirty=True) == 'runs' and ran == [['-Sections', 'flags,timeline,runs']] and set(sv._COLL['checked']) == set(sv.LIVE)
    sv._COLL['full'] = 0.0
    monkeypatch.setattr(sv, '_SWEEP_SEEN', {'key': None, 'at': None, 'os': None, 'next': None})
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': '2020-01-01T00:00:00Z'}), encoding='utf-8')
    monkeypatch.setattr(sv, 'viewers', lambda now=None: 0)
    assert sv.collect_tick(now, run, dirty=False) == 'full' and ran[-1] == []   # the sweep runs page open or not


def test_memory_thread_names_a_big_process_once_and_retries_a_fault(sv, monkeypatch):
    import types
    from _kit import os_
    from bossy.lib import supervise_shells
    srv, passes, calls = types.SimpleNamespace(done=False), [], []

    def rows():
        passes.append(1)
        srv.done = len(passes) == 6
        return [(7, 'python.exe', 5 * 2 ** 30, 's'), (8, 'python.exe', 2 ** 30, 's')]

    def name_big(big, limit):
        calls.append([b[0] for b in big])
        if len(calls) < 3:
            raise OSError('scan failed')
    monkeypatch.setattr(os_, 'private_rows', rows)
    monkeypatch.setattr(supervise_shells, 'name_big', name_big)
    monkeypatch.setattr(sv, 'kit_param', lambda k: 4)
    sv.mem_watch(srv, every=0)
    assert len(passes) == 6 and calls == [[7]] * 3   # two faults, then named; three later passes: silent
    with open(osp.join(sv.kit_path('cache'), 'dash-mem.err'), encoding='utf-8') as fh:
        assert 'OSError: scan failed' in fh.read()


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


def test_two_failed_sweeps_in_a_row_ring_the_coordinator_once(sv, monkeypatch):
    from _kit import wake
    rang = []
    monkeypatch.setattr(wake, 'post', lambda *a, **k: rang.append(a))
    monkeypatch.setattr(sv, 'full_due', lambda now: 0)
    for code, n in ((1, 0), (0, 0), (1, 0), (3, 0), (1, 0), (1, 1), (1, 1)):
        sv.collect_tick(run=lambda a, t, code=code: code)
        assert len(rang) == n, code
    assert rang[0][0] == 'coordinator' and 'CHECK DEAD' in rang[0][3]


def test_ensure_starts_a_down_server_restarts_a_late_sweep(sv, monkeypatch, kitbag):
    import time
    did = []
    monkeypatch.setattr(sv, 'start', lambda wait=True: did.append('start') or 'STARTING')
    monkeypatch.setattr(sv, 'stop', lambda: did.append('stop') or True)
    monkeypatch.setattr(sv, 'server_url', lambda: '')
    monkeypatch.setattr(sv, '_state', lambda: {'port': 1, 'pid': 0})
    monkeypatch.setattr(sv, '_alive', lambda st, t=1.0: True)
    with monkeypatch.context() as m:
        m.setattr(sv, 'sweep_late', lambda: '')
        m.setattr(sv, 'sweep_dead', lambda: '')
        assert sv.ensure() == 'UP (busy) http://127.0.0.1:1/' and not did   # a slow answer is not "down"
    with monkeypatch.context() as m:   # busy and late: never a healthy 'UP ' line
        m.setattr(sv, 'sweep_late', lambda: 'late')
        assert sv.ensure().startswith('BUSY http://127.0.0.1:1/: late') and not did
    monkeypatch.setattr(sv, '_alive', lambda st, t=1.0: False)
    assert sv.ensure() == 'STARTED: it was down' and did == ['start']
    up = iter(['http://x/', 'http://x/'] + [''] * 5)
    monkeypatch.setattr(sv, 'server_url', lambda: next(up, ''))
    monkeypatch.setattr(sv, '_state', lambda: {'started': '2020-01-01T00:00:00Z'})
    lim = sv._intervals()[0] + sv.SWEEP_LIMIT + 60
    monkeypatch.setattr(sv, '_sweep_end', lambda: time.time() - lim - 30)
    did.clear()
    assert sv.ensure(wait_stop=1).startswith('RESTARTED: its last sweep ended') and did == ['stop', 'start']
    monkeypatch.setattr(sv, 'server_url', lambda: 'http://x/')
    did.clear()
    assert 'still answers' in sv.ensure(wait_stop=0) and did == ['stop']   # an old server outliving the wait: no second start
    up = iter(['http://x/'])
    with monkeypatch.context() as m:   # silent after its stop, its process still there: no second start
        m.setattr(sv, 'server_url', lambda: next(up, ''))
        m.setattr(sv, '_state', lambda: {'started': '2020-01-01T00:00:00Z', 'pid': os.getpid()})
        did.clear()
        assert sv.ensure(wait_stop=0).startswith('RESTART FAILED') and did == ['stop']
    monkeypatch.setattr(sv, 'stop', lambda: False)
    assert sv.ensure().startswith('RESTART FAILED: ')   # a refused stop is said, never a RESTARTED
    monkeypatch.setattr(sv, '_sweep_end', lambda: time.time() - lim + 30)   # a sweep running its whole limit: on time
    assert sv.ensure() == 'UP http://x/'
    late, err = time.time() - lim - 30, osp.join(sv.kit_path('cache', create=True), 'dash-sweep.err')   # a new server hides no dead check
    monkeypatch.setattr(sv, '_sweep_end', lambda: late)
    monkeypatch.setattr(sv, '_state', lambda: {'started': kitbag.kit_stamp()})
    assert sv.ensure() == 'UP http://x/'   # no failure since: a night off
    with open(err, 'w', encoding='utf-8') as fh:
        fh.write('x full exit 1\nKeyError: boom\n')
    assert sv.ensure().startswith('CHECK DEAD: last good one ') and sv.ensure().endswith('KeyError: boom')
    monkeypatch.setattr(sv, '_sweep_end', lambda: None)
    monkeypatch.setattr(sv, '_state', lambda: {'started': kitbag.kit_stamp()})
    assert sv.sweep_late(time.time()) == ''   # a fresh server sweeps first


def test_settings_post_checks_signing_expiry_and_replay(kit_env, tmp_path, monkeypatch, kitbag):
    import time
    st = kitbag.plugin('settings')
    monkeypatch.setattr(st, 'live_path', lambda name, create=False: str(tmp_path / f'{name}.json'))   # never the live clone's key
    key = st._edit_secret()
    assert st._save_edits_state({}, {}, 'f' * 64) == key == st._edit_secret()   # a second first key never replaces the saved one
    exp, body = int(time.time()) + 60, '[]'
    tok = st.edit_token('b1', exp)
    doc = {'id': 'e1', 'build': 'b1', 'exp': exp, 'tok': tok, 'body': body, 'sig': st._hmac(tok, f'e1|{body}')}
    assert st.check_edit_file({**doc, 'tok': 'f' * 64}).startswith('unsigned')
    assert st.check_edit_file({**doc, 'body': '[1]'}).startswith('tampered')
    assert st.check_edit_file(doc, now=exp + 1).startswith('stale')
    assert st.apply_post(doc)[0] == 200
    st._save_edits_state({}, {f'x{i}': exp for i in range(250)})   # many later saves: a spent id stays until its token expires
    assert st.apply_post(doc) == (403, {'error': 'replayed: this file id was applied already'})
    (tmp_path / 'settings-edits.json').write_text(json.dumps({'key': key, 'ids': ['e1']}), encoding='utf-8')   # the old list format
    assert st.apply_post(doc)[0] == 403
    st._save_edits_state({}, {'old': int(time.time()) - 1})
    assert 'old' not in st._edits_state()['ids'] and 'e1' in st._edits_state()['ids']   # an expired id goes, a live one stays


@pytest.mark.usefixtures('kitbag')
def test_dash_live_keeps_board_keys_and_the_usage_window(monkeypatch):
    from bossy.lib import dash_live, usage
    monkeypatch.setattr(usage, 'board_live', lambda: [{'agent': 'a-1', 'run': 'r', 'beat': 'b', 'secret': 'x'}])
    monkeypatch.setattr(usage, 'read_usage_result', lambda: {'days': [1, 2]})
    monkeypatch.setattr(usage, 'stats_cutoff', lambda: 'cut')
    monkeypatch.setattr(usage, 'usage_since', lambda res, cut: {'from': res, 'cut': cut})
    dl = dash_live.dash_live()
    assert dl['boardLive'] == [{'agent': 'a-1', 'type': None, 'run': 'r', 'area': None, 'transcript': None, 'joined': None, 'beat': 'b', 'spend': None, 'tool': None, 'session': None}]
    assert dl['usage'] == {'from': {'days': [1, 2]}, 'cut': 'cut'}


def test_a_saved_setting_that_does_not_hold_everywhere_says_so(kitbag, monkeypatch):
    se = kitbag.plugin('settings_edits')
    push = 'committed in the org repo, push failed (no route; retry): git -C x push origin HEAD'
    for tail, want in (('', None), ('; machine (kit.local.json) still sets it and wins', 'machine (kit.local.json) still sets it and wins'), (f'; {push}', push)):
        monkeypatch.setattr(se, 'set_setting', lambda *a, tail=tail: (0, f'k: 1 -> 2 in kit.org.json{tail}', 1))
        keys = {}
        (level, _), = se.apply_doc_edits({'id': 'e1', 'exp': 1}, [{'key': 'k', 'value': 2}], keys, {})
        assert (keys['k']['status'], keys['k'].get('warn'), level) == ('applied', want, 'WATCH' if want else 'INFO')


def test_the_need_action_count_travels_with_the_live_event(sv):
    """The header chip and the tab title follow the Now list on every tab: the event carries its count."""
    from bossy.lib import dash_tabs
    assert "class='nf f {lv}'" in inspect.getsource(dash_tabs.needs)
    dd = sv.rd / 'supervise-data'
    dd.mkdir(exist_ok=True)
    (dd / 'flags.js').write_text('kcSec("flags","<details class=\'nf f ACT\'></details><details class=\'nf f WATCH\'></details>",[])', encoding='utf-8')
    assert sv.live_data()['act'] == 1
