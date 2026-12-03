#Requires -Version 7
<#
params.tests.ps1: lib.ps1 params (registry, load tags, sketches, trigger queue, show, params-changes), the supervise sweep (learned
section cost, cadence, starved first, background calls), net hang retry budget + back-off, the transcript walk cache, log trim, kitbag params
lint, the tidy digest's QA gaps, track status lag; (cap moves) program state, browser.mjs exit release / kitParam / ports, bugbrief args, cleanup log rotation.
Usage: pwsh -NoProfile -File <kit>/tests/params.tests.ps1 (or tests/kit-tests.ps1 -Area params).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$env:KIT_TEST_SHIM = Join-Path $PSScriptRoot 'hostverb-shim.ps1'   # GitLab-path mocks behind host verbs
$k = New-TestKit params; $O = Join-Path $k 'skills/bossy/bossy.ps1'
& $J @{ logs = @{ keepDays = 30 } } "$k/skills/crafty/kit.local.json"
# program state (moved from bossy.tests for its cap), before the param tests change the kit
$null = Px $O program set -Program 'Big Plan' -Key phases -Value '{"p1":"wf_1"}'; $pg = Px $O program get -Program 'Big Plan' -Key phases | Out-String; $pm = Invoke-TestScript $O program get -Program 'Big Plan' -Key nope
Expect 'program state in .state: set, get, a missing key exit 1' ($pg -match 'wf_1' -and $pm.code -eq 1)
$pr = Invoke-PsTest params @'
. $args[0]; . (Join-Path (Split-Path (Split-Path $args[0])) 'bossy/adapters/outcomes.ps1')   # the param verbs
# owner decision 3: old lines roll into logs-summary.jsonl (one line per stream and month), retired lessons stay, a look back is an observation
$sg = Get-KitPath signals -Create; $n0 = [datetime]'2026-10-30T10:00'
@(@{ at = '2026-03-10T10:00'; skill = 'kitty'; kind = 'friction'; text = 'old a' }, @{ at = '2026-03-11T10:00'; skill = 'kitty'; kind = 'friction'; text = 'old a' },
  @{ at = '2026-04-01T10:00'; skill = 'bossy'; kind = 'retired'; text = 'kept' }, @{ at = '2026-10-28T10:00'; skill = 'kitty'; kind = 'idea'; text = 'new' }) | ForEach-Object { $_ | ConvertTo-Json -Compress } | Set-Content $sg
