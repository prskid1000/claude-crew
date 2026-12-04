#Requires -Version 7
<#
supervise-flags.tests.ps1: supervise flags and sweeps (PARITY, MR-SPREAD, context ACT, DEPLOY IDLE / STALLED, deploy intest probe,
TS-STORED, outcomes replay, shells ORPHAN / STALLED, -Brief). Page layout: kitbag.py ui-check by hand (owner 2026-12-01).
Usage: pwsh -NoProfile -File <kit>/tests/supervise-flags.tests.ps1 (or tests/kit-tests.ps1 -Area supervise-flags).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/bossy/adapters/waits.ps1', 'skills/bossy/adapters/deploys.ps1', 'skills/bossy/adapters/deploy-merge.ps1', 'skills/pokey/adapters/deployed-checks.ps1', 'skills/bossy/adapters/os-timer.ps1')   # DEPLOY IDLE / STALLED; the tick starts the dashboard server
$k = New-TestKit dashboard2; $O = Join-Path $k 'skills/bossy/bossy.ps1'
# PARITY next batch (owner 2026-11-24): open cells and no live parity kitty = one ACT; a live parity kitty (run or subject) = none; the
# count is cached per kit HEAD + parity.json time (one kitbag.py run); no open cell = none
$pfl = & { . $O; $global:pfx = 0; $global:pfo = 'parity next: 7 open cell(s)'; function Invoke-KitExe { $global:pfx++; [pscustomobject]@{ code = 0; out = $global:pfo; err = '' } }
  $now = "$(Get-Date)"; $kb = @(@{ status = 'working'; type = 'kitty'; agent = 'kitty-3'; run = 'kitty-docker'; subject = 'docker'; beat = $now }, @{ status = 'left'; type = 'kitty'; agent = 'kitty-4'; run = 'kitty-parity'; beat = $now })
  $a0 = @(Get-KitSuperviseFlagsParity -Board $kb).Count + $global:pfx; function Get-KitStep { 'on' }   # steps.flags.parity default off (owner 2026-12-01): no ACT, no kitbag run
  $a1 = "$a0;$(@(Get-KitSuperviseFlagsParity -Board $kb | ForEach-Object { "$($_.level) $($_.what)" }) -join ';')"
  $a2 = @(Get-KitSuperviseFlagsParity -Board @($kb + @{ status = 'working'; type = 'kitty'; agent = 'kitty-5'; run = 'kitty-x'; subject = 'parity'; beat = $now })).Count
  $a3 = @(Get-KitSuperviseFlagsParity -Board $kb).Count; Remove-Item (Join-Path (Get-KitPath cache) 'parity-next.json'); $global:pfo = 'parity next: 0 open cell(s)'
  "$a1|$a2|$a3|$global:pfx|$(@(Get-KitSuperviseFlagsParity -Board $kb).Count)" }
Expect "supervise PARITY: off by default; on: ACT while cells are open and no parity kitty lives; a live one (subject parity) = none; cached; 0 open = none ($pfl)" ($pfl -eq '0;ACT PARITY next batch: 7 open cell(s), no parity kitty live|0|1|1|0')
# status per past day (owner 2026-11-25): outcomes.jsonl rows replayed to each day's end; no row yet: no day
$sdy = & { . $O; $n = Get-Date; $f = Get-KitPath outcomes -Create; $at = { param([int]$b, [int]$h) ([datetimeoffset]$n.Date.AddDays(-$b).AddHours($h)).ToUniversalTime().ToString('o') }
  $rows = @(@{ task = 'S-1'; stage = 'review'; at = (& $at 3 10) }, @{ task = 'S-1'; stage = 'promoted'; at = (& $at 2 9) }, @{ task = 'S-2'; stage = 'open'; at = (& $at 2 11) }, @{ task = 'S-2'; stage = 'failedTesting'; at = (& $at 0 1) })
  [IO.File]::WriteAllLines($f, [string[]]@($rows | ForEach-Object { $_.area = 'r'; $_ | ConvertTo-Json -Compress })); $s = Get-KitOutcomeStats 14; $dd = { param([int]$b) $n.Date.AddDays(-$b).ToString('yyyy-MM-dd') }
  $tx = { param([int]$b) $l = $s.stageDays[(& $dd $b)]; if ($null -eq $l) { 'none' } else { @($l | Sort-Object id | ForEach-Object { "$($_.id)=$($_.stage)" }) -join ',' } }
  "$(& $tx 4)|$(& $tx 3)|$(& $tx 2)|$(& $tx 1)|$($s.stageDays.Contains((& $dd 0)))" }
Expect "outcomes replay: each past day's statuses at its end, none before the first row, today not stored ($sdy)" ($sdy -eq 'none|S-1=review|S-1=promoted,S-2=open|S-1=promoted,S-2=open|False')
# MR-SPREAD (outcomes sweep, lead-time dashboard): an open task's first MRs per repo opened 95 min apart -> one WATCH, then cached
# (no host call, no second WATCH); a fix MR in the same repo (never fetched: a repo's lowest iid only) and a 10 min spread do not count
$msp = & { . $O; $global:msc = 0; function Read-KitTracking { @{ tasks = @{ T1 = @{ task = 'T1'; mrs = @('api!1', 'web!2', 'api!3') }; T2 = @{ task = 'T2'; mrs = @('api!4', 'web!5') } } } }
  function Get-HostProject($r, [switch]$Raw) { $r }; function Invoke-HostVerb($v, $p) { $global:msc++; @{ created_at = @{ '1' = '2026-01-01T10:00:00Z'; '2' = '2026-01-01T11:35:00Z'; '3' = '2026-01-01T15:00:00Z'; '4' = '2026-01-01T10:00:00Z'; '5' = '2026-01-01T10:10:00Z' }["$($p.n)"] } }
  $w1 = @(Get-KitMrSpreadFlags | ForEach-Object what); $c1 = $global:msc; $w2 = @(Get-KitMrSpreadFlags).Count; "$($w1 -join ';')|$c1|$w2|$global:msc" }
Expect "MR-SPREAD: one WATCH per task whose repos' first MRs opened over track.mrSpreadMinutes apart, cached ($msp)" ($msp -match '^MR-SPREAD T1: its repos'' first MRs opened 95 min apart \(over 30; api, web\)\|4\|0\|4$')
# context ACT (a 7-day window kept fixed signals firing): only agents started after the signal's last fix count
$cf = & { . $O; $now = Get-Date; function Get-KitWasteFixes { @{ 'waste:kitty:bigresult' = @{ sha = 'f1x'; at = [datetimeoffset]$now.AddMinutes(-30) } } }
  $mk = { param($n, $m, $s0 = $m) [pscustomobject]@{ label = $n; role = 'kitty'; run = $n; result = 'pass'; at = $now.AddMinutes(-$m).ToString('o'); t0 = $now.AddMinutes(-$s0).ToString('o'); cx = [pscustomobject]@{ n = 3; s0 = 1; pk = 1; sum = 3; last = 1; w = @(0) * 6; rr = @(0, ''); top = @('9500|2|Read a.ps1') } } }
  "$(@(Get-KitContextFlags @((& $mk a 90), (& $mk b 80), (& $mk c 10), (& $mk e 5 60)) $now | Where-Object level -eq 'ACT').Count) $(@(Get-KitContextFlags @((& $mk a 90), (& $mk c 10), (& $mk d 5)) $now | Where-Object level -eq 'ACT').what)" }
