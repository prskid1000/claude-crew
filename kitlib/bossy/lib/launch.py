"""Launch records and stopped runs (port of bossy.py budget L268-295, launch L297-542): records for resume after a restart,
the run budget, the stopped-run scan health and start read.
Usage: bossy.py launch -List [-Brief] | -Self ... | -Done ... | -RunId <id> -Script <wf> ...; bossy.py budget [-Plan ..] [-Run <run>].
Names other areas call: launch_run_name, self_launch_file, stopped_runs, list_lines, resolve_run_id, lineage, add_resume_config,
workflow_steps, workflow_config.
Exit codes: 0 ok · 1 MISMATCH / MISSING / LIVE (live clone lags) / not recorded / REFUSED · 2 usage.
Sections: L17-30 helpers · L33-104 budget · L107-234 names · L237-429 stopped · L432-472 run id · L475-724 launch ·
  L727-854 workflow config"""
import contextlib, datetime, glob, json, re, struct
import os.path as osp

from _kit import cli, clock, config, jsonio, paths, status, stops
from bossy.lib import util
from bossy.lib.util import fparam, param


# ---- helpers: names, times, JSON
def _leaf(p):
    return re.split(r'[\\/]', str(p or ''))[-1]


_member = jsonio.member


def _at(o, key='at'):
    return util.parse_at((o or {}).get(key))


def _launches(create=True):
    return paths.kit_path('launches', create=create)


# ---- budget: agent budget (tool compaction point), plan run cap, run spend
def plan_cap(plan, tool=''):
    """Parse `-PlanCap` role/model budget spec ('role/model:n,...' or '/@phase=default')."""
    ex = config.example().get('budget') or {}
    cap, est, memo = 0, 0.0, {}
    rx = r'^\s*([\w-]+)(?:/([^:]*))?:(\d+)\s*$'
    from bossy.lib import budget as bud
    for p in [x for x in str(plan or '').split(',') if re.match(rx, x)]:
        m = re.match(rx, p)
        role, mod, n, has_m = m.group(1), m.group(2) or '', int(m.group(3)), '/' in p
        ph = re.match(r'^@([\w-]+)=(.*)$', mod)
        if ph:
            mod = str(config.setting(f'models.{ph.group(1)}', ph.group(2)))
        if has_m:
            mod = bud.resolve_plan_model(mod, tool)
            if (mod, role) not in memo:   # per agent: its handoff (agentCap, else handoffAt x window), not the model window
                memo[(mod, role)] = bud.budget(tool=tool, model=mod, role=role).get('handoff') or 0
            cap += n * memo[(mod, role)]
        est += n * float(util.param('budget.estimate', float(_member(ex.get('estimate'), role) or 0), role) or 0)
    return {'cap': int(round(cap)), 'estimate': int(round(est)), 'perModel': {m: v for (m, _r), v in memo.items()}}


@cli.aliases(json_=['Json'])
def budget(*, tool='', model='', window: int = 0, plan='', run='', json_=False, usage=False):
    """Compute and print multi-agent token/spend budget plan for a run wave."""
    from bossy.lib import usage as usage_mod
    if usage:   # detached: a week's backlog (~150 s) once, then new lines only
        usage_mod.show_usage(util.fparam('usage.passSec'), json_)
        return 0
    from bossy.lib import supervise_report
    if run:
        sfs = sorted([o for o in util.read_json_files(_launches(), 'self-*.json') if o.get('run') == run], key=lambda o: _at(o) or util.now(), reverse=True)
        if not sfs:   # outside a workflow (lib/usage.py)
            return usage_mod.write_board_run_budget(run, json_)
        sf = sfs[0]
        wf = sf.get('wfDir') if sf.get('wfDir') and osp.exists(sf['wfDir']) else None
        if not wf:
            t = supervise_report.find_transcript(f"-Run '{run}' ", 'agent-*.jsonl')
            wf = osp.dirname(t) if t else None
        from _kit import os_
        files = sorted(glob.glob(osp.join(glob.escape(wf), 'agent-*.jsonl'))) if wf else []
        sp = [(os_.spend(f) or {}).get('spend') or 0 for f in files]
        o = {'run': run, 'spent': int(sum(sp)), 'agents': len(sp), 'cap': int(sf.get('cap') or 0), 'estimate': int(sf.get('estimate') or 0),
             'stopAt': float(sf.get('stopAt') or 0), 'minutes': round(worked_minutes(files))}
        util.update_entry(sf['_file'], lambda j: {**j, 'wfDir': wf, 'spent': o['spent']})
        print(jsonio.compact(o) if json_ else f"run {run}: spent {o['spent']} of the cap {o['cap']} ({o['agents']} agents; stop at {round(o['stopAt'] * 100)}%)")
        return 0
    from bossy.lib import budget as bud
    b = dict(bud.budget(tool=tool, model=model, window=window))
    if plan:
        c = plan_cap(plan, tool)
        b.update(cap=c['cap'], estimate=c['estimate'])
    if json_:
        print(jsonio.compact(b))
        return 0
    print(f"budget: {b.get('tool')} {b.get('model') or '(default model)'}: {b.get('budget')} tokens, handoff at {b.get('handoff')} ({b.get('row')}: {b.get('source')})")
    if plan:
        stop = b['cap'] * float(b.get('runStopAt') or 0)
        print(f"plan cap {b['cap']}, estimate {b['estimate']}: new items stop at {round(stop)}{' - OVER: split the run (batch)' if b['estimate'] > stop else ''}")
    return 0


def worked_minutes(files, now=None):
    """Minutes in which an agent of the run was at work: its transcripts' spans (first line to last write), overlaps counted once. A pause has no agent."""
    now, spans, total, end = now or util.now(), [], 0.0, 0.0
    for f in files:
        with contextlib.suppress(OSError, ValueError, AttributeError), open(f, encoding='utf-8', errors='replace') as fh:
            if at := util.parse_at(json.loads(fh.readline()).get('timestamp')):
                spans.append((at.timestamp(), min(osp.getmtime(f), now.timestamp())))
    for a, b in sorted(spans):
        total, end = total + max(0.0, b - max(a, end)), max(end, b)
    return total / 60


