"""Test screens (bossy/lib/screens.py, screens.js): the cap is fair and keeps each newest picture, the memory floor stops and thins, an hour is
kept; the player's clock in node; only this page may ask; the recorder starts once and is replaced on another VERSION; a phone asleep, gone or
signing in; a late answer keeps the tiles, a dead recorder says so, and no request reads the board; on a real Chrome: a password shown for 300 ms is on no kept picture, own windows, page marks. Usage: python -X utf8
kitlib/tests/kit_tests.py --area screens. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, shutil, socket, subprocess, sys, threading, time, types
import os.path as osp

import pytest


@pytest.fixture
def sc(kit_env, monkeypatch):
    from bossy.lib import screens
    monkeypatch.setattr(screens, 'SCREENS', {})
    monkeypatch.setattr(screens, 'LOOKED', [0.0])
    monkeypatch.setattr(screens, 'DOWN', [0.0])
    monkeypatch.setattr(screens, 'LAST', {'at': 0.0, 'body': b''})
    monkeypatch.setattr(screens, 'MEM', {'low': False, 'since': 0, 'thinned': False, 'free': 0.0})
    monkeypatch.setattr(screens, 'cap_bytes', lambda: 1000)
    return screens


def screen(sc, sid, n=0, size=100, start=None):
    s = sc.SCREENS[sid] = sc.Screen(sid, 'browser', sid)
    for i in range(n):
        t = (start or sc.now_ms() - n * 1000) + i * 1000
        s.add(bytes([i % 256]) * size, t)
        s.alive(t)
    return s


def test_cap_takes_the_oldest_of_the_biggest_and_keeps_each_newest(sc):
    big, small = screen(sc, 'big', 9), screen(sc, 'small', 5)
    assert sum(s.size for s in (big, small)) <= 1000 and len(small.pics) == 5 and len(big.pics) == 5
    assert big.pics[-1][1] == bytes([8]) * 100   # the oldest went
    big.add(big.pics[-1][1])
    assert len(big.pics) == 5   # an unchanged screen costs nothing
    sc.fit(0)
    assert [len(s.pics) for s in (big, small)] == [1, 1]


def test_an_hour_is_kept_then_the_screen_goes(sc, monkeypatch):
    now = sc.now_ms()
    s = screen(sc, 'a', 3, start=now - 3601_000)
    monkeypatch.setattr(sc, 'now_ms', lambda: now + 5)   # the clock goes on while it works
    sc.expire(now)
    assert len(s.pics) == 2 and s.spans[0][0] == s.pics[0][0]
    sc.expire(now + 3700_000)
    assert not sc.SCREENS


def test_memory_floor_stops_thins_and_says_so(sc, monkeypatch):
    s = screen(sc, 'a', 9)
    assert not sc.memory_look(free=20, floor=10) and len(s.pics) == 9
    assert sc.memory_look(free=9, floor=10) and len(s.pics) == 8 and 'memory' in sc.note()
    monkeypatch.setattr(sc, 'tabs', lambda: {'a': (1, 1, 'tid', 'k')})
    monkeypatch.setattr(sc, 'phones', dict)
    sc.find()
    assert sc.SCREENS['a|browser'].state == 'paused' and sc.SCREENS['a|browser'].thread is None
    assert sc.memory_look(free=10.2, floor=10) and not sc.memory_look(free=10.6, floor=10)


@pytest.mark.real
def test_player_clock():
    if not shutil.which('node'):
        pytest.skip('never here: no node')
    js = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))), 'bossy', 'lib', 'screens.js')
    code = """const K = require(process.argv[1]), ts = Array.from({length: 600}, (_, i) => 1000 * i), d = {times: ts, spans: [[0, 200000], [300000, 600000]], oldest: 0, now: 600000, live: true}
