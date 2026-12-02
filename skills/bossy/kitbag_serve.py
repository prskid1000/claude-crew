"""kitbag_serve.py (plugin): the dashboard's local server (owner 2026-12-02, dec-dashboard-2 and -3): Python stdlib only, bound
to 127.0.0.1 only; a Save on the served dashboard applies at once (kitbag_settings.py apply_post, the sweep's own apply path).

  python -X utf8 skills/bossy/kitbag.py serve [start]   # up: its URL; down: starts it detached, waits for it, prints the URL
  python -X utf8 skills/bossy/kitbag.py serve ensure    # the heartbeat's call: up -> its URL; down -> started, no wait (STARTING)
  python -X utf8 skills/bossy/kitbag.py serve status    # UP <url> pid <n> idle stop <m> min | DOWN (exit 1)
  python -X utf8 skills/bossy/kitbag.py serve stop      # POST /stop with the state key; exit 1 when it was down
  python -X utf8 skills/bossy/kitbag.py serve run       # the server in the foreground (start and ensure run this detached)

Core: start / stop (the guard warm server's lifecycle: one per machine, started detached outside the caller's job object, ends
itself after supervise.serveIdleMinutes with no request; 0 = supervise.heartbeatMinutes), the access check (peer 127.0.0.1, Host
127.0.0.1:<port> or localhost:<port>, an Origin header must be that origin: no DNS rebinding, no other site's page), the token
check (a POST body is the page's signed edits doc: kitbag_settings.py check_edit_file), routes in ROUTES (@route; docs/reference/
dashboard.md "Local server"; /api/live: the Live section's rows from the state files, no sweep; /api/sweep: Refresh now). No request log, no file written but its state <runtime>/cache/dash-server.json {pid, port,
started, key} (key: stop only; the port is reused on restart).
Exit codes: 0 ok · 1 down or refused · 2 usage error.
Sections: L22 core · L98 routes · L295 lifecycle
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


def _mtime_age(path, now):
    try:
        return max(0, int(now - osp.getmtime(path))) if path else None
    except OSError:
        return None


def _usage_running():
    """The last usage pass (budget -Usage result, next to the usage cache) -> (its stamp, {run name | workflow id: run name} of the
    runs it saw running); (None, {}) when there is none yet."""
    try:
        with open(osp.splitext(kit_path('usage-cache'))[0] + '.result.json', encoding='utf-8-sig') as fh:
            u = json.load(fh)
    except (OSError, ValueError, TypeError):
        return None, {}
    live = {}
    for r in (u.get('runs') or []) if isinstance(u, dict) else []:
        if isinstance(r, dict) and r.get('status') == 'running':
            for k in [r.get('run'), r.get('id')] + list(r.get('ids') or []):
                if k:
                    live[str(k)] = str(r.get('run') or r.get('id'))
    return (u.get('at') if isinstance(u, dict) else None), live


def _open_runs(now):
    """Open runs: one row per run that is running. A launch record (has a script; args-* and script-less stubs are none) counts when
    the last usage pass saw its run running (a wf_ id shows as its run name) or it is not completed and newer than that pass; no
    usage pass yet: not completed and touched in the last 24 h. No record carries an end, so 'not completed' alone kept ended runs."""
    at, live = _usage_running()
    seen, rows = _age_s(at, now), {}
    for n, d in _jsons('launches'):
        if not d.get('script') or n.startswith('args-'):
            continue
        key, age = str(d.get('run') or d.get('runId') or n), _age_s(d.get('updated') or d.get('at'), now)
        if seen is None:
            ok = not d.get('completed') and age in range(24 * 3600)
        else:
            ok = key in live or (not d.get('completed') and age is not None and age < seen)
        row = {'run': live.get(key, key), 'script': osp.basename(str(d.get('script'))), 'age': _age_s(d.get('at'), now), 'spent': d.get('spent'), 'cap': d.get('cap')}
        if ok and (row['run'] not in rows or (row['age'] or 0) < (rows[row['run']]['age'] or 0)):
            rows[row['run']] = row
    return sorted(rows.values(), key=lambda r: r['age'] or 0)


_LIVE = {'at': 0.0, 'data': None}


def _last_sweep():
    """The last sweep's page data (supervise-report.json; {} when none)."""
    try:
        with open(osp.join(report_dir(), 'supervise-report.json'), encoding='utf-8-sig') as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def live_data(now=None):
    """The dashboard's live rows straight from the kit state files (no sweep): agents on the board, open runs, open decisions,
    QA seats, deploy cursors; the last sweep's ACT / WATCH flags with their age. Cached dashboard.refreshSeconds."""
    now, ttl = now or time.time(), float(kit_param('dashboard.refreshSeconds') or 30)
    if _LIVE['data'] is not None and now - _LIVE['at'] < ttl:
        return _LIVE['data']
    cut = 60 * float(kit_param('idle.graceMinutes') or 30)

    def quiet(d):   # seconds since its last sign of life: the beat or its transcript's last write (an agent works on between beats)
        ages = [a for a in (_age_s(d.get('beat'), now), _mtime_age(d.get('transcript'), now)) if a is not None]
        return min(ages) if ages else None
    # a row with no sign of life for idle.graceMinutes stays, marked stale (its lease is released by then); no spend yet: null, never 0
    ag = [{k: d.get(k) for k in ('agent', 'type', 'run', 'area', 'status', 'spend', 'budget', 'handoff')}
          | {'beatAge': _age_s(d.get('beat'), now), 'stale': (quiet(d) or 0) >= cut}
          for _, d in _jsons('board') if d.get('status') != 'left' and d.get('beat') and (_age_s(d.get('beat'), now) or 0) < 24 * 3600]
    runs = _open_runs(now)
    decs = [{'id': d.get('id') or n, 'gate': d.get('gate'), 'item': d.get('item'), 'agent': d.get('agent'), 'question': str(d.get('question') or '')[:200],
             'age': _age_s(d.get('at'), now)} for n, d in _jsons('decisions') if d.get('status') not in ('answered', 'withdrawn', 'superseded', 'closed')]
    seats = [{'seat': d.get('lease') or d.get('agent') or n, 'kind': d.get('kind'), 'age': _age_s(d.get('since'), now)} for n, d in _jsons('qa-seats', 'seats')]
    # in progress = a deploy run's marker (running-<env>, removed when it ends) or a schedule item a pipeline started (status running),
    # begun in the last 6 h (an abandoned schedule keeps "running" for days); a pending item is a plan; the tracker's inTest paging
    # cursor (intest-cursor-*: left = tasks to page through) is no deploy
    deps, fresh = [], range(6 * 3600)
    for n, d in _jsons('deploys'):
        if n.startswith('running-') and _age_s(d.get('start'), now) in fresh:
            deps.append({'name': n[len('running-'):], 'left': 1, 'done': 0, 'age': _age_s(d.get('start'), now)})
        items = [i for i in (d.get('items') or []) if isinstance(i, dict)] if n.startswith('schedule-') else []
        left = [i for i in items if i.get('status') == 'running' and _age_s(i.get('startedAt') or d.get('at'), now) in fresh]
        if left:
            deps.append({'name': n[len('schedule-'):], 'left': len(left), 'done': len([i for i in items if i.get('finishedAt')]),
                         'age': max(_age_s(i.get('startedAt') or d.get('at'), now) for i in left)})
    sw = _last_sweep()
    flags = [{'level': f.get('level'), 'what': str(f.get('what') or '')[:300]} for f in (sw.get('flags') or []) if f.get('level') in ('ACT', 'WATCH')]
    data = {'at': kit_stamp(), 'refresh': ttl, 'graceSec': cut, 'agents': ag, 'runs': runs, 'decisions': decs, 'seats': seats, 'deploys': deps,
            'sweep': {'at': sw.get('at'), 'age': _age_s(sw.get('at'), now), 'flags': flags}}
    _LIVE.update(at=now, data=data)
    return data


@route('GET', '/api/live')
def _live(req, path, body):
    return 200, 'application/json', live_data()


_SWEEP = threading.Lock()


@route('POST', '/api/sweep')
def _sweep(req, path, body):
    """Refresh now: one supervise sweep (single-flight; refused while one runs or the last one is < 1 min old), then the live rows."""
    if 'application/json' not in req.headers.get('Content-Type', ''):   # a cross-site form cannot send it without a preflight
        return 415, 'text/plain', 'application/json only'
    last = _age_s(_last_sweep().get('at'), time.time())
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
        if server_url():
            print(f'UP {server_url()} (one per machine)')
            return 0
        serve(make_server(_state().get('port') or 0))
        return 0
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


COMMANDS = {'serve': cmd_serve}
ARGS = {'serve': (set(), set(), False)}
