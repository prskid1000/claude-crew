"""phoney lib/app_kinds.py: build presets for app.kind flutter, maui, capacitor, ios, the Expo prebuild and the lanes' ABIs.
app.buildCmd + app.artifact override a preset.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L19-57 base"""
import os, re
import os.path as osp

from _kit.jsonio import read_text
from _kit.proc import run_exe

from .common import as_list, exe, say

PRESETS = {'flutter': 'flutter build apk --release|build/app/outputs/flutter-apk/app-release.apk',
           'maui': 'dotnet publish -f {tfm} -c Release|bin/Release/*/publish/*-Signed.apk',
           'capacitor': 'npx cap sync android && cd android && {gw} assembleRelease|android/app/build/outputs/apk/release/*.apk',
           'ios': 'xcodebuild -scheme {scheme} -sdk iphonesimulator -derivedDataPath build/kit ONLY_ACTIVE_ARCH=YES build|build/kit/Build/Products/*-iphonesimulator/*.app'}


# ---- base: shared helpers of this module
def set_app_kind_preset(app):
    """Fill app.buildCmd and app.artifact from PRESETS for app.kind."""
    pre = PRESETS.get(app.get('kind'))
    if not pre:
        raise RuntimeError(f"app.kind {app.get('kind')} has no preset ({', '.join(PRESETS)}): set app.buildCmd and app.artifact")
    bc, ar = pre.split('|')
    if not app.get('buildCmd'):
        app['buildCmd'] = bc
    if not app.get('artifact'):
        app['artifact'] = ar
    app['buildCmd'] = str(app['buildCmd']).replace('{tfm}', str(app.get('tfm') or 'net9.0-android'))


def lane_abis(c):
    """Unique ABIs from each lane AVD's config.ini (else avd.abi) and any attached physical Android device."""
    abis = []
    for l in as_list(c.get('lanes')):
        ini = osp.join(c['avdDir'], f"{l.get('avd') or l.get('name')}.avd", 'config.ini')
        m = re.search(r'(?m)^abi\.type\s*=\s*(\S+)', read_text(ini) or '') if osp.isfile(ini) else None
        abis.append(m.group(1) if m else str(c['avd'].get('abi', '')))
    phones = []
    if c.get('adb') and osp.isfile(c['adb']):
        phones = [x.split()[0] for x in exe(c['adb'], ['devices']) if re.match(r'^(\S+)\s+device$', x) and not x.startswith('emulator-')]
    abis += [''.join(exe(c['adb'], ['-s', p, 'shell', 'getprop', 'ro.product.cpu.abi'])).strip() for p in phones]
    return list(dict.fromkeys(a for a in abis if re.fullmatch(r'[\w-]+', a)))


def app_prebuild(app_dir, gw):
    """Run Expo CNG prebuild when app_dir is an Expo project without android/."""
    pj = osp.join(app_dir, 'package.json')
    if osp.exists(osp.join(app_dir, 'android', gw)) or osp.exists(osp.join(app_dir, gw)) or not osp.isfile(pj) or not re.search(r'"expo"\s*:', read_text(pj) or ''):
        return
    say(f'no android/ in {app_dir} (Expo app): npx expo prebuild --platform android --no-install')
    env = dict(os.environ, CI='1')
    r = run_exe('npx', ['expo', 'prebuild', '--platform', 'android', '--no-install'], timeout=1800, cwd=app_dir, env=env)   # param-ok: hang bound
    say(*((r.out + '\n' + r.err).strip().splitlines()[-5:]))
    if r.code:
        raise RuntimeError(f'expo prebuild failed (exit {r.code})')
