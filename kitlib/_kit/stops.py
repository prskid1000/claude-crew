"""Stops (.state/stops.json): the owner's stop words, and the one answer to "may this unit act?" before every write outside the machine.
acting() leaves its mark, then reads the stops; a stop is written, then the marks are read: one of the two always sees the other.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); Stopped = a stop covers the unit: do nothing.
Sections: L17-96 stops · L99-163 units · L166-235 act"""
import contextlib, functools, glob, itertools, json, os, os.path as osp, re

from . import log, proc
from .jsonio import read_json, read_safe, read_state, read_tracking, write_safe
from .locks import locked
from .paths import kit_path, kit_stamp, main_clone

BROKEN = 'broken'   # the id of the stop a broken file stands for
_SEQ = itertools.count()
_MRS = []   # the MRs the running deploy carries (carries_mrs)


# ---- stops: the owner's words, one file for the machine (a kit worktree reads the main clone's)
class Stopped(RuntimeError):
    """The owner stopped this work: nothing was sent."""


def _file():
    return kit_path('stops', kit=main_clone())


def stops():
    """The open stops, oldest first. A broken file, or one missing beside its copy, is a stop of everything: a lost stop never lets work run."""
    d, state = read_safe(_file())
    if state == 'new':
        return []
    out = list((d or {}).get('stops') or [])
    if state != 'ok' and not any(s.get('id') == BROKEN for s in out):
        out.append({'id': BROKEN, 'scope': 'all', 'at': '', 'word': f'{_file()} is broken or missing beside its .bak ({state}): every task counts as stopped'})
    return out


def add_stop(scope, name='', word='', **holds):
    """A new stop, on the disk when this returns -> it. scope: all | run | task; holds: the runs, tasks, agents, branches and mrs it covers."""
    if scope not in ('all', 'run', 'task') or bool(name) == (scope == 'all'):
        raise ValueError(f'a stop is all, or a run or task with its name: {scope!r} {name!r}')
    f = _file()
    os.makedirs(osp.dirname(f), exist_ok=True)
    with locked(f):
        have = stops()
        n = 1 + max([int(m[1]) for s in have if (m := re.fullmatch(r'stop-(\d+)', str(s.get('id'))))] + [int((read_safe(f)[0] or {}).get('last') or 0)])
        s = {'id': f'stop-{n}', 'scope': scope, 'name': str(name), 'at': kit_stamp(), 'word': str(word), **{k: sorted({str(x) for x in v if x}) for k, v in holds.items()}}
        write_safe(f, {'schemaVersion': 1, 'last': n, 'stops': have + [s]})   # a broken file's stand-in becomes a row: only its own start clears it
    return s


def clear_stops(ids):
    """Take these stops away (the owner's start) -> the stops still open. One written meanwhile stays."""
    f, ids = _file(), set(ids)
    with locked(f):
        have = stops()
        if any(s['id'] in ids for s in have):
            write_safe(f, {'schemaVersion': 1, 'last': int((read_safe(f)[0] or {}).get('last') or 0), 'stops': [s for s in have if s['id'] not in ids]})
        return stops()


def note_stop(sid, **fields):
    """Add fields to an open stop (what it took back)."""
    f = _file()
    with locked(f):
        have = stops()
        if any(s['id'] == sid for s in have):
            write_safe(f, {'schemaVersion': 1, 'last': int((read_safe(f)[0] or {}).get('last') or 0), 'stops': [{**s, **fields} if s['id'] == sid else s for s in have]})


STOP_LINE = ("KIT STOP from the coordinator (bossy.py stop: {why}): end your turn now, status stopped, no result and no clean-up. Your files and checkpoint are kept; "
             "pushes, merges and tracker writes are refused. The owner's start brings the work back at its last finished part.")


def names(s):
    """A stop in words: 'stop-3 (run buildy-7, 14:02: <the owner's word>)'."""
    what = 'everything' if s.get('scope') == 'all' else f"{s.get('scope')} {s.get('name')}"
    return f"{s.get('id')} ({what}{', ' + str(s['at'])[11:16] if s.get('at') else ''}{': ' + str(s['word']) if s.get('word') else ''})"


