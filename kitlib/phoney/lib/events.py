"""phoney events: capture lane input taps and UI accessibility events for recording sidecars (swarm.config.json events: true).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L17-59 convert · L62-116 events"""
import contextlib, math, os, re, time
import os.path as osp
from typing import Literal

from _kit.jsonio import dumps, read_json, read_text, write_atomic
from _kit.os_ import start_detached, stop_process

from .common import Throw, as_list, exe, say, throws
from .config import swarm_config

_UI_KINDS = {'TYPE_VIEW_CLICKED': 'click', 'TYPE_VIEW_LONG_CLICKED': 'click', 'TYPE_VIEW_TEXT_CHANGED': 'type', 'TYPE_WINDOW_STATE_CHANGED': 'screen'}


# ---- convert: touch input dump -> tap / swipe; uiautomator events -> click (its text), type, screen; device uptime -> epoch ms
def convert_to_lane_events(input_lines, ui_events, uptime, at, size, mx):
    """Correlate getevent touch lines with uiautomator accessibility events -> events sorted by epoch ms."""
    ms = lambda sec: round(at + (sec - uptime) * 1000)
    size, mx = as_list(size), as_list(mx)
    sx = size[0] / (mx[0] + 1) if mx and mx[0] else 1
    sy = size[1] / (mx[1] + 1) if len(mx) > 1 and mx[1] else 1
    out, down, x, y = [], None, 0, 0
    for l in as_list(input_lines):
        m = re.match(r'(?i)^\[\s*([\d.]+)\]\s+\S+:\s+(EV_\w+)\s+(\w+)\s+(\w+)', l)
        if not m:
            continue
        t, code, val = float(m.group(1)), m.group(3).upper(), m.group(4).upper()
        if code == 'ABS_MT_POSITION_X':
            x = int(val, 16) * sx
        elif code == 'ABS_MT_POSITION_Y':
            y = int(val, 16) * sy
        elif code == 'BTN_TOUCH' and val == 'DOWN':
            down = {'t': t, 'x': None, 'y': None}
        elif code == 'SYN_REPORT' and down and down['x'] is None:
            down['x'], down['y'] = x, y
        elif code == 'BTN_TOUCH' and val == 'UP' and down:
            dx, dy = down['x'] or 0, down['y'] or 0   # $null arithmetic = 0
            moved = math.sqrt((x - dx) ** 2 + (y - dy) ** 2) > 0.02 * size[0]
            out.append({'at': ms(down['t']), 'action': 'swipe' if moved else 'tap',
                        'target': f'{round(dx)},{round(dy)}' + (f' -> {round(x)},{round(y)}' if moved else ''),
                        'box': [round(dx) - 8, round(dy) - 8, 16, 16]})
            down = None
    for l in as_list(ui_events):
        m = re.search(r'EventType: (TYPE_\w+); EventTime: (\d+)', l)
        kind = _UI_KINDS.get(m.group(1)) if m else None
        if not kind:
            continue
        when = ms(float(m.group(2)) / 1000)
        tm, cm = re.search(r'Text: \[([^\]]*)\]', l), re.search(r'ClassName: ([\w.$]+)', l)
        txt, cls = tm.group(1) if tm else '', cm.group(1) if cm else ''
        taps = [e for e in out if e['action'] == 'tap' and 0 <= when - e['at'] <= 400] if kind == 'click' else []
        if taps:   # the tap that clicked this view: one event with its text
            taps[-1]['text'] = txt
            taps[-1]['action'] = 'click'
            continue
        out.append({'at': when, 'action': kind, 'target': cls, 'text': txt})
    return sorted(out, key=lambda e: e['at'])


# ---- events: start (capture taps + ui events in the background) | stop (write <Out>.events.json)
def _is_adb(pid):
    import psutil
    try:
        return psutil.Process(int(pid)).name().lower().startswith('adb')
    except (psutil.Error, ValueError, TypeError):
        return False


