"""envy (essential): leases and prune, procs (params, stop wait, loop chores), daemon restore order, verbs seed / down / restart,
db search timeouts, sql -Fix and teardown refusals, tenant plan / clone / drop and restore.after orphans, cleanup roots, mask salt;
config merge and lane ports, log tails, cleanup's read-only SQL check.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area envy. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp
import types

import pytest

from _kit import paths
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
                                   ('describe t', True), ('select 1 into outfile x', False), ('kill 5', False)])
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


def test_tenant_plan_clone_and_drop(monkeypatch):
    """tenant_schema on a stub registry (tenant <- site.tenant_id): the plan walks the FK; the clone inserts the tenant row first and
    maps site.tenant_id to its new id; drop refuses unknown and kept names and drops the listed spelling; an FK walk past its bound refuses."""
    from envy.lib import config, db, state, tenant_schema as ts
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
    monkeypatch.setattr(ts, 'get_tenant_list', lambda e: [{'name': 'Acme', 'registry': True, 'keep': None}, {'name': 'Kept', 'registry': True, 'keep': 'tenants.keep'}])
    monkeypatch.setattr(state, 'read_state', lambda e: {'leases': {}, 'holds': {}})
    monkeypatch.setattr(db, 'new_mark', lambda *a: 'm1')
    monkeypatch.setattr(db, 'test_smoke', lambda e: None)
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    with pytest.raises(RuntimeError, match='nope : no such tenant.*kept : kept'):
        list(ts.tenant_drop('shop', ['ACME', 'nope', 'kept']))
    out = list(ts.tenant_drop('shop', ['ACME']))
    assert gone == ['DROP DATABASE IF EXISTS `Acme`'] and out[-1].startswith('[shop] tenant Acme dropped'), out
    from envy.lib import tenant_models as tm   # the column model's live tenants skip NULL (NOT IN with a NULL matches nothing)
    monkeypatch.setattr(tm, '_col_cfg', lambda e: {'table': 'adm.tenants', 'column': 'tenant'})
    monkeypatch.setattr(tm, 'get_tenant_column_tables', lambda e: ['orders'])
    monkeypatch.setattr(tm, 'clear_tenant_key_orphans', lambda e, steps, live, dry_run=False: live)
    assert tm._col_orphans({'e': 'shop'}).endswith('WHERE tenant IS NOT NULL')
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
