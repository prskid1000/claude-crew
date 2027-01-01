"""land-jobs: the finish job. An agent hands over a reviewed kit branch and ends; the dashboard server's thread (kick) starts one short process per step (jobstep).
Usage: bossy.py land finish -Agent -Session -Dir <wt> -Sha <full sha> -Review <file> [-Rows <list>:<code>,..] [-After <branch>] [-Wait] | land finish -Drop <branch> [-Agent <the job agent | coordinator>: needed while its tests run]
Steps: tests, board, landing (the train), rows, worktree, ring. The job file is the truth: each step looks first whether its work is done, so any may be killed
and run again; a save by a process whose job moved on writes nothing (Moved). Never a push, a rebase or a code change: only the train pushes.
Exit codes: 0 ok · 1 refused, or -Wait ended stopped · 2 usage · 3 jobstep / -Wait: held, or another process has the job.
Sections: L15-91 record · L94-220 finish · L223-267 holds · L270-524 steps · L527-539 messages · L542-631 server"""
import contextlib, glob, json, os, re, secrets, subprocess, sys, threading, time, types
import os.path as osp

from _kit import jsonio, locks, os_, paths, proc, stops, wake, work
from _kit.gate import dir_tests_running
from bossy.lib import land_train as lt, supervise_report as sr, util


# ---- record: one file per branch, every save a compare
STEPS = ('tests', 'board', 'landing', 'rows', 'worktree', 'ring')
EXPECT = dict(tests=90, board=5, landing=60, rows=5, worktree=5, ring=5)   # minutes until the sweep names it
STARTS, KEEP_DAYS, PAUSE = 5, 7, 60   # starts of one step without a result; done jobs kept; seconds before a second try


class Moved(Exception):
    """The job on disk is not at this process's step any more: it has nothing to say."""


def folder():
    return lt.main_path('land-jobs')


def _name(branch):
    return re.sub(r'[^\w.-]', '-', branch)


def _file(branch):
    return osp.join(folder(), _name(branch) + '.json')


def _write(f, obj):
    os.makedirs(osp.dirname(f), exist_ok=True)
    jsonio.write_atomic(f, json.dumps(obj, indent=1, ensure_ascii=False))


def jobs(*status):
    got = (jsonio.read_json(f) for f in sorted(glob.glob(osp.join(glob.escape(folder()), '*.json'))) if not osp.basename(f).startswith('_'))
    return [j for j in got if isinstance(j, dict) and j.get('id') and (not status or j.get('status') in status)]


def job_of(branch):
    f = _file(branch)
    return (jsonio.read_json(f) if osp.exists(f) else None) or None


def owns(e):
    """An open job rings for this boarded entry (the very head): the train says nothing of its own."""
    j = job_of(e['branch']) if e.get('branch') else None
    return bool(j and j['status'] == 'open' and j['sha'] == e.get('head'))


def busy():
    """(worktrees, branches) of jobs not done: no sweep takes them."""
    js = jobs('open', 'stopped')
    return {j['dir'] for j in js}, {j['branch'] for j in js}


def _put(j, **kw):
    """Save into j's file if it still is where j says, else Moved."""
    f = _file(j['branch'])
    with locks.locked(f):
        now = job_of(j['branch']) or {}
        if [now.get(k) for k in ('id', 'step', 'status')] != [j[k] for k in ('id', 'step', 'status')]:
            raise Moved(j['id'])
        now.update(kw)
        _write(f, now)
    j.clear()
    j.update(now)


def _next(j, step, **kw):
    _put(j, step=step, since=paths.kit_stamp(), starts=0, fails=0, due=0, **kw)


def _mine(jid):
    """`with _mine(id) as ok`: this process alone has the job; the OS frees it when the process dies."""
    @contextlib.contextmanager
    def hold():
        h = locks.os_hold(osp.join(folder(), f'{jid}.lock'))
        try:
            yield h is not None
        finally:
            if h:
                h.close()
    return hold()


