"""land-train (moved from lib/kit_admin.py): the kit's landing queue and the land train.
Usage: bossy.py land board|take -Agent -Session -Dir [-After b,..] [-Alone] | release -Agent [-Session] | status | conduct | unboard [-Agent] | wait -Branch [-MaxMinutes 55] | finish (lib/land_jobs.py).
Land: `board` puts a ready branch on the train (a detached `land conduct` lands boarded branches together: one build, one test pass, bisect,
one ff push; LANDED / BOUNCED board msgs); `take` = one branch alone (rebase, test, push); the next in line gets a 'LAND HELD' board msg;
`wait` = one background wait for a branch's train result.
Exit codes: 0 ok / land wait LANDED · 1 refused (land board) / land wait BOUNCED · 2 usage · 3 not run: land take queued, land board on
  a stopped train, land wait on a branch never boarded · 4 land wait: still boarded at -MaxMinutes.
Sections: L21-180 land · L183-1107 land train"""
import glob, json, os, re, subprocess, sys, time
import os.path as osp
from typing import Literal

from _kit import cli, fmt, jsonio, locks, notes, paths, proc, stops, wip, work
from _kit.gate import dir_tests_running
from bossy.lib import practice_capture, util
from bossy.lib.kit_admin import (LAND, _blobs, _change_pick, _git, _git1, _map_blind, _red_areas, _with_main, area_recs, branch_receipts, head_passes,
                                 impact_ok_answered, land_line, main_path, main_root, main_touched, push_blobs, receipt_cover, reusable_areas,
                                 sync_mirrors)


# ---- land: the land verb, the queue's updates and waits (land_line and land_gate stay in kit_admin: the pre-push gate reads them)
def update_land(action, agent='', session='', branch='', dir_='', pid=0, at=''):
    """take | release | sweep under the lock; the head of the line holds it; the new holder gets a 'LAND HELD' board msg.
    pid: a process holder (the train conductor: alive = its pid); at: its place in line (the train: its first boarding)."""
    from _kit import gate, leases

    def mine(x):
        return x.get('session') == session if session else x.get('agent') == agent

    def body():
        with locks.locked(gate.lock_file()):
            st = gate.lock_state(land_sweep=True)   # only here: a land entry past its grace is dropped
            gone = gate.take_dropped(LAND)
            hd0, back = st['held'].get(LAND), None
            t0, cap = util.parse_at((hd0 or {}).get('at')), util.fparam('kitTests.landHoldMinutes', 20)
            if t0 and cap > 0 and len(land_line(st)) > 1 and (util.now() - t0).total_seconds() / 60 > cap and not hd0.get('pid') \
                    and not dir_tests_running(str(hd0.get('dir') or '')):   # over the cap with others waiting, no test run of its own: to the line's end
                back = st['held'].pop(LAND)
                back.update(at=paths.kit_stamp(), requeued=int(back.get('requeued') or 0) + 1)
                st['waiting'].append(back)
            if action == 'take' and not [x for x in land_line(st) if mine(x)]:
                me = leases.new_lease(agent, session, pid=pid)
                me.update(seen=paths.kit_stamp(), lock=LAND, holder=agent, branch=branch, dir=dir_)
                if at:
                    me['at'] = at
                st['waiting'].append(me)
            out = [x for x in land_line(st) if mine(x)] if action == 'release' else []
            if action == 'release':
                if st['held'].get(LAND) and mine(st['held'][LAND]):
                    st['held'].pop(LAND)
                st['waiting'] = [w for w in st['waiting'] if not (w.get('lock') == LAND and mine(w))]
            nxt, line = None, land_line(st)
            if line and not st['held'].get(LAND):
                hd = line[0]
                st['waiting'] = [w for w in st['waiting'] if not (w.get('lock') == LAND and w.get('session') == hd.get('session'))]
                hd['at'] = paths.kit_stamp()
                st['held'][LAND] = nxt = hd
            gate.save_lock_state(st)
            return dict(line=land_line(st), next=nxt, out=out, gone=gone, back=back)
    r = _with_main(body)
    from bossy.lib import supervise_report
    if r['back'] and not mine(r['back']):
        try:
            supervise_report.send_board_msg(agent or 'supervise', r['back'].get('holder'),
                                                                    f"LAND REQUEUED ({r['back'].get('branch')}): held over kitTests.landHoldMinutes with others waiting; you are last in line: no push, wait for LAND HELD", 'hold', 'kit-land')
        except Exception as e:
            print(f"land: {r['back'].get('holder')} not messaged ({e})", file=sys.stderr)
    for o in r['out'] + r['gone']:
        leases.write_lease_log('release', 'land', LAND, dict(agent=o.get('holder'), session=o.get('session'), branch=o.get('branch'), at=o.get('at'), seen=o.get('seen')),
                               'reclaim: quiet past idle.graceMinutes' if o in r['gone'] else '')
    n = r['next']
    if n:
        leases.write_lease_log('acquire', 'land', LAND, dict(agent=n.get('holder'), session=n.get('session'), branch=n.get('branch'), at=n.get('at')))
        if not mine(n) and n.get('holder') != TRAIN_AGENT:   # wake the next in line: it waits for this message (the conductor polls)
            try:
                supervise_report.send_board_msg(agent or 'supervise', n.get('holder'),
                                                                        f"LAND HELD: your turn ({n.get('branch')}): rebase on origin/main, kit-tests once, push, then bossy.py land release -Agent {n.get('holder')}", 'hold', 'kit-land')
            except Exception as e:
                print(f"land: {n.get('holder')} not messaged ({e}): it sees HELD on its next land take", file=sys.stderr)
    return r['line']


MERGED = 'a merge commit in the branch: rebase it linear'


def board_session_refusal(agent, session):
    """'' when -Session is the agent's board SESSION (or the board names none for it); else the refusal naming the valid one
    (tidy-23: a CLI session id s21720 was taken, board beat failed, the hold was reclaimed)."""
    from _kit import status
    rows = [x for x in status.read_json_files(paths.kit_path('board')) if str(x.get('agent') or '') == agent and x.get('status') != 'left']
    own = work.row(session)
    if own.get('takenOverBy') and own.get('unit'):
        return f"land: {own.get('agent')} was replaced by session {own['takenOverBy']}: stop, it goes on with this work"
    if not rows or any(str(x.get('session') or '') == session for x in rows):
        return ''
    return f"land: -Session {session} is not {agent}'s board session: pass -Session {rows[-1].get('session')} (board join printed SESSION)"


def land_wait(branch, max_minutes):
    """land wait: one background wait for a boarded branch's train result -> 0 LANDED, 1 BOUNCED, 3 not boarded and no result, 4 still boarded at the cap."""
    from _kit.os_ import wait_change
    br = branch if branch.startswith('kit/') else f'kit/{branch}'
    since = min((str(e.get('at') or '') for e in train_state().get('boarded') or [] if e.get('branch') == br), default=None)
    if since is None:   # not boarded now: nothing to wait for (an older result is not this board's)
        print(f'LAND NOT BOARDED {br}: bossy.py land board -Agent <id> -Session <s> -Dir <wt> first; land status lists past results')
        return 3

    def done():   # train_record drops the boarded entry and writes its result in one locked write
        s = train_state()
        if any(e.get('branch') == br for e in s.get('boarded') or []):
            return None
        return next((x for t in reversed(s.get('trains') or []) for x in reversed(t.get('branches') or [])
                     if x.get('branch') == br and str(x.get('at') or '') >= since), None) or {'result': ''}
    got = wait_change(done, [osp.dirname(train_file())], max_minutes * 60, 10)
    if not got:
        print(f"LAND WAITING {br}: still boarded after {max_minutes:g} min; bossy.py land status names the train's phase, then rerun land wait")
        return 4
    if not got.get('result'):
        print(f'LAND NOT BOARDED {br}: no train result; bossy.py land board -Agent <id> -Session <s> -Dir <wt> first')
        return 3
    print(f"{got['result']} {br} {got.get('sha') or got.get('why') or ''}".rstrip())
    return 0 if got['result'] == 'LANDED' else 1


