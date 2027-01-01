"""pokey seat: QA item claims, gate memory leases, and per-seat login allocation.
Usage: verb `seat` (pokey.py VERBS). Exit codes: 0 ok · 1 crash or FAILED memory gate (no rerun) · 2 usage · 3 ALREADY (item taken) · 4 still waiting (run it again) · 5 STOP (end your turn).
Sections: L18-84 records · L87-156 logins · L159-351 verb"""
import contextlib, datetime as dt, glob, json, os, os.path as osp, re, time
from typing import Literal

from _kit import cli, clock, params, paths, status
from _kit.config import dig as mem_, setting
from _kit.gate import commit_low, commit_room, free_gb, keep_free_gb, sys_mem
from _kit.jsonio import read_json, write_atomic
from _kit.leases import update_lease
from _kit.locks import machine_lock
from _kit.proc import holder
from pokey.lib.common import kit_cmd, num
from pokey.lib.targets import expand, pokey_targets, production_target, qa_lanes, resolve_qa_lane, user_recipe


# ---- records: seat / claim files under qa-seats; one machine-wide lock (Global\claude-qa-seats)
def _safe(s):
    return re.sub(r'[^\w.-]', '_', str(s))


def _read(p):
    """Load and parse a JSON seat/claim record, returning None if missing or corrupt."""
    o = read_json(p)
    return o if isinstance(o, dict) else None


def _dump(o):
    return json.dumps(o, indent=2, ensure_ascii=False)


class Seats:
    """Manage QA seat, claim, and login-mark files under qa-seats with locking and lease expiry checks."""

    def __init__(self):
        self.dir = paths.kit_path('qa-seats')
        self.seats, self.claims, self.marks = (osp.join(self.dir, x) for x in ('seats', 'claims', 'logins'))
        os.makedirs(self.seats, exist_ok=True)
        os.makedirs(self.claims, exist_ok=True)
        self.lock = osp.join(self.dir, 'seats.lock')

    def locked(self):
        """The seats store's machine-wide lock (Windows: the named mutex; elsewhere the seats.lock file); a dead holder hands it over."""
        return machine_lock('Global\\claude-qa-seats', timeout=None if os.name == 'nt' else 120, path=self.lock)   # POSIX: a hung holder fails after 130 s

    def lease_live(self, o, f):
        """Return True if seat lease is live (qa.seatLeaseHours limit without holderPid, else checks holder PID and run liveness)."""
        since = clock.parse(o.get('since'), naive=True) or clock.now(naive=True)
        age = (clock.now(naive=True) - since).total_seconds()
        if 'holderPid' not in o:
            return age / 3600 < params.num('qa.seatLeaseHours')
        run = (str(o.get('agent') or '').split('@', 1) + [''])[1]
        if run and age / 60 > float(params.param('idle.graceMinutes') or 10):
            ids = {run, re.sub(r'-\d+$', '', run)}

            def launch_hit(x):
                rd = str(mem_(x, 'args', 'runDir') or '').rstrip('\\/')
                lf = re.split(r'[\\/]', rd)[-1] if rd else ''
                m = re.match(r'^\d{4}-\d\d-\d\d-(\d{4,6})', lf)
                return not x.get('completed') and any(v and v in ids for v in (str(x.get('run') or ''), str(mem_(x, 'args', 'run') or ''), lf, m and m.group(1)))
            if not any(launch_hit(x) for x in status.read_json_files(paths.kit_path('launches'))) and \
                    not any(x.get('run') == run and x.get('status') != 'left' for x in status.read_json_files(paths.kit_path('board'))):
                return False
        v = {'agent': str(o.get('lease') or ''), 'holderPid': o.get('holderPid'), 'holderStart': o.get('holderStart'), 'seen': o.get('seen')}
        live = update_lease(v)
        if o.get('seen') != v.get('seen') and osp.exists(f):   # a released seat never comes back
            o['seen'] = v.get('seen')
            write_atomic(f, _dump(o))
        return live

    def list(self):
        """Seats: the live seat records (dead ones removed)."""
        out = []
        for f in sorted(glob.glob(osp.join(self.seats, '*.json'))):
            o = _read(f)
            if not o:
                continue
            if self.lease_live(o, f):
                out.append(o)
            else:
                with contextlib.suppress(OSError):
                    os.remove(f)
        return out