Expect "context ACT: agents started before the fix (one ended after it) do not count, 2 after it flag again ($cf)" ("$cf" -match '^0 context: code reads results over 8000 tokens in 2 agents$')
# DEPLOY IDLE: a target done 10+ min ago (a running CI target: its run asked) with no deploy record since; STALLED: a turn ended on a
# wait whose background commands all ended (opsy 2026-11-25 never armed its watch3 waker)
$dw = & { . $O; $n = Get-Date; $iso = { param($m) $n.AddMinutes(-$m).ToString('o') }
  function Get-HostProject($r, [switch]$Raw) { $r }; function Invoke-HostVerb($v, $p) { @{ sha = 'abc1'; status = 'success'; updated_at = (& $iso 20) } }
  Set-JsonFile (Join-Path (Get-KitPath deploys -Create) 'schedule-x.json') @{ items = @(@{ name = 'A'; target = 'stg'; status = 'success'; finishedAt = (& $iso 30) }, @{ name = 'B'; target = 'prd'; status = 'success'; finishedAt = (& $iso 30) },
    @{ name = 'C'; target = 'stg2'; status = 'running'; kind = 'ci-job'; branch = 'main'; sha = 'abc1'; repo = 'r' }, @{ name = 'D'; target = 'stg3'; status = 'failed'; finishedAt = (& $iso 5) }) }
  Write-KitLog deploy-log record @{ target = 'prd' }
  $bd = Get-KitPath board -Create; foreach ($a in @(@('opsy-1', 'opsy', 'x1', 'completed'), @('devy-9', 'devy', 'x2', ''))) {
    $tf = Join-Path (Kd) "$($a[2]).jsonl"; @((@{ type = 'user'; message = @{ content = @(@{ type = 'tool_result'; content = "Command running in background with ID: $($a[2])." }) } } | ConvertTo-Json -Compress -Depth 6),
      $(if ($a[3]) { @{ type = 'user'; message = @{ content = "<task-id>$($a[2])</task-id>`n<status>$($a[3])</status>" } } | ConvertTo-Json -Compress -Depth 6 }),
      (@{ type = 'assistant'; message = @{ content = @(@{ type = 'text'; text = "The old watch goes quiet; I'll follow watch3.log and verify once both finish." }) } } | ConvertTo-Json -Compress -Depth 6)) | Where-Object { $_ } | Set-Content $tf
    (Get-Item $tf).LastWriteTime = $n.AddMinutes(-20); Set-JsonFile (Join-Path $bd "$($a[0]).json") @{ agent = $a[0]; type = $a[1]; status = 'working'; transcript = $tf; joined = $n.AddMinutes(-30).ToString('o'); beat = $n.AddMinutes(-20).ToString('o') } }   # a board row always has its beat
  "$(@(Get-KitDeployIdle $n 10 | ForEach-Object { "$($_.name)/$($_.agent)" }) -join ',')|$(@(Get-KitStalledWaits $n 10 | ForEach-Object agent) -join ',')|$(@(Get-KitSuperviseFlagsWaits -At $n | Where-Object level -eq 'ACT' | ForEach-Object kind) -join ',')" }
