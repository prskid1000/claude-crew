#Requires -Version 7
# Usage: pwsh -NoProfile -File tests/runtimes.tests.ps1 (tests/kit-tests.ps1 runs it). Exit codes: 0 pass · 1 a check failed.
# tests/runtimes.tests.ps1: runtimes (fake isUp / up / down lines on a flag file): lease, start, stop, an owner-started runtime stays,
# needsOwnerClick, the guard's auto lease, supervise -AutoFix on a dead holder; dashboard liveness: run state, Runs band hours and chips,
# disk rows' age, a failed page or stats source, Trends split cells; usage numbers (prices, outcomes, one row per run, host MRs).
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/crafty/adapters/container-tests.ps1', 'skills/crafty/adapters/runtimes.ps1')   # copied into every New-TestKit kit
$k = New-TestKit rt; $D = Join-Path $k 'skills/crafty/crafty.ps1'; $O = Join-Path $k 'skills/bossy/bossy.ps1'
$env:KIT_PARAM_RUNTIMEPROBE_ISUPSEC = '120'   # the fake isUp spawns a pwsh: the guard's 5 s probe timed out under a full parallel run (K76)
$flag = Join-Path (Kd) 'fake.up'; $log = Join-Path (Kd) 'fake.log'
$fake = @{ isUp = "if (Test-Path '$flag') { 'up' }"; up = "New-Item -Force '$flag' | Out-Null; Add-Content '$log' up"
  down = "Remove-Item -Force '$flag'; Add-Content '$log' down"; match = 'fakectl\b|tcx' }   # unanchored: the kit tests it at each command's head
& $J @{ runtimes = @{ fake = $fake } } (Join-Path $k 'skills/crafty/kit.local.json')
function Log { if (Test-Path $log) { @(Get-Content $log) -join ',' } else { '' } }
function Reset { Remove-Item $flag, $log -Force -ErrorAction SilentlyContinue; Remove-Item (TkPath $k runtimes) -Recurse -Force -ErrorAction SilentlyContinue }

$u = pwsh @np $D runtime use -Name fake -Agent a1 2>&1 | Out-String; $s = pwsh @np $D runtime status -Name fake -Json | Out-String | ConvertFrom-Json
Expect "runtimes: use starts a stopped runtime and marks it kit-started ($u)" ((Log) -eq 'up' -and $s[0].startedByKit -and $s[0].running -and $s[0].leases[0].agent -eq 'a1')
$null = pwsh @np $D runtime use -Name fake -Agent a2; $r1 = pwsh @np $D runtime release -Name fake -Agent a1 | Out-String
Expect "runtimes: a release with a lease left keeps it running ($r1)" ((Log) -eq 'up' -and (Test-Path $flag) -and $r1 -match '1 left')
$r2 = pwsh @np $D runtime release -Agent a2 | Out-String; $s2 = Get-Content (Join-Path (TkPath $k runtimes) 'fake.json') -Raw | ConvertFrom-Json
# owner 2026-12-02: a release stopped Docker right before a queued agent needed it; supervise stops it after idle.graceMinutes
Expect "runtimes: the last release keeps a kit-started runtime running, empty since now ($r2)" ((Log) -eq 'up' -and (Test-Path $flag) -and $r2 -match 'kept running, supervise -AutoFix stops it after' -and $s2.emptySince -and $s2.startedByKit)
$svk = pwsh @np $O supervise -AutoFix 2>&1 | Out-String
Expect "runtimes: supervise -AutoFix inside idle.graceMinutes keeps a just-released kit-started runtime ($((Log)))" ((Log) -eq 'up' -and (Test-Path $flag) -and $svk -notmatch 'auto-fixed: runtime fake')
$null = pwsh @np $D runtime use -Name fake -Agent a3; $s3 = Get-Content (Join-Path (TkPath $k runtimes) 'fake.json') -Raw | ConvertFrom-Json; $null = pwsh @np $D runtime release -Name fake -Agent a3
$env:KIT_PARAM_IDLE_GRACEMINUTES = '0'; $sv0 = pwsh @np $O supervise -AutoFix 2>&1 | Out-String; Remove-Item Env:KIT_PARAM_IDLE_GRACEMINUTES
Expect "runtimes: a new lease clears the empty clock; supervise -AutoFix stops it after the grace ($((Log)))" (-not $s3.emptySince -and (Log) -eq 'up,down' -and -not (Test-Path $flag) -and $sv0 -match 'stopped')

Reset; New-Item $flag | Out-Null
$null = pwsh @np $D runtime use -Name fake -Agent a1; $r3 = pwsh @np $D runtime release -Name fake -Agent a1 | Out-String
Expect "runtimes: an owner-started runtime is never started or stopped ($r3)" ((Log) -eq '' -and (Test-Path $flag) -and $r3 -match 'not started by the kit')
$bad = Invoke-TestScript $D runtime use -Name nope
Expect "runtimes: an unknown runtime exits 1 ($($bad.code))" ($bad.code -eq 1 -and $bad.out -match 'no kit.local.json runtimes.nope')

# needsOwnerClick: up never brings it up (UAC); a hold msg to the coordinator, the start waits for the owner
Reset; $env:KIT_PARAM_RUNTIMEPROBE_OWNERWAITMINUTES = '0.5'; $coIn = Join-Path (TkPath $k board) 'inbox/coordinator.jsonl'
& $J @{ runtimes = @{ fake = @{ isUp = $fake.isUp; down = $fake.down; up = '1'; needsOwnerClick = 'click Yes' } } } (Join-Path $k 'skills/crafty/kit.local.json')
$click = Start-Job { Start-Sleep 4; New-Item -Force $using:flag }; $uc = Invoke-TestScript $D runtime use -Name fake -Agent oc1; $null = Wait-Job $click -Timeout 30
Expect "runtimes: needsOwnerClick: hold msg, waits for the owner ($($uc.out))" ($uc.code -eq 0 -and $uc.out -match 'up to 0.5 min for the owner: click Yes' -and (Get-Content $coIn -Raw) -match '"kind":"hold".*needs you: click Yes')
$null = pwsh @np $D runtime release -Name fake -Agent oc1; Reset; $un = Invoke-TestScript $D runtime use -Name fake -Agent oc2
Expect "runtimes: needsOwnerClick, no click: fails naming the step, no 2nd notice in the window ($($un.out))" ($un.code -ne 0 -and @(Get-Content $coIn | Select-String 'runtime-fake').Count -eq 1 -and$un.out -match 'after 30 s \(owner step not done:[\s|]+click Yes')
# needsOwnerClickIf (owner 2026-12-02: the service already ran, no prompt came, the hook still said "click Yes"): no answer = no notice, no wait
Reset; $hold0 = @(Get-Content $coIn | Select-String 'runtime-fake').Count
& $J @{ runtimes = @{ fake = @{ isUp = $fake.isUp; down = $fake.down; up = $fake.up; needsOwnerClick = 'click Yes'; needsOwnerClickIf = 'exit 0' } } } (Join-Path $k 'skills/crafty/kit.local.json')
$ui = Invoke-TestScript $D runtime use -Name fake -Agent oc3; $null = pwsh @np $D runtime release -Name fake -Agent oc3
Expect "runtimes: needsOwnerClickIf without an answer: started with no owner notice ($($ui.out))" ($ui.code -eq 0 -and $ui.out -match 'started by the kit' -and $ui.out -notmatch 'owner' -and @(Get-Content $coIn | Select-String 'runtime-fake').Count -eq $hold0)
Reset; & $J @{ runtimes = @{ fake = @{ isUp = $fake.isUp; down = $fake.down; up = '1'; needsOwnerClick = 'click Yes'; needsOwnerClickIf = "'service stopped'" } } } (Join-Path $k 'skills/crafty/kit.local.json')
$ck = Start-Job { Start-Sleep 4; New-Item -Force $using:flag }; $uy = Invoke-TestScript $D runtime use -Name fake -Agent oc4; $null = Wait-Job $ck -Timeout 30; $null = pwsh @np $D runtime release -Name fake -Agent oc4
Expect "runtimes: needsOwnerClickIf answers: waits for the owner's click ($($uy.out))" ($uy.code -eq 0 -and $uy.out -match 'for the owner: click Yes')
Remove-Item Env:KIT_PARAM_RUNTIMEPROBE_OWNERWAITMINUTES; & $J @{ runtimes = @{ fake = $fake } } (Join-Path $k 'skills/crafty/kit.local.json'); Reset

