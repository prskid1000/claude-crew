"""phoney phone leases: acquire, ensure, release, and status for device lanes (booting via `up` when needed).
Lease files <phones>/<lane>.json, waiters <phones>/wait/<agent slug>.json; offline lanes keep their lease.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L23-183 helpers · L186-212 status · L215-403 acquire · L406-487 ensure / release · L490-504 verbs"""
import datetime, os, re, sys, time
import os.path as osp

from _kit.config import setting, split_list
from _kit.gate import sys_mem
from _kit.jsonio import compact, dumps, read_json, read_text, write_atomic
from _kit.locks import locked
from _kit.leases import format_lease_last, lease_last, new_lease, update_lease, write_lease_log
from _kit.params import param
from _kit.paths import kit_path, slug
from _kit.proc import git, holder as kit_holder

from .common import Throw, as_list, exe, exe_all, now_s, num, phone_mutex, say, swarm, swarm_lines, throws, to_dt, wait_poll, warn
from .config import PHONE_GB, emu_procs, lane_cap, lane_limits, lane_serial, lane_up, lane_waiter, resolve_lane, simctl, swarm_config

_STAMP_FILE = '/sdcard/.qa-apk-stamp'


# ---- helpers: timestamps, stamps, APK checks, and child verb helpers
def _ps_text(v):
    """A stamp as local MM/dd/yyyy HH:mm:ss (a 'Z' stamp converted, like seen), any other value as is."""
    d = to_dt(v)
    return d.strftime('%m/%d/%Y %H:%M:%S') if d else ('' if v is None else str(v))


def _dirs():
    d = kit_path('phones', create=True)
    w = osp.join(d, 'wait')
    os.makedirs(w, exist_ok=True)
    return d, w


def _lf(d, name):
    return osp.join(d, f'{name}.json')


def _lease(d, name):
    """Lease: read under the file's lock (an open reader made the writer's rename fail)."""
    f = _lf(d, name)
    with locked(f):
        return read_json(f) if osp.isfile(f) else None


def _save(o, f):
    """Save-Json: temp + rename under the file's lock."""
    with locked(f):
        write_atomic(f, dumps(o))


def _rm(*paths):
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


def _waiters(wait_dir, max_age_min=3, drop_after_min=60):
    """Waiters: untouched 3 min = dead waiter (None: all); untouched 60 min = its file removed; oldest first."""
    now, live = time.time(), []
    for f in [osp.join(wait_dir, n) for n in os.listdir(wait_dir) if n.endswith('.json')] if osp.isdir(wait_dir) else []:
        try:
            age = (now - osp.getmtime(f)) / 60
        except OSError:   # released between listdir and stat
            continue
        if age >= drop_after_min:
            _rm(f, f + '.lock')   # a killed acquire never removes its file: status listed it for days
        elif max_age_min is None or age < max_age_min:
            live.append((-age, f))
    out = []
    for _, f in sorted(live):
        o = read_json(f)
        if isinstance(o, dict):
            out.append(o)
    return out


def _touch(f):
    try:
        os.utime(f)
    except OSError:
        pass


def _stamp(c, d, s, val=None):
    """Get or set the installed-app stamp (ios <phones>/<serial>.stamp, else on-device APK stamp file)."""
    if c['kind'] == 'ios':
        f = osp.join(d, f'{s}.stamp')
        if val:
            write_atomic(f, f'{val}{os.linesep}')
            return None
        return (read_text(f) or '').strip() if osp.isfile(f) else None
    if val:
        exe(c['adb'], ['-s', s, 'shell', f'echo {val} > {_STAMP_FILE}'])
        return None
    return ''.join(exe(c['adb'], ['-s', s, 'shell', f'cat {_STAMP_FILE} 2>/dev/null'])).strip()


def unstamp(c, s):
    """A side app goes onto phone s: without a stamp the next plain acquire restores the shared app."""
    if c['kind'] == 'ios':
        _rm(osp.join(_dirs()[0], f'{s}.stamp'))
    else:
        exe(c['adb'], ['-s', s, 'shell', 'rm', '-f', _STAMP_FILE])


