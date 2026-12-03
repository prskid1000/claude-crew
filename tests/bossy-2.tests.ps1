#Requires -Version 7
<#
bossy-2.tests.ps1: bossy.ps1 crash, pause, resume and recover: a killed board-lock holder, offline resume, resume briefs, the recover skip list, pause / resume of a run (split from bossy.tests: its time); land (the kit landing queue).
Usage: pwsh -NoProfile -File <kit>/tests/bossy-2.tests.ps1 (or tests/kit-tests.ps1 -Area bossy-2).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit orch; $O = Join-Path $k 'skills/bossy/bossy.ps1'; $tf = Join-Path $k '.state/tracking.json'
& $J @{ gitHostType = 'gitlab' } (Join-Path $k 'skills/crafty/kit.local.json')   # the fake host below registers as gitlab
$ld = TkPath $k launches -Create
$self = { param($s, $run, $json, $fnv) $f = Join-Path (Kd) "args-$(Get-Random).json"; [IO.File]::WriteAllText($f, $json); pwsh @np $O launch -Self -Script $s -Run $run -ArgsFile $f -Fnv ($fnv ?? (& { . $O; Get-KitFnv $json })) @args | Out-String }
$null = pwsh @np $O launch -RunId wf_t1 -Script (Join-Path $k 'workflows/buildy.js') -ArgsJson '{"brief":"C:/b/wave-x.md"}' 2>&1
$rj = Read-Json (Join-Path $ld 'wf_t1.json'); $rj.holderPid = 999999; & $J $rj (Join-Path $ld 'wf_t1.json') 10   # its session is gone
# crash, pause, resume (MR states: a fake git host)
$DV = Join-Path $k 'skills/crafty/crafty.ps1'; $cw = Join-Path (Kd) 'cwt'; New-Item -ItemType Directory -Force $cw | Out-Null; 'a' | Set-Content "$cw/a.txt"; Save-GitRepo $cw base
$cs = if ((Px $O board join -Agent C1 -Run cr -Claims $cw | Out-String) -match 'SESSION (\S+)') { $Matches[1] }
$mr = 'https://h.example/g/api/-/merge_requests/'
foreach ($c in @('C1', 'worktree', $cw), @('C1', 'commit', (git -C $cw rev-parse --short HEAD)), @('C2', 'commit', 'x'), @('C2', 'mr', "${mr}5"), @('C3', 'mr', "${mr}6")) { $null = Px $DV checkpoint -Agent $c[0] -Run $(if ($c[0] -eq 'C3') { 'cm' } else { 'cr' }) -Step $c[1] -Evidence $c[2] -Dir $cw }
'b' | Set-Content "$cw/b.txt"   # the interrupted step's diff
$bf = Join-Path (TkPath $k board) "$cs.json"
$kp = Start-Process $pwshExe -PassThru @TkHide -ArgumentList '-NoProfile', '-Command', ". '$(Lib)'; Invoke-KitLocked '$bf' { Start-Sleep 60 }"
for ($kw = 0; $kw -lt 300 -and -not (Test-FileLockHeld $bf); $kw++) { Start-Sleep -Milliseconds 100 }; $kp.Kill(); $kp.WaitForExit()   # killed mid-write
$e = Read-Json $bf; $e.holderPid = $kp.Id; & $J $e $bf
$null = Px $O launch -Done -RunId wf_t1
foreach ($r in 'cr', 'cm') { $null = & $self buildy.js $r "{""brief"":""C:/b/$r.md"",""agents"":[{""id"":""$(if ($r -eq 'cr') { 'C1"},{"id":"C2","items":"g/api!5' } else { 'C3","items":"tsk123 g/api!6' })""}]}"; $sx = Get-ChildItem (TkPath $k launches) -Filter "self-buildy-$r-*.json" | Select-Object -First 1; $x = Read-Json $sx.FullName; $x.holderPid = $kp.Id; & $J $x $sx.FullName 10 }
$ad = New-Item -ItemType Directory -Force (Join-Path $k 'skills/bossy/adapters')
'Register-KitAdapter ''git-host'' ''gitlab'' @{ ''mr.get'' = { param($a) [pscustomobject]@{ iid = $a.n; state = $(if ($a.n -eq ''6'') { ''merged'' } else { ''opened'' }); sha = ''s'' } } }; Register-KitAdapter ''tracker'' ''none'' @{ view = { param($a) [pscustomobject]@{ id = $a.id; name = ''n''; status = ''promoted'' } }; comments = { @() } }' | Set-Content "$ad/fakehost.ps1"
$sw = [Diagnostics.Stopwatch]::StartNew(); $hh = Px $O health | Out-String; $hs = $sw.Elapsed.TotalSeconds
$env:KIT_OFFLINE = '1'; $off = Invoke-TestScript $O resume -All; $env:KIT_OFFLINE = '0'
$wr = Join-Path (Kd) 'wr'; $c1w = "$wr/c1-wip"; New-Item -ItemType Directory -Force $c1w | Out-Null; 'a' | Set-Content "$c1w/a.txt"; Save-GitRepo $c1w base; 'u' | Set-Content "$c1w/u.txt"; $env:CLAUDE_WT_ROOT = $wr
$rs = Px $O resume -All | Out-String; $ag = TkPath $k agents; Remove-Item Env:CLAUDE_WT_ROOT
$b1 = Get-Content "$ag/c1/resume-cr-brief.md" -Raw; $b2 = Get-Content "$ag/c2/resume-cr-brief.md" -Raw; $rj = Px $O board join -Agent C1 -Run cr -Resume | Out-String
$bad = @(Get-ChildItem (TkPath $k work) -Recurse -Filter '*.json' | Where-Object { try { $null = Get-Content $_.FullName -Raw | ConvertFrom-Json; $false } catch { $true } })
Expect 'crash: agent killed holding the board lock -> health marks it crashed, the OS freed the lock, state parses' ($hh -match 'paused/crashed runs: \d' -and $hh -match 'resume -All' -and (Read-Json $bf).crashed -and $hs -lt (Get-TestBound 60 -Below 130) -and -not (Test-FileLockHeld $bf) -and -not $bad.Count)
# a beat after the crash mark (health reaped a live agent): working again, no crash mark (2026-12-03: STOPPED crashed beside its beat)
$cbf = Join-Path (TkPath $k board) 's-crb.json'; & $J @{ session = 's-crb'; agent = 'CRB'; run = 'crb'; type = 'devy'; status = 'left'; crashed = (Get-Date).AddMinutes(-5).ToString('o'); beat = (Get-Date).AddMinutes(-9).ToString('o'); joined = (Get-Date).AddMinutes(-20).ToString('o') } $cbf
$null = Px $O board beat -Session s-crb; $cbr = Read-Json $cbf
Expect "crash: a later beat clears the crash mark ($($cbr.status) $($cbr.crashed))" ($cbr.status -eq 'working' -and -not $cbr.crashed)
Expect 'resume offline: says so, exit 1, nothing relaunched' ($off.code -eq 1 -and $off.out -match 'OFFLINE' -and $off.out -cnotmatch 'RESUME|RELAUNCH')
Expect 'resume after a crash: brief at the next step, done verified, diff kept; join: CHECKPOINT' ($b1 -match 'Start AT step: goals' -and $b1 -match 'commit \S+ present' -and $b1 -match '\| b\.txt \|' -and (Test-Prose kit-report "$ag/c1/resume-cr-brief.md") -and $rj -match "CHECKPOINT: start at step 'goals'" -and $rs -match 'RELAUNCH .*buildy\.js')
$rl = @($rs -split "`n" | Where-Object { $_ -match 'RELAUNCH .*finished steps skipped' } | ForEach-Object { ($_ -replace '^.*args: (\{.*\}) \}\)\s*$', '$1') | ConvertFrom-Json -AsHashtable })
Expect 'resume after MR opened: starts at review, MR verified; an all-merged run still relaunches' ($b2 -match 'Start AT step: review' -and $b2 -match 'merge_requests/5 \| MR opened' -and $rs -match '(?s)run cm.*all 1 MR\(s\) merged: the relaunch')
Expect 'recover: host + tracker state -> RELAUNCH skip list (open: build; merged + promoted: all), brief item table' ($rl.Count -eq 2 -and $rs -match 'UNCOMMITTED: C1 \S+c1-wip \(1 file\(s\)\): the' -and $rl[0].mode -eq 'resume' -and
  "$($rl.resume.C2.skip)" -eq 'build' -and "$($rl.resume.C1.state)" -eq 'start' -and "$($rl.resume.C3.skip)" -eq 'build review ci merge testing-doc tracker' -and
  (Get-Content (Join-Path (TkPath $k launches) 'cm.resume.md') -Raw) -match '\| tsk123 g/api!6 \| done \| build, .*, tracker \|  \| g/api!6 merged \| promoted')
