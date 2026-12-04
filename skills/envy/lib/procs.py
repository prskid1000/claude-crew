"""envy processes (envy.py L1039-1399): CPU, port owners, service pids, logs, health, start / stop, RAM keep-free, start workers.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L20 base · L265 processes"""
import datetime, glob, json, math, os, re, socket, ssl, subprocess, sys, time
import os.path as osp
import urllib.error, urllib.request

from _kit import config as kc, jsonio, log, paths, proc
from envy.lib import config, state, code, db, procs, daemon, cleanup, verbs, shared_builds, db_engines, db_presets, lane_standard, \
    tenant_models, tenant_schema, kitlib

IS_WIN = os.name == 'nt'
GB = 1024 ** 3
MB = 1024 ** 2
LISTEN_SNAP = None   # one listen-table snapshot per 2 s; stop_svc drops it
STATUS_SNAP = None   # $script:StatusSnap: a status pass's process snapshot (verbs set it: listen snapshot kept 60 s)
KEEP_FREE = None


# ---- base: shared helpers of this module
def __getattr__(name):
    if name == 'DEP_FAIL_PATTERN':   # a dependency down at start (localEnv.logClasses.dependency)
        v = str(config.opt('logClasses.dependency', r'(?i)connection refused|ECONNREFUSED|ConnectException|UnknownHostException|could not connect|connection (timed out|reset)'))
        globals()[name] = v
        return v
    raise AttributeError(name)


# ---- private stand-ins for _kit functions _kit / kitlib do not hold yet
def _rx(pattern, wrap='{}', flags=0):
    """A .NET pattern compiled inside wrap: leading inline flags ((?i)) move to the front (Python refuses them mid-pattern)."""
    p = str(pattern)
    m = re.match(r'^\(\?([imsx]+)\)', p)
    if m:
        p = p[m.end():]
        for c in m.group(1):
            flags |= {'i': re.I, 'm': re.M, 's': re.S, 'x': re.X}[c]
    return re.compile(wrap.replace('{}', p), flags)


def _match(text, pattern):
    """former-shell -match: case-insensitive search."""
    return bool(_rx(pattern, flags=re.I).search(str(text or '')))


def _num(x):
    """A double as the former shell prints it (3.0 -> 3)."""
    x = float(x)
    return str(int(x)) if x == int(x) else repr(x)


def _first(ex):
    """An error's first line (former-shell "$_".Split("`n")[0])."""
    return str(ex).split('\n')[0]


def _poll(sec):
    """Wait-KitPoll: KIT_POLL_MS is the tests' fake clock."""
    time.sleep(int(os.environ['KIT_POLL_MS']) / 1000 if os.environ.get('KIT_POLL_MS') else sec)


def _proc_snap():
    """Get-KitProcSnap: {procs: pid -> working set bytes, kids: ppid -> [pid], names: pid -> name}."""
    import psutil
    snap = {'procs': {}, 'kids': {}, 'names': {}}
    for p in psutil.process_iter(['pid', 'ppid', 'name', 'memory_info']):
        i = p.info
        snap['procs'][i['pid']] = float(i['memory_info'].rss) if i.get('memory_info') else 0.0
        snap['names'][i['pid']] = i.get('name')
        snap['kids'].setdefault(i.get('ppid') or 0, []).append(i['pid'])
    return snap


def _cmdlines():
    """Get-SysProcs (Id + CommandLine only)."""
    import psutil
    out = []
    for p in psutil.process_iter(['pid', 'cmdline']):
        try:
            out.append((p.info['pid'], ' '.join(p.info.get('cmdline') or [])))
        except Exception:
            pass
    return out


def _stop_sys_process(pid):
    """Stop-SysProcess: kill, errors ignored."""
    import psutil
    try:
        psutil.Process(int(pid)).kill()
    except Exception:
        pass


def _tcp_rows():
    """Get-KitTcpRows: TCP rows {LocalPort, RemoteAddress, RemotePort, State, OwningProcess} (psutil)."""
    import psutil
    rows = []
    for c in psutil.net_connections(kind='tcp'):
        if not c.laddr:
            continue
        rows.append({'LocalPort': c.laddr.port, 'RemoteAddress': c.raddr.ip if c.raddr else ('::' if c.family == socket.AF_INET6 else '0.0.0.0'),
                     'RemotePort': c.raddr.port if c.raddr else 0, 'State': 'Listen' if c.status == psutil.CONN_LISTEN else str(c.status),
                     'OwningProcess': int(c.pid or 0)})
    return rows


def _perf_win():
    """Windows CacheBytes + CommittedBytes (PDH \\Memory\\Cache Bytes, GetPerformanceInfo) in GB."""
    if os.name != 'nt': return 0.0, 0.0   # Win32 counters only
    import ctypes
    from ctypes import wintypes as w
    cache = commit = 0.0

    class PI(ctypes.Structure):
        _fields_ = [('cb', w.DWORD)] + [(n, ctypes.c_size_t) for n in ('CommitTotal', 'CommitLimit', 'CommitPeak', 'PhysicalTotal', 'PhysicalAvailable',
                    'SystemCache', 'KernelTotal', 'KernelPaged', 'KernelNonpaged', 'PageSize')] + [(n, w.DWORD) for n in ('HandleCount', 'ProcessCount', 'ThreadCount')]
    pi = PI()
    pi.cb = ctypes.sizeof(PI)
    if ctypes.windll.kernel32.K32GetPerformanceInfo(ctypes.byref(pi), pi.cb):
        commit = pi.CommitTotal * pi.PageSize / GB
    try:
        pdh = ctypes.windll.pdh
        q, c = ctypes.c_void_p(), ctypes.c_void_p()

        class FV(ctypes.Structure):
            _fields_ = [('CStatus', w.DWORD), ('doubleValue', ctypes.c_double)]
        if not pdh.PdhOpenQueryW(None, None, ctypes.byref(q)):
            try:
                v = FV()
                if (not pdh.PdhAddEnglishCounterW(q, '\\Memory\\Cache Bytes', None, ctypes.byref(c)) and not pdh.PdhCollectQueryData(q)
                        and not pdh.PdhGetFormattedCounterValue(c, 0x200, None, ctypes.byref(v))):   # PDH_FMT_DOUBLE
                    cache = v.doubleValue / GB
            finally:
                pdh.PdhCloseQuery(q)
    except Exception:
        pass
    return cache, commit


