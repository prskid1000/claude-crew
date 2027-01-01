"""Memory gate, GPU and named locks: crafty check / gate, local-model, supervise.
sys_mem keys: TotalGB, AvailGB, FreeGB, CacheGB, CommitGB, CommitFreeGB (Windows only). Each def names its old function.
Sections: L22-237 memory · L240-402 gpu · L405-501 locks
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import contextlib, datetime, json, math, os, re, sys, time
import os.path as osp

from . import paths
from .config import setting
from .jsonio import dumps, read_for_write, read_json, read_state, read_text, write_atomic
from .locks import locked
from .leases import _dt, _now, write_lease_log
from .locks import machine_lock
from .proc import pid_alive, pid_start, run_exe

_GPU = {'dropped': [], 'new': False, 'no_smi_said': False}   # $script:KitGpuDropped / KitGpuNew / KitGpuNoSmiSaid
GPU_REFUSED = None    # $script:KitGpuRefused: the holder that kept use_gpu waiting past its minutes
_LOCK = {'dropped': []}   # $script:KitLockDropped
LAND_SWEEP = False    # $script:KitLandSweep: a land sweep checks pid-less lock holders by their dir's tests / lease


# ---- memory: RAM, CPU, the gate's arithmetic
def sys_mem():
    """Get-SysMem -> {TotalGB, AvailGB, FreeGB, CacheGB, CommitGB[, CommitFreeGB]} (1 decimal; Cache / Commit 0 where the OS has none)."""
    gb = 1 << 30
    cache = commit = 0.0
    more = {}
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes

        class PI(ctypes.Structure):   # GetPerformanceInfo: CommitTotal, SystemCache in pages (= perf Memory counters)
            _fields_ = [('cb', wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in (
                'CommitTotal', 'CommitLimit', 'CommitPeak', 'PhysicalTotal', 'PhysicalAvailable', 'SystemCache', 'KernelTotal',
                'KernelPaged', 'KernelNonpaged', 'PageSize')] + [(n, wintypes.DWORD) for n in ('HandleCount', 'ProcessCount', 'ThreadCount')]
        pi = PI()
        pi.cb = ctypes.sizeof(PI)
        ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb)
        ps = pi.PageSize
        total, avail = pi.PhysicalTotal * ps / gb, pi.PhysicalAvailable * ps / gb
        free, cache, commit = avail, _pdh_bytes(r'\Memory\Cache Bytes') / gb, pi.CommitTotal * ps / gb
        more = {'CommitFreeGB': round((pi.CommitLimit - pi.CommitTotal) * ps / gb, 1)}   # what new memory can still be promised: at 0 a start fails with RAM free
    elif sys.platform == 'darwin':
        total = float(run_exe('sysctl', ['-n', 'hw.memsize'], 10).out or 0) / gb
        vm = run_exe('vm_stat', [], 10).out.splitlines()
        page = float(m.group(1)) if vm and (m := re.search(r'page size of (\d+)', vm[0])) else 4096.0
        n = {m.group(1): float(m.group(2)) for l in vm if (m := re.match(r'^(Pages [^:]+):\s+(\d+)', l))}
        free = (n.get('Pages free', 0) + n.get('Pages speculative', 0)) * page / gb
        avail = free + (n.get('Pages inactive', 0) + n.get('Pages purgeable', 0)) * page / gb
    else:
        with open('/proc/meminfo', encoding='utf-8') as fh:
            m = {x.group(1): float(x.group(2)) for l in fh if (x := re.match(r'^(\w+):\s+(\d+)', l))}
        total, free = m['MemTotal'] / (1 << 20), m['MemFree'] / (1 << 20)
        avail = (m['MemAvailable'] if 'MemAvailable' in m else m['MemFree'] + m.get('Cached', 0) + m.get('Buffers', 0)) / (1 << 20)
        commit = m.get('Committed_AS', 0) / (1 << 20)
    return {'TotalGB': round(total, 1), 'AvailGB': round(avail, 1), 'FreeGB': round(free, 1), 'CacheGB': round(cache, 1), 'CommitGB': round(commit, 1), **more}


def _pdh_bytes(counter):
    """One Windows perf counter value (PDH, English name; = Win32_PerfFormattedData_PerfOS_Memory); 0 when unreadable."""
    import ctypes
    from ctypes import wintypes
    pdh = ctypes.windll.pdh if os.name == 'nt' else None
    if not pdh:
        return 0.0
    q, c = ctypes.c_void_p(), ctypes.c_void_p()

    class FMT(ctypes.Structure):
        _fields_ = [('CStatus', wintypes.DWORD), ('pad', wintypes.DWORD), ('largeValue', ctypes.c_longlong)]
    v = FMT()
    try:
        if pdh.PdhOpenQueryW(None, None, ctypes.byref(q)) or pdh.PdhAddEnglishCounterW(q, counter, None, ctypes.byref(c)) or pdh.PdhCollectQueryData(q):
            return 0.0
        return 0.0 if pdh.PdhGetFormattedCounterValue(c, 0x400, None, ctypes.byref(v)) else float(v.largeValue)   # PDH_FMT_LARGE
    finally:
        if q:
            pdh.PdhCloseQuery(q)


def free_gb():
    """Get-FreeGB: FreeGB on Windows, AvailGB elsewhere."""
    m = sys_mem()
    return m['FreeGB'] if os.name == 'nt' else m['AvailGB']


def keep_free_gb(mem=None):
    """The build gate's keep-free RAM floor (GB): CLAUDE_GATE_KEEP_FREE_GB, gate.keepFreeGB, else max(6, 15 % of RAM)."""
    for fixed in (os.environ.get('CLAUDE_GATE_KEEP_FREE_GB') or None, setting('gate.keepFreeGB')):
        with contextlib.suppress(TypeError, ValueError):   # None, or a text: the next one
            return float(fixed)
    return float(max(6, round(float((mem or sys_mem()).get('TotalGB') or 0) * 0.15)))