@throws('Events')
def events(action: Literal['start', 'stop'], *, serial, out=''):
    """Start or stop lane event capture for serial, writing <out>.events.json on stop."""
    c = swarm_config()
    adb = c['adb']
    if not c.get('events'):
        say('lane event capture is off: swarm.config.json "events": true turns it on')
        return
    st = osp.join(c['out'], 'events-' + re.sub(r'\W', '_', serial))
    if action == 'start':
        os.makedirs(st, exist_ok=True)
        old = read_json(osp.join(st, 'state.json'))
        old = old if isinstance(old, dict) else {}
        for pid in as_list(old.get('pids')):   # a capture left running: ended, and its first tap setting is kept
            if _is_adb(pid):   # after a crash or reboot the number may be another program's
                stop_process(pid)
        up = float((' '.join(exe(adb, ['-s', serial, 'shell', 'cat', '/proc/uptime'])).split(' ') or ['0'])[0] or 0)
        at = int(time.time() * 1000)
        wm = re.search(r'(\d+)x(\d+)', ' '.join(exe(adb, ['-s', serial, 'shell', 'wm', 'size'])))
        size = [int(wm.group(1)), int(wm.group(2))] if wm else [1080, 2400]
        lp = '\n'.join(exe(adb, ['-s', serial, 'shell', 'get' + 'event', '-lp']))
        mx = [int(m.group(1)) if (m := re.search(rf'ABS_MT_POSITION_{ax}\s*:.*?max (\d+)', lp, re.I)) else 0 for ax in ('X', 'Y')]
        touch = ' '.join(exe(adb, ['-s', serial, 'shell', 'settings', 'get', 'system', 'show_touches'])).strip()
        touch = str(old.get('touch', touch))
        exe(adb, ['-s', serial, 'shell', 'settings', 'put', 'system', 'show_touches', '1'])   # taps show in the video too
        with open(osp.join(st, 'touch.txt'), 'w') as tf, open(osp.join(st, 'ui.txt'), 'w') as uf:
            ge = start_detached(adb, ['-s', serial, 'shell', 'get' + 'event', '-lt'], None, stdout=tf, breakaway=True)
            ui = start_detached(adb, ['-s', serial, 'shell', 'uiautomator', 'events'], None, stdout=uf, breakaway=True)
        write_atomic(osp.join(st, 'state.json'), dumps({'uptime': up, 'at': at, 'size': size, 'max': mx, 'touch': touch, 'pids': [ge, ui]}))
        say(f'events: capturing on {serial} (show taps on) -> phoney.py events stop -Serial {serial} -Out <the recording>')
        return
    if not out:
        raise Throw('events stop: -Out <the recording file> is required (the sidecar is <Out>.events.json)')
    s0 = read_json(osp.join(st, 'state.json'))
    if not isinstance(s0, dict) or not s0:   # a second stop must not overwrite the sidecar it wrote
        raise Throw(f'events stop: no capture is running on {serial}: events start first')
    for pid in as_list(s0.get('pids')):
        if _is_adb(pid):
            stop_process(pid)
    exe(adb, ['-s', serial, 'shell', 'settings', 'put', 'system', 'show_touches', '1' if str(s0.get('touch')) == '1' else '0'])
    lines = lambda n: (read_text(osp.join(st, n)) or '').splitlines()
    ev = convert_to_lane_events(lines('touch.txt'), lines('ui.txt'), float(s0.get('uptime') or 0), int(s0.get('at') or 0), s0.get('size'), s0.get('max'))
    write_atomic(f'{out}.events.json', dumps({'source': 'lane', 'start': None, 'size': as_list(s0.get('size')), 'events': ev}))
    with contextlib.suppress(OSError):   # a finished capture leaves no pids or tap setting behind
        os.remove(osp.join(st, 'state.json'))
    say(f'events: {len(ev)} actions -> {out}.events.json')
