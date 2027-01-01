"""Task clock: each task's elapsed time from first kit
call -> done (owner 2026-11-25: every task under budget.taskMinutes). The verbs in crafty/vocab.json clockPhases write a start and an
end row of their phase (_kit.cli.clock_phase). Per task: elapsed (time with a live agent), the phase it is in, minutes
per phase, MR opened, done. supervise: a task past budget.taskMrMinutes with no MR or past budget.taskMinutes not done is an ACT naming
the blocker phase only when its current step runs far over that step's usual time (step_limits; owner 2027-01-01) or no MR came in 4 x the
target, the others share one WATCH line; WATCH investigating past budget.investigateMinutes. The page: each Delivery task row (bossy.lib.outcomes).
Usage: task_clock(now) · hooks 'supervise_flags' · format_cell / clock_line (page).
Exit codes: none (library).
Sections: L20-163 clock · L166-243 flags · L246-275 page"""
import datetime, html, re
import os.path as osp

from _kit import config, fmt, jsonio, log, paths
from bossy.lib import util

NEXT = {'investigate': 'investigate', 'code': 'code', 'build': 'code', 'lane': 'local', 'local': 'local', 'precheck': 'mr', 'mr': 'review',
        'ci': 'review', 'merge': 'merge', 'decision': 'code'}   # a phase between calls: the one its last call leads to


# ---- clock: clock rows -> one dict per task {task, agent, run, start, min, done, doneAt, mrAt, mrs, mrMin, now, nowMin, open, spent, stopped, idle}
def span_minutes(spans, frm, to):
    """Measure-KitClockSpan: minutes covered by (start, end) intervals inside [frm, to] (overlaps count once)."""
    total, reach = 0.0, frm
    for s0, s1 in sorted((s for s in spans if s), key=lambda s: s[0]):
        s, x = max(s0, reach), min(s1, to)
        if x > s:
            total += (x - s).total_seconds() / 60
            reach = x
    return total


def _holder_alive(b):
    from _kit import leases
    try:
        return leases.holder_alive(b)
    except NotImplementedError:
        return None


_MEMO = {}


