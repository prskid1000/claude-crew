"""Multi-session coordination registry: heartbeat ownership, run locks, task claims, and handoffs.
Usage: from bossy.lib import sessions; health runs hooks 'register_session' and 'sessions_line'.
Exit codes: none (library).
Sections: L12-83 heartbeat · L86-256 sessions · L259-438 claude processes · L441-482 handoffs"""
import os, re, sys
import os.path as osp

from _kit import config, jsonio, locks, log, paths, proc
from bossy.lib import util


# ---- heartbeat: the E1 cron call, an overdue coordinator (health)
def beat_prompt():
    """Return heartbeat prompt text sourced canonically from `_kit.leases` (catching old cron commands)."""
    from _kit import leases
    return leases.beat_prompt()


def _supervise_state():
    return jsonio.read_json(paths.kit_path('supervise-state')) or {}


def beat_arm_line(at=None, arm=False):
    """Build coordinator beat-arm reminder line indicating whether heartbeat cron is already active."""
    at = at or util.now()
    bmin = util.fparam('supervise.heartbeatMinutes', 15)
    hb = beat_holder()
    if hb:
        return f"heartbeat held by live session {hb['name']} (last beat {util.hhmm(hb.get('beat'))}): this session coordinates nothing, so it creates and deletes no heartbeat cron"
    lt = beat_holder(late=True)
    lt_txt = ''
    if lt:
        b = f"no beat since {util.hhmm(lt['beat'])}" if lt.get('beat') else 'no beat yet'
        lt_txt = f"heartbeat held by live session {lt['name']} but {b}: a backup here (delete it when that session beats again): "
    ca = util.parse_at(_supervise_state().get('coordAt'))
    if not lt and not arm and ca and (at - ca).total_seconds() / 60 <= bmin + 2:
        return f"heartbeat present (last beat {util.hhmm(ca)}): no CronCreate; CronList shows 2+ heartbeat crons -> CronDelete all but one"
    return f"{lt_txt}CronList has no heartbeat -> CronCreate cron '*/{int(bmin)} * * * *', recurring: true, durable: true, prompt \"{beat_prompt()}\""


def last_activity(tx, entry, tool=''):
    """Return newest timestamp between agent transcript write and board heartbeat."""
    ts = [util.parse_at(entry.get('beat'))] if entry and entry.get('beat') else []
    if tx and osp.isfile(tx):
        import datetime
        ts.append(datetime.datetime.fromtimestamp(osp.getmtime(tx), datetime.timezone.utc))
    ts = [t for t in ts if t]
    return max(ts) if ts else None


def _mins(x, at=None):
    """Minutes since a stored time; inf when empty or unparsable (an unreadable stamp is never fresh)."""
    t = util.parse_at(x)
    return ((at or util.now()) - t).total_seconds() / 60 if t else float('inf')


def beat_overdue(at=None):
    """Detect overdue coordinator heartbeat while other agents remain live."""
    at = at or util.now()
    s = _supervise_state()
    if not (s.get('report') or {}).get('at'):
        return None
    last = util.parse_at(s.get('coordAt') or s['report']['at'])
    if not last:
        return None
    import datetime
    due = last + datetime.timedelta(minutes=util.fparam('supervise.heartbeatMinutes', 15))
    late = int((at - due).total_seconds() / 60)
    bm, rh = util.fparam('idle.beatMinutes'), util.fparam('board.rowHours')
    live = []
    for b in util.read_json_files(paths.kit_path('board')):
        if b.get('status') in ('left', 'crashed') or _mins(b.get('beat'), at) / 60 >= rh:
            continue
        a = last_activity(str(b.get('transcript') or ''), b, str(b.get('tool') or ''))
        if a and (at - a).total_seconds() / 60 < bm:
            live.append(b)
    if late > 0 and live:
        hb = beat_holder()
        if hb:
            return f"heartbeat held by live session {hb['name']}, {late} min late (its cron waits while it is busy): this session coordinates nothing, so it creates and deletes no heartbeat cron"
        return (f"heartbeat OVERDUE {late} min: last beat {util.hhmm(last)}, next was due {util.hhmm(due)}, {len(live)} agent(s) live: run supervise now; "
                f"{beat_arm_line(arm=True)}")
    return None


