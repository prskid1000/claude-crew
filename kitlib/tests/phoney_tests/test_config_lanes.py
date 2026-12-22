"""phoney config: lane lookups (lane-<nn> and bird names, adopted AVDs, caps, waiters, limits), the snapshot flag and emulators
running a lane's AVD on another port. Usage: python -X utf8 kitlib/tests/kit_tests.py --area config-lanes. Exit codes: pytest's (0 pass, 1 a test failed)."""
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