# ---- logins: qa.userRecipes.<r>.seats, an own login per parallel tester (user create / deactivate)
def seat_recipe(tg):
    """Return user_recipe seats config for target tg if configured as a dict, else None."""
    try:
        rc = user_recipe(tg)
    except RuntimeError:
        return None
    return rc if isinstance(rc.get('seats'), dict) else None


def _last(out):
    return ([x for x in out if x] or [''])[-1]


def seat_login(sx, target, role, ln, run_name):
    """Allocate or plan an isolated seat login under the seats lock (no API call), returning {user, role, state} or {why}."""
    rc = seat_recipe(target)
    if not rc:
        return {'why': 'no qa.userRecipes seats for this target'}
    sc = rc['seats']
    tt = (pokey_targets()['data'].get('targets') or {}).get(target)
    if not tt:
        return {'why': f'unknown target {target}'}
    if production_target(target, tt):
        return {'why': 'production target: never seat logins'}
    if sc.get('targets') and not re.search(str(sc['targets']), target, re.I):
        return {'why': 'target not in seats.targets'}
    roles = sc.get('roles') or {}
    ro = role or (str(roles[ln['name']]) if roles.get(ln['name']) else str(roles[ln['kind']]) if roles.get(ln['kind']) else 'admin')
    if ro not in (rc.get('roles') or {}):
        return {'why': f"role {ro} is not in recipe {rc['name']} roles"}
    made = tt.get('created') if isinstance(tt.get('created'), dict) else {}
    users = tt.get('users') if isinstance(tt.get('users'), dict) else None
    held = [str(x['user']) for x in sx.list() if x.get('target') == target and x.get('user')]
    open_ = [k for k, v in made.items() if v.get('seat') and not v.get('deactivated')]
    free = [k for k in open_ if made[k].get('run') == run_name and made[k].get('role') == ro and not made[k].get('broken') and k not in held
            and users is not None and k in users]
    if free:
        return {'user': free[0], 'role': ro, 'state': 'reused'}
    mx = int(sc['max']) if sc.get('max') is not None else 4
    pending = [x for x in held if x not in made]
    if len(open_) + len(pending) >= mx:
        return {'why': f'seats.max {mx} reached on {target}'}
    tag = re.sub(r'[^a-z0-9]', '', run_name.lower())[-16:]
    n = 1
    while True:
        nm = expand(str(sc.get('name') or 'qa-{run}-s{n}'), {'run': tag, 'n': n, 'role': ro})
        if nm not in made and nm not in pending and not (users is not None and nm in users):
            break
        n += 1
    return {'user': nm, 'role': ro, 'state': 'created', 'create': True, 'as': str(sc.get('as') or '')}


def new_seat_login(s, target, ln, run_name):
    """Provision an allocated seat login via `pokey user create`, deactivating it if sign-in verification fails."""
    adm = ['-As', s['as']] if s.get('as') else []
    code, out = kit_cmd('pokey', 'user', 'create', '-Target', target, '-Name', s['user'], '-Role', s['role'], '-Kind', ln['kind'], '-Run', run_name, '-Seat', *adm)
    if not code:
        return s
    if 'LOGIN-FAIL' in ' '.join(out):
        kit_cmd('pokey', 'user', 'deactivate', '-Target', target, '-Name', s['user'], *adm)
    return {'why': f"user create {s['user']} failed: {_last(out)}"}


def format_login(s, target):
    """Format the SEAT_USER status summary line for the tester prompt."""
    if s.get('user'):
        return (f"SEAT_USER {s['user']} (role {s.get('role')}, {s.get('state')}) on {target}: your own login: api -As {s['user']} · b.session(as_="
                f"'{s['user']}') · ui login -As {s['user']}; never deactivate it")
    return f"SEAT_USER shared ({s.get('why')}): use the target's default login"


