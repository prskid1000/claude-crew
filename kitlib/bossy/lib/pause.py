"""Pause: pause / pause -Status and the finisher behind them, finished runs and stale pauses closed, and what a launch
releases (self holder, stop-learn, pause holds). Moved from supervise_resources.py (re-exported there).
Usage: imported by supervise_resources (_MOVED), bossy.lib.hooks and bossy.py verbs (pause, resume, launch); no CLI of its own.
Exit codes: none (library; start_pause / show_pause return (lines, code)).

Sections: L18-134 launch · L137-410 pause"""
import datetime, glob, json, os, re, time
import os.path as osp

from _kit import jsonio, locks, log, paths, proc
from _kit.clock import stored
from _kit.clock import parse as _dt
from bossy.lib import util
from bossy.lib.supervise_resources import _hm, _json_files, _min, _norm_path, _p, kit_cmd_text, run_cmd
from bossy.lib.release_cleanup import agent_builds, stop_agent_builds


# ---- launch: pauses a launch releases; a buildy launch's item tasks (launch -Self, launch -Check)
def update_self_holder(d, run_id, script):
    """Re-bind the self launch record to this session when resuming inside an existing run folder."""
    from _kit import status
    c, leaf, out = {}, osp.basename(str(script or '')), []

    def mine(s):
        if s.get('wfDir'):
            return osp.basename(str(s['wfDir']).rstrip('\\/')) == run_id
        if osp.basename(str(s.get('script') or '')) != leaf or not s.get('fnv') or _min(util.now(), _dt(s.get('at'))) / 60 > _p('launch.selfRecordHours'):
            return False
        if 'wd' not in c:
            c['wd'] = [w for w in status.workflow_dirs() if osp.basename(str(w)) == run_id]
        from bossy.lib import launch
        return bool(c['wd']) and launch.resolve_run_id({'selfFile': s['_file'], 'leaf': leaf, 'run': s.get('run')}, c['wd'], fnv_only=True) == run_id
    for so in _json_files(d, 'self-*.json'):
        if so.get('completed') or not mine(so):
            continue
        f = so['_file']
        with locks.locked(f):
            x = jsonio.read_json(f) or {}
            x.update(proc.holder())
            x.pop('crashed', None)
            x['rebound'] = stored()
            jsonio.write_state(f, x)
        out.append(f're-bound {osp.basename(f)} to this session')
    return out


def stop_learn(s, by):
    """Record retro signals once for runs stopped before learning."""
    from _kit import status
    recs = [f for f in (s.get('file'), s.get('selfFile')) if f and osp.exists(f)]
    if not recs or any((jsonio.read_json(f) or {}).get('learned') for f in recs):
        return []
    wfs = list(status.workflow_dirs())
    from bossy.lib import launch, recover
    rid = s.get('runId') or launch.resolve_run_id(s, wfs)
    # one run, several self records (record, retry, verify, resume): its signals once (tidy-19: recover, then launch -Done, 9x the same runs)
    if rid and not _stop_claim(rid):
        recover.set_launch_field(recs, 'learned', f'{stored()} ({by}; run {rid} already learned)')
        return []
    try:
        return _stop_signals(s, by, recs, wfs, rid)
    except Exception:
        if rid:
            _stop_claim(rid, drop=True)   # nothing recorded: the next stop tries again
        raise


def _stop_claim(rid, drop=False):
    """Claim (or drop) a workflow run id in cache/stop-learned.txt under its lock; -> False when another stop claimed it first."""
    f = osp.join(paths.kit_path('cache', create=True), 'stop-learned.txt')
    with locks.locked(f):
        seen = (jsonio.read_text(f) or '').split()
        if not drop and rid in seen:
            return False
        jsonio.write_atomic(f, ''.join(f'{x}\n' for x in ([x for x in seen if x != rid] if drop else [*seen[-499:], rid])))
    return True