def task_clock(at=None, hours=24.0, rows=None, board=None):
    """Compute elapsed live-agent time per task, stopping at `track.doneAt` or `track.mergedSeenAt`."""
    at = at or util.now()
    if rows is None and board is None:
        mk = (at.strftime('%Y%m%d%H%M'), hours)
        if mk not in _MEMO:
            _MEMO.clear()
            cut = at - datetime.timedelta(hours=hours)
            _MEMO[mk] = task_clock(at, hours, list(log.read_log(['clock'], cut)), util.read_json_files(paths.kit_path('board')))
        return _MEMO[mk]
    cut = at - datetime.timedelta(hours=hours)
    crow = sorted((r for r in rows if r.get('at') and r.get('phase') and util.parse_at(r['at']) and util.parse_at(r['at']) <= at),
                  key=lambda r: util.parse_at(r['at']))
    by_item, by_agent, by_other, is_run = {}, {}, {}, set()   # by_other: the agent's rows whose items name other tasks
    for b in board:
        if not (b and b.get('joined') and b.get('beat') and util.parse_at(b['beat']) and util.parse_at(b['beat']) >= cut):
            continue
        if b.get('run'):
            is_run.add(str(b['run']))
        its = str(b.get('items') or '')
        bi = list(dict.fromkeys([x for x in re.split(r'[\s,;()]+', its) if x] + util.item_tasks(its)))
        for i in bi:
            by_item.setdefault(i, []).append(b)
        (by_agent if not bi else by_other).setdefault(str(b.get('agent') or ''), []).append(b)
    last, by, on_board = {}, {}, set(by_agent) | set(by_other)
    alive_min = 2 * util.fparam('idle.graceMinutes', 10)
    tag = config.conf().tracker_tag

    def last_sign(b):
        t0 = util.parse_at(b['beat'])
        tr = str(b.get('transcript') or '')
        if tr and osp.isfile(tr):
            w0 = datetime.datetime.fromtimestamp(osp.getmtime(tr), datetime.timezone.utc)
            if t0 < w0 <= at:
                t0 = w0
        return t0

    def named(r):
        t = str(r.get('task') or '')
        return re.sub('^' + re.escape(tag), '', t, flags=re.I) if tag else t

    ends = {}   # a task named only by failed calls of an agent with no board row (a hand call with a made-up id) has no clock
    for r in crow:
        ends.setdefault(named(r), []).append(None if r.get('event') == 'start' else str(r.get('rc') or 0) != '0' and str(r.get('agent') or '') not in on_board)
    bogus = {t for t, v in ends.items() if t and t not in by_item and v.count(True) * 2 == len(v) and False not in v and not osp.isfile(paths.task_file(t))}
    for r in crow:
        t = named(r)
        if t in bogus:   # dropped: never credited to the agent's earlier task
            continue
        if t and (t == str(r.get('run') or '') or t in is_run):
            t = ''
        if not t and r.get('agent'):
            t = str(last.get(str(r['agent']), ''))
        if not t:
            continue
        if r.get('agent'):
            last[str(r['agent'])] = t
        by.setdefault(t, []).append(r)
    out = []
    open_max, quiet_s = util.fparam('budget.openPhaseMinutes'), util.fparam('budget.quietHours') * 3600
    for t, rs in by.items():
        start = util.parse_at(rs[0]['at'])
        ts = jsonio.read_state(paths.task_file(t)) or {}
        tr = ts.get('track') or {}
        ids = [str(x) for x in [t] + list(ts.get('itemIds') or []) if x]
        done_at = None
        if tr.get('done'):
            done_at = util.parse_at(tr.get('doneAt')) or util.parse_at(rs[-1]['at'])
        elif tr.get('mergedSeenAt'):
            done_at = util.parse_at(tr['mergedSeenAt'])
        if done_at and (done_at < start or done_at > at):
            done_at = None
        end = done_at or at
        opn, spent, mr_at, spans = {}, {}, None, []
        for r in rs:
            p, ra = str(r['phase']), util.parse_at(r['at'])
            if r.get('event') == 'start':
                opn[p] = ra
            elif p in opn:
                spent[p] = spent.get(p, 0.0) + (ra - opn[p]).total_seconds() / 60
                spans.append((opn.pop(p), ra))
            if p == 'mr' and r.get('event') == 'end' and str(r.get('rc')) == '0' and not mr_at:
                mr_at = ra
        for p in list(opn):
            if (end - opn[p]).total_seconds() / 60 > open_max:
                del opn[p]
                continue
            spent[p] = spent.get(p, 0.0) + max(0.0, (end - opn[p]).total_seconds() / 60)
            spans.append((opn[p], end))
        ags = list(dict.fromkeys(str(r['agent']) for r in rs if r.get('agent')))
        mine, seen = [], set()
        for b in [b for i in ids for b in by_item.get(i, [])] + [b for a in ags for b in by_agent.get(a, [])]:
            if id(b) not in seen:
                seen.add(id(b))
                mine.append(b)
        live = lambda b: b.get('status') != 'left' and _holder_alive(b) is not False and (at - last_sign(b)).total_seconds() / 60 < alive_min
        alive = [b for b in mine if live(b)]
        alive_ids = {id(b) for b in alive}
        for b in mine:
            e = at if id(b) in alive_ids else (util.parse_at(b['beat']) if b.get('status') == 'left' else last_sign(b))
            spans.append((util.parse_at(b['joined']), e))
        last_at, lp = util.parse_at(rs[-1]['at']), str(rs[-1]['phase'])
        now_p = max(opn, key=lambda k: opn[k]) if opn else NEXT.get(lp, '')
        now_p = now_p or lp
        ls = [r for r in rs if r.get('event') == 'start' and str(r['phase']) == now_p]
        now_at = opn[now_p] if now_p in opn else (util.parse_at(ls[-1]['at']) if now_p == lp and ls else last_at)
        j0 = min((util.parse_at(b['joined']) for b in alive), default=None)
        if j0 and j0 > now_at and now_p not in opn:
            now_at = j0
        own_b = max(mine, key=lambda b: util.parse_at(b['beat'])) if mine else {}
        ag1 = next((str(r['agent']) for r in reversed(rs) if r.get('agent')), '')
        other = by_other.get(ag1, [])   # the latest agent's rows under other item names: a left / dead one closes this clock; an earlier agent's never does
        quiet = quiet_s if opn or any(map(live, other)) else alive_min * 60   # no live board row: its clock rows are its only sign; an open phase (a long build) or a live row under other items keeps budget.quietHours
        stopped = (not done_at) and ((not alive) if mine else (at - last_at).total_seconds() >= quiet or (bool(other) and not any(map(live, other))))
        rn1 = next((str(r['run']) for r in reversed(rs) if r.get('run')), '')
        out.append({'task': t, 'agent': ag1 or str(own_b.get('agent') or ''), 'run': rn1 or str(own_b.get('run') or ''), 'start': start,
                    'min': round(span_minutes(spans, start, end), 1), 'done': bool(done_at), 'doneAt': done_at, 'mrAt': mr_at, 'mrs': bool(tr.get('mrs')),
                    'mrMin': round(span_minutes(spans, start, mr_at), 1) if mr_at else None, 'now': now_p, 'hold': str(tr.get('holdPromotion') or ''),
                    'nowMin': round(max(0.0, (end - now_at).total_seconds() / 60), 1), 'open': list(opn), 'spent': spent,
                    'stopped': stopped, 'idle': stopped})
    return out