# ---- sessions: run owners, routed flags, task claims
_ME = None


def me():
    """Resolve current process holder identity (`KIT_HOLDER_PID` overrides in tests/detached shells)."""
    global _ME
    if _ME is None:
        hp = os.environ.get('KIT_HOLDER_PID')
        _ME = {'holderPid': int(hp), 'holderStart': proc.pid_start(hp)} if hp else proc.holder()
    return _ME


def is_mine(r):
    m = me()
    return not m.get('holderPid') or str((r or {}).get('holderPid') or '') == str(m['holderPid'])


def run_owner(s):
    """Return None if run is owned locally/unowned, else owner session label."""
    recs = [s.get('record')]
    sf = s.get('selfFile')
    if sf and osp.exists(sf):
        recs.append(jsonio.read_json(sf))
    recs.append(s)
    recs = [r for r in recs if r and r.get('holderPid')]
    if any(is_mine(r) for r in recs):
        return None
    o = next((r for r in recs if util.holder_alive(r) is True), None)
    return session_label(o) if o else None


def session_label(o):
    """Look up human display name for session process row o by holderPid."""
    n = next((r.get('name') for r in session_rows() if str(r.get('holderPid')) == str(o.get('holderPid'))), None)
    if n:
        return f"live session {n} (process {o.get('holderPid')})"
    return f"the live session process {o.get('holderPid')}" + (f" ({o['tool']})" if o.get('tool') else '')


def foreign_runs(items):
    """Map foreign live run IDs to their owning session labels from launch records or board rows."""
    f, groups = {}, {}
    for x in items or []:
        if x and x.get('run'):
            groups.setdefault(str(x['run']), []).append(x)
    for run, g in groups.items():
        use = [x for x in g if x.get('leaf')] or g
        ow = [run_owner(x) for x in use]
        if ow and all(ow):
            f[run] = ow[0]
    return f


_TOOK_OVER = set()


def owned_line(s, everyone):
    """Ensure run owned by a live coordinator is relaunched only by it (or warn once under -Everyone)."""
    o = run_owner(s)
    if not o:
        return None
    if not everyone:
        return f"== OWNED: {s.get('leaf')} run {s.get('run')} belongs to {o} (another coordinator): resume or recover it there, or add -Takeover"
    if str(s.get('run')) not in _TOOK_OVER:
        _TOOK_OVER.add(str(s.get('run')))
        log.write_log('leases', 'takeover', {'kind': 'run', 'run': str(s.get('run')), 'owner': o})
        print(f"TAKEOVER: run {s.get('run')} of {o} (logged)")
    return None


def coordinator_beat():
    """Record the current session coordinator's heartbeat timestamp and update the live-session registry."""
    hp = str(me().get('holderPid') or '')
    for e in util.read_json_files(paths.kit_path('board')):
        if e.get('type') == 'coordinator' and e.get('status') != 'left' and e.get('holderPid') and str(e['holderPid']) == hp:
            try:
                util.update_entry(e['_file'], lambda x: {**x, 'beat': paths.kit_stamp()})
            except Exception:
                pass
    register_session(beat=True)


