"""crafty checkpoint: wt release keeping a branch only its wip snapshot holds, a handoff refused on a dirty worktree, no-push keeps the
work local, on a temp repo + bare origin (wip_snapshot itself: core/test_host.py).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area checkpoint-wip. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from _kit import host
from helpers import _commit, _repo, _wip_refs, git


@pytest.mark.real
def test_release_keeps_a_branch_only_its_wip_snapshot_holds(kit_env, tmp_path, monkeypatch):
    """wt release's branch_verdict: origin/wip/<branch> is no push of the work; a branch pushed as itself is."""
    from crafty.lib import wt_pool as P
    monkeypatch.setattr(host, 'merged_mrs', lambda *a, **k: [])
    d, o = _repo(tmp_path, 'f/x')
    _commit(d, 'feat: work', **{'c.txt': 'c'})
    assert host.wip_snapshot(str(d)).startswith('wip: pushed origin/wip/f/x')
    git(d, 'fetch', '-q', 'origin')
    v = P.branch_verdict(str(d), 'f/x', {}, idle_hours=0, ignore_checkout=True)
    assert not v['delete'] and v['why'].startswith('1 commit(s) on no remote branch')
    git(d, 'push', '-q', 'origin', 'f/x')
    git(d, 'fetch', '-q', 'origin')
    assert not P.branch_verdict(str(d), 'f/x', {}, idle_hours=0, ignore_checkout=True)['delete']   # open: origin/f/x not merged
    (d / 'e.txt').write_text('e', encoding='utf-8')
    assert host.wip_snapshot(str(d)).startswith('wip: pushed origin/wip/f/x')
    git(d, 'push', '-q', 'origin', 'f/x:main')   # merged; the snapshot still holds e.txt, never committed on f/x
    git(d, 'remote', 'set-head', 'origin', 'main')
    git(d, 'fetch', '-q', 'origin')
    git(d, 'switch', '-q', '--detach')
    from crafty.lib import wt   # wt remove's branch step reads the same verdict
    assert wt._finish(str(d), '') == []
    with monkeypatch.context() as m:
        m.setattr(P, 'delete_branch_if_safe', lambda rp, br: 1 / 0)
        assert wt._finish(str(d), 'f/x') == ['kept branch f/x: verdict failed (division by zero)']
    out = wt._finish(str(d), 'f/x')
    assert out[0] == 'deleted branch f/x (merged into origin/main)' and out[1].startswith('wip: origin/wip/f/x kept (files not on ') and _wip_refs(o) == 'refs/heads/wip/f/x'
    assert wt._finish(str(d), 'f/x')[0].startswith('kept branch f/x: ')   # gone already: never deleted twice


@pytest.mark.real
def test_handoff_checkpoint_refuses_uncommitted_work(kit_env, tmp_path, capsys):
    from crafty.lib.checkpoint import checkpoint
    d, _ = _repo(tmp_path, 'f/x')
    brief = tmp_path / 'brief.md'
    assert checkpoint(agent='c7', run='r7', step='loop', dir=str(d), brief=str(brief)) == 1
    assert 'uncommitted changes' in capsys.readouterr().out and not brief.exists()
    assert checkpoint(agent='c7', notes='T4 PASS') == 2 and '-Step missing (-Notes rides on a step' in capsys.readouterr().out   # learny-11: -Notes alone


@pytest.mark.real
def test_checkpoint_no_push_keeps_the_work_local(kit_env, tmp_path, capsys):
    from crafty.lib.checkpoint import checkpoint
    d, o = _repo(tmp_path, 'kit/x')
    _commit(d, 'feat: work', **{'c.txt': 'c'})
    assert checkpoint(agent='c8', run='r8', step='loop', dir=str(d), no_push=True) == 0
    assert '(-NoPush)' in capsys.readouterr().out and not _wip_refs(o)
    assert checkpoint(agent='c8', run='r8', step='mr', dir=str(d)) == 0 and _wip_refs(o) == 'refs/heads/wip/kit/x'
    capsys.readouterr()
    assert checkpoint(agent='c8', run='r8', step='Done', dir=str(d)) == 0 and not _wip_refs(o)   # any case: done drops the snapshot
    assert '-> next none' in capsys.readouterr().out
