"""crash_gate: may this work start: whose it is (agent, run, place or task -> the members of the crash asks) and the one yes or "ask first" of every line that
tells someone to start, resume or relaunch work. Reads the asks crash.py keeps, changes none but by its refresh.
Usage: from bossy.lib import crash_gate: ask_first, gate_flags (every start line); held, unanswered, unseen, whose, launched (start.py).
Exit codes: library.
Sections: L15-177 whose · L180-193 hold · L196-289 gate"""
import datetime, json, re, types
import os.path as osp

from _kit import jsonio, log, stops, work
from bossy.lib import crash, util

NO_RUN = '-'   # as run: this agent's row that has no run, not every run it has


# ---- whose: names -> the exact members and their state; held, the gate and so every start line read only this
WAITS = ('pending', 'left out', 'unseen')


class _Now:
    """What crash asks, board, work records and launch records say at this moment."""
    def __init__(self, asks=None, recs=None):
        self.recs = recs or crash._Recs()
        self.rows, self.lost = self.recs.rows, []
        self.asks = crash._asks() if asks is None else asks
        self.units = work.open_units(skip_lost=True, lost=self.lost)
        shown = [u for a in self.asks if a['status'] == 'pending' for u in crash.options(a, self.asks, self.recs)]
        area_ids = {}   # run -> the tasks its areas hold: no helper holds one of them
        for u in (u for a in self.asks for u in a['units'] if u['kind'] == 'run' and u['agent']):
            for r in u['runs']:
                area_ids.setdefault(r, set()).update(u['tasks'], *(m['tasks'] for m in u['members']))
        self.all = [{'agent': m['name'], 'area': u['agent'] if u['kind'] == 'run' else '', 'run': m['run'], 'runs': crash._runs(u), 'state': 'left out' if crash._dropped(m) else m['state'], 'ask': a['id'], 'n': u['n'], 'kind': u['kind'], 'at': m['cut'], 'type': m['type'],
                     'option': any(u is x for x in shown), 'helper': bool(u.get('helper')), 'waits': crash._waits(u, self.asks, self.recs), 'since': m['at'],
                     'ids': (set(m['tasks']) | set(u['tasks'])) - (set().union(*(area_ids.get(r, set()) for r in u['runs'])) if u.get('helper') else set())} for a in reversed(self.asks) for u in a['units'] for m in u['members']]

    def run_state(self, names):
        """A launched run's own state, '' when no launch record names it."""
        from bossy.lib import launch
        if s := next((s for s in self.recs.stopped if crash._low(s['run']) in names), None):
            recs = [r for f in (s.get('selfFile'), s.get('file')) if f and (r := jsonio.read_json(f))]
            return 'unseen' if not (s.get('paused') or launch.failed(s)) and not any(r.get('crashed') for r in recs) and any(util.holder_alive(r) is False for r in recs) else 'ended'
        hit = [r for r in self.recs.launches if r['name'] in names]
        return '' if not hit else 'living' if any(not r.get('completed') and util.holder_alive(r) is not False for r in hit) else 'ended'

    def of_run(self, names):
        """The members of a run; a helper only when nobody else is there."""
        hit = [w for w in self.all if w['runs'] & names]
        return [w for w in hit if not w['helper']] or hit

    def of_agent(self, agent, names):
        """The members one agent name means in one run (names: that run's): the exact name, and the area of that id."""
        row, low = self.recs.row(agent, names), crash._low(agent)
        me = {'agent': agent, 'run': row.get('run') or min(names, default='')}
        if self.recs.living(row):
            return [{**me, 'state': 'living'}]
        hit = [w for w in self.all if w['runs'] & names and low and low in (crash._low(w['agent']), crash._low(w['area']))]
        gone = bool(row) and row.get('status') != 'left'   # its session died and no look has marked it
        if hit and not (gone and all(crash._ts(row.get('joined'), row.get('resumedAt'), row.get('beat')) > crash._ts(w['since']) for w in hit)):
            return hit
        if not hit and (hit := [w for w in self.of_run(names) if w['kind'] == 'run']):   # nobody the ask knows: the whole run
            return hit
        rec = next((r for r in self.units if (r.get('last') or {}).get('name') == agent and crash._low(r.get('run')) in names), None)
        if gone:
            return [{**me, 'state': 'unseen', 'unit': (rec or {}).get('unit')}]
        st = 'ended' if row or rec else self.run_state(names)
        return [{**me, 'state': st}] if st else []

    def _seat(self, rec):
        """The last seat of one open unit: the ask's members on it (hit), else what its board row says."""
        last = rec.get('last') or {}
        row = next((b for b in self.rows if b.get('session') == last.get('agent')), {})
        run = crash._low(row.get('run') or rec.get('run'))
        hit = [w for w in self.all if run in w['runs'] and crash._low(w['agent']) == crash._low(last.get('name'))]
        marked = any(row.get(k) for k in ('crashed', 'handoffBrief', 'paused', 'stopped'))
        clean = row.get('status') == 'left' and not (row.get('leftBy') or row.get('takenOverBy'))   # by itself: no audit, no takeover closed it
        tx = str(row.get('transcript') or '')
        wrote = datetime.datetime.fromtimestamp(osp.getmtime(tx), datetime.timezone.utc) if osp.isfile(tx) else crash.clock.MIN   # a sign of life its beat may lag far behind
        state = 'ended' if marked or clean else 'unseen'   # else its agent may still be at it, or was cut a moment ago
        return {'hit': hit, 'say': hit or [{'agent': last.get('name') or '', 'run': run, 'state': state, 'unit': rec['unit']}], 'state': state, 'left': clean and not marked and not hit,
                'alive': bool(row.get('holderStart')) and row.get('status') != 'left' and util.holder_alive(row) is True, 'joined': crash._ts(row.get('joined')),   # no start: a reused pid
                'life': max(crash._ts(row.get('joined'), row.get('resumedAt'), row.get('beat')), wrote) if util.parse_at(row.get('joined')) else None,'place': rec.get('place') or {}, 'session': last.get('agent')}

    def at_place(self, path, branch):
        """Whose worktree or branch this is, None when nothing says so. Of several open units there: a member the ask holds, then a seat neither left nor marked
        (unless a living seat at this very path joined after its last sign of life), then another row claiming the path that waits, then the first."""
        full = lambda p: osp.normcase(osp.abspath(p)) if p else '-'
        place = lambda r: r.get('place') or {}
        recs = {r['unit']: r for hit in (lambda r: path and full(place(r).get('worktree')) == full(path), lambda r: branch and place(r).get('branch') == branch,
                                         lambda r: branch and any(x.get('part') == 'worktree removed' and x.get('result') == branch for x in r.get('parts') or [])) for r in self.units if hit(r)}
        if recs:
            seats = [self._seat(r) for r in recs.values()]
            if held := next((s['hit'] for s in seats if any(w['state'] in ('pending', 'left out') for w in s['hit'])), None):
                return held
            here = lambda p: full(p['worktree']) == full(path) if p.get('worktree') else bool(branch) and p.get('branch') == branch   # not another repo's branch of that name
            live = [s for s in seats if s['alive'] and here(s['place'])] if path and len(seats) > 1 else []   # one unit only: its own living seat stays unseen
            after = lambda s: any(s is x or s['life'] and s['life'] < x['joined'] for x in live)
            if cut := next((s for s in seats if not s['hit'] and s['state'] == 'unseen' and not after(s)), None):
                return cut['say']
            for r in self.rows if path else []:   # a successor whose unit could not take the place: only its row names it
                if r.get('session') not in {s['session'] for s in seats} and r.get('type') not in ('coordinator', *crash.NO_ASK_TYPES) and any(log.claim_holds(w, path) for w in r.get('worktrees') or []):
                    ws = self.of_agent(r.get('agent'), {crash._low(r.get('run'))})
                    if any(w['state'] in WAITS for w in ws):
                        return ws
            if self.lost and (live or any(s['left'] for s in seats)):   # a record that cannot be read may be a cut one's at this place
                return [{'agent': '', 'run': '', 'state': 'unseen', 'unit': self.lost[0]}]
            return [{**max(live, key=lambda s: s['joined'])['say'][0], 'state': 'living'}] if live else seats[0]['say']
        b = next((b for b in reversed(self.rows) if path and b.get('type') not in ('coordinator', *crash.NO_ASK_TYPES) and any(log.claim_holds(w, path) for w in b.get('worktrees') or [])), None)
        return self.of_agent(b.get('agent'), {crash._low(b.get('run'))}) if b else None

    def of_task(self, task):
        """Every member on a task; one cut before the task went to somebody new of its own type is out of it (a reviewer or tester takes nothing over). Several with commas: one of them waits, all wait."""
        ids, me = stops.both_ids(task.split(',')), lambda b: (b.get('agent'), crash._low(b.get('run')))
        proc_of = lambda b: (b.get('holderPid'), b.get('holderStart')) if b.get('holderPid') else None
        base = lambda b: str(b.get('unit') or '').split('#')[0]
        rows = [b for b in self.rows if ids & crash._ids(str(b.get('items') or ''))]
        going = [(r, g) for r in self.recs.launches for g in r['areas'] if ids & crash._ids(str(g.get('items') or '')) and self.run_state({r['name']}) == 'living']
        first = {}   # agent -> when it came to the task, and in which process: a second join is nobody new
        for t, b in sorted(((t, b) for b in rows if (t := util.parse_at(b.get('joined')))), key=lambda x: x[0]):
            first.setdefault(me(b), (t, proc_of(b)))
        came = [(first[me(b)][0], b, b.get('type'), first[me(b)][1]) for b in rows if me(b) in first] + [(util.parse_at(r.get('at')), {'agent': g['id'], 'run': r['name']}, 'devy', proc_of(r)) for r, g in going]
        hits = [w for w in self.all if w['ids'] & ids]
        picks = [(w, base(self.recs.row(w['agent'], w['runs']))) for w in hits if w['state'] in ('picked', 'started')]
        goes_on = lambda b, but: any(w is not but and (crash._low(b.get('agent')) in (crash._low(w['agent']), crash._low(w['area'])) or x and base(b) == x) for w, x in picks)   # he picked one of two cut on it: that one's return hands over nothing

        def given_on(w):
            row = self.recs.row(w['agent'], w.get('runs') or {crash._low(w['run'])})
            at = util.parse_at(row.get('beat') or w.get('at'))   # its last sign of life: the mark comes later
            return bool(at) and any(t and t > at and typ == (row.get('type') or w.get('type') or 'devy') and not (p and p == proc_of(row)) and not goes_on(b, w) for t, b, typ, p in came)   # one of the same process was cut with it
        for b in {me(b): b for b in rows}.values():
            ws = self.of_agent(b.get('agent'), {crash._low(b.get('run'))})
            if not any(w in hits for w in ws):   # a task only the row names: all its agent's work
                hits += [w for w in ws if w.get('ask') or not ws[0].get('ask')]
        return [w for w in hits if w['state'] not in WAITS or not given_on(w)] + [{'agent': g['id'], 'run': r['name'], 'state': 'living'} for r, g in going]