def register_session(hook=None, beat=False):
    """Register-KitSession: one row per session process (SessionStart health, each heartbeat); never raises."""
    try:
        m = me()
        if not m.get('holderPid'):
            return None
        d = paths.kit_path('live-sessions', create=True)
        rows = util.read_json_files(d)
        same = sorted((o for o in rows if str(o.get('holderPid')) == str(m['holderPid']) and proc.pid_alive(o['holderPid'], o.get('holderStart'))),
                      key=lambda o: util.parse_at(o.get('started')) or util.now())
        hook = hook or {}
        # one row per process: only the hook's session_id replaces it; a call without one (a beat, health by hand: CLAUDE_CODE_SESSION_ID
        # can differ from the hook's id) keeps the process's row, so two ids never delete each other's row
        sid = str(hook.get('session_id') or (same[-1]['session'] if same else None) or os.environ.get('CLAUDE_CODE_SESSION_ID') or f"holder{m['holderPid']}")
        for o in rows:
            h = util.holder_alive(o)
            if (o.get('session') != sid and o in same) or h is False or (h is None and not session_fresh(o)):
                for gone in (o['_file'], o['_file'] + '.lock'):
                    try:
                        os.remove(gone)
                    except OSError:
                        pass
        old = next((o for o in rows if o.get('session') == sid), {})
        leaf = re.sub(r'[^\w]+', '-', osp.basename(str(hook.get('cwd') or osp.dirname(paths.KIT_DIR)))).lower()
        name = old.get('name')
        if not name:
            tail = sid[:2] if re.match(r'^[0-9a-f]{8}-', sid) else sid
            n = f'{leaf}-{tail}'
            name = f'{leaf}-{sid[:min(6, len(sid))]}' if any(o.get('name') == n and o.get('session') != sid for o in rows) else n
        row = {'session': sid, 'name': name, 'started': old.get('started') or paths.kit_stamp(), 'seen': paths.kit_stamp(),
               'beat': paths.kit_stamp() if beat else old.get('beat'), 'tool': 'claude' if hook else str(old.get('tool') or ''),
               'cwd': str(hook.get('cwd') or old.get('cwd') or ''), **m}
        f = osp.join(d, re.sub(r'[^\w.-]', '_', sid) + '.json')
        with locks.locked(f):
            jsonio.write_state(f, row)
    except Exception:
        pass
    return None


def session_fresh(s):
    """Return True if a session row without a live PID still falls within board.rowHours freshness."""
    t = next((s.get(k) for k in ('beat', 'seen', 'started') if s.get(k)), None)
    return _mins(t) / 60 < util.fparam('board.rowHours')


_ROWS = None


def session_rows():
    """Return deduplicated live session rows keeping the newest entry per process."""
    global _ROWS
    if _ROWS is None:
        by = {}
        for r in util.read_json_files(paths.kit_path('live-sessions')):
            h = util.holder_alive(r)
            if h or (h is None and session_fresh(r)):
                by.setdefault(str(r.get('holderPid')), []).append(r)
        _ROWS = [sorted(g, key=lambda r: util.parse_at(r.get('seen')) or util.now())[-1] for g in by.values()]
    return _ROWS


_TX_SID = re.compile(r'[\\/]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[\\/]subagents[\\/]|\.jsonl$)', re.I)


def caller_sessions(rows):
    """{board session: the tool session that started it}: its transcript's folder, its join's callerSession, else (a join line cut by a pipe:
    no transcript) the session of the same holder process's rows joined just before and after it when both agree, or the one within 30 min
    (a /resume or /clear switches sessions inside one process)."""
    out, by_h = {}, {}
    for b in [b for b in rows or [] if b and b.get('session')]:
        m = _TX_SID.search(str(b.get('transcript') or ''))
        sid = (m.group(1) if m else '') or str(b.get('callerSession') or '')
        if sid:
            out[str(b['session'])] = sid
            by_h.setdefault((str(b.get('holderPid')), str(b.get('holderStart'))), []).append((util.parse_at(b.get('joined')), sid))
    for b in [b for b in rows or [] if b and b.get('session') and str(b['session']) not in out and b.get('holderPid')]:
        j, known = util.parse_at(b.get('joined')), [x for x in by_h.get((str(b['holderPid']), str(b.get('holderStart'))), []) if x[0]]
        if not j:
            continue
        pre = max((x for x in known if x[0] <= j), key=lambda x: x[0], default=None)
        nxt = min((x for x in known if x[0] > j), key=lambda x: x[0], default=None)
        one = [x for x in (pre, nxt) if x and abs((x[0] - j).total_seconds()) <= 1800]
        if pre and nxt and pre[1] == nxt[1]:
            out[str(b['session'])] = pre[1]
        elif not (pre and nxt) and one:
            out[str(b['session'])] = one[0][1]
    return out


