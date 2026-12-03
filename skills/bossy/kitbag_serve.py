"""kitbag_serve.py (plugin): the dashboard's local server (owner 2026-12-02, dec-dashboard-2 and -3): Python stdlib only, bound
to 127.0.0.1 only; a Save on the served dashboard applies at once (kitbag_settings.py apply_post, the sweep's own apply path).

  python -X utf8 skills/bossy/kitbag.py serve [start]   # up: its URL; down: starts it detached, waits for it, prints the URL
  python -X utf8 skills/bossy/kitbag.py serve ensure    # the heartbeat's call: up -> its URL; down -> started, no wait (STARTING)
  python -X utf8 skills/bossy/kitbag.py serve status    # UP <url> pid <n> idle stop <m> min | DOWN (exit 1)
  python -X utf8 skills/bossy/kitbag.py serve stop      # POST /stop with the state key; exit 1 when it was down
  python -X utf8 skills/bossy/kitbag.py serve run       # the server in the foreground (start and ensure run this detached)

Core: start / stop (the guard warm server's lifecycle: one per machine by a lock file, started detached outside the caller's job
object by health, the OS timer tick and each -AutoFix sweep, ends itself after supervise.serveIdleMinutes with no request; 0 =
supervise.heartbeatMinutes), the access check (peer 127.0.0.1, Host
127.0.0.1:<port> or localhost:<port>, an Origin header must be that origin: no DNS rebinding, no other site's page), the token
check (a POST body is the page's signed edits doc: kitbag_settings.py check_edit_file), routes in ROUTES (@route; docs/reference/
dashboard.md "Local server"; /api/live: the page's live tiles from the state files and the last sweep's stamp, no sweep; /api/sweep:
one sweep for a stale page). No request log, no file written but its state <runtime>/cache/dash-server.json {pid, port,
started, key} (key: stop only; the port is reused on restart) and its lock file (once).
Exit codes: 0 ok · 1 down or refused · 2 usage error.
Sections: L24 core · L100 routes · L294 lifecycle
"""
import json, os, secrets, subprocess, sys, threading, time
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


def _handler():
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        server_version = 'kit-dash'

        def log_message(self, *a):   # no request log: no disk write per request
            pass

        def _send(self, code, ctype, body):
            if isinstance(body, (dict, list)):
                body, ctype = json.dumps(body, ensure_ascii=False, default=str).encode('utf-8'), 'application/json'
            elif isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(code)
            for k, v in (('Content-Type', ctype), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff')):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _handle(self, method):
            path = self.path.split('?', 1)[0]
            if path != '/health':   # the heartbeat's probe is no use of the page: idle stop still runs
                self.server.seen = time.time()
            why = access_problem(self.client_address[0], self.headers.get('Host', ''), self.headers.get('Origin'), self.server.server_port)
            if why:
                return self._send(403, 'text/plain', why)
            fn = ROUTES.get((method, path)) or (ROUTES.get(('GET', '*')) if method == 'GET' else None)
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = -1
            if n < 0:
                return self._send(400, 'text/plain', 'bad Content-Length')
            if not fn or n > MAX_BODY:
                return self._send(404 if not fn else 413, 'text/plain', 'no such route' if not fn else 'body too large')
            try:
                code, ctype, out = fn(self, path, self.rfile.read(n) if n else b'')
            except Exception as x:   # one bad request never stops the server
                code, ctype, out = 500, 'text/plain', f'{type(x).__name__}: {x}'[:300]
            self._send(code, ctype, out)

        def do_GET(self):
            self._handle('GET')

        def do_POST(self):
            self._handle('POST')
    return Handler


# ---- routes: the dashboard, its files, health, settings, stop
TYPES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.json': 'application/json',
         '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.svg': 'image/svg+xml', '.ico': 'image/x-icon'}


def report_dir():
    return osp.dirname(kit_path('supervise-report'))


