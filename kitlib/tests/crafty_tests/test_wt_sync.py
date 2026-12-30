"""wt_sync: the pool's warm size and the sweep (kitlib/crafty/lib/wt_sync.py): pool_usage learns from held slots, kit_sweep keeps the deploy-merge worktree, the leftover cap.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area wt-sync. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, types

import pytest
from crafty.lib import wt as W, wt_lease as L, wt_pool as P, wt_sync as S
from helpers import git


def test_pool_warm_learns_from_held(monkeypatch, tmp_path):
    """pool_usage: under a day of samples warm = the most slots held yet (<= the default); after a day p90 + 1."""
    import datetime as dt
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, **kw: str(tmp_path / name))
    monkeypatch.setattr(S, 'checkout_name', lambda r: 'svc')
    monkeypatch.setattr(S, 'read_slot_lease', lambda f: {'agent': 'a'} if f == 'held' else None)
    monkeypatch.setattr(P.params, 'add_obs', lambda *a: None)
    t0, one = dt.datetime(2026, 12, 1, 9), [{'n': 1, 'file': 'held'}]
    assert P.pool_usage('r', 10, 2, [], now=t0)['warm'] == 0   # a new repo, nothing held: no spare checkout
    assert P.pool_usage('r', 10, 2, one, now=t0 + dt.timedelta(hours=1))['warm'] == 1
    assert P.pool_usage('r', 10, 2, one, now=t0 + dt.timedelta(days=1, hours=1))['warm'] == 2


@pytest.mark.real
def test_sync_never_moves_a_branch_a_lease_just_took(tmp_path, monkeypatch):
    """wt pool's sync: a branch checked out after the sync listed the worktrees stays; a free one goes forward; a failed fetch is on record."""
    up, r, s, kit = (tmp_path / n for n in ('up', 'r', 's', 'kit'))
    up.mkdir()
    git(up, 'init', '-q', '-b', 'main')
    git(up, 'commit', '-q', '--allow-empty', '-m', 'i')
    git(tmp_path, 'clone', '-q', str(up), str(r))
    for b in ('f/x', 'f/y'):
        git(r, 'branch', '-q', '--track', b, 'origin/main')
    git(r, 'checkout', '-q', '--detach')
    git(up, 'commit', '-q', '--allow-empty', '-m', 'new')
    monkeypatch.setattr(S.paths, 'kit_path', lambda name, *a, **kw: (kit / name).mkdir(parents=True, exist_ok=True) or str(kit / name))
    monkeypatch.setattr(S, 'pool_size', lambda x: 0)
    real = S.git

    def racing(d, *a, **kw):
        if 'refs/remotes/origin/main:refs/heads/f/x' in a:
            git(r, 'worktree', 'add', '-q', str(s), 'f/x')
        return real(d, *a, **kw)
    monkeypatch.setattr(S, 'git', racing)
    at = lambda b: git(r, 'log', '-1', '--format=%s', b).stdout.strip()
    got = S.sync_repo(str(r))
    assert got['diverged'] == ['f/x update failed'] and (at('f/x'), at('f/y')) == ('i', 'new')
    git(r, 'remote', 'set-url', 'origin', str(tmp_path / 'gone'))
    S.sync_repo(str(r))
    assert S.repo_sync_state()[0]['err'].startswith('fetch failed')


@pytest.mark.real
def test_sweep_keeps_the_deploy_merge_worktree(tmp_path, monkeypatch):
    """kit_sweep keeps a clean idle deploymerge-* worktree for the next merge's reset."""
    repo, root = tmp_path / 'repo', tmp_path / 'wt'
    git(tmp_path, 'init', '-q', '-b', 'main', str(repo))
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'one')
    git(repo, 'worktree', 'add', '-q', '-b', 'deploy/staging', str(root / 'deploymerge-staging-repo'), 'main')
    monkeypatch.setattr(S, 'repo_dirs', lambda: [str(repo)])
    monkeypatch.setattr(S, 'wt_held_test', lambda: lambda d: '')
    monkeypatch.setattr(S, 'keep_branch_rx', lambda rp: '^main$')
    r = P.kit_sweep([str(root)], idle_hours=0, dry_run=True)
    assert not r['actions'] and any('deploymerge-staging-repo' in k and 'reused by the next merge' in k for k in r['kept']), r
    big, seen, walk = root / 'stray-store', [], P._walk_files   # a stray dependency tree: counting stops at the cap (recover took 2 min)
    big.mkdir()
    for i in range(520):
        (big / f'f{i}').write_text('x')
    monkeypatch.setattr(S, '_walk_files', lambda d, depth=None: (seen.append(f) or f for f in walk(d, depth)))
    monkeypatch.setattr(S, 'dep_stores', lambda links=False: [])
    assert P.leftover_verdict(str(big), [])['why'] == 'over 500 files: check by hand' and len(seen) == 501