def commit_low(mem, add=0.0):
    """' (free commit 0.7 GB, floor 6)' when less commit than gate.keepFreeCommitGB (+ add) is free, else ''; add=inf: always, where the OS tells it (a flag's text must not change with it)."""
    from .params import param
    free, floor = (mem or {}).get('CommitFreeGB'), float(param('gate.keepFreeCommitGB'))
    return f' (free commit {free:g} GB, floor {floor:g})' if free is not None and free < floor + add else ''


def commit_room(mem, keep):
    """GB of free commit over gate.keepFreeCommitGB; None: another OS, or the memory check is switched off (keep <= 0)."""
    from .params import param
    free = (mem or {}).get('CommitFreeGB')
    return None if free is None or keep <= 0 else float(free) - float(param('gate.keepFreeCommitGB'))


def commit_ok(mem, need, keep):
    """need GB fit into the free commit. Asked beside gate_start_ok: a long wait lowers the RAM floor, never this one (over it a start fails)."""
    room = commit_room(mem, keep)
    return room is None or room >= need


def gate_avail_gb(mem=None, keep=None):
    """GB free for new starts, to compare with keep (the caller's RAM floor; default keep_free_gb): the free RAM, or commit_room over keep when that is less."""
    m = mem or sys_mem()
    keep = keep_free_gb(m) if keep is None else keep
    ram, room = ram_avail_gb(m), commit_room(m, keep)
    return ram if room is None else round(min(ram, room + keep), 1)


def ram_avail_gb(mem=None):
    """Get-GateAvailGB: RAM free for new starts: half the file cache counts; commit over gate.commitRatio x RAM counts as used."""
    from .params import param
    m = mem or sys_mem()
    return round(float(m['AvailGB']) + 0.5 * float(m['CacheGB']) - max(0.0, float(m['CommitGB']) - float(param('gate.commitRatio')) * float(m['TotalGB'])), 1)


