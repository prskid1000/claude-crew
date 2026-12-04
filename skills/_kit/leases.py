"""Leases, holders, pauses, beats (docs/reference/leases.md). Gate, GPU and lock state: gate.py; status
rows: status.py; params: params.py; markdown: markdown.py; decisions: decisions.py; net + exe: net.py; OS: os_.py; time: clock.py; value text: fmt.py.
holder = {agent, session, pid, pidStart, holderPid, holderStart}. Each def names its old function.
Sections: L19 time · L43 holders · L102 leases
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import contextlib, datetime, json, os, re, sys, time
import os.path as osp

from . import paths
from .jsonio import locked, read_json, write_atomic
from .log import CALL, log_file, write_log
from .proc import holder, pid_alive, pid_start

LIVE_CACHE = {}       # $script:KitLiveCache: key -> {at, v}, 15 s
LEASE_LOG_MAX = 1 << 20   # leases.jsonl: newest half kept past it
_LEASE_LAST = {}


# ---- time: ISO / datetime values as aware datetimes
def _dt(v):
    """A stored stamp, ISO string or datetime -> aware datetime; None when empty or malformed."""
    if v is None or v == '':
        return None
    if isinstance(v, datetime.datetime):
        return v if v.tzinfo else v.astimezone()
    try:
        d = datetime.datetime.fromisoformat(str(v).strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    return d if d.tzinfo else d.astimezone()


def _now():
    from .clock import now
    return now()   # KIT_NOW honoured (Get-KitNow)


def _minutes(a, b):
    """Minutes from b to a; a missing or malformed time counts as infinitely old."""
    return (a - b).total_seconds() / 60 if a and b else float('inf')


# ---- holders: owners, boot time, pauses
def supervise_owner(session=''):
    """Get-SuperviseOwner: the supervise lock owner = the heartbeat's session, else holder<pid>, else the topmost shell."""
    if session:
        return session
    if os.environ.get('CLAUDE_CODE_SESSION_ID'):
        return os.environ['CLAUDE_CODE_SESSION_ID']
    h = holder()
    if h.get('holderPid'):
        return f"holder{h['holderPid']}"
    import psutil
    top = os.getpid()
    try:
        p = psutil.Process(top)
        for _ in range(12):
            p = p.parent()
            if not p:
                break
            top = p.pid
    except psutil.Error:
        pass
    return f'shell{top}' if top != os.getpid() else f'pid{os.getpid()}'


def boot_time():
    """Get-KitBootTime: local aware datetime of the last boot."""
    import psutil
    return datetime.datetime.fromtimestamp(psutil.boot_time()).astimezone()


def holder_alive(o):
    """Test-KitHolder: True | False; None when o has no holderPid."""
    if not o or not o.get('holderPid'):
        return None
    return pid_alive(o['holderPid'], o.get('holderStart'))


def pause_covers(p, run=''):
    """Test-KitPauseCovers: a pause's scope: its run, or '*' minus released runs; kind product spares kit runs, kind kit the rest."""
    if str(p.get('run') or '') != '*':
        return str(p.get('run') or '') == run
    kr = bool(re.match(r'^(kitty|tidy|kit)-', run or ''))
    return run not in list(p.get('released') or []) and not (str(p.get('kind') or '') == 'product' and kr) and not (str(p.get('kind') or '') == 'kit' and not kr)


def pause_at(ref=None):
    """Get-KitPauseAt: a launch record's paused = its pause file (any name) -> that pause's at; an older record's time as is."""
    vals = [x for x in (ref if isinstance(ref, (list, tuple)) else [ref]) if x]
    v = str(vals[0]) if vals else ''
    if not v:
        return None
    from .status import read_json_files
    leaf = osp.basename(v)
    for p in read_json_files(paths.kit_path('pauses')) or []:
        if osp.basename(str(p.get('file') or p.get('_file') or '')) == leaf:
            return p.get('at')
    return v if _dt(v) else None


