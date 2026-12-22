"""phoney avd: list, create, and reset Android emulator AVDs from the lane template.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L19-69 helpers · L72-157 avd"""
import os, re, shutil
import os.path as osp
from typing import Literal

from _kit import cli
from _kit.config import setting, split_list
from _kit.jsonio import read_json
from _kit.leases import write_lease_log
from _kit.paths import kit_path
from _kit.os_ import stop_process

from .common import IS_WIN, Throw, as_list, phone_mutex, props, say, swarm, swarm_lines, throws, wait_poll, warn
from .config import AVD_TEMPLATE, emu_procs, lane_avd, lane_cap, lane_names, lane_up, resolve_lane, swarm_config


# ---- helpers: lease holder, a new AVD, a stopped lane
def _holder(leases, l):
    o = read_json(osp.join(leases, f"{l.get('name')}.json"))
    return str(o.get('agent') or '') if isinstance(o, dict) else ''


def _rm(p):
    if osp.isdir(p) and not osp.islink(p):
        shutil.rmtree(p, ignore_errors=True)
    else:
        try:
            os.remove(p)
        except OSError:
            pass


def _new_avd(c, sdk, avd_home, name):
    v = c['avd']
    lane = next((l for l in c['lanes'] if l.get('name') == name), None)
    # a play lane needs a Play Store image, whatever avd.tag the other lanes use
    tag = 'google_apis_playstore' if lane_cap(lane, 'play') and 'playstore' not in str(v['tag']) else str(v['tag'])
    abi, api = str(v['abi']), str(v['api'])
    tpl = (AVD_TEMPLATE.replace('{{ABI}}', abi).replace('{{ARCH}}', re.sub(r'-v8a$', '', abi)).replace('{{API}}', api).replace('{{TAG}}', tag)
           .replace('{{DEVICE}}', str(v['device'])).replace('{{PLAY}}', str('playstore' in tag).lower()))
    sysimg = osp.join(sdk, f'system-images/{api}/{tag}/{abi}')
    if not osp.exists(sysimg):
        raise Throw(f'system image missing: {sysimg} - install it: sdkmanager "system-images;{api};{tag};{abi}" (or set swarm.config.json avd)')
    d = osp.join(avd_home, f'{name}.avd')
    os.makedirs(d, exist_ok=True)
    cfg = tpl.replace('{{NAME}}', name).replace('{{SDK}}', sdk)
    for k, val in props(setting('devices.avd.extra', None)):
        line, rx = f'{k}={val}', rf'(?m)^{re.escape(k)}=[^\r\n]*'
        cfg = re.sub(rx, lambda _m: line, cfg) if re.search(rx, cfg) else cfg.rstrip() + f'\r\n{line}\r\n'
    if not IS_WIN:
        cfg = cfg.replace('\\', '/')   # template uses Windows separators
    with open(osp.join(d, 'config.ini'), 'w', encoding='ascii', newline='') as fh:
        fh.write(cfg)
    with open(osp.join(avd_home, f'{name}.ini'), 'w', encoding='ascii') as fh:
        fh.write('\n'.join(['avd.ini.encoding=UTF-8', f'path={d}', f'path.rel=avd{os.sep}{name}.avd', f'target={api}']) + '\n')
    say(f'{name} created in {avd_home} (first boot takes minutes)')


def _stop_lane(l):
    if lane_up(l):
        say(*swarm_lines(swarm('down', '-Lanes', l.get('name'), '-KeepBrowsers'))[:1])
    # a hung emulator holds the AVD files: kill by port
    left = emu_procs(l.get('port'))
    if left:
        for p in left:
            stop_process(p['Id'])
        wait_poll(2)


