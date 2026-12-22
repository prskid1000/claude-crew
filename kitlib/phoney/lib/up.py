"""phoney up: boot lanes, run slim once, apply settings, install the APK, and update swarm.json (run by acquire).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L23-53 helpers · L56-168 up"""
import datetime, json, os, re
import os.path as osp
from typing import Literal

from _kit import cli, gate as kit_gate
from _kit.config import split_list
from _kit.jsonio import dumps, read_text, write_atomic
from _kit.locks import locked
from _kit.paths import kit_path
from _kit.os_ import start_detached, stop_process
from _kit.params import num as pnum
from _kit.proc import pid_start

from . import arrange as arrange_mod
from .common import (IS_WIN, Throw, as_list, created, exe, gate, now_s, num, say, show_output as _show, swarm, throws,
                     wait_poll, warn)
from .config import PHONE_GB, avd_elsewhere, emu_procs, lane_avd, lane_cap, lane_up, resolve_lane, snapshot_flag, swarm_config


# ---- helpers: the gate turn, the window rule, the swarm.json merge
def _turn_minutes():
    """KIT_SWARM_TURN_MIN (phone.py's RAM queue sets 1), else 30; empty or not a number: 30."""
    try:
        return max(1, int(float(os.environ.get('KIT_SWARM_TURN_MIN') or 30)))
    except (ValueError, OverflowError):
        return 30


def turn(c, what, name, gb):
    """Fair turn + memory: crafty gate; False = no turn (a warning). ios.py boots Simulators through it too."""
    r = gate('-Dir', c['dir'], '-Cmd', f'exit 0 #{what} {name}', '-NeedGB', num(gb), '-WaitMinutes', _turn_minutes())
    say(*(r.out or '').splitlines()[-1:])
    if r.code:
        warn(f'{name} not started: no memory turn within {_turn_minutes()} min')
    return not r.code


def _visible(c, l, show_all):
    """A window only with -ShowAll or headless: false (lane, else swarm.config.json)."""
    return bool(show_all or l.get('headless') is False or (l.get('headless') is None and c.get('headless') is False))


def save_state(c, lanes, out):
    """swarm.json: these lanes' rows replace their old ones (empty / corrupt file = none)."""
    with locked(c['state']):
        try:
            prev = [x for x in as_list(json.loads(read_text(c['state']) or 'null')) if isinstance(x, dict) and x.get('lane') and x['lane'] not in lanes]
        except ValueError:
            prev = []
        write_atomic(c['state'], dumps(prev + out))


