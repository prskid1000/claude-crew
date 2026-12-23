"""crash: after a crash or power cut with no stop word the owner is asked ONCE which unfinished tasks go on (one decision record, kept
until it is answered: a second session or crash adds what it finds, never a second ask); only what he picks starts.
Usage: bossy.py start -Ask <id> (the questions) | -Ask <id> -Pick all|none|1,3 (his answer; start.py calls answer). Used by the session start, start.py, orphans.py, supervise.py.
Exit codes: 0 ok · 1 no such ask, not answered so, or OFFLINE · 2 usage.

Sections: L20-61 units · L64-191 ask · L194-207 hold · L210-354 whose · L357-431 gate · L434-500 answer"""
import functools, json, re, types
import os.path as osp

from _kit import decisions, jsonio, locks, log, paths, stops, work
from bossy.lib import units as wu, util

AGE = 24 * 400   # hours: neither the question nor his no ends with start's window
NO_RUN = '-'   # as run: this agent's row that has no run, not every run it has
NO_ASK_TYPES = ('revy', 'steppy')   # a helper's step: its parent starts it again; one with an open checkpoint counts

_low = lambda x: str(x or '').lower()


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
def _asks(every=None):
    return [o for o in (decisions.records() if every is None else every) if isinstance(o.get('units'), list) and o.get('status') in ('pending', 'answered')]


def _lock():
    return locks.locked(osp.join(paths.kit_path('decisions', create=True), 'crash-ask'))


def _save(o):
    from bossy.lib import decide
    decide._save(paths.kit_path('decisions', create=True), o)


def refresh(hours=168, seen=None):
    """The open ask with today's units (made when a crash cut something nobody was asked about), or None. seen: a list that gets the units read."""
    with _lock():
        every = decisions.records()
        asks, us, names = _asks(every), units(AGE), _launched()
        if seen is not None:
            seen += us
        o = next((a for a in asks if a['status'] == 'pending'), None)
        known = {u['key']: u for a in asks for u in a['units']}
        first = min([t.timestamp() for a in every if isinstance(a.get('units'), list) and (t := util.parse_at(a.get('at')))] + [util.now().timestamp()])
        recent = max(util.now().timestamp() - hours * 3600, first - 24 * 3600)   # param-ok: what was cut a day before the install's first ask is left to start -List
        new = [u for u in us if not _said(u, known, names) and (t := util.parse_at(u['at'])) and t.timestamp() > recent]
        live = {u['key'] for u in us} | {was['key'] for u in us if (was := _said(u, known, names))}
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


def _launched():
    from bossy.lib import launch
    return {_low(r.get('run') or launch.launch_run_name(r.get('args'))) for r in util.read_json_files(paths.kit_path('launches')) if r.get('script')}


def _said(u, said, names):
    """The asked unit this one is, or None: its key; the same agent of the same run cut no later (a lost row is put back with an older time); a row
    of any agent of an asked area or run whose launch record was cleaned. said: {key: unit}; names: the runs that have a launch record."""
    at = lambda x: util.parse_at(x['at']) or util.now()

    def same(o):
        if _low(o['run']) != _low(u['run']):
            return False
        if o['kind'] == 'run' and _low(o['run']) not in names and not (o.get('picked') and at(u) > (util.parse_at(o.get('pickedAt')) or at(o))):   # cut after he picked it: a new cut
            return not o['agent'] or u['agent'] == o['agent'] or u['agent'].endswith(f"-{o['agent']}")
        return o['agent'].removeprefix('devy-') == u['agent'].removeprefix('devy-') and at(o) >= at(u)
    return said.get(u['key']) or next((o for o in reversed(list(said.values())) if same(o)), None)


def _still(asked):
    """[(asked unit, the open unit it is today)] of these asked units: every reader of an answer goes by this, never by the key alone."""
    said, names = {u['key']: u for u in asked}, _launched()
    return [(o, u) for u in units(AGE) if (o := _said(u, said, names))] if asked else []


@functools.lru_cache(maxsize=8192)
def _ids(text):
    """The task ids an items text names, lower case, and its plain words: an id of digits only is a task too."""
    return frozenset(t.lower() for t in util.item_tasks(text)) | frozenset(re.split(r'[\s,;()#]+', text.lower()))


def _on(x, ids):
    """Does a unit or an items text name one of these task ids (lower case)."""
    text = x if isinstance(x, str) or x is None else x.get('what')
    return bool(ids & _ids(str(text or '')) or ids & {t.lower() for t in ([] if text is x else x.get('tasks') or [])})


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


