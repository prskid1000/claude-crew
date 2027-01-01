"""crafty wt verb: a worktree per agent (new, sync, commit, push, status, remove, list, sweep) and pool slots (lease, release, pool: wt_pool.py).
Deps linked, never installed; hooks run. Usage: crafty.py wt <action> [flags] (WT_HELP).
Exit codes: 0 ok · 1 problem (a refusal on stderr: BEHIND n, or 'Wt FAILED: <why>') · 2 wt push in a kit worktree.
Sections: L25-82 helpers · L85-149 deps · L152-675 verb · L678-824 remove
"""
import json as _json, os, re, sys
import os.path as osp
from types import SimpleNamespace
from typing import Literal

from _kit import cli, host, params, paths, status, work
from _kit.proc import LOOKUP_TIMED_OUT, behind, git, kit_cmd, python_exe, run_exe
from crafty.lib import wt_pool as P
from crafty.lib.wt_pool import WtError, g, git_dir, meta, set_meta

WT_HELP = [   # crafty.py header lines 3-5: wt help prints them
    " wt lease|release|pool|new|sync|commit|push|remove|status|list ...  worktrees (push: BEHIND n refused until wt sync; lease -Repo -Branch -Agent: a pool slot, release: back, pool [-Sync] [-Migrate]; deps linked, hooks run; commit -Spec <json> (devtools.py render commit) | -Message [-ProseOk '<why>'] [-AllowEmpty] [-Paths <p,..> (stages only them)]: over prose limits (subject 72, body line 100 characters, 12 lines) = refused; sync [-Mrs <iid>]: repos[].regenerate;",
    "   new -Scope '<glob>,..' (brief agents[].paths): commit refuses files outside, -ScopeOk <decision id> = the owner's scope word;",
    "   commit -ExactPick <source sha> -Decision <id> [-Conflicts <file,..>]: the owner's word, hooks off, the staged -U0 patch equals the source's (a -Conflicts file: the same lines appended), else refused; amends a HEAD whose trailer names the source;",
    "   new / lease -Task <id> without -Branch: a keyed task's branch, kitbag.py naming make branch)",
]
DEVTOOLS = osp.join(paths.KITLIB, 'crafty', 'devtools.py')


# ---- helpers: git calls, refusals, Resolve-Wt, Test-WtRebasing, Exclude-Links
def _out(r):
    return (r.out or '').strip()


def reformat_hunks(d, rev='HEAD'):
    """rev's whitespace-only hunks (a formatter's, e.g. lint-staged prettier on whole files) -> (count, real hunks, {file: count})."""
    def hunks(*w):
        per, f = {}, ''
        for ln in (git(d, '-c', 'core.quotepath=false', 'diff', '-U0', *w, f'{rev}^', rev).out or '').splitlines():
            f = ln[6:] if ln.startswith('+++ b/') else f
            per[f] = per.get(f, 0) + ln.startswith('@@')
        return per
    alls, real = hunks(), hunks('-w', '--ignore-blank-lines')
    ws = {f: n - real.get(f, 0) for f, n in alls.items() if n > real.get(f, 0)}
    return sum(ws.values()), sum(real.values()), ws


def _echo(r):
    """A native git call's output as PS shows it: stdout lines, stderr lines."""
    for x in (r.out or '').splitlines():
        print(x)
    for x in (r.err or '').splitlines():
        if not re.match(r'Rebasing \(\d+/\d+\)', x):
            print(x, file=sys.stderr)


def _err(msg, code=1):
    """A refusal: the line on stderr, exit code (PS [Console]::Error.WriteLine; exit n)."""
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def resolve_wt(d):
    """Resolve-Wt: the top of a git worktree (else a WtError naming the worktrees it holds)."""
    d = d or os.getcwd()
    if not osp.isdir(d):
        raise WtError(f'no such folder: {d}')
    d = P._full(d)
    pre = git(d, 'rev-parse', '--show-prefix')
    if pre.code or _out(pre):
        kids = [osp.join(d, n) for n in sorted(os.listdir(d)) if osp.isfile(osp.join(d, n, '.git'))][:5]
        if kids:
            raise WtError(f"{d} holds worktrees, it is not one: pass -Dir <worktree>, e.g. {', '.join(kids)}")
        raise WtError(f"{d} is not the top of a git worktree (top: {_out(git(d, 'rev-parse', '--show-toplevel'))}); pass the worktree folder as -Dir")
    return d


def wt_rebasing(d):
    """Test-WtRebasing."""
    return P.rebase_stopped(git_dir(d))


def exclude_links(path, links):
    """Exclude-Links: add -A would commit a symlink (Windows junctions: git skips them)."""
    if not links or os.name == 'nt':
        return
    P._exclude_add(_out(git(path, 'rev-parse', '--path-format=absolute', '--git-common-dir')), ['/' + osp.relpath(x, path).replace('\\', '/') for x in links])


# ---- deps: from the target's source (repos[].linkFromByTarget / linkFrom, else the checkout), linkPaths, hooks
def _other_store_links(path, srcs):
    """The package folders' node_modules links and farms that point into a `_deps-*` store not among srcs."""
    from _kit.os_ import _is_link, _link_target
    norm = lambda x: osp.normcase(osp.abspath(x))
    out = []
    for pj in [x for x in (git(path, 'ls-files', '--', 'package.json', '*/package.json').out or '').splitlines() if 'node_modules/' not in x]:
        nm = osp.normpath(osp.join(path, osp.dirname(pj), 'node_modules'))
        farm = osp.join(nm, '.kit-farm.json')
        at = _link_target(nm) if _is_link(nm) else (P.read_text(farm) or '').split('|')[0].strip() if osp.isfile(farm) else ''
        if any(p.startswith('_deps-') for p in norm(at).split(os.sep) if at) and norm(at) != norm(osp.join(next((s for s in srcs if osp.exists(osp.join(s, osp.dirname(pj), 'node_modules'))), srcs[0]), osp.dirname(pj), 'node_modules')):
            out.append(nm)
    return out


