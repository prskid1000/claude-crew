"""engine_playwright.py: browser engines for pokey/lib/browser.py (port of lib/engine_playwright.py). Usage: through browser.py;
the server mode only by pw_served: python -X utf8 <kit>/kitlib/pokey/lib/engine_playwright.py serve <engine> <port> <used> <args json>.
browser-engines: browser.engine chrome (a CDP Chrome per login, browser.py) | chromium | firefox | webkit (Playwright for Python; a
browser server per login reused across calls: `playwright launch-server`, exits after KIT_PW_IDLE_MS (30 min) without a client
touching <used>, within 5 s once <used> is gone). quiet_profile: the Local State every kit Chrome profile starts with; no caching
service worker unless browser.diskCache; spawn_hidden: a background process with no console window. Headless always.
Exit codes: none (a module) · serve: 0 idle end · 1 the port is taken or the browser did not start (<used>.err names the fix).
Sections: L19-37 profile · L40-139 engine · L142-277 server"""
import json, os, os.path as osp, secrets, socket, subprocess, sys, time

SKILLS = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
if SKILLS not in sys.path:
    sys.path.insert(0, SKILLS)
KIT = osp.dirname(SKILLS)
from _kit import adapters, proc   # noqa: E402  (spawn_hidden; its import hides every child's window)
from _kit.jsonio import read_json   # noqa: E402