Reset
$g = { param($c) pwsh @np $D guard -Json (@{ tool_name = 'PowerShell'; tool_input = @{ command = $c }; agent_type = 'devy'; agent_id = 'abcdef123456' } | ConvertTo-Json -Compress) | Out-String }
$o1 = & $g "`$env:CLAUDE_AGENT='g1'; fakectl run x"
for ($i = 0; $i -lt 50 -and -not (Test-Path $flag); $i++) { Start-Sleep -Milliseconds 200 }
$st = Get-Content (Join-Path (TkPath $k runtimes) 'fake.json') -Raw | ConvertFrom-Json
Expect "runtimes: the guard leases for an agent that forgot, starts the runtime, tells it to release ($o1)" ($o1 -match '"additionalContext"' -and $o1 -match 'release -Name fake -Agent g1' -and $o1 -notmatch 'permissionDecision' -and $st.leases[0].auto -and $st.startedByKit -and (Test-Path $flag))
$o2 = & $g "`$env:CLAUDE_AGENT='g1'; fakectl ps"; $o3 = (& $g 'git commit -m "fakectl notes"') + (& $g 'cat fakectl/README.md') + (& $g 'grep tcx pom.xml') + (& $g 'pwsh -Command "x.ps1 learn -Text ''fakectl run''"'); $o4 = & $g "crafty.ps1 gate -Dir . -Cmd 'fakectl test'"
Expect "runtimes: no second note for a held lease, none for quoted text (also inside -Command), a path or a word mid-command ($o2|$o3)" (-not $o2.Trim() -and -not $o3.Trim())
Expect "runtimes: a gate -Cmd counts, the hook's agent names the lease ($o4)" ($o4 -match 'Agent devy-abcdef12')

# supervise -AutoFix: a lease whose holder died 1 h ago is released and the kit-started runtime stopped
Reset; New-Item $flag | Out-Null
$old = (Get-Date).AddHours(-1).ToString('o')
& $J @{ name = 'fake'; startedByKit = $true; leases = @(@{ agent = 'ghost'; session = ''; at = $old; holderPid = 999999; holderStart = $old; seen = $old }) } (Join-Path (TkPath $k runtimes -Create) 'fake.json')
$sv = pwsh @np $O supervise 2>&1 | Out-String
Expect "runtimes: supervise flags a dead lease without -AutoFix" ($sv -match 'lease of ghost has no live holder' -and (Test-Path $flag))
$sv = pwsh @np $O supervise -AutoFix 2>&1 | Out-String
Expect "runtimes: supervise -AutoFix releases a dead lease and stops the kit-started runtime" ($sv -match 'released the lease of ghost' -and $sv -match 'stopped' -and -not (Test-Path $flag) -and (Log) -eq 'down')
# the sweep probes isUp only when a stop may follow (kit-started, no live lease): 1-4 s a sweep under load
$pr = Invoke-PsTest rt-probe @'
. $args[0]; $global:probes = 0; function Test-KitRuntimeUp { $global:probes++; $true }; function Test-KitRuntimeLease($l) { $l.agent -eq 'alive' }
$f = Get-KitRuntimeFile fake; $now = (Get-Date).ToString('o')
@{ name = 'fake'; startedByKit = $true; leases = @(@{ agent = 'alive'; at = $now }) } | ConvertTo-Json -Depth 4 | Set-Content $f
$l1 = @(Get-KitSuperviseGuardRuntimes -AutoFix) -join '|'; $p1 = $global:probes
@{ name = 'fake'; startedByKit = $true; leases = @(@{ agent = 'gone'; at = $now; seen = $now }) } | ConvertTo-Json -Depth 4 | Set-Content $f
$l2 = @(Get-KitSuperviseGuardRuntimes -AutoFix) -join '|'
"probe:$($p1 -eq 0 -and $l1 -match 'runtime fake: not probed \(kit-started\), 1 lease' -and $global:probes -eq 1 -and $l2 -match 'runtime fake: running')"
'@ @((Join-Path $k 'skills/crafty/lib.ps1'))
Expect-Each $pr 'runtimes: sweep #' 'probe'

# retro 2205: a verb crash names its innermost frame (16 finalize crashes named only the caller's line)
$vst = pwsh -NoProfile -Command ". '$(Lib)'; function Get-TInner { `$null.X() }; function Invoke-T { Get-TInner }; Invoke-KitVerb Invoke-T @()" 2>&1 | Out-String
Expect "Invoke-KitVerb: a crash names the innermost frame ($(($vst -replace '\s+', ' ').Trim()))" ($vst -match 'FAILED: .*\(at Get-TInner')
# run state (owner 2026-11-21: 17 old runs "running" at 60 min an hour): live = own writes within stuckMinutes, a live holder is not enough
$rsd = Join-Path (Kd) 'wf-state'; $rsOut = Invoke-PsTest run-state @'
$null = . $args[0] 6>$null; $n = Get-Date; $root = $args[1]; $me = [pscustomobject]@{ runId = 'x'; holderPid = $PID; holderStart = (Get-KitPidStart $PID) }
$st = { param([int]$ago, [string[]]$ev, $rec = $me, [string]$fn = 'Get-KitRunState') $d = New-Item -ItemType Directory -Force (Join-Path $root "w$ago-$($ev.Count)-$([guid]::NewGuid().ToString('n').Substring(0, 6))")
  $j = Join-Path $d 'journal.jsonl'; Set-Content $j $ev; (Get-Item $j).LastWriteTime = $n.AddMinutes(-$ago); & $fn $d @($rec) @($ev | ForEach-Object { $_ | ConvertFrom-Json }) $n }
