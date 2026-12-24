"""The work record (.state/work/<unit>.json): one file per unit of work, written part by part, so a cut loses at most the part in progress.
A claim's key is <unit>[/<role>]#<n>-<token>; role `work` (one at a time, owns the place) or `review:<kind>`, which its parts carry as `role`. Fields: state.md `work-units`.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); Held = another agent has the claim, Lost = record unreadable.
Sections: L20-96 record · L99-218 claims · L221-335 verbs · L338-356 place"""
import contextlib, glob, json, os, os.path as osp, re, secrets, threading

from . import proc
from .jsonio import dumps, read_safe, read_state, write_safe
from .locks import locked
from .paths import checkpoint_file, kit_path, kit_stamp

TYPES = ('kitty',)   # the agent types that work from the record; the others keep to board row and checkpoint
KEEP_DAYS = 14   # a done unit's record
MAX = 32 << 10   # bytes of one record: the oldest finished parts are dropped past it (counted in `folded`; they run again), open rows never: they may push it over
ROOM = 8 << 10   # bytes finished parts keep beside open rows that fill the record
_MINE = threading.local()
KEY = re.compile(r'(?P<unit>\w[\w.-]*)(?:/(?P<role>review:[\w-]+))?(?:#(?P<n>\d+)-(?P<token>[0-9a-f]{8}))?')


# ---- record: one file per unit
class Held(Exception):
    """The claim is another agent's (or the key is an older claim's): stop, do not work on the unit."""


class Lost(Exception):
    """A record and its copy are unreadable: rebuild it from git, host and tracker, never read it as a first start."""


def parse_key(key):
    """'<unit>[/<role>][#<n>-<token>]' -> (unit, role, n, token); n 0 and token '' without a number."""
    m = KEY.fullmatch(str(key or ''))
    if not m:
        raise ValueError(f'not a work unit key: {key!r}')
    return m['unit'], m['role'] or 'work', int(m['n'] or 0), m['token'] or ''


def unit_file(unit):
    return osp.join(kit_path('work-units'), parse_key(unit)[0].lower() + '.json')


def read(unit):
    """A unit's record, None when there is none; both copies unreadable: Lost. Read from the copy before the last write it carries `restored`:
    an open effect is unknown and a missing one may have happened, so ask the real state; its claims may name a replaced agent, so they write
    nothing (state `restored`) until a takeover or their session's end."""
    rec, state = read_safe(unit_file(unit))
    if state == 'lost':
        raise Lost(f'{unit_file(unit)} and its .bak are unreadable')
    if state == 'bak':
        rec.pop('done', None)   # the lost write may have opened it again: it holds its work until it is closed again
        for c in (rec.get('claims') or {}).values():
            if c.get('state') in ('reserved', 'live'):
                c['state'] = 'restored'
        rec.update(restored=kit_stamp(), effects=[{**e, 'state': 'unknown'} if e.get('state') == 'intent' else e for e in rec.get('effects') or []])
    return rec


def open_units(skip_lost=False, lost=None):
    """The records not done. An unreadable one raises Lost (it may hold the work asked for); skip_lost: a reader that only looks; lost: a list that gets the names it skipped."""
    out = []
    names = (re.fullmatch(r'(.+)\.json(?:\.bak)?(?:\.tmp)?', osp.basename(f)) for f in glob.glob(osp.join(glob.escape(kit_path('work-units')), '*.json*')))
    for name in sorted({m[1] for m in names if m}):
        try:
            rec = read(name)
        except Lost:
            if not skip_lost:
                raise
            if lost is not None:
                lost.append(name)
            continue
        if rec and not rec.get('done'):   # None: only the temp file of a cut first write
            out.append(rec)
    return out


@contextlib.contextmanager
def _lock():
    """One lock for all units: a claim is checked against every open unit."""
    if getattr(_MINE, 'on', False):
        raise RuntimeError('no reserve_unit, join_unit or change inside a change block: the work lock is taken')
    with locked(osp.join(kit_path('work-units', create=True), '_units')):
        _MINE.on = True
        try:
            yield
        finally:
            _MINE.on = False


