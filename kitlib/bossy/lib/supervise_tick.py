"""Supervise ACT wake state and the session waiter (owner design 2026-12-03; one sweep, the dashboard server's, owner 2026-12-07).
ACT wake: a new ACT wakes the session once; a coordinator ACT still open next sweep wakes again, then turns red (no more wakes); an
owner ACT (decision, deploy ask) wakes again every supervise.ownerRecheckHours; gone -> dropped; WATCH never wakes. The sweep writes
the due lines to <cache>/supervise-wake.json; tick.py --wait prints them.
Usage: imported by bossy.lib.supervise and tick.py (no CLI). Exit codes: none (library).
Sections: L18-29 keys · L32-72 acts · L75-98 wake file · L101-136 waiter
"""
import json, os, re, types
import os.path as osp

from _kit import jsonio, locks, paths, proc
from _kit.clock import epoch, stored

OWNER_KINDS = ('DECISION', 'DEPLOY ASK')   # the owner answers these: re-raised every supervise.ownerRecheckHours, never red
OWNER_RX = re.compile(r'^(DECISION\b|deploy (ask|request)\b|DEPLOY ASK\b)', re.I)


# ---- keys: one ACT = one key across sweeps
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
    new, due, stamp = {}, [], stored(now)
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


def act_line(f):
    """The wake line the session reads (the -Brief ACT row shape: '[ACT] what -> action')."""
    return f"[ACT{' RED' if f.get('red') else ''}] {f.get('what', '')} -> {f.get('action', '')}"


# ---- wake file: <cache>/supervise-wake.json {seq, at, lines, gates}; the tick appends due lines, the waiter consumes past its seq
def wake_file():
    return osp.join(paths.kit_path('cache', create=True), 'supervise-wake.json')


def write_wake(lines, gates=()):
    """A tick with due lines bumps seq; none -> the file is not touched (no write per quiet tick). gates: whose work each line is about (crash_gate.ask_first's names)."""
    if not lines:
        return None
    f = wake_file()
    with locks.locked(f):
        o = jsonio.read_json(f, {}) or {}
        o = {'seq': int(o.get('seq') or 0) + 1, 'at': stored(), 'lines': list(lines), 'gates': list(gates)}
        jsonio.write_atomic(f, json.dumps(o, indent=1))
    return o['seq']


def _wake():
    o = jsonio.read_json(wake_file(), {}) or {}
    return int(o.get('seq') or 0), list(o.get('lines') or []), list(o.get('gates') or [])


def read_wake():
    return _wake()[:2]


# ---- waiter: tick.py --wait (the session's one background shell; no tokens while it waits)
def waiter_file():
    return osp.join(paths.kit_path('cache', create=True), 'tick-waiter.json')


def wait(poll=2.0, max_seconds=12 * 3600, since=None, out=print):
    """Blocks until the tick writes a wake past `since` (default: the seq at start), prints its lines, returns 0.
    Another live waiter -> 'WAITER live pid <n>' and 0 at once (the 60-min cron re-arm is idempotent). Expiry -> 'WAITER expired' and 0."""
    wf = waiter_file()
    with locks.locked(wf):   # check and claim as one step: two waiters started together, one runs
        other = jsonio.read_json(wf, {}) or {}
        if other.get('pid') and other.get('pid') != os.getpid() and proc.pid_alive(other.get('pid'), other.get('start')):
            out(f"WAITER live pid {other['pid']}")
            return 0
        me = {'pid': os.getpid(), 'start': proc.pid_start(os.getpid()), 'at': stored()}
        jsonio.write_atomic(wf, json.dumps(me))
    try:
        from _kit.os_ import wait_change
        seq0 = read_wake()[0] if since is None else int(since)
        got = wait_change(lambda: (lambda w: w if w[0] > seq0 and w[1] else None)(_wake()), [osp.dirname(wake_file())], max_seconds, poll, min_gap=poll)
        if got:   # the wake file's folder changes when the tick writes it
            from bossy.lib import crash_gate
            once = types.SimpleNamespace()
            for i, x in enumerate(got[1]):
                out(crash_gate.gate_line(x, got[2][i] if i < len(got[2]) else None, once))
            out(f'WAKE seq {got[0]}: re-arm with python -X utf8 <kit>/kitlib/bossy/tick.py --wait --since {got[0]}')
            return 0
        out(f'WAITER expired after {int(max_seconds)} s: re-arm (tick.py --wait)')
        return 0
    finally:
        cur = jsonio.read_json(wf, {}) or {}
        if cur.get('pid') == os.getpid():
            try:
                os.remove(wf)
            except OSError:
                pass