# ---- names: args canon, run names, resume keys
def args_canon(v, html=False):
    """Hash sorted canonical JSON lines from parsed launch args (excluding argsFile); html: strings as a workflow sees them (& < > escaped)."""
    out = []

    def walk(x, p):
        if isinstance(x, dict):
            for k, y in x.items():
                if p or k != 'argsFile':
                    walk(y, f'{p}.{k}')
        elif isinstance(x, list):
            for i, y in enumerate(x):
                walk(y, f'{p}.{i}')
        elif x is None:
            out.append(f'{p}\tobject:null')
        elif isinstance(x, str):
            out.append(f"{p}\tstring:{x.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;') if html else x}")
        elif isinstance(x, bool):
            out.append(f"{p}\tboolean:{str(x).lower()}")
        else:
            out.append(f"{p}\tnumber:{struct.unpack('<Q', struct.pack('<d', float(x) + 0.0))[0]}")
    walk(v, '')
    return paths.fnv('\n'.join(sorted(out, key=lambda s: s.encode('utf-16-be'))))   # ordinal = UTF-16 code units


def launch_args_json(r):
    """Get-LaunchArgsJson: the args as launched (raw, the args file, else the stored args)."""
    if r.get('argsRaw'):
        return str(r['argsRaw'])
    if r.get('argsFile') and osp.exists(r['argsFile']):
        return read_args(r['argsFile']).strip()
    return jsonio.compact(r.get('args'))


def self_launch_file(leaf, run, fnv=''):
    """Get-SelfLaunchFile."""
    lf = re.sub(r'[^\w.-]', '_', re.sub(r'\.js$', '', str(leaf)))
    return osp.join(_launches(), f"self-{lf}-{re.sub(r'[^\w.-]', '_', str(run))}{f'-{fnv}' if fnv else ''}.json")


def launch_run_name(a):
    """Get-LaunchRunName: the run name a workflow derives from its args (= buildy.js RUN, testy.js RUN0)."""
    if not isinstance(a, dict) or not a:
        return ''
    if a.get('run'):
        return str(a['run'])
    if a.get('brief'):
        bw = re.findall(r'[a-z0-9]+', re.sub(r'\.md$', '', _leaf(a['brief']).lower()))[:3]
        return f"buildy-{'-'.join(bw) if bw else 'wave'}"
    worker = f"-{a['instance']}" if a.get('instance') else ''
    if a.get('runDir'):
        return _leaf(str(a['runDir']).rstrip('\\/')) + worker
    if a.get('select'):
        return re.sub(r'^(?!testy-)', 'testy-', str(a.get('name') or a.get('target') or 'run')) + worker
    return ''


def resume_keys(s):
    """List resume brief keys generated by start (`<slug>.resume.md`) in launch metadata."""
    return [f'{paths.slug(x)}.resume.md' for x in (s.get('runId'), s.get('run')) if x]


def parent_key(a):
    """Extract normalized lowercase parent brief key referenced by a relaunch's args."""
    lf = re.split(r'[\\/]', str((a or {}).get('brief') or '') if isinstance(a, dict) else '')[-1]
    return lf.lower() if re.search(r'\.resume\.md$', lf) else None


def _file_args(r):
    """The args of a launch that names only their file ({argsFile}); {} = none readable."""
    f = (r.get('args') or {}).get('argsFile') if isinstance(r.get('args'), dict) else ''
    return jsonio.read_json(f) or {} if f else {}


_ARGS = {}


def run_args(s):
    """Read args JSON from self record (or fallback to launch record)."""
    if s.get('selfFile'):
        if s['selfFile'] not in _ARGS:
            _ARGS[s['selfFile']] = (jsonio.read_json(s['selfFile']) or {}).get('args')
        return _ARGS[s['selfFile']]
    return (s.get('record') or {}).get('args')


def agent_keys(a):
    """Extract deduplicated '<id>|<item>' pairs from launched brief items (stripping parenthetical retry suffixes)."""
    out = []
    for g in [g for g in ((a or {}).get('agents') or [] if isinstance(a, dict) else []) if isinstance(g, dict)]:   # a resume launch lists agents as plain strings
        for i in re.split(r',(?![^()]*\))', str(g.get('items') or '')):
            i = re.sub(r'\s+', ' ', re.sub(r'\([^()]*\)', '', i)).strip().lower()
            k = f"{str(g.get('id') or '').lower()}|{i}"
            if i and k not in out:
                out.append(k)
    return out


def lineage(s, wf_dirs=()):
    """Trace relaunch ancestry chain -> {since, runs, ids}."""
    al = [o for o in util.read_json_files(paths.kit_path('launches')) if o.get('script') and o.get('at')]
    o = {'since': util.parse_at(s.get('at')), 'runs': [s.get('run')], 'ids': [x for x in [s.get('runId')] if x]}
    a, before = run_args(s), util.parse_at(s.get('at'))
    for _ in range(10):
        pk = parent_key(a)
        if not pk:
            break
        par = sorted([p for p in al if _at(p) < before and pk in resume_keys(p)], key=_at)[-2:]
        if not par:
            break
        a = None
        for p in par:
            t = _at(p)
            if p.get('runId'):
                o['ids'].append(p['runId'])
            m = p if p.get('run') else None   # not by time: runs share a minute
            if not m and p.get('runId'):
                m = next((x for x in al if x.get('run') and 'self-' in x['_file'] and abs((_at(x) - t).total_seconds()) <= util.fparam('launch.pairGapMinutes') * 60
                          and resolve_run_id({'selfFile': x['_file'], 'leaf': _leaf(x.get('script')), 'run': x['run']}, wf_dirs, fnv_only=True) == p['runId']), None)
            for x in [y for y in (p, m) if y]:
                o['since'] = min(o['since'], _at(x))
                before = min(before, _at(x))
            if m:
                o['runs'].append(m.get('run'))
                a = a or m.get('args')
    o['runs'] = list(dict.fromkeys(x for x in o['runs'] if x))
    o['ids'] = list(dict.fromkeys(o['ids']))
    return o


