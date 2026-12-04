"""supervise _owner_of (bossy/lib/supervise.py): the MR is looked up under gitHostGroup, and an agent's relative worktree resolves under
worktreeRoots (both read conf attrs that did not exist, main 2026-12-05).
Usage: python -X utf8 -m pytest kitlib/tests/supervise/test_owner_of.py. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, sys, time
import os.path as osp
from types import SimpleNamespace

SKILLS = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib')
sys.path.insert(0, SKILLS)


def test_group_prefix_and_relative_worktree(kit_conf, tmp_path, monkeypatch):
    from _kit import host, proc
    from bossy.lib import supervise
    root = tmp_path / 'wts'
    (root / 'feat').mkdir(parents=True)
    kit_conf({'gitHostGroup': 'grp', 'worktreeRoots': [str(root)]})
    asked = []
    monkeypatch.setattr(host, 'invoke', lambda verb, a=None, no_memo=False: asked.append(a['repo']) or {'source_branch': 'f/x'})
    monkeypatch.setattr(proc, 'run_exe', lambda exe, args, timeout=0: SimpleNamespace(out='f/x\n', code=0))
    beat = datetime.datetime.now(datetime.timezone.utc).isoformat()
    sw = SimpleNamespace(now=time.time(), entries=[{'agent': 'devy-1', 'status': 'working', 'beat': beat, 'worktrees': ['feat']}])
    assert supervise._owner_of(sw, 'shop', 7) == 'devy-1' and asked == ['grp/shop']
