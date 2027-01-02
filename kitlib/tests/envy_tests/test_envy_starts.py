"""envy starts and releases: a start called off, the lane a release ends, a late git, a silent service in the smoke check, a start
that died, healths side by side, the build before a dead switch-over, no old lane id in the code. Usage: python -X utf8 kitlib/tests/kit_tests.py --area envy-starts. Exit codes: pytest's (0 pass, 1 a test failed)."""
import glob
import os.path as osp
import re
import types

import pytest

from _kit import paths
from conftest import SRC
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


def test_restart_of_the_previous_artifact(monkeypatch, tmp_path):
    """A rolled-back service whose old copy exists: its state row names that copy and release, though the start fails; its worktree goes back too."""
    from envy.lib import daemon
    log, old, st = [], tmp_path / 'old', {'services': {'a': {'release': 2, 'artifact': 'new'}}}
    old.write_text('')
    monkeypatch.setattr(daemon, 'code', types.SimpleNamespace(sync_repo=lambda e, r, ls, **k: log.append('sync ' + ','.join(ls))))
    monkeypatch.setattr(daemon, 'state', types.SimpleNamespace(update_state=lambda e, f: f(st)))

    def start(*a):
        log.append('start')
        raise RuntimeError('busy')
    monkeypatch.setattr(daemon, 'procs', types.SimpleNamespace(start_svc=start))
    c = types.SimpleNamespace(e='x', notes=[], prev_svc={'a': {'release': 1, 'artifact': str(old)}}, env_repos={'a': {}}, cur={'a': ['b0']}, st={})
    daemon._train_restart_previous(c, 'a', [{'name': 'a', 'artifact': True}])
    assert st['services']['a'] == {'release': 1, 'artifact': str(old)} and log == ['start', 'sync b0']


def test_release_notes_what_a_restore_left(monkeypatch):
    """The train's restore notes the plan's warnings and the scopes gone; a kept release mark that lost a schema is named before its migrations."""
    from envy.lib import daemon, db, procs, shared_builds, state
    st = _mem_state(monkeypatch, state, {'marks': [{'name': 'release-3', 'ran': 1, 'lost': ['kt_a']}]})
    c = types.SimpleNamespace(e='shop', new_n=3, notes=[], st2=st, repo_out={}, mig_repos=[], rel_mark='release-3', flag={}, block=[], affected=[])
    monkeypatch.setattr(db, 'new_mark', lambda *a, **k: 'release-3')
    daemon._train_release_mark(c)
    assert 'no longer holds kt_a' in c.notes[0]
    monkeypatch.setattr(db, 'get_mark_scopes', lambda e, m: ['adm'])
    monkeypatch.setattr(db, 'SCOPE_WARN', ['scope(s) ten_b gone'])
    monkeypatch.setattr(db, 'restore_db', lambda *a: None)
    monkeypatch.setattr(shared_builds, 'get_restore_plan', lambda *a: {'warnings': ['VIEW:adm.v left as it is now']})
    daemon._train_restore_mark(c, [])
    assert c.notes[-2:] == ['scope(s) ten_b gone', 'VIEW:adm.v left as it is now'] and not st.get('halfRestored')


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


def test_healths_asks_every_service_side_by_side(monkeypatch):
    """The services of several envs are asked together, each answer under its own (env, service)."""
    import threading
    from envy.lib import config, procs
    both = threading.Barrier(4, timeout=20)   # all four must be under way together
    monkeypatch.setattr(config, 'env_services', lambda e: [{'name': 'api'}, {'name': 'db'}])
    monkeypatch.setattr(procs, 'get_port_pids', lambda p: [])
    monkeypatch.setattr(procs, 'healthy', lambda e, s: both.wait() >= 0 and (e, s['name']) != ('b', 'db'))
    assert procs.healths(['a', 'b']) == {('a', 'api'): True, ('a', 'db'): True, ('b', 'api'): True, ('b', 'db'): False}


def test_a_start_that_died_is_down(kit_env):
    """prune: 'starting' with no live process for a minute is down (never idle-stopped or watched for ever); a fresh one stays."""
    from envy.lib import state
    st = {'leases': {}, 'holds': {}, 'requests': [], 'services': {'api': {'status': 'starting', 'pid': 0, 'startedAt': '2026-01-01T00:00:00Z'},
                                                                  'web': {'status': 'starting', 'pid': 0, 'startedAt': paths.kit_stamp()}}}
    state.prune(st, 'shop')
    assert [v['status'] for v in st['services'].values()] == ['down', 'starting']


