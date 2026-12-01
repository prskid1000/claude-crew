#Requires -Version 7
<#
pokey-2.tests.ps1: pokey.ps1 finalize: the evidence uploader (300 long paths, a dropped file, a failed upload), NOT_TESTED causes, parallel siblings, -ExpectChecks / -Results, a failed comment, the caller's directory, retest rounds, flaky defects, subtasks following the parent, late MRs (split from pokey.tests: its time).
Usage: pwsh -NoProfile -File <kit>/tests/pokey-2.tests.ps1 (or tests/kit-tests.ps1 -Area pokey-2).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit qa; $Q = Join-Path $k 'skills/pokey/pokey.ps1'; $store = Join-Path $k '.state/tracker-none'
$env:KIT_TRACKER_TYPE = 'none'; $env:KIT_REPORT_TYPE = 'markdown'
$kl ="$k/skills/crafty/kit.local.json"; $klBase = '{"qa":{"newDefectIdRx":"^X\\d","holdCauses":["env-data","phone-only","tool-down","no-mail-sandbox"]}}'; $klBase | Set-Content $kl
function Read-Text($textPath) { Get-Content $textPath -Raw }
function New-TestDir($dirPaths) { New-Item -ItemType Directory -Force $dirPaths | Out-Null }
function New-Run($name, $items) {
  $d = Join-Path (Kd) "runs/$name"; New-TestDir $d
  & $J @{ title = "Run $name"; target = 't'; tracker = @{ list = 'L1'; parent = 'P1' }; items = @($items | ForEach-Object { @{ code = $_.code; title = $_.code; subtasks = @(@{ id = $_.task; name = "Task $($_.task)" }) } }) } "$d/run.json"
  foreach ($it in $items) {
    New-TestDir "$d/$($it.code)"
    & $J @{ code = $it.code; checks = @($it.checks | ForEach-Object { $c = @{ id = $_[0]; subtask_id = $it.task; screen = 's'; result = $_[1]; what_was_done = 'w'; observed = "o $($_[0])"; evidence = @() }; if ($_.Count -gt 2) { $c.defect = $_[2] }; $c }); findings = @(); setup_changes = @(); data_created = @() } "$d/$($it.code)/results.json"
  }
  $d
}
function Fin($d, $c) { Px $Q finalize -RunDir $d -Code $c @args 2>&1 | Out-String }   # $LASTEXITCODE = its exit
function Rec($d, $c) { (Read-Json "$d/$c/finalize.json").subtasks[0] }
function Task($id) { Read-Json (Join-Path $store "$id.json") }
function Bugs { @(Get-ChildItem $store -Filter 'LOCAL-*.json' -ErrorAction SilentlyContinue | ForEach-Object { Read-Text $_.FullName | ConvertFrom-Json } | Where-Object { $_.name -like '`[Bug`]*' }) }
# a task in the tracker-none store
function New-Task($id, $name, $parent = $null, $status = 'open', $desc = '') { & $J @{ id = $id; name = $name; status = $status; parent = $parent; list = 'L1'; assignees = @(); description = $desc; comments = @() } (Join-Path $store "$id.json") }
New-TestDir $store
foreach ($x in @(@('PA', 'Ask A'), @('PQ', '[Feature] Ask Q — q1'), @('TA', 'Task A', 'PA'), @('TQ', 'Task Q', 'PQ'), @('TA2', 'Task A2', 'PA'))) { New-Task @x }
# finalize, fake uploader: devtools.py evidence runs $Evidence (python body; a = argv, here = its folder), the rest real
$dt = Join-Path $k 'skills/crafty'
function Use-FakeUploader([string]$Evidence, [scriptblock]$Run, [string]$Verbs = "'evidence'") {
  Move-Item "$dt/devtools.py" "$dt/devtools_real.py"
  Set-Content "$dt/devtools.py" -Encoding utf8 "import sys, os, runpy, ctypes, json`nhere = os.path.dirname(os.path.abspath(__file__)); a = sys.argv`nif a[1] in ($Verbs,):`n$Evidence`nelse:`n    a[0] = os.path.join(here, 'devtools_real.py'); runpy.run_path(a[0], run_name='__main__')"
  try { & $Run } finally { Remove-Item "$dt/devtools.py"; Move-Item "$dt/devtools_real.py" "$dt/devtools.py" }
}
# 300 long evidence paths: the uploader records the command-line length and the files it got
$lr = New-Run 'L' @(@{ code = 'L1'; task = 'T20'; checks = , @('C1', 'PASS') }); New-TestDir "$lr/L1/shots"
foreach ($i in 1..300) { [IO.File]::WriteAllBytes("$lr/L1/shots/L1-C1_01_$('long-evidence-name-' * 7)$i.png", [byte[]](1, 2, 3)) }
$lrc = Use-FakeUploader @'
    ff = a[a.index('--files-from') + 1] if '--files-from' in a else None
    n = len([x for x in open(ff, encoding='utf-8-sig').read().splitlines() if x.strip()]) if ff else 0
    gl = ctypes.windll.kernel32.GetCommandLineW if os.name == 'nt' else None
    if gl: gl.restype = ctypes.c_wchar_p
    open(os.path.join(here, 'ev-rec.txt'), 'a').write(f'{len(gl() if gl else " ".join(a))} {n + len([x for x in a[2:] if x.endswith(".png")])}\n')
    print('{}')