# ---- claude processes: Sessions = the running Claude Code processes of this kit (owner 2026-12-04)
_CLAUDE_CLI = re.compile(r'(?i)[\\/]@anthropic-ai[\\/]claude-code[\\/]')
_DESKTOP = re.compile(r'(?i)--type=|AnthropicClaude|[\\/]WindowsApps[\\/]')   # the desktop app and its helper processes


def is_claude(p):
    """A Claude Code CLI process (os_.sys_procs row): claude(.exe), or node running @anthropic-ai/claude-code."""
    n, cl = str(p.get('Name') or ''), f"{p.get('CommandLine') or ''} {p.get('Path') or ''}"
    if _DESKTOP.search(cl):
        return False
    return bool(re.fullmatch(r'(?i)claude(\.exe)?(\.old\.[\w.]+)?', n) or   # a self-update renames the running exe claude.exe.old.<ts>.<pid>
                (re.fullmatch(r'(?i)node(\.exe)?', n) and _CLAUDE_CLI.search(cl)))


def kit_of(cwd, kit_dir=None):
    """Classify cwd ownership: 'this' for this kit, 'clone' for another kit checkout, or ''."""
    if not cwd:
        return ''
    kd, d = osp.normcase(osp.abspath(kit_dir or paths.KIT_DIR)), osp.abspath(cwd)
    while True:
        for k in (d, osp.join(d, '.claude')):
            if osp.normcase(k) == kd:
                return 'this'
            if osp.isdir(osp.join(k, 'kitlib', 'bossy')) or osp.isfile(osp.join(k, 'skills', 'bossy', 'bossy.py')):   # either layout
                return 'clone'
        up = osp.dirname(d)
        if up == d:
            return ''
        d = up


def _proc_cwd(pid):
    import psutil
    try:
        return psutil.Process(int(pid)).cwd()
    except (psutil.Error, ValueError, OSError):
        return ''


def _cmd_dir(cl):
    """The command line's first absolute directory argument (`--add-dir D:/x`): the cwd when the process hides it."""
    for q, w in re.findall(r'"([^"]+)"|(\S+)', str(cl or '')):
        x = q or w
        if osp.isabs(x) and osp.isdir(x):
            return x
    return ''


def _ts(t):
    """A process start (datetime, naive = local) or an ISO stamp -> epoch seconds."""
    if not t:
        return None
    if isinstance(t, str):
        t = util.parse_at(t)
    return t.timestamp() if t else None


def claude_procs(procs=None, cwd_of=None, kit_dir=None):
    """Running claude processes from one process list (os_.sys_procs rows; default: that scan) -> [{pid, created, cwd, kit, ram}];
    ram = the process tree's working set in GB; cwd: cwd_of(pid) (psutil), else the command line ('' when neither)."""
    from _kit import os_
    procs = os_.sys_procs() if procs is None else procs
    cwd_of = cwd_of or _proc_cwd
    kids = {}
    for p in procs:
        kids.setdefault(p.get('ParentId'), []).append(p)
    out = []
    for p in procs:
        if not is_claude(p):
            continue
        ws, st, seen = 0.0, [p], set()
        while st:
            q = st.pop()
            if q['Id'] in seen:
                continue
            seen.add(q['Id'])
            ws += float(q.get('WorkingSet') or 0)
            st.extend(kids.get(q['Id'], []))
        cwd = cwd_of(p['Id']) or _cmd_dir(p.get('CommandLine'))
        out.append({'pid': p['Id'], 'created': p.get('Created'), 'cwd': cwd, 'kit': kit_of(cwd, kit_dir), 'ram': round(ws / 2 ** 30, 2)})
    return out


