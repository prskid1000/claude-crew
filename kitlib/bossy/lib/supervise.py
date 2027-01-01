"""bossy.py supervise: the dashboard server's sweep (-Collect) and the session's heartbeat (owner 2026-12-07: the server does the
work, the heartbeat only the agent and owner actions, the OS timer only keeps the server up).
  supervise [-Brief [-Full]] [-Json]             # the heartbeat: no section runs; the server's last sweep, a down / late server (re)started
  supervise -Collect [-Json] | -Collect -Sections runs [-Out <dir>: render there + page.html, a worktree's proof]   # the server's calls
  supervise -Ack '<flag start>' [-Reason]
-Collect: one sweep, every section in SECTIONS once (sub-steps gate on sw.within(name): the time budget), auto-fixes (none while a
pause covers product or kit runs), the report, page and ACT wake lines (supervise_tick.update_acts). Section helpers are direct imports (lazy).
Outputs: plain: '=== supervise HH:mm ===', the server line, the brief lines; -Brief: the ACT / WATCH lines (a repeat of the last
beat: its head; -Full: whole) + stderr NEXT= / HEARTBEAT_PROMPT= (when new); -Collect -Json: {at, seconds, summary, flags, report, wake, nextBeat}.
Exit codes: 0 ok · 1 -Ack REFUSED · 2 usage, an old -AutoFix call · 3 -Collect not run (another sweep runs; -Sections: skipped).
Sections: L27-30 helpers · L33-164 context · L167-295 workflows · L298-420 board · L423-534 status · L537-725 tracker ·
  L728-890 QA · L893-931 decisions · L934-987 retro · L990-1033 anomalies · L1036-1238 sweep · L1241-1278 server ·
  L1281-1510 heartbeat
"""
import contextlib, datetime, hashlib, importlib, itertools, json, math, os, re, sys, time, traceback
import os.path as osp

from _kit import config, gate, jsonio, leases, locks, log, paths, proc
from _kit.clock import epoch, stored
from _kit.status import label_names
from bossy.lib import hooks, util
from bossy.lib import supervise_resources as sr
from bossy.lib import supervise_tick as tk
from bossy.lib.util import fparam as param   # a numeric param (registry default, else default or 0)


# ---- helpers: params, stamps, files, other areas' functions

def json_files(name):
    return util.read_json_files(paths.kit_path(name))


# ---- context: one sweep's flags, lines, state and budget
class Sweep:
    """State, budget and collected flags/lines for one supervision sweep."""
    def __init__(self, now, state, auto_fix=False, me='', budget=None, scope=''):
        self.now, self.state, self.auto_fix, self.me, self.scope = now, state, auto_fix, me, scope
        budget = int(param('supervise.sweepBudgetSec')) if budget is None else budget
        self.flags, self.lines, self.ran, self.pending, self.act_sec, self.skipped = [], [], {}, [], {}, []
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
        self.write = False   # sweep(write=True) keeps the state file
        self.failed = set()   # sections that crashed or left out a check: what they had open is unknown, not settled
        self.went, self.hook_secs = set(), {}   # names within() let run; seconds per guard and flags hook

    def within(self, name):
        """Within: time is left: a starved name (skipped last round) runs up to 10 s past the deadline; another one also needs
        its learned cost plus the starved names' cost (at most half the time left)."""
        left = self.deadline - time.time()
        if name in self.starved:
            go = left > -10
        elif name == self.cur:   # a step inside the running section: its cost was charged at its start
            go = left > 0
        else:
            hold = sum(float(self.cost.get(x) or 0) for x in self.starved if x not in (name, self.cur, 'dashboard data') and x not in self.ran)
            go = left > 0 and left >= float(self.cost.get(name) or 0) + min(0.5 * left, hold)
        if not go and name not in self.skipped:
            self.skipped.append(name)
            if self.cur:   # a check inside this section: what it had open is unknown
                self.failed.add(self.cur)
        elif go:
            self.went.add(name)
        return go

    def learn(self):
        """Complete the sweep: update section costs (EWMA 0.3) and return starved items for the next round."""
        for n, s in self.ran.items():
            c = self.cost.get(n)
            self.cost[n] = round(0.7 * float(c) + 0.3 * s if c is not None else s, 2)
        late = [x for x in self.skipped if x not in self.ran]
        kept = [x for x in self.starved if x not in late and x not in self.went and x not in self.ran]
        return {'v': 2, 'cost': {k: v for k, v in self.cost.items() if '.ps1' not in k}, 'starved': late + kept}   # ref-ok: drops the old scripts' call costs

    def left(self):
        return max(5, int(self.deadline - time.time()))

    def phase(self, target):
        """hooks.run calls it before each guard and flags hook ('' ends the last): seconds per hook, for the calls log's sweep line."""
        now, (t, t0) = time.time(), getattr(self, '_phase', ('', 0.0))
        if t:
            self.hook_secs[t.split(':')[-1]] = round(now - t0, 2)
        self._phase = (target, now)
        if self.cur:   # the API ledger names the hook (12-22: 'flags (mr.changes) 60' named no caller)
            os.environ['KIT_API_WHO'] = f"{self.cur}:{target.split(':')[-1]}" if target else self.cur

    def flag(self, level, what, action, **cols):
        from _kit import steps
        if level == 'WATCH' and (wf := steps.step('steps.watch.flags')) != 'on':   # off drops, else INFO
            if wf == 'off':
                return
            level = 'INFO'
        if level == 'ACT' and self.cur:
            self.act_sec[tk.flag_key(what)] = self.cur
        self.flags.append({'level': level, 'what': what, 'action': action, **cols})

    def line(self, s):
        self.lines.append(s)

    def add(self, x):
        """Append a line, flag dict, owner info, build RAM need, or resource row to the sweep result."""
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
        """Run a periodic check detached via supervise_report and return its last finished lines."""
        from bossy.lib import supervise_report as srep
        return list(srep.background_call(name, proc.kit_entry(skill), list(a)) or [])

    def bounded(self, skill, a, start=True):
        """Start a check in the background and return its last finished run's lines: no call can use up the sweep's budget."""
        from bossy.lib import supervise_report as srep
        entry = proc.kit_entry(skill)
        name = ' '.join([osp.basename(entry)] + list(a[:2]))
        cost = float(self.cost.get(name) or 0)

        def learn(s):
            self.cost[name] = round(0.7 * cost + 0.3 * s, 2)
        return list(srep.background_call(name, entry, list(a), learn, cost, start) or [])


def mark_left(e, as_='crashed', guess=False, gone=False):
    """Update-BoardEntry: status left + <as_> stamp -> True. Never `finished` for an open work unit (guess: nor an open checkpoint): the row
    stays, is cut (crashed) after its two silent hours or with its session, and is offered at the next start. gone: its session process is (board.set_crashed heals
    that mark alone when the process runs after all)."""
    from _kit import work
    from bossy.lib import units
    if units.landed(e):   # evidence, no guess
        work.end(e, done=True)
        as_ = 'finished'
    if as_ == 'finished' and (units.is_open(e) or guess and (ck := units.state(e)) and not ck.get('done')):
        return False
    f = e.get('_file') or osp.join(paths.kit_path('board'), f"{e.get('session')}.json")

    def ch(x):
        x['status'] = 'left'
        x[as_] = stored()
        if gone:
            x['holderGone'] = x[as_]
        return x
    util.update_entry(f, ch)
    return True


def last_activity(tx, entry=None, tool=''):
    from bossy.lib import sessions
    t = sessions.last_activity(tx, entry, tool)
    return epoch(t) if t else 0.0


# ---- workflows: journals of recent runs (L1199-1256)
def sec_workflows(sw):
    """Collect active and recently finished workflow journals and flag stale or error states."""
    from _kit import status as kstatus
    from bossy.lib import launch, outcomes
    from bossy.lib import supervise_stats as sstats
    from bossy.lib import supervise_report as srep
    st = sw.state
    st.setdefault('quietRuns', {})
    st.setdefault('closedRuns', {})
    dirs = sorted(kstatus.recent_workflow_dirs(sw.scope) or [], key=lambda d: osp.getmtime(d), reverse=True)
    sw.wf_dirs = dirs
    finished = finished_runs()
    lnch = json_files('launches')
    sw.paused_runs = [l.get('runId') for l in lnch if l.get('paused') and l.get('runId') and not l.get('completed')]
    names = [osp.basename(d) for d in dirs]
    if not sw.scope:   # -Session sees only its own runs
        for q in (st['quietRuns'], st['closedRuns']):
            for k in [k for k in q if k not in names]:
                q.pop(k)
    collisions, dec_loops = [], []
    area_key = outcomes.area_key
    for w in dirs:
        name, j = osp.basename(w), osp.join(w, 'journal.jsonl')
        if not osp.exists(j):
            continue
        ev = list(jsonio.read_jsonl(j))   # a torn line (a write in progress) is skipped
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
        if name in finished:   # launch -Done closed it: its decision loop is no longer the coordinator's
            continue
        wrec = list(kstatus.workflow_records(w, ev, lnch) or [])
        wsc = next((str(r.get('script')) for r in wrec if r.get('script')), '')
        whose = {'run': next((n for r in wrec if (n := r.get('run') or launch.launch_run_name(r.get('args')))), name)}
        dec_loops += [{**c, 'cols': {**(c.get('cols') or {}), 'gate': whose}} for c in outcomes.decision_loops(ev, w) or []]
        done = any(e.get('type') in ('finished', 'completed', 'done') for e in ev)
        if not done and wsc:
            quiet = 10 if any(util.holder_alive(r) is True for r in wrec) else 2
            done = bool(sr.journal_finished(w, osp.basename(wsc), quiet))
        if not done and sw.auto_fix and not st['closedRuns'].get(name) and kstatus.run_closeable(w, wrec, ev, sw.dt) and sw.within('run records'):
            st['closedRuns'][name] = stored(sw.now)
            sw.background(f'launch -Done {name}', 'bossy', ['launch', '-Done', '-RunId', name])
            sw.flag('INFO', f'auto-fixed: run {name} went quiet with no end record: its launch record closes in the background', 'Nothing to do.')
            continue
        if not done and kstatus.workflow_stop(w, wrec):
            continue   # stopped (TaskStop, restart)
        if done and sw.auto_fix and not st['closedRuns'].get(name) and sw.within('run records'):
            st['closedRuns'][name] = stored(sw.now)
            sw.background(f'launch -Done {name}', 'bossy', ['launch', '-Done', '-RunId', name])
            sw.flag('INFO', f'auto-fixed: run {name} finished: its launch record closes in the background', 'Nothing to do.')
        silent_h = (sw.now - osp.getmtime(j)) / 3600
        if done and silent_h > 2:
            continue
        if not done:
            srun = sstats.silent_run(name, silent_h, st['quietRuns'], sw.dt) or {}
            if srun.get('flag'):
                sw.flag(srun['flag']['level'], srun['flag']['what'], srun['flag']['action'], gate=whose)
            if srun.get('skip'):
                continue
        lb = {s.get('agentId'): re.sub(srep.RETRY_RX, '', str(s.get('label') or '')) for s in started}
        ok_s = {lb.get(k) for k in res}
        for fs in (e for e in ev if e.get('type') == 'failed'):
            fl = lb.get(fs.get('agentId'))
            if fl and fl not in ok_s:
                sw.flag('ACT', f'step failed: run {name} step {fl}', f'Redo: bossy.py report -Run {name}', gate=whose)
        running = list(srep.running_now(started, list(res), wrec) or [])
        if not done:
            sw.wf_open += 1
            for pf in outcomes.plan_flags(wrec):
                sw.flag('WATCH', pf['what'], pf['action'], **pf['cols'])
        if name not in sw.paused_runs:
            sw.run_total += len(running)
        errs = sum(1 for r in res.values() if isinstance(r.get('result'), dict) and r['result'].get('error'))
        sw.tool_err += errs
        if errs:
            sw.err_run = name
        sw.line(f"workflow {name}: {len(label_of)} agents, {len(res)} finished, {len(running)} running{' (complete)' if done else ''}")
        if sw.auto_fix and running and any(re.match(r'^(build|review|fix):', str(s.get('label') or '')) for s in started) and sw.within('wave reports'):
            background_flags(sw, sw.bounded('bossy', ['report', '-Run', name]))
        for a in running:
            act = last_activity(osp.join(w, f"agent-{a.get('agentId')}.jsonl"))
            idle = int((sw.now - act) / 60) if act else -1
            sw.line(f"  {str(a.get('label')):<18} idle {idle} min")
            if 0 <= idle < sw.idle_min:
                sw.live_labels.append(a.get('label'))
            sw.running_labels.append(a.get('label'))
            sw.wf_agents.append({'label': a.get('label'), 'agentId': a.get('agentId'), 'dir': w})
        no_mrs = sr.no_mrs
        for aid, r in res.items():
            label = label_of.get(aid, '')
            rr = r.get('result') if isinstance(r.get('result'), dict) else {}
            summ = str(rr.get('summary') or '') + str(rr.get('error') or '')
            mrs = [m for m in (rr.get('mrs') or []) if m]
            shipped = bool(mrs) and all(isinstance(m, dict) and m.get('merged') for m in mrs)
            if running and not shipped and outcomes.test_collision(summ):
                collisions.append({'label': label, 'run': name, 'created': created, 'gate': whose})
            if done and no_mrs(started, list(res.values()), label, rr, summ, None):
                sw.flag('WATCH', f'{label} finished without MRs', 'Resume it (buildy mode resume) unless it was deliberately stopped.', gate=whose, kind='NO MRS', who=f'{label} ({name})', problem='finished without MRs')
    sel = outcomes.select_open_collisions
    for c in sel(collisions, sw.shipped_at):
        sw.flag('ACT', f"{c['label']} in {c['run']} reported a collision/halt", 'Read its result; resume it alone with RESUME_BRIEF after making sure no other writer is active (bossy.py board check).',
                gate=c.get('gate'), kind='COLLISION', who=f"{c['label']} ({c['run']})", problem='reported a collision/halt')
    for c in sel(dec_loops, sw.shipped_at):
        sw.flag('WATCH' if c.get('answered') and not c.get('again') else 'ACT', c['what'], c['action'], **(c.get('cols') or {}))


