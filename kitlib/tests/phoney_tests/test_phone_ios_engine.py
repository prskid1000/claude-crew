"""phoney: devices.type ios runs phone.py's one lease engine: the wait file is named by the agent's slug,
and acquire / release lines go to leases.jsonl. Usage: python -X utf8 kitlib/tests/kit_tests.py --area phone-ios-engine. Exit codes: pytest's (0 pass, 1 a test failed)."""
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


def test_lane_up_needs_a_udid_and_turn_minutes_default(kit_env, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from phoney.lib import config, up
    _ios(monkeypatch, tmp_path, True)
    monkeypatch.setattr(config, 'simctl', lambda *a, **k: SimpleNamespace(out='iPhone 15 (U-1) (Booted)'))
    assert config.lane_up({'name': 'L1', 'udid': 'U-1'}) and not config.lane_up({'name': 'L2', 'udid': ''})   # '' is in every string
    for v, want in (('', 30), ('x', 30), ('inf', 30), ('-5', 1), ('1', 1), ('2.0', 2)):
        monkeypatch.setenv('KIT_SWARM_TURN_MIN', v)
        assert up._turn_minutes() == want, v


def test_ios_up_down_take_lane_numbers_and_skip_arrange(kit_env, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from phoney.lib import ios
    _ios(monkeypatch, tmp_path, False)
    ios.swarm_config()['state'] = str(tmp_path / 'swarm.json')
    calls, kids = [], []
    monkeypatch.setattr(ios, 'simctl', lambda *a, **k: calls.append(a) or SimpleNamespace(out='', err='', code=0))
    monkeypatch.setattr(ios, 'swarm', lambda *a, **k: kids.append(a) or SimpleNamespace(out='', err='', code=0))
    monkeypatch.setattr(ios, 'turn', lambda *a: True)
    monkeypatch.setattr(ios, 'lane_up', lambda l: False)
    ios.up(lanes=['lane-01'], mode='None')
    assert ('boot', 'U-1') in calls and kids == []   # no arrange child on ios
    assert json.loads(read_text(tmp_path / 'swarm.json')) == [{'lane': 'L1', 'serial': 'U-1', 'ios': True}]
    monkeypatch.setattr(ios, 'lane_up', lambda l: True)
    ios.down(lanes=['lane-01'], keep_browsers=True)
    assert ('shutdown', 'U-1') in calls


def test_ios_routes_android_verbs_away_and_publishes_a_app_folder(kit_env, monkeypatch, tmp_path, capsys):
    import datetime, importlib.util, sys
    from _kit import config as kit_config
    from phoney.lib import build
    monkeypatch.setattr(sys, 'path', list(sys.path))   # the entry sets sys.path[0]
    spec = importlib.util.spec_from_file_location('phoney_entry', osp.join(osp.dirname(build.__file__), '..', 'phoney.py'))
    phoney = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(phoney)
    _ios(monkeypatch, tmp_path, False)
    monkeypatch.setattr(kit_config, 'setting', lambda k, d=None: 'ios' if k == 'devices.type' else d)
    monkeypatch.setattr(sys, 'platform', 'darwin')
    assert phoney.main(['avd', 'list']) == 1 and 'Android lanes only' in capsys.readouterr().out
    assert set(phoney.IOS_VERBS) == {'install', 'launch', 'up', 'down'}
    app = tmp_path / 'src' / 'My.app'
    app.mkdir(parents=True)
    (app / 'Info.plist').write_text('x')
    c = {'apkDir': str(tmp_path), 'appFile': str(tmp_path / 'app.app'), 'app': {'buildTask': 'b', 'appDir': str(tmp_path / 'src')}}
    build._publish(c, str(app), str(tmp_path / 'src'), 'b', 'main', 'abc', 0, False, False, datetime.datetime.now())
    assert (tmp_path / 'app.app' / 'Info.plist').is_file() and (tmp_path / 'app-abc.app').is_dir() and (tmp_path / 'app.json').is_file()


def test_status_drops_a_dead_waiter_file_and_keeps_a_recent_one(kit_env, monkeypatch, tmp_path, capsys):
    phone, (d, wait_dir) = _ios(monkeypatch, tmp_path, False)
    dead, live = osp.join(wait_dir, 'test-t2.json'), osp.join(wait_dir, 'test-t3.json')
    phone._save({'agent': 'test:T2', 'lane': 'L1', 'since': '2026-12-03T16:00:00'}, dead)
    phone._save({'agent': 'test:T3', 'lane': 'L1', 'since': '2026-12-10T16:00:00'}, live)
    os.utime(dead, (1, 1))   # untouched for days: its acquire was killed
    phone._status(phone.swarm_config(), d, wait_dir)
    out = capsys.readouterr().out
    assert not osp.exists(dead) and 'test:T2' not in out
    assert osp.exists(live) and 'waiting: test:T3' in out
