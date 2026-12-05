"""bossy.py supervise (port of bossy.py Invoke-Supervise L1149-1494) + tick_sweep for tick.py.
  supervise [-AutoFix] [-Brief] [-Json] [-Takeover] [-Session] [-Full] | -Ack '<flag start>' [-Reason] | -Collect [-Sections runs]
One sweep runs the due tiers (supervise_tick: essential every tick, heavy every supervise.fullSweepMinutes, -Full both) in one
process; each section is a function in SECTIONS, run once when its tier is due; sub-steps gate on sw.within(name) (same tier
table). A section whose helper is not ported yet (another area's module, a _kit stub) is listed in the 'pending port' line, never
guessed. ACTs go through the wake state (supervise_tick.update_acts).
Outputs: plain: '=== supervise HH:mm ===', summary lines, status table, '--- FLAGS' '[LEVEL] what' '        -> action', 'NEXT <n> min
(<why>)'; -Brief: the ACT / WATCH lines + stderr NEXT= / HEARTBEAT_PROMPT=; -Json: {at, seconds, summary, flags, report, nextBeat}.
Exit codes: 0 ok · 1 -Ack refused · 2 usage · 3 -Collect stepped aside.
Sections: L22 helpers · L85 context · L204 workflows · L336 board · L452 status · L526 tracker · L637 QA · L729 decisions ·
  L784 retro · L839 anomalies · L870 sweep · L1014 tick · L1051 verb
"""
import datetime, importlib, json, os, re, sys, time
import os.path as osp

from _kit import cli, config, jsonio, log, paths, proc
from bossy.lib import hooks, util
from bossy.lib import supervise_resources as sr
from bossy.lib import supervise_tick as tk


# ---- helpers: params, stamps, files, other areas' functions
def param(key, default=None):
    """Get-KitParam as a float (bossy.lib.util.fparam: _kit.params once filled; default None = the registry default)."""
    try:
        return float(util.fparam(key, default))
    except Exception:
        return float(default or 0)


def ts(s):
    t = util.parse_at(s)
    return t.timestamp() if t else 0.0


def stamp(t):
    return paths.kit_stamp('stored', datetime.datetime.fromtimestamp(t, datetime.timezone.utc))


def json_files(name):
    return util.read_json_files(paths.kit_path(name))


def holder_alive(o):
    """Test-KitHolder: True / False, None when the row names no holder (PID reuse: holderStart must match)."""
    if not o or not o.get('holderPid'):
        return None
    return proc.pid_alive(o['holderPid'], o.get('holderStart') or None)


def _snake(ps):
    w = re.sub(r'(?<!^)(?=[A-Z])', '_', ps.replace('-Kit', '-').replace('-', '')).lower()
    return w


def fn(target):
    """'pkg.module:Verb-KitName' -> the ported function: its util.need name (verb_name), the name without the verb, or the def whose
    docstring starts with the ps1 name. Not ported -> NotImplementedError (the section goes to 'pending port')."""
    mod, _, ps = target.partition(':')
    try:
        m = importlib.import_module(mod)
    except ImportError:
        raise NotImplementedError(f'{mod} ({ps}) not ported yet')
    full = _snake(ps)
    for n in (full, full.split('_', 1)[-1]):
        f = getattr(m, n, None)
        if callable(f):
            return _stub_check(f, target)
    for v in vars(m).values():
        if callable(v) and getattr(v, '__module__', '') == m.__name__ and str(getattr(v, '__doc__', '') or '').startswith(ps):
            return _stub_check(v, target)
    raise NotImplementedError(f'{target} not ported yet')


def _stub_check(f, target):
    if '_todo' in (getattr(getattr(f, '__code__', None), 'co_names', None) or ()):
        raise NotImplementedError(f'{target}: _kit stub')
    return f


def kit_script(skill):
    return osp.join(paths.KITLIB, skill, f'{skill}.py')


# ---- context: one sweep's flags, lines, state, tier gate and budget (New-KitSweep / Test-KitSweep / Add-KitResult)
class Sweep:
    def __init__(self, now, state, tiers, auto_fix=False, me='', budget=240, scope=''):
        self.now, self.state, self.tiers, self.auto_fix, self.me, self.scope = now, state, tuple(tiers), auto_fix, me, scope
        self.flags, self.lines, self.ran, self.pending, self.act_sec, self.skipped, self.timed_out = [], [], {}, [], {}, [], []
        self.budget, self.deadline, self.cur, self.cache = budget, time.time() + budget, '', {}
        self.res, self.owner_info, self.ram_need, self.rows, self.entries, self.active, self.stale = [], [], 0.0, [], [], [], []
        self.wf_dirs, self.wf_agents, self.live_labels, self.running_labels, self.done_labels = [], [], [], [], []
        self.done_at, self.shipped_at, self.paused_runs = {}, {}, []
        self.run_total = self.wf_open = self.tool_err = self.n_act = self.pct = 0
        self.err_run, self.mem, self.keep_free, self.idle_min = '', {}, 0.0, param('supervise.stuckMinutes')
        self.dt = datetime.datetime.fromtimestamp(now)   # Get-Date (naive local) for _kit and the ported helpers
        self.board_active, self.shell_rows, self.env_status = [], [], None   # shell_rows: supervise_guard_shells ($script:KitShellRows)
        sv = state.get('sweep') if isinstance(state.get('sweep'), dict) else {}
        self.cost = dict(sv.get('cost') or {}) if sv.get('v') == 2 else {}   # seconds per section and call (EWMA 0.3)
        self.starved = [x for x in sv.get('starved') or [] if isinstance(x, str) and x]   # skipped last round
        self.went = set()   # names within() let run

    def within(self, name):
        """Within: the name's tier is due and time is left: a starved name (skipped last round) runs up to 10 s past the
        deadline; a heavy one also needs its learned cost plus the due starved names' cost (at most half the time left)."""
        if not tk.runs(name, self.tiers):
            return False
        left = self.deadline - time.time()
        if name in self.starved:
            go = left > -10
        elif name == self.cur or tk.tier_of(name) != 'heavy':   # a step inside the running section: its cost was charged at its start
            go = left > 0
        else:
            hold = sum(float(self.cost.get(x) or 0) for x in self.starved if x not in (name, self.cur, 'dashboard data') and x not in self.ran and tk.runs(x, self.tiers))
            go = left > 0 and left >= float(self.cost.get(name) or 0) + min(0.5 * left, hold)
        if not go and name not in self.skipped:
            self.skipped.append(name)
        elif go:
            self.went.add(name)
        return go

    def learn(self):
        """Complete-KitSweep: section costs (EWMA 0.3) and the starved list for the next round (a starved name not reached,
        e.g. its tier not due, keeps its place)."""
        for n, s in self.ran.items():
            c = self.cost.get(n)
            self.cost[n] = round(0.7 * float(c) + 0.3 * s if c is not None else s, 2)
        late = [x for x in self.skipped if x not in self.ran]
        kept = [x for x in self.starved if x not in late and x not in self.went and x not in self.ran]
        return {'v': 2, 'cost': {k: v for k, v in self.cost.items() if '.ps1' not in k}, 'starved': late + kept}   # ref-ok: drops the old scripts' call costs

    def left(self):
        return max(5, int(self.deadline - time.time()))

    def phase(self, name):   # hooks.run(sweep=...) names each target's phase
        pass

    def flag(self, level, what, action, **cols):
        if level == 'WATCH' and str(config.setting('steps.flags.watch', 'on') or 'on') != 'on':   # off drops, else INFO
            if str(config.setting('steps.flags.watch')) == 'off':
                return
            level = 'INFO'
        if level == 'ACT' and self.cur:
            self.act_sec[tk.flag_key(what)] = self.cur
        self.flags.append({'level': level, 'what': what, 'action': action, **cols})

    def line(self, s):
        self.lines.append(s)

    def add(self, x):
        """Add-KitResult: a line, a flag, owner info, a build's RAM need, or a resource row."""
        if isinstance(x, str):
            self.line(x)
        elif isinstance(x, dict) and x.get('level'):
            self.flag(x['level'], x.get('what', ''), x.get('action', ''), **{k: v for k, v in x.items() if k not in ('level', 'what', 'action')})
        elif isinstance(x, dict) and x.get('info'):
            self.owner_info.append(x['info'])
        elif isinstance(x, dict) and x.get('ramNeed'):
            self.ram_need = max(self.ram_need, float(x['ramNeed']))
        elif isinstance(x, dict) and x.get('name'):
            self.res.append(x)

    def background(self, name, skill, a):
        """Invoke-KitBackground (crafty supervise-report): the last finished result's lines; this one starts detached."""
        return list(fn('crafty.lib.supervise_report:Invoke-KitBackground')(name, kit_script(skill), list(a)) or [])

    def __getitem__(self, key):
        """The ps1 sweep hashtable keys crafty's sweep_call reads: deadline (naive local), cost (learned call seconds), timedOut."""
        return {'deadline': lambda: datetime.datetime.fromtimestamp(self.deadline), 'cost': lambda: self.cost,
                'timedOut': lambda: self.timed_out}[key]()

    def bounded(self, skill, a):
        """Invoke-Bounded: Invoke-KitSweepCall with the call's sweep mode (budget -Run 90 s; plan, deployed, intest, scope inline)."""
        call = fn('crafty.lib.supervise_report:Invoke-KitSweepCall')
        mode = fn('crafty.lib.supervise_report:Get-KitSweepMode')(list(a))
        return list(call(self, ' '.join([osp.basename(kit_script(skill))] + list(a[:2])), kit_script(skill), list(a),
                         background=mode == 'background', detached=mode == 'detached') or [])