def whose(agent='', run='', path='', branch='', task='', now=None):
    """[{agent, run, state}]: everybody these names mean, [] when nobody can tell. A place says it best, then agent and run, then the task; an agent id without its run
    means each run that has it. state: a member's (pending, picked, left out, started, ended), living, or unseen (its session ended, no look has marked it: crash.refresh() first,
    as the gate does). now: a state already loaded."""
    now = now or _Now()
    if (path or branch) and (hit := now.at_place(path, branch)) is not None:
        return hit
    got = _named(now, agent, run, task)
    return got or ([{'agent': '', 'run': '', 'state': 'unseen', 'unit': now.lost[0]}] if (path or branch) and now.lost else [])   # nobody knows the place, and one record cannot be read: it may be that one's


def _named(now, agent, run, task):
    names, low = {''} if run == NO_RUN else now.recs.names(run) if run else set(), crash._low(agent)
    of_area = lambda area: bool(area) and crash._low(area) in (low, low.partition('-')[2])   # only which runs to look in
    if agent:
        runs = [names] if run else [{r} for r in sorted({r for a, r in now.recs.newest if a == low} | {crash._low(r.get('run')) for r in now.units if crash._low((r.get('last') or {}).get('name')) == low}
                                                        | {crash._low(w['run']) for w in now.all if low == crash._low(w['agent']) or of_area(w['area'])} or {r['name'] for r in now.recs.launches if any(of_area(g['id']) for g in r['areas'])})]
        return [w for r in runs for w in now.of_agent(agent, r)]
    if run:
        if hit := now.of_run(names):
            return hit
        if st := now.run_state(names):
            return [{'agent': '', 'run': run, 'state': st}]
        return [w for a in sorted({str(b.get('agent')) for b in now.rows if crash._low(b.get('run')) in names}) for w in now.of_agent(a, names)]
    return now.of_task(task) if task else []