@pytest.mark.parametrize('late', ['branch', 'merge', 'slow', 'file', ''])
def test_a_late_git_answer_keeps_the_layer(monkeypatch, late):
    """sync_repo: a lookup or a merge without a clear answer stops the release (a roll back goes on); 'gone' needs origin's word, 'conflicts' a file."""
    from envy.lib import code
    ran = []

    def git(d, *a, timeout=0):
        ran.append(a[0])
        out = lambda c, o='', err='': types.SimpleNamespace(code=c, out=o, err=err, timed_out=False)
        if a[0] == 'cat-file':
            return out(0 if late in ('merge', 'slow', 'file') else 1)
        if a[0] == 'ls-remote':
            return out(128 if late else 2)
        if 'merge' in a and '--no-ff' in a:
            if late == 'slow':
                return types.SimpleNamespace(code=-1, out='', err='', timed_out=True)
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
    if late == 'file':   # a lane resync: wt_pool keeps the lane for 'conflicts'
        assert code.sync_repo(*args, no_fetch=True, keep_running=True)['dropped'][0]['why'].startswith('conflicts')
    elif late:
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

        def no_answer(d, *a):
            if a[0] == 'status':
                raise RuntimeError('git status: no answer')
        monkeypatch.setattr(code, 'g', no_answer)
        with pytest.raises(RuntimeError, match='no answer'):   # never read as a clean worktree
            code.sync_repo(*args)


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


class _Stopped(Exception):
    """A service was asked to stop."""


@pytest.mark.parametrize('route', ['restart', 'restore', 'import'])
def test_a_silent_service_is_stopped_first(monkeypatch, route):
    """restart, a restore and a tenant import stop a service that runs but gives no answer, never go on beside it."""
    from envy.lib import config, daemon, procs, state, tenant_models as tm, verbs
    st = _mem_state(monkeypatch, state, {'services': {'api': {'status': 'up', 'pid': 1}}, 'leases': {}, 'holds': {}, 'release': {'n': 1, 'repos': {}}, 'requests': []})

    def stop(e, s, why):
        raise _Stopped(s['name'])

    def beside(e):
        raise AssertionError('went on beside the running service')
    for o, n, f in ((config, 'env_services', lambda e: [{'name': 'api', 'repo': 'r'}]), (config, 'managed', lambda s: True), (config, 'closure', lambda e, n: n), (config, 'env_repos', lambda e: {}),
                    (config, 'get_env_cfg', lambda e: {'tenants': {'import': {'restart': ['api']}}}), (state, 'owned', lambda x, tag='': bool((x or {}).get('pid'))), (state, 'db_hold', lambda e, n: None),
                    (procs, 'healthy', lambda e, s: False), (procs, 'stop_svc', stop), (procs, 'ensure_db_up', lambda *a: None), (daemon, 'phase', lambda *a: None),
                    (daemon, '_tree_stopped', lambda: []), (daemon.db, 'find_mark', lambda *a: {'name': 'm1'}), (daemon.db, 'restore_db', lambda *a, **k: beside('shop')),
                    (daemon.shared_builds, 'get_restore_plan', lambda *a: {}), (config, 'event', lambda *a: beside('shop')), (tm, 'tenant_model', lambda *a: []), (verbs, 'ensure_loop', beside)):
        monkeypatch.setattr(o, n, f)
    call = {'restart': lambda: verbs._v_restart({'e': 'shop', 'services': ['api']}), 'restore': lambda: daemon.run_restore(st, {'id': 'r1', 'schemas': ['t1']}),
            'import': lambda: tm._import_migrate({'as': 't1'}, 'shop', False)}[route]
    monkeypatch.setattr(daemon, 'E', 'shop', raising=False)
    monkeypatch.setattr(daemon, 'TRAIN', 't1', raising=False)
    with pytest.raises(_Stopped, match='api'):
        call()


def test_a_restore_whose_code_does_not_merge_goes_back(monkeypatch):
    """run_restore: a git error on the mark's code refuses the restore and puts the worktree on the live commit again."""
    from envy.lib import daemon
    synced, out = [], {}

    def sync(e, r, layers, no_fetch=False, base=None):
        synced.append(base)
        if base == 'marksha':
            raise RuntimeError('index.lock')
    for o, n, f in ((daemon, 'phase', lambda *a: None), (daemon, 'record_train', lambda t: out.update(t['results'], changed=list(t['repo_out']))), (daemon.code, 'sync_repo', sync),
                    (daemon.config, 'env_repos', lambda e: {'web': {}}), (daemon.config, 'env_services', lambda e: []), (daemon.procs, 'ensure_db_up', lambda *a: None),
                    (daemon.shared_builds, 'get_restore_plan', lambda *a: {}), (daemon.db, 'find_mark', lambda *a: {'name': 'm1', 'repos': {'web': {'targetSha': 'marksha'}}})):
        monkeypatch.setattr(o, n, f)
    monkeypatch.setattr(daemon, 'E', 'shop', raising=False)
    monkeypatch.setattr(daemon, 'TRAIN', 't1', raising=False)
    daemon.run_restore({'leases': {}, 'release': {'n': 1, 'repos': {'web': {'targetSha': 'livesha', 'layers': []}}}}, {'id': 'r1', 'schemas': ['t1']})
    assert synced == ['marksha', 'livesha'] and out['changed'] == []
    assert out['r1']['outcome'] == 'refused' and 'not merged in web: index.lock' in out['r1']['message']


