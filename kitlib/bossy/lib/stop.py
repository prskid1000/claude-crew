"""stop.py: the owner's stop word (the flag and its check: _kit.stops; start: start.py), finished runs closed, a stopped run's signals kept.
Usage: bossy.py stop -Task <id> | -Run <run> | -All [-Word "<words>"]; the rest is imported
(supervise_resources _MOVED, bossy.lib.hooks, launch).
Exit codes: 0 ok · 1 a merge could not be taken back, or no run is known by that name (nothing stopped) · 2 usage.

Sections: L17-174 launch · L177-289 stop"""
import contextlib, datetime, glob, re, time
import os.path as osp

from _kit import cli, host, jsonio, locks, log, paths, proc, stops
from _kit.clock import stored
from _kit.clock import parse as _dt
from bossy.lib import util
from bossy.lib.supervise_resources import _json_files, _min, _norm_path, _p, run_cmd


# ---- launch: the self record of a launch, a stopped run's signals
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
    from bossy.lib import launch, start
    rid = s.get('runId') or launch.resolve_run_id(s, wfs)
    # one run, several self records (record, retry, verify, resume): its signals once (tidy-19: start, then launch -Done, 9x the same runs)
    if rid and not _stop_claim(rid):
        start.set_launch_field(recs, 'learned', f'{stored()} ({by}; run {rid} already learned)')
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
        if not no_learn:
            sig.append(('friction', f'run stopped by {by} before its Learn phase: {len(lab)} step(s), {len(res)} result(s)'))
        for k, t in sig:
            log.write_log('signals', '', {'skill': skill, 'kind': k, 'text': t, 'ref': s.get('run'), 'source': f'stop:{by}'})
            n += 1
        if rid:   # waves/<id>.json; bounded: a stop must stay quick
            run_cmd('orch', ['report', '-Run', rid, '-Stopped'], 30)
    from bossy.lib import start
    start.set_launch_field(recs, 'learned', f'{stored()} ({by})')
    return [f"learn: run {s.get('run')} stopped by {by} - {f'{n} signal(s) recorded' if n else 'nothing to record (finished, or its own Learn phase ran)'}"]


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
    from bossy.lib import launch, start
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
        start.set_launch_field(fs, 'completed', now)
        for f in fs:   # its own Learn phase ran
            if not (jsonio.read_json(f) or {}).get('learned'):
                start.set_launch_field([f], 'learned', f'{now} (finished: journal)')
        out.append(f"closed finished run {s.get('run')} ({osp.basename(str(wf))}): its journal ended at the last phase")
    return out


# ---- stop: the owner's stop word: the flag first, then what is under way, merges taken back, builds ended
def _main(name):
    """The records of the main clone's folder: a stop typed in a kit worktree means the same runs (stops.rows_of)."""
    return util.read_json_files(paths.kit_path(name, kit=paths.main_clone()))


def run_of(run):
    """The name of the run that a typed name or workflow id means; '' = no board row, launch record, landing job or work unit knows it."""
    from bossy.lib import land_jobs, launch
    low, names = str(run).lower(), []
    for r in _main('launches'):
        name = str(r.get('run') or launch.launch_run_name(r.get('args') or {}) or launch.launch_run_name(launch._file_args(r)) or '')
        if name and low in (str(r.get('runId') or '').lower(), osp.basename(str(r.get('wfDir') or '').rstrip('\\/')).lower()):
            return name
        names.append(name)
    names += [str(b.get('run') or '') for b in _main('board')] + [str(j['run']) for j in land_jobs.jobs('open')]
    return next((n for n in names if n.lower() == low), '') or next((str(u['run']) for u in _main('work-units') if not u.get('done') and str(u.get('run') or '').lower() == low), '')