@pytest.mark.real
def test_sweep_asks_side_by_side_and_looks_again(tmp_path, monkeypatch):
    """kit_sweep: two repos' branch reads overlap, a failing fetch is asked once, and a branch that moved since its verdict stays."""
    import threading
    repos = [str(tmp_path / n) for n in ('a', 'b')]
    for r in repos:
        git(tmp_path, 'init', '-q', '-b', 'main', r)
        git(r, 'commit', '-q', '--allow-empty', '-m', 'one')
        git(r, 'branch', 'f/x')
    monkeypatch.setattr(S, 'repo_dirs', lambda: repos)
    monkeypatch.setattr(S, 'wt_held_test', lambda: lambda d: '')
    meet, looked, asked = threading.Barrier(2, timeout=10), [], []
    has = lambda r: bool(git(r, 'branch', '--list', 'f/x').stdout.strip())

    def verdict(repo, branch, ctx, idle_hours=None, ignore_checkout=False):
        if branch != 'f/x':
            return {'branch': branch, 'delete': False, 'why': 'protected (main)'}
        looked.append(repo)
        stale, ctx['refs'] = ctx.get('refs') is not None, {}
        if looked.count(repo) == 1:
            meet.wait()   # one repo after the other breaks the barrier
        moved = looked.count(repo) > 1 and repo == repos[1] and not stale   # cached refs never show the move
        return {'branch': branch, 'tip': git(repo, 'rev-parse', branch).stdout.strip(), 'delete': not moved, 'why': 'moved 0 min ago' if moved else 'merged into origin/main'}
    monkeypatch.setattr(S, 'branch_verdict', verdict)
    monkeypatch.setattr('_kit.host.git_fetch', lambda d, **kw: True)
    r = P.kit_sweep([], idle_hours=1, dry_run=True)
    assert [a['path'] for a in r['actions']] == ['f/x in a: merged into origin/main', 'f/x in b: merged into origin/main'] and has(repos[0]) and has(repos[1])
    looked.clear()
    r = P.kit_sweep([], idle_hours=1)
    assert [a['path'] for a in r['actions']] == ['f/x in a: merged into origin/main'] and r['kept'] == ['f/x in b: moved 0 min ago']
    assert not has(repos[0]) and has(repos[1])
    monkeypatch.setattr('_kit.host.git_fetch', lambda d, **kw: asked.append(d))   # None: the fetch failed
    for k in (1, 2):
        git(repos[0], 'worktree', 'add', '-q', '-b', f'g/{k}', str(tmp_path / 'wt' / f'w{k}-a'), 'main')
    r = P.kit_sweep([str(tmp_path / 'wt')], idle_hours=0, dry_run=True)
    assert sorted(asked) == repos and sum('git fetch failed' in k for k in r['kept']) == 2 and len(r['notes']) == 2 and not r['actions'], r
    real = S.git
    monkeypatch.setattr(S, 'git', lambda d, *a, **kw: P.git(d, 'no-such-verb') if a[0] == 'status' else real(d, *a, **kw))
    r = P.kit_sweep([str(tmp_path / 'wt')], idle_hours=0, dry_run=True)
    assert sum('git status failed' in k for k in r['kept']) == 2 and not r['actions'], r   # unknown is never clean
    (tmp_path / 'wt' / 'half-gone').mkdir()   # no worktree list of a repo: its folders are no leftovers
    monkeypatch.setattr(P, 'git', lambda d, *a, **kw: real(d, 'no-such-verb') if a[:2] == ('worktree', 'list') else real(d, *a, **kw))
    r = P.kit_sweep([str(tmp_path / 'wt')], idle_hours=0, dry_run=True)
    assert sum('no worktree list' in k for k in r['kept']) == 3 and not r['actions'], r
    monkeypatch.setattr(S, 'repo_dirs', lambda: [])   # a repo the config does not name: its worktrees are no leftovers either
    monkeypatch.setattr(S, 'git', lambda d, *a, **kw: P.git(d, *a, **kw))
    r = P.kit_sweep([str(tmp_path / 'wt')], idle_hours=0, dry_run=True)
    assert sum('a live worktree, its repo gave no list' in k for k in r['kept']) == 2, r


