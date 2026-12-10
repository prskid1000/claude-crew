"""phoney iOS-Simulator variant: device lanes + the app under test when devices.type is ios (macOS hosts).
Usage: phoney.py forwards here when devices.type is ios (main(argv)). Exit codes: 0 ok · 1 problem · 2 usage error.
Sections: L82-240 build · L243-278 install · L281-306 launch · L309-408 avd · L411-529 up · L532-570 down · L573-597 slim ·
  L600-667 arrange · L670-686 main"""
import datetime, glob, json, os, re, shutil, time
import os.path as osp
from typing import Literal

from _kit import cli
from _kit.config import setting, split_list
from _kit.gate import free_gb
from _kit.jsonio import dumps, locked, read_json, read_text, write_atomic
from _kit.paths import kit_path
from _kit.proc import git, git_out, run_exe

from .app_kinds import app_prebuild
from .build import _gate_run, _java_major, _update
from .common import (IS_MAC, IS_WIN, Throw, as_list, copy_file, exe, exe_all, exe_name, gate, now_s, num, props, say, start_detached,
                     stop_proc, swarm, swarm_lines, sys_procs, throws, warn)
from .config import PHONE_GB, emu_procs, lane_names as _names, lane_serial, lane_up, simctl as _simctl, snapshot_flag, swarm_config
from .phone import _child, _rm, acquire, ensure, release, status   # the one lease engine (kind ios inside)

HERE = osp.dirname(osp.dirname(osp.abspath(__file__)))   # kitlib/phoney (swarm.config.json: config.HERE)
USAGE = """lib/ios.py (ios-simulator; phoney.py forwards here when devices.type is ios): device lanes + the app under test. devices.type: none (default: verbs refuse; app checks NOT_TESTED) |
android (emulators) | ios (Simulators, macOS).
  Run: python -X utf8 <kit>/kitlib/phoney/phoney.py <verb> [args]
  acquire -Agent <id> [-Lane <name>] [-Holder <board code>] [-Apk local|<path>] [-Reverse <port>,..] [-NoInstall] [-Cap play]   lease a phone
  ensure -Agent <id> · release -Agent <id> [-Keep] · status
  build [-AppDir <checkout>] [-Local] [-Shared] [-Clean]   apk/app.apk; -Local: release + cleartext apk/app-local.apk
  install [-Apk <path>] [-Serials <s>,..] [-Launch] · launch -Serial <s> [-Clear] [-Stop]
  avd list|create|reset [-Lanes <names>] [-Level cold|snapshots|wipe|recreate]
  up [-Lanes ..] · down [-Lanes ..] · slim -Serial <s> · arrange
In: swarm.config.json (lanes, app, avd), kit.local.json (devices.type, gate floor).
Out: text / JSON (acquire, ensure), APKs in <runtime>/cache/android-swarm.
Exit codes: 0 ok · 1 problem (no phone, boot / install / build failed) · 2 usage error.
Sections: L21 config · L121 phone · L325 build · L474 install · L501 launch · L515 avd · L604 up · L696 down · L726 slim ·
  L753 arrange"""
