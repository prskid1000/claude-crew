"""Storage (port of bossy/lib/storage.py): bossy.py storage (free space per drive, folder scans, disk rescue; kit.example.json
storage), orphan processes (scratch DB servers, suspended git children) for bossy.py cleanup, process starts per hour (supervise).
  storage [-Drive <d>] [-Since 24h|<n>m|<n>h|<n>d|<date>] [-Folders] [-Scan]
Hooks: supervise_prefetch_proc_starts / supervise_flags_proc_starts (supervise), cleanup_scratch / cleanup_seat_logins (cleanup);
storage_tick (board beat), storage_round (supervise section 'storage'), log_caps (cleanup's caps pass).
Usage: imported by bossy.py (VERBS storage) and its hooks (bossy.lib.hooks). Exit codes: 0 ok · 2 usage.
Sections: L22-36 helpers · L39-659 storage · L662-708 verb · L711-865 orphans · L868-921 starts · L924-1103 logs
"""
import ctypes, datetime, json, os, re, subprocess, threading, time
import os.path as osp

from _kit import cli, config, fmt, gate, jsonio, locks, log, os_, params, paths, proc
from _kit.clock import stored as stamp
from _kit.leases import beat_minutes
from bossy.lib import util

IS_WIN = os.name == 'nt'
GB = 1024 ** 3
MB = 1024 ** 2


# ---- helpers: params, clock
def obs(key, value, context=''):
    """Emit param observation (a failed write is ignored)."""
    try:
        params.add_obs(key, value, context)
    except Exception:
        pass


mins_since = util.minutes_since
n = fmt.ps_num   # a number as text, whole floats without '.0' (50, 12.5)


def epoch():
    return int(time.time())


# ---- storage: free space trend, folder scans, rescue (kit.example.json storage)
def storage_conf():
    """Return normalized storage watchdog config settings."""
    d = {'watch': [], 'sampleSec': 60, 'keepDays': 30, 'watchFreeGB': 50, 'actHours': 1, 'factor': 10, 'minRateGBh': 5, 'scanDropGB': 1,
         'scanCooldownMinutes': 30, 'scanHours': 24, 'drillGB': 1, 'flatDays': 7, 'holdMinutes': 60,
         'trendScans': 4, 'bigFreeGB': 100, 'rescueScans': 3, 'rescueFloorGB': 10}
    for k in list(d):
        d[k] = config.setting(f'storage.{k}', d[k])
    d['actFreeGB'] = float(config.setting('supervise.minDiskFreeGB', 30))
    d['db'] = config.setting('storage.db', None) or {}
    return d


def _bus_type(letter):
    """The disk bus of a volume (IOCTL_STORAGE_QUERY_PROPERTY): 4 1394, 7 USB, 12 SD, 13 MMC; None when unreadable."""
    k32 = ctypes.windll.kernel32 if os.name == 'nt' else None   # other OS: no bus query
    if k32 is None:
        return None
    h = k32.CreateFileW(f'\\\\.\\{letter}:', 0, 3, None, 3, 0, None)
    if h in (-1, 0xFFFFFFFF, ctypes.c_void_p(-1).value):
        return None
    try:
        q = (ctypes.c_ubyte * 12)()   # StorageDeviceProperty, PropertyStandardQuery
        buf = (ctypes.c_ubyte * 1024)()
        got = ctypes.c_ulong(0)
        if not k32.DeviceIoControl(h, 0x2D1400, q, 12, buf, 1024, ctypes.byref(got), None):
            return None
        return int.from_bytes(bytes(buf[28:32]), 'little')
    finally:
        k32.CloseHandle(h)


def internal_letters():
    """List fixed internal drive letters (excluding USB, 1394, SD, MMC; cached 1 h; None if unknown)."""
    if not IS_WIN:
        return None
    cf = osp.join(paths.kit_path('cache', create=True), 'internal-drives.json')
    if osp.exists(cf) and time.time() - osp.getmtime(cf) < 3600:
        c = jsonio.read_json(cf)
        if isinstance(c, list) and c:
            return c
    import psutil
    ls = []
    try:
        for p in psutil.disk_partitions(all=False):
            letter = p.device[:1]
            if letter.isalpha() and 'fixed' in p.opts and _bus_type(letter) not in (4, 7, 12, 13, None):
                ls.append(letter.upper())
    except Exception:
        ls = []
    if not ls:
        return None
    jsonio.write_atomic(cf, json.dumps(ls, separators=(',', ':')))
    return ls


def drives():
    """Return active fixed internal drives relevant to workspace/runtime/temp/profile/worktree paths."""
    import psutil, tempfile
    il = internal_letters()
    ds = []
    for p in psutil.disk_partitions(all=False):
        if (IS_WIN and 'fixed' not in p.opts) or re.match(r'^(squashfs|tmpfs|overlay|iso9660|udf|devtmpfs|ramfs)$', p.fstype or ''):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        if u.total <= GB or (il is not None and p.mountpoint[:1].upper() not in il):
            continue
        ds.append((p.mountpoint, u))
    kc = config.conf()
    kp = []
    for x in [kc.workspace, paths.runtime_dir(), tempfile.gettempdir(), osp.expanduser('~')] + list(kc.worktree_roots or []) + list(config.setting('storage.watch', []) or []):   # arch-ok: measures the OS temp drive
        if x:
            kp.append(osp.abspath(str(x)))
    roots = sorted((r for r, _ in ds), key=len, reverse=True)
    kr = set()
    for pth in kp:
        hit = [r for r in roots if pth.lower().startswith(r.lower())]
        if hit:
            kr.add(hit[0])
    return [{'name': (r[:1] if IS_WIN else r), 'root': r, 'free': round(u.free / GB, 2), 'size': round(u.total / GB, 2), 'kit': r in kr} for r, u in ds]


def storage_file(drive, kind='jsonl'):
    s = paths.slug(drive)
    return osp.join(paths.kit_path('storage', create=True), f"{s or 'root'}.{kind}")


def _state_file():
    return osp.join(paths.kit_path('storage', create=True), 'state.json')


def storage_state():
    s = jsonio.read_json(_state_file())
    return s if isinstance(s, dict) else {}


def set_storage_state(change):
    """Read-modify-write persistent storage state under lock using change(s)."""
    f = _state_file()
    with locks.locked(f):
        s = storage_state()
        r = change(s)
        jsonio.write_atomic(f, json.dumps(s, indent=2, ensure_ascii=False))
    return r


def storage_samples(drive, tail=0):
    """Read historical disk-usage sample entries for drive (optionally returning only tail N entries)."""
    f = storage_file(drive)
    if not osp.exists(f):
        return []
    with open(f, encoding='utf-8', errors='replace') as fh:
        ls = fh.read().splitlines()
    out = []
    for ln in (ls[-tail:] if tail else ls):
        a, b, z = re.search(r'"t":(\d+)', ln), re.search(r'"free":([\d.]+)', ln), re.search(r'"size":([\d.]+)', ln)
        if a and b and int(a.group(1)):
            out.append({'t': int(a.group(1)), 'free': float(b.group(1)), 'size': float(z.group(1)) if z else 0.0})
    return out