def start_words(s):
    """What the owner types to end this stop (an old pause has a run only)."""
    return 'bossy.py start ' + ('-All' if s.get('scope') == 'all' or s.get('run') == '*' else f"-{str(s.get('scope') or 'run').capitalize()} {s.get('name') or s.get('run')}")


def refusal(s, what=''):
    if s.get('unnamed'):   # which stops are in the way, how other work passes, who lifts them
        return (f"STOPPED: {what + ' not done: ' if what else ''}it names no run or task the kit knows, so it may be the work of {'; '.join(names(x) + ', lifted by ' + start_words(x) for x in s['unnamed'])}. "
                "Other work: set KIT_RUN=<its run> on the command and run it again (a git push: as crafty.py wt push -Dir <worktree>). The stopped work itself: only the owner's word lifts its stop")
    return f"STOPPED: {what + ' not done: ' if what else ''}{names(s)}. Only the owner's word starts it again: {start_words(s)}"


def open_holds():
    """The open stops, and a pause written before stops came (until `start` clears it), as {run ('*' = all), reason, at, state} for the readers."""
    from .status import read_json_files
    old = [p for p in read_json_files(kit_path('pauses', kit=main_clone())) if p.get('state') != 'resumed']
    return old + [{**s, 'run': '*' if s.get('scope') == 'all' else s['name'] if s.get('scope') == 'run' else '', 'reason': s.get('word'), 'state': 'paused', '_file': s.get('id')} for s in stops()]


# ---- units: whose work a call is, from its run, agent, task, branch and MR
def _low(xs):
    return {str(x).lower() for x in xs if x}


def _tasks_in(text):
    from .tracker import task_tag_rx
    rx = task_tag_rx()
    return {m.groupdict().get('id') or m.group(0) for m in re.finditer(rx, str(text))} if rx and text else set()


def _mr_ref(x):
    """An MR's url, 'group/repo!7' or 'repo!7' -> 'repo!7' (a subgroup too)."""
    from .host import norm_ref
    return norm_ref(x).split('/')[-1].lower()


def rows_of(run='', agent=''):
    """Board rows of a run or an agent, left ones too (their work is still the run's)."""
    rows = (read_state(f) or {} for f in glob.glob(osp.join(glob.escape(kit_path('board', kit=main_clone())), '*.json')))
    return [r for r in rows if (run and str(r.get('run') or '').lower() == run.lower()) or (agent and str(r.get('agent') or '').lower() == agent.lower())]


def unit_of(**who):
    """{runs, agents, tasks, branches, mrs} of a call, lower case. Known from the caller: run, agent, task, branch, mr; the rest is looked up:
    the verb's own run and agent, the agent's live board row, the task ids in a branch name, the task an MR is tracked under."""
    call = log.CALL.get('who') or {}
    given = lambda *k: _low(x for n in k for x in (who.get(n) if isinstance(who.get(n), (list, tuple, set)) else [who.get(n)]))
    u = {'runs': given('run', 'runs'), 'agents': given('agent', 'agents'), 'tasks': given('task', 'tasks'), 'branches': given('branch', 'branches'), 'mrs': {_mr_ref(x) for x in given('mr', 'mrs')}}
    if not u['runs'] and not u['agents']:
        u['runs'], u['agents'] = _low([call.get('run') or os.environ.get('KIT_RUN')]), _low([call.get('agent') or os.environ.get('KIT_AGENT')])
        u['tasks'] |= _low([call.get('task')])
    for b in list(u['branches']):
        u['tasks'] |= _low(_tasks_in(b))
        if b.startswith('kit/'):
            u['runs'].add(b[4:])
    if u['mrs']:
        for t, x in (read_tracking() or {}).get('tasks', {}).items():
            if u['mrs'] & {_mr_ref(r) for r in (x or {}).get('mrs') or []}:
                u['tasks'].add(str(t).lower())
    for a in list(u['agents']):
        u['runs'] |= _low(r.get('run') for r in rows_of(agent=a) if r.get('status') != 'left')
    return u


