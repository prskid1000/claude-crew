"""Leases, holders, pauses, beats (config idle). Gate, GPU and lock state: gate.py; status
rows: status.py; params: params.py; markdown: markdown.py; decisions: decisions.py; net + exe: net.py; OS: os_.py; time: clock.py; value text: fmt.py.
holder = {agent, session, pid, pidStart, holderPid, holderStart}. Each def names its old function.
Sections: L22-25 time · L28-75 holders · L78-440 leases
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import contextlib, datetime, json, os, re, sys, time
import os.path as osp

from . import paths
from .clock import now as _now, parse as _dt
from .jsonio import read_json, write_atomic
from .locks import locked
from .os_ import memo
from .proc import holder, pid_alive, pid_start
from .status import read_json_files

LIVE_CACHE = {}       # $script:KitLiveCache: key -> {at, v}, 15 s
LEASE_LOG_MAX = 1 << 20   # leases.jsonl: newest half kept past it
_LEASE_LAST = {}


# ---- time: aware datetimes (_dt, _now: _kit.clock; KIT_NOW honoured)
def _minutes(a, b):
    """Minutes from b to a; a missing or malformed time counts as infinitely old."""
    return (a - b).total_seconds() / 60 if a and b else float('inf')


# ---- holders: owners, boot time, pauses
def boot_time():
    """Return local timezone-aware boot datetime."""
    import psutil
    return datetime.datetime.fromtimestamp(psutil.boot_time()).astimezone()


def holder_alive(o):
    """Return True/False if holderPid is alive/dead, or None when holderPid is absent."""
    if not o or not o.get('holderPid'):
        return None
    return pid_alive(o['holderPid'], o.get('holderStart'))


def pause_covers(p, run='', agent=''):
    """True when pause p covers run (or agent, a row the pause listed): a released run never; '*' by product / kit kind."""
    run = str(run or '')
    if p.get('scope'):   # a stop (_kit.stops.open_holds)
        from . import stops
        return p['scope'] == 'all' or bool(run or agent) and stops.covers(p, stops.unit_of(own=False, run=run, agent=agent))
    if run and run in list(p.get('released') or []):
        return False
    if agent and any(isinstance(a, dict) and a.get('agent') == agent and (not a.get('run') or a.get('run') == run) for a in p.get('agents') or []):
        return True
    if str(p.get('run') or '') != '*':
        return bool(run) and str(p.get('run') or '') == run
    kr = bool(re.match(r'^(kitty|learny|tidy|kit)-', run))
    return not (str(p.get('kind') or '') == 'product' and kr) and not (str(p.get('kind') or '') == 'kit' and not kr)


def msg_key(m):
    """A board inbox message's key (ctx_hook's .pushed file, read_inbox_new): '<at epoch ms>|<from>|<fnv of the text>'."""
    at, s = _dt(m.get('at')), lambda v: '' if v is None else str(v)
    ms = (at - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)) // datetime.timedelta(milliseconds=1) if at else ''   # exact: no float ms
    return f"{ms}|{s(m.get('from'))}|{paths.fnv(s(m.get('text')))}"


def pause_at(ref=None):
    """Resolve active pause timestamp for a paused launch record (or its stored timestamp fallback)."""
    vals = [x for x in (ref if isinstance(ref, (list, tuple)) else [ref]) if x]
    v = str(vals[0]) if vals else ''
    if not v:
        return None
    leaf = osp.basename(v)
    for p in read_json_files(paths.kit_path('pauses')) or []:
        if osp.basename(str(p.get('file') or p.get('_file') or '')) == leaf:
            return p.get('at')
    return v if _dt(v) else None


# ---- leases: new, live, update, release by grace, lease log
def new_lease(agent, session='', owner_minutes=0, pid=0):
    """Construct standard lease payload {agent, session, at, holderPid, holderStart, ...}."""
    l = {'agent': agent, 'session': session, 'at': paths.kit_stamp(), **holder()}
    lease_back(agent)
    from .log import CALL   # here: the hooks load this file, the log's mask rules cost them 15 ms
    rn = ((CALL.get('who') or {}).get('run')) or os.environ.get('KIT_RUN', '')
    if rn:
        l['run'] = rn
    if owner_minutes:   # only owner holds keep minutes
        l['owner'] = True
        l['until'] = paths.kit_stamp('stored', _now() + datetime.timedelta(minutes=owner_minutes))
    if pid:
        l['pid'] = pid
        l['pidStart'] = pid_start(pid)
    return l


def agent_busy(agent):
    """Return True if agent has an active gated build/test or open browser session."""
    if not agent:
        return False
    from .gate import gate_ledger
    gl = gate_ledger()
    if any(str(x.get('owner') or '') == agent and pid_alive(x.get('pid'), x.get('start'))
           for x in (read_json_files(gl) or []) + (read_json_files(osp.join(gl, 'queue')) or [])):
        return True
    return any(pid_alive(x.get('pid'), x.get('start')) for x in read_json_files(osp.join(paths.kit_path('agents'), agent), 'busy-*.json') or [])


def live_cached(k, fn):
    """Call fn() and memoize result per key for 15 s."""
    return memo(LIVE_CACHE, k, 15, fn, keep_none=True)


def _json_dir(d):
    return [o for o in read_json_files(d) if isinstance(o, dict)]


def live(l):
    """Return True if lease holder remains active across owner hold, pid, workflow step, gated command, board beat, or coordinator heartbeat."""
    from .params import param
    from .gate import gate_ledger
    now, bm, a = _now(), float(param('idle.beatMinutes')), str(l.get('agent') or '')
    if l.get('owner') or (l.get('until') and not a and not l.get('holderPid')):   # a pre-lease hold keeps its minutes
        u = _dt(l.get('until'))
        return bool(u and u > now)
    if l.get('pid') and pid_alive(l['pid'], l.get('pidStart')):
        return True

    def steps():
        lf = paths.kit_path('live-steps')
        if osp.isfile(lf) and (time.time() - osp.getmtime(lf)) / 60 < bm:
            return read_json(lf)
        return None
    ls = live_cached('steps', steps) or {}
    lane = l.get('lane')
    mine = [x for x in (ls.get('labels') or []) if (a and str(x).split(':', 1)[-1].split('@')[0] == a) or (lane and re.search(f'@{re.escape(lane)}$', str(x)))]
    if any(x in (ls.get('running') or []) for x in mine):
        return True
    if a and any(g.get('owner') == a and pid_alive(g.get('pid'), g.get('start')) for g in live_cached('gate', lambda: _json_dir(gate_ledger()))):
        return True   # a holder in a long gated command writes no transcript
    sess, hl = l.get('session'), l.get('holder')

    def match(e):
        if sess:
            return e.get('session') == sess
        ea = e.get('agent')
        return bool((ea and (ea in (a, hl) or (a and str(ea).startswith(a + '@')))) or (hl and e.get('session') == hl))
    allb = [e for e in live_cached('board', lambda: _json_dir(paths.kit_path('board'))) if match(e)]

    def fresh(e, m):   # a silent agent writing its transcript is live
        from .status import last_activity
        x = live_cached(f"act:{e.get('session')}/{e.get('agent')}/{e.get('run')}", lambda: last_activity(str(e.get('transcript') or ''), e, str(e.get('tool') or '')))
        x = _dt(x)
        return bool(x and _minutes(now, x) < m)
    if any(e.get('status') != 'left' and (fresh(e, bm) or (e.get('pid') and pid_alive(e['pid'], e.get('pidStart')))) for e in allb):
        return True
    if mine or sess:
        return False   # its step finished / its board entry left or went quiet
    if re.fullmatch(r'main|coordinator', a):
        s = read_json(paths.kit_path('supervise-state')) or {}
        ca = _dt(s.get('coordAt')) if isinstance(s, dict) else None
        if ca and _minutes(now, ca) < max(bm, beat_minutes() + 5, 130):   # the coordinator signs every 120 min only
            return True   # its heartbeat's mark (the file's mtime is the server's sweep too)
        if holder_alive(live_cached('coordinator-wait', lambda: read_json(osp.join(paths.kit_path('wake'), '.wait-coordinator.lock.json')))):
            return True   # between two heartbeats: the session whose `bossy.py wake wait` ran last lives
    if allb and not any(e.get('status') != 'left' and fresh(e, 3 * bm) for e in allb):
        return False   # left / long quiet: the holder pid is the shared session's (a subagent)
    return holder_alive(l) is True


def beat_minutes():
    """Read seconds/minutes interval until next supervise heartbeat (sweep_minutes when the last sweep is old)."""
    s = read_json(paths.kit_path('supervise-state')) or {}
    nb, at = s.get('nextBeat') if isinstance(s, dict) else None, _dt(((s.get('report') or {}) if isinstance(s, dict) else {}).get('at'))
    if nb and at and _minutes(_now(), at) < 2 * float(nb):
        return float(nb)
    return sweep_minutes()


def sweep_minutes():
    """The usual gap between two sweeps of the dashboard server, in minutes, 15 at least: what data older than two of them is judged by."""
    from .params import param
    return max(15.0, float(param('dashboard.collectSec')) / 60)


def beat_prompt():
    """Return bossy supervise heartbeat prompt text."""
    orch = osp.join(paths.KIT_DIR, 'kitlib', 'bossy', 'bossy.py').replace('\\', '/')
    return (f"Run python -X utf8 {orch} supervise -Brief (the dashboard server's last sweep; it fixes what scripts can). Act on every ACT and WATCH "
            'line (spawn, resume or message agents, owner asks, decisions, deploy asks); no live run or agent left: stop this heartbeat. '
            'Reply accounts for EVERY ACT and WATCH line, grouped, plain words: done (what) / held (why, until when) / needs you (the question); '
            'a held group unchanged since the last beat = one short line with its count; never paste the stdout '
            '(detail: the dashboard URL it prints) (bossy E2).')


def next_beat(prev, base, act, env_fix, storage, build_fails, agents, live_, running):
    """Compute adaptive next supervise interval -> {min (5-30), why} from NEW ACT/ENV-FIX, open flags, or idle cadence."""
    from .params import add_obs, param
    many = int(param('supervise.manyAgents'))
    if agents > 0:
        with contextlib.suppress(Exception):
            add_obs('supervise.manyAgents', agents)
    if act or env_fix:
        r = (5, f'fast pace: {env_fix} new ENV-FIX' if env_fix else f'fast pace: {act} new ACT')
    elif storage or build_fails >= 3 or agents >= many:
        why = 'storage anomaly' if storage else (f'{build_fails} failed builds in a row' if build_fails >= 3 else f'{agents} live agents')
        r = (_round(base / 2), f'quick pace: {why}')
    elif not running and not agents:
        r = (30, 'slow pace: nothing runs')
    elif not live_:
        r = (_round((base + 30) / 2), 'slow pace: every agent idle')
    elif abs(prev - base) <= 2:
        r = (base, 'normal pace')
    else:
        r = (_round((prev + base) / 2), f'easing back to {_fmt(base)} min')
    return {'min': int(min(30, max(5, r[0]))), 'why': r[1]}


def _round(x):
    """[math]::Round: banker's rounding (Python round() does the same)."""
    return round(x)