def _passed_on(w, row, rows, task=''):
    """This worktree of an agent that left was taken for other work since (a run's stop: by another run, a task's: for other tasks): the branch in it now is not this one's."""
    run, its = (lambda r: str(r.get('run') or '').lower()), (lambda r: {t.lower() for t in util.item_tasks(r.get('items'))})
    other = (lambda x: its(x) and not its(x) & its(row)) if task else (lambda x: run(x) != run(row))
    return row.get('status') == 'left' and any(other(x) and str(x.get('beat') or '') > str(row.get('beat') or '') and _norm_path(str(w)) in [_norm_path(str(y)) for y in x.get('worktrees') or []] for x in rows)


def _holds(run, task):
    """The runs, tasks, agents, branches and MRs a stop of this run or task covers, as they stand now."""
    from bossy.lib import launch, start
    ids, board = stops.both_ids([task]), _main('board')
    rows = [r for r in stops.rows_of(run=run)] if run else [r for r in board if (its := {x.lower() for x in util.item_tasks(r.get('items'))}) and its <= ids]
    items = [r.get('items') for r in rows]
    if run:
        recs = [r for r in _main('launches') if str(r.get('run') or launch.launch_run_name(r.get('args') or {}) or '').lower() == run.lower()]
        items += [a.get('items') for r in recs for a in (r.get('args') if isinstance(r.get('args'), dict) else {}).get('agents') or [] if isinstance(a, dict)]
    tasks = {t for i in items for t in util.item_tasks(i)} | ({task} if task else set())
    low = stops.both_ids(tasks)
    from bossy.lib import land_jobs
    js = [j for j in land_jobs.jobs('open') if (run and j['run'].lower() == run.lower()) or low & {str(t).lower() for t in j['tasks']}]   # their agents left the board
    who = lambda r: (r.get('agent'), str(r.get('run') or '').lower())
    ours = {who(r) for r in rows}
    others = {b.get('agent') for b in board if b.get('run') and who(b) not in ours and b.get('status') != 'left' and util.holder_alive(b) is not False}   # the same name at work in another run: its run, tasks and branches say whose a call is
    return {'tasks': tasks, 'agents': {r.get('agent') for r in rows} - others | {j['agent'] for j in js}, 'runs': {run} if run else {r.get('run') for r in rows if r.get('run') and r.get('run') == r.get('agent')},
            'branches': {start.wt_state(w).get('branch') for r in rows for w in r.get('worktrees') or [] if osp.isdir(str(w)) and not _passed_on(w, r, board, task)} | {j['branch'] for j in js},
            'mrs': {m for t, x in (jsonio.read_tracking().get('tasks') or {}).items() if str(t).lower() in low for m in (x or {}).get('mrs') or []}}


def _take_back(s):
    """The covered MRs' merge-when-green: off the kit's list, then cancelled on the host -> (cancelled, could not)."""
    refs = [r for r in (jsonio.read_tracking().get('automerge') or {}) if stops.covers(s, stops.unit_of(own=False, mr=r))]
    if refs:
        jsonio.update_tracking(lambda t: [(t.get('automerge') or {}).pop(r, None) for r in refs])   # first: no sweep arms it again
    ok, bad = [], []
    for r in refs:
        with contextlib.suppress(Exception):
            host.invoke('mr.unauto', dict(zip(('repo', 'n'), r.rsplit('!', 1))))
            if not host.LAST_FAILED:
                ok.append(r)
                continue
        bad.append(r)
    return ok, bad