@pytest.mark.parametrize('case', ['before-launch', 'down-while-starting', 'crash'])
def test_a_start_is_called_off_until_it_is_up(monkeypatch, tmp_path, case):
    """start_svc_once: nobody needs it before the launch -> no launch; a down stops it while it starts -> called off; a crash alone is a failed start."""
    from envy.lib import config, lane_standard, procs, shared_builds as sb, state
    st = _mem_state(monkeypatch, state, {'services': {'api': {'status': 'down'}}, 'leases': {'a': 1}})
    launched, events = [], []

    def needed():
        if not st['leases']:
            raise procs.NotNeeded('off')

    def stop(e, s, why):
        st['services']['api'] = {'status': 'down'}

    def launch(*a):
        launched.append(1)
        if case == 'down-while-starting':
            st['leases'].clear()
        return 0
    lock = types.SimpleNamespace(acquire=lambda sec: True, release=lambda: None, close=lambda: None)
    for o, n, f in ((lane_standard, 'resolve_svc_dir', lambda e, s: str(tmp_path)), (config, 'start_cmd', lambda *a: 'run'), (config, 'log_file', lambda e, n: str(tmp_path / n)),
                    (config, 'event', lambda e, kind, *a: events.append(kind)), (config, 'save_fail_log', lambda *a: ''), (procs.kitlib, 'NamedLock', lambda *a: lock),
                    (sb, 'wait_room', lambda *a: st['leases'].clear() if case == 'before-launch' else None), (procs, 'test_room', lambda *a: True), (procs, 'healthy', lambda e, s: False),
                    (procs, 'start_pwsh', launch), (procs, 'stop_svc', stop), (state, 'alive', lambda p: False), (state, 'p_start', lambda p: '')):
        monkeypatch.setattr(o, n, f)
    with pytest.raises(RuntimeError) as ex:
        procs.start_svc_once('shop', {'name': 'api', 'startMinutes': 1}, 1, '', needed=needed)
    assert isinstance(ex.value, procs.NotNeeded) == (case != 'crash') and bool(launched) == (case != 'before-launch')
    assert (st['services']['api']['status'], events) == (('failed', ['start-failed']) if case == 'crash' else ('down', []))


@pytest.mark.parametrize('held', [False, True])
def test_a_wait_for_a_dependency_is_called_off(monkeypatch, held):
    """wait_deps: the dependency it starts itself is down, not failed, when the start is called off; the wait for another worker's start ends too."""
    from envy.lib import config, procs, state
    st = _mem_state(monkeypatch, state, {'services': {'mysql': {'status': 'starting' if held else 'down'}}, 'release': {'n': 1}, 'leases': {'a': 1}})

    def needed():
        if not st['leases']:
            raise procs.NotNeeded('off')

    def once(e, s, *a, latest, needed):
        st['leases'].clear()
        needed()

    def poll(sec):
        assert st['leases'], 'still waits for a service nobody needs'
        st['leases'].clear()
    for o, n, f in ((config, 'svc', lambda e, n: {'name': n}), (config, 'managed', lambda s: True), (config, 'event', lambda *a: None), (procs, 'healthy', lambda e, s: False),
                    (state, 'owned', lambda x, tag='': held), (procs, 'start_svc_once', once), (procs, '_poll', poll)):
        monkeypatch.setattr(o, n, f)
    with pytest.raises(procs.NotNeeded):
        procs.wait_deps('shop', {'name': 'api', 'dependsOn': ['mysql']}, needed)
    assert st['services']['mysql']['status'] == ('starting' if held else 'down')