def _stop_signals(s, by, recs, wfs, rid):
    """stop_learn's signals of one claimed run: its journal's failures, handoffs, findings, guard blocks, open ENV-FIXes."""
    wf = next((w for w in wfs if rid and osp.basename(str(w)) == rid), None)
    jl = list(jsonio.read_jsonl(osp.join(str(wf), 'journal.jsonl'))) if wf else []
    lab = {e.get('agentId'): str(e.get('label')) for e in jl if e.get('type') == 'started'}
    res = [e for e in jl if e.get('type') == 'result']
    n = 0
    wfs_f = osp.join(paths.KIT_DIR, 'workflows', s['leaf']) if s.get('leaf') else None
    no_learn = bool(wfs_f and osp.isfile(wfs_f) and "phase('Learn')" not in (jsonio.read_text(wfs_f) or ''))
    if not any(e.get('type') in ('finished', 'completed', 'done') for e in jl) and 'learn' not in lab.values():
        leaf = str(s.get('leaf') or '')
        skill = 'crafty' if leaf.startswith('buildy') else 'pokey' if leaf.startswith('testy') else 'bossy'
        cut = lambda t: re.sub(r'\s+', ' ', str(t or ''))[:200]
        since = _dt(s.get('at')) or util.now() - datetime.timedelta(days=_p('launch.learnLookbackDays'))
        sig = []
        for r in res:
            l, rr = lab.get(r.get('agentId')), r.get('result') or {}
            if not isinstance(rr, dict):   # a result can be a plain string
                continue
            if rr.get('error'):
                sig.append(('failure', f"{l}: {cut(rr['error'])}"))
            if rr.get('handoff'):
                sig.append(('friction', f"{l} handed off at its budget: {cut(rr['handoff'])}"))
            b = [f for f in rr.get('findings') or [] if isinstance(f, dict) and f.get('severity') == 'blocking']
            if str(l).startswith('review:') and b:
                sig.append(('defect-missed', f"{l}: {len(b)} blocking finding(s), first: {cut(b[0].get('problem'))}"))
            nt = [c for c in rr.get('checks') or [] if isinstance(c, dict) and c.get('result') == 'NOT_TESTED']
            if nt:
                sig.append(('friction', f"{l}: {len(nt)} check(s) NOT_TESTED, first {nt[0].get('id')}: {cut(nt[0].get('observed'))}"))
            nr = [c for c in rr.get('checks') or [] if isinstance(c, dict) and re.search(r'(?i)not reproduced|inconclusive', str(c.get('verify') or ''))]
            if nr:
                sig.append(('false-positive', f"{l}: {len(nr)} check(s) not reproduced or inconclusive in verify, first {nr[0].get('id')}: {cut(nr[0].get('verify'))}"))
        g = [x for x in log.read_log(['guard'], since) if x.get('event') == 'deny' and x.get('run') == s.get('run')]
        if g:
            sig.append(('rule-violation', f"guard blocked {len(g)} command(s), first: {cut(g[0].get('why'))}"))
        for dd in log.read_log(['decisions-log'], since):
            if dd.get('kind') == 'envfix' and dd.get('status') == 'pending' and dd.get('run') == s.get('run'):
                sig.append(('stale-env', f"ENV-FIX {dd.get('agent')}: {cut(dd.get('question'))}"))
        if by != 'pause' and not no_learn:
            sig.append(('friction', f'run stopped by {by} before its Learn phase: {len(lab)} step(s), {len(res)} result(s)'))
        for k, t in sig:
            log.write_log('signals', '', {'skill': skill, 'kind': k, 'text': t, 'ref': s.get('run'), 'source': f'stop:{by}'})
            n += 1
        if rid:   # waves/<id>.json; bounded: pause must stay quick
            run_cmd('orch', ['report', '-Run', rid, '-Stopped'], 30)
    from bossy.lib import recover
    recover.set_launch_field(recs, 'learned', f'{stored()} ({by})')
    return [f"learn: run {s.get('run')} stopped by {by} - {f'{n} signal(s) recorded' if n else 'nothing to record (finished, its own Learn phase ran or a clean pause)'}"]


