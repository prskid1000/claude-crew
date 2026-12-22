"""crafty checkpoint: the wip snapshot of wip/* branches too (_kit/host.py wip_snapshot), wt release keeping a branch only it holds, its refusals (rewritten history, kit org terms), the pre-push commit scan past stale remote refs, a handoff refused on a dirty
worktree, on a temp repo + bare origin.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area checkpoint-wip. Exit codes: pytest's (0 pass, 1 a test failed)."""
import subprocess

import pytest

from _kit import host
from helpers import git


def _repo(tmp_path, branch):
    d, o = tmp_path / 'wt', tmp_path / 'origin.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(o)], check=True, capture_output=True)
    d.mkdir()
    git(d, 'init', '-q', '-b', 'main')
    (d / 'a.txt').write_text('a', encoding='utf-8')
    git(d, 'add', '-A')
    git(d,'commit', '-q', '-m', 'feat: base')
    git(d, 'remote', 'add', 'origin', str(o))
    git(d, 'push', '-q', 'origin', 'main')
    git(d, 'switch', '-q', '-c', branch)
    (d / 'b.txt').write_text('b', encoding='utf-8')
    return d, o


@pytest.mark.parametrize('branch', ['wip/py-port-crafty-x', 'wip/b/feat-x'])
@pytest.mark.real
def test_wip_snapshot_takes_wip_branches(kit_env, tmp_path, branch):
    d, o = _repo(tmp_path, branch)
    assert host.wip_snapshot(str(d), 'checkpoint worktree') != 'wip: not a work branch'
    assert git(o, 'for-each-ref', '--format=%(refname)', 'refs/heads/wip/').stdout.strip() == f'refs/heads/wip/{branch}'


@pytest.mark.real
def test_wip_snapshot_skips_the_main_line(kit_env, tmp_path):
    d, _ = _repo(tmp_path, 'f/x')
    git(d, 'switch', '-q', 'main')
    git(d, 'remote', 'set-head', 'origin', 'main')
    assert host.wip_snapshot(str(d)) == 'wip: not a work branch'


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


def _commit(d, msg, **files):
    for f, t in files.items():
        (d / f).write_text(t, encoding='utf-8')
    git(d, 'add', '-A')
    git(d,'commit', '-q', '-m', msg)
    return git(d, 'rev-parse', 'HEAD').stdout.strip()


def _wip_refs(o):
    return git(o, 'for-each-ref', '--format=%(refname)', 'refs/heads/wip/').stdout.strip()


@pytest.mark.real
def test_wip_snapshot_refuses_rewritten_history(kit_env, tmp_path):
    d, o = _repo(tmp_path, 'f/x')
    git(d, 'switch', '-q', 'main')
    old = _commit(d, 'feat: old tip', **{'c.txt': 'c'})
    git(d, 'push', '-q', 'origin', 'main')
    git(d, 'switch', '-q', 'f/x')
    git(d, 'rebase', '-q', 'main')
    _commit(d, 'feat: work', **{'w.txt': 'w'})
    git(d, 'switch', '-q', '--orphan', 'new')   # main rewritten: a new root with the same tree
    git(d, 'checkout', '-q', old, '--', '.')
    _commit(d, 'feat: rewritten')
    git(d, 'push', '-q', '-f', 'origin', 'new:main')
    git(d, 'fetch', '-q', 'origin')
    git(d, 'switch', '-q', 'f/x')
    out = host.wip_snapshot(str(d))
    assert 'shares no history with origin/main' in out and not _wip_refs(o)
    git(d, 'push', '-q', '-f', 'origin', f'{old}^:main')   # rewritten above the base: the old tip has a same-tree twin
    git(d, 'switch', '-q', '-C', 'new', f'{old}^')
    git(d, 'checkout', '-q', old, '--', '.')
    _commit(d, 'feat: rewritten')
    git(d, 'push', '-q', '-f', 'origin', 'new:main')
    git(d, 'fetch', '-q', 'origin')
    git(d, 'switch', '-q', 'f/x')
    want = f'git rebase --onto origin/main {old[:8]} f/x'
    assert want in host.wip_snapshot(str(d)) and not _wip_refs(o)   # the reflog's fork point
    git(d, 'reflog', 'expire', '--expire=now', '--all')
    (d / 'kitlib' / 'bossy').mkdir(parents=True)
    (d / 'kitlib' / 'bossy' / 'kitbag.py').write_text('', encoding='utf-8')   # the twin check is kit-only
    assert want in host.wip_snapshot(str(d)) and not _wip_refs(o)   # no reflog: the same-tree twin


