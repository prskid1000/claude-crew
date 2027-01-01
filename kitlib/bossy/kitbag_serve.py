"""kitbag_serve.py (plugin): the dashboard's local server (owner 2026-12-02, dec-dashboard-2 and -3): Python stdlib only, bound
to 127.0.0.1 only; a Save on the served dashboard applies at once (kitbag_settings_edits.py apply_post).

  python -X utf8 kitlib/bossy/kitbag.py serve [start]   # up: its URL; down: starts it detached, waits for it, prints the URL
  python -X utf8 kitlib/bossy/kitbag.py serve ensure    # tick.py's and the heartbeat's call: UP <url> | STARTED | RESTARTED: <why> (sweep late) | RESTART FAILED | UP (busy) <url> | BUSY <url>: <why> (slow; its sweep late or dead)
  python -X utf8 kitlib/bossy/kitbag.py serve status    # UP <url> pid <n> | DOWN (exit 1)
  python -X utf8 kitlib/bossy/kitbag.py serve stop      # POST /stop with the state key (tick.py's idle stop); exit 1 when down
  python -X utf8 kitlib/bossy/kitbag.py serve run       # the server in the foreground (start and ensure run this detached)

Core: always up on one fixed port, http://127.0.0.1:<dashboard.port>/ (owner 2026-12-03: no idle stop of its own, no file page;
only tick.py stops it, when no Claude Code and no run is live): one per
machine by a lock file, started detached outside the caller's job object by health, the OS timer tick and the session heartbeat
when down (or its sweep late: restarted); it restarts itself when its code (code_mtime) or dashboard.port changes. The access check (peer
127.0.0.1, Host 127.0.0.1:<port> or localhost:<port>, an Origin header must be that origin: no DNS rebinding, no other site's
page; Sec-Fetch-Site: another site's script, picture or frame gets nothing, its link may open the page), the token check (a POST
body is the page's signed edits doc: kitbag_settings_edits.py check_edit_file), routes in ROUTES
(@route; kit-admin.md "Dashboard"; /api/live and the /events stream: each section file's version, no section
value computed here), a watcher thread (folder change events: section files -> /events, code -> restart, Runs sources ->
collector), the collector (a thread, one run at a time: the kit's sweep, bossy.py supervise -Collect, every dashboard.collectSec,
page open or not; the Runs section while a page is open), a memory thread (every 10 s: an agent's process over
supervise.procMaxGB is named to it and the coordinator). No request log; files in <runtime>/cache: its state dash-server.json {pid,
port, started, key} (key: stop only), its lock file (once), dash-server.err (a failed start; supervise_resources.py start_dash_server
reads it), dash-sweep.err (a failed sweep's stderr tail), dash-mem.err (the memory thread's last fault)
and dash-screens.err (the last failed look for a screen to record).
Exit codes: 0 ok · 1 down, port taken or refused · 2 usage error.
Sections: L31-120 core · L123-302 routes · L305-536 events · L539-822 lifecycle
"""
import contextlib, json, os, re, secrets, subprocess, sys, threading, time
import os.path as osp

# ---- core: the access check, the request handler, the route table
ROUTES = {}        # (method, path) -> handler(req, path, body) -> (code, content type, bytes | str | dict); path '*' = any other GET
MAX_BODY = 1 << 20
_APPLY = threading.Lock()   # one settings apply at a time (layer files, the edits state)


def route(method, path):
    """Register a handler: @route('GET', '/x') def x(req, path, body): return 200, 'application/json', {...}"""
    def add(fn):
        ROUTES[(method, path)] = fn
        return fn
    return add


def access_problem(peer, host, origin, port):
    """'' when a request may be served: from this machine, to this server by name (DNS rebinding), from its own page or none."""
    if peer not in ('127.0.0.1', '::1'):
        return f'peer {peer}: this machine only'
    names = {f'127.0.0.1:{port}', f'localhost:{port}'}
    if host not in names:
        return f'Host {host!r}: not this server'
    if origin is not None and origin not in {f'http://{n}' for n in names}:
        return f'Origin {origin!r}: another site'
    return ''


OWN = {'Cross-Origin-Resource-Policy': 'same-origin', 'Content-Security-Policy': "frame-ancestors 'self'"}   # on every answer: no other site loads or frames it


def _foreign(req, page=False):
    """The refusal for another site's request, else None: its <img> or <script> carries no Origin, but the browser names it in Sec-Fetch-Site.
    page: a link on another site may still open it as a page of its own (that site cannot read it)."""
    h = req.headers
    if h.get('Sec-Fetch-Site', 'none') in ('same-origin', 'none') or (page and (h.get('Sec-Fetch-Mode'), h.get('Sec-Fetch-Dest')) == ('navigate', 'document')):
        return None
    return 403, 'text/plain', 'another site', OWN