def hold_release_gb(h):
    """Free GB that ends a disk-rescue hold early: max(storage.rescueFloorGB, free at the rescue + storage.scanDropGB); None: old record."""
    f = (h or {}).get('free')
    return None if f is None else round(max(float(setting('storage.rescueFloorGB', 10)), float(f) + float(setting('storage.scanDropGB', 1))), 1)


def end_hold(h):
    """Mark rescue record h released in the storage state: a build's own output never brings the same hold back; a new rescue is a new record."""
    f = osp.join(paths.kit_path('storage'), 'state.json')
    with contextlib.suppress(OSError, ValueError), locked(f):   # not written: the free space decides again next time
        s = json.loads(read_text(f) or '{}')
        r = (s.get('rescues') or {}).get(h.get('drive'))
        if r and r.get('at') == h.get('at') and not r.get('released'):
            r['released'] = paths.kit_stamp('stored')
            write_atomic(f, json.dumps(s, indent=2, ensure_ascii=False))


def disk_hold(free_gb=None):
    """Active disk-rescue hold on a kit drive -> its record + until (datetime), release (GB), freeNow (GB); or None. It ends
    storage.holdMinutes after the rescue, or once the drive's free space is back at hold_release_gb (free_gb(root) or a live read)."""
    try:
        hs = json.loads(read_text(osp.join(paths.kit_path('storage'), 'state.json')) or '').get('rescues')
    except (ValueError, AttributeError):
        return None
    lim, now = float(setting('storage.holdMinutes', 60)), _now()
    for h in (hs.values() if isinstance(hs, dict) else []):
        at = _dt((h or {}).get('at'))
        if not (h and h.get('kit') and at and not h.get('released') and (now - at).total_seconds() / 60 < lim):
            continue
        rel, fn = hold_release_gb(h), None
        if rel is not None and h.get('root'):
            try:
                import shutil
                fn = round(free_gb(h['root']) if free_gb else shutil.disk_usage(h['root']).free / (1 << 30), 1)
            except OSError:
                fn = None
        if fn is not None and fn >= rel:
            end_hold(h)
            continue
        return dict(h, until=at + datetime.timedelta(minutes=lim), release=rel, freeNow=fn)
    return None


def hold_text(dh):
    """One line naming a disk_hold record: drive, start, reason (numbers), when it ends, the command to look closer."""
    at, hm = _dt(dh.get('at')), lambda d: d.astimezone().strftime('%H:%M') if d else '?'
    rel = f" or at {dh['release']:g} GB free (now {dh['freeNow']:g} GB)" if dh.get('release') is not None and dh.get('freeNow') is not None else ''
    return (f"disk-rescue hold on {dh.get('drive')} since {hm(at)} ({dh.get('reason')}); ends {hm(dh.get('until'))}{rel}; "
            f"bossy.py storage -Drive {dh.get('drive')}")


def gate_start_ok(left, keep_free, waited_min, total_gb):
    """Test-GateStart: left >= keep_free; after gate.longWaitMinutes waiting only a hard floor max(3 GB, 5 % of RAM)."""
    from .params import num
    return left >= keep_free or (waited_min >= num('gate.longWaitMinutes') and left >= max(3.0, total_gb * 0.05))


def gate_ticket(kind, cmd, median_sec=0):
    """Get-GateTicket -> {prio (-1 high, 0 agent, 1 QA, 2 background), sec, since} (KIT_PRIORITY, KIT_GATE_SINCE of a retried wait)."""
    p = {'high': -1, 'agent': 0, 'qa': 1, 'background': 2}.get(os.environ.get('KIT_PRIORITY', ''))
    if p is None:
        p = 2 if kind == 'local-ai' else (1 if kind == 'emulator' or re.search('#qa-seat', cmd or '', re.I) else 0)
    sv, now = _dt(os.environ.get('KIT_GATE_SINCE')), _now()
    since = sv if sv and sv < now and (now - sv).total_seconds() < 86400 else now
    return {'prio': p, 'sec': int(median_sec) if median_sec >= 0 else 600, 'since': paths.kit_stamp('stored', since)}


