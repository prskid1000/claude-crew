<#
task-rollup.ps1: a parent task's delivery status, triage and subtask Items checklists, all script-built,
dot-sourced by bossy.ps1 (skills/bossy/adapters/).
  bossy.ps1 track rollup -Task <parent> [-From <brief dir | item table .md>[;<another>]]   -From stores the run's triage (item
    table + agents) in the parent's task state; then rebuilds and writes what changed; a task without subtasks: its Items only
  track run calls Invoke-KitTrackRollupHook: every parent with a not-done tracked subtask or a stored triage
  bossy.ps1 track rollup -Status (-Task <parent> | -All) [-Apply]   parent status = its least advanced open subtask (lib.ps1 Sync-TrackerParent, also run on
    every status set and subtask create); dry run unless -Apply; a closed parent with an open subtask reopens
  bossy.ps1 track forget-item -Task <id> -Item <code>[,<code>]   items deleted on the tracker stay deleted (task state itemsDropped)
  bossy.ps1 track links -Task <id> | [-Since 7d] [-Apply]   a task's tracked MRs as one line of its description's links block
    (<!-- kit:mrs -->, after the doc lines; track add, devtools.py merge / finish write it); no -Task: a dry-run list unless -Apply
  bossy.ps1 track markers [-Task <id>] [-Apply]   old kit markers shown as text (ClickUp: \<!--) -> the tracker's hidden form; dry run unless -Apply
Reads: task state (.state/tasks: track), the git host (Invoke-HostVerb mr.get / mr.url; merged MRs cached for good),
the deploy log, the tracker (parent + its subtasks, one view per read). Writes (tracker adapter, only on a diff): the parent
description between <!-- kit:delivery --> / <!-- kit:triage --> markers, the parent's "Items" checklist (one per subtask, crafty adapters/task-items.ps1
Update-KitParentItems), each subtask's "Items" checklist (adapter verb checklist, else an <!-- kit:items --> description section),
one comment per milestone (all merged, deployed to <env>, all closed).
An item ticks only when done: its MRs merged, no open fix-round MR naming it, not held (crafty adapters/task-items.ps1: deferred, held,
an area not delivered); else unticked with ' · <reason>'; checklists are pruned of stale kit lines and repeats.
Every subtask closed: the rollup closes the parent, one comment links the subtasks; a reopened parent rolls up again.
No read while nothing local changed and track.rollupMinutes (30) has not passed: an unchanged run makes 0 calls.
Sections: L27 triage · L76 render · L148 rollup · L261 items · L315 mrlinks · L341 markers · L356 close
Exit codes: 0 ok · 1 no item table in -From · 2 usage.
#>
#Requires -Version 7