def covers(s, u):
    """True when stop s covers unit u (unit_of)."""
    if s.get('scope') == 'all':
        return True
    held = {k: _low(s.get(k) or []) for k in ('runs', 'agents', 'tasks', 'branches')}
    held['mrs'] = {_mr_ref(x) for x in s.get('mrs') or []}
    held.setdefault({'run': 'runs', 'task': 'tasks'}[s['scope']], set()).add(str(s.get('name') or '').lower())
    return any(held[k] & u[k] for k in held)


def stop_for(**who):
    """The open stop that covers this unit, else None; names no unit while a stop is open: that stop, for nobody can say the write is not its work."""
    rows = stops()
    if not rows:
        return None
    u = unit_of(**who)
    hit = next((s for s in rows if covers(s, u)), None)
    if hit or u['runs'] or u['tasks']:
        return hit
    return {**rows[-1], 'unnamed': rows}


# ---- act: the last check before a write, and what is still on its way
def _marks():
    return kit_path('acting', create=True, kit=main_clone())


@contextlib.contextmanager
def acting(what, **who):
    """with acting('push x', branch=..): Stopped when a stop covers the unit, else the write may go. While it runs `stop` sees it (in_flight)."""
    if _MRS:
        who['mrs'] = [*(who.get('mrs') or []), *_MRS]
    h = proc.holder()
    f = osp.join(_marks(), f'{os.getpid()}-{next(_SEQ)}.json')
    with open(f, 'w', encoding='utf-8') as fh:   # before the read: a stop written from here on sees this mark
        json.dump({'what': what, 'pid': os.getpid(), 'start': proc.pid_start(os.getpid()), 'at': kit_stamp(), 'session': h.get('holderPid'),
                   'who': {k: sorted(map(str, v)) if isinstance(v, (list, tuple, set)) else v for k, v in who.items() if v}}, fh, default=str)
    try:
        if s := stop_for(**who):
            raise Stopped(refusal(s, what))
        yield
    finally:
        with contextlib.suppress(OSError):
            os.remove(f)


def carries_mrs(what):
    """Decorator of a verb(mrs=[..]) that ships MRs on a shared branch or tag: a stop that covers one of them refuses it before it begins (its
    deploy word stays unused) and at each write inside -> 1, the refusal printed."""
    def wrap(f):
        @functools.wraps(f)
        def g(**kw):
            n = len(_MRS)
            _MRS.extend(str(x) for x in kw.get('mrs') or [])
            try:
                if s := stop_for(mrs=list(_MRS)):
                    raise Stopped(refusal(s, what))
                return f(**kw)
            except Stopped as e:
                print(e)
                return 1
            finally:
                del _MRS[n:]
        return g
    return wrap


def in_flight(s):
    """The writes under way in live processes that stop s covers or that name no unit; the marks of dead processes are taken away."""
    out = []
    for f in glob.glob(osp.join(glob.escape(_marks()), '*.json')):
        m = read_json(f)
        pid = int(osp.basename(f).split('-')[0])
        if not proc.pid_alive(pid, (m or {}).get('start') or None):
            with contextlib.suppress(OSError):
                os.remove(f)
            continue
        if not m:   # its writer is between open and write: it reads the stops after this, and finds s
            continue
        u = unit_of(**(m.get('who') or {}))
        if covers(s, u) or not (u['runs'] or u['tasks']):
            out.append({**m, 'file': f})
    return out


def push(d, *args, timeout=300, env=None, **who):
    """The one git push: `git -C d push <args>` unless a stop covers its unit (branch, run, task ..) -> ExeResult, code 1 and STOPPED in err when refused."""
    try:
        with acting(f"push {who.get('what') or who.get('branch') or ' '.join(a for a in args if not a.startswith('-'))}", **{k: v for k, v in who.items() if k != 'what'}):
            return proc.run_exe('git', ['-C', str(d), 'push', *args], timeout=timeout, env=env)
    except Stopped as e:
        return proc.ExeResult(1, '', str(e))
