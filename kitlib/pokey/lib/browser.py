"""browser.py: headless browser library for any web app (port of lib/browser.py; Playwright for Python, sync API). Headless always.
targets.local.json: web, webLogin, users, browser: one Chrome per target+tenant+user (a CDP port, shared with every caller), a tab
each; logins: one locked session file, never log out. webLogin types: lib/web_login.py; browser.engine chrome | chromium | firefox |
webkit (lib/engine_playwright.py; the last two only where no production host is to be blocked: targets.browser_net).
  import sys; sys.path.insert(0, '<kit>/kitlib'); from pokey.lib import browser as b
  s = b.session(target=..., as_=..., path='/x'); b.wait_for(s.page, 'Saved'); b.shot(s.page, f); b.sheet(s, [f, g], out)
  b.save_net(s, f) (s.net['failed']; console errors: s.net['console'], kitCaused = the kit's own); stop = b.record(s, 'x.mp4'); stop(); b.matrix(s, fn); s.done(); waits <= 20 s, no sleeps
CLI (supervise, bossy release): python -X utf8 <kit>/kitlib/pokey/lib/browser.py sweep [<agent>] -> the count of tabs closed ·
kill <port> -> a login's browser closed. Exit codes: 0 ok · 1 crash · 2 usage.
Sections: L24-59 config · L62-262 login · L265-360 browsers · L363-577 tabs · L580-726 session · L729-860 actions ·
  L863-877 ui checks · L880-1001 evidence · L1004-1021 cli"""
import atexit, base64, contextlib, datetime as dt, json, os, os.path as osp, re, shutil, subprocess, sys, threading, time, weakref

SKILLS = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
if SKILLS not in sys.path:
    sys.path.insert(0, SKILLS)
from _kit import locks, log, os_, paths as _paths   # noqa: E402
from _kit.jsonio import read_json as _read_json, write_atomic   # noqa: E402
from pokey.lib import engine_playwright as ep, report, targets as ptg, ui_checks as ui, web_login as wl   # noqa: E402

KIT = osp.dirname(SKILLS)


# ---- config: targets.local.json, kit paths, the browser binary
_MEMO = {}


def cfg():
    """targets.local.json (pokey targets.py's file rule), read once per process."""
    if 'cfg' not in _MEMO:
        from pokey.lib.targets import targets_file
        _MEMO['cfg'] = _read_json(targets_file(), None) or {'targets': {}}
    return _MEMO['cfg']


runtime_dir, kit_path = _paths.runtime_dir, _paths.kit_path


def kit_config():
    """org < personal < machine (SETUP.md "Org layer")."""
    from _kit.config import effective
    return effective(KIT)


CHROME = _paths.find_browser() or None
QUIET_ARGS = list((_read_json(osp.join(SKILLS, 'crafty', 'vocab.json'), {}) or {}).get('chromeQuietArgs') or [])
DEFAULTS = _read_json(osp.join(SKILLS, 'crafty', 'kit.example.json'), {})['localFiles']['skills/pokey/targets.local.json']['browser']   # the one home of the browser defaults


def browser_opts(t, c=None):
    """The browser block: defaults (size; lang from the OS locale), then the config's (c, else cfg()), then target t's."""
    import locale
    lang = locale.getlocale()[0]
    if os.name == 'nt':   # getlocale says 'English_United States' there
        import ctypes
        lang = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultLCID())
    lang = (lang or 'en-US').replace('_', '-')
    return {'engine': 'chrome', 'lang': lang, 'width': DEFAULTS['width'], 'height': DEFAULTS['height'], **((cfg() if c is None else c).get('browser') or {}),
            **((t or {}).get('browser') or {})}


# ---- login: targets, network watch, login steps, saved logins
def target_of(name):
    """Return configured target dict for name (or cfg default), raising RuntimeError if unknown."""
    c = cfg()
    t = c['targets'].get(name or c.get('default'))
    if not t:
        raise RuntimeError(f'unknown target "{name}" (known: {", ".join(c["targets"])})')
    return t


BASE = ['']   # no-session fallback web
_META = weakref.WeakKeyDictionary()   # page -> {qa, acts, tid, cdp}


def meta(page):
    if page not in _META:
        _META[page] = {}
    return _META[page]


def qa_of(page):
    return meta(page).get('qa') or {}


def set_qa(page, qa):
    meta(page)['qa'] = qa


def url(p, base=None):
    return p if re.match(r'^https?:', str(p)) else (BASE[0] if base is None else base) + str(p)


def _page_url(page, p):   # against the tab's own target
    q = qa_of(page)
    return url(p, q['t']['web'] if q else BASE[0])


PROD_BUILD = 'stopped by the kit before it left: this build calls a production address; build or serve it with the target\'s own API address; a host that is not production: fill the empty production repos[].deploys[].health (none: <why> = it has none) and give each production target a full https:// web and api'


def watch(page, api_pattern=None, bo=None, rules=None):
    """Attach response/error/console/dialog listeners to page -> the live log dict; console: error lines, kitCaused = the kit's own
    service-worker block (ep.kit_caused), kept out of failed and jsErrors."""
    net = {'failed': [], 'calls': [], 'jsErrors': 0, 'console': []}

    def on_console(m):
        if m.type == 'error' and len(net['console']) < 100:
            net['console'].append({'type': 'error', 'text': str(m.text)[:400], 'url': page.url, 'kitCaused': ep.kit_caused(m.text, bo)})

    def on_response(r):
        u = r.url
        e = {'status': r.status, 'method': r.request.method, 'url': u}
        if (api_pattern not in u) if api_pattern else r.request.resource_type not in ('xhr', 'fetch'):
            return
        net['calls'].append(e)
        if r.status >= 400:
            try:
                body = r.text()[:600]
            except Exception:
                body = ''
            net['failed'].append({**e, 'body': body})

    def on_error(err):
        if ep.kit_caused(err, bo):
            net['console'].append({'type': 'pageerror', 'text': str(err)[:400], 'url': page.url, 'kitCaused': True})
            return
        net['jsErrors'] += 1
        if net['jsErrors'] <= 50:
            net['failed'].append({'status': 'JS', 'url': page.url, 'body': str(err)[:400]})

    def on_request(r):
        if rules and r.resource_type in ('xhr', 'fetch', 'document') and ptg.net_refused(rules, r.url) and len([f for f in net['failed'] if f['status'] == 'BLOCKED']) < 50:
            net['failed'].append({'status': 'BLOCKED', 'method': r.method, 'url': r.url, 'body': PROD_BUILD})
    page.on('request', on_request)
    page.on('response', on_response)
    page.on('pageerror', on_error)
    page.on('console', on_console)
    page.on('dialog', lambda d: _quiet_call(d.accept))
    return net