# ---- stopped: launches with no live holder (a later launch supersedes)
def stopped_runs(hours=24, all_=False, raw=False):
    """Get-StoppedRuns -> [dict(runId, leaf, script, run, at, last, file, selfFile, runDir, record, paused; left: the areas no relaunch took)]."""
    d, since = _launches(), util.now() - datetime.timedelta(hours=hours)
    selfs = util.read_json_files(d, 'self-*.json')
    records = sorted([r for r in util.read_json_files(d) if not _leaf(r['_file']).lower().startswith('self-') and r.get('script')],
                     key=lambda r: osp.getmtime(r['_file']))   # args dumps are no launches
    if raw:
        return stopped_runs_of(records, selfs, since, True)
    latest = {}
    for sc, rn, at in [(x.get('script'), x.get('run'), x.get('at')) for x in selfs] + [(x.get('script'), launch_run_name(x.get('args')), x.get('at')) for x in records]:
        t = util.parse_at(at)
        if not t:
            continue
        k = f'{_leaf(sc)}|{rn}'
        if k not in latest or t > latest[k]:
            latest[k] = t
    runs = [s for s in stopped_runs_of(records, selfs, since, all_)
            if s['paused'] or latest.get(f"{s['leaf']}|{s['run']}") is None or latest[f"{s['leaf']}|{s['run']}"] <= s['last'] + datetime.timedelta(minutes=10)]   # param-ok: clock slack, launch vs its record
    runs = _group_last(runs)
    by = {}
    for s in runs:
        by.setdefault(f"{s['leaf']}|{s['run']}", []).append(s)
    runs = [sorted(g, key=lambda s: s['last'] or clock.MIN)[-1] for g in by.values()]
    views = []   # superseded: relaunched, or a later run of the same agents and tasks
    for v in selfs + [r for r in records if isinstance(r.get('args'), dict) and (r['args'].get('agents') or r['args'].get('brief'))]:
        t = _at(v)
        if t:
            views.append({'file': v['_file'], 'leaf': _leaf(v.get('script')), 'run': v.get('run') or launch_run_name(v.get('args')), 'at': t,
                          'parent': parent_key(v.get('args')), 'agents': agent_keys(v.get('args'))})
    def keep(s):
        mine = agent_keys(run_args(s))
        if kids := [v for v in views if v['parent'] in resume_keys(s) and v['at'] > s['at']]:   # a run name can be reused
            took = {k for v in kids for k in v['agents']}
            mine = [k for k in mine if k not in took]
            if not mine or not all(v['agents'] for v in kids):   # a relaunch that names no areas took them all
                return False
            s['left'] = [g['id'] for g in run_args(s)['agents'] if any(k.startswith(f"{str(g.get('id')).lower()}|") for k in mine)]
        if not mine:
            return True
        return not [v for v in views if v['leaf'] == s['leaf'] and v['run'] != s['run'] and v['at'] > s['last'] and v['file'] not in (s['file'], s['selfFile'])
                    and not [k for k in mine if k not in v['agents']]]
    return [s for s in runs if keep(s)]


def _wf_dir(s):
    """The workflow folder of a stopped run: from its self record, else the one named by its run id; '' = none."""
    wd = str((jsonio.read_json(s['selfFile']) or {}).get('wfDir') or '') if s.get('selfFile') else ''
    return wd or next((str(d) for d in status.workflow_dirs() if _leaf(d) == s['runId']), '') if wd or s.get('runId') else ''


def _writes(wd):
    return [osp.getmtime(x) for x in glob.glob(osp.join(glob.escape(wd), '*.jsonl'))] if wd else []


def last_life(s):
    """When a cut run last did something: its workflow folder's last write, else its launch (stored form)."""
    return clock.stored(max([datetime.datetime.fromtimestamp(m, datetime.timezone.utc) for m in _writes(_wf_dir(s))] + [s['last']]))


def _end_file(wd):
    wd = str(wd or '').replace('\\', '/').rstrip('/')
    return osp.join(osp.dirname(osp.dirname(osp.dirname(wd))), 'workflows', f'{_leaf(wd)}.json') if wd else ''


def run_end(wd):
    """The end Claude Code wrote for the run of this workflow folder: completed, failed (its own error), killed; '' = none, or it went on since."""
    f = _end_file(wd)
    end = str((jsonio.read_json(f) or {}).get('status') or '') if f and osp.isfile(f) else ''
    return '' if end == 'running' or end and max(_writes(wd), default=0) > osp.getmtime(f) + 60 else end   # param-ok: its last agent's file is flushed after it


def failed(s):
    """This stopped run ended with its own error: no crash cut it."""
    return run_end(_wf_dir(s)) == 'failed'


def mark_cut(hours=24 * 400):   # as crash.AGE: what the gate reads gets its mark
    """Stamp `crashed` on the records of every run a crash cut (its last life, not when somebody noticed): from then on the ask names it."""
    from bossy.lib import stop
    stop.close_finished_runs(hours)   # finished, never closed: not cut
    for s in [s for s in stopped_runs(hours=hours) if not (s.get('paused') or failed(s))]:
        at = last_life(s)
        told = lambda j, at=at: j.get('crashed') and util.parse_at(at) <= util.parse_at(j.get('noticed') or j['crashed'])   # it went on after its mark: cut again
        for x in [f for f in (s.get('file'), s.get('selfFile')) if f]:
            try:
                util.update_entry(x, lambda j, at=at, told=told: None if told(j) else {**j, 'crashed': at, 'noticed': paths.kit_stamp()})
            except Exception:   # noqa: BLE001 (one bad record never keeps the others unmarked)
                pass


def _group_last(runs):
    """Runs without an id + per run id the newest launch (Group-Object order: first seen)."""
    by = {}
    for s in [s for s in runs if s.get('runId')]:
        by.setdefault(s['runId'], []).append(s)
    return [s for s in runs if not s.get('runId')] + [sorted(g, key=lambda s: s['at'] or clock.MIN)[-1] for g in by.values()]


