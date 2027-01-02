"""Supervise flags: the resource flags and report rows of the supervise sweep: stuck runs, QA questions and left-out tasks,
flag ages, guard denials and wasted trips, pauses, the gate queue, supervise_guard_resources (gate, phones, slots, envs, seats,
browsers, RAM, worktree pool, reclaims), kit to-do, prior-run and untracked-MR flags.
Moved from supervise_resources.py (re-exported there); hooks take auto_fix, sw (bossy.lib.supervise.Sweep), board.
Usage: imported by supervise_resources (_MOVED) through bossy.lib.hooks; no CLI of its own. Exit codes: none (library).

Sections: L23-919 supervise"""
import contextlib, datetime, glob, json, os, re, sys, time
import os.path as osp

from _kit import config, gate, jsonio, leases, log, params, paths, proc
from _kit.clock import stored
from _kit.clock import parse as _dt
from _kit.locks import locked
from bossy.lib import util
from bossy.lib.supervise_resources import (
    UTC, _browser_sweep, _has_playwright, _hm, _json_files, _ledger_entries, _left, _mem, _min, _now, _p, _update_lease, _within,
    build_failures, builds_over, cache_flush, flag, gate_ledger, kit_cmd, land_line, local_env_status, lock_state,
    resource_rows, run_cmd, send_builds_rule, sweep_procs)
from bossy.lib.release_cleanup import release_agent, tab_held


# ---- supervise: resource flags and report rows
def browser_run(cmd):
    """(sessions folder, run) of a kit browser: a run that set CLAUDE_RUNTIME to its folder below work/ keeps its tab files there; else the shared folder, ''."""
    rt = paths.kit_path('runtime')
    rel = lambda name: osp.relpath(paths.kit_path(name), rt)
    m = re.search(re.escape(paths.kit_path('work') + os.sep) + r'((?:[^\\/":]+[\\/])+)' + re.escape(rel('chrome-profiles')), cmd or '')
    return (osp.join(paths.kit_path('work'), m[1], rel('sessions')), m[1]) if m else (paths.kit_path('sessions'), '')


def run_browser_idle(tab_file, run, created, now):
    """Since when nobody uses a browser of a run with its own folder; None: a tab file that cannot be read, or an agent of the run on the board (live tab holders: tab_held)."""
    tabs, names = jsonio.read_json(tab_file), [x for x in re.split(r'[\\/]', run) if x]
    if osp.exists(tab_file) and not isinstance(tabs, dict):
        return None
    if any(e.get('status') != 'left' and (e.get('run') in names or e.get('agent') in names) and _min(now, _dt(e.get('beat'))) < _p('idle.beatMinutes') for e in _json_files(paths.kit_path('board'))):
        return None
    used = datetime.datetime.fromtimestamp(osp.getmtime(tab_file), UTC) if osp.exists(tab_file) else None
    return max((x for x in (created, used) if x), default=None)


def run_live(d, records):
    """Return True if a run holder is alive or its folder received a .jsonl write within supervise.stuckMinutes."""
    if any(r and util.holder_alive(r) is True for r in records or []):
        return True
    q = time.time() - 60 * _p('supervise.stuckMinutes')
    return bool(d) and any(osp.getmtime(f) > q for f in glob.glob(osp.join(glob.escape(str(d)), '*.jsonl')))


HUNG_MIN = 5   # param-ok: a SQL, file or web call answers in seconds
MAY_WAIT = re.compile(r'Bash|PowerShell|Agent|Task\w*|Workflow|Monitor|AskUserQuestion|ExitPlanMode')   # these run or wait as long as their work takes


def hung_flags(rows, now):
    """([one ACT per server or tool whose calls have no answer], the rows it names): a call without a time limit stops its agent for good."""
    by, held = {}, []
    for r in rows or []:
        if r.get('state') not in ('ACTIVE', 'STUCK') or r.get('left'):   # WAITING: also what the owner stopped
            continue
        for tool, at in r.get('calls') or []:
            m = _min(now, _dt(at)) if at else 0
            if m >= HUNG_MIN and not MAY_WAIT.fullmatch(tool):
                srv = re.match(r'mcp__(.+?)__(.+)', tool)
                by.setdefault(srv[1] if srv else tool, []).append((int(m), f"{r.get('name')} ({srv[2] if srv else tool}, {int(m)} min)"))
                held.append(r)
    return [flag('ACT', f'HUNG CALL {s}: no answer for {max(m for m, _ in xs)} min', f"Waiting on it: {', '.join(dict.fromkeys(n for _, n in xs))}. Reconnect the server first (/mcp). TaskStop an agent only when its call "
                 'is open over 60 min (most end by themselves at 30 to 35, one answered at 52), then bossy.py start -List.', kind='HUNG CALL', who=s, problem=f'no answer to {len(xs)} call(s)') for s, xs in by.items()], held


def cut_together(rows, within=15):   # param-ok: at the usage limit all agents end within some minutes
    """The rows a usage limit (or a dead API) stopped at once: the transcript ends on an API error, another one's too within minutes. An ACTIVE one
    too: it has stopped, only not yet for long enough to be STUCK."""
    cut = [(r, _dt(r['last'])) for r in rows or [] if r.get('cut') and r.get('state') in ('ACTIVE', 'STUCK') and not r.get('left') and r.get('last')]
    return [r for r, at in cut if any(o is not r and abs(_min(at, b)) <= within for o, b in cut)]


def stuck_flags(rows, now, stuck_min):
    """Collect HUNG CALL flags (hung_flags), one USAGE LIMIT flag (cut_together), then STUCK flags (agents and steps) of the rest:
    WATCH at threshold, ACT from 3x the threshold."""
    big = sys.maxsize
    lim = cut_together(rows)
    if lim:
        m = max(int(_min(now, _dt(r['last']))) for r in lim)
        yield flag('ACT' if m >= 3 * stuck_min else 'WATCH', f'USAGE LIMIT stopped {len(lim)} agents at once, {m} min ago',
                   f"They end on an API error, none hangs: {', '.join(str(r.get('name')) for r in lim)}. Read the last line of one transcript. A usage limit: once it is reset, bossy.py start -List, then start them again. "
                   'Another API error: start them again now.',
                   kind='USAGE LIMIT', who=f'{len(lim)} agents', age=f'{m} min', problem='stopped together by an API error, most likely the usage limit')
    hung, held = hung_flags([r for r in rows or [] if r not in lim], now)
    held = held + lim
    yield from hung
    for r in rows or []:
        if r.get('state') != 'STUCK' or r.get('left') or r in held:
            continue
        m = int(_min(now, _dt(r.get('last')))) if r.get('last') else big
        age = f'{m} min' if m < big else None
        nxt = re.sub(r'^.*; ', '', str(r.get('next') or ''))
        yield flag('ACT' if m >= 3 * stuck_min else 'WATCH', f"STUCK {r.get('name')} ({r.get('task')}): no progress for {age or 'its whole run'}, nothing it waits on",
                   f'Read its transcript tail; resume it with RESUME_BRIEF or {nxt}.', kind='STUCK', who=f"{r.get('name')} ({r.get('task')})", age=age, run=r.get('run'), session=r.get('session'), gate={'run': r.get('run'), **({'agent': r.get('name')} if r.get('session') else {})},
                   problem=f"no progress{' for its whole run' if m == big else ''}, nothing it waits on")


