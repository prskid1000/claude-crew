"""crash: after a crash or power cut with no stop word the owner is asked ONCE which unfinished tasks go on; only what he picks starts.
Usage: bossy.py start -Ask <id> (the questions) | -Ask <id> -Pick all|none|1,3 (his answer) | -Ask <id> -Drop 2 (never again). Used by the session start, start.py, orphans.py, supervise.py.
Exit codes: 0 ok · 1 no such ask, not answered so, or OFFLINE · 2 usage.

An ask file holds units (an area of a run, a run without areas, an agent); a unit holds members {name, type, run, tasks, state, at, why, cut, noticed, ..}: one per agent.
A member's state moves by an event only (_event, _again, answer, take): a cleaned record changes none. What is asked, printed and kept is derived from it; whether a piece of work may start: crash_gate.py.
Sections: L25-100 records · L103-186 found · L189-380 ask · L383-546 derived · L549-702 answer"""
import functools, json, re
import os.path as osp

from _kit import clock, decisions, jsonio, locks, paths, stops, work
from bossy.lib import units as wu, util

AGE = 24 * 400   # hours: neither the question nor his no ends with start's window
ASK_HOURS = 30   # param-ok: the owner's rule: older work is listed, not asked; the newest crash is asked however late he looks
NO_ASK_TYPES = ('revy', 'steppy')   # a helper's step: its parent starts it again; one with an open checkpoint counts
OPEN = ('pending', 'picked')
WAITING = ('pending', 'listed')   # of an ask: pending = a question for him; listed = its open work is only in start -List, there is nothing to choose
QUESTION = 'After the crash: which unfinished tasks go on?'

_low = lambda x: str(x or '').lower()
_leaf = lambda p: osp.basename(str(p or '').rstrip('\\/'))


# ---- records: what is on disk now
def _ts(*xs):
    """The latest of these stamps; clock.MIN when none is one."""
    return max([t for x in xs if x and (t := util.parse_at(x))], default=clock.MIN)


class _Recs:
    """The board rows (oldest beat first), launch records, open handoffs and stops of this moment."""
    def __init__(self):
        from bossy.lib import board, launch
        self.rows = sorted(wu.rows(util.read_json_files(paths.kit_path('board'))), key=lambda b: str(b.get('beat') or ''))
        self.launches = [{**r, 'name': _low(r.get('run') or launch.launch_run_name(r.get('args')) or launch.launch_run_name(launch._file_args(r))), 'parent': launch.parent_key(r.get('args')), 'ids': {_low(x) for x in (r.get('runId'), _leaf(r.get('wfDir'))) if x},
                          'areas': [g for g in (r.get('args') if isinstance(r.get('args'), dict) else {}).get('agents') or [] if isinstance(g, dict) and g.get('id')]}
                         for r in util.read_json_files(paths.kit_path('launches')) if r.get('script')]
        self.held, self.stopped = stops.stops(), launch.stopped_runs(hours=AGE)
        self.handed = {b.get('session') for b in board.handoffs(AGE) or []} if any(b.get('handoffBrief') for b in self.rows) else set()
        self.newest = {}   # (name, run) -> its row that joined last: the only evidence of that agent
        for b in sorted(self.rows, key=lambda b: str(b.get('joined') or '')):
            self.newest[_low(b.get('agent')), _low(b.get('run'))] = b

    def dead(self, row):
        """Its session process is gone; one set to work again lives on its moving transcript until its first beat names the new process."""
        from bossy.lib import board
        return util.holder_alive(row) is False and not (_ts(row.get('resumedAt')) > _ts(row.get('beat')) and board._tx_moved(row, self.rows))

    def living(self, b):
        return bool(b) and b.get('status') != 'left' and not self.dead(b)

    def row(self, name, runs):
        """The newest row of this agent in these runs, {} = none."""
        return max((b for r in runs if (b := self.newest.get((_low(name), r)))), key=lambda b: str(b.get('joined') or ''), default={})

    def names(self, run):
        """A run's name, also for its run id or workflow folder."""
        low = _low(run)
        return {low} | {r['name'] for r in self.launches if low in r['ids']} | {_low(s['run']) for s in self.stopped if _low(s.get('runId')) == low}

    def of(self, runs, area=''):
        """The launch records of these runs, oldest first, that hold the area or no areas at all."""
        return sorted((r for r in self.launches if r['name'] in runs and (not area or not r['areas'] or _low(area) in [_low(g['id']) for g in r['areas']])), key=lambda r: str(r.get('at') or ''))

    def stop_of(self, u, m):
        ts = {*m['tasks'], *u['tasks']} if u['agent'] else m['tasks']
        return next((s for s in self.held if any(stops.covers(s, stops.unit_of(own=False, run=r, agent=m['name'] or u['agent'], tasks=ts)) for r in {m['run'], u['run']})), None)


@functools.lru_cache(maxsize=8192)
def _ids(text):
    """The task ids an items text names, lower case: an id of digits only is a task too."""
    return frozenset(t.lower() for t in util.item_tasks(text)) | frozenset(w for w in re.split(r'[\s,;()#]+', text.lower()) if re.search(r'\d', w))


def _area_of(b, areas):
    """The area {id: tasks} this row works on, first that fits: its own area field, a built name, the bare id, the one area whose tasks it names; '' = a helper."""
    low, name = {_low(a): a for a in areas}, _low(b.get('agent'))
    for hit in ([low[x]] for x in [_low(b.get('area')), *(a for a in low if name in {f"{_low(b.get('type'))}-{a}", f'devy-{a}'}), name] if x in low):
        return hit[0]
    on = [a for a, t in areas.items() if t & _ids(str(b.get('items') or ''))]
    return on[0] if len(on) == 1 else ''


