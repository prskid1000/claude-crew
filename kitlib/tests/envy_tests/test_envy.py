"""envy (essential): leases and prune, procs (params, stop wait, loop chores), daemon restore order, verbs seed / down / restart,
db search timeouts, sql -Fix and teardown refusals, tenant plan / clone / drop and restore.after orphans, cleanup roots, mask salt;
config merge and lane ports, log tails, cleanup's read-only SQL check.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area envy. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib
import json
import os.path as osp
import re
import types

import pytest

from _kit import cli, paths
from helpers import _repo, git
from helpers import running_step as _running_step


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
    monkeypatch.setattr(db_engines.kitlib, 'http', http)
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


def test_lane_cfg_shifts_ports_and_merges_overrides(kit_env):
    """merge_cfg: dicts deep, named lists by name ([] clears), scalars win; a lane: ports + (k-1) * portStep (an external service
    it does not start keeps its port), {lane} / {bird} / {port:x} and old ports in text follow, lane 1's init is inherited."""
    from envy.lib import config
    assert config.merge_cfg({'a': {'x': 1, 'y': 2}, 's': [{'name': 'web', 'p': 1}, {'name': 'db', 'p': 2}]},
                            {'a': {'y': 3}, 's': [{'name': 'db', 'p': 9}, {'name': 'q'}]}) == {'a': {'x': 1, 'y': 3}, 's': [{'name': 'web', 'p': 1}, {'name': 'db', 'p': 9}, {'name': 'q'}]}
    assert config.merge_cfg({'s': [{'name': 'web'}]}, {'s': []}) == {'s': []} and config.merge_cfg(None, 1) == 1 and config.merge_cfg(1, None) == 1
    base = {'lanes': {'portStep': 10}, 'db': {'port': 3306},
            'services': [{'name': 'api', 'port': 8080, 'url': 'http://localhost:8080/{lane}', 'init': {'cmd': 'seed'}},
                         {'name': 'mysql', 'port': 3306, 'debugPort': 5005}, {'name': 'mail', 'port': 25, 'external': True},
                         {'name': 'web', 'port': 3000, 'env': 'API=http://localhost:{port:api} BIRD={bird}'}]}
    c = config.get_lane_cfg(base, 'shop', 3, {'services': [{'name': 'web', 'port': 4000}]})
    s = {x['name']: x for x in c['services']}
    assert (s['api']['port'], s['mysql']['port'], s['mysql']['debugPort'], s['mail']['port'], s['web']['port']) == (8100, 3326, 5025, 25, 4000)
    assert s['api']['url'] == 'http://localhost:8100/3' and s['web']['env'] == f'API=http://localhost:8100 BIRD={config.kitlib.bird_name(3).lower()}'
    assert s['api']['init']['inherited'] and c['db']['port'] == 3326 and (c['group'], c['lane']) == ('shop', 3)
    one = config.get_lane_cfg(base, 'shop', 1, None)
    assert one['services'][0]['port'] == 8080 and one['services'][0]['url'] == 'http://localhost:8080/' and 'inherited' not in one['services'][0]['init']


def test_read_log_tail_keeps_the_last_lines_and_entries_since(kit_env, tmp_path):
    """tail: the last n lines (grep filters); since: entries newer than the cut, an untimed continuation line rides with its entry."""
    import datetime
    from envy.lib import procs
    now = datetime.datetime.now().astimezone()
    at = lambda m: (now - datetime.timedelta(minutes=m)).isoformat(timespec='seconds')   # noqa: E731
    f = tmp_path / 'svc.log'
    f.write_text(f'{at(90)} INFO old\n  at old.Frame\n{at(20)} ERROR boom\n  at new.Frame\n{at(5)} INFO ok\n', encoding='utf-8')
    assert procs.read_log_tail(str(f), 2) == ['  at new.Frame', f'{at(5)} INFO ok']
    assert procs.read_log_tail(str(f), 5, grep='error') == [f'{at(20)} ERROR boom']
    assert procs.read_log_tail(str(f), 50, since_min=30) == [f'{at(20)} ERROR boom', '  at new.Frame', f'{at(5)} INFO ok']


@pytest.mark.parametrize('q, ok', [('SELECT * FROM t', True), ('  show tables', True), ('with x as (select 1) select * from x', True),
                                   ('db.orders.find({})', True), ('explain select 1', True), ('DELETE FROM t', False),
                                   ('select 1; drop table t', False), ('select * into out_t from t', False), ('select `a` from t', False),
                                   ('db.orders.deleteMany({})', False), ('update t set a=1', False), ('select 1;', True),
                                   ('describe t', True), ('select 1 into outfile x', False), ('kill 5', False), ("select replace(a, 'x', 'y') from t", True), ('replace t values (1)', False),
                                   ("select '/*+' a, 1 into outfile '/f' lines terminated by '*/'", False),
                                   ('with -- /*+\n x as (delete from t returning *) select 1 -- */', False)])
def test_db_read_only_sql_allows_reads_only(q, ok):
    """One check for the sql verb and the mysql retry: a read (select / show / describe / explain / with / a Mongo find) with no
    write word or second statement; a typed query also no quote, a kit-built one (quotes=True) keeps its backtick ids."""
    from envy.lib import db
    assert db.read_only_sql(q) is ok
    assert db.read_only_sql(q.replace('`a`', '`a b`'), quotes=True) is (ok or '`' in q)


