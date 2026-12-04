"""phoney arrange: phoney/lib/arrange.py L1-40 (Invoke-Arrange: visible emulator windows in a row on the main monitor, Windows).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L10 windows · L31 arrange"""
import os, re

from .common import say, warn
from .config import lane_names, swarm_config


# ---- windows: top-level windows titled 'Android Emulator - <lane>:' (Win32 via ctypes)
def _emulator_windows(user32, wt):
    import ctypes
    found = []

    def each(h, _):
        if user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            if n:
                b = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(h, b, n + 1)
                m = re.search(r'Android Emulator - (\w+):', b.value)
                if m:
                    found.append((m.group(1), h))
        return True
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.EnumWindows.argtypes = [proc, wt.LPARAM]
    user32.EnumWindows(proc(each), 0)
    return found


# ---- arrange: lane-order row of equal windows centred on the main monitor (physical px)
def arrange(*, gap: int = 16, height_share: float = 0.78):
    """Invoke-Arrange: -Gap px between windows, -HeightShare of the monitor's height."""
    if os.name != 'nt': return say('window arranging is Windows-only (Win32 APIs): skipped - place emulator windows by hand or use phoney.py up -Headless')
    import ctypes
    from ctypes import wintypes as wt

    class MONITORINFO(ctypes.Structure):
        _fields_ = [('cb', wt.DWORD), ('rc', wt.RECT), ('work', wt.RECT), ('flags', wt.DWORD)]
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.MonitorFromPoint.restype = wt.HMONITOR
    user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
    # 64-bit handles: declared types, never ctypes' int default
    for fn, at in (('IsWindowVisible', [wt.HWND]), ('GetWindowTextLengthW', [wt.HWND]), ('GetWindowTextW', [wt.HWND, wt.LPWSTR, ctypes.c_int]),
                   ('ShowWindow', [wt.HWND, ctypes.c_int]), ('GetWindowRect', [wt.HWND, ctypes.POINTER(wt.RECT)]),
                   ('SetWindowPos', [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT])):
        getattr(user32, fn).argtypes = at
    user32.SetProcessDPIAware()
    mi = MONITORINFO()
    mi.cb = ctypes.sizeof(mi)
    user32.GetMonitorInfoW(user32.MonitorFromPoint(wt.POINT(0, 0), 1), ctypes.byref(mi))   # point 0,0; 1 = primary
    work = mi.work
    mw, mh = work.right - work.left, work.bottom - work.top
    order = lane_names(swarm_config())
    wins = sorted(_emulator_windows(user32, wt), key=lambda x: order.index(x[0]) if x[0] in order else -1)
    if not wins:
        say('no emulator windows found')
        return
    for _, h in wins:
        user32.ShowWindow(h, 9)
    # size from the first phone's aspect
    r = wt.RECT()
    user32.GetWindowRect(wins[0][1], ctypes.byref(r))
    h = round(mh * height_share)   # [int] rounds half to even, like round()
    w = round((r.right - r.left) * h / ((r.bottom - r.top) or 1))
    total = len(wins) * (w + gap) - gap
    x, y = work.left + max(0, round((mw - total) / 2)), work.top + max(0, round((mh - h) / 2))
    placed = []
    for lane, hw in wins:
        user32.SetWindowPos(hw, None, x, y, w, h, 0x0004)   # NOZORDER
        placed.append(f'{lane} at x={x}')
        x += w + gap
    if total > mw:
        warn('windows are wider than the main monitor - they overlap')
    say(f"main monitor {mw}x{mh}: {', '.join(placed)} (y={y})")
