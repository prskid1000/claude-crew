"""phone and env leases use the full _kit.leases (a running workflow step keeps its lease live); envy/lib/db_engines.py
search timeouts learn; envy and phoney keep no copy of the _kit params / leases / gate helpers.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area phone-lease-live. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os
import os.path as osp

import pytest

from _kit import leases, paths


def _running_step(monkeypatch, label):
    monkeypatch.setattr(leases, 'LIVE_CACHE', {})
    os.makedirs(osp.dirname(paths.kit_path('live-steps')), exist_ok=True)
    with open(paths.kit_path('live-steps'), 'w', encoding='utf-8') as fh:
        json.dump({'labels': [label], 'running': [label]}, fh)


def test_phone_lease_of_a_running_step_is_live(kit_env, monkeypatch):
    """phone update_lease keeps a running step's lease live; otherwise the grace is param idle.graceMinutes and a release is recorded."""
    from _kit import params
    from phoney.lib import phone
    _running_step(monkeypatch, 'step:ph-agent@L1')
    lease = {'agent': 'ph-agent', 'lane': 'L1', 'session': '', 'holderPid': 0}
    assert phone.update_lease is leases.update_lease and phone.update_lease(dict(lease)) is True
    _running_step(monkeypatch, 'step:other@L2')
    monkeypatch.setenv('KIT_PARAM_IDLE_GRACEMINUTES', '2')
    l = {'agent': 'ph', 'lane': 'L9', 'session': '', 'holderPid': 0, 'seen': '2026-01-01T00:00:00Z'}
    assert phone.update_lease(l) is False and l['graceMin'] == 2.0 and l['released'] is True
    assert 'ph' in (params.read_params().get('released') or {})


def test_env_lease_of_a_running_step_survives_prune(kit_env, monkeypatch):
    """envy/lib/state.py prune: a quiet env lease past its grace stays while its agent's workflow step runs."""
    from envy.lib import state
    _running_step(monkeypatch, 'step:env-agent@L1')
    old = {'agent': 'env-agent', 'lane': 'L1', 'session': '', 'holderPid': 0, 'seen': '2026-01-01T00:00:00Z', 'graceMin': 1}
    st = {'leases': {'env-agent': dict(old)}, 'holds': {'env-agent': dict(old)}, 'notices': {}, 'requests': []}
    state.prune(st, 'shop')
    assert 'env-agent' in st['leases'] and 'env-agent' in st['holds']
    _running_step(monkeypatch, 'step:other@L2')
    st = {'leases': {'env-agent': dict(old)}, 'holds': {'env-agent': dict(old)}, 'notices': {}, 'requests': []}
    state.prune(st, 'shop')
    assert st['leases'] == {} and st['holds'] == {}


@pytest.mark.parametrize('key, fn', [('localEnv.db.httpReadSec', '_search_sizes'), ('localEnv.db.httpDeleteSec', '_search_revert')])
def test_db_search_timeouts_learn(kit_env, monkeypatch, key, fn):
    """_search_sizes and _search_revert record their elapsed time in params, and a failed call is recorded too."""
    from envy.lib import db_engines, db_presets
    seen = []
    monkeypatch.setattr(db_engines.params, 'add_elapsed', lambda k, sec, failed=False, context='': seen.append((k, failed)))
    monkeypatch.setattr(db_engines, '_search_base', lambda e: 'http://127.0.0.1:1')
    monkeypatch.setattr(db_presets, 'db_snap_rest', lambda *a, **k: {'snapshots': [{'indices': []}]})

    def http(method, url, *a, **k):
        if method == 'DELETE' and fail:
            raise OSError('refused')
        return 200, [{'index': 'orders'}]
    monkeypatch.setattr(db_engines, '_http', http)
    a = {'e': 'shop', 'pos': 'm1:1', 'scopes': ['orders']}
    for fail in (False, True):
        if fn == '_search_revert' and fail:
            with pytest.raises(OSError):
                db_engines._search_revert(a)
        else:
            getattr(db_engines, fn)(a)
    assert (key, False) in seen and (fn == '_search_sizes' or (key, True) in seen)


def test_envy_reads_shared_params(kit_env, monkeypatch):
    """procs start_min / get_keep_free_from resolve through _kit.params (KIT_PARAM_<KEY> first)."""
    from envy.lib import procs
    monkeypatch.setenv('KIT_PARAM_LOCALENV_STARTMINUTES', '7')
    monkeypatch.setenv('KIT_PARAM_LOCALENV_KEEPFREEFLOORGB', '20')
    assert procs.start_min({}) == 7.0 and procs.start_min({'startMinutes': 2}) == 2.0
    assert procs.get_keep_free_from([], 100.0)['gb'] == 20.0