def stopped_runs_of(records, selfs, since, all_):
    """Get-StoppedRunsOf: launch records paired with their self records; then self records nobody paired."""
    used, live_ids, out = {}, {}, []
    alive = util.holder_alive
    for r in [r for r in records if r.get('runId') and not r.get('completed') and alive(r) is True]:   # a resumed run: live by its new record or folder
        live_ids[r['runId']] = True
    from bossy.lib import supervise_resources
    for s in [s for s in selfs if s.get('wfDir') and not s.get('completed')]:
        sid = _leaf(str(s['wfDir']).rstrip('\\/'))
        if not live_ids.get(sid) and supervise_resources.run_live(str(s['wfDir']), []):
            live_ids[sid] = True
    wf_of = lambda x: _leaf(str(x.get('wfDir') or '').rstrip('\\/'))
    named = {r['runId'] for r in records if r.get('runId')}
    for r in [r for r in records if not r.get('completed')]:
        at = _at(r) or datetime.datetime.fromtimestamp(osp.getmtime(r['_file']), datetime.timezone.utc)
        if at < since and not r.get('paused') and not (all_ and alive(r) is True):   # paused: waits however long; -All: a live one, any age
            continue
        if not all_ and not r.get('paused') and (alive(r) is True or (r.get('runId') and live_ids.get(r['runId']))):
            for so in [x for x in selfs if x.get('wfDir') and wf_of(x) == r.get('runId')]:
                used[so['_file']] = True
            continue
        leaf, run = _leaf(r.get('script')), launch_run_name(r.get('args')) or launch_run_name(_file_args(r))
        free = [x for x in selfs if not used.get(x['_file']) and _leaf(x.get('script')) == leaf and (wf_of(x) in ('', r.get('runId')) or run and not r.get('runId') and x.get('run') == run and wf_of(x) not in named)]   # a self record bound to another run is never this one's; a launch that names no id: by its run name, never one another launch names
        own = [x for x in free if r.get('runId') and wf_of(x) == r['runId']]   # its own, bound by wfDir: before any nearest in time, any gap
        if not own and free:   # a self record written after this run's end is of the same name launched again
            wd = _wf_dir({'runId': r.get('runId')})
            end = osp.getmtime(_end_file(wd)) if run_end(wd) else None
            later = [x for x in free if end and _at(x) and _at(x).timestamp() > end]
            if not (all_ or r.get('paused')) and any(run and x.get('run') == run for x in later):   # launched again: the new record speaks for the run
                continue
            free = [x for x in free if x not in later]
        free = own or free
        gap = lambda x: abs(((_at(x) or at) - at).total_seconds()) / 60
        sf = min(own, key=gap)['_file'] if own else next((x['_file'] for x in sorted([x for x in free if run and x.get('run') == run], key=gap)), None)
        near = sorted([x for x in free if gap(x) <= 30], key=gap)
        bp = lambda x: str(x or '').replace('\\', '/').split('/')[-1].lower()   # typed args: brief file name only
        rb = (r.get('args') or {}).get('brief') if isinstance(r.get('args'), dict) else None
        if not sf:
            pick = [x for x in near if rb and bp((x.get('args') or {}).get('brief')) == bp(rb)] + ([] if run else near)   # a known name: never another run's record
            sf = pick[0]['_file'] if pick else None
        last = at
        if sf:
            used[sf] = True
            so = jsonio.read_json(sf) or {}
            if so.get('completed'):   # owner-stopped ends the launch
                continue
            if not (all_ or r.get('paused') or so.get('paused')) and (alive(so) is True or (so.get('wfDir') and live_ids.get(wf_of(so)))):   # the launch record may name no process
                if not own and run and so.get('run') != run:
                    del used[sf]   # another run's, only near in time: this one was cut before it wrote its own
                    sf, so = None, {}
                elif not run_end(_wf_dir({'selfFile': sf, 'runId': r.get('runId')})):
                    continue
            run = so.get('run') or run
            if _at(so) and _at(so) > last:
                last = _at(so)
        out.append({'runId': r.get('runId'), 'leaf': leaf, 'script': r.get('script'), 'run': run, 'at': at, 'last': last, 'file': r['_file'],
                    'selfFile': sf, 'runDir': r.get('runDir'), 'record': r, 'paused': r.get('paused')})
    for s in [s for s in selfs if not used.get(s['_file']) and not s.get('completed') and (s.get('paused') or (_at(s) and _at(s) >= since) or (all_ and alive(s) is True))]:
        if not all_ and not s.get('paused') and (alive(s) is True or (s.get('wfDir') and live_ids.get(wf_of(s)))):
            continue
        # only a completed record of THIS launch hides it
        if [r for r in records if r.get('completed') and launch_run_name(r.get('args')) == s.get('run') and _at(r) and abs((_at(r) - _at(s)).total_seconds()) <= util.fparam('launch.pairGapMinutes') * 60]:
            continue
        a = s.get('args') if isinstance(s.get('args'), dict) else {}
        out.append({'runId': None, 'leaf': _leaf(s.get('script')), 'script': s.get('script'), 'run': s.get('run'), 'at': _at(s), 'file': None, 'selfFile': s['_file'],
                    'runDir': s.get('runDir') or a.get('runDir'), 'record': None, 'paused': s.get('paused'), 'last': _at(s)})
    return out


def list_lines(hours=24, brief=False):
    """launch -List lines: stopped runs, then unpublished QA runs; the tail line unless brief."""
    from bossy.lib import sessions
    run_owner = sessions.run_owner
    out = []
    for s in stopped_runs(hours=hours):
        ow = run_owner(s)
        if ow:
            out.append(f"owned by {ow}: {s['leaf']} run {s['run']} (start it there)")
        elif s.get('runId'):
            out.append(f"{'stopped ' if s['paused'] else ''}{s['leaf']} run {s['run']} ({s['runId']})")
        else:
            out.append(f"{'stopped ' if s['paused'] else ''}{s['leaf']} run {s['run']}: launched, run id never recorded (bossy.py start -List finds it; finished: launch -Done -Run '{s['run']}')")
    for q in orphan_qa(max(hours, 48)):
        out.append(f"owned by {q['owner']}: QA run {q['run']} (finalize it there)" if q.get('owner') else
                   f"QA run {q['run']}: {len(q.get('codes') or [])} item(s) tested, never published ({', '.join(q.get('codes') or [])}): pokey.py finalize")
    if out and not brief:
        out.append('what is done and left, finalize lines: bossy.py start -List')
    return out


def orphan_qa(hours):
    """Get-OrphanQaItems (outcomes, area bossy part b): none while it is not ported (health's run lines stay)."""
    from bossy.lib import outcomes
    return list(outcomes.orphan_qa_items(hours=hours) or [])


# ---- run id: from the launch -Self transcript, args hash first
_RUN_IDS = {}


def _grep(f, rx):
    try:
        with open(f, encoding='utf-8', errors='replace') as fh:
            return any(rx.search(line) for line in fh)
    except OSError:
        return False


def resolve_run_id(s, wf_dirs, fnv_only=False):
    """Resolve-KitRunId: the workflow folder whose transcript recorded this launch; fnv_only: run name in 2+ transcripts = unknown."""
    k = f"{s.get('selfFile')}|{fnv_only}"
    if k in _RUN_IDS:
        return _RUN_IDS[k]
    sj = (jsonio.read_json(s['selfFile']) if s.get('selfFile') else None) or {}
    fv = str(sj.get('fnv') or '')
    base = re.escape(f"launch -Self -Script {s.get('leaf')} -Run '{s.get('run')}' ")
    agents = lambda d: sorted(glob.glob(osp.join(glob.escape(d), 'agent-*.jsonl')))
    own = [d for d in wf_dirs if fv and sj.get('wfDir') and osp.normcase(d) == osp.normcase(str(sj['wfDir']).rstrip('\\/'))]   # budget -Run stored its folder
    if own:
        rx = re.compile(f'{base}.*-Fnv {fv}', re.I)
        if any(_grep(f, rx) for f in agents(own[0])):
            _RUN_IDS[k] = _leaf(own[0])
            return _RUN_IDS[k]
    rid = None
    for rs in ([f'{base}.*-Fnv {fv}'] if fv else []) + ([] if fnv_only else [base]):
        rx = re.compile(rs, re.I)
        hit = []
        for d in wf_dirs:
            if any(_grep(f, rx) for f in agents(d)):
                hit.append(d)
                if len(hit) == 2:
                    break
        if len(hit) == 1 or (hit and rs != base):
            rid = _leaf(hit[0])
            break
    _RUN_IDS[k] = rid
    return rid


