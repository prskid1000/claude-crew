#Requires -Version 7
<#
tests/testplan.tests.ps1: bossy.ps1 plan (owner 2026-11-30: no fixed time cap, the plan learns): the prediction from fixture history (EWMA per kind,
pool, order, wall p50 / p90, budget), the defaults without history (said in the line), the learning update (plan -Record: actual against
predicted, idempotent, the next plan moves), TEST OVER P90, the dashboard rows, launch -Self printing PLAN, testy.js reading it.
Usage: pwsh -NoProfile -File tests/testplan.tests.ps1 (copies adapters/testplan.ps1 into its test kit).
Exit codes: 0 pass · 1 a check failed.
#>
param([string]$Kit)
. $(if ($Kit) { Join-Path $Kit 'tests/harness.ps1' } else { Join-Path $PSScriptRoot 'harness.ps1' })
$k = New-TestKit testplan; $O = Join-Path $k 'skills/bossy/bossy.ps1'; $ad = Join-Path $k 'skills/bossy/adapters/testplan.ps1'
if (-not (Test-Path $ad)) { New-Item -ItemType Directory -Force (Split-Path $ad) | Out-Null }; Copy-Item (Join-Path $src 'skills/bossy/adapters/testplan.ps1') $ad -Force
$gd = Join-Path (Kd) 'guides'; New-Item -ItemType Directory -Force $gd | Out-Null
$tb = { param($h, $n) "| # | $h | Expected |`n|---|---|---|`n" + ((1..$n | ForEach-Object { "| T$_ | step | ok |" }) -join "`n") + "`n" }
Set-Content (Join-Path $gd 'A.md') ("## Checks`n" + (& $tb 'UI steps' 10)) -Encoding utf8
Set-Content (Join-Path $gd 'B.md') ("## Checks`n" + (& $tb 'API request' 4)) -Encoding utf8
Set-Content (Join-Path $gd 'C.md') ("## Checks`n" + (& $tb 'UI steps' 2)) -Encoding utf8
$ps = @'
. $args[0]; $gd = $args[1]
$items = @([pscustomobject]@{ code = 'A'; lane = 'web'; guideFile = "$gd/A.md" }, [pscustomobject]@{ code = 'B'; lane = 'web'; guideFile = "$gd/B.md" }, [pscustomobject]@{ code = 'C'; lane = 'web'; guideFile = "$gd/C.md" }, [pscustomobject]@{ code = 'D'; lane = 'web'; guideFile = "$gd/none.md" })
$g = Get-KitPlanGuide "$gd/B.md" 'web'; "kinds:$($g.checks -eq 4 -and $g.api -eq 4 -and $g.ui -eq 0)"
# no history: the defaults, said in the line; p90 = p50 x 1.8 per check
$p0 = Get-KitTestPlan $items 'env1' '' 0 'web=2'; $a0 = $p0.tasks | Where-Object code -eq 'A'
"noHist:$($p0.basis -like 'defaults (no history)*' -and $a0.p50 -eq 34 -and [math]::Abs($a0.p90 - (4 + 10 * 3 * 1.8)) -lt 0.2 -and $p0.line -match 'basis: defaults \(no history\)')"
"noDoc:$((($p0.tasks | Where-Object code -eq 'D').basis -like 'no doc: 12 checks assumed*')  -and $p0.pool.web -eq 2)"
# fixture history: six clean ui items at 2 min per check (+ 4 setup)
foreach ($i in 1..6) { Write-KitLog qa-times item ([ordered]@{ at = (Get-KitStamp stored (Get-Date).AddDays(-$i)); qaRun = "r$i"; code = "H$i"; lane = 'web'; model = 'm1'; checks = 10; api = 0; ui = 10; app = 0; minutes = 24; clean = $true }) }
Write-KitLog qa-times item ([ordered]@{ at = (Get-KitStamp stored (Get-Date).AddDays(-1)); qaRun = 'rX'; code = 'X'; lane = 'web'; model = 'm1'; checks = 10; api = 0; ui = 10; app = 0; minutes = 300; clean = $false })   # not clean: ignored
$p1 = Get-KitTestPlan $items 'env1' 'm1' 0 'web=2'; $a1 = $p1.tasks | Where-Object code -eq 'A'; $b1 = $p1.tasks | Where-Object code -eq 'B'
"history:$($a1.p50 -eq 24 -and $a1.p90 -ge 27 -and $a1.p90 -le 29 -and $a1.basis -like 'ui history n=6*' -and $b1.p50 -eq 8 -and $b1.basis -like 'api default*')"
"basisSaid:$($p1.basis -like 'history 6 items, defaults for api*')"
"order:$(($p1.order -join ',') -eq 'A,D,B,C' -or ($p1.order[0] -eq 'D' -and $p1.order[1] -eq 'A'))  pool:$($p1.pool.web -eq 2)"
$w = $p1.wallP90; "wall:$($p1.wallP50 -gt 0 -and $w -ge $p1.wallP50 -and $p1.budgetMin -ge [math]::Ceiling($w + 10) -and $p1.budgetMin -ge [math]::Ceiling(1.2 * $w) -and $p1.line -match 'budget \d+ min \(p90 \+ margin, not a fixed cap\)')"
"levers:$(@($p1.levers -match 'API-first').Count -eq 1 -and @($p1.levers -match 'one login session').Count -eq 1 -and @($p1.levers -match 'parallel testers: web x2').Count -eq 1)"
# a longer history of a different pace: the EWMA moves toward it (the plan improves with every run)
foreach ($i in 1..4) { Write-KitLog qa-times item ([ordered]@{ at = (Get-KitStamp stored (Get-Date).AddHours(-$i)); qaRun = "n$i"; code = "N$i"; lane = 'web'; model = 'm1'; checks = 10; api = 0; ui = 10; app = 0; minutes = 44; clean = $true }) }
$a2 = (Get-KitTestPlan $items 'env1' 'm1' 0 'web=2').tasks | Where-Object code -eq 'A'; "ewma:$($a2.p50 -gt 24 -and $a2.p50 -lt 44)"
# the run-wall factor learns against the raw p50 (a stored factored p50 would converge to the square root); a configured lane cap beats free RAM
foreach ($i in 1..3) { Write-KitLog qa-times run ([ordered]@{ at = (Get-KitStamp stored (Get-Date).AddHours(-$i)); qaRun = "w$i"; tasks = 2; minutes = 120; p50 = 60 }) }
"factor:$([math]::Abs((Get-KitPlanWallFactor) - 2.0) -lt 0.05)"
$__cfg = [pscustomobject]@{ qa = [pscustomobject]@{ lanes = [pscustomobject]@{ web = [pscustomobject]@{ parallel = 2 } } } }; "cfgCap:$((Get-KitPlanCapacity 'web' '') -eq 2 -and (Get-KitPlanCapacity 'web' 'web=4') -eq 4)"
# a phone-check task needs a phone lane: the plan says so per task and in a lever (the lead boots one before any NOT_TESTED)
Set-Content "$gd/P.md" "| # | Phone steps | Expected |`n|---|---|---|`n| P1 | tap | ok |`n| P2 | scroll | ok |"
$__cfg = [pscustomobject]@{ devices = [pscustomobject]@{ type = 'android' } }
$pp = Get-KitTestPlan @([pscustomobject]@{ code = 'P'; lane = 'web'; guideFile = "$gd/P.md" }, $items[0]) 'env1' '' 0 'web=2'
"phone:$((@($pp.tasks[0].needs) -contains 'phone') -and -not @($pp.tasks[1].needs).Count -and @($pp.levers -match 'phone lane needed by P: .*phoney.ps1 acquire.*before any NOT_TESTED').Count -eq 1 -and @($p1.levers -match 'phone lane').Count -eq 0)"
'@
Expect-Each (Invoke-PsTest tp-pred $ps @($O, ($gd -replace '\\', '/'))) 'plan: # (kinds from the table header; defaults without history; fixture history; pool, order, wall, budget; levers; EWMA moves)' 'kinds', 'noHist', 'noDoc', 'history', 'basisSaid', 'wall', 'levers', 'phone', 'ewma', 'factor', 'cfgCap' -Show 8
# learning: plan -Record writes actual against predicted per task and the run's wall; twice = once; the next plan moves; TEST OVER P90; dashboard rows
$rd = Join-Path (TkPath $k qa-runs -Create) 'rr1'; New-Item -ItemType Directory -Force (Join-Path $rd 'T1/evidence'), (Join-Path $rd 'T2/evidence'), (Join-Path $rd 'T3/evidence') | Out-Null
$t0 = (Get-Date).AddMinutes(-50)
@{ started = $t0.ToString('o'); items = @(@{ code = 'T1'; lane = 'web'; guideFile = "$gd/A.md" }, @{ code = 'T2'; lane = 'web'; guideFile = "$gd/C.md" }, @{ code = 'T3'; lane = 'web'; guideFile = "$gd/C.md" }) } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $rd 'run.json')
@{ wallP50 = 30; wallP90 = 50; pool = @{ web = 2 }; tasks = @(@{ code = 'T1'; model = 'm1'; p50 = 24; p90 = 28; checks = 10 }, @{ code = 'T2'; model = 'm1'; p50 = 8; p90 = 12; checks = 2 }, @{ code = 'T3'; model = 'm1'; p50 = 8; p90 = 12; checks = 2 }) } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $rd 'plan.json')
foreach ($d in 'T1', 'T2') { $ev = Join-Path $rd "$d/evidence"; [IO.Directory]::SetCreationTime($ev, $t0.AddMinutes(1)); '{"code":"' + $d + '","checks":[{"id":"T1","result":"PASS"},{"id":"T2","result":"PASS"}]}' | Set-Content (Join-Path $rd "$d/results.json") }
(Get-Item (Join-Path $rd 'T1/results.json')).LastWriteTime = $t0.AddMinutes(41); (Get-Item (Join-Path $rd 'T2/results.json')).LastWriteTime = $t0.AddMinutes(11)
[IO.Directory]::SetCreationTime((Join-Path $rd 'T3/evidence'), (Get-Date).AddMinutes(-20)); Set-Content (Join-Path $rd 'T3/shot.png') 'x'   # T3: running 20 min, no results, p90 12
$rec = Invoke-PsTest tp-rec @'
. $args[0]; $rd = $args[1]
$before = (Get-KitTestPlan @([pscustomobject]@{ code = 'A'; lane = 'web'; guideFile = "$($args[2])/A.md" }) '' '' 0 'web=1').tasks[0].p50
Add-KitPlanRecord $rd | Out-Null; Add-KitPlanRecord $rd | Out-Null
$it = @(Read-KitLog qa-times (Get-Date).AddDays(-1) | Where-Object { $_.event -eq 'item' -and $_.qaRun -eq 'rr1' }); $t1 = $it | Where-Object code -eq 'T1'; $rn = @(Read-KitLog qa-times (Get-Date).AddDays(-1) | Where-Object { $_.event -eq 'run' -and $_.qaRun -eq 'rr1' })
"recorded:$($it.Count -eq 2 -and [math]::Abs($t1.minutes - 40) -lt 1.5 -and $t1.p50 -eq 24 -and $t1.p90 -eq 28 -and $t1.model -eq 'm1' -and $t1.ui -eq 10 -and $t1.clean)"
"runRow:$($rn.Count -eq 1 -and [math]::Abs($rn[0].minutes - 41) -lt 1.5 -and $rn[0].p50 -eq 30 -and $rn[0].p90 -eq 50)"
$after = (Get-KitTestPlan @([pscustomobject]@{ code = 'A'; lane = 'web'; guideFile = "$($args[2])/A.md" }) '' '' 0 'web=1').tasks[0].p50
"learned:$($after -ne $before)"
$ov = @(Get-KitPlanOverrun (Get-Date)); "overrun:$($ov.Count -eq 1 -and $ov[0].code -eq 'T3' -and $ov[0].min -ge 19 -and $ov[0].p90 -eq 12)"
$fl = @(Get-KitSuperviseFlagsPlan); "flag:$($fl.Count -eq 1 -and $fl[0].level -eq 'WATCH' -and $fl[0].kind -eq 'TEST OVER P90' -and $fl[0].what -match 'rr1/T3 \d+ min, planned p50 8 / p90 12')"
$days = Get-KitPlanDays (Get-Date); $rows = @(Get-KitPlanDayRows $days)
"dash:$($days.n -eq 2 -and $rows.Count -eq 4 -and $rows[0].hd -eq 'Test time plan' -and $rows[1].mk -eq 'plan-pred-day' -and $rows[2].mk -eq 'plan-actual-day' -and $rows[3].mk -eq 'plan-err-day' -and @($rows[2].d).Count -eq 7)"
# 2026-12-02 (the 7 d error cell read 165 = 56 + 66 + 43, true 47): error % over days = the task-weighted mean, never a sum
$pe = @(Get-KitPlanDayRows ([pscustomobject]@{ n = 4; days = @([pscustomobject]@{ day = 'a'; n = 1; pred = 10; actual = 20; err = 80; over = 0 }, [pscustomobject]@{ day = 'b'; n = 3; pred = 30; actual = 40; err = 20; over = 1 }) }))
"errmean:$($pe[3].t -eq '35' -and $pe[0].ex -match 'mean error 35%' -and $pe[1].t -eq '40' -and $pe[2].t -eq '60')"
'@ @($O, $rd, ($gd -replace '\\', '/'))
Expect-Each $rec 'plan -Record: # (actual vs predicted per task + run; idempotent; the next plan moves; TEST OVER P90; dashboard rows)' 'recorded', 'runRow', 'learned', 'overrun', 'flag', 'dash', 'errmean' -Show 8
if ($env:KIT_TEST_KEEP_PAGE) { Set-Content -LiteralPath $env:KIT_TEST_KEEP_PAGE (& { . $O; Read-KitDashPage (Join-Path (Split-Path (TkPath $k supervise-report)) 'supervise-data/index.html') }) }   # the page inlined from its files
# the verb and launch -Self: plan -Json from a run dir writes plan.json; launch -Self for testy.js prints PLAN (json + line) outside the SUM
$vr = Join-Path (Kd) 'qa-runs/rr2'; New-Item -ItemType Directory -Force $vr | Out-Null
@{ items = @(@{ code = 'A'; lane = 'web'; guideFile = ($gd -replace '\\', '/') + '/A.md' }, @{ code = 'C'; lane = 'web'; guideFile = ($gd -replace '\\', '/') + '/C.md' }) } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $vr 'run.json')
$vo = (pwsh @np $O plan -Workflow testy -RunDir $vr -Capacity web=3 -Json 2>&1 | Out-String) | ConvertFrom-Json
Expect 'plan -RunDir -Json: items from run.json, plan.json written next to it, pool min(tasks, capacity)' ($vo.tasks.Count -eq 2 -and $vo.pool.web -eq 2 -and (Test-Path (Join-Path $vr 'plan.json')))
Remove-Item (Join-Path $vr 'plan.json') -Force
$af = Join-Path (Kd) 'args-testy.json'; '{"runDir":"' + ($vr -replace '\\', '/') + '","kitDir":"x","only":["A"]}' | Set-Content $af -NoNewline
$raw = ([IO.File]::ReadAllText($af)); $fv = (& { . $O; Get-KitFnv $raw })
$lo = (pwsh @np $O launch -Self -Script testy.js -Run testy-rr2 -ArgsFile $af -Fnv $fv -RunDir $vr 2>&1 | Out-String)
$pj = if ($lo -match '(?m)^PLAN (\{.*\})') { $Matches[1] | ConvertFrom-Json }
Expect "launch -Self (testy): PLAN <json> + the PLAN line printed, plan.json written, only: A plans one task, SUM unchanged by it ($($lo.Length))" ($lo -match '(?m)^RECORDED' -and $pj -and $pj.tasks.Count -eq 1 -and $lo -match '(?m)^PLAN testy ' -and (Test-Path (Join-Path $vr 'plan.json')) -and $lo -match '(?m)^SUM \w+')
# testy.js reads the plan: order, pool per lane (no capacity step), budget = p90 + margin (no fixed cap), the plan block in the tester prompt, plan-record step
$wf = Join-Path $src 'workflows/testy.js'
$js = @'
const plan = { line: 'PLAN testy · 3 task(s)', order: ['W2', 'W3', 'W1'], pool: { web: 2 }, wallP50: 40, wallP90: 70, budgetMin: 90, basis: 'history 9 items', levers: ['API-first: x', 'one login session per tester: y'], tasks: [{ code: 'W2', p50: 30, p90: 50, checks: 9 }, { code: 'W3', p50: 12, p90: 20, checks: 4 }, { code: 'W1', p50: 5, p90: 9, checks: 2 }] }
const go = async (withPlan, args = {}) => { const logs = [], { calls, agent } = _mock((p, o) => o.label === 'test:W1' || o.label === 'test:W2' || o.label === 'test:W3' ? _res(o.label.slice(5), [_ck('C1', 'PASS')]) : /^close/.test(o.label) ? _ok('published') : undefined)
 const cfg = 'CONFIG {"models":null,"roles":{},"qaLanes":null}'
 const out = await run({ runDir: 'C:/runs/P', ..._kl, items: [_item('W1', ''), _item('W2', ''), _item('W3', '')], ...args }, async (p, o) => /^record-args/.test(o.label) ? _ok(`RECORDED\n${cfg}${withPlan ? `\nPLAN ${JSON.stringify(plan)}\n${plan.line}` : ''}`) : agent(p, o), (m) => logs.push(m), _n, null).catch((e) => ({ err: e.message }))
 return { calls, out, logs } }