def finished_runs():
    """Collect completed launch run ids or workflow folders whose launches are all closed."""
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
    """Sweep board entries for dead holders, quiet timeouts, stale heartbeats, and active pauses."""
    entries = json_files('board')
    sw.entries = entries
    from bossy.lib import board, crash_gate, launch, units
    if sw.auto_fix:
        launch.mark_cut()
    for e in entries:
        if board.holder_gone(e, entries):
            if sw.auto_fix:
                mark_left(e, gone=True)
                sw.flag('INFO', f"auto-fixed: board entry {e.get('agent')} ({e.get('run')}) marked left: its session process {e.get('holderPid')} is gone", 'Its work if unfinished: bossy.py start -List.')
            else:
                sw.flag('WATCH', f"board entry {e.get('agent')} ({e.get('run')}): its session process {e.get('holderPid')} is gone", "the server's sweep marks it left (not under a stop of everything); bossy.py start -List lists its work.")
    bm = param('idle.beatMinutes')
    last = epoch((sw.state.get('load') or {}).get('at'))
    if last and sw.now - last > 60 * bm:   # no sweep for a whole beat period: the machine slept, and its agents with it
        sw.state['awakeSince'] = stored(sw.now)
    woke = sw.now - epoch(sw.state.get('awakeSince')) < 60 * bm

    def quiet(e):   # minutes since the beat or the transcript's last write
        x = last_activity(str(e.get('transcript') or ''), e, str(e.get('tool') or ''))
        return (sw.now - (x or epoch(e.get('beat')))) / 60
    live = [e for e in entries if e.get('status') != 'left']
    sw.active = active = [e for e in live if quiet(e) < bm]
    sw.stale = stale = [e for e in live if quiet(e) >= bm and ((sw.now - epoch(e.get('beat'))) / 3600 < 6 or units.is_open(e))]   # open work: also after a night with no sweep
    groups = {}
    for e in active:
        groups.setdefault(f"{e.get('run')}/{e.get('agent')}", []).append(e)
    for name, g in groups.items():
        if len(g) < 2:
            continue
        g.sort(key=lambda x: epoch(x.get('beat')), reverse=True)
        top, old = g[0], g[1:]
        newest = epoch(top.get('beat'))

        def superseded(o):   # 5+ min behind the newest beat, or a quick re-join (beat within 5 s of join, joined within 2 min of it)
            return o.get('run') == top.get('run') and (newest - epoch(o.get('beat')) >= 300 or (epoch(o.get('beat')) - epoch(o.get('joined')) < 5 and abs(epoch(o.get('joined')) - epoch(top.get('joined'))) <= 120))
        if all(superseded(o) for o in old):
            if sw.auto_fix:
                for o in old:
                    mark_left(o)
                sw.flag('INFO', f'auto-fixed: {name} re-joined the board; {len(old)} old entry/entries marked left', 'Nothing to do.')
            else:
                sw.flag('WATCH', f'{name} has {len(g)} board entries but only the newest beats (re-join, not a duplicate)', "The server's sweep tidies the board (not under a stop of everything).")
            continue
        sw.flag('ACT', f'DUPLICATE agent {name} active in {len(g)} sessions', 'Stop the newer copy (TaskStop the resumed task, never the workflow agent); never SendMessage a workflow agent by id.')
    sw.board_active = active
    live_n = {n for l in sw.live_labels for n in label_names(l)}
    run_n = {n for l in sw.running_labels for n in label_names(l)}
    done_n = {n for l in sw.done_labels for n in label_names(l) if n and n not in live_n and n not in run_n}
    sw.live_names = live_n
    labels = list(dict.fromkeys(x for x in sw.running_labels + sw.done_labels if x))
    jsonio.write_atomic(paths.kit_path('live-steps', create=True), json.dumps({'at': stored(sw.now), 'running': sw.running_labels, 'labels': labels}, indent=2), volatile=r'"at":\s*"[^"]*"')
    for s in stale:   # an older result never closes a newer entry
        a = s.get('agent')
        if a in done_n and (not sw.done_at.get(a) or not s.get('joined') or epoch(s.get('joined')) <= sw.done_at[a]) and sw.auto_fix and mark_left(s, 'finished'):
            sw.flag('INFO', f"auto-fixed: board entry {a} ({s.get('run')}) left: its workflow step has a journal result", 'Nothing to do.')
    waits = waiting_tx(sw)   # quiet while its own background command runs (kit tests, the land train): alive
    rest = [s for s in stale if s.get('agent') not in live_n and (s.get('agent') not in done_n or units.is_open(s)) and _norm_tx(s.get('transcript') or '') not in waits]   # a step's result closes no open unit: cut like any quiet one
    calls = set()
    if rest:
        since = datetime.datetime.fromtimestamp(sw.now - 60 * bm, datetime.timezone.utc)
        calls = {r.get('agent') for r in (log.read_log(['calls'], since) or [])}
    for s in (s for s in rest if s.get('agent') not in run_n):   # a running step: STUCK row, never left
        a, run = s.get('agent'), s.get('run')
        sib = [e for e in entries if e.get('run') == run and e.get('session') != s.get('session')]
        mine = min(epoch(e.get('joined')) for e in sib + [s] if e.get('agent') == a)   # a re-join keeps the agent's first join
        first = all(mine <= epoch(e.get('joined')) for e in sib if e.get('agent') != a)   # the run's owner: its reviewers joined and left after it (12-22: 6 live kitties left)
        if sw.auto_fix and run and sib and not first and all(e.get('status') == 'left' for e in sib) and mark_left(s, 'finished', guess=True):
            sw.flag('INFO', f'auto-fixed: board entry {a} ({run}) left: every other agent of its run left', 'Nothing to do.')
            continue
        m = re.match(r'^(.+)-\d+$', str(a or ''))
        if sw.auto_fix and m and any(e.get('agent') == m.group(1) and e.get('run') == run and e.get('status') != 'left' and (sw.now - epoch(e.get('beat'))) / 60 < bm for e in entries) and mark_left(s, 'finished', guess=True):
            sw.flag('INFO', f'auto-fixed: board entry {a} ({run}) left: a stale duplicate of {m.group(1)}, which beats', 'Nothing to do.')
            continue
        if a in calls:
            continue
        if sw.auto_fix and quiet(s) >= 120 and not (woke and util.holder_alive(s) is True):   # just awake again: one beat period to show life
            mark_left(s)
            sw.flag('INFO', f"auto-fixed: board entry {a} ({run}) silent {int((sw.now - epoch(s.get('beat'))) / 60)} min -> marked left", 'Nothing to do.')
    if sw.auto_fix:
        crash_gate.look(sw)   # what was marked is in the ask, its records kept, from now on
    from _kit import stops
    for x in sr.pause_flags(stops.open_holds(), active, sw.run_total) or []:
        sw.flag(x['level'], x['what'], x['action'])
    from bossy.lib import land_train as ka
    from _kit import gate
    try:
        held = (ka._with_main(gate.lock_state).get('held') or {}).get(ka.LAND)
    except Exception:
        held = None
    run = ka.train_state().get('run') or {}
    gone = land_gone(held, entries, sw.now, quiet, lambda d: ka.dir_tests_running(d), proc.pid_alive(run.get('pid'), run.get('start')) if run else False)
    if gone:
        h = held.get('holder')
        to = board.send_to(h) if h != ka.TRAIN_AGENT else ''
        act = ('Restart it: bossy.py land conduct, or free the queue: bossy.py land release -Agent ' + ka.TRAIN_AGENT if h == ka.TRAIN_AGENT
               else f"{f'{to}. Free' if to.startswith('NOT NOW') else f'Wake it ({to}: rebase, kit-tests once, push, land release) or free'} the queue: bossy.py land release -Agent {h} -Session {held.get('session')}")
        sw.flag('ACT', f"LAND HELD by a gone agent: {h} ({held.get('branch')}) holds the kit land queue, not live for {gone} min", act,
                kind='LAND HELD', who=h, age=f'{gone} min', problem='land holder not live')


LAND_GONE_MIN = 5   # owner 2026-12-05: a HELD holder not live this long is woken or released