const run = (s, dt) => K.step(Object.assign({skip: false, held: 0}, s), dt, d)
console.log(JSON.stringify({plain: run({t: 1000, speed: 2}, 200), live: run({t: 598000, speed: 32}, 200), gap: run({t: 199990, speed: 1}, 200), past: run({t: 199990, speed: 1, held: 2000}, 200),
  lost: K.step({t: 5, speed: 1}, 200, Object.assign({}, d, {oldest: 9000})), end: K.step({t: 599900, speed: 1}, 200, Object.assign({}, d, {live: false})),
  skip: K.step({t: 1000, speed: 1, skip: true}, 200, Object.assign({}, d, {times: [0, 50000]})).t, fast: K.ahead({t: 0, speed: 32}, ts, 200, 8).length, slow: K.ahead({t: 0, speed: 1}, ts, 200, 8),
  blank: K.step({t: 5, speed: 1, held: 2000}, 200, Object.assign({}, d, {spans: []})), up: K.faster(32, 1), down: K.faster(1, -1), none: K.gap([], 5)}))"""
    r = json.loads(subprocess.run(['node', '-e', code, js], capture_output=True, text=True, check=True).stdout)   # ref-ok: screens.js is page JS
    assert r['plain']['t'] == 1400 and r['live']['live'] and r['live']['t'] == 600000
    assert r['gap']['gap'] == [200000, 300000] and r['gap']['t'] == 199990 and r['past']['t'] == 300000   # said for 2 s, then passed
    assert r['lost'] == {'t': 9000, 'live': False, 'gap': None, 'lost': True} and r['end']['end'] and r['skip'] == 49500
    assert r['blank']['live'] and r['blank']['t'] == 600000  # a screen that never gave a picture: the clock does not stand still
    assert r['fast'] <= 9 and r['slow'] == [0, 1000] and [r['up'], r['down']] == [32, 0.5] and r['none'] == [None, None]


def test_only_this_page_may_ask(sc, kitbag, monkeypatch):
    s = kitbag.plugin('serve')
    asked = []
    monkeypatch.setattr(sc, 'ask', lambda p: asked.append(p) or (200, 'image/jpeg', b'x'))
    req = types.SimpleNamespace(headers={'Sec-Fetch-Site': 'cross-site'}, path='/api/screen-picture?id=a&t=1')
    for p in ('/api/screens', '/api/screen', '/api/screen-picture'):
        assert s.ROUTES[('GET', p)](req, p, b'')[0] == 403 and not asked
    req.headers = {'Sec-Fetch-Site': 'same-origin'}
    code, _, body, extra = s.ROUTES[('GET', '/api/screen-picture')](req, '', b'')
    assert (code, body, asked) == (200, b'x', ['/picture?id=a&t=1']) and extra['Cross-Origin-Resource-Policy'] == 'same-origin'
    monkeypatch.setattr(sc, 'ask', lambda p: None)   # no recorder: nothing runs, or it starts
    monkeypatch.setattr(sc, 'phones', dict)
    for tabs, words in (({}, ''), ({'a': 1}, 'is starting')):
        monkeypatch.setattr(sc, 'tabs', lambda t=tabs: t)
        assert words in s.ROUTES[('GET', '/api/screens')](req, '', b'')[2]['note']
    sc.DOWN[0] = time.time() - 40
    assert 'does not start' in sc.down_doc()['note']


def test_a_late_recorder_keeps_its_tiles_a_dead_one_says_so(sc, kitbag, monkeypatch):
    req, tabs = types.SimpleNamespace(headers={'Sec-Fetch-Site': 'same-origin'}, path='/api/screens'), {'a': 1}
    monkeypatch.setattr(sc, 'phones', dict)
    monkeypatch.setattr(sc, 'tabs', lambda: tabs)
    good = {'now': 1, 'note': 'low', 'screens': [{'id': 'a'}]}
    runs, says = [True], [None]
    monkeypatch.setattr(sc, 'alive', lambda: runs[0])
    monkeypatch.setattr(sc, 'ask', lambda p: says[0])

    def get():
        d = kitbag.plugin('serve').ROUTES[('GET', '/api/screens')](req, '', b'')[2]
        return json.loads(d) if isinstance(d, bytes) else d
    assert get()['slow'] == 'updating is slow' and 'starting' not in get()['note']   # the dashboard is new, the recorder late: the page keeps its own
    says[0] = (200, 'application/json', json.dumps(good).encode())
    assert get() == good
    says[0] = None   # late
    assert (get()['screens'], get()['note'], get()['slow']) == (good['screens'], 'low', '')
    sc.LAST['at'] -= 3600
    assert get()['screens'] == good['screens'] and 'slow, last at' in get()['slow']   # as long as it runs
    runs[0] = False   # dead
    assert (get()['screens'], get()['note'], get()['slow']) == ([], 'The recorder is starting', '')
    sc.LAST['at'] = time.time() - 5
    assert (get()['screens'], get()['slow']) == (good['screens'], 'The recorder is starting')
    tabs.clear()
    assert (get()['screens'], get()['note'], get()['slow']) == ([], '', '')   # nothing runs
    runs[0], says[0] = True, (200, 'application/json', json.dumps({**good, 'screens': []}).encode())
    assert get()['screens'] == [] and sc.LAST['at'] > time.time() - 5   # back: its own answer counts
    for says[0] in (None, (503, 'application/json', b'{}')):   # late, or before its first look
        sc.LAST['body'] = json.dumps({'now': 1, 'note': '', 'screens': []}).encode()
        assert get()['note'] == ''
        tabs['a'] = 1   # a test browser opened since: not 'none is running'
        assert get()['note'] == 'Looking for test browsers and phones'
        runs[0], sc.LAST['at'] = False, time.time()   # it ended itself, then the browser opened
        assert get()['note'] == 'The recorder is starting'
        runs[0] = True
        sc.LAST['body'] = json.dumps(good).encode()
        assert get()['screens'] == good['screens']
        tabs.clear()


def test_an_unreadable_file_costs_its_own_screens_words_only(sc, monkeypatch):
    d, was = osp.join(sc.paths.kit_path('work'), 'board'), sc.who
    os.makedirs(d, exist_ok=True)
    for name, r in (('0', ['no row']), ('1', {'agent': 'good', 'run': 'r1', 'joined': '2026-01-01T00:00:00Z'})):
        with open(osp.join(d, name + '.json'), 'w', encoding='utf-8') as fh:
            json.dump(r, fh)
    monkeypatch.setattr(sc, 'who', lambda a, rows: was(a, rows) if a == 'good' else int('n/a'))
    bad, good = screen(sc, 'bad', 1), screen(sc, 'good', 1)
    os.makedirs(osp.join(sc.paths.kit_path('work'), 'qa-runs', 'q', 't'))
    with open(osp.join(sc.paths.kit_path('work'), 'qa-runs', 'q', 't', 'results.json'), 'w', encoding='utf-8') as fh:
        json.dump(['no object'], fh)
    monkeypatch.setattr(sc, '_USUAL', {'at': 0.0, 'by': {}})
    assert sc.usual() == {} and sc._USUAL['at']
    sc.facts()
    assert good.who['run'] == 'r1' and bad.who['name'] == 'bad' and sc.MEM['fault'].startswith('bad: ValueError')
    assert len(sc.screens_doc()['screens']) == 2


def test_a_request_reads_no_board_and_the_loop_reads_it_once(sc, monkeypatch):
    d, n = osp.join(sc.paths.kit_path('work'), 'board'), []
    os.makedirs(d, exist_ok=True)
    for i, (a, run) in enumerate((('a', 'old'), ('b', 'rb'), ('a', 'new'))):
        with open(osp.join(d, f'{i}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'agent': a, 'run': run, 'joined': f'2026-01-0{i + 1}T00:00:00Z'}, fh)
    was = sc.boards
    monkeypatch.setattr(sc, 'boards', lambda: n.append(1) or was())
    ss = [screen(sc, x, 1) for x in 'ab']
    sc.facts()
    assert [s.who['run'] for s in ss] == ['new', 'rb'] and len(n) == 1
    for s in ss:
        s.who['at'] -= 10
    ss[1].state = 'ended'
    assert len(sc.screens_doc()['screens']) == 2 and len(n) == 1
    at = ss[1].who['at']
    sc.facts()
    assert len(n) == 2 and ss[1].who['at'] == at < ss[0].who['at']   # an ended one: once a minute


@pytest.mark.real
def test_the_page_keeps_its_tiles_while_answers_are_late():
    """The real page script: late, failed and empty-because-late answers move no tile; the words go to the title; a good one clears them."""
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME:
        pytest.skip('never here: no Chrome')
    with open(osp.join(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))), 'bossy', 'lib', 'screens.js'), encoding='utf-8') as fh:
        page = ('<meta charset=utf-8><details id=sec-screens open><summary>Test screens <span class=cnt></span></summary><p class="tvn empty">Looking</p><div class=tvg></div></details>'
                '<script>' + fh.read() + '</script>')
    tile = {'id': 'a|browser', 'kind': 'browser', 'name': 'Tester T1', 'run': 'r', 'task': '', 'check': '', 'where': '', 'since': 1, 'until': None, 'start': 1, 'end': 1,
            'state': 'live', 'why': '', 'last': 0, 'done': [], 'total': 0}
    good = {'now': 1000, 'note': '', 'screens': [tile, {**tile, 'id': 'b|browser', 'state': 'ended'}]}
    say, n = [good], [0]

    def answer(r):
        if '/api/screens' not in r.request.url:
            return r.fulfill(body=page, content_type='text/html')
        n[0] += 1
        return r.fulfill(json=say[0]) if say[0] else r.abort()
    br = ep.playwright().chromium.launch(executable_path=b.CHROME, headless=True)
    try:
        p = br.new_page()
        p.route('**/*', answer)
        p.goto('http://kit.test/')

        def after(doc, asks):
            say[0], had = doc, n[0]
            till(p, lambda: n[0] >= had + asks, 30)
            p.wait_for_timeout(200)
            return p.evaluate("[document.querySelectorAll('.tvt').length, document.querySelector('.cnt').textContent, document.querySelector('.tvn').hidden, document.querySelector('.tvg').offsetTop]")
        shown = after(good, 2)
        assert shown[:3] == [2, '(1 open · 1 ended in the last hour)', True]
        for doc, asks in (({**good, 'slow': 'updating is slow'}, 2), ({'now': 1, 'note': 'Looking', 'slow': 'updating is slow', 'screens': []}, 2), (None, 5)):
            got = after(doc, asks)
            assert got == [2, shown[1] + ' · updating is slow', True, shown[3]], (doc, got)
        assert after(good, 2) == shown
        assert after({'now': 1, 'note': '', 'slow': '', 'screens': []}, 2)[:3] == [0, '', False]
    finally:
        br.close()


def test_recorder_needs_its_key_and_writes_no_picture(sc, kit_env, monkeypatch):
    before = set(threading.enumerate())
    find, go = sc.find, threading.Event()
    monkeypatch.setattr(sc, 'find', lambda: go.wait(20) and find())
    t = threading.Thread(target=sc.run, daemon=True)
    t.start()
    end = time.time() + 20
    while not sc.up() and time.time() < end:   # flow: bounded, 20 s
        time.sleep(0.05)
    assert sc.ask('/screens')[0] == 503   # before its first look: not 'nothing runs'
    go.set()
    while not sc.MEM.get('found') and time.time() < end:   # flow: bounded, 20 s
        time.sleep(0.05)
    s = screen(sc, 'a', 3)
    d = json.loads(sc.ask('/screens')[2])
    assert d['screens'][0]['last'] == s.pics[-1][0] and sc.LOOKED[0]
    doc = json.loads(sc.ask('/screen?id=a&after=0')[2])
    assert doc['times'] == [x for x, _ in s.pics] and sc.ask(f"/picture?id=a&t={doc['times'][0]}")[2] == s.pics[0][1]
    assert sc.ask('/picture?id=a&t=5')[0] == 404
    st = sc.read_json(sc.state_file())
    assert sc.alive() and st['start']
    files = os.listdir(osp.dirname(sc.state_file()))
    assert not [f for f in files if re.search(r'\.(jpe?g|png)$', f)]
    sc.write_atomic(sc.state_file(), json.dumps({**st, 'key': 'wrong'}))
    assert sc.ask('/screens')[0] == 403
    sc.write_atomic(sc.state_file(), json.dumps(st))
    assert sc.run() == 0   # a second one ends at once
    assert json.loads(sc.ask('/stop')[2])['stopped']
    t.join(5)
    assert not t.is_alive() and not sc.up() and not sc.alive() and not [x for x in threading.enumerate() if x not in before and 'loop' in x.name]   # its memory look ended too


def test_kick_starts_one_and_replaces_another_version(sc, monkeypatch):
    got, state = [], {'up': False, 'version': sc.VERSION}
    monkeypatch.setattr(sc, 'alive', lambda: state['up'])
    monkeypatch.setattr(sc, 'read_json', lambda p, d=None: state)
    monkeypatch.setattr(sc, 'ask', lambda p: state.update(up=False))
    monkeypatch.setattr(sc, 'phones', dict)
    monkeypatch.setattr(sc, 'tabs', dict)
    assert not sc.kick(got.append)   # no screen: no process
    monkeypatch.setattr(sc, 'tabs', lambda: {'a': 1})
    assert sc.kick(got.append) and got[0][-1] == 'run'
    assert not sc.kick(got.append)   # it starts slowly: no second one before 90 s
    sc.START[0] -= 91
    assert sc.kick(got.append) and got.pop()
    state['up'] = True
    assert not sc.kick(got.append)
    state['version'] = -1
    assert sc.kick(got.append) and got[1][-2:] == ['run', 'updated']


def test_the_server_starts_the_recorder_it_is_given(sc, kitbag, monkeypatch):
    """kick() with the server's own spawn: the recorder's command runs, not a second dashboard; a test kit starts nothing."""
    from _kit import proc
    s, got = kitbag.plugin('serve'), []
    monkeypatch.setattr(proc, 'spawn_hidden', lambda cmd, **k: got.append(cmd))
    monkeypatch.setattr(sc, 'alive', lambda: False)
    monkeypatch.setattr(sc, 'tabs', lambda: {'a': 1})
    monkeypatch.setenv('KIT_SERVE', '0')
    sc.kick(s.spawn)
    assert not got
    monkeypatch.delenv('KIT_SERVE')
    sc.START[0] = 0.0
    sc.kick(s.spawn)
    assert osp.basename(got[0][-2]) == 'screens.py' and got[0][-1] == 'run'


def test_serving_looks_for_screens_to_record(sc, kitbag, monkeypatch):
    s, hit = kitbag.plugin('serve'), threading.Event()
    for f in ('collector', 'mem_watch', 'land_watch', 'watcher'):
        monkeypatch.setattr(s, f, lambda *a, **k: None)
    monkeypatch.setattr(sc, 'kick', lambda spawn: hit.set())

    class Srv:
        server_port, key, restart, done = 1, 'k', '', False

        def serve_forever(self, **k):
            assert hit.wait(5)

        def server_close(self):
            pass
    s.serve(Srv(), state=False, collect=True)
    assert hit.is_set()


def test_a_leased_screen_stays_and_a_hidden_moment_is_a_gap(sc):
    s = screen(sc, 'p')
    t = sc.now_ms()
    s.thread, s.state, s.end = object(), 'away', t - 2 * 3600 * 1000
    sc.expire(t)
    assert 'p' in sc.SCREENS
    s.state = 'ended'
    sc.expire(t)
    assert 'p' not in sc.SCREENS
    q = sc.Screen('q', 'browser', 'q')
    q.live()
    q.gap('hidden', 'x')
    q.live()
    assert len(q.spans) == 2
    q.pics.append((t - 90 * 60 * 1000, b'x'))
    assert abs(sc.oldest(q) - (t - 3600 * 1000)) < 2000


def test_only_a_phone_an_agent_holds_is_shown(sc, monkeypatch):
    rows = {'a': {'agent': 't1', 'serial': 'emulator-5554'}, 'b': {'agent': '__stopping__', 'serial': 'emulator-5556'},
            'c': {'agent': 't2', 'serial': '0A1B2C3D-0000-1111-2222-0A1B2C3D4E5F'}}
    monkeypatch.setattr(sc.glob, 'glob', lambda p: list(rows))
    monkeypatch.setattr(sc, 'cached', rows.get)
    assert list(sc.phones()) == ['t1']


def test_phone_says_why_there_is_no_picture(sc, monkeypatch):
    ans = {'state': b'mWakefulness=Awake', 'png': b'\x89PNG1'}

    def adb(serial, *a, wait=5):
        if ans.get('gone'):
            raise OSError('device not found')
        return ans['state'] if a[0] == 'shell' else ans['png']
    monkeypatch.setattr(sc, 'adb', adb)
    monkeypatch.setattr(sc, 'small', lambda b: b)
    s = sc.Screen('p', 'phone', 'p')

    def asks(seconds=0.5):
        n, q = [], threading.Event()
        monkeypatch.setattr(sc, 'adb', lambda *a, **k: n.append(1) or (ans['state'] if a[1] == 'shell' else b''))
        sc.LOOKED[0] = time.time()
        threading.Timer(seconds, q.set).start()
        sc.watch_phone(s, 'emu', q)
        sc.LOOKED[0] = 0.0
        monkeypatch.setattr(sc, 'adb', adb)
        return len(n)
    assert asks() < 20   # an empty picture waits its turn: asked again at once, it kept a core busy

    def look(seconds=0.1):
        q = threading.Event()
        threading.Timer(seconds, q.set).start()
        sc.watch_phone(s, 'emu', q)
        return s.state, s.why
    assert look()[1] == 'Phones are recorded only while this page is open' and not s.pics
    sc.LOOKED[0] = time.time()
    assert look() == ('live', '') and len(s.pics) == 1
    for state, why in ((b'mWakefulness=Dozing', 'The phone is asleep'), (b'mWakefulness=Awake\nisKeyguardShowing=true', 'The phone is locked')):
        ans['state'] = state
        assert look() == ('away', why)
    ans['state'] = b'mWakefulness=Awake'
    os.makedirs(osp.dirname(sc.login_mark('')), exist_ok=True)
    open(sc.login_mark(''), 'w').close()   # a sign-in that names no phone hides them all
    n = len(s.pics)
    assert look()[0] == 'hidden' and len(s.pics) == n
    os.remove(sc.login_mark(''))
    def late(b):   # the sign-in starts while the picture is taken
        open(sc.login_mark(''), 'w').close()
        return b
    monkeypatch.setattr(sc, 'adb', lambda serial, *a, wait=5: ans['state'] if a[0] == 'shell' else late(b'\x89PNG2'))
    assert look()[0] == 'hidden' and len(s.pics) == n
    os.remove(sc.login_mark(''))
    monkeypatch.setattr(sc, 'adb', adb)
    ans['gone'] = True
    assert look() == ('away', 'The phone does not answer')


def test_who_names_the_task_the_check_and_the_usual_time(sc, monkeypatch):
    d = osp.join(sc.paths.kit_path('work'), 'qa-runs', 'r1', 'T1', 'evidence')
    os.makedirs(d)
    now = int(time.time())
    for name, ago in (('T1-00-before.json', 600), ('T1-C1_01_a.png', 480), ('T1-C1_02_b.png', 420), ('T1-C2_01_a.png', 60)):
        open(osp.join(d, name), 'w').close()
        os.utime(osp.join(d, name), (now - ago,) * 2)
    checks = [{'id': 'C1', 'screen': 'Orders (/orders)', 'result': 'PASS'}, {'id': 'C2', 'screen': 'Runs (/runs)', 'result': 'FAIL'}, {'id': 'C3', 'screen': 'Late (/orders)', 'result': 'PENDING'}]
    with open(osp.join(osp.dirname(d), 'results.json'), 'w', encoding='utf-8') as fh:
        json.dump({'checks': checks}, fh)
    plan = osp.join(osp.dirname(osp.dirname(d)), 'plan.json')
    monkeypatch.setattr(sc, '_USUAL', {'at': 0, 'by': {'/orders': 90000}})
    for basis, until in (('history 9 items', (now - 600 + 1800) * 1000), ('no doc: 3 checks assumed', None)):   # a guess is no usual time
        with open(plan, 'w', encoding='utf-8') as fh:
            json.dump({'tasks': [{'code': 'T1', 'p50': 30, 'basis': basis}]}, fh)
        os.utime(plan, (now, now + len(basis)))
        w = sc.who('test:T1@r1', sc.boards())
        assert w['until'] == until
    assert (w['name'], w['check'], w['task'], w['since']) == ('Tester T1', 'C3 Late', '2 of 3 checks finished', (now - 600) * 1000)
    assert [(s['name'], s['res'], s['to'] - s['from'], s['usual']) for s in w['steps']] == [('C1 Orders', 'PASS', 180000, 90000), ('C2 Runs', 'FAIL', 360000, None)]
    at = lambda ago: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - ago))   # noqa: E731
    old = osp.join(d, 'T1-C3_01_a.png')
    open(old, 'w').close()
    os.utime(old, (now - 86400,) * 2)   # the same run name yesterday
    for row, n in (({'agent': 'test:T1@r1', 'joined': at(700)}, 2), ({'agent': 'test:T1@r1', 'joined': at(30)}, 2)):   # a tester that joined again keeps its own checks
        w = sc.who('test:T1@r1', {'test:T1@r1': row})
        assert (len(w['steps']), w['since']) == (n, (now - 600) * 1000)


def test_a_browser_no_agent_named_says_its_site(sc):
    s = screen(sc, 'pid-4711', 1)
    s.where = 'shop.example, login anna'
    got = sc.row(s)
    assert (got['name'], got['task']) == ('Test browser', 'shop.example, login anna')


@pytest.mark.real
def test_real_chrome_password_windows_and_marks(sc, monkeypatch, tmp_path):
    """real_chrome, again when Chrome lost a new tab at its start (1 in 60 here, plain Chrome too, 0xC0000022: 2026-12-28), which also ends
    Playwright's driver; never once our recorder was attached."""
    from pokey.lib import engine_playwright as ep
    for i in range(3):
        begun = []
        try:
            return real_chrome(sc, monkeypatch, tmp_path / str(i), begun)
        except Exception as e:   # an assertion of ours is never tried again
            if begun or i == 2 or isinstance(e, AssertionError) or not any(x in str(e) for x in ('Target crashed', 'Page crashed', 'reading from the driver')):
                raise
            ep._PW.pop(threading.get_ident(), None)