def test_status_and_layer_log_name_what_happened(monkeypatch):
    """A service that runs without an answer is 'not answering', never 'down'; only files in conflict log a layer's end as a conflict."""
    from envy.lib import config, db_presets, procs, shared_builds as sb, state, verbs
    _mem_state(monkeypatch, state, {'services': {'api': {'status': 'up', 'pid': 1}, 'web': {'status': 'down'}}, 'leases': {}, 'holds': {}, 'release': {'n': 1, 'repos': {}}, 'releases': [], 'requests': [],
                                    'notices': {}})
    for o, n, f in ((config, 'env_services', lambda e: [{'name': 'api'}, {'name': 'web'}]), (config, 'managed', lambda s: True), (config, 'get_env_cfg', lambda e: {}),
                    (state, 'state_file', lambda e: ''), (state, 'owned', lambda x, tag='': bool((x or {}).get('pid'))), (state, 'get_layer_drops', lambda e: []), (verbs.os_, 'proc_snap', lambda: {'procs': {}}),
                    (verbs.leases, 'lease_last', lambda: {}), (procs, 'healths', lambda names: {('shop', 'api'): False, ('shop', 'web'): False}), (procs, 'svc_pids', lambda *a: [1]),
                    (procs, 'grace_min', lambda *a: 1), (procs, 'get_keep_free', lambda: {}), (db_presets, 'get_db_engine', lambda e: {}), (sb, 'get_lanes_open', lambda e: None)):
        monkeypatch.setattr(o, n, f)
    assert [s['state'] for s in verbs.show_status('shop', True)['services']] == ['not answering', 'down']
    logged = []
    monkeypatch.setattr(state.leases, 'write_lease_log', lambda *a: logged.append(a[-1]))
    state.write_layer_log('shop', 'web', [{'branch': 'b1'}, {'branch': 'b2'}], [], [], {'web|b1': 'conflicts with main: a.txt', 'web|b2': 'merge failed, no file in conflict: x'})
    assert [w.split(':')[0] for w in logged] == ['conflict', 'left']


def test_a_second_use_keeps_the_owners_end(monkeypatch):
    from envy.lib import config, state, verbs
    end = '2999-01-01T00:00:00Z'
    st = _mem_state(monkeypatch, state, {'services': {}, 'leases': {'ag': {'agent': 'ag', 'services': ['api'], 'owner': True, 'until': end}}, 'holds': {}, 'release': {'n': 1}, 'requests': []})
    for o, n, f in ((state, 'AGENT', 'ag'), (state, 'wake_deferred', lambda *a, **k: None), (config, 'closure', lambda e, n: n), (config, 'svc', lambda e, n: {'name': n}), (config, 'event', lambda *a: None),
                    (verbs, '_qa_refusal', lambda *a: None), (verbs, 'ensure_loop', lambda e: None), (verbs, 'wait_up', lambda *a: True), (verbs, 'show_status', lambda *a: '')):
        monkeypatch.setattr(o, n, f)
    verbs._v_use({'e': 'shop', 'services': ['web'], 'all_services': False, 'minutes': 0, 'owner': False, 'session': '', 'note': ''})
    assert (st['leases']['ag'].get('owner'), st['leases']['ag'].get('until')) == (True, end) and st['leases']['ag']['services'] == ['api', 'web']


def test_a_roll_back_forgets_the_kept_build(monkeypatch):
    from envy.lib import daemon, state
    st = _mem_state(monkeypatch, state, {'services': {}, 'prevSvc': {'api': {'release': 1}, 'web': {'release': 1}}})
    monkeypatch.setattr(daemon.code, 'sync_repo', lambda *a, **k: None)
    monkeypatch.setattr(daemon.code, 'build_repo', lambda *a: '')
    monkeypatch.setattr(daemon.procs, 'start_svc', lambda *a: None)
    c = types.SimpleNamespace(e='shop', notes=[], prev_svc={'api': {'release': 1}}, env_repos={'api': {}}, cur={'api': []}, st={})
    daemon._train_restart_previous(c, 'api', [{'name': 'api'}])
    assert st['prevSvc'] == {'web': {'release': 1}} and not c.notes


def test_drop_cascade_names_the_table_and_a_missing_build_input_warns(monkeypatch, tmp_path):   # N99 N403
    from envy.adapters import db_flashback as fb
    assert [d['table'] for d in fb.ddl_of('DROP TABLE a.x CASCADE', 'a')] == ['x']
    assert [d['table'] for d in fb.ddl_of('DROP TABLE x, y RESTRICT', 'a')] == ['x', 'y']
    from envy.lib import shared_builds as sb
    said = []
    monkeypatch.setattr(sb.kitlib, 'warn', said.append)
    monkeypatch.setattr(sb, '_git1', lambda wt, *a: '' if a[-1].endswith(':gone') else 'abc')
    monkeypatch.setattr(sb, '_git', lambda wt, *a: [])
    sb.get_inputs_hash(str(tmp_path), 'HEAD', ['src', 'gone'])
    assert 'gone' in ' '.join(said)


