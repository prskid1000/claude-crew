"""pokey ui matrix: a variant's throw is its FAIL row and the rest still run; tester_screen raises fn's own throw; a variant's context gets only set options;
contrast, hit test, page check and recording on a real page; a failed phone action raises. Usage: python -X utf8 kitlib/tests/kit_tests.py --area ui-matrix. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os.path as osp

import pytest

from pokey.lib import ui_checks as uc


class _Page:
    viewport_size = {'width': 1, 'height': 1}

    def set_viewport_size(self, v):
        pass


class _S:
    page = _Page()


def _bare_assert(v):
    assert v['viewport'] == 'never'


def test_matrix_throw_is_its_fail_row():
    seen = []

    def fn(v):
        seen.append(v['tag'])
        if len(seen) == 1:
            raise RuntimeError('boom')
        return {'result': 'PASS'}
    rows = uc.matrix(_S(), fn, {'viewports': ['1366x768', '390x844']})
    assert [r['result']['result'] for r in rows] == ['FAIL', 'PASS'] and 'boom' in rows[0]['result']['error'] and len(seen) == 2


def test_variant_page_context_and_close(monkeypatch):
    """_variant_page: only set options reach new_context (a non light/dark theme: no colour scheme); close ends the tab, then the context."""
    from pokey.lib import browser as b
    seen = []
    ctx = type('C', (), {'close': lambda self: seen.append('ctx')})()
    br = type('B', (), {'new_context': lambda self, **k: seen.append(k) or ctx})()
    monkeypatch.setattr(uc.ep, 'marked_ua', lambda browser: '')
    monkeypatch.setattr(uc.ep, 'block_service_workers', lambda c, o: None)
    for n, f in (('browser_opts', lambda t: {}), ('qa_of', lambda p: {}), ('set_qa', lambda p, q: None), ('close_tab', lambda p, k: seen.append('tab')),
                 ('open_tab', lambda browser, key, agent=None, ctx=None: 'page')):
        monkeypatch.setattr(b, n, f)
    s, hold = type('S', (), {'key': 'k', 'page': None})(), {'url': 'about:blank'}
    assert uc._variant_page(s, br, {'viewport': '390x844', 'theme': 'sepia'}, None, hold) == 'page'
    hold['close']()
    assert seen == [{'viewport': uc.dims('390x844')}, 'tab', 'ctx']


def test_tester_screen_raises_the_original_throw(monkeypatch):
    monkeypatch.setattr(uc, 'qa_cfg', lambda: {})
    with pytest.raises(AssertionError):
        uc.tester_screen(_S(), _bare_assert)
    assert uc.tester_screen(_S(), lambda v: {'error': 'data, not a throw'})[0]['result'] == {'error': 'data, not a throw'}


def test_matrix_names_a_failed_connect():
    s = _S()
    s.page = _Page()
    s.page.url, s.page.context = 'about:blank', type('C', (), {'storage_state': lambda self: {}})()
    s.connect = lambda: (_ for _ in ()).throw(RuntimeError('CDP refused'))
    rows = uc.matrix(s, lambda v: {'result': 'PASS'}, {'viewports': ['1366x768', '390x844']}, parallel=2)
    assert [r['result']['error'] for r in rows] == ['no browser connection: CDP refused'] * 2


@pytest.mark.real
def test_checks_and_recording_on_a_real_page(tmp_path, monkeypatch):
    """contrast reads any CSS colour, hit_test takes the shown one of two same texts, page_check starts each state with empty storage in
    one load, a recording lasts as long as its last screen stood and its events hold no typed password and no token."""
    import shutil
    import subprocess
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME or not shutil.which('ffmpeg'):
        pytest.skip('never here: no Chrome or no ffmpeg')
    monkeypatch.setenv('CLAUDE_RUNTIME', str(tmp_path))   # the recording goes to a runtime: from the live clone tmp_path is inside the kit
    html = tmp_path / 'p.html'
    html.write_text("""<p id=a style="color:oklch(0.55 0 0);background:oklch(0.5 0 0)">text</p><p id=b style="color:rgb(0,0,0)">text</p>