# ---- profile: the quiet Chrome Local State
def quiet_profile(d, bo=None):
    """Chrome fetches prediction models despite the quiet flags; the Local State pref of policy ComponentUpdatesEnabled stops it (no
    admin); bo given without browser.diskCache: the service-worker cache (~60 MB an app) is dropped, logins stay."""
    seed = read_json(osp.join(SKILLS, 'crafty', 'vocab.json'), {}).get('chromeLocalState') or {}
    if bo is not None and not bo.get('diskCache'):
        import shutil
        for n in ('Service Worker', 'CacheStorage'):
            shutil.rmtree(osp.join(d, 'Default', n), ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    f = osp.join(d, 'Local State')
    st = read_json(f, {})
    was = json.dumps(st, sort_keys=True)
    for k, v in seed.items():
        st[k] = {**(st.get(k) or {}), **v}
    if json.dumps(st, sort_keys=True) != was:
        with open(f, 'w', encoding='utf-8') as h:
            json.dump(st, h, separators=(',', ':'))
    return d


# ---- engine: Playwright for Python, one sync driver per thread
_PW = {}


def playwright():
    """This thread's started sync Playwright (a matrix worker thread gets its own)."""
    import threading
    tid = threading.get_ident()
    if tid not in _PW:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise RuntimeError('browser engine: Playwright for Python is missing: pip install playwright, then python -m playwright install chromium') from e
        _PW[tid] = sync_playwright().start()
    return _PW[tid]


def restart():
    """Drop this thread's driver (it ended): the next playwright() starts a new one."""
    import threading
    pw = _PW.pop(threading.get_ident(), None)
    try:
        pw and pw.stop()
    except Exception:   # its connection is gone already
        pass


def pw_type(eng):
    """Resolve Playwright BrowserType attribute for engine eng (chromium, firefox, or webkit)."""
    bt = getattr(playwright(), eng, None)
    if bt is None:
        raise RuntimeError(f'browser.engine {eng}: unknown to Playwright (chromium | firefox | webkit)')
    return bt


NO_CACHE_SW = """(() => { try { const sw = navigator.serviceWorker, reg = sw.register.bind(sw); sw.register = (u, o) => /ngsw-worker/.test(String(u))
  ? Promise.reject(new DOMException('caching service worker is off in kit browsers', 'SecurityError')) : reg(u, o) } catch {} })()"""
KIT_CAUSED = r'\bNG0?5604\b|caching service worker is off in kit browsers'   # Angular's log of that refusal (a fresh browser registers it fine)


def kit_caused(text, bo):
    """A console or page error the kit's own service-worker block causes (NO_CACHE_SW on: no browser.diskCache) -> True; never a FAIL."""
    import re
    return not (bo or {}).get('diskCache') and bool(re.search(KIT_CAUSED, str(text or '')))


def block_service_workers(page_or_ctx, bo):
    """No Angular caching worker (its CacheStorage is the profile's biggest write) unless browser.diskCache; other workers register."""
    if not bo.get('diskCache'):
        try:
            page_or_ctx.add_init_script(NO_CACHE_SW)
        except Exception:
            pass


def net_args(net, eng='chromium'):
    """Chrome / Chromium flags of targets.browser_net: a refused host has no address in that browser, for any page, frame, worker, redirect or
    socket. firefox and webkit have no such flag, and a route sees neither a redirect's next hop nor a worker: refused."""
    if not net or not net['block']:
        return []
    if eng not in ('chrome', 'chromium'):
        raise RuntimeError(f'browser.engine {eng}: it cannot be kept away from the production hosts ({", ".join(net["block"][:3])}): use chrome or chromium')
    rules = [f'MAP {x} ~NOTFOUND' for g in net['block'] for x in ((g,) if g == '*' else (g, g + '.'))] + [f'EXCLUDE {g}' for g in net['allow']]
    return ['--host-resolver-rules=' + ', '.join(rules), '--no-proxy-server']   # a proxy would look the name up itself


_UA = {}


def marked_ua(browser):
    """The engine's own User-Agent + the kit's test mark (kit_config.test_mark), read once per browser; None = the engine default."""
    from crafty import kit_config
    m = kit_config.test_mark(kit_config.kit_config(KIT))
    if not m:
        return None
    if id(browser) not in _UA:
        ua = ''
        try:
            c = browser.new_context()
            try:
                ua = c.new_page().evaluate('() => navigator.userAgent')
            finally:
                c.close()
        except Exception:
            pass
        _UA[id(browser)] = ua
    return _UA[id(browser)] + m['ua'] if _UA[id(browser)] else None


def pw_page(eng, bo, view, quiet=(), ws='', net=None):
    """A context page of a browser of its own, or of the browser server at ws -> (browser, page)."""
    bt, no = pw_type(eng), net_args(net, eng)
    try:
        browser = bt.connect(ws) if ws else bt.launch(headless=True, args=[*quiet, *no] if eng == 'chromium' else [])
    except Exception as e:
        raise RuntimeError(f"browser.engine {eng}: {str(e).splitlines()[0] if str(e) else type(e).__name__} - python -m playwright install {eng}") from e
    kw = {'viewport': view, 'locale': bo.get('lang') or None, 'timezone_id': bo.get('timezone') or None, 'user_agent': marked_ua(browser)}
    ctx = browser.new_context(**{k: v for k, v in kw.items() if v})
    block_service_workers(ctx, bo)
    return browser, ctx.new_page()


# ---- server: hidden background processes, one browser server per login
def spawn_hidden(exe, argv, env=None):
    """A process that outlives its caller with no console window (proc.spawn_hidden, out of the caller's job when it may) -> started."""
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, env=env or os.environ.copy())
    for extra in ((subprocess.CREATE_BREAKAWAY_FROM_JOB, 0) if os.name == 'nt' and not os.environ.get('KIT_TESTS_RUN') else (0,)):   # a job without breakaway rights: the plain flags
        try:
            proc.spawn_hidden([exe, *argv], extra=extra, **kw)
            return True
        except OSError:
            continue
    return False


def _touch(f):
    try:
        with open(f, 'w', encoding='utf-8') as h:
            h.write(str(int(time.time() * 1000)))
    except OSError:
        pass


def _read_text(f):
    try:
        with open(f, encoding='utf-8') as h:
            return h.read().strip()
    except OSError:
        return ''


def pw_served(eng, bo, view, quiet, port, d, net=None):
    """The browser server of this login's port (its random ws path in pw-<port>.token, owner-only), started hidden when absent."""
    used, tok_f, no = osp.join(d, f'pw-{port}.used'), osp.join(d, f'pw-{port}.token'), net_args(net, eng)

    def go(t):
        if not t:
            return None
        try:
            return pw_page(eng, bo, view, quiet, f'ws://127.0.0.1:{port}/{t}', net)
        except Exception:
            return None
    s, err = go(_read_text(tok_f)), ''
    if not s:
        pw_type(eng)
        _touch(used)
        if osp.exists(used + '.err'):
            os.remove(used + '.err')
        tok = secrets.token_hex(24)   # env, not argv: the process list shows argv
        spawn_hidden(sys.executable, ['-X', 'utf8', osp.abspath(__file__), 'serve', eng, str(port), used, json.dumps([*quiet, *no] if eng == 'chromium' else [])],
                     {**os.environ, 'KIT_PW_TOKEN': tok})
        for _ in range(60):   # a racing caller's server may win the port: its token file then names the live one
            time.sleep(0.5)
            t2 = _read_text(tok_f)
            s = go(tok) or (go(t2) if t2 and t2 != tok else None)
            err = _read_text(used + '.err')
            if s or err:
                break
        if not s:
            if osp.exists(used):
                os.remove(used)
            raise RuntimeError(err or f'browser.engine {eng}: no browser server came up on port {port} (an older server there exits within a minute: retry)')
    _touch(used)
    return s