def _apk_stamp(c):
    """Build APK stamp '<size>-<ticks>' (Windows FileTime ticks kept for existing device stamps); ios .app bundles use '-<ticks>'."""
    f = c['appFile']
    if not osp.exists(f):
        return None
    st = os.stat(f)
    return f"{st.st_size if osp.isfile(f) else ''}-{st.st_mtime_ns // 100 + 621355968000000000}"


def _apk_info(c, d, serial):
    """The app on the phone: app.json's build when the phone's install stamp says so (warns if behind origin/<branch>, local ref check, no fetch)."""
    st = _apk_stamp(c)
    if st and c['app'].get('kind') and _stamp(c, d, serial) != st:
        return {'branch': None, 'commit': None, 'built': None,
                'warning': 'this phone has no install stamp for app.json\'s build (a side APK or an older app): acquire without -Apk restores it'}
    i = read_json(osp.join(c['apkDir'], 'app.json'))
    if not isinstance(i, dict):
        return None
    r = git(str(i.get('appDir') or ''), 'rev-parse', '--short', f"origin/{i.get('branch')}", timeout=60)   # param-ok: hang bound
    head = r.out.strip() if not r.code else ''
    w = (f"APK {i.get('commit')} is behind origin/{i.get('branch')} ({head}): the lead rebuilds it (phoney.py build)"
         if head and head != i.get('commit') else None)
    return {'branch': i.get('branch'), 'commit': i.get('commit'), 'built': i.get('built'), 'warning': w}


def _child(*args):
    """Run a child phoney.py command, streaming its stdout/stderr, and return its result."""
    r = swarm(*args)
    if r.out:
        print(r.out, flush=True)
    if r.err:
        print(r.err, file=sys.stderr, flush=True)
    return r


def _install(*args):
    """Run phoney.py install as a child process and raise Throw on non-zero exit."""
    r = _child('install', *args)
    if r.code:
        tail = [x for x in (r.err or r.out or '').splitlines() if x.strip()]
        raise Throw(tail[-1] if tail else f'install failed (exit {r.code})')


def _boot(l, cold=False, until=None):
    """Boot via up (gate inside); True = no memory turn."""
    until = until or datetime.datetime.now()
    a = ['up', '-Lanes', l.get('name'), '-Mode', 'None'] + (['-ColdBoot'] if cold else [])
    while True:
        lines = swarm_lines(swarm(*a))
        say(*lines[-2:])
        queued = any('no memory turn' in x for x in lines)   # the gate's warning
        if queued and datetime.datetime.now() < until:
            say(f"{l.get('name')}: no memory turn yet; boot queued again (until {until.strftime('%H:%M')})")
        if not (queued and not lane_up(l) and datetime.datetime.now() < until):
            return queued


def _reverse(c, serial, ports):
    """Reverse each port; the ones adb took."""
    done = []
    for p in ports:
        lines, code = exe_all(c['adb'], ['-s', serial, 'reverse', f'tcp:{p}', f'tcp:{p}'])
        if code:
            warn(f"{serial}: port {p} is not reversed: {' '.join(lines)[:120]}")
        else:
            done.append(p)
    return done


def _lane_json(l, serial, extra):
    o = {'lane': l.get('name'), 'serial': serial, 'port': l.get('port'), 'user': l.get('user'), 'notes': l.get('notes')}
    o.update(extra)
    return compact(o)


# ---- status: status
def _status(c, d, wait_dir):
    lu = lease_last()
    for l in c['lanes']:
        name = str(l.get('name'))
        ls = _lease(d, name)
        up = lane_up(l)
        if ls:
            hold = f" (holder {ls['holder']})" if ls.get('holder') else ''
            sd = to_dt(ls.get('seen'))
            seen = f", seen {sd.strftime('%H:%M')}" if sd else ''
            who = f"leased by {ls.get('agent') or ''}{hold} since {_ps_text(ls.get('since'))}{seen}"
        else:
            who = 'free'
        mid = f'up       {who}' if up else (f'down, {who} (its agent runs ensure)' if ls else f'down     {who}')
        caps = [str(x) for x in as_list(l.get('caps')) if x]
        cp = f"caps {', '.join(caps)} · " if caps else ''
        play = re.sub(':.*', '', lane_limits(l)['play'])
        last = format_lease_last(lu.get(f'lane|{name}'))
        say(f'{name:<8} {lane_serial(l):<14} {mid} · last used {last} · {cp}play: {play}')
    lim = lane_limits(None)
    say(f"every lane: camera {lim['camera']} · push {lim['push']} · not supported: {lim['unsupported']} (checks: SKILL.md \"Lane capabilities\")")
    say(f"memory: {num(sys_mem()['AvailGB'])} GB available; boots queue in the memory gate (~{num(PHONE_GB)} GB a phone)")
    for w in _waiters(wait_dir, None):
        what = ' / '.join(map(str, as_list(w['lanes']))) if w.get('lanes') else (w['lane'] if w.get('lane') else 'any lane')
        cp = f" (cap {', '.join(map(str, as_list(w['cap'])))})" if w.get('cap') else ''
        say(f"waiting: {w.get('agent') or ''} for {what}{cp} since {_ps_text(w.get('since'))}")