# ---- finish: the checks, then the job is written and its agent leaves
def review_problem(file, sha, agent, handover=True):
    """'' = this file is a kit reviewer's own pass of exactly this sha. A gate against slips: whoever forges the file passes it. handover: its board row and
    newest checkpoint too; later the row ages out and the checkpoint is its next review's."""
    r = jsonio.read_json(file) if file and osp.isfile(file) else None
    if not isinstance(r, dict):
        return f"no review file {file or '(-Review <the reviewer file review-<sha>.json>)'}"
    who, base = str(r.get('agent') or ''), osp.normcase(osp.abspath(lt.main_path('agents')))
    if not who or osp.normcase(osp.dirname(osp.abspath(file))) != osp.join(base, osp.normcase(paths.slug(who))):
        return f"the review file is not in its reviewer's work folder ({who or 'it names no agent'})"
    if r.get('role') != 'revy' or r.get('kind') != 'kit' or who == agent:
        return f"not a kit review by somebody else (role {r.get('role')}, kind {r.get('kind')}, agent {who})"
    rows = [b for b in util.read_json_files(lt.main_path('board')) if b.get('agent') == who]
    if (rows or handover) and not any(b.get('type') == 'revy' for b in rows):
        return f'{who} is no revy on the board'
    if r.get('sha') != sha:
        return f"it read {str(r.get('sha'))[:12]}, not {sha[:12]}: review this one"
    bad = [x for x in r.get('findings') or [] if not isinstance(x, dict) or x.get('severity') == 'blocking']
    if r.get('verdict') != 'pass' or bad:
        return f"verdict {r.get('verdict')}, {len(bad)} blocking finding(s)"
    run = r.get('run') if r.get('run') not in (None, '', '-') else f'adhoc-{paths.slug(who)}'   # '-': a reviewer with no run
    ck = jsonio.read_json(osp.join(osp.dirname(file), f"resume-{paths.slug(str(run))}.json")) or jsonio.read_json(osp.join(osp.dirname(file), 'resume.json')) or {}
    seen = [str(s.get('evidence') or '') for s in ck.get('steps') or [] if s.get('step') == 'review'][-1:]
    if handover and (not seen or len(seen[0]) < 9 or not sha.startswith(seen[0])):
        return f"{who}'s last review checkpoint names {seen[0] if seen else 'nothing'}, not {sha[:12]}"
    for f in glob.glob(osp.join(glob.escape(lt.main_path('agents')), '*', f'review-{sha}.json')):
        o = jsonio.read_json(f)
        if isinstance(o, dict) and o.get('verdict') == 'fail' and str(o.get('at') or '') > str(r.get('at') or ''):
            return f"{o.get('agent')} failed this sha later ({f})"
    return ''


def _row_problem(row):
    name, _, code = row.rpartition(':')
    if not name:
        return f'-Rows {row}: <list>:<code>'
    c, out = _kit('kitlib/bossy/kitbag.py', 'state', 'todo', 'show', name, code)
    return '' if not c and out.lstrip().startswith('- [ ]') else f'-Rows {row}: no open row ({out.strip()[:80]})'


def _refusal(agent, session, dir_, br, sha, review, rows):
    if lt.board_session_refusal(agent, session):
        return lt.board_session_refusal(agent, session)
    if os.environ.get('KIT_IMPACT_OK'):
        return "an owner's skip (KIT_IMPACT_OK) goes by land board, not by a job"
    if not br.startswith('kit/') or osp.normcase(paths.main_clone(dir_)) != osp.normcase(lt.main_root()):
        return f"-Dir is on '{br}', not a kit/* worktree of this kit"
    if len(sha) != 40 or lt._git1('rev-parse', 'HEAD', root=dir_) != sha:
        return f"HEAD is {lt._git1('rev-parse', 'HEAD', root=dir_)}, -Sha says {sha or 'nothing'} (all 40 characters)"
    if lt._git('status', '--porcelain', root=dir_)[1]:
        return 'uncommitted or untracked files: crafty.py wt commit, or delete them'
    if lt._git('rev-list', '--merges', 'HEAD', '^origin/main', root=dir_)[1]:
        return lt.MERGED
    return review_problem(review, sha, agent) or next((w for r in rows if (w := _row_problem(r))), '')