def qa_run_held(run):
    """A QA run with a live holder: a board row (not left / crashed) or a launch record naming it whose holder process lives."""
    leaf = lambda p: re.split(r'[\\/]', str(p or '').rstrip('\\/'))[-1]
    for b in _json_files(paths.kit_path('board')):
        if b and b.get('status') not in ('left', 'crashed') and run in (str(b.get('run') or ''), leaf(b.get('runDir'))) and util.holder_alive(b) is not False:
            return True
    for lr in _json_files(paths.kit_path('launches')):
        if lr and not (lr.get('done') or lr.get('completed')) and leaf(lr.get('runDir')) == run and util.holder_alive(lr) is True:
            return True
    return False


def qa_question_flags(now=None, held=None):
    """Yield WATCH flags for unanswered tester questions in <qa-runs>/<run>/lead-notes.md older than
    qa.questionWatchMinutes on runs with a live holder."""
    now = _dt(now) or util.now()   # the sweep passes a naive local time: aware, like the file times
    held = held or qa_run_held
    seen = {}
    after, win = _p('qa.questionWatchMinutes'), _p('supervise.windowHours')
    root = paths.kit_path('qa-runs')
    for nf in sorted(glob.glob(osp.join(glob.escape(root), 'lead-notes.md')) + glob.glob(osp.join(glob.escape(root), '*', 'lead-notes.md'))):
        mt = datetime.datetime.fromtimestamp(osp.getmtime(nf)).astimezone()
        if (now - mt).total_seconds() > win * 3600:
            continue
        ls = []
        for line in (jsonio.read_text(nf) or '').splitlines():
            m = re.match(r'^- (\d\d):(\d\d) (\S+?): (.+)$', line)
            if m:
                ls.append({'t': mt.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(hours=int(m[1]), minutes=int(m[2])), 'c': m[3], 'x': m[4].strip()})
        for i, q in enumerate(ls):
            if not q['x'].endswith('?') or any(x['c'] == q['c'] for x in ls[i + 1:]):
                continue
            age = (now - q['t']).total_seconds() / 60
            if age < 0:
                age += 1440   # a line from before midnight
            if age < after:
                continue
            d = osp.dirname(nf).replace('\\', '/')
            run = osp.basename(d)
            if run not in seen:
                seen[run] = bool(held(run))
            if not seen[run]:   # no live holder: nobody can answer it; dropped
                continue
            yield flag('WATCH', f"QA QUESTION · {run} {q['c']}: {q['x']}", f"Answer it: pokey.py lead-notes add -RunDir {d} -Code {q['c']} -Text '<answer>'",
                       kind='QA QUESTION', who=f"{run} {q['c']}", age=f'{int(age)} min', problem=q['x'])


def left_out_link(tid):
    """AF-LEFTOUT: a 'no MRs' left-out task whose MRs the host names (title or branch) -> bossy.py track add; once a day per task
    (<cache>/left-out-links.json). Returns the MRs linked ([] none)."""
    f = osp.join(paths.kit_path('cache', create=True), 'left-out-links.json')
    seen = jsonio.read_json(f)
    seen = seen if isinstance(seen, dict) else {}
    now = time.time()
    if now - float(seen.get(tid) or 0) < 86400:
        return []
    seen = {k: v for k, v in seen.items() if now - float(v or 0) < 86400}
    mark = lambda at: jsonio.write_atomic(f, json.dumps(seen | {tid: at}))
    mark(now - 82800)   # no answer yet (a host error raises): asked again in an hour
    from bossy.lib import track
    mrs = track.find_task_mrs(tid)
    if mrs is None:
        return []
    if not mrs:
        mark(now)
        return []
    r = run_cmd('orch', ['track', 'add', '-Task', tid, '-Mrs', ','.join(mrs)], timeout=120)   # param-ok: hang bound
    if r.code:
        return []
    mark(now)
    return mrs


def still_in_test(tid, now, every_h, room, views=None):
    """False when the live tracker says the task left inTest (a tester closed it there: the kit never saw the write); its inTestAt
    is dropped. One answer per task per every_h hours (inTestSeen) within room(); unreachable or unknown status: True (flag stays).
    A parent's one view answers all its subtasks still in test (views: this call's parents; 12-23: 33 views, 50 s in one beat)."""
    ix = jsonio.read_state(jsonio.task_file(tid)) or {}
    seen = _dt(ix.get('inTestSeen'))
    if (seen and (now - seen).total_seconds() < every_h * 3600) or room() <= 0:
        return True
    from _kit import tracker
    role = lambda st, t: str(tracker.hook('tracker_status_key')(st, str(t.get('list') or '')) or '') if st else ''   # the list's own status names
    answered = lambda: jsonio.update_task_index(tid, lambda y: y.__setitem__('inTestSeen', paths.kit_stamp()))   # ask again in an hour
    views, par = {} if views is None else views, str(ix.get('parent') or '').strip('-')
    try:
        if par and par not in views:
            views[par] = {}   # a failed view is not tried again for the next subtask
            with contextlib.suppress(Exception):
                views[par] = tracker.get_task(par, fresh=True) or {}
        p = views.get(par) or {}
        if role(next((str(s.get('status') or '') for s in p.get('subtasks') or [] if str(s.get('id')) == tid), ''), p) == 'inTest':
            answered()
            return True
        if par and room() <= 0:   # the parent's view was the beat's last call
            return True
        t = tracker.get_task(tid, fresh=True) or {}   # its own view decides that it left
        st = str(t.get('status') or '')
        k = role(st, t)
        if k == 'inTest' or k not in tracker.statuses():
            if st:
                answered()
            return True
        jsonio.update_task_index(tid, lambda y: (y.pop('inTestAt', None), y.pop('inTestSeen', None)))
    except Exception:
        return True
    return False


LEFT_CALLS = 12   # adapter verbs one beat spends on the left-out and in-test looks; a skipped one keeps its flag


