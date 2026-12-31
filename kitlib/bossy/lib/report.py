"""report + audit verbs (bossy.py sections report, audit): a run from its journal (waves/<run>.json); one timeline of a run, agent or task.
Usage: bossy.py report -Run <id> [-Detail] [-Stopped] [-Json] [-Session] · audit [-Run <run | wf id>] [-Agent] [-Task] [-Since 2h|3d|<time>] [-Last N] [-All] [-Json]
Library: wave_report(run, session='', stopped=False) -> the wave dict (written to waves/<run>.json) or None (track reads it).
Exit codes: 0 ok · 1 workflow not found · 2 usage (bad -Since).
Sections: L13-190 report · L193-315 audit"""
import re
import os.path as osp

from _kit import adapters, cli, host, jsonio, log, paths, status
from bossy.lib import util


# ---- report: a run from its journal (notifications truncate)
def _journal(d):
    return list(jsonio.read_jsonl(osp.join(d, 'journal.jsonl')))


def _nu(u):
    return re.sub(r'[?#].*$', '', str(u or '')).rstrip('/').lower()


def _cut(s, n):
    return str(s or '')[:n]


def _mrs(x):
    return [m for m in (x or []) if isinstance(m, dict)]


def wave_report(run, session='', stopped=False):
    """The run's wave dict from its journal, host MR state winning; written to waves/<run>.json. None: no such workflow."""
    d = next((x for x in status.workflow_dirs(session) if osp.basename(x) == run), None)
    if not d:
        return None
    ev = _journal(d)
    label = {e.get('agentId'): e.get('label') for e in ev if e.get('type') == 'started'}
    started = [e for e in ev if e.get('type') == 'started']
    done_ids = [e.get('agentId') for e in ev if e.get('type') == 'result']
    from bossy.lib import supervise
    from bossy.lib import supervise_report as srep
    running = [] if run in (supervise.finished_runs() or []) else [s.get('label') for s in srep.running_now(started, done_ids)]
    cut0 = running if stopped else []
    if stopped:
        running = []
    agents, findings, qa, learn = {}, [], {}, None
    fixed_at = {}   # agent -> its last fix result: what a review said before it is addressed
    for n, e in enumerate(e for e in ev if e.get('type') == 'result'):
        kind, _, rest = str(label.get(e.get('agentId')) or '').partition(':')
        i, r = rest.split('@')[0], e.get('result')
        if kind in ('build', 'fix'):
            p = agents.get(i)
            if kind == 'fix' and isinstance(r, dict):
                fixed_at[i] = n
            if isinstance(r, dict):
                rm = [m for m in _mrs(r.get('mrs'))]
                urls = [_nu(m.get('url')) for m in rm]
                mrs = [m for m in _mrs((p or {}).get('mrs')) if _nu(m.get('url')) not in urls] + [
                    {'url': m.get('url'), 'merged': bool(m.get('merged')),
                     'mergeState': str(m['mergeState']) if m.get('mergeState') else 'MERGED' if m.get('merged') else 'OPEN'} for m in rm]
                nd = [x for x in r.get('deferred') or [] if x]
                nd_ids = [x.get('id') for x in nd if isinstance(x, dict)]
                lt = r['localTest'] if isinstance(r.get('localTest'), dict) else {}
                agents[i] = {'mrs': mrs, 'done': list(dict.fromkeys(x for x in list((p or {}).get('done') or []) + list(r.get('done') or []) if x)),
                             'deferred': [x for x in (p or {}).get('deferred') or [] if x and x.get('id') not in nd_ids] + nd,
                             'needsLiveCheck': list(dict.fromkeys(x for x in list((p or {}).get('needsLiveCheck') or []) + list(r.get('needsLiveCheck') or []) if x)),
                             'fixedRound': kind == 'fix' or bool((p or {}).get('fixedRound')),
                             'localRounds': int((p or {}).get('localRounds') or 0) + int(lt.get('rounds') or 0)}
                if not mrs and r.get('summary'):
                    agents[i]['note'] = _cut(r['summary'], 300)
            elif not p:
                agents[i] = {'mrs': [], 'done': [], 'deferred': [], 'needsLiveCheck': [], 'note': _cut(r, 300)}
        elif kind == 'ship' and i in agents and isinstance(r, dict) and r.get('mrs'):
            for sm in _mrs(r['mrs']):
                for m in agents[i]['mrs']:
                    if _nu(m.get('url')) == _nu(sm.get('url')) and sm.get('mergeState'):
                        m['mergeState'] = str(sm['mergeState'])
                        m['merged'] = sm['mergeState'] == 'MERGED'
        elif kind in ('review', 'migration-review') and isinstance(r, dict):
            findings += [{'agent': i, '_n': n, **{k: f.get(k) for k in ('severity', 'file', 'line', 'problem', 'fix', 'mr')}} for f in r.get('findings') or [] if isinstance(f, dict)]
        elif kind in ('test', 'retest') and isinstance(r, dict) and r.get('checks'):
            c = [x for x in r['checks'] if isinstance(x, dict)]
            qa[i] = {'checks': len(c), 'pass': sum(x.get('result') in ('PASS', 'PASS_WITH_NOTE') for x in c), 'fail': sum(x.get('result') == 'FAIL' for x in c),
                     'notTested': sum(x.get('result') == 'NOT_TESTED' for x in c)}
        elif kind == 'close' and i in qa:
            qa[i]['published'] = bool((r or {}).get('ok')) if isinstance(r, dict) else False
        elif kind == 'learn':
            learn = r
    addressed, open_ = [], []
    for f in (f for f in findings if f.get('severity') != 'nit'):
        (addressed if f.pop('_n') < fixed_at.get(f['agent'], -1) else open_).append(f)
    try:
        armed = jsonio.read_tracking().get('automerge') or {}   # the kit's own merge-when-green list
    except Exception:   # an unreadable tracking file never costs the report
        armed = {}
    for a in agents.values():   # host state wins
        for m in a['mrs']:
            u = host.mr_url_parts(m.get('url'))
            if not u:
                continue
            try:
                h = host.invoke('mr.get', u) or {}
            except Exception:   # a vendor host adapter throws
                h = {}
            if isinstance(h, dict) and h.get('state') in ('merged', 'opened', 'closed'):
                m['merged'] = h['state'] == 'merged'
                e = armed.get(f"{u.get('repo')}!{u.get('n')}")
                kit = isinstance(e, dict) and bool(e.get('sha')) and e['sha'] == h.get('sha')   # another head is not what was set to merge
                m['mergeState'] = 'MERGED' if m['merged'] else 'NOT_MERGED' if h['state'] == 'closed' else 'SCHEDULED' if h.get('merge_when_pipeline_succeeds') or kit else 'HELD' if m.get('mergeState') == 'HELD' else 'OPEN'
    out = {'run': run, 'at': paths.kit_stamp(), 'running': running, 'stopped': cut0, 'agents': agents, 'openFindings': open_, 'qa': qa, 'learn': learn,
           '_addressed': addressed}
    wf = osp.join(paths.kit_path('waves', create=True), f'{run}.json')
    jsonio.write_atomic(wf, jsonio.dumps({k: v for k, v in out.items() if k != '_addressed'}))
    return out


