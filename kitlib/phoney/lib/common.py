"""phoney shared helpers: local stand-ins for _kit functions used across phoney (processes, memory, leases, GPU, gate, scripts).
Modules referenced for full implementations: crafty/lib/android_sdk.py and _kit.config.bird_name.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L21 base · L129 processes · L162 memory · L175 kit scripts · L196 leases · L286 files · L340 GPU · L430 mutex"""
import datetime, hashlib, json, os, re, shutil, subprocess, sys, time
import os.path as osp

from _kit import cli, log
from _kit.config import setting
from _kit.jsonio import dumps, locked, read_json, read_text, write_atomic
from _kit.paths import KIT_DIR, kit_path, kit_stamp
from _kit.proc import holder, kit_cmd, pid_alive, pid_start, run_exe

IS_WIN, IS_MAC = os.name == 'nt', sys.platform == 'darwin'
CRAFTY_PY = osp.join(KIT_DIR, 'kitlib', 'crafty', 'crafty.py')
BIRDS = ['Falcon', 'Kestrel', 'Osprey', 'Heron', 'Merlin', 'Harrier', 'Kite', 'Swift', 'Raven', 'Wren', 'Egret', 'Ibis', 'Lark', 'Owl', 'Petrel',
         'Robin', 'Shrike', 'Tern', 'Finch', 'Plover']
LONG = 6 * 3600   # a child verb (up, build) may queue in the gate for hours


# ---- base: shared helpers of this module
class Throw(RuntimeError):
    """A throw inside a verb (cli.fail turns it into the FAILED line)."""


def throws(fn_name):
    """Decorator: turn Throw / RuntimeError into '<fn_name> FAILED: msg' and exit 1."""
    import functools

    def wrap(f):
        @functools.wraps(f)
        def run(*a, **k):
            try:
                return f(*a, **k)
            except (RuntimeError, OSError, TimeoutError) as e:
                if isinstance(e, NotImplementedError):
                    raise
                cli.fail(fn_name, str(e))
        return run
    return wrap


def warn(msg):
    print(f'WARNING: {msg}', flush=True)


def say(*lines):
    for x in lines:
        if x is not None and x != '':
            print(x, flush=True)


def num(x):
    """Format an integral float without .0 (12, not 12.0)."""
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    return str(int(f)) if f == int(f) else repr(round(f, 10)).rstrip('0').rstrip('.')


def now_s():
    """Current local time as ISO second-precision string (%Y-%m-%dT%H:%M:%S)."""
    return datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def to_dt(v):
    """Parse an ISO timestamp (with or without timezone) into naive local datetime, or None when invalid."""
    try:
        d = datetime.datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    return d.astimezone().replace(tzinfo=None) if d.tzinfo else d


def json_c(o):
    """Serialize o as compact single-line UTF-8 JSON."""
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=str)


def props(o):
    """Return (key, value) pairs if o is a dict, else []."""
    return list(o.items()) if isinstance(o, dict) else []


def as_list(v):
    """Normalize v to a list: None -> [], list/tuple -> list, scalar -> [v]."""
    return [] if v is None else list(v) if isinstance(v, (list, tuple)) else [v]


def exe_name(n):
    return n + '.exe' if IS_WIN else n


def android_sdk():
    """Locate the Android SDK root from ANDROID_HOME, ANDROID_SDK_ROOT, or OS default path."""
    for e in (os.environ.get('ANDROID_HOME'), os.environ.get('ANDROID_SDK_ROOT')):
        if e:
            return e
    if IS_WIN:
        return osp.join(os.environ.get('LOCALAPPDATA', ''), 'Android', 'Sdk')
    return osp.join(osp.expanduser('~'), 'Library/Android/sdk' if IS_MAC else 'Android/Sdk')


def bird_name(n):
    """Return the n-th 1-based pool name from pool.names (falling back to BIRDS, then Bird<n>)."""
    b = as_list(setting('pool.names', BIRDS))
    return str(b[n - 1]) if 1 <= n <= len(b) else f'Bird{n}'