def qa_left_out_flags(now=None, cleared=None, room=None, link=None, held=None):
    """Flag LEFT-OUT tasks with a fix route until covered by a newer run or cleared on the live tracker (rate-limited by
    room() / supervise.apiCallsPerBeat), and flag IN TEST UNTESTED past qa.untestedHours (not: an item of a live run, or one the
    tracker no longer has in test). link (the server's sweep: left_out_link) links a 'no MRs' task's MRs instead of flagging it."""
    now = _dt(now) or util.now()
    from pokey.lib import prepare
    memo_f = osp.join(paths.kit_path('cache', create=True), 'left-out-seen.json') if cleared is None else ''   # live views only
    memo = (jsonio.read_json(memo_f) if memo_f else None) or {}
    cleared = cleared or prepare.left_out_cleared
    from crafty.lib import process_gates
    ask = room or process_gates.api_room
    start = ask()
    room = lambda: ask() if start - ask() < LEFT_CALLS else 0   # their hour ends together: the rest wait for the next beats (12-28: 35 of 78 in one)
    last = {}
    runs, run_ids, live_seen = [], [], {}
    held = held or qa_run_held
    live_run = lambda rn: live_seen.setdefault(rn, bool(held(rn)))   # one board read per run
    for rf in process_gates.qa_run_files('run.json', 3):
        r = jsonio.read_json(rf)
        if isinstance(r, dict) and r.get('started'):
            r['kitRunName'] = osp.basename(osp.dirname(rf))
            runs.append(r)
    runs.sort(key=lambda r: _dt(r['started']) or now)
    for r in runs:
        items = r.get('items') or {}
        items = items if isinstance(items, list) else [items]
        ids = [s.get('id') for it in items for s in (it.get('subtasks') or []) if isinstance(s, dict)] + [it.get('task') for it in items]
        run_ids.append((r['kitRunName'], {str(x) for x in ids if x}))
        for i in (x for x in ids if x):
            last[str(i)] = {'covered': _dt(r['started'])}
        for lo in r.get('left') or []:
            if lo.get('id') and lo.get('fix'):
                last[str(lo['id'])] = {'run': r['kitRunName'], 'reason': str(lo.get('reason') or ''), 'fix': str(lo['fix'])}
    for i in sorted(k for k in last if last[k].get('fix')):
        lo = last[i]
        if memo.get(i) == 'cleared':   # answered cleared: no view until a newer run drops it from last
            last[i] = {}
            continue
        seen = _dt(memo.get(i))
        try:   # a live 'still left out' answer holds an hour: 26 views a beat were the top API caller (heartbeat 12-21)
            if not (seen and 0 <= (now - seen).total_seconds() < 3600) and room() > 0:   # budget spent: the flag stays until a beat with room
                gone = cleared(i, lo['reason'])
                if memo_f:
                    memo[i] = 'cleared' if gone else paths.kit_stamp(t=now)
                    jsonio.write_atomic(memo_f, jsonio.dumps({k: v for k, v in memo.items() if k in last}))
                if gone:
                    last[i] = {}
                    continue
        except Exception:
            pass   # tracker unreachable: keep the flag
        try:
            got = link(i) if link and lo['reason'].startswith('no MRs') and room() > 0 else []
        except Exception:
            got = []   # host unreachable: the flag stays
        if got:
            yield flag('INFO', f"auto-fixed: LEFT-OUT {i} ({lo['run']}): linked {', '.join(got)} (bossy.py track add)", 'Nothing to do; the next /testy covers it.')
            continue
        yield flag('WATCH', f"LEFT-OUT {i} ({lo['run']}): {lo['reason']}", f"{lo['fix']}; then /testy again (bossy E6)", gate={'task': i}, kind='LEFT-OUT', who=f"{i} ({lo['run']})", problem=lo['reason'])
    hrs, views = _p('qa.untestedHours'), {}
    for tf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('tasks')), '*.json'))):
        x = jsonio.read_state(tf) or {}
        if not x.get('inTestAt') or x.get('notMine'):
            continue
        at = _dt(x['inTestAt'])
        if not at:
            continue
        h = (now - at).total_seconds() / 3600
        if h < hrs:
            continue
        b = osp.splitext(osp.basename(tf))[0]
        cov = (last.get(b) or {}).get('covered')
        if cov and cov >= at:
            continue
        if any(b in ids and live_run(rn) for rn, ids in run_ids):
            continue   # an item of a run being tested now
        if not still_in_test(b, now, hrs / 8, room, views):
            continue
        yield flag('WATCH', f'IN TEST UNTESTED {b}: {int(h)} h in test, no QA run since', 'Start /testy for it (ROUTER testy row), or fix its LEFT-OUT line',
                   gate={'task': b}, kind='IN TEST UNTESTED', who=b, age=f'{int(h)} h', problem='no QA run covers it', group='tasks in test with no QA run')


def set_flag_age(flags, state, now):
    """Track how long each ACT / WATCH flag text has been active (restarts if absent > flagGapMinutes)."""
    from bossy.lib import supervise_report
    key = supervise_report.flag_key
    seen = state.get('flagSeen') if isinstance(state.get('flagSeen'), dict) else {}
    keep = {}
    gap, keep_h = _p('supervise.flagGapMinutes'), _p('supervise.flagKeepHours')
    for f in (f for f in flags if f.get('level') in ('ACT', 'WATCH')):
        k = key(str(f.get('what') or ''))
        s = seen.get(k) or {}
        first = stored(_dt(s['first'])) if s.get('first') and s.get('last') and _min(now, _dt(s['last'])) <= gap else stored(now)
        keep[k] = {'first': first, 'last': stored(now)}
        if not str(f.get('age') or '').strip():
            f['age'] = f'{int(max(0.0, _min(now, _dt(first))))} min'
    for k, s in seen.items():
        if k not in keep and isinstance(s, dict) and _dt(s.get('last')) and _min(now, _dt(s['last'])) / 60 < keep_h:
            keep[k] = s
    state['flagSeen'] = keep


def deny_who(d, rows):
    """Return the agent associated with a guard deny event."""
    if str(d.get('agent') or '').strip():
        return str(d['agent'])
    i, sid = str(d.get('agentId') or ''), str(d.get('session') or '')
    hit = [r for r in rows or [] if r.get('tx') and ((i and i in str(r['tx'])) or (sid and osp.splitext(osp.basename(str(r['tx'])))[0] == sid))]
    if hit:
        return str(hit[0].get('name') or '').split(' ')[0]
    return f'session {sid[:8]}' if sid else 'unknown'


def guard_rule(why):
    """A guard line's rule: its last '(base-tool grep', '(script-fault path-missing', '(rule write-place' tag, else its first words (paths, numbers masked)."""
    m = re.findall(r'\((base-tool|script-fault|rule) ([\w.-]+)', str(why or ''))
    head = re.sub(r'\S*[\\/]\S*|\d+', '#', re.sub(r'^kit guard:\s*', '', str(why or '')))
    return (m[-1][1] if m[-1][0] == 'rule' else ' '.join(m[-1])) if m else ' '.join(head.split()[:4])


def wasted_trips(denies, rows, mx=3):
    """Summarize guard denies per agent; denied again = a deny of the same agent and rule within 5 min of its last one (tidy-27: a session's 883 'repeats'
    were other agents and rules; identical calls 3+ times: 42 of 2897 on 12-09, the guard's STOP covers those)."""
    groups = {}
    for d in denies:
        groups.setdefault(deny_who(d, rows), []).append(d)
    out = []
    rule = lambda x: guard_rule(x.get('why'))
    for name, g in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:mx]:
        t = sorted(((_dt(x.get('at')), str(x.get('agentId') or ''), rule(x)) for x in g if _dt(x.get('at'))), key=lambda p: p[0])
        last, again = {}, 0
        for at, who, why in t:
            again += (who, why) in last and (at - last[(who, why)]).total_seconds() <= 300
            last[(who, why)] = at
        out.append(f"{name} {len(g)}{f' ({again} denied again)' if again else ''}")
    return ', '.join(out)


def pause_flags(pauses, active, wf_agents):
    """Flag an open stop whose agents still run: nothing they send goes out, their tokens do."""
    for p in (p for p in pauses or [] if p.get('state') == 'paused'):
        hit = list(dict.fromkeys(a.get('run') for a in active or [] if not a.get('paused') and util.pause_covers(p, str(a.get('run') or ''), str(a.get('agent') or ''))))
        if hit or (p.get('run') == '*' and str(p.get('kind')) != 'kit' and wf_agents):
            who = ', '.join(map(str, hit)) if hit else f'{wf_agents} workflow agent(s)'
            yield flag('ACT', f"{osp.basename(str(p.get('_file') or p.get('file') or ''))} ({p.get('reason')}, since {_hm(p.get('at'))}) is open while agents still run: {who}; their pushes, merges and tracker writes are refused",
                       "TaskStop them. Only the owner's word starts them again: bossy.py start -All (or -Run <run>, -Task <id>).")


def _tree_gb(root, kids, seen):
    g, st = 0.0, [root]
    while st:
        q = st.pop()
        if not q or seen.get(q['pid']):
            continue
        seen[q['pid']] = 1
        g += q.get('ws') or 0
        st.extend(kids.get(q['pid'], []))
    return g / 2 ** 30


def browser_gb(root, kids, seen, holders):
    """A test browser's tree GB; its tab holders share it (a seat each), so qa.seatGB learns the per-holder share."""
    gb = _tree_gb(root, kids, seen)
    if holders and gb:
        params.add_obs('qa.seatGB', gb / holders, 'web')
    return gb


GATE_GO_ON_MIN = 10   # owner 2026-12-08: an agent whose check is queued this long overlaps, never idles