# ---- up: boot (gate + GPU turn), wait, slim, settings, swarm.json, arrange, install
@cli.aliases(lanes=['Lane'])
@throws('Up')
def up(*, count: int = 0, lanes: list = None, cold_boot: bool = False, mode: Literal['Release', 'None'] = 'Release', headless: bool = False,
       show_all: bool = False):
    """Boot lanes (-Count or -Lanes, -ColdBoot, -Mode Release|None, -Headless, -ShowAll) and install if Mode=Release."""
    c = swarm_config()
    adb = c['adb']
    on_gpu = bool(re.match(r'^(host|auto|)$', str(c['avd'].get('gpu') or '')))   # software rendering uses no GPU memory: no GPU lease
    alls = c['lanes']
    lanes = [resolve_lane(x) for x in split_list(as_list(lanes)) if x]
    if not lanes:
        lanes = [str(l.get('name')) for l in alls[:count if count > 0 else len(alls)]]
    ledger = kit_path('build-gate', create=True)
    out, boot_min = [], pnum('devices.bootMinutes')
    for name in lanes:
        l = next((x for x in alls if x.get('name') == name), None)
        if not l:
            raise Throw(f"unknown lane {name} (swarm.config.json lanes: {', '.join(str(x.get('name')) for x in alls)})")
        serial, port = f"emulator-{l.get('port')}", l.get('port')
        # leftover not 'device': within devices.bootMinutes + 2 booting, older hung
        left = emu_procs(port)
        if left and not lane_up(l):
            age = round(min((datetime.datetime.now() - created(p)).total_seconds() / 60 for p in left))
            if age < boot_min + 2 and any(p['Name'].startswith('qemu-system') for p in left):
                say(f'{name} is already booting ({age} min) ...')
                out.append({'lane': name, 'serial': serial, 'port': port})
                continue
            warn(f"{name}: killing a dead/hung emulator on port {port} (adb not 'device' after {age} min)")
            for p in left:
                stop_process(p['Id'])
            wait_poll(2)
        if not lane_up(l):
            ae = avd_elsewhere(l)
            if ae:
                warn(f"{name} not started: AVD {lane_avd(l)} already runs outside the lane (pid {', '.join(str(p['Id']) for p in ae)}): close that emulator first")
                continue
            # the GPU (gpu.exclusive): no boot while another GPU kind holds it, nor under minFreeMB free; the caller's queue retries
            if on_gpu and not kit_gate.use_gpu('emulator', name, wait_minutes=_turn_minutes(), min_free_mb=2048):
                refused = kit_gate.GPU_REFUSED or {}
                warn(f"lane {name}: {refused.get('holder')}; not started: no memory turn" if refused.get('vram') else f'{name} not started: no memory turn (waiting for GPU)')
                continue
            if not turn(c, 'emulator', name, PHONE_GB):
                continue
            avd_name = lane_avd(l)
            ini = osp.join(c['avdDir'], f'{avd_name}.avd', 'emulator-user.ini')
            if not l.get('avd') and osp.isdir(osp.dirname(ini)):   # same window on every boot
                with open(ini, 'w', encoding='ascii') as fh:
                    fh.write('window.scale = 0.220000\nresizable.config.id = -1\nposture = 0\n')
            # mic = pokey.py ui mic (gRPC injectAudio with a token); injected audio reaches the guest only with -allow-host-audio
            a = ['-avd', avd_name, '-port', port, '-grpc', int(port) + 3000, '-grpc-use-token', '-allow-host-audio', '-gpu', c['avd'].get('gpu'), '-no-boot-anim']
            if cold_boot:
                a.append('-no-snapshot-load')
            a += snapshot_flag(c, avd_name, cold_boot)
            if headless or not _visible(c, l, show_all):
                a.append('-no-window')
            if IS_WIN:   # not our child (survives tool timeouts), no window
                try:
                    start_detached(c['emulator'], a, osp.dirname(c['emulator']), breakaway=True)
                except OSError as e:
                    raise Throw(f'could not start {name} ({e})') from None
            else:
                if not osp.exists(c['emulator']):
                    raise Throw(f"no emulator at {c['emulator']} - set ANDROID_HOME (or ANDROID_SDK_ROOT)")
                with open(osp.join(c['out'], f'emulator-{name}.log'), 'w') as lf:   # stdout given: its own session, no setsid needed
                    start_detached(c['emulator'], a, osp.dirname(c['emulator']), stdout=lf)
            say(f'{name} booting on {serial} ...')
            # gate ledger entry: the booting emulator's memory
            wait_poll(3)
            qs = sorted(emu_procs(port), key=created, reverse=True)
            if qs and on_gpu:   # the running emulator holds the GPU until it exits
                kit_gate.use_gpu('emulator', name, pid=qs[0]['Id'], wait_minutes=0)
            if qs:
                q = qs[0]['Id']
                write_atomic(osp.join(ledger, f'{q}.json'), dumps({'pid': q, 'start': pid_start(q), 'need': PHONE_GB, 'kind': 'emulator', 'cmd': f'emulator {name}',
                                                                  'dir': c['dir'], 'started': now_s()}))
        out.append({'lane': name, 'serial': serial, 'port': port})
    ready = []
    for o in out:
        # bounded wait: wait-for-device hangs if it dies
        booted = False
        for _ in range(int(boot_min * 20)):   # a poll every 3 s
            if any('1' in x for x in exe(adb, ['-s', o['serial'], 'shell', 'getprop', 'sys.boot_completed'])):
                booted = True
                break
            wait_poll(3)
        if not booted:
            warn(f"{o['lane']} did not finish booting in {num(boot_min)} min: killed (a hidden emulator keeps its RAM)")
            for p in emu_procs(o['port']):
                stop_process(p['Id'])
            continue
        ready.append(o)
        if not any('slimmed' in x for x in exe(adb, ['-s', o['serial'], 'shell', 'cat /sdcard/.qa-slimmed 2>/dev/null'])):
            _show(swarm('slim', '-Serial', o['serial']))
        # a lane slimmed before it got the play capability: its store back on
        if lane_cap(next((x for x in alls if x.get('name') == o['lane']), None), 'play'):
            exe(adb, ['-s', o['serial'], 'shell', 'pm', 'enable', 'com.android.vending'])
        for k in ('window_animation_scale', 'transition_animation_scale', 'animator_duration_scale'):
            say(*exe(adb, ['-s', o['serial'], 'shell', 'settings', 'put', 'global', k, '0']))
        say(f"{o['lane']} ready: {o['serial']}")
    out = ready
    save_state(c, lanes, out)
    if not headless and any(l.get('name') in lanes and _visible(c, l, show_all) for l in alls):   # windows appear late
        # poll-ok: three window arranges, no host call
        import contextlib, io
        for _ in range(3):
            wait_poll(4)
            with contextlib.redirect_stdout(io.StringIO()):
                arrange_mod.arrange()
        arrange_mod.arrange()
    if mode != 'None' and out:
        _show(swarm('install', '-Serials', ','.join(o['serial'] for o in out)))
    say(f'swarm.json written; free RAM now {num(kit_gate.free_gb())} GB')