def mark_left(e, as_='crashed'):
    """Update-BoardEntry: status left + <as_> stamp."""
    f = e.get('_file') or osp.join(paths.kit_path('board'), f"{e.get('session')}.json")

    def ch(x):
        x['status'] = 'left'
        x[as_] = paths.kit_stamp()
        return x
    util.update_entry(f, ch)


def label_names(label):
    """LabelNames:'kind:item@x' -> item, item-kind, kind-item."""
    p = str(label or '').split(':')
    n = p[-1].split('@')[0]
    return [n] + ([f'{n}-{p[0]}', f'{p[0]}-{n}'] if len(p) > 1 else [])


def last_activity(tx, entry=None, tool=''):
    from bossy.lib import sessions
    t = sessions.last_activity(tx, entry, tool)
    return ts(t) if t else 0.0


# ---- workflows: journals of recent runs (L1199-1256)
def sec_workflows(sw):
    st = sw.state
    st.setdefault('quietRuns', {})
    st.setdefault('closedRuns', {})
    status = importlib.import_module('_kit.status')
    dirs = sorted(fn('_kit.status:Get-KitRecentWorkflowDirs')(sw.scope) or [], key=lambda d: osp.getmtime(d), reverse=True)
    sw.wf_dirs = dirs
    outcomes = 'bossy.lib.outcomes'
    finished = finished_runs()
    lnch = json_files('launches')
    sw.paused_runs = [l.get('runId') for l in lnch if l.get('paused') and l.get('runId') and not l.get('completed')]
    names = [osp.basename(d) for d in dirs]
    if not sw.scope:   # -Session sees only its own runs
        for q in (st['quietRuns'], st['closedRuns']):
            for k in [k for k in q if k not in names]:
                q.pop(k)
    collisions, dec_loops = [], []
    area_key = fn(f'{outcomes}:Get-KitAreaKey')
    for w in dirs:
        name, j = osp.basename(w), osp.join(w, 'journal.jsonl')
        if not osp.exists(j):
            continue
        ev = [json.loads(x) for x in jsonio.read_text(j).splitlines() if x.strip()]
        started = [e for e in ev if e.get('type') == 'started']
        res = {r.get('agentId'): r for r in ev if r.get('type') == 'result'}
        label_of = {s.get('agentId'): str(s.get('label') or '') for s in started}
        created, wrote = osp.getctime(w), osp.getmtime(w)
        for aid, r in res.items():
            dl = label_of.get(aid, '')
            sw.done_labels.append(dl)
            rr = r.get('result') if isinstance(r.get('result'), dict) else {}
            if rr.get('mrs') and not rr.get('error'):
                ak = area_key(dl)
                sw.shipped_at[ak] = max(sw.shipped_at.get(ak, 0), created)
            for nm in label_names(dl):
                sw.done_at[nm] = max(sw.done_at.get(nm, 0), wrote)
        dec_loops += list(fn(f'{outcomes}:Get-KitDecisionLoops')(ev, w) or [])
        if name in finished:
            continue
        wrec = list(status.workflow_records(w, ev, lnch) or [])
        wsc = next((str(r.get('script')) for r in wrec if r.get('script')), '')
        done = any(e.get('type') in ('finished', 'completed', 'done') for e in ev)
        if not done and wsc:
            quiet = 10 if any(holder_alive(r) is True for r in wrec) else 2
            done = bool(fn('bossy.lib.supervise_resources:Test-KitJournalFinished')(w, osp.basename(wsc), quiet))
        if not done and sw.auto_fix and not st['closedRuns'].get(name) and status.run_closeable(w, wrec, ev, sw.dt) and sw.within('run records'):
            st['closedRuns'][name] = stamp(sw.now)
            sw.background(f'launch -Done {name}', 'bossy', ['launch', '-Done', '-RunId', name])
            sw.flag('INFO', f'auto-fixed: run {name} went quiet with no end record: its launch record closes in the background', 'Nothing to do.')
            continue
        if not done and status.workflow_stop(w, wrec):
            continue   # stopped (TaskStop, restart)
        if done and sw.auto_fix and not st['closedRuns'].get(name) and sw.within('run records'):
            st['closedRuns'][name] = stamp(sw.now)
            sw.background(f'launch -Done {name}', 'bossy', ['launch', '-Done', '-RunId', name])
            sw.flag('INFO', f'auto-fixed: run {name} finished: its launch record closes in the background', 'Nothing to do.')
        silent_h = (sw.now - osp.getmtime(j)) / 3600
        if done and silent_h > 2:
            continue
        if not done:
            srun = fn('bossy.lib.supervise_stats:Get-KitSilentRun')(name, silent_h, st['quietRuns'], sw.dt) or {}
            if srun.get('flag'):
                sw.flag(srun['flag']['level'], srun['flag']['what'], srun['flag']['action'])
            if srun.get('skip'):
                continue
        lb = {s.get('agentId'): re.sub(r'~retry\d+$|-retry(?=:|$)|@redo\d*$', '', str(s.get('label') or '')) for s in started}
        ok_s = {lb.get(k) for k in res}
        for fs in (e for e in ev if e.get('type') == 'failed'):
            fl = lb.get(fs.get('agentId'))
            if fl and fl not in ok_s:
                sw.flag('ACT', f'step failed: run {name} step {fl}', f'Redo: bossy.py report -Run {name}')
        running = list(status.journal_running(started, list(res)) or [])
        if not done:
            sw.wf_open += 1
        if name not in sw.paused_runs:
            sw.run_total += len(running)
        errs = sum(1 for r in res.values() if isinstance(r.get('result'), dict) and r['result'].get('error'))
        sw.tool_err += errs
        if errs:
            sw.err_run = name
        sw.line(f"workflow {name}: {len(started)} agents, {len(res)} finished, {len(running)} running{' (complete)' if done else ''}")
        if sw.auto_fix and running and any(re.match(r'^(build|review|fix):', str(s.get('label') or '')) for s in started) and sw.within('wave reports'):
            sw.bounded('bossy', ['report', '-Run', name])
        for a in running:
            act = last_activity(osp.join(w, f"agent-{a.get('agentId')}.jsonl"))
            idle = int((sw.now - act) / 60) if act else -1
            sw.line(f"  {str(a.get('label')):<18} idle {idle} min")
            if 0 <= idle < sw.idle_min:
                sw.live_labels.append(a.get('label'))
            sw.running_labels.append(a.get('label'))
            sw.wf_agents.append({'label': a.get('label'), 'agentId': a.get('agentId'), 'dir': w})
        no_mrs = fn('bossy.lib.supervise_resources:Test-KitNoMrs')
        for aid, r in res.items():
            label = label_of.get(aid, '')
            rr = r.get('result') if isinstance(r.get('result'), dict) else {}
            summ = str(rr.get('summary') or '') + str(rr.get('error') or '')
            mrs = [m for m in (rr.get('mrs') or []) if m]
            shipped = bool(mrs) and all(isinstance(m, dict) and m.get('merged') for m in mrs)
            if running and not shipped and fn(f'{outcomes}:Test-KitCollision')(summ):
                collisions.append({'label': label, 'run': name, 'created': created})
            if done and no_mrs(started, list(res.values()), label, rr, summ, None):
                sw.flag('WATCH', f'{label} finished without MRs', 'Resume it (buildy mode resume) unless it was deliberately stopped.', kind='NO MRS', who=f'{label} ({name})', problem='finished without MRs')
    sel = fn(f'{outcomes}:Select-KitOpenCollisions')
    for c in sel(collisions, sw.shipped_at):
        sw.flag('ACT', f"{c['label']} in {c['run']} reported a collision/halt", 'Read its result; resume it alone with RESUME_BRIEF after making sure no other writer is active (bossy.py board check).',
                kind='COLLISION', who=f"{c['label']} ({c['run']})", problem='reported a collision/halt')
    for c in sel(dec_loops, sw.shipped_at):
        sw.flag('ACT', c['what'], c['action'], **(c.get('cols') or {}))


def _has(mod, name):
    try:
        return hasattr(importlib.import_module(mod), name)
    except ImportError:
        return False


def finished_runs():
    """Get-KitFinishedRuns (bossy.py L1140): completed launch records' run ids, or their workflow folder when none is still open."""
    lr = json_files('launches')
    wl = lambda x: osp.basename(str(x.get('wfDir')).rstrip('\\/')) if x.get('wfDir') else ''
    open_ = {wl(x) for x in lr if not x.get('completed')}
    out = []
    for x in lr:
        if x.get('completed'):
            v = str(x['runId']) if x.get('runId') else (wl(x) if wl(x) and wl(x) not in open_ else '')
            if v:
                out.append(v)
    return out