def gate_queue_flags(queue, now):
    """Gate queue -> (longest wait min, flags): the oldest past 30 min ACT (memory-bound); each owner queued 10+ min told to go on with independent steps."""
    oldest = min(queue, key=lambda q: _dt(q.get('since')) or now) if queue else None
    wait = int(_min(now, _dt(oldest.get('since')))) if oldest else 0
    is_agent = lambda o: bool(o) and not str(o).startswith('lane ')   # a lane train (no CLAUDE_AGENT) has no agent to message
    from bossy.lib import board
    go_on = lambda o: f'{board.send_to(o)}: do every step that does not need this check while it waits (other items, docs, MR text, tracker, review fixes)'
    out, told = [], set()
    if wait >= 30:
        told.add(oldest.get('owner'))
        tell = f"; {go_on(oldest.get('owner'))}" if is_agent(oldest.get('owner')) else ''
        out.append(flag('ACT', f"gate: {oldest.get('owner')} {oldest.get('kind')} has waited {wait} min",
                        f"Memory-bound: start no new agents, run bossy.py cleanup, ask the owner to close big apps; fewer agents per wave{tell}."))
    elif len(queue) >= 6:
        out.append(flag('WATCH', f'gate: {len(queue)} builds queued', 'Do not launch more build-heavy agents until the queue drains.'))
    for q in sorted(queue, key=lambda q: _dt(q.get('since')) or now):   # oldest first: each owner's longest wait
        o, since = q.get('owner'), _dt(q.get('since'))
        w = int(_min(now, since)) if since else 0
        if w >= GATE_GO_ON_MIN and o not in told and is_agent(o):
            told.add(o)
            out.append(flag('WATCH', f"gate: {o} {q.get('kind')} queued {w} min", f'{go_on(o)}.'))
    return wait, out