def land_gone(held, entries, now, quiet, tests_running, train_alive):
    """Minutes the land queue's HELD holder has not been live (>= LAND_GONE_MIN), else None. Live: the train while its conductor
    runs; an agent whose board row (its session, or its RUN-ID after a re-join) beats or writes (quiet(e) < LAND_GONE_MIN) or runs
    kit-tests in its worktree."""
    if not held:
        return None
    from bossy.lib import land_train as ka
    since = (now - epoch(held.get('at'))) / 60
    if held.get('holder') == ka.TRAIN_AGENT:
        q = 0 if train_alive else since
    elif tests_running(held.get('dir')):
        return None
    else:
        mine = [e for e in entries if e.get('status') != 'left' and (e.get('session') == held.get('session') or e.get('agent') == held.get('holder'))]
        q = min([quiet(e) for e in mine] + [since]) if mine else since
    return int(q) if q >= LAND_GONE_MIN else None


# ---- status: rows, memory, guards, storage, guard log (L1305-1329)
def park_paused(sw, rows, leave=None):
    """AF-PARK: a STUCK row (board row or workflow step) of a stopped run (its stop or its launch record says so) is parked
    (board leave -Status parked: shown STOPPED, never STUCK). Runs under a stop too: a display mark, no work touched."""
    import contextlib, io
    from bossy.lib import board
    held = {str(l.get('run')) for l in util.read_json_files(paths.kit_path('launches')) if l.get('run') and not l.get('completed') and (l.get('paused') or l.get('stopped'))}
    leave = leave or (lambda a: board._leave_row(a, board.rows()))
    for r in [r for r in rows if r.get('state') == 'STUCK' and r.get('run')]:
        run = str(r['run'])
        if run not in held and not util.active_pause(run):
            continue
        name = str(r.get('name') or '').split(' (')[0]   # a board row's agent, a step's label name (mark_steps matches it)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = leave({'run': run, 'agent': name, 'status': 'parked', 'reason': 'its run is stopped (the server sweep parked it)', 'force': True})
        if rc == 0:
            r['state'] = 'WAITING'
            r['wait'] = 'paused: its run is stopped'
            sw.flag('INFO', f'auto-fixed: parked {name} ({run}): its run is stopped', "Nothing to do; the owner's start brings it back.")


def _norm_tx(f):
    return osp.normcase(osp.abspath(str(f)))


def waiting_tx(sw):
    """Transcripts with a live shell (started in the background or moved there) or Monitor of their own: a quiet agent waiting for that notice, never finished.
    The last sweep's shells (guards runs later), each still alive now; one started since wrote its transcript: not quiet."""
    return {_norm_tx(s['tx']) for k, s in (sw.state.get('shells') or {}).items() if isinstance(s, dict) and s.get('tx') and not s.get('ended')
            and not s.get('killed') and (at := str(k).split('@'))[0].isdigit() and proc.pid_alive(int(at[0]), at[1] if util.parse_at(''.join(at[1:2])) else None)}   # its start too: the number may be another program's now


def returned(sw, rows):
    """Board entries of a subagent that returned but never left (a turn end, quiet idle.beatMinutes): left, never STUCK. A turn end
    with a live background shell or Monitor of its own waits for that notice (kitty-qwen-bench 12-21: its bench shards ran on)."""
    waits = waiting_tx(sw)
    bm = param('idle.beatMinutes')
    done = {r['session'] for r in rows if r.get('session') and r.get('done') == 'turn complete' and re.search(r'[\\/]subagents[\\/]', str(r.get('tx') or ''))
            and r.get('last') and (sw.now - epoch(r['last'])) / 60 >= bm and _norm_tx(r['tx']) not in waits}
    return [e for e in sw.entries if e.get('session') in done and e.get('status') != 'left']


def sec_status_rows(sw):
    """Gather live agent status rows and emit stuck, QA-question, and left-out flags."""
    from _kit import status as kstatus
    from bossy.lib import supervise_report as srep
    sw.rows = rows = list(srep.status_rows(sw.dt, sw.scope) or [])
    park_paused(sw, rows)
    link = sr.left_out_link if sw.auto_fix else None
    for x in list(sr.stuck_flags(rows, sw.dt, sw.idle_min) or []) + list(sr.qa_question_flags(sw.dt) or []) + list(sr.qa_left_out_flags(sw.dt, link=link) or []):
        sw.add(x)
    for e in returned(sw, rows) if sw.auto_fix else []:
        if mark_left(e, 'finished'):
            sw.flag('INFO', f"auto-fixed: board entry {e.get('agent')} ({e.get('run')}) left: its agent returned", 'Nothing to do.')
    live = kstatus.live_transcripts
    sw.n_act = max(len(sw.active), len(list(live(sw.dt, 10, '*') or [])))


def sec_memory(sw):
    """Record system memory/CPU load, keep-free floor, and recent setting changes."""
    import psutil
    vm = psutil.virtual_memory()
    tot, avail = vm.total / 2 ** 30, vm.available / 2 ** 30
    sw.pct = pct = int(100 * (1 - avail / tot))
    sw.mem = {'TotalGB': round(tot, 2), 'AvailGB': round(avail, 2), 'CommitFreeGB': gate.sys_mem().get('CommitFreeGB')}
    sw.line(f"memory: {pct}% used, {round(avail, 1)} GB available{gate.commit_low(sw.mem)}")
    sw.state['load'] = {'at': stored(sw.now), 'availGB': round(avail, 2), 'cpu': psutil.cpu_percent(interval=None), 'agents': sw.n_act + len(sw.wf_agents)}
    sw.keep_free = gate.keep_free_gb({'TotalGB': tot})
    since = epoch(sw.state.get('settingsSeen')) or sw.now - 3600
    from _kit import params
    sw.owner_info = list(params.changes(datetime.datetime.fromtimestamp(since, datetime.timezone.utc)) or [])
    if sw.auto_fix:
        sw.state['settingsSeen'] = stored(sw.now)


def sec_guards(sw):
    """Machine guards first (build gate, cache flush, phones, QA seats, shells), then the RAM ACT."""
    for x in hooks.run('supervise_guard', sweep=sw, auto_fix=sw.auto_fix, sw=sw):
        sw.add(x)
    sw.phase('')
    if sw.pct >= int(config.setting('supervise.ramActPct', 90) or 90):
        sw.flag('ACT', f'RAM {sw.pct}% used{gate.commit_low(sw.mem, math.inf)}', 'Hold new launches; run bossy.py cleanup; check for orphaned java/node/chrome from finished agents.')


def sec_storage(sw):
    """Run the storage health check and record any output or WATCH flag."""
    from bossy.lib import storage
    try:
        for x in storage.storage_round() or []:
            sw.add(x)
    except Exception as e:
        sw.flag('WATCH', f'storage round failed: {e}', 'bossy.py storage')


def sec_guard_log(sw):
    """Flag excessive guard denials, timeouts, or guard crashes from the last beat."""
    since = datetime.datetime.fromtimestamp(sw.now - 3600, datetime.timezone.utc)
    rows = list(log.read_log(['guard'], since) or [])
    blocks = [r for r in rows if r.get('event') == 'deny']
    if len(blocks) >= 3:
        from collections import Counter
        who = sr.wasted_trips(blocks, sw.rows)
        top = ', '.join(f'{r} {n}' for r, n in Counter(sr.guard_rule(b.get('why')) for b in blocks).most_common(3))
        sw.flag('WATCH', f'guard blocked {len(blocks)} commands in the last hour ({top}): wasted round trips {who}', 'bossy.py audit -Since 1h -Stream guard lists them, each with its [rule]; a repeating rule: kitty fixes its hint or a script default (a lesson only when no code can).', kind='GUARD', who=who, problem=f'{len(blocks)} commands blocked in the last hour ({top})')
    beat = 60 * max(20.0, 1.25 * leases.sweep_minutes())
    recent = [r for r in rows if epoch(r.get('at')) >= sw.now - beat]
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
    (r'^NEEDS CANCEL ', 'ACT', None, "The owner's no stands, but the host keeps this merge set to go when green: cancel it on the MR now (each round tries again)."),
    (r'^NEEDS REVIEW \S+: ', 'ACT', None, 'It changed after its merge was scheduled: review it as it is now, then devtools.py merge (records the new head).'),
    (r'^HOLD \S+: no MR CI', 'ACT', None, 'Nothing merges it by itself: run devtools.py merge from its worktree (it reads the local proof of the head).'),
    (r'^HOLD \S+: its checks are green, the host did not merge it', 'ACT', None, 'Its checks are green and the host said no: read the reason in the line, put it right, then run devtools.py merge from its worktree.'),
    (r'^HOLD \S+: its change was taken out by ', 'ACT', None, 'Its merged change was reverted: build it again as a new MR of this task, or close the task; it goes on once a newer MR of it merged.'),
    (r'^HOLD \S+: (?:its (?:MRs were|status was) not read|.* could not be read, so)', 'WATCH', None, 'One lost read mends itself. It repeats: check the host or tracker login and trackerRepos (kit.local.json).'),
    (r'^HOLD \S+: it is in conflict with ', 'ACT', None, 'Nothing merges it until it is rebased: resume its agent (or start one) to bring the branch up to date, then devtools.py merge.'),
    (r'^HOLD \S+: its only MRs are closed and ignored', 'WATCH', None, 'Nothing moves this task: add its new MR (bossy.py track add), or remove the closed one (the command in the line).'),
    (r'^MERGE-AFTER (?!.*(?: : | · )(?:MERGED|SCHEDULED|WAIT)(?: · |$)).*(?: : no checkout at |\btimed out after\b|\b(?:NOT_MERGED|CONFLICT|PIPELINE_FAILED|HELD)\b)', 'ACT', None, 'The MR that waited for this merge was not merged: read the reason in the line, put it right, then run devtools.py merge from its worktree.'),
    (r'^HOLD', 'INFO', None, 'Merge/promotion waits for the review or fix round; it resumes by itself.'),
    (r'^DANGLING ', 'ACT', None, 'Its fix was sent to a run that is gone: nobody works on it. Send it again (the command in the line).'),
    (r'^BADREF ', 'ACT', None, 'This task cannot move until the reference is right: the commands are in the line.'),
    (r'^re-armed .*: FAILED', 'ACT', None, 'Nothing merges it now: look at the MR, then run devtools.py merge from its worktree.'),
    (r'^ATTENTION \S+: could not set status', 'ACT', None, 'MRs merged, the tracker refused the status (track retries each round): check auth and tracker.statuses (python -X utf8 {dev} tracker view <id>), or set it by hand.'),
    (r'^ATTENTION \S+: MRs merged, task id not readable', 'ACT', None, 'Re-track its MRs under the native id: track add -Task <id> -Mrs <refs>; track remove -Task <key> -Mrs <refs>.'),
    (r'^ATTENTION .*no testing-doc link', 'ACT', None, 'Add the testing doc links to the task: python -X utf8 <kit>/kitlib/crafty/devtools.py finish <id> <testing doc> --ai <ai doc> (the description\'s links block).'),
]
TRACK_TROUBLE = r'\bWARNING\b|\bFAILED\b|\bfailed:|(?<!\d )\bfailed,|\bcould (?:not|NOT)\b'   # a line no rule knows that still tells of something not done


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
    for e in (e for e in sw.entries if e.get('status') != 'left' and (sw.now - epoch(e.get('beat'))) / 60 < 30):
        for w in e.get('worktrees') or []:
            for wp in ([str(w)] if osp.isabs(str(w)) else [osp.join(r, str(w)) for r in (c.worktree_roots or [])]):
                if osp.isdir(wp) and proc.run_exe('git', ['-C', wp, 'branch', '--show-current'], timeout=10).out.strip() == src:   # param-ok: hang bound
                    return e.get('agent')
    return None


