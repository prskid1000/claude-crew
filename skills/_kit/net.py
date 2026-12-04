"""Network calls and child programs: async exe, transient retry, net timeouts and counts, HTTP,
config commands. The blocking run is proc.run_exe (Invoke-KitExe). Failures set host.LAST_FAILED / LAST_ERROR ($KitHostFailed,
$KitHostError) and HTTP_CODE here ($KitHttpCode). Each def names its old function.
Sections: L17 exe · L54 net · L196 http
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import datetime, json, logging, os, re, subprocess, sys, threading, time
import os.path as osp

from .proc import ExeResult, kill_tree, run_exe, which

NO_CONNECT = r'(?i)could not resolve|no such host|connection refused|unreachable|dial tcp'
TRANSIENT = NO_CONNECT + r'|timed? ?out|connection (reset|closed|aborted)|\bEOF\b|TLS handshake|temporar|\b(429|50[0234])\b|bad gateway|service unavailable|too many requests'
HTTP_CODE = 0          # $global:KitHttpCode: the last http() failure's status
_BACKOFF = False       # $script:KitNetBackoff: a timeout -> the next call waits x1.5 (RFC 6298)


# ---- exe: a child started now, collected later
def start_exe(path, args=(), raw='', cwd=None, feed=False):
    """Start-KitExe: an application started now (readers on threads: a full pipe never blocks it) -> handle for receive_exe;
    feed: its stdin stays open (handle['p'].stdin)."""
    if not osp.isabs(path):
        path = which(path) or path
    if raw:
        import shlex
        argv = f'"{path}" {raw}' if os.name == 'nt' else [path, *shlex.split(raw)]
    else:
        argv = [path, *map(str, args)]
    p = subprocess.Popen(argv, cwd=cwd or None, stdin=subprocess.PIPE if feed else subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                         creationflags=0x08000000 if os.name == 'nt' else 0)   # no console window (Windows)
    h = {'p': p, 'exe': path, 'at': time.time(), 'so': [], 'se': []}

    def rd(stream, buf):
        buf.append(stream.read())
    h['threads'] = [threading.Thread(target=rd, args=(p.stdout, h['so']), daemon=True), threading.Thread(target=rd, args=(p.stderr, h['se']), daemon=True)]
    for t in h['threads']:
        t.start()
    return h


def receive_exe(h, timeout=60):
    """Receive-KitExe: Invoke-KitExe's result; timeout counts from now (tree killed on expiry)."""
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
def transient(text, connect=False):
    """Test-KitTransient: a transient network error (connect: only could-not-connect ones) in an exception or a text."""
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
    return bool(re.search(NO_CONNECT if connect else TRANSIENT, '' if text is None else str(text)))


def net_timeout(cli=''):
    """Get-KitNetTimeout: KIT_NET_TIMEOUT_SEC, else net.timeoutSec learned per CLI."""
    if os.environ.get('KIT_NET_TIMEOUT_SEC'):
        return int(os.environ['KIT_NET_TIMEOUT_SEC'])
    from .params import param
    return int(param('net.timeoutSec', None, cli))


def net_exe(exe, args=(), bucket=''):
    """Invoke-KitNetExe: run_exe with net.timeoutSec learned per CLI or bucket; a timeout -> the next call waits x1.5."""
    global _BACKOFF
    from .params import add_obs
    cli = bucket or osp.splitext(osp.basename(exe))[0].lower()
    t0 = net_timeout(cli)
    t = int(round(t0 * (1.5 if _BACKOFF else 1)))
    _BACKOFF = False
    t1 = time.monotonic()
    r = run_exe(exe, args, t)
    net_count()
    if not r.timed_out and r.code != 127:
        add_obs('net.timeoutSec', time.monotonic() - t1, cli, default=60)
    elif r.timed_out:
        _BACKOFF = True
        if not os.environ.get('KIT_NET_TIMEOUT_SEC'):
            add_obs('net.timeoutSec', t0, cli, 'timeout', 60)
    return r


