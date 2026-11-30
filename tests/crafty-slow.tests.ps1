#Requires -Version 7
<#
crafty-slow.tests.ps1: the slow or rare cases of crafty: tracker verbs on the none adapter, comments, prose gate, the lock / atomic-write / verb helpers, devtools selftest, learned params.
Usage: pwsh -NoProfile -File <kit>/tests/crafty-slow.tests.ps1 (or tests/kit-tests.ps1 -Area crafty-slow). Extended set: runs in the full run and when its own files change.
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit dev; $D = Join-Path $k 'skills/crafty/crafty.ps1'; $O = Join-Path $k 'skills/bossy/bossy.ps1'
$dkl = "$k/skills/crafty/kit.local.json"
$r = Join-Path (Kd) 'git'; New-Item -ItemType Directory -Force $r | Out-Null   # scratch folder of the tracker cases
Copy-Item (Join-Path $src 'skills/crafty/templates.md') (Join-Path $k 'skills/crafty')   # the prose gate reads it
$env:KIT_TRACKER_TYPE = 'none'
$t = pwsh @np $D tracker create -Key qa-fx-crafty-72 -List L1 -Name 'T one' -Description 'd' | ConvertFrom-Json
Add-TestDeployRecord $k; $null = pwsh @np $D tracker status $t.id inTest -Deployed test; $null = pwsh @np $D tracker status $t.id failedTesting; $sNo = pwsh @np $D tracker status $t.id 2>&1 | Out-String; $stCode = $LASTEXITCODE
$l = @(pwsh @np $D tracker list L1 failedTesting | ConvertFrom-Json)
Expect 'tracker none: create, status failedTesting, list; status without a word = usage, rc 2, unchanged' ($t.id -like 'LOCAL-*' -and $l.Count -eq 1 -and $l[0].id -eq $t.id -and $stCode -eq 2 -and $sNo -match 'usage: tracker status')
$d2 = (pwsh @np $D tracker create -Key qa-fx-crafty-76 -List L1 -Name 'Invoice export button' -Description 'd' | ConvertFrom-Json).id
$d1 = pwsh @np $D tracker create -Key qa-fx-crafty-77 -List L1 -Name 'Invoice export button broken' -Description 'd' 2>&1 | Out-String; $c1 = $LASTEXITCODE
$d3 = (pwsh @np $D tracker create -Key qa-fx-crafty-78 -List L1 -Name 'Invoice export copy' -Description 'd' -NewTask 'another screen' | ConvertFrom-Json).id; $null = pwsh @np $D tracker scope -Task $t.id -Add 'also X'
Expect 'check before create: a near-duplicate is refused (extend it: tracker scope), another title and -NewTask pass; scope appends' ($c1 -eq 1 -and $d1 -match "(?s)duplicate of $d2.*tracker scope" -and $d2 -and $d3 -and (pwsh @np $D tracker view $t.id | Out-String) -match 'Scope \(extended .*also X')
& $J @{ tracker = @{ type = 'fake'; statuses = @{ inTest = @('in test', 'for test') } } } "$k/skills/crafty/kit.local.json"
$tl = pwsh -NoProfile -Command "`$env:KIT_TRACKER_TYPE = `$null; . '$(Lib)'; Register-KitAdapter 'tracker' 'fake' @{ list = { param(`$a) if (`$a.status -ne 'in test') { __TrRow 'T1' n `$a.status @() } } }; (Get-TrackerTasks L1 inTest).id -join ','" 2>$null; Remove-Item "$k/skills/crafty/kit.local.json"
Expect "tracker list: the configured adapter, a logical status under each configured name, once ($tl)" ("$tl".Trim() -eq 'T1')
'body text' | Set-Content "$r/c.md"; $null = pwsh @np $D tracker comment $t.id -File "$r/c.md" -Kind comment-status -ProseOk x
$bad = pwsh @np $D tracker comment 12 -Bogus x -DryRun 2>&1 | Out-String; $badCode = $LASTEXITCODE
$said = (pwsh @np $D tracker comments $t.id | ConvertFrom-Json).text
Expect 'tracker comment -File sends it; unknown option = usage error' (@($said) -match '^body text' -and $badCode -eq 2 -and $bad -match 'unknown option -Bogus')
$nk = pwsh @np $D tracker comment $t.id x 2>&1 | Out-String; $nkc = $LASTEXITCODE; $dq = pwsh @np $D tracker comment $t.id "Decisions (owner): a; b" -Kind comment-status -ProseOk x 2>&1 | Out-String; $dqc = $LASTEXITCODE
$null = pwsh @np $D tracker comment $t.id 'gone soon' -Kind comment-status -ProseOk x; $gid = (@(pwsh @np $D tracker comments $t.id | ConvertFrom-Json) | Where-Object text -eq 'gone soon').id
$un = pwsh @np $D tracker uncomment $t.id $gid | Out-String; $u2 = pwsh @np $D tracker uncomment $t.id $gid 2>&1 | Out-String; $u2c = $LASTEXITCODE; $left = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json).text
Expect "tracker comment: no -Kind rc 2, a Decision(s) text refused -> decide publish; uncomment deletes by id, unknown id rc 1 ($nkc $dqc $u2c)" ($nkc -eq 2 -and $nk -match '-Kind required' -and $dqc -eq 1 -and $dq -match 'decide publish' -and $gid -and $un -match 'deleted comment.*gone soon' -and $u2c -eq 1 -and $left -notcontains 'gone soon' -and @($left -match '^body text').Count -eq 1)
$wl = (1..130 | ForEach-Object { "w$_" }) -join ' '; $n0 = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json).Count
$pr = pwsh @np $D tracker comment $t.id $wl -Kind comment-status 2>&1 | Out-String; $prc = $LASTEXITCODE; $n1 = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json).Count
$null = pwsh @np $D tracker comment $t.id $wl -Kind comment-status -ProseOk 'brief format' 2>&1; $pkc = $LASTEXITCODE; $n2 = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json).Count
$dp = & $py -X utf8 (Join-Path $k 'skills/crafty/devtools.py') comment $t.id $wl comment-solution 2>&1 | Out-String; $dpc = $LASTEXITCODE
$null = & $py -X utf8 (Join-Path $k 'skills/crafty/devtools.py') comment $t.id $wl comment-solution --prose-ok 'brief format' 2>&1; $dkc = $LASTEXITCODE; $n3 = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json).Count
Expect "prose gate: tracker / devtools.py comment over the limit refused, unposted; -ProseOk / --prose-ok post ($prc $pkc $dpc $dkc $n0 $n1 $n2 $n3)" ($prc -eq 1 -and $pr -match 'tracker comment refused' -and $n1 -eq $n0 -and $pkc -eq 0 -and $n2 -eq $n0 + 1 -and $dpc -eq 1 -and $dp -match 'refused' -and $dkc -eq 0 -and $n3 -eq $n0 + 2)
$null = pwsh @np $D tracker comment $t.id 'round two' -Kind comment-solution -ProseOk x; $cs = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json)
$cx = (Read-Json (Join-Path (TkPath $k tasks) "$($t.id).json")).comments.'comment-solution'
Expect "kit comment -Kind: its id kept in the task index ($cx)" ($cx -and $cx -in @($cs.id))
Expect 'kit comment -Kind comment-solution: the next round edits it, no visible marker; status notes and a person''s comment untouched' ($cs.Count -eq $n3 -and @($cs.text -match '^round two$').Count -eq 1 -and -not @($cs.text -match '\[kit:').Count -and @($cs.text -match '^body text').Count -eq 1 -and @($cs.text -match '^w1 ').Count -eq 1)
$null = pwsh @np $D tracker comment $t.id "old qa`n`n[kit:qa-result]" -Kind comment-status -ProseOk x; $n4 = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json).Count
$null = pwsh @np $D tracker comment $t.id 'new qa' -Kind qa-result -ProseOk x; $cq = @(pwsh @np $D tracker comments $t.id | ConvertFrom-Json)
Expect "kit comment: an old marked comment (no stored id) is edited, its marker gone ($n4 $($cq.Count))" ($cq.Count -eq $n4 -and @($cq.text -match '^new qa$').Count -eq 1 -and -not @($cq.text -match '\[kit:qa-result').Count)
$dk0 = if (Test-Path $dkl) { Get-Content $dkl -Raw }; $gate = Join-Path (Kd) 'promote-gate.ps1'
'$p = [Console]::In.ReadToEnd() | ConvertFrom-Json; if ($p.gate -eq ''promote'' -and $p.task -eq ''ok'') { exit 0 }; "no $($p.gate) for $($p.task)"; exit 1' | Set-Content $gate
$env:KIT_DOC_GATE = '1'; $gNone = pwsh @np $D tracker status $t.id promoted 2>&1 | Out-String; $null = pwsh @np $D tracker status $t.id open -Back 'gate test reset'   # process.gates unset: no docs needed; a promoted task skips the gate
Set-JsonFile $dkl @{ process = @{ gates = @{ promote = "pwsh -NoProfile -File `"$gate`"" } } }; $gH = pwsh @np $D tracker status $t.id promoted 2>&1 | Out-String
Set-JsonFile $dkl @{ process = @{ gates = @{ promote = 'builtin:testingDocs' } } }   # the legacy row: today's two-doc gate
$g1 = pwsh @np $D tracker status $t.id promoted 2>&1 | Out-String; $null = pwsh @np $D tracker describe $t.id "Testing doc (human): https://d/h"
$g3 = pwsh @np $D tracker status $t.id promoted 2>&1 | Out-String; $null = pwsh @np $D tracker describe $t.id "Testing doc (human): https://d/h`nTesting doc (AI): https://d/a"
$g2 = pwsh @np $D tracker status $t.id promoted 2>&1 | Out-String; Remove-Item Env:KIT_DOC_GATE
Set-JsonFile $dkl @{ tracker = @{ statuses = @{ promoted = $null } } }; $gOff = pwsh @np $D tracker status $t.id promoted 2>&1 | Out-String
if ($dk0) { $dk0 | Set-Content $dkl } else { Remove-Item $dkl }
Expect "process.gates.promote: unset = promoted with no doc links; a hook command refuses with its stdout; statuses.promoted null = skipped ($($gH.Trim()))" ($gNone -notmatch 'not set' -and $gH -match "not set to promoted: no promote for $($t.id)" -and $gOff -match 'skipped')
$k1 = pwsh @np $D tracker create -List L1 -Name 'Bug s1' -Description 'a' -Key qa-sig-1 | ConvertFrom-Json; $k2 = pwsh @np $D tracker create -List L1 -Name 'Bug s1 (2)' -Description 'b' -Key qa-sig-1 | ConvertFrom-Json
Expect 'tracker create -Key: an open task of the same key is updated, not created again' ($k2.id -eq $k1.id -and $k2.reused -and (pwsh @np $D tracker view $k1.id | ConvertFrom-Json).description -eq 'b')
Expect 'status gate: promoted needs both doc links (none, the human one only: refused)' ($g1 -match 'not set to promoted' -and $g2 -notmatch 'not set' -and $g3 -match 'not set to promoted')
Remove-Item Env:KIT_TRACKER_TYPE
# tracker: unknown call fails
$tb = @'
. $args[0]; $global:log = [Collections.Generic.List[string]]::new()
$__cfg = '{"tracker":{"commands":{"view":"mytr view {id}","status":"mytr status {id} {status}","comment":"mytr comment {id} {text}","create":"mytr create {list} {name}","list":"mytr list {list} {status}"}}}' | ConvertFrom-Json
$fx = [ordered]@{ '^view T1' = '{"id":"T1","name":"Bug","status":"In Progress","subtasks":[{"name":"Sub"}]}'; '^status T1 in test' = 'ok'; '^comment T1 two words' = 'ok'; '^create B New one' = '{"id":"T9"}'
 '^list B in test' = '[{"id":"T3","name":"A","assignees":[{"id":"ann"}]}]' }
function mytr { $global:LASTEXITCODE = 0; $c = "$($args -join ' ')"; $global:log.Add($c); foreach ($k in $fx.Keys) { if ($c -match $k) { return $fx[$k] } }; throw "404 no fixture: $c" }
Initialize-KitTracker -Type command
$r = @{ v = Get-TrackerTask T1; s = Set-TrackerStatus T1 inTest -Deployed deploy-intest; c = Add-TrackerComment T1 'two words'; n = New-TrackerTask -List B -Name 'New one' -Description "Problem: p`nGoal: g`nItems: A1`nAcceptance: a`nLinks: l" -Parent T1 -Assignee 'Ann Lee' -Priority 2 -NewTask fixture; l = @(Get-TrackerTasks B inTest) }
"command:$($r.v.name -eq 'Bug' -and $r.v.status -eq 'In Progress' -and $r.v.subtasks[0].name -eq 'Sub' -and $r.n.id -eq 'T9' -and $r.l[0].name -eq 'A' -and $r.l[0].assignees[0].id -eq 'ann')"
'@
$res = Invoke-PsTest 'tracker-test' $tb @(Lib)
Expect-Each $res 'tracker #: view, status, comment, create, list on recorded answers' 'command'
$kl = pwsh -NoProfile -Command ". '$(Lib)'; `$ErrorActionPreference = 'Stop'; `$f = Join-Path '$(Kd)' 'kl.json'; Set-Content `"`$f.lock`" x; (Get-Item `"`$f.lock`").LastWriteTime = (Get-Date).AddMinutes(-5); function Test-Path { Remove-Item `"`$f.lock`" -Force -ErrorAction SilentlyContinue; `$true }; try { Invoke-KitLocked `$f { 'ran' } } catch { `"threw: `$_`" }"
Expect "Invoke-KitLocked: a lock removed mid-check is no crash ($kl)" ("$kl".Trim() -eq 'ran')
$mv = pwsh -NoProfile -Command ". '$(Lib)'; foreach (`$e in [IO.IOException]::new('p', -2147024809), [ArgumentException]::new('p'), [IO.IOException]::new('b', -2147024864)) { Test-KitMoveUnsupported `$e }; `$f = '$(Kd)/atomic.json'; Write-KitAtomic `$f 'a'; Write-KitAtomic `$f 'b'; Get-Content `$f"
Expect "Write-KitAtomic: Win32 87 / ArgumentException copy over, a sharing violation retries ($mv)" ("$mv" -eq 'True True False b')
$vk = foreach ($r in @(@('Nosuch-Cmd; ''after''', '', 1, 'FAILED: .*Nosuch-Cmd'), @('$null.X()', '', 1, 'FAILED'), @('''ok''', '-Mode x', 2, 'Mode'), @('''ok''', '', 0, '^$'))) {
  $e = pwsh -NoProfile -Command ". '$(Lib)'; function Invoke-T { param([int]`$Mode) $($r[0]) }; Invoke-KitVerb Invoke-T @('$($r[1] -split ' ' -join "','")' | Where-Object { `$_ })" 2>&1 | Where-Object { $_ -is [Management.Automation.ErrorRecord] } | Out-String
  if ($LASTEXITCODE -ne $r[2] -or $e.Trim() -notmatch $r[3]) { "$($r[0]) -> $LASTEXITCODE $($e.Trim())" } }
Expect "Invoke-KitVerb: crash exit 1, bad parameter 2 ($vk)" (-not $vk)
$mw = pwsh -NoProfile -Command ". '$(Lib)'; function Invoke-M { param([string]`$Message, [string[]]`$Mrs) ""`$Message|`$(`$Mrs -join '+')"" }; Invoke-KitVerb Invoke-M @('-Message', 'fix', 'the', 'bug', '-Mrs', 'a!1', 'b!2')"
Expect "Invoke-KitVerb: unquoted words join with spaces, arrays stay arrays ($mw)" ("$mw".Trim() -eq 'fix the bug|a!1+b!2')
$out = & $py -X utf8 (Join-Path $k 'skills/crafty/devtools.py') selftest 2>&1 | Out-String
Expect "devtools selftest $(@($out -split "`n" | Where-Object { $_ -match '^FAIL|Traceback|Error:' }) -join ' ')" ($LASTEXITCODE -eq 0)
$DT = Join-Path $k 'skills/crafty/devtools.py'
$dv = & $py -X utf8 $DT 2>&1 | Out-String; $dvc = $LASTEXITCODE; $dmiss = & $py -X utf8 $DT doc t (Join-Path $k 'none.md') 2>&1 | Out-String; $ddc = $LASTEXITCODE; $dai = & $py -X utf8 $DT finish t a b review --ai 2>&1 | Out-String
Expect "devtools: no verb = the verb list, exit 0; a missing doc file or a bare --ai = usage, exit 2 ($dvc $ddc)" ($dvc -eq 0 -and $dv -match '^devtools\.py verbs: .*\bfinish\b' -and $ddc -eq 2 -and $dmiss -match 'file not found' -and $dmiss -notmatch 'Traceback' -and $dai -match '--ai needs a value')
$th = & $py -X utf8 $DT comment --help 2>&1 | Out-String; $thc = $LASTEXITCODE; $null = & $py -X utf8 $DT comment T1 --bogus 2>&1; $tbc = $LASTEXITCODE; $null = & $py -X utf8 $DT finish T1 2>&1; $tmc = $LASTEXITCODE
$fk = Join-Path (Kd) 'flaky.py'; [IO.File]::WriteAllText($fk, "import sys, subprocess as sp; sys.path.insert(0, sys.argv[1]); import devtools as d`nn = []; hang = [0]`ndef fake(cmd, **kw):`n    n.append(cmd)`n    if hang[0]: raise sp.TimeoutExpired(cmd, 1)`n    return sp.CompletedProcess(cmd, 1 if len(n) == 1 else 0, 'connection reset' if len(n) == 1 else 'ok', '')`nd.subprocess.run = fake`nr = d._tracker('view', 'T1'); a = len(n); n.clear()`ntry: d._tracker('create', 'x')`nexcept SystemExit: pass`nw = len(n); n.clear(); hang[0] = 1; d._run(['glab', 'api', 'x']); print(r, a, w, len(n))`n")
$rt = & $py -X utf8 $fk (Split-Path $DT) 2>$null | Out-String
Expect "devtools: --help 0, bad args 2, reads retried, writes never, hung read once ($thc $tbc $tmc $($rt.Trim()))" ($thc -eq 0 -and $th -match 'devtools\.py comment <taskId>' -and $th -notmatch 'finish' -and $tbc -eq 2 -and $tmc -eq 2 -and $rt.Trim() -eq 'ok 2 1 2')
$se = & $py -X utf8 $DT mr (Kd) main nobody-wrote-this.md 2>&1 | Out-String; $sec = $LASTEXITCODE
Expect "devtools: a sys.exit('<why>') prints its why (exit $sec)" ($sec -eq 1 -and $se -match 'file not found: nobody-wrote-this\.md')
if ($IsWindows) {
  $sh = Join-Path (Kd) 'shim'; New-Item -ItemType Directory -Force "$sh/node_modules/c" | Out-Null; 'console.log(JSON.stringify(process.argv.slice(2)))' | Set-Content "$sh/node_modules/c/run.js"
  "@ECHO off`r`nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & ""%_prog%""  ""%dp0%\node_modules\c\run.js"" %*" | Set-Content "$sh/g.cmd"; '@echo %*' | Set-Content "$sh/p.cmd"
  $sq = "import sys; sys.path.insert(0, sys.argv[1]); import devtools as d`nprint(d._run([sys.argv[2], 'RM<>HM |&^% ""q""']))`ntry: d._run([sys.argv[3], 'a<b'])`nexcept SystemExit as e: print('REFUSED', e)"
  [IO.File]::WriteAllText("$sh/t.py", $sq); $so = & $py -X utf8 "$sh/t.py" (Split-Path $DT) "$sh\g.cmd" "$sh\p.cmd" 2>&1 | Out-String
  Expect "devtools: a .cmd shim gets RM<>HM |&^% intact (node direct), another shim refuses it ($so)" ($so -match [regex]::Escape('["RM<>HM |&^% \"q\""]') -and $so -match 'REFUSED p\.cmd is a cmd\.exe shim')
}
# learned params: shadowDays 3, heartbeat pinned; KIT_NOW = fake clock
$pk = Join-Path (Kd) 'pk/.claude/skills/crafty'; New-Item -ItemType Directory -Force $pk, "$pk/../bossy", "$pk/adapters" | Out-Null; Copy-Item (Lib), "$k/skills/crafty/kit.example.json" $pk; Copy-Item "$k/skills/bossy/params.registry.json" "$pk/../bossy"
Copy-Item "$k/skills/crafty/adapters/process-gates.ps1" "$pk/adapters"   # Read-KitLog's Get-KitLogLines
& $J @{ params = @{ shadowDays = 3 }; supervise = @{ heartbeatMinutes = 12 } } "$pk/kit.local.json"
$pr = Invoke-PsTest params @'
. $args[0]; $t = [datetime]'2026-01-01T08:00'; $fl = @()
function F($y, $v, $n, $h, $c = '', $r = 'ok', $d = 10) { for ($i = 0; $i -lt $n; $i++) { $env:KIT_NOW = $t.AddHours($h + $i).ToString('o'); Add-KitParamObs $y $v $c $r $d } }
function L($h) { $env:KIT_NOW = $t.AddHours($h).ToString('o'); $script:KitParamMemo.Clear(); $script:fl += @(Invoke-ParamLearn) }
foreach ($w in 0..6) { $h = 24 * $w; F idle.graceMinutes 30 4 $h; F net.timeoutSec 4 6 $h gh -d 60; if (!$w) { F net.timeoutSec 60 1 7 gh timeout 60; L 7.5; "fail:$(Get-KitParam net.timeoutSec 60 gh)" }; F gate.needGB 9 5 $h 'w|a' -d 2; L ($h + 8); if ($w -eq 2) { "d2:$(Get-KitParam idle.graceMinutes 10)" } }
$g = { Get-KitParam net.timeoutSec 60 gh }; "hold:$(& $g)"; F net.timeoutSec 4 6 176 gh -d 60; L 183; "down1:$(& $g)"; F net.timeoutSec 4 2 208 gh -d 60; L 209; "wait5:$(& $g)"; F net.timeoutSec 4 3 210 gh -d 60; L 211; "down2:$(& $g)"
F supervise.heartbeatMinutes 20 1 220 '' short 15; L 221; "beat:$((Read-KitParams).byKey['supervise.heartbeatMinutes']['_'].rec)"; $env:KIT_NOW = $t.AddHours(222).ToString('o')
$l = [ordered]@{ agent = 'zz-1'; at = (Get-Date).ToString('o'); seen = (Get-Date).AddMinutes(-90).ToString('o') }; $u = Update-KitLease $l; $null = New-KitLease 'zz-1'; $null = New-KitLease 'zz-1'
"back:${u}:$(@(Read-KitLog params $t | Where-Object { $_.event -eq 'obs' -and $_.key -eq 'idle.graceMinutes' -and $_.r -eq 'short' }).Count)"; (Invoke-KitParamVerb show net.timeoutSec) -join ' '
$s0 = @{ report = @{ at = $t.AddHours(222).ToString('o') }; nextBeat = 15; lastAct = $t.AddHours(222).ToString('o'); acts = @() }; Add-KitActObs $s0 @('a1') $t.AddHours(236)
"censor:$(@(Read-KitLog params $t | Where-Object { $_.event -eq 'obs' -and $_.key -eq 'supervise.heartbeatMinutes' }).Count)"
"slow:$(Get-KitParam idle.graceMinutes 10):$((Read-KitParams).byKey['idle.graceMinutes']['_'].rec)"
"ask:$(Get-KitParam gate.needGB 3.0 'w|a'):$(@($fl | Where-Object what -match 'needGB.*past 2x').Count):$(@((Read-KitParams).history | Where-Object { !$_ }).Count)"
$null = Invoke-KitParamVerb approve gate.needGB '' 'w|a'; L 200; "ok:$(Get-KitParam gate.needGB 3.0 'w|a')"
$env:KIT_PARAM_IDLE_GRACEMINUTES = 7; $a = Get-KitParam idle.graceMinutes 10; $env:KIT_PARAM_IDLE_GRACEMINUTES = ''
$null = Invoke-KitParamVerb pin idle.graceMinutes 9; $null = Invoke-KitParamVerb pin gate.needGB 5; $script:KitParamMemo.Clear()
"pin:${a}:$(Get-KitParam idle.graceMinutes 10):$(Get-KitParam supervise.heartbeatMinutes 15):$(Get-KitParam gate.needGB 3.0 'w|a')"; Invoke-KitParamVerb pin no.such 1
'@ @("$pk/lib.ps1")
Expect 'params: shadow = default; then a step a day toward p95 x1.5; held at 2x' ($pr -contains 'd2:10' -and "$pr" -match 'slow:20:3[78]\.')
Expect 'params: past 2x one WATCH; param approve lifts it' ($pr -contains 'ask:4:1:0' -and $pr -contains 'ok:8')
Expect "params: a timeout of a timeout key moves nothing (RFC 6298); no hold; -10% a day after 5 new observations ($(@($pr -match '^(fail|hold|down1|wait5|down2|beat):') -join ' '))" ($pr -contains 'fail:60' -and $pr -contains 'hold:31.89' -and $pr -contains 'down1:28.7' -and $pr -contains 'wait5:28.7' -and $pr -contains 'down2:25.83')
Expect 'params: 2+ new ACTs halve the beat (AIMD), an overnight gap is censored; a holder back after grace = short (once); show: last change + next risky step' ($pr -contains 'beat:7.5' -and $pr -contains 'censor:1' -and $pr -contains 'back:False:1' -and "$pr" -match 'last change \d\d-\d\d \d\d:\d\d down: .*next risky step from')
Expect 'params: env > kit.local.json > pin (no -Context: all) > learned; unknown key refused' ($pr -contains 'pin:7:9:12:5' -and "$pr" -match "unknown param 'no.such'")
# a pass whose deadline already passed (a loaded machine) still takes its first 150 rows: the cursor moves, never stuck behind
$pp = Invoke-PsTest params-progress @'
. $args[0]; $t = [datetime]'2026-02-01T08:00'
for ($i = 0; $i -lt 400; $i++) { $env:KIT_NOW = $t.AddMinutes($i).ToString('o'); Add-KitParamObs 'net.timeoutSec' 4 'gh' 'ok' 60 }
$env:KIT_NOW = $t.AddHours(10).ToString('o'); $null = Invoke-ParamLearn -Deadline (Get-Date).AddHours(-1)
"rows:$([int](([datetime](Read-KitParams).cursor - $t).TotalMinutes) + 1)"
'@ @("$pk/lib.ps1")
Expect "params: an expired deadline still reads its first 150 rows, the cursor moves ($($pp -join ' '))" ($pp -contains 'rows:150')
$sd = Join-Path (Kd) 'sd'; $yi = "$sd/node_modules/.yarn-integrity"; $null = New-Item -Force $yi, "$sd/yarn.lock"; (Get-Item $yi).LastWriteTime = (Get-Date).AddDays(-2)
$st = & { . $D; Get-StaleDepsNote "$sd/node_modules"; (Get-Item $yi).LastWriteTime = Get-Date; "|$(Get-StaleDepsNote "$sd/node_modules")|" }
Expect 'wt new: a dep source installed before its lock file changed is named, a fresh one not' ("$st" -match 'before yarn\.lock changed.*\|\|$')
Remove-TestKit $k
Complete-Tests
