"""crafty wt_pool lane names (port of lib/wt_pool.py Get-KitLaneMap / Alias / Names, ConvertTo-KitLaneId / Text) on fixture settings;
the sweep's kept deploy-merge worktree and leftover cap, dependency-store matching.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area wt-pool-lane-names. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os
import os.path as osp

import pytest
from _kit import config
from crafty.lib import wt_lease as L, wt_pool as P, wt_sync as S
from helpers import git, set_json


def _cfg(monkeypatch, scheme, envs, defaults=None):
    vals = {'localEnv.laneIds': scheme, 'localEnv.envs': envs, 'localEnv.defaults': defaults}
    real = config.setting
    monkeypatch.setattr(config, 'setting', lambda k, d=None: vals[k] if k in vals else real(k, d))
    P._LANE_RX.clear()


@pytest.fixture
def nn(monkeypatch):
    _cfg(monkeypatch, 'nn', {'shop': {'lanes': {'max': 2}}, 'crm': {}})


def test_nn_map_alias_id(nn, monkeypatch):
    assert [r['id'] for r in P.lane_map()] == ['lane-01', 'lane-02', 'lane-11']
    _cfg(monkeypatch, 'nn', {'shop': {}, 'crm': {'extends': 'shop'}}, {'lanes': {'max': 2}})   # lanes.max as envy resolves it
    assert [r['id'] for r in P.lane_map()] == ['lane-01', 'lane-02', 'lane-11', 'lane-12']
    _cfg(monkeypatch, 'nn', {'shop': {'lanes': {'max': 0}}, 'crm': {}}, {'lanes': {'max': 3}})   # an own 0 wins over defaults, as in envy
    assert [r['id'] for r in P.lane_map()] == ['lane-01', 'lane-11', 'lane-12', 'lane-13']
    _cfg(monkeypatch, 'nn', {'shop': {'lanes': {'max': 10}}, 'crm': {}})
    with pytest.raises(ValueError, match='envs.shop.lanes.max is 10'):
        P.lane_map()
    _cfg(monkeypatch, 'nn', {'shop': {'lanes': {'max': 2}}, 'crm': {}})
    assert P.lane_names() == ['lane-01', 'lane-02', 'lane-11']
    al = P.lane_alias()
    assert al['shop2'] == 'lane-02' and al['shop-kestrel'] == 'lane-02' and al['crm'] == 'lane-11'
    assert P.lane_id('shop2 · api') == 'lane-02 · api'
    assert P.lane_id('lane shop') == 'lane lane-01'
    assert P.lane_id('other · api') == 'other · api'
    assert P.pool_label('env', 'lane-02') == 'shop·Kestrel'
    assert P.lane_branch('lane-02') == 'lane/02'
    assert P.from_lane_label('shop·Kestrel') == 'lane-02'


def test_nn_lane_text(nn):
    assert P.lane_text('shop2 · api down') == 'shop·Kestrel · api down'
    assert P.lane_text('lane-02 · api') == 'shop·Kestrel · api'
    assert P.lane_text('phone lane-02 · x') == 'phone lane-02 · x'
    assert P.lane_text('env shop is up') == 'env shop·Falcon is up'
    assert P.lane_text('shopping') == 'shopping'
    rows = next(iter(P._LANE_RX.values()))   # each row starts with the literal id, so re.sub can skip ahead on big pages
    assert rows and all(not rx.pattern.startswith('(?') for rx, _ in rows)


def test_lane_text_left_context(nn):
    assert P.lane_text('x.lane-02 · a | lane lane-01 ok | a-shop2 b | shop2') == 'x.lane-02 · a | lane shop·Falcon ok | a-shop2 b | shop·Kestrel'
    assert P.lane_text('<td>lane-02 &middot; api</td><td>phone lane-02 · x</td>') == '<td>shop·Kestrel &middot; api</td><td>phone lane-02 · x</td>'


def test_bird_and_plain(monkeypatch):
    _cfg(monkeypatch, 'bird', {'shop': {'lanes': {'max': 2}}})
    assert P.lane_names() == ['shop-falcon', 'shop-kestrel']
    assert P.lane_alias() == {'shop': 'shop-falcon', 'shop2': 'shop-kestrel'}
    assert P.lane_id('shop2 · db') == 'shop-kestrel · db'
    _cfg(monkeypatch, '', {'shop': {'lanes': {'max': 3}}})
    assert P.lane_names() == ['shop', 'shop2', 'shop3']
    assert P.lane_alias() == {} and P.lane_id('shop2') == 'shop2'
    assert P.lane_text('shop3 · api') == 'shop·Osprey · api'
    assert P.lane_branch('shop2') == 'lane/shop-kestrel'
    _cfg(monkeypatch, '', {'shop': {}, 'shop2': {'env': {}}}, {'lanes': {'max': 3}})   # a lane override is no base of its own
    assert P.lane_names() == ['shop', 'shop2', 'shop3']


def test_lane_alias_cache_follows_env_order(monkeypatch):
    """lane_alias is built once per config; env order sets the lane-<nn> ids, so a reorder is a new config."""
    _cfg(monkeypatch, 'nn', {'shop': {'lanes': {'max': 2}}, 'crm': {}})
    assert P.lane_alias()['crm'] == 'lane-11'
    _cfg(monkeypatch, 'nn', {'crm': {}, 'shop': {'lanes': {'max': 2}}})
    assert P.lane_alias()['crm'] == 'lane-01' and P.lane_alias()['shop2'] == 'lane-12'


def test_bird_names_follow_envy_lane_rule(monkeypatch):
    """As envy le(): lanes.max 3.0 counts 3 lanes; <base><k> beyond its base's max stays its own env."""
    _cfg(monkeypatch, 'bird', {'shop': {'lanes': {'max': '3.0'}}, 'desk': {}, 'desk2': {}})
    assert P.lane_names() == ['shop-falcon', 'shop-kestrel', 'shop-osprey', 'desk-falcon', 'desk2-falcon']


