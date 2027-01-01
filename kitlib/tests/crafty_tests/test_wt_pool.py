"""wt_pool (kitlib/crafty/lib/wt_pool.py): lane names, map, alias, id and text on fixture settings; wt list by repo name, the
wt root exclude, build owners, dependency-store matching. Lease cases: test_wt_lease.py; sweep and pool size: test_wt_sync.py.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area wt-pool. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os
import os.path as osp

import pytest
from _kit import config
from crafty.lib import wt_pool as P
from helpers import set_json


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


@pytest.mark.real
def test_a_lease_refreshes_its_own_link_farm(monkeypatch, tmp_path):
    """add_dep_links: a worktree's farm of this source gets the packages installed since; a farm of another source stays."""
    import subprocess
    from _kit import os_
    src, wt = tmp_path / 'src', tmp_path / 'wt'
    for d in (src / 'pkgs' / 'own', src / 'node_modules' / 'lib', wt / 'pkgs' / 'own'):
        d.mkdir(parents=True)
    os_.dir_link(str(src / 'node_modules' / 'own'), str(src / 'pkgs' / 'own'))
    for d in (src, wt):
        (d / 'package.json').write_text('{}', encoding='utf-8')
    subprocess.run(['git', 'init', '-q', str(wt)], check=True, capture_output=True)
    subprocess.run(['git', '-C', str(wt), 'add', 'package.json'], check=True, capture_output=True)
    monkeypatch.setattr(P, 'dep_link_defaults', lambda: [{'markers': ['package.json'], 'dir': 'node_modules'}])
    nm = wt / 'node_modules'
    link = lambda: P.add_dep_links(str(wt), [str(src)], '')
    assert link() == [str(nm)] and link() == []
    (src / 'node_modules' / 'late').mkdir()
    assert link() == [str(nm)] and (nm / 'late').is_dir() and link() == []
    os_.remove_dir_link(str(src / 'node_modules' / 'own'))   # the source mid-install, no workspace link: the farm and a tool's cache in it stay
    (nm / '.cache').mkdir()
    assert link() == [] and (nm / '.cache').is_dir() and (nm / 'lib').exists()
    os_.dir_link(str(src / 'node_modules' / 'own'), str(src / 'pkgs' / 'own'))
    (nm / '.kit-farm.json').write_text(f"{tmp_path / 'other'}|{wt}\n", encoding='utf-8')
    (src / 'node_modules' / 'later').mkdir()
    assert link() == [] and not (nm / 'later').exists()


def test_wt_push_refuses_a_merged_branch(monkeypatch, tmp_path, capsys):
    """wt push: a branch whose MR is merged stops before git push; an unread MR state only warns."""
    from types import SimpleNamespace
    from _kit import stops
    from _kit.proc import ExeResult
    from crafty.lib import wt as W
    pushed, ok = [], ExeResult(0, 'f', '')
    for k, v in {'resolve_wt': lambda d: str(tmp_path), 'meta': lambda *a: ['main'], 'git': lambda *a, **k: ok, 'g': lambda *a, **k: '', 'behind': lambda *a: 0}.items():
        monkeypatch.setattr(W, k, v)
    monkeypatch.setattr(W.P, 'assert_slot_own', lambda *a: None)
    monkeypatch.setattr(stops, 'push', lambda *a, **k: pushed.append(a) or ExeResult(1, '', 'no remote'))
    monkeypatch.setattr(W.host, 'merged_branch_push', lambda d, b: (f'{b} is merged', ''))
    with pytest.raises(SystemExit):
        W._push(SimpleNamespace(dir='x', agent=''))
    assert not pushed and 'wt push refused: f is merged' in capsys.readouterr().err
    monkeypatch.setattr(W.host, 'merged_branch_push', lambda d, b: ('', 'not checked'))
    assert W._push(SimpleNamespace(dir='x', agent='')) == 1 and pushed and 'WARNING: not checked' in capsys.readouterr().err