# ---- board: dead holders, re-joins, stale entries, live steps, pauses (L1259-1310)
def sec_board(sw):
    entries = json_files('board')
    sw.entries = entries
    for e in entries:
        if e.get('status') != 'left' and holder_alive(e) is False:
            if sw.auto_fix:
                mark_left(e)
                sw.flag('INFO', f"auto-fixed: board entry {e.get('agent')} ({e.get('run')}) marked left: its session process {e.get('holderPid')} is gone", 'Resume its work if unfinished (bossy.py recover).')
            else:
                sw.flag('WATCH', f"board entry {e.get('agent')} ({e.get('run')}): its session process {e.get('holderPid')} is gone", 'supervise -AutoFix marks it left; bossy.py recover lists its work.')
    bm = param('idle.beatMinutes')

    def quiet(e):   # minutes since the beat or the transcript's last write
        x = last_activity(str(e.get('transcript') or ''), e, str(e.get('tool') or ''))
        return (sw.now - (x or ts(e.get('beat')))) / 60
    live = [e for e in entries if e.get('status') != 'left']
    sw.active = active = [e for e in live if quiet(e) < bm]
    sw.stale = stale = [e for e in live if quiet(e) >= bm and (sw.now - ts(e.get('beat'))) / 3600 < 6]
    groups = {}
    for e in active:
        groups.setdefault(f"{e.get('run')}/{e.get('agent')}", []).append(e)
    for name, g in groups.items():
        if len(g) < 2:
            continue
        g.sort(key=lambda x: ts(x.get('beat')), reverse=True)
        top, old = g[0], g[1:]
        newest = ts(top.get('beat'))

        def superseded(o):   # 5+ min behind the newest beat, or a quick re-join (beat within 5 s of join, joined within 2 min of it)
            return o.get('run') == top.get('run') and (newest - ts(o.get('beat')) >= 300 or (ts(o.get('beat')) - ts(o.get('joined')) < 5 and abs(ts(o.get('joined')) - ts(top.get('joined'))) <= 120))
        if all(superseded(o) for o in old):
            if sw.auto_fix:
                for o in old:
                    mark_left(o)
                sw.flag('INFO', f'auto-fixed: {name} re-joined the board; {len(old)} old entry/entries marked left', 'Nothing to do.')
            else:
                sw.flag('WATCH', f'{name} has {len(g)} board entries but only the newest beats (re-join, not a duplicate)', 'Run supervise with -AutoFix to tidy the board.')
            continue
        sw.flag('ACT', f'DUPLICATE agent {name} active in {len(g)} sessions', 'Stop the newer copy (TaskStop the resumed task, never the workflow agent); never SendMessage a workflow agent by id.')
    sw.board_active = active
    live_n = {n for l in sw.live_labels for n in label_names(l)}
    run_n = {n for l in sw.running_labels for n in label_names(l)}
    done_n = {n for l in sw.done_labels for n in label_names(l) if n and n not in live_n and n not in run_n}
    sw.live_names = live_n
    labels = list(dict.fromkeys(x for x in sw.running_labels + sw.done_labels if x))
    jsonio.write_atomic(paths.kit_path('live-steps', create=True), json.dumps({'at': stamp(sw.now), 'running': sw.running_labels, 'labels': labels}, indent=2), volatile=r'"at":\s*"[^"]*"')
    for s in stale:   # an older result never closes a newer entry
        a = s.get('agent')
        if a in done_n and (not sw.done_at.get(a) or not s.get('joined') or ts(s.get('joined')) <= sw.done_at[a]) and sw.auto_fix:
            mark_left(s, 'finished')
            sw.flag('INFO', f"auto-fixed: board entry {a} ({s.get('run')}) left: its workflow step has a journal result", 'Nothing to do.')
    rest = [s for s in stale if s.get('agent') not in live_n and s.get('agent') not in done_n]
    calls = set()
    if rest:
        since = datetime.datetime.fromtimestamp(sw.now - 60 * bm, datetime.timezone.utc)
        calls = {r.get('agent') for r in (log.read_log(['calls'], since) or [])}
    for s in (s for s in rest if s.get('agent') not in run_n):   # a running step: STUCK row, never left
        a, run = s.get('agent'), s.get('run')
        sib = [e for e in entries if e.get('run') == run and e.get('session') != s.get('session')]
        if sw.auto_fix and run and sib and all(e.get('status') == 'left' for e in sib):
            mark_left(s, 'finished')
            sw.flag('INFO', f'auto-fixed: board entry {a} ({run}) left: every other agent of its run left', 'Nothing to do.')
            continue
        m = re.match(r'^(.+)-\d+$', str(a or ''))
        if sw.auto_fix and m and any(e.get('agent') == m.group(1) and e.get('run') == run and e.get('status') != 'left' and (sw.now - ts(e.get('beat'))) / 60 < bm for e in entries):
            mark_left(s, 'finished')
            sw.flag('INFO', f'auto-fixed: board entry {a} ({run}) left: a stale duplicate of {m.group(1)}, which beats', 'Nothing to do.')
            continue
        if a in calls:
            continue
        if sw.auto_fix and quiet(s) >= 120:
            mark_left(s)
            sw.flag('INFO', f"auto-fixed: board entry {a} ({run}) silent {int((sw.now - ts(s.get('beat'))) / 60)} min -> marked left", 'Nothing to do.')
    srs = 'bossy.lib.supervise_resources'
    if sw.auto_fix:
        for x in fn(f'{srs}:Close-KitStalePauses')() or []:
            sw.flag('INFO', f'auto-fixed: {x}', 'Nothing to do.')
    for x in fn(f'{srs}:Get-KitPauseFlags')(json_files('pauses'), active, sw.run_total) or []:
        sw.flag(x['level'], x['what'], x['action'])
    from bossy.lib import kit_admin as ka
    from _kit import gate
    try:
        held = (ka._with_main(gate.lock_state).get('held') or {}).get(ka.LAND)
    except Exception:
        held = None
    run = ka.train_state().get('run') or {}
    gone = land_gone(held, entries, sw.now, quiet, lambda d: ka.dir_tests_running(d), proc.pid_alive(run.get('pid'), run.get('start')) if run else False)
    if gone:
        h = held.get('holder')
        act = ('Restart it: bossy.py land conduct, or free the queue: bossy.py land release -Agent ' + ka.TRAIN_AGENT if h == ka.TRAIN_AGENT
               else f"Wake it (SendMessage to {h}: rebase, kit-tests once, push, land release) or free the queue: bossy.py land release -Agent {h} -Session {held.get('session')}")
        sw.flag('ACT', f"LAND HELD by a gone agent: {h} ({held.get('branch')}) holds the kit land queue, not live for {gone} min", act,
                kind='LAND HELD', who=h, age=f'{gone} min', problem='land holder not live')


LAND_GONE_MIN = 5   # owner 2026-12-05: a HELD holder not live this long is woken or released


def land_gone(held, entries, now, quiet, tests_running, train_alive):
    """Minutes the land queue's HELD holder has not been live (>= LAND_GONE_MIN), else None. Live: the train while its conductor
    runs; an agent whose board row (its session, or its RUN-ID after a re-join) beats or writes (quiet(e) < LAND_GONE_MIN) or runs
    kit-tests in its worktree."""
    if not held:
        return None
    since = (now - ts(held.get('at'))) / 60
    if held.get('holder') == 'land-train':
        q = 0 if train_alive else since
    elif tests_running(held.get('dir')):
        return None
    else:
        mine = [e for e in entries if e.get('status') != 'left' and (e.get('session') == held.get('session') or e.get('agent') == held.get('holder'))]
        q = min([quiet(e) for e in mine] + [since]) if mine else since
    return int(q) if q >= LAND_GONE_MIN else None


# ---- status: rows, memory, guards, storage, guard log (L1305-1329)
def sec_status_rows(sw):
    sw.rows = rows = list(fn('crafty.lib.supervise_report:Get-KitStatusRows')(sw.dt, sw.scope) or [])
    srs = 'bossy.lib.supervise_resources'
    for x in list(fn(f'{srs}:Get-KitStuckFlags')(rows, sw.dt, sw.idle_min) or []) + list(fn(f'{srs}:Get-KitQaQuestionFlags')(sw.dt) or []) + list(fn(f'{srs}:Get-KitQaLeftOutFlags')(sw.dt) or []):
        sw.flags.append(x)
    bm = param('idle.beatMinutes')
    for r in rows:   # a subagent that returned but never left: left, never STUCK
        if sw.auto_fix and r.get('session') and r.get('done') == 'turn complete' and re.search(r'[\\/]subagents[\\/]', str(r.get('tx') or '')) and r.get('last') and (sw.now - ts(r['last'])) / 60 >= bm:
            for e in (e for e in sw.entries if e.get('session') == r['session'] and e.get('status') != 'left'):
                mark_left(e, 'finished')
                sw.flag('INFO', f"auto-fixed: board entry {e.get('agent')} ({e.get('run')}) left: its agent returned", 'Nothing to do.')
    live = fn('_kit.status:Get-KitLiveTranscripts')
    sw.n_act = max(len(sw.active), len(list(live(sw.dt, 10, '*') or [])))


