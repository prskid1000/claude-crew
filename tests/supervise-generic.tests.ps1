#Requires -Version 7
<#
supervise-generic.tests.ps1: supervise resources (QA seats of gone sessions, board show leases, tidy prep, untracked MRs, -Brief
report; from supervise.tests) and on neutral and custom config: cleanup.idleDaemons, storage.toolCaches, gate.labels,
builds per agent (gate card, gate.buildsPerHour WATCH).
Usage: pwsh -NoProfile -File <kit>/tests/supervise-generic.tests.ps1 (or tests/kit-tests.ps1 -Area supervise-generic).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit supgen; $O = Join-Path $k 'skills/bossy/bossy.ps1'
# storage.db.maxGB unset: no temp cap, a 7 GB query is not killed; 5 = killed (LEGACY value)
$sd = Join-Path (Kd) 'sdb'; New-Item -ItemType Directory -Force $sd | Out-Null
# use / kill are shell builtins (cmd or sh): a pwsh fake missed the 5 s hook limit under a loaded suite (timed out -> db skipped 5 min)
$cap = Invoke-PsTest storage-cap @'
$null = . $args[0] 6>$null; $sd = $args[1]   # the 5 s hook limit is timed elsewhere: a cmd start under a loaded suite took longer (flaky skip)
function Invoke-KitShellLine([string]$Cmd, [int]$Sec = 90) { if ($KitIsWindows) { Invoke-KitExe 'cmd.exe' @() $Sec "/d /s /c `"$Cmd`"" } else { Invoke-KitExe '/bin/sh' @('-c', $Cmd) $Sec } }
$db = @{ use = 'echo 43 7 30 SELECT big'; kill = "echo {id} >> `"$sd/killed.txt`"" }
$__cfg = [pscustomobject]@{ storage = [pscustomobject]@{ db = [pscustomobject]$db } }; $null = Invoke-KitStorageTick -Force; "nocap:$(-not (Test-Path "$sd/killed.txt"))"
$db.maxGB = 5; $__cfg = [pscustomobject]@{ storage = [pscustomobject]@{ db = [pscustomobject]$db } }; $null = Invoke-KitStorageTick -Force; "cap:$("$(Get-Content "$sd/killed.txt")".Trim() -eq '43')"
'@ @($O, $sd)
Expect-Each $cap 'storage db cap: #' 'nocap', 'cap' -Show 4
# K20: an anomalous drive's round: one db query list a sweep (the tick's), top writers sampled once per 5 min
$rnd = Invoke-PsTest storage-round @'
$null = . $args[0] 6>$null; $global:dbc = 0; $global:twc = 0; function Get-KitDbQueries($C) { $global:dbc++; @() }; function Get-KitTopWriters { $global:twc++; @([pscustomobject]@{ name = 'w'; pid = 1; mbs = 9 }) }
function Get-KitDrives { @([pscustomobject]@{ name = 'Q'; root = 'Q:\'; free = 3; size = 100; kit = $true }) }; function Get-KitDiskVerdict { [pscustomobject]@{ level = 'WATCH'; anomaly = $true; rate = 9; ttf = 0.3; free = 3; normal = 0.1 } }
function Get-KitHeldDeletedGB { $null }; function Get-KitFolderGrowth { @() }; function Start-KitStorageScan { }
$r1 = @(Get-KitStorageRound); $r2 = @(Get-KitStorageRound); "round:$($global:dbc):$($global:twc):$(@($r2 | Where-Object { "$($_.what)" -match 'top writers: w \(1\)' }).Count)"
'@ @($O)
Expect "storage round: one db query list a sweep, top writers cached 5 min ($(@($rnd)[-1]))" (@($rnd)[-1] -eq 'round:2:1:1')
# K70 (K7 fix): an empty scan.lock (a failed start) older than a minute is replaced; a fresh one (a starter mid-write) is left
$slk = Invoke-PsTest storage-lock @'
$null = . $args[0] 6>$null; $env:KIT_STORAGE_SCAN = '1'; $global:sp = 0; function Start-Process { $global:sp++; [pscustomobject]@{ Id = $PID } }
$lk = Get-KitStorageFile 'Q' 'scan.lock'; New-Item -ItemType Directory -Force (Split-Path $lk) | Out-Null
Set-Content -LiteralPath $lk '' -NoNewline; Start-KitStorageScan 'Q'; $fresh = "$($global:sp):$((Get-Item -LiteralPath $lk).Length)"
(Get-Item -LiteralPath $lk).LastWriteTime = (Get-Date).AddMinutes(-3); Start-KitStorageScan 'Q'; "lock:$fresh/$($global:sp):$((Read-KitText $lk | ConvertFrom-Json).pid -eq $PID)"
'@ @($O)
Expect "storage scan: an old empty scan.lock is replaced, a fresh one left ($(@($slk)[-1]))" (@($slk)[-1] -eq 'lock:0:0/1:True')
# generic: idle daemons only from cleanup.idleDaemons (busyKinds hold them), tool caches from storage.toolCaches, gate.labels before built-in kinds
$gen = Invoke-PsTest res-generic @'
$null = . $args[0] 6>$null; Remove-Item Env:KIT_KEEP_DAEMONS -ErrorAction SilentlyContinue
$now = Get-Date; $actions = [Collections.ArrayList]::new(); $DryRun = $true; $gtLedger = Join-Path $args[1] 'gt'; function Get-KitGateLedger { $gtLedger }; New-Item -ItemType Directory -Force $gtLedger | Out-Null
function Get-SysProcs([string]$Name) { @([pscustomobject]@{ Id = 7; Name = 'java'; CommandLine = 'java GradleDaemon'; Created = $now.AddHours(-1); WorkingSet = 1GB }, [pscustomobject]@{ Id = 8; Name = 'node'; CommandLine = 'node tsserver'; Created = $now.AddHours(-1); WorkingSet = 1GB }) | Where-Object Name -match $Name }
Invoke-KitCleanupResources; "none:$($actions.Count -eq 0)"
$__cfg = [pscustomobject]@{ cleanup = [pscustomobject]@{ idleDaemons = @([pscustomobject]@{ process = '^node$'; match = 'tsserver'; label = 'TS server' }) } }
Invoke-KitCleanupResources; "own:$($actions.Count -eq 1 -and $actions[0] -match '^stopped idle TS server pid 8 ')"
$actions.Clear(); $__cfg.cleanup.idleDaemons[0] | Add-Member busyKinds '^tsc' ; Set-Content (Join-Path $gtLedger 'b.json') (@{ kind = 'tsc-lint'; pid = $PID; start = (Get-Process -Id $PID).StartTime.ToString('o') } | ConvertTo-Json)
function Test-KitPid { $true }; Invoke-KitCleanupResources; "busy:$($actions.Count -eq 0)"
$__cfg = [pscustomobject]@{ storage = [pscustomobject]@{ toolCaches = @('~/.mine', '{localAppData}/x') } }
"caches:$((@(Get-KitToolCaches 'H' 'L') -join ',') -eq 'H/.mine,L/x' -and (@(Get-KitToolCaches 'H' '') -join ',') -eq 'H/.mine')"
$__cfg = $null; "cachedef:$(@(Get-KitToolCaches 'H' 'L') -contains 'H/.gradle')"
"labels-def:$((Get-KitGateGroup 'maven-test' 'x') -eq 'maven test' -and (Get-KitGateGroup 'zig' 'x') -eq 'zig' -and (Get-KitGateGroup '' 'x') -eq 'other')"   # an unknown kind = its own row; presets only label
$script:KitGateLabels = $null; $__cfg = [pscustomobject]@{ gate = [pscustomobject]@{ labels = [pscustomobject]@{ _readme = 'x'; 'zig build' = '^zig'; 'all maven' = '^maven' } } }
"labels:$((Get-KitGateGroup 'zig' 'x') -eq 'zig build' -and (Get-KitGateGroup 'maven-test' 'x') -eq 'all maven' -and (Get-KitGateGroup 'ng-test' 'x') -eq 'js tests')"
$sp = { param($i, $p, $n, $c, $m) [pscustomobject]@{ Id = $i; ParentId = $p; Name = $n; CommandLine = $c; Created = $now.AddMinutes(-$m) } }; $rd = $script:KitPathMap.runtimeDir; $wd = "--no-defaults `"--datadir=D:/k/$rd/work/tests/mysqld-1`""
$so = @(Get-KitScratchOrphans @((& $sp 50 1 'pwsh.exe' 'pwsh' 120), (& $sp 51 50 'mysqld.exe' $wd 60), (& $sp 60 99 'mysqld.exe' $wd 60), (& $sp 61 60 'mysqld.exe' $wd 60), (& $sp 70 99 'mysqld.exe' $wd 2),
  (& $sp 80 99 'mysqld.exe' "--defaults-file=D:/k/env.ini --datadir=D:/k/data --tmpdir=D:/k/$rd/work/tmp" 60),(& $sp 90 91 'mariadbd' "--datadir=/k/$rd/work/agents/x/probe" 60), (& $sp 91 1 'bash' 'bash' 5)) $now)
"scratch:$(($so | ForEach-Object { $_.ids -join '+' }) -join ',')"
# the kit-tests mysqld outside a run's job: no live owner or holder, lock free, idle -> stopped; the lock held or a live holder -> kept
$tsf = Get-KitPath kit-tests-db; $null = New-Item -ItemType Directory -Force (Split-Path $tsf); $meS = "${PID}:$((Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks)"
$tsW = { param($h) @{ server = $meS; port = 1; owner = '1:1'; holders = @($h) } | ConvertTo-Json | Set-Content $tsf; (Get-Item $tsf).LastWriteTime = $now.AddHours(-2) }
& $tsW '2:2'; $tu1 = @(Stop-KitTestMySqlUnheld -DryRun); $tlk = [IO.File]::Open((Join-Path (Split-Path $tsf) 'mysql.lock'), 'OpenOrCreate', 'ReadWrite', 'None'); $tu2 = @(Stop-KitTestMySqlUnheld -DryRun); $tlk.Dispose()
& $tsW $meS; $tu3 = @(Stop-KitTestMySqlUnheld -DryRun); "unheld:$(@($tu1 | Where-Object { $_ -match "^would stop the kit-tests mysqld pid $PID" }).Count)/$($tu2.Count)/$($tu3.Count)"
# K86: a suspended git / glab child whose parent is gone goes; a live parent, a running one, a young one or another name stays
$sus = @(Get-KitSuspendedOrphans @((& $sp 50 1 'pwsh.exe' 'pwsh' 120), (& $sp 52 99 'git.exe' 'git remote -v' 60), (& $sp 53 50 'git.exe' 'git remote -v' 60), (& $sp 54 99 'git.exe' 'git fetch' 60),
  (& $sp 55 99 'git.exe' 'git remote -v' 2), (& $sp 56 99 'node.exe' 'node x' 60)) $now { param($id) $id -ne 54 })
"suspended:$(@($sus.id) -join ',')"
$allDrv = @(Get-KitDrives).Count; function Get-KitInternalLetters { @('Q') }; "intdrv:$($allDrv -ge 1 -and @(Get-KitDrives).Count -eq 0)"   # a drive on no internal disk (USB, external, phone): not watched
'@ @($O, (Kd))
Expect-Each $gen 'resources generic: #' 'none', 'own', 'busy', 'caches', 'cachedef', 'labels-def', 'labels', 'intdrv' -Show 6
Expect "suspended orphans: a suspended git child whose parent is gone past idle.graceMinutes is stopped; a live parent, a running, a young or a non-git one stays ($(@($gen) -match '^suspended:'))" (@($gen) -contains 'suspended:52')
Expect "scratch DB servers: launcher gone past idle.graceMinutes = orphan, its worker child too; a live or reused-later launcher, a young one, an env server (data dir outside runtime work/, its --tmpdir inside) stay; monitor first ($(@($gen) -match '^scratch:'))" (@($gen) -contains 'scratch:60+61,90')
Expect "kit-tests mysqld outside a run's job: no live owner or holder, lock free, idle -> stopped; the lock held or a live holder -> kept ($(@($gen) -match '^unheld:'))" (@($gen) -contains 'unheld:1/0/0')
# a CI-raised test task (tracker.ciTaskPattern): track add of its merged fix MR promotes it with no testing docs, holds while the
# named job runs again on its branch, closes it with ONE qa-result comment linking the passing job; a plain task keeps the doc gate
$ciTrack = Invoke-PsTest track-ci @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
$__cfg = if ($__cfg) { $__cfg } else { [pscustomobject]@{} }; $__cfg | Add-Member -Force process ([pscustomobject]@{ gates = [pscustomobject]@{ promote = 'builtin:testingDocs' } })   # the legacy row: a plain task keeps the doc gate
$KitConf.TrackerType = 'fake'; $global:st = 'open'; $global:kc = @(); $global:jobSt = 'running'; $global:tname = '[Backend Unit Test] Stale tests'
$jobUrl = 'https://h/g/api/-/jobs/'
function Get-TrackerTask($id) { [pscustomobject]@{ name = $global:tname; status = $global:st; subtasks = @(); description = "**Pipeline:** [x](https://h/g/api/-/pipelines/100)`n**Branch:** staging/x @ abc`n**Job:** [x](${jobUrl}7)" } }
function Set-TrackerStatus($id, $s) { $global:st = $s }
function Set-TrackerKitComment($id, $kind, $text) { $global:kc += "$kind|$text" }
function Get-TrackerComments($id) { @() }
function Start-Process { }
function ProjPath($r) { "g/$r" }
$__cfg | Add-Member -Force NoteProperty tracker ([pscustomobject]@{ ciTaskPattern = '^\W*\[[^\]]*Unit Test\]' })   # LEGACY tracker.ciTaskPattern
function Invoke-HostApi([string]$Path, [string]$Method = 'GET', [hashtable]$Fields = @{}, [switch]$NoMemo) { [pscustomobject]@{ state = 'merged' } }
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) {
  switch ($Verb) { 'ci.parseUrl' { $j = [regex]::Match("$($A.text)", '(?<u>https?://\S+?/jobs/(?<id>\d+))'); @{ url = $j.Groups['u'].Value; job = $j.Groups['id'].Value; run = [regex]::Match("$($A.text)", '/pipelines/(\d+)').Groups[1].Value } }
    'mr.get' { [pscustomobject]@{ state = 'merged'; merge_commit_sha = 'm1' } } 'ci.runs' { @([pscustomobject]@{ id = 101; sha = 's1' }, [pscustomobject]@{ id = 99; sha = 's0' }) } 'repo.base' { [pscustomobject]@{ id = 'm1' } } 'mr.url' { "https://h/$($A.repo)/-/merge_requests/$($A.n)" }
    'ci.jobs' { if ("$($A.id)" -eq '100') { @([pscustomobject]@{ id = 7; name = 'unit-x'; status = 'failed' }) } else { @([pscustomobject]@{ id = 9; name = 'unit-x'; status = $global:jobSt; web_url = "${jobUrl}9" }) } } default { $null } } }
$a1 = Invoke-Track add -Task ci1 -Mrs 'api!5' -Detail | Out-String; $s1 = "$global:st|$((Read-KitTracking).tasks['ci1'].done)"
$global:jobSt = 'success'; $r2 = Invoke-Track run -Task ci1 | Out-String
"wait:$($s1 -eq 'promoted|False' -and $a1 -match 'HOLD ci1: CI task not closed: CI job unit-x running on staging/x')"
"closed:$($global:st -eq 'closed' -and (Read-KitTracking).tasks['ci1'].done -and $r2 -match 'DONE ci1: all 1 MRs merged, CI job unit-x passed on staging/x -> closed' -and @($global:kc).Count -eq 1 -and $global:kc[0] -match '^qa-result\|QA: PASS . CI job unit-x passed on staging/x with \[api!5\]\(https://h/\S*api/-/merge_requests/5\) merged: https://h/g/api/-/jobs/9$')"
$global:tname = 'Plain fix'; $global:st = 'open'; $p3 = Invoke-Track add -Task ci2 -Mrs 'api!6' | Out-String
"plain:$($global:st -eq 'open' -and $p3 -match 'ATTENTION ci2: MRs merged, no testing-doc link' -and $null -eq (Get-KitCiTask ci2))"
$global:tname = '[Backend Unit Test] Named'; function Get-TrackerTask($id) { [pscustomobject]@{ name = $global:tname; status = 'open'; subtasks = @(); description = "Re-run the job until green; the job URL is not known.`n**Pipeline:** [https://h/g/api/-/pipelines/100/test\_report](https://h/g/api/-/pipelines/100/test_report)`n**Env:** Staging · job ``unit-x```n**Branch:** ``staging/x`` @ ``abc``" } }
$c4 = Get-KitCiTask ci4; $t4 = Test-KitCiTaskJob $c4 @('api!5')
"named:$("$($c4.jobName)|$($c4.run)|$($c4.branch)|$($t4.state)" -eq 'unit-x|100|staging/x|pass')"
'@ @($O)
Expect-Each $ciTrack 'track: CI task # (wait: track add of a merged MR promotes at once, holds while the job runs again; closed: job passed -> closed + one qa-result comment with the job link; plain: no pattern match = the testing-doc gate; named: a pipeline link + a job name, no job URL)' @('wait', 'closed', 'plain', 'named') 3
# supervise failedTesting: background views (inline: 6-9 s), a 2-beat cache
$qd = TkPath $k qa-runs -Create; $null = New-Item -ItemType Directory -Force "$qd/q1/A1"; & $J @{ subtasks = @(1..4 | ForEach-Object { @{ id = "ft$_"; failedTesting = $true } }); watch = @(@{ id = 'X1'; task = 'ft1'; screen = 'api'; env = 'stg' }) } "$qd/q1/A1/finalize.json"
$tn = TkPath $k tracker-none -Create; $ts = { param($i, $s) & $J @{ id = "ft$i"; name = 'n'; status = $s } "$tn/ft$i.json" }; 1..4 | ForEach-Object { & $ts $_ 'failed testing' }
$ftn = { "$(@((pwsh @np $O supervise -Json 2>$null | Out-String | ConvertFrom-Json).flags.what) -match 'no fix MR linked: ' -replace ' .*')" }
$ftw = { foreach ($bj in @(Get-ChildItem (TkPath $k background) -Filter '*statuses*.json' -ErrorAction SilentlyContinue)) { $bjr = Get-Content $bj.FullName -Raw | ConvertFrom-Json; for ($i = 0; $i -lt 300 -and (Get-Process -Id $bjr.pid -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 100 } } }
$fta = { $svf = TkPath $k supervise-state; $svs = Get-Content $svf -Raw | ConvertFrom-Json -AsHashtable; foreach ($v in $svs.ftStatus.Values) { $v.at = (Get-Date).AddDays(-1).ToString('o') }; $svs | ConvertTo-Json -Depth 20 | Set-Content $svf }
$f1 = & $ftn; & $ftw; $f2 = & $ftn; & $ftw; & $ts 4 'in progress'; $f3 = & $ftn; & $fta; $f4 = & $ftn; & $ftw; & $fta; $f5 = & $ftn
Expect "supervise failedTesting: background views, the result next sweep; the live role decides (a moved-on task drops at once) ($f1 $f2 $f3 $f4 $f5)" ("$f1|$f2$f3$f4$f5" -eq '|4333')
& $J @{ task = 'ft1'; track = @{ task = 'ft1'; done = $true; mrs = @(); doneAt = (Get-Date).AddMinutes(1).ToString('o') } } (Join-Path (TkPath $k tasks -Create) 'ft1.json'); $f6 = & $ftn
& $ts 2 'Closed'; $f7 = & $ftn
$rf = { param($h) & $J @{ task = 'ft3'; track = @{ routes = @(@{ at = (Get-Date).AddHours(-$h).ToString('o') }) } } (Join-Path (TkPath $k tasks) 'ft3.json') }
& $rf 1; $f8 = & $ftn; & $rf 25; $f9 = & $ftn
Expect "supervise failedTesting: routed 24 h, no MR: flagged ($f8 -> $f9)" ("$f8|$f9" -eq '|1')
Expect "supervise failedTesting: merged after the run (doneAt) clears it; closed since the view: no ACT (2026-11-19) ($f5 -> $f6 -> $f7)" ("$f6|$f7" -eq '2|1')
# every view fails (tracker down): one WATCH, not silence
& $ftw; Remove-Item "$tn/ft*.json"; & $fta; $null = & $ftn; & $ftw; & $fta
$fwa = @((pwsh @np $O supervise -Json 2>$null | Out-String | ConvertFrom-Json).flags); $fw = @($fwa | Where-Object { $_.level -eq 'WATCH' -and $_.what -match '^failedTesting views: background .*failed: tracker statuses: 3 view\(s\) failed' })
Expect "supervise failedTesting: failed views are a WATCH ($($fw.Count))" ($fw.Count -eq 1)
Expect "supervise: an unproven QA finding (finalize.json watch, K52) is one WATCH naming run/item, check and env" (@($fwa | Where-Object { $_.level -eq 'WATCH' -and $_.what -match '^1 unproven QA finding.*q1/A1 X1 \(ft1, api\) on stg' }).Count -eq 1)
# gate.cacheFlush: starved gate + big cache -> 1 flush / 30 min; failing command = 1 WATCH
$cft = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
function Get-KitSetting($Key, $Default) { if ($Key -eq 'gate.cacheFlush') { 'flush-now' } else { $Default } }
function Get-CimInstance { [pscustomobject]@{ SystemCacheResidentBytes = 20GB } }
$global:runs = 0; function Invoke-KitExe($Exe, $A, $TimeoutSec) { $global:runs++; [pscustomobject]@{ code = 0; out = ''; err = ''; timedOut = $false } }
function Get-SysMem { [pscustomobject]@{ TotalGB = 64; AvailGB = 9 } }
$m = [pscustomobject]@{ TotalGB = 64; AvailGB = 3 }; $n = Get-Date
$a = Invoke-KitCacheFlush 12 $m $n; $b = Invoke-KitCacheFlush 12 $m $n
"once:$($a.what -eq 'auto-fixed: file cache flush: available 3 -> 9 GB' -and -not $b -and $global:runs -eq 1)"
Remove-Item (Join-Path (Get-KitPath cache) 'cache-flush.stamp')
"short:$(-not (Invoke-KitCacheFlush 5 $m $n) -and $global:runs -eq 1)"
function Get-CimInstance { [pscustomobject]@{ SystemCacheResidentBytes = 4GB } }
"small:$(-not (Invoke-KitCacheFlush 12 $m $n) -and $global:runs -eq 1)"
function Get-CimInstance { [pscustomobject]@{ SystemCacheResidentBytes = 20GB } }
function Invoke-KitExe($Exe, $A, $TimeoutSec) { [pscustomobject]@{ code = 1; out = ''; err = 'Access is denied.'; timedOut = $false } }
$fl = Invoke-KitCacheFlush 12 $m $n
"fail:$($fl.level -eq 'WATCH' -and $fl.what -match 'exit 1: Access is denied')"
Remove-Item (Join-Path (Get-KitPath cache) 'cache-flush.stamp'); function Invoke-KitExe($Exe, $A, $TimeoutSec) { [pscustomobject]@{ code = 0; out = ''; err = ''; timedOut = $false } }
$global:polls = 0; function Get-SysMem { $global:polls++; [pscustomobject]@{ TotalGB = 64; AvailGB = 3 } }   # no gain: polls only within its budget
$nb = Invoke-KitCacheFlush 12 $m $n 2
"budget:$($global:polls -eq 1 -and $nb.what -match 'available 3 -> 3 GB')"
'@
Expect-Each (Invoke-PsTest 'cache-flush' $cft @($O)) 'cache flush: #' @('once', 'short', 'small', 'fail', 'budget')
# (cap move from crafty.tests.ps1)
$gt = & { . (Lib); Update-KitTracking { param($t) $t.tasks['g1'] = @{ task = 'g1' }; $t.tasks['g2'] = @{ task = 'g2' } }; "$(Remove-KitGoneTask g1 'HTTP 404 Task not found, deleted') $(Remove-KitGoneTask g2 '404 Not Found') $((Read-KitTracking).tasks.ContainsKey('g1')) $((Read-KitTracking).tasks.ContainsKey('g2'))|$(Test-KitPid $PID (Get-Date).AddHours(-9)) $(Test-KitPid $PID (Get-KitPidStart $PID)) $(Test-KitPid $PID 'x')" }
Expect 'lib: a deleted task leaves tracking (not on outage); reused pid, bad start: dead' ($gt -eq 'True False False True|False True False')
# waste audit 2026-11-18: QA files at their fixed depth, poll backoff, file-change wake, log rows from the window, agent folder cap
$wst = @'
$null = . $args[0] 6>$null; $qa = Get-KitPath qa-runs -Create
foreach ($n in 1..3) { $rd = Join-Path $qa "r$n"; $cd = "$rd/C$n"; New-Item -ItemType Directory -Force "$cd/archive-1", "$cd/scripts", "$cd/evidence" | Out-Null
  foreach ($f in "$rd/run.json", "$cd/finalize.json", "$cd/archive-1/finalize.json", "$cd/scripts/run.json", "$cd/evidence/finalize.json") { Set-Content $f '{}' } }
(Get-Item "$qa/r1/C1/finalize.json").LastWriteTime = (Get-Date).AddDays(-10)
$mine = { process { if ($_.FullName -match '[\\/]r\d[\\/]') { $_ } } }   # the area's earlier runs share qa-runs
$fin = @(Get-KitQaRunFiles finalize.json | & $mine)
"qafiles:$(@(Get-KitQaRunFiles run.json | & $mine).Count -eq 3 -and $fin.Count -eq 3 -and @(Get-KitQaRunFiles finalize.json -SinceDays 7 | & $mine).Count -eq 2 -and -not @($fin | Where-Object { $_.Directory.Name -notmatch '^C\d$' }).Count)"
$global:slept = @(); function Start-Sleep([int]$Seconds) { $global:slept += $Seconds; if ($global:wakeAt -and $global:slept.Count -eq $global:wakeAt) { [IO.File]::SetLastWriteTimeUtc($global:wf, [datetime]::UtcNow.AddMinutes(1)) } }
$env:KIT_PARAM_POLL_MAXSEC = '100'; $bo = @{}; foreach ($sg in 'a', 'a', 'a', 'a', 'b') { Wait-KitBackoff $bo $sg 30 (Get-Date).AddHours(1) }
$s1 = $global:slept -join ','; $global:slept = @(); Wait-KitBackoff $bo 'b' 30 (Get-Date).AddSeconds(5)
"backoff:$($s1 -eq '30,60,100,100,30' -and $global:slept[0] -le 6)"
$global:wf = Join-Path (Get-KitPath work -Create) 'wake.json'; Set-Content $global:wf '{}'; $global:slept = @(); $global:wakeAt = 4; Wait-KitFileChange $global:wf 15
$quiet = $global:slept.Count; $global:wakeAt = 0; $global:slept = @(); Wait-KitFileChange $global:wf 15; "wake:$($quiet -eq 4 -and $global:slept.Count -eq 15)"
$lf = Join-Path (Get-KitPath work) 'rows.jsonl'; $t0 = Get-Date
$rows = @(foreach ($m in 300, 200, 100, 45, 20, 5) { [ordered]@{ at = $t0.AddMinutes(-$m).ToString('o'); m = $m } | ConvertTo-Json -Compress })
Set-Content $lf (@($rows[0..3]) + 'not json' + @($rows[4..5]))
$got = @(Get-KitLogLines $lf $t0.AddMinutes(-30) | ForEach-Object { try { "$(($_ | ConvertFrom-Json).m)" } catch { 'bad' } })
"loglines:$(($got -join ',') -eq '45,bad,20,5')"
$env:KIT_PARAM_CLEANUP_AGENTDIRMAXMB = '1'; $DryRun = $false; $actions = [Collections.ArrayList]::new(); $now = Get-Date
function Gone($path, $why) { Remove-Item -LiteralPath $path -Recurse -Force; [void]$actions.Add([pscustomobject]@{ why = $why; path = $path }) }
function Old($item, $hours) { ($now - $item.LastWriteTime).TotalHours -gt $hours }
$ab = Join-Path (Get-KitPath agents -Create) 'big'; $af = Join-Path (Get-KitPath agents) 'fresh'; New-Item -ItemType Directory -Force $ab, $af | Out-Null
foreach ($p in "$ab/old1.bin", "$ab/old2.bin", "$ab/new1.bin", "$af/a.bin", "$af/b.bin") { [IO.File]::WriteAllBytes($p, [byte[]]::new(700KB)) }
(Get-Item "$ab/old1.bin").LastWriteTime = $now.AddDays(-4); (Get-Item "$ab/old2.bin").LastWriteTime = $now.AddDays(-3)
Invoke-KitCleanupAgentDirs
"cap:$(-not (Test-Path "$ab/old1.bin") -and -not (Test-Path "$ab/old2.bin") -and (Test-Path "$ab/new1.bin") -and (Test-Path "$af/a.bin") -and (Test-Path "$af/b.bin"))"
"overcap:$(@($actions | Where-Object { $_.why -match '^OVER CAP' -and $_.path -eq $af }).Count -eq 1 -and @($actions | Where-Object { $_.why -match '^OVER CAP' }).Count -eq 1)"
$aObs = @(Read-KitLog params (Get-Date).AddHours(-1) | Where-Object { $_.key -eq 'cleanup.agentDirMaxMB' } | ForEach-Object { [math]::Round([double]$_.v, 1) })
"agentobs:$(($aObs -join ',') -eq '2.1')"   # one sample a run: the largest folder before pruning (big 2.05 MB; fresh 1.37 MB not logged)
'@
Expect-Each (Invoke-PsTest 'waste' $wst @($O)) 'waste audit: #' @('qafiles', 'backoff', 'wake', 'loglines', 'cap', 'overcap', 'agentobs') -Show 8
# waste guards: per-beat API budget (WATCH names the caller), idle holders (any leased kind quiet 3x idle.graceMinutes = WATCH)
$wg = @'
$null = . $args[0] 6>$null; $KitAdapters['git-host']['fakeh'] = @{ '*' = { param($a, $v) 1 } }
function Get-FakePlan([int]$N) { foreach ($i in 1..$N) { $null = Invoke-KitAdapter git-host fakeh 'mr.get' @{} } }
$env:KIT_API_LEDGER = Join-Path (Get-KitPath cache -Create) 'api-test.txt'; Get-FakePlan 160; $f1 = @(Get-KitApiBeatFlag $env:KIT_API_LEDGER)
Get-FakePlan 20; $f2 = @(Get-KitApiBeatFlag $env:KIT_API_LEDGER)
# calls inside a lock wrapper name the function around it, not Invoke-KitLocked
function Get-FakeLockedDirect { Invoke-KitLocked (Join-Path (Get-KitPath cache) 'api-lock.json') { foreach ($i in 1..151) { $null = Invoke-KitAdapter git-host fakeh 'mr.get' @{} } } }
Get-FakeLockedDirect; $f3 = @(Get-KitApiBeatFlag $env:KIT_API_LEDGER)
# K93: url / mr.url format a string (no request): not counted
foreach ($i in 1..160) { $null = Invoke-KitAdapter git-host fakeh 'mr.url' @{}; $null = Invoke-KitAdapter git-host fakeh 'url' @{} }; $f4 = @(Get-KitApiBeatFlag $env:KIT_API_LEDGER); Remove-Item Env:KIT_API_LEDGER; Get-FakePlan 5
"wrap:$($f3.Count -eq 1 -and $f3[0].what -match ':Get-FakeLockedDirect 151$')"
"urls:$(-not $f4.Count)"
"api:$($f1.Count -eq 1 -and $f1[0].level -eq 'WATCH' -and $f1[0].what -match '^API budget: 160 host / tracker adapter verbs this beat \(supervise\.apiCallsPerBeat 150\): \S+:Get-FakePlan 160$' -and -not $f2.Count -and -not (Test-Path (Join-Path (Get-KitPath cache) 'api-test.txt')))"
$lf = Get-KitLogFile leases; $ago = { param($m) (Get-Date).AddMinutes(-$m).ToString('o') }
Set-Content $lf @(foreach ($r in @('gpu', 'g0', 'gone-a', 45), @('local-ai', 'stt', 'fresh-b', 5)) { "{`"at`":`"$(& $ago $r[3])`",`"event`":`"acquire`",`"kind`":`"$($r[0])`",`"name`":`"$($r[1])`",`"agent`":`"$($r[2])`",`"holder`":`"9999999`"}" })
# the first beat that sees no live holder starts the count (an old acquire alone flags nothing); 40 min later only the 45-min lease flags
$now = Get-Date; $ih0 = @(Get-KitSuperviseGuardResources | Where-Object { "$($_.what)" -match 'no live holder for' })
$idf = Join-Path (Get-KitPath cache) 'idle-holders.json'; $idc = Get-Content $idf -Raw | ConvertFrom-Json -AsHashtable; foreach ($ik in @($idc.Keys)) { $idc[$ik] = (& $ago 40) }; $idc | ConvertTo-Json | Set-Content $idf
$ih = @(Get-KitSuperviseGuardResources | Where-Object { "$($_.what)" -match 'no live holder for' })
"idle:$(-not $ih0.Count -and $ih.Count -eq 1 -and $ih[0].level -eq 'WATCH' -and $ih[0].what -match '^gpu .*held by gone-a: no live holder for 40 min$')"
'@
Expect-Each (Invoke-PsTest 'wguard' $wg @($O)) 'waste guards: #' @('api', 'wrap', 'urls', 'idle') -Show 8
# sweep cost: 500 QA runs (490 older than 7 days) + 3000-row signals and outcomes logs; one beat stays at the measured cost
# (2026-11-18: every run.json + parent read: 6500 reads, 1000+ calls)
$wc = @'
param($O, $Fill)
$null = . $O 6>$null 2>$null
if ($Fill) { $ErrorActionPreference = 'Stop'; $qa = Get-KitPath qa-runs -Create; $old = (Get-Date).AddDays(-10)
  foreach ($n in 1..500) { $rd = Join-Path $qa "r$n"; New-Item -ItemType Directory -Force "$rd/C1" | Out-Null; Set-Content "$rd/run.json" "{`"tracker`":{`"parent`":`"P$n`"},`"items`":[]}"; Set-Content "$rd/C1/finalize.json" '{}'
    if ($n -gt 10) { foreach ($p in "$rd/run.json", "$rd/C1/finalize.json", "$rd/C1", $rd) { (Get-Item $p).LastWriteTime = $old } } }
  foreach ($lg in 'signals', 'outcomes') { $t0 = (Get-Date).AddDays(-2); Set-Content (Get-KitPath $lg -Create) @(foreach ($i in 1..3000) { "{`"at`":`"$($t0.AddMinutes($i).ToString('o'))`",`"skill`":`"crafty`",`"kind`":`"idea`",`"text`":`"row $i`",`"task`":`"t$i`",`"stage`":`"x`"}" }) }
  return }
$io = { if ($IsWindows) { [long](Get-CimInstance Win32_Process -Filter "ProcessId=$PID").ReadOperationCount } else { 0 } }
$env:KIT_PARAM_SUPERVISE_APICALLSPERBEAT = '0'; $r0 = & $io; $sj = & $O supervise -Json 2>$null | Out-String | ConvertFrom-Json; $r1 = & $io
$api = @($sj.flags | Where-Object { $_.what -match '^API budget: (\d+) ' } | ForEach-Object { [int]$Matches[1] })[0]
"cost:$($r1 - $r0) reads, $([int]$api) api"
'@
$wcf = Join-Path (Kd) 'wcost.ps1'; Set-Content $wcf $wc; $null = & $pwshExe -NoProfile -File $wcf $O 1; $wco = "$(& $pwshExe -NoProfile -File $wcf $O '' | Select-Object -Last 1)"
$wcr = if ($wco -match '^cost:(\d+) reads, (\d+) api$') { [int]$Matches[1], [int]$Matches[2] } else { 99999, 99999 }
Expect "waste guards: one supervise beat over 500 QA runs + 3000-row logs <= 2000 file reads (measured 950) and <= 120 API calls (measured 56) ($wco)" ($wcr[0] -le 2000 -and $wcr[1] -le 120)
# write-if-changed: supervise, learn -Stats and kitbag.py release run twice on the same input: no file is rewritten with the same bytes
# (by design: usage.result.json and live-steps.json -Volatile move their time, a background job's .out / .err are its new run, the API ledger its late calls)
$wsnap = { @(Get-ChildItem -LiteralPath $k -Recurse -File -Force -ErrorAction SilentlyContinue | Where-Object { $_.FullName -match '[\\/](\.runtime|\.state)[\\/]' -and $_.FullName -notmatch '[\\/]background[\\/]|usage\.result\.json$|live-steps\.json$|supervise-api\.txt$' } |
  ForEach-Object { [pscustomobject]@{ f = $_.FullName.Substring($k.Length); t = $_.LastWriteTimeUtc.Ticks; h = (Get-FileHash -LiteralPath $_.FullName -Algorithm MD5).Hash } }) }
# a run's background children (budget -Usage) end first: under load one finished after the snapshot and touched a 5 min old
# usage.cold.json (Write-KitAtomic's freshness touch), flaky; wait for that condition, up to 180 s
$wbg = { $wEnd = (Get-Date).AddSeconds(180); foreach ($bj in @(Get-ChildItem (TkPath $k background) -Filter '*.json' -ErrorAction SilentlyContinue)) { $bjr = try { Get-Content $bj.FullName -Raw | ConvertFrom-Json } catch { $null }
    while ($bjr.pid -and (Get-Date) -lt $wEnd -and ($bjp = Get-Process -Id $bjr.pid -ErrorAction SilentlyContinue) -and $bjp.StartTime -le $bj.LastWriteTime.AddSeconds(30)) { Start-Sleep -Milliseconds 200 } } }   # a reused pid started later: not that job
$wsame = foreach ($wrun in { $null = & $pwshExe -NoProfile -File $O supervise -Json 2>$null }, { $null = & $pwshExe -NoProfile -File $O learn -Stats 2>$null }, { $null = & $py -X utf8 (Join-Path $k 'skills/bossy/kitbag.py') release 2>$null }) {
  & $wbg; & $wrun; & $wbg; Start-Sleep -Milliseconds 1100; $wa = @{}; foreach ($x in & $wsnap) { $wa[$x.f] = $x }; & $wrun; & $wbg
  foreach ($y in & $wsnap) { $x = $wa[$y.f]; if ($x -and $x.t -ne $y.t -and $x.h -eq $y.h) { $y.f } } }
Expect "waste guards: a second supervise / learn -Stats / release on the same input rewrites no file with the same bytes ($($wsame -join ', '))" (-not @($wsame).Count)
# QA parents index (owner decision 2026-11-18): a [Bug] under the parent of a 20-day-old run (no run.json in the 7-day scan) still
# raises its ACT; a second beat within 6 h views it no more (cached); finalize writes the index
$qpt = @'
$env:KIT_TRACKER_TYPE = 'none'; $null = . $args[0] 6>$null; $cd = $KitCmd.dev
$ask = (pwsh -NoProfile -File $cd tracker create -Key qa-fx-qp-1 -List L1 -Name 'Ask old' -Description 'a' -NewTask fixture | ConvertFrom-Json).id
$null = pwsh -NoProfile -File $cd tracker create -Key qa-fx-qp-2 -List L1 -Parent $ask -Name '[Bug] Old ask button broken' -Description 'b' -NewTask fixture
Add-KitQaParent $ask (Get-Date).AddDays(-20); Add-KitQaParent 'gone-40d' (Get-Date).AddDays(-40)
$act = { @((pwsh -NoProfile -File $args[0] supervise -Json 2>$null | Out-String | ConvertFrom-Json).flags | Where-Object { $_.level -eq 'ACT' -and $_.what -match 'new QA bug task' }).Count }
$a1 = & $act $args[0]; $seen1 = (Get-Content (Join-Path (Get-KitPath cache) 'qa-parents.json') -Raw | ConvertFrom-Json -AsHashtable)
$a2 = & $act $args[0]
"old:$($a1 -eq 1 -and $seen1[$ask].seen -and -not $seen1.ContainsKey('gone-40d'))"
"cached:$($a2 -eq 0)"
'@
Expect-Each (Invoke-PsTest 'qaparents' $qpt @($O)) 'QA parents index: #' @('old', 'cached') -Show 8
# builds per agent (owner 2026-11-18 "why were so many builds needed?"): today's count, build-min, failed per owner in a table
# card, QA seat leases aside; over gate.buildsPerHour in the last hour -> one WATCH BUILDS per owner
# a fixed clock (today 12:00): run 00:00-00:31 the 30 min of builds crossed midnight and "today" lost some (flaky)
$bpo = & { . $O; $n = (Get-Date).Date.AddHours(12); $dd = Join-Path (Get-KitPath audit -Create) $n.ToString('yyyy-MM-dd'); New-Item -ItemType Directory -Force $dd | Out-Null
  $bl = @(1..10 | ForEach-Object { @{ at = $n.AddMinutes(-3 * $_).ToString('o'); event = 'end'; kind = 'maven-test'; owner = 'w1'; project = 'svc-x/api'; sec = 120; waitSec = 0; code = [int]($_ -le 2) } }) +
    @(@{ at = $n.AddMinutes(-4).ToString('o'); event = 'end'; kind = 'maven'; owner = 'w2'; project = 'svc-x/api'; sec = 60; waitSec = 0; code = 0 }) +
    @(1..12 | ForEach-Object { @{ at = $n.AddMinutes(-2 * $_).ToString('o'); event = 'end'; kind = 'other'; owner = 'test:T1'; project = 'kit/work/qa-seats'; sec = 0; waitSec = 0; code = 0 } })
  $bl | ForEach-Object { $_ | ConvertTo-Json -Compress } | Set-Content (Join-Path $dd 'builds.jsonl')
  $g = Get-KitGateStats $n @(); $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); mem = @{ TotalGB = 16; AvailGB = 8 }; stats = [pscustomobject]@{ gate = $g; keepFree = 2 } })
  $now = $n; $script:mem = @{ AvailGB = 8; TotalGB = 16 }; $state = @{}; $fl = @(Get-KitSuperviseGuardResources | Where-Object { $_.kind -eq 'BUILDS' -and "$($_.what)" -match 'gated builds' })
  $null = Get-KitSuperviseGuardResources   # a second sweep in the same hour: no second sample
  "$(@($g.owners | ForEach-Object { "$($_.name)=$($_.n)/$($_.min)/$($_.failed)" }) -join ',')|$($h -match ">w1</span></span></span><span[^>]+>(<i[^>]*>[^<]*</i>)+</span><span class='gc' data-mv=b>10</span><span class='gc' data-mv=b>20</span><span class=gc data-mv=b><span class='chip s-stuck'>2<")|$($fl.Count)|$($fl[0].who)|$(@(Read-KitLog params (Get-Date).AddHours(-1) | Where-Object { $_.key -eq 'gate.buildsPerHour' } | ForEach-Object { [int]$_.v } | Sort-Object) -join ',')|$($g.today)|$(@($g.rows.name) -join ',')" }
Expect "kind row: owner, today / min / failed; no QA seats (builds today 11, no 'other' row for the 12 seat leases); over gate.buildsPerHour (8) -> one WATCH; every builder's finished hour observed once, under the cap too ($bpo)" ($bpo -eq 'w1=10/20/2,w2=1/1/0|True|1|w1|1,10|11|maven test,maven build')
# flags table (D4/D7, owner 2026-11-19): ACT first, a repeat (same level, kind, problem) one row with its count and both owners; auto-fixes and notes one folded row
$ftb = & { . $O; $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = '2026-01-02T10:00:00'; flags = @(@{ level = 'WATCH'; kind = 'SHELL'; who = 'a1'; problem = 'pid 4 quiet 30 min'; action = 'end it' }, @{ level = 'WATCH'; kind = 'SHELL'; who = 'a2'; problem = 'pid 9 quiet 31 min' }, @{ level = 'ACT'; what = 'DISK D: low' }, @{ level = 'INFO'; what = 'auto-fixed: killed shell 7' }) })
  "$($h.IndexOf("<tr class='f fr ACT'>") -lt $h.IndexOf("<tr class='f fr WATCH'>")) $(([regex]::Matches($h, "<tr class='f fr WATCH'>")).Count) $($h -match "title='seen 2 times this sweep'>x2</span></td><td>SHELL</td><td>a1, a2</td>") $($h -match 'data-tg=fx-rows aria-expanded=false>1 auto-fixed this sweep</button></td></tr></tbody><tbody id=fx-rows hidden>')" }
Expect "flags table: ACT first, a repeat one row x2 with both owners, auto-fixes folded ($ftb)" ($ftb -eq 'True 1 True True')
$tsH = Join-Path $k '.state/kit-tests/history.jsonl'; $null = New-Item -ItemType Directory -Force (Split-Path $tsH); $tsN = (Get-Date).ToUniversalTime()
@(@(10, 20, 30 | ForEach-Object { @{ at = $tsN.AddHours(-$_).ToString('o'); tr = "p$_"; k = 'pick'; a = 'p'; s = $_; x = 0 } }) + @{ at = $tsN.AddHours(-3).ToString('o'); tr = 't1'; k = 'pick'; a = 'f'; s = 5; x = 0 } + @{ at = $tsN.AddHours(-2).ToString('o'); tr = 't1'; k = 'pick'; a = 'f'; s = 7; x = 1 } | ForEach-Object { $_ | ConvertTo-Json -Compress }) | Set-Content $tsH
$tsJ = python -X utf8 (Join-Path $k 'skills/bossy/kitbag.py') tests stats --json 2>&1 | Out-String | ConvertFrom-Json
$tsHtml = & { . $O; Format-KitSuperviseHtml ([pscustomobject]@{ at = $tsN.ToString('o'); mem = @{ TotalGB = 16; AvailGB = 8 }; stats = [pscustomobject]@{ tests = $tsJ } }) }
# Kit tests in Kit health (owner 2026-12-03: no Kit tests section; short day rows, the class table in each cell's tooltip)
$tsD = $tsN.AddHours(-2).ToLocalTime().ToString('yyyy-MM-dd'); $tsB = $tsJ.byDay.$tsD
Expect "kitbag tests stats: young 1 (20 s), flaky 1 (6 s), f on the fix list; the flip's day: flaky 1, failed 1 (an area without a failing check), area minutes and slowest areas ($($tsJ.areas.young.n)/$($tsJ.areas.young.s) $($tsJ.areas.flaky.n)/$($tsJ.areas.flaky.s) $($tsB | ConvertTo-Json -Compress -Depth 5))" ($tsJ.areas.young.n -eq 1 -and $tsJ.areas.young.s -eq 20 -and $tsJ.areas.flaky.n -eq 1 -and $tsJ.areas.flaky.s -eq 6 -and
  $tsB.flaky -eq 1 -and $tsB.failed -eq 1 -and @($tsJ.fix | Where-Object { $_.kind -eq 'flaky' -and $_.area -eq 'f' -and $_.fails -eq 1 -and $_.runs -eq 2 }).Count -eq 1 -and $tsB.cls.areas.flaky.n -eq 1 -and @($tsB.slow).Count -ge 1 -and $tsJ.week.flaky -eq 1 -and $tsJ.week.runs -ge 2)
$tsHk = "$($tsHtml -notmatch 'Kit tests</h3>|sec-kit-tests') $(@('min', 'runs', 'failed', 'flaky' | Where-Object { $tsHtml -match "kit-tests-$_-day" }).Count) $($tsHtml -match "(?is)kit tests flaky: \d+ runs [^']*avg [\d.]+ min per run[^']*slowest: [^']*flaky 1 areas 6 s")"
Expect "dashboard: no Kit tests section; Kit health rows kit tests min / runs / failed / flaky, a cell's tooltip: runs, avg min per run, slowest areas, the class table ($tsHk)" ($tsHk -eq 'True 4 True')
$ts7 = python -X utf8 -c "import sys, datetime as d; sys.path.insert(0, r'$k/skills/bossy'); import kitbag; t = kitbag.plugin('tests'); n = d.datetime.now(d.timezone.utc); r = lambda h, x: {'at': (n - d.timedelta(hours=h)).isoformat(), 'tr': 'o', 'k': 'pick', 'a': 'f', 's': 1, 'x': x}; print(t.stats(r'$k', [r(193, 0), r(192, 1)], n)['flaky7']['areas'], t.stats(r'$k', [r(145, 0), r(144, 1)], n)['flaky7']['areas'])" 2>&1
Expect "kitbag tests stats: a flip 8 d ago is out of flaky7, 6 d ago in ($ts7)" ("$ts7" -eq "[] ['f']")
$tsW = python -X utf8 -c "import sys, datetime as d; sys.path.insert(0, r'$k/skills/bossy'); import kitbag; t = kitbag.plugin('tests'); n = d.datetime.now(d.timezone.utc); r = lambda h, x: {'at': (n - d.timedelta(hours=h)).isoformat(), 'tr': 'o', 'k': 'pick', 'a': 'f', 's': 1, 'x': x}; print(t.stats(r'$k', [r(240, 1), r(1, 0)], n)['week']['flaky'], t.stats(r'$k', [r(30, 1), r(1, 0)], n)['week']['flaky'])" 2>&1
$tsT = & { . $O; try { $p = Format-KitSuperviseHtml ([pscustomobject]@{ at = $tsN.ToString('o'); mem = @{ TotalGB = 16; AvailGB = 8 } }) -Parts -Only tuning; [bool]$p.secs.Contains('tuning') } catch { "error: $($_.Exception.Message)" } }
Expect "Kit health flaky: a flip on a result older than 7 d is no flaky day, one inside is ($tsW); -Only tuning renders without the other blocks ($tsT)" ("$tsW" -eq '0 1' -and "$tsT" -eq 'True')
# 2026-12-03 tests audit "Failing now" listed one check 9 times: a name's run values (trailing or cut-off group) are no part of its id; old ids merge
$tsS = python -X utf8 -c "import sys, datetime as d; sys.path.insert(0, r'$k/skills/bossy'); import kitbag; t = kitbag.plugin('tests'); n = d.datetime.now(d.timezone.utc); r = lambda h, i, nm, x=1: {'at': (n - d.timedelta(hours=h)).isoformat(), 'tr': 'o' + str(x), 'k': 'pick', 'a': 'f', 's': 1, 'x': x, 'c': i + ':10' + '!' * x, 'n': {i: nm}}; g = 'gaps -> hours (3 h ok) (|x='; f = t.stats(r'$k', [r(3, 'aa', g + '1/ok,y'), r(2, 'bb', g + '2/ok,y')], n)['fix']; p = t.stats(r'$k', [r(3, 'aa', g + '1/ok,y'), r(1, 'cc', g + '3', 0)], n)['fix']; print(t.stem('a (b) (c (d))'), '|', t.stem('a (b) (cut'), '|', t.check_id('f', 'x (1)') == t.check_id('f', 'x (2)'), '|', [(x['check'], x['fails'], x['runs']) for x in f if x['area'] == 'f' and x['check']], '|', [x for x in p if x['check']])" 2>&1
Expect "kitbag tests: a check's id and name drop its run values; two old ids of one name are one Failing now line; a later pass of the same name clears it ($tsS)" ("$tsS" -eq "a (b) | a (b) | True | [('gaps -> hours (3 h ok)', 2, 2)] | []")
# row cache (owner 2026-12-03, rule-minimal-disk): kept blocks are not rendered again, new ones appended, unused ones go once they are as many as the used
$rcO = & { . $O; $c = Open-KitDashRowCache; $null = Add-KitDashRow $c 'a' 'A'; $null = Add-KitDashRow $c 'b' 'B'; Save-KitDashRowCache $c -Full; $f = $c.f; $n1 = @(Get-Content $f).Count
  $c = Open-KitDashRowCache; $hit = Get-KitDashRow $c 'a'; $null = Add-KitDashRow $c 'c' 'C'; Save-KitDashRowCache $c; $n2 = @(Get-Content $f).Count
  $c = Open-KitDashRowCache; $null = Get-KitDashRow $c 'a'; Save-KitDashRowCache $c -Full; $c2 = Open-KitDashRowCache; "$n1 $hit $n2 $(@(Get-Content $f).Count) $($null -eq (Get-KitDashRow $c2 'b')) $(Get-KitDashRow $c2 'a')" }
Expect "row cache: 2 lines, a hit, 3 lines appended (no -Full: nothing dropped), then 1 used of 3: rewritten to it ($rcO)" ($rcO -eq '2 A 3 1 True A')
# tests.policy metrics (docs/reference/test-policy.md): coverage %, uncovered changed lines, removal proposals, time saved; no map: says so
$tsJ | Add-Member -Force coverage ([pscustomobject]@{ at = '2026-12-03T01:00:00Z'; pct = 61.5; known = 2600; tests = 2849; redundant = 12; dead = 3; idle = 0; gap = [pscustomobject]@{ gap = 7; lines = 40; pct = 82.5 } })
$tsCv = & { . $O; Format-KitSuperviseHtml ([pscustomobject]@{ at = $tsN.ToString('o'); mem = @{ TotalGB = 16; AvailGB = 8 }; stats = [pscustomobject]@{ tests = $tsJ } }) }
Expect "Kit health kit tests min tooltip: the coverage line: 61.5 % of 2600 functions, 7 of 40 uncovered changed lines, 12 redundant / 3 dead proposals, time saved; without a map: 'no map yet'" ($tsCv -match '61\.5 % of 2600 functions run by 2849 checks' -and $tsCv -match 'uncovered changed lines 7 of 40 \(82\.5 % covered\)' -and $tsCv -match '12 redundant, 3 dead code, 0 long-stable' -and $tsCv -match 'time saved' -and $tsHtml -match 'coverage: no map yet')
# repos tile (2026-12-03: 6-day-old sync files counted dirty / diverged): a sync older than 3 x sync.everyMinutes names none, its row says its age
$rdy = & { . $O; $at = [datetime]'2026-01-08T10:00:00'; $e = { param($x) "$x" }; $rp = [pscustomobject]@{ repos = @([pscustomobject]@{ repo = 'a'; branches = 3; worktrees = 2; kept = 1 }, [pscustomobject]@{ repo = 'b'; branches = 2; worktrees = 1; kept = 0 }) }
  $sy = @([pscustomobject]@{ repo = 'a'; at = $at.AddMinutes(-30).ToString('o'); dirty = @('w1'); diverged = @('x') }, [pscustomobject]@{ repo = 'b'; at = $at.AddDays(-6).ToString('o'); dirty = @('w2'); diverged = @('y') })
  $rw = @(Get-KitRepoDayRows $rp $sy @() @($at.ToString('yyyy-MM-dd'))); "$($rw[0].ex)|$(@($rw | Where-Object { $_.n -eq 'b' })[0].subh)" }
Expect "repos tile: a stale sync names no dirty / diverged worktree, its row says when it ran ($rdy)" ($rdy -eq '5 branches · 3 worktrees · 1 kept · 1 dirty · 1 diverged|kept 0 · last sync 01-02 10:00')
# D1 (owner 2026-11-19): kit-owned = the kit's trees summed, other processes = the machine minus them: both rows have CPU samples and now values; a row with no sample folds
$kow = & { . $O; $n = [datetime]'2026-01-02T10:00:00'; $cs = [pscustomobject]@{ samples = @([pscustomobject]@{ at = $n.AddMinutes(-20).ToString('o'); s = 600; all = 50; g = @{ 'e · api' = 10; 'phone P' = 5 }; m = @{ 'e · api' = 2; 'phone P' = 1 }; top = @() }); svc = @('e · web') }
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); mem = @{ TotalGB = 16; AvailGB = 8 }; stats = [pscustomobject]@{ cpu = $cs } })
  "$($h -match "kit-owned &#183; CPU avg 15% &#183; peak 15% &#183; RAM 3 GB'>") $($h -match "other processes &#183; CPU avg 35%") $($h -match "<span class='gc' data-mv=c title='kit-owned: now CPU 15 %'>15</span>") $($h -match "idle rows · no data in 24 h</button><div class=gki><div class='gk'><span class=gn title='e &#183; web")" }
Expect "resources: kit-owned and other processes rows carry samples, a sample-less row folds ($kow)" ($kow -eq 'True True True True')
# 2026-12-02 (avg 53.2% shown, 60.9% true): a sample counts by its seconds and fills every clock hour it spans; other = the living
# non-kit processes (o), what no living process explains is its own row (u), never "other"
$kwt = & { . $O; $n = [datetime]'2026-01-02T10:00:00'; $sm = { param($m, $s, $all, $o, $u) [pscustomobject]@{ at = $n.AddMinutes(-$m).ToString('o'); s = $s; all = $all; g = @{ 'agent sessions' = 12 }; m = @{}; top = @(); o = $o; u = $u } }
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); mem = @{ TotalGB = 16; AvailGB = 8 }; stats = [pscustomobject]@{ cpu = [pscustomobject]@{ samples = @((& $sm 5 3600 100 3 10), (& $sm 0.01 300 0 0 0)); svc = @() } } })
  "$($h -match "title='whole machine: avg CPU 92\.3 %'") $($h -match 'whole machine &#183; CPU avg 100% &#183; peak 100%' -and $h -match 'whole machine &#183; CPU avg 91\.7% &#183; peak 100%') $($h -match "title='other processes: peak CPU 3 %'") $($h -match "title='exited between sweeps &#183; kernel &#183; protected: peak CPU 10 %'") $($h -match "title='kit-owned: peak CPU 12 %'")" }
Expect "resources: CPU avg weighted by sample seconds (100% x 3600 s + 0% x 300 s = 92.3), a 1 h sample fills both hours it spans, other = living non-kit, unexplained its own row ($kwt)" ($kwt -eq 'True True True True True')
# board leave (owner 2026-11-19): the leaving agent's background shells die (its transcript), another agent's and a foreground one stay
$lsh = & { . $O; $tx = Join-Path (Kd) 'agent-k1.jsonl'; $ps = @([pscustomobject]@{ Id = 50; ParentId = 1; Name = 'claude.exe' }) + @(60, 61, 62 | ForEach-Object { [pscustomobject]@{ Id = $_; ParentId = 50; Name = 'bash.exe'; CommandLine = "bash -c 'sleep $_'" } })
  $fd = @{ '60' = [pscustomobject]@{ file = $tx; bg = $true }; '61' = [pscustomobject]@{ file = (Join-Path (Kd) 'agent-x.jsonl'); bg = $true }; '62' = [pscustomobject]@{ file = $tx; bg = $false } }
  $killed = [Collections.Generic.List[int]]::new(); $said = @(Stop-KitLeftShells ([pscustomobject]@{ agent = 'k1'; transcript = $tx }) $ps $fd { param($id) $killed.Add($id) })
  "$($killed -join ',')|$($said -match '^killed shell 60 of k1: ' -as [bool])" }
Expect "board leave: its background shells killed, not another agent's or a foreground one ($lsh)" ($lsh -eq '60|True')
# K104: a Monitor call (no run_in_background) is a background shell: board leave kills it
$mnv = & { . $O; $env:KIT_TRANSCRIPTS = Join-Path (Kd) 'txm'; $mt = Get-Date; $tx = Join-Path $env:KIT_TRANSCRIPTS 's/agent-m.jsonl'; $null = New-Item -ItemType Directory -Force (Split-Path $tx); $mc = 'tail -f D:/x/k104.out'
  @{ timestamp = $mt.ToUniversalTime().ToString('o'); message = @{ content = @(@{ type = 'tool_use'; id = 't1'; name = 'Monitor'; input = @{ command = $mc } }) } } | ConvertTo-Json -Depth 9 -Compress | Set-Content $tx
  $said = @(Stop-KitLeftShells ([pscustomobject]@{ agent = 'm'; transcript = $tx }) @([pscustomobject]@{ Id = 5; ParentId = 1; Name = 'claude.exe' }, [pscustomobject]@{ Id = 7; ParentId = 5; Name = 'bash.exe'; CommandLine = "bash -c $mc"; Created = $mt }) $null { }); Remove-Item Env:KIT_TRANSCRIPTS; "$said" }
Expect "board leave: a finished agent's Monitor is killed, named a monitor ($mnv)" ($mnv -match '^killed monitor 7 of m: ')
# coordinator 2026-11-19: 4 MR lists took 15 s of a 40 s sweep: at most 2 due repos a beat, oldest first; a missing dep source: WATCH
Copy-Item (Join-Path $src 'skills/bossy/adapters/localenv-supervise.ps1') (Join-Path $k 'skills/bossy/adapters')
$ul = Invoke-PsTest ulist @'
. $args[0]; $n = Get-Date; $script:hostCalls = @(); function Invoke-HostVerb($v, $p) { $script:hostCalls += $p.repo; @() }; function Get-HostProject($r, [switch]$Raw) { $r }
$KitConf.TrackerRepos = @('a', 'b', 'c', 'd'); $s = @{ hostUser = @{ at = "$n"; v = 'u' }; untrackedMrs = @{ user = 'u'; repos = @{ c = @{ at = $n.AddHours(-2).ToString('o'); mrs = @() }; d = @{ at = "$n"; mrs = @() } } } }
$null = Get-KitUntrackedMrFlag $s $n; "ul:$($script:hostCalls -join ',')|$(@($s.untrackedMrs.repos.Keys | Sort-Object) -join ',')"
$script:noDir = $args[0] -replace 'bossy.ps1$', 'no-such-dir'; function Get-KitValue($key, $def) { if ($key -eq 'repos') { @([pscustomobject]@{ name = 'web'; linkFrom = $script:noDir; linkFromByTarget = [pscustomobject]@{ main = @($PSScriptRoot, $env:TEMP) } }) } else { $def } }
"ds:$(@(Get-KitDepSourceFlags).what -join '|')"
$dr = Join-Path (Split-Path $args[0]) 'depstores'; foreach ($dn in '_deps-a-main', '_deps-b-main', '_deps-c-main/node_modules', 'co/.git') { $null = New-Item -ItemType Directory -Force "$dr/$dn" }
$dl = Join-Path $dr (Join-Path co node_modules); New-DirLink $dl (Join-Path $dr (Join-Path _deps-c-main node_modules)); $dl | Set-Content "$dr/co/.git/claude-links"; $KitConf.WorktreeRoots = @()
function Get-KitValue($key, $def) { if ($key -eq 'repos') { @([pscustomobject]@{ name = 'web'; checkout = "$dr/co"; linkFromByTarget = [pscustomobject]@{ main = @("$dr/_deps-a-main") } }) } else { $def } }
$dw = @(Get-KitDepSourceFlags).what; $da = @(Get-KitDepStores -Links | Where-Object { $_.path -like '*_deps-a-main' })[0]
"dst:$($dw.Count -eq 2 -and @($dw -match '^DEP STORE UNNAMED: \S+_deps-b-main: no repos\[\]\.linkFrom / linkFromByTarget names it; 0 worktree link\(s\) into it: a true orphan$').Count -eq 1 -and @($dw -match '_deps-c-main: .+; 1 worktree link\(s\) into it \(\S+co/node_modules\): in use$').Count -eq 1 -and (Format-KitDepStore $da) -match 'named by repos\[web\]\.linkFromByTarget\.main; 0 worktree link\(s\) into it: in use$')"
Remove-DirLink $dl
'@ @($O)
Expect "supervise: untracked MRs list at most 2 due repos a beat, never-listed first, a fresh one kept ($ul)" (@($ul | Where-Object { "$_" -match '^ul:(a,b|b,a)\|a,b,c,d$' }).Count -eq 1)
Expect "supervise: a missing linkFrom dep source is one WATCH, existing linkFromByTarget ones none ($ul)" (@($ul | Where-Object { "$_" -match '^ds:DEP SOURCE MISSING: web \S+no-such-dir \(kit\.local\.json' }).Count -eq 1)
Expect "supervise: a _deps-* store no config names is one WATCH with who links into it (no link: a true orphan; a worktree link: in use), a named one none ($ul)" ($ul -contains 'dst:True')
Remove-TestKit $k
# ---- moved from supervise.tests (2026-12-01: resources are not on each change)
# ---- resources (adapters/supervise-resources.ps1)
$k = New-TestKit sres
$O = Join-Path $k 'skills/bossy/bossy.ps1'
# a gone session's QA seat + claims freed in ONE line; board show lists seats and env leases
$dp = Start-Process pwsh -ArgumentList '-NoProfile', '-Command', 'exit' -PassThru @TkHide; $dp.WaitForExit()
$qs = TkPath $k qa-seats -Create; foreach ($x in 'seats/s1', 'claims/r1__A1', 'claims/r1__A2') { Set-JsonFile (Join-Path $qs "$x.json") @{ agent = 'test:Q9'; holderPid = $dp.Id } }
$za = "$k/skills/bossy/adapters/z.ps1"; 'function Get-KitSuperviseGuardZ { @{ info = ''zi'' }; @{ level = ''WATCH''; what = ''w '' * 50 } }' > $za
$sb = Px $O supervise -AutoFix -Brief -Takeover -Session me 2>&1 | Out-String; Remove-Item $za
$sr = Get-Content (TkPath $k supervise-report) -Raw
Expect '-AutoFix: a gone session''s QA seat + claims freed in one line' (@([regex]::Matches($sr, 'QA seat/claim')).Count -eq 1 -and $sr -match "freed 3 QA seat/claim file\(s\) of gone session process $($dp.Id)" -and -not @(Get-ChildItem $qs -Recurse -Filter *.json).Count -and $sr -match 'gate: \d+ running')
$hx = & { . $O; Read-KitDashPage ([IO.Path]::ChangeExtension((TkPath $k supervise-report), '.html')) }
$hxp = (Get-Content ([IO.Path]::ChangeExtension((TkPath $k supervise-report), '.html')) -Raw)
$bp = "$($sb -match 'report: file:///\S+supervise-report\.html \(updated \d\d:\d\d\) · detail: \S+\.json') $($sb -match '(?m)^WATCH · w w w') $($sb -notmatch '\| Level \||\| Resource \||zi') $($hxp -match '(?s)http-equiv=refresh content=60>.*prefers-color-scheme:dark') $($hx -match 'colspan=5>zi<')"
Expect "-Brief html: link, WATCH line, counts, no tables / INFO; the page: refresh 60, theme, INFO zi ($bp)" ($sb -match 'report: file:///\S+supervise-report\.html \(updated \d\d:\d\d\) · detail: \S+\.json' -and $sb -match '(?m)^WATCH · w w w' -and
  $sb -match '\d+ agent\(s\) active · \d+ ACT · \d+ WATCH' -and $sb -notmatch '\| Level \||\| Resource \||zi' -and (Get-Content ([IO.Path]::ChangeExtension((TkPath $k supervise-report), '.html')) -Raw) -match '(?s)http-equiv=refresh content=60>.*prefers-color-scheme:dark' -and $hx -match "colspan=5>zi<")
$wc = ($sr -split '## Agents \(whole cells\)')[1]; Expect '-Brief: tables, stderr NEXT + HEARTBEAT_PROMPT; report: all, INFO' ($wc -match '## All flags' -and $wc -notmatch '\(full: report\)' -and $wc -match '\| INFO \| zi' -and $sb -match 'NEXT=\d+' -and $sb -match 'HEARTBEAT_PROMPT=Run &' -and $sb -cnotmatch 'whole:|report\)|NEXT \d')
# -Collect (owner 2026-12-03): the server's gather runs the collectors and the page, never an action; memory pressure: skipped
Set-JsonFile (Join-Path $qs 'seats/s2.json') @{ agent = 'test:Q8'; holderPid = $dp.Id }; $sf9 = TkPath $k supervise-state; $ca0 = "$((Get-Content $sf9 -Raw | ConvertFrom-Json).coordAt)"
$env:KIT_PARAM_DASHBOARD_COLLECTSECONDS = '0'; $cb = Px $O supervise -Collect -Brief 2>&1 | Out-String; $env:KIT_COLLECT_PRESSURE = '1'; $cp = Px $O supervise -Collect -Sections runs 2>&1 | Out-String; Remove-Item Env:KIT_PARAM_DASHBOARD_COLLECTSECONDS, Env:KIT_COLLECT_PRESSURE
Expect "-Collect: no action (a gone session's QA seat stays, no auto-fix, the coordinator's coordAt unchanged), the page written; memory pressure: skipped ($cb | $cp)" ((Test-Path (Join-Path $qs 'seats/s2.json')) -and $cb -notmatch 'auto-fixed|freed' -and "$((Get-Content $sf9 -Raw | ConvertFrom-Json).coordAt)" -eq $ca0 -and $cb -match 'report: ' -and $cp -match 'SKIP: memory pressure')
Remove-Item (Join-Path $qs 'seats/s2.json')
# revy 2026-12-03: the server's gather never holds the coordinator's lock; a collector lock row never makes a coordinator step aside
$lk9 = Join-Path (TkPath $k cache) 'supervise.lock'; $ls9 = "$((Get-Content $lk9 -Raw | ConvertFrom-Json).session)"
@{ session = 'collector'; at = (Get-Date).ToString('o'); pid = $PID; holderPid = $PID } | ConvertTo-Json | Set-Content $lk9; $cs9 = Px $O supervise -Brief -Session me2 2>&1 | Out-String
Expect "-Collect leaves the supervise lock to the coordinator ($ls9); a 'collector' lock row never makes a coordinator step aside" ($ls9 -eq 'me' -and $cs9 -notmatch 'steps aside' -and $cs9 -match 'report: ')
# owner 2026-12-01: wasted round trips per agent (guard denies; one <= 5 min after the last = denied again), in the WATCH line and the digest
$wasteOut = & { . $O; Format-KitWastedTrips @(@{ agent = 'devy-a'; at = '2026-12-01T10:00:00' }, @{ agent = 'devy-a'; at = '2026-12-01T10:02:00' }, @{ agent = 'devy-a'; at = '2026-12-01T10:30:00' }, @{ agent = 'checky-b'; at = '2026-12-01T10:01:00' }) @() }
Expect "wasted round trips: per agent, most first, retries denied again ($wasteOut)" ($wasteOut -eq 'devy-a 3 (1 denied again), checky-b 1')
# owner 2026-12-01: process starts per hour (a git.exe start writes the registry): another process's start counts, the sweep's own child not
if ($IsWindows) { $mk = Join-Path $k "kitmark$PID.exe"; Copy-Item (Get-Command ping.exe).Source $mk   # a unique name: no other process adds to its count
  $procOut = & { . $O; Start-KitSupervisePrefetchProcStarts -Names "kitmark$PID"; $t0 = [Diagnostics.Stopwatch]::StartNew(); while ($script:KitProcStarts.box.sec -le 0 -and $t0.Elapsed.TotalSeconds -lt 20) { Start-Sleep -Milliseconds 50 }
    $null = & $mk -n 2 127.0.0.1
    $su = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }; $null = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = "`"$mk`" -n 3 127.0.0.1"; ProcessStartupInformation = $su }
    while ($script:KitProcStarts.box.sec -lt 5.5 -and $t0.Elapsed.TotalSeconds -lt 30) { Start-Sleep -Milliseconds 100 }; "$([int]$script:KitProcStarts.box.n["kitmark$PID"])|$((Get-KitSuperviseFlagsProcStarts).what)" }
  $procRx = "^1\|PROCESS STARTS: per hour kitmark$PID [1-9][\d,]* \(sampled \d+ s"
  Expect "process starts: a foreign start counted per hour, the sweep's own child left out ($procOut)" ("$procOut" -match $procRx) }
$sd = Join-Path $qs 'seats'; New-Item -ItemType Directory -Force $sd | Out-Null
'{"agent":"test:Q1","kind":"web","need":2,"since":"2026-10-16T10:00:00"}' | Set-Content "$sd/q1.json"
# the env's leases come from envy.ps1 status -Json (a stub here): never its state files
New-Item -ItemType Directory -Force (Join-Path $k 'skills/envy') | Out-Null
"'[{`"env`":`"shop`",`"leases`":[{`"agent`":`"devy-A1`",`"services`":[`"api`"],`"until`":null,`"graceLeft`":7}],`"holds`":[]}]'" | Set-Content (Join-Path $k 'skills/envy/envy.ps1')
$bs = Px $O board show | Out-String; $rc = Px $O recover | Out-String
Expect 'board show lists QA seats and env leases; recover lists the lease with no live holder' ($bs -match 'seat: test:Q1 web 2 GB' -and $bs -match 'lease: shop devy-A1 on api' -and $rc -match '== LEASE shop devy-A1 \[api\]: no live holder, ends in 7 min')
"`n## kitty`n- board slot" | Add-Content "$k/LESSONS.md"; $sg = TkPath $k signals
'idea', 'win', 'retired' | ForEach-Object { @{ at = '2099-01-01'; skill = 'kitty'; kind = $_; text = 'board slot' } | ConvertTo-Json -Compress } | Add-Content $sg
$tp = pwsh @np $O tidy prep -DryRun -Json | ConvertFrom-Json; $tg = Get-Content $tp.digest -Raw; pwsh @np $O tidy done -At '2026-01-02T03:04' >$null
Expect 'tidy prep: group, lesson, retired; done stamps' (-not $tp.stamped -and $tg -match '(?s)2x kitty \[idea,win\].*-> lesson.*<- retired' -and (Get-Content (TkPath $k last-retro)) -match "T$(([datetime]'2026-01-02T03:04').ToUniversalTime().ToString('HH:mm')):00\.000Z")   # stored: UTC
$jr = Invoke-Js wf-rel @'
const c = _mock(_pass); await run({ brief: 'C:/b/w.md', ..._kl, agents: [{ id: 'X1' }] }, c.agent, _n, _n, pipeline); const L = c.calls.map((x) => x.label)
console.log(`release:${L.indexOf('release:X1') > L.indexOf('build:X1') && L.filter((l) => l === 'release:X1').length === 2 && /release -Agent 'devy-X1' -Reason 'agent finished'/.test(c.calls.find((x) => x.label === 'release:X1').prompt)}`)
const c2 = _mock(async (p, o) => /^build:/.test(o.label) ? { ...(await _pass(p, o)), runId: 'devy-X1-2' } : _pass(p, o)); await run({ brief: 'C:/b/w.md', ..._kl, agents: [{ id: 'X1' }] }, c2.agent, _n, _n, pipeline)
const r2 = c2.calls.filter((x) => x.label === 'release:X1'); console.log(`release-other:${r2.length === 2 && r2.every((x) => /release -Agent 'devy-X1,devy-X1-2' -Reason/.test(x.prompt))}`)
'@ (Join-Path $src 'workflows/buildy.js')
# owner's untracked MRs merged in 24 h = one WATCH; host list cached a beat, tracking re-read
$um = @'
$o, $add = $args; . $o; $KitConf.TrackerType = 'command'; $KitConf.TrackerTag = 'TT-'; $KitConf.TrackerRepos = @('shop')
function Get-KitHostUser { 'me' }
function Get-KitValue($n, $d) { if ($n -eq 'repos') { @(@{ name = 'shop'; target = 'main'; deploys = @(@{ branch = 'staging/x' }, @{ branch = 'main' }) }, @{ name = 'web' }) } else { $d } }   # a deploys entry equal to the repo's target is no deploy branch
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) { if ($Verb -ne 'mr.list') { return }; "hostcalls:1"| Out-File -Append (Join-Path (Get-KitPath cache -Create) 'um-calls.txt')
  $h = { param($n) (Get-Date).ToUniversalTime().AddHours(-$n).ToString('o') }
  @([pscustomobject]@{ iid = 8729; title = 'fix: test support root'; source_branch = 'fix/TT-7-root'; target_branch = 'main'; author = @{ username = 'me' }; merged_at = (& $h 1) },
    [pscustomobject]@{ iid = 8725; title = 'feat: x'; source_branch = 'f/TT-7-x'; author = @{ username = 'me' }; merged_at = (& $h 2) },
    [pscustomobject]@{ iid = 1; title = 'other'; author = @{ username = 'you' }; merged_at = (& $h 1) }, [pscustomobject]@{ iid = 3; title = 'deploy'; source_branch = 'main'; author = @{ username = 'me' }; merged_at = (& $h 1) },
    [pscustomobject]@{ iid = 2; title = 'old'; author = 'me'; merged_at = (& $h 30) }, [pscustomobject]@{ iid = 4; title = 'd'; source_branch = 'deploy/x'; author = 'me'; merged_at = (& $h 1) },
    [pscustomobject]@{ iid = 5; title = 'p'; source_branch = 'p'; target_branch = 'staging/x'; author = 'me'; merged_at = (& $h 1) }) }
Update-KitTracking { param($t) $t.tasks['T7'] = @{ task = 'T7'; mrs = @('shop!8725') + @(if ($add) { 'shop!8729' }) } }
Invoke-Supervise -Json -Takeover
'@
$u1 = Invoke-PsTest 'untracked-mr' $um @($O, '') | Out-String; $u2 = Invoke-PsTest 'untracked-mr' $um @($O, '1') | Out-String
$ig = Px $O track ignore -Mrs 'shop!8729' -Reason 'not mine' | Out-String; $u3 = Invoke-PsTest 'untracked-mr' $um @($O, '') | Out-String
$uc = @(Get-Content (Join-Path (TkPath $k cache) 'um-calls.txt') -ErrorAction SilentlyContinue).Count
Expect "supervise: an untracked merged MR of the owner = one WATCH with its track add; tracked, ignored or deploy MR -> gone; host listed once per beat ($uc)" ($ig -match 'ignored shop!8729' -and $u3 -notmatch 'tracked by no task' -and $u1 -match '1 MR\(s\) of me merged in 24 h tracked by no task: shop!8729 \(fix: test support root\)' -and
  $u1 -match "track add -Task 7 -Mrs 'shop!8729'" -and $u1 -match 'shop!8729 merged, no task' -and $u1 -match 'full: report' -and $u1 -notmatch 'shop!(8725|1|2|3|4|5)\b' -and $u2 -notmatch 'tracked by no task' -and $uc -eq 1)
Expect-Each $jr 'buildy: # (after the build stage and the run; a reported other RUN-ID too)' 'release', 'release-other'
Remove-TestKit $k
Complete-Tests