_NL = '\r\n' if IS_WIN else '\n'   # Set-Content line ends
# iOS-variant AVD template keeps hw.audioInput=no
AVD_TEMPLATE = r"""AvdId={{NAME}}
PlayStore.enabled={{PLAY}}
abi.type={{ABI}}
avd.ini.encoding=UTF-8
disk.dataPartition.size=16G
fastboot.forceFastBoot=yes
hw.accelerometer=yes
hw.audioInput=no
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


# ---- build: lane APK (-Local: local-env APK) through the memory gate; stamp apk/app.json
def _newest(paths, since=None):
    """Newest file or folder (a .app is a folder) written since t0."""
    fs = [p for p in paths if osp.exists(p) and (since is None or osp.getmtime(p) >= since)]
    return max(fs, key=osp.getmtime) if fs else None


def _java_home(c, java_home):
    """JAVA_HOME 24+ ignored (breaks CMake/prefab): -JavaHome, app.javaHome, a fitting JAVA_HOME, else a JDK folder."""
    java_exe = osp.join('bin', exe_name('java'))
    ok = [int(x) for x in as_list(c['app'].get('javaVersions'))] or [17, 21]
    if not java_home and c['app'].get('javaHome'):
        java_home = str(c['app']['javaHome'])
    if not java_home and _java_major(os.environ.get('JAVA_HOME'), java_exe) in ok:
        java_home = os.environ['JAVA_HOME']
    if java_home:
        return java_home
    # JDK folders per OS (Gradle / IDE downloads, vendors, Android Studio's jbr)
    home = osp.expanduser('~')
    if IS_WIN:
        pf = [p for p in (os.environ.get('ProgramFiles'), os.environ.get('ProgramFiles(x86)')) if p]
        os_roots = [osp.join(p, v) for p in pf for v in ('Android', 'Java', 'Eclipse Adoptium', 'Microsoft', 'Amazon Corretto', 'Zulu')]
    else:
        os_roots = ['/Library/Java/JavaVirtualMachines', '/Applications'] if IS_MAC else ['/usr/lib/jvm', '/opt', f'{home}/android-studio']
    for r in [f'{home}/.gradle/jdks', f'{home}/.jdks'] + os_roots:
        for n in (sorted(os.listdir(r), key=str.lower) if osp.isdir(r) else []):
            dd = osp.join(r, n)
            if osp.isdir(dd):
                hit = next((x for x in (f'{dd}/Contents/jbr/Contents/Home', f'{dd}/jbr', f'{dd}/Contents/Home', dd) if _java_major(x, java_exe) in ok), None)
                if hit:
                    return hit
    return None


def _gradle(c, android, gw, task, build_args, java_home, local, clean, log, t0):
    """The Gradle build: JDK, the -Local cleartext overlay, -Clean, the gated gradlew run; -> this run's APK."""
    jh = _java_home(c, java_home)
    if jh:
        os.environ['JAVA_HOME'] = jh
    say(f"Using Java: {os.environ.get('JAVA_HOME', '')}")
    os.environ['SENTRY_DISABLE_AUTO_UPLOAD'] = 'true'
    if c['app'].get('kind') == 'react-native':
        os.environ['NODE_ENV'] = 'production'
    if local:   # JS-bundled, non-debuggable
        from .build import _INIT
        init = osp.join(c['out'], 'local-cleartext.init.gradle')
        write_atomic(init, _INIT)
        os.environ['KIT_LOCAL_MANIFESTS'] = ','.join(map(str, as_list(c['app'].get('localManifests'))))
        build_args = f'{build_args} -I "{init}"'
    if clean:
        say(*exe(osp.join(android, gw), ['clean', '--console=plain'], timeout=1800, cwd=android)[-3:])   # param-ok: hang bound
    rc = _gate_run(android, f"{gw} {task} {build_args} \"-Dorg.gradle.java.home={os.environ.get('JAVA_HOME', '')}\" --no-daemon --console=plain > \"{log}\" 2>&1")   # build.py: daemon held the pipe
    say(*[x for x in (read_text(log) or '').splitlines() if re.search('BUILD|FAILURE|error:', x, re.I)][-15:])
    run_exe(osp.join(android, gw), ['--stop', '--console=plain'], timeout=300, cwd=android)   # no idle multi-GB daemon; param-ok: hang bound
    if rc != 0:
        raise Throw(f'Gradle build failed (exit {rc}) - see {log}')
    # only this run's APK (never stale)
    ag = str(c['app'].get('apkGlob') or '')
    apk_root = osp.join(android, (ag.split('/build/outputs/')[0] + '/build/outputs/apk') if '/build/outputs/' in ag else 'app/build/outputs/apk')
    apk = _newest([p for p in glob.glob(osp.join(apk_root, '**', '*.apk'), recursive=True) if osp.isfile(p)], t0)
    if not apk and task == c['app'].get('buildTask') and ag:   # UP-TO-DATE builds keep the old file
        apk = _newest([p for p in glob.glob(osp.join(android, ag)) if osp.isfile(p)])
    if not apk:
        raise Throw(f"no APK built under {apk_root} (app module not 'app'? set app.apkGlob)")
    return apk


def _put(apk, apk_dir, x, to):
    """Put: a file via Copy-KitFile (same bytes: a link or nothing); a .app folder replaced by a recursive copy."""
    dst = osp.join(apk_dir, to)
    if osp.isfile(apk):
        copy_file(apk, dst, peers=[p for p in glob.glob(osp.join(apk_dir, f'*{x}')) if osp.isfile(p)])
        return
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(apk, dst, symlinks=True)


def _publish(c, apk, app_dir, task, branch, commit, local, shared, t0d):
    apk_dir, x = c['apkDir'], osp.splitext(c['appFile'])[1]
    meta = {'branch': branch, 'commit': commit, 'appDir': app_dir, 'built': now_s()}
    took = f'Done in {round((datetime.datetime.now() - t0d).total_seconds() / 60)} min:'
    safe = re.sub(r'[^\w.-]', '_', branch)
    mb = round(osp.getsize(apk) / (1 << 20)) if osp.isfile(apk) else 0   # a folder has no length
    if local:   # never the shared APK
        _put(apk, apk_dir, x, f'app-local{x}')
        _put(apk, apk_dir, x, f'app-local-{safe}-{commit}{x}')
        write_atomic(osp.join(apk_dir, 'app-local.json'), dumps({**meta, 'local': True}))
        say(f"{took} {osp.join(apk_dir, 'app-local' + x)} ({branch} @ {commit}); use it: acquire -Apk local")
        return
    name = 'app' if task == c['app'].get('buildTask') else 'app-' + re.sub('^assemble', '', task, flags=re.I).lower()
    # only the configured checkout replaces app.apk
    norm = lambda p: osp.realpath(p).rstrip('\\/').lower()   # -ne: case-insensitive
    if norm(app_dir) != norm(str(c['app'].get('appDir') or '')) and not shared:
        own = f'{name}-{safe}-{commit}{x}'
        _put(apk, apk_dir, x, own)
        say(f'{took} apk\\{own} ({mb} MB, {branch} @ {commit})',
            'Side build, NOT published: install it on YOUR phone only (phoney.py install -Apk <it> -Serials <serial>; -Shared publishes)')
        return
    _put(apk, apk_dir, x, f'{name}{x}')
    _put(apk, apk_dir, x, f'{name}-{commit}{x}')
    if name == 'app':   # stamp: what the lanes run
        write_atomic(osp.join(apk_dir, 'app.json'), dumps(meta))
    say(f'{took} {osp.join(apk_dir, name + x)} ({mb} MB, {branch} @ {commit})')


