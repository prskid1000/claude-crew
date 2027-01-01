"""orphans (port of lib/orphans.py): ORPHAN WORK in bossy supervise and health (owner 2026-12-03): work a gone agent left
only on disk is rescued by the script, no model needed.
- A kit worktree (never the main clone) with dirty files or unpushed commits (commits on no origin branch: a wip/* branch pushed
  to origin/wip/kit/... is pushed), no live board row claiming it, no live shell or script in it, untouched idle.graceMinutes: recorded in <state>/orphans/<name>.json;
  untouched supervise.stuckMinutes too: `orphan rescue`, which an auto-fix sweep starts detached, commits it as WIP (refused: a
  patch in <state>/wip-patches) and pushes it to its own origin branch (never the kit branch).
- A pool slot lease with no live holder past the grace (orphan_slot): its work to origin wip/<branch>, a record, then wt release.
- An origin kit/* branch with commits not on the kit branch, no worktree, no live row, idle idle.graceMinutes: ACT. Its work
  already there under other commits (content_landed): the relaunch is kitbag.py audit recover --fix (drops it), no agent.
- Skipped: worktrees and branches boarded on the land train, the train worktree while its conductor lives (land_train.land_busy).
- Never committed: secret-named untracked files; a merge, cherry-pick or rebase in progress (record only).
- A record stays ACT until its work is on origin: its local branch on an origin ref not its own or its rescue's, its remote copy
  (a rescue) on the kit branch or another origin branch, or both gone (a remote-only record asks origin: ls-remote), or retired:
  `bossy.py orphan done -Name <record|branch> -Why <reason>` (work checked and kept out of main, e.g. pre-rewrite history) hides it
  until its branch tip moves or its worktree gets dirty. Its patch file stays; a newer patch reopens it.
- A pool slot record whose task is in test, promoted or closed, with no work only on disk, is stale: removed, an INFO flag says so.
- No flag, the record kept: a live lease holds the slot's branch again, its open or merged MR holds the rescued work (in_mr; an MR
  only newer than the rescue: WATCH, compare), or
  the kit branch's landing holds every tip of it (_taken_up), its tip was handed over on the board to a live agent (_handed_over),
  a live agent's branch has all its commits (_joined; all on main, some changed there: WATCH, compare), a live process names its agent.
Usage: from bossy.lib import orphans; hooks supervise_prefetch_orphans, supervise_flags_orphans, health_lines_orphans; status_agents for bossy status -Agents;
  bossy.py orphan [list] | rescue | done -Name <record|branch> -Why <reason>.
Exit codes: library; orphan: 0 ok · 1 no open record of that name · 2 usage.
Sections: L34-180 helpers · L183-320 work · L323-342 slot · L345-457 records · L460-681 flags · L684-716 status agents ·
  L719-756 verb"""
import datetime, hashlib, json, os, re, sys, threading, time, types
import os.path as osp
from typing import Literal

from _kit import config, host, jsonio, locks, paths, proc, stops, work
from bossy.lib import util


# ---- helpers: git, live rows, records
def _g(d, *a, timeout=60):
    """git -C d ...: (code, lines); lines keep their leading spaces (porcelain)."""
    r = proc.git(d, *a, timeout=timeout)
    return r.code, [x for x in str(r.out or '').splitlines() if x.strip()]


def _g1(d, *a):
    c, o = _g(d, *a)
    return o[0].strip() if not c and o else ''


def _count(d, *a):
    """git's commit count; a count that failed is 1: work not proven to be elsewhere is never dropped."""
    return int(_g1(d, 'rev-list', '--count', *a) or 1)


def content_landed(repo, tip, base='origin/main'):
    """tip's work is on base under other commits (idea 33c7b247: a cherry-pick or squash left the branch unmerged): every commit
    git cherry marks '-' (its patch is on base), or every file it changed since the merge-base is the same at tip and base."""
    c, rows = _g(repo, 'cherry', base, tip)
    if not c and rows and all(x.lstrip().startswith('-') for x in rows):
        return True
    mb = _g1(repo, 'merge-base', base, tip)
    c, fl = _g(repo, 'diff', '--no-renames', '--name-only', mb, tip) if mb else (1, [])   # a rename's deleted path is compared too
    return not c and bool(fl) and _g(repo, 'diff', '--quiet', base, tip, '--', *fl)[0] == 0


def _patch_key(o):
    """The content hash of a record's patch file, '' without one."""
    p = str(o.get('patch') or '')
    if not p or not osp.exists(p):
        return ''
    with open(p, 'rb') as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _full(x):
    try:
        return osp.abspath(str(x)).rstrip('\\/').lower()
    except (TypeError, ValueError):
        return str(x).lower()


def _train():
    from bossy.lib import land_train
    return land_train.TRAIN_BRANCH


