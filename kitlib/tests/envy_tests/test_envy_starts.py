"""envy starts and releases: a start called off, the lane a release ends, a late git, a silent service in the smoke check, the build
before a dead switch-over. Usage: python -X utf8 kitlib/tests/kit_tests.py --area envy-starts. Exit codes: pytest's (0 pass, 1 a test failed)."""
import types

import pytest

from helpers import mem_state as _mem_state


def test_a_silent_service_is_smoke_tested(monkeypatch):
    from envy.lib import config, db, state
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: {'smoke': [{'name': 'api', 'service': 'api', 'url': 'http://x', 'timeoutSec': -1}]})
    for o, n, f in ((config, 'svc', lambda e, n: {'name': n}), (config, 'expand_placeholders', lambda t, *a: t), (config, 'event', lambda *a: None), (db.procs, 'healthy', lambda e, s: False),
                    (state, 'owned', lambda x, tag='': bool(x.get('pid'))), (db.kitlib, 'http', lambda *a, **k: (0, None))):
        monkeypatch.setattr(o, n, f)
    for row, bad in (({'status': 'up', 'pid': 1}, True), ({'status': 'down'}, False)):
        _mem_state(monkeypatch, state, {'services': {'api': row}})
        assert bool(db.test_smoke('shop')) == bad, row


@pytest.mark.parametrize('late', ['branch', 'merge', 'file', ''])
def test_a_late_git_answer_keeps_the_layer(monkeypatch, late):
    """sync_repo: a lookup or a merge without a clear answer stops the release (a roll back goes on); 'gone' needs origin's word, 'conflicts' a file."""
    from envy.lib import code
    ran = []

    def git(d, *a, timeout=0):
        ran.append(a[0])
        out = lambda c, o='', err='': types.SimpleNamespace(code=c, out=o, err=err, timed_out=False)
        if a[0] == 'cat-file':
            return out(0 if late in ('merge', 'file') else 1)
        if a[0] == 'ls-remote':
            return out(128 if late else 2)
        if 'merge' in a and '--no-ff' in a:
            return out(128, err="Unable to create 'x/index.lock': File exists" if late == 'merge' else 'untracked working tree files would be overwritten by merge: yarn.lock')
        return out(0)
    monkeypatch.setattr(code, '_git', git)
    monkeypatch.setattr(code, 'g', lambda *a: '')
    monkeypatch.setattr(code, 'get_merged_why', lambda *a, **k: '')
    monkeypatch.setattr(code, 'resolve_ref', lambda d, b: None)
    monkeypatch.setattr(code, 'no_hooks_dir', lambda: '')
    monkeypatch.setattr(code.config, 'env_services', lambda e: [])
    for n in ('ensure_worktree', 'stop_tree_holders', 'set_lane_sparse', 'sync_dep_links', 'sync_lane_shared', 'resolve_lane_keep_both'):
        monkeypatch.setattr(code.lane_standard, n, lambda *a, **k: None)
    monkeypatch.setattr(code.lane_standard, 'test_lane_worktree', lambda d: True)
    args = ('shop', {'name': 'web', 'wt': 'w', 'target': 'main'}, [{'branch': 'b1', 'sha': 's1'}])
    if late:   # a lane resync keeps every layer it could not merge
        with pytest.raises(RuntimeError, match='b1: .*no layer is left out'):
            code.sync_repo(*args, no_fetch=True, keep_running=True)
    if late == 'file':   # the branch's own fault: only that layer is left out
        assert 'yarn.lock' in code.sync_repo(*args)['dropped'][0]['why']
    elif late:
        ran.clear()
        with pytest.raises(RuntimeError, match='b1: .*no layer is left out'):
            code.sync_repo(*args)
        assert late == 'branch' or ran.count('-c') == 2   # a second try first
        assert 'gone' not in code.sync_repo(*args, no_fetch=True)['dropped'][0]['why']
    else:
        assert code.sync_repo(*args)['dropped'][0]['why'] == 'branch and commit gone'


