"""crash: after a crash or power cut with no stop word the owner is asked ONCE which unfinished tasks go on (one decision record, kept
until it is answered: a second session or crash adds what it finds, never a second ask); only what he picks starts.
Usage: bossy.py start -Ask <id> (the questions) | -Ask <id> -Pick all|none|1,3 (his answer; start.py calls answer). Used by the session start, start.py, orphans.py, supervise.py.
Exit codes: 0 ok · 1 no such ask, not answered so, or OFFLINE · 2 usage.

Sections: L16-57 units · L60-148 ask · L151-171 hold · L174-258 gate · L261-327 answer"""
import json, re
import os.path as osp

from _kit import decisions, jsonio, locks, paths, stops, work
from bossy.lib import units as wu, util

NO_ASK_TYPES = ('revy', 'steppy')   # a helper's step: its parent starts it again; one with an open checkpoint counts


# ---- units: what a crash cut
def _dead_rows(taken):
    """The newest row per agent and run that a crash ended with work open; taken: run names a launch record answers for."""
    last = {}
    for b in sorted(wu.rows(util.read_json_files(paths.kit_path('board'))), key=lambda b: str(b.get('beat') or '')):
        last[(b.get('agent'), b.get('run'))] = b
    for b in last.values():
        ck = wu.state(b)
        if b.get('crashed') and b.get('status') == 'left' and str(b.get('run') or '').lower() not in taken and b.get('type') != 'coordinator' and not ck.get('done') \
                and not any(b.get(k) for k in ('handoffBrief', 'takenOverBy', 'finished', 'paused', 'stopped')) and (ck or b.get('type') not in NO_ASK_TYPES):
            yield b


def units(hours=168):
    """Every unfinished task a crash cut and no stop holds -> [{key, run, agent, kind, what}]: an area of a workflow run, a run without
    areas, an agent started alone, a handoff nobody took. The key names this crash of it: cut again later, it is asked again."""
    from bossy.lib import board, launch, sessions
    out, taken = [], {str(r.get('run') or launch.launch_run_name(r.get('args'))).lower() for r in util.read_json_files(paths.kit_path('launches')) if r.get('script') and not r.get('completed')}
    for s in launch.stopped_runs(hours=hours):
        if s.get('paused') or sessions.run_owner(s):
            continue
        recs = [r for f in (s.get('selfFile'), s.get('file')) if f and (r := jsonio.read_json(f))]
        at = next((r['crashed'] for r in recs if r.get('crashed')), '')
        areas = [g for g in (launch.run_args(s) or {}).get('agents') or [] if isinstance(g, dict) and (not s.get('left') or g.get('id') in s['left'])]
        for g in areas or [{}]:
            if not (g.get('id') and util.area_checkpoint(g['id'], [s['run']]).get('done')):
                out.append({'at': at, 'run': s['run'], 'agent': g.get('id') or '', 'kind': 'run', 'tasks': util.item_tasks(g.get('items')),
                            'what': ' · '.join(str(x) for x in (g.get('items'), g.get('area')) if x) or f"{s['leaf'][:-3]} run"})
    for b in _dead_rows(taken):
        out.append({'at': b['crashed'], 'run': b.get('run') or '', 'agent': b.get('agent') or '', 'kind': 'agent', 'tasks': util.item_tasks(b.get('items')),
                    'what': str(b.get('items') or b.get('subject') or b.get('area') or b.get('type') or '')})
    runs = {str(u['run']).lower() for u in out if u['kind'] == 'run'}   # a workflow agent's handoff: its area is listed, its brief is named there
    for b in board.handoffs(hours) or []:
        if util.holder_alive(b) is False and str(b.get('run') or '').lower() not in runs:
            out.append({'at': b.get('beat') or '', 'run': b.get('run') or '', 'agent': b.get('agent') or '', 'kind': 'handoff', 'tasks': util.item_tasks(b.get('items')),
                        'what': f"handed over, not taken yet: {b.get('items') or b.get('subject') or b.get('type') or ''}"})
    held = stops.stops()
    return [{**u, 'key': f"{u['run']}|{u['agent']}|{u['at']}"} for u in out if u['at'] and not _stop_of(held, u)]


