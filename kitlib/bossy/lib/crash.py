"""crash: after a crash or power cut with no stop word the owner is asked ONCE which unfinished tasks go on (one decision record, kept
until it is answered: a second session or crash adds what it finds, never a second ask); only what he picks starts.
Usage: bossy.py start -Ask <id> (the questions) | -Ask <id> -Pick all|none|1,3 (his answer; start.py calls answer). Used by the session start, start.py, orphans.py, supervise.py.
Exit codes: 0 ok · 1 no such ask, not answered so, or OFFLINE · 2 usage.

An asked unit stores its members {runs, agents: {name: tasks}, sessions, tasks}: member_of alone says whose work a name is, so a cleaned record changes no answer.
Sections: L22-117 units · L120-334 ask · L337-351 hold · L354-489 whose · L492-570 gate · L573-655 answer"""
import functools, json, re, types
import os.path as osp

from _kit import decisions, jsonio, locks, log, paths, stops, work
from bossy.lib import units as wu, util

AGE = 24 * 400   # hours: neither the question nor his no ends with start's window
NO_RUN = '-'   # as run: this agent's row that has no run, not every run it has
NO_ASK_TYPES = ('revy', 'steppy')   # a helper's step: its parent starts it again; one with an open checkpoint counts

_low = lambda x: str(x or '').lower()
_leaf = lambda p: osp.basename(str(p or '').rstrip('\\/'))


# ---- units: what a crash cut
class _Recs:
    """The board rows (oldest beat first) and launch records of this moment."""
    def __init__(self):
        from bossy.lib import launch
        self.rows = sorted(wu.rows(util.read_json_files(paths.kit_path('board'))), key=lambda b: str(b.get('beat') or ''))
        self.launches = [{**r, 'name': _low(r.get('run') or launch.launch_run_name(r.get('args'))), 'parent': launch.parent_key(r.get('args')),
                          'areas': [g for g in (r.get('args') if isinstance(r.get('args'), dict) else {}).get('agents') or [] if isinstance(g, dict) and g.get('id')]}
                         for r in util.read_json_files(paths.kit_path('launches')) if r.get('script')]


@functools.lru_cache(maxsize=8192)
def _ids(text):
    """The task ids an items text names, lower case: an id of digits only is a task too."""
    return frozenset(t.lower() for t in util.item_tasks(text)) | frozenset(w for w in re.split(r'[\s,;()#]+', text.lower()) if re.search(r'\d', w))


def _on(items, ids):
    return bool(ids & _ids(str(items or '')))


def _fits(agent, area):
    """An area's own agent: the area's id, or <type>-<id>; exact, so web-api is never api."""
    return _low(area) in (_low(agent), _low(agent).partition('-')[2])


def _members(u, recs, sibs=()):
    """Who belongs to a unit. helpers: agents of the run that no one area claims by name or task; they wait while one area waits, and no area starts them."""
    run, area, areas = _low(u['run']), u['agent'] if u['kind'] == 'run' else '', {}
    hit = [r for r in recs.launches if r['name'] == run] if u['kind'] == 'run' else []
    for g in (g for r in hit for g in r['areas']):
        areas.setdefault(str(g['id']), set()).update(_ids(str(g.get('items') or '')))
    if area and not areas:   # no launch record: the areas the ask names
        areas = {str(v['agent']): _ids(str(v.get('what') or '')) for v in sibs if v['kind'] == 'run' and v['agent'] and _low(v['run']) == run}
    areas = {a: t - {x for b, s in areas.items() if b != a for x in s} for a, t in areas.items()}   # an id two areas share (a check code) claims for none
    works = lambda b: [a for a in areas if _fits(b.get('agent'), a)] or [a for a, t in areas.items() if _on(b.get('items'), t)]
    rows = [b for b in recs.rows if _low(b.get('run')) == run and b.get('type') != 'coordinator' and (u['kind'] == 'run' or b.get('agent') == u['agent'])]
    own = [b for b in rows if not area or works(b) == [area]]
    helps = [b for b in rows if area and len(works(b)) != 1]
    agents = {**({} if u['kind'] == 'run' else {u['agent']: []}), **{str(b.get('agent')): sorted(_ids(str(b.get('items') or ''))) for b in own}}
    tasks = {t.lower() for t in u.get('tasks') or []} | _ids(str(u.get('what') or '')) | {t for ts in agents.values() for t in ts if not area}
    runs = {run or _low(u['agent']), run} | {_low(x) for r in hit for x in (r.get('runId'), _leaf(r.get('wfDir'))) if x}   # one started without a run goes by its own name
    return {'runs': sorted(runs), 'agents': agents, 'helpers': sorted({str(b.get('agent')) for b in helps} - set(agents)),
            'sessions': [b['session'] for b in own + helps if b.get('session')], 'tasks': sorted(tasks)}