def gate_ahead(queue, pos):
    """Get-GateAhead: minutes of work ahead of position pos."""
    return math.ceil(sum(float((q or {}).get('sec') or 0) for q in list(queue)[:pos]) / 60)


def high_agents(fresh=False):
    """Collect active lane-priority agent names from params.json priority map and live priorityRuns board entries.
    fresh: the stat-checked hot file, not the 60 s memo (a long-lived envy daemon sees a new priority at once)."""
    from .params import hot, state
    from .status import read_json_files
    s, now = (hot() if fresh else state()) or {}, _now()
    p, r = s.get('priority'), s.get('priorityRuns')
    runs = [k for k, v in r.items() if (_dt(v) or now) > now] if isinstance(r, dict) else []
    out = [k for k, v in p.items() if (_dt((v or {}).get('until')) or now) > now] if isinstance(p, dict) else []
    if runs:
        out += [str(e.get('agent')) for e in read_json_files(paths.kit_path('board')) or [] if str(e.get('run')) in runs and str(e.get('status')) != 'left']
    return list(dict.fromkeys(out))


def gate_order(tickets, recent, now):
    """Get-GateOrder: class (a high owner one class up), then a gate.longWaitMinutes wait, fewer recent starts, shorter, oldest."""
    from .params import num
    high, now, long_min = high_agents(), _dt(now) or _now(), num('gate.longWaitMinutes')

    def key(t):
        since = _dt(t.get('since')) or now
        return (int(t.get('prio') or 0) - int(str(t.get('owner') or '') in high), 0 if (now - since).total_seconds() / 60 >= long_min else 1,
                int((recent or {}).get(str(t.get('owner') or '')) or 0), int(t.get('sec') or 0), since)
    return sorted(tickets or [], key=key)


def gate_ledger():
    """Return ledger folder holding `<pid>.json` files for running `crafty gate` commands."""
    return paths.kit_path('build-gate')


@contextlib.contextmanager
def gate_mutex(timeout=None):
    """Acquire machine-wide build-gate lock (`KIT_GATE_MUTEX` named mutex on Windows, file lock elsewhere)."""
    name = os.environ.get('KIT_GATE_MUTEX') or 'Global\\claude-build-gate'
    with machine_lock(name, timeout, path=osp.join(gate_ledger(), re.sub(r'[^\w.-]', '_', name)), label='gate mutex'):
        yield


# ---- gpu: exclusive per kind in gpu.exclusive (e.g. emulator lanes)
def gpu_file():
    """Return path to `<runtimes>/gpu.json` GPU lease state file."""
    return osp.join(paths.kit_path('runtimes', create=True), 'gpu.json')


def gpu_state(write=False):
    """Load GPU lease/waiting state with dead holder PIDs pruned (save_gpu_state logs dropped entries); write: the caller saves it."""
    s = (read_for_write if write else read_state)(gpu_file()) or {}
    ls, ws = [x for x in s.get('leases') or [] if x], [x for x in s.get('waiting') or [] if x]
    _GPU['dropped'] = [x for x in ls if not pid_alive(x.get('pid'), x.get('pidStart'))]
    s['leases'] = [x for x in ls if pid_alive(x.get('pid'), x.get('pidStart'))]
    s['waiting'] = [x for x in ws if pid_alive(x.get('pid'), x.get('pidStart'))]
    return s


def save_gpu_state(file, st):
    """write the GPU state; log the dropped leases (holder process ended)."""
    write_atomic(file, dumps(st))
    for d in _GPU['dropped']:
        write_lease_log('release', 'gpu', d.get('kind'), {'agent': d.get('holder'), 'at': d.get('at')}, 'holder process ended')
    _GPU['dropped'] = []