# ---- launch: the verb
@cli.aliases(list_=['List'], self_=['Self'])
def launch(*, run_id='', script='', args_json='', args_file='', run_dir='', session='', done=False, list_=False, brief=False, hours: int = 24,
           self_=False, run='', fnv='', canon='', plan='', check=False, no_tasks=False, verify=False, tasks=False):
    """Launch and supervise agent workflow runs (`bossy.py launch`)."""
    kit, d = paths.KIT_DIR, _launches()
    run_id = str(run_id or '').strip().strip('\'"')
    safe = lambda i: re.sub(r'[^\w.-]', '_', i)
    if args_file and not osp.exists(args_file):   # relative '.claude/.runtime/...': from the workspace root, not the cwd
        c = ([osp.join(osp.dirname(kit), args_file)] if not osp.isabs(args_file) else []) + [osp.join(d, _leaf(args_file))]
        args_file = next((x for x in c if osp.exists(x)), '')
        if not args_file:
            print(f'MISMATCH: args file not found (looked in the workspace root and {d}): write it there again, then re-run')
            return 1
    if self_:
        return _launch_self(script, run, args_file, fnv, canon, plan, run_dir, verify, no_tasks)
    from bossy.lib import outcomes, supervise_resources
    if tasks:
        return outcomes.launch_tasks_verb(run, args_file)
    if check:   # the coordinator, before a /buildy launch
        if not args_file:
            print('usage: launch -Check -ArgsFile <args .json> [-Script testy.js]')
            return 2
        util.emit(add_launch_override(args_file, _leaf(script) if script else ''))   # MODEL OVERRIDE: the file changed
        a = jsonio.read_json(args_file)
        if isinstance(a, dict) and a.get('runDir'):   # a testy run folder: never one holding an older run's results
            from pokey.lib.results import stale_items, stale_text
            if stale := stale_items(osp.join(osp.dirname(paths.KIT_DIR), str(a['runDir'])), a.get('only')):
                util.emit([stale_text(stale)])
                return 1
        if script and not _leaf(script).lower().startswith('buildy'):
            return 0
        tl, rc = outcomes.test_launch_tasks(None, file=args_file)   # was (file=..): a TypeError on every -Check
        util.emit(tl)
        return rc
    if done:
        return _launch_done(run_id, run, d, safe)
    if not list_:
        if not run_id or not script:
            cli.stop('record a launch with -RunId <id> -Script <path> and -ArgsJson <json> or -ArgsFile <file>')
        raw = _read(args_file) if args_file else (args_json or '{}')
        try:
            a = json.loads(raw)
        except ValueError as e:
            cli.stop(f'the args are not valid JSON: {e}')
        if not run_dir and isinstance(a, dict) and a.get('runDir'):
            run_dir = str(a['runDir'])
        from _kit import proc
        rec = {'runId': run_id, 'script': script, 'args': a, 'argsFile': osp.abspath(args_file) if args_file else None, 'runDir': run_dir or None,
               'session': session or None, 'at': paths.kit_stamp(), 'completed': None, **(proc.holder() or {})}
        f = osp.join(d, f'{safe(run_id)}.json')
        jsonio.write_state(f, rec)
        print(f'[launch] recorded {run_id} ({_leaf(script)}) -> {f}')
        for x in supervise_resources.update_self_holder(d, run_id, script) or []:
            print(f'[launch] {x}')
        ln = launch_run_name(a)
        if ln:
            s = stops.stop_for(run=ln)
            util.emit(stops.refusal(s, f'run {ln}') if s else None)
        return 0
    util.emit(list_lines(hours=hours, brief=brief))
    return 0


def _read(f):
    with open(f, encoding='utf-8-sig', newline='') as fh:
        return fh.read()


def read_args(f):
    """An args file's text as hashed (-Self, -Tasks, resume): BOM dropped, bytes kept (CRLF too), trailing line ends cut."""
    return _read(f).rstrip('\r\n')


