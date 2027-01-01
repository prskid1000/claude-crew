"""Worktree lease and release verbs: `wt lease`, `wt release` (moved from wt_pool.py; wt_pool re-exports the names).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L19-437 lease · L440-634 release"""
import contextlib, importlib, json, os, re, time
import os.path as osp

from _kit import clock, config, host, leases, params, paths
from _kit.jsonio import read_json, read_state, read_text, write_atomic
from _kit.leases import live_lease_row, slot_file
from _kit.locks import locked
from _kit.proc import git
from crafty.lib.wt_pool import (
    NoWorktreeList, WtError, _conf, _full, _is_task_id, _lines, _mtime, _same, _st_path, add_wt_root, branch_line, branch_verdict, delete_branch,
    checkout_name, del_meta, g, git_dir, lease_session, meta, pool_size, pool_waiter_gone, read_slot_lease, resolve_wt_repo,
    NO_STATUS, eol_git, keep_branch_rx, keep_tip, open_op, set_index_format, set_meta, slot_leaf, slot_name, slots, use_pool_total, wt_dirty,
)


# ---- lease: wt lease / pool slot allocation (o = parsed wt CLI namespace)
def branch_refs(repo):
    """The local branches and what origin has now (a stale origin/<x> ref is not trusted), as refnames."""
    return _lines(git(repo, 'for-each-ref', '--format=%(refname)', 'refs/heads')) + [x.split('\t')[-1] for x in _lines(git(repo, 'ls-remote', '--heads', 'origin'))]


def new_branch_clash(repo, branch, refnames=None):
    """ref_name_clash against branch_refs."""
    return ref_name_clash(branch, branch_refs(repo) if refnames is None else refnames)


def ref_name_prefix(branch, refnames):
    """A name that starts exactly one existing branch (a cut-off copy of it) -> that branch, else ''."""
    if not re.match(r'[^/]+/(?:[A-Z]+-[a-z0-9]+|[a-z0-9]+)-', branch):   # the cut keeps <type>/ and the whole task tag: a stub never takes another's branch
        return ''
    hit = {n for n in (re.sub(r'^refs/(?:heads|remotes/origin)/', '', r) for r in refnames) if n.startswith(branch) and n != branch and not n.startswith(branch + '/')}
    return next(iter(hit)) if len(hit) == 1 else ''


def ref_name_clash(branch, refnames):
    """A new branch name that is a parent or a child path of an existing branch (`fix` vs `fix/x`) -> that branch, else ''."""
    have = {re.sub(r'^refs/(?:heads|remotes/origin)/', '', r) for r in refnames}
    parts = branch.split('/')
    return next((n for n in sorted(have) if n.startswith(branch + '/') or n in {'/'.join(parts[:i]) for i in range(1, len(parts))}), '')


def prior_named_override(task):
    """Return override reason when prior-work check found only sibling launch-named tasks, else ''."""
    import time
    np = (read_state(paths.task_file(task)) or {}).get('prior') or {} if task else {}
    nf = [f for f in np.get('found') or [] if f and f.get('kind') not in ('', None, 'doc', 'qa')]
    at = clock.parse(np.get('at'), naive=True)
    if not nf or any(f.get('kind') != 'task' for f in nf) or not at or (clock.now(naive=True) - at).total_seconds() / 3600 >= params.num('prior.validHours'):
        return ''
    ld = paths.kit_path('launches')
    for n in sorted(os.listdir(ld)) if osp.isdir(ld) else []:
        f = osp.join(ld, n)
        if n.endswith('.json') and _mtime(f) > time.time() - 14 * 86400:
            na = (read_json(f) or {}).get('areaTasks')
            if isinstance(na, dict) and task in [str(v) for v in na.values()]:
                return f"launch-named {task}: only like-titled tasks ({', '.join(str(x.get('ref')) for x in nf)})"
    return ''


def _task_items():
    try:
        return importlib.import_module('crafty.lib.task_items')
    except ImportError as e:
        raise NotImplementedError('crafty.lib.task_items (task_branch, test_task_branch) is not ported yet') from e


def branch_of_task(o, verb, tail):
    """The task's standard branch; a task the tracker does not give: the refusal ends with the command that needs no task."""
    try:
        return _task_items().task_branch(o.task)
    except RuntimeError as e:
        from _kit import net, tracker
        gone = tracker.task_gone(e)
        if not gone and (net.transient(str(e)) or re.search(tracker.AUTH_RX + r'|has no kit key|not on PATH', str(e))):   # a fault, or the task is there
            raise
        raise WtError(f"{e}\n{'no tracker task for ' + o.task if gone else 'if the tracker has no task ' + o.task + ' (look first)'}: crafty.py wt {verb} -Repo {o.repo or '<repo>'} -Branch fix/{paths.slug(o.task).lower()}{tail} "
                      f"-Override '{o.task} has no tracker task'") from None


def _dump(o):
    return json.dumps(o, indent=2, default=str)