def _handler():
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        server_version = 'kit-dash'

        def log_message(self, *a):   # no request log: no disk write per request
            pass

        def _send(self, code, ctype, body, extra=None):
            if isinstance(body, (dict, list)):
                body, ctype = json.dumps(body, ensure_ascii=False, default=str).encode('utf-8'), 'application/json'
            elif isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(code)
            hd = {'Content-Type': ctype, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', **OWN, **(extra or {})}
            for k, v in hd.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _handle(self, method):
            path = self.path.split('?', 1)[0]
            why = access_problem(self.client_address[0], self.headers.get('Host', ''), self.headers.get('Origin'), self.server.server_port)
            if why:
                return self._send(403, 'text/plain', why)
            fn = ROUTES.get((method, path)) or (ROUTES.get(('GET', '*')) if method == 'GET' else None)
            if no := _foreign(self, page=method == 'GET' and fn is ROUTES.get(('GET', '*'))):
                return self._send(*no)
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = -1
            if n < 0:
                return self._send(400, 'text/plain', 'bad Content-Length')
            if not fn or n > MAX_BODY:
                return self._send(404 if not fn else 413, 'text/plain', 'no such route' if not fn else 'body too large')
            try:
                res = fn(self, path, self.rfile.read(n) if n else b'')
                if res is None:   # a stream route wrote its own response
                    return
                code, ctype, out, *extra = res
            except Exception as x:   # one bad request never stops the server
                code, ctype, out, extra = 500, 'text/plain', f'{type(x).__name__}: {x}'[:300], []
            self._send(code, ctype, out, extra[0] if extra else None)

        def do_GET(self):
            self._handle('GET')

        def do_POST(self):
            self._handle('POST')
    return Handler


# ---- routes: the dashboard, its files, health, settings
TYPES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.json': 'application/json',
         '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.svg': 'image/svg+xml', '.ico': 'image/x-icon'}


def report_dir():
    return osp.dirname(kit_path('supervise-report'))


SHELL = 'supervise-data/index.html'   # the page's shell (lib/dash_live.py write_dash_files), served at / only


@route('GET', '/health')
def _health(req, path, body):
    return 200, 'application/json', {'ok': True, 'pid': os.getpid(), 'port': req.server.server_port}


@route('GET', '*')
def _file(req, path, body):
    """GET / = the dashboard; GET /<rel> = a page or image under the report folder (no '..', known types only); an unchanged
    file (If-None-Match = its ETag) is a 304. A section file is no-store: a swap writes into the same document, there Chrome takes a
    script it once loaded again without asking (no-cache too), and the page showed 7 h old rows as current (owner 2026-12-29)."""
    import urllib.parse
    base = osp.realpath(report_dir())
    f = osp.realpath(osp.join(base, urllib.parse.unquote(path.lstrip('/')) or SHELL))
    ext = osp.splitext(f)[1].lower()
    if not f.startswith(base + os.sep) or ext not in TYPES or not osp.isfile(f):
        return 404, 'text/plain', 'not found (bossy.py supervise builds the dashboard)'
    st = os.stat(f)
    tag = {'ETag': f'"{st.st_mtime_ns:x}-{st.st_size:x}"', 'Cache-Control': 'no-store' if re.fullmatch(r'/supervise-data/[a-z]+\.js', path) else 'no-cache'}
    if req.headers.get('If-None-Match') == tag['ETag']:
        return 304, TYPES[ext], b'', tag
    with open(f, 'rb') as fh:
        return 200, TYPES[ext], fh.read(), tag


@route('POST', '/api/settings')
def _settings(req, path, body):
    """The page's signed edits doc (the same one a file carries), applied at once: {results: [{key, status, why}]} or {error}."""
    if 'application/json' not in req.headers.get('Content-Type', ''):
        return 415, 'text/plain', 'application/json only'
    try:
        doc = json.loads(body)
    except ValueError:
        return 400, 'application/json', {'error': 'not JSON'}
    with _APPLY:
        code, out = plugin('settings').apply_post(doc)
    return code, 'application/json', out


def _epoch(stamp):
    """An ISO stamp as epoch seconds; None when empty or unparsable."""
    from _kit import clock
    t = clock.parse(stamp)
    return t.timestamp() if t else None


def _age_s(stamp, now):
    e = _epoch(stamp)
    return None if e is None else max(0, int(now - e))