def track_flag(sw, l):
    """Translate a track run output line into a supervise ACT/WATCH/INFO flag."""
    dev = sr.kit_cmd_text('crafty')
    whose = {'gate': {'task': t[1]}} if (t := re.match(r'(?:ATTENTION|HOLD) ([^\s:]+)', l)) else {}
    for rx, lvl, pre, act in TRACK_RULES:
        if re.match(rx, l):
            sw.flag(lvl, f'{pre or ""}{l}', act.format(dev=dev), **whose)
            return
    m = re.match(r'^ATTENTION .* (?P<repo>[\w./-]+)!(?P<iid>\d+) opened \((conflict|pipeline \w+)\)', l)
    owner = _owner_of(sw, m.group('repo'), m.group('iid')) if m else None
    if owner:
        sw.flag('INFO', f'{l} - being handled by {owner}', 'An active agent has that MR branch checked out; re-check next round.')
    elif l.startswith('ATTENTION'):
        sw.flag('ACT', l, 'A tracked MR failed its pipeline, was closed or conflicts (a sibling changed the same lines): get it fixed or rebased (resume its agent with RESUME_BRIEF).', **whose)
    elif re.search(TRACK_TROUBLE, l):
        sw.flag('WATCH', f'track: {l}', 'The next round tries again. It repeats: do what the line names, or read bossy.py track run -Detail.', **whose)


def tracking():
    return jsonio.read_tracking()


def track_skip(tasks):
    """A filter of track run lines: a held promotion's LAG / doc line, a stale doc ATTENTION, and the LAG of a task track has
    closed since (the background result can be an older run's)."""
    from crafty.lib import task_items
    held = [t.get('task') for t in tasks.values() if isinstance(t, dict) and t.get('holdPromotion') and not t.get('done')]
    done = {x for k, t in tasks.items() if isinstance(t, dict) and t.get('done') for x in (k, t.get('task')) if x}
    return lambda l: (task_items.held_line(l, held) or l.startswith('LAG ') and task_items.held_line(l, done)
                      or task_items.track_line_stale(l))


def background_flags(sw, lines):
    """A background check's lines; the launcher's own WATCH lines (hung, failed, no output) become flags."""
    from bossy.lib.supervise_report import BACK_AGAIN
    own = [l for l in lines if l.startswith('WATCH background ')]
    for l in own:
        sw.flag('WATCH', l[6:], BACK_AGAIN)
    return [l for l in lines if l not in own]


def sec_tracker_checks(sw):
    """Run bounded track/outbox checks, clean up stale rows, and schedule periodic maintenance."""
    from bossy.lib import kit_admin, outcomes
    due = sw.within('kit lint') and outcomes.upkeep_due()   # live-clone pull + kit lint in every sweep (owner 2026-12-10): no lease held; its file holds the result
    if due and (sw.auto_fix or due == 'lint'):   # a held pull retries each sweep
        background_flags(sw, sw.bounded('bossy', ['upkeep'] + (['-PullOnly'] if due == 'pull' else []) + ([] if sw.auto_fix else ['-NoPull'])))
    for l in outcomes.upkeep_alarms():
        sw.flag('WATCH', l[6:], 'Fix it (lint: python -X utf8 kitbag.py lint lists the problems), then python -X utf8 bossy.py upkeep clears this flag.')
    if not sw.auto_fix:
        return
    skip = track_skip(tracking().get('tasks') or {})
    for l in background_flags(sw, sw.bounded('bossy', ['track', 'run', '-Detail'])):   # the last background result
        if not skip(l):
            track_flag(sw, l)
    from _kit import tracker
    try:
        outbox = list(tracker.flush_outbox() or [])
    except NotImplementedError:
        outbox = []
    for l in outbox:
        login = 'refused the login' in l
        sw.flag('ACT' if login or l.startswith('GAVE UP') else 'INFO', f'auto-fixed: outbox {l}' if l.startswith('SENT') else f'outbox: {l}',
                'Log in to the tracker again: the queued writes are sent at the next sweep.' if login else 'A tracker write lost to the network: do it by hand (crafty.py tracker).',
                **({'once': True} if l.startswith('GAVE UP') else {}))
    if sw.pct >= int(param('supervise.ramCleanupPct')):
        r = proc.kit_cmd('bossy', 'cleanup', timeout=max(60, min(120, sw.left())))   # a fixed 120 s past the deadline made a 359 s sweep
        if r.timed_out:
            sw.flag('WATCH', f'RAM {sw.pct}%: bossy.py cleanup timed out', 'Run bossy.py cleanup by hand; a repeat: the calls log "cleanup" lines.')
        for l in r.out.splitlines()[:1]:
            sw.flag('INFO', f'auto-fixed: RAM {sw.pct}% -> bossy.py cleanup: {l}', 'Re-check memory next round.')
        for l in [l for l in r.out.splitlines()[1:] if l.startswith('FAILED ')][:3]:
            sw.flag('WATCH', f'cleanup: {l}', 'Run bossy.py cleanup by hand and read its error.')
    elif sw.within('cleanup'):
        background_flags(sw, sw.bounded('bossy', ['cleanup', '-IfDue', '-Quiet']))
    if sw.within('repo sync'):
        background_flags(sw, sw.bounded('crafty', ['wt', 'pool', '-Sync', '-Json']))
    if sw.within('kit tests'):
        weekly = kit_admin.weekly_tests
        for l in weekly(not sw.active and not getattr(sw, 'live_names', None)) or []:
            sw.flag('ACT', l, 'Spawn kitty (kind fix) on the failed checks the log lists.')


def _keep_broken(f):
    """Copy f's bytes to the first free <f>.bad, .bad2, ...: an older copy stays, the same bytes are kept once. OSError: no copy."""
    with open(f, 'rb') as h:
        raw = h.read()
    for n in itertools.count(1):
        to = f"{f}.bad{n if n > 1 else ''}"
        try:
            h = open(to, 'xb')  # noqa: SIM115
        except FileExistsError:
            with open(to, 'rb') as old:
                if old.read() == raw:
                    return
            continue
        try:
            with h:
                h.write(raw)
        except OSError:   # a half copy is none
            with contextlib.suppress(OSError):
                os.remove(to)
            raise
        return


def sec_untracked_mrs(sw):
    """Flag merged owner MRs in configured repos not yet associated with any tracked task."""
    if str(config.conf().tracker_type or '') == 'none':   # was a TrackerType attr no conf has
        return
    def save(um):
        """The tries on disk before the read: a sweep killed in it does not start with the same repo again."""
        if not sw.write:
            return
        try:
            with locks.locked(state_file()):
                s0 = state_to_change()
                if s0 is not None:
                    jsonio.write_atomic(state_file(), jsonio.dumps({**s0, 'untrackedMrs': um}))
        except (OSError, ValueError):   # not saved (held): the read still runs
            pass
    for x in (sr.untracked_mr_flag(sw.state, sw.dt, lambda: sw.within('untracked MRs'), save), sr.unread_mrs_flag(sw.state)):   # one flag or None each
        if x:
            sw.add(x)


def sec_tags(sw):
    """Flag missing branch or title task tags when naming checks are active."""
    from crafty.lib import task_items
    if not task_items.naming_on():
        return
    x = task_items.tag_gap_flag()   # one flag dict or None (a dict iterated gave its keys: supervise crashed)
    if x:
        sw.add(x)


def sec_scope(sw):
    """Emit WATCH flags reported by the scope log check."""
    if not osp.exists(paths.kit_path('scope-log')):
        return
    for w in (l for l in sw.bounded('crafty', ['scope']) if l.startswith('WATCH ')):
        a = w[6:].split(' | ', 1)
        sw.flag('WATCH', a[0], a[1] if len(a) > 1 else '')


# ---- QA: new [Bug] tasks, QA findings Items, failedTesting tasks, scope watch (L1377-1424)
def qa_findings():
    """{task: [QA<n>]} from recent finalize.json records (qa.bugsRecentDays) whose Items no bugbrief or track route took (task state qaBriefed)."""
    from crafty.lib import process_gates as gates
    out = {}
    for fin in gates.qa_run_files('finalize.json', param('qa.bugsRecentDays')):
        for r in (jsonio.read_json(fin) or {}).get('subtasks') or []:
            if isinstance(r, dict) and r.get('id') and r.get('findings'):
                out.setdefault(str(r['id']), []).extend(str(x) for x in r['findings'] if x)
    took = lambda t: set((jsonio.read_state(paths.task_file(t)) or {}).get('qaBriefed') or [])
    return {t: v for t, v in ((t, [x for x in dict.fromkeys(v) if x not in took(t)]) for t, v in out.items()) if v}


def qa_filed_bugs(skip=()):
    """Tasks of the [Bug] ids that recent finalize.json records name (another feature's defect: top-level, under no QA parent)."""
    from _kit import tracker
    from crafty.lib import process_gates as gates
    ids = (b.strip() for fin in gates.qa_run_files('finalize.json', param('qa.bugsRecentDays')) for r in (jsonio.read_json(fin) or {}).get('subtasks') or []
           if isinstance(r, dict) for b in str(r.get('bug') or '').split(','))
    for i in dict.fromkeys(i for i in ids if i and i not in skip):
        with contextlib.suppress(Exception):   # one not read is asked again next sweep
            yield tracker.get_task(i) or {}