const a = await go(true), b = await go(false), c = await go(true, { maxMinutes: 30 })
const starts = a.calls.filter((x) => /^test:/.test(x.label)).map((x) => x.label.slice(5))
console.log(`order:${starts.join(',') === 'W2,W3,W1'}`)
console.log(`pool:${a.logs.some((l) => /web 3 \(x2\)/.test(l)) && !a.calls.some((x) => /^capacity:/.test(x.label)) && b.logs.some((l) => /web 3 \(x5\)/.test(l))}`)
console.log(`budget:${a.out.budget && a.out.budget.capMinutes === 90 && a.out.budget.plan.budgetMin === 90 && c.out.budget.capMinutes === 30 && !b.out.budget.capMinutes}`)
console.log(`line:${a.logs.some((l) => l === plan.line)}`)
const tw = a.calls.find((x) => x.label === 'test:W2')
console.log(`prompt:${/PLAN: about 30 min \(p90 50\) for 9 checks\. Fastest safe path: API-first: x; one login session per tester: y/.test(tw.prompt) && !/PLAN: about/.test(b.calls.find((x) => x.label === 'test:W2').prompt)}`)
console.log(`record:${a.calls.some((x) => x.label === 'plan-record' && /plan -Record -RunDir 'C:\/runs\/P'/.test(x.prompt))}`)
'@
Expect-Each (Invoke-Js tp-testy $js $wf) 'testy.js reads the plan: # (order longest first; pool per lane without a capacity step, old launch unchanged; budget from the plan, args.maxMinutes wins; PLAN line; prompt block; plan -Record step)' 'order', 'pool', 'budget', 'line', 'prompt', 'record' -Show 8
Remove-TestKit $k
Complete-Tests
