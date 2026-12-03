#Requires -Version 7
<#
sessions.tests.ps1: several coordinators on one machine (adapters/sessions.ps1): run owners for pause /
resume / recover (-Everyone), a stepped-aside supervise prints its own runs' flags, task claims at launch, the step-age HANDOFF;
handoff successors, placeholder task ids, planned areas holding promotion, pause / resume leftovers, pokey api user hints; git-host adapters, crafty.ps1 host MR refs and the python stale-module probe (check runs: crafty-check-slow.tests); the kit to-do ACT; crafty.ps1 pipes default and statuses; board beat of an unknown session.
Usage: pwsh -NoProfile -File <kit>/tests/sessions.tests.ps1 (or tests/kit-tests.ps1 -Area sessions).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit sess; $O = Join-Path $k 'skills/bossy/bossy.ps1'
$env:KIT_TRANSCRIPTS = Join-Path (Kd) 'tx'; New-Item -ItemType Directory -Force $env:KIT_TRANSCRIPTS | Out-Null   # no real session folders
$self = { param($run, $json) $f = Join-Path (Kd) "args-$(Get-Random).json"; [IO.File]::WriteAllText($f, $json); pwsh @np $O launch -Self -Script buildy.js -Run $run -ArgsFile $f -Fnv (& { . $O; Get-KitFnv $json }) | Out-String }
$sp = { Start-Process $pwshExe -PassThru @TkHide -ArgumentList '-NoProfile', '-Command', 'Start-Sleep 300' }
$fp = & $sp; $mp = & $sp; $env:KIT_HOLDER_PID = $mp.Id   # session processes: another coordinator's, this one's (a test shell has none above it)
$hold = { param($p) @{ holderPid = $p.Id; holderStart = $p.StartTime.ToUniversalTime().ToString('o') } }; $fh = & $hold $fp
$bd = TkPath $k board -Create; $ld = TkPath $k launches -Create
try {
  $null = & $self mr '{"brief":"C:/b/mr.md","agents":[{"id":"M1","items":"tsk111a fix"}]}'; $null = & $self fr '{"brief":"C:/b/fr.md","agents":[{"id":"F1","items":"tsk222b fix"}]}'
  foreach ($rp in @('fr', $fp), @('mr', $mp)) { $rf = (Get-ChildItem $ld -Filter "self-buildy-$($rp[0])-*.json")[0].FullName; $x = Read-Json $rf; foreach ($kv in (& $hold $rp[1]).GetEnumerator()) { $x.($kv.Key) = $kv.Value }; & $J $x $rf }
  $ff = (Get-ChildItem $ld -Filter 'self-buildy-fr-*.json')[0].FullName
  $null = Px $O board join -Agent M1 -Run mr
  $row = { param($a, $t, $r, $i, $h) & $J (@{ agent = $a; type = $t; session = "$a-x"; run = $r; items = $i; worktrees = @(); status = 'working'; joined = (Get-Date).ToString('o'); beat = (Get-Date).ToString('o') } + $h) (Join-Path $bd "$a-x.json") }
  & $row F1 devy fr '' $fh; & $row M2 devy mr '' $fh; & $row R1 revy rv 'tsk222b' $fh   # M2: my run's agent under another process; R1 a reviewer
  # claims: one run per task, whichever session runs it; builders only
  $cf = Join-Path (Kd) 'claim.json'; '{"brief":"C:/b/new.md","agents":[{"id":"N1","items":"tsk222b again"}]}' | Set-Content $cf; $cl = Invoke-TestScript $O launch -Check -ArgsFile $cf
  '{"run":"fr","agents":[{"id":"N1","items":"tsk222b again"}]}' | Set-Content $cf; $co = Invoke-TestScript $O launch -Check -ArgsFile $cf
  Expect 'claims: a task a builder of another run works on is refused at launch -Check (exit 1); in its own run, or by a reviewer, not' ($cl.code -eq 1 -and $cl.out -match 'TASKS REFUSED tsk222b: run fr \(agent F1, beat \d\d:\d\d\) works on it now' -and $cl.out -notmatch 'run rv' -and $co.out -notmatch 'TASKS REFUSED')
  # pause: mine only; the other coordinator's run is released from the '*' pause
  $p1 = Invoke-TestScript $O pause -Run fr -Reason t; $pa = Px $O pause -All -Reason 'two coordinators' -Wait 0 | Out-String
  $pr = Read-Json (Get-ChildItem (TkPath $k pauses) -Filter 'pause-*.json' | Sort-Object LastWriteTime | Select-Object -Last 1).FullName
  Expect "pause: another live coordinator's run is OWNED (exit 1); -All pauses only mine, the other run released" ($p1.code -eq 1 -and $p1.out -match 'OWNED: run fr belongs to the live session process' -and
    $pa -match 'PAUSE sent to 2 agent\(s\) \(M1, M2\)' -and $pa -match 'marked paused: mr' -and @($pr.released) -contains 'fr' -and -not (Read-Json $ff).paused -and $pr.holderPid)
  Start-Sleep -Milliseconds 1100; $pe = Px $O pause -Run fr -Everyone -Wait 0 | Out-String   # a new pause file name (seconds)
  Expect 'pause -Everyone: the other coordinator''s run too' ($pe -match 'PAUSE sent to 1 agent\(s\) \(F1\)' -and $pe -match 'marked paused: fr' -and (Read-Json $ff).paused)
  $af = Join-Path (TkPath $k pauses) 'pause-a.json'; & $J (@{ at = (Get-Date).ToString('o'); run = 'fr'; state = 'paused'; reason = 'a' } + $fh) $af   # the other coordinator's own pause
  $env:KIT_OFFLINE = '0'; $ru = Px $O resume -Run fr | Out-String; $rc = Px $O recover -Run fr | Out-String; Remove-Item Env:KIT_OFFLINE
  Expect "resume / recover: another live coordinator's paused run is OWNED, never relaunched here, its pause kept" ($ru -match '== OWNED: buildy\.js run fr belongs to' -and $ru -notmatch '== buildy\.js run fr' -and $rc -match '== OWNED: buildy\.js run fr' -and $rc -notmatch 'RELAUNCH|resumeFromRunId' -and (Read-Json $af).state -eq 'paused')
  # one session supervises; one that steps aside prints that sweep's flags of its own runs
  & $J @{ session = 'other-coordinator'; at = (Get-Date).ToString('o'); pid = 1 } (Join-Path (TkPath $k cache -Create) 'supervise.lock')
  & $J @{ report = @{ at = (Get-Date).ToString('o') }; lastFlags = @(@{ level = 'ACT'; what = 'run mr: M1 stuck 40 min'; action = 'look at M1' }, @{ level = 'ACT'; what = 'run fr: F1 stuck 40 min'; action = 'look at F1' }) } (TkPath $k supervise-state -Create)
  $cs = if ((Px $O board join -Type coordinator -Agent coordinator | Out-String) -match 'SESSION (\S+)') { $Matches[1] }; $cj = Join-Path $bd "$cs.json"
  $x = Read-Json $cj; $x.beat = (Get-Date).AddHours(-1).ToString('o'); foreach ($kv in (& $hold $mp).GetEnumerator()) { $x.($kv.Key) = $kv.Value }; & $J $x $cj
  $sv = Px $O supervise -Brief 2>$null | Out-String
  Expect "supervise: a stepped-aside session prints that sweep's flags of its own runs only; its coordinator row beats" ([datetime](Read-Json $cj).beat -gt (Get-Date).AddMinutes(-5) -and $sv -match 'steps aside' -and $sv -match "your runs' flags" -and $sv -match '\[ACT\] run mr: M1 stuck' -and $sv -match '-> look at M1' -and $sv -notmatch 'run fr')
  # step age: an agent that checkpoints, since join or its last checkpoint
  $ss = if ((Px $O board join -Agent S1 -Run sr | Out-String) -match 'SESSION (\S+)') { $Matches[1] }; $sf = Join-Path $bd "$ss.json"
  $x = Read-Json $sf; $x.joined = (Get-Date).AddHours(-3).ToString('o'); & $J $x $sf; $h0 = Px $O board beat -Session $ss | Out-String
  $cp = & { . (Lib); Get-KitCheckpointFile S1 sr -Write }; $hb = foreach ($c in @(-3, $false), @(-3, $true), @(0, $false)) { & $J @{ agent = 'S1'; run = 'sr'; next = 'test'; done = $c[1]; updated = (Get-Date).AddHours($c[0]).ToString('o') } $cp; Px $O board beat -Session $ss | Out-String }
  Expect 'board beat: a step past budget.stepHours -> HANDOFF; none without a checkpoint, a done one or after a newer one' ($hb[0] -match 'HANDOFF: one step running 3\.0 h >= budget\.stepHours 2: .*write a resume brief' -and "$h0$($hb[1])$($hb[2])" -notmatch 'HANDOFF')
  # a handoff's successor = a later row of that agent, any run (a fresh kitty ran as kit-build): no HANDOFF flag, no stale CONTINUE
  foreach ($hr in @('HK', 'HK'), @('D9', 'devy')) { & $J @{ agent = $hr[0]; type = $hr[1]; session = "$($hr[0])-a"; run = 'r1'; status = 'left'; handoffBrief = 'C:/b/h.md'; joined = (Get-Date).AddHours(-2).ToString('o'); beat = (Get-Date).AddMinutes(-30).ToString('o') } (Join-Path $bd "$($hr[0])-a.json") }
  $hoCount = { (@(& { . $O; Get-KitHandoffs 24 }).agent | Where-Object { $_ -in 'HK', 'D9' } | Sort-Object) -join ',' }
  $ho0 = & $hoCount; foreach ($ha in 'HK', 'D9') { $null = Px $O board join -Agent $ha -Run r2 }; $ho1 = & $hoCount; $hoJoin = Px $O board join -Agent HK -Run r1 | Out-String
  $hoAck = & { . (Lib); Test-KitAcked ([pscustomobject]@{ what = 'HANDOFF HK (r1) 40 min ago, no fresh agent yet'; kind = 'HANDOFF'; who = 'HK (r1)'; problem = 'handed off, no fresh agent yet' }) @('HANDOFF · HK (r1) · handed off, no fresh agent yet') }
  Expect "handoff: a one-per-machine agent (named after its type) is continued by its row in any run, an area id (D9) only in its run; no stale CONTINUE; an -Ack pasted from the -Brief cells (·) matches ($ho0 / $ho1)" ($ho0 -eq 'D9,HK' -and $ho1 -eq 'D9' -and $hoJoin -notmatch 'CONTINUE' -and $hoAck)
  $ntOut = & { . $O; $KitConf.TrackerTag = 'CU-'; @('PLACEHOLDER', 'CU-PLACEHOLDER', '<task>', 'abc123x') | ForEach-Object { "[$(NormTask $_)]" } }
  Expect "track: a brief's placeholder task id is no id ($($ntOut -join ''))" (($ntOut -join '') -eq '[][][][abc123x]')
  # pokey api: an unknown user names the target that holds it (names only)
  $tlf = Join-Path $k 'skills/pokey/targets.local.json'; & $J @{ default = 'ta'; targets = @{ ta = @{ api = 'http://127.0.0.1:9'; users = @{ admin = @('u1', 'p1') } }; tb = @{ api = 'http://127.0.0.1:9'; users = @{ sa = @('u2', 'p2') } } } } $tlf
  $pu = Invoke-TestScript (Join-Path $k 'skills/pokey/pokey.ps1') api -Target ta -As sa -Path /x; Remove-Item -LiteralPath $tlf
  Expect 'pokey api: an unknown user names the target holding it, never a value' ($pu.out -match "NO-USER 'sa' in target ta \(not retried[^)]*\)\. Known: admin\. 'sa' is in target\(s\) tb: -Target tb -As sa" -and $pu.out -notmatch 'u2|p2')
  # resume -MaxSeconds 0: partial, the pause kept
  $env:KIT_OFFLINE = '0'; $rpz = Px $O resume -Run mr -MaxSeconds 0 | Out-String; Remove-Item Env:KIT_OFFLINE
  Expect 'resume -MaxSeconds: out of time = partial with the runs left, their pause kept' ($rpz -match 'partial: time budget \(0 s\) used; 1 run\(s\) not resumed: mr' -and @(Get-ChildItem (TkPath $k pauses) -Filter 'pause-*.json' | ForEach-Object { Read-Json $_.FullName } | Where-Object { $_.run -eq '*' -and $_.state -ne 'resumed' }).Count)
  $planTest = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
$global:sets = @(); $global:mrReads = 0
function Invoke-HostApi([string]$Path, [string]$Method = 'GET', [hashtable]$Fields = @{}, [switch]$NoMemo) { [pscustomobject]@{ state = 'merged' } }
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) { $global:mrReads++; [pscustomobject]@{ state = 'merged' } }
function Get-TrackerTask($id) { [pscustomobject]@{ status = 'review'; subtasks = @() } }
function Set-TrackerStatus($id, $s) { $global:sets += "$id=$s" }
function Set-TrackerKitComment { }; function Get-TrackerComments { }; function Add-TrackerComment { }; function Start-Process { }
@{ script = 'buildy.js'; run = 'pl'; at = (Get-Date).ToString('o'); args = @{ agents = @(@{ id = 'P1'; items = 'tpl1' }, @{ id = 'P2'; items = 'tpl1 F2' }) } } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path (Get-KitPath launches -Create) 'self-buildy-pl-1.json')
@{ run = 'wf_pl'; agents = @{ P1 = @{ done = @('tpl1') } } } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path (Get-KitPath waves -Create) 'wf_pl.json')
$null = Invoke-Track add -Task tpl1 -Mrs 'g/web!3'; $h1 = Invoke-Track run -Detail | Out-String; $s1 = @($global:sets)
$null = Invoke-Track add -Task tpl1 -HoldPromotion ''; $null = Invoke-Track run -Detail
"plan:$($h1 -match 'HOLD tpl1: MRs merged, planned area\(s\) P2 not delivered' -and -not ($s1 -match 'tpl1=') -and $global:sets -contains 'tpl1=promoted')"
$pdBefore = @(Get-KitPlannedAreas tpl1 $null -Merged) -contains 'P2'   # devy joins as devy-<area>: its left row = the area delivered
@{ run = 'pl'; agent = 'devy-P2'; status = 'left' } | ConvertTo-Json | Set-Content (Join-Path (Get-KitPath board -Create) 'devy-p2.json')
"devyleft:$($pdBefore -and -not (@(Get-KitPlannedAreas tpl1 $null -Merged) -contains 'P2'))"
$global:mrReads = 0; foreach ($n in 1, 2) { $null = Test-KitStepEvidence @{ evidence = 'g/web!4' } }; "mrread:$($global:mrReads -eq 1)"
$pf = Join-Path (Get-KitPath pauses -Create) 'pause-fin.json'; @{ at = (Get-Date).ToString('o'); run = '*'; state = 'pausing'; agents = @(); runs = @(); released = @() } | ConvertTo-Json | Set-Content $pf
function Invoke-KitPauseLateResume { $j = Get-Content $Pf -Raw | ConvertFrom-Json; $j.released = @('late'); $j | ConvertTo-Json | Set-Content $Pf }   # a resume -Run late meanwhile
$null = Complete-KitPause $pf 0; $fin = Get-Content $pf -Raw | ConvertFrom-Json; "fin:$($fin.state -eq 'paused' -and @($fin.released) -contains 'late')"
'@
  $planRes = Invoke-PsTest 'plan-test' $planTest @($O)
  $null = Px $O supervise -Brief -Takeover 2>$null; $usageJob = Join-Path (TkPath $k background) 'bossy.ps1-budget-usage.json'
  Expect 'supervise: every sweep starts the usage refresh as a detached job, outside the section budget' (Test-Path -LiteralPath $usageJob)
  Expect-Each $planRes 'sessions: # (plan: launched areas no wave delivered hold promotion, HoldPromotion '''' releases; devyleft: a left devy-<area> row delivers its area; mrread: one MR read per resume; fin: the pause finisher keeps a released run)' @('plan', 'devyleft', 'mrread', 'fin') 8
  # live sessions (owner 2026-12-03): fp = the other live session (ws-aa); a dead session's row expires; QA runs worked by board rows
  $lsd = TkPath $k live-sessions -Create; $tp = & $sp; $dh = Start-Process $pwshExe -PassThru @TkHide -ArgumentList '-NoProfile', '-Command', 'exit'; $dh.WaitForExit()
  & $J (@{ session = 'aaaa1111-0000-4000-8000-000000000000'; name = 'ws-aa'; started = (Get-Date).ToString('o'); seen = (Get-Date).ToString('o'); beat = (Get-Date).ToString('o') } + $fh) (Join-Path $lsd 'aaaa.json')
  & $J (@{ session = 'dead'; name = 'ws-de'; started = (Get-Date).ToString('o'); seen = (Get-Date).ToString('o'); holderPid = $dh.Id; holderStart = $dh.StartTime.ToUniversalTime().ToString('o') }) (Join-Path $lsd 'dead.json')
  $qd = TkPath $k qa-runs -Create
  foreach ($q in @('qa-dir', 'qa-x', $fh), @('qa-mine', 'qa-m', (& $hold $mp)), @('qa-dead', 'qa-d', @{ holderPid = $dh.Id; holderStart = $dh.StartTime.ToUniversalTime().ToString('o') })) {
    New-Item -ItemType Directory -Force (Join-Path $qd "$($q[0])/A1") | Out-Null; & $J @{ name = $q[1]; title = 't'; runDir = (Join-Path $qd $q[0]); items = @(@{ code = 'A1' }) } (Join-Path $qd "$($q[0])/run.json"); & $J @{ code = 'A1'; checks = @() } (Join-Path $qd "$($q[0])/A1/results.json")
    & $row "T-$($q[1])" checky $q[1] '' $q[2] }
  $sessT = @'
$env:KIT_HOLDER_PID = $tpid = $args[1]; . $args[0]; $d = Get-KitPath live-sessions; $rd = { @(Get-ChildItem $d -Filter *.json | ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json }) }
@{ session = 'reuse'; name = 'ws-re'; started = (Get-Date).AddDays(-1).ToString('o'); seen = (Get-Date).ToString('o'); holderPid = [int]$args[1]; holderStart = (Get-Date).AddDays(-1).ToString('o') } | ConvertTo-Json | Set-Content (Join-Path $d 'reuse.json')   # a reused pid
Register-KitSession ([pscustomobject]@{ session_id = 'cccc3333-0000-4000-8000-000000000000'; cwd = 'C:/w/My Space' }); Register-KitSession ([pscustomobject]@{ session_id = 'bbbb2222-0000-4000-8000-000000000000'; cwd = 'C:/w/My Space' }); $rw = & $rd
"reg:$(@($rw | Where-Object name -eq 'my-space-bb').Count -eq 1 -and -not @($rw | Where-Object session -in 'dead', 'reuse', 'cccc3333-0000-4000-8000-000000000000').Count)"
$env:CLAUDE_CODE_SESSION_ID = $null; Register-KitSession -Beat; $rw = & $rd; "beat:$(@($rw | Where-Object { "$($_.holderPid)" -eq "$tpid" }).Count -eq 1 -and @($rw | Where-Object name -eq 'my-space-bb')[0].beat)"
$ss = @(Get-KitSessions); $a = @($ss | Where-Object name -eq 'ws-aa')[0]; $b = @($ss | Where-Object name -eq 'my-space-bb')[0]
"own:$($a.coordinating -and @($a.runs) -contains 'qa-x' -and @($a.runs) -contains 'fr' -and @($a.agents) -contains 'T-qa-x' -and $b.me -and -not $b.coordinating)"
$lineRx = '^sessions: \d+ live \((?=.*ws-aa coordinating \d+ runs, \d+ agents)(?=.*my-space-bb \(this one\) interactive)'; $heldRx = '^heartbeat held by live session ws-aa \(last beat \d\d:\d\d\): this session coordinates nothing'
"line:$((Format-KitSessionsLine) -match $lineRx)"
"held:$((Get-KitBeatArmLine) -match $heldRx)"
$pg = Format-KitSuperviseHtml ([pscustomobject]@{ at = (Get-Date).ToString('o'); sessions = @(Get-KitSessions | Select-Object name, me, coordinating, runs, agents, started, beat); stats = @{} }); "page:$($pg -match "id=sec-sessions" -and $pg -match '>ws-aa</td><td[^>]*>coordinating<' -and $pg -match '>my-space-bb \(supervising\)</td><td[^>]*>interactive<')"
foreach ($f in @(Get-ChildItem $d -Filter *.json | Where-Object Name -notlike 'bbbb*').FullName) { $x = Get-Content $f -Raw | ConvertFrom-Json; $x.beat = (Get-Date).AddHours(-1).ToString('o'); $x | ConvertTo-Json | Set-Content $f }; $script:KitSessRows = $null; $script:KitSessMemo = $null
$staleRx = '^heartbeat held by live session \S+ but no beat since \d\d:\d\d: a backup here .*CronCreate'; $al = Get-KitBeatArmLine; "stale-beat:$($al -match $staleRx)"
$oth = @(Get-ChildItem $d -Filter *.json | Where-Object Name -notlike 'bbbb*'); $oth | ForEach-Object { Move-Item -LiteralPath $_.FullName "$($_.FullName).off" }; $script:KitSessRows = $null; $script:KitSessMemo = $null
$al = Get-KitBeatArmLine; $oth | ForEach-Object { Move-Item -LiteralPath "$($_.FullName).off" $_.FullName }; "gone:$($al -notmatch 'held by')"
'@
  Expect-Each (Invoke-PsTest 'live-sessions' $sessT @($O, $tp.Id)) 'live sessions: # (reg: a SessionStart row named <folder>-<2>; a dead process, a reused pid and the row before /clear expired; beat: no hook, no session id = the same row; own: runs and agents by holder; line: health''s sessions line; held: a session coordinating nothing reads the other''s heartbeat, no CronCreate; page: the dashboard Sessions table; stale-beat: the holder silent 3 intervals = a backup cron here; gone: no other row = no holder named)' 'reg', 'beat', 'own', 'line', 'held', 'page', 'stale-beat', 'gone' 12
  $null = Px $O pause -Run fr -Everyone -Wait 0; $lsOut = Px $O launch -List -Brief | Out-String; $fpL = "live session ws-aa \(process $($fp.Id)\)"
  Expect "live sessions: launch -List names another live session's paused run and QA run as owned (no finalize), skips a QA run my agents test, lists a dead session's ($lsOut)" ($lsOut -match "owned by $fpL`: buildy\.js run fr \(resume it there\)" -and $lsOut -match "owned by $fpL`: QA run qa-dir \(finalize it there\)" -and $lsOut -notmatch 'qa-mine' -and $lsOut -match 'QA run qa-dead: 1 item\(s\) tested, never published \(A1\): pokey\.ps1 finalize')
  $lsN = @(Get-ChildItem $lsd -Filter *.json).Count; $null = Px $O supervise -Brief -Session os-timer 2>$null
  Expect 'live sessions: an OS-timer sweep registers no session' (@(Get-ChildItem $lsd -Filter *.json).Count -eq $lsN)
  $hh = Px $O health | Out-String
  Expect 'live sessions: health lists another live session''s runs apart, never with resume -All' ($hh -match "runs of other live sessions: 2 \(owned by $fpL" -and $hh -notmatch 'paused/crashed runs: [^|]*(run fr|qa-dir)')
  $env:KIT_OFFLINE = '0'; $rcO = Px $O recover -Run fr | Out-String; $tk = Px $O resume -Run fr -Takeover -MaxSeconds 5 | Out-String; Remove-Item Env:KIT_OFFLINE
  $tkLog = @(& { . (Lib); Read-KitLog leases } | Where-Object { $_.event -eq 'takeover' -and $_.run -eq 'fr' })
  Expect 'live sessions: recover names an owned QA run (no finalize); resume -Takeover relaunches another live session''s run here, logged' ($rcO -match "== OWNED: QA run qa-dir belongs to $fpL" -and $rcO -notmatch "finalize -RunDir '[^']*qa-dir" -and $tk -match "TAKEOVER: run fr of $fpL \(logged\)" -and $tk -notmatch 'OWNED' -and $tkLog.Count)
  $tp.Kill()
} finally { $fp.Kill(); $mp.Kill(); Remove-Item Env:KIT_HOLDER_PID }
# heartbeat reply (owner 2026-11-12): 1-4 action lines, never the supervise stdout (SKILL.md E1 points to HEARTBEAT_PROMPT=)
$beatRx = 'Get-KitBeatPrompt \{ "Run & .+? supervise -AutoFix -Brief\. (.+?)" \}'
$beatTail = if ((Get-Content (Join-Path $src 'skills/crafty/lib.ps1') -Raw) -match $beatRx) { $Matches[1] }
$beatDocs = @('CLAUDE.md', 'skills/bossy/SKILL.md' | ForEach-Object { Get-Content (Join-Path $src $_) -Raw -ErrorAction SilentlyContinue })
Expect 'heartbeat prompt: reply = 1-4 action lines, never the stdout; no doc asks to paste the stdout' ($beatTail -match 'Reply = 1-4 lines.*never paste the stdout' -and -not ($beatDocs -match 'verbatim,? (and )?unfenced|entire stdout|renders as cards'))
# git-host adapters
$gh = @'
. $args[0]
$u = 'https://h/g/s/r/-/merge_requests/4', 'https://github.com/o/r/pull/5', 'https://h/w/r/pull-requests/6', 'https://h/o/p/_git/r/pullrequest/7' | % { $x = ConvertFrom-MrUrl $_; "$($x.type):$($x.repo)!$($x.n)" }
"mr-urls:$("$u" -eq 'gitlab:g/s/r!4 github:o/r!5 bitbucket:w/r!6 azure:o/p/r!7')"
$m = Invoke-HostVerb 'mr.get' @{ type = 'command'; repo = 'o/cmd'; n = '4' }; "command:$($m.iid -eq 4 -and $m.title -eq 'o/cmd')"
$e = try { Invoke-HostVerb 'mr.get' @{ type = 'github'; repo = 'o/r'; n = '1' } } catch { "$_" }; $g = try { Invoke-HostVerb 'mr.get' @{ repo = 'o/r'; n = '1' } } catch { "$_" }   # unknown host = gitlab
"no-adapter:$($e -eq 'git-host github: no such adapter (docs/reference/adapters.md)' -and $null -eq $g)"
"ci-object:$(try { $null = Invoke-HostVerb 'ci.status' @{ type = 'command'; repo = 'o/cmd' }; $true } catch {})"
'@
$ka = New-TestKit adapters; $cmdf = Join-Path (Split-Path $ka) 'host-cmd.ps1'; Set-Content $cmdf '[ordered]@{ iid = [int]$args[1]; state = ''merged''; title = $args[0] } | ConvertTo-Json -Compress'
& $J @{ gitHost = 'git.example'; repos = @(@{ name = 'cmd'; ci = @{ mrPipelines = $false } }); gitHostApi = @{ commands = @{ 'mr.get' = "pwsh -NoProfile -File `"$cmdf`" {repo} {n}" } } } (Join-Path $ka 'skills/crafty/kit.local.json') 5
$f = Join-Path (Kd) 'githost-test.ps1'; Set-Content $f $gh
$res = @(pwsh @np $f (Join-Path $ka 'skills/crafty/lib.ps1') 2>&1)
Expect-Each $res 'git host: #' 'mr-urls', 'command', 'no-adapter', 'ci-object'
& $J @{ gitHost = 'git.example'; gitHostType = 'command'; repos = @(@{ name = 'cmd'; ci = @{ mrPipelines = $false } }); gitHostApi = @{ commands = @{ 'mr.get' = "pwsh -NoProfile -File `"$cmdf`" {repo} {n}" } } } (Join-Path $ka 'skills/crafty/kit.local.json') 5
$hostRefDir = Join-Path (Kd) 'hostref'; git init -q $hostRefDir; git -C $hostRefDir remote add origin https://git.example/o/cmd.git; $kaCrafty = Join-Path $ka 'skills/crafty/crafty.ps1'
Push-Location $hostRefDir; $hostRefOut = @(@('cmd!4'), @('g/cmd!5'), @('cmd', '6'), @('7') | % { (pwsh @np $kaCrafty host mr.get @_ | ConvertFrom-Json).title }); $hostBad = pwsh @np $kaCrafty host mr.get 'not a ref' 2>&1 | Out-String; $hostBadCode = $LASTEXITCODE; Pop-Location
Expect "host: a bare MR ref binds to {repo, n} ([group/]repo!iid, repo iid; iid = the folder's origin); neither JSON nor a ref: exit 2 + both forms ($($hostRefOut -join ' '))" (($hostRefOut -join ' ') -eq 'cmd g/cmd cmd o/cmd' -and $hostBadCode -eq 2 -and $hostBad -match 'repo!iid')
$noGitDir = Join-Path ([IO.Path]::GetTempPath()) "kit-nogit-$PID"; New-Item -ItemType Directory -Force $noGitDir | Out-Null   # outside any git repo
Push-Location $noGitDir; $hostEdge = @(@('{"repo":"cmd","n":"4"}', '5'), @('8')) | % { $edgeOut = pwsh @np $kaCrafty host mr.get @_ 2>&1 | Out-String; "$LASTEXITCODE $edgeOut" }; Pop-Location; Remove-Item -LiteralPath $noGitDir -Recurse -Force
Expect 'host: an argument after the JSON and an iid outside a git folder: exit 2, each named' ($hostEdge[0] -match '(?s)^2 .*extra argument\(s\) after the JSON: 5' -and $hostEdge[1] -match '(?s)^2 .*iid 8 needs a git folder')
Remove-TestKit $ka
# crafty.ps1 check, python stale-env
$D = Join-Path $k 'skills/crafty/crafty.ps1'
$probeRes = Invoke-PsTest 'py-probe' @'
. $args[0]; Get-PyStaleModules $args[1] 'python -X utf8' "x`nModuleNotFoundError: No module named 'zz_kit_absent.sub'`nModuleNotFoundError: No module named 'os.zz'" @()
'@ @($D, (Kd))
Expect "check python: the probe takes 'python -X utf8' and names a missing package, not a missing submodule of one found ($probeRes)" ("$probeRes" -eq 'zz_kit_absent')
# kit to-do (bossy K1): open items queued while no kitty runs = an ACT
$tdd = Join-Path (TkPath $k agents -Create) 'kitty'; New-Item -ItemType Directory -Force $tdd | Out-Null; "- [ ] a`n- [x] b`n  - [ ] c`n| 4 | x | open |" | Set-Content (Join-Path $tdd 'kit-todo.md')
$ktd = & { . $O; $kb = @(@{ status = 'left'; type = 'kitty'; agent = 'kitty'; beat = "$(Get-Date)" }, @{ status = 'working'; type = 'kitty'; agent = 'kitty-2'; beat = "$((Get-Date).AddHours(-7))" }); "$(@(Get-KitSuperviseFlagsKitTodo -Board $kb | ForEach-Object { "$($_.level) $($_.what)" }))|$(@(Get-KitSuperviseFlagsKitTodo -Board @($kb + @{ status = 'working'; type = 'kitty'; agent = 'kitty'; beat = "$(Get-Date)" })).Count)" }
Expect "kit to-do: open '- [ ]' items and no live kitty (left, or no beat for 6 h) = one ACT; a live kitty = none ($ktd)" ($ktd -eq 'ACT kit to-do has 2 open item(s), no kitty live|0')
$bu = pwsh @np $O board beat -Session 'nobody-1234' 2>&1 | Out-String; $buc = $LASTEXITCODE
Expect 'board beat: an unknown session says join first, exit 3, no stack trace' ($buc -eq 3 -and $bu -match "unknown session 'nobody-1234': board join first" -and $bu -notmatch 'Exception|at line|ScriptStackTrace')
# pipes default and statuses (crafty.ps1; moved from params for the per-file test caps)
$D = Join-Path $k 'skills/crafty/crafty.ps1'; $lf = Join-Path (Kd) 'mrs.ps1'; Set-Content $lf "'[]'"
& $J @{ gitHost = 'git.example'; gitHostType = 'command'; gitHostApi = @{ commands = @{ 'mr.list' = "pwsh -NoProfile -File `"$lf`"" } } } "$k/skills/crafty/kit.local.json"
$pipeRepo = Join-Path (Kd) 'pp'; $pipeWt = Join-Path (Kd) 'pp-wt'; git init -q -b main $pipeRepo; git -C $pipeRepo commit -q --allow-empty -m i; git -C $pipeRepo remote add origin 'https://git.example/g/pp.git'; git -C $pipeRepo worktree add -q -b TK-11-x $pipeWt
Set-Content (Join-Path "$(git -C $pipeWt rev-parse --absolute-git-dir)" 'claude-target') 'main'; Push-Location $pipeWt; $pipeNone = pwsh @np $D pipes -MaxMinutes 0 2>&1 | Out-String; $pipeNoneCode = $LASTEXITCODE
Set-Content $lf "'[{""iid"":6,""state"":""opened"",""source_branch"":""TK-11-x"",""target_branch"":""main"",""web_url"":""https://git.example/g/pp/-/merge_requests/6""}]'"; $pipeOut = pwsh @np $D pipes -MaxMinutes 0 2>&1 | Out-String; Pop-Location; Set-Content $lf "'[]'"
Expect "pipes without -Mrs in a wt worktree: its branch's open MRs; none = exit 2 naming the branch ($pipeNoneCode)" ($pipeNoneCode -eq 2 -and $pipeNone -match 'no open MR for TK-11-x -> main' -and $pipeOut -match 'pipes: -Mrs https://git\.example/g/pp/-/merge_requests/6 \(open MRs of TK-11-x\)')
# pipes: busy only with a head pipeline
$pt = @'
. $args[0]
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) {
 if ($Verb -eq 'mr.get') { if ($A.n -in '3', '4') { [pscustomobject]@{ state = @{ '3' = 'opened'; '4' = 'closed' }[$A.n]; head_pipeline = @{ status = 'success' } } } elseif ($A.n -ne '9') { [pscustomobject]@{ state = 'opened'; head_pipeline = $null; target_branch = 'main' } } }
 elseif ($Verb -eq 'ci.config') { if ($A.repo -match 'nocirepo') { $false } else { $null } }   # no CI file / a failed call
 elseif ($Verb -eq 'mr.url') { "https://h.example/$($A.repo)/-/merge_requests/$($A.n)" }
}
Update-KitTaskIndex tp1 { param($x) $x.track = @{ task = 'tp1'; mrs = @('g/cirepo!3', 'g/cirepo!4'); done = $false; wave = 'w-p' } }
Update-KitTaskIndex tp2 { param($x) $x.track = @{ task = 'tp2'; mrs = @('g/other!3'); done = $true } }
Push-Location $env:TEMP; $tr = Invoke-Pipes -Run w-p -MaxMinutes 0 | ConvertFrom-Json; Pop-Location
"tracked:$(@($tr.mrs).Count -eq 1 -and $tr.mrs[0].mr -eq 'https://h.example/g/cirepo/-/merge_requests/3')"
$a = Invoke-Pipes -Mrs 'https://h.example/g/nocirepo/-/merge_requests/1' -MaxMinutes 0 | ConvertFrom-Json
$b = Invoke-Pipes -Mrs 'https://h.example/g/cirepo/-/merge_requests/2' -MaxMinutes 0 | ConvertFrom-Json
$c = Invoke-Pipes -Mrs 'https://h.example/g/cirepo/-/merge_requests/9' -MaxMinutes 0 | ConvertFrom-Json
function Get-KitValue { @{ name = 'cirepo'; ci = @{ mrPipelines = $false } } }
"mr-off:$((Invoke-Pipes -Mrs 'https://h.example/g/cirepo/-/merge_requests/2' -MaxMinutes 0 | ConvertFrom-Json).done)"
"no-ci:$($a.done -and $a.mrs[0].status -eq 'no-ci')"
"no-pipeline:$(-not $b.done -and $b.mrs[0].status -eq 'no-pipeline')"
"unknown:$(-not $c.done -and $c.mrs[0].status -eq 'unknown')"
$t0 = Get-Date; $u = Invoke-Pipes -Mrs 'https://h.example/g/cirepo/-/merge_requests/3','https://h.example/g/cirepo/-/merge_requests/4' -MaxMinutes 1 -UntilMerged | ConvertFrom-Json; $ut = ((Get-Date) - $t0).TotalSeconds; $g = Invoke-Pipes -Mrs 'https://h.example/g/cirepo/-/merge_requests/3' -MaxMinutes 0 | ConvertFrom-Json
"until-merged:$(-not $u.done -and $u.mrs[0].status -eq 'success' -and $u.mrs[1].status -eq 'closed' -and $ut -lt [Math]::Min(55, 20 * [Math]::Min(3, [Math]::Max(1, [double]"0$env:KIT_TESTS_SLACK"))) -and $g.done)"
'@
$res = Invoke-PsTest 'pipes-test' $pt @($D)
Expect-Each $res 'pipes: # (tracked: outside a worktree, no -Mrs = the open MRs of the tracked tasks of -Run)' 'no-ci', 'no-pipeline', 'unknown', 'mr-off', 'until-merged', 'tracked'
# Settings (supervise.*): effective values, never an empty section
$setOut = Invoke-PsTest 'settings' @'
$null = . $args[0] 6>$null; $p = @{ key = 'supervise.shellStuckMinutes'; value = 45; source = 'learned' }; $__cfg = [pscustomobject]@{}; $s = Get-KitSuperviseSettings $p
$h = Format-KitSuperviseHtml ([pscustomobject]@{ at = (Get-Date).ToString('o'); stats = @{ settings = $s } })
$__cfg = [pscustomobject]@{ supervise = [pscustomobject]@{ heartbeatMinutes = 10 } }; $l = (Get-KitSuperviseSettings $p).'supervise.heartbeatMinutes'
"$($s.'supervise.ramActPct'.source) $($s.'supervise.shellStuckMinutes'.source) $($h -match "data-k='supervise\.ramActPct'><td class=tk[^>]*>ramActPct<span hidden>[^<]*</span></td>(<td class=tds>[^<]*</td>){2}<td class='tv'>90</td>") $($l.value)/$($l.source)/$($l.default)"
'@ @($O)
Expect "settings: effective defaults with no override, learned, an override names its default ($setOut)" ("$setOut" -eq 'default learned True 10/local/15')
$deadH = Start-Process pwsh -ArgumentList '-NoProfile', '-Command', 'exit' -PassThru @TkHide; $deadH.WaitForExit()   # a restart: the old session id, its holder process gone
$lkR = Join-Path (TkPath $k cache -Create) 'supervise.lock'; & $J @{ session = 'before-restart'; at = (Get-Date).ToString('s'); pid = 1; holderPid = $deadH.Id; holderStart = $deadH.StartTime.ToUniversalTime().ToString('o') } $lkR
$svR = pwsh @np $O supervise -Brief -Session after-restart 2>$null | Out-String
Expect 'supervise: a fresh lock whose holder process is gone (session restart) -> no step aside, the lock now names this session and its holder' ($svR -notmatch 'steps aside' -and (Get-Content $lkR -Raw) -match 'after-restart' -and (Get-Content $lkR -Raw) -match 'holderPid')
Remove-TestKit $k
Complete-Tests
