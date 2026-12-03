#Requires -Version 7
<#
outcomes.ps1: result signals for the learning loop (dot-sourced by bossy.ps1 from skills/bossy/adapters/): per-task outcome rows
(.state/outcomes.jsonl, one row per state change), their summary (tidy prep digest, dashboard Kit internals), owner decision
patterns -> standing rule proposals; approved rules answer matching decide asks (never deploy, data, prod or customer-visible);
the retro-due rule, open collisions and the tidy verb (from bossy.ps1: its token cap); CI-raised tasks and launched areas for track
(from supervise-resources.ps1: its token cap).
Usage: & <kit>/skills/bossy/bossy.ps1 tidy prep · decide rules [-Propose] [-Approve <ids|all>] [-Revoke <id>] [-Text '<owner words>' -By <person>] [-Json]
Inputs: .state/tasks/*.json, work/waves/*.json, work/launches/self-*.json, work/board/*.json, .state/decisions.jsonl. Outputs: outcomes.jsonl,
standing-rules.json, rules/standing-rules.local.md (approved rules only).
Exit codes: 0 ok · 1 problem · 2 usage (bossy.ps1 decide).
Sections: L16 outcomes · L129 summary · L299 patterns · L336 rules · L482 retro due · L493 tidy · L619 collisions ·
  L637 decisions · L687 run end · L756 decision loops · L905 params · L943 ci tasks · L1008 qa
#>

# ---- outcomes: one row per task state change; tracker-generic (task index, wave reports, launches, decisions)
$script:KitOutcomeKeys = @('kind', 'parent', 'area', 'agents', 'stage', 'mrs', 'qaRuns', 'qaFirstPass', 'qaFails', 'bugs', 'cameBack', 'backWhy', 'backChecks', 'localRounds', 'reviewFix', 'decisions', 'hPromoted', 'hStart', 'hClosed', 'spend', 'doneAt', 'closedAt', 'backAt', 'startAt')
function ConvertTo-KitOutcomeIso($At) { if (-not $At) { return $null }; try { ([datetimeoffset]$At).UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ') } catch { $null } }   # UTC text: sorts and compares as a string
function Get-KitOutcomeHours($From, $To) { if (-not $From -or -not $To) { return $null }; try { [math]::Round(([datetime]$To - [datetime]$From).TotalHours, 1) } catch { $null } }
# a person's answer, not an agent's, a standing rule's or a superseded one
function Get-KitOwnerAnswers {
  $crew = @('coordinator') + @(Get-ChildItem (Join-Path $KitConf.Kit 'agents') -Filter '*.md' -ErrorAction SilentlyContinue | ForEach-Object BaseName)
  $crewRx = "(?i)^($(@($crew | ForEach-Object { [regex]::Escape($_) }) -join '|'))([-_ :]|$)"
  $last = [ordered]@{}; foreach ($r in @(Read-KitLog decisions-log ([datetime]::MinValue))) { if ($r.id -and $r.event -eq 'answered') { $last["$($r.id)"] = $r } }
  $gone = @($last.Values | ForEach-Object { @($_.supersedes) } | Where-Object { $_ })
  @($last.Values | Where-Object { $_.kind -ne 'envfix' -and $_.item -ne 'standing-rules' -and $_.answer -and "$($_.by)" -notmatch $crewRx -and "$($_.source)" -ne 'rule' -and "$($_.by)" -notmatch '^standing rule' -and $_.id -notin $gone })
}
function Get-KitOutcomeContext {
  $c = @{ ix = @{}; agents = @{}; local = @{}; review = @{}; bugs = @{}; decisions = @{}; spend = @{}; startAt = @{} }
  foreach ($x in @(Read-KitJsonFiles (Get-KitPath tasks))) { if ($x.task) { $c.ix["$($x.task)"] = $x } }
  # [Bug] tasks under a task (its count; never its came-back: owner 2026-11-26, a new defect is not the task failing)
  foreach ($x in $c.ix.Values) { if ($x.parent -and ("$($x.spec.kind)" -match '(?i)bug' -or (Test-KitBugName "$($x.spec.title)") -or 'bug' -in @($x.tags))) { $c.bugs["$($x.parent)"] = @(@($c.bugs["$($x.parent)"]) + "$($x.task)") } }
  # local rounds = the Rows of the goals doc's Rounds table (devtools.py ROUNDS_TABLE), its newest published version
  $c.goals = @{}; $rx = '(?im)^\|\s*Round\s*\|\s*Date\s*\|\s*Cases run\s*\|\s*Result\s*\|\s*Bugs found\s*\|\s*Fix commit\s*\|\s*Retest\s*\|[^\n]*\n\|[-:| ]+\|[ \t]*\n?((?:\|[^\n]*\n?)*)'
  foreach ($t in $c.ix.Keys) { $pf = Join-Path (Get-KitPath published) "$($t -replace '[^\w.-]+', '_')_testing-ai.json"
    if (Test-Path -LiteralPath $pf) { try { $b = "$(@((Get-Content -LiteralPath $pf -Raw | ConvertFrom-Json).rounds)[-1].body)"; if ($b -match $rx) { $c.goals[$t] = @($Matches[1] -split '\r?\n' | Where-Object { $_.Trim() }).Count } } catch { } } }
  foreach ($w in @(Read-KitJsonFiles (Get-KitPath waves))) {
    foreach ($p in @(Get-KitProps $w.agents)) { foreach ($t in @($p.Value.done | Where-Object { $_ })) {
      $c.agents[$t] = @(@($c.agents[$t]) + $p.Name | Where-Object { $_ } | Select-Object -Unique)
      $c.local[$t] = [int]$c.local[$t] + [int]$p.Value.localRounds; $c.review[$t] = [int]$c.review[$t] + [int][bool]$p.Value.fixedRound } }
  }
  foreach ($d in @(Get-KitOwnerAnswers | Where-Object task)) { $c.decisions["$($d.task)"] = [int]$c.decisions["$($d.task)"] + 1 }
  $ids = @($c.ix.Keys); $selfs = @(Read-KitJsonFiles (Get-KitPath launches) 'self-*.json')
  foreach ($l in @($selfs | Where-Object { $_.at -and "$($_.script)" -match 'buildy' })) {   # agent start: the first build run naming the task
    $raw = "$($l.argsRaw)$(if (-not $l.argsRaw) { $l.args | ConvertTo-Json -Compress -Depth 8 })"; $la = ConvertTo-KitOutcomeIso $l.at
    foreach ($t in @($ids | Where-Object { $raw.Contains($_) })) { if (-not $c.startAt[$t] -or $la -lt $c.startAt[$t]) { $c.startAt[$t] = $la } }
  }
  foreach ($l in @($selfs | Where-Object { [double]$_.spent -gt 0 })) {   # a run's spend split over the tasks its args name
    $raw = "$($l.argsRaw)$(if (-not $l.argsRaw) { $l.args | ConvertTo-Json -Compress -Depth 8 })"; $hit = @($ids | Where-Object { $raw.Contains($_) })
    foreach ($t in $hit) { $c.spend[$t] = [double]$c.spend[$t] + [double]$l.spent / $hit.Count }
  }
  # agents outside a workflow (owner 2026-11-27: Agent-tool spawns on the board, their run without a launch record): a devy's join = the
  # task's agent start, each row's spend split over the tasks its items name (a workflow's agents: its launch record above)
  $wfRun = Get-KitWorkflowRunNames
  foreach ($b in @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_.items -and $_.joined -and -not $wfRun.ContainsKey("$($_.run)") -and "$($_.transcript)" -notmatch '[\\/]workflows[\\/]' })) {
    $hit = @($ids | Where-Object { "$($b.items)".Contains($_) }); $bj = ConvertTo-KitOutcomeIso $b.joined
    foreach ($t in $hit) { $c.spend[$t] = [double]$c.spend[$t] + [double]$b.spend / $hit.Count; if ("$($b.type)" -eq 'devy' -and (-not $c.startAt[$t] -or $bj -lt $c.startAt[$t])) { $c.startAt[$t] = $bj } }
  }
  $c
}
# every name a workflow's board agents join with: launch record run, its transcript folder, its QA runDir (checky rows); usage runs and ids
function Get-KitWorkflowRunNames($U = $null) { if (-not $U -and (Get-Command Read-KitUsageResult -ErrorAction SilentlyContinue)) { $U = Read-KitUsageResult }; $wf = @{}; $leaf = { param($p) if ("$p") { Split-Path "$p".TrimEnd('\', '/') -Leaf } }   # launch records age out (72 h) before board rows: the usage runs keep the rest
  foreach ($l in @(Read-KitJsonFiles (Get-KitPath launches) 'self-*.json')) { foreach ($n in @("$($l.run)", (& $leaf $l.wfDir), (& $leaf $l.runDir), (& $leaf $l.args.runDir))) { if ($n) { $wf["$n"] = 1 } } }
  foreach ($r in @($U.runs | Where-Object { $_ })) { foreach ($n in @(@($r.run, $r.id) + @($r.ids))) { if ($n) { $wf["$n"] = 1 } } }; $wf }
function Get-KitTaskOutcome($Ix, $Ctx) {
  $t = "$($Ix.task)"; $tr = $Ix.track; $runs = @($Ix.envRuns | Where-Object { $_ }); $last = $runs | Select-Object -Last 1
  $clean = { param($r) $r -and [int]$r.fail -eq 0 -and [int]$r.notTested -eq 0 -and [int]$r.pass -gt 0 }
  # came back = its own checks failed in QA (envRuns fail: pokey finalize counts own defects only), else reopened (MRs after promoted)
  $own = @($runs | Where-Object { [int]$_.fail -gt 0 }); $fails = $own.Count; $why = if ($fails) { 'qa' } elseif ($tr.reopenedAt) { 'reopened' } else { '' }
  $bugs = @(@($Ctx.bugs[$t]) + @($runs | ForEach-Object { "$($_.bug)" }) | Where-Object { $_ } | Select-Object -Unique).Count   # [Bug] tasks under it + the ones its runs raised
  $stage = if ($last) { if ([int]$last.fail) { 'failedTesting' } elseif (& $clean $last) { 'passed' } else { 'untested' } } elseif (@($tr.liveOn | Where-Object { $_ }).Count) { 'deployed' } elseif ($tr.done) { 'promoted' } elseif (@($tr.mrs | Where-Object { $_ }).Count) { 'review' } else { 'open' }
  [ordered]@{ task = $t; kind = "$($Ix.spec.kind)"; parent = "$($Ix.parent)"
    area = @(@($tr.mrs | Where-Object { $_ }) | ForEach-Object { Get-KitRepoName ((("$_" -split '[!#]')[0] -split '/')[-1]) } | Sort-Object -Unique) -join ','
    agents = @($Ctx.agents[$t] | Where-Object { $_ }); stage = $stage; mrs = @($tr.mrs | Where-Object { $_ }).Count; qaRuns = $runs.Count
    qaFirstPass = $(if ($runs.Count) { [bool](& $clean $runs[0]) } else { $null }); qaFails = $fails; bugs = $bugs
    cameBack = [bool]$why; backWhy = $why; backChecks = @($own | ForEach-Object { @($_.failIds) } | Where-Object { $_ } | Select-Object -Unique) -join ','
    localRounds = [math]::Max([int]$Ctx.local[$t], [int]$Ctx.goals[$t]); reviewFix = [int]$Ctx.review[$t]
    decisions = [int]$Ctx.decisions[$t]; hPromoted = $(if ($tr.done) { Get-KitOutcomeHours $tr.created $tr.doneAt })
    hStart = $(if ($tr.done) { Get-KitOutcomeHours (@(@($Ctx.startAt[$t], (ConvertTo-KitOutcomeIso $tr.created)) | Where-Object { $_ } | Sort-Object)[0]) $tr.doneAt })   # agent start (a build run, else the first track add) -> promoted
    hClosed = $(if ($stage -eq 'passed') { Get-KitOutcomeHours $tr.created $last.at }); spend = [int][math]::Round([double]$Ctx.spend[$t])
    doneAt = $(if ($tr.done) { ConvertTo-KitOutcomeIso $tr.doneAt }); closedAt = $(if ($stage -eq 'passed') { ConvertTo-KitOutcomeIso $last.at })   # the day chart's points
    backAt = @(@(ConvertTo-KitOutcomeIso $tr.reopenedAt) + @($runs | Where-Object { [int]$_.fail -gt 0 } | ForEach-Object { ConvertTo-KitOutcomeIso $_.at }) | Where-Object { $_ } | Sort-Object)[0]
    startAt = @(@($Ctx.startAt[$t], (ConvertTo-KitOutcomeIso $tr.created)) + @($runs | ForEach-Object { ConvertTo-KitOutcomeIso $_.at }) | Where-Object { $_ } | Sort-Object)[0]   # the KPI tiles after a stats reset: tasks started since (test-only: its first QA run)
    seen = $(if ($Ix.updated) { (Get-KitStamp stored ([datetime]$Ix.updated)) }) }   # the task's last change (window); not in the row signature
}
function Read-KitOutcomeRows { $f = Get-KitPath outcomes; if (Test-Path -LiteralPath $f) { foreach ($l in [IO.File]::ReadAllLines($f)) { try { $l | ConvertFrom-Json } catch {} } } }
# rows changed since the last sweep (-All: every task); cumulative fields never shrink (wave reports and launches age out)
function Update-KitOutcomes([switch]$All) {
  $t0 = Get-Date; $stampFile = Get-KitPath outcomes-sweep -Create
  $stamp = if (-not $All -and (Test-Path -LiteralPath $stampFile)) { try { [datetime](Get-Content -LiteralPath $stampFile -Raw).Trim() } catch { $null } }
  $fresh = { param($n, $f) @(Get-ChildItem -LiteralPath (Get-KitPath $n) -Filter $f -File -ErrorAction SilentlyContinue | Where-Object { -not $stamp -or $_.LastWriteTime -gt $stamp }).Count }
  if ($stamp -and -not ((& $fresh tasks '*.json') + (& $fresh waves '*.json') + (& $fresh launches 'self-*.json') + @(Get-ChildItem -LiteralPath (Get-KitPath board) -Filter '*.json' -File -ErrorAction SilentlyContinue | Where-Object { -not $stamp -or $_.LastWriteTime -gt $stamp } | Where-Object { (Get-Content -LiteralPath $_.FullName -Raw) -match '"status":\s*"left"' }).Count)) { Set-Content -LiteralPath $stampFile (Get-KitStamp stored $t0); return 0 }
  $ctx = Get-KitOutcomeContext
  $n = Invoke-KitLocked (Get-KitPath outcomes -Create) {   # supervise and tidy prep: one sweep at a time, else duplicate rows
  $prev = @{}; foreach ($r in @(Read-KitOutcomeRows)) { if ($r.task) { $prev["$($r.task)"] = $r } }
  $n = 0; $sig = { param($o) ($script:KitOutcomeKeys | ForEach-Object { "$(@(Get-KitMember $o $_ | ForEach-Object { if ($_ -is [datetime]) { ConvertTo-KitOutcomeIso $_ } else { $_ } }) -join ',')" }) -join '|' }   # a read-back row holds times as DateTime
  foreach ($ix in $ctx.ix.Values) {
    $row = Get-KitTaskOutcome $ix $ctx; $p = $prev[$row.task]
    if ($p) { foreach ($k in 'localRounds', 'reviewFix', 'decisions', 'spend') { $row[$k] = [math]::Max([int]$row[$k], [int](Get-KitMember $p $k)) }; $row.agents = @(@($p.agents) + @($row.agents) | Where-Object { $_ } | Select-Object -Unique)
      if ($p.startAt -and (-not $row.startAt -or (ConvertTo-KitOutcomeIso $p.startAt) -lt $row.startAt)) { $row.startAt = ConvertTo-KitOutcomeIso $p.startAt   # a start never moves later (its launch file ages out)
        if ($null -ne $row.hStart -and $row.doneAt) { $row.hStart = [math]::Max([double]$row.hStart, [double](Get-KitOutcomeHours $row.startAt $row.doneAt)) } } }   # nor do its hours shrink (13.8 h read 0.2 h, 2026-12-02)
    if ($p -and (& $sig $p) -eq (& $sig $row)) { continue }
    Write-KitLog outcomes 'state' $row; $n++
  }
  $n }
  Set-Content -LiteralPath $stampFile (Get-KitStamp stored $t0); $n
}
# supervise hook: every 30 min (lib.ps1 New-KitSweep; 1.5-3 s while tasks change; tidy prep runs its own), only when a task, wave or launch file changed
function Get-KitSuperviseFlagsOutcomes([switch]$AutoFix) { if (-not (Within 'outcomes')) { return }; try { $null = Update-KitOutcomes } catch { [pscustomobject]@{ level = 'WATCH'; what = "outcomes sweep failed: $($_.Exception.Message)"; action = 'bossy.ps1 tidy prep reruns it; else a kitty (kind fix)' } }; Get-KitMrSpreadFlags }
# multi-repo tasks (rechy-5: 2 MRs p50 2.7 h vs 1 MR 36 min): an open task's first MR per repo opened more than track.mrSpreadMinutes apart
# -> one WATCH per task; open times cached per ref (one mr.get each, at most 10 new per sweep: a first sweep stays short)
function Get-KitMrSpreadFlags {
  $cf = Join-Path (Get-KitPath cache -Create) 'mr-opened.json'; $op = @{}; if (Test-Path -LiteralPath $cf) { try { $op = Get-Content -LiteralPath $cf -Raw | ConvertFrom-Json -AsHashtable } catch { } }; if ($op -isnot [hashtable]) { $op = @{} }   # an empty file reads as null
  if (-not $op.flagged) { $op.flagged = @() }; $lim = [double](Get-KitParam 'track.mrSpreadMinutes'); $new = 0
  foreach ($o in @((Read-KitTracking).tasks.Values | Where-Object { $_ -and -not $_.done -and "$($_.task)" -notin $op.flagged -and @($_.mrs | Where-Object { $_ }).Count -ge 2 })) {
    $first = @{}; $cut = $false; $new0 = $new
    # a repo's lowest iid is its first MR: one host call per repo (27 refs over 3 tasks took 3 sweeps of 10 calls, 2026-11-25)
    foreach ($ref in @($o.mrs | Where-Object { "$_" -match '^[\w./-]+!\d+$' } | Group-Object { ("$_" -split '!')[0] } | ForEach-Object { @($_.Group | Sort-Object { [long](("$_" -split '!')[1]) })[0] })) { $rp, $n = "$ref" -split '!', 2
      if (-not $op.ContainsKey("$ref")) { if ($new -ge 10) { $cut = $true; continue }; $new++; $m = try { Invoke-HostVerb 'mr.get' @{ repo = (Get-HostProject $rp -Raw); n = $n } } catch { $null }; if (-not $m.created_at) { continue }; $op["$ref"] = ConvertTo-KitOutcomeIso $m.created_at }
      $ra = [datetimeoffset]$op["$ref"]; $rn = ($rp -split '/')[-1]; if (-not $first[$rn] -or $ra -lt $first[$rn]) { $first[$rn] = $ra } }
    $at = @($first.Values | Sort-Object)
    if (-not $cut -and $new -gt $new0 -and $at.Count -ge 2) { try { Add-KitParamObs 'track.mrSpreadMinutes' ($at[-1] - $at[0]).TotalMinutes } catch { } }   # once per new MR open time, not every sweep
    if (-not $cut -and $at.Count -ge 2 -and ($sp = [math]::Round(($at[-1] - $at[0]).TotalMinutes)) -gt $lim) { $op.flagged = @(@($op.flagged) + "$($o.task)")
      [pscustomobject]@{ level = 'WATCH'; what = "MR-SPREAD $($o.task): its repos' first MRs opened $sp min apart (over $lim; $(@($first.Keys | Sort-Object) -join ', '))"; action = 'devy opens every MR of a task together and merges each, producers first, once green (crafty ship.md); retro: why the late MR' } }
  }
  if ($new -or $op.flagged.Count) { Write-KitAtomic $cf ($op | ConvertTo-Json -Depth 4 -Compress) }
}

# ---- summary: worst areas, repeat causes, most fix rounds (tidy prep digest, dashboard)
function Get-KitOutcomeStats([int]$Days = (Get-KitParam 'outcomes.days'), [datetime]$StatsFrom = [datetime]::MinValue) {   # the page: Get-KitStatsCutoff
  $since = (Get-Date).AddDays(-$Days); if ($StatsFrom -gt $since) { $since = $StatsFrom }; $last = @{}; $allRows = @(Read-KitOutcomeRows)
  foreach ($r in $allRows) { $w = @($r.seen, $r.at | Where-Object { $_ })[0]; if ($r.task) { if ($w -and [datetime]$w -ge $since) { $last["$($r.task)"] = $r } else { $last.Remove("$($r.task)") } } }
  # status per past day (owner 2026-11-25): the rows replayed to each day's end, the same window rule; a day before the first row or StatsFrom: none
  $stageDays = @{}; $byAt = @($allRows | Where-Object { $_.task -and $_.at } | Sort-Object { [datetimeoffset]$_.at }); $asOf = @{}; $ri = 0
  if ($byAt.Count) { foreach ($back in ([math]::Max(2, [int](Get-KitParam 'supervise.statsDays')) - 1)..1) { $dayEnd = [datetimeoffset](Get-Date).Date.AddDays(1 - $back)
      if ($dayEnd -le [datetimeoffset]$byAt[0].at -or $dayEnd.LocalDateTime -le $StatsFrom) { continue }
      while ($ri -lt $byAt.Count -and [datetimeoffset]$byAt[$ri].at -lt $dayEnd) { $asOf["$($byAt[$ri].task)"] = $byAt[$ri]; $ri++ }
      $winFrom = $dayEnd.AddDays(-$Days); if ($StatsFrom -gt $winFrom.LocalDateTime) { $winFrom = [datetimeoffset]$StatsFrom }
      $stageDays[$dayEnd.AddDays(-1).ToString('yyyy-MM-dd')] = @($asOf.Values | Where-Object { [datetimeoffset]@($_.seen, $_.at | Where-Object { $_ })[0] -ge $winFrom } | ForEach-Object { [pscustomobject]@{ id = "$($_.task)"; stage = "$($_.stage)" } }) } }
  $rows = @($last.Values); foreach ($r in $rows) { $r.area = @("$($r.area)" -split ',' | Where-Object { $_ } | ForEach-Object { Get-KitRepoName $_ } | Sort-Object -Unique) -join ',' }   # rows written before alias names
  $qa = @($rows | Where-Object { [int]$_.qaRuns -gt 0 })
  $rounds = { param($r) [math]::Max(0, [int]$r.localRounds - 1) + [int]$r.reviewFix }
  $hp = @($rows | Where-Object { $null -ne $_.hPromoted } | ForEach-Object { [double]$_.hPromoted } | Sort-Object)
  $areas = @($rows | ForEach-Object { $r = $_; foreach ($a in @("$($r.area)" -split ',' | Where-Object { $_ })) { [pscustomobject]@{ area = $a; r = $r } } } | Group-Object area | ForEach-Object {
    $g = @($_.Group.r); $gq = @($g | Where-Object { [int]$_.qaRuns -gt 0 })
    [pscustomobject]@{ area = $_.Name; n = $g.Count; qaN = $gq.Count; firstPass = @($gq | Where-Object qaFirstPass).Count; cameBack = @($g | Where-Object cameBack).Count
      rounds = [int](@($g | ForEach-Object { & $rounds $_ }) | Measure-Object -Sum).Sum; spend = [int](@($g.spend) | Measure-Object -Sum).Sum } } |
    ForEach-Object { $_ | Add-Member -PassThru score ((2 * $_.cameBack) + ($_.qaN - $_.firstPass) + $_.rounds) } | Sort-Object { -$_.score }, area)
  $agents = @($rows | ForEach-Object { $r = $_; foreach ($a in @($r.agents | Where-Object { $_ })) { [pscustomobject]@{ agent = $a; n = & $rounds $r } } } | Group-Object agent |
    ForEach-Object { [pscustomobject]@{ agent = $_.Name; tasks = $_.Count; rounds = [int](@($_.Group.n) | Measure-Object -Sum).Sum } } | Where-Object rounds | Sort-Object { -$_.rounds }, agent)
  $why = @(foreach ($w in @(Read-KitJsonFiles (Get-KitPath waves) | Where-Object { $_.at -and [datetime]$_.at -ge $since })) { foreach ($p in @(Get-KitProps $w.agents)) { foreach ($d in @($p.Value.deferred | Where-Object { $_.reason })) { [pscustomobject]@{ skill = 'outcome'; kind = "$($d.kind)"; text = "$($d.reason)"; ref = "$($w.run)/$($p.Name)" } } } })
  $causes = @(Get-KitSignalGroups $why @() ([double](Get-KitParam 'outcomes.causeSimilarity')) | Where-Object { $_.n -ge 2 } | Sort-Object { -$_.n })
  # dashboard: one bucket per task, a stacked bar per repo, KPIs with weekly points (the task's promoted day, else its last change)
  $tasks = @(foreach ($r in $rows) { [pscustomobject]@{ id = "$($r.task)"; repos = @("$($r.area)" -split ',' | Where-Object { $_ }); bucket = (Get-KitOutcomeBucket $r); rounds = $(if (Test-KitOutcomeRounds $r) { & $rounds $r })
      week = [int][math]::Floor(((Get-Date) - [datetime]@($r.doneAt, $r.seen, $r.at | Where-Object { $_ })[0]).TotalDays / 7); at = (ConvertTo-KitOutcomeIso @($r.doneAt, $r.seen, $r.at | Where-Object { $_ })[0]); closedAt = (ConvertTo-KitOutcomeIso $r.closedAt); backAt = (ConvertTo-KitOutcomeIso $r.backAt)
      firstPass = [bool]$r.qaFirstPass; qa = [int]$r.qaRuns -gt 0; back = [bool]$r.cameBack; why = "$($r.backWhy)"; backChecks = "$($r.backChecks)"; hPromoted = $r.hPromoted; hStart = $r.hStart; nMr = [int]$r.mrs; stage = "$($r.stage)"
      startAt = $(if ($r.startAt) { ConvertTo-KitOutcomeIso $r.startAt } elseif ($r.doneAt -and $null -ne $r.hStart) { ConvertTo-KitOutcomeIso ([datetime]$r.doneAt).AddHours(-[double]$r.hStart) }) } })   # a row from before the field: promoted - hStart
  $repos = @($tasks | ForEach-Object { $t = $_; foreach ($rp in $t.repos) { [pscustomobject]@{ repo = $rp; t = $t } } } | Group-Object repo | ForEach-Object {
      $g = @($_.Group.t); $b = [ordered]@{}; foreach ($k in $script:KitOutcomeBuckets.Keys) { $b[$k] = @($g | Where-Object bucket -eq $k | ForEach-Object id) }
      [pscustomobject]@{ repo = $_.Name; n = $g.Count; tested = @($g | Where-Object { $_.bucket -ne 'wait' }).Count; buckets = $b } } | Sort-Object { -$_.n }, repo)
  $med = { param($v) $s = @($v | Sort-Object); if ($s.Count) { $s[[int][math]::Floor(($s.Count - 1) / 2)] } }   # lower median, as p50Promoted
  $kpi = { param($ts) $q = @($ts | Where-Object qa); $bq = @($ts | Where-Object { $_.qa -or $_.back }); $rd = @($ts | Where-Object { $null -ne $_.rounds } | ForEach-Object { [double]$_.rounds }); $h = @($ts | Where-Object { $null -ne $_.hPromoted } | ForEach-Object { [double]$_.hPromoted }); $hs = @($ts | Where-Object { $null -ne $_.hStart } | ForEach-Object { [double]$_.hStart })
    $h1 = @($ts | Where-Object { $null -ne $_.hPromoted -and $_.nMr -le 1 } | ForEach-Object { [double]$_.hPromoted }); $hm = @($ts | Where-Object { $null -ne $_.hPromoted -and $_.nMr -gt 1 } | ForEach-Object { [double]$_.hPromoted })
    [pscustomobject]@{ first = $(if ($q.Count) { [math]::Round(100 * @($q | Where-Object firstPass).Count / $q.Count) }); firstOf = "$(@($q | Where-Object firstPass).Count)/$($q.Count)"
      back = $(if ($bq.Count) { [math]::Round(100 * @($bq | Where-Object back).Count / $bq.Count) }); backOf = "$(@($bq | Where-Object back).Count)/$($bq.Count)"
      firstN = $q.Count; backN = $bq.Count; rounds = (& $med $rd); roundsOf = $rd.Count; hours = (& $med $h); hoursOf = $h.Count; start = (& $med $hs); startOf = $hs.Count; one = (& $med $h1); oneOf = $h1.Count; multi = (& $med $hm); multiOf = $hm.Count } }
  $weeks = [int][math]::Ceiling($Days / 7)
  # after a stats reset the KPIs count only tasks started since it (owner 2026-11-26: 17.4 h, 93%, 25% came from a few tasks started
  # before the reset, an overnight stop included); the lists and the heatmap keep every task changed in the window
  $kt = if ($StatsFrom -gt [datetime]::MinValue) { @($tasks | Where-Object { $_.startAt -and ([datetimeoffset]$_.startAt).LocalDateTime -ge $StatsFrom }) } else { $tasks }
  [pscustomobject]@{ days = $Days; n = $rows.Count; qaN = $qa.Count; firstPass = @($qa | Where-Object qaFirstPass).Count; cameBack = @($rows | Where-Object cameBack).Count
    p50Promoted = $(if ($hp.Count) { $hp[[int][math]::Floor(($hp.Count - 1) / 2)] }); areas = $areas; agents = $agents; causes = $causes
    tasks = $tasks; repos = $repos; stageDays = $stageDays; kpi = (& $kpi $kt); kpiSince = $(if ($StatsFrom -gt [datetime]::MinValue) { $StatsFrom }); weekly = @(for ($w = $weeks - 1; $w -ge 0; $w--) { & $kpi @($kt | Where-Object week -eq $w) }) }
}
# a test run's QA outcome from the task index: its env runs named <date>[-<time>]-<name>, else its tasks' env runs inside its window
function Get-KitRunQa($Run, $Ix) {
  $from = try { [datetime]$Run.started } catch { $null }; $to = try { ([datetime]$Run.at).AddMinutes([double](Get-KitParam 'outcomes.runWindowMinutes')) } catch { $null }
  $hit = @(foreach ($x in @($Ix)) { foreach ($er in @($x.envRuns | Where-Object { $_ })) {
        $named = $Run.qaName -and "$($er.run)" -match "^\d{4}-\d\d-\d\d(-\d{6})?-$([regex]::Escape("$($Run.qaName)"))$"
        $inWin = "$($x.task)" -in @($Run.tasks) -and $from -and $er.at -and [datetime]$er.at -ge $from -and [datetime]$er.at -le $to
        if ($named -or $inWin) { [pscustomobject]@{ task = "$($x.task)"; pass = [int]$er.pass; fail = [int]$er.fail; nt = [int]$er.notTested } } } })
  if (-not $hit.Count) { return $null }
  [pscustomobject]@{ pass = [int]($hit | Measure-Object pass -Sum).Sum; fail = [int]($hit | Measure-Object fail -Sum).Sum; nt = [int]($hit | Measure-Object nt -Sum).Sum
    closed = @($hit | Where-Object { -not $_.fail -and -not $_.nt -and $_.pass } | ForEach-Object task | Select-Object -Unique); failed = @($hit | Where-Object fail | ForEach-Object task | Select-Object -Unique)
    untested = @($hit | Where-Object { -not $_.fail -and $_.nt } | ForEach-Object task | Select-Object -Unique) }
}
# the dashboard's Trends band (owner 2026-11-19: Delivery + Usage + Activity in one): one tile strip (KPIs + $UP tiles), ONE day heatmap
# in row groups (Delivery: MRs merged per repo, tasks closed, came back, runs started; tasks by outcome; work in flight; then $More rows
# @{ d = dates; v } and group headers; a day click filters the lists), $Blocks (spend), the task list; helpers by dynamic scope; $UP = Format-KitUsageHtml
# $Clock = Get-KitTaskClock (task-clock.ps1): each task row carries its clock, the Delivery line its live / over / stopped counts
function Format-KitDeliveryHtml($S, $UP, $More = @(), [string]$Blocks = '', $Clock = $(if (Get-Command Get-KitTaskClock -ErrorAction SilentlyContinue) { try { Get-KitTaskClock $at } catch { } })) {
  if (-not $S) { $S = [pscustomobject]@{ kpi = [pscustomobject]@{}; tasks = @(); repos = @() } }   # no outcome stats yet: the rest still shows
  $bk = $script:KitOutcomeBuckets; $tone = @{ r0 = 'sage'; r1 = 'slate'; r2 = 'watch'; r3 = 'plum'; rna = 'pale'; back = 'act'; wait = 'none' }
  $pc = { param($v) if ($null -eq $v) { '—' } else { "$v<small>%</small>" } }
  # KPI tiles: the value and its base once (owner 2026-11-19: no sparklines; the weekly trend is read in a retro)
  # each tile names its sample (n); under 5 it is greyed: too few to read (owner 2026-11-26)
  $tile = { param($label, $v, [string]$u, $sub, [int]$n, [string]$shown = '') @{ v = $(if ($null -ne $v) { & $n1 $v } else { '—' }); u = $(if ($null -ne $v) { $u }); l = $(if ($shown) { $shown } else { "$label · n $n" }); t = $(if ($n -lt 5) { 'few' })
      tip = "${label}: $sub$(if ($S.kpiSince) { "; tasks started since the stats reset ($(([datetime]$S.kpiSince).ToString('MM-dd HH:mm')))" })$(if ($n -lt 5) { "; n $n is under 5: too few to read" })" } }
  $k = $S.kpi
  # came back, by reason (owner 2026-11-26: the split lives in this tile and the outcomes group line, no new section)
  $wyN = { param([string]$w, $ts = $S.tasks) @($ts | Where-Object { $_.back -and "$($_.why)" -eq $w }).Count }
  $wyOf = { param($ts) "own QA checks failed $(& $wyN 'qa' $ts) · reopened (MRs after promoted) $(& $wyN 'reopened' $ts)$(if ($nr = & $wyN '' $ts) { " · reason not recorded $nr" })" }
  $wySplit = & $wyOf $S.tasks   # the outcomes group line: every task in the window; the tile: its own sample
  $wyTile = if ($S.kpiSince) { & $wyOf @($S.tasks | Where-Object { $_.startAt -and ([datetimeoffset]$_.startAt).LocalDateTime -ge $S.kpiSince }) } else { $wySplit }
  $kt = @((& $tile 'QA first pass' $k.first '%' "$($k.firstOf) tasks QA'd clean on the first run" $k.firstN), (& $tile 'came back' $k.back '%' "$($k.backOf) tasks: $wyTile (a [Bug] under a task never counts)" $k.backN "came back · $("$($k.backOf)" -replace '/', ' of ') $(if ($S.kpiSince) { 'started since reset' } else { 'tasks' })"),   # three "came back" figures, each with its base (tile: tasks of its sample; Delivery: events per day; Outcomes: tasks in the window)
    (& $tile 'median fix rounds' $k.rounds '' "over $($k.roundsOf) tasks with recorded rounds (a wave report, or the goals doc's Rounds table for an agent outside a workflow)" $k.roundsOf), (& $tile 'agent start to promoted, p50' $k.start ' h' "over $($k.startOf) promoted tasks (start: the first build run naming the task, else its first MR)" $k.startOf),
    (& $tile 'first MR to promoted, p50' $k.hours ' h' "over $($k.hoursOf) promoted tasks (first MR: the task's first track add)" $k.hoursOf), (& $tile 'tasks with 1 MR to promoted, p50' $k.one ' h' "first MR to promoted over $($k.oneOf) tasks with one MR" $k.oneOf),
    (& $tile 'tasks with 2+ MRs to promoted, p50' $k.multi ' h' "first MR to promoted over $($k.multiOf) tasks with 2+ MRs" $k.multiOf))
  $tiles = "<div class=tls data-mk=trend-tiles>$((Format-KitTiles $kt) -replace '^<div class=tls>|</div>$')$($UP.tpm)$($UP.tiles)</div>$($UP.ocList)"
  $dy = @($UP.days | Where-Object { $_ }); $dayOf = { param($iso) if ($iso) { try { ([datetimeoffset]$iso).LocalDateTime.ToString('yyyy-MM-dd') } catch { '' } } }
  $closed = @{}; $back = @{}; foreach ($t in @($S.tasks)) { if ($c = & $dayOf $t.closedAt) { $closed[$c] = @(@($closed[$c]) + $t.id | Where-Object { $_ }) }; if ($b = & $dayOf $t.backAt) { $back[$b] = @(@($back[$b]) + $t.id | Where-Object { $_ }) } }
  $noMr = @($S.tasks | Where-Object { -not $_.repos.Count }).Count
  $flight = [ordered]@{ open = @('in progress', ''); review = @('review', ''); promoted = @('promoted', 'ws'); intest = @('in test', 'fh l-watch'); failedTesting = @('failed testing', 'fh l-act') }
  $stOf = { param([string]$s) if ($s -in 'deployed', 'untested') { 'intest' } elseif ($flight.Contains($s)) { $s } else { '' } }   # outcome stage -> status (passed: done, not in flight)
  $fl = @($S.tasks | ForEach-Object { $b = & $stOf $_.stage; if ($b) { [pscustomobject]@{ id = $_.id; b = $b } } })
  # Delivered per day (owner 2026-11-19: one day heatmap for the merges, the old per-day chart and lead-time line dropped): a row per repo
  # (configured + any with an MR; MRs merged, its MRs, median lead time and came-back tasks in the tooltip), then tasks closed, came back and
  # runs started (a cell click filters the task list and the runs to that day)
  $mrs = @($UP.mrs | Where-Object { $_ -and $_.ref }); $dk = @($dy | ForEach-Object { "$($_.day)" }); if (-not $dk.Count) { $dk = @(6..0 | ForEach-Object { $at.AddDays(-$_).ToString('yyyy-MM-dd') }) }; $nd = $dk.Count
  # a $More row's values by its own dates (d), onto this map's days
  $align = { param($r) if (-not $r.d) { return $r }; $r2 = @{} + $r; $ix = @{}; for ($i = 0; $i -lt @($r.d).Count; $i++) { $ix["$(@($r.d)[$i])"] = $i }
    foreach ($fk in 'v', 'tips', 'so', 'tx', 'dt', 'sb') { if ($r[$fk]) { $r2[$fk] = @(foreach ($d in $dk) { if ($ix.ContainsKey($d)) { @($r[$fk])[$ix[$d]] } else { $null } }) } }; $r2 }
  $repoOf = { param($ref) ("$ref" -split '[!#]')[0] }
  $med = { param($v) $sv = @($v | Sort-Object); if ($sv.Count) { $sv[[int][math]::Floor(($sv.Count - 1) / 2)] } else { $null } }   # lower median, as the KPIs
  $leadAll = & $med @($mrs | Where-Object { $null -ne $_.lead } | ForEach-Object { [double]$_.lead })
  $idList = { param($l) $l1 = @($l | Where-Object { $_ }); "$(@($l1 | Select-Object -First 8) -join ', ')$(if ($l1.Count -gt 8) { " +$($l1.Count - 8)" })" }
  $dayCard = if ($nd) {
    $repoRows = @(foreach ($rn in @(@(@(Get-KitValue 'repos' @()) | ForEach-Object { "$($_.name)" }) + @($mrs | ForEach-Object { & $repoOf $_.ref }) | Where-Object { $_ } | Select-Object -Unique)) {
        $per = @(foreach ($d in $dk) { , @($mrs | Where-Object { (& $repoOf $_.ref) -eq $rn -and "$($_.day)" -eq $d }) }); $tot = [int](@($per | ForEach-Object { @($_).Count }) + 0 | Measure-Object -Sum).Sum
        $bkR = @($S.tasks | Where-Object { $rn -in $_.repos -and $_.backAt } | ForEach-Object { [pscustomobject]@{ d = (& $dayOf $_.backAt); id = $_.id } })
        $lr = & $med @($mrs | Where-Object { (& $repoOf $_.ref) -eq $rn -and $null -ne $_.lead } | ForEach-Object { [double]$_.lead })
        @{ n = $rn; id = $true; mk = "mrs-day-$rn"; cls = 'fh l-mr'; t = "$tot"; title = "${rn}: $tot MR(s) merged in $nd days$(if ($null -ne $lr) { " · lead time p50 $(& $n1 $lr) h (open -> merged)" })"
          v = @(for ($i = 0; $i -lt $nd; $i++) { [double]@($per[$i]).Count })
          tips = @(for ($i = 0; $i -lt $nd; $i++) { $m0 = @($per[$i]); $lt = & $med @($m0 | Where-Object { $null -ne $_.lead } | ForEach-Object { [double]$_.lead }); $b0 = @($bkR | Where-Object d -eq $dk[$i] | ForEach-Object id)
            "$($m0.Count) MR(s) merged$(if ($m0.Count) { ": $(& $idList @($m0 | ForEach-Object ref))" })$(if ($null -ne $lt) { " · lead time p50 $(& $n1 $lt) h" })$(if ($b0.Count) { " · came back: $(& $idList $b0)" })" }) } })
    $runsOf = { param($d) @($(if ($UP.dayRuns) { $UP.dayRuns[$d] }) | Where-Object { $_ } | ForEach-Object { if ("$($_.label)".Trim()) { $_.label } else { $_.run } }) }
    $fvOf = { param([string]$p) @($dk | ForEach-Object { "$p$_" }) }   # a closed / came-back cell filters the tasks, a runs cell the runs (one key each)
    $sumRow = { param([string]$n, [string]$cls, [string]$what, $lists, [string]$ft, $fv) $cs = @(foreach ($l in $lists) { @($l | Where-Object { $_ }).Count })
      @{ n = $n; mk = "$($n -replace ' ', '-')-day"; cls = $cls; ft = $ft; fv = $fv; v = @($cs | ForEach-Object { [double]$_ }); t = "$([int](@($cs) + 0 | Measure-Object -Sum).Sum)"
        tips = @(for ($i = 0; $i -lt $nd; $i++) { "$($cs[$i]) $what$(if ($cs[$i]) { ": $(& $idList @($lists[$i])) · click: list them" })" }) } }
    $sumRows = @((& $sumRow 'tasks closed' '' 'closed' @(foreach ($d in $dk) { , @($closed[$d]) }) '#oc-tasks' (& $fvOf dc)), (& $sumRow 'came back' 'fh l-act' 'came back' @(foreach ($d in $dk) { , @($back[$d]) }) '#oc-tasks' (& $fvOf db)),
      (& $sumRow 'runs started' 'fh l-fixed' 'run(s) started' @(foreach ($d in $dk) { , @(& $runsOf $d) }) '#sec-runs' (& $fvOf d)))
    # tasks by outcome (owner 2026-11-24: the per-repo bars folded in): a row per bucket, a cell = its tasks whose last change (came back:
    # that day) fell on the day; the name's line: per repo over the outcome window; right: the window's count
    $tDay = { param($t) & $dayOf $(if ($t.bucket -eq 'back' -and $t.backAt) { $t.backAt } else { $t.at }) }
    $obCls = @{ back = 'fh l-act'; wait = '' }; $repoTx = { param($t) if ($t.repos.Count) { $t.repos -join ', ' } else { 'no MR' } }
    $obRows = @(foreach ($kk in $bk.Keys) { $ts = @($S.tasks | Where-Object bucket -eq $kk); $per = @(foreach ($d in $dk) { , @($ts | Where-Object { (& $tDay $_) -eq $d }) })
        $rc = @($ts | ForEach-Object { if ($_.repos.Count) { $_.repos } else { 'no MR' } } | Group-Object | Sort-Object { -$_.Count }, Name | ForEach-Object { "$($_.Name) $($_.Count)" })
        @{ n = $bk[$kk]; sub = ($rc -join ' · '); mk = "tasks-$kk-day"; cls = $(if ($obCls.ContainsKey($kk)) { $obCls[$kk] } else { 'ws' }); t = "$($ts.Count)"; ft = '#oc-tasks'; fv = @($dk | ForEach-Object { "o$kk$_" })
          title = "$($bk[$kk]): $($ts.Count) task(s) in $(if ($S.days) { $S.days } else { '?' }) days (right column)$(if ($rc.Count) { ", per repo: $($rc -join ', ')" }) · a cell: those whose last change fell on that day"
          v = @($per | ForEach-Object { [double]@($_).Count }); tips = @($per | ForEach-Object { $l = @($_); "$($l.Count) task(s)$(if ($l.Count) { ": $(& $idList @($l | ForEach-Object { "$($_.id) ($(& $repoTx $_))" })) · click: list them" })" }) } })
    # work in flight in Delivery (owner 2026-11-25): a row per status; a past day = its tasks at that day's end (stageDays), today = now;
    # only today's cell filters the list (it holds today's statuses); a row with today only folds into the group line (Format-KitDayHeat)
    $sd = if ($S.stageDays -is [Collections.IDictionary]) { $S.stageDays } else { @{} }
    $fRows = @(foreach ($kk in $flight.Keys) { $ids = @($fl | Where-Object b -eq $kk | ForEach-Object id)
        $per = @(for ($i = 0; $i -lt $nd; $i++) { if ($i -eq $nd - 1) { , $ids } elseif ($sd.Contains($dk[$i])) { , @(@($sd[$dk[$i]]) | Where-Object { $_ -and (& $stOf "$($_.stage)") -eq $kk } | ForEach-Object id) } else { , $null } })
        @{ n = $flight[$kk][0]; mk = "flight-$kk"; cls = $flight[$kk][1]; t = "$($ids.Count)"; ft = '#oc-tasks'; fv = @(for ($i = 0; $i -lt $nd; $i++) { if ($i -eq $nd - 1) { "st:$kk" } else { '' } }); title = "$($flight[$kk][0]): $($ids.Count) task(s) now (right column) · a past day: its tasks at the day's end"
          v = @(for ($i = 0; $i -lt $nd; $i++) { if ($null -eq $per[$i]) { $null } else { [double]@($per[$i]).Count } })
          tips = @(for ($i = 0; $i -lt $nd; $i++) { $l = @($per[$i] | Where-Object { $_ }); if ($null -eq $per[$i]) { 'no status record' } elseif ($i -eq $nd - 1) { "$($l.Count) task(s) now$(if ($l.Count) { ": $(& $idList $l) · click: list them" })" } else { "$($l.Count) task(s) at the day's end$(if ($l.Count) { ": $(& $idList $l)" })" } }) } })
    # a group line: its 2-4 most useful facts over the map's days (owner 2026-11-25)
    $mrTx = @($repoRows | Where-Object { [int]$_.t } | Sort-Object { -[int]$_.t }, n | ForEach-Object { "$($_.n) $($_.t)" })
    $ckLine = if (@($Clock | Where-Object { $_ }).Count) { Get-KitTaskClockLine $Clock }
    $dlEx = "$($mrs.Count) MRs merged$(if ($mrTx.Count) { " ($($mrTx -join ' · '))" }) · $($sumRows[0].t) tasks closed · $($sumRows[1].t) came-back events in $nd d$(if ($ckLine) { " · $ckLine" })"
    $obN = { param([string[]]$ks) @($S.tasks | Where-Object { $_.bucket -in $ks }).Count }
    $obEx = "passed $(& $obN 'r0', 'r1', 'r2', 'r3', 'rna') · came back $(& $obN 'back') of $(@($S.tasks).Count) tasks$(if (& $obN 'back') { " ($wySplit)" }) · not tested yet $(& $obN 'wait')$(if ($null -ne $S.kpi.first) { " · QA first pass $($S.kpi.first)%" })"
    # test checks join the outcome group (owner 2026-11-26): their header's line after the outcomes', their rows under it
    $qaH = @($More | Where-Object { $_ -and $_.g -eq 'qa' -and $_.hd })[0]; $More = @($More | Where-Object { $_ -and -not ($_.g -eq 'qa' -and $_.hd) })
    $grp = { param([string]$g, [string]$hd, $cn, [string]$ex = '') @{ hd = $hd; g = $g; cn = $cn; ex = $ex } }
    $all = @(& $grp 'mr' 'Delivery' '' (& $e $dlEx)) + $repoRows + $sumRows + $fRows + @(& $grp 'out' $(if ($qaH) { 'Outcomes and test checks' } else { 'Tasks by outcome' }) @($S.tasks).Count "$(& $e $obEx)$(if ($qaH) { " &#183; $(& $e "$($qaH.cn) checks") $($qaH.ex)" })") + $obRows + @($More | Where-Object { $_ } | ForEach-Object { & $align $_ })
    & $fold 'dl-days' 'Per day' "$($mrs.Count) MRs$(if ($null -ne $leadAll) { " · lead time p50 $(& $n1 $leadAll) h" })" "$(Format-KitDayHeat $all $dk 'series · day')$(Format-KitLegend "outlined = today · $(Format-KitSplitLegend)" "a cell = that day's value, shaded by the row's peak · the right column: 7 days (sum, or as the row's tooltip says) · a group header folds its rows · a click on a task row's cell or runs started filters the tasks and runs · est. cost and tokens: a tile per type, each shaded by its own 7-day peak; a narrow cell shows the total over a bar · hover a cell for every value and its cost")$(if ($noMr) { "<p class=m>$noMr task(s) without an MR (outcome rows: no MR)</p>" })" -Open -tag h4 -cls 'sub st uc dlr' }
  # the tasks behind a click (a day: closed, came back or its outcome that day; a status); hidden until a filter is set; a task with a
  # clock: its clock on the row (task-clock.ps1 Format-KitTaskClockCell), a clocked task with no outcome record lists under in progress
  $ck = @{}; foreach ($c in @($Clock | Where-Object { $_ })) { $ck["$($c.task)"] = $c }
  $ckOf = { param($id) if ($ck.ContainsKey("$id")) { $c0 = $ck["$id"]; $ck.Remove("$id"); Format-KitTaskClockCell $c0 } }
  $rows = @($S.tasks | ForEach-Object { $t = $_
      $fk = @(@(if ($c = & $dayOf $t.closedAt) { "dc$c" }) + @(if ($b = & $dayOf $t.backAt) { "db$b" }) + @(if ($od = & $dayOf $(if ($t.bucket -eq 'back' -and $t.backAt) { $t.backAt } else { $t.at })) { "o$($t.bucket)$od" }) + @(if ($s0 = & $stOf $t.stage) { "st:$s0" }) | Select-Object -Unique) -join ' '
      if ($fk) { "<li data-fk='$(& $e $fk)'>$(& $taskA $t.id)<span class='chip ob-$($tone[$t.bucket])'>$(& $e $bk[$t.bucket])</span><span class=m>$(& $e "$($t.repos -join ', ')$(if ($t.back) { " · came back: $(if ($t.why -eq 'qa') { "own checks$(if ($t.backChecks) { " $($t.backChecks)" }) failed" } elseif ($t.why) { 'reopened' } else { 'reason not recorded' })" })")</span>$(& $ckOf $t.id)</li>" } })
  $rows += @(foreach ($c in @($ck.Values | Where-Object { -not $_.done } | Sort-Object { -$_.min })) { "<li data-fk='st:open'>$(& $taskA $c.task)$(Format-KitTaskClockCell $c)</li>" })
  $list = "<div id=oc-tasks class='ftl uc'><p class=fclr hidden>Tasks: <b></b> <button type=button>Clear</button></p><ul class=otl>$($rows -join '')</ul></div>"
  "$tiles$dayCard$Blocks$list"
}
# bucket order = the bar's segment order: passed QA by fix rounds before it (n/a: no rounds recorded, Test-KitOutcomeRounds), came back, not tested yet
$script:KitOutcomeBuckets = [ordered]@{ r0 = 'passed, 0 fix rounds'; r1 = 'passed, 1 round'; r2 = 'passed, 2 rounds'; r3 = 'passed, 3+ rounds'; rna = 'passed, rounds not recorded'; back = 'came back'; wait = 'not tested yet' }
# rounds recorded: a wave report names the task, or its goals doc has a Rounds table (an agent outside a workflow writes only that)
function Test-KitOutcomeRounds($R) { [bool]@($R.agents | Where-Object { $_ }).Count -or [int]$R.localRounds -ge 1 }
function Get-KitOutcomeBucket($R) {
  if ($R.cameBack) { return 'back' }; if ("$($R.stage)" -ne 'passed') { return 'wait' }; if (-not (Test-KitOutcomeRounds $R)) { return 'rna' }
  $n = [math]::Max(0, [int]$R.localRounds - 1) + [int]$R.reviewFix; if ($n -ge 3) { 'r3' } else { "r$n" }
}
function Get-KitOutcomeLines([int]$Days = (Get-KitParam 'outcomes.days')) {
  $s = Get-KitOutcomeStats $Days; if (-not $s.n) { return }
  $cut = { param($x, [int]$m = 120) $x = "$x" -replace '\s+', ' '; if ($x.Length -gt $m) { $x.Substring(0, $m - 3) + '...' } else { $x } }
  "$($s.n) task(s) in $Days d: QA first pass $($s.firstPass)/$($s.qaN), came back $($s.cameBack) (own QA checks failed, or reopened)$(if ($null -ne $s.p50Promoted) { ", p50 $($s.p50Promoted) h to promoted" })"
  foreach ($a in @($s.areas | Where-Object score | Select-Object -First 5)) { "area $($a.area): $($a.n) task(s), first pass $($a.firstPass)/$($a.qaN), came back $($a.cameBack), fix rounds $($a.rounds)" }
  foreach ($a in @($s.agents | Select-Object -First 5)) { "agent $($a.agent): $($a.rounds) fix round(s) over $($a.tasks) task(s)" }
  foreach ($g in @($s.causes | Select-Object -First 5)) { "cause $($g.n)x: $(& $cut $g.text)$(if ($g.refs) { " ($(@($g.refs | Select-Object -First 3) -join ', '))" })" }
}

# ---- patterns: one topic, the same owner choice 3+ times, no contrary answer -> a standing rule proposal
$script:KitRuleNeverGates = @('deploy', 'rollback', 'secret', 'data', 'close', 'merge', 'premerge')
# words a question never gets a standing rule for (the kit's hard rule) + decide.neverAuto (an org's regex words); over-blocking costs one ask
$script:KitRuleNeverRx = '(?i)\b(' + ((@('prod(?!uct)\w*', 'deploy\w*', 'release', 'rollback', 'secret\w*', 'credential\w*', 'customer\w*', 'client[- ]facing', '\w+[- ](visible|facing)', 'tenant\w*', 'migrat\w*', 'backfill\w*', 'delete\w*', 'drop', 'truncate', 'purge', 'data') + @(Get-KitSetting 'decide.neverAuto' @() | Where-Object { $_ -and $(try { $null = [regex]::new($_); $true } catch { Write-Warning "decide.neverAuto '$_' is no regex: skipped"; $false }) })) -join '|') + ')\b'
function Get-KitTopicWords([string]$Question) { Get-KitWordSet ("$Question" -replace '\([^)]*\)', ' ' -replace '\b[A-Za-z]+-\d+[a-z]?\b', ' ' -replace '\b[0-9a-z_]*\d[0-9a-z_]*\b', ' ') }
# choice words keep short ones (no, keep, all): polarity matters
function Get-KitChoiceWords([string]$Answer) {
  $s = "$Answer".ToLower() -replace '\(recommended\)', ' ' -replace '\((owner|by|via|standing)[^)]*\)', ' ' -replace '^\s*[a-z0-9]{1,2}\s*[:.)]\s+', '' -replace '\b(?:[de]-\d{14}\S*|(?:dec|envfix|debate)-[a-z0-9]+(?:-[a-z0-9]+)*)', ' ' -replace "\b(don|doesn|didn|won|can|shouldn|wouldn|isn|aren|couldn)['’]?t\b|\bcannot\b", ' not '
  $h = [Collections.Generic.HashSet[string]]::new(); foreach ($m in [regex]::Matches($s, '[a-z][a-z0-9-]+')) { if ($m.Value -notin 'the', 'an', 'of', 'to', 'on', 'in', 'for', 'and', 'or', 'as', 'is', 'it', 'be', 'by', 'at', 'its') { [void]$h.Add($m.Value) } }; , $h
}
function ConvertTo-KitWordSet($Words) { $h = [Collections.Generic.HashSet[string]]::new(); foreach ($x in @($Words)) { if ($x) { [void]$h.Add("$x") } }; , $h }
# one choice: the shorter answer's words sit in the longer one (an owner often adds a reason) and both say no, or neither does
function Test-KitSameChoice($A, $B, [double]$Min = (Get-KitParam 'decide.sameChoice')) {
  if (-not $A.Count -or -not $B.Count) { return $false }
  $neg = { param($s) [bool]@($s | Where-Object { $_ -in 'no', 'not', 'never', 'none', 'without', 'dont', 'cant', 'wont', 'nothing', 'neither', 'skip' }).Count }
  if ((& $neg $A) -ne (& $neg $B)) { return $false }
  $in = @($A | Where-Object { $B.Contains($_) }).Count; $in / [math]::Min($A.Count, $B.Count) -ge $Min
}
function Test-KitRuleSensitive([string]$Gate, [string]$Question) { $Gate -in $script:KitRuleNeverGates -or $Question -match $script:KitRuleNeverRx }
function Get-KitDecisionPatterns([int]$Min = (Get-KitParam 'decide.patternMin'), [double]$Topic = (Get-KitParam 'decide.topicSimilarity'), [double]$Same = (Get-KitParam 'decide.sameChoice')) {
  $groups = [Collections.Generic.List[object]]::new()
  foreach ($d in @(Get-KitOwnerAnswers | Sort-Object { [datetime]$_.at })) {
    $w = Get-KitTopicWords "$(if ($d.ask) { $d.ask } else { $d.question })"; if ($w.Count -lt 2) { continue }   # ask: the bare question (no plain-words context)
    $hit = $null; foreach ($g in $groups) { if ($g.gate -eq "$($d.gate)" -and @($g.words | Where-Object { (Get-KitOverlap $_ $w) -ge $Topic }).Count) { $hit = $g; break } }
    if ($hit) { $hit.items.Add($d); $hit.words.Add($w) } else { $groups.Add([pscustomobject]@{ gate = "$($d.gate)"; items = [Collections.Generic.List[object]]@(, $d); words = [Collections.Generic.List[object]]@(, $w) }) }
  }
  foreach ($g in $groups) {
    if ($g.items.Count -lt $Min) { continue }
    $ref = $g.items[$g.items.Count - 1]; $rw = Get-KitChoiceWords $ref.answer
    $agree = @($g.items | Where-Object { Test-KitSameChoice (Get-KitChoiceWords $_.answer) $rw $Same })
    if ($agree.Count -lt $Min -or $agree.Count -ne $g.items.Count) { continue }   # one contrary answer: no pattern
    $rq = "$(if ($ref.ask) { $ref.ask } else { $ref.question })"
    [pscustomobject]@{ gate = $g.gate; question = $rq; answer = "$($ref.answer)"; evidence = @($g.items.id); words = @((Get-KitTopicWords $rq) | ForEach-Object { $_ })
      auto = -not @($g.items | Where-Object { Test-KitRuleSensitive "$($_.gate)" "$(if ($_.ask) { $_.ask } else { $_.question })" }).Count }
  }
}

# ---- rules: proposals, the owner's approval (one decide ask), rules/standing-rules.local.md, auto-answers
function Read-KitStandingRules { @((Read-KitState (Get-KitPath standing-rules)).rules | Where-Object { $_ }) }
# standing rules and "your tasks only" act for one person, never on a teammate's kit (owner 2026-12-01): tracker.owner, else the
# kit's git user.email, else the OS user (kitbag.py person_id: the same)
function Get-KitPersonId { $p = [string](Get-KitSetting 'tracker.owner' ''); if (-not $p) { $p = "$(git -C $KitConf.Kit config user.email 2>$null)".Trim() }; if (-not $p) { $p = [Environment]::UserName }; $p.ToLower() }
function Save-KitStandingRules($Rules) {
  Write-KitState (Get-KitPath standing-rules -Create) ([ordered]@{ rules = @($Rules) }) 1
  $me = Get-KitPersonId; $md = Join-Path $KitConf.Kit 'rules/standing-rules.local.md'; $ok = @($Rules | Where-Object { $_.status -eq 'approved' -and (-not $_.person -or "$($_.person)" -eq $me) })
  if (-not $ok.Count) { Remove-Item -LiteralPath $md -ErrorAction SilentlyContinue; return }
  $null = New-Item -ItemType Directory -Force (Split-Path $md)
  [IO.File]::WriteAllText($md, (Format-KitDoc standing-rules (ConvertTo-KitStandingRulesData $ok)))   # formats/standing-rules.json
}
function ConvertTo-KitStandingRulesData($Ok) {
  @{ rules = @($Ok | ForEach-Object { @{ id = "$($_.id)"; text = "$($_.text)"; question = "$($_.question)"; answer = "$($_.answer)"; guidance = -not $_.auto; pick = "$($_.pick)"
        evidence = @($_.evidence | ForEach-Object { "$_" }); approved = "$($_.approvedAt)".Substring(0, [math]::Min(10, "$($_.approvedAt)".Length)); by = "$($_.approvedBy)" } }) }
}
function Find-KitStandingRule($Rules, [string]$Gate, $Words, [double]$Min = (Get-KitParam 'decide.ruleMatch')) {
  @($Rules | Where-Object { "$($_.gate)" -eq $Gate } | ForEach-Object { $rw = ConvertTo-KitWordSet $_.words; [pscustomobject]@{ r = $_; s = (Get-KitOverlap $rw $Words) } } | Where-Object { $_.s -ge $Min } | Sort-Object { -$_.s } | Select-Object -First 1).r
}
# the answer picks: "A" / "all" = every rule of the ask; else the sr- ids it names; the rest of the ask -> rejected
function Set-KitStandingRuleAnswer([string]$AskId, [string]$Answer, [string]$By) {
  $file = Get-KitPath standing-rules -Create
  Invoke-KitLocked $file {
    $rules = @(Read-KitStandingRules); $mine = @($rules | Where-Object { $_.askId -eq $AskId -and $_.status -eq 'proposed' }); if (-not $mine.Count) { return }
    $named = @($mine | Where-Object { "$Answer" -match "(?<![\w-])$([regex]::Escape($_.id))(?![\w-])" } | ForEach-Object id)   # a proposed rule's own id (old sr-<hex>, new rule-<words>); prose 'rule-based' is none
    if ("$Answer" -match '(?i)\b(except|but not|excluding)\b') { foreach ($r in $mine) { $r.askId = '' }; Save-KitStandingRules $rules; return }   # unclear pick: the next prep asks again
    $all = -not $named.Count -and "$Answer" -match '(?i)^\s*(a\s*([:.)]|$)|approve all\b|all\b|yes\b)'
    foreach ($r in $mine) { if ($all -or $r.id -in $named) { $r.status = 'approved'; $r.approvedAt = (Get-KitStamp); $r.approvedBy = $By; $r | Add-Member -Force NoteProperty person (Get-KitPersonId) } else { $r.status = 'rejected' } }
    Save-KitStandingRules $rules
  }
}
# an ask that blames a lane or the env for what it cannot do (a waiver in the making; owner 2026-11-26: a lane "could not" install a module
# its slim had turned off) -> the refusal text; '' = may be asked: -Diagnostic says what was checked and names the ENV-FIX raised first
function Get-KitEnvBlameGap([string]$Text, [string]$Diagnostic, [string]$Dir) {
  $envWord = '(?:lanes?|emulators?|simulators?|avds?|local env(?:ironment)?)'; $cantWord = "(?:can(?:no|['’])?t|can not|unable to|does(?: not|n['’]t) (?:support|work)|not supported|unsupported|not possible|impossible|no way to|could(?: not|n['’]t)|won['’]t|will not|fails? to|failed to|not able to|not available)"
  if ($Text -notmatch "(?i)\b$envWord(?:\s+[\w-]+){0,3}?\s+$cantWord\b|\b$cantWord\b[^.;:]{0,60}\b(?:on|in|by|with) (?:the |a |an |this |our |any )?(?:[\w-]+ )?$envWord\b(?=\s*(?:[,.:;?!)]|$))") { return '' }   # "in the lane list" is product talk
  $blame = $Matches[0]; $fixIds = @([regex]::Matches("$Diagnostic", '(?i)\benvfix-[a-z0-9-]+') | ForEach-Object { $_.Value.ToLower() } | Where-Object { Test-Path (Join-Path $Dir "$_.json") })
  if (@("$Diagnostic" -split '\s+' | Where-Object { $_ }).Count -ge 6 -and $fixIds.Count) { return '' }
  "decide ask refused: it blames the env (`"$blame`"). An env failure is an ENV-FIX first, never a waiver: 1. check it (phoney.ps1 status: caps and play on / off, the package state, the config, the device log); 2. bossy.ps1 decide ask -Kind envfix -Question `"<what fails + what you checked>`" (kitty fixes it); 3. still a limit: ask again with -Diagnostic `"<what was checked and found>; <that ENV-FIX id>`". Not about the env: reword the question. Nothing was asked."
}
# decide ask's refusal text ('' = it may be asked). Owner 2026-11-23: today + why, each option's effect, a pick; an env-blamed ask: Get-KitEnvBlameGap
function Get-KitAskGap([string]$Kind, [string]$Context, [string]$Question, $Opts, [string]$Recommend, [string]$OptionText, [string]$Diagnostic, [string]$Dir) {
  if ($Kind -ne 'decision') { return '' }
  $miss = @(
    if (-not $Context -and @("$Question" -split '\s+').Count -lt 15) { '-Context "today: <what happens now, a short example>; why it comes up"' }
    if (@($Opts).Count -lt 2) { 'two or more -Options' }
    if (@($Opts | Where-Object { -not $_.description -and @("$($_.label)" -split '\s+').Count -lt 6 }).Count) { 'each option "<key>: <label> — <its effect on users / business / cost / risk, plain words>"' }
    if (-not $Recommend) { '-Recommend <key> (the default when the owner is not sure)' })
  if ($miss.Count) { return "decide ask refused: missing $($miss -join '; '). Plain words; a technical term gets a one-line explanation. Nothing was asked." }
  Get-KitEnvBlameGap "$Context $Question $OptionText" $Diagnostic $Dir
}
# a pending ask matching an approved, auto rule -> answered by it (decide ask); $null = ask the owner.
# -Rule <id> (the agent's hint) names the rule: half its words match (none with the rule's own -Gate and its pick), the same never-auto limits. Else the rule matches when its gate equals the ask's
# or the ask has none, and the ask holds >= decide.ruleMatch of the rule's words (overlap) or >= 0.8 of them (a "Today: ..." context adds words).
# Option: the rule's `pick` regex on an option's head (its label up to " - ", an em dash, ";"), else the rule's answer words (same choice).
function Get-KitStandingRuleAnswer($Ask, [string]$RuleId = '', [string]$Context = '') {
  if ($Ask.kind -ne 'decision' -or $Ask.item -eq 'standing-rules') { return }
  # a named rule that stays silent says why (dec-review-only-45, 2026-12-02: "product" and "tenant" in the Today line; "product" no longer counts)
  if (Test-KitRuleSensitive "$($Ask.gate)" "$($Ask.question) $Context") { if ($RuleId) { $sw = if ("$($Ask.gate)" -in $script:KitRuleNeverGates) { "gate $($Ask.gate)" } else { "the word '$([regex]::Match("$($Ask.question) $Context", $script:KitRuleNeverRx).Value)'" }
      Write-Warning "-Rule ${RuleId}: $sw makes this a deploy / prod / data / customer-visible ask, never answered by a rule: asking the owner" }; return }
  $me = Get-KitPersonId; $auto = @(Read-KitStandingRules | Where-Object { $_.status -eq 'approved' -and $_.auto -and (-not $_.person -or "$($_.person)" -eq $me) -and -not (Test-KitRuleSensitive "$($_.gate)" "$($_.question)") })   # another person's rule never answers here
  if ($RuleId -and -not @($auto | Where-Object id -eq $RuleId).Count) { Write-Warning "-Rule $RuleId is no approved auto rule (decide rules lists them; guidance rules are never auto-answered)"; return }
  # a hint picks the rule and lowers the bar to half its words. A negation the rule's question lacks: no match
  $aw = Get-KitTopicWords $Ask.question; $min = Get-KitParam 'decide.ruleMatch'; $neg = '(?i)\b(not|never|stop|don.?t|no longer)\b'
  $best = @($auto | Where-Object { (-not $RuleId -or $_.id -eq $RuleId) -and (-not "$($Ask.gate)" -or "$($_.gate)" -eq "$($Ask.gate)") } | ForEach-Object {
      $rw = ConvertTo-KitWordSet $_.words; $in = @($rw | Where-Object { $aw.Contains($_) }).Count; $cov = if ($rw.Count -ge 5) { $in / $rw.Count } else { 0 }; $ov = Get-KitOverlap $rw $aw
      $ng = "$($Ask.question)" -match $neg -and "$($_.question)" -notmatch $neg; if ($ng) { $cov = 0; $ov = 0 }
      # named by -Rule, the ask's -Gate = the rule's own gate, a pick and options (dec-waive-local-26..35, 2026-12-02): id, gate and pick decide,
      # not the wording; no gate on either side = the word match stays (an unrelated A/B ask is never answered by a waiver)
      $sg = "$($_.gate)" -and "$($Ask.gate)" -eq "$($_.gate)"
      [pscustomobject]@{ r = $_; s = [math]::Max($ov, $cov); ok = $(if ($RuleId) { $cov -ge 0.5 -or $ov -ge $min -or ($sg -and "$($_.pick)" -and -not $ng -and @($Ask.options | Where-Object { $_ }).Count) } else { $false }) } } | Where-Object { $_.s -ge $min -or $_.ok } | Sort-Object { -$_.s } | Select-Object -First 1)
  if (-not $best.Count) { if ($RuleId) { $rg = "$(@($auto | Where-Object id -eq $RuleId)[0].gate)"; Write-Warning "-Rule ${RuleId}: the question shares too few words with the rule's (decide rules shows it)$(if ($rg -and "$($Ask.gate)" -ne $rg) { "; an ask of its gate passes -Gate $rg" }); asking the owner" }; return }
  $r = $best[0].r
  $rw = Get-KitChoiceWords $r.answer; $opts = @($Ask.options | Where-Object { $_ })
  if (-not $opts.Count) { return "$($r.answer) (standing rule $($r.id))", $r.id }
  $head = { param($o) "$($o.label)" -split ' - | \u2014 |;' | Select-Object -First 1 }
  $fit = @($opts | ForEach-Object {
      $h = & $head $_; $ow = Get-KitChoiceWords $h
      $ok = if ($r.pick) { $h -match $r.pick -and $h -notmatch '(?i)^\W*(no|not|never|don.?t|skip|cancel)' } else { Test-KitSameChoice $ow $rw }
      [pscustomobject]@{ o = $_; ok = $ok; s = (Get-KitOverlap $ow $rw) } } | Where-Object ok | Sort-Object { -$_.s })
  if (-not ($fit.Count -and ($fit.Count -eq 1 -or $fit[0].s -gt $fit[1].s))) { Write-Warning "standing rule $($r.id) matches but $(if ($fit.Count) { 'two options fit' } else { 'no option makes its choice' }) (the coordinator sets it: decide rules -Rule $($r.id) -PickRx '<regex of the wanted option label>')"; return }
  $file = Get-KitPath standing-rules; Invoke-KitLocked $file { $rules = @(Read-KitStandingRules); foreach ($x in @($rules | Where-Object id -eq $r.id)) { $x.used = [int]$x.used + 1 }; Save-KitStandingRules $rules }
  "$($fit[0].o.key): $($fit[0].o.label) (standing rule $($r.id))", $r.id
}
function Format-KitRulesAsk($Open, [int]$MaxWords = 70) {   # the ask's question under the decision-request cap (120 words with head and options; tidy-11: 136): cut quotes, then list the rest by id
  $cut = { param($s, $n) $ws = @("$s" -split '\s+' | Where-Object { $_ }); if ($ws.Count -gt $n) { ($ws[0..($n - 1)] -join ' ') + '...' } else { $ws -join ' ' } }
  $each = @($Open | ForEach-Object { $_.id + ': "' + (& $cut $_.question 10) + '" -> "' + (& $cut $_.answer 6) + '"' + $(if (-not $_.auto) { ' [guidance]' }) + " ($(@($_.evidence).Count)x)" })
  for ($n = $each.Count; $n -ge 1; $n--) {
    $rest = @($Open | Select-Object -Skip $n | ForEach-Object id)
    $q = 'Standing rules from repeated answers (approve once; decide ask then answers matching questions, logged, revocable): ' + (@($each | Select-Object -First $n) -join ' · ') + $(if ($rest.Count) { " · also $($rest -join ', ') (decide rules)" })
    if (@($q -split '\s+').Count -le $MaxWords) { break } }
  $q
}
function Invoke-KitStandingRules([switch]$Propose, [string]$Approve, [string]$Revoke, [string]$By = 'owner', [switch]$Json, [string]$Rule, [string]$Pick, [string]$Text) {
  $file = Get-KitPath standing-rules -Create
  $show = { param($r) if ($r.text) { "`"$($r.text)`" (owner words)" } else { "asked `"$($r.question)`" -> `"$($r.answer)`"" } }
  if ($Text) {   # owner 2026-11-30: a free-text rule (owner words, no question / answer pair): approved, guidance only (never auto-answers)
    if ($By -match '^(coordinator|devy|checky|revy|kitty|briefy|rechy|datay|opsy|watchy|vidy|steppy)') { "REFUSED: a standing rule is the owner's words: use -By owner (the coordinator relays them)"; exit 1 }
    $tr = Invoke-KitLocked $file { $rules = [Collections.Generic.List[object]]@(Read-KitStandingRules)
      $r = [pscustomobject][ordered]@{ id = (New-KitName rule $Text -Cap 20); status = 'approved'; gate = ''; question = ''; answer = ''; text = $Text; evidence = @(); words = @(); auto = $false; approvedAt = (Get-KitStamp); approvedBy = $By }
      $rules.Add($r); Save-KitStandingRules @($rules); $r }
    "APPROVED $($tr.id): $(& $show $tr) (revoke: decide rules -Revoke $($tr.id))"; return
  }
  if ($Rule -and $Pick) {   # the regex an option label must match for this rule's choice (when its answer words cannot tell)
    if ($By -match '^(coordinator|devy|checky|revy|kitty|briefy|rechy|datay|opsy|watchy|vidy|steppy)') { "REFUSED: a pick is the owner's (or the coordinator relaying one): use -By owner"; exit 1 }
    try { $null = [regex]::new($Pick) } catch { "$Pick is no regex"; exit 2 }
    $hit = Invoke-KitLocked $file { $rules = @(Read-KitStandingRules); $h = @($rules | Where-Object id -eq $Rule); foreach ($r in $h) { $r.pick = $Pick }; if ($h.Count) { Save-KitStandingRules $rules }; $h }
    if (-not @($hit).Count) { "no standing rule $Rule"; exit 1 }; "PICK ${Rule}: $Pick"; return
  }
  if ($Revoke -or $Approve) {
    $ids = @(Split-KitList @($Revoke, $Approve | Where-Object { $_ }))
    $out = Invoke-KitLocked $file {
      $rules = @(Read-KitStandingRules); $hit = @($rules | Where-Object { $_.id -in $ids -or ($Approve -eq 'all' -and $_.status -eq 'proposed') })
      foreach ($r in $hit) { if ($Revoke) { $r.status = 'revoked'; $r.revokedAt = (Get-KitStamp) } else { $r.status = 'approved'; $r.approvedAt = (Get-KitStamp); $r.approvedBy = $By } }   # read back as hashtables (Read-KitState): keys, not Add-Member
      if ($hit.Count) { Save-KitStandingRules $rules }; $hit
    }
    if (-not @($out).Count) { "no standing rule $($ids -join ', ')"; exit 1 }
    @($out | ForEach-Object { "$($_.status.ToUpper()) $($_.id): $(& $show $_)" }); return
  }
  if ($Propose) {
    $new = Invoke-KitLocked $file {
      $rules = [Collections.Generic.List[object]]@(Read-KitStandingRules); $added = @()
      foreach ($p in @(Get-KitDecisionPatterns)) {
        $have = Find-KitStandingRule $rules $p.gate (ConvertTo-KitWordSet $p.words)
        if ($have) { $have.evidence = @(@($have.evidence) + @($p.evidence) | Select-Object -Unique); continue }   # rejected / revoked stay so: the owner re-opens with -Approve
        $r = [pscustomobject][ordered]@{ id = (New-KitName rule "$($p.question)" -Cap 20); status = 'proposed'; gate = $p.gate; question = $p.question; answer = $p.answer
          evidence = @($p.evidence); words = @($p.words); auto = $p.auto; proposedAt = (Get-KitStamp); askId = '' }
        $rules.Add($r); $added += $r
      }
      Save-KitStandingRules @($rules); $added
    }
    $new = @($new | Where-Object { $_ })
    $open = @(Read-KitStandingRules | Where-Object { $_.status -eq 'proposed' -and -not $_.askId })
    if ($open.Count -and -not @(Read-KitJsonFiles (Get-KitPath decisions) | Where-Object { $_.item -eq 'standing-rules' -and $_.status -eq 'pending' }).Count) {
      $q = Format-KitRulesAsk $open
      $ask = @(Invoke-Decide ask -Run tidy -Agent coordinator -Item standing-rules -Context 'you answered these questions the same way 3+ times' -Question $q -Options 'A: approve all — each answers its future matches', 'B: approve none — keep asking', 'C: approve only the sr- ids I name — the rest stay asked' -Recommend A -NoPublish)
      $askId = if ("$($ask -join ' ')" -match 'DECISION (\S+)') { $Matches[1] }
      if ($askId) { Invoke-KitLocked $file { $rules = @(Read-KitStandingRules); foreach ($r in @($rules | Where-Object { $_.id -in @($open.id) })) { $r.askId = $askId }; Save-KitStandingRules $rules } }
      "PROPOSED $($open.Count) standing rule(s) ($(@($open.id) -join ', ')): ask $askId"
    } elseif ($new.Count) { "PROPOSED $($new.Count) standing rule(s): they join the next ask (one is pending)" }
    return
  }
  $all = @(Read-KitStandingRules); if ($Json) { ConvertTo-Json @($all) -Depth 5; return }
  if (-not $all.Count) { 'no standing rules (decide rules -Propose finds patterns)'; return }
  $all | ForEach-Object { "$($_.status.ToUpper()) $($_.id)$(if ($_.gate) { " [$($_.gate)]" }): $(& $show $_)$(if (-not $_.auto) { ' (guidance)' }) | evidence $(@($_.evidence) -join ', ')$(if ($_.used) { " | used $($_.used)x" })" }
}
# ---- retro due: one rule for health, supervise and report
function Get-KitRetroSince { $m = Get-KitPath last-retro; if (Test-Path $m) { [datetime](Get-Content $m -Raw).Trim() } else { [datetime]::MinValue } }
# signals since the last retro after a finished run, or retro.dueSignals of them without one; guard blocks only shown (retro 1549:
# blocks alone re-raised the ACT every ~40 min with 0 runs finished)
function Get-KitRetroDue([switch]$RunFinished) {
  $since = Get-KitRetroSince
  $n = @(Get-Content (Get-KitPath signals) -ErrorAction SilentlyContinue | Where-Object { $_ -notmatch '"kind":"retired"' -and $_ -match '"at":"([^"]+)"' -and [datetime]$Matches[1] -gt $since }).Count
  $g = @(Read-KitLog guard $since | Where-Object event -eq 'deny').Count
  if ($n -ge [int](Get-KitParam 'retro.dueSignals') -or ($RunFinished -and $n)) { "$n signal(s) + $g guard block(s) since the last retro" }
}

# ---- tidy: /tidy script step (digest + upkeep) and retro stamp
function Invoke-Tidy {
param([Parameter(Position = 0)][string]$Action, [string]$At, [switch]$DryRun, [switch]$Json, [Alias('Run')][string]$PrepRun, [switch]$Detach)
if ($Action -eq 'done') {   # signals up to the prep time count as reviewed
  $t = try { [datetime]$At } catch { $null }; if (-not $t) { 'usage: tidy done -At <time>'; exit 2 }
  $m = Get-KitPath last-retro -Create
  if (-not $DryRun) { Set-Content $m (Get-KitStamp stored $t); Remove-Item "$m.start" -ErrorAction SilentlyContinue }   # .start: the old workflow's marker
  "last retro = $($t.ToString('s'))"; return
}
if ($Action -ne 'prep') { 'usage: tidy prep [-DryRun] [-Json] [-Detach -Run <run>] | tidy done -At <time> [-DryRun]'; exit 2 }
if ($PrepRun -and $PrepRun -notmatch '^[\w.-]+$') { 'usage: tidy prep -Detach -Run <run> (letters, digits, . _ -)'; exit 2 }
$pf = if ($PrepRun) { Join-Path (Get-KitPath retros -Create) "prep-$PrepRun" }   # <run>.json: the result line
if ($Detach) {   # a workflow step: prep takes 2-4 min, one call is capped (guard.fgTimeoutMaxSec) and an agent's background shell dies with it (tidy-10, tidy-11)
  if (-not $PrepRun) { 'usage: tidy prep -Detach -Run <run>'; exit 2 }
  $lk = Join-Path (Get-KitPath retros) 'prep.lock'   # one prep at a time, any run (a retry takes a new run name)
  $holder = { $lo = try { Read-KitText $lk | ConvertFrom-Json } catch { $null }; if ($lo -and $lo.pid -and (Test-KitPid $lo.pid $lo.start)) { $lo } }
  if (-not (Test-Path -LiteralPath "$pf.json") -and -not (& $holder)) {
    $pa = @('-NoProfile', '-NonInteractive', '-File', "`"$($KitCmd.orch)`"", 'tidy', 'prep', '-Json', '-Run', $PrepRun) + @(if ($DryRun) { '-DryRun' })
    $pp = if ($KitIsWindows) { Start-Process pwsh -ArgumentList $pa -WindowStyle Hidden -PassThru } else { Start-Process pwsh -ArgumentList $pa -PassThru }
    Write-KitAtomic $lk (@{ pid = $pp.Id; start = (Get-KitPidStart $pp.Id); run = $PrepRun } | ConvertTo-Json -Compress) }
  $until = (Get-Date).AddSeconds([double](Get-KitParam 'guard.fgTimeoutMaxSec') - 30)   # returns under the cap: the step reruns it
  while (-not (Test-Path -LiteralPath "$pf.json") -and (& $holder) -and (Get-Date) -lt $until) { Wait-KitPoll 2 }   # poll-ok: a local file, bounded under the cap
  if (Test-Path -LiteralPath "$pf.json") { (Read-KitText "$pf.json").Trim(); return }
  $lh = & $holder; $lr = try { (Read-KitText $lk | ConvertFrom-Json).run } catch { '' }
  if ($lh -or ($lr -and "$lr" -ne $PrepRun)) { "WAIT tidy prep $(if ($lh) { $lh.run } else { $PrepRun }) running: run the same command again"; return }   # another run's prep ended: the next call starts this one
  Stop-KitVerb "tidy prep $PrepRun ended without a result: run bossy.ps1 tidy prep by hand (its error: bossy.ps1 audit -Since 1h)" 1
}
$t0 = Get-Date; $since = Get-KitRetroSince; $winDays = [double](Get-KitParam 'tidy.windowDays'); $from = if ($since -gt $t0.AddDays(-$winDays)) { $since } else { $t0.AddDays(-$winDays) }
if (-not $DryRun -and $since -gt [datetime]::MinValue) { try { Add-KitParamObs 'tidy.windowDays' ($t0 - $since).TotalDays } catch { } }   # how far back this prep needs: the last retro's age
$cut = { param($s, [int]$n = 140) $s = "$s" -replace '\s+', ' '; if ($s.Length -gt $n) { $s.Substring(0, $n - 3) + '...' } else { $s } }
$steps = [Collections.Generic.List[object]]::new()
$run = { param([string]$Name, [scriptblock]$Body) $s0 = Get-Date; $st = 'ok'
  $o = @(try { & $Body *>&1 | ForEach-Object { if ($_.what) { "$($_.level) $($_.what)" } else { "$_" } } | Where-Object { "$_".Trim() } } catch { $st = 'failed'; "$($_.Exception.Message)" })
  if ($o.Count -and "$($o[0])" -like 'skip:*') { $st = 'skip' }
  $steps.Add([pscustomobject]@{ step = $Name; state = $st; sec = [math]::Round(((Get-Date) - $s0).TotalSeconds, 1); out = @($o | Select-Object -Last 12) }) }
$py = { param([string[]]$A) $o = @(& (Get-Python) -X utf8 $KitCmd.kitbag @A 2>&1 | ForEach-Object { "$_" }); if ($LASTEXITCODE) { throw "kitbag $($A[0..1] -join ' ') rc $LASTEXITCODE`: $($o | Select-Object -Last 1)" }; $o }
$opt = { param([string]$Fn, [scriptblock]$Call) $c = Get-Command $Fn -CommandType Function -ErrorAction SilentlyContinue; if ($c) { & $Call $c } else { "skip: $Fn not in this kit yet" } }   # function from another kit change

# upkeep: a failed step is listed, the rest still run
& $run 'param learn' { if ($DryRun) { 'skip: dry run' } else { & $opt Invoke-ParamLearn { param($c) & $c } } }
& $run 'cleanup' { Invoke-Cleanup -DryRun:$DryRun | Select-Object -First 6 }
& $run 'worktree prune' { $ga = @('-C', $KitConf.Kit, 'worktree', 'prune', '-v') + @(if ($DryRun) { '-n' }); git @ga 2>&1; if (-not $?) { throw 'git worktree prune failed' } }
& $run 'outcomes' { if ($DryRun) { 'skip: dry run' } else { & $opt Update-KitOutcomes { param($c) "$(& $c) new row(s)" } } }
& $run 'standing rules' { if ($DryRun) { 'skip: dry run' } else { & $opt Invoke-KitStandingRules { param($c) & $c -Propose } } }
& $run 'lint' { $l = @(& (Get-Python) -X utf8 $KitCmd.kitbag lint --warn --no-flow 2>&1 | ForEach-Object { "$_" }); @($l | Where-Object { $_ -like 'kitbag lint:*' }) + @($l | Where-Object { $_ -notlike 'kitbag lint:*' } | Select-Object -First 10) }   # count first: digest keeps the head

$pn = @(try { & $py @('parity', 'next', '--n', '3') | Where-Object { $_ -notlike 'parity next:*' } } catch { })   # parity proposals (owner 2026-11-24): never judge work
$sig = @(Get-Content (Get-KitPath signals) -ErrorAction SilentlyContinue | ForEach-Object { try { $_ | ConvertFrom-Json } catch {} })
$new = @($sig | Where-Object { $_.kind -ne 'retired' -and [datetime]$_.at -gt $since })
$lessons = @(foreach ($f in (Join-Path $KitConf.Kit 'LESSONS.md'), (Join-Path $KitConf.Kit 'LESSONS.local.md')) { $sk = ''; foreach ($l in (Read-KitLessonLines $f)) { if ($l -match '^## (.+)$') { $sk = $Matches[1].Trim() } elseif ($l -match '^- (.+)$' -and $sk) { [pscustomobject]@{ skill = $sk; text = $Matches[1] } } } })
$groups = @(Get-KitSignalGroups $new $lessons | Sort-Object n -Descending)
$retired = @($sig | Where-Object kind -eq 'retired' | ForEach-Object { [pscustomobject]@{ skill = $_.skill; text = $_.text; words = (Get-KitWordSet $_.text) } })
$regSim = [double](Get-KitParam 'tidy.regressionSimilarity'); $back = @(foreach ($s in $new) { $w = Get-KitWordSet $s.text; $r = @($retired | Where-Object { $_.skill -eq $s.skill -and (Get-KitOverlap $_.words $w) -ge $regSim } | Select-Object -First 1); if ($r) { "$($s.skill): $(& $cut $s.text 100) <- retired: $(& $cut $r[0].text 100)" } })
$log = @(Read-KitLog -Since $from | Where-Object { [datetime]$_.at -gt $since })
$by = { param($S, $E) @($log | Where-Object { $_.stream -eq $S -and $_.event -match $E }) }; $deny = & $by guard '^deny$'
$errs = @($log | Where-Object { $_.stream -eq 'calls' -and "$($_.rc)" -ne '3' -and ($_.event -eq 'error' -or "$($_.rc)" -eq '2' -or ($_.event -eq 'end' -and $_.error)) })   # end + error: Stop-KitVerb; rc 3 = queued / overflow / fallback (local-model.ps1): a route, not a crash
$bld = & $by builds '^end$'
$envF = & $by env 'fail'
$runs = @(Read-KitJsonFiles (Get-KitPath launches) 'self-*.json' | Where-Object { $_.at -and [datetime]$_.at -gt $since } | Sort-Object { [datetime]$_.at })
$bRuns = @(Get-KitBoardRuns $since -All -NoLabel | Where-Object { $_.started -gt $since } | Sort-Object started)   # runs outside a workflow (usage.ps1)
$qa = @(Get-ChildItem (Get-KitPath qa-runs) -Directory -ErrorAction SilentlyContinue | Where-Object LastWriteTime -gt $since)
$lp = if ("$(@($steps | Where-Object step -eq 'lint').out)" -match '(\d+) problem') { [int]$Matches[1] } else { 0 }
$oc = @(if (Get-Command Get-KitOutcomeLines -ErrorAction SilentlyContinue) { Get-KitOutcomeLines })
$srs = @(if (Get-Command Read-KitStandingRules -ErrorAction SilentlyContinue) { if ($DryRun) { Get-KitDecisionPatterns | ForEach-Object { "candidate: asked `"$(& $cut $_.question)`" -> `"$(& $cut $_.answer 90)`" ($(@($_.evidence) -join ', '))" } } else { Read-KitStandingRules | Where-Object status -eq 'proposed' | ForEach-Object { "$($_.id) (ask $($_.askId)): asked `"$(& $cut $_.question)`" -> `"$(& $cut $_.answer 90)`"" } } })
$work = $new.Count + $deny.Count + $errs.Count + $back.Count + $lp + @($steps | Where-Object state -eq 'failed').Count + @($oc | Where-Object { $_ -like 'cause *' }).Count + $srs.Count   # failed steps, lint, repeat causes, rule proposals: the judge sees them
$min = [double](Get-KitParam 'tidy.judgeMinutes')
$hit = { param($g) "$(& $cut $g.text)$(if ($g.refs) { " refs $($g.refs -join ',')" })$(if ($g.lesson) { " -> lesson ($($g.score)): $(& $cut $g.lesson 90)" })" }
$top = { param($Items, [scriptblock]$Key, [int]$Max = 10) @($Items | Group-Object $Key | Sort-Object Count -Descending | Select-Object -First $Max | ForEach-Object { "$($_.Count)x $($_.Name)" }) }
$d = [Collections.Generic.List[string]]::new(); $part = { param($T, $Lines) if ($Lines) { $d.Add(''); $d.Add("## $T"); foreach ($x in $Lines) { $d.Add("- $x") } } }
$d.Add("# tidy digest $($t0.ToString('yyyy-MM-dd HH:mm'))"); $d.Add("Since the last retro ($(if ($since -eq [datetime]::MinValue) { "never; logs from $($from.ToString('yyyy-MM-dd'))" } else { $since.ToString('yyyy-MM-dd HH:mm') })): $($new.Count) signal(s), $($deny.Count) guard block(s), $($errs.Count) script error(s), $($runs.Count + $bRuns.Count) run(s) ($($bRuns.Count) outside a workflow), $($qa.Count) QA run(s).")
& $part 'Signal groups (2+ = lesson candidate; a matched lesson = bump it)' @($groups | Where-Object n -ge 2 | Select-Object -First 25 | ForEach-Object { "$($_.n)x $($_.skill) [$($_.kinds)] $(& $hit $_)" })
& $part 'Single signals' @($groups | Where-Object n -lt 2 | Select-Object -First 30 | ForEach-Object { "$($_.skill) [$($_.kinds)] $(& $hit $_)" })
& $part 'Retired lessons seen again (regression candidates)' @($back | Select-Object -First 10)
& $part 'Outcomes, 30 days (worst areas, most fix rounds, repeat causes: lesson or rule candidates)' $oc
& $part 'Standing rules proposed (owner answers repeated 3+ times; the owner approves in one decide ask)' $srs
& $part 'Parity next (proposals; a parity kitty closes them: supervise PARITY)' $pn
& $part 'Guard blocks' (& $top $deny { & $cut $_.why 110 })
& $part 'Wasted round trips per agent (guard denies)' @(if ($deny.Count) { Format-KitWastedTrips $deny @() 10 })
& $part 'Script errors (crash or usage)' (& $top $errs { "$($_.script) $($_.verb): $(if ($_.error) { & $cut $_.error 90 } else { "exit $($_.rc), message on stderr only (not a crash)" })" })
& $part 'Builds per kind (gate)' @($bld | Group-Object kind | ForEach-Object { $q = @($_.Group.sec | ForEach-Object { [double]$_ } | Sort-Object); "$($_.Name): $($_.Count), $(@($_.Group | Where-Object { "$($_.code)" -ne '0' }).Count) failed, p50 $($q[[int][math]::Floor(($q.Count - 1) / 2)]) s, max $($q[-1]) s, wait max $(($_.Group.waitSec | Measure-Object -Maximum).Maximum) s, peak max $(($_.Group.peakGB | Measure-Object -Maximum).Maximum) GB" })
& $part 'Local env failures' (& $top $envF { "$($_.event) $($_.env) $($_.service)".Trim() } 8)
& $part 'Runs since' @(@($runs | Select-Object -Last 15 | ForEach-Object { "$($_.run) ($(Split-Path "$($_.script)" -Leaf)) spent $([int]$_.spent) of $([int]$_.cap)" }) + @($bRuns | Select-Object -Last 15 | ForEach-Object { "$($_.run) ($($_.kind), $($_.agents) agent(s), no workflow) spent $($_.spend)" }) + @($qa | Select-Object -Last 10 | ForEach-Object { "QA $($_.Name)$(Get-KitQaRunGap $_.FullName)" }))
& $part 'Upkeep (no LLM)' @(@($steps | ForEach-Object { "$($_.step): $($_.state) ($($_.sec) s)$(if ($_.out) { ': ' + (& $cut ($_.out -join ' | ') 400) })" }) + @(Invoke-KitHooks Get-KitHealthLinesAudit))
$file = Join-Path (Get-KitPath retros -Create) "$(New-KitName digest '' (Get-KitPath retros)).md"   # digest, a tie digest-2; its time is the at field
[IO.File]::WriteAllText($file, (($d -join "`n") + "`n"))
$stamped = -not $work -and -not $DryRun -and -not @($steps | Where-Object state -eq 'failed').Count
if ($stamped) { $null = Invoke-Tidy done -At (Get-KitStamp stored $t0) }   # nothing to judge
$o = [ordered]@{ digest = $file; at = (Get-KitStamp stored $t0); work = $work; groups = @($groups | Where-Object n -ge 2).Count; minutes = $min; stamped = $stamped; parity = $pn; sec = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1); steps = @($steps | ForEach-Object { "$($_.step) $($_.state) $($_.sec)s" }) }
if ($pf) { Write-KitAtomic "$pf.json" ($o | ConvertTo-Json -Compress) }   # -Detach reads it
if ($Json) { $o | ConvertTo-Json -Compress; return }
"DIGEST $file"; "AT $($o.at)"; "WORK $work ($($o.groups) group(s) of 2+)$(if ($stamped) { '; nothing to judge: last retro stamped' })"; "MINUTES $min"; $o.steps | ForEach-Object { "  $_" }
}
# signals of one skill joined when any two overlap >= $Min; each group with its closest lesson (bump candidate)
function Get-KitSignalGroups($Signals, $Lessons, [double]$Min = (Get-KitParam 'tidy.groupSimilarity')) {
  $groups = [Collections.Generic.List[object]]::new()
  foreach ($s in $Signals) {
    $w = Get-KitWordSet $s.text; $hit = $null
    foreach ($g in $groups) { if ($g.skill -eq $s.skill -and @($g.words | Where-Object { (Get-KitOverlap $_ $w) -ge $Min }).Count) { $hit = $g; break } }
    if ($hit) { $hit.items.Add($s); $hit.words.Add($w) } else { $groups.Add([pscustomobject]@{ skill = $s.skill; items = [Collections.Generic.List[object]]@($s); words = [Collections.Generic.List[object]]@(, $w) }) }
  }
  foreach ($g in $groups) {
    $best = $null; $bs = 0
    foreach ($l in @($Lessons | Where-Object skill -eq $g.skill)) { $lw = Get-KitWordSet $l.text; $sc = @($g.words | ForEach-Object { Get-KitOverlap $_ $lw } | Measure-Object -Maximum).Maximum; if ($sc -gt $bs) { $bs = $sc; $best = $l } }
    [pscustomobject]@{ skill = $g.skill; n = $g.items.Count; kinds = @($g.items.kind | Select-Object -Unique) -join ','; text = $g.items[0].text; refs = @($g.items.ref | Where-Object { $_ } | Select-Object -Unique); lesson = $(if ($bs -ge $Min) { $best.text }); score = [math]::Round($bs, 2) }
  }
}
function Get-OrphanQaItems([int]$Hours = 48) {
  $live = @(Read-KitJsonFiles (Get-KitPath launches -Create) |
      Where-Object { -not $_.completed -and (Test-KitHolder $_) -ne $false } | ForEach-Object { [string]$(if ($_.runDir) { $_.runDir } else { $_.args.runDir }) } | Where-Object { $_ } | ForEach-Object { Split-Path $_ -Leaf })
  $rows = $null; $rh = [double](Get-KitParam 'board.rowHours')
  foreach ($d in Get-ChildItem -LiteralPath (Get-KitPath qa-runs) -Directory -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt (Get-Date).AddHours(-$Hours) -and $_.Name -notin $live }) {
    $codes = @(); $fails = @(); $rj = try { Read-KitText (Join-Path $d.FullName 'run.json') | ConvertFrom-Json } catch { $null }
    foreach ($it in @($rj.items)) {
      $c = [string]$it.code; $id = Join-Path $d.FullName $c
      if (-not $c -or -not (Test-Path (Join-Path $id 'results.json')) -or (Test-Path (Join-Path $id 'finalize.json')) -or (Test-Path (Join-Path $id 'held.json'))) { continue }
      $codes += $c
      $res = try { Get-Content -ErrorAction Stop (Join-Path $id 'results.json') -Raw | ConvertFrom-Json } catch { $null }
      if (@($res.checks | Where-Object { $_.result -eq 'FAIL' -and -not $_.verify }).Count) { $fails += $c }
    }
    if (-not $codes.Count) { continue }
    # agents a live session runs without a workflow (board rows of the run's name): its own = still worked; another's = owned there
    if ($null -eq $rows) { $rows = @(Read-KitJsonFiles (Get-KitPath board) '*.json' $rh | Where-Object { $_.status -notin 'left', 'crashed' -and $_.run -and $_.beat -and ((Get-Date) - [datetime]$_.beat).TotalHours -lt $rh -and (Test-KitHolder $_) -eq $true }) }
    $wk = @($rows | Where-Object { "$($_.run)" -in @($d.Name, "$($rj.name)") }); if (@($wk | Where-Object { Test-KitMine $_ }).Count) { continue }
    [pscustomobject]@{ run = $d.Name; dir = $d.FullName; codes = $codes; fails = $fails; owner = $(if ($wk.Count) { Get-KitSessionLabel $wk[0] }) }
  }
}
# ---- collisions: a step result that reports a collision / halt, open until a later run delivers its area (supervise)
# 'another agent' alone appears in normal fix reports (false ACT)
function Test-KitCollision([string]$Text) {
  $Text -match '(?i)duplicate (agent|copy|writer|instance|session)|\b(agents?|cop(y|ies)|writers?|sessions?) collid|collid\w* with (an)?other (agent|writer|session)|two (agents|writers|sessions) (on|in|editing|writing) the same|another (agent|writer|session) (is|was) (also )?(editing|writing|running) (in |on )?(the same|this|my)|(halted|stopped editing)\b.{0,60}\b(another|other|duplicate|second) (agent|writer|session)'
}
# a step label's area: build:area-ASK-3, fix:ASK-3@2 and resume:ASK-3 share ASK-3
function Get-KitAreaKey([string]$Label) { ("$Label" -split ':')[-1] -replace '@.*$' -replace '^area-' }
# collisions still open: no later run (created after) delivered MRs for that area
function Select-KitOpenCollisions($Collisions, [hashtable]$DeliveredAt) { @($Collisions | Where-Object { -not ($DeliveredAt[(Get-KitAreaKey $_.label)] -gt $_.created) }) }

# track add with no -Task, MRs titled for 2+ tasks (buildy track step): one add per task, every other flag passed on; an MR naming
# no task (title or branch) is named in a NOTE, never a silent drop
function Invoke-KitTrackAddPerTask($Refs, $Bound) {
  $by = @{}; foreach ($r in $Refs) { $by[$r] = TaskOfMr $r }
  $un = @($Refs | Where-Object { -not $by[$_] }); if ($un.Count) { "NOTE: $($un -join ', ') name(s) no task in title or branch: not registered (track add -Task <id> -Mrs ...)" }
  $sp = @{} + $Bound; foreach ($x in 'Mrs', 'Task', 'Action') { $sp.Remove($x) }
  foreach ($t in @($by.Values | Where-Object { $_ } | Select-Object -Unique)) { Invoke-Track add -Task $t -Mrs @($Refs | Where-Object { $by[$_] -eq $t }) @sp }
}
# ---- decisions: the Decisions checklist, scope-word branches (from bossy.ps1: its token cap)
function Get-KitItemTaskMap {   # run item <-> task: every launched brief's agents (run, agent id, item ids, task); one answer serves both names
  $rows = @(); foreach ($f in @(Read-KitJsonFiles (Get-KitPath launches))) { $ba = if ($f.args) { $f.args } else { $f }
    foreach ($ag in @($ba.agents)) { if (-not "$($ag.id)") { continue }; $ts = @(@(NormTask "$($ag.task)") + @(Get-KitItemTasks "$($ag.items)") | Where-Object { $_ } | Select-Object -Unique)
      if ($ts.Count) { $rows += [pscustomobject]@{ run = "$($ba.run)"; agent = "$($ag.id)"; items = @("$($ag.items)" -split '[\s,;]+' | Where-Object { $_ }); tasks = $ts } } } }
  # a task's own item ids (its state itemIds: the area task of a run item): any run, for an item id that one task owns (stubs without a spec title do not count)
  $own = @{}; foreach ($x in @(Read-KitJsonFiles (Get-KitPath tasks))) { if ($x.task) { foreach ($i in @($x.itemIds | Where-Object { $_ })) { $own["$i"] = @($own["$i"]) + @([pscustomobject]@{ t = "$($x.task)"; real = [bool]$x.spec.title }) } } }
  foreach ($i in @($own.Keys)) { $o1 = @($own[$i] | Where-Object real); if ($o1.Count -ne 1) { $o1 = @($own[$i]) }; if ($o1.Count -eq 1) { $rows += [pscustomobject]@{ run = '*'; agent = ''; items = @($i); tasks = @($o1.t) } } }
  $rows }
# the task's Decisions checklist (Format-KitDecisionItems), no comment
function Publish-KitDecisions([string]$Task, [string]$Link) {
  $rows = @(Get-KitTaskDecisionRows $Task); if (-not $rows.Count) { return "NONE $Task`: no decision records for it (decide ask / record -Task)" }
  $tt = try { Get-TrackerTask $Task } catch { $null }; if (-not $tt.name) { return "SKIP $Task`: no readable tracker task (an item code?): nothing published" }   # -Item A2 resolves to task A2
  if (-not $Link) { $Link = "$((Read-KitState (Get-KitTaskFile $Task)).decisions.link)" }
  $items = @(Format-KitDecisionItems $rows $Link $Task)
  $null = Test-KitProse -Kind decisions -Text (@($items.text) -join "`n")   # warnings only: the records are the facts
  $r = Set-KitTaskChecklist $Task 'Decisions' $items
  Update-KitTaskIndex $Task { param($x) $x.decisions = [ordered]@{ rows = $rows; link = $Link; publishedAt = (Get-KitStamp) } }
  "PUBLISHED decisions of $Task ($(@($items | Where-Object { $_.done -and $_.text -notmatch ' → superseded by |^plan · ' }).Count) in force, $(@($items | Where-Object { -not $_.done }).Count) open): $(if ("$r") { "$r" } else { 'checklist updated' })"
}
# a person's scope word names an item, the gates ask by branch or MR (wt commit, devtools.py mr / precheck / merge; 2026-11-26: 3
# refusals with a word on record): the record also takes the branches of the item's area and the MRs opened from those branches.
# Area = the board entries listing the item (the record's run while one of its agents is live: a left entry holds the short area
# id its slots are leased under; a run that left, or no run: live entries only); branches = that area's leased slots +
# the worktrees of its live entries that no other holder leases; MRs = the scope log's area rows of those branches (never the
# task's other areas). An ask (pending, or answered by a deny pick) is no word: only source askuser / chat. bossy.ps1 decide saves
# every record through it; branches known: kept
function Add-ScopeKeys($Rec) {
  if ("$($Rec.gate)" -ne 'scope' -or "$($Rec.source)" -notin 'askuser', 'chat' -or -not $Rec.item -or @($Rec.branches | Where-Object { $_ }).Count) { return }
  $it = "$($Rec.item)"
  $bd = @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_ -and (-not $Rec.run -or "$($_.run)" -eq "$($Rec.run)") })
  $alive = [bool]($Rec.run -and @($bd | Where-Object { "$($_.status)" -ne 'left' }).Count)   # a run with no live agent: its names may be another run's now
  $on = @($bd | Where-Object { ($alive -or "$($_.status)" -ne 'left') -and $it -in @("$($_.items)" -split '[\s,]+') })
  $areas = @($on | ForEach-Object { "$($_.area)"; "$($_.agent)" } | Where-Object { $_ } | Select-Object -Unique); if (-not $areas.Count) { return }
  $slots = @(Read-KitJsonFiles (Get-KitPath wt-slots) | Where-Object { $_ -and -not $_.parked })
  $foreign = @($slots | Where-Object { $_.agent -notin $areas } | ForEach-Object { "$($_.path)" -replace '\\', '/' })
  $br = @(@($slots | Where-Object { $_.agent -in $areas } | ForEach-Object branch) +
    @($on | Where-Object { "$($_.status)" -ne 'left' } | ForEach-Object { @($_.worktrees) } | Where-Object { $_ -and ("$_" -replace '\\', '/') -notin $foreign -and (Test-Path -LiteralPath $_) } | ForEach-Object { "$(git -C $_ branch --show-current 2>$null)".Trim() }) | Where-Object { $_ } | Select-Object -Unique)
  if (-not $br.Count) { return }
  $mrs = @(@($Rec.mrs) + @(Read-KitLog scope-log (Get-Date).AddDays(-30) | Where-Object { $_.event -eq 'area' -and $_.branch -in $br } | ForEach-Object mr) | Where-Object { $_ } | Select-Object -Unique)
  $Rec | Add-Member -Force branches $br; $Rec | Add-Member -Force mrs $mrs
}
# an agent's branches (its leased pool slots, its checkpoint worktrees): an answered scope ask records them (wt commit checks by branch)
function Get-KitAgentBranches([string]$Agent, [string]$Run = '') {
  if (-not $Agent) { return @() }
  $ck = Get-KitCheckpoint $Agent $Run
  @(@(Read-KitJsonFiles (Get-KitPath wt-slots) | Where-Object { $_.agent -eq $Agent -and -not $_.parked } | ForEach-Object branch) +
    @(@($ck.worktrees) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | ForEach-Object { "$(git -C $_ branch --show-current 2>$null)".Trim() }) | Where-Object { $_ } | Select-Object -Unique)
}

# ---- run end: a closed run's board rows and leases, launch -Done, the launch -Self SUM (from bossy.ps1: its token cap)
# owner 2026-11-26 (a stopped /testy left 3 rows STUCK): the rows of a closed run's names (its run, its run folder) are left and,
# without -Rows, their leases released. Kept: a row that joined or beat after the run's last write (a workflow agent's transcript
# is in the run folder: a later beat = a one-off agent under the same name; no run folder: a row inside its beat window), every
# row of a name another live launch uses (a relaunch into the same run folder), the coordinator
function Close-KitRunRows([string[]]$Files, [switch]$Rows, [string]$By = 'launch -Done') {
  $recs = @($Files | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | ForEach-Object { $lf = $_; try { Get-Content -ErrorAction Stop -LiteralPath $lf -Raw | ConvertFrom-Json | Add-Member -Force NoteProperty file $lf -PassThru } catch {} })
  $namesOf = { param($r) @(@("$($r.run)", "$(Get-LaunchRunName $r.args)") + @(@($r.runDir, $r.args.runDir) | Where-Object { $_ } | ForEach-Object { Split-Path "$_".TrimEnd('\', '/') -Leaf }) | Where-Object { $_ } | Select-Object -Unique) }
  $names = @($recs | ForEach-Object { & $namesOf $_ } | Select-Object -Unique); if (-not $names.Count) { return }
  $wfs = @(Get-KitWorkflowDirs); $dirOf = { param($r) if ($r.wfDir) { "$($r.wfDir)" } elseif ($r.runId) { "$(@($wfs | Where-Object Name -eq $r.runId)[0].FullName)" } }
  $busy = @(Read-KitJsonFiles (Get-KitPath launches) | Where-Object { $_.script -and -not $_.completed -and $_.file -notin @($recs.file) } | Where-Object { $d = & $dirOf $_; if ($d) { Test-KitRunLive $d @() } else { (Test-KitHolder $_) -eq $true } } | ForEach-Object { & $namesOf $_ })
  $ends = @($recs | ForEach-Object { & $dirOf $_ } | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | ForEach-Object { Get-KitWorkflowLastWrite $_ })
  $end = if ($ends.Count) { ($ends | Measure-Object -Maximum).Maximum.AddMinutes(2) }
  $all = @(Read-KitJsonFiles (Get-KitPath board))
  $cut = if ($end) { $end } else { (Get-Date).AddMinutes(-[double](Get-KitParam 'idle.beatMinutes')) }; $past = { param($t) -not $t -or [datetime]$t -le $cut }
  # an agent still writing its transcript works (a long check beats nothing): kept (site-fixes-63ym: a one-off devy lost its slot mid-run)
  $fresh = (Get-Date).AddMinutes(-[double](Get-KitParam 'idle.beatMinutes')); $working = { param($r) "$($r.transcript)" -and (Test-Path -LiteralPath "$($r.transcript)") -and (Get-Item -LiteralPath "$($r.transcript)").LastWriteTime -gt $fresh }
  $gone = @($all | Where-Object { $_.status -ne 'left' -and "$($_.run)" -in $names -and "$($_.run)" -notin $busy -and "$($_.type)" -ne 'coordinator' -and (& $past $_.beat) -and (-not $end -or (& $past $_.joined)) -and -not (& $working $_) })
  if (-not $gone.Count) { return }
  foreach ($e in $gone) { Update-BoardEntry $e.file { param($x) $x.status = 'left'; $x | Add-Member -Force NoteProperty finished (Get-KitStamp); $x | Add-Member -Force NoteProperty closedBy $By; $x } }
  "board: $($gone.Count) row(s) of the closed run left ($(@($gone | ForEach-Object { "$($_.agent) [$($_.run)]" }) -join ', '))"
  if ($Rows) { return }
  $ids = @($gone.agent | Select-Object -Unique | Where-Object { $ag = $_; -not @($all | Where-Object { $_.agent -eq $ag -and $_.status -ne 'left' -and $_.session -notin @($gone.session) }).Count })
  foreach ($e in $gone) { try { Stop-KitLeftShells $e } catch { } }
  if ($ids.Count) { foreach ($ag in $ids) { $null = Remove-KitPoolWaits $ag }; Invoke-KitReleaseAgent -Agent $ids -Reason "run closed ($By)" }
}
# Invoke-KitHooks Close-KitFinishedRuns (health, recover, resume) runs this too: the rows of runs completed in the last 2 h (closed by
# their journal, nobody ran launch -Done). Rows only, no output, no child process (the health hook's 2 s): the lease grace releases
function Close-KitFinishedRunsRows { try { $since = (Get-Date).AddHours(-2); $null = Close-KitRunRows @(Read-KitJsonFiles (Get-KitPath launches) | Where-Object { $_.script -and $_.completed -and [datetime]$_.completed -gt $since } | ForEach-Object file) -Rows -By 'run finished' } catch { } }
# board leave found no row to leave: why, and what to do (owner 2026-11-26: -Force on a row supervise had already left said
# "unknown session ''"). An agent whose rows all left: exit 0; -Force on a row that beats in a live session: kept, exit 1
function Get-KitLeaveMiss([string]$Session, [string]$Agent, [string]$Run, [bool]$Force, $Rows, [double]$StaleMin) {
  $own = @($Rows | Where-Object { $Agent -and -not $Session -and $_.agent -eq $Agent -and (-not $Run -or $_.run -eq $Run) } | Sort-Object { "$($_.beat)" })
  $open = @($own | Where-Object status -ne 'left')
  if ($open.Count) { return [pscustomobject]@{ code = 1; text = "board leave -Force: $Agent ($($open[-1].session)) beat $([int]((Get-Date) - [datetime]$open[-1].beat).TotalMinutes) min ago in a live session: kept (-Force leaves a row quiet for $StaleMin min or whose session process is gone; a stopped run: bossy.ps1 launch -Done -RunId <id> leaves its rows)" } }
  if ($own.Count) { $r = $own[-1]; $why = @('crashed', 'finished', 'takenOverAt', 'paused', 'stopped' | Where-Object { Get-KitMember $r $_ })[0]
    return [pscustomobject]@{ code = 0; text = "board leave: $Agent already left ($($r.session)$(if ($why) { ", $($why -replace 'At$')" })$(if ($r.closedBy) { " by $($r.closedBy)" }), last beat $(([datetime]$r.beat).ToString('HH:mm'))): nothing to do" } }
  [pscustomobject]@{ code = 1; text = "board leave: unknown session '$Session' (nothing left; token lost: -Agent [-Run]; a gone row: -Force)" }
}
# board leave while the row's agent has a gated check running: the refusal text, else nothing (2026-12-02: a devy left mid-check
# twice: its Monitor and the result went with it)
function Get-KitLeaveCheck([string]$RowFile) {
  $lr = try { Get-Content $RowFile -Raw | ConvertFrom-Json } catch { $null }; $gl = Get-KitGateLedger
  $ck = @(foreach ($gf in @(Get-ChildItem $gl, (Join-Path $gl 'queue') -Filter '*.json' -File -ErrorAction SilentlyContinue)) { $g = try { Get-Content $gf.FullName -Raw | ConvertFrom-Json } catch { $null }; if ($g.pid -and $lr.agent -and "$($g.owner)" -eq "$($lr.agent)" -and (Test-KitPid $g.pid $g.start)) { $g } })
  if ($ck.Count) { "refused: your check still runs ($(@($ck | ForEach-Object { "$($_.kind) pid $($_.pid)$(if ($_.dir) { " in $($_.dir)" })" }) -join '; ')): leaving now loses its Monitor and its result. Wait for it (keep the Monitor), then leave or hand off; -Force leaves anyway" }
}
# launch -Done, its last steps: stop-learn, the records completed, the run's rows closed
function Complete-KitLaunchDone($Hit, [string[]]$Files) {
  foreach ($h in $Hit) { Invoke-KitStopLearn $h 'launch -Done' | ForEach-Object { Write-Host "[launch] $_" } }
  foreach ($rid in @($Hit | Where-Object { -not $_.completed } | ForEach-Object { "$($_.runId)" } | Where-Object { $_ } | Select-Object -Unique)) { Add-KitRelaunchObs $rid }   # once per run, once per launch -Done
  foreach ($x in $Files) { Invoke-KitLocked $x { $r = Get-Content -LiteralPath $x -Raw | ConvertFrom-Json -AsHashtable; $r.completed = (Get-KitStamp); Write-KitState $x $r } }
  Write-Host "[launch] marked completed: $(@($Files | ForEach-Object { Split-Path $_ -Leaf }) -join ', ')"
  try { Close-KitRunRows $Files | ForEach-Object { Write-Host "[launch] $_" } } catch { Write-Host "[launch] board rows not closed: $_" }
}
# workflows.relaunchTries' observation (owner 2026-12-03): the most relaunches one step of the run needed (<label>@redo<n> /
# ~retry<n>); a step whose last try still left no result = censored (timeout)
function Add-KitRelaunchObs([string]$RunId) {
  $wd = @(if ($RunId) { Get-KitWorkflowDirs | Where-Object Name -eq $RunId })[0]; $j = if ($wd) { Join-Path $wd.FullName 'journal.jsonl' }; if (-not $j -or -not (Test-Path -LiteralPath $j)) { return }
  $ev = @(Get-Content -LiteralPath $j | ForEach-Object { try { $_ | ConvertFrom-Json } catch { } }); $got = @($ev | Where-Object type -eq 'result' | ForEach-Object agentId)
  $by = @{}; foreach ($s in @($ev | Where-Object type -eq 'started')) { $b = "$($s.label)" -replace '~retry\d+$|@redo\d*$'; if (-not $by[$b]) { $by[$b] = @() }; $by[$b] += , $s }
  $n = 0; $cut = $false; foreach ($b in @($by.Keys)) { $re = @($by[$b] | Where-Object { "$($_.label)" -match '(~retry\d+|@redo\d*)$' }).Count; if ($re -gt $n) { $n = $re }; if ($re -and $by[$b][-1].agentId -notin $got) { $cut = $true } }
  Add-KitParamObs 'workflows.relaunchTries' $n '' $(if ($cut) { 'timeout' } else { 'ok' })
}
# launch -Self prints these after RECORDED; SUM = the fnv of every BUDGET / CONFIG / TASKS / AREA TASK line (buildy.js and testy.js
# recOk hash the same lines: a relay that drops or re-words a TASKS REFUSED or AREA TASK line is refused). One line each, no
# trailing blank, ASCII only (a relay re-types other characters)
function Format-KitLaunchLines($Lines) { @($Lines | ForEach-Object { "$_" -split "`r?`n" } | ForEach-Object { ($_ -replace '[^\x20-\x7E]', '?').TrimEnd() } | Where-Object { $_ }) }
function Get-KitLaunchSum([string[]]$Lines) { "SUM $(Get-KitFnv (@($Lines -cmatch '^(BUDGET|CONFIG|TASKS|AREA TASK)') -join "`n"))" }

# ---- decision loops: an area whose last report repeats a decision it reported before (supervise)
# buildy.js waits once per decision id: a report that names the id again (the answer never reached the agent, or named no option)
# is dropped and the area ends without its items (owner 2026-11-26: two areas of one run ended 'Failed', no flag). One row per
# area: label + created (Select-KitOpenCollisions: open until a later run delivers the area), the decision id and its question.
# Open for 24 h after the run's last write, closed runs too; gone once every repeated decision is answered after that write. A
# ship: report never counts (the Decide stage empties needsDecision, so the area ships its other MRs and drops the item); a step
# that died without a result is not running (Get-JournalRunning)
function Get-KitDecisionLoops($Events, $Dir) {
  $lw = Get-KitWorkflowLastWrite $Dir.FullName; if (((Get-Date) - $lw).TotalHours -ge 24) { return }
  $lab = @{}; $by = [ordered]@{}; $st = @($Events | Where-Object type -eq 'started'); $res = @($Events | Where-Object type -eq 'result')
  foreach ($s in $st) { $lab[$s.agentId] = "$($s.label)" -replace '~retry\d+$|-retry(?=:|$)|@redo\d*$' }
  foreach ($r in $res) { $l = $lab[$r.agentId]
    if ("$l" -notmatch '^(?!ship:)[\w-]+:.' -or $null -eq $r.result.needsDecision) { continue }
    $ak = Get-KitAreaKey $l; if (-not $by.Contains($ak)) { $by[$ak] = @() }; $by[$ak] += , [pscustomobject]@{ label = $l; result = $r.result } }
  $live = @(Get-JournalRunning $st @($res.agentId) | ForEach-Object { Get-KitAreaKey $lab[$_.agentId] })   # a step of the area still runs: it may yet settle
  foreach ($ak in @($by.Keys)) { $rep = @($by[$ak]); if ($rep.Count -lt 2 -or $ak -in $live) { continue }
    $seen = @($rep[0..($rep.Count - 2)] | ForEach-Object { @($_.result.needsDecision) } | ForEach-Object { "$($_.decisionId)" } | Where-Object { $_ })
    $again = @(@($rep[-1].result.needsDecision) | Where-Object { "$($_.decisionId)" -in $seen }); if (-not $again.Count) { continue }
    $ids = @($again | ForEach-Object { "$($_.decisionId)" } | Select-Object -Unique); $q = ("$($again[0].question)" -replace '\s+', ' ').Trim(); if ($q.Length -gt 300) { $q = $q.Substring(0, 297) + '...' }
    if (@(Read-KitJsonFiles (Get-KitPath decisions) | Where-Object { "$($_.id)" -in $ids -and $_.answeredAt -and [datetime]$_.answeredAt -gt $lw }).Count -ge $ids.Count) { continue }
    $n = 1 + @($rep[0..($rep.Count - 2)] | Where-Object { $ids[0] -in @(@($_.result.needsDecision) | ForEach-Object { "$($_.decisionId)" }) }).Count
    [pscustomobject]@{ label = $rep[-1].label; created = $Dir.CreationTime
      what = "area $ak of run $($Dir.Name) ended on decision $($ids -join ', '), reported $n times ($(@($again | ForEach-Object { "$($_.item)" } | Select-Object -Unique) -join ', ')): $q"
      action = "bossy.ps1 decide list: answer $($ids[0]) with the option named (decide answer -Id $($ids[0])); answered already: the answer never reached the agent. Then relaunch the area (buildy mode resume) with the answer in its resume brief."
      cols = @{ kind = 'DECISION LOOP'; who = "$ak ($($Dir.Name))"; problem = "ended on decision $($ids -join ', ') it reported $n times" } } }
}

# ---- launch tasks (launch -Self / -Tasks / -Check)
# every item task: its Items list written as the Items checklist (task-rollup.ps1; a [Bug]: own shape); a subtask the whole template,
# a parent the delivery section (rolled up from the brief's item table). One "TASKS REFUSED" line per gap; -Check (-File) writes nothing
function Test-KitLaunchTasks($A, [string]$File, [string]$RunName = '') {
  if ($File) { $A = try { Get-Content -ErrorAction Stop -LiteralPath $File -Raw | ConvertFrom-Json -AsHashtable } catch { 'usage: launch -Check -ArgsFile <buildy args .json>'; exit 2 } }
  $modeBad = @(if ($A.mode -and "$($A.mode)" -cnotin 'feature', 'bugfix', 'resume') { "TASKS REFUSED args: mode '$($A.mode)': buildy.js takes feature, bugfix or resume (re-render: devtools.py render wave-brief)" })   # 2026-12-02: 'fix' failed the launch
  $ids = @(@($A.agents) | ForEach-Object { @("$($_.task)") + @(Get-KitItemTasks "$($_.items)") } | ForEach-Object { NormTask $_ } | Where-Object { $_ } | Select-Object -Unique -First 20)
  $bd = if ($A.brief) { Split-Path ([string]$A.brief) }; $gc = { param($n) Get-Command $n -ErrorAction SilentlyContinue }   # adapters/task-rollup.ps1
  $roll = & $gc Invoke-TaskRollup; $itemsFn = & $gc Update-KitTaskItems; $triFn = & $gc Read-KitTriage; $par = @{}; $read = 0
  $out = @(foreach ($id in $ids) {
      $t = try { Get-TrackerTask $id } catch { $null }; if (-not $t.name) { continue }; $read++; $p = "$($t.parent)"
      $il = Get-KitItemsLabel; $gap = @(Get-KitTaskTextGaps $t.name $t.description -Subtask -Bug:(Test-KitBugTask $t) | Where-Object { $p -or $_ -in 'a description', $il })   # the owner's own task: Items only
      if ((Read-KitState (Get-KitTaskFile $id)).itemsSig) { $gap = @($gap | Where-Object { $_ -ne $il }) }   # a kit checklist
      if ($gap.Count) { $lg = Resolve-KitLegacyGap $id $t $gap $File; $lg.Line; $gap = @($lg.Gap); $t = $lg.T }
      if ($gap.Count) { "TASKS REFUSED ${id}: its description lacks $($gap -join ', ') (templates.md task-description): $(if ($p) { "crafty.ps1 tracker update $id -Spec <json> (crafty.ps1 'task spec')" } else { "crafty.ps1 tracker scope -Task $id -Add '**$($il):** <ids>' (the owner's text stays)" })" }
      elseif ($itemsFn -and -not $File) { try { & $itemsFn $id $t } catch { "ITEMS $id failed: $("$_".Split("`n")[0])" } }
      if (-not $p -or $par.ContainsKey($p)) { continue }
      $pt = try { Get-TrackerTask $p } catch { $null }; $par[$p] = 1; if (-not $pt.name -or "$($pt.description)" -match '<!-- kit:delivery -->') { continue }
      if ($roll -and $triFn -and -not $File -and $bd -and @((& $triFn $bd).rows).Count) { & $roll -Task $p -From $bd -Quiet; Clear-TrackerMemo $p; if ("$((Get-TrackerTask $p).description)" -match '<!-- kit:delivery -->') { continue } }
      "TASKS REFUSED ${id}: parent $p has no delivery section: bossy.ps1 track rollup -Task $p -From <brief dir with an item table (ID, Area columns)>"
    })
  if ($ids.Count -and -not $read) { $out += "TASKS UNKNOWN: none of $($ids.Count) item task(s) read from the tracker: not checked" }
  $claims = Get-KitTaskClaims $(if ($RunName) { $RunName } else { Get-LaunchRunName $A })   # any session's live run: one run per task
  $out = @($ids | Where-Object { $claims[$_] } | ForEach-Object { "TASKS REFUSED ${_}: $($claims[$_]) works on it now: add the work to that run (bossy E8), never launch it twice" }) + $out + $modeBad
  $out; if (-not $File) { return }
  if (@($out -match '^TASKS REFUSED').Count) { exit 1 }; "TASKS ok: $(@($A.agents).Count) area(s)"; exit 0
}
# 2+ areas on one task (agents[].task, else args.task; owner, 2026-11-19: one task flipped 11 times): one subtask per area, made
# once (task state areaTasks, else Find-KitAreaTask: never a second), "<kind> <product> — <area id> <area> (<repos>)", the parent's assignee; prints "AREA TASK <area> <id>"
# (buildy.js: each devy's task), writes <brief dir>/area-tasks.json (track rollup: area -> task) and the launch record's areaTasks
# bossy.ps1 launch -Self of a buildy run: the task check (not on a resume), then the area subtasks when nothing was refused
function Invoke-KitLaunchTaskSteps($A, [string]$RunName, [string]$RecFile) {
  $tk = @(if ("$($A.mode)" -ne 'resume') { try { Test-KitLaunchTasks $A -RunName $RunName } catch { "TASKS UNKNOWN: $_" } }); $tk
  if (-not ($tk -match '^TASKS REFUSED')) { try { New-KitAreaTasks $A $RunName $RecFile } catch { "AREA TASKS UNKNOWN: $_" } }
}
function New-KitAreaTasks($A, [string]$RunName, [string]$RecFile) {
  $by = [ordered]@{}; foreach ($g in @($A.agents | Where-Object { $_.id })) { $t = NormTask "$(if ($g.task) { $g.task } else { $A.task })"; if ($t) { if (-not $by.Contains($t)) { $by[$t] = @() }; $by[$t] += , $g } }
  $bd = if ($A.brief) { Split-Path ([string]$A.brief) }; $rows = @(if ($bd -and (Get-Command Read-KitTriage -ErrorAction Ignore)) { (Read-KitTriage $bd).rows })
  $rc = @{}; if ($A.brief -and (Test-Path -LiteralPath $A.brief)) { foreach ($tb in @(ConvertFrom-KitMdTables (Get-Content -LiteralPath $A.brief -Raw))) { if ($tb.head -contains 'agent' -and $tb.head -contains 'repos') { foreach ($r in $tb.rows) { $rc["$($r['agent'])"] = ("$($r['repos'])" -split '[,\s]+' | ForEach-Object { ($_ -split '@')[0] } | Where-Object { $_ }) -join ', ' } } } }
  $map = [ordered]@{}
  foreach ($t in @($by.Keys)) { $gs = @($by[$t]); if ($gs.Count -lt 2) { continue }
    $pt = Get-TrackerTask $t; if (-not $pt.name) { "AREA TASKS UNKNOWN ${t}: not read from the tracker"; continue }
    $known = (Read-KitState (Get-KitTaskFile $t)).areaTasks; $nk = Get-KitNameKind "$($pt.name)"; $nm = $nk.rest; $kind = if (Test-KitBugTask $pt) { 'Bug' } else { $nk.kind }
    $h1 = if ($A.brief -and (Test-Path -LiteralPath $A.brief)) { "$(@(Get-Content -LiteralPath $A.brief -TotalCount 3 | Where-Object { $_ -match '^#\s' })[0])" -replace '^#\s*(?:[\w -]*brief:\s*)?' -replace [regex]::Escape($t) -replace ',?\s*\d{4}-\d{2}-\d{2}\s*$' }   # "# Wave brief: <name> <id>, <date>"
    $prod = if ($nm -match ' [—-] ') { ($nm -split ' [—-] ', 2)[0].Trim() } elseif ("$h1".Trim()) { "$h1".Trim() } else { ($nm -replace '\s*\([^)]*\)\s*$').Trim() }
    $url = if ($pt.url) { "$($pt.url)" } else { Get-TrackerUrl $t }
    foreach ($g in $gs) {
      $sid = "$(Get-KitMember $known "$($g.id)")"
      if ($sid -and "$(try { (Get-TrackerTask $sid).name } catch { '' })") { $map["$($g.id)"] = $sid; "AREA TASK $($g.id) $sid (kept)"; continue }
      $area = ("$($g.area)" -split '[,;(]')[0].Trim(); if ($area.Length -gt 60) { $area = $area.Substring(0, 60).Trim() }
      $its = @("$($g.items)" -split '[,\s]+' | Where-Object { $_ }); $rp = $rc["$($g.id)"]; $ttl = "$prod — $($g.id) $area$(if ($rp) { " ($rp)" })"
      $fnd = Find-KitAreaTask $pt "$($g.id)" $ttl   # the index lost it (a create whose output was cut, a rerun): reuse, never a second subtask
      if ($fnd) { $map["$($g.id)"] = $fnd; "AREA TASK $($g.id) $fnd (found)"; $mk = "$($g.id)"; $mv = $fnd; Update-KitTaskIndex $t { param($x) $am = [ordered]@{}; if ($x.areaTasks -is [Collections.IDictionary]) { foreach ($k in $x.areaTasks.Keys) { $am[$k] = $x.areaTasks[$k] } }; $am[$mk] = $mv; $x.areaTasks = $am }; continue }
      $spec = [ordered]@{ kind = $kind; title = $ttl; parent = $t; code = "$($g.id)"; assignee = "$(@($pt.assignees)[0])"; newTask = "area $($g.id) of run $RunName"
        problem = "Area $($g.id) of $url`: $($g.area)"; goal = "Deliver items $($its -join ', ') (area $($g.id)) of the parent task."
        items = @($its | ForEach-Object { $iid = $_; $ti = "$(@($rows | Where-Object { "$($_.id)" -eq $iid } | ForEach-Object title)[0])"; [ordered]@{ code = $iid; desc = $(if ($ti) { $ti } else { $area }) } })
        acceptance = @("Items $($its -join ', ') meet the parent task's acceptance, tested on the local env."); links = @($url); proseOk = 'rendered from the brief' }
      $sf2 = Join-Path (Get-KitTemp) "area-task-$($g.id)-$PID.json"; [IO.File]::WriteAllText($sf2, ($spec | ConvertTo-Json -Depth 6))
      foreach ($try in 1, 2) { $o = (pwsh -NoProfile -NonInteractive -File $KitCmd.dev tracker create -Spec $sf2 -Force 2>&1 | Out-String); $j = try { $o.Substring($o.IndexOf('{')) | ConvertFrom-Json } catch { $null }
        if (-not $j.id -and ($fnd = Find-KitAreaTask $pt "$($g.id)" $ttl)) { $j = [pscustomobject]@{ id = $fnd; url = (Get-TrackerUrl $fnd) } }   # it landed, its output did not
        if ($j.id -or $o -notmatch 'HTTP 4\d\d' -or $o -match 'checklist') { break } }   # -Force: 2+ areas are the split (a one-item parent was reused for every area); one retry on a 4xx before the task exists; never after a timeout or a checklist failure (the task landed)
      Remove-Item -LiteralPath $sf2 -ErrorAction SilentlyContinue
      if (-not $j.id) { "AREA TASK $($g.id) FAILED: $("$o" -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)"; continue }
      $map["$($g.id)"] = "$($j.id)"; "AREA TASK $($g.id) $($j.id) $($j.url)"
      $mk = "$($g.id)"; $mv = "$($j.id)"; Update-KitTaskIndex $t { param($x) $am = [ordered]@{}; if ($x.areaTasks -is [Collections.IDictionary]) { foreach ($k in $x.areaTasks.Keys) { $am[$k] = $x.areaTasks[$k] } }; $am[$mk] = $mv; $x.areaTasks = $am }   # kept at once: a killed run's rerun reuses it, no duplicate subtask
    }
    $mt = @{} + $map; Update-KitTaskIndex $t { param($x) $am = [ordered]@{}; if ($x.areaTasks -is [Collections.IDictionary]) { foreach ($k in $x.areaTasks.Keys) { $am[$k] = $x.areaTasks[$k] } }; foreach ($k in $mt.Keys) { $am[$k] = $mt[$k] }; $x.areaTasks = $am }
  }
  if (-not $map.Count) { return }
  if ($bd -and (Test-Path -LiteralPath $bd)) { Write-KitAtomic (Join-Path $bd 'area-tasks.json') (@{ agents = @($map.Keys | ForEach-Object { [ordered]@{ id = $_; task = $map[$_] } }) } | ConvertTo-Json -Depth 4) }
  if ($RecFile -and (Test-Path -LiteralPath $RecFile)) { $r = Read-KitState $RecFile; $r.areaTasks = $map; Write-KitState $RecFile $r }
}
# the area subtask of $Task for area $Area (else the calling agent's board area, CLAUDE_AGENT): its task index areaTasks; '' = none
function Get-KitAreaSubtask([string]$Task, [string]$Area) {
  $am = (Read-KitState (Get-KitTaskFile $Task)).areaTasks; if (-not $am) { return '' }
  if (-not $Area -and $env:CLAUDE_AGENT) { $Area = "$(@(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_.agent -eq $env:CLAUDE_AGENT } | Sort-Object { [string]$_.joined } -Descending)[0].area)" }
  $sid = if ($Area) { "$(Get-KitMember $am $Area)" } else { '' }; if ($sid -and $sid -ne $Task) { $sid } else { '' }
}
# track add's step: the item's area subtask (launch -Tasks: <parent> — <area>) gets the same MRs, so its Items tick and it promotes with
# them; -OnMerged / -HoldPromotion only when the caller passed them; an unresolvable id warns (its add would exit after the item's save)
function Add-KitAreaSubtaskTrack([string]$Task, [string]$Area, [string[]]$Refs, $Bound) {
  if (-not ($sub = Get-KitAreaSubtask $Task $Area)) { return }
  $ax = @{ Task = $sub; Mrs = ($Refs -join ','); Quiet = [bool]$Bound['Quiet']; Detail = [bool]$Bound['Detail'] }
  foreach ($pk in 'OnMerged', 'HoldPromotion') { if ($Bound.ContainsKey($pk)) { $ax[$pk] = $Bound[$pk] } }
  $subErr = try { $null = Resolve-TrackerId $sub; '' } catch { "$_" }
  if ($subErr) { "WARNING area subtask $sub not tracked (the item is): $subErr" } else { Invoke-Track add @ax }
}
# ACT: an area subtask left open while its parent's tracked MRs all merged (agents tracked the parent only); fix: the parent's add with -Area
function Get-KitSuperviseFlagsAreaTasks([switch]$AutoFix) {
  $tr = Read-KitTracking
  foreach ($p in @($tr.tasks.Values | Where-Object { $_.done -and $_.doneAt -and ((Get-Date) - [datetime]$_.doneAt).TotalDays -lt 14 })) {
    $am = (Read-KitState (Get-KitTaskFile $p.task)).areaTasks; if (-not $am) { continue }
    foreach ($an in @($am.Keys)) { $sid = "$($am[$an])"; if (-not $sid -or $sid -eq $p.task -or $tr.tasks[$sid]) { continue }
      $mine = @(Get-KitAreaMrs $an | Where-Object { $_ -in @($p.mrs) })   # only an area a run delivered (never launched / dropped: none), its own MRs
      if (-not $mine.Count) { continue }
      [pscustomobject]@{ level = 'ACT'; what = "AREA TASK $sid (area $an of $($p.task)) open: its area's MRs merged, the subtask never tracked"; kind = 'AREA TASK'; who = 'tracker'
        action = "& $($KitCmd.orch) track add -Task $($p.task) -Area $an -Mrs '$($mine -join ',')' (the subtask gets the MRs: Items tick, it promotes)"; problem = "area subtask $sid not tracked"; next = "track add -Task $($p.task) -Area $an" } } }
}
# the MR refs a wave file (<waves>/<run>.json agents.<area>.mrs) records for area $Area, normalised like tracking (repo!iid)
function Get-KitAreaMrs([string]$Area) {
  @(foreach ($wf in @(Get-ChildItem (Get-KitPath waves) -Filter '*.json' -File -ErrorAction SilentlyContinue)) { $w = Read-KitState $wf.FullName; $ag = Get-KitMember (Get-KitMember $w 'agents') $Area
      foreach ($m in @(Get-KitMember $ag 'mrs')) { $u = if ($m -is [Collections.IDictionary]) { "$($m['url'])" } else { "$m" }; if ($u -match '([^/]+)/-/merge_requests/(\d+)') { "$($Matches[1])!$($Matches[2])" } elseif ($u) { $u } } }) | Select-Object -Unique
}
# an existing area subtask of $Pt (or of its own parent: some trackers nest one level only) for area $Id: a stored task file whose
# spec has code $Id under it, else a subtask named exactly $Title or carrying the area marker "— <id> " with "Area <id> of" in its text
function Find-KitAreaTask($Pt, [string]$Id, [string]$Title) {
  $par = @("$($Pt.id)", "$($Pt.parent)" | Where-Object { $_ -and $_ -ne '-' }); $live = { param($s) "$(try { (Get-TrackerTask $s).name } catch { '' })" }
  $tf = @(Get-ChildItem (Get-KitPath tasks) -Filter '*.json' -ErrorAction SilentlyContinue | Where-Object { [IO.File]::ReadAllText($_.FullName).Contains("""$Id""") } | Sort-Object LastWriteTime -Descending | Where-Object { $x = Read-KitState $_.FullName; "$($x.spec.code)" -eq $Id -and "$($x.spec.parent)" -eq "$($Pt.id)" })
  foreach ($f in $tf) { if (& $live $f.BaseName) { return $f.BaseName } }
  $mark = "— $Id "; foreach ($p in $par) { Clear-TrackerMemo $p   # a sibling area made in this launch is not in an older read
    $subs = @((Get-TrackerTask $p).subtasks | Where-Object { $_.id -and "$($_.id)" -ne "$($Pt.id)" })
    $pu = if ($Pt.url) { "$($Pt.url)" } else { Get-TrackerUrl "$($Pt.id)" }   # off $Pt itself: its marker names $Pt (two tasks under one epic)
    $hit = @($subs | Where-Object { (Get-KitNameKind "$($_.name)").rest -eq $Title -and ($p -eq "$($Pt.id)" -or "$((Get-TrackerTask $_.id).description)".Contains("Area $Id of $pu")) }) + @($subs | Where-Object { $p -eq "$($Pt.id)" -and "$($_.name) ".Contains($mark) -and "$((Get-TrackerTask $_.id).description)" -match "Area $([regex]::Escape($Id)) of" })
    $open = @($hit | Where-Object { -not (Test-TrackerStatus "$($_.status)" 'closed') }); $one = @(@($open) + @($hit) | Where-Object { $_ })[0]
    if ($one) { return "$($one.id)" } }
}
function Invoke-KitLaunchTasksVerb([string]$Run, [string]$ArgsFile, [string]$Dir) {   # buildy.js after launch -Self -NoTasks: minutes on a slow tracker, so its own step; each created area task is kept at once (a rerun reuses it)
  if (-not ($Run -and $ArgsFile)) { 'usage: launch -Tasks -Run <run> -ArgsFile <buildy args .json>'; exit 2 }
  $raw = ([IO.File]::ReadAllText((Resolve-Path -LiteralPath $ArgsFile).Path)).TrimStart([char]0xFEFF).TrimEnd("`r", "`n"); $a = $raw | ConvertFrom-Json -AsHashtable
  $sf = Get-SelfLaunchFile 'buildy.js' $Run (Get-KitFnv $raw); if (-not (Test-Path -LiteralPath $sf)) { "MISSING: no record $sf (launch -Self first)"; exit 1 }
  $ln = @(Format-KitLaunchLines (Invoke-KitLaunchTaskSteps $a $Run $sf)) + 'TASKS DONE'; $ln; Get-KitLaunchSum $ln
}
# ---- params: the bossy.ps1 param verbs (moved from lib.ps1 for its token cap)
# bossy.ps1 param verbs (audited in history and params-changes.jsonl)
function Invoke-KitParamVerb([string]$Action, [string]$Key, [string]$Value, [string]$Context, [switch]$Json) {
  $st = Read-KitParams; $reg = @(Get-KitParamKeys)
  if ($Action -eq 'history') { $h = @($st.history | Where-Object { -not $Key -or $_.key -eq $Key } | Select-Object -Last 30); if ($Json) { return ConvertTo-Json @($h) -Depth 4 -Compress }; return @($h | ForEach-Object { "$(([datetime]$_.at).ToString('yyyy-MM-dd HH:mm')) $($_.key) [$($_.ctx)] $(if ($null -ne $_.from) { $_.from } else { 'default' }) -> $(if ($null -ne $_.to) { $_.to } else { 'default' }): $($_.why)" }) }
  if ($Action -eq 'show') {
    $hm = { param($t) if ($t) { ([datetime]$t).ToString('MM-dd HH:mm') } }
    $rows = foreach ($k in @($reg | Where-Object { -not $Key -or $_ -eq $Key })) { $sp = Get-KitParamSpec $k
      $cs = @(if ((Get-KitMember $st.byKey $k)) { (Get-KitMember $st.byKey $k).Keys | Where-Object { -not $Context -or $_ -eq $Context } }); if (-not $cs.Count) { $rv = Resolve-KitParam $k $sp.default $Context $st; [pscustomobject]@{ key = $k; ctx = '_'; how = $sp.spec; default = $sp.default; effective = $rv[0]; source = $rv[1]; n = 0; win = $sp.win; range = $(if ($sp.how -ne 'config') { (Get-KitParamClamp $sp ([double]$sp.default)) -join '..' }); state = $(if ($sp.how -eq 'config') { 'config' } elseif ($rv[1] -like 'pin*') { 'pinned' } else { 'collecting' }) }; continue }
      foreach ($c in $cs) { $e = (Get-KitMember $st.byKey $k)[$c]; $rv = Resolve-KitParam $k $e.d $(if ($c -ne '_') { $c }) $st; $q = (Get-KitMember $st.queue "$k|$c")
        [pscustomobject]@{ key = $k; ctx = $c; how = $sp.spec; default = $e.d; learned = $e.rec; effective = $rv[0]; source = $rv[1]; n = [int]$e.n; conf = $e.conf; p50 = $e.p50; p90 = $e.p90; max = $e.max; clamp = [bool]$e.clamp; win = $sp.win; range = $(if ($e.d) { (Get-KitParamClamp $sp ([double]$e.d)) -join '..' }); changed = $e.changed; dir = $e.dir; why = $e.why; note = $e.note; frozen = $e.frozen; nextRisky = @(@($(if ($e.changed) { ([datetime]$e.changed).AddDays(1) }), $(if ($e.hold) { [datetime]$e.hold }), (Get-KitNow)) | Sort-Object)[-1].ToString('o'); obsNeeded = [math]::Max(0, 5 - [int]$e.fresh); shadowLeft = [math]::Max(0, [math]::Ceiling([double](Get-KitSetting 'params.shadowDays' 14) - ((Get-KitNow) - [datetime]$e.since).TotalDays))
          cadence = $e.cad.min; due = $e.cad.due; trigger = $(if ($q) { "queued: $(@($q.why) -join ',')" } else { "$($e.cad.lastTrig)" -replace ' \S+$' }); byLoad = $e.byLoad; loadP90 = @(@($e.byLoad.Keys) | Sort-Object | ForEach-Object { "$_ $($e.byLoad[$_].p90)" }) -join ', '
          state = $(if ($rv[1] -like 'pin*' -or $rv[1] -eq 'env') { 'pinned' } elseif ($e.frozen -and [datetime]$e.frozen -gt (Get-KitNow)) { 'frozen' } elseif ($rv[1] -eq 'learned') { 'live' } elseif ($null -ne $e.rec) { 'shadow' } else { 'default' }) } } }
    if ($Json) { return ConvertTo-Json @($rows) -Depth 4 -Compress }
    $when = if (-not $Key) { @('What learns when (a pass every 15 min; a key is evaluated when due):', '| Trigger | Effect |', '|---|---|', '| fail: timeout, OOM, short | one step to the safe side now; evaluated within 15 min |',
        '| new context or rule, drift, load bucket change, wake, reboot, deploy | evaluated within 15 min; its cadence back to 15 min |', '| an hour of new data, 5 new observations, its cadence due | evaluated (cadence 15 min, x2 per 3 stable passes, max 1 d) |', '| how config | never learned: its default or a kit.local.json pin |', '') }
    return @($when) + @($rows | ForEach-Object { if (-not $_.n -and $null -eq $_.learned) { "$($_.key)$(if ($_.ctx -and $_.ctx -ne '_') { " [$($_.ctx)]" }): $($_.effective) ($($_.source); $($_.state)$(if ($_.how -notmatch '^config') { ": $($_.how), window $($_.win) d, clamp $($_.range)" }))" } else { "$($_.key) [$($_.ctx)]: $($_.effective) ($($_.source)); $($_.state); default $($_.default), learned $(if ($null -ne $_.learned) { $_.learned } else { '-' })$(if ($_.shadowLeft) { ", shadow $($_.shadowLeft) d left" })$(if ($_.n) { "; n $($_.n) conf $($_.conf) p50 $($_.p50) p90 $($_.p90) max $($_.max)" })$(if ($_.clamp) { ' (clamped)' })$(if ($_.frozen) { "; frozen to $(([datetime]$_.frozen).ToString('MM-dd'))" })$(if ($_.changed) { "; last change $(& $hm $_.changed) $($_.dir): $($_.why)" })$(if ($_.note) { "; $($_.note)" })$(if ($null -ne $_.nextRisky) { "; next risky step from $(& $hm $_.nextRisky)$(if ($_.obsNeeded) { " + $($_.obsNeeded) obs" })" }); cadence $($_.cadence) min, due $(& $hm $_.due), trigger $($_.trigger)$(if ($_.loadP90) { "; p90 by load: $($_.loadP90)" })" } })
  }
  if ($Key -notin $reg) { return "ERROR unknown param '$Key' (skills/bossy/params.registry.json: $($reg -join ', '))" }
  if ($Action -eq 'pin' -and $Value -notmatch '^-?[\d.]+$') { return 'ERROR param pin <key> <number> [-Context <ctx>]' }
  $file = Get-KitPath param-state -Create; $ck = "$Key|$Context"; $cx = if ($Context) { $Context } else { '_' }
  Invoke-KitLocked $file {
    $s = Read-KitParams -Strict; foreach ($n in 'byKey', 'pins', 'approved') { if (-not $s[$n]) { $s[$n] = @{} } }
    $es = @(@(if ($s.byKey[$Key]) { if ($Context) { $s.byKey[$Key][$cx] } else { $s.byKey[$Key].Values } }) | Where-Object { $_ })   # no -Context: every context of the key
    switch ($Action) {
      'pin' { $s.pins[$ck] = @{ value = [double]$Value; at = (Get-KitStamp stored (Get-KitNow)) } }
      'unpin' { $s.pins.Remove($ck) }
      'approve' { $s.approved[$ck] = (Get-KitStamp stored (Get-KitNow)); foreach ($e in $es) { $e.ask = $null } }
      'freeze' { foreach ($e in $es) { $e.frozen = (Get-KitStamp stored (Get-KitNow).AddYears(10)) } }
      'reset' { if ($s.byKey[$Key]) { if ($Context) { $s.byKey[$Key].Remove($cx) } else { $s.byKey.Remove($Key) } } }
    }
    foreach ($e in $es) { $e.evalAt = $null; if ($e.cad -is [Collections.IDictionary]) { $e.cad.due = $null } }   # an owner's verb: evaluated at the next pass
    $why = "$Action by $((Get-KitWho).agent)"; $to = $(if ($Action -eq 'pin') { [double]$Value })
    $s.history = @(@($s.history | Where-Object { $_ }) + @{ at = (Get-KitStamp stored (Get-KitNow)); key = $Key; ctx = $cx; from = $null; to = $to; why = $why } | Select-Object -Last 200)
    Write-KitAtomic $file ($s | ConvertTo-Json -Depth 8 -Compress); Write-KitParamChange $Key $cx $null $to $why
  }
  "param $Key$(if ($Context) { " [$Context]" }): $Action$(if ($Action -eq 'pin') { " $Value" }) done"
}
# ---- ci tasks: test-only tasks a CI job raised, closed by bossy.ps1 track run once that job passes again (from supervise-resources.ps1: its token cap)
# a test-only task raised by a CI job (tracker.ciTaskPattern on its name): its description names the job URL, its pipeline and the
# Branch it failed on; that job passing again on that branch with the task's MRs in = its test (no testing docs, no person)
function Get-KitCiTask([string]$Task) {
  $rx = [string](Get-KitSetting 'tracker.ciTaskPattern' '')   # none = off (no task is CI-raised)
  if (-not $rx) { return $null }
  $tt = try { Get-TrackerTask $Task } catch { $null }
  if ("$($tt.name)" -notmatch $rx) { return $null }
  $d = "$($tt.description)" -replace '\\(?=[_*])', ''
  $ju = Invoke-HostVerb 'ci.parseUrl' @{ text = $d }   # the CI adapter reads its own job / run URLs; a CI without it: no job (bad)
  $bm = [regex]::Match($d, '(?im)^\W*Branch\W*:\W*(?<b>[\w./-]+)')
  $jn = if (-not "$($ju.job)") { @([regex]::Matches($d, '(?i)\bjob\s+[`''"](?<j>[\w.:-]{3,})[`''"]') | ForEach-Object { $_.Groups['j'].Value })[-1] }   # a pipeline link + a job name ("job `unit-test`"), no job URL
  [pscustomobject]@{ url = "$($ju.url)"; job = "$($ju.job)"; jobName = "$jn"; run = "$($ju.run)"; branch = $bm.Groups['b'].Value }
}
# pass = a newer run of the same job on the branch whose commit holds every merged MR of the job's repo; wait = none yet / still running
function Test-KitCiTaskJob($Ci, [string[]]$Mrs) {
  if (-not (($Ci.job -or $Ci.jobName) -and $Ci.run -and $Ci.branch)) { return @{ state = 'bad'; why = 'its description names no Job (URL or name), Pipeline or Branch' } }
  $refs = @($Mrs | Where-Object { "$_" -match '^[^!]+!\d+$' } | ForEach-Object { $r, $n = "$_" -split '!'; [pscustomobject]@{ repo = (ProjPath $r); n = $n } } | Where-Object repo)
  $repo = @($refs | Where-Object { $Ci.url -like "*/$($_.repo)/*" } | ForEach-Object repo)[0]; if (-not $repo) { $repo = @($refs.repo)[0] }
  if (-not $repo) { return @{ state = 'bad'; why = 'no MR ref to find its repo' } }
  $name = if ($Ci.jobName) { "$($Ci.jobName)" } else { "$(@(Invoke-HostVerb 'ci.jobs' @{ repo = $repo; id = $Ci.run }) | Where-Object { "$($_.id)" -eq $Ci.job } | ForEach-Object name | Select-Object -First 1)" }
  if (-not $name) { return @{ state = 'bad'; why = "job $($Ci.job) not found in run $($Ci.run) of $repo" } }
  $shas = @(foreach ($x in @($refs | Where-Object repo -eq $repo)) { $m = Invoke-HostVerb 'mr.get' @{ repo = $repo; n = $x.n }; @($m.merge_commit_sha, $m.squash_commit_sha, $m.sha | Where-Object { $_ })[0] })
  if (@($shas | Where-Object { -not $_ }).Count -or $shas.Count -ne @($refs | Where-Object repo -eq $repo).Count) { return @{ state = 'bad'; why = "an MR of $repo unreadable (no merge commit)" } }
  $runs = @(Invoke-HostVerb 'ci.runs' @{ repo = $repo; ref = $Ci.branch } | Where-Object { $_ }); $t0 = @($runs | Where-Object { "$($_.id)" -eq "$($Ci.run)" })[0]
  $num = "$($Ci.run)" -match '^\d+$' -and -not @($runs | Where-Object { "$($_.id)" -notmatch '^\d+$' }).Count   # else uuids, <branch>#<n>: by created_at after the task's run (unlisted: all newer)
  foreach ($run in @(if ($num) { $runs | Where-Object { [long]$_.id -gt [long]$Ci.run } | Sort-Object { [long]$_.id } -Descending } else { $runs | Where-Object { "$($_.id)" -ne "$($Ci.run)" -and (-not $t0.created_at -or [datetimeoffset]"$($_.created_at)" -gt [datetimeoffset]$t0.created_at) } | Sort-Object { "$($_.created_at)" } -Descending })) {
    if (@($shas | Where-Object { "$((Invoke-HostVerb 'repo.base' @{ repo = $repo; a = $_; b = $run.sha }).id)" -ne $_ }).Count) { continue }   # the fix not in this commit yet
    $jb = @(Invoke-HostVerb 'ci.jobs' @{ repo = $repo; id = $run.id }) | Where-Object name -eq $name | Select-Object -First 1; if (-not $jb -or (__CiWord "$($jb.status)") -in 'skipped', 'manual') { continue }   # not run there: an older run decides
    $url = if ($jb.web_url) { "$($jb.web_url)" } elseif ($jb.url) { "$($jb.url)" } else { "$($Ci.url)" }
    switch (__CiWord "$($jb.status)") { 'success' { return @{ state = 'pass'; name = $name; url = $url } } { $_ -in 'failed', 'canceled' } { return @{ state = 'fail'; why = "CI job $name $($jb.status) again on $($Ci.branch) with the fix in: $url" } } default { return @{ state = 'wait'; why = "CI job $name $($jb.status) on $($Ci.branch): $url" } } }
  }
  @{ state = 'wait'; why = "no run of CI job $name on $($Ci.branch) with $(@($Mrs) -join ', ') in yet" }
}
# its job passed: closed + ONE QA comment (qa-result, edited in place) linking the passing job; state closed | wait | the reason
function Close-KitCiTask([string]$Task, $Ci, [string[]]$Mrs) {
  $cj = Test-KitCiTaskJob $Ci $Mrs; if ($cj.state -ne 'pass') { return @{ state = $cj.state; why = "CI task not closed: $($cj.why)" } }
  try { if ("$(Set-TrackerStatus $Task 'closed')" -like 'SKIPPED*') { return @{ state = 'wait'; why = 'CI task not closed: it follows its open subtasks' } } } catch { return @{ state = 'error'; why = "could not set status 'closed' (retried next run): $_" } }
  try { $null = Set-TrackerKitComment $Task 'qa-result' (Format-KitDoc status-comment @{ event = 'ci-pass'; job = "$($cj.name)"; branch = "$($Ci.branch)"; mrs = @($Mrs | ForEach-Object { "$(Format-KitMrLink $_)" }); url = "$($cj.url)" }) } catch { Write-Warning "QA comment of $Task not written: $_" }   # formats/status-comment.json
  @{ state = 'closed'; why = "all $(@($Mrs).Count) MRs merged, CI job $($cj.name) passed on $($Ci.branch) -> closed" }
}
# track: launched areas (track.planHours) no wave lists done. -Merged: an area whose agent left for good = delivered; never joined, run ended -> planStale
function Get-KitPlannedAreas([string]$TaskId, $Since, [switch]$Merged) {
  $TaskId = NormTask $TaskId; $script:planStale = @{}
  $areaGone = { param($pr, $id) if (-not $Merged) { return $false }
    $rows = @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_.run -eq $pr.run -and $_.agent -in $id, "devy-$id" })   # devy joins as devy-<area> (buildy RID)
    $live = @($rows | Where-Object { $_.status -notin 'left', 'crashed' -and (Test-KitHolder $_) -ne $false })
    if (-not $live.Count -and @($rows | Where-Object { $_.status -eq 'left' -and -not ($_.handoffBrief -or $_.crashed -or $_.paused -or $_.takenOverBy) }).Count) { return $true }
    if (-not $live.Count -and $pr.completed) { $script:planStale[$id] = "$($pr.run)" }; $false }
  if ($null -eq $script:planRecs) {
    $script:planRecs = @(Read-KitJsonFiles (Get-KitPath launches) 'self-*.json' | Where-Object { $_.at -and ((Get-Date) - [datetime]$_.at).TotalHours -lt [double](Get-KitParam 'track.planHours') })
    $script:planDone = @{}; $planFrom = @($script:planRecs | ForEach-Object { [datetime]$_.at } | Sort-Object)[0]   # waves written since the oldest launch
    foreach ($wf in @(if ($planFrom) { Get-ChildItem (Get-KitPath waves) -Filter '*.json' -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -ge $planFrom } })) {
      $wr = try { Get-Content -LiteralPath $wf.FullName -Raw | ConvertFrom-Json } catch { $null }
      foreach ($wa in @(if ($wr.agents) { (Get-KitProps $wr.agents) })) { if (@($wa.Value.done | Where-Object { $_ }).Count) { foreach ($wm in @($wa.Value.mrs)) { $script:planDone["$($wa.Name)|$(NormRef "$($wm.url)")"] = 1 } }; foreach ($dk in @((@($wa.Value.done) -join ' ') -split '[,\s]+' | Where-Object { $_ })) { $script:planDone["$($wa.Name)|$(NormTask $dk)"] = 1 } }
    }
  }
  @(foreach ($pr in $script:planRecs) {
      if ($Since -and [datetime]$pr.at -le [datetime]$Since) { continue }
      foreach ($pa in @($pr.args.agents | Where-Object { $_.id -and $_.items })) {
        $paT = NormTask "$(Get-KitMember $pr.areaTasks "$($pa.id)")"   # an area subtask (New-KitAreaTasks): its area counts as planned
        if ($paT -and $paT -eq $TaskId) { if (-not @((Read-KitTracking).tasks[$TaskId].mrs | Where-Object { $script:planDone["$($pa.id)|$(NormRef $_)"] }).Count -and -not (& $areaGone $pr "$($pa.id)")) { "$($pa.id)" }; continue }   # delivered: a wave lists this area done with one of its MRs (area ids repeat across runs)
        if (@("$($pa.items)" -split '[,\s]+' | ForEach-Object { NormTask $_ }) -contains $TaskId -and -not $script:planDone["$($pa.id)|$TaskId"] -and -not (& $areaGone $pr "$($pa.id)")) { "$($pa.id)" }
      } }) | Select-Object -Unique
}
# ---- qa: checks per day from the QA runs' results.json (7 days): PASS / FAIL / NOT_TESTED / OUT_OF_SCOPE, NOT_TESTED causes, runs per day
$script:KitQaCauses = 'env-data', 'phone-only', 'tool-down', 'no-mail-sandbox', 'undeployed'   # testy.js CHECKS_SCHEMA cause; anything else: other
function Get-KitQaDays([datetime]$Now = (Get-Date), [int]$Days = 7, [datetime]$StatsFrom = [datetime]::MinValue) {   # StatsFrom: Get-KitStatsCutoff
  $from = $Now.Date.AddDays(1 - $Days); if ($StatsFrom -gt $from) { $from = $StatsFrom } $byDay = [ordered]@{}; foreach ($i in ($Days - 1)..0) { $byDay[$Now.Date.AddDays(-$i).ToString('yyyy-MM-dd')] = [ordered]@{} }
  $causes = [ordered]@{}; foreach ($c in @($script:KitQaCauses) + 'other') { $causes[$c] = 0 }
  # <qa-runs>/<run>/<item>/results.json, dated by its own at (a retest rewrites it), else its last write (a copy or touch moves the mtime)
  foreach ($f in @(Get-ChildItem (Get-KitPath qa-runs) -Filter 'results.json' -File -Recurse -Depth 2 -ErrorAction SilentlyContinue | Where-Object LastWriteTime -ge $from)) {
    $res = try { Get-Content -LiteralPath $f.FullName -Raw | ConvertFrom-Json -DateKind String } catch { continue }; $rt = $f.LastWriteTime; if ($res.at) { try { $rt = ([datetimeoffset]"$($res.at)").LocalDateTime } catch { } }
    if ($rt -lt $from) { continue }; $dk = $rt.ToString('yyyy-MM-dd'); $run = Split-Path (Split-Path $f.DirectoryName) -Leaf
    if (-not $byDay.Contains($dk)) { continue }; if (-not $byDay[$dk].Contains($run)) { $byDay[$dk][$run] = [ordered]@{ run = $run; items = 0; pass = 0; fail = 0; nt = 0; oos = 0 } }
    $r = $byDay[$dk][$run]; $r.items++
    foreach ($c in @($res.checks | Where-Object { $_ })) { switch ("$($c.result)") { { $_ -like 'PASS*' } { $r.pass++ } 'FAIL' { $r.fail++ } 'OUT_OF_SCOPE' { $r.oos++ }
        'NOT_TESTED' { $r.nt++; $causes[$(if ("$($c.cause)" -in $script:KitQaCauses) { "$($c.cause)" } else { 'other' })]++ } } } }
  $sum = { param($rs, [string]$k) [int](@($rs | ForEach-Object { $_[$k] }) + 0 | Measure-Object -Sum).Sum }
  [pscustomobject]@{ days = @($byDay.Keys | ForEach-Object { $rs = @($byDay[$_].Values); [pscustomobject]@{ day = $_; pass = (& $sum $rs pass); fail = (& $sum $rs fail); nt = (& $sum $rs nt); oos = (& $sum $rs oos); runs = @($rs | ForEach-Object { [pscustomobject]$_ }) } }); causes = [pscustomobject]$causes }
}