def finish(agent='', session='', dir_='', sha='', review='', rows=None, after=None, wait=False):
    """land finish: refuse, or write the job and take its agent off the board."""
    rows, dir_ = [r for r in rows or [] if r], osp.abspath(dir_) if dir_ else ''
    br = lt._git1('rev-parse', '--abbrev-ref', 'HEAD', root=dir_) if dir_ else ''
    j = job_of(br) if br else None
    if not (j and j['status'] == 'open' and j['sha'] == sha):
        why = _refusal(agent, session, dir_, br, sha, review, rows)
        if not why and j and j['status'] == 'open':
            with _mine(j['id']) as free:
                j = job_of(br) or j
                on = j['landed'] or (_result(j) or {}).get('result') == 'LANDED'   # the train's word before the job read it
                why = f"job {j['id']} landed {j['sha'][:12]} and still cleans up: wait for its ring, then a new branch" if on else '' if free else f"job {j['id']} is at work on {j['sha'][:12]}: wait for its ring"
        if not why and not _unboard_other(br, sha):
            why = 'the running train carries another commit of it: wait for its result'
        if why:
            print(f'LAND FINISH REFUSED {br}: {why}')
            return 1
        row, now = work.row(session), paths.kit_stamp()
        j = dict(id=f'{_name(br)}-{sha[:8]}-{secrets.token_hex(2)}', branch=br, sha=sha, agent=agent, session=session, run=str(row.get('run') or ''), tasks=util.item_tasks(row.get('items')),
                 dir=dir_, review=osp.abspath(review), rows=rows, after=[x for x in after or [] if x], status='open', step='tests', at=now, since=now, starts=0, fails=0, reboards=0, due=0, held='',
                 landed='', left=[], stopped='', kept='', ringAt='', rung='')
        j['tried'] = now if _entry(j) else ''   # boarded by hand already: its result counts from now on
        with locks.locked(_file(br)):
            _write(_file(br), j)
        work.note(row, 'handed to job', sha[:12], j['id'], next_=f"nothing: job {j['id']} lands it and rings")
        stay = True
    else:   # a rerun after a kill or a refused leave
        stay = session == j['session'] and work.row(session).get('status') not in (None, 'left')
    if stay and _leave(agent, session):
        print(f'  board leave refused: do what it says, then bossy.py board leave -Session {session}')
    print(f"LAND FINISH {br} {sha[:12]}: job {j['id']} at {j['step']}. End now with your report: no wait, no edit in {j['dir']}; it rings the coordinator once")
    if wait:
        return _run_here(br)
    print(f'  {_server()}')
    return 0


def _unboard_other(br, sha):
    """Take this branch's entry of another commit off the train; False when the running train carries it."""
    def take(s):
        run, old = s.get('run') or {}, [e for e in s.get('boarded') or [] if e.get('branch') == br and e.get('head') != sha]
        if old and br in (run.get('branches') or []) and proc.pid_alive(run.get('pid'), run.get('start')):
            return False
        s['boarded'] = [e for e in s.get('boarded') or [] if e not in old]
        return True
    return lt.train_state(take)


def _leave(agent, session):
    code, out = _kit('kitlib/bossy/bossy.py', 'board', 'leave', '-Agent', agent, '-Session', session)
    print(out.strip()[-600:])
    return code


def drop(branch, agent=''):
    """land finish -Drop: forget the job; branch, worktree and rows stay."""
    j = job_of(branch)
    if not j:
        print(f'no job for {branch}')
        return 1
    with _mine(j['id']) as free:
        if not free and j['step'] == 'tests' and agent in (j['agent'], 'coordinator'):
            _write(_stop_mark(j['id']), {'by': agent, 'at': paths.kit_stamp()})
            print(f"job {j['id']}: its test run ends within seconds and the job is dropped; green areas stay")
            return 0
        if not free or any(e.get('branch') == branch for e in lt.train_state().get('boarded') or []):
            print(f"LAND FINISH REFUSED: job {j['id']} is at work; boarded: bossy.py land unboard -Agent {j['agent']} first; running tests: -Drop with -Agent {j['agent']} or coordinator")
            return 1
        os.remove(_file(branch))
    print(f"dropped job {j['id']}; {j['dir']} stays")
    return 0


