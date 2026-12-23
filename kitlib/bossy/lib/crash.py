"""crash: after a crash or power cut with no stop word the owner is asked ONCE which unfinished tasks go on (one decision record, kept
until it is answered: a second session or crash adds what it finds, never a second ask); only what he picks starts.
Usage: bossy.py start -Ask <id> (the questions) | -Ask <id> -Pick all|none|1,3 (his answer; start.py calls answer). Used by the session start, start.py, orphans.py, supervise.py.
Exit codes: 0 ok · 1 no such ask, not answered so, or OFFLINE · 2 usage.

Sections: L16-57 units · L60-148 ask · L151-157 hold · L160-285 whose · L288-346 gate · L349-415 answer"""
import json, re
import os.path as osp

from _kit import decisions, jsonio, locks, log, paths, stops, work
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


# ---- whose: names -> the exact units of work and their state; held, the gate and so every start line read only this
WAITS = ('cut', 'left out', 'unseen')
_low = lambda x: str(x or '').lower()
_leaf = lambda p: osp.basename(str(p or '').rstrip('\\/'))


class _Now:
    """What crash asks, board, work records and launch records say at this moment."""
    def __init__(self):
        from bossy.lib import launch
        self.said = {u['key']: ({**u, 'state': 'cut' if a['status'] == 'pending' else 'picked' if u.get('picked') else 'left out', 'ask': a['id']}) for a in _asks() for u in a['units']}
        self.units = [self.said.get(u['key']) or {**u, 'state': 'not asked'} for u in units()]   # after a refresh: cut long before the first ask (start -List has it), or the owner just lifted its stop
        self.rows = sorted(wu.rows(util.read_json_files(paths.kit_path('board'))), key=lambda b: str(b.get('beat') or ''))
        self.recs = work.open_units(skip_lost=True)
        self.stopped = launch.stopped_runs(hours=168)   # param-ok: start's window
        self.launches = [{**r, 'name': _low(r.get('run') or launch.launch_run_name(r.get('args'))), 'areas': [g for g in (r.get('args') if isinstance(r.get('args'), dict) else {}).get('agents') or [] if isinstance(g, dict) and g.get('id')]}
                         for r in util.read_json_files(paths.kit_path('launches')) if r.get('script')]

    def names(self, run):
        """A run's name, also for its run id or workflow folder."""
        low = _low(run)
        return {low} | {r['name'] for r in self.launches if low in (_low(r.get('runId')), _low(_leaf(r.get('wfDir'))))} | {_low(s['run']) for s in self.stopped if _low(s.get('runId')) == low}

    def run_state(self, names):
        """A launched run's own state, '' when no launch record names it."""
        if s := next((s for s in self.stopped if _low(s['run']) in names), None):
            recs = [r for f in (s.get('selfFile'), s.get('file')) if f and (r := jsonio.read_json(f))]
            return 'unseen' if not s.get('paused') and not any(r.get('crashed') for r in recs) and any(util.holder_alive(r) is False for r in recs) else 'ended'
        hit = [r for r in self.launches if r['name'] in names]
        return '' if not hit else 'living' if any(not r.get('completed') and util.holder_alive(r) is not False for r in hit) else 'ended'

    def area(self, agent, names):
        """The area of these runs an agent works for (a1, devy-a1, shippy-a1), '' when its name tells none."""
        ids = {str(g['id']) for r in self.launches if r['name'] in names for g in r['areas']}
        return max((i for i in ids if agent == i or agent.endswith(f'-{i}')), key=len, default='')

    def of_agent(self, agent, names):
        """The units of one agent in one run (names: that run's)."""
        row = next((b for b in reversed(self.rows) if b.get('agent') == agent and _low(b.get('run')) in names), {})
        me = {'agent': agent, 'run': row.get('run') or min(names, default='')}
        if row and row.get('status') != 'left' and util.holder_alive(row) is not False:
            return [{**me, 'state': 'living'}]
        area = self.area(agent, names)
        if hit := [u for u in self.units if _low(u['run']) in names and (u['agent'] in ('', area) or not area if u['kind'] == 'run' else u['agent'] == agent)]:   # no area of that name: the whole run
            return hit
        rec = next((r for r in self.recs if (r.get('last') or {}).get('name') == agent and _low(r.get('run')) in names), None)
        if rec:
            row = next((b for b in self.rows if b.get('session') == rec['last'].get('agent')), {})
        if row.get('status') != 'left' and util.holder_alive(row) is False or rec and row.get('status') == 'left' and not (row.get('crashed') or row.get('handoffBrief')):
            return [{**me, 'state': 'unseen', 'unit': (rec or {}).get('unit')}]
        st = 'ended' if row or rec else self.run_state(names)
        return [{**me, 'state': st}] if st else []

    def at_place(self, path, branch):
        """The unit whose worktree or branch this is, None when nothing says so."""
        full = lambda p: osp.normcase(osp.abspath(p)) if p else '-'
        place = lambda r: r.get('place') or {}
        rec = next((r for hit in (lambda r: path and full(place(r).get('worktree')) == full(path), lambda r: branch and place(r).get('branch') == branch,
                                  lambda r: branch and any(x.get('part') == 'worktree removed' and x.get('result') == branch for x in r.get('parts') or [])) for r in self.recs if hit(r)), None)
        if rec:
            last = rec.get('last') or {}
            row = next((b for b in self.rows if b.get('session') == last.get('agent')), {})
            run = _low(row.get('run') or rec.get('run'))
            if hit := [u for u in self.units if u['agent'] == last.get('name') and _low(u['run']) == run]:
                return hit
            seen = row.get('crashed') or row.get('handoffBrief')   # else its agent may still be at it, or was cut a moment ago
            return [{'agent': last.get('name') or '', 'run': run, 'state': 'ended' if seen else 'unseen', 'unit': rec['unit']}]
        b = next((b for b in reversed(self.rows) if path and b.get('type') not in ('coordinator', *NO_ASK_TYPES) and any(log.claim_holds(w, path) for w in b.get('worktrees') or [])), None)
        return self.of_agent(b.get('agent'), {_low(b.get('run'))}) if b else None

    def of_task(self, task):
        """Every unit on a task; one cut before the task went to somebody new is out of it."""
        ids = stops.both_ids([task])
        on = lambda text: ids & {x.lower() for x in util.item_tasks(text)}
        base = lambda b: str(b.get('unit') or '').split('#')[0]
        rows = [b for b in self.rows if on(b.get('items'))]
        going = [(r, g) for r in self.launches for g in r['areas'] if on(g.get('items')) and self.run_state({r['name']}) == 'living']
        came = [(util.parse_at(b.get('joined')), b.get('agent'), base(b)) for b in rows] + [(util.parse_at(r.get('at')), g['id'], '') for r, g in going]
        mine = [u for u in [*self.units, *self.said.values()] if ids & {t.lower() for t in u['tasks']}]
        picks = {u['key']: ({u['agent'], f"devy-{u['agent']}"}, {base(b) for b in self.rows if (b.get('agent'), _low(b.get('run'))) == (u['agent'], _low(u['run']))} - {''}) for u in mine if u.get('picked')}
        goes_on = lambda name, unit, but: any(k != but and (name in who or unit in recs) for k, (who, recs) in picks.items())   # he picked one of two cut on it: that one's return hands over nothing

        def given_on(u):
            at = util.parse_at(u.get('at'))
            return bool(at) and any(t and t > at and not goes_on(name, unit, u.get('key')) for t, name, unit in came)
        found = {u['key']: u for u in self.units if ids & {t.lower() for t in u['tasks']}}
        for b in {(b.get('agent'), _low(b.get('run'))): b for b in rows}.values():
            for w in self.of_agent(b.get('agent'), {_low(b.get('run'))}):
                if not w.get('tasks') or ids & {t.lower() for t in w['tasks']}:
                    found.setdefault(w.get('key') or (w['agent'], w['run']), w if w.get('at') else {**w, 'at': b.get('beat')})
        return [w for w in found.values() if w['state'] not in WAITS or not given_on(w)] + [{'agent': g['id'], 'run': r['name'], 'state': 'living'} for r, g in going]