@route('GET', '/health')
def _health(req, path, body):
    return 200, 'application/json', {'ok': True, 'pid': os.getpid(), 'port': req.server.server_port, 'idleMin': req.server.idle / 60}


@route('GET', '*')
def _file(req, path, body):
    """GET / = the dashboard; GET /<rel> = a page or image under the report folder (no '..', known types only)."""
    import urllib.parse
    base = osp.realpath(report_dir())
    f = osp.realpath(osp.join(base, urllib.parse.unquote(path.lstrip('/')) or 'supervise-report.html'))
    ext = osp.splitext(f)[1].lower()
    if not f.startswith(base + os.sep) or ext not in TYPES or not osp.isfile(f):
        return 404, 'text/plain', 'not found (bossy.ps1 supervise builds the dashboard)'
    with open(f, 'rb') as fh:
        return 200, TYPES[ext], fh.read()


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


def _jsons(name, sub=''):
    import glob
    for f in glob.glob(osp.join(kit_path(name), sub, '*.json')):
        try:
            with open(f, encoding='utf-8-sig') as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                yield osp.basename(f)[:-5], d
        except (OSError, ValueError):
            continue


def _age_s(stamp, now):
    import datetime
    try:
        return max(0, int(now - datetime.datetime.fromisoformat(str(stamp).replace('Z', '+00:00')).timestamp()))
    except (TypeError, ValueError):
        return None


def _epoch(stamp):
    import datetime
    try:
        return datetime.datetime.fromisoformat(str(stamp).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError):
        return None


def holder_alive(pid, start=None):
    """lib.ps1 Test-KitPid: the process runs and, given its start stamp, started within 2 s of it (a reused pid: no); POSIX: the pid only."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if os.name != 'nt':
        try:
            os.kill(pid, 0)   # signal 0 on POSIX: a probe, nothing sent
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    import ctypes
    from ctypes import wintypes as w
    k32 = ctypes.windll.kernel32   # arch-ok: os.name == 'nt' only
    k32.OpenProcess.argtypes, k32.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
    k32.CloseHandle.argtypes = [w.HANDLE]
    h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code, ft = w.DWORD(), [w.FILETIME() for _ in range(4)]
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:   # STILL_ACTIVE
            return False
        if not start:
            return True
        s0 = _epoch(start)
        if s0 is None or not k32.GetProcessTimes(h, *[ctypes.byref(x) for x in ft]):
            return False   # a malformed start: not provably the same process
        return abs(((ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime) / 1e7 - 11644473600 - s0) < 2
    finally:
        k32.CloseHandle(h)


_LIVE = {'at': 0.0, 'data': None}
_SWEEP_SEEN = {'key': None, 'at': None}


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
            _SWEEP_SEEN.update(key=(st.st_mtime_ns, st.st_size), at=d.get('at') if isinstance(d, dict) else None)
        except (OSError, ValueError):
            return None
    return _SWEEP_SEEN['at']


def board_live(now=None):
    """usage.ps1 Get-KitBoardLive on the board files: agents not left, not the coordinator, a beat under idle.beatMinutes old and a
    live holder process when the row names one; agent names sorted."""
    now, bm = now or time.time(), 60 * float(kit_param('idle.beatMinutes') or 15)
    return sorted((str(d['agent']) for _, d in _jsons('board') if d.get('agent') and d.get('status') != 'left' and str(d.get('type') or '') != 'coordinator'
                   and (a := _age_s(d.get('beat'), now)) is not None and a < bm
                   and (not d.get('holderPid') or holder_alive(d['holderPid'], d.get('holderStart')))), key=str.lower)


def qa_seats_taken():
    """supervise-resources.ps1 Get-KitQaSeatsTaken: seat files under <qa-seats>/seats."""
    import glob
    return len(glob.glob(osp.join(kit_path('qa-seats'), 'seats', '*.json')))


def live_data(now=None):
    """The page's live values (docs/reference/dashboard.md "Live"), from the state files the sweep reads for the same tiles, no sweep:
    agents live (board), QA seats taken; the last sweep's stamp and age (a newer one: the page swaps in place). Cached
    dashboard.refreshSeconds; reads only, no file written."""
    now, ttl = now or time.time(), float(kit_param('dashboard.refreshSeconds') or 30)
    if _LIVE['data'] is not None and now - _LIVE['at'] < ttl:
        return _LIVE['data']
    sw = _last_sweep_at()
    data = {'at': kit_stamp(), 'refresh': ttl, 'agents': board_live(now), 'seats': qa_seats_taken(), 'sweep': {'at': sw, 'age': _age_s(sw, now)}}
    _LIVE.update(at=now, data=data)
    return data


@route('GET', '/api/live')
def _live(req, path, body):
    return 200, 'application/json', live_data()


_SWEEP = threading.Lock()


@route('POST', '/api/sweep')
def _sweep(req, path, body):
    """A stale page's sweep: one supervise sweep (single-flight; refused while one runs or the last one is < 1 min old), then the live values."""
    if 'application/json' not in req.headers.get('Content-Type', ''):   # a cross-site form cannot send it without a preflight
        return 415, 'text/plain', 'application/json only'
    last = _age_s(_last_sweep_at(), time.time())
    if last is not None and last < 60:
        return 409, 'application/json', {'error': f'a sweep ran {last} s ago: wait a minute'}
    if not _SWEEP.acquire(blocking=False):
        return 409, 'application/json', {'error': 'a sweep is running'}
    try:
        cmd = ['pwsh', '-NoProfile', '-NonInteractive', '-File', osp.join(KIT_DIR, 'skills', 'bossy', 'bossy.ps1'), 'supervise', '-Brief']
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=240, cwd=KIT_DIR,
                               creationflags=0x08000000 if os.name == 'nt' else 0)   # CREATE_NO_WINDOW
            code, tail = r.returncode, (r.stdout or '').strip().splitlines()[-3:]
        except (OSError, subprocess.TimeoutExpired) as x:
            code, tail = 1, [f'{type(x).__name__}: {x}'[:200]]
        _LIVE['data'] = None
        return (200 if code == 0 else 500), 'application/json', {'code': code, 'tail': tail, 'live': live_data()}
    finally:
        _SWEEP.release()