def pause_holds_for(run):
    """The open pauses covering a (re)launched run: a launch never releases one, only bossy.py resume does (kitty-faults-10:
    a launch released the owner's product pause and testers kept starting)."""
    return [f"PAUSE {osp.basename(p['_file'])} ({p.get('reason')}) holds run {run}: the launch does not release it; its agents pause at their first step."
            f" Only the owner's word ends it: bossy.py resume -Run {run}"
            for p in _json_files(paths.kit_path('pauses')) if p.get('state') != 'resumed' and util.pause_covers(p, run)]


# ---- pause: pause / pause -Status and the finisher behind them; finished runs closed (bossy pause, resume, recover, health)
def pause_line(reason, session):
    """Format a PAUSE directive line for an agent."""
    return (f'KIT PAUSE from the coordinator (bossy.py pause: {reason}): now: let a running git, push or MR call finish, never cut one; a build, test, env deploy or browser run stops '
            f'(the kit stopped gated builds: that step is not done); crafty.py checkpoint -Step <last done step> -Next \'redo: <the step you were in>\', crafty.py wt commit (WIP, no push), '
            f'release your leases, then board leave -Session {session} -Status paused once (it waits for the pause to end); return status paused, no result')


def start_pause(run='', all_=False, reason='owner pause', wait=10.0, status=False, finish='', everyone=False, kind='all', wait_given=False):
    """Initiate a run or kit-wide pause, notify live agents, stop builds, and wait or background completion."""
    if status:
        return show_pause()
    if finish:
        return complete_pause(finish, wait), 0
    if not (run or all_):
        return ['usage: bossy.py pause -Run <run> | -All [-Kind all|product|kit] [-Reason "<why>"] [-Wait <min>: block until agents leave] [-Everyone] | -Status'], 2
    from bossy.lib import sessions
    board0 = [e for e in _json_files(paths.kit_path('board')) if e.get('status') != 'left' and util.holder_alive(e) is not False]
    from bossy.lib import launch, recover
    stopped = launch.stopped_runs
    foreign = {} if everyone else sessions.foreign_runs(list(stopped(hours=24, all_=True)) + board0)   # param-ok: resume -All's 24 h window
    if run and foreign.get(run):
        return [f'OWNED: run {run} belongs to {foreign[run]}: pause it in that session, or add -Everyone'], 1
    pd = paths.kit_path('pauses', create=True)
    from bossy.lib import supervise_report
    from crafty.lib import task_items
    pf = osp.join(pd, f"{task_items.new_name('pause', (kind or 'all') if all_ else run, pd)}.json")
    rec = {'at': stored(), 'reason': reason, 'line': pause_line(reason, '{session}'), 'run': '*' if all_ else run, 'kind': kind, 'state': 'pausing', 'wait': wait,
           'finisher': os.getpid() if wait_given else None, 'agents': [], 'runs': [], 'released': list(foreign), **sessions.me()}
    jsonio.write_state(pf, rec)   # from now every board beat prints PAUSE
    mine = lambda x: (all_ or x.get('run') == run) and not foreign.get(str(x.get('run'))) and util.pause_covers(rec, str(x.get('run') or ''))
    live = [b for b in board0 if mine(b) and (everyone or b.get('run') or not sessions.run_owner(b))]
    send = supervise_report.send_board_msg
    for b in live:
        send('coordinator', b['agent'], pause_line(reason, b.get('session')), 'pause')
    why = f'PAUSE ({reason}): redo this step after resume'
    if all_ and not foreign and kind == 'all':
        builds = stop_agent_builds('*', why)
    else:
        builds = [x for b in live for x in stop_agent_builds(b['agent'], why, list(b.get('worktrees') or []))]
    closed = close_finished_runs(24)   # after PAUSE went out: agents stop at once
    runs = [s for s in stopped(hours=24, all_=True) if mine(s)]   # param-ok: resume -All's 24 h window
    for s in runs:
        recover.set_launch_field([s.get('file'), s.get('selfFile')], 'paused', pf)
        rec['runs'].append({'run': s.get('run'), 'leaf': s.get('leaf'), 'runId': s.get('runId'), 'file': s.get('file'), 'selfFile': s.get('selfFile'), 'at': stored(_dt(s.get('at'))) if s.get('at') else None,
                            'launch': jsonio.read_json(s['file']) if s.get('file') else None, 'self': jsonio.read_json(s['selfFile']) if s.get('selfFile') else None})
    rec['agents'] = [{'agent': b.get('agent'), 'run': b.get('run'), 'session': b.get('session'), 'board': b['_file'], 'confirmed': False} for b in live]
    with locks.locked(pf):
        if (jsonio.read_json(pf) or {}).get('state') != 'resumed':   # a relaunch meanwhile released it
            jsonio.write_state(pf, rec)
    out = list(closed)
    out.append(f"PAUSE sent to {len(live)} agent(s){' (' + ', '.join(b['agent'] for b in live) + ')' if live else ''}; {len(runs)} run(s) marked paused{': ' + ', '.join(str(s.get('run')) for s in runs) if runs else ''}; "
               f"{len(builds)} build(s) / test(s) stopped{' (' + '; '.join(builds) + ')' if builds else ''}")
    if wait_given:
        out.append(f'waiting up to {wait} min for each to leave at a checkpoint')
        return out + complete_pause(pf, wait), 0
    supervise_report.background_call(f'pause-finish {osp.splitext(osp.basename(pf))[0]}', kit_cmd_text('orch'), ['pause', '-Finish', pf, '-Wait', f'{wait:g}'])
    out += [f"STOP THE WORKFLOW: {s.get('run')} ({s.get('runId') or 'run id never recorded: bossy.py recover finds it'}) keeps starting new agents under a pause: stop it now (TaskStop on its workflow task / the Workflow tool's stop); resume relaunches it"
            for s in runs]   # a pause reaches agents, never the workflow script that spawns them (/testy started new testers under a pause)
    out.append(f'PAUSING: agents stop at their next step boundary (up to {wait:g} min; builds and tests were stopped, a git or MR call finishes first); local env stops after that')
    out.append(f'check: bossy.py pause -Status (says when it is safe to power off); record: {pf}')
    return out, 0


