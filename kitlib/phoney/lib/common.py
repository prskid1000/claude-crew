"""phoney shared helpers: verb errors, output, child verbs, the gate, detached starts, the phone-lease mutex; processes, files,
names, leases, GPU and memory come from _kit (os_, config, net, clock) and crafty/lib/android_sdk.py.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L20-96 base · L99-118 kit scripts · L121-135 detached starts · L138-141 mutex"""
import datetime, os, subprocess, sys, time
import os.path as osp

from _kit import cli
from _kit.clock import parse
from _kit.config import to_list as as_list   # noqa: F401 (phoney modules take as_list from here)
from _kit.locks import machine_lock
from _kit.paths import KIT_DIR, kit_path
from _kit.proc import kit_cmd, run_exe

IS_WIN, IS_MAC = os.name == 'nt', sys.platform == 'darwin'
CRAFTY_PY = osp.join(KIT_DIR, 'kitlib', 'crafty', 'crafty.py')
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
    """A stamp as naive local time ('Z' and offsets converted; no zone = local), or None when unreadable."""
    return parse(v, naive=True)


def props(o):
    """Return (key, value) pairs if o is a dict, else []."""
    return list(o.items()) if isinstance(o, dict) else []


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
    return swarm_lines(r), r.code


def created(p):
    """A sys_procs row's start time (now when the OS gave none)."""
    return p.get('Created') or datetime.datetime.now()


# ---- kit scripts: the phoney verbs (this entry), the crafty gate
def swarm(*args, timeout=LONG):
    """Run a child phoney.py command -> ExeResult (out + err kept separate)."""
    return kit_cmd('phoney', *args, timeout=timeout)


def swarm_lines(r):
    """A run's out then err lines."""
    return ((r.out or '') + ('\n' if r.out and r.err else '') + (r.err or '')).splitlines()


def show_output(r):
    """A child run's out then err lines, printed as they come."""
    for x in swarm_lines(r):
        print(x, flush=True)


def gate(*args, timeout=LONG):
    """Run crafty.py gate (memory gate) -> ExeResult."""
    return run_exe(sys.executable, ['-X', 'utf8', CRAFTY_PY, 'gate', *[str(a) for a in args]], timeout=timeout)


# ---- detached starts: a child that outlives this verb (stdout to a file, Windows job breakaway: _kit start_detached has neither)
def start_detached(path, args, cwd, log_file=None, stdout=None):
    """Spawn a detached windowless child process that survives caller exit, returning its pid; output to stdout, else log_file."""
    from _kit.proc import spawn_hidden
    if IS_WIN:
        stdout = stdout or (open(log_file, 'w') if log_file else subprocess.DEVNULL)
        kw = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT if log_file else subprocess.DEVNULL)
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