@route('POST', '/stop')
def _stop(req, path, body):
    if not secrets.compare_digest(req.headers.get('X-Kit-Key', ''), req.server.key):
        return 403, 'text/plain', 'no key'
    threading.Thread(target=req.server.shutdown, daemon=True).start()
    return 200, 'application/json', {'stopped': True}


# ---- lifecycle: state, start detached, run until idle, stop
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
    c.request(method, path, headers=headers or {})
    r = c.getresponse()
    return r.status, r.read()


def _alive(st, timeout=1.0):
    """True when the state's server answers /health with its own pid (a reused port or a dead pid: no)."""
    try:
        code, b = _ask(st, 'GET', '/health', timeout)
        return code == 200 and json.loads(b).get('pid') == st.get('pid')
    except (OSError, ValueError, KeyError, TypeError):
        return False


def server_url():
    """The server's URL when it answers, else ''."""
    st = _state()
    return f'http://127.0.0.1:{st["port"]}/' if st.get('port') and _alive(st, 0.5) else ''


def idle_minutes():
    v = float(kit_param('supervise.serveIdleMinutes') or 0)
    return v if v > 0 else float(kit_param('supervise.heartbeatMinutes') or 15)


def make_server(port=0, idle_min=None):
    """The bound server (127.0.0.1; the given port, else any free one), not yet serving; its key and idle limit set."""
    import socket
    from http.server import ThreadingHTTPServer

    class Excl(ThreadingHTTPServer):   # Windows SO_REUSEADDR shares a busy port: bind it exclusively, so a taken port fails over
        allow_reuse_address = os.name != 'nt'

        def server_bind(self):
            if os.name == 'nt':
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()
    srv = None
    for p in [x for x in (port, 0) if x is not None]:
        try:
            srv = Excl(('127.0.0.1', int(p)), _handler())
            break
        except OSError:   # the old port is taken: any free one
            continue
    srv.daemon_threads, srv.seen, srv.key = True, time.time(), secrets.token_hex(16)
    srv.idle = 60 * (idle_min if idle_min is not None else idle_minutes())
    return srv


