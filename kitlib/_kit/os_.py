"""OS helpers for Windows, Linux, macOS: temp files, processes, spend,
dir links, node_modules, tools, prose, detached starts, auth. Processes by pid: proc.py (pid_start, pid_alive, kill_tree, holder).
Process rows keep the old keys (Id, ParentId, Name, CommandLine, Path, WorkingSet, Created, Private, Cpu) so callers read
the same names. Each def names its old function.
Sections: L20-115 files · L118-199 watch · L202-375 processes · L378-443 spend · L446-602 links · L605-679 tools · L682-723 env ·
  L726-795 flagged
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import contextlib, datetime, json, os, re, subprocess, sys, time   # base64, hashlib, shutil, uuid: where used, the hooks load this file
import os.path as osp

from . import paths
from .config import conf, setting
from .proc import python_exe, run_exe, spawn_hidden, which

IS_WINDOWS = os.name == 'nt'                    # $KitIsWindows
IS_MAC = sys.platform == 'darwin'               # $KitIsMac
PROC_MEMO = None   # $script:KitProcMemo: status.sweep_memo() sets {} -> the first full process scan serves the sweep


# ---- files: kit temp, copies with the fewest writes
def temp_dir():
    """Return scratch directory path under `<runtime>/tmp`, never the OS temp directory (lint ARCH-TEMP)."""
    return paths.kit_path('tmp', create=True)


def new_temp_file(extension='.tmp'):
    """Create empty temporary file `kit-<pid>-<8 hex><ext>` in temp_dir() and return its path."""
    import uuid
    f = osp.join(temp_dir(), f'kit-{os.getpid()}-{uuid.uuid4().hex[:8]}{extension}')
    open(f, 'w', encoding='utf-8').close()
    return f


def _sha1(f):
    import hashlib
    h = hashlib.sha1()
    with open(f, 'rb') as fh:
        for b in iter(lambda: fh.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def copy_file(src, dst, peers=()):
    """Copy-KitFile: dst already equal (size + SHA1) -> 'same'; an equal file among peers -> hard link 'linked'; else 'copied'.
    dst is removed first, never written through a link."""
    import shutil
    n, memo = osp.getsize(src), {}

    def eq(f):
        if 'h' not in memo:
            memo['h'] = _sha1(src)
        return _sha1(f) == memo['h']
    if osp.isfile(dst) and osp.getsize(dst) == n and eq(dst):
        return 'same'
    if osp.lexists(dst):
        os.remove(dst)
    for p in [p for p in peers or () if p and p != dst and osp.isfile(p) and osp.getsize(p) == n]:
        if not eq(p):
            continue
        try:
            os.link(p, dst)
            return 'linked'
        except OSError:
            pass
    shutil.copyfile(src, dst)
    shutil.copystat(src, dst)
    return 'copied'


def exe_name(name):
    """Get-ExeName: name + .exe on Windows."""
    return f'{name}.exe' if IS_WINDOWS else name


def tree_size(p):
    """Bytes of a file, or of every file under a folder (an unreadable file counts 0)."""
    if osp.isfile(p):
        return osp.getsize(p)
    n, todo = 0, [p]
    while todo:
        try:
            with os.scandir(todo.pop()) as es:
                for e in es:   # the folder listing already holds each size on Windows: no call per file
                    try:
                        if not e.is_dir():
                            n += e.stat().st_size
                        elif not _is_link(e.path):
                            todo.append(e.path)
                    except OSError:
                        pass
        except OSError:
            pass
    return n


def walk(top):
    """os.walk top-down (prune the folder list to skip some) that never enters or lists a folder link: a junction to a parent has no end."""
    todo = [top]
    while todo:
        d, dirs, files = todo.pop(), [], []
        try:
            with os.scandir(d) as es:
                for e in es:
                    try:
                        sub = e.is_dir()
                    except OSError:   # a link to itself: no folder, as os.walk
                        sub = False
                    if not sub:
                        files.append(e.name)
                    elif not _is_link(e.path):
                        dirs.append(e.name)
        except OSError:
            continue
        yield d, dirs, files
        todo += [osp.join(d, x) for x in reversed(dirs)]


# ---- watch: local waits wake on a folder change or a process exit (owner 2026-12-09, note kit-waits-state-writes-event-2)
class DirWatch:
    """Change waits on folders (Windows FindFirstChangeNotificationW: a name, size or write change; subtree off) and process exits.
    wait(cap) -> the indexes that fired (folders, then pids), [] at the cap. Elsewhere, or a folder or pid that cannot be watched:
    every index at the cap (callers re-read). names: a name change only (a temp write + rename lands; a growing log beside it does not wake)."""

    def __init__(self, dirs, pids=(), names=False):
        self.n, self.h, self.nd = len(dirs) + len(pids), [], 0
        if os.name != 'nt': return   # noqa: E701 (lint ARCH-PLATFORM reads one line); other OS: timed checks (wait)
        import ctypes
        self.k = ctypes.WinDLL('kernel32', use_last_error=True)
        self.k.FindFirstChangeNotificationW.restype = self.k.OpenProcess.restype = ctypes.c_void_p
        self.k.FindNextChangeNotification.argtypes = self.k.FindCloseChangeNotification.argtypes = self.k.CloseHandle.argtypes = [ctypes.c_void_p]
        try:   # a raise mid-way closes the handles already open
            for d in dirs:
                os.makedirs(d, exist_ok=True)
                h = self.k.FindFirstChangeNotificationW(ctypes.c_wchar_p(d), False, 0x1 if names else 0x1 | 0x8 | 0x10)
                if not h or h == ctypes.c_void_p(-1).value:
                    self.close()
                    return
                self.h.append(h)
                self.nd += 1
            for p in pids:
                h = self.k.OpenProcess(0x100000, False, int(p))   # SYNCHRONIZE: signalled when the process ends
                if h:
                    self.h.append(h)
                else:   # ended or not ours: the caller's ready() sees it; the folders stay watched
                    self.n -= 1
        except BaseException:
            self.close()
            raise
        self.arr = (ctypes.c_void_p * self.n)(*self.h)

    def wait(self, cap):
        """Block until a folder changes, a process ends or cap seconds pass."""
        if not self.h:
            time.sleep(cap)
            return list(range(self.n))
        t0 = time.perf_counter()
        r = self.k.WaitForMultipleObjects(self.n, self.arr, False, int(cap * 1000))
        if 0 <= r < self.n:
            if r < self.nd:
                self.k.FindNextChangeNotification(self.arr[r])
            else:   # an ended process stays signalled: reported once, then no longer waited on
                import ctypes
                self.k.CloseHandle(self.h.pop(r))
                self.n -= 1
                self.arr = (ctypes.c_void_p * self.n)(*self.h)
            return [r]
        if r != 0x102:   # WAIT_FAILED: timed waits from now on
            self.close()
            return list(range(self.n))
        time.sleep(max(0.0, cap - (time.perf_counter() - t0)))   # the cut ms and a tick-early wake: caller's ready() would spin until its end
        return []

    def close(self):
        for i, h in enumerate(self.h):
            (self.k.FindCloseChangeNotification if i < self.nd else self.k.CloseHandle)(h)
        self.h = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def wait_change(ready, dirs, seconds, poll, pids=(), backstop=30.0, names=True, min_gap=0.0):
    """Wait-KitChange: ready() on each change of dirs, an exit of pids, every backstop s (a missed event) and at the end -> its last value.
    No event source (another OS, a folder that cannot be watched): ready() every poll s. KIT_POLL_MS (the tests' fake clock) caps both.
    names (default): name changes only, as kit state writes are temp + rename (kit-admin.md "Shapes"). min_gap: s between two checks
    (a costly ready() on a busy shared folder)."""
    until = time.time() + seconds
    ms = os.environ.get('KIT_POLL_MS')
    with DirWatch(dirs, pids, names) as w:   # armed before the first check: a change between check and wait still wakes it
        while True:
            got, last = ready(), time.time()
            left = until - last
            if got or left <= 0:
                return got
            if w.wait(min(left, int(ms) / 1000 if ms else backstop if w.h else poll)) and w.h:
                time.sleep(min(max(0.1, min_gap - (time.time() - last)), max(0.0, until - time.time())))   # debounce: one temp write + rename


# ---- processes: CPU, snapshots, rows, TCP, stop
def _ps_elapsed(e):
    """ConvertFrom-PsElapsed: ps etime [[dd-]hh:]mm:ss -> start datetime, None when malformed."""
    if not re.fullmatch(r'(\d+-)?(\d+:){1,2}\d+', e or ''):
        return None
    d = 0
    if m := re.match(r'^(\d+)-(.*)$', e):
        d, e = int(m.group(1)), m.group(2)
    s = 0
    for x in e.split(':'):
        s = s * 60 + int(x)
    return datetime.datetime.now() - datetime.timedelta(seconds=s + 86400 * d)


def sys_procs(name='', no_command_line=False):
    """Get-SysProcs: [{Id, ParentId, Name, CommandLine, Path, WorkingSet, Created, Private, Cpu}]; name = a regex on Name
    (case-insensitive, like -match). no_command_line: faster, no CommandLine. Under a sweep memo one full scan serves all."""
    pm = PROC_MEMO
    flt = (lambda rows: [r for r in rows if re.search(name, str(r['Name'] or ''), re.I)]) if name else list
    if pm is not None and pm.get('all') is not None:
        return flt(pm['all'])
    if pm is not None:
        no_command_line = False
    rows = []
    try:
        import psutil   # every platform when present: stable create_time and cpu_times (the sweep's CPU keys)
    except ImportError:
        psutil = None
    if psutil is not None:
        if IS_WINDOWS:   # psutil keeps a pid's name and path between scans and only its ppid call notices a reused pid
            getattr(psutil.process_iter, 'cache_clear', lambda: None)()
        native = IS_WINDOWS and sys.maxsize > 2 ** 32   # psutil reads the whole process list again for each protected process (160 of 560: 5 s a scan)
        was = _nt_procs() if native else {}
        attrs = ['pid', 'name'] + ([] if native else ['memory_info', 'create_time', 'ppid']) + ([] if no_command_line else ['cmdline', 'exe'] + ([] if native else ['cpu_times']))
        infos = [p.info for p in psutil.process_iter(attrs, ad_value=None)]
        now = _nt_procs() if native else {}
        for i in infos:
            if native:
                a, b = was.get(i['pid']), now.get(i['pid'])
                if not a or not b or a['start'] != b['start']:
                    continue   # started or ended during the scan, maybe a reused pid
                rows.append({'Id': i['pid'], 'ParentId': b['ppid'], 'Name': i.get('name') or '',
                             'CommandLine': subprocess.list2cmdline(i['cmdline']) if i.get('cmdline') else None, 'Path': i.get('exe'),
                             'WorkingSet': float(b['ws']),
                             'Created': datetime.datetime.fromtimestamp((b['start'] - 116444736000000000) / 1e7) if b['start'] else None,
                             'Private': float(b['private']), 'Cpu': b['cpu']})
                continue
            mi, ct = i.get('memory_info'), i.get('cpu_times')
            cl, n = i.get('cmdline'), i.get('name') or ''
            if not IS_WINDOWS and len(n) >= 15 and cl and osp.basename(cl[0]).startswith(n):
                n = osp.basename(cl[0])   # Linux comm is cut at 15 chars (as in the ps branch)
            rows.append({'Id': i['pid'], 'ParentId': i.get('ppid') or 0, 'Name': n,
                         'CommandLine': (subprocess.list2cmdline(cl) if IS_WINDOWS else ' '.join(cl)) if cl else None, 'Path': i.get('exe'),
                         'WorkingSet': float(mi.rss) if mi else 0.0,
                         'Created': datetime.datetime.fromtimestamp(i['create_time']) if i.get('create_time') else None,
                         'Private': float(getattr(mi, 'private', 0) or 0) if mi else 0.0,
                         'Cpu': (ct.user + ct.system) if ct else None})
    else:
        names = {}
        r = run_exe('ps', ['-A', '-o', 'pid=', '-o', 'comm='], 30)
        for l in r.out.splitlines():
            if m := re.match(r'^\s*(\d+)\s+(.*)$', l):
                names[int(m.group(1))] = osp.basename(m.group(2).strip())
        r = run_exe('ps', ['-A', '-o', 'pid=', '-o', 'ppid=', '-o', 'rss=', '-o', 'etime=', '-o', 'args='], 30)
        for l in r.out.splitlines():
            m = re.match(r'^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s?(.*)$', l)
            if not m:
                continue
            pid, cl = int(m.group(1)), m.group(5)
            n, exe = str(names.get(pid, '')), osp.basename((cl.split() or [''])[0])
            if len(n) >= 15 and exe.startswith(n):
                n = exe
            rows.append({'Id': pid, 'ParentId': int(m.group(2)), 'Name': n, 'CommandLine': cl, 'Path': (cl.split() or [''])[0],
                         'WorkingSet': float(m.group(3)) * 1024, 'Created': _ps_elapsed(m.group(4)), 'Private': float(m.group(3)) * 1024, 'Cpu': None})
    if pm is not None:
        pm['all'] = rows
    return flt(rows)


def proc_starts():
    """{pid: (start (epoch s), name)} of every process; Windows by one system call (psutil opens each process: 3-4 s for 400)."""
    if IS_WINDOWS and sys.maxsize > 2 ** 32:
        return {pid: (r['start'] / 1e7 - 11644473600, r['name']) for pid, r in _nt_procs().items()}
    import psutil
    return {p.pid: (p.info['create_time'] or 0, p.info['name'] or '') for p in psutil.process_iter(['create_time', 'name'])}


def private_rows():
    """Every process as [(pid, name, private bytes, start)]; resident memory where the OS names no private one."""
    if not IS_WINDOWS or sys.maxsize < 2 ** 32:
        rows, exact = sys_procs(no_command_line=True), 'psutil' in sys.modules   # ps tells the elapsed time: a start from it moves every pass
        return [(p['Id'], p['Name'], p['Private'] or p['WorkingSet'], str(p['Created'] or '') if exact else '') for p in rows]
    return [(pid, r['name'], r['private'], str(r['start'])) for pid, r in _nt_procs().items()]


def _nt_procs():
    """64-bit Windows: {pid: {ppid, name, ws, private, start (FILETIME), cpu (s)}} of every process, by one system call (9 ms for 390)."""
    import ctypes, struct
    nt = ctypes.WinDLL('ntdll') if os.name == 'nt' else None  # callers ask on Windows only
    size, need, ask = 1 << 20, ctypes.c_ulong(), nt.NtQuerySystemInformation
    for _ in range(5):   # the list may grow between two calls
        b = ctypes.create_string_buffer(size)
        rc = ask(5, b, size, ctypes.byref(need))   # SystemProcessInformation: a chain of SYSTEM_PROCESS_INFORMATION (64-bit offsets)
        if not rc:
            break
        size = max(size, need.value) + (1 << 16)
    else:
        raise OSError(f'NtQuerySystemInformation: {rc & 0xffffffff:#x}')
    out, at, step = {}, 0, 1
    while step:   # flow: the last entry's step is 0
        step, = struct.unpack_from('<I', b, at)
        start, user, kernel, chars, name, pid, ppid = struct.unpack_from('<qqqH6xQ8xQQ', b, at + 32)
        ws, private = struct.unpack_from('<Q48xQ', b, at + 144)
        out[pid] = {'ppid': ppid, 'name': ctypes.wstring_at(name, chars // 2) if name else '', 'ws': ws, 'private': private, 'start': start,
                    'cpu': (user + kernel) / 1e7}
        at += step
    return out


def proc_snap():
    """Capture single process tree memory snapshot -> {procs: {pid: bytes}, kids: {ppid: [pid]}, names: {pid: name}}."""
    snap = {'procs': {}, 'kids': {}, 'names': {}}
    rows = sys_procs(no_command_line=True)
    born = {p['Id']: p.get('Created') for p in rows}
    for p in rows:
        snap['procs'][p['Id']] = p['WorkingSet']
        snap['names'][p['Id']] = p['Name']
        up, at = born.get(p['ParentId']), p.get('Created')
        # older than its "parent": a reused parent pid (2 s: ps gives whole seconds, as proc.pid_alive)
        if not (up and at and up.timestamp() - at.timestamp() > 2):
            snap['kids'].setdefault(p['ParentId'], []).append(p['Id'])
    return snap


def tree_gb(root, snap=None):
    """Sum working set in GB of pid and all descendant processes (safe against PID reuse / cycles)."""
    snap = snap or proc_snap()
    total, stack, seen = 0.0, [int(root)], set()
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        total += snap['procs'].get(node, 0)
        stack.extend(snap['kids'].get(node, ()))
    return total / (1 << 30)


def tcp_rows():
    """TCP connections by psutil (netstat's state words are translated, Mac has none) -> [{LocalPort, RemoteAddress, RemotePort,
    State ('LISTENING', 'ESTABLISHED', ...), OwningProcess}]."""
    import socket
    import psutil
    try:
        cons = [(c, c.pid) for c in psutil.net_connections(kind='tcp')]
    except psutil.AccessDenied:   # macOS without root: the processes this user may read
        cons = []
        for p in psutil.process_iter():
            with contextlib.suppress(psutil.Error):
                cons += [(c, p.pid) for c in p.net_connections(kind='tcp')]
    return [{'LocalPort': c.laddr.port, 'RemoteAddress': c.raddr.ip if c.raddr else ('::' if c.family == socket.AF_INET6 else '0.0.0.0'),
             'RemotePort': c.raddr.port if c.raddr else 0, 'State': 'LISTENING' if c.status == psutil.CONN_LISTEN else str(c.status),
             'OwningProcess': int(pid or 0)} for c, pid in cons if c.laddr]


def stop_process(pid):
    """Stop-SysProcess: kill one process (no error when gone); a sweep's snapshot is scanned again."""
    import psutil
    try:
        psutil.Process(int(pid)).kill()
    except (psutil.Error, ValueError, TypeError):
        pass
    if PROC_MEMO:
        PROC_MEMO['all'] = None