def _launch_self(script, run, args_file, fnv, canon, plan, run_dir, verify, no_tasks):
    if not (script and run and args_file):
        print("usage: launch -Self -Script <wf>.js -Run <run> -ArgsFile <file> -Fnv <hash> [-RunDir <dir>] [-Plan 'role/model:n,..']")
        return 2
    raw = read_args(args_file)
    got = paths.fnv(raw)
    if fnv and got != fnv.strip().lower() and not canon:
        print(f'MISMATCH: the file hashes to {got}, not {fnv} ({len(raw)} chars): write the args again, byte for byte')
        return 1
    try:
        a = json.loads(raw)
    except ValueError as e:
        print(f'MISMATCH: not valid JSON ({e})')
        return 1
    if canon:   # same values, other bytes (escapes, spacing): recorded under the workflow's -Fnv, the one its transcript names
        cg = args_canon(a)
        if canon.strip().lower() not in (cg, args_canon(a, html=True)):   # workflow args arrive with & < > HTML-escaped (wf_c53bec22-412)
            print(f'MISMATCH: the args file differs from the args this workflow runs with (canon {cg}, workflow {canon}): it holds other args; rewrite it from the launch args')
            return 1
        got = fnv.strip().lower() or got
    from _kit import proc
    leaf, ad = _leaf(script), a if isinstance(a, dict) else {}
    rec = {'script': osp.join(paths.KIT_DIR, 'workflows', leaf), 'run': run, 'args': a, 'argsRaw': raw, 'runDir': run_dir or ad.get('runDir'),
           'fnv': got, 'at': paths.kit_stamp(), **(proc.holder() or {})}
    from bossy.lib import budget as budget_lib, outcomes, testplan
    if s := stops.stop_for(run=run, tasks=[t for x in ad.get('agents') or [] if isinstance(x, dict) for t in util.item_tasks(x.get('items'))]):   # a stopped run or task starts no agent
        ag = [x for x in ad.get('agents') or [] if isinstance(x, dict)]
        held = [str(x.get('id')) for x in ag if stops.stop_for(run=run, tasks=util.item_tasks(x.get('items')))]
        print(stops.refusal(s, f'launch of {run}') + (f". Only {', '.join(held)} {'is' if len(held) == 1 else 'are'} stopped: launch the other areas without {'it' if len(held) == 1 else 'them'}" if 0 < len(held) < len(ag) else ''))
        return 1
    if leaf.lower().startswith('buildy'):   # the owner's yes on briefy's plan summary (outcomes.plan_gate); supervise flags a run without
        rec['planDecision'] = outcomes.plan_gate(ad).get('id')
    bud = None
    if plan:
        c, b0 = plan_cap(plan), budget_lib.budget()
        bud = {'cap': c['cap'], 'estimate': c['estimate'], 'stopAt': b0.get('runStopAt'), 'handoffAt': b0.get('handoffAt'), 'plan': plan,
               'runMinutes': int(config.setting('budget.runMinutes', 0) or 0)}
        rec.update(cap=c['cap'], estimate=c['estimate'], stopAt=b0.get('runStopAt'), plan=plan)
    sf = self_launch_file(leaf, run, got)
    if verify and not osp.exists(sf):
        print(f'MISSING: no record {sf}')
        return 1
    stem = osp.basename(self_launch_file(leaf, run))[:-5]
    first = not any(re.fullmatch(re.escape(stem) + r'-[0-9a-f]+\.json', osp.basename(x)) for x in glob.glob(osp.join(glob.escape(osp.dirname(sf)), stem + '-*.json')))
    if not verify and first:   # a run's first record (any args; a continuation keeps its script): a launch right after a landing runs the landed kit (learny-3)
        if (bf := str(ad.get('brief') or '')) and osp.isabs(bf) and not osp.isfile(bf):   # learny-11: agents read a brief path that was never written
            alt = next((x for x in (osp.splitext(bf)[0], bf + '.md') if x != bf and osp.isfile(x)), '')
            print(f"MISSING: brief {bf} is not a file{f' ({alt} is: rename it to the path the args name)' if alt else ''}; write it, then launch again")
            return 1
        lag = outcomes.live_clone_lag(run)
        if 'not pulled' in lag or 'pull failed' in lag:
            print(f'LIVE {lag}: the live clone lags origin/main; relaunch once it is pulled (bossy.py upkeep -PullOnly)')
            return 1
        d = proc.run_exe('git', ['-C', paths.KIT_DIR, 'diff', '--name-only', 'ORIG_HEAD', 'HEAD', '--', 'workflows'], timeout=60) if lag.endswith('pulled') else None   # param-ok: hang bound
        if d is not None and (d.code or (d.out or '').strip()):   # unknown diff = changed: a relaunch is cheap, an old script is not
            print(f'LIVE {lag}: workflows/ changed, this run holds the old script; relaunch it, do not retry')
            return 1
    wcf = workflow_config(a, leaf) or {}
    rec['steps'] = {k: v for k, v in (wcf.get('steps') or {}).items() if k != 'refused'}   # the run's pinned settings: note inject --run, settings mode use (LIVE)
    if not verify:
        jsonio.write_state(sf, rec)
    ln = ([f'BUDGET {jsonio.compact(bud)}'] if bud else []) + [f'CONFIG {json.dumps(wcf, separators=(",", ":"))}']   # ASCII: the workflow reads this line
    print(f'RECORDED {leaf} {run} (fnv {got})')
    util.emit(ln)
    for sr in ((wcf.get('steps') or {}).get('refused') or []):   # the workflow stops before any agent
        print(f'STEPS REFUSED {sr}')
    if leaf.lower().startswith('buildy') and not no_tasks:   # TASKS REFUSED: buildy.js refuses; AREA TASK lines
        tl = list(outcomes.format_launch_lines(outcomes.launch_task_steps(a, run, sf, verify)) or [])
        ln += tl
        util.emit(tl)
    if leaf.lower().startswith('testy'):
        util.emit(testplan.launch_plan_lines(a, rec['runDir']))
    util.emit(outcomes.launch_sum(ln))   # last: a relay cut short or re-worded (task lines too) is refused
    return 0


def learn_pending(hits, wf_dirs, now=None):
    """REFUSED lines for runs still live (a folder .jsonl written within supervise.stuckMinutes) whose workflow has a Learn phase
    that has not returned and whose journal has not ended: -Done would drop the agents' lessons (lesson testy-run-ends-via-launch)."""
    from bossy.lib import supervise_resources
    sm = util.fparam('supervise.stuckMinutes', None)
    q, out = (now or util.now().timestamp()) - 60 * float(sm), []
    for h in hits:
        wf = osp.join(paths.KIT_DIR, 'workflows', str(h.get('leaf') or ''))
        rid = h.get('runId') or resolve_run_id(h, wf_dirs)
        d = next((str(w) for w in wf_dirs if rid and _leaf(w) == rid), '')
        if not d or not osp.isfile(wf) or "phase('Learn')" not in (jsonio.read_text(wf) or ''):
            continue
        if not any(osp.getmtime(f) > q for f in glob.glob(osp.join(glob.escape(d), '*.jsonl'))):
            continue   # quiet: stopped for good, stop_learn records its signals
        if supervise_resources.journal_finished(d, h.get('leaf'), 0):
            continue   # ended at its last phase (learn skipped: only cleanup ran), as supervise sees it
        ev = [e for e in map(_json_line, (jsonio.read_text(osp.join(d, 'journal.jsonl')) or '').splitlines()) if isinstance(e, dict)]
        learn = {e.get('agentId') for e in ev if e.get('type') == 'started' and e.get('label') == 'learn'}
        if any(e.get('type') in ('finished', 'completed', 'done') or (e.get('type') == 'result' and e.get('agentId') in learn) for e in ev):
            continue
        out.append(f"REFUSED launch -Done: run {h.get('run')} ({rid}) is live and its Learn phase has not returned; let it finish (Learn records the agents' "
                   f"lessons), then launch -Done; a stopped run: after {sm} min without a write (supervise.stuckMinutes)")
    return out


def _json_line(s):
    try:
        return json.loads(s)
    except ValueError:
        return None