def server_lock():
    """The one-per-machine lock (<cache>/dash-server.lock, held while serving; the OS frees it when the process ends): its open file,
    or None when another server holds it."""
    p = _state_file()[:-len('.json')] + '.lock'
    os.makedirs(osp.dirname(p), exist_ok=True)
    fh = open(p, 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return None


def serve(srv, state=True):
    """Serve until /stop or srv.idle seconds without a request; the state file is written at start, removed at the end."""
    p = _state_file()
    if state:
        os.makedirs(osp.dirname(p), exist_ok=True)
        with open(p + '.tmp', 'w', encoding='utf-8') as fh:
            json.dump({'pid': os.getpid(), 'port': srv.server_port, 'started': kit_stamp(), 'key': srv.key}, fh)
        os.replace(p + '.tmp', p)

    def idle_stop():
        while not getattr(srv, 'done', False):
            time.sleep(max(0.2, min(30, srv.idle / 4)))
            if time.time() - srv.seen > srv.idle:
                srv.shutdown()
                return
    threading.Thread(target=idle_stop, daemon=True).start()
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.done = True
        srv.server_close()
        if state and _state().get('pid') == os.getpid():
            try:
                os.remove(p)
            except OSError:
                pass


def spawn():
    """Start `serve run` detached: outside the caller's job object (an agent's shell kills its children), no window."""
    if os.environ.get('KIT_SERVE') == '0':   # the test harness: no server per test kit
        return
    cmd = [sys.executable, '-X', 'utf8', osp.join(KIT_DIR, 'skills', 'bossy', 'kitbag.py'), 'serve', 'run']
    quiet = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'cwd': KIT_DIR}
    if os.name != 'nt':   # POSIX opens no console window (CREATE_NO_WINDOW is the Windows flag below)
        subprocess.Popen(cmd, start_new_session=True, **quiet)
        return
    try:   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | CREATE_BREAKAWAY_FROM_JOB
        subprocess.Popen(cmd, creationflags=0x08 | 0x200 | 0x08000000 | 0x01000000, close_fds=True, **quiet)
    except OSError:   # the job forbids breakaway: WMI starts it outside (guard_client.mjs plain())
        cl = subprocess.list2cmdline(cmd).replace("'", "''")
        ps = ("$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }; $null = Invoke-CimMethod "
              f"-ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = '{cl}'; CurrentDirectory = '{KIT_DIR}'; ProcessStartupInformation = $si }}")
        subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command', ps], capture_output=True, timeout=60)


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


def stop():
    st = _state()
    if not (st.get('port') and _alive(st, 0.5)):
        return False
    try:
        return _ask(st, 'POST', '/stop', 3, {'X-Kit-Key': str(st.get('key') or '')})[0] == 200
    except OSError:
        return False


# ---- CLI
def cmd_serve(argv):
    verb = argv[0] if argv else 'start'
    if verb in ('start', 'ensure'):
        url = start(wait=verb == 'start')
        print(url or 'DOWN: the server did not answer within 15 s (run kitbag.py serve run to see why)')
        return 0 if url else 1
    if verb == 'status':
        st, url = _state(), server_url()
        print(f'UP {url} pid {st.get("pid")} idle stop {idle_minutes():g} min' if url else 'DOWN (bossy.ps1 serve starts it)')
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
        serve(make_server(_state().get('port') or 0))
        lock.close()
        return 0
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


COMMANDS = {'serve': cmd_serve}
ARGS = {'serve': (set(), set(), False)}