@cli.aliases(task=['Item'])
@throws('Build')
def build(*, app_dir: str = None, task='', build_args: str = None, clean: bool = False, java_home='', no_update: bool = False, local: bool = False,
          shared: bool = False, any_branch: bool = False):
    """Build and publish the app (-AppDir, -Task/-Item, -BuildArgs, -Clean, -JavaHome, -NoUpdate, -Local, -Shared, -AnyBranch)."""
    c = swarm_config()
    app = c['app']
    app_dir_given = app_dir is not None
    app_dir = app_dir or str(app.get('appDir') or '')
    task = task or str(app.get('buildTask') or '')
    if build_args is None:
        build_args = str(app.get('buildArgs') or '')
    gw = 'gradlew.bat' if os.name == 'nt' else 'gradlew'   # the gate runs .\gradlew.bat or ./gradlew
    cmd = str(app.get('buildCmd') or '')   # a non-Gradle kind (presets) or a custom command: no Gradle / Java steps
    if not cmd:
        app_prebuild(app_dir, gw)   # Expo CNG: prebuild when android/ is missing
    if cmd:
        android = app_dir
    elif osp.exists(osp.join(app_dir, 'android', gw)):
        android = osp.join(app_dir, 'android')
    elif osp.exists(osp.join(app_dir, gw)):
        android = app_dir
    else:
        raise Throw(f"no {gw} in {app_dir} or {osp.join(app_dir, 'android')}")
    branch = git_out(app_dir, 'rev-parse', '--abbrev-ref', 'HEAD')
    dirty = len([x for x in git(app_dir, 'status', '--porcelain', '--', '.').out.splitlines() if x])
    # app.apk feeds every lane: refuse a stale or other branch
    publishes = not local and (not app_dir_given or shared)
    if publishes and not any_branch and branch != 'HEAD':
        if git_out(app_dir, 'for-each-ref', '--format=%(upstream:track)', f'refs/heads/{branch}') == '[gone]':
            raise Throw(f"{app_dir} is on '{branch}', gone from origin (merged): the lane app would miss newer merges. Switch it, or build a worktree with -AppDir <wt> -Shared (-AnyBranch overrides)")
    if not no_update and branch != 'HEAD':   # test the branch as merged
        _update(c, app_dir, branch, dirty)
    if publishes and not any_branch and app.get('branch'):
        git(app_dir, 'fetch', '-q', 'origin', str(app['branch']), timeout=300)   # param-ok: hang bound
        if git(app_dir, 'merge-base', '--is-ancestor', f"origin/{app['branch']}", 'HEAD').code:
            raise Throw(f"{app_dir} ('{branch}') lacks origin/{app['branch']} (app.branch): the lane app would miss merged fixes. Switch it, or build a worktree with -AppDir <wt> -Shared (-AnyBranch overrides)")
    commit = git_out(app_dir, 'rev-parse', '--short', 'HEAD')
    say(f"Building {app.get('kind') if cmd else task} from {branch} @ {commit}{f' (+{dirty} uncommitted changes)' if dirty else ''} ...")
    log = osp.join(c['out'], 'build.log')
    t0, t0d = time.time(), datetime.datetime.now()
    if cmd:
        line = cmd.replace('{gw}', gw if IS_WIN else './' + gw).replace('{scheme}', str(app.get('scheme') or '')).replace('{tfm}', str(app.get('tfm') or 'net9.0-android'))
        rc = _gate_run(app_dir, f'{line} {build_args} > "{log}" 2>&1')
        if rc:
            say(*(read_text(log) or '').splitlines()[-15:])
            raise Throw(f'build failed (exit {rc}) - see {log}')
        apk = _newest(glob.glob(osp.join(app_dir, str(app.get('artifact') or ''))), t0)
        if not apk:
            raise Throw(f"this build left no app.artifact {app.get('artifact')} under {app_dir}")
    else:
        apk = _gradle(c, android, gw, task, build_args, java_home, local, clean, log, t0)
    _publish(c, apk, app_dir, task, branch, commit, local, shared, t0d)
    return 0


