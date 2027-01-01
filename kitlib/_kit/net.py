"""Network calls and child programs: async exe, transient retry, net timeouts and counts, HTTP,
config commands. The blocking run is proc.run_exe. Failures set host.LAST_FAILED / LAST_ERROR and HTTP_CODE here.
Sections: L16-48 exe · L51-199 net · L202-332 http
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import datetime, json, logging, os, re, subprocess, sys, threading, time
import os.path as osp

from .proc import ExeResult, kill_tree, run_exe, spawn_hidden, which

NO_CONNECT = r'(?i)could not resolve (?:host|proxy)|no such host|connection refused|unreachable|dial tcp|getaddrinfo failed|actively refused|WinError 10061'
TRANSIENT = NO_CONNECT + r'|timed? ?out|connection (reset|closed|aborted)|closed connection without|forcibly closed|WinError 100(5[34]|60)|\bEOF\b|TLS handshake|temporar|(?<![\w#!-])(429|50[0234])\b|bad gateway|service unavailable|too many requests|secondary rate limit|rate limit exceeded'
HTTP_CODE = 0          # $global:KitHttpCode: the last http() failure's status
_BACKOFF = False       # $script:KitNetBackoff: a timeout -> the next call waits x1.5 (RFC 6298)


# ---- exe: a child started now, collected later
def start_exe(path, args=(), raw='', cwd=None, feed=False):
    """Start a child program immediately with piped thread readers -> handle for receive_exe (feed keeps stdin open)."""
    if not osp.isabs(path):
        path = which(path) or path
    if raw:
        import shlex
        argv = f'"{path}" {raw}' if os.name == 'nt' else [path, *shlex.split(raw)]
    else:
        argv = [path, *map(str, args)]
    p = spawn_hidden(argv, group=False, cwd=cwd or None, stdin=subprocess.PIPE if feed else subprocess.DEVNULL, stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
    h = {'p': p, 'exe': path, 'at': time.time(), 'so': [], 'se': []}

    def rd(stream, buf):
        buf.append(stream.read())
    h['threads'] = [threading.Thread(target=rd, args=(p.stdout, h['so']), daemon=True), threading.Thread(target=rd, args=(p.stderr, h['se']), daemon=True)]
    for t in h['threads']:
        t.start()
    return h


def receive_exe(h, timeout=60):
    """Wait up to timeout seconds for a started handle to exit (killing process tree on expiry) -> ExeResult."""
    p = h['p']
    try:
        p.wait(timeout)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        return ExeResult(-1, '', f"{h['exe']} timed out after {timeout} s", True)
    for t in h['threads']:
        t.join()
    return ExeResult(p.returncode, ''.join(h['so']).rstrip(), ''.join(h['se']).rstrip(), False)


# ---- net: transient errors, timeouts, budget, retries
def no_urls(text):
    """The text without its URLs: an MR 502 or a repo 404 in one is no code; '<url>:timed out' keeps its words."""
    return re.sub(r'https?://(?:\S*/[^\s:]*|[^\s:]*(?::\d+)?)', ' ', '' if text is None else str(text))


def transient(text, connect=False):
    """Return True if exception chain or error text matches transient network failure patterns (or connect-only when connect=True)."""
    import socket
    if isinstance(text, BaseException):
        x = text
        for _ in range(20):   # the cause chain, bounded
            if x is None:
                break
            code = getattr(x, 'code', None) or getattr(x, 'status', None)
            if isinstance(x, (socket.gaierror, ConnectionRefusedError)) or (not connect and (
                    isinstance(x, (ConnectionResetError, ConnectionAbortedError, TimeoutError, socket.timeout))
                    or (isinstance(code, int) and code in (429, 500, 502, 503, 504)))):
                return True
            x = getattr(x, 'reason', None) if isinstance(getattr(x, 'reason', None), BaseException) else (x.__cause__ or x.__context__)
        text = str(text)
    return bool(re.search(NO_CONNECT if connect else TRANSIENT, no_urls(text)))


def net_timeout(cli=''):
    """Resolve network timeout in seconds from KIT_NET_TIMEOUT_SEC or learned net.timeoutSec per CLI."""
    if os.environ.get('KIT_NET_TIMEOUT_SEC'):
        return int(os.environ['KIT_NET_TIMEOUT_SEC'])
    from .params import param
    return int(param('net.timeoutSec', None, cli))


def net_exe(exe, args=(), bucket='', env=None, limit=None):
    """Run executable bounded by net.timeoutSec per CLI/bucket, applying 1.5x backoff after timeouts; env: the child's whole env;
    limit: the call's own seconds, never learned from."""
    global _BACKOFF
    if limit:
        net_count()
        return run_exe(exe, args, limit, env=env)
    from .params import add_obs
    cli = bucket or osp.splitext(osp.basename(exe))[0].lower()
    t0 = net_timeout(cli)
    t = int(round(t0 * (1.5 if _BACKOFF else 1)))
    _BACKOFF = False
    t1 = time.monotonic()
    r = run_exe(exe, args, t, env=env)
    net_count()
    if not r.timed_out and r.code != 127:
        add_obs('net.timeoutSec', time.monotonic() - t1, cli, default=60)
    elif r.timed_out:
        _BACKOFF = True
        if not os.environ.get('KIT_NET_TIMEOUT_SEC'):
            add_obs('net.timeoutSec', t0, cli, 'timeout', 60)
    return r


