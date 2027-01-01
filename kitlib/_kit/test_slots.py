"""Kit test slots: kitTests.slots (auto, or a fixed number) long-lived folders under kitTests.slotRoot, shared machine-wide by every kit_tests.py run
(agents', the land train's, the idle run's); one xdist worker per slot. A slot <root>/<n>/ holds the worker's kit copies (kit/, module/)
and a git checkout (git/.claude + git/origin.git + one linked worktree), reset to the tree under test (conftest.py slot_git).
Leases: <root>/<n>.json = leases.new_lease + {slot, kind, tree, kit, branch}; live while the runner (pid + start) or a process
it started lives (runner_children), then freed at the next look of a waiting run.
A run's leases also stand in the gate ledger (crafty.py check counts them, SLOT_GB each).
Order (one pool.lock holder decides): 1. the train (kind train; a land conductor's train_hold) is served first, from every free slot;
2. agent and idle runs wait while a train runs or waits; together they hold at most slots - 1 (one slot stays free for the train, so it
never waits behind them; a train waits only for its own earlier run). The first free slot goes to a waiting landing job (KIT_TESTS_LANDING), each
further one to the agent holding the fewest, then the oldest. A set number: an agent run takes at most RUN_SLOTS; auto: one that waits alone takes all it wants. A wide run (idle) also waits for no other agent lease. Queued past wait_minutes -> None (kit_tests.py QUEUED-SKIP).
auto (_auto): <root>/auto.json = {n: the count now, grow: open, at: the last new slot or grant, seen, cpu, freeGB}, changed by waiting runs only:
each averages the CPU over SAMPLE_S s outside pool.lock before it may take a slot. An empty pool offers all that fits the free CPU and
memory; a pool in use one more slot, then none until that one's load shows (SETTLE_S). Closed at CPU_STOP or near the build gate's
keep-free memory, open again under CPU_START: while closed no new slot and a freed one stays free; a running test is never stopped.
Never under 2 nor over maximum(); CPU or memory unreadable: AUTO_N.
Usage: import from kit_tests.py, bossy supervise / dashboard / cleanup (no CLI). Exit codes: none (library).
Sections: L36-125 pool · L128-308 lease · L311-390 show and prune"""
import collections, contextlib, json, os, re, time
import os.path as osp

from . import config, leases, os_, paths
from .jsonio import read_json, write_atomic
from .locks import locked
from .proc import pid_alive, pid_start

SLOT_GB = 0.5   # an xdist worker with its kit children, for the build gate's promise
KINDS = ('train', 'agent', 'wide')
AUTO_N = 5   # the count when CPU or memory cannot be read
RUN_SLOTS = 3   # xdist runs by file, the longest one sets the time: 2206 runs of 1-10 areas replayed in xdist's order (2026-12-24): 3 slots take 7 % longer than 11, 4 slots 3 %
CORES_PER_SLOT = 3   # cores one slot's tests keep busy: a slot's expected load and the machine's maximum
CPU_START, CPU_STOP = 70, 85   # % used: a closed pool opens under START, an open one closes at STOP
MEM_START = 1.25   # x the keep-free memory: a closed pool opens
SAMPLE_S, SETTLE_S = 5, 30   # one CPU average; a new slot's tests show their load after this


# ---- pool: count, root, slot dirs, the ledger entry
def fixed():
    """kitTests.slots as a set number (min 2: one slot always kept for the train), 0 for auto."""
    from .params import param
    try:
        return max(2, int(float(param('kitTests.slots'))))
    except (TypeError, ValueError, OverflowError):
        return 0


def _mem():
    """gate.sys_mem with the gate's keep-free floor (keep), None when unreadable."""
    from . import gate
    try:
        m = gate.sys_mem()
        return {**m, 'keep': gate.keep_free_gb(m)} if m['TotalGB'] else None
    except Exception:   # an OS call that fails
        return None