# ---- flags: one ACT per stuck task over budget, its blocker phase and the coordinator's move; one WATCH line for the rest
def step_limits(floor, rows=None, at=None):
    """{step: minutes from which it counts as stuck}: twice the time 9 of 10 of its stays took in the last 7 days, at least floor, at most 4 x floor
    (merge: some stay open for days); a step with under 20 stays has no row = floor."""
    at = at or util.now()
    rows = list(log.read_log(['clock'], at - datetime.timedelta(days=7))) if rows is None else rows
    last, stays = {}, {}
    for r in sorted((r for r in rows if r.get('task') and r.get('phase') and util.parse_at(r.get('at'))), key=lambda r: util.parse_at(r['at'])):
        p, t, ra = str(r['phase']), str(r['task']), util.parse_at(r['at'])
        p = p if r.get('event') == 'start' else NEXT.get(p, p)
        was, since = last.get(t, (None, None))
        if was != p:
            if was:
                stays.setdefault(was, []).append((ra - since).total_seconds() / 60)
            last[t] = (p, ra)
    return {p: min(max(floor, 2 * sorted(v)[int(len(v) * .9)]), 4 * floor) for p, v in stays.items() if len(v) >= 20}


def clock_move(c, pending):
    """Return task clock wait/move timing delta `{wait, move}`."""
    dec = next((d for d in pending or [] if d and (str(d.get('task') or '') == c['task'] or (c['agent'] and str(d.get('agent') or '') == c['agent']))), None)
    if dec:
        return {'wait': f"decision {dec.get('id')}", 'move': f"Answer decision {dec.get('id')} now (bossy.py decide list -Ask); the item's agent goes on with the rest meanwhile"}
    who = c['agent'] or 'its agent'
    from bossy.lib import board
    to = board.send_to(c['agent']) if c['agent'] else f'SendMessage {who}'
    n = c['now']
    if n in ('investigate', 'code'):
        return {'wait': 'agent', 'move': f'{to}: time-box over: act on what you know (the smallest change that meets the goals), commit, the minimum proof the gates need'}
    go_on = f'{to}: do every step that does not need this result while it waits (other items, docs, MR text, tracker, review fixes)'
    if n == 'build':
        return {'wait': 'build gate', 'move': f'{go_on}; gate queue or a slow build (supervise RAM / gate lines): free the largest idle holder; never a rebuild loop (review fixes batched)'}
    if n == 'lane':
        return {'wait': 'lane deploy', 'move': f'envy.py status -Env <env> (a hung train: kitty kind env); {who} runs unit tests and precheck meanwhile (envy step 2)'}
    if n in ('local', 'precheck'):
        return {'wait': 'local checks', 'move': f'{go_on}; one proof per goal, no repeated runs; a flaky check reruns alone once'}
    if n in ('mr', 'review', 'ci'):
        return {'wait': 'review + CI', 'move': 'Review and CI run together (buildy Review): crafty.py pipes -Mrs <its MRs>; a dead review step: redo it (bossy.py report -Run <run>)'}
    if n == 'merge' and c.get('hold'):
        return {'wait': 'hold', 'move': f"HELD: {c['hold']}: clear it or say what it waits for (bossy.py track show -Task {c['task']})"}
    if n == 'merge':
        return {'wait': 'merge', 'move': f"merge-when-green armed: CI still running or a producer unmerged (bossy.py track show -Task {c['task']})"}
    return {'wait': str(n), 'move': f"Read {who}'s transcript tail; unblock that phase"}


