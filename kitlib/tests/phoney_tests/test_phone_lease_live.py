"""phone leases use the full _kit.leases (a running workflow step keeps its lease live); envy and phoney keep no copy of the
_kit params / leases / gate helpers (envy's own cases: envy_tests/test_envy.py).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area phone-lease-live. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os
import os.path as osp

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