def report(*, run, session='', json_=False, detail=False, stopped=False):
    """Print wave progress/outcome report (`bossy.py report`)."""
    out = wave_report(run, session, stopped)
    if out is None:
        root = (adapters.invoke('transcript', 'claude', 'root') or {}).get('dir')
        cli.stop(f'wave-report: workflow {run} not found under {root}', 1)
    addressed = out.pop('_addressed')
    if json_:
        print(jsonio.dumps(out))
        return 0
    agents, qa, open_, running, cut0 = out['agents'], out['qa'], out['openFindings'], out['running'], out['stopped']
    head = f"(running: {', '.join(running)})" if running else (f"(stopped{': ' + ', '.join(cut0) + ' without result' if cut0 else ''})" if stopped else '(complete)')
    print(f'=== {run} {head}')
    sched = lambda m: not m.get('merged') and m.get('mergeState') == 'SCHEDULED'
    fl = lambda f: osp.basename(str(f.get('file') or ''))
    if detail:
        for k, a in agents.items():
            sc = sum(map(sched, a['mrs']))
            print(f"{k:<4} MRs {sum(bool(m.get('merged')) for m in a['mrs'])}/{len(a['mrs'])} merged{f', {sc} scheduled' if sc else ''} | done [{','.join(a['done'])}]"
                  f" | deferred {len(a['deferred'])}{' | ' + _cut(a['note'], 80) if a.get('note') else ''}")
            for m in (m for m in a['mrs'] if not m.get('merged')):
                print(f"       MR {m.get('mergeState')}: {m.get('url')}")
            for d in a['deferred']:
                print(f"       deferred {d.get('id')}{' (people step, no hold)' if d.get('kind') == 'people' else ''}: {d.get('reason')}")
            for c in a['needsLiveCheck']:
                print(f'       live check: {c}')
        for k, q in qa.items():
            pub = f" | published: {q['published']}" if 'published' in q else ''
            print(f"{k:<5} {q['pass']}/{q['checks']} pass, {q['fail']} fail, {q['notTested']} not tested{pub}")
        if addressed:
            print(f"--- review findings addressed in the fix round ({len(addressed)}) - see each agent's fix-round summary")
            for f in addressed:
                print(f"  [{f.get('severity')}] {f['agent']} {fl(f)}:{f.get('line')}")
        if open_:
            print(f'--- OPEN review findings ({len(open_)})')
            for f in open_:
                print(f"  [{f.get('severity')}] {f['agent']} {fl(f)}:{f.get('line')} - {f.get('problem')}\n      fix: {f.get('fix')}")
    else:
        am = [m for a in agents.values() for m in a['mrs']]
        qv = list(qa.values())
        parts = []
        if agents:
            parts.append(f"agents {len(agents)}: MRs {sum(bool(m.get('merged')) for m in am)}/{len(am)} merged, {sum(map(sched, am))} scheduled, "
                         f"done {sum(len(a['done']) for a in agents.values())}, deferred {sum(len(a['deferred']) for a in agents.values())}, "
                         f'findings open {len(open_)} / addressed {len(addressed)}')
        if qa:
            parts.append(f"QA {len(qa)} pkg: pass {sum(q['pass'] for q in qv)}/{sum(q['checks'] for q in qv)}, fail {sum(q['fail'] for q in qv)}, "
                         f"not tested {sum(q['notTested'] for q in qv)}, published {sum(bool(q.get('published')) for q in qv)}/{len(qa)}")
        if parts:
            print(' | '.join(parts))
        for k, a in agents.items():
            um, sc, dc = sum(not m.get('merged') for m in a['mrs']), sum(map(sched, a['mrs'])), len(a['deferred'])
            if um or dc or a.get('note'):
                ds = ','.join(f"{d.get('id')}{' people' if d.get('kind') == 'people' else ''}" for d in a['deferred'])
                print(f"  {k}: {f'{um} MR(s) not merged' + (f' ({sc} scheduled)' if sc else '') + ' ' if um else ''}{f'deferred {dc} ({ds}) ' if dc else ''}"
                      f"{'| ' + _cut(a['note'], 80) if a.get('note') else ''}")
        for k, q in qa.items():
            unpub = 'published' in q and not q['published']
            if q['fail'] or q['notTested'] or unpub:
                print(f"  {k}: fail {q['fail']}, not tested {q['notTested']}{', NOT published' if unpub else ''}")
        if open_:
            print(f'--- OPEN review findings ({len(open_)})')
            for f in open_:
                print(f"  [{f.get('severity')}] {f['agent']} {fl(f)}:{f.get('line')} - {_cut(f.get('problem'), 100)}")
    lr = out.get('learn')
    if lr:
        lr = lr if isinstance(lr, dict) else {}
        print(f"--- learn: {lr.get('signals')} signal(s); lessons: {len(lr.get('lessonsChanged') or [])}")
    print(f"saved: {osp.join(paths.kit_path('waves'), run + '.json')}" if detail else f'(full: -Detail or waves\\{run}.json)')
    from bossy.lib import outcomes
    if not running:
        due = outcomes.retro_due(run_finished=True)
        if due:
            print(f'ACT  retro due ({due}): /learny (E10)')
    return 0