# ---- install: APK onto phones (one signing key keeps app data)
@throws('Install')
def install(*, apk='', serials: list = None, launch: bool = False):
    """Install the built APK or .app bundle onto target serials (-Apk, -Serials default all lanes, -Launch)."""
    c = swarm_config()
    adb, pkg, ios = c['adb'], str(c['app'].get('package') or ''), c['kind'] == 'ios'
    serials = split_list(serials or [])
    if not serials:
        if not osp.isfile(c['state']):
            raise Throw(f"Cannot find path '{c['state']}' because it does not exist.")
        serials = [str(o.get('serial')) for o in as_list(read_json(c['state'])) if isinstance(o, dict) and o.get('serial')]
    ap = apk or c['appFile']
    if not osp.exists(ap):
        raise Throw(f'{ap} missing - run phoney.py build')
    failed = []
    for s in serials:
        if ios:
            lines, code = exe_all('xcrun', ['simctl', 'install', s, ap], timeout=600)   # param-ok: hang bound
            r = ' '.join(lines) if code else 'Success'
        else:
            r = (exe_all(adb, ['-s', s, 'install', '-r', '-g', ap], timeout=600)[0] or [''])[-1]   # param-ok: hang bound
            if 'success' not in r.lower():
                exe(adb, ['-s', s, 'uninstall', pkg])
                r = (exe_all(adb, ['-s', s, 'install', '-g', ap], timeout=600)[0] or [''])[-1]   # param-ok: hang bound
        if 'success' not in r.lower():
            warn(f'{s} : install failed ({r})')
            failed.append(s)
            continue
        for p in ([] if ios else as_list(c['app'].get('permissions'))):
            say(*exe(adb, ['-s', s, 'shell', 'pm', 'grant', pkg, f'android.permission.{p}']))
        say(f'{s} : app installed ({r})')
        if launch:
            _child('launch', '-Serial', s)
    if failed:
        raise Throw(f"app install failed on {', '.join(failed)}")
    return 0


# ---- launch: (re)start or clear the app on one phone
@throws('Launch')
def launch(*, serial: str, no_force_stop: bool = False, clear: bool = False, stop: bool = False):
    """Launch, clear, or force-stop (-Stop) the configured app on a Simulator or Android serial."""
    c = swarm_config()
    adb, pkg, ios = c['adb'], str(c['app'].get('package') or ''), c['kind'] == 'ios'
    if stop:
        say(*(_simctl('terminate', serial, pkg).out.splitlines() if ios else exe(adb, ['-s', serial, 'shell', 'am', 'force-stop', pkg])))
        say(f'{serial} : app closed')
        return 0
    if ios:
        if clear:
            say(*_simctl('uninstall', serial, pkg).out.splitlines())
            say(*_simctl('install', serial, c['appFile']).out.splitlines())
        _simctl('launch', '--terminate-running-process', serial, pkg)
        say(f'{serial} : app launched')
        return 0
    if clear:
        exe(adb, ['-s', serial, 'shell', 'pm', 'clear', pkg])
        for p in as_list(c['app'].get('permissions')):
            say(*exe(adb, ['-s', serial, 'shell', 'pm', 'grant', pkg, f'android.permission.{p}']))
    if not no_force_stop:
        say(*exe(adb, ['-s', serial, 'shell', 'am', 'force-stop', pkg]))
    exe(adb, ['-s', serial, 'shell', 'monkey', '-p', pkg, '-c', 'android.intent.category.LAUNCHER', '1'])
    say(f'{serial} : app launched')
    return 0


# ---- avd: list | create | reset, lane emulators from the template (pokey.py ui assumes its resolution)
def _new_avd(c, sdk, avd_home, name):
    v = c['avd']
    tpl = (AVD_TEMPLATE.replace('{{ABI}}', str(v['abi'])).replace('{{ARCH}}', re.sub('-v8a$', '', str(v['abi']))).replace('{{API}}', str(v['api']))
           .replace('{{TAG}}', str(v['tag'])).replace('{{DEVICE}}', str(v['device'])).replace('{{PLAY}}', str(bool(re.search('playstore', str(v['tag']), re.I))).lower()))
    sysimg = osp.join(sdk, f"system-images/{v['api']}/{v['tag']}/{v['abi']}")
    if not osp.exists(sysimg):
        raise Throw(f"system image missing: {sysimg} - install it: sdkmanager \"system-images;{v['api']};{v['tag']};{v['abi']}\" (or set swarm.config.json avd)")
    d = osp.join(avd_home, f'{name}.avd')
    os.makedirs(d, exist_ok=True)
    cfg = tpl.replace('{{NAME}}', name).replace('{{SDK}}', sdk)
    for k, val in props(setting('devices.avd.extra', None)):
        line, rx = f'{k}={val}', rf'(?m)^{re.escape(k)}=[^\r\n]*'
        cfg = re.sub(rx, lambda _m: line, cfg) if re.search(rx, cfg) else cfg.rstrip() + f'\r\n{line}\r\n'
    if not IS_WIN:
        cfg = cfg.replace('\\', '/')   # template uses Windows separators
    with open(osp.join(d, 'config.ini'), 'w', encoding='ascii', errors='replace', newline='') as fh:
        fh.write(cfg)
    with open(osp.join(avd_home, f'{name}.ini'), 'w', encoding='ascii', errors='replace', newline='') as fh:
        fh.write(''.join(x + _NL for x in ('avd.ini.encoding=UTF-8', f'path={d}', f'path.rel=avd{os.sep}{name}.avd', f"target={v['api']}")))
    say(f'{name} created in {avd_home} (first boot takes minutes)')