<b style="display:none">Save</b><button>Save</button><input id=pw type=password><input id=code autocomplete=one-time-code><input id=name>
<script>document.title = String(localStorage.length); localStorage.setItem('x', '1')</script>""", encoding='utf-8')
    br = ep.playwright().chromium.launch(executable_path=b.CHROME, headless=True)
    try:
        page = br.new_page()
        page.goto(html.as_uri())
        bad, good = uc.contrast(page, '#a'), uc.contrast(page, '#b')
        assert not bad['pass'] and bad['ratio'] < 1.5 and good['pass'], (bad, good)
        assert uc.hit_test(page, [{'text': 'Save'}])['pass']
        s = type('S', (), {'page': page, 'engine': 'chrome'})()
        stop = b.record(s, str(tmp_path / 'r.mp4'))
        for sel in ('#pw', '#code', '#name'):
            b.set_input(page, sel, 'made-up', enter=False)
        b.act(page, 'navigate', 'http://app/x?token=' + 'made-up-' * 4)
        page.wait_for_timeout(1500)
        d = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', stop()], capture_output=True, text=True)
        assert float(d.stdout) > 1, d
        ev = json.loads((tmp_path / 'r.mp4.events.json').read_text(encoding='utf-8'))['events']
        assert [e.get('text') for e in ev] == ['[hidden]', '[hidden]', 'made-up', None] and 'made-up' not in ev[3]['target'], ev
    finally:
        br.close()
    fns = "window.__uic = { settle: () => '', openAll: () => 0, scan: () => [{ el: document.title }], fit: () => [] };" \
          "for (const k of ['layout', 'rows', 'svgs', 'cols', 'stray', 'links']) window.__uic[k] = () => []"
    res = uc.page_check(fns, html.as_uri(), [800], [[]], str(tmp_path), 's')
    assert [r['clipped'] for r in res] == [[{'el': '0'}]] * 2, res


def test_browser_steps_say_what_failed_and_keep_no_secret(kit_env, monkeypatch, tmp_path):
    """A page that did not load and a missing element raise; a typed password and a token stay out of the kept files; a login again
    after a 401 does not trust the stored token, unless another tab logged in since."""
    import json, time, types
    from pokey.lib import browser as b
    err, store, did = [''], {'tok': 'old'}, []

    class Page:
        url = 'http://app/a'
        context = types.SimpleNamespace(clear_cookies=lambda: did.append('cookies'))

        def goto(self, u, **k):
            if 'late' in err[0]:
                self.on_nav(types.SimpleNamespace(parent_frame=None))
            if err[0]:
                raise RuntimeError(err[0])
            self.url = u

        def on(self, ev, fn):
            self.on_nav = fn

        def evaluate(self, js, a=None):
            if 'Storage.clear()' in js:
                return store.clear()
            return [store.pop(k, None) for k in a] if 'removeItem' in js else store.get('tok')
        wait_for_timeout = lambda self, ms: None
        remove_listener = lambda self, ev, fn: None
        query_selector = lambda self, s: None
    page = Page()
    for err[0], why in (('net::ERR_CONNECTION_REFUSED at http://app/b', 1), ('Timeout 90000ms exceeded.', 1), ('late: Timeout 90000ms exceeded.', 0), ('net::ERR_ABORTED at x', 0), ('NS_BINDING_ABORTED', 0),
                        ('Page.goto: Download is starting', 0), ('', 0)):
        assert bool(b.nav(page, 'http://app/b')) == bool(why), err
    err[0] = 'net::ERR_CONNECTION_REFUSED'
    with pytest.raises(RuntimeError, match='http://app/c did not load'):
        b.go(page, 'http://app/c')
    err[0] = ''
    monkeypatch.setattr(b, 'unmark', lambda p: None)
    monkeypatch.setattr(b, 'check_name', lambda f: f)
    with pytest.raises(RuntimeError, match='"#gone" not found'):
        b.shot(page, str(tmp_path / 'x.png'), selector='#gone')
    word = 'made-up-' * 4
    s = types.SimpleNamespace(page=page, target={'web': 'http://app', 'webLogin': {'tokenKeys': ['tok']}}, tenant='t', as_='u', key='', net={
        'failed': [{'url': f'http://app/x?token={word}', 'status': 401, 'body': json.dumps({'accessToken': word})}]})
    b.save_net(s, str(tmp_path / 'net.json'))
    kept = (tmp_path / 'net.json').read_text(encoding='utf-8')
    assert 'made-up' not in kept and '"status": 401' in kept

    monkeypatch.setattr(b, 'login', lambda *a: did.append('login') or store.update(tok='new'))
    monkeypatch.setattr(b, 'restore_login', lambda *a: did.append('restore') or True)
    b.ensure_login(page, s.target, 't', 'u', 'k')
    assert not did   # looks logged in: nothing to do
    b.relogin(s)
    assert did == ['login'] and store == {'tok': 'new'}
    b._save_json(b._session_file(s.target, 't', 'u'), {'at': int(time.time() * 1000) + 5000})
    b.relogin(s)
    assert did == ['login', 'restore']
    for ago, seen in ((1000, time.time() * 1000), (700000, 0)):   # stored before this tab's own login, or over 10 min ago: no proof
        b._save_json(b._session_file(s.target, 't', 'u'), {'at': int(time.time() * 1000) - ago})
        b.meta(page)['loginAt'] = seen
        b.relogin(s)
        assert did.pop() == 'login' and len(did) == 2, ago
    b._save_json(b._session_file(s.target, 't', 'u'), {'at': 1})
    monkeypatch.setattr(b, 'login', lambda *a: did.append('no-op'))
    with pytest.raises(RuntimeError, match='no new token'):   # an app that shows no login page
        b.relogin(s)
    assert not osp.exists(b._session_file(s.target, 't', 'u'))
    s.target['webLogin'] = {}   # no tokenKeys: the login is a cookie or any stored key
    store['any'] = 'old'
    b.relogin(s)
    assert did[2:] == ['no-op', 'cookies', 'no-op'] and not store
    s.target['webLogin'] = {'path': '/login'}
    b.set_qa(page, {'t': s.target, 'tenant': 't', 'as': 'u', 'key': 'k'})
    page.goto = lambda u, **k: setattr(page, 'url', 'http://app/login')
    monkeypatch.setattr(b, 'ensure_login', lambda *a: delattr(page, 'goto') or err.__setitem__(0, 'net::ERR_CONNECTION_REFUSED'))
    with pytest.raises(RuntimeError, match='http://app/d did not load'):   # sent to the login, then the page itself fails
        b.go(page, 'http://app/d')


def test_a_session_opens_only_on_a_page_that_loaded(kit_conf, monkeypatch):
    """The first page did not load: the session raises and its tab goes; an empty 401 before the login is no failure, after it it is."""
    import types
    from pokey.lib import browser as b
    kit_conf({'repos': []})
    err, did = [], []

    class Page:
        url = 'about:blank'
        on = remove_listener = set_default_timeout = set_default_navigation_timeout = lambda self, *a: None

        def goto(self, u, **k):
            why = err.pop(0) if err else ''
            if why:
                raise RuntimeError(why)
            self.url = u
    monkeypatch.setattr(b.ep, 'engine', lambda e: {'reuse': lambda *a: (types.SimpleNamespace(close=lambda: did.append('closed')), Page())})
    monkeypatch.setattr(b, 'cfg', lambda: {'default': 'x', 'targets': {'x': {'web': 'http://localhost:1', 'webLogin': {'path': '/login'}, 'users': {'u': ['a', 'b']}}, 'open': {'web': 'http://localhost:1'}}})

    def logged(page, *a):
        did.append('login')
        page.url = 'http://localhost:1/home'
    monkeypatch.setattr(b, 'ensure_login', logged)
    monkeypatch.setattr(b, 'settle', lambda p: None)
    monkeypatch.delenv('KIT_QA_TARGETS', raising=False)
    empty = 'net::ERR_HTTP_RESPONSE_CODE_FAILURE at x'
    for errs, path, want in ((['net::ERR_CONNECTION_REFUSED'], None, ['closed']), ([empty], None, ['login']), ([empty, empty], '/x', ['login', 'closed'])):
        err[:], did[:] = errs, []
        if 'closed' in want:
            with pytest.raises(RuntimeError, match='did not load'):
                b.session('x', path=path)
        else:
            b.session('x', path=path).done()
            did.remove('closed')
        assert did == want, errs
    err[:] = [empty]
    with pytest.raises(RuntimeError, match='did not load'):   # no login follows
        b.session('open', path='/x')


def test_phone_actions_quote_text_and_raise_on_failure(monkeypatch):
    import types
    from pokey.lib import ui_android as ua
    sent, ans = [], {'code': 0, 'out': '', 'err': ''}
    monkeypatch.setattr(ua, 'adb', lambda *a, **k: sent.append(a + ((k['stdin'],) if k.get('stdin') else ())) or types.SimpleNamespace(**ans))
    monkeypatch.setenv('ANDROID_SERIAL', '192.168.1.3:40001')
    assert ua.tag() == '192.168.1.3_40001'
    say = []
    assert ua.run('type', ["it's *", '', '', ''], say.append) == 0 == ua.run('openurl', ['http://h/a?b=1&c=2', '', '', ''], say.append)
    assert """input text 'it'"'"'s%s*'; exit $?""" in sent[0][-1] and "it'" not in ' '.join(sent[0][:-1]) and sent[1][-1] == "'http://h/a?b=1&c=2'"
    for bad in ({'code': 1, 'out': '', 'err': 'error: device offline'}, {'code': 0, 'out': 'Starting: Intent\nError: Activity not started, unable to resolve Intent', 'err': ''}):
        ans.update(bad)
        with pytest.raises(RuntimeError, match='device offline|unable to resolve'):
            ua.run('openurl', ['x', '', '', ''], say.append)


def test_a_typed_text_reaches_the_phones_shell_without_a_cr(tmp_path, monkeypatch):
    import sys
    from pokey.lib import ui_android as ua
    real, got = ua.run_exe, tmp_path / 'stdin'
    child = f'import sys; open({str(got)!r}, "wb").write(sys.stdin.buffer.read())'
    monkeypatch.setattr(ua, 'run_exe', lambda exe, args, **k: real(sys.executable, ['-c', child], **k))
    ua.act('input', 'text', "'abc'")
    assert got.read_bytes() == b"input text 'abc'; exit $?"


SHOPS = {'deploy': {'productionPattern': '(?i)prod|critical'}, 'repos': [
    {'name': 'api', 'deploys': [{'target': 'a-production', 'health': {'url': 'https://prod-api.a-shop.test/h'}}, {'target': 'a-staging', 'health': 'https://beta-api.a-shop.test/h'},
                                {'target': 'b-production', 'health': 'https://live.b-shop.test/'}, {'target': 'b-critical', 'health': 'https://critical-api.b-shop.test/'},
                                {'target': 'one-production', 'health': 'https://only.lonely.test/'}]},
    {'name': 'both', 'deploys': [{'target': 'x-staging', 'health': 'https://f1.cloud.test/'}, {'target': 'x-production', 'health': 'https://f1.cloud.test/'}, {'target': 'none', 'health': 'none: an app'}]}]}


def test_a_check_never_reaches_a_production_host(kit_conf, monkeypatch):
    from pokey.lib import browser as b, engine_playwright as ep, targets as tg
    kit_conf(SHOPS)
    local, crit = {'web': 'http://localhost:4200', 'api': 'http://localhost:8443'}, {'web': 'https://critical.b-shop.test', 'api': 'https://critical-api.b-shop.test'}
    targets = {'local-a': local, 'b-critical': crit, 'a-staging': {'web': 'https://web1.a-shop.test'}}
    net = tg.browser_net(local, targets)
    refused = lambda n, *hs: [tg.net_refused(n, f'https://{h}/x') for h in hs]   # noqa: E731
    assert all(refused(net, 'x.lonely.test', 'prod-api.a-shop.test', 'PROD-API.a-shop.test', 'media.a-shop.test', 'a-shop.test', 'live.b-shop.test', 'prod-pod.b-shop.test', 'critical-pod.b-shop.test', 'only.lonely.test'))
    assert not any(refused(net, 'localhost', 'beta-api.a-shop.test', 'web1.a-shop.test', 'media-staging.a-shop.test', 'maps.other.test', 'f1.cloud.test'))
    own = tg.browser_net(crit, targets)   # a production-like target reaches its own hosts, no other production
    assert refused(own, 'critical.b-shop.test', 'critical-pod.b-shop.test', 'live.b-shop.test', 'prod-api.a-shop.test') == [False, False, True, True]
    assert '--no-proxy-server' in ep.net_args(net) and ep.net_args(None) == [] == ep.net_args(None, 'firefox')
    assert b.session_key('t', 'x', 'u') != b.session_key('t', 'x', 'u', net) != b.session_key('t', 'x', 'u', own)   # a browser with other rules is not reused
    kit_conf({'deploy': SHOPS['deploy']})   # a remote target too: its own domain may hold a production nobody named
    assert refused(tg.browser_net(crit, targets), 'critical.b-shop.test', 'critical-pod.b-shop.test', 'live.b-shop.test', 'maps.other.test') == [False, False, True, False]
    kit_conf({'deploy': SHOPS['deploy'], 'repos': [{'name': 'a', 'deploys': [{'target': 'a-production', 'health': ''}]}]})
    assert refused(tg.browser_net(targets['a-staging'], targets), 'web1.a-shop.test', 'media-staging.a-shop.test', 'api.a-shop.test', 'maps.other.test') == [False, False, True, False]
    kit_conf({'repos': []})   # production not known: a local check reaches this machine only
    net = tg.browser_net(local, targets)
    assert refused(net, 'any.where.test', 'localhost', '127.0.0.1') == [True, False, False] and tg.browser_net(crit, targets)['block'] == []


def test_a_partly_known_production_stays_out_of_reach(kit_conf):
    """One host known: its whole domain; a production target's own addresses count; a deploy without an address: this machine only."""
    from pokey.lib import targets as tg
    row = lambda *hs: {'deploy': {'productionPattern': '(?i)prod|critical'}, 'repos': [{'name': 'a', 'deploys': [{'target': 'a-production', 'health': h} for h in hs]}]}   # noqa: E731
    local, api = {'web': 'http://localhost:1'}, 'https://api.shop.test'
    for host in ('www.shop.test', 'shop.test', 'api.eu.shop.test'):
        kit_conf(row(f'https://{host}/h'))
        net = tg.browser_net(local, {})
        assert tg.net_refused(net, api) and tg.net_refused(net, api + './x') and not tg.net_refused(net, 'https://api.staging.shop.test') and not tg.net_refused(net, 'https://maps.other.test'), host
        for own in ('acme.staging.shop.test', 'staging-media.shop.test'):   # a word of its own name opens nothing
            net = tg.browser_net({'web': f'https://{own}'}, {})
            assert not tg.net_refused(net, f'https://{own}') and all(tg.net_refused(net, f'https://{h}.shop.test') for h in ('acme', 'acme-api', 'prod-acme', 'media', 'prod-media')), own
        net = tg.browser_net({'web': 'https://staging-prod-copy.shop.test'}, {'a-production': {'web': f'https://{host}'}})   # nor a production-like one
        assert all(tg.net_refused(net, f'https://{h}.shop.test') for h in ('prod-api', 'prod')), host
    for api in ('https://api.b-shop.test', 'api.b-shop.test'):   # without a scheme: not readable, this machine only
        assert tg.net_refused(tg.browser_net(local, {'b-production': {'api': api}}), 'https://app.b-shop.test'), api
    for host, seen in (('www.müller-shop.test', 'api.xn--mller-shop-9db.test'), ('www.straße-shop.test', 'any.where.test'), ('www.shop.test.', 'api.shop.test')):   # as the browser spells it; not spellable: this machine only
        kit_conf(row(f'https://{host}/h'))
        net = tg.browser_net(local, {})
        assert tg.net_refused(net, f'https://{seen}') and tg.net_refused(net, 'https://maps.other.test') == (seen == 'any.where.test'), host
    kit_conf(row('https://f1.eu.amazonaws.com/', 'none: a mobile app'))   # a shared domain: that host alone
    assert [tg.net_refused(tg.browser_net(local, {}), f'https://{h}.eu.amazonaws.com') for h in ('f1', 'f2')] == [True, False]
    kit_conf({'deploy': {'productionPattern': 'prod'}})
    for web, host in (('{tenant}.web.app', 'pod.web.app'), ('{tenant}-shop.test', 'pod-shop.test'), ('{tenant}.shop.test', 'pod.shop.test')):   # a production address per tenant
        assert [tg.net_refused(tg.browser_net(local, {'a-production': {'web': f'https://{web}'}}), f'https://{h}') for h in (host, 'maps.other.test')] == [True, False], web
    kit_conf(row('https://www.shop.test', ''))
    assert tg.net_refused(tg.browser_net(local, {}), 'https://maps.other.test') and not tg.net_refused(tg.browser_net(local, {}), 'http://localhost:9')