def _sys_mem():
    """Get-SysMem -> {TotalGB, AvailGB, FreeGB, CacheGB, CommitGB}."""
    import psutil
    vm = psutil.virtual_memory()
    cache = commit = 0.0
    if os.name == 'nt':
        cache, commit = _perf_win()
    elif osp.exists('/proc/meminfo'):
        with open('/proc/meminfo') as fh:
            m = {a: float(b) for a, b in re.findall(r'^(\w+):\s+(\d+)', fh.read(), re.M)}
        commit = m.get('Committed_AS', 0) / MB
    return {'TotalGB': round(vm.total / GB, 1), 'AvailGB': round(vm.available / GB, 1), 'FreeGB': round((vm.available if IS_WIN else vm.free) / GB, 1),
            'CacheGB': round(cache, 1), 'CommitGB': round(commit, 1)}


def _gate_avail_gb(m):
    """Get-GateAvailGB: avail + half the file cache - commit over gate.commitRatio x RAM."""
    return round(float(m['AvailGB']) + 0.5 * float(m['CacheGB']) - max(0.0, float(m['CommitGB']) - float(kitlib.param('gate.commitRatio') or 0) * float(m['TotalGB'])), 1)


def _gate_start(left, keep_free, waited_min, total_gb):
    """Test-GateStart: after 20 min waiting, a start needs only a hard floor."""
    return left >= keep_free or (waited_min >= 20 and left >= max(3.0, total_gb * 0.05))


def _param_obs(key, value, ctx='', result='ok', default=0.0):
    """Add-KitParamObs (no load / wake tags): one params obs line; never raises."""
    try:
        sp = kitlib.param_spec(key)
        if not sp or sp.get('how') == 'config' or str(kc.setting('params.learning', 'on')) == 'off':
            return
        if default <= 0 and sp.get('default'):
            default = float(sp['default'])
        w = 1
        if result == 'ok' and float(sp.get('sample') or 0) > 1:
            if int(time.time() * 1000) % int(sp['sample']):
                return
            w = int(sp['sample'])
        import psutil
        boot = datetime.datetime.fromtimestamp(psutil.boot_time()).astimezone().strftime('%Y-%m-%dT%H:%M%z')
        log.write_log('params', 'obs', {'at': paths.kit_stamp(), 'key': key, 'ctx': ctx, 'v': round(float(value), 3), 'r': result, 'd': default, 'w': w,
                                        'boot': boot[:-2] + ':' + boot[-2:], 'host': socket.gethostname(), 'lb': ''})
    except Exception:
        pass


def _param_elapsed(key, sec, failed=False, ctx=''):
    """Add-KitParamElapsed: a guarded call's duration in the param's unit; at 90% of the value: a timeout."""
    try:
        u = {'ms': 1000, 's': 1, 'min': 1 / 60, 'h': 1 / 3600}.get(str((kitlib.param_spec(key) or {}).get('unit')))
        if not u:
            return
        v = sec * u
        to = v >= 0.9 * float(kitlib.param(key, None, ctx) or 0)
        if failed and not to:
            return
        _param_obs(key, v, ctx, 'timeout' if to else 'ok')
    except Exception:
        pass


def _new_kit_name(kind, topic=''):
    """New-KitName: kitbag.py naming next name <kind> <topic> --cap 12."""
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.SKILLS, 'bossy', 'kitbag.py'), 'naming', 'next', 'name', kind, topic, '--cap', '12'], timeout=60)
    nid = (r.out.strip().splitlines() or [''])[-1].strip()
    if r.code:
        raise RuntimeError(f'kitbag.py naming next name {kind} {topic} --cap 12: {r.out} {r.err}'.strip())
    if not re.match(rf'^{re.escape(kind)}(?:-[a-z0-9]+)*$', nid):
        raise RuntimeError(f"kitbag.py naming next name {kind} gave '{nid}'")
    return nid


def _parse_dt(v):
    """A stored stamp -> naive local datetime (None when unreadable)."""
    try:
        d = v if isinstance(v, datetime.datetime) else datetime.datetime.fromisoformat(str(v).replace('Z', '+00:00'))
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    except (ValueError, TypeError):
        return None


class _StartLock:
    """The machine-wide start lock ([Threading.Mutex] Global\\kit-localenv-start: the same named mutex as the old script on Windows)."""
    def __init__(self):
        self.h = self.fh = None
        if os.name == 'nt':
            import ctypes
            k = ctypes.windll.kernel32
            k.CreateMutexW.restype = ctypes.c_void_p
            k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k.ReleaseMutex.argtypes = k.CloseHandle.argtypes = [ctypes.c_void_p]
            self.k, self.h = k, k.CreateMutexW(None, 0, 'Global\\kit-localenv-start')
        else:
            self.fh = open(osp.join(paths.kit_path('localenv', create=True), 'kit-localenv-start.lock'), 'a+')

    def acquire(self, sec):
        if os.name == 'nt':
            return self.k.WaitForSingleObject(self.h, int(sec * 1000)) in (0, 0x80)   # 0x80 abandoned: ours now
        import fcntl
        until = time.time() + sec
        while True:
            try:
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                if time.time() >= until:
                    return False
                time.sleep(0.2)

    def release(self):
        if os.name == 'nt':
            self.k.ReleaseMutex(self.h)
        else:
            import fcntl
            fcntl.flock(self.fh, fcntl.LOCK_UN)

    def close(self):
        if os.name == 'nt':
            self.k.CloseHandle(self.h)
        else:
            self.fh.close()


