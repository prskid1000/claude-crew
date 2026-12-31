"""Supervise ACT wake state (owner design 2026-12-03; one sweep, the dashboard server's, owner 2026-12-07).
ACT wake: a new ACT wakes the session once; a coordinator ACT still open next sweep wakes again, then turns red (no more wakes); an
owner ACT (decision, deploy ask) wakes again every supervise.ownerRecheckHours; gone -> dropped; WATCH never wakes. The due
lines are the sweep's `wake` (its beat interval, its result line).
Ring: `rings` picks the ACTs whose wake row `bossy.py wake wait` gives the coordinator, each item once while it stays open.
Usage: imported by bossy.lib.supervise (no CLI). Exit codes: none (library).
Sections: L17-37 keys · L40-130 acts
"""
import re, time

from _kit.clock import epoch, stored

OWNER_KINDS = ('DECISION', 'DEPLOY ASK')   # the owner answers these: re-raised every supervise.ownerRecheckHours, never red
OWNER_RX = re.compile(r'^(DECISION\b|deploy (ask|request)\b|DEPLOY ASK\b)', re.I)


# ---- keys: one ACT = one key across sweeps
def sorted_lists(t):
    return re.sub(r'(?<![\w.-])[\w.-]*\w(?:\s*,\s*[\w.-]*\w)+', lambda m: ', '.join(sorted(re.split(r'\s*,\s*', m.group(0)))), t)


REF = re.compile(r'(?<![\w.!#-])[a-z][\w./]*(?:-[a-z][\w./]*)*[-!#]\d+(?:-\d+)*(?!\w|\.\w)', re.I)   # devy-3, kit/fix-2, web/app!17: a name, no count
_KEEP = rf'{REF.pattern}|(?<!\w)[!#]\d+\b|\b(?:pid|port) \d+\b'
_COUNT = r'\b(?=[a-f]*\d)[0-9a-f]{7,40}\b|\b\d+(?:\.\d+)*(?:s|m|h|d|x|min|kb|mb|gb)?\b'   # a commit; 7, 5m, 2h, 12.3


def counts_out(t):
    """Ages, counts, percents and commits as '#'; a number that names an agent, MR, run, branch or process stays (devy-1 is not devy-2)."""
    return re.sub(rf'({_KEEP})|{_COUNT}', lambda m: m[1] or '#', t, flags=re.I)


def flag_key(what):
    return re.sub(r'\s+', ' ', counts_out(sorted_lists(str(what).lower()))).strip()[:160]


def is_owner(flag):
    return str(flag.get('kind') or '').upper() in OWNER_KINDS or bool(OWNER_RX.match(str(flag.get('what') or '')))


# ---- acts: the wake state (state['wake'] = {key: {what, action, owner, first, woke, wakes, red, section}})
ROW = ('kind', 'who', 'problem', 'group', 'ackNeeds', 'refs', 'run', 'session', 'gate')   # what a kept ACT shows again


def kept_acts(state, late, flags):
    """The open ACTs of the sections in `late` (no time, or crashed) that `flags` lacks, as flags: not checked again is not settled."""
    was, on = state.get('wake') if isinstance(state.get('wake'), dict) else {}, {ring_key(f) for f in flags}
    for o in was.values():
        if o.get('section') in late and 'row' in o and (k := ring_key({**o['row'], 'what': o.get('what', '')})) not in on:   # no row: stored by older code, it would ring as new
            on.add(k)   # its older text is the same item
            at = epoch(o.get('at') or o.get('woke'))
            yield {'level': 'ACT', 'what': o.get('what', ''), **(o.get('row') or {}), 'red': bool(o.get('red')), 'kept': True,
                   'action': f"from the check of {time.strftime('%H:%M', time.localtime(at))}, not checked again since: {o.get('action', '')}"}


def update_acts(state, flags, now, ran, act_sec=None, owner_recheck_hours=4.0):
    """flags: this tick's flags (any level); ran: the sections that ran this tick (an ACT of a section that did not run is kept,
    never dropped or re-woken). Returns the flags that wake the session now; marks state['wake'][k]['red'] and flag['red']."""
    act_sec = act_sec or {}
    was = state.get('wake') if isinstance(state.get('wake'), dict) else {}
    new, due, stamp = {}, [], stored(now)
    seen = set()
    for f in flags:
        if f.get('level') != 'ACT' or f.get('kept'):
            continue
        k = flag_key(f.get('what', ''))
        if k in seen:
            continue
        seen.add(k)
        o, owner = dict(was.get(k) or {}), is_owner(f)
        o.update(what=f.get('what', ''), action=f.get('action', ''), owner=owner, section=act_sec.get(k) or o.get('section') or '', at=stamp,
                 row={x: f[x] for x in ROW if f.get(x)})
        if not o.get('first'):
            o.update(first=stamp, woke=stamp, wakes=1, red=False)
            due.append(f)
        elif owner:
            if now - epoch(o.get('woke')) >= 3600 * float(owner_recheck_hours or 4):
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


RUNG = ('DECISION', 'ENV-FIX', 'JOB STOPPED', 'WAKE')   # decide.py and land_jobs.py ring these themselves; WAKE: no wait runs, so no row helps


def ring_key(f):
    """One item across sweeps: an orphan or a task clock by its subject (its text tells the changing state), a hung server by its name, else flag_key."""
    kind = str(f.get('kind') or '')
    if kind in ('ORPHAN', 'TASK CLOCK', 'HUNG CALL') and f.get('who'):
        return f"{kind} {re.sub('^.*, task ', '', str(f['who']))}".lower()
    return flag_key(f.get('what') or '')


def rings(state, flags, now, busy, recheck_hours=4.0, forget_minutes=60.0):
    """[(key, line)]: the ACTs to ring now. state['rung'] = {key: {at, seen}} says each open item once (an owner item again every recheck_hours), across
    restarts; an item gone forget_minutes is new again (up to the last sweep: a server that was down saw nothing go). busy(flag): an agent already has the fix: no ring until that ends."""
    first, stamp, out = not isinstance(state.get('rung'), dict), stored(now), []
    last = epoch(state.get('rungAt')) or now
    rung = {} if first else {k: o for k, o in state['rung'].items() if last - epoch(o.get('seen')) < 60 * forget_minutes}
    for f in flags:
        if f.get('level') != 'ACT':
            continue
        k, kind = ring_key(f), str(f.get('kind') or str(f.get('what') or '').split(' ', 1)[0])
        o = rung.get(k)
        if o:
            o['seen'] = stamp
            if not is_owner(f) or now - epoch(o['at']) < 3600 * float(recheck_hours or 4):
                continue
        elif busy(f):
            continue
        rung[k] = {'at': stamp, 'seen': stamp}
        if o or not (first or kind in RUNG):   # the first sweep with this code: what is open was told before
            out.append((k, f"{str(f.get('what', ''))[:150]} -> {str(f.get('action', ''))[:140]}"))
    state['rung'], state['rungAt'] = rung, stamp
    return out


def act_line(f):
    """The wake line the session reads (the -Brief ACT row shape: '[ACT] what -> action')."""
    return f"[ACT{' RED' if f.get('red') else ''}] {f.get('what', '')} -> {f.get('action', '')}"