def sec_qa_bugs(sw):
    """Flag newly filed QA [Bug] tasks not yet assigned to a dev fix wave."""
    from crafty.lib import process_gates as gates
    from crafty.lib import task_items
    qb = getattr(gates, 'QA_BUGS', None)
    if not qb:
        try:
            gates.start_supervise_prefetch_qa_bugs()
            qb = getattr(gates, 'QA_BUGS', None) or {}
        except Exception as e:
            sw.flag('WATCH', f'QA bug tasks: parents not read: {e}', 'Look at qa-parents.json (cache) and the QA runs; supervise asks again next round.')
            qb = {}
    recent, parents = list(qb.get('recent') or []), list(qb.get('parents') or [])
    tracked = set((tracking().get('tasks') or {}).keys())
    open_runs = {}
    for qr in recent:
        rd, rj = qr.get('dir'), qr.get('j') or {}
        has = lambda c, n, rd=rd: osp.exists(osp.join(rd, c, n))   # noqa: E731
        codes = [str(i.get('code')) for i in rj.get('items') or []]
        if held := [c for c in codes if has(c, 'held.json') and not has(c, 'finalize.json')]:
            sw.flag('WATCH', f"HELD test items of {osp.basename(rd)} never published: {', '.join(held)}",
                    f"Why: {rd}/<code>/held.json. Decide: python -X utf8 {sr.kit_cmd_text('pokey')} retest, or finalize -RunDir '{rd}' -Code <code>.")
        if (sw.now - osp.getmtime(rd)) / 3600 >= 3:
            continue
        left = sum(1 for c in codes if not has(c, 'finalize.json') and not has(c, 'held.json'))
        par = (rj.get('tracker') or {}).get('parent')
        if left and par:
            open_runs[par] = f'{osp.basename(rd)} ({left} item(s) left)'
    from _kit import tracker
    subs_of, is_bug = gates.qa_bug_subtasks, task_items.bug_task
    orch = sr.kit_cmd_text('bossy')
    for tid, f in qa_findings().items():   # QA findings are Items on the tested task (owner 2026-12-18): no subtask to watch
        note = f' (run {open_runs[tid]} is still testing)' if open_runs.get(tid) else ''
        sw.flag('ACT', f"QA findings on {tid} not being fixed{note}: {', '.join(f)}",
                f"ONE wave: python -X utf8 {orch} bugbrief -Task {tid} -Only {','.join(f)} -Agent B-<code> -Repos <repos> -Mandate '<owner words>' (several tasks: -Tasks); "
                f"fixed in a running wave instead: python -X utf8 {orch} track route -From {tid} -To <task | run> -Items {','.join(f)}.", ackNeeds='ref', gate={'task': tid})
    read, told, end = [], set(), min(sw.deadline, time.time() + 20)   # sw.left() never says 0
    for par in ['', *parents]:   # '': the top-level ones
        if not sw.within('QA bug tasks'):
            break
        subs = subs_of(par, min(20.0, sw.left())) if par else list(itertools.takewhile(lambda _: time.time() < end, qa_filed_bugs(tracked)))
        if par and subs is not None:
            read.append(par)
        new = [s for s in subs or [] if is_bug(s) and tracker.status_is(s.get('status'), 'open') and s.get('id') not in tracked | told]
        told.update(s.get('id') for s in new)
        from bossy.lib import crash_gate
        waits = {str(s.get('id')): why for s in new if (why := crash_gate.ask_first(task=str(s.get('id')), once=sw))}
        if waits:
            sw.flag('WATCH', f"{len(waits)} QA bug task(s), their cut fix waits: {', '.join(waits)}", next(iter(waits.values())))
        new = [s for s in new if str(s.get('id')) not in waits]
        if not new:
            continue
        lst = '; '.join(f"{s.get('id')} {str(s.get('name'))[:70]}" for s in new)
        note = f' (run {open_runs[par]} is still testing: later bugs go into the next wave)' if open_runs.get(par) else ''
        sw.flag('ACT', f'{len(new)} new QA bug task(s) not being fixed{note}: {lst}',
                f"ONE wave now: python -X utf8 {orch} bugbrief -Task <id> -Agent B-<code> -Repos <repos> -Mandate '<owner words>' [-Hints ...] per task (brief, tracking, /buildy args), the briefs in one file (a section per agent), one /buildy; fixed in a running wave instead: python -X utf8 {orch} track route -From <id> -To <task | run>.", ackNeeds='ref', gate={'task': par or new[0].get('id')})
    for v in (qb.get('views') or {}).values():   # cut short: no view outlives the sweep
        if v and v['p'].poll() is None:
            proc.kill_tree(v['p'].pid)
    if read:   # a parent not read is asked again next sweep
        def seen(q):
            for p in read:
                if q.get(p):
                    q[p]['seen'] = stored(sw.now)
        gates.update_qa_parents(seen)


def route_failed(sw, ids, route=None):
    """AF-FAILED: a failed-testing task an open launch's brief names (tagged id) -> bossy.py track route -From <id> -To <run>;
    returns the routed ids (their flag is gone: the run's fix wave carries them)."""
    tag = str(config.conf().tracker_tag or '')
    trk = tracking().get('tasks') or {}
    briefs = [(str(l['run']), jsonio.read_text(str(l['args']['brief'])) or '') for l in util.read_json_files(paths.kit_path('launches'))
              if l.get('run') and not (l.get('completed') or l.get('paused') or l.get('stopped')) and not util.active_pause(str(l['run']))
              and osp.isfile(osp.join(paths.kit_path('waves'), f"{l['run']}.json"))   # track route needs the run's wave
              and isinstance(l.get('args'), dict) and l['args'].get('brief') and osp.isfile(str(l['args']['brief']))]
    route = route or (lambda i, run: proc.kit_cmd('bossy', 'track', 'route', '-From', i, '-To', run, timeout=min(120, max(10, sw.left()))))
    out = []
    for i in ids:
        rx = re.compile(rf'(?<![\w-]){re.escape(tag + str(i))}(?![\w-])', re.I)
        run = next((r for r, t in briefs if rx.search(t)), None)
        if run and not (trk.get(i) or {}).get('done') and any(str((x or {}).get('to')) == run for x in (trk.get(i) or {}).get('routes') or []):
            continue   # routed there before and no fix MR came in 24 h: the ACT stays
        if run and not route(i, run).code:
            out.append(i)
            sw.flag('INFO', f'auto-fixed: failed testing {i} routed to run {run} (its brief names it; bossy.py track route)', 'Nothing to do; that run fixes it.')
    return out


def sec_failed_testing(sw):
    """Flag tasks that failed QA testing with no linked fix MR or route."""
    from bossy.lib import track
    from crafty.lib import process_gates as gates
    from crafty.lib import task_items
    ft, ft_at, uw = {}, {}, []
    for fj in gates.qa_run_files('finalize.json', param('qa.bugsRecentDays')) or []:
        fo = jsonio.read_json(fj, {}) or {}
        run, item, mt = osp.basename(osp.dirname(osp.dirname(fj))), osp.basename(osp.dirname(fj)), osp.getmtime(fj)
        for s in (s for s in fo.get('subtasks') or [] if s.get('failedTesting')):
            ft[str(s.get('id'))], ft_at[str(s.get('id'))] = run, mt
        if mt > sw.now - 86400:
            uw += [f"{run}/{item} {w.get('id')} ({w.get('task')}, {w.get('screen')}) on {w.get('env')}" for w in fo.get('watch') or [] if w]
    if uw:
        sw.flag('WATCH', f"{len(uw)} unproven QA finding(s), verify inconclusive, no request named: {'; '.join(uw)}", f"One watchy kind triage per env for the finding's window (its results.json observed); a confirmed defect -> its [Bug]; then supervise -Ack '{len(uw)} unproven QA finding(s), verify inconclusive' -Reason '<triage result>'.")
    trk = tracking().get('tasks') or {}
    fs = sw.state['ftStatus'] = sw.state.get('ftStatus') if isinstance(sw.state.get('ftStatus'), dict) else {}
    for k in [k for k in fs if k not in ft]:
        fs.pop(k)

    def unlinked(i):   # a route whose target brought no fix MR in 24 h is no link either; merged after it: fixed
        o = trk.get(i)
        routes = [r for r in (o or {}).get('routes') or [] if r]
        cond = not o or o.get('done') or (routes and not track.fix_mrs(i, o) and (sw.now - epoch(routes[-1].get('at'))) / 3600 >= 24)
        return cond and not (o and o.get('doneAt') and epoch(o['doneAt']) > ft_at[i])
    ids = [i for i in ft if unlinked(i)]
    ttl = max(15.0, 2 * leases.sweep_minutes())
    from _kit import tracker
    due = [i for i in ids if not fs.get(i) or (sw.now - epoch(fs[i].get('at'))) / 60 >= (360 if tracker.status_is(fs[i].get('st'), 'closed') else ttl)]
    for l in (sw.bounded('crafty', ['tracker', 'statuses', ','.join(due)]) if due else []):
        if l.startswith('WATCH '):
            sw.flag('WATCH', f'failedTesting views: {l[6:]}', 'Check tracker auth: crafty.py tracker view <id>')
            continue
        m = re.match(r'^(\S+) (\S+) (.+)$', l)
        if m and m.group(1) in ids and (not fs.get(m.group(1)) or epoch(m.group(2)) > epoch(fs[m.group(1)].get('at'))):
            fs[m.group(1)] = {'at': m.group(2), 'st': m.group(3)}
    live_ids = list(task_items.failed_live(ids, trk, fs) or [])
    routed = route_failed(sw, live_ids) if sw.auto_fix else []
    from bossy.lib import crash_gate
    waits = {i: why for i in live_ids if i not in routed and (why := crash_gate.ask_first(task=i, once=sw))}
    if waits:
        sw.flag('WATCH', f"{len(waits)} task(s) failed testing, their cut work waits: {', '.join(waits)}", next(iter(waits.values())), kind='FAILED TESTING', who=', '.join(waits))
    back = [f'{i} ({ft[i]})' for i in live_ids if i not in routed and i not in waits]
    if back:
        orch = sr.kit_cmd_text('bossy')
        sw.flag('ACT', f"{len(back)} task(s) failed testing, back to the dev flow, no fix MR linked: {'; '.join(back)}",
                f"Fixed in another task's or run's wave: python -X utf8 {orch} track route -From <id> -To <task | run> [-Items <check ids>] [-Mrs <its fix MRs>], or python -X utf8 {orch} track add -Task <id> -Mrs <fix MRs>; not fixed yet: ONE /buildy mode 'bugfix' for all: python -X utf8 {orch} bugbrief -Task <id> -Agent B-<code> -Repos <repos> -Mandate '<owner words>' per task (reproduce locally first), then launch.",
                kind='FAILED TESTING', who=', '.join(b.split(' ')[0] for b in back), problem=f"no fix MR linked: {'; '.join(back)}", ackNeeds='ref', gate={'task': ','.join(b.split(' ')[0] for b in back)})
    for w in task_items.scope_watch() or []:   # live status names of no role
        sw.flag('WATCH', w['what'], w['action'])


# ---- decisions: ENV-FIX, adapters' flags (L1427-1441)
def pending_decisions():
    """decide list -Pending: the open decision files."""
    return [d for d in json_files('decisions') if d.get('status') == 'pending' and not d.get('answer')]


def sec_decisions(sw):
    """Surface pending ENV-FIX and coordinator decisions as ACT or INFO flags."""
    pd = sorted(pending_decisions(), key=lambda d: epoch(d.get('at')))
    orch = sr.kit_cmd_text('bossy')
    for d in (d for d in pd if d.get('kind') == 'envfix'):
        mins = f"{int((sw.now - epoch(d.get('at'))) / 60)} min"
        sw.flag('ACT', f"ENV-FIX {d.get('id')} waiting {mins} ({d.get('run')}/{d.get('agent')}, item {d.get('item')}): {d.get('question')}",
                f"Fix it (you or kitty kind env: config, paths, a hung train, shared DB repair; never start a service no live lease or person asked for), then python -X utf8 {orch} decide answer -Id {d.get('id')} -By coordinator -Answer 'done: <what you did>' (cannot: 'cannot: <why>')",
                kind='ENV-FIX', who=f"{d.get('agent')} ({d.get('run')}), item {d.get('item')}", age=mins, problem=d.get('question'))
    dd = [d for d in pd if d.get('kind') != 'envfix']
    blk, fyi = [d for d in dd if d.get('blocking') is not False], [d for d in dd if d.get('blocking') is False]
    if blk:
        b = blk[:4]
        mins, q = f"{int((sw.now - epoch(b[0].get('at'))) / 60)} min", ' / '.join(str(x.get('question')) for x in b)
        more = f'; {len(blk) - 4} more next' if len(blk) > 4 else ''
        sw.flag('ACT', f"DECISION {', '.join(str(x.get('id')) for x in b)} (blocking, oldest {mins}{more}): {q}",
                'ONE AskUserQuestion call from bossy.py decide list -Ask -Json (no tool or a missing id: its text); then decide answer -Id <id> -Source askuser per pick'
                + ''.join(f"; {x['id']} is the crash ask: bossy.py start -Ask {x['id']}" for x in b if x.get('units')),
                kind='DECISION', who=', '.join(str(x.get('agent')) for x in b), age=mins, problem=q)
    if fyi:
        sw.flag('WATCH', f"DECISION {len(fyi)} FYI: {', '.join(str(x.get('id')) for x in fyi)}", "In your report: decide list -Fyi; the owner's '1 A, 2 B' -> decide answer per number",
                kind='DECISION FYI', who=', '.join(str(x.get('agent')) for x in fyi), problem=' / '.join(str(x.get('question')) for x in fyi))