def _stop_of(held, u):
    return next((s for s in held if stops.covers(s, stops.unit_of(own=False, run=u['run'], agent=u['agent'], tasks=u['tasks']))), None)


# ---- ask: one open record; numbers never move once given
def _asks():
    return [o for o in decisions.records() if isinstance(o.get('units'), list) and o.get('status') in ('pending', 'answered')]


def _lock():
    return locks.locked(osp.join(paths.kit_path('decisions', create=True), 'crash-ask'))


def _save(o):
    from bossy.lib import decide
    decide._save(paths.kit_path('decisions', create=True), o)


def refresh(hours=168):
    """The open ask with today's units (made when a crash cut something nobody was asked about), or None."""
    with _lock():
        asks, us = _asks(), units(hours)
        o = next((a for a in asks if a['status'] == 'pending'), None)
        known = {u['key'] for a in asks for u in a['units']}
        first = min([t.timestamp() for a in decisions.records() if isinstance(a.get('units'), list) and (t := util.parse_at(a.get('at')))] + [util.now().timestamp()])
        recent = max(util.now().timestamp() - hours * 3600, first - 24 * 3600)   # param-ok: what was cut a day before the install's first ask is left to start -List
        new = [u for u in us if u['key'] not in known and (t := util.parse_at(u['at'])) and t.timestamp() > recent]
        live = {u['key'] for u in us}
        moved = [u for u in (o or {}).get('units') or [] if bool(u.get('gone')) != (u['key'] not in live)]
        for u in moved:
            u['gone'] = u['key'] not in live   # finished, started or stopped since
        if new:
            if not o:
                at = paths.kit_stamp()
                n = 'dec-crash-' + re.sub(r'\D', '', at)[2:17]   # to the ms: a second ask in the same second never overwrites an answer
                o = {'id': n, 'kind': 'decision', 'run': '', 'agent': 'coordinator', 'item': 'crash', 'gate': 'other', 'question': 'After the crash: which unfinished tasks go on?',
                     'options': [], 'blocking': True, 'status': 'pending', 'at': at, 'task': '', 'mrs': [], 'units': []}
            for i, u in enumerate(new, len(o['units']) + 1):
                o['units'].append({**u, 'n': i})
        if o and not _open(o):
            o.update(status='withdrawn', withdrawnWhy='nothing of it is left to start')
            _save(o)
            return None
        if o and (new or moved):
            _save(o)
        return o


def _open(o):
    return [u for u in o['units'] if not u.get('gone')]


def _run(u):   # an agent started without a run goes by its own name
    return (u['run'] or u['agent']).lower()


def _name(u):
    return f"{u['what'][:60]} ({' '.join(x for x in (u['run'], u['agent']) if x)})"


def questions(o):
    """AskUserQuestion calls of at most 4 questions with 2-4 options each: All first, every task pickable."""
    opts = [{'label': 'All (Recommended)', 'description': 'Every task listed here goes on'}, {'label': 'None', 'description': 'Nothing starts; each stays listed: bossy.py start -List'}] \
        + [{'label': f"{u['n']}: {u['what'].split(' · ')[-1][:60]}", 'description': f"{' '.join(x for x in (u['run'], u['agent']) if x)}: {u['what']}"[:200]} for u in _open(o)]
    pages = [opts[i:i + 4] for i in range(0, len(opts), 4)]
    if len(pages[-1]) == 1:
        pages[-1].append({'label': 'None of these', 'description': 'This one stays listed'})
    qs = [{'question': f"{o['question']}{f' ({i} of {len(pages)})' if len(pages) > 1 else ''}", 'header': 'Crash', 'multiSelect': True, 'options': p} for i, p in enumerate(pages, 1)]
    return [{'questions': qs[i:i + 4]} for i in range(0, len(qs), 4)]