$n0.AddDays(-50).ToString('o') | Set-Content (Get-KitPath last-retro -Create); $hw = [IO.FileStream]::new($sg, 'Append', 'Write', 'ReadWrite, Delete')   # an appender holds it (Write-KitLog's share)
try { $tr = @(Invoke-KitLogTrim -Now $n0); $lb = [Text.Encoding]::UTF8.GetBytes('{"at":"2026-10-30T09:00","skill":"x","kind":"idea","text":"late"}' + "`n"); $hw.Write($lb, 0, $lb.Length) } finally { $hw.Dispose() }
$null = Invoke-KitLogTrim -Now $n0; $left = @(Get-Content $sg | ConvertFrom-Json); $sm = @(Get-Content (Get-KitPath logs-summary) | ConvertFrom-Json)
"trim:$($tr[0].rolled):$($left.text -join ','):$($sm.Count):$($sm[0].stream):$($sm[0].period):$($sm[0].n):$($sm[0].by.'kitty/friction'):$($sm[0].facts[0]):$($tr[0].days):$(([datetime]$sm[0].from).Day -eq 10)"
"look:$(@(Read-KitLog params (Get-Date).AddHours(-1) | Where-Object { $_.key -eq 'logs.keepDays' -and $_.ctx -eq 'signals' -and [math]::Round($_.v) -eq 50 }).Count)"
# a reboot since the last look: one trigger line
$w1 = Test-KitWake; $s = Read-KitParams; $s.boot = (Get-Date).AddDays(-3).ToString('o'); $s | ConvertTo-Json -Depth 8 | Set-Content (Get-KitPath param-state); $w3 = Test-KitWake
"wake:$w1|$w3|$(@(Read-KitLog params (Get-Date).AddHours(-1) | Where-Object { $_.event -eq 'trig' -and $_.why -eq 'reboot' }).Count)"
# registry: a config key's default, a kit.local.json pin, an unknown key
"reg:$(Get-KitParam 'supervise.stuckMinutes'):$(Get-KitParam 'logs.keepDays' $null signals):$([int](Get-KitParam 'no.such.key')):$((Get-KitParamSpec 'net.probePort').how):$(Get-KitParam 'supervise.ramCleanupPct')"
# K99 (retro 2026-11-20): the tidy and storage literals are registry keys with their old values
"k99:$((@('tidy.windowDays', 'tidy.regressionSimilarity', 'tidy.judgeMinutes', 'storage.dbDownRetryMinutes', 'storage.dbFastMinutes', 'storage.dbSlowMinutes', 'storage.rescueEveryMinutes', 'storage.topCacheMinutes', 'gate.heapMinGB', 'flow.gitTimeoutSec') | ForEach-Object { Get-KitParam $_ }) -join ',')"
# load tags and wake on an observation
$t = [datetime]'2026-03-01T08:00'; $env:KIT_NOW = $t.ToString('o')
@{ load = @{ at = (Get-Date).ToString('o'); availGB = 9.5; cpu = 91; agents = 2 } } | ConvertTo-Json | Set-Content (Get-KitPath supervise-state -Create)
$s = Read-KitParams; $s.wakeAt = $t.AddMinutes(-5).ToString('o'); $s | ConvertTo-Json -Depth 8 | Set-Content (Get-KitPath param-state); $script:KitParamMemo.Clear()
Add-KitParamObs idle.graceMinutes 12 '' ok 10; $o = @(Read-KitLog params $t.AddDays(-1) | Where-Object event -eq obs)[-1]
"tags:$($o.lb):$($o.load.cpu):$($o.wake):$([bool]$o.host)"; Remove-Item (Get-KitPath audit), (Get-KitPath param-state) -Recurse -Force   # the learner below starts clean (no real-clock lines)
# raw observations 14 d, older ones in hourly sketches (2%), those past 90 d go
$e = @{ obs = @() }; foreach ($d in 100, 50, 20, 3) { Update-KitParamWindow $e $t @($t.AddDays(-$d).ToString('o'), 10.0, 'ok', 2.0, 'calm') }
$h = @(Get-KitParamHistory $e); "win:$(@($e.obs).Count):$($e.hr.Count):$($h.Count):$([math]::Abs($h[0][1] - 10) -lt 0.2):$($h[0][3])"
# trigger queue: a deploy trigger waits for the key's cadence minimum since its last evaluation, then one pass takes it
function F($v, $n, $h) { for ($i = 0; $i -lt $n; $i++) { $env:KIT_NOW = $t.AddHours($h + $i).ToString('o'); Add-KitParamObs gate.waitMinutes $v w ok 90 } }
function Ln($m) { $env:KIT_NOW = $t.AddMinutes($m).ToString('o'); $script:KitParamMemo.Clear(); $null = Invoke-ParamLearn }
F 30 6 1; Ln 420; $env:KIT_NOW = $t.AddMinutes(425).ToString('o'); Add-KitParamTrigger deploy; Ln 430; $q1 = @((Read-KitParams).queue['gate.waitMinutes|w'].why) -join ','
Ln 440; $p = Read-KitParams; "queue:${q1}:$([bool]$p.queue['gate.waitMinutes|w']):$($p.byKey['gate.waitMinutes']['w'].cad.lastTrig -match '^deploy '):$($p.byKey['gate.waitMinutes']['w'].byLoad.busy.n)"
$sh = (Invoke-KitParamVerb show gate.waitMinutes) -join ' '; $all = @(Invoke-KitParamVerb show)
"show:$($sh -match 'cadence 15 min, due \d\d-\d\d \d\d:\d\d, trigger deploy; p90 by load: busy 30'):$($all -contains '| Trigger | Effect |'):$(@($all -match '^supervise\.stuckMinutes: 20 \(default; collecting: quantile .*src=elapsed.*, window 14 d, clamp 5\.\.80\)').Count)"
$null = Invoke-KitParamVerb pin idle.graceMinutes 9; "changes:$((Get-KitParamChanges $t) -join '|')"
# a stable key (cadence 1 d) with a fail trigger: evaluated after 15 min, not a day; a frozen key's trigger drains
$s = Read-KitParams; $e = $s.byKey['gate.waitMinutes']['w']; $e.cad = @{ min = 1440; stable = 0; due = $t.AddDays(3).ToString('o') }; $e.evalAt = $t.AddMinutes(440).ToString('o')
$s.byKey['gate.waitMinutes']['z'] = @{ d = 90; obs = @(); since = $t.ToString('o'); frozen = $t.AddYears(1).ToString('o') }; $s | ConvertTo-Json -Depth 8 -Compress | Set-Content (Get-KitPath param-state)
$env:KIT_NOW = $t.AddMinutes(470).ToString('o'); Add-KitParamObs gate.waitMinutes 400 w short 90; Add-KitParamTrigger wake gate.waitMinutes z; Ln 480; $p = Read-KitParams
"urgent:$($p.byKey['gate.waitMinutes']['w'].evalAt -eq $t.AddMinutes(480).ToString('o')):$($p.byKey['gate.waitMinutes']['w'].cad.min):$($p.queue.Count)"
# a stale cursor (10 d) restarts 24 h back: the row of 30 h ago stays unread, the cursor lands on the row of 1 h ago
$env:KIT_NOW = $t.AddDays(10).ToString('o'); $s = Read-KitParams; $s.cursor = $t.ToString('o'); $s.lastPass = $null; $s | ConvertTo-Json -Depth 8 -Compress | Set-Content (Get-KitPath param-state); $ob = @((Read-KitParams).byKey['gate.waitMinutes']['w'].obs).Count
foreach ($ago in 30, 1) { $env:KIT_NOW = $t.AddDays(10).AddHours(-$ago).ToString('o'); Add-KitParamObs gate.waitMinutes 40 w ok 90 }
$env:KIT_NOW = $t.AddDays(10).ToString('o'); $script:KitParamMemo.Clear(); $null = Invoke-ParamLearn; $cu = [datetime](Read-KitParams).cursor
"cursor:$([math]::Round(($t.AddDays(10) - $cu).TotalHours, 1)):$(@((Read-KitParams).byKey['gate.waitMinutes']['w'].obs).Count - $ob)"
# a cursor 2 h back reads the row of 1 h ago (UTC row time against a local cursor lost the first 5.5 h on IST); -MaxRows 2 takes 2 of 3 rows, the next pass the third
$d12 = $t.AddDays(12); $s = Read-KitParams; $s.cursor = $d12.AddHours(-4).ToString('o'); $s | ConvertTo-Json -Depth 8 -Compress | Set-Content (Get-KitPath param-state); $ob = @((Read-KitParams).byKey['gate.waitMinutes']['w'].obs).Count
foreach ($ago in 3, 2, 1) { $env:KIT_NOW = $d12.AddHours(-$ago).ToString('o'); Add-KitParamObs gate.waitMinutes 40 w ok 90 }
$env:KIT_NOW = $d12.ToString('o'); $script:KitParamMemo.Clear(); $null = Invoke-ParamLearn -MaxRows 2; $p1 = Read-KitParams; $c1 = [math]::Round(($d12 - [datetime]$p1.cursor).TotalHours, 1); $o1 = @($p1.byKey['gate.waitMinutes']['w'].obs).Count - $ob
$script:KitParamMemo.Clear(); $null = Invoke-ParamLearn -MaxRows 2; $p2 = Read-KitParams
"cap:$($c1):$($o1):$([math]::Round(($d12 - [datetime]$p2.cursor).TotalHours, 1)):$(@($p2.byKey['gate.waitMinutes']['w'].obs).Count - $ob)"
# rule-data-driven (owner 2026-12-01): an owner cap holds at once, a counter learns from its 7 d window only, a structural key never
# shrinks on under 60 d of data; each change logs the data it used
$n1 = $t.AddDays(40); $s = Read-KitParams; $s.byKey = @{ 'budget.stepHours' = @{ _ = @{ d = 2; obs = @(); since = $t.ToString('o'); rec = 4; live = $true } } }; $s.queue = @{}; $s.cursor = $null; $s.lastPass = $null
# a registry text that only gains tier= / src= keeps the learned value; 70 d of daily data lets a structural key shrink
$s.byKey['gate.kindGB.rust'] = @{ _ = @{ d = 4; obs = @(); since = $t.ToString('o'); rec = 5; value = 5; live = $true; spec = 'peak k=1.15 default=4 unit=GB' } }
$en = @{ obs = @(); d = 3; since = $t.ToString('o'); fresh = 9; spec = (Get-KitParamSpec 'gate.kindGB.native').spec }; foreach ($dd in 70..1) { Update-KitParamWindow $en $n1 @($n1.AddDays(-$dd).ToString('o'), 1.0, 'ok', 1.0, 'calm') }; $s.byKey['gate.kindGB.native'] = @{ _ = $en }
$s | ConvertTo-Json -Depth 8 -Compress | Set-Content (Get-KitPath param-state)
foreach ($i in 0..7) { $env:KIT_NOW = $n1.AddDays(-10).AddHours($i).ToString('o'); Add-KitParamObs scriptFaults.minHits 9 '' ok 3; $env:KIT_NOW = $n1.AddHours(-$i - 1).ToString('o'); Add-KitParamObs gate.kindGB.go 0.5 '' ok 2 }
$env:KIT_NOW = $n1.ToString('o'); $script:KitParamMemo.Clear(); $null = Invoke-ParamLearn; $p = Read-KitParams; $ch = @(Read-KitLog params-changes $n1.AddDays(-1) | Where-Object { $_.key -eq 'budget.stepHours' })[-1]
$swt = [Diagnostics.Stopwatch]::StartNew(); Add-KitParamElapsed 'flow.gitTimeoutSec' $swt; Add-KitParamElapsed 'setup.httpProbeSec' $swt -Failed
"keep:$($p.byKey['gate.kindGB.rust']['_'].value):$($p.byKey['gate.kindGB.native']['_'].rec):$((Get-KitParamClamp (Get-KitParamSpec 'tidy.groupSimilarity') 0.3) -join '..')"
"el:$(@(Read-KitLog params $n1.AddDays(-1) | Where-Object { $_.key -in 'flow.gitTimeoutSec', 'setup.httpProbeSec' } | ForEach-Object { "$($_.key)/$($_.r)" }) -join ',')"
"rdd:$($p.byKey['budget.stepHours']['_'].value):$((Get-KitParamClamp (Get-KitParamSpec 'budget.stepHours') 2) -join '..'):$($null -eq $p.byKey['scriptFaults.minHits']['_'].n):$($p.byKey['gate.kindGB.go']['_'].note -like 'structural: * d of data < its 60 d window*'):$($null -eq $p.byKey['gate.kindGB.go']['_'].rec):$($ch.data.win)/$($ch.data.src)/$($ch.data.clamp -join '..')"
'@ @((Lib))
Expect "params: rule-data-driven: an owner cap is a hard maximum, a 7 d counter window, no structural shrink on a short window, a change logs its data ($(@($pr -match '^rdd:')))" ($pr -contains 'rdd:2:0.5..2:True:True:True:14/elapsed/0.5..2')
Expect "params: a label-only registry change keeps learned values; a full 60 d window shrinks a structural key; a share clamps at 1 ($(@($pr -match '^keep:')))" ($pr -contains 'keep:5:2.7:0.075..1')
Expect "params: a guarded call's duration is its param's observation; a fast failure is none ($(@($pr -match '^el:')))" ($pr -contains 'el:flow.gitTimeoutSec/ok')
Expect "params: owner decision 3: old lines roll into logs-summary once (month, counts, facts, span), retired stay, raw for logs.keepDays; an appender's handle neither blocks nor loses a line ($(@($pr -match '^trim:') -join ' '))" ($pr -contains 'trim:2:kept,new,late:1:signals:2026-03:2:2:2x old a:30:True')
Expect 'params: the gap since the last retro is a logs.keepDays observation (each trim); a reboot is one trigger' ($pr -contains 'look:2' -and $pr -contains 'wake:|reboot|1')
Expect 'params: the registry gives config defaults; kit.local.json pins; an unknown key is null' ($pr -contains 'reg:20:30:0:config:85')
Expect "params: K99 tidy / storage keys keep the old literals ($(@($pr -like 'k99:*')))" ($pr -contains 'k99:14,0.4,3,5,5,15,10,5,4,20')
Expect "params: an observation carries load (busy at cpu 91), host and minutes since a wake ($(@($pr -match '^tags:') -join ' '))" ($pr -contains 'tags:busy:91:5:True')
Expect "params: raw 14 d, hourly sketches within 2%, past 90 d gone ($(@($pr -match '^win:') -join ' '))" ($pr -contains 'win:1:2:2:True:2')
Expect "params: a deploy trigger is queued until the cadence minimum passed, then evaluated; p90 per load bucket ($(@($pr -match '^queue:') -join ' '))" ($pr -contains 'queue:deploy:False:True:6')
Expect "params: show has cadence, due, trigger, state and the What-learns-when table ($(@($pr -match '^show:') -join ' '))" ($pr -contains 'show:True:True:1')
Expect "params: an urgent trigger on a key with a 1 d cadence is evaluated within 15 min; a frozen key's trigger drains ($(@($pr -match '^urgent:') -join ' '))" ($pr -contains 'urgent:True:15:0')
Expect "params: a cursor older than 24 h restarts 24 h back, on the newest row read, not stuck on a backlog ($(@($pr -match '^cursor:') -join ' '))" ($pr -contains 'cursor:1:1')
Expect "params: a pass reads at most -MaxRows rows (cursor on the last), the next pass the rest; UTC rows against a local cursor lose none ($(@($pr -match '^cap:') -join ' '))" ($pr -contains 'cap:2:2:1:3')
Expect "params: a pin is a params-changes line; Settings since a time ($(@($pr -match '^changes:') -join ' '))" (@($pr -match '^changes:SETTINGS: idle\.graceMinutes \[_\] default -> 9 \(pin by').Count -eq 1)
# supervise sweep: costs (EWMA) and starved sections; a slow -Background verb runs detached, its last result next sweep
$bs = Join-Path (Kd) 'bg.ps1'; '"bg-out$($args -join '' '' -replace ''[^ -~]'', ''?'')"; Start-Sleep -Milliseconds 300' | Set-Content $bs
$sr = Invoke-PsTest sweep @'
. $args[0]; $st = @{ sweep = @{ v = 2; cost = @{ a = 10; b = 1; c = 5 }; starved = @('c') } }; $n0 = Get-Date
$sw = New-KitSweep $n0.AddSeconds(12) $st
"sweep:$(Test-KitSweep $sw a $n0)$(Test-KitSweep $sw b $n0)$(Test-KitSweep $sw c $n0.AddSeconds(2))$(Test-KitSweep $sw d $n0.AddSeconds(13))"
Complete-KitSweep $sw $st $n0.AddSeconds(14); "sweep2:$($st.sweep.starved -join ','):$($st.sweep.cost.b):$($st.sweep.cost.c)"
$sw = New-KitSweep (Get-Date).AddSeconds(30) @{ sweep = @{ v = 2; cost = @{ bgx = 50 } } }
$i1 = @(Invoke-KitSweepCall $sw quick $args[1] @() -Background); $b1 = @(Invoke-KitSweepCall $sw bgx $args[1] @('-X', "a'$([char]0x2019)b") -Background)
$wait = { param($wn = 'bgx') $r = Get-Content (Join-Path (Get-KitPath background) "$wn.json") -Raw | ConvertFrom-Json; for ($i = 0; $i -lt 150 -and (Test-KitPid $r.pid $r.start); $i++) { Start-Sleep -Milliseconds 100 } }
& $wait; $b2 = @(Invoke-KitSweepCall $sw bgx $args[1] @('-X', "a'$([char]0x2019)b") -Background); & $wait
$dq = foreach ($r in 1, 2) { @(Invoke-KitSweepCall $sw dq $args[1] @() -Detached).Count; & $wait dq }
"bg:$($dq -join '')$($sw.cost.dq -gt 0)$($i1 -join ','):$($sw.cost.quick -gt 0):$($b1.Count):$($b2 -join ','):$($sw.cost.bgx -lt 50)"
foreach ($r in 1, 2) { $null = Invoke-KitSweepCall $sw dqn $args[1] @() -Detached -Job dqjob; & $wait dqjob }   # the cost goes to the call's name, never one key per job (MR list)
"mode:$(((Get-KitSweepMode 'report', '-Run', 'w1'), (Get-KitSweepMode 'scope'), (Get-KitSweepMode 'tracker', 'statuses', 'a'), (Get-KitSweepMode 'track', 'run'), (Get-KitSweepMode 'tracker', 'view')) -join ','):$($sw.cost.dqn -gt 0 -and -not $sw.cost.ContainsKey('dqjob')):$((New-KitSweep $n0 @{ sweep = @{ v = 2; cost = @{ 'q.ps1 deployed -Mrs a!1' = 9; 'q.ps1 deployed -Mrs' = 4 } } }).cost.Keys -join ',')"
$s2 = New-KitSweep $n0.AddSeconds(-6) @{ sweep = @{ v = 2; cost = @{ s = 10; q = 0.5 }; starved = @('s', 'q') } }; "starved:$(Test-KitSweep $s2 s $n0)$(Test-KitSweep $s2 q $n0)"
$s6 = New-KitSweep $n0.AddSeconds(-60) @{ sweep = @{ v = 2; cost = @{ 'tracker checks' = 50; y = 1 } } }; "always:$(Test-KitSweep $s6 'tracker checks' $n0)$(Test-KitSweep $s6 y $n0)"
$s3 = New-KitSweep $n0.AddSeconds(60) @{}; $null = Test-KitSweep $s3 a $n0; Start-KitSweepPhase $s3 hook $n0.AddSeconds(2); $null = Test-KitSweep $s3 b $n0.AddSeconds(7); $st3 = @{}
$s4 = New-KitSweep $n0.AddSeconds(20) @{ sweep = @{ v = 2; cost = @{ big = 30; x = 4 }; starved = @('big') } }; "hold:$(Test-KitSweep $s4 x $n0):$((New-KitSweep $n0 @{ sweep = @{ cost = @{ old = 99 } } }).cost.Count)"
$s5 = New-KitSweep $n0.AddSeconds(20) @{ sweep = @{ v = 2; cost = @{}; last = @{ 'deploy checks' = "$($n0.AddMinutes(-5))"; cleanup = "$($n0.AddMinutes(-40))" } } }; $st5 = @{}
"due:$(Test-KitSweep $s5 'deploy checks' $n0)$(Test-KitSweep $s5 cleanup $n0)$(Test-KitSweep $s5 cleanup $n0):$($s5.skipped.Count):$($null = Complete-KitSweep $s5 $st5 $n0.AddSeconds(1); [datetime]$st5.sweep.last.cleanup -gt $n0)"
$top = Complete-KitSweep $s3 $st3 $n0.AddSeconds(8); "phase:$($st3.sweep.cost.a):$($st3.sweep.cost.b):$($st3.sweep.cost.ContainsKey('~hook')):$top"
$slg = @(Get-Content (Get-KitLogFile calls) | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object event -eq sweep)[-1]; "slog:$($slg.secs.'~hook'):$($slg.secs.a):$($slg.secs.b)"
$TkHide = if ($IsWindows) { @{ WindowStyle = 'Hidden' } } else { @{} }; $hp = Start-Process pwsh -ArgumentList '-NoProfile', '-Command', 'Start-Sleep 60' -PassThru @TkHide; $hb = Join-Path (Get-KitPath background) 'hung.json'
@{ pid = $hp.Id; start = (Get-KitPidStart $hp.Id); at = (Get-Date).AddHours(-2).ToString('o') } | ConvertTo-Json | Set-Content $hb
$hu = @(Invoke-KitBackground hung $args[1] @() $null 5); $null = $hp.WaitForExit(5000)
$ce = Join-Path (Split-Path $args[1]) 'ce.ps1'; '[Console]::Error.WriteLine("boom: no tracker"); exit 1' | Set-Content $ce; $null = Invoke-KitBackground crash $ce @(); & $wait crash
$cr = @(Invoke-KitBackground crash $ce @()); "hung:$($hu[0] -match '^WATCH background hung hung 120 min: stopped')$($hp.HasExited):$($cr[0] -eq 'WATCH background crash failed: boom: no tracker')"
& $wait; & $wait crash; Start-Sleep -Seconds 2
'@ @((Lib), $bs)
Expect "sweep: a section runs when its cost fits the time left after starved ones; starved first; costs EWMA; skipped = next starved ($(@($sr -match '^sweep') -join ' '))" ($sr -contains 'sweep:FalseTrueTrueFalse' -and $sr -contains 'sweep2:a,d:1.3:6.8')
Expect "sweep: a verb runs inline (cost learned); over half the time left with -Background, or cheap with -Detached: the last result, a fresh detached run, args intact, smart quotes too ($(@($sr -match '^bg:') -join ' '))" ($sr -contains "bg:01Truebg-out:True:0:bg-out-X a'?b:True")
Expect "sweep: report -Run, scope, tracker statuses run detached, track run in the background, the rest inline; a detached cost keys on the call, old job keys dropped ($(@($sr -match '^mode:') -join ' '))" ($sr -contains 'mode:detached,detached,detached,background,inline:True:q.ps1 deployed -Mrs')
Expect "sweep: tracker checks (promotion) run past the deadline; a starved section runs up to 10 s past it if min(cost, 5) s fit; a hung background run is stopped; a crashed one (console stderr) is a WATCH line ($(@($sr -match '^(starved|hung|always):') -join ' '))" ($sr -contains 'starved:FalseTrue' -and $sr -contains 'always:TrueFalse' -and $sr -contains 'hung:TrueTrue:True')
Expect "sweep: an ungated phase is no section's cost, named in slowest and the calls log sweep line; starved hold at most half; pre-v2 costs relearn ($(@($sr -match '^(phase|hold|slog):') -join ' '))" ($sr -contains 'phase:2:1:False:slowest: ~hook 5.0 s, a 2.0 s, b 1.0 s' -and $sr -contains 'hold:True:0' -and $sr -contains 'slog:5:2:1')
Expect "sweep: inside its sectionMinutes not due (no skip); due: runs (twice in a round too), stamped ($(@($sr -match '^due:') -join ' '))" ($sr -contains 'due:FalseTrueTrue:0:True')
# net: after a timeout the next call waits x1.5 (that call only); hang retries within 10% of calls (>= 1 a minute)
$nr = Invoke-PsTest net @'
. $args[0]; $script:seen = @(); $script:ok = $false; $env:KIT_NET_TIMEOUT_SEC = 40
function Invoke-KitExe($Exe, $A, $T) { $script:seen += $T; [pscustomobject]@{ code = $(if ($script:ok) { 0 } else { -1 }); out = ''; err = ''; timedOut = -not $script:ok } }
$null = Invoke-KitNetExe gh @('x'); $null = Invoke-KitNetExe gh @('x'); $script:ok = $true; $null = Invoke-KitNetExe gh @('x'); $null = Invoke-KitNetExe gh @('x'); "backoff:$($seen -join ',')"
Remove-Item (Get-KitPath net-budget) -ErrorAction SilentlyContinue; '999999' | Set-Content "$(Get-KitPath net-budget).lock"; 1..24 | ForEach-Object { $null = Add-KitNetCount }
"budget:$(@(1..4 | ForEach-Object { Add-KitNetCount -Retry -Check }) -join ','):$(Test-KitLockHeld (Get-KitPath net-budget))"
$script:ok = $false; $r = Invoke-KitRetry { Invoke-KitNetExe gh @('x') } 3; "spent:$($r.err -match 'hang retry budget spent')"
$env:KIT_NET_TIMEOUT_SEC = ''; $env:KIT_PARAM_NET_TIMEOUTSEC = 30; $null = Invoke-KitNetExe gh @('x'); $null = Invoke-KitNetExe gh @('x')
"tobs:$(@(Read-KitLog params (Get-Date).AddHours(-1) | Where-Object { $_.key -eq 'net.timeoutSec' -and $_.r -eq 'timeout' } | ForEach-Object v) -join ',')|$($seen[-2..-1] -join ',')"
$root = Join-Path (Get-KitPath cache -Create) 'tx'; New-Item -ItemType Directory -Force "$root/s1/subagents", "$root/s2" | Out-Null; 'x' | Set-Content "$root/s1/subagents/a.jsonl"
function Invoke-KitAdapter { [pscustomobject]@{ dir = $root; filter = '*.jsonl' } }
$n1 = @(Get-KitLiveTranscripts (Get-Date) 10).Count; New-Item -ItemType Directory -Force "$root/s2/subagents" | Out-Null; 'x' | Set-Content "$root/s2/subagents/b.jsonl"; $n2 = @(Get-KitLiveTranscripts (Get-Date) 10).Count
$cf = Get-KitPath transcript-dirs; $c = Get-Content $cf -Raw | ConvertFrom-Json -AsHashtable; $c[$root].at = (Get-Date).AddMinutes(-2).ToString('o'); $c | ConvertTo-Json -Depth 4 | Set-Content $cf
"tx:$n1$n2$(@(Get-KitLiveTranscripts (Get-Date) 10).Count)"
Set-Content "$root/d.jsonl" (@('{"message":{"model":"m1","usage":{"input_tokens":1,"cache_creation_input_tokens":2,"cache_read_input_tokens":3,"output_tokens":4}}}') + @(1..700 | ForEach-Object { '{"x":"' + ('y' * 1000) + '"}' })); "spend2:$((Get-KitSpend "$root/d.jsonl").spend)"; "ss:$((Format-KitSessionStart 'hi' $null) -match '"additionalContext":"hi"')|$(Format-KitSessionStart '' $null)|$(ConvertTo-KitAskPayload @() | ConvertTo-Json -Compress)"
'@ @((Lib))
Expect "net: after a timeout the next call waits x1.5, then back ($(@($nr -match '^backoff:') -join ' '))" ($nr -contains 'backoff:40,60,60,40')
Expect "net: a timeout is observed at the learned value, not the x1.5 back-off ($(@($nr -match '^tobs:') -join ' '))" ($nr -contains 'tobs:30,30|45,45')
Expect "net: hang retries within 10% of the calls of 10 min (>= 1 a minute); a dead writer's count lock is taken (the OS freed it), not held after; spent: the call returns at once ($(@($nr -match '^(budget|spent):') -join ' '))" ($nr -contains 'budget:True,True,True,False:False' -and $nr -contains 'spent:True')
Expect "transcripts: the session folder walk is cached 60 s ($(@($nr -match '^tx:') -join ' ')); spend = the last usage line" ($nr -contains 'tx:112' -and $nr -contains 'spend2:10')
Expect 'SessionStart: additionalContext (empty: nothing); no blocking decision: ids []' ($nr -contains 'ss:True||{"ids":[],"questions":[]}')
# health: the python checks (lint, tools --deploy) run in the background; the next session shows their lines
$hcw = { $r = Read-Json (Join-Path (TkPath $k background) 'health-checks.json'); for ($i = 0; $i -lt 300 -and (& { . (Lib); Test-KitPid $r.pid $r.start }); $i++) { Start-Sleep -Milliseconds 100 } }
'# a' | Set-Content "$k/AGENTS.md"; $hh = Px $O health | Out-String; & $hcw   # a kit folder: lint has lines
$hc = (Get-Content (Join-Path (TkPath $k background) 'health-checks.out') -Raw) -replace '\s+', ' '; $hh2 = Px $O health | Out-String; & $hcw; Remove-Item "$k/AGENTS.md"
Expect "health: the python checks run in the background; the next session shows their lines ($hc)" ($hh -notmatch 'kitbag lint' -and "$hc" -match 'kitbag lint' -and $hh2 -match 'kitbag lint')
# cleanup: tracking.json.migrated goes (owner decision 3)
'{}' | Set-Content "$(TkPath $k tracking -Create).migrated"
$cd = pwsh @np $O cleanup -DryRun -WorktreeRoot (Join-Path (Kd) 'no-wt') 2>&1 | Out-String
Expect 'cleanup: tracking.json.migrated goes' ($cd -match 'tracking\.json\.migrated')
# heartbeat SETTINGS: shown until a heartbeat (-AutoFix) saw them; a manual run does not consume them
$null = pwsh @np $O param pin idle.graceMinutes 8; $sv = foreach ($af in $false, $true, $true) { pwsh @np $O supervise -Json -AutoFix:$af 2>$null | Out-String }
Expect 'supervise: SETTINGS lines until a heartbeat saw them; a manual run leaves them' ($sv[0] -match 'SETTINGS: idle\.graceMinutes' -and $sv[1] -match 'SETTINGS: idle\.graceMinutes' -and $sv[2] -notmatch 'SETTINGS: idle\.graceMinutes')
# the sweep-budget WATCH exists before the acks: in lastFlags (what -Ack matches), hidden once acked
& $J @{ logs = @{ keepDays = 30 }; supervise = @{ briefSeconds = 0 } } "$k/skills/crafty/kit.local.json"; $null = pwsh @np $O supervise -Brief 2>$null
$sbl = @((Read-Json (TkPath $k supervise-state)).lastFlags.what -match '^sweep hit its 0 s budget').Count; $null = pwsh @np $O supervise -Ack 'sweep hit its 0 s budget' -Reason 'test'
$sbs = ". `$args[0]; `$a = (Get-Content (Get-KitPath supervise-state) -Raw | ConvertFrom-Json -AsHashtable).acks; (Select-KitFlags @([pscustomobject]@{ level = 'WATCH'; what = 'sweep hit its 0 s budget: skipped storage' }) `$a (Get-Date)).what"
$sbh = Invoke-PsTest sbh $sbs @($O); $env:KIT_PARAM_SUPERVISE_ACKHIDEHOURS = '0'; $sb0 = Invoke-PsTest sb0 $sbs @($O); $env:KIT_PARAM_SUPERVISE_ACKHIDEHOURS = ''
& $J @{ logs = @{ keepDays = 30 } } "$k/skills/crafty/kit.local.json"
Expect "supervise: -Ack hides sweep-budget WATCH ackHideHours" ($sbl -eq 1 -and "$sbh" -match '^1 acknowledged' -and "$sb0" -match '^sweep hit')
# supervise collision words; -Ack from -Brief cells (wrap spaces, \|, one cell); refs (UNTRACKED MR) kept, a new MR flags
$ac = Invoke-PsTest ack @'
. $args[0]; "cx:$(Test-KitCollision 'H6a overwrote MR !8543 description with another agent''s body file from /tmp; halted the push')$(Test-KitCollision 'Halted: another agent is editing the same worktree')"
$n = Get-Date; $a = @{}; foreach ($t in 'mvn- test\|j- c/ api failed 4 times', 'datay-R1 (datay) (R1)') { $a[(Get-KitFlagKey $t)] = @{ at = "$n" } }
$fl = @{ level = 'W'; what = "builds 'mvn-test|j-c/api' failed 3 times"; kind = 'B'; problem = 'mvn-test|j-c/api failed 3 times' }, @{ level = 'A'; what = 'STUCK datay-R1 (datay) (R1): no progress' }, @{ level = 'W'; what = 'STUCK revy-7 (revy) (): no progress' }
"cells:$(@(Select-KitFlags @($fl | ForEach-Object { [pscustomobject]$_ }) $a $n).what -join '|')"
$f = Get-KitPath supervise-state -Create; @{ lastFlags = @(@{ what = 'x'; kind = 'UNTRACKED MR'; who = 'someone1'; refs = 'web!1', 'web!2' }) } | ConvertTo-Json -Depth 5 | Set-Content $f
$o = "$(Invoke-Supervise -Ack 'UNTRACKED MR | someone1')"; $s = Get-Content $f -Raw | ConvertFrom-Json -AsHashtable
$s.untrackedMrs = @{ user = 'u'; repos = @{ web = @{ at = "$n"; mrs = @(1..3 | ForEach-Object { @{ repo = 'web'; iid = "$_"; author = 'u'; merged_at = $n.ToUniversalTime().ToString('o') } }) } } }
"refs:$(@($s.known.Keys | Sort-Object) -join ',')|$($s.acks.Count)|$($o -match 'known from now on' -and $o -match 'hides 1')|$((Get-KitUntrackedMrFlag $s $n).problem)"
'@ @($O)
Expect "supervise: a fix report naming another agent: no collision; -Ack: a cell matches, UNTRACKED MR keeps its MRs ($($ac -join ' // '))" ($ac -contains 'cx:FalseTrue' -and $ac -contains 'cells:STUCK revy-7 (revy) (): no progress|2 acknowledged flag(s) hidden (supervise -Ack, 24 h)' -and $ac -contains 'refs:web!1,web!2|0|True|web!3 merged, no task')
# kitbag lint: PARAM-UNREG, PARAM-DEFAULT; tunable literals over the _literals baseline WARN; --ratchet records, then only lowers
'$x = Get-KitParam ''supervise.stuckMinutes'' 25; $y = Get-KitParam ''no.key''; Start-Sleep 5' | Set-Content "$k/a.ps1"
$pl = @'
import sys; sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb
class K: pass
k = K(); k.dir = sys.argv[1]; k.files = ['a.ps1', 'b.py', 'c.mjs']
k.texts = {'a.ps1': open(k.dir + '/a.ps1').read(), 'b.py': 'import time\ntime.sleep(30)\nrun(x, timeout=90)\n', 'c.mjs': 'const waitMs = 5000\n'}
out = []; kb.params_lint(k, lambda c, w, m: out.append(c + ' ' + w)); print('lint:' + '|'.join(sorted(out)))
print('warn:' + '|'.join(f'{w} {m.split(",")[0]}' for c, w, m in kb.literal_warns(k)))
print('ratchet:' + str(len(kb.literal_warns(k, True))))
k.texts['b.py'] += 'time.sleep(9)\n'; print('again:' + '|'.join(w for c, w, m in kb.literal_warns(k)))
import json; p = k.dir + '/' + kb.PARAMS_JSON; r = json.load(open(p, encoding='utf-8')); r['_literals'] = {}; json.dump(r, open(p, 'w', encoding='utf-8'))
print('zero:' + str(len(kb.literal_warns(k, True))))
r['params'].update({'x.waitSec': 'config default=5 unit=s', 'y.port': 'config tier=behaviour default=1', 'z.n': 'quantile tier=counter default=3'}); json.dump(r, open(p, 'w', encoding='utf-8'))
out = []; kb.params_lint(k, lambda c, w, m: out.append(c + ' ' + m.split(':')[0])); print('norule:' + '|'.join(sorted(o for o in out if 'NORULE' in o)) + ':' + str(len(kb.nosrc_warns(k))))
[r['params'].pop(x) for x in ('x.waitSec', 'y.port', 'z.n')]; json.dump(r, open(p, 'w', encoding='utf-8'))   # later checks see the kit's own keys
open(kb.kit_path('param-state', True), 'w').write('{"byKey": {"supervise.stuckMinutes": {"_": {"value": 7}}}, "pins": {"idle.graceMinutes|": {"value": 9}}}')
kb.run([sys.executable, '-c', 'pass'], param='audit.authTimeoutSec'); kb.run([sys.executable, '-c', 'exit(3)'], param='audit.probeTimeoutSec'); kb.run(f'"{sys.executable}" -c pass', param='reports.commandTimeoutSec', shell=True)
print('pyobs:' + ','.join(sorted(json.loads(x).get('key') for x in open(kb.log_file('params'), encoding='utf-8') if 'audit.' in x or 'reports.' in x)))
print('read:' + ','.join(str(kb.kit_param(x)) for x in ('supervise.stuckMinutes', 'idle.graceMinutes', 'flow.gitTimeoutSec')))
'@
$rj = "$k/skills/bossy/params.registry.json"; $rg = Get-Content $rj -Raw | ConvertFrom-Json -AsHashtable; $rg.Remove('_literals'); Undo-TestKitLink $rj; $rg | ConvertTo-Json -Depth 5 | Set-Content $rj   # no baseline yet
$plf = Join-Path (Kd) 'pl.py'; Set-Content $plf $pl; $lr = @(& $py -X utf8 $plf $k 2>&1 | ForEach-Object { "$_" })
Expect "lint: an unregistered key, a literal other than the registry default ($(@($lr -match '^lint:') -join ' '))" ($lr -contains 'lint:PARAM-DEFAULT a.ps1:1|PARAM-UNREG a.ps1:1')
Expect "lint: tunable literals WARN over the baseline; --ratchet records them; a new one warns again ($(@($lr -match '^(warn|ratchet|again):') -join ' '))" ($lr -contains 'warn:a.ps1 1 tunable literal(s)|b.py 2 tunable literal(s)|c.mjs 1 tunable literal(s)' -and $lr -contains 'ratchet:0' -and $lr -contains 'again:b.py' -and $lr -contains 'zero:3')
$nr = node --input-type=module -e "import { kitParam } from '$("$k/skills/crafty/kit-config.mjs" -replace '\\', '/' -replace '^([A-Za-z]):', 'file:///$1:')'; console.log([kitParam('$($k -replace '\\', '/')', 'supervise.stuckMinutes'), kitParam('$($k -replace '\\', '/')', 'idle.graceMinutes')].join(','))" 2>&1
Remove-Item "$k/.state/params.json" -ErrorAction SilentlyContinue   # later checks start without these values
Expect "lint PARAM-NORULE: a numeric config key without tier=behaviour, a learned one without src; learned values and pins reach python and node readers ($(@($lr -match '^(norule|read):')) node $nr)" ($lr -contains 'norule:PARAM-NORULE x.waitSec|PARAM-NORULE z.n:1' -and $lr -contains 'read:7.0,9.0,20.0' -and $lr -contains 'pyobs:audit.authTimeoutSec,reports.commandTimeoutSec' -and "$nr" -eq '7,9')
$qr = Join-Path (Kd) 'qg'; foreach ($x in 'A1', 'B1') { $null = New-Item -ItemType Directory -Force "$qr/r1/$x", "$qr/r0"; '{}' | Set-Content "$qr/r1/$x/results.json" }; 'r' | Set-Content "$qr/r1/A1/report.md"
$qg = pwsh -NoProfile -Command ". '$O'; Get-KitQaRunGap '$qr/r1'; Get-KitQaRunGap '$qr/r0'"
Expect "tidy digest: QA reports are per item; the items without one named, an empty run said ($qg)" ("$qg" -eq ', no report: B1 , no item tested')
# track lag: t2 held (its HOLD, INFO), t4 held with an older cached LAG, t3 not held = LAG (supervise ACT)
$lg = Invoke-PsTest 'track-lag' @'
. $args[0]; $KitConf.GitlabGroup = 'g'; $global:st = @{ t1 = 'Open'; t2 = 'for review'; t3 = 'for review'; t4 = 'for review' }
Register-KitAdapter 'tracker' 'fake' @{ view = { param($a) [pscustomobject]@{ id = $a.id; name = 'n'; status = $global:st[$a.id] } }; status = { param($a) $global:st[$a.id] = $a.status; 'ok' } }; Initialize-KitTracker -Type fake
function Invoke-HostApi($p) { @{ state = $(if ($p -match '/1$') { 'opened' } else { 'merged' }) } }; . $env:KIT_TEST_SHIM
$ago = (Get-Date).AddHours(-2).ToString('s'); Update-KitTracking { param($all) $all.tasks.t1 = @{ task = 't1'; mrs = @('web!1') }; foreach ($i in 2..4) { $all.tasks["t$i"] = @{ task = "t$i"; mrs = @("web!$i"); mergedSeenAt = $ago } }
  $all.tasks.t2.holdPromotion = $all.tasks.t4.holdPromotion = 'agent stopped'; $all.tasks.t4.lagLine = 'LAG t4: cached'; $all.tasks.t4.lagAt = (Get-Date).ToString('s') }
