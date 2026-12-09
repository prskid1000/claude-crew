"""phoney shared helpers: processes, gate, scripts, files, the phone-lease mutex; leases, GPU and memory come from _kit.
Modules referenced for full implementations: crafty/lib/android_sdk.py and _kit.config.bird_name.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L21-126 base · L129-159 processes · L162-180 kit scripts · L183-234 files · L237-240 mutex"""
import datetime, hashlib, json, os, re, shutil, subprocess, sys, time
import os.path as osp

from _kit import cli
from _kit.config import setting
from _kit.locks import machine_lock
from _kit.paths import KIT_DIR, kit_path
from _kit.proc import kit_cmd, run_exe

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


# ---- mutex: the phone-lease mutex, the same named one phoney.py takes
def phone_mutex():
    """Cross-process mutex serializing phone lease state mutations (Win32 named mutex, else a file lock)."""
    return machine_lock('Global\\claude-phone-leases', path=osp.join(kit_path('phones', create=True), '.mutex'))