# ---- processes: CPU load, port owners, service processes
def get_sys_cpu():
    """Get-SysCpu: CPU busy % (0.5 s sample)."""
    import psutil
    return round(psutil.cpu_percent(interval=0.5))


def test_listen_row(c):
    """Test-ListenRow: state Listen or no remote end (some Windows boots report state 0)."""
    return str(c.get('State')) == 'Listen' or (int(c.get('RemotePort') or 0) == 0 and str(c.get('RemoteAddress')) in ('0.0.0.0', '::'))


def get_port_pids(port):
    """Get-PortPids: the pids listening on a TCP port (listen snapshot kept 2 s, 60 s in a status pass)."""
    global LISTEN_SNAP
    port = int(port)
    try:
        if not LISTEN_SNAP or time.time() - LISTEN_SNAP['at'] > (60 if STATUS_SNAP else 2):
            m = {}
            for c in [c for c in _tcp_rows() if test_listen_row(c)]:
                l = m.setdefault(str(c['LocalPort']), [])
                if int(c['OwningProcess']) not in l:
                    l.append(int(c['OwningProcess']))
            LISTEN_SNAP = {'at': time.time(), 'ports': m}
        return [p for p in LISTEN_SNAP['ports'].get(str(port), []) if p]
    except Exception:   # psutil refused (macOS without root): lsof / fuser
        if proc.which('lsof'):
            r = proc.run_exe('lsof', ['-t', '-nP', f'-iTCP:{port}', '-sTCP:LISTEN'], timeout=30)
            return list(dict.fromkeys(int(x) for x in r.out.split() if x.isdigit()))
        if proc.which('fuser'):
            r = proc.run_exe('fuser', ['-n', 'tcp', str(port)], timeout=30)
            return [int(x) for x in re.split(r'\s+', f'{r.out} {r.err}') if re.fullmatch(r'\d+', x)]
        return []


def test_port_listening(port):
    """Test-PortListening: an IPv4 connect succeeds (127.0.0.1, else the LAN address of a {lanIp}-bound service); a ::1-only server is not up."""
    port = int(port)
    if IS_WIN and not get_port_pids(port):   # the listen table first: a refused connect costs ~2 s there
        return False
    for ip in dict.fromkeys(['127.0.0.1'] + ([config.lan_ip()] if IS_WIN else [])):
        try:
            with socket.create_connection((ip, port), timeout=1):
                return True
        except OSError:
            pass
    return False


def tree_ids(root, snap=None):
    """TreeIds: root + its descendants from one process snapshot."""
    snap = snap or _proc_snap()
    ids = [int(root)]
    i = 0
    while i < len(ids):
        for c in snap['kids'].get(ids[i]) or []:
            if c is not None and int(c) not in ids:
                ids.append(int(c))
        i += 1
    return ids


def svc_pids(e, s, st, snap=None):
    """SvcPids: the service's owned process tree + its port's listeners."""
    x = st['services'].get(s['name'])
    ids = []
    if state.owned(x):
        ids += tree_ids(int(x['pid']), snap)
    if s.get('port'):
        ids += get_port_pids(int(s['port']))
    return list(dict.fromkeys(i for i in ids if i))


def tree_gb(ids, snap=None):
    """TreeGB: the working sets of ids in GB."""
    if not ids:
        return 0
    snap = snap or _proc_snap()
    return round(sum(float(snap['procs'].get(i) or 0) for i in dict.fromkeys(ids)) / GB, 2)


def find_new_log_line(f, pattern, pos):
    """Find-NewLogLine: the first line matching pattern written to f since the last call (byte offset per file in pos; the first call starts at the end)."""
    try:
        size = os.stat(f).st_size
    except OSError:
        return None
    frm = size if f not in pos else (0 if pos[f] > size else pos[f])   # shorter: rotated
    if size <= frm:
        pos[f] = size
        return None
    at = max(frm, size - 4 * MB)
    with open(f, 'rb') as fh:
        fh.seek(at)
        bs = fh.read(size - at)
    end = bs.rfind(b'\n')
    pos[f] = at + end + 1   # in bytes: a line still being written is read again
    m = _rx(pattern, r'^.*(?:{}).*$', re.M).search(bs[:end + 1].decode('utf-8', errors='replace'))
    return m.group(0).strip() if m else None


def read_file_range(f, frm, to):
    """Read-FileRange: bytes [frm, to) as UTF-8."""
    with open(f, 'rb') as fh:
        fh.seek(frm)
        return fh.read(max(0, to - frm)).decode('utf-8', errors='replace')


def _parse_ts(t):
    """A log timestamp -> aware datetime (no offset: local), None when unreadable."""
    t = t.replace(',', '.')
    t = re.sub(r'\.(\d+)', lambda m: '.' + (m.group(1) + '000000')[:6], t, count=1)
    t = re.sub(r'([+-]\d\d)(\d\d)$', r'\1:\2', t).replace('Z', '+00:00')
    try:
        d = datetime.datetime.fromisoformat(t)
    except ValueError:
        return None
    return d if d.tzinfo else d.astimezone()