def _match(u, agent='', runs=(), session='', ids=()):
    """Do these names mean this unit: every reader asks here."""
    m, a = u['members'], _low(agent)
    return bool((not runs or set(runs) & set(m['runs'])) and (not session or session in m['sessions']) and (not ids or set(ids) & set(m['tasks']))
                and (not a or {a, f'devy-{a}'} & {_low(x) for x in (*m['agents'], *m['helpers'])} or u['kind'] == 'run' and (_fits(a, u['agent']) if u['agent'] else a not in u.get('out', ()))))


def _over(ck, since):
    """Does this checkpoint finish work launched or joined at `since`: an older one of the same name proves nothing. A work record is its row's own."""
    at, since = util.parse_at((ck.get('steps') or [{}])[-1].get('at')), util.parse_at(since)
    return bool(ck.get('done')) and ('unit' in ck or not since or bool(at) and at >= since)


def _dead_rows(rows, taken):
    """The newest row per agent and run that a crash ended with work open; taken: run names a launch record answers for."""
    for b in {(b.get('agent'), b.get('run')): b for b in rows}.values():
        ck = wu.state(b)
        if b.get('crashed') and b.get('status') == 'left' and _low(b.get('run')) not in taken and b.get('type') != 'coordinator' and not _over(ck, b.get('joined')) \
                and not any(b.get(k) for k in ('handoffBrief', 'takenOverBy', 'finished', 'paused', 'stopped')) and (ck or b.get('type') not in NO_ASK_TYPES):
            yield b


def units(hours=168, recs=None):
    """Every unfinished task a crash cut and no stop holds -> [{key, run, agent, kind, what, tasks, at, life, members}]: an area of a workflow run, a run
    without areas, an agent started alone, a handoff nobody took. life: its last sign of life, for a mark can come much later."""
    from bossy.lib import board, launch, sessions
    recs, out = recs or _Recs(), []
    for s in launch.stopped_runs(hours=hours):
        if s.get('paused') or sessions.run_owner(s):
            continue
        at = next((r['crashed'] for f in (s.get('selfFile'), s.get('file')) if f and (r := jsonio.read_json(f)) and r.get('crashed')), '')
        areas = [g for g in (launch.run_args(s) or {}).get('agents') or [] if isinstance(g, dict) and (not s.get('left') or g.get('id') in s['left'])]
        for g in areas or [{}]:
            if not (g.get('id') and _over(util.area_checkpoint(g['id'], [s['run']]), s['at'])):
                out.append({'at': at, 'run': s['run'], 'agent': g.get('id') or '', 'kind': 'run', 'tasks': util.item_tasks(g.get('items')),
                            'what': ' · '.join(str(x) for x in (g.get('items'), g.get('area')) if x) or f"{s['leaf'][:-3]} run"})
    for b in _dead_rows(recs.rows, {r['name'] for r in recs.launches if not r.get('completed')}):
        out.append({'at': b['crashed'], 'life': min(str(b.get('beat') or b['crashed']), str(b['crashed'])), 'run': b.get('run') or '', 'agent': b.get('agent') or '', 'kind': 'agent',
                    'tasks': util.item_tasks(b.get('items')), 'what': str(b.get('items') or b.get('subject') or b.get('area') or b.get('type') or '')})
    runs = {_low(u['run']) for u in out if u['kind'] == 'run'}   # a workflow agent's handoff: its area is listed, its brief is named there
    for b in board.handoffs(hours) or []:
        if util.holder_alive(b) is False and _low(b.get('run')) not in runs:
            out.append({'at': b.get('beat') or '', 'run': b.get('run') or '', 'agent': b.get('agent') or '', 'kind': 'handoff', 'tasks': util.item_tasks(b.get('items')), 'brief': b.get('handoffBrief') or '',
                        'what': f"handed over, not taken yet: {b.get('items') or b.get('subject') or b.get('type') or ''}"})
    held = stops.stops()
    return [{'life': u['at'], **u, 'key': f"{u['run']}|{u['agent']}|{u['at']}", 'members': _members(u, recs)} for u in out if u['at'] and not _stop_of(held, u)]