def land(action: Literal['board', 'take', 'release', 'status', 'conduct', 'unboard', 'wait', 'finish', 'jobstep'], *, agent='', session='', dir_='', after: list = None,
         alone: bool = False, text='', branch='', max_minutes: float = 55, sha='', review='', rows: list = None, wait: bool = False, drop='', job=''):
    """Coordinate `bossy.py land` lock and train queue actions."""
    if action in ('finish', 'jobstep'):   # the finish job: lib/land_jobs.py
        from bossy.lib import land_jobs
        if action == 'jobstep':
            return land_jobs.jobstep(job)
        if drop:
            return land_jobs.drop(drop, agent)
        if not (agent and session and dir_ and sha and review):
            use = ('usage: bossy.py land finish -Agent <RUN-ID> -Session <board session> -Dir <kit worktree> -Sha <full sha> -Review <file> [-Rows <list>:<code>,..] [-After <branch>] [-Wait]'
                   ' | land finish -Drop <branch> [-Agent <the job agent | coordinator>: needed while its tests run]')
            return cli.stop(use) if agent or session or dir_ or sha or review or rows or after or wait else print(use)   # bare: its flags, as kit-admin "Before every push" asks
        return land_jobs.finish(agent, session, dir_, sha, review, rows, after, wait)
    if action == 'wait':
        return land_wait(branch, max_minutes) if branch else cli.stop('usage: bossy.py land wait -Branch <kit/branch> [-MaxMinutes 55] [-Agent <RUN-ID>]')
    if action in ('take', 'board') and not (agent and session and dir_):
        cli.stop('usage: bossy.py land board|take -Agent <RUN-ID> -Session <board session> -Dir <kit worktree> [-After <branch,..>] [-Alone]'
                 " | release -Agent <RUN-ID> [-Session <s>] | status | conduct | unboard [-Agent <RUN-ID> -Text '<why>'] | wait -Branch <b> [-MaxMinutes 55]")
    if action in ('take', 'board') and (why := board_session_refusal(agent, session)):
        cli.stop(why)
    if action == 'unboard':
        return land_unboard(agent, text)
    if action == 'conduct' and not os.environ.get(CONDUCTOR_ENV):   # by hand: detached, never in the caller's shell
        return conduct_detached()
    if action == 'release' and not agent:
        cli.stop('usage: bossy.py land release -Agent <RUN-ID> [-Session <board session>]')
    br = _git1('rev-parse', '--abbrev-ref', 'HEAD', root=dir_) if dir_ else ''
    if action in ('take', 'board') and not br.startswith('kit/'):
        cli.stop(f"land {action}: -Dir is on '{br}', not a kit/* branch")
    if action == 'board':
        return land_board(agent, session, dir_, br, after or [], alone)
    if action == 'conduct':
        return conduct()
    if action == 'status':
        from _kit import gate
        line = _with_main(lambda: land_line(gate.lock_state()))
    else:
        line = update_land(action, agent, session, br, dir_)

    def fmt(x, i):
        return f"{f'#{i + 1} waiting' if i else 'HELD'} {x.get('holder')} {x.get('branch')} since {util.hhmm(x.get('at'))}"
    if action == 'take':
        pos = next((i for i, x in enumerate(line) if x.get('session') == session), 0)
        if not pos:
            print(f'LAND HELD {br}: rebase on origin/main, kit-tests once, push, then: bossy.py land release -Agent {agent} -Session {session}')
            return 0
        print(f"LAND QUEUED #{pos + 1} behind {fmt(line[0], 0)}: keep working (review, docs, revy); no rebase or kit-tests until a board msg 'LAND HELD'"
              ' tells you (it arrives with your next tool call or board beat; never poll land status)')
        return 3
    if action == 'release':
        print(f"LAND released by {agent}; {f'next: {fmt(line[0], 0)} (board msg sent)' if line else 'the line is empty'}")
        return 0
    from bossy.lib import land_jobs
    util.emit(([fmt(x, i) for i, x in enumerate(line)] or ['LAND free: nobody in line']) + land_jobs.status_lines() + train_lines())
    return 0


# ---- land train: boarded branches land together: one build, one test pass of the red areas, bisect on failure, one ff push
TRAIN_AGENT, TRAIN_BRANCH = 'land-train', 'kit/train'


def train_file():
    from _kit import gate
    return osp.join(osp.dirname(_with_main(gate.lock_file)), 'land-train.json')


def train_state(fn=None):
    """Read or lock-update `land-train.json` `{boarded, run, stopped, trains}`."""
    f = train_file()
    if fn is None:
        s = jsonio.read_json(f) if osp.exists(f) else None
        return s if isinstance(s, dict) else {}
    with locks.locked(f):
        s = jsonio.read_json(f) if osp.exists(f) else None
        s = s if isinstance(s, dict) else {}
        r = fn(s)
        jsonio.write_atomic(f, json.dumps(s, indent=1))
    return r


def train_order(entries):
    """Order boarded train entries by dependency edges (-After) and boarding timestamp."""
    left, out = sorted(entries, key=lambda e: str(e.get('at') or '')), []
    names = {e.get('branch') for e in left}
    while left:
        done = {e.get('branch') for e in out}
        e = next((x for x in left if all(d in done or d not in names for d in x.get('after') or [])), left[0])
        out.append(e)
        left.remove(e)
    return out


def riding(entries):
    """The boarded entries that may ride now: after a crash some wait for the owner's answer (land_jobs.waiting)."""
    from bossy.lib import land_jobs
    held = land_jobs.waiting(entries)
    return [e for e in entries if e.get('branch') not in held]


def next_train(entries):
    """The next train: an -Alone entry rides first and by itself (a split or rename), else every boarded entry in train order."""
    order = train_order(entries)
    alone = [e for e in order if e.get('alone') or e.get('impactOk')]   # an owner skip covers its own files only: never one push with others
    return alone[:1] or order


def train_bisect(kept, failed, touches, retest):
    """Find-KitTrainCulprit: the branch whose commits make the failed areas fail. Suspects = kept entries touching a failed area
    (touches(e) -> areas); binary search on suspect prefixes (the others always in); retest(entries, areas) -> areas still failing.
    None: the suspects-free train fails too (main red or a test no branch touches): nobody is bounced."""
    sus = [e for e in kept if set(touches(e)) & set(failed)]
    base = [e for e in kept if e not in sus]
    if not sus:
        return None
    lo, hi = 0, len(sus)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if retest([e for e in kept if e in base or e in sus[:mid]], failed):
            hi = mid
        else:
            lo = mid
    if hi == 1 and retest(base, failed):   # the first suspect blamed: prove the train without it passes
        return None
    return sus[hi - 1]


def land_waiting(agent='', session=''):
    """Return True if agent/session is currently queued/boarded on land, else the stamp of its last completed land wait (or '')."""
    from _kit import gate

    def hit(x):
        return x.get('session') == session if session else bool(agent) and x.get('agent') == agent
    try:
        st = _with_main(gate.lock_state)
    except Exception:
        st = {}
    s = train_state()
    if any(hit(x) for x in [w for w in st.get('waiting') or [] if w.get('lock') == LAND] + ([] if s.get('stopped') and not s['stopped'].get('transient') else list(s.get('boarded') or []))):
        return True
    h = (st.get('held') or {}).get(LAND)
    ends = [str(h.get('at') or '')] if h and hit(h) else []
    ends += [str(x.get('at') or '') for t in s.get('trains') or [] for x in t.get('branches') or [] if hit(x)]
    return max(ends) if ends else ''


def land_busy():
    """(dirs, branches) the train and the finish jobs own: boarded worktrees and branches, and the train worktree while its conductor lives (orphan sweep skips them)."""
    s = train_state()
    b = list(s.get('boarded') or [])
    dirs = {osp.normcase(osp.abspath(e['dir'])) for e in b if e.get('dir')}
    brs = {e.get('branch') for e in b} | ({TRAIN_BRANCH} if b else set())
    from bossy.lib import land_jobs
    jd, jb = land_jobs.busy()
    dirs, brs = dirs | {osp.normcase(osp.abspath(d)) for d in jd}, brs | jb
    if proc.pid_alive((s.get('run') or {}).get('pid'), (s.get('run') or {}).get('start')):
        dirs.add(osp.normcase(osp.abspath(train_dir())))
        brs.add(TRAIN_BRANCH)
    return dirs, brs


def train_dir():
    return osp.join(paths.wt_kit_root(main_root()), 'land-train-' + osp.basename(main_root()))