def journal_finished(d, leaf, quiet_min=2.0):
    """Return True if a workflow journal ended or its final step returned with no active steps."""
    from bossy.lib import supervise_report
    j = osp.join(str(d or ''), 'journal.jsonl')
    if not d or not osp.isfile(j) or (time.time() - osp.getmtime(j)) / 60 < quiet_min:
        return False
    ev = list(jsonio.read_jsonl(j))
    if any(e.get('type') in ('finished', 'completed', 'done') for e in ev):
        return True
    st = [e for e in ev if e.get('type') == 'started']
    res = [e.get('agentId') for e in ev if e.get('type') == 'result']
    wf = osp.join(paths.KIT_DIR, 'workflows', str(leaf or ''))
    if not st or not leaf or not osp.isfile(wf) or st[-1].get('agentId') not in res or list(supervise_report.running_now(st, res) or []):
        return False
    phases = re.findall(r"phase\('(\w+)'\)", jsonio.read_text(wf) or '')
    return bool(phases) and str(st[-1].get('phase')) == phases[-1]


def close_finished_runs(hours=168):
    """open launch records whose journal finished -> completed."""
    from _kit import status
    wfs = list(status.workflow_dirs())
    now = stored()
    out = []
    from bossy.lib import launch, recover
    for s in launch.stopped_runs(hours=hours, raw=True):
        sj = jsonio.read_json(s['selfFile']) if not s.get('runId') and s.get('selfFile') else None
        sj = sj or {}
        rx = re.compile(re.escape(f"launch -Self -Script {s.get('leaf')} -Run '{s.get('run')}' ") + f".*-Fnv {re.escape(str(sj.get('fnv') or ''))}")
        wf = None
        if s.get('runId'):
            wf = next((w for w in wfs if osp.basename(str(w)) == s['runId']), None)
        elif sj.get('wfDir') and sj.get('fnv'):
            for w in wfs:
                if _norm_path(w) == _norm_path(str(sj['wfDir'])) and any(rx.search(jsonio.read_text(a) or '') for a in glob.glob(osp.join(glob.escape(str(w)), 'agent-*.jsonl'))):
                    wf = w
                    break
        hl = sum(1 for x in (s.get('record'), sj) if x and util.holder_alive(x) is True)
        if not wf or not journal_finished(str(wf), s.get('leaf'), 10 if hl else 2):
            continue
        fs = [f for f in (s.get('file'), s.get('selfFile')) if f]
        recover.set_launch_field(fs, 'completed', now)
        for f in fs:   # its own Learn phase ran
            if not (jsonio.read_json(f) or {}).get('learned'):
                recover.set_launch_field([f], 'learned', f'{now} (finished: journal)')
        out.append(f"closed finished run {s.get('run')} ({osp.basename(str(wf))}): its journal ended at the last phase")
    return out