def _unstarted():
    """Picked by the owner, not running yet: [(ask, units)]; the session died between the answer and the start."""
    return [(a, got) for a in _asks() if a['status'] == 'answered' and (got := [u for o, u in _still(a['units']) if o.get('picked')])]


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
    for a, got in _unstarted():
        out.append(f"CRASH: the owner picked {len(got)} task(s) that never started ({'; '.join(map(_name, got[:4]))}): bossy.py start -Ask {a['id']}")
    return out


# ---- hold: nothing in the ask starts by another way
def unanswered(run='', task=''):
    """A line when the open ask holds this run, task, or (neither named) anything; '' = free to start."""
    o = next((a for a in _asks() if a['status'] == 'pending'), None)
    ids = stops.both_ids([task]) if task else set()
    hit = [u for u in _open(o) if (not run and not task) or (run and _run(u) == run.lower()) or ids and _on(u, ids)] if o else []
    return f"NOT STARTED: the owner has not answered the crash ask {o['id']} yet ({'; '.join(map(_name, hit[:4]))}): bossy.py start -Ask {o['id']}, then -Pick {','.join(str(u['n']) for u in hit)} on his word" if hit else ''


def unseen(run='', task=''):
    """A line when work of this run, task, or (neither named) any lost its session and is not in the ask yet; '' = none."""
    now = _Now()
    found = whose(run=run, task=task, now=now) if run or task else [w for b in now.rows if b.get('status') != 'left' for w in now.of_agent(b.get('agent'), {_low(b.get('run'))})]
    return next((f'NOT STARTED: {_why(w)}' for w in found if w['state'] == 'unseen'), '')


# ---- whose: names -> the exact units of work and their state; held, the gate and so every start line read only this
WAITS = ('cut', 'left out', 'unseen', 'not asked')
_leaf = lambda p: osp.basename(str(p or '').rstrip('\\/'))