def _fmt(x):
    return str(int(x)) if float(x).is_integer() else str(x)


def _dead_since(l, now, alive=False):
    """When a look first found this holder dead: kept in one cache file, as most callers save a lease only when `seen` moves. alive: forgotten."""
    f = osp.join(paths.kit_path('cache'), 'lease-dead.json')
    k = '|'.join(str(l.get(x) or '') for x in ('agent', 'session', 'run', 'holderPid', 'pid', 'slot', 'lane', 'lock', 'dir', 'at', 'since'))
    with contextlib.suppress(OSError, ValueError):
        s = read_json(f) if osp.exists(f) else {}
        first = _dt((s if isinstance(s, dict) else {}).get(k))
        if bool(first) != alive:
            return first
        os.makedirs(osp.dirname(f), exist_ok=True)
        with locked(f):
            s = read_json(f) if osp.exists(f) else {}
            s = {x: t for x, t in (s if isinstance(s, dict) else {}).items() if _minutes(now, _dt(t)) < 7 * 24 * 60 and x != k}   # param-ok: old rows go
            if not alive:
                s[k] = paths.kit_stamp('stored', now)
            write_atomic(f, json.dumps(s))
        return None if alive else now
    return None if alive else _dt(l.get('seen')) or now


def update_lease(l):
    """live -> seen refreshed (once a minute), grace cleared, True; dead -> grace counts down from the first
    dead sighting; past it the agent's lease is released by grace (params released.<agent>) -> False."""
    from .params import add_obs, now as kit_now, param
    now = _now()
    if live(l):
        _dead_since(l, now, alive=True)
        if l.get('graceLeft') is not None and _dt(l.get('seen')):
            add_obs('idle.graceMinutes', _minutes(now, _dt(l['seen'])), default=10)   # how long a live holder went silent
        if _minutes(now, _dt(l.get('seen'))) >= 1:
            l['seen'] = paths.kit_stamp('stored', now)
        if l.get('graceLeft') is not None:
            l['graceLeft'] = l['graceMin'] = l['released'] = None
        return True
    if l.get('owner') or (l.get('until') and not l.get('agent') and not l.get('holderPid')):
        return False
    if not _dt(l.get('seen')):
        _dead_since(l, now, alive=True)   # an earlier holder of the same name: its time is not this one's
        l['seen'] = paths.kit_stamp('stored', now)   # never seen live, or a malformed stamp
    if l.get('graceMin') is None:
        l['graceMin'] = float(param('idle.graceMinutes'))   # read once: a running grace keeps its value
    left = float(l['graceMin']) - _minutes(now, _dead_since(l, now))   # not from `seen`: looks are 10-15 min apart
    if left <= 0 and l.get('slot'):   # past the grace: a live successor's board row lists the slot (crafty wt pool)
        if move_slot_lease(l) or slot_board_holder(l):   # moved to a successor, or its session's board row still beats: never re-leased
            return True
    import math
    l['graceLeft'] = max(0, math.ceil(left))
    if left <= 0 and str(l.get('agent') or '') and not l.get('released'):
        l['released'] = True
        release_lease(str(l['agent']), {'at': paths.kit_stamp('stored', _dt(kit_now()) or now), 'quiet': round(_minutes(now, _dt(l['seen'])), 1), 'grace': l['graceMin']})
    return left > 0