def _why(w):
    who = ' '.join(x for x in (w['run'], w['agent']) if x)
    if w['state'] == 'unseen':
        return f"{'its unit ' + w['unit'] if w.get('unit') else who} is open and not seen as cut yet: nothing starts it; a sweep asks the owner once it is"
    asked = w['state'] == 'pending' and w['option']
    return f"cut by the crash, {'the owner has not answered yet' if asked else 'not picked by the owner' if w['state'] == 'left out' else 'the owner has not said that it goes on'} ({who}): only his word starts it (bossy.py start -Ask {w['ask']}{'' if asked else ' -Pick ' + str(w['n'])})"


def held(agent='', run='', task='', now=None):
    """Why this agent's, run's or task's cut work does not start: not answered yet, or not picked; '' = none."""
    return next((_why(w) for w in whose(agent, run, task=task, now=now) if w['state'] in ('pending', 'left out')), '')


def launched(w):
    """Does its run's Workflow call start this row of whose: an area's with a launch record, a helper's while its areas are open."""
    return bool(w.get('waits') or w.get('ask') and crash._record({**w, 'agent': w['area']}, crash._Recs()))


# ---- hold: nothing in the ask starts by another way
def unanswered(run='', task='', agent=''):
    """A line when the question holds this run, task, or (neither named) anything; '' = free to start."""
    now = _Now()
    hit = [w for w in (whose(agent, run, task=task, now=now) if run or task else now.all) if w['state'] == 'pending' and w['option']]
    ns = ','.join(str(n) for n in sorted({w['n'] for w in hit}))
    return f"NOT STARTED: the owner has not answered the crash ask {hit[0]['ask']} yet ({'; '.join(dict.fromkeys(' '.join(x for x in (w['run'], w['area'] or w['agent']) if x) for w in hit))}): bossy.py start -Ask {hit[0]['ask']}, then -Pick {ns} on his word" if hit else ''


