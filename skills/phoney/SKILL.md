---
name: android-swarm
description: "Load when: an Android phone lane is needed: devy's local test with the local-env APK, checky on an app lane, checky lead building a run's lane APK, kitty creating / resetting lanes, a person leasing a phone. Not when: driving the app on a leased phone -> pokey (pokey.ps1 ui); a batch of app tests -> /testy via bossy."
---

**Load when** (all must hold): Android emulators or an APK are involved; you are `devy` (local test loop), an app-lane
`checky` (lead: the lane APK), `kitty` (lanes), or a person testing by hand.
**Not when:** driving the app UI -> `pokey` (`pokey.ps1 ui`); testing a batch -> `/testy`; coding -> `crafty`.
**Hands off to:** `pokey` step 3 / `local-env` "Local testing" (the leased phone), `/testy` with `lanes`.
**Files** (every file in this folder; read or run each only at its step):

| File | Read / run at |
|---|---|
| `<kit>/LESSONS.md` | step A0 / L0: `bossy.ps1 learn -Read -Skill android-swarm` |
| `phoney.ps1` | A1-A5 (`acquire`, `ensure`, `launch`, `release`, `status`, `events`), L1-L4 (`build`, `avd`, `install`, `up`, `down`); `slim` runs from `up` |
| `<kit>/skills/pokey/adapters/ui-android.ps1` | never read: `pokey.ps1 ui` and the `deploys[]` `laneApk` check of `pokey.ps1 deployed` |
| `adapters/*` | dot-sourced by `phoney.ps1`: `app.kind` presets, `arrange` |
| `swarm-ios.ps1` | `devices.type: ios`: `phoney.ps1` forwards its verbs there |

Lanes and the app: `swarm.config.json` (git-ignored; an example: "Config" below; keys and defaults: `Get-SwarmConfig`
in `phoney.ps1`). `kit.local.json` `devices.type`: android (default) · none (verbs refuse; app checks NOT_TESTED). Also here:
`app.kind` presets (flutter, maui, capacitor, Expo), `phoney.ps1 arrange` (visible windows in a row).
Output (APKs, logs, `swarm.json`): `<runtime>/cache/android-swarm/` (`outDir` overrides). Two APKs:
- **lane APK** `apk/app.apk` (+ `app.json` stamp): the merged branch, installed on every lane at acquire (test-only runs).
- **local-env APK** `apk/app-local.apk` (+ `app-local.json`): `phoney.ps1 build -Local [-AppDir <worktree>]` = a JS-bundled
  release build with the app's cleartext manifest overlay (`app.localManifests`, first that exists) for the local env's http
  API (a non-Gradle `app.kind` / `app.buildCmd`: `app.localBuildCmd`, else refused); `acquire -Apk local` installs it and
  reverses `app.localReverse`. Not debug variants: they need Metro / a dev launcher.
  Only a clean origin/<app.branch> HEAD or a lane branch (`lane/*`) replaces it; else a side APK (`acquire -Apk <path>`).

## App-lane steps (devy and checky)
- A0. `bossy.ps1 learn -Read -Skill android-swarm`.
- A1. `phoney.ps1 acquire -Agent <id> -Lane <name> [-Holder <board code>] [-Apk local]`: returns at once if it is yours, else
  waits its fair turn, boots it through the memory gate, installs the app ("installed: updated" / a side APK = log in again;
  the local APK: pick the app's local-server setting at login, per org lessons). Prints serial, login, notes,
  app commit, `caps`, `limits` (a lane limit: "Lane capabilities" first).
  Put the serial in your board entry's claims (or pass `-Holder`). A check that needs the Play Store (a Google Play services
  module such as the ML Kit document scanner, which installs through it): `-Cap play` instead of `-Lane` (the lane whose
  `caps` holds `play`; none configured -> refused: NOT_TESTED `phone-only`); other checks
  get it only when no plain lane is free or it is the one already running.
- A2. `$env:ANDROID_SERIAL='<serial>'` on every command; touch only your phone; never `adb kill-server`, never
  `up`/`down`/`install` for others. Relaunch / clear: `phoney.ps1 launch -Serial <s> [-Clear]`. Logs: `pokey.ps1 ui log <tag>`.
  Camera: the app's camera icon, then `pokey.ps1 ui photo [shutterId]`. Voice: start the app's listening, then
  `pokey.ps1 ui mic <16-bit PCM wav | phrase>` (a phrase: Windows speech); on-device speech also needs the language pack
  (Settings > System > Languages > On-device recognition, once per lane). Lanes boot with `-allow-host-audio` (else injected
  audio never reaches the guest): while the app listens and nothing is injected, it hears the host mic; speakers stay off.
- A2b. Offline lane (`phoney.ps1 status` shows "down, leased by <you>"): `phoney.ps1 ensure -Agent <id>` (cold boot, lease and
  reverses kept). Lease file gone: `acquire -Agent <id> -Lane <name> -NoInstall`.
- A3. Release before long non-phone work: `phoney.ps1 release -Agent <id>` (removes reverses); acquire again later.
- A4. `phoney.ps1 release -Agent <id>` when done. The next acquire without `-Apk` puts the lane APK back.
- A5. A recording for vidy: `phoney.ps1 events start -Serial <s>` ... `events stop -Serial <s> -Out <recording>` writes
  `<recording>.events.json` (getevent taps / swipes, uiautomator clicks with their text, typing, screens; show taps on while it
  runs). Off by default: `swarm.config.json` `"events": true`.