def _areas(run, recs, asks):
    """{area id: its task ids} of a run, from its launch records, else from the asks; an id two areas share (a check code) counts for none."""
    out = {}
    for g in (g for r in recs.of({run}) for g in r['areas']):
        out.setdefault(str(g['id']), set()).update(_ids(str(g.get('items') or '')))
    if not out:
        for u in (u for a in asks for u in a['units'] if u['agent'] and u['kind'] == 'run' and run in _runs(u)):
            out.setdefault(u['agent'], set()).update(_low(t) for t in u.get('tasks') or [])
    return {a: t - {x for b, s in out.items() if b != a for x in s} for a, t in out.items()}


def _over(ck, since):
    """Does this checkpoint finish work launched, joined or cut at `since`: an older one of the same name proves nothing. A work record is its row's own."""
    at = util.parse_at((ck.get('steps') or [{}])[-1].get('at'))
    return bool(ck.get('done')) and ('unit' in ck or not at and not ck.get('steps') or _ts(at) >= _ts(since))


# ---- found: what the marks show as cut now
def _cut(b, recs):
    """A crash ended this row's agent with work open, or it handed over in a session that is gone and nobody took it."""
    if b.get('type') == 'coordinator' or b.get('takenOverBy') or b.get('finished'):
        return False
    if b.get('handoffBrief'):
        return b.get('session') in recs.handed and util.holder_alive(b) is False
    if not b.get('crashed') or b.get('status') != 'left' or b.get('paused') or b.get('stopped'):   # before its checkpoint is read: each join asks this of every row
        return False
    ck = wu.state(b)
    return not _over(ck, b.get('joined')) and bool(ck or b.get('type') not in NO_ASK_TYPES) and not wu.landed(b)


def _cut_at(r):
    """When a launch record's run was cut: never before its launch (the mark is rounded down), or it would look relaunched as itself."""
    return max(str(r['crashed']), str(r.get('at') or ''), key=_ts)


def _member(b, recs, **k):
    """A member as its row shows it. cut: its last sign of life; noticed: when a look marked it."""
    at = paths.kit_stamp()
    m = {'name': str(b.get('agent') or ''), 'type': b.get('type') or '', 'run': str(b.get('run') or ''), 'tasks': sorted(_ids(str(b.get('items') or ''))), 'state': 'pending', 'at': at, 'why': 'cut',
         'what': str(b.get('items') or b.get('subject') or b.get('area') or b.get('type') or ''), 'cut': k.get('noticed') or at, 'noticed': at}
    if b.get('session'):
        life, mark = max(str(b.get(x) or '') for x in ('beat', 'joined', 'resumedAt')), str(b.get('crashed') or '')
        if b.get('handoffBrief'):   # it left by itself: the mark is that of another row of its session process
            mark = next((str(x['crashed']) for x in recs.rows if x.get('crashed') and x.get('holderPid') and (x['holderPid'], x.get('holderStart')) == (b.get('holderPid'), b.get('holderStart'))), '')
        m.update(cut=min(life, mark) if mark and life and not b.get('handoffBrief') else life or mark or at, noticed=mark if mark and b.get('_file') else at)
        m.update({k: v for k, v in {'unit': str(b.get('unit') or '').split('#')[0], 'brief': b.get('handoffBrief'), 'transcript': b.get('transcript')}.items() if v})
        if b.get('handoffBrief'):
            m['what'] = f"handed over, not taken yet: {m['what']}"
    return {**m, **k}


def _unit(run, area, kind, what, tasks, members, **k):
    return {'run': str(run or ''), 'runs': [_low(run)], 'agent': area, 'kind': kind, 'what': what, 'tasks': sorted({_low(t) for t in tasks}), 'members': members, **k}


def found(recs, asks=()):
    """Every unit a crash cut, with its members, as today's marks show it. A run another live session owns, or that a stop paused, is not cut."""
    from bossy.lib import launch, sessions
    out, did = [], set()
    worker = lambda b: b.get('type') != 'coordinator' and (b.get('type') not in NO_ASK_TYPES or bool(wu.state(b)))
    alone = lambda b, **k: _unit(b.get('run'), str(b.get('agent') or ''), 'agent', (m := _member(b, recs))['what'], m['tasks'], [m], **k)
    for s in recs.stopped:
        run, marks = _low(s['run']), [r for f in (s.get('selfFile'), s.get('file')) if f and (r := jsonio.read_json(f)) and r.get('crashed')]
        if s.get('paused') or not marks or launch.failed(s) or sessions.run_owner(s):
            continue
        did.add(run)
        cut, seen = max(map(_cut_at, marks), key=_ts), max((str(r.get('noticed') or _cut_at(r)) for r in marks), key=_ts)
        every, rows = _areas(run, recs, asks), [b for (_, r), b in recs.newest.items() if r == run and worker(b)]
        gs = [g for g in (launch.run_args(s) or {}).get('agents') or [] if isinstance(g, dict) and g.get('id')]
        for g in gs:
            i, tasks = str(g['id']), util.item_tasks(g.get('items'))
            mine = [b for b in rows if _area_of(b, every) == i]
            if s.get('left') and g['id'] not in s['left'] or any(map(recs.living, mine)) or any(_ts(r.get('at')) > _ts(cut) for r in recs.of({run}, i)):
                continue
            new = lambda name, **k: _member({'agent': name, 'type': 'devy', 'run': s['run'], 'items': g.get('items')}, recs, cut=cut, noticed=seen, **k)
            own = [b for b in mine if b.get('type') not in NO_ASK_TYPES]   # an area's reviewer: its devy or the relaunch starts it again
            ms = [_member(b, recs) for b in own if _cut(b, recs)]
            built = not ms and (_over(util.area_checkpoint(g['id'], [s['run']]), s['at']) or any(b.get('type') == 'devy' and _clean(b) for b in mine))
            ms = ms or ([] if built else [{**_member(b, recs), 'cut': cut, 'noticed': seen} for b in own if not _clean(b)]) or [new(f'devy-{i}')]
            out.append(_unit(s['run'], i, 'run', ' · '.join(str(x) for x in (g.get('items'), g.get('area')) if x) or f"{s['leaf'][:-3]} run", tasks, ms, **({'built': True} if built else {})))
        cuts = [b for b in rows if _cut(b, recs)]
        if not gs:
            out.append(_unit(s['run'], '', 'run', f"{s['leaf'][:-3]} run", [], [_member({'run': s['run']}, recs, cut=cut, noticed=seen)] + [_member(b, recs) for b in cuts]))
        out += [alone(b, helper=True) for b in cuts if gs and not _area_of(b, every)]
    open_ = {r['name'] for r in recs.launches if not r.get('completed')} - did - {''}   # its run lives, waits under a stop, or went on under another name
    for (_, run), b in recs.newest.items():
        if run in did or run in open_ and not (b.get('handoffBrief') and not any(util.holder_alive(r) is not False for r in recs.of({run}) if not r.get('completed'))) or not _cut(b, recs):
            continue
        every = _areas(run, recs, asks)
        area, qa = _area_of(b, every), next((u for a in asks for u in a['units'] if u['kind'] == 'run' and not u['agent'] and run in _runs(u)), None)
        if area and b.get('type') in NO_ASK_TYPES:
            continue
        m = _member(b, recs)
        out.append(_unit(b.get('run'), area, 'run', next((u['what'] for a in asks for u in a['units'] if u['kind'] == 'run' and u['agent'] == area and run in _runs(u)), m['what']), every[area], [m]) if area
                   else _unit(b.get('run'), '', 'run', qa['what'], [], [m]) if qa else alone(b, **({'helper': True} if every else {})))
    return out