def unseen(run='', task='', agent=''):
    """A line when work of this run, task, or (neither named) any lost its session and is not in the ask yet; '' = none."""
    now = _Now()
    ws = whose(agent, run, task=task, now=now) if run or task else [w for b in now.rows if b.get('status') != 'left' for w in now.of_agent(b.get('agent'), {crash._low(b.get('run'))})]
    return next((f'NOT STARTED: {_why(w)}' for w in ws if w['state'] == 'unseen'), '')


# ---- gate: the one yes or "ask first" of every line that tells someone to start, resume or relaunch work (test_start walks them all)
START = re.compile(r'\b(?i:start|launch|run|one|then) /(?:buildy|testy)\b|\bONE wave\b|\b(?:Agent|Workflow)\(|(?i:\b(?:(?:re)?spawn|relaunch|resume (?:it|its|the)|mode resume|redo)\b)')


def look(once):
    """The ask and the state after a crash.refresh, loaded once per `once` (any object of the caller's pass: a load reads every board row)."""
    if not hasattr(once, 'crash_now'):
        seen = []
        o = crash.refresh(seen=seen)
        once.crash_now = o, _Now(*seen)   # seen: the asks and records it read
    return once.crash_now


def ask_first(agent='', run='', path='', branch='', task='', once=None):
    """'' = this work may start, else what to print instead of its start line: a unit the names mean waits (WAITS), or nobody can tell whose
    work it is while a crash ask is open. A handoff its agent wrote needs no answer while its session lives. once: see look; many questions, one load."""
    try:
        o, now = look(types.SimpleNamespace() if once is None else once)
        found = whose(*(str(x or '') for x in (agent, run, path, branch, task)), now=now)
        if w := next((w for w in found if w['state'] in WAITS), None):
            return _why(w)
        return f"the owner has not answered the crash ask yet: nothing starts before (bossy.py start -Ask {o['id']})" if o and not found else ''
    except Exception as e:   # noqa: BLE001 (a gate that cannot answer never says yes)
        return f'crash gate failed ({type(e).__name__}: {e}): start nothing, look at bossy.py start -List'