def net_count(retry=False, check=False):
    """Track per-minute call and retry counts over a 10 min window; returns False when retry budget (>=10%) is exhausted."""
    from .jsonio import read_json, write_atomic
    from .locks import _lock_byte, try_hold
    from .paths import kit_path
    f = kit_path('net-budget', create=True)
    lock, now = f + '.lock', datetime.datetime.now()   # a rate window: the wall clock, never the KIT_NOW test clock
    m, ok, fd = now.strftime('%Y%m%d%H%M'), True, None
    for _ in range(20):
        fd = try_hold(lock)
        if fd is not None:
            break
        time.sleep(0)
    if fd is None:
        return True   # busy: never waits on a network call
    try:
        s = read_json(f, {}) or {}
        s = s if isinstance(s, dict) else {}
        from .params import num
        old = int((now - datetime.timedelta(minutes=num('net.retryWindowMinutes') or 10)).strftime('%Y%m%d%H%M'))
        for k in list(s):
            if not k.isdigit() or int(k) < old:
                s.pop(k)
        if check:
            c = sum(int((v or {}).get('c') or 0) for v in s.values())
            rt = sum(int((v or {}).get('r') or 0) for v in s.values())
            ok = int((s.get(m) or {}).get('r') or 0) < 1 or rt < 0.1 * c
        if ok:
            e = s.setdefault(m, {'c': 0, 'r': 0})
            e['r' if retry else 'c'] = int(e.get('r' if retry else 'c') or 0) + 1
            write_atomic(f, json.dumps(s, separators=(',', ':')))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    finally:
        if sys.platform != 'darwin':
            try:
                _lock_byte(fd, False)
            except OSError:
                pass
        os.close(fd)
        if sys.platform == 'darwin':
            try:
                os.remove(lock)
            except OSError:
                pass
    return ok


def rate_wait(text, default):
    """Extract rate-limit wait seconds (1-90) from 429 headers/text, else default."""
    t = '' if text is None else str(text)
    if not re.search(r'(?i)(?:\bhttp|\bstatus(?: code)?|\bcode|\berror)\W{0,3}429\b|(?<![\w-])429\W{0,3}too many|too many requests|secondary rate limit|rate limit (?:reached|exceeded)', t):
        return 0   # never a task id that ends in -429
    m = re.search(r'(?i)retry-after\W+(\d+)', t)
    if m:
        s = int(m.group(1))
    else:
        m = re.search(r'(?i)x-ratelimit-reset\W+(\d{10,13})', t)
        if m:
            e = int(m.group(1))
            e = int(round(e / 1000)) if e > 1e12 else e
            s = int(e - time.time()) + 1
        else:
            s = default
    return min(90, max(1, s))