def supervise_guard_resources(auto_fix=False, sw=None):
    """Collect guard resource flags, sweep lines, report rows, and max RAM need."""
    out, rows, grace = [], [], {}
    now = _now(sw)
    state = sw.state if sw is not None else {}
    mem = getattr(sw, 'mem', None) or _mem()
    keep_free = float(getattr(sw, 'keep_free', 0) or gate.keep_free_gb(mem))
    led = gate_ledger()
    queue, builds = _ledger_entries(True), _ledger_entries(False)
    # build gate: holders, queue, repeated failures; a holder in its grace shows its minutes left
    for t in (t for t in builds if t.get('gate')):
        bl = {'agent': t.get('owner'), 'pid': t.get('gate'), 'seen': t.get('seen')}
        keep = _update_lease(bl)
        if str(bl.get('seen')) != str(t.get('seen')):
            t['seen'] = bl['seen']
            jsonio.write_atomic(osp.join(led, f"{t['pid']}.json"), json.dumps({k: v for k, v in t.items() if k != '_file'}, indent=2))
        bp = next((p for p in sweep_procs() if p['pid'] == int(t['pid'])), None)
        st0 = _dt(t.get('started'))
        if not bp or (st0 and bp['created'] and bp['created'] > st0 + datetime.timedelta(seconds=_p('proc.startSlackSec'))):
            continue   # pid reused: not ours
        if keep:
            if bl.get('graceLeft') is not None:
                grace[f"build {osp.basename(str(t.get('dir') or ''))} {t.get('kind')}"] = bl['graceLeft']
            continue
        if auto_fix:
            t['reclaimed'] = f"reclaim: no live holder for {bl.get('graceMin')} min"
            jsonio.write_atomic(osp.join(led, f"{t['pid']}.json"), json.dumps({k: v for k, v in t.items() if k != '_file'}, indent=2))
            proc.kill_tree(int(t['pid']))
            out.append(flag('INFO', f"auto-fixed: stopped build {t.get('kind')} of {t.get('owner')} (pid {t['pid']}): no live holder", 'Nothing to do.'))
        else:
            out.append(flag('ACT', f"build {t.get('kind')} of {t.get('owner')} (pid {t['pid']}) runs with no live holder", "The server's sweep stops it."))
    wait, q_flags = gate_queue_flags(queue, now)
    out.append(f"gate: {len(builds)} running ({', '.join(str(b.get('kind') or '') for b in builds)}), {len(queue)} queued, longest wait {wait} min")
    out.extend(q_flags)
    hist = jsonio.read_json(osp.join(led, 'history.json'), {}) or {}
    b_log = list(log.read_log(['builds'], now - datetime.timedelta(hours=_p('supervise.windowHours'))))
    bph = int(_p('gate.buildsPerHour'))
    from bossy.lib import land_train, orphans, supervise_stats
    by_owner = supervise_stats.builds_by_owner
    ends = lambda a, b: [e for e in b_log if e.get('event') == 'end' and (t := _dt(e.get('at'))) and a <= t < b]
    h_end = now.astimezone().replace(minute=0, second=0, microsecond=0)
    h_key = h_end.strftime('%Y%m%d%H')   # one sample per builder per finished clock hour
    if state.get('buildsObsHour') != h_key:
        state['buildsObsHour'] = h_key
        for bo in by_owner(ends(h_end - datetime.timedelta(hours=1), h_end)):
            params.add_obs('gate.buildsPerHour', bo['n'])
    for bo in builds_over(ends(now - datetime.timedelta(hours=1), now + datetime.timedelta(days=1)), bph):
        sent = None
        if auto_fix:
            try:
                sent = send_builds_rule(bo['name'], bo['n'], bph, now)
            except Exception:
                sent = None
        out.append(flag('WATCH', f"builds: {bo['name']} ran {bo['n']} gated builds ({bo.get('min')} build-min, {bo.get('failed')} failed) in the last hour, over gate.buildsPerHour {bph}",
                        'crafty SKILL.md Rules "Builds": only what the change needs, fixes batched into one rebuild.', kind='BUILDS', who=bo['name'],
                        problem=f"{bo['name']}: {bo['n']} builds in an hour",
                        next=f'Rule {sent} to its inbox (its next gated build and beat print it); still over next hour: stop and brief it' if sent else 'Tell that agent: one rebuild per batch of fixes, named tests only, a flaky test rerun alone'))
    for bfx in build_failures(hist, now, b_log):
        k, who = bfx['key'], bfx['who']
        out.append(flag('WATCH', f"builds '{k}' failed 3 times in a row", 'Repeated failing builds burn memory and turns; a setup-data cause (fixture, seed drift) -> spawn datay kind fixture, else help it or fix its brief.',
                        kind='BUILDS', who=who or k, problem=f'{k} failed 3 times in a row', next="Check that agent's last build log"))
    if auto_fix and _within(sw, 'cache flush'):
        x = cache_flush(wait, mem, now, min(120.0, _left(sw)))
        if x:
            out.append(x)
    # phone leases with no live holder (dead emulators reboot on acquire)
    for lf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('phones')), '*.json'))):
        ls = jsonio.read_json(lf)
        if not isinstance(ls, dict):
            continue
        age = int(_min(now, _dt(ls.get('since'))))
        if ls.get('agent') == 'manual':
            if age >= 240:
                out.append(flag('WATCH', f"phone {ls.get('lane')} booted by hand {int(age / 60)} h ago is still up", 'If you are done with it: phoney.py release -Agent manual'))
            continue
        if ls.get('agent') == '__stopping__':
            continue
        s0 = str(ls.get('seen') or '')
        keep = _update_lease(ls)
        if keep and (not s0 or _min(_dt(ls.get('seen')), _dt(s0)) >= 1):
            from phoney.lib.common import phone_mutex
            save_times(lf, ls, phone_mutex)
        if keep:
            if ls.get('graceLeft') is not None:
                grace[f"phone {ls.get('lane')}"] = ls['graceLeft']
            continue
        if auto_fix and kit_cmd('swarm'):
            r = run_cmd('swarm', ['release', '-Agent', str(ls.get('agent'))])
            if r.code:
                out.append(flag('WATCH', f"phone {ls.get('lane')} of {ls.get('agent')} (no live holder): release failed: {(r.out + ' ' + r.err).strip()[:200]}", f"phoney.py release -Agent {ls.get('agent')}"))
                continue
            out.append(flag('INFO', f"auto-fixed: reclaimed phone {ls.get('lane')} of {ls.get('agent')} (no live holder): {(r.out + ' ' + r.err).strip()}", 'Nothing to do.'))
        else:
            out.append(flag('ACT', f"phone lease {ls.get('lane')} held by {ls.get('agent')}: no live holder", f"phoney.py release -Agent {ls.get('agent')}"))
    # worktree slot leases with no live holder: released (uncommitted work -> a WIP commit, else parked for its branch)
    for lf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('wt-slots')), '*.json'))):
        ls = jsonio.read_json(lf)
        if not isinstance(ls, dict) or not ls.get('slot'):
            continue
        if ls.get('parked'):
            from crafty.lib.wt_pool import wt_dirty
            pp = str(ls.get('path') or '')
            if pp and osp.isdir(pp) and not proc.git(pp, 'status', '--porcelain', timeout=60).code and not wt_dirty(pp):   # nothing left to keep (generated output is in commit.ignore): released
                if auto_fix:
                    said = util.kit_cmd('dev', ['wt', 'release', '-Dir', pp]).out.strip().splitlines()
                    out.append(flag('INFO', f"auto-fixed: parked slot {ls['slot']} has no uncommitted file: wt release: {said[-1] if said else ''}", 'Nothing to do.'))
                else:
                    out.append(flag('ACT', f"slot {ls['slot']} parked with no uncommitted file", f'crafty.py wt release -Dir {pp}'))
                continue
            pa = _dt(ls.get('parkedAt') or ls.get('since'))
            if pa and (now - pa).total_seconds() / 3600 >= _p('pool.parkedWatchHours'):
                out.append(flag('WATCH', f"slot {ls['slot']} parked {int((now - pa).total_seconds() / 3600)} h: {ls.get('parkedWhy')}",
                                f"Its branch's next agent resumes it (crafty.py wt lease -Branch {ls['branch']}); else commit or drop the files in {pp}, then wt release -Dir {pp}" if ls.get('branch')
                                else f"git -C {pp} status names what is left: finish or abort an open merge, cherry-pick or revert, move the files you need out of {pp}, then crafty.py wt release -Dir {pp}"))
            continue
        s0 = str(ls.get('seen') or '')
        keep = _update_lease(ls)
        if keep and str(ls.get('seen') or '') != s0:
            save_times(lf, ls, lambda: locked(osp.join(osp.dirname(lf), f"{osp.basename(str(ls.get('repo') or '').rstrip('/' + chr(92)))}.pool")))
        if keep:
            if ls.get('graceLeft') is not None:
                grace[f"slot {ls['slot']}"] = ls['graceLeft']
            continue
        if auto_fix:
            out.append(flag('INFO', f"auto-fixed: released slot {ls['slot']} of {ls.get('agent')} (no live holder): {orphans.orphan_slot(ls)}", 'Nothing to do.'))
        else:
            out.append(flag('ACT', f"slot {ls['slot']} held by {ls.get('agent')}: no live holder", f"crafty.py wt release -Dir {ls.get('path')}"))
    # env leases: envy status prunes (and logs) holderless ones past the grace, unless the local-env guard ran it
    env_status = getattr(sw, 'env_status', None)
    if auto_fix and env_status is None and _within(sw, 'env leases'):
        env_status = local_env_status()
        if sw is not None:
            sw.env_status = env_status
    # QA seats / claims of gone sessions (a line per session), orphan browser tabs
    seat_dir = paths.kit_path('qa-seats')
    gone = []
    for sub in ('seats', 'claims'):
        for sf in sorted(glob.glob(osp.join(glob.escape(osp.join(seat_dir, sub)), '*.json'))):
            so = jsonio.read_json(sf)
            if isinstance(so, dict) and util.holder_alive(so) is False:
                gone.append({'file': sf, 'holder': str(so.get('holderPid')), 'what': f'{sub}/{osp.splitext(osp.basename(sf))[0]}'})
    by_h = {}
    for g in gone:
        by_h.setdefault(g['holder'], []).append(g)
    for h, g in by_h.items():
        what = f"{len(g)} QA seat/claim file(s) of gone session process {h}: {', '.join(x['what'] for x in g[:3])}{', …' if len(g) > 3 else ''}"
        if auto_fix:
            for x in g:
                try:
                    os.remove(x['file'])
                except OSError:
                    pass
            out.append(flag('INFO', f'auto-fixed: freed {what}', 'Nothing to do.'))
        else:
            out.append(flag('WATCH', what, "The server's sweep frees them."))
    if auto_fix and _within(sw, 'browser tabs') and _has_playwright() and glob.glob(osp.join(glob.escape(paths.kit_path('sessions')), 'tabs-*.json')):
        r = _browser_sweep('', int(_left(sw)))
        if r.code == 0 and re.fullmatch(r'[1-9]\d*', r.out.strip()):
            out.append(flag('INFO', f'auto-fixed: closed {r.out.strip()} orphan browser tab(s) (holder gone or left the board)', 'Nothing to do.'))
    taken = len(glob.glob(osp.join(glob.escape(osp.join(seat_dir, 'seats')), '*.json')))
    sg = util.param('qa.seatGB', None, 'web')
    try:
        seat_gb = max(0.1, float(sg if isinstance(sg, (int, float, str)) and sg != '' else 1))
    except ValueError:
        seat_gb = 1.0   # a malformed setting never breaks the sweep
    fit, room = float(mem.get('AvailGB') or 0) - keep_free, gate.commit_room(mem, keep_free)
    out.append(f"qa seats: {taken} taken of {taken + max(0, int((fit if room is None else min(fit, room)) // seat_gb))}")
    # RAM rows: browsers, phones, builds; one process snapshot, each counted once
    ps = sweep_procs()
    kids, by_id, seen = {}, {}, {}
    for p in ps:
        kids.setdefault(p['ppid'], []).append(p)
        by_id[p['pid']] = p
    ports = jsonio.read_json(paths.kit_path('browser-ports'), {}) or {}
    key_of = {str(v): k for k, v in ports.items()}
    is_b = lambda p: bool(p and re.match(r'^(chrome|msedge|chromium)(\.exe)?$', p['name'], re.I))
    for b in (p for p in ps if is_b(p) and not is_b(by_id.get(p['ppid']))):
        m = re.search(r'--remote-debugging-port=(\d+)', b['cmd'] or '')
        if not m or not key_of.get(m[1]):
            continue
        k = key_of[m[1]]
        sess, run = browser_run(b['cmd'])
        tab_file = osp.join(sess, f"tabs-{k.replace('|', '__')}.json")
        tabs = jsonio.read_json(tab_file)
        tabs = tabs if isinstance(tabs, dict) else {}
        if run:   # no tab sweep looks into its folder
            idle_from = run_browser_idle(tab_file, run, b['created'], now)
        else:
            idle_from = datetime.datetime.fromtimestamp(int(tabs['_idle']) / 1000, UTC) if tabs.get('_idle') and not [n for n in tabs if not n.startswith('_')] else None
        idle_m = _min(now, idle_from) if idle_from else 0
        if auto_fix and idle_from and idle_m >= _p('idle.graceMinutes') and not tab_held(k):
            proc.kill_tree(b['pid'])
            out.append(flag('INFO', f'auto-fixed: closed test browser {k} (no tab holder for {int(idle_m)} min)', 'Nothing to do.'))
            continue
        who = list(dict.fromkeys(v.get('agent') for n, v in tabs.items() if n != '_key' and isinstance(v, dict) and v.get('agent')))
        rows.append({'name': f"browser {'·'.join(x for x in k.split('|') if x)}", 'by': ', '.join(who), 'gb': browser_gb(b, kids, seen, len(who)), 'pid': b['pid']})
    lanes = (jsonio.read_json(osp.join(paths.SKILLS, 'phoney', 'swarm.config.json'), {}) or {}).get('lanes') or []
    for p in (p for p in ps if re.match(r'^emulator', p['name']) and re.search(r'-port\s+(\d+)', p['cmd'] or '')):
        port = re.search(r'-port\s+(\d+)', p['cmd'])[1]
        ln = next((x for x in lanes if str(x.get('port')) == port), None)
        m = re.search(r'-avd\s+"?([^\s"]+)', p['cmd'])
        nm = ln['name'] if ln else (m[1] if m else f'emulator-{port}')
        ls = jsonio.read_json(osp.join(paths.kit_path('phones'), f'{nm}.json'))
        rows.append({'name': f'phone {nm}', 'by': ls.get('agent') if isinstance(ls, dict) else 'no lease', 'gb': _tree_gb(p, kids, seen), 'pid': p['pid']})
    wdir = osp.join(paths.kit_path('phones'), 'wait')
    phones = _json_files(paths.kit_path('phones'))
    for wq in sorted(glob.glob(osp.join(glob.escape(wdir), '*.json'))):
        if (time.time() - osp.getmtime(wq)) / 60 >= _p('supervise.waitFreshMinutes'):
            continue
        w = jsonio.read_json(wq)
        if not isinstance(w, dict):
            continue
        held = next((x for x in phones if x.get('agent') == w.get('agent')), None)
        rows.append({'name': f"phone {held['lane'] if held else (w.get('lane') or 'next lane')}", 'by': f"{w.get('agent')} {'(waiting for RAM)' if held else '(waiting for a lane)'}", 'gb': 0})
    for sl in (s for s in _json_files(paths.kit_path('wt-slots')) if isinstance(s, dict) and s.get('slot')):
        rows.append({'name': f"slot {sl['slot']}", 'by': f"parked: {sl.get('branch')}" if sl.get('parked') else f"{sl.get('agent')} ({sl.get('branch')})", 'gb': 0})
    from crafty.lib import wt_pool
    label = wt_pool.pool_label
    for ev in (e for e in env_status or [] if e.get('env')):
        hs = [x['agent'] for x in ev.get('leases') or [] if x.get('agent')]
        if hs:
            rows.append({'name': f"env {label('env', ev['env'])}", 'by': ', '.join(hs), 'gb': 0})
    for t in (t for t in builds if t.get('kind') != 'emulator'):
        p = by_id.get(int(t['pid']))
        rows.append({'name': f"build {osp.basename(str(t.get('dir') or ''))} {t.get('kind')}", 'by': t.get('owner'), 'gb': max(_tree_gb(p, kids, seen), 0.1) if p else float(t.get('need') or 0), 'pid': int(t['pid'])})
    lks = lock_state()
    if auto_fix:   # a train stopped on the network resumes (land_train.ensure_conductor: boarded, transient stop > 10 min)
        tr = land_train.train_state().get('stopped') or {}
        if land_train.ensure_conductor():
            out.append(flag('INFO', 'auto-fixed: the land train resumed ' + ('after a network stop' if tr.get('transient') else '(no live conductor, branches boarded)'), 'Nothing to do.'))
    if land_line(lks):
        land_train.update_land('sweep')   # saves the grace clock, passes a dead holder's turn on
        lks = lock_state()
    for k, h in (lks.get('held') or {}).items():
        wn = [w for w in lks.get('waiting') or [] if w.get('lock') == k]
        rows.append({'name': f'lock {k}', 'by': f"{h.get('holder')} since {_hm(h.get('at'))}{'; waiting: ' + ', '.join(str(w.get('holder')) for w in wn) if wn else ''}", 'gb': 0})
    for r in rows:
        if r['name'] in grace:
            r['by'] = f"{r['by']} (grace {grace[r['name']]} min)"
        out.append(r)
    for x in log.read_log(['leases'], now):   # the env and tab sweeps above log, not print
        if x.get('event') == 'reclaim' and x.get('kind') in ('env', 'tab'):
            out.append(flag('INFO', f"auto-fixed: reclaimed {x.get('kind')} {x.get('name')} of {x.get('agent')} ({x.get('reason')})", 'Nothing to do.'))
    # idle holders: a leased resource whose holders all went quiet 3x idle.graceMinutes, counted from the first beat that saw none
    quiet_min = 3 * _p('idle.graceMinutes')
    idf = osp.join(paths.kit_path('cache', create=True), 'idle-holders.json')
    id_old, id_new = jsonio.read_json(idf, {}) or {}, {}
    slot_ls = [x for x in _json_files(paths.kit_path('wt-slots')) if isinstance(x, dict)]
    for ir in resource_rows(now - datetime.timedelta(hours=_p('supervise.windowHours'))):
        if ir.get('quiet') is None:
            continue
        store, rn = ir['key'].split('|', 1)
        if store in ('land', 'slot'):   # the lock state, the slot files: a log row its store does not hold is closed, never flagged
            gone_l = land_log_gone(ir, land_line(lks) if store == 'land' else [x for x in slot_ls if str(x.get('slot')) == rn and not x.get('released')])
            why_l = 'not in the land queue' if store == 'land' else 'no slot file holds it'
            if gone_l and auto_fix:
                from _kit import leases
                for a in gone_l:
                    leases.write_lease_log('release', store, rn, {'agent': a}, f'reclaim: {why_l} (log row closed)')
                out.append(flag('INFO', f"auto-fixed: closed {ir['resource']} log rows of {', '.join(gone_l)} ({why_l})", 'Nothing to do.'))
            if len(gone_l) == len(ir['agents']):
                id_new.pop(ir['resource'], None)
                continue
        id_at = _dt(id_old.get(ir['resource'])) or now
        id_new[ir['resource']] = stored(id_at)
        q = int(min(float(ir['quiet']), _min(now, id_at)))
        dp = [a for a in ir['agents'] if re.match(r'^pid-(\d+)$', a) and not proc.pid_alive(int(a[4:]))]
        if auto_fix and ir['key'].startswith('tab|') and dp and len(dp) == len(ir['agents']) and q >= _p('idle.graceMinutes') and _within(sw, 'tab holds'):
            out.append(flag('INFO', f"auto-fixed: released {ir['resource']} of {ir['holder']} (holder process ended): {'; '.join(release_agent(dp, 'reclaim: holder process ended'))}", 'Nothing to do.'))
            id_new.pop(ir['resource'], None)
            continue
        if q >= quiet_min:
            out.append(flag('WATCH', f"{ir['resource']} held by {ir['holder']}: no live holder for {q} min", f"bossy.py release -Agent {str(ir['holder']).split(', ')[0]} -Force frees it"))
    jsonio.write_atomic(idf, json.dumps(id_new, separators=(',', ':')))
    need = max([float(q.get('need') or 0) for q in queue] + [0])
    if need:
        out.append({'ramNeed': need})   # bossy.py names the biggest rows of every adapter
    return out