def supervise_flags_task_clock(auto_fix=False, pending=None, at=None, clock=None, sw=None, limits=None):
    """Supervise hook: raise budget/stall flags from the task clock: over budget and its step stuck = ACT, over budget only = one line for all; none for the agents the usage limit stopped at once (one flag names them)."""
    from bossy.lib.supervise_flags import cut_together
    lim = {re.sub(r' \([^)]*\)$', '', str(r.get('name'))) for r in cut_together(getattr(sw, 'rows', None))}
    cap_t, cap_m, cap_i = util.fparam('budget.taskMinutes'), util.fparam('budget.taskMrMinutes'), util.fparam('budget.investigateMinutes')
    cs = sorted((c for c in (clock if clock is not None else task_clock(at)) if not c['done'] and not c['idle']), key=lambda c: -c['min'])
    grace, slow = util.fparam('budget.mergeGraceMinutes'), []
    for c in cs:
        if c['agent'] and c['agent'] in lim or c['now'] == 'merge' and c['nowMin'] < grace:
            continue   # merge: merged, its tracker task not registered yet
        tid = f"task_{c['task']}" if re.fullmatch(r'\d+', str(c['task'])) else c['task']
        over = (f"not merged at {int(c['min'])} min (budget {_n(cap_t)})" if cap_t > 0 and c['min'] >= cap_t else
                f"no MR at {int(c['min'])} min (budget {_n(cap_m)})" if cap_m > 0 and c['min'] >= cap_m and not (c['mrAt'] or c.get('mrs')) else '')
        mv = clock_move(c, pending)
        ph = f"{c['now']} {int(c['nowMin'])} min, waits on {mv['wait']}"
        gate = {'agent': c['agent'], 'run': c['run']} if c['agent'] else {'task': c['task']}
        if over and limits is None:
            limits = step_limits(cap_t or cap_m, at=at)
        loop = not (c['mrAt'] or c.get('mrs')) and c['min'] >= 4 * (cap_t or cap_m)   # no MR after 4 x the target: going round in short steps is stuck too
        if over and (loop or c['nowMin'] >= limits.get(c['now'], cap_t or cap_m)):
            yield {'level': 'ACT', 'what': f"TASK CLOCK {tid}: {over}; now {ph} ({c['agent']})", 'kind': 'TASK CLOCK', 'who': f"{c['agent']} ({c['run']}), task {c['task']}",
                   'age': f"{int(c['min'])} min", 'problem': f'{over}; {ph}', 'action': mv['move'], 'gate': gate}
        elif cap_i > 0 and c['now'] == 'investigate' and c['nowMin'] >= cap_i:
            yield {'level': 'WATCH', 'what': f"TASK CLOCK {tid}: investigating {int(c['nowMin'])} min (time-box {_n(cap_i)}) ({c['agent']})", 'kind': 'TASK CLOCK',
                   'who': f"{c['agent']}, task {c['task']}", 'age': f"{int(c['min'])} min", 'problem': 'investigate past its time-box', 'action': mv['move'], 'gate': gate}
        elif over:
            slow.append(f"{tid} {int(c['min'])} min ({c['now']} {int(c['nowMin'])})")
    if slow:   # longest first: what it is on now is not stuck
        yield {'level': 'WATCH', 'what': f"TASK CLOCK over target, no step stuck: {len(slow)} task(s): {', '.join(slow[:5])}{f', +{len(slow) - 5} more' if len(slow) > 5 else ''}",
               'kind': 'TASK CLOCK', 'who': 'tasks over target', 'problem': f'{len(slow)} task(s) over target, their steps in their usual time', 'action': 'nothing: a stuck step rings by itself'}