def test_ref_name_clash_parent_and_child():
    refs = ['refs/heads/fix/14z-x', 'refs/remotes/origin/f/a', 'refs/heads/main']
    assert P.ref_name_clash('fix', refs) == 'fix/14z-x'   # `fix` cannot sit beside `fix/...`
    assert P.ref_name_clash('f/a/b', refs) == 'f/a'
    assert P.ref_name_clash('fix/other', refs) == '' and P.ref_name_clash('feature', refs) == ''
    # wt lease: an off-standard name cut off from one existing branch leases that branch; a stub (no whole task tag), none or two -> ''
    assert P.ref_name_prefix('fix/14z-', refs) == 'fix/14z-x' and P.ref_name_prefix('f/', refs) == ''
    assert P.ref_name_prefix('f/CU-1', ['refs/heads/f/CU-14z-a']) == '' and P.ref_name_prefix('f/CU-14z-', ['refs/heads/f/CU-14z-a']) == 'f/CU-14z-a'
    assert P.ref_name_prefix('fix', refs) == '' and P.ref_name_prefix('f/a', refs) == '' and P.ref_name_prefix('', refs) == ''
    # the lease hint names a bare task id only: a slashless non-id name gets none
    from _kit import tracker
    import re
    rx = tracker.task_tag_rx()
    if rx:
        m = re.search(rx.replace('(?<id>', '(?P<id>'), 'hotfix-login')
        assert not P._is_task_id('hotfix-login') and not P._is_task_id('fix/a') and (not m or m.group(0) != 'hotfix-login')


@pytest.mark.real
def test_new_branch_clash_reads_a_real_repo(tmp_path):
    import subprocess
    r = str(tmp_path)
    for a in (['init', '-q', '-b', 'main'], ['commit', '-q', '--allow-empty', '-m', 'i'], ['branch', 'fix/14z-x']):
        git(r, *a)   # no origin: its ls-remote adds nothing
    assert P.new_branch_clash(r, 'fix') == 'fix/14z-x' and P.new_branch_clash(r, 'fix/other') == ''
    # branch_line: an existing branch's own line wins over the repo default (learny-11: an HM branch on main leased against rm/x)
    o = str(tmp_path / 'o')
    for a in (['clone', '-q', r, o], ['-C', o, 'checkout', '-q', '-b', 'rm/x'], ['-C', o, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'rm'],
              ['-C', o, 'push', '-q', 'origin', 'rm/x'], ['-C', o, 'checkout', '-q', '-b', 'fix/hm', 'origin/main'],
              ['-C', o, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'hm']):
        subprocess.run(['git', *a], check=True, capture_output=True)
    assert P.branch_line(o, 'fix/hm', ['main', 'rm/x']) == 'main' and P.branch_line(o, 'fix/new', ['main', 'rm/x']) == ''