def _unstarted(us):
    """Picked by the owner, not running yet: [(ask, units)]; the session died between the answer and the start."""
    live = {u['key'] for u in us}
    return [(a, got) for a in _asks() if a['status'] == 'answered' and (got := [u for u in a['units'] if u.get('picked') and u['key'] in live])]


def again(runs):
    """The commands that print the picks of these runs again: never start -Run, which takes the areas he left out too."""
    low = {str(r).lower() for r in runs}
    return ' and '.join(f"bossy.py start -Ask {a['id']}" for a in _asks() if any(u.get('picked') and _run(u) in low for u in a['units']))


def lines(hours=168):
    """The session start's and start -List's lines: the open ask, and picks that never started."""
    o, out = refresh(hours), []
    if o:
        us = _open(o)
        out.append(f"CRASH: {len(us)} unfinished task(s), start NONE before the owner's answer: bossy.py start -Ask {o['id']} prints the one ask to put to him "
                   f"({'; '.join(map(_name, us[:4]))}{f'; +{len(us) - 4}' if len(us) > 4 else ''})")
    for a, got in _unstarted(units(hours)):
        out.append(f"CRASH: the owner picked {len(got)} task(s) that never started ({'; '.join(map(_name, got[:4]))}): bossy.py start -Ask {a['id']}")
    return out


# ---- hold: nothing in the ask starts by another way
def unanswered(run='', task=''):
    """A line when the open ask holds this run, task, or (neither named) anything; '' = free to start."""
    o = next((a for a in _asks() if a['status'] == 'pending'), None)
    ids = stops.both_ids([task]) if task else set()
    hit = [u for u in _open(o) if (not run and not task) or (run and _run(u) == run.lower()) or ids & {t.lower() for t in u['tasks']}] if o else []
    return f"NOT STARTED: the owner has not answered the crash ask {o['id']} yet ({'; '.join(map(_name, hit[:4]))}): bossy.py start -Ask {o['id']}, then -Pick {','.join(str(u['n']) for u in hit)} on his word" if hit else ''


def held(agent='', run='', task=''):
    """The ask that keeps this agent's, run's or task's cut work from starting: not answered yet, or not picked; '' = none."""
    if not (agent or run or task):
        return ''
    live, ids = None, stops.both_ids([task]) if task else set()
    for a in _asks():
        for u in _open(a):
            if (not agent or agent in (u['agent'], f"devy-{u['agent']}")) and (not run or u['run'] == run) and (not task or ids & {t.lower() for t in u['tasks']}) and not u.get('picked'):
                live = {x['key'] for x in units()} if live is None else live
                if u['key'] in live:
                    return f"cut by the crash, {'not picked by the owner' if a['status'] == 'answered' else 'the owner is not asked or has not answered yet'}: only his word starts it (bossy.py start {'-Ask ' + a['id'] if a['status'] == 'pending' else '-Run ' + (run or u['run'] or agent)})"
    return ''


# ---- gate: the one yes or "ask first" of every line that tells someone to start, resume or relaunch work (test_start walks them all)
START = re.compile(r'\b(?:Agent|Workflow)\(|(?i:\b(?:(?:re)?spawn|relaunch|resume (?:it|its|the)|mode resume|redo)\b)')


def ask_first(agent='', run='', path='', branch='', task=''):
    """'' = this work may start, else what to print instead of its start line: cut and not picked by the owner, its session ended and no sweep
    has seen it yet, or (nobody can tell whose work it is) any crash ask open. A handoff its agent wrote needs no answer while its session lives."""
    try:
        return _ask_first(str(agent or ''), str(run or ''), path, str(branch or ''), str(task or ''))
    except Exception as e:   # noqa: BLE001 (a gate that cannot answer never says yes)
        return f'crash gate failed ({type(e).__name__}: {e}): start nothing, look at bossy.py start -List'