def _stop_of(held, u):
    return next((s for s in held if stops.covers(s, stops.unit_of(own=False, run=u['run'], agent=u['agent'], tasks=u['tasks']))), None)


# ---- ask: one open record; numbers never move once given
def _convert(asks, recs):
    """The one place that knows an older kit's ask, its units without members -> the asks changed, in the order to save them. Each unit gets its members; an answered
    one no record places moves to the open ask, not answered: saved there first, so a cut in between drops none."""
    old, back = [a for a in asks if any('members' not in u for u in a['units'])], []
    for a in old:
        for u in [u for u in a['units'] if 'members' not in u]:
            u.update(life=u.get('life') or u['at'], members=_members(u, recs, a['units']))
            placed = any(r['name'] == _low(u['run']) and (u['agent'] in [str(g['id']) for g in r['areas']] if u['agent'] else not r['areas']) for r in recs.launches) if u['kind'] == 'run' else u['members']['sessions']
            if a['status'] == 'answered' and not placed and not u.get('gone'):
                back.append(u)
        a['units'] = [u for u in a['units'] if not any(u is x for x in back)]
    o, lost = next((a for a in asks if a['status'] == 'pending'), None), []
    for u in back:
        if not any(_same(u, v) or _same(v, u) for v in [*(o['units'] if o else []), *lost]):
            lost.append({k: v for k, v in u.items() if k not in ('picked', 'pickedAt', 'shown', 'went')})
    if not lost:
        return old
    was, o = o, _add(o, lost)
    asks += [] if was else [o]
    return [o, *(a for a in old if a is not o)]


def _asks(every=None, recs=None, changed=None):
    """The asks, oldest first, each in today's form. changed: a list that gets the converted ones, which refresh saves."""
    out = [o for o in (decisions.records() if every is None else every) if isinstance(o.get('units'), list) and o.get('status') in ('pending', 'answered')]
    if any('members' not in u for o in out for u in o['units']):
        (changed if changed is not None else []).extend(_convert(out, recs or _Recs()))
    return sorted(out, key=lambda o: str(o.get('at') or ''))


def _state(a, u):
    return 'cut' if a['status'] == 'pending' else 'picked' if u.get('picked') else 'left out'


def member_of(agent='', run='', session='', task='', asks=None, runs=()):
    """[(ask, unit)] these names mean, exact, newest ask first; [] = in no ask. A unit asked about again later is named by the later ask only."""
    ids, out = stops.both_ids(task.split(',')) if task else (), []
    for a in reversed(_asks() if asks is None else asks):
        got = [(a, u) for u in a['units'] if (agent or run or runs or session or task) and _match(u, agent, runs or ({_low(run)} if run else ()), session, ids)]
        out += [(a, u) for a, u in got if not any(_same(u, v) for b, v in out if b is not a)]
    return out


def _who(u):
    """The agent name of a unit: an area's devy, so the area web-api is never read as an agent of api."""
    return f"devy-{u['agent']}" if u['kind'] == 'run' and u['agent'] else u['agent']


def _same(u, v):
    return bool(set(u['members']['runs']) & set(v['members']['runs'])) and (not v['agent'] or bool(u['agent']) and (_fits(_who(v), u['agent']) or _fits(_who(u), v['agent'])))


