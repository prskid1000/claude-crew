"""crash: after a crash or power cut with no stop word the owner is asked ONCE which unfinished tasks go on (one decision record, kept
until it is answered: a second session or crash adds what it finds, never a second ask); only what he picks starts.
Usage: bossy.py start -Ask <id> (the questions) | -Ask <id> -Pick all|none|1,3 (his answer; start.py calls answer). Used by the session start, start.py, orphans.py, supervise.py.
Exit codes: 0 ok · 1 no such ask, not answered so, or OFFLINE · 2 usage.

Sections: L16-58 units · L61-170 ask · L173-217 hold · L220-294 answer"""
import json, re, time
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
    areas, an agent started alone, a handoff nobody took. The key names this crash of it: cut again later, it is asked again. One found finished
    (drop_finished) is no unit any more, in whatever ask it stands."""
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
    held, over = stops.stops(), {u['key'] for o in decisions.records() for u in (o.get('units') if isinstance(o.get('units'), list) else []) if u.get('done')}
    return [u for u in ({**u, 'key': f"{u['run']}|{u['agent']}|{u['at']}"} for u in out if u['at']) if u['key'] not in over and not _stop_of(held, u)]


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


def refresh(hours=168, us=None, seen=None):
    """The open ask with today's units (made when a crash cut something nobody was asked about), or None; us: units() read a moment ago, when the asks
    named the keys `seen`: what another process added since stays."""
    with _lock():
        asks, us = _asks(), units(hours) if us is None else us
        o = next((a for a in asks if a['status'] == 'pending'), None)
        known = {u['key'] for a in asks for u in a['units']}
        first = min([t.timestamp() for a in decisions.records() if isinstance(a.get('units'), list) and (t := util.parse_at(a.get('at')))] + [util.now().timestamp()])
        recent = max(util.now().timestamp() - hours * 3600, first - 24 * 3600)   # param-ok: what was cut a day before the install's first ask is left to start -List
        new = [u for u in us if u['key'] not in known and (t := util.parse_at(u['at'])) and t.timestamp() > recent]
        live = {u['key'] for u in us}
        moved = [u for u in (o or {}).get('units') or [] if bool(u.get('gone')) != (u['key'] not in live) and (seen is None or u['key'] in seen)]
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
            o.update(status='withdrawn', withdrawnAt=paths.kit_stamp(), withdrawnBy='kit', withdrawnWhy='moot: nothing of it is left to start')
            _save(o)
            return None
        if o and (new or moved):
            _save(o)
        return o


def drop_finished(seconds, hours=168):
    """(the open ask, units()) without the work host and tracker show as finished (start.finished: start -List's rule); what it could not read
    stays. Only where the ask is made or shown: it asks the network, so never in a gate. An ask left with nothing closes itself, with no answer in it."""
    from bossy.lib import start
    us, t0 = units(hours), time.monotonic()
    refresh(hours, us)
    live, seen = {u['key'] for u in us}, {u['key'] for a in _asks() for u in a['units']}
    todo = sorted((u for a in _asks() for u in a['units'] if u['key'] in live), key=lambda u: str(u.get('checked') or ''))   # what an earlier check did not reach comes first
    if got := start.finished(todo, seconds, hours) if todo else {}:
        with _lock():
            for a in _asks():
                if hit := [u for u in a['units'] if u['key'] in got]:
                    for u in hit:
                        u.update(checked=paths.kit_stamp(), **({'done': True} if got[u['key']] else {}))
                    _save(a)
    us = [u for u in us if not got.get(u['key'])] if time.monotonic() - t0 < 10 else units(hours)   # param-ok: a long check: work may have started since
    return refresh(hours, us, seen), us


def _open(o):
    return [u for u in o['units'] if not u.get('gone')]


def _run(u):   # an agent started without a run goes by its own name
    return (u['run'] or u['agent']).lower()


def _name(u):
    return f"{u['what'][:60]} ({' '.join(x for x in (u['run'], u['agent']) if x)})"


def questions(o, us):
    """AskUserQuestion calls for these units, at most 4 questions with 2-4 options each: All first, every task pickable."""
    opts = [{'label': 'All (Recommended)', 'description': 'Every task listed here goes on'}, {'label': 'None', 'description': 'Nothing starts; each stays listed: bossy.py start -List'}] \
        + [{'label': f"{u['n']}: {u['what'].split(' · ')[-1][:60]}", 'description': f"{' '.join(x for x in (u['run'], u['agent']) if x)}: {u['what']}"[:200]} for u in us]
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


def lines(hours=168, seconds=4):   # param-ok: the session start hook has 15 s for everything
    """The session start's and start -List's lines: the open ask, and picks that never started. Work not checked yet is counted, not named."""
    (o, live), out = drop_finished(seconds, hours), []
    if o:
        us = [u for u in _open(o) if u.get('checked')]
        more = len(_open(o)) - len(us)
        said = '; '.join([*map(_name, us[:4]), *([f'+{len(us) - 4}'] if len(us) > 4 else []), *([f'{more} not checked against host and tracker yet'] if more else [])])
        out.append(f"CRASH: {len(_open(o))} unfinished task(s), start NONE before the owner's answer: bossy.py start -Ask {o['id']} prints the one ask to put to him ({said})")
    for a, got in _unstarted(live):
        out.append(f"CRASH: the owner picked {len(got)} task(s) that never started ({'; '.join(map(_name, got[:4]))}): bossy.py start -Ask {a['id']}")
    return out


# ---- hold: nothing in the ask starts by another way
def unanswered(run='', task=''):
    """A line when the open ask holds this run, task, or (neither named) anything; '' = free to start."""
    o = next((a for a in _asks() if a['status'] == 'pending'), None)
    ids = stops.both_ids([task]) if task else set()
    hit = [u for u in _open(o) if (not run and not task) or (run and _run(u) == run.lower()) or ids & {t.lower() for t in u['tasks']}] if o else []
    return f"NOT STARTED: the owner has not answered the crash ask {o['id']} yet ({'; '.join(map(_name, hit[:4]))}): bossy.py start -Ask {o['id']}, then -Pick {','.join(str(u['n']) for u in hit)} on his word" if hit else ''


def held(agent='', run=''):
    """The ask that keeps this agent's or run's cut work from starting: not answered yet, or not picked; '' = none."""
    if not (agent or run):
        return ''
    live = None
    for a in _asks():
        for u in _open(a):
            if (not agent or agent in (u['agent'], f"devy-{u['agent']}")) and (not run or u['run'] == run) and not u.get('picked'):
                live = {x['key'] for x in units()} if live is None else live
                if u['key'] in live:
                    return f"cut by the crash, {'not picked by the owner' if a['status'] == 'answered' else 'the owner is not asked or has not answered yet'}: only his word starts it (bossy.py start {'-Ask ' + a['id'] if a['status'] == 'pending' else '-Run ' + (run or agent)})"
    return ''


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
    if pick:
        refresh()
    else:
        drop_finished(min(90, max_seconds))   # param-ok: under the 120 s a shell call has
    with _lock():
        o = next((a for a in _asks() if a['id'] == ask), None)
        if not o:
            print(f'no open crash ask {ask}: bossy.py start -List')
            return 1
        us = _open(o)
        if o['status'] == 'pending' and not pick:
            more, us = len(us), [u for u in us if u.get('checked')]
            if more > len(us):
                print(f'{more - len(us)} more not checked against host and tracker yet, not asked here: run this again')
            if not us:
                return 0
            for u in us:
                u['shown'] = True
            _save(o)
            for q in questions(o, us):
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