def disk_normal(xs):
    """Compute median filling hour rate in GB/h (minimum 0.1) for drive."""
    h = {}
    for x in sorted(xs, key=lambda x: x['t']):
        h.setdefault(x['t'] // 3600, x)
    v = list(h.values())
    r = sorted(q for q in ((v[i - 1]['free'] - v[i]['free']) / max(1.0, (v[i]['t'] - v[i - 1]['t']) / 3600) for i in range(1, len(v) - 1)) if q > 0.01)
    return max(0.1, round(r[len(r) // 2], 2)) if r else 0.1


def disk_verdict(xs, c, normal=0.1, kit=True, beat_sec=840):
    """Classify disk fill velocity over 10 min window -> rate, hours to full, and alert level."""
    xs = sorted(xs, key=lambda x: x['t'])
    if not xs:
        return None
    cur = xs[-1]

    big = cur.get('size', 0) > 0 and cur['free'] >= cur['size'] * 0.25 and cur['free'] >= c.get('bigFreeGB', 100)   # roomy drive: only a longer trend counts
    k = int(c.get('trendScans', 4))

    def rt(s, need):
        ws = [x for x in xs if x['t'] >= cur['t'] - s]
        if len(ws) < need:   # sparse beats: the last `need` samples, at most 2 windows back
            ws = [x for x in xs[-need:] if x['t'] >= cur['t'] - 2 * s]
        w = ws[0]
        hrs = (cur['t'] - w['t']) / 3600
        if len(ws) < need or hrs < s / 3600 * 0.5:
            return 0.0
        step = sorted((a['free'] - b['free']) / max(1 / 3600, (b['t'] - a['t']) / 3600) for a, b in zip(ws, ws[1:]))
        low = min(x['free'] for x in ws)
        if cur['free'] - low > 0.25 * max(0.1, w['free'] - low):   # growth followed by a shrink: a transient
            return 0.0
        return min((w['free'] - cur['free']) / hrs, max(0.0, step[len(step) // 2]))   # one jump among steady scans: median ~0
    win = 1800 if big else 660
    rate, late = round(rt(win, k), 2), rt(win // 2, max(2, k // 2))
    prev = [x for x in xs if x['t'] <= cur['t'] - beat_sec]
    drop = round(prev[-1]['free'] - cur['free'], 2) if prev else 0
    ttf = round(cur['free'] / rate, 1) if rate > 0 else float('inf')
    sust = rate >= c['minRateGBh'] and late >= c['minRateGBh'] / 2   # a 2 GB burst early in the window is no fill
    anom = sust and rate >= c['factor'] * max(0.1, normal)
    fill = sust and (ttf < c['actHours'] or (anom and cur['free'] < c['watchFreeGB']))
    # a one-scan swing (swap on a small-RAM machine) holds no builds: under rescueFloorGB at once, else rescueScans fills in a row
    k_scans, gap, ends, last = int(c.get('rescueScans', 3)), 0.9 * float(c.get('sampleSec', 60)), [], cur['t']
    for j in range(len(xs) - 2, -1, -1):   # earlier scans at least sampleSec apart: forced ticks seconds apart count once
        if len(ends) < k_scans - 1 and last - xs[j]['t'] >= gap:
            ends.append(j)
            last = xs[j]['t']
    rescue = fill and (cur['free'] < float(c.get('rescueFloorGB', 10)) or (len(ends) >= k_scans - 1 and all(
        disk_verdict(xs[:j + 1], {**c, 'rescueScans': 1}, normal, kit, beat_sec)['rescue'] for j in ends)))
    lvl = 'ACT' if rescue or (kit and cur['free'] < c['actFreeGB']) else 'WATCH' if fill or anom or (kit and cur['free'] < c['watchFreeGB']) else 'OK'
    return {'free': cur['free'], 'rate': rate, 'drop': drop, 'ttf': ttf, 'normal': normal, 'anomaly': anom, 'rescue': rescue, 'level': lvl, 'scan': drop >= max(c['scanDropGB'], cur['free'] * 0.1 if big else 0)}   # roomy: 1 GB drops walked both drives 40 times in 3 days (7.3 h)


def top_writers(count=3):
    """Measure top disk-write processes by delta bytes written across two samples 2 s apart."""
    import psutil

    def snap():
        h = {}
        for p in psutil.process_iter(['name']):
            try:
                h[p.pid] = (p.info['name'], float(p.io_counters().write_bytes))
            except (psutil.Error, AttributeError):
                pass
        return h
    a = snap()
    time.sleep(2)   # poll-ok: two snapshots 2 s apart, no loop; param-ok: settle pause
    b = snap()
    rows = [{'pid': k, 'name': b[k][0], 'mbs': round((b[k][1] - a[k][1]) / 2 / MB, 2)} for k in b if k in a]
    return sorted((r for r in rows if r['mbs'] > 0), key=lambda r: -r['mbs'])[:count]


def held_deleted_gb(root):
    """Query NTFS `<root>\\$Extend\\$Deleted` size in GB where accessible."""
    if not IS_WIN:
        return None
    d = osp.join(root, '$Extend', '$Deleted')
    try:
        tot = 0
        for e in os.scandir(d):
            if e.is_file(follow_symlinks=False):
                tot += e.stat(follow_symlinks=False).st_size
        return round(tot / GB, 2)
    except OSError:
        return None


def shell_line(cmd, sec=5):
    """Run configured shell line and return proc.ExeResult."""
    try:
        r = subprocess.run(f'cmd.exe /d /s /c "{cmd}"' if os.name == 'nt' else ['/bin/sh', '-c', cmd], capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=sec)
        return proc.ExeResult(r.returncode, (r.stdout or '').rstrip('\r\n'), (r.stderr or '').rstrip('\r\n'))
    except subprocess.TimeoutExpired:
        return proc.ExeResult(-1, '', f'timed out after {sec} s', True)


def db_queries(c):
    """List active DB queries per storage.db.use (bounded to 5 s; timeout cools down storage.dbDownRetryMinutes)."""
    db = c.get('db') or {}
    if not db.get('use'):
        return []
    st = storage_state()
    m = mins_since(st.get('dbDownAt'))
    if m is not None and m < util.fparam('storage.dbDownRetryMinutes', 5):
        return []
    r = shell_line(db['use'])
    if r.timed_out:
        set_storage_state(lambda s: s.__setitem__('dbDownAt', stamp()))
        return []
    out = []
    for ln in str(r.out).splitlines():
        mm = re.match(r'^\s*(?P<id>\d+)\s+(?P<gb>\d+(\.\d+)?)\s+(?P<s>\d+)\s*(?P<q>.*)$', ln)
        if mm:
            out.append({'id': mm['id'], 'gb': float(mm['gb']), 'secs': int(mm['s']), 'query': log.mask(mm['q'])})
    return out


def stop_db_query(c, q, why):
    """Kill an active temp-bloating DB query by connection/process ID."""
    db = c.get('db') or {}
    if not db.get('kill') or not q:
        return None
    r = shell_line(str(db['kill']).replace('{id}', str(q['id'])))
    log.write_log('disk', 'db-kill', {'id': q['id'], 'gb': q['gb'], 'secs': q['secs'], 'query': q['query'], 'why': why, 'code': r.code})
    return f"killed db query {q['id']} ({n(q['gb'])} GB temp, {q['secs']} s, {why}): {q['query']}"


_DB_Q = None   # $script:KitStorageDbQ: the round's diagnosis reuses the tick's list (one db call a sweep)


def storage_tick(force=False):
    """One sample a drive per sampleSec machine-wide; db temp watchdog -> verdicts."""
    global _DB_Q
    c, now = storage_conf(), epoch()
    sf = osp.join(paths.kit_path('storage', create=True), 'last-sample.txt')
    with locks.locked(sf):
        last = (jsonio.read_text(sf) or '').strip() if osp.exists(sf) else ''
        go = force or not re.fullmatch(r'\d+', last) or now - int(last) >= float(c['sampleSec'])
        if go:
            with open(sf, 'w', encoding='utf-8') as fh:
                fh.write(str(now))
    if not go:
        return []
    out, st = [], storage_state()
    for d in drives():
        f = storage_file(d['name'])
        with locks.locked(f):
            with open(f, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps({'t': now, 'free': d['free'], 'size': d['size']}, separators=(',', ':')) + '\n')
        nm = (st.get('normal') or {}).get(d['name']) or 0.1
        v = disk_verdict(storage_samples(d['name'], 40), c, float(nm), d['kit'], beat_minutes() * 60 - 60)
        if v:
            v.update(drive=d['name'], root=d['root'], kit=d['kit'])
            out.append(v)
    # db.use (3-5 s): a forced tick reuses a list under storage.dbFastMinutes / dbSlowMinutes old while every drive is OK
    db_min = util.fparam('storage.dbFastMinutes' if any(float(v['rate']) >= c['minRateGBh'] for v in out) else 'storage.dbSlowMinutes', 5)
    m = mins_since(st.get('dbAt'))
    due = (not force or m is None or m >= db_min or any(v['level'] != 'OK' or v['anomaly'] for v in out)
           or any(float((q or {}).get('gb') or 0) >= 1 for q in (st.get('dbQ') or [])))
    if not due:
        q = [x for x in (st.get('dbQ') or []) if x]
    else:
        q = db_queries(c)
        mx = float((c.get('db') or {}).get('maxGB') or 0)   # storage.db.maxGB: temp cap a query may hold (unset: no cap)
        top = sorted(q, key=lambda x: -x['gb'])[0] if q else None
        if mx > 0 and top and top['gb'] > mx:
            stop_db_query(c, top, f'temp above {n(mx)} GB')
            q = [x for x in q if x['id'] != top['id']]
        if (c.get('db') or {}).get('use'):
            q0 = list(q)
            set_storage_state(lambda s: s.update(dbAt=stamp(), dbQ=q0))
    for v in (v for v in out if v['rescue']):
        disk_rescue(c, v, q)
    _DB_Q = q
    return out


def disk_rescue(c, v, q):
    """Perform emergency disk-rescue actions on sustained fill (kill temp DB query, hold builds, run disk_writer hooks)."""
    from bossy.lib import hooks
    why = f"disk {v['drive']}: {n(v['free'])} GB free, filling {n(v['rate'])} GB/h, full in {n(v['ttf'])} h"

    def claim(s):
        s.setdefault('rescues', {})
        h = s['rescues'].get(v['drive'])
        m = mins_since(h.get('at')) if h else None
        if m is not None and m < util.fparam('storage.rescueEveryMinutes'):
            return False
        s['rescues'][v['drive']] = {'drive': v['drive'], 'root': v.get('root', ''), 'free': v['free'], 'kit': bool(v['kit']), 'at': stamp(), 'reason': why,
                                    'lines': []}
        return True
    if not set_storage_state(claim):
        return
    dq = sorted((x for x in (q or []) if x['gb'] >= 0.1), key=lambda x: (x['gb'], x['secs']), reverse=True)   # db is a cause only while a query holds temp
    lines = [x for x in [stop_db_query(c, dq[0] if dq else None, 'disk rescue')] + hooks.run('disk_writer', verdict=v) if x]
    set_storage_state(lambda s: s['rescues'][v['drive']].__setitem__('lines', lines))
    log.write_log('disk', 'rescue', {'drive': v['drive'], 'free': v['free'], 'rate': v['rate'], 'ttf': str(n(v['ttf'])), 'lines': lines})
    start_storage_scan(v['drive'])


def tool_caches(h, la):
    """Resolve configured storage.toolCaches paths (expanding ~ and {localAppData}) or stack defaults."""
    d = ['~/.gradle', '~/.m2', '~/.cache', '~/.nuget', '~/.npm', '~/.cargo', '~/.docker', '{localAppData}/Yarn', '{localAppData}/npm-cache',
         '{localAppData}/pip', '{localAppData}/Docker', '{localAppData}/Temp']
    out = []
    for x in config.setting('storage.toolCaches', d) or []:
        x = str(x or '')
        if x and (la or '{localAppData}' not in x):
            out.append(re.sub(r'^~(?=[\\/]|$)', lambda _m: h, x).replace('{localAppData}', la))
    return out


def storage_defaults(root):
    """Filter existing storage scan candidate directories under root."""
    import tempfile
    h = osp.expanduser('~')
    la, ra = os.environ.get('LOCALAPPDATA', ''), os.environ.get('APPDATA', '')
    c = [h, la, ra, tempfile.gettempdir(), os.environ.get('ProgramData', ''), paths.runtime_dir()] + list(config.conf().worktree_roots or []) + tool_caches(h, la)   # arch-ok: scans the OS temp folder's size
    if IS_WIN and os.environ.get('windir'):
        sp = osp.join(os.environ['windir'], 'ServiceProfiles')
        try:
            c += [osp.join(e.path, 'AppData', 'Local', 'Temp') for e in os.scandir(sp) if e.is_dir()]   # service temp dirs (db tmpdir; admin only)
        except OSError:
            pass
    rt = root.rstrip('\\/').lower()
    out = set()
    for x in c + list(storage_conf()['watch'] or []):
        if x and osp.isdir(str(x)):
            p = osp.abspath(str(x)).rstrip('\\/')
            if p.lower().startswith(rt):
                out.add(p)
    return sorted(out, key=str.lower)


def start_storage_scan(drive):
    """Launch detached idle-priority folder-size scan `bossy.py storage -Scan -Drive <d>` under scan.lock."""
    if os.environ.get('KIT_STORAGE_SCAN') == '0':   # tests: no real drive scans
        return
    lk = storage_file(drive, 'scan.lock')
    o = jsonio.read_json(lk) if osp.exists(lk) else None
    young = osp.exists(lk) and time.time() - osp.getmtime(lk) < 60
    if isinstance(o, dict) and (proc.pid_alive(o['pid'], o.get('start')) if o.get('pid') else young):
        return
    if not isinstance(o, dict) and young:   # a starter mid-write
        return
    if osp.exists(lk):
        try:
            os.remove(lk)   # stale (its scan is gone) or empty (its start failed): never a lock for good
        except OSError:
            pass
    fd = locks.try_lock(lk)
    if fd is None:
        return   # another caller starts it
    os.close(fd)
    set_storage_state(lambda s: s.setdefault('scanAt', {}).__setitem__(drive, stamp()))   # a failing scan waits the cooldown
    a = [proc.python_exe(), '-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'bossy.py'), 'storage', '-Scan', '-Drive', drive]
    try:
        p = proc.spawn_hidden(a, extra=0x00000040 if IS_WIN else 0, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,   # idle priority
                              stderr=subprocess.DEVNULL, preexec_fn=None if IS_WIN else (lambda: os.nice(19)))
    except OSError:
        try:
            os.remove(lk)
        except OSError:
            pass
        return
    jsonio.write_atomic(lk, json.dumps({'pid': p.pid, 'start': proc.pid_start(p.pid)}, indent=2))


def _reparse(e):
    try:
        st = e.stat(follow_symlinks=False)
        return e.is_symlink() or bool(getattr(st, 'st_file_attributes', 0) & 0x400)
    except OSError:
        return True


_PSEUDO_FS = () if os.name == 'nt' else ('/dev', '/proc', '/sys')   # device / kernel trees: /proc/kcore alone reports terabytes (macOS: /dev access errors)


def measure_folders(root, tracked):
    """Measure-KitFolders: one pass, rolled up to tracked folders and their children (reparse points skipped)."""
    dirs, stack = {}, [root]
    while stack:
        d = stack.pop()
        try:
            it = list(os.scandir(d))
        except OSError:
            continue
        for e in it:
            try:
                if _reparse(e):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if e.path not in _PSEUDO_FS:
                        stack.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    dirs[d] = dirs.get(d, 0.0) + e.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    want = {t.lower(): t for t in tracked}
    tot, kids, rk = {}, {}, root.rstrip('\\/').lower()
    for k, size in dirs.items():
        p, child = k.rstrip('\\/'), None   # flow: parent walk to the root, bounded by path depth
        while p:
            pl = p.lower()
            if pl in want:
                tot[pl] = tot.get(pl, 0.0) + size
                if child:
                    kids.setdefault(pl, {})
                    kids[pl][child] = kids[pl].get(child, 0.0) + size
            if pl == rk:
                break
            child, nxt = p, osp.dirname(p)
            if nxt == p:
                break
            p = nxt
    return {'sizes': tot, 'kids': kids, 'rootFiles': dirs.get(root, 0.0) + (dirs.get(root.rstrip('\\/'), 0.0) if root.rstrip('\\/') != root else 0.0)}


def update_tracked(fo, scan, prev, c, now=None):
    """Track grown child directories under grown roots and drop entries flat for flatDays."""
    if not prev:
        return []
    now = now or util.now()
    sz = scan['sizes']
    grew = sorted(({'path': k, 'gb': round(sz[k] - float(prev['sizes'][k] or 0), 2)} for k in sz if k in (prev.get('sizes') or {})), key=lambda g: -g['gb'])
    grew = [g for g in grew if g['gb'] >= c['drillGB']]   # new folders have no growth yet
    for g in grew[:3]:
        nk, pk = scan['kids'].get(g['path']), (prev.get('kids') or {}).get(g['path'])
        if not nk:
            continue
        best = sorted(({'p': k, 'gb': nk[k] - float((pk or {}).get(k) or 0)} for k in nk), key=lambda x: -x['gb'])
        best = [b for b in best if b['gb'] >= c['drillGB']]
        if best and not fo['tracked'].get(best[0]['p']):
            fo['tracked'][best[0]['p']] = {'src': 'learned', 'at': stamp(now)}
    for k in [k for k in fo['tracked'] if fo['tracked'][k].get('src') == 'learned' and k in sz]:
        t = fo['tracked'][k]
        if abs(sz[k] - float((prev.get('sizes') or {}).get(k) or 0)) >= 0.05:
            t['flat'] = None
        elif not t.get('flat'):
            t['flat'] = stamp(now)
        elif (now - util.parse_at(t['flat'])).total_seconds() / 86400 >= c['flatDays']:
            del fo['tracked'][k]
    return grew


def storage_scan(drive):
    """Measure folder sizes across a drive into folders.json and return one-line summary."""
    try:
        c = storage_conf()
        d = next((x for x in drives() if x['name'] == drive), None)
        if not d:
            return f'no fixed drive {drive}'
        ff = storage_file(drive, 'folders.json')
        fo = jsonio.read_json(ff) if osp.exists(ff) else None
        if not isinstance(fo, dict):
            fo = {'tracked': {}, 'scans': []}
        fo.setdefault('tracked', {})
        top = []
        try:
            top = [e.path for e in os.scandir(d['root']) if e.is_dir(follow_symlinks=False) and not _reparse(e)]
        except OSError:
            pass
        for t in top + storage_defaults(d['root']):
            if not fo['tracked'].get(t):
                fo['tracked'][t] = {'src': 'default', 'at': stamp()}
        m = measure_folders(d['root'], list(fo['tracked']))

        def gb(b):
            return round(float(b or 0) / GB, 2)
        used = round(d['size'] - d['free'], 2)
        sz = {k: gb(m['sizes'].get(k.lower())) for k in fo['tracked']}
        known = sum(sz.get(t, 0) for t in top) + gb(m['rootFiles'])
        scan = {'t': epoch(), 'used': used, 'sizes': sz, 'unexplained': round(used - known, 2), 'deleted': held_deleted_gb(d['root']), 'kids': {}}
        for k in fo['tracked']:
            kk = m['kids'].get(k.lower())
            if kk:
                scan['kids'][k] = {x: gb(b) for x, b in kk.items() if b >= 50 * MB}
        scans = [s for s in (fo.get('scans') or []) if s]
        grew = update_tracked(fo, scan, scans[-1] if scans else None, c)
        old = [s for s in scans if s['t'] >= scan['t'] - c['keepDays'] * 86400]   # daily scans after a day, keepDays total
        for o in old:
            o.pop('kids', None)
        day, keep = set(), []
        for o in old:
            k1 = o['t'] // 86400
            if o['t'] >= scan['t'] - 86400:
                keep.append(o)
            elif k1 not in day:
                day.add(k1)
                keep.append(o)
        fo['scans'] = keep + [scan]
        jsonio.write_atomic(ff, json.dumps(fo, indent=2, ensure_ascii=False))
        dl = f", deleted-but-open {n(scan['deleted'])} GB" if scan['deleted'] is not None else ''
        gw = '; '.join(f"{g['path']} +{n(g['gb'])} GB" for g in grew[:5]) if grew else f"nothing above {n(c['drillGB'])} GB"
        return f"scan {drive}: used {n(used)} GB, unexplained {n(scan['unexplained'])} GB{dl}; grew: {gw}"
    finally:
        set_storage_state(lambda s: s.setdefault('scanAt', {}).__setitem__(drive, stamp()))   # the pause counts from its end: a long scan was due again at once
        try:
            os.remove(storage_file(drive, 'scan.lock'))
        except OSError:
            pass


def folder_growth(drive, top=3):
    """Compute folder disk growth rate (GB/day) between the latest two scans vs baseline."""
    fo = jsonio.read_json(storage_file(drive, 'folders.json'))
    s = (fo or {}).get('scans') or []
    if len(s) < 2:
        return []
    a, b = s[-2], s[-1]
    days = max(0.01, (b['t'] - a['t']) / 86400)
    size = lambda x, k: x.get('unexplained') if k == '<unexplained>' else (x.get('sizes') or {}).get(k)
    out = []
    for k in list(b.get('sizes') or {}) + ['<unexplained>']:
        if size(b, k) is None or size(a, k) is None:   # new in the scan list: its whole size is no growth
            continue
        f = next(x for x in s if size(x, k) is not None)
        now_, was, span = float(size(b, k)), float(size(a, k)), max(0.01, (b['t'] - f['t']) / 86400)
        out.append({'path': k, 'gb': now_, 'grew': round(now_ - was, 2), 'perDay': round((now_ - was) / days, 2), 'normal': round(abs(now_ - float(size(f, k))) / span, 2)})
    return sorted((g for g in out if g['grew'] > 0), key=lambda g: -g['grew'])[:top]


def storage_round():
    """Run storage sweep step emitting per-drive line and ACT/WATCH flags for top writers, DB temp, and grown folders."""
    c = storage_conf()
    vs = storage_tick(force=True)
    st = storage_state()
    out = []
    m = mins_since(st.get('normalAt'))
    if m is None or m >= 60:   # hourly: learned normal (14 days), retention
        nm, cut = {}, epoch() - c['keepDays'] * 86400
        for v in vs:
            f = storage_file(v['drive'])
            nm[v['drive']] = disk_normal(storage_samples(v['drive'], 20160))
            with locks.locked(f):
                with open(f, encoding='utf-8', errors='replace') as fh:
                    ls = fh.read().splitlines()
                keep = [ln for ln in ls if (mm := re.search(r'"t":(\d+)', ln)) and int(mm.group(1)) >= cut]
                if len(keep) < len(ls):
                    jsonio.write_atomic(f, '\n'.join(keep) + '\n')
        set_storage_state(lambda s: s.update(normal=nm, normalAt=stamp()))
    hm = float(c['holdMinutes'])
    for v in vs:
        ttf = 'not filling' if v['ttf'] == float('inf') else f"full in {n(v['ttf'])} h"
        out.append(f"disk {v['drive']}: {n(v['free'])} GB free, {'+' if v['rate'] >= 0 else ''}{n(v['rate'])} GB/h (normal {n(v['normal'])}), {ttf}")
        last = (st.get('scanAt') or {}).get(v['drive'])
        since = mins_since(last) if last else 1e9
        if (v['scan'] and since >= c['scanCooldownMinutes']) or since >= c['scanHours'] * 60 or ((v['rescue'] or v['anomaly']) and since >= 10):
            start_storage_scan(v['drive'])
        h = (st.get('rescues') or {}).get(v['drive'])
        ha = mins_since(h.get('at')) if h else None   # an unparsable `at` holds nothing
        rel = gate.hold_release_gb(h)
        back = rel is not None and v['free'] >= rel
        if back and ha is not None and ha < hm:
            gate.end_hold(h)
        held = ha is not None and ha < hm and not back and not h.get('released')
        if v['level'] == 'OK':
            if h:
                set_storage_state(lambda s, v=v: (s.get('rescues') or {}).pop(v['drive'], None))
                if held:
                    out.append({'level': 'INFO', 'what': f"disk {v['drive']} back to normal: build hold lifted", 'action': 'Nothing to do.'})
            continue
        why = []
        if v['anomaly'] or v['rescue']:   # top writers sample ~2 s: once per storage.topCacheMinutes while a drive stays anomalous
            tm = mins_since(st.get('topAt'))
            if tm is not None and tm < util.fparam('storage.topCacheMinutes', 5):
                tw = list(st.get('top') or [])
            else:
                tw = top_writers()
                set_storage_state(lambda s, tw=tw: s.update(top=tw, topAt=stamp()))
                st['top'], st['topAt'] = tw, stamp()
            if tw:
                why.append('top writers: ' + ', '.join(f"{x['name']} ({x['pid']}) {n(x['mbs'])} MB/s" for x in tw))
            qs = sorted(_DB_Q if _DB_Q is not None else db_queries(c), key=lambda x: -x['gb'])
            if qs and qs[0]['gb'] > 0:
                why.append(f"db query {qs[0]['id']}: {n(qs[0]['gb'])} GB temp, {qs[0]['secs']} s")
        dl = held_deleted_gb(v['root'])
        if dl is not None:
            why.append(f'deleted-but-open {n(dl)} GB')
        g = folder_growth(v['drive'])
        if g:
            why.append('grew since the last scan: ' + '; '.join(f"{x['path']} +{n(x['grew'])} GB ({n(x['perDay'])} GB/day, normal {n(x['normal'])})" for x in g)
                       + ' (<unexplained> = deleted-but-open or no access)')
        what = (f"disk {v['drive']}: {n(v['free'])} GB free, filling {n(v['rate'])} GB/h" + ('' if v['ttf'] == float('inf') else f", full in {n(v['ttf'])} h")
                + (f" ({round(v['rate'] / max(0.1, v['normal']))} x normal)" if v['anomaly'] else '') + ('; ' + '; '.join(why) if why else ''))
        if held:
            at = util.parse_at(h['at']).astimezone()
            hl = f": {'; '.join(h.get('lines') or [])}" if h.get('lines') else ''
            early = f" or {n(rel)} GB free" if rel is not None else ''
            act = (f"Rescue ran {at.strftime('%H:%M')}, new builds held until {(at + datetime.timedelta(minutes=hm)).strftime('%H:%M')}{early}{hl}; stop the writer named, "
                   f"then bossy.py storage -Drive {v['drive']} -Since 2h")
        else:
            act = f"Find the writer (bossy.py storage -Drive {v['drive']} -Folders); run bossy.py cleanup"
        out.append({'level': v['level'], 'what': what, 'action': act})
    return out


# ---- verb: `bossy.py storage` disk health & cleanup CLI command
def storage(*, drive='', since='24h', folders: bool = False, scan: bool = False):
    """bossy.py storage: per-drive samples and events (default), -Folders: the tracked folders' growth, -Scan: scan now."""
    names = [drive] if drive else [d['name'] for d in drives()]
    if scan:
        for d in names:
            print(storage_scan(d))
        return 0
    frm = cli.since(since or '24h').astimezone().replace(tzinfo=None)
    t0 = int(frm.timestamp())
    for d in names:
        if folders:
            fo = jsonio.read_json(storage_file(d, 'folders.json')) or {}
            sc = [s for s in (fo.get('scans') or []) if s and s['t'] >= t0]
            print(f"== {d} folders: {len(sc)} scan(s) since {frm.strftime('%Y-%m-%d %H:%M')}" + ('' if sc else f' (bossy.py storage -Scan -Drive {d})'))
            if not sc:
                continue
            a, b = sc[0], sc[-1]
            days = max(0.01, (b['t'] - a['t']) / 86400)
            bs, as_ = b.get('sizes') or {}, a.get('sizes') or {}
            for k in sorted(bs, key=lambda k: -float(bs[k] or 0))[:25]:
                dv = float(bs[k] or 0) - float(as_.get(k) or 0)
                lr = ' (learned)' if ((fo.get('tracked') or {}).get(k) or {}).get('src') == 'learned' else ''
                print(f'{float(bs[k] or 0):9,.2f} GB {dv:+8.2f} ({dv / days:7,.2f}/day)  {k}{lr}')
            dl = f"; $Deleted {n(b['deleted'])} GB" if b.get('deleted') is not None else ''
            print(f"{float(b['unexplained']):9,.2f} GB {float(b['unexplained']) - float(a.get('unexplained') or 0):+8.2f}  <unexplained: used minus the folders: "
                  f'deleted-but-open, no access; hardlinks count twice: watch its change>{dl}')
            continue
        xs = [x for x in storage_samples(d) if x['t'] >= t0]
        print(f"== {d}: {len(xs)} sample(s) since {frm.strftime('%Y-%m-%d %H:%M')}")
        if not xs:
            continue
        step, pv = max(1, -(-len(xs) // 40)), None
        for i in range(0, len(xs), step):
            x = xs[i]
            tm = datetime.datetime.fromtimestamp(x['t'])
            print(f"{tm.strftime('%m-%d %H:%M')}  {x['free']:8,.1f} GB free" + (f" {x['free'] - pv['free']:+8.1f} GB" if pv else ''))
            pv = x
        for e in log.read_log(['disk'], frm.astimezone()):
            if e.get('drive') == d or e.get('event') == 'db-kill':
                at = util.parse_at(e.get('at'))
                print(f"  {at.astimezone().strftime('%m-%d %H:%M') if at else ''} {e.get('event')}: {'; '.join(e['lines']) if e.get('lines') else e.get('query')}")
    from crafty.lib import wt_pool
    if folders:   # a disk audit reads who uses a store before it calls one an orphan
        for s in wt_pool.dep_stores(links=True):
            print(f'DEP STORE {wt_pool.format_dep_store(s)}')
    return 0


# ---- orphans: scratch DB servers and suspended git children whose launcher is gone (bossy.py cleanup)
def _claude_like(p):
    """Wider than sessions.is_claude (any runtime, the SDK, an extension, an unreadable node): a wrong yes only keeps an orphan."""
    n, cl = p['Name'] or '', p['CommandLine'] or ''
    return bool(re.match('(?i)claude', n) or not cl and re.fullmatch(r'(?i)(node|bun|deno)(\.exe)?', n)
                or re.search(r'(?i)@anthropic-ai[\\/]|anthropic\.claude-code', f"{cl} {p['Path'] or ''}"))


def sys_procs():
    """Get-SysProcs (full): [{id, ppid, name, cmd, created (aware datetime | None), claude}]."""
    return [{'id': p['Id'], 'ppid': p['ParentId'], 'name': p['Name'], 'cmd': p['CommandLine'] or '', 'created': util.parse_at(p['Created']),
             'claude': _claude_like(p)} for p in os_.sys_procs()]


def _older(par, d):
    """A live parent: it started no later than its child (a pid reused later is no launcher)."""
    return par is not None and (not par['created'] or par['created'] <= d['created'])


def scratch_orphans(procs=None, at=None):
    """Find orphaned mysqld/mariadbd servers under kit runtime work/ whose launcher exited past idle.graceMinutes; one in a live
    board agent's folder is kept. None while any claude process runs: it may own one through a shell that exited, a resumed one too."""
    from crafty.lib import wt_pool
    procs = sys_procs() if procs is None else procs
    if any(p['claude'] for p in procs):
        return
    at = at or util.now()
    rx = re.compile(r'--datadir=("[^"]*|[^" ]*)[\\/]' + re.escape(paths.MAP['runtimeDir']) + r'[\\/]work[\\/]')
    dbs = [p for p in procs if p['created'] and re.match(r'^(mysqld|mariadbd)(\.exe)?$', p['name'] or '') and rx.search(p['cmd'] or '')]
    kids = lambda d: [p for p in dbs if p['ppid'] == d['id'] and _older(d, p)]   # an older one had another launcher under this pid
    sub = {p['id'] for d in dbs for p in kids(d)}
    grace = util.fparam('idle.graceMinutes')
    held = [re.escape(r['agent'].lower()) for r in wt_pool.live_rows() if r.get('agent')] if dbs else []
    held = re.compile(rf'/work/agents/({"|".join(held)})(?![\w.-])') if held else None
    for d in (d for d in dbs if d['id'] not in sub):
        par = next((p for p in procs if p['id'] == d['ppid']), None)
        if _older(par, d) or (at - d['created']).total_seconds() / 60 < grace or held and held.search(wt_pool.path_key(d['cmd'], cmd=True)):
            continue
        mm = re.search(r'--datadir="?([^" ]+)', d['cmd'] or '')
        yield {'procs': [d] + kids(d), 'dir': mm.group(1) if mm else None}


def stop_process(p):
    """Stop one sys_procs row, unless its pid went to another process since the scan."""
    if p['created'] and proc.pid_alive(p['id'], p['created']):   # no start time: the pid proves nothing
        os_.stop_process(p['id'])


def stop_scratch_orphans(dry_run=False):
    """Cleanly stop orphaned mysqld/mariadbd scratch DB instances (skipped under KIT_KEEP_DAEMONS)."""
    if os.environ.get('KIT_KEEP_DAEMONS'):   # tests: never the machine's servers
        return []
    out = []
    for o in list(scratch_orphans()):
        if not dry_run:
            for p in o['procs']:
                stop_process(p)   # monitor first (no restart), then its worker found before
        out.append(f"{'would stop' if dry_run else 'stopped'} orphan scratch DB server pid {'+'.join(str(p['id']) for p in o['procs'])} ({o['dir']})")
    return out


def stop_test_mysql_unheld(dry_run=False):
    """Cleanly shut down unowned kit-tests mysqld instances idle past idle.graceMinutes."""
    if os.environ.get('KIT_KEEP_DAEMONS'):
        return []
    sf = paths.kit_path('kit-tests-db')
    if not osp.exists(sf):
        return []

    def live(s):   # '<pid>:<start ms>' (tests/mysqld.py proc_stamp)
        import psutil
        mm = re.fullmatch(r'(\d+):(\d+)', str(s or ''))
        try:
            return bool(mm) and abs(psutil.Process(int(mm[1])).create_time() * 1000 - int(mm[2])) < 2
        except psutil.Error:
            return False
    lk = os.open(osp.join(osp.dirname(sf), 'mysql.lock'), os.O_RDWR | os.O_CREAT)
    try:   # the take lock, as tests/mysqld.py _FileLock takes it: no run takes the server while it stops
        if os.name == 'nt':
            locks._lock_byte(lk)
        else:
            import fcntl
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lk)
        return []
    try:
        st = jsonio.read_json(sf)
        if not isinstance(st, dict) or not live(st.get('server')) or any(live(h) for h in (st.get('holders') or [])):
            return []
        if (time.time() - osp.getmtime(sf)) / 60 < util.fparam('idle.graceMinutes'):
            return []
        if not dry_run:
            proc.run_exe('mysqladmin', ['-h', '127.0.0.1', '-P', str(int(st['port'])), '-u', 'root', 'shutdown'], 60)
            end = time.time() + 30
            while live(st['server']) and time.time() < end:
                time.sleep(0.5)
            if live(st['server']):   # no mysqladmin, or a hung shutdown
                os_.stop_process(int(str(st['server']).split(':')[0]))
        return [f"{'would stop' if dry_run else 'stopped'} the kit-tests mysqld pid {str(st['server']).split(':')[0]}: no live run holds it"]
    finally:
        os.close(lk)


def _suspended(pid):
    import psutil
    try:
        return psutil.Process(pid).status() == psutil.STATUS_STOPPED
    except psutil.Error:
        return False


def suspended_orphans(procs=None, at=None):
    """Detect suspended git/glab/gh child processes orphaned by killed parents (K86); none while any claude process runs (scratch_orphans)."""
    procs = sys_procs() if procs is None else procs
    if any(p['claude'] for p in procs):
        return
    at = at or util.now()
    grace = util.fparam('idle.graceMinutes')
    for d in procs:
        if not re.match(r'^(git|glab|gh)(\.exe)?$', d['name'] or '') or not d['created'] or (at - d['created']).total_seconds() / 60 < grace:
            continue
        if _older(next((p for p in procs if p['id'] == d['ppid']), None), d):
            continue   # a live parent (a pid reused later is none)
        if _suspended(d['id']):
            yield d


def stop_suspended_orphans(dry_run=False):
    """Kill suspended git/glab/gh orphan processes on Windows (skipped under KIT_KEEP_DAEMONS)."""
    if os.environ.get('KIT_KEEP_DAEMONS') or not IS_WIN:
        return []
    out, found = [], list(suspended_orphans())
    if found and not dry_run:   # one that runs again was not stuck
        time.sleep(2)
        found = [o for o in found if _suspended(o['id'])]
    for o in found:
        if not dry_run:
            stop_process(o)
        out.append(f"{'would stop' if dry_run else 'stopped'} suspended orphan pid {o['id']} ({o['cmd']})")
    return out


def cleanup_scratch(dry_run=False):
    """Cleanup hook stopping orphaned scratch DB and suspended host CLI processes."""
    return stop_scratch_orphans(dry_run) + stop_test_mysql_unheld(dry_run) + stop_suspended_orphans(dry_run)


def cleanup_seat_logins(dry_run=False):
    """Cleanup hook running pokey seat cleanup to deactivate crashed-run seat logins."""
    rec = config.setting('qa.userRecipes', None)
    if not isinstance(rec, dict) or not any(isinstance(v, dict) and v.get('seats') for v in rec.values()):
        return []
    r = proc.kit_cmd('pokey', 'seat', 'cleanup', *(['-DryRun'] if dry_run else []), timeout=300)   # param-ok: hang bound
    return [ln for ln in f'{r.out}\n{r.err}'.splitlines() if re.search(r'seat login .* on ', ln)]


# ---- starts: process starts per hour of the kit's tools (supervise INFO line; Windows writes the registry per start)
# a thread polls the process table every 50 ms for the sweep's first 10 s; the sweep's own descendants are left out
_STARTS = None


def supervise_prefetch_proc_starts(names=('git', 'pwsh', 'python', 'node'), seconds=10.0):   # ref-ok: machine process names, not kit scripts
    """Prefetch per-name process start counts for supervise telemetry."""
    global _STARTS
    if not IS_WIN:   # the registry write per start (BAM) is Windows only
        return None
    import psutil
    box = {'stop': False, 'sec': 0.0, 'n': {}}

    def poll():
        seen, own, t0, tree = set(psutil.pids()), {os.getpid()}, time.monotonic(), set(names) | {'cmd'}
        while not box['stop'] and time.monotonic() - t0 < seconds:
            for pid in psutil.pids():
                if pid in seen:
                    continue
                seen.add(pid)
                try:
                    p = psutil.Process(pid)
                    nm = re.sub(r'\.exe$', '', p.name(), flags=re.I)
                    if nm not in tree:
                        continue
                    if p.ppid() in own:
                        own.add(pid)
                        continue
                    if nm in names:
                        box['n'][nm] = box['n'].get(nm, 0) + 1
                except psutil.Error:
                    continue
            box['sec'] = time.monotonic() - t0
            time.sleep(0.05)
    th = threading.Thread(target=poll, daemon=True)
    th.start()
    _STARTS = {'th': th, 'box': box, 'names': list(names)}
    return None


def supervise_flags_proc_starts(auto_fix=False):
    """Build INFO supervise line summarizing prefetched process start counts."""
    global _STARTS
    s, _STARTS = _STARTS, None
    if not s:
        return None
    s['box']['stop'] = True
    s['th'].join(2)
    sec = float(s['box']['sec'])
    if sec < 5:
        return None
    per = ' · '.join(f"{x} {int(s['box']['n'].get(x, 0)) * 3600 / sec:,.0f}" for x in s['names'])
    return {'level': 'INFO', 'what': f'PROCESS STARTS: per hour {per} (sampled {int(sec)} s this sweep, its own children left out)',
            'action': 'Nothing to do; many git starts: kitty (kind fix) looks for a loop.'}


# ---- logs: age and size caps (bossy.py cleanup)
# lines older than logs.keepDays or over logs.maxMB roll into logs-summary.jsonl per stream and month; retired lessons stay raw
LOG_TRIM = {'signals': ('skill', 'kind', 'text'), 'decisions-log': ('event', 'agent', 'question'), 'deploy-log': ('event', 'target', 'note'), 'scope-log': ('event', 'mr')}


def _by(o, keys, i):
    return o.get(keys[i]) if i < len(keys) else None


def _log_keeps(sn, o):
    """A line that never rolls out: a retired lesson; a standing rule's approval line (decide_rules.rule_in_force reads it)."""
    return sn == 'signals' and o.get('kind') == 'retired' or sn == 'decisions-log' and str(o.get('event')).startswith('rule-')


def log_trim(dry_run=False, now=None):
    """Trim aged log streams -> [{stream, rolled, kept, days}]."""
    now = now or util.now()
    out = []
    rs = paths.kit_path('last-retro')
    if not dry_run and osp.exists(rs):
        t = util.parse_at(jsonio.read_text(rs).strip())
        if t:
            obs('logs.keepDays', (now - t).total_seconds() / 86400, 'signals')
    sum_f = paths.kit_path('logs-summary', create=True)
    seen = set()
    for o in jsonio.read_jsonl(sum_f):
        seen.add(f"{o.get('stream')}|{o.get('period')}|{o.get('from')}|{o.get('to')}|{o.get('n')}")
    for sn in sorted(LOG_TRIM):
        f = paths.kit_path(sn)
        if not osp.exists(f):
            continue
        if not dry_run:
            obs('logs.maxMB', osp.getsize(f) / MB, sn)   # its size each cleanup: the cap's data
        by = LOG_TRIM[sn]
        cut = now - datetime.timedelta(days=util.fparam('logs.keepDays', None, sn))
        old, keep = [], []
        with locks.locked(f):
            with open(f, 'rb') as fh:
                raw = fh.read()
            n0 = len(raw)
            for ln in (x for x in re.split(r'\r?\n', raw.decode('utf-8', 'replace')) if x):
                try:
                    o = json.loads(ln)
                except ValueError:
                    o = None
                at = util.parse_at((o or {}).get('at')) if isinstance(o, dict) else None
                if not at or at >= cut or _log_keeps(sn, o):
                    keep.append(ln)
                else:
                    old.append(o)
            cap = util.fparam('logs.maxMB', None, sn) * MB   # over logs.maxMB on top of the age: the oldest kept lines roll too, until half the cap is left
            kb = sum(len(x.encode('utf-8')) + 1 for x in keep)
            if cap > 0 and kb > cap:
                k2, keep = keep, []
                for ln in k2:
                    try:
                        o = json.loads(ln)
                    except ValueError:
                        o = None
                    if kb > cap / 2 and isinstance(o, dict) and util.parse_at(o.get('at')) and not _log_keeps(sn, o):
                        old.append(o)
                        kb -= len(ln.encode('utf-8')) + 1
                    else:
                        keep.append(ln)
            if dry_run or not old:
                if old:
                    out.append({'stream': sn, 'rolled': len(old), 'kept': len(keep), 'days': round((now - cut).total_seconds() / 86400)})
                continue
            groups = {}
            for o in old:
                groups.setdefault(util.parse_at(o['at']).astimezone().strftime('%Y-%m'), []).append(o)
            for per, g in groups.items():
                cnt = {}
                for x in g:
                    kk = f'{_by(x, by, 0) or ""}' + (f'/{_by(x, by, 1)}' if _by(x, by, 1) else '')
                    cnt[kk] = cnt.get(kk, 0) + 1
                fc = {}
                for x in g:
                    t = str(_by(x, by, 2) or '')
                    if t:
                        fc[t] = fc.get(t, 0) + 1
                facts = [f'{c}x {t[:160]}' for t, c in sorted(fc.items(), key=lambda kv: -kv[1])[:5]]
                ats = sorted(util.parse_at(x['at']) for x in g)
                frm, to = ats[0].isoformat(), ats[-1].isoformat()
                if f'{sn}|{per}|{frm}|{to}|{len(g)}' not in seen:
                    log.write_log('logs-summary', 'summary', {'at': stamp(now), 'stream': sn, 'period': per, 'n': len(g), 'from': frm, 'to': to, 'by': cnt, 'facts': facts})
            with open(f, 'r+b') as fh:   # lines appended since the first read: kept
                fh.seek(n0)
                tail = fh.read().decode('utf-8', 'replace')
                b = ''.join(x + '\n' for x in keep + [t for t in re.split(r'\r?\n', tail) if t]).encode('utf-8')
                fh.seek(0)
                fh.write(b)
                fh.truncate(len(b))
        out.append({'stream': sn, 'rolled': len(old), 'kept': len(keep), 'days': round((now - cut).total_seconds() / 86400)})
    return out


def limit_log_file(file, ctx, dry_run=False):
    """Limit-KitLogFile: a line file over logs.maxMB loses its oldest lines until half the cap is left -> MB cut, else None."""
    ln = osp.getsize(file) if osp.exists(file) else 0
    cap = util.fparam('logs.maxMB', None, ctx) * MB
    if cap <= 0 or ln <= cap:
        return None
    if dry_run:
        return round((ln - cap / 2) / MB, 1)
    with locks.locked(file):
        try:   # a live writer holding it: next cleanup
            fh = open(file, 'r+b')
        except OSError:
            return None
        with fh:
            size = fh.seek(0, 2)
            fh.seek(int(max(0.0, size - cap / 2)))
            b = fh.read()
            i = b.find(b'\n') + 1   # from the first whole line
            fh.seek(0)
            fh.write(b[i:])
            fh.truncate(len(b) - i)
            return round((size - (len(b) - i)) / MB, 1)


def _files(d, exts, recurse):
    out = []
    if not osp.isdir(d):
        return out
    for root, ds, fs in os_.walk(d):
        out += [osp.join(root, f) for f in fs if exts is None or osp.splitext(f)[1].lower() in exts]
        if not recurse:
            break
    return out


def log_caps(actions, dry_run=False, gone=None, size=None):
    """Enforce retention age/size caps across kit logs and history files -> (note lines, freed bytes)."""
    notes, freed = [], 0
    env_logs = osp.abspath(paths.kit_path('localenv-logs'))   # local env rotates these (logMaxMB): a rewrite races the writer
    lg = osp.abspath(paths.kit_path('logs')).rstrip('\\/')
    cache = paths.kit_path('cache')
    cap_files = [{'f': f, 'c': 'logs' if osp.dirname(f).lower() == lg.lower() else osp.basename(osp.dirname(f))}
                 for f in _files(lg, ('.log', '.jsonl', '.txt'), True) if not f.lower().startswith(env_logs.lower())]
    cap_files += [{'f': f, 'c': 'cache'} for f in _files(cache, ('.log', '.jsonl', '.txt'), False)]
    for s in list(log.LOG.get('streams') or []) + ['disk-writes', 'kit-tests-history']:
        sf = log.log_file(s) if s in log.LOG['streams'] and s in paths.MAP['durable'] else paths.kit_path(s) if s in paths.MAP['durable'] else ''   # params-changes: the main clone's file
        if sf and s not in LOG_TRIM and osp.exists(sf):
            cap_files.append({'f': sf, 'c': s})
    if not dry_run:
        grp = {}
        for cf in cap_files:
            grp.setdefault(cf['c'], []).append(osp.getsize(cf['f']))
        for c, ls in grp.items():
            obs('logs.maxMB', max(ls) / MB, c)
    for cf in cap_files:
        cut = limit_log_file(cf['f'], cf['c'], dry_run)
        if cut:
            freed += int(cut * MB)
            actions.append({'mb': cut, 'why': 'trimmed oldest lines (over logs.maxMB)', 'path': cf['f']})
    data_cap = util.fparam('logs.maxMB', None, 'data') * MB
    sd = osp.dirname(paths.kit_path('tracking'))
    for jf in _files(cache, ('.json',), False) + _files(sd, ('.json',), False):
        if osp.getsize(jf) > data_cap:
            notes.append(f'data file over logs.maxMB (JSON, not trimmed; fix its writer): {jf} {round(osp.getsize(jf) / MB, 1)} MB')
    ad = paths.kit_path('audit')   # the audit folder over logs.auditMaxMB: its oldest days go first, the newest stays
    days = []
    if osp.isdir(ad):
        for e in sorted(os.scandir(ad), key=lambda e: e.name):
            if e.is_dir():
                days.append((e.path, int(size(e.path) if size else sum(osp.getsize(f) for f in _files(e.path, None, True)) or 0)))
    tot = sum(b for _, b in days)
    if not dry_run and tot:
        obs('logs.auditMaxMB', tot / MB)
    acap = util.fparam('logs.auditMaxMB') * MB
    for p, b in days[:-1]:
        if tot <= acap:
            break
        if gone:
            gone(p, 'audit over logs.auditMaxMB (oldest day first)')
        tot -= b
    for x in log_trim(dry_run):   # signals, decisions, deploys
        actions.append({'mb': 0, 'why': f"rolled into logs-summary.jsonl ({x['days']} d kept raw)", 'path': f"{x['stream']}: {x['rolled']} line(s), {x['kept']} kept"})
    return notes, freed