def _ask_first(agent, run, path, branch, task):
    from bossy.lib import launch
    o, full = refresh(), lambda p: osp.normcase(osp.abspath(p)) if p else '-'
    rows = sorted(wu.rows(util.read_json_files(paths.kit_path('board'))), key=lambda b: str(b.get('beat') or ''))
    ids = stops.both_ids([task]) if task else set()
    if by := [b for b in rows if ids & {x.lower() for x in util.item_tasks(b.get('items'))}]:   # the last agent on the task speaks for it: cut and left out, then given to another, it is free
        agent, run, task = str(by[-1].get('agent') or ''), str(by[-1].get('run') or ''), ''
    place = lambda r: r.get('place') or {}
    mine = lambda r: agent and (r.get('last') or {}).get('name') == agent
    recs = work.open_units(skip_lost=True)
    rec = next((r for hit in (lambda r: path and full(place(r).get('worktree')) == full(path), lambda r: branch and place(r).get('branch') == branch,
                              lambda r: branch and any(x.get('part') == 'worktree removed' and x.get('result') == branch for x in r.get('parts') or []),
                              lambda r: mine(r) and (not run or str(r.get('run') or '') == run)) for r in recs if hit(r)), None)   # the caller may name an agent before the last one
    last = (rec or {}).get('last') or {}
    name = last.get('name') or agent
    if why := held(name, '' if rec else run, task):
        return why
    row = next((b for b in reversed(rows) if (b.get('session') == last.get('agent') if rec else name and b.get('agent') == name and (not run or str(b.get('run') or '') == run))), {})
    gone, left = util.holder_alive(row) is False, row.get('status') == 'left'
    if rec and not (row.get('crashed') or row.get('handoffBrief')) and (path or branch or left or gone) or not left and gone:
        return f"{f"its unit {rec['unit']}" if rec else name} is open and not seen as cut yet: nothing starts it; a sweep asks the owner once it is"
    s = next((s for s in launch.stopped_runs(hours=168) if run.lower() in (str(s.get('run')).lower(), str(s.get('runId') or '').lower())), None) if run and not (rec or row) else None   # param-ok: start's window
    lrs = [r for f in ((s or {}).get('selfFile'), (s or {}).get('file')) if f and (r := jsonio.read_json(f))]
    if s and (why := held(run=s['run'])):   # named by its run id
        return why
    if s and not s.get('paused') and not any(r.get('crashed') for r in lrs) and any(util.holder_alive(r) is False for r in lrs):
        return f"run {s['run']} is open and not seen as cut yet: nothing starts it; the next session start asks the owner"
    return f"the owner has not answered the crash ask yet: nothing starts before (bossy.py start -Ask {o['id']})" if o and not (rec or row or s) else ''


def gate_flags(flags):
    """The sweep's flags, each ACT / WATCH that would start work changed to a WATCH with the reason when it waits; f['gate']: whose work it is
    (ask_first's names; none: held while any crash ask is open). Asked where flags are stored and again where stored ones are printed."""
    said = {}
    for f in flags or []:
        if f.get('level') in ('ACT', 'WATCH') and START.search(str(f.get('action') or '')):
            who = f.get('gate') or {}
            k = json.dumps(who, sort_keys=True, default=str)
            if k not in said:
                said[k] = ask_first(**who)
            if said[k]:
                f.update(level='WATCH', action=said[k])
    return flags


def gate_line(x):
    """A stored flag line as it may be printed now."""
    return f"{x.split(' -> ')[0]} -> {why}" if START.search(x) and (why := ask_first()) else x


def _left(hours=168):
    """[(ask, units)] of the answered asks: not picked, still open."""
    live = {u['key'] for u in units(hours)} if any(a['status'] == 'answered' for a in _asks()) else ()
    return [(a, got) for a in _asks() if a['status'] == 'answered' and (got := [u for u in a['units'] if not u.get('picked') and u['key'] in live])]


def left_lines(hours=168):
    """start -List's lines of what the owner did not pick and no run line names."""
    return [f"not picked after the crash: {_name(u)}: bossy.py start -Run {u['run'] or u['agent']}" for _, us in _left(hours) for u in us if u['kind'] != 'run']