# ---- triage: the brief's item table (columns ID, Area or Owner area; Sev, Decision, Decision id, Ports, Title or the last column) + agents
function ConvertFrom-KitMdTables([string]$Text) {
  $tables = [Collections.Generic.List[object]]::new(); $cur = $null
  foreach ($ln in ("$Text" -split "`r?`n")) {
    $t = $ln.Trim(); if ($t -notmatch '^\|.*\|$') { $cur = $null; continue }
    $cells = @($t.Substring(1, $t.Length - 2) -split '(?<!\\)\|' | ForEach-Object { ($_ -replace '\\\|', '|').Trim() })
    if (-not $cur) { $cur = @{ head = @($cells | ForEach-Object { ($_ -replace '\*', '').Trim().ToLower() }); rows = [Collections.Generic.List[object]]::new() }; $tables.Add($cur); continue }
    if ($t -match '^\|[\s:|-]+\|$') { continue }
    $r = @{}; for ($c = 0; $c -lt $cur.head.Count; $c++) { $r[$cur.head[$c]] = if ($c -lt $cells.Count) { $cells[$c] } else { '' } }; $cur.rows.Add($r)
  }
  $tables
}
# -From 'a;b': each source's rows and agents, joined (a parent whose subtasks come from two briefs)
function Read-KitTriage([string]$From) {
  $parts = @("$From" -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
  if ($parts.Count -eq 1) { $From = $parts[0] }
  if ($parts.Count -gt 1) { $all = @($parts | ForEach-Object { Read-KitTriage $_ }); return [pscustomobject]@{ source = (@($all.source | Where-Object { $_ }) -join ' + '); rows = @($all | ForEach-Object { @($_.rows) }); agents = @($all | ForEach-Object { @($_.agents) }) } }
  $dir = if (Test-Path -LiteralPath $From -PathType Container) { $From } else { Split-Path $From }
  $mds = if (Test-Path -LiteralPath $From -PathType Leaf) { @(Get-Item -LiteralPath $From) } else { @(Get-ChildItem -LiteralPath $dir -Filter '*.md' -File | Sort-Object Name) }
  $col = { param($h, [string]$rx) @($h | Where-Object { $_ -match $rx })[0] }
  $rows = @(); $source = ''
  foreach ($f in $mds) {
    foreach ($tb in @(ConvertFrom-KitMdTables (Get-Content -LiteralPath $f.FullName -Raw))) {
      $cid = & $col $tb.head '^id$'; $car = & $col $tb.head '^((owner\s+)?area|agent)$'; if (-not $cid -or -not $car) { continue }
      $csev = & $col $tb.head '^sev'; $cdec = & $col $tb.head '^decision$'; $cdid = & $col $tb.head '^decision.?id$'; $cpo = & $col $tb.head '^ports\b'
      $cti = & $col $tb.head '^(title|summary|name)$'; if (-not $cti) { $cti = & $col $tb.head 'reason|fix|why' }; if (-not $cti) { $cti = $tb.head[-1] }
      $rows = @(foreach ($r in $tb.rows) { if ($r[$cid]) { [pscustomobject]@{ id = $r[$cid]; sev = "$(if ($csev) { $r[$csev] })"; decision = "$(if ($cdec -and $r[$cdec]) { $r[$cdec] } else { 'fix' })"; area = $r[$car]; decisionId = "$(if ($cdid) { $r[$cdid] })"; title = "$($r[$cti])$(if ($cpo -and $r[$cpo]) { " (ports $($r[$cpo]))" })" } } })
      $source = $f.Name; break
    }
    if ($rows.Count) { break }
  }
  # agents of every .json (launch args, a rollup map { id, task }): one per id, the one naming a task wins
  $byId = [ordered]@{}; foreach ($a in @(Get-ChildItem -LiteralPath $dir -Filter '*.json' -File -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object { try { @((Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json).agents) } catch { } } | Where-Object { $_.id })) { if (-not $byId.Contains("$($a.id)") -or ($a.task -and -not $byId["$($a.id)"].task)) { $byId["$($a.id)"] = $a } }
  $names = @{}; foreach ($rp in @(Get-KitValue 'repos' @())) { foreach ($n in @($rp.name) + @($rp.aliases)) { if ($n) { $names["$n"] = "$($rp.name)" } } }
  $all = @($byId.Values)
  $agents = @(for ($i = 0; $i -lt $all.Count; $i++) {
      $a = $all[$i]; $txt = "$($a.area) $($a.note)"
      $tid = if ($a.task) { "$($a.task)" } elseif ($txt -match '(?i)\btask\s+(?<t>(?=[\w-]*\d)[\w-]+)') { $Matches.t } else { '' }
      $repo = if ($a.repo) { "$($a.repo)" } else { @($names.Keys | Sort-Object Length -Descending | Where-Object { $txt -match "(?<![\w-])$([regex]::Escape($_))(?![\w-])" } | ForEach-Object { $names[$_] })[0] }
      [pscustomobject]@{ area = "$($a.id)"; task = $tid; repo = "$repo"; order = $i }
    })
  [pscustomobject]@{ source = $source; rows = $rows; agents = $agents }
}
# state JSON comes back as hashtables
function ConvertTo-KitTriage($T) {
  if (-not $T) { return $null }
  [pscustomobject]@{ source = "$($T.source)"; rows = @($T.rows | Where-Object { $_ } | ForEach-Object { [pscustomobject]$_ }); agents = @($T.agents | Where-Object { $_ } | ForEach-Object { [pscustomobject]$_ }) }
}

# ---- render: the data of formats/delivery.json and triage.json (kitbag.py doc), the marker splice
$script:KitSevOrder = @('critical', 'high', 'medium', 'low')
function Get-KitSevRank([string]$Sev) { $i = [array]::IndexOf($script:KitSevOrder, "$Sev".Trim().ToLower()); if ($i -lt 0) { 9 } else { $i } }
function Get-KitItemKind([string]$Decision) { if ($Decision -match '(?i)^dup') { 'duplicate' } elseif ($Decision -match '(?i)defer') { 'defer' } elseif ($Decision -match '(?i)already') { 'already fixed' } else { 'fix' } }
# state and JSON reads turn ISO strings into [datetime]; both -> [datetimeoffset] (UTC kept), else $null
function ConvertTo-KitWhen($Value) { if ($Value -is [datetime]) { [datetimeoffset]$Value } elseif ($Value -is [datetimeoffset]) { $Value } elseif ("$Value") { try { [datetimeoffset]::Parse("$Value", [Globalization.CultureInfo]::InvariantCulture) } catch { $null } } }
# the ids an MR names: in its title, description or branch, or as a whole branch segment (f/CU-1-jr names area JR)
function Get-KitMrNamedIds([string[]]$Ids, $Mv) {
  $txt = "$($Mv.title) $($Mv.description) $($Mv.source_branch)"; $seg = @("$($Mv.source_branch)" -split '[/_-]' | Where-Object { $_ })
  @($Ids | Where-Object { $_ } | Select-Object -Unique | Where-Object { $txt -match "(?<![\w-])$([regex]::Escape($_))(?![\w-])" -or $seg -contains $_ })
}
# a task's tracked MR refs, one per MR (bossy.ps1 NormRef: old state may hold <group>/<repo>!<iid> next to <repo>!<iid>)
function Get-KitTrackRefs($Mrs) { $nr = Get-Command NormRef -ErrorAction Ignore; @(@($Mrs) | Where-Object { $_ } | ForEach-Object { if ($nr) { NormRef $_ } else { "$_" } } | Select-Object -Unique) }
function Get-KitRollupHash([string]$Text) { (Get-KitHash $Text SHA1) }
# checklist item text, ConvertTo-KitOneLine: lib.ps1 Format-KitItemText (task spec)
# an Items piece's text naming triage ids -> their titles (plain words), else the text itself
function Get-KitItemDesc([string]$Desc, $Rows) {
  $hit = @(@($Rows) | Where-Object { $_.id -and $Desc -match "(?<![\w-])$([regex]::Escape($_.id))(?![\w-])" })
  if ($hit.Count) { @($hit | ForEach-Object { $_.title }) -join '; ' } else { $Desc }
}
# one subtask's items, severity first: fix items tick when merged; deferred / duplicate ones stay unticked with their reason.
# rows: its area's, plus those its description's Items list names (one area across subtasks, several areas on one subtask)
# URLs: the MRs naming the id, else those naming an area whose Items words list it ($DescMap: area id -> words), else (fix) all once merged
# never another task's: '(ports X)' words name the item ported, and a row of an area another subtask owns ($Foreign) stays there
function Get-KitSubItems($Tri, [string]$Area, [string[]]$DoneIds, [bool]$AllDone, $Mrs, $DescMap = @{}, [switch]$All, [string[]]$Foreign = @()) {
  $said = "$(@($DescMap.Keys) + @($DescMap.Values | ForEach-Object { "$_" -replace '\(ports\b(?:[^()]|\([^()]*(?:\)|$))*(?:\)|$)' }) -join ' ')"
  @($Tri.rows | Where-Object { $All -or ($Area -and $_.area -eq $Area) -or ($said -and $Foreign -notcontains $_.area -and $said -match "(?<![\w.-])$([regex]::Escape($_.id))(?![\w-]|\.\w)") } | Sort-Object -Stable { Get-KitSevRank $_.sev } | ForEach-Object {
      $k = Get-KitItemKind $_.decision; $t = ConvertTo-KitOneLine $_.title; $rid = $_.id
      $d = "$(if ($_.sev) { "$($_.sev) · " })$(if ($k -eq 'fix') { $t } elseif ($k -eq 'defer') { "deferred: $t" } else { "$(ConvertTo-KitOneLine $_.decision): $t" })"
      $own = @($Mrs | Where-Object { @($_.ids) -contains $rid })
      if (-not $own.Count) { $ar = @($DescMap.Keys | Where-Object { "$($DescMap[$_])" -match "(?<![\w-])$([regex]::Escape($rid))(?![\w-])" }); $own = @($Mrs | Where-Object { $mi = @($_.ids); @($ar | Where-Object { $mi -contains $_ }).Count }) }
      if (-not $own.Count -and $AllDone -and $k -eq 'fix') { $own = @($Mrs) }
      $text = Format-KitItemText $rid $d @($own | ForEach-Object url)
      [pscustomobject]@{ id = $rid; sev = "$($_.sev)"; area = "$($_.area)"; text = $text; fix = ($k -eq 'fix'); done = ($k -eq 'fix' -and ($AllDone -or $DoneIds -contains $rid)) } })
}
# counts of severity x decision, then the items not in this wave (per-subtask ids live in the delivery tables)
function ConvertTo-KitTriageData($Tri) {   # formats/triage.json
  $rows = @($Tri.rows); $kinds = @('fix', 'defer', 'duplicate', 'already fixed')
  $cnt = { param($s, $k) @($rows | Where-Object { ($null -eq $s -or $_.sev -eq $s) -and ($null -eq $k -or (Get-KitItemKind $_.decision) -eq $k) }).Count }
  $row = { param($s, $lab, $all) @{ sev = "$lab"; fix = & $cnt $s 'fix'; defer = & $cnt $s 'defer'; duplicate = & $cnt $s 'duplicate'; already = & $cnt $s 'already fixed'; all = "$all" } }
  @{ total = $rows.Count; summary = @($kinds | Where-Object { & $cnt $null $_ } | ForEach-Object { "$(& $cnt $null $_) $_" })
    counts = @(@($rows | ForEach-Object sev | Select-Object -Unique | Sort-Object { Get-KitSevRank $_ } | ForEach-Object { & $row $_ $_ (& $cnt $_ $null) }) + @(& $row $null '**Total**' "**$($rows.Count)**"))
    out = @($rows | Where-Object { (Get-KitItemKind $_.decision) -in 'defer', 'duplicate' } | ForEach-Object { @{ id = ConvertTo-KitOneLine $_.id; sev = ConvertTo-KitOneLine $_.sev
      verdict = $(if ((Get-KitItemKind $_.decision) -eq 'defer') { 'deferred' } else { ConvertTo-KitOneLine $_.decision }); reason = "$(ConvertTo-KitOneLine $_.title)$(if ($_.decisionId) { " (decision $($_.decisionId))" })" } }) }
}
# a repo's table heading: its shortest alias (API, UI ... in capitals) + the name, e.g. "API (backend)"
$script:KitAcronyms = @('api', 'ui', 'db', 'cli', 'sdk', 'ios', 'cs', 'ai', 'ml', 'etl')
function Get-KitRepoLabel([string]$Repo) {
  $al = @(@(@(Get-KitValue 'repos' @()) | Where-Object { "$($_.name)" -eq $Repo } | ForEach-Object { @($_.aliases) }) | Where-Object { $_ } | Sort-Object -Stable Length)[0]
  if (-not $al) { return $(if ($Repo -eq 'other') { 'Other' } else { $Repo }) }
  "$(if ($script:KitAcronyms -contains "$al".ToLower()) { "$al".ToUpper() } else { "$al".Substring(0, 1).ToUpper() + "$al".Substring(1) }) ($Repo)"
}
# fix items per severity: 11C/1H (C H M L initials, another severity in full, zero counts left out)
function Format-KitSevCounts($Items) { @(@($Items) | Group-Object sev | Sort-Object { Get-KitSevRank $_.Name } | ForEach-Object { $sn = "$($_.Name)".Trim(); "$($_.Count)$(if ((Get-KitSevRank $sn) -lt 9) { $sn.Substring(0, 1).ToUpper() } elseif ($sn) { " $(ConvertTo-KitOneLine $sn)" } else { ' ?' })" }) -join '/' }
# $Rows: one per subtask (Update-KitParentRollup): the summary line, then one table per repo, merge order inside
function ConvertTo-KitDeliveryData($Rows, [string]$Note, [switch]$Own) {   # formats/delivery.json; -Own: a task with no subtasks, its own row (owner 2026-11-30)
  $unit = if ($Own) { 'task' } else { 'subtask' }
  $n = $Rows.Count; $m = @($Rows | Where-Object merged).Count; $t = @($Rows | Where-Object inTest).Count; $c = @($Rows | Where-Object closed).Count
  $notMerged = $n - $m; $undeployed = @($Rows | Where-Object { $_.merged -and -not @($_.envs).Count }).Count; $toTest = @($Rows | Where-Object { @($_.envs).Count -and -not $_.inTest -and -not $_.closed }).Count
  @{ merged = $m; total = $n; inTest = $t; closed = $c; note = $Note; unit = (Get-Culture).TextInfo.ToTitleCase($unit)
    envs = @($Rows | ForEach-Object { @($_.envs) } | Group-Object | ForEach-Object { "$($_.Name) ($($_.Count))" })
    next = $(if ($notMerged) { "merge: $notMerged $unit(s) not merged" } elseif ($undeployed) { "$undeployed merged, not deployed" } elseif ($toTest) { "move to in test: $toTest" } elseif ($t) { "QA: $t in test" } else { 'done' })
    groups = @(foreach ($g in @($Rows | Group-Object repo | Sort-Object { @($_.Group | ForEach-Object order | Measure-Object -Minimum).Minimum })) {
      $gr = @($g.Group | Sort-Object -Stable @{ Expression = { -not $_.merged } }, @{ Expression = { if ($_.merged) { @($_.mrs | ForEach-Object { ConvertTo-KitWhen $_.mergedAt } | Sort-Object)[-1] } else { [datetimeoffset]::MinValue } } }, order)
      @{ label = Get-KitRepoLabel $g.Name; rows = @(foreach ($r in $gr) {
        $mr = @($r.mrs | ForEach-Object { "$(if ($_.url) { "[!$($_.iid)]($($_.url))" } else { "!$($_.iid)" })$(if ($_.repo -ne $g.Name) { " $($_.repo)" }) $($_.state)$(if (@($_.envs).Count) { ' · ' + (@($_.envs) -join ', ') })" }) -join '<br>'
        $fx = @($r.items | Where-Object fix); $sv = Format-KitSevCounts $fx
        @{ name = "[$(ConvertTo-KitOneLine "$(if ($r.area) { "$($r.area) · " })$($r.name)")]($($r.url))"; status = ConvertTo-KitOneLine $r.status; mrs = $(if ($mr) { $mr } else { '—' })
          items = $(if ($fx.Count) { "$(@($fx | Where-Object done).Count)/$($fx.Count)" } else { '—' }); sev = $(if ($sv) { $sv } else { '—' }); ids = $(if ($fx.Count) { ConvertTo-KitOneLine (@($fx.id) -join ', ') } else { '—' }) } }) } }) }
}
function Format-KitDelivery($Rows, [string]$Note, [switch]$Own) { Format-KitDoc delivery (ConvertTo-KitDeliveryData $Rows $Note -Own:$Own) }

# ---- rollup: read (throttled), build, write on a diff
function Get-KitDeployIndex {
  $ix = @{}; $f = Get-KitPath deploy-log
  foreach ($ln in @(Get-Content -LiteralPath $f -ErrorAction SilentlyContinue)) {
    $d = try { $ln | ConvertFrom-Json } catch { $null }; if ($d.event -ne 'record' -or -not $d.target) { continue }
    foreach ($ref in @($d.mrs)) { if (-not $ix.ContainsKey("$ref")) { $ix["$ref"] = @() }; $ix["$ref"] += [pscustomobject]@{ env = "$($d.target)"; at = (ConvertTo-KitWhen $d.at) } }
  }
  $ix
}
# what the local state says about a parent's subtasks: equal + fresh -> no read
function Get-KitRollupLocalSig($Ro, [string[]]$Subs, $Tracking) {
  $lf = Get-Item -LiteralPath (Get-KitPath deploy-log) -ErrorAction SilentlyContinue
  $pa = Get-Command Get-KitPlannedAreas -ErrorAction Ignore   # holds and undelivered areas untick items (crafty adapters/task-items.ps1)
  Get-KitRollupHash ((@($Subs | Sort-Object | ForEach-Object { $tr = $Tracking[$_]; "$_=$(@($tr.mrs) -join ',')/$($tr.done)/$($tr.holdPromotion)/$(if ($pa -and $tr) { @(Get-KitPlannedAreas $_ $tr.planReleased) -join ',' })" }) + "$($lf.Length)" + ($Ro.triage | ConvertTo-Json -Depth 6 -Compress)) -join '|')
}
function Set-KitItemsChecklist([string]$Task, $Items) { Set-KitTaskChecklist $Task (Get-KitItemsLabel) $Items -Prune }   # crafty adapters/task-items.ps1
function Update-KitParentRollup([string]$Parent, [switch]$Force) {
  $ix = Read-KitState (Get-KitTaskFile $Parent); $ro = if ($ix.rollup -is [Collections.IDictionary]) { $ix.rollup } else { @{} }
  $trk = (Read-KitTracking).tasks; $known = @($ro.subtasks | Where-Object { $_ })
  $sig0 = Get-KitRollupLocalSig $ro $(if ($known.Count) { $known } else { @($Parent) }) $trk; $mins = [double](Get-KitParam 'track.rollupMinutes')
  $fresh = $ro.readAt -and ((Get-Date) - [datetime]$ro.readAt).TotalMinutes -lt $mins
  if (-not $Force -and $fresh -and $ro.localSig -eq $sig0) { return }   # open or closed: the tracker read once per rollupMinutes
  $stamp = { Update-KitTaskIndex $Parent { param($x) if ($x.rollup -isnot [Collections.IDictionary]) { $x.rollup = @{} }; $x.rollup.readAt = (Get-KitStamp); $x.rollup.localSig = $sig0 } }   # a failed or empty read waits too
  Clear-TrackerMemo $Parent; $pt = Get-TrackerTask $Parent; if (-not $pt.name) { & $stamp; return "ROLLUP ${Parent}: tracker read failed, nothing written" }
  if (Sync-TrackerParent -ParentId $Parent -Reopen:([bool]$ro.closedByRollup)) { Clear-TrackerMemo $Parent; $pt = Get-TrackerTask $Parent }   # status follows the open subtasks (both ways; reopens only a parent the rollup closed)
  if ($ro.parentClosed -and (Test-TrackerStatus $pt.status 'closed')) { if (-not $Force) {   # still closed: final, but a subtask closed after it still ticks its Items line
      & $stamp; $co = @{}; foreach ($a in @((ConvertTo-KitTriage $ro.triage).agents)) { if ($a.task) { $co["$($a.task)"] = "$($a.area)" } }
      $pio = try { Update-KitParentItems $Parent $pt $co } catch { "parent items FAILED: $("$_".Split("`n")[0])" }; if ($pio) { return "ROLLUP ${Parent}: $pio" }; return } }
  elseif ($ro.parentClosed) {   # -Force too: a person reopened it, never re-closed until a subtask reopens
    Update-KitTaskIndex $Parent { param($x) $x.rollup.parentClosed = $false; $x.rollup.closeHold = 'reopened' }; $ro.parentClosed = $false; $ro.closeHold = 'reopened' }   # reopened: its delivery table updates again
  $tri = ConvertTo-KitTriage $ro.triage; $areaOf = @{}; foreach ($a in @($tri.agents)) { if ($a.task) { $areaOf[$a.task] = $a } }
  $subs = @($pt.subtasks | Where-Object { $_.id }); $leaf = -not $subs.Count   # no subtasks + an item table: its own Items checklist only
  if ($leaf -and -not @($tri.rows | Where-Object { $_ }).Count -and -not @($trk[$Parent].mrs | Where-Object { $_ }).Count) { & $stamp; return "ROLLUP ${Parent}: no subtasks and no stored item table (-From): nothing to write" }
  if ($leaf) { $subs = @([pscustomobject]@{ id = $Parent; name = $pt.name; url = $pt.url; status = $pt.status }) }
  $mc = @{}; if ($ro.mrs -is [Collections.IDictionary]) { foreach ($k in $ro.mrs.Keys) { $mc[$k] = $ro.mrs[$k] } }
  $dep = Get-KitDeployIndex; $allIds = @($tri.rows | ForEach-Object id); $did = [Collections.Generic.List[string]]::new()
  $rows = foreach ($sb in $subs) {
    $ag = $areaOf[$sb.id]; $sx = Read-KitState (Get-KitTaskFile $sb.id); $refs = @(Get-KitTrackRefs $trk[$sb.id].mrs)
    if (-not $refs.Count -and $ag.repo -and (Get-Command Find-TaskMrs -ErrorAction SilentlyContinue)) { $refs = @(Find-TaskMrs $sb.id @($ag.repo)) }
    $mrs = @(foreach ($ref in $refs) {
        if ("$ref" -notmatch '^(?<r>[^!]+)!(?<i>\d+)$') { continue }; $repo = $Matches.r; $iid = $Matches.i; $c = $mc["$ref"]; $mv = $null
        if (-not $c -or $c.state -notin 'merged', 'closed') {   # merged / closed are final: never fetched again
          $pp = ProjPath $repo; $mv = if ($pp) { try { Invoke-HostVerb 'mr.get' @{ repo = $pp; n = $iid } } catch { } }
          if (-not $mv.state -and $c) { $mv = $null }   # a failed read keeps what is known
        }
        if ($mv.state -or -not $c) {
          $st = switch ("$($mv.state)") { 'merged' { 'merged' } 'opened' { 'open' } 'closed' { 'closed' } default { if ($c) { $c.state } else { 'unknown' } } }
          $c = @{ state = $st; url = "$(if ($pp) { try { Invoke-HostVerb 'mr.url' @{ repo = $pp; n = $iid } } catch { } })"; mergedAt = "$(if ($mvAt = ConvertTo-KitWhen $mv.merged_at) { Get-KitStamp stored $mvAt })"; ids = @(Get-KitMrNamedIds (@($allIds) + @($sx.itemIds)) $mv) }
          $mc["$ref"] = $c
        }
        if ($c.state -eq 'closed') { continue }
        [pscustomobject]@{ ref = "$ref"; repo = $repo; iid = $iid; url = $c.url; state = $c.state; mergedAt = $c.mergedAt; ids = @($c.ids); envs = @($dep["$ref"] | ForEach-Object env | Select-Object -Unique); deployedAt = @($dep["$ref"] | ForEach-Object at) }
      })
    $mrs = @(@($mrs | Where-Object state -eq 'merged' | Sort-Object { ConvertTo-KitWhen $_.mergedAt }) + @($mrs | Where-Object state -ne 'merged' | Sort-Object { [int]$_.iid }))
    $merged = $mrs.Count -gt 0 -and -not @($mrs | Where-Object state -ne 'merged').Count
    $envs = if ($merged) { @(@($mrs[0].envs) | Where-Object { $en = $_; -not @($mrs | Where-Object { @($_.envs) -notcontains $en }).Count }) } else { @() }
    if (-not $sx) { $sx = @{} }
    if (@($tri.rows | Where-Object { $_ }).Count -and ($Force -or -not $sx.Contains('itemDesc')) -and ($stk = if ($leaf) { $pt } else { try { Get-TrackerTask $sb.id } catch { $null } }).name) {   # its own Items words: read once (-Force: again)
      $di0 = @(Get-KitDescItems $stk.description); $sx.itemDesc = @{}; foreach ($e in $di0) { $sx.itemDesc[$e.id] = $e.text }; if ($di0.Count) { $sx.itemIds = @($di0.id) }
      $dsc = $sx.itemDesc; $dids = @($sx.itemIds); Update-KitTaskIndex $sb.id { param($x) $x.itemDesc = $dsc; $x.itemIds = $dids } }
    $dmap = if ($sx.itemDesc -is [Collections.IDictionary]) { $sx.itemDesc } else { @{} }; $mids = @($mrs | Where-Object state -eq 'merged' | ForEach-Object { @($_.ids) })
    $fa = @($tri.agents | Where-Object { $_.task -and "$($_.task)" -ne $sb.id } | ForEach-Object { "$($_.area)" })
    $items = @(Get-KitSubItems $tri "$($ag.area)" $mids $merged $mrs $dmap -Foreign $fa); if ($leaf -and -not $items.Count) { $items = @(Get-KitSubItems $tri '' $mids $merged $mrs $dmap -All) }
    if ($items.Count) {   # the task's own Items ids (areas) share the checklist: one ticks once every MR naming it merged, all once all merged
      $tid = @($items.id); $items += @(@($sx.itemIds) | Where-Object { $_ -and $tid -notcontains $_ } | ForEach-Object { $di = $_; $nm = @($mrs | Where-Object { @($_.ids) -contains $di })
          [pscustomobject]@{ id = $di; sev = ''; text = (Format-KitItemText $di (Get-KitItemDesc "$($sx.itemDesc[$di])" $tri.rows) $(if ($nm.Count) { @($nm.url) } elseif ($merged) { @($mrs.url) })); fix = $false; done = ($merged -or ($nm.Count -and -not @($nm | Where-Object state -ne 'merged').Count)) } })
      $items = @($items | Where-Object { @($sx.itemsDropped) -notcontains $_.id })   # track forget-item: removed on the tracker, stays removed
      $hd = Get-KitItemHolds $sb.id @($items | ForEach-Object { [pscustomobject]@{ id = $_.id; area = $_.area; desc = $_.text } }) $trk
      foreach ($it in $items) { $nm = @($mrs | Where-Object { @($_.ids) -contains $it.id }); if (@($nm | Where-Object state -ne 'merged').Count) {   # a fix-round MR re-opens it until merged
          $it.done = $false; if (@($nm | Where-Object state -eq 'merged').Count -and -not $hd.Contains($it.id)) { $hd[$it.id] = "fix round $($nm.Count)" } } }
      $items = @(Set-KitItemHolds $items $hd); $hn = Get-KitHeldNote $hd
      $isig = Get-KitRollupHash (@($script:KitItemsSigV) + @($items | ForEach-Object { "$($_.text)|$($_.done)" }) -join "`n")
      if ($isig -ne "$($sx.itemsSig)") { try { $null = Set-KitItemsChecklist $sb.id $items; Update-KitTaskIndex $sb.id { param($x) $x.itemsSig = $isig; $x.itemsFrom = 'triage'; $x.heldNote = $hn }; $did.Add("items $($sb.id)") } catch { $did.Add("items $($sb.id) FAILED: $("$_".Split("`n")[0])") } }
    }
    [pscustomobject]@{ id = $sb.id; name = $sb.name; url = $sb.url; status = $sb.status; area = "$($ag.area)"; order = $(if ($ag) { [int]$ag.order } else { 999 })
      repo = $(if ($ag.repo) { $ag.repo } elseif ($mrs.Count) { $mrs[0].repo } else { 'other' }); mrs = $mrs; merged = $merged; envs = $envs; items = $items
      inTest = (Test-TrackerStatus $sb.status 'inTest'); closed = (Test-TrackerStatus $sb.status 'closed') }
  }
  $rows = @($rows)
  $pc = if ($leaf) { @{} } else { Update-KitParentClose $Parent $pt $rows $ro }; if ($pc.did) { $did.Add($pc.did) }
  $due = [ordered]@{}; $new = @(); $dk = @(); $ms = @($ro.milestones | Where-Object { $_ })
  if (-not $leaf) {   # the milestones due: rendered in the same engine call as the sections, posted after the description write
    $ms = @($ro.milestones | Where-Object { $_ }); $kit = @($rows | Where-Object { $_.area -or $trk.ContainsKey($_.id) }); $n = $kit.Count   # only subtasks the kit tracks or triaged
    $due = [ordered]@{}
    if ($n -and -not @($kit | Where-Object { -not $_.merged }).Count) { $due['merged'] = @{ event = 'merged'; n = $n } }   # formats/milestone.json
    foreach ($en in @($kit | ForEach-Object { @($_.envs) } | Select-Object -Unique)) { if (-not @($kit | Where-Object { @($_.envs) -notcontains $en }).Count) { $due["deployed:$en"] = @{ event = 'deployed'; n = $n; env = "$en" } } }
    if ($n -and -not @($kit | Where-Object { -not $_.closed }).Count) { $due['closed'] = @{ event = 'closed'; n = $n } }
    if ($pc.comment) { $due.Remove('closed'); if ($ms -notcontains 'parent-closed') { $due['parent-closed'] = $pc.comment } }   # one comment for the close
    $new = @($due.Keys | Where-Object { $ms -notcontains $_ }); $dk = @($new | Where-Object { $due[$_] -is [hashtable] })
  }
  $jobs = @(@{ kind = 'delivery'; data = (ConvertTo-KitDeliveryData $rows $pc.note -Own:$leaf) }) + @(if ($tri -and $tri.rows.Count -and -not $leaf) { @{ kind = 'triage'; data = (ConvertTo-KitTriageData $tri) } }) + @($dk | ForEach-Object { @{ kind = 'milestone'; data = $due[$_] } })
  $tx = Format-KitDoc -Many $jobs; $want = [ordered]@{}; $m0 = $jobs.Count - $dk.Count   # one engine call: delivery (+ triage, milestones)
  for ($i = 0; $i -lt $jobs.Count; $i++) { if ($i -ge $m0) { $due[$dk[$i - $m0]] = $tx[$i] } else { $want[$jobs[$i].kind] = $tx[$i] } }
  $sec = @{}; if ($ro.sections -is [Collections.IDictionary]) { foreach ($k in $ro.sections.Keys) { $sec[$k] = $ro.sections[$k] } }
  if ($leaf -and @($did -like 'items *').Count) { Clear-TrackerMemo $Parent; $pt = Get-TrackerTask $Parent }   # its own Items checklist was just written into it
  $desc = "$($pt.description)"; $nd = $desc -replace "`r`n", "`n"; $changed = @()
  foreach ($k in $want.Keys) { $h = Get-KitRollupHash $want[$k]; if ($sec[$k] -ne $h -or $nd.IndexOf("<!-- kit:$k -->") -lt 0) { $nd = Set-KitDescSection $nd $k $want[$k] $(if ($k -eq 'triage') { 'delivery' }); $sec[$k] = $h; $changed += $k } }
  if ($changed.Count) { try { $null = Set-TrackerDescription $Parent $nd; $did.Add("description ($($changed -join ', '))") } catch { $did.Add("description FAILED: $("$_".Split("`n")[0])"); foreach ($k in $changed) { $sec.Remove($k) } } }
  if ($leaf) { Update-KitTaskIndex $Parent { param($x) if ($x.rollup -isnot [Collections.IDictionary]) { $x.rollup = @{} }; $x.rollup.mrs = $mc; $x.rollup.sections = $sec; $x.rollup.readAt = (Get-KitStamp); $x.rollup.localSig = $sig0 }; return "ROLLUP ${Parent}: $(if ($did.Count) { $did -join ' · ' } else { 'no change' }) (no subtasks: its own MRs and Items)" }
  $codeOf = @{}; foreach ($k in $areaOf.Keys) { $codeOf[$k] = "$($areaOf[$k].area)" }   # the parent's Items, one per subtask (crafty adapters/task-items.ps1), after the description write
  $pio = try { Update-KitParentItems $Parent $pt $codeOf } catch { "parent items FAILED: $("$_".Split("`n")[0])" }; if ($pio) { $did.Add("$pio") }
  foreach ($k in $new) { try { $null = Add-TrackerComment $Parent $due[$k]; $ms += $k; $did.Add("milestone $k") } catch { $did.Add("milestone $k FAILED: $("$_".Split("`n")[0])") } }
  $subIds = @($subs.id)
  Update-KitTaskIndex $Parent { param($x)
    if ($x.rollup -isnot [Collections.IDictionary]) { $x.rollup = @{} }
    $x.rollup.subtasks = $subIds; $x.rollup.mrs = $mc; $x.rollup.sections = $sec; $x.rollup.milestones = @($ms); $x.rollup.readAt = (Get-KitStamp)
    foreach ($ok in 'closeAsk', 'closeActed') { $x.rollup.Remove($ok) }; $x.rollup.closedByRollup = [bool]$pc.byRollup
    $x.rollup.parentClosed = $pc.note -eq 'parent closed' -and (-not $pc.comment -or $ms -contains 'parent-closed') }   # a failed close comment: posted next run
  $sig1 = Get-KitRollupLocalSig (Read-KitState (Get-KitTaskFile $Parent)).rollup $subIds $trk
  Update-KitTaskIndex $Parent { param($x) $x.rollup.localSig = $sig1 }
  if ($did.Count) { "ROLLUP ${Parent}: $($did -join ' · ')" }
}

# ---- items: every built task's own "Items" checklist from its description's Items list (launch -Self / -Check write it, track run
# ticks it: an id a merged MR names, all once the task's MRs are all merged); a subtask with triage rows keeps the rollup's checklist
function Get-KitDescItemIds([string]$Text) { @(Get-KitDescItems $Text | ForEach-Object id) }
# the Items list as { id; text = its words after the id (JR (api-repo, refine): P4-JR-01 -> 'api-repo, refine: P4-JR-01') }
function Get-KitDescItems([string]$Text) {
  $ls = @("$Text" -split "`r?`n"); $o = @(); $idRx = '^(?<id>[A-Za-z]+-?\d[\w-]*)(?![\w-])'; $lbRx = (@(@(Get-KitItemsLabel -All) + 'Items', 'Bugs' | Select-Object -Unique) | ForEach-Object { [regex]::Escape($_) }) -join '|'   # + the defaults: older descriptions
  for ($i = 0; $i -lt $ls.Count; $i++) {
    if ($ls[$i] -notmatch "(?i)^\W{0,6}(?:$lbRx)\b[^:]*:\W*(?<l>.*)$") { continue }
    # items split on ' · ' and list bullets; a piece on ',' / ';' only when the first part is a bare id and each part starts with one ("A1, A2 (x)"), never inside an item's text
    $o = @(foreach ($seg in $Matches.l -split ' · ') { $cs = @($seg -split '[,;]' | ForEach-Object { ($_ -replace '[`*]', '').Trim() } | Where-Object { $_ }); if ($cs.Count -gt 1 -and $cs[0] -match "$idRx\s*(\([^)]*\))?$" -and -not @($cs | Where-Object { $_ -notmatch $idRx }).Count) { $cs } else { $seg } })
    for ($j = $i + 1; $j -lt $ls.Count -and $ls[$j] -match '^\s*[-*]\s+(\[.\]\s*)?(?<b>.+)$'; $j++) { $o += $Matches.b }; break
  }
  # a **Label:** piece is the next field; an item's id = its leading id token (TP-01), else its text before ( or :
  $seen = @{}
  @($o | Where-Object { $_ -notmatch '^\s*\*\*[^*]+:\*\*' } | ForEach-Object { $t = ($_ -replace '[`*]', '' -replace '\\(?=[_*])').Trim()
      $id = if ($t -match $idRx) { $Matches.id } else { (($t -split ' · ')[0] -replace '\s*[(:].*$', '').Trim() }
      $r = $t.Substring([Math]::Min($t.Length, $t.IndexOf($id) + $id.Length)) -replace '^[\s·:,–—-]+'; if ($r -match '^\((?<p>[^)]*)\)\s*:?\s*(?<q>.*)$') { $r = (@($Matches.p, $Matches.q) | Where-Object { $_ }) -join ': ' }
      if ($id -and -not $seen[$id]) { $seen[$id] = 1; [pscustomobject]@{ id = $id; text = $r.Trim() } } })
}
# no Items list: ONE item "MRs · <task name> · <MR URLs>" carries the links; -Force: a final checklist is written again (track add)
# a final (all ticked) list opens again: a hold, an MR never read, an open MR naming items (a fix round)
function Test-KitItemsReopen($X) {
  $c = if ($X.itemsMrs -is [Collections.IDictionary]) { $X.itemsMrs } else { @{} }; $o = if ($X.itemsOpenMrs -is [Collections.IDictionary]) { $X.itemsOpenMrs } else { @{} }
  [bool]($X.track.holdPromotion -or @(Get-KitTrackRefs $X.track.mrs | Where-Object { -not $c.Contains("$_") -and -not $o.Contains("$_") }).Count -or @($o.Values | Where-Object { @($_).Count }).Count) }
function Update-KitTaskItems([string]$Task, $T, [switch]$Force) {
  $x = Read-KitState (Get-KitTaskFile $Task); if ($x.itemsFrom -in 'triage', 'subtasks' -or ($x.itemsFinal -and -not $Force -and -not (Test-KitItemsReopen $x))) { return }
  $dsc = @{}; if ($T) { foreach ($e in @(Get-KitDescItems $T.description)) { $dsc[$e.id] = $e.text } } elseif ($x.itemDesc -is [Collections.IDictionary]) { foreach ($k in $x.itemDesc.Keys) { $dsc[$k] = $x.itemDesc[$k] } }
  $ids = @(@(if ($T) { Get-KitDescItemIds $T.description } else { $x.itemIds }) | Where-Object { $_ -and @($x.itemsDropped) -notcontains $_ }); $trk = (Read-KitTracking).tasks; $tr = $trk[$Task]
  if (-not $ids.Count -and @($x.itemsDropped | Where-Object { $_ }).Count) { return }   # every item forgotten: no MRs line either
  $one = -not $ids.Count -or "$ids" -eq 'MRs'; if ($one) { if (-not @($tr.mrs).Count) { return }; $ids = @('MRs'); if ($T.name) { $dsc.MRs = $T.name } }
  $mc = @{}; if ($x.itemsMrs -is [Collections.IDictionary]) { foreach ($k in $x.itemsMrs.Keys) { $mc[$k] = $x.itemsMrs[$k] } }; $named = @{}
  $om = @{}; if ($x.itemsOpenMrs -is [Collections.IDictionary]) { foreach ($k in $x.itemsOpenMrs.Keys) { $om[$k] = $x.itemsOpenMrs[$k] } }   # open MRs: the ids they name (fix rounds)
  $look = -not $x.itemsReadAt -or ((Get-Date) - [datetime]$x.itemsReadAt).TotalMinutes -ge [double](Get-KitParam 'track.rollupMinutes')
  foreach ($ref in @(Get-KitTrackRefs $tr.mrs)) {
    if (($look -or $Force -or -not $om.Contains("$ref")) -and -not $mc.Contains("$ref") -and "$ref" -match '^(?<r>[^!]+)!(?<i>\d+)$') {   # merged MRs only, each read once
      $pp = ProjPath $Matches.r; $mv = if ($pp) { try { Invoke-HostVerb 'mr.get' @{ repo = $pp; n = $Matches.i } } catch { } }
      if ("$($mv.state)" -eq 'merged') { $mc["$ref"] = @(Get-KitMrNamedIds $ids $mv); $om.Remove("$ref") } elseif ("$($mv.state)" -eq 'opened') { $om["$ref"] = @(Get-KitMrNamedIds $ids $mv) } elseif ($mv.state) { $om["$ref"] = @() }   # closed: names nothing, read again on the next look
    }
    $u = if ("$ref" -match '^(?<r>[^!]+)!(?<i>\d+)$' -and ($pp = ProjPath $Matches.r)) { try { Invoke-HostVerb 'mr.url' @{ repo = $pp; n = $Matches.i } } catch { } }
    foreach ($y in @(if ($one) { 'MRs' } else { $mc["$ref"] })) { if ($y) { $named[$y] = @($named[$y]) + @($u) | Where-Object { $_ } } }
  }
  $all = @(Get-KitTrackRefs $tr.mrs | ForEach-Object { if ("$_" -match '^(?<r>[^!]+)!(?<i>\d+)$' -and ($pp = ProjPath $Matches.r)) { try { Invoke-HostVerb 'mr.url' @{ repo = $pp; n = $Matches.i } } catch { } } })
  $allIn = $one -and @(Get-KitTrackRefs $tr.mrs).Count -and -not @(Get-KitTrackRefs $tr.mrs | Where-Object { -not $mc.Contains("$_") }).Count   # the one MRs item: resolved once every MR merged, even linked late (an Items list: by the ids its MRs name)
  $items = @($ids | ForEach-Object { [pscustomobject]@{ id = $_; desc = "$($dsc[$_])"; text = (Format-KitItemText $_ $dsc[$_] $(if ($named[$_]) { $named[$_] } elseif ($tr.done -or $allIn) { $all })); done = [bool]($tr.done -or $allIn -or (-not $one -and $named.Contains($_))) } })
  $hd = if ($one) { [ordered]@{} } else { Get-KitItemHolds $Task $items $trk }
  foreach ($it in $items) { $no = @($om.Keys | Where-Object { @($om[$_]) -contains $it.id }).Count; if ($no) { $it.done = $false; $nmg = @($mc.Keys | Where-Object { @($mc[$_]) -contains $it.id }).Count; if ($nmg -and -not $hd.Contains($it.id)) { $hd[$it.id] = "fix round $($nmg + $no)" } } }
  $items = @(Set-KitItemHolds $items $hd); $hn = Get-KitHeldNote $hd
  $sig = Get-KitRollupHash (@($script:KitItemsSigV) + @($items | ForEach-Object { "$($_.text)|$($_.done)" }) -join "`n")
  if ($look -or $Force) { Update-KitTaskIndex $Task { param($y) $y.itemsReadAt = (Get-KitStamp); $y.itemsMrs = $mc; $y.itemsOpenMrs = $om } }; if ($sig -eq "$($x.itemsSig)") { return }
  $null = Set-KitItemsChecklist $Task $items; $fin = -not @($items | Where-Object { -not $_.done }).Count
  Update-KitTaskIndex $Task { param($y) $y.itemsSig = $sig; $y.itemsFrom = 'desc'; $y.itemIds = $ids; $y.itemDesc = $dsc; $y.itemsMrs = $mc; $y.itemsFinal = $fin; $y.heldNote = $hn }
  "items ${Task}: $(@($items | Where-Object done).Count)/$($items.Count) done"
}

# ---- mrlinks: a task's tracked MRs on the task itself, any tracker (describe verb; checklist-less trackers keep the same section form)
function Format-KitTaskMrLine($Refs) {
  $w = [string]$(if ("$(Get-KitMember $script:KitVocab.mrWord $script:HostType)") { Get-KitMember $script:KitVocab.mrWord $script:HostType } else { 'MR' })   # vocab.json mrWord: PR off GitLab
  $ls = @(@($Refs) | Where-Object { $_ } | ForEach-Object { Format-KitMrLink "$_" } | Where-Object { $_ }); if ($ls.Count) { "**${w}s:** $($ls -join ' · ')" } }
function Update-KitTaskMrLinks([string]$Task, [switch]$DryRun) {
  $refs = @(Get-KitTrackRefs (Read-KitTracking).tasks[$Task].mrs); if (-not $refs.Count) { return '' }
  Clear-TrackerMemo $Task; $t = Get-TrackerTask $Task; if (-not $t.name) { return "MRLINKS ${Task}: tracker read failed, nothing written" }
  $d = "$($t.description)" -replace "`r`n", "`n"; $ln = Format-KitTaskMrLine $refs
  if ($d -match '<!-- kit:mrs -->' -and $d.Contains("`n$ln`n")) { return '' }   # already there (a tracker re-renders the rest, e.g. ClickUp escapes the marker: \<!--)
  $nd = Set-KitDescSection $d 'mrs' $ln; if ($nd -eq $d) { return '' }
  if ($DryRun) { return "MRLINKS ${Task}: would link $($refs -join ', ')" }
  try { $null = Set-TrackerDescription $Task $nd -Resolved; "MRLINKS ${Task}: $($refs -join ', ')" } catch { "MRLINKS ${Task}: FAILED $("$_".Split("`n")[0])" }
}
# the backfill: every task tracked (created, reopened or done) since -Since whose description lacks its MR line; -Apply writes
function Invoke-KitTaskMrLinks([string]$Task, [string]$Since = '7d', [switch]$Apply) {
  if ($Task) { return (Update-KitTaskMrLinks $Task) }   # one named task: written (track add, devtools.py merge / finish)
  if (-not $Since) { $Since = '7d' }; if ($Since -notmatch '^(?<n>\d+)(?<u>[hd])$') { 'usage: bossy.ps1 track links [-Task <id> | -Since <n>h|<n>d] [-Apply]'; exit 2 }
  $from = (Get-Date).AddHours([double]$Matches.n * $(if ($Matches.u -eq 'd') { -24 } else { -1 })); $n = 0
  $all = (Read-KitTracking).tasks
  foreach ($id in @($all.Keys | Where-Object { @($all[$_].mrs | Where-Object { $_ }).Count })) { $o = $all[$id]   # the key is the task id (an old record may lack .task)
    $at = @('created', 'reopenedAt', 'doneAt', 'mergedSeenAt' | ForEach-Object { try { [datetime]"$($o[$_])" } catch { } } | Where-Object { $_ } | Sort-Object -Descending)
    if (-not $at.Count -or $at[0] -lt $from) { continue }
    $r = Update-KitTaskMrLinks "$id" -DryRun:(-not $Apply); if ($r) { $r; $n++ }
  }
  "track links: $n task(s) $(if ($Apply) { 'linked' } else { 'to link (dry run; -Apply writes)' }) since $Since"
}
# ---- markers: old kit markers a tracker shows as text (\<!-- kit:x -->) -> its own form (lib.ps1 ConvertTo-KitTrackerMarkers); only marker lines change
function Update-KitTaskMarkers([string]$Task, [switch]$DryRun) {
  Clear-TrackerMemo $Task; $t = try { Get-TrackerTask $Task } catch { $null }; if (-not $t.name) { return "MARKERS ${Task}: tracker read failed, nothing written" }   # a deleted task (404) must not end the sweep
  $raw = if ($null -ne $t.descriptionRaw) { "$($t.descriptionRaw)" } else { "$($t.description)" }
  $old = @([regex]::Matches($raw, '<!-- /?kit:')).Count; if (-not $old -or -not (Test-KitCap 'tracker' $__trType 'linkMarkers')) { return '' }
  if ($DryRun) { return "MARKERS ${Task}: would rewrite $old marker(s)" }
  try { Clear-TrackerMemo $Task; $null = __TrA 'describe' @{ id = $Task; text = (ConvertTo-KitTrackerMarkers $raw) }; "MARKERS ${Task}: rewritten" } catch { "MARKERS ${Task}: FAILED $("$_".Split("`n")[0])" }   # the stored text, markers swapped: no kit-table re-render
}
# every task the kit tracks (-Task: one); -Apply writes, else a dry-run list
function Invoke-KitTaskMarkers([string]$Task, [switch]$Apply) {
  $ids = if ($Task) { @($Task) } else { @((Read-KitTracking).tasks.Keys | Sort-Object) }; $n = 0; $bad = 0
  foreach ($id in $ids) { $r = Update-KitTaskMarkers "$id" -DryRun:(-not $Apply); if ($r) { $r; if ($r -match 'FAILED|read failed') { $bad++ } else { $n++ } } }
  "track markers: $n task(s) $(if ($Apply) { 'rewritten' } else { 'to rewrite (dry run; -Apply writes)' }) of $($ids.Count)$(if ($bad) { ", $bad failed" })"
}

# ---- close: every subtask in the tracker's closed status -> the rollup closes the parent; one comment links the subtasks
# (owner 2026-11-27: "you can close it, it's fine, no need for my word"; a task without subtasks never gets here). A person reopened it: no re-close until a subtask reopens
function Update-KitParentClose([string]$Parent, $Pt, $Rows, $Ro) {
  $txt = { @{ event = 'parent-closed'; n = $Rows.Count; subtasks = @($Rows | ForEach-Object { $nm = ConvertTo-KitOneLine "$($_.name)"; if ($_.url) { "[$nm]($($_.url))" } else { "$nm ($($_.id))" } }) } }   # milestone data: rendered when posted
  if (Test-TrackerStatus "$($Pt.status)" 'closed') { return $(if ($Ro.closedByRollup) { @{ note = 'parent closed'; byRollup = $true; comment = (& $txt) } } else { @{ note = 'parent closed' } }) }   # its comment: once (milestone parent-closed)
  if (-not $Rows.Count -or @($Rows | Where-Object { -not $_.closed }).Count) { if ($Ro.closeHold) { Update-KitTaskIndex $Parent { param($y) $y.rollup.closeHold = '' } }; return @{ note = '' } }
  if ($Ro.closeHold) { return @{ note = 'parent reopened: closed again once a subtask reopens and closes' } }
  $sr = try { Set-TrackerStatus $Parent closed } catch { return @{ note = 'parent: close failed, retried next run'; did = "parent close FAILED: $("$_".Split("`n")[0])" } }
  if (@($sr) -like 'SKIPPED*') { return @{ note = 'parent: close skipped, retried next run'; did = "parent close $(@($sr) -like 'SKIPPED*' | Select-Object -First 1)" } }
  @{ note = 'parent closed'; did = 'parent closed'; byRollup = $true; comment = (& $txt) }
}

# ---- verb and hook
function Invoke-TaskRollup([Alias('Item')][string]$Task, [string]$From, [switch]$Quiet, [switch]$Status, [switch]$All, [switch]$Apply) {
  if ($Status) { return Invoke-KitStatusSweep $Task -All:$All -Apply:$Apply }
  if (-not $Task) { 'usage: bossy.ps1 track rollup -Task <parent> [-From <brief dir | item table .md>] | -Status (-Task <parent> | -All) [-Apply]'; exit 2 }
  if ($From) {
    $tri = Read-KitTriage $From; if (-not @($tri.rows).Count) { "track rollup: no item table with ID and Area columns in $From"; exit 1 }
    Update-KitTaskIndex $Task { param($x) if ($x.rollup -isnot [Collections.IDictionary]) { $x.rollup = @{} }; $x.rollup.triage = $tri }
    "track rollup: $(@($tri.rows).Count) item(s), $(@($tri.agents).Count) area(s) from $($tri.source) stored on $Task"
  }
  $o = Update-KitParentRollup $Task -Force; if ($o) { $o } elseif (-not $Quiet) { "ROLLUP ${Task}: no change" }
}
# parents follow their open subtasks (lib.ps1 Sync-TrackerParent); a dry run lists the changes, -Apply writes them; a closed parent with an open subtask reopens
function Invoke-KitStatusSweep([Alias('Item')][string]$Task, [switch]$All, [switch]$Apply) {
  if (-not $Task -and -not $All) { 'usage: bossy.ps1 track rollup -Status (-Task <parent> | -All) [-Apply]'; exit 2 }
  $parents = [ordered]@{}; if ($Task) { $parents[$Task] = 1 }
  if ($All) {
    foreach ($g in @(Get-ChildItem -LiteralPath (Get-KitPath tasks) -Filter '*.json' -File -ErrorAction SilentlyContinue)) { $x = Read-KitState $g.FullName; if ($x.task -and $x.rollup -is [Collections.IDictionary]) { $parents["$($x.task)"] = 1 }; if ($x.parent) { $parents["$($x.parent)"] = 1 } }
    foreach ($t in @((Read-KitTracking).tasks.Values | Where-Object { $_.task })) {
      $x = Read-KitState (Get-KitTaskFile $t.task); if ($x -and $x.Contains('parent')) { if ($x.parent) { $parents["$($x.parent)"] = 1 }; continue }
      $tk = try { Get-TrackerTask $t.task } catch { $null }; if (-not $tk.name) { continue }
      $p = "$($tk.parent)"; if ($Apply) { Update-KitTaskIndex $t.task { param($y) $y.parent = $p } }; if ($p) { $parents[$p] = 1 }
    }
  }
  $n = 0; foreach ($p in @($parents.Keys)) { $o = Sync-TrackerParent -ParentId $p -Reopen -DryRun:(-not $Apply); if ($o) { $n++; "$(if ($Apply) { 'SET' } else { 'WOULD SET' }) $o" } }
  "track rollup -Status: $($parents.Count) parent(s) read, $n $(if ($Apply) { 'changed' } else { 'to change (dry run: add -Apply)' })"
}
# items removed from a task's checklist on purpose: kept out of its Items (rollup and Items list), its spec and its stored Items words
# track remove -Task <id> with no -Mrs: the whole entry goes (a task deleted or closed in the tracker stayed "open" for good: 2 orphans,
# 2026-12-02); one that holds MRs only with -Force (their merge state is evidence); the task index (docs, comments) stays
function Invoke-KitTrackDrop([string]$Task, $Entry, [string]$Reason, [switch]$Force) {
  $use = "usage: bossy.ps1 track remove -Task <id> -Mrs '<repo>!<iid>[,...]' [-Reason '<why>'] | -Task <id> -Reason '<why>' [-Force] (the whole entry; -Force: it holds MRs)"
  if (-not $Task -or -not $Reason) { Stop-KitVerb $use }
  if (-not $Entry) { Stop-KitVerb "track: remove: $Task is not tracked" 1 }
  $has = @($Entry.mrs | Where-Object { $_ }); if ($has.Count -and -not $Force) { Stop-KitVerb "remove: $Task holds $($has -join ', '): -Mrs names the ones to take off, -Force drops the entry with them. $use" }
  Update-KitTracking { param($all) $null = $all.tasks.Remove($Task) }
  "removed $Task from tracking ($Reason)$(if ($has.Count) { ": with $($has -join ', ')" }); its task index stays; track add re-adds it"
}
function Invoke-KitForgetItems([string]$Task, [string[]]$Item) {
  $codes = @($Item | ForEach-Object { "$_" -split '[,\s]+' } | Where-Object { $_ } | Select-Object -Unique)
  if (-not $Task -or -not $codes.Count) { 'usage: bossy.ps1 track forget-item -Task <id> -Item <code>[,<code>...]'; exit 2 }
  Update-KitTaskIndex $Task { param($x)
    $x.itemsDropped = @(@($x.itemsDropped) + $codes | Where-Object { $_ } | Select-Object -Unique); $x.itemsSig = ''; $x.itemsFinal = $false
    if ($x.itemIds) { $x.itemIds = @($x.itemIds | Where-Object { $codes -notcontains $_ }) }
    if ($x.itemDesc -is [Collections.IDictionary]) { foreach ($c in $codes) { $x.itemDesc.Remove($c) } }
    if ($x.spec -is [Collections.IDictionary] -and $x.spec.items) { $x.spec.items = @($x.spec.items | Where-Object { $codes -notcontains "$($_.code)" }) } }
  "track forget-item ${Task}: $($codes -join ', ') dropped; the next rollup (track rollup -Task <parent>) writes its Items without them"
}
# parents: a stored triage, or the tracker parent of a not-done tracked task (looked up once per task, 10 per run)
function Invoke-KitTrackRollupHook([switch]$Quiet) {
  $parents = [ordered]@{}; $look = 0
  foreach ($g in @(Get-ChildItem -LiteralPath (Get-KitPath tasks) -Filter '*.json' -File -ErrorAction SilentlyContinue)) { $x = Read-KitState $g.FullName; if ($x.task -and $x.rollup -is [Collections.IDictionary]) { $parents["$($x.task)"] = 1 }
    if ($x.task -and $x.itemsFrom -eq 'desc' -and (-not $x.itemsFinal -or (Test-KitItemsReopen $x))) { $o = try { Update-KitTaskItems "$($x.task)" } catch { "ITEMS $($x.task) failed: $("$_".Split("`n")[0])" }; if ($o -and -not $Quiet) { $o } } }
  foreach ($t in @((Read-KitTracking).tasks.Values | Where-Object { $_.task -and -not $_.done })) {
    $x = Read-KitState (Get-KitTaskFile $t.task)
    if ($x -and $x.Contains('parent')) { if ($x.parent) { $parents["$($x.parent)"] = 1 }; continue }
    if ($look++ -ge 10) { continue }
    $tk = try { Get-TrackerTask $t.task } catch { $null }; if (-not $tk.name) { continue }
    $p = "$($tk.parent)"; Update-KitTaskIndex $t.task { param($y) $y.parent = $p }; if ($p) { $parents[$p] = 1 }
  }
  foreach ($p in @($parents.Keys)) { $o = try { Update-KitParentRollup $p } catch { "ROLLUP $p failed: $("$_".Split("`n")[0])" }; if ($o -and -not $Quiet) { $o } }
}
