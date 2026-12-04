"""Processes (Invoke-KitExe, Resolve-Tool, Get-Python, Get-KitHolder, Get-KitPidStart, Test-KitPid, spawn_hidden).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L9 tools · L35 windows · L81 run · L136 pids"""
import datetime, os, re, shutil, subprocess, sys

SHELLS = re.compile(r'^(pwsh|powershell|bash|sh|zsh|dash|fish|cmd|conhost|env|timeout|sudo|python\d*(\.\d+)?|py)$', re.I)   # KitShells  # ref-ok: shell names a process tree may hold


# ---- tools: results, programs on PATH, this interpreter
class ExeResult:
    """A child's result: code (127 missing, -1 timed out), out, err (trailing whitespace trimmed, as Invoke-KitExe), timed_out."""
    __slots__ = ('code', 'out', 'err', 'timed_out')

    def __init__(self, code, out, err, timed_out=False):
        self.code, self.out, self.err, self.timed_out = code, out, err, timed_out

    def __repr__(self):
        return f'ExeResult(code={self.code!r}, out={self.out!r}, err={self.err!r}, timed_out={self.timed_out!r})'


def which(*names):
    """Resolve-Tool: the first application found (Windows shims .cmd / .exe via shutil.which), else None."""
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
    """Invoke-KitExe: run a program, capture UTF-8 out / err; code 127 when missing, -1 + timed_out on timeout (tree killed).
    raw: the argument string as is (-Raw; Windows command line, else shell-split); stdin: text fed to the child (-In)."""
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
        p.communicate()
        return ExeResult(-1, '', f'{exe} timed out after {timeout} s', True)


def git(d, *args, timeout=120, input=None):
    """git -C d <args> (no -C when d is empty) -> ExeResult; -1 + timed_out on a hung git."""
    return run_exe('git', (['-C', d] if d else []) + list(args), timeout=timeout, stdin=input)


def kit_cmd(skill, *args, timeout=900):
    """$KitCmd.<skill>: another kit skill's .py entry as a child -> ExeResult (out, err as the child wrote them)."""
    import os.path as osp
    from .paths import SKILLS
    return run_exe(python_exe(), ['-X', 'utf8', osp.join(SKILLS, skill, f'{skill}.py'), *map(str, args)], timeout=timeout)


def run_probe(probe, timeout=20, key=''):
    """Invoke-KitSetupProbe: a config probe (isUp, verify, needsOwnerClickIf) -> ExeResult (code 124 on timeout).
    A list [exe, args..] or {exe, args} runs directly; a string is shell text of an older config (compatibility, logged)."""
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
    """Stop-KitProcessTree: the process and its children."""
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


def pid_start(pid):
    """Get-KitPidStart: the process start time as .NET 'o' UTC (2026-12-04T07:56:12.1234560Z; '' when gone): old and new
    processes compare the same strings during the switch."""
    import psutil
    try:
        t = datetime.datetime.fromtimestamp(psutil.Process(int(pid)).create_time(), datetime.timezone.utc)
    except (psutil.Error, ValueError, TypeError, OSError):
        return ''
    return t.strftime('%Y-%m-%dT%H:%M:%S.') + f'{t.microsecond:06d}0Z'


def pid_alive(pid, start=None):
    """Test-KitPid: the pid runs and (start given) started within 2 s of it (a reused pid is not the same process)."""
    import psutil
    try:
        p = psutil.Process(int(pid))
    except (psutil.Error, ValueError, TypeError):
        return False
    if not start:
        return True
    try:
        s0 = datetime.datetime.fromisoformat(str(start).replace('Z', '+00:00'))
        return abs(p.create_time() - s0.timestamp()) < 2
    except (ValueError, psutil.Error):
        return False


def holder():
    """Get-KitHolder: the first non-shell ancestor (the agent's host process) -> {holderPid, holderStart}."""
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