class _Now:
    """What crash asks, board, work records and launch records say at this moment."""
    def __init__(self, us=None):
        from bossy.lib import launch
        self.said = {u['key']: ({**u, 'state': 'cut' if a['status'] == 'pending' else 'picked' if u.get('picked') else 'left out', 'ask': a['id']}) for a in _asks() for u in a['units']}
        names = _launched()
        self.units = [{**o, 'at': u['at']} if (o := _said(u, self.said, names)) else {**u, 'state': 'not asked'} for u in (units(AGE) if us is None else us)]   # after a refresh: cut long before the first ask (start -List has it), or the owner just lifted its stop
        self.rows = sorted(wu.rows(util.read_json_files(paths.kit_path('board'))), key=lambda b: str(b.get('beat') or ''))
        have = {(str(b.get('agent') or '').removeprefix('devy-'), _low(b.get('run'))) for b in self.rows}
        got = {u['key'] for u in self.units}
        self.units += [u for u in self.said.values() if u['state'] == 'left out' and u['key'] not in got and (u['agent'].removeprefix('devy-'), _low(u['run'])) not in have and _low(u['run']) not in names]   # its records were cleaned: still his no
        self.lost = []
        self.recs = work.open_units(skip_lost=True, lost=self.lost)
        self.stopped = launch.stopped_runs(hours=AGE)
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

    def dead(self, row):
        """Its session process is gone; one set to work again lives on its moving transcript until its first beat names the new process."""
        from bossy.lib import board
        return util.holder_alive(row) is False and not (row.get('resumedAt') and board._tx_moved(row, self.rows))

    def area(self, agent, names):
        """The area of these runs an agent works for (a1, devy-a1, shippy-a1), '' when its name tells none."""
        ids = {str(g['id']) for r in self.launches if r['name'] in names for g in r['areas']}
        return max((i for i in ids if agent == i or agent.endswith(f'-{i}')), key=len, default='')

    def of_agent(self, agent, names):
        """The units of one agent in one run (names: that run's)."""
        row = next((b for b in reversed(self.rows) if b.get('agent') == agent and _low(b.get('run')) in names), {})
        me = {'agent': agent, 'run': row.get('run') or min(names, default='')}
        if row and row.get('status') != 'left' and not self.dead(row):
            return [{**me, 'state': 'living'}]
        area = self.area(agent, names)
        if hit := [u for u in self.units if _low(u['run']) in names and (u['agent'] in ('', area) or not area if u['kind'] == 'run' else u['agent'] == agent)]:   # no area of that name: the whole run
            return hit
        rec = next((r for r in self.recs if (r.get('last') or {}).get('name') == agent and _low(r.get('run')) in names), None)
        if rec:
            row = next((b for b in self.rows if b.get('session') == rec['last'].get('agent')), {})
        if row.get('status') != 'left' and self.dead(row) or rec and row.get('status') == 'left' and not (row.get('crashed') or row.get('handoffBrief')):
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
        """Every unit on a task; one cut before the task went to somebody new of its own type is out of it (a reviewer or tester takes nothing over). Several with commas: one of them waits, all wait."""
        ids = stops.both_ids(task.split(','))
        on, me = lambda x: _on(x, ids), lambda b: (b.get('agent'), _low(b.get('run')))
        proc_of = lambda b: (b.get('holderPid'), b.get('holderStart')) if b.get('holderPid') else None
        base = lambda b: str(b.get('unit') or '').split('#')[0]
        rows = [b for b in self.rows if on(b.get('items'))]
        going = [(r, g) for r in self.launches for g in r['areas'] if on(g.get('items')) and self.run_state({r['name']}) == 'living']
        first = {}   # agent -> when it came to the task, and in which process: a second join is nobody new
        for t, b in sorted(((t, b) for b in rows if (t := util.parse_at(b.get('joined')))), key=lambda x: x[0]):
            first.setdefault(me(b), (t, proc_of(b)))
        came = [(first[me(b)][0], b.get('agent'), base(b), b.get('type'), first[me(b)][1]) for b in rows if me(b) in first] + [(util.parse_at(r.get('at')), g['id'], '', 'devy', proc_of(r)) for r, g in going]
        mine = [u for u in [*self.units, *self.said.values()] if on(u)]
        picks = {u['key']: ({u['agent'], f"devy-{u['agent']}"}, {base(b) for b in self.rows if (b.get('agent'), _low(b.get('run'))) == (u['agent'], _low(u['run']))} - {''}) for u in mine if u.get('picked')}
        goes_on = lambda name, unit, but: any(k != but and (name in who or unit in recs) for k, (who, recs) in picks.items())   # he picked one of two cut on it: that one's return hands over nothing

        def given_on(u):
            row = next((b for b in reversed(self.rows) if b.get('agent') in (u['agent'], f"devy-{u['agent']}") and _low(b.get('run')) == _low(u['run'])), {})
            at = util.parse_at(row.get('beat') or u.get('at'))   # its last sign of life: the mark comes later
            return bool(at) and any(t and t > at and typ == (row.get('type') or 'devy') and not (p and p == proc_of(row)) and not goes_on(name, unit, u.get('key')) for t, name, unit, typ, p in came)   # one of the same process was cut with it
        found = {u['key']: u for u in self.units if on(u)}
        for b in {(b.get('agent'), _low(b.get('run'))): b for b in rows}.values():
            for w in self.of_agent(b.get('agent'), {_low(b.get('run'))}):
                if not w.get('what') or on(w):
                    found.setdefault(w.get('key') or (w['agent'], w['run']), w if w.get('at') else {**w, 'at': b.get('beat')})
        return [w for w in found.values() if w['state'] not in WAITS or not given_on(w)] + [{'agent': g['id'], 'run': r['name'], 'state': 'living'} for r, g in going]


def whose(agent='', run='', path='', branch='', task='', now=None):
    """[{agent, run, state}]: every unit of work these names mean, [] when nobody can tell. A place says it best, then agent and run, then the
    task; an agent id without its run means each run that has it. state: cut (the owner has not answered), left out (he did not pick it), unseen
    (its session ended, no sweep has marked it), picked, living, ended (finished, handed over in a living session or stopped), not asked (no
    ask names it: refresh() first, as the gate does). now: a state already loaded."""
    now = now or _Now()
    if (path or branch) and (hit := now.at_place(path, branch)) is not None:
        return hit
    got = _named(now, agent, run, task)
    return got or ([{'agent': '', 'run': '', 'state': 'unseen', 'unit': now.lost[0]}] if (path or branch) and now.lost else [])   # nobody knows the place, and one record cannot be read: it may be that one's


def _named(now, agent, run, task):
    names = {''} if run == NO_RUN else now.names(run) if run else set()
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
    return f"cut by the crash, {'the owner has not answered yet' if asked else 'the owner was never asked about it' if w['state'] == 'not asked' else 'not picked by the owner'} ({who}): only his word starts it (bossy.py start {'-Ask ' + w['ask'] if asked else '-Run ' + (w['run'] or w['agent'])})"


def held(agent='', run='', task='', now=None):
    """Why this agent's, run's or task's cut work does not start: not answered yet, or not picked; '' = none."""
    return next((_why(w) for w in whose(agent, run, task=task, now=now) if w['state'] in ('cut', 'left out')), '')