def _stop_lane(l):
    if lane_up(l):
        say(*swarm('down', '-Lanes', l.get('name'), '-KeepBrowsers').out.splitlines()[:1])
    # a hung emulator holds the AVD files: kill by port
    left = emu_procs(l.get('port'))
    for p in left:
        stop_proc(p.Id)
    if left:
        time.sleep(2)   # param-ok: settle pause


@cli.aliases(lanes=['Lane'])
@throws('Avd')
def avd(action: Literal['list', 'create', 'reset'], *, lanes: list = None, level: Literal['cold', 'snapshots', 'wipe', 'recreate'] = 'cold',
        no_boot: bool = False, force: bool = False):
    """List, create, or reset Android lane AVDs (-Lanes, -Level cold|snapshots|wipe|recreate, -NoBoot, -Force)."""
    lanes = split_list(lanes or [])
    c = swarm_config()
    if c['kind'] == 'ios':
        raise Throw('ios lanes: xcrun simctl create <name> <device type> <runtime>, its udid into lanes[]')
    sdk, avd_home, leases = osp.dirname(osp.dirname(c['adb'])), c['avdDir'], kit_path('phones')
    sel = [l for l in c['lanes'] if not lanes or l.get('name') in lanes]
    bad = [x for x in lanes if x not in _names(c)]
    if bad:
        raise Throw(f"unknown lane(s) {', '.join(bad)} (lanes: {', '.join(_names(c))})")
    holder_of = lambda l: (read_json(osp.join(leases, f"{l.get('name')}.json")) or {}).get('agent')
    has_cfg = lambda l: osp.isfile(osp.join(avd_home, f"{l.get('name')}.avd", 'config.ini'))
    if action == 'list':
        for l in sel:
            h = holder_of(l)
            say(f"{str(l.get('name')):<8} {'emulator-' + str(l.get('port')):<14} avd={'present' if has_cfg(l) else 'MISSING':<8} {'up' if lane_up(l) else 'down':<5} {'leased by ' + str(h) if h else ''}")
    elif action == 'create':
        made = []
        for l in sel:
            if has_cfg(l):
                say(f"{l.get('name')} exists - kept (reset -Level recreate rebuilds it)")
                continue
            _new_avd(c, sdk, avd_home, str(l.get('name')))
            made.append(str(l.get('name')))
        if made and not no_boot:
            say(*swarm('up', '-Lanes', ','.join(made), '-Mode', 'None', '-ColdBoot').out.splitlines()[-3:])
    else:
        if not lanes:
            raise Throw('reset needs -Lanes (never every phone)')
        for l in sel:
            name, h = str(l.get('name')), holder_of(l)
            if h and h != 'manual' and not force:
                warn(f'{name} is leased by agent {h} - skipped (wait for it, or -Force)')
                continue
            _stop_lane(l)
            d = osp.join(avd_home, f'{name}.avd')
            if level == 'snapshots':
                shutil.rmtree(osp.join(d, 'snapshots'), ignore_errors=True)
                if osp.exists(osp.join(d, 'snapshots')):
                    warn(f'{name}: snapshots could not be deleted (file in use?)')
                else:
                    say(f'{name}: snapshots deleted')
            elif level == 'wipe':
                # factory reset: rebuilt from the system image
                left = []
                for f in [y for b in ('userdata-qemu', 'cache', 'encryptionkey') for y in (f'{b}.img', f'{b}.img.qcow2')] + ['snapshots', 'multiinstance.lock', 'hardware-qemu.ini.lock']:
                    p = osp.join(d, f)
                    shutil.rmtree(p, ignore_errors=True) if osp.isdir(p) else _rm(p)
                    if osp.exists(p):
                        left.append(f)
                if left:
                    warn(f"{name}: NOT wiped, could not delete {', '.join(left)} (emulator still running?)")
                else:
                    say(f'{name}: wiped (factory reset)')
            elif level == 'recreate':
                shutil.rmtree(d, ignore_errors=True)
                _rm(osp.join(avd_home, f'{name}.ini'))
                _new_avd(c, sdk, avd_home, name)
            _rm(osp.join(leases, f'{name}.json'))   # any lease on a reset phone is void
            if not no_boot:
                say(*swarm('up', '-Lanes', name, '-Mode', 'None', '-ColdBoot').out.splitlines()[-2:])
    return 0


# ---- up: boot lanes (run by acquire): boot, slim once, permissions, install, swarm.json
def _turn(c, what, name, gb):
    """A fair gate turn + memory; False = no turn."""
    wm = int(os.environ['KIT_SWARM_TURN_MIN']) if os.environ.get('KIT_SWARM_TURN_MIN') else 30
    r = gate('-Dir', c['dir'], '-Cmd', f'exit 0 #{what} {name}', '-NeedGB', num(gb), '-WaitMinutes', wm)
    say(*(r.out.splitlines() if r.out else [])[-1:])
    if r.code:
        warn(f'{name} not started: no memory turn within 30 min')
    return not r.code


