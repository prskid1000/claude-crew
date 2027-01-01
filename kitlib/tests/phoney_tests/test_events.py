"""phoney events: lane input and UI events -> the recording sidecar (taps, swipes, clicks with their text, screens) in epoch ms.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area events. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os.path as osp

import pytest

from _kit.cli import Stop
from phoney.lib import events as ev

TOUCH = ['[  100.000000] /dev/input/event1: EV_KEY BTN_TOUCH DOWN', '[  100.000000] /dev/input/event1: EV_ABS ABS_MT_POSITION_X 000001f4',
         '[  100.000000] /dev/input/event1: EV_ABS ABS_MT_POSITION_Y 000003e8', '[  100.000000] /dev/input/event1: EV_SYN SYN_REPORT 00000000',
         '[  100.050000] /dev/input/event1: EV_KEY BTN_TOUCH UP', 'noise line',
         '[  101.000000] /dev/input/event1: EV_KEY BTN_TOUCH DOWN', '[  101.000000] /dev/input/event1: EV_ABS ABS_MT_POSITION_X 00000064',
         '[  101.000000] /dev/input/event1: EV_ABS ABS_MT_POSITION_Y 00000064', '[  101.000000] /dev/input/event1: EV_SYN SYN_REPORT 00000000',
         '[  101.200000] /dev/input/event1: EV_ABS ABS_MT_POSITION_X 00000258', '[  101.300000] /dev/input/event1: EV_KEY BTN_TOUCH UP']
UI = ['EventType: TYPE_VIEW_CLICKED; EventTime: 100200; ClassName: android.widget.Button; Text: [OK]',
      'EventType: TYPE_VIEW_FOCUSED; EventTime: 100300; ClassName: android.widget.EditText; Text: []',
      'EventType: TYPE_WINDOW_STATE_CHANGED; EventTime: 102000; ClassName: com.app.Main; Text: []']
WANT = [{'at': 1_000_000, 'action': 'click', 'target': '500,1000', 'box': [492, 992, 16, 16], 'text': 'OK'},
        {'at': 1_001_000, 'action': 'swipe', 'target': '100,100 -> 600,100', 'box': [92, 92, 16, 16]},
        {'at': 1_002_000, 'action': 'screen', 'target': 'com.app.Main', 'text': ''}]


def test_convert_to_lane_events_taps_swipes_clicks_and_screens():
    assert ev.convert_to_lane_events(TOUCH, UI, 100.0, 1_000_000, [1000, 2000], [999, 1999]) == WANT
    half = ev.convert_to_lane_events(TOUCH[:5], [], 100.0, 0, [2000, 4000], [999, 1999])   # raw max 999 on a 2000 px screen: scaled x2
    assert half == [{'at': 0, 'action': 'tap', 'target': '1000,2000', 'box': [992, 1992, 16, 16]}]


def test_events_capture_off_stop_needs_out_and_writes_the_sidecar(tmp_path, monkeypatch, capsys):
    c = {'adb': 'adb', 'events': False, 'out': str(tmp_path)}
    monkeypatch.setattr(ev, 'swarm_config', lambda: c)
    calls, stopped = [], []
    monkeypatch.setattr(ev, 'exe', lambda path, args=(), timeout=120, cwd=None: calls.append(args) or [])
    monkeypatch.setattr(ev, 'stop_process', stopped.append)
    monkeypatch.setattr(ev, '_is_adb', lambda pid: True)
    ev.events('start', serial='emulator-5554')
    assert 'lane event capture is off' in capsys.readouterr().out and not calls
    c['events'] = True
    with pytest.raises(Stop, match='-Out <the recording file> is required'):
        ev.events('stop', serial='emulator-5554')
    st = tmp_path / 'events-emulator_5554'
    st.mkdir()
    (st / 'state.json').write_text(json.dumps({'uptime': 100.0, 'at': 1_000_000, 'size': [1000, 2000], 'max': [999, 1999], 'touch': '0', 'pids': [11, 12]}), encoding='utf-8')
    (st / 'touch.txt').write_text('\n'.join(TOUCH), encoding='utf-8')
    (st / 'ui.txt').write_text('\n'.join(UI), encoding='utf-8')
    ev.events('stop', serial='emulator-5554', out=str(tmp_path / 'rec.mp4'))
    side = json.loads((tmp_path / 'rec.mp4.events.json').read_text(encoding='utf-8'))
    assert side == {'source': 'lane', 'start': None, 'size': [1000, 2000], 'events': WANT}
    assert stopped == [11, 12] and calls[-1][-1] == '0' and osp.isdir(st)   # show_touches back to the owner's value


def test_a_second_start_ends_the_first_capture_and_keeps_the_tap_setting(tmp_path, monkeypatch):   # N373
    monkeypatch.setattr(ev, 'swarm_config', lambda: {'adb': 'adb', 'events': True, 'out': str(tmp_path)})
    puts, stopped, pids = [], [], iter([11, 12, 21, 22])
    on = {'touch': '0'}

    def exe(path, args=(), timeout=120, cwd=None):
        if 'show_touches' in args:
            if 'get' in args:
                return [on['touch']]
            on['touch'] = args[-1]
            puts.append(args[-1])
        return []
    monkeypatch.setattr(ev, 'exe', exe)
    monkeypatch.setattr(ev, 'stop_process', stopped.append)
    monkeypatch.setattr(ev, '_is_adb', lambda pid: True)
    monkeypatch.setattr(ev, 'start_detached', lambda *a, **k: next(pids))
    ev.events('start', serial='emulator-5554')
    ev.events('start', serial='emulator-5554')
    ev.events('stop', serial='emulator-5554', out=str(tmp_path / 'r.mp4'))
    assert stopped == [11, 12, 21, 22] and on['touch'] == '0'
    pids, stopped[:] = iter([31, 32]), []
    monkeypatch.setattr(ev, 'start_detached', lambda *a, **k: next(pids))
    on['touch'] = '1'
    ev.events('start', serial='emulator-5554')   # the finished capture left nothing to end or restore
    ev.events('stop', serial='emulator-5554', out=str(tmp_path / 'r.mp4'))
    assert stopped == [31, 32] and on['touch'] == '1'


def test_stop_ends_only_adb_processes_and_keeps_the_state_until_the_sidecar_is_written(tmp_path, monkeypatch):
    import psutil
    names = {11: 'adb.exe', 12: 'chrome.exe'}

    class P:
        def __init__(self, pid):
            if pid not in names:
                raise psutil.NoSuchProcess(pid)
            self.pid = pid

        def name(self):
            return names[self.pid]
    monkeypatch.setattr(psutil, 'Process', P)
    assert [p for p in (11, 12, 13) if ev._is_adb(p)] == [11]
    stopped, real = [], ev.write_atomic
    monkeypatch.setattr(ev, 'swarm_config', lambda: {'adb': 'adb', 'events': True, 'out': str(tmp_path)})
    monkeypatch.setattr(ev, 'exe', lambda path, args=(), timeout=120, cwd=None: [])
    monkeypatch.setattr(ev, 'stop_process', stopped.append)
    pids = iter([11, 12])
    monkeypatch.setattr(ev, 'start_detached', lambda *a, **k: next(pids))
    st = tmp_path / 'events-emulator_5554'   # a capture left over: one adb, one other program, one dead
    st.mkdir()
    (st / 'state.json').write_text('{"touch": "0", "pids": [11, 12, 13]}', encoding='utf-8')
    ev.events('start', serial='emulator-5554')
    assert stopped == [11]
    out = str(tmp_path / 'r.mp4')

    def full(*a):
        raise OSError('disk full')
    monkeypatch.setattr(ev, 'write_atomic', full)
    with pytest.raises(Exception):
        ev.events('stop', serial='emulator-5554', out=out)
    monkeypatch.setattr(ev, 'write_atomic', real)
    ev.events('stop', serial='emulator-5554', out=out)   # the retry still has the capture's times
    wrote = (tmp_path / 'r.mp4.events.json').read_bytes()
    assert stopped == [11] * 3   # the adb one of the two, by the failed stop and by the retry
    with pytest.raises(Exception, match='no capture is running'):
        ev.events('stop', serial='emulator-5554', out=out)
    assert (tmp_path / 'r.mp4.events.json').read_bytes() == wrote