$open = '{"type":"started","agentId":"a1","label":"build:A"}'; $done = '{"type":"result","agentId":"a1","result":{"ok":true}}'
@((& $st 1 @($open)), (& $st 30 @($open)), (& $st 90 @($open)), (& $st 30 @($open, $done)), (& $st 1 @($open, '{"type":"finished"}')), (& $st 1 @($open) ([pscustomobject]@{ runId = 'x'; paused = 'now' })), (& $st 1 @($open, $done, '{"type":"started","agentId":"a2","label":"learn","phase":"Learn"}', '{"type":"result","agentId":"a2","result":{}}'))) -join ' '
$dead = [pscustomobject]@{ runId = 'x'; holderPid = 999999; holderStart = '2020-01-01T00:00:00Z' }; $cl = 'Test-KitRunCloseable'
"close: $((& $st 30 @($open, $done) $me $cl), (& $st 30 @($open, $done) $dead $cl), (& $st 130 @($open, $done) $me $cl), (& $st 90 @($open) $dead $cl) -join ' ')"
'@ @((Join-Path $k 'skills/bossy/bossy.ps1'), $rsd) | Out-String
Expect "run state: running (fresh write) · stuck (open step, quiet < 3x) · stale (open step quiet 3x, or no open step quiet) · ended (an end event, or Learn done with nothing open: v1-retest stayed Running) · paused, whatever the holder; AutoFix closes a stale run only with no open step after 6x quiet (a dead session: stopped, resumed, never closed) ($($rsOut.Trim()))" ($rsOut.Trim() -eq "running stuck stale stale ended paused ended`r`nclose: False False True False" -or $rsOut.Trim() -eq "running stuck stale stale ended paused ended`nclose: False False True False")
# Runs band: hours = the steps' activity, never start-to-now; a stale run chipped; a board-only run newer than the usage pass: counting
$rbd = & { . $O; $n = [datetime]'2026-01-02T15:00:00'; $sx = [pscustomobject]@{ label = 'build:A'; role = 'devy'; at = $n.AddHours(-5).ToString('o'); min = 30; result = 'stopped'; tok = 5 }
  $run = [pscustomobject]@{ run = 'r9'; id = 'wf_9'; label = 'r9'; kind = 'build'; started = $n.AddHours(-6).ToString('o'); status = 'ended'; state = 'stale'; lastAt = $sx.at; at = $sx.at; tok = 5; steps = @($sx); wall = 60 }
  $ag = @([pscustomobject]@{ name = 'k1 (kitty)'; run = 'kit-x'; state = 'ACTIVE'; since = $n.AddMinutes(-9).ToString('o'); last = $n.ToString('o') })
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); agents = $ag; stats = [pscustomobject]@{ usage = [pscustomobject]@{ at = $n.AddMinutes(-30).ToString('o'); runs = @($run) } } })
  $r9 = [regex]::Match($h, "(?s)data-g='rr-wf_9'.*?</div><div class='gk ag").Value
  "$($r9 -match 'Stale &#183; no end record|Stale · no end record') $(([regex]::Matches($r9, ' [1-9]\d* min active')).Count) $($h -match '>Counting… \(usage as of 14:30\)<')" }
$rov = & { . $O; $n = [datetime]'2026-01-02T15:00:00'; $sx = [pscustomobject]@{ label = 'build:A'; role = 'devy'; at = $n.AddHours(-3).ToString('o'); min = 9; result = 'running'; tok = 5 }
  $run = [pscustomobject]@{ run = 'r8'; id = 'wf_8'; label = 'r8'; kind = 'build'; started = $n.AddHours(-4).ToString('o'); status = 'running'; at = $sx.at; tok = 5; steps = @($sx); wall = 60 }
  $ag = @([pscustomobject]@{ name = 'r8 (workflow)'; run = 'r8'; state = 'FINISHED'; since = $n.AddHours(-3).ToString('o'); last = $n.AddHours(-3).ToString('o') })
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); agents = $ag; stats = [pscustomobject]@{ usage = [pscustomobject]@{ at = $n.AddHours(-3).ToString('o'); runs = @($run) } } })
  "$([regex]::Match($h, "(?s)data-g='rr-wf_8'.{0,600}").Value -notmatch 's-act''>running') $($h -match 'usage as of 01-02 12:00')" }
Expect "runs band: this sweep's ended workflow row beats an older usage pass's running; the band says how old usage is ($rov)" ($rov -eq 'True True')
Expect "runs band: a stale run is chipped, its hours only where its steps ran (1 hour), a board-only run newer than usage says counting ($rbd)" ($rbd -eq 'True 1 True')
# the running header = the board (2026-12-03: 9 running · 13 agents beside 5 runs): a workflow whose board run name differs from its usage
# name is one run (its "(workflow)" row names the wf id), a just-crashed STOPPED row runs nothing
$rhd = & { . $O; $n = [datetime]'2026-01-02T15:00:00'; $t0 = $n.AddMinutes(-30).ToString('o'); $t1 = $n.AddMinutes(-2).ToString('o')
  $run = [pscustomobject]@{ run = 'testy-hm'; id = 'wf_2'; label = 'testy-hm'; kind = 'test'; started = $t0; status = 'running'; at = $t1; tok = 5; steps = @(); wall = 30 }
  $ag = @([pscustomobject]@{ name = 'tp-3 (workflow)'; run = 'tp-3'; task = 'testy.js wf_2 · steps 1/4'; state = 'ACTIVE'; since = $t0; last = $t1 }) + @(foreach ($a0 in 'checky-a', 'checky-b') { [pscustomobject]@{ name = "$a0 (checky)"; run = 'tp-3'; state = 'ACTIVE'; since = $t0; last = $t1 } }) +
    @([pscustomobject]@{ name = 'kitty-c (kitty)'; run = 'kit-p'; state = 'STOPPED'; stopped = 'crashed'; since = $t1; last = $t1 }, [pscustomobject]@{ name = 'kitty-a (kitty)'; run = 'kit-a'; state = 'ACTIVE'; since = $t0; last = $t1 })
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); agents = $ag; stats = [pscustomobject]@{ usage = [pscustomobject]@{ at = $n.ToString('o'); runs = @($run) } } })
  [regex]::Match($h, '\d+ running · \d+ agents').Value }
