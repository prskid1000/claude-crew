<#
storage.ps1 (core): bossy.ps1 storage (free space per drive, folder scans, disk rescue; kit.example.json storage), orphan processes
(scratch DB servers, suspended git children) for bossy.ps1 cleanup, process starts per hour (supervise), dot-sourced by
bossy.ps1 (skills/bossy/adapters/); its tick runs inside board beat and supervise.
Usage: dot-sourced by bossy.ps1 (adapters/*.ps1), not run on its own.
Exit codes: none (functions only).
Sections: L10 storage · L250 orphans · L301 starts · L325 logs
#>
#Requires -Version 7
# ---- storage: free space trend, folder scans, rescue (kit.example.json storage; TODO-PARAM)
function Get-KitStorageConf {
  $d = [ordered]@{ watch = @(); sampleSeconds = 60; keepDays = 30; watchFreeGB = 50; actHours = 1; factor = 10; minRateGBh = 5; scanDropGB = 1; scanCooldownMin = 30; scanHours = 24; drillGB = 1; flatDays = 7; holdMinutes = 60 }
  foreach ($k in @($d.Keys)) { $d[$k] = Get-KitSetting "storage.$k" $d[$k] }
  $d.actFreeGB = [double](Get-KitSetting 'supervise.minDiskFreeGB' 30); $d.db = Get-KitSetting 'storage.db' $null; [pscustomobject]$d
}
# Windows: the letters on the machine's internal disks (a partition of a disk whose bus is not USB, 1394, SD or MMC); an external,
# USB, phone (MTP) or network drive reports "Fixed" too; cached 1 h; $null = no storage CIM (every fixed drive counts)
function Get-KitInternalLetters {
  if (-not $KitIsWindows) { return $null }
  $cf = Join-Path (Get-KitPath cache -Create) 'internal-drives.json'
  if ((Test-Path -LiteralPath $cf) -and ((Get-Date) - (Get-Item -LiteralPath $cf).LastWriteTime).TotalMinutes -lt 60) { try { $c = @(Get-Content -LiteralPath $cf -Raw | ConvertFrom-Json); if ($c.Count) { return $c } } catch {} }
  $ls = try { $ns = 'root/Microsoft/Windows/Storage'; $ext = @{}; foreach ($dk in @(Get-CimInstance -Namespace $ns -ClassName MSFT_Disk -Property Number, BusType -OperationTimeoutSec 10 -ErrorAction Stop)) { if ([int]$dk.BusType -in 4, 7, 12, 13) { $ext[[int]$dk.Number] = 1 } }   # 1394, USB, SD, MMC
      @(Get-CimInstance -Namespace $ns -ClassName MSFT_Partition -Property DriveLetter, DiskNumber -OperationTimeoutSec 10 -ErrorAction Stop | Where-Object { [int]$_.DriveLetter -and -not $ext[[int]$_.DiskNumber] } | ForEach-Object { "$([char][int]$_.DriveLetter)" }) } catch { @() }
  if (-not $ls.Count) { return $null }
  Set-Content -LiteralPath $cf (ConvertTo-Json @($ls) -Compress); @($ls)
}
# fixed drives on internal disks; kit = holds workspace, .runtime, temp, profile, worktree root or watch[]
function Get-KitDrives {
  $il = Get-KitInternalLetters
  $ds = @([IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady -and $_.TotalSize -gt 1GB -and "$($_.DriveFormat)" -notmatch '^(squashfs|tmpfs|overlay|iso9660|udf|devtmpfs|ramfs)$' -and ($null -eq $il -or $_.Name.Substring(0, 1) -in $il) })
  $kp = @(@($KitConf.Workspace, (Get-KitRuntime), [IO.Path]::GetTempPath(), [Environment]::GetFolderPath('UserProfile')) + @($KitConf.WorktreeRoots) + @(Get-KitSetting 'storage.watch' @()) | Where-Object { $_ } | ForEach-Object { try { [IO.Path]::GetFullPath("$_") } catch {} })   # arch-ok: the OS temp's drive is watched, nothing written
  $roots = @($ds | ForEach-Object { $_.RootDirectory.FullName } | Sort-Object Length -Descending)
  $kr = @($kp | ForEach-Object { $p = $_; @($roots | Where-Object { $p.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) })[0] })
  @($ds | ForEach-Object { [pscustomobject]@{ name = $(if ($KitIsWindows) { $_.Name.Substring(0, 1) } else { $_.Name }); root = $_.RootDirectory.FullName; free = [math]::Round($_.AvailableFreeSpace / 1GB, 2); size = [math]::Round($_.TotalSize / 1GB, 2); kit = $_.RootDirectory.FullName -in $kr } })
}
function Get-KitStorageFile([string]$Drive, [string]$Kind = 'jsonl') { $s = ConvertTo-KitSlug $Drive; Join-Path (Get-KitPath storage -Create) "$(if ($s) { $s } else { 'root' }).$Kind" }
function Get-KitStorageState { $f = Join-Path (Get-KitPath storage -Create) 'state.json'; $s = if (Test-Path -LiteralPath $f) { try { Read-KitText $f | ConvertFrom-Json -AsHashtable } catch { $null } }; if ($s) { $s } else { @{} } }
function Set-KitStorageState([scriptblock]$Change) { $f = Join-Path (Get-KitPath storage -Create) 'state.json'; Invoke-KitLocked $f { $s = Get-KitStorageState; & $Change $s; Write-KitAtomic $f ($s | ConvertTo-Json -Depth 8) } }
function Get-KitStorageSamples([string]$Drive, [int]$Tail = 0) {   # regex: 40k lines a drive
  $f = Get-KitStorageFile $Drive; if (-not (Test-Path -LiteralPath $f)) { return @() }
  @($(if ($Tail) { Get-Content -LiteralPath $f -Tail $Tail } else { Get-Content -LiteralPath $f }) | ForEach-Object { if ($_ -match '"t":(\d+)' -and ($t = [long]$Matches[1]) -and $_ -match '"free":([\d.]+)') { [pscustomobject]@{ t = $t; free = [double]$Matches[1] } } })
}
# median of filling hours (GB/h, min 0.1)
function Get-KitDiskNormal($Xs) {
  $h = [ordered]@{}; foreach ($x in @($Xs | Sort-Object t)) { $b = "h$([math]::Floor($x.t / 3600))"; if (-not $h.Contains($b)) { $h[$b] = $x } }
  $v = @($h.Values); $r = @(for ($i = 1; $i -lt $v.Count - 1; $i++) { ($v[$i - 1].free - $v[$i].free) / [math]::Max(1.0, ($v[$i].t - $v[$i - 1].t) / 3600) }) | Where-Object { $_ -gt 0.01 } | Sort-Object
  if ($r.Count) { [math]::Max(0.1, [math]::Round($r[[int][math]::Floor($r.Count / 2)], 2)) } else { 0.1 }
}
# fill rate over 10 min (both halves), hours to full, level
function Get-KitDiskVerdict($Xs, $C, [double]$Normal = 0.1, [bool]$Kit = $true, [double]$BeatSec = 840) {
  $xs = @($Xs | Sort-Object t); if (-not $xs.Count) { return $null }; $cur = $xs[-1]
  $rt = { param($s) $w = @($xs | Where-Object { $_.t -ge $cur.t - $s })[0]; $hrs = ($cur.t - $w.t) / 3600; if ($hrs -ge $s / 3600 * 0.5) { ($w.free - $cur.free) / $hrs } else { 0.0 } }
  $rate = [math]::Round((& $rt 660), 2); $late = & $rt 330
  $prev = @($xs | Where-Object { $_.t -le $cur.t - $BeatSec })[-1]; $drop = if ($prev) { [math]::Round($prev.free - $cur.free, 2) } else { 0 }
  $ttf = if ($rate -gt 0) { [math]::Round($cur.free / $rate, 1) } else { [double]::PositiveInfinity }
  $sust = $rate -ge $C.minRateGBh -and $late -ge $C.minRateGBh / 2   # a 2 GB burst early in the window is no fill
  $anom = $sust -and $rate -ge $C.factor * [math]::Max(0.1, $Normal)
  $rescue = $sust -and ($ttf -lt $C.actHours -or ($anom -and $cur.free -lt $C.watchFreeGB))
  $lvl = if ($rescue -or ($Kit -and $cur.free -lt $C.actFreeGB)) { 'ACT' } elseif ($anom -or ($Kit -and $cur.free -lt $C.watchFreeGB)) { 'WATCH' } else { 'OK' }
  [pscustomobject]@{ free = $cur.free; rate = $rate; drop = $drop; ttf = $ttf; normal = $Normal; anomaly = $anom; rescue = $rescue; level = $lvl; scan = $drop -ge $C.scanDropGB }
}
# snapshots 2 s apart: a rate, not lifetime totals
function Get-KitTopWriters([int]$N = 3) {
  $snap = { $h = @{}
    if ($KitIsWindows) { foreach ($p in Get-CimInstance Win32_Process -Property ProcessId, Name, WriteTransferCount -ErrorAction SilentlyContinue) { $h[[int]$p.ProcessId] = @($p.Name, [double]$p.WriteTransferCount) } }
    else { foreach ($d in Get-ChildItem /proc -Directory -ErrorAction SilentlyContinue | Where-Object Name -match '^\d+$') { try { $wb = (Get-Content "$($d.FullName)/io" -ErrorAction Stop | Where-Object { $_ -like 'write_bytes:*' }) -replace '\D', ''; $h[[int]$d.Name] = @((Get-Content "$($d.FullName)/comm" -Raw).Trim(), [double]$wb) } catch {} } }
    $h }
  # poll-ok: two snapshots 2 s apart, no loop
  $a = & $snap; Start-Sleep -Seconds 2; $b = & $snap
  @($b.Keys | Where-Object { $a[$_] } | ForEach-Object { [pscustomobject]@{ pid = $_; name = $b[$_][0]; mbs = [math]::Round(($b[$_][1] - $a[$_][1]) / 2MB, 2) } } | Where-Object mbs -gt 0 | Sort-Object mbs -Descending | Select-Object -First $N)
}
# deleted-but-open space: <root>\$Extend\$Deleted, rarely readable
function Get-KitHeldDeletedGB([string]$Root) { if (-not $KitIsWindows) { return $null }; try { [math]::Round((Get-ChildItem -LiteralPath (Join-Path $Root '$Extend\$Deleted') -Force -Recurse -File -ErrorAction Stop | Measure-Object Length -Sum).Sum / 1GB, 2) } catch { $null } }
function Invoke-KitShellLine([string]$Cmd, [int]$Sec = 5) { if ($KitIsWindows) { Invoke-KitExe 'cmd.exe' @() $Sec "/d /s /c `"$Cmd`"" } else { Invoke-KitExe '/bin/sh' @('-c', $Cmd) $Sec } }
# storage.db.use / kill; 5 s max (full-disk db hangs), timeout skips 5 min
function Get-KitDbQueries($C) {
  if (-not $C.db.use) { return @() }; $st = Get-KitStorageState; if ($st.dbDownAt -and ((Get-Date) - [datetime]$st.dbDownAt).TotalMinutes -lt [double](Get-KitParam 'storage.dbDownRetryMinutes')) { return @() }
  $r = Invoke-KitShellLine $C.db.use; if ($r.timedOut) { Set-KitStorageState { param($s) $s.dbDownAt = (Get-KitStamp) }; return @() }
  @("$($r.out)" -split "`r?`n" | ForEach-Object { if ($_ -match '^\s*(?<id>\d+)\s+(?<gb>\d+(\.\d+)?)\s+(?<s>\d+)\s*(?<q>.*)$') { [pscustomobject]@{ id = $Matches.id; gb = [double]$Matches.gb; secs = [int]$Matches.s; query = (Protect-KitText $Matches.q) } } })
}
function Stop-KitDbQuery($C, $Q, [string]$Why) {
  if (-not $C.db.kill -or -not $Q) { return $null }
  $r = Invoke-KitShellLine $C.db.kill.Replace('{id}', $Q.id)
  Write-KitLog disk db-kill ([ordered]@{ id = $Q.id; gb = $Q.gb; secs = $Q.secs; query = $Q.query; why = $Why; code = $r.code })
  "killed db query $($Q.id) ($($Q.gb) GB temp, $($Q.secs) s, $Why): $($Q.query)"
}
# one sample a drive per sampleSeconds machine-wide; db temp watchdog
function Invoke-KitStorageTick([switch]$Force) {
  $c = Get-KitStorageConf; $now = [DateTimeOffset]::Now.ToUnixTimeSeconds(); $stamp = Join-Path (Get-KitPath storage -Create) 'last-sample.txt'
  $go = Invoke-KitLocked $stamp { $l = if (Test-Path -LiteralPath $stamp) { "$(Get-Content -LiteralPath $stamp -Raw)".Trim() }; if (-not $Force -and $l -match '^\d+$' -and $now - [long]$l -lt $c.sampleSeconds) { $false } else { [IO.File]::WriteAllText($stamp, "$now"); $true } }
  if (-not $go) { return @() }
  $out = @(); $st = Get-KitStorageState
  foreach ($d in Get-KitDrives) {
    $f = Get-KitStorageFile $d.name; Invoke-KitLocked $f { [IO.File]::AppendAllText($f, (@{ t = $now; free = $d.free; size = $d.size } | ConvertTo-Json -Compress) + "`n") }
    $v = Get-KitDiskVerdict (Get-KitStorageSamples $d.name 40) $c ([double]$(if ($st.normal -and $st.normal[$d.name]) { $st.normal[$d.name] } else { 0.1 })) $d.kit ((Get-KitBeatMinutes) * 60 - 60)
    $out += $v | Add-Member -PassThru NoteProperty drive $d.name | Add-Member -PassThru NoteProperty root $d.root | Add-Member -PassThru NoteProperty kit $d.kit
  }
  # db.use (3-5 s): supervise's forced tick reuses a list under 5 min old (15 min while no drive fills at minRateGBh: a runaway
  # temp query shows as a fill first) while every drive is OK and no query held 1 GB temp
  $dbMin = [double](Get-KitParam $(if (@($out | Where-Object { [double]$_.rate -ge $c.minRateGBh }).Count) { 'storage.dbFastMinutes' } else { 'storage.dbSlowMinutes' }))
  $dbDue = -not $Force -or -not $st.dbAt -or ((Get-Date) - [datetime]$st.dbAt).TotalMinutes -ge $dbMin -or @($out | Where-Object { $_.level -ne 'OK' -or $_.anomaly }).Count -or @($st.dbQ | Where-Object { [double]$_.gb -ge 1 }).Count
  if (-not $dbDue) { $q = @($st.dbQ | Where-Object { $_ } | ForEach-Object { [pscustomobject]$_ }) }
  else {
    $q = @(Get-KitDbQueries $c); $max = if ($c.db -and $c.db.maxGB) { [double]$c.db.maxGB } else { 0 }   # storage.db.maxGB: temp cap a query may hold (unset: no cap)
    $top = @($q | Sort-Object gb -Descending)[0]; if ($max -gt 0 -and $top -and $top.gb -gt $max) { $null = Stop-KitDbQuery $c $top "temp above $max GB"; $q = @($q | Where-Object id -ne $top.id) }
    if ($c.db.use) { $q0 = $q; Set-KitStorageState { param($s) $s.dbAt = (Get-KitStamp); $s.dbQ = @($q0) } }
  }
  foreach ($v in $out | Where-Object rescue) { Invoke-KitDiskRescue $c $v $q }
  $script:KitStorageDbQ = $q   # the round's diagnosis reuses this list (one db call a sweep, K20)
  $out
}
# sustained fill (10 min a drive): kill temp db query, hold builds, Stop-KitDiskWriter* hooks
function Invoke-KitDiskRescue($C, $V, $Q) {
  $why = "disk $($V.drive): $($V.free) GB free, filling $($V.rate) GB/h, full in $($V.ttf) h"
  $go = Set-KitStorageState { param($s) if (-not $s.rescues) { $s.rescues = @{} }; $h = $s.rescues[$V.drive]
    if ($h -and ((Get-Date) - [datetime]$h.at).TotalMinutes -lt [double](Get-KitParam 'storage.rescueEveryMinutes')) { $false } else { $s.rescues[$V.drive] = @{ drive = $V.drive; kit = [bool]$V.kit; at = (Get-KitStamp); reason = $why; lines = @() }; $true } }
  if (-not $go) { return }
  $dq = @(@($Q) | Where-Object { $_.gb -ge 0.1 } | Sort-Object gb, secs -Descending)[0]   # db is a cause only while a query holds temp
  $lines = @(@(Stop-KitDbQuery $C $dq 'disk rescue') + @(Invoke-KitHooks Stop-KitDiskWriter @{ Verdict = $V }) | Where-Object { $_ })
  Set-KitStorageState { param($s) $s.rescues[$V.drive].lines = $lines }
  Write-KitLog disk rescue ([ordered]@{ drive = $V.drive; free = $V.free; rate = $V.rate; ttf = "$($V.ttf)"; lines = $lines })
  Start-KitStorageScan $V.drive
}
# scan candidates (missing ones skipped): storage.toolCaches, ~ = home, {localAppData}; default = common caches of many stacks
function Get-KitToolCaches([string]$H, [string]$La) {
  $d = @('~/.gradle', '~/.m2', '~/.cache', '~/.nuget', '~/.npm', '~/.cargo', '~/.docker', '{localAppData}/Yarn', '{localAppData}/npm-cache', '{localAppData}/pip', '{localAppData}/Docker', '{localAppData}/Temp')
  @(Get-KitSetting 'storage.toolCaches' $d) | Where-Object { $_ -and ($La -or "$_" -notmatch '\{localAppData\}') } | ForEach-Object { "$_" -replace '^~(?=[\\/]|$)', $H.Replace('$', '$$') -replace '\{localAppData\}', $La.Replace('$', '$$') }
}
function Get-KitStorageDefaults([string]$Root) {
  $h = [Environment]::GetFolderPath('UserProfile'); $la = [Environment]::GetFolderPath('LocalApplicationData'); $ra = [Environment]::GetFolderPath('ApplicationData')
  $c = @($h, $la, $ra, [IO.Path]::GetTempPath(), [Environment]::GetFolderPath('CommonApplicationData'), (Get-KitRuntime)) + @($KitConf.WorktreeRoots) +   # arch-ok: the OS temp is a scan candidate, nothing written
    @(Get-KitToolCaches $h $la) +
    @(if ($KitIsWindows -and $env:windir) { Get-ChildItem (Join-Path $env:windir 'ServiceProfiles') -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'AppData\Local\Temp' } })   # service temp dirs (db tmpdir; admin only)
  @(@($c) + @((Get-KitStorageConf).watch) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Container -ErrorAction SilentlyContinue) } | ForEach-Object { [IO.Path]::GetFullPath("$_").TrimEnd('\', '/') } | Where-Object { $_.StartsWith($Root.TrimEnd('\', '/'), [StringComparison]::OrdinalIgnoreCase) } | Sort-Object -Unique)
}
function Start-KitStorageScan([string]$Drive) {
  if ($env:KIT_STORAGE_SCAN -eq '0') { return }   # tests: no real drive scans
  $lk = Get-KitStorageFile $Drive 'scan.lock'; $o = try { Read-KitText $lk | ConvertFrom-Json } catch { $null }
  if ($o -and ($(if ($o.pid) { Test-KitPid $o.pid $o.start } else { ((Get-Date) - (Get-Item -LiteralPath $lk).LastWriteTime).TotalMinutes -lt 1 }))) { return }
  if (-not $o -and (Test-Path -LiteralPath $lk) -and ((Get-Date) - (Get-Item -LiteralPath $lk).LastWriteTime).TotalMinutes -lt 1) { return }   # a starter mid-write
  if (Test-Path -LiteralPath $lk) { Remove-Item -LiteralPath $lk -ErrorAction SilentlyContinue }   # stale (its scan is gone) or empty (its start failed): never a lock for good
  try { [IO.File]::Open($lk, 'CreateNew', 'Write', 'None').Dispose() } catch { return }   # another caller starts it
  Set-KitStorageState { param($s) if (-not $s.scanAt) { $s.scanAt = @{} }; $s.scanAt[$Drive] = (Get-KitStamp) }   # a failing scan waits the cooldown
  $a = @('-NoProfile', '-NonInteractive', '-File', "`"$($KitCmd.orch)`"", 'storage', '-Scan', '-Drive', $Drive)
  $p = try { if ($KitIsWindows) { Start-Process pwsh -ArgumentList $a -WindowStyle Hidden -PassThru } else { Start-Process pwsh -ArgumentList $a -PassThru } } catch { Remove-Item -LiteralPath $lk -ErrorAction SilentlyContinue; return }
  try { $p.PriorityClass = 'Idle' } catch {}; Write-KitAtomic $lk (@{ pid = $p.Id; start = (Get-KitPidStart $p.Id) } | ConvertTo-Json)
}
# one pass, rolled up to tracked folders and their children
function Measure-KitFolders([string]$Root, [string[]]$Tracked) {
  $opt = [IO.EnumerationOptions]@{ RecurseSubdirectories = $true; IgnoreInaccessible = $true; AttributesToSkip = [IO.FileAttributes]::ReparsePoint }
  $dir = @{}; foreach ($f in [IO.DirectoryInfo]::new($Root).EnumerateFiles('*', $opt)) { $dir[$f.DirectoryName] = [double]$dir[$f.DirectoryName] + $f.Length }
  $want = @{}; foreach ($t in $Tracked) { $want[$t.ToLower()] = $t }; $tot = @{}; $kids = @{}; $rk = $Root.TrimEnd('\', '/').ToLower()
  foreach ($k in $dir.Keys) {
    $p = $k.TrimEnd('\', '/'); $child = $null   # flow: parent walk to the root, bounded by path depth
    while ($p) { $pl = $p.ToLower(); if ($want.ContainsKey($pl)) { $tot[$pl] = [double]$tot[$pl] + $dir[$k]; if ($child) { if (-not $kids[$pl]) { $kids[$pl] = @{} }; $kids[$pl][$child] = [double]$kids[$pl][$child] + $dir[$k] } }
      if ($pl -eq $rk) { break }; $child = $p; $p = [IO.Path]::GetDirectoryName($p) }
  }
  [pscustomobject]@{ sizes = $tot; kids = $kids; rootFiles = [double]$dir[$Root] + [double]$dir[$Root.TrimEnd('\', '/')] }
}
# grown child of a grown folder is tracked; flat for flatDays drops out
function Update-KitTracked($Fo, $Scan, $Prev, $C, [datetime]$Now = (Get-Date)) {
  if (-not $Prev) { return @() }; $sz = $Scan.sizes
  $grew = @($sz.Keys | Where-Object { $Prev.sizes.ContainsKey($_) } | ForEach-Object { [pscustomobject]@{ path = $_; gb = [math]::Round($sz[$_] - [double]$Prev.sizes[$_], 2) } } | Where-Object gb -ge $C.drillGB | Sort-Object gb -Descending)   # new folders have no growth yet
  foreach ($g in $grew | Select-Object -First 3) { $nk = $Scan.kids[$g.path]; $pk = $Prev.kids[$g.path]; if (-not $nk) { continue }
    $best = @($nk.Keys | ForEach-Object { [pscustomobject]@{ p = $_; gb = $nk[$_] - [double]$(if ($pk) { $pk[$_] }) } } | Where-Object gb -ge $C.drillGB | Sort-Object gb -Descending)[0]
    if ($best -and -not $Fo.tracked[$best.p]) { $Fo.tracked[$best.p] = @{ src = 'learned'; at = (Get-KitStamp stored $Now) } } }
  foreach ($k in @($Fo.tracked.Keys | Where-Object { $Fo.tracked[$_].src -eq 'learned' -and $sz.ContainsKey($_) })) {
    if ([math]::Abs($sz[$k] - [double]$Prev.sizes[$k]) -ge 0.05) { $Fo.tracked[$k].flat = $null } elseif (-not $Fo.tracked[$k].flat) { $Fo.tracked[$k].flat = (Get-KitStamp stored $Now) }
    elseif (($Now - [datetime]$Fo.tracked[$k].flat).TotalDays -ge $C.flatDays) { $Fo.tracked.Remove($k) } }
  $grew
}
function Invoke-KitStorageScan([string]$Drive) {
  try {
    $c = Get-KitStorageConf; $d = @(Get-KitDrives | Where-Object name -eq $Drive)[0]; if (-not $d) { return "no fixed drive $Drive" }
    $ff = Get-KitStorageFile $Drive 'folders.json'; $fo = try { Read-KitText $ff | ConvertFrom-Json -AsHashtable } catch { $null }; if (-not $fo) { $fo = @{ tracked = @{}; scans = @() } }
    $top = @(Get-ChildItem -LiteralPath $d.root -Directory -Force -ErrorAction SilentlyContinue | Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } | ForEach-Object FullName)
    foreach ($t in @($top) + @(Get-KitStorageDefaults $d.root)) { if (-not $fo.tracked[$t]) { $fo.tracked[$t] = @{ src = 'default'; at = (Get-KitStamp) } } }
    $m = Measure-KitFolders $d.root @($fo.tracked.Keys); $gb = { param($b) [math]::Round($b / 1GB, 2) }
    $used = [math]::Round($d.size - $d.free, 2); $sz = @{}; foreach ($k in @($fo.tracked.Keys)) { $sz[$k] = & $gb $m.sizes[$k.ToLower()] }
    $known = (@($top | ForEach-Object { $sz[$_] }) | Measure-Object -Sum).Sum + (& $gb $m.rootFiles)
    $scan = @{ t = [DateTimeOffset]::Now.ToUnixTimeSeconds(); used = $used; sizes = $sz; unexplained = [math]::Round($used - $known, 2); deleted = (Get-KitHeldDeletedGB $d.root); kids = @{} }
    foreach ($k in @($fo.tracked.Keys)) { $kk = $m.kids[$k.ToLower()]; if ($kk) { $scan.kids[$k] = @{}; foreach ($x in $kk.Keys) { if ($kk[$x] -ge 50MB) { $scan.kids[$k][$x] = & $gb $kk[$x] } } } }
    $grew = @(Update-KitTracked $fo $scan @($fo.scans)[-1] $c)
    # daily scans after a day, keepDays total
    $old = @($fo.scans | Where-Object { $_.t -ge $scan.t - $c.keepDays * 86400 }); foreach ($o in $old) { $o.Remove('kids') }
    $day = @{}; $old = @($old | Where-Object { $k1 = "d$([math]::Floor($_.t / 86400))"; if ($_.t -ge $scan.t - 86400) { $true } elseif ($day.ContainsKey($k1)) { $false } else { $day[$k1] = 1; $true } })
    $fo.scans = @($old) + $scan; Write-KitAtomic $ff ($fo | ConvertTo-Json -Depth 8)
    "scan ${Drive}: used $used GB, unexplained $($scan.unexplained) GB$(if ($null -ne $scan.deleted) { ", deleted-but-open $($scan.deleted) GB" }); grew: $(if ($grew.Count) { @($grew | Select-Object -First 5 | ForEach-Object { "$($_.path) +$($_.gb) GB" }) -join '; ' } else { 'nothing above ' + $c.drillGB + ' GB' })"
  } finally { Remove-Item -LiteralPath (Get-KitStorageFile $Drive 'scan.lock') -ErrorAction SilentlyContinue }
}
# growth over the last two scans vs normal (GB/day)
function Get-KitFolderGrowth([string]$Drive, [int]$Top = 3) {
  $fo = try { Read-KitText (Get-KitStorageFile $Drive 'folders.json') | ConvertFrom-Json -AsHashtable } catch { $null }; $s = @($fo.scans); if ($s.Count -lt 2) { return @() }
  $a = $s[-2]; $b = $s[-1]; $days = [math]::Max(0.01, ($b.t - $a.t) / 86400); $span = [math]::Max(0.01, ($b.t - $s[0].t) / 86400)
  @(@($b.sizes.Keys) + '<unexplained>' | ForEach-Object { $now = if ($_ -eq '<unexplained>') { $b.unexplained } else { $b.sizes[$_] }; $was = if ($_ -eq '<unexplained>') { $a.unexplained } else { $a.sizes[$_] }; $first = if ($_ -eq '<unexplained>') { $s[0].unexplained } else { $s[0].sizes[$_] }
      [pscustomobject]@{ path = $_; gb = [double]$now; grew = [math]::Round([double]$now - [double]$was, 2); perDay = [math]::Round(([double]$now - [double]$was) / $days, 2); normal = [math]::Round([math]::Abs([double]$now - [double]$first) / $span, 2) } } |
    Where-Object { $_.grew -gt 0 } | Sort-Object grew -Descending | Select-Object -First $Top)
}
# ACT names writers, db temp, grown folders
function Get-KitStorageRound {
  $c = Get-KitStorageConf; $vs = @(Invoke-KitStorageTick -Force); $st = Get-KitStorageState
  if (-not $st.normalAt -or ((Get-Date) - [datetime]$st.normalAt).TotalHours -ge 1) {   # hourly: learned normal (14 days), retention
    $nm = @{}; $cut = [DateTimeOffset]::Now.ToUnixTimeSeconds() - $c.keepDays * 86400
    foreach ($v in $vs) { $f = Get-KitStorageFile $v.drive; $nm[$v.drive] = Get-KitDiskNormal (Get-KitStorageSamples $v.drive 20160)
      Invoke-KitLocked $f { $ls = @(Get-Content -LiteralPath $f); $keep = @($ls | Where-Object { $_ -match '"t":(\d+)' -and [long]$Matches[1] -ge $cut }); if ($keep.Count -lt $ls.Count) { Write-KitAtomic $f (($keep -join "`n") + "`n") } } }
    Set-KitStorageState { param($s) $s.normal = $nm; $s.normalAt = (Get-KitStamp) }
  }
  $hm = [double]$c.holdMinutes
  foreach ($v in $vs) {
    "disk $($v.drive): $($v.free) GB free, $(if ($v.rate -ge 0) { '+' })$($v.rate) GB/h (normal $($v.normal)), $(if ([double]::IsInfinity($v.ttf)) { 'not filling' } else { "full in $($v.ttf) h" })"
    $last = if ($st.scanAt) { $st.scanAt[$v.drive] }; $since = if ($last) { ((Get-Date) - [datetime]$last).TotalMinutes } else { 1e9 }
    $rising = $st.trigger -and $st.trigger[$v.drive] -and $v.rate -gt 1.5 * [double]$st.trigger[$v.drive]
    if (($v.scan -and ($since -ge $c.scanCooldownMin -or $rising)) -or $since -ge $c.scanHours * 60 -or (($v.rescue -or $v.anomaly) -and $since -ge 10)) {
      Start-KitStorageScan $v.drive; Set-KitStorageState { param($s) if (-not $s.trigger) { $s.trigger = @{} }; $s.trigger[$v.drive] = $v.rate }
    }
    $h = if ($st.rescues) { $st.rescues[$v.drive] }; $held = $h -and ((Get-Date) - [datetime]$h.at).TotalMinutes -lt $hm
    if ($v.level -eq 'OK') { if ($h) { Set-KitStorageState { param($s) $s.rescues.Remove($v.drive) }; if ($held) { [pscustomobject]@{ level = 'INFO'; what = "disk $($v.drive) back to normal: build hold lifted"; action = 'Nothing to do.' } } }; continue }
    $why = @(); if ($v.anomaly -or $v.rescue) {   # top writers sample ~2 s: once per 5 min while a drive stays anomalous (K20)
      $tw = if ($st.topAt -and ((Get-Date) - [datetime]$st.topAt).TotalMinutes -lt [double](Get-KitParam 'storage.topCacheMinutes')) { @($st.top) } else { $tw0 = @(Get-KitTopWriters); Set-KitStorageState { param($s) $s.top = $tw0; $s.topAt = (Get-KitStamp) }; $st.top = $tw0; $st.topAt = (Get-KitStamp); $tw0 }
      if (@($tw).Count) { $why += "top writers: $(@($tw | ForEach-Object { "$($_.name) ($($_.pid)) $($_.mbs) MB/s" }) -join ', ')" }
      $q = @($(if ($null -ne $script:KitStorageDbQ) { $script:KitStorageDbQ } else { Get-KitDbQueries $c }) | Sort-Object gb -Descending)[0]; if ($q -and $q.gb -gt 0) { $why += "db query $($q.id): $($q.gb) GB temp, $($q.secs) s" } }
    $del = Get-KitHeldDeletedGB $v.root; if ($null -ne $del) { $why += "deleted-but-open $del GB" }
    $g = @(Get-KitFolderGrowth $v.drive); if ($g.Count) { $why += "grew since the last scan: $(@($g | ForEach-Object { "$($_.path) +$($_.grew) GB ($($_.perDay) GB/day, normal $($_.normal))" }) -join '; ') (<unexplained> = deleted-but-open or no access)" }
    $what = "disk $($v.drive): $($v.free) GB free, filling $($v.rate) GB/h$(if (-not [double]::IsInfinity($v.ttf)) { ", full in $($v.ttf) h" })$(if ($v.anomaly) { " ($([math]::Round($v.rate / [math]::Max(0.1, $v.normal))) x normal)" })$(if ($why.Count) { '; ' + ($why -join '; ') })"
    $act = if ($held) { "Rescue ran $(([datetime]$h.at).ToString('HH:mm')), new builds held until $(([datetime]$h.at).AddMinutes($hm).ToString('HH:mm'))$(if (@($h.lines).Count) { ": $(@($h.lines) -join '; ')" }); stop the writer named, then bossy.ps1 storage -Drive $($v.drive) -Since 2h" } else { "Find the writer (bossy.ps1 storage -Drive $($v.drive) -Folders); run bossy.ps1 cleanup" }
    [pscustomobject]@{ level = $v.level; what = $what; action = $act }
  }
}
function Show-KitStorage {
param([string]$Drive, [string]$Since = '24h', [switch]$Folders, [switch]$Scan)
if ($Scan) { foreach ($d in @(if ($Drive) { $Drive } else { Get-KitDrives | ForEach-Object name })) { Invoke-KitStorageScan $d }; return }
$from = if ($Since -match '^(\d+)([mhd]?)$') { (Get-Date).AddMinutes(-[int]$Matches[1] * (@{ m = 1; h = 60 }[$Matches[2]] ?? 1440)) } else { [datetime]$Since }; $t0 = [DateTimeOffset]::new($from).ToUnixTimeSeconds()
foreach ($d in @(if ($Drive) { $Drive } else { Get-KitDrives | ForEach-Object name })) {
  if ($Folders) {
    $fo = try { Read-KitText (Get-KitStorageFile $d 'folders.json') | ConvertFrom-Json -AsHashtable } catch { $null }; $sc = @($fo.scans | Where-Object { $_.t -ge $t0 })
    "== $d folders: $($sc.Count) scan(s) since $($from.ToString('yyyy-MM-dd HH:mm'))$(if (-not $sc.Count) { ' (bossy.ps1 storage -Scan -Drive ' + $d + ')' })"
    if (-not $sc.Count) { continue }; $a = $sc[0]; $b = $sc[-1]; $days = [math]::Max(0.01, ($b.t - $a.t) / 86400)
    foreach ($k in @($b.sizes.Keys | Sort-Object { - [double]$b.sizes[$_] } | Select-Object -First 25)) { '{0,9:N2} GB {1,8:+0.00;-0.00} ({2,7:N2}/day)  {3}{4}' -f $b.sizes[$k], ($b.sizes[$k] - [double]$a.sizes[$k]), (($b.sizes[$k] - [double]$a.sizes[$k]) / $days), $k, $(if ($fo.tracked[$k].src -eq 'learned') { ' (learned)' }) }
    '{0,9:N2} GB {1,8:+0.00;-0.00}  <unexplained: used minus the folders: deleted-but-open, no access; hardlinks count twice: watch its change>{2}' -f $b.unexplained, ($b.unexplained - [double]$a.unexplained), $(if ($null -ne $b.deleted) { "; `$Deleted $($b.deleted) GB" })
    continue
  }
  $xs = @(Get-KitStorageSamples $d | Where-Object { $_.t -ge $t0 }); "== ${d}: $($xs.Count) sample(s) since $($from.ToString('yyyy-MM-dd HH:mm'))"
  if (-not $xs.Count) { continue }; $step = [math]::Max(1, [math]::Ceiling($xs.Count / 40)); $pv = $null
  for ($i = 0; $i -lt $xs.Count; $i += $step) { $x = $xs[$i]; $tm = [DateTimeOffset]::FromUnixTimeSeconds($x.t).LocalDateTime
    '{0}  {1,8:N1} GB free{2}' -f $tm.ToString('MM-dd HH:mm'), $x.free, $(if ($pv) { ' {0,8:+0.0;-0.0} GB' -f ($x.free - $pv.free) }); $pv = $x }
  foreach ($e in @(Read-KitLog disk $from | Where-Object { $_.drive -eq $d -or $_.event -eq 'db-kill' })) { "  $(([datetime]$e.at).ToString('MM-dd HH:mm')) $($e.event): $(if ($e.lines) { @($e.lines) -join '; ' } else { $e.query })" }
}
if ($Folders) { foreach ($s in @(Get-KitDepStores -Links)) { "DEP STORE $(Format-KitDepStore $s)" } }   # a disk audit reads who uses a store before it calls one an orphan
}
# ---- orphans: scratch DB servers and suspended git children whose launcher is gone (bossy.ps1 cleanup; moved from supervise-resources.ps1 at its cap)
# scratch DB servers (tests' Start-TestMySql, an agent's probe) with a data dir in any kit runtime's work/: launcher gone for
# idle.graceMinutes -> orphan; Windows mysqld = a monitor + its worker child, so the worker goes too (killing the monitor alone orphaned 6)
function Get-KitScratchOrphans($Procs = $null, [datetime]$At = (Get-Date)) {
  if ($null -eq $Procs) { $Procs = @(Get-SysProcs) }
  $rx = "--datadir=(`"[^`"]*|[^`" ]*)[\\/]$([regex]::Escape($script:KitPathMap.runtimeDir))[\\/]work[\\/]"   # never across into the next argument (--tmpdir)
  $dbs = @($Procs | Where-Object { $_.Name -match '^(mysqld|mariadbd)(\.exe)?$' -and "$($_.CommandLine)" -match $rx })
  foreach ($d in $dbs | Where-Object { $_.ParentId -notin $dbs.Id -and $_.Created }) {
    $par = @($Procs | Where-Object Id -eq $d.ParentId)[0]
    if (($par -and (-not $par.Created -or $par.Created -le $d.Created)) -or ($At - $d.Created).TotalMinutes -lt [double](Get-KitParam 'idle.graceMinutes')) { continue }   # a pid reused later is no launcher
    [pscustomobject]@{ id = $d.Id; ids = @(@($d.Id) + @($dbs | Where-Object ParentId -eq $d.Id | ForEach-Object Id)); dir = $(if ("$($d.CommandLine)" -match '--datadir="?([^" ]+)') { $Matches[1] }) }
  }
}
function Stop-KitScratchOrphans([switch]$DryRun) {
  if ($env:KIT_KEEP_DAEMONS) { return }   # tests: never the machine's servers
  foreach ($o in @(Get-KitScratchOrphans)) { if (-not $DryRun) { foreach ($i in $o.ids) { Stop-SysProcess $i } }   # monitor first (no restart), then its worker found before
    "$(if ($DryRun) { 'would stop' } else { 'stopped' }) orphan scratch DB server pid $($o.ids -join '+') ($($o.dir))" }
}
# the one kit-tests mysqld (tests/test-mysql.ps1, started outside a run's kill-on-close job): a hard-killed run left it with no live
# owner or holder; lock free and server.json untouched for idle.graceMinutes -> a clean shutdown (data kept), the next take restarts it
function Stop-KitTestMySqlUnheld([switch]$DryRun) {
  if ($env:KIT_KEEP_DAEMONS) { return }
  $sf = Get-KitPath kit-tests-db; if (-not (Test-Path -LiteralPath $sf)) { return }
  $live = { param($s) "$s" -match '^(\d+):(\d+)$' -and "$(try { (Get-Process -Id ([int]$Matches[1]) -ErrorAction Stop).StartTime.ToUniversalTime().Ticks } catch {})" -eq $Matches[2] }
  $st = try { Read-KitText $sf | ConvertFrom-Json } catch { return }
  if (-not (& $live $st.server) -or (& $live $st.owner) -or @($st.holders | Where-Object { & $live $_ }).Count) { return }
  if (((Get-Date) - (Get-Item -LiteralPath $sf).LastWriteTime).TotalMinutes -lt [double](Get-KitParam 'idle.graceMinutes')) { return }
  $lk = try { [IO.File]::Open((Join-Path (Split-Path $sf) 'mysql.lock'), 'OpenOrCreate', 'ReadWrite', 'None') } catch { return }   # an area holds it
  try { if (-not $DryRun) { $null = & mysqladmin -h 127.0.0.1 -P ([int]$st.port) -u root shutdown 2>&1 }
    "$(if ($DryRun) { 'would stop' } else { 'stopped' }) the kit-tests mysqld pid $(("$($st.server)" -split ':')[0]): no live run holds it" } finally { $lk.Dispose() }
}
function Invoke-KitCleanupScratch { foreach ($l in @(Stop-KitScratchOrphans -DryRun:$DryRun) + @(Stop-KitTestMySqlUnheld -DryRun:$DryRun) + @(Stop-KitSuspendedOrphans -DryRun:$DryRun)) { [void]$actions.Add($l) } }
# seat logins a crashed run left (qa.userRecipes seats): pokey.ps1 seat cleanup deactivates the ones idle past seats.idleMinutes
function Invoke-KitCleanupSeatLogins {
  if (-not @((Get-KitProps (Get-KitSetting 'qa.userRecipes' $null)) | Where-Object { $_.Value.seats }).Count) { return }
  $sa = @('seat', 'cleanup'); if ($DryRun) { $sa += '-DryRun' }
  foreach ($l in @(& $KitCmd.qa @sa 2>&1 | ForEach-Object { "$_" } | Where-Object { $_ -match 'seat login .* on ' })) { [void]$actions.Add($l) }
}
# K86: git / glab / gh children left suspended (every thread) by a parent killed mid-spawn never run again: parent gone for idle.graceMinutes -> stopped
function Get-KitSuspendedOrphans($Procs = $null, [datetime]$At = (Get-Date), [scriptblock]$IsSuspended = { param($id) $tp = Get-Process -Id $id -ErrorAction SilentlyContinue; $tp -and $tp.Threads.Count -and -not @($tp.Threads | Where-Object { "$($_.WaitReason)" -ne 'Suspended' }).Count }) {
  if ($null -eq $Procs) { $Procs = @(Get-SysProcs) }
  foreach ($d in @($Procs | Where-Object { $_.Name -match '^(git|glab|gh)(\.exe)?$' -and $_.Created -and ($At - $_.Created).TotalMinutes -ge [double](Get-KitParam 'idle.graceMinutes') })) {
    $par = @($Procs | Where-Object Id -eq $d.ParentId)[0]
    if ($par -and (-not $par.Created -or $par.Created -le $d.Created)) { continue }   # a live parent (a pid reused later is none)
    if (& $IsSuspended $d.Id) { [pscustomobject]@{ id = $d.Id; cmd = "$($d.CommandLine)" } }
  }
}
function Stop-KitSuspendedOrphans([switch]$DryRun) {
  if ($env:KIT_KEEP_DAEMONS -or -not $IsWindows) { return }
  foreach ($o in @(Get-KitSuspendedOrphans)) { if (-not $DryRun) { Stop-SysProcess $o.id }; "$(if ($DryRun) { 'would stop' } else { 'stopped' }) suspended orphan pid $($o.id) ($($o.cmd))" }
}
# ---- starts: process starts per hour of the kit's tools (supervise INFO line, dashboard notes; Windows writes the registry per start)
# a thread polls the process table every 50 ms for the sweep's first 10 s (about half a core meanwhile; no admin, no child process;
# a shorter start is missed); the sweep's own descendants are left out
function Start-KitSupervisePrefetchProcStarts([string[]]$Names = @('git', 'pwsh', 'python', 'node'), [double]$Seconds = 10) {
  if (-not $IsWindows) { return }   # the registry write per start (BAM) is Windows only
  $box = [hashtable]::Synchronized(@{ stop = $false; sec = 0.0; n = @{} }); $ps = [powershell]::Create()
  $null = $ps.AddScript({ param($Names, $Self, $Box, $Seconds)
      $seen = [Collections.Generic.HashSet[int]]::new(); foreach ($p in [Diagnostics.Process]::GetProcesses()) { [void]$seen.Add($p.Id); $p.Dispose() }
      $own = [Collections.Generic.HashSet[int]]::new(); [void]$own.Add($Self); $sw = [Diagnostics.Stopwatch]::StartNew(); $tree = @($Names) + 'cmd'
      while (-not $Box.stop -and $sw.Elapsed.TotalSeconds -lt $Seconds) {
        foreach ($p in [Diagnostics.Process]::GetProcesses()) { try {
            if (-not $seen.Add($p.Id) -or ($n = $p.ProcessName) -notin $tree) { continue }
            $pp = try { $p.Parent.Id } catch { 0 }; if ($pp -and $own.Contains([int]$pp)) { [void]$own.Add($p.Id); continue }
            if ($n -in $Names) { $Box.n[$n] = 1 + [int]$Box.n[$n] } } finally { $p.Dispose() } }
        $Box.sec = $sw.Elapsed.TotalSeconds; Start-Sleep -Milliseconds 50 } }).AddArgument($Names).AddArgument($PID).AddArgument($box).AddArgument($Seconds)
  $script:KitProcStarts = @{ ps = $ps; box = $box; names = $Names; h = $ps.BeginInvoke() }
}
function Get-KitSuperviseFlagsProcStarts([switch]$AutoFix) {
  $s = $script:KitProcStarts; if (-not $s) { return }; $script:KitProcStarts = $null
  $s.box.stop = $true; try { if (-not $s.h.AsyncWaitHandle.WaitOne(2000)) { $s.ps.Stop() }; $s.ps.Dispose() } catch { }
  $sec = [double]$s.box.sec; if ($sec -lt 5) { return }
  $per = @($s.names | ForEach-Object { "$_ $('{0:N0}' -f ([int]$s.box.n[$_] * 3600 / $sec))" }) -join ' · '
  [pscustomobject]@{ level = 'INFO'; what = "PROCESS STARTS: per hour $per (sampled $([int]$sec) s this sweep, its own children left out)"; action = 'Nothing to do; many git starts: kitty (kind fix) looks for a loop.' }
}
# ---- logs: age and size caps (bossy.ps1 cleanup)
# lines older than logs.keepDays (2 x the longest retro gap, >= 30 d) or over logs.maxMB roll into logs-summary.jsonl per stream and month; retired
# lessons stay raw (tidy compares against them); one shared handle keeps lines appended meanwhile
$script:KitLogTrim = @{ 'signals' = @('skill', 'kind', 'text'); 'decisions-log' = @('event', 'agent', 'question'); 'deploy-log' = @('event', 'target', 'note'); 'scope-log' = @('event', 'mr') }
function Invoke-KitLogTrim([switch]$DryRun, [datetime]$Now = (Get-KitNow)) {
  $rs = Get-KitPath last-retro; if (-not $DryRun -and (Test-Path -LiteralPath $rs)) { try { Add-KitParamObs 'logs.keepDays' ($Now - [datetime](Get-Content -LiteralPath $rs -Raw).Trim()).TotalDays 'signals' } catch {} }
  $sumF = Get-KitPath logs-summary -Create; $seen = @{}; foreach ($l in @(Get-Content -LiteralPath $sumF -ErrorAction SilentlyContinue)) { $o = try { $l | ConvertFrom-Json } catch { $null }; if ($o) { $seen["$($o.stream)|$($o.period)|$($o.from)|$($o.to)|$($o.n)"] = 1 } }
  foreach ($sn in @($script:KitLogTrim.Keys | Sort-Object)) {
    $f = Get-KitPath $sn; if (-not (Test-Path -LiteralPath $f)) { continue }
    if (-not $DryRun) { Add-KitParamObs 'logs.maxMB' ((Get-Item -LiteralPath $f).Length / 1MB) $sn }   # its size each cleanup: the cap's data
    $by = $script:KitLogTrim[$sn]; $cut = $Now.AddDays(-[double](Get-KitParam 'logs.keepDays' $null $sn)); $old = [Collections.Generic.List[object]]::new(); $keep = [Collections.Generic.List[string]]::new()
    Invoke-KitLocked $f {
      $fs = [IO.FileStream]::new($f, 'Open', 'ReadWrite', 'ReadWrite, Delete'); $enc = [Text.UTF8Encoding]::new($false)
      try {
        $sr = [IO.StreamReader]::new($fs, $enc, $true, 65536, $true); $raw = $sr.ReadToEnd()
        foreach ($l in @($raw -split "`r?`n" | Where-Object { $_ })) { $o = try { $l | ConvertFrom-Json } catch { $null }
          if (-not $o.at -or [datetime]$o.at -ge $cut -or ($sn -eq 'signals' -and $o.kind -eq 'retired')) { $keep.Add($l) } else { $old.Add($o) } }
        # over logs.maxMB on top of the age: the oldest kept lines roll too, until half the cap is left
        $capB = [double](Get-KitParam 'logs.maxMB' $null $sn) * 1MB; $kb = [long](@($keep | ForEach-Object { $enc.GetByteCount($_) + 1 }) + 0 | Measure-Object -Sum).Sum
        if ($capB -gt 0 -and $kb -gt $capB) { $k2 = @($keep); $keep.Clear()
          foreach ($l in $k2) { $o = try { $l | ConvertFrom-Json } catch { $null }
            if ($kb -gt $capB / 2 -and $o.at -and -not ($sn -eq 'signals' -and $o.kind -eq 'retired')) { $old.Add($o); $kb -= $enc.GetByteCount($l) + 1 } else { $keep.Add($l) } } }
        if ($DryRun -or -not $old.Count) { return }
        foreach ($g in @($old | Group-Object { ([datetime]$_.at).ToString('yyyy-MM') })) {
          $cnt = [ordered]@{}; foreach ($x in $g.Group) { $kk = "$((Get-KitMember $x ($by[0])))$(if ((Get-KitMember $x ($by[1]))) { "/$((Get-KitMember $x ($by[1])))" })"; $cnt[$kk] = [int]$cnt[$kk] + 1 }
          $facts = @($g.Group | Where-Object { "$((Get-KitMember $_ ($by[2])))" } | Group-Object { "$((Get-KitMember $_ ($by[2])))" } | Sort-Object Count -Descending | Select-Object -First 5 | ForEach-Object { $t = $_.Name; "$($_.Count)x $($t.Substring(0, [math]::Min(160, $t.Length)))" })
          $ats = @($g.Group | ForEach-Object { [datetime]$_.at } | Sort-Object); $from = $ats[0].ToString('o'); $to = $ats[-1].ToString('o')
          if (-not $seen["$sn|$($g.Name)|$from|$to|$($g.Count)"]) { Write-KitLog logs-summary summary ([ordered]@{ at = (Get-KitStamp stored $Now); stream = $sn; period = $g.Name; n = $g.Count; from = $from; to = $to; by = $cnt; facts = $facts }) }
        }
        $tail = $sr.ReadToEnd()   # appended since the first read: kept
        $b = $enc.GetBytes((@($keep) + @($tail -split "`r?`n" | Where-Object { $_ }) | ForEach-Object { "$_`n" }) -join '')
        $fs.Position = 0; $fs.Write($b, 0, $b.Length); $fs.SetLength($b.Length); $fs.Flush()
      } finally { $fs.Dispose() }
    }
    if ($old.Count) { [pscustomobject]@{ stream = $sn; rolled = $old.Count; kept = $keep.Count; days = [math]::Round(($Now - $cut).TotalDays) } }
  }
}
# a kit line file over logs.maxMB ($Ctx: its stream or folder): the oldest lines go until half the cap is left (the next trim waits
# for that much growth, not one rewrite a cleanup) -> the MB cut, else nothing
function Limit-KitLogFile([string]$File, [string]$Ctx, [switch]$DryRun) {
  $len = [long](Get-Item -LiteralPath $File -ErrorAction SilentlyContinue).Length; $capB = [double](Get-KitParam 'logs.maxMB' $null $Ctx) * 1MB
  if ($capB -le 0 -or $len -le $capB) { return }
  if ($DryRun) { return [math]::Round(($len - $capB / 2) / 1MB, 1) }
  Invoke-KitLocked $File {
    # no write sharing: an append handle held meanwhile would write at its old offset (zero-filled file); a live writer: next cleanup
    $fs = try { [IO.FileStream]::new($File, 'Open', 'ReadWrite', 'Read') } catch [IO.IOException] { return }
    try { $fs.Position = [long][math]::Max(0.0, $fs.Length - $capB / 2); $b = [byte[]]::new($fs.Length - $fs.Position); $r = 0
      while ($r -lt $b.Length) { $x = $fs.Read($b, $r, $b.Length - $r); if ($x -le 0) { break }; $r += $x }
      $i = [Array]::IndexOf($b, [byte]10) + 1; $n = $r - $i   # from the first whole line
      $was = $fs.Length; $fs.Position = 0; $fs.Write($b, $i, $n); $fs.SetLength($n); $fs.Flush(); [math]::Round(($was - $n) / 1MB, 1)
    } finally { $fs.Dispose() }
  }
}
# bossy.ps1 cleanup (its $actions, $DryRun, Gone, Size): every kit log and history file capped by age and size -> notes
# (not named Invoke-KitCleanup*: that prefix is a cleanup hook, run a second time before the keep pass)
function Invoke-KitLogCaps {
  $envLogs = [IO.Path]::GetFullPath((Get-KitPath localenv-logs))   # local env rotates these (logMaxMB): a rewrite races the writer
  # line files over logs.maxMB (learned per context from each cleanup's largest file): logs/ (context: its folder), cache/ top level,
  # durable streams Invoke-KitLogTrim does not roll (context: the stream); a JSON data file over it: listed (no line to cut)
  $lgRoot = [IO.Path]::GetFullPath((Get-KitPath logs)).TrimEnd('\', '/'); $cacheDir = Get-KitPath cache
  $capFiles = @(@(Get-ChildItem $lgRoot -File -Recurse -Include '*.log', '*.jsonl', '*.txt' | Where-Object { -not $_.FullName.StartsWith($envLogs, [StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { @{ f = $_.FullName; c = $(if ($_.DirectoryName -ieq $lgRoot) { 'logs' } else { $_.Directory.Name }) } }) +
    @(Get-ChildItem -Path (Join-Path $cacheDir '*') -File -Include '*.log', '*.jsonl', '*.txt' | ForEach-Object { @{ f = $_.FullName; c = 'cache' } }) +
    @(@($script:KitLogMap.streams) + 'disk-writes', 'kit-tests-history' | Where-Object { (Get-KitMember $pm.durable $_) -and -not $script:KitLogTrim.ContainsKey($_) } | ForEach-Object { @{ f = (Get-KitPath $_); c = $_ } } | Where-Object { Test-Path -LiteralPath $_.f }))
  if (-not $DryRun) { foreach ($g in @($capFiles | Group-Object { $_.c })) { Add-KitParamObs 'logs.maxMB' ((@($g.Group | ForEach-Object { (Get-Item -LiteralPath $_.f).Length }) | Measure-Object -Maximum).Maximum / 1MB) $g.Name } }
  foreach ($cf in $capFiles) { $cutMB = Limit-KitLogFile $cf.f $cf.c -DryRun:$DryRun; if ($cutMB) { $script:freed += [long]($cutMB * 1MB); [void]$actions.Add([pscustomobject]@{ mb = $cutMB; why = 'trimmed oldest lines (over logs.maxMB)'; path = $cf.f }) } }
  $dataCap = [double](Get-KitParam 'logs.maxMB' $null 'data') * 1MB
  foreach ($jf in @(@(Get-ChildItem $cacheDir -File -Filter '*.json') + @(Get-ChildItem $sd -File -Filter '*.json') | Where-Object { $_.Length -gt $dataCap })) { "data file over logs.maxMB (JSON, not trimmed; fix its writer): $($jf.FullName) $([math]::Round($jf.Length / 1MB, 1)) MB" }
  # the audit folder over logs.auditMaxMB (learned from its total each cleanup): its oldest days go first, the newest stays
  $aDays = @(Get-ChildItem (Get-KitPath audit) -Directory -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object { @{ d = $_; b = [long](Size $_.FullName) } })
  $aTot = [long](@($aDays | ForEach-Object { $_.b }) + 0 | Measure-Object -Sum).Sum; if (-not $DryRun -and $aTot) { Add-KitParamObs 'logs.auditMaxMB' ($aTot / 1MB) }
  $aCap = [double](Get-KitParam 'logs.auditMaxMB') * 1MB
  foreach ($ad in @($aDays | Select-Object -SkipLast 1)) { if ($aTot -le $aCap) { break }; Gone $ad.d.FullName 'audit over logs.auditMaxMB (oldest day first)'; $aTot -= $ad.b }
  foreach ($x in @(Invoke-KitLogTrim -DryRun:$DryRun)) { [void]$actions.Add([pscustomobject]@{ mb = 0; why = "rolled into logs-summary.jsonl ($($x.days) d kept raw)"; path = "$($x.stream): $($x.rolled) line(s), $($x.kept) kept" }) }   # signals, decisions, deploys
}