def train_lines():
    """Format current land-train conductor status, boarded queue, and recent landed/bounced results."""
    s = train_state()
    out, r = [], s.get('run') or {}
    if s.get('stopped'):
        out.append(f"TRAIN STOPPED {util.hhmm(s['stopped'].get('at'))}: {s['stopped'].get('why')} (fix main, then bossy.py land conduct; a stale BOARDED entry: land unboard [-Agent])")
    if r and proc.pid_alive(r.get('pid'), r.get('start')):
        pa = util.parse_at(r.get('phaseAt')) if r.get('phaseAt') else None   # a silent phase shows its age (a 45 min hang looked like a fresh one)
        out.append(f"TRAIN running since {util.hhmm(r.get('at'))}: {r.get('phase')}" + (f" ({round((util.now() - pa).total_seconds() / 60)} min)" if pa else '')
                   + f": {', '.join(r.get('branches') or [])}")
    go = {e.get('branch') for e in riding(s.get('boarded') or [])}
    out += [f"BOARDED #{i + 1} {e.get('agent')} {e.get('branch')} {str(e.get('head'))[:8]} since {util.hhmm(e.get('at'))}" + ('' if e.get('branch') in go else ' (waits for the crash answer)')
            for i, e in enumerate(train_order(s.get('boarded') or []))]
    seen, res = {e.get('branch') for e in s.get('boarded') or []}, []
    for t in reversed((s.get('trains') or [])[-3:]):   # one line per branch, the newest: a wait on its branch never wakes on an older result (learny-5 p1)
        for x in t.get('branches') or []:
            if x.get('branch') not in seen:
                seen.add(x.get('branch'))
                res.append(f"{x.get('result')} {x.get('branch')} {x.get('sha') or x.get('why') or ''}"
                           + (f" (author run reused: {fmt.names(x['reused'])})" if x.get('reused') else '')
                           + f" ({util.hhmm(t.get('at'))}, {t.get('minutes')} min)")
    return out + res[::-1]


def lander_red(dir_, br, after=()):
    """(red areas, files without a receipt) of the worktree's HEAD: what its own pre-push would ask before a solo push. -After producers:
    only the files of the branch's own commits (a boarded producer's commits passed its own land board)."""
    mb = _git1('merge-base', 'HEAD', 'origin/main', root=dir_)
    boarded = {x.get('branch'): x.get('head') for x in train_state().get('boarded') or []}
    heads = [boarded[b] for b in after if b and boarded.get(b)]   # a boarded producer's head (train_build drops the same commits); else the full diff
    if mb and heads:
        pf = sorted(set(_git('-c', 'core.quotepath=off', 'log', '--format=', '--name-only', '--no-renames', 'HEAD', f'^{mb}', *[f'^{h}' for h in heads], root=dir_)[1]))
    else:
        pf = _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', mb, 'HEAD', root=dir_)[1] if mb else []
    pb = {f: '' for f in pf} | _blobs('HEAD', pf, dir_)
    if not pf:
        return [], ['(nothing ahead of origin/main)']
    _, need, f_area, miss = receipt_cover(br, pb)
    tree = _git1('rev-parse', 'HEAD^{tree}', root=dir_)
    red = _red_areas(dir_, need, f_area, tree) if need else []
    if red:   # kit_tests.py reuses a pass for an area the tree's changes do not touch: the same rule lets the train board it
        ok = reusable_areas(dir_, red, tree, br)
        red = [a for a in red if a not in ok]
    return red, miss


def land_wait_line(br):
    """The line land board prints before its checks: who holds kit-land and what the train does (a call never sits silent)."""
    from _kit import gate, locks
    hd = (_with_main(lambda: land_line(gate.lock_state())) or [None])[0]
    r = train_state().get('run') or {}
    who = f"kit-land held by {hd.get('holder')} ({hd.get('branch')}) since {util.hhmm(hd.get('at'))}" if hd else 'kit-land free'
    run = f"; train {r.get('phase')}" if proc.pid_alive(r.get('pid'), r.get('start')) else ''
    busy = '; land-train.json locked by another process' if locks.lock_held(train_file()) else ''
    return f'LAND WAITING {br}: checking impact receipts and green areas; {who}{run}{busy}'


def land_board(agent, session, dir_, br, after, alone, sha=''):
    """Board a clean, green-tested, reviewed kit/* branch onto the land train and start conductor if idle. sha: board this commit or nothing."""
    if _git('status', '--porcelain', '-uno', root=dir_)[1]:
        print(f'LAND NOT READY {br}: uncommitted changes: crafty.py wt commit first')
        return 1
    if _git('rev-list', '--merges', 'HEAD', '^origin/main', root=dir_)[1]:
        print(f'LAND NOT READY {br}: {MERGED}, then land board again')
        return 1
    print(land_wait_line(br), flush=True)
    mb = _git1('merge-base', 'HEAD', 'origin/main', root=dir_)
    terms = notes.push_terms()
    code, revs = _git('rev-list', f'{mb}..HEAD', root=dir_) if mb else (1, [])
    org = notes.commit_org_terms(revs, terms, root=dir_)
    late = ['git gave no commit list'] if code else [h for h in org if 'was not searched' in h]
    if late:   # a failed or hung git is no clean commit, and none to reword
        print(f'LAND NOT READY {br}: git did not answer, land board again:', *late[:6], sep='\n  ')
        return 1
    if org:   # the train's push would refuse it (pre-push ORG TERM): refused here, before it boards
        print(f'LAND NOT READY {br}: {len(org)} org term(s) in its commits (the pre-push gate refuses them):', *org[:6], sep='\n  ')
        print('Remove them (reword or squash the commits), then land board again')
        return 1
    ok = os.environ.get('KIT_IMPACT_OK', '')   # the owner's skip rides with the entry: the train's push carries it (impact_gate)
    if ok and not impact_ok_answered(ok):
        print(f'LAND NOT READY {br}: KIT_IMPACT_OK={ok} names no answered owner decision (bossy.py decide ask, the owner answers)')
        return 1
    red, miss = ([], [] if mb and _git1('rev-list', '--count', f'{mb}..HEAD', root=dir_) not in ('', '0') else ['(nothing ahead of origin/main)']) if ok \
        else lander_red(dir_, br, after)
    if miss or red:
        print(f"LAND NOT READY {br}: {f'no impact receipt for {len(miss)} file(s) ({chr(44).join(miss[:4])})' if miss else ''}"
              f"{'; ' if miss and red else ''}{f'area(s) {chr(44).join(red)} not green on HEAD' if red else ''}: "
              f'python -X utf8 {dir_}/kitlib/tests/kit_tests.py (its pick) on the committed HEAD, then land board again')
        return 1
    head = _git1('rev-parse', 'HEAD', root=dir_)
    if sha and head != sha:
        print(f'LAND NOT READY {br}: HEAD is {head[:12]}, not {sha[:12]}')
        return 1
    if not reviewed(head, agent):
        print(f'LAND NOT READY {br}: no kit review file passes {head[:12]} (land finish refuses it too): get a revy review of this sha, then land board again')
        return 1
    e = dict(agent=agent, session=session, branch=br, dir=osp.abspath(dir_), head=head, after=[x for x in after if x], alone=bool(alone),
             at=paths.kit_stamp(), boardedAt=paths.kit_stamp(), run=os.environ.get('KIT_RUN', ''), **({'impactOk': ok} if ok else {}))

    def put(s):
        b = [x for x in s.get('boarded') or [] if x.get('branch') != br]
        old = next((x for x in s.get('boarded') or [] if x.get('branch') == br), None)
        if old:
            e['at'] = old.get('at') or e['at']   # a re-board keeps its place
        s['boarded'] = b + [e]
        return [x.get('branch') for x in train_order(s['boarded'])].index(br) + 1
    pos = train_state(put)
    row = work.caller(session=session)
    if work.note(row, 'land board', head[:12], br, next_=f'bossy.py land wait -Branch {br} -Agent {agent} (background): 0 LANDED, 1 BOUNCED', revive=False):
        work.note_kit(row['unit'], 'land board', head[:12], br)   # its agent ended meanwhile: the next one's key stays good, and it sees the part
    if [x for x in update_land('status') if x.get('session') == session]:   # leave the solo line: the train holds the lock for it
        update_land('release', agent, session)
    started = ensure_conductor()
    stp = train_state().get('stopped')
    if stp:
        print(f"LAND BOARDED #{pos} {br} {head[:8]} on a STOPPED train ({stp.get('why')}): tell the coordinator; your wait counts as step time until it runs")
        return 3
    print(f'LAND BOARDED #{pos} {br} {head[:8]}{started}: the train lands it; leave this worktree as is. End your turn or keep working elsewhere:'
          ' a board msg brings LANDED <sha> (then crafty.py wt remove -Session <yours>) or BOUNCED <why> (fix, test, land board again); land status shows the train')
    print(f'  wait: bossy.py land wait -Branch {br} -Agent {agent} (0 LANDED,'
          ' 1 BOUNCED, 4 cap); no Monitor or poll')
    return 0


def reviewed(sha, agent):
    """A kit review file that passes exactly this sha (land_jobs.review_problem)."""
    from bossy.lib import land_jobs
    return any(not land_jobs.review_problem(f, sha, agent, handover=False) for f in glob.glob(osp.join(glob.escape(main_path('agents')), '*', f'review-{sha}.json')))