Expect "runs band: the running header counts each run once, a crashed row in none ($rhd)" ($rhd -eq '2 running · 3 agents')
# board -> run by proof only (owner 2026-11-21): a reviewer whose transcript is in workflows/wf_7 counts in that run; a standalone revy
# overlapping the wave in time (same name) keeps its own row in the agents kind; a run's title = run name + task codes, mandate in the tooltip
$rsa = & { . $O; $n = [datetime]'2026-01-02T15:00:00'; $sx = [pscustomobject]@{ label = 'review:A1'; role = 'revy'; at = $n.AddHours(-2).ToString('o'); min = 20; result = 'pass'; tok = 5 }
  $a7 = [pscustomobject]@{ brief = 'C:/b/wave-brief.md'; agents = @([pscustomobject]@{ items = 'T-17' }); mandate = @('Owner: fix these long words') }
  $run = [pscustomobject]@{ run = 'bugfix-r7'; id = 'wf_7'; label = (Get-KitRunLabel $a7 'bugfix-r7'); mandate = (Get-KitRunMandate $a7); kind = 'build'; started = $n.AddHours(-3).ToString('o'); status = 'ended'; at = $sx.at; tok = 5; steps = @($sx); wall = 60 }
  $ag = @(foreach ($tx0 in 'C:/p/s1/subagents/workflows/wf_7/agent-r1.jsonl', '') { [pscustomobject]@{ name = 'review-A1 (revy)'; run = ''; state = 'FINISHED'; started = $n.AddMinutes(-135).ToString('o'); ended = $n.AddMinutes(-121).ToString('o'); last = $n.AddMinutes(-121).ToString('o'); tx = $tx0 } })
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); agents = $ag; stats = [pscustomobject]@{ usage = [pscustomobject]@{ at = $n.ToString('o'); runs = @($run) } } })
  "$(([regex]::Matches($h, "data-g='rr-board-other-2026-01-02'")).Count) $($h -match "(?s)data-g='rk-agents-[\d-]+'.{0,2500}?rtg aria-expanded=false>Other<.{0,2500}?class=gn title='[^']*'>revy-review-a1<") $($run.label) $($h -match "(?s)data-g='rr-wf_7'.{0,200}title='[^']*Owner: fix these long words'")" }
Expect "runs band: board -> run by proof only (transcript in workflows/wf_7: in the run; a same-name standalone revy overlapping it: under the day's 'Other' row, never a run row); run title = its topic words, no codes (owner 2026-11-25), mandate in the tooltip ($rsa)" ($rsa -eq '1 True wave-brief True')
# owner 2026-12-03: a live row that joined after the sweep's time shows 0 min, never -1; an ended run is one link row to its steps page (no hours, no agents)
$rlz = & { . $O; $n = [datetime]'2026-01-02T15:00:00'; $sx = [pscustomobject]@{ label = 'review:A1'; role = 'revy'; at = $n.AddHours(-2).ToString('o'); min = 20; result = 'pass'; tok = 5 }
  $run = [pscustomobject]@{ run = 'bugfix-r7'; id = 'wf_7'; label = 'bugfix-r7'; kind = 'build'; started = $n.AddHours(-3).ToString('o'); status = 'ended'; at = $sx.at; tok = 5; steps = @($sx); wall = 60 }
  $ag = @([pscustomobject]@{ name = 'devy-x (devy)'; run = 'r-late'; state = 'ACTIVE'; since = $n.AddMinutes(5).ToString('o'); last = $n.AddMinutes(5).ToString('o') })
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); agents = $ag; stats = [pscustomobject]@{ usage = [pscustomobject]@{ at = $n.ToString('o'); runs = @($run) } } })
  $er = [regex]::Match($h, "(?s)data-g='rr-wf_7'.*?</div></div>").Value
  "$($h -match "(?s)data-g='rr-board-r-late'.{0,1500}?<span class=gc>0 min</span>" -and $h -notmatch '>-\d+ min<')|$($er -match "<a class=rk href='supervise-runs/wf_7\.html'[^>]*>bugfix-r7</a>" -and $er -match '<span class=gs0 aria-hidden=true></span>' -and $er -notmatch "gk ag|class=rtg|<i")" }
Expect "runs band: a live row joined after the sweep shows 0 min, never -1; an ended run = one link row to its steps page, no hour cells, no agent rows ($rlz)" ($rlz -eq 'True|True')
# kind groups (owner 2026-11-21): a day's ended runs by kind, each a fold with its count, the newest open; today on the running block's axis
$kgo = & { . $O; $n = [datetime]'2026-01-02T15:00:00'; $mk = { param($id, $kind, $h) [pscustomobject]@{ run = $id; id = $id; label = $id; kind = $kind; started = $n.AddHours(-$h - 1).ToString('o'); status = $(if ($h) { 'ended' } else { 'running' }); at = $n.AddHours(-$h).ToString('o'); tok = 5; steps = @(); wall = 60 } }
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); stats = [pscustomobject]@{ usage = [pscustomobject]@{ at = $n.ToString('o'); runs = @((& $mk wf_l build 0), (& $mk wf_b build 3), (& $mk wf_c build 3), (& $mk wf_k kit 1), (& $mk wf_t test 2), (& $mk wf_y test 20)) } } })
  $kg = @([regex]::Matches($h, "<div class='rgg rkg( cl)?' data-g='rk-([a-z]+)-[\d-]+'") | ForEach-Object { "$($_.Groups[2].Value)$($_.Groups[1].Value)" }); $ax = @([regex]::Matches([regex]::Match($h, "(?s)id=sec-runs(?: open)?>.*?(?=<details class='sec top'|<footer)").Value, "<span class='gs0 hrs' aria-hidden=true>(.*?)</span>") | ForEach-Object { $_.Groups[1].Value })
  "$($kg -join ',') $($h -match "(?s)data-g='rk-kit-2026-01-02'.{0,1500}?<small>1 ended</small>.*?data-g='rr-wf_k'") $($ax.Count -eq 3 -and $ax[0] -eq $ax[1] -and $ax[2] -notmatch 'class=nw') $($h -match "build (·|&#183;) 120 min active") $(($lb = Get-KitRunLabel ([pscustomobject]@{ agents = @([pscustomobject]@{ items = 'T-17,T-18,T-19' }) }) 'bugfix-dashboard-labels-wave-twelve-and-more') -eq 'bug-fix-dashboard')" }
Expect "runs band: ended runs folded by kind per day (build, test, kit order; newest open; minutes added up), 2-3 topic words shown, today on the running block's axis ($kgo)" ($kgo -eq 'build cl,test cl,kit,test True True True True')
# a number only when two labels of one group collide (owner 2026-11-24)
$kcl = & { . $O; $n = [datetime]'2026-01-02T15:00:00'; $mk = { param($id, $lb) [pscustomobject]@{ run = $id; id = "wf_$id"; label = $lb; kind = 'build'; started = $n.AddHours(-3).ToString('o'); status = 'ended'; at = $n.AddHours(-2).ToString('o'); tok = 5; steps = @(); wall = 60 } }
  $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = $n.ToString('o'); stats = [pscustomobject]@{ usage = [pscustomobject]@{ at = $n.ToString('o'); runs = @((& $mk 'buildy-0003' 'same'), (& $mk 'buildy-0004' 'same'), (& $mk 'buildy-0005' 'other')) } } })
  "$($h -match '>same #3<') $($h -match '>same #4<') $($h -match '>other<')" }