# ---- leases: new, live, update, release by grace, lease log
def new_lease(agent, session='', owner_minutes=0, pid=0):
    """New-KitLease: {agent, session, at, holderPid, holderStart, run?, owner?, until?, pid?, pidStart?}."""
    l = {'agent': agent, 'session': session, 'at': paths.kit_stamp(), **holder()}
    lease_back(agent)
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
    """Test-KitAgentBusy: a gated build / test of the agent runs or queues, or a browser session (busy-<pid>.json) lives."""
    if not agent:
        return False
    from .gate import gate_ledger
    from .status import read_json_files
    gl = gate_ledger()
    if any(str(x.get('owner') or '') == agent and pid_alive(x.get('pid'), x.get('start'))
           for x in (read_json_files(gl) or []) + (read_json_files(osp.join(gl, 'queue')) or [])):
        return True
    return any(pid_alive(x.get('pid'), x.get('start')) for x in read_json_files(osp.join(paths.kit_path('agents'), agent), 'busy-*.json') or [])


def live_cached(k, fn):
    """Get-KitLiveCached: fn() cached 15 s per key."""
    c = LIVE_CACHE.get(k)
    if not c or time.time() - c['at'] > 15:
        c = LIVE_CACHE[k] = {'at': time.time(), 'v': fn()}
    return c['v']


def _json_dir(d):
    out = []
    for n in (os.listdir(d) if osp.isdir(d) else []):
        if n.endswith('.json'):
            o = read_json(osp.join(d, n))
            if isinstance(o, dict):
                out.append(o)
    return out


def live(l):
    """Test-KitLive: the lease's holder lives: owner hold minutes, its pid, its running workflow step, its gated command, a fresh
    board entry, the coordinator's heartbeat, else its holder pid."""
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
        f = paths.kit_path('supervise-state')
        if osp.isfile(f) and (time.time() - osp.getmtime(f)) / 60 < max(bm, beat_minutes() + 5):
            return True   # its heartbeat writes it
    if allb and not any(e.get('status') != 'left' and fresh(e, 3 * bm) for e in allb):
        return False   # left / long quiet: the holder pid is the shared session's (a subagent)
    return holder_alive(l) is True


def beat_minutes():
    """Get-KitBeatMinutes: the last supervise NEXT; one older than 2 beats = coordinator stopped -> supervise.heartbeatMinutes."""
    s = read_json(paths.kit_path('supervise-state')) or {}
    nb, at = s.get('nextBeat') if isinstance(s, dict) else None, _dt(((s.get('report') or {}) if isinstance(s, dict) else {}).get('at'))
    if nb and at and _minutes(_now(), at) < 2 * float(nb):
        return float(nb)
    from .params import param
    return float(param('supervise.heartbeatMinutes'))


def beat_prompt():
    """Get-KitBeatPrompt: the bossy E1 heartbeat prompt."""
    orch = osp.join(paths.KIT_DIR, 'skills', 'bossy', 'bossy.py').replace('\\', '/')
    return (f"Run python -X utf8 {orch} supervise -AutoFix -Brief. Act on every ACT and WATCH line; no live run or agent left: stop this heartbeat. "
            'Reply = 1-4 lines of the actions taken this beat, plus one line only when an ACT needs the owner; never paste the stdout '
            '(detail: the dashboard URL it prints) (bossy E1).')


def next_beat(prev, base, act, env_fix, storage, build_fails, agents, live_, running):
    """Get-KitNextBeat -> {min (5-30), why}: fast on NEW ACT / ENV-FIX, quick on trouble, slow when idle, else back to base."""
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


