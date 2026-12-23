"""Kit test slots: kitTests.slots (default 5) long-lived folders under kitTests.slotRoot, shared machine-wide by every kit_tests.py run
(agents', the land train's, the idle run's); one xdist worker per slot. A slot <root>/<n>/ holds the worker's kit copies (kit/, module/)
and a git checkout (git/.claude + git/origin.git + one linked worktree), reset to the tree under test (conftest.py slot_git).
Leases: <root>/<n>.json = leases.new_lease + {slot, kind, tree, kit, branch}; live while the runner (pid + start) or a process
it started lives (runner_children), then freed at the next look of a waiting run.
A run's leases also stand in the gate ledger (crafty.py check counts them, SLOT_GB each).
Order (one pool.lock holder decides): 1. the train (kind train; a land conductor's train_hold) is served first, from every free slot;
2. agent and idle runs wait while a train runs or waits, then go oldest first; together they hold at most slots - 1 (one slot stays
free for the train, so it never waits behind them; a train waits only for its own earlier run). A wide run (idle) also waits for no
other agent lease. Queued past wait_minutes -> None (kit_tests.py QUEUED-SKIP).
Usage: import from kit_tests.py, bossy supervise / dashboard / cleanup (no CLI). Exit codes: none (library).
Sections: L25-52 pool · L55-205 lease · L208-275 show and prune"""
import contextlib, json, os, re, time
import os.path as osp

from . import leases, paths
from .jsonio import read_json, write_atomic
from .locks import locked
from .proc import pid_alive, pid_start

SLOT_GB = 0.5   # an xdist worker with its kit children, for the build gate's promise
KINDS = ('train', 'agent', 'wide')


# ---- pool: count, root, slot dirs, the ledger entry
def count():
    from .params import param
    return max(2, int(float(param('kitTests.slots', 5) or 5)))   # one slot always kept for the train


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
    the runner's pid alone: the OS gives it to others. The shared test mysqld has no mark. No ppid in the scan: it takes most of the time."""
    import psutil
    from . import clock
    t0 = clock.parse(o.get('pidStart') or '')
    t0, mark, out = t0.timestamp() - 2 if t0 else 0, run_mark(o.get('pid'), o.get('pidStart')), []
    procs = [p for p in psutil.process_iter(['create_time']) if p.pid and (p.info['create_time'] or 0) >= t0]
    for p in sorted(procs, key=lambda p: (p.info['create_time'], p.pid)):
        if p.pid in out:
            continue
        with contextlib.suppress(psutil.Error, OSError):   # gone meanwhile, or another user's: none of a run's
            if p.environ().get(RUN_ENV) == mark:
                out.append(p.pid)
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
    for n in range(1, 100):
        f = osp.join(rt, f'{n}.json')
        o = read_json(f) if osp.isfile(f) else None
        if not isinstance(o, dict):
            if n > count() and not osp.exists(f):
                break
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
        o = read_json(osp.join(q, nm))
        if isinstance(o, dict) and pid_alive(o.get('pid'), o.get('pidStart')):
            out.append(o)
        else:
            with contextlib.suppress(OSError):
                os.remove(osp.join(q, nm))
    return sorted(out, key=lambda o: (str(o.get('at')), int(o.get('pid') or 0)))


def _grant(me, live, waiting, n):
    """The slots `me` may take now under the order (header), [] = wait."""
    free = [i for i in range(1, n + 1) if i not in live]
    trains = [w for w in waiting if w['kind'] in ('train', 'hold')]
    if me['kind'] == 'train':
        mine = [w for w in trains if w['kind'] == 'train']
        return free[:me['want']] if mine and mine[0]['pid'] == me['pid'] else []
    if trains or any(o.get('kind') == 'train' for o in live.values()):
        return []
    others = [w for w in waiting if w['kind'] in ('agent', 'wide')]
    if not others or others[0]['pid'] != me['pid']:
        return []
    agents = sum(1 for o in live.values() if o.get('kind') != 'train')
    if me['kind'] == 'wide' and agents:
        return []
    room = max(0, n - 1 - agents)
    return free[:min(me['want'], room)]