Invoke-Track run -Detail; "t1:$($global:st.t1)"
'@ @($O) | Out-String
Expect 'track: an open MR moves an Open task to review; merged 60+ min = LAG, held = HOLD only' ($lg -match "DONE t1: status 'Open' -> review" -and $lg -match 't1:for review' -and $lg -match "LAG t3: all MRs merged at \d\d:\d\d, status still 'for review'" -and $lg -notmatch 'LAG t[24]' -and $lg -match 'HOLD t2' -and $lg -match 'HOLD t4')
$hl = pwsh -NoProfile -Command ". '$O'; `$s = @{ acts = @('a') }; Add-KitActObs `$s @('a', 'b') (Get-Date); foreach (`$l in 'LAG h: x', 'ATTENTION h: no testing-doc link', 'ATTENTION h: w!1 closed', 'LAG g: x') { Test-KitHeldLine `$l h }"
Expect "supervise: only a NEW ACT (b) paces fast; a held task's LAG / no-doc line dropped, others kept ($hl)" ("$hl" -eq 'b True True False False')
# PARAM-HOT: Get-KitParam builds the small effective copy (no obs); node and python take it while the state is unchanged; a state write rebuilds it
$hs = TkPath $k param-state -Create; $hf = Join-Path (TkPath $k cache -Create) 'params-hot.json'; & $J @{ byKey = @{ 'idle.graceMinutes' = @{ _ = @{ value = 4.6; obs = @(1, 2) } } } } $hs
$hg = pwsh -NoProfile -Command ". '$(Lib)'; Get-KitParam idle.graceMinutes 10"; $hj = Get-Content $hf -Raw
$hn = node --input-type=module -e "import { paramHot } from '$("$k/skills/crafty/kit-config.mjs" -replace '\\', '/' -replace '^([A-Za-z]):', 'file:///$1:')'; console.log(paramHot(process.argv[1], process.argv[2])?.byKey['idle.graceMinutes']._.value)" $hs $hf 2>&1
$hp = & $py -X utf8 -c "import sys; sys.path.insert(0, sys.argv[1]); sys.argv = ['x']; import kitbag as kb; print(((kb.param_hot() or {}).get('byKey') or {}).get('idle.graceMinutes'))" "$k/skills/bossy" 2>&1
& $J @{ byKey = @{ 'idle.graceMinutes' = @{ _ = @{ value = 5.5; obs = @(1, 2) } } } } $hs; $hg2 = pwsh -NoProfile -Command ". '$(Lib)'; Get-KitParam idle.graceMinutes 10"; Remove-Item $hs, $hf -ErrorAction SilentlyContinue
Expect "params PARAM-HOT: readers take the small effective copy, rebuilt on a state write ($hg $hn $hp $hg2)" ("$hg" -eq '4.6' -and $hj -notmatch 'obs' -and "$hn" -eq '4.6' -and "$hp" -match '4\.6' -and "$hg2" -eq '5.5')
# ---- moved here for the per-file test caps: browser.mjs exit release, kitParam, ports (pokey)
if (Use-BrowserKit) {
  $relf = Join-Path (Kd) 'released.txt'
  $res = NodeT exitrel ("const fs = await import('node:fs'), f = process.argv[2]; m.releaseOnExit(async () => fs.appendFileSync(f, 'a')); const off = m.releaseOnExit(async () => fs.appendFileSync(f, 'b')); off()`n" +
    "setTimeout(() => { throw new Error('boom') }, 10)") $relf; $relc = $LASTEXITCODE
  Expect "browser.mjs: an uncaught error runs each open session's done() (not a finished one's), then exits 1 ($relc)" ($relc -eq 1 -and "$res" -match 'boom' -and (Get-Content $relf -Raw) -eq 'a')
  & $J @{ pins = @{ 'net.timeoutSec|gh' = @{ value = 33 } }; byKey = @{ 'idle.graceMinutes' = @{ _ = @{ value = 4.6 } } } } (TkPath $k param-state -Create)
  $ps = pwsh -NoProfile -Command ". '$(Lib)'; Get-KitParam idle.graceMinutes 10; Get-KitParam net.timeoutSec 60 gh; Get-KitParam gate.waitMinutes 90"
  $res = NodeT param "console.log([m.kitParam('idle.graceMinutes', 10), m.kitParam('net.timeoutSec', 60, 'gh'), m.kitParam('gate.waitMinutes', 90)].join(' '))"
  Expect 'browser.mjs kitParam = Get-KitParam' ("$res" -eq ($ps -join ' ') -and "$res" -eq '4.6 33 90')
  $res = NodeT ports @'
import { rmSync, existsSync } from 'node:fs'
const P = m.sessionPort, a = await P('s', 't', 'a'), seen = [], job = (n) => m.withLock('l', async () => { seen.push(n); await new Promise((r) => setTimeout(r, 150)); seen.push(n) })
await Promise.all([job(1), job(2)]); const uniq = new Set([a, await P('s', 't', 'v'), await P('p', 't', 'a')]).size === 3
rmSync(m.kitPath('browser-ports')); console.log(a === await P('s', 't', 'a') && uniq, /^(\d),\1,/.test(seen.join(',')), existsSync(m.kitPath('browser-ports')))
'@
  Expect 'browser.mjs: stable port per user key, locked logins' ("$res" -eq 'true true true')
}
# supervise NO MRS, prior overrides: a stale flag source each
$nm = & { . $O; $s = @(@{ agentId = 'b1'; label = 'build:W2' }, @{ agentId = 'b2'; label = 'local:W2' }); $r1 = @{ mrs = @(); worktrees = @('C:\wt\w2-web'); deferred = @(@{ id = 'T9' }) }
  $rs = @(@{ agentId = 'b1'; result = $r1 }, @{ agentId = 'b2'; result = @{ mrs = @(@{ url = 'u' }) } }); $tk = @{ tasks = @{ T9 = @{ mrs = @('api!4') } } }
  "$(Test-KitNoMrs $s $rs build:W2 $r1 'not done' $tk)|$(Test-KitNoMrs $s @($rs[0]) build:W2 $r1 'not done' $tk)|$(Test-KitNoMrs $s @($rs[0]) build:W2 $r1 'not done' @{ tasks = @{ T9 = @{ mrs = @('web!5') } } })|$(Test-KitNoMrs $s @($rs[0]) build:W2 $r1 'shipped' $tk)|$(Test-KitNoMrs $s @($rs[0]) build:W2 $r1 'not done' @{ tasks = @{ T9 = @{ done = $true; mrs = @('web!5') } } })" }