def _clean(b):
    """This row's agent ended by itself, nothing of it is open."""
    return b.get('status') == 'left' and (bool(b.get('finished')) or not any(b.get(k) for k in ('crashed', 'handoffBrief', 'paused', 'stopped', 'takenOverBy')))


# ---- ask: one open record; numbers never move once given
def _runs(u):
    return set(u['runs'])


def _asks():
    """The asks, oldest first, each unit with members; one member lives in one ask: the newest. What cannot be read is set aside, never dropped."""
    out = sorted((o for o in decisions.records() if isinstance(o.get('units'), list) and o.get('id') and o.get('status') in (*WAITING, 'answered')), key=lambda o: str(o.get('at') or ''))
    for o in out:
        good = [u for u in o['units'] if isinstance(u, dict) and isinstance(u.get('n'), int) and all(isinstance(u.get(k), str) for k in ('run', 'agent', 'kind', 'what'))
                and isinstance(u.get('members'), list) and isinstance(u.get('runs'), list) and all(isinstance(m, dict) and {'name', 'type', 'run', 'state', 'at', 'cut', 'noticed', 'tasks', 'what'} <= set(m) for m in u['members'])]
        if len(good) < len(o['units']):
            o['unread'], o['units'] = [*(o.get('unread') or []), *(u for u in o['units'] if not any(u is g for g in good))], good
    seen = set()
    for o in reversed(out):
        mine = set()
        for u in o['units']:
            keys = lambda m: {(_low(m['name']) or f"-{_low(u['agent'])}", r) for r in {*u['runs'], _low(m['run'])}}
            u['members'] = [m for m in u['members'] if not keys(m) & seen]
            mine |= {k for m in u['members'] for k in keys(m)}
        seen |= mine
    return out


def _lock():
    return locks.locked(osp.join(paths.kit_path('decisions', create=True), 'crash-ask'))


def _save(o):
    from bossy.lib import decide
    decide._save(paths.kit_path('decisions', create=True), o)


def _to(m, state, why, at=''):
    m.update(state=state, at=at or paths.kit_stamp(), why=why)
    return True


AT_WORK = 'its run is at work'   # ended so, no answer: stopped later, it is asked about again


def _uncut(u, m, mine, recs):
    """Why this marked run was no crash after all: it ended with its own error, or it is at work since the mark; '' = it is cut."""
    from bossy.lib import launch
    if off := [s for s in recs.stopped if _low(s['run']) in _runs(u)]:
        return 'it ended with its own error' if all(map(launch.failed, off)) else ''
    on = any(not (r.get('completed') or r.get('paused')) and (util.holder_alive(r) is True or _resumed(r, {'pickedAt': m['noticed']})) for r in mine)
    return AT_WORK if on else ''


def _event(u, m, recs):
    """What happened to this member since its last event: back at work, finished, or another agent has its work -> True when its state moved."""
    if m['state'] == 'ended':
        return False
    since, mine = _ts(m['noticed'], m.get('pickedAt')), recs.of(_runs(u), u['agent']) if u['kind'] == 'run' else []
    new = [r for r in mine if _ts(r.get('at')) > (_ts(m['pickedAt']) if m['state'] == 'picked' else _ts(m['cut']))]
    if m['state'] == 'picked' and new and all(r.get('completed') for r in new):
        return _to(m, 'ended', f"its new run {new[-1]['name']} was closed")
    if m['state'] == 'pending' and mine and not new and (why := _uncut(u, m, mine, recs)):
        return _to(m, 'ended', why)
    if u.get('built') or not m['name']:   # the area's or run's own record speaks for it, no agent's end
        if mine and all(r.get('completed') for r in mine):
            return _to(m, 'ended', 'its run was closed')
        if new and m['state'] in ('pending', 'left out'):
            return _to(m, 'started', f"relaunched as {new[-1]['name']}")
        back = not mine and u['kind'] == 'run' and not u['agent'] and next((b for (_, r), b in recs.newest.items() if r in _runs(u) and b.get('_file') and b.get('type') != 'coordinator' and _ts(b.get('joined'), b.get('resumedAt')) > since), None)
        if back:
            return _to(m, 'ended', f"{back['agent']} of it started")
        if u.get('built'):
            return False
    if m['state'] == 'picked' and m['name']:   # it works on it under another run name
        on = next((x for x in recs.rows if _low(x.get('agent')) == _low(m['name']) and _ts(x.get('joined')) > _ts(m['pickedAt']) and _ids(str(x.get('items') or '')) & set(m['tasks'])), None)
        if on:
            return _to(m, 'started', f"it works on it in run {on.get('run')}", str(on.get('joined') or ''))
    b, by = recs.row(m['name'], _runs(u)) if m['name'] else {}, ''
    other = next((x for x in recs.rows if x.get('session') in (b.get('takenOverBy'), b.get('continuedBy')) and x.get('session')), None)
    if other and (_low(other.get('agent')) != _low(m['name']) or _low(other.get('run')) not in _runs(u)):
        return _to(m, 'ended', f"{other.get('agent')} took it over")
    if b.get('_file') and m['state'] != 'started' and _ts(b.get('joined'), b.get('resumedAt')) > since:
        _to(m, 'started', 'it is back on the board', max(str(b.get('joined') or ''), str(b.get('resumedAt') or '')))
        by = 'back'
    if m['state'] != 'started' and b.get('crashed') and wu.landed(b):
        return _to(m, 'ended', 'it landed, only its leave is missing')
    if b.get('handoffBrief') and b.get('session') not in recs.handed and _ts(b.get('beat')) >= _ts(m['cut']):
        return _to(m, 'ended', 'its handoff was taken or closed')
    st = wu.state(b or {'agent': m['name'], 'run': m['run']}) if m['name'] else {}
    if b.get('_file') and _clean(b) and _ts(b.get('beat'), b.get('finished') if isinstance(b.get('finished'), str) else '') > _ts(m['cut']) or _over(st, m['cut']) and not _went_on(st, m, b):
        return _to(m, 'ended', 'it finished')
    return bool(by)