@pytest.mark.real
def test_lease_dry_run_takes_nothing(monkeypatch, tmp_path, capsys):
    """wt lease -DryRun previews: no wait file, slot lease, task claim or branch."""
    import subprocess
    from types import SimpleNamespace
    r, kit = str(tmp_path / 'repo'), tmp_path / 'kit'
    for a in (['init', '-q', '-b', 'main', r], ['-C', r, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'i'],
              ['-C', r, 'remote', 'add', 'origin', r]):
        subprocess.run(['git', *a], check=True, capture_output=True)
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, *a, **kw: str(kit / name))
    monkeypatch.setattr(L, 'resolve_wt_repo', lambda x: x)
    monkeypatch.setattr(L, 'pool_size', lambda x: 2)
    monkeypatch.setattr(L, '_task_items', lambda: SimpleNamespace(naming_on=lambda: False))
    gate = []
    monkeypatch.setattr(L, '_prior_gate', lambda o, repo, what, claim_it=True: gate.append(claim_it))
    o = SimpleNamespace(agent='devy-x', repo=r, branch='f/x-y', dir='', task='', session='s1', target='main', paths=[], override='', root='',
                        wait_minutes=0, scope='', link_from='', dry_run=True)
    P.wt_lease(o)
    assert capsys.readouterr().out.startswith('dry run:  would lease f/x-y (new, from origin/main)') and gate == [False]
    assert not list(kit.rglob('*.json')) and not (kit / 'wt-slots' / 'wait').exists() and subprocess.run(['git', '-C', r, 'show-ref', '--verify', '--quiet', 'refs/heads/f/x-y']).returncode != 0
    wtd = str(tmp_path / 'linked')   # a placeholder -Branch falls back to the linked worktree's branch, a real one is kept
    subprocess.run(['git', '-C', r, 'worktree', 'add', '-q', '-b', 'f/linked', wtd], check=True, capture_output=True)
    o.dir, o.branch = wtd, 'Unknown'
    P.wt_lease(o)
    assert o.branch == 'f/linked'
    o.dir, o.branch = wtd, 'HEAD'
    P.wt_lease(o)
    assert o.branch == 'f/linked'
    o.branch = 'f/x-y'
    P.wt_lease(o)
    assert o.branch == 'f/x-y'


@pytest.mark.real
def test_lease_off_standard_branch_hint(monkeypatch, tmp_path):
    """A branch off the naming standard errors with the tracker's valid name; a tracker failure drops the hint, a coding error surfaces."""
    import subprocess
    from types import SimpleNamespace
    r, kit = str(tmp_path / 'repo'), tmp_path / 'kit'
    for a in (['init', '-q', '-b', 'main', r], ['-C', r, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'i'],
              ['-C', r, 'remote', 'add', 'origin', r]):
        subprocess.run(['git', *a], check=True, capture_output=True)
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, *a, **kw: str(kit / name))
    monkeypatch.setattr(L, 'resolve_wt_repo', lambda x: x)
    monkeypatch.setattr(L, 'pool_size', lambda x: 2)
    state = {'tb': lambda t: 'f/t1-slug'}
    ti = SimpleNamespace(naming_on=lambda: True, test_task_branch=lambda t, b: None, task_branch=lambda t: state['tb'](t),
                         _kb=lambda: SimpleNamespace(plugin=lambda n: SimpleNamespace(name_problem=lambda k, b: 'bad shape')))
    monkeypatch.setattr(L, '_task_items', lambda: ti)
    o = SimpleNamespace(agent='devy-x', repo=r, branch='Weird', dir='', task='T1', session='s1', target='main', paths=[], override='', root='',
                        wait_minutes=0, scope='', link_from='', dry_run=True)
    with pytest.raises(P.WtError, match='valid name: f/t1-slug'):
        P.wt_lease(o)
    state['tb'] = lambda t: (_ for _ in ()).throw(OSError('offline'))
    with pytest.raises(P.WtError) as e:
        P.wt_lease(o)
    assert 'valid name' not in str(e.value)
    state['tb'] = lambda t: (_ for _ in ()).throw(TypeError('bug'))
    with pytest.raises(TypeError):
        P.wt_lease(o)


@pytest.mark.real
def test_wt_list_takes_a_repo_name(monkeypatch, tmp_path, capsys):
    """wt list -Repo <name> resolves the name under reposRoot, as wt new does."""
    import subprocess
    from types import SimpleNamespace
    from crafty.lib import wt as W
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(tmp_path / 'repo-a')], check=True, capture_output=True)
    monkeypatch.setattr(P, '_conf', lambda: SimpleNamespace(repos_root=str(tmp_path)))
    monkeypatch.setattr(P.host, 'repo_conf', lambda *a, **k: None)
    W.wt('list', repo='repo-a')
    assert 'repo-a' in capsys.readouterr().out


