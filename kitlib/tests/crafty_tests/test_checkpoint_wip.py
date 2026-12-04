"""crafty checkpoint: the wip snapshot of porters' local wip/py-port-* branches (_kit/host.py wip_snapshot), on a temp repo + bare origin.
Usage: pytest kitlib/tests/crafty/test_checkpoint_wip.py. Exit codes: pytest's."""
import subprocess

from _kit import host


def _git(d, *a):
    return subprocess.run(['git', '-C', str(d), *a], check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path, branch):
    d, o = tmp_path / 'wt', tmp_path / 'origin.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(o)], check=True, capture_output=True)
    d.mkdir()
    _git(d, 'init', '-q', '-b', 'main')
    (d / 'a.txt').write_text('a', encoding='utf-8')
    _git(d, 'add', '-A')
    _git(d, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'feat: base')
    _git(d, 'remote', 'add', 'origin', str(o))
    _git(d, 'push', '-q', 'origin', 'main')
    _git(d, 'switch', '-q', '-c', branch)
    (d / 'b.txt').write_text('b', encoding='utf-8')
    return d, o


def test_wip_snapshot_takes_porter_branches(kit_env, tmp_path):
    d, o = _repo(tmp_path, 'wip/py-port-crafty-x')
    assert host.wip_snapshot(str(d), 'checkpoint worktree') != 'wip: not a work branch'
    assert _git(o, 'for-each-ref', '--format=%(refname)', 'refs/heads/wip/') == 'refs/heads/wip/wip/py-port-crafty-x'


def test_wip_snapshot_skips_other_wip_branches(kit_env, tmp_path):
    d, _ = _repo(tmp_path, 'wip/feat-x')
    assert host.wip_snapshot(str(d)) == 'wip: not a work branch'