def test_a_merged_column_keeps_its_values_and_a_masked_address_fits(tmp_path):   # N328 N329
    from envy.adapters import db_flashback as fb
    want = [{'table': 'person', 'kind': 'column', 'columns': ['first', 'last']}]
    for name, text in (('m.xml', '<mergeColumns tableName="person" column1Name="first" column2Name="last" finalColumnName="full"/>'),
                       ('m.json', '{"changeSet": {"changes": [{"mergeColumns": {"tableName": "person", "column1Name": "first", "column2Name": "last", "finalColumnName": "full"}}]}}')):
        (tmp_path / name).write_text(text, encoding='utf-8')
        got = fb.touched_cmd(types.SimpleNamespace(files=str(tmp_path / name)))['items']
        assert [{k: x[k] for k in want[0]} for x in got] == want, name
    from envy.adapters.db_mask import Masker
    m = Masker({'salt': 's'})
    m.table('t', ['CREATE TABLE `t` (', '  `mail` varchar(8),'])
    assert len(m.insert("INSERT INTO `t` VALUES ('a@b.co');").split("'")[1]) == 8
    assert len(m.cell("'a@b.co'", None, 8)) == 10   # the scan cuts to the column too: 8 characters and 2 quotes


def test_two_task_runs_hold_two_leases_and_wait_gives_up_as_use_does(monkeypatch):   # N371 N583
    from envy.lib import verbs
    again = [paths.kit_stamp()] * 3
    monkeypatch.setattr(verbs.config, 'svc', lambda e, n: {'name': n})
    monkeypatch.setattr(verbs.lane_standard, 'get_svc_config_error', lambda e, s: now[0])
    now = ['api: config: no port']
    gave = lambda sv: verbs._gave_up('shop', 'api', {'status': 'failed', **sv})
    assert not gave({'restarts': again[:1], 'why': 'exit 1'}) and gave({'restarts': again}) and gave({'why': 'api: config: no port'})
    now[0] = ''   # the config was fixed: the loop starts it again
    assert not gave({'why': 'api: config: no port'})
    assert verbs._task_key('a') != verbs._task_key('a', 1) and verbs._task_key('a', 1).startswith('a/task')


def test_a_refresh_for_the_same_services_is_not_queued_again_at_once(monkeypatch):   # N370
    from envy.lib import daemon
    st = {'requests': [], 'train': None}
    monkeypatch.setattr(daemon.state, 'update_state', lambda e, ch: ch(st))
    monkeypatch.setattr(daemon, 'say', lambda *a: None)
    for names in (['api'], ['api']):
        daemon._loop_queue_refresh('shop', st, names)
        st['requests'] = [dict(r, status='done') for r in st['requests']]
    assert len(st['requests']) == 1
    daemon._loop_queue_refresh('shop', st, ['api', 'web'])
    assert len(st['requests']) == 2


def test_the_idle_stop_spares_a_service_taken_meanwhile_and_the_tick_names_what_needs_a_build(monkeypatch):   # N372 N370
    from envy.lib import daemon
    svc, st, stopped, queued = {'name': 'api'}, {'leases': {}, 'holds': {}}, [], []
    for o, n, v in ((daemon.state, 'read_state', lambda e: st), (daemon.state, 'get_idle_block', lambda s, e: []), (daemon.state, 'idle_why', lambda g, p: 'idle'),
                    (daemon.state, 'get_idle_services', lambda e, s, need, block, p: [] if 'api' in block or stopped else [svc]),
                    (daemon.config, 'closure', lambda e, names: list(names)), (daemon.procs, 'grace_min', lambda e, s: 5),
                    (daemon.procs, 'stop_svc', lambda e, s, why: stopped.append(s['name'])), (daemon, 'say', lambda *a: None)):
        monkeypatch.setattr(o, n, v)
    st['leases'] = {'a': {'services': ['api']}}   # given out after the look was taken
    daemon._loop_stop_idle('shop', st, {}, '')
    assert stopped == []
    st['leases'] = {}
    daemon._loop_stop_idle('shop', st, {}, '')
    assert stopped == ['api']
    st.update(train=None, requests=[])
    for n, v in (('_loop_beat', lambda *a: None), ('_loop_train', lambda e, s: s), ('_loop_demand', lambda e, lp, s: s), ('_loop_need', lambda *a: ({}, [])),
                 ('_loop_stop_idle', lambda *a: st), ('_loop_start_needed', lambda *a: (st, ['web'])), ('_loop_queue_refresh', lambda e, s, names=(): queued.append(names)),
                 ('_cfg_readable', lambda: False)):
        monkeypatch.setattr(daemon, n, v)
    monkeypatch.setattr(daemon.procs, 'get_loop_stamp', lambda: 'x')
    monkeypatch.setattr(daemon.procs, 'pressure', lambda: '')
    monkeypatch.setattr(daemon.procs, 'db_chores', lambda *a: [])
    monkeypatch.setattr(daemon.config, 'env_services', lambda e: [])
    st['leases'] = {'a': {}}
    daemon._loop_tick('shop', types.SimpleNamespace(cfg_at='x', chore_at={}, starters={}, idle_at=None, pid=1))
    assert queued == [['web']]