@pytest.mark.real
def test_wt_root_is_excluded_once_unless_already_ignored(tmp_path):
    """add_wt_root: a root inside a repo gets one .git/info/exclude line; a root its .gitignore already ignores gets none."""
    import subprocess
    r = tmp_path / 'outer'
    subprocess.run(['git', 'init', '-q', str(r)], check=True, capture_output=True)
    (r / '.gitignore').write_text('/scratch/\n', encoding='utf-8')
    ex = r / '.git' / 'info' / 'exclude'
    before = ex.read_text(encoding='utf-8') if ex.exists() else ''
    P.add_wt_root(str(r / 'scratch' / 'wt-x'))
    assert (ex.read_text(encoding='utf-8') if ex.exists() else '') == before
    for _ in range(2):
        P.add_wt_root(str(r / 'pool-x'))
    assert ex.read_text(encoding='utf-8').splitlines().count('/pool-x/') == 1


def test_build_owner_skips_a_list_file_in_wt_slots(monkeypatch, tmp_path):
    """build_owner: a slot lease's agent owns its build; a JSON list there (legacy wt-slots/lanes.json) is skipped, never a crash."""
    (tmp_path / 'lanes.json').write_text('[{"lane": "rm", "repo": "x"}]', encoding='utf-8')
    (tmp_path / 'falcon-app.json').write_text('{"slot": "falcon", "agent": "devy-3", "path": "D:/wt/falcon-app"}', encoding='utf-8')
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, **kw: str(tmp_path))
    assert P.build_owner('falcon-app', 'app', 'D:\\wt\\falcon-app\\') == 'devy-3'
    assert P.build_owner('kitty-lint-2-app', 'app', 'D:/wt/other') == 'kitty-lint-2'


def test_release_by_shared_name_without_a_session_is_refused(monkeypatch, tmp_path):
    """wt release -Agent <id> with 2+ slots and no session refuses and asks for -Dir; nothing is freed."""
    import json
    from types import SimpleNamespace
    for n, repo in (('falcon-py.json', 'D:/r/svc-api'), ('heron-py.json', 'D:/r/svc-api')):
        (tmp_path / n).write_text(json.dumps({'slot': n[:-5], 'agent': 'devy-x', 'repo': repo, 'path': str(tmp_path / 'gone')}), encoding='utf-8')
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, **kw: str(tmp_path))
    monkeypatch.setattr(L, 'lease_session', lambda *a: '')
    for rp in ('', 'D:/r/svc-api'):
        with pytest.raises(P.WtError, match='-Dir'):
            P.wt_release(SimpleNamespace(agent='devy-x', dir='', repo=rp, session='', force=False, reason=''))
    assert len(list(tmp_path.glob('*.json'))) == 2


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


def test_dep_store_matches_the_lockfile(tmp_path):
    """The store whose lockfile (line ends ignored; else the most shared lines) or package.json deps match the worktree
    links first, named or not."""
    old, new, wt = (str(tmp_path / n) for n in ('_deps-web-rm', '_deps-web-rm-ng22', 'lane'))
    for d, lock in ((old, b'core@21\nrxjs@7\n'), (new, b'core@22\r\nrxjs@7\r\n'), (wt, b'core@22\nrxjs@7\n')):
        os.makedirs(d)
        (tmp_path / d / 'yarn.lock').write_bytes(lock)
    assert P.match_dep_store(wt, [old, new])[0] == [new, old]   # both named: the matching one first
    srcs, note = P.match_dep_store(wt, [old])   # the next upgrade's store, not named yet
    assert srcs == [new, old] and new in note
    assert P.match_dep_store(wt, [new, old]) == ([new, old], '')
    (tmp_path / wt / 'yarn.lock').write_bytes(b'core@22\nrxjs@7\nleft-pad@1\n')   # a branch one package off: the nearest
    srcs, note = P.match_dep_store(wt, [old, new])
    assert srcs == [new, old] and 'linked the nearest' in note and '2 of 3' in note
    (tmp_path / wt / 'yarn.lock').write_bytes(b'ng23 next\n')
    srcs, note = P.match_dep_store(wt, [old, new])
    assert srcs == [old, new] and note.startswith('no dependency store matches')
    for d, v in ((old, '21'), (new, '22'), (wt, '22')):   # no lockfile: package.json deps decide
        os.remove(osp.join(d, 'yarn.lock'))
        set_json(osp.join(d, 'package.json'), {'dependencies': {'@angular/core': v}, 'scripts': {'x': d}})
    assert P.match_dep_store(wt, [old, new])[0] == [new, old]