def sec_flags(sw):
    """Run the supervise flag hooks and raise a RAM floor ACT when needed."""
    for x in hooks.run('supervise_flags', sweep=sw, auto_fix=sw.auto_fix, sw=sw):
        sw.add(x)
    sw.phase('')
    avail = float(sw.mem.get('AvailGB') or 0)
    if sw.ram_need and sw.mem and (avail < sw.keep_free + sw.ram_need or gate.commit_low(sw.mem, sw.ram_need)):
        big = '; '.join(f"{r['name']} {round(float(r['gb']), 1)} GB" for r in sorted((r for r in sw.res if r.get('gb')), key=lambda r: -float(r['gb']))[:3])
        sw.flag('ACT', f'RAM: {round(avail, 1)} GB free < floor {sw.keep_free} + the largest waiting build {sw.ram_need} GB{gate.commit_low(sw.mem, math.inf)}', f'Free the biggest: {big}')


# ---- retro: budgets, handoffs, run budgets (L1444-1459)
def sec_retro(sw):
    """Flag a retro ACT when enough signals or finished runs accumulate while idle."""
    from bossy.lib import outcomes
    from bossy.lib import budget
    if sw.run_total or sw.wf_open or sw.paused_runs:
        return
    since = outcomes.retro_since()
    since_t = epoch(since) if since else 0.0
    rx = re.compile(r'"label":\s*"(build|test|retest|verify|fix):')
    finished = sum(1 for w in sw.wf_dirs if osp.getmtime(w) > since_t and rx.search(jsonio.read_text(osp.join(w, 'journal.jsonl')) or ''))
    due = outcomes.retro_due(run_finished=bool(finished))
    if due:
        kit = paths.KIT_DIR.replace('\\', '/')
        marg = budget.model_arg() or ''   # None (no override) printed 'None' into the Workflow args
        sw.flag('ACT', f'retro due: {due}, {finished} dev/QA run(s) finished or stopped since, no workflow running',
                f"E10, no owner ask: Workflow({{ scriptPath: '{kit}/workflows/learny.js', args: {{ kitDir: '{kit}'{marg} }} }})")


def sec_handoffs(sw):
    """Update live agent spend and flag overdue token handoffs."""
    from bossy.lib import crash_gate, usage
    usage.update_board_spend(sw.active, paths.kit_path('board'))
    for e in sw.active:
        if e.get('budget') and (e.get('spend') or 0) >= (e.get('handoff') or 0):
            p = f"past its handoff point: {e.get('spend')} of {e.get('handoff')} tokens ({e.get('capBy')})"
            sw.flag('WATCH', f"{e.get('agent')} ({e.get('run')}) {p}", 'It hands off at its next beat; silent 20 min -> stop it, continue fresh (bossy.py start -List).', kind='BUDGET', who=f"{e.get('agent')} ({e.get('run')})", problem=p)
    by_wf = usage.handoff_by_workflow
    for h in usage.handoffs(24, close=sw.auto_fix) or []:
        age = int((sw.now - epoch(h.get('beat'))) / 60)
        if age < 15 or by_wf(h) or crash_gate.ask_first(h.get('agent'), h.get('run') or crash_gate.NO_RUN, once=sw):   # cut before it was taken: asked first
            continue
        sw.flag('ACT', f"HANDOFF {h.get('agent')} ({h.get('run')}) {age} min ago, no fresh agent yet",
                f"Spawn a fresh {h.get('type') or 'agent'} (-Agent {h.get('agent')} -Run {h.get('run')} in its prompt): continue from {h.get('handoffBrief')}",
                gate={'agent': h.get('agent'), 'run': h.get('run') or crash_gate.NO_RUN}, kind='HANDOFF', who=f"{h.get('agent')} ({h.get('run')})", age=f'{age} min', problem='handed off, no fresh agent yet')


def sec_run_budgets(sw):
    """Check recent active run spend against configured budget stopAt thresholds."""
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
    """Detect sudden rises in tool errors or outbox depth compared to the previous sweep."""
    from bossy.lib import supervise_report as srep
    ob = paths.kit_path('outbox')
    waits = [x for x in jsonio.read_jsonl(ob) if isinstance(x, dict)] if osp.exists(ob) else []
    old = min((x for x in waits if x.get('at')), key=lambda x: epoch(x['at']), default={})
    cur = {'toolErrors': sw.tool_err, 'errorRun': sw.err_run, 'outbox': len(waits), 'outboxAge': (sw.now - epoch(old['at'])) / 60 if old else 0, 'outboxWhy': f"{old.get('op')} {old.get('id')}: {old.get('why')}" if old else ''}
    an = srep.anomalies(cur, sw.state.get('anom')) or {}
    for x in an.get('flags') or []:
        sw.flag(x['level'], x['what'], x['action'], **({'once': True} if x.get('once') else {}))
    sw.state['anom'] = an.get('state')


def sec_practice(sw):
    """Plan P2 C3, silent: this beat's host / ci / tracker answers (practice_capture.tap) -> attributed, deduped person events."""
    from bossy.lib import practice_capture
    try:
        practice_capture.poll(sw.now)
    finally:   # a skipped or failed tick: this long-lived process re-reads the state next beat
        practice_capture._KNOWN.clear()


def sec_dashboard(sw):
    """Render the dashboard data files, every sweep, outside its budget (rewrites only when content changes)."""
    d = dict(report(sw), at=datetime.datetime.fromtimestamp(sw.now).astimezone())
    sw.page = sr.write_supervise_html(d, sw.lines, getattr(sw, 'next_line', ''), sw.flags)
    sw.state['pageAt'] = stored(sw.now)


# order = the ps1 sweep's order
SECTIONS = [('workflows', sec_workflows), ('board', sec_board), ('status rows', sec_status_rows), ('memory', sec_memory),
            ('guards', sec_guards), ('storage', sec_storage), ('guard log', sec_guard_log), ('tracker checks', sec_tracker_checks),
            ('untracked MRs', sec_untracked_mrs), ('tags', sec_tags), ('scope', sec_scope), ('QA bug tasks', sec_qa_bugs),
            ('failedTesting tasks', sec_failed_testing), ('decisions', sec_decisions), ('flags', sec_flags),
            ('retro', sec_retro), ('handoffs', sec_handoffs), ('run budgets', sec_run_budgets), ('anomalies', sec_anomalies),
            ('practice', sec_practice)]
FIRST = ('workflows', 'board', 'status rows', 'memory')   # the others read their rows, labels and memory


def due_sections(starved):
    """SECTIONS with those skipped last round right after FIRST; flags reads the guards' rows, practice reads the whole beat's answers (last)."""
    early = {*FIRST, *starved, *(['guards'] if 'flags' in starved else [])} - {'practice'}
    return sorted(SECTIONS, key=lambda s: (s[0] not in FIRST, s[0] not in early))


# ---- sweep: prefetch, due sections once, acks, ACT wake, state (L1190-1196, L1465-1479)
def state_file():
    return paths.kit_path('supervise-state', create=True)


def state_to_change():
    """The state for a writer that holds its lock. Broken: a copy beside it, then {}. None: do not write over it (in use just now, or no copy could be kept)."""
    f = state_file()
    t = jsonio.read_text(f)
    if t is None:
        return None if os.path.exists(f) else {}
    s = jsonio.loads_or_text(t or '{}')
    if isinstance(s, dict):
        return s
    try:
        _keep_broken(f)
        return {}
    except OSError as e:
        log.write_log('calls', 'state-bad', {'file': f, 'error': f'broken, and no copy of it could be kept: {e}'})
        return None


def report(sw):
    return {'rows': sw.rows, 'at': stored(sw.now), 'mem': sw.mem, 'keepFree': sw.keep_free, 'resources': sw.res, 'shells': sw.shell_rows, 'flags': sw.flags, 'info': sw.owner_info}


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
        log.write_log('calls', 'section-failed', {'section': name, 'error': f'{type(e).__name__}: {e}', 'stack': traceback.format_exc()[-3000:]})
        sw.failed.add(name)
        sw.flag('WATCH', f'{name} section failed: {type(e).__name__}: {e}', "Fix kitlib/bossy/lib/supervise.py (the calls log's section-failed line has the stack).")
    os.environ.pop('KIT_API_WHO', None)
    sw.ran[name] = round(time.time() - t0, 2)
    sw.cur = ''


def _keep_others(st, s1, now):
    """The keys other processes write (-Ack: acks 24 h, known refs MRs 2 d / noise 30 d; the heartbeat: coordAt, briefSeen) from s1, the file's copy."""
    if 'briefSeen' in s1:   # the -Brief beat's last lines, written during the sweep
        st['briefSeen'] = s1['briefSeen']
    else:   # taken out during the sweep: the session was compacted, its lines are not known any more
        st.pop('briefSeen', None)
    st['onceSeen'] = {k: v for k, v in (s1.get('onceSeen') or {}).items() if now - v < 86400}
    st['known'] = {r: v for r, v in (s1.get('known') or {}).items() if (now - epoch(v)) / 86400 < (30 if str(r).startswith('noise:') else 2)}
    st['acks'] = {k: v for k, v in (s1.get('acks') or {}).items() if (now - epoch((v or {}).get('at'))) / 3600 < 24}
    if epoch(s1.get('coordAt')) > epoch(st.get('coordAt')):   # the session's heartbeat beat during the sweep
        st['coordAt'] = s1['coordAt']


def _hold_once(sw):
    """An alarm only one sweep can see (cols once=True) stays a flag until a -Brief has printed it (onceSeen), a day at most."""
    st, on = sw.state, {f['what'] for f in sw.flags}
    held = {k: v for k, v in (st.get('once') or {}).items() if sw.now - v['at'] < 86400 and st['onceSeen'].get(k, 0) <= v['at']}
    sw.flags += [{k: v for k, v in f.items() if k != 'at'} for what, f in held.items() if what not in on]
    st['once'] = held | {f['what']: {'level': f['level'], 'what': f['what'], 'action': f['action'], 'once': True, 'at': sw.now} for f in sw.flags if f.get('once') and f['what'] in on}


