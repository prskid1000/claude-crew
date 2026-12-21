"""supervise _owner_of: the MR is looked up under gitHostGroup; an agent's relative worktree resolves under worktreeRoots.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-owner-of. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, time
from types import SimpleNamespace

import pytest


def _boom(*a, **k):
    raise RuntimeError('host down')


@pytest.mark.parametrize('case, want', [('relative', 'devy-1'), ('absolute', 'devy-1'), ('host error', None), ('no branch', None),
                                        ('stale beat', None), ('branch differs', None)])
def test_owner_of_branches(kit_conf, tmp_path, monkeypatch, case, want):
    from _kit import host, proc
    from bossy.lib import supervise
    root = tmp_path / 'wts'
    (root / 'feat').mkdir(parents=True)
    kit_conf({'gitHostGroup': 'grp', 'worktreeRoots': [str(root)]})
    asked = []
    src = None if case == 'no branch' else 'f/x'
    monkeypatch.setattr(host, 'invoke', _boom if case == 'host error' else lambda verb, a=None, no_memo=False: asked.append(a['repo']) or {'source_branch': src})
    monkeypatch.setattr(proc, 'run_exe', lambda exe, args, timeout=0: SimpleNamespace(out=('f/y' if case == 'branch differs' else 'f/x') + '\n', code=0))
    beat = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=45 if case == 'stale beat' else 0)).isoformat()
    wt = str(root / 'feat') if case == 'absolute' else 'feat'
    sw = SimpleNamespace(now=time.time(), entries=[{'agent': 'devy-1', 'status': 'working', 'beat': beat, 'worktrees': [wt]}])
    assert supervise._owner_of(sw, 'shop', 7) == want
    assert asked == ([] if case == 'host error' else ['grp/shop'])
