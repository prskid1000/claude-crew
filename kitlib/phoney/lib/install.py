"""phoney install + launch: APK installation, ABI fallback rebuilds, permission grants, and app launching.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L18-79 install · L82-103 launch"""
import os.path as osp
import re

from _kit.config import split_list
from _kit.jsonio import read_json

from .common import Throw, as_list, exe, exe_all, say, show_output as _show, swarm, throws, warn
from .config import swarm_config
from .phone import unstamp

_CLASH = r'INSTALL_FAILED_(UPDATE_INCOMPATIBLE|VERSION_DOWNGRADE)|SIGNATURES_DO_NOT_MATCH|INCONSISTENT_CERTIFICATES'
_ALL_ABIS = []   # $script:AllAbis: the all-ABI rebuild runs once per call


# ---- install: APK onto phones (one signing key keeps app data)
def _last(path, args):
    lines, _ = exe_all(path, args, timeout=600)   # param-ok: hang bound
    return lines[-1] if lines else ''


@throws('Install')
def install(*, apk='', serials: list = None, launch: bool = False):
    """Install APK onto target serials (-Apk default <out>/apk/app.apk, -Serials default all lanes, -Launch)."""
    c = swarm_config()
    adb, pkg = c['adb'], str(c['app'].get('package') or '')
    serials = [s for s in split_list(as_list(serials)) if s]
    if not serials:
        st = read_json(c['state'])
        serials = [str(x.get('serial')) for x in as_list(st) if isinstance(x, dict) and x.get('serial')]
    if not serials:
        raise Throw(f"no lane serials (none given, none in {c['state']}): run phoney.py up first, or pass -Serials")
    apk = apk or c['appFile']
    if not osp.exists(apk):
        raise Throw(f'{apk} missing - run phoney.py build')
    failed = []
    for s in serials:
        if apk != c['appFile']:
            unstamp(c, s)
        r = _last(adb, ['-s', s, 'install', '-r', '-g', apk])
        # an uninstall wipes the app's data and login: only for a signature or version clash
        if re.search(_CLASH, r):
            exe(adb, ['-s', s, 'uninstall', pkg])
            say(f"{s} : the app had to be removed first ({r}): its data and login are wiped, log in again")
            r = _last(adb, ['-s', s, 'install', '-g', apk])
        # a lane-ABI build lacks this phone's ABI: the shared APK is rebuilt once for every ABI
        lapk = osp.join(c['apkDir'], 'app-local.apk')
        if 'NO_MATCHING_ABIS' in r and not _ALL_ABIS and c['app'].get('kind') == 'react-native' and apk in (c['appFile'], lapk):
            _ALL_ABIS.append(True)
            say(f"{s} : the APK lacks this phone's ABI: building every ABI")
            st = read_json(osp.join(c['apkDir'], 'app-local.json' if apk == lapk else 'app.json'))
            st = st if isinstance(st, dict) else {}
            ba = ['-BuildArgs', re.sub(r'-PreactNativeArchitectures=\S+', '', str(c['app'].get('buildArgs') or '')).strip(), '-NoUpdate']
            if st.get('appDir'):
                ba += ['-AppDir', str(st['appDir'])]
            if apk == lapk:
                ba.append('-Local')
            elif st.get('appDir'):
                ba.append('-Shared')
            br = swarm('build', *ba)
            _show(br)
            if br.code:
                raise Throw(f'all-ABI build failed (exit {br.code})')
            r = _last(adb, ['-s', s, 'install', '-r', '-g', apk])
        if 'Success' not in r:
            warn(f'{s} : install failed ({r})')
            failed.append(s)
            continue
        for p in as_list(c['app'].get('permissions')):
            say(*exe(adb, ['-s', s, 'shell', 'pm', 'grant', pkg, f'android.permission.{p}']))
        say(f'{s} : app installed ({r})')
        if launch:
            br = swarm('launch', '-Serial', s)
            _show(br)
            failed += [s] if br.code else []
    if failed:
        raise Throw(f"app install or launch failed on {', '.join(failed)}")


# ---- launch: (re)start or clear the app on one phone
@throws('Launch')
def launch(*, serial, no_force_stop: bool = False, clear: bool = False, stop: bool = False):
    """Start, restart, clear, or force-stop (-Stop) the configured app on serial."""
    c = swarm_config()
    adb, pkg = c['adb'], str(c['app'].get('package') or '')
    if stop:
        say(*exe(adb, ['-s', serial, 'shell', 'am', 'force-stop', pkg]))
        say(f'{serial} : app closed')
        return
    if clear:
        out, code = exe_all(adb, ['-s', serial, 'shell', 'pm', 'clear', pkg])
        if code or 'Success' not in [x.strip() for x in out]:
            raise Throw(f"{serial} : {pkg} was not cleared, its old login and data are still there: {' | '.join(out[-3:]) or f'adb exit {code}'}")
        for p in as_list(c['app'].get('permissions')):
            say(*exe(adb, ['-s', serial, 'shell', 'pm', 'grant', pkg, f'android.permission.{p}']))
    if not no_force_stop:
        say(*exe(adb, ['-s', serial, 'shell', 'am', 'force-stop', pkg]))
    out, code = exe_all(adb, ['-s', serial, 'shell', 'monkey', '-p', pkg, '-c', 'android.intent.category.LAUNCHER', '1'])
    if code or any('monkey aborted' in x.lower() for x in out):   # not installed, crashed on start, or no such phone
        raise Throw(f"{serial} : {pkg} did not start: {' | '.join(out[-3:]) or f'adb exit {code}'}")
    say(f'{serial} : app launched')
