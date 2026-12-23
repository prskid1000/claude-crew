"""wt_sync: the pool's warm size and the sweep (kitlib/crafty/lib/wt_sync.py): pool_usage learns from held slots, kit_sweep keeps the deploy-merge worktree, the leftover cap.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area wt-sync. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest
from crafty.lib import wt_pool as P, wt_sync as S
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
        if looked.count(repo) == 1:
            meet.wait()   # one repo after the other breaks the barrier
        moved = looked.count(repo) > 1 and repo == repos[1]
        return {'branch': branch, 'delete': not moved, 'why': 'moved 0 min ago' if moved else 'merged into origin/main'}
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