def _quiet_call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception:
        return None


def fill(s, user, pw, tenant):
    vals = {'user': user, 'pass': pw, 'tenant': tenant}
    return re.sub(r'\{(user|pass|tenant)\}', lambda m: str(vals[m.group(1)] or ''), str(s))


def nav(page, u, wait_until='domcontentloaded'):
    """Open u -> '' or why it did not load. A page that opened and is never quiet, or was sent on, did load; a download is no failure."""
    opened, on = [], lambda f: f.parent_frame or opened.append(f)
    page.on('framenavigated', on)
    try:
        page.goto(u, wait_until='networkidle' if wait_until == 'networkidle2' else wait_until, timeout=90000)
    except Exception as e:
        why = str(e).split('\n')[0]
        if re.search(r'ERR_ABORTED|NS_BINDING_ABORTED|interrupted by another navigation|Download is starting', why) or 'Timeout' in why and opened:
            return ''
        return why
    finally:
        _quiet_call(page.remove_listener, 'framenavigated', on)
    return ''


def _must_nav(page, u, wait_until='domcontentloaded', login_next=False):
    """nav, raising when u did not load. login_next: an error answer without a body (an empty 401) passes, the login follows."""
    why = nav(page, u, wait_until)
    if why and not (login_next and 'ERR_HTTP_RESPONSE_CODE_FAILURE' in why):
        raise RuntimeError(f'{u} did not load, the page shows {page.url}: {why}')


def login_path(t):
    return t['webLogin'].get('path') or '/login'


def on_login(page, t):
    """Off-host (an IdP) or the login path = a login page."""
    return not page.url.startswith(t['web']) or login_path(t) in page.url


def _cookie(c):
    o = {k: c[k] for k in ('name', 'value', 'domain', 'path', 'expires', 'httpOnly', 'secure') if c.get(k) is not None}
    ss = str(c.get('sameSite') or '').capitalize()
    return {**o, **({'sameSite': ss} if ss in ('Strict', 'Lax', 'None') else {})}


def apply_state(page, st):
    """Restore cookies and localStorage/sessionStorage origins onto page from saved browser state."""
    if st.get('cookies'):
        _quiet_call(page.context.add_cookies, [_cookie(c) for c in st['cookies']])
    for o in st.get('origins') or []:
        nav(page, o['origin'])
        _quiet_call(page.evaluate, """(o) => { for (const { name, value } of o.localStorage || []) localStorage.setItem(name, value)
          for (const [k, v] of Object.entries(o.session || {})) sessionStorage.setItem(k, v) }""", o)


def step(page, s, f):
    """Execute a single declarative login/UI step (goto, fill, click, waitFor, waitUrl) on page."""
    from playwright.sync_api import TimeoutError as PwTimeout
    if s.get('goto'):
        nav(page, _page_url(page, f(s['goto'])), 'networkidle')
    for sel, v0 in (s.get('fill') or {}).items():
        v = f(v0)
        if not v:
            continue
        page.wait_for_selector(sel, timeout=60000)
        _quiet_call(page.click, sel, click_count=3)
        page.locator(sel).first.press_sequentially(v)
    if s.get('click'):
        try:
            with page.expect_navigation(wait_until='networkidle', timeout=90000):
                page.click(s['click'])
        except PwTimeout:
            pass
    if s.get('wait'):
        if isinstance(s['wait'], (int, float)):
            page.wait_for_timeout(s['wait'])
        else:
            page.wait_for_selector(s['wait'], timeout=60000)
    for _ in range(120 if s.get('waitUrl') else 0):
        if re.search(s['waitUrl'], page.url):
            break
        page.wait_for_timeout(500)


HELPERS = {'nav': nav, 'step': step, 'apply_state': apply_state, 'on_login': on_login, 'fill': fill, 'here': osp.dirname(osp.dirname(osp.abspath(__file__)))}


def _session_file(t, tenant, as_):
    return osp.join(kit_path('sessions', create=True), re.sub(r'[^\w.-]', '_', f"{t['web']}-{tenant}-{as_}") + '.json')


def login(page, t, tenant, as_):
    """users, profiles, secret: refs and every webLogin.type: web_login.py."""
    tenant = wl.login(page, t, tenant, as_, HELPERS)
    settle(page)
    if on_login(page, t):
        raise RuntimeError('login failed: ' + text(page)[:300])
    page.evaluate("(m) => localStorage.setItem('qa-session', m)", f'{tenant}/{as_}')
    try:   # share: web storage + cookies (httpOnly sessions); root may redirect to the IdP
        o = page.evaluate("""(origin) => ({ origin, localStorage: Object.entries(localStorage).map(([name, value]) => ({ name, value })),
          session: { ...sessionStorage } })""", t['web'] + login_path(t))
        _save_json(_session_file(t, tenant, as_), {'at': int(time.time() * 1000), 'cookies': page.context.cookies(page.url), 'origins': [o]})
    except Exception:
        pass


def restore_login(page, t, tenant, as_):
    """Reuse a saved login: True if the app accepts it (any age)."""
    f = _session_file(t, tenant, as_)
    if not osp.exists(f):
        return False
    apply_state(page, _read_json(f, {}) or {})
    nav(page, t['web'] + '/')
    page.wait_for_timeout(1500)
    return logged_in(page, t)