Expect "NO MRS: only when no later step of its item nor the open task's tracked MR in its repo has MRs ($nm)" ($nm -eq 'False|True|False|False|True')
$wbf = Join-Path (Kd) 'wave7.md'; Set-Content $wbf 'items: P7, P13'; & $J @{ run = 'w7'; args = @{ brief = $wbf; agents = @(@{ id = 'A'; note = 'P21' }) } } (Join-Path (TkPath $k launches -Create) 'self-buildy-w7.json'); & $J @{ run = 'w8'; args = @{ brief = 'w8.md'; agents = @(@{ id = 'B'; note = 'P22' }) } } (Join-Path (TkPath $k launches) 'self-buildy-w8.json')
$pov = pwsh -NoProfile -Command ". '$O'; Update-KitTaskIndex P7 { param(`$x) `$x.prior = [ordered]@{ at = (Get-Date).ToString('o'); validUntil = (Get-Date).AddHours(1).ToString('o'); found = @(@{ kind = 'branch'; ref = 'P7-a'; tagged = `$true }, @{ kind = 'task'; ref = 'P12' }) } }
  Assert-KitPrior P7 '' 'wt x' 'own'; & '$py' -X utf8 '$k/skills/crafty/devtools.py' finish P7 a --override pyown 2>&1 | Out-Null
  foreach (`$st in 'P7', 'P22', 'P23') { Update-KitTaskIndex `$st { param(`$x) `$x.spec = @{ parent = 'PP' } } }
  Write-KitLog calls prior-override @{ task = 'P7'; what = 'mr w'; reason = 'r'; matched = @(@{ kind = 'task'; ref = 'P13' }, @{ kind = 'task'; ref = 'P21' }, @{ kind = 'task'; ref = 'P22' }, @{ kind = 'task'; ref = 'P23' }, @{ kind = 'task'; ref = 'P1' }) }; Write-KitLog calls prior-override @{ task = 'P7'; what = 'mr'; reason = 'r' }; Write-KitLog calls prior-override @{ task = 'P7'; what = 'mr k1'; reason = 'P7 is its own task'; matched = @(@{ kind = 'task'; ref = 'P1' }) }; Write-KitLog calls prior-override @{ task = 'P7'; what = 'mr k2'; reason = 'not P1 (other area)'; matched = @(@{ kind = 'task'; ref = 'P1' }) }; Write-KitLog calls prior-override @{ task = 'P7'; what = 'mr k3'; reason = 'P7 follow-up'; matched = @(@{ kind = 'task'; ref = 'P1' }, @{ kind = 'task'; ref = 'P23' }) }
  @(Read-KitLog calls (Get-Date).AddMinutes(-9) | Where-Object event -eq 'prior-override' | ForEach-Object { @(`$_.matched | Where-Object { `$_ }).Count }) -join ','; '|'; @(Get-KitSuperviseFlagsPrior | ForEach-Object what) -join ';'"