def _listening(port):
    with socket.socket() as c:
        c.settimeout(0.5)
        return c.connect_ex(('127.0.0.1', port)) == 0


def serve(eng, port, used, args):
    """The server process: `playwright launch-server` on 127.0.0.1:<port>/<token>, ended after KIT_PW_IDLE_MS without a touch."""
    port, tok, tok_f = int(port), os.environ.get('KIT_PW_TOKEN') or secrets.token_hex(24), used[:-len('.used')] + '.token'
    idle = (float(os.environ.get('KIT_PW_IDLE_MS') or 0) or 30 * 60000) / 1000
    if _listening(port):
        return 1   # port taken: another caller's server won
    cfg = used[:-len('.used')] + f'.{os.getpid()}.json'
    with open(cfg, 'w', encoding='utf-8') as h:
        json.dump({'headless': True, 'host': '127.0.0.1', 'port': port, 'wsPath': f'/{tok}', 'args': json.loads(args or '[]')}, h)
    os.chmod(cfg, 0o600)
    p = proc.spawn_hidden([sys.executable, '-X', 'utf8', '-m', 'playwright', 'launch-server', '--browser', eng, '--config', cfg], group=False,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(120):
            if p.poll() is not None or _listening(port):
                break
            time.sleep(0.25)
        if p.poll() is not None:
            e = (p.stderr.read() or b'').decode('utf-8', 'replace')
            if 'EADDRINUSE' not in e:
                with open(used + '.err', 'w', encoding='utf-8') as h:
                    h.write(f"browser.engine {eng}: {(e.strip().splitlines() or ['no server'])[0]} - python -m playwright install {eng}")
            return 1
        with open(tok_f, 'w', encoding='utf-8') as h:
            h.write(tok)
        os.chmod(tok_f, 0o600)
        while p.poll() is None:
            try:
                at = os.stat(used).st_mtime
            except OSError:
                at = 0
            if time.time() - at > idle:
                break
            time.sleep(min(5, idle))
        return 0
    finally:
        if p.poll() is None:
            proc.kill_tree(p.pid)   # p.kill() left the wrapper's node and browser children running (~270 MB a login)
        if _read_text(tok_f) == tok:
            os.remove(tok_f)
        if osp.exists(cfg):
            os.remove(cfg)


# ---- registry (parity.json browser-engine; browser.py session() picks by browser.engine)
# chrome = a CDP session per login, reused across calls (browser.py); the Playwright engines a browser server per login (pw_served)
adapters.register('browser-engine', 'chrome', {'reuse': True})
adapters.register('browser-engine', 'chromium', {'reuse': pw_served})
adapters.register('browser-engine', 'firefox', {'reuse': pw_served})
adapters.register('browser-engine', 'webkit', {'reuse': pw_served})


def engine(eng):
    """Return adapter registration dict for browser.engine eng, raising RuntimeError if unknown."""
    reg = adapters.ADAPTERS.get('browser-engine', {})
    if not reg.get(eng):
        raise RuntimeError(f"browser.engine {eng}: unknown ({' | '.join(reg)})")
    return reg[eng]


if __name__ == '__main__':
    if len(sys.argv) >= 5 and sys.argv[1] == 'serve':
        sys.exit(serve(*sys.argv[2:5], sys.argv[5] if len(sys.argv) > 5 else '[]'))
    print(__doc__.split('\n')[0], file=sys.stderr)
    print('usage: engine_playwright.py serve <engine> <port> <used> <args json> (pw_served starts it: never by hand)', file=sys.stderr)
    sys.exit(0 if '--help' in sys.argv or '-?' in sys.argv else 2)