def take(run='', task=''):
    """The owner's later word for units he had not picked -> them, picked now."""
    out, ids = [], stops.both_ids([task]) if task else set()
    with _lock():
        for a, us in _left():
            if hit := [u for u in us if (run and _run(u) == run.lower()) or ids & {t.lower() for t in u['tasks']}]:
                for u in hit:
                    u['picked'] = True
                _save(a)
                out += hit
    return out


# ---- answer: the owner's pick, then the start lines of what he picked
def answer(ask, pick='', word='', wait=0, max_seconds=150):
    refresh()
    with _lock():
        o = next((a for a in _asks() if a['id'] == ask), None)
        if not o:
            print(f'no open crash ask {ask}: bossy.py start -List')
            return 1
        us = _open(o)
        if o['status'] == 'pending' and not pick:
            for u in us:
                u['shown'] = True
            _save(o)
            for q in questions(o):
                print(f'AskUserQuestion({json.dumps(q, ensure_ascii=False)})')
            print(f"one ask, all questions above (All picked: skip the rest); then bossy.py start -Ask {ask} -Pick all | none | <numbers, e.g. 1,3> -Word \"<his words>\"")
            return 0
        if o['status'] == 'pending':
            shown, ns = [u for u in us if u.get('shown')], set(re.findall(r'\d+', pick))
            p = pick.strip().lower()
            if p not in ('all', 'none') and (not re.fullmatch(r'\d+(\s*,\s*\d+)*', p) or ns - {str(u['n']) for u in shown}):
                print(f"-Pick all | none | numbers the ask showed ({', '.join(str(u['n']) for u in shown) or 'none shown yet: run it without -Pick first'})")
                return 2
            if not shown:
                print(f'the owner has not seen this ask: bossy.py start -Ask {ask} first')
                return 1
            for u in shown:
                u['picked'] = p == 'all' or str(u['n']) in ns
            o['units'] = [u for u in o['units'] if u.get('shown')]   # found after he was asked: the next ask's
            o.update(status='answered', answer=word or pick, by='owner', source='askuser', answeredAt=paths.kit_stamp())
            _save(o)
        elif pick:
            print(f"{ask} is answered already ({o.get('answer')}); what he did not pick: bossy.py start -Run <run> | -Task <id> on his word. Without -Pick it prints the picked ones again")
            return 1
    live = {u['key'] for u in units()}
    rc = start_units([u for u in o['units'] if u.get('picked') and u['key'] in live], wait, max_seconds)
    if n := refresh():
        print(f"{len(_open(n))} more found since he was asked: bossy.py start -Ask {n['id']}")
    return rc


def start_units(us, wait=0, max_seconds=150, quiet=False):
    """One line per picked unit or run; never a deploy."""
    from bossy.lib import orphans, start
    if not us and quiet:
        return 0
    if not us:
        print('nothing to start; the rest stays listed: bossy.py start -List')
        return 0
    rows = {(b.get('agent'), b.get('run') or ''): b for b in sorted(wu.rows(util.read_json_files(paths.kit_path('board'))), key=lambda b: str(b.get('beat') or ''))}
    picks = {}
    for u in us:
        b = rows.get((u['agent'], u['run'])) or {}
        if u['kind'] == 'run':
            picks.setdefault(u['run'], []).extend([u['agent']] if u['agent'] else [])
        elif u['kind'] == 'agent':
            util.emit(start._agent_lines([b], [], u['what']))
        else:
            st = wu.state(b)
            un = '' if st.get('done') else st.get('unit')
            try:
                go = wu.prompt(un) if un else ''
            except (work.Held, work.Lost) as e:   # as start._agent_lines: the others still start
                print(f"NOT STARTED {u['agent']}: {e}")
                continue
            print(orphans.format_agent(b.get('type') or 'devy', f"go on with {u['run'] or u['agent']}", go or f"Continue from {b.get('handoffBrief')}: board join -Agent {u['agent']} -Run '{u['run']}' -Resume; never redo a finished step." + start.no_deploy(b)))
    return start.start_runs(picks=picks, wait=wait, max_seconds=max_seconds) if picks else 0
