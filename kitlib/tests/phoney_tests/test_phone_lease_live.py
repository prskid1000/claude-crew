"""phoney: a phone lease's liveness is the full _kit.leases.live (parity fix: the reduced copy missed a running workflow step).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area phone-lease-live. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os
import os.path as osp

from _kit import leases, paths


def test_phone_lease_of_a_running_step_is_live(kit_env, monkeypatch):
    from phoney.lib import common
    monkeypatch.setattr(leases, 'LIVE_CACHE', {})
    os.makedirs(osp.dirname(paths.kit_path('live-steps')), exist_ok=True)
    with open(paths.kit_path('live-steps'), 'w', encoding='utf-8') as fh:
        json.dump({'labels': ['step:ph-agent@L1'], 'running': ['step:ph-agent@L1']}, fh)
    lease = {'agent': 'ph-agent', 'lane': 'L1', 'session': '', 'holderPid': 0}
    assert common.lease_live(lease) is True
    assert common.update_lease(dict(lease)) is True
