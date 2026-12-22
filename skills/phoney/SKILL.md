---
name: phoney
description: "Load when: an Android phone lane is needed: devy's local test with the local-env APK, checky on an app lane, checky lead building a run's lane APK, kitty creating / resetting lanes, a person leasing a phone. Not when: driving the app on a leased phone -> pokey (pokey.py ui); a batch of app tests -> /testy via bossy."
---

**Load when** (all hold): Android emulators or an APK are involved; you are `devy` (local test loop), an app-lane `checky`
(lead: the lane APK), `kitty` (lanes), or a person testing by hand.
**Not when:** driving the app UI (`pokey`, `pokey.py ui`); testing a batch (`/testy`); coding (`crafty`).
**Hands off to:** `pokey` step 3 or `envy` "Local testing" (the leased phone); `/testy` with `lanes`.
**Files** (read or run each only at its step):

| File | Read / run at |
|---|---|
| `phoney.py`, `lib/*.py` | A1-A5 (`acquire`, `ensure`, `launch`, `release`, `status`, `events`), L1-L4 (`build`, `avd`, `install`, `up`, `down`); `slim` runs from `up` |
| `<kit>/kitlib/pokey/lib/ui_android.py` | never read: `pokey.py ui` and the `deploys[]` `laneApk` check of `pokey.py deployed` |
| `adapters/*` | dot-sourced by `phoney.py`: `app.kind` presets, `arrange` |
| `lib/ios.py` | `devices.type: ios`: `phoney.py` forwards its verbs there |

- Lanes and the app are set in `swarm.config.json` (git-ignored; example in "Config" below; keys and defaults:
  `swarm_config` in `lib/config.py`). `kit.local.json` `devices.type` is `none` (default: verbs refuse, app checks are
  NOT_TESTED), `android` or `ios`.
- Also here: `app.kind` presets (flutter, maui, capacitor, Expo) and `phoney.py arrange` (visible windows in a row).
- Output (APKs, logs, `swarm.json`) goes to `<runtime>/cache/android-swarm/` (`outDir` overrides).
- **Lane APK** `apk/app.apk` (with an `app.json` stamp): the merged branch, installed on every lane at acquire (test-only
  runs).
- **Local-env APK** `apk/app-local.apk` (with `app-local.json`): `phoney.py build -Local [-AppDir <worktree>]` makes a
  release build with the cleartext manifest overlay (`app.localManifests`) so it can reach the local env's http API.
  Non-Gradle apps need `app.localBuildCmd`, else the build is refused. `acquire -Apk local` installs it and reverses
  `app.localReverse`. Never a debug variant (it needs Metro or a dev launcher).
- Only a clean origin/<app.branch> HEAD or a lane branch (`lane/*`) replaces an APK; anything else is a side APK
  (`acquire -Apk <path>`).

## App-lane steps (devy and checky)
- A0. `kitbag.py note inject --role phoney`.
- A1. `phoney.py acquire -Agent <id> -Lane <name> [-Holder <board code>] [-Apk local]` returns at once if the lane is
  yours; else it waits its fair turn, boots the lane through the memory gate and installs the app. After "installed:
  updated" or a side APK, log in again; with the local APK, pick the app's local-server setting at login (org notes). It
  prints serial, login, notes, app commit, `caps` and `limits`; before calling anything a lane limit, read "Lane
  capabilities". Put the serial in your board entry's claims, or pass `-Holder`.
  - A Play Store check (a Google Play services module, such as the ML Kit document scanner) uses `-Cap play` instead of
    `-Lane`: the lane whose `caps` holds `play`. With none, acquire refuses: NOT_TESTED `phone-only`. Other checks get that
    lane only when no plain lane is free or it is already running.
- A2. Set `ANDROID_SERIAL='<serial>'` before every Bash command and touch only your phone. Never run `adb kill-server`, and
  never `up`, `down` or `install` for others. Relaunch or clear: `phoney.py launch -Serial <s> [-Clear]`. Logs: `pokey.py ui
  log <tag>`.
  - Camera: tap the app's camera icon, then `pokey.py ui photo [shutterId]`.
  - Voice: start the app's listening, then `pokey.py ui mic <16-bit PCM wav | phrase>` (a phrase uses Windows speech).
    On-device speech needs the language pack (Settings > System > Languages > On-device recognition, once per lane). Lanes
    boot with `-allow-host-audio`: listening with nothing injected hears the host mic; speakers stay off.
- A2b. Lane offline (`phoney.py status` says "down, leased by <you>"): `phoney.py ensure -Agent <id>` cold-boots it and keeps
  the lease and reverses. Lease file gone: `acquire -Agent <id> -Lane <name> -NoInstall`.
- A3. Before long work off the phone, run `phoney.py release -Agent <id>` (removes reverses); acquire again later.
- A4. When done, `phoney.py release -Agent <id>`. The next acquire without `-Apk` puts the lane APK back.
- A5. Recording for vidy: `phoney.py events start -Serial <s>`, then `events stop -Serial <s> -Out <recording>` writes
  `<recording>.events.json` (taps, swipes, clicks with their text, typing, screens; taps show while it runs). Off by default;
  turn on with `swarm.config.json` `"events": true`.