def pause_job(pf):
    """Check liveness and log tail of the background pause finisher job."""
    b = osp.join(paths.kit_path('background', create=True), paths.slug(f'pause-finish {osp.splitext(osp.basename(pf))[0]}'))
    j = jsonio.read_json(f'{b}.json') or {}
    return {'log': f'{b}.out', 'live': bool(j and proc.pid_alive(j.get('pid'), j.get('start') or None))}


def close_stale_pauses(hours=24):
    """an open pause nobody needs -> resumed (old, no run to resume, session and finisher gone). An agent
    joining under a pause never ends it (kitty-faults-10: two owner pauses closed that way); only bossy.py resume does."""
    now = util.now()
    out = []
    for p in _json_files(paths.kit_path('pauses')):
        if p.get('state') not in ('paused', 'pausing') or not p.get('at'):
            continue
        at = _dt(p['at'])
        if not at:
            continue
        why = None
        age = (now - at).total_seconds() / 3600
        fin_live = p.get('finisher') and proc.pid_alive(p['finisher'])
        if age >= hours and not p.get('runs') and util.holder_alive(p) is not True and not pause_job(p['_file'])['live'] and not fin_live:
            why = f'{int(age)} h old, its session and finisher gone, no run to resume'
        if not why:
            continue
        f = p['_file']
        with locks.locked(f):
            j = jsonio.read_json(f) or {}
            if j.get('state') in ('paused', 'pausing'):
                j['state'], j['resumedAt'] = 'resumed', stored()
                j['releasedBy'] = [x for x in j.get('releasedBy') or [] if x] + [f'stale: {why}']
                jsonio.write_atomic(f, json.dumps(j, indent=2, ensure_ascii=False))
        out.append(f"closed pause {osp.basename(f)} ({p.get('reason')}): {why}")
    return out


def _board(a):
    return jsonio.read_json(a.get('board')) if a.get('board') else None


def pause_open(rec):
    """Return pause record agent entries still on the board with a live holder."""
    return [a for a in rec.get('agents') or [] if (lambda e: e and e.get('status') != 'left' and util.holder_alive(e) is not False)(_board(a))]


def pause_stopped(rec):
    """Format summary line for agents that left with status paused."""
    return [a for a in rec.get('agents') or [] if (lambda e: e and e.get('status') == 'left' and e.get('paused'))(_board(a))]