def _prior_gate(o, repo, what, claim_it=True):
    """wt new / lease's prior-work gate + the task index claim (tracker.assert_prior, jsonio.update_task_index)."""
    from _kit.jsonio import update_task_index
    from _kit.tracker import assert_prior, task_tag_rx
    tx = task_tag_rx()
    m = re.search(tx, o.branch) if tx else None
    tk = o.task or (m.group('id') if m and 'id' in m.groupdict() else '')
    assert_prior(tk, repo, f'{what} {o.branch}', o.override or prior_named_override(tk), o.branch)
    if tk and claim_it:
        def claim(x):
            if x.get('prior'):
                x['prior']['claimed'] = list(dict.fromkeys([c for c in (x['prior'].get('claimed') or []) + [o.branch] if c]))
        update_task_index(tk, claim)
    return tk


def prior_reuse(task, repo):
    """The task's found prior branches in this repo (branch hits, and those holding its commits): what a refusal offers to resume."""
    leaf, out = lambda p: re.split(r'[\\/]', str(p or ''))[-1], []
    for f in ((read_state(paths.task_file(task)) or {}).get('prior') or {}).get('found') or []:
        if leaf(f.get('repo')) == leaf(repo):
            out += [f.get('ref')] if f.get('kind') == 'branch' else (f.get('branches') or []) if f.get('kind') == 'commit' else []
    shared = re.compile(keep_branch_rx(repo))   # a commit is also on staging / deploy branches: never a branch to lease
    names = dict.fromkeys(re.sub(r'^origin/', '', str(b)) for b in out if b)
    return [b for b in names if b not in ('HEAD', 'origin') and not shared.match(b)][:3]


