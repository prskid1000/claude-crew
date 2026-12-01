<#
bugbrief.ps1 (core): bossy.ps1 bugbrief (a bug-fix brief + /buildy args for QA-raised [Bug] or failedTesting tasks) and debate (a written debate on a trigger; from bossy.ps1: its token cap), dot-sourced by
bossy.ps1 (skills/bossy/adapters/).
Usage: dot-sourced by bossy.ps1 (adapters/*.ps1), not run on its own.
Exit codes: none (functions only).
Sections: L9 bugbrief · L127 debate
#>
#Requires -Version 7
# ---- bugbrief: bug-fix brief + /buildy args
function Invoke-BugBrief {
param(
  [Alias('Item')][Parameter(Mandatory)][string]$Task,
  [string]$Agent,
  [string[]]$Repos = @(),   # else its MRs' repos
  [string[]]$Hints = @(),
  [string]$Range,
  [string[]]$Mandate = @(),
  [string[]]$Only = @(), [string]$Skip = '',   # override: fix only these check ids; 'id=why; ..' skipped
  [switch]$Complex
)
$ErrorActionPreference = 'Stop'
$kit = Split-Path (Split-Path $PSScriptRoot)   # skills/ (this file is in skills/bossy/adapters)
$claude = Split-Path $kit
$cfgFile = $KitConf.ConfigFile
$cfg = Resolve-KitConfig $__orgCfg $__personal $(if (Test-Path -LiteralPath $cfgFile) { Get-Content -LiteralPath $cfgFile -Raw | ConvertFrom-Json })   # read now, through the layers
if (-not $cfg -or -not $cfg.repos) { throw "add a ""repos"" list to $cfgFile (see kit.example.json)" }

$j = Get-TrackerTask $Task
if (-not $j.name) { throw "cannot read task $Task from the tracker ($($KitConf.TrackerType)) - check its CLI auth / tracker config" }
$desc = [string]$j.description
$texts = @($desc) + @(@(try { Get-TrackerComments $Task } catch { @() }) | Sort-Object date -Descending | ForEach-Object { [string]$_.text })
$checks = @(Get-KitFailedChecks $texts)   # description, comments newest first
$saw = ($desc -replace '\s+', ' ').Trim()   # no checks (watchy [Bug]): task is the check
if (-not $checks) { $checks = @([pscustomobject]@{ id = $Task; screen = [string]$j.name; saw = $saw.Substring(0, [math]::Min(300, $saw.Length)) }) }
if (-not $Agent) { $Agent = "B-$Task" }
$Only = @(Split-KitList $Only); $skipWhy = @{}; foreach ($sk in @($Skip -split ';\s*(?=[^;=]+=)|;\s*$' | Where-Object { $_.Trim() })) { $skId, $skWhy = $sk -split '=', 2; $skipWhy[$skId.Trim()] = $(if ("$skWhy".Trim()) { "$skWhy" -replace '\s+', ' ' } else { 'skipped' }).Trim() }
$unk = @(@($skipWhy.Keys) + $Only | Where-Object { $_ -notin $checks.id }); if ($unk) { throw "bugbrief: no check $($unk -join ', ') on $Task" }
$notHere = @($checks | Where-Object { $skipWhy.ContainsKey($_.id) -or ($Only.Count -and $_.id -notin $Only) }); $checks = @($checks | Where-Object { $_ -notin $notHere })
if (-not $checks.Count) { throw "bugbrief: -Only / -Skip leave no check of $Task" }

$runItem = $null
foreach ($fin in @(Get-KitQaRunFiles finalize.json)) {
  $o = Get-Content $fin.FullName -Raw | ConvertFrom-Json
  if (@($o.subtasks | Where-Object { $_.bug -eq $Task }).Count) { $runItem = $fin.Directory; break }
}
$evidence = if ($runItem) { "Evidence + exported guide: ``$($runItem.FullName)/`` and ``$(Split-Path $runItem.FullName)/guides/$($runItem.Name).txt``." } else { 'Evidence: the results doc linked in the task.' }

$Repos = @($Repos -split '\s*,\s*' | Where-Object { $_ })
$orig = @(try { Get-TaskMrBranches @($Task, [string]$j.parent) } catch { @() })
function RepoName($r) { @($cfg.repos | Where-Object { $_.name -eq $r -or @($_.aliases) -contains $r })[0].name }
foreach ($o in $orig) {   # original ask's repos join unless named
  $rn = RepoName $o.repo
  if ($rn -and -not @($Repos | Where-Object { (RepoName ($_ -split '@')[0]) -eq $rn }).Count) { $Repos += "$rn@$($o.branch)" }
}
if (-not $Repos.Count) {   # no MR yet: the configured area repos (trackerRepos, else repos[]), named on stderr
  $Repos = @(@(if (@($KitConf.TrackerRepos).Count) { $KitConf.TrackerRepos } else { @($cfg.repos | ForEach-Object name) }) | Where-Object { $_ } | Select-Object -Unique)
  if ($Repos.Count) { [Console]::Error.WriteLine("bugbrief: no -Repos and no MR on $Task or its parent: using $($Repos -join ', ') (-Repos narrows it)") } }
if (-not $Repos.Count) { throw "no -Repos, no MR on $Task or its parent and no repos in kit.local.json: -Repos <repo>[@<branch>],..." }
$origLine = if ($orig) { "Original ask's MRs: " + (($orig | ForEach-Object { "$($_.ref) -> ``$($_.branch)``" }) -join ', ') + '.' }
$rows = foreach ($spec in $Repos) {
  $r, $branch = $spec -split '@', 2
  $repo = @($cfg.repos | Where-Object { $_.name -eq $r -or @($_.aliases) -contains $r })[0]
  if (-not $repo) { throw "unknown repo '$r' (kit.local.json repos: $(@($cfg.repos.name) -join ', '))" }
  # must not borrow the default's linked deps
  $deps = if ($branch -and $branch -ne $repo.target) { "a checkout on ``$branch`` (not ``$($repo.linkFrom)``, which is on ``$($repo.target)``; crafty.ps1 wt warns on a mismatch)" } elseif ($repo.linkFrom) { "``$($repo.linkFrom)`` (-LinkFrom)" } else { 'main checkout' }
  # repos[].targets: several main lines, the fix goes to the line of the paths it touches (-Repos <repo>@<branch> pins one)
  $line = if ($branch -or -not @($repo.targets).Count) { "``$(if ($branch) { $branch } else { $repo.target })``" } else { "``$($repo.target)`` by default, else " + ((@($repo.targets) | ForEach-Object { "``$($_.branch)`` for $(@($_.paths) -join ', ')" }) -join '; ') + ' (pin one: -Repos <repo>@<branch>)' }
  "| $($repo.name) | ``$($repo.checkout)`` | $line | $deps |"
}
$ids = ($checks | ForEach-Object id) -join ', '
# only what the config declares: a migration tool (repos[].migrations, migrations.tool, localEnv db.migrations) or -Range; an app lane (qa.lanes kind app)
$briefRepos = @($Repos | ForEach-Object { RepoName ($_ -split '@')[0] })
$migTool = "$(Get-KitSetting 'migrations.tool' '')"; $leCfg = Get-KitSetting 'localEnv' $null
$leMig = [bool]@(if ($leCfg) { @($leCfg.defaults) + @(if ($leCfg.envs) { (Get-KitProps $leCfg.envs).Value }) | Where-Object { $_ -and $_.db -and $_.db.migrations } }).Count
$mig = [bool]$Range -or ($migTool -and $migTool -ne 'none') -or $leMig -or [bool]@($cfg.repos | Where-Object { $_.migrations -and $_.name -in $briefRepos }).Count
$lanes = Get-KitSetting 'qa.lanes' $null; $app = [bool]@(if ($lanes) { (Get-KitProps $lanes) | Where-Object { $_.Name -notlike '_*' -and "$($_.Value.kind)" -eq 'app' } }).Count
$slugAgent = $Agent.ToLower()
$runName = "bugfix-$($Task)"
$md = @"
# Bug-fix brief: $($j.name)

Follow ``$claude/skills/crafty/templates.md`` "Bug-fix brief", ``$claude/skills/crafty/SKILL.md`` and ``$claude/skills/envy/SKILL.md`` "Debug locally".
This brief wins where they differ.

Task: $($j.url) — checks $ids to fix. **Reproduce each check on the local env FIRST** (template steps 1-4).
$evidence
$origLine

## Failed checks
$(($checks | ForEach-Object { "- **$($_.id)** — $($_.screen): $($_.saw)" }) -join "`n")
$(if ($notHere) { "`n## Not yours (coordinator)`n" + (($notHere | ForEach-Object { "- **$($_.id)** — $(if ($skipWhy.ContainsKey($_.id)) { $skipWhy[$_.id] } else { 'outside -Only' })" }) -join "`n") + "`n" })$(if ($Hints) { "`n## Coordinator notes`n" + (($Hints | ForEach-Object { "- $_" }) -join "`n") + "`n" })
Fix every check above (root cause + test) or prove it stale/expected with evidence. Fix only these checks. A check you cannot
fix here (another area or repo) needs a follow-up tracker task (cause, proposed fix) linked in a comment on $Task before your MR is done.
Product calls: the reference behaviour or a recorded decision, named. Additive only: users the fix does not target see no change
(crash/500/data-loss fixes may apply to everyone: list them under "Kept for everyone").

## Repos
| Repo | Main checkout | Target | Link deps from |
|---|---|---|---|
$($rows -join "`n")

## Ownership
| Agent | Bug task | Items |$(if ($mig) { ' Migration range |' })
|---|---|---|$(if ($mig) { '---|' })
| $Agent | $Task | $ids |$(if ($mig) { " $(if ($Range) { $Range } else { 'ask the coordinator if you need one' }) |" })

Branches ``$(Get-KitSetting 'tracker.bugBranchPrefix' 'fix/')$($KitConf.TrackerTag)$Task-<slug>``; worktree prefix ``$slugAgent``; board run ``$runName``. Tracker (``$claude/skills/crafty/crafty.ps1 tracker``):
in progress → review (bossy.ps1 track sets promoted when all merge). The workflow merges after review: do NOT merge yourself.
Register: ``$claude/skills/bossy/bossy.ps1 track add -Task $Task -Discover``.
$(if ($app) { "Phones (app bugs): the local-env APK (``phoney.ps1 build -Local``, ``phoney.ps1 acquire -Agent $Agent -Apk local``); release it when done." })
"@
$dir = Get-KitPath briefs -Create
$out = Join-Path $dir "$Task.md"
Set-Content $out $md -Encoding utf8
$null = Test-KitProse -Kind bug-brief -Path $out
$wfArgs = Get-BugWfArgs $out $runName $Agent "$Task $ids" (($checks | ForEach-Object screen) -join '; ') $Mandate $Complex $claude
"brief: $out ($($checks.Count) checks: $ids; model: $(if ($Complex) { 'models.complex tier (-Complex)' } else { 'models.build tier' }))"
"Workflow args (scriptPath $claude/workflows/buildy.js):"
$wfArgs | ConvertTo-Json -Depth 5 -Compress
$tracked = (Read-KitTracking).tasks.ContainsKey($Task)
if ($tracked) { "already tracked: $Task" } else {
  $ta = @(& $KitCmd.orch track add -Task $Task -Discover 2>&1); $tc = $LASTEXITCODE
  if ($tc) { "NOT tracked: $Task (track add exit ${tc}: $(($ta | Select-Object -Last 2) -join ' ')): run bossy.ps1 track add -Task $Task -Discover" } else { "tracking $Task (-Discover)" }
}
}

# ---- debate: a written debate on a trigger (agents/rechy.md kind debate moderates); the owner decides from its table
function Invoke-Debate {
  param([Parameter(Position = 0)][ValidateSet('start', 'brief', 'ask')][string]$Action, [string]$File, [string]$Run, [string]$Agent = 'coordinator',
    [string]$Item, [string]$Question, [string[]]$Options = @(), [string]$Why = 'owner', [switch]$Owner, [ValidateSet('A', 'B', 'revy')][string]$Side = 'A', [int]$Round = 0)
  $dir = Join-Path (Get-KitPath decisions -Create) debates; $null = New-Item -ItemType Directory -Force $dir
  $read = { if (-not ($File -and (Test-Path -LiteralPath $File))) { "debate $Action`: no file '$File' (debate start prints it)"; exit 2 }; Get-Content -LiteralPath $File -Raw | ConvertFrom-Json }
  switch ($Action) {
    'start' {
      $opts = @($Options | ForEach-Object { "$_" -split ',(?=\s*[AB]\s*:)' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
      if (-not ($Item -and $Question -and $opts.Count -eq 2 -and $opts[0] -match '^A\s*:' -and $opts[1] -match '^B\s*:')) { 'usage: debate start -Item <item> -Question "<q>" -Options "A: <label>","B: <label>" [-Run <run>] [-Agent <id>] [-Why <trigger>] [-Owner]'; exit 2 }
      $own = $Owner -or $Why -eq 'owner'
      $had = @(Read-KitJsonFiles $dir | Where-Object { $Run -and $_.run -eq $Run -and -not $_.owner })
      if ($had.Count -and -not $own) { "REFUSED: run $Run had its debate ($($had[0].id)); 1 per run unless the owner asks (-Owner): ask A/B with decide ask"; exit 1 }
      $id = New-KitName debate "$Question" $dir -Cap 16; $f = Join-Path $dir "$id.json"
      Write-KitState $f ([ordered]@{ id = $id; run = $Run; agent = $Agent; item = $Item; question = $Question; options = $opts; trigger = $Why; owner = [bool]$own })
      "DEBATE $f"
    }
    'brief' {
      $d = & $read; $role = if ($Side -eq 'revy') { 'revy' } else { 'rechy' }
      $char = [regex]::Match("$(Get-Content (Join-Path $KitConf.Kit "agents/$role.md") -Raw -ErrorAction SilentlyContinue)",'(?ms)^\*\*Character:\*\*.*?(?=\r?\n\s*\r?\n)').Value -replace '\s*\r?\n\s*', ' '
      "DEBATE $($d.id) ($($d.trigger)), item $($d.item): $($d.question)"; @($d.options) | ForEach-Object { "  $_" }
      "You are $(if ($Side -eq 'revy') { 'revy, the summariser (no vote, no new option)' } else { "the advocate of option $Side, fresh this round" }). $char (Re-read it each round: it shapes how you argue, never a rule.)"
      'Read-only: code, docs, data, a check through crafty.ps1 check; no edits, no builds of your own; <= 250 words; evidence = file:line, a link, a test or a measurement.'
      $(switch ("$Side$Round") {
          { $_ -match '^[AB]0$' } { "ROUND 0 (blind: you have not seen the other case): argue option $Side only. Return {label, change (what a user sees), cost, risk, effort, evidence: []}." }
          { $_ -match '^[AB]1$' } { 'ROUND 1, the last: the other option''s round-0 JSON is in your prompt. Return {against}: the strongest point against it, evidence only (no rhetoric, no repeat of your case).' }
          'revy1' { 'SUMMARY: check each side''s evidence (open every file:line). Return {recommend: A|B, why: one line naming the deciding evidence, settleBy: one read-only check (a test, a query, a measurement) that would settle it, else empty}.' }
          'revy2' { 'ROUND 2 (only to settle it): run the settleBy check once. Return {recommend, why, test: "<command> -> <result line>"}. Hard stop.' }
          default { "debate brief: no part for -Side $Side -Round $Round (A|B 0-1, revy 1-2)"; exit 2 } })
    }
    'ask' {
      $d = & $read; $rows = @($d.rows); $v = $d.verdict
      if ($rows.Count -ne 2 -or "$($v.recommend)" -notmatch '^[AB]$') { "debate ask: $File needs rows (A, B) and verdict.recommend A|B (agents/rechy.md kind debate step 4)"; exit 2 }
      $cell = { param($s) ((@($s) -join ' · ') -replace '[|\r\n]+', ' / ').Trim() }
      $t = @("## Debate $($d.id) ($($d.trigger)): $($d.question)", '| Option | User-visible change | Cost | Risk | Effort | Evidence | Strongest point against |', '|---|---|---|---|---|---|---|') +
        @($rows | ForEach-Object { "| $($_.option): $(& $cell $_.label) | $(& $cell $_.change) | $(& $cell $_.cost) | $(& $cell $_.risk) | $(& $cell $_.effort) | $(& $cell $_.evidence) | $(& $cell $_.against) |" }) +
        "**revy recommends $($v.recommend):** $(& $cell $v.why)$(if ($v.test) { " · test: $(& $cell $v.test)" })"
      $md = $File -replace '\.json$', '.md'; Set-Content -LiteralPath $md ($t -join "`n") -Encoding utf8; $t
      $opt = { param($r) ("$($r.option): $($r.label) — $($r.change); cost $($r.cost); risk $($r.risk); effort $($r.effort); against: $($r.against)" -replace ',(?=\s*\w+\s*:)', ';') -replace '[\r\n]+', ' ' }
      Invoke-Decide ask -Run $d.run -Agent $d.agent -Item $d.item -Question "$($d.question) (debate table: $md)" -Options @($rows | ForEach-Object { & $opt $_ }) -Recommend $v.recommend -Context "two advocates and a judge compared both options ($($d.trigger)); the table has the evidence"
    }
  }
}