# ---- verb: seat acquire|release|status|capacity|cleanup
def seat(action: Literal['acquire', 'release', 'status', 'capacity', 'cleanup'], *, agent='', kind='', run_dir='', code='', owner='w1',
         wait_minutes: int = 8, keep_free_gb_: float = 0, target='', role='', run='', dry_run: bool = False):
    """Acquire, release, inspect, check capacity of, or clean up QA seats and item claims."""
    if dry_run and action in ('acquire', 'release'):
        cli.no_preview(f'seat {action}', 'cleanup')
    sx = Seats()
    try:
        ln = resolve_qa_lane(kind) if kind else list(qa_lanes().values())[0]
    except ValueError as e:
        cli.fail('Seat', str(e))
    kind = ln['name']
    web = params.param('qa.seatGB', None, 'web' if ln['kind'] in ('web', 'desktop') else 'other')
    need = float(setting(f"qa.seatGB.{ln['name']}", setting(f"qa.seatGB.{ln['kind']}", web)) or 0)
    lease = (agent.split(':', 1)[-1]).split('@')[0]
    run_name = run or (osp.basename(run_dir.rstrip('\\/')) if run_dir else os.environ.get('KIT_RUN') or 'adhoc')
    if action == 'status':
        with sx.locked():
            s = sx.list()
        cli.put([f"free RAM {num(free_gb())} GB; {len(s)} seat(s): " + ', '.join(f"{x.get('agent')} ({x.get('kind')}" + (f", login {x['user']}" if x.get('user') else '') + ')' for x in s)])
        for f in sorted(glob.glob(osp.join(sx.claims, '*.json'))):
            c = _read(f)
            if c:
                cli.put([f"claim: {c.get('run')}/{c.get('code')} by {c.get('owner')} since {c.get('since')}"])
        return 0
    if action == 'release':
        if not agent:
            cli.fail('Seat', 'release needs -Agent')
        rf = osp.join(sx.seats, f'{_safe(agent)}.json')
        held = _read(rf) or {}
        if held.get('since') and held.get('kind'):   # a package's time per lane: supervise QA SLOW
            st = clock.parse(held['since'], naive=True)
            if st:
                params.add_obs('qa.packageMinutes', (clock.now(naive=True) - st).total_seconds() / 60, str(held['kind']))
        if held.get('user'):
            os.makedirs(sx.marks, exist_ok=True)
            with open(osp.join(sx.marks, f"{_safe(held.get('target'))}__{_safe(held['user'])}"), 'w', encoding='utf-8') as fh:
                fh.write(paths.kit_stamp() + '\n')
        with sx.locked(), contextlib.suppress(OSError):   # a look at the seats writes them back under the same lock
            os.remove(rf)
        extra = f" (login {held['user']} free for this run; seat cleanup deactivates it)" if held.get('user') else ''
        print(f'seat released: {agent}{extra}')
        return 0
    if action == 'capacity':
        fg = free_gb()
        kf = keep_free_gb_ or keep_free_gb()
        mem = sys_mem()
        room = commit_room(mem, kf)
        n = max(1, int(min(fg - kf, fg - kf if room is None else room) // max(0.1, need)))
        print(f'CAPACITY {kind} {n} (free RAM {num(fg)} GB, keep {num(kf)} GB, ~{num(need)} GB a seat){commit_low(mem, fg - kf)}')
        return 0
    if action == 'cleanup':
        return _cleanup(sx, bool(run or run_dir), run_name, dry_run)
    return _acquire(sx, agent, kind, ln, run_dir, code, owner, wait_minutes, keep_free_gb_, target, role, run_name, need, lease)


seat.__kit_aliases__ = {'code': ['item'], 'keep_free_gb_': ['keepfreegb']}


def _cleanup(sx, by_run, run_name, dry_run):
    picks = []
    with sx.locked():   # pick under the lock and hold each pick with a seat file; deactivate outside it (API calls)
        tf = pokey_targets()
        for tn, tt in (tf['data'].get('targets') or {}).items():
            rc = seat_recipe(tn)
            if not rc or not isinstance(tt.get('created'), dict):
                continue
            held = [str(x['user']) for x in sx.list() if x.get('target') == tn and x.get('user')]
            idle = float(rc['seats']['idleMinutes']) if rc['seats'].get('idleMinutes') is not None else 60
            for nm, m in list(tt['created'].items()):
                if not m.get('seat') or m.get('deactivated') or nm in held:
                    continue
                mk = osp.join(sx.marks, f'{_safe(tn)}__{_safe(nm)}')
                if by_run:
                    if m.get('run') != run_name:
                        continue
                else:
                    last = dt.datetime.fromtimestamp(osp.getmtime(mk)) if osp.isfile(mk) else clock.parse(m.get('at'), naive=True)
                    if last and (clock.now(naive=True) - last).total_seconds() / 60 < idle:
                        continue
                hf = osp.join(sx.seats, f'cleanup__{_safe(tn)}__{_safe(nm)}.json')
                if not dry_run:
                    write_atomic(hf, _dump({'agent': f'cleanup:{nm}', 'lease': 'cleanup', 'kind': 'cleanup', 'need': 0, 'since': paths.kit_stamp(),
                                            'target': tn, 'user': nm, **holder()}))
                picks.append({'target': tn, 'user': nm, 'run': m.get('run'), 'mark': mk, 'hold': hf, 'as': str(rc['seats'].get('as') or '')})
    did = []
    for p in picks:
        if dry_run:
            did.append(f"would deactivate seat login {p['user']} on {p['target']} (run {p['run']})")
            continue
        adm = ['-As', p['as']] if p['as'] else []
        rc_, out = kit_cmd('pokey', 'user', 'deactivate', '-Target', p['target'], '-Name', p['user'], *adm)
        if rc_:
            did.append(f"FAILED to deactivate seat login {p['user']} on {p['target']}: {_last(out)} (kept; the next cleanup retries)")
        else:
            did.append(f"deactivated seat login {p['user']} on {p['target']} (run {p['run']})")
            with contextlib.suppress(OSError):
                os.remove(p['mark'])
        with contextlib.suppress(OSError):
            os.remove(p['hold'])
    for x in did or [f"seat cleanup: no seat login to deactivate{f' for run {run_name}' if by_run else ''}"]:
        print(x)
    return 0


def already(run_dir, code):
    """The ALREADY line for an item saved on this deploy (results.saved_items: may archive an older deploy's round); none: ''."""
    from pokey.lib.results import saved_items, stale_text
    s = saved_items(run_dir, code).get(code) or {}
    if s.get('state') == 'stale':
        raise RuntimeError(stale_text({code: s}))
    bug = f"; new defects not recorded ({s['bugError']}): pokey.py finalize -RunDir '{run_dir}' -Code {code} records them" if s.get('bugError') else ''
    return {'published': f'ALREADY: {code} was finished and published{bug}', 'held': f'ALREADY: {code} was tested; results held for the lead to publish',
            'partial': f'ALREADY: {code} was tested; its publish was cut short: pokey.py finalize -Code {code}'}.get(s.get('state'), '')


def _acquire(sx, agent, kind, ln, run_dir, code, owner, wait_minutes, keep_free, target, role, run_name, need, lease):
    if not agent:
        cli.fail('Seat', 'acquire needs -Agent')
    if run_dir and code:
        run = osp.basename(run_dir.rstrip('\\/'))
        cf = osp.join(sx.claims, f'{_safe(run)}__{_safe(code)}.json')
        with sx.locked():
            verdict = already(run_dir, code)
            if not verdict:
                c = _read(cf) if osp.exists(cf) else None
                if c and c.get('owner') != owner and sx.lease_live(c, cf):
                    verdict = f"ALREADY: {code} is being tested by worker {c.get('owner')}"
                else:
                    write_atomic(cf, _dump({'run': run, 'code': code, 'owner': owner, 'since': paths.kit_stamp(), 'lease': agent, **holder()}))
        if verdict:
            print(verdict)
            return 3
    sf = osp.join(sx.seats, f'{_safe(agent)}.json')
    if osp.exists(sf):
        old = _read(sf) or {}
    else:
        old = None
    if old is not None and not old.get('making'):   # making: its login was never finished, take the seat anew
        print(f'seat already held: {agent}')
        if old.get('target'):
            print(format_login({'user': old.get('user'), 'role': old.get('role'), 'state': 'held', 'why': old.get('why')}, old['target']))
        return 0
    def ask():   # one short turn: the young seats are added up anew each time
        with sx.locked():   # seats < 3 min old (browser starting) count too
            fresh = sum(float(x.get('need') or 0) for x in sx.list() if (clock.now(naive=True) - (clock.parse(x.get('since'), naive=True) or clock.now(naive=True))).total_seconds() < 180)
        ga = ['gate', '-Dir', sx.dir, '-Cmd', 'exit 0 #qa-seat', '-NeedGB', num(need + fresh), '-WaitMinutes', str(min(2, wait_minutes))]
        if keep_free:
            ga += ['-KeepFreeGB', num(keep_free)]
        return kit_cmd('crafty', *ga, timeout=wait_minutes * 60 + 120)
    wq = sf + '.since'   # first queue time across exit-4 retries
    if not osp.isfile(wq) or (dt.datetime.now().timestamp() - osp.getmtime(wq)) / 60 > wait_minutes + 10:
        with open(wq, 'w', encoding='utf-8') as fh:
            fh.write(paths.kit_stamp() + '\n')
    with open(wq, encoding='utf-8') as fh:
        os.environ['KIT_GATE_SINCE'] = fh.readline().strip()
    try:
        end = time.monotonic() + wait_minutes * 60
        rc_, said = ask()
        while rc_ == 3 and time.monotonic() < end and not any(x.startswith('[gate] STOP') for x in said):
            rc_, said = ask()
    finally:
        os.environ.pop('KIT_GATE_SINCE', None)
    if not rc_:
        with contextlib.suppress(OSError):
            os.remove(wq)
    elif rc_ not in (3, -1):   # the gate failed (not a wait): a rerun would loop on it
        print(f"FAILED memory gate exit {rc_}: {(said or ['no output'])[-1]}")
        return 1
    else:
        os.utime(wq)
        if pz := [x for x in said if x.startswith('[gate] STOP')]:   # a stopped run ends: "run again" looped on it
            print(pz[-1].replace('[gate] ', 'seat: ', 1))
            return 5
        w = [x for x in said if re.search('waiting|queued', x, re.I)]
        print(f"STILL WAITING (no memory turn within {wait_minutes} min{': ' + w[-1] if w else ''}): run the same command again")
        return 4
    rec = {'agent': agent, 'lease': lease, 'kind': kind, 'need': need, 'since': paths.kit_stamp(), **holder()}
    with sx.locked():   # the login is picked and the seat file written under one lock: two testers never get the same login
        su = seat_login(sx, target, role, ln, run_name) if target else None
        if su:
            rec.update(target=target, user=su.get('user'), role=su.get('role'), why=su.get('why'))
        write_atomic(sf, _dump({**rec, **({'making': True} if su and su.get('create') else {})}))
    if su and su.get('create'):
        su = new_seat_login(su, target, ln, run_name)
        if not su.get('user'):
            rec.update(user=None, why=su['why'])
        with sx.locked():
            write_atomic(sf, _dump(rec))
    print(f'seat taken: {agent} ({kind}, ~{num(need)} GB); free RAM {num(free_gb())} GB')
    if su:
        print(format_login(su, target))
    return 0