def test_envy_stop_waits_for_exit(kit_env):
    """procs _wait_gone returns only after a killed process exited (a dying JVM still lists its port); gone, 0 and reused pids are not waited on."""
    import subprocess, sys, time
    import psutil
    from envy.lib import procs
    child, live = (subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']) for _ in range(2))
    held = procs._procs_of([child.pid, child.pid, 0, 999999999])
    assert len(held) == 1
    procs._stop_sys_process(child.pid)
    procs._wait_gone(held, sec=20)
    assert not psutil.pid_exists(child.pid) or psutil.Process(child.pid).status() == psutil.STATUS_ZOMBIE
    stale = procs._procs_of([live.pid])[0]
    stale.is_running = lambda: False   # stands in for a pid reused after the kill
    t0 = time.monotonic()
    procs._wait_gone([stale], sec=5)
    assert time.monotonic() - t0 < 1
    live.kill(), live.wait(timeout=5), child.wait(timeout=5)


def test_env_lease_touch_and_busy(kit_env):
    """state touch_lease stamps lastUse once per 30 s; shared_builds test_lease_busy reads the lease's at / lastTraffic."""
    from envy.lib import shared_builds, state
    state.update_state('shop', lambda x: x['leases'].update({'ag/1': {'agent': 'ag', 'at': '2026-01-01T00:00:00Z'}}))
    assert shared_builds.test_lease_busy('shop', 'ag/1') is False
    state.touch_lease('shop', 'ag/1')
    assert state.read_state('shop')['leases']['ag/1'].get('lastUse')
    state.update_state('shop', lambda x: x['leases']['ag/1'].update({'lastTraffic': paths.kit_stamp()}))
    assert shared_builds.test_lease_busy('shop', 'ag/1') is True


def test_lane_priority_reaches_the_lease(kit_env, monkeypatch):
    """shared_builds set_lane_priority writes params priority; test_lane_high reads it through _kit.gate.high_agents."""
    from envy.lib import daemon, shared_builds, state
    state.update_state('shop', lambda x: x['leases'].update({'hi-ag': {'agent': 'hi-ag', 'at': paths.kit_stamp()}}))
    assert shared_builds.test_lane_high('shop') is False
    shared_builds.set_lane_priority('high', ['hi-ag'], '')   # no memo reset: envy reads the priority fresh
    assert shared_builds.test_lane_high('shop') is True and shared_builds.test_lane_high('shop', train=True) is False
    assert daemon._ago(None) == float('inf') and 0 <= daemon._ago(paths.kit_stamp()) < 1
    assert all({'Name', 'WorkingSet'} <= set(p) for p in shared_builds._sys_procs()[:5])


def test_loop_chores_and_cleanup_roots(kit_env, monkeypatch, tmp_path):
    """procs db_chores returns the watchdog / pool lines (a str result is one line); teardown and sql -Fix refuse engines without
    binlog marks; a killed build fails a drop of a branch in the
    repo's layer list; cleanup matches a lane worktree under a root spelled with other slashes, an unknown lane stays an orphan."""
    import types
    from envy.lib import cleanup, db, db_presets, procs, shared_builds
    ev = []
    monkeypatch.setattr(db, 'db_svc_down', lambda e: False)
    monkeypatch.setattr(db, 'marks_on', lambda e: False)
    monkeypatch.setattr(db_presets, 'test_db_temp', lambda e: True)
    monkeypatch.setattr(db_presets, 'db_temp_watch', lambda e: 'killed db connection 7')
    monkeypatch.setattr(db_presets, 'run_db_pool', lambda e: 'db pool: 256 -> 2048 MB')
    monkeypatch.setattr(procs.config, 'event', lambda e, k, d: ev.append(k))
    assert procs.db_chores('shop', {}, {}) == ['killed db connection 7', 'db pool: 256 -> 2048 MB'] and ev == ['db-kill', 'db-pool']
    assert 'db_flashback.py=' in procs.get_loop_stamp()   # adapters restart the loop too
    from envy.lib import lane_standard, verbs
    mark = tmp_path / 'lane-ready.txt'
    mark.write_text('x')
    monkeypatch.setattr(lane_standard, 'get_baseline_block', lambda d, donor=False: 'a lease')
    with pytest.raises(RuntimeError, match='was used during the copy'):
        lane_standard.assert_init_donor('shop', {'name': 'db', 'init': {'donor': 'base'}}, copied=True, marker=str(mark))
    assert not mark.exists()
    monkeypatch.setattr(db, 'marks_on', lambda e: True)   # a snapshot engine: marks, no cascade guard
    monkeypatch.setattr(db_presets, 'test_db_marks', lambda e: False)
    with pytest.raises(RuntimeError, match='no cascade guard'):
        verbs._v_teardown({'e': 'shop'})
    monkeypatch.setattr(db_presets.config, 'get_env_cfg', lambda e: {'lane': 1, 'db': {'port': 3399, 'engine': 'sqlite'}})
    monkeypatch.setattr(db_presets.config, 'env_names', lambda: ['shop'])
    monkeypatch.setattr(db_presets.config, 'env_services', lambda e: [{'name': 'db', 'port': 3399}])
    monkeypatch.setattr(db, 'get_data_scopes', lambda e: ['app'])
    monkeypatch.setattr(db, 'new_mark', lambda *a: pytest.fail('marked before the engine check'))
    with pytest.raises(RuntimeError, match='mysql / mariadb only'):   # sql -Fix: ROW_COUNT() is MySQL's
        db_presets.db_sql_fix('shop', 'UPDATE app.t SET a = 1 WHERE id = 1', 'kitty')
    res = {}
    shared_builds.set_killed_build('killed', [], lambda l: False, [{'id': 'q1', 'kind': 'drop', 'branch': 'b1'}], {'r': [{'branch': 'b1'}]}, 'r', res)
    assert res['q1']['outcome'] == 'failed'
    root = tmp_path / 'x-wt'
    for n in ('lane-falcon-r', 'lane-kestrel-r'):
        (root / n).mkdir(parents=True)
    ec = types.SimpleNamespace(env_names=lambda: ['shop'], env_repos=lambda n: {'r': {'wt': str(root / 'lane-falcon-r')}}, env_services=lambda n: [], le=lambda: {})
    monkeypatch.setattr(cleanup, 'config', ec)
    monkeypatch.setattr(cleanup, 'kc', types.SimpleNamespace(conf=lambda: types.SimpleNamespace(worktree_roots=[f'{tmp_path.as_posix()}//x-wt/'], workspace=str(tmp_path))))
    assert [osp.basename(o['path']) for o in cleanup.get_env_orphans() if o['kind'] == 'worktree'] == ['lane-kestrel-r']


def test_add_tool_flags():
    """code _add_tool_flags: flags go after each mvn / gradle at a command start, never inside another word."""
    from envy.lib import code
    assert code._add_tool_flags('cd x && mvn package', '-o') == 'cd x && mvn -o package'
    assert code._add_tool_flags('"C:/m/bin/mvn.cmd" -q install; gradlew build', '-o') == '"C:/m/bin/mvn.cmd" -o -q install; gradlew -o build'
    assert code._add_tool_flags('echo mvnx', '-o') == 'echo mvnx'


def test_no_private_copies_of_kit_helpers(kit_env, monkeypatch):
    """lib/code.py, lib/procs.py, lib/daemon.py, lib/shared_builds.py, lib/state.py, lib/verbs.py, envy/lib/kitlib.py, phoney/lib/common.py;
    envy/lib/config.py, db_presets.py, tenant_models.py import the shared modules; db_presets _temp_max reads its param."""
    from envy.lib import code, config, daemon, db_presets, kitlib, procs, shared_builds, tenant_models, verbs
    from phoney.lib import common
    from _kit import params
    assert config.params is db_presets.params is params and tenant_models.leases is leases
    monkeypatch.setattr(db_presets, '_db', lambda e: {})
    monkeypatch.setenv('KIT_PARAM_LOCALENV_DB_TEMPMAXGB', '3')
    assert db_presets._temp_max('shop') == 3.0
    gone = {code: ['_param_elapsed'], daemon: ['_param_obs', '_gate_avail_gb'], procs: ['_param_obs', '_param_elapsed', '_gate_avail_gb'],
            shared_builds: ['_add_param_obs', '_gate_avail_gb', '_read_params', '_param_state', '_high_agents'], verbs: ['_lease_last', '_lease_last_text'],
            kitlib: ['param', 'param_spec', 'new_lease', 'kit_live', 'update_kit_lease', 'lease_log', 'agent_busy', 'read_json_files', 'ago_min'],
            common: ['new_lease', 'update_lease', 'lease_log', 'lease_last', 'use_gpu', 'sys_mem', 'free_gb', 'PhoneMutex']}
    assert {m.__name__: [n for n in ns if hasattr(m, n)] for m, ns in gone.items()} == {m.__name__: [] for m in gone}