def _boot_emulator(c, l, name, serial, cold_boot, headless, show_all, ledger):
    """The Android branch of up: a hidden emulator, its gate ledger entry; False = no memory turn."""
    if not _turn(c, 'emulator', name, PHONE_GB):
        return False
    ini = osp.join(c['avdDir'], f'{name}.avd', 'emulator-user.ini')
    if osp.isdir(osp.dirname(ini)):   # same window on every boot
        with open(ini, 'w', encoding='ascii', newline='') as fh:
            fh.write(''.join(x + _NL for x in ('window.scale = 0.220000', 'resizable.config.id = -1', 'posture = 0')))
    a = ['-avd', name, '-port', str(l.get('port')), '-no-audio', '-no-boot-anim'] + (['-no-snapshot-load'] if cold_boot else []) + snapshot_flag(c, name, cold_boot)
    hl = l.get('headless')
    no_win = headless or not (show_all or hl is False or (hl is None and c.get('headless') is False))   # window only with -ShowAll or headless: false
    if no_win:
        a.append('-no-window')
    if not IS_WIN and not osp.exists(c['emulator']):
        raise Throw(f"no emulator at {c['emulator']} - set ANDROID_HOME (or ANDROID_SDK_ROOT)")
    try:   # not our child (survives tool timeouts), no window
        start_detached(c['emulator'], a, osp.dirname(c['emulator']), log_file=osp.join(c['out'], f'emulator-{name}.log'))
    except OSError as e:
        raise Throw(f'could not start {name} ({e})') from None
    say(f'{name} booting on {serial} ...')
    # gate ledger entry: the booting emulator's memory
    time.sleep(3)   # param-ok: settle pause
    q = sorted(emu_procs(l.get('port')), key=lambda p: p.Created, reverse=True)[:1]
    if q:
        write_atomic(osp.join(ledger, f'{q[0].Id}.json'), dumps({'pid': q[0].Id, 'need': PHONE_GB, 'kind': 'emulator', 'cmd': f'emulator {name}', 'dir': c['dir'], 'started': now_s()}))
    return True


@cli.aliases(lanes=['Lane'])
@throws('Up')
def up(*, count: int = 0, lanes: list = None, cold_boot: bool = False, mode: Literal['Release', 'None'] = 'Release', headless: bool = False, show_all: bool = False):
    """Boot device lanes (-Count or -Lanes, -ColdBoot, -Mode Release|None, -Headless, -ShowAll) and install if Mode=Release."""
    c = swarm_config()
    adb, lanes_all = c['adb'], c['lanes']
    lanes = split_list(lanes or [])
    if not lanes:
        lanes = [str(l.get('name')) for l in lanes_all[:count if count > 0 else len(lanes_all)]]
    ledger = kit_path('build-gate', create=True)
    out = []
    for name in lanes:
        l = next((x for x in lanes_all if x.get('name') == name), None)
        if not l:
            raise Throw(f"unknown lane {name} (swarm.config.json lanes: {', '.join(_names(c))})")
        if c['kind'] == 'ios':   # Simulator: memory turn, boot, bootstatus waits
            if not lane_up(l):
                if not _turn(c, 'simulator', name, 3):
                    continue
                _simctl('boot', l.get('udid'))
                say(*swarm_lines(_simctl('bootstatus', l.get('udid'), '-b', timeout=1800))[-1:])   # param-ok: hang bound
            out.append({'lane': name, 'serial': l.get('udid'), 'ios': True})
            continue
        serial = f"emulator-{l.get('port')}"
        # leftover not 'device': < 8 min booting, older hung
        left = emu_procs(l.get('port'))
        if left and not lane_up(l):
            age = round(min((datetime.datetime.now() - p.Created).total_seconds() / 60 for p in left))
            if age < 8 and any(p.Name.lower().startswith('qemu-system') for p in left):
                say(f'{name} is already booting ({age} min) ...')
                out.append({'lane': name, 'serial': serial, 'port': l.get('port')})
                continue
            warn(f"{name}: killing a dead/hung emulator on port {l.get('port')} (adb not 'device' after {age} min)")
            for p in left:
                stop_proc(p.Id)
            time.sleep(2)   # param-ok: settle pause
        if not lane_up(l) and not _boot_emulator(c, l, name, serial, cold_boot, headless, show_all, ledger):
            continue
        out.append({'lane': name, 'serial': serial, 'port': l.get('port')})
    ready = []
    for o in out:
        if o.get('ios'):   # bootstatus -b waited
            ready.append(o)
            say(f"{o['lane']} ready: {o['serial']}")
            continue
        # bounded wait: wait-for-device hangs if it dies
        booted = False
        for _ in range(120):
            if '1' in ''.join(exe(adb, ['-s', o['serial'], 'shell', 'getprop', 'sys.boot_completed'], timeout=30)):   # param-ok: hang bound
                booted = True
                break
            time.sleep(3)   # param-ok: settle pause
        if not booted:
            warn(f"{o['lane']} did not finish booting in 6 min: killed (a hidden emulator keeps its RAM)")
            for p in emu_procs(o['port']):
                stop_proc(p.Id)
            continue
        ready.append(o)
        if 'slimmed' not in ''.join(exe(adb, ['-s', o['serial'], 'shell', 'cat /sdcard/.qa-slimmed 2>/dev/null'])):
            _child('slim', '-Serial', o['serial'])
        for k in ('window_animation_scale', 'transition_animation_scale', 'animator_duration_scale'):
            say(*exe(adb, ['-s', o['serial'], 'shell', 'settings', 'put', 'global', k, '0']))
        say(f"{o['lane']} ready: {o['serial']}")
    out = ready
    # merge by lane (empty/corrupt file = none)
    with locked(c['state']):
        try:
            prev = [p for p in as_list(json.loads(read_text(c['state']) or 'null')) if isinstance(p, dict) and p.get('lane') and p['lane'] not in lanes]
        except ValueError:
            prev = []
        write_atomic(c['state'], dumps(prev + out))
    # poll-ok: three window arranges, no host call
    for _ in range(3):
        time.sleep(4)   # param-ok: settle pause
        swarm('arrange')
    _child('arrange')
    if mode != 'None' and out:
        _child('install', '-Serials', ','.join(str(o['serial']) for o in out))
    say(f'swarm.json written; free RAM now {num(free_gb())} GB')
    return 0