Expect "runs band: equal labels in one day get their run counter, a unique one none ($kcl)" ($kcl -eq 'True True True')
# a short agent that left before any status scan: one scan after it left finds its transcript (its tokens on the Runs band)
$env:KIT_TRANSCRIPTS = Join-Path (Kd) 'tx-left'; $lvd = New-Item -ItemType Directory -Force (Join-Path $env:KIT_TRANSCRIPTS 's1/subagents')
$lvj = pwsh @np $O board join -Type revy -Agent LV1 | Out-String; $lvs = if ($lvj -match 'SESSION (\S+)') { $Matches[1] }
@("{""type"":""user"",""text"":""SESSION $lvs   (pass -Session $lvs to beat / check / leave)""}") | Set-Content (Join-Path $lvd 'agent-lv1.jsonl')
@("{""type"":""user"",""text"":""grep: SESSION $lvs""}") | Set-Content (Join-Path $lvd 'agent-aa-other.jsonl'); $null = Px $O board leave -Session $lvs   # another agent that only greps the id: never its transcript
$lvt = & { . $O; @(Get-KitStatusRows | Where-Object { $_.name -like 'LV1 *' } | ForEach-Object { [IO.Path]::GetFileName("$($_.tx)") }) -join ',' }; Remove-Item Env:KIT_TRANSCRIPTS
Expect "status: an agent that left before any scan: one transcript scan after it left, by its own join line (a transcript that only greps the id never matches) ($lvt)" ($lvt -eq 'agent-lv1.jsonl')
# join output persisted (tool-results/*.txt, the transcript names the file): bare beat / leave and status find the row; 2 rows named: no guess
$sid0 = $env:CLAUDE_CODE_SESSION_ID; $env:CLAUDE_CODE_SESSION_ID = 'sb'; $env:KIT_TRANSCRIPTS = Join-Path (Kd) 'tx-bare'; $bsd = New-Item -ItemType Directory -Force (Join-Path $env:KIT_TRANSCRIPTS 'sb/subagents'), (Join-Path $env:KIT_TRANSCRIPTS 'sb/tool-results')
$bjl = { param($a) $jo = pwsh @np $O board join -Type revy -Agent $a | Out-String; [pscustomobject]@{ s = $(if ($jo -match 'SESSION (\S+)') { $Matches[1] }); first = $jo.IndexOf('SESSION ') -lt $jo.IndexOf('board') } }
$bpo = { param($n, [string[]]$Ss) Set-Content (Join-Path $bsd[1] "$n.txt") @($Ss | ForEach-Object { "SESSION $_   (pass -Session $_ to beat / check / leave)" }); '{"c":"X:\\p\\tool-results\\' + $n + '.txt"}' }
$bcl = { param($v) '{"c":"bossy.ps1 board ' + $v + '"}' }
$b1 = & $bjl BL1; $p1 = & $bpo j1 $b1.s; $t1 = Join-Path $bsd[0] 'agent-bl1.jsonl'
@($p1, (& $bcl beat)) | Set-Content $t1; $bbt = pwsh @np $O board beat | Out-String; $bbc = $LASTEXITCODE
@($p1, (& $bcl leave)) | Set-Content $t1; $bl1 = Px $O board leave | Out-String; $blt = & { . $O; @(Get-KitStatusRows | Where-Object { $_.name -like 'BL1 *' } | ForEach-Object { [IO.Path]::GetFileName("$($_.tx)") }) -join ',' }; (Get-Item $t1).LastWriteTime = (Get-Date).AddMinutes(-10)
$b2 = & $bjl BL2; $b3 = & $bjl BL3; @((& $bpo j2 $b2.s, $b3.s), (& $bcl leave)) | Set-Content (Join-Path $bsd[0] 'agent-bl2.jsonl'); $bl2 = Px $O board leave | Out-String
$bst = { param($s) (Get-Content (Join-Path (TkPath $k board) "$s.json") -Raw | ConvertFrom-Json).status }
$env:CLAUDE_CODE_SESSION_ID = $sid0; Remove-Item Env:KIT_TRANSCRIPTS
Expect "bare board beat / leave: the caller's row by its persisted join line (SESSION first; status finds the transcript); 2 rows named: unknown session ($bbc $("$bl1".Trim()) // $("$bl2".Trim()) // $blt)" ($b1.first -and $bbc -eq 0 -and "$bbt" -notmatch 'unknown' -and "$bl1" -match "left \($([regex]::Escape($b1.s))\)" -and (& $bst $b1.s) -eq 'left' -and "$bl2" -match 'unknown session' -and (& $bst $b2.s) -ne 'left' -and (& $bst $b3.s) -ne 'left' -and $blt -eq 'agent-bl1.jsonl')
$qaq = & { . $O; $n = Get-Date; $rd = New-Item -ItemType Directory -Force (Join-Path (Get-KitPath qa-runs -Create) 'qq-run'); $hm = { param($m) $n.AddMinutes(-$m).ToString('HH:mm') }
  Set-Content (Join-Path $rd 'lead-notes.md') @('# Lead notes', '## Answers (newest last)', "- $(& $hm 30) T1: which tenant for step 3?", "- $(& $hm 25) T2: is the flag on?", "- $(& $hm 20) T2: yes, on", "- $(& $hm 3) T3: a fresh one?", "- $(& $hm 40) T4: done, PASS") -Encoding utf8
  $f = @(Get-KitQaQuestionFlags $n); "$($f.Count) $(@($f.what) -join '|') $($f[0].action -match 'lead-notes add -RunDir .*qq-run -Code T1')" }
Expect "QA QUESTION: an unanswered tester question older than 10 min is a WATCH with the answer command; answered, fresh or no-question lines are not ($qaq)" ($qaq -eq '1 QA QUESTION · qq-run T1: which tenant for step 3? True')
# owner 2026-11-30: LEFT-OUT with a fix route stays a WATCH until a newer run covers the task; in test past qa.untestedHours, no run since: a WATCH
$qlo = & { . $O; $n = Get-Date; $qr = Get-KitPath qa-runs -Create; $st = { param($h) $n.AddHours(-$h).ToString('o') }
  foreach ($r in @(@('lo-a', 12, @(@{ id = 'LT5'; reason = 'no MRs (tracking or task links)'; fix = 'devy (track): link its MRs' }, @{ id = 'LT6'; reason = 'no MRs'; fix = 'devy (track)' }, @{ id = 'LT4'; reason = 'not live on stg'; fix = '' }), @()),
      @('lo-b', 2, @(), @(@{ code = 'T1'; subtasks = @(@{ id = 'LT6' }, @{ id = 'LT8' }) })))) {
    $rd = New-Item -ItemType Directory -Force (Join-Path $qr $r[0]); @{ runDir = $rd.FullName; started = (& $st $r[1]); left = $r[2]; items = $r[3] } | ConvertTo-Json -Depth 6 | Set-Content (Join-Path $rd 'run.json') }
  foreach ($t in @(@('LT7', 10), @('LT8', 10), @('LT9', 1))) { $tAt = & $st $t[1]; Update-KitTaskIndex $t[0] { param($x) $x.inTestAt = $tAt } }
  if ($null -eq $script:KitStatusSet) { $script:KitStatusSet = @{} }; Complete-KitStatusWrite 'LS1' 'inTest' 'ok' @{} ''; $isA = [bool](Read-KitState (Get-KitTaskFile 'LS1')).inTestAt; Complete-KitStatusWrite 'LS1' 'closed' 'ok' @{} ''
  "$(@(Get-KitQaLeftOutFlags $n | ForEach-Object { "$($_.kind) $($_.who)" }) -join '|')|set:$isA,cleared:$(-not (Read-KitState (Get-KitTaskFile 'LS1')).inTestAt)" }