def test_every_browser_start_gets_the_rules(kit_conf, tmp_path, monkeypatch):
    """The login's Chrome, the served chromium and the session hand them on; an engine that cannot hold them is refused before it starts."""
    from pokey.lib import browser as b, engine_playwright as ep, targets as tg
    net, argv, view = {'block': ['*.shop.test'], 'allow': ['localhost']}, [], {'width': 9, 'height': 9}
    flag = ep.net_args(net)[0]

    def stop(*a, **k):
        argv.append(a)
        raise RuntimeError('stop')

    def no(*a):
        raise OSError
    monkeypatch.setattr(b, '_cdp_connect', no)
    monkeypatch.setattr(ep, 'spawn_hidden', stop)
    monkeypatch.setattr(ep, 'pw_type', lambda e: None)
    with pytest.raises(RuntimeError, match='stop'):
        b._chrome_browser('k', 1, view, {'lang': 'en'}, net)
    with pytest.raises(RuntimeError, match='stop'):
        ep.pw_served('chromium', {}, view, [], 1, str(tmp_path), net)
    assert flag in argv[0][1] and flag in json.loads(argv[1][1][-1])
    for eng in ('firefox', 'webkit'):
        for start in (lambda: ep.pw_page(eng, {}, view, net=net), lambda: ep.pw_served(eng, {}, view, [], 1, str(tmp_path), net)):   # noqa: B023
            with pytest.raises(RuntimeError, match='use chrome or chromium'):
                start()
    kit_conf(SHOPS)
    t = {'web': 'http://localhost:4200'}
    monkeypatch.setattr(b, 'cfg', lambda: {'default': 'local-a', 'targets': {'local-a': t}})
    for n, f in (('default_user', lambda *a: 'u'), ('tenant_of', lambda *a: ''), ('browser_opts', lambda *a: {'engine': 'chrome', 'width': 9, 'height': 9, 'lang': 'en'}), ('CHROME', 'chrome'), ('_chrome_browser', stop)):
        monkeypatch.setattr(b, n, f)
    monkeypatch.setattr(b.wl, 'web_login_of', lambda *a: None)
    monkeypatch.delenv('KIT_BROWSER_ENGINE', raising=False)
    monkeypatch.delenv('KIT_QA_TARGETS', raising=False)
    with pytest.raises(RuntimeError, match='stop'):
        b.session('local-a')
    assert argv[2][-1] == tg.browser_net(t, {'local-a': t}) and argv[2][-1]['block']
    assert argv[2][0] == b.session_key('local-a', '', 'u', argv[2][-1])
    kit_conf({'deploy': SHOPS['deploy'], 'repos': [{'name': 'b', 'deploys': [{'target': 'b-production', 'health': 'https://live.b-shop.test/'}]}]})
    monkeypatch.setattr(b, 'cfg', lambda: {'targets': {'b-critical': {'web': 'https://critical-{tenant}.b-shop.test', 'api': 'https://{tenant}-api.b-shop.test'}}})   # its tenant filled in, it still knows itself
    monkeypatch.setattr(b, 'tenant_of', lambda *a: 'pod')
    with pytest.raises(RuntimeError, match='stop'):
        b.session('b-critical')
    assert [tg.net_refused(argv[-1][-1], f'https://{h}.b-shop.test') for h in ('critical-pod', 'critical-media', 'pod-api', 'live')] == [False, False, False, True]
    argv.pop()
    monkeypatch.setattr(b, 'cfg', lambda: {'default': 'local-a', 'targets': {'local-a': t}})
    monkeypatch.setattr(b, 'tenant_of', lambda *a: '')
    kit_conf(SHOPS)
    monkeypatch.setattr(ep, 'engine', lambda e: {'reuse': stop})
    with pytest.raises(RuntimeError, match='stop'):
        b.session('local-a')
    assert argv[3][-1] == argv[2][-1]