def supervise_flags_kit_todo(auto_fix=False, sw=None, board=None):
    """Supervise hook: flag open '- [ ]' items in <agents>/kitty/kit-*.md when no kitty is live."""
    td = osp.join(paths.kit_path('agents'), 'kitty')
    board = board if board is not None else (getattr(sw, 'board_active', None) or _json_files(paths.kit_path('board')))
    if not osp.isdir(td):
        return None
    from bossy.lib.supervise_stats import kitty_on
    if kitty_on(board, ''):
        return None
    n = sum(1 for f in glob.glob(osp.join(glob.escape(td), 'kit-*.md')) for line in (jsonio.read_text(f) or '').splitlines() if re.match(r'^\s*[-*] \[ \]', line))
    if n:
        return [flag('ACT', f'kit to-do has {n} open item(s), no kitty live', f'Spawn kitty (kind fix) on {td}\\kit-*.md (bossy K1).')]
    return None


def supervise_flags_prior(auto_fix=False):
    """Raise one WATCH per prior-gate override this beat whose hits hold other work."""
    briefs, out = None, []
    beat = leases.beat_minutes()
    for e in log.read_log(['calls'], util.now() - datetime.timedelta(minutes=float(beat))):
        if e.get('event') != 'prior-override':
            continue
        hits = ''
        if 'matched' in e:
            if briefs is None:
                briefs = []
                for lr in _json_files(paths.kit_path('launches')):
                    a = lr.get('args') or {}
                    if not lr.get('completed') and a.get('brief'):
                        briefs.append(f"{jsonio.read_text(a['brief']) or ''}\n{json.dumps(a, separators=(',', ':'))}")
            other = list(prior_foreign(e, briefs))
            if not other:
                continue
            hits = ': matches ' + ', '.join(f"{h.get('kind')} {h.get('ref')}" for h in other)
        out.append(flag('WATCH', f"prior override: {e.get('what')} {e.get('task')} ({e.get('reason')}){hits}", 'Check it is no duplicate (crafty.py prior -Task <id>); a duplicate: stop it, reuse the existing work'))
    return out