def sec_memory(sw):
    import psutil
    vm = psutil.virtual_memory()
    tot, avail = vm.total / 2 ** 30, vm.available / 2 ** 30
    sw.pct = pct = int(100 * (1 - avail / tot))
    sw.mem = {'TotalGB': round(tot, 2), 'AvailGB': round(avail, 2)}
    sw.line(f'memory: {pct}% used, {round(avail, 1)} GB available')
    sw.state['load'] = {'at': stamp(sw.now), 'availGB': round(avail, 2), 'cpu': psutil.cpu_percent(interval=None), 'agents': sw.n_act + len(sw.wf_agents)}
    kf = os.environ.get('CLAUDE_GATE_KEEP_FREE_GB')
    sw.keep_free = float(kf) if kf else float(config.setting('gate.keepFreeGB', max(6, round(tot * 0.15))) or 6)
    since = ts(sw.state.get('settingsSeen')) or sw.now - 3600
    try:
        from _kit import params
        sw.owner_info = list(params.changes(datetime.datetime.fromtimestamp(since, datetime.timezone.utc)) or [])
    except NotImplementedError:
        pass
    if sw.auto_fix and sw.me != 'os-timer':
        sw.state['settingsSeen'] = stamp(sw.now)


def sec_guards(sw):
    """Machine guards first (build gate, cache flush, phones, QA seats, shells), then the RAM ACT."""
    for x in hooks.run('supervise_guard', sweep=sw, auto_fix=sw.auto_fix, sw=sw):
        sw.add(x)
    if sw.pct >= int(config.setting('supervise.ramActPct', 90) or 90):
        sw.flag('ACT', f'RAM {sw.pct}% used', 'Hold new launches; run bossy.py cleanup; check for orphaned java/node/chrome from finished agents.')


def sec_storage(sw):
    try:
        for x in fn('bossy.lib.storage:Get-KitStorageRound')() or []:
            sw.add(x)
    except NotImplementedError:
        raise
    except Exception as e:
        sw.flag('WATCH', f'storage round failed: {e}', 'bossy.py storage')


def sec_guard_log(sw):
    since = datetime.datetime.fromtimestamp(sw.now - 3600, datetime.timezone.utc)
    rows = list(log.read_log(['guard'], since) or [])
    blocks = [r for r in rows if r.get('event') == 'deny']
    if len(blocks) >= 3:
        try:
            who = fn('bossy.lib.supervise_resources:Format-KitWastedTrips')(blocks, sw.rows)
        except NotImplementedError:
            who = ''
        sw.flag('WATCH', f'guard blocked {len(blocks)} commands in the last hour: wasted round trips {who}', 'Agents are tripping a rule: bossy.py audit -Since 1h shows them; add a contracts note or a lesson so they stop.', kind='GUARD', who=who, problem=f'{len(blocks)} commands blocked in the last hour')
    beat = 60 * max(20.0, 1.25 * param('supervise.heartbeatMinutes', 15))
    recent = [r for r in rows if ts(r.get('at')) >= sw.now - beat]
    slow, crash = [r for r in recent if r.get('event') == 'timeout'], [r for r in recent if r.get('event') == 'crash']
    if len(slow) >= 3:
        sw.flag('WATCH', f'guard timed out {len(slow)}x in a beat: those calls were blocked (retry)', 'A loaded machine (Resources) or a dead warm guard server (guard_server answers in ~0.1 s).')
    if crash:
        why = str(crash[-1].get('why') or '')[:120]
        sw.flag('ACT', f"guard crashed {len(crash)}x in a beat ({sum(1 for c in crash if c.get('letThrough'))} let through by the owner's switch), last: {why}", 'Spawn a kitty (kind fix) on skills/crafty; the owner unsets the switch (guard_client header) after the push.')


# ---- tracker: track run lines, outbox, cleanup, repo sync, kit tests (L1332-1374)
TRACK_RULES = [
    (r'^ATTENTION \S+: no tracker id', 'ACT', None, 'Register its MRs under the real task id (the command in the line).'),
    (r'^(DONE|COMMENTED|DROPPED|MOVED|RELEASED)', 'INFO', 'auto-fixed: ', 'Tracker moved the task; nothing to do.'),
    (r'^CONFIG', 'INFO', None, 'A kit.local.json key is missing for this task; add it or register its MRs by hand.'),
    (r'^LAG', 'ACT', None, "Promote it (python -X utf8 {dev} tracker status <id> <status>) or hold it on purpose (bossy.py track add -Task <id> -HoldPromotion '<why>')."),
    (r'^HOLD \S+: .*\(stale: ', 'ACT', None, 'Its run ended with the area never started: relaunch the area, or drop the hold (the command in the line).'),
    (r'^HOLD', 'INFO', None, 'Merge/promotion waits for the review or fix round; it resumes by itself.'),
    (r'^ATTENTION \S+: could not set status', 'ACT', None, 'MRs merged, the tracker refused the status (track retries each round): check auth and tracker.statuses (python -X utf8 {dev} tracker view <id>), or set it by hand.'),
    (r'^ATTENTION \S+: MRs merged, task id not readable', 'ACT', None, 'Re-track its MRs under the native id: track add -Task <id> -Mrs <refs>; track remove -Task <key> -Mrs <refs>.'),
    (r'^ATTENTION .*no testing-doc link', 'ACT', None, 'Add the testing doc links to the task: python -X utf8 <kit>/kitlib/crafty/devtools.py finish <id> <testing doc> --ai <ai doc> (the description\'s links block).'),
]


def _owner_of(sw, repo, iid):
    """An active agent with the MR's source branch checked out."""
    from _kit import host
    c = config.conf()
    proj = f'{c.git_host_group}/{repo}' if c.git_host_group else repo   # was GitHostGroup: no conf has it
    try:
        src = (host.invoke('mr.get', {'repo': proj, 'n': iid}) or {}).get('source_branch')
    except Exception:
        return None
    if not src:
        return None
    for e in (e for e in sw.entries if e.get('status') != 'left' and (sw.now - ts(e.get('beat'))) / 60 < 30):
        for w in e.get('worktrees') or []:
            for wp in ([str(w)] if osp.isabs(str(w)) else [osp.join(r, str(w)) for r in (c.worktree_roots or [])]):
                if osp.isdir(wp) and proc.run_exe('git', ['-C', wp, 'branch', '--show-current'], timeout=10).out.strip() == src:
                    return e.get('agent')
    return None


def track_flag(sw, l):
    dev = kit_script('crafty')
    for rx, lvl, pre, act in TRACK_RULES:
        if re.match(rx, l):
            sw.flag(lvl, f'{pre or ""}{l}', act.format(dev=dev))
            return
    m = re.match(r'^ATTENTION .* (?P<repo>[\w./-]+)!(?P<iid>\d+) opened \((conflict|pipeline \w+)\)', l)
    owner = _owner_of(sw, m.group('repo'), m.group('iid')) if m else None
    if owner:
        sw.flag('INFO', f'{l} - being handled by {owner}', 'An active agent has that MR branch checked out; re-check next round.')
    elif l.startswith('ATTENTION'):
        sw.flag('ACT', l, 'A tracked MR failed its pipeline, was closed or conflicts (a sibling changed the same lines): get it fixed or rebased (resume its agent with RESUME_BRIEF).')


def tracking():
    return jsonio.read_json(paths.kit_path('tracking'), {}) or {}


def sec_tracker_checks(sw):
    if not sw.auto_fix:
        return
    tasks = (tracking().get('tasks') or {})
    held = [t.get('task') for t in tasks.values() if isinstance(t, dict) and t.get('holdPromotion') and not t.get('done')]
    ti = 'crafty.lib.task_items'
    held_line, stale_line = fn(f'{ti}:Test-KitHeldLine'), fn(f'{ti}:Test-KitTrackLineStale')
    for l in sw.bounded('bossy', ['track', 'run', '-Detail']):   # the last background result
        if held_line(l, held) or stale_line(l):
            continue
        track_flag(sw, l)
    from _kit import tracker
    try:
        outbox = list(tracker.flush_outbox() or [])
    except NotImplementedError:
        outbox = []
    for l in outbox:
        sw.flag('ACT' if l.startswith('GAVE UP') else 'INFO', f'auto-fixed: outbox {l}' if l.startswith('SENT') else f'outbox: {l}', 'A tracker write lost to the network: do it by hand (crafty.py tracker).')
    live_n = getattr(sw, 'live_names', set())
    for g in sw.stale:   # a long workflow step beats nothing
        if (sw.now - ts(g.get('beat'))) / 3600 >= 2 and g.get('agent') not in live_n:
            mark_left(g)
    if sw.pct >= int(param('supervise.ramCleanupPct', 85)):
        r = proc.run_exe(sys.executable, ['-X', 'utf8', kit_script('bossy'), 'cleanup'], timeout=120)
        for l in r.out.splitlines()[:1]:
            sw.flag('INFO', f'auto-fixed: RAM {sw.pct}% -> bossy.py cleanup: {l}', 'Re-check memory next round.')
    elif sw.within('cleanup'):
        sw.bounded('bossy', ['cleanup', '-IfDue', '-Quiet'])
    if sw.within('repo sync'):
        sw.bounded('crafty', ['wt', 'pool', '-Sync', '-Json'])
    if sw.within('kit tests'):
        weekly = fn('bossy.lib.kit_admin:Invoke-KitWeeklyTests')
        for l in weekly(not sw.active and not live_n) or []:
            sw.flag('ACT', l, 'Spawn kitty (kind fix) on the failed checks the log lists.')