@pytest.mark.real
def test_a_repo_without_a_worktree_list_never_stops_the_others(tmp_path, monkeypatch, capsys):
    """wt pool, wt remove, pool.total and the branch verdict: the readable repos go on, the other is named, its folders stay."""
    bad, good = (str(tmp_path / n) for n in ('bad', 'good'))
    for r in (bad, good):
        git(tmp_path, 'init', '-q', '-b', 'main', r)
        git(r, 'commit', '-q', '--allow-empty', '-m', 'i')
        git(r, 'branch', 'f/x')
        git(r, 'remote', 'add', 'origin', r)
    sub = tmp_path / 'good' / 'sub'
    sub.mkdir()
    assert len(P.worktrees(str(sub))) == 1 and P.worktrees(str(tmp_path)) == [] == P.worktrees(str(tmp_path / 'none'))   # git answers for a subfolder; no repo: none
    wt = tmp_path / 'wt'
    slot, mine, left = wt / 'S1-good', wt / 'x-good', wt / 'half'
    git(good, 'worktree', 'add', '-q', '--detach', str(slot), 'main')
    P.set_meta(str(slot), 'slot', 1)
    git(good, 'worktree', 'add', '-q', '-b', 'f/z', str(mine), 'main')
    left.mkdir()
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, *a, **k: ((tmp_path / 'kit' / name).mkdir(parents=True, exist_ok=True), str(tmp_path / 'kit' / name))[1])
    real, off = P.git, [bad]
    monkeypatch.setattr(P, 'git', lambda d, *a, **k: real(d, 'no-such-verb') if a[:2] == ('worktree', 'list') and str(d) in off else real(d, *a, **k))
    monkeypatch.setattr(P, '_repos', lambda: [{'name': 'bad', 'checkout': bad}, {'name': 'good', 'checkout': good}])
    for m in (P, S):
        monkeypatch.setattr(m, 'repo_dirs', lambda: [bad, good])
        monkeypatch.setattr(m, 'pool_size', lambda r: 2)
    o = types.SimpleNamespace(repo='', migrate=False, sync=False, dry_run=True, json=True)
    P.wt_pool(o)
    got = json.loads(capsys.readouterr().out)
    assert [s['path'] for s in got['slots']] == [str(slot).replace('\\', '/')] and 'worktree list' in got['unread']['bad'], got
    o.json = False
    P.wt_pool(o)
    out = capsys.readouterr().out
    assert 'pool bad: not read' in out and 'pool good: 1/2 slots, 1 free' in out, out
    assert 'worktree list' in P.sync_repo(bad)['err']
    o.migrate = True
    P.wt_pool(o)
    out = capsys.readouterr().out
    assert 'keep  bad: ' in out and 'x-good' in out, out
    v = P.branch_verdict(bad, 'f/x', {}, idle_hours=0)
    assert not v['delete'] and 'no worktree list' in v['why']
    num, taken = P.params.num, []
    monkeypatch.setattr(P.params, 'num', lambda k, *a, **kw: 20 if k == 'pool.total' else num(k, *a, **kw))
    assert P.use_pool_total(good, lambda: taken.append(1)) == '' and taken
    with pytest.raises(P.WtError, match='worktree list'):   # its own count is never a guess
        P.use_pool_total(bad, lambda: taken.append(2))
    monkeypatch.setattr(W, '_refuse_claimed', lambda *a: None)
    monkeypatch.setattr(W, '_finish', lambda *a: [])
    rm = lambda d: W._remove(types.SimpleNamespace(repo='', dir=str(d), name='', root=str(wt), force=False, session='', agent=''))
    rm(mine)
    assert not mine.exists()
    for d in (left, wt / 'gone'):   # it may be the unread repo's
        with pytest.raises(P.WtError, match='worktree list'):
            rm(d)
    assert left.exists()
    off.clear()
    rm(left)
    assert not left.exists()


@pytest.mark.real
@pytest.mark.parametrize('change, want', [('held', 'held by a board agent'), ('dirty', 'uncommitted files'), ('sized', 'uncommitted files'), ('moved', 'on no remote branch'),
                                          ('unfetched', 'git fetch failed')])