def update_lease(l):
    """Update-KitLease: live -> seen refreshed (once a minute), grace cleared, True; dead -> grace counts down from the first
    dead sighting; past it the agent's lease is released by grace (params released.<agent>) -> False."""
    from .params import add_obs, now as kit_now, param
    now = _now()
    if live(l):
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
        l['seen'] = paths.kit_stamp('stored', now)   # first seen dead (or a malformed stamp): the grace starts now
    if l.get('graceMin') is None:
        l['graceMin'] = float(param('idle.graceMinutes'))   # read once: a running grace keeps its value
    left = float(l['graceMin']) - _minutes(now, _dt(l['seen']))
    if left <= 0 and l.get('slot'):   # past the grace: a live successor's board row lists the slot (crafty wt pool)
        mv, hd = _slot_mover()
        if mv and (mv(l) or hd(l)):   # moved to a successor, or its session's board row still beats: never re-leased
            return True
    import math
    l['graceLeft'] = max(0, math.ceil(left))
    if left <= 0 and str(l.get('agent') or '') and not l.get('released'):
        l['released'] = True
        release_lease(str(l['agent']), {'at': paths.kit_stamp('stored', _dt(kit_now()) or now), 'quiet': round(_minutes(now, _dt(l['seen'])), 1), 'grace': l['graceMin']})
    return left > 0


def _slot_mover():
    """(Move-KitSlotLease, Get-KitSlotBoardHolder) of crafty wt pool; (None, None) when that module is missing."""
    try:
        from crafty.lib.wt_pool import move_slot_lease, slot_board_holder
        return move_slot_lease, slot_board_holder
    except ImportError:
        return None, None


def release_lease(agent, r):
    """Set-KitLeaseReleased: params.json released.<agent> = r (None: removed); never fails a lease; params.learning off: nothing."""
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
    """Test-KitLeaseBack: leasing again within 3 graces of a grace release -> it was alive, the grace too short (observed)."""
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
    """Write-KitLeaseLog: one leases-stream line {kind, name, branch, agent, session, holder, run, since, seen, reason, by} (empty
    fields dropped); a 'reclaim*' release logs as reclaim; the file is halved past 1 MB."""
    lease = lease or {}
    reason = reason or os.environ.get('KIT_LEASE_REASON', '')
    if event == 'release' and reason.startswith('reclaim'):
        event = 'reclaim'
    iso = lambda v: paths.kit_stamp('stored', v) if isinstance(v, datetime.datetime) else ('' if v is None else str(v))
    by = (CALL.get('who') or {}).get('agent') or os.environ.get('KIT_AGENT', '')
    f = {'kind': kind, 'name': name, 'branch': str(lease.get('branch') or ''), 'agent': str(lease.get('agent') or ''),
         'session': str(lease.get('session') or ''), 'holder': str(lease.get('holder') or ''), 'run': str(lease.get('run') or ''),
         'since': iso(lease.get('at') or lease.get('since')), 'seen': iso(lease.get('seen')), 'reason': reason, 'by': by}
    write_log('leases', event, {k: v for k, v in f.items() if v})
    try:
        lf = log_file('leases')
        if osp.getsize(lf) > LEASE_LOG_MAX:
            with locked(lf):
                with open(lf, encoding='utf-8') as fh:
                    ls = fh.read().splitlines()
                write_atomic(lf, '\n'.join(ls[len(ls) - int(len(ls) / 2):]) + '\n')
    except Exception:
        pass


@contextlib.contextmanager
def lease_reason(reason):
    """Invoke-KitLeaseReason: KIT_LEASE_REASON = reason inside the with block (lease log lines carry it)."""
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
    """Get-KitLeaseLast: '<kind>|<name>' -> its newest release / reclaim line (status 'last used'); parsed once per log change."""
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
    """Format-KitLeaseLast: 'MM-dd HH:mm by <agent> (<event>: <reason>)' | 'never'."""
    if not o:
        return 'never'
    at = _dt(o.get('at'))
    ev, rs = str(o.get('event') or ''), str(o.get('reason') or '')
    what = rs if rs.startswith(ev) and rs else (ev + (f': {rs}' if rs else ''))
    return f"{at.astimezone().strftime('%m-%d %H:%M') if at else '?'} by {o.get('agent') or '?'} ({what})"