def set_wt_deps(path, rp, tg, from_):
    """Set-WtDeps -> its lines; another source relinks."""
    import shutil
    from _kit.os_ import _is_link, dir_link, remove_dir_link, remove_node_modules
    out, rc = [], P.wt_repo_conf(rp) or {}
    from_ = [x for x in ([from_] if isinstance(from_, str) else from_ or []) if x]
    if not from_:
        from_ = P.dep_source(rp, tg)
        if from_:
            out.append(f"linking dependencies from {', '.join(from_)} (target {tg})")
    srcs = [osp.abspath(x) for x in from_] if from_ else [rp]   # a list: the first is the source of record
    if from_:
        srcs, note = P.match_dep_store(path, srcs)
        out += [note] if note else []
    was, kept, key = ''.join(meta(path, 'linksrc')).strip(), [], ';'.join(srcs)
    if was and was != key:   # a slot moved to another target's install
        for l in [x for x in meta(path, 'links') if x and osp.lexists(x)]:
            (remove_node_modules if osp.basename(l) == 'node_modules' or not _is_link(l) else remove_dir_link)(l)
        out.append(f'relinked dependencies: {was} -> {key}')
    elif was:
        kept = [x for x in meta(path, 'links') if x]
    for l in _other_store_links(path, srcs):   # an earlier lease's link that claude-links no longer names
        try:
            remove_node_modules(l)
        except OSError as e:   # a farm holding a real folder: nothing deleted, the lease goes on
            out.append(f'WARNING: {osp.relpath(l, path)} is still on another store: {e}; remove that folder, then lease again')
            continue
        out.append(f'relinked dependencies: {osp.relpath(l, path)} was on another store')
    links = list(P.add_dep_links(path, srcs, tg) or [])
    for lp in [x for x in rc.get('linkPaths') or [] if x]:   # git-ignored files
        lf = next((osp.join(s, lp) for s in srcs + [rp] if osp.exists(osp.join(s, lp))), None)
        to = osp.join(path, lp)
        if not lf:
            print(f'WARNING: linkPaths: no {lp} in {srcs[0]} or {rp}, skipped', file=sys.stderr)
            continue
        if osp.exists(to):
            continue
        os.makedirs(osp.dirname(to), exist_ok=True)
        if osp.isdir(lf):
            dir_link(to, lf)
            links.append(to)
        else:
            shutil.copy2(lf, to)
    P.copy_hook_dirs(path, srcs + [rp], P.hooks_dir(rc))   # a --ignore-scripts checkout has no <hooksPath>/_
    set_meta(path, 'links', '\n'.join(dict.fromkeys(kept + links)))
    set_meta(path, 'linksrc', key)
    exclude_links(path, links)
    if links:
        out.append('linked:   ' + ', '.join(x[len(path) + 1:] for x in links) + f"  (from {', '.join(srcs)})")
    return out


# ---- verb: crafty.py wt <action> (a throw -> 'Wt FAILED: <why>', exit 1)
@cli.aliases(message=['Text'], mrs=['Mr'], task=['Item'])
def wt(action: Literal['new', 'sync', 'commit', 'status', 'remove', 'list', 'sweep', 'lease', 'release', 'pool', 'help', 'push'], *, repo='', branch=None,
       target='', name='', link_from='', root='', dir='', message='', message_file='', spec='', force=False, no_stage=False, paths: list | None = None,
       allow_empty=False, prose_ok='', mrs='', task='', override='', scope='', scope_ok='', idle_hours: float = None, dry_run=False, json=False, agent='',
       session='', wait_minutes=60, reason='', migrate=False, sync=False, exact_pick='', decision='', conflicts='', takeover=False, next=''):
    """Execute a `crafty wt <action>` worktree or pool management command."""
    if dry_run and action in ('new', 'sync', 'commit', 'push', 'release', 'remove'):
        cli.no_preview(f'wt {action}', 'lease, pool, sweep')
    if action == 'lease' and branch is not None and not branch.strip():   # an unset variable: never the last branch
        cli.fail('Wt', 'lease got an empty -Branch: pass the branch name, or leave -Branch out for your current or last one')
    o = SimpleNamespace(repo=repo, branch=branch or '', target=target, name=name, link_from=link_from, root=root, dir=dir, message=message,
                        message_file=message_file, spec=spec, force=force, no_stage=no_stage, paths=list(paths or []), allow_empty=allow_empty,
                        prose_ok=prose_ok, mrs=mrs, task=task, override=override, scope=scope, scope_ok=scope_ok, idle_hours=float(params.num('cleanup.worktreeIdleHours') if idle_hours is None else idle_hours),
                        dry_run=dry_run, json=json, agent=agent, session=session, wait_minutes=int(wait_minutes), reason=reason, migrate=migrate, sync=sync,
                        exact_pick=exact_pick, decision=decision, conflicts=conflicts, takeover=takeover, next=next)
    if action == 'help':
        return WT_HELP
    try:
        return {'new': _new, 'sync': _sync, 'commit': _commit, 'status': _status, 'remove': _remove, 'list': _list, 'sweep': _sweep,
                'lease': P.wt_lease, 'release': P.wt_release, 'pool': P.wt_pool, 'push': _push}[action](o)
    except (WtError, RuntimeError, NotImplementedError) as e:
        cli.fail('Wt', str(e))


def _new(o):
    from _kit.host import resolve_target
    from _kit.os_ import wt_root_for
    from _kit.tracker import task_tag_rx
    if not o.branch and o.task:
        o.branch = P.branch_of_task(o, 'new', f" -Target {o.target or '<branch>'} -Name {o.name or '<name>'}")
    elif o.task:
        P._task_items().test_task_branch(o.task, o.branch)
    if not o.target and o.repo and o.paths:   # repos[].targets: the main line of the paths
        o.target = resolve_target(o.repo, o.paths)
    if not (o.repo and o.branch and o.target and o.name):
        raise WtError('new needs -Repo -Branch (or -Task: a keyed task names it) -Target (or -Paths of repos[].targets) -Name')
    o.repo = P.resolve_wt_repo(o.repo)
    tx = task_tag_rx()
    if tx and re.search(tx, o.branch) and P.pool_size(o.repo) > 0 and not o.override:
        raise WtError(f"wt new refused: {P.checkout_name(o.repo)} has a worktree pool and {o.branch} is a task branch: python -X utf8 {osp.join(paths.KITLIB, 'crafty', 'crafty.py')} wt lease -Repo {o.repo} -Branch {o.branch} -Agent <your id> (a free slot, kept warm); a dedicated worktree on purpose: -Override '<why>'")
    o.root = o.root or wt_root_for(o.repo)
    path = osp.join(o.root, f'{o.name}-{osp.basename(o.repo)}')
    if osp.exists(path):   # name the blocker
        bh = [str(r.get('agent')) for r in status.read_json_files(paths.kit_path('board')) if r.get('status') != 'left' and path.lower() in ' '.join(map(str, r.get('worktrees') or [])).lower()]
        raise WtError(f"{path} exists (branch {_out(git(path, 'branch', '--show-current'))}, last commit {_out(git(path, 'log', '-1', '--format=%cr'))}, holder: {', '.join(bh) if bh else 'none on the board'}): resume there (wt status -Dir {path}), pick another -Name, or with no holder: wt remove -Dir {path}")
    try:   # check before create (crafty.py prior)
        P._prior_gate(o, o.repo, 'wt new')
    except RuntimeError as e:
        why = str(e)
        m = re.search(tx, o.branch) if tx else None
        tk = o.task or (m.group('id') if m and 'id' in m.groupdict() else '')
        cmd = f"crafty.py wt new -Repo '{o.repo}' -Target {o.target} -Name {o.name}" + (f' -Task {o.task}' if o.task else '')
        from crafty.lib.wt_lease import prior_reuse
        reuse = prior_reuse(tk, o.repo) if 'already exists' in why and tk else []
        raise WtError('\n'.join([why] + [f'  reuse: {cmd} -Branch {b}' for b in reuse]
                                + ([f"  new work on purpose: {cmd} -Branch {o.branch} -Override '<why>'"] if 'already exists' in why else []))) from None
    dep_from = [x for x in [o.link_from] if x]   # before the checkout: a missing source fails first
    if not dep_from:
        dep_from = P.dep_source(o.repo, o.target)
        if dep_from:
            print(f"linking dependencies from {', '.join(dep_from)} (target {o.target})")
    P.add_wt_root(o.root)
    g(o.repo, 'fetch', '-q', 'origin', o.target)
    remote = _out(git(o.repo, 'ls-remote', '--heads', 'origin', f'refs/heads/{o.branch}'))   # bare name would suffix-match
    if git(o.repo, 'show-ref', '--verify', '--quiet', f'refs/heads/{o.branch}').code == 0:   # -B would lose unpushed commits
        g(o.repo, *P.eol_git(o.repo), 'worktree', 'add', path, o.branch)
        print(f'local branch {o.branch} exists: checked out as is' + (' (also on origin: compare before pushing)' if remote else ''))
    elif remote:
        g(o.repo, 'fetch', '-q', 'origin', o.branch)
        g(o.repo, *P.eol_git(o.repo), 'worktree', 'add', '-b', o.branch, path, f'origin/{o.branch}')
        print(f'branch {o.branch} on origin: checked out')
    else:
        clash = P.new_branch_clash(o.repo, o.branch)
        if clash:
            raise WtError(f"wt new: branch '{o.branch}' clashes with the existing branch '{clash}' (git cannot hold both: a branch name is a path): pass the full branch name")
        g(o.repo, *P.eol_git(o.repo), 'worktree', 'add', '-b', o.branch, path, f'origin/{o.target}')
    set_meta(path, 'target', o.target)
    if o.scope:   # brief agents[].paths
        from _kit.config import split_list
        set_meta(path, 'scope', '\n'.join(split_list(o.scope, r',(?![^{}]*\})')))
        print(f'area:     {o.scope} (wt commit, devtools.py mr / merge refuse files outside)')
    dep_out = set_wt_deps(path, o.repo, o.target, dep_from)
    print(f'worktree: {path}')
    print(f'branch:   {o.branch} (from origin/{o.target})')
    for x in dep_out:
        print(x)
    from bossy.lib import board, units
    kit = paths.is_kit_tree(path)   # a product tree may be a script's: an envy lane, a deploy merge
    if kit and not o.session and (tx := units.caller_tx()):   # no -Session: the calling agent's own row
        from bossy import ctx_hook
        o.session = str((ctx_hook.row_of(tx, paths.kit_path('board')) or {}).get('session') or '')
    if o.session:   # claimed at once: a cut before `board check` left a tree nobody owns
        return board.claim_worktree(o.session, path)
    if kit:
        print(f'NO OWNER: no board row claims it, a sweep may take it for an orphan: bossy.py board check -Session <yours> -Worktree {path}')