# ---- acquire: acquire
def _take(c, d, wait_dir, wf, lanes, agent, holder, since, wait_rec, state):
    """One locked round: own lease, reclaim dead ones, fair queue, pick a lane (or None)."""
    if osp.isfile(wf):
        _touch(wf)   # heartbeat
    else:
        _save(wait_rec, wf)
    ls = {str(x.get('name')): _lease(d, x.get('name')) for x in c['lanes']}   # one locked read per lane a round
    mine = next((l for l in lanes if (ls.get(str(l.get('name'))) or {}).get('agent') == agent), None)
    if mine:   # already ours (offline too)
        state['had'] = True
        if holder:
            f = _lf(d, mine.get('name'))
            o = read_json(f) or {}
            if o.get('holder') != holder:
                o['holder'] = holder
                _save(o, f)
        return mine
    # fair: oldest waiter a free lane satisfies first
    now = datetime.datetime.now()
    for ln in lanes:
        n = str(ln.get('name'))
        o, f = ls.get(n), _lf(d, n)
        if not o or o.get('agent') == 'manual':
            continue
        if o.get('agent') == '__stopping__':
            if now - (to_dt(o.get('since')) or now) > datetime.timedelta(minutes=10):   # its release died half way
                _rm(f)
                ls[n] = None
            continue
        s0 = str(o.get('seen') or '')
        if update_lease(o):
            if str(o.get('seen') or '') != s0:
                _save(o, f)
            continue
        _rm(f)
        ls[n] = None
        write_lease_log('reclaim', 'lane', n, o, f"reclaim: no live holder for {num(o.get('graceMin'))} min")
        say(f"reclaimed {n} from {o.get('agent')}: no live holder for {num(setting('idle.graceMinutes', 10))} min")
    free = [l for l in lanes if not ls.get(str(l.get('name')))]
    if not free:
        return None
    fn = [str(l.get('name')) for l in free]
    me = to_dt(since)
    ahead = [w for w in _waiters(wait_dir) if w.get('agent') != agent and (to_dt(w.get('since')) or me) < me and lane_waiter(w, fn)]
    if len(ahead) >= len(free):
        return None
    # a free running lane, else one booting for no one, else boot a new one (the gate admits it)
    up = [l for l in free if lane_up(l)]
    pick = up[0] if up else None
    if not pick:
        devs = exe(c['adb'], ['devices'])
        booting = [l for l in free if any(re.match(rf'^{re.escape(lane_serial(l))}\s', x) for x in devs)]
        pick = booting[0] if booting else free[0]
    new = {'lane': pick.get('name'), 'serial': lane_serial(pick), 'since': now_s(), 'holder': holder,
           **new_lease(agent, '', param('devices.manualHoldMinutes', 240) if agent == 'manual' else 0)}   # no live holder for idle.graceMinutes: reclaimed
    _save(new, _lf(d, pick.get('name')))
    write_lease_log('acquire', 'lane', pick.get('name'), {**new, 'at': since})   # logged since = when it began to wait
    return pick


def _acquire(c, d, wait_dir, agent, lane, wait_minutes, no_install, holder, apk, reverse, cap):
    """Queue for a lane, boot it, then install and report: three steps."""
    got, lanes, wf, deadline, had = _queue(c, d, wait_dir, agent, lane, wait_minutes, holder, cap)
    got = _bring_up(d, got, lanes, wf, deadline, had, agent, holder)
    _ready(c, d, got, apk, no_install, reverse)