def _side_by_side(fn, recs):
    """fn of each record, in their order: each waits on git, the tracker or the git host, not on this machine."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:   # param-ok: one by one 28 s of each sweep, up to 74 (12-30)
        return list(pool.map(fn, recs))


def orphan_base(kit):
    """Resolve base branch for orphan comparison (kitBranch, origin/HEAD branch, or main)."""
    return config.kit_branch(kit)


def orphan_live(path, branch, rows):
    """Return True if a live board row owns run/branch or claims worktree."""
    p = _full(path) if path else ''
    names = [x.lower() for x in (re.sub(r'-?\.claude$', '', osp.basename(str(path).rstrip('\\/'))) if path else '', re.sub(r'^kit/', '', branch or '')) if x]
    return any(str(r.get('run') or '').lower() in names or (p and any(_full(w) == p for w in config.split_list(r.get('worktrees') or [])))
               for r in rows)


def _holder_state(r):
    """A board row's holder: True alive, False gone, None no pid (an old row's pid / pidStart stand in)."""
    if not (r.get('holderPid') or r.get('pid')):
        return None
    return util.holder_alive(r if r.get('holderPid') else {**r, 'holderPid': r.get('pid'), 'holderStart': r.get('pidStart')})


def _own_holder(r):
    """_holder_state of a row whose holder process is its own. A subagent's row (its transcript, recorded at beat, is not its caller
    session's) shares that process: held while it lives and the row beat or wrote within 3 x idle.beatMinutes (a crew wait, as
    leases.live), else None (a finished subagent that never left)."""
    tx, cs = str(r.get('transcript') or ''), str(r.get('callerSession') or '')
    if cs and str(r.get('type') or '') != 'coordinator' and osp.splitext(osp.basename(tx))[0] != cs:
        if _holder_state(r) is not True:
            return None
        ages = [m for m in (util.minutes_since(r.get('beat')),) if m is not None] + ([(time.time() - osp.getmtime(tx)) / 60] if tx and osp.isfile(tx) else [])
        return True if ages and min(ages) < 3 * util.fparam('idle.beatMinutes', 20) else None
    return _holder_state(r)


def _live_rows(rows, now, grace):
    def live(r):
        if r.get('paused'):
            return True
        tx = str(r.get('transcript') or '')
        if tx and osp.isfile(tx) and now.timestamp() - osp.getmtime(tx) < grace * 60:   # still writing: alive, even on a row a sweep marked left
            return True
        if r.get('status') == 'left':
            return False
        if _own_holder(r) is True:
            return True
        m = util.minutes_since(r.get('beat'), now)
        return m is not None and m < grace
    up = [r for r in rows if live(r)]
    own = lambda r: '' if r.get('type') == 'coordinator' or osp.splitext(osp.basename(str(r.get('transcript') or '')))[0] == r.get('callerSession') else str(r.get('transcript') or '')
    txs = {own(r) for r in up} - {''}   # an agent that joined again: its worktrees may stand on its older row only
    run = {own(r) for r in up if not r.get('paused')}   # of a paused one only: paused with it, never live
    return [r if r in up or own(r) in run else {**r, 'paused': True} for r in rows if r in up or r.get('status') == 'left' and own(r) in txs]


def format_agent(type_, desc, prompt):
    """Format an ACT orphan relaunch hint as a ready Agent invocation."""
    return 'Agent(' + json.dumps({'subagent_type': type_, 'description': desc, 'prompt': prompt}, ensure_ascii=False, separators=(',', ':')) + ')'


def save(rec):
    """Save-KitOrphan: one record per orphan ('since' = its last write); returns the file."""
    f = osp.join(paths.kit_path('orphans', create=True), re.sub(r'[^\w.-]', '_', rec['name']) + '.json')
    old = jsonio.read_json(f) if osp.exists(f) else None
    if rec.pop('dated', True) or not (old or {}).get('since'):   # from the last write on: a tree worked on again starts anew
        rec['since'] = paths.kit_stamp('stored', util.now() - datetime.timedelta(minutes=float(rec.get('idleMin') or 0)))
    else:   # only deleted files: no time on disk says when
        rec['since'] = old['since']
    if isinstance((old or {}).get('retired'), dict) and 'retired' not in rec:
        rec['retired'] = old['retired']   # orphan done survives a sweep; orphan_records reopens it on a moved tip
    if (old or {}).get('handedIn') and not rec.get('files') and old.get('done') == rec.get('done') and str(rec.get('kind')).startswith('kit '):
        rec['handedIn'] = old['handedIn']   # _joined proved it; the next flags read it again
    jsonio.write_atomic(f, json.dumps(rec, ensure_ascii=False, indent=2))
    return f


def _shells_at():
    """(command line, folder) of each live shell and script, flat text: one list of this machine serves every record of a pass."""
    from _kit import os_
    from bossy.lib import sessions
    flat = lambda x: str(x or '').replace('\\', '/').lower()   # noqa: E731
    since = datetime.datetime.now() - datetime.timedelta(hours=util.fparam('cleanup.worktreeIdleHours', 2))   # a forgotten shell hides no dead tree
    return [(flat(r.get('CommandLine')), flat(sessions._proc_cwd(r['Id'])))
            for r in os_.sys_procs(r'^(\w*sh(ell)?|cmd|python[\d.]*|py|node)(\.exe)?$') if r['Id'] != os.getpid() and not (r.get('Created') and r['Created'] < since)]


def _worked_in(path, shells=None, agents=()):
    """True while a live shell or script stands in the tree, or names it or one of these agents (-Agent <id>: its wait, its tests) on its
    command line: an agent whose row does not claim it, or a test run."""
    tree = re.compile(re.escape(str(_full(path) or '').replace('\\', '/').lower()) + r'(?![\w.-])') if path else re.compile(r'(?!)')
    ids = '|'.join(re.escape(a.lower()) for a in agents if a)
    who = re.compile(rf'''(?<![\w-])--?agent[\s=]+["']?(?:{ids})(?![\w.-])''') if ids else re.compile(r'(?!)')
    return any(tree.search(cmd) or tree.match(cwd) or who.search(cmd) for cmd, cwd in (_shells_at() if shells is None else shells))


# ---- work: kit worktrees and origin kit/* branches
def _path_of(line):
    return line[3:].strip('"').split(' -> ')[-1]


def orphan_work(now=None, auto_fix=False, kit=None, board=None, grace_min=None, rescue_min=None):
    """Detect, optionally rescue via auto_fix, and record orphan worktrees/branches; returns one line per rescue."""
    now, kit, train = now or util.now(), kit or paths.KIT_DIR, _train()
    grace = util.fparam('idle.graceMinutes', 10) if grace_min is None else float(grace_min)
    rescue = max(grace, util.fparam('supervise.stuckMinutes')) if rescue_min is None else rescue_min
    base, main_p = orphan_base(kit), _full(kit)
    all_ = list(board) if board is not None else util.read_json_files(paths.kit_path('board'))
    rows = _live_rows(all_, now, grace)
    from bossy.lib import land_train
    try:   # boarded on the land train: the conductor owns them, the lander may have left
        t_dirs, t_brs = land_train.land_busy()
    except Exception:
        t_dirs, t_brs = set(), set()
    wts, seen, lines = [], set(), []
    code, listed = _g(kit, 'worktree', 'list', '--porcelain')
    if code:   # not read is not "no worktree": a checked out branch would be saved as an orphan
        return []
    for ln in listed:
        if ln.startswith('worktree '):
            wts.append({'path': ln[9:], 'branch': ''})
        elif ln.startswith('branch refs/heads/') and wts:
            wts[-1]['branch'] = ln[18:]
    from crafty.lib import process_gates
    from bossy.lib import units
    units_live = {_full(u['place']['worktree']) for u in work.open_units(skip_lost=True) if (u.get('place') or {}).get('worktree') and work.alive((u.get('claims') or {}).get('work'))}
    for w in wts:
        p, b = w['path'], w['branch']
        if b:
            seen.add(b)
        if _full(p) == main_p or not osp.exists(p) or not b or b in (base, train):
            continue
        dirty = _g(p, 'status', '--porcelain', '-uall')[1]
        ahead = _count(p, 'HEAD', '--not', f'--exclude=origin/wip/{b}', '--remotes=origin')   # unpushed = on no origin branch but its checkpoint copy (pushed elsewhere = pushed)
        if (not dirty and not ahead) or orphan_live(p, b, rows) or b in t_brs or osp.normcase(osp.abspath(p)) in t_dirs:
            continue
        ts = []
        if ahead:
            t = util.parse_at(_g1(p, 'log', '-1', '--format=%cI'))
            ts += [t] if t else []
        ts += [datetime.datetime.fromtimestamp(osp.getmtime(fp), datetime.timezone.utc) for fp in (osp.join(p, _path_of(x)) for x in dirty) if osp.exists(fp)]
        mins = int((now - max(ts)).total_seconds() // 60) if ts else int(grace)
        mine = {str(r.get('agent') or '') for r in all_ if orphan_live(p, b, [r])}
        if mins < grace or _worked_in(p, agents=mine):
            continue
        said = f'{len(dirty)} uncommitted file(s), {ahead} unpushed commit(s)'
        held = any(_own_holder(r) is True for r in all_ if orphan_live(p, b, [r]))   # a claiming row's own session process lives (a sweep may have marked it left): never touched
        held = held or _full(p) in units_live   # a quiet agent whose claim lives: its work is not lost
        fix, pf = bool(auto_fix and ts and mins >= rescue and not held), ''
        if fix and board is None:   # a push before this one can take minutes: claims, boardings and pauses as they are now
            all_ = util.read_json_files(paths.kit_path('board'))
            rows = _live_rows(all_, util.now(), grace)
            try:
                t_dirs, t_brs = land_train.land_busy()
            except Exception:
                pass
            if orphan_live(p, b, rows) or b in t_brs or osp.normcase(osp.abspath(p)) in t_dirs or _worked_in(p, agents=mine):
                continue
            fix = not (any(_own_holder(r) is True for r in all_ if orphan_live(p, b, [r])) or util.active_pause('') or util.active_pause('kit-sweep'))
        sec = [x for x in dirty if x.startswith('??') and host.secret_named(osp.basename(x[3:].strip('"')))]
        gd = _g1(p, 'rev-parse', '--absolute-git-dir')
        add = [_path_of(x) for x in dirty if x not in sec]
        if any(re.search('U|AA|DD', x[:2]) for x in dirty) or (gd and any(osp.exists(osp.join(gd, h)) for h in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REBASE_HEAD'))):
            fix, said = False, said + '; mid-merge: record only'
        if sec:
            said += f"; kept untracked {', '.join(x[3:] for x in sec)} (secret-named)"
        if fix:
            if add:
                _g(p, 'add', '-A', '--', *add)
                try:   # set_commit_env sets os.environ and returns the prior values (None = unset): restored after
                    prev = process_gates.set_commit_env()
                except Exception:
                    prev = None
                try:
                    r = proc.run_exe('git', ['-C', p, 'commit', '-q', '-m', f'wip(orphan): {b} rescued by supervise ({len(add)} file(s), idle {mins} min)'])
                finally:
                    process_gates.restore_commit_env(prev)
                if r.code:
                    pf = osp.join(paths.kit_path('wip-patches', create=True), re.sub(r'[^\w.-]', '_', b) + '~orphan.patch')
                    _g(p, 'diff', '--cached', '--binary', f'--output={pf}')
                    _g(p, 'reset', '-q')
                    said = f'WIP commit refused (exit {r.code}), patch {pf}'
                else:
                    ahead += 1
            if ahead:
                r = stops.push(p, '-q', 'origin', f'HEAD:refs/heads/{b}', timeout=120, branch=b)   # param-ok: hang bound
                last = ((r.out or '') + '\n' + (r.err or '')).strip().splitlines()
                said = f"{said}; push refused: {last[-1].strip() if last else ''}" if r.code else f'{said}; WIP pushed to origin/{b}'
            lines.append(f'orphan rescue {b}: {said}')
        dead = [r for r in all_ if r not in rows and orphan_live(p, b, [r])]
        dead.sort(key=lambda r: (str(r.get('status')) != 'left', str(r.get('beat') or '')), reverse=True)   # a cleanly left row last
        d = dead[0] if dead else {}
        if not dirty and content_landed(kit, b, f'origin/{base}'):
            rl = _drop_cmd(base)
        elif d.get('agent'):
            ag, run, ho = d['agent'], str(d.get('run') or ''), str(d.get('handoffBrief') or '')
            of, dr, hl = (f'run {run} of ' if run else ''), (f' -Run {run}' if run else ''), (f' and its handoff {ho}' if ho else '')
            un = '' if (st := units.state(d)).get('done') else st.get('unit')
            rl = format_agent(d['type'], f'go on with {run or ag}', f'Work unit {un}. First call: bossy.py board join -Unit {un}; it prints your order, place and next step.') if un else format_agent(d.get('type') or 'kitty', f'resume {run or ag}',
                              f"Resume {of}{ag} ({d.get('subject') or ''}): it died with unlanded work ({said}). "
                              f'Read first: python -X utf8 {_dev()} checkpoint -Agent {ag}{dr} -Read{hl}; its kind and next step are there. '
                              f'Continue in its worktree {p} (branch {b}; board check -Worktree claims it), never a second one; land through bossy.py land take.')
        else:
            rl = format_agent('kitty', f'recover orphan {b}', f'Kind recover. Orphan {osp.basename(p)}: branch {b} ({p}), no board row: {said}. '
                              f'Compare with origin/{base}, then land, fold or drop it with the reason; remove its worktree and branch.')
        save({'name': osp.basename(p), 'kind': 'kit worktree', 'path': p, 'branch': b, 'agent': str(d.get('agent') or ''),
              'files': [x[3:] for x in dirty], 'idleMin': mins, 'done': said, 'rescued': fix, 'patch': pf, 'relaunch': rl, 'dated': bool(ts)})
    me = _g1(kit, 'config', 'user.email')   # a shared kit origin: only this person's branches
    for ln in _g(kit, 'for-each-ref', '--format=%(refname:short) %(committerdate:iso-strict) %(authoremail)', 'refs/remotes/origin/kit/')[1]:
        rb, rt, ra = (ln.split(' ', 2) + ['', ''])[:3]
        b = re.sub(r'^origin/', '', rb)
        if b in seen or b == train or b in t_brs or (me and ra.strip('<>') != me) or orphan_live('', b, rows):
            continue
        mins = int(util.minutes_since(rt, now) or 0)
        n = _count(kit, f'origin/{base}..{rb}')
        if not n or mins < grace:
            continue
        save({'name': b.replace('/', '-'), 'kind': 'kit branch', 'path': '', 'branch': b, 'files': [], 'idleMin': mins, 'done': f'{n} commit(s) not on {base}',
              'rescued': False, 'relaunch': _drop_cmd(base) if content_landed(kit, rb, f'origin/{base}') else
              format_agent('kitty', f'recover orphan {b}', f'Kind recover. Orphan branch {rb}, {n} commit(s) not on origin/{base}, '
                           f'idle {mins // 60} h: land, fold or drop it with the reason, then delete the branch.')})
    return lines


def _dev():
    return osp.join(paths.KITLIB, 'crafty', 'crafty.py')


LANDED = 'its work is on origin/'   # nothing is lost: a script drops it, no red row


def _drop_cmd(base):
    """The relaunch of a branch whose work is already on the base: a script drops it, no agent."""
    return f"{LANDED}{base}: python -X utf8 {osp.join(paths.KITLIB, 'bossy', 'kitbag.py')} audit recover --fix drops it (once nothing runs)"


# ---- slot: a pool slot lease with no live holder past the grace (supervise -AutoFix)
def orphan_slot(ls):
    """Save orphan pool slot WIP to origin/wip/<branch>, record relaunch marker, and release slot."""
    from _kit import leases
    path, br, repo, agent = str(ls.get('path') or ''), str(ls.get('branch') or ''), str(ls.get('repo') or ''), str(ls.get('agent') or '')
    wip = host.wip_snapshot(path, 'orphan') if br and osp.exists(path) else ''
    if re.match(r'^wip: (pushed|push refused|origin/wip/.* already)', wip or ''):
        tf = _g1(path, 'rev-parse', '--path-format=absolute', '--git-path', 'claude-target')
        tgt = ((jsonio.read_text(tf) or '').splitlines() or [''])[0].strip() if tf and osp.exists(tf) else re.sub(r'^origin/', '', _g1(repo, 'symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD'))
        m, rn = re.match(r'^([a-z]+)-', agent), osp.basename(repo.rstrip('\\/'))
        save({'name': re.sub(r'\W+', '-', f"{ls.get('slot')}-{br}"), 'kind': 'pool slot', 'agent': agent, 'path': '', 'slot': path, 'repo': repo, 'branch': br, 'target': tgt,
              'files': [x[3:] for x in _g(path, 'status', '--porcelain')[1]], 'idleMin': int(float(ls.get('graceMin') or 0)), 'done': wip,
              'rescued': not re.search('refused|NOT the', wip), 'patch': '',
              'relaunch': format_agent(m.group(1) if m else 'devy', f'resume {agent}',
                                       f'Resume {agent} from its checkpoint (python -X utf8 {_dev()} checkpoint -Agent {agent} -Read): crafty.py wt lease -Branch {br} '
                                       f'-Repo {rn} -Agent <new id> gets the slot back with its work; ' + ('what was not pushed is only on this disk.' if re.search('refused|NOT the', wip) else f'origin/wip/{br} holds the same work.'))})
    with leases.lease_reason(f"reclaim: no live holder for {ls.get('graceMin')} min"):
        out = util.kit_cmd('dev', ['wt', 'release', '-Dir', path]).out.splitlines()
    r = out[-1] if out else ''
    return f'{wip}; {r}' if wip else r


# ---- records: open ones; a closed record (nothing left on disk, its branch landed, pushed or gone) is removed
def _remote_heads(repo, branches):
    """The refs origin has of these branches and their wip/ copies, in one call; None on an error (every record is kept)."""
    r = proc.run_exe('git', ['-C', repo, 'ls-remote', '--heads', 'origin', *(f'refs/heads/{p}{b}' for b in branches for p in ('', 'wip/'))], timeout=30)   # param-ok: hang bound
    return None if r.code else {x.split('\t')[-1].strip() for x in str(r.out or '').splitlines()}


def _tip(repo, b):
    return _g1(repo, 'rev-parse', '-q', '--verify', f'refs/heads/{b}') or _g1(repo, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/{b}')


TASK_DONE = ('inTest', 'promoted', 'closed')   # a product branch's task past the code step: its WIP is stale


def task_done(branch):
    """(task id, status) when the branch names a tracker task in test, promoted or closed, else None (no id, a tracker error)."""
    from _kit import tracker
    try:
        m = re.search(tracker.task_tag_rx() or r'(?!)', branch)
        tid = m and (m.groupdict().get('id') or m.group(0))
        st = str((tracker.get_task(tid) or {}).get('status') or '') if tid else ''
        return (tid, st) if st and tracker.status_key(st) in TASK_DONE else None
    except Exception:
        return None


def orphan_records(kit=None, dropped=None, stored=False):
    """List open orphan records (each annotated with 'file'); a retired branch (orphan done) stays out while its tip is the retired one;
    dropped (a list: supervise only, one tracker read per slot record): a pool slot record whose task is in test, promoted or closed
    and whose work is all on origin is removed and named there.
    stored (health): the records as their files hold them, no origin call and no count per record (50 records: 71 processes, 2
    ls-remote); each sweep verifies and removes them."""
    kit = kit or paths.KIT_DIR
    if stored:
        return _stored(kit)
    base, recs, once = orphan_base(kit), list(util.read_json_files(paths.kit_path('orphans'))), threading.Lock()
    retired = {str(o.get('branch') or ''): str(o['retired'].get('head') or '') for o in recs if isinstance(o.get('retired'), dict)}
    on_origin, refs = {}, {}   # repo -> _remote_heads of all its remote-only records; its local refs in one listing (12-26: 260 rev-parse calls a sweep)

    def gone(repo, b):
        with once:
            if repo not in on_origin:
                on_origin[repo] = _remote_heads(repo, sorted({str(x.get('branch') or '') for x in recs if (str(x.get('repo') or '') or kit) == repo and not x.get('path')}))
        return on_origin[repo] is not None and not on_origin[repo] & {f'refs/heads/{b}', f'refs/heads/wip/{b}'}
    for repo in {str(o.get('repo') or '') or kit for o in recs}:
        c, rows = _g(repo, 'for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads', 'refs/remotes/origin')
        refs[repo] = None if c and osp.isdir(repo) else dict(x.split(' ') for x in rows)

    def check(o):
        was = {k: v for k, v in o.items() if k not in ('_file', 'file')}   # as its file holds it
        f, repo, b = o.pop('_file'), str(o.get('repo') or '') or kit, str(o.get('branch') or '')
        if b == _train():   # the land train's own branch is never orphan work
            os.remove(f)
            return None
        have = refs[repo]
        if have is None:   # not listed now: no proof that a branch is gone
            return {**o, 'file': f}
        heads = [x for x in (f'refs/heads/{b}',) if x in have]
        remotes = [x for x in (f'refs/remotes/origin/{b}', f'refs/remotes/origin/wip/{b}') if x in have]
        left = (o.get('path') and osp.exists(str(o['path'])) and bool(_g(str(o['path']), 'status', '--porcelain')[1])) or _patch_key(o) not in ('', (o.get('retired') or {}).get('patch'))
        tip = have.get(f'refs/heads/{b}') or have.get(f'refs/remotes/origin/{b}') or ''
        if not left and tip and retired.get(b) == tip:   # out whatever its commits say: no count and no tracker read for it (12-30: 42 of 56 records); its record file stays until the branch is gone
            return None
        if dropped is not None and o.get('kind') == 'pool slot' and (td := task_done(b)):
            if not left and not any(_count(repo, x, '--not', '--remotes=origin') for x in heads):   # nothing only on disk: safe to drop
                os.remove(f)
                wip = f', its WIP (origin/wip/{b}) is stale' if f'refs/remotes/origin/wip/{b}' in remotes else ''
                dropped.append(f"ORPHAN retired: {o.get('name')}: task {td[0]} is {td[1]}{wip}")
                return None
            o['done'] = f"{o.get('done')}; task {td[0]} is {td[1]} but local work is on no origin branch"
        if remotes and not heads and not o.get('path') and gone(repo, b):
            remotes = []   # deleted on origin, the fetch has not pruned it yet
        if o.get('kind') == 'kit worktree' and heads and not _count(repo, heads[0], '--not', f'--exclude=origin/{b}', f'--exclude=origin/wip/{b}', '--remotes=origin'):
            remotes = []   # its tip on an origin ref not its own or its rescue's (pushed under another name): nothing to lose
        tgt = str(o.get('target') or '') or base
        # a remote branch is open while it holds commits on neither the target nor another origin branch (a rescue copy of
        # work pushed elsewhere closes; its own rescue and checkpoint copy are one work, not elsewhere: stays open); a local
        # branch while its commits are on no origin branch (git --exclude under --remotes matches without the refs/remotes/ prefix)
        on = [f'origin/{tgt}'] if f'refs/remotes/origin/{tgt}' in have else []   # a deleted target fails the count for ever
        open_ = (any(_count(repo, x, '--not', *on, f'--exclude=origin/{b}', f'--exclude=origin/wip/{b}', '--remotes=origin') for x in remotes)
                 or any(_count(repo, x, '--not', '--remotes=origin') for x in heads))
        if not left and not open_:
            if jsonio.read_json(f) == was:   # a rescue running now may have saved a newer one
                os.remove(f)
            return None
        if not left and not tip and retired.get(b) == '':   # retired with the branch gone (only its wip copy left): stays retired
            return None
        o['file'] = f
        return o
    out = [o for o in _side_by_side(check, recs) if o]
    if dropped:
        dropped.sort()   # threads append as they finish
    return out


def _stored(kit):
    """The record files less the retired ones: one ref listing per repo that has one, a status where its worktree still is."""
    recs, refs, out = list(util.read_json_files(paths.kit_path('orphans'))), {}, []
    retired = {str(o.get('branch') or ''): o['retired'] for o in recs if isinstance(o.get('retired'), dict)}
    for o in recs:
        b, repo = str(o.get('branch') or ''), str(o.get('repo') or '') or kit
        if b == _train():
            continue
        r = retired.get(b)
        if r and _patch_key(o) in ('', r.get('patch')) and not (o.get('path') and osp.exists(str(o['path'])) and _g(str(o['path']), 'status', '--porcelain')[1]):
            if repo not in refs:
                c, rows = _g(repo, 'for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads', 'refs/remotes/origin')
                refs[repo] = None if c else dict(x.split(' ') for x in rows)
            have = refs[repo]   # None: not listed, nothing proves the tip is the retired one
            if have is not None and str(r.get('head') or '') == (have.get(f'refs/heads/{b}') or have.get(f'refs/remotes/origin/{b}') or ''):
                continue
        out.append(o)
    return out


# ---- flags: supervise and SessionStart
def _holds(repo, sha, ref):
    """sha has all of ref's work: a merge of ref into it changes nothing. A conflict, a later edit of the same lines or a failed read: no proof."""
    c, tree = _g(repo, 'merge-tree', '--write-tree', sha, ref)
    return not c and bool(tree) and tree[0].strip() == _g1(repo, 'rev-parse', f'{sha}^{{tree}}')