@pytest.mark.real
def test_envy_stop_waits_for_exit(kit_env):
    """procs _wait_gone returns only after a killed process exited (a dying JVM still lists its port); gone, 0 and reused pids are not waited on."""
    import subprocess, sys, time
    import psutil
    from envy.lib import procs
    child, live = (subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']) for _ in range(2))
    held = procs._procs_of([child.pid, child.pid, 0, 999999999])
    assert len(held) == 1
    procs.os_.stop_process(child.pid)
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


def test_loop_chores_and_cleanup_roots(kit_env, monkeypatch, tmp_path):
    """procs db_chores returns the watchdog / pool lines (a str result is one line); teardown and sql -Fix refuse engines without
    binlog marks (sql -Fix: any engine but mysql / mariadb, before a mark); a killed build fails a drop of a branch in the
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
    real_marks = db_presets.test_db_marks
    monkeypatch.setattr(db_presets, 'test_db_marks', lambda e: False)
    with pytest.raises(RuntimeError, match='no cascade guard'):
        verbs._v_teardown({'e': 'shop'})
    monkeypatch.setattr(db_presets, 'test_db_marks', real_marks)   # sql -Fix reads the sqlite config itself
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
    data = f'{tmp_path.as_posix()}/data'
    for n in ('shop', 'shop-env', 'shop-dir', 'old'):   # named by a service's env value, an env-level one, {dir}; by nothing
        (tmp_path / 'data' / n).mkdir(parents=True)
    ec = types.SimpleNamespace(env_names=lambda: ['shop'], env_repos=lambda n: {'r': {'wt': str(root / 'lane-falcon-r')}},
                               env_services=lambda n: [{'name': 'api', 'start': 'run {dir}'}], svc_dir=lambda n, s: f'{data}/shop-dir',
                               env_vars=lambda n, s: {'DATA': f'{data}/shop' if s else f'{data}/shop-env'},
                               expand_placeholders=lambda t, n, s, d, a: t.replace('{dir}', d), le=lambda: {'cleanup': {'dataRoots': [data]}})
    monkeypatch.setattr(cleanup, 'config', ec)
    monkeypatch.setattr(cleanup, 'kc', types.SimpleNamespace(conf=lambda: types.SimpleNamespace(worktree_roots=[f'{tmp_path.as_posix()}//x-wt/'], workspace=str(tmp_path))))
    assert [osp.basename(o['path']) for o in cleanup.get_env_orphans() if o['kind'] == 'worktree'] == ['lane-kestrel-r']
    assert [osp.basename(o['path']) for o in cleanup.get_env_orphans() if o['kind'] == 'data'] == ['old']


def test_add_tool_flags():
    """code add_tool_flags: flags go after each mvn / gradle at a command start, never inside another word."""
    from envy.lib import code
    assert code.add_tool_flags('cd x && mvn package', '-o') == 'cd x && mvn -o package'
    assert code.add_tool_flags('"C:/m/bin/mvn.cmd" -q install; gradlew build', '-o') == '"C:/m/bin/mvn.cmd" -o -q install; gradlew -o build'
    assert code.add_tool_flags('echo mvnx', '-o') == 'echo mvnx'


def test_seed_refuses_when_db_down(monkeypatch, capsys):
    """seed on a lane whose DB is down prints one fix line, exits 1 and runs no item."""
    from envy.lib import db, verbs
    monkeypatch.setattr(db, 'db_port_down', lambda e: f'[{e}] nothing listens on the env DB port 3307 (db.port). Fix: envy.py up -Env {e} -Services mysql (owner)')
    monkeypatch.setattr(db, 'db_svc', lambda e: {'name': 'mysql'})
    monkeypatch.setattr(db, 'run_seed', lambda *a, **k: pytest.fail('seed ran with the DB down'))
    with pytest.raises(SystemExit) as ex:
        verbs._v_seed({'e': 'shop-kestrel', 'check': False})
    out = capsys.readouterr().out
    assert ex.value.code == 1 and 'use -Env shop-kestrel -Services mysql, then seed again' in out, out


def test_down_and_restart_keep_the_db_of_a_train(monkeypatch):
    """down while a train runs (or starts while the dependents stop) leaves the DB up and stops the rest; restart of it refuses; a train waiting for leases holds nothing."""
    from envy.lib import config, db, procs, state, verbs
    run, stopped = {'id': 't1', 'phase': 'restore to m1: code'}, []
    st = {'train': run, 'services': {}, 'leases': {}, 'holds': {}}
    svcs = [{'name': 'mysql', 'port': 3307}, {'name': 'api'}]
    monkeypatch.setattr(config, 'env_services', lambda e: svcs)
    monkeypatch.setattr(config, 'dependents', lambda e, n: [])
    monkeypatch.setattr(config, 'managed', lambda s: True)
    monkeypatch.setattr(db, 'db_svc', lambda e: svcs[0])
    monkeypatch.setattr(state, 'read_state', lambda e: st)
    monkeypatch.setattr(state, 'prune', lambda x, e: None)
    monkeypatch.setattr(state, 'update_state', lambda e, f: f(st))
    monkeypatch.setattr(procs, 'healthy', lambda e, s: True)

    def stop(e, s, why):
        stopped.append(s['name'])
        st['train'] = run
    monkeypatch.setattr(procs, 'stop_svc', stop)
    for train, want in ((run, ['api']), (None, ['api']), ({**run, 'phase': 'waiting for leases (code)'}, ['api'])):
        st['train'] = train
        stopped.clear()
        verbs._v_down({'e': 'shop', 'services': []})
        assert stopped == want, train
    stopped.clear()
    with pytest.raises(RuntimeError, match='mysql stays up: train t1'):
        verbs._v_restart({'e': 'shop', 'services': ['api', 'mysql']})
    st['train'] = {**run, 'phase': 'waiting for leases (code)'}
    assert not stopped and not state.db_hold('shop', 'mysql')


@pytest.mark.parametrize('case', ['ok', 'part', 'plan', 'restore-fails'])
def test_run_restore_order_and_failures(monkeypatch, case):
    """The DB is up again before the final plan, its error is in the result, and restore.after runs only after a good restore (no deletes when the registry is left out)."""
    from envy.lib import daemon, db, state
    log, plans, out = [], [], {}

    def plan(*a):
        log.append('plan')
        plans.append(1)
        if case == 'plan' and len(plans) == 2:
            raise RuntimeError('no db')
        return {'steps': [], 'statements': 0}
    for mod, name, f in ((daemon, 'phase', lambda *a, **k: None), (daemon, '_tree_stopped', lambda: []), (daemon, 'record_train', lambda t: out.update(t['results'])),
                         (daemon.config, 'env_repos', lambda e: {}), (daemon.config, 'env_services', lambda e: []), (daemon.config, 'get_env_cfg', lambda e: {}),
                         (daemon.procs, 'ensure_db_up', lambda e, n: log.append('up')), (daemon.shared_builds, 'get_restore_plan', plan),
                         (db, 'find_mark', lambda *a: {'name': 'm1'}), (db, 'restore_fallback', lambda e: None), (state, 'update_state', lambda e, f: f({})),
                         (db, 'restore_db', lambda *a, **k: log.append('restore') or ('row flashback failed: x' if case == 'restore-fails' else None)),
                         (daemon.code, 'get_registry_scope', lambda e: 'adm'), (daemon.code, 'restore_after', lambda e, m, purge: log.append(f'after purge={purge}') or [])):
        monkeypatch.setattr(mod, name, f)
    daemon.run_restore({'leases': {}, 'release': {}}, {'id': 'r1', 'schemas': ['t1'] if case == 'part' else ['adm', 't1']})
    tail = {'ok': ['restore', 'after purge=True'], 'part': ['restore', 'after purge=False'], 'plan': [], 'restore-fails': ['restore']}[case]
    assert log == ['up', 'plan', 'up', 'plan'] + tail, log
    want = {'plan': ('failed', 'no db; the DB is unchanged'), 'restore-fails': ('failed', 'row flashback failed: x')}.get(case, ('live', 'DB and code at mark m1'))
    assert out['r1']['outcome'] == want[0] and want[1] in out['r1']['message'], out


TRAIN_WANT = {
    'none': {'results': {'q1': 'live: '}, 'notes': [], 'log': '', 'layers': {}},
    'same': {'results': {'q1': 'live: already live'}, 'notes': [], 'log': 'sync api b0', 'layers': {}},
    'inputs': {'results': {'q1': 'live: inputs of api unchanged: no restart'}, 'notes': [], 'log': 'sync api b0,b1; event build-skip', 'layers': {'api': ['b0', 'b1']}},
    'ok': {'results': {'q1': 'live: '}, 'notes': [], 'log': 'sync api b0,b1; build api; start api 2', 'layers': {'api': ['b0', 'b1']}},
    'culprit': {'results': {'q1': 'live: ', 'q2': 'rejected: api : the build fails with this branch (and passes without it): b2 breaks'},
                'notes': [],
                'log': 'sync api b0,b1,b2; build api ERR; sync api b0; build api; sync api b0,b1,b2; build api ERR; sync api b0,b1; build api; sync api b0,b1; build api; sync api b0,b1; build api; start api 2',
                'layers': {'api': ['b0', 'b1']}},
    'base-fails': {'results': {'q1': 'rejected: api : the target + the layers already live do not build either: boom'},
                   'notes': ['api does not build on its target + current layers: kept the running release (boom)'],
                   'log': 'sync api b0,b1; build api ERR; sync api b0; build api ERR; sync api b0',
                   'layers': {}},
    'killed': {'results': {'q1': 'live: '}, 'notes': [], 'log': 'sync api b0,b1; build api ERR; build api ERR; killed api b0,b1; sync api b0', 'layers': {}},
    'killed-late': {'results': {'q1': 'live: ', 'q2': 'rejected: api : the build fails with this branch (and passes without it): b2 breaks'},
                    'notes': [],
                    'log': 'sync api b0,b1,b2; build api ERR; sync api b0; build api; sync api b0,b1,b2; build api ERR; sync api b0,b1; build api; sync api b0,b1; build api; sync api b0,b1; build api ERR; killed api b0,b1; sync api b0',
                    'layers': {}},
    'other-repo': {'results': {'q1': 'rejected: web : the target + the layers already live do not build either: web breaks'},
                   'notes': ['web does not build on its target + current layers: kept the running release (web breaks)'],
                   'log': 'sync api b0,b1; build api; sync web b1; build web ERR; sync web ; build web ERR; sync web ; sync api b0; build api; start api 2',
                   'layers': {'api': ['b0']}},
    'switch-fails': {'results': {'q1': 'rolled back: api did not come up with it: port busy'},
                     'notes': [],
                     'log': 'sync api b0,b1; build api; start api 2; sync api b0; build api; start api 0',
                     'layers': {}},
    'dep-down': {'results': {'q1': 'live: '},
                 'notes': ['api kept release 2 but is not up (api: dependency down: db): it starts when its dependency is up (no rollback)'],
                 'log': 'sync api b0,b1; build api; start api 2; stop api',
                 'layers': {'api': ['b0', 'b1']}},
    'smoke': {'results': {'q1': 'rolled back: smoke check failed: GET / 500'},
              'notes': [],
              'log': 'sync api b0,b1; build api; start api 2; sync api b0; build api; start api 0',
              'layers': {}},
    'mig': {'results': {'q1': 'rolled back: api did not come up with it: port busy'},
            'notes': ['mark release-2: 1 touched table(s) sliced (2 KB; via diff)', 'db restored to mark release-2 (structure from its slices, rows by flashback)'],
            'log': 'sync api b0,b1; build api; db up; start api 2; stop api; restore db; sync api b0; build api; start api 0',
            'layers': {}},
}


@pytest.mark.parametrize('case', ['none', 'same', 'inputs', 'ok', 'culprit', 'base-fails', 'killed', 'killed-late', 'other-repo', 'switch-fails', 'dep-down', 'smoke', 'mig'])
def test_run_train_outcomes(monkeypatch, tmp_path, case):
    """daemon run_train: results, notes and build / sync / start calls per case (nothing changed, inputs unchanged, a bisected culprit,
    a request failed in another repo, a failed start or smoke check rolls back, migrations mark, slice and restore the DB).
    The cases run its helpers: _train_plan, _train_request_layers, _train_code_leases, _train_repo, _train_dropped, _train_unchanged, _train_same_inputs,
    _train_build, _train_culprits, _train_bisect, _train_take_out_failed, _train_switch_plan, _train_mig_notes, _train_rollback, _train_restore_mark,
    _train_restart_previous, _train_db_steps, _train_release_mark, _train_slices, _train_mig_checks, _train_switch_over, _train_smoke, _train_cascade_guard."""
    from envy.lib import daemon
    ns, log, out = types.SimpleNamespace, [], {}
    two, mig = case == 'other-repo', case == 'mig'
    repos = {'api': {'name': 'api', 'target': 'main', 'wt': 'w'}, **({'web': {'name': 'web', 'target': 'main', 'wt': 'w2'}} if two else {})}
    svcs = [{'name': n, 'repo': n, 'port': 1} for n in repos]
    dep = lambda q, b, s, **k: {'id': q, 'kind': 'deploy', 'branch': b, 'agent': 'ag', 'shas': {n: s for n in repos}, **k}
    two_reqs = [dep('q1', 'b1', 's1'), dep('q2', 'b2', 's2')]
    reqs = {'none': [{'id': 'q1', 'kind': 'drop', 'branch': 'bx'}], 'same': [dep('q1', 'b0', 's0')], 'culprit': two_reqs, 'killed-late': two_reqs,
            'mig': [dep('q1', 'b1', 's1', migrations={'api': True})]}.get(case) or [dep('q1', 'b1', 's1')]
    st = {'train': {'id': 't1', 'requests': [r['id'] for r in reqs]}, 'requests': reqs, 'release': {'n': 1, 'repos': {'api': {'targetSha': 't0'}}},
          'services': {n: {'status': 'up'} for n in repos}, 'leases': {}, 'holds': {}}
    synced = {}

    def sync(e, r, ls, base=None, no_fetch=False):
        synced[r['name']] = [l['branch'] for l in ls]
        log.append(f"sync {r['name']} {','.join(synced[r['name']])}")
        return {'kept': list(ls), 'targetSha': 't0', 'dropped': []}

    def build(e, rn):
        if case == 'killed-late' and sum(x.startswith('build') for x in log) == 5:   # the build after the bisect's final sync
            fakes['code'].KILLED = 'killed: by owner'
        err = {'base-fails': 'boom', 'killed': 'killed: by owner'}.get(case) or fakes['code'].KILLED or ('b2 breaks' if case in ('culprit', 'killed-late') and 'b2' in synced[rn] else '') \
            or ('web breaks' if rn == 'web' else '')
        log.append(f"build {rn}{' ERR' if err else ''}")
        return err

    def start(e, s, n, art, **k):
        log.append(f"start {s['name']} {n}")
        if n == 2 and case in ('switch-fails', 'mig'):
            raise RuntimeError('port busy')
        if n == 2 and case == 'dep-down':
            raise RuntimeError('api: dependency down: db')
    fakes = {'code': ns(KILLED='killed: by owner' if case == 'killed' else '', sync_repo=sync, build_repo=build, stage_artifacts=lambda e, rn, tag: {},
                        release_migrates=lambda r, a, b, nl: mig and bool(nl), test_mig_tool_rollback=lambda e: False, get_mig_touched=lambda e, rn, old, head: {'via': 'diff'},
                        save_slices=lambda e, m, by: {'tables': ['t'], 'bytes': 2048}, reset_edited_checksums=lambda *a: [], restore_after=lambda e, m, migrations, purge: []),
             'config': ns(env_repos=lambda e: repos, env_services=lambda e: svcs, repo_of=lambda e, s: s['repo'], dependents=lambda e, n: [], managed=lambda s: True,
                          svc=lambda e, n: next(s for s in svcs if s['name'] == n), closure=lambda e, n: n, get_env_cfg=lambda e: {'smoke': case == 'smoke'},
                          event=lambda e, k, d: log.append(f'event {k}'), now=lambda: 'now', log_file=lambda e, n: str(tmp_path / n)),
             'state': ns(read_state=lambda e: st, update_state=lambda e, f: f(st), layers=lambda x, rn: [{'branch': 'b0', 'sha': 's0', 'request': 'q0'}] if rn == 'api' else [],
                         wait_leases=lambda *a: None),
             'shared_builds': ns(JAVA_INC_FULL=False, join_late_requests=lambda e, t: False, get_train_pin_base=lambda *a: None, test_release_artifact=lambda s, a: True,
                                 get_same_inputs=lambda e, rn, x: ['api'] if case == 'inputs' else [], get_restore_plan=lambda e, m, sch: {'steps': []},
                                 set_killed_build=lambda err, kept, is_new, reqs, cur, rn, res: log.append(f"killed {rn} {','.join(l['branch'] for l in kept)}")),
             'procs': ns(stop_svc=lambda e, s, why: log.append(f"stop {s['name']}"), start_svc=start, ensure_db_up=lambda e, n: log.append('db up')),
             'lane_standard': ns(restart_tree_stopped=lambda e, keep=None: None, TREE_STOPPED=set()),
             'db': ns(marks_on=lambda e: mig, test_smoke=lambda e: 'GET / 500' if case == 'smoke' else '', new_mark=lambda e, n, k, c, i: n, find_mark=lambda x, m, i: {'name': m},
                      get_mark_scopes=lambda e, m: ['app'], restore_db=lambda e, m, sch, rp: log.append('restore db'), RESTORE_FALLBACK=[]),
             'db_presets': ns(test_cascade_guard=lambda e: False), 'proc': ns(git=lambda wt, *a, timeout=0: ns(out='h1\n'))}
    for name, f in {**fakes, 'phase': lambda *a, **k: None, 'record_train': lambda t: out.update(t), 'E': 'shop', 'TRAIN': 't1'}.items():
        monkeypatch.setattr(daemon, name, f)
    daemon.run_train()
    got = {'results': {k: f"{v['outcome']}: {v['message']}" for k, v in out['results'].items()}, 'notes': out['notes'], 'log': '; '.join(log),
           'layers': {rn: [l['branch'] for l in v['layers']] for rn, v in out['repo_out'].items()}}
    assert got == TRAIN_WANT[case], got


LOOP_WANT = {
    'idle': {'log': 'stopping api: idle; stop api; _daemon -Env shop -Start api -Release 1 -Artifact ; start of api: worker pid 123; pool line; idle: loop exits',
             'loop': None,
             'train': None,
             'services': {'api': ('down', ['clients'])},
             'requests': []},
    'reload': {'log': 'kit.local.json or the env scripts changed: the loop restarts with them; event loop-reload; _daemon -Env shop',
               'loop': None,
               'train': None,
               'services': {},
               'requests': []},
    'train': {'log': '_daemon -Env shop -Train abcdef; train abcdef started for 1 request(s): deploy b1; obs localEnv.lanes.openAfterMinutes; wait 3; loop crashed: stop',
              'loop': None,
              'train': 'abcdef',
              'services': {},
              'requests': [('deploy', 'in-train')]},
    'start': {'log': '_daemon -Env shop -Start api -Release 1 -Artifact ; start of api: worker pid 123; wait 3; loop crashed: stop',
              'loop': None,
              'train': None,
              'services': {'api': ('down', ['lease:ag'])},
              'requests': []},
    'demand': {'log': 'api ran out of memory (OutOfMemoryError): restarting it; event oom; stop api; _daemon -Env shop -Start api -Release 1 -Artifact ; start of api: worker pid 123; wait 3; loop crashed: stop',
               'loop': None,
               'train': None,
               'services': {'api': ('failed', ['lease:ag', 'clients'])},
               'requests': []},
    'fails': {'log': 'tick 1 failed (1 in a row, retrying): state locked; loop gives up after 30 failed ticks in a row (the next request starts it again)',
              'loop': None,
              'train': None,
              'services': {},
              'requests': []},
    'two-ticks': {'log': '_daemon -Env shop -Start api -Release 1 -Artifact ; start of api: worker pid 123; wait 3; '
                         '_daemon -Env shop -Start api -Release 1 -Artifact ; start of api: worker pid 123; wait 3; loop crashed: stop',
                  'loop': None, 'train': None, 'services': {'api': ('up', ['lease:ag', 'clients'])}, 'requests': []},
}


@pytest.mark.parametrize('case', ['idle', 'reload', 'train', 'start', 'demand', 'fails', 'two-ticks'])
def test_env_loop_ticks(monkeypatch, tmp_path, case):
    """daemon _loop per case: an idle stop then the idle exit, a config change restarts the loop, a queued request starts a train,
    a leased service gets a start worker and a missing build queues a refresh, client traffic and an OOM line, 30 failed ticks give up.
    The cases run its helpers: _loop_tick, _loop_tick_failed, _loop_beat, _loop_train, _loop_demand, _loop_sample, _loop_need, _loop_stop_idle,
    _loop_start_needed, _loop_need_mark, _loop_start_gate, _loop_queue_refresh, _loop_end."""
    import datetime
    from envy.lib import daemon
    ns, log, st, n = types.SimpleNamespace, [], {}, {'wait': 0, 'stamp': 0, 'idle': 0}
    up = {'status': 'up', 'pid': 1}
    st.update({'requests': [{'id': 'q1', 'kind': 'deploy', 'branch': 'b1', 'status': 'queued', 'at': paths.kit_stamp()}] if case == 'train' else [],
               'leases': {'ag': {'services': ['api']}} if case in ('start', 'demand', 'two-ticks') else {}, 'holds': {}, 'release': {'n': 1}, 'train': None,
               'services': {'api': dict(up)} if case in ('idle', 'demand', 'two-ticks') else {}})
    svcs = [{'name': 'api', 'port': 1}] + ([{'name': 'web', 'repo': 'web', 'artifact': True}] if case == 'start' else [])

    def wait(f, s):   # two-ticks: tick 2 skips sampling, the clients need from tick 1 holds
        log.append(f'wait {s}')
        n['wait'] += 1
        if case != 'two-ticks' or n['wait'] > 1:
            raise RuntimeError('stop')

    def stamp():
        n['stamp'] += 1
        return 'b' if case == 'reload' and n['stamp'] > 1 else 'a'

    def idle(e, x, need, blk, pressure):
        n['idle'] += 1
        return [svcs[0]] if case == 'idle' and n['idle'] == 1 else []

    def read(e):
        if case == 'fails':
            raise RuntimeError('state locked')
        return st

    def stop(e, s, why):
        log.append(f"stop {s['name']}")
        st['services'][s['name']]['status'] = 'down'
    fakes = {'kitlib': ns(NamedLock=lambda name, p: ns(acquire=lambda: True, release=lambda: None, close=lambda: None)), 'paths': ns(kit_path=lambda *a, **k: str(tmp_path)),
             'procs': ns(get_loop_stamp=stamp, add_ram_sample=lambda gb: None, pressure=lambda: '', svc_pids=lambda e, s, x, snap: [], tree_gb=lambda p, snap: 1.0,
                         find_new_log_line=lambda f, p, pos: 'OutOfMemoryError' if case == 'demand' else '', stop_svc=stop, healthy=lambda e, s: False, grace_min=lambda e, s: 5,
                         start_min=lambda s: 5, start_pwsh=lambda a, d, t, f: log.append(' '.join(a)) or 123, db_chores=lambda e, x, c: []),
             'gate': ns(gate_avail_gb=lambda m: 8.0, sys_mem=lambda: {}), 'os_': ns(proc_snap=lambda: {}), 'params': ns(add_obs=lambda k, v: log.append(f'obs {k}')),
             'state': ns(update_state=lambda e, f: f(st), read_state=read, prune=lambda x, e: None, mine=lambda p: {'pid': p, 'pstart': 'x'}, client_pids=lambda port, pids, any_=False: True,
                         get_idle_block=lambda x, e: [], get_idle_services=idle, idle_why=lambda g, p: 'idle', owned=lambda x: False, leased=lambda need: True, state_file=lambda e: 'f'),
             'config': ns(env_services=lambda e: svcs, managed=lambda s: True, closure=lambda e, ns_: list(ns_), event=lambda e, k, d: log.append(f'event {k}'), now=lambda: 'now',
                          log_file=lambda e, x: 'log', OOM_PATTERN='OutOfMemory', LOOP_EXIT_M=0, svc=lambda e, x: svcs[0]),
             'db': ns(db_svc_down=lambda e: False), 'db_presets': ns(run_db_pool=lambda e, now: ['pool line']), 'lane_standard': ns(get_svc_config_error=lambda e, s: ''),
             'uuid': ns(uuid4=lambda: ns(hex='abcdef123456')), 'say': lambda m: log.append(m.split(' Traceback')[0]), '_wait_file_change': wait, '_cfg_readable': lambda: True}
    for name, f in fakes.items():
        monkeypatch.setattr(daemon, name, f)
    monkeypatch.setattr(daemon.time, 'sleep', lambda s: None)
    daemon._loop('shop')
    got = {'log': '; '.join(l for l in log if not l.startswith('loop started')), 'loop': st.get('loop'), 'train': (st.get('train') or {}).get('id'),
           'services': {k: (v.get('status'), v.get('need')) for k, v in st['services'].items()}, 'requests': [(r.get('kind'), r.get('status')) for r in st['requests']]}
    assert got == LOOP_WANT[case], got


ROOM_WANT = {
    'room': {'log': '', 'raised': '', 'ticks': 0, 'files': [], 'out': []},
    'cpu-calms': {'log': 'waiting CPU; obs localEnv.cpuWaitMinutes (); event start-wait CPU True room; waiting lock',
                  'raised': '',
                  'ticks': 1,
                  'files': [],
                  'out': ['[shop] waiting for CPU to start api: RAM avail 8 GB (need 2 + keep 1; after 20 min a 5% floor), CPU 95% (max 80%); starts']},
    'cpu-queue': {'log': "obs localEnv.cpuWaitMinutes ('', 'timeout')",
                  'raised': '',
                  'ticks': 0,
                  'files': ['last.admit'],
                  'out': ['[shop] CPU 95% for 0 min (localEnv.cpuWaitMinutes), first in the CPU queue (start ~30 s): starting api anyway']},
    'behind': {'log': 'waiting CPU; obs localEnv.cpuWaitMinutes (); event start-wait CPU True room; waiting lock',
               'raised': '',
               'ticks': 1,
               'files': [],
               'out': ['[shop] waiting for CPU to start api: RAM avail 8 GB (need 2 + keep 1; after 20 min a 5% floor), CPU 95% (max 80%); behind shop/other in the CPU queue']},
    'ram': {'log': 'waiting RAM; failed RAM no room to start; event start-wait RAM False room',
            'raised': '[shop] no room to start api after 0 min: needs 2 GB + keep-free 1 GB, available 8 GB. Biggest: java 3G',
            'ticks': 1,
            'files': [],
            'out': ['[shop] waiting for RAM to start api: RAM avail 8 GB (need 2 + keep 1; after 20 min a 5% floor), CPU 10% (max 80%); gives up']},
}


@pytest.mark.parametrize('case', ['room', 'cpu-calms', 'cpu-queue', 'behind', 'ram'])
def test_wait_room_admits_queues_and_gives_up(monkeypatch, tmp_path, capsys, case):
    """shared_builds wait_room per case: room at once, busy CPU that calms, first in the CPU queue starts anyway, behind another start, no RAM raises.
    The cases run its helpers: _room_ticket, _room_cpu_admit, _room_mark, _room_none, _room_end."""
    import datetime
    from envy.lib import shared_builds as sb
    ns, log, st, clock = types.SimpleNamespace, [], {'services': {}}, [datetime.datetime(2026, 1, 1, 10, 0, tzinfo=datetime.timezone.utc)]
    cpus = {'room': [10], 'cpu-calms': [95, 10], 'cpu-queue': [95], 'behind': [95, 10], 'ram': [10]}[case]
    ticks = {'n': 0}

    def sleep(s):
        clock[0] += datetime.timedelta(seconds=s)
        ticks['n'] += 1

    def cpu():
        return cpus[min(ticks['n'], len(cpus) - 1)]

    def update(e, f):
        f(st)
        x = st['services'].get('api') or {}
        log.append(f"{x.get('status')} {x.get('waitFor')} {x.get('why', '')}".strip())
    fakes = {'_now': lambda: clock[0], 'time': ns(sleep=sleep), 'sys_mem': lambda: {'TotalGB': 16}, 'gate': ns(gate_avail_gb=lambda m: 8.0),
             '_gate_start_ok': lambda room, keep, mins, total: case != 'ram', 'start_cost_sec': lambda e, s: 30.0, 'start_queue_dir': lambda: str(tmp_path),
             'get_start_queue_head': lambda: {'pid': 1, 'env': 'shop', 'service': 'other'} if case == 'behind' else None, 'test_lane_high': lambda e: False,
             'procs': ns(need_gb=lambda e, s: 2.0, keep_free_gb=lambda: 1.0, get_sys_cpu=cpu), 'params': ns(param=lambda k: 0, add_obs=lambda k, v, *a: log.append(f'obs {k} {a}')),
             'config': ns(ROOM_WAIT_MIN=0, CPU_MAX=80, CPU_WAIT_MIN=0 if case == 'cpu-queue' else 5, event=lambda e, k, d: log.append(f"event {k} {d['for']} {d['started']} {d['by']}")),
             'state': ns(update_state=update), 'os_': ns(sys_procs=lambda no_command_line=True: [{'Name': 'java', 'WorkingSet': 3 << 30}])}
    for name, f in fakes.items():
        monkeypatch.setattr(sb, name, f)
    try:
        sb.wait_room('shop', {'name': 'api'})
        raised = ''
    except RuntimeError as ex:
        raised = str(ex)
    got = {'log': '; '.join(log), 'raised': raised, 'ticks': ticks['n'], 'files': sorted(p.name for p in tmp_path.iterdir()),
           'out': [l.split(' ', 1)[1].rsplit(' by ', 1)[0] for l in capsys.readouterr().out.splitlines()]}
    assert got == ROOM_WANT[case], got


def test_restore_plan_steps_drops_objects_and_fallbacks(monkeypatch):
    """get_restore_plan: a change after a later mark goes back to that mark's slice; a table or object created after the mark is
    dropped; a rename is renamed back; a change no mark kept falls back to the seed; a snapshot env uses the snapshot plan."""
    from envy.lib import shared_builds as sb
    m2 = {'name': 'm2', 'pos': 'b.1:500', 'slices': {'tables': ['kept'], 'objects': True, 'dir': 'd2', 'bytes': 7}}
    ren = {'kind': 'rename', 'schema': 's', 'table': 'r1', 'to': 's.r1', 'at': 'b.1:260'}
    ddl = [{'kind': 'object', 'object': 'VIEW', 'schema': 's', 'table': 'v1', 'op': 'ALTER', 'at': 'b.1:600'},
           {'kind': 'object', 'object': 'VIEW', 'schema': 's', 'table': 'v2', 'op': 'CREATE', 'sql': 'CREATE VIEW v2', 'at': 'b.1:200'},
           {'kind': 'alter', 'schema': 's', 'table': 'kept', 'at': 'b.1:700'}, {'kind': 'create', 'schema': 's', 'table': 'newt', 'at': 'b.1:300'},
           {'kind': 'alter', 'schema': 's', 'table': 'old', 'at': 'b.1:250'}, ren]
    snap = {'on': False}
    monkeypatch.setattr(sb.db, 'snap_on', lambda e: snap['on'])
    monkeypatch.setattr(sb.db_presets, 'get_snap_restore_plan', lambda e, m, schemas: {'snapshot': 'snap-1'})
    m0 = {'name': 'm0', 'pos': 'b.1:50', 'slices': {'tables': ['old', 'kept'], 'objects': True, 'dir': 'd0', 'bytes': 100}}   # before m1: never used
    monkeypatch.setattr(sb.state, 'read_state', lambda e: {'marks': [m0, m2], 'undone': []})
    monkeypatch.setattr(sb.db_presets, 'get_db_pos', lambda e: 'b.1:900')
    monkeypatch.setattr(sb.db_presets, 'run_db_flashback', lambda e, frm, to, schemas, undone: {'ddl': ddl, 'statements': 3})
    p = sb.get_restore_plan('shop', {'name': 'm1', 'pos': 'b.1:100'}, ['s'])
    assert p['to'] == 'b.1:900' and p['renames'] == [ren] and p['drops'] == ['s.newt'] and p['bytes'] == 7
    assert p['objects'] == [{'mark': 'm2', 'dir': 'd2', 'names': ['VIEW:s.v1']}] and p['objectDrops'] == ['VIEW:s.v2']
    assert p['steps'] == [{'mark': 'm2', 'dir': 'd2', 'tables': ['s.kept']}] and [f['table'] for f in p['fallback']] == ['s.old']
    snap['on'] = True
    assert sb.get_restore_plan('shop', {'name': 'm1', 'pos': 'b.1:100'}, ['s']) == {'snapshot': 'snap-1'}


def test_restore_after_runs_the_tenant_orphans(monkeypatch):
    """restore.after with tenants.links: the orphan rows are deleted and each line is a note; purge False only lists them."""
    from envy.lib import code, config, tenant_schema as ts
    cfg = {'tenants': {'model': 'schema', 'schema': 'adm', 'links': [{'table': 'site', 'tenant': 'tenant', 'column': 'site_id', 'target': 'website.id'}]}}
    ran = []

    def sql(e, q, *a):
        ran.append(q)
        return [['t1']] if 'SCHEMATA' in q or 'DISTINCT' in q else [['2']] if 'COUNT(*)' in q else []
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: cfg)
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    monkeypatch.setattr(ts, 'tenant_cfg', lambda e: cfg['tenants'])
    monkeypatch.setattr(ts, '_sql', sql)
    assert code.restore_after('shop', 'm1', purge=False)[-1].endswith('(dry run)') and not [q for q in ran if q.startswith('DELETE')]
    out = code.restore_after('shop', 'm1')
    assert out[-1] == '[shop] tenant orphans deleted: 2 row(s)' and ran[-1].startswith('DELETE FROM `adm`.`site`'), out


def test_tenant_plan_clone_and_drop(monkeypatch, tmp_path):
    """tenant_schema on a stub registry (tenant <- site.tenant_id): the plan walks the FK; the clone inserts the tenant row first and
    maps site.tenant_id to its new id; drop refuses unknown and kept names and drops the listed spelling; an FK walk past its bound refuses.
    Import: where table names fold, a case-only pair loads its one table with rows whatever the dump's order; both with rows refuse."""
    from envy.lib import code, config, db, db_engines, db_presets, state, tenant_schema as ts
    cfg = {'schema': 'adm', 'table': 'tenant', 'key': 'id', 'name': 'name', 'idColumns': [], 'nameColumns': []}
    fks = [['site', 'tenant_id', 'tenant', 'id', 'fk_site']]
    ran, gone = [], []

    def sql(e, q, *a):
        ran.append(q)
        if 'KEY_COLUMN_USAGE' in q:
            return fks if 'CONSTRAINT_NAME' in q else [f[:3] for f in fks]
        if 'COLUMNS WHERE' in q and 'TABLE_NAME =' in q:
            return [['id', 'auto_increment', 'PRI', 'bigint'], ['site' in q and 'tenant_id' or 'name', '', '', 'site' in q and 'bigint' or 'varchar']]
        if 'information_schema.COLUMNS' in q:
            return [['tenant', 'id'], ['tenant', 'name'], ['site', 'id'], ['site', 'tenant_id']]
        if 'WHERE `name` =' in q:
            return [['1']] if "'Acme'" in q else []
        if q.startswith(('SELECT DISTINCT', 'SELECT `id` FROM `adm`.`tenant`')):
            return [['1']]
        if q.startswith('SELECT `id` FROM `adm`.`site`'):
            return [['10']]
        if 'SUM(DATA_LENGTH' in q:
            return [['0.5', '2']]
        if 'SCHEMATA' in q:
            return [] if gone else [['1']]
        if 'COUNT(*)' in q:
            return [['0' if gone or 'NOT (' in q else '1']]
        if q.startswith('DROP DATABASE'):
            gone.append(q)
        return []
    monkeypatch.setattr(ts, 'tenant_cfg', lambda e: cfg)
    monkeypatch.setattr(ts, 'get_import_cfg', lambda e: {})
    monkeypatch.setattr(ts, '_sql', sql)
    assert [(s['table'], s['where'], s['rows']) for s in ts.get_tenant_plan('shop', 'Acme', [])['steps']] == [('tenant', "`id` IN ('1')", 1), ('site', "`tenant_id` IN ('1')", 1)]
    c = ts.get_tenant_clone_sql('shop', 'Acme', 'Neo', {})
    assert c['counts'] == ['tenant 1', 'site 1'] and "SELECT 'Neo' FROM `adm`.`tenant` WHERE `id` = '1'" in c['sql'] and "WHEN '1' THEN @kit_k0" in c['sql'], c['sql']
    cache = tmp_path / 'tenant-import'
    cache.mkdir()
    dump, meta, loaded, srv = cache / 'src-neo-personal-00000000.sql', cache / 'src-neo-personal-00000000.sql.meta.json', {}, {}

    def section(t, row, code_=''):
        return (f'--\n-- Table structure for table `{t}`\n--\n\nDROP TABLE IF EXISTS `{t}`;\nCREATE TABLE `{t}` (\n  `id` int\n);\n'
                f'--\n-- Dumping data for table `{t}`\n--\n' + (f'INSERT INTO `{t}` VALUES ({row});\n' if row else '') + code_)

    def load(exe, args, *a, **k):   # the server: DROP + CREATE replace a table of the same name, folded where names fold
        if 'mask' in args:   # the dump + mask step
            with open(args[args.index('--out') + 1], 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(srv['fresh'])
            return types.SimpleNamespace(code=0, out='{"tables": 2}', err='')
        body = False
        for ln in open(args[-1][len('source '):], encoding='utf-8'):
            body = ln.startswith('DELIMITER ;;') or (body and not ln.startswith('DELIMITER ;'))
            m = None if body else re.match(r'(?:CREATE TABLE|INSERT INTO) `(\w+)`(?: VALUES \((\d+)\))?', ln)
            if m:
                loaded[m[1] if srv['fold'] == '0' else m[1].lower()] = m[2]
        for _ in range(srv['lost']):
            loaded.popitem()
        return types.SimpleNamespace(code=0, out='', err='')

    def import_sql(e, q, *a):
        if 'lower_case_table_names' in q:
            return [[srv['fold']]]
        if q.startswith('SELECT COUNT(*) FROM information_schema.TABLES'):
            return [[str(len(loaded))]]
        if "`name` = 'neo'" in q:
            return [['7']]
        return [] if q.startswith(('CREATE DATABASE', 'DROP DATABASE')) or 'SCHEMATA' in q or 'MAX(' in q else sql(e, q, *a)
    body = 'DELIMITER ;;\n-- Table structure for table `x`\nCREATE TABLE `INNER` (\nINSERT INTO `log` VALUES (9);\nDELIMITER ;\n'   # code, no table of the dump
    big, small, one, end = section('LOG', 5, body), section('log', 0), section('a', 1), f"--\n-- Dumping routines for database 'neo'\n--\n{body}-- Dump completed\n"
    kept = {'log': '5', 'a': '1'}
    with monkeypatch.context() as mp:
        for o, n, v in ((ts, '_sql', import_sql), (ts, 'get_import_cfg', lambda e: {'template': 'Acme'}), (ts, 'get_import_source', lambda *a: {'cfg': {'maxMB': 9}, **dict.fromkeys(('host', 'port', 'user', 'password'), '')}),
                        (ts, 'src_sql', lambda c, e, q: [['1']] if 'read_only' in q else [['3', '0.5', '3']] if 'COUNT(*)' in q else [['utf8mb4', 'c']]),
                        (ts, 'get_tenant_rows', lambda e: [{'id': '1', 'name': 'Acme'}]), (ts.paths, 'kit_path', lambda *a, **k: str(tmp_path)),
                        (ts.proc, 'run_exe', load), (db_engines, 'db_conn', lambda e: {}), (config, 'env_vars', lambda *a: {}), (config, 'event', lambda *a, **k: None),
                        (state, 'read_state', lambda e: {'leases': {}, 'holds': {}}), (db, 'new_mark', lambda *a: None), (db, 'reset_missing_routines', lambda *a: []),
                        (code, 'restore_after', lambda *a, **k: []), (db_presets, 'test_cascade_guard', lambda e: False)):
            mp.setattr(o, n, v)
        (cache / f'{dump.name}.profile.json').write_text('{"_salt":"machine-v1"}')
        for fold, lost, parts, saved, want in (   # saved: the source's table count (None: not known yet); want: the loaded tables, or the refusal
                ('1', 0, [big, small, one], 3, kept), ('1', 0, [small, one, big], 3, kept), ('2', 0, [one, big, small], None, kept),
                ('1', 0, [section('LOG', 0), small, one], 3, {'log': None, 'a': '1'}), ('1', 0, [big, section('log', 6), one], 3, 'refused.*LOG / log.*skipData'),
                ('1', 1, [big, small, one], 3, 'load incomplete: 1 of 2'), ('1', 1, [big, small, one], None, 'load incomplete: 1 of 2'),
                ('1', 0, [big, small], 3, 'load incomplete: 1 of 3'), ('0', 0, [big, small, one], 3, {'LOG': '5', 'log': None, 'a': '1'}),
                ('0', 1, [big, small, one], 3, 'load incomplete: 2 of 3')):
            loaded.clear()
            srv.update(fold=fold, lost=lost)
            dump.write_text(''.join(parts) + end, encoding='utf-8', newline='\n')
            meta.unlink(missing_ok=True)
            if saved:
                meta.write_text(f'{{"tables":{saved}}}')
            if isinstance(want, str):
                with pytest.raises(RuntimeError, match=want):
                    list(ts.tenant_import('shop', 'src', 'neo', mask='personal'))
            else:
                out = list(ts.tenant_import('shop', 'src', 'neo', mask='personal'))
                assert loaded == want and out[-1].startswith(f'[shop] tenant neo imported: {len(want)} table(s)'), (fold, loaded, out)
                assert json.loads(meta.read_text())['tables'] == 3   # the dump's own count: the next target may not fold
            assert not list(cache.glob('*.load'))
        srv.update(fold='1', lost=0)
        for parts, refresh, want in (([small, one], True, '2 of 3'), (None, False, '2 of 3'), ([small, one, section('b', 2)], True, None), (None, False, None)):
            loaded.clear()   # a fresh dump saves the source's count: a rerun still refuses a short one, a refresh replaces the count
            srv['fresh'] = parts and ''.join(parts) + end
            with pytest.raises(RuntimeError, match=f'load incomplete: {want}') if want else contextlib.nullcontext():
                list(ts.tenant_import('shop', 'src', 'neo', mask='personal', refresh=refresh))
    monkeypatch.setattr(ts, 'get_tenant_list', lambda e: [{'name': 'Acme', 'registry': True, 'keep': None}, {'name': 'Kept', 'registry': True, 'keep': 'tenants.keep'}])
    monkeypatch.setattr(state, 'read_state', lambda e: {'leases': {}, 'holds': {}})
    monkeypatch.setattr(db, 'new_mark', lambda *a: 'm1')
    monkeypatch.setattr(db, 'test_smoke', lambda e: None)
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    with pytest.raises(RuntimeError, match='nope : no such tenant.*kept : kept'):
        list(ts.tenant_drop('shop', ['ACME', 'nope', 'kept']))
    with monkeypatch.context() as mp:   # no mark: nothing is deleted
        mp.setattr(db, 'new_mark', lambda *a: (_ for _ in ()).throw(RuntimeError('binlog off')))
        with pytest.raises(RuntimeError, match='nothing deleted: no mark to go back to .binlog off'):
            list(ts.tenant_drop('shop', ['ACME']))
        mp.setattr(state, 'read_state', lambda e, st=iter([{'leases': {}, 'holds': {}}, {'leases': {'a': {}}, 'holds': {}}]): next(st))
        with pytest.raises(RuntimeError, match='the env is in use'):   # a lease taken while the plans were made
            list(ts.tenant_drop('shop', ['ACME']))
        assert not gone and not [q for q in ran if 'DELETE FROM' in q]
    out = list(ts.tenant_drop('shop', ['ACME']))
    assert gone == ['DROP DATABASE IF EXISTS `Acme`'] and out[-1].startswith('[shop] tenant Acme dropped'), out
    from envy.lib import tenant_models as tm   # the column model's live tenants skip NULL (NOT IN with a NULL matches nothing)
    monkeypatch.setattr(tm, '_col_cfg', lambda e: {'table': 'adm.tenants', 'column': 'tenant'})
    monkeypatch.setattr(tm, 'get_tenant_column_tables', lambda e: ['orders'])
    monkeypatch.setattr(tm, 'clear_tenant_key_orphans', lambda e, steps, live, dry_run=False: live)
    assert tm._col_orphans({'e': 'shop'}).endswith('WHERE tenant IS NOT NULL')
    cfg['users'] = {'table': 'user'}   # a tenant whose schema is gone has no users of its own
    for no, ok in (('1049', True), ('1146', True), ('1045', False)):
        def gone_schema(e, q, *a):
            if q.startswith('SELECT DISTINCT `login`'):
                raise RuntimeError(f'ERROR {no} (42000) at line 1')
            return sql(e, q, *a)
        monkeypatch.setattr(ts, '_sql', gone_schema)
        with contextlib.nullcontext() if ok else pytest.raises(RuntimeError, match='a kept user could go'):
            assert 'user' not in [s['table'] for s in ts.get_tenant_plan('shop', 'Acme', ['Kept'])['steps']]
    del cfg['users']
    monkeypatch.setattr(ts, '_sql', sql)
    fks[:] = [[f't{i + 1}', 'pid', f't{i}', 'id', f'fk{i}'] for i in range(600)]
    cfg['table'] = 't0'
    with pytest.raises(RuntimeError, match='FK walk passed 500 steps'):
        ts.get_tenant_plan('shop', 'Acme', [])


def test_has_migrations_compares_the_moved_target_with_the_live_sha(monkeypatch):
    """A branch is compared with its target; a moved target with the sha live before it, else its migrations get no slices."""
    from envy.lib import code
    asked = []
    monkeypatch.setattr(code, '_git', lambda d, *a: asked.append(a[-1]) or types.SimpleNamespace(code=0, out='db/changelog/1_add.xml\n'))
    r = {'cfg': {'checkout': 'r'}, 'target': 'main'}
    assert code.has_migrations('r', 'main', 'b1') and code.release_migrates(r, 'old', 'new', [])
    assert not code.release_migrates(r, 'new', 'new', []) and not code.release_migrates(r, None, 'new', []) and code.release_migrates(r, 'new', 'new', [{'migrations': True}])
    assert asked == ['origin/main...b1', 'old...new']


@pytest.mark.real
@pytest.mark.parametrize('route', ['dir', 'cwd'])
def test_deploy_head_is_the_commit_of_the_callers_worktree(kit_env, monkeypatch, tmp_path, capsys, route):
    """HEAD of a detached worktree is that worktree's commit, never origin/HEAD (= main); its layer is no branch gone from origin."""
    from envy.lib import code, config, db, lane_standard, state, verbs
    d, _ = _repo(tmp_path, 'topic')
    git(d, 'remote', 'set-head', 'origin', 'main')
    wt = tmp_path / 'detached'
    git(d, 'worktree', 'add', '-q', '--detach', str(wt), 'main')
    (wt / 'c.txt').write_text('c', encoding='utf-8')
    git(wt, 'add', '-A')
    git(wt, 'commit', '-q', '-m', 'feat: detached work')
    sha, sent = git(wt, 'rev-parse', 'HEAD').stdout.strip(), []
    monkeypatch.setattr(config, 'env_repos', lambda e: {'r': {'name': 'r', 'cfg': {'checkout': str(d)}, 'wt': str(d), 'target': 'main'}})
    monkeypatch.setattr(lane_standard, 'get_doctor', lambda e: [])
    monkeypatch.setattr(state, 'touch_lease', lambda e, a: None)
    monkeypatch.setattr(state, 'AGENT', 'ag')
    monkeypatch.setattr(verbs.wt_pool, 'slot_foreign', lambda dd, a: None)
    monkeypatch.setattr(verbs, 'new_request', lambda e, q: sent.append(q) or 'q1')
    monkeypatch.setattr(verbs, 'wait_request', lambda e, i: None)
    monkeypatch.setattr(verbs, 'exit_request', lambda r: None)
    monkeypatch.chdir(wt)
    verbs._v_deploy({'e': 'e1', 'repo': [], **({'branch': None, 'dir_': str(wt)} if route == 'dir' else {'branch': 'HEAD', 'dir_': None})})
    assert sent[0]['shas'] == {'r': sha} and sent[0]['branch'] == 'detached/ag'
    assert code.resolve_ref(str(d), 'HEAD') is None and code.resolve_ref(str(d), 'HEAD~0') is None
    monkeypatch.setattr(state, 'read_state', lambda e: {'requests': [], 'release': {'repos': {'r': {'layers': [{'branch': 'detached/ag', 'agent': 'ag', 'sha': sha}]}}}})
    assert state.get_stale_layers('e1', dry_run=True) == []
    asked = []
    monkeypatch.setattr(code, 'has_migrations', lambda *a: asked.append(a[2]))
    verbs._v_migrations({'e': 'e1', **({'branch': None, 'dir_': str(wt)} if route == 'dir' else {'branch': 'HEAD', 'dir_': None})})
    assert asked == [sha]
    far, _ = _repo(tmp_path / 'far', 'topic')
    git(far, 'add', '-A')
    git(far, 'commit', '-q', '-m', 'feat: another repo')
    git(far, 'checkout', '-q', '--detach')
    for args, what in (({'branch': 'nosuch', 'dir_': None}, 'branch nosuch'), ({'branch': None, 'dir_': str(far)}, 'commit [0-9a-f]{9}')):
        with pytest.raises(RuntimeError, match=f'{what} not found in any repo of this env'):   # silence read as: no migrations
            verbs._v_migrations({'e': 'e1', **args})
    (wt / 'sub').mkdir()
    monkeypatch.setattr(code, 'has_migrations', lambda *a: True)
    monkeypatch.setattr(db, 'marks_on', lambda e: True)
    capsys.readouterr()
    verbs._v_deploy({'e': 'e1', 'repo': [], 'branch': None, 'dir_': f"{wt / 'sub'},{wt}"})   # two folders of one worktree: one commit
    assert sent[-1]['shas'] == {'r': sha} and f'migrations -Env e1 -Dir "{wt}"' in capsys.readouterr().out
    for verb, args, why in ((verbs._v_deploy, {'dir_': f'{wt},{d}'}, 'two commits'), (verbs._v_deploy, {'branch': 'HEAD', 'repo': ['r']}, 'leave out -Repo'),
                            (verbs._v_migrations, {'dir_': f'{wt},{d}'}, 'one -Dir per call'), (verbs._v_migrations, {'dir_': str(tmp_path)}, 'not a git worktree')):
        with pytest.raises(RuntimeError, match=why):
            verb({'e': 'e1', 'repo': [], 'branch': None, 'dir_': None, **args})
    monkeypatch.setattr(state, 'AGENT', 'main')
    with pytest.raises(RuntimeError, match='needs -Agent'):
        verbs._v_deploy({'e': 'e1', 'repo': [], 'branch': None, 'dir_': str(wt)})


@pytest.mark.parametrize('label', [False, True])
@pytest.mark.parametrize('env, lane, ok', [('shop-b', 1, False), ('shop-a', 2, False), ('shop2', 1, False), ('shop-b', 2, True), ('shop2', 2, True), ('shop', 2, True), ('SHOP', 2, True)])
def test_env_and_lane_naming_different_envs_are_refused(monkeypatch, env, lane, ok, label):
    """-Env <lane id> with another lane's -Lane stops before a lane is picked; -Env <group> -Lane <k> still pins lane k."""
    from envy.lib import config, lane_standard, shared_builds, verbs
    cfg = {'shop-a': {'group': 'shop', 'lane': 1}, 'shop-b': {'group': 'shop', 'lane': 2}}
    monkeypatch.setattr(config, 'le', lambda: {'envs': cfg})
    monkeypatch.setattr(config, 'env_names', lambda: list(cfg))
    monkeypatch.setattr(config, 'ENV_ALIAS', {'shop': 'shop-a', 'SHOP': 'shop-a', 'shop2': 'shop-b'})
    if label:   # laneIds nn: the label lookup turns the group name into lane 1's id
        monkeypatch.setattr(verbs, '_from_lane_label', lambda n: 'shop-a' if n.lower() == 'shop' else n)
    monkeypatch.setattr(config, 'load_adapters', lambda: None)
    monkeypatch.setattr(lane_standard, 'test_port_clash', lambda: [])

    def picked(e, agent, k, *a, **kw):
        raise RuntimeError(f'picked {config.lane_names(e)[k - 1]}')
    monkeypatch.setattr(shared_builds, 'select_lane', picked)
    with pytest.raises(cli.Stop, match='picked shop-b' if ok else 'shop-a.*shop-b|shop-b.*shop-a'):
        verbs.localenv('use', env_name=env, lane=lane, agent='ag')

    def unpinned(*a, named=False, **kw):
        raise RuntimeError(f'named {named}')
    monkeypatch.setattr(shared_builds, 'select_lane', unpinned)
    if env.lower() in ('shop', 'shop-a'):   # without -Lane: the group picks a lane, lane 1's id stays on it
        with pytest.raises(cli.Stop, match=f"named {env == 'shop-a'}"):
            verbs.localenv('use', env_name=env, agent='ag')


def test_structure_compare_skips_the_system_tablespace():
    """A restored table compares equal when only the system tablespace clause or the counter differs; another tablespace or a column does not."""
    from envy.adapters.db_flashback import norm_create
    t = 'CREATE TABLE `a` (\n  `id` bigint NOT NULL\n){} ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4'
    old = norm_create(t.format(''))
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_system` */').replace('=7', '=9')) == old
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_file_per_table` */')) != old and norm_create(t.format('').replace(' NOT NULL', '')) != old


def test_mask_salt(tmp_path, monkeypatch):
    """db_flashback mask: with no profile salt every run on a machine uses one random salt from the state folder; a profile salt wins."""
    from envy.adapters import db_mask as fb
    monkeypatch.setattr(fb, 'kit_path', lambda name, create=False: str(tmp_path))
    a = fb.machine_salt()
    assert len(a) == 32 and fb.machine_salt() == a and fb.Masker({}).salt == a and fb.Masker({'salt': 'org'}).salt == b'org'
    assert not list(tmp_path.glob('*.part'))
    (tmp_path / 'mask-salt').write_text('')   # an empty salt is refused, never used
    with pytest.raises(RuntimeError, match='is empty'):
        fb.machine_salt()
    from envy.lib import tenant_schema as ts   # a saved dump masked under another salt mode (the old public one) is never reused
    (tmp_path / 'old.sql.profile.json').write_text('{"extends":"personal"}')
    (tmp_path / 'new.sql.profile.json').write_text('{"_salt":"machine-v1"}')
    assert not ts.same_salt(str(tmp_path / 'old.sql'), 'machine-v1') and ts.same_salt(str(tmp_path / 'new.sql'), 'machine-v1')


def test_mask_names_stay_on_db_flashback():
    """The mask verb moved to db_mask.py: every moved name still resolves on db_flashback, as the same object."""
    from envy.adapters import db_flashback, db_mask
    assert all(getattr(db_flashback, n) is getattr(db_mask, n) for n in db_flashback._MOVED['db_mask'])


def test_status_and_envs_name_only_what_differs(monkeypatch, capsys):
    """status: a failed and the last two results, expired marks as a count with the verb that lists them; envs: a lane like lane 1 prints its ports only."""
    from envy.lib import config, verbs
    o = {k: None for k in ('releasedAt', 'train', 'halfRestored', 'trainDead', 'lanesOpen', 'queue', 'due', 'leases', 'holds', 'seed')}
    o.update(release=3, loop='stopped', keepFree='10 GB', lastUsed='never', services=[], repos=[],
             recent=['a: deploy x -> failed', *(f'a: deploy r{i} -> live' for i in range(4)), 'layer l1', 'layer l2'],
             marks={'count': 2, 'newest': 'm2', 'baseline': None, 'binlogDays': 30, 'expired': ['m0', 'm1']})
    out = '\n'.join(verbs._status_text('shop', o, ''))
    assert 'recent: a: deploy x -> failed; a: deploy r2 -> live; a: deploy r3 -> live; layer l2; 3 more: status -Env shop -Json' in out
    assert 'expired 2: envy.py mark -Env shop' in out and 'm0' not in out
    svcs = lambda port, **k: [{'name': 'api', 'repo': 'java', 'dir': 'api', 'port': port, **k}]
    rows = {'shop': svcs(8443), 'shop2': svcs(8543), 'shop3': svcs(8643, hot=True)}
    monkeypatch.setattr(config, 'env_names', lambda: list(rows))
    monkeypatch.setattr(config, 'lane_names', lambda n: list(rows))
    monkeypatch.setattr(config, 'get_env_cfg', lambda n: {'lane': list(rows).index(n) + 1})
    monkeypatch.setattr(config, 'env_services', rows.get)
    verbs._v_envs({'json_': False})
    out = capsys.readouterr().out
    assert 'as shop, ports: api :8543' in out and out.count('java/api') == 2 and '8643  hot' in out   # a lane that differs is printed whole


def test_healths_asks_every_service_side_by_side(monkeypatch):
    """The services of several envs are asked together, each answer under its own (env, service)."""
    import threading
    from envy.lib import config, procs
    both = threading.Barrier(4, timeout=20)   # all four must be under way together
    monkeypatch.setattr(config, 'env_services', lambda e: [{'name': 'api'}, {'name': 'db'}])
    monkeypatch.setattr(procs, 'get_port_pids', lambda p: [])
    monkeypatch.setattr(procs, 'healthy', lambda e, s: both.wait() >= 0 and (e, s['name']) != ('b', 'db'))
    assert procs.healths(['a', 'b']) == {('a', 'api'): True, ('a', 'db'): True, ('b', 'api'): True, ('b', 'db'): False}