Expect "prior override: the gate's hits are logged; WATCH only for another task's work (no sibling) or no hits known; a reason naming its own task or the hit: none (K46) ($pov)" ("$pov" -match '^2,2,5,0,1,1,2 \|' -and "$pov" -notmatch 'mr k[12]' -and "$pov" -match 'mr k3 P7 \(P7 follow-up\): matches task P1, task P23' -and "$pov" -match 'wt x P7 \(own\): matches task P12' -and "$pov" -match 'finish P7 P7 \(pyown\): matches task P12' -and "$pov" -match 'mr w P7 \(r\): matches task P23, task P1;' -and "$pov" -match 'override: mr P7 \(r\);' -and "$pov" -notmatch 'P13|P21|P22|P7-a')
$kv = pwsh -NoProfile -Command ". '$(Lib)'; function T1 { param([string]`$Mode, [string[]]`$Lanes, [switch]`$Cold) ""`$Mode|`$(`$Lanes -join '+')|`$Cold"" }; `$a = @{ Lanes = 'L1'; Mode = 'None'; Cold = `$true }; & { Invoke-KitVerb T1 `$args } @a"
Expect 'Invoke-KitVerb: splatted Mode=None binds like -Mode None' ("$kv".Trim() -eq 'None|L1|True')
# (cap moves from supervise.tests) bugbrief args and failed checks, cleanup log rotation
$bw = pwsh -NoProfile -Command ". '$O'; foreach (`$c in `$false, `$true) { Get-BugWfArgs b r B1 'T1 C1, C2, C3' 's1; s2; s3' @() `$c 'C:\k' 3>`$null | ConvertTo-Json -Compress -Depth 4 }"
Expect 'bugbrief args: sonnet for 3 checks unless -Complex, kitDir, a placeholder mandate (never a stored one)' ($bw[0] -notmatch 'complex' -and $bw[1] -match '"complex":true' -and $bw[0] -match '"kitDir":"C:/k"' -and $bw[0] -match "owner's words of this request" -and $bw[0] -notmatch 'review|roles')
# bugbrief checks: every package (first text wins an id), no env-data untested check, no gallery row
$fc = pwsh -NoProfile -Command ". '$k/skills/crafty/lib.ps1'; (Get-KitFailedChecks ""## Failed checks``n### T5 — a``n**Saw:** x (cause: env-data)"", ""## Untested checks``n### R1 — d``n**Saw:** none (cause: env-data)``n## Failed checks``n### R2 — o``n**Saw:** wrong | Independent re-test: same"", ""### R2 — o``n**Saw:** old``n## Screens``n### G1 — h (PASS)"").ForEach({ `"`$(`$_.id)=`$(`$_.saw)`" }) -join ','"
Expect "bugbrief: failed checks across packages ($fc)" ($fc -eq 'T5=x (cause: env-data),R2=wrong')
$lp = TkPath $k logs -Create; Set-Content "$lp/k4.log" (1..5000); Set-Content "$lp/k6.log" (1..5001); $hw = [IO.FileStream]::new("$lp/k6.log", 'Open', 'Write', 'ReadWrite')
try { $cd = pwsh @np $O cleanup -DryRun -WorktreeRoot (Join-Path (Kd) 'no') 2>&1 | Out-String } finally { $hw.Dispose() }
Expect 'cleanup: a log over 5000 lines rotates while a writer holds it; 5000 lines stay' ($cd -match 'rotated.*k6\.log' -and $cd -notmatch 'k4')
# track's cleanup after a merge: the learned idle hours (2 h), never 0 (a fresh worktree has no commit = merged: it went)
Expect "track cleanup: -WorktreeIdleHours = cleanup.worktreeIdleHours (default 2 h), never 0" ((Get-Content (Join-Path $src 'skills/bossy/params.registry.json') -Raw) -match '"cleanup\.worktreeIdleHours": "config tier=behaviour default=2 unit=h"' -and (Get-Content (Join-Path $src 'skills/bossy/bossy.ps1') -Raw) -match "'-WorktreeIdleHours', ""\`$\(Get-KitParam cleanup\.worktreeIdleHours\)""")
# steps: the PowerShell and Python resolvers pass the same vectors; lint STEP-UNREG, STEP-UNREAD
$stepVecFile = Join-Path $PSScriptRoot 'steps-vectors.json'
$stepPs = & { . $O; $sv0 = Get-Content $stepVecFile -Raw | ConvertFrom-Json
  @(foreach ($c in $sv0.cases) { $r = Resolve-KitStep $c.key $sv0.registry $c.config $c.ctx; if (@($c.want.PSObject.Properties | Where-Object { "$($r.($_.Name))" -cne "$($_.Value)" }).Count) { $c.name } }) }
$stepPyCode = @'
import json, sys; sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb
v = json.load(open(sys.argv[2], encoding='utf-8'))
print('vec:' + '|'.join(c['name'] for c in v['cases'] if {x: kb.step_resolve(c['key'], v['registry'], c['config'], c['ctx'])[x] for x in c['want']} != c['want']))
class K: pass
k = K(); k.dir = sys.argv[1]; k.files = ['a.ps1']; k.texts = {'a.ps1': "Get-KitStep 'steps.no.such'", 'skills/crafty/adapters/process-gates.ps1': ''}
out = []; kb.steps_lint(k, lambda c, w, m: out.append(c + ' ' + w)); print('lint:' + '|'.join(sorted(set(out))))
sys.path.insert(0, sys.argv[1] + '/skills/crafty'); import devtools as dt
dt.CFG.clear(); dt.CFG.update({'process': {'gates': {'merge': 'builtin:nosuch'}}, 'steps': {'policy': {'merge': 'warn'}}}); w = dt.process_gate('merge', {})
dt.CFG['steps']['policy']['merge'] = 'off'; f = dt.process_gate('merge', {}); dt.CFG['steps']['policy'] = {}; b = dt.process_gate('merge', {})
print(f'gate:{w[0]}|{w[1].startswith("WARN")}|{f[2]}|{b[0]}')
'@
$stepPyFile = Join-Path (Kd) 'steps.py'; Set-Content $stepPyFile $stepPyCode; $stepPy = @(& $py -X utf8 $stepPyFile $k $stepVecFile 2>&1 | ForEach-Object { "$_" })
$gpR = & { . $O; $__cfg = '{"process":{"gates":{"promote":"builtin:nosuch"}},"steps":{"policy":{"promote":"warn"}}}' | ConvertFrom-Json; $w = Test-KitProcessGate promote
  $__cfg.steps.policy.promote = 'off'; $f = Test-KitProcessGate promote; $__cfg.steps.policy.promote = 'block'; $b = Test-KitProcessGate promote; "gate:$($w.ok)|$($w.why -like 'WARN*')|$($f.how)|$($b.ok)" }
Expect "steps.policy.<gate>: warn passes with WARN, off skips, block refuses: PowerShell and Python ($gpR / $($stepPy -match '^gate:'))" ($gpR -eq 'gate:True|True|off|False' -and $stepPy -contains 'gate:True|True|off|False')
$trR = & { . $O; $__cfg = '{"steps":{"tracker":{"review":"off","inTest":"off"}}}' | ConvertFrom-Json; "$(Test-TrackerStatusOff review)|$(Test-TrackerStatusOff inTest)|$(Test-TrackerStatusOff closed)" }
Expect "steps.tracker.<role> off skips the status write; inTest is class c ($trR)" ($trR -eq 'True|False|False')
# settings writer (kitbag_settings.py): set in place (other keys and order kept), a backup, one params-changes line; refusals; byKind; reset
$swKb = Join-Path $k 'skills/bossy/kitbag.py'; $swCf = Join-Path $k 'skills/crafty/kit.local.json'; $swKeys0 = @((Get-Content $swCf -Raw | ConvertFrom-Json).PSObject.Properties.Name)
$swA = & $py -X utf8 $swKb settings set steps.buildy.debate off --why t --layer machine 2>&1; $swB = & $py -X utf8 $swKb settings set steps.buildy.review advisory --layer machine 2>&1; $swBc = $LASTEXITCODE
$swC = & $py -X utf8 $swKb settings set steps.buildy.review advisory --via ui --layer machine 2>&1; $swCc = $LASTEXITCODE; $swD = & $py -X utf8 $swKb settings set steps.buildy.fix.rounds 9 2>&1; $swDc = $LASTEXITCODE
$swE = & $py -X utf8 $swKb settings set steps.buildy.local.rounds 0 --kind doc --layer machine 2>&1; $swJ = Get-Content $swCf -Raw | ConvertFrom-Json
$swF = & $py -X utf8 $swKb settings reset steps.buildy.debate 2>&1; $swJ2 = Get-Content $swCf -Raw | ConvertFrom-Json; $swLog = & { . $O; @(Get-Content (Get-KitPath params-changes) -ErrorAction SilentlyContinue | Where-Object { $_ -match 'steps.buildy' }) }
Expect "settings set / reset: written in place, keys kept, .bak backup, log; class b advisory needs a word (ui = owner), a bad value refused; reset finds the key's layer ($swA | $swB | $swD | $swF)" (
  $swJ.steps.buildy.debate -eq 'off' -and $swJ.steps.buildy.review -eq 'advisory' -and $swBc -eq 0 -and $swCc -eq 2 -and $swDc -eq 1 -and $swJ.steps.byKind.doc.'steps.buildy.local.rounds' -eq 0 -and
  $null -eq $swJ2.steps.buildy.debate -and (@($swKeys0 | Where-Object { $_ -notin @($swJ2.PSObject.Properties.Name) }).Count -eq 0) -and (Test-Path "$swCf.bak") -and $swLog.Count -ge 3)
# settings catalog: facets + controls metadata (STEP-META), filters, default layer; settings open prints a pointer
$spPy = Join-Path (Kd) 'panel.py'; Set-Content $spPy @'
import json, os, sys; sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb
st = kb.plugin('settings'); k = sys.argv[1]; fr = st.facet_rules(k)
print('meta:' + str(len(st.meta_problems(k))))
c = lambda **x: {'key': 'a.b', 'base': 'any', 'default': None, 'modes': None, 'min': None, 'max': None, 'unit': '', 'entry': {}, **x}
cs = [c(base='modes', modes=['on', 'off']), c(base='modes', modes=['a', 'b', 'c']), c(base='modes', modes=list('abcde')), c(base='number', min=0, max=3), c(base='number', unit='min'),
      c(key='net.probePort', base='number'), c(base='number'), c(base='map', default={'x': 1}), c(key='worktreeRoots', base='list', default=['1']), c(base='list', default=['x']),
      c(base='list', default=[{'a': 1}]), c(base='string', default='http://h'), c(base='string', default='{name}Test'), c(key='x.root', base='string', default='D:/x'), c(base='string', default='x'),
      c(base='boolean', default=True), c(base='list', default=[1, 2])]
print('ctl:' + ','.join(st.control_of(x, fr, 'path') for x in cs))
bad = st.facets_of(c(key='zz.unknown'), fr); print('facet:' + '|'.join(bad))
cat = st.catalog(k); print('dup:' + '|'.join(map(str, (len(st.candidates(k)[1]), st._placeholder({'<t>': 2}), 'idle' in cat, cat['qa.seatGB']['default'], cat['idle.graceMinutes']['default'], kb.settings_explain('idle.graceMinutes', k)['value'], kb.settings_explain('deploy.minIntervalHours', k)['value']))))
rs = [{'key': 'q1', 'doc': 'qa thing', 'value': 1, 'audience': 'qa', 'kind': 'step', 'class': 'a', 'layers': ['personal', 'byKind'], 'state': ['changed']},
      {'key': 'd1', 'doc': '', 'value': 2, 'audience': 'dev', 'kind': 'step', 'class': 'b', 'layers': ['default'], 'state': []}]
w = [{'audience': ['qa', 'dev']}, {'audience': ['qa', 'dev'], 'class': ['b']}, {'layer': ['byKind']}, {'q': ['qa thing']}, {'state': ['week']}]
print('match:' + ','.join(''.join(r['key'] for r in rs if st.match(r, x)) for x in w))
print('layer:' + st.default_layer('steps.buildy.debate') + '|' + st.default_layer('gate.waitMinutes') + '|' + st.default_layer('steps.buildy.review'))
rc, msg, old = st.set_setting('steps.buildy.debate', 'always'); print('pers:' + str(rc) + '|' + str(kb.cfg_at(st.raw_layer('personal'), 'steps.buildy.debate')))
print('refuse:' + '|'.join(str(st.set_setting(*a)[0]) for a in (('steps.tracker.inTest', 'off'), ('models.local.token', 'x'), ('net.probePort', 70000), ('gitHost', 3), ('steps.buildy.spec', 'current', None, None, 'org'), ('logs.keepDays', 18250))))
st.write_key(st.layer_file('personal'), 'models.local.token', 'sk-live-x'); print('hide:' + str('sk-live' in st.explain_text('models.local.token')) + '|' + str(st._repo_id('git@h.io:x/y.git') == st._repo_id('https://h.io/x/y')))
print('open:' + str(st.cmd_settings(['open'])) + '|' + str(hasattr(st, 'serve')))
'@
$spOut = @(& $py -X utf8 $spPy $k 2>&1 | ForEach-Object { "$_" })
Expect "settings catalog: every key has facets (STEP-META 0); a control per type; an unmatched key has no audience ($($spOut -match '^(meta|ctl|facet):' -join ' / '))" (
  $spOut -contains 'meta:0' -and $spOut -contains 'ctl:toggle,segmented,dropdown,slider,duration,port,number,map,order,chips,json,url,template,path,text,toggle,range' -and $spOut -contains 'facet:|policy')
Expect "settings: one default per key (a sample map keeps the registry's 1.5), a docs-only example object is no key; explain shows the learned 4.6 ($($spOut -match '^dup:'))" ($spOut -contains 'dup:0|True|False|1.5|10|4.6|4')
Expect "settings catalog: AND across facets, OR within; layer = any layer setting it; default layer personal, machine for a machine key or where it lives ($($spOut -match '^(match|layer|pers):' -join ' / '))" (
  $spOut -contains 'match:q1d1,d1,q1,q1,' -and $spOut -contains 'layer:personal|machine|machine' -and $spOut -contains 'pers:0|always')
Expect "settings set refuses class c, a secret, a bad port, a wrong type, org without an org clone, a param outside floor..ceil; explain hides a secret; remotes compare across URL forms ($($spOut -match '^(refuse|hide):' -join ' / '))" ($spOut -contains 'refuse:1|1|1|1|1|1' -and $spOut -contains 'hide:False|True')
Expect "settings open: one line pointing to the dashboard (the server's URL when up, else how to start it), exit 0 ($($spOut -match '^open:'))" ($spOut -contains 'open:0|False')
Expect "steps: PowerShell and Python resolvers pass every vector (failed: $($stepPs -join ', ') / $($stepPy -match '^vec:'))" (-not $stepPs.Count -and $stepPy -contains 'vec:')
Expect "steps lint: an unregistered read, a registered key no reader names ($($stepPy -match '^lint:'))" ($stepPy -contains 'lint:STEP-UNREAD skills/bossy/steps.registry.json|STEP-UNREG a.ps1:1')
# settings edits (owner 2026-12-01, no server): the page token, a signed edits file written by the page's own JS (File System Access inbox
# with a fake handle, the download fallback), the sweep's apply (layer routing, refusals, unsigned / tampered / stale / replayed files moved aside)
$seDir = Join-Path (Kd) 'se'; $seIn = Join-Path $seDir 'inbox'; $seDl = Join-Path $seDir 'dl'; $null = New-Item -ItemType Directory -Force $seIn, $seDl
$sePy = Join-Path (Kd) 'se.py'; Set-Content $sePy @'
import json, os, sys; sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb
st = kb.plugin('settings'); verb = sys.argv[2]
if verb == 'tok':
    p = st.dash_payload(); print(json.dumps({k: p[k] for k in ('build', 'exp', 'tok', 'inbox')} | {'rows': len(p['rows']), 'learn': next((r.get('rule', '') for r in p['rows'] if r['k'] == 'idle.graceMinutes'), '')}))
else:
    out = st.apply_edits([sys.argv[3], sys.argv[4]], now=float(sys.argv[5]) if len(sys.argv) > 5 else None)
    s = st._edits_state()['keys']
    print('apply:' + '|'.join(f'{l}:{t[:100]}' for l, t in out)); print('pers:' + json.dumps(kb.cfg_at(st.raw_layer('personal'), 'steps.buildy.fix.rounds')))
    print('state:' + ','.join(f'{k}={v["status"]}' for k, v in sorted(s.items()))); print('left:' + ','.join(sorted(os.listdir(sys.argv[3]) + os.listdir(sys.argv[4]))))
'@
$seTok = & $py -X utf8 $sePy $k tok | ConvertFrom-Json
$seNode = Join-Path (Kd) 'se.mjs'; Set-Content $seNode ((& { . $O; Get-KitSettingsEditJs }) + @'

const [,, tokJson, outDir] = process.argv, X = JSON.parse(tokJson), fs = await import('node:fs'), path = await import('node:path')
const store = new Map(), log = [], disk = (n, t) => fs.writeFileSync(path.join(outDir, n), t)
const handle = (name, perm) => ({ name, queryPermission: async () => perm.q, requestPermission: async () => { log.push('ask'); return perm.r },
  getFileHandle: async n => ({ createWritable: async () => { let b = ''; return { write: async t => { b += t }, close: async () => disk(n, b) } } }) })
const win = { crypto: globalThis.crypto, URL: { createObjectURL: () => 'blob:x', revokeObjectURL() {} }, Blob }
const env = h => ({ win: { ...win, showDirectoryPicker: async () => { log.push('pick'); return h } }, data: X, idb: { get: async k => store.get(k), set: async (k, v) => { store.set(k, v) } } })
const ed = [{ key: 'steps.buildy.fix.rounds', value: 3, layer: 'personal' }, { key: 'steps.tracker.inTest', value: 'off', layer: 'personal' }]
const a = await kcSetCore(env(handle('settings-inbox', { q: 'prompt', r: 'granted' }))).save(ed)
const b = await kcSetCore(env(handle('settings-inbox', { q: 'granted', r: 'denied' }))).save([{ key: 'gitHost', value: 'h.example', layer: 'org' }])
const la = log.join(','); store.clear(); let wrong = ''; try { await kcSetCore(env(handle('Downloads', { q: 'granted' }))).save(ed) } catch (e) { wrong = e.message }
let clicked = ''; const doc = { body: { appendChild() {} }, createElement: () => ({ click() { clicked = this.download }, remove() {} }) }
const c = await kcSetCore({ win, doc, data: X, idb: env().idb }).save(ed)
console.log(`js:${a.via}|${b.via}|${la}|${/pick .*settings-inbox/.test(wrong)}|${c.via}|${clicked === c.name}`)
'@)
$seJsOut = @(node $seNode ($seTok | ConvertTo-Json -Compress) $seIn 2>&1 | ForEach-Object { "$_" })
$seFiles = @(Get-ChildItem $seIn -Filter 'kit-settings-edits-*.json'); $seRep = Join-Path (Kd) 'se-replay.json'; Copy-Item -LiteralPath $seFiles[0].FullName $seRep
$seBad = Get-Content $seRep -Raw | ConvertFrom-Json; $seBad.body += ' '; $seBad.id = 'x2'; Set-Content (Join-Path $seDl 'kit-settings-edits-tampered.json') ($seBad | ConvertTo-Json -Compress)
Set-Content (Join-Path $seDl 'kit-settings-edits-unsigned.json') (@{ v = 1; id = 'u'; build = 'b'; exp = 9999999999; tok = 'f' * 64; body = '[]'; sig = 'x' } | ConvertTo-Json -Compress)
Set-Content (Join-Path $seDl 'other.json') '{}'; Set-Content (Join-Path $seDl 'kit-settings-edits-inf.json') '{"v":1,"id":"n","build":"b","exp":1e999,"tok":"x","body":"[]","sig":"x"}'
$seA = @(& $py -X utf8 $sePy $k apply $seIn $seDl 2>&1 | ForEach-Object { "$_" })
Copy-Item -LiteralPath $seRep (Join-Path $seIn 'kit-settings-edits-again.json'); $seR2 = @(& $py -X utf8 $sePy $k apply $seIn $seDl 2>&1 | ForEach-Object { "$_" })
Copy-Item -LiteralPath $seRep (Join-Path $seIn 'kit-settings-edits-late.json'); $seR3 = @(& $py -X utf8 $sePy $k apply $seIn $seDl ([double]$seTok.exp + 60) 2>&1 | ForEach-Object { "$_" })
Expect "settings edits: a replayed file id and a file past its page token's expiry are moved aside ($($seR2 -match '^apply:') / $($seR3 -match '^apply:'))" (($seR2 -match '^apply:') -match 'replayed' -and ($seR3 -match '^apply:') -match 'stale')
Expect "settings edits JS: the inbox handle (asked once, kept, permission re-asked), a wrong folder refused, no API = a download ($($seJsOut -join ' / '))" ($seJsOut -contains 'js:inbox|inbox|pick,ask|true|download|true')
Expect "settings dash: page token for this build, ~24 h, the inbox under .runtime, a learned key's rule shown ($($seTok.rows) rows; $($seTok.learn))" ($seTok.tok.Length -eq 64 -and $seTok.inbox -match 'settings-inbox$' -and $seTok.rows -gt 300 -and $seTok.learn -match 'quantile.*window.*clamp')
Expect "settings edits apply: signed file -> personal layer, class c refused, org without a clone refused, tampered + unsigned moved aside with a WATCH, other files untouched ($($seA -join ' / '))" (
  $seA -contains 'pers:3' -and ($seA -match '^state:') -match 'steps.buildy.fix.rounds=applied' -and ($seA -match '^state:') -match 'steps.tracker.inTest=refused' -and ($seA -match '^state:') -match 'gitHost=refused' -and
  ($seA -match '^apply:') -match 'WATCH:settings edits file kit-settings-edits-tampered.json ignored \(tampered' -and ($seA -match '^apply:') -match 'unsigned' -and ($seA -match '^apply:') -match 'inf.json ignored \(not a settings edits file' -and $seA -contains 'left:other.json')
# map rows + descriptions (owner 2026-12-02): a map = header (entry count) + a row per entry, set / reset as <key>.<entry>; lint STEP-META on descriptions
$mpPy = Join-Path (Kd) 'mp.py'; Set-Content $mpPy @'
import json, sys; sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb
st = kb.plugin('settings'); rs = {r['k']: r for r in st.dash_payload()['rows']}; h, e = rs['budget.estimate'], rs.get('budget.estimate.rechy', {})
print('rows:%s|%s|%s|%s|%s' % (h.get('n') == sum(1 for r in rs.values() if r.get('p') == 'budget.estimate'), e.get('ct'), e.get('v'), 'rechy' in e.get('ds', ''), bool(rs['budget.estimate'].get('ds'))))
print('set:' + '|'.join(str(x[0]) for x in (st.set_setting('budget.estimate.rechy', 'x', layer='personal'), st.set_setting('budget.estimate.rechy', 61000, layer='personal'), st.set_setting('deploy.minIntervalHours.rm', 'abc', layer='personal'))) + '|%s|%d' % (kb.cfg_at(st.raw_layer('personal'), 'budget.estimate.rechy'), len(kb.cfg_at(st.raw_layer('personal'), 'budget.estimate'))))
st.set_setting('budget.estimate.rechy', None, layer='personal', reset=True); print('reset:%s' % kb.cfg_at(st.raw_layer('personal'), 'budget.estimate'))
c = dict(st.catalog()['gate.waitMinutes']); bad = st.desc_problems(dict(c, desc='Gate wait minutes (min)')) + st.desc_problems(dict(c, desc='How long a build waits in the memory gate queue (min)')) + st.desc_problems(dict(c, desc='How long a build waits in the gate; higher or lower changes nothing today (min)'))
print('desc:%d|%s|%d' % (len(bad), ';'.join(b.split(': ', 1)[1][:20] for b in bad), len(st.meta_problems(sys.argv[1]))))
print('learn:%s|%s|%s' % (rs['ask.envFixCycles'].get('lr'), rs['idle.graceMinutes'].get('lr', '')[:40], e.get('lr', '')[:21]))
import os; H, S = 'supervise.heartbeatMinutes', 'supervise.shellStuckMinutes'; ps = kb.kit_path('param-state', create=True); was = open(ps, encoding='utf-8').read() if os.path.isfile(ps) else None
s0 = json.loads(was or '{}'); s0.setdefault('pins', {})[H + '|'] = {'value': 21.0}; s0.setdefault('byKey', {}).setdefault(S, {})['_'] = {'value': 61.0}
open(ps, 'w', encoding='utf-8').write(json.dumps(s0)); r2 = {r['k']: r for r in st.dash_payload()['rows']}
print('live:%s|%s|%s|%s|%s|%s' % (r2[H]['v'], r2[H]['ly'], r2[S]['v'], r2[S]['ly'], r2['qa.seatGB']['v'], kb.settings_explain(H, sys.argv[1])['winner']))
os.remove(ps) if was is None else open(ps, 'w', encoding='utf-8').write(was)
tx = {os.path.relpath(os.path.join(r, f), sys.argv[1]).replace('\\', '/'): open(os.path.join(r, f), encoding='utf-8', errors='replace').read() for r, _, fs in os.walk(sys.argv[1] + '/skills') for f in fs if f.endswith(('.ps1', '.py', '.mjs'))}
print('gdb:%s|%s|%s|%s' % (','.join(x for x in kb.param_unmeasured(texts=tx) if x.split('.')[0] in ('guard', 'data', 'budget') and (x != 'guard.plainMs' or 'skills/crafty/guard_client.mjs' in tx)), 'safety limit' in rs['guard.cmdMaxChars'].get('lr', ''), 'outside limit' in rs['guard.warmSeconds'].get('lr', ''), 'shadow days' in rs['guard.bashParseMs'].get('lr', '')))
'@
$mp = @(& $py -X utf8 $mpPy $k 2>&1 | ForEach-Object { "$_" })
Expect "settings map rows: header counts its entries, an entry row edits as a number with its own description; set refuses a wrong type (a param map's too), writes the whole map with <key>.<entry>, reset back to the default drops it ($($mp -join ' / '))" (
  $mp -contains 'rows:True|number|60000|True|True' -and $mp -contains 'set:1|0|1|61000|8' -and $mp -contains 'reset:None')
Expect "settings dash, explain: a learned key's pin / learned value; a sample map keeps the param default ($($mp -match '^live:'))" (@($mp -match '^live:21(\.0)?\|pinned\|61(\.0)?\|learned\|1\.5\|pinned$').Count -eq 1)
$kr = & { . $O; $P = Get-KitSettingsEditParts ([pscustomobject]@{ rows = @([pscustomobject]@{ k = 'm.x'; n = 2; v = [pscustomobject]@{ a = 1; b = 2 } }, [pscustomobject]@{ k = 'm.x.a'; p = 'm.x'; e = 'a'; v = 1 }, [pscustomobject]@{ k = 'm.x.b'; p = 'm.x'; e = 'b'; v = 2; ds = 'B' }) }) { param($x) "$x" } @([pscustomobject]@{ key = 'm.x'; ctx = 'a' })
  $r = @(Get-KitSettingsKeyRows $P @{ 'm.x.a' = 1 } { param($v) "$v" } { param($x) '' }); "$($r.Count)|$($r[0].hd)|$($r[0].ed)|$($r[0].val)|$($r[1].ek)|$($r[1].ed)|$($r[1].ds)|$($P.json -notmatch '"k":"m.x"')|$([bool]$P.prmK['m.x'])" }
Expect "settings page rows: a map header is not editable and counts its entries, an entry edits as <map>.<entry>, one a learned scope row covers is not repeated, the page JSON has no header ($kr)" ("$kr" -eq '2|True|False|2 entries|m.x.b|True|B|True|False')
Expect "settings how it's learned: a fixed key names its layer, a learned one its method, a learned map's entry its parent's ($($mp -match '^learn:'))" ($mp -contains 'learn:Fixed: set by hand (not learned); now from the kit default|Learned: p95 of measured time between th|Learned: moving avera')
Expect "learn from data (owner 2026-12-03): each guard / data / budget tunable observed or config with a fixed= reason; learned ones shadow first ($($mp -match '^gdb:'))" ($mp -contains 'gdb:|True|True|True')
Expect "settings descriptions: a line that restates the key, a number without a raise / lower effect and a setting that does nothing fail; the kit's own set passes ($($mp -match '^desc:'))" ($mp -match '^desc:4\|' -and ($mp -match '^desc:') -match '\|0$')
# journal (moved from bossy.tests for its cap)
$jr = & { . $O; $s = @(@{ agentId = 'a1'; label = 'build:X1' }, @{ agentId = 'a2'; label = 'build:X1' }, @{ agentId = 'a3'; label = 'review:X1' }, @{ agentId = 'a4'; label = 'test:Q1@2' }, @{ agentId = 'a5'; label = 'test:Q1' }, @{ agentId = 'a6'; label = 'test:Q1' }); (@(Get-JournalRunning $s @('a3')) | ForEach-Object agentId) -join ',' }
Expect 'journal: running = no result, not superseded by a later finished start or a restart of the label' ($jr -eq 'a4,a6')
Remove-TestKit $k
Complete-Tests