def wait_poll(sec):
    """Sleep sec seconds, or KIT_POLL_MS ms when overridden by tests."""
    ms = os.environ.get('KIT_POLL_MS')
    time.sleep(int(ms) / 1000 if ms else sec)


def exe(path, args=(), timeout=120, cwd=None):
    """Run executable and return stdout lines (stderr dropped, missing executable -> [])."""
    r = run_exe(path, args, timeout=timeout, cwd=cwd)
    return r.out.splitlines() if r.out else []


def exe_all(path, args=(), timeout=120, cwd=None):
    """Run executable and return (stdout+stderr lines, exit code)."""
    r = run_exe(path, args, timeout=timeout, cwd=cwd)
    return [x for x in (r.out + ('\n' if r.out and r.err else '') + r.err).splitlines()], r.code


# ---- processes: OS process listing and termination
class Proc:
    """Lightweight process record returned by sys_procs."""

    __slots__ = ('Id', 'Name', 'CommandLine', 'Created')

    def __init__(self, i, n, c, t):
        self.Id, self.Name, self.CommandLine, self.Created = i, n, c, t


def sys_procs(name_rx=''):
    """Return Proc entries for running processes, optionally filtered by regex on Name."""
    import psutil
    out = []
    for p in psutil.process_iter(['pid', 'name', 'cmdline', 'create_time']):
        n = p.info.get('name') or ''
        if name_rx and not re.search(name_rx, n):
            continue
        cl = ' '.join(p.info.get('cmdline') or [])
        ct = p.info.get('create_time')
        out.append(Proc(p.info['pid'], n, cl, datetime.datetime.fromtimestamp(ct) if ct else datetime.datetime.now()))
    return out


def stop_proc(pid):
    """Terminate process pid, ignoring missing or invalid process errors."""
    import psutil
    try:
        psutil.Process(int(pid)).kill()
    except (psutil.Error, ValueError):
        pass


# ---- memory: host physical/free RAM via psutil
def sys_mem():
    import psutil
    v = psutil.virtual_memory()
    g = 1024 ** 3
    return {'TotalGB': round(v.total / g, 1), 'AvailGB': round(v.available / g, 1), 'FreeGB': round(getattr(v, 'free', v.available) / g, 1)}


def free_gb():
    m = sys_mem()
    return m['FreeGB'] if IS_WIN else m['AvailGB']


# ---- kit scripts: the phoney verbs (this entry), the crafty gate
def swarm(*args, timeout=LONG):
    """Run a child phoney.py command -> ExeResult (out + err kept separate)."""
    return kit_cmd('phoney', *args, timeout=timeout)


def swarm_lines(r):
    return [x for x in ((r.out or '') + ('\n' if r.out and r.err else '') + (r.err or '')).splitlines()]


def show_output(r):
    """A child run's out then err lines, printed as they come."""
    for x in swarm_lines(r):
        print(x, flush=True)


def gate(*args, timeout=LONG):
    """Run crafty.py gate (memory gate) -> ExeResult."""
    return run_exe(sys.executable, ['-X', 'utf8', CRAFTY_PY, 'gate', *[str(a) for a in args]], timeout=timeout)


# ---- leases: phone lease creation, liveness, logging, and expiry
def new_lease(agent, session='', owner_minutes=0, process_id=0):
    """Build a lease dict with agent, session, stamp, host holder, and optional owner deadline/pid."""
    l = {'agent': agent, 'session': session, 'at': kit_stamp(), **holder()}
    rn = (log.CALL.get('who') or {}).get('run') or os.environ.get('KIT_RUN', '')
    if rn:
        l['run'] = rn
    if owner_minutes:
        l['owner'] = True
        l['until'] = kit_stamp('stored', datetime.datetime.now().astimezone() + datetime.timedelta(minutes=owner_minutes))
    if process_id:
        l['pid'], l['pidStart'] = process_id, pid_start(process_id)
    return l


