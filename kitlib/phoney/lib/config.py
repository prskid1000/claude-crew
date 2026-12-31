"""phoney config: swarm.config.json loading with defaults, lane resolution helpers, and the lane AVD template.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L64-205 base"""
import os, platform, re
import os.path as osp
from shutil import which

from _kit.config import bird_name, setting
from _kit.jsonio import read_json
from _kit.os_ import exe_name, sys_procs
from _kit.params import param
from _kit.paths import SKILLS, kit_path
from _kit.proc import run_exe
from crafty.lib.android_sdk import android_sdk

from . import app_kinds
from .common import IS_WIN, Throw, as_list, exe, props, warn

HERE = osp.join(SKILLS, 'phoney')   # skills/phoney: the machine file swarm.config.json stays there (code: kitlib/phoney)
_CFG = None
PHONE_GB = float(param('gate.kindGB.emulator'))   # one key (_renamed: devices.phoneGB)
AVD_TEMPLATE = r"""AvdId={{NAME}}
PlayStore.enabled={{PLAY}}
abi.type={{ABI}}
avd.ini.encoding=UTF-8
disk.dataPartition.size=16G
fastboot.forceFastBoot=yes
hw.accelerometer=yes
hw.audioInput=yes
hw.battery=yes
hw.camera.back=virtualscene
hw.camera.front=emulated
hw.cpu.arch={{ARCH}}
hw.cpu.ncore=4
hw.dPad=no
hw.device.name={{DEVICE}}
hw.gps=yes
hw.gpu.enabled=yes
hw.gpu.mode=host
hw.gyroscope=yes
hw.keyboard=yes
hw.lcd.density=480
hw.lcd.height=2856
hw.lcd.width=1280
hw.mainKeys=no
hw.ramSize=4096
hw.sdCard=yes
hw.sensors.light=yes
hw.sensors.magnetic_field=yes
hw.sensors.orientation=yes
hw.sensors.pressure=yes
hw.sensors.proximity=yes
hw.trackBall=no
image.sysdir.1=system-images\{{API}}\{{TAG}}\{{ABI}}\
skin.name={{DEVICE}}
skin.path={{SDK}}\skins\{{DEVICE}}
tag.id={{TAG}}
tag.ids={{TAG}}
target={{API}}
vm.heapSize=2048
hw.audioOutput=no""".replace('\n', '\r\n')   # a here-string on Windows: CRLF lines


# ---- base: shared helpers of this module
def host_arm():
    """The host's own ABI (no translation)."""
    if IS_WIN:
        return 'ARM64' in f"{os.environ.get('PROCESSOR_ARCHITEW6432', '')} {os.environ.get('PROCESSOR_ARCHITECTURE', '')}"
    return bool(re.search('arm64|aarch64', platform.machine()))


def swarm_config():
    """Load and cache swarm.config.json with app, SDK tool, output, and lane AVD defaults."""
    global _CFG
    if _CFG is not None:
        return _CFG
    f = osp.join(HERE, 'swarm.config.json')
    if not osp.isfile(f):
        raise Throw(f"Missing {f} - bossy.py setup -WriteLocal writes it; then set 'app'")
    c = read_json(f)
    if not isinstance(c, dict):
        raise Throw(f'{f}: not a JSON object')
    if not c.get('avdDir'):
        c['avdDir'] = os.environ.get('ANDROID_AVD_HOME') or f"{osp.expanduser('~')}/.android/avd"
    c['kind'] = str(setting('devices.type', 'none'))
    if not isinstance(c.get('app'), dict):
        c['app'] = {}
    app = c['app']
    if not app.get('kind'):
        app['kind'] = 'ios' if c['kind'] == 'ios' else 'native'   # react-native, kmp, flutter, maui, capacitor: set app.kind
    if not app.get('buildTask'):
        app['buildTask'] = 'assembleDebug' if app['kind'] in ('native', 'kmp') else 'assembleRelease'
    if not app.get('apkGlob'):
        v = 'release' if re.search('Release', app['buildTask'], re.I) else 'debug'
        app['apkGlob'] = f"{'composeApp' if app['kind'] == 'kmp' else 'app'}/build/outputs/apk/{v}/*.apk"
    if app['kind'] not in ('react-native', 'native', 'kmp') and not (app.get('buildCmd') and app.get('artifact')):
        app_kinds.set_app_kind_preset(app)
    for k, d in (('permissions', []), ('localReverse', []), ('localManifests', ['src/debugOptimized/AndroidManifest.xml', 'src/debug/AndroidManifest.xml'])):
        if not app.get(k):
            app[k] = d
    sdk = android_sdk()
    c['adb'] = osp.join(sdk, 'platform-tools', exe_name('adb'))
    c['emulator'] = osp.join(sdk, 'emulator', exe_name('emulator'))
    c['dir'] = HERE
    out = str(c['outDir']) if c.get('outDir') else kit_path('android-swarm')
    apk_dir = osp.join(out, 'apk')
    os.makedirs(apk_dir, exist_ok=True)
    c.update(out=out, apkDir=apk_dir, appFile=osp.join(apk_dir, 'app.app' if c['kind'] == 'ios' else 'app.apk'))
    # lane AVD: neutral defaults < swarm.config.json avd < devices.avd (settings layers, owner 2026-12-01)
    av = {'abi': 'arm64-v8a' if host_arm() else 'x86_64', 'api': 'android-35', 'device': 'pixel_7', 'tag': 'google_apis', 'gpu': 'host'}
    for src in (c.get('avd'), setting('devices.avd', None)):
        for k, v in props(src):
            if str(v if v is not None else '') != '':
                av[k] = v
    c['avd'] = av
    c['state'] = osp.join(out, 'swarm.json')
    c['lanes'] = [l for l in as_list(c.get('lanes')) if isinstance(l, dict)]
    _CFG = c
    return c