# ---- holds: the owner's stop word and the crash ask; steps and server ask only these
def crash_hold(j, once=None):
    """Why this job waits after a crash, '' = it may go on: handed over before the open ask's last cut (also when its own agent ended well), or itself cut
    work. One handed over since is new work: an ask nobody answers does not stop it."""
    from bossy.lib import crash_gate
    once = once or types.SimpleNamespace()
    try:
        if (t := crash_time(once)) and (util.parse_at(j['at']) or t) <= t:
            return f"the crash ask {once.crash_now[0]['id']} is not answered; handed over before that crash"
        known = types.SimpleNamespace(crash_now=(None, once.crash_now[1]))   # no ask: an agent no record names any more was not cut
        return crash_gate.ask_first(j['agent'], j['run'] or crash_gate.NO_RUN, path=j['dir'], branch=j['branch'], once=known)
    except Exception as e:   # noqa: BLE001 (a gate that cannot answer never says yes)
        return f'crash gate failed ({type(e).__name__}: {e})'


def crash_time(once):
    """When the last cut that still waits in the open crash ask was seen, None when no ask is open."""
    from bossy.lib import crash_gate
    o = crash_gate.look(once)[0]
    return max([t for u in o['units'] for m in u['members'] if m['state'] == 'pending' and (t := util.parse_at(m['noticed']))], default=util.now()) if o else None


def waiting(entries):
    """The boarded branches that wait for the crash answer: a held job's, one boarded before the crash by a session that is gone, and what is built on them."""
    if not entries:
        return set()
    once = types.SimpleNamespace()
    try:
        t = crash_time(once)
    except Exception as e:   # noqa: BLE001
        print(f'crash gate failed, the boarded branches wait ({type(e).__name__}: {e})', file=sys.stderr)
        t = util.now()
    early = lambda e: bool(t) and (util.parse_at(e.get('boardedAt') or e.get('at')) or t) <= t and util.holder_alive(work.row(e.get('session'))) is not True
    out = {e['branch'] for e in entries if (crash_hold(job_of(e['branch']), once) if owns(e) else early(e))}
    while more := {e['branch'] for e in entries if set(e.get('after') or []) & out} - out:
        out |= more
    return out


def _held(j):
    try:
        s = stops.stop_for(run=j['run'], agent=j['agent'], task=j['tasks'], branch=[j['branch'], *(lt.carried(j['sha'], j.get('after'), lt.main_root()) if stops.stops() else [])])
    except lt.TrainStop as x:
        return f'a stop is open and {x}: asked again'
    return f"stopped by the owner: {stops.names(s)}" if s else crash_hold(j)


# ---- steps: each -> ('next', step, fields) | ('wait', why) | ('again', why) | ('stop', why)
def step_env():
    """The environment of a step: not its starter's run, agent, owner's words or test settings (KIT_TESTS_SNAPSHOT stays: a test's mark that nothing real starts)."""
    out = {'KIT_IMPACT_OK', 'KIT_DECISION', 'KIT_RUN', 'KIT_AGENT', 'KIT_SESSION', 'KIT_TRANSCRIPT', 'CLAUDE_AGENT', 'CLAUDECODE'}
    return {k: v for k, v in os.environ.items() if k.upper() not in out and not k.upper().startswith('KIT_PARAM_') and (not k.upper().startswith('KIT_TESTS_') or k.upper() == 'KIT_TESTS_SNAPSHOT')}


def _kit(script, *a, timeout=300):
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(lt.main_root(), script), *a], timeout=timeout, cwd=lt.main_root())
    return r.code, (r.out or '') + (r.err or '')


def tests_log(branch):
    return osp.join(lt.main_path('logs'), f'land-job-{_name(branch)}.log')


def _stop_mark(jid):
    return osp.join(folder(), f'{jid}.stop')


def _stoppable(j, done):
    """While the test step runs: a stop mark ends this process's children (the test run); green areas are recorded already."""
    import psutil
    while not done.wait(5):   # flow: ends with the test run
        if osp.exists(_stop_mark(j['id'])):
            for c in psutil.Process().children():
                proc.kill_tree(c.pid)


def _kit_tests(j):
    done = threading.Event()
    if j.get('id'):   # learny ship's run is no job: nothing drops it
        threading.Thread(target=_stoppable, args=(j, done), daemon=True).start()
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(j['dir'], 'kitlib', 'tests', 'kit_tests.py')], timeout=3 * 3600, cwd=j['dir'],   # param-ok: hang bound
                      env={**os.environ, 'KIT_TESTS_LANDING': '1'})   # its runs go first in the test slot queue
    done.set()
    out = (r.out or '') + (r.err or '')
    with contextlib.suppress(OSError), open(tests_log(j['branch']), 'w', encoding='utf-8') as fh:
        fh.write(out)
    return r.code, out