def prior_foreign(entry, briefs):
    """Return foreign prior-gate hits (not owned by the current step) from live launches or sibling subtasks."""
    tag = str(config.conf().tracker_tag or '')   # tracker.branchTag (was a TrackerTag attr no conf has: always '')
    has = lambda t, i: bool(re.search(rf'(?i)(?<![A-Za-z0-9]){re.escape(str(i))}(?![A-Za-z0-9])', str(t or '')))
    parent_of = lambda i: str(((jsonio.read_state(paths.task_file(str(i))) or {}).get('spec') or {}).get('parent') or '')
    p0 = parent_of(entry.get('task')) if entry.get('task') else ''
    matched = [h for h in entry.get('matched') or [] if h]
    own_one = entry.get('task') and has(entry.get('reason'), entry['task']) and len(matched) == 1   # its own task, the only hit
    for h in matched:
        if h.get('tagged') or has(h.get('ref'), f"{tag}{entry.get('task')}") or own_one or has(entry.get('reason'), h.get('ref')):
            continue
        tid = str(h.get('ref')) if h.get('kind') == 'task' else None
        if not tid and tag:
            m = re.search(rf'(?i){re.escape(tag)}([A-Za-z0-9]+)', str(h.get('ref') or ''))
            tid = m[1] if m else None
        sib = tid and p0 and parent_of(tid) == p0
        if tid and any(b and has(b, tid) and (sib or has(b, entry.get('task'))) for b in briefs or []):
            continue
        yield h


_TRACK_NO_MRS = {}


def save_times(lf, ls, lock):
    """The sweep's seen and grace times into a lease file, under its owner's lock: gone since the read, or another holder's now: nothing."""
    times = ('seen', 'graceLeft', 'graceMin', 'released')
    with lock():
        now = jsonio.read_json(lf) if osp.exists(lf) else None
        if isinstance(now, dict) and all(now.get(k) == ls.get(k) for k in ('agent', 'session', 'holderPid', 'since')):
            jsonio.write_atomic(lf, json.dumps({**now, **{k: ls[k] for k in times if k in ls}}, indent=2))


def no_mrs(started, results, label, result, summary, tracking=None):
    """Return True if an ended step has empty MRs stating not done, unless another sibling or open tracked task already has MRs."""
    if result.get('mrs') is None or list(result.get('mrs') or []) or not re.search(r'(?i)not done|no MRs', str(summary or '')):
        return False
    item_of = lambda l: str(l or '').split(':', 1)[-1].split('@')[0]
    item = item_of(label)
    for r in results or []:
        st = next((s for s in started or [] if s.get('agentId') == r.get('agentId')), {})
        if isinstance(r.get('result'), dict) and list(r['result'].get('mrs') or []) and item_of(st.get('label')) == item:
            return False
    if not tracking:
        if 'v' not in _TRACK_NO_MRS:
            _TRACK_NO_MRS['v'] = jsonio.read_tracking()
        tracking = _TRACK_NO_MRS['v']
    repos = [re.split(r'[\\/]', str(w))[-1] for w in result.get('worktrees') or [] if w]
    tids = []
    for x in list(result.get('deferred') or []) + list(result.get('done') or []):
        i = x.get('id') if isinstance(x, dict) else x
        if i and i not in tids:
            tids.append(i)
    for tid in tids:
        rec = (tracking.get('tasks') or {}).get(str(tid))
        for t in rec if isinstance(rec, list) else [rec] if rec else []:   # @($Tracking.tasks[$tid]): one record or a list
            if not isinstance(t, dict) or t.get('done'):
                continue
            for m in t.get('mrs') or []:
                rp = str(m).split('!')[0]
                if not repos or any(x == rp or x.endswith(f'-{rp}') for x in repos):
                    return False
    return True


def land_log_gone(row, line):
    """Agents a row of leases.jsonl names that its store (the land queue, the slot files) does not hold."""
    on = {str(e.get('agent')) for e in line}
    return [a for a in row['agents'] if a not in on]