_SWEEP_SEEN = {'key': None, 'at': None, 'os': None, 'next': None}
SECTIONS = ('head', 'flags', 'timeline', 'done', 'runs', 'holds', 'machine', 'trends', 'settings')   # lib/dash_live.py write_dash_files' files
LIVE = ('flags', 'timeline', 'runs')   # the sections the board and the questions feed: a Runs gather draws them
_COLL = {'viewer': 0.0, 'full': 0.0, 'runs': 0.0, 'checked': {}, 'last': ''}
_GATHER = threading.Lock()   # one gather at a time (single-flight)


def _last_sweep_at():
    """The last sweep's stamp (supervise-report.json 'at'; None when none); read again only when the file changed."""
    p = osp.join(report_dir(), 'supervise-report.json')
    try:
        st = os.stat(p)
    except OSError:
        return None
    if _SWEEP_SEEN['key'] != (st.st_mtime_ns, st.st_size):
        try:
            with open(p, encoding='utf-8-sig') as fh:
                d = json.load(fh)
            d = d if isinstance(d, dict) else {}
            _SWEEP_SEEN.update(key=(st.st_mtime_ns, st.st_size), at=d.get('at'), os=d.get('osNext'), next=d.get('next'))
        except (OSError, ValueError):
            return None
    return _SWEEP_SEEN['at']


def _later(a, b):
    """The newer of two ISO stamps (None counts as oldest): a section's 'checked' is never older than the sweep that wrote its file."""
    ea, eb = _epoch(a), _epoch(b)
    return b if ea is None or (eb is not None and eb > ea) else a


def sweep_info(sw, now):
    """The newest report's header facts, the one source of the page's header (owner 2026-12-04): at, age, heartbeat limit, osNext and its
    minutes from at, and stale = older than 2 x the longer of leases.sweep_minutes and the report's own NEXT gap (or no report)."""
    nx = re.search(r'(\d+(?:\.\d+)?)', str(_SWEEP_SEEN['next'] or ''))
    from _kit import leases
    hb = max(leases.sweep_minutes(), float(nx.group(1)) if nx else 0)
    age, osn = _age_s(sw, now), _SWEEP_SEEN['os']
    return {'at': sw, 'age': age, 'hb': hb, 'nextMin': float(nx.group(1)) if nx else None, 'osNext': osn, 'stale': age is None or age > 2 * hb * 60}


def section_versions():
    """{name: [mtime_ns, size]} of each section file (supervise-data/<name>.js): stat only, nothing read."""
    out, dd = {}, osp.join(report_dir(), 'supervise-data')
    for n in SECTIONS:
        try:
            st = os.stat(osp.join(dd, n + '.js'))
            out[n] = [st.st_mtime_ns, st.st_size]
        except OSError:
            pass
    return out


def _need_action():
    """The rows of the Now list that need action, counted in its section file; None: no file."""
    try:
        with open(osp.join(report_dir(), 'supervise-data', 'flags.js'), encoding='utf-8') as fh:
            return fh.read().count("class='nf f ACT'")
    except OSError:
        return None


def live_data(now=None):
    """Each section file's version and when its data was last gathered (kit-admin.md "Dashboard": a newer file, the page
    swaps in place). No section value is computed here: the sweep's collectors build each one (owner 2026-12-03, one code path).
    Reads only, no file written."""
    now = now or time.time()
    sw = _last_sweep_at()
    return {'at': kit_stamp(), 'act': _need_action(), 'keepAlive': keep_alive(), 'sweep': sweep_info(sw, now),
            'sections': section_versions(), 'checked': {n: _later(_COLL['checked'].get(n), sw) for n in SECTIONS}}


def keep_alive():
    return float(kit_param('dashboard.keepAliveSec') or 25)


@route('GET', '/api/live')
def _live(req, path, body):
    _COLL['viewer'] = time.time()   # a script or a page from before /events: the collector gathers while this is recent
    _WAKE.set()
    return 200, 'application/json', live_data()


@route('GET', '/api/running')
def _running(req, path, body):
    """Who runs now and what they think (lib/thoughts.py), read when a page asks, kept in memory only; ?id= one agent's panel."""
    from bossy.lib import thoughts
    if no := _foreign(req):
        return no
    i = req.path.partition('?id=')[2]
    out = thoughts.panel(i) if i else thoughts.running()
    return (200 if out else 404, 'application/json', out or {'error': 'this agent is not known any more'}, OWN)


def _screens(req, path):
    """The recorder's answer (lib/screens.py: another process, its key stays here); down: 503, the watch thread starts it."""
    from bossy.lib import screens
    return _foreign(req) or (*(screens.ask(path) or (503, 'application/json', {'error': 'the recorder is not running'})), OWN)