def read_log_tail(f, tail, grep='', since_min=0.0):
    """Read-LogTail: a log's last lines, read from the end in 1 MB steps: grep filters, since_min keeps entries whose leading
    timestamp is newer than that many minutes; untimed lines belong to the entry above."""
    ln = os.stat(f).st_size
    cut = datetime.datetime.now().astimezone() - datetime.timedelta(minutes=since_min) if since_min > 0 else None
    gx = _rx(grep, flags=re.I) if grep else None
    lines, hold, end, carry, done, timed = [], [], ln, '', False, False
    while end > 0 and not done and (ln - end) < (16 * MB if cut and not timed else 256 * MB):
        frm = max(0, end - MB)
        parts = re.split(r'\r?\n', read_file_range(f, frm, end) + carry)
        carry = parts[0] if frm > 0 else ''
        chunk = parts[1:] if frm > 0 else parts
        for l in reversed(chunk):
            if l == '' or (gx and not gx.search(l) and not cut):
                continue
            if cut:
                m = re.match(r'^\W{0,3}(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?)', l)
                if m:
                    timed = True
                    t = _parse_ts(m.group(1))
                    if t and t < cut:
                        done = True
                        break
                    lines += [h for h in hold + [l] if not gx or gx.search(h)]
                    hold = []
                else:
                    hold.append(l)   # kept only if its entry is new enough
                continue
            lines.append(l)
            if len(lines) >= tail:
                done = True
                break
        end = frm
    if cut and not done:
        lines += [h for h in hold if not gx or gx.search(h)]
    out = list(reversed(lines))
    return out[-tail:] if tail > 0 else []


def start_min(s):
    return float(s.get('startMinutes') or kitlib.param('localEnv.startMinutes'))


def healthy(e, s):
    """Healthy: the port listens, then health answers < 500; no health: the port, else the owned process."""
    if s.get('port') and not test_port_listening(int(s['port'])):   # nothing listens: no HTTP wait (status -Json stays fast)
        return False
    if s.get('health'):
        try:
            url = config.expand_placeholders(s['health'], e, s, config.svc_dir(e, s), '')
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
            try:
                with urllib.request.urlopen(url, timeout=10, context=ctx) as r:
                    code_ = r.status
            except urllib.error.HTTPError as he:
                code_ = he.code
            return 0 < code_ < 500
        except Exception:
            return False
    if s.get('port'):
        return True
    return state.owned(state.read_state(e)['services'].get(s['name']))


def stop_svc(e, s, why='stopped'):
    """Stop-Svc: the owned tree and the env's port holders stopped, state down, learned RAM need, a stop event when something ran."""
    global LISTEN_SNAP
    st = state.read_state(e)
    x = st['services'].get(s['name'])
    own = state.owned(x)
    mine = tree_ids(int(x['pid'])) if own else []
    ran = own or bool(s.get('port') and get_port_pids(int(s['port'])))   # the stop event only when something ran
    if own:
        if os.name == 'nt':
            proc.run_exe('taskkill', ['/PID', str(x['pid']), '/T', '/F'], timeout=60)
        else:
            for i in reversed(tree_ids(int(x['pid']))):
                _stop_sys_process(i)
    if s.get('port'):
        for p in get_port_pids(int(s['port'])):
            if p > 4 and (p in mine or state.env_process(p, e)):
                _stop_sys_process(p)
    LISTEN_SNAP = None
    if x and x.get('peakGB'):   # learned need: its peak while running, not its start size (service and stack family)
        save_local_env_history(f"{e}/{s['name']}", float(x['peakGB']))
        try:
            _param_obs(f'localEnv.needGB.{stack_fam(e, s)}', float(x['peakGB']))
        except Exception:
            pass

    def ch(z):
        o = z['services'].get(s['name']) or {}
        z['services'][s['name']] = {'status': 'down', 'port': s.get('port'), 'at': config.now(), 'release': o.get('release'), 'artifact': o.get('artifact'),
                                    'why': why, 'restarts': list(o.get('restarts') or []), 'aot': o.get('aot')}
    state.update_state(e, ch)
    if ran:
        config.event(e, 'stop', {'service': s['name'], 'why': why})


def get_local_env_history():
    try:
        h = json.loads(jsonio.read_text(paths.kit_path('localenv-history')) or 'null')
    except Exception:
        h = None
    return h if isinstance(h, dict) else {}


def _write_history(f, h):
    with open(f, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps(h, indent=2, ensure_ascii=False))


def save_local_env_history(key, v):
    """Save-LocalEnvHistory: the last 5 values per key."""
    if v <= 0:
        return
    f = paths.kit_path('localenv-history', create=True)
    with jsonio.locked(f):
        h = get_local_env_history()
        h[key] = ([x for x in (h.get(key) or []) if x] + [v])[-5:]
        _write_history(f, h)


def need_gb(e, s):
    """Need-GB: services[].ramGB, else 1.15 x the max measured, else the stack family's first guess."""
    if s.get('ramGB'):
        return float(s['ramGB'])
    xs = [x for x in (get_local_env_history().get(f"{e}/{s['name']}") or []) if x]
    if xs:
        return round(max(xs) * 1.15, 1)
    # a first start's guess per stack family (params.registry.json localEnv.needGB.<family>), until a start is measured
    return float(kitlib.param(f'localEnv.needGB.{stack_fam(e, s)}') or 0)


def stack_fam(e, s):
    st = str((config.stack_of(config.svc_dir(e, s)) or {}).get('stack') or '') if s.get('repo') or s.get('dir') else ''
    for rx, fam in ((r'^java|^gradle|^android', 'jvm'), (r'^angular', 'angular'), (r'^dotnet', 'dotnet'), (r'^node|^react', 'node'), (r'^python|^go|^rust', 'light')):
        if re.search(rx, st, re.I):
            return fam
    return 'other'


def grace_min(e, s):
    xs = [x for x in (get_local_env_history().get(f"{e}/{s['name']}/startSec") or []) if x]
    start = max(xs) if xs else 120
    if int(config.get_env_cfg(e).get('lane') or 0) > 1:   # an extra lane closes after the idle grace (3 starts at least)
        return max(float(kitlib.param('idle.graceMinutes') or 0), round(3 * start / 60, 1))
    return min(config.IDLE_MAX_M, max(config.IDLE_MIN_M, round(3 * start / 60, 1)))