def _holds(on, sha, files, root):
    """True: picking commit sha on commit `on` would change none of these files, Sections map line numbers aside. Not read, or a conflict: False."""
    def tree(ref):
        c, out = _git('-c', 'core.quotepath=off', 'ls-tree', '-r', ref, root=root)
        return None if c else {f: a.split() for a, f in (x.split(chr(9), 1) for x in out)}   # file -> [mode, kind, blob]

    def raw(*a, put=None):   # bytes: a text read hides CR and the end of the file
        r = subprocess.run(['git', '-C', root, *a], input=put, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)   # param-ok: hang bound
        return None if r.returncode else r.stdout

    def blind(i):
        b = raw('cat-file', 'blob', i)
        b = None if b is None else raw('hash-object', '-w', '--stdin', put=_map_blind(b.decode('utf-8', 'surrogateescape')).encode('utf-8', 'surrogateescape'))
        return (b or b'').decode().strip()   # '': not read, the merge fails

    def same(ids):   # the merge of base -> theirs into ours is ours, byte for byte
        r = proc.git(root, 'merge-file', '-q', '--object-id', *ids)
        return not r.code and r.out.strip() == ids[0] != ''
    trees = [tree(x) for x in (on, f'{sha}^', sha)]
    if None in trees:
        return False
    for ours, base, theirs in ([t.get(f) for t in trees] for f in files):
        if ours == theirs:
            continue
        if not (ours and base and theirs) or ours[0] != theirs[0]:   # added, deleted, another file mode
            return False
        ids = [x[2] for x in (ours, base, theirs)]
        if not same(ids) and not same([blind(x) for x in ids]):
            return False
    return True


def on_main(e, root, exact=False):
    """True: every commit of the boarded entry is on origin/main already: same patch; or, not exact, its main sha: re-made by a rebase onto a moved main,
    a commit since the merge-base with the same subject and files that holds all of it (an older version does not). exact: a job's sha."""
    h = e.get('head')
    if not h or _git('cat-file', '-e', f'{h}^{{commit}}', root=root)[0]:
        return False
    if not _git('merge-base', '--is-ancestor', h, 'origin/main', root=root)[0]:
        return True
    c, out = _git('cherry', 'origin/main', h, root=root)
    patch = not c and bool(out) and all(x.startswith('-') for x in out)   # git cherry ignores whitespace and merge commits: only a hint
    if exact and not patch or _git('rev-list', '--merges', f'origin/main..{h}', root=root) != (0, []):
        return False
    base = _git1('merge-base', h, 'origin/main', root=root)

    def commits(ref):
        rows = []   # newest first
        for ln in _git('-c', 'core.quotepath=off', 'log', '--no-merges', '--format=@@%H %s', '--name-only', '--no-renames', f'{base}..{ref}', root=root)[1] if base else []:
            if ln.startswith('@@'):
                rows.append([ln[2:], set()])
            elif rows:
                rows[-1][1].add(ln.strip())
        return [(*s.partition(' ')[::2], f) for s, f in rows]

    mine, main = commits(h), commits('origin/main')
    def state(s):   # (the change, whether this subject leaves it taken back)
        n = 0
        while m := re.fullmatch(r'(Revert|Reapply) "(.*)"', s):   # flow: one nested subject per turn
            n, s = n + (m[1] == 'Revert'), m[2]
        return s, n % 2
    for c, p in dict(state(s) for _, s, _f in reversed(mine)).items():   # the branch's newest word per change against main's newest
        if next((q for _m, x, _g in main for k, q in [state(x)] if k == c), p) != p:
            return False
    same = [next((m for m, *key in main if (key == [s, f] or patch and key[1] == f) and _holds(m, sha, f, root)), '') for sha, s, f in mine]
    return bool(same) and all(same) and (patch or same[0])


def drop_landed():
    """Remove boarded entries whose commits are on origin/main; -> the dropped entries."""
    from bossy.lib import land_jobs
    root = main_root()
    _git('fetch', '-q', 'origin', root=root, timeout=180)   # param-ok: hang bound
    gone = [(e, at) for e in train_state().get('boarded') or [] if (at := on_main(e, root, exact=land_jobs.owns(e)))]
    tid = paths.kit_stamp()
    for e, at in gone:   # a LANDED row: a land wait on it ends LANDED, never NOT BOARDED
        train_record(tid, util.now(), e, result='LANDED', sha=str(e.get('head') or '')[:12], why='already on origin/main' + (f' as {at[:12]}' if at is not True else ''))
    return [e for e, _ in gone]


def land_unboard(agent='', why=''):
    """land unboard: -Agent drops that agent's entries (each a BOUNCED line with the why, its owner messaged); none drops entries
    already on origin/main. An empty train loses its stop."""
    gone = drop_landed()
    if agent:
        r = train_state().get('run') or {}
        live = set(r.get('branches') or []) if proc.pid_alive(r.get('pid'), r.get('start')) else set()   # the running train pushes its own list

        def take(s):
            out = [x for x in s.get('boarded') or [] if x.get('agent') == agent and x.get('branch') not in live]
            s['boarded'] = [x for x in s.get('boarded') or [] if x not in out]
            return out
        took, tid = train_state(take), paths.kit_stamp()
        for e in took:   # never silent: land status and the owner see who dropped it and why
            msg = f"unboarded by land unboard -Agent {agent} ({why or 'no -Text given'}): fix, rebase on origin/main, land board again"
            train_record(tid, util.now(), e, result='BOUNCED', why=msg)
            _notify(e, f"BOUNCED {e.get('branch')}: {msg}", 'red')
        gone += took
        for x in [x for x in train_state().get('boarded') or [] if x.get('agent') == agent]:
            print(f"LAND BUSY {x.get('branch')}: in the running train ({r.get('phase')}); unboard after it ends")
    cleared = train_state(lambda s: bool(s.pop('stopped', None)) if not s.get('boarded') else False)
    for e in gone:
        print(f"LAND UNBOARDED {e.get('branch')} {str(e.get('head'))[:8]} ({e.get('agent')})")
    print(f"{len(gone)} unboarded{'; train stop cleared (nothing boarded)' if cleared else ''}")
    return 0


def ensure_conductor():
    """Ensure detached `land conduct` conductor process is running unless train is stopped or empty."""
    s = train_state()
    r, stp = s.get('run') or {}, s.get('stopped') or {}
    t_stop = util.parse_at(stp.get('at'))
    held = stp and not (stp.get('transient') and t_stop and (util.now() - t_stop).total_seconds() > util.fparam('kitTests.trainNetRetryMinutes') * 60)   # a network stop resumes by itself
    if os.environ.get('KIT_TESTS_SNAPSHOT') or held or not s.get('boarded') or proc.pid_alive(r.get('pid'), r.get('start')) or not riding(s['boarded']):
        return ''
    lf = osp.join(main_path('logs'), 'land-train.log')
    os.makedirs(osp.dirname(lf), exist_ok=True)
    cmd = [proc.python_exe(), '-X', 'utf8', osp.join(main_root(), 'kitlib', 'bossy', 'bossy.py'), 'land', 'conduct']
    with open(lf, 'a', encoding='utf-8') as log_fh:
        for brk in ([subprocess.CREATE_BREAKAWAY_FROM_JOB] if os.name == 'nt' else []) + [0]:   # out of the caller's job: outlives its shell
            try:
                proc.spawn_hidden(cmd, group=os.name != 'nt', extra=brk, cwd=main_root(), stdin=subprocess.DEVNULL, stdout=log_fh,
                                  stderr=subprocess.STDOUT, env={**{k: v for k, v in os.environ.items() if k not in ('KIT_RUN', 'KIT_AGENT', 'CLAUDE_AGENT', 'KIT_TRANSCRIPT')}, CONDUCTOR_ENV: '1'})   # it lands for everyone, not for the run that boarded first
                break
            except OSError:   # a job that forbids breakaway
                continue
        else:
            train_state(lambda s: s.update(stopped=dict(at=paths.kit_stamp(), why=f'conductor NOT started: spawn failed, see {lf}', transient=True)))
            return ''
    return ' (conductor started)'


CONDUCTOR_ENV = 'KIT_LAND_CONDUCTOR'   # set on the detached conductor only: a hand-run `land conduct` starts one instead


def conduct_detached():
    """bossy.py land conduct by hand ('fix, then land conduct'): clear the stop, start the detached conductor (its output goes to
    land-train.log, it outlives the caller's capped shell); a live one is left alone."""
    r = train_state().get('run') or {}
    if proc.pid_alive(r.get('pid'), r.get('start')):
        print(f"LAND CONDUCTOR running (pid {r.get('pid')}, {r.get('phase')}): land status shows it")
        return 0
    stp = train_state(lambda s: s.pop('stopped', None)) or {}
    started = ensure_conductor()
    cleared = f" (cleared stop: {stp.get('why')})" if stp else ''
    why = (train_state().get('stopped') or {}).get('why')
    print(f"LAND CONDUCTOR{started or ': ' + (why or 'nothing boarded')}{cleared}; log {osp.join(main_path('logs'), 'land-train.log')}")
    return 0


