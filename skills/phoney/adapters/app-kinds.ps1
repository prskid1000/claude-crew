#Requires -Version 7
# Usage: dot-sourced by phoney.ps1 from adapters/. Exit codes: none here (its verbs exit through phoney.ps1).
# android-swarm: phoney.ps1 build presets for app.kind flutter, maui, capacitor, the Expo prebuild (android/ generated
# when missing) and the lanes' ABIs (Get-LaneAbis). Dot-sourced by phoney.ps1 from adapters/; app.buildCmd + app.artifact override a preset.
function Set-AppKindPreset($app) {
  $pre = @{ flutter = 'flutter build apk --release|build/app/outputs/flutter-apk/app-release.apk'; maui = 'dotnet publish -f {tfm} -c Release|bin/Release/*/publish/*-Signed.apk'
    capacitor = 'npx cap sync android && cd android && {gw} assembleRelease|android/app/build/outputs/apk/release/*.apk' }
  if (-not $pre[$app.kind]) { throw "app.kind $($app.kind) has no preset ($($pre.Keys -join ', ')): set app.buildCmd and app.artifact" }
  $bc, $ar = $pre[$app.kind] -split '\|'
  if (-not $app.buildCmd) { $app | Add-Member -Force buildCmd $bc }
  if (-not $app.artifact) { $app | Add-Member -Force artifact $ar }
  $app.buildCmd = ([string]$app.buildCmd).Replace('{tfm}', $(if ($app.tfm) { [string]$app.tfm } else { 'net9.0-android' }))
}
# owner 2026-12-01 (disk wear B): a react-native lane build compiles only the lanes' ABIs: each lane AVD's abi.type
# (else avd.abi) + every attached phone's ro.product.cpu.abi; phoney.ps1 install rebuilds all ABIs when a phone's is missing
function Get-LaneAbis($c) {
  $abis = foreach ($l in @($c.lanes)) {
    $ini = Join-Path $c.avdDir "$(if ("$($l.avd)") { $l.avd } else { $l.name }).avd/config.ini"
    $m = if (Test-Path $ini) { Select-String -LiteralPath $ini -Pattern '^abi\.type\s*=\s*(\S+)' | Select-Object -First 1 }
    if ($m) { $m.Matches[0].Groups[1].Value } else { "$($c.avd.abi)" } }
  $phones = if (-not ($c.adb -and (Test-Path -LiteralPath $c.adb))) { @() } else { @(& $c.adb devices 2>$null | Where-Object { $_ -match '^(\S+)\s+device$' -and $_ -notmatch '^emulator-' } | ForEach-Object { ($_ -split '\s+')[0] }) }
  $abis = @($abis) + @(foreach ($p in $phones) { "$(& $c.adb -s $p shell getprop ro.product.cpu.abi 2>$null)".Trim() })
  @($abis | Where-Object { $_ -match '^[\w-]+$' } | Select-Object -Unique)
}
function Invoke-AppPrebuild([string]$AppDir, [string]$gw) {
  # Expo CNG: prebuild when android/ is missing
  if (-not (Test-Path (Join-Path $AppDir "android/$gw")) -and -not (Test-Path (Join-Path $AppDir $gw)) -and (Test-Path (Join-Path $AppDir 'package.json')) -and
      ((Get-Content (Join-Path $AppDir 'package.json') -Raw) -match '"expo"\s*:')) {
    "no android/ in $AppDir (Expo app): npx expo prebuild --platform android --no-install"
    Push-Location $AppDir
    $ci = $env:CI
    try { $env:CI = '1'; & npx expo prebuild --platform android --no-install 2>&1 | Select-Object -Last 5; if ($LASTEXITCODE) { throw "expo prebuild failed (exit $LASTEXITCODE)" } } finally { $env:CI = $ci; Pop-Location }
  }
}
