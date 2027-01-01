"""Processes (run_exe, which, python_exe, holder, pid_start, pid_alive, kill_tree, spawn_hidden).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L11-35 tools · L38-81 windows · L84-181 run · L184-290 pids"""
import contextlib, datetime, os, re, subprocess, sys   # shutil in which(): a hook starts on every tool call

from . import clock

SHELLS = re.compile(r'^(pwsh|powershell|bash|sh|zsh|dash|fish|cmd|conhost|env|timeout|sudo|python\d*(\.\d+)?|py)$', re.I)   # KitShells  # ref-ok: shell names a process tree may hold


# ---- tools: results, programs on PATH, this interpreter
class ExeResult:
    """Completed child process result {code, out, err, timed_out} (code 127 when missing, -1 on timeout)."""
    __slots__ = ('code', 'out', 'err', 'timed_out')

    def __init__(self, code, out, err, timed_out=False):
        self.code, self.out, self.err, self.timed_out = code, out, err, timed_out

    def __repr__(self):
        return f'ExeResult(code={self.code!r}, out={self.out!r}, err={self.err!r}, timed_out={self.timed_out!r})'


def which(*names):
    """Resolve-Tool: the first application found (Windows shims .cmd / .exe via shutil.which), else None."""
    import shutil
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def python_exe():
    """Get-Python: this interpreter (never a .bat shim)."""
    return sys.executable or which('python3', 'python') or 'python'


# ---- windows: no child of the kit opens a console window (Windows)
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def has_console():
    """Windows: this process has a console its children share (a headless or hidden one too); POSIX: True (no console windows)."""
    import ctypes
    return bool(ctypes.windll.kernel32.GetConsoleCP()) if os.name == 'nt' else True


def hidden_flags(group=True, extra=0):
    """Windows creationflags of a background child: CREATE_NO_WINDOW = a hidden console its console children share. Never
    DETACHED_PROCESS (or pythonw): it voids CREATE_NO_WINDOW and every console grandchild then opens a visible window."""
    if os.name != 'nt':
        return 0
    return NO_WINDOW | (subprocess.CREATE_NEW_PROCESS_GROUP if group else 0) | extra


def spawn_hidden(argv, group=True, extra=0, **kw):
    """Start a background child with no window -> Popen (Windows: hidden_flags; POSIX: own session when group); the one helper
    for every kit background start (lint HIDDEN-WINDOW: no per-call creationflags / start_new_session elsewhere)."""
    if os.name == 'nt':
        kw['creationflags'] = hidden_flags(group, extra)
    else:
        kw.setdefault('start_new_session', group)
    return subprocess.Popen(argv, **kw)


def hide_console_children():
    """Windows: every later Popen / run / call / check_output of this process (os.popen and `from subprocess import` too) with no
    console to share gets CREATE_NO_WINDOW, so no foreground child opens a window; `_kit` import installs it, once."""
    if os.name != 'nt' or getattr(subprocess.Popen.__init__, 'kit_orig', None):
        return

    def hidden_init(self, args, *a, **kw):
        fl = kw.get('creationflags') or 0
        if len(a) < 13 and not fl & (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_CONSOLE) and not has_console():   # hidden-ok: the test
            kw['creationflags'] = fl | NO_WINDOW
        POPEN_INIT(self, args, *a, **kw)
    hidden_init.kit_orig = POPEN_INIT
    subprocess.Popen.__init__ = hidden_init


POPEN_INIT = getattr(subprocess.Popen.__init__, 'kit_orig', subprocess.Popen.__init__)   # the stdlib one (a reload keeps it)