def test_a_killed_task_runs_lease_and_an_expired_snapshot_marks_folder_go(monkeypatch, tmp_path):   # N371 N374
    from envy.lib import code, db_presets, verbs
    st = {'leases': {'a/task/0': {}, 'b/task/0': {}}, 'train': None, 'release': {}, 'marks': [{'name': 'old', 'pos': 'kitsnap1:0'}, {'name': 'snaps', 'pos': 'kitsnap1:0'}]}
    seen = []
    for o, n, v in ((verbs.state, 'AGENT', 'a'), (verbs.state, 'prune', lambda x, e: None), (verbs.state, 'wake_deferred', lambda *a, **k: None),
                    (verbs.state, 'read_state', lambda e: st), (verbs.state, 'update_state', lambda e, f: (f(st), seen.append(sorted(st['leases'])))),
                    (verbs.config, 'get_env_cfg', lambda e: {'tasks': {'t': {'cmd': 'x'}}}), (verbs.config, 'repo_of', lambda e, t: 'r'),
                    (verbs.config, 'env_repos', lambda e: {'r': {'wt': str(tmp_path)}}), (code, 'mig_root', lambda e: str(tmp_path)),
                    (db_presets, 'get_db_engine', lambda e: {'binlogs': len}), (db_presets, 'db_engine', lambda *a: [])):
        monkeypatch.setattr(o, n, v)
    with pytest.raises(RuntimeError, match='no env worktree'):
        verbs._v_task({'e': 'shop', 'task': 't', 'session': ''})
    assert seen[0] == sorted([verbs._task_key('a'), 'b/task/0']), seen   # the killed run's own lease went, another agent's stays
    for n in ('old', 'snaps'):
        (tmp_path / n).mkdir()
    db_presets.update_snap_marks('shop')
    assert [p.name for p in tmp_path.iterdir()] == ['snaps']   # it holds every mark's snapshot files


def test_a_text_keep_free_falls_to_the_next_source(monkeypatch):
    from envy.lib import procs
    monkeypatch.setenv('CLAUDE_GATE_KEEP_FREE_GB', 'six')
    monkeypatch.setattr(procs.kc, 'setting', lambda k, d=None, *a: {'localEnv.keepFreeGB': 'six', 'gate.keepFreeGB': 7}.get(k, d))
    assert procs.get_keep_free() == {'gb': 7.0, 'why': 'fixed (keepFreeGB)'}


def test_client_traffic_keeps_no_lease_a_train_waits_on(monkeypatch):
    from envy.lib import daemon
    st = {'leases': {'main': {'services': ['api']}, 'ag': {'services': ['web']}}, 'train': {'blockServices': ['api']}, 'services': {n: {'status': 'up'} for n in ('api', 'web')}}
    monkeypatch.setattr(daemon.config, 'env_services', lambda e: [{'name': 'api'}, {'name': 'web'}])
    monkeypatch.setattr(daemon.config, 'managed', lambda s: True)
    monkeypatch.setattr(daemon.config, 'closure', lambda e, names: names)
    monkeypatch.setattr(daemon.os_, 'proc_snap', dict)
    monkeypatch.setattr(daemon.procs, 'svc_pids', lambda *a: [])
    monkeypatch.setattr(daemon, '_loop_sample', lambda e, lp, st, s, snap, pids, used: used.update({s['name']: 1}))
    monkeypatch.setattr(daemon.state, 'update_state', lambda e, ch: ch(st))
    monkeypatch.setattr(daemon.state, 'read_state', lambda e: st)
    daemon._loop_demand('shop', types.SimpleNamespace(tick=1, client_need={}), st)
    assert st['leases']['ag'].get('lastUse') and 'lastUse' not in st['leases']['main']


def test_restore_asks_who_calls_and_wait_finds_the_env(monkeypatch):
    """restore: the callers of sql -Fix only (-DryRun: anyone); wait without -Env finds the env that holds the request id."""
    from envy.lib import config, db, state, verbs
    monkeypatch.setattr(db, 'marks_on', lambda e: False)
    for who, dry, want in (('devy-web', False, 'restore refused'), ('devy-web', True, 'needs marks'), ('datay-1', False, 'needs marks'), ('main', False, 'needs marks')):
        monkeypatch.setattr(state, 'AGENT', who)
        with pytest.raises(RuntimeError, match=want):
            verbs._v_restore({'e': 'shop', 'dry_run': dry})
    asked = []
    monkeypatch.setattr(config, 'env_names', lambda: ['a', 'b'])
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: {'group': 'g'})
    monkeypatch.setattr(state, 'read_state', lambda e: {'requests': [{'id': 'r1'}] if e == 'b' else [], 'leases': {}})
    monkeypatch.setitem(verbs._VERB_FNS, 'wait', lambda p: asked.append(p['e']))
    verbs.localenv('wait', id_='r1', agent='devy-web')
    assert asked == ['b']