def whose(agent='', run='', path='', branch='', task=''):
    """[{agent, run, state}]: every unit of work these names mean, [] when nobody can tell. A place says it best, then agent and run, then the
    task; an agent id without its run means each run that has it. state: cut (the owner has not answered), left out (he did not pick it), unseen
    (its session ended, no sweep has marked it), picked, living, ended (finished, handed over in a living session or stopped), not asked (no
    ask names it: refresh() first, as the gate does)."""
    now = _Now()
    if (path or branch) and (hit := now.at_place(path, branch)) is not None:
        return hit
    names = now.names(run) if run else set()
    if agent:
        runs = [names] if run else [{r} for r in sorted({_low(b.get('run')) for b in now.rows if b.get('agent') == agent} | {_low(r.get('run')) for r in now.recs if (r.get('last') or {}).get('name') == agent}
                                                        | {_low(u['run']) for u in now.units if agent in (u['agent'], f"devy-{u['agent']}")} or {r['name'] for r in now.launches if now.area(agent, {r['name']})})]
        return [w for r in runs for w in now.of_agent(agent, r)]
    if run:
        if hit := [u for u in now.units if _run(u) in names]:
            return hit
        if st := now.run_state(names):
            return [{'agent': '', 'run': run, 'state': st}]
        return [w for a in sorted({str(b.get('agent')) for b in now.rows if _low(b.get('run')) in names}) for w in now.of_agent(a, names)]
    return now.of_task(task) if task else []