@route('GET', '/api/screens')
def _screens_list(req, path, body):
    """The tiles; no answer: the last ones, or why there are none (down_doc)."""
    from bossy.lib import screens
    res = _screens(req, '/screens')
    if res[0] == 200:
        screens.LAST.update(at=time.time(), body=res[2])
    return res if res[0] != 503 else (200, 'application/json', screens.down_doc())


@route('GET', '/api/screen')
def _screen(req, path, body):
    return _screens(req, '/screen?' + req.path.partition('?')[2])


@route('GET', '/api/screen-picture')
def _screen_picture(req, path, body):
    return _screens(req, '/picture?' + req.path.partition('?')[2])


# ---- events: a file watcher, the live bus, GET /events (server-sent events; kit-admin.md "Dashboard")
_BUS = threading.Condition()   # notify_all on a new live version; streams wait on it
_EV = {'seq': 0, 'ver': None, 'clients': 0}
_WAKE = threading.Event()      # a Runs source changed or a page opened: the collector's wake


def publish():
    """A new live version (section files, the report's stamp) -> its seq up, every stream wakes; True when it changed."""
    try:
        st = os.stat(osp.join(report_dir(), 'supervise-report.json'))
        rep = [st.st_mtime_ns, st.st_size]
    except OSError:
        rep = None
    ver = (json.dumps(section_versions(), sort_keys=True), rep)
    with _BUS:
        if ver == _EV['ver']:
            return False
        _EV['ver'], _EV['seq'] = ver, _EV['seq'] + 1
        _BUS.notify_all()
    return True


def viewers(now=None):
    """Open /events streams, plus 1 for an /api/live read within 2 x dashboard.keepAliveSec."""
    return _EV['clients'] + (((now or time.time()) - _COLL['viewer']) <= 2 * keep_alive())


@route('GET', '/events')
def _events(req, path, body):
    """The page's live stream: an unnamed event (live_data) at once and on each new live version, a `ping` event every
    dashboard.keepAliveSec when none; ends when the page goes or the server stops."""
    req.close_connection = True
    req.send_response(200)
    for k, v in {'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', **OWN}.items():
        req.send_header(k, v)
    req.end_headers()
    seen, ka = -1, keep_alive()
    with _BUS:
        _EV['clients'] += 1
    _WAKE.set()   # a page opened: Runs gathers now
    try:
        req.wfile.write(b'retry: 3000\n\n')
        while not getattr(req.server, 'done', False):   # flow: as long as the page stays; a failed write or srv.done ends it
            with _BUS:
                _BUS.wait_for(lambda: _EV['seq'] != seen or getattr(req.server, 'done', False), ka)
                seq = _EV['seq']
            if getattr(req.server, 'done', False):
                break
            msg = f'id: {seq}\ndata: {json.dumps(live_data(), ensure_ascii=False, default=str)}\n\n' if seq != seen else 'event: ping\ndata: 1\n\n'
            req.wfile.write(msg.encode('utf-8'))
            req.wfile.flush()
            seen = seq
    except (OSError, ValueError):   # the page went
        pass
    finally:
        with _BUS:
            _EV['clients'] -= 1
    return None


SWEEP_LIMIT = 600   # s: the sweep child's timeout (collect_tick) and part of sweep_late's limit


def _run_collect(args, timeout):
    """bossy.py supervise -Collect <args> (no window): its exit code; a failure keeps its stderr tail in <cache>/dash-sweep.err (a
    Runs refresh's exit 3 is its SKIP, no failure)."""
    cmd = [sys.executable, '-X', 'utf8', osp.join(KIT_DIR, 'kitlib', 'bossy', 'bossy.py'), 'supervise', '-Collect', *args]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=KIT_DIR)   # no window: _kit's hidden default
        code, err = r.returncode, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        code, err = 1, f'{type(e).__name__}: {e}'.encode()
    if code and not (code == 3 and args):
        try:
            with open(osp.join(kit_path('cache', create=True), 'dash-sweep.err'), 'wb') as fh:
                fh.write(f'{kit_stamp()} {" ".join(args) or "full"} exit {code}\n'.encode() + (err or b'')[-4000:])
        except OSError:
            pass
    return code


def _intervals():
    return float(kit_param('dashboard.collectSec') or 300), float(kit_param('dashboard.sectionSec') or 30)


def full_due(now):
    """When a full gather is due: dashboard.collectSec after the newer of the last sweep and the last full gather."""
    return max(_COLL['full'], _epoch(_last_sweep_at()) or 0) + _intervals()[0]