def _went_on(st, m, b):
    """This done says only that a later session of the same agent has the work record."""
    rec = work.read(st['unit']) if st.get('unit') else None
    return bool(rec) and not rec.get('done') and _low((rec.get('last') or {}).get('name')) == _low(m['name'])


def _again(new, m):
    """Is this cut newer than the member's last event: a mark that only came late, of the life he answered about, is not."""
    if m['state'] in ('picked', 'left out') or _dropped(m):
        return _ts(new['cut']) > _ts(m['at'])
    return m['state'] != 'pending' and _ts(new['noticed'], new['cut']) > _ts(m['at'])


def _add(o, us, was=''):
    """The open ask o (None: a new one) with these units added, not saved. was: the ask they come from; a unit remembers its number there (_moved)."""
    if not o:
        at = paths.kit_stamp()
        n = 'dec-crash-' + re.sub(r'\D', '', at)[2:17]   # to the ms: a second ask in the same second never overwrites an answer
        o = {'id': n, 'kind': 'decision', 'run': '', 'agent': 'coordinator', 'item': 'crash', 'gate': 'other', 'question': QUESTION,
             'options': [], 'blocking': True, 'status': 'pending', 'at': at, 'task': '', 'mrs': [], 'units': []}
    for u in us:
        at = next((m['noticed'] for m in u['members']), o['at'])
        o['units'].append({'key': f"{u['run']}|{u['agent']}|{at}", 'at': at, **{k: v for k, v in u.items() if k not in ('shown', 'told')}, **({'was': [*(u.get('was') or []), [was, u['n']]]} if was else {}), 'n': max([x['n'] for x in o['units']], default=0) + 1})
    return o


def _place(o, u, ms):
    """These newly cut members in the open ask: with their area's pending unit, else as a unit of their own."""
    same = lambda v: _runs(v) & _runs(u) and (_low(v['agent']), v['kind'], bool(v.get('helper'))) == (_low(u['agent']), u['kind'], bool(u.get('helper'))) and _state(v) in ('pending', '')
    if not (v := next((v for v in (o or {}).get('units') or [] if same(v)), None)):
        return _add(o, [{**u, 'members': ms}])
    if v.get('built') and not u.get('built'):
        v['members'] = []
    for k in ('built', 'old', 'looks', 'named', 'told'):
        if not u.get(k):
            v.pop(k, None)
    names = {_low(m['name']) for m in ms}
    v.update(members=[m for m in v['members'] if _low(m['name']) not in names] + ms, runs=sorted(_runs(v) | _runs(u)))
    return o


def _dropped(m):
    return m['state'] == 'ended' and m['why'].startswith('dropped by the owner')


def _state(u):
    """pending, picked, left out, started, ended: the first of these a member is in; '' without members."""
    return next((s for s in ('pending', 'picked', 'left out', 'started', 'ended') if any(m['state'] == s for m in u['members'])), '')


def _same_run(m, run, u, v):
    """Is m of unit v the same agent or place as this one of unit u."""
    return _low(m['name']) == _low(run['name']) and (_low(run['run']) in _runs(v) or bool(_runs(u) & _runs(v))) and (bool(m['name']) or _low(u['agent']) == _low(v['agent']))


