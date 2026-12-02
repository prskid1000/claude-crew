#Requires -Version 7
<#
testplan.ps1: predicted test minutes per task for /testy, learned from every finished run (bossy.ps1 plan; owner 2026-11-30 "90-min cap only
will not work ... make this planning part of kit so it improves and speeds up with time"; dot-sourced by bossy.ps1 from skills/bossy/adapters/).
Usage: bossy.ps1 plan -Workflow testy (-RunDir <dir> | -Tasks <ids> [-Lane <lane>]) [-Target <env>] [-Model <tester model>] [-Devices <n>]
  [-Capacity web=4,api=6] [-Out <file>] [-Json]    predict (items: the run's run.json, else the newest guide naming each task id)
  plan -Record -RunDir <dir>    after a run: actual against predicted per task into .state/qa-times.jsonl (the next plan learns from it)
  Also: launch -Self for testy.js writes <runDir>/plan.json and prints its PLAN line; supervise hook Get-KitSuperviseFlagsPlan
  (TEST OVER P90); dashboard rows Get-KitPlanDayRows.
Exit codes: 0 ok · 1 problem · 2 usage.
Sections: L13 plan · L135 record · L177 watch
#>
# ---- plan: guide -> checks by kind, history -> minutes per check, pool + order + wall p50 / p90
$script:KitPlanKinds = 'api', 'ui', 'app'
function Get-KitPlanLaneKind([string]$Lane) {   # a lane name -> api | ui | app (qa.lanes.<lane>.kind: web -> ui, phone words -> app)
  $k = "$(Get-KitSetting "qa.lanes.$Lane.kind" $Lane)".ToLower()
  if ($k -match 'api') { 'api' } elseif ($k -match 'app|phone|android|ios|device|mobile') { 'app' } else { 'ui' }
}
# checks of a testing doc by kind: the table header says it (UI steps / request / device), else the lane's kind
function Get-KitPlanGuide([string]$File, [string]$Lane = '') {
  if (-not $File -or -not (Test-Path -LiteralPath $File)) { return $null }
  $lk = Get-KitPlanLaneKind $Lane; $n = @{ api = 0; ui = 0; app = 0 }; $hdr = ''
  foreach ($gl in [IO.File]::ReadAllLines($File)) {
    if ($gl -match '^\s*\|\s*#\s*\|') { $hdr = $gl; continue }
    if ($hdr -and $gl -match '^\s*\|\s*[A-Za-z]{0,3}\d+[a-z]?\s*\|') {
      $kd = if ($hdr -match '(?i)phone|device|android|\bios\b|app steps') { 'app' } elseif ($hdr -match '(?i)\bapi\b|request|endpoint|curl|http') { 'api' } elseif ($hdr -match '(?i)\bui\b|screen|click|steps') { 'ui' } else { $lk }
      $n[$kd]++ } }
  $t = $n.api + $n.ui + $n.app; if (-not $t) { return $null }
  @{ checks = $t; api = $n.api; ui = $n.ui; app = $n.app }
}
# the newest guide of a qa run that names the task id in its Tasks row
function Find-KitPlanGuide([string]$Id) {
  $n = 0
  foreach ($g in @(Get-ChildItem (Get-KitPath qa-runs) -Filter '*.md' -File -Recurse -Depth 2 -ErrorAction SilentlyContinue | Where-Object { $_.Directory.Name -eq 'guides' } | Sort-Object LastWriteTime -Descending)) {
    if (($n++) -gt 400) { break }
    if (Select-String -LiteralPath $g.FullName -Pattern "^\|\s*Tasks\s*\|.*\b$([regex]::Escape($Id))\b" -Quiet) { return $g.FullName } }
}
function Get-KitPlanEwma([double[]]$V) { $m = $V[0]; foreach ($x in $V) { $m += 0.3 * ($x - $m) }; $m }
function Get-KitPlanRows([datetime]$Now = (Get-KitNow)) {   # item rows of past runs, clean ones only (a NOT_TESTED-heavy run's time says nothing)
  @(Read-KitLog qa-times $Now.AddDays(-90) | Where-Object { $_.event -eq 'item' -and $_.clean -and [double]$_.minutes -gt 0 -and [double]$_.checks -gt 0 } | ForEach-Object {
      $a = @{ api = [int]$_.api; ui = [int]$_.ui; app = [int]$_.app }; $_ | Add-Member -Force NoteProperty dom ((@('ui', 'api', 'app') | Sort-Object { -$a[$_] })[0]); $_ })
}
# minutes per check by kind: EWMA (p50) and p90 of the past items dominated by that kind (the tester's model when it has enough), else the defaults
function Get-KitPlanRates($Rows, [string]$Model) {
  $setup = [double](Get-KitParam 'plan.setupMin'); $need = [int](Get-KitParam 'plan.minHistory'); $f90 = [double](Get-KitParam 'plan.p90Factor'); $o = @{}
  foreach ($k in $script:KitPlanKinds) {
    $d = [double](Get-KitParam "plan.minPerCheck.$k"); $rk = @($Rows | Where-Object { $_.dom -eq $k } | Sort-Object at)
    $pm = @($rk | Where-Object { $Model -and "$($_.model)" -eq $Model }); $byModel = $pm.Count -ge $need; $use = if ($byModel) { $pm } else { $rk }
    $v = [double[]]@($use | ForEach-Object { [math]::Max(0.05, ([double]$_.minutes - $setup) / [math]::Max(1.0, [double]$_.checks)) })
    if ($v.Count -ge $need) {
      $p50 = Get-KitPlanEwma $v; $p90 = [math]::Max((Get-KitQuantile $v 0.9), 1.2 * $p50); if ($v.Count -lt 5) { $p90 = [math]::Max($p90, $f90 * $p50) }
      $o[$k] = @{ p50 = $p50; p90 = $p90; n = $v.Count; src = "history n=$($v.Count)$(if ($byModel) { ", model $Model" })" } }
    else { $o[$k] = @{ p50 = $d; p90 = $d * $f90; n = $v.Count; src = "default $d min/check" } }
  }
  $o
}
# run-wall error: actual / predicted p50 (EWMA of the last runs, kept 0.7 to 2.5): queueing and RAM waits the per-task sums miss
function Get-KitPlanWallFactor([datetime]$Now = (Get-KitNow)) {
  $r = [double[]]@(Read-KitLog qa-times $Now.AddDays(-60) | Where-Object { $_.event -eq 'run' -and [double]$_.p50 -gt 0 -and [double]$_.minutes -gt 0 } | Sort-Object at | ForEach-Object { [double]$_.minutes / [double]$_.p50 })
  if ($r.Count -lt [int](Get-KitParam 'plan.minHistory')) { return 1.0 }; [math]::Min(2.5, [math]::Max(0.7, (Get-KitPlanEwma $r)))
}
function Get-KitPlanMakespan([double[]]$Mins, [int]$Pool) {   # longest first onto the earliest free slot
  $slot = [double[]]::new([math]::Max(1, $Pool)); foreach ($m in @($Mins | Sort-Object -Descending)) { $i = 0; for ($j = 1; $j -lt $slot.Count; $j++) { if ($slot[$j] -lt $slot[$i]) { $i = $j } }; $slot[$i] += $m }
  ($slot | Measure-Object -Maximum).Maximum
}
function Get-KitPlanCapacity([string]$Lane, [string]$Override) {   # seats the free RAM allows (pokey.ps1 seat capacity), else qa.lanes.<lane>.parallel, else 5
  foreach ($kv in @("$Override" -split '[,;]' | Where-Object { $_ -match '=' })) { $p = $kv -split '=', 2; if ($p[0].Trim() -eq $Lane -and $p[1] -as [int]) { return [int]$p[1] } }
  $cf = [int](Get-KitSetting "qa.lanes.$Lane.parallel" 0); if ($cf -gt 0) { return $cf }   # a configured cap beats free RAM (testy.js par)
  $c = try { [int]((@(& $KitCmd.qa seat capacity -Kind $Lane *>&1 | ForEach-Object { "$_" }) -join "`n" | Select-String 'CAPACITY \S+ (\d+)').Matches[0].Groups[1].Value) } catch { 0 }
  if ($c -gt 0) { $c } else { 5 }
}
# items: @{ code; lane; guideFile; model } -> the plan object
function Get-KitTestPlan($Items, [string]$Target, [string]$Model, [int]$Devices, [string]$Capacity) {
  $rows = Get-KitPlanRows; $setup = [double](Get-KitParam 'plan.setupMin'); $dc = [int](Get-KitParam 'plan.defaultChecks'); $tasks = @(); $cache = @{}
  foreach ($it in @($Items)) {
    $lane = if ($it.lane) { "$($it.lane)" } else { "$((Get-KitProps (Get-KitSetting 'qa.lanes' ([pscustomobject]@{ web = 1 }))).Name | Select-Object -First 1)" }
    $mo = if ($it.model) { "$($it.model)" } else { $Model }; if (-not $cache[$mo]) { $cache[$mo] = Get-KitPlanRates $rows $mo }; $rt = $cache[$mo]
    $g = Get-KitPlanGuide "$($it.guideFile)" $lane; $unk = -not $g
    if ($unk) { $lk = Get-KitPlanLaneKind $lane; $g = @{ checks = $dc; api = 0; ui = 0; app = 0 }; $g[$lk] = $dc }
    $p50 = $setup; $p90 = $setup; foreach ($k in $script:KitPlanKinds) { $p50 += [int]$g[$k] * $rt[$k].p50; $p90 += [int]$g[$k] * $rt[$k].p90 }
    $uses = @($script:KitPlanKinds | Where-Object { [int]$g[$_] })
    $tasks += [pscustomobject]@{ code = "$($it.code)"; lane = $lane; model = $mo; checks = [int]$g.checks; api = [int]$g.api; ui = [int]$g.ui; app = [int]$g.app; needs = @(if ([int]$g.app -gt 0) { 'phone' })
      p50 = [math]::Round($p50, 1); p90 = [math]::Round($p90, 1); basis = $(if ($unk) { "no doc: $dc checks assumed" } else { @($uses | ForEach-Object { "$_ $($rt[$_].src)" }) -join '; ' }); defaults = @($uses | Where-Object { $rt[$_].n -lt [int](Get-KitParam 'plan.minHistory') }) } }
  $factor = Get-KitPlanWallFactor; $maxPool = [int](Get-KitParam 'plan.maxPool'); $pool = [ordered]@{}; $w50 = 0.0; $w90 = 0.0; $d50 = 0.0; $d90 = 0.0; $order = @()
  # lane-bound lanes (phones: one task per device) first, then the lanes with the most minutes; inside a lane the longest task first
  $lanes = @($tasks | Group-Object lane | Sort-Object @{ Expression = { if (Get-KitSetting "qa.lanes.$($_.Name).devices" $null) { 0 } else { 1 } } }, @{ Expression = { -($_.Group | Measure-Object p50 -Sum).Sum } })
  foreach ($l in $lanes) {
    $dev = [bool](Get-KitSetting "qa.lanes.$($l.Name).devices" $null)
    $pl = if ($dev) { [math]::Max(1, [math]::Min($l.Count, $Devices)) } else { [math]::Max(1, [math]::Min([math]::Min($l.Count, $maxPool), (Get-KitPlanCapacity $l.Name $Capacity))) }
    $pool[$l.Name] = $pl; $order += @($l.Group | Sort-Object { -$_.p50 } | ForEach-Object code)
    $m50 = Get-KitPlanMakespan ([double[]]@($l.Group | ForEach-Object p50)) $pl; $m90 = Get-KitPlanMakespan ([double[]]@($l.Group | ForEach-Object p90)) $pl
    if ($dev) { $d50 += $m50; $d90 += $m90 } else { $w50 = [math]::Max($w50, $m50); $w90 = [math]::Max($w90, $m90) } }   # device lanes run in turn (testy.js), the rest in parallel
  $w50 = [math]::Max($w50, $d50); $w90 = [math]::Max($w90, $d90)
  $w50 = [math]::Round($w50 * $factor, 1); $w90 = [math]::Round([math]::Max($w90 * $factor, $w50), 1)
  $mp = [double](Get-KitParam 'plan.marginPct'); $budget = [int][math]::Ceiling($w90 + [math]::Max([double](Get-KitParam 'plan.marginFloorMin'), $w90 * $mp / 100))
  $dflt = @($tasks | ForEach-Object defaults | Select-Object -Unique)
  $basis = if ($rows.Count -ge [int](Get-KitParam 'plan.minHistory') -and -not $dflt.Count) { "history $($rows.Count) items" } elseif ($rows.Count) { "history $($rows.Count) items, defaults for $($dflt -join ', ') (too few past checks)" } else { 'defaults (no history): conservative minutes per check, p90 x' + (Get-KitParam 'plan.p90Factor') }
  $lev = @('API-first: an API call answers a check where the doc allows it, the screen only for what the call cannot show', 'one login session per tester: sign in once, reuse the context for every check')
  $ph = @($tasks | Where-Object { @($_.needs) -contains 'phone' } | ForEach-Object code)   # lane needs per task: a phone check never ends NOT_TESTED while a lane can boot
  if ($ph.Count -and "$(Get-KitSetting 'devices.type' 'none')" -ne 'none') { $lev += "phone lane needed by $($ph -join ', '): the lead runs phoney.ps1 acquire (about $(Get-KitSetting 'devices.phoneGB' 4.5) GB a lane, RAM gate) and boots one before any NOT_TESTED; NOT_TESTED phone-only only after a failed boot or for hardware the emulator lacks" }
  if ($pool.Count -and @($pool.Values | Where-Object { $_ -gt 1 }).Count) { $lev += "parallel testers: $(@($pool.Keys | ForEach-Object { "$_ x$($pool[$_])" }) -join ', ') (free RAM and seats; max $maxPool a lane)" }
  $o = [ordered]@{ workflow = 'testy'; target = $Target; at = (Get-KitStamp); basis = $basis; wallFactor = [math]::Round($factor, 2); tasks = $tasks; order = $order; pool = $pool; wallP50 = $w50; wallP90 = $w90; marginPct = $mp; budgetMin = $budget; levers = $lev }
  $o.line = "PLAN testy$(if ($Target) { " $Target" }) · $($tasks.Count) task(s) · pool $(@($pool.Keys | ForEach-Object { "$_ x$($pool[$_])" }) -join ' ') · order $($order -join ' ') · wall p50 $([int][math]::Round($w50)) min, p90 $([int][math]::Round($w90)) min · budget $budget min (p90 + margin, not a fixed cap) · basis: $basis"
  [pscustomobject]$o
}
# the run's items: run.json (-RunDir) or task ids -> guide
function Get-KitPlanItems([string]$RunDir, [string[]]$Tasks, [string]$Lane, [string[]]$Only) {
  if ($RunDir) {
    $rj = try { Get-Content -LiteralPath (Join-Path $RunDir 'run.json') -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json } catch { $null }; if (-not $rj) { return @() }
    return @($rj.items | Where-Object { $_ -and (-not $Only.Count -or $_.code -in $Only) } | ForEach-Object { [pscustomobject]@{ code = $_.code; lane = $_.lane; guideFile = $_.guideFile; model = $_.model } }) }
  @($Tasks | ForEach-Object { [pscustomobject]@{ code = $_; lane = $Lane; guideFile = (Find-KitPlanGuide $_); model = '' } })
}
# launch -Self for testy.js: the plan of the run's items, written to <runDir>/plan.json, its PLAN line + json for the workflow (none: nothing)
function Get-KitLaunchPlanLines($A, [string]$RunDir) {
  try {
    if (-not $RunDir -or -not (Test-Path -LiteralPath (Join-Path $RunDir 'run.json'))) { return @() }
    $it = @(Get-KitPlanItems $RunDir @() '' @($A.only | Where-Object { $_ })); if (-not $it.Count) { return @() }
    $cap = @($A.Keys | Where-Object { $_ -match '^\w+Parallel$' -and [int]$A[$_] -gt 0 } | ForEach-Object { "$($_ -replace 'Parallel$', '')=$($A[$_])" }) -join ','   # testy's own <lane>Parallel args
    $p = Get-KitTestPlan $it "$($A.target)" "$(Get-KitSetting 'models.test' '')" ([int]$(if ($A.lanes) { @($A.lanes).Count } else { 0 })) $cap
    [IO.File]::WriteAllText((Join-Path $RunDir 'plan.json'), ($p | ConvertTo-Json -Depth 8)); $c = [ordered]@{ order = $p.order; pool = $p.pool; wallP50 = $p.wallP50; wallP90 = $p.wallP90; budgetMin = $p.budgetMin; basis = $p.basis; levers = @($p.levers | Select-Object -First 2); tasks = @($p.tasks | ForEach-Object { [ordered]@{ code = $_.code; checks = $_.checks; p50 = $_.p50; p90 = $_.p90 } }) }
    @("PLAN $($c | ConvertTo-Json -Compress -Depth 5)", $p.line)   # the relay stays short: only what testy.js reads
  } catch { @() }
}
function Invoke-Plan {
param([ValidateSet('testy')][string]$Workflow = 'testy', [string]$RunDir, [string[]]$Tasks, [string]$Lane = '', [string]$Target = '', [string]$Model = '', [int]$Devices = 0, [string]$Capacity = '', [string]$Out = '', [switch]$Record, [switch]$Json)
if ($Record) { if (-not $RunDir) { 'usage: plan -Record -RunDir <dir>'; exit 2 }; Add-KitPlanRecord $RunDir; return }
$ids = @(Split-KitList $Tasks); if (-not $RunDir -and -not $ids.Count) { 'usage: plan -Workflow testy (-RunDir <dir> | -Tasks <ids>) [-Target <env>] [-Model <m>] [-Devices <n>] [-Capacity web=4] [-Out <file>] [-Json] | -Record -RunDir <dir>'; exit 2 }
$it = @(Get-KitPlanItems $RunDir $ids $Lane @()); if (-not $it.Count) { 'plan: no items (run.json has none, or no task ids)'; exit 1 }
$p = Get-KitTestPlan $it $Target $Model $Devices $Capacity
if (-not $Out -and $RunDir) { $Out = Join-Path $RunDir 'plan.json' }; if ($Out) { [IO.File]::WriteAllText($Out, ($p | ConvertTo-Json -Depth 8)) }
if ($Json) { $p | ConvertTo-Json -Depth 8; return }
$p.line; foreach ($t in $p.tasks) { "  $($t.code) [$($t.lane)] $($t.checks) checks (api $($t.api) ui $($t.ui) app $($t.app))$(if (@($t.needs).Count) { " needs $(@($t.needs) -join ',')" }): p50 $($t.p50) p90 $($t.p90) min; $($t.basis)" }; foreach ($l in $p.levers) { "  lever: $l" }
}

# ---- record: actual minutes per task against the prediction -> .state/qa-times.jsonl (the next plan and the dashboard read it)
function Get-KitPlanItemTimes([string]$Dir, $RunStart) {   # the tester's first folder (evidence / scripts / shots) to its last results file
  $rs = @('results.json', 'results-retry.json') | ForEach-Object { Get-Item -LiteralPath (Join-Path $Dir $_) -ErrorAction SilentlyContinue } | Where-Object { $_ } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
  if (-not $rs) { return $null }
  $b = @(Get-ChildItem -LiteralPath $Dir -Directory -ErrorAction SilentlyContinue | ForEach-Object CreationTime); if (-not $b.Count) { $b = @((Get-Item -LiteralPath $Dir).CreationTime) }
  $st = ($b | Measure-Object -Minimum).Minimum; if ($RunStart -and $st -lt $RunStart) { $st = $RunStart }
  [pscustomobject]@{ start = $st; end = $rs.LastWriteTime; minutes = [math]::Round(($rs.LastWriteTime - $st).TotalMinutes, 1) }
}
# a recorded item's actuals behind the plan defaults (once per item: Add-KitPlanRecord skips recorded codes): checks per doc, clean
# minutes per check of its dominant kind, actual / predicted p50
function Add-KitPlanItemObs($G, [double]$Minutes, $Pt, [bool]$Clean) {
  Add-KitParamObs 'plan.defaultChecks' ([double]$G.checks); if (-not $Clean -or -not [int]$G.checks) { return }
  $dom = @('ui', 'api', 'app' | Sort-Object { -[int]$G[$_] })[0]
  Add-KitParamObs "plan.minPerCheck.$dom" ([math]::Max(0.05, ($Minutes - [double](Get-KitParam 'plan.setupMin')) / [int]$G.checks))
  if ([double]$Pt.p50 -gt 0) { Add-KitParamObs 'plan.p90Factor' ($Minutes / [double]$Pt.p50) }
}
function Add-KitPlanRecord([string]$RunDir) {
  $rj = try { Get-Content -LiteralPath (Join-Path $RunDir 'run.json') -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json } catch { $null }; if (-not $rj) { 'plan -Record: no run.json'; exit 1 }
  $run = Split-Path $RunDir -Leaf; $pj = try { Get-Content -LiteralPath (Join-Path $RunDir 'plan.json') -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json } catch { $null }
  $rs = try { [datetime]"$($rj.started)" } catch { $null }
  $ls = @(Read-KitJsonFiles (Get-KitPath launches) 'self-*.json' | Where-Object { "$($_.run)" -eq "$run" -or "$($_.run)" -like "$run-w*" } | ForEach-Object { [datetime]$_.at } | Sort-Object -Descending)[0]
  if ($ls -and (-not $rs -or $ls -gt $rs)) { $rs = $ls }   # this launch: an item an earlier launch started counts from here
  $done = @(Read-KitLog qa-times (Get-KitNow).AddDays(-90) | Where-Object { "$($_.qaRun)" -eq $run -and $_.event -eq 'item' } | ForEach-Object code)
  $maxMin = 480; $n = 0; $last = $null; $mins = 0.0
  foreach ($it in @($rj.items)) {
    $dir = Join-Path $RunDir "$($it.code)"; if (-not (Test-Path -LiteralPath $dir) -or "$($it.code)" -in $done) { continue }
    $tm = Get-KitPlanItemTimes $dir $rs; if (-not $tm -or $tm.minutes -le 0 -or $tm.minutes -gt $maxMin) { continue }
    $res = try { Get-Content -LiteralPath (Join-Path $dir 'results.json') -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json } catch { $null }
    $nt = @($res.checks | Where-Object { $_.result -eq 'NOT_TESTED' }).Count; $tot = @($res.checks).Count
    $g = Get-KitPlanGuide "$($it.guideFile)" "$($it.lane)"; $pt = if ($pj) { @($pj.tasks | Where-Object code -eq "$($it.code)")[0] }
    if (-not $g) { if (-not $tot) { continue }; $lk = Get-KitPlanLaneKind "$($it.lane)"; $g = @{ checks = $tot; api = 0; ui = 0; app = 0 }; $g[$lk] = $tot }
    Write-KitLog qa-times item ([ordered]@{ qaRun = $run; code = "$($it.code)"; lane = "$($it.lane)"; model = $(if ($pt) { "$($pt.model)" } else { "$($it.model)" }); checks = [int]$g.checks; api = [int]$g.api; ui = [int]$g.ui; app = [int]$g.app
        minutes = $tm.minutes; p50 = $(if ($pt) { [double]$pt.p50 } else { $null }); p90 = $(if ($pt) { [double]$pt.p90 } else { $null }); notTested = $nt; clean = ($tot -gt 0 -and $nt / $tot -le 0.25) })
    $n++; $mins += $tm.minutes; if (-not $last -or $tm.end -gt $last) { $last = $tm.end }
    try { Add-KitPlanItemObs $g $tm.minutes $pt ($tot -gt 0 -and $nt / $tot -le 0.25) } catch { } }
  if ($n -and $rs -and $last) {
    $wall = [math]::Round(($last - $rs).TotalMinutes, 1)
    if ($wall -gt 0 -and $wall -le 2 * $maxMin) { Write-KitLog qa-times run ([ordered]@{ qaRun = $run; tasks = $n; minutes = $wall; taskMinutes = [math]::Round($mins, 1); p50 = $(if ($pj) { [double]$pj.wallP50 / $(if ([double]$pj.wallFactor -gt 0) { [double]$pj.wallFactor } else { 1.0 }) } else { $null }); p90 = $(if ($pj) { [double]$pj.wallP90 } else { $null }); pool = $(if ($pj) { ($pj.pool | ConvertTo-Json -Compress) } else { '' }) })
      if ([double]$pj.wallP90 -gt 0) { try { Add-KitParamObs 'plan.marginPct' ([math]::Max(0.0, 100 * ($wall - [double]$pj.wallP90) / [double]$pj.wallP90)) } catch { } } } }   # the overrun past p90 the margin must cover
  "plan recorded: $run $n task(s), $([math]::Round($mins, 1)) task-minutes$(if ($pj) { "; wall predicted p50 $($pj.wallP50) p90 $($pj.wallP90) min" } else { '; no plan.json: nothing to compare' })"
}

# ---- watch: a task past its own p90 -> supervise WATCH; the dashboard rows (predicted against actual, error trend)
function Get-KitPlanOverrun([datetime]$Now) {
  foreach ($pf in @(Get-ChildItem (Get-KitPath qa-runs) -Filter 'plan.json' -File -Recurse -Depth 1 -ErrorAction SilentlyContinue | Where-Object { ($Now - $_.LastWriteTime).TotalHours -lt 12 })) {
    $pj = try { Get-Content -LiteralPath $pf.FullName -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json } catch { continue }
    foreach ($t in @($pj.tasks | Where-Object { [double]$_.p90 -gt 0 })) {
      $dir = Join-Path $pf.DirectoryName "$($t.code)"; if (-not (Test-Path -LiteralPath $dir)) { continue }
      $ev = Join-Path $dir 'evidence'; $any = @(Get-ChildItem -LiteralPath $dir -Directory -ErrorAction SilentlyContinue | ForEach-Object CreationTime)
      if (-not $any.Count -or (Test-Path -LiteralPath (Join-Path $dir 'results.json'))) { continue }   # not started, or its result is written
      $lf = Get-ChildItem -LiteralPath $dir -Recurse -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if (-not $lf) { continue }   # nothing written yet
      $m = [int]($Now - ($any | Measure-Object -Minimum).Minimum).TotalMinutes; $quiet = [int]($Now - $lf.LastWriteTime).TotalMinutes
      if ($m -gt [double]$t.p90 -and $quiet -lt 30) { [pscustomobject]@{ run = (Split-Path $pf.DirectoryName -Leaf); code = "$($t.code)"; min = $m; p50 = [double]$t.p50; p90 = [double]$t.p90; basis = "$($t.basis)" } } } }
}
function Get-KitSuperviseFlagsPlan([switch]$AutoFix, [datetime]$At = (Get-Date)) {
  foreach ($o in @(Get-KitPlanOverrun $At)) {
    [pscustomobject]@{ level = 'WATCH'; what = "TEST OVER P90: $($o.run)/$($o.code) $($o.min) min, planned p50 $($o.p50) / p90 $($o.p90) min ($($o.basis))"; kind = 'TEST OVER P90'; who = "qa-$($o.code)"; age = "$($o.min) min"; problem = 'past its own p90'
      action = "Read the tester's last evidence file and board status: waiting on a seat or env -> its holder releases; stuck on one check -> a lead note (lead-notes.md) to skip it NOT_TESTED with its cause; near its budget it hands off" } }
}
function Get-KitPlanDays([datetime]$Now = (Get-Date), [int]$Days = 7) {
  $from = $Now.Date.AddDays(1 - $Days); $rows = @(Read-KitLog qa-times $from | Where-Object { $_.event -eq 'item' -and [double]$_.p50 -gt 0 -and [double]$_.minutes -gt 0 })
  $ds = @(foreach ($i in ($Days - 1)..0) { $dk = $Now.Date.AddDays(-$i).ToString('yyyy-MM-dd'); $r = @($rows | Where-Object { ([datetime]$_.at).ToLocalTime().ToString('yyyy-MM-dd') -eq $dk })
      $pr = [double](($r | Measure-Object p50 -Sum).Sum); $ac = [double](($r | Measure-Object minutes -Sum).Sum)
      [pscustomobject]@{ day = $dk; n = $r.Count; pred = [math]::Round($pr, 1); actual = [math]::Round($ac, 1); err = $(if ($r.Count) { [math]::Round(100 * (($r | ForEach-Object { [math]::Abs([double]$_.minutes - [double]$_.p50) / [double]$_.minutes } | Measure-Object -Average).Average), 0) } else { 0 }); over = @($r | Where-Object { [double]$_.minutes -gt [double]$_.p90 }).Count } })
  [pscustomobject]@{ days = $ds; n = $rows.Count }
}
function Get-KitPlanDayRows($Plan) {
  $ds = @($Plan.days | Where-Object { $_ }); if (-not $Plan -or -not $Plan.n) { return @() }
  $es = if ($e) { $e } else { { param($s) $s } }; $dn = [double]($ds | Measure-Object n -Sum).Sum; $err = [math]::Round($(if ($dn) { (@($ds | ForEach-Object { [double]$_.err * [double]$_.n }) | Measure-Object -Sum).Sum / $dn } else { 0 }), 0);   # per task, not per day (a 1-task day weighed like a 30-task one)
 $ov = [int](($ds | Measure-Object over -Sum).Sum)
  @(@{ hd = 'Test time plan'; g = 'qa'; cn = $Plan.n; ex = (& $es "predicted p50 against actual minutes per task: mean error $err%, $ov task(s) past their p90") }) + @(foreach ($kd in @(@('pred', 'predicted min', ''), @('actual', 'actual min', 'ws'), @('err', 'error %', 'fh l-watch'))) { $kn = $kd[0]
      @{ n = $kd[1]; mk = "plan-$kn-day"; cls = $kd[2]; d = @($ds | ForEach-Object { "$($_.day)" }); v = @($ds | ForEach-Object { [double](Get-KitMember $_ $kn) }); t = $(if ($kn -eq 'err') { "$err" } else { "$([math]::Round((@($ds | ForEach-Object { [double](Get-KitMember $_ $kn) }) | Measure-Object -Sum).Sum))" })
        title = "Test minutes per task, $($kd[1]) per day (.state/qa-times.jsonl, written by bossy.ps1 plan -Record); error % = mean |actual - predicted| / actual: falls as history grows"; tips = @($ds | ForEach-Object { "$($_.n) task(s): predicted $($_.pred) min, actual $($_.actual) min, error $($_.err)%, past p90: $($_.over)" }) } })
}