# ---- down: stop lanes (snapshot saved, reverses removed, lib/browser.py browsers killed)
@cli.aliases(lanes=['Lane'])
@throws('Down')
def down(*, lanes: list = None, keep_browsers: bool = False):
    """Stop running Simulator/emulator lanes (-Lanes, default all) and kill headless browsers unless -KeepBrowsers."""
    lanes = split_list(lanes or [])
    c = swarm_config()
    adb = c['adb']
    for l in [x for x in c['lanes'] if not lanes or x.get('name') in lanes]:
        name, serial = l.get('name'), lane_serial(l)
        if c['kind'] == 'ios':
            _simctl('shutdown', serial)
            say(f'{name} ({serial}) stopped')
        elif any(re.match(rf'^{re.escape(serial)}\s+device', x) for x in exe(adb, ['devices'])):
            say(*exe(adb, ['-s', serial, 'reverse', '--remove-all']))
            exe(adb, ['-s', serial, 'emu', 'kill'])
            # `emu kill` may be ignored: verify, then force-stop
            listed = lambda: any(re.match(rf'^{re.escape(serial)}\s', x) for x in exe(adb, ['devices']))
            for _ in range(45):
                if not listed():
                    break
                time.sleep(2)   # param-ok: settle pause
            if listed():
                for p in emu_procs(l.get('port')):
                    stop_proc(p.Id)
                time.sleep(3)   # param-ok: settle pause
                say(f"{name} ({serial}) did not stop on request: process killed{' - STILL LISTED, check by hand' if listed() else ''}")
            else:
                say(f'{name} ({serial}) stopped')
        else:
            say(f'{name} not running')
    if not keep_browsers:
        hc = [p for p in sys_procs('(?i)^(chrome|msedge|chromium(-browser)?|chrome-headless-shell|headless_shell|google chrome|microsoft edge|firefox|MiniBrowser|WebKitWebProcess)(\\.exe)?$')
              if re.search('--?headless|-juggler', p.CommandLine or '', re.I) and re.search('chrome-profiles', p.CommandLine or '', re.I)]
        for p in hc:
            stop_proc(p.Id)
        say(f'killed {len(hc)} headless test browser processes')
    say(f'free RAM now {num(free_gb())} GB')
    return 0


# ---- slim: one-time (run by up)
_SLIM_OFF = ['com.android.vending'] + ['com.google.android.' + x for x in (
    'googlequicksearchbox', 'as', 'as.oss', 'youtube', 'apps.youtube.music', 'apps.youtube.kids', 'gm', 'apps.photos', 'apps.docs', 'apps.tachyon', 'calendar',
    'apps.subscriptions.red', 'apps.wellbeing', 'apps.turbo', 'projection.gearhead', 'apps.safetyhub', 'feedback', 'printservice.recommendation', 'apps.wallpaper',
    'apps.nbu.files', 'videos', 'apps.restore', 'apps.pixelmigrate')]   # KEEP: gms, gsf, maps, phone, messaging, documentsui, Gboard, camera, chrome, the app