def _acks(sw):
    """Re-read the state (an -Ack during the sweep), age and filter the flags."""
    from bossy.lib import supervise_report as srep
    st = sw.state
    with locks.locked(state_file()):   # as in sweep(): an empty read showed every acked flag again
        s1 = jsonio.read_json(state_file(), {}) or {}
    _keep_others(st, s1, sw.now)
    _hold_once(sw)
    sr.set_flag_age(sw.flags, st, sw.dt)
    st['lastFlags'] = [{k: f.get(k) for k in ('level', 'what', 'action', 'kind', 'who', 'problem', 'red', 'ackNeeds', 'group')} | {'refs': [r for r in f.get('refs') or [] if r]} for f in sw.flags if f['level'] != 'INFO']
    sw.flags = list(srep.select_flags(sw.flags, st['acks'], sw.dt) or [])


def sweep(auto_fix=False, write=True, budget=None):
    """One process, each section once. Returns the Sweep (flags, lines, wake lines in .wake)."""
    from _kit import status as kstatus
    now = time.time()
    with locks.locked(state_file()):   # a read during a beat's or an ack's replace gave {}: the sweep then wrote the state over with its few keys
        state = jsonio.read_json(state_file(), {}) or {}
    sw = Sweep(now, state, auto_fix, budget=budget)
    sw.write = write
    sr._PROCS.clear()
    try:
        from bossy.lib import supervise_stats as sstats
        sstats._SNAP.update(at=0.0, rows=None)
    except Exception:
        pass
    kstatus.sweep_memo()
    try:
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
        return _finish(sw, state, now, write)
    finally:
        kstatus.end_sweep_memo()


def _beat(sw, auto_fix):
    """The beat's prefetch and due sections."""
    os.environ['KIT_API_WHO'] = 'prefetch'
    hooks.run('supervise_prefetch', sweep=sw, sw=sw)   # slow children start now, their sections read them
    sw.phase('')
    if sw.within('budget usage'):
        _run(sw, 'budget usage', lambda s: background_flags(s, s.bounded('bossy', ['budget', '-Usage'])))
    if auto_fix and sw.within('param learn'):
        try:
            from _kit import params
            for x in params.learn(due=True, deadline=time.time() + 3) or []:
                sw.flag(x['level'], x['what'], x['action'])
        except Exception as e:
            sw.flag('WATCH', f'param learn failed: {e}', 'Look at .state/params.json (bossy.py param show).')
    for name, f in due_sections(sw.starved):
        _run(sw, name, f, force=name == 'decisions')   # local files, 0.03 s: what waits for the owner is never left out
    late = [s for s in sw.skipped if s not in sw.ran]
    sw.flags += list(tk.kept_acts(sw.state, {*late, *sw.failed}, sw.flags))
    if late:
        slow = ', '.join(f'{k} {v:.0f} s' for k, v in sorted(sw.ran.items(), key=lambda kv: -kv[1])[:3])
        sw.flag('WATCH', f"sweep hit its {sw.budget} s budget: skipped {', '.join(late)}; slowest: {slow}",
                'Partial result: the skipped sections go first next round; a repeat: speed up the slowest (calls log "sweep" lines).')
    if sw.pending:
        sw.line(f"pending port: {', '.join(sw.pending)}")


def _finish(sw, state, now, write):
    """ACT wake lines, next beat, the page, state and log."""
    from bossy.lib import crash_gate
    crash_gate.gate_flags(sw.flags, sw)   # every section's and hook's start lines, before one is stored or wakes anybody; what prints a stored one asks again
    gone = {o.get('section') for o in (state.get('wake') or {}).values()} - {n for n, _ in SECTIONS}   # no such section any more: settled
    due = tk.update_acts(state, sw.flags, now, set(sw.ran) - sw.failed | gone, sw.act_sec, param('supervise.ownerRecheckHours'))
    sw.wake = [tk.act_line(f) for f in due]
    for k in ('heavyAt', 'tiers', 'acts', 'actSec', 'lastAct'):   # marks no code reads any more
        state.pop(k, None)
    state['report'] = {'at': stored(now)}
    sw.n, sw.why = next_beat(sw)
    state['nextBeat'] = sw.n
    sw.next_line = f'NEXT {sw.n} min ({sw.why})'
    sw.line(f'sweep: {int(time.time() - now)} s')
    if write:
        p0 = state.get('pageAt')
        _run(sw, 'dashboard data', sec_dashboard, force=True)
        if state.get('pageAt') == p0 and 'dashboard data' not in sw.skipped:   # failed (its WATCH is in the flags): logged, starved
            sw.skipped.append('dashboard data')
            sw.ran.pop('dashboard data', None)
    state['sweep'] = sw.learn()
    if write:   # the collector's gather is not a sweep
        pg = sys.modules.get('crafty.lib.process_gates')   # its API_TOP: this beat's top API callers
        log.write_log('calls', 'sweep', {'secs': {k: v for k, v in sw.ran.items() if v >= 0.5}, 'hooks': {k: v for k, v in sw.hook_secs.items() if v >= 2},
                                         'skipped': [s for s in sw.skipped if s not in sw.ran], 'api': list(getattr(pg, 'API_TOP', []))})
        with locks.locked(state_file()):   # the heartbeat's and -Ack's lock: their writes during the sweep stay
            s1 = state_to_change()
            if s1 is not None:
                _keep_others(state, s1, time.time())
                due = tk.rings(state, sw.flags, now, _fix_runs(), param('supervise.ownerRecheckHours'))
                jsonio.write_atomic(state_file(), jsonio.dumps(state))
                from _kit import wake
                for k, line in due:   # after the save: a sweep cut here never rings twice; the safety beat lists what is open
                    wake.post('coordinator', 'sweep', None, line, key=k)
    return sw


def _fix_runs():
    """(flag) -> True: a live agent or an open landing job already has the fix of this task clock or orphan."""
    from bossy.lib import board, land_jobs
    on = {str(e.get('agent')) for e in board.rows() if e.get('status') not in ('left', 'crashed') and leases.holder_alive(e) is not False}
    jobs = land_jobs.jobs('open')
    on |= {str(j.get('agent')) for j in jobs}
    brs = {str(j.get('branch')) for j in jobs}

    def busy(f):
        g = f.get('gate') or {}
        return f.get('kind') in ('ORPHAN', 'TASK CLOCK') and (g.get('agent') in on or g.get('branch') in brs)
    return busy


def next_beat(sw):
    """Return the next suggested heartbeat interval in minutes and the triggering reason."""
    base = leases.sweep_minutes()
    fresh = [f for f in sw.flags if f['level'] == 'ACT' and tk.act_line(f) in sw.wake]
    since = datetime.datetime.fromtimestamp(sw.now - 7200, datetime.timezone.utc)
    fails = 0
    for b in sorted((r for r in log.read_log(['builds'], since) or [] if r.get('event') == 'end'), key=lambda r: epoch(r.get('at')), reverse=True):
        if not int(b.get('code') or 0):
            break
        fails += 1
    nx = leases.next_beat(float(sw.state.get('nextBeat') or base), base, len(fresh), sum(1 for f in fresh if f['what'].startswith('ENV-FIX')),
                          any(f['level'] != 'INFO' and f['what'].startswith('disk ') for f in sw.flags), fails, sw.n_act + len(sw.wf_agents),
                          len(sw.live_labels) + sw.n_act, sw.run_total)
    return int(nx['min']), str(nx['why'])


# ---- server: the dashboard server's sweep (kitbag_serve.py collector: supervise -Collect every dashboard.collectSec)
def server_sweep(json_=False):
    """Every section, fixes unless a stop covers everything (then flags only), the report for the heartbeat and the page.
    One at a time machine-wide (<cache>/supervise-sweep.lock, freed by the OS when its holder ends): an old server's orphaned
    child still sweeping -> exit 3."""
    from _kit import locks
    lk = osp.join(paths.kit_path('cache', create=True), 'supervise-sweep.lock')
    mac = sys.platform == 'darwin'   # try_hold is a create-new file there: removed below, 900 s (> the server's 600 s limit) = stale
    fd = locks.try_lock(lk, stale=900) if mac else locks.try_hold(lk)   # param-ok: stale-lock bound (its comment)
    if fd is None:
        print('skipped: another sweep runs')
        return 3
    try:
        return _server_sweep(json_)
    finally:
        os.close(fd)
        if mac:
            try:
                os.remove(lk)
            except OSError:
                pass


def _server_sweep(json_):
    from bossy.lib import supervise_report as srep
    now = time.time()
    p = util.active_pause('') or util.active_pause('kit-sweep')
    os.environ['KIT_NET_TIMEOUT_SEC'], os.environ['KIT_NET_TRIES'] = '20', '2'
    sw = sweep(auto_fix=not p)
    if p:
        sw.line(f"stopped ({p.get('reason') or ''}): flags only, no fixes")
    srep.write_supervise_report(report(sw), sw.lines, sw.next_line)
    if json_:
        print(json.dumps({'at': stored(now), 'seconds': int(time.time() - now), 'summary': sw.lines, 'flags': sw.flags, 'report': report(sw),
                          'wake': sw.wake, 'nextBeat': {'min': sw.n, 'why': sw.why}}, ensure_ascii=False, indent=2, default=str))
    else:
        print(f'ok: {sw.lines[-1]}{f"; {len(sw.wake)} ACT woke" if sw.wake else ""}')
    return 0


# ---- heartbeat: the session's beat reads the server's sweep; no section runs here
def ensure_server():
    """kitbag.py serve ensure: 'UP <url>', or the server started / restarted (down, or its sweep late) and why."""
    r = proc.kit_script('bossy/kitbag.py', 'serve', 'ensure', timeout=60)   # param-ok: hang bound
    return (r.out.strip().splitlines() or [r.err.strip() or f'exit {r.code}'])[-1]


def last_report():
    """The server's last sweep: supervise-report.json (its flags, at, next) or {}."""
    from bossy.lib import dash_live
    pj = osp.splitext(paths.kit_path('supervise-report', create=True))[0] + '.json'
    return dash_live.read_dash_json(pj) or {}


