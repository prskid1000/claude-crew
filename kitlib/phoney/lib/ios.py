"""phoney iOS Simulator verbs: install, launch, up, down through xcrun simctl when devices.type is ios (macOS hosts).
phoney.py routes these four here; build and the lease verbs are shared, avd / slim / events / arrange are Android only.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L22-68 install / launch · L71-104 up · L107-131 down"""
from typing import Literal
import os.path as osp

from _kit import cli
from _kit.config import split_list
from _kit.gate import free_gb
from _kit.jsonio import read_json
from _kit.leases import write_lease_log
from _kit.params import num as pnum

from .common import Throw, as_list, num, say, show_output, swarm, swarm_lines, throws, warn
from .config import lane_serial, lane_up, resolve_lane, simctl, swarm_config
from .down import kill_test_browsers, leased_by
from .phone import unstamp
from .up import save_state, turn


# ---- install / launch: the .app onto Simulators
@throws('Install')
def install(*, apk='', serials: list = None, launch: bool = False):
    """Install the .app onto Simulator udids (-Apk default <out>/apk/app.app, -Serials default all lanes, -Launch)."""
    c = swarm_config()
    serials = [s for s in split_list(as_list(serials)) if s] or [str(x.get('serial')) for x in as_list(read_json(c['state'])) if isinstance(x, dict) and x.get('serial')]
    if not serials:
        raise Throw(f"no lane serials (none given, none in {c['state']}): run phoney.py up first, or pass -Serials")
    app = apk or c['appFile']
    if not osp.exists(app):
        raise Throw(f'{app} missing - run phoney.py build')
    failed = []
    for s in serials:
        if app != c['appFile']:
            unstamp(c, s)
        r = simctl('install', s, app)
        if r.code:
            warn(f"{s} : install failed ({' '.join(swarm_lines(r))})")
            failed.append(s)
            continue
        say(f'{s} : app installed')
        if launch:
            br = swarm('launch', '-Serial', s)
            show_output(br)
            failed += [s] if br.code else []
    if failed:
        raise Throw(f"app install or launch failed on {', '.join(failed)}")


@throws('Launch')
def launch(*, serial, no_force_stop: bool = False, clear: bool = False, stop: bool = False):
    """Start, restart, clear (reinstall), or stop (-Stop) the configured app on a Simulator."""
    c = swarm_config()
    pkg = str(c['app'].get('package') or '')
    if stop:
        say(*simctl('terminate', serial, pkg).out.splitlines(), f'{serial} : app closed')
        return
    if clear:
        say(*simctl('uninstall', serial, pkg).out.splitlines())
        r = simctl('install', serial, c['appFile'])
        say(*r.out.splitlines())
        if r.code:
            raise Throw(f"{serial} : install failed: {' '.join(swarm_lines(r))}")
    r = simctl('launch', *([] if no_force_stop else ['--terminate-running-process']), serial, pkg)
    if r.code:
        raise Throw(f"{serial} : {pkg} did not start: {' '.join(swarm_lines(r))}")
    say(f'{serial} : app launched')


# ---- up: memory turn, boot, bootstatus wait, swarm.json, install (no window arrange: Simulator.app places its own)
@cli.aliases(lanes=['Lane'])
@throws('Up')
def up(*, count: int = 0, lanes: list = None, cold_boot: bool = False, mode: Literal['Release', 'None'] = 'Release', headless: bool = False,
       show_all: bool = False):
    """Boot Simulator lanes (-Count or -Lanes) and install if Mode=Release; -ColdBoot, -Headless, -ShowAll are Android flags, accepted."""
    c = swarm_config()
    alls = c['lanes']
    lanes = [resolve_lane(x) for x in split_list(as_list(lanes)) if x] or [str(l.get('name')) for l in alls[:count if count > 0 else len(alls)]]
    out = []
    for name in lanes:
        l = next((x for x in alls if x.get('name') == name), None)
        if not l:
            raise Throw(f"unknown lane {name} (swarm.config.json lanes: {', '.join(str(x.get('name')) for x in alls)})")
        if not l.get('udid'):
            warn(f'{name} not started: no udid (xcrun simctl create <name> <device type> <runtime>, its udid into lanes[])')
            continue
        if not lane_up(l):
            if not turn(c, 'simulator', name, pnum('devices.simulatorGB')):
                continue
            simctl('boot', l['udid'])
            say(*swarm_lines(simctl('bootstatus', l['udid'], '-b', timeout=1800))[-1:])   # param-ok: hang bound
            if not lane_up(l):
                warn(f'{name} not started: the Simulator is not booted after simctl boot (xcrun simctl list devices)')
                continue
        out.append({'lane': name, 'serial': l['udid'], 'ios': True})
        say(f'{name} ready: {l["udid"]}')
    save_state(c, lanes, out)
    if mode != 'None' and out:
        r = swarm('install', '-Serials', ','.join(o['serial'] for o in out))
        show_output(r)
        if r.code:
            raise Throw('the app install failed (lines above); the Simulators are up')
    say(f'swarm.json written; free RAM now {num(free_gb())} GB')


# ---- down: simctl shutdown, headless test browsers killed
@cli.aliases(lanes=['Lane'])
@throws('Down')
def down(*, lanes: list = None, keep_browsers: bool = False):
    """Shut down Simulator lanes (-Lanes, default all not leased). Headless test browsers are killed only by a down of all, unless -KeepBrowsers."""
    lanes, failed = [resolve_lane(x) for x in split_list(as_list(lanes)) if x], []
    for l in [x for x in swarm_config()['lanes'] if not lanes or x.get('name') in lanes]:
        name, serial = l.get('name'), lane_serial(l)
        if not lanes and (by := leased_by(name)):
            say(f'{name} left running: leased by {by} (down -Lanes {name} stops it)')
        elif l.get('udid') and lane_up(l):
            r = simctl('shutdown', serial)
            if r.code:
                warn(f"{name} ({serial}) did not stop: {' '.join(swarm_lines(r))}")
                failed.append(name)
                continue
            say(f'{name} ({serial}) stopped')
            write_lease_log('down', 'lane', name)
        else:
            say(f'{name} not running')
    if not keep_browsers and not lanes:
        kill_test_browsers()
    say(f'free RAM now {num(free_gb())} GB')
    if failed:
        raise Throw(f"shutdown failed on {', '.join(failed)}")