def lane_names(c):
    return [str(l.get('name')) for l in c['lanes']]


def resolve_lane(name):
    """Map lane-<nn> or the n-th bird name to the corresponding configured lane name, else return name."""
    pl = swarm_config()['lanes']
    if not name or name in lane_names(swarm_config()):
        return name
    m = re.fullmatch(r'lane-(\d{2,})', name)
    pn = int(m.group(1)) if m else next((i for i in range(1, len(pl) + 1) if bird_name(i).lower() == name.lower()), 0)
    return str(pl[pn - 1].get('name')) if 1 <= pn <= len(pl) else name


def snapshot_flag(c, name, cold):
    """SnapshotFlag: keep the golden snapshot (-no-snapshot-save) unless cold or it is older than the emulator / AVD config."""
    snap = osp.join(c['avdDir'], f'{name}.avd', 'snapshots', 'default_boot', 'snapshot.pb')
    if cold or not osp.isfile(snap) or setting('devices.snapshotSave', False):
        return []
    t = osp.getmtime(snap)
    newer = [p for p in (c['emulator'], osp.join(c['avdDir'], f'{name}.avd', 'config.ini')) if osp.exists(p) and osp.getmtime(p) > t]
    return [] if newer else ['-no-snapshot-save']


def emu_procs(port):
    return [p for p in sys_procs('^(emulator|qemu-system)') if re.search(rf'-port\s+{port}\b', p['CommandLine'] or '')]


def lane_serial(l):
    return str(l['udid']) if l.get('udid') else f"emulator-{l.get('port')}"   # ios lanes: the Simulator's udid


def simctl(*args, timeout=600):
    """xcrun simctl <args> -> ExeResult (macOS only: the dispatch refuses ios elsewhere)."""
    return run_exe('xcrun', ['simctl', *[str(a) for a in args]], timeout=timeout)


def lane_avd(l):
    """lanes[].avd adopts an existing AVD by name; default the lane name."""
    return str(l.get('avd')) if str(l.get('avd') or '') else str(l.get('name'))


def avd_elsewhere(l):
    """Emulators running this lane's AVD on another port (the owner's own window)."""
    n = re.escape(lane_avd(l))
    return [p for p in sys_procs('^(emulator|qemu-system)') if re.search(rf'''(?:-avd[\s=]+|(?<=\s)@)["']?{n}["']?(?:\s|$)''', p['CommandLine'] or '')
            and not re.search(rf"-ports?[\s=]+{l.get('port')}\b", p['CommandLine'] or '')]


def lane_cap(l, cap):
    return bool(l) and cap in [x for x in as_list(l.get('caps')) if x]


def lane_limits(l):
    """Return capability summary (play, camera, push, unsupported) for a lane."""
    if swarm_config()['kind'] == 'ios':
        return {'play': 'none (a Simulator has no Play Store)', 'camera': 'none (no Simulator camera)', 'push': 'simctl push (no device token)',
                'unsupported': 'hardware barcode scanner, Bluetooth printer, NFC, real GPS: a tester on a real device'}
    return {'play': 'on' if lane_cap(l, 'play') else 'off (slim): acquire -Cap play', 'camera': 'virtual scene (back), emulated image (front)',
            'push': "needs the lane's FCM token", 'unsupported': 'hardware barcode scanner, Bluetooth printer, NFC, real GPS: a tester on a real device'}


def lane_waiter(w, names):
    """Return True if waiter w accepts any lane in names (-Cap lanes, else -Lane, else any)."""
    if w.get('lanes'):
        return any(x in names for x in as_list(w['lanes']))
    return not w.get('lane') or w['lane'] in names


def lane_up(l):
    """Return True if lane l is currently booted (Simulator udid booted on ios, or adb 'device' online)."""
    c = swarm_config()
    if c['kind'] == 'ios':
        u = str(l.get('udid') or '')   # no udid: no Simulator yet, down ('' is in every string)
        return bool(u) and u in ' '.join(simctl('list', 'devices', 'booted', timeout=60).out.splitlines())   # param-ok: hang bound
    rows = exe(c['adb'], ['devices'])
    if not rows and which(c['adb']):   # a hung adb server: no answer is not "down" (a healthy phone was killed for it)
        warn('adb gives no answer: its server is started again')
        for a in ('kill-server', 'start-server'):
            exe(c['adb'], [a], timeout=30)   # param-ok: hang bound
        rows = exe(c['adb'], ['devices'])
        if not rows:
            raise Throw(f"adb gives no answer ({c['adb']} devices), {l.get('name')} may be up: nothing was changed; end the hung adb process, then run this again")
    return any(re.match(rf"^emulator-{l.get('port')}\s+device", x) for x in rows)