def refresh(seen=None):
    """Today's marks and events put into the asks -> the open ask when it has an option to show, else None. seen: a list that gets the state read (one load for a caller's whole pass)."""
    with _lock():
        recs, asks = _Recs(), _asks()
        was = {a['id']: json.dumps(a, sort_keys=True, default=str) for a in asks}
        for a, u in [(a, u) for a in asks for u in a['units']]:
            if u['kind'] == 'run':   # a continue names its parent's resume brief: an exact key
                near = [r for r in recs.launches if r['name'] in u['runs']]
                keys = {f'{paths.slug(x)}.resume.md'.lower() for x in u['runs']}
                u['runs'] = sorted({*u['runs'], *(x for r in near for x in r['ids']), *(r['name'] for r in recs.launches if r['parent'] in keys and r in recs.of({r['name']}, u['agent']))})
            for m in u['members']:
                _event(u, m, recs)
        o, *twice = [a for a in asks if a['status'] in WAITING] or [None]
        for a in twice:   # a session died while it stored the answer
            _add(o, a['units'], a['id'])
            a.update(units=[], status='withdrawn', withdrawnWhy=f"goes on in {o['id']}")
        us = found(recs, asks) + [{**{k: v for k, v in u.items() if k not in ('looks', 'named', 'told')}, 'members': [{**{k: v for k, v in m.items() if k != 'by'}, 'state': 'pending', 'at': paths.kit_stamp(), 'why': 'its new run was cut', 'cut': _cut_at(r), 'noticed': str(r.get('noticed') or _cut_at(r))}]}
                                  for a in asks for u in a['units'] for m in u['members'] if m['state'] == 'picked' and (r := next((r for r in reversed(recs.of(_runs(u), '' if m.get('by') else u['agent'])) if _covers(r, m)), {})).get('crashed')]
        marks = [_ts(m['noticed']) for u in us for m in u['members']]
        old = lambda ms: all((util.now() - (t := _ts(m['noticed']))).total_seconds() > ASK_HOURS * 3600 and (max(marks) - t).total_seconds() > 3600 for m in ms)
        for u in us:
            ms = []
            for m in u['members']:
                hit = next(((a, v, x) for a in reversed(asks) for v in a['units'] for x in v['members'] if _same_run(x, m, u, v)), None)
                if not hit:
                    ms.append(m)
                elif _again(m, hit[2]) or hit[2]['why'] == AT_WORK and any(_low(s['run']) in _runs(u) for s in recs.stopped) or hit[1].get('built') and not u.get('built') and hit[2]['state'] == 'pending':   # his None on it holds when its row is cleaned
                    hit[1]['members'].remove(hit[2])
                    u['runs'] = sorted(_runs(u) | _runs(hit[1]))
                    ms.append(m)
            if ms:
                o = _place(o, {**u, **({'old': True} if old(ms) else {})}, ms)
                asks += [] if any(a is o for a in asks) else [o]
        over = lambda u: _state(u) in ('ended', '') or _state(u) == 'started' and u['kind'] == 'agent'   # an agent back at work: a new cut marks its row anew; a run's old mark stays, only its unit says it was answered
        if o and all(map(over, o['units'])) and not o.get('unread'):
            o.update(**({'status': 'answered', 'answer': 'dropped', 'by': 'owner', 'source': 'askuser', 'answeredAt': paths.kit_stamp()} if any(_dropped(m) for u in o['units'] for m in u['members'])
                        else {'status': 'withdrawn', 'withdrawnWhy': 'nothing of it is left to start'}))
        elif o:
            _rank(o, asks, recs)
        for a in sorted(asks, key=lambda a: a is not o):   # the open ask first: a session that dies in between leaves a member twice, never nowhere
            if json.dumps(a, sort_keys=True, default=str) != was.get(a['id']):
                _save(a)
        asks = [a for a in asks if a['status'] != 'withdrawn']
        if seen is not None:
            seen += [asks, recs]
        return o if o and o['status'] == 'pending' and options(o, asks, recs) else None


# ---- derived: what is asked, printed and kept
def _record(u, recs):
    """The stopped launch record a unit can go on from (its run name as launched), '' = none: its agents start one by one."""
    return next((str(s['run']) for s in reversed(recs.stopped) if _low(s['run']) in _runs(u) and recs.of({_low(s['run'])}, u['agent']) and (not s.get('left') or u['agent'] in s['left'])), '') if u['kind'] == 'run' else ''


def _waits(u, asks, recs):
    """A helper waits for the areas of its run while a launch record is there that brings it back."""
    return bool(u.get('helper')) and any(not r.get('completed') for r in recs.of(_runs(u))) and any(v['agent'] and v['kind'] == 'run' and not (v.get('built') or v.get('looks') and _state(v) == 'pending') and _runs(v) & _runs(u) and _state(v) in (*OPEN, 'started') for a in asks for v in a['units'])


def _covers(r, m):
    """An open launch record made after the pick starts this member."""
    return not r.get('completed') and _ts(r.get('at')) > _ts(m.get('pickedAt'))


def _resumed(r, m):
    """This launch record's run goes on in its own folder since the pick: a resume under the same run id writes no new record."""
    from bossy.lib import launch, supervise_resources
    return not r.get('completed') and bool(r.get('wfDir')) and supervise_resources.run_live(str(r['wfDir']), []) and _ts(launch.last_life({'selfFile': r['_file'], 'last': clock.MIN})) > _ts(m.get('pickedAt'))


def _covered(u, m, recs):
    return (u['kind'] == 'run' or bool(u.get('helper'))) and any(_covers(r, m) or _resumed(r, m) for r in recs.of(_runs(u), '' if m.get('by') else u['agent']))


def _go(u, recs, state='pending'):
    """Its members in this state that no stop holds and no relaunch covers."""
    return [m for m in u['members'] if m['state'] == state and not recs.stop_of(u, m) and not (state == 'picked' and _covered(u, m, recs))]


def _askable(o, asks, recs):
    return _beside([u for u in o['units'] if not (u.get('old') or _waits(u, asks, recs)) and _go(u, recs)])


def _beside(us):
    """An area whose build ended is asked beside other work, so one answer covers it; it makes no question of its own."""
    return us if any(not u.get('built') for u in us) else []


def _rank(o, asks, recs):
    """A question only while it has something to choose (or to repair), else listed work."""
    o['status'] = 'pending' if o.get('unread') or _askable(o, asks, recs) else 'listed'
    return o


def options(o, asks, recs):
    """The units the question shows."""
    return _beside([u for u in _askable(o, asks, recs) if not u.get('looks')])


def _looks(o, asks, recs):
    """The one line that names what looks finished."""
    us = [u for u in _askable(o, asks, recs) if u.get('looks')] if o['status'] == 'pending' else []
    return [f"CRASH: looks finished, not asked: {'; '.join(str(u['n']) + ': ' + _name(u) for u in us)}. On his word they start: {_cmd(o, us)} (no longer wanted: {_cmd(o, us, 'Drop')})"] if us else []