# ---- run: a program to its end, captured
def run_exe(exe, args=(), timeout=60, cwd=None, stdin=None, env=None, raw=''):
    """Run executable capturing UTF-8 out/err; returns code 127 if missing or -1 + timed_out (tree killed) on timeout.
    raw: unsplit argument string (Windows command line, else shlex-split); stdin: text fed to the child process."""
    path = exe if os.path.isabs(exe) else which(exe)
    if not path:
        return ExeResult(127, '', f'{exe} is not on PATH')
    if raw:
        import shlex
        argv = f'"{path}" {raw}' if os.name == 'nt' else [path, *shlex.split(raw)]
    else:
        argv = [path, *map(str, args)]
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
    except OSError as e:
        return ExeResult(127, '', f'{exe}: {e}')
    try:
        out, err = p.communicate(stdin, timeout=timeout)
        return ExeResult(p.returncode, (out or '').rstrip(), (err or '').rstrip())
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        out = ''
        with contextlib.suppress(subprocess.TimeoutExpired):   # a process it left behind may hold the pipes for minutes
            out = p.communicate(timeout=5)[0]
        return ExeResult(-1, (out or '').rstrip(), f'{exe} timed out after {timeout} s', True)


def git(d, *args, timeout=120, input=None):
    """git -C d <args> (no -C when d is empty) -> ExeResult; -1 + timed_out on a hung git."""
    return run_exe('git', (['-C', d] if d else []) + list(args), timeout=timeout, stdin=input)


def git_out(d, *args, timeout=120):
    """git's stdout stripped; '' when it fails."""
    r = git(d, *args, timeout=timeout)
    return r.out.strip() if r.code == 0 else ''


def git_lines(d, *args, timeout=120):
    """git's non-blank stdout lines; [] when it fails."""
    r = git(d, *args, timeout=timeout)
    return [x for x in r.out.splitlines() if x.strip()] if r.code == 0 else []


def behind(d, base, head='HEAD', timeout=120):
    """How many commits of base head lacks; None when git cannot say (a missing ref, no repo, a hung git)."""
    n = git_out(d, 'rev-list', '--count', f'{head}..{base}', timeout=timeout)
    return int(n) if n.isdigit() else None


def merge_base(d, base='origin/main', head='HEAD', fallback='', timeout=120):
    """git merge-base head base -> sha; fallback when there is none (no fetch yet, unrelated history, a hung git)."""
    return git_out(d, 'merge-base', head, base, timeout=timeout) or fallback


KIT_ROLES = {'orch': 'bossy', 'dev': 'crafty', 'qa': 'pokey', 'env': 'envy', 'local': 'envy', 'swarm': 'phoney'}   # $KitCmd.<role>


def kit_entry(skill):
    """$KitCmd.<skill or role>: the kit entry's path, kitlib/<skill>/<skill>.py (OS separator)."""
    import os.path as osp
    from .paths import KITLIB
    skill = KIT_ROLES.get(skill, skill)
    return osp.join(KITLIB, skill, f'{skill}.py')


def kit_script(rel, *args, timeout=900):
    """A kitlib script (rel to kitlib, e.g. bossy/kitbag.py) under this python -X utf8 -> ExeResult."""
    import os.path as osp
    from .paths import KITLIB
    return run_exe(python_exe(), ['-X', 'utf8', osp.join(KITLIB, *re.split(r'[\\/]', rel)), *map(str, args)], timeout=timeout)


LOOKUP_TIMED_OUT = 'decide check lookup timed out, run again (nothing was refused or passed)'


def kit_cmd(skill, *args, timeout=900):
    """Another kit skill's .py entry (kit_entry) as a child -> ExeResult (out, err as the child wrote them)."""
    skill = KIT_ROLES.get(skill, skill)
    return kit_script(f'{skill}/{skill}.py', *args, timeout=timeout)


def run_probe(probe, timeout=20, key=''):
    """Run config readiness probe command (isUp, verify, needsOwnerClickIf) -> ExeResult (code 124 on timeout).
    Accepts list [exe, args..] or {exe, args}; legacy shell strings run via shell compatibility mode and log a note."""
    if isinstance(probe, dict):
        exe, args = probe.get('exe') or '', list(probe.get('args') or [])
    elif isinstance(probe, (list, tuple)):
        exe, args = (str(probe[0]), list(probe[1:])) if probe else ('', [])
    else:
        from . import log
        log.write_log('calls', 'probe', {'note': f'probe still shell text: {key or "?"}'})
        exe, args = which('pwsh', 'powershell') or 'pwsh', ['-NoProfile', '-Command', str(probe or '')]   # ref-ok: a string probe in a settings layer is PowerShell text
    if not exe:
        return ExeResult(127, '', 'empty probe')
    r = run_exe(exe, args, timeout=timeout)
    return ExeResult(124, '', r.err, True) if r.timed_out else r