def maximum():
    """The most slots there can be: the set number, or what the machine's cores and memory hold."""
    n = fixed()
    if n:
        return n
    m, cores = _mem(), os.cpu_count()
    return max(2, min(cores // CORES_PER_SLOT, int((m['TotalGB'] - m['keep']) / SLOT_GB))) if m and cores else AUTO_N


def sample():
    """The machine's load {at: its start, cpu: % averaged over SAMPLE_S, freeGB, keep, cores}, None when unreadable; always takes SAMPLE_S."""
    at, cpu = time.time(), None
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=SAMPLE_S)
    except Exception:   # no psutil or no counter
        time.sleep(SAMPLE_S)
    m, cores = _mem(), os.cpu_count()
    if cpu is None or not m or not cores:
        return None
    free = min(m['AvailGB'], m.get('CommitFreeGB', m['AvailGB']))   # what Windows can still promise, as the build gate
    return {'at': at, 'cpu': cpu, 'freeGB': free, 'keep': m['keep'], 'cores': cores}


def _auto(st, s, live, most):
    """The next auto.json state from the last one, a sample (None: unreadable) and the live leases (header "auto")."""
    agents = sum(1 for o in live.values() if o.get('kind') != 'train')
    if not s:
        return {**st, 'n': max(AUTO_N, agents + 1), 'grow': False, 'cpu': None, 'freeGB': None}
    if st.get('grow'):
        is_open = s['cpu'] < CPU_STOP and s['freeGB'] >= s['keep'] + SLOT_GB
    else:
        is_open = s['cpu'] < CPU_START and s['freeGB'] >= s['keep'] * MEM_START
    fit = int(min((CPU_STOP - s['cpu']) * s['cores'] / 100 / CORES_PER_SLOT, (s['freeGB'] - s['keep']) / SLOT_GB)) if is_open else 0
    top = min(most, agents + 1 + fit)
    n, at = st.get('n') or AUTO_N, st.get('at') or 0
    if not live:   # no load of ours to wait for
        n = top
    elif n < top and n <= agents + 1 and not -600 < s['at'] - at < SETTLE_S:   # the last one is taken and its load was there to sample (over 10 min ahead: the clock was set back)
        n, at = n + 1, time.time()
    return {**st, 'n': max(2, agents + 1, min(n, top)), 'grow': is_open, 'at': at, 'cpu': round(s['cpu']), 'freeGB': s['freeGB']}


def auto_state(rt):
    o = read_json(osp.join(rt, 'auto.json'))
    return o if isinstance(o, dict) else {}


def root(kit=None):
    """kitTests.slotRoot (relative: from the main clone), else <main runtime>/tmp/kit-test-slots."""
    from .config import setting
    main = paths.main_clone(kit or paths.KIT_DIR)
    r = str(setting('kitTests.slotRoot', '', kit=main) or '')
    return osp.normpath(osp.join(main, r) if r and not osp.isabs(r) else r or osp.join(paths.kit_path('tmp', kit=main), 'kit-test-slots'))


def slot_dir(n, rt=None):
    return osp.join(rt or root(), str(n))


def _ledger(pid, nums, owner='', rt=None):
    """The runner's gate ledger entry (<ledger>/<pid>.json): its slots' memory counts as promised; none left -> removed."""
    f = osp.join(paths.kit_path('build-gate', kit=paths.main_clone(paths.KIT_DIR)), f'{pid}.json')   # the machine's gate: a worktree kit's runtime is its own
    if not nums:
        with contextlib.suppress(OSError):
            os.remove(f)
        return
    os.makedirs(osp.dirname(f), exist_ok=True)
    write_atomic(f, json.dumps({'pid': pid, 'start': pid_start(pid), 'owner': owner, 'need': round(SLOT_GB * len(nums), 1), 'kind': 'kit-tests',
                                'cmd': f"kit_tests.py slots {','.join(map(str, nums))}", 'dir': rt or root(), 'started': paths.kit_stamp()}, indent=2))


# ---- lease: live leases, queue, acquire, release, train hold
RUN_ENV = 'KIT_TESTS_RUN'   # <pid>|<start> of the runner, in the environment of all it starts (kit_tests.py, conftest.py clean_env)


def run_mark(pid, start):
    return f'{pid}|{start}'


def runner_children(o):
    """The pids of the living processes a runner (a lease's pid, pidStart) started: those carrying its RUN_ENV mark and all below them. Never by
    the runner's pid alone: the OS gives it to others. The shared test mysqld has no mark."""
    import psutil
    from . import clock
    t0 = clock.parse(o.get('pidStart') or '')
    t0, mark, out = t0.timestamp() - 2 if t0 else 0, run_mark(o.get('pid'), o.get('pidStart')), []
    for _, pid in sorted((t, pid) for pid, (t, _) in os_.proc_starts().items() if pid and t >= t0):
        if pid in out:
            continue
        with contextlib.suppress(psutil.Error, OSError):   # gone meanwhile, or another user's: none of a run's
            p = psutil.Process(pid)
            if p.environ().get(RUN_ENV) == mark:
                out.append(pid)
                out += [c.pid for c in p.children(recursive=True) if c.pid not in out]   # psutil compares the start times
    return out


def _live(o, seen):
    """The lease's runner lives, or a process it started does (o['orphans']); seen: {run mark: orphans}, one scan per runner."""
    alive, k = pid_alive(o.get('pid'), o.get('pidStart')), run_mark(o.get('pid'), o.get('pidStart'))   # asked once: it may end between two looks
    if not alive and k not in seen:
        seen[k] = runner_children(o)
    o['orphans'] = [] if alive else seen[k]
    return alive or bool(o['orphans'])


def held(rt=None, write=True):
    """{slot: lease} of the live leases; one whose runner and all it started are gone is removed (logged).
    write=False (a reader without pool.lock: dashboard, board show): nothing removed."""
    rt, out, seen = rt or root(), {}, {}
    for n in sorted(int(x[:-5]) for x in (os.listdir(rt) if osp.isdir(rt) else []) if re.fullmatch(r'\d+\.json', x)):
        f = osp.join(rt, f'{n}.json')
        o = read_json(f) if osp.isfile(f) else None
        if not isinstance(o, dict):
            continue
        if _live(o, seen):
            out[n] = o
            continue
        if not write:
            continue
        with contextlib.suppress(OSError):
            os.remove(f)
        leases.write_lease_log('release', 'test-slot', str(n), o, 'reclaim: its runner and all it started are gone')
    return out


def _queue(rt):
    q = osp.join(rt, 'queue')
    out = []
    for nm in os.listdir(q) if osp.isdir(q) else []:
        if not (m := re.fullmatch(r'(\d+)\.json', nm)):
            continue   # another run's half-written file
        o = read_json(osp.join(q, nm))
        if isinstance(o, dict) and pid_alive(o.get('pid'), o.get('pidStart')):
            out.append(o)
        elif isinstance(o, dict) or not pid_alive(int(m[1])):   # unreadable now, its process alive: kept
            with contextlib.suppress(OSError):
                os.remove(osp.join(q, nm))
    return sorted(out, key=lambda o: (str(o.get('at')), int(o.get('pid') or 0)))


def _grant(me, live, waiting, n, cap=False):
    """The slots `me` may take now under the order (header), [] = wait; cap: n is a set number."""
    keep = 0 if me['kind'] == 'train' else AUTO_N   # an older checkout's train looks at 1..5 only: that number stays free for it
    free = lambda k: [i for i in range(1, n + len(live) + 2) if i not in live and i != keep][:max(0, k)]   # auto: a held slot's number may be over n
    trains = [w for w in waiting if w['kind'] in ('train', 'hold')]
    if me['kind'] == 'train':
        n = max(n, 1 + sum(1 for o in live.values() if o.get('kind') != 'train'))   # a set number under the held slots: its slot stays
        mine = [w for w in trains if w['kind'] == 'train']
        return free(min(me['want'], n - len(live))) if mine and mine[0]['pid'] == me['pid'] else []
    if trains or any(o.get('kind') == 'train' for o in live.values()):
        return []
    runs = [w for w in waiting if w['kind'] in ('agent', 'wide')]   # oldest first (_queue)
    if runs and 'agent' not in runs[0]:   # an older checkout's run: it goes by age under its fixed 5; nobody passes it
        return []
    hold, got = collections.Counter(o.get('agent') for o in live.values()), collections.Counter()
    turn = lambda w: (not w.get('landing') or got[w['pid']] > 0, hold[w.get('agent')], str(w.get('at')), w['pid'])
    order = sorted((w for w in runs if 'agent' in w), key=turn)   # an older checkout's run further back: no slot waits for it
    wide = next((i for i, w in enumerate(order) if w['kind'] == 'wide'), len(order))
    if order and wide == 0:   # its turn: it runs alone, nobody passes it
        return free(min(me['want'], n - 1)) if order[0]['pid'] == me['pid'] and not live else []
    most = RUN_SLOTS if cap else n
    for _ in range(n - 1 - len(live)):
        left = [w for w in order[:wide] if got[w['pid']] < min(most, int(w.get('want') or 1))]
        if not left:
            break
        w = min(left, key=turn)
        hold[w.get('agent')] += 1
        got[w['pid']] += 1
    return free(got[me['pid']])


def acquire(kind, want, tree='', kit='', wait_minutes=60.0, say=print, rt=None, agent='', poll=2.0):
    """Lease up to `want` slots (at least 1) for this process -> [slot numbers], None when queued past wait_minutes."""
    assert kind in KINDS, kind
    branch = ''
    with contextlib.suppress(Exception):   # before pool.lock: no child process while it is held
        from .proc import git
        branch = (git(kit, 'rev-parse', '--abbrev-ref', 'HEAD').out or '').strip() if kit else ''
    rt, who = rt or root(), agent or os.environ.get('KIT_AGENT', '') or branch or 'kit-tests'
    me = {'kind': kind, 'pid': os.getpid(), 'pidStart': pid_start(os.getpid()), 'at': paths.kit_stamp(), 'want': max(1, int(want)), 'agent': who, 'landing': bool(os.environ.get('KIT_TESTS_LANDING'))}
    qf = osp.join(rt, 'queue', f'{me["pid"]}.json')
    os.makedirs(osp.dirname(qf), exist_ok=True)
    write_atomic(qf, json.dumps(me))
    since, told = time.time(), False
    last = since
    try:
        while True:   # write-ok: a waiting tick only removes a dead lease or saves a changed auto count; a grant writes once and returns
            held(rt, write=False)   # a dead runner's process scan fills psutil's cache here, not while others wait for the lock
            config.reload()   # cached per process: a waiting run follows a changed kitTests.slots
            n, most = fixed(), maximum()
            auto = not n
            load = sample() if auto else None
            with locked(osp.join(rt, 'pool')):
                live = held(rt)
                if auto:
                    was = auto_state(rt)
                    st = _auto(was, load, live, most)
                    n = st['n']
                take = _grant(me, live, _queue(rt), n, cap=not auto)
                if auto and (take or any(st.get(k) != was.get(k) for k in ('n', 'grow', 'at'))):
                    write_atomic(osp.join(rt, 'auto.json'), json.dumps({**st, 'seen': time.time(), **({'at': time.time()} if take else {})}))
                if take:
                    for s in take:
                        o = {**leases.new_lease(who, pid=me['pid']),
                             'slot': s, 'kind': kind, 'tree': tree, 'kit': kit, 'branch': branch}
                        write_atomic(osp.join(rt, f'{s}.json'), json.dumps(o, indent=2))
                        leases.write_lease_log('acquire', 'test-slot', str(s), o)
                    _ledger(me['pid'], take, agent or branch, rt)
                    return take
            if not told:
                told = True
                say(f'kit-tests: queued for a test slot ({kind}; {len(live)} of {n} held: {", ".join(f"{s} {o.get("kind")} {o.get("branch") or o.get("agent")}" for s, o in sorted(live.items()))})')
            now = time.time()
            if now - last > 180:   # the machine slept: that is not waiting time
                since += now - last
            last = now
            if (now - since) / 60 > wait_minutes:
                return None
            if not auto:   # a sample takes its own time
                time.sleep(poll)
    finally:
        with contextlib.suppress(OSError):
            os.remove(qf)


def release(nums, rt=None):
    """Free this process's leases among nums (another runner's are never touched)."""
    rt = rt or root()
    with locked(osp.join(rt, 'pool')):
        for s in nums:
            f = osp.join(rt, f'{s}.json')
            o = read_json(f) if osp.isfile(f) else None
            if isinstance(o, dict) and int(o.get('pid') or 0) == os.getpid():
                with contextlib.suppress(OSError):
                    os.remove(f)
                leases.write_lease_log('release', 'test-slot', str(s), o)
    _ledger(os.getpid(), [], rt=rt)


@contextlib.contextmanager
def train_hold(rt=None):
    """The land conductor's turn (land_train.train_test): agent runs queue behind it between its kit_tests.py chunks too."""
    rt = rt or root()
    f = osp.join(rt, 'queue', f'{os.getpid()}.json')
    os.makedirs(osp.dirname(f), exist_ok=True)
    write_atomic(f, json.dumps({'kind': 'hold', 'pid': os.getpid(), 'pidStart': pid_start(os.getpid()), 'at': paths.kit_stamp(), 'want': 0}))
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.remove(f)


# ---- show and prune: the dashboard tile, board show lines, /learny (supervise cleanup)
def status(rt=None):
    """{max: the count now, auto: how it was set ('': a fixed number), used, queued, rows: [{slot, kind, holder, branch, tree, ageMin, orphans}]}
    for the dashboard and board show."""
    rt, n, auto = rt or root(), fixed(), ''
    if not n:
        st, most = auto_state(rt), maximum()
        n = st.get('n') or min(AUTO_N, most)
        load = 'CPU or memory unreadable' if st.get('cpu') is None else f"CPU {st['cpu']}%, {st.get('freeGB')} GB free"
        auto = f'auto, at most {most}' + (f"; {load} at {time.strftime('%H:%M', time.localtime(st['seen']))}" if st.get('seen') else '')
    if not osp.isdir(rt):
        return {'max': n, 'auto': auto, 'used': 0, 'queued': 0, 'rows': []}
    live, now = held(rt, write=False), time.time()   # a reader never removes or rewrites a lease: only pool.lock holders do
    rows = []
    for s, o in sorted(live.items()):
        at = leases._dt(o.get('at'))
        rows.append({'slot': s, 'kind': o.get('kind'), 'holder': o.get('agent'), 'branch': o.get('branch'), 'tree': str(o.get('tree') or '')[:8],
                     'ageMin': round((now - at.timestamp()) / 60) if at else None, 'orphans': o['orphans']})
    return {'max': max(n, len(rows)), 'auto': auto, 'used': len(rows), 'queued': len([w for w in _queue(rt) if w['kind'] != 'hold']), 'rows': rows}


def gone_note(r):
    return f" (runner gone, freed when process {', '.join(map(str, r['orphans'][:5]))} ends)" if r['orphans'] else ''


def lines(rt=None):
    """board show: the count now, then one line per held slot."""
    st = status(rt)
    head = f"  test slots: {st['used']} of {st['max']} held" + (f", {st['queued']} queued" if st['queued'] else '') + (f" ({st['auto']})" if st['auto'] else '')
    return [head] + [f"  test slot {r['slot']}: {r['kind']} {r['branch'] or r['holder']} tree {r['tree'] or '?'} for {r['ageMin']} min"
            + gone_note(r) for r in st['rows']]


def broken(d):
    """Why slot folder d's git checkout cannot be reset ('' = fine or not built yet): no HEAD, or its alternate object store is gone."""
    repo = osp.join(d, 'git', '.claude')
    if not osp.isdir(repo):
        return ''
    alt = osp.join(repo, '.git', 'objects', 'info', 'alternates')
    for ln in (open(alt, encoding='utf-8').read().splitlines() if osp.isfile(alt) else []):
        if ln.strip() and not osp.isdir(ln.strip()):
            return f'alternate object store {ln.strip()} is gone'
    from .proc import git
    r = git(repo, 'rev-parse', '--verify', '-q', 'HEAD^{tree}', timeout=60)   # param-ok: hang bound
    return '' if r.code == 0 else f'no readable HEAD ({(r.err or r.out or "").strip()[:80]})'


LEGACY_IDLE_H = 6   # the old per-worker pools (<i>-kit claims, kit-test-git) of a run still on older code stay this long


def prune(gone, rt=None, dry_run=False):
    """/learny (supervise cleanup): an unleased slot whose checkout is broken goes (its next lease rebuilds it), so do slots past
    maximum() and idle leftovers of the old per-worker pools. gone(path, why) is cleanup's remover (it honours dry_run);
    pool.lock is held only to move a condemned slot aside (<n>.dead), never during git or a delete."""
    rt = rt or root()
    if not osp.isdir(rt):
        return
    idle = lambda p: time.time() - osp.getmtime(p) > LEGACY_IDLE_H * 3600
    live, n = held(rt, write=False), maximum()
    for nm in sorted(os.listdir(rt)):
        p = osp.join(rt, nm)
        if re.fullmatch(r'\d+', nm):
            why = '' if int(nm) in live else 'test slot past kitTests.slots' if int(nm) > n else broken(p)
            if why and not dry_run:
                dead = f'{p}.{time.time_ns()}.dead'   # an older <n>.dead may still be there
                try:
                    with locked(osp.join(rt, 'pool')):
                        if int(nm) in held(rt):
                            continue   # leased meanwhile: its runner resets it
                        os.rename(p, dead)
                except OSError:
                    continue   # this slot waits for the next sweep, the rest of the clean-up runs
                p = dead
            if why:
                gone(p, f'{why} (rebuilt on its next lease)')
        elif re.fullmatch(r'\d+-\w+(\.claim)?|.*\.(new|dead)', nm) and (idle(p) or nm.endswith('.dead') and nm.split('.')[0].isdigit()):
            gone(p, 'old per-worker kit test slot' if '-' in nm else 'condemned test slot')
    old = osp.join(osp.dirname(rt), 'kit-test-git')
    if osp.isdir(old) and idle(old):
        gone(old, 'old kit test git template pool (test slots replace it)')