def _queue(c, d, wait_dir, agent, lane, wait_minutes, holder, cap):
    """The lanes that fit -Lane / -Cap, then the fair queue until one is leased -> (lane, lanes, wait file, deadline, held before)."""
    if not agent:
        raise Throw('acquire needs -Agent')
    lane = resolve_lane(lane)
    lanes = [l for l in c['lanes'] if not lane or l.get('name') == lane]
    if not lanes:
        raise Throw(f"unknown lane {lane} (lanes: {', '.join(str(l.get('name')) for l in c['lanes'])})")
    # -Cap: only lanes that offer each one; plain lanes first, so a capability lane stays free for the checks that need it
    lanes = sorted([l for l in lanes if all(lane_cap(l, x) for x in cap)], key=lambda l: bool(l.get('caps')))
    if not lanes:
        offer = '; '.join(f"{l.get('name')} {' '.join(map(str, as_list(l.get('caps'))))}" for l in c['lanes'] if l.get('caps'))
        raise Throw(f"no lane{' ' + lane if lane else ''} with capability {', '.join(cap)} (swarm.config.json lanes[].caps: {offer})")
    wf = osp.join(wait_dir, f'{slug(agent)}.json')   # test:CL1 is no Windows file name
    wait_lane = lanes[0].get('name') if cap and len(lanes) == 1 else lane   # one -Cap lane: wait for that lane, not any
    since = now_s()
    wait_rec = {'agent': agent, 'lane': wait_lane, 'since': since}
    if cap:
        wait_rec.update(cap=list(cap), lanes=[l.get('name') for l in lanes])
    _save(wait_rec, wf)
    deadline = datetime.datetime.now() + datetime.timedelta(minutes=wait_minutes)
    got, told, state = None, False, {'had': False}
    while not got:
        with phone_mutex():
            got = _take(c, d, wait_dir, wf, lanes, agent, holder, since, wait_rec, state)
        if not got:
            if datetime.datetime.now() > deadline:
                _rm(wf, wf + '.lock')
                raise Throw(f'no phone free within {wait_minutes} min (phoney.py status shows who holds them)')
            if not told:
                say(f"all {lane + ' is' if lane else 'lanes are'} leased; waiting for a release or memory (fair queue) ...")
                told = True
            wait_poll(20)
    return got, lanes, wf, deadline, state['had']


def _bring_up(d, got, lanes, wf, deadline, had, agent, holder):
    """Boot the leased lane in memory turns (a free running lane wins); a failed boot frees a fresh lease -> the lane."""
    mem_queued = False
    try:
        if not lane_up(got):
            # wait for RAM in 1-min gate turns, still a waiter; a lane that frees up wins, this boot is dropped
            os.environ['KIT_SWARM_TURN_MIN'] = '1'
            try:
                while True:
                    mem_queued = _boot(got)
                    if not mem_queued or lane_up(got):
                        break
                    if osp.isfile(wf):
                        _touch(wf)
                    sw = None
                    with phone_mutex():
                        f = next((l for l in lanes if l.get('name') != got.get('name') and not _lease(d, l.get('name')) and lane_up(l)), None)
                        if f:
                            o0 = _lease(d, got.get('name'))
                            _rm(_lf(d, got.get('name')))
                            write_lease_log('release', 'lane', got.get('name'), o0, f"boot dropped: {f.get('name')} is free")
                            n1 = {'lane': f.get('name'), 'serial': lane_serial(f), 'since': now_s(), 'holder': holder, **new_lease(agent, '')}
                            _save(n1, _lf(d, f.get('name')))
                            write_lease_log('acquire', 'lane', f.get('name'), n1)
                            sw = f
                    if sw:
                        say(f"{got.get('name')}: boot dropped, {sw.get('name')} is free and running")
                        got, mem_queued = sw, False
                        break
                    if datetime.datetime.now() >= deadline:
                        break
            finally:
                os.environ.pop('KIT_SWARM_TURN_MIN', None)   # also when the boot throws
        _rm(wf, wf + '.lock')
        if not lane_up(got) and not had and not mem_queued:
            say(f"{got.get('name')}: first boot failed, retrying once (cold boot; lease kept)")
            mem_queued = _boot(got, cold=True, until=deadline)
    except Exception as e:   # a throwing boot must not leave a fresh lease
        if not had:
            with phone_mutex():
                _rm(_lf(d, got.get('name')))
            write_lease_log('release', 'lane', got.get('name'), {'agent': agent}, f'boot failed: {e}')
        raise
    if not lane_up(got):
        if had:   # held lane offline: keep the lease
            raise Throw(f"{got.get('name')} is offline and did not boot{' (no memory turn within -WaitMinutes)' if mem_queued else ''}; "
                        f'lease kept: run phoney.py ensure -Agent {agent} again, or release it')
        with phone_mutex():
            _rm(_lf(d, got.get('name')))
        write_lease_log('release', 'lane', got.get('name'), {'agent': agent}, 'did not boot')
        if mem_queued:
            raise Throw(f"{got.get('name')}: no memory turn within -WaitMinutes; lease released (acquire later)")
        raise Throw(f"{got.get('name')} did not boot (emulator problem); lease released")
    return got