def _moved(j):
    """Why this branch is not what was reviewed any more."""
    if not osp.isdir(j['dir']):
        return f"the worktree {j['dir']} is gone"
    def git(*a):
        code, out = lt._git(*a, root=j['dir'])
        if code:   # a late answer is no moved branch and no clean tree: the step tries again
            raise OSError(f'git {a[0]} exit {code}')
        return out
    if (h := (git('rev-parse', 'HEAD') or [''])[0]) != j['sha']:
        return f"HEAD is {h[:12]}, the job is for {j['sha'][:12]}"
    if d := git('status', '--porcelain'):
        return f"the tree is not clean: {', '.join(d[:3])}"
    if work.row(j['session']).get('takenOverBy'):
        return 'another agent took this work over'
    return (w := review_problem(j['review'], j['sha'], j['agent'], handover=False)) and f'the review: {w}'


def _lines(out, n=5):
    xs = [x.strip() for x in out.splitlines() if x.strip()]
    return ' | '.join(x[:160] for x in ([x for x in xs if re.search(r'\bFAIL|failed|REFUSED|TREE-MOVED|NOT READY', x)] or xs[-n:])[:n])


def board_why(out):
    """land board's refusal whole: the lines after it name the org terms, its end the red areas and the command."""
    xs = [x.strip() for x in out.splitlines() if x.strip()]
    at = next((i for i, x in enumerate(xs) if x.startswith('LAND NOT READY')), None)
    return _lines(out) if at is None else ' | '.join(xs[at:at + 9])


def _dropped(j):
    """land finish -Drop while the test step was at work: the job goes here, whatever the step was about to answer."""
    if osp.exists(_stop_mark(j['id'])):
        with contextlib.suppress(FileNotFoundError):
            os.remove(_file(j['branch']))
            os.remove(_stop_mark(j['id']))
        raise Moved(j['id'])


def _tests(j):
    if why := _moved(j):   # boarded by hand and landed meanwhile: the train moved HEAD
        return ('next', 'board', {}) if _entry(j) or _result(j) else ('stop', why)
    red = lambda: any(lt.lander_red(j['dir'], j['branch'], j['after']))
    while dir_tests_running(j['dir']):   # flow: a run a killed step left behind; it ends or its own limit does
        time.sleep(5)
        _dropped(j)
    if not red():
        return 'next', 'board', {}
    code, out = _kit_tests(j)
    if code in (3, 5) or code == -1:
        return 'again', f'kit_tests exit {code}: {_lines(out)}'
    if code:
        return 'stop', f'kit_tests exit {code}: {_lines(out)}'
    return ('next', 'board', {}) if not red() else ('again', f'kit_tests passed, yet land board would refuse: {_lines(out)}')


def _entry(j):
    return next((e for e in lt.train_state().get('boarded') or [] if e.get('branch') == j['branch'] and e.get('head') == j['sha']), None)


def _result(j):
    """The train's result for this very sha since the job began."""
    return next((x for t in reversed(lt.train_state().get('trains') or []) for x in reversed(t.get('branches') or [])
                 if x.get('branch') == j['branch'] and x.get('head') == j['sha'] and str(x.get('at') or '') >= j['tried']), None) if j.get('tried') else None


def _board(j):
    if _entry(j) or _result(j):
        return 'next', 'landing', {}
    if why := _moved(j):
        return 'stop', why
    if not j.get('tried'):
        _put(j, tried=paths.kit_stamp())   # before it boards: the first result that can be its own
    import io
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        lt.land_board(j['agent'], j['session'], j['dir'], j['branch'], j['after'], False, sha=j['sha'])
    return ('next', 'landing', {}) if _entry(j) or _result(j) else ('stop', board_why(buf.getvalue()))