def sec_untracked_mrs(sw):
    if str(config.conf().tracker_type or '') == 'none':   # was a TrackerType attr no conf has
        return
    x = fn('bossy.lib.supervise_resources:Get-KitUntrackedMrFlag')(sw.state, sw.dt, lambda: sw.within('untracked MRs'))   # one flag or None
    if x:
        sw.flags.append(x)


def sec_tags(sw):
    if not fn('crafty.lib.task_items:Test-KitNamingOn')():
        return
    x = fn('crafty.lib.task_items:Get-KitTagGapFlag')()   # one flag dict or None (a dict iterated gave its keys: supervise crashed)
    if x:
        sw.flags.append(x)


def sec_scope(sw):
    if not osp.exists(paths.kit_path('scope-log')):
        return
    for w in (l for l in sw.bounded('crafty', ['scope']) if l.startswith('WATCH ')):
        a = w[6:].split(' | ', 1)
        sw.flag('WATCH', a[0], a[1] if len(a) > 1 else '')


# ---- QA: new [Bug] tasks, failedTesting tasks, scope watch (L1377-1424)
def sec_qa_bugs(sw):
    pg = importlib.import_module('crafty.lib.process_gates') if _has('crafty.lib.process_gates', '__name__') else None
    if pg is None:
        raise NotImplementedError('crafty.lib.process_gates (QA bug prefetch) not ported yet')
    qb = getattr(pg, 'QA_BUGS', None)
    if not qb:
        try:
            fn('crafty.lib.process_gates:Start-KitSupervisePrefetchQaBugs')()
            qb = getattr(pg, 'QA_BUGS', None) or {}
        except NotImplementedError:
            raise
        except Exception as e:
            sw.flag('WATCH', f'QA bug tasks: parents not read: {e}', 'Look at qa-parents.json (cache) and the QA runs; supervise asks again next round.')
            qb = {}
    recent, parents = list(qb.get('recent') or []), list(qb.get('parents') or [])
    if parents:
        def seen(q):
            for p in parents:
                if q.get(p):
                    q[p]['seen'] = stamp(sw.now)
        fn('crafty.lib.process_gates:Update-KitQaParents')(seen)
    tracked = set((tracking().get('tasks') or {}).keys())
    open_runs = {}
    for qr in recent:
        rd, rj = qr.get('dir'), qr.get('j') or {}
        if (sw.now - osp.getmtime(rd)) / 3600 >= 3:
            continue
        left = sum(1 for i in rj.get('items') or [] if not osp.exists(osp.join(rd, str(i.get('code')), 'finalize.json')) and not osp.exists(osp.join(rd, str(i.get('code')), 'held.json')))
        par = (rj.get('tracker') or {}).get('parent')
        if left and par:
            open_runs[par] = f'{osp.basename(rd)} ({left} item(s) left)'
    from _kit import tracker
    subs_of, is_bug = fn('crafty.lib.process_gates:Get-KitQaBugSubtasks'), fn('crafty.lib.task_items:Test-KitBugTask')
    orch = kit_script('bossy')
    for par in parents:
        if not sw.within('QA bug tasks'):
            break
        new = [s for s in subs_of(par, min(20.0, sw.left())) or [] if is_bug(s) and tracker.status_is(s.get('status'), 'open') and s.get('id') not in tracked]
        if not new:
            continue
        lst = '; '.join(f"{s.get('id')} {str(s.get('name'))[:70]}" for s in new)
        note = f' (run {open_runs[par]} is still testing: later bugs go into the next wave)' if open_runs.get(par) else ''
        sw.flag('ACT', f'{len(new)} new QA bug task(s) not being fixed{note}: {lst}',
                f"ONE wave now: python -X utf8 {orch} bugbrief -Task <id> -Agent B-<code> -Repos <repos> -Mandate '<owner words>' [-Hints ...] per task (brief, tracking, /buildy args), the briefs in one file (a section per agent), one /buildy; fixed in a running wave instead: python -X utf8 {orch} track route -From <id> -To <task | run>.", ackNeeds='ref')
    for v in (qb.get('views') or {}).values():   # cut short: no view outlives the sweep
        if v and v.get('pid'):
            proc.kill_tree(v['pid'])


def sec_failed_testing(sw):
    ft, ft_at, uw = {}, {}, []
    for fj in fn('crafty.lib.process_gates:Get-KitQaRunFiles')('finalize.json', 7) or []:
        fo = jsonio.read_json(fj, {}) or {}
        run, item, mt = osp.basename(osp.dirname(osp.dirname(fj))), osp.basename(osp.dirname(fj)), osp.getmtime(fj)
        for s in (s for s in fo.get('subtasks') or [] if s.get('failedTesting')):
            ft[str(s.get('id'))], ft_at[str(s.get('id'))] = run, mt
        if mt > sw.now - 86400:
            uw += [f"{run}/{item} {w.get('id')} ({w.get('task')}, {w.get('screen')}) on {w.get('env')}" for w in fo.get('watch') or [] if w]
    if uw:
        sw.flag('WATCH', f"{len(uw)} unproven QA finding(s), verify inconclusive, no request named: {'; '.join(uw)}", "One watchy kind triage per env for the finding's window (its results.json observed); a confirmed defect -> its [Bug]; then supervise -Ack.")
    trk = tracking().get('tasks') or {}
    fs = sw.state['ftStatus'] = sw.state.get('ftStatus') if isinstance(sw.state.get('ftStatus'), dict) else {}
    for k in [k for k in fs if k not in ft]:
        fs.pop(k)

    def unlinked(i):   # a route whose target brought no fix MR in 24 h is no link either; merged after it: fixed
        o = trk.get(i)
        routes = [r for r in (o or {}).get('routes') or [] if r]
        cond = not o or o.get('done') or (routes and not [m for m in o.get('routedMrs') or [] if m] and (sw.now - ts(routes[-1].get('at'))) / 3600 >= 24)
        return cond and not (o and o.get('doneAt') and ts(o['doneAt']) > ft_at[i])
    ids = [i for i in ft if unlinked(i)]
    ttl = max(15.0, 2 * param('supervise.heartbeatMinutes', 15))
    from _kit import tracker
    due = [i for i in ids if not fs.get(i) or (sw.now - ts(fs[i].get('at'))) / 60 >= (360 if tracker.status_is(fs[i].get('st'), 'closed') else ttl)]
    for l in (sw.bounded('crafty', ['tracker', 'statuses', ','.join(due)]) if due else []):
        if l.startswith('WATCH '):
            sw.flag('WATCH', f'failedTesting views: {l[6:]}', 'Check tracker auth: crafty.py tracker view <id>')
            continue
        m = re.match(r'^(\S+) (\S+) (.+)$', l)
        if m and m.group(1) in ids and (not fs.get(m.group(1)) or ts(m.group(2)) > ts(fs[m.group(1)].get('at'))):
            fs[m.group(1)] = {'at': m.group(2), 'st': m.group(3)}
    back = [f'{i} ({ft[i]})' for i in fn('crafty.lib.task_items:Select-KitFailedLive')(ids, trk, fs) or []]
    if back:
        orch = kit_script('bossy')
        sw.flag('ACT', f"{len(back)} task(s) failed testing, back to the dev flow, no fix MR linked: {'; '.join(back)}",
                f"Fixed in another task's or run's wave: python -X utf8 {orch} track route -From <id> -To <task | run> [-Items <check ids>] [-Mrs <its fix MRs>], or python -X utf8 {orch} track add -Task <id> -Mrs <fix MRs>; not fixed yet: ONE /buildy mode 'bugfix' for all: python -X utf8 {orch} bugbrief -Task <id> -Agent B-<code> -Repos <repos> -Mandate '<owner words>' per task (reproduce locally first), then launch.",
                kind='FAILED TESTING', who=', '.join(b.split(' ')[0] for b in back), problem=f"no fix MR linked: {'; '.join(back)}", ackNeeds='ref')
    for w in fn('crafty.lib.task_items:Get-KitScopeWatch')() or []:   # live status names of no role
        sw.flag('WATCH', w['what'], w['action'])


# ---- decisions: ENV-FIX, adapters' flags (L1427-1441)
def pending_decisions():
    """decide list -Pending: bossy.lib.decide.pending() once area bossy lands it, else the open decision files."""
    try:
        from bossy.lib import decide
        return list(decide.pending())
    except (ImportError, AttributeError, NotImplementedError):
        return [d for d in json_files('decisions') if d.get('status') == 'pending' and not d.get('answer')]