def add_ram_sample(gb):
    """Add-RamSample: free RAM, one sample a minute while a controller runs, 24 h kept (localenv-history "ram")."""
    f = paths.kit_path('localenv-history', create=True)
    with jsonio.locked(f):
        h = get_local_env_history()
        now = int(time.time())
        xs = [x for x in (h.get('ram') or []) if x and now - int(x[0]) < 86400]
        if xs and now - int(xs[-1][0]) < 55:   # another env's controller sampled
            return
        h['ram'] = xs + [[now, round(gb, 1)]]
        _write_history(f, h)


def get_keep_free_from(xs, total):
    """Get-KeepFreeFrom: the keep-free floor from samples (oldest first): a sane minimum + how far free RAM falls in 10 min + dips under the floor."""
    mn = max(3.0, round(total * 0.05, 1))   # TODO-PARAM (fixed default)
    floor = float(kitlib.param('localEnv.keepFreeFloorGB') or 0)
    if len(xs) < 60:
        return {'gb': max(floor, round(total * 0.15, 1)), 'why': f'learning ({len(xs)}/60 free-RAM samples): max({_num(floor)} GB, 15% of RAM)'}
    drops = sorted(max(0.0, xs[i - 10] - xs[i]) for i in range(10, len(xs)))
    swing = round(float(drops[int(math.floor(0.9 * (len(drops) - 1)))]), 1)
    dips = sum(1 for i in range(1, len(xs)) if xs[i] < floor and xs[i - 1] >= floor)
    gb = max(mn, min(round(total * 0.25, 1), round(mn + swing + 0.5 * min(dips, 8), 1)))
    return {'gb': gb, 'why': f'min {_num(mn)} + 10-min fall {_num(swing)} (p90 of 24 h) + {dips} dip(s) under {_num(floor)} GB x 0.5'}


def get_keep_free():
    global KEEP_FREE
    if os.environ.get('CLAUDE_GATE_KEEP_FREE_GB'):
        return {'gb': float(os.environ['CLAUDE_GATE_KEEP_FREE_GB']), 'why': 'fixed (CLAUDE_GATE_KEEP_FREE_GB)'}
    fixed = kc.setting('localEnv.keepFreeGB', kc.setting('gate.keepFreeGB', None))
    if fixed is not None:
        return {'gb': float(fixed), 'why': 'fixed (keepFreeGB)'}
    if KEEP_FREE and time.time() - KEEP_FREE['at'] < 60:
        return KEEP_FREE
    xs = [float(x[1]) for x in (get_local_env_history().get('ram') or []) if x]
    KEEP_FREE = dict(get_keep_free_from(xs, _sys_mem()['TotalGB']), at=time.time())
    return KEEP_FREE


def keep_free_gb():
    return float(get_keep_free()['gb'])


def pressure():
    """Pressure: why other envs' idle services should make room (None: no pressure)."""
    if _gate_avail_gb(_sys_mem()) < keep_free_gb():
        return 'RAM below the keep-free floor'
    w = 0
    for f in glob.glob(osp.join(paths.kit_path('build-gate'), 'queue', '*.json')):
        try:
            if time.time() - osp.getmtime(f) > 60:
                tk = json.loads(jsonio.read_text(f))
                w += bool(proc.pid_alive(tk.get('pid'), tk.get('start')))
        except Exception:
            pass
    if w:
        return f'{w} gated build(s) waiting for RAM'
    # a start waiting for RAM in any env: idle unleased services elsewhere make room (the caller stops them biggest first);
    # a CPU wait or a dependent's start claim is no pressure (a stop frees no CPU)
    ws = []
    for n in config.env_names():
        st = state.read_state(n)
        for k, v in list(st['services'].items()):
            if v and v.get('status') == 'waiting' and str(v.get('waitFor') or '').lower() in ('', 'ram') and proc.pid_alive(v.get('waitPid'), v.get('waitStart')):
                ws.append(f'{n}/{k}')
    if ws:
        return f"start(s) waiting for RAM: {', '.join(ws)}"
    return None


def test_room(e, s, waited_min):
    m = _sys_mem()
    return _gate_start(_gate_avail_gb(m) - need_gb(e, s), keep_free_gb(), waited_min, float(m['TotalGB']))