def test_sweep_keeps_a_worktree_that_changed_since_its_first_look(kit_env, tmp_path, monkeypatch, change, want):
    """kit_sweep, real run: an agent claims, writes in or commits to a worktree after its first look, or the host no longer answers: it stays."""
    from crafty.lib import wt as W
    host, repo, wt, snaps, removed, fetches = tmp_path / 'host.git', tmp_path / 'a', tmp_path / 'wt' / 'w-a', [], [], []
    git(tmp_path, 'init', '-q', '--bare', '-b', 'main', str(host))
    git(tmp_path, 'init', '-q', '-b', 'main', str(repo))
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'one')
    git(repo, 'remote', 'add', 'origin', str(host))
    git(repo, 'push', '-q', 'origin', 'main')
    git(repo, 'remote', 'set-head', 'origin', 'main')
    git(repo, 'worktree', 'add', '-q', '-b', 'g/1', str(wt), 'main')
    real, real_fetch, real_bytes = P.branch_verdict, S.host.git_fetch, S._tree_bytes
    monkeypatch.setattr(S.host, 'FETCHED', {})   # the real 10 min memo, empty

    def fetch(d, **kw):
        fetches.append(d)
        if change == 'unfetched' and len(fetches) == 2:
            host.rename(tmp_path / 'gone.git')
        return real_fetch(d, **kw)

    def tree_bytes(p):
        if change == 'sized':   # written while a big tree is measured
            (wt / 'new.txt').write_text('x')
        return real_bytes(p)
    monkeypatch.setattr(S, '_tree_bytes', tree_bytes)

    def held_test():
        snaps.append(1)
        if change == 'moved' and len(snaps) == 2:
            git(wt, 'commit', '-q', '--allow-empty', '-m', 'unpushed work')
        who = 'a board agent' if change == 'held' and len(snaps) > 1 else ''   # fixed now, as a real snapshot is
        return lambda d: who

    def verdict(rp, branch, ctx, **kw):
        v = real(rp, branch, ctx, **kw)
        if change == 'dirty' and kw.get('ignore_checkout'):
            (wt / 'new.txt').write_text('x')
        return v
    monkeypatch.setattr(S, 'repo_dirs', lambda: [str(repo)])
    monkeypatch.setattr(S, 'wt_held_test', held_test)
    monkeypatch.setattr(S, 'branch_verdict', verdict)
    monkeypatch.setattr(S, 'write_atomic', lambda *a, **k: None)
    for m in (S, P):
        monkeypatch.setattr(m, 'keep_branch_rx', lambda rp: '^main$')
    monkeypatch.setattr('_kit.host.merged_mrs', lambda *a, **k: [])
    monkeypatch.setattr('_kit.host.git_fetch', fetch)
    monkeypatch.setattr(W, 'wt', lambda verb, dir='': removed.append(dir))   # a wrong verdict shows here, nothing is deleted
    r = P.kit_sweep([str(tmp_path / 'wt')], idle_hours=0, dry_run=True)
    assert len(r['actions']) == 1 and not removed, r   # the first look says it can go
    (wt / 'new.txt').unlink(missing_ok=True)
    snaps.clear(), fetches.clear()
    r = P.kit_sweep([str(tmp_path / 'wt')], idle_hours=0)
    assert not removed and not r['actions'] and any(want in k for k in r['kept']), r


@pytest.mark.parametrize('hosts, n', [(('gitlab.com', 'gitlab.example.com'), 1), (('gitlab.com', 'github.com'), 8), (('gitlab.com', 'gitlab.com'), 8)])
def test_host_workers_is_one_for_two_gitlab_hosts(monkeypatch, hosts, n):
    """_host_workers: merged_mrs names the host in one environment variable, so two GitLab hosts are read one by one."""
    monkeypatch.setattr(S.host, 'origin', lambda d: {'host': d, 'port': ''})
    monkeypatch.setattr(S.host, 'git_host', lambda: 'gitlab.com')
    monkeypatch.setattr(S.host, 'host_type', lambda: 'gitlab')
    assert S._host_workers(list(hosts)) == n


def test_once_runs_its_maker_once_for_many_threads():
    """once: eight threads ask for one key, its maker runs once and each gets the whole value."""
    import time
    ctx, made = {}, []

    def make():
        time.sleep(0.05)
        made.append(1)
        return {'whole': True}
    got = S._side_by_side(lambda _: P.once(ctx, 'refs', make), range(8))
    assert made == [1] and got == [{'whole': True}] * 8