# ---- spend: a transcript's token use
USAGE_RX = [re.compile(rf'"{k}":(\d+)') for k in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'ephemeral_1h_input_tokens')]


def usage_vector(line):
    """A transcript line's usage [in, out, cache read, cache write, 1 h cache write] by regex (no JSON parse; 0 when absent)."""
    return [int(m.group(1)) if (m := rx.search(line)) else 0 for rx in USAGE_RX]


def _spend_lines(t):
    """Read-KitSpendLines: the newest line with message.usage -> {spend, model}."""
    for l in reversed(t):
        if '"usage"' not in l:
            continue
        try:
            o = json.loads(l)
        except ValueError:
            continue
        u = ((o.get('message') or {}) if isinstance(o, dict) else {}).get('usage')
        if not u:
            continue
        return {'spend': int(sum(int(u.get(k) or 0) for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens'))),
                'model': str(o['message'].get('model') or '')}
    return None


def spend(file):
    """Read transcript token/spend usage from tail (512 KB, then 8 MB) -> {spend, model}, estimating from bytes if absent."""
    if not file or not osp.isfile(file):
        return None
    r, t, whole = None, [], False
    for cap in (512 << 10, 8 << 20):
        with open(file, 'rb') as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            n = min(size, cap)
            fh.seek(-n, os.SEEK_END)
            b = fh.read(n)
        whole = n >= size
        t = re.split(r'\r?\n', b.decode('utf-8', errors='replace'))[0 if whole else 1:]   # a cut tail's first line is partial
        r = _spend_lines(t)
        if r or whole:
            break
    if r:
        return r
    a = t if whole else []
    if not a:
        return None
    start = 0
    for i in range(len(a) - 1, -1, -1):
        if '"subtype":"compact_boundary"' in a[i]:
            start = i + 1
            break
    est = sum(len(x.encode('utf-8')) for x in a[start:])
    return {'spend': int(est / 4), 'model': '', 'estimated': True} if est > 0 else None


def memo(cache, key, ttl_sec, getter, keep_none=False):
    """Memoize getter() result per cache key while younger than ttl_sec (None cached only with keep_none)."""
    c = cache.get(key)
    if c and time.time() - c['at'] < ttl_sec:
        return c['v']
    res = getter()
    if res is not None or keep_none:
        cache[key] = {'at': time.time(), 'v': res}
    return res


# ---- links: dir links, node_modules link farms
def dir_link(path, target):
    """New-DirLink: a junction on Windows, else a symlink. Made without cmd, which misreads a '/', '&' or '%' in a path; a missing target raises."""
    if os.name == 'nt':
        import _winapi
        try:
            _winapi.CreateJunction(osp.abspath(target), osp.abspath(path))
        except OSError as e:
            raise OSError(f'New-DirLink: {path} -> {target} failed: {e}') from e
    else:
        os.symlink(target, path, target_is_directory=True)


def remove_dir_link(path):
    """Remove-DirLink: the link only, never its target's content; none there: nothing to do; one that stays raises."""
    path = osp.abspath(path)
    if osp.lexists(path):
        (os.rmdir if IS_WINDOWS else os.unlink)(path)


def _is_link(p):
    return osp.islink(p) or (IS_WINDOWS and _is_junction(p))


def _is_junction(p):
    try:
        return os.path.isjunction(p) if hasattr(os.path, 'isjunction') else bool(os.lstat(p).st_file_attributes & 0x400 and not osp.islink(p))
    except (OSError, AttributeError):
        return False


def _link_target(p):
    x = os.readlink(p)
    x = re.sub(r'^\\\\\?\\', '', x)
    if not osp.isabs(x):
        x = osp.abspath(osp.join(osp.dirname(p), x))
    return x.rstrip('\\/')


def set_node_modules(to, from_, src_root='', wt_root=''):
    """Set-NodeModules: to = a link to from_; when from_ holds links into src_root (workspace packages), a link farm instead whose
    such links point at the worktree's copy (wt_root) -> True when changed (a farm of the same two gets the packages it lacks). Marker .kit-farm.json = '<from>|<wtRoot>'."""
    import shutil
    norm = lambda x: osp.abspath(x).rstrip('\\/')
    to, from_, src_root, wt_root = norm(to), norm(from_), norm(src_root), norm(wt_root)
    in_src = lambda x: x.lower().startswith((src_root + os.sep).lower()) or x.lower().startswith((src_root + '/').lower())
    ls = lambda d: [osp.join(d, n) for n in (os.listdir(d) if osp.isdir(d) else [])]
    entries = ls(from_)
    ws = []
    for e in entries:
        if _is_link(e) and in_src(_link_target(e)):
            ws.append(e)
        elif osp.basename(e).startswith('@') and not _is_link(e) and osp.isdir(e):
            ws += [c for c in ls(e) if _is_link(c) and in_src(_link_target(c))]
    mk = (lambda p, t: dir_link(p, t)) if IS_WINDOWS else (lambda p, t: os.symlink(t, p, target_is_directory=True))
    exists = osp.lexists(to)
    marker, want = osp.join(to, '.kit-farm.json'), f'{from_}|{wt_root}'
    ours = False
    if exists and not _is_link(to) and osp.isfile(marker):
        with open(marker, encoding='utf-8-sig') as fh:
            ours = fh.read().strip() == want
    if not ws and ours:
        return False   # the source is being installed: its farm stays
    if not ws:
        if exists and _is_link(to) and _link_target(to) == from_:
            return False
        if exists:
            remove_node_modules(to)
        dir_link(to, from_)
        return True
    if exists and not ours:
        remove_node_modules(to)
    os.makedirs(to, exist_ok=True)
    new = []

    def add(e, dest):
        if osp.lexists(dest):
            return
        new.append(dest)
        if _is_link(e):
            x = _link_target(e)
            if in_src(x):
                m = wt_root + x[len(src_root):]
                if osp.exists(m):
                    x = m
            mk(dest, x)
        elif osp.isdir(e):
            mk(dest, e)
        else:
            shutil.copy2(e, dest)
    for e in entries:
        dest = osp.join(to, osp.basename(e))
        if osp.basename(e).startswith('@') and not _is_link(e) and osp.isdir(e):
            os.makedirs(dest, exist_ok=True)
            for c in ls(e):
                add(c, osp.join(dest, osp.basename(c)))
        else:
            add(e, dest)
    if not ours:
        with open(marker, 'w', encoding='utf-8') as fh:
            fh.write(want + '\n')
    return not ours or bool(new)


def remove_node_modules(path):
    """Remove-NodeModules: a link -> unlinked; a link farm -> its links, @scope folders and files removed; a real folder inside
    -> raises, nothing deleted."""
    if not osp.lexists(path):
        return
    if _is_link(path):
        remove_dir_link(path)
        return
    unlink = (lambda x: os.rmdir(x)) if IS_WINDOWS else remove_dir_link
    kids = [osp.join(path, n) for n in os.listdir(path)]

    def no(x, why):
        raise OSError(f'Remove-NodeModules: {x} {why} - {path} is not a link farm, nothing deleted')
    for c in kids:
        if osp.isdir(c) and not _is_link(c):
            if not osp.basename(c).startswith('@'):
                no(c, 'is a real folder')
            real = [g for g in (osp.join(c, n) for n in os.listdir(c)) if not _is_link(g)]
            if real:
                no(real[0], 'is not a link')
    for c in kids:
        if _is_link(c):
            unlink(c)
        elif osp.isdir(c):
            for g in (osp.join(c, n) for n in os.listdir(c)):
                if _is_link(g):
                    unlink(g)
                else:
                    raise OSError(f'Remove-NodeModules: {g} is not a link, not deleted')
            os.rmdir(c)
        else:
            os.remove(c)
    os.rmdir(path)


def dir_links(d, depth=4):
    """Get-DirLinks: directory links (junctions / symlinks to folders) under d, depth levels deep -> [path]."""
    out, base = [], osp.abspath(d)

    def walk(p, lvl):
        try:
            names = os.listdir(p)
        except OSError:
            return
        for n in names:
            c = osp.join(p, n)
            if _is_link(c):
                if osp.isdir(c):
                    out.append(c)
            elif osp.isdir(c) and lvl < depth:
                walk(c, lvl + 1)
    walk(base, 0)
    return out


# ---- tools: programs, prose check, detached starts
def resolve_tool(*names):
    """Resolve-Tool: the first application found among names, else None (= proc.which)."""
    return which(*names)


PROSE_UNRUN = 'prose check did not finish'   # a finding, never a silent pass: the child crashed or ran out of time


def prose_unrun(found):
    """The refusal of a text no check judged, or '': a rewrite or --prose-ok is no answer to that."""
    return next((f'{f}: nothing was judged, run it again' for f in map(str, found or []) if f.startswith(PROSE_UNRUN)), '')


def prose_check(kind, text='', path='', warn_skip=False, target='', code_only=False, drop=''):
    """Validate markdown prose via `kitbag.py prose --kind <kind> --json` and return filtered findings (printing warnings)."""
    def skip(why):
        if warn_skip:
            print(f'WARNING: [prose] {kind}: not checked: {why} (kitbag.py prose --kind {kind})', file=sys.stderr)
        return []
    kt = osp.join(conf().kit, 'kitlib', 'bossy', 'kitbag.py')
    if not osp.isfile(kt):
        return skip(f'kitbag.py not found ({kt})')
    tmp = None
    if not path:
        import uuid
        tmp = osp.join(temp_dir(), f'kit-prose-{os.getpid()}-{uuid.uuid4().hex[:6]}.md')
        with open(tmp, 'w', encoding='utf-8', newline='') as fh:
            fh.write(text or '')
        path = tmp
    cx = (['--target', target] if target else []) + (['--code-only'] if code_only else [])
    try:
        r = run_exe(python_exe(), ['-X', 'utf8', kt, 'prose', '--kind', kind, path, '--json', *cx], 120)
        try:
            res = json.loads(r.out) if r.out.strip() else None
        except ValueError:
            res = None
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
    if not res:
        why = f"kitbag.py prose gave no JSON (exit {r.code}: {(r.err.splitlines() or ['no output'])[-1][-300:]})"
        if r.code == 2 and re.search(r'--kind .* unknown.*; use --kind <[^>]', r.err):   # an unlisted kind; an empty kind list = templates.md unread
            return skip(why)
        print(f'WARNING: [prose] {kind}: {PROSE_UNRUN}: {why}', file=sys.stderr)
        return [f'{PROSE_UNRUN}: {why}']
    found = [f for f in (res.get('findings') or []) if f and not (drop and re.search(drop, str(f), re.I))]
    for f in found:
        print(f'WARNING: [prose] {kind}: {f} (templates.md "Writing standards": rewrite, nothing was cut)', file=sys.stderr)
    return found


def start_detached(file_path, args=(), cwd=None, log='', stdout=None, breakaway=False, env=None):
    """Start a detached background process surviving caller exit -> pid. Output: stdout (an open file or DEVNULL), else log
    (stderr too), else none on Windows and a temp log on POSIX; breakaway: leave the caller's Windows job when it allows."""
    cwd, argv = cwd or os.getcwd(), [file_path, *map(str, args)]
    if os.name == 'nt' or stdout is not None:
        out = subprocess.DEVNULL if stdout is None and not log else stdout or open(log, 'w')
        err = subprocess.STDOUT if log or os.name != 'nt' else subprocess.DEVNULL

        def go(extra=0):
            return spawn_hidden(argv, extra=extra, cwd=cwd, close_fds=True, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=env).pid
        if breakaway:
            with contextlib.suppress(OSError):
                return go(0x01000000)   # CREATE_BREAKAWAY_FROM_JOB; a job without breakaway rights refuses it
        return go()
    if not log:
        log = osp.join(temp_dir(), f'kit-bg-{osp.splitext(osp.basename(file_path))[0]}-{os.getpid()}.log')
    script = 'cd "$1" || exit 1; log=$2; shift 2; s=; command -v setsid >/dev/null 2>&1 && s=setsid; $s nohup "$@" >"$log" 2>&1 </dev/null &'
    p = subprocess.Popen(['/bin/sh', '-c', script, 'sh', cwd, log, file_path, *map(str, args)], env=env)
    p.wait()
    return p.pid


# ---- env: agent id, test-traffic mark, auth headers, worktree roots, origin host
def agent_id(default=''):
    """This process's agent: CLAUDE_AGENT, else KIT_AGENT (a kit script's caller), else default."""
    return os.environ.get('CLAUDE_AGENT') or os.environ.get('KIT_AGENT') or default


def test_mark():
    """Build testTraffic request mark {id, headers, ua}, or None when testTraffic.mark is false."""
    if setting('testTraffic.mark', True) is False:
        return None
    i = '/'.join(x for x in (os.environ.get('KIT_RUN'), agent_id()) if x) or 'main'
    i = re.sub(r'[^\w./-]', '-', i)
    hn = str(setting('testTraffic.header', 'X-Kit-Test'))
    if not re.fullmatch(r'[A-Za-z0-9-]+', hn):
        hn = 'X-Kit-Test'
    return {'id': i, 'headers': {hn: i}, 'ua': f"Mozilla/5.0 Python/{sys.version.split()[0]} {setting('testTraffic.userAgent', 'kit-test')} ({i})"}


def auth(env, kind='bearer'):
    """Build HTTP Authorization header dict from env var <env> (bearer | token | basic), or {} when unset."""
    t = os.environ.get(env or '')
    if not t:
        return {}
    if kind == 'basic':
        import base64
        return {'Authorization': 'Basic ' + base64.b64encode((t if ':' in t else f':{t}').encode('utf-8')).decode('ascii')}
    return {'Authorization': f'token {t}' if kind == 'token' else f'Bearer {t}'}


def wt_root_for(repo):
    """Resolve worktree root for `wt new` (using `.kit-worktrees` for the kit repo when parent dirs hold CLAUDE.md/AGENTS.md)."""
    c = conf()
    fp = lambda x: osp.abspath(x).rstrip('\\/')
    root = (c.worktree_roots or [''])[0]
    ws = fp(c.workspace)
    if root and fp(repo).lower() == fp(c.kit).lower():
        up = fp(root)
        while len(up) > len(ws) and up.lower().startswith(ws.lower()):
            if osp.exists(osp.join(up, 'CLAUDE.md')) or osp.exists(osp.join(up, 'AGENTS.md')):
                return paths.wt_kit_root(c.kit)
            up = osp.dirname(up)
    return root


# ---- flagged: link files, LAN addresses, backup seal, the permission-skip flag (hash: paths.hash_text, cred*: secret_store)
def link_files(src, to, release=False, move=False):
    """_kit/os_.py linkfiles: src's files into to as hard links (copies where links fail). release: links to src's own files (no
    app.aot); else to one copy per SHA1 in <to>/../_lib (move: taken from src), listed in <to>/.libs.json."""
    import shutil
    store, mp = osp.join(osp.dirname(osp.abspath(to)), '_lib'), {}
    for root, _, names in os.walk(src):
        for n in names:
            f = osp.join(root, n)
            rel = osp.relpath(f, src)
            if release and rel == 'app.aot':
                continue
            dst, s = osp.join(to, rel), f
            os.makedirs(osp.dirname(dst), exist_ok=True)
            if not release:
                h = _sha1(f).upper()
                s = osp.join(store, h + osp.splitext(n)[1])
                mp[rel] = h
                if not osp.exists(s):
                    os.makedirs(store, exist_ok=True)
                    part = f'{s}.{os.getpid()}.tmp'   # a killed build never leaves a cut file under the final name
                    (shutil.move if move else shutil.copyfile)(f, part)
                    os.replace(part, s)
            try:
                os.link(s, dst)
            except OSError:
                shutil.copyfile(s, dst)
    if mp:
        with open(osp.join(to, '.libs.json'), 'w', encoding='utf-8') as fh:
            json.dump(mp, fh, indent=2, ensure_ascii=False)


def _seal_key(salt):
    import hashlib
    pw = os.environ.get('KIT_BACKUP_PASSPHRASE', '')
    if not pw:
        raise ValueError('no passphrase (env KIT_BACKUP_PASSPHRASE)')
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, 200000, 32)


def seal(zip_file, to):
    """_kit/os_.py seal: KCB1 | salt 16 | nonce 12 | tag 16 | AES-256-GCM ciphertext; key PBKDF2-SHA256 (200000) of env
    KIT_BACKUP_PASSPHRASE (never argv). Needs the cryptography package."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    with open(zip_file, 'rb') as fh:
        ct = AESGCM(_seal_key(salt)).encrypt(nonce, fh.read(), None)   # ciphertext + 16-byte tag
    with open(to, 'wb') as fh:
        fh.write(b'KCB1' + salt + nonce + ct[-16:] + ct[:-16])


def unseal(file, to):
    """_kit/os_.py unseal: a seal() file back to its zip; ValueError on a wrong passphrase, a damaged or a non-kit file."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    with open(file, 'rb') as fh:
        b = fh.read()
    if len(b) < 48 or b[:4] != b'KCB1':
        raise ValueError(f'{file} is not a kit backup (KCB1)')
    try:
        plain = AESGCM(_seal_key(b[4:20])).decrypt(b[20:32], b[48:] + b[32:48], None)
    except InvalidTag:
        raise ValueError('wrong passphrase or damaged backup') from None
    with open(to, 'wb') as fh:
        fh.write(plain)


def unsafe_flag(client):
    """_kit/os_.py unsafeflag: the client's permission-skip flag ('' when unknown); a person's own session only (crafty local -Unsafe)."""
    return {'claude': '--dangerously-skip-permissions'}.get(str(client or '').lower(), '')