def process_sessions(procs=None, cwd_of=None, kit_dir=None):
    """Sessions from the process list: {sessions: the live rows the kit's SessionStart hook registered (owner 2026-12-04: never an
    unregistered process), other: claude processes outside this kit [{pid, created, cwd, ram}]}. A row joins its process by
    holderPid + start time (2 s) for its cwd and ram."""
    cps = claude_procs(procs, cwd_of, kit_dir)
    rows = session_rows()
    joined = set()
    for c in cps:
        cs = _ts(c['created'])
        for r in rows:
            hs = _ts(r.get('holderStart'))
            if str(r.get('holderPid')) == str(c['pid']) and (hs is None or cs is None or abs(hs - cs) < 2):
                joined.add(c['pid'])
                c['row'] = r
    s = sessions_now(rows=True, cps=cps)
    return {'sessions': s, 'other': [{'pid': c['pid'], 'created': _iso(c['created']), 'cwd': c['cwd'], 'ram': c['ram']} for c in cps if not c['kit'] and c['pid'] not in joined]}


def _iso(t):
    return t.isoformat() if hasattr(t, 'isoformat') else (str(t) if t else None)


_SESS = None
_SESS_FULL = False


def sessions(full=False):
    """List active sessions alongside currently owned runs and agents."""
    global _SESS, _SESS_FULL
    if _SESS is None or (full and not _SESS_FULL):
        _SESS_FULL = full or len(session_rows()) >= 2
        _SESS = sessions_now(rows=_SESS_FULL)
    return _SESS


