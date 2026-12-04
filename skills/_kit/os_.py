"""OS helpers for Windows, Linux, macOS: temp files, processes, spend,
dir links, node_modules, tools, prose, detached starts, auth. Processes by pid: proc.py (pid_start, pid_alive, kill_tree, holder).
Process rows keep the old keys (Id, ParentId, Name, CommandLine, Path, WorkingSet, Created, Private, Cpu) so callers read
the same names. Each def names its old function.
Sections: L19 files · L71 processes · L188 spend · L249 links · L399 tools · L459 env · L519 flagged
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import base64, datetime, hashlib, json, logging, os, re, shutil, subprocess, sys, time, uuid
import os.path as osp

from . import paths
from .config import conf, setting
from .proc import python_exe, run_exe, which

IS_WINDOWS = os.name == 'nt'                    # $KitIsWindows
IS_MAC = sys.platform == 'darwin'               # $KitIsMac
PROC_MEMO = None   # $script:KitProcMemo: status.sweep_memo() sets {} -> the first full process scan serves the sweep


# ---- files: kit temp, copies with the fewest writes
def temp_dir():
    """Get-KitTemp: kit scratch in <runtime>/tmp, never the OS temp (lint ARCH-TEMP)."""
    return paths.kit_path('tmp', create=True)


def new_temp_file(extension='.tmp'):
    """New-KitTempFile: an empty kit-<pid>-<8 hex><ext> in temp_dir() -> path."""
    f = osp.join(temp_dir(), f'kit-{os.getpid()}-{uuid.uuid4().hex[:8]}{extension}')
    open(f, 'w', encoding='utf-8').close()
    return f


def _sha1(f):
    h = hashlib.sha1()
    with open(f, 'rb') as fh:
        for b in iter(lambda: fh.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def copy_file(src, dst, peers=()):
    """Copy-KitFile: dst already equal (size + SHA1) -> 'same'; an equal file among peers -> hard link 'linked'; else 'copied'.
    dst is removed first, never written through a link."""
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


# ---- processes: CPU, snapshots, rows, TCP, stop
def sys_cpu():
    """Get-SysCpu: CPU busy % (non-Windows: 1-min load average per core); None when unknown."""
    try:
        if IS_WINDOWS:
            import psutil
            return int(psutil.cpu_percent(interval=0.2))
        la = os.getloadavg()[0]
        return int(min(100.0, 100 * la / (os.cpu_count() or 1)))
    except Exception:
        return None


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
    (case-insensitive, like -match). no_command_line: faster, no CommandLine / Created. Under a sweep memo one full scan serves all."""
    pm = PROC_MEMO
    flt = (lambda rows: [r for r in rows if re.search(name, str(r['Name'] or ''), re.I)]) if name else list
    if pm is not None and pm.get('all') is not None:
        return flt(pm['all'])
    if pm is not None:
        no_command_line = False
    rows = []
    if IS_WINDOWS:
        import psutil
        attrs = ['pid', 'ppid', 'name', 'memory_info'] + ([] if no_command_line else ['cmdline', 'exe', 'create_time', 'cpu_times'])
        for p in psutil.process_iter(attrs, ad_value=None):
            i = p.info
            mi, ct = i.get('memory_info'), i.get('cpu_times')
            cl = i.get('cmdline')
            rows.append({'Id': i['pid'], 'ParentId': i.get('ppid') or 0, 'Name': i.get('name'),
                         'CommandLine': subprocess.list2cmdline(cl) if cl else None, 'Path': i.get('exe'),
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


def proc_snap():
    """Get-KitProcSnap: one snapshot shared by many tree_gb calls -> {procs: {pid: bytes}, kids: {ppid: [pid]}, names: {pid: name}}."""
    snap = {'procs': {}, 'kids': {}, 'names': {}}
    for p in sys_procs(no_command_line=True):
        snap['procs'][p['Id']] = p['WorkingSet']
        snap['names'][p['Id']] = p['Name']
        snap['kids'].setdefault(p['ParentId'], []).append(p['Id'])
    return snap


def tree_gb(root, snap=None):
    """Get-KitTreeGB: working set of a process and all its descendants, GB (a reused parent id or pid 0 never loops)."""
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
    """Get-KitTcpRows: Windows TCP rows (v4 + v6) from netstat -ano -> [{LocalPort, RemoteAddress, RemotePort, State, OwningProcess}]."""
    out = []
    for l in run_exe('netstat', ['-ano'], 30).out.splitlines():
        f = l.strip().split()
        if len(f) == 5 and f[0] == 'TCP' and f[4].isdigit() and (m := re.fullmatch(r'\[?(.*?)\]?:(\d+)', f[2])):
            out.append({'LocalPort': int(re.sub(r'^.*:', '', f[1])), 'RemoteAddress': m.group(1), 'RemotePort': int(m.group(2)),
                        'State': f[3], 'OwningProcess': int(f[4])})
    return out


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
    """Get-KitSpend: the last usage line of a transcript (reads the last 512 KB, then 8 MB) -> {spend, model}; no usage fields:
    bytes / 4 after the last compaction -> {spend, model: '', estimated: True}; None when nothing."""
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


def memo(cache, key, ttl_sec, getter):
    """Get-KitMemo: cache[key] while younger than ttl_sec; getter() otherwise (a None result is not memoized)."""
    c = cache.get(key)
    if c and time.time() - c['at'] < ttl_sec:
        return c['v']
    res = getter()
    if res is not None:
        cache[key] = {'at': time.time(), 'v': res}
    return res


# ---- links: dir links, node_modules link farms
def dir_link(path, target):
    """New-DirLink: a junction on Windows (mklink /J), else a symlink."""
    if os.name == 'nt':
        r = subprocess.run(['cmd', '/c', 'mklink', '/J', path, target], capture_output=True, text=True)
        if r.returncode:
            raise OSError(f'New-DirLink: mklink /J {path} -> {target} failed ({r.returncode})')
    else:
        os.symlink(target, path, target_is_directory=True)


def remove_dir_link(path):
    """Remove-DirLink: the link only, never its target's content."""
    if IS_WINDOWS:
        subprocess.run(['cmd', '/c', 'rmdir', path], capture_output=True)
    else:
        subprocess.run(['/bin/rm', '-f', '--', path.rstrip('/')], capture_output=True)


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
    such links point at the worktree's copy (wt_root) -> True when changed. Marker .kit-farm.json = '<from>|<wtRoot>'."""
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
    if not ws:
        if exists and _is_link(to) and _link_target(to) == from_:
            return False
        if exists:
            remove_node_modules(to)
        dir_link(to, from_)
        return True
    marker, want = osp.join(to, '.kit-farm.json'), f'{from_}|{wt_root}'
    if exists and not _is_link(to) and osp.isfile(marker):
        with open(marker, encoding='utf-8-sig') as fh:
            if fh.read().strip() == want:
                return False
    if exists:
        remove_node_modules(to)
    os.makedirs(to, exist_ok=True)

    def add(e, dest):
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
    with open(marker, 'w', encoding='utf-8') as fh:
        fh.write(want + '\n')
    return True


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


def prose_check(kind, text='', path='', warn_skip=False, target='', code_only=False, drop=''):
    """Test-KitProse: kitbag.py prose --kind <kind> --json -> findings (each also a '[prose] ...' warning on stderr); an unrun
    check -> [] (warn_skip: says why). drop = a regex of findings another check owns. target / code_only: docs.<kind>.code."""
    def skip(why):
        if warn_skip:
            print(f'WARNING: [prose] {kind}: not checked: {why} (kitbag.py prose --kind {kind})', file=sys.stderr)
        return []
    kt = osp.join(conf().kit, 'skills', 'bossy', 'kitbag.py')
    if not osp.isfile(kt):
        return skip(f'kitbag.py not found ({kt})')
    tmp = None
    if not path:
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
        return skip(f'kitbag.py prose gave no JSON (exit {r.code})')
    found = [f for f in (res.get('findings') or []) if f and not (drop and re.search(drop, str(f), re.I))]
    for f in found:
        print(f'WARNING: [prose] {kind}: {f} (templates.md "Writing standards": rewrite, nothing was cut)', file=sys.stderr)
    return found


def start_detached(file_path, args=(), cwd=None, log=''):
    """Start-Detached: start a program that outlives this one (Windows: hidden window; POSIX: setsid nohup, output to log
    or <tmp>/kit-bg-<name>-<pid>.log) -> pid (POSIX: the sh wrapper's)."""
    cwd = cwd or os.getcwd()
    if os.name == 'nt':
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
        p = subprocess.Popen([file_path, *map(str, args)], cwd=cwd, creationflags=flags, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return p.pid
    if not log:
        log = osp.join(temp_dir(), f'kit-bg-{osp.splitext(osp.basename(file_path))[0]}-{os.getpid()}.log')
    script = 'cd "$1" || exit 1; log=$2; shift 2; s=; command -v setsid >/dev/null 2>&1 && s=setsid; $s nohup "$@" >"$log" 2>&1 </dev/null &'
    p = subprocess.Popen(['/bin/sh', '-c', script, 'sh', cwd, log, file_path, *map(str, args)])
    p.wait()
    return p.pid


# ---- env: test-traffic mark, auth headers, worktree roots, origin host
def test_mark():
    """Get-KitTestMark: testTraffic mark of kit requests to an env -> {id, headers, ua}; None when testTraffic.mark is false."""
    if setting('testTraffic.mark', True) is False:
        return None
    ag = os.environ.get('CLAUDE_AGENT') or os.environ.get('KIT_AGENT')
    i = '/'.join(x for x in (os.environ.get('KIT_RUN'), ag) if x) or 'main'
    i = re.sub(r'[^\w./-]', '-', i)
    hn = str(setting('testTraffic.header', 'X-Kit-Test'))
    if not re.fullmatch(r'[A-Za-z0-9-]+', hn):
        hn = 'X-Kit-Test'
    return {'id': i, 'headers': {hn: i}, 'ua': f"Mozilla/5.0 Python/{sys.version.split()[0]} {setting('testTraffic.userAgent', 'kit-test')} ({i})"}


def auth(env, kind='bearer'):
    """Get-KitAuth: the Authorization header from env var <env> ({} when unset): bearer | token | basic ('user:pass' or ':token')."""
    t = os.environ.get(env or '')
    if not t:
        return {}
    if kind == 'basic':
        return {'Authorization': 'Basic ' + base64.b64encode((t if ':' in t else f':{t}').encode('utf-8')).decode('ascii')}
    return {'Authorization': f'token {t}' if kind == 'token' else f'Bearer {t}'}


def wt_root_for(repo):
    """Get-KitWtRootFor: wt new's root = the first worktree root; for the kit itself, when that root sits under a folder with
    CLAUDE.md / AGENTS.md (it would load them), the kit worktree root instead."""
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


def origin_kind(d=''):
    """Get-KitOriginKind: the git host kind of a checkout's origin, from .git/config (no git process); None when unknown."""
    d = d or conf().kit
    gd = osp.join(d, '.git')
    try:
        if osp.isfile(gd):
            with open(gd, encoding='utf-8') as fh:
                gd = re.sub(r'[\\/]worktrees[\\/][^\\/]+$', '', re.sub(r'^gitdir:\s*', '', fh.read()).strip())
        with open(osp.join(gd, 'config'), encoding='utf-8') as fh:
            cf = fh.read()
    except OSError:
        return None
    m = re.search(r'(?m)^\[remote "origin"\]\s*(?:^\s+\w+ = .*\r?\n)*?^\s+url = (\S+)', cf)
    h = m and re.match(r'^(?:\w+://)?(?:[^@/]+@)?(?P<h>[^/:\\]{2,})', m.group(1))
    if not h:
        return None
    from .host import host_kind
    return host_kind(h.group('h'))


# ---- flagged: link files, LAN addresses, backup seal, the permission-skip flag (hash: paths.hash_text, cred*: secret_store)
def link_files(src, to, release=False, move=False):
    """_kit/os_.py linkfiles: src's files into to as hard links (copies where links fail). release: links to src's own files (no
    app.aot); else to one copy per SHA1 in <to>/../_lib (move: taken from src), listed in <to>/.libs.json."""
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
                    (shutil.move if move else shutil.copyfile)(f, s)
            try:
                os.link(s, dst)
            except OSError:
                shutil.copyfile(s, dst)
    if mp:
        with open(osp.join(to, '.libs.json'), 'w', encoding='utf-8') as fh:
            json.dump(mp, fh, indent=2, ensure_ascii=False)


def lan_ipv4():
    """_kit/os_.py ipv4: IPv4 addresses of the up, non-loopback interfaces in interface order (tunnels carry no IPv4 here)."""
    import psutil, socket
    up = psutil.net_if_stats()
    return [a.address for n, al in psutil.net_if_addrs().items() if getattr(up.get(n), 'isup', False)
            for a in al if a.family == socket.AF_INET and not a.address.startswith('127.')]


def _seal_key(salt):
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
