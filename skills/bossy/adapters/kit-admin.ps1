<#
kit-admin.ps1: kitty's tools in bossy.ps1, dot-sourced by bossy.ps1 (adapters/):
  prepush · precommit                       the kit's git hooks (.githooks)
  land take -Agent -Session -Dir <kit wt> | release -Agent [-Session] | status   the kit landing queue: HELD, or QUEUED #n (exit 3)
  learn -Stats | -History [-Grep] [-Last]   signals since the last retro, retired lessons
  learn -Skill <s> -When <w> -Do <d> -Why <y> (or -Lesson "<when> -> <do> (<why>)") [-Project <p>] | -Bump <words> [-Append] | -Fixed <words> | -Trim [-Max 40]
  health: the weekly kitty audit nudge (Get-KitHealthLinesAudit); the org layer missing, behind or unpushed (Get-KitHealthLinesOrg)
  setup: clones / pulls the org layer, writes rules/org, links org skills into skills/ (Get-KitSetupLinesOrg; SETUP.md "Org layer")
  setup [-BrowserPolicy [-Undo] [-Clean]]: browsers.chromePolicies -> HKCU policies; model folders left in test profiles (Get-KitSetupLinesBrowser)
Learn record, -Read and -Show stay in core.
Sections: L16 learn · L173 health · L182 mirrors · L214 org layer · L292 browser policy · L336 impact gate · L388 prepush ·
  L460 land · L519 weekly tests · L569 state lint · L578 precommit