def _ready(c, d, got, apk, no_install, reverse):
    """Side APK or the shared app (by stamp), adb reverses, then the lane JSON line."""
    serial, installed, ios = lane_serial(got), 'kept', c['kind'] == 'ios'   # Simulators share the host network: no reverses
    if apk:   # side APK: install removes the stamp
        ap = osp.join(c['apkDir'], 'app-local' + osp.splitext(c['appFile'])[1]) if apk == 'local' else apk
        if not osp.exists(ap):
            raise Throw(f'no app at {ap} (local-env build: phoney.py build -Local)')
        _install('-Apk', ap, '-Serials', serial)
        installed = f'side APK {ap} (log in again; the next acquire without -Apk restores app.apk)'
    rev = [] if ios else list(reverse) if reverse is not None else (as_list(c['app'].get('localReverse')) if apk == 'local' else [])
    rev = _reverse(c, serial, rev)
    if rev:
        with phone_mutex():
            f = _lf(d, got.get('name'))
            o = read_json(f) or {}
            o['reverse'] = list(rev)
            _save(o, f)
    st = _apk_stamp(c)
    if not apk and not no_install and c['app'].get('kind') and st:
        if _stamp(c, d, serial) != st:
            try:
                _install('-Serials', serial)
                _stamp(c, d, serial, st)
                installed = 'updated (the app may need a fresh login)'
            except (RuntimeError, OSError) as e:   # no stamp: the next acquire retries
                warn(f'{serial} : {e}')
                installed = f'install FAILED (the phone runs an older app): {e}'
    say(_lane_json(got, serial, {'caps': [x for x in as_list(got.get('caps')) if x], 'limits': lane_limits(got), 'installed': installed,
                                 'reverse': list(rev), 'apk': _apk_info(c, d, serial)}))


# ---- ensure / release: ensure / release
def _ensure(c, d, agent, wait_minutes, lane=''):
    # own lease only: cold-boot when not 'device'
    if not agent:
        raise Throw('ensure needs -Agent')
    got = next((l for l in c['lanes'] if (_lease(d, l.get('name')) or {}).get('agent') == agent and (not lane or l.get('name') == resolve_lane(lane))), None)
    if not got:
        raise Throw(f'no phone leased by {agent}: use phoney.py acquire -Agent {agent} -Lane <name>')
    serial, state = lane_serial(got), 'up'
    if not lane_up(got):
        mq = _boot(got, cold=True, until=datetime.datetime.now() + datetime.timedelta(minutes=wait_minutes))
        if not lane_up(got):
            raise Throw(f"{got.get('name')} did not come back{' (no memory turn within -WaitMinutes)' if mq else ''}; lease kept: run ensure again later, or release it")
        state = 'cold-booted (relaunch the app; it may need a fresh login)'
        _reverse(c, serial, as_list((_lease(d, got.get('name')) or {}).get('reverse')))   # reverses are lost on reboot
    say(_lane_json(got, serial, {'state': state, 'installed': 'kept', 'apk': _apk_info(c, d, serial)}))