def _asked_as(u, asks):
    """The asked unit an open unit is, or None: in no ask, or it worked again after his answer and was cut anew."""
    a, o = next(((a, o) for a, o in member_of(_who(u), asks=asks, runs=u['members']['runs']) if u['agent'] or not o['agent']), (None, None))
    said = o and a['status'] == 'answered' and (o.get('pickedAt') or a.get('answeredAt'))
    return None if said and util.parse_at(u['life']) > util.parse_at(said) else o


def _lock():
    return locks.locked(osp.join(paths.kit_path('decisions', create=True), 'crash-ask'))


def _save(o):
    from bossy.lib import decide
    decide._save(paths.kit_path('decisions', create=True), o)


def _follow(a, o, is_open, recs, held):
    """What the records show of an asked unit since: the run it went on as, went (picked, and started or finished since), gone (not left to start).
    Only a record there now says so: a cleaned one says nothing."""
    m, was = o['members'], json.dumps(o, sort_keys=True, default=str)
    area = lambda r: not o['agent'] or not r['areas'] or o['agent'] in [str(g['id']) for g in r['areas']]
    if o['kind'] == 'run':   # a continue names its parent's resume brief: an exact key
        m['runs'] = sorted({*m['runs'], *(r['name'] for r in recs.launches if r['parent'] in {f'{paths.slug(x)}.resume.md'.lower() for x in m['runs']} and area(r))})
    rows = [b for b in recs.rows if b.get('type') not in ('coordinator', *NO_ASK_TYPES) and b.get('agent') not in m['helpers'] and (b.get('_file') or not o.get('picked')) and _match(o, b.get('agent'), {_low(b.get('run'))})]
    runs = [r for r in recs.launches if o['kind'] == 'run' and r['name'] in m['runs'] and area(r)]   # rows of a pick: real ones, its start line alone renews its work record
    own = (_low(o['agent']), f"devy-{_low(o['agent'])}")
    ended = lambda b: b.get('status') != 'left' or o['agent'] and _low(b.get('agent')) in own and wu.state(b).get('done')
    shown = runs or (rows if o['kind'] != 'run' else [b for b in rows if ended(b)])   # a step's agent that left says nothing of its area
    if o.get('picked') and not o.get('went'):
        since = util.parse_at(o.get('pickedAt') or a.get('answeredAt'))
        later = [t for x in [*rows, *runs] for k in ('at', 'joined', 'beat', 'resumedAt') if since and (t := util.parse_at(x.get(k))) and t > since]
        if later or shown and not is_open:
            o['went'] = paths.kit_stamp()
    if not is_open and (shown or _stop_of(held, o)):
        o['gone'] = True
    elif is_open:
        o.pop('gone', None)
    return json.dumps(o, sort_keys=True, default=str) != was


def _add(o, us):
    """The open ask o (None: a new one) with these units added, not saved."""
    if not o:
        at = paths.kit_stamp()
        n = 'dec-crash-' + re.sub(r'\D', '', at)[2:17]   # to the ms: a second ask in the same second never overwrites an answer
        o = {'id': n, 'kind': 'decision', 'run': '', 'agent': 'coordinator', 'item': 'crash', 'gate': 'other', 'question': 'After the crash: which unfinished tasks go on?',
             'options': [], 'blocking': True, 'status': 'pending', 'at': at, 'task': '', 'mrs': [], 'units': []}
    for i, u in enumerate(us, max([x['n'] for x in o['units']], default=0) + 1):
        o['units'].append({**u, 'n': i})
    return o


def _ask_too(o, us):
    o = _add(o, us)
    _save(o)
    return o