@throws('Slim')
def slim(*, serial: str):
    """Disable heavy Google extras (undo via `adb shell pm enable <pkg>`) and set automation defaults on serial."""
    adb = swarm_config()['adb']
    a = lambda *args: exe_all(adb, ['-s', serial, 'shell', *args])[0]
    installed = [re.sub('^package:', '', x) for x in a('pm', 'list', 'packages')]
    done = [p for p in _SLIM_OFF if p in installed and any(re.search('disabled', x, re.I) for x in a('pm', 'disable-user', '--user', '0', p))]
    # automation: no animations, screen on, no lock
    for k in ('window_animation_scale 0', 'transition_animation_scale 0', 'animator_duration_scale 0', 'stay_on_while_plugged_in 7', 'bluetooth_on 0',
              'wifi_scan_always_enabled 0', 'ble_scan_always_enabled 0', 'package_verifier_enable 0'):
        a('settings', 'put', 'global', k)
    a('settings', 'put', 'system', 'screen_off_timeout', '1800000')
    a('locksettings', 'set-disabled', 'true')
    a('svc', 'bluetooth', 'disable')
    a('settings', 'put', 'secure', 'location_mode', '3')   # high accuracy (GPS + network)
    a('echo slimmed > /sdcard/.qa-slimmed')
    say(f"{serial} slimmed: disabled {len(done)} packages ({', '.join(done)})")
    return 0


# ---- arrange: place emulator windows (Windows; run by up)
def _no_arrange():
    say('window arranging is Windows-only (Win32 APIs): skipped - place emulator windows by hand or use phoney.py up -Headless')
    return 0


@throws('Arrange')
def arrange(*, gap: int = 16, height_share: float = 0.78):
    """Tile visible emulator windows across the primary monitor (-Gap, -HeightShare); Windows only."""
    if os.name != 'nt': return _no_arrange()   # Win32 APIs only
    import ctypes
    from ctypes import wintypes as W

    class RECT(ctypes.Structure):
        _fields_ = [('L', ctypes.c_long), ('T', ctypes.c_long), ('R', ctypes.c_long), ('B', ctypes.c_long)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [('cb', W.DWORD), ('rc', RECT), ('work', RECT), ('flags', W.DWORD)]

    u = ctypes.WinDLL('user32', use_last_error=True)
    u.MonitorFromPoint.restype, u.MonitorFromPoint.argtypes = W.HMONITOR, [W.POINT, W.DWORD]
    u.SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT]
    u.SetProcessDPIAware()
    mi = MONITORINFO()
    mi.cb = ctypes.sizeof(mi)
    u.GetMonitorInfoW(u.MonitorFromPoint(W.POINT(0, 0), 1), ctypes.byref(mi))   # point 0,0; 1 = primary
    work = mi.work
    mw, mh = work.R - work.L, work.B - work.T
    order = _names(swarm_config())
    found, seen = [], set()

    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def each(h, _):   # a process's main window: visible, unowned, titled
        n = u.GetWindowTextLengthW(h)
        if n and u.IsWindowVisible(h) and not u.GetWindow(h, 4):
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, buf, n + 1)
            pid = W.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            m = re.search(r'Android Emulator - (\w+):', buf.value)
            if m and pid.value not in seen:
                seen.add(pid.value)
                found.append((m.group(1), h))
        return True

    u.EnumWindows(each, 0)
    wins = sorted(found, key=lambda t: order.index(t[0]) if t[0] in order else -1)
    if not wins:
        say('no emulator windows found')
        return 0
    for _, h in wins:
        u.ShowWindow(h, 9)
    # size from the first phone's aspect
    r = RECT()
    u.GetWindowRect(wins[0][1], ctypes.byref(r))
    hh = int(round(mh * height_share))
    ww = int(round((r.R - r.L) * hh / ((r.B - r.T) or 1)))
    total = len(wins) * (ww + gap) - gap
    x, y = work.L + max(0, int(round((mw - total) / 2))), work.T + max(0, int(round((mh - hh) / 2)))
    placed = []
    for lane, h in wins:
        u.SetWindowPos(h, None, x, y, ww, hh, 0x0004)   # NOZORDER
        placed.append(f'{lane} at x={x}')
        x += ww + gap
    if total > mw:
        warn('windows are wider than the main monitor - they overlap')
    say(f"main monitor {mw}x{mh}: {', '.join(placed)} (y={y})")
    return 0


# ---- main: CLI dispatch (rejecting devices.type=none or non-macOS ios hosts before verb lookup)
VERBS = {'acquire': acquire, 'ensure': ensure, 'release': release, 'status': status, 'build': build, 'install': install, 'launch': launch, 'avd': avd,
         'up': up, 'down': down, 'slim': slim, 'arrange': arrange}


def main(argv) -> int:
    """Dispatch a phoney CLI command for iOS/macOS or non-Android fallback modes."""
    argv = list(argv)
    verb = argv[0] if argv else ''
    dt = str(setting('devices.type', 'none'))
    if not re.match(r'^(-|help$)', verb) and (dt == 'none' or (dt == 'ios' and not IS_MAC)):
        print(f"no device lanes: devices.type {dt}{' needs a macOS host (xcrun simctl)' if dt == 'ios' else ''}; app checks are NOT_TESTED")
        return 1
    if verb.lower() not in VERBS and verb not in ('-h', '--help', 'help', '-?'):
        print(USAGE)   # an unknown verb: the header, exit 2
        return 2
    return cli.dispatch('phoney.py', VERBS, argv, USAGE)