def test_use_and_up_say_when_a_service_was_not_started_by_the_env(monkeypatch, capsys):
    from _kit import os_
    from envy.lib import config, procs, state, verbs
    monkeypatch.setattr(os_, 'wait_change', lambda step, *a, **k: step())
    monkeypatch.setattr(config, 'svc', lambda e, n: {'name': n, 'port': 8443})
    monkeypatch.setattr(config, 'managed', lambda s: True)
    monkeypatch.setattr(procs, 'healthy', lambda e, s: True)
    monkeypatch.setattr(procs, 'get_port_pids', lambda p: [42])
    monkeypatch.setattr(state, 'read_state', lambda e: {'services': {'api': {'status': 'up'}, 'web': {'pid': 7}}})
    monkeypatch.setattr(state, 'owned', lambda x, tag='': bool(x and x.get('pid')))
    assert verbs.wait_up('shop', ['api', 'web'])
    out = capsys.readouterr().out
    assert 'api adopted: process 42, not started by the environment' in out and 'web adopted' not in out


def test_a_killed_restore_leaves_no_scheduled_job_off(monkeypatch, tmp_path):
    """restore_db writes the jobs it switches off into the env state first; what a killed restore left off goes on again at the daemon's next chores."""
    from envy.lib import config, db, db_presets, procs, state
    said = []

    here = [['s', 'job'], ['s', 'left']]

    def sql(e, q, *a):
        if 'information_schema.EVENTS' in q:
            return [['s', 'job']] if 'ENABLED' in q else here
        if q.endswith('ENABLE') and '`gone`' in q:
            raise RuntimeError('Unknown event')
        if q.startswith('ALTER EVENT'):
            said.append((q.split()[-1], state.read_state(e).get('pausedEvents')))
        return []
    for o, n, v in ((state, 'state_file', lambda e: str(tmp_path / 'st.json')), (config, 'get_env_cfg', lambda e: {}), (config, 'event', lambda *a, **k: None),
                    (db, 'snap_on', lambda e: False), (db, 'db_svc_down', lambda e: False), (db, 'marks_on', lambda e: False), (db_presets, 'db_sql', sql),
                    (db_presets, 'get_db_pos', lambda e: 'binlog.1:1'), (db_presets, 'test_db_temp', lambda e: False), (db_presets, 'run_db_pool', None)):
        monkeypatch.setattr(o, n, v)
    assert 'no schemas' in db.restore_db('shop', {}, [], {}) and said == []
    assert 'needs db.rollback' in db.restore_db('shop', {'name': 'm'}, ['s'], {}, use_tool=True)   # it ends early: the jobs are on again
    assert said == [('DISABLE', [['s', 'job']]), ('ENABLE', [['s', 'job']])] and state.read_state('shop')['pausedEvents'] == []
    said.clear()
    state.update_state('shop', lambda s: s.update(pausedEvents=[['s', 'left']]))   # a kill between the two
    assert procs.db_chores('shop', {**state.read_state('shop'), 'train': {'id': 't1'}}, {}) == [] and said == []   # a restore runs: its jobs stay off
    assert procs.db_chores('shop', state.read_state('shop'), {}) == ['1 scheduled job(s) on again']
    assert [x[0] for x in said] == ['ENABLE'] and state.read_state('shop')['pausedEvents'] == []


def test_a_job_the_server_dropped_leaves_the_paused_list(monkeypatch, tmp_path):   # else every later restore is refused
    from envy.lib import config, db, db_presets, state
    monkeypatch.setattr(state, 'state_file', lambda e: str(tmp_path / 'st.json'))
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)

    def sql(e, q, *a):
        if 'information_schema.EVENTS' in q:
            return [['s', 'job']]
        if '`gone`' in q:
            raise RuntimeError('Unknown event')
        return []
    monkeypatch.setattr(db_presets, 'db_sql', sql)
    assert db.resume_events('shop', [['s', 'job'], ['s', 'gone']]) == ['1 scheduled job(s) on again']
    assert state.read_state('shop')['pausedEvents'] == []
    for o, n, v in ((config, 'get_env_cfg', lambda e: {}), (db, 'snap_on', lambda e: False), (db_presets, 'get_db_pos', lambda e: 'b.1:1')):
        monkeypatch.setattr(o, n, v)
    state.update_state('shop', lambda s: s.update(pausedEvents=[['s', 'gone']]))   # a restore killed after it dropped the job
    assert 'needs db.rollback' in db.restore_db('shop', {'name': 'm'}, ['s'], {}, use_tool=True)   # past the pause step
    assert state.read_state('shop')['pausedEvents'] == []

    def down(*a):
        raise RuntimeError('gone away')
    monkeypatch.setattr(db_presets, 'db_sql', down)
    assert db.resume_events('shop', [['s', 'job']]) == [] and state.read_state('shop')['pausedEvents'] == [['s', 'job']]