def net_count(retry=False, check=False):
    """Add-KitNetCount: count a call (retry: a hang retry) per minute over 10 min; check: retries stay under 10 % of the calls
    (at least 1 a minute) -> False when the budget is spent. Lock busy: best effort, True."""
    from .jsonio import read_json, write_atomic
    from .locks import _lock_byte, try_hold
    from .paths import kit_path
    f = kit_path('net-budget', create=True)
    lock, now = f + '.lock', datetime.datetime.now()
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
        old = int((now - datetime.timedelta(minutes=10)).strftime('%Y%m%d%H%M'))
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
    """Get-KitRateWait: 0, or the seconds (1-90) to wait after a rate limit (429): Retry-After, X-RateLimit-Reset, else default."""
    t = '' if text is None else str(text)
    if not re.search(r'(?i)(?:\bhttp|\bstatus(?: code)?|\bcode|\berror)\W{0,3}429\b|(?<![\w-])429\W{0,3}too many|too many requests|rate limit (?:reached|exceeded)', t):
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
    """Wait-KitPoll: sleep seconds (KIT_POLL_MS: the tests' fake clock)."""
    time.sleep(int(os.environ['KIT_POLL_MS']) / 1000 if os.environ.get('KIT_POLL_MS') else seconds)


def retry(call, tries=None, connect=False):
    """Invoke-KitRetry: call() -> ExeResult again on transient errors (connect: could-not-connect only), 2 / 6 / 18 s apart;
    a 429 waits its rate wait (6 max, never counted as a try); hang retries capped by net_count."""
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
            r.err = f'{r.err} (hang retry budget spent: 10% of the calls of the last 10 min)'.strip()
            return r
        time.sleep(delay)
        delay *= 3
        i += 1


# ---- http: HTTP and config commands
def _fail(msg):
    from . import host
    host.LAST_FAILED, host.LAST_ERROR = True, msg


def http(method, uri, body=None, headers=None):
    """Invoke-KitHttp: JSON body in, parsed JSON (or text) out; GET retried twice 3 s apart; a 429 waits its headers (6 max);
    failure -> None, host.LAST_FAILED / LAST_ERROR, HTTP_CODE and a warning."""
    import urllib.error, urllib.request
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
            with urllib.request.urlopen(urllib.request.Request(uri, data=data, headers=hd, method=method), timeout=timeout) as res:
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
            if method.upper() == 'GET' and e.code >= 400 and tries < 2:
                tries += 1
                time.sleep(3)
                continue
            try:
                det = e.read().decode('utf-8', errors='replace')
            except OSError:
                det = ''
            HTTP_CODE, msg = e.code, f'{e}'
            err = f'http {method} {short}:{msg} {det}'.strip()
        except (urllib.error.URLError, OSError, ValueError) as e:
            if method.upper() == 'GET' and tries < 2 and not isinstance(e, ValueError):
                tries += 1
                time.sleep(3)
                continue
            msg = f'{getattr(e, "reason", None) or e}'
            err = f'http {method} {short}:{msg}'.strip()
        _fail(err)
        logging.warning('http %s %s failed: %s', method, short, msg)
        return None


def split_command(line, a):
    """Split-KitCommand: a config command line -> argv; quotes group, {name} = a[name]."""
    a = a or {}
    return [re.sub(r'\{(\w+)\}', lambda x: '' if a.get(x.group(1)) is None else str(a.get(x.group(1))), m.group(1) or m.group(2) or m.group(3) or '')
            for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(\S+)', '' if line is None else str(line))]


def run_command(kind, commands, verb, a):
    """Invoke-KitCommand: the config command for verb (kit.local.json commands.<verb>) through retry + net_exe; JSON parsed."""
    line = str((commands or {}).get(verb) or '') if isinstance(commands, dict) else ''
    if not line:
        logging.warning('%s (command): no commands.%s in kit.local.json', kind, verb)
        return None
    t = split_command(line, a)
    r = retry(lambda: net_exe(t[0], t[1:]), connect=bool(re.search(r'create|merge|comment|attach|publish', verb, re.I)))
    if r.code:
        _fail(f'{verb} exit {r.code}: {r.err}')
        logging.warning('%s (command) %s failed (exit %s): %s', kind, verb, r.code, r.err)
        return None
    o = r.out.strip()
    if re.match(r'^[\[{]', o):
        try:
            return json.loads(o)
        except ValueError:
            pass
    return o
