"""Supervise tiers, ACT wake state and the session waiter (owner design 2026-12-03, kit-plan-2026-12-04 section 1).
Two disjoint tiers: essential every tick (agents dead / stuck / orphan, decisions, leases, RAM, task clocks, finished runs,
auto-fixes, the ACT list) and heavy every supervise.fullSweepMinutes (trends, tuning, kit internals, usage stats, big data files);
both due -> one process runs both, no section twice. ACT wake: a new ACT wakes the session once; a coordinator ACT still open next
tick wakes again, then turns red (no more wakes); an owner ACT (decision, deploy ask) wakes again every supervise.ownerRecheckHours;
gone -> dropped; WATCH never wakes. The tick writes the due lines to <cache>/supervise-wake.json; tick.py --wait prints them.
Usage: imported by bossy.lib.supervise and tick.py (no CLI). Exit codes: none (library).
Sections: L15 tiers · L49 keys · L63 acts · L106 wake file · L128 waiter
"""
import datetime, json, os, re, time
import os.path as osp

from _kit import jsonio, paths, proc

# ---- tiers: section name -> tier (the sweep's Within / Phase names); a name in both is a bug (test_supervise_tick)
ESSENTIAL = ('prefetch', 'workflows', 'run records', 'wave reports', 'board', 'status rows', 'memory', 'guards', 'shells', 'guard log',
             'tracker checks', 'QA bug tasks', 'failedTesting tasks', 'decisions', 'flags', 'task clocks', 'leases', 'retro', 'handoffs',
             'run budgets', 'anomalies', 'acts')
HEAVY = ('budget usage', 'param learn', 'storage', 'cleanup', 'repo sync', 'kit tests', 'untracked MRs', 'tags', 'scope', 'stats',
         'usage stats', 'dashboard data')
OWNER_KINDS = ('DECISION', 'DEPLOY ASK')   # the owner answers these: re-raised every supervise.ownerRecheckHours, never red
OWNER_RX = re.compile(r'^(DECISION\b|deploy (ask|request)\b|DEPLOY ASK\b)', re.I)


def tier_of(section):
    return 'heavy' if section in HEAVY else 'essential'


def due_tiers(state, now, full_minutes, force_full=False):
    """('essential',) or ('essential', 'heavy'): heavy when its last run is supervise.fullSweepMinutes old (or never ran)."""
    last = _ts((state or {}).get('heavyAt'))
    heavy = force_full or not last or now - last >= 60 * max(1.0, float(full_minutes or 20))
    return ('essential', 'heavy') if heavy else ('essential',)


def runs(section, tiers):
    """Within's tier gate: the section runs in this process only when its tier is due."""
    return tier_of(section) in tiers


def _ts(s):
    try:
        d = datetime.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
        return (d if d.tzinfo else d.astimezone()).timestamp()
    except ValueError:
        return 0.0


# ---- keys: one ACT = one key across sweeps (crafty lib/supervise_report.py Get-KitFlagKey; moves to _kit once core ports it)
def sorted_lists(t):
    return re.sub(r'(?<![\w.-])[\w.-]*\w(?:\s*,\s*[\w.-]*\w)+', lambda m: ', '.join(sorted(re.split(r'\s*,\s*', m.group(0)))), t)


def flag_key(what):
    k = re.sub(r'\s+', ' ', re.sub(r'\b\d+\b', '#', sorted_lists(str(what).lower()))).strip()
    return k[:160]


def is_owner(flag):
    return str(flag.get('kind') or '').upper() in OWNER_KINDS or bool(OWNER_RX.match(str(flag.get('what') or '')))