def check(asks, recs, seconds):
    """Which tasks of the open ask host and tracker show as finished now (start.finished): `looks` on the unit, until the next check; it stays pending, and what could not be read is asked -> True when one changed.
    Only where the ask is made or shown: it asks the network."""
    from bossy.lib import start
    us = [u for a in asks if a['status'] == 'pending' for u in _askable(a, asks, recs)]
    cut = lambda u: (u['key'], [(m['name'], m['cut']) for m in u['members']])
    over = start.finished(may, seconds) if (may := [u for u in us if all(m['type'] == 'devy' for m in u['members'] if m['state'] == 'pending')]) else set()
    looks = [cut(u) for u in us if u['key'] in over]
    if all(bool(u.get('looks')) == (u['key'] in over) for u in us):
        return False
    with _lock():
        for a in (a for a in _asks() if a['status'] == 'pending'):
            for u in a['units']:
                u['looks'] = cut(u) in looks   # cut again meanwhile: asked
                u['named'] = bool(u['looks'] or u.get('named'))   # its number was printed: it stays good when it no longer looks finished
            _save(a)
    return True


def _name(u):
    return f"{u['what'][:60]} ({' '.join(x for x in (u['run'], u['agent']) if x)})" + (': a new deploy needs a new word' if any(m['type'] == 'opsy' for m in u['members']) else '')


def _some(us):
    return '; '.join(map(_name, us[:4])) + (f'; +{len(us) - 4}' if len(us) > 4 else '')


def _cmd(a, us, verb='Pick'):
    return f"bossy.py start -Ask {a['id']} -{verb} {','.join(str(u['n']) for u in us)}"


def questions(o, us):
    """AskUserQuestion calls of at most 4 questions with 2-4 options each: All first, every task pickable."""
    opts = [{'label': 'All (Recommended)', 'description': 'Every task listed here goes on'}, {'label': 'None', 'description': 'Nothing starts; each stays listed: bossy.py start -List'}] \
        + [{'label': f"{u['n']}: {u['what'].split(' · ')[-1][:60]}", 'description': f"{'build ended, review / merge open: ' if u.get('built') else ''}{' '.join(x for x in (u['run'], u['agent']) if x)}: {u['what']}"[:200]} for u in us]
    pages = [opts[i:i + 4] for i in range(0, len(opts), 4)]
    if len(pages[-1]) == 1:
        pages[-1].append({'label': 'None of these', 'description': 'This one stays listed'})
    young = f" Work cut in the last {util.fparam('idle.beatMinutes'):g} minutes may go on by itself."   # a young transcript: board.set_crashed has not marked it, no join is held for it
    qs = [{'question': f"{o.get('question') or QUESTION}{'' if i > 1 else young}{f' ({i} of {len(pages)})' if len(pages) > 1 else ''}", 'header': 'Crash', 'multiSelect': True, 'options': p} for i, p in enumerate(pages, 1)]
    return [{'questions': qs[i:i + 4]} for i in range(0, len(qs), 4)]


def again(runs):
    """The commands that print the picks of these runs again: never start -Run, which takes the areas he left out too."""
    low = {_low(r) for r in runs}
    return ' and '.join(_cmd(a, us) for a in _asks() if (us := [u for u in a['units'] if _state(u) == 'picked' and _runs(u) & low]))