def _taken_up(o):
    """A live lease holds the record's branch again, or its landing job's commit holds every tip of the branch (a patch file is work no commit took)."""
    from _kit import leases
    from bossy.lib import land_jobs
    b, repo = str(o.get('branch') or ''), str(o.get('repo') or '') or paths.KIT_DIR
    if not b:
        return False
    if o.get('kind') == 'pool slot':
        return any(isinstance(ls, dict) and ls.get('branch') == b and paths.same(str(ls.get('repo') or ''), repo) and not ls.get('released') and leases.live(ls) for ls in util.read_json_files(paths.kit_path('wt-slots')))
    j = land_jobs.job_of(b) or {}
    if not j.get('landed') or _patch_key(o) or (o.get('path') and osp.exists(str(o['path']))):
        return False
    tips = [t for r in (f'refs/heads/{b}', f'refs/remotes/origin/{b}', f'refs/remotes/origin/wip/{b}') if (t := _g1(repo, 'rev-parse', '-q', '--verify', r))]
    return bool(tips) and all(_holds(repo, str(j['landed']), t) for t in tips)


def in_mr(o):
    """(head, whole) of a rescued slot branch's open or merged MR. whole: it holds the work (_holds); else its head is only newer than the
    rescue (reworked, left out, or only the trunk merged in: to compare). ('', False): no such MR; a failed read: as last proved (handedIn)."""
    b, repo = str(o.get('branch') or ''), str(o.get('repo') or '')
    if o.get('kind') != 'pool slot' or not (o.get('rescued') and b and repo):
        return '', False
    try:
        mrs = host.invoke('mr.list', {'repo': host.host_project(osp.basename(repo.rstrip('\\/')), raw=True), 'source_branch': b, 'state': 'all'})
    except Exception:
        mrs = None
    if mrs is None:
        return str(o.get('handedIn') or ''), bool(o.get('handedIn'))
    made, wip = (lambda ref: int(_g1(repo, 'log', '-1', '--format=%ct', ref) or 0)), f'refs/remotes/origin/wip/{b}'
    heads, at = [str(m['sha']) for m in mrs if m.get('state') in ('opened', 'merged') and m.get('sha')], made(wip)
    if sha := next((s for s in heads if _holds(repo, s, wip)), ''):
        return sha, True
    return next((s for s in heads if at and made(s) > at), ''), False