def _sync(o):
    d = resolve_wt(o.dir)
    P.assert_slot_own(d, o.agent, 'wt sync')
    t = ''.join(meta(d, 'target')).strip()
    if not t:
        raise WtError(f'no target for {d}: git -C {d} rebase origin/<target>')
    hlp = (f'Append-only files: {osp.basename(python_exe())} {DEVTOOLS} keepboth <file>; real code by hand. Then git add, wt sync -Dir {d} again '
           '(continues it; never wt commit mid-rebase), crafty.py check.')
    if wt_rebasing(d):   # a resumed conflict: finish it, never commit on its detached HEAD
        op = P._lines(git(d, 'diff', '--name-only', '--diff-filter=U'))
        if op or git(d, 'diff', '--quiet').code:
            _err(f"wt sync refused: a rebase is in progress; {'unresolved: ' + ', '.join(op) if op else 'unstaged edits'}. {hlp} Or git rebase --abort.")
        if git(d, *P.eol_git(d), '-c', 'core.editor=true', 'rebase', '--continue').code:
            _err(f'REBASE CONFLICT (next commit). {hlp}')
        print(f"resumed rebase finished on {_out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD'))}")
        if _carry_back(d):
            return 1   # conflict markers to fix first; the kept patch is named
    dirty = bool(_out(git(d, 'status', '--porcelain', '--untracked-files=no')))
    g(d, 'fetch', '-q', 'origin', t)
    head0 = g(d, 'rev-parse', 'HEAD').strip()
    if o.mrs:
        sk = P.wt_sync_skip(d, t)
        if sk:
            print(sk)
            return
    n = _out(git(d, 'rev-list', '--count', f'origin/{t}..HEAD'))   # a wrong target or a branch cut from another line replays thousands of commits
    cap = int(params.num('sync.maxCommits'))
    if n.isdigit() and int(n) > cap:
        raise WtError(f'wt sync refused: {n} commits of {d} are not on origin/{t} (max {cap}, sync.maxCommits): check the target (git -C {d} log --oneline origin/{t}..HEAD), fix it with wt lease -Target, or git rebase it by hand')
    if dirty:   # uncommitted edits ride along as a patch, never git stash: a WIP commit lint refuses no longer deadlocks the sync (kitty-retro-32)
        if old := P.own_carry(d):
            raise WtError(f'wt sync refused: an earlier carry {old} is not restored: git -C {d} apply --index --3way {old}, then wt sync again')
        if cl := ''.join(meta(d, 'carry-clash')).strip():   # the last carry clashed: its markers must not ride into a new carry
            if P._lines(git(d, 'diff', '--name-only', '--diff-filter=U')) or 'conflict marker' in _out(git(d, 'diff', 'HEAD', '--check')):
                raise WtError(f'wt sync refused: the carry {cl} clashed on the last sync: fix the marked files, git add them, then wt sync again')
            P.del_meta(d, 'carry-clash')
        git(d, 'add', '-u')
        why, pf = P.save_wip_patch(d, _out(git(d, 'branch', '--show-current')) or 'detached', 'wt sync')
        if why:
            raise WtError(f"uncommitted changes in {d} ({why}): crafty.py wt commit -Dir {d} -Message 'wip: <what>' (WIP is fine; never git stash), then wt sync again")
        set_meta(d, 'carry', pf)
        print(f'uncommitted edits saved to {pf} for the rebase')
    r = git(d, *P.eol_git(d), 'rebase', f'origin/{t}')
    _echo(r)
    why = P.sync_generated(d, t, head0, o.mrs or '') if r.code else ''   # '' (no regenerate) is still a conflict
    if why.startswith('regenerated '):
        print(why)
    elif r.code:
        if why:
            print(why)
        print(f'REBASE CONFLICT. {hlp}' + (' Your uncommitted edits come back after it.' if dirty else ''))
        return 1
    print(f'rebased onto origin/{t}')
    return _carry_back(d)


def _carry_back(d):
    """Re-apply the edits wt sync saved before its rebase (claude-carry); a clash leaves conflict markers and keeps the patch."""
    pf = P.own_carry(d)
    if not pf:
        return None
    P.del_meta(d, 'carry')
    r = git(d, 'apply', '--index', '--3way', pf)
    if r.code:
        tail = ' '.join((r.err or r.out or '').split())[:300]
        if not P._lines(git(d, 'diff', '--name-only', '--diff-filter=U')):   # nothing applied (a file gone upstream): pf is the only copy
            print(f'CARRY NOT APPLIED: {pf} holds all your uncommitted edits; apply what fits by hand (git -C {d} apply --reject {pf}), then delete it. {tail}')
            return 1
        set_meta(d, 'carry-clash', pf)   # the next dirty sync refuses while markers remain; never re-applied
        print(f'CARRY CONFLICT: your uncommitted edits clash with origin: fix the marked files, git add them (patch kept: {pf}). {tail}')
        return 1
    os.remove(pf)
    print('uncommitted edits restored (staged)')
    return None