Expect "LEFT-OUT / IN TEST UNTESTED: a fixable left-out task until a newer run covers it; in test 10 h with no run since; none for a covered, fresh or no-fix one ($qlo)" ($qlo -eq 'LEFT-OUT LT5 (lo-a)|IN TEST UNTESTED LT7|set:True,cleared:True')
$dsk = & { . $O; $pv0 = [pscustomobject]@{ disks = @(@{ drive = 'C'; at = (Get-Date).AddHours(-3).ToString('o'); free = 1 }, @{ drive = 'D'; at = (Get-Date).AddMinutes(-5).ToString('o'); free = 2 }, @{ drive = 'E'; free = 3 }) }
  @((Get-KitSuperviseSeries @() $pv0).disks | ForEach-Object { $_.drive }) -join ',' }
Expect "disks: no disk line this sweep keeps only rows under 2 heartbeats old, never an old copy as today's ($dsk)" ($dsk -eq 'D')
$epg = & { . $O; function Format-KitSuperviseHtml { throw 'boom-x' }; $hp = [IO.Path]::ChangeExtension((Get-KitPath supervise-report -Create), '.html'); [IO.File]::WriteAllText($hp, 'old page')
  $null = Write-KitSuperviseHtml ([pscustomobject]@{ at = (Get-Date); flags = @(); rows = @() }) @() ''; $t = [IO.File]::ReadAllText($hp); "$($t -match 'Supervisor page failed') $($t -match 'boom-x') $($t -notmatch 'old page')" }