@pytest.mark.real
def test_wt_list_takes_a_repo_name(monkeypatch, tmp_path, capsys):
    """wt list -Repo <name> resolves the name under reposRoot, as wt new does; an unknown bare name (even a cwd folder) fails
    at once naming the configured repos."""
    import subprocess
    from types import SimpleNamespace
    from crafty.lib import wt as W
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(tmp_path / 'repo-a')], check=True, capture_output=True)
    monkeypatch.setattr(P, '_conf', lambda: SimpleNamespace(repos_root=str(tmp_path / 'root')))
    monkeypatch.setattr(P, '_repos', lambda: [{'name': 'shop-api'}, {'name': 'shop-web'}])
    monkeypatch.setattr(P.host, 'repo_conf', lambda *a, **k: None)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(P.WtError, match=r'no repo repo-a: not a configured repo \(shop-api, shop-web\)'):
        P.resolve_wt_repo('repo-a')
    assert P.resolve_wt_repo('./repo-a') == str(tmp_path / 'repo-a')
    monkeypatch.setattr(P, '_conf', lambda: SimpleNamespace(repos_root=str(tmp_path)))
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
    (tmp_path / 'falcon-app.json').write_text('{"slot": "falcon", "agent": "devy-3", "path": "D:/wt/falcon-app", "repo": "D:/c/app"}', encoding='utf-8')
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, **kw: str(tmp_path))
    assert P.build_owner('falcon-app', 'app', 'D:\\wt\\falcon-app\\') == 'devy-3'
    assert P.build_owner('kitty-lint-2-app', 'app', 'D:/wt/other') == 'kitty-lint-2'
    assert P.build_owner('falcon-web', 'web', 'D:/wt/falcon-web') == 'devy-3'   # the slot's other repo
    assert P.build_owner('falcon-2-web', 'web', 'D:/wt/falcon-2-web') == 'falcon-2'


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
    nm = osp.join(new, 'node_modules')   # stale install: any DEP_LOCKS file (bun.lock too) newer than the install warns
    os.makedirs(nm)
    os.utime(osp.join(new, 'package.json'), (1, 1))
    os.utime(nm, (1, 1))
    (tmp_path / new / 'bun.lock').write_text('{}')
    assert 'before bun.lock changed' in P.stale_deps_note(nm)


def test_held_test_matches_any_slash_form(monkeypatch, tmp_path):
    """wt_held_test and held_by share path_key: a path matches a command line in either slash form or case."""
    from crafty.lib import wt_sync as S
    cmd = str(tmp_path / 'Lane').replace('\\', '/').upper()
    monkeypatch.setattr(P, 'live_claims', lambda rows=None: [(str(tmp_path / 'claimed'), {})])
    monkeypatch.setattr(P.os_, 'sys_procs', lambda: [{'Id': 7, 'Name': 'git', 'CommandLine': f'git push {cmd}'}])
    held = P.wt_held_test()
    assert (held(str(tmp_path / 'lane')), held(str(tmp_path / 'claimed') + os.sep), held(str(tmp_path / 'x'))) == ('a running process', 'a board agent', '')
    monkeypatch.setattr('_kit.os_.sys_procs', lambda: [{'Id': 7, 'Name': 'git', 'CommandLine': f'git push {cmd}'}])
    assert S.held_by(str(tmp_path / 'lane')) == 'git pid 7'


def test_quiet_agent_of_a_running_session_holds_its_worktree(monkeypatch, tmp_path):
    """wt_held_test: a row a sweep guessed crashed, one audit recover closed, or one past board.rowHours holds while its session process runs, an open one of unknown process too; a row that left, finished or was taken over does not."""
    from _kit.proc import pid_start
    me = {'holderPid': os.getpid(), 'holderStart': pid_start(os.getpid()), 'beat': '2026-01-01T00:00:00Z'}
    rows = {'crashed': {**me, 'status': 'left', 'crashed': 'x'}, 'old': {**me, 'status': 'working'}, 'left': {**me, 'status': 'left'},
            'done': {**me, 'status': 'left', 'crashed': 'x', 'finished': 'x'}, 'taken': {**me, 'status': 'left', 'crashed': 'x', 'takenOverBy': 'y'},
            'dead': {**me, 'status': 'working', 'holderStart': '2026-01-01T00:00:00.0000000Z'},
            'leftBy': {**me, 'status': 'left', 'leftBy': 'audit recover'}, 'nopid': {'status': 'working', 'beat': me['beat']}, 'nopidleft': {'status': 'left', 'leftBy': 'x'}}
    monkeypatch.setattr(P.status, 'read_json_files', lambda d: [{**r, 'worktrees': [str(tmp_path / k)]} for k, r in rows.items()])
    monkeypatch.setattr(P.os_, 'sys_procs', lambda: [])
    held = P.wt_held_test()
    assert [k for k in rows if held(str(tmp_path / k))] == ['crashed', 'old', 'leftBy', 'nopid']


def test_work_the_crash_ask_keeps_holds_its_worktree(monkeypatch, tmp_path):
    """wt_held_test: the row of a cut agent he was asked about holds its tree though its session is gone; another dead row does not."""
    from bossy.lib import crash
    rows = [{'status': 'left', 'crashed': 'x', 'holderPid': 1, 'holderStart': '2026-01-01T00:00:00.0000000Z', 'file': str(tmp_path / f'{k}.json'), 'worktrees': [str(tmp_path / k)]} for k in ('asked', 'other')]
    monkeypatch.setattr(P.status, 'read_json_files', lambda d: rows)
    monkeypatch.setattr(crash, 'kept', lambda: {osp.normcase(rows[0]['file'])})
    monkeypatch.setattr(P.os_, 'sys_procs', lambda: [])
    held = P.wt_held_test()
    assert (held(str(tmp_path / 'asked')), held(str(tmp_path / 'other'))) == ('work the crash ask keeps', '')