def collect_tick(now=None, run=None, dirty=True):
    """One collector step (owner 2026-12-07: the server runs the kit's sweep): a gather running -> nothing; full_due passed -> the
    sweep (every section, fixes unless paused), page open or not; else a page is open (viewers()), a Runs source changed (dirty) and
    dashboard.sectionSec passed since the last Runs gather -> the Runs section. Both intervals are learned from each run's time.
    Returns 'full', 'runs' or ''."""
    now = now or time.time()
    if not _GATHER.acquire(blocking=False):
        return ''
    try:
        cs, ss = _intervals()
        if now >= full_due(now):
            kind, args, key, limit = 'full', [], 'dashboard.collectSec', SWEEP_LIMIT
        elif viewers(now) and dirty and now - _COLL['runs'] >= ss:
            kind, args, key, limit = 'runs', ['-Sections', ','.join(LIVE)], 'dashboard.sectionSec', 120
        else:
            return ''
        t0 = time.time()
        code = (run or _run_collect)(args, limit)
        _COLL['runs'] = _COLL[kind] = time.time()   # a full gather renders Runs too
        if code == 0:
            param_obs(key, time.time() - t0, unit='s')
            stamp = kit_stamp()
            _COLL['checked'].update({n: stamp for n in (SECTIONS if kind == 'full' else LIVE)})
        _COLL['last'] = f'{kind} exit {code}'
        if kind == 'full':
            _COLL['bad'] = 0 if code in (0, 3) else _COLL.get('bad', 0) + 1   # 3: another sweep runs
            if _COLL['bad'] == 2:
                from _kit import wake
                wake.post('coordinator', 'sweep', None, f"CHECK DEAD: the kit's regular check failed twice in a row: {last_sweep_error()}")
        return kind
    finally:
        _GATHER.release()


def collector(srv):   # flow: runs for the server's life (owner 2026-12-03: always up); srv.done ends it
    """The collector thread: sleeps until _WAKE (a Runs source changed, a page opened) or the next due run (the sweep at full_due;
    the Runs debounce while dirty and a page is open); a failed tick never ends it."""
    dirty = True
    while not getattr(srv, 'done', False):   # flow: runs for the server's life; srv.done ends it
        now, (cs, ss) = time.time(), _intervals()
        due = [full_due(now)] + ([_COLL['runs'] + ss] if dirty and viewers(now) else [])
        if _WAKE.wait(min(cs, max(1.0, min(due) - now))):
            _WAKE.clear()
            dirty = True
        if getattr(srv, 'done', False):   # shutdown or restart: no gather beside the next server's
            break
        try:
            if collect_tick(dirty=dirty):
                dirty = False
        except Exception:
            pass


def watcher(srv, cap=60.0):   # flow: runs for the server's life (owner 2026-12-03: always up); srv.done or a restart ends it
    """The server's file events: the section files -> publish (the pages' live event); the code folder -> stale (restart); the Runs
    sources (lib/dash_live.py runs_sources) -> the collector. Each check also runs at the cap (dashboard.port lives outside them)."""
    from _kit.os_ import DirWatch
    code = osp.join(KIT_DIR, 'kitlib', 'bossy')
    try:
        from bossy.lib.dash_live import runs_sources
        runs = runs_sources()
    except Exception:
        runs = []
    try:
        dw = DirWatch([osp.join(report_dir(), 'supervise-data'), code, *runs])
    except OSError:   # a folder that cannot be made: timed checks
        dw = DirWatch([])
        dw.n = 3
    try:
        while not getattr(srv, 'done', False):   # flow: runs for the server's life; srv.done or a restart ends it
            try:
                hit = dw.wait(cap)
                if 0 in hit or not hit:
                    time.sleep(0.3 if hit else 0)   # a gather writes several files: one event for all
                    publish()
                if any(i >= 2 for i in hit):
                    _WAKE.set()
                if (1 in hit or not hit) and (why := stale(srv)):
                    srv.restart = why
                    srv.shutdown()
                    return
            except Exception:   # a failed check never ends the thread
                continue
    finally:
        dw.close()


def mem_watch(srv, every=10.0):   # flow: runs for the server's life (owner 2026-12-03: always up); srv.done ends it
    """The memory thread: a process over supervise.procMaxGB (0 = off) goes to supervise_shells.name_big, up to three tries. The sweep is
    too slow for it: a script took 43 GB at 123 MB/s (2026-12-24). A pass with none over it costs one system call."""
    from _kit.os_ import private_rows
    tries, err = {}, ''
    while not getattr(srv, 'done', False):   # flow: runs for the server's life; srv.done ends it
        try:
            limit = float(kit_param('supervise.procMaxGB') or 0)
            big = [r for r in private_rows() if limit and r[2] > limit * 2 ** 30 and tries.get((r[0], r[3]), 0) < 3]
            if big:
                tries.update({(r[0], r[3]): tries.get((r[0], r[3]), 0) + 1 for r in big})
                from bossy.lib.supervise_shells import name_big
                name_big(big, limit)
                tries.update({(r[0], r[3]): 3 for r in big})
        except Exception as e:   # a failed pass never ends the thread
            if err != (err := f'{type(e).__name__}: {e}'):   # a fault that stays is written once
                with contextlib.suppress(OSError), open(osp.join(kit_path('cache', create=True), 'dash-mem.err'), 'w', encoding='utf-8') as fh:
                    fh.write(f'{kit_stamp()} {err}\n')
        time.sleep(every)