def refresh(hours=168, seen=None):
    """The open ask with today's units (made when a crash cut something nobody was asked about), or None. seen: a list that gets the units and records read."""
    with _lock():
        every, recs, held = decisions.records(), _Recs(), stops.stops()
        changed = []
        asks, us = _asks(every, recs, changed), units(AGE, recs)
        for a in changed:
            _save(a)
        if seen is not None:
            seen += [us, recs]
        is_of = [(u, _asked_as(u, asks)) for u in us]
        opened = {id(o) for _, o in is_of if o}
        for a in asks:
            if any([_follow(a, o, id(o) in opened, recs, held) for o in a['units']]):
                _save(a)
        o = next((a for a in asks if a['status'] == 'pending'), None)
        first = min([t.timestamp() for a in every if isinstance(a.get('units'), list) and (t := util.parse_at(a.get('at')))] + [util.now().timestamp()])
        recent = max(util.now().timestamp() - hours * 3600, first - 24 * 3600)   # param-ok: what was cut a day before the install's first ask is left to start -List
        new = [u for u, was in is_of if not was and (t := util.parse_at(u['at'])) and t.timestamp() > recent]
        if new:
            o = _ask_too(o, new)
        if o and not _open(o):
            o.update(status='withdrawn', withdrawnWhy='nothing of it is left to start')
            _save(o)
            return None
        return o


def kept():
    """The files no cleanup removes by age: launch records and board rows of units not answered or picked and not started, rows of open helpers, and each ask with a unit still open."""
    recs = _Recs()
    asks = _asks(recs=recs)
    out = {b['_file'] for b in _open_helpers(recs, asks, True) if b.get('_file')}
    for a in asks:
        live = [u for u in a['units'] if not (u.get('gone') or u.get('went'))]
        out |= {osp.join(paths.kit_path('decisions'), f"{a['id']}.json")} if live else set()
        for u in (u for u in live if _state(a, u) != 'left out'):
            out |= {b['_file'] for b in recs.rows if b.get('_file') and _match(u, b.get('agent'), {_low(b.get('run'))})} | {r['_file'] for r in recs.launches if u['kind'] == 'run' and r['name'] in u['members']['runs']}
    return {osp.normcase(osp.abspath(x)) for x in out}


def _open(o):
    return [u for u in o['units'] if not u.get('gone')]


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


def _by(state):
    """[(ask, units)] of the answered asks in this state, not started or finished since (refresh keeps that)."""
    return [(a, got) for a in _asks() if a['status'] == 'answered' and (got := [u for u in a['units'] if _state(a, u) == state and not (u.get('gone') or u.get('went'))])]


def again(runs):
    """The commands that print the picks of these runs again: never start -Run, which takes the areas he left out too."""
    low = {_low(r) for r in runs}
    return ' and '.join(f"bossy.py start -Ask {a['id']}" for a in _asks() if any(u.get('picked') and _match(u, runs=low) for u in a['units']))


def lines(hours=168):
    """The session start's and start -List's lines: the open ask, and picks that never started."""
    o, out = refresh(hours), []
    if o:
        us = _open(o)
        out.append(f"CRASH: {len(us)} unfinished task(s), start NONE before the owner's answer: bossy.py start -Ask {o['id']} prints the one ask to put to him "
                   f"({'; '.join(map(_name, us[:4]))}{f'; +{len(us) - 4}' if len(us) > 4 else ''})")
    for a, got in _by('picked'):
        out.append(f"CRASH: the owner picked {len(got)} task(s) that never started ({'; '.join(map(_name, got[:4]))}): bossy.py start -Ask {a['id']}")
    return out + _helper_lines()


def _open_helpers(recs, asks, every=False):
    """The rows of helpers with open work that no area starts again, their run's launch record being gone."""
    held = stops.stops()
    said = [u for a in asks if a['status'] == 'answered' for u in a['units']]
    for b in _dead_rows(recs.rows, set() if every else {r['name'] for r in recs.launches if not r.get('completed')}):
        n, run = b.get('agent'), b.get('run') or ''
        if any(n in u['members']['helpers'] and _low(run) in u['members']['runs'] for u in said) and not _stop_of(held, {'run': run, 'agent': n, 'tasks': util.item_tasks(b.get('items'))}):
            yield b


def _helper_lines():
    """Each open helper named, with the command that starts it alone on the owner's word."""
    recs = _Recs()
    return [f"CRASH: not started by your answer: {b['agent']} ({b['run']}), open work {', '.join(util.item_tasks(b.get('items'))) or b.get('subject') or b.get('type')}; start it: bossy.py start -Run {b['run']} -Agent {b['agent']}"
            for b in _open_helpers(recs, _asks(recs=recs))]