def _launch_done(run_id, run, d, safe):
    if not run_id and not run:
        print('usage: launch -Done -RunId <id> | -Run <run> (a self record: the workflow wrote it)')
        return 2
    raw = stopped_runs(hours=720, raw=True)   # param-ok: 30 d: any record -Done may close
    wf_dirs = status.workflow_dirs() if run_id else []
    if run_id and not run and not [x for x in raw if x['runId'] == run_id] and not [w for w in wf_dirs if _leaf(w) == run_id] and [x for x in raw if x['run'] == run_id]:
        run, run_id = run_id, ''   # -RunId given a run name (the label), not the workflow id
    files = [f for f in ([osp.join(d, f'{safe(run_id)}.json')] if run_id else []) if osp.exists(f)]
    hit = [x for x in raw if (run and x['run'] == run) or (run_id and (x['runId'] == run_id or (not x['runId'] and resolve_run_id(x, wf_dirs) == run_id)))]
    for h in hit if run_id else []:
        h['runId'] = h['runId'] or run_id
    from bossy.lib import supervise_resources

    def foreign(f):   # a self record of another LIVE run: by its wfDir, else by the transcript that recorded it
        j = (jsonio.read_json(f) if f and _leaf(f).startswith('self-') else None) or {}
        wd = str(j.get('wfDir') or '').rstrip('\\/')
        if run_id and j and not wd and j.get('fnv'):   # same args relaunched = one shared file: any other LIVE run that recorded it owns it
            rx = re.compile(re.escape(f"launch -Self -Script {_leaf(j.get('script'))} -Run '{j.get('run')}' ") + f".*-Fnv {re.escape(str(j['fnv']))}", re.I)
            wd = next((str(w) for w in wf_dirs if _leaf(w) != run_id and supervise_resources.run_live(str(w), [])
                       and any(_grep(a, rx) for a in glob.glob(osp.join(glob.escape(str(w)), 'agent-*.jsonl')))), '')
        return bool(run_id and wd and _leaf(wd) != run_id and supervise_resources.run_live(str(wd), []))
    for h in hit:   # its record stays, the other run's self record never joins it
        if foreign(h.get('selfFile')):
            h.update(selfFile=None, run=None)
    early = learn_pending(hit, list(wf_dirs or status.workflow_dirs()))
    if early:
        util.emit(early)
        return 1
    live = lambda o: [x for x in [o.get('record'), jsonio.read_json(o['selfFile']) if o.get('selfFile') else None] if x and util.holder_alive(x) is True]   # a relaunch with a live session is never closed
    keys = {}

    def add_keys(h):
        for x in resume_keys(h) + [parent_key(run_args(h))]:
            if x:
                keys[x] = True
    split = {f for s in stopped_runs(hours=720) if s.get('left') for f in (s.get('file'), s.get('selfFile')) if f}   # param-ok: as raw; areas nobody took: only its own -Done closes it
    for h in hit:
        add_keys(h)
    if run_id:
        keys[f'{paths.slug(run_id)}.resume.md'] = True
    for _ in range(len(raw) + 1):   # each pass adds a run or ends
        more = [x for x in raw if x not in hit and ([k for k in resume_keys(x) if keys.get(k)] or keys.get(str(parent_key(run_args(x))))) and not live(x) and not foreign(x.get('selfFile')) and not {x.get('file'), x.get('selfFile')} & split]
        for m in more:
            hit.append(m)
            add_keys(m)
        if not more:
            break
    own = [f for h in hit for f in (h.get('file'), h.get('selfFile')) if f]
    files += own
    selfs = util.read_json_files(d, 'self-*.json')
    for h in hit:   # + superseded launches
        files += [x['_file'] for x in selfs if not x.get('completed') and (
            (x.get('run') == h['run'] and _leaf(x.get('script')) == h['leaf'] and _at(x) and _at(x) <= h['last'])
            or (keys.get(str(parent_key(x.get('args')))) and util.holder_alive(x) is not True))]
    if run:
        files += [x['_file'] for x in selfs if x.get('run') == run]
    files = list(dict.fromkeys(files))
    files = [f for f in files if not foreign(f) and not (f in split and f not in own)]   # a record of another LIVE run: its -Done, never this one's
    if not files and [w for w in wf_dirs if _leaf(w) == run_id]:   # folder without record: stopped, supervise skips it
        files = [osp.join(d, f'{safe(run_id)}.json')]
        jsonio.write_state(files[0], {'runId': run_id, 'at': paths.kit_stamp()})
    if not files:
        print(f'[launch] no record for {run_id}{run} (nothing to mark)')
        return 0
    from bossy.lib import outcomes
    outcomes.complete_launch_done(hit, files)   # + the run's board rows left, their leases released
    return 0


# ---- workflow config: the CONFIG line of launch -Self
def add_resume_config(aj, leaf):
    """Append today's config to a cut run's args, replacing only the trailing config key."""
    t = str(aj).rstrip()
    if leaf not in ('buildy.js', 'testy.js') or not re.fullmatch(r'\{[\s\S]*\S[\s\S]*\}', t):
        return aj
    i = t.rfind(',"config":{')
    if i > 0:
        try:
            json.loads(t[i + 10:len(t) - 1])
            t = t[:i] + '}'
        except ValueError:
            pass
    wc = workflow_config(None)
    return f"{t[:-1]},\"config\":{jsonio.compact({'tiers': wc['tiers'], 'models': wc['models']})}}}"


def add_launch_override(file, leaf=''):
    """Write an active models.override as the trailing key in the args file."""
    from bossy.lib.budget import model_override, model_tool
    ov = model_override() if model_tool() == 'claude' else None
    if not ov or not file or not osp.exists(file):
        return None
    with open(file, encoding='utf-8-sig') as fh:
        raw = fh.read().rstrip('\r\n')
    try:
        la = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(la, dict):
        return None
    leaf = leaf or ('testy.js' if 'items' in la and 'agents' not in la else 'buildy.js')
    ct = (la.get('config') or {}).get('tiers') if isinstance(la.get('config'), dict) else None
    if all(str(ct.get(k) if isinstance(ct, dict) else '') == ov['model'] for k in ('fast', 'balanced', 'strong')):
        return None
    new = add_resume_config(raw, leaf)
    if new == raw:
        return None
    jsonio.write_atomic(file, new)
    return f"MODEL OVERRIDE {ov['model']}: config (tiers, models) written as the last key of {file} (fnv {paths.fnv(new)}): launch with the file's args"


LEGACY_ARGS = {'verify': ('steps.test.verify',), 'learn': ('steps.dev.learn', 'steps.test.learn'), 'envFixCycles': ('ask.envFixCycles',)}   # launch arg -> its leaf keys