# ---- acts: the wake state (state['wake'] = {key: {what, action, owner, first, woke, wakes, red, section}})
def update_acts(state, flags, now, ran, act_sec=None, owner_recheck_hours=4.0):
    """flags: this tick's flags (any level); ran: the sections that ran this tick (an ACT of a section that did not run is kept,
    never dropped or re-woken). Returns the flags that wake the session now; marks state['wake'][k]['red'] and flag['red']."""
    act_sec = act_sec or {}
    was = state.get('wake') if isinstance(state.get('wake'), dict) else {}
    new, due, stamp = {}, [], paths.kit_stamp('stored', datetime.datetime.fromtimestamp(now, datetime.timezone.utc))
    seen = set()
    for f in flags:
        if f.get('level') != 'ACT':
            continue
        k = flag_key(f.get('what', ''))
        if k in seen:
            continue
        seen.add(k)
        o, owner = dict(was.get(k) or {}), is_owner(f)
        o.update(what=f.get('what', ''), action=f.get('action', ''), owner=owner, section=act_sec.get(k) or o.get('section') or '')
        if not o.get('first'):
            o.update(first=stamp, woke=stamp, wakes=1, red=False)
            due.append(f)
        elif owner:
            if now - _ts(o.get('woke')) >= 3600 * float(owner_recheck_hours or 4):
                o.update(woke=stamp, wakes=int(o.get('wakes') or 0) + 1)
                due.append(f)
        elif int(o.get('wakes') or 0) < 2:   # not acted on in one tick: one more wake
            o.update(woke=stamp, wakes=2)
            due.append(f)
        else:
            o['red'] = True
        f['red'] = bool(o.get('red'))
        new[k] = o
    for k, o in was.items():   # a section that did not run keeps its ACTs; a ran one drops the gone ones
        if k not in new and o.get('section') and o['section'] not in ran:
            new[k] = o
    state['wake'] = new
    return due


def act_line(f):
    """The wake line the session reads (the -Brief ACT row shape: '[ACT] what -> action')."""
    return f"[ACT{' RED' if f.get('red') else ''}] {f.get('what', '')} -> {f.get('action', '')}"


# ---- wake file: <cache>/supervise-wake.json {seq, at, lines}; the tick appends due lines, the waiter consumes past its seq
def wake_file():
    return osp.join(paths.kit_path('cache', create=True), 'supervise-wake.json')


def write_wake(lines, now=None):
    """A tick with due lines bumps seq; none -> the file is not touched (no write per quiet tick)."""
    if not lines:
        return None
    f = wake_file()
    with jsonio.locked(f):
        o = jsonio.read_json(f, {}) or {}
        o = {'seq': int(o.get('seq') or 0) + 1, 'at': paths.kit_stamp(), 'lines': list(lines)}
        jsonio.write_atomic(f, json.dumps(o, indent=1))
    return o['seq']


def read_wake():
    o = jsonio.read_json(wake_file(), {}) or {}
    return int(o.get('seq') or 0), list(o.get('lines') or [])


# ---- waiter: tick.py --wait (the session's one background shell; no tokens while it waits)
def waiter_file():
    return osp.join(paths.kit_path('cache', create=True), 'tick-waiter.json')


def wait(poll=2.0, max_seconds=12 * 3600, since=None, out=print):
    """Blocks until the tick writes a wake past `since` (default: the seq at start), prints its lines, returns 0.
    Another live waiter -> 'WAITER live pid <n>' and 0 at once (the 60-min cron re-arm is idempotent). Expiry -> 'WAITER expired' and 0."""
    wf = waiter_file()
    other = jsonio.read_json(wf, {}) or {}
    if other.get('pid') and other.get('pid') != os.getpid() and proc.pid_alive(other.get('pid'), other.get('start')):
        out(f"WAITER live pid {other['pid']}")
        return 0
    me = {'pid': os.getpid(), 'start': proc.pid_start(os.getpid()), 'at': paths.kit_stamp()}
    jsonio.write_atomic(wf, json.dumps(me))
    try:
        seq0 = read_wake()[0] if since is None else int(since)
        t_end = time.time() + max_seconds
        while time.time() < t_end:
            seq, lines = read_wake()
            if seq > seq0 and lines:
                for x in lines:
                    out(x)
                out(f'WAKE seq {seq}: re-arm with python -X utf8 <kit>/skills/bossy/tick.py --wait --since {seq}')
                return 0
            time.sleep(poll)
        out(f'WAITER expired after {int(max_seconds)} s: re-arm (tick.py --wait)')
        return 0
    finally:
        cur = jsonio.read_json(wf, {}) or {}
        if cur.get('pid') == os.getpid():
            try:
                os.remove(wf)
            except OSError:
                pass