'@ { $null = Fin $lr L1 -NoTracker; $LASTEXITCODE }
$rec = @(Get-Content "$dt/ev-rec.txt" -ErrorAction SilentlyContinue)
Expect "300 long evidence paths: one upload, command line < 8191, all 300 files (rc $lrc; $rec)" ($lrc -eq 0 -and $rec.Count -eq 1 -and [int]($rec[0] -split ' ')[0] -lt 8191 -and ($rec[0] -split ' ')[1] -eq '300')
# an uploader that hosts a folder but drops a cited file: nothing is published
$ur = New-Run 'U' @(@{ code = 'U1'; task = 'TU'; checks = , @('C1', 'PASS') }); New-TestDir "$ur/U1/shots"
[IO.File]::WriteAllBytes("$ur/U1/shots/U1-C1_01_screen.png", [byte[]](1, 2, 3))
$rj = Read-Json "$ur/U1/results.json"; $rj.checks[0].evidence = @('U1-C1_01_screen.png'); & $J $rj "$ur/U1/results.json"
$uo = Use-FakeUploader "    print('{`"folderId`": `"F`", `"folderLink`": `"x`", `"files`": {}}')" { Fin $ur U1 -NoTracker; "rc=$LASTEXITCODE" }
$urc = if ("$uo" -match 'rc=(\d+)\s*$') { [int]$Matches[1] }
Expect "finalize: cited evidence not uploaded throws, nothing published (rc $urc)" ($urc -ne 0 -and $uo -match '1 evidence file\(s\) cited but not uploaded' -and -not (Test-Path "$ur/U1/report.md"))
$fo = Use-FakeUploader "    sys.stderr.write('gws: 403 quota\n'); sys.exit(3)" { Fin $ur U1 -NoTracker }
Expect "finalize: a failed upload names the uploader's exit code and stderr" ($fo -match 'failed \(exit 3\): gws: 403 quota')
# NOT_TESTED for a cause no developer can fix: status kept, the owner decides (close / retest)
$nr = New-Run 'N' @(@{ code = 'N1'; task = 'TN'; checks = @(@('C1', 'PASS'), @('C2', 'NOT_TESTED')) }); New-Task 'TN' 'Task N'
$rj = Read-Json "$nr/N1/results.json"; $rj.checks[1] | Add-Member cause 'env-data'; & $J $rj "$nr/N1/results.json"
$null = Fin $nr N1; $rn = Rec $nr N1
Expect 'NOT_TESTED env-data: status kept, keptOpen, a decision asked' (-not $rn.failedTesting -and (Task 'TN').status -eq 'open' -and $rn.keptOpen -match 'owner decides' -and "$($rn.decision)" -match 'DECISION')
# ---- review batch 2: pokey.ps1, testy, browser.mjs
$sr = New-Run 'SR' @(@{ code = 'S1'; task = 'TS'; checks = , @('C1', 'PASS') }, @{ code = 'S2'; task = 'TS'; checks = , @('C2', 'PASS') })
$ps = @('S1', 'S2' | ForEach-Object { Start-Process pwsh -ArgumentList '-NoProfile', '-File', "`"$Q`"", 'finalize', '-RunDir', "`"$sr`"", '-Code', $_ -PassThru @TkHide })
$ps | Wait-Process -Timeout 180
Expect 'finalize: parallel siblings of a shared task close it' (((Rec $sr 'S1').closed -or (Rec $sr 'S2').closed) -and (Task 'TS').status -eq 'closed')
$ex = New-Run 'EX' @(@{ code = 'E1'; task = 'TE'; checks = @(@('C1', 'PASS'), @('C2', 'PASS')) })
$eo = Fin $ex E1 -ExpectChecks 5
$null = Fin $ex E1 -Check -ExpectChecks 5; $ec = $LASTEXITCODE
$null = Fin $ex E1 -Check -ExpectChecks 2; $eok = $LASTEXITCODE
$er = Fin $ex E1 -Results results-retry.json
Expect 'finalize: -ExpectChecks refuses a truncated copy; -Results needs -Check' ($eo -match 'truncated copy' -and -not (Test-Path "$ex/E1/finalize.json") -and $ec -eq 1 -and $eok -eq 0 -and $er -match 'only with -Check')
New-TestDir "$ex/E1/shots"; 'x' | Set-Content "$ex/E1/shots/retryshot.png"; 'y' | Set-Content "$ex/E1/shots/othershot.png"
& $J @{ code = 'E1'; checks = @(@{ id = 'C2'; subtask_id = 'TE'; screen = 's'; result = 'PASS'; what_was_done = 'w'; observed = 'o'; evidence = @('retryshot.png') }); findings = @(); setup_changes = @(); data_created = @() } "$ex/E1/results-retry.json" 6
$before = Get-Content "$ex/E1/results.json" -Raw
$null = Fin $ex E1 -Check -FixNames -Results results-retry.json
Expect 'finalize -Results: a scoped retry renames only its own files' (-not (Test-Path "$ex/E1/shots/retryshot.png") -and (Test-Path "$ex/E1/shots/othershot.png") -and (Read-Text "$ex/E1/results-retry.json") -match 'E1-C2_' -and (Read-Text "$ex/E1/results.json") -eq $before)
Remove-Item "$ex/E1/shots" -Recurse -Force; Remove-Item "$ex/E1/results-retry.json" -Force
$cf = New-Run 'CF' @(@{ code = 'F1'; task = 'TF'; checks = , @('C1', 'PASS') })
New-Task TF 'Task F' $null 'in test'
(Get-Item (Join-Path $store 'TF.json')).IsReadOnly = $true
$null = Fin $cf 'F1'; $r1 = Rec $cf 'F1'
(Get-Item (Join-Path $store 'TF.json')).IsReadOnly = $false
$null = Fin $cf 'F1'; $r2 = Rec $cf 'F1'
Expect 'finalize: failed comment keeps the task open; next run posts + closes' ($r1.commentFailed -and -not $r1.closed -and $r2.closed -and @((Task 'TF').comments | Where-Object { $_.text -match 'Test results' }).Count -eq 1)
$here0 = (Get-Location).Path
$wd = pwsh -NoProfile -Command "Set-Location '$($env:TEMP)'; . '$Q'; `$null = Invoke-Finalize -RunDir '$ex' -Code E1 -NoTracker *>&1; (Get-Location).Path" | Select-Object -Last 1
Expect 'finalize: the caller''s directory is restored' ($wd.TrimEnd('\') -eq $env:TEMP.TrimEnd('\') -and (Get-Location).Path -eq $here0)
$rt = New-Run 'RT' @(@{ code = 'Z1'; task = 'TZ'; checks = , @('C1', 'FAIL') })
New-Task TZ 'Task Z' $null open '### C1 — s'
$null = Fin $rt 'Z1'
$ro = pwsh @np $Q retest -RunDir $rt -Task TZ -Code Z1 -Mrs 'api!1' 2>&1 | Out-String
$arc = @(Get-ChildItem "$rt/Z1" -Directory -Filter 'round*')
Expect 'retest: a reused code archives the earlier round' ($arc.Count -eq 1 -and (Test-Path "$($arc[0].FullName)/finalize.json") -and -not (Test-Path "$rt/Z1/finalize.json") -and $ro -match 'archived the earlier round')
$klBase | Set-Content $kl
New-Task 'PF' 'Ask F'; New-Task 'TF' 'Task F' 'PF'; $fk = New-Run 'FK' @(@{ code = 'K1'; task = 'TF'; checks = , @('X1', 'FAIL', 'new') })
$rk = Read-Json "$fk/K1/results.json"; $rk.checks[0] | Add-Member flaky $true; & $J $rk "$fk/K1/results.json"
$null = Fin $fk 'K1'
Expect 'finalize: flaky new defect -> [Bug] task, flaky in its body, never the title (dec-keep-kit)' (@(Bugs | Where-Object { $_.parent -eq 'PF' -and $_.name -notmatch 'flaky' -and $_.description -match '### X1 — s \(flaky\)' }).Count -eq 1)
# owner 2026-11-19: subtasks follow the parent's failedTesting; a pass never closes a parent with an open subtask; a late MR: kept
$ff = @(@('C1', 'PASS'), @('C2', 'FAIL')); foreach ($x in 'C', 'O') { New-Task "P$x" 'Ask' $null 'in test'; New-Task "S$x" 'Sub' "P$x" 'in test' }
$cr = New-Run 'CR' @(@{ code = 'CR1'; task = 'PC'; checks = $ff }, @{ code = 'CO1'; task = 'PO'; checks = @(, @('C1', 'PASS')) }); $null = Fin $cr 'CR1'; $null = Fin $cr 'CO1'
Expect "failedTesting: the in-test subtask follows its parent; a pass keeps a parent with an open subtask in test ($((Rec $cr 'CO1').keptOpen))" ((Task 'PC').status -eq 'failed testing' -and (Task 'SC').status -eq 'failed testing' -and (Task 'PO').status -eq 'in test' -and (Rec $cr 'CO1').ownPassed)
$mg = Join-Path (Kd) 'mrget.ps1'; Set-Content $mg 'param($n) ''{"state":"merged","merged_at":"'' + $(if ($n -in 5, 7) { ''2026-01-03'' } else { ''2025-12-30'' }) + ''T12:00:00Z"}'''
& $J (@{ gitHost = 'git.example'; gitHostType = 'command'; gitHostApi = @{ commands = @{ 'mr.get' = "pwsh -NoProfile -File `"$mg`" {n}" } } } + ($klBase | ConvertFrom-Json -AsHashtable)) $kl
Set-Content "$k/.state/deploys.jsonl" '{"at":"2026-01-02T00:00:00Z","event":"record","target":"t","mrs":["grp/api!7"]}'
foreach ($lt in @(@('LT', 'api!5'), @('OK', 'api!6'), @('RT', 'api!5', '2026-01-04T00:00:00Z'), @('DP', 'api!7', '2026-01-02T12:00:00Z'))) { New-Task "T$($lt[0])" 't' $null 'in test'; $ld = New-Run "2026-01-01-100000-$($lt[0])" @(@{ code = "$($lt[0])1"; task = "T$($lt[0])"; checks = $ff }); $rj = Read-Json "$ld/run.json"; $rj.items[0].subtasks[0] | Add-Member mrs $lt[1]; if ($lt[2]) { $rj.items[0] | Add-Member added $lt[2] }; & $J $rj "$ld/run.json"; $null = Fin $ld "$($lt[0])1"; Set-Variable "fin$($lt[0])" (Rec $ld "$($lt[0])1") }
Expect "late QA result: status kept, the comment says why; an older merge applies it ($($finLT.keptOpen))" (-not $finLT.failedTesting -and $finLT.keptOpen -match 'api!5 merged after this run started' -and (Task 'TLT').status -eq 'in test' -and @((Task 'TLT').comments | Where-Object { $_.text -match 'Status unchanged: api!5' }).Count -eq 1 -and $finOK.failedTesting)
Expect 'late merge: a retest added after the merge, or an MR deployed to the target before the item ran, decides now' ($finRT.failedTesting -and $finDP.failedTesting)
$klBase | Set-Content $kl
Remove-Item Env:KIT_TRACKER_TYPE, Env:KIT_REPORT_TYPE
Remove-TestKit $k
Complete-Tests