def _landing(j):
    if _entry(j):
        return 'wait', 'on the train'
    if x := _result(j):
        if x['result'] == 'LANDED':
            return 'next', 'rows', {'landed': x.get('tip') or lt._git1('rev-parse', 'origin/main', root=lt.main_root())}
        if x.get('stop'):   # his stop word took it off the train: held until his start, then from the top
            return 'next', 'tests', {'tried': ''}
        return 'stop', f"BOUNCED: {x.get('why')}"
    lt._git('fetch', '-q', 'origin', root=lt.main_root(), timeout=180)   # param-ok: hang bound
    if lt.on_main({'head': j['sha']}, lt.main_root(), exact=True):
        return 'next', 'rows', {'landed': lt._git1('rev-parse', 'origin/main', root=lt.main_root())}
    return ('next', 'board', {'reboards': j['reboards'] + 1, 'tried': ''}) if j['reboards'] < 1 else ('stop', 'it left the train twice without a result')


def _rows(j):
    for r in j['rows']:
        name, _, code = r.rpartition(':')
        if _kit('kitlib/bossy/kitbag.py', 'state', 'todo', 'show', name, code)[1].lstrip().startswith('- [x]'):
            continue
        c, out = _kit('kitlib/bossy/kitbag.py', 'state', 'todo', 'done', name, code, j['landed'][:12])
        if c:
            return 'again', f'{r}: {_lines(out)}'
    return 'next', 'worktree', {}


def _drop_branch(br):
    from crafty.lib import wt_pool
    gone, why, _ = wt_pool.delete_branch_if_safe(lt.main_root(), br)
    return '' if gone else why


def _gone(br):
    """git says there is no such branch; a git call that failed says nothing."""
    return lt._git('rev-parse', '--verify', '-q', f'refs/heads/{br}', root=lt.main_root())[0] == 1


def _worktree(j):
    d, br, kept = j['dir'], j['branch'], ''
    if osp.isdir(d):
        head = lt._git1('rev-parse', 'HEAD', root=d)
        if head not in (j['sha'], j['landed']) and lt._git('merge-base', '--is-ancestor', head, 'origin/main', root=d)[0]:
            return 'again', f'{d} has commits that did not land ({head[:12]})'
        c, out = _kit('kitlib/crafty/crafty.py', 'wt', 'remove', '-Dir', d, *(['-Session', j['session']] if j['session'] else []))
        if c or osp.isdir(d):
            return 'again', _lines(out)
    if not _gone(br):
        kept = _drop_branch(br)
    return 'next', 'ring', {'kept': kept if kept and not _gone(br) else ''}   # gone after all: the wt remove of a killed step was still at it


def _live_clone():
    n = proc.behind(lt.main_root(), 'origin/main', timeout=60)   # param-ok: hang bound
    return 'live clone current' if n == 0 else f'live clone BEHIND {n}, the sweep pulls it' if n else 'live clone lag unknown'


def _ring_text(j, held=''):
    who = f"({j['agent']}, job {j['id']})"
    if j['stopped']:
        return f"JOB STOPPED {j['branch']} at {j['stopped']} {who}"
    said, codes = [_live_clone()], ','.join(r.rpartition(':')[2] for r in j['rows'])
    if not held:
        left = {x.split(':')[0] for x in j['left']}
        said += [f"worktree gone{', branch kept: ' + j['kept'] if j['kept'] else ''}"] * ('worktree' not in left) + [f'rows {codes}'] * bool(codes and 'rows' not in left)
    return f"LANDED {j['branch']} {j['landed'][:12]}: {', '.join(said)}{'; LEFT: ' + '; '.join(j['left']) if j['left'] else ''}{'; HELD: ' + held if held else ''} {who}"


def _ring(j):
    if not j['rung'] or j['left']:   # he heard of the landing while it was held: again only for what is left
        _say_once(j, 'stopped' if j['stopped'] else 'left' if j['left'] else 'landed', _ring_text(j))
    return 'next', 'ring', {'status': 'stopped' if j['stopped'] else 'done', 'rung': paths.kit_stamp()}


def _say_once(j, what, text):
    if j['ringAt'] == what:
        return
    _send('coordinator', 'red' if j['stopped'] else 'landed', text, f"{j['id']}:{what}")   # its ref: a rerun finds it sent
    _put(j, ringAt=what)   # after the message: cut here and off for a day it rings twice, never not at all