def untracked_mr_flag(state, now, within=lambda: True, save=lambda um: None):
    """Return ONE WATCH for owner MRs merged in windowHours not tracked by any task (repo host lists cached 2 beats, max 2/beat).
    A repo's record: try = when its last read began (saved before it), at + mrs = its last good read, miss = that try gave no whole answer,
    again = due at once. The oldest try goes first, so whatever hangs is at the back when the next beat begins;
    a cut read gets its place back when it saved a new answer (once per MR at most) or began late in the beat."""
    from _kit import host
    um = state.get('untrackedMrs') if isinstance(state.get('untrackedMrs'), dict) else {}
    if not isinstance(um.get('repos'), dict):
        um = {'user': str(um.get('user') or ''), 'repos': {}}
    if not isinstance(um.get('ci'), dict):
        um['ci'] = {}
    ttl = max(_p('supervise.claimTtlMinutes'), 2 * float(leases.beat_minutes()))
    since = (now.astimezone(UTC) - datetime.timedelta(hours=_p('supervise.windowHours'))).isoformat()
    conf = config.conf()
    names = list(getattr(conf, 'tracker_repos', None) or []) or [r.get('name') for r in config.value('repos', []) or [] if isinstance(r, dict)]
    rec = lambda rp: um['repos'].get(rp) or {}
    tried = lambda rp: _dt(rec(rp).get('try', rec(rp).get('at')))
    due = sorted((rp for rp in names if rp and (rec(rp).get('again') or _min(now, tried(rp)) >= ttl)), key=lambda rp: tried(rp) or datetime.datetime(1970, 1, 2, tzinfo=UTC))[:2]
    if due:
        hu = (state.get('hostUser') or {}).get('v') if (state.get('hostUser') or {}).get('v') and _min(now, _dt(state['hostUser'].get('at'))) / 60 < _p('supervise.hostUserHours') else None
        if not hu:
            try:
                hu = host.host_user()
            except Exception:
                hu = ''
            if hu:
                state['hostUser'] = {'at': stored(now), 'v': hu}
        if hu and hu != um.get('user'):
            um = {'user': hu, 'repos': {}, 'ci': {}}
        tr0 = jsonio.read_tracking()
        um['noUser'] = bool(not hu and host.host_type())   # whose MRs is not known: no repo is checked, none loses its turn
        state['untrackedMrs'] = um
        for rp in (due if hu else []):
            if not within():
                break
            was = um['repos'].get(rp)
            um['repos'][rp] = {**rec(rp), 'try': stored(now), 'miss': True, 'again': True}
            save(um)
            try:
                got = host.invoke('mr.list', {'repo': host.host_project(rp, raw=True), 'state': 'merged', 'author_username': hu, 'updated_after': since, 'per_page': 50})
            except Exception:
                got = None
            if got is None:   # not read (an empty list is a result): its known MRs stay, its next try waits as long as after a read
                del um['repos'][rp]['again']
                continue
            mrs, cut, gain = [], False, False
            for m in (m for m in got if m.get('iid')):
                ck = f"{rp}!{m['iid']}"
                ci = bool(re.match(r'^ci(\(.+?\))?!?:', str(m.get('title') or '')))
                au = (m.get('author') or {}).get('username') if isinstance(m.get('author'), dict) else None
                if not ci and au == hu and host.mr_tracked(rp, m['iid'], tr0):   # a tracked MR never flags: no changes call (~1 s each)
                    ci = um['ci'].get(ck)   # None: not asked; untracked later -> asked next beat
                elif not ci and au == hu:
                    if um['ci'].get(ck) is None:
                        if not within():
                            cut = True
                            break
                        fs = []
                        try:
                            ch = host.invoke('mr.changes', {'repo': host.host_project(rp, raw=True), 'n': m['iid']}) or {}
                            fs = [c.get('new_path') for c in ch.get('changes') or [] if c.get('new_path')]
                        except Exception:
                            pass
                        if fs:
                            gain = True
                            um['ci'][ck] = not [f for f in fs if not re.search(r'(^|/)\.gitlab-ci[^/]*\.ya?ml$|^\.gitlab/ci/|^\.github/workflows/', f)]
                    ci = bool(um['ci'].get(ck))
                mrs.append({'repo': rp, 'iid': str(m['iid']), 'title': str(m.get('title') or ''), 'branch': str(m.get('source_branch') or ''), 'target': str(m.get('target_branch') or ''),
                            'author': au or str(m.get('author') or ''), 'merged_at': str(m.get('merged_at') or ''), 'ciOnly': ci})
            if cut:   # its answers so far stay; read in part is 'not checked'
                if gain or rp != due[0]:
                    um['repos'][rp] = {**(was or {}), 'miss': True}
                break
            um['repos'][rp] = {'try': stored(now), 'at': stored(now), 'mrs': mrs}
            keep = {f"{rp}!{x['iid']}" for x in mrs}
            for ck in [c for c in um['ci'] if c.startswith(f'{rp}!') and c not in keep]:
                del um['ci'][ck]
    allm = [m for r in um['repos'].values() for m in (r.get('mrs') or [])]
    tr = jsonio.read_tracking()
    for m in [m for m in allm if m.get('ciOnly') is None and not host.mr_tracked(m['repo'], m['iid'], tr)]:
        if not um['repos'][m['repo']].get('miss'):   # tracked at list time, not now: its repo is listed again next beat, first; once, a failed try waits its turn
            um['repos'][m['repo']].update({'try': '', 'again': True})
    cut_t = now.astimezone(UTC) - datetime.timedelta(hours=_p('supervise.windowHours'))
    ig = {'tasks': {'ignored': {'mrs': list(((jsonio.read_state(paths.kit_path('mr-ignore')) or {}).get('mrs') or {}).keys())}}}
    known = list((state.get('known') or {}).keys())
    un = [m for m in allm if m and um.get('user') and m.get('author') == um['user'] and m.get('ciOnly') is False and not host.deploy_mr(m['repo'], m['branch'], m['target'])
          and m.get('merged_at') and _dt(m['merged_at']) >= cut_t and f"{m['repo']}!{m['iid']}" not in known
          and not host.mr_tracked(m['repo'], m['iid'], tr) and not host.mr_tracked(m['repo'], m['iid'], ig)]
    if not un:
        return None
    tg = util.task_tag_rx()
    refs = [f"{m['repo']}!{m['iid']}" for m in un]
    adds = []
    for m in un:
        mt = re.search(tg, f"{m['branch']} {m['title']}") if tg else None
        adds.append(f"bossy.py track add -Task {mt.group('id') if mt else '<task>'} -Mrs '{m['repo']}!{m['iid']}'")
    no_task = " (no task yet: crafty.py tracker create -Spec <json> (crafty.py 'task spec'), never free text)" if any('<task>' in a for a in adds) else ''
    listed = '; '.join(f"{m['repo']}!{m['iid']} ({m['title'][:50]})" for m in un)
    return flag('WATCH', f"{len(un)} MR(s) of {um['user']} merged in {_p('supervise.windowHours'):g} h tracked by no task: {listed}",
                f"Link each to its task: {'; '.join(adds)}{no_task}; then track run (no task: supervise -Ack '{len(un)} MR(s) of {um['user']} merged' -Reason '<why>'; not the owner's: track ignore -Mrs <MR> -Reason '<why>').",
                kind='UNTRACKED MR', who=um['user'], problem=f"{', '.join(refs[:5])}{f' +{len(refs) - 5}' if len(refs) > 5 else ''} merged, no task",
                next='track add -Task <id> -Mrs <MR> each (full: report)', refs=refs)


def unread_mrs_flag(state):
    """Return ONE WATCH for the repos whose merged MRs are not checked, never 'no MRs': not read (to the end) at their last try, or not reached yet."""
    from _kit import host
    um = state.get('untrackedMrs') if isinstance(state.get('untrackedMrs'), dict) else {}
    if not host.host_type():   # no git host in the config (any more): nothing to check
        return None
    repos = um.get('repos') or {}
    names = list(getattr(config.conf(), 'tracker_repos', None) or []) or [r.get('name') for r in config.value('repos', []) or [] if isinstance(r, dict)]
    known = state.get('known') or {}   # acked: hidden repo by repo, a new one still shows
    names = [rp for rp in sorted(filter(None, names)) if f'mrs-unread:{rp}' not in known]
    bad = [rp for rp in names if um.get('noUser') or (repos.get(rp) or {}).get('miss')]
    wait = [rp for rp in names if rp not in bad and um.get('user') and rp not in repos]
    un = [f"{rp} (last read {_hm((repos.get(rp) or {}).get('at'), '%m-%d %H:%M') or 'never'})" for rp in bad]
    if not bad and not wait:
        return None
    says = '; '.join([*([f"could not be read: {', '.join(un)}"] if bad else []), *([f"not reached yet: {', '.join(wait)}"] if wait else [])])
    return flag('WATCH', f'untracked-MR watch: not checked, {says}', 'Tried again by itself; it stays: check the git host login and the repo name.' if bad else 'Nothing to do: each is read in one of the next beats.',
                kind='MRS NOT CHECKED', who='git host', problem=says, next='check the host login' if bad else 'nothing, their turn comes', refs=[f'mrs-unread:{rp}' for rp in bad + wait])