# Wait-Room (RAM + the CPU queue): shared_builds.wait_room
def start_pwsh(a, d, match='', lg=''):
    """Detached start: a detached `python -X utf8 <kit>/skills/envy/envy.py <a>` in d (POSIX: output to lg; Windows: hidden) -> its pid."""
    argv = [proc.python_exe(), '-X', 'utf8', osp.join(paths.SKILLS, 'envy', 'envy.py')] + [str(x) for x in a]
    if os.name == 'nt':   # a hidden console the service's children inherit (no window per child)
        p = subprocess.Popen(argv, cwd=d, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                             creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        return p.pid
    if not lg:
        lg = osp.join(paths.kit_path('tmp', create=True), f'kit-bg-envy-{os.getpid()}.log')   # Start-Detached's default (Get-KitTemp)
    with open(lg, 'w') as out:   # POSIX has no console window (the Windows branch above: CREATE_NO_WINDOW)
        p = subprocess.Popen(argv, cwd=d, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True, start_new_session=True)
    return p.pid


# a start waits for its dependsOn to be HEALTHY (one waiting for room: past startMinutes); dependency connection failure: wait, retry once
# a dependency that is down and that nobody starts is claimed (status waiting, waitFor dep: the loop leaves it) and started here
def test_svc_start_live(e, name):
    """Test-SvcStartLive: a start in progress: owned starting, a live claim (room, lock, dep) or the loop worker's pre-claim."""
    x = state.read_state(e)['services'].get(name) or {}
    if (x.get('status') == 'starting' and state.owned(x)) or (x.get('status') == 'waiting' and proc.pid_alive(x.get('waitPid'), x.get('waitStart'))):
        return True
    rx = re.compile(re.escape(f'_daemon -Env {e} -Start {name}') + r'(\s|$)', re.I)
    return any(rx.search(c) for _, c in _cmdlines())


def ensure_db_up(e, release):
    """Ensure-DbUp: a train's DB steps on a lane whose own DB service rests: a start in progress is waited for, else started (latest)."""
    d = db.db_svc(e)
    if not d or not db.db_svc_down(e):
        return
    until = time.time() + 60 * start_min(d)
    while db.db_svc_down(e) and time.time() < until:
        if not test_svc_start_live(e, d['name']):
            break
        time.sleep(2)
    if db.db_svc_down(e):
        print(f"[{e}] {d['name']} rests: started for the train's DB steps")
        start_svc(e, d, release, '', latest=True)


def wait_deps(e, s):
    """Wait-Deps: each dependsOn healthy first; a down one nobody starts is claimed and started here."""
    for d in [x for x in (s.get('dependsOn') or []) if x]:
        try:
            ds = config.svc(e, d)
        except RuntimeError:
            ds = None
        if not ds:
            continue
        t0 = time.time()
        until = t0 + 60 * start_min(ds)
        said = False
        hard = t0 + 60 * (config.ROOM_WAIT_MIN + start_min(ds))   # its own start still waiting for room: its room wait + start
        said_live = t0
        xd = state.read_state(e)['services'].get(d) or {}
        no_build = ds.get('repo') and ds.get('artifact') and not (xd.get('artifact') and osp.exists(str(xd['artifact'])))   # no build yet: the loop queues one
        if not healthy(e, ds) and config.managed(ds) and not no_build:
            c = {'ok': False}

            def claim(x):
                if not x['services'].get(d):
                    x['services'][d] = {'status': 'down'}
                v = x['services'][d]
                if not (state.owned(v) or (v.get('status') == 'waiting' and proc.pid_alive(v.get('waitPid'), v.get('waitStart')))):
                    v.update(status='waiting', waitFor='dep', waitPid=os.getpid(), waitStart=proc.pid_start(os.getpid()))
                    c.update(ok=True, rel=int(x['release'].get('n') or 0), art=str(v.get('artifact') or ''))
            state.update_state(e, claim)
            if c['ok']:
                print(f"[{e}] {s['name']}: its dependency {d} is down: starting it first")
                config.event(e, 'dep-start', {'service': d, 'for': s['name']})
                try:
                    start_svc(e, ds, c['rel'], c['art'], latest=True)
                except Exception as ex:
                    de = str(ex).split('\n')[0]

                    def failed(x):
                        v = x['services'].get(d) or {}
                        if v.get('status') == 'waiting' and v.get('waitPid') == os.getpid():
                            v.update(status='failed', why=de)
                    state.update_state(e, failed)
                    raise RuntimeError(f"[{e}] {s['name']}: dependency down: {d} did not start ({de}) - not started")
        while not healthy(e, ds):
            now = time.time()
            if now > until:
                if now > hard or not test_svc_start_live(e, d):
                    raise RuntimeError(f"[{e}] {s['name']}: dependency down: {d} was not healthy within {int((now - t0) / 60)} min - not started")
                if (now - said_live) / 60 >= 5:
                    print(f"[{e}] {s['name']} still waits for {d}: its start is in progress (up to {int((hard - t0) / 60)} min)")
                    said_live = now
            if not said:
                print(f"[{e}] {s['name']} waits for {d} to be healthy")
                said = True
            _poll(5)


def start_svc(e, s, release, artifact, latest=False):
    """Start-Svc: dependencies first; a dependency connection failure waits for them, then one retry."""
    wait_deps(e, s)
    try:
        start_svc_once(e, s, release, artifact, latest=latest)
    except Exception as ex:
        if not _match(ex, procs.DEP_FAIL_PATTERN):
            raise
        deps = [x for x in (s.get('dependsOn') or []) if x]
        print(f"[{e}] {s['name']} failed on a dependency connection: waiting for {', '.join(deps) if deps else '30 s (no dependsOn)'}, then one retry")
        config.event(e, 'start-retry', {'service': s['name'], 'why': str(ex).split('\n')[0]})
        if deps:
            wait_deps(e, s)
        else:
            _poll(30)
        try:
            start_svc_once(e, s, release, artifact, latest=latest)
        except Exception as ex2:
            down = []
            for x in deps:
                try:
                    if not healthy(e, config.svc(e, x)):
                        down.append(x)
                except RuntimeError:
                    pass
            if _match(ex2, procs.DEP_FAIL_PATTERN) and down:
                raise RuntimeError(f"[{e}] {s['name']}: dependency down: {', '.join(down)} went down during its start - not started")
            raise


def _tail(f, n):
    try:
        with open(f, encoding='utf-8', errors='replace') as fh:
            return fh.read().splitlines()[-n:]
    except OSError:
        return []


def start_svc_once(e, s, release, artifact, latest=False):
    """Start-SvcOnce: init once, room + the machine-wide start lock, launch, wait for ready / healthy / a fail line; latest: the copy the state names."""
    name = s['name']
    d = lane_standard.resolve_svc_dir(e, s)
    if not osp.exists(d):
        raise RuntimeError(f'[{e}] {name}: folder {d} does not exist')
    cmd = config.start_cmd(e, s, artifact)
    x0 = state.read_state(e)['services'].get(name)
    # a service never started here (an on-demand lane DB): its row is made first, or Wait-Room's / the up write's .status set fails on null
    if x0 is None:
        def mk(x):
            if not isinstance(x['services'].get(name), dict):
                x['services'][name] = {'status': 'down'}
        state.update_state(e, mk)
    freed = {'v': False}

    def free(why):
        xs = state.read_state(e)['services'].get(name)
        if state.owned(xs) or (s.get('port') and get_port_pids(int(s['port']))):   # only when it runs or holds its port
            stop_svc(e, s, why)
            freed['v'] = True
        if s.get('port') and test_port_listening(int(s['port'])):
            holder = ','.join(str(p) for p in get_port_pids(int(s['port'])))

            def held(x):
                x['services'][name].update(status='failed', why=f"port {s['port']} held by pid {holder} (not started by the env)")
            state.update_state(e, held)
            raise RuntimeError(f"[{e}] {name}: port {s['port']} is held by pid {holder}, which the env did not start: stop it or change the port")
    free('stopped before a new start')
    ini = s.get('init') or {}
    if ini.get('cmd') and not (ini.get('creates') and osp.exists(config.expand_placeholders(str(ini['creates']), e, s, d, ''))):   # a lane's own data
        lane_standard.assert_init_donor(e, s)
        ic = config.expand_placeholders(str(ini['cmd']), e, s, d, '')
        ilog = config.log_file(e, f'{name}-init')
        with open(ilog, 'a', encoding='utf-8') as fh:
            fh.write(f'== {config.now()} init: {ic}\n')
        print(f'[{e}] {name}: init (once; log {ilog})')
        t0i = time.time()
        rc = db.invoke_shell(ic, ilog, config.env_vars(e, s), int(ini.get('timeoutSec') or 1800))
        if rc:
            config.event(e, 'init-failed', {'service': name, 'why': db.get_shell_why(rc)})
            raise RuntimeError(f"[{e}] {name}: init failed ({db.get_shell_why(rc)}): {' | '.join(list(getattr(db, 'SHELL_OUT', None) or [])[-5:])}. Log: {ilog}")
        lane_standard.assert_init_donor(e, s, copied=config.expand_placeholders(str(ini.get('creates') or ''), e, s, d, ''))
        config.event(e, 'init', {'service': name, 'sec': int(time.time() - t0i)})
        if (db.db_svc(e) or {}).get('name') == name:
            db.new_mark(e, _new_kit_name('baseline', e), 'baseline')
    # RAM first, then the machine-wide start lock for launch + health only; RAM is checked again under the lock
    mx = _StartLock()
    got, tw, db_started = False, time.time(), False
    try:
        rnd = 1
        while True:
            shared_builds.wait_room(e, s)
            lock_min = float(kitlib.param('localEnv.startLockMinutes') or 0)
            t_l = time.time()
            got = mx.acquire(60 * lock_min)
            if not got or time.time() - t_l >= 1:   # uncontended: no data
                _param_elapsed('localEnv.startLockMinutes', time.time() - t_l, failed=not got)
            if not got:
                raise RuntimeError(f'[{e}] {name}: another service start held the machine-wide start lock for {_num(lock_min)} min (localEnv.startLockMinutes) - not started (envy.py events)')
            if test_room(e, s, (time.time() - tw) / 60):
                break
            mx.release()
            got = False
            if rnd >= 3:
                raise RuntimeError(f'[{e}] {name}: RAM was taken while it waited for the start lock (3 rounds) - not started')
            print(f'[{e}] RAM fell while {name} waited for the start lock: waiting for room again')
            rnd += 1
        xl = (state.read_state(e)['services'].get(name) or {}) if latest else {}
        if latest and (healthy(e, s) or (xl.get('status') == 'starting' and state.owned(xl) and xl.get('pid') != (x0 or {}).get('pid'))):
            print(f'[{e}] {name}: started by another process meanwhile')   # a worker or a dependent's start got there first
            return
        freed['v'] = False
        free('stopped before a new start (another start ran it while this one waited for room)')   # 2026-11-13: r356 kept 8443 + debug port, r357 "came up" on it
        if freed['v']:   # the stop wrote down: keep the claim so the loop queues no second start
            def keep(x):
                x['services'][name].update(status='waiting', waitFor='lock', waitPid=os.getpid(), waitStart=proc.pid_start(os.getpid()))
            state.update_state(e, keep)
        if xl.get('artifact') and str(xl['artifact']) != str(artifact or ''):
            print(f"[{e}] {name}: a newer staged copy since this start was queued (release {xl.get('release')})")
            artifact = str(xl['artifact'])
            if xl.get('release'):
                release = int(xl['release'])
            cmd = config.start_cmd(e, s, artifact)
        lg = config.log_file(e, name)
        log_from = 0   # a reader holding the log (tidy, logs -Grep): append, scan only the new lines
        if osp.exists(lg):
            try:
                os.replace(lg, lg + '.prev')
            except OSError:
                log_from = os.stat(lg).st_size
                print(f'[{e}] {name}: {lg} is open elsewhere, appending to it')
        print(f"[{e}] starting {name}{f' (release {release})' if release else ''}: {cmd}")
        t0 = time.time()
        p = start_pwsh(['_exec', '-Env', e, '-Service', name, '-Artifact', str(artifact or '')], d, f'_exec -Env {e} -Service {name}', f'{lg}.wrapper')

        def starting(x):
            o = x['services'].get(name) or {}
            x['services'][name] = {'status': 'starting', 'pid': p, 'pstart': state.p_start(p) or '', 'port': s.get('port'), 'startedAt': config.now(),
                                   'lastNeed': config.now(), 'release': release, 'artifact': artifact, 'restarts': list(o.get('restarts') or []), 'aot': o.get('aot')}
        state.update_state(e, starting)
        limit = time.time() + 60 * start_min(s)
        fail = str(s['failPattern']) if s.get('failPattern') else config.FAIL_PATTERN
        ready = str(s['readyPattern']) if s.get('readyPattern') else config.READY_PATTERN
        fail_pos, ready_pos, seen = {lg: log_from}, {lg: log_from}, False
        i = 0
        while True:   # 1 s poll: fail / ready lines each second, health each 5 s until ready, then each second
            if not seen and ready and find_new_log_line(lg, ready, ready_pos):
                seen = True
            if (seen or i % 5 == 0) and healthy(e, s):
                break
            hit = find_new_log_line(lg, fail, fail_pos) if fail else None
            why = (f'failed to start (log line: {hit})' if hit else 'exited while starting' if not state.alive(p)
                   else f'not healthy within {_num(start_min(s))} min' if time.time() > limit else None)
            if why:
                if not hit and not s.get('startMinutes') and time.time() > limit:
                    _param_obs('localEnv.startMinutes', (time.time() - t0) / 60, '', 'timeout')
                stop_svc(e, s, why)

                def fl(x):
                    x['services'][name]['status'] = 'failed'
                state.update_state(e, fl)
                config.event(e, 'start-failed', {'service': name, 'why': why, 'release': release})
                raise RuntimeError(f"[{e}] {name} {why}. {config.save_fail_log(lg, release)}\n" + '\n'.join(_tail(lg, 25)))   # the tail: DEP_FAIL_PATTERN reads it
            time.sleep(1)   # poll-ok: bounded
            i += 1
        sec = int(time.time() - t0)
        snap = _proc_snap()
        gb = tree_gb(tree_ids(p, snap) + (get_port_pids(int(s['port'])) if s.get('port') else []), snap)
        save_local_env_history(f'{e}/{name}', gb)
        save_local_env_history(f'{e}/{name}/startSec', sec)
        if not s.get('startMinutes'):   # launch to healthy
            _param_obs('localEnv.startMinutes', sec / 60)

        def up(x):
            x['services'][name].update(status='up', gb=gb, upAt=config.now())
        state.update_state(e, up)
        af = code.aot_file(artifact) if artifact else ''
        config.event(e, 'up', {'service': name, 'release': release, 'sec': sec, 'gb': gb, 'aot': bool(artifact and af and osp.exists(af))})
        on_port = f" on port {s['port']}" if s.get('port') else ''
        print(f'[{e}] {name} up{on_port} in {sec} s ({_num(gb)} GB)')
        if (db.db_svc(e) or {}).get('name') == name:   # marks queued while the DB was down
            for m in [m for m in (state.read_state(e).get('pendingMarks') or []) if m]:
                try:   # each leaves the queue only once taken (a failed one waits for the next start)
                    print(f"[{e}] mark {db.new_mark(e, m['name'], m.get('kind'), m.get('repos'), int(m.get('release') or 0))} (waited for {name})")

                    def drop(x, mn=m['name']):
                        x['pendingMarks'] = [y for y in (x.get('pendingMarks') or []) if y and y.get('name') != mn]
                    state.update_state(e, drop)
                except Exception as ex:
                    print(f"[{e}] mark {m['name']} still queued: {_first(ex)}")
            db_started = True
        code.start_aot_train(e, s, artifact)
    finally:   # a claim never outlives its start
        if got:
            mx.release()
        mx.close()

        def unclaim(x):
            v = x['services'].get(name)
            if v and v.get('status') == 'waiting' and v.get('waitPid') == os.getpid():
                v['status'] = 'down'
        state.update_state(e, unclaim)
    if db_started and db.marks_on(e):   # after the start lock: other starts never wait on the check
        lane_standard.add_seed_baseline(e, name)


# baseline marks (the first at a DB start, promotion, a lane init's donor): lane_standard "baseline"
def invoke_db_chores(e, st, at):
    """Invoke-DbChores: temp watchdog and buffer pool once a minute (TODO-PARAM), baseline each 10 min, mark expiry once a day; all rest
    while the env's own DB service is down. at: {temp, pool, base, marks} -> datetime of the last run."""
    if db.db_svc_down(e):
        return
    nw = datetime.datetime.now()
    since = lambda k: (nw - at[k]).total_seconds() if at.get(k) else float('inf')
    watch, use, pool = (getattr(db_presets, n, None) for n in ('invoke_db_temp_watch', 'test_db_temp_use', 'invoke_db_pool'))
    if since('temp') >= 60 and watch and (db_presets.test_db_temp(e) or (use and use(e))):
        at['temp'] = nw   # the top temp user above db.tempMaxGB is killed; one gone before the KILL: said
        try:
            for k in watch(e) or []:
                print(k)
                config.event(e, 'db-kill', {'by': 'watchdog', 'what': k})
        except Exception as ex:
            print(f'db temp watchdog: {_first(ex)}')
    if since('pool') >= 60 and pool:   # db_presets, db.bufferPool
        at['pool'] = nw
        try:
            for k in pool(e) or []:
                print(k)
                config.event(e, 'db-pool', {'what': k})
        except Exception as ex:
            print(f'db pool: {_first(ex)}')
    if db.marks_on(e) and since('base') / 60 >= 10:   # TODO-PARAM (fixed default)
        at['base'] = nw
        try:
            lane_standard.update_baseline(e, st)
        except Exception as ex:
            print(f'baseline: {_first(ex)}')
    bl = st.get('binlog') or {}
    ck = _parse_dt(bl.get('checkedAt')) if bl else None
    if db.marks_on(e) and since('marks') >= 60 and (not bl or not ck or (nw - ck).total_seconds() / 3600 >= 24):
        at['marks'] = nw
        try:
            db.update_marks(e)
        except Exception as ex:
            print(f'marks: {_first(ex)}')


def get_loop_stamp():
    """Get-LoopStamp: the loop's inputs (kit.local.json, envy.py, envy/lib/*.py, _kit/*.py) -> '<leaf>=<mtime ticks>,...'; a changed stamp = a fresh loop."""
    fs = [kc.config_file(), osp.join(paths.SKILLS, 'envy', 'envy.py')] + sorted(glob.glob(osp.join(paths.SKILLS, 'envy', 'lib', '*.py'))) \
        + sorted(glob.glob(osp.join(paths.SKILLS, '_kit', '*.py')))
    return ','.join(f'{osp.basename(f)}={int(os.stat(f).st_mtime * 10 ** 7) + 621355968000000000}' for f in fs if f and osp.exists(f))