def _push(o):
    """wt push: refuses BEHIND before git push (tidy-24: precheck BEHIND repeated across fix rounds); a kit worktree: the land train pushes."""
    d = resolve_wt(o.dir)
    P.assert_slot_own(d, o.agent, 'wt push')
    if paths.is_kit_tree(d):
        _err(f'wt push refused: {d} is a kit worktree: commit, kit-tests, bossy.py land board (the land train pushes it)', 2)
    t, br = ''.join(meta(d, 'target')).strip(), _out(git(d, 'branch', '--show-current'))
    if not (t and br):
        raise WtError(f'wt push: {d} has no target or is on a detached HEAD: wt lease / new records the target')
    g(d, 'fetch', '-q', 'origin', t)
    n = behind(d, f'origin/{t}')
    if n is None:   # unread is never "up to date"
        raise WtError(f'wt push: cannot compare {d} with origin/{t} (git rev-list unread): check its target and git fetch, then wt push again')
    if n:
        _err(f'BEHIND {n}: origin/{t} has {n} commit(s) the branch lacks: crafty.py wt sync -Dir {d}, re-run the checks, then wt push again')
    refused, unchecked = host.merged_branch_push(d, br)   # the guard's push rule, for the push this verb runs itself
    if refused:
        _err(f'wt push refused: {refused}')
    if unchecked:
        print(f'WARNING: {unchecked}', file=sys.stderr)
    up = _out(git(d, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/{br}')) if git(d, 'fetch', '-q', 'origin', br).code == 0 else ''   # no remote branch (new or deleted): a plain push
    lease = [f'--force-with-lease={br}', '--force-if-includes'] if up and git(d, 'merge-base', '--is-ancestor', up, 'HEAD').code else []   # rebased by wt sync; git refuses when another's push was never in this branch
    from _kit import stops
    r = stops.push(d, '-u', *lease, 'origin', br, branch=br)
    _echo(r)
    if r.code and 'remote ref updated since checkout' in (r.err or ''):
        _err(f'wt push refused: origin/{br} has commits this branch never held: git -C {d} log HEAD..{up[:12]}, cherry-pick what is missing; with nothing missing: git -C {d} reset --keep {up[:12]}, then git -C {d} reset --keep {_out(git(d, 'rev-parse', 'HEAD'))[:12]}; then wt push again')
    if not r.code:
        from bossy.lib.practice_capture import record_action
        repo = re.sub(r'\.git$', '', re.split(r'[/:]', _out(git(d, 'remote', 'get-url', 'origin')))[-1])
        record_action('push', [f'{repo}:{br}'], _out(git(d, 'rev-parse', 'HEAD')))
    return r.code


def _py(*a, timeout=300):
    return run_exe(python_exe(), ['-X', 'utf8', *a], timeout)


def kit_prep(d):
    """A kit/* commit: what the pre-commit hook regenerates (Sections maps, tools --write), then flow --impact-diff on those
    files as staged, so the hook finds its receipt (learny-5: refused for a missing receipt after a fix)."""
    kb, staged = osp.join(d, 'kitlib', 'bossy', 'kitbag.py'), lambda *w: P._lines(git(d, '-c', 'core.quotepath=false', *w))
    ch = staged('diff', '--cached', '--name-only', '--diff-filter=ACMR')
    if not ch or not osp.isfile(kb):
        return
    dirty = set(staged('diff', '--name-only'))   # a file with unstaged edits is never staged for its author (the hook's rule)
    sec = [f for f in ch if re.search(r'\.(py|js|mjs|md)$', f) and f not in dirty]
    if sec:
        run_exe(python_exe(), ['-X', 'utf8', kb, 'sections', '--fix', *[osp.join(d, f) for f in sec]], 300, cwd=d)   # param-ok: hang bound
    if any(f.startswith('agents/') or f == 'kitlib/crafty/kit.example.json' for f in ch):   # the hook's tools --write rule
        run_exe(python_exe(), ['-X', 'utf8', kb, 'tools', '--write'], 300, cwd=d)   # param-ok: hang bound
    made = [f for f in staged('diff', '--name-only') if f not in dirty and (f in sec or f.startswith('agents/'))]
    if made:
        git(d, 'add', '--', *made)
    r = run_exe(python_exe(), ['-X', 'utf8', kb, 'flow', '--impact-diff'], 600, cwd=d)   # param-ok: hang bound
    if r.code:
        print(f"WARNING: flow --impact-diff exit {r.code}: {' '.join((r.err or r.out or '').split())[:300]}", file=sys.stderr)


def _decide(*a):
    """bossy.py decide check <a> -> its ExeResult; a timed-out lookup stops the commit and says so."""
    w = kit_cmd('bossy', 'decide', 'check', *a, timeout=120)   # param-ok: hang bound
    if getattr(w, 'timed_out', False):
        raise WtError(f'commit: {LOOKUP_TIMED_OUT}')
    return w


def _exact_pick(d, o, msg):
    """-ExactPick: the owner's word (decide check), the source commit, its message + trailer -> (source sha, message, amend)."""
    if not o.decision:
        raise WtError("commit -ExactPick needs -Decision <id>: the owner's word to commit with hooks off (bossy.py decide ask)")
    src = _out(git(d, 'rev-parse', '-q', '--verify', f'{o.exact_pick}^{{commit}}'))
    if not src:
        raise WtError(f'commit -ExactPick: no commit {o.exact_pick} in {d} (git fetch first)')
    br = _out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD'))
    keys = ','.join(x for x in [br, src, o.mrs, o.task] if x)   # the word names this pick: its branch, source, MR or task
    w = _decide('-Id', o.decision, '-Gate', 'other', '-Item', keys, '-MaxHours', str(int(params.num('decide.pickWordHours'))))
    if not _out(w).startswith('WORD '):
        raise WtError(f"commit -ExactPick: {o.decision} is no owner word for {keys} (decide record -Gate other -Item <branch|source sha|MR>; -Mr / -Task name the MR or task): "
                      f"{' '.join(((w.out or '') + ' ' + (w.err or '')).split())[:300]}")
    trailer = f'(cherry picked from commit {src})'
    others = [x.strip() for x in (git(d, 'branch', '-r', '--contains', 'HEAD').out or '').splitlines() if x.strip() and x.strip() != f'origin/{br}']
    amend = trailer in (git(d, 'log', '-1', '--format=%B').out or '') and not others   # re-commit of a pick only this branch holds
    if not msg:   # the source's message, byte for byte, then the trailer
        msg = f"{(git(d, 'log', '-1', '--format=%B', src).out or '').rstrip()}\n\n{trailer}\n"
    elif trailer not in msg:
        msg = f'{msg.rstrip()}\n\n{trailer}\n'
    return src, msg, amend


def pick_mismatch(d, src, base, conflicts=()):
    """Files whose staged -U0 patch (against base) differs from src's (bytes, line numbers aside); a conflicts file passes when both only add the same lines."""
    import subprocess

    def per_file(*rev):   # {path: [(in hunk, line bytes)]}
        out, f, hunk = {}, None, False
        r = subprocess.run(['git', '-C', d, '-c', 'core.quotepath=false', 'diff', '-U0', '--no-color', '--no-ext-diff', '--no-textconv', '--binary',
                            '--src-prefix=a/', '--dst-prefix=b/', '--no-renames', *rev], capture_output=True, timeout=300)   # param-ok: hang bound
        if r.returncode:   # a missing parent reads as an empty patch
            raise WtError(f"-ExactPick: git diff {' '.join(rev)} failed: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
        for ln in r.stdout.split(b'\n'):
            if ln.startswith(b'diff --git '):
                rest = ln[11:].decode('utf-8', 'replace')   # 'a/P b/P' (--no-renames: P twice)
                f, hunk = rest[2:2 + (len(rest) - 5) // 2], False
                if f in out:
                    raise WtError(f'-ExactPick: two diff entries for {f}')
                out[f] = []
            elif f is not None and not ln.startswith(b'index '):
                hunk = hunk or ln.startswith(b'@@')
                if not ln.startswith(b'@@'):
                    out[f].append((hunk, ln))
        return out
    a, b, cf = per_file(f'{src}^', src), per_file('--cached', base), {x.replace('\\', '/') for x in conflicts}
    def adds_only(x):
        return not [z for h, z in x if h and z.startswith(b'-')]
    def added(x):
        return sorted(z for h, z in x if h and z.startswith(b'+'))
    def heads(x):   # headers, modes, binary patches: always equal
        return [z for h, z in x if not h]
    return [f for f in sorted(set(a) | set(b)) if a.get(f) != b.get(f)
            and not (f in cf and f in a and f in b and heads(a[f]) == heads(b[f]) and adds_only(a[f]) and adds_only(b[f]) and added(a[f]) == added(b[f]))]


def _again(o, stage, msg):
    """The flags of this commit call, for the agent that repeats it after a cut."""
    has = (('Paths', ','.join(stage)), ('MessageFile', o.message_file), ('Message', '' if o.message_file else (o.message or '')[:600]), ('Spec', o.spec), ('ScopeOk', o.scope_ok),
           ('ProseOk', o.prose_ok), ('ExactPick', o.exact_pick), ('Decision', o.decision), ('Conflicts', o.conflicts), ('Next', o.next))
    flags = ''.join(f' -{k} "{v}"' for k, v in has if v) + ' -NoStage' * bool(o.no_stage) + ' -AllowEmpty' * bool(o.allow_empty)
    return flags if o.message else f'{flags} ({msg.strip().splitlines()[0][:100]})'


def _all_staged(d, skip):
    """git add exits 1 with everything staged when an exclude names a git-ignored folder: nothing unstaged, nothing new left outside skip."""
    return not git(d, 'diff', '--quiet', '--ignore-submodules=dirty', '--', '.', *skip).code and not P._lines(git(d, 'ls-files', '--others', '--exclude-standard', '--', '.', *skip))


def _commit(o):
    """wt commit; refused or failed: the files that were untracked before it are untracked again (a slot's leftovers, 2,119 files, stayed staged)."""
    o.fresh = None   # (worktree, its untracked files), read before the first git add
    rc = 1
    try:
        rc = _commit_checked(o)
    finally:
        if rc and o.fresh and o.fresh[1]:
            git(o.fresh[0], 'reset', '-q', '--pathspec-from-file=-', '--pathspec-file-nul', input='\0'.join(f':(literal){x}' for x in o.fresh[1]))
    return rc


def _commit_checked(o):
    from _kit.config import setting, split_list
    from _kit.os_ import prose_check
    from crafty.lib.process_gates import commit_marker, commit_style, commitlint_why, format_subject, set_commit_env
    from crafty.lib.scope import scope_outside
    from crafty.lib.stack_presets import test_runners
    d = resolve_wt(o.dir)
    from bossy.lib import units
    by, unknown = units.replaced(o.session)
    if by:   # first: the other agent works in this tree
        _err(f'commit refused: {by}: stop, nothing was staged')
    if unknown:
        print(f'NOTE {unknown}', file=sys.stderr)
    P.assert_slot_own(d, o.agent, 'commit')
    if wt_rebasing(d):
        _err(f'commit refused: a rebase is in progress (detached HEAD): git add the files, then wt sync -Dir {d}')
    msg = o.message
    if o.message_file:
        if not osp.isfile(o.message_file):
            raise WtError(f'no such message file: {o.message_file}')
        with open(o.message_file, encoding='utf-8-sig') as h:
            msg = h.read()
    if o.spec:   # commitFormat subject + change bullets
        if msg:
            raise WtError('commit: -Spec or -Message / -MessageFile, not both')
        r = _py(DEVTOOLS, 'render', 'commit', o.spec, *(['--conventional'] if paths.is_kit_tree(d) else []))   # the kit's own commits are Conventional
        if r.code:
            raise WtError(f"commit spec: {' '.join(((r.out or '') + chr(10) + (r.err or '')).split(chr(10))).strip()}")
        msg = (r.out or '').rstrip()
    src, amend = '', False
    if o.exact_pick:   # a conflict-resolved pick a formatter hook would rewrap: no equal patch for deploy merge
        src, msg, amend = _exact_pick(d, o, msg)
    if not msg or not msg.strip():
        raise WtError("commit needs -Message '<subject>' or -MessageFile <file> (multi-line: write it to $(crafty.py dir -Agent <id> -Name commit-msg.txt) with the Write tool, then -MessageFile <that path>)")
    # a hand-made worktree lacks <hooksPath>/_ and hook deps
    common = _out(git(d, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    cw = _out(git('', f'--git-dir={common}', 'config', 'core.worktree', timeout=60))   # param-ok: hang bound
    main = (cw if osp.isabs(cw) else osp.join(common, cw)) if cw else osp.dirname(common.rstrip('\\/'))
    hd = P.hooks_dir(P.wt_repo_conf(P._full(main)) if main and osp.exists(main) else None)
    if main and osp.exists(osp.join(main, '.git')) and not P._same(main, d):
        main = P._full(main)
        added = list(P.add_dep_links(d, [main], None) or [])
        P.copy_hook_dirs(d, [main], hd)
        exclude_links(d, added)
        if added:
            print(f"linked from {main}: {', '.join(osp.relpath(x, d) for x in added)}")
    hp, c = _out(git(d, 'config', 'core.hooksPath')), []
    hp_full = (hp if osp.isabs(hp) else osp.join(d, hp)) if hp else ''
    if hp and not osp.exists(osp.join(hp_full, 'pre-commit')) and not osp.exists(osp.join(hp_full, 'prepare-commit-msg')):
        if osp.exists(osp.join(d, hd)):
            c = ['-c', f'core.hooksPath={hd}']
        else:
            print(f'WARNING: core.hooksPath={hp} missing here: hooks would be skipped', file=sys.stderr)
    stage = split_list(o.paths, r'[,\r\n]+')   # a space is part of a path; -Paths: a split commit stages only its group
    if stage and o.no_stage:
        raise WtError('commit: -Paths or -NoStage, not both')
    ig = setting('commit.ignore', None)   # test-run output never blocks a commit or lands in an MR
    ig = ig if ig is not None else [r.get('ignore') for r in test_runners() or [] if isinstance(r, dict)]
    skip = [f':(exclude,glob){x}' for y in (ig if isinstance(ig, list) else [ig]) for x in (y if isinstance(y, list) else [y]) if x]
    if not o.no_stage:
        o.fresh = d, P._lines(git(d, '-c', 'core.quotepath=false', 'ls-files', '--others', '--exclude-standard', '--', '.', *skip))
    if stage:
        gone = P._lines(git(d, '-c', 'core.quotepath=false', 'diff', '--cached', '--name-only', '--no-renames', '--diff-filter=D'))   # git rm'd: git add knows no such file
        todo = [x for x in stage if x.replace('\\', '/') not in gone or osp.lexists(osp.join(d, x))]
        if todo and git(d, 'add', '-A', '--', *todo, *skip).code:
            raise WtError(f"commit -Paths: git add failed for {', '.join(stage)}")
        left = P._lines(git(d, '-c', 'core.quotepath=false', 'ls-files', '--others', '--exclude-standard', '--', '.', *skip))
        if left:   # kitty-split-6: a split's new module stayed out of the commit that imports it
            print(f"WARNING: commit -Paths: {len(left)} new file(s) left unstaged: {', '.join(left[:8])}; name them in -Paths if this commit needs them", file=sys.stderr)
    elif not o.no_stage:
        ad = git(d, 'add', '-A', '--', '.', *skip)
        if ad.code and not _all_staged(d, skip):
            raise WtError(f"commit: git add failed, nothing committed: {' '.join((ad.err or ad.out or '').split())[:300]}")
    is_merge = bool(_out(git(d, 'rev-parse', '-q', '--verify', 'MERGE_HEAD')))   # merge subjects name branches
    wip = re.match(r'^(wip|chore\(wip\))[:(]', msg)
    is_kit = paths.is_kit_tree(d)
    kit_br = is_kit and not is_merge and not wip and _out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD')).startswith('kit/')
    if kit_br:
        kit_prep(d)
    why = []   # every unmet need in one refusal (learny-5: prose, then impact receipt, refused one by one)
    area = [x for x in meta(d, 'scope') if x]
    if area:   # the branch's diff and this commit stay in the brief area
        at, br = ''.join(meta(d, 'target')).strip(), _out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD'))
        fs = (P._lines(git(d, '-c', 'core.quotepath=false', 'diff', '--name-only', f'origin/{at}...HEAD')) if at else []) + P._lines(git(d, '-c', 'core.quotepath=false', 'diff', '--cached', '--name-only'))
        out = scope_outside(list(dict.fromkeys(fs)), area)
        if out:   # keyed by the branch (or the task it names) with or without -ScopeOk, as devtools.py mr / merge ask it (g-4ca86bef)
            w = _decide(*(['-Id', o.scope_ok] if o.scope_ok else []), '-Item', br, '-Gate', 'scope', '-MaxHours', str(int(params.num('decide.scopeWordHours'))), '-Branch', br, '-Files', ','.join(out))
            if not re.match(r'^WORD ', ' '.join((w.out or '').splitlines()).strip()):
                no = f'{o.scope_ok} does not count for {br}: ' if o.scope_ok else ''
                why.append(f"{no}{len(out)} file(s) outside the area ({', '.join(area)}): {', '.join(out[:12])}. Revert them (a product bug in a test-only area: pin today's behaviour, decide ask); an owner-approved exception counts only when filed on this branch or its task id (not on an area or spec item): bossy.py decide record -Gate scope -Item {br} ..., then -ScopeOk <id>; or the owner's question box, asked exactly: May {br} edit {', '.join(out)}? (decide record -Gate other -Source askuser)")
    if not is_merge and not wip and not src and osp.exists(osp.join(paths.KITLIB, 'crafty', 'adapters', 'proof.py')) and not is_kit:   # testing.md "Impact map"
        r = _py(DEVTOOLS, 'proof', '--branch', _out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD')), '--impact')
        im = [x for x in ((r.out or '') + '\n' + (r.err or '')).splitlines() if x]
        if r.code and any(x.startswith('GAP ') for x in im):
            why.append(' · '.join(im))
        elif r.code:
            print(f"WARNING: impact check failed: {' · '.join(im)}", file=sys.stderr)
    co = main or d   # a repo's own commitStyle, or a product subject in commitFormat, replaces the kit-wide conv rule: no conv warning
    pf = prose_check('merge-commit' if is_merge else 'commit', msg, drop='missing: conv' if str(host.repo_conf(P.checkout_name(co), 'commitStyle', '') or '') or (not is_kit and format_subject(msg.split('\n', 1)[0].rstrip())) else '')
    pf = [x for x in pf or [] if 'missing: conv' not in str(x)]
    if pf and not o.prose_ok and not wip and not src:   # a pick keeps the source's message
        from _kit.os_ import prose_unrun
        why.append(prose_unrun(pf) or f"{len(pf)} prose finding(s) above: rewrite the message (same facts; subject 72, body line 100 characters, 12 lines), or -ProseOk '<why>' for a format the brief fixes")
    if not is_merge:
        own = src and not (o.message or o.message_file or o.spec)   # -ExactPick with the source's own message: its target took it already
        csw = '' if own else commit_style(co, msg) or commitlint_why(d, msg)   # a hook that ignores commitlint (|| true) let a wrong prefix in
        if csw:
            why.append(csw)
        sc = _py(DEVTOOLS, 'precheck', '--staged', '--dir', d)   # secrets and task ids never enter a commit
        lines = [x for x in ((sc.out or '') + '\n' + (sc.err or '')).splitlines() if x]
        if sc.code == 1:
            why.append(' · '.join(x for x in lines if re.match(r'^PRECHECK', x)))
        elif sc.code:
            print(f"WARNING: staged precheck did not run: {' '.join(lines)}", file=sys.stderr)
    if kit_br and (why or src):   # the kit pre-commit hook's own blocks join the same refusal; -ExactPick: hooks off, so they run here
        hk = run_exe(python_exe(), ['-X', 'utf8', osp.join(d, 'kitlib', 'bossy', 'bossy.py'), 'precommit'], 600, cwd=d)   # param-ok: hang bound
        hl = (hk.out or '').splitlines()
        blk = [x.strip() for x in hl[next((n for n, x in enumerate(hl) if 'BLOCKED' in x), len(hl)):] if x.strip()] if hk.code else []   # its BLOCKED lines, no info lines
        why += blk or ([f"kit precommit failed (exit {hk.code}): {' '.join(((hk.err or '') + ' ' + (hk.out or '')).split())[:200]}"] if hk.code and src else [])
    if src:   # last, after every restaging step; before the commit: nothing to undo on a refusal
        bad = pick_mismatch(d, src, 'HEAD^' if amend else 'HEAD', split_list(o.conflicts, r'[,\r\n]+'))
        if bad:
            why.append(f"-ExactPick {src[:8]}: {len(bad)} file(s) differ from the source's -U0 patch: {', '.join(bad[:12])}. Restore them from {src[:8]} (git checkout {src[:8]} -- <file>); "
                       'a conflict file whose lines only moved: -Conflicts <file>')
    if why:
        _err('commit refused: ' + why[0] if len(why) == 1 else f'commit refused: {len(why)} needs, all listed:\n' + '\n'.join(f'  - {x}' for x in why))
    row = work.caller(agent=o.agent, dir=d)
    work.note(row, revive=False, doing=f"wt commit -Dir {d}{_again(o, stage, msg)}, HEAD was {_out(git(d, 'rev-parse', '--short', 'HEAD'))}")
    set_commit_env()   # the process exits after the commit
    nh, was = '', _out(git(d, 'rev-parse', '-q', '--verify', 'HEAD'))
    if src:   # hooks off for this commit only: an empty hooks folder, gone after it
        import shutil, tempfile
        nh = tempfile.mkdtemp(prefix='kit-no-hooks-', dir=git_dir(d))   # arch-ok: inside the repo's git dir, removed after the commit
        c = ['-c', f'core.hooksPath={nh}']
    try:
        r = git(d, *c, 'commit', '-m', msg, *(['--allow-empty'] if o.allow_empty else []), *(['--amend'] if amend else []), timeout=600)   # a deploy MR on a branch equal to its target; param-ok: hang bound
    finally:
        if nh:
            shutil.rmtree(nh, ignore_errors=True)
    _echo(r)
    if not r.code and not amend and _out(git(d, 'rev-parse', '-q', '--verify', 'HEAD')) == was:   # never a silent 0
        work.note(row, revive=False, doing='')
        _err(f'commit failed: git commit exited 0 and HEAD is still {was[:10] or "unborn"} (a hook undid it?): look at git -C {d} status, then commit again')
    if src and not r.code:
        print(f'exact pick of {src}: -U0 patch equal{" (-Conflicts: " + o.conflicts + ")" if o.conflicts else ""}, hooks off ({o.decision})')
    if not r.code and not is_merge and not is_kit:   # tidy-26: lint-staged prettier added ~60 reformat-only hunks to test files
        n_ws, n_real, ws = reformat_hunks(d)
        if n_ws > n_real:
            top = ', '.join(f'{f} ({n})' for f, n in sorted(ws.items(), key=lambda x: -x[1])[:6])
            print(f'WARNING: commit: {n_ws} whitespace-only hunk(s) outnumber the {n_real} real one(s) (a formatter on whole files, e.g. lint-staged '
                  f'prettier): {top}; review noise: format only the lines the task touched, revert the rest in the next commit', file=sys.stderr)
    if stage and not r.code:   # tidy-23: a named new file stayed out unnoticed
        out = P._lines(git(d, '-c', 'core.quotepath=false', 'status', '--porcelain', '--ignored', '--', *stage, *skip))
        named = {x.replace('\\', '/').strip('/') for x in stage}
        out = [x for x in out if not x.startswith('!!') or x[3:].strip('/') in named]   # ignored files inside a named folder: not asked for
        if out:
            print(f"WARNING: commit -Paths: {len(out)} named path(s) not committed: {', '.join(out[:8])} (!! = git-ignored, ?? = untracked)", file=sys.stderr)
    rc = commit_marker(co, d, r.code)
    if r.code:
        work.note(row, revive=False, doing='')
    elif (w := work.note(row, 'commit', _out(git(d, 'rev-parse', '--short', 'HEAD')), msg.strip().splitlines()[0],
                         {'worktree': d, 'branch': _out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD'))}, o.next, revive=False, doing='')):
        work.note_kit(row['unit'], 'commit', _out(git(d, 'rev-parse', '--short', 'HEAD')), msg.strip().splitlines()[0])   # its agent ended meanwhile: the key of the next one stays good
        print(w)
    return rc


def _status(o):
    d = resolve_wt(o.dir)
    t = ''.join(meta(d, 'target')).strip()
    print(f"branch: {_out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD'))}   target: {t}")
    if t:
        git(d, 'fetch', '-q', 'origin', t)
        print(f"ahead/behind origin/{t}: {re.sub(r'[ \t]+', ' / ', _out(git(d, 'rev-list', '--left-right', '--count', f'HEAD...origin/{t}')))}")
    for x in P._lines(git(d, 'log', '--oneline', '-3')) + (git(d, 'status', '--short').out or '').splitlines()[:30]:
        print(x)
    l = meta(d, 'links')
    if l:
        print(f"linked: {', '.join(l)}")


def _list(o):
    r = git(P.resolve_wt_repo(o.repo) if o.repo else os.getcwd(), 'worktree', 'list')   # -Repo <name>: a name, as wt new takes it (5 cd faults)
    for x in (r.out or '').splitlines():
        print(x)
    if r.code and getattr(r, 'err', ''):
        print(r.err.rstrip(), file=sys.stderr)
    return 0   # crafty.py: git's exit code never reaches the script's (not a repo: its error on stderr, exit 0)


def _sweep(o):
    from _kit.config import split_list
    r = P.kit_sweep(split_list(o.root) if o.root else list(P._conf().worktree_roots), o.idle_hours, o.dry_run)
    if o.json:
        print(_json.dumps(r, separators=(',', ':'), ensure_ascii=False))
        return
    for a in r['actions']:
        print(f"{'would go' if o.dry_run else 'gone'}: {a['path']}")
    for k in r['kept']:
        print(f'kept: {k}')
    for n in r['notes']:
        print(n)


# ---- remove: links first, then git worktree remove, then the branch when nothing is lost (never cwd: may be a main tree or the live kit)
def _finish(rp, br):
    """prune, then the branch when its verdict says nothing is lost -> lines."""
    git(rp, 'worktree', 'prune')
    if not br:
        return []
    try:
        gone, why, sn = P.delete_branch_if_safe(rp, br)
        if not gone:
            return [f'kept branch {br}: {why}']
        return [f'deleted branch {br} ({why})'] + ([sn] if sn else [])
    except Exception as e:
        return [f'kept branch {br}: verdict failed ({e})']


def _refuse_claimed(o, d):
    """A live agent's claimed tree goes only by its -Session, or its Claude process when no other live row shares it (another session removed two live kitties' trees)."""
    if o.takeover:
        return
    from _kit.proc import holder
    me, lp, lc = holder(), osp.abspath(d).rstrip('\\/').lower(), P.live_claims()
    rows = P.live_rows()
    solo = lambda r: sum(str(x.get('holderPid')) == str(r.get('holderPid')) for x in rows) == 1
    mine = lambda r: bool(me.get('holderPid')) and str(r.get('holderPid')) == str(me['holderPid']) and solo(r) \
        and str(r.get('holderStart') or me['holderStart']) == str(me['holderStart'])
    own = lambda r: bool(o.session) and r.get('session') == o.session
    by = [r for c, r in lc if c == lp and not own(r) and not mine(r)] + [r for c, r in P.live_claims(P.quiet_rows()) if c == lp and not own(r)]
    if by:
        r = by[0]
        raise WtError(f"wt remove refused: {d} is claimed by live board agent {r.get('agent')} (run {r.get('run') or '-'}, beat {r.get('beat')}): "
                      f"it removes its own tree after LANDED (-Session <its session>); gone or stuck (board show): -Takeover")


def _remove(o):
    from _kit.os_ import _is_link, _link_target, dir_link, dir_links, remove_dir_link, remove_node_modules, set_node_modules
    d, roots = o.dir, [o.root] if o.root else list(P._conf().worktree_roots)
    if o.name and not d:
        leaf = f'{o.name}-{osp.basename(P._full(o.repo))}'.lower() if o.repo else ''
        hits = [osp.join(rt, n) for rt in roots if osp.isdir(rt) for n in sorted(os.listdir(rt)) if osp.isdir(osp.join(rt, n))
                and (n.lower() == leaf if o.repo else n.lower() == o.name.lower() or n.lower().startswith(f'{o.name.lower()}-'))]
        if len(hits) != 1:
            raise WtError(f"wt remove -Name {o.name}: {len(hits)} worktrees match in {', '.join(roots)}" + (f": {', '.join(hits)}" if hits else '') + '; pass -Repo or -Dir')
        d = hits[0]
    if not d:
        raise WtError('remove needs -Dir <worktree> or -Name <name from wt new>')
    m = re.search(r'\$\{?\w', d)
    if m:
        raise WtError(f"wt remove -Dir '{d}' holds an unexpanded variable ({m.group(0)}): expand it in the caller (double-quoted path, no single quotes or escaped `$)")
    full = P._full(d)
    want = full.replace('\\', '/')
    repo_dirs = ([P._full(o.repo)] if o.repo and osp.exists(o.repo) else []) + P.repo_dirs()
    reg, unread = None, []
    for rp in repo_dirs:
        try:
            w = next((w for w in P.worktrees(rp) if P._same(w['path'], want)), None)
        except P.NoWorktreeList as e:
            unread.append(str(e))
            continue
        if w:
            reg = {'repo': rp, 'wt': w}
            break
    if unread and not reg and not osp.exists(osp.join(d, '.git')):   # its record may be in the unread repo
        raise WtError(f"wt remove: no repo that answered lists {d}, and git gave no worktree list for: {'; '.join(unread)}: run it again")
    in_root = any(x and P._same(x, osp.dirname(full)) for x in roots + [o.root])   # a root's direct child, never a folder inside a worktree
    if not osp.exists(d):   # removed already: prune + branch; unknown and outside the roots = typo
        if reg:
            for x in _finish(reg['repo'], reg['wt']['branch']):
                print(x)
            print(f"already gone: {d} (record pruned in {reg['repo']})")
            return 0
        if in_root:
            print(f'already gone: {d} (no folder, no repo lists it)')
            return 0
        raise WtError(f'no such folder: {d} (and no repo lists it as a worktree)')
    if not reg and in_root and _out(git(full, 'rev-parse', '--path-format=absolute', '--show-toplevel')).lower() != want.lower():   # a half-done remove
        _refuse_claimed(o, full)
        lv = P.leftover_verdict(full, repo_dirs)
        if not lv['delete']:
            raise WtError(f"wt remove: {d} is no worktree (no repo lists it) and holds {lv['why']}: keep what you need, then delete it by hand")
        P.remove_leftover(full)
        print(f"removed leftover {d} ({lv['why']})")
        return 0
    d = resolve_wt(d)
    if P.test_slot_dir(d):
        raise WtError(f'{d} is a pool slot: never deleted (its build caches stay warm); free it with wt release -Dir {d}')
    _refuse_claimed(o, d)
    br = _out(git(d, 'rev-parse', '--abbrev-ref', 'HEAD'))
    br = '' if br == 'HEAD' else br
    gd = _out(git(d, 'rev-parse', '--path-format=absolute', '--git-dir'))
    if gd == _out(git(d, 'rev-parse', '--path-format=absolute', '--git-common-dir')) or P._same(d, P._conf().kit):
        raise WtError(f'{d} is a main working tree or the running kit: wt remove only removes linked worktrees')
    links = sorted(set([x for x in meta(d, 'links') if x and osp.lexists(x)] + list(dir_links(d, 4))))
    st = git(d, 'status', '--porcelain')
    if 'index file corrupt' in (st.out or '') + (st.err or ''):   # bad signature 0x00000000 fails status and remove
        ix = osp.join(gd, 'index')
        os.replace(ix, f'{ix}.corrupt')
        if git(d, 'reset', '-q').code:
            os.replace(f'{ix}.corrupt', ix)
            raise WtError(f'wt remove: {d} has a corrupt index and git reset could not rebuild it: fix it by hand')
        os.remove(f'{ix}.corrupt')
        print(f'rebuilt the corrupt index of {d} from HEAD')
    farms = [x for x in links if osp.basename(x) == 'node_modules' and not _is_link(x)]
    links = [x for x in links if not any(x.startswith(f + os.sep) for f in farms)]
    if not o.force:   # dirty test before links go; ours don't count
        mine = [osp.relpath(x, d).replace('\\', '/') for x in links]
        if (now := git(d, 'status', '--porcelain')).code:
            raise WtError(f'wt remove: git gave no status of {d}: run it again')
        dirty = [x for x in P._lines(now) if x[3:].strip('"').rstrip('/') not in mine]
        if dirty:
            raise WtError(f'uncommitted or untracked files in {d} - commit/push or delete them, or pass -Force:\n' + '\n'.join(dirty[:10]))
    if not br and (tip := P.keep_tip(d, osp.basename(full))):   # -Force too: a commit is not a dirty file
        print(tip)
    undo = [(x, _link_target(x) if _is_link(x) else '') for x in links if x not in farms]
    farm_undo = []
    for f in farms:
        mf = osp.join(f, '.kit-farm.json')
        if osp.exists(mf):
            with open(mf, encoding='utf-8', errors='replace') as h:
                farm_undo.append((f, h.read().strip().split('|')))
    for x in links:
        if osp.lexists(x):
            (remove_node_modules if osp.basename(x) == 'node_modules' or not _is_link(x) else remove_dir_link)(x)
    main = re.sub(r'^worktree ', '', (P._lines(git(d, 'worktree', 'list', '--porcelain')) or [''])[0])
    cdir = osp.dirname(_out(git(d, 'rev-parse', '--path-format=absolute', '--git-common-dir')).rstrip('\\/'))
    r = git(main, 'worktree', 'remove', *(['--force'] if o.force else []), d)
    if r.code and any(x.startswith('worktree ') and P._same(x[9:], want) for x in P._lines(git(main, 'worktree', 'list', '--porcelain'))):
        for p, t in undo:
            if t and not osp.lexists(p):
                dir_link(p, t)
        for f, (src, *rest) in farm_undo:
            set_node_modules(f, src, cdir, rest[0] if rest else '')
        raise WtError(f"git worktree remove failed for {d} (links restored): {' '.join(((r.out or '') + ' ' + (r.err or '')).split())}; fix that, or -Force")
    if osp.exists(full):   # record gone, folder kept by a locked file: no links back into it
        lv = P.leftover_verdict(full, repo_dirs)
        if not lv['delete']:
            print(f"left {d} in place: {lv['why']}")
        else:
            try:
                P.remove_leftover(full)
            except Exception as e:
                print(f'left {d} in place: {e}')
    for x in _finish(main, br):
        print(x)
    row = work.caller(session=o.session, dir='' if o.session else d)
    if work.note(row, 'worktree removed', d, br, gone=d, revive=False):
        work.note_kit(row['unit'], 'worktree removed', d, br)   # its agent ended meanwhile: the next one's key stays good
    print(f'removed {d}')