def left_lines():
    """start -List's lines of what the owner did not pick and no run line names."""
    named = {r['name'] for r in _Recs().launches if not r.get('completed')}
    return [f"not picked after the crash: {_name(u)}: bossy.py start -Run {u['run'] or u['agent']}" for _, us in _by('left out') for u in us if u['kind'] != 'run' or not named & set(u['members']['runs'])]


# ---- hold: nothing in the ask starts by another way
def unanswered(run='', task=''):
    """A line when the open ask holds this run, task, or (neither named) anything; '' = free to start."""
    o = next((a for a in _asks() if a['status'] == 'pending'), None)
    hit = [u for u in _open(o) if _match(u, runs={_low(run)} if run else (), ids=stops.both_ids([task]) if task else ())] if o else []
    if o and task and not hit:   # a task only a row names: its agent's unit
        hit = [w for w in whose(run=run, task=task) if w['state'] == 'cut']
    return f"NOT STARTED: the owner has not answered the crash ask {o['id']} yet ({'; '.join(map(_name, hit[:4]))}): bossy.py start -Ask {o['id']}, then -Pick {','.join(str(u['n']) for u in hit)} on his word" if hit else ''


def unseen(run='', task=''):
    """A line when work of this run, task, or (neither named) any lost its session and is not in the ask yet; '' = none."""
    now = _Now()
    found = whose(run=run, task=task, now=now) if run or task else [w for b in now.rows if b.get('status') != 'left' for w in now.of_agent(b.get('agent'), {_low(b.get('run'))})]
    return next((f'NOT STARTED: {_why(w)}' for w in found if w['state'] == 'unseen'), '')


# ---- whose: names -> the exact units of work and their state; held, the gate and so every start line read only this
WAITS = ('cut', 'left out', 'unseen', 'not asked')