def pause_count(rec, opn):
    """Format pause confirmation counts and remaining open/workflow lines."""
    st = pause_stopped(rec)
    sts, ops = {a.get('session') for a in st}, {a.get('session') for a in opn}
    gone = [a for a in rec.get('agents') or [] if a.get('session') not in sts and a.get('session') not in ops]
    out = [f"{len(st)} of {len(rec.get('agents') or [])} agent(s) stopped (left the board paused)" +
           (f"; gone without a pause (workflow killed or crashed): {', '.join(str(a.get('agent')) for a in gone)} (resume starts them at their last checkpoint)" if gone else '')]
    wf = list(dict.fromkeys(a['run'] for a in opn if a.get('run')))
    if wf:
        out.append(f"a workflow you stopped keeps its rows working: python -X utf8 {kit_cmd_text('orch')} board leave -Run <run> -Status stopped ({', '.join(wf)})")
    return out


def pause_safe(a, at):
    """Verify an unconfirmed paused agent is safe to power off (recent checkpoint, clean worktrees, no builds or local-env leases)."""
    ck = util.checkpoint(a.get('agent'), str(a.get('run') or ''))
    up, at = _dt((ck or {}).get('updated')), _dt(at) if at else None
    if not ck or ck.get('done') or not up or (at and up < at):
        return False
    b = _board(a) or {}
    wts = list(dict.fromkeys(w for w in list(ck.get('worktrees') or []) + list(b.get('worktrees') or []) if re.search(r'[\\/]', str(w)) and osp.isdir(str(w))))
    if not wts or agent_builds(a.get('agent'), wts):
        return False
    if any(f'"{a.get("agent")}"' in (jsonio.read_text(f) or '') for f in glob.glob(osp.join(glob.escape(paths.kit_path('localenv')), '*.json'))):
        return False
    from bossy.lib import recover
    wt_state = recover.wt_state
    for d in wts:
        r = proc.run_exe('git', ['-C', d, 'rev-parse', '--absolute-git-dir'], 30)
        gd = r.out.strip() if not r.code else ''
        if (wt_state(d) or {}).get('dirty') or (gd and any(osp.exists(osp.join(gd, x)) for x in ('index.lock', 'rebase-merge', 'rebase-apply', 'MERGE_HEAD', 'CHERRY_PICK_HEAD'))):
            return False
    return True