def till(p, cond, seconds=15):
    """Wait, the page's events handled: a loaded PC gets its picture later."""
    end = time.time() + seconds
    while not cond() and time.time() < end:
        p.wait_for_timeout(100)


def real_chrome(sc, monkeypatch, tmp_path, begun):
    """The product loop on a real Chrome: a field shown for 300 ms, or 16 ms while the page moves, also in an open shadow root, is on no kept picture (its red text is the only red), a frozen page is a gap,
    each tab of a session has its own window, another client's new page is not taken for ours."""
    from PIL import Image
    import io
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME:
        pytest.skip('never here: no Chrome')
    monkeypatch.setattr(sc, 'cap_bytes', lambda: 1 << 26)
    with socket.socket() as k:
        k.bind(('127.0.0.1', 0))
        port = k.getsockname()[1]
    ch = subprocess.Popen([b.CHROME, '--headless=new', f'--remote-debugging-port={port}', f'--user-data-dir={tmp_path / "p"}', '--window-size=1000,700', *b.QUIET_ARGS, 'about:blank'])
    try:
        br, end = None, time.time() + 20
        while br is None:   # flow: bounded, 20 s
            try:
                br = ep.playwright().chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
            except Exception:
                if time.time() > end:
                    raise
                time.sleep(0.3)
        ctx = br.contexts[0]
        p, other = b.own_window_page(br, ctx), b.own_window_page(br, ctx)
        c = br.new_browser_cdp_session()
        assert len({c.send('Browser.getWindowForTarget', {'targetId': b.tab_id(x)})['windowId'] for x in (p, other)}) == 2
        p.set_content('<input id=i type=password name=password value=WWWWWWWW style="font:60px monospace"><p id=k>x</p>'
                      '<style>#i{color:#f00}#i[type=password]{color:#00f}</style>')
        reds = lambda j: sum(1 for x in Image.open(io.BytesIO(j)).convert('RGB').getdata() if x[0] > 180 and x[1] < 90 and x[2] < 90)
        dots = reds(p.screenshot())
        p.evaluate("i.type='text'")
        assert dots == 0 and reds(p.screenshot()) > 500   # the check sees the text, and only the text
        p.evaluate("i.type='password'")
        def changes(js):
            was = json.loads(p.evaluate(sc.FIELDS))[0]
            p.evaluate(js)
            p.wait_for_timeout(100)
            return json.loads(p.evaluate(sc.FIELDS))[0] - was
        changes('0')
        host = "const h=document.createElement('div'),r=h.attachShadow({mode:'open'}),x='<input name=password value=W>';"
        assert changes(f'()=>{{{host}r.innerHTML=x;document.body.append(h);setTimeout(()=>h.remove(),30)}}') >= 1   # came and went between two reads
        assert changes(f"()=>{{{host}document.body.append(h);setTimeout(()=>r.innerHTML=x,20);setTimeout(()=>r.innerHTML='',50)}}") >= 1   # drawn later, gone again
        assert changes(f"()=>{{{host}r.innerHTML='<b>row</b>';document.body.append(h)}}") == 0   # no field in it: the pictures go on
        first = []
        for u in ('a', 'b', 'c'):   # a new page is told apart by its number alone: its world's id can be the old one's
            other.goto(f'data:text/html,{u}')
            first.append(json.loads(other.evaluate(sc.FIELDS))[0])
        assert len(set(first)) == 3, first
        begun.append(1)
        for n in range(8):   # shown just before we look: Chrome's first picture may still be the old one
            p.evaluate("i.type='text'")
            p.wait_for_timeout(60)
            p.evaluate("i.type='password'")
            s0, q0 = sc.Screen('z', 'browser', 'z'), threading.Event()
            threading.Thread(target=sc.watch_tab, args=(s0, port, b.tab_id(p), q0), daemon=True).start()
            p.wait_for_timeout(1800)
            if n == 7:
                till(p, lambda: s0.pics)
            q0.set()
            assert not [1 for _, j in s0.pics if reds(j)]
        assert s0.pics
        s, q = sc.Screen('a', 'browser', 'a'), threading.Event()
        s.open = time.time() + 60
        t = threading.Thread(target=sc.watch_tab, args=(s, port, b.tab_id(p), q), daemon=True)
        t.start()
        for i in range(6):
            p.evaluate("i.type='text'")
            p.wait_for_timeout(300)
            p.evaluate("i.type='password';k.textContent=Math.random()")
            p.wait_for_timeout([200, 3000][i % 2])   # a quiet stretch: a picture is asked for again after 2 s
        red = [reds(j) for _, j in s.pics]
        assert red and max(red) == 0, red
        p.evaluate('''()=>{const h=document.body.appendChild(document.createElement('div')),r=h.attachShadow({mode:'open'});
            r.innerHTML='<input type=password name=password value=WWWWWWWW style="font:60px monospace;color:#f00">';globalThis.f=r.firstChild;
            globalThis.mv=setInterval(()=>{k.textContent=Math.random();k.style.marginLeft=Math.random()*200+'px'},16)}''')
        had = len(s.pics)
        for i in range(12):
            p.evaluate("e=>new Promise(ok=>{const x=e?f:i,c=x.style.color;x.style.color='#f00';x.type='text';setTimeout(()=>{x.type='password';x.style.color='#00f';ok()},16)})", i % 2)
            p.wait_for_timeout([900, 2200][i // 2 % 2])   # sooner than SETTLE: no picture; later: one
        red = [reds(j) for _, j in list(s.pics)[had:]]
        assert red and max(red) == 0, red
        p.evaluate("clearInterval(mv);i.style.color='';i.type='text'")
        till(p, lambda: s.state == 'hidden')
        assert s.state == 'hidden' and any(m['kind'] == 'gap' for m in s.marks)
        p.goto('data:text/html,<p>next')
        till(p, lambda: s.state == 'live')
        assert s.state == 'live' and len([m for m in s.marks if m['kind'] == 'page']) == 2   # a new page: a new world, the pictures go on
        for v in range(0, 201, 20):   # more changes than Chrome sends without an answer: the last one is still the one kept
            p.evaluate(f"document.body.style.background='rgb({v},{v},{v})'")
            p.wait_for_timeout(60)
        till(p, lambda: abs(Image.open(io.BytesIO(s.pics[-1][1])).convert('RGB').getpixel((300, 300))[0] - 200) < 6)
        assert abs(Image.open(io.BytesIO(s.pics[-1][1])).convert('RGB').getpixel((300, 300))[0] - 200) < 6
        q.set()
        t.join(5)
        assert not t.is_alive()
        br.new_browser_cdp_session().send('Browser.close')
        ch.wait(15)
    finally:
        if ch.poll() is None:
            ch.kill()