def lines(seconds=4):   # param-ok: the session start hook has 15 s for everything
    """The session start's and start -List's lines: the open ask, what looks finished, is older, built, waits as a helper, or was picked and never started."""
    seen, out = [], []
    o, (asks, recs) = refresh(seen), seen
    if check(asks, recs, seconds):
        seen = []
        o, (asks, recs) = refresh(seen), seen
    if o:
        us = options(o, asks, recs)
        out.append(f"CRASH: {len(us)} unfinished task(s), start NONE before the owner's answer: bossy.py start -Ask {o['id']} prints the one ask to put to him ({_some(us)})")
    for a in asks:
        out += _looks(a, asks, recs)
        rest = [u for u in a['units'] if _go(u, recs)]
        if old := [u for u in rest if u.get('old') and not u.get('built')]:
            h = sorted(int((util.now() - _ts(m['cut'])).total_seconds() // 3600) for u in old for m in u['members'])
            out.append(f'CRASH: {len(old)} older pieces of unfinished work, cut {h[0]} to {h[-1]} h ago: bossy.py start -List')
        built = [u for u in rest if u.get('built')]
        for r in dict.fromkeys(u['run'] for u in built):
            us = [u for u in built if u['run'] == r]
            out.append(f"CRASH: {len(us)} areas of {r}: build ended, review / merge not confirmed: bossy.py start -List -Run {r} (all merged: {_cmd(a, us, 'Drop')})")
        out += [f"CRASH: + {u['agent']}, helper of {u['run']}: asked after its areas" for u in rest if _waits(u, asks, recs)]
        if got := [u for u in a['units'] if _go(u, recs, 'picked')]:
            out.append(f"CRASH: the owner picked {len(got)} task(s) that never started ({_some(got)}): {_cmd(a, got)} (no longer wanted: {_cmd(a, got, 'Drop')})")
        if a.get('unread'):
            out.append(f"CRASH: {len(a['unread'])} unit(s) of {a['id']} cannot be read: look at {osp.join(paths.kit_path('decisions'), a['id'] + '.json')}")
    return out


def left_lines():
    """start -List's lines, each with its command: what is older or built, and what he did not pick and no run line names."""
    from bossy.lib import launch
    recs, named = _Recs(), {_low(s['run']) for s in launch.stopped_runs(hours=168)}   # param-ok: start -List's window
    say = lambda a, u: f"{_name(u)}: {_cmd(a, [u])} (no longer wanted: {_cmd(a, [u], 'Drop')})"
    asks = _asks()
    return [('build ended, not confirmed: ' if u.get('built') else 'older: ') + say(a, u) for a in asks for u in a['units'] if (u.get('old') or u.get('built')) and _go(u, recs)] \
        + ['not picked after the crash: ' + say(a, u) for a in asks for u in a['units'] if _state(u) != 'pending' and _go(u, recs, 'left out') and (u['kind'] != 'run' or not named & _runs(u) or _state(u) == 'picked')]


def kept():
    """The files no cleanup removes by age: launch records and board rows of what is pending or picked, checkpoints of that and of what he left out, untaken handoffs, all of what a stop holds, each ask with a member still open."""
    recs, out = _Recs(), set()
    for a in _asks():
        if a.get('unread') or any(m['state'] != 'ended' or _dropped(m) for u in a['units'] for m in u['members']):
            out.add(osp.join(paths.kit_path('decisions'), f"{a['id']}.json"))
        for u, m in [(u, m) for u in a['units'] for m in u['members'] if m['state'] in (*OPEN, 'left out')]:
            out |= {osp.dirname(paths.checkpoint_file(m['name'], m['run']))} if m['name'] else set()
            if m['state'] in OPEN:
                out |= {b['_file'] for b in recs.rows if b.get('_file') and _low(b.get('agent')) == _low(m['name']) and _low(b.get('run')) in _runs(u)} | {r['_file'] for r in recs.launches if u['kind'] == 'run' and r['name'] in _runs(u)}
    off = lambda r: bool(r.get('paused')) and not r.get('completed')   # what the owner stopped waits for his start, however long
    out |= {r['_file'] for r in recs.launches if off(r)}
    runs = {r['name'] for r in recs.launches if off(r)}
    for b in recs.rows:
        u = {'runs': {_low(b.get('run'))}, 'agents': {_low(b.get('agent'))}, 'tasks': {_low(t) for t in util.item_tasks(b.get('items'))}, 'branches': set(), 'mrs': set()}
        if u['runs'] & runs or any(stops.covers(s, u) for s in recs.held):
            out |= {b['_file'], osp.dirname(paths.checkpoint_file(str(b.get('agent')), str(b.get('run') or '')))}
    for b in (b for b in recs.rows if b.get('session') in recs.handed):   # not cut while its session lives, however old: its row is all that names it
        out |= {b['_file'], osp.dirname(paths.checkpoint_file(str(b.get('agent')), str(b.get('run') or '')))}
    return {osp.normcase(osp.abspath(x)) for x in out}


# ---- answer: the owner's pick or later word, then the start lines of what he picked
def take(run='', task='', agent='', lifted=()):
    """The owner's later word for a run, one agent of it, or a task -> [(ask, unit, members)] it starts: what he had left out, was never asked, or picked and never started."""
    out, ids = [], stops.both_ids([task]) if task else set()
    if not (run or task or lifted):
        return out
    with _lock():
        recs = _Recs()
        asks = _asks()
        names, recs.held = recs.names(run) if run else set(), lifted or recs.held
        for a in asks:
            got = []
            for u in (u for u in a['units'] if not run or _runs(u) & names):
                ms = [m for m in u['members'] if (m['state'] in (*OPEN, 'left out') or _dropped(m)) and not (m['state'] == 'picked' and _covered(u, m, recs)) and (not lifted or m['state'] in OPEN and recs.stop_of(u, m)) and (not agent or _low(m['name']) == _low(agent)) and (not ids or ids & {*m['tasks'], *(u['tasks'] if u['agent'] else ())})]
                if ms and not _waits(u, asks, recs):   # its run's relaunch brings a helper back
                    got.append((a, u, _pick(ms)))
            if got:
                _save(a)
            out += got
    return out


def _pick(ms):
    for m in (m for m in ms if m['state'] != 'picked'):
        _to(m, 'picked', 'his word')
        m['pickedAt'] = m['at']
    return ms


def _moved(ask, ns, asks):
    """[(ask, units)] that hold these numbers of an ask now, when one of them went on to a newer ask; [] = all are where they were."""
    out = [(a, us) for a in asks if (us := [u for u in a['units'] if a['id'] == ask and str(u['n']) in ns or any(w[0] == ask and str(w[1]) in ns for w in u.get('was') or [])])]
    return out if any(a['id'] != ask for a, _ in out) else []


def answer(ask, pick='', word='', drop='', wait=0, max_seconds=150):
    refresh(seen := [])
    if not (pick or drop) and any(a['id'] == ask and a['status'] == 'pending' for a in seen[0]):
        check(*seen, min(90, max_seconds))   # param-ok: under the 120 s a shell call has
    with _lock():
        recs = _Recs()
        asks = _asks()
        o = next((a for a in asks if a['id'] == ask), None)
        if to := _moved(ask, re.findall(r'\d+', drop or pick), asks):
            print(f"asked again under new numbers: {' and '.join(_cmd(a, us, 'Drop' if drop else 'Pick') for a, us in to)}")
            return 1
        if not o:
            print(f'no open crash ask {ask}: bossy.py start -List')
            return 1
        opts, by_n = options(o, asks, recs) if o['status'] == 'pending' else [], {str(u['n']): u for u in o['units']}
        p, shown = (drop or pick).strip().lower(), [u for u in o['units'] if u.get('shown') and _state(u) == 'pending']
        if not p:
            util.emit(_looks(o, asks, recs))
            if o['status'] == 'pending':   # told: named beside this question, as shown is asked in it
                may = _askable(o, asks, recs)
                for u in o['units']:
                    u['told'] = bool(u.get('looks')) and any(u is x for x in may)
                _save(o)
        if opts and not p:
            for u in o['units']:
                u['shown'] = any(u is x for x in opts)
            _save(o)
            for q in questions(o, opts):
                print(f'AskUserQuestion({json.dumps(q, ensure_ascii=False)})')
            print(f"one ask, all questions above (All picked: skip the rest); then bossy.py start -Ask {ask} -Pick all | none | <numbers, e.g. 1,3> -Word \"<his words>\"")
            return 0
        ns = re.findall(r'\d+', p)
        us = [by_n[n] for n in ns if n in by_n]
        if p and (drop or p not in ('all', 'none')) and (not re.fullmatch(r'\d+(\s*,\s*\d+)*', p) or len(us) < len(ns)):
            print(f"-{'Drop' if drop else 'Pick all | none |'} numbers of the ask ({', '.join(by_n)})")
            return 2
        if drop:
            for m in (m for u in us for m in u['members'] if m['state'] in (*OPEN, 'left out')):
                _to(m, 'ended', f'dropped by the owner{": " + word if word else ""}')
            _save(o)
            print(f"dropped, never offered again: {'; '.join(map(_name, us))}")
            return 0
        if p in ('all', 'none') and o['status'] == 'listed' and not shown:
            print(f'{ask} asks nothing: its work is only listed, no answer is needed; one of it on his word: bossy.py start -Ask {ask} -Pick <n>')
            return int(p == 'all')
        if p in ('all', 'none') and o['status'] == 'answered':
            print(f"{ask} is answered already ({o.get('answer')}); one he did not pick: bossy.py start -Ask {ask} -Pick <n> on his word. Without -Pick it prints the picked ones again")
            return 1
        if p == 'none':   # his none is about what the question's line named too: no new ask for it
            shown += [u for u in o['units'] if u.get('told') and _state(u) == 'pending' and not any(u is x for x in shown)]
        if p and (p in ('all', 'none') and not shown or any(u in opts and not (u.get('shown') or u.get('named')) for u in us)):
            print(f'the owner has not seen this ask: bossy.py start -Ask {ask} first')
            return 1
        said = shown if p in ('all', 'none') or any(u in shown for u in us) else []   # numbers he was not asked about leave the question open
        for u in shown if p == 'all' else us:
            _pick([m for m in u['members'] if m['state'] in ('pending', 'left out') or _dropped(m)])
        for m in (m for u in said for m in u['members'] if m['state'] == 'pending'):
            _to(m, 'left out', 'his answer')
        if said:
            if later := [u for u in o['units'] if _state(u) == 'pending']:   # not shown to him: the next ask's, as stored; saved first, so a cut in between drops none
                _save(_rank(new := _add(None, later, ask), [*asks, new], recs))
                o['units'] = [u for u in o['units'] if not any(u is x for x in later)]
            o.update(status='answered', answer=word or pick, by='owner', source='askuser', answeredAt=paths.kit_stamp())
        if p:
            _save(o)
    mine = us if p and not said else o['units']
    rc = start_units([(o, u, ms) for u in mine if (ms := [m for m in u['members'] if m['state'] == 'picked' and not _covered(u, m, recs)])], wait, max_seconds)
    seen = []
    n = refresh(seen)
    if p:
        util.emit([x for a in seen[0] for x in _looks(a, *seen)])   # what he was not asked about: its number is a new one now
    if n:
        print(f"{len(options(n, *seen))} {'not answered yet' if n['id'] == ask else 'more found since he was asked'}: bossy.py start -Ask {n['id']}")
    return rc


def _line(u, m, recs):
    """The start line of one member, or why it gets none."""
    from bossy.lib import orphans, start
    name, b = m['name'], recs.row(m['name'], _runs(u)) or {'agent': m['name'], 'run': m['run'], 'type': m['type'] or m['name'].partition('-')[0], 'status': 'left', 'unit': m.get('unit'), 'transcript': m.get('transcript')}   # its row was cleaned: the ask knows it
    if s := recs.stop_of(u, m):
        return f'NOT STARTED {name or u["run"]}: a stop holds it: {stops.names(s)}'
    if not name:
        return f"NOT STARTED {u['run']}: no launch record and no agent of it is left to go on from: start it as new work"
    st, brief = wu.state(b), b.get('handoffBrief') or m.get('brief')
    if brief and not (st.get('unit') and not st.get('done')):
        return orphans.format_agent(b.get('type') or 'devy', f"go on with {u['run'] or name}", f"Continue from {brief}: board join -Agent {name} -Run '{b.get('run') or ''}' -Resume; never redo a finished step." + start.no_deploy(b))
    got = start._agent_lines([{**b, 'handoffBrief': None}], [], u['what'] if u['agent'] else m['what'] or u['what'])
    return '\n'.join(got) or f"NOT STARTED {name}: its records say it is finished or another agent has it: start what is left of {m['what'] or u['what']} as new work"


def start_units(got, wait=0, max_seconds=150, quiet=False):
    """The start lines of these picks [(ask, unit, members)]: a run or area with a launch record in one Workflow call, else one line per agent; never a deploy, never silent."""
    from bossy.lib import start
    if not got:
        if not quiet:
            print('nothing to start; the rest stays listed: bossy.py start -List')
        return 0
    recs, picks, back = _Recs(), {}, []   # back: the runs whose call works on; that of finished areas runs nothing
    asks = _asks()
    over = start.finished([u for _, u, _ in got if u['kind'] == 'run' and u['agent']], min(30, max_seconds)) if any(u.get('helper') for _, u, _ in got) else ()   # param-ok: now, not the ask's mark
    for o, u, ms in sorted(got, key=lambda g: bool(g[1].get('helper'))):   # the areas first
        if u.get('helper') and (by := next((r for r in back if _low(r) in _runs(u)), '')):
            print(f"{' '.join(m['name'] for m in ms)}: no line of its own, the call of {by} brings it back")
            with _lock():   # by: that call is its start (_covered)
                for a in (a for a in _asks() if a['id'] == o['id']):
                    for m in (m for v in a['units'] if v['n'] == u['n'] for m in v['members'] if m['state'] == 'picked'):
                        m['by'] = by
                    _save(a)
            continue
        no = any(m['state'] in ('pending', 'left out') for a in asks for v in a['units'] if v['kind'] == 'run' and _low(v['agent']) == _low(u['agent']) and _runs(v) & _runs(u) for m in v['members'])   # the call would start that one too
        run, free = _record(u, recs), [m for m in ms if not recs.stop_of(u, m)]
        if run and len(free) == len(ms) and not no:
            picks.setdefault(run, []).extend([u['agent']] if u['agent'] else [])
            back += [] if u['key'] in over else [run]
            continue
        for m in [m for m in ms if m['name']] or ms:
            print(_line(u, m, recs))
    return start.start_runs(picks=picks, wait=wait, hours=AGE, max_seconds=max_seconds) if picks else 0