def _save(rec, was=None):
    n, cap = 0, max(MAX, len(dumps({**rec, 'parts': []}).encode('utf-8')) + ROOM)
    while len(dumps(rec).encode('utf-8')) > cap and rec.get('parts'):
        rec['parts'].pop(0)
        n += 1
    if n:
        rec['folded'] = int(rec.get('folded') or 0) + n
    if rec != was:
        write_safe(unit_file(rec['unit']), {**rec, 'schemaVersion': 1, 'updated': kit_stamp()})


# ---- claims: who works on a unit
def alive(c):
    """A claim that is reserved or taken and whose session runs (not known: it runs). A dead agent of a live session counts as alive: its
    coordinator knows better (takeover)."""
    return bool(c) and c.get('state') in ('reserved', 'live', 'restored') and (not c.get('pid') or proc.pid_alive(c['pid'], c.get('start') or None))


def _work_keys(rec):
    """What two open units may not share: task + area, MR, branch in one repo, worktree. A done unit holds nothing."""
    if rec.get('done'):
        return set()
    from .host import norm_ref
    p = rec.get('place') or {}
    out = {('task', str(t).lower(), str(rec.get('area') or '').lower()) for t in rec.get('tasks') or []} | {('mr', norm_ref(x).lower()) for x in p.get('mrs') or []}
    if p.get('branch'):
        out.add(('branch', str(p.get('repo') or '').lower(), p['branch']))
    if p.get('worktree'):
        out.add(('worktree', osp.normcase(osp.abspath(p['worktree']))))
    return out


def _no_overlap(rec):
    mine = _work_keys(rec)
    for o in open_units():
        if o['unit'].lower() != rec['unit'].lower() and (hit := mine & _work_keys(o)):
            raise Held(f"{rec['unit']}: the open unit {o['unit']} has the same {' and '.join(sorted(k[0] for k in hit))}")


def _claim(c, state, **who):
    h = proc.holder()
    return {'n': int(c.get('n') or 0) + 1, 'token': secrets.token_hex(4), 'state': state, 'agent': '', 'name': '', 'session': '', 'step': '', 'attempt': 0, **who,
            'pid': h['holderPid'], 'start': h['holderStart'], 'at': kit_stamp()}


def _key(unit, role, c):
    return f"{unit}{'' if role == 'work' else '/' + role}#{c['n']}-{c['token']}"


def _held(unit, role, c):
    return Held(f"{unit} {role}: held by {c.get('name') or c.get('agent') or 'an agent about to start'} since {c.get('at')}")


def reserve_unit(key, takeover=False, **fields):
    """The next claim of a unit for an agent about to start -> its key, for the agent's prompt. Held: the unit's claim is alive (takeover
    replaces it) or another open unit has the same work. fields: the unit's own (tasks, area, run, place ...), kept when not given."""
    unit, role, _, _ = parse_key(key)
    with _lock():
        rec = {'unit': unit, 'claims': {}, **(read(unit) or {}), **fields}
        rec.pop('done', None)   # a new claim opens the unit again
        c = rec['claims'].get(role) or {}
        if alive(c) and not takeover:
            raise _held(unit, role, c)
        _no_overlap(rec)
        rec['claims'][role] = _claim(c, 'reserved')
        try:
            _save(rec)
        except OSError:   # the rename may have landed before the error: then the claim stands, and nobody else would get its key
            if (((read(unit) or {}).get('claims') or {}).get(role) or {}).get('token') != rec['claims'][role]['token']:
                raise
        return _key(unit, role, rec['claims'][role])


