"""crafty checkpoint: the wip snapshot of porters' local wip/py-port-* branches (_kit/host.py wip_snapshot), a handoff refused on a dirty
worktree, on a temp repo + bare origin.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area checkpoint-wip. Exit codes: pytest's (0 pass, 1 a test failed)."""
import subprocess

from _kit import host
from helpers import git


def _repo(tmp_path, branch):
    d, o = tmp_path / 'wt', tmp_path / 'origin.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(o)], check=True, capture_output=True)
    d.mkdir()
    git(d, 'init', '-q', '-b', 'main')
    (d / 'a.txt').write_text('a', encoding='utf-8')
    git(d, 'add', '-A')
    git(d, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'feat: base')
    git(d, 'remote', 'add', 'origin', str(o))
    git(d, 'push', '-q', 'origin', 'main')
    git(d, 'switch', '-q', '-c', branch)
    (d / 'b.txt').write_text('b', encoding='utf-8')
    return d, o


def test_wip_snapshot_takes_porter_branches(kit_env, tmp_path):
    d, o = _repo(tmp_path, 'wip/py-port-crafty-x')
    assert host.wip_snapshot(str(d), 'checkpoint worktree') != 'wip: not a work branch'
    assert git(o, 'for-each-ref', '--format=%(refname)', 'refs/heads/wip/').stdout.strip() == 'refs/heads/wip/wip/py-port-crafty-x'


def test_wip_snapshot_skips_other_wip_branches(kit_env, tmp_path):
    d, _ = _repo(tmp_path, 'wip/feat-x')
    assert host.wip_snapshot(str(d)) == 'wip: not a work branch'


def test_handoff_checkpoint_refuses_uncommitted_work(kit_env, tmp_path, capsys):
    from crafty.lib.checkpoint import checkpoint
    d, _ = _repo(tmp_path, 'f/x')
    brief = tmp_path / 'brief.md'
    assert checkpoint(agent='c7', run='r7', step='loop', dir=str(d), brief=str(brief)) == 1
    assert 'uncommitted changes' in capsys.readouterr().out and not brief.exists()
