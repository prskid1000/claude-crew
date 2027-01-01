"""phoney down: stop running lanes, remove adb port reverses, and kill headless test browsers.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L18-69 down"""
import re

from _kit import cli
from _kit.config import split_list
from _kit.gate import free_gb
from _kit.leases import live, write_lease_log
from _kit.os_ import stop_process, sys_procs

from .common import as_list, exe, num, say, throws, wait_poll
from .config import emu_procs, lane_serial, resolve_lane, swarm_config

_BROWSERS = r'(?i)^(chrome|msedge|chromium(-browser)?|chrome-headless-shell|headless_shell|google chrome|microsoft edge|firefox|MiniBrowser|WebKitWebProcess)(\.exe)?$'


# ---- down: emu kill, verified; a snapshot is saved only without -no-snapshot-save
@cli.aliases(lanes=['Lane'])
@throws('Down')
def down(*, lanes: list = None, keep_browsers: bool = False):
    """Shut down running lanes (-Lanes, default all not leased). Headless test browsers are killed only by a down of all, unless -KeepBrowsers."""
    lanes = [resolve_lane(x) for x in split_list(as_list(lanes)) if x]
    c = swarm_config()
    adb = c['adb']
    for l in [x for x in c['lanes'] if not lanes or x.get('name') in lanes]:
        serial, name = lane_serial(l), l.get('name')
        if not lanes and (by := leased_by(name)):
            say(f'{name} left running: leased by {by} (down -Lanes {name} stops it)')
            continue
        online = any(re.match(rf'^{serial}\s+device', x) for x in exe(adb, ['devices']))
        if online or emu_procs(l.get('port')):   # hung (offline or not listed): it still holds its memory
            # `emu kill` may be ignored: verify, then force-stop
            listed = lambda: any(re.match(rf'^{serial}\s', x) for x in exe(adb, ['devices']))
            if online:
                say(*exe(adb, ['-s', serial, 'reverse', '--remove-all']))
                exe(adb, ['-s', serial, 'emu', 'kill'])
                i = 0
                while i < 45 and listed():
                    wait_poll(2)
                    i += 1
            if not online or listed():
                for p in emu_procs(l.get('port')):
                    stop_process(p['Id'])
                wait_poll(3)
                say(f"{name} ({serial}) did not stop on request: process killed{' - STILL LISTED, check by hand' if listed() else ''}")
            else:
                say(f'{name} ({serial}) stopped')
            write_lease_log('down', 'lane', name)
        else:
            say(f'{name} not running')
    if not keep_browsers and not lanes:   # one phone down: the browsers are other testers'
        kill_test_browsers()
    say(f'free RAM now {num(free_gb())} GB')


def leased_by(name):
    """The agent whose live lease holds lane name, else ''."""
    from .phone import _dirs, _lease
    o = _lease(_dirs()[0], name) or {}
    return str(o.get('agent') or '') if o and live(o) else ''


def kill_test_browsers():
    """Kill the headless test browsers (lib/browser.py profiles); ios.py down uses it too."""
    hc = [p for p in sys_procs(_BROWSERS) if re.search(r'(?i)--?headless|-juggler', p['CommandLine'] or '') and re.search('(?i)chrome-profiles', p['CommandLine'] or '')]
    for p in hc:
        stop_process(p['Id'])
    say(f'killed {len(hc)} headless test browser processes')