## Lead steps
- L0. `bossy.ps1 learn -Read -Skill android-swarm`; `swarm.config.json` once.
- L1. Lane APK: `phoney.ps1 build` (memory gate; fast-forwards a clean checkout to `origin/<branch>`; refuses a branch without
  `app.branch`); a side checkout writes `app-<branch>-<commit>.apk` unless `-Shared`.
- L2. `phoney.ps1 avd create` once per machine (a lane with `avd`: none); a stuck or corrupt lane: `avd reset -Lanes <name> -Level
  cold|snapshots|wipe|recreate`. An adopted AVD (`lanes[].avd`): never recreated, wiped only with `-WipeAdopted` (the owner's
  word; `-Force` does not), `up` refuses while it runs outside the lane (close it first), and `slim` (Play Store and Google
  extras off) changes it too (image: `devices.avd`, else `swarm.config.json` `avd`; default `abi` = the host's:
  `arm64-v8a` or `x86_64`; `gpu`: `host` (default) or a
  software mode (`swiftshader`: no GPU memory, no GPU lease; emulator 36.4 on Windows crashes on exit
  with it); a lane made before the virtual mic needs `recreate` for `ui mic`). `slim` turns the Play Store off (it updates
  apps on each boot: + 0.7 GB data, + 80 MB RAM measured), so Play services cannot fetch modules; ONE lane keeps it:
  `"caps": ["play"]` on its `lanes[]` row (a `google_apis_playstore` image whatever `avd.tag` says), then once, while it is
  free, `avd reset -Lanes <name> -Level cold` (its next shutdown saves the snapshot with the
  store on; a lane made from another image: `-Level recreate`). No Google
  account, no root: lanes install APKs by `adb install` and never write the system image.
- L3. Never boot or shut phones yourself: agents lease them, the workflow releases a lane after its last item, `acquire` and
  `supervise -AutoFix` reclaim leases with no live holder (docs/reference/leases.md), supervise stops idle phones.
  At most 2 app lanes while a web pool or a dev wave runs.
- L4. A person testing by hand: `phoney.ps1 acquire -Agent manual -Lane <name>` ... `release -Agent manual` (owner hold, 240 min).
- Linux/macOS: SDK from `$ANDROID_HOME` / `$ANDROID_SDK_ROOT`.

## Lane capabilities
Read before you call anything a lane limit; `phoney.ps1 status` and the acquire JSON (`caps`, `limits`) print the same.

| Need | On a lane | The check that confirms it |
|---|---|---|
| Google Play services modules (installed through the Play Store) | the `play` lane only: `acquire -Cap play`; a plain lane: `play: off (slim)` | `phoney.ps1 status` (`play: on`); `adb shell pm list packages -e com.android.vending` (listed = on) |
| Camera | back: virtual scene, front: emulated image (`pokey.ps1 ui photo`) | the lane's AVD `config.ini`: `hw.camera.back`, `hw.camera.front` |
| Hardware barcode scanner, Bluetooth printer (e.g. Zebra), NFC, real GPS | not supported: NOT_TESTED `phone-only`, a tester on a real device (GPS: a set point only, `adb emu geo fix <longitude> <latitude>`) | `adb shell getprop ro.boot.qemu` = 1 (an emulator: no NFC, no paired Bluetooth or USB peripheral) |
| Push through FCM | needs the lane's token (the app registers it after login) | `pokey.ps1 ui log <tag>`: the token registration line |
| iOS | macOS only (Simulators need Xcode); on Windows / Linux app checks are NOT_TESTED with that reason | `phoney.ps1 status`: `devices.type ios needs a macOS host` |

Any other "the lane cannot" is an env failure: ENV-FIX first (devy: crafty D2; checky: NOT_TESTED with `env_fix`) with what
you checked (package state, config, device log, `status` caps), never a waiver; `bossy.ps1 decide ask` refuses an
env-blamed ask without `-Diagnostic "<checked>; <ENV-FIX id>"`.

**Learn:** `bossy.ps1 learn -Skill android-swarm -Kind <kind> -Text "<what + fix>"`.

## Config (an example `skills/phoney/swarm.config.json`)
```json
{
 "swarm.config.json": {
   "_readme": "Lanes = AVD names lane-<nn> (phoney.ps1 avd create; iOS: a udid; -Lane lane-<nn> or an old bird name also picks the nn-th lane; lanes[].avd: boot an existing AVD by name instead, no new copy, never created or recreated), each with its test login (user: targets.local.json) and notes; caps: [\"play\"] on one lane = its Play Store stays on (acquire -Cap play). avd {abi, api, device, tag} over kit.local.json devices.avd (default android-35, pixel_7, google_apis). app.kind: native (default) | react-native | kmp; flutter, maui, capacitor (adapters/app-kinds.ps1). localManifests: cleartext manifests build -Local merges; localReverse: ports acquire -Apk local reverses (local API). react-native buildArgs without -PreactNativeArchitectures: build compiles the lanes' ABIs only (AVD abi.type, attached phones); an install whose phone ABI is missing rebuilds every ABI once.",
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
