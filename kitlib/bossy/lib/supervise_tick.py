"""Supervise ACT wake state (owner design 2026-12-03; one sweep, the dashboard server's, owner 2026-12-07).
ACT wake: a new ACT wakes the session once; a coordinator ACT still open next sweep wakes again, then turns red (no more wakes); an
owner ACT (decision, deploy ask) wakes again every supervise.ownerRecheckHours; gone -> dropped; WATCH never wakes. The due
lines are the sweep's `wake` (its beat interval, its result line).
Usage: imported by bossy.lib.supervise (no CLI). Exit codes: none (library).
Sections: L16-27 keys · L30-70 acts
"""
import re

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