def sec_decisions(sw):
    pd = sorted(pending_decisions(), key=lambda d: ts(d.get('at')))
    orch = kit_script('bossy')
    for d in (d for d in pd if d.get('kind') == 'envfix'):
        mins = f"{int((sw.now - ts(d.get('at'))) / 60)} min"
        sw.flag('ACT', f"ENV-FIX {d.get('id')} waiting {mins} ({d.get('run')}/{d.get('agent')}, item {d.get('item')}): {d.get('question')}",
                f"Fix it (you or kitty kind env: config, paths, a hung train, shared DB repair; never start a service no live lease or person asked for), then python -X utf8 {orch} decide answer -Id {d.get('id')} -By coordinator -Answer 'done: <what you did>' (cannot: 'cannot: <why>')",
                kind='ENV-FIX', who=f"{d.get('agent')} ({d.get('run')}), item {d.get('item')}", age=mins, problem=d.get('question'))
    dd = [d for d in pd if d.get('kind') != 'envfix']
    blk, fyi = [d for d in dd if d.get('blocking') is not False], [d for d in dd if d.get('blocking') is False]
    if blk:
        b = blk[:4]
        mins, q = f"{int((sw.now - ts(b[0].get('at'))) / 60)} min", ' / '.join(str(x.get('question')) for x in b)
        more = f'; {len(blk) - 4} more next' if len(blk) > 4 else ''
        sw.flag('ACT', f"DECISION {', '.join(str(x.get('id')) for x in b)} (blocking, oldest {mins}{more}): {q}",
                'ONE AskUserQuestion call from bossy.py decide list -Ask -Json (no tool or a missing id: its text); then decide answer -Id <id> per pick',
                kind='DECISION', who=', '.join(str(x.get('agent')) for x in b), age=mins, problem=q)
    if fyi:
        sw.flag('WATCH', f"DECISION {len(fyi)} FYI: {', '.join(str(x.get('id')) for x in fyi)}", "In your report: decide list -Fyi; the owner's '1 A, 2 B' -> decide answer per number",
                kind='DECISION FYI', who=', '.join(str(x.get('agent')) for x in fyi), problem=' / '.join(str(x.get('question')) for x in fyi))


# flag hooks that read trends, kit internals or big files: tier heavy (section 'stats'); the rest every tick (section 'flags')
HEAVY_FLAG_HOOKS = ('bossy.lib.supervise_stats:supervise_flags_faults', 'bossy.lib.supervise_stats:supervise_flags_parity',
                    'bossy.lib.supervise_stats:supervise_flags_writes', 'bossy.lib.kit_admin:supervise_flags_mirror',
                    'bossy.lib.kit_admin:supervise_flags_state_lint', 'bossy.lib.supervise_resources:supervise_flags_kit_todo',
                    'bossy.lib.outcomes:supervise_flags_outcomes', 'bossy.lib.usage:supervise_flags_usage_limit')
hooks.HOOKS['supervise_flags_essential'] = [t for t in hooks.HOOKS['supervise_flags'] if t not in HEAVY_FLAG_HOOKS]
hooks.HOOKS['supervise_flags_heavy'] = [t for t in hooks.HOOKS['supervise_flags'] if t in HEAVY_FLAG_HOOKS]


def sec_flags(sw):
    for x in hooks.run('supervise_flags_essential', sweep=sw, auto_fix=sw.auto_fix, sw=sw):
        sw.add(x)
    avail = float(sw.mem.get('AvailGB') or 0)
    if sw.ram_need and sw.mem and avail < sw.keep_free + sw.ram_need:
        big = '; '.join(f"{r['name']} {round(float(r['gb']), 1)} GB" for r in sorted((r for r in sw.res if r.get('gb')), key=lambda r: -float(r['gb']))[:3])
        sw.flag('ACT', f'RAM: {round(avail, 1)} GB free < floor {sw.keep_free} + the largest waiting build {sw.ram_need} GB', f'Free the biggest: {big}')


def sec_stats(sw):
    for x in hooks.run('supervise_flags_heavy', sweep=sw, auto_fix=sw.auto_fix, sw=sw):
        sw.add(x)


# ---- retro: budgets, handoffs, run budgets (L1444-1459)
def sec_retro(sw):
    if sw.run_total or sw.wf_open or sw.paused_runs:
        return
    oc = 'bossy.lib.outcomes'
    since = fn(f'{oc}:Get-KitRetroSince')()
    since_t = ts(since) if since else 0.0
    rx = re.compile(r'"label":"(build|test|retest|verify|fix):')
    finished = sum(1 for w in sw.wf_dirs if osp.getmtime(w) > since_t and rx.search(jsonio.read_text(osp.join(w, 'journal.jsonl')) or ''))
    due = fn(f'{oc}:Get-KitRetroDue')(run_finished=bool(finished))
    if due:
        kit = paths.KIT_DIR.replace('\\', '/')
        try:
            marg = fn('bossy.lib.usage:Get-KitModelArg')()
        except NotImplementedError:
            marg = ''
        sw.flag('ACT', f'retro due: {due}, {finished} dev/QA run(s) finished or stopped since, no workflow running',
                f"E10, no owner ask: Workflow({{ scriptPath: '{kit}/workflows/tidy.js', args: {{ kitDir: '{kit}'{marg} }} }})")


def sec_handoffs(sw):
    us = 'bossy.lib.usage'
    fn(f'{us}:Update-KitBoardSpend')(sw.active, paths.kit_path('board'))
    for e in sw.active:
        if e.get('budget') and (e.get('spend') or 0) >= (e.get('handoff') or 0):
            p = f"past its handoff point: {e.get('spend')} of {e.get('handoff')} tokens ({e.get('capBy')})"
            sw.flag('WATCH', f"{e.get('agent')} ({e.get('run')}) {p}", 'It hands off at its next beat; silent 20 min -> stop it, continue fresh (bossy.py recover).', kind='BUDGET', who=f"{e.get('agent')} ({e.get('run')})", problem=p)
    by_wf = fn(f'{us}:Test-KitHandoffByWorkflow')
    for h in fn(f'{us}:Get-KitHandoffs')(24, close=sw.auto_fix) or []:
        age = int((sw.now - ts(h.get('beat'))) / 60)
        if age < 15 or by_wf(h):
            continue
        sw.flag('ACT', f"HANDOFF {h.get('agent')} ({h.get('run')}) {age} min ago, no fresh agent yet",
                f"Spawn a fresh {h.get('type') or 'agent'} (-Agent {h.get('agent')} -Run {h.get('run')} in its prompt): continue from {h.get('handoffBrief')}",
                kind='HANDOFF', who=f"{h.get('agent')} ({h.get('run')})", age=f'{age} min', problem='handed off, no fresh agent yet')


def sec_run_budgets(sw):
    d = paths.kit_path('launches')
    fs = sorted((osp.join(d, f) for f in (os.listdir(d) if osp.isdir(d) else []) if f.startswith('self-') and f.endswith('.json')), key=osp.getmtime, reverse=True)
    for sf in [f for f in fs if osp.getmtime(f) > sw.now - 43200][:3]:
        o = jsonio.read_json(sf, {}) or {}
        if not o.get('cap') or o.get('completed') or not sw.within('run budgets'):
            continue
        bgo = sw.background(f"budget -Run {o.get('run')}", 'bossy', ['budget', '-Run', str(o.get('run')), '-Json'])   # the last sweep's result
        for x in (x for x in bgo if x.startswith('WATCH ')):
            sw.flag('WATCH', x[6:], f"bossy.py budget -Run {o.get('run')}")
        try:
            sp = json.loads(''.join(x for x in bgo if not x.startswith('WATCH ')))
        except ValueError:
            sp = None
        if sp and float(sp.get('spent') or 0) >= float(o.get('stopAt') or 1) * float(o['cap']):
            sw.flag('WATCH', f"run {o.get('run')} at {int(100 * float(sp['spent']) / float(o['cap']))}% of its cap ({sp['spent']} / {o['cap']})", 'No new item starts; launch its next when it finishes (E7).')


# ---- anomalies: vs last round, outbox, agent errors, API beat (L1462-1464)
def sec_anomalies(sw):
    ob = paths.kit_path('outbox')
    cur = {'toolErrors': sw.tool_err, 'errorRun': sw.err_run, 'outbox': len((jsonio.read_text(ob) or '').splitlines()) if osp.exists(ob) else 0}
    an = fn('crafty.lib.supervise_report:Get-KitAnomalies')(cur, sw.state.get('anom')) or {}
    for x in an.get('flags') or []:
        sw.flag(x['level'], x['what'], x['action'])
    sw.state['anom'] = an.get('state')


def sec_dashboard(sw):
    """Write-KitSuperviseHtml (supervise_resources): the page and its data files, heavy tier (unchanged text is not rewritten)."""
    d = dict(report(sw), at=datetime.datetime.fromtimestamp(sw.now).astimezone())
    sw.page = fn('bossy.lib.supervise_resources:Write-KitSuperviseHtml')(d, sw.lines, getattr(sw, 'next_line', ''), sw.flags)
    sw.state['pageAt'] = stamp(sw.now)


def page_due(sw):
    """The page is the owner's main view: written every heavy round or once it is supervise.fullSweepMinutes old, outside the
    sweep budget."""
    return 'heavy' in sw.tiers or sw.now - ts(sw.state.get('pageAt')) >= 60 * (param('supervise.fullSweepMinutes', 20) or 20)


# order = the ps1 sweep's order; names = supervise_tick's tier table
SECTIONS = [('workflows', sec_workflows), ('board', sec_board), ('status rows', sec_status_rows), ('memory', sec_memory),
            ('guards', sec_guards), ('storage', sec_storage), ('guard log', sec_guard_log), ('tracker checks', sec_tracker_checks),
            ('untracked MRs', sec_untracked_mrs), ('tags', sec_tags), ('scope', sec_scope), ('QA bug tasks', sec_qa_bugs),
            ('failedTesting tasks', sec_failed_testing), ('decisions', sec_decisions), ('flags', sec_flags), ('stats', sec_stats),
            ('retro', sec_retro), ('handoffs', sec_handoffs), ('run budgets', sec_run_budgets), ('anomalies', sec_anomalies)]