## Lead steps
- L0. `kitbag.py note inject --role phoney`; write `swarm.config.json` once.
- L1. Lane APK: `phoney.py build` (memory gate). It fast-forwards a clean checkout to `origin/<branch>` and refuses a branch
  that lacks `origin/<app.branch>` (`-AnyBranch` overrides). A side checkout writes `app-<branch>-<commit>.apk` unless `-Shared`.
- L2. Run `phoney.py avd create` once per machine (not needed for a lane with `avd`). A stuck or corrupt lane: `avd reset
  -Lanes <name> -Level cold|snapshots|wipe|recreate`.
  - An adopted AVD (`lanes[].avd`) is never recreated and is wiped only with `-WipeAdopted` on the owner's word (`-Force` does
    not). `up` refuses while it runs outside the lane (close it first); `slim` changes it too.
  - Image: `devices.avd`, else `swarm.config.json` `avd`. The default `abi` is the host's (`arm64-v8a` or `x86_64`). `gpu` is
    `host` (default) or a software mode (`swiftshader`: no GPU memory and no GPU lease; emulator 36.4 on Windows crashes on
    exit with it). A lane made before the virtual mic needs `recreate` for `ui mic`.
  - `slim` turns off the Play Store and Google extras, so Play services cannot fetch modules. One lane keeps them: give its
    `lanes[]` row `"caps": ["play"]` (a `google_apis_playstore` image), then once, while it is free, `avd reset -Lanes <name>
    -Level cold` (`-Level recreate` when it was made from another image).
  - No Google account, no root: lanes install APKs with `adb install` and never write the system image.
- L3. Never boot or shut down phones yourself. Agents lease them; the workflow releases a lane after its last item; `acquire`
  and the server's sweep reclaim leases with no live holder; the sweep stops idle phones. While a web pool or a dev wave
  runs, at most `devices.maxLanesBusy` app lanes run.
- L4. A person testing by hand: `phoney.py acquire -Agent manual -Lane <name>`, then `release -Agent manual` (an owner hold,
  `devices.manualHoldMinutes`).
- Linux / macOS: the SDK comes from `$ANDROID_HOME` or `$ANDROID_SDK_ROOT`.

## Lane capabilities
Read this before calling anything a lane limit; `phoney.py status` and the acquire JSON (`caps`, `limits`) print the same.

| Need | On a lane | The check that confirms it |
|---|---|---|
| Google Play services modules (installed through the Play Store) | the `play` lane only: `acquire -Cap play`; a plain lane: `play: off (slim)` | `phoney.py status` (`play: on`); `adb shell pm list packages -e com.android.vending` (listed = on) |
| Camera | back: virtual scene, front: emulated image (`pokey.py ui photo`) | the lane's AVD `config.ini`: `hw.camera.back`, `hw.camera.front` |
| Hardware barcode scanner, Bluetooth printer (e.g. Zebra), NFC, real GPS | not supported: NOT_TESTED `phone-only`, a tester on a real device (GPS: a set point only, `adb emu geo fix <longitude> <latitude>`) | `adb shell getprop ro.boot.qemu` = 1 (an emulator: no NFC, no paired Bluetooth or USB peripheral) |
| Push through FCM | needs the lane's token (the app registers it after login) | `pokey.py ui log <tag>`: the token registration line |
| iOS | macOS only (Simulators need Xcode); on Windows / Linux app checks are NOT_TESTED with that reason | `phoney.py status`: `devices.type ios needs a macOS host` |

Any other "the lane cannot" is an env failure: ENV-FIX first (envy "Unblock yourself"; checky: NOT_TESTED with `env_fix`)
with what you checked (package state, config, device log, `status` caps), never a waiver.

## Config (an example `skills/phoney/swarm.config.json`)
```json
{
 "swarm.config.json": {
   "_readme": "Lanes = AVD names lane-<nn> (iOS: a udid; an old bird name also picks the nn-th lane), each with its test login (user: targets.local.json) and notes. app.kind: native (default) | react-native | kmp | flutter | maui | capacitor (lib/app_kinds.py). react-native buildArgs without -PreactNativeArchitectures: only the lanes' ABIs are built. Every key and default: swarm_config in lib/config.py.",
   "avdDir": "",
   "outDir": "",
   "headless": false,
   "events": false,
   "lanes": [
    { "name": "lane-01", "port": 5556, "user": "qa-user-1", "notes": "data prefix QA-L1-" },
    { "name": "lane-02", "port": 5558, "user": "qa-user-2", "notes": "data prefix QA-L2-" }
   ],
   "app": {
    "kind": "react-native", "package": "com.example.app", "appDir": "/path/to/example-app/app", "branch": "main",
    "buildTask": "assembleRelease", "buildArgs": "-Dorg.gradle.workers.max=4",
    "apkGlob": "app/build/outputs/apk/release/*.apk", "permissions": ["CAMERA", "ACCESS_FINE_LOCATION"],
    "localManifests": ["src/debugOptimized/AndroidManifest.xml", "src/debug/AndroidManifest.xml"], "localReverse": [8080],
    "javaHome": "", "javaVersions": [17, 21]
   }
  }
}
```