@pytest.mark.real
def test_sweep_takes_a_holder_snapshot_per_removal(tmp_path, monkeypatch):
    """kit_sweep, real run: a worktree claimed while an earlier one is removed stays."""
    from crafty.lib import wt as W
    repo, claimed, removed = tmp_path / 'a', set(), []
    git(tmp_path, 'init', '-q', '-b', 'main', str(repo))
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'one')
    for n in ('w1', 'w2'):
        git(repo, 'worktree', 'add', '-q', '-b', f'g/{n}', str(tmp_path / 'wt' / n), 'main')

    def held_test():
        now = set(claimed)
        return lambda d: 'a running process' if S.osp.basename(d) in now else ''
    monkeypatch.setattr(S, 'repo_dirs', lambda: [str(repo)])
    monkeypatch.setattr(S, 'wt_held_test', held_test)
    monkeypatch.setattr(S, 'keep_branch_rx', lambda rp: '^main$')
    monkeypatch.setattr(S, 'branch_verdict', lambda rp, b, ctx, idle_hours=None, ignore_checkout=False: {'branch': b, 'delete': ignore_checkout, 'why': 'merged into origin/main'})
    monkeypatch.setattr(S, 'write_atomic', lambda *a, **k: None)
    monkeypatch.setattr('_kit.host.git_fetch', lambda d, **kw: True)
    monkeypatch.setattr(W, 'wt', lambda verb, dir='': (removed.append(S.osp.basename(dir)), claimed.add('w2')))
    r = P.kit_sweep([str(tmp_path / 'wt')], idle_hours=0)
    assert removed == ['w1'] and any('w2: held by a running process' in k for k in r['kept']), (removed, r)