def acquire(kind, want, tree='', kit='', wait_minutes=60.0, say=print, rt=None, agent='', poll=2.0):
    """Lease up to `want` slots (at least 1) for this process -> [slot numbers], None when queued past wait_minutes."""
    assert kind in KINDS, kind
    rt, me = rt or root(), {'kind': kind, 'pid': os.getpid(), 'pidStart': pid_start(os.getpid()), 'at': paths.kit_stamp(), 'want': max(1, int(want))}
    qf = osp.join(rt, 'queue', f'{me["pid"]}.json')
    os.makedirs(osp.dirname(qf), exist_ok=True)
    write_atomic(qf, json.dumps(me))
    since, told, n, branch = time.time(), False, count(), ''
    with contextlib.suppress(Exception):   # before pool.lock: no child process while it is held
        from .proc import git
        branch = (git(kit, 'rev-parse', '--abbrev-ref', 'HEAD').out or '').strip() if kit else ''
    try:
        while True:   # write-ok: a waiting tick only removes a dead lease; a grant writes once and returns
            held(rt, write=False)   # a dead runner's process scan fills psutil's cache here, not while others wait for the lock
            with locked(osp.join(rt, 'pool')):
                live = held(rt)
                take = _grant(me, live, _queue(rt), n)
                if take:
                    for s in take:
                        o = {**leases.new_lease(agent or os.environ.get('KIT_AGENT', '') or branch or 'kit-tests', pid=me['pid']),
                             'slot': s, 'kind': kind, 'tree': tree, 'kit': kit, 'branch': branch}
                        write_atomic(osp.join(rt, f'{s}.json'), json.dumps(o, indent=2))
                        leases.write_lease_log('acquire', 'test-slot', str(s), o)
                    _ledger(me['pid'], take, agent or branch, rt)
                    return take
            if not told:
                told = True
                say(f'kit-tests: queued for a test slot ({kind}; {len(live)} of {n} held: {", ".join(f"{s} {o.get("kind")} {o.get("branch") or o.get("agent")}" for s, o in sorted(live.items()))})')
            if (time.time() - since) / 60 > wait_minutes:
                return None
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
    """{max, used, queued, rows: [{slot, kind, holder, branch, tree, ageMin, orphans}]} for the dashboard and board show."""
    rt = rt or root()
    if not osp.isdir(rt):
        return {'max': count(), 'used': 0, 'queued': 0, 'rows': []}
    live, now = held(rt, write=False), time.time()   # a reader never removes or rewrites a lease: only pool.lock holders do
    rows = []
    for s, o in sorted(live.items()):
        at = leases._dt(o.get('at'))
        rows.append({'slot': s, 'kind': o.get('kind'), 'holder': o.get('agent'), 'branch': o.get('branch'), 'tree': str(o.get('tree') or '')[:8],
                     'ageMin': round((now - at.timestamp()) / 60) if at else None, 'orphans': o['orphans']})
    return {'max': count(), 'used': len(rows), 'queued': len([w for w in _queue(rt) if w['kind'] != 'hold']), 'rows': rows}


def gone_note(r):
    return f" (runner gone, freed when process {', '.join(map(str, r['orphans'][:5]))} ends)" if r['orphans'] else ''


def lines(rt=None):
    """board show: one line per held slot."""
    return [f"  test slot {r['slot']}: {r['kind']} {r['branch'] or r['holder']} tree {r['tree'] or '?'} for {r['ageMin']} min"
            + gone_note(r) for r in status(rt)['rows']]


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
    kitTests.slots and idle leftovers of the old per-worker pools. gone(path, why) is cleanup's remover (it honours dry_run);
    pool.lock is held only to move a condemned slot aside (<n>.dead), never during git or a delete."""
    rt = rt or root()
    if not osp.isdir(rt):
        return
    idle = lambda p: time.time() - osp.getmtime(p) > LEGACY_IDLE_H * 3600
    live, n = held(rt, write=False), count()
    for nm in sorted(os.listdir(rt)):
        p = osp.join(rt, nm)
        if re.fullmatch(r'\d+', nm):
            why = '' if int(nm) in live else 'test slot past kitTests.slots' if int(nm) > n else broken(p)
            if why and not dry_run:
                with locked(osp.join(rt, 'pool')):
                    if int(nm) in held(rt):
                        continue   # leased meanwhile: its runner resets it
                    os.rename(p, p + '.dead')
                p = p + '.dead'
            if why:
                gone(p, f'{why} (rebuilt on its next lease)')
        elif re.fullmatch(r'\d+-\w+(\.claim)?|.*\.(new|dead)', nm) and (idle(p) or nm.endswith('.dead') and nm.split('.')[0].isdigit()):
            gone(p, 'old per-worker kit test slot' if '-' in nm else 'condemned test slot')
    old = osp.join(osp.dirname(rt), 'kit-test-git')
    if osp.isdir(old) and idle(old):
        gone(old, 'old kit test git template pool (test slots replace it)')