# ---- audit: one timeline (kitlog, journal, board) of a run, agent or task
SHOWN = 200   # text rows of a call with no filter, -Last or -All: 7 days printed 376,803 (2026-12-25)


def _ws(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def _c(s, n=90):
    s = re.sub(r'\s+', ' ', str(s or ''))
    return s[:n - 3] + '...' if len(s) > n else s


def _ms(ms):
    return f'{round(ms / 60000, 1)} min' if ms >= 60000 else f'{round(ms / 1000)} s' if ms >= 1000 else f'{ms} ms'


@cli.aliases(task=['Item'])
def audit(*, run='', agent='', task='', since='', last: int = 0, all_=False, json_=False, level='', stream=''):
    """Query structured audit JSONL logs filtered by run, agent, task, time range or one log stream (`-Stream guard`: the blocks alone)."""
    cli.machine_level(level, 'log')
    import datetime
    now = util.now()
    frm = cli.since(since, now)
    names, agents, wf, j = [], [], None, None
    if run:   # kit run name or workflow run id
        self_ = [x for x in util.read_json_files(paths.kit_path('launches'), 'self-*.json')
                 if x.get('run') == run or (x.get('wfDir') and osp.basename(str(x['wfDir']).rstrip('\\/')) == run)]
        sw = [osp.normcase(str(x.get('wfDir'))) for x in self_ if x.get('wfDir')]
        wf = next((d for d in status.workflow_dirs() if osp.basename(d) == run or osp.normcase(d) in sw), None)
        j = osp.join(wf, 'journal.jsonl') if wf else None
        rec = re.search(r'RECORDED \S+ (\S+)', jsonio.read_text(j) or '') if j and osp.exists(j) else None
        names = list(dict.fromkeys(x for x in [run, osp.basename(wf) if wf else ''] + [x.get('run') for x in self_] + [rec[1] if rec else ''] if x))
        if not frm:
            ts = sorted(t for t in [util.parse_at(x.get('at')) for x in self_] + ([util.parse_at(datetime.datetime.fromtimestamp(osp.getctime(wf)))] if wf else []) if t)
            frm = ts[0] - datetime.timedelta(minutes=5) if ts else None   # param-ok: clock slack before the first stamp
    frm = frm or now - datetime.timedelta(days=1)
    ev = []

    def add(at, who, what, res, ms=None):
        t = util.parse_at(at)
        if t and t.year > 1970:   # a pre-epoch stamp makes astimezone raise OSError 22 on Windows
            ev.append({'at': t, 'agent': str(who or ''), 'what': _ws(what), 'result': str(res or ''), 'ms': ms})
    for b in [] if stream else util.read_json_files(paths.kit_path('board')):
        bt = util.parse_at(b.get('beat'))
        if not b.get('joined') or not bt or bt < frm or (names and b.get('run') not in names) or (agent and b.get('agent') != agent):
            continue
        agents.append(b.get('agent'))
        add(b['joined'], b.get('agent'), f"board joined {b.get('area')} {'[' + str(b['items']) + ']' if b.get('items') else ''}", f"session {b.get('session')}")
        if b.get('status') == 'left':
            add(b['beat'], b.get('agent'), 'board left', f"handoff {b['handoffBrief']}" if b.get('handoffBrief') else f"taken over by {b['takenOverBy']}" if b.get('takenOverBy') else '')
    if wf and j and osp.exists(j) and not stream:   # times: transcript first/last line
        jl = _journal(wf)
        done = {r.get('agentId'): r.get('result') for r in jl if r.get('type') == 'result'}
        for s in {s.get('agentId'): s for s in jl if s.get('type') == 'started'}.values():   # a resumed agent starts twice: one step
            tf = osp.join(wf, f"agent-{s.get('agentId')}.jsonl")
            if not osp.exists(tf):
                continue
            tl = (jsonio.read_text(tf) or '').splitlines()
            t0, t1 = [util.parse_at(mm[1]) if (mm := re.search(r'"timestamp":"([^"]+)"', x)) else None for x in (tl[:1] + tl[-1:] if tl else ['', ''])]
            who = re.sub(r'@.*$', '', str(s.get('label') or '').split(':', 1)[-1])
            if agent and who != agent:
                continue
            agents.append(who)
            sid = s.get('agentId')
            r = done.get(sid)
            rd = r if isinstance(r, dict) else {}
            res = 'running' if sid not in done else f"failed {_c(str(rd.get('error') or '') + str(rd.get('summary') or ''), 60)}" if rd.get('ok') is False or rd.get('error') else 'ok'
            if t0:
                add(t0, who, f"step {s.get('label')} ({s.get('phase')})", res, int((t1 - t0).total_seconds() * 1000) if t1 and sid in done else None)
    opened = {}
    streams = [stream] if stream else [s for s in log.LOG['streams'] if all_ or s != 'params']   # params: one value a row, no event
    for lg in sorted(log.read_log(streams, since=frm) or [], key=lambda x: util.parse_at(x.get('at')) or now):
        if names and not (lg.get('run') in names or (lg.get('agent') and lg.get('agent') in agents)):
            continue
        if agent and lg.get('agent') != agent:
            continue
        if task and lg.get('task') != task and task.lower() not in f"{lg.get('args') or ''}{lg.get('text') or ''}{lg.get('item') or ''}{lg.get('id') or ''}".lower():
            continue
        w, st = lg.get('agent') or '-', lg.get('stream')
        if st == 'calls':
            if lg.get('event') == 'start':
                opened[str(lg.get('pid'))] = lg
                continue
            if lg.get('event') == 'end':
                s = opened.pop(str(lg.get('pid')), None)
                if all_ or not re.match(r'board (beat|check)', str(lg.get('verb') or '')):
                    add((s or lg).get('at'), w, f"{lg.get('script')} {lg.get('verb')} {_c((s or {}).get('args'), 70)}", f"rc {lg.get('rc')}", lg.get('ms'))
                continue
            add(lg.get('at'), w, f"{lg.get('script')} {lg.get('verb')} {lg.get('event')}", _c(f"{lg.get('error') or ''}{lg.get('what') or ''}{'; '.join(map(str, lg.get('byWhy') or []))}"))
        elif st == 'builds':
            add(lg.get('at'), w, f"build {lg.get('event')} {lg.get('kind')} {lg.get('project')}",
                f"waited {lg.get('waitSec')} s" if lg.get('event') == 'start' else f"code {lg.get('code')}, peak {lg.get('peakGB')} GB", 1000 * lg['sec'] if lg.get('sec') else None)
        elif st == 'guard':
            from bossy.lib.supervise_resources import guard_rule
            add(lg.get('at'), w if w != '-' else str(lg.get('agentId') or 'main')[:8], f"guard {lg.get('event')} {lg.get('tool')} [{guard_rule(lg.get('why'))}]", _c(lg.get('cmd') or lg.get('why'), 70))
        elif st == 'signals':
            add(lg.get('at'), w, f"learn {lg.get('skill')}/{lg.get('kind')}", _c(lg.get('text')))
        elif st == 'decisions-log':
            add(lg.get('at'), w, f"decide {lg.get('id')} {lg.get('status')}", _c(lg.get('answer') or lg.get('question')))
        elif st == 'deploy-log':
            add(lg.get('at'), w, f"deploy {lg.get('target')}", _c(f"{','.join(map(str, lg.get('mrs') or []))} {lg.get('note') or ''}"))
        else:
            add(lg.get('at'), w, f"{st} {lg.get('event') or ''} {lg.get('env') or ''}", _c(f"{lg.get('service') or ''}{lg.get('text') or ''}{lg.get('why') or ''}"))
    for s in opened.values():
        if all_ or not re.match(r'board (beat|check)', str(s.get('verb') or '')):
            add(s.get('at'), s.get('agent') or '-', f"{s.get('script')} {s.get('verb')} {_c(s.get('args'), 70)}", 'no end (running or killed)')
    out = sorted(ev, key=lambda e: e['at'])
    n = len(out)
    if last:
        out = out[-last:]
    if json_:
        print(jsonio.dumps([{**e, 'at': paths.kit_stamp('stored', e['at'])} for e in out]))
        return 0
    print(f"audit{' run ' + ' = '.join(names) if run else ''}{' agent ' + agent if agent else ''}{' task ' + task if task else ''}: {n} events since "
          f"{frm.astimezone().strftime('%Y-%m-%d %H:%M')}{'' if all_ else ' (board beats and learned params hidden: -All)'}")
    if not (last or all_ or run or agent or task or stream) and n > SHOWN:
        out = out[-SHOWN:]
    if len(out) < n:
        print(f'the last {len(out)} of them (more: -Last <n>, -All, a shorter -Since, -Stream, -Agent, -Json)')
    for e in out:
        print(f"{e['at'].astimezone().strftime('%m-%d %H:%M:%S')} {e['agent']:<10} {e['what']} -> {e['result']}{' ' + _ms(e['ms']) if e['ms'] is not None else ''}")
    return 0