# ---- avd: list | create | reset (pokey.py ui assumes the template's resolution)
@cli.aliases(lanes=['Lane'])
@throws('Avd')
def avd(action: Literal['list', 'create', 'reset'], *, lanes: list = None, level: Literal['cold', 'snapshots', 'wipe', 'recreate'] = 'cold',
        no_boot: bool = False, force: bool = False, wipe_adopted: bool = False):
    """List, create, or reset lane AVDs (-Lanes, -Level cold|snapshots|wipe|recreate, -NoBoot, -Force, -WipeAdopted)."""
    lanes = [resolve_lane(x) for x in split_list(as_list(lanes)) if x]
    c = swarm_config()
    sdk, avd_home = osp.dirname(osp.dirname(c['adb'])), c['avdDir']
    leases = kit_path('phones')
    alls = [l for l in c['lanes'] if not lanes or l.get('name') in lanes]
    if lanes:
        bad = [x for x in lanes if x not in lane_names(c)]
        if bad:
            raise Throw(f"unknown lane(s) {', '.join(bad)} (lanes: {', '.join(lane_names(c))})")
    if action == 'list':
        for l in alls:
            st = 'present' if osp.exists(osp.join(avd_home, f'{lane_avd(l)}.avd/config.ini')) else 'MISSING'
            st += f" ({l['avd']}, adopted)" if l.get('avd') else ''
            h = _holder(leases, l)
            say(f"{l.get('name')!s:<8} {'emulator-' + str(l.get('port')):<14} avd={st:<8} {'up' if lane_up(l) else 'down':<5} {f'leased by {h}' if h else ''}")
    elif action == 'create':
        made = []
        for l in alls:
            n = str(l.get('name'))
            if l.get('avd'):
                say(f"{n} uses the existing AVD {l['avd']} (lanes[].avd) - never created")
                continue
            if osp.exists(osp.join(avd_home, f'{n}.avd/config.ini')):
                say(f'{n} exists - kept (reset -Level recreate rebuilds it)')
                continue
            _new_avd(c, sdk, avd_home, n)
            made.append(n)
        if made and not no_boot:
            say(*swarm_lines(swarm('up', '-Lanes', ','.join(made), '-Mode', 'None', '-ColdBoot'))[-3:])
    else:
        if not lanes:
            raise Throw('reset needs -Lanes (never every phone)')
        for l in alls:
            n, h = str(l.get('name')), _holder(leases, l)
            if h and h != 'manual' and not force:
                warn(f'{n} is leased by agent {h} - skipped (wait for it, or -Force)')
                continue
            if l.get('avd') and level == 'recreate':
                warn(f"{n} uses the existing AVD {l['avd']} (lanes[].avd): recreate refused, the kit never rebuilds an AVD it did not make (cold or snapshots reset it)")
                continue
            if l.get('avd') and level == 'wipe' and not wipe_adopted:
                warn(f"{n} uses the existing AVD {l['avd']} (lanes[].avd): wipe erases its data - skipped (the owner's word only: -WipeAdopted; -Force does not)")
                continue
            _stop_lane(l)
            d = osp.join(avd_home, f'{lane_avd(l)}.avd')
            if level == 'snapshots':
                _rm(osp.join(d, 'snapshots'))
                if osp.exists(osp.join(d, 'snapshots')):
                    warn(f'{n}: snapshots could not be deleted (file in use?)')
                else:
                    say(f'{n}: snapshots deleted')
            elif level == 'wipe':
                # factory reset: rebuilt from the system image
                names = [f'{b}{x}' for b in ('userdata-qemu', 'cache', 'encryptionkey') for x in ('.img', '.img.qcow2')] + ['snapshots', 'multiinstance.lock', 'hardware-qemu.ini.lock']
                left = []
                for f in names:
                    _rm(osp.join(d, f))
                    if osp.exists(osp.join(d, f)):
                        left.append(f)
                if left:
                    warn(f"{n}: NOT wiped, could not delete {', '.join(left)} (emulator still running?)")
                else:
                    say(f'{n}: wiped (factory reset)')
            elif level == 'recreate':
                _rm(d)
                _rm(osp.join(avd_home, f'{n}.ini'))
                _new_avd(c, sdk, avd_home, n)
            lf = osp.join(leases, f'{n}.json')
            with phone_mutex():   # any lease on a reset phone is void; acquire and release hold the same mutex
                held = read_json(lf)
                nh = str(held.get('agent') or '') if isinstance(held, dict) else ''
                kept = nh and nh not in (h, 'manual') and not force   # leased while the reset ran
                if not kept:
                    _rm(lf)
            if kept:
                warn(f'{n} was leased by {nh} during the reset - lease kept')
            elif isinstance(held, dict) and held:
                write_lease_log('release', 'lane', n, held, f'avd reset -Level {level}')
            if not no_boot:
                say(*swarm_lines(swarm('up', '-Lanes', n, '-Mode', 'None', '-ColdBoot'))[-2:])