# ---- sweep: prefetch, due sections once, acks, ACT wake, state (L1190-1196, L1465-1479)
def state_file():
    return paths.kit_path('supervise-state', create=True)


def report(sw):
    return {'rows': sw.rows, 'at': stamp(sw.now), 'mem': sw.mem, 'keepFree': sw.keep_free, 'resources': sw.res, 'shells': sw.shell_rows, 'flags': sw.flags, 'info': sw.owner_info}


def _run(sw, name, f, force=False):
    if not force and not sw.within(name):
        return
    sw.cur, t0 = name, time.time()
    os.environ['KIT_API_WHO'] = name   # the API ledger's caller (children inherit it)
    try:
        f(sw)
    except NotImplementedError as e:
        sw.pending.append(f'{name} ({e})')
    except Exception as e:   # one section never takes the sweep down
        sw.flag('WATCH', f'{name} section failed: {type(e).__name__}: {e}', 'Fix kitlib/bossy/lib/supervise.py (the calls log has the stack).')
    os.environ.pop('KIT_API_WHO', None)
    sw.ran[name] = round(time.time() - t0, 2)
    sw.cur = ''


def _acks(sw):
    """Re-read the state (an -Ack during the sweep), keep acks 24 h and -Ack refs (MRs 2 d, noise 30 d), age and filter the flags."""
    s1 = jsonio.read_json(state_file(), {}) or {}
    st = sw.state
    st['known'] = {r: v for r, v in (s1.get('known') or {}).items() if (sw.now - ts(v)) / 86400 < (30 if str(r).startswith('noise:') else 2)}
    st['acks'] = {k: v for k, v in (s1.get('acks') or {}).items() if (sw.now - ts((v or {}).get('at'))) / 3600 < 24}
    srs = 'bossy.lib.supervise_resources'
    try:
        fn(f'{srs}:Set-KitFlagAge')(sw.flags, st, sw.dt)
    except NotImplementedError:
        pass
    st['lastFlags'] = [{k: f.get(k) for k in ('level', 'what', 'action', 'kind', 'who', 'problem', 'red', 'ackNeeds')} | {'refs': [r for r in f.get('refs') or [] if r]} for f in sw.flags if f['level'] != 'INFO']
    try:
        sw.flags = list(fn('crafty.lib.supervise_report:Select-KitFlags')(sw.flags, st['acks'], sw.dt) or [])
    except NotImplementedError:   # until crafty ports it: hide flags whose key was acked
        acked = {tk.flag_key(k) for k in st['acks']}
        sw.flags = [f for f in sw.flags if tk.flag_key(f['what']) not in acked]


def sweep(tiers, auto_fix=False, me='', write=True, budget=240, scope=''):
    """One process, each due section once. Returns the Sweep (flags, lines, wake lines in .wake)."""
    now = time.time()
    state = jsonio.read_json(state_file(), {}) or {}
    sw = Sweep(now, state, tiers, auto_fix, me, budget, scope)
    try:
        pg = importlib.import_module('crafty.lib.process_gates')
        pg.start_api_beat()   # every host / ci / tracker adapter call of this beat counts against supervise.apiCallsPerBeat
    except ImportError:
        pg = None
    try:
        _beat(sw, auto_fix)
    finally:
        os.environ.pop('KIT_API_WHO', None)
        ab = pg.api_beat_flag() if pg else None   # ends the beat: ledger and memo gone, even after a crash
    if ab:
        sw.flag(ab['level'], ab['what'], ab['action'])
    _acks(sw)
    return _finish(sw, state, now, me, write)


def _beat(sw, auto_fix):
    """The beat's prefetch and due sections."""
    os.environ['KIT_API_WHO'] = 'prefetch'
    hooks.run('supervise_prefetch', sweep=sw, sw=sw)   # slow children start now, their sections read them
    if sw.within('budget usage'):
        _run(sw, 'budget usage', lambda s: s.bounded('bossy', ['budget', '-Usage']))
    if auto_fix and sw.within('param learn'):
        try:
            from _kit import params
            for x in params.learn(due=True, deadline=time.time() + 3) or []:
                sw.flag(x['level'], x['what'], x['action'])
        except NotImplementedError:
            sw.pending.append('param learn (_kit.params.learn)')
        except Exception as e:
            sw.flag('WATCH', f'param learn failed: {e}', 'Look at .state/params.json (bossy.py param show).')
    for name, f in SECTIONS:
        _run(sw, name, f)
    late = [s for s in sw.skipped if s not in sw.ran]
    if late or sw.timed_out:
        slow = ', '.join(f'{k} {v:.0f} s' for k, v in sorted(sw.ran.items(), key=lambda kv: -kv[1])[:3])
        sw.flag('WATCH', f"sweep hit its {sw.budget} s budget: skipped {', '.join(late + [f'{t} (timed out)' for t in sw.timed_out])}; slowest: {slow}",
                'Partial result: the skipped sections go first next round; a repeat: speed up the slowest (calls log "sweep" lines).')
    if sw.pending:
        sw.line(f"pending port: {', '.join(sw.pending)}")


def _finish(sw, state, now, me, write):
    """ACT wake lines, next beat, the page, state and log."""
    due = tk.update_acts(state, sw.flags, now, set(sw.ran), sw.act_sec, param('supervise.ownerRecheckHours', 4))
    sw.wake = [tk.act_line(f) for f in due]
    try:
        from _kit import params
        params.add_act_obs(state, [tk.flag_key(f['what']) for f in sw.flags if f['level'] == 'ACT'], sw.dt, sw.act_sec, [s for s in sw.ran if s not in sw.skipped])
    except NotImplementedError:
        pass
    if 'heavy' in sw.tiers:
        state['heavyAt'] = stamp(now)
    state['tiers'] = list(sw.tiers)
    state['coordAt'] = stamp(now) if me != 'os-timer' else (state.get('coordAt') or (state.get('report') or {}).get('at') or '')
    state['report'] = {'at': stamp(now)}
    sw.n, sw.why = next_beat(sw)
    state['nextBeat'] = sw.n
    sw.next_line = f'NEXT {sw.n} min ({sw.why})'
    sw.line(f"sweep: {int(time.time() - now)} s ({' + '.join(sw.tiers)})")
    if page_due(sw):
        p0 = state.get('pageAt')
        _run(sw, 'dashboard data', sec_dashboard, force=True)
        if state.get('pageAt') == p0 and 'dashboard data' not in sw.skipped:   # failed (its WATCH is in the flags): logged, starved
            sw.skipped.append('dashboard data')
            sw.ran.pop('dashboard data', None)
    state['sweep'] = sw.learn()
    if write:   # the collector's gather is not a sweep
        log.write_log('calls', 'sweep', {'secs': {k: v for k, v in sw.ran.items() if v >= 0.5},
                                         'skipped': [s for s in sw.skipped if s not in sw.ran], 'timedOut': list(sw.timed_out)})
        jsonio.write_atomic(state_file(), jsonio.dumps(state))
        tk.write_wake(sw.wake)
    return sw


def next_beat(sw):
    """Get-KitNextBeat (_kit.leases) once core fills it; until then the base heartbeat, 'new ACT' when one woke."""
    base = param('supervise.heartbeatMinutes', 15)
    try:
        from _kit import leases
        fresh = [f for f in sw.flags if f['level'] == 'ACT' and tk.act_line(f) in sw.wake]
        since = datetime.datetime.fromtimestamp(sw.now - 7200, datetime.timezone.utc)
        fails = 0
        for b in sorted((r for r in log.read_log(['builds'], since) or [] if r.get('event') == 'end'), key=lambda r: ts(r.get('at')), reverse=True):
            if not int(b.get('code') or 0):
                break
            fails += 1
        nx = leases.next_beat(float(sw.state.get('nextBeat') or base), base, len(fresh), sum(1 for f in fresh if f['what'].startswith('ENV-FIX')),
                              any(f['level'] != 'INFO' and f['what'].startswith('disk ') for f in sw.flags), fails, sw.n_act + len(sw.wf_agents),
                              len(sw.live_labels) + sw.n_act, sw.run_total)
        return int(nx['min']), str(nx['why'])
    except NotImplementedError:
        return int(base), 'base' if not sw.wake else 'new ACT'


# ---- tick: tick.py's in-process run (Invoke-KitOsBeatTick, no child process)
def active_pause(run=''):
    """Get-KitActivePause: the newest unresumed pause covering run ('' = the OS timer: run '*' not of kind kit)."""
    ps = [p for p in json_files('pauses') if p.get('state') != 'resumed' and (str(p.get('run')) == run if str(p.get('run')) != '*' else
          (run not in (p.get('released') or []) and str(p.get('kind') or '') != 'kit'))]
    return sorted(ps, key=lambda p: ts(p.get('at')))[-1] if ps else None


def lock_file():
    return osp.join(paths.kit_path('cache', create=True), 'supervise.lock')


def last_sweep_at():
    """Get-KitLastSweepAt: the lock's live sweep start (its pid started no later than at + 5 s) or the last report."""
    lk = jsonio.read_json(lock_file(), {}) or {}
    ra = ts(((jsonio.read_json(state_file(), {}) or {}).get('report') or {}).get('at'))
    at = ts(lk.get('at'))
    if at and lk.get('pid') and proc.pid_alive(lk['pid']) and ts(proc.pid_start(lk['pid'])) <= at + 5:
        return max(at, ra)
    return ra