def join_unit(key, agent, session='', name='', step='', attempt=0, transcript=''):
    """Take a unit -> (its record, the claim's key). agent: the hook's agent id, never reused; name: its board id. With a number: the reserved
    claim, once. Without one: no claim is alive, or this is a later attempt of the same workflow step. The caller's own claim: given again.
    `from`: the agents before whose words nobody has read yet (units.take reads and drops them: a joiner cut before that adds itself)."""
    unit, role, n, token = parse_key(key)
    if not agent:
        raise ValueError(f'{key}: a claim needs its agent id')
    with _lock():
        rec = read(unit)
        if not rec:
            raise KeyError(f'no work unit {unit}')
        c = rec['claims'].get(role) or {}
        known = (n, token) == (c.get('n'), c.get('token'))
        if c.get('state') == 'live' and (agent, session) == (c.get('agent'), c.get('session')) and (known or not n):
            h = proc.holder()
            if (h['holderPid'], h['holderStart']) != (c.get('pid'), c.get('start')):   # its session was started again
                c.update(pid=h['holderPid'], start=h['holderStart'])
                _save(rec)
            return rec, _key(unit, role, c)
        if n and not (known and c.get('state') == 'reserved'):
            raise _held(unit, role, c)
        if not n and alive(c) and not (step and (step, session) == (c.get('step'), c.get('session')) and attempt > int(c.get('attempt') or 0)):
            raise _held(unit, role, c)
        if rec.pop('done', None):
            _no_overlap(rec)
        new = _claim(c, 'live', agent=agent, name=name, session=session, step=step, attempt=attempt)
        rec['claims'][role] = {**new, 'n': n, 'token': token} if n else new
        if role == 'work':
            if transcript:
                rec['claims'][role]['transcript'] = transcript
            if (rec.get('last') or {}).get('agent'):
                f = [*(rec.get('from') or []), rec['last']]
                rec['from'] = f[:1] + f[1:][-5:]   # the first did the work
            rec['last'] = dict(rec['claims'][role])
        _save(rec)
        return rec, _key(unit, role, rec['claims'][role])


@contextlib.contextmanager
def change(key, revive=True):
    """with change(key) as rec: the record under the lock, saved at the end; Held when the key is not the live claim's, so a replaced agent
    writes nothing; revive=False: not when its agent has ended either. An error in the block saves nothing. Keep the block short: every unit waits for it."""
    unit, role, n, token = parse_key(key)
    if not n:
        raise Held(f'{key}: a write names its claim, <unit>#<n>-<token>')
    with _lock():
        rec = read(unit) or {}
        c = (rec.get('claims') or {}).get(role) or {}
        if revive and role == 'work' and (n, token) == tuple((rec.get('last') or {}).get(k) for k in ('n', 'token')) and c.get('state') in ('reserved', 'ended'):
            c = rec['claims'][role] = {**rec['last'], 'state': 'live'}   # nobody joined since: its verb proves it works; a key printed meanwhile is void
            rec.pop('done', None)
        if (n, token) != (c.get('n'), c.get('token')) or c.get('state') != 'live':
            raise Held(f"{key}: not the live claim (now {c.get('n')}, {c.get('state') or 'none'}, {c.get('name') or c.get('agent') or 'nobody'}): stop")
        was = json.loads(dumps(rec))
        yield rec
        if _work_keys(rec) - _work_keys(was):
            _no_overlap(rec)
        _save(rec, was)


# ---- verbs: what a kit verb writes into its caller's unit; the board row names the unit (`unit`), so an agent passes nothing
def row(session):
    """The board row of a board session, {} when there is none."""
    return (read_state(osp.join(kit_path('board'), f'{session}.json')) if session else None) or {}