def _release(c, d, wait_dir, agent, keep, lane=''):
    if not agent:
        raise Throw('release needs -Agent')
    _rm(*(osp.join(wait_dir, f'{slug(agent)}.{x}') for x in ('json', 'json.lock')))   # its kept lock file too
    mine = [l for l in c['lanes'] if (_lease(d, l.get('name')) or {}).get('agent') == agent and (not lane or l.get('name') == resolve_lane(lane))]
    if not mine:
        say(f"no phone leased by {agent}{f' on {lane}' if lane else ''}")
        return
    for l in mine:
        name, serial = str(l.get('name')), lane_serial(l)
        write_lease_log('release', 'lane', name, _lease(d, name))
        pkg = str(c['app'].get('package') or '')
        try:
            up = lane_up(l)
        except Throw as e:   # the lease ends all the same; its emulator process says whether there is one to stop
            up = warn(f'{name}: {e}')
        if not up:
            pass
        elif c['kind'] == 'ios':
            say(*simctl('terminate', serial, pkg, timeout=60).out.splitlines())   # param-ok: hang bound
        else:
            say(*exe(c['adb'], ['-s', serial, 'shell', 'am', 'force-stop', pkg]))
            say(*exe(c['adb'], ['-s', serial, 'reverse', '--remove-all']))
        lf = _lf(d, name)
        with phone_mutex():
            n = len([w for w in _waiters(wait_dir) if lane_waiter(w, [name])])
            if keep or n or not (emu_procs(l.get('port')) or up):   # a hung emulator holds its memory: stopped too
                _rm(lf)
            else:
                _save({'agent': '__stopping__', 'lane': name, 'serial': serial, 'since': now_s(), **kit_holder()}, lf)
        if keep or n:
            say(f"{name} released (kept running: {'-Keep' if keep else f'{n} agent(s) waiting'})")
        elif (_lease(d, name) or {}).get('agent') == '__stopping__':
            try:
                swarm('down', '-Lanes', name, '-KeepBrowsers')
                say(f'{name} released and shut down')
            finally:
                with phone_mutex():
                    if (_lease(d, name) or {}).get('agent') == '__stopping__':
                        _rm(lf)
        else:
            say(f'{name} released')


@throws('Phone')
def _phone(action, agent, lane, wait_minutes, keep, no_install, holder, apk, reverse, cap):
    """Execute one phone lease verb; Throw is formatted as 'Phone FAILED: <msg>' with exit 1."""
    try:
        reverse = None if reverse is None else [int(x) for x in split_list(reverse)]
    except ValueError as e:
        raise Throw(f'Cannot convert -Reverse to int: {e}') from None
    cap = split_list(cap or [])
    wait_minutes = int(param('devices.acquireWaitMinutes')) if wait_minutes is None else wait_minutes
    c = swarm_config()
    d, wait_dir = _dirs()
    if action == 'status':
        _status(c, d, wait_dir)
    elif action == 'acquire':
        _acquire(c, d, wait_dir, agent, lane, wait_minutes, no_install, holder, apk, reverse, cap)
    elif action == 'ensure':
        _ensure(c, d, agent, wait_minutes, lane)
    else:
        _release(c, d, wait_dir, agent, keep, lane)
    return 0


# ---- verbs: shared options wrapper around _phone
def acquire(*, agent='', lane='', wait_minutes: int = None, keep: bool = False, no_install: bool = False, holder='', apk='', reverse: list = None, cap: list = None):
    return _phone('acquire', agent, lane, wait_minutes, keep, no_install, holder, apk, reverse, cap)


def ensure(*, agent='', lane='', wait_minutes: int = None, keep: bool = False, no_install: bool = False, holder='', apk='', reverse: list = None, cap: list = None):
    return _phone('ensure', agent, lane, wait_minutes, keep, no_install, holder, apk, reverse, cap)


def release(*, agent='', lane='', wait_minutes: int = None, keep: bool = False, no_install: bool = False, holder='', apk='', reverse: list = None, cap: list = None):
    return _phone('release', agent, lane, wait_minutes, keep, no_install, holder, apk, reverse, cap)


def status(*, agent='', lane='', wait_minutes: int = None, keep: bool = False, no_install: bool = False, holder='', apk='', reverse: list = None, cap: list = None):
    return _phone('status', agent, lane, wait_minutes, keep, no_install, holder, apk, reverse, cap)