Exit codes: 0 ok · 1 blocked (prepush, precommit) / -Bump or -Fixed matched not exactly one lesson · 2 usage · 3 land take: queued.
#>
#Requires -Version 7
# ---- learn: lesson tools, -Stats, -History
# orgTerms of every layer together (the merge lets a later list replace the org's: pre-push would scan less)
function Get-KitOrgTerms { @(@(Get-KitMember $__orgCfg 'orgTerms') + @(Get-KitMember $__personal 'orgTerms') + @(Get-KitMember $__cfgMachine 'orgTerms') | Where-Object { $_ -and "$_" -notmatch '^<' } | Select-Object -Unique) }
# role rules by layer (SETUP.md "Org layer"): the org's ROLES.md, then the person's ROLES.local.md; a personal block whose {#id} an
# org block states replaces it, id-less blocks stack (kitbag.py rules prints the effective set)
function Read-KitRoleLines {
  $org = @(foreach ($x in (Read-KitLessonLines (Join-Path $KitConf.OrgDir 'ROLES.md'))) { $x }); $mine = @(foreach ($x in (Read-KitLessonLines (Join-Path $KitConf.Kit 'ROLES.local.md'))) { $x })
  $ids = @($mine | ForEach-Object { if ($_ -match '\{#([\w.-]+)\}') { $Matches[1] } }); $skip = $false
  @(foreach ($ol in $org) { if ($ol -match '\{#([\w.-]+)\}') { $skip = $Matches[1] -in $ids } elseif ($ol -match '^(- |#|\|)' -or -not $ol.Trim()) { $skip = $false }; if (-not $skip) { $ol } }) + $mine
}
# learn -Read: org rules only some roles need (kept out of the always-loaded rules/): each '## a, b' section naming the skill, blank lines dropped, never cut (rules)
function Get-KitRoleRules([string]$Skill, [string]$Phase = '', [string]$Project = '') {
  $on = $false
  $ro = @(foreach ($rl in (Read-KitRoleLines)) { if ($rl -match '^## (.+)$') { $on = @($Matches[1] -split ',' | ForEach-Object { $_.Trim() }) -contains $Skill }; if ($on -and $rl.Trim()) { $rl } })
  $ro = @(Select-KitLessonScope $ro $Skill $Phase $Project)
  if ($ro.Count -gt 1) { "(org rules for ${Skill}: org/ROLES.md < ROLES.local.md)`n$($ro -join "`n")" }
}
# learn -Read: each skill's lessons (LESSONS.md, the org layer's LESSONS.md, LESSONS.local.md: the most-hit $Max / learn.readCap) + its org rules
function Show-KitLessons([string]$Skill, [string]$Phase = '', [string]$Project = '', [int]$Max = -1) {
  # -Skill a,b: one call; an org rule section an earlier skill of the list printed is not printed again (2.7k tokens twice per reviewer,
  # 2026-11-26); keyed by section + line: a skill's own repeated lines (a second table's rule row) stay
  $orgShown = [Collections.Generic.HashSet[string]]::new()
  foreach ($sk in @(Split-KitList $Skill)) {
    foreach ($f in (Join-Path $KitConf.Kit 'LESSONS.md'), (Join-Path $KitConf.OrgDir 'LESSONS.md'), (Join-Path $KitConf.Kit 'LESSONS.local.md')) {
      $L = Read-KitLessonLines $f; $r = Find-KitLessonSection $L $sk; if (-not $r) { continue }
      # read cap (learn.readCap, -Max): most-hit lessons first
      $lines = @($L[$r[0]..($r[1] - 1)] | Where-Object { $_ -match '^(##|###|- )' }); $rcap = if ($Max -ge 0) { $Max } else { [int](Get-KitParam 'learn.readCap') }
      $lines = @(Select-KitLessonScope $lines $sk $Phase $Project)
      $lsIdx = @(0..($lines.Count - 1) | Where-Object { $lines[$_] -like '- *' }); $lsOut = @($lsIdx | Sort-Object { if ($lines[$_] -match '\((\d+)[x×]\)\s*$') { -[int]$Matches[1] } else { -1 } }, { $_ } | Select-Object -Skip $rcap)   # equal hits: the newest (the section's top) stays
      $lines = @(0..($lines.Count - 1) | Where-Object { $_ -notin $lsOut } | ForEach-Object { $lines[$_] }) + @(if ($lsOut.Count) { "($($lsOut.Count) more, fewest hits: learn -Read -Skill $sk$(if ($Phase) { " -Phase $Phase" }) -Max 99)" })
      if ($lines.Count -gt 1) { "$(if ($f -like '*.local.md') { '(local) ' } elseif ($f -ne (Join-Path $KitConf.Kit 'LESSONS.md')) { '(org) ' })$($lines -join "`n")" }
    }
    $orgHead = ''; $orgKeys = @(); $orgNew = @(foreach ($orgLine in @("$(Get-KitRoleRules $sk $Phase $Project)" -split "`n" | Where-Object { $_ })) {
      if ($orgLine -match '^## ') { $orgHead = $orgLine }; $orgKey = "$orgHead`n$orgLine"; $orgKeys += $orgKey; if (-not $orgShown.Contains($orgKey)) { $orgLine } })
    foreach ($orgKey in $orgKeys) { $null = $orgShown.Add($orgKey) }
    if ($orgNew.Count -gt 1) { $orgNew -join "`n" }
  }
}
# learn -Read scope (owner 2026-11-24: lessons per phase and role): '- [<phase>|<phase>] ...' lines only in those phases (local, which
# may recode, also reads code); a '### <title> (<a, b>)' block whose names are all skills, agents or phases only for those;
# '### Project: <p>' only for -Project p. No -Phase / -Project: all. Phases = buildy.js PH (kitbag.py PHASES, lint START-BUDGET).
function Select-KitLessonScope([string[]]$Lines, [string]$Skill, [string]$Phase, [string]$Project) {
  $phases = 'code', 'local', 'ship'; $see = @($Phase) + @(if ($Phase -eq 'local') { 'code' }); $known = @($phases) + @(Get-ChildItem (Join-Path $KitConf.Kit 'skills') -Directory -ErrorAction SilentlyContinue).Name + @(Get-ChildItem (Join-Path $KitConf.Kit 'agents') -Filter '*.md' -ErrorAction SilentlyContinue).BaseName
  $projects = @($Project -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ }); $keep = $true
  foreach ($ln in $Lines) {
    if ($ln -match '^## ') { $keep = $true; $ln; continue }
    if ($ln -match '^### Project:\s*(.+?)\s*$') { $keep = -not $projects.Count -or $Matches[1] -in $projects }
    elseif ($ln -match '^### .*\(([^)]+)\)\s*$' -and ($tags = @($Matches[1] -split ',' | ForEach-Object { $_.Trim() })) -and -not @($tags | Where-Object { $_ -notin $known }).Count) {
      # skill tags pick the roles, phase tags the phases: a block needs both (no tag of a kind = any); no -Phase = every phase
      $tagSkills = @($tags | Where-Object { $_ -notin $phases }); $tagPhases = @($tags | Where-Object { $_ -in $phases })
      $keep = (-not $tagSkills.Count -or $Skill -in $tagSkills) -and (-not $tagPhases.Count -or -not $Phase -or @($tagPhases | Where-Object { $_ -in $see }).Count) }
    elseif ($ln -match '^### ') { $keep = $true }
    if (-not $keep) { continue }
    if ($Phase -and $ln -match '^- \[([a-z|]+)\] ' -and -not @($Matches[1] -split '\|' | Where-Object { $_ -in $see -or $_ -notin $phases }).Count) { continue }
    $ln
  }
}
# a lesson naming a vendor / stack / runner word or an org-shaped name (lint-vocab.json lesson families, lessonOrg; lint LESSONS-ORG) -> local
function Test-KitVendorLesson([string]$Text) {
  $voc = try { Get-Content -ErrorAction Stop (Join-Path $PSScriptRoot '../lint-vocab.json') -Raw | ConvertFrom-Json } catch { $null }; if (-not $voc) { return $false }
  $words = @(foreach ($fam in (Get-KitProps $voc.families)) { if ($fam.Value.lesson) { $fam.Value.words } })
  (@($words | Where-Object { $Text -match "(?i)(?<![\w-])$([regex]::Escape($_))(?![\w-])" }).Count + @($voc.lessonOrg | Where-Object { $_ -and $Text -match "(?i)$_" }).Count) -gt 0
}
function Invoke-LearnAdmin {
  param(
    [string]$Skill, [string]$Kind, [string]$Text, [string]$Ref, [string]$Source,
    [switch]$Show, [int]$Last = 30, [switch]$Stats, [switch]$Read, [switch]$History, [string]$Grep,
    [string]$Lesson, [string]$When, [string]$Do, [string]$Why, [string]$Project, [string]$Fixed, [string]$Bump, [string]$Append, [switch]$Trim, [int]$Max = 40
  )
  $file = Get-KitPath signals -Create
  if ($When -or $Do -or $Why) { if (-not ($When -and $Do -and $Why)) { 'learn: -When, -Do and -Why together'; exit 2 }; $Lesson = "$($When.Trim()) -> $($Do.Trim().TrimEnd('.')) ($($Why.Trim().Trim('()')))" }   # LESSONS.md shape
  if ($Lesson -and ("- $($Lesson.Trim() -replace '^-\s*')" -notmatch '^- \S.*? -> \S.*\((?!\d+[x×]\)).+?\)')) { 'learn: a lesson is "<when> -> <do> (<why>)": -When -Do -Why render it'; exit 2 }
  if ($Lesson -and @(Test-KitProse lesson "- $($Lesson.Trim() -replace '^-\s*')" -WarnSkip).Count) { 'learn: lesson refused: over the templates.md "Writing standards" lesson cap (warning above); shorten it'; exit 2 }   # lint would flag it after the write
  $pub = Join-Path $KitConf.Kit 'LESSONS.md'; $loc = Join-Path $KitConf.Kit 'LESSONS.local.md'
  $orgLes = Join-Path $KitConf.OrgDir 'LESSONS.md'; $orgOn = Test-Path -LiteralPath $orgLes   # new org / project lessons: the shared org layer (commit + push it there)
  if ($Stats) {
    $since = Get-KitRetroSince
    $all = if (Test-Path $file) { @(Get-Content $file | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object { [datetime]$_.at -gt $since -and $_.kind -ne 'retired' }) } else { @() }
    "signals since last retro ($(if ($since -eq [datetime]::MinValue) { 'never' } else { $since.ToString('yyyy-MM-dd HH:mm') })): $($all.Count)"
    $all | Group-Object skill, kind | Sort-Object Count -Descending | ForEach-Object { '  {0,3}  {1}' -f $_.Count, $_.Name }
    return
  }
  if ($History) {
    $now = (@($pub, $loc) | Where-Object { Test-Path $_ } | ForEach-Object { [IO.File]::ReadAllText($_) }) -join "`n"
    $key = { param($s) ($s -replace '^-\s*', '' -replace '\(fixed in kit\)\s*', '' -replace '\s*\(\d+×\)', '').Trim() }
    $seen = @{}; $rows = [Collections.Generic.List[string]]::new(); $meta = ''
    foreach ($gl in @(git -C $KitConf.Kit log --no-merges --date=short '--format=KITLOG %ad %h' -p --unified=0 -- LESSONS.md 2>$null)) {
      if ($gl -like 'KITLOG *') { $meta = $gl.Substring(7); continue }
      if ($gl -notmatch '^-- ') { continue }
      $s = $gl.Substring(1); $k0 = & $key $s
      if (-not $k0 -or $seen[$k0] -or $now.Contains($k0)) { continue }
      $seen[$k0] = 1; $rows.Add("$meta $s")
    }
    if (Test-Path $file) { foreach ($j in @(Get-Content $file | Where-Object { $_ -match '"kind":"retired"' } | ForEach-Object { $_ | ConvertFrom-Json })) { $k0 = & $key $j.text; if (-not $seen[$k0]) { $seen[$k0] = 1; $rows.Insert(0, "$(([datetime]$j.at).ToString('yyyy-MM-dd')) $($j.skill) $($j.text)") } } }
    $h = @(if (Test-Path $loc) { $L = Read-KitLessonLines $loc; $r = Find-KitLessonSection $L 'History'; if ($r) { $L[$r[0]..($r[1] - 1)] | Where-Object { $_ -match '^- ' } } })
    $all = @(@($rows) + $h | Where-Object { -not $Grep -or $_ -match [regex]::Escape($Grep) } | Select-Object -First $Last)
    if ($all.Count) { $all } else { 'no retired lessons' }
    return
  }
  if (-not $Skill) { 'need -Skill <skill> with -Lesson / -Bump / -Fixed / -Trim'; exit 2 }
  $terms = @(Get-KitOrgTerms)
  $key = if ($Bump) { $Bump } elseif ($Fixed) { $Fixed } else { $null }
  $orgWord = $Lesson -and (@($terms | Where-Object { $Lesson -match [regex]::Escape($_) }).Count -or (Test-KitVendorLesson $Lesson))
  $has = { param($p) $key -and (Test-Path -LiteralPath $p) -and ([IO.File]::ReadAllText($p)).Contains($key) }
  $inOrg = $orgOn -and (& $has $orgLes) -and -not (& $has $pub); $inLocal = (& $has $loc) -and -not (& $has $pub) -and -not $inOrg
  $f = if ($inOrg -or ($orgOn -and ($Project -or $orgWord) -and -not $inLocal)) { $orgLes } elseif ($Project -or $orgWord -or $inLocal) { $loc } else { $pub }
  if ($f -eq $loc -and -not (Test-Path $loc)) { [IO.File]::WriteAllText($loc, "# Kit lessons - org / project (LOCAL ONLY, never published)`nShape of LESSONS.md; learn -Read prints both.`n") }
  if ($orgWord -and -not $Project) { "org term: written to $(if ($f -eq $orgLes) { 'the org layer LESSONS.md (commit + push it: git -C ' + $KitConf.OrgDir + ')' } else { 'LESSONS.local.md' })" }
  # concurrent learners lost lines
  $script:learnRc = 0
  $sigF = $file   # $file inside would be Invoke-KitLocked's -File (case-insensitive)
  Invoke-KitLocked $f {
    $L = Read-KitLessonLines $f; while ($L.Count -and $L[$L.Count - 1] -eq '') { $L.RemoveAt($L.Count - 1) }
    $r = Find-KitLessonSection $L $Skill
    if (-not $r) { $h = $L.IndexOf('## History'); $at = if ($h -ge 0) { $h } else { $L.Count }; $L.Insert($at, ''); $L.Insert($at, "## $Skill"); $r = Find-KitLessonSection $L $Skill }
    $moved = [Collections.Generic.List[string]]::new()
    $idx = { @($r[0]..($r[1] - 1) | Where-Object { $L[$_] -match '^- ' }) }
    if ($Lesson) {
      $line = '- ' + ($Lesson.Trim() -replace '^-\s*', '')
      if ($Project) {
        $ph = "### Project: $Project"; $p = -1; for ($i = $r[0]; $i -lt $r[1]; $i++) { if ($L[$i] -eq $ph) { $p = $i } }
        if ($p -lt 0) { $L.Insert($r[1], $line); $L.Insert($r[1], $ph) } else { $L.Insert($p + 1, $line) }
      } else { $L.Insert($r[0] + 1, $line) }
      $r = Find-KitLessonSection $L $Skill
      "lesson added to $(Split-Path $f -Leaf) ## $Skill"
    }
    if ($Bump) {
      $hit = @(& $idx | Where-Object { $L[$_].Contains($Bump) })
      if ($hit.Count -ne 1) { "-Bump must match exactly one lesson line of ## $Skill (matched $($hit.Count))"; $script:learnRc = 1; return }
      $s = $L[$hit[0]]
      if ($Append) { $c = $Append.Trim().TrimEnd('.'); $s = if ($s -match '^(.*?)\.?(\s*\(\d+[x×]\))$') { "$($Matches[1]). $c.$($Matches[2])" } else { "$($s.TrimEnd('.')). $c." } }
      $m = [regex]::Match($s, '\((\d+)[x×]\)')   # lessons are written with an ASCII x too: "(1x)" became "(1x) (2×)"
      $L[$hit[0]] = if ($m.Success) { $s.Remove($m.Index, $m.Length).Insert($m.Index, "($([int]$m.Groups[1].Value + 1)×)") } else { "$s (2×)" }
      "lesson bumped in ## $Skill"
    }
    if ($Fixed) {
      $hit = @(& $idx | Where-Object { $L[$_].Contains($Fixed) })
      if ($hit.Count -ne 1) { "-Fixed must match exactly one lesson line of ## $Skill (matched $($hit.Count))"; $script:learnRc = 1; return }
      $moved.Add(($L[$hit[0]] -replace '^- (\(fixed in kit\) )?', '- (fixed in kit) ')); $L.RemoveAt($hit[0]); $r = Find-KitLessonSection $L $Skill
    }
    [IO.File]::WriteAllText($f, (($L -join "`n") + "`n"))
    # over -Max: forget on cap (lowest hits, then oldest change; archived, forget --restore <id>)
    if (@(& $idx).Count -gt $Max) {
      $fg = & (Get-Python) -X utf8 $KitCmd.kitbag forget --target $f --section $Skill --to $Max --apply --json 2>&1
      $fj = try { ($fg | Select-Object -Last 1) | ConvertFrom-Json } catch { $null }
      if (-not $fj) { "learn -Trim: kitbag.py forget failed: $($fg -join ' ')"; $script:learnRc = 1; return }
      if ($global:LASTEXITCODE -eq 1) { "learn -Trim: ## $Skill stays over $Max (the rest is protected: owner lines, Decisions): fold some into a rule" }
      foreach ($x in @($fj[0].removed)) { $moved.Add("$x") }
      $L = Read-KitLessonLines $f; $r = Find-KitLessonSection $L $Skill
    }
    if ($moved.Count) {
      $at = (Get-Date).ToString('s'); foreach ($x in $moved) { Write-KitLog signals '' ([ordered]@{ at = $at; skill = $Skill; kind = 'retired'; text = $x; ref = $(if ($Fixed) { 'fixed' } else { 'trim' }); source = 'learn' }) }
    }
    "$(Split-Path $f -Leaf) ## ${Skill}: $(@(& $idx).Count) lines (max $Max)$(if ($moved.Count) { "; retired $($moved.Count) (learn -History lists them)" })"
  }
  if ($script:learnRc) { exit $script:learnRc }
}
# ---- health: the weekly audit nudge
# health: the weekly kitty audit nudge (kitAudit.everyDays, default 7; 0 = off), quiet while a kitty works
function Get-KitHealthLinesAudit {
  $every = [double](Get-KitParam 'kitAudit.everyDays'); if ($every -le 0) { return }
  $am = Get-KitPath last-kitty-audit; $last = $null; if (Test-Path $am) { try { $last = [datetime]((Get-Content $am -Raw).Trim()) } catch {} }
  if ($last -and ((Get-Date) - $last).TotalDays -lt $every) { return }
  $busy = @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { ($_.type -eq 'kitty' -or "$($_.agent)" -match '^kitty') -and $_.status -ne 'left' -and ((Get-Date) - [datetime]$_.beat).TotalMinutes -lt (Get-KitParam 'kitAudit.liveBeatMinutes') }).Count
  if (-not $busy) { "Kit audit due (last $(if ($last) { $last.ToString('yyyy-MM-dd') } else { 'never' }), every $every days): spawn one kitty agent (bossy E13)." }
}
# ---- mirrors: kitMirrors names the kit remotes that follow origin/main (a second git host; 2026-12-02: one drifted 15 commits unseen)
# per mirror its last known main against origin/main (no network: refs as last fetched or pushed)
function Get-KitMirrorState([string]$Kit = $KitConf.Kit) {
  $o = "$(git -C $Kit rev-parse -q --verify refs/remotes/origin/main 2>$null)".Trim(); if (-not $o) { return }
  foreach ($m in @(Get-KitSetting 'kitMirrors' @() | Where-Object { "$_" -match '^[A-Za-z0-9][\w.-]*$' -and $_ -ne 'origin' } | Select-Object -Unique)) {
    $r = "$(git -C $Kit rev-parse -q --verify "refs/remotes/$m/main" 2>$null)".Trim(); $lr = @(0, 0)
    if ($r -and $r -ne $o) { $lr = @("$(git -C $Kit rev-list --left-right --count "$r...$o" 2>$null)".Trim() -split '\s+' | ForEach-Object { [int]$_ }) }
    [pscustomobject]@{ remote = "$m"; state = $(if (-not $r) { 'unknown' } elseif ($r -eq $o) { 'ok' } elseif ($lr[0]) { 'diverged' } else { 'behind' }); behind = [int]$lr[1]; ahead = [int]$lr[0] }
  }
  $global:LASTEXITCODE = 0
}
# a behind (or never seen) mirror gets origin/main, fast-forward only (no '+', never force; the pre-push hook passes what origin/main
# holds); a refusal: its main is fetched so the next look says diverged; one try per sync.everyMinutes after a failure
function Sync-KitMirrors([string]$Kit = $KitConf.Kit) {
  $sf = Join-Path (Get-KitPath cache -Create) 'kit-mirror-fail.txt'
  if ((Test-Path -LiteralPath $sf) -and ((Get-Date) - (Get-Item -LiteralPath $sf).LastWriteTime).TotalMinutes -lt [double](Get-KitParam 'sync.everyMinutes')) { return }
  $gp = $env:GIT_TERMINAL_PROMPT; $env:GIT_TERMINAL_PROMPT = '0'   # stored credentials or a refusal, never a login prompt
  try { foreach ($ms in @(Get-KitMirrorState $Kit | Where-Object state -in 'behind', 'unknown')) {
      $po = @(git -C $Kit push $ms.remote 'refs/remotes/origin/main:refs/heads/main' 2>&1 | ForEach-Object { "$_" })
      if ($LASTEXITCODE) { $null = git -C $Kit fetch -q $ms.remote main 2>&1; Set-Content -LiteralPath $sf (Get-KitStamp); "FAILED $($ms.remote): $(@($po | Where-Object { $_ -match '\S' })[-1])" }
      else { Remove-Item -LiteralPath $sf -ErrorAction SilentlyContinue; "pushed $($ms.remote): origin/main$(if ($ms.behind) { " (+$($ms.behind) commit(s))" })" } }
  } finally { $env:GIT_TERMINAL_PROMPT = $gp; $global:LASTEXITCODE = 0 }
}
function Format-KitMirrorDrift($Ms) { "kit mirror $($Ms.remote) $(switch ($Ms.state) { 'behind' { "$($Ms.behind) commit(s) behind origin/main" } 'diverged' { "diverged from origin/main ($($Ms.ahead) of its own, $($Ms.behind) behind)" } default { 'never pushed or fetched' } })" }
# health: one line per drifted mirror; supervise: -AutoFix pushes a behind one, the rest is a WATCH (a diverged mirror needs a person)
function Get-KitHealthLinesMirror { foreach ($ms in @(Get-KitMirrorState | Where-Object state -ne 'ok')) { "$(Format-KitMirrorDrift $ms): bossy.ps1 supervise -AutoFix pushes it (fast-forward only)$(if ($ms.state -eq 'diverged') { '; diverged: a person merges its commits into origin/main first' })" } }
function Get-KitSuperviseFlagsMirror([switch]$AutoFix) {
  if (Test-Path -LiteralPath (Join-Path $KitConf.Kit '.git') -PathType Leaf) { return }   # a kit worktree: the main clone's sweep does it
  $bad = @(Get-KitMirrorState | Where-Object state -ne 'ok'); if (-not $bad.Count) { return }
  if ($AutoFix) { foreach ($l in @(Sync-KitMirrors)) { if ($l -like 'pushed *') { [pscustomobject]@{ level = 'INFO'; what = "auto-fixed: kit mirror $l" } } }; $bad = @(Get-KitMirrorState | Where-Object state -ne 'ok') }
  foreach ($ms in $bad) { [pscustomobject]@{ level = 'WATCH'; what = "KIT MIRROR: $(Format-KitMirrorDrift $ms)"; action = $(if ($ms.state -eq 'diverged') { "A person merges $($ms.remote)/main into origin/main (or drops its commits); never a force push" } else { "bossy.ps1 supervise -AutoFix pushes it: git push $($ms.remote) origin/main:main (fast-forward; a refusal: git fetch $($ms.remote), check its auth)" }) } }
}
# ---- org layer: the private org repo at <kit>/org (SETUP.md "Org layer"): setup clones / pulls it, health says when it is missing, behind or unpushed
# org.repo: its URL; none = no org layer; unset = the first kit remote whose <url>-org answers (setup writes it to kit.local.json)
function Resolve-KitOrgRepo {
  $set = [string](Get-KitSetting 'org.repo' ''); if ($set) { return $(if ($set -eq 'none') { '' } else { $set }) }
  $env:GIT_TERMINAL_PROMPT = '0'   # an unknown repo must fail, never prompt for a login
  foreach ($rn in @(git -C $KitConf.Kit remote 2>$null | Where-Object { $_ })) {
    $u = "$(git -C $KitConf.Kit remote get-url $rn 2>$null)".Trim(); if (-not $u) { continue }
    $cand = ($u -replace '\.git$', '') + '-org.git'
    if ((Invoke-KitNetExe git @('ls-remote', '--heads', $cand)).code -eq 0) { return $cand }   # net.timeoutSec, learned per CLI (rule-data-driven)
  }
  ''
}
# state (no network): none (no org layer here) | missing (org.repo set, no clone) | ok | behind | changed (commits or files to push)
function Get-KitOrgLayer {
  $dir = $KitConf.OrgDir; $repo = [string](Get-KitSetting 'org.repo' ''); if ($repo -eq 'none') { $repo = '' }
  if (-not (Test-Path -LiteralPath (Join-Path $dir '.git'))) { return [pscustomobject]@{ dir = $dir; repo = $repo; state = $(if ($repo) { 'missing' } else { 'none' }); behind = 0; ahead = 0; changes = 0 } }
  $st = @(git -C $dir status --porcelain=v1 --branch 2>$null); $hd = [string]$st[0]
  $b = if ($hd -match 'behind (\d+)') { [int]$Matches[1] } else { 0 }; $a = if ($hd -match 'ahead (\d+)') { [int]$Matches[1] } else { 0 }; $c = @($st | Select-Object -Skip 1).Count
  if (-not $repo) { $repo = "$(git -C $dir remote get-url origin 2>$null)".Trim() }
  [pscustomobject]@{ dir = $dir; repo = $repo; state = $(if ($a -or $c) { 'changed' } elseif ($b) { 'behind' } else { 'ok' }); behind = $b; ahead = $a; changes = $c }
}
# rules/org = org/rules minus the blocks a personal rule replaces (kitbag.py rules --write); stale when a source is newer
function Update-KitOrgRules([switch]$IfStale) {
  $src = Join-Path $KitConf.OrgDir 'rules'; $dst = Join-Path $KitConf.Kit 'rules/org'
  if (-not (Test-Path -LiteralPath $src) -and -not (Test-Path -LiteralPath $dst)) { return }
  if ($IfStale) {
    $newest = @(@(Get-ChildItem -LiteralPath $src -Filter '*.md' -File -ErrorAction SilentlyContinue) + @(Get-ChildItem -LiteralPath (Join-Path $KitConf.Kit 'rules') -Filter '*.local.md' -File -ErrorAction SilentlyContinue) | Sort-Object LastWriteTimeUtc)[-1]
    $made = @(Get-ChildItem -LiteralPath $dst -Filter '*.md' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc)[0]
    if ($made -and (-not $newest -or $made.LastWriteTimeUtc -ge $newest.LastWriteTimeUtc) -and -not @(Get-ChildItem -LiteralPath $dst -Filter '*.md' -File -ErrorAction SilentlyContinue | Where-Object { -not (Test-Path -LiteralPath (Join-Path $src $_.Name)) }).Count) { return }   # a source with every rule replaced writes no file
  }
  $py = Get-Python; if (Get-Command $py -ErrorAction SilentlyContinue) { & $py -X utf8 $KitCmd.kitbag rules --write 2>&1 }
}
# org skills: skills/<name> links to org/skills/<name> (Claude Code and the kit find skills only under skills/); a folder already there wins
function Get-KitOrgSkillNames { @(Get-ChildItem -LiteralPath (Join-Path $KitConf.OrgDir 'skills') -Directory -ErrorAction SilentlyContinue | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'SKILL.md') } | ForEach-Object Name | Sort-Object) }
function Update-KitOrgSkills {
  $sk = Join-Path $KitConf.Kit 'skills'; $org = [IO.Path]::GetFullPath((Join-Path $KitConf.OrgDir 'skills')).TrimEnd('\', '/')
  $mk = if ($IsWindows) { 'Junction' } else { 'SymbolicLink' }
  foreach ($it in @(Get-ChildItem -LiteralPath $sk -Force -ErrorAction SilentlyContinue | Where-Object LinkType)) {   # a link left by a skill the org dropped (a broken symlink is no directory: no -Directory)
    $tg = "$(@($it.Target)[0])"; if ($tg -and $tg.StartsWith($org, [StringComparison]::OrdinalIgnoreCase) -and -not (Test-Path -LiteralPath $tg)) { $it.Delete(); "skill $($it.Name): link removed (gone from the org layer)" }
  }
  foreach ($n in (Get-KitOrgSkillNames)) {
    $lnk = Join-Path $sk $n; $tg = Join-Path $org $n; $it = Get-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue
    if (-not $it) { $null = New-Item -ItemType $mk -Path $lnk -Target $tg; "skill ${n}: linked from the org layer" }
    elseif (-not $it.LinkType) { "skill ${n}: skills/$n is a folder, used instead of the org layer's (delete it to use the shared one)" }
    elseif ("$(@($it.Target)[0])" -match '[\\/]org[\\/]skills[\\/][^\\/]+[\\/]?$' -and [IO.Path]::GetFullPath("$(@($it.Target)[0])").TrimEnd('\', '/') -ne $tg) { $it.Delete(); $null = New-Item -ItemType $mk -Path $lnk -Target $tg; "skill ${n}: relinked to this org layer" }   # an old org clone's link
  }
}
# health: one line when the org layer needs a hand (no network: behind = since the last fetch, health -Fetch fetches it)
function Get-KitHealthLinesOrg {
  $ol = Get-KitOrgLayer
  switch ($ol.state) {
    'missing' { "org layer missing ($($ol.repo -replace '//[^/@\s]+@', '//')): bossy.ps1 setup clones it (SETUP.md ""Org layer"")" }
    'behind' { "org layer $($ol.behind) commit(s) behind: bossy.ps1 setup pulls it" }
    'changed' { "org layer: $($ol.changes) uncommitted file(s), $($ol.ahead) unpushed commit(s) (org lessons, rules): commit + push them in $($ol.dir) (its own GitLab-only repo)" }
  }
  if ($ol.state -ne 'none') { $null = Update-KitOrgRules -IfStale }
}
# setup: clone or fast-forward the org layer, then rules/org; never in a kit worktree (it reads the main clone's)
function Get-KitSetupLinesOrg([switch]$Undo, [switch]$Clean) {
  if (Test-Path -LiteralPath (Join-Path $KitConf.Kit '.git') -PathType Leaf) { return }
  $dir = $KitConf.OrgDir; $env:GIT_TERMINAL_PROMPT = '0'
  if (-not (Test-Path -LiteralPath (Join-Path $dir '.git'))) {
    $repo = Resolve-KitOrgRepo; if (-not $repo) { return }   # no org layer: nothing to say (SETUP.md "Org layer")
    $had = @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction SilentlyContinue).Count -gt 0; $r = Invoke-KitNetExe git @('clone', '--quiet', $repo, $dir) -Bucket 'git-clone'
    if ($r.timedOut -and -not $had -and (Test-Path -LiteralPath $dir)) { Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue }   # a half clone would pass the .git check next time; an empty folder counts as ours (git clone fills it)
    if ($r.code -ne 0) { return "org layer: clone of $repo failed (exit $($r.code); git host login? check its auth status, never log in headlessly): $("$($r.err)".Trim())" }
    if (-not [string](Get-KitSetting 'org.repo' '')) {   # remember it: health then knows a missing clone
      $cf = $KitConf.ConfigFile; $lc = if (Test-Path -LiteralPath $cf) { Read-KitText $cf | ConvertFrom-Json } else { [pscustomobject]@{} }
      Set-KitCfgAt $lc 'org.repo' ($repo -replace '//[^/@\s]+@', '//'); Write-KitCfgFile $cf $lc }
    "org layer: cloned $($repo -replace '//[^/@\s]+@', '//') into $dir"
  } else {
    $ol = Get-KitOrgLayer
    if ($ol.changes) { "org layer: $($ol.changes) uncommitted file(s) in ${dir}: not pulled (commit + push them first)" }
    else { $r = Invoke-KitNetExe git @('-C', $dir, 'pull', '--ff-only', '--quiet'); if ($r.code -ne 0) { "org layer: pull failed (exit $($r.code)): $("$($r.err)".Trim())" } }
  }
  Update-KitOrgRules | Where-Object { $_ } | ForEach-Object { "org layer: $_" }
  Update-KitOrgSkills | ForEach-Object { "org layer: $_" }
}
# ---- browser policy: setup lines (bossy.ps1 setup [-BrowserPolicy [-Undo] [-Clean]])
# browsers.chromePolicies -> HKCU\Software\Policies\<key> (this user's hive, admin-only ACL): test Chromium downloads no AI / optimization-guide models
# (e.g. Google/Chrome: GenAILocalFoundationalModelSettings 1 + ComponentUpdatesEnabled 0)
function Set-KitBrowserPolicy([switch]$Undo, [string]$Root = 'HKCU:\Software\Policies') {   # arch-ok: a default string; the body returns first off Windows
  $pol = Get-KitSetting 'browsers.chromePolicies' $null
  if (-not $pol -or -not @(Get-KitProps $pol).Count) { return $null }
  if (-not $KitIsWindows) { return 'browser policies: HKCU only (Windows); elsewhere use the OS policy store (Linux /etc/opt/chrome/policies/managed, macOS managed preferences)' }
  $verb = "setup -BrowserPolicy$(if ($Undo) { ' -Undo' })"
  try {
    $done = foreach ($b in (Get-KitProps $pol)) {
      $key = "$Root\$($b.Name -replace '/', '\')"; $names = @()
      foreach ($v in (Get-KitProps $b.Value)) {
        $cur = Get-KitMember (Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue) $v.Name   # Get-ItemPropertyValue throws on a missing value
        # undo removes only the kit's own value (an admin's other value stays)
        if ($Undo) { if ($null -ne $cur -and "$cur" -eq "$($v.Value)") { Remove-ItemProperty -LiteralPath $key -Name $v.Name -ErrorAction Stop; $names += $v.Name }; continue }
        if ("$cur" -eq "$($v.Value)") { continue }
        if (-not (Test-Path -LiteralPath $key)) { New-Item -Path $key -Force -ErrorAction Stop | Out-Null }
        $type = if ($v.Value -is [string]) { 'String' } else { 'DWord' }
        New-ItemProperty -LiteralPath $key -Name $v.Name -Value $v.Value -PropertyType $type -Force -ErrorAction Stop | Out-Null; $names += "$($v.Name)=$($v.Value)"
      }
      # undo leaves no empty key behind ($Root stays)
      while ($Undo -and $key.Length -gt $Root.Length -and (Test-Path -LiteralPath $key) -and -not (Get-Item -LiteralPath $key).ValueCount -and -not @(Get-ChildItem -LiteralPath $key).Count) { Remove-Item -LiteralPath $key -ErrorAction Stop; $key = Split-Path $key }
      if ($names) { "$($b.Name): $($names -join ', ')" }
    }
  } catch {
    if ($_.Exception.Message -notmatch 'denied|unauthori|not allowed') { return "browser policies: not written ($($_.Exception.Message))" }
    return "browser policies: not written ($($_.Exception.Message)): run once elevated (one UAC prompt, same user): Start-Process pwsh -Verb RunAs -WindowStyle Hidden -ArgumentList '-NoProfile -File `"$(Join-Path $KitConf.Kit 'skills/bossy/bossy.ps1')`" $verb'" }
  if (-not $done) { return $null }
  if ($Undo) { "browser policies removed: $(@($done) -join '; ')" } else { "browser policies set (HKCU, every profile of each browser; check <browser>://policy; undo: bossy.ps1 $verb -Undo): $(@($done) -join '; ')" }
}
# model folders left in kit chrome-profiles and Cypress browser profiles (setup reports them, -BrowserPolicy -Clean deletes them)
function Get-KitBrowserModelDirs {
  $cy = if ($KitIsWindows) { Join-Path "$env:APPDATA" 'Cypress/cy' } else { Join-Path $HOME '.config/Cypress/cy' }
  $roots = @(@(Get-ChildItem -LiteralPath (Get-KitPath chrome-profiles) -Directory -ErrorAction SilentlyContinue) + @(if (Test-Path -LiteralPath $cy) { Get-ChildItem -Path (Join-Path $cy '*/browsers/*/*') -Directory -ErrorAction SilentlyContinue }))
  foreach ($r in $roots) { Get-ChildItem -LiteralPath $r.FullName -Directory -Recurse -Depth 1 -ErrorAction SilentlyContinue | Where-Object { $_.Name -in 'optimization_guide_model_store', 'OptGuideOnDeviceModel' } }
}
function Get-KitBrowserModelLine([switch]$Clean) {
  $dirs = @(Get-KitBrowserModelDirs); if (-not $dirs.Count) { return $null }
  $mb = [math]::Round((@($dirs | ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -File -Recurse -ErrorAction SilentlyContinue }) | Measure-Object Length -Sum).Sum / 1MB)
  if (-not $Clean) { return "browser models: $($dirs.Count) folder(s), $mb MB left in test profiles; delete: bossy.ps1 setup -BrowserPolicy -Clean" }
  $left = @($dirs | Where-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue; Test-Path -LiteralPath $_.FullName })
  "browser models: deleted $($dirs.Count - $left.Count) folder(s) ($mb MB)$(if ($left.Count) { "; $($left.Count) in use (close that browser, rerun): $(@($left.FullName) -join ', ')" })"
}
function Get-KitSetupLinesBrowser([switch]$Undo, [switch]$Clean) { Set-KitBrowserPolicy -Undo:$Undo; Get-KitBrowserModelLine -Clean:$Clean }
# ---- impact gate: a kit/* branch commits only files its impact receipts cover (same blob); a push to main also needs their areas green
# on that tree (or one whose differing files map to other areas). Receipts: kitbag.py flow --impact |
# --impact-diff (per file: its areas); records: tests/kit-tests.ps1; both in the main clone's runtime. Escape: KIT_IMPACT_OK=<decision id>, logged (guard stream).
# the one gate path rule (kitbag.py kit_path(kit=main_clone), tests/kit-tests.ps1 $gRt): the main clone as the kit root of the path lookup
# (CLAUDE_RUNTIME: absolute as is, relative from the main clone, '<kit name>/..' from the workspace)
function Use-KitMainRoot([scriptblock]$Body) { $m = if (Get-Command Get-KitSetupRoot -ErrorAction SilentlyContinue) { Get-KitSetupRoot }; $kr = $script:KitRoot; try { if ($m -and $m -ne $KitConf.Kit) { $script:KitRoot = $m }; & $Body } finally { $script:KitRoot = $kr } }   # a test kit may lack setup-check.ps1
function Get-KitMainPath([string]$Name) { Use-KitMainRoot { Get-KitPath $Name } }
function Test-KitImpactGate([string]$Stage, $Blobs, [string]$Tree = '', [string]$Sha = '') {
  $root = $KitConf.Kit; $br = "$(git -C $root rev-parse --abbrev-ref HEAD 2>$null)".Trim()
  if ($Sha) { $null = git -C $root merge-base --is-ancestor $Sha refs/remotes/origin/main 2>$null; if (-not $LASTEXITCODE) { return @() } }   # already on origin/main (gated there): a mirror push
  if ($Sha -and $br -notlike 'kit/*') { $br ="$(@(git -C $root for-each-ref --points-at $Sha --format='%(refname:short)' 'refs/heads/kit/*')[0])".Trim() }   # a push of a kit branch from elsewhere
  $global:LASTEXITCODE = 0
  if ($br -notlike 'kit/*' -or -not $Blobs.Count) { return @() }
  if ($Stage -eq 'push') { Test-KitLandGate $br }   # the landing queue: another branch first in line blocks (KIT_IMPACT_OK skips tests, not the line)
  if ($env:KIT_IMPACT_OK) {
    $dk = if ($env:KIT_IMPACT_OK -match '^[\w.-]+$') { try { Get-Content -LiteralPath (Join-Path (Get-KitMainPath decisions) "$env:KIT_IMPACT_OK.json") -Raw -ErrorAction Stop | ConvertFrom-Json -AsHashtable } catch {} }
    if (-not $dk -or $dk['status'] -ne 'answered' -or "$($dk['by'])" -match '^(coordinator|kitty|devy|revy|checky|briefy|datay|opsy|rechy|vidy|watchy|steppy)\b') { return @("IMPACT      KIT_IMPACT_OK=$env:KIT_IMPACT_OK names no answered owner decision (bossy.ps1 decide ask, the owner answers)") }
    $lf = Join-Path (Get-KitMainPath audit) "$((Get-Date).ToString('yyyy-MM-dd'))/guard.jsonl"; $null = New-Item -ItemType Directory -Force (Split-Path $lf)
    Add-Content -LiteralPath $lf ([ordered]@{ at = Get-KitStamp; event = 'kit-impact-ok'; decision = $env:KIT_IMPACT_OK; stage = $Stage; branch = $br; files = @($Blobs.Keys) } | ConvertTo-Json -Compress)
    Write-Host "pre-$Stage`: impact gate skipped: KIT_IMPACT_OK=$env:KIT_IMPACT_OK (logged)"; return @()
  }
  $rf = Join-Path (Join-Path (Get-KitMainPath work) 'impact') "$($br -replace '[^\w.-]', '-').json"
  $rcpt = @(try { (Get-Content -LiteralPath $rf -Raw -ErrorAction Stop | ConvertFrom-Json -AsHashtable).receipts } catch {})
  $need = [Collections.Generic.HashSet[string]]::new(); $hits = @(); $fArea = @{}   # file -> the areas its receipt maps it to
  $miss = @(foreach ($f in @($Blobs.Keys)) { $cov = @($rcpt | Where-Object { $_.files -and $_.files.ContainsKey($f) -and "$($_.files[$f])" -eq "$($Blobs[$f])" })
    # the newest receipt of the blob: the pick kit-tests.ps1 ran (an older wider one, e.g. a hub's every naming area, no longer counts)
    if (-not $cov.Count) { $f } else { $c = $cov[-1]; $fArea[$f] = @($(if ($c.fileAreas -and $c.fileAreas.ContainsKey($f)) { $c.fileAreas[$f] } else { $c.areas }) | Where-Object { $_ }); foreach ($a in $fArea[$f]) { $null = $need.Add($a) } } })
  $bare = @($fArea.Keys | Where-Object { $Blobs[$_] -and -not @($fArea[$_] | Where-Object { $_ }).Count -and $_ -match '\.(ps1|psm1|py|js|mjs|cjs|sh)$|^\.githooks/' })   # code no area tests can't pass untested
  if ($bare.Count) { $hits += "IMPACT      no test area picked for $($bare.Count) code file(s) ($(@($bare | Select-Object -First 6) -join ', ')): add a case naming the file or its changed function to the area that should cover it, then flow --impact-diff" }
  # tests.policy gap check (docs/reference/test-policy.md): the newest receipt holding every pushed code file as it is now (a receipt
  # of one file, or of older blobs, never stands for the push); changed code lines no check runs or names over the target
  $tp = Get-KitSetting 'tests.policy.kit' $script:KitExample.tests.policy.kit; $tpOn = $tp -and "$($tp.on)" -match '^(true|on)$'
  $gCode = @($Blobs.Keys | Where-Object { $Blobs[$_] -and $_ -match '\.(ps1|psm1|py|mjs|js|sh)$' -and -not $_.StartsWith('tests/') })
  $gr = if ($gCode.Count) { @($rcpt | Where-Object { $r0 = $_; $r0.gap -and $r0.files -and -not @($gCode | Where-Object { -not ($r0.files.ContainsKey($_) -and "$($r0.files[$_])" -eq "$($Blobs[$_])") }).Count })[-1] }
  if ($tpOn -and $gCode.Count -and -not $gr -and -not $miss.Count) { $hits += "COVER-GAP   no impact-diff receipt holds every pushed code file as it is now: python -X utf8 skills/bossy/kitbag.py flow --impact-diff" }
  if ($tpOn -and $gr -and [double]$gr.gap.pct -lt [double]$tp.gapTargetPct) { $hits += "COVER-GAP   $($gr.gap.gap) of $($gr.gap.lines) changed code line(s) no check runs or names: $($gr.gap.pct) % covered, under tests.policy.kit.gapTargetPct $($tp.gapTargetPct) ($(@($gr.gap.units | Select-Object -First 6) -join ', ')): add a case to the area that owns each, then flow --impact-diff" }
  if ($miss.Count) { $hits += "IMPACT      no impact receipt (after the last edit, sections --fix and tools --write) for $($miss.Count) $Stage file(s) as they are now ($(@($miss | Select-Object -First 6) -join ', ')): python -X utf8 skills/bossy/kitbag.py flow --impact-diff" }
  if ($Stage -eq 'push' -and $need.Count) {
    $recs = @(Get-Content -LiteralPath (Join-Path (Get-KitMainPath logs) 'kit-tests-areas.jsonl') -ErrorAction SilentlyContinue | ForEach-Object { try { $_ | ConvertFrom-Json -AsHashtable } catch {} })
    # a run of another tree (before the commit, before a rebase) counts for area a when no file between the trees maps to a, is named
    # by a's test (by basename, as kitbag_flow named_areas) or is a's test, the harness or runner (tidy-12: dirty runs never counted, ~20 min reruns)
    $diffs = @{}; $aTxt = @{}; $named = { param($a, $f) if (-not $aTxt.ContainsKey($a)) { $aTxt[$a] = "$(Get-Content -LiteralPath (Join-Path $root "tests/$a.tests.ps1") -Raw -ErrorAction SilentlyContinue)" }
      $aTxt[$a] -match ('(?<![\w.-])' + [regex]::Escape(($f -split '/')[-1]) + '(?![\w-])') }
    $onTree = { param($r, $a) if ($r.tree -eq $Tree) { return $true }; $t = "$($r.tree)"
      if (-not $diffs.ContainsKey($t)) { $diffs[$t] = @(git -C $root diff --name-only --no-renames $t $Tree 2>$null); if ($LASTEXITCODE) { $diffs[$t] = @('?') } }
      -not @($diffs[$t] | Where-Object { $_ -eq '?' -or $_ -in "tests/$a.tests.ps1", 'tests/harness.ps1', 'tests/kit-tests.ps1' -or $fArea[$_] -contains $a -or (& $named $a $_) }).Count }
    $red = @(foreach ($a in $need) { $last = @($recs | Where-Object { $_.areas -and $_.areas.ContainsKey($a) -and (& $onTree $_ $a) })[-1]; if (-not $last -or $last.areas[$a] -ne 'pass') { $a } })
    $global:LASTEXITCODE = 0
    if ($red.Count) { $hits += "IMPACT      no green kit-tests run of this tree for area(s) $($red -join ', '): pwsh -NoProfile -File tests/kit-tests.ps1 -Area $($red -join ','); hold the landing lease first (bossy.ps1 land take: HELD -> rebase, test, push, land release), so no other push makes you rerun" }
  }
  $hits
}
# ---- prepush: local files, org terms, impact gate (no full suite: the agent tests before it commits and pushes, owner 2026-11-19)
# the kit's git pre-push hook (.githooks/pre-push): blocks local files, org terms and untested kit changes
function Invoke-PrePush {
$ErrorActionPreference = 'Stop'
$root = $KitConf.Kit
$zero = '0' * 40
$updates = @($(if ([Console]::IsInputRedirected) { [Console]::In.ReadToEnd() } else { '' }) -split "`r?`n" | Where-Object { $_.Trim() } | ForEach-Object { $p = $_ -split '\s+'; [pscustomobject]@{ lsha = $p[1]; rref = $p[2]; rsha = $p[3] } } | Where-Object { $_.lsha -ne $zero })
$hits = @()

$revs = foreach ($u in $updates) { if ($u.rsha -eq $zero) { git -C $root rev-list $u.lsha --not --remotes } else { git -C $root rev-list "$($u.rsha)..$($u.lsha)" } }
$revs = @($revs | Where-Object { $_ } | Select-Object -Unique)

if ($revs.Count) {
  $files = @($revs | ForEach-Object { git -C $root diff-tree --no-commit-id --name-only --diff-filter=ACMR -r $_ } | Where-Object { $_ } | Select-Object -Unique)
  if ($files.Count) {
    # pwsh piping appends CR
    $ign = @(for ($i = 0; $i -lt $files.Count; $i += 100) { git -C $root check-ignore --no-index -- @($files[$i..([math]::Min($i + 99, $files.Count - 1))]) 2>$null })
    # old `# kitbag <kind> <name>` exclude blocks list files the kit now tracks (kitbag.py migrate drops them after the pull)
    $xb = @(); $xn = ''; foreach ($l in @(Get-Content -LiteralPath (git -C $root rev-parse --path-format=absolute --git-path info/exclude) -ErrorAction SilentlyContinue)) {
      if ($l -match '^# kitbag \S+ (.+)$') { $xn = $Matches[1].Trim(); if ($xn -eq 'end') { $xn = '' } } elseif (-not $l.Trim()) { $xn = '' }
      elseif ($xn) { $xb += $l.Trim().TrimStart('/') } }
    $ign = @($ign | Where-Object { $_ -notin $xb })
    foreach ($f in $ign) { $hits += "LOCAL FILE  $f is git-ignored or local-only (.gitignore / .git/info/exclude) but a pushed commit carries it: git rm --cached it and amend" }
    # the org layer lives only in its own private repo (SETUP.md "Org layer"), never in a kit commit, whatever the remote
    foreach ($f in @($files | Where-Object { $_ -match '^(org|rules/org)/' -or $_ -match '(^|/)kit\.(org|personal\.local)\.json$' })) { $hits += "ORG PATH    $f is org-layer content: it belongs in the org repo (git -C <kit>/org), never in the kit" }
  }
}

foreach ($u in @($updates | Where-Object rref -eq 'refs/heads/main' | Select-Object -Last 1)) {
  $pbase = if ($u.rsha -ne $zero) { $u.rsha } else { "$(git -C $root merge-base $u.lsha origin/main 2>$null)".Trim() }
  $pf = @(if ($pbase) { git -C $root -c core.quotepath=off diff --name-only --no-renames $pbase $u.lsha | Where-Object { $_ } })
  $pb = [ordered]@{}; foreach ($f in $pf) { $pb[$f] = '' }
  foreach ($l in @(if ($pf.Count) { git -C $root -c core.quotepath=off ls-tree -r $u.lsha -- @pf })) { if ($l -match '^\S+ blob (\w+)\t(.+)$') { $pb[$Matches[2]] = $Matches[1] } }
  $hits += @(Test-KitImpactGate push $pb "$(git -C $root rev-parse "$($u.lsha)^{tree}" 2>$null)".Trim() $u.lsha)
}

$terms = @()
if ($env:KIT_ORG_TERMS) { $terms = @($env:KIT_ORG_TERMS -split ',' | Where-Object { $_.Trim() }) }
else { $terms = @(Get-KitOrgTerms) }
if (-not $terms.Count) { Write-Host 'pre-push: no orgTerms (org layer kit.org.json or kit.local.json) - org-term scan skipped' }
else {
  $py = if (Get-Command (Get-Python) -ErrorAction SilentlyContinue) { Get-Python }
  if (-not $py) { $hits += 'PYTHON      python is not installed: the org-term scan (kitbag.py lint) cannot run' }
  else {
    $out = Join-Path (Get-KitTemp) "kit-prepush-$PID.json"
    & $py -X utf8 $KitCmd.kitbag lint $root --warn --no-flow --org-terms ($terms -join ',') --json $out | Out-Null
    if (-not (Test-Path $out)) { $hits += "LINT        kitbag.py lint failed (exit $LASTEXITCODE, no JSON): the org-term scan of the working tree did not run" }
    $probs = @(if (Test-Path $out) { Get-Content $out -Raw | ConvertFrom-Json }); Remove-Item $out -Force -ErrorAction SilentlyContinue
    foreach ($p in $probs | Where-Object code -eq 'ORG-TERM') { $hits += "ORG TERM    $($p.where): $($p.problem)" }
    $other = @($probs | Where-Object code -ne 'ORG-TERM')
    if ($other.Count) { Write-Host "pre-push: warning: kit-lint reports $($other.Count) other problem(s) (python skills/bossy/kitbag.py lint)" }
  }
  $rx = @($terms | ForEach-Object { $t = $_.Trim(); $stem = $t.TrimEnd('*'); [pscustomobject]@{ term = $t; rx = [regex]::new('(?<![\w-])' + [regex]::Escape($stem) + $(if ($t.EndsWith('*')) { '' } else { '(?![\w-])' }), $(if ($stem -cne $stem.ToLower()) { 'None' } else { 'IgnoreCase' })) } })
  foreach ($r in $revs) {
    foreach ($line in @(git -C $root show --format= --unified=0 --no-color $r)) {
      if (-not $line.StartsWith('+') -or $line.StartsWith('+++')) { continue }
      foreach ($x in $rx) { if ($x.rx.IsMatch($line)) { $hits += "ORG TERM    commit $($r.Substring(0, 8)) adds ""$($x.term)"": $($line.Substring(0, [math]::Min(120, $line.Length)))"; break } }
    }
  }
}

$py = Get-Python

if ($hits.Count) {
  Write-Host "pre-push: BLOCKED - $($hits.Count) problem(s):" -ForegroundColor Red
  $hits | Select-Object -Unique | ForEach-Object { Write-Host "  $_" }
  Write-Host 'Fix them (the kit is public and generic: org values belong in *.local.* files or localOnly paths), then push again.'
  exit 1
}
exit 0
}

# ---- land: one kit/* branch at a time rebases, tests and pushes main (2026-12-03: 6 parallel pushes each voided the others'
# green runs). A lock entry with a board session (locks file, lib.ps1 Get-KitLockState): FIFO, the lease grace drops a dead one.
$script:KitLandLock = 'kit-land'
# a land holder in a long foreground kit-tests run writes no transcript (2026-12-03: it lost its turn past beat + grace): a live
# kit-tests.ps1 of its worktree (its kit-tests-src-<pid> snapshot) keeps the turn and restarts the grace clock (lib.ps1 Test-KitLockHolder)
function Test-KitDirTestsRunning([string]$Dir, $H) {
  if (-not $Dir -or -not (Test-Path -LiteralPath $Dir)) { return $false }
  $tr = Join-Path (Join-Path $Dir $script:KitPathMap.runtimeDir) $script:KitPathMap.runtime.tmp.TrimEnd('/')
  $on = [bool]@(Get-ChildItem -LiteralPath $tr -Directory -Filter 'kit-tests-src-*' -ErrorAction SilentlyContinue | Where-Object { $sd = $_; $sd.Name -match '-(\d+)$' -and
    @(Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^pwsh' -and $_.StartTime -le $sd.CreationTime.AddSeconds(5) }).Count }).Count   # a reused pid started later
  if ($on -and $H) { Set-KitProp $H seen (Get-KitStamp stored (Get-Date)); if ($null -ne $H.graceLeft) { Set-KitProp $H graceLeft $null; Set-KitProp $H graceMin $null } }
  $on
}
function Get-KitLandLine($St) { @(@($St.held[$script:KitLandLock]) + @($St.waiting | Where-Object { $_.lock -eq $script:KitLandLock } | Sort-Object { [datetime]$_.at }) | Where-Object { $_ }) }
# take | release | sweep (supervise: saves the grace clock, passes a dead holder's turn on) under the lock; the head of the line holds it
function Update-KitLand([string]$Action, [string]$Agent = '', [string]$Session = '', [string]$Branch = '', [string]$Dir = '') {
  Use-KitMainRoot {
    $L = $script:KitLandLock; $mine = { param($x) if ($Session) { $x.session -eq $Session } else { $x.agent -eq $Agent } }
    $r = Invoke-KitLocked (Get-KitLockFile) {
      $script:KitLandSweep = $true; try { $st = Get-KitLockState } finally { $script:KitLandSweep = $false }   # only here: a land entry past its grace is dropped
      $gone = @($script:KitLockDropped | Where-Object { $_.lock -eq $L }); $script:KitLockDropped = @($script:KitLockDropped | Where-Object { $_.lock -ne $L })
      if ($Action -eq 'take' -and -not @(Get-KitLandLine $st | Where-Object { & $mine $_ }).Count) { $me = New-KitLease $Agent $Session; $me.seen = Get-KitStamp stored (Get-Date); $me.lock = $L; $me.holder = $Agent; $me.branch = $Branch; $me.dir = $Dir; $st.waiting += $me }
      $out = @(if ($Action -eq 'release') { Get-KitLandLine $st | Where-Object { & $mine $_ } })
      if ($Action -eq 'release') { if ($st.held[$L] -and (& $mine $st.held[$L])) { $st.held.Remove($L) }; $st.waiting = @($st.waiting | Where-Object { -not ($_.lock -eq $L -and (& $mine $_)) }) }
      $next = $null; $hd = @(Get-KitLandLine $st)[0]
      if ($hd -and -not $st.held[$L]) { $st.waiting = @($st.waiting | Where-Object { -not ($_.lock -eq $L -and $_.session -eq $hd.session) }); $hd.at = Get-KitStamp; $st.held[$L] = $hd; $next = $hd }
      Save-KitLockState $st; @{ line = @(Get-KitLandLine $st); next = $next; out = $out; gone = $gone }
    }
    foreach ($o in @($r.out) + @($r.gone)) { Write-KitLeaseLog release land $L @{ agent = $o.holder; session = $o.session; branch = $o.branch; at = $o.at; seen = $o.seen } $(if ($o -in $r.gone) { 'reclaim: quiet past idle.graceMinutes' } else { '' }) }
    if ($r.next) {
      Write-KitLeaseLog acquire land $L @{ agent = $r.next.holder; session = $r.next.session; branch = $r.next.branch; at = $r.next.at }
      if (-not (& $mine $r.next)) { try { Send-BoardMsg $(if ($Agent) { $Agent } else { 'supervise' }) $r.next.holder "LAND HELD: your turn ($($r.next.branch)): rebase on origin/main, kit-tests once, push, then bossy.ps1 land release -Agent $($r.next.holder)" 'note' 'kit-land' } catch {} }
    }
    $r.line
  }
}
# pre-push: a kit/* push to main while another branch is first in line
function Test-KitLandGate([string]$Branch) {
  $hd = @(Use-KitMainRoot { Get-KitLandLine (Get-KitLockState) })[0]
  if ($hd -and "$($hd.branch)" -ne $Branch) { "LAND        $($hd.holder) ($($hd.branch)) is first in the kit landing queue since $(([datetime]$hd.at).ToString('HH:mm')): bossy.ps1 land take -Agent <id> -Session <board session> -Dir <worktree> queues you; keep working (review, docs), rebase and test only once it says HELD" }
}
function Invoke-Land {
param([Parameter(Mandatory, Position = 0)][ValidateSet('take', 'release', 'status')][string]$Action, [string]$Agent, [string]$Session, [string]$Dir)
$ErrorActionPreference = 'Stop'
if ($Action -eq 'take' -and -not ($Agent -and $Session -and $Dir)) { Stop-KitVerb 'usage: bossy.ps1 land take -Agent <RUN-ID> -Session <board session> -Dir <kit worktree> | release -Agent <RUN-ID> [-Session <s>] | status' }
if ($Action -eq 'release' -and -not $Agent) { Stop-KitVerb 'usage: bossy.ps1 land release -Agent <RUN-ID> [-Session <board session>]' }
$br = if ($Dir) { "$(git -C $Dir rev-parse --abbrev-ref HEAD 2>$null)".Trim() } else { '' }; $global:LASTEXITCODE = 0
if ($Action -eq 'take' -and $br -notlike 'kit/*') { Stop-KitVerb "land take: -Dir is on '$br', not a kit/* branch" }
$line = @(if ($Action -eq 'status') { Use-KitMainRoot { Get-KitLandLine (Get-KitLockState) } } else { Update-KitLand $Action $Agent $Session $br $Dir })
$fmt = { param($x, $i) "$(if ($i) { "#$($i + 1) waiting" } else { 'HELD' }) $($x.holder) $($x.branch) since $(([datetime]$x.at).ToString('HH:mm'))" }
if ($Action -eq 'take') {
  $pos = 0; for ($i = 0; $i -lt $line.Count; $i++) { if ($line[$i].session -eq $Session) { $pos = $i } }
  if (-not $pos) { "LAND HELD $br`: rebase on origin/main, kit-tests once, push, then: bossy.ps1 land release -Agent $Agent -Session $Session"; exit 0 }
  "LAND QUEUED #$($pos + 1) behind $(& $fmt $line[0] 0): keep working (review, docs, revy); no rebase or kit-tests until land take says HELD (a board msg 'LAND HELD' tells you)"; exit 3
}
if ($Action -eq 'release') { "LAND released by $Agent; $(if ($line.Count) { "next: $(& $fmt $line[0] 0) (board msg sent)" } else { 'the line is empty' })"; exit 0 }
if (-not $line.Count) { 'LAND free: nobody in line' } else { for ($i = 0; $i -lt $line.Count; $i++) { & $fmt $line[$i] $i } }
}

# ---- weekly tests: the full kit suite while nothing runs (supervise -AutoFix), when the last green full run is kitTests.fullEveryDays
# old (a missed week: the next idle beat), else the essential set once per changed kit tree; one try a day; its FAILs returned once;
# health names the last full run. The only wide runs (KIT_TESTS_WIDE=1; agents test their picked areas)
# kit-tests-green.txt lines "<tree> [<date>]" (tests/kit-tests.ps1): the tree's stamp date ('-' = no date), '' = not stamped
function Get-KitGreenTreeDate([string]$Tree) { $gl = @(Get-Content -LiteralPath (Join-Path (Get-KitPath cache) 'kit-tests-green.txt') -ErrorAction SilentlyContinue | Where-Object { ($_ -split ' ')[0] -eq $Tree })[-1]; if ($gl) { $gd = ($gl -split ' ', 2)[1]; if ($gd) { $gd } else { '-' } } else { '' } }
# the last green full run: the weekly run's greenAt or the newest dated kit-tests-green.txt stamp of any tree (a worktree's green run
# before the pull; 2026-11-27: health said 'never' while a stamp of the previous tree was a day old); `$null = none
function Get-KitLastGreen($S) {
  $ds = @(@(Get-Content -LiteralPath (Join-Path (Get-KitPath cache) 'kit-tests-green.txt') -ErrorAction SilentlyContinue | ForEach-Object { ($_ -split ' ', 2)[1] }) + "$($S.greenAt)" |
    Where-Object { $_ } | ForEach-Object { try { [datetimeoffset]$_ } catch { } })
  @($ds | Sort-Object -Descending)[0]
}
function Get-KitFullTestsState { $sf = Join-Path (Get-KitPath cache -Create) 'kit-tests-full.json'; [pscustomobject]@{ file = $sf; log = (Join-Path (Get-KitPath logs -Create) 'kit-tests-full.txt'); s = $(try { Get-Content -ErrorAction Stop -LiteralPath $sf -Raw | ConvertFrom-Json } catch { $null }) } }
function Invoke-KitWeeklyTests([bool]$Idle) {
  $kt = Join-Path $KitConf.Kit 'tests/kit-tests.ps1'; if ($env:KIT_TESTS_SNAPSHOT -or -not (Test-Path -LiteralPath $kt)) { return }   # inside a test run: never
  $fs = Get-KitFullTestsState; $sf = $fs.file; $lf = $fs.log; $s = $fs.s
  if ($s -and -not $s.read -and -not (Test-KitPid $s.pid $s.start)) {   # finished since the last beat: read once
    $s | Add-Member -Force NoteProperty read $true
    $tail = @(Get-Content -LiteralPath $lf -ErrorAction SilentlyContinue | Select-String -Pattern '^(\d+) failure\(s\) in' | ForEach-Object Line)[-1]
    $ess = $s.set -eq 'essential'
    $queued = -not $tail -and (Select-String -LiteralPath $lf -Pattern '^kit-tests: QUEUED-SKIP' -Quiet -ErrorAction SilentlyContinue)   # kit-tests.ps1 exit 3: another run held the queue, nothing ran
    if (-not $tail -and $s.start -and ($queued -or (Get-KitBootTime) -gt [datetime]$s.start)) { $s | Add-Member -Force NoteProperty $(if ($ess) { 'essAt' } else { 'at' }) (Get-KitStamp stored ([datetime]$s.start).AddDays(-1)); $s | Add-Member -Force NoteProperty cut $(if ($queued) { 'queued' } else { 'machine restart' })   # cut by a restart or a full queue: due again at the next idle beat
      if ($queued) { "kit tests ($(if ($ess) { 'essential' } else { 'full' })): skipped, queued behind another kit-tests run; due again at the next idle beat" } }
    elseif ($tail -match '^0 failure') { if (-not $ess) { $s | Add-Member -Force NoteProperty greenAt $s.start }; $s | Add-Member -Force NoteProperty essTree "$($s.tree)" }
    else { "kit tests ($(if ($ess) { 'essential' } else { 'full' })): $(if ($tail) { $tail } else { 'no total (crashed)' }), $(@(Get-Content -LiteralPath $lf -ErrorAction SilentlyContinue | Select-String -Pattern '^  \[').Count) failed check(s): $lf" }
    Write-KitAtomic $sf ($s | ConvertTo-Json -Compress)
  }
  if (-not $Idle -or ($s -and (Test-KitPid $s.pid $s.start))) { return }
  $tree = "$(git -C $KitConf.Kit rev-parse 'HEAD^{tree}' 2>$null)".Trim()   # owner: an unchanged kit (its tree green-stamped by kit-tests.ps1) never reruns, whatever the age
  if ($tree -and (Get-KitGreenTreeDate $tree)) { return }
  $retry = [double](Get-KitParam 'kitTests.retryHours'); $days = [double](Get-KitParam 'kitTests.fullEveryDays')
  # full: no green full run within the days (another tree's green run, health's last green, never skips this one), one try a day until green
  $set = if ($days -gt 0 -and -not ($s.greenAt -and ((Get-Date) - [datetime]$s.greenAt).TotalDays -lt $days) -and -not ($s.at -and ((Get-Date) - [datetime]$s.at).TotalHours -lt $retry)) { 'full' }
    # essential (owner 2026-12-01: once per kit change, never by each agent): kit commits since the last essential-green tree; a failed tree once a day
    elseif ($tree -and $tree -ne "$($s.essTree)" -and -not ($tree -eq "$($s.tree)" -and $s.essAt -and ((Get-Date) - [datetime]$s.essAt).TotalHours -lt $retry)) { 'essential' }
  if (-not $set) { return }
  $exe = (Get-Command pwsh -CommandType Application | Select-Object -First 1).Source
  $cmd = "`$env:KIT_PRIORITY = 'background'; `$env:KIT_TESTS_WIDE = '1'; & '$($kt.Replace("'", "''"))' $(if ($set -eq 'full') { '-Full' } else { '-Set essential' }) -Detached *> '$($lf.Replace("'", "''"))'"   # KIT_TESTS_WIDE: only this run may go wide (kit-tests.ps1, rule-full-near)
  $st = [ordered]@{ at = $(if ($set -eq 'full') { Get-KitStamp } else { "$($s.at)" }); read = $false; greenAt = "$($s.greenAt)"; set = $set; tree = $tree; essTree = "$($s.essTree)"; essAt = (Get-KitStamp) }   # a full run's try counts for essential too
  try { $p = if ($KitIsWindows) { Start-Process $exe -ArgumentList '-NoProfile', '-NonInteractive', '-Command', $cmd -WindowStyle Hidden -PassThru } else { Start-Process $exe -ArgumentList '-NoProfile', '-NonInteractive', '-Command', $cmd -PassThru }; $st.pid = $p.Id; $st.start = (Get-KitStamp stored $p.StartTime); try { $p.PriorityClass = 'BelowNormal' } catch {} }   # background: agents' starts and builds get the CPU first (children inherit it)
  catch { $st.read = $true; "kit tests (full): the run did not start ($($_.Exception.Message)); next try in 24 h" }   # stamped: no retry every beat
  Write-KitAtomic $sf ($st | ConvertTo-Json -Compress)
}
# health: the last full run (green or not) and when the next is due
function Get-KitHealthLinesFullTests {
  $days = [double](Get-KitParam 'kitTests.fullEveryDays'); if ($days -le 0) { return }
  $s = (Get-KitFullTestsState).s; $g = Get-KitLastGreen $s
  "Kit tests (full, every $days days while idle): last green $(if ($g) { $g.LocalDateTime.ToString('yyyy-MM-dd') } else { 'never' })$(if ($s.start -and (-not $g -or [datetimeoffset]$s.start -gt $g)) { ", last run $(([datetime]$s.start).ToString('yyyy-MM-dd'))$(if (Test-KitPid $s.pid $s.start) { ' (running)' } elseif ($s.read) { ' (not green: log kit-tests-full.txt)' })" })."
}

# ---- state lint: unreadable state files (STATE.md) in supervise; the python child (1-2 s) starts with the sweep, read in its section
function Start-KitSupervisePrefetchStateLint { $script:KitStateLintRun = try { Start-KitExe (Get-Python) @('-X', 'utf8', (Join-Path $KitConf.Kit 'skills/bossy/kitbag.py'), 'state', 'lint', '--json', '--since', [string](3 * (Get-KitBeatMinutes))) } catch { $null } }
function Get-KitSuperviseFlagsStateLint([switch]$AutoFix) {
  $r = $script:KitStateLintRun; $script:KitStateLintRun = $null; if (-not $r) { return }
  if (-not (Within 'state files')) { Stop-KitProcessTree $r.p; return }
  $sl = Receive-KitExe $r ([math]::Min(8.0, (Left)))
  foreach ($b in @(try { $sl.out | ConvertFrom-Json } catch { @() }) | Where-Object level -eq 'BAD') { [pscustomobject]@{ level = 'WATCH'; what = "state file $($b.file): $($b.problem)"; action = 'Readers skip it: fix or move it aside, then kitbag.py state lint' } }
}

# ---- precommit: agents' Character / tools lines, section maps, lint
# the kit's git pre-commit hook (.githooks/pre-commit): regenerates + stages section maps and agents' Character / tools lines, runs lint
# never stage the user's changes
function Test-UnstagedEdits([string]$Root, [string]$Path) { [bool]@(git -C $Root status --porcelain -- $Path | Where-Object { $_.Length -gt 1 -and $_[1] -ne ' ' }).Count }
function Invoke-PreCommit {
  $root = $KitConf.Kit
  $py = Get-Python
  if (-not $py -or -not (Get-Command $py -ErrorAction SilentlyContinue)) { Write-Host 'pre-commit: BLOCKED - python is not installed (kitbag lint / flow cannot run)' -ForegroundColor Red; exit 1 }
  # staged scripts' Sections: maps (kitbag.py sections --fix); a file with unstaged edits is left to lint
  $sec = @(git -C $root diff --cached --name-only --diff-filter=ACMR -- '*.ps1' '*.py' '*.js' '*.mjs' | Where-Object { -not (Test-UnstagedEdits $root $_) })
  if ($sec.Count) {
    & $py -X utf8 $KitCmd.kitbag sections --fix @($sec | ForEach-Object { Join-Path $root $_ }) | Out-Null
    foreach ($f in $sec) { if (Test-UnstagedEdits $root $f) { git -C $root add -- $f; Write-Host "pre-commit: Sections: map of $f regenerated and staged" } }
  }
  # a broken hook script fails open (Claude Code blocks only on exit 2): node --check each staged .mjs (workflows need a wrapper)
  foreach ($f in @(git -C $root diff --cached --name-only --diff-filter=ACMR -- '*.mjs')) { $nc = node --check (Join-Path $root $f) 2>&1; if ($LASTEXITCODE) { Write-Host "pre-commit: BLOCKED - node --check $f`: $(@($nc)[0..3] -join ' ')" -ForegroundColor Red; exit 1 } }
  # Character blocks + tools lines from the manifest: only when a staged agent or the manifest can change them
  $sa = @(git -C $root diff --cached --name-only -- 'agents/*' 'skills/crafty/kit.example.json')
  if ($sa.Count) {
    $dirty = @(git -C $root diff --name-only -- 'agents/*')   # a person's unstaged agent edit is never staged for them
    & $py -X utf8 $KitCmd.kitbag tools --write 2>$null | Out-Null
    foreach ($f in @(git -C $root diff --name-only -- 'agents/*' | Where-Object { $_ -notin $dirty })) { git -C $root add -- $f; Write-Host "pre-commit: $f regenerated from the manifest and staged" }
  }
  $stb = [ordered]@{}; foreach ($l in @(git -C $root -c core.quotepath=off diff --cached --raw --no-renames --no-abbrev)) { if ($l -match '^:\S+ \S+ \S+ (\w+) \w+\t(.+)$') { $stPath = $Matches[2]; $stBlob = $Matches[1]; $stb[$stPath] = $(if ($stBlob -match '^0+$') { '' } else { $stBlob }) } }   # a deletion's inner -match reset $Matches
  $ig = @(Test-KitImpactGate commit $stb)
  if ($ig.Count) { Write-Host 'pre-commit: BLOCKED - impact gate:' -ForegroundColor Red; $ig | ForEach-Object { Write-Host "  $_" }; exit 1 }
  $out = Join-Path (Get-KitTemp) "kit-precommit-$PID.json"
  & $py -X utf8 $KitCmd.kitbag lint $root --no-flow --reuse --json $out | Out-Null
  if ($LASTEXITCODE -gt 1 -or -not (Test-Path $out)) { Write-Host "pre-commit: BLOCKED - kitbag lint did not run (exit $LASTEXITCODE, no JSON)" -ForegroundColor Red; exit 1 }
  $probs = @(if (Test-Path $out) { Get-Content $out -Raw | ConvertFrom-Json }); Remove-Item $out -Force -ErrorAction SilentlyContinue
  if ($probs.Count) { Write-Host "pre-commit: BLOCKED - kit-lint: $($probs.Count) problem(s):" -ForegroundColor Red; $probs | Select-Object -First 25 | ForEach-Object { Write-Host "  $($_.code) $($_.where): $($_.problem)" }; exit 1 }
  exit 0
}