def _say(*a):
    print(paths.kit_stamp(), *a, flush=True)


def _phase(p, branches=None):
    def put(s):
        r = s.setdefault('run', {})
        if r.get('phase') != p or not r.get('phaseAt'):   # the 20 s kit-land poll re-sets the same phase: keep its age
            r.update(phase=p, phaseAt=paths.kit_stamp())
        if branches is not None:
            s['run']['branches'] = branches
    train_state(put)
    _say('phase', p)


def _notify(e, text, kind='note'):
    """To the branch's agent and the coordinator; kind: the coordinator's (a note does not ring there)."""
    from bossy.lib import land_jobs, supervise_report
    if land_jobs.owns(e):   # its job rings once, with everything
        return
    send = supervise_report.send_board_msg
    for to in dict.fromkeys([e.get('agent'), 'coordinator']):
        try:
            send(TRAIN_AGENT, to, text, kind if to == 'coordinator' else 'note', 'kit-land')
        except Exception as x:
            _say(f'not messaged {to}: {x}')


def conduct():
    """Detached land-train loop acquiring kit-land, merging boarded branches, running red tests, bisecting on failure, and pushing."""
    me = dict(pid=os.getpid(), start=proc.pid_start(os.getpid()), at=paths.kit_stamp(), phase='start')

    def claim(s):
        r = s.get('run') or {}
        if r.get('pid') != me['pid'] and proc.pid_alive(r.get('pid'), r.get('start')):
            return False
        s['run'] = me
        s.pop('stopped', None)
        return True
    if not train_state(claim):
        print('land conduct: another conductor runs')
        return 0
    os.environ.pop(CONDUCTOR_ENV, None)   # its children (kit_tests, git push) are not the conductor
    sess = f'{TRAIN_AGENT}-{me["pid"]}'
    try:
        while True:
            for e in drop_landed():
                _notify(e, f"UNBOARDED {e['branch']}: its commits are on origin/main already; crafty.py wt remove -Dir {e.get('dir')} -Session {e.get('session') or '<yours>'}")
            boarded = riding(train_state().get('boarded') or [])
            if not boarded:
                return 0
            train = next_train(boarded)
            first = min(str(e.get('at') or '') for e in boarded)
            update_land('take', TRAIN_AGENT, sess, TRAIN_BRANCH, train_dir(), pid=me['pid'], at=first)
            while True:
                line = update_land('status')
                pos = next((i for i, x in enumerate(line) if x.get('session') == sess), -1)
                if pos == 0:
                    break
                if pos < 0:   # the place is gone (swept, or the file was reset): take a new one, never wait on #0
                    update_land('take', TRAIN_AGENT, sess, TRAIN_BRANCH, train_dir(), pid=me['pid'], at=first)
                    continue
                _phase(f'waiting for kit-land (#{pos + 1})', [e['branch'] for e in train])
                time.sleep(20)   # param-ok: local poll step
            try:
                if not run_train(train):
                    return 1
            except Exception as x:   # stopped, so the finally below never respawns into the same crash
                why = f'conductor crashed: {x!r}'[:300]   # bound before the lambda: pyflakes reads x in a closure as undefined
                train_state(lambda s: s.update(stopped=dict(at=paths.kit_stamp(), why=why)))
                raise
            finally:
                update_land('release', TRAIN_AGENT, sess)
    finally:
        train_state(lambda s: s.pop('run', None) if (s.get('run') or {}).get('pid') == me['pid'] else None)
        if train_state().get('boarded'):   # boarded after the last look: the next conductor takes it (none while stopped)
            ensure_conductor()


def _train_wt():
    d, main = train_dir(), main_root()
    if not osp.isdir(d):
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(main, 'kitlib', 'crafty', 'crafty.py'), 'wt', 'new', '-Repo', main, '-Branch', TRAIN_BRANCH,   # param-ok: hang bound
                                             '-Target', 'main', '-Name', osp.basename(d).replace('-' + osp.basename(main), '')], timeout=600)
        if not osp.isdir(d):
            _say('crafty wt new failed, plain worktree:', (r.out or '')[-300:])
            _git('worktree', 'add', '-B', TRAIN_BRANCH, d, 'origin/main', root=main, timeout=600)   # param-ok: hang bound
    return d


def _merge_maps(wt):
    """Resolve each conflicted file by a 3-way merge of its stages with map line numbers blinded; False: a conflict outside the maps."""
    fs = _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--diff-filter=U', root=wt)[1]
    for f in fs:
        tmp = (_git('checkout-index', '--stage=all', '--temp', '--', f, root=wt)[1] or ['.'])[0].split('\t')[0].split()
        tmp = [osp.join(wt, x) if x != '.' else '' for x in tmp]
        try:
            if len(tmp) != 3 or '' in tmp:   # added or deleted on one side: no base to merge
                return False
            for x in tmp:
                with open(x, 'rb') as fh:
                    t = _map_blind(fh.read().decode('utf-8', 'surrogateescape'))
                with open(x, 'wb') as fh:
                    fh.write(t.encode('utf-8', 'surrogateescape'))
            if _git('merge-file', '-q', tmp[1], tmp[0], tmp[2], root=wt)[0]:   # ours <- base -> theirs, in place
                return False
            os.replace(tmp[1], osp.join(wt, f))
        finally:
            for x in tmp:
                if x and osp.exists(x):
                    os.remove(x)
        _git('add', '--', f, root=wt)
    return bool(fs)   # none: the merge failed for another reason