# ---- browsers: one shared browser per key, its port and lock
PROTO_MS = 60000
MAX_TABS, TAB_WAIT_MS = 8, 300000   # per shared browser; a 9th caller waits <= 5 min
PORT_SLOTS = 2000


def session_key(target, tenant, as_, net=None):
    """One browser per login; net (targets.browser_net) is in the key: a browser started with other rules is never reused."""
    rules = '|net-' + _paths.fnv(json.dumps(net, sort_keys=True)) if net and net['block'] else ''
    return re.sub(r'[^\w.|-]', '_', f"{target}|{tenant or ''}|{as_}{rules}")


def _key_file(key):
    return key.replace('|', '__')


_THREAD_LOCKS = {}   # POSIX file locks are per process: ui_checks' parallel threads also take this one


def with_lock(name, fn, wait_ms=240000):
    """fn() under locks.locked(<sessions>/<name>) (the OS frees a dead holder's); RuntimeError when not taken within wait_ms."""
    tl, st = _THREAD_LOCKS.setdefault(name, threading.Lock()), contextlib.ExitStack()
    try:
        if not tl.acquire(timeout=wait_ms / 1000):
            raise TimeoutError
        st.callback(tl.release)
        st.enter_context(locks.locked(osp.join(kit_path('sessions', create=True), name), stale=max(wait_ms / 1000 - 10, 1)))
    except TimeoutError:
        st.close()
        raise RuntimeError(f'lock {name} held for {round(wait_ms / 1000)} s') from None
    with st:
        return fn()


def session_port(key):
    """The key's port: stable hash, collision-checked in the durable registry."""
    base = int(os.environ.get('KIT_BROWSER_PORT_BASE') or (cfg().get('browser') or {}).get('portBase') or DEFAULTS['portBase'])

    def pick():
        f = kit_path('browser-ports', create=True)
        reg = _read_json(f, {}) or {}
        if reg.get(key):
            return reg[key]
        used, h = set(reg.values()), int(_paths.fnv(key), 16) % PORT_SLOTS
        port = next((base + (h + i) % PORT_SLOTS for i in range(PORT_SLOTS) if base + (h + i) % PORT_SLOTS not in used), 0)
        if not port:
            raise RuntimeError(f'sessionPort: no free port slot left ({f})')
        reg[key] = port
        _save_json(f, reg)
        return port
    return with_lock('ports', pick)


def _forget_login(page, t, tenant, as_):
    """The stored login goes (its tokens or, without tokenKeys, the cookies and all web storage, and the saved session): the app accepts it no more."""
    _quiet_call(os.remove, _session_file(t, tenant, as_))
    keys = t['webLogin'].get('tokenKeys')
    if keys:
        page.evaluate('(ks) => ks.forEach((k) => { localStorage.removeItem(k); sessionStorage.removeItem(k) })', keys)
    else:
        page.context.clear_cookies()
        page.evaluate('() => { localStorage.clear(); sessionStorage.clear() }')


def logged_in(page, t):
    if on_login(page, t):
        return False
    return not (t['webLogin'].get('tokenKeys') or []) or bool(_quiet_call(token, page, t))


def ensure_login(page, t, tenant, as_, key, again=False):
    """Log in only if needed (rechecked under the lock). again: the app answered 401, so its stored login is no proof."""
    now = lambda: int(time.time() * 1000)
    if not again and logged_in(page, t):
        meta(page).setdefault('loginAt', now())
        return

    def go_in():
        nav(page, t['web'] + '/')
        page.wait_for_timeout(1500)   # the auth guard redirects
        if again:
            at = (_read_json(_session_file(t, tenant, as_), {}) or {}).get('at') or 0
            if at > max(meta(page).get('loginAt') or 0, now() - 600000) and _quiet_call(restore_login, page, t, tenant, as_):   # param-ok: 10 min; another tab logged in since
                return
            if not on_login(page, t):
                _forget_login(page, t, tenant, as_)
                nav(page, t['web'] + '/')
                page.wait_for_timeout(1500)
        if not again and logged_in(page, t):   # again: a public start page looks logged in without a cookie
            return
        if again or not _quiet_call(restore_login, page, t, tenant, as_):
            login(page, t, tenant, as_)
            if again and not logged_in(page, t):   # an app that trusts another stored key never showed its login page
                raise RuntimeError(f'relogin: {page.url} shows no login page and has no new token (webLogin.tokenKeys): nobody is logged in')
    with_lock(f'login-{_key_file(key)}', go_in, wait_ms=120000)
    meta(page)['loginAt'] = now()


# ---- tabs: a tab per caller, holders, sweeps; registry <sessions>/tabs-<key>.json { tabId: { agent, pid, at } }
def _tabs_file(key):
    return osp.join(kit_path('sessions', create=True), f'tabs-{_key_file(key)}.json')


def _save_json(f, o):
    write_atomic(f, json.dumps(o, separators=(',', ':'), ensure_ascii=False))