def gpu_holders(st=None):
    """Return active GPU leases combined with live processes matching `gpu.exclusive.<kind>.processes`."""
    ex = setting('gpu.exclusive', None)
    if not isinstance(ex, dict) or not ex:
        return []
    from .os_ import sys_procs
    st = st if st is not None else gpu_state()
    out = list(st.get('leases') or [])
    for k, v in ex.items():
        rx = str((v if isinstance(v, dict) else {}).get('processes') or '')
        if rx:
            out += [{'kind': k, 'holder': f"{p['Name']} pid {p['Id']}", 'pid': p['Id']} for p in sys_procs(rx, no_command_line=True)]
    return out


def gpu_probe():
    """Probe GPU VRAM usage and compute processes via nvidia-smi (or KIT_GPU_PROBE test fixture), else None."""
    if os.environ.get('KIT_GPU_PROBE'):
        return read_json(os.environ['KIT_GPU_PROBE'])
    r = run_exe('nvidia-smi', [], 20)
    if r.code:
        return None
    used = int(m.group(1)) if (m := re.search(r'(\d+)MiB\s*/\s*\d+MiB', r.out)) else 0
    q = run_exe('nvidia-smi', ['--query-gpu=memory.free', '--format=csv,noheader,nounits'], 20)
    free = int(m.group(1)) if not q.code and (m := re.search(r'(\d+)', q.out)) else None
    import psutil
    procs = []
    for m in re.finditer(r'(?m)^\|\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(?:C|G|C\+G)\s+(\S+)\s+(\d+MiB|N/A)', r.out):
        pid = int(m.group(1))
        try:
            n = re.sub(r'\.exe$', '', psutil.Process(pid).name(), flags=re.I)
        except psutil.Error:
            n = None
        mb = re.search(r'\d+', m.group(3))
        procs.append({'pid': pid, 'name': n or m.group(2), 'mb': int(mb.group(0)) if mb else None})
    return {'usedMB': used, 'freeMB': free, 'procs': procs}


def gpu_busy(kind, min_free_mb=0):
    """Check whether exclusive GPU usage or insufficient free VRAM blocks kind -> {kind, holder, vram?} | None."""
    rx = str(setting(f'gpu.exclusive.{kind}.idleExcept', '') or '')
    if not rx and min_free_mb <= 0:
        return None
    p = gpu_probe()
    if not p:
        if rx:
            return {'kind': 'gpu', 'holder': 'state unknown (nvidia-smi does not answer)'}
        if not _GPU['no_smi_said']:
            print('WARNING: GPU free-memory check skipped: nvidia-smi does not answer (no NVIDIA GPU?)', file=sys.stderr)
            _GPU['no_smi_said'] = True
        return None
    procs = p.get('procs') or []
    mbs = lambda x: f"{x.get('name')} pid {x.get('pid')} {str(x['mb']) + ' MB' if x.get('mb') is not None else 'using the GPU'}"
    if min_free_mb > 0 and p.get('freeMB') is not None and int(p['freeMB']) < min_free_mb:
        by = ', '.join(mbs(x) for x in procs) if procs else 'no listed process'
        return {'kind': 'gpu', 'vram': True, 'holder': f"needs {min_free_mb} MB free GPU memory, {p['freeMB']} MB free (held by {by})"}
    if not rx:
        return None
    f = next((x for x in procs if not re.search(rx, str(x.get('name') or ''), re.I)), None)
    if f:
        return {'kind': 'gpu', 'holder': f"{f.get('name')} pid {f.get('pid')} using {str(f['mb']) + ' MB' if f.get('mb') is not None else 'the GPU'}"}
    mx = int(setting(f'gpu.exclusive.{kind}.idleMaxMB', 512))
    if not any(re.search(rx, str(x.get('name') or ''), re.I) for x in procs) and int(p.get('usedMB') or 0) > mx:
        return {'kind': 'gpu', 'holder': f"{p.get('usedMB')} MB used (> idleMaxMB {mx})"}
    return None


