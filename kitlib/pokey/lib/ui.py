"""pokey ui: drive the app on your leased phone per devices.type (android: ui_android, ios: ui_ios, none: NOT_TESTED); `ui login` = users.ui_login.
Usage: verb `ui <action> [arg] [arg2] [arg3] [arg4]` | `ui login -Target t -As a [-Serial s] [-Tenant x]` (pokey.py VERBS); ui_call(action, *args)
-> lines for in-process callers (an exit of the action exits the process, as the old script did). Exit codes: 0 ok · 1 NOT FOUND / TIMEOUT / failed ·
2 usage. Sections: L13 shared · L48 verb"""
import sys

from _kit import adapters, cli
from _kit.config import setting


# ---- shared: the actions' exits, Find, the device registry
class UiExit(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def find(nodes, w):
    """Text (exact, then contains; case-insensitive) or #<id suffix>."""
    if w.startswith('#'):
        return next((n for n in nodes if n['rid'] and n['rid'].lower().endswith(w[1:].lower())), None)
    lw = w.lower()
    return next((n for n in nodes if n['text'].lower() == lw), None) or next((n for n in nodes if lw in n['text'].lower()), None)


def tapped(n, w):
    return f"tapped {'#' + n['rid'] if w.startswith('#') else chr(39) + n['text'] + chr(39)} at {n['x']},{n['y']}"


def warn(msg):
    print(f'WARNING: {msg}', file=sys.stderr)


def mark(f, rects):
    """shotmark's boxes through pokey annotate (Pillow); without it the screenshot stays unmarked."""
    from pokey.lib import annotate
    if rects and not annotate.available():
        warn('marks need pokey.py annotate (Pillow): screenshot saved unmarked - name the element in the check note')
        rects = []
    if rects:
        annotate.annotate(f, rect=rects)
    return f'saved {f}' + (f' with {len(rects)} mark(s)' if rects else '')


def _run(action, args, emit):
    """devices.type none | ios | android -> the action; returns its exit code."""
    dt = setting('devices.type', 'none')
    if dt == 'none':
        emit('no devices (devices.type none): app checks are NOT_TESTED')
        return 1
    mod = __import__('pokey.lib.ui_ios' if dt == 'ios' else 'pokey.lib.ui_android', fromlist=['run'])
    try:
        return mod.run(action, (list(args) + ['', '', '', ''])[:4], emit) or 0
    except UiExit as e:
        return e.code


# ---- verb: pokey ui
def invoke_ui(action='dump', arg='', arg2='', arg3='', arg4=''):
    """Invoke-Ui: one action, its lines printed as they come."""
    return _run(action, [arg, arg2, arg3, arg4], lambda x: print(x, flush=True))


def ui(*tokens):
    """The ui verb: `ui login ...` -> users.ui_login, else an action."""
    from pokey.lib.users import ui_login
    fn = ui_login if tokens and str(tokens[0]).lower() == 'login' else invoke_ui
    args, named = cli.parse(fn, list(tokens[1:] if fn is ui_login else tokens), 'ui')
    return fn(*args, **named)


def ui_call(action, *args):
    """An action in-process -> its lines; a failing action ends the process with its code (its lines printed first)."""
    out = []
    rc = _run(action, args, out.append)
    if rc:
        for x in out:
            print(x)
        sys.exit(rc)
    return out


_UI = lambda a, v: invoke_ui(v, *(str(a.get(k) or '') for k in ('arg', 'arg2', 'arg3', 'arg4')))   # noqa: E731
ANDROID = ('dump', 'tap', 'tapid', 'tapxy', 'type', 'clear', 'key', 'swipe', 'openurl', 'shot', 'shotmark', 'wait', 'photo', 'log', 'mic')
adapters.register('device', 'android', {v: _UI for v in ANDROID})   # parity.json device: android all, ios all but photo / mic
adapters.register('device', 'ios', {v: _UI for v in ANDROID if v not in ('photo', 'mic')})
adapters.register('device', 'none', {})