def slot_file(leaf):
    """Return path to a slot's lease file."""
    return osp.join(paths.kit_path('wt-slots', create=True), f'{leaf}.json')


def move_slot_lease(l):
    """a dead holder's slot lease moves to the live agent whose board row lists the slot -> True."""
    from . import clock, params
    from .status import last_activity
    if not (l.get('slot') and l.get('path')) or l.get('parked') or l.get('creating'):
        return False
    mp, now, beat = paths.full(l['path']), clock.now(naive=True), params.num('idle.beatMinutes')

    def alive(r):
        if r.get('pid') and pid_alive(int(r['pid']), r.get('pidStart')):
            return True
        a = last_activity(str(r.get('transcript') or ''), r, str(r.get('tool') or ''))
        return bool(a and (now - a).total_seconds() / 60 < beat)
    row = next((r for r in read_json_files(paths.kit_path('board')) if r.get('agent') and str(r.get('status') or '') != 'left'
                and not (str(r.get('agent')) == str(l.get('agent') or '') and str(r.get('session') or '') == str(l.get('session') or ''))
                and any(x and paths.same(x, mp) for x in r.get('worktrees') or []) and alive(r)), None)
    if not row:
        return False
    write_lease_log('reclaim', 'slot', str(l['slot']), l, f"reclaim: moved to {row['agent']}, whose board row lists the slot ({l.get('agent')} has no live holder)")
    l.update(agent=str(row['agent']), session=str(row.get('session') or ''), run=str(row.get('run') or ''))
    for k in ('pid', 'pidStart', 'holderPid', 'holderStart', 'holder'):
        l[k] = row.get(k)
    l.update(at=paths.kit_stamp(), seen=paths.kit_stamp('stored', now), graceLeft=None, graceMin=None, released=None)
    f = slot_file(osp.basename(mp))
    if osp.exists(f):
        write_atomic(f, json.dumps(l, indent=2, default=str))
    write_lease_log('acquire', 'slot', str(l['slot']), l)
    return True