def use_gpu(kind, holder, pid=None, wait_minutes=30, min_free_mb=0):
    """take the GPU for kind (one lease per kind + holder), waiting up to wait_minutes -> True; refused -> False
    (GPU_REFUSED = the holder). min_free_mb: the default for gpu.exclusive.<kind>.minFreeMB, waited on even for unlisted kinds."""
    global GPU_REFUSED
    from .net import poll_wait
    pid = pid or os.getpid()
    ex = setting('gpu.exclusive', None)
    listed = bool(ex) and kind in ex
    mn = int(setting(f'gpu.exclusive.{kind}.minFreeMB', min_free_mb)) if min_free_mb > 0 else 0
    if not listed and mn <= 0:
        return True
    me = {'kind': kind, 'holder': holder, 'pid': pid, 'pidStart': pid_start(pid), 'at': paths.kit_stamp()}
    end, said, f = time.time() + wait_minutes * 60, False, gpu_file()
    GPU_REFUSED = None
    while True:
        busy = gpu_busy(kind, mn)
        with locked(f):
            st = gpu_state(write=True)
            cand = ([h for h in gpu_holders(st) if h.get('kind') != kind] if listed else []) + ([busy] if busy else [])
            other = cand[0] if cand else None
            st['waiting'] = [w for w in st['waiting'] if w.get('pid') != pid]
            _GPU['new'] = False
            if other:
                st['waiting'].append({**me, 'heldBy': f"{other.get('kind')} {other.get('holder')}"})
            elif listed:   # one per kind + holder (a lane: its boot, then its emulator)
                old = [x for x in st['leases'] if x.get('kind') != kind or (x.get('pid') != pid and x.get('holder') != holder)]
                _GPU['new'] = len(old) == len(st['leases'])
                st['leases'] = old + [me]
            save_gpu_state(f, st)
        if not other:
            if _GPU['new']:
                write_lease_log('acquire', 'gpu', kind, {'agent': holder, 'at': me['at']})
            return True
        if not said:
            print(f"waiting for GPU: held by {other.get('kind')} {other.get('holder')}", flush=True)
            said = True
        if time.time() >= end:
            remove_gpu(pid)
            GPU_REFUSED = other
            return False
        poll_wait(30)


def remove_gpu(pid=None, holder=''):
    """Release GPU leases and waiting entries owned by matching pid or holder (logging each release)."""
    pid = pid or os.getpid()
    f = gpu_file()
    if not osp.exists(f):
        return
    mine = (lambda x: x.get('holder') == holder) if holder else (lambda x: x.get('pid') == pid)
    with locked(f):
        st = gpu_state(write=True)
        gone = [x for x in st['leases'] if mine(x)]
        st['leases'] = [x for x in st['leases'] if not mine(x)]
        st['waiting'] = [x for x in st['waiting'] if not mine(x)]
        save_gpu_state(f, st)
    for g in gone:
        write_lease_log('release', 'gpu', g.get('kind'), {'agent': g.get('holder'), 'at': g.get('at')})


def supervise_guard_gpu(auto_fix=False):
    """Summarize GPU leases and waiters for supervise; auto_fix persists cleanup of dead holder leases."""
    st = gpu_state()
    h = gpu_holders(st)
    if auto_fix and _GPU['dropped']:
        f = gpu_file()
        with locked(f):
            save_gpu_state(f, gpu_state(write=True))
    if not h and not st['waiting']:
        return None
    held = 'held by ' + ', '.join(f"{x.get('kind')} {x.get('holder')}" for x in h) if h else 'free'
    return f'gpu: {held}' + ''.join(f"; waiting for GPU: {w.get('kind')} {w.get('holder')} (held by {w.get('heldBy')})" for w in st['waiting'])


# ---- locks: machine-wide named locks (repos[].exclusiveTests, land): FIFO waiters, dead holders dropped
def lock_file():
    """Return directory holding named machine-wide lock files."""
    return paths.kit_path('locks', create=True)