def _workers(now, board):
    """The rows that own work now: live, not paused (a stopped agent's record stays listed, as held), no reviewer."""
    rows = _live_rows(util.read_json_files(paths.kit_path('board')) if board is None else board, now or util.now(), util.fparam('idle.graceMinutes', 10))
    return [r for r in rows if not r.get('paused') and r.get('type') != 'revy']


def _loose(o):
    """A record's work that is in no commit of its branch: a patch file, a dirty (or unread) worktree, a newer checkpoint copy with more in it."""
    p = str(o.get('path') or '')
    c, rows = _g(p, 'status', '--porcelain') if p and osp.exists(p) else (0, [])
    if c or rows or _patch_key(o):
        return True
    b, repo = str(o.get('branch') or ''), str(o.get('repo') or '') or paths.KIT_DIR
    tip, wip = _tip(repo, b), _g1(repo, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/wip/{b}')
    made = lambda x: int(_g1(repo, 'log', '-1', '--format=%ct', x) or 0)   # noqa: E731
    return bool(tip and wip and wip != tip and made(wip) >= made(tip) and not _holds(repo, tip, wip))


def _handed_over(recs, rows):
    """The kit branches whose tip a handoff message names to a live agent (the landing helper; the coordinator lands nothing): one more commit ends it."""
    from bossy.lib import supervise_report
    said = []
    for a in {str(r.get('agent') or '') for r in rows if r.get('type') != 'coordinator'} - {'', 'coordinator'}:
        if osp.isfile(f := supervise_report.inbox_file(a)):
            with open(f, encoding='utf-8-sig', errors='replace') as fh:
                said += [x for x in fh if '"handoff"' in x]
    out = set()
    for o in recs if said else ():
        b, repo = str(o.get('branch') or ''), str(o.get('repo') or '') or paths.KIT_DIR
        hit = [x for x in said if re.search(rf'(?<![\w/.-]){re.escape(b)}(?![\w/-])', x)] if b.startswith('kit/') else []
        tip = _tip(repo, b) if hit else ''
        if tip and any(tip.startswith(s) for x in hit for s in re.findall(r'\b[0-9a-f]{7,40}\b', x)) and not _loose(o):
            out.add(b)
    return out


def _commits(repo, *range_):
    """{author, author time and subject (as land_train.carried): newest commit time}: a rebase or a solved conflict keeps the three."""
    got = {}
    for x in _g(repo, 'log', '--format=%ct %ae %at %f', *range_, '--')[1]:
        ct, key = x.split(' ', 1)
        got[key] = max(int(ct), got.get(key, 0))
    return got


def _in(mine, there):
    """Every commit is there, none remade (amended) after it was taken."""
    return all(there.get(k, 0) >= ct for k, ct in mine.items())


def _joined(o, heads):
    """(head, whole) of a kit record whose every commit was taken into other work. whole: main with a live agent's branch (heads: its worktree, its
    commit) has them; else main alone has them, with other content (the same content: LANDED): to compare. ('', False): a commit or a file is in neither."""
    b, repo = str(o.get('branch') or ''), str(o.get('repo') or '') or paths.KIT_DIR
    base, tip = f'origin/{orphan_base(repo)}', _tip(repo, b)
    fork = _g1(repo, 'merge-base', base, tip) if tip else ''
    mine = _commits(repo, tip, f'^{base}') if fork else {}
    if not mine or str(o.get('relaunch')).startswith(LANDED) or _loose(o):
        return '', False
    main = _commits(repo, base, f'^{fork}')
    if _in(mine, main):
        return _g1(repo, 'rev-parse', base), False
    got = next((h for p, h in heads if p != _full(o.get('path') or '') and _in(mine, {**main, **_commits(repo, h, f'^{fork}')})), '')
    return got, bool(got)


def _heads(rows):
    """(worktree, commit) of each worktree these rows claim and of each branch the train or a landing job owns."""
    from bossy.lib import land_train
    try:
        boarded = land_train.land_busy()[1]
    except Exception:
        boarded = set()
    at = {_full(w): str(w) for r in rows for w in config.split_list(r.get('worktrees') or []) if osp.isdir(str(w))}
    got = [(p, _g1(w, 'rev-parse', 'HEAD')) for p, w in at.items()] + [('', _tip(paths.KIT_DIR, b)) for b in boarded if b]
    return [x for x in got if x[1]]


def _handed_in(o, heads=()):
    """in_mr, for a kit record _joined; the head that holds the whole work is kept in the record (handedIn; a newer rescue's save drops it): session start
    reads it and asks no host."""
    (sha, whole), f = _joined(o, heads) if str(o.get('kind')).startswith('kit ') else in_mr(o), str(o.get('file') or '')
    kept = sha if whole else ''
    if kept != str(o.get('handedIn') or '') and isinstance(was := jsonio.read_json(f) if osp.isfile(f) else None, dict):
        jsonio.write_atomic(f, json.dumps({**was, 'handedIn': kept}, ensure_ascii=False, indent=2))
    return sha, whole


def unowned(recs, now=None, board=None):
    """The records no live agent works on now, none took up again (_taken_up) and no train carries: a record outlives its agent's return
    (12-23: 10 beats of ORPHAN on a branch its agent had rejoined)."""
    from bossy.lib import land_train
    rows = _workers(now, board)
    try:
        boarded = land_train.land_busy()[1]
    except Exception:
        boarded = set()
    claims = [{**r, 'run': ''} if r.get('worktrees') else r for r in rows]   # its worktrees say what it works on, its run only when it claims none
    left = [o for o in recs if o.get('branch') not in boarded and not orphan_live(o.get('path'), o.get('branch'), claims if o.get('path') else rows) and not _taken_up(o)]
    over = _handed_over(left, rows)
    return [o for o in left if o.get('branch') not in over]


def _quiet(recs):
    """The records no live process works on (_worked_in): one process list for all."""
    here = lambda o: o.get('path') if o.get('path') and osp.isdir(str(o['path'])) else ''   # noqa: E731
    shells = _shells_at() if any(here(o) or _agent_of(o) for o in recs) else []
    return [o for o in recs if not _worked_in(here(o), shells, [_agent_of(o)])]


NO_RESCUE = 'orphan rescue: nothing to push'


def supervise_prefetch_orphans(sw=None):
    """An auto-fix sweep starts the scan and rescue detached (12-23: one push at its 120 s limit used up half the sweep); the last
    round's rescue lines are printed now, its records are in the ORPHAN flags."""
    if sw is not None and sw.auto_fix and paths.KIT_DIR and sw.within('orphans'):
        t0 = time.time()
        try:
            for x in (x for x in sw.background('orphan rescue', 'bossy', ['orphan', 'rescue']) if x != NO_RESCUE):
                if x.startswith('WATCH '):
                    sw.flag('WATCH', x[6:], 'bossy.py orphan rescue')
                else:
                    sw.line(x)
        finally:
            sw.ran['orphans'] = round(time.time() - t0, 2)   # its learned cost and the calls log's sweep line


def _agent_of(o):
    """The agent whose work a record holds (an older pool slot record names it only in its relaunch line)."""
    m = re.search(r'-Agent ([\w-]+)', str(o.get('relaunch') or ''))
    return str(o.get('agent') or (m[1] if m else ''))


def _area_of(o):
    """What a person knows the work by: a slot's area (its agent without the role), a kit record's run."""
    a = re.sub(r'^[a-z]+-', '', _agent_of(o)) if o.get('kind') == 'pool slot' else ''
    return a or re.sub(r'^kit/', '', str(o.get('branch') or '')) or str(o.get('name'))


def _gate(o):
    """Whose work a record holds, for crash_gate.ask_first."""
    return {'agent': _agent_of(o), 'path': o.get('path') or '', 'branch': o.get('branch') or ''}


def supervise_flags_orphans(auto_fix=False, at=None, kit=None, board=None, sw=None):
    """Emit ORPHAN flags (ACT; WATCH once handed in, in_mr) for every open orphan record during supervise sweep (an auto-fix sweep's scan runs detached)."""
    kit, at = kit or paths.KIT_DIR, at or util.now()
    if not kit:
        return []
    if not (sw is not None and auto_fix):
        orphan_work(now=at, auto_fix=auto_fix, kit=kit, board=board)
    dropped = []
    recs = _quiet(unowned(orphan_records(kit, dropped), at, board))
    heads = _heads(_workers(at, board)) if any(str(o.get('kind')).startswith('kit ') for o in recs) else []
    out = [{'level': 'INFO', 'what': r, 'kind': 'ORPHAN', 'action': 'Nothing to do.'} for r in dropped]
    from bossy.lib import crash_gate
    for o, (sha, whole) in zip(recs, _side_by_side(lambda o: _handed_in(o, heads), recs)):
        if whole:
            continue
        lvl, do = ('WATCH', f"All its commits are on main ({sha[:9]}), some changed there: compare them, then bossy.py orphan done -Name {o.get('name')} -Why <reason>; work missing there: {o.get('relaunch')}") \
            if sha and str(o.get('kind')).startswith('kit ') else ('WATCH', f"Its MR's head {sha[:9]} is newer but not all of origin/wip/{o.get('branch')}: compare them, then bossy.py orphan done -Name {o.get('name')} -Why <reason>; work missing there: {o.get('relaunch')}") \
            if sha else ('WATCH' if str(o.get('relaunch')).startswith(LANDED) else 'ACT', o.get('relaunch'))
        age = int(util.minutes_since(o.get('since'), at) or 0)
        out.append({'level': lvl, 'what': f"ORPHAN: {_area_of(o)}: {o.get('kind')} {o.get('name')} ({o.get('branch')}), idle {age} min: {o.get('done')}", 'kind': 'ORPHAN',
                    'who': str(o.get('name')), 'age': f'{age} min', 'problem': str(o.get('done')), 'action': f"{do} (record {o['file']})", 'gate': _gate(o)})
    return crash_gate.gate_flags(out, sw)


def health_lines_orphans(kit=None):
    """Emit SessionStart orphan reminder lines so abandoned work is noticed across sessions."""
    from bossy.lib import crash_gate
    once = types.SimpleNamespace()
    n = [o for o in unowned(orphan_records(kit, None, True)) if not o.get('handedIn') and not crash_gate.ask_first(**_gate(o), once=once)]
    if not n:
        return None
    names = ', '.join(f"{o.get('name')} {o.get('branch')}" for o in n[:4])
    return (f'ORPHAN WORK: {len(n)} open at the last sweep ({names}): bossy.py orphan list checks them; relaunch each still open from its record '
            '(bossy.py supervise lists the prompts); '
            'checked and kept out of main: bossy.py orphan done -Name <record> -Why <reason>')


# ---- status agents: bossy status -Agents (claims vs what lives)
def status_agents(now=None, board=None, grace_min=None):
    """Classify live vs STALLED (live holder, silent agent) vs DEAD agents from heartbeat/transcript timestamps."""
    now = now or util.now()
    grace = util.fparam('idle.graceMinutes', 10) if grace_min is None else float(grace_min)
    rows = [r for r in (board if board is not None else util.read_json_files(paths.kit_path('board'))) if str(r.get('status')) != 'left']
    out = []
    for r in sorted(rows, key=lambda r: (str(r.get('run') or ''), str(r.get('agent') or ''))):
        h = _holder_state(r)
        bm = util.minutes_since(r.get('beat'), now)
        bm = int(bm) if bm is not None else None
        tx = str(r.get('transcript') or '')
        tm = int((now.timestamp() - osp.getmtime(tx)) // 60) if tx and osp.exists(tx) else None
        st = ('paused' if r.get('paused') else 'live' if any(x is not None and x < grace for x in (bm, tm)) else 'STALLED' if h is True
              else 'DEAD' if h is False or bm is not None else 'unknown')
        out.append({'agent': str(r.get('agent') or ''), 'run': str(r.get('run') or ''), 'claims': str(r.get('status') or ''), 'state': st,
                    'holder': '?' if h is None else 'alive' if h else 'gone', 'beatMin': bm, 'transcriptMin': tm,
                    'worktrees': ', '.join(config.split_list(r.get('worktrees') or []))})
    return out


def format_status_agents(rows):
    """Format board agent status rows for display."""
    if not rows:
        return ['agents: no board row claims to run']
    fmt = '{:<28} {:<24} {:<8} {:<7} {:<6} {}'
    out = [fmt.format('agent', 'run', 'state', 'holder', 'beat', 'transcript')]
    out += [fmt.format(x['agent'], x['run'], x['state'], x['holder'], f"{x['beatMin']}m" if x['beatMin'] is not None else '-',
                       f"{x['transcriptMin']}m" if x['transcriptMin'] is not None else '-') for x in rows]
    bad = [x for x in rows if x['state'] in ('DEAD', 'STALLED')]
    if bad:
        out.append(f'{len(bad)} claim to run but are silent: bossy.py supervise rescues their work (ORPHAN) and prints the relaunch')
    return out


# ---- verb: bossy.py orphan list | rescue | done
def orphan(action: Literal['list', 'rescue', 'done'] = 'list', *, name='', why='', kit=None):
    """List open orphan records, scan and push unclaimed work (rescue), or retire one (done): its branch stays out of ORPHAN flags until its tip moves."""
    if action == 'rescue':
        lk, mac = osp.join(paths.kit_path('cache', create=True), 'orphan-rescue.lock'), sys.platform == 'darwin'   # one at a time, as supervise.server_sweep
        fd = locks.try_lock(lk, stale=2400) if mac else locks.try_hold(lk)   # param-ok: past background_call's 30 min hang kill
        if fd is None:
            print('orphan rescue: another one runs')
            return 0
        try:
            util.emit(orphan_work(auto_fix=True, kit=kit) or [NO_RESCUE])
        finally:
            os.close(fd)
            if mac:
                os.remove(lk)
        return 0
    recs = orphan_records(kit)
    if action == 'list':
        free = {o.get('file') for o in _quiet(unowned(recs))}
        note = lambda o: "its work is in a merge request or a live agent's branch: start nobody; " if o.get('handedIn') else '' if o.get('file') in free else 'an agent works on it: start nobody; '
        util.emit([f"{o.get('name')}  {o.get('kind')}  {o.get('branch')}: {note(o)}{o.get('done')}" for o in recs] or ['orphans: none open'])
        return 0
    if not (name and why.strip()):
        print('usage: bossy.py orphan done -Name <record|branch> -Why <reason>')
        return 2
    hit = [o for o in recs if name in (o.get('name'), o.get('branch'))]
    if not hit:
        print(f"orphan done: no open record {name} (open: {', '.join(str(o.get('name')) for o in recs) or 'none'})")
        return 1
    for o in hit:
        if o.get('path') and osp.exists(str(o['path'])) and _g(str(o['path']), 'status', '--porcelain')[1]:
            print(f"orphan done: {o.get('name')} still has work on disk (dirty worktree): commit it, or wt remove it once it is saved")
            return 1
        f, b = o.pop('file'), str(o.get('branch') or '')
        o['retired'] = {'at': paths.kit_stamp(), 'why': why.strip(), 'head': _tip(str(o.get('repo') or '') or kit or paths.KIT_DIR, b), 'patch': _patch_key(o)}
        jsonio.write_atomic(f, json.dumps(o, ensure_ascii=False, indent=2))
        print(f"retired: {o.get('name')} ({b} at {o['retired']['head'][:8] or 'no tip'}): {o['retired']['why']}; a new commit or dirty file reopens it")
    return 0