def tick_sweep(now=None):
    """(result line, exit code): paused -> skipped; a session swept under a tick ago -> stepped aside; else the due tiers."""
    now = now or time.time()
    p = active_pause('')
    if p:
        return f"skipped: paused ({p.get('reason') or ''})", 0
    tick_min = param('supervise.osTimerTickMinutes', 5)
    last = last_sweep_at()
    if last and (now - last) / 60 < max(1.0, tick_min - 0.5):
        return f'stepped aside: last sweep {int((now - last) / 60)} min ago, under a tick', 0
    st = jsonio.read_json(state_file(), {}) or {}
    sw = sweep(tk.due_tiers(st, now, param('supervise.fullSweepMinutes', 20)), auto_fix=True, me='os-timer')
    return f'ok: {sw.lines[-1]}{f"; {len(sw.wake)} ACT woke" if sw.wake else ""}', 0


# ---- verb: bossy.py supervise (L1149-1494)
def _aside(me, takeover):
    """Invoke-KitLocked supervise.lock: another live session swept under half a beat ago -> its line (this run steps aside); else
    the lock names this process."""
    lk = lock_file()
    holder = proc.holder()
    with jsonio.locked(lk):
        held = jsonio.read_json(lk, {}) or {}
        mine = held.get('holderPid') and held.get('holderPid') == holder.get('holderPid') and held.get('holderStart') == holder.get('holderStart')
        other = held and held.get('session') not in (me, 'collector') and not mine and holder_alive(held) is not False
        lsa = last_sweep_at()
        ago = (time.time() - lsa) / 60 if lsa else 1e9
        aside_min = param('supervise.osTimerTickMinutes', 5) - 0.5 if me == 'os-timer' else 0.5 * param('supervise.heartbeatMinutes', 15)
        if me == 'collector':   # a sweep inside the server's interval: nothing to gather
            aside_min = float(param('dashboard.collectSec')) / 60
        if not takeover and (other or me in ('os-timer', 'collector')) and ago < aside_min:
            if me not in ('os-timer', 'collector'):   # a session that skips still beats: health OVERDUE reads coordAt
                st0 = jsonio.read_json(state_file(), {}) or {}
                if st0:
                    st0['coordAt'] = paths.kit_stamp()
                    jsonio.write_atomic(state_file(), jsonio.dumps(st0))
            return f"another session's supervisor ran {int(ago)} min ago (session {held.get('session')}): this heartbeat steps aside (stop it, or -Takeover)"
        if me != 'collector':   # the collector never holds the lock
            jsonio.write_atomic(lk, json.dumps({'session': me, 'at': paths.kit_stamp(), 'pid': os.getpid(), **holder}, indent=2))
    return ''


def _owner(session):
    try:
        from _kit import leases
        return leases.supervise_owner(session)
    except NotImplementedError:
        return session or 'session'


def _print_flags(sw):
    order = {'ACT': 0, 'WATCH': 1, 'INFO': 2}
    if not sw.flags:
        print('--- no flags: all good')
        return
    print('--- FLAGS')
    for f in sorted(sw.flags, key=lambda f: order.get(f['level'], 3)):
        print(f"[{f['level']}] {f['what']}\n        -> {f['action']}")


def status(*, watch: bool = False, seconds: int = 30, json_: bool = False, session='', agents: bool = False):
    """Invoke-Status (bossy.py L1128): agent / run rows from files, then the resource table; -Watch repeats every -Seconds."""
    if agents:   # orphans (area bossy)
        ag = list(fn('bossy.lib.orphans:Get-KitStatusAgents')() or [])
        print(json.dumps(ag, indent=2, default=str) if json_ else fn('bossy.lib.orphans:Format-KitStatusAgents')(ag))
        return 0
    lane = None if json_ else _lane_text()
    for _ in range(100000 if watch else 1):   # -Watch: until Ctrl+C (bounded: ~35 days at 30 s)
        now = time.time()
        rows = list(fn('crafty.lib.supervise_report:Get-KitStatusRows')(datetime.datetime.fromtimestamp(now), session) or [])
        if json_:
            keys = ('name', 'task', 'state', 'since', 'last', 'doing', 'wait', 'done', 'stopped', 'left', 'next')
            print(json.dumps([{k: r.get(k) for k in keys} for r in rows], indent=2, default=str))
            return 0
        from _kit import status as kst
        srs = 'bossy.lib.supervise_resources'
        out = [kst.status_table(rows, datetime.datetime.fromtimestamp(now))] + list(fn(f'{srs}:Format-KitResourceTable')(list(fn(f'{srs}:Get-KitResourceRows')() or [])) or [])
        if watch:
            print('\x1b[2J\x1b[H', end='')
            print(f"status {datetime.datetime.now().strftime('%H:%M:%S')}, every {seconds} s (Ctrl+C stops)\n")
        for x in out:
            print(lane(x) if lane and isinstance(x, str) else x)
        if not watch:
            return 0
        time.sleep(seconds)


def _lane_text():
    """ConvertTo-KitLaneOut (crafty wt-pool): lane ids -> their names in text output; not ported -> text as is."""
    try:
        return fn('crafty.lib.wt_pool:ConvertTo-KitLaneText')
    except NotImplementedError:
        return None


def _beat_prompt():
    try:
        from bossy.lib import sessions
        return sessions.beat_prompt()
    except Exception:
        return ''


@cli.aliases(takeover=['resume'])
def supervise(*, session='', json_: bool = False, auto_fix: bool = False, brief: bool = False, takeover: bool = False, ack='', reason='',
              collect: bool = False, sections='', full: bool = False):
    if collect:   # dash-live: 3 skipped, 0 sections refreshed, None -> the full gather (no action, lock or state write)
        r = fn('bossy.lib.dash_live:collect')(sections)
        if r is not None:
            return r
        sw = sweep(('essential', 'heavy'), me='collector', write=False)
        return 0
    if ack:   # flag hidden 24 h
        whole = fn('crafty.lib.supervise_report:Test-KitAckWhole')
        if len(ack.strip()) < 20 and not whole(ack):
            print("supervise -Ack: give the flag's start, 20+ characters, or a short flag's whole text (a short start would hide other problems)")
            return 2
        r = fn('crafty.lib.supervise_report:Add-KitFlagAck')(ack, reason)
        print(r)
        return 1 if str(r).startswith('REFUSED') else 0
    me = _owner(session)
    if me != 'os-timer':
        try:
            from bossy.lib import sessions
            sessions.coordinator_beat()
        except Exception:
            pass
    aside = _aside(me, takeover)
    if aside:
        print(aside)
        try:
            from bossy.lib import sessions
            for x in sessions.aside_flags(me) or []:
                print(x)
        except Exception:
            pass
        if brief:
            print(f"NEXT={int(param('supervise.heartbeatMinutes', 15))}", file=sys.stderr)
            print(f'HEARTBEAT_PROMPT={_beat_prompt()}', file=sys.stderr)
        else:
            print(f"NEXT {int(param('supervise.heartbeatMinutes', 15))} min (another session supervises)")
        return 0
    now = time.time()
    st = jsonio.read_json(state_file(), {}) or {}
    budget = int(config.setting('supervise.briefSec', 40) or 40) if brief else 240
    os.environ['KIT_NET_TIMEOUT_SEC'], os.environ['KIT_NET_TRIES'] = '20', '2'
    sw = sweep(tk.due_tiers(st, now, param('supervise.fullSweepMinutes', 20), force_full=full), auto_fix=auto_fix, me=me, budget=budget,
               scope='' if me == 'os-timer' else session)
    if json_:
        print(json.dumps({'at': stamp(now), 'seconds': int(time.time() - now), 'summary': sw.lines, 'flags': sw.flags, 'report': report(sw),
                          'tiers': list(sw.tiers), 'wake': sw.wake, 'nextBeat': {'min': sw.n, 'why': sw.why}}, ensure_ascii=False, indent=2, default=str))
        return 0
    if brief:
        try:
            out = fn('crafty.lib.supervise_report:Format-KitSuperviseOut')
            fn('crafty.lib.supervise_report:Write-KitSuperviseReport')(report(sw), sw.lines, sw.next_line)
            for x in out(report(sw), report(sw), getattr(sw, 'page', '')) or []:
                print(x)
        except NotImplementedError:   # until crafty ports the table: the ACT / WATCH rows
            for f in sw.flags:
                if f['level'] in ('ACT', 'WATCH'):
                    print(f"[{f['level']}{' RED' if f.get('red') else ''}] {f['what']} -> {f['action']}")
        print(f'NEXT={sw.n}', file=sys.stderr)
        print(f'HEARTBEAT_PROMPT={_beat_prompt()}', file=sys.stderr)
        return 0
    print(f"=== supervise {datetime.datetime.now().strftime('%H:%M')} ===")
    for x in sw.lines:
        print(x)
    try:
        from _kit import status
        print(status.status_table(sw.rows, sw.dt))
    except NotImplementedError:
        pass
    _print_flags(sw)
    print(sw.next_line)
    return 0