def _lease_log(event, key, h, reason=None):
    """Lease log (_kit.leases.write_lease_log); never fails a tab."""
    try:
        since = dt.datetime.fromtimestamp(h['at'] / 1000, dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        row = {'at': _paths.kit_stamp(), 'script': 'browser.py', 'event': event, 'kind': 'tab', 'name': key, 'agent': h.get('agent'), 'since': since,
               **({'reason': reason} if reason else {})}
        with open(kit_path('leases', create=True), 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(row, separators=(',', ':'), ensure_ascii=False) + '\n')
    except Exception:
        pass


def _alive(pid):
    import psutil
    return psutil.pid_exists(int(pid))


def _left_board(agent):
    """All its board entries say left."""
    d = kit_path('board')
    es = [e for e in (_read_json(osp.join(d, f)) for f in (os.listdir(d) if osp.isdir(d) else []) if f.endswith('.json')) if e and e.get('agent') == agent]
    return bool(es) and all(e.get('status') == 'left' for e in es)


def _cdp(page):
    """The tab's own CDP session, kept (its overrides last while it lives); None off Chromium."""
    m = meta(page)
    if 'cdp' not in m:
        m['cdp'] = _quiet_call(page.context.new_cdp_session, page)
    return m['cdp']


def tab_id(page):
    """Return and cache the CDP targetId for page."""
    m = meta(page)
    if not m.get('tid'):
        c = page.context.new_cdp_session(page)
        try:
            m['tid'] = c.send('Target.getTargetInfo')['targetInfo']['targetId']
        finally:
            _quiet_call(c.detach)
    return m['tid']


def _pages(browser):
    return [p for c in browser.contexts for p in c.pages]


def sweep(browser, key, agent=''):
    """Close tabs idle past idle.graceMinutes (tabs lock); unregistered: from first sight; agent: its tabs go now (bossy release)."""
    from _kit import params
    grace = 60000 * (params.num('idle.graceMinutes') or float((params.spec('idle.graceMinutes') or {}).get('default') or 0))   # a 0 / typo pin never closes live tabs
    f = _tabs_file(key)
    reg, keep, now = _read_json(f, {}) or {}, {'_key': key}, int(time.time() * 1000)   # _key: file names lose '__' vs '|'
    live = closed = 0
    for p in _pages(browser):
        tid = _quiet_call(tab_id, p) or ''
        h = reg.get(tid)
        if not h and p.url == 'about:blank':
            continue
        mine = bool(agent and h and h.get('agent') == agent)
        dead = bool(h and h.get('pid') and not _alive(h['pid']))   # a crashed caller: its tab goes now
        if h and not mine and not (dead or (h.get('agent') and _left_board(h['agent']))):
            h['seen'] = now   # live holder
        since = (h.get('seen') or h.get('at')) if h else reg.get(f'?{tid}', now)
        if mine or dead or now - since > grace:
            _quiet_call(p.close)
            closed += 1
            if h:
                _lease_log('release' if mine else 'reclaim', key, h, os.environ.get('KIT_LEASE_REASON') if mine else f'reclaim: no live holder for {grace / 60000:g} min')
            continue
        live += 1
        keep[tid if h else f'?{tid}'] = h or reg.get(f'?{tid}') or now
    if not live:
        keep['_idle'] = reg.get('_idle') or now   # supervise closes it after idle.graceMinutes
    _save_json(f, keep)
    return {'live': live, 'closed': closed}


def mark_page(page):
    """The kit's test mark on a Chrome tab's User-Agent (kit_config.test_mark)."""
    from crafty import kit_config as kc
    m = kc.test_mark(kit_config())
    c = m and _cdp(page)
    if c:
        _quiet_call(c.send, 'Emulation.setUserAgentOverride', {'userAgent': page.evaluate('() => navigator.userAgent') + m['ua']})


def own_window_page(browser, ctx):
    """A page in its own window of a Chrome reached over CDP (ctx: its default context): Chrome draws a window's back tab only now
    and then, so two agents' scrolling and shots took 15 s, not 3.3 s (measured 2026-12-28), and a watcher (bossy/lib/screens.py)
    would have changed the speed. Found by its id: another client's new page can come first."""
    c = browser.new_browser_cdp_session()
    try:
        tid, end = c.send('Target.createTarget', {'url': 'about:blank', 'newWindow': True})['targetId'], time.time() + 10
        while time.time() < end:   # flow: bounded, 10 s
            for p in reversed(ctx.pages):
                if _quiet_call(tab_id, p) == tid:
                    meta(p)['own'] = True
                    return p
            c.send('Target.getTargets')   # a round trip: the new page's event is handled
            time.sleep(0.02)
        _quiet_call(c.send, 'Target.closeTarget', {'targetId': tid})
    finally:
        _quiet_call(c.detach)
    return ctx.new_page()


def open_tab(browser, key, agent=None, wait_ms=TAB_WAIT_MS, ctx=None, own_window=False):
    """A free tab slot: count + open + register under one lock; waits <= wait_ms. own_window: own_window_page (Chrome over CDP only)."""
    agent = agent or os_.agent_id(f'pid-{os.getpid()}')
    ctx = ctx or (browser.contexts[0] if browser.contexts else browser.new_context())
    end = time.time() + wait_ms / 1000

    def take():
        if sweep(browser, key)['live'] >= MAX_TABS:
            return None
        new = lambda: own_window_page(browser, ctx) if own_window else ctx.new_page()
        try:
            p = new()
        except Exception:   # a new tab can die at its start: once more
            time.sleep(1)
            p = new()
        f = _tabs_file(key)
        reg = _read_json(f, {}) or {}
        reg[tab_id(p)] = {'agent': agent, 'pid': os.getpid(), 'at': int(time.time() * 1000)}
        reg['_key'] = key
        reg.pop('_idle', None)
        _lease_log('acquire', key, {'agent': agent, 'at': int((end - wait_ms / 1000) * 1000)})
        _save_json(f, reg)
        return p
    while True:
        page = with_lock(f'tabs-{_key_file(key)}', take)
        if page:
            mark_page(page)
            return page
        if time.time() > end:
            raise RuntimeError(f'session: all {MAX_TABS} tabs of {key} stayed busy for {round(wait_ms / 1000)} s (holders: {_tabs_file(key)}); free one with s.done() or retry later')
        time.sleep(1)


def close_tab(page, key):
    """Close page and unregister its tab slot under the session tabs lock."""
    tid = _quiet_call(tab_id, page) or ''
    _quiet_call(page.close)

    def drop():
        f = _tabs_file(key)
        reg = _read_json(f, {}) or {}
        if reg.get(tid):
            _lease_log('release', key, reg[tid])
        reg.pop(tid, None)
        _save_json(f, reg)
    _quiet_call(with_lock, f'tabs-{_key_file(key)}', drop)


def _cdp_connect(port):
    return ep.playwright().chromium.connect_over_cdp(f'http://127.0.0.1:{port}', timeout=PROTO_MS)


def sweep_all(agent=''):
    """Orphan tabs (supervise -AutoFix) or all agent's (bossy release); a failed connect: kept."""
    d, ports = kit_path('sessions', create=True), _read_json(kit_path('browser-ports'), {}) or {}
    closed = 0
    for f in [x for x in os.listdir(d) if re.match(r'^tabs-.*\.json$', x)]:
        key = (_read_json(osp.join(d, f), {}) or {}).get('_key') or f[5:-5].replace('__', '|')
        if not ports.get(key):
            _quiet_call(os.remove, osp.join(d, f))
            continue
        b = _quiet_call(_cdp_connect, ports[key])
        if not b:
            continue
        try:
            closed += with_lock(f'tabs-{_key_file(key)}', lambda: sweep(b, key, agent))['closed']
        finally:
            _quiet_call(b.close)   # over CDP: a disconnect, the browser stays
    return closed


_OPEN = set()


def _run_open():
    for d in list(_OPEN):
        _quiet_call(d)


atexit.register(_run_open)


def release_on_exit(done):
    """Crash, signal or a script that ends without s.done(): its tabs close too -> the unhook."""
    if threading.current_thread() is threading.main_thread() and not _MEMO.get('sig'):
        import signal
        _MEMO['sig'] = True
        for n in ('SIGTERM', 'SIGBREAK'):
            sig = getattr(signal, n, None)
            if sig and signal.getsignal(sig) in (signal.SIG_DFL, None):
                signal.signal(sig, lambda *_: sys.exit(130))
    _OPEN.add(done)
    return lambda: _OPEN.discard(done)


def relogin(s):
    """After a 401: a new login, also when the stored one still looks fine."""
    ensure_login(s.page, s.target, s.tenant, s.as_, s.key, again=True)


# ---- session: your logged-in tab
def default_user(t, name=''):
    """Resolve default login alias for target t (defaultUser config or single non-seat user)."""
    us = [n for n in (t.get('users') or {}) if not ((t.get('created') or {}).get(n) or {}).get('seat')]
    d = t.get('defaultUser') or (kit_config().get('api') or {}).get('defaultUser') or (us[0] if len(us) == 1 else '')
    if d or not us:
        return d or ''
    raise RuntimeError(f'target {name}: several users: as_= or defaultUser')


def tenant_of(t, as_, tenant=None):
    """created, userAuth: a login's own tenant."""
    for v in (tenant, ((t.get('userAuth') or {}).get(as_) or {}).get('tenant'), ((t.get('created') or {}).get(as_) or {}).get('tenant'), t.get('defaultTenant')):
        if v is not None:
            return v
    return ''


class Session:
    """A logged-in tab: browser, page, net, target, tenant, as_, key, port, engine, done(), connect() (a new connection, a thread's)."""
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _chrome_browser(key, port, view, bo, net=None):
    try:
        return _cdp_connect(port)
    except Exception:
        pass

    def start():   # one spawn per port
        b = _quiet_call(_cdp_connect, port)
        if b:
            return b
        d = ep.quiet_profile(osp.join(kit_path('chrome-profiles'), _key_file(key)), bo)
        ep.spawn_hidden(CHROME, ['--headless=new', f'--remote-debugging-port={port}', f'--user-data-dir={d}', f"--window-size={view['width']},{view['height']}",
                                 f"--lang={bo['lang']}", *QUIET_ARGS, *ep.net_args(net), *([] if bo.get('diskCache') else ['--disk-cache-size=1']), 'about:blank'])
        for _ in range(40):
            time.sleep(0.5)
            b = _quiet_call(_cdp_connect, port)
            if b:
                return b
        raise RuntimeError(f'could not start Chrome on port {port}')
    return with_lock(f'chrome-{_key_file(key)}', start)


def _own_tab(key, port, view, bo, rules, agent, origin):
    """(browser, context, page): the run's own tab. A tab that dies at its start (0xC0000022) takes Playwright's driver with it: a new driver, once."""
    for last in (False, True):
        try:
            browser = _chrome_browser(key, port, view, bo, rules)
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            _quiet_call(ctx.grant_permissions, ['notifications', 'geolocation', 'clipboard-read', 'clipboard-write'], origin=origin)   # a prompt eats header clicks
            return browser, ctx, open_tab(browser, key, agent=agent, ctx=ctx, own_window=True)
        except Exception as e:
            if last or 'Connection closed' not in str(e):
                raise
            ep.restart()


def session(target=None, tenant=None, as_=None, path=None):
    """Open or reuse a logged-in Playwright browser Session for target/tenant/user and navigate to path."""
    pin = [x for x in re.split(r'[,\s]+', os.environ.get('KIT_QA_TARGETS') or '') if x]
    tn = target or cfg().get('default')
    if pin and tn not in pin:
        raise RuntimeError(f"target '{tn}' is not this QA run's target ({', '.join(pin)})")
    t0 = ptg.resolve_target(cfg()['targets'], tn) or target_of(tn)
    as_ = as_ or default_user(t0, tn)
    tenant = tenant_of(t0, as_, tenant)
    t = {**t0, 'web': fill(t0.get('web') or '', '', '', tenant), 'api': fill(t0.get('api') or '', '', '', tenant), 'webLogin': wl.web_login_of(t0, as_)}
    bo = browser_opts(t0)
    eng = os.environ.get('KIT_BROWSER_ENGINE') or bo['engine']
    rules = ptg.browser_net(t, {**cfg()['targets'], tn: t})   # before any browser: no rules, no session
    key, view = session_key(tn, tenant, as_, rules), {'width': int(bo['width']), 'height': int(bo['height'])}
    BASE[0] = t['web']
    agent_id = os_.agent_id(f'pid-{os.getpid()}')
    busy = '' if agent_id.startswith('pid-') else osp.join(kit_path('agents'), agent_id, f'busy-{os.getpid()}.json')
    eg = ep.engine(eng)
    port = session_port(key)
    served = callable(eg['reuse'])
    if served:
        sd = kit_path('sessions', create=True)
        browser, page = eg['reuse'](eng, bo, view, QUIET_ARGS, port, sd, rules)

        def connect():
            with open(osp.join(sd, f'pw-{port}.token'), encoding='utf-8') as h:
                return ep.pw_type(eng).connect(f'ws://127.0.0.1:{port}/{h.read().strip()}')
    else:
        if not CHROME:
            raise RuntimeError('no Chrome/Edge found; set CHROME_PATH')
        browser, ctx0, page = _own_tab(key, port, view, bo, rules, agent_id, t['web'])
        page.set_viewport_size(view)
        ep.block_service_workers(ctx0, bo)   # the context: a popup or a second tab of the run registers none either (61 MB a profile, 2026-12-07)
        if bo.get('timezone') and _cdp(page):
            _quiet_call(_cdp(page).send, 'Emulation.setTimezoneOverride', {'timezoneId': bo['timezone']})

        def connect():
            return _cdp_connect(port)

    def done():
        _OPEN.discard(done)
        if busy:
            _quiet_call(os.remove, busy)
        if not served:
            close_tab(page, key)
        _quiet_call(browser.close)   # served: our contexts go; CDP: a disconnect, Chrome stays
    release_on_exit(done)
    if busy:   # _kit.leases.agent_busy: env leases stay while it lives, gone with done()
        try:
            import psutil
            os.makedirs(osp.dirname(busy), exist_ok=True)
            st = dt.datetime.fromtimestamp(psutil.Process().create_time(), dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
            with open(busy, 'w', encoding='utf-8') as h:
                json.dump({'pid': os.getpid(), 'start': st}, h)
        except Exception:
            pass
    set_qa(page, {'t': t, 'tenant': tenant, 'as': as_, 'key': key, 'agent': agent_id})
    page.set_default_timeout(20000)
    page.set_default_navigation_timeout(90000)
    net = watch(page, t.get('apiPattern'), bo, rules)
    p0 = url(path, t['web']) if path else t['web'] + '/'   # path: one app load, not root + go
    if t.get('webLogin') or path:
        try:
            _must_nav(page, p0, login_next=bool(t.get('webLogin')))
            u0 = page.url
            if t.get('webLogin'):
                ensure_login(page, t, tenant, as_, key)
            if path and page.url != u0:
                _must_nav(page, p0)
            if path:
                settle(page)
        except BaseException as e:
            done()
            hit = next((f['url'] for f in net['failed'] if f['status'] == 'BLOCKED'), '')
            if hit and isinstance(e, Exception):
                raise RuntimeError(f'{hit}: {PROD_BUILD}') from e
            raise
    return Session(browser=browser, page=page, net=net, target=t, tenant=tenant, as_=as_, key=key, port=port, engine=eng, done=done, connect=connect)


def kill_session(port):
    """A login's browser closed: a Playwright server exits within 5 s once its .used file is gone; a Chrome over CDP Browser.close."""
    _quiet_call(os.remove, osp.join(kit_path('sessions'), f'pw-{port}.used'))
    b = _quiet_call(_cdp_connect, port)
    if b:
        _quiet_call(lambda: b.new_browser_cdp_session().send('Browser.close'))
        _quiet_call(b.close)


# ---- actions: settle, go, clicks, inputs
def settle(page, ms=1200):
    """Quiet XHR <= 8 s (polling pages never idle), not past 100 JS errors, then the DOM quiet."""
    errs = [0]

    def on_err(_):
        errs[0] += 1
    page.on('pageerror', on_err)
    try:
        page.wait_for_load_state('networkidle', timeout=8000)
    except Exception:
        pass
    finally:
        _quiet_call(page.remove_listener, 'pageerror', on_err)
    if errs[0] > 100:
        print(f'[browser] settle: {errs[0]} page errors, stopped waiting', file=sys.stderr)
        return
    ui.quiet(page, ms)


def go(page, path):
    """Navigate page to path, re-authenticating once if redirected to the login screen, and settle."""
    q, u = qa_of(page), _page_url(page, path)
    act(page, 'navigate', u)
    _must_nav(page, u, 'networkidle')
    if q and q['t'].get('webLogin') and u.startswith(q['t']['web']) and on_login(page, q['t']) and login_path(q['t']) not in str(path):
        ensure_login(page, q['t'], q['tenant'], q['as'], q['key'])   # expired: once, then retry
        _must_nav(page, u, 'networkidle')
    settle(page)


def text(page, selector='body'):
    return _quiet_call(page.eval_on_selector, selector, 'el => el.innerText') or ''


CLICK_JS = """({ label, nth, within, exact, ms }) => {
  const end = performance.now() + ms, root = document.querySelector(within) || document.body
  const vis = (el) => { const r = el.getBoundingClientRect(), s = getComputedStyle(el); return r.width && r.height && s.visibility !== 'hidden' && s.display !== 'none' }
  const at = (el, a) => el.getAttribute(a), all = []
  for (const el of root.querySelectorAll('*')) { if (performance.now() > end) return { timeout: true }; if (vis(el)) all.push(el) }
  const own = (el) => (el.innerText || at(el, 'title') || at(el, 'aria-label') || at(el, 'placeholder') || '').replace(/\\s+/g, ' ').trim()
  let hits = all.filter((el) => own(el) === label)
  if (!hits.length && !exact) hits = all.filter((el) => own(el).includes(label))
  hits = hits.filter((el) => !hits.some((o) => o !== el && el.contains(o)))
  const el = hits[nth]
  if (!el) return null
  el.scrollIntoView({ block: 'center' }); const r = el.getBoundingClientRect()
  return { x: r.x + r.width / 2, y: r.y + r.height / 2, n: hits.length }
}"""


def _mid(b):
    return {'x': b['x'] + b['width'] / 2, 'y': b['y'] + b['height'] / 2}


def click_text(page, label, nth=0, within='body', exact=False, right=False):
    """Real click on the innermost visible text / title / aria-label match (exact, then contains)."""
    box = page.evaluate(CLICK_JS, {'label': label, 'nth': nth, 'within': within, 'exact': exact, 'ms': 15000})
    if box and box.get('timeout'):   # DOM walk > 15 s: a text query + bounding box
        box = None
        hs = _quiet_call(page.query_selector_all, f'{within} >> text={label}') or []
        el = hs[nth] if nth < len(hs) else None
        if el:
            _quiet_call(el.scroll_into_view_if_needed, timeout=5000)
            b = _quiet_call(el.bounding_box)
            if b:
                box = {**_mid(b), 'n': len(hs), 'fallback': True}
    if not box:
        raise RuntimeError(f'clickText: "{label}" not found')
    act(page, 'click', label, {'x': box['x'] - 1, 'y': box['y'] - 1, 'width': 2, 'height': 2})
    page.mouse.click(box['x'], box['y'], button='right' if right else 'left')
    settle(page, 700)
    return box


def act(page, action, target, b=None, txt=''):
    """Action log {at, action, target, box}: anchors record()'s keyframes."""
    row = {'at': int(time.time() * 1000), 'action': action, 'target': str(target)}
    if b:
        row['box'] = [round(b[k]) for k in ('x', 'y', 'width', 'height')]
    if txt:
        row['text'] = str(txt)[:120]
    meta(page).setdefault('acts', []).append(row)


def pick(page, selector, nth=0, what='element'):
    """The nth match, scrolled in, with its box -> (element, box)."""
    page.wait_for_selector(selector, state='visible', timeout=20000)
    els = page.query_selector_all(selector)
    if nth >= len(els):
        raise RuntimeError(f'{what}: "{selector}" has {len(els)} match(es), no index {nth}')
    el = els[nth]
    el.scroll_into_view_if_needed()
    b = el.bounding_box()
    if not b:
        raise RuntimeError(f'{what}: "{selector}" [{nth}] has no box (hidden or detached)')
    return el, b


def click_sel(page, selector, right=False, nth=0):
    """Click (or right-click) the nth visible match for selector and record the action."""
    _, b = pick(page, selector, nth, 'clickSel')
    m = _mid(b)
    act(page, 'click', selector, b)
    page.mouse.click(m['x'], m['y'], button='right' if right else 'left')
    settle(page, 700)


def hover_sel(page, selector, nth=0):
    """Pointer in from outside, in steps: mouseenter fires."""
    _, b = pick(page, selector, nth, 'hoverSel')
    act(page, 'hover', selector, b)
    page.mouse.move(b['x'] - 40, b['y'] - 40)
    m = _mid(b)
    page.mouse.move(m['x'], m['y'], steps=12)
    page.wait_for_timeout(900)


def set_input(page, selector, value, nth=0, enter=True):
    """Replace an input's value (date pickers too): select all, type, Enter."""
    el, b = pick(page, selector, nth, 'setInput')
    hide = el.evaluate("(e) => e.type === 'password' || /password|one-time-code/.test(e.autocomplete || '')")
    act(page, 'type', selector, b, '[hidden]' if hide else value)   # the events file goes up as evidence
    el.click(click_count=3)
    mod = 'Meta' if sys.platform == 'darwin' else 'Control'   # Cmd+A on macOS
    page.keyboard.press(f'{mod}+KeyA')
    page.keyboard.press('Backspace')
    el.type(str(value), delay=20)
    if enter:
        page.keyboard.press('Enter')
    settle(page, 500)
    return page.evaluate('(e) => e.value', el)


# ---- ui checks: ui_checks.py (qa.matrix, layout, contrast, waits, views)
def matrix(s, fn, matrix=None, **o):
    m = matrix if matrix is not None else (kit_config().get('qa') or {}).get('matrix') or {}
    return ui.matrix(s, fn, m, **o)


layout_issues, contrast, hit_test, quiet, wait_for = ui.layout_issues, ui.contrast, ui.hit_test, ui.quiet, ui.wait_for


def tester_screen(s, fn, mobile=False):
    return ui.tester_screen(s, fn, mobile=mobile)


def sheet(s, files, out, **o):
    return ui.sheet(s, files, out, **o)


# ---- evidence: marks, network logs, screenshots, recordings, token
EVIDENCE_NAME = re.compile(report.EVIDENCE_NAME, re.I)   # one literal: report.py


def check_name(file):
    """The evidence path, absolute, its folder made; never inside the kit outside the runtime."""
    if not EVIDENCE_NAME.match(osp.basename(file)):
        print(f'[evidence] "{osp.basename(file)}" is not <CODE>-<check>_<nn>_<what>.<ext> (F2-T4_01_order-saved.jpeg)', file=sys.stderr)
    ab = osp.abspath(file)

    def out(b):
        try:
            r = osp.relpath(ab, b)
        except ValueError:
            return True
        return bool(re.match(r'^(\.\.|[\\/]|\w:)', r))
    if not out(KIT) and out(runtime_dir()):
        raise RuntimeError(f'[evidence] {ab} is inside the kit: use <outDir>/shots')
    os.makedirs(osp.dirname(ab), exist_ok=True)
    return ab


def mark(page, selector, nth=None):
    """Red outline until the next shot / unmark()."""
    page.evaluate("""({ selector, nth }) => [...document.querySelectorAll(selector)].forEach((el, i) => {
      if (nth === null || i === nth) { el.dataset.qaMark = el.style.outline || ' '; el.style.outline = '3px solid #e11d48'; el.style.outlineOffset = '2px' } })""",
                  {'selector': selector, 'nth': nth})


def unmark(page):
    _quiet_call(page.evaluate, """() => document.querySelectorAll('[data-qa-mark]').forEach((el) => { el.style.outline = el.dataset.qaMark.trim();
      el.style.outlineOffset = ''; delete el.dataset.qaMark })""")


def save_net(s, file, calls=None, meta_=None):
    """Write network failure/call evidence JSON for session s to a validated evidence path."""
    file = check_name(file)
    m = re.match(r'^([A-Za-z0-9]+)-([A-Za-z]*\d+)', osp.basename(file))
    body = {'meta': {'code': m.group(1) if m else '', 'check': m.group(2) if m else '', 'target': s.target['web'], 'at': _paths.kit_stamp(), 'tool': 'browser.py', **(meta_ or {})},
            'calls': [{'request': {'method': c.get('method') or '', 'url': c.get('url')}, 'response': {'status': c.get('status'), 'body': c.get('body') or ''}}
                      for c in (calls if calls is not None else s.net['failed'])]}
    with open(file, 'w', encoding='utf-8') as h:
        json.dump(log.redact(body), h, indent=2, ensure_ascii=False)
    return file


def shot(page, file, full=False, selector=None):
    """Capture a viewport, full-page, or element screenshot to file and clear transient UI marks."""
    file = check_name(file)
    png = file.lower().endswith('.png')
    opts = {'path': file, 'type': 'png' if png else 'jpeg', **({} if png else {'quality': 80})}
    try:
        if selector:
            el = page.query_selector(selector)
            if not el:
                raise RuntimeError(f'shot: "{selector}" not found on {page.url}: no picture taken')
            el.screenshot(**opts)
            return file
        page.screenshot(full_page=full, **opts)
        if not full:
            ui.view_copy(page, file, (cfg().get('browser') or {}).get('viewScale', DEFAULTS['viewScale']))
    finally:
        unmark(page)
    return file


def record(s, file):
    """Screen recording (.mp4 / .webm; ffmpeg; Chromium engines: CDP screencast) + <file>.events.json -> stop() ends both."""
    file = check_name(file)
    acts = meta(s.page).setdefault('acts', [])
    frm, start = len(acts), int(time.time() * 1000)
    ff = shutil.which('ffmpeg')
    if not ff:
        raise RuntimeError('record: ffmpeg is not on PATH')
    cdp = _quiet_call(s.page.context.new_cdp_session, s.page)
    if not cdp:
        raise RuntimeError(f'record: needs a Chromium engine (chrome | chromium), not {s.engine}')
    d = osp.join(kit_path('tmp', create=True), f'rec-{os.getpid()}-{start}')
    os.makedirs(d, exist_ok=True)
    frames = []

    def on_frame(e):
        f = osp.join(d, f'{len(frames):06d}.jpg')
        with open(f, 'wb') as h:
            h.write(base64.b64decode(e['data']))
        frames.append((f, float((e.get('metadata') or {}).get('timestamp') or time.time())))
        _quiet_call(cdp.send, 'Page.screencastFrameAck', {'sessionId': e['sessionId']})
    cdp.on('Page.screencastFrame', on_frame)
    cdp.send('Page.startScreencast', {'format': 'jpeg', 'quality': 80})

    def stop():
        end = time.time()   # the screencast sends a frame per change: the last one stood until now
        _quiet_call(cdp.send, 'Page.stopScreencast')
        _quiet_call(cdp.detach)
        if not frames:
            shutil.rmtree(d, ignore_errors=True)
            raise RuntimeError(f'record: no picture came, no video made: {file}')
        if frames:
            lst = osp.join(d, 'frames.txt')
            with open(lst, 'w', encoding='utf-8') as h:
                for i, (f, ts) in enumerate(frames):
                    nxt = frames[i + 1][1] if i + 1 < len(frames) else max(end, ts + 0.04)
                    h.write(f"file '{f.replace(chr(92), '/')}'\nduration {max(0.01, nxt - ts):.3f}\n")
                h.write(f"file '{frames[-1][0].replace(chr(92), '/')}'\n")
            codec = ['-c:v', 'libvpx-vp9'] if file.lower().endswith('.webm') else ['-c:v', 'libx264', '-pix_fmt', 'yuv420p']
            try:
                subprocess.run([ff, '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', lst, '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', *codec, file],
                               check=True, capture_output=True, timeout=600)
            except (subprocess.SubprocessError, OSError) as e:
                raise RuntimeError(f"record: ffmpeg made no {file} ({(getattr(e, 'stderr', None) or b'').decode('utf-8', 'replace').strip()[-200:] or e}); its frames: {lst}") from e
        shutil.rmtree(d, ignore_errors=True)
        v = s.page.viewport_size or {}
        with open(file + '.events.json', 'w', encoding='utf-8') as h:
            json.dump({'source': 'pokey', 'start': start, **({'size': [v['width'], v['height']]} if v.get('width') else {}), 'events': log.redact(acts[frm:])}, h, indent=1)
        return file
    return stop


def token(page, t=None):
    """The UI session's token (target tokenKeys)."""
    keys = ((t or {}).get('webLogin') or {}).get('tokenKeys') or [k for x in cfg()['targets'].values() for k in ((x.get('webLogin') or {}).get('tokenKeys') or [])]
    return page.evaluate("""(keys) => { for (const k of keys) { const v = sessionStorage.getItem(k) || localStorage.getItem(k); if (v) return v } return null }""", keys)


# ---- cli: the sweeps supervise and bossy release run
def main(argv):
    """CLI entry point for browser.py (sweep [<agent>] | kill <port> | --help)."""
    if not argv or argv[0] in ('--help', '-?', '-h'):
        print(__doc__)
        return 0 if argv else 2
    if argv[0] == 'sweep' and len(argv) <= 2:
        print(sweep_all(argv[1] if len(argv) > 1 else ''))
        return 0
    if argv[0] == 'kill' and len(argv) == 2 and argv[1].isdigit():
        kill_session(int(argv[1]))
        return 0
    print('usage: browser.py sweep [<agent>] | kill <port> | --help', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