def live_lease_row(l):
    """Look up live board row matching lease session ID, else None."""
    if not str(l.get('session') or ''):
        return None
    r = read_json(osp.join(paths.kit_path('board'), f"{l['session']}.json"))
    return r if isinstance(r, dict) and str(r.get('status') or '') != 'left' and not r.get('takenOverBy') and holder_alive(r) is not False else None


def slot_board_holder(l):
    """Return live board row holding slot l within board.rowHours, else None."""
    from . import clock, params
    r = live_lease_row(l) if l.get('slot') else None
    b = clock.parse((r or {}).get('beat') or (r or {}).get('joined'), naive=True)
    return r if b and (clock.now(naive=True) - b).total_seconds() / 3600 < params.num('board.rowHours') else None


def release_lease(agent, r):
    """Record or clear released.<agent> timestamp in params.json (no-op when params.learning is off)."""
    from .config import setting
    if str(setting('params.learning', 'on')) == 'off':
        return
    try:
        from .params import read_params
        f = paths.kit_path('param-state', create=True)
        with locked(f):
            s = read_params(strict=True)
            if not s.get('released'):
                s['released'] = {}
            if r:
                s['released'][agent] = r
            else:
                s['released'].pop(agent, None)
            write_atomic(f, json.dumps(s, ensure_ascii=False, separators=(',', ':'), default=str))
    except Exception:
        pass