def poll_wait(seconds):
    """Sleep for configured poll interval seconds (KIT_POLL_MS overrides duration in tests)."""
    time.sleep(int(os.environ['KIT_POLL_MS']) / 1000 if os.environ.get('KIT_POLL_MS') else seconds)


def retry(call, tries=None, connect=False):
    """Retry call() -> ExeResult on transient errors (2/6/18 s backoff) and rate-limit waits (up to 6x, within retry budget)."""
    tries = tries if tries is not None else int(os.environ.get('KIT_NET_TRIES') or 3)
    delay, rl, i = 2, 0, 1
    while True:
        r = call()
        w = rate_wait(f'{r.err} {r.out}', delay) if r.code and rl < 6 else 0
        if w:   # a 429 was refused, never done: writes retry too
            rl += 1
            poll_wait(w)
            delay = min(60, delay * 3)
            continue
        if r.code == 0 or i >= tries or not ((r.timed_out and not connect) or transient(f'{r.err} {r.out}', connect)):
            return r
        if r.timed_out and not net_count(retry=True, check=True):
            from .params import num
            r.err = f'{r.err} (hang retry budget spent: 10% of the calls of the last {num("net.retryWindowMinutes") or 10:g} min)'.strip()
            return r
        time.sleep(delay)
        delay *= 3
        i += 1


# ---- http: HTTP and config commands
def _fail(msg, down=False):
    from . import host
    host._fail(msg, down)


def same_place(a, b):
    """True: url b is on url a's host and port, or its http address stepped up to https."""
    from urllib.parse import urlsplit
    try:
        x, y = ((p.scheme, p.hostname, p.port or {'http': 80, 'https': 443}.get(p.scheme)) for p in map(urlsplit, (a, b)))
    except ValueError:   # no port number
        return False
    return x == y or x[1] == y[1] and (x[0], x[2], y[0], y[2]) == ('http', 80, 'https', 443)