# ---- gate: the one yes or "ask first" of every line that tells someone to start, resume or relaunch work (test_start walks them all)
START = re.compile(r'\b(?i:start|launch|run|one|then) /(?:buildy|testy)\b|\bONE wave\b|\b(?:Agent|Workflow)\(|(?i:\b(?:(?:re)?spawn|relaunch|resume (?:it|its|the)|mode resume|redo)\b)')


def _look(once):
    """The ask and the state after a refresh, loaded once per `once` (any object of the caller's pass: a load reads every board row)."""
    if not hasattr(once, 'crash_now'):
        us = []
        o = refresh(seen=us)
        once.crash_now = o, _Now(us)
    return once.crash_now


def ask_first(agent='', run='', path='', branch='', task='', once=None):
    """'' = this work may start, else what to print instead of its start line: a unit the names mean waits (WAITS), or nobody can tell whose
    work it is while a crash ask is open. A handoff its agent wrote needs no answer while its session lives. once: see _look; many questions, one load."""
    try:
        o, now = _look(types.SimpleNamespace() if once is None else once)
        found = whose(*(str(x or '') for x in (agent, run, path, branch, task)), now=now)
        if w := next((w for w in found if w['state'] in WAITS), None):
            return _why(w)
        return f"the owner has not answered the crash ask yet: nothing starts before (bossy.py start -Ask {o['id']})" if o and not found else ''
    except Exception as e:   # noqa: BLE001 (a gate that cannot answer never says yes)
        return f'crash gate failed ({type(e).__name__}: {e}): start nothing, look at bossy.py start -List'


def _asked(gate, once):
    try:
        return ask_first(**(gate or {}), once=once)
    except TypeError as e:   # a gate that names no work as ask_first knows it
        return f'crash gate failed ({e}): start nothing, look at bossy.py start -List'


def gate_flags(flags, once=None):
    """The sweep's flags, each ACT / WATCH that would start work changed to a WATCH with the reason when it waits; f['gate']: whose work it is
    (ask_first's names; none: held while any crash ask is open). Asked where flags are stored and again where stored ones are printed."""
    said, once = {}, types.SimpleNamespace() if once is None else once
    for f in flags or []:
        if f.get('level') in ('ACT', 'WATCH') and START.search(str(f.get('action') or '')):
            who = f.get('gate') or {}
            k = json.dumps(who, sort_keys=True, default=str)
            if k not in said:
                said[k] = _asked(who, once)
            if said[k]:
                f.update(level='WATCH', action=said[k])
                f.pop('next', None)   # flag_cells shows it before the action
    return flags


def gate_line(x, gate=None, once=None):
    """A stored flag line as it may be printed now; gate: its flag's; once: ask_first's."""
    return f"{x.split(' -> ')[0]} -> {why}" if START.search(x) and (why := _asked(gate, types.SimpleNamespace() if once is None else once)) else x


def _left():
    """[(ask, [(asked unit, the open unit it is today)])] of the answered asks: not picked, still open."""
    return [(a, got) for a in _asks() if a['status'] == 'answered' and (got := [(o, u) for o, u in _still(a['units']) if not o.get('picked')])]


def left_lines(hours=168):
    """start -List's lines of what the owner did not pick and no run line names."""
    return [f"not picked after the crash: {_name(u)}: bossy.py start -Run {u['run'] or u['agent']}" for _, us in _left() for _, u in us if u['kind'] != 'run']


def take(run='', task=''):
    """The owner's later word for units he had not picked -> them, picked now."""
    out, ids = [], stops.both_ids([task]) if task else set()
    with _lock():
        for a, us in _left():
            if hit := [(o, u) for o, u in us if (run and _run(u) == run.lower()) or ids and (_on(u, ids) or _on(o, ids))]:
                for o, u in hit:
                    o.update(picked=True, pickedAt=paths.kit_stamp())
                    out.append(u)
                _save(a)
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
                u['pickedAt'] = paths.kit_stamp() if u['picked'] else ''
            o['units'] = [u for u in o['units'] if u.get('shown')]   # found after he was asked: the next ask's
            o.update(status='answered', answer=word or pick, by='owner', source='askuser', answeredAt=paths.kit_stamp())
            _save(o)
        elif pick:
            print(f"{ask} is answered already ({o.get('answer')}); what he did not pick: bossy.py start -Run <run> | -Task <id> on his word. Without -Pick it prints the picked ones again")
            return 1
    rc = start_units([u for was, u in _still(o['units']) if was.get('picked')], wait, max_seconds)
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
    return start.start_runs(picks=picks, wait=wait, hours=AGE, max_seconds=max_seconds) if picks else 0
