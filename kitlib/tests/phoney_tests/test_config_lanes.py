"""phoney config: lane lookups (lane-<nn> and bird names, adopted AVDs, caps, waiters, limits), the snapshot flag and emulators
running a lane's AVD on another port; a side app's stamp, a launch or package install that failed, a hung emulator, a dead release. Usage: python -X utf8 kitlib/tests/kit_tests.py --area config-lanes. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os

import pytest

from _kit.config import bird_name
from phoney.lib import config


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = {'kind': 'android', 'lanes': [{'name': 'L1', 'port': 5554, 'caps': ['play', '']}, {'name': 'L2', 'port': 5556, 'avd': 'Pixel_Own'}],
         'avdDir': str(tmp_path / 'avd'), 'emulator': str(tmp_path / 'emulator.exe')}
    monkeypatch.setattr(config, '_CFG', c)
    return c


def test_lane_lookups_resolve_names_avds_caps_and_waiters(cfg):
    assert config.lane_names(cfg) == ['L1', 'L2']
    assert [config.resolve_lane(n) for n in ('L2', 'lane-01', 'lane-02', 'lane-09', bird_name(2), '', 'other')] == ['L2', 'L1', 'L2', 'lane-09', 'L2', '', 'other']
    assert [config.lane_avd(l) for l in cfg['lanes']] == ['L1', 'Pixel_Own']
    assert (config.lane_cap(cfg['lanes'][0], 'play'), config.lane_cap(cfg['lanes'][1], 'play'), config.lane_cap({}, 'play')) == (True, False, False)
    assert [config.lane_waiter(w, ['L1']) for w in ({'lanes': ['L2', 'L1']}, {'lanes': ['L2']}, {'lane': 'L1'}, {'lane': 'L2'}, {})] == [True, False, True, False, True]
    assert config.lane_limits(cfg['lanes'][0])['play'] == 'on' and config.lane_limits(cfg['lanes'][1])['play'].startswith('off (slim)')
    cfg['kind'] = 'ios'
    assert config.lane_limits(cfg['lanes'][0])['play'].startswith('none')


def test_snapshot_flag_keeps_a_fresh_golden_snapshot_only(cfg, monkeypatch):
    monkeypatch.setattr(config, 'setting', lambda k, d=None: d)
    snap = os.path.join(cfg['avdDir'], 'L1.avd', 'snapshots', 'default_boot', 'snapshot.pb')
    assert config.snapshot_flag(cfg, 'L1', False) == []   # no snapshot yet: the first boot saves one
    os.makedirs(os.path.dirname(snap))
    open(snap, 'w').close()
    os.utime(snap, (2_000_000_000, 2_000_000_000))
    open(cfg['emulator'], 'w').close()
    os.utime(cfg['emulator'], (1_000_000_000, 1_000_000_000))
    assert config.snapshot_flag(cfg, 'L1', False) == ['-no-snapshot-save'] and config.snapshot_flag(cfg, 'L1', True) == []
    os.utime(cfg['emulator'], (2_100_000_000, 2_100_000_000))   # an emulator update since: save a new snapshot
    assert config.snapshot_flag(cfg, 'L1', False) == []


def test_avd_elsewhere_finds_the_lanes_avd_on_other_ports(cfg, monkeypatch):
    procs = [{'CommandLine': 'emulator -avd Pixel_Own -port 5560'}, {'CommandLine': 'qemu-system -avd Pixel_Own -port 5556'},
             {'CommandLine': 'emulator @Pixel_Own'}, {'CommandLine': 'emulator -avd Pixel_Own2 -port 5562'}, {'CommandLine': None}]
    monkeypatch.setattr(config, 'sys_procs', lambda name='', no_command_line=False: procs)
    assert [p['CommandLine'] for p in config.avd_elsewhere(cfg['lanes'][1])] == ['emulator -avd Pixel_Own -port 5560', 'emulator @Pixel_Own']
    assert config.emu_procs(5556) == [procs[1]]


def test_side_app_loses_the_shared_stamp_and_a_failed_launch_fails(cfg, monkeypatch, tmp_path):
    from _kit import cli
    from phoney.lib import install, phone
    side = tmp_path / 'side.apk'
    side.write_text('x')
    cfg.update(adb='adb', app={'package': 'p.app'}, appFile=str(tmp_path / 'app.apk'), apkDir=str(tmp_path))
    ran, said = [], (['Success'], 0)
    for m in (install, phone):
        monkeypatch.setattr(m, 'exe', lambda p, a, **k: ran.append(a) or [])
    monkeypatch.setattr(install, 'exe_all', lambda p, a, **k: said)
    install.install(apk=str(side), serials=['emulator-5554'])
    assert ['-s', 'emulator-5554', 'shell', 'rm', '-f', phone._STAMP_FILE] in ran
    install.launch(serial='emulator-5554')
    for said in ((['** No activities found to run, monkey aborted.'], 0), (['error: device offline'], 1)):
        with pytest.raises(cli.Stop):
            install.launch(serial='emulator-5554')


def test_a_clear_that_failed_starts_nothing_and_a_wipe_is_said(cfg, monkeypatch, tmp_path, capsys):
    from _kit import cli
    from phoney.lib import install
    apk = tmp_path / 'app.apk'
    apk.write_text('x')
    cfg.update(adb='adb', app={'package': 'p.app'}, appFile=str(apk), apkDir=str(tmp_path))
    ran, clear = [], ['Failed']
    monkeypatch.setattr(install, 'exe', lambda p, a, **k: ran.append(a) or [])
    monkeypatch.setattr(install, 'exe_all', lambda p, a, **k: ran.append(a) or (clear if 'clear' in a else ['INSTALL_FAILED_UPDATE_INCOMPATIBLE'] if '-r' in a else ['Success'], 0))
    with pytest.raises(cli.Stop, match='not cleared'):
        install.launch(serial='s1', clear=True)
    assert not [a for a in ran if 'monkey' in a]
    clear[:] = ['Success']
    install.launch(serial='s1', clear=True)
    install.install(serials=['s1'])
    assert 'data and login are wiped' in capsys.readouterr().out


def test_no_answer_from_adb_is_not_a_phone_that_is_down(cfg, kit_env, monkeypatch, capsys):
    from _kit import cli
    from phoney.lib import phone, up
    cfg.update(adb='adb', app={}, avd={'gpu': 'off'})
    ran, answers = [], iter([[], ['List of devices attached', 'emulator-5554\tdevice']])
    monkeypatch.setattr(config, 'which', lambda p: p)
    monkeypatch.setattr(config, 'exe', lambda p, a, **k: ran.append(a[0]) or (next(answers, []) if a == ['devices'] else []))
    assert config.lane_up(cfg['lanes'][0]) and ran == ['devices', 'kill-server', 'start-server', 'devices']
    gone = []
    monkeypatch.setattr(up, 'swarm_config', lambda: cfg)
    monkeypatch.setattr(up, 'emu_procs', lambda port: [{'Id': 7, 'Name': 'qemu-system-x86_64', 'Created': None}])
    monkeypatch.setattr(up, 'created', lambda p: __import__('datetime').datetime(2020, 1, 1))
    monkeypatch.setattr(up, 'stop_process', gone.append)
    with pytest.raises(cli.Stop, match='adb gives no answer'):
        up.up(lanes=['L1'])
    assert not gone
    d, _ = phone._dirs()   # a lease ends all the same
    phone._save({'agent': 'a', 'lane': 'L1'}, phone._lf(d, 'L1'))
    monkeypatch.setattr(phone, 'emu_procs', lambda port: [])
    assert phone.release(agent='a') == 0 and not os.path.exists(phone._lf(d, 'L1'))


@pytest.mark.parametrize('dirty, there', [(0, ['app-abc.apk', 'app.apk', 'app.json']), (2, ['app-main-abc-changed.apk'])])
def test_uncommitted_code_never_becomes_the_shared_app(monkeypatch, tmp_path, dirty, there):
    import datetime
    from phoney.lib import build
    (tmp_path / 'new.bin').write_text('x')
    (tmp_path / 'apk').mkdir()
    c = {'apkDir': str(tmp_path / 'apk'), 'appFile': 'app.apk', 'app': {'appDir': str(tmp_path), 'buildTask': 't'}}
    build._publish(c, str(tmp_path / 'new.bin'), str(tmp_path), 't', 'main', 'abc', dirty, False, True, datetime.datetime.now())
    assert sorted(os.listdir(c['apkDir'])) == there


def test_down_stops_a_hung_emulator(cfg, kit_env, monkeypatch, capsys):
    from phoney.lib import down
    cfg['adb'] = 'adb'
    gone, up = [], [{'Id': 7}]
    monkeypatch.setattr(down, 'exe', lambda p, a, **k: [] if gone else ['emulator-5554\toffline'])
    monkeypatch.setattr(down, 'emu_procs', lambda port: up if port == 5554 and not gone else [])
    monkeypatch.setattr(down, 'stop_process', gone.append)
    monkeypatch.setattr(down, 'wait_poll', lambda s: None)
    from phoney.lib import phone   # its release stops it too, not only a down
    d, _ = phone._dirs()
    phone._save({'agent': 'a', 'lane': 'L1'}, phone._lf(d, 'L1'))
    kids = []
    monkeypatch.setattr(phone, 'lane_up', lambda l: False)
    monkeypatch.setattr(phone, 'emu_procs', lambda port: up)
    monkeypatch.setattr(phone, 'swarm', lambda *a, **k: kids.append(a))
    cfg['app'] = {}
    assert phone.release(agent='a') == 0 and kids == [('down', '-Lanes', 'L1', '-KeepBrowsers')] and not os.path.exists(phone._lf(d, 'L1'))
    down.down(keep_browsers=True)
    assert gone == [7] and 'L1 (emulator-5554) did not stop on request: process killed' in capsys.readouterr().out


def test_a_release_that_died_while_stopping_frees_its_lane(cfg, kit_env, monkeypatch):
    import datetime
    from phoney.lib import phone
    d, w = phone._dirs()
    monkeypatch.setattr(phone, 'lane_up', lambda l: True)
    lane, wf = cfg['lanes'][0], os.path.join(w, 'a.json')
    for age, want in ((5, None), (11, lane)):
        since = (datetime.datetime.now() - datetime.timedelta(minutes=age)).isoformat(timespec='seconds')
        phone._save({'agent': '__stopping__', 'lane': 'L1', 'since': since}, phone._lf(d, 'L1'))
        assert phone._take(cfg, d, w, wf, [lane], 'a', '', phone.now_s(), {'agent': 'a'}, {}) == want


def test_a_failed_package_install_stops_the_build(monkeypatch, tmp_path, capsys):
    from _kit import cli
    from phoney.lib import build
    (tmp_path / 'package.json').write_text('{}')
    (tmp_path / 'pnpm-lock.yaml').write_text('')
    code, n, c, seen = [1], [], {'out': str(tmp_path / 'out'), 'app': {'kind': 'react-native', 'buildCmd': 'make', 'artifact': '*.apk'}, 'kind': 'android'}, []
    os.makedirs(c['out'])
    monkeypatch.setattr(build, 'exe_all', lambda *a, **k: n.append(1) or (['ERR_PNPM_OUTDATED_LOCKFILE'], code[0]))
    monkeypatch.setattr(build, 'swarm_config', lambda: c)
    logs = []
    monkeypatch.setattr(build, '_gate_run', lambda d, line: logs.append(line.split('"')[1]) or 1)   # the build itself is not under test
    monkeypatch.setattr(build, '_fetch', lambda *a: seen.append('fetch'))
    monkeypatch.setattr(build, 'git_out', lambda *a: 'abc')
    monkeypatch.setattr(build, 'behind', lambda *a: 0 if n else 1)   # the first build moves the checkout
    monkeypatch.setattr(build, 'git', lambda *a, **k: type('R', (), {'code': 0, 'out': '' if 'status' in a else 'pnpm-lock.yaml'})())

    def run(**k):
        with pytest.raises(cli.Stop) as e:
            build.build(app_dir=str(tmp_path), **k)
        return f'{capsys.readouterr()} {e.value}'
    for k in ({}, {}, {'no_update': True}):   # the later builds see no change and still install, after the fetch
        got = run(**k)
        assert 'OUTDATED_LOCKFILE' in got, got
    code[0] = 0
    for _ in 'ab':
        got = run()
        assert 'build failed (exit 1)' in got, got
    assert (len(n), len(seen), os.listdir(c['out'])) == (4, 4, [])
    old = tmp_path / 'out' / 'build-1.log'
    old.write_text('')
    os.utime(old, (1e9, 1e9))
    monkeypatch.setattr(build.os, 'getpid', lambda: 77)   # a second build at the same time writes its own log
    run()
    assert len(set(logs[-2:])) == 2 and not old.exists()
    monkeypatch.setattr(build, 'git', lambda *a, **k: type('R', (), {'code': 0, 'out': ' M a.js'})())
    assert '-Shared publishes only committed code' in run(shared=True)   # stopped before the build


def test_a_phone_without_the_lane_abi_gets_an_all_abi_build(cfg, monkeypatch, tmp_path):
    """The shared app is built again as shared, with or without a stamp (else the old one is installed again); app-local as local."""
    from phoney.lib import install
    cfg.update(adb='adb', app={'package': 'p.app', 'kind': 'react-native'}, appFile=str(tmp_path / 'app.apk'), apkDir=str(tmp_path))
    ran, built = [], []
    monkeypatch.setattr(install, 'exe', lambda *a, **k: [])
    monkeypatch.setattr(install, 'exe_all', lambda p, a, **k: ran.append(a) or (['Success' if built else 'INSTALL_FAILED_NO_MATCHING_ABIS'], 0))
    monkeypatch.setattr(install, 'swarm', lambda *a: built.append(a) or type('R', (), {'code': 0, 'out': ''})())
    monkeypatch.setattr(install, '_show', lambda r: None)
    for name, stamp, want in (('app', None, ['-Shared']), ('app', '{"appDir": "wt"}', ['-AppDir', 'wt', '-Shared']), ('app-local', None, ['-Local'])):
        monkeypatch.setattr(install, '_ALL_ABIS', [])
        built.clear()
        (tmp_path / f'{name}.apk').write_text('x')
        if stamp:
            (tmp_path / f'{name}.json').write_text(stamp)
        install.install(apk=str(tmp_path / f'{name}.apk'), serials=['s1'])
        assert len(built) == 1 and list(built[0][built[0].index('-NoUpdate') + 1:]) == want, built


def test_slim_mark_and_reverse_report_only_what_happened(monkeypatch):   # N229 N232
    from phoney.lib import phone, slim
    monkeypatch.setattr(phone, 'exe_all', lambda path, args=(), timeout=120, cwd=None: (['error: closed'], 1) if 'tcp:81' in args else ([], 0))
    assert phone._reverse({'adb': 'adb'}, 's', [80, 81]) == [80]
    said = []
    for packages, marked in (([], False), (["cmd: Can't find service: package"], False), (['package:com.android.vending'], True)):
        calls = []
        monkeypatch.setattr(slim, 'exe_all', lambda path, args=(), timeout=120, cwd=None: (calls.append(' '.join(args)) or (packages if 'list packages' in ' '.join(args) else []), 0))
        monkeypatch.setattr(slim, 'say', said.append)
        monkeypatch.setattr(slim, 'swarm_config', lambda: {'adb': 'adb', 'lanes': []})
        slim.slim(serial='emulator-5554')
        assert any('qa-slimmed' in c and 'echo' in c for c in calls) is marked, packages


def test_release_and_ensure_keep_to_the_lane_named(monkeypatch, tmp_path):   # N582
    from phoney.lib import phone
    c = {'lanes': [{'name': 'L1', 'port': 5554}, {'name': 'L2', 'port': 5556}], 'app': {}, 'kind': 'android', 'adb': 'adb'}
    seen = []
    monkeypatch.setattr(phone, '_lease', lambda d, n: {'agent': 'a'})
    monkeypatch.setattr(phone, 'write_lease_log', lambda *a: seen.append(a[2]))
    monkeypatch.setattr(phone, 'lane_up', lambda l: False)
    monkeypatch.setattr(phone, 'emu_procs', lambda p: [])
    monkeypatch.setattr(phone, '_waiters', lambda d: [])
    monkeypatch.setattr(phone, 'say', lambda *a: None)
    monkeypatch.setattr(phone, 'resolve_lane', lambda x: x)
    phone._release(c, str(tmp_path), str(tmp_path), 'a', False, 'L2')
    assert seen == ['L2']