def lease_back(agent):
    """Observe whether an agent re-leased shortly after a grace reclaim, indicating the grace window was too short."""
    if not agent:
        return
    from .params import add_obs, now as kit_now, read_params
    r = ((read_params() or {}).get('released') or {}).get(agent)
    if not r:
        return
    gap = _minutes(_dt(kit_now()) or _now(), _dt(r.get('at')) or _now())
    if gap <= 3 * float(r.get('grace') or 0):
        add_obs('idle.graceMinutes', float(r.get('quiet') or 0) + gap, '', 'short', 10)
    release_lease(agent, None)


def write_lease_log(event, kind, name, lease=None, reason=''):
    """one leases-stream line {kind, name, branch, agent, session, holder, run, since, seen, reason, by} (empty
    fields dropped); a 'reclaim*' release logs as reclaim; the file is halved past 1 MB."""
    from .log import CALL, log_file, write_log
    lease = lease or {}
    reason = reason or os.environ.get('KIT_LEASE_REASON', '')
    if event == 'release' and reason.startswith('reclaim'):
        event = 'reclaim'
    iso = lambda v: paths.kit_stamp('stored', v) if isinstance(v, datetime.datetime) else ('' if v is None else str(v))
    by = (CALL.get('who') or {}).get('agent') or os.environ.get('KIT_AGENT', '')
    f = {'kind': kind, 'name': name, 'branch': str(lease.get('branch') or ''), 'agent': str(lease.get('agent') or ''),
         'session': str(lease.get('session') or ''), 'holder': str(lease.get('holder') or ''), 'run': str(lease.get('run') or ''),
         'since': iso(lease.get('at') or lease.get('since')), 'seen': iso(lease.get('seen')), 'reason': reason, 'by': by}
    row, wrote = {k: v for k, v in f.items() if v}, False
    try:
        lf = log_file('leases', create=True)
        with locked(lf):   # the append too: a line written while the file is cut was lost
            write_log('leases', event, row)
            wrote = True
            if osp.getsize(lf) > LEASE_LOG_MAX:
                with open(lf, encoding='utf-8') as fh:
                    ls = fh.read().splitlines()
                write_atomic(lf, '\n'.join(ls[len(ls) - int(len(ls) / 2):]) + '\n')
    except Exception:
        if not wrote:
            write_log('leases', event, row)


@contextlib.contextmanager
def lease_reason(reason):
    """Context manager setting KIT_LEASE_REASON for lease audit log lines."""
    o = os.environ.get('KIT_LEASE_REASON')
    os.environ['KIT_LEASE_REASON'] = reason
    try:
        yield
    finally:
        if o is None:
            os.environ.pop('KIT_LEASE_REASON', None)
        else:
            os.environ['KIT_LEASE_REASON'] = o


def lease_last():
    """Look up newest release/reclaim log summary for '<kind>|<name>' (re-parsed only on log change)."""
    from .log import log_file
    lf = log_file('leases')
    try:
        st = os.stat(lf)
        sig = f'{lf}|{st.st_size}|{st.st_mtime_ns}'
    except OSError:
        st, sig = None, f'{lf}||'
    if _LEASE_LAST.get('sig') == sig:
        return _LEASE_LAST['m']
    m = {}
    _LEASE_LAST.update(sig=sig, m=m)
    if st:
        with open(lf, encoding='utf-8', errors='replace') as fh:
            for x in fh:
                try:
                    o = json.loads(x)
                except ValueError:
                    continue
                if isinstance(o, dict) and o.get('event') in ('release', 'reclaim'):
                    m[f"{o.get('kind')}|{o.get('name')}"] = o
    return m


def format_lease_last(o):
    """'MM-dd HH:mm by <agent> (<event>: <reason>)' | 'never'."""
    if not o:
        return 'never'
    at = _dt(o.get('at'))
    ev, rs = str(o.get('event') or ''), str(o.get('reason') or '')
    what = rs if rs.startswith(ev) and rs else (ev + (f': {rs}' if rs else ''))
    return f"{at.astimezone().strftime('%m-%d %H:%M') if at else '?'} by {o.get('agent') or '?'} ({what})"
