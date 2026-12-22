"""phoney.py: device lanes + the app under test (android-swarm SKILL.md). devices.type: none (default; verbs refuse, app checks
NOT_TESTED) | android (emulators) | ios (Simulators on macOS: install, launch, up, down from lib/ios.py; avd, slim, events, arrange refuse).
  python -X utf8 <kit>/kitlib/phoney/phoney.py <verb> [args]
  acquire -Agent <id> [-Lane <name>] [-Holder <board code>] [-Apk local|<path>] [-Reverse <port>,..] [-NoInstall] [-Cap play]   lease a phone
  ensure -Agent <id> · release -Agent <id> [-Keep] · status
  build [-AppDir <checkout>] [-Local] [-Shared]   apk/app.apk; -Local: release + cleartext apk/app-local.apk
  install [-Apk <path>] [-Serials <s>,..] [-Launch] · launch -Serial <s> [-Clear] [-Stop]
  avd list|create|reset [-Lanes <names>] [-Level cold|snapshots|wipe|recreate] [-Force] [-WipeAdopted]
  up [-Lanes ..] [-ShowAll] · down [-Lanes ..] · slim -Serial <s>
  events start|stop -Serial <s> [-Out <recording>]   taps, clicks, typing -> <recording>.events.json (swarm.config.json events: true)
In: swarm.config.json (lanes, app, avd fallback), settings (devices.type, devices.avd, gate floor).
Out: text / JSON (acquire, ensure), APKs in <runtime>/cache/android-swarm.
Exit codes: 0 ok · 1 problem (no phone, boot / install / build failed) · 2 usage error.
Modules (lib/): phone, build, install (+ launch), avd, up, down, events, slim, arrange, app_kinds; ios (devices.type ios: the simctl verbs).
"""
import os, re, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if __name__ == 'phoney':   # imported by name, this folder first on sys.path: also the package (phoney.lib loads); the caller's sys.path kept
    __path__ = [_HERE]
    sys.path.append(os.path.dirname(_HERE))
else:
    sys.path[0] = os.path.dirname(_HERE)   # kitlib/: _kit + phoney.lib, never this folder
from _kit import cli

VERBS = {v: 'phoney.lib.phone:' + v for v in ('acquire', 'ensure', 'release', 'status')}
VERBS.update({'build': 'phoney.lib.build:build', 'install': 'phoney.lib.install:install', 'launch': 'phoney.lib.install:launch', 'avd': 'phoney.lib.avd:avd',
              'up': 'phoney.lib.up:up', 'down': 'phoney.lib.down:down', 'slim': 'phoney.lib.slim:slim', 'events': 'phoney.lib.events:events',
              'arrange': 'phoney.lib.arrange:arrange'})
IOS_VERBS = {v: 'phoney.lib.ios:' + v for v in ('install', 'launch', 'up', 'down')}   # devices.type ios; avd, slim, events, arrange refuse
USAGE = '\n'.join(__doc__.strip('\n').splitlines()[:14])   # the old script prints its header lines 2-15


def main(argv):
    """Dispatch a phoney CLI verb (devices.type ios: install, launch, up, down from lib/ios.py)."""
    from _kit.config import setting
    verb = argv[0] if argv else ''
    dt = str(setting('devices.type', 'none'))
    if not re.match(r'(?i)^(-|help$)', verb) and (dt == 'none' or (dt == 'ios' and sys.platform != 'darwin')):
        print(f"no device lanes: devices.type {dt}{' needs a macOS host (xcrun simctl)' if dt == 'ios' else ''}; app checks are NOT_TESTED")
        return 1
    if verb.lower() in ('-h', '--help', 'help', '-?'):
        print(USAGE)
        return 0
    if verb.lower() not in VERBS:
        print(USAGE)
        return 2
    if dt == 'ios' and verb.lower() in ('avd', 'slim', 'events', 'arrange'):
        print(f'{verb}: Android lanes only; an ios lane: xcrun simctl create <name> <device type> <runtime>, its udid into swarm.config.json lanes[]')
        return 1
    return cli.dispatch('phoney.py', {**VERBS, **IOS_VERBS} if dt == 'ios' else VERBS, argv, USAGE)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