_n = fmt.ps_num   # a number, 90 not 90.0


# ---- page: the clock on each task row of Delivery (dash_page: format_delivery_html passes its escape + bar helpers)
TONE = {'investigate': '--slate', 'code': '--sage', 'build': '--k3', 'lane': '--plum', 'local': '--k2', 'precheck': '--k4', 'mr': '--watch', 'ci': '--watch',
        'merge': '--sage2', 'decision': '--act'}


def format_cell(c, bar, budget=None, e=html.escape):
    """Render a task clock cell showing elapsed bar vs budget, current phase, MR timestamp, and labeled phase strip."""
    budget = util.fparam('budget.taskMinutes') if budget is None else float(budget)
    tot = max(0.1, sum(float(v) for v in c['spent'].values()))
    seg = ''.join(f"<i title='{e(f'{p} {round(m, 1)} min')}' style='display:inline-block;border-radius:0;width:{round(100 * m / tot, 1)}%;background:var({TONE.get(p, '--mt')})'></i>"
                  for p, m in ((p, float(m)) for p, m in c['spent'].items()) if m > 0)
    lab = ' · '.join(f'{p} {round(float(m))}' for p, m in c['spent'].items() if float(m) > 0)
    state = 'done' if c['done'] else 'stopped (no agent)' if c['stopped'] else f"now {c['now']} {int(c['nowMin'])} min"
    tone = 'mt' if c['stopped'] else ''
    who = f" ({c['agent']})" if c['agent'] else ''
    mr = f" · MR at {int(c['mrMin'])} min" if c['mrMin'] is not None else ''
    return (f"<span class=tck title='{e(f'task clock: time with a live agent{who}')}'>{bar(float(c['min']), budget, f'{int(c['min'])} of {int(budget)} min', tone)}"
            f"<span class=m>{e(state)}{mr}</span><span class=bar style='white-space:nowrap;font-size:0'>{seg}</span><span class=bl>{e(lab)}</span></span>")


def clock_line(clock, budget=None):
    """Render the Delivery group summary clock fragment."""
    budget = util.fparam('budget.taskMinutes') if budget is None else float(budget)
    cs = [c for c in clock or [] if c]
    if not cs:
        return ''
    lv = [c for c in cs if not c['done'] and not c['stopped']]
    ov = sum(1 for c in lv if budget > 0 and c['min'] >= budget)
    sp = sum(1 for c in cs if c['stopped'])
    return f"task clock: {len(lv)} live" + (f" ({ov} over {int(budget)} min)" if ov else '') + (f" · {sp} stopped (no agent)" if sp else '')