def wt_lease(o):
    """Lease a pooled worktree slot for o.branch (queuing fairly when busy) and return summary lines."""
    import uuid
    from _kit import log as klog
    from _kit.host import resolve_target
    from _kit.leases import new_lease, update_lease, write_lease_log
    from _kit.net import poll_wait
    from _kit.proc import holder, pid_alive, pid_start
    from crafty.lib import wt as W
    if not o.agent:
        o.agent = str((klog.who() or {}).get('agent') or '')
    if str(o.branch or '').strip().lower() in ('unknown', 'none', 'null', '-', 'head'):   # a placeholder (HEAD too) is no branch: the current branch, the re-lease default or the missing-arg error follows
        o.branch = ''
    if not (o.repo and o.branch):
        here = o.dir or os.getcwd()
        top = git(here, 'rev-parse', '--show-toplevel').out.strip()
        cdir = git(here, 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip()
        if top and cdir and not _same(top, osp.dirname(cdir)):   # a linked worktree, never the main checkout's branch
            wt_repo = osp.dirname(cdir)
            o.repo = o.repo or wt_repo
            if not o.branch and _same(resolve_wt_repo(o.repo), wt_repo):
                o.branch = git(here, 'branch', '--show-current').out.strip()
    if not o.branch and o.agent and o.repo:   # a re-lease: this agent's newest branch on this repo
        try:
            rl_last = osp.basename(resolve_wt_repo(o.repo))
        except WtError:
            rl_last = ''
        if rl_last:
            lf, last = klog.log_file('leases'), ''
            for ln in (open(lf, encoding='utf-8', errors='replace').read().splitlines() if osp.exists(lf) else []):
                if '"kind":"slot"' in ln and '"event":"acquire"' in ln:
                    with contextlib.suppress(ValueError):
                        x = json.loads(ln)
                        if x.get('agent') == o.agent and x.get('branch') and str(x.get('name') or '').startswith(f'{rl_last}·'):
                            last = str(x['branch'])
            o.branch = last
            if o.branch and not git(resolve_wt_repo(o.repo), 'for-each-ref', '--count=1', f'refs/heads/{o.branch}', f'refs/remotes/origin/{o.branch}').out.strip():
                o.branch = ''   # merged and deleted: no default
            if o.branch:
                print(f'default:  -Branch {o.branch} (your last lease on {rl_last}; pass -Branch for another)')
    if not o.branch and o.task:
        o.branch = branch_of_task(o, 'lease', f" -Agent {o.agent or '<id>'}")
        print(f'branch:   {o.branch} (kitbag.py naming make branch)')
    elif o.task:
        _task_items().test_task_branch(o.task, o.branch)
    miss = sorted(k for k, v in {'-Repo': o.repo, '-Branch': o.branch, '-Agent': o.agent}.items() if not v)
    if miss:
        raise WtError(f"lease needs {' '.join(miss)}: wt lease -Repo <repo> -Branch <branch> -Agent <id> (-Agent: -Session <board session> or KIT_AGENT; -Repo / -Branch: run it in the linked worktree or pass -Dir <it>)")
    o.session = o.session or lease_session(o.agent, 'wt lease')
    repo = resolve_wt_repo(o.repo)
    rl, size = osp.basename(repo), pool_size(repo)
    if size < 1:
        raise WtError(f'wt lease: {checkout_name(repo)} has no pool (repos[].poolSize 0, or the kit itself): wt new')
    if not o.target:
        o.target = resolve_target(checkout_name(repo), list(o.paths or [])) or re.sub(r'^origin/', '', git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip())
        ts = host.repo_conf(checkout_name(repo), 'targets', []) or []
        lines = sorted({str(t.get('branch')) for t in (ts if isinstance(ts, list) else [ts]) if isinstance(t, dict) and t.get('branch')} | ({o.target} if ts else set()))
        if len(lines) > 1 and not o.paths and (own := branch_line(repo, o.branch, sorted(lines))):   # learny-11: an HM branch on main leased against the RM line
            o.target = own
            print(f"target:   {own} (the line {o.branch} was cut from; this repo has lines {', '.join(lines)}: -Target <line> overrides)")
        elif len(lines) > 1 and not o.paths:   # a two-line repo with no -Paths: the config default may not be this change's line
            print(f"target:   {o.target} (repos[].target; this repo has lines {', '.join(lines)}: -Target <line> or -Paths <files> picks yours)")
    if not o.target:
        raise WtError('wt lease: no target (repos[].target, origin/HEAD): pass -Target')
    g(repo, 'fetch', '-q', 'origin', o.target)
    remote_branch = git(repo, 'ls-remote', '--heads', 'origin', f'refs/heads/{o.branch}').out.strip()
    local_branch = git(repo, 'show-ref', '--verify', '--quiet', f'refs/heads/{o.branch}').code == 0
    if not local_branch and not remote_branch:   # a new branch: its name must not clash with a ref path, then wt new's prior-work gate
        refs = branch_refs(repo)
        clash = new_branch_clash(repo, o.branch, refs)
        if clash:
            raise WtError(f"wt lease: branch '{o.branch}' clashes with the existing branch '{clash}' (git cannot hold both: a branch name is a path): pass the full branch name (-Branch <kind>/<task>-<slug>) or -Task")
        ti = _task_items()   # tidy-24: -Branch last made a throwaway branch
        taskless = re.fullmatch(r'[a-z]+/[a-z0-9]+(?:-[a-z0-9]+)+', o.branch)   # <type>/<kebab words>: a branch with no task
        bad = ti._kb().plugin('naming').name_problem('branch', o.branch) if ti.naming_on() and not (o.override or taskless) else ''
        full = ref_name_prefix(o.branch, refs) if bad else ''
        if full:   # kitty-fix-18: a cut-off copy of an existing branch (its MR open) is that branch, leased as is
            print(f"branch:   {full} (the one existing branch '{o.branch}' starts: leased as is)")
            o.branch, bad = full, ''
            remote_branch = git(repo, 'ls-remote', '--heads', 'origin', f'refs/heads/{o.branch}').out.strip()
            local_branch = git(repo, 'show-ref', '--verify', '--quiet', f'refs/heads/{o.branch}').code == 0
        if bad:
            try:
                good = ti.task_branch(o.task) if o.task else ''   # learny-14: the error names a valid branch for the item
            except (RuntimeError, OSError, LookupError):   # a tracker or auth failure: no hint; a coding error still surfaces
                good = ''
            raise WtError(f"wt lease: new branch '{o.branch}' is off the naming standard ({bad}): -Task <id> names it, no -Branch re-leases your last one; "
                          + (f"valid name: {good}; " if good else '')
                          + (f"here {o.branch} is a task id: wt lease -Task {o.branch} (no -Branch) makes the standard name; " if _is_task_id(o.branch) else '')
                          + "a branch outside it on purpose: -Override '<why>'")
        try:
            if not full:
                _prior_gate(o, repo, 'wt lease', claim_it=not o.dry_run)
        except RuntimeError as e:
            from _kit.tracker import task_tag_rx
            why, tx = str(e), task_tag_rx()
            m = re.search(tx, o.branch) if tx else None
            tk = o.task or (m.group('id') if m and 'id' in m.groupdict() else '')
            reuse = prior_reuse(tk, repo) if 'already exists' in why and tk else []
            raise WtError('\n'.join([why] + [f'  reuse: crafty.py wt lease -Repo {o.repo} -Branch {b}' for b in reuse])) from None
    if o.dry_run:   # a preview: no wait file, slot lease, switch or branch (kitty 2026-12-10: -DryRun took a real slot)
        ss = slots(repo)
        held = [s for s in ss if (sl := read_slot_lease(s['file'])) and leases.live(sl)]
        on = next((s['name'] for s in ss if s['branch'] == o.branch), '')
        how = 'local branch' if local_branch else 'from origin' if remote_branch else f'new, from origin/{o.target}'
        print(f'dry run:  would lease {o.branch} ({how}) on {checkout_name(repo)}: {len(held)}/{size} slot(s) held' + (f'; {on} has it' if on else ''))
        return
    sdir = paths.kit_path('wt-slots', create=True)
    wdir = osp.join(sdir, 'wait')
    os.makedirs(wdir, exist_ok=True)
    pool_lock, wf, since = osp.join(sdir, f'{rl}.pool'), osp.join(wdir, f'{paths.slug(o.agent)}-{rl}.json'), paths.kit_stamp()
    slot_root = o.root or (_conf().worktree_roots or [''])[0]
    import time
    deadline, got, told, wfull = time.time() + o.wait_minutes * 60, None, False, {'total': ''}
    tok = uuid.uuid4().hex

    def own_wait():
        return str((read_slot_lease(wf) or {}).get('token') or '') == tok
    write_atomic(wf, json.dumps({'agent': o.agent, 'repo': rl, 'branch': o.branch, 'since': since, 'token': tok, 'pid': os.getpid()}, separators=(',', ':')))

    def poll():
        with locked(pool_lock):
            if osp.exists(wf):
                os.utime(wf)   # heartbeat: 3 min untouched = a dead waiter
            wfull['total'] = ''
            if not own_wait():
                return None
            ss = slots(repo)
            by_n = {s['n']: s for s in ss}
            ls = {s['n']: read_slot_lease(s['file']) for s in ss}
            reserved = []
            for n in range(1, size + 1):
                if n in by_n:
                    continue
                rf = slot_file(slot_leaf(n, rl))
                ro = read_slot_lease(rf)
                if ro and ro.get('creating') and leases.live(ro):
                    reserved.append(n)
                elif ro:
                    with contextlib.suppress(OSError):
                        os.remove(rf)
            mine = next((s for s in ss if ls[s['n']] and not ls[s['n']].get('parked') and ls[s['n']].get('agent') == o.agent and ls[s['n']].get('branch') == o.branch), None)
            if mine:   # already ours: a successor takes the session and the holder
                mo, nh = ls[mine['n']], holder()
                if ((o.session and str(mo.get('session') or '') != o.session) or str(mo.get('holderPid') or '') != str(nh.get('holderPid') or '')) \
                        and not live_lease_row(mo) and not (mo.get('holderPid') and pid_alive(int(mo['holderPid']), mo.get('holderStart'))):
                    if o.session:
                        mo['session'] = o.session
                    mo.update(nh)
                    mo.update(pid=None, pidStart=None, graceLeft=None, graceMin=None, released=None, at=paths.kit_stamp())
                    write_atomic(mine['file'], _dump(mo))
                    write_lease_log('acquire', 'slot', str(mo.get('slot')), mo)
                return mine
            pick = next((s for s in ss if s['branch'] == o.branch or not s['branch'] and open_op(s['path'])[1] == o.branch), None)   # a resume, handoff or fix round
            if pick:
                lo = ls[pick['n']]
                if lo and not lo.get('parked') and update_lease(lo):
                    if str(lo.get('agent')) == o.agent:
                        return pick   # moved to us just now (move_slot_lease)
                    raise WtError(f"wt lease: {o.branch} is checked out in {pick['name']} ({pick['path']}), leased by {lo.get('agent')}: two agents never share a slot; board msg -To {lo.get('agent')} -Text '<message>' or wait for its release")
            if not pick:
                for s in ss:   # holder gone past the grace + clean: freed here
                    lo = ls[s['n']]
                    if not lo or lo.get('parked') or lo.get('creating'):
                        continue
                    s0 = str(lo.get('seen') or '')
                    if update_lease(lo):
                        if str(lo.get('seen') or '') != s0:
                            write_atomic(s['file'], _dump(lo))
                        continue
                    if wt_dirty(s['path']):
                        continue
                    if s['branch']:
                        git(s['path'], 'switch', '-q', '--detach')
                        set_meta(s['path'], 'lastbranch', s['branch'])
                        s['branch'] = ''
                    drop_carry(s['path'], s['name'])
                    os.remove(s['file'])
                    ls[s['n']] = None
                    write_lease_log('release', 'slot', s['name'], lo, f"reclaim: no live holder for {lo.get('graceMin')} min")
                free = [s for s in ss if not ls[s['n']]]
                room = max(0, size - len(ss) - len(reserved))
                fresh = params.num('supervise.waitFreshMinutes')
                ahead = []
                for n in os.listdir(wdir):
                    f = osp.join(wdir, n)
                    if n.endswith(f'-{rl}.json') and not _same(f, wf) and (time.time() - _mtime(f)) / 60 < fresh:
                        x = read_slot_lease(f)
                        if x and x.get('repo') == rl and (clock.parse(x.get('since'), naive=True) or clock.now(naive=True)) < (clock.parse(since, naive=True) or clock.now(naive=True)):
                            ahead.append(x)
                if len(ahead) >= len(free) + room:
                    return None   # fair: older waiters first
                for s in [s for s in free if ''.join(meta(s['path'], 'lastbranch')).strip() == o.branch] + free:
                    if not wt_dirty(s['path']):
                        pick = s
                        break
                if not pick:
                    if not room:
                        return None
                    n = next(n for n in range(1, size + 1) if n not in by_n and n not in reserved)
                    sl = slot_leaf(n, rl)
                    pick = {'n': n, 'name': slot_name(n, rl), 'path': osp.join(slot_root, sl), 'branch': '', 'head': '', 'new': True, 'file': slot_file(sl)}
            lease = {'slot': pick['name'], 'n': pick['n'], 'repo': repo, 'path': pick['path'], 'branch': o.branch, 'since': paths.kit_stamp(), **new_lease(o.agent, o.session)}
            if pick.get('new'):
                lease.update(creating=True, maker=os.getpid(), makerStart=pid_start(os.getpid()))
                wfull['total'] = use_pool_total(repo, lambda: write_atomic(pick['file'], _dump(lease)))
                if wfull['total']:
                    return None
            else:
                write_atomic(pick['file'], _dump(lease))
            write_lease_log('acquire', 'slot', pick['name'], {**lease, 'at': since})   # since = when it began to wait
            return pick
    try:
        while not got:
            try:
                got = poll()
                idle = [s['path'] for s in slots(repo) if not read_slot_lease(s['file']) and wt_dirty(s['path'])] if not got and (not told or time.time() > deadline) else []
            except NoWorktreeList:   # asked again, its place in the queue stays
                if time.time() >= deadline:
                    raise
                poll_wait(20)
                continue
            if not got:
                if not own_wait():
                    raise WtError(f'wt lease cancelled: the {rl} wait of {o.agent} was removed (board leave / handoff) or replaced by a newer lease')
                if pool_waiter_gone(o.agent, since):
                    raise WtError(f'wt lease stopped: {o.agent} left the board (no live row): its successor leases fresh')
                wwhy = wfull['total'] or (f"free but with uncommitted files: {', '.join(idle)}: commit or clean them" if idle else f'all {size} leased')
                if time.time() > deadline:
                    raise WtError(f'no {rl} slot free within {o.wait_minutes} min ({wwhy}: wt pool shows the holders)')
                if not told:
                    print(f'{rl} lease waits: {wwhy}; waiting for a release (fair queue) ...', flush=True)
                    told = True
                poll_wait(20)
    finally:
        if own_wait():
            with contextlib.suppress(OSError):
                os.remove(wf)
    p, cur, h0 = got['path'], '', ''
    dep_out = []
    try:
        if got.get('new'):
            if osp.exists(p):
                raise WtError(f'wt lease: {p} exists but is no slot (a half-made slot or an old worktree): wt remove -Dir {p} -Force, then lease again')
            add_wt_root(osp.dirname(p))
            g(repo, *eol_git(repo), 'worktree', 'add', '-q', '--detach', p, f'origin/{o.target}')
            set_meta(p, 'slot', got['n'])
            print(f"new slot {got['name']} (pool size {size}): {p}")
        else:
            cur, h0 = git(p, 'branch', '--show-current').out.strip(), git(p, 'rev-parse', 'HEAD').out.strip()
            if not cur and (cur := open_op(p)[1]):
                print(f'{cur}: its rebase is still open: git -C {p} rebase --continue (or --abort)')
            elif not cur and (tip := keep_tip(p, got['name'])):
                print(tip)
        if cur != o.branch:
            if cur:
                git(p, 'switch', '-q', '--detach')
            at = ''
            if local_branch and h0:   # already on the branch's commit, no worktree has it: HEAD re-pointed (no index rewrite)
                sg, cg = git_dir(p), git(p, 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip()
                import glob as _glob
                op = any(osp.exists(osp.join(sg, x)) for x in ('MERGE_HEAD', 'rebase-merge', 'rebase-apply', 'BISECT_LOG')) or any(
                    (read_text(f) or '').strip() == f'refs/heads/{o.branch}'
                    for f in _glob.glob(osp.join(cg, 'rebase-*', 'head-name')) + _glob.glob(osp.join(cg, 'worktrees', '*', 'rebase-*', 'head-name')))
                if not op:
                    at = git(p, 'for-each-ref', '--format=%(objectname) %(worktreepath)', f'refs/heads/{o.branch}').out.strip()
            if at and at == h0:
                sw = git(p, 'symbolic-ref', '-m', f'checkout: moving from {h0} to {o.branch}', 'HEAD', f'refs/heads/{o.branch}')
            elif local_branch:
                sw = git(p, *eol_git(repo), 'switch', '-q', o.branch)
            elif remote_branch:
                g(repo, 'fetch', '-q', 'origin', o.branch)
                sw = git(p, *eol_git(repo), 'switch', '-q', '-c', o.branch, '--track', f'origin/{o.branch}')
            else:
                sw = git(p, *eol_git(repo), 'switch', '-q', '--no-track', '-c', o.branch, f'origin/{o.target}')
            if sw.code:
                said = ' '.join(f'{sw.out or ""} {sw.err or ""}'.split())
                m = re.search(r"already (?:checked out|used by worktree) at '(?P<w>[^']+)'", said)
                raise WtError(f"wt lease: git switch {o.branch} failed in {got['name']}: {said}" + (f" -> it is checked out in {m.group('w')} (an older worktree): work there, or wt remove it first" if m else ''))
        set_meta(p, 'target', o.target)
        set_index_format(p, str(host.repo_conf(checkout_name(repo), 'indexFormat', '') or ''))
        scf = osp.join(git_dir(p), 'claude-scope')
        if o.scope:
            from _kit.config import split_list
            set_meta(p, 'scope', '\n'.join(split_list(o.scope, r',(?![^{}]*\})')))
        elif osp.exists(scf):
            os.remove(scf)
        dep_out = W.set_wt_deps(p, repo, o.target, o.link_from)
        lo = read_slot_lease(got['file'])
        if lo:
            for k in ('creating', 'maker', 'makerStart'):
                lo.pop(k, None)
            lo['branch'] = o.branch
            write_atomic(got['file'], _dump(lo))
        wp = paths.kit_path('wip-patches', create=True)
        pre = re.sub(r'[^\w.-]', '_', o.branch) + '~'
        for n in sorted(os.listdir(wp)):
            if n.startswith(pre) and n.endswith('.patch'):
                print(f'WIP patch of {o.branch}: git -C {p} apply --3way {osp.join(wp, n)}, then delete it (saved when hooks refused the WIP commit or by wt sync)')
    except Exception as err:
        with locked(pool_lock):
            lo = read_slot_lease(got['file'])
            if lo and lo.get('agent') == o.agent:   # dirty (a resumed parked slot): parked again, never orphaned
                if osp.exists(got['path']) and wt_dirty(got['path']):
                    lo.update(parked=True, parkedAt=paths.kit_stamp(), parkedWhy=f'lease failed, files kept: {err}'[:300])
                    write_atomic(got['file'], _dump(lo))
                else:
                    os.remove(got['file'])
                write_lease_log('release', 'slot', got['name'], lo, f'lease failed: {err}')
        raise
    print(f'worktree: {p}')
    print(f"slot:     {got['name']} (leased by {o.agent}; done: wt release -Agent {o.agent})")
    how = ' (already here)' if cur == o.branch else ' (local branch, as is)' if local_branch else ' (from origin)' if remote_branch else f' (new, from origin/{o.target})'
    print(f'branch:   {o.branch}{how}')
    if local_branch and remote_branch and not git(repo, 'fetch', '-q', 'origin', o.branch).code and (n := _lines(git(p, 'log', '--oneline', '--cherry-pick', '--right-only', f'HEAD...origin/{o.branch}'))):
        print(f'WARNING: origin/{o.branch} has {len(n)} commit(s) this local branch lacks: git -C {p} log HEAD..origin/{o.branch} before you work')
    if o.scope:
        print(f'area:     {o.scope} (wt commit, devtools.py mr / merge refuse files outside)')
    if h0:
        gone = len(_lines(git(p, 'diff', '--name-only', '--diff-filter=D', h0, 'HEAD')))
        if gone:
            print(f'files:    {gone} deleted by the switch: their build outputs may linger in ignored folders')
    for x in dep_out:
        print(x)


# ---- release: wt release
def save_wip_patch(path, branch, refused):
    """Save-WtWipPatch: the staged work -> <wip-patches>/<branch>~<head>[-n].patch, tree back to HEAD -> (reason the slot stays parked | '', patch)."""
    hd = git(path, 'rev-parse', '--short=12', 'HEAD').out.strip()
    base = osp.join(paths.kit_path('wip-patches', create=True), f"{re.sub(r'[^\w.-]', '_', branch)}~{hd}")
    if git(path, 'diff', '--quiet', '--ignore-submodules=dirty').code:   # an edit git add did not take: reset --hard would erase it
        return f'{refused}; unstaged edits: files kept', ''
    pf = f'{base}.patch'
    for tie in range(2, 10000):
        if not osp.exists(pf):
            break
        pf = f'{base}-{tie}.patch'
    if git(path, 'diff', '--cached', '--binary', f'--output={pf}').code or not osp.exists(pf) or not osp.getsize(pf):
        git(path, 'reset', '-q')
        with contextlib.suppress(OSError):
            os.remove(pf)
        return f'{refused}; patch not written', ''
    if git(path, 'apply', '--check', '-R', '--cached', pf).code:
        git(path, 'reset', '-q')
        return f'{refused}; patch {pf} does not reverse-apply: files kept', ''
    git(path, 'reset', '-q', '--hard', 'HEAD')
    return '', pf


def _carry_way(pf):
    return f'git -C <worktree> apply --3way {pf}' if osp.basename(pf).startswith('detached~') else 'wt lease of their branch prints how to apply them'


def own_carry(d):
    """The patch of the edits wt sync put aside for d's branch ('' none). Another branch's (a slot released before they came back) is let go: its file stays."""
    pf = ''.join(meta(d, 'carry')).strip()
    if not pf:
        return ''
    r = git(d, 'branch', '--show-current')
    if r.code:
        raise WtError(f'{d}: git did not name its branch; the edits put aside stay in {pf}: wt sync again')
    br = (r.out or '').strip() or 'detached'
    if '~' in osp.basename(pf) and osp.basename(pf).split('~')[0] != re.sub(r'[^\w.-]', '_', br):
        print(f'edits put aside for another branch are not applied to {br}: {pf} ({_carry_way(pf)})')
        del_meta(d, 'carry')
        return ''
    return pf


def drop_carry(d, slot):
    """A slot changes hands: the edits wt sync put aside stay in their patch file, never in the slot."""
    pf = ''.join(meta(d, 'carry')).strip()
    del_meta(d, 'carry')
    del_meta(d, 'carry-clash')
    if pf and osp.exists(pf):
        print(f'{slot}: edits wt sync had put aside are in {pf}: {_carry_way(pf)}')


def _st_target(line):
    return _st_path(line).split(' -> ')[-1]


def _secret_named(leaf, sk):
    from _kit.host import secret_named   # words off: a code file named *token* still rides the WIP commit
    return secret_named(leaf, words=False) or bool(sk and re.search(sk, leaf, re.I) and re.search(r'\.(json|ya?ml|propert[i]es)$', leaf, re.I))


def delete_branch_if_safe(rp, br):
    """branch_verdict, then the branch and its origin wip snapshot (kept when it holds files not on the tip) -> (deleted, why, wip line)."""
    from crafty.lib.checkpoint import remove_wip_snapshot
    bv = branch_verdict(rp, br, {}, idle_hours=0)
    if not bv['delete']:
        return False, bv['why'], ''
    why = delete_branch(rp, br, bv['tip'])
    if why:
        return False, why, ''
    return True, bv['why'], remove_wip_snapshot(rp, br, 'merged', bv['tip']) or ''


def wt_release(o):
    """Release agent's leased pool slot(s) (preserving dirty changes via WIP commit or patch) and return summary lines."""
    import fnmatch
    from _kit import log as klog
    from _kit.leases import write_lease_log
    from crafty.lib.process_gates import restore_commit_env, set_commit_env
    if not (o.agent or o.dir):
        raise WtError('release needs -Agent <id> or -Dir <slot>')
    want = _full(o.dir).replace('\\', '/').lower() if o.dir else ''
    sd, held = paths.kit_path('wt-slots', create=True), []
    for n in sorted(os.listdir(sd)):
        f = osp.join(sd, n)
        x = read_slot_lease(f) if n.endswith('.json') and osp.isfile(f) else None
        if not x or not x.get('slot'):
            continue
        if (str(x.get('path') or '').replace('\\', '/').rstrip('/').lower() == want) if want else (
                x.get('agent') == o.agent and not x.get('parked') and (not o.repo or osp.basename(_full(str(x.get('repo') or ''))) == osp.basename(_full(o.repo)))):
            held.append((f, x))
    if not held:
        print(f'{o.dir}: no lease' if o.dir else f'no slot held by {o.agent}')
        return
    me, keep = o.session or lease_session('', 'release'), []   # the caller only: a name match proves nothing here
    repos = sorted({osp.basename(_full(str(x.get('repo') or ''))) for _, x in held})
    if not (o.dir or me or o.force or o.reason) and len(held) > 1:   # a shared id without a session freed another agent's slot (2026-12-08); -Reason: the kit's own cleanup
        raise WtError(f"{o.agent} holds {len(held)} slots ({', '.join(repos)}) and no session proves which are yours: release each with -Dir "
                      f"{' | '.join(str(x.get('path')) for _, x in held[:4])} (-Session <yours>, or -Force for all)")
    for f, x in held:
        hr = live_lease_row(x)
        if hr and not o.force and (str(hr.get('session') or '') != me if me else str(hr.get('agent') or '') != o.agent):   # no caller session: only the holder by name
            print(f"KEPT {x['slot']}: leased by live session {hr.get('session')} ({hr.get('agent')}); its leave releases it (board msg -To {hr.get('agent')} -Text '<message>'; -Session <yours> when it is yours)")
            continue
        keep.append((f, x))
    why = o.reason or 'released'
    restore = [str(p).lower() for p in (config.setting('pool.wipRestore', []) or []) if p]
    sk = str(klog.LOG.get('secretKey') or '')
    for lf, x in keep:
        p, slot = str(x.get('path') or ''), str(x['slot'])
        if not osp.exists(p):
            os.remove(lf)
            write_lease_log('release', 'slot', slot, x, f'{why} (folder gone)')
            print(f'released {slot}: its folder is gone')
            continue
        br, dirty = git(p, 'branch', '--show-current').out.strip(), wt_dirty(p)
        # pool.wipRestore: tracked files a test run rewrites (fixtures, reports) are restored, never WIP-committed (retro 1709)
        gen = [d for d in dirty if 'M' in d[:2] and any(fnmatch.fnmatchcase(_st_target(d).lower(), r) for r in restore)]
        for d in gen:
            git(p, 'checkout', '-q', 'HEAD', '--', _st_target(d))
        if gen:
            dirty = wt_dirty(p)
        state = next((d[3:] for d in dirty if d.startswith('!!')), '')
        if NO_STATUS in state:
            print(f'KEPT {slot} ({p}): {state}: run wt release again')
            continue
        dirty = [y for d in dirty if not d.startswith('!!') for y in ([f'?? {u}' for u in _lines(git(p, '-c', 'core.quotepath=off', 'ls-files', '-o', '--exclude-standard', '--', _st_path(d)))]
                                            if d.startswith('??') and d.rstrip('"').endswith('/') else [d])]   # an untracked folder: its files
        secret = [d for d in dirty if d.startswith('??') and _secret_named(osp.basename(_st_path(d)), sk)]
        dirty = [d for d in dirty if d not in secret]   # never committed; the slot is parked below
        op = open_op(p)[1] if state else ''
        if state and not (dirty and br):   # the next lease could not switch it: parked, the branch resumes it
            x.update(parked=True, parkedAt=paths.kit_stamp(), parkedWhy=state, **({'branch': op} if op else {}))
            write_atomic(lf, _dump(x))
            write_lease_log('release', 'slot', slot, x, f'{why} (parked)')
            print(f'PARKED {slot} ({p}): {state}; ' + (f"wt lease -Branch {op or br} -Repo {osp.basename(_full(str(x.get('repo') or '')))} -Agent <id> resumes it, nobody else gets it" if op or br else
                                                        f'finish or abort it there (git -C {p} status names the command), then wt release -Dir {p}'))
            continue
        if dirty:   # never lost: a WIP commit on its branch (hooks run), else a patch file, else parked for that branch
            said, wpf = 'uncommitted files on a detached HEAD', ''
            if br:
                todo = [_st_target(d) for d in dirty if d[1] != ' ']   # the rest is staged: a git rm'd name fails the whole add
                ad = git(p, 'add', '-A', '--', *todo) if todo else None
                tree, idx, cev = git(p, 'write-tree').out.strip(), git(p, 'ls-files', '-s', '-v').out, set_commit_env()
                try:
                    r = ad if ad and ad.code else git(p, 'commit', '-q', '-m', f'wip: {slot} released with uncommitted work ({why})')
                finally:
                    restore_commit_env(cev)
                if r.code and tree and not (ad and ad.code) and (git(p, 'ls-files', '-s', '-v').out == idx or not git(p, 'read-tree', tree).code) and git(p, 'diff', '--quiet', '--ignore-submodules=dirty').code:   # the hook changed files or the index, then refused: the staged work comes back, the hook's edits go in a file of their own (no .patch: wt lease lists those to apply)
                    hk = osp.join(paths.kit_path('wip-patches', create=True), f"{re.sub(r'[^\w.-]', '_', br)}~{time.time_ns()}.hook-diff")
                    if not git(p, 'diff', '--binary', '--ignore-submodules=dirty', f'--output={hk}').code and osp.exists(hk) and not git(p, 'checkout', '-q', '--', '.').code:
                        print(f'{slot}: what the commit hook changed is in {hk}')
                said, wpf = (f'git add failed: {(ad.err or "").strip()[:200]}', '') if ad and ad.code else save_wip_patch(p, br, f"WIP commit refused (exit {r.code}) {' '.join(((r.out or '') + chr(10) + (r.err or '')).split(chr(10)))}".strip()) if r.code else ('', '')
            if said:
                pw = f'uncommitted files: {said}'
                x.update(parked=True, parkedAt=paths.kit_stamp(), parkedWhy=pw[:300])
                write_atomic(lf, _dump(x))
                write_lease_log('release', 'slot', slot, x, f'{why} (parked)')
                print(f"PARKED {slot} ({p}): {said}; wt lease -Branch {br or '<branch>'} -Repo {osp.basename(_full(str(x.get('repo') or '')))} -Agent <id> resumes it, nobody else gets it")
                continue
            print(f'{slot}: uncommitted work ' + (f'saved to {wpf} (hooks refused the WIP commit; wt lease -Branch {br} prints how to apply it)' if wpf else f'committed on {br} as a WIP commit'))
        if not br:
            try:
                tip = keep_tip(p, slot)
            except WtError as e:
                print(f'KEPT {slot} ({p}): {e}: run wt release again')
                continue
            if tip:
                print(tip)
        drop_carry(p, slot)
        if br:   # HEAD stays: no file written
            git(p, 'switch', '-q', '--detach')
            set_meta(p, 'lastbranch', br)
        scf = osp.join(git_dir(p), 'claude-scope')
        if osp.exists(scf):
            os.remove(scf)
        bn = ''
        if br:   # a kept branch keeps its wip snapshot (an orphan's rescue)
            try:
                gone, bw, sn = delete_branch_if_safe(str(x.get('repo') or ''), br)
                bn = f'; branch {br} deleted ({bw})' + (f'; {sn}' if sn else '') if gone else f'; branch {br} kept ({bw})'
            except Exception:
                bn = f'; branch {br} kept'
        set_meta(p, 'released', paths.kit_stamp())   # pool.evictIdleMinutes counts from it
        if secret:   # a slot that holds one is never picked again: parked, so that it is seen
            names = ', '.join(_st_path(d) for d in secret)
            x.update(parked=True, parkedAt=paths.kit_stamp(), parkedWhy=f'secret-named file(s) left: {names}'[:300], branch='')
            write_atomic(lf, _dump(x))
            write_lease_log('release', 'slot', slot, x, f'{why} (parked)')
            print(f"PARKED {slot} ({p}){bn}: kept untracked {names} (secret-named, never committed): move it out of {p}, then wt release -Dir {p}")
            continue
        os.remove(lf)
        write_lease_log('release', 'slot', slot, x, o.reason or '')
        print(f'released {slot} ({p}){bn}')
