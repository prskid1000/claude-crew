"""pokey ui on iOS Simulators (devices.type ios; KIT_DEVICE = udid, else the booted one) (lib/ui_ios.py): shot, openurl, log through
xcrun simctl; dump, tap, tapid, tapxy, type, clear, key, swipe, shotmark, wait through idb (fb-idb + idb_companion). photo / mic refuse.
Usage: pokey.lib.ui calls run(action, [arg, arg2, arg3, arg4], emit). Exit codes: run's return (0 ok · 1 NOT FOUND / TIMEOUT · 2 usage); a failed idb raises.
Sections: L16-158 device"""
import json, os, re, time
import os.path as osp

from _kit import adapters
from _kit.paths import kit_path
from _kit.proc import run_exe, which
from pokey.lib.ui import find, mark, tapped, warn

KEYS = {'ENTER': 40, 'RETURN': 40, 'BACK': 41, 'ESCAPE': 41, 'DEL': 42, 'BACKSPACE': 42, 'TAB': 43, 'SPACE': 44}   # HID usage ids (idb ui key)


# ---- device: idb, nodes, screenshot
def tag():
    return os.environ.get('KIT_DEVICE') or 'booted'


def udid():
    return ['--udid', os.environ['KIT_DEVICE']] if os.environ.get('KIT_DEVICE') else []


def idb(*args):
    """Invoke `idb` CLI with given arguments (timeout 120 s) and return stdout."""
    if not which('idb'):
        raise RuntimeError('ios ui: idb not found (pip install fb-idb; brew install facebook/fb/idb-companion)')
    r = run_exe('idb', [str(x) for x in args], timeout=120)   # stderr apart: a companion warning must not break describe-all's JSON; param-ok: hang bound
    if r.code:
        raise RuntimeError(f"idb {' '.join(map(str, args[:2]))} failed (exit {r.code}): {r.err or (r.out.splitlines() or [''])[0]}")
    return r.out


def nodes():
    """The accessibility tree in points: a JSON array (older idb: one element per line)."""
    raw = idb('ui', 'describe-all', *udid(), '--json')
    try:
        els = json.loads(raw)
        els = els if isinstance(els, list) else [els]
    except ValueError:
        els = [json.loads(x) for x in raw.splitlines() if x.strip()]
    out = []
    for el in els:
        fr = el.get('frame') if isinstance(el, dict) else None
        if not fr:
            continue
        lft, up, w, h = (int(fr.get(k) or 0) for k in ('x', 'y', 'width', 'height'))
        out.append({'text': str(el.get('AXLabel') or el.get('AXValue') or ''), 'rid': str(el.get('AXUniqueId') or ''), 'cls': str(el.get('type') or ''),
                    'x': int(lft + w / 2), 'y': int(up + h / 2), 'l': lft, 't': up, 'w': w, 'h': h})
    return out


def shot(name, d=''):
    """Capture an iOS Simulator screenshot into <d>/<name>.png via `xcrun simctl io`."""
    d = d or osp.join(kit_path('shots'), tag())
    os.makedirs(d, exist_ok=True)
    f = osp.join(d, f'{name}.png')
    if osp.exists(f):
        os.remove(f)
    run_exe('xcrun', ['simctl', 'io', tag(), 'screenshot', f], timeout=120)   # param-ok: hang bound
    if not osp.exists(f) or osp.getsize(f) == 0:
        raise RuntimeError(f'screenshot failed (simulator {tag()} not booted?): nothing saved to {f}')
    return f


def shot_scale(f, al):
    """Screenshot pixels per point: the PNG width (IHDR bytes 16-19) / the widest element's right edge."""
    with open(f, 'rb') as fh:
        px = int.from_bytes(fh.read(24)[16:20], 'big')
    pt = max((n['l'] + n['w'] for n in al), default=0)
    return px / pt if pt > 0 else 1


