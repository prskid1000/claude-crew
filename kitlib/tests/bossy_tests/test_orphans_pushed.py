"""orphans (bossy/lib/orphans.py): a clean worktree pushed under another name is no orphan and its old record closes; work only in
its checkpoint copy origin/wip/<branch> is rescued to origin/<branch>, its record open (main 2026-12-04).
Usage: python -X utf8 -m pytest kitlib/tests/bossy_tests/test_orphans_pushed.py. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, os, subprocess, sys
import os.path as osp

SKILLS = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib')
sys.path.insert(0, SKILLS)
from bossy.lib import orphans  # noqa: E402


def _git(d, *a, env=None):
    return subprocess.run(['git', '-C', str(d), *a], capture_output=True, text=True, check=True, env={**os.environ, **(env or {})}).stdout.strip()


def test_pushed_elsewhere_and_checkpoint_copy(kit_env, tmp_path):
    org, kc = tmp_path / 'origin.git', tmp_path / 'kit'
    subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(org)], check=True)
    subprocess.run(['git', 'clone', '-q', str(org), str(kc)], check=True, capture_output=True)
    for k, v in (('user.name', 't'), ('user.email', 't@t')):
        _git(kc, 'config', k, v)
    _git(kc, 'commit', '-q', '--allow-empty', '-m', 'init')
    _git(kc, 'push', '-q', 'origin', 'main')
    _git(kc, 'remote', 'set-head', 'origin', 'main')
    old = {'GIT_COMMITTER_DATE': (datetime.datetime.now() - datetime.timedelta(hours=3)).isoformat()}
    pu, c2 = tmp_path / 'pushed-.claude', tmp_path / 'ck2-.claude'
    _git(kc, 'worktree', 'add', '-q', '-b', 'wip/pushed', str(pu), 'origin/main')
    _git(pu, 'commit', '-q', '--allow-empty', '-m', 'pu', env=old)
    _git(pu, 'push', '-q', 'origin', 'HEAD:refs/heads/wip/kit/pushed')   # pushed under another name
    _git(kc, 'worktree', 'add', '-q', '-b', 'kit/ck2', str(c2), 'origin/main')
    _git(c2, 'commit', '-q', '--allow-empty', '-m', 'c2', env=old)
    _git(c2, 'push', '-q', 'origin', 'HEAD:refs/heads/wip/kit/ck2')   # only its checkpoint copy
    _git(kc, 'fetch', '-q', 'origin')
    orphans.orphan_work(auto_fix=True, kit=str(kc), board=[], grace_min=10, rescue_min=10)
    rf = osp.join(orphans.paths.kit_path('orphans'), 'pushed-.claude.json')
    assert not osp.exists(rf) and not _git(org, 'branch', '--list', 'wip/pushed')
    orphans.save({'name': 'pushed-.claude', 'kind': 'kit worktree', 'path': str(pu), 'branch': 'wip/pushed', 'files': [], 'idleMin': 200,
                  'done': '1 unpushed commit(s)', 'rescued': True, 'patch': '', 'relaunch': ''})
    recs = orphans.orphan_records(str(kc))
    assert not [r for r in recs if r['branch'] == 'wip/pushed'] and not osp.exists(rf)   # its old record closes
    assert [r['rescued'] for r in recs if r['branch'] == 'kit/ck2'] == [True]
    assert _git(org, 'log', '-1', '--format=%s', 'kit/ck2') == 'c2'


def test_closed_run_rows_release_their_agents(kit_env, tmp_path, monkeypatch):
    """launch -Done: a closed run's board rows are left, then release_agent(agents, reason) frees their leases (it took agent=: a crash)."""
    from bossy.lib import outcomes
    lf = tmp_path / 'launch.json'
    lf.write_text('{"run": "r1"}', encoding='utf-8')
    row = {'_file': str(tmp_path / 'row.json'), 'agent': 'devy-1', 'run': 'r1', 'type': 'devy', 'status': 'working', 'beat': '2026-01-01T00:00:00Z'}
    monkeypatch.setattr(outcomes, '_json_files', lambda kind: [row] if kind == 'board' else [])
    monkeypatch.setattr(outcomes, '_opt', lambda ref: None)
    monkeypatch.setattr(outcomes.util, 'update_entry', lambda f, fn: fn(dict(row)))
    got = []
    monkeypatch.setattr(outcomes.util, 'need', lambda ref: lambda agents, reason='', session='': got.append((ref, agents, reason)) or ['released'])
    out = outcomes.close_run_rows([str(lf)])
    assert got == [('bossy.lib.supervise_resources:release_agent', ['devy-1'], 'run closed (launch -Done)')] and out[-1] == 'released'