def land_watch(srv, every=15.0):   # flow: runs for the server's life; srv.done ends it
    """The finish jobs' thread: starts the next step's process of each job (lib/land_jobs.py kick); it runs none itself, so a restart cuts nothing."""
    err = ''
    while not getattr(srv, 'done', False):   # flow: runs for the server's life; srv.done ends it
        try:
            from bossy.lib import land_jobs
            land_jobs.kick()
        except Exception as e:   # a failed look never ends the thread; the sweep names a job that stands still
            if err != (err := f'{type(e).__name__}: {e}'):
                with contextlib.suppress(OSError), open(osp.join(kit_path('cache', create=True), 'dash-jobs.err'), 'w', encoding='utf-8') as fh:
                    fh.write(f'{kit_stamp()} {err}\n')
        time.sleep(every)


def screens_watch(srv, every=5.0):   # flow: runs for the server's life; srv.done ends it
    """The recorder's starter (lib/screens.py kick): a test browser or phone is open and nothing records -> it starts, detached."""
    err = ''
    while not getattr(srv, 'done', False):   # flow: runs for the server's life; srv.done ends it
        try:
            from bossy.lib import screens
            screens.kick(spawn)
        except Exception as e:   # a failed look: the next one tries again; a fault that stays is written once
            if err != (err := f'{type(e).__name__}: {e}'):
                with contextlib.suppress(OSError), open(osp.join(kit_path('cache', create=True), 'dash-screens.err'), 'w', encoding='utf-8') as fh:
                    fh.write(f'{kit_stamp()} {err}\n')
        time.sleep(every)


@route('POST', '/stop')
def _stop(req, path, body):
    if not secrets.compare_digest(req.headers.get('X-Kit-Key', ''), req.server.key):
        return 403, 'text/plain', 'no key'
    threading.Thread(target=req.server.shutdown, daemon=True).start()
    return 200, 'application/json', {'stopped': True}


# ---- lifecycle: state, start detached, run for good, restart on a code or port change
def _state_file():
    return osp.join(kit_path('cache'), 'dash-server.json')