def lock_holder_ok(h):
    """Return True if named lock holder process (or gate build/test/lease in land sweep) is still alive."""
    if not h.get('pid'):
        if not LAND_SWEEP:
            return True
        from .leases import update_lease
        return bool(dir_tests_running(str(h.get('dir') or ''), h) or update_lease(h))
    if pid_alive(h['pid'], h.get('pidStart')):
        return True
    from .status import read_json_files
    return any(isinstance(o, dict) and str(o.get('gate')) == str(h['pid']) and pid_alive(o.get('pid'), o.get('start')) for o in read_json_files(gate_ledger()))


def dir_tests_running(d, h=None):
    """a live python process runs worktree d's kit_tests.py; h (a lock holder): seen now, grace cleared."""
    if not d or not osp.isdir(d):
        return False
    want = osp.normcase(osp.abspath(osp.join(d, 'kitlib', 'tests', 'kit_tests.py')))
    on = False
    import psutil
    for p in psutil.process_iter(['name']):
        try:
            if not re.match(r'(?i)^python', p.info['name'] or ''):
                continue
            args = [a for a in p.cmdline()[1:] if a.endswith('kit_tests.py')]
            if args and any(osp.normcase(osp.abspath(a if osp.isabs(a) else osp.join(p.cwd(), a))) == want for a in args):   # cwd() can be denied
                on = True
                break
        except (psutil.Error, OSError):
            pass
    if on and h is not None:
        h['seen'] = paths.kit_stamp()
        if h.get('graceLeft') is not None:
            h['graceLeft'] = h['graceMin'] = None
    return on


def lock_state(land_sweep=False, write=False):
    """Load named lock state {held, waiting} pruning dead holders (save_lock_state logs releases); land_sweep: pid-less
    holders are checked by their dir's tests / lease (only the land verb)."""
    global LAND_SWEEP
    if land_sweep:
        LAND_SWEEP = True
        try:
            return lock_state(write=True)
        finally:
            LAND_SWEEP = False
    s = (read_for_write if write else read_state)(lock_file()) or {}
    h = s['held'] if isinstance(s.get('held'), dict) else {}
    _LOCK['dropped'] = []
    for k in list(h):
        if not lock_holder_ok(h[k]):
            _LOCK['dropped'].append(h.pop(k))
    return {'held': h, 'waiting': [w for w in s.get('waiting') or [] if w and lock_holder_ok(w)]}


def take_dropped(name):
    """Pop and return the holders of lock `name` the last lock_state dropped (the caller logs them)."""
    gone = [x for x in _LOCK['dropped'] if x.get('lock') == name]
    _LOCK['dropped'] = [x for x in _LOCK['dropped'] if x.get('lock') != name]
    return gone


def save_lock_state(st):
    """write the lock state; log the dropped holders (holder process ended)."""
    write_atomic(lock_file(), dumps(st))
    for d in _LOCK['dropped']:
        write_lease_log('release', 'lock', d.get('lock'), {'agent': d.get('holder'), 'at': d.get('at')}, 'holder process ended')
    _LOCK['dropped'] = []


def remove_lock(name, pid=None):
    """Release current pid's hold and wait entries for named lock, logging duration as gate.waitMinutes."""
    pid = pid or os.getpid()
    f = lock_file()
    if not osp.exists(f):
        return
    with locked(f):
        st = lock_state(write=True)
        st['waiting'] = [w for w in st['waiting'] if w.get('pid') != pid]
        x = st['held'].get(name)
        if x and x.get('pid') == pid:
            st['held'].pop(name)
        else:
            x = None
        save_lock_state(st)
    if x:
        from .params import add_obs
        write_lease_log('release', 'lock', name, {'agent': x.get('holder'), 'at': x.get('at')})
        at = _dt(x.get('at'))
        add_obs('gate.waitMinutes', (_now() - at).total_seconds() / 60 if at else 0, f'lock:{name}', default=90)