def _fix_maps(wt, pre):
    """Regenerate the Sections: maps of the files changed since pre with the train tree's kitbag (a clean merge can leave a map stale);
    False: the fixer failed."""
    kb = osp.join(wt, 'kitlib', 'bossy', 'kitbag.py')
    fs = [osp.join(wt, f) for f in _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--diff-filter=AM', pre, root=wt)[1] if re.search(r'\.(py|js|mjs|md)$', f)]
    if not fs or not osp.isfile(kb):
        return True
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', kb, 'sections', '--fix', *fs], cwd=wt, timeout=300)   # param-ok: hang bound
    _git('add', '-u', root=wt)
    return r.code in (0, 1)   # 1: problems the fixer cannot fix (lint names them); else it crashed or hung


def train_squash(wt, e, revs):
    """Apply the entry's net diff as one commit (LAND-NET: an edit the branch undid later never conflicts), map conflicts merged blind,
    maps regenerated; -> (code, git lines). Nothing left to apply (all on main already): no commit, code 0."""
    pre = _read('rev-parse', 'HEAD', root=wt)[0]
    c, o = _done(('merge', '--squash'), _git('merge', '--squash', e['head'], root=wt, timeout=300))   # param-ok: hang bound
    if c and not _merge_maps(wt):
        return c, o
    if not _fix_maps(wt, pre) and c:   # a blind map left as L0
        return 1, ['kitbag.py sections --fix failed on the train tree']
    if not _git('diff', '--cached', '--quiet', root=wt)[0]:
        return 0, []
    msg = '\n\n'.join(dict.fromkeys(x.strip() for x in proc.git(wt, 'log', '--reverse', '--format=%B%x00', *revs[-1:], f'^{revs[0]}^').out.split('\0') if x.strip()))
    return 0, _read('commit', '-q', '--no-verify', f"--author={_git1('log', '-1', '--format=%an <%ae>', e['head'], root=wt)}", '-m', msg, root=wt)


def _read(*a, root=None, ok=(0,)):
    """The lines of a git call that must have worked (a write, or a read whose empty answer has a meaning); else TrainStop, never 'nothing there'."""
    return _done(a, _git(*a, root=root), ok)[1]


def _done(a, r, ok=(0, 1)):
    """r = (code, lines) of git call a when its code is an answer (1: a conflict); any other (cut at its limit, a lock): TrainStop."""
    if r[0] not in ok:
        raise TrainStop(f"git {' '.join(map(str, a))[:80]} gave no answer (code {r[0]})", transient=True)
    return r


def carried(head, after=(), root=None):
    """The kit branches not on main whose work a head brings: named by its -After, or a commit made on them is in its history. A commit is known by its
    author, author time and subject: a rebase or a conflict fix gives it another sha and patch id. One that no reflog says was made (its branch was
    checked out again, reset or cherry-picked) counts for every branch that holds it."""
    key, name = '%ae %at %f', lambda ref: ref.split('@{')[0][ref.index('/kit/') + 1:]   # %f: no tab, no line break
    log = lambda *a: set(_read('log', f'--format={key}', *a, '--', root=root))
    own = log(head, '^origin/main') - log('origin/main', f'^{head}')
    refs = _read('for-each-ref', '--no-merged=origin/main', '--format=%(refname)', 'refs/heads/kit', 'refs/remotes/origin/kit', root=root)
    out, known, made = {name(r) for r in refs} & set(after or ()), set(), set()
    for x in _read('log', '-g', f'--format=%gD%x09{key}%x09%gs', *refs, '--', root=root) if refs else []:
        ref, k, did = (x.split('\t', 2) + ['', ''])[:3]   # '': the rest of a reflog line with a line break in its subject
        if ref.startswith('refs/heads/') and name(ref) != TRAIN_BRANCH:   # the train's own reflog has a commit of every branch
            known.add(name(ref))
            if k in own and did.startswith('commit:'):   # an amend or a pick finished by hand can be another's commit
                out.add(name(ref))
                made.add(k)
    rest = [r for r in refs if name(r) not in known]   # no local reflog says who made what: all it has over main
    for some, mine in ((rest, own), (refs, own - made)):
        has = [x.split(' ', 1)[0] for x in _read('log', f'--format=%H {key}', *some, '^origin/main', '--', root=root) if x.split(' ', 1)[1] in mine] if some and mine else []
        if has:   # one git call for all branches
            out |= {name(r) for r in _read('for-each-ref', '--format=%(refname)', *(f'--contains={h}' for h in has), *some, root=root)}
    return out


def train_build(wt, entries):
    """Reset the train worktree to origin/main, cherry-pick each entry's commits in order, else apply its net diff (train_squash);
    -> [(entry, why)] bounced (conflicts). An entry that adds nothing is on main or in the train already: every read is checked (_read)."""
    if wip.unlock(_read('rev-parse', '--absolute-git-dir', root=wt)[0], wt):
        _say('index.lock of a killed git removed')
    _git('cherry-pick', '--abort', root=wt)
    _read('checkout', '-q', '-f', '-B', TRAIN_BRANCH, 'origin/main', root=wt)
    _read('clean', '-qfd', root=wt)   # a file a killed run left stops the pick that adds it
    out, on = [], []
    for e in entries:
        try:
            c, base = _git('merge-base', e['head'], 'origin/main', root=wt)
            if c in (1, 128):   # git's own answer; any other code: it was cut
                out.append((e, 'no history shared with origin/main, or its head is gone: rebase, land board again'))
                continue
            if c:
                raise TrainStop(f"git merge-base gave no answer (code {c})", transient=True)
            own = [f'^{base[0]}'] + [f'^{h}' for h in on] + [e['head']]   # a branch stacked on an earlier train branch (-After): only its own commits
            if _read('rev-list', '--merges', *own, root=wt):
                out.append((e, MERGED))
                continue
            pre = _read('rev-parse', 'HEAD', root=wt)[0]
            revs = _read('rev-list', '--reverse', *own, root=wt)
            c, o = _done(('cherry-pick',), _git('cherry-pick', '--allow-empty', '--empty=drop', *revs, root=wt, timeout=300)) if revs else (0, [])   # drop: a producer's commit already on main; param-ok: hang bound
            if c:
                _git('cherry-pick', '--abort', root=wt)
                _read('reset', '-q', '--hard', pre, root=wt)   # back to the train before this branch
                c, o = train_squash(wt, e, revs)
            elif revs:
                _fix_maps(wt, pre)
                if _git('diff', '--cached', '--quiet', root=wt)[0]:
                    undone = not _git('diff', '--cached', '--quiet', 'HEAD~', root=wt)[0]   # the map fixer took back all of the last commit: git refuses to amend it empty
                    _read(*(['reset', '-q', '--hard', 'HEAD~'] if undone else ['commit', '-q', '--no-verify', '--amend', '--no-edit']), root=wt)
            if c:
                _read('reset', '-q', '--hard', pre, root=wt)   # back to the train before this branch
                out.append((e, f"conflict applying its commits and its net diff onto origin/main + the train ({(o or [''])[-1][:160]}): rebase on origin/main, fix, land board again"))
                continue
            on.append(e['head'])
            e['tip'] = _read('rev-parse', 'HEAD', root=wt)[0]
            e['commits'] = _read('rev-list', f"{pre}..{e['tip']}", root=wt)   # its train shas: a pre-push line naming one blames this branch
            e['files'] = _read('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', pre, e['tip'], root=wt)
        except TrainStop as x:
            raise TrainStop(f"{x} ({e['branch']})", x.transient)
    return out


def train_areas(wt, local=False):
    """(red areas, {file: areas}) of the train tree: the impact pick (receipt for kit/train) minus areas green on a tree no change touches,
    plus every area the pre-push gate will call red for this tree (receipt_cover's per-blob need: a pass one branch ran alone does not count).
    Runs the train tree's own copy (a subprocess; local: this one), as its pre-push hook does: a boarded edit of the gate counts."""
    if not local:
        code = ('import json, sys; sys.path[:0] = [sys.argv[1]]; from bossy.lib import kit_admin as k; '
                'print(json.dumps(k.train_areas(sys.argv[2], local=True)))')
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', '-c', code, osp.join(wt, 'kitlib'), wt], cwd=wt, timeout=1200)   # param-ok: hang bound
        try:
            red, f_area = json.loads((r.out or '').strip().splitlines()[-1])
            return red, f_area or {}
        except (ValueError, TypeError, IndexError):
            _say('train-tree area pick failed:', (r.err or r.out or '')[-300:])
            return None, {}
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(wt, 'kitlib', 'bossy', 'kitbag.py'), 'flow', wt, '--impact-diff', '--json'], timeout=900)   # param-ok: hang bound
    try:
        need = None if r.code else json.loads(r.out or '')['areas'] or []
    except (ValueError, KeyError, TypeError):
        need = None
    rc = (branch_receipts(TRAIN_BRANCH) or [{}])[-1]
    f_area = rc.get('fileAreas') or {}
    if need is None:
        return None, f_area
    tree = _git1('rev-parse', 'HEAD^{tree}', root=wt)
    red = _red_areas(wt, need, f_area, tree)
    _, p_need, p_area, _ = receipt_cover(TRAIN_BRANCH, push_blobs(_git1('rev-parse', 'origin/main', root=wt), 'HEAD', root=wt))
    return red + [a for a in _red_areas(wt, p_need, p_area, tree) if a not in red], f_area


class TrainStop(Exception):
    """No test result (kit_tests queued 3 times, crashed, hung twice) or no answer of git: the train stops, nobody is bounced; transient: it resumes by itself."""
    def __init__(self, why, transient=False):
        super().__init__(why)
        self.transient = transient


def train_test(wt, areas, smoke=None):
    """Run the areas in chunks of kitTests.maxAreas (rule-full-near) through kit_tests.py; -> the failed ones (TrainStop: no result).
    smoke: the areas (default: these) whose folders' smokes run once, beside the first chunk: a red one fails its folder's areas, reused ones too.
    The train's turn holds the test slot queue (_kit/test_slots.py train_hold): agent runs wait between its chunks too."""
    from _kit import test_slots
    with test_slots.train_hold(test_slots.root(wt)):
        return _train_chunks(wt, areas, smoke)