@pytest.mark.parametrize('wait, why', [('mem', '1 gated build(s) waiting for RAM'), ('disk', None), ('parallel', None), ('', None)])
def test_only_a_memory_wait_of_a_build_is_pressure(monkeypatch, tmp_path, wait, why):
    import json, os, time
    from _kit import proc
    from envy.lib import config, procs
    (tmp_path / 'queue').mkdir()
    q = tmp_path / 'queue' / 't.json'
    q.write_text(json.dumps({'pid': os.getpid(), 'start': proc.pid_start(os.getpid()), 'wait': wait}), encoding='utf-8')
    os.utime(q, (time.time() - 120,) * 2)
    monkeypatch.setattr(procs, 'keep_free_gb', lambda: 1.0)
    monkeypatch.setattr(procs.gate, 'sys_mem', dict)
    monkeypatch.setattr(procs.gate, 'gate_avail_gb', lambda *a: 100.0)
    monkeypatch.setattr(procs.paths, 'kit_path', lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(config, 'env_names', lambda: [])
    assert procs.pressure() == why


def test_the_task_script_keeps_an_umlaut(kit_env, monkeypatch, tmp_path):
    import os
    from envy.lib import code, config, lane_standard, verbs
    if os.name != 'nt':
        pytest.skip('a .cmd file: Windows only')
    (tmp_path / '.git').mkdir()
    st = {'leases': {}, 'train': None, 'release': {}, 'requests': []}
    ran = []
    for o, n, v in ((verbs.state, 'AGENT', 'a'), (verbs.state, 'prune', lambda x, e: None), (verbs.state, 'wake_deferred', lambda *a, **k: None),
                    (verbs.state, 'read_state', lambda e: st), (verbs.state, 'update_state', lambda e, f: f(st)),
                    (config, 'get_env_cfg', lambda e: {'tasks': {'t': {'cmd': 'echo x'}}}), (config, 'repo_of', lambda e, t: 'r'), (config, 'env_repos', lambda e: {'r': {'wt': str(tmp_path)}}),
                    (config, 'svc_dir', lambda e, t: str(tmp_path)), (config, 'expand_placeholders', lambda *a: 'echo Bj\u00f6rn'), (config, 'env_vars', lambda e, t: {}),
                    (lane_standard, 'sync_dep_links', lambda e, r: None), (code, 'mig_root', lambda e: str(tmp_path)),
                    (verbs.subprocess, 'run', lambda a, **k: ran.append(a) or types.SimpleNamespace(returncode=0))):
        monkeypatch.setattr(o, n, v)
    verbs._v_task({'e': 'shop', 'task': 't', 'session': ''})
    bat = osp.join(paths.kit_path('localenv'), 'run', 'shop-task-t.cmd')
    with open(bat, encoding='utf-8', newline='') as fh:
        assert fh.read() == '@echo off\r\n@chcp 65001 >nul\r\necho Bj\u00f6rn\r\n'


def test_a_new_virtual_device_keeps_an_umlaut_in_its_paths(kit_env, tmp_path):
    from phoney.lib import avd
    sdk, home = tmp_path / 'Bj\u00f6rn' / 'sdk', tmp_path / 'Bj\u00f6rn'
    (sdk / 'system-images' / 'android-34' / 'google_apis' / 'x86_64').mkdir(parents=True)
    avd._new_avd({'avd': {'tag': 'google_apis', 'abi': 'x86_64', 'api': 'android-34', 'device': 'pixel_7'}, 'lanes': []}, str(sdk), str(home), 'lane1')
    assert str(home) in (home / 'lane1.ini').read_text(encoding='utf-8') and 'Bj\u00f6rn' in (home / 'lane1.avd' / 'config.ini').read_text(encoding='utf-8')   # skin.path


def test_no_old_lane_ids():
    files = [f for f in glob.glob(osp.join(SRC, 'kitlib', 'envy', '**', '*.py'), recursive=True) if osp.basename(f) != 'mysql_base_move.py']
    files += glob.glob(osp.join(SRC, 'kitlib', 'bossy', '**', 'localenv*.py'), recursive=True)
    rx = re.compile(r'["\'/\-](shop|docs)[2-9]\b|\b(shop|docs)[2-9][-/.\\"\']')
    old = []
    for f in files:
        with open(f, encoding='utf-8') as fh:
            old += [f'{osp.basename(f)}:{i}' for i, l in enumerate(fh, 1) if rx.search(l) and not l.lstrip().startswith('#')]
    assert not old, old