def caller(session='', agent='', run='', dir=''):
    """The caller's live board row with a unit: by board session, else agent (and run) or who took its work over, else the worktree an agent of its
    type claims; {} = it works without a record. A name with a live row of its own never gets another agent's."""
    from .log import claim_holds
    mine = lambda r: r.get('unit') and not r.get('takenOverBy') and (r.get('status') != 'left' or ((agent or session) and r.get('crashed')))
    if session:
        return r if mine(r := row(session)) else {}
    rows = [read_state(f) or {} for f in glob.glob(osp.join(glob.escape(kit_path('board')), '*.json'))]
    here = lambda r: dir and any(claim_holds(w, dir) for w in r.get('worktrees') or [])
    own = [r for r in rows if agent and r.get('agent') == agent and (not run or r.get('run') == run)]
    hit = [r for r in (own if agent else rows) if mine(r) and (agent or here(r))]
    if agent and not hit and not any(r.get('agent') == agent and r.get('status') != 'left' for r in rows):   # an order may call its agent by the name before it
        name = lambda f: osp.basename(str(f or '').replace('\\', '/')).lower()
        tx = name(os.environ.get('KIT_TRANSCRIPT'))   # who calls: the replaced agent gets nothing; not known: it cannot be told from its heir and is let through
        gone = tx and any(r.get('takenOverBy') and name(r.get('transcript')) == tx for r in rows)
        its = lambda r: mine(r) and (not tx or name(r.get('transcript')) == tx or not (r.get('transcript') or gone))
        heirs = []
        while own := [r for r in rows if r.get('session') in {o.get('takenOverBy') for o in own} - {None, ''} and r not in heirs]:
            heirs += own
        hit = [r for r in heirs if its(r) and (here(r) or not (dir and r.get('worktrees')))] or [r for r in rows if its(r) and r.get('status') != 'left' and here(r) and r.get('type') == agent.split('-')[0]]
        hit = hit if len(hit) == 1 else []   # a name used in two runs: no guess
    return max(hit, key=lambda r: str(r.get('beat') or ''), default={})


def note(row, part='', proof='', result='', place=None, next_='', gone='', revive=True, **now):
    """Write a finished part, the place and the next step into the unit of this board row -> '' or why nothing was written. Never raises: the
    verb has done its work, and row and checkpoint hold it too."""
    if not (row or {}).get('unit'):
        return ''
    try:
        with change(row['unit'], revive) as rec:
            h, c = proc.holder(), rec['claims']['work']
            if h.get('holderPid') and (h['holderPid'], h['holderStart']) != (c.get('pid'), c.get('start')) and not proc.pid_alive(c.get('pid'), c.get('start') or None):
                c.update(pid=h['holderPid'], start=h['holderStart'])   # its session was started again
            if part:
                add_part(rec, part, proof, result)
                (rec.get('now') or {}).pop('doing', None)   # its agent went on: that call has ended
            if place:
                was = (rec.get('place') or {}).get('worktree')
                if was and place.get('worktree') and osp.normcase(osp.abspath(was)) != osp.normcase(osp.abspath(place['worktree'])):
                    place = {'branch': '', **place}   # another tree: the old branch is not its
                rec['place'] = {k: v for k, v in {**(rec.get('place') or {}), **place}.items() if v}
            at = (rec.get('place') or {}).get('worktree')
            if gone and at and osp.normcase(osp.abspath(at)) == osp.normcase(osp.abspath(gone)):   # another tree of this agent leaves its place alone
                left = next((w for w in reversed(row.get('worktrees') or []) if osp.isdir(w) and osp.normcase(osp.abspath(w)) != osp.normcase(osp.abspath(gone))), '')
                rec['place'] = {**{k: v for k, v in rec['place'].items() if k not in ('worktree', 'branch')}, **({'worktree': left, 'branch': proc.git_out(left, 'branch', '--show-current')} if left else {})}
            if next_ or now:
                rec['now'] = {**(rec.get('now') or {}), **now, **({'next': next_} if next_ else {})}
            rec['last'] = dict(c)
        return ''
    except (Held, Lost, OSError, KeyError, ValueError, RuntimeError) as e:
        return f'work record not written: {e}'


def add_part(rec, part, proof='', result=''):
    rec['parts'] = [x for x in rec.get('parts') or [] if (x.get('part'), x.get('proof')) != (part, proof)] + [{'part': part, 'proof': proof, 'result': result[:200], 'at': kit_stamp()}]