@cli.aliases(all_=['All'])
def stop(*, run='', task='', all_=False, word='', wait: float = 1):
    """Stop work on the owner's word (`bossy.py stop`): from the first line on no push, merge, deploy or tracker write of it goes out."""
    if bool(run) + bool(task) + bool(all_) != 1:
        print('usage: bossy.py stop -Task <id> | -Run <run> | -All [-Word "<the owner\'s words>"] [-Wait <min> for calls under way]')
        return 2
    if run and not (known := run_of(run)):   # a stop of nothing would read as one of the real run
        live = sorted({str(b['run']) for b in _main('board') if b.get('run') and b.get('status') != 'left' and util.holder_alive(b) is not False})
        print(f"NOT STOPPED: nothing is known by the name {run}, no stop was written. Runs at work: {', '.join(live) or 'none'}. One of these: bossy.py stop -Run <it>; everything: bossy.py stop -All")
        return 1
    run = known if run else ''
    s = stops.add_stop('all' if all_ else 'run' if run else 'task', run or task, word, **({} if all_ else _holds(run, task)))
    from _kit.os_ import wait_change
    from bossy.lib import launch, start
    from bossy.lib.release_cleanup import stop_agent_builds
    ok, bad = _take_back(s)   # before the wait: an armed merge does not wait
    wait_change(lambda: not [m for m in stops.in_flight(s) if not m['dead']], [stops.marks()], 60 * float(wait), 5, backstop=5)
    late = [f"{m['what']} ({'its process died, its child may still finish: check the remote' if m['dead'] else 'process ' + str(m['pid'])}, since {stops.hhmm(m.get('at'))})" for m in stops.in_flight(s)]
    for f in glob.glob(osp.join(glob.escape(paths.kit_path('deploys')), 'running-*.json')):
        j = jsonio.read_json(f)
        if all_ or not isinstance(j, dict) or stops.covers(s, stops.unit_of(own=False, mrs=j.get('mrs'), agent=j.get('agent'))):
            late.append(f'deploy {osp.basename(f)[8:-5]} (it goes on at its target)')
    ok, bad = [a + b for a, b in zip((ok, bad), _take_back(s))]   # and what a call under way armed meanwhile
    if ok or bad:
        stops.note_stop(s['id'], disarmed=ok + bad)
    why = f"STOP ({word or 'the owner'})"
    ids = stops.both_ids([task])
    of_task = lambda b: bool(its := {t.lower() for t in util.item_tasks(b.get('items'))}) and its <= ids
    rows = [b for b in _main('board') if b.get('status') != 'left' and util.holder_alive(b) is not False and (of_task(b) or stops.covers(s, stops.unit_of(own=False, agent=b.get('agent'), run=b.get('run'))))
            and (not run or str(b.get('run') or '').lower() in ('', run.lower()))]   # an agent of that name in another run works on
    mine = {b.get('session') for b in rows}
    but = lambda b: [w for x in _main('board') if x.get('agent') == b['agent'] and x.get('session') not in mine and x.get('status') != 'left' and util.holder_alive(x) is not False
                     and str(x.get('run') or '').lower() != str(b.get('run') or '').lower() for w in x.get('worktrees') or []]   # the same name at work in another run
    builds = stop_agent_builds('*', why) if all_ else [x for b in rows for x in stop_agent_builds(b['agent'], why, list(b.get('worktrees') or []), but(b))]
    marked = [r for r in launch.stopped_runs(hours=24, all_=True) if all_ or str(r.get('run')).lower() == run.lower()]   # param-ok: what `start` finds without a mark
    for r in marked:   # however long the stop holds, `start` finds the run
        start.set_launch_field([r.get('file'), r.get('selfFile')], 'paused', s['at'])
    print(f"STOPPED {stops.names(s)}: no push, merge, deploy or tracker write of it goes out")
    for x in late:
        print(f'  still under way, not cut: {x}')
    if ok:
        print(f"  merge when green taken back: {', '.join(ok)}")
    if bad:
        print(f"  merge when green NOT taken back, cancel it on the MR now: {', '.join(bad)}")
    if builds:
        print(f"  builds and tests ended: {'; '.join(builds)}")
    if rows or marked:
        print(f"  now TaskStop: {', '.join(dict.fromkeys([str(r.get('run')) for r in marked] + [str(b.get('agent')) for b in rows]))}")
    print(f"  files, commits and the local env are kept. Again: bossy.py start {'-All' if all_ else f'-Run {run}' if run else f'-Task {task}'}")
    return 1 if bad else 0
