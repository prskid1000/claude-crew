"""Where the Android SDK is (port of crafty/lib/android_sdk.py): ANDROID_HOME / ANDROID_SDK_ROOT, else the OS default.
Used by phoney and the ios-simulator adapter. Usage: import (no CLI). Exit codes: none (library)."""
import os, os.path as osp, sys


def android_sdk():
    """Get-AndroidSdk."""
    for e in (os.environ.get('ANDROID_HOME'), os.environ.get('ANDROID_SDK_ROOT')):
        if e:
            return e
    if os.name == 'nt':
        return osp.join(os.environ.get('LOCALAPPDATA') or '', 'Android/Sdk')
    return osp.join(osp.expanduser('~'), 'Library/Android/sdk' if sys.platform == 'darwin' else 'Android/Sdk')