def join_waits(who):
    """Why a board join or claim must wait: one of these rows may go on with cut work that the owner has not said yes to; '' = go on. Free is only what is
    provably another's. A worktree alone holds nobody: it goes on to others. After board.set_crashed: one still unseen has a transcript that moves, so it runs."""
    now = look(types.SimpleNamespace())[1]
    ws = [w for b in who for w in _goes_on(b, now)]
    return next((_why(w) for w in ws if w['state'] in ('pending', 'left out') and not _brought(w, now)), '')


def _tasks(ids):
    return {t for t in ids if len(t) >= 5}   # param-ok: a check code (F2) is no task, as util.item_tasks has it


def _goes_on(b, now):
    """The cut work the agent of row b may take up: what its own name says, else its area id; else all in its run that is not provably another's: another type's, another area's
    of the run, or with no area and no task in common where both name one. A reviewer takes up only its own."""
    low, area, typ, run = crash._low(b.get('agent')), crash._low(b.get('area')), b.get('type'), b.get('run') or ''
    ws = [w for w in whose(b.get('agent') or '', run or NO_RUN, now=now) if w.get('ask') or w['state'] in ('living', 'unseen')]
    for k in ('agent', 'area'):   # an agent and another one's area may share an id: the name says it
        if own := [w for w in ws if low and crash._low(w.get(k)) == low]:
            return own
    if not run or typ in crash.NO_ASK_TYPES or b.get('handoffBrief'):   # a handoff is its writer's work only
        return []
    names, ids = now.recs.names(run), _tasks(crash._ids(str(b.get('items') or '')))
    cut = [w for w in now.all if w['runs'] & names]
    of_run = lambda r: names & {r['name'], crash._low((r.get('args') if isinstance(r.get('args'), dict) else {}).get('run'))}   # a relaunch has another name
    areas = {crash._low(w['area']) for w in cut} | {crash._low(g['id']) for r in now.recs.launches if of_run(r) for g in r['areas']}
    mine = next((x for x in (area, low, low.partition('-')[2]) if x and x in areas), '')

    def may(w):
        if w['kind'] == 'run' and not w['area']:
            return True
        if w['type'] and typ and w['type'] != typ:
            return False
        if w['area'] and mine:
            return crash._low(w['area']) == mine
        at = '' if w['area'] else crash._low(now.recs.row(w['agent'], w['runs']).get('area'))   # a run's area id is no kit area
        both = [x & y for x, y in ((ids, _tasks(w['ids'])), ({area} - {''}, {at} - {''})) if x and y]
        return any(both) or not both
    return [w for w in cut if may(w)]


def _brought(w, now):
    """A helper that a relaunch made after its cut, and still alive, brings back."""
    runs = w['runs'].union(*(x['runs'] for x in now.all if x['runs'] & w['runs']))
    return w['helper'] and any(r['name'] in runs and not (r.get('completed') or r.get('crashed')) and util.holder_alive(r) is not False and crash._ts(r.get('at')) > crash._ts(w['at']) for r in now.recs.launches)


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