$sfl = & { . $O; function Get-KitGateStats { throw 'boom-g' }; $dd = [pscustomobject]@{ at = (Get-Date); flags = @(); rows = @() }; $hp = Write-KitSuperviseHtml $dd @() ''; "$((Read-KitDashPage $hp) -match 'dashboard data not updated this sweep: gate: boom-g') $(@($dd.flags | Where-Object what -match 'boom-g').Count)" }
Expect "a stats source that fails raises a WATCH flag on the page, never a silent stale section, and in the sweep's own flags ($sfl)" ($sfl -eq 'True 1')
Expect "page build failed: a minimal page says so (never the last good page passing as this sweep's) ($epg)" ($epg -eq 'True True True')
# token dedupe (owner 2026-12-03): a resumed subagent's transcript copies its sibling's head (same first uuid, same message ids): those count once
$tdd = & { . $O; $sd = New-Item -ItemType Directory -Force (Join-Path (Kd) 'tdd/s1/subagents'); $u0 = '{"type":"user","uuid":"u-root","timestamp":"2026-12-01T08:52:25.835Z"}'
  $am = { param($id, $o) "{`"type`":`"assistant`",`"timestamp`":`"2026-12-01T08:52:27.032Z`",`"message`":{`"id`":`"$id`",`"role`":`"assistant`",`"usage`":{`"input_tokens`":1,`"output_tokens`":$o}}}" }
  [IO.File]::WriteAllText("$sd/agent-o.jsonl", (@($u0, (& $am 'msg_1' 10), (& $am 'msg_2' 20)) -join "`n") + "`n"); [IO.File]::WriteAllText("$sd/agent-c.jsonl", (@($u0, (& $am 'msg_1' 10), (& $am 'msg_2' 20), (& $am 'msg_3' 40)) -join "`n") + "`n")
  [IO.File]::WriteAllText("$sd/agent-x.jsonl", (@('{"type":"user","uuid":"u-other"}', (& $am 'msg_1' 10)) -join "`n") + "`n")
  $lf = [ref][long]1GB; $c = @{}; foreach ($n in 'o', 'c', 'x') { $p = (Get-Item "$sd/agent-$n.jsonl").FullName; $c[$p] = Update-KitUsageFile $p $null $lf $c }
  "$(@('o', 'c', 'x' | ForEach-Object { $c[(Get-Item "$sd/agent-$_.jsonl").FullName].out }) -join ',')" }
Expect "token dedupe: a copied sibling transcript's messages count once, its own new ones count, an unrelated root counts all ($tdd)" ($tdd -eq '30,40,10')
# (moved from layout.tests.ps1: its cap)
$ld = TkPath $k launches -Create
# usage numbers: 5.5 prices (alias, dated and [1m] ids, 1-hour writes), unknown model listed; ok=false / failed event = fail, a PENDING wait slice = wait, empty = no field but ok,
# stopped its own rate; one calendar window (a 9-day-old message drops); runs a day by workflow id; coordinator sessions; host-merged MRs
$uy = Join-Path (Kd) 'uy'; $y1 = New-Item -ItemType Directory -Force "$uy/s1/subagents/workflows/wf_y1"; $y2 = New-Item -ItemType Directory -Force "$uy/s1/subagents/workflows/wf_y2"
$ym = { param($id, [string]$model, [int[]]$v, [int]$h1, [datetime]$at) "{`"type`":`"assistant`",`"timestamp`":`"$($at.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss.fffZ'))`",`"message`":{`"model`":`"$model`",`"id`":`"$id`",`"usage`":{`"input_tokens`":$($v[0]),`"cache_creation_input_tokens`":$($v[3]),`"cache_read_input_tokens`":$($v[2]),`"output_tokens`":$($v[1]),`"cache_creation`":{`"ephemeral_1h_input_tokens`":$h1,`"ephemeral_5m_input_tokens`":$($v[3] - $h1)}}}}" }
$yt = (Get-Date).Date.AddHours(1)
[IO.File]::WriteAllText("$y1/agent-b1.jsonl", ((& $ym 'msg_o' 'claude-sonnet-5-5[1m]' 5000, 0, 0, 0 0 $yt.AddDays(-9)), (& $ym 'msg_n' 'claude-sonnet-5-5[1m]' 100, 10, 1000, 200 0 $yt) -join "`n") + "`n")
[IO.File]::WriteAllText("$y1/agent-b2.jsonl", (& $ym 'msg_a' 'sonnet' 10, 0, 0, 0 0 $yt) + "`n"); [IO.File]::WriteAllText("$y1/agent-b3.jsonl", (& $ym 'msg_b' 'claude-haiku-5-5-20261101' 1000, 100, 0, 0 0 $yt) + "`n")
[IO.File]::WriteAllText("$y1/agent-b4.jsonl", (& $ym 'msg_c' 'gpt-x' 7, 0, 0, 0 0 $yt) + "`n"); [IO.File]::WriteAllText("$y1/agent-b5.jsonl", (& $ym 'msg_e' 'sonnet' 1, 0, 0, 0 0 $yt) + "`n"); [IO.File]::WriteAllText("$y2/agent-c1.jsonl", (& $ym 'msg_d' 'sonnet' 1, 0, 0, 0 0 $yt) + "`n")
[IO.File]::WriteAllText("$uy/main-1.jsonl", ((& $ym 'msg_m' 'claude-opus-5-5' 100, 10, 0, 1000 1000 $yt), (& $ym 'msg_s' 'claude-sonnet-5-5' 0, 0, 0, 0 0 $yt) -join "`n") + "`n")   # a /model switch: parts per model
(@{ type = 'started'; agentId = 'b1'; label = 'build:A' }, @{ type = 'result'; agentId = 'b1'; result = @{ ok = $false; summary = 'red' } }, @{ type = 'started'; agentId = 'b2'; label = 'review:A' }, @{ type = 'result'; agentId = 'b2'; result = @{ ok = $true; summary = '' } },
  @{ type = 'started'; agentId = 'b3'; label = 'check:A' }, @{ type = 'result'; agentId = 'b3'; result = @{ ok = $true; findings = @('f1') } }, @{ type = 'started'; agentId = 'b4'; label = 'fix:A' }, @{ type = 'failed'; agentId = 'b4' }, @{ type = 'started'; agentId = 'b5'; label = 'decide:A' }, @{ type = 'result'; agentId = 'b5'; result = @{ ok = $false; output = 'PENDING d1 (no answer within 9 min; wait again)' } }, @{ type = 'finished' } | ForEach-Object { $_ | ConvertTo-Json -Compress -Depth 6 }) | Set-Content "$y1/journal.jsonl"
(@{ type = 'started'; agentId = 'c1'; label = 'track:A' }, @{ type = 'finished' } | ForEach-Object { $_ | ConvertTo-Json -Compress }) | Set-Content "$y2/journal.jsonl"
foreach ($wy in 'wf_y1', 'wf_y2') { @{ runId = $wy; run = 'same-run'; script = 'buildy.js'; at = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content (Join-Path $ld "$wy.json") }
$yo = Invoke-PsTest usage2 @'
$null = . $args[0] 6>$null; $env:KIT_TRANSCRIPTS = $args[1]; $KitConf.TrackerRepos = @('r1')
function Get-KitHostUser { 'me' }; function Get-HostProject { param($n, [switch]$Raw) $n }
function Invoke-HostVerb { param($v, $a) $mr = { param($i, $d, $who, $src) [pscustomobject]@{ iid = $i; merged_at = (Get-Date).AddDays($d).ToString('o'); author = @{ username = $who }; source_branch = $src; target_branch = 'main' } }
  & $mr 1 0 'me' 'f/x'; & $mr 2 -10 'me' 'f/y'; & $mr 3 0 'other' 'f/z'; & $mr 4 0 'me' 'main' }   # in window, too old, not mine, a deploy MR
$u = Get-KitUsage -Seconds 30; $s = @($u.runs.steps); $res = ($s | Sort-Object label | ForEach-Object { "$($_.label)=$($_.result)" }) -join ','
$b1 = @($s | Where-Object label -eq 'build:A')[0]; $cst = { param($l) [math]::Round([double](@($s | Where-Object label -eq $l)[0].cost), 6) }
"$res|$($b1.in)|$(& $cst 'build:A')|$(& $cst 'review:A')|$(& $cst 'check:A')|$(@($u.unpriced).model -join ',')|$($u.rates.n) $($u.rates.fail) $($u.rates.empty) $($u.rates.stopped) $($u.rates.wait)"
"$(@($u.days)[-1].runs)|$(@($u.runs).Count) $(@($u.runs)[0].resumed)/$(@($u.runs)[0].total)/$(@($u.runs)[0].id)|$($u.coord[0].tok) $([math]::Round((Get-KitUsageCost @(100, 10, 0, 1000, 1000) 'claude-opus-5-5'), 4))|$(@($u.days)[-1].tok)|$($u.merged.source) $($u.merged.n) $(@($u.days)[-1].merged)"
$pgu = @{}; $h = Format-KitSuperviseHtml ([pscustomobject]@{ at = (Get-Date).ToString('o'); stats = [pscustomobject]@{ usage = $u } }) $pgu
"$($h -match "<span class=gn title='coordinator[^']*'>coordinator(<small>[^<]*</small>)?</span>") $($h -match "<span class=gn[^>]*>tokens</span><span class='gs hm dy sbr' style='--n:\d+'" -and $h -match '<b class=nw>today</b>' -and $h -notmatch "class='lch lgw'|class=dch") $(([regex]::Matches($h, "class='st uc dn'|class=gauge|viewBox='0 0 42 42'")).Count) $($h -match 'not priced: gpt-x') $($h -match '1 MR\(s\) merged on the git host by me') $((@($pgu.Values) -join '') -match ">Time<")"
$pm = @(Get-KitUsageParts (Update-KitUsageFile "$($args[1])/main-1.jsonl" $null ([ref][long]1GB)) @((Get-Date).ToString('yyyy-MM-dd')) | ForEach-Object model | Sort-Object) -join ','
function Invoke-HostVerb { throw 'host down' }; $hp = Get-KitUsageHostMrs (Get-Date).Date (Get-Date) @{ at = '2020-01-01T00:00:00'; since = 'x'; mrs = @(1) }
$cf = Get-KitPath usage-cache; $cj = Get-Content $cf -Raw | ConvertFrom-Json -AsHashtable; foreach ($kv in @($cj.files.GetEnumerator())) { if ($kv.Key -like '*agent-b3*') { $kv.Value.v = 2 } }; $cj | ConvertTo-Json -Depth 7 | Set-Content $cf
"$pm|$(@($hp.mrs).Count)|$(@((Get-KitUsage -Seconds 0).runs.steps | Where-Object label -eq 'check:A').Count)"
function Get-KitStorageSamples { param($Drive, $Tail) foreach ($x in @(0, 100), @(3600, 110), @(7200, 60)) { [pscustomobject]@{ t = $x[0]; free = $x[1] } } }   # a 50 GB drop in the last hour
$sr = Get-KitSuperviseSeries @('disk D: 60 GB free, +25 GB/h (normal 1), full in 2.4 h') $null; $h2 = Format-KitSuperviseHtml ([pscustomobject]@{ at = (Get-Date).ToString('o'); stats = [pscustomobject]@{ disks = $sr.disks } })
"$($sr.disks[0].h1) $($h2.Contains('filling 25 GB/h (11 min) &#183; last hour 50 GB used'))"
function Get-KitStorageSamples { param($Drive, $Tail) foreach ($x in @(0, 100), @(40000, 90)) { [pscustomobject]@{ t = $x[0]; free = $x[1] } } }   # a sampler gap: no "last hour"
"gap:$((Get-KitSuperviseSeries @('disk D: 60 GB free, +25 GB/h (normal 1), full in 2.4 h') $null).disks[0].h1)"
'@ @((Join-Path $k 'skills/bossy/bossy.ps1'), $uy) | Out-String
$yv = @($yo.Trim() -split "`r?`n")
Expect "usage numbers: prices, outcomes, runs, host MRs, charts, disk filling; a sampler gap is no 1 h delta ($($yv -join ' // '))" ($yv[-6] -eq 'build:A=fail,check:A=pass,decide:A=wait,fix:A=fail,review:A=empty,track:A=stopped|100|0.0009|2E-05|0.00015|gpt-x|5 2 1 1 1' -and $yv[-5] -eq '1|1 1/6/wf_y2|1110 0.0086|3539|host 1 1' -and $yv[-4] -eq 'True True 0 True True True' -and $yv[-3] -eq 'claude-opus-5-5,claude-sonnet-5-5|1|0' -and $yv[-2] -eq '-50 True' -and $yv[-1] -eq 'gap:')
Remove-Item (Join-Path $ld 'wf_y1.json'), (Join-Path $ld 'wf_y2.json') -Force
# (moved from dashboard, supervise, tracker tests: their caps)
# test runs by the result's own at (a copy or touch moves the file time): written now, at 2 days ago -> that day
$qaAt = & { . $O; $r = Get-KitPath qa-runs -Create; $f = Join-Path (New-Item -ItemType Directory -Force (Join-Path $r 'runat/T1')) 'results.json'; @{ at = (Get-Date).AddDays(-2).ToString('o'); checks = @(@{ result = 'PASS' }) } | ConvertTo-Json -Depth 4 | Set-Content $f
  $hit = @((Get-KitQaDays).days | Where-Object { @($_.runs).run -contains 'runat' }); Remove-Item -LiteralPath $f; Remove-Item -LiteralPath (Split-Path $f); Remove-Item -LiteralPath (Join-Path $r 'runat'); "$($hit.Count) $(@($hit.day) -join ',')" }
Expect "test runs: a result counts on its own at day, not its file time ($qaAt)" ($qaAt -eq "1 $((Get-Date).AddDays(-2).ToString('yyyy-MM-dd'))")
# one run = one row: a resumed run's two folders (same run name) are one workflow row, the newer folder's
$zr = Invoke-PsTest 'resumed' '. $args[0]; $env:KIT_TRANSCRIPTS = $args[1]; $ld = Get-KitPath launches -Create
  foreach ($y in 1, 2) { $wzd = "$($args[1])/s3/subagents/workflows/wf_z$y"; $null = New-Item -ItemType Directory -Force $wzd; Set-Content "$wzd/agent-z$y.jsonl" "{}"
    @{ type = "started"; agentId = "z$y"; label = "build:Z$y" }, @{ type = "result"; agentId = "z$y"; result = @{ summary = "ok" } } | ForEach-Object { $_ | ConvertTo-Json -Compress -Depth 4 } | Set-Content "$wzd/journal.jsonl"
    @{ runId = "wf_z$y"; run = "rz"; script = "buildy.js"; at = (Get-Date).AddMinutes(-30 + $y).ToString("o") } | ConvertTo-Json | Set-Content (Join-Path $ld "wf_z$y.json")
    Get-ChildItem $wzd | ForEach-Object { $_.LastWriteTime = (Get-Date).AddMinutes(-20 + 10 * $y) }; (Get-Item $wzd).LastWriteTime = (Get-Date).AddMinutes(-20 + 10 * $y) }
  @(Get-KitStatusRows | Where-Object name -eq "rz (workflow)" | ForEach-Object { $_.task }) -join "|"; foreach ($y in 1, 2) { Remove-Item (Join-Path $ld "wf_z$y.json") }' @($O, (Join-Path (Kd) 'tx3'))
Expect "status: a resumed run's two folders are one workflow row, the newer folder's ($zr)" ("$zr" -match 'wf_z2' -and "$zr" -notmatch 'wf_z1|\|')
# flag age: a flag back after a gap starts again
$fgOut = & { . $O; $now = Get-Date
  $gst = @{ flagSeen = @{ (Get-KitFlagKey 'back') = @{ first = $now.AddHours(-3).ToString('o'); last = $now.AddMinutes(-90).ToString('o') }; (Get-KitFlagKey 'held') = @{ first = $now.AddMinutes(-50).ToString('o'); last = $now.AddMinutes(-15).ToString('o') } } }
  $gf = @([pscustomobject]@{ level = 'WATCH'; what = 'back' }, [pscustomobject]@{ level = 'WATCH'; what = 'held' }); Set-KitFlagAge $gf $gst $now; "flaggap:$($gf[0].age)/$($gf[1].age)"
}
Expect "flag age: a flag back after more than supervise.flagGapMinutes starts again, one seen 15 min ago keeps its first-seen ($fgOut)" ("$fgOut" -eq 'flaggap:0 min/50 min')
# an id list in another order is the same flag: the ack holds, one key (heartbeat noise 2026-11-22)
$ro = pwsh -NoProfile -Command ". '$O'; `$f = { param(`$w) [pscustomobject]@{ level = 'ACT'; what = `$w } }; `$x = 'FAILED TESTING · t9a, t2b, t5c'; `$y = 'FAILED TESTING · t5c, t9a, t2b'; `$z = 'FAILED TESTING · t5c, t9a, t2d'
  (Get-KitFlagKey `$x) -eq (Get-KitFlagKey `$y); Test-KitAcked (& `$f `$y) @(`$x); Test-KitAcked (& `$f `$z) @(`$x)
  Test-KitAcked (& `$f 'FAILED TESTING · t9a, t2b, t5c, t1d need a fix round') @('FAILED TESTING · t9a, t2b…'); (Get-KitFlagKey 'ids: a1, b1.') -eq (Get-KitFlagKey 'ids: b1, a1.')"
Expect "supervise: an ack and the flag key ignore the order of an id list (a period after it too), a changed id flags again, a cut list still acks ($($ro -join ','))" (($ro -join ',') -eq 'True,True,False,True,True')
# duplicate-task score: a shared wave prefix ("<wave> — ...") is no evidence; the same words after it still match (retro 1709)
$simT = Invoke-PsTest 'similar' '$null = . $args[0] 6>$null; $script:__trStatus = [ordered]@{ open = @("open") }; function Get-TrackerTasks { @([pscustomobject]@{ id = "A2"; name = "Agents run now panel — cases tools import" }, [pscustomobject]@{ id = "A3"; name = "orders list sort newest first" }) }
"S1=" + (@(Find-KitSimilarTasks "Agents run now panel — web screen" "L" "" @()).id -join ","); "S2=" + (@(Find-KitSimilarTasks "Agents run now panel — cases tools import" "L" "" @()).id -join ","); "S3=" + (@(Find-KitSimilarTasks "orders list sort newest" "L" "" @()).id -join ","); "S4=" + (@(Find-KitSimilarTasks "Agents run now panel — cases" "L" "" @()).id -join ",")' @($O)
Expect "similar tasks: a shared title prefix alone is no duplicate; the same rest and plain titles still are ($($simT -join ' '))" ("$simT" -match 'S1= ' -and "$simT" -match 'S2=A2' -and "$simT" -match 'S3=A3' -and "$simT" -match 'S4=A2')
Remove-TestKit $k
Complete-Tests