@pytest.mark.real
@pytest.mark.parametrize('how', ['rebase', 'bisect', 'alias', 'late'])
def test_sweep_keeps_a_branch_git_itself_would_not_delete(tmp_path, monkeypatch, how):
    """kit_sweep, real run: the branch of a paused rebase or bisect, or checked out while it is deleted, stays; a symbolic branch goes without the branch it names."""
    repo, wt = tmp_path / 'a', tmp_path / 'side'
    git(tmp_path, 'init', '-q', '-b', 'main', str(repo))
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'one')
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'two')
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'main')
    git(repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
    if how == 'alias':
        git(repo, 'symbolic-ref', 'refs/heads/f/x', 'refs/heads/main')
        git(repo, 'config', 'branch.f/x.remote', 'origin')
    elif how == 'late':
        git(repo, 'branch', '-q', 'f/x', 'main')
        real_git = P.git

        def late(d, *a, **kw):
            if a[:3] == ('update-ref', '--no-deref', '-d'):
                git(repo, 'worktree', 'add', '-q', str(wt), 'f/x')
            return real_git(d, *a, **kw)
        monkeypatch.setattr(P, 'git', late)
    else:
        git(repo, 'worktree', 'add', '-q', '-b', 'f/x', str(wt), 'main')
        if how == 'bisect':
            git(wt, 'bisect', 'start')
            git(wt, 'checkout', '-q', '--detach')
        else:
            git(wt, 'rebase', '-q', '--exec', 'exit 1', '--force-rebase', 'HEAD~1', check=False)
    for m in (S, P):
        monkeypatch.setattr(m, 'keep_branch_rx', lambda rp: '^main$')
    monkeypatch.setattr(S, 'repo_dirs', lambda: [str(repo)])
    monkeypatch.setattr(S, 'wt_held_test', lambda: lambda d: '')
    monkeypatch.setattr(S, 'write_atomic', lambda *a, **k: None)
    monkeypatch.setattr('_kit.host.git_fetch', lambda d, **kw: True)
    real = P.branch_verdict
    monkeypatch.setattr(S, 'branch_verdict', lambda rp, b, ctx, **kw: real(rp, b, ctx, **{**kw, 'idle_hours': 0}))
    r = P.kit_sweep([], idle_hours=1)
    left = git(repo, 'for-each-ref', '--format=%(refname:short)', 'refs/heads').stdout.split()
    assert left == (['main'] if how == 'alias' else ['f/x', 'main']), r
    assert 'branch.f/x' not in git(repo, 'config', '--local', '--list').stdout
    assert bool(r['actions']) == (how == 'alias') and bool(r['kept']) == (how != 'alias'), r   # a refused delete is never listed as removed
    assert how != 'late' or git(wt, 'rev-parse', 'HEAD').stdout == git(repo, 'rev-parse', 'main').stdout


@pytest.mark.real
@pytest.mark.parametrize('path', ['sweep', 'remove', 'sync', 'lanes'])
def test_a_commit_after_the_verdict_keeps_its_branch(kit_env, tmp_path, monkeypatch, path):
    """kit_sweep, delete_branch_if_safe (wt remove, wt release), sync_repo and lane_migrate: a commit made between the verdict and the delete keeps the branch, listed as kept."""
    host, repo = tmp_path / 'host.git', tmp_path / 'a'
    git(tmp_path, 'init', '-q', '--bare', '-b', 'main', str(host))
    git(tmp_path, 'init', '-q', '-b', 'main', str(repo))
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'one')
    git(repo, 'remote', 'add', 'origin', str(host))
    git(repo, 'push', '-q', 'origin', 'main', 'main:f/x')
    git(repo, 'remote', 'set-head', 'origin', 'main')
    git(repo, 'branch', '-q', '--track', 'f/x', 'origin/f/x')
    git(host, 'update-ref', '-d', 'refs/heads/f/x')   # upstream gone, its work in main
    made, looks, real, real_git = [], [], P.branch_verdict, S.git

    def commit():
        made.append(git(repo, 'commit-tree', '-p', 'f/x', '-m', 'unpushed', 'f/x^{tree}').stdout.strip())
        git(repo, 'update-ref', 'refs/heads/f/x', made[0])

    def verdict(rp, b, ctx, **kw):
        v = real(rp, b, ctx, **{**kw, 'idle_hours': 0})
        looks.append(b)
        if v['delete'] and not made and looks.count(b) == (2 if path == 'sweep' else 1):   # the sweep looks twice
            commit()
        return v

    def sync_git(d, *a, **kw):
        r = real_git(d, *a, **kw)
        if a[0] == 'merge-base' and not made:
            commit()
        return r
    for m in (S, P):
        monkeypatch.setattr(m, 'keep_branch_rx', lambda rp: '^main$')
    monkeypatch.setattr(S, 'repo_dirs', lambda: [str(repo)])
    monkeypatch.setattr(S, 'wt_held_test', lambda: lambda d: '')
    monkeypatch.setattr(S, 'write_atomic', lambda *a, **k: None)
    if path == 'sweep':
        monkeypatch.setattr(S, 'branch_verdict', verdict)
        r = P.kit_sweep([], idle_hours=1)
        said, gone = r['kept'], [a for a in r['actions'] if 'f/x' in a['path']]
    elif path == 'remove':
        monkeypatch.setattr(L, 'branch_verdict', verdict)
        gone, why, _ = P.delete_branch_if_safe(str(repo), 'f/x')
        said = [f'f/x {why}']
    elif path == 'lanes':
        env = types.SimpleNamespace(env_names=lambda: ['e'], env_repos=lambda e: {'a': {'cfg': {'checkout': str(repo)}, 'target': 'main'}}, state_file=lambda e: str(tmp_path / 'e.json'), read_state=lambda e: {})
        monkeypatch.setattr(P, '_envy', lambda: (env, env, None, None))
        monkeypatch.setattr(P, 'move_lane_worktree', lambda *a: None)
        monkeypatch.setattr(P, 'wt_held_test', lambda: lambda d: '')
        monkeypatch.setattr(P, 'git', sync_git)
        r = P.lane_migrate()
        said, gone = [x for x in r if x.startswith('kept')], [x for x in r if x.startswith('deleted')]
    else:
        monkeypatch.setattr(S, 'git', sync_git)
        monkeypatch.setattr(S, 'slots', lambda rp: [])
        monkeypatch.setattr(S, 'pool_size', lambda rp: 0)
        monkeypatch.setattr(S.host, 'repo_conf', lambda n, k, d=None: 'main' if k == 'target' else d)
        monkeypatch.setattr(P.paths, 'kit_path', lambda name, **kw: str(tmp_path))
        r = P.sync_repo(str(repo))
        said, gone = r['diverged'], r['pruned']
    left = git(repo, 'for-each-ref', '--format=%(objectname)', 'refs/heads/f/x').stdout.split()
    assert made and left == made and not gone and any('f/x' in x for x in said), (left, said, gone)