# ---- actions
def run(action, a, emit):
    """Execute a registered iOS Simulator UI action and emit status lines."""
    arg, arg2, arg3, arg4 = a
    ios = adapters.ADAPTERS.get('device', {}).get('ios', {})
    if action not in ios:
        emit(f"ios: no ui {action} (a Simulator has no camera and no audio injection): use {' | '.join(sorted(ios))}, prove the rest on an android lane or by hand")
        return 2
    failed = False

    def tap(n, w):
        nonlocal failed
        if not n:
            failed = True
            return emit(f'NOT FOUND: {w}')
        idb('ui', 'tap', *udid(), n['x'], n['y'])
        emit(tapped(n, w))
    if action == 'dump':
        for n in nodes():
            ed = bool(re.search('TextField|TextView|SearchField', n['cls'], re.I))
            if n['text'] or n['rid'] or ed:
                emit(f"{n['text']} @({n['x']},{n['y']})" + (' [edit]' if ed else '') + (f" #{n['rid']}" if n['rid'] else ''))
    elif action == 'tap':
        tap(find(nodes(), arg), arg)
    elif action == 'tapid':
        tap(find(nodes(), f'#{arg}'), f'#{arg}')
    elif action == 'tapxy':
        idb('ui', 'tap', *udid(), arg, arg2)
        emit(f'tapped {arg},{arg2}')
    elif action == 'type':
        idb('ui', 'text', *udid(), arg)
        emit('typed')
    elif action == 'clear':   # the focused field; arg = deletes
        idb('ui', 'key-sequence', *udid(), *['42'] * (int(arg) if arg else 50))
        emit('cleared')
    elif action == 'key':
        kn = re.sub(r'^KEYCODE_', '', arg, flags=re.I).upper()
        if kn == 'HOME':
            idb('ui', 'button', *udid(), 'HOME')
        elif kn.isdigit() or kn in KEYS:
            idb('ui', 'key', *udid(), str(KEYS.get(kn, kn)))
        else:
            emit(f"ios: key {arg} unknown (a HID usage number, HOME or {' | '.join(sorted(KEYS))})")
            return 2
        emit(f'key {arg}')
    elif action == 'swipe':
        idb('ui', 'swipe', *udid(), arg, arg2, arg3, arg4, '--duration', '0.4')
        emit('swiped')
    elif action == 'openurl':
        r = run_exe('xcrun', ['simctl', 'openurl', tag(), arg], timeout=60)   # param-ok: hang bound
        if r.code:
            raise RuntimeError(f'simctl openurl failed (exit {r.code}): {(r.err or r.out).strip()[-200:]}')
        emit(f'opened {arg}')
    elif action == 'shot':
        emit(f'saved {shot(arg, arg2)}')
    elif action == 'shotmark':   # marks in screenshot pixels (points x scale)
        al = nodes()
        f = shot(arg, arg4)
        sc, rects = shot_scale(f, al), []
        for want in re.split(r'\s*\|\s*', arg2):
            n = find(al, want)
            if n:
                rects.append(f"{int((n['l'] - 3) * sc)},{int((n['t'] - 3) * sc)},{int((n['w'] + 6) * sc)},{int((n['h'] + 6) * sc)},{arg3 or n['text']}")
            else:
                warn(f'NOT FOUND: {want} (screenshot taken without a mark for it)')
        emit(mark(f, rects))
    elif action == 'wait':
        end = time.time() + (int(arg2) if arg2 else 30)
        while time.time() < end:   # poll-ok: bounded by the timeout
            try:
                hit = [n for n in nodes() if arg.lower() in n['text'].lower()]
            except Exception:   # a failed describe is one more try
                hit = []
            if hit:
                emit(f"found '{arg}'")
                return 0
            time.sleep(2)   # param-ok: settle pause
        emit(f"TIMEOUT waiting for '{arg}'")
        return 1
    elif action == 'log':
        pred = f"process == '{arg}'" if arg else 'messageType == error'
        for x in run_exe('xcrun', ['simctl', 'spawn', tag(), 'log', 'show', '--last', '5m', '--style', 'compact', '--predicate', pred], timeout=120).out.splitlines():   # param-ok: hang bound
            emit(x)
    return 1 if failed else 0   # NOT FOUND: the caller must not read it as done