def _state():
    try:
        with open(_state_file(), encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _ask(st, method, path, timeout, headers=None):
    import http.client
    c = http.client.HTTPConnection('127.0.0.1', int(st['port']), timeout=timeout)
    try:
        c.request(method, path, headers=headers or {})
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def _alive(st, timeout=1.0):
    """True when the state's server answers /health with its own pid (_kit.net.server_alive: supervise dash_up too)."""
    from _kit.net import server_alive
    return server_alive(st, timeout)


def server_url():
    """The server's URL when it answers, else ''."""
    st = _state()
    return f'http://127.0.0.1:{st["port"]}/' if st.get('port') and _alive(st, 0.5) else ''


def port_param():
    return int(kit_param('dashboard.port'))


def code_mtime():
    """The newest mtime of the server's code (kitlib/bossy/kitbag*.py, the plugins sys.modules lacks, and every loaded module under
    kitlib: lib/, _kit/): a pull that changes it restarts the server."""
    d, root = osp.join(KIT_DIR, 'kitlib', 'bossy'), osp.normcase(osp.join(KIT_DIR, 'kitlib', ''))
    fs = [osp.join(d, n) for n in os.listdir(d) if n.startswith('kitbag') and n.endswith('.py')]
    fs += [f for f in (getattr(m, '__file__', None) for m in list(sys.modules.values())) if isinstance(f, str) and osp.normcase(osp.abspath(f)).startswith(root)]
    out = 0.0
    for f in fs:
        try:
            out = max(out, os.stat(f).st_mtime)
        except OSError:   # a module deleted since it loaded
            pass
    return out


def stale(srv):
    """Why a running server must restart ('' = it need not): its code changed on disk, or dashboard.port moved (a fixed server)."""
    if code_mtime() > srv.code + 1:
        return 'code changed'
    return f'dashboard.port {port_param()}' if srv.fixed and port_param() != srv.server_port else ''


def make_server(port=None):
    """The bound server (127.0.0.1, the given port; None: dashboard.port), not yet serving; a taken port raises OSError."""
    import socket
    from http.server import ThreadingHTTPServer

    class Excl(ThreadingHTTPServer):   # Windows SO_REUSEADDR shares a busy port: bind it exclusively, so a taken port fails over
        allow_reuse_address = os.name != 'nt'

        def server_bind(self):
            if os.name == 'nt':
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()
    srv = Excl(('127.0.0.1', port_param() if port is None else int(port)), _handler())
    # code: the start time too, so a module imported later but older than the start never restarts it
    srv.daemon_threads, srv.fixed, srv.code, srv.restart, srv.key = True, port is None, max(code_mtime(), time.time()), '', secrets.token_hex(16)
    return srv


def server_lock():
    """The one-per-machine lock (<cache>/dash-server.lock, held while serving; the OS frees it when the process ends): its open file,
    or None when another server holds it."""
    from _kit.locks import os_hold
    return os_hold(_state_file()[:-len('.json')] + '.lock')


def serve(srv, state=True, collect=None, tick=60.0):
    """Serve until stale(srv) says why (checked on a code-folder event and every tick seconds; srv.restart = why) or srv.shutdown(); the state file is written
    at start, removed at the end; collect (default: state) runs the collector thread."""
    p = _state_file()
    if state:
        os.makedirs(osp.dirname(p), exist_ok=True)
        try:
            os.remove(p[:-len('.json')] + '.err')   # bound: the last failed start is over
        except OSError:
            pass
        from _kit.jsonio import write_atomic
        write_atomic(p, json.dumps({'pid': os.getpid(), 'port': srv.server_port, 'started': kit_stamp(), 'key': srv.key}))

    threading.Thread(target=watcher, args=(srv, tick), daemon=True).start()
    if state if collect is None else collect:
        threading.Thread(target=collector, args=(srv,), daemon=True).start()
        threading.Thread(target=mem_watch, args=(srv,), daemon=True).start()
        threading.Thread(target=land_watch, args=(srv,), daemon=True).start()
        threading.Thread(target=screens_watch, args=(srv,), daemon=True).start()
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.done = True
        with _BUS:
            _BUS.notify_all()   # open streams end
        _WAKE.set()
        srv.server_close()
        if state and _state().get('pid') == os.getpid():
            try:
                os.remove(p)
            except OSError:
                pass


def spawn(cmd=None):
    """Start `serve run` (or cmd) detached: outside the caller's job object (an agent's shell kills its children), no window."""
    if os.environ.get('KIT_SERVE') == '0':   # the test harness: no server per test kit
        return
    cmd = cmd or [sys.executable, '-X', 'utf8', osp.join(KIT_DIR, 'kitlib', 'bossy', 'kitbag.py'), 'serve', 'run']
    quiet = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'cwd': KIT_DIR}
    from _kit import proc
    if os.name != 'nt':   # POSIX: its own session, no console window
        proc.spawn_hidden(cmd, **quiet)
        return
    try:   # hidden console + CREATE_BREAKAWAY_FROM_JOB
        proc.spawn_hidden(cmd, extra=0x01000000, close_fds=True, **quiet)
    except OSError:   # the job forbids breakaway: WMI starts it outside (guard_client.py plain())
        cl = subprocess.list2cmdline(cmd).replace("'", "''")
        ps = ("$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }; $null = Invoke-CimMethod "
              f"-ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = '{cl}'; CurrentDirectory = '{KIT_DIR}'; ProcessStartupInformation = $si }}")
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps], capture_output=True, timeout=60)   # ref-ok: the built-in Windows shell for one WMI call; param-ok: hang bound


def start(wait=True, seconds=15):
    """The URL: an answering server's, else one started (wait: until it answers; no wait: 'STARTING')."""
    url = server_url()
    if url:
        return url
    spawn()
    if not wait:
        return 'STARTING'
    end = time.time() + seconds
    while time.time() < end:
        url = server_url()
        if url:
            return url
        time.sleep(0.25)
    return ''


def _sweep_end():
    """When the last sweep wrote its report (supervise-report.json mtime; its 'at' is the sweep's start), None when none."""
    try:
        return os.stat(osp.join(report_dir(), 'supervise-report.json')).st_mtime
    except OSError:
        return None


def sweep_late(now=None):
    """Why the server's sweep is late ('' = on time): no report, or one written longer ago than dashboard.collectSec + SWEEP_LIMIT
    + 60 s (the next sweep's start plus its longest run: a running sweep is never cut), with the server up longer than that."""
    now = now or time.time()
    lim = _intervals()[0] + SWEEP_LIMIT + 60
    at, up = _sweep_end(), _epoch(_state().get('started')) or 0
    if (at and now - at <= lim) or now - up <= lim:
        return ''
    return f'its last sweep ended {int((now - at) / 60)} min ago' if at else 'no sweep yet'


