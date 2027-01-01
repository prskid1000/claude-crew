"""phoney: devices.type ios runs phone.py's one lease engine: the wait file is named by the agent's slug,
and acquire / release lines go to leases.jsonl. Usage: python -X utf8 kitlib/tests/kit_tests.py --area phone-ios-engine. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, types
import pytest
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


def _sim(monkeypatch, tmp_path, fail=''):
    """ios.py with simctl and child verbs recorded; simctl <fail> exits 1."""
    from types import SimpleNamespace
    from phoney.lib import ios
    _ios(monkeypatch, tmp_path, False)
    ios.swarm_config()['state'] = str(tmp_path / 'swarm.json')
    calls, kids = [], []
    monkeypatch.setattr(ios, 'simctl', lambda *a, **k: calls.append(a) or SimpleNamespace(out='', err='boom', code=int(a[0] == fail)))
    monkeypatch.setattr(ios, 'swarm', lambda *a, **k: kids.append(a) or SimpleNamespace(out='', err='', code=0))
    monkeypatch.setattr(ios, 'turn', lambda *a: True)
    monkeypatch.setattr(ios, 'lane_up', lambda l: any(c[0] == 'boot' for c in calls))   # booted once asked
    return ios, calls, kids


def test_ios_up_down_take_lane_numbers_and_skip_arrange(kit_env, monkeypatch, tmp_path):
    ios, calls, kids = _sim(monkeypatch, tmp_path)
    ios.up(lanes=['lane-01'], mode='None')
    assert ('boot', 'U-1') in calls and kids == []   # no arrange child on ios
    assert json.loads(read_text(tmp_path / 'swarm.json')) == [{'lane': 'L1', 'serial': 'U-1', 'ios': True}]
    ios.up(lanes=['lane-01'])   # Mode Release: one install child
    assert kids == [('install', '-Serials', 'U-1')]
    monkeypatch.setattr(ios, 'lane_up', lambda l: True)
    ios.down(lanes=['lane-01'], keep_browsers=True)
    assert ('shutdown', 'U-1') in calls


def test_ios_install_fails_loud_and_launch_terminates(kit_env, monkeypatch, tmp_path):
    import pytest
    from _kit import cli
    ios, calls, _ = _sim(monkeypatch, tmp_path, fail='install')
    (tmp_path / 'app.app').mkdir()
    for serials in (['U-1'], None):   # a failed install; no serials anywhere
        with pytest.raises(cli.Stop):
            ios.install(serials=serials)
    ios.launch(serial='U-1')
    assert calls[-1] == ('launch', '--terminate-running-process', 'U-1', 'p.app')
    ios, _, _ = _sim(monkeypatch, tmp_path, fail='launch')
    with pytest.raises(cli.Stop):
        ios.launch(serial='U-1')


def test_ios_dispatch_routes_and_refuses(kit_env, monkeypatch, tmp_path, capsys):
    import importlib.util, sys
    from _kit import config as kit_config
    ios, calls, _ = _sim(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, 'path', list(sys.path))   # the entry sets sys.path[0]
    spec = importlib.util.spec_from_file_location('phoney_entry', osp.join(osp.dirname(ios.__file__), '..', 'phoney.py'))
    phoney = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(phoney)
    monkeypatch.setattr(kit_config, 'setting', lambda k, d=None: 'ios' if k == 'devices.type' else d)
    monkeypatch.setattr(sys, 'platform', 'win32')
    assert phoney.main(['up', '-Lanes', 'lane-01', '-Mode', 'None']) == 1 and calls == []   # ios needs a macOS host
    monkeypatch.setattr(sys, 'platform', 'darwin')
    assert phoney.main(['avd', 'list']) == 1 and 'Android lanes only' in capsys.readouterr().out
    assert not phoney.main(['up', '-Lanes', 'lane-01', '-Mode', 'None']) and ('boot', 'U-1') in calls


def test_publish_copies_a_app_folder_and_an_apk(kit_env, tmp_path):
    import datetime
    from phoney.lib import build
    src = tmp_path / 'src'
    (src / 'My.app').mkdir(parents=True)
    (src / 'My.app' / 'Info.plist').write_text('x')
    (src / 'a.apk').write_bytes(b'x' * 10)
    for x, art in (('.app', 'My.app'), ('.apk', 'a.apk')):
        out = tmp_path / x[1:]
        out.mkdir()
        c = {'apkDir': str(out), 'appFile': str(out / f'app{x}'), 'app': {'buildTask': 'b', 'appDir': str(src)}}
        build._publish(c, str(src / art), str(src), 'b', 'main', 'abc', 0, False, False, datetime.datetime.now())
        assert (out / f'app-abc{x}').exists() and (out / 'app.json').is_file()
    assert (tmp_path / 'app' / 'app.app' / 'Info.plist').is_file() and (tmp_path / 'apk' / 'app.apk').read_bytes() == b'x' * 10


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


def test_down_of_one_phone_keeps_the_browsers_and_down_of_all_keeps_leased_phones(kit_env, monkeypatch, tmp_path, capsys):
    phone, (d, _) = _ios(monkeypatch, tmp_path, True)
    from phoney.lib import down, ios
    calls = []
    monkeypatch.setattr(ios, 'lane_up', lambda l: True)
    monkeypatch.setattr(ios, 'kill_test_browsers', lambda: calls.append('browsers'))
    monkeypatch.setattr(ios, 'simctl', lambda *a, **k: calls.append(a[0]) or types.SimpleNamespace(code=0, out='', err=''))
    ios.down(lanes=['L1'])
    assert calls == ['shutdown']
    phone._save({'lane': 'L1', 'agent': 'test:CL1', 'pid': os.getpid()}, osp.join(d, 'L1.json'))
    monkeypatch.setattr(down, 'live', lambda l: True)
    calls.clear()
    ios.down()
    assert calls == ['browsers'] and 'leased by test:CL1' in capsys.readouterr().out


def test_ios_failed_shutdown_install_or_boot_is_reported(kit_env, monkeypatch, tmp_path, capsys):
    phone, _ = _ios(monkeypatch, tmp_path, False)
    from phoney.lib import ios
    monkeypatch.setattr(ios, 'simctl', lambda *a, **k: types.SimpleNamespace(code=1, out='', err=f'{a[0]} said no'))
    monkeypatch.setattr(ios, 'lane_up', lambda l: True)
    from _kit import cli
    for run, why in ((lambda: ios.down(lanes=['L1']), 'shutdown failed on L1'), (lambda: ios.launch(serial='U-1', clear=True), 'install failed')):
        with pytest.raises(cli.Stop, match=why):
            run()
    capsys.readouterr()
    monkeypatch.setattr(ios, 'lane_up', lambda l: False)
    monkeypatch.setattr(ios, 'turn', lambda *a: True)
    saved = []
    monkeypatch.setattr(ios, 'save_state', lambda c, lanes, out: saved.append(out))
    ios.up(lanes=['L1'])
    assert saved == [[]] and 'ready' not in capsys.readouterr().out


def test_a_side_app_phone_does_not_report_the_shared_build(kit_env, monkeypatch, tmp_path):
    phone, (d, _) = _ios(monkeypatch, tmp_path, True)
    (tmp_path / 'app.app').mkdir()
    (tmp_path / 'app.json').write_text('{"branch": "main", "commit": "abc", "appDir": ""}', encoding='utf-8')
    from phoney.lib import config
    c = config.swarm_config()
    c['app']['kind'] = 'rn'
    assert phone._apk_info(c, d, 'U-1')['commit'] is None
    phone._stamp(c, d, 'U-1', phone._apk_stamp(c))
    assert phone._apk_info(c, d, 'U-1')['commit'] == 'abc'