class _Now(_Recs):
    """What crash asks, board, work records and launch records say at this moment."""
    def __init__(self, us=None, recs=None):
        from bossy.lib import launch
        self.__dict__.update(vars(recs or _Recs()))
        asks = _asks(recs=self)
        us = units(AGE, self) if us is None else us
        self.asked = [{**u, 'state': _state(a, u), 'ask': a['id']} for a in asks for u in a['units'] if not u.get('gone')]
        self.units = [u for i, u in enumerate(self.asked) if not any(_same(u, v) for v in self.asked[i + 1:] if v['ask'] != u['ask'])] \
            + [{**u, 'state': 'not asked'} for u in us if not _asked_as(u, asks)]   # after a refresh: cut long before the first ask (start -List has it), or the owner just lifted its stop
        self.lost = []
        self.recs = work.open_units(skip_lost=True, lost=self.lost)
        self.stopped = launch.stopped_runs(hours=AGE)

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

    def of_agent(self, agent, names):
        """The units of one agent in one run (names: that run's)."""
        row = next((b for b in reversed(self.rows) if b.get('agent') == agent and _low(b.get('run')) in names), {})
        me = {'agent': agent, 'run': row.get('run') or min(names, default='')}
        if row and row.get('status') != 'left' and not self.dead(row):
            return [{**me, 'state': 'living'}]
        if hit := [u for u in self.units if _match(u, agent, names)] or [u for u in self.units if u['kind'] == 'run' and u['agent'] and _match(u, runs=names)]:   # nobody the ask knows: the whole run
            return [u for u in hit if u['kind'] == 'run' and _low(u['agent']) == _low(agent)] or hit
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
            if hit := [u for u in self.units if _match(u, last.get('name'), {run})]:
                return hit
            seen = row.get('crashed') or row.get('handoffBrief')   # else its agent may still be at it, or was cut a moment ago
            return [{'agent': last.get('name') or '', 'run': run, 'state': 'ended' if seen else 'unseen', 'unit': rec['unit']}]
        b = next((b for b in reversed(self.rows) if path and b.get('type') not in ('coordinator', *NO_ASK_TYPES) and any(log.claim_holds(w, path) for w in b.get('worktrees') or [])), None)
        return self.of_agent(b.get('agent'), {_low(b.get('run'))}) if b else None

    def of_task(self, task):
        """Every unit on a task; one cut before the task went to somebody new of its own type is out of it (a reviewer or tester takes nothing over). Several with commas: one of them waits, all wait."""
        ids, me = stops.both_ids(task.split(',')), lambda b: (b.get('agent'), _low(b.get('run')))
        proc_of = lambda b: (b.get('holderPid'), b.get('holderStart')) if b.get('holderPid') else None
        base = lambda b: str(b.get('unit') or '').split('#')[0]
        rows = [b for b in self.rows if _on(b.get('items'), ids)]
        going = [(r, g) for r in self.launches for g in r['areas'] if _on(g.get('items'), ids) and self.run_state({r['name']}) == 'living']
        first = {}   # agent -> when it came to the task, and in which process: a second join is nobody new
        for t, b in sorted(((t, b) for b in rows if (t := util.parse_at(b.get('joined')))), key=lambda x: x[0]):
            first.setdefault(me(b), (t, proc_of(b)))
        came = [(first[me(b)][0], b, b.get('type'), first[me(b)][1]) for b in rows if me(b) in first] + [(util.parse_at(r.get('at')), {'agent': g['id'], 'run': r['name']}, 'devy', proc_of(r)) for r, g in going]
        own = lambda u: [b for b in self.rows if _match(u, b.get('agent'), {_low(b.get('run'))})]
        picks = {u['key']: (u, {base(b) for b in own(u)} - {''}) for u in self.asked if u['state'] == 'picked' and _match(u, ids=ids)}
        goes_on = lambda b, but: any(k != but and (_match(u, b.get('agent')) or base(b) in recs) for k, (u, recs) in picks.items())   # he picked one of two cut on it: that one's return hands over nothing

        def given_on(u):
            row = next(reversed(own(u)), {}) if u.get('members') else next((b for b in reversed(self.rows) if me(b) == (u['agent'], _low(u['run']))), {})
            at = util.parse_at(row.get('beat') or u.get('at'))   # its last sign of life: the mark comes later
            return bool(at) and any(t and t > at and typ == (row.get('type') or 'devy') and not (p and p == proc_of(row)) and not goes_on(b, u.get('key')) for t, b, typ, p in came)   # one of the same process was cut with it
        found = {u['key']: u for u in self.units if _match(u, ids=ids)}
        for b in {me(b): b for b in rows}.values():
            ws = self.of_agent(b.get('agent'), {_low(b.get('run'))})
            on = [w for w in ws if w.get('members') and _match(w, ids=ids)]
            for w in ws:
                if not w.get('members') or w in on or not on:   # a task only the row names: all its agent's units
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
                                                        | {_low(u['run']) for u in now.units if _match(u, agent) and (u['agent'] or u['kind'] != 'run')} or {r['name'] for r in now.launches if any(_fits(agent, g['id']) for g in r['areas'])})]
        return [w for r in runs for w in now.of_agent(agent, r)]
    if run:
        if hit := [u for u in now.units if _match(u, runs=names)]:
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
        seen = []
        o = refresh(seen=seen)
        once.crash_now = o, _Now(*seen)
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