def test_the_build_before_a_dead_switch_over_is_kept(monkeypatch):
    from envy.lib import daemon, state
    st = _mem_state(monkeypatch, state, {'services': {'api': {'status': 'up', 'release': 1, 'artifact': 'old'}}, 'leases': {}, 'holds': {}, 'release': {'n': 1, 'repos': {}}, 'requests': []})
    svcs = [{'name': 'api', 'repo': 'api', 'artifact': 'x'}]
    ns = types.SimpleNamespace
    for n, f in (('lane_standard', ns(restart_tree_stopped=lambda *a, **k: None, TREE_STOPPED=set())), ('phase', lambda *a: None), ('_tree_stopped', lambda: []),
                 ('config', ns(repo_of=lambda e, s: 'api', managed=lambda s: True, closure=lambda e, n: n, dependents=lambda e, n: [], env_services=lambda e: svcs, now=lambda: 'now',
                               event=lambda *a: None))):
        monkeypatch.setattr(daemon, n, f)
    monkeypatch.setattr(state, 'wait_leases', lambda *a: None)
    monkeypatch.setattr(state, 'write_layer_log', lambda *a: None)
    for _ in range(2):   # the second run finds the first one's build in the row
        c = ns(e='shop', ok=['api'], skipped_repos=[], svcs=svcs, no_switch=[], affected=[], own=[])
        daemon._train_switch_plan(c)
        assert (c.prev_svc['api']['release'], c.prev_svc['api']['artifact']) == (1, 'old')
        st['services']['api'].update(release=2, artifact='new')
    daemon.record_train({'repo_out': {'api': {'layers': []}}, 'artifacts': {}, 'new_n': 2, 'notes': [], 'mig_note': {}, 'results': {}, 'reqs': [], 'drop_why': {}})
    assert st['release']['n'] == 2 and st['prevSvc'] == {}


def test_a_waiting_start_nobody_needs_is_called_off(monkeypatch, tmp_path):
    from envy.lib import config, daemon, procs, shared_builds as sb, state
    st = _mem_state(monkeypatch, state, {'services': {'api': {'status': 'waiting', 'restarts': []}}, 'leases': {'a': {'services': ['api']}}, 'holds': {}})
    monkeypatch.setattr(config, 'closure', lambda e, n: n)
    monkeypatch.setattr(config, 'svc', lambda e, n: {'name': n})
    monkeypatch.setattr(procs, 'healthy', lambda e, s: False)
    monkeypatch.setattr(daemon, 'SAY_LOG', str(tmp_path / 'loop.log'), raising=False)
    for n, f in (('procs', types.SimpleNamespace(need_gb=lambda e, s: 1, keep_free_gb=lambda: 1, get_sys_cpu=lambda: 1)), ('start_cost_sec', lambda e, s: 1), ('_room_end', lambda o: None),
                 ('sys_mem', lambda: pytest.fail('asked for memory for a service nobody needs'))):
        monkeypatch.setattr(sb, n, f)

    def once(e, s, release, artifact, latest, needed):
        needed()   # leased: goes on
        st['leases'].clear()   # an envy down while it waits
        sb.wait_room(e, s, needed)
    monkeypatch.setattr(procs, 'start_svc_once', once)
    daemon._start_worker('shop', 'api', 1, '')
    assert st['services']['api']['status'] == 'down' and st['services']['api']['restarts'] == []
    monkeypatch.setattr(state, 'owned', lambda x, tag='': bool(x.get('pid')))

    def other(e, s, release, artifact, latest, needed):   # another start brought it up meanwhile
        st['services']['api'].update(status='up', pid=1)
        needed()
    monkeypatch.setattr(procs, 'start_svc_once', other)
    daemon._start_worker('shop', 'api', 1, '')
    assert st['services']['api']['status'] == 'up'
    st.update(leases={'a': {'services': ['api']}}, train={'phase': 'restore to m1: code', 'blockServices': ['api']})
    with pytest.raises(procs.NotNeeded, match='a restore runs'):
        daemon._still_needed('shop', 'api')


def test_release_finds_the_lane_of_the_lease(monkeypatch):
    from envy.lib import config, shared_builds as sb
    names, held = ['shop-falcon', 'shop-kestrel'], {'shop-falcon': {'ag/task': {}}, 'shop-kestrel': {'ag': {}}}
    monkeypatch.setattr(config, 'lane_names', lambda e: names)
    monkeypatch.setattr(sb, 'get_lane_load', lambda n: {'env': n, 'agents': ['ag'], 'leased': ['ag'], 'up': 1, 'train': False})
    monkeypatch.setattr(sb.state, 'read_state', lambda n: {'leases': held[n]})
    monkeypatch.setattr(sb.gate, 'high_agents', lambda fresh=False: [])
    assert sb.select_lane('shop-falcon', 'ag', 0, 'release', '') == 'shop-kestrel'
    assert sb.select_lane('shop-falcon', 'ag', 0, 'release', '', named=True) == 'shop-falcon'