def test_a_production_build_in_a_real_browser_sends_nothing(tmp_path):
    """Every name is this machine: without the rules the made-up production host answers, with them nothing arrives: no request, redirect, socket or worker."""
    import http.server, threading
    from pokey.lib import browser as b, engine_playwright as ep
    if not osp.exists(ep.pw_type('chromium').executable_path):
        pytest.skip('never here: python -m playwright install chromium')
    came = []

    class Shop(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            came.append(self.headers['Host'].split(':')[0] + self.path)
            prod = f"prod-api.shop.localhost:{self.server.server_port}"
            self.send_response(302 if self.path == '/go' else 200)
            self.send_header('Location', f'http://{prod}/moved')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Content-Type', 'text/javascript' if self.path == '/w.js' else 'text/html')
            self.end_headers()
            self.wfile.write((f"fetch('http://{prod}/worker').catch(() => 0).then(() => postMessage(1))" if self.path == '/w.js' else
                              f"<img src='http://{prod}/img'><script>try {{ new WebSocket('ws://{prod}/ws') }} catch (e) {{}}\n"
                              f"const get = u => fetch(u).catch(() => 0), w = new Worker('/w.js')\n"
                              f"Promise.all([get('http://{prod}/api'), get('http://{prod.replace(':', '.:')}/dot'), get('/go'), new Promise(r => w.onmessage = r)])"
                              f".then(() => document.title = 'done')</script>").encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Shop)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for net in (None, {'block': ['*.shop.localhost'], 'allow': ['127.0.0.1', 'localhost']}):
            came.clear()
            br, page = ep.pw_page('chromium', {}, {'width': 300, 'height': 200}, net=net)
            try:
                log = b.watch(page, rules=net)
                page.goto(f'http://127.0.0.1:{srv.server_port}/')
                page.wait_for_function("document.title === 'done'", timeout=20000)
            finally:
                br.close()
            out = {x.rsplit('/', 1)[1] for x in came if x.startswith('prod-api')}
            if net is None:
                assert {'api', 'dot', 'moved', 'worker', 'img', 'ws'} <= out
            else:
                assert not out and 'api' in [f['url'].rsplit('/', 1)[1] for f in log['failed'] if f['status'] == 'BLOCKED']
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_variant_that_did_not_load_fails_and_a_font_scale_is_set(monkeypatch):
    """A load error, an error status or the login page is the variant's failure; a page never quiet did load; fontScale is set and put back."""
    import types
    from pokey.lib import browser as b
    t = {'web': 'http://app', 'webLogin': {'path': '/login'}}
    monkeypatch.setattr(b, 'qa_of', lambda p: {'t': t})

    def page(status=200, err='', at='http://app/x'):
        def goto(u, **k):
            if err:
                raise RuntimeError(err)
            return types.SimpleNamespace(status=status)
        return types.SimpleNamespace(goto=goto, url=at)
    for p, why in ((page(500), 'status 500'), (page(err='net::ERR_REFUSED'), 'ERR_REFUSED'), (page(at='http://app/login'), 'login page')):
        with pytest.raises(RuntimeError, match=why):
            uc._load(b, p, 'http://app/x')
    uc._load(b, page(), 'http://app/x')
    uc._load(b, page(err='Timeout 90000ms exceeded'), 'http://app/x')
    sent = []
    monkeypatch.setattr(b, '_cdp', lambda p: types.SimpleNamespace(send=lambda m, a: sent.append(a['fontSizes']['standard'])))
    s = _S()
    s.page = _Page()
    uc.matrix(s, lambda v: {'result': 'PASS'}, {'fontScales': [1.5, None]})
    assert sent == [24, 16, 16]


def test_a_tab_that_ends_the_driver_is_opened_on_a_new_one(monkeypatch):
    from pokey.lib import browser as b
    seen = []
    br = type('B', (), {'contexts': [type('C', (), {'grant_permissions': lambda self, *a, **k: None})()]})()

    def tab(*a, **k):
        seen.append('tab')
        if seen.count('tab') == 1:
            raise RuntimeError('BrowserContext.new_page: Connection closed while reading from the driver')
        return 'page'
    monkeypatch.setattr(b, '_chrome_browser', lambda *a: seen.append('connect') or br)
    monkeypatch.setattr(b, 'open_tab', tab)
    monkeypatch.setattr(b.ep, 'restart', lambda: seen.append('restart'))
    assert b._own_tab('k', 1, {}, {}, None, 'a', 'http://x')[2] == 'page'
    assert seen == ['connect', 'tab', 'restart', 'connect', 'tab']
