"""phone leases use the full _kit.leases (a running workflow step keeps its lease live); envy and phoney keep no copy of the
_kit params / leases / gate helpers (envy's own cases: envy_tests/test_envy.py).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area phone-lease-live. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime

from _kit import leases
from helpers import running_step as _running_step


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
    assert phone.update_lease(l) is True   # the first dead look starts the grace
    monkeypatch.setattr(leases, '_dead_since', lambda l, now, alive=False: now - datetime.timedelta(minutes=3))
    assert phone.update_lease(l) is False and l['graceMin'] == 2.0 and l['released'] is True
    assert 'ph' in (params.read_params().get('released') or {})


def test_no_private_copies_of_kit_helpers(kit_env, monkeypatch):
    """envy and phoney modules keep no private copy of a _kit / crafty helper (params, leases, gate, processes, memory, clock, JSON, paths, host,
    commit env); envy-wide ones live once in envy/lib/kitlib.py; db_presets _temp_max reads its param."""
    from envy.lib import code, config, daemon, db, db_engines, db_presets, kitlib, lane_standard, procs, shared_builds, tenant_models, tenant_schema, verbs
    from phoney.lib import common, phone
    from _kit import params
    assert config.params is db_presets.params is params and tenant_models.leases is leases
    monkeypatch.setattr(db_presets, '_db', lambda e: {})
    monkeypatch.setenv('KIT_PARAM_LOCALENV_DB_TEMPMAXGB', '3')
    assert db_presets._temp_max('shop') == 3.0
    gone = {code: ['_param_elapsed', '_set_commit_env', '_restore_commit_env', '_merged_mrs'], daemon: ['_param_obs', '_gate_avail_gb', '_first', '_proc_snap', '_sys_mem'],
            procs: ['_param_obs', '_param_elapsed', '_gate_avail_gb', '_first', '_proc_snap', '_sys_mem', '_parse_dt', '_stop_sys_process', '_new_kit_name'],
            shared_builds: ['_add_param_obs', '_gate_avail_gb', '_read_params', '_param_state', '_high_agents', '_copy_file', '_sys_mem', '_sys_procs', '_compress', '_same', '_ci_in'],
            verbs: ['_lease_last', '_lease_last_text', '_proc_snap'], db_presets: ['_first', '_total_gb', '_ci_get'], db: ['_first_line', '_new_kit_name'],
            db_engines: ['_http'], lane_standard: ['_first_line', '_iget', '_same'], tenant_schema: ['_member', '_first_line', '_ci_in', '_count', '_n'],
            tenant_models: ['_ci_in', '_count'], phone: ['_ps_dt'],
            kitlib: ['param', 'param_spec', 'new_lease', 'kit_live', 'update_kit_lease', 'lease_log', 'agent_busy', 'read_json_files', 'ago_min', 'compress'],
            common: ['new_lease', 'update_lease', 'lease_log', 'lease_last', 'use_gpu', 'sys_mem', 'free_gb', 'PhoneMutex', 'BIRDS', 'bird_name', 'exe_name',
                     'android_sdk', 'Proc', 'sys_procs', 'stop_proc', 'copy_file', 'split_command', 'json_c']}
    assert {m.__name__: [n for n in ns if hasattr(m, n)] for m, ns in gone.items()} == {m.__name__: [] for m in gone}