def _train_chunks(wt, areas, smoke=None):
    areas, failed, smoke_red = list(areas), set(), set()
    smoke = areas if smoke is None else list(smoke)
    n = max(1, int(util.fparam('kitTests.maxAreas', 10)))
    cap = util.fparam('kitTests.trainChunkMinutes')
    qmax = float(os.environ.get('KIT_TESTS_QUEUE_MINUTES') or 60)   # the kill bounds the run, never kit_tests' own queue wait (exit 3)
    for i in range(0, max(len(areas), 1 if smoke else 0), n):
        part, hung, queued = areas[i:i + n], 0, 0
        args = [*(['--area', ','.join(part)] if part else []), '--smoke', '' if i else ','.join(smoke), *([] if i else ['--smoke-own', ','.join(areas)]),
                *(['--smoke-red', ','.join(sorted(smoke_red))] if smoke_red else [])]
        what = ' '.join(args[:2])   # --area <areas>, or --smoke <areas> alone
        while True:   # exit 3 (queued): up to 3 tries; a hang (tree killed): one more run
            _phase(f"test {','.join(part) or 'the smokes'}")
            r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(wt, 'kitlib', 'tests', 'kit_tests.py'), *args], cwd=wt, timeout=(cap + qmax) * 60)
            err = '\n'.join((r.err or '').splitlines()[-8:]) if r.code else ''
            _say(f'kit_tests exit {r.code}:', '\n'.join((r.out or '').splitlines()[-8:]), *(['\nstderr:', err] if err else []))
            if r.timed_out:
                hung += 1
                if hung >= 2:   # a hang that repeats on every resume needs a person: the second stop in a row is not transient
                    stops = train_state(lambda s: s.update(hangStops=int(s.get('hangStops') or 0) + 1) or s['hangStops'])
                    raise TrainStop(f"kit_tests.py {what} hung past kitTests.trainChunkMinutes ({util._num(cap)} min) twice: process tree killed", transient=stops < 2)
                _notify({'agent': 'coordinator'}, f"TRAIN chunk {what} hung past kitTests.trainChunkMinutes ({util._num(cap)} min): process tree killed, running it once more")
                continue
            queued += r.code == 3
            if r.code != 3 or queued >= 3:
                break
        recs = area_recs()[-20:]   # a torn row is skipped, never a TRAIN STOPPED
        rec = next((x for x in reversed(recs) if x.get('branch') == TRAIN_BRANCH and isinstance(x.get('areas'), dict) and set(part) <= set(x['areas'])), None)
        if rec:
            train_state(lambda s: s.pop('hangStops', None))
        if r.code == 1 and not i and rec:
            smoke_red = {a for a in smoke if a not in part and rec['areas'].get(a) == 'fail'}
        unnamed = r.code and not part and not smoke_red and set((rec or {}).get('smokes', {'': ''}).values()) != {'pass'}   # smokes alone, red, no area named
        if r.code not in (0, 1) or not rec or unnamed:
            tail = next((x for x in (r.out or '').splitlines() if x.startswith('TREE-MOVED')), '')[:200] or (err.splitlines() or [''])[-1][:200]
            raise TrainStop(f"kit_tests.py {what}: exit {r.code}, no area record{f' ({tail})' if tail else ''} (see {osp.join(main_path('logs'), 'land-train.log')})")
        failed |= smoke_red | {a for a in part if rec['areas'].get(a) != 'pass'}
    return failed


TRANSIENT_PUSH = re.compile(r'Could not resolve host|Failed to connect|Connection (timed out|reset|refused)|Operation timed out|'
                            r'remote end hung up|early EOF|Empty reply from server|RPC failed; (HTTP 5\d\d|curl (18|55|56))|\b(SSL|TLS)\b.*(handshake|connect)|returned error: 5\d\d', re.I)
PUSH_BACKOFF_SEC = (30, 90, 240)


def transient(r):
    """A push the network failed: our own time limit cut it, or git says so (a hook's own timeout is a refusal)."""
    return bool(r.timed_out or TRANSIENT_PUSH.search((r.out or '') + (r.err or '')))


def gate_areas(text):
    """The kit-test areas a refused push's IMPACT line names (impact_gate: 'no green kit-tests run of this tree for area(s) a, b:')."""
    m = re.search(r'for area\(s\) ([\w, -]+?):', text or '')
    return [a.strip() for a in m.group(1).split(',') if a.strip()] if m else []


def gate_culprits(text, kept):
    """{branch: [pre-push lines]} for a refusal whose 'ORG TERM commit <sha> adds' line names a train commit a kept entry brought,
    or whose ORG PATH / LOCAL FILE line names a file it changes; a tree-wide ORG TERM <path> line or one no entry owns blames nobody."""
    out = {}
    for ln in (x.strip() for x in (text or '').splitlines()):
        m = re.match(r'^(?:ORG TERM\s+commit ([0-9a-f]{7,40}) adds|(?:ORG PATH|LOCAL FILE)\s+(\S+) is )', ln)
        if not m:
            continue
        for e in kept:
            if (m.group(1) and any(c.startswith(m.group(1)) for c in e.get('commits') or [])) or (m.group(2) and m.group(2) in (e.get('files') or [])):
                out.setdefault(e['branch'], []).append(ln)
                break
    return out


def train_impact_ok(kept, red, f_area):
    """(KIT_IMPACT_OK for the push, red areas left): a boarded entry's owner skip (land board under KIT_IMPACT_OK) drops the areas its files pick."""
    oks = [e for e in kept if e.get('impactOk')]
    skip = {a for e in oks for f in e.get('files') or [] for a in f_area.get(f) or []}
    return (oks[0]['impactOk'] if oks else ''), [a for a in red if a not in skip]


def touches(root, a, files, f_area):
    """Whether any of files touches area a by the push gate's rule (_red_areas on_tree: mapped, the area's test, shared test code, named)."""
    return bool(files) and bool(_red_areas(root, [a], f_area, '-', recs=[{'tree': '+', 'areas': {a: 'pass'}}], diff=lambda t1, t2: (0, list(files))))


def train_reuse(wt, kept, red, f_area, recs=None):
    """(red areas left, {branch: areas}) owner 2026-12-11: an area one boarded branch alone touches is not run again when its author ran it
    green on the boarded head (same sha: a rebase or new commit runs it) and main's changes since that head's base do not touch it (main_touched); a receipt row (fromAreas: old readers skip it) lets the train's pre-push count it."""
    recs = area_recs() if recs is None and red else recs or []
    left, used = [], {}
    moved = {}   # {branch: areas main changed under its head}, asked only when an author's pass could count
    reach = {}   # {branch: red areas its files can reach (the reuse key, not the cut pick)}, for a train of several
    if red and len(kept) > 1:
        main, tree = (_git1('rev-parse', x, root=wt) for x in ('origin/main', 'HEAD^{tree}'))
        for e in kept:
            reach[e['branch']] = _red_areas(wt, red, {}, tree, recs=[{'tree': main, 'areas': dict.fromkeys(red, 'pass')}],
                                            diff=lambda *_, fs=list(e.get('files') or []): (0, fs), pick=_change_pick(wt, tree))
    for a in red:
        by = [e for e in kept if touches(wt, a, e.get('files') or [], f_area) or a in reach.get(e['branch'], ())]
        own = len(by) == 1 and a in head_passes(by[0].get('head'), by[0]['branch'], recs)
        if own and by[0]['branch'] not in moved:
            moved[by[0]['branch']] = main_touched(wt, by[0].get('head'), red)
        if own and a not in moved[by[0]['branch']]:
            used.setdefault(by[0]['branch'], []).append(a)
        else:
            left.append(a)
    if used:
        heads = {e['branch']: e.get('head') for e in kept if e['branch'] in used}
        rec = {'at': paths.kit_stamp(), 'tree': _git1('rev-parse', 'HEAD^{tree}', root=wt), 'clean': True, 'branch': TRAIN_BRANCH,
               'areas': {}, 'fromAreas': {a: 'pass' for v in used.values() for a in v}, 'from': heads}
        try:
            with locks.locked(f := osp.join(main_path('logs'), 'kit-tests-areas.jsonl'), stale=10):   # kit_tests.write_receipt rewrites the file under it
                util.append_jsonl(f, rec)
        except TimeoutError as x:   # no row, no reuse: the push gate would refuse these areas
            _say(f'no reuse: {x}')
            return red, {}
        for b, v in used.items():
            _say(f"reuse {b} {str(heads[b])[:12]}: the author's green run of this head, area(s) {','.join(v)} not run again")
    return left, used


def train_push(wt, impact_ok='', branches=()):
    """git push origin HEAD:main (impact_ok: KIT_IMPACT_OK for its pre-push; branches: the train's, refused when one is stopped); a network error (TRANSIENT_PUSH) retries after each PUSH_BACKOFF_SEC wait; -> the last result."""
    env = dict(os.environ, KIT_IMPACT_OK=impact_ok) if impact_ok else None
    for wait in (*PUSH_BACKOFF_SEC, None):
        r = stops.push(wt, 'origin', 'HEAD:main', timeout=600, env=env, what='origin/main', branches=list(branches))   # param-ok: hang bound; each try reads the stops
        if not r.code or wait is None or r.err.startswith('STOPPED') or not transient(r):
            return r
        _say(f'push: network error, retry in {wait} s:', ((r.out or '') + (r.err or '')).strip()[-200:])
        time.sleep(wait)
    return r