$ps = if ((Px $O board join -Agent P1 -Run pr | Out-String) -match 'SESSION (\S+)') { $Matches[1] }; $null = Px $O board join -Agent P2 -Run pr; $null = & $self buildy.js pr '{"brief":"C:/b/pr.md"}'
$pd = TkPath $k pauses -Create; $pzWait = [math]::Round((Get-TestBound 30) / 60, 2)   # P1's beat + leave (2 pwsh starts) must land inside it: 12 s missed under a full run
$pj = Start-ThreadJob { & $using:pwshExe -NoProfile -File $using:O pause -Run pr -Reason 'power off' -Wait $using:pzWait 2>&1 | Out-String }   # P1 confirms, P2 never does
while (-not (Get-ChildItem $pd -Filter 'pause-*.json')) { Start-Sleep -Milliseconds 100 }
$pb = Px $O board beat -Session $ps | Out-String; $pl = Px $O board leave -Session $ps -Status paused -Wait 0 | Out-String; $pz = $pj | Wait-Job | Receive-Job
$pr = Read-Json (Get-ChildItem (TkPath $k pauses) -Filter 'pause-*.json' | Select-Object -Last 1).FullName; $pll = Px $O launch -List -Brief | Out-String
$pu = Px $O resume -Run pr | Out-String; $pl2 = Px $O board leave -Session $ps -Status paused -Wait 0 | Out-String; $pl3 = Px $O launch -List -Brief | Out-String; Remove-Item (Join-Path $ad 'fakehost.ps1') -Force   # the fake only: adapters/ holds kit files
Expect 'pause: record, PAUSE on beat, leave waits, launch paused; resume of a waiting run releases it' ($pz -match 'PAUSED 1 of 2 .*not confirmed: P2' -and $pz -match 'NOT safe yet: P2' -and $pr.state -eq 'paused' -and @($pr.agents | Where-Object confirmed).agent -eq 'P1' -and $pr.runs[0].self -and $pb -match 'KIT PAUSE from the coordinator \(bossy\.ps1 pause: power off\)' -and $pl -match '^KIT STOP from the coordinator' -and $pll -match 'paused buildy\.js' -and $pu -match 'still running: P1' -and $pu -cnotmatch 'RELAUNCH' -and $pl2 -match '^KIT RESUME from the coordinator' -and $pl3 -notmatch 'paused buildy')
Remove-TestKit $k
# bossy.ps1 land, the kit landing queue (kit-admin.ps1 Update-KitLand, Test-KitLandGate; 2026-12-03: parallel kit pushes voided each
# other's green runs): FIFO take, queued = exit 3, pre-push blocks a push out of turn, release hands on with a board msg, grace drop
$lqRoot = Join-Path ([IO.Path]::GetTempPath()) "bossy2-lq-$PID"; $lqK = New-GitKitCopy $lqRoot; $lqO = Join-Path $lqK 'skills/bossy/bossy.ps1'
Copy-Item (Join-Path $src 'skills/bossy/adapters/kit-admin.ps1') (Join-Path $lqK 'skills/bossy/adapters/')
$lqBd = TkPath $lqK board -Create; $lqRow = { param($s, $st, $h) Set-JsonFile (Join-Path $lqBd "$s.json") @{ agent = "kitty-$s"; session = $s; run = 'lq'; status = $st; joined = (Get-Date).AddHours($h).ToString('o'); beat = (Get-Date).AddHours($h).ToString('o') } }
foreach ($lqS in 'LQ-a', 'LQ-b', 'LQ-c') { & $lqRow $lqS 'working' 0 }
$env:GIT_INDEX_FILE = Join-Path $lqRoot 'lq.index'; git -C $lqK read-tree main; $lqX = 'x' | git -C $lqK hash-object -w --stdin; git -C $lqK update-index --add --cacheinfo "100644,$lqX,lq.txt"; $lqTr = "$(git -C $lqK write-tree)".Trim(); Remove-Item Env:GIT_INDEX_FILE
$lqMain = "$(git -C $lqK rev-parse main)".Trim(); $lqCm = "$(git -C $lqK commit-tree $lqTr -p $lqMain -m 'test: lq')".Trim()
git -C $lqK branch -q kit/lq-a main; git -C $lqK branch -q kit/lq-b $lqCm; git -C $lqK branch -q kit/lq-c main
foreach ($lqS in 'a', 'b', 'c') { git -C $lqK worktree add -q (Join-Path $lqRoot "lq-$lqS") "kit/lq-$lqS" 2>&1 | Out-Null }
$lqTake = { param($s) pwsh @np $lqO land take -Agent "kitty-LQ-$s" -Session "LQ-$s" -Dir (Join-Path $lqRoot "lq-$($s.ToLower())") 2>&1 | Out-String }
$lqPush = { "refs/heads/kit/lq-b $lqCm refs/heads/main $lqMain" | pwsh @np $lqO prepush 2>&1 | Out-String }
$lq1 = & $lqTake 'a'; $lq1c = $LASTEXITCODE; $lq2 = & $lqTake 'b'; $lq2c = $LASTEXITCODE; $lq3 = & $lqTake 'c'; $lq3c = $LASTEXITCODE; $lq1b = & $lqTake 'a'; $lq1bc = $LASTEXITCODE; $lqPp = & $lqPush
Expect "land take: the first holds, the next queue in order and keep working (exit 3), a repeat take keeps its place; pre-push blocks a push out of turn ($lq1c $lq2c $lq3c $lq1bc)" ($lq1c -eq 0 -and $lq1 -match 'LAND HELD kit/lq-a' -and $lq2c -eq 3 -and $lq2 -match 'QUEUED #2 behind HELD kitty-LQ-a kit/lq-a' -and $lq2 -match 'keep working' -and $lq3c -eq 3 -and $lq3 -match 'QUEUED #3' -and $lq1bc -eq 0 -and $lqPp -match 'LAND +kitty-LQ-a \(kit/lq-a\) is first in the kit landing queue' -and $lqPp -match 'BLOCKED')
$lqR = pwsh @np $lqO land release -Agent kitty-LQ-a 2>&1 | Out-String; $lqRc = $LASTEXITCODE
$lqIn = Get-Content (Join-Path $lqBd 'inbox/kitty-lq-b.jsonl') -Raw -EA 0; $lqPp2 = & $lqPush
Expect "land release hands the turn to the next in line with a board msg; its push is no longer out of turn ($lqRc)" ($lqRc -eq 0 -and $lqR -match 'next: HELD kitty-LQ-b kit/lq-b' -and $lqIn -match 'LAND HELD: your turn \(kit/lq-b\)' -and $lqPp2 -notmatch 'LAND ' -and $lqPp2 -match 'IMPACT')
& $lqRow 'LQ-b' 'left' -2   # the holder died: quiet past its grace
$lqLf = TkPath $lqK locks; $lqSt = Get-Content $lqLf -Raw | ConvertFrom-Json -AsHashtable; $lqSt.held['kit-land'].seen = (Get-Date).AddHours(-2).ToString('o'); $lqSt.held['kit-land'].graceMin = 1; Set-JsonFile $lqLf $lqSt
$lqSt0 = pwsh @np $lqO land status 2>&1 | Out-String; $lq4 = & $lqTake 'c'; $lq4c = $LASTEXITCODE; $lqStat = pwsh @np $lqO land status 2>&1 | Out-String
Expect "land: a dead holder stays until a take or supervise sweeps it (read-only callers never drop it), then the next in line holds ($lq4c)" ($lqSt0 -match 'HELD kitty-LQ-b' -and $lq4c -eq 0 -and $lq4 -match 'LAND HELD kit/lq-c' -and $lqStat -match 'HELD kitty-LQ-c kit/lq-c' -and $lqStat -notmatch 'LQ-b')
# 2026-12-03: a holder quiet past its grace while its worktree's kit-tests.ps1 runs (a live kit-tests-src-<pid> snapshot) keeps its turn
& $lqRow 'LQ-c' 'left' -2; $lqSt = Get-Content $lqLf -Raw | ConvertFrom-Json -AsHashtable; $lqSt.held['kit-land'].seen = (Get-Date).AddHours(-2).ToString('o'); $lqSt.held['kit-land'].graceMin = 1; Set-JsonFile $lqLf $lqSt
$lqPm = (Get-Content (Join-Path $lqK 'skills/crafty/kit.example.json') -Raw | ConvertFrom-Json)._paths; $lqTs = Join-Path (Join-Path (Join-Path $lqRoot 'lq-c') $lqPm.runtimeDir) "$($lqPm.runtime.tmp.TrimEnd('/'))/kit-tests-src-$PID"; $null = New-Item -ItemType Directory -Force $lqTs
$lq5 = & $lqTake 'a'; $lq5c = $LASTEXITCODE; $lqSeen = [datetime](Get-Content $lqLf -Raw | ConvertFrom-Json -AsHashtable).held['kit-land'].seen; Remove-Item $lqTs -Recurse -Force
$null = pwsh @np $lqO land release -Agent kitty-LQ-a 2>&1
$lqRu = & { . (Join-Path $lqK 'skills/crafty/lib.ps1'); . ([scriptblock]::Create(([Management.Automation.Language.Parser]::ParseFile((Join-Path $lqK 'skills/bossy/adapters/kit-admin.ps1'), [ref]$null, [ref]$null).Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-KitDirTestsRunning' }, $true)).Extent.Text)); $null = New-Item -ItemType Directory -Force $lqTs; $a = Test-KitDirTestsRunning (Join-Path $lqRoot 'lq-c'); (Get-Item $lqTs).LastWriteTime = (Get-Process -Id $PID).StartTime.AddHours(-1); "$a $(Test-KitDirTestsRunning (Join-Path $lqRoot 'lq-c'))" }; Remove-Item $lqTs -Recurse -Force
Expect "land: a quiet holder keeps its turn while its worktree's kit-tests runs, its grace clock restarts; a snapshot older than its pwsh (a reused pid) does not count ($lq5c $lqSeen $lqRu)" ($lq5c -eq 3 -and $lq5 -match 'QUEUED #2 behind HELD kitty-LQ-c' -and ((Get-Date) - $lqSeen).TotalMinutes -lt 5 -and $lqRu -eq 'True False')
$lqRa = pwsh @np $lqO release -Agent kitty-LQ-c 2>&1 | Out-String; $lqFree = pwsh @np $lqO land status 2>&1 | Out-String
Expect 'land: bossy.ps1 release (board leave) takes the agent out of the landing queue; the line is free' ($lqRa -match 'kitty-LQ-c land: left the kit landing queue' -and $lqFree -match 'LAND free')
Remove-Item $lqRoot -Recurse -Force -ErrorAction SilentlyContinue
Complete-Tests
