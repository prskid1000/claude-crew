"""phoney: devices.type ios runs phone.py's one lease engine; pins the two drift fixes of the old ios copy
(wait file named by the agent's slug, acquire / release lines in leases.jsonl). Usage: python -X utf8 kitlib/tests/kit_tests.py --area phone-ios-engine. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os
import os.path as osp

from _kit import log, paths
from _kit.jsonio import read_text


def _ios(monkeypatch, tmp_path, up):
    from phoney.lib import config, phone
    c = {'kind': 'ios', 'lanes': [{'name': 'L1', 'udid': 'U-1'}], 'app': {'package': 'p.app'}, 'adb': 'no-adb',
         'apkDir': str(tmp_path), 'appFile': str(tmp_path / 'app.app')}
    monkeypatch.setattr(config, '_CFG', c)
    monkeypatch.setattr(phone, 'lane_up', lambda l: up)
    return phone, phone._dirs()


def _events():
    rows = [json.loads(x) for x in (read_text(log.log_file('leases')) or '').splitlines() if x.strip()]
    return [(r.get('event'), r.get('name'), r.get('agent')) for r in rows]


def test_ios_acquire_logs_and_uses_the_udid(kit_env, monkeypatch, tmp_path, capsys):
    phone, (d, wait_dir) = _ios(monkeypatch, tmp_path, True)
    assert phone.acquire(agent='test:CL1', no_install=True) == 0
    assert json.loads(read_text(osp.join(d, 'L1.json')))['serial'] == 'U-1'
    assert ('acquire', 'L1', 'test:CL1') in _events()
    assert os.listdir(wait_dir) == []   # its slug wait file is gone once it holds the lane
    assert 'a Simulator has no Play Store' in capsys.readouterr().out   # the ios lane limits


def test_ios_release_removes_the_slug_wait_file_and_logs(kit_env, monkeypatch, tmp_path):
    phone, (d, wait_dir) = _ios(monkeypatch, tmp_path, False)
    phone._save({'lane': 'L1', 'serial': 'U-1', 'agent': 'test:CL1'}, osp.join(d, 'L1.json'))
    wf = osp.join(wait_dir, f"{paths.slug('test:CL1')}.json")
    phone._save({'agent': 'test:CL1'}, wf)
    assert phone.release(agent='test:CL1') == 0
    assert not osp.exists(wf) and not osp.exists(osp.join(d, 'L1.json'))
    assert ('release', 'L1', 'test:CL1') in _events()