DO = dict(tests=_tests, board=_board, landing=_landing, rows=_rows, worktree=_worktree, ring=_ring)


def jobstep(jid):
    """land jobstep: one step of one job by the one process that has it."""
    with _mine(jid) as ok:
        j = next((x for x in jobs('open') if x['id'] == jid), None) if ok else None
        if not j:
            return 0 if ok else 3
        with contextlib.suppress(Moved):
            return _step(j)
    return 0


def _step(j):
    why = _held(j)
    if j['step'] == 'tests':
        _dropped(j)
    if why:
        if j['landed'] and not j['rung']:
            rest = ', '.join(STEPS[STEPS.index(j['step']):-1])   # none at the ring: it says everything now
            _say_once(j, 'left' if j['left'] and not rest else 'landed', _ring_text(j, f'{rest} ({why})' if rest else ''))
            _put(j, rung=paths.kit_stamp())
        _put(j, held=why, due=time.time() + PAUSE)
        return 3
    if j['held']:
        _put(j, held='', since=paths.kit_stamp())
    if j['starts'] >= STARTS:
        got = 'fail', f'started {STARTS} times without an end'
    else:
        _put(j, starts=j['starts'] + 1)
        try:
            got = DO[j['step']](j)
            if j['step'] == 'tests':
                _dropped(j)
        except Moved:
            raise
        except Exception as e:   # noqa: BLE001 (its output goes nowhere: the job says it)
            if j['step'] == 'tests':
                _dropped(j)
            got = 'again', f'{type(e).__name__}: {e}'
    if got[0] == 'next':
        _next(j, got[1], **got[2])
    elif got[0] == 'wait':
        _put(j, starts=0, due=time.time() + PAUSE)
    elif got[0] == 'again' and not j['fails']:
        _put(j, fails=1, starts=0, due=time.time() + PAUSE)
    elif j['step'] == 'ring':   # nobody to tell it to but the sweep
        _put(j, starts=0, due=time.time() + 10 * PAUSE)
    elif j['landed']:
        _next(j, STEPS[STEPS.index(j['step']) + 1], left=[*j['left'], f"{j['step']}: {got[1]}"])
    else:
        _next(j, 'ring', stopped=f"{j['step']}: {got[1]}")
    return 0


# ---- messages: one per ref
def _inbox(agent, ref=''):
    return [r for r in jsonio.read_jsonl(sr.inbox_file(sr.msg_target(agent))) if not ref or r.get('ref') == ref]


def _send(to, kind, text, ref):
    """One message per ref; cut between the message and its wake: only the wake again."""
    from bossy.lib import board
    had = _inbox(to, ref)
    if not had:
        sr.send_board_msg('land-jobs', to, text, kind if kind in board.MSG_KINDS else 'note', ref)
    elif not had[-1].get('read'):
        wake.post(sr.msg_target(to), 'board-msg', None, f"from land-jobs: {' '.join(text.split())} (ref {ref})", key=sr.msg_key(had[-1]))


# ---- server: the thread's look, -Wait, and what the sweep names
def _argv(j):
    return ['-X', 'utf8', osp.join(lt.main_root(), 'kitlib', 'bossy', 'bossy.py'), 'land', 'jobstep', '-Job', j['id']]


def _spawn(j):
    return os_.start_detached(proc.python_exe(), _argv(j), cwd=lt.main_root(), stdout=subprocess.DEVNULL, breakaway=True, env=step_env())


_STARTED = {}   # job id -> (pid, when): a slow python takes the job's lock 10 to 60 s late


def kick():
    """One look: start a process for each job that can move; the server itself runs no step."""
    for j in jobs('open'):
        if float(j.get('due') or 0) > time.time() or (j['step'] == 'landing' and not j['held'] and _entry(j)):
            continue
        pid, at = _STARTED.get(j['id'], (0, 0))
        if time.time() - at < 90 and proc.pid_alive(pid):   # param-ok: the recorder's start wait (screens.kick)
            continue
        with _mine(j['id']) as free:
            pass
        if free:
            _STARTED[j['id']] = (_spawn(j), time.time())
    old = [_file(j['branch']) for j in jobs('done') if (util.minutes_since(j['since'], util.now()) or 0) > KEEP_DAYS * 1440]
    held = glob.glob(osp.join(glob.escape(folder()), '*.lock'))   # read before the jobs: a new job's lock is never taken for a left one
    ids = {j['id'] for j in jobs()}
    for f in old + [f for f in held if osp.basename(f)[:-5] not in ids]:
        with contextlib.suppress(OSError):   # a lock another process holds stays
            os.remove(f)