# ---- pids: trees, start times, holders
def kill_tree(pid):
    """Terminate process pid and all descendant processes."""
    import psutil
    try:
        root = psutil.Process(pid)
        for c in root.children(recursive=True) + [root]:
            try:
                c.kill()
            except psutil.Error:
                pass
    except psutil.Error:
        pass


_JOB = []   # this process's job object handle (Windows), made once


def children_end_with_me(on=True):
    """Windows: while on, every process this one starts from now on, and theirs, ends when it ends, however it ends (a job object closed
    by the OS; a child started with CREATE_BREAKAWAY_FROM_JOB stays out). True when set. POSIX: False, the caller's own signal handling ends them."""
    if os.name != 'nt':
        return False
    import ctypes
    from ctypes import wintypes as w

    class Limits(ctypes.Structure):   # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [('times', ctypes.c_longlong * 2), ('flags', w.DWORD), ('ws', ctypes.c_size_t * 2), ('active', w.DWORD), ('affinity', ctypes.c_size_t),
                    ('prio', w.DWORD), ('sched', w.DWORD), ('io', ctypes.c_ulonglong * 6), ('mem', ctypes.c_size_t * 4)]
    k32 = ctypes.WinDLL('kernel32') if os.name == 'nt' else None   # the other OSes returned above
    k32.CreateJobObjectW.restype = k32.GetCurrentProcess.restype = w.HANDLE
    if not _JOB:
        if not on:
            return False
        h = k32.CreateJobObjectW(None, None)
        if not h or not k32.AssignProcessToJobObject(w.HANDLE(h), w.HANDLE(k32.GetCurrentProcess())):
            return False
        _JOB.append(h)
    lim = Limits(flags=0x800 | (0x2000 if on else 0))   # BREAKAWAY_OK, KILL_ON_JOB_CLOSE
    return bool(k32.SetInformationJobObject(w.HANDLE(_JOB[0]), 9, ctypes.byref(lim), ctypes.sizeof(lim)))


def pid_start(pid):
    """Return process start time formatted as UTC ISO-8601 with 100 ns precision ('...0Z'), or '' when absent."""
    import psutil
    try:
        t = datetime.datetime.fromtimestamp(psutil.Process(int(pid)).create_time(), datetime.timezone.utc)
    except (psutil.Error, ValueError, TypeError, OSError):
        return ''
    return t.strftime('%Y-%m-%dT%H:%M:%S.') + f'{t.microsecond:06d}0Z'


def pid_alive(pid, start=None):
    """Return True if pid is running and (when start given) started within 2 s of start (guards against PID reuse); no psutil, or a
    read it was refused: the OS says whether it runs, its start unchecked (a failed read proves no death)."""
    try:
        import psutil
    except ImportError:
        return _pid_runs(pid)
    try:
        p = psutil.Process(int(pid))
        if not start:
            return True
        s0 = clock.parse(start)
        return s0 is not None and abs(p.create_time() - s0.timestamp()) < 2
    except (psutil.NoSuchProcess, ValueError, TypeError):
        return False
    except (psutil.Error, OSError):
        return _pid_runs(pid)


def _pid_runs(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if os.name == 'nt':
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        code = ctypes.c_ulong()
        ok = bool(h) and k32.GetExitCodeProcess(h, ctypes.byref(code))
        if h:
            k32.CloseHandle(h)
        return bool(ok) and code.value == 259   # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def holder():
    """Walk ancestors to find first non-shell host process -> {holderPid, holderStart}."""
    import psutil
    try:
        p = psutil.Process(os.getpid())
        for _ in range(12):
            q = p.parent()
            if not q:
                break
            if not SHELLS.match(re.sub(r'\.exe$', '', q.name(), flags=re.I)):
                return {'holderPid': q.pid, 'holderStart': pid_start(q.pid)}
            p = q
    except psutil.Error:
        pass
    return {'holderPid': None, 'holderStart': ''}