def owner_flags_now(j, now=None):
    """The last sweep with flags settled since dropped: DECISION / ENV-FIX lines rebuilt from the pending records, a SETTINGS line the
    settings check no longer gives, a STUCK board row left or step of a run launch -Done closed since (all land between sweeps, up to 15 min apart)."""
    fl = j.get('flags') or []
    dec = [f for f in fl if re.match(r'(DECISION|ENV-FIX) ', str(f.get('what') or ''))]
    st = [f for f in fl if str(f.get('what') or '').startswith('SETTINGS ')]
    drop, fresh = [], None
    if dec:   # rebuilt, not filtered: a line naming answered ids next to open ones ('4 more next') stayed whole
        fresh = Sweep(now or time.time(), {})
        sec_decisions(fresh)
        from bossy.lib import supervise_report as srep
        acks = (jsonio.read_json(state_file(), {}) or {}).get('acks') or {}   # the sweep's ack filter: an acked line stays hidden
        own = {id(f) for f in fresh.flags}
        fresh.flags = [f for f in srep.select_flags(fresh.flags, acks, fresh.dt) or [] if id(f) in own]   # its added 'N hidden' line: the report has one
        drop += dec
    from bossy.lib import kit_admin
    if st and not kit_admin._in_worktree():   # a worktree reads no layers: its empty answer proves nothing
        now = {str(x.get('what')) for x in kit_admin.supervise_flags_settings(False) or []}
        drop += [f for f in st if str(f.get('what')) not in now]
    stuck, at = [f for f in fl if f.get('kind') == 'STUCK' and f.get('run')], epoch(j.get('at'))
    if stuck and at:   # a board row left since the sweep (launch -Done, board leave, idle release); a step of a run -Done closed
        open_rows = {(str(e.get('session')), str(e.get('run'))) for e in util.read_json_files(paths.kit_path('board')) if e.get('status') != 'left'}
        ls = util.read_json_files(paths.kit_path('launches'))
        names = lambda l: {n for n in (l.get('run'), osp.basename(str(l.get('runDir') or '').rstrip('\\/'))) if n}
        done = set().union(*[names(l) for l in ls if epoch(l.get('completed')) >= at]) - set().union(*[names(l) for l in ls if not l.get('completed')])
        drop += [f for f in stuck if ((str(f['session']), str(f['run'])) not in open_rows if f.get('session') else f['run'] in done)]
    if not drop:
        return j
    i0 = next((i for i, f in enumerate(fl) if f is dec[0]), 0) if dec else 0
    keep = lambda part: [f for f in part if not any(f is d for d in drop)]
    return dict(j, flags=keep(fl[:i0]) + (fresh.flags if fresh else []) + keep(fl[i0:]))


def dash_flags(j):
    """owner_flags_now for the owner's page: the open questions first, an acknowledged one too (the coordinator's -Ack says it was put to
    the owner; it waits all the same)."""
    now = max([epoch(j.get('at')) or time.time()] + [epoch(d.get('at')) for d in pending_decisions()])   # ages as of the sweep: the same bytes until a question changes
    asks = Sweep(now, {})
    sec_decisions(asks)
    return dict(j, flags=[f for f in asks.flags if f.get('kind') != 'ENV-FIX'] + [f for f in owner_flags_now(j, now).get('flags') or [] if not str(f.get('what') or '').startswith('DECISION ')])


def saved_rows(j):
    """The saved report names its status rows 'agents'; the formatters read 'rows' (12-22: the brief said 0 agent(s) active)."""
    return {**j, 'rows': j.get('rows') or j.get('agents') or []} if j else j


def heartbeat(brief=False, json_=False, full=False):
    """The coordinator's beat: its mark (coordAt, health OVERDUE), the server kept up, the last sweep's ACT / WATCH lines (-Brief: a
    repeat of the last beat cut to its head, -Full whole)."""
    from bossy.lib import supervise_report as srep
    try:
        from bossy.lib import sessions
        sessions.coordinator_beat()
    except Exception:
        pass
    with locks.locked(state_file()):
        st = state_to_change()
        if st is not None:
            st['coordAt'] = stored()
            jsonio.write_atomic(state_file(), jsonio.dumps(st))
    srv = ensure_server()
    j = last_report()
    try:
        j = owner_flags_now(j)
    except Exception:   # noqa: BLE001 (a stale-line filter never costs the beat)
        pass
    from bossy.lib import crash_gate
    crash_gate.gate_flags(j.get('flags'))   # stored before a crash, printed after it
    at = util.parse_at(j.get('at'))
    age = f"{int((util.now() - at).total_seconds() / 60)} min ago" if at else 'never'
    head = [] if srv.startswith('UP ') else [f'SERVER {srv}: the lines below are the last sweep ({age})']
    from bossy.lib import wake
    head += [f'ACT · LISTENER: {x}' for x in wake.health_lines_wake() or []]   # no new red item can ring
    nb = int((st or {}).get('nextBeat') or leases.sweep_minutes())
    if json_:
        print(json.dumps({'at': j.get('at'), 'server': srv, 'flags': j.get('flags') or [], 'nextBeat': nb}, ensure_ascii=False, indent=2, default=str))
        return 0
    j = saved_rows(j)
    lines = head + (list(srep.format_supervise_out(j, j, dash_shell_path()) or []) if j else [f'no sweep yet: {srv}'])
    if not brief:
        print(f"=== supervise {datetime.datetime.now().strftime('%H:%M')} ===")
    if brief:
        try:   # owner turns no decision record covers (count + time, no text; nothing when none)
            from bossy.lib import practice_capture
            if line := practice_capture.unrecorded_line():
                lines.append(f'WATCH · {line}')
        except Exception:   # noqa: BLE001 (a missing store is no flag)
            pass
        with locks.locked(state_file()):   # the last beat's lines: a repeat prints its head only (-Full: whole)
            s1 = state_to_change()
            st = s1 or {}
            sid = os.environ.get('CLAUDE_CODE_SESSION_ID', '')   # another coordinator session never saw these lines: whole
            bs = st.get('briefSeen') if isinstance(st.get('briefSeen'), dict) and st['briefSeen'].get('session') == sid and not full else {}
            ls, seen = brief_repeats(lines, bs.get('lines') or {}, datetime.datetime.now().strftime('%H:%M'))
            pr, ph = _beat_prompt_new(bs.get('prompt'), full)
            lines, st['briefSeen'] = ls, {'session': sid, 'lines': seen, 'prompt': ph}
            if once := {f['what']: time.time() for f in j.get('flags') or [] if f.get('once')}:
                st['onceSeen'] = {**(st.get('onceSeen') or {}), **once}
            if s1 is not None:
                jsonio.write_atomic(state_file(), jsonio.dumps(st))
    for x in lines:
        print(x)
    if brief:
        print(f'NEXT={nb}', file=sys.stderr)
        if pr is not None:
            print(f'HEARTBEAT_PROMPT={pr}' if pr else 'HEARTBEAT_PROMPT unchanged since the last beat (whole: supervise -Brief -Full)', file=sys.stderr)
    else:
        print(f'NEXT {nb} min')
    return 0


def dash_shell_path():
    from bossy.lib import dash_live
    return dash_live.dash_shell()


def status(*, watch: bool = False, seconds: int = 30, json_: bool = False, session='', agents: bool = False):
    """Display live agent/run rows and resource leases, optionally refreshing every N seconds."""
    from bossy.lib import orphans
    from bossy.lib import supervise_report as srep
    if agents:   # orphans (area bossy)
        ag = list(orphans.status_agents() or [])
        print(json.dumps(ag, indent=2, default=str) if json_ else orphans.format_status_agents(ag))
        return 0
    from crafty.lib import wt_pool
    lane = None if json_ else wt_pool.lane_text
    for _ in range(100000 if watch else 1):   # -Watch: until Ctrl+C (bounded: ~35 days at 30 s)
        now = time.time()
        rows = list(srep.status_rows(datetime.datetime.fromtimestamp(now), session) or [])
        if json_:
            keys = ('name', 'task', 'state', 'since', 'last', 'doing', 'wait', 'done', 'stopped', 'left', 'next')
            print(json.dumps([{k: r.get(k) for k in keys} for r in rows], indent=2, default=str))
            return 0
        from _kit import status as kst
        out = [kst.status_table(rows, datetime.datetime.fromtimestamp(now))] + list(sr.resource_table(list(sr.resource_rows() or [])) or [])
        if watch:
            print('\x1b[2J\x1b[H', end='')
            print(f"status {datetime.datetime.now().strftime('%H:%M:%S')}, every {seconds} s (Ctrl+C stops)\n")
        for x in out:
            print(lane(x) if lane and isinstance(x, str) else x)
        if not watch:
            return 0
        time.sleep(seconds)


def _beat_prompt_new(old, full=False):
    """(text, hash): the cron prompt when new since this session's last beat printed it (hash old), '' when unchanged, None when there
    is none (an empty line made the coordinator CronCreate a blank prompt; the same 150 tokens each beat, ctxcut-5)."""
    try:
        from bossy.lib import sessions
        p = sessions.beat_prompt()
    except Exception as e:   # noqa: BLE001 (said on stderr)
        print(f'HEARTBEAT_PROMPT unavailable: {type(e).__name__}: {e}', file=sys.stderr)
        return None, old
    if not p:
        return None, old
    h = hashlib.sha1(p.encode('utf-8')).hexdigest()[:12]
    return (p if full or old != h else ''), h


def forget_brief():
    """SessionStart (health): a new or compacted context no longer holds the last beat's lines or the cron prompt: the next -Brief prints whole."""
    with locks.locked(state_file()):
        st = state_to_change() or {}
        if st.pop('briefSeen', None) is not None:
            jsonio.write_atomic(state_file(), jsonio.dumps(st))


def brief_repeats(lines, seen, hm):
    """(lines, seen): an ACT / WATCH line the last -Brief beat printed word for word -> its head + '(unchanged since HH:MM)'; a fix text
    an earlier line of this beat holds -> 'the fix above'; seen = {line hash: first HH:MM} of this beat (a ~1.2k-token beat repeated, ctxcut-5)."""
    out, now, fixes, cut = [], {}, set(), 0
    for x in lines:
        if not re.match(r'(ACT|WATCH) · ', x):
            out.append(x)
            continue
        h = hashlib.sha1(x.encode('utf-8')).hexdigest()[:12]
        now[h] = seen.get(h) or hm
        hd, sep, fix = x.partition(' -> ')
        if h in seen:
            cut += 1
            out.append(f"{hd[:140].rstrip()}{'...' if len(hd) > 140 else ''} (unchanged since {seen[h]})")
            continue
        out.append(f'{hd} -> the fix above' if sep and fix in fixes else x)
        if sep:
            fixes.add(fix)
    if cut:
        out.append(f'{cut} line(s) unchanged since the last beat, cut to their head: supervise -Brief -Full prints them whole')
    return out, now


def supervise(*, json_: bool = False, brief: bool = False, full: bool = False, ack: str = None, reason='', collect: bool = False, sections='', out='', auto_fix: bool = False):
    """The session's heartbeat, the server's sweep (-Collect), its Runs refresh (-Collect -Sections) or a flag ack (-Ack);
    -AutoFix (the old heartbeat cron prompt, gone 2026-12-07): one line naming the new prompt, exit 2."""
    from bossy.lib import supervise_report as srep
    if auto_fix:
        from bossy.lib import sessions
        print(f'WATCH · heartbeat cron prompt is old (supervise -AutoFix is gone: the dashboard server sweeps and fixes) -> CronDelete it, '
              f'CronCreate (recurring, durable) with prompt "{sessions.beat_prompt()}"')
        return 2
    if collect and (sections or out):   # dash-live: 3 skipped, 0 sections refreshed
        from bossy.lib import dash_live
        return dash_live.collect(sections, out)
    if collect:
        return server_sweep(json_)
    if ack is not None:   # flag hidden 24 h; a bare -Ack names the form, never the full report (learn 2026-12-22)
        whole = srep.ack_whole
        if len(ack.strip()) < 20 and not whole(ack):
            print(("supervise -Ack '<flag start>' [-Reason '<why>']: " if not ack.strip() else 'supervise -Ack: ') +
                  "give the flag's start, 20+ characters, or a short flag's whole text (a short start would hide other problems)")
            return 2
        r = srep.add_flag_ack(ack, reason)
        print(r)
        return 1 if str(r).startswith('REFUSED') else 0
    return heartbeat(brief, json_, full)