def take(run='', task=''):
    """The owner's later word -> the units it starts: what he had left out, picked now, and picks that never started. A task of a run without areas means
    the agents on it: each becomes a unit of its own, the rest of the run stays as it was."""
    out, ids = [], stops.both_ids([task]) if task else ()
    with _lock():
        for a in (a for a in _asks() if a['status'] == 'answered'):
            hit = [u for u in a['units'] if not (u.get('gone') or u.get('went')) and _match(u, runs={_low(run)} if run else (), ids=ids)]
            for u in list(hit):
                own = [n for n, ts in u['members']['agents'].items() if set(ts) & set(ids)]
                if ids and u['kind'] == 'run' and not u['agent'] and not u.get('picked') and own:
                    hit.remove(u)
                    for n in own:
                        ts = u['members']['agents'].pop(n)
                        u.setdefault('out', []).append(_low(n))
                        hit.append({**u, 'kind': 'agent', 'agent': n, 'tasks': ts, 'what': ', '.join(t for t in ts), 'key': f"{u['run']}|{n}|{u['at']}", 'n': max(x['n'] for x in a['units']) + 1,
                                    'members': {**u['members'], 'agents': {n: ts}, 'tasks': ts}})
                        hit[-1].pop('out')
                        a['units'].append(hit[-1])
                    u['members']['tasks'] = sorted({t for ts in u['members']['agents'].values() for t in ts})
            for u in (u for u in hit if not u.get('picked')):
                u.update(picked=True, pickedAt=paths.kit_stamp())
            if hit:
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
                u['pickedAt'] = paths.kit_stamp() if u['picked'] else ''
            later, o['units'] = [u for u in us if not u.get('shown')], [u for u in o['units'] if u.get('shown')]
            if later:   # not shown to him: the next ask's, as stored; saved first, so a cut in between drops none
                _ask_too(None, later)
            o.update(status='answered', answer=word or pick, by='owner', source='askuser', answeredAt=paths.kit_stamp())
            _save(o)
        elif pick:
            print(f"{ask} is answered already ({o.get('answer')}); what he did not pick: bossy.py start -Run <run> | -Task <id> on his word. Without -Pick it prints the picked ones again")
            return 1
    rc = start_units([u for a, us in _by('picked') if a['id'] == ask for u in us], wait, max_seconds)
    util.emit(_helper_lines())
    if n := refresh():
        print(f"{len(_open(n))} more found since he was asked: bossy.py start -Ask {n['id']}")
    return rc


def launched(u, recs=None):
    """The launch record's run name a picked area or run starts from, '' when it was cleaned or closed: its agents start one by one."""
    return next((str(r.get('run') or u['run']) for r in reversed((recs or _Recs()).launches) if not r.get('completed') and r['name'] == _low(u['run'])), '') if u['kind'] == 'run' else ''


def start_units(us, wait=0, max_seconds=150, quiet=False):
    """One line per picked unit or run; never a deploy."""
    from bossy.lib import orphans, start
    if not us and quiet:
        return 0
    if not us:
        print('nothing to start; the rest stays listed: bossy.py start -List')
        return 0
    recs, picks = _Recs(), {}
    rows = {(b.get('agent'), _low(b.get('run'))): b for b in recs.rows}
    for u in us:
        if run := launched(u, recs):
            picks.setdefault(run, []).extend([u['agent']] if u['agent'] else [])
            continue
        typ = lambda n: (rows.get((n, _low(u['run']))) or {}).get('type') or n.partition('-')[0]
        over = lambda n: (r := rows.get((n, _low(u['run']))) or {'agent': n, 'run': u['run']}) and (wu.state(r).get('done') or r.get('finished') or r.get('takenOverBy') or r.get('status') == 'left' and not r.get('crashed') and not wu.state(r))   # or it left by itself, nothing open
        names = [n for n in u['members']['agents'] if u['kind'] != 'run' or typ(n) not in NO_ASK_TYPES and not over(n)] or [_who(u)]   # a helper's step: its area's agent starts it again
        if names == ['']:
            print(f"NOT STARTED {u['run']}: no launch record and no agent of it is left to go on from: start it as new work")
            continue
        for name in names:
            b = rows.get((name, _low(u['run']))) or {'agent': name, 'run': u['run'], 'type': name.partition('-')[0], 'status': 'left'}   # its row was cleaned: the ask knows it
            st = wu.state(b)
            if u['kind'] != 'handoff':
                util.emit(start._agent_lines([b], [], u['what']))
                continue
            un = '' if st.get('done') else st.get('unit')
            try:
                go = wu.prompt(un) if un else ''
            except (work.Held, work.Lost) as e:   # as start._agent_lines: the others still start
                print(f"NOT STARTED {name}: {e}")
                continue
            print(orphans.format_agent(b.get('type') or 'devy', f"go on with {u['run'] or name}", go or f"Continue from {b.get('handoffBrief') or u.get('brief')}: board join -Agent {name} -Run '{u['run']}' -Resume; never redo a finished step." + start.no_deploy(b)))
    return start.start_runs(picks=picks, wait=wait, hours=AGE, max_seconds=max_seconds) if picks else 0
