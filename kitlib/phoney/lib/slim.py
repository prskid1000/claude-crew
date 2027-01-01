"""phoney slim: disable heavy Google packages once per device and apply automation settings (run by up).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L16-39 slim"""

from .common import exe_all, say, throws
from .config import lane_cap, lane_serial, swarm_config

# KEEP: gms, gsf, maps, phone, messaging, documentsui, Gboard, camera, chrome, the app, SystemUI, Settings, as + as.oss (on-device speech)
_GOOGLE = ['googlequicksearchbox', 'youtube', 'apps.youtube.music', 'apps.youtube.kids', 'gm', 'apps.photos', 'apps.docs', 'apps.tachyon', 'calendar',
           'apps.subscriptions.red', 'apps.wellbeing', 'apps.turbo', 'projection.gearhead', 'apps.safetyhub', 'feedback', 'printservice.recommendation',
           'apps.wallpaper', 'apps.nbu.files', 'videos', 'apps.restore', 'apps.pixelmigrate']
_SETTINGS = ['window_animation_scale 0', 'transition_animation_scale 0', 'animator_duration_scale 0', 'stay_on_while_plugged_in 7', 'bluetooth_on 0',
             'wifi_scan_always_enabled 0', 'ble_scan_always_enabled 0', 'package_verifier_enable 0']


# ---- slim: one-time per phone (undo: adb shell pm enable <package>)
@throws('Slim')
def slim(*, serial):
    """Disable non-essential Google packages and configure device animations/screen/location for automation."""
    c = swarm_config()
    a = lambda *args: exe_all(c['adb'], ['-s', serial, 'shell', *args])[0]
    # the Play Store goes too (it updates apps on every boot), except on a play lane: Play services modules install through it
    lane = next((l for l in c['lanes'] if lane_serial(l) == serial), None)
    disable = ([] if lane_cap(lane, 'play') else ['com.android.vending']) + [f'com.google.android.{p}' for p in _GOOGLE]
    installed = [x[len('package:'):].strip() for x in a('pm', 'list', 'packages') if x.startswith('package:')]
    done = []
    for p in disable:
        if p in installed and any('disabled' in x for x in a('pm', 'disable-user', '--user', '0', p)):
            done.append(p)
    # automation: no animations, screen on, no lock
    for k in _SETTINGS:
        a('settings', 'put', 'global', k)
    a('settings', 'put', 'system', 'screen_off_timeout', '1800000')
    a('locksettings', 'set-disabled', 'true')
    a('svc', 'bluetooth', 'disable')
    a('settings', 'put', 'secure', 'location_mode', '3')   # high accuracy (GPS + network)
    if installed:   # no package list: nothing was looked at, the next `up` tries again
        a('echo slimmed > /sdcard/.qa-slimmed')
    say(f"{serial} slimmed: disabled {len(done)} packages ({', '.join(done)})")