def train_record(tid, t0, e, **row):
    """The entry leaves the boarded list and joins train tid's record in one write (its wait ends here; land status shows it)."""
    row = dict(branch=e['branch'], head=e.get('head'), agent=e.get('agent'), session=e.get('session'), at=paths.kit_stamp(), **row)

    def put(s):
        s['boarded'] = [x for x in s.get('boarded') or [] if not (x.get('branch') == e['branch'] and x.get('head') == e.get('head'))]   # a re-board stays
        if isinstance(s.get('run'), dict):   # land status lists only the branches still riding
            s['run']['branches'] = [b for b in s['run'].get('branches') or [] if b != e['branch']]
        ts = list(s.get('trains') or [])
        if not ts or ts[-1].get('id') != tid:
            ts.append(dict(id=tid, at=tid, branches=[]))
        ts[-1]['branches'].append(row)
        ts[-1]['minutes'] = round((util.now() - t0).total_seconds() / 60)
        s['trains'] = ts[-20:]
    train_state(put)
    if key := work.row(e.get('session')).get('unit'):
        ok = row.get('result') == 'LANDED'
        work.note_kit(key, row.get('result') or 'land', str(row.get('sha') or ''), str(row.get('why') or e['branch']), 'what your ORDER still has open; nothing: crafty.py wt remove, checkpoint -Step done, board leave' if ok else 'fix what bounced it, test, land board again')


def follow_landed(e):
    """Move the author's branch to its landed commit (merged for cleanup), only while he added nothing since: a newer commit or an edited file stays."""
    if _git1('rev-parse', 'HEAD', root=e['dir']) == e['head'] and _git('status', '--porcelain', '-uno', root=e['dir']) == (0, []):
        _git('reset', '-q', '--keep', e['tip'], root=e['dir'])


def run_train(train):
    """One train: build, test the red areas, retry once, bisect, bounce, push ff; False = stopped (main red, no test result, push refused)."""
    t0, wt, tid = util.now(), _train_wt(), paths.kit_stamp()
    kept = list(train)
    _phase('build', [e['branch'] for e in kept])
    _git('fetch', '-q', 'origin', root=main_root(), timeout=180)   # param-ok: hang bound

    def record(e, **row):
        train_record(tid, t0, e, **row)

    def bounce(e, why, **row):
        kept.remove(e)
        record(e, result='BOUNCED', why=why, **row)
        _notify(e, f"BOUNCED {e['branch']}: {why}", 'red')

    def stop(why, transient=False):
        train_state(lambda s: s.update(stopped=dict(at=paths.kit_stamp(), why=why, **({'transient': True} if transient else {}))))
        _notify({'agent': 'coordinator'}, f"TRAIN STOPPED: {why}; boarded branches stay; "
                + (f"it resumes by itself in {util._num(util.fparam('kitTests.trainNetRetryMinutes'))} min (supervise)" if transient else 'fix, then bossy.py land conduct'), 'blocked')
        return False

    def retest(entries, areas):
        return set(areas) if train_build(wt, entries) else train_test(wt, areas)
    pushes, retried = 0, set()
    while kept:   # flow: every pass bounces an entry, pushes, or counts a refusal (pushes > 2 stops)
        try:
            for e, why in train_build(wt, kept):
                bounce(e, why)
            brings = {e['branch']: sorted({e['branch']} | carried(e['head'], e.get('after'), wt)) for e in kept}   # a stopped branch must not land inside the one built on it
            train_state(lambda s: s.pop('gitStops', None))
        except TrainStop as x:   # git: the third in a row is no passing fault (a damaged worktree, a full disk)
            n = train_state(lambda s: s.update(gitStops=int(s.get('gitStops') or 0) + 1) or s['gitStops'])
            return stop(str(x), x.transient and n < 3)
        if not kept:
            break
        _phase('pick areas')
        red, f_area = train_areas(wt)
        if red is None:
            return stop('the area pick (kitbag.py flow --impact-diff + the gate red set) failed on the train tree')
        ok, red = train_impact_ok(kept, red, f_area)
        smoke = train_impact_ok(kept, sorted({*red, *(a for v in f_area.values() for a in v)}), f_area)[1]   # reused areas too: an --area run is green without its folder's red smoke
        red, reused = train_reuse(wt, kept, red, f_area)
        try:
            failed = train_test(wt, red, smoke) if red or smoke else set()
            again = [a for a in failed if a not in retried]
            if again:   # once per area: a pass now is flaky, said, never hidden
                retried |= set(again)
                still = train_test(wt, again)
                for a in set(again) - still:
                    _notify({'agent': 'coordinator'}, f'FLAKY kit-tests area {a}: failed, then passed on the same train tree (land train); quarantine or fix it')
                failed = (set(failed) - set(again)) | still
            c = None
            if failed:
                touches = lambda e: {a for f in e.get('files') or [] for a in f_area.get(f) or []}
                c = train_bisect(kept, failed, touches, retest)
        except TrainStop as x:
            return stop(str(x), x.transient)
        if failed:
            if c is None:
                return stop(f"area(s) {','.join(sorted(failed))} fail without any boarded branch touching them (main red?)")
            bounce(c, f"area(s) {','.join(sorted(failed))} fail with this branch in the train: python -X utf8 kitlib/tests/kit_tests.py --area {','.join(sorted(failed))} --smoke {','.join(sorted(failed))} after a rebase")
            continue
        _phase('push')
        om = _git1('rev-parse', 'origin/main', root=wt)
        r = train_push(wt, ok, sorted({b for e in kept for b in brings[e['branch']]}))
        if halted := [(e, s) for e in kept if (s := stops.stop_for(branch=brings[e['branch']]))] if r.code else []:   # they leave, the rest is built again
            for e, s in halted:
                also = ', '.join(b for b in brings[e['branch']] if b not in (e['branch'], TRAIN_BRANCH))
                bounce(e, f"stopped by the owner: {stops.names(s)}{also and f' (it shares commits with {also})'}; after bossy.py start: land board again", stop=s.get('id') or 'stop')
            continue
        if r.code and transient(r):   # the network stayed down: the train waits, nobody bounced
            return stop(f"push failed on the network after {len(PUSH_BACKOFF_SEC) + 1} tries: {((r.out or '') + (r.err or '')).strip()[-200:]}", transient=True)
        if r.code:
            pushes += 1
            _say('push refused:', (r.out or '') + (r.err or ''))
            owned = gate_culprits((r.out or '') + (r.err or ''), kept)
            if owned:   # org term / org path / local file: certain from this refusal, before any area retest
                for e in [x for x in list(kept) if x['branch'] in owned]:
                    bounce(e, f"push refused by the pre-push gate: {'; '.join(owned[e['branch']])[:400]}: fix, rebase on origin/main, land board again")
                pushes -= 1   # each pass bounces at least one kept entry: the loop ends
                continue
            gated = gate_areas((r.out or '') + (r.err or ''))
            if gated and pushes <= 2:   # the pre-push gate named areas: test them on this tree; red -> bisect every branch, bounce the culprit only
                try:
                    failed = train_test(wt, gated)
                    c = train_bisect(kept, failed, lambda e: set(failed), retest) if failed else None
                except TrainStop as x:
                    return stop(str(x), x.transient)
                if failed and c is None:
                    return stop(f"area(s) {','.join(sorted(failed))} fail on origin/main alone (main red): fix main, then bossy.py land conduct")
                if c:
                    bounce(c, f"area(s) {','.join(sorted(failed))} fail with this branch (pre-push gate): python -X utf8 kitlib/tests/kit_tests.py --area {','.join(sorted(failed))} --smoke {','.join(sorted(failed))} after a rebase, then land board again")
                continue   # green now: the same tree pushes with its fresh records
            _git('fetch', '-q', 'origin', root=main_root(), timeout=180)   # param-ok: hang bound
            if pushes > 2 or _git1('rev-parse', 'origin/main', root=wt) == om:   # main did not move: a gate refused it
                return stop(f"push refused: {((r.out or '') + (r.err or '')).strip()[-300:]}")
            continue
        for e in kept:
            follow_landed(e)
            record(e, result='LANDED', sha=e['tip'][:12], tip=e['tip'], **({'reused': reused[e['branch']]} if e['branch'] in reused else {}))
            practice_capture.record_action('land', [e['branch']], e['tip'], a=e.get('agent'))
            _notify(e, f"LANDED {e['branch']} {e['tip'][:12]}: on origin/main; crafty.py wt remove -Dir {e['dir']} -Session {e.get('session') or '<yours>'}; ORDER finished: checkpoint -Step done, report, board leave", 'landed')
        for x in sync_mirrors(main_root()):   # KA9: every kit remote follows main at once, not at the next server sweep
            _say('mirror', x)
        try:   # the live clone follows main at once; held by a live run, supervise retries (upkeep.json 'not pulled')
            from bossy.lib import outcomes
            outcomes.upkeep(pull_only=True)
        except Exception as x:
            _say('live clone pull skipped:', str(x)[:120])
        break
    _say('train done', json.dumps((train_state().get('trains') or [{}])[-1]))
    return True