@pytest.mark.real
def test_wip_snapshot_kit_revert_not_refused(kit_env, tmp_path):
    d, _ = _repo(tmp_path, 'kit/x')
    (d / 'kitlib' / 'bossy').mkdir(parents=True)
    _commit(d, 'feat: a', **{'kitlib/bossy/kitbag.py': ''})
    git(d, 'push', '-q', 'origin', 'kit/x:main')
    git(d, 'fetch', '-q', 'origin')
    _commit(d, 'feat: b', **{'c.txt': 'c'})
    git(d,'revert', '--no-edit', 'HEAD')   # back to main's tree: no twin
    assert host.wip_snapshot(str(d)).startswith('wip: pushed origin/wip/kit/x')


@pytest.mark.real
def test_wip_snapshot_kit_org_terms(kit_env, tmp_path, monkeypatch):
    from _kit import notes
    monkeypatch.setattr(notes, 'org_terms', lambda: ['acmecorp'])
    d, o = _repo(tmp_path, 'kit/x')
    (d / 'kitlib' / 'bossy').mkdir(parents=True)
    _commit(d, 'feat: generic', **{'kitlib/bossy/kitbag.py': 'print(1)'})
    assert host.wip_snapshot(str(d)).startswith('wip: pushed origin/wip/kit/x')
    _commit(d, 'feat: org', **{'c.txt': 'for AcmeCorp only'})
    out = host.wip_snapshot(str(d))
    assert out.startswith('wip: push refused: 1 org-term hit(s)') and 'acmecorp' not in out.lower()


@pytest.mark.real
def test_prepush_scans_commits_a_stale_remote_ref_holds(kit_env, tmp_path, monkeypatch):
    """push_revs lists commits a stale remote-tracking ref still holds; an update lists only commits past the remote sha;
    a delete-only push (wip/<branch> after LANDED) scans nothing, a delete of main is blocked."""
    import io, sys
    from _kit.notes import commit_org_terms
    from bossy.lib.kit_admin import prepush, push_revs
    for ref, rc in (('refs/heads/wip/kit/x', 0), ('refs/heads/main', 1)):
        monkeypatch.setattr(sys, 'stdin', io.StringIO(f"(delete) {'0' * 40} {ref} {'1' * 40}\n"))
        assert prepush('origin') == rc
    d, o = _repo(tmp_path, 'kit/x')
    head = _commit(d, 'feat: org', **{'c.txt': 'for AcmeCorp only'})
    git(d, 'push', '-q', 'origin', 'kit/x')
    git(o, 'branch', '-q', '-D', 'kit/x')   # gone upstream; the local origin/kit/x still holds it
    assert not git(d, 'rev-list', head, '--not', '--remotes').stdout.strip()
    revs = push_revs([{'lsha': head}], 'origin', root=str(d))
    assert revs == [head] and commit_org_terms(revs, ['acmecorp'], root=str(d))
    assert push_revs([{'lsha': head}], 'https://h/x', root=str(d)) == [head]   # a URL remote: origin/main
    new = _commit(d, 'feat: more', **{'e.txt': 'e'})
    assert push_revs([{'lsha': new, 'rsha': head}], 'origin', root=str(d)) == [new]   # an update: only past the remote's sha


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