@pytest.mark.real
def test_a_slot_drops_the_link_of_another_dependency_store(tmp_path):
    """set_wt_deps: a node_modules link an earlier lease left on another _deps store, not in claude-links, is linked anew;
    that store keeps its packages."""
    import subprocess
    from _kit.os_ import _link_target, dir_link
    from crafty.lib import wt as W
    main, other, lane = (tmp_path / n for n in ('_deps-web-main', '_deps-web-ng22', 'lane'))
    for d, lock in ((main, 'core@21\n'), (other, 'core@22\n'), (lane, 'core@21\n')):
        (d / 'ui').mkdir(parents=True)
        (d / 'ui' / 'package.json').write_text('{}', encoding='utf-8')
        (d / 'ui' / 'yarn.lock').write_text(lock, encoding='utf-8')
    for d in (main, other):
        (d / 'ui' / 'node_modules' / d.name).mkdir(parents=True)
    for a in (['init', '-q'], ['add', 'ui']):
        subprocess.run(['git', '-C', str(lane), *a], check=True, capture_output=True)
    nm = str(lane / 'ui' / 'node_modules')
    dir_link(nm, str(other / 'ui' / 'node_modules'))
    out = W.set_wt_deps(str(lane), str(lane), 'main', [str(main)])
    assert osp.samefile(_link_target(nm), main / 'ui' / 'node_modules') and any('another store' in x for x in out)
    assert (other / 'ui' / 'node_modules' / other.name).is_dir()
    assert not any('another store' in x for x in W.set_wt_deps(str(lane), str(lane), 'main', [str(main)]))   # its own store's link stays
    os.remove(nm) if os.name != 'nt' else os.rmdir(nm)
    os.makedirs(nm)   # a farm of the other store
    set_text = lambda: open(osp.join(nm, '.kit-farm.json'), 'w', encoding='utf-8').write(f'{other / "ui" / "node_modules"}|{lane}')
    set_text()
    os.makedirs(osp.join(nm, '.cache'))   # a real folder: nothing deleted, a warning, the lease goes on
    out = W.set_wt_deps(str(lane), str(lane), 'main', [str(main)])
    assert any('still on another store' in x for x in out) and osp.isdir(osp.join(nm, '.cache'))
    os.rmdir(osp.join(nm, '.cache'))
    set_text()
    W.set_wt_deps(str(lane), str(lane), 'main', [str(main)])
    assert osp.samefile(_link_target(nm), main / 'ui' / 'node_modules')
    W.set_wt_deps(str(lane), str(lane), 'main', [str(main), str(other)])   # both on record: the next lease changes no source
    os.remove(nm) if os.name != 'nt' else os.rmdir(nm)
    dir_link(nm, str(other / 'ui' / 'node_modules'))   # two named stores: the first with the package wins
    W.set_wt_deps(str(lane), str(lane), 'main', [str(main), str(other)])
    assert osp.samefile(_link_target(nm), main / 'ui' / 'node_modules')


def test_a_lane_backup_tags_its_commits_or_the_branch_stays(monkeypatch):
    """N494: commits on no remote get the tag backup/<branch>-<sha> at the branch; a failed tag is an error, which keeps the branch."""
    from types import SimpleNamespace
    from crafty.lib import wt_pool as P
    calls, tag_code = [], [0]

    def git(repo, *a, **k):
        calls.append(a)
        if a[0] == 'rev-list':
            return SimpleNamespace(code=0, out='2\n', err='')
        if a[0] == 'rev-parse':
            return SimpleNamespace(code=1 if '--verify' in a else 0, out='abcd1234\n', err='')
        return SimpleNamespace(code=tag_code[0], out='', err='no')
    monkeypatch.setattr(P, 'git', git)
    assert P.save_branch_backup('r', 'lane/x') == {'n': 2, 'tag': 'backup/lane-x-abcd1234', 'err': ''}
    assert ('tag', 'backup/lane-x-abcd1234', 'refs/heads/lane/x') in calls
    tag_code[0] = 1
    assert P.save_branch_backup('r', 'lane/x')['err']


def test_a_sync_never_deletes_a_file_the_target_still_has(monkeypatch):
    """N233: a failed checkout of the target's side removes nothing while the target has a version (stage 2)."""
    from types import SimpleNamespace
    from crafty.lib import wt_pool as P
    calls, stages = [], ['100644 aaa 2\tg.txt\n100644 bbb 3\tg.txt\n']

    def git(d, *a, **k):
        calls.append(a)
        bad = 'checkout' in a
        return SimpleNamespace(code=1 if bad else 0, out=stages[0] if 'ls-files' in a else 'g.txt' if 'diff' in a else '', err='locked' if bad else '')
    monkeypatch.setattr(P, 'git', git)
    monkeypatch.setattr(P.host, 'repo_conf', lambda *a: [{'path': 'g.txt'}])
    monkeypatch.setattr(P, '_origin_name', lambda d: 'r')
    monkeypatch.setattr(P, 'git_dir', lambda d: 'gd')
    monkeypatch.setattr(P, 'rebase_stopped', lambda gd: True)
    assert "could not take the target's g.txt" in P.sync_generated('d', 'main', 'h')
    assert not any(a[0] == 'rm' for a in calls)