def last_sweep_error():
    """The last line of the last failed sweep's stderr, '' when none."""
    try:
        with open(osp.join(kit_path('cache', create=True), 'dash-sweep.err'), encoding='utf-8', errors='replace') as fh:
            return (fh.read().strip().splitlines() or [''])[-1][:200]
    except OSError:
        return ''


def sweep_dead(now=None):
    """The heartbeat's line when the last good sweep is older than an interval plus its limit and one failed since ('' = fine): a new server
    or a night off is no dead check."""
    at = _sweep_end()
    try:
        bad = os.stat(osp.join(kit_path('cache', create=True), 'dash-sweep.err')).st_mtime
    except OSError:
        return ''
    if not at or bad < at or (now or time.time()) - at <= _intervals()[0] + SWEEP_LIMIT + 60:
        return ''
    return f"CHECK DEAD: last good one {time.strftime('%m-%d %H:%M', time.localtime(at))}, {last_sweep_error()}"


def ensure(wait_stop=10.0):
    """tick.py and the session heartbeat: 'UP <url>'; down -> 'STARTED'; up with a late sweep -> stopped, started again, 'RESTARTED: <why>'
    ('RESTART FAILED: ...' when it refuses the stop or still answers wait_stop s after it);
    slow to answer -> 'UP (busy) <url>', its sweep late or dead too -> 'BUSY <url>: <why>'."""
    if not server_url():
        st = _state()
        if st.get('port') and _alive(st, 5):   # busy: an answer later than server_url waits is not "down"
            url = f'http://127.0.0.1:{st["port"]}/'
            why = '; '.join(x for x in (sweep_late(), sweep_dead()) if x)
            return f'BUSY {url}: {why}' if why else f'UP (busy) {url}'
        start(wait=False)
        return 'STARTED: it was down'
    why = sweep_late()
    dead = sweep_dead()
    if not why:
        return dead or f'UP {server_url()}'
    why += dead and f'; {dead}'
    pid = _state().get('pid')
    if not stop():
        return f'RESTART FAILED: {why}; the server refused the stop (kitbag.py serve status)'
    from _kit.proc import pid_alive
    still = lambda: server_url() or (pid and pid_alive(pid))   # the process, not silence: a busy old server still holds its lock
    end = time.time() + wait_stop
    while still() and time.time() < end:   # flow: bounded by wait_stop
        time.sleep(0.25)
    if still():
        return f'RESTART FAILED: {why}; the old server still answers {wait_stop:g} s after its stop (kitbag.py serve status)'
    start(wait=False)
    return f'RESTARTED: {why}'


def stop():   # tick.py (no Claude Code, no live run): an explicit stop, never an idle one
    """Stop running dashboard server process cleanly."""
    st = _state()
    if not (st.get('port') and _alive(st, 0.5)):
        return False
    try:
        return _ask(st, 'POST', '/stop', 3, {'X-Kit-Key': str(st.get('key') or '')})[0] == 200
    except OSError:
        return False


# ---- CLI
def cmd_serve(argv):
    """CLI entrypoint for `kitbag.py serve start|ensure|status|stop|run`."""
    verb = argv[0] if argv else 'start'
    if verb == 'ensure':
        print(ensure())
        return 0
    if verb == 'start':
        url = start()
        print(url or 'DOWN: the server did not answer within 15 s (run kitbag.py serve run to see why)')
        return 0 if url else 1
    if verb == 'status':
        st, url = _state(), server_url()
        print(f'UP {url} pid {st.get("pid")}' if url else 'DOWN (the kit starts it: health, the OS timer tick, the session heartbeat)')
        return 0 if url else 1
    if verb == 'stop':
        ok = stop()
        print('stopped' if ok else 'DOWN: nothing to stop')
        return 0 if ok else 1
    if verb == 'run':
        lock = server_lock()   # two starts at once (health, the OS timer): the second one ends here
        if lock is None or server_url():
            print(f'UP {server_url() or "(another server is starting)"} (one per machine)')
            return 0
        try:
            srv = make_server()
        except OSError as x:
            lock.close()
            why = f'port {port_param()} taken ({x}); set dashboard.port to a free one'
            with open(_state_file()[:-len('.json')] + '.err', 'w', encoding='utf-8') as fh:   # supervise_resources.py start_dash_server flags it (a detached run prints to no one)
                fh.write(why)
            print(f'DOWN: {why}')
            return 1
        serve(srv)
        lock.close()
        if srv.restart:   # its code or port changed: a fresh process takes over (the lock and the port are free now)
            spawn()
        return 0
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


COMMANDS = {'serve': cmd_serve}
ARGS = {'serve': (set(), set(), False)}