def _server():
    if os.environ.get('KIT_SERVE') == '0':
        return 'the server is off (KIT_SERVE=0): land finish again with -Wait runs it here'
    code, out = _kit('kitlib/bossy/kitbag.py', 'serve', 'start')
    return 'the dashboard server runs it' if not code else f'the server does not start ({_lines(out)}): the job stays and the sweep names it; land finish again with -Wait runs it here'


GATE_FIX = 'nobody was asked and it waits until the crash gate answers: bossy.py start -List names the record it cannot read; repair that'


def _gate_broken(why):
    return str(why).startswith('crash gate failed')


def _run_here(br):
    """-Wait: the same step processes, one after the other, in the caller's shell."""
    was = ''
    while (j := job_of(br)) and j['status'] == 'open':   # flow: each step ends, waits or stops the job
        if was != (was := j['held'] or j['step']):
            print(f"  {j['id']}: {was}", flush=True)
        if j['held'] and j['due'] > time.time():
            print('  held: ' + (GATE_FIX if _gate_broken(j['held']) else 'it goes on by itself after his word (the server), or land finish again with -Wait'))
            return 3
        time.sleep(max(1, min(PAUSE, j['due'] - time.time())))
        r = proc.run_exe(proc.python_exe(), _argv(j), timeout=4 * 3600, cwd=lt.main_root(), env=step_env())   # param-ok: hang bound
        if r.code == 3 and not (job_of(br) or {}).get('held'):   # another process has this job: look again later, not each second
            time.sleep(PAUSE / 4)
    print(_ring_text(j) if j else 'the job was dropped')
    return 0 if j and j['status'] == 'done' else 1


def status_lines():
    """land status: every job not on main yet (its tests run before it joins the line)."""
    return [f"JOB {j['branch']} {f'STOPPED at {why[:200]}' if (why := j['stopped']) else j['held'] or 'open at ' + j['step']} ({int(util.minutes_since(j['since']) or 0)} min)" for j in jobs('open', 'stopped')]


def supervise_flags_jobs(at=None):
    """The sweep's lines: a job late at its step, held, or stopped (until a new finish, -Drop, or its branch is gone)."""
    at, out = at or util.now(), []
    for j in jobs('open', 'stopped'):
        m = int(util.minutes_since(j['since'], at) or 0)
        who = {'who': j['agent'], 'age': f'{m} min'}
        if j['status'] == 'stopped':
            if _gone(j['branch']):
                with contextlib.suppress(OSError):
                    os.remove(_file(j['branch']))
                continue
            out.append({'level': 'ACT', 'kind': 'JOB STOPPED', 'what': f"JOB STOPPED {j['branch']} at {j['stopped'][:200]}", 'problem': 'its branch is not on main', **who,
                        'action': f"fix in {j['dir']}, then land finish again, or bossy.py land finish -Drop {j['branch']}"})
        elif why := j['held'] or m > EXPECT[j['step']] and _held(j):   # one on the train starts no step that would say it
            broken = _gate_broken(why)
            out.append({'level': 'ACT' if broken else 'INFO', 'kind': 'JOB HELD', 'what': f"JOB HELD {j['branch']} at {j['step']}: {why}", 'problem': 'held', **who,
                        'action': GATE_FIX if broken else 'Nothing to do: it goes on after his word.'})
        elif m > EXPECT[j['step']]:
            stp = (lt.train_state().get('stopped') or {}).get('why') if j['step'] == 'landing' else ''
            out.append({'level': 'ACT', 'kind': 'JOB LATE', 'what': f"JOB LATE {j['branch']}: {m} min at {j['step']} (expected {EXPECT[j['step']]}){f'; the train is stopped: {stp}' if stp else ''}",
                        'problem': 'the finish job does not move', **who, 'action': f"bossy.py land status; kitbag.py serve status; the job: {_file(j['branch'])}"})
    return out