def sessions_now(rows=False, cps=None):
    """cps (process_sessions): adds each row's cwd, ram and registered."""
    bm, rh, at = util.fparam('idle.beatMinutes'), util.fparam('board.rowHours'), util.now()
    bd = [b for b in (util.read_json_files(paths.kit_path('board'), '*.json', -(-int(bm) // 60)) if rows else [])   # whole hours: the beat age decides
          if b.get('status') not in ('left', 'crashed') and str(b.get('type') or '') != 'coordinator' and b.get('holderPid') and _mins(b.get('beat'), at) < bm]
    ln = [x for x in (util.read_json_files(paths.kit_path('launches')) if rows else [])
          if x.get('script') and not x.get('completed') and x.get('holderPid') and x.get('at') and (x.get('paused') or _mins(x['at'], at) / 60 < rh)]
    from bossy.lib import launch
    run_name = (lambda a: launch.launch_run_name(a))   # Get-LaunchRunName (bossy.py launch: to port)
    mine = str(me().get('holderPid') or '')
    out, by = [], {str(c['pid']): c for c in cps or []}
    srcs = list(session_rows()) if cps is None else [c['row'] for c in cps if c.get('row')] + [
        r for r in session_rows() if str(r.get('holderPid')) not in by]   # a row on a non-claude host (a test, a detached shell) stays
    for s in srcs:
        hp = str(s.get('holderPid'))
        ag = [b for b in bd if str(b.get('holderPid')) == hp]
        rn = [str(x['run']) if x.get('run') else run_name(x.get('args')) for x in ln if str(x.get('holderPid')) == hp] + [str(b.get('run') or '') for b in ag]
        rn = list(dict.fromkeys(r for r in rn if r))
        ags = list(dict.fromkeys(b.get('agent') for b in ag))
        out.append({'session': s.get('session'), 'name': s.get('name'), 'holderPid': s.get('holderPid'), 'started': s.get('started'), 'beat': s.get('beat'),
                    'runs': rn, 'agents': ags, 'coordinating': bool(rn or ag), 'me': bool(mine and hp == mine)})
        if cps is not None:
            c = by.get(hp) or {}
            out[-1].update(cwd=c.get('cwd') or s.get('cwd') or '', ram=c.get('ram'), registered=bool(s.get('session')))
    return out


def format_sessions_line(s=None):
    """Hook `sessions_line`: format a single summary line when 2+ sessions are active."""
    s = [x for x in (sessions() if s is None else s) if x]
    if len(s) < 2:
        return None
    parts = [f"{x['name']}{' (this one)' if x['me'] else ''} " + (f"coordinating {len(x['runs'])} runs, {len(x['agents'])} agents" if x['coordinating'] else 'interactive') for x in s]
    return f"sessions: {len(s)} live ({'; '.join(parts)})"


def beat_holder(late=False):
    """Identify active heartbeat holder session when current session is not coordinating (noting if >3 intervals late)."""
    ss = sessions()
    if not any(x['me'] for x in ss) or any(x['me'] and x['coordinating'] for x in ss):
        return None
    hs = sorted((x for x in ss if not x['me'] and x['coordinating']), key=lambda x: str(x.get('beat') or ''), reverse=True)
    if not hs:
        return None
    h = hs[0]
    fresh = _mins(h.get('beat')) <= 3 * util.fparam('supervise.heartbeatMinutes', 15)
    return h if fresh != bool(late) else None


def task_claims(run):
    """Map tasks actively worked by builders in other runs -> {task: 'run <r> (agent <a>, beat HH:mm)'}."""
    bm, c = util.fparam('idle.beatMinutes'), {}
    act = [b for b in util.read_json_files(paths.kit_path('board')) if b.get('status') != 'left' and str(b.get('type') or '') in ('devy', '') and b.get('run')
           and b['run'] != run and _mins(b.get('beat')) < bm and util.holder_alive(b) is not False]
    runs = {b['run'] for b in act}
    selfs = [x for x in util.read_json_files(paths.kit_path('launches'), 'self-*.json') if not x.get('completed') and x.get('run') in runs]
    for b in act:
        txt = [str(b.get('items') or '')] + [str(g.get('items') or '') for x in selfs if x.get('run') == b['run'] for g in ((x.get('args') or {}).get('agents') or [])
                                              if isinstance(g, dict) and str(g.get('id')) == b.get('agent')]
        for t in util.item_tasks(' '.join(txt)):
            c.setdefault(t, f"run {b['run']} (agent {b.get('agent')}, beat {util.hhmm(b['beat'])})")
    return c


# ---- handoffs: board beat's HANDOFF line (spend at the handoff point, a step longer than budget.stepHours, kit instructions over the cap)
def handoff_line(m, session, why):
    """Format context-budget or step-age handoff alert line."""
    hb = osp.join(paths.kit_path('briefs', create=True), paths.slug(f"handoff-{m.get('agent')}-{session}") + '.md')
    run = f" -Run {m['run']}" if str(m.get('run') or '') else ''
    return (f"HANDOFF: {why}: code changed since your last check -> crafty.py check -Dir <worktree> first, its result in -Notes; write a resume brief: "
            f"crafty.py checkpoint -Agent {m.get('agent')}{run} -Step <last done> -Notes '<one line>' -Brief {hb}, commit WIP, board leave -Session {session} "
            f"-Handoff {hb}, return handoff = {hb} and stop: a fresh agent continues")


def step_age_handoff(m, session):
    """Emit HANDOFF alert if an agent's active checkpointed step exceeds budget.stepHours."""
    h = util.fparam('budget.stepHours')
    if h <= 0 or not m.get('joined') or m.get('type') == 'coordinator':
        return None
    from bossy.lib import kit_admin
    lw = kit_admin.land_waiting(m.get('agent'), session)
    if lw is True:   # queued or boarded to land: waiting is no step time
        return None
    ck = util.checkpoint(m.get('agent'), str(m.get('run') or ''))
    if not ck or not ck.get('updated') or ck.get('done'):
        return None
    age = min(_mins(m['joined']), _mins(ck['updated']), _mins(lw) if lw else float('inf')) / 60   # since the later of join, checkpoint, land wait end
    if age == float('inf'):
        return None
    return handoff_line(m, session, f'one step running {age:.1f} h >= budget.stepHours {util._num(h)}') if age >= h else None


def instr_handoff(m, session, transcript, cache):
    """Emit HANDOFF/WATCH alert when kit instructions in context exceed configured caps."""
    from bossy.lib import usage
    budget = float(m['budget']) if m.get('budget') else float(usage.budget()['budget'])
    ic = usage.instr_cap(budget)
    try:
        ki = usage.instr_live(transcript, cache)
    except Exception:
        ki = 0   # a parse error never breaks a beat
    if ki > ic['cap']:
        return handoff_line(m, session, f"kit instructions in context {ki} > cap {util._num(ic['cap'])}")
    if ki > ic['watch']:
        return f"WATCH: kit instructions in context {ki} of cap {util._num(ic['cap'])}: read only the section a step names, never a whole skill or reference again"
    return None