def _why(w):
    who = ' '.join(x for x in (w['run'], w['agent']) if x)
    if w['state'] == 'unseen':
        return f"{'its unit ' + w['unit'] if w.get('unit') else who} is open and not seen as cut yet: nothing starts it; a sweep asks the owner once it is"
    asked = w['state'] == 'cut'
    return f"cut by the crash, {'the owner has not answered yet' if asked else 'not picked by the owner'} ({who}): only his word starts it (bossy.py start {'-Ask ' + w['ask'] if asked else '-Run ' + (w['run'] or w['agent'])})"


def held(agent='', run='', task=''):
    """Why this agent's, run's or task's cut work does not start: not answered yet, or not picked; '' = none."""
    return next((_why(w) for w in whose(agent, run, task=task) if w['state'] in ('cut', 'left out')), '')


# ---- gate: the one yes or "ask first" of every line that tells someone to start, resume or relaunch work (test_start walks them all)
START = re.compile(r'\b(?:Agent|Workflow)\(|(?i:\b(?:(?:re)?spawn|relaunch|resume (?:it|its|the)|mode resume|redo)\b)')


def ask_first(agent='', run='', path='', branch='', task=''):
    """'' = this work may start, else what to print instead of its start line: a unit the names mean waits (WAITS), or nobody can tell whose
    work it is while a crash ask is open. A handoff its agent wrote needs no answer while its session lives."""
    try:
        o = refresh()
        found = whose(*(str(x or '') for x in (agent, run, path, branch, task)))
        if w := next((w for w in found if w['state'] in WAITS), None):
            return _why(w)
        return f"the owner has not answered the crash ask yet: nothing starts before (bossy.py start -Ask {o['id']})" if o and not found else ''
    except Exception as e:   # noqa: BLE001 (a gate that cannot answer never says yes)
        return f'crash gate failed ({type(e).__name__}: {e}): start nothing, look at bossy.py start -List'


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


def gate_line(x, gate=None):
    """A stored flag line as it may be printed now; gate: its flag's."""
    return f"{x.split(' -> ')[0]} -> {why}" if START.search(x) and (why := ask_first(**(gate or {}))) else x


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