Expect "waits: DEPLOY IDLE (done, or its CI run done, no record) names the live opsy; STALLED = a wait with no open background command ($dw)" ($dw -eq 'A/opsy-1,C/opsy-1|opsy-1|DEPLOY IDLE,DEPLOY IDLE,STALLED')
# deploy intest probe: never under one -TimeoutSec round once lookups used the budget (was a 15 s floor); no budget: 10 x -TimeoutSec
$ip = & { . $O; $s = (Get-Date).AddSeconds(-40); @((Get-KitInTestProbeSec 50 240 $s), (Get-KitInTestProbeSec 300 100 $s), (Get-KitInTestProbeSec 0 100 $s) | ForEach-Object { [int][math]::Round($_ / 10) * 10 }) -join ',' }
Expect "deploy intest: probe seconds = budget left, at least -TimeoutSec + 10; no budget 10 x ($ip)" ($ip -eq '250,260,1000')
# TS-STORED: writers store UTC ...Z; a fresh ...Z beat reads as local (board HH:mm local, age ~0, never stale)
$tsK = New-TestKit tsstored; $tsO = Join-Path $tsK 'skills/bossy/bossy.ps1'   # its own kit: no other agents on its board
$tsOut = Px $tsO board join -Type devy -Agent tsz-01 -Run tsr | Out-String; $tsFile = @(Get-ChildItem (TkPath $tsK board) -Filter 'tsz-01*.json')[0].FullName
$tsRaw = Get-Content -LiteralPath $tsFile -Raw; $tsLocal = ([datetimeoffset]($tsRaw | ConvertFrom-Json -DateKind String).beat).LocalDateTime.ToString('HH:mm'); $tsShow = Px $tsO board show | Out-String
$tsRead = pwsh -NoProfile -Command ". '$(Lib)'; `$e = Get-Content -LiteralPath '$tsFile' -Raw | ConvertFrom-Json; [int][math]::Abs(((Get-Date) - [datetime]`$e.beat).TotalMinutes); ([datetime]`$e.beat).ToString('HH:mm')"
$tsLeft = Px $tsO board leave -Agent tsz-01 | Out-String
Expect "TS-STORED: board beat stored as UTC ...Z, read back local ($($tsRead -join ' ')) and shown as local $tsLocal, not stale" ($tsRaw -match '"beat":\s*"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z"' -and
  [int]$tsRead[0] -le 1 -and $tsRead[1] -eq $tsLocal -and $tsShow -match "tsz-01.*\| beat $tsLocal" -and "$(@($tsShow -split "`n") -match 'tsz-01')" -notmatch 'STALE|QUIET')   # its own row: this kit's earlier cases leave other agents
Remove-TestKit $tsK
# supervise shells sweep, report and page (from guard.tests: its area is the guard)
$kMain = $k; $k = New-TestKit supshells   # its own kit: the page carries no state of the checks above
# agents' background shells: owner from its transcript (Agent-tool meta, workflow journal, main session = coordinator); -AutoFix kills
$sh = Invoke-PsTest 'shells' @'
. $args[0]; $tr = Join-Path $args[1] 'tx-sh'; $env:KIT_TRANSCRIPTS = $tr; $env:KIT_PARAM_SUPERVISE_SHELLSTUCKMINUTES = '0'; $env:KIT_PARAM_SUPERVISE_HEARTBEATMINUTES = '1'; $t0 = Get-Date
$gone = (Join-Path $args[1] 'gone-wt') -replace '\\', '/'; $c1 = "cd $gone; until crafty.ps1 pipes -Dir $gone; do sleep 30; done"; $c2 = "cat > /dev/null; python - <<'EOF' 2>&1 || true`nEOF"
$tu = { param($f, $c, $at) New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null; Add-Content $f (@{ type = 'assistant'; timestamp = ([datetime]$at).ToUniversalTime().ToString('o'); message = @{ content = @(@{ type = 'tool_use'; name = 'Bash'; input = @{ command = $c; run_in_background = $true } }) } } | ConvertTo-Json -Compress -Depth 6) }
$p1, $p2, $p3, $p4, $p5 = 1..5 | ForEach-Object { Start-Process pwsh -ArgumentList '-NoProfile', '-Command', 'Start-Sleep 120' -PassThru -NoNewWindow }
& $tu "$tr/s9/subagents/agent-k1.jsonl" $c1 $p1.StartTime; '{"agentType":"devy","finished":true}' | Set-Content "$tr/s9/subagents/agent-k1.meta.json"
& $tu "$tr/s9/subagents/workflows/wf_1/agent-w2.jsonl" $c2 $p2.StartTime; '{"type":"started","agentId":"w2","label":"build:H2"}', '{"type":"result","agentId":"w2","result":{}}' | Set-Content "$tr/s9/subagents/workflows/wf_1/journal.jsonl"
# opsy lost its shell waiting on pipelines
$c3 = 'until [ $(glab api projects/1/pipelines/3035902453 | jq -r .status) = success ]; do sleep 60; done'; $c4 = 'cat n.md; python tidy.py --report x'
& $tu "$tr/s9/subagents/agent-k3.jsonl" $c3 $p3.StartTime; '{"agentType":"opsy","finished":true}' | Set-Content "$tr/s9/subagents/agent-k3.meta.json"; & $tu "$tr/s9/subagents/agent-k4.jsonl" $c4 $p4.StartTime
$bd = Get-KitPath board -Create; $hs = (Get-Process -Id $PID).StartTime.ToString('o')
@{ agent = 'opsy-1'; status = 'working'; joined = $t0.ToString('o'); beat = $t0.AddMinutes(-40).ToString('o'); transcript = "$tr/s9/subagents/agent-k3.jsonl"; holderPid = $PID; holderStart = $hs } | ConvertTo-Json | Set-Content "$bd/opsy-1.json"
@{ agent = 'leaver'; status = 'left'; joined = $t0.ToString('o'); beat = $t0.AddMinutes(25).ToString('o'); transcript = "$tr/s9/subagents/agent-k4.jsonl" } | ConvertTo-Json | Set-Content "$bd/leaver.json"
$c5 = 'cat n2.md; python tidy2.py'; & $tu "$tr/s9/subagents/agent-k5.jsonl" $c5 $p5.StartTime; '{"agentType":"revy","finished":true}' | Set-Content "$tr/s9/subagents/agent-k5.meta.json"
Get-ChildItem "$tr/s9" -Recurse -Filter 'agent-*.jsonl' | ForEach-Object { $_.LastWriteTime = $t0.AddMinutes($(if ($_.Name -eq 'agent-k5.jsonl') { 12 } else { 0 })) }
& $tu "$tr/s9.jsonl" 'sleep 900; echo coordinator' $t0.AddMinutes(-60)
$cl = { param($c) "`"C:\Git\bin\bash.exe`" -c `"source s && eval '$($c -replace "'", "'\''" -replace '"', '\"')' < /dev/null && pwd -P >| /tmp/c`"" }
$sp = { param($id, $par, $c, $at) [pscustomobject]@{ Id = $id; ParentId = $par; Name = 'bash.exe'; CommandLine = (& $cl $c); Created = $at; Cpu = 1 } }
$procs = @([pscustomobject]@{ Id = 50; ParentId = 1; Name = 'claude.exe'; CommandLine = 'claude'; Cpu = 9 }, (& $sp $p1.Id 50 $c1 $p1.StartTime), (& $sp $p2.Id 50 $c2 $p2.StartTime), (& $sp $p3.Id 50 $c3 $p3.StartTime), (& $sp $p4.Id 50 $c4 $p4.StartTime), (& $sp $p5.Id 50 $c5 $p5.StartTime),
  (& $sp 999999 50 'sleep 900; echo coordinator' $t0.AddMinutes(-60)), (& $sp 999998 50 'npm run lint' $t0.AddMinutes(28)), (& $sp 999997 7 'sleep 900; echo coordinator' $t0.AddMinutes(-60)))
$st = @{}; $rs = foreach ($i in 0, 1, 1.2, 2) { $w = Get-KitShellSweep $st $t0.AddMinutes(30 + $i) -AutoFix -Procs $procs -Sampler { } -GapSeconds 0; Start-Sleep -Milliseconds 300; $w }   # transcripts 30 min idle
"cmd:$((Get-KitShellCommand (& $cl $c2)) -eq $c2)"; "dir:$((Get-KitShellDir 'cd /tmp/x && npm run dev') -eq $(if ($IsWindows) { '' } else { '/tmp/x' }))"; "k1:$($p1.HasExited)"; "k2:$($p2.HasExited)"; "k34:$(-not $p3.HasExited -and -not $p4.HasExited -and $p5.HasExited)"; $p3, $p4 | Stop-Process -Force
foreach ($i in 0..3) { "s${i}:$(@($rs[$i].rows | ForEach-Object { "$($_.owner)=$($_.state)" }) -join ',')|$(@($rs[$i].flags | ForEach-Object what) -join '|')" }
"log:$(@(Read-KitLog calls $t0.AddMinutes(-1) | Where-Object event -eq 'shell-kill').Count)"; Format-KitShellTable $rs[1].rows
# finished-looking owners kept: R2 fresh on the board by name (no transcript there); checky's tree runs a busy child (e2e suite)
$p6, $p7 = 1..2 | ForEach-Object { Start-Process pwsh -ArgumentList '-NoProfile', '-Command', 'Start-Sleep 120' -PassThru -NoNewWindow }
& $tu "$tr/s9/subagents/workflows/wf_2/agent-w6.jsonl" 'cat r6.md; python t6.py' $p6.StartTime; '{"type":"started","agentId":"w6","label":"test:R2"}', '{"type":"result","agentId":"w6","result":{}}' | Set-Content "$tr/s9/subagents/workflows/wf_2/journal.jsonl"
& $tu "$tr/s9/subagents/agent-k7.jsonl" 'cat r7.md; npx cypress run' $p7.StartTime; '{"agentType":"checky","finished":true}' | Set-Content "$tr/s9/subagents/agent-k7.meta.json"
@{ agent = 'R2'; status = 'working'; joined = $t0.ToString('o'); beat = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content "$bd/R2.json"
Get-ChildItem "$tr/s9/subagents" -Recurse -Filter 'agent-[kw][67].jsonl' | ForEach-Object { $_.LastWriteTime = $t0 }
$kid = [pscustomobject]@{ Id = 999990; ParentId = $p7.Id; Name = 'node.exe'; CommandLine = 'cypress'; Created = $t0; Cpu = 5 }; $st2 = @{}; $script:KitLiveCache = @{}
$bz = foreach ($i in 0, 1) { $kid.Cpu += 30; $w = Get-KitShellSweep $st2 $t0.AddMinutes(30 + $i) -AutoFix -Sampler { } -GapSeconds 0 -Procs @($procs[0], (& $sp $p6.Id 50 'cat r6.md; python t6.py' $p6.StartTime), (& $sp $p7.Id 50 'cat r7.md; npx cypress run' $p7.StartTime), $kid)
  "$(@($w.rows | ForEach-Object { "$($_.owner)=$($_.state)" }) -join ',')|$(@($w.flags | ForEach-Object { "$($_.what) -> $($_.action)" }) -join '|')" }
"busy:$($bz -join '#')|$(-not $p6.HasExited -and -not $p7.HasExited)"; $p6, $p7 | Stop-Process -Force; Remove-Item "$bd/R2.json"
$hd = "cd /d/x && export A=1; python - <<'`"'`"'EOF'`"'`"'`nimport a`nb`nEOF"; "short:$(Get-KitShellShort $hd)|$((Get-KitShellShort ('npm run x ' * 9)).Length)"
$dd = @{ at = $t0; rows = @(); flags = @(); mem = @{ TotalGB = 8; AvailGB = 4 }; keepFree = 1; resources = @(@{ name = 'r'; gb = 1 }); shells = $rs[1].rows }
$rp = (Format-KitReport $dd) -join "`n"; Write-KitSuperviseReport $dd @() n; $f = Get-Content (Get-KitPath supervise-report) -Raw
"order:$($rp.IndexOf('| Resource |') -lt $rp.IndexOf('| Shell |') -and $f.IndexOf('## Resources') -lt $f.IndexOf('## Shells'))"
$dd.flags = @([pscustomobject]@{ level = 'WATCH'; what = 'w1'; action = 'a1' }, [pscustomobject]@{ level = 'ACT'; what = 'DECISION <b>x</b>'; who = 'devy'; action = 'answer it' }, [pscustomobject]@{ level = 'INFO'; what = 'auto-fixed: killed shell 7' }, [pscustomobject]@{ level = 'INFO'; what = 'plain info' })
'{"at":"2026-01-02T10:00:00","since":"2026-01-01","runs":[],"days":[]}' | Set-Content ((Get-KitPath usage-cache -Create) -replace '\.json$', '.result.json')   # the json must not copy it
$pjx = [IO.Path]::ChangeExtension((Get-KitPath supervise-report -Create), '.json'); $ldir = Split-Path $pjx; $pg = foreach ($i in 1, 2) { Write-KitSuperviseHtml $dd @('sweep line') 'NEXT 5 min (x)' }; $hx = Read-KitDashPage $pg[1]; $hj = Read-KitDashJson ($pjx)
"svgfill:$($hx -match "<tr class='f fr ACT'>" -and $hx -match "id=sec-flagmap open><summary><h4>Flags &#183; 24 h</h4><span class=cnt>\(3 flags\)</span>" -and $hx -match "hasAttribute\('data-end'\)&&!tp\[n-1\]\?n-1:" -and $hx -notmatch 'class=fl data-row' -and $hx -match 'data-tg=fx-rows aria-expanded=false>1 auto-fixed this sweep &#183; 1 note' -and $hx -match 'colspan=5>plain info<' -and -not @([regex]::Matches($hx, '<(path|polyline|polygon)\b[^>]*>') | Where-Object { $_.Value -notmatch '\sfill(-opacity)?=' }).Count -and $hx -match '(^|\})svg \.ln\{fill:none')"   # an SVG line without fill draws black (dark theme)
function Get-KitDashLive { [pscustomobject]@{ boardLive = @([pscustomobject]@{ agent = 'a1'; type = 'devy'; run = 'r1'; joined = $t0.AddMinutes(-9).ToString('o'); beat = $t0.ToString('o') }); usage = [pscustomobject]@{ at = $t0.ToString('o'); runs = @() } } }   # both entry points' collectors
$pb = Write-KitSuperviseHtml $dd @() 'NEXT 5 min'; $rj = Join-Path ($ldir) 'supervise-data/runs.js'; $rb1 = [IO.File]::ReadAllBytes($rj); Remove-Item $rj
$u1 = Update-KitDashSections runs $dd.at; $rb2 = [IO.File]::ReadAllBytes($rj); $u2 = Update-KitDashSections runs $dd.at; $wd = Join-Path ($ldir) 'wd'; $jx = Get-Content ($pjx) -Raw | ConvertFrom-Json; $w1 = Write-KitDashFiles $jx $wd; $w2 = Write-KitDashFiles $jx $wd
"dash2:$([Convert]::ToBase64String($rb1) -ceq [Convert]::ToBase64String($rb2))|$($u1 -replace ', \d+ bytes written$')|$u2|$($w1.files -gt 0)|$($w2.files)|$($w2.bytes)"
$rl = Join-Path ($ldir) 'supervise-history.jsonl'; $rl0 = (Get-Item $rl).Length; $null = Write-KitSuperviseHtml $dd @() 'NEXT 5 min'; $rjx = Get-Content ($pjx) -Raw
$rd9 = New-Item -ItemType Directory -Force (Join-Path ($ldir) 'r9'); $it9 = { param($a, $b) @($a..$b | ForEach-Object { [pscustomobject]@{ n = $_ } }) }; Write-KitDashRoll $rd9 t (& $it9 1 4); Write-KitDashRoll $rd9 t (& $it9 2 5)
$rc1 = @(Get-Content "$rd9/supervise-t.jsonl").Count; Write-KitDashRoll $rd9 t (& $it9 5 8); "roll2:$rc1|$(@(Get-Content "$rd9/supervise-t.jsonl").Count)"
"roll:$(@(Get-Content $rl).Count)|$((Get-Item $rl).Length -gt $rl0)|$($rjx -cnotmatch '"history":' -and @(($rjx | ConvertFrom-Json).stats.live).Count -le 1)|$(@((Read-KitDashJson ($pjx)).history).Count)"
$sx2 = Format-KitSuperviseHtml ([pscustomobject]@{ at = (Get-Date).ToString('o'); agents = @([pscustomobject]@{ name = 's (devy)'; run = 'solo'; state = 'ACTIVE' }); shells = @([pscustomobject]@{ pid = 1; cmd = "a`nb`nc" }, [pscustomobject]@{ pid = 2; age = 19; dir = "$script:KitRoot/"; cmd = 'x' * 200 }, [pscustomobject]@{ pid = 3; cmd = 'ls'; next = ' ' }) })
"fold3:$($sx2 -match '(?s)rtg aria-expanded=false>Other<.{0,3000}?>devy-s<' -and $sx2 -match "class=cmd><summary title='a b c'>a b c</summary><div class=cmdf>a`nb`nc<" -and $sx2 -match "'>x{119}…</sum" -and $sx2 -match '<colgroup>(<col [^>]+>){5}</colgroup>' -and $sx2 -notmatch '<th>(Dir|Next)</th>' -and $sx2 -match "'Age'><span class=ago [^>]+>19 min<")"
$o1 = @(Format-KitSuperviseOut $dd $dd $pg[1]);$o0 = @(Format-KitSuperviseOut $dd $dd '') -join "`n"
# T8: 2 ACT + 30 WATCH of one kind + 3 auto-fixes
$fB = @(1..2 | ForEach-Object { [pscustomobject]@{ level = 'ACT'; what = "BUILD-FAIL: a$_ broke"; action = 'fix' } }) + @(1..30 | ForEach-Object { [pscustomobject]@{ level = 'WATCH'; what = "STALE: w$_ quiet"; who = "w$_"; action = 'ping' } }) + @(1..3 | ForEach-Object { [pscustomobject]@{ level = 'INFO'; what = "auto-fixed: f$_" } })
$oB = @(Format-KitSuperviseOut ([pscustomobject]@{ at = Get-Date; rows = @(); flags = $fB }) $null $pg[1])
$rxB = '^WATCH · STALE .*\(\+29 more: w2, '; "brief25:$($oB.Count -le 25 -and @($oB -match '^ACT').Count -eq 2 -and @($oB -match $rxB).Count -eq 1 -and @($oB -match '^FIXED · f1 · f2 · f3$').Count -eq 1) $($oB.Count): $($oB -join ' | ')"
"page:$($hx.Contains('&lt;b&gt;x&lt;/b&gt;') -and $hx -match '(?s)Kit internals</h2>.*Tuning</h3><span class=cnt>.*class=tgs data-mk=params-now>' -and $hx -match "data-tsv='key&#9;|data-tsv='key\t" -and $hx -notmatch 'as table \(copy\)' -and $hx -notmatch '<h3>(Parameters|Recent changes)</h3>' -and $hx -notmatch '<b>x' -and $hx.IndexOf('fr ACT') -lt $hx.IndexOf('fr WATCH') -and @($hj.history).Count -eq 2 -and @($hj.history[0].flags).Count -eq 2 -and $hj.history[0].fixed -eq 1 -and @($hj.stats.days).Count -eq 7 -and @($hj.stats.live).Count -eq 1 -and -not $hj.sweep -and $hj.stats.usageFile -like '*usage.result.json' -and -not ($hj.stats.PSObject.Properties.Name -contains 'usage') -and @(Get-Content ($pjx)).Count -eq 1)"
$sj = '{"at":"2026-01-02T10:00:00","next":"NEXT 5 min","flags":[{"level":"WATCH","what":"<img src=x onerror=f()>","action":"a&b"}],"agents":[{"name":"<s>n</s> (workflow)","run":"r''1","state":"ACTIVE","task":"t · steps 1/4 · 2k tokens of 10k","since":"2026-01-02T09:00:00"}],"mem":{"TotalGB":8,"AvailGB":2},"history":[],"shells":[{"dir":"D:/w"}],"stats":{"days":[{"day":"2026-01-02","runs":3,"lessons":null}]}}'
$sx = Format-KitSuperviseHtml ($sj | ConvertFrom-Json); "render:$($sx.Contains('&lt;img src=x onerror=f()&gt;') -and $sx -notmatch '<img|<s>' -and $sx.Contains('a&amp;b') -and $sx.Contains('r&#39;1') -and $sx -notmatch '2k tokens of 10k' -and $sx -notmatch 'class=k>Runs</div>' -and $sx -notmatch 'Lessons recorded|Decisions (asked|answered)|Avg agent duration|Deploys recorded' -and $sx -match "agents failed</span><span [^>]*>(<i[^>]*></i>){7}</span><span class='gc z'>—</span>" -and $sx.Length -lt 300kb -and $sx -match "<td data-k='Dir'>D:/<wbr>w</td>" -and ($sx -replace '(\.tl span|\.tgn|\.tkt td|\.hrs\.dy \.kh \.kq,\.kh \.kq\.kt)\{[^}]*\}') -notmatch 'text-overflow|nowrap;overflow:hidden' -and $sx -match '\.cg\{[^}]*align-items:flex-start' -and $sx -match 'scrollbar-width:none.*intersect.*30dvh.*\.fx table\{table-l' -and $sx -match "tail=''>next 10:05<.*ago data-t='2026-01-02T09" -and ($sx -replace 'xmlns=\S+') -notmatch '=.?https?:|@import|url.h')"
$dz = $t0.Date.AddDays(-3).AddHours(9); $cf = Join-Path (Get-KitPath audit -Create) "$($dz.ToString('yyyy-MM-dd'))/calls.jsonl"; New-Item -ItemType Directory -Force (Split-Path $cf) | Out-Null
@(@(0, 'join', 'start', 1, '-Agent A -Run r1'), @(1, 'join', 'end', 1, 'exit'), @(2, 'join', 'start', 2, '-Agent B'), @(3, 'join', 'end', 2, 0), @(30, 'leave', 'start', 3, '-Agent A -Status done'), @(31, 'leave', 'end', 3, 'exit'), @(40, 'leave', 'start', 4, '-Agent B -Status paused'), @(41, 'leave', 'end', 4, 0), @(50, 'leave', 'start', 5, '-Agent C -Status blocked'), @(51, 'leave', 'end', 5, 0)) | ForEach-Object { $q = $_; $o = [ordered]@{ at = $dz.AddMinutes($q[0]).ToString('s'); verb = "board $($q[1])"; event = $q[2]; pid = $q[3] }; if ($q[2] -eq 'start') { $o.args = $q[4] } else { $o.rc = $q[4] }; $o | ConvertTo-Json -Compress } | Set-Content $cf
$dy = @(Get-KitSuperviseDays $null $dz 1)[0]; "days:$($dy.failed)/$(@($dy.PSObject.Properties.Name) -join ',')"
# 2026-12-02 (313 leave calls were 287 agents): an agent leaving twice (a handoff, a repeat) counts once
@(6, 7) | ForEach-Object { '{"at":"' + $dz.AddMinutes(52 + $_).ToString('s') + '","verb":"board leave","event":"end","pid":' + $_ + ',"rc":0,"agent":"D","run":"r2"}' } | Add-Content $cf
$dy2 = @(Get-KitSuperviseDays $null $dz 1)[0]; "days2:$($dy.left)>$($dy2.left)/$($dy2.failed)"
$pf = Join-Path $args[1] 'published.txt'; if (-not $__cfg) { $__cfg = [pscustomobject]@{} }; $__cfg | Add-Member -Force NoteProperty supervise ([pscustomobject]@{ publish = 'Set-Content -LiteralPath "' + $pf + '" -Value ($env:KIT_SUPERVISE_HTML + "  x")' })
'not json{' | Set-Content ($pjx)   # corrupt .json: history restarts, page built
$pp = Write-KitSuperviseHtml $dd @() 'NEXT 5 min'; for ($w = 0; $w -lt 100 -and -not (Test-Path $pf); $w++) { Start-Sleep -Milliseconds 100 }; Start-Sleep -Milliseconds 300
"pub:$((Get-Content $pf -ErrorAction SilentlyContinue) -eq "$pp  x" -and $pp -and -not $env:KIT_SUPERVISE_HTML -and @((Read-KitDashJson ($pjx)).history).Count -eq 1 -and (Get-Content $pp -Raw) -match "\nsupervise\.publish\t\t\(set\)\t")"
"out:$($o1.Count -eq 5 -and $o1[1] -eq 'ACT · DECISION · devy · <b>x</b> -> answer it' -and $o1[2] -eq 'WATCH · w1 -> a1' -and $o1[3] -eq 'FIXED · killed shell 7' -and $o1[4] -eq '0 agent(s) active · 1 ACT · 1 WATCH' -and $o0 -match '\| Level \| Flag')"
(Format-KitSuperviseHtml ([pscustomobject]@{ at = $t0.ToString('o'); stats = @{ params = @(@{ key = 'a.x'; source = 'live' }, @{ key = 'b.y' }) } })) -replace '<head>', "<head><script>sessionStorage.setItem('kc-q','a.x')</script>" | Set-Content "$($args[1])/tg.html"   # a filter restored on load
# Settings edit in place (owner 2026-12-01): catalog rows (settings dash) editable, a lock read-only, facet chips, the JSON holds no tag
$sxRow = { param($k, $v, $x) $sxh = @{ k = $k; v = $v; d = 2; ly = 'personal'; lys = @('personal'); c = 'a'; a = 'qa'; kd = 'limit'; s = @('changed'); ct = 'number'; b = 'number'; t = 'personal' }; foreach ($xk in $x.Keys) { $sxh[$xk] = $x[$xk] }; [pscustomobject]$sxh }
$sxS = [pscustomobject]@{ build = 'b1'; exp = 9999999999; tok = 'a' * 64; org = 'no clone'; edits = [pscustomobject]@{ 'q.n' = [pscustomobject]@{ status = 'refused'; at = '2026-12-01T00:00:00Z'; why = 'x' } }
  rows = @((& $sxRow 'q.n' 3 @{}), (& $sxRow 'q.t' '</script><b>x' @{ ct = 'text'; b = 'string' }), (& $sxRow 'q.c' 'on' @{ ly = 'default'; lys = @('default'); c = 'c'; ct = 'locked'; lk = 'class c (fixed)'; s = @() })) }
$sxH = Format-KitSuperviseHtml ([pscustomobject]@{ at = $t0.ToString('o'); stats = @{ params = @(); setx = $sxS } })
function Start-KitDashServer { 'not started: boom' }   # the sweep flag over a stubbed start
$dsFl = @(Get-KitSuperviseFlagsDash -AutoFix); "dsfl:$($dsFl.Count)|$($dsFl[0].level)|$($dsFl[0].what -eq 'dashboard server not started: boom')|$(@(Get-KitSuperviseFlagsDash).Count)"
"sx:$([regex]::Matches($sxH, "class='tv tve'").Count)|$([regex]::Matches($sxH, 'class=slk').Count)|$($sxH -match "data-sf='ly:personal'")|$($sxH -match "data-f='a:qa kd:limit c:a ly:personal s:changed'")|$($sxH -match 'id=setx>[^<]*</script>')|$($sxH -match 'function kcSetCore')|$((Get-KitStatsCss) -match 'td\.tve\{cursor:pointer')|$(($sxI0 = $sxH.IndexOf("data-sf='ly:default'")) -ge 0 -and $sxI0 -lt $sxH.IndexOf("data-sf='ly:personal'") -and $sxH -match 'class=sfr data-g=c><b class=sfl>' -and $sxH -match "title='class a: [^']+'>free<small>" -and $sxH -match 'data-sfx hidden')"
$lvOk = $sxH -notmatch 'id=sec-live' -and $sxH -match "id=lvs class=chip data-rs='\d+'[^>]*>as of \d\d:\d\d<" -and @([regex]::Matches($sxH, '<span class=asof [^>]*></span>')).Count -eq 6 -and $sxH -match "fetch\('/api/live'" -and $sxH -match 'd\.write\(h\)' -and $sxH -match 'kcAsOf\(null,at0\);' -and $sxH -notmatch 'api/sweep' -and $sxH -notmatch 'bossy\.ps1 serve'
$lvOk = $lvOk -and $sxH -notmatch 'location\.protocol|<footer|http-equiv|Click a value|settings-inbox|showDirectoryPicker|Written by|Auto-refresh every 60'; "lvp:$lvOk"   # served only, no explainer lines (owner 2026-12-03)
'@ @((Join-Path $k 'skills/bossy/bossy.ps1'), (Kd))
Expect "agents left per day: two leave calls of one run + agent count once ($($sh -match '^days2:'))" ($sh -contains 'days2:3>4/1')
Expect "live page (owner 2026-12-03): no Live section; the header chip 'as of <sweep>' with the refresh setting, each section's empty 'as of' filled by the page, the poll and in-place swap JS, no sweep ask, no 'bossy.ps1 serve' hint; served only: no file branch, footer, meta refresh, edits-file save or explainer line ($($sh -match '^lvp:'))" ($sh -contains 'lvp:True')
Expect "sweep json (owner 2026-12-03, disk writes): history appended to its jsonl a line a sweep (no rewrite), the json holds no history and at most the open live sample; read back whole ($($sh -match '^roll:'))" ($sh -contains 'roll:4|True|True|4' -and $sh -contains 'roll2:5|4')
Expect "dashboard files (owner 2026-12-03): the sweep and the server's Runs refresh write byte-equal runs.js; an unchanged refresh and an unchanged full write write 0 bytes ($($sh -match '^dash2:'))" ($sh -contains 'dash2:True|sections runs: 1 file(s)|sections runs: 0 file(s), 0 bytes written|True|0|0')
Expect "dashboard server flag: -AutoFix starts a down server, a failed start is a WATCH; no -AutoFix: nothing ($($sh -match '^dsfl:'))" ($sh -contains 'dsfl:1|WATCH|True|0')
Expect "settings section: catalog rows editable in place, a locked row read-only, facet chips (a row per facet, layers in order, class names, a clear chip), row facets, the JSON holds no tag, the edit JS ($($sh -match '^sx:'))" ($sh -contains 'sx:2|1|True|True|True|True|True|True')
Expect "supervise -Brief: <= 25 lines, all ACT, 1 WATCH line a kind, 1 FIXED ($($sh -match '^brief25:'))" (@($sh -match '^brief25:True ').Count -eq 1)
Expect "shells: cell unquoted, heredoc collapsed, preambles skipped, 60 chars; after RAM in -Brief and report ($($sh -match '^(short|order):'))" ($sh -contains 'short:python - <<EOF (heredoc, 2 lines)|60' -and $sh -contains 'order:True')
$s0, $s1, $s9, $s2 = @($sh -match '^s\d:')
Expect "shells: gone owner (finished, off board, idle): killed in sweep 1, poll loop or < 20 min idle in sweep 2; live board / fresh beat / coordinator kept ($(@($sh -match '^(cmd|dir|k1|k2|k34|log):') -join ' ') $s0 $s1)" (
  $sh -contains 'cmd:True' -and $sh -contains 'dir:True' -and $s9 -notmatch 'killed' -and $s2 -notmatch 'killed' -and $sh -contains 'k1:True' -and $sh -contains 'k2:True' -and $sh -contains 'k34:True' -and $sh -contains 'log:3' -and
  $s0 -match '^s0:devy=ORPHAN,opsy-1=running,leaver=running,revy=ORPHAN,coordinator=running\|SHELL ORPHAN pid \d+ of devy .+\|auto-fixed: killed shell \d+ of H2 \(owner H2 finished, idle 30 min\): cat > /dev/null' -and $s0 -notmatch 'killed shell \d+ of (devy|opsy|leaver|revy)' -and
  $s1 -match '^s1:opsy-1=STALLED,leaver=STALLED,coordinator=STALLED\|auto-fixed: killed shell \d+ of devy \(owner devy finished, idle 31 min; dir gone: .+gone-wt; no CPU, IO or output for \d+ min.*\): until crafty.*\|SHELL STALLED pid 999999 of coordinator' -and $s1 -match 'killed shell \d+ of revy \(owner revy finished, idle 19 min' -and
  $s2 -match '^s3:opsy-1=STALLED,leaver=STALLED,coordinator=STALLED\|' -and ($sh -join "`n") -match '\| Shell \| Owner \| Age \| State \| Next \|(.|\n)+\| coordinator \| 91 min \| STALLED \| yours: stop it')
$bz = "$($sh -match '^busy:')"
Expect "shells: an owner live on the board by name or a busy child tree is never ORPHAN or killed; a live owner of a STALLED shell gets a board msg, no taskkill ($bz)" ($bz -match '^busy:R2=running,checky=running\|#R2=STALLED,checky=running\|SHELL STALLED pid \d+ of R2 .+ -> board msg R2 to end it \(live agent or busy tree: no taskkill\)\|True$' -and $bz -notmatch 'killed|ORPHAN')
Remove-TestKit $k; $k = $kMain
# the dashboard's local server (kitbag_serve.py, dec-dashboard-2/-3): loopback, Host and Origin checks, the dashboard and its files (no '..'), a
# signed POST applied at once (an unsigned / replayed one 403), /stop needs the state key (tick.py), non-JSON 415; no idle stop: a code or port change restarts it
$svPy = Join-Path (Kd) 'sv.py'; Set-Content $svPy @'
import http.client, json, os, sys, threading; sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb
sv, st = kb.plugin('serve'), kb.plugin('settings')
rd = sv.report_dir(); os.makedirs(os.path.join(rd, 'supervise-data'), exist_ok=True); open(os.path.join(rd, 'supervise-data', 'index.html'), 'w').write('<p>dash'); open(os.path.join(rd, '..', 'secret.html'), 'w').write('x')
d = st.dash_payload(); srv = sv.make_server(0); t = threading.Thread(target=sv.serve, args=(srv, False), kwargs={'tick': 0.2}); t.start(); P = srv.server_port
def go(m, p, body=None, h=None):
    c = http.client.HTTPConnection('127.0.0.1', P, timeout=5); c.request(m, p, body=body, headers={'Host': f'127.0.0.1:{P}', **(h or {})}); r = c.getresponse(); return r.status, r.read().decode()
body = json.dumps([{'key': 'steps.buildy.fix.rounds', 'value': 3, 'layer': 'personal'}]); J = {'Content-Type': 'application/json'}
doc = {'id': 'sv1', 'build': d['build'], 'exp': d['exp'], 'tok': d['tok'], 'body': body, 'sig': st._hmac(d['tok'], 'sv1|' + body)}
a = [go('GET', '/')[0], go('GET', '/', h={'Host': 'evil.test'})[0], go('GET', '/', h={'Origin': 'http://evil.test'})[0], go('GET', '/../secret.html')[0], go('GET', '/x.exe')[0]]
p1 = go('POST', '/api/settings', json.dumps(doc), J); p2 = go('POST', '/api/settings', json.dumps(doc), J); p3 = go('POST', '/api/settings', json.dumps({**doc, 'id': 'sv2', 'tok': 'f' * 64}), J)
print('sv:' + '|'.join(map(str, a + [p1[0], json.loads(p1[1])['results'][0]['status'], kb.cfg_at(st.raw_layer('personal'), 'steps.buildy.fix.rounds'), p2[0], p3[0], go('POST', '/stop')[0], go('POST', '/api/settings', 'x', {'Origin': f'http://127.0.0.1:{P}'})[0]])))
try:
    sv.make_server(P).server_close(); busy = False
except OSError:   # a fixed port: a taken one fails, never another port
    busy = True
print('x:' + str(busy) + '|' + str(go('POST', '/api/settings', None, {**J, 'Content-Length': '-1'})[0]))
W = lambda n, f, o: json.dump(o, open(os.path.join(kb.kit_path(n, create=True), f), 'w')); now = kb.kit_stamp()
W('board', 'a1.json', {'agent': 'a1', 'status': 'working', 'beat': now}); W('board', 'a2.json', {'agent': 'a2', 'status': 'left', 'beat': now}); open(os.path.join(rd, 'supervise-report.json'), 'w').write(json.dumps({'at': now, 'flags': []}))
os.makedirs(os.path.join(rd, 'supervise-data'), exist_ok=True); open(os.path.join(rd, 'supervise-data', 'runs.js'), 'w').write('kcSec("runs","x",[])')
sv._COLL['viewer'] = 0; calls = []; R = lambda a, t: calls.append(a[0]) or 0; c0 = sv.collect_tick(run=R)   # no page polled: nothing gathered
lv = json.loads(go('GET', '/api/live')[1]); print('lv:' + '|'.join(map(str, [sorted(lv), lv['sweep']['at'] == now, lv['sweep']['age'] < 60, sorted(lv['sections']), lv['checked']['runs'] == now, go('POST', '/api/sweep', '{}', J)[0]])))
c1 = sv.collect_tick(run=R); c2 = sv.collect_tick(run=R); sv._GATHER.acquire(); sv._COLL['runs'] = 0; c3 = sv.collect_tick(run=R); sv._GATHER.release()   # fresh sweep: Runs; inside sectionSeconds: none; one running: none
open(os.path.join(rd, 'supervise-report.json'), 'w').write(json.dumps({'at': '2020-01-01T00:00:00Z'})); c4 = sv.collect_tick(run=R); ck = sv.live_data()['checked']
sv._COLL['runs'] = 0; ck0 = dict(sv._COLL['checked']); c6 = sv.collect_tick(run=lambda a, t: 3); sk = sv._COLL['checked'] == ck0   # exit 3: skipped, nothing stamped
sv._COLL['viewer'] = 0; c5 = sv.collect_tick(run=R); print('col:' + '|'.join(map(str, [c0, c1, c2, c3, c4, c5, calls, ck['flags'] != '2020-01-01T00:00:00Z', ck['runs'] == ck['tuning'], c6, sk])))
sw0 = sv.live_data()['sweep']; open(os.path.join(rd, 'supervise-report.json'), 'w').write(json.dumps({'at': kb.kit_stamp(), 'osNext': kb.kit_stamp(), 'next': 'NEXT 5 min (x)'}))   # owner 2026-12-04: stale = report older than 2 x heartbeat; a section's checked never older than the sweep
sv._COLL['checked']['head'] = '2020-01-01T00:00:00Z'; sw1 = sv.live_data(); print('stale:' + '|'.join(map(str, [sw0['stale'], sw0['age'] > 3600, sw1['sweep']['stale'], sw1['sweep']['osNext'] is not None, sw1['sweep']['hb'] >= 5, sw1['checked']['head'] == sw1['sweep']['at']])))
e1 = go('GET', '/supervise-data/runs.js'); c = http.client.HTTPConnection('127.0.0.1', P, timeout=5); c.request('GET', '/supervise-data/runs.js', headers={'Host': f'127.0.0.1:{P}'}); r = c.getresponse(); et = r.getheader('ETag'); r.read()
print('etag:' + '|'.join(map(str, [e1[0], r.getheader('Cache-Control'), go('GET', '/supervise-data/runs.js', h={'If-None-Match': et})[0], go('GET', '/supervise-data/runs.js', h={'If-None-Match': '"x"'})[0]])))
import subprocess; print('cli:' + str(subprocess.run([sys.executable, '-X', 'utf8', sys.argv[1] + '/skills/bossy/kitbag.py', 'serve', 'status'], capture_output=True).returncode))
# auto-start (owner 2026-12-03): ensure on an answering server spawns nothing (twice), a missing state spawns once; the lock keeps a second `serve run` out
s3 = sv.make_server(0); t3 = threading.Thread(target=sv.serve, args=(s3, False)); t3.start(); P3 = s3.server_port; json.dump({'pid': os.getpid(), 'port': P3}, open(sv._state_file(), 'w'))
n = [0]; sv.spawn = lambda: n.__setitem__(0, n[0] + 1); u1, u2 = sv.start(wait=False), sv.start(wait=False); os.remove(sv._state_file()); u3 = sv.start(wait=False)
print('ens:' + '|'.join(map(str, [u1 == u2 == f'http://127.0.0.1:{P3}/', u3, n[0]])))
lk = sv.server_lock(); r2 = subprocess.run([sys.executable, '-X', 'utf8', sys.argv[1] + '/skills/bossy/kitbag.py', 'serve', 'run'], capture_output=True, text=True, timeout=60)
print('lock:' + '|'.join(map(str, [lk is not None, r2.returncode, 'one per machine' in r2.stdout, sv.server_lock() is None]))); lk.close(); s3.shutdown(); t3.join(10)
import socket; bs = socket.socket(); bs.bind(('127.0.0.1', 0)); bs.listen(1); ef = sv._state_file()[:-len('.json')] + '.err'   # a taken dashboard.port: exit 1, said, flagged
r3 = subprocess.run([sys.executable, '-X', 'utf8', sys.argv[1] + '/skills/bossy/kitbag.py', 'serve', 'run'], capture_output=True, text=True, timeout=60, env={**os.environ, 'KIT_PARAM_DASHBOARD_PORT': str(bs.getsockname()[1])}); bs.close()
print('taken:' + '|'.join(map(str, [r3.returncode, 'taken' in r3.stdout, os.path.isfile(ef)])))
mk, so, n2 = sv.make_server, sv.serve, [0]; sv.spawn = lambda: n2.__setitem__(0, n2[0] + 1)   # a stale server: run ends it, frees the lock, starts a fresh one
def fk(port=None):
    s = mk(0); s.code = 0; return s
sv.make_server, sv.serve = fk, lambda s: so(s, state=False, tick=0.2); rr = sv.cmd_serve(['run']); sv.make_server, sv.serve = mk, so; lk2 = sv.server_lock()
print('restart:' + '|'.join(map(str, [rr, n2[0], lk2 is not None, os.path.isfile(ef)]))); lk2 and lk2.close()
import time; time.sleep(1); up = t.is_alive(); srv.code = 0; t.join(20)   # up past a tick: no idle stop; its code newer than at start: it ends for a restart
os.environ['KIT_PARAM_DASHBOARD_PORT'] = '1'; mv = sv.stale(type('S', (), {'code': 1e18, 'fixed': True, 'server_port': 2})()); del os.environ['KIT_PARAM_DASHBOARD_PORT']
s4 = sv.make_server(0); print('idle:' + '|'.join(map(str, [up, not t.is_alive(), srv.restart, mv, s4.fixed, sv.access_problem('10.0.0.2', f'127.0.0.1:{P}', None, P) != '']))); s4.server_close()
'@
$svOut = @(& $py -X utf8 $svPy $k 2>&1 | ForEach-Object { "$_" })
Expect "dashboard server: GET / 200 (the shell); foreign Host, foreign Origin, '..', unknown type refused; a signed POST applied at once, its replay and an unsigned one 403; /stop without the state key 403; non-JSON 415; no idle stop, a code change ends it for a restart, a moved dashboard.port too; a remote peer refused; a taken port fails (never another); a negative Content-Length 400 ($($svOut -join ' / '))" ($svOut -contains 'sv:200|403|403|404|404|200|applied|3|403|403|403|415' -and $svOut -contains 'idle:True|True|code changed|dashboard.port 1|False|True' -and $svOut -contains 'x:True|400')
Expect "dashboard live: /api/live = the sweep's stamp, each section file's version, when each was gathered; POST /api/sweep is gone (404); kitbag.py serve status takes its verb, not a kit folder ($($svOut -match '^(lv|cli):'))" ($svOut -contains "lv:['at', 'checked', 'refresh', 'sections', 'sweep']|True|True|['runs']|True|404" -and $svOut -contains 'cli:1')
Expect "dashboard stale (owner 2026-12-04): /api/live's sweep says stale for a report older than 2 x heartbeat, fresh for a new one, carries osNext, and a section's checked is never older than the sweep ($($svOut -match '^stale:'))" ($svOut -contains 'stale:True|True|False|True|True|True')
Expect "dashboard collector (owner 2026-12-03): no page polling = no gather; a fresh sweep: the Runs refresh, then none inside sectionSeconds; one gather at a time; an old sweep: a full gather that stamps every section ($($svOut -match '^col:'))" ($svOut -contains "col:|runs|||full||['-Sections', '-Brief']|True|True|runs|True")
Expect "dashboard files: no-cache with an ETag; the same ETag back = 304, another = 200 ($($svOut -match '^etag:'))" ($svOut -contains 'etag:200|no-cache|304|200')
Expect "dashboard fixed port: a taken one ends run with exit 1, says so and leaves the err file health flags; a stale server's run frees the lock and starts a fresh one ($($svOut -match '^(taken|restart):'))" ($svOut -contains 'taken:1|True|True' -and $svOut -contains 'restart:0|1|True|True')
Expect "dashboard auto-start (owner 2026-12-03): ensure on an answering server starts nothing (twice), a missing state starts one; a second serve run under the lock ends at once ($($svOut -match '^(ens|lock):'))" ($svOut -contains 'ens:True|STARTING|1' -and $svOut -contains 'lock:True|0|True|True')
# dashboard links (owner 2026-12-03): always the fixed URL (dashboard.port), up or down; health / the OS timer start it only when down
$lnk = & { . $O; $sf = Join-Path (Get-KitPath cache -Create) 'dash-server.json'; Remove-Item $sf, (Join-Path (Get-KitPath cache) 'dash-server.err') -ErrorAction SilentlyContinue; $env:KIT_PARAM_DASHBOARD_PORT = '4321'; $f0 = Get-KitDashLink 'X:/r/supervise-data/index.html'
  Set-Content $sf (@{ pid = $PID; port = 4321 } | ConvertTo-Json); $u1 = Get-KitDashLink ''; $u2 = Get-KitDashLink 'supervise-report.json'; $s1 = Start-KitDashServer
  Set-Content $sf (@{ pid = $PID; port = 4321; started = '2020-01-01T00:00:00Z' } | ConvertTo-Json); $u3 = Test-KitDashUp; $s0 = Start-KitDashServer   # u3: a pid reused after a crash
  $global:spn = 0; $env:KIT_SERVE = '1'; $s2 = Start-KitDashServer -Spawn { $global:spn++ }
  Set-Content (Join-Path (Get-KitPath cache) 'dash-server.err') 'port 4321 taken (x)'; $s3 = Start-KitDashServer -Spawn { $global:spn++ }; $env:KIT_SERVE = '0'; Remove-Item $sf, (Join-Path (Get-KitPath cache) 'dash-server.err'), Env:KIT_PARAM_DASHBOARD_PORT
  "lk:$f0|$u1|$u2|$s1|$u3|$s0|$s2|$s3|$global:spn" }
Expect "dashboard links: the fixed URL up or down (page and its .json), no file link; start: up = nothing, a reused pid = down, down = one detached ensure (test harness: off), a failed detached run (taken port) says why ($lnk)" ($lnk -eq 'lk:http://127.0.0.1:4321/|http://127.0.0.1:4321/|http://127.0.0.1:4321/supervise-report.json|up|False|off|started|not started: port 4321 taken (x)|2')
# the swap (owner 2026-12-03): a section file written after the page loaded swaps it; an older one does not
$knJs = [regex]::Match((& { . $O; Get-KitLiveJs }), 'function kcNewer\([^)]*\)\{[^}]*\}').Value
$kn = node -e "$knJs; console.log([kcNewer({runs:[2e15,5]},1e9), kcNewer({runs:[5e14,5]},1e9), kcNewer({},1e9)].join(','))"
Expect "swap: a section file newer than the page's load swaps it; older or none: no swap; no live tile ($kn)" ("$kn" -eq 'runs,,' -and (& { . $O; Get-KitLiveJs }) -notmatch 'data-lv')
# a down server (a crash, a reboot; owner 2026-12-03): the OS timer tick (paused too) and health start it; the page keeps the last data,
# backs off (x2 a failed poll, max x10) and turns live again by itself
$kwJs = [regex]::Match((& { . $O; Get-KitLiveJs }), 'function kcWait\([^)]*\)\{[^}]*\}').Value
$kw = node -e "$kwJs; console.log([0,1,3,9].map(function(f){return kcWait(30000,f)}).join(','))"
$up = & { . $O; $global:dsn = 0; function Start-KitDashServer { $global:dsn++; $global:dsr }; function Get-KitActivePause { [pscustomobject]@{ reason = 't' } }
  $global:dsr = 'started'; $t1 = Invoke-KitOsBeatTick; $global:dsr = 'not started: x'; $h1 = @(Get-KitHealthLinesDash); $global:dsr = 'up'; $h2 = @(Get-KitHealthLinesDash)
  "up:$global:dsn|$t1|$($h1 -join ';')|$($h2.Count)" }
Expect "down server: the tick (paused) and health start it, health says so only when it failed; the page's poll backs off 30 s -> 5 min and recovers ($up; $kw)" ($up -eq 'up:3|skipped: paused (t)|dashboard server not started: x|0' -and "$kw" -eq '30000,60000,240000,300000' -and (& { . $O; Get-KitLiveJs }) -match 'fails=0;return kcDraw')
# the header and the chip (owner 2026-12-04): one poll answer sets updated, next and the chip; an old report says stale + why, a new one live
$env:KC_JS = (& { . $O; Get-KitLiveJs })
$khJs = @'
var mk=function(d,t){return{dataset:d,textContent:t,className:'',title:''}},c=mk({rs:'30'},'As of 11:14'),a=mk({at:'2020-01-01T00:00:00Z',next:'5'}),nx=mk({dn:'9',due:'11:23'}),live=null,set=setTimeout;
global.window=global;global.document={getElementById:function(i){return{lvs:c,age:a,nx:nx}[i]||null},querySelectorAll:function(){return[]},addEventListener:function(){},hidden:false};
global.fetch=function(){return Promise.resolve({ok:true,json:function(){return Promise.resolve(live)}})};global.setInterval=function(){};
function run(l){live=l;return new Promise(function(r){eval(process.env.KC_JS);set(r,30)})}
var now=Date.now(),iso=function(m){return new Date(now+m*6e4).toISOString()},hm=function(m){var t=new Date(now+m*6e4);return('0'+t.getHours()).slice(-2)+':'+('0'+t.getMinutes()).slice(-2)},o=[];
run({sweep:{at:iso(-1),hb:5,osNext:iso(8),stale:false},sections:{}}).then(function(){o.push(c.textContent,a.dataset.at==iso(-1)||a.dataset.at.slice(0,16)==iso(-1).slice(0,16),nx.dataset.due==hm(8),Math.round(nx.dataset.dn));
 return run({sweep:{at:iso(-120),hb:15,osNext:iso(-110),stale:true},sections:{}})}).then(function(){o.push(c.textContent,/server up, last data \d\d:\d\d/.test(c.title),nx.dataset.due==hm(-110));
 return run({sweep:{at:iso(-1),hb:15,nextMin:5,osNext:null,stale:false},sections:{}})}).then(function(){o.push(nx.dataset.due==hm(4),a.dataset.next);console.log(o.join('|'));process.exit(0)})
'@
$kh = node -e $khJs
Expect "header and chip: a poll sets updated and next from the newest report's sweep (osNext) even with no swap; a report older than 2 x heartbeat shows stale + why (server up, last data HH:MM), a new one live ($kh)" ("$kh" -eq 'live|true|true|9|stale|true|true|true|5')
Remove-TestKit $k
Complete-Tests