def complete_pause(pf, wait):
    """Wait for agents to stop safely, run stop-learn, stop local env, and transition pause state to paused unless resumed."""
    from bossy.lib import hooks
    rec = jsonio.read_json(pf) or {}
    resumed = lambda: (jsonio.read_json(pf) or {}).get('state') == 'resumed'
    from _kit.os_ import wait_change
    seen = {}

    def settled():   # every agent left or safe, or a resume: the pause file or a checkpoint changing wakes it
        seen['opn'] = pause_open(rec)
        return not [a for a in seen['opn'] if not pause_safe(a, rec.get('at'))] or resumed()
    dirs = {osp.dirname(pf)} | {osp.dirname(paths.checkpoint_file(str(a.get('agent') or ''), str(a.get('run') or ''))) for a in rec.get('agents') or []}
    # poll-ok: the 15 s backstop: the shared board folder wakes on every beat; a build ending or a worktree turning clean has no event
    wait_change(settled, sorted(x for x in dirs if osp.isdir(x)), 60 * float(wait), 15, backstop=15, min_gap=2)
    opn = seen.get('opn') or []
    if resumed():
        return [f'pause {pf} was resumed meanwhile: nothing stopped']
    out = []
    for s in rec.get('runs') or []:
        out += stop_learn({k: s.get(k) for k in ('run', 'leaf', 'runId', 'file', 'selfFile', 'at')}, 'pause')
    count, stopped = pause_count(rec, opn), pause_stopped(rec)
    sts = {a.get('session') for a in stopped}
    from bossy.lib import recover
    wt_state = recover.wt_state
    for a in rec.get('agents') or []:
        b = _board(a) or {}
        ck = util.checkpoint(a.get('agent'), str(a.get('run') or '')) or {}
        dirs = list(dict.fromkeys(x for x in list(ck.get('worktrees') or []) + [w for w in b.get('worktrees') or [] if re.search(r'[\\/]', str(w)) and osp.isdir(str(w))] if x))
        a.update(confirmed=a.get('session') in sts, next=ck.get('next'), checkpoint=ck or None, worktrees=[wt_state(x) for x in dirs])
    if resumed():
        return [f'pause {pf} was resumed meanwhile: nothing stopped']
    hk = [str(x) for x in hooks.run('pause')]   # localenv_supervise: stops unheld services
    if resumed():
        out.append('resumed while the local env stopped: start what the run needs again (envy.py up)')
    with locks.locked(pf):   # only this finisher's fields onto the current record
        cur = jsonio.read_json(pf) or {}
        if cur.get('state') != 'resumed':
            cur.update(state='paused', finishedAt=stored(), notes=hk, agents=rec.get('agents') or [])
            jsonio.write_state(pf, cur)
    runs = rec.get('runs') or []
    out.append(f"PAUSED {count[0]}{'; not confirmed: ' + ', '.join(str(a.get('agent')) for a in opn) + ' (their last checkpoint and worktree hold the state; resume treats them as crashed)' if opn else ''}; "
               f"{len(runs)} run(s) marked paused{': ' + ', '.join(str(r.get('run')) for r in runs) if runs else ''}")
    out += count[1:] + hk + [f'record: {pf}']
    unsafe = [a for a in opn if not pause_safe(a, rec.get('at'))]
    if unsafe:
        out.append(f"NOT safe yet: {', '.join(str(a.get('agent')) for a in unsafe)} still working; wait (bossy.py pause -Status) or power off anyway = a crash for them (resume starts them at their last checkpoint)")
    else:
        out.append(f"Safe to power off: nothing after this needs the network.{' ' + ', '.join(str(a.get('agent')) for a in opn) + ': not confirmed, at a checkpoint with a clean worktree and no build (resume starts there)' if opn else ''}")
    out.append('Machine stays on: stop the workflow runs and the heartbeat (agents wait in board leave). Back: bossy.py resume -All (or -Run <run>)')
    return out


def show_pause():
    """the newest open pause: who still works, safe to power off -> (lines, exit code 0 safe | 1 not yet)."""
    out = close_stale_pauses()
    ps = sorted((p for p in _json_files(paths.kit_path('pauses')) if p.get('state') != 'resumed'), key=lambda p: _dt(p.get('at')) or util.now())
    if not ps:
        return out + ['no pause in effect'], 0
    p = ps[-1]
    job = pause_job(p['_file'])
    if p.get('finisher') and proc.pid_alive(p['finisher']):
        job['live'] = True   # a -Wait pause finishes inline
    if p.get('state') == 'pausing' and not job['live']:
        out += complete_pause(p['_file'], 0)
        return out, 1 if [a for a in pause_open(p) if not pause_safe(a, p.get('at'))] else 0
    opn = pause_open(p)
    unsafe = [a for a in opn if not pause_safe(a, p.get('at'))]
    pc = pause_count(p, opn)
    bg = f"; finishing in the background (log {job['log']})" if job['live'] else ''
    out.append(f"pause {p['_file']}: {p.get('state')} since {_hm(p.get('at'))} ({p.get('reason')}); {pc[0]}; {len(p.get('runs') or [])} run(s) paused{bg}")
    out += pc[1:] + [n for n in p.get('notes') or [] if n]
    if unsafe or p.get('state') != 'paused':
        out.append(f"NOT safe yet: {', '.join(str(a.get('agent')) for a in unsafe) + ' still working' if unsafe else 'local env still stopping'}; check again in a minute")
        return out, 1
    out.append(f"Safe to power off: nothing after this needs the network.{' ' + ', '.join(str(a.get('agent')) for a in opn) + ': not confirmed, at a checkpoint with a clean worktree and no build (resume starts there)' if opn else ''}")
    return out, 0