def _json_files(d):
    out = []
    for n in (os.listdir(d) if osp.isdir(d) else []):
        if n.endswith('.json'):
            o = read_json(osp.join(d, n))
            if isinstance(o, dict):
                out.append((osp.join(d, n), o))
    return out


def lease_live(l):
    """Return True while the lease's holder, agent step, or heartbeat is still live (_kit.leases.live)."""
    from _kit.leases import live
    return live(l)


def update_lease(l):
    """Refresh seen once a minute while live (True); advance idle.graceMinutes once dead and return whether grace remains."""
    now = datetime.datetime.now()
    if lease_live(l):
        s = to_dt(l.get('seen'))
        if not s or (now - s).total_seconds() >= 60:
            l['seen'] = kit_stamp()
        if l.get('graceLeft') is not None:
            l['graceLeft'] = l['graceMin'] = l['released'] = None
        return True
    if l.get('owner') or (l.get('until') and not l.get('agent') and not l.get('holderPid')):
        return False
    if not l.get('seen'):
        l['seen'] = kit_stamp()
    if l.get('graceMin') is None:
        l['graceMin'] = float(setting('idle.graceMinutes', 10))
    left = float(l['graceMin']) - (now - (to_dt(l['seen']) or now)).total_seconds() / 60
    l['graceLeft'] = max(0, int(-(-left // 1)))
    if left <= 0 and l.get('agent') and not l.get('released'):
        l['released'] = True
    return left > 0


def lease_log(event, kind, name, lease=None, reason=''):
    """Append one leases.jsonl event row, omitting empty fields."""
    lease = lease or {}
    reason = reason or os.environ.get('KIT_LEASE_REASON', '')
    if event == 'release' and reason.startswith('reclaim'):
        event = 'reclaim'
    f = {'kind': kind, 'name': name, 'branch': str(lease.get('branch') or ''), 'agent': str(lease.get('agent') or ''), 'session': str(lease.get('session') or ''),
         'holder': str(lease.get('holder') or ''), 'run': str(lease.get('run') or ''), 'since': str(lease.get('at') or lease.get('since') or ''),
         'seen': str(lease.get('seen') or ''), 'reason': reason, 'by': (log.CALL.get('who') or {}).get('agent') or os.environ.get('KIT_AGENT', '')}
    log.write_log('leases', event, {k: v for k, v in f.items() if v})


def lease_last():
    """Map '<kind>|<name>' to its latest release or reclaim row from leases.jsonl."""
    m = {}
    t = read_text(log.log_file('leases'))
    for x in (t or '').splitlines():
        try:
            o = json.loads(x)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get('event') in ('release', 'reclaim'):
            m[f"{o.get('kind')}|{o.get('name')}"] = o
    return m


def lease_last_text(o):
    """Format a lease_last record as '<mm-dd HH:MM> by <agent> (<reason>)', or 'never'."""
    if not o:
        return 'never'
    at = to_dt(o.get('at'))
    r, e = str(o.get('reason') or ''), str(o.get('event') or '')
    why = r if r.startswith(e) else e + (f': {r}' if r else '')
    return f"{at.strftime('%m-%d %H:%M') if at else ''} by {o.get('agent') or '?'} ({why})"


# ---- files: hashing, file copies, command splitting, and detached launch
def _sha1(p):
    h = hashlib.sha1()
    with open(p, 'rb') as fh:
        for b in iter(lambda: fh.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def copy_file(src, dst, peers=()):
    """Copy-KitFile: same bytes -> 'same'; a peer with the same bytes -> hard link; else a copy."""
    ln, hs = osp.getsize(src), None
    if osp.isfile(dst):
        hs = _sha1(src)
        if osp.getsize(dst) == ln and _sha1(dst) == hs:
            return 'same'
        os.remove(dst)
    for p in peers:
        if p and p != dst and osp.isfile(p) and osp.getsize(p) == ln:
            hs = hs or _sha1(src)
            if _sha1(p) == hs:
                try:
                    os.link(p, dst)
                    return 'linked'
                except OSError:
                    pass
    shutil.copy2(src, dst)
    return 'copied'


def split_command(line, a=None):
    """Split-KitCommand: quotes group, {name} = a[name]."""
    a = a or {}
    out = []
    for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(\S+)', line):
        out.append(re.sub(r'\{(\w+)\}', lambda x: str(a.get(x.group(1), '')), (m.group(1) or '') + (m.group(2) or '') + (m.group(3) or '')))
    return out


def start_detached(path, args, cwd, log_file=None, stdout=None):
    """Spawn a detached windowless child process that survives caller exit, returning its pid."""
    from _kit.proc import spawn_hidden
    if IS_WIN:
        kw = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout or subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            p = spawn_hidden([path, *map(str, args)], extra=0x01000000, **kw)   # BREAKAWAY_FROM_JOB
        except OSError:
            p = spawn_hidden([path, *map(str, args)], **kw)   # a job without breakaway rights
        return p.pid
    out = stdout or open(log_file or os.devnull, 'w')   # POSIX: own session, no console window
    p = spawn_hidden([path, *map(str, args)], cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    return p.pid


# ---- GPU: exclusive GPU lease and nvidia-smi probe; gpu.exclusive
GPU_REFUSED = {}


def _gpu_probe():
    if os.environ.get('KIT_GPU_PROBE'):
        return read_json(os.environ['KIT_GPU_PROBE'])
    r = run_exe('nvidia-smi', [], 20)
    if r.code:
        return None
    m = re.search(r'(\d+)MiB\s*/\s*\d+MiB', r.out)
    q = run_exe('nvidia-smi', ['--query-gpu=memory.free', '--format=csv,noheader,nounits'], 20)
    fm = re.search(r'(\d+)', q.out or '') if not q.code else None
    procs = [{'pid': int(x.group(1)), 'name': x.group(2), 'mb': int(re.match(r'\d+', x.group(3)).group()) if x.group(3)[0].isdigit() else None}
             for x in re.finditer(r'(?m)^\|\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(?:C|G|C\+G)\s+(\S+)\s+(\d+MiB|N/A)', r.out)]
    return {'usedMB': int(m.group(1)) if m else 0, 'freeMB': int(fm.group(1)) if fm else None, 'procs': procs}


def _gpu_busy(kind, min_free):
    rx = str(setting(f'gpu.exclusive.{kind}.idleExcept', ''))
    if not rx and min_free <= 0:
        return None
    p = _gpu_probe()
    if not p:
        return {'kind': 'gpu', 'holder': 'state unknown (nvidia-smi does not answer)'} if rx else None
    mb = lambda x: f"{x.get('name')} pid {x.get('pid')} {str(x['mb']) + ' MB' if x.get('mb') is not None else 'using the GPU'}"
    if min_free > 0 and p.get('freeMB') is not None and int(p['freeMB']) < min_free:
        held = ', '.join(mb(x) for x in p.get('procs') or []) or 'no listed process'
        return {'kind': 'gpu', 'vram': True, 'holder': f"needs {min_free} MB free GPU memory, {p['freeMB']} MB free (held by {held})"}
    if not rx:
        return None
    f = next((x for x in p.get('procs') or [] if not re.search(rx, str(x.get('name')))), None)
    if f:
        return {'kind': 'gpu', 'holder': f"{f['name']} pid {f['pid']} using {str(f['mb']) + ' MB' if f.get('mb') is not None else 'the GPU'}"}
    mx = int(setting(f'gpu.exclusive.{kind}.idleMaxMB', 512))
    if not any(re.search(rx, str(x.get('name'))) for x in p.get('procs') or []) and int(p.get('usedMB') or 0) > mx:
        return {'kind': 'gpu', 'holder': f"{p['usedMB']} MB used (> idleMaxMB {mx})"}
    return None


def use_gpu(kind, holder_name, process_id=None, wait_minutes=30.0, min_free_mb=0):
    """Use-KitGpu: True when this kind may use the GPU now (a lease in runtimes/gpu.json), False after wait_minutes."""
    GPU_REFUSED.clear()
    pid = process_id or os.getpid()
    ex = setting('gpu.exclusive', None)
    listed = isinstance(ex, dict) and kind in ex
    mn = int(setting(f'gpu.exclusive.{kind}.minFreeMB', min_free_mb)) if min_free_mb > 0 else 0
    if not listed and mn <= 0:
        return True
    me = {'kind': kind, 'holder': holder_name, 'pid': pid, 'pidStart': pid_start(pid), 'at': kit_stamp()}
    end, said, f = time.time() + wait_minutes * 60, False, osp.join(kit_path('runtimes', create=True), 'gpu.json')
    while True:
        busy = _gpu_busy(kind, mn)
        with locked(f):
            st = read_json(f) if isinstance(read_json(f), dict) else {}
            ls = [x for x in st.get('leases') or [] if x and pid_alive(x.get('pid'), x.get('pidStart'))]
            st['waiting'] = [x for x in st.get('waiting') or [] if x and pid_alive(x.get('pid'), x.get('pidStart')) and x.get('pid') != pid]
            held = [x for x in ls if x.get('kind') != kind] if listed else []
            if listed:
                for k, v in ex.items():
                    if isinstance(v, dict) and v.get('processes'):
                        held += [{'kind': k, 'holder': f'{p.Name} pid {p.Id}', 'pid': p.Id} for p in sys_procs(str(v['processes'])) if k != kind]
            other = (held + ([busy] if busy else []))[:1]
            new = False
            if other:
                st['waiting'].append({**me, 'heldBy': f"{other[0]['kind']} {other[0]['holder']}"})
            elif listed:
                old = [x for x in ls if x.get('kind') != kind or (x.get('pid') != pid and x.get('holder') != holder_name)]
                new = len(old) == len(ls)
                ls = old + [me]
            st['leases'] = ls
            write_atomic(f, dumps(st))
        if not other:
            if new:
                lease_log('acquire', 'gpu', kind, {'agent': holder_name, 'at': me['at']})
            return True
        if not said:
            say(f"waiting for GPU: held by {other[0]['kind']} {other[0]['holder']}")
            said = True
        if time.time() >= end:
            with locked(f):
                st = read_json(f) if isinstance(read_json(f), dict) else {}
                st['leases'] = [x for x in st.get('leases') or [] if x.get('pid') != pid]
                st['waiting'] = [x for x in st.get('waiting') or [] if x.get('pid') != pid]
                write_atomic(f, dumps(st))
            GPU_REFUSED.update(other[0])
            return False
        wait_poll(30)


# ---- mutex: the phone-lease mutex, the same named one phoney.py takes
class PhoneMutex:
    """Cross-process mutex serializing phone lease state mutations (Win32 named mutex or file lock)."""

    def __enter__(self):
        self.h = None
        if os.name == 'nt':
            import ctypes
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateMutexW.restype = ctypes.c_void_p
            self.k, self.h = k, k.CreateMutexW(None, False, 'Global\\claude-phone-leases')
            if self.h:
                k.WaitForSingleObject(ctypes.c_void_p(self.h), 0xFFFFFFFF)   # WAIT_ABANDONED (a killed holder) also owns it
                return self
        self.cm = locked(osp.join(kit_path('phones', create=True), '.mutex'))
        self.cm.__enter__()
        return self

    def __exit__(self, *a):
        if self.h:
            import ctypes
            self.k.ReleaseMutex(ctypes.c_void_p(self.h))
            self.k.CloseHandle(ctypes.c_void_p(self.h))
        else:
            self.cm.__exit__(*a)