def note_kit(key, part, proof='', result='', next_=''):
    """A kit writer without a claim (the land train) adds a part to the unit of this key, whoever has it now; it opens nothing."""
    try:
        with _lock():
            rec = read(parse_key(key)[0])
            if rec:
                add_part(rec, part, proof, result)
                rec['now'] = {**(rec.get('now') or {}), **({'next': next_} if next_ else {})}
                _save(rec)
    except (Lost, OSError, ValueError, RuntimeError):
        pass


def end(row, done=False):
    """The agent of this board row has ended: its claim is free. done: the unit is finished too (never when another agent joined after it)."""
    if not (row or {}).get('unit'):
        return
    try:
        unit, _, n, token = parse_key(row['unit'])
        with _lock():
            rec = read(unit) or {}
            last = rec.get('last') or {}
            if (n, token) != (last.get('n'), last.get('token')):
                return
            c = rec['claims']['work']
            if (n, token) == (c.get('n'), c.get('token')):
                c['state'] = 'ended'
            if done and c.get('state') != 'reserved':
                rec['done'] = kit_stamp()
            _save(rec)
    except (Lost, OSError, KeyError, ValueError, RuntimeError):
        return
    if rec.get('done'):
        from . import wip
        wip.drop_ended()


def forget_done(days=KEEP_DAYS):
    """Remove the records of units done for `days`; an open one never goes -> how many."""
    from .clock import now, parse
    n = 0
    for f in glob.glob(osp.join(glob.escape(kit_path('work-units')), '*.json')):
        with _lock():
            rec, state = read_safe(f)
            at = parse(rec['done']) if state == 'ok' and rec.get('done') else None
            if at and (now() - at).days >= days:
                for x in (f + '.bak', f):   # the copy first: a copy alone reads as a lost record
                    if osp.exists(x):
                        os.remove(x)
                n += 1
    return n


# ---- place: where an agent's work stands, the record first, today's files second
def place_of(name, run=''):
    """{unit, step, next, worktrees, mrs, handoff} of a board id: from the open unit it claims, else its checkpoint and board row."""
    hits = [(str(c.get('at') or ''), r['unit'], r, k) for r in open_units(skip_lost=True) if not run or r.get('run') == run
            for k, c in r['claims'].items() if name and c.get('name') == name and c.get('state') in ('live', 'restored')]
    _, _, rec, role = max(hits, key=lambda h: h[:2], default=('', '', None, ''))   # a board id comes back: its newest claim
    if rec:
        p, parts = rec.get('place') or {}, [x for x in rec.get('parts') or [] if (x.get('role') or 'work') == 'work']   # a review's parts carry its role
        if role != 'work':   # a review reads the unit, it has no place in it
            return {'unit': rec['unit'], 'step': '', 'next': '', 'worktrees': [], 'mrs': list(p.get('mrs') or []), 'handoff': ''}
        return {'unit': rec['unit'], 'step': str(parts[-1].get('part') or '') if parts else '', 'next': str((rec.get('now') or {}).get('next') or ''),
                'worktrees': [p['worktree']] if p.get('worktree') else [], 'mrs': list(p.get('mrs') or []), 'handoff': ''}
    ck = read_state(checkpoint_file(name, run)) or {}
    steps = [s for s in ck.get('steps') or [] if isinstance(s, dict)]
    rows = [r for f in glob.glob(osp.join(glob.escape(kit_path('board')), '*.json')) for r in [read_state(f) or {}] if r.get('agent') == name and (not run or r.get('run') == run)]
    return {'unit': '', 'step': str(steps[-1].get('step') or '') if steps else '', 'next': str(ck.get('next') or ''),
            'worktrees': list({osp.normcase(osp.abspath(s['dir'])): s['dir'] for s in steps if s.get('dir')}.values()),
            'mrs': [s['evidence'] for s in steps if s.get('step') == 'mr' and s.get('evidence')],
            'handoff': str(max(rows, key=lambda r: str(r.get('beat') or ''), default={}).get('handoffBrief') or '')}