def workflow_steps(run_args, leaf):
    """CONFIG steps of a workflow: {_: key -> value, by: agent id -> its differing values, refused: [why]} (_kit/steps.py; workflows: stepOn)."""
    from bossy.lib.usage import _l
    from _kit import steps
    reg = steps.registry()
    info = lambda k, run: steps.step(k, run=run, info=True)
    wf = re.sub(r'\.js$', '', leaf)
    fam = {'buildy': 'steps.dev.', 'testy': 'steps.test.', 'learny': 'steps.learn.', 'tidy': 'steps.learn.'}.get(wf, f'steps.{wf}.')   # the flow's leaves (gates and precheck codes: scripts read them)
    keys = [k for k, v in reg.items() if not k.startswith(('_', 'steps.dev.gate.', 'steps.dev.precheck.')) and (k.startswith(fam) or k.startswith('ask.') or k.startswith('testing.')
                                                                                                     or (leaf and f'workflows/{leaf}' in _l((v or {}).get('reads') if isinstance(v, dict) else None)))]
    ra = run_args or {}
    pins = dict(ra.get('steps') or {})
    for arg, ks in LEGACY_ARGS.items():   # a legacy launch arg is a run pin: class b still needs args.stepsDecision (refused, listed)
        if ra.get(arg) is not None:
            for k in ks:
                pins.setdefault(k, {True: 'on', False: 'off'}.get(ra[arg], ra[arg]) if isinstance(ra[arg], bool) else ra[arg])
    run = {'steps': pins or None, 'stepsDecision': ra.get('stepsDecision')}
    base, by, ref = {}, {}, []
    for k in keys:
        i = info(k, run)
        base[k] = i.get('value')
        if i.get('refused'):
            ref.append(f"{k} ({'class c: fixed' if i.get('class') == 'c' else i.get('source') if 'locked' in str(i.get('source') or '') else f"class {i.get('class')}: needs args.stepsDecision"})")
    rn = [str(n).lower() for r in _l(config.setting('repos', [])) if isinstance(r, dict) for n in _l(r.get('name')) + _l(r.get('aliases')) if n]
    for ag in (a for a in _l(ra.get('agents')) if isinstance(a, dict)):
        hay = ' '.join(str(x) for x in _l(ag.get('paths')) + _l(ag.get('branch')) + _l(ag.get('branches'))).lower()
        rs = [n for n in rn if re.search(rf'(^|[\s/\\:]){re.escape(n)}([\s/\\:!]|$)', hay)]
        d = {}
        for k in keys:
            v = steps.step(k, str(ag.get('kind') or ''), rs, run)
            if jsonio.compact(v) != jsonio.compact(base[k]):
                d[k] = v
        if d:
            by[str(ag.get('id'))] = d
    return {'_': base, 'by': by, 'refused': ref}


def workflow_config(run_args, leaf=''):
    """Assemble the complete workflow configuration (models, tiers, repo roles, fallbacks, serial repos, QA lanes, steps)."""
    from bossy.lib.budget import model_override, model_tool, tiers
    from bossy.lib.usage import _i, _l
    roles, local, serial = {}, {}, []
    for r in (r for r in _l(config.setting('repos', [])) if isinstance(r, dict)):
        nm = [str(n).lower() for n in _l(r.get('name')) + _l(r.get('aliases')) if n]
        if r.get('role'):
            for n in nm:
                roles[n] = str(r['role']).lower()
        if [x for x in _l(r.get('appendOnly')) if x]:
            serial += nm
        if str(r.get('localTest') or '') in ('optional', 'none'):
            for n in nm:
                local[n] = 'unit' if str(r.get('localFallback') or '') == 'unit' or (isinstance(r.get('ci'), dict) and r['ci'].get('mrPipelines') is False) else 'ci'
    plain = lambda o: ({k: v for k, v in o.items() if not k.startswith('_')} or None) if isinstance(o, dict) else None
    md = plain(config.setting('models', None))
    ov = model_override() if model_tool() == 'claude' else None
    if md:
        md.pop('runOn', None)
    from bossy.lib import outcomes
    from crafty.lib import local_model, process_gates
    ro = local_model.run_on_config()
    if ov:
        md = md or {}
        for k in list(md):
            if isinstance(md[k], str) and md[k] and md[k] not in ('fast', 'balanced', 'strong', 'inherit') and not k.endswith('Effort'):
                md[k] = ov['model']
    wc = {'models': md, 'tiers': tiers(), 'roles': roles, 'local': local, 'serial': serial, 'humanDoc': bool([d for d in process_gates.process_docs() if d.get('key') == 'testing-doc']),
          'qaLanes': plain(config.setting('qa.lanes', None)), 'intermittentRx': str(config.setting('qa.intermittentRx', '') or ''), 'relaunchTries': _i(param('workflows.relaunchTries')), 'maxHandoffs': {'buildy': _i(param('buildy.maxHandoffs')), 'testy': _i(param('qa.maxHandoffs'))}, 'retestShare': fparam('qa.retestShare'), 'brokenShare': fparam('qa.brokenShare'), 'intermittentAttempts': _i(param('qa.intermittentAttempts')), 'prepareWaitSec': _i(param('qa.prepareWaitSec')), 'prepareRuns': _i(param('qa.prepareRuns')), 'flow': 3}   # flow: workflows/_shared/prelude.js V2, V3
    if ro:
        wc['runOn'] = ro
    if str(leaf).lower().startswith('testy'):   # launch.py's testy match
        from pokey.lib.results import RESULTS
        wc['results'] = list(RESULTS)   # the tester schema's result enum (one owner: pokey)
    if leaf:
        wc['steps'] = workflow_steps(run_args, leaf)
        lw = outcomes.local_waiver_rules() if leaf == 'buildy.js' else []
        if lw:
            wc['localWaiverRule'] = lw[0]   # a standing rule id (the key, else the owner's approved auto local-waiver rule; no steps.registry mode)
    mh, raw = process_gates.merge_held, config.setting('holdMerge', None)   # the one hold check; the workflow only looks names up
    names = {str(n).lower() for r in _l(config.setting('repos', [])) if isinstance(r, dict) for n in _l(r.get('name')) + _l(r.get('aliases')) if n} | {str(x).lower() for x in _l(raw) if isinstance(x, str)}
    hm = True if mh('\0') else sorted(n for n in names if mh(n))
    if hm:
        wc['holdMerge'] = hm
    return wc