def open_url(req, timeout, context=None, handlers=()):
    """urlopen for a request that may carry a login: a redirect to another place takes only the headers below along, never
    a token or a Cookie header (a cookie jar in handlers keeps its own rule: same host, any port)."""
    import urllib.request
    from .os_ import test_mark

    class SamePlace(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            new = super().redirect_request(req, fp, code, msg, headers, newurl)
            if new is not None and not same_place(req.full_url, newurl):
                keep = {'accept', 'accept-language', 'user-agent', 'referer', *(k.lower() for k in (test_mark() or {}).get('headers', ()))}
                new.headers = {k: v for k, v in new.headers.items() if k.lower() in keep}
            return new
    tls = [urllib.request.HTTPSHandler(context=context)] if context else []
    return urllib.request.build_opener(SamePlace, *tls, *handlers).open(req, timeout=timeout)


def http(method, uri, body=None, headers=None, again=False):
    """Send HTTP request with JSON body/response handling, GET retries, and 429 backoff; sets LAST_FAILED/HTTP_CODE on error."""
    import urllib.error, urllib.request
    from http.client import HTTPException
    from .params import num
    global HTTP_CODE
    hd = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False, separators=(',', ':'), default=str).encode('utf-8')
        hd['Content-Type'] = 'application/json'
    timeout, short = net_timeout(), re.sub(r'\?.*', '', uri)
    rl, tries = 0, 0
    while True:
        HTTP_CODE = 0
        try:
            with open_url(urllib.request.Request(uri, data=data, headers=hd, method=method), timeout) as res:
                if method.upper() == 'GET' and getattr(res, 'status', 0) == 204:   # nothing there (a build not begun), no blank answer
                    return None
                txt, ct = res.read().decode('utf-8', errors='replace'), res.headers.get('Content-Type') or ''
            if 'json' in ct.lower() or txt.lstrip()[:1] in ('{', '['):
                try:
                    return json.loads(txt)
                except ValueError:
                    pass
            return txt
        except urllib.error.HTTPError as e:
            if e.code == 429 and rl < 6:
                ra, rs = e.headers.get('Retry-After'), e.headers.get('X-RateLimit-Reset')
                poll_wait(rate_wait(f"http 429{f' retry-after {ra}' if ra and ra.isdigit() else ''}{f' x-ratelimit-reset {rs}' if rs else ''}", 2 * 3 ** rl))
                rl += 1
                continue
            # 4xx other than 408 / 429 is final: a retry only delays the same answer.
            if (again or method.upper() == 'GET') and (e.code in (408, 429) or e.code >= 500) and tries < 2:
                tries += 1
                time.sleep(num('net.getRetrySec') or 3)
                continue
            try:
                det = e.read().decode('utf-8', errors='replace')
            except OSError:
                det = ''
            HTTP_CODE, msg, down = e.code, f'{e}', e.code in (408, 429) or e.code >= 500
            err = f'http {method} {short}:{msg} {det}'.strip()
        except (urllib.error.URLError, HTTPException, OSError, ValueError) as e:
            if (again or method.upper() == 'GET') and tries < 2 and not isinstance(e, ValueError):
                tries += 1
                time.sleep(num('net.getRetrySec') or 3)
                continue
            msg = f'{getattr(e, "reason", None) or e}'
            err, down = f'http {method} {short}:{msg}'.strip(), not isinstance(e, ValueError)
        _fail(err, down)
        logging.warning('http %s %s failed: %s', method, short, msg)
        return None


def server_alive(st, timeout=1.0):
    """True when the dashboard server state st ({port, pid}) answers GET /health with its own pid (a hung server, a reused port or pid: no)."""
    import http.client
    try:
        c = http.client.HTTPConnection('127.0.0.1', int(st['port']), timeout=timeout)
        try:
            c.request('GET', '/health')
            r = c.getresponse()
            return r.status == 200 and json.loads(r.read()).get('pid') == st.get('pid')
        finally:
            c.close()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):   # a non-HTTP program on the port
        return False


def split_command(line, a):
    """a config command line -> argv; quotes group, {name} = a[name]."""
    a = a or {}
    return [re.sub(r'\{(\w+)\}', lambda x: '' if a.get(x.group(1)) is None else str(a.get(x.group(1))), m.group(1) or m.group(2) or m.group(3) or '')
            for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(\S+)', '' if line is None else str(line))]


def run_command(kind, commands, verb, a):
    """Execute configured command for verb (commands.<verb>) through retry + net_exe and return parsed JSON."""
    line = str((commands or {}).get(verb) or '') if isinstance(commands, dict) else ''
    if not line:
        logging.warning('%s (command): no commands.%s in kit.local.json', kind, verb)
        return None
    t = split_command(line, a)
    once = verb in ('deploy', 'restart')   # its output is the script's own: a refused health check is no proof that nothing ran
    from .params import param
    r = net_exe(t[0], t[1:], limit=int(param('deploy.sshDeployTimeoutSec'))) if once else retry(lambda: net_exe(t[0], t[1:]), connect=bool(re.search(r'create|merge|comment|attach|publish', verb, re.I)))
    if r.code:
        _fail(f'{verb} exit {r.code}: {r.err}', r.timed_out or transient(r.err))
        logging.warning('%s (command) %s failed (exit %s): %s', kind, verb, r.code, r.err)
        return None
    o = r.out.strip()
    if re.match(r'^[\[{]', o):
        try:
            return json.loads(o)
        except ValueError:
            pass
    return o
