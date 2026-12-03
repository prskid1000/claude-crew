#Requires -Version 7
# Usage: dot-sourced by lib.ps1 from adapters/. Exit codes: none here (Set-TrackerStatus throws on a refusal).
# process-gate: Test-KitProcessGate (devtools.py process_gate is the python twin). Kind process-gate: verbs = gate names
# (promote merge finish bugFix mrBody); built-ins testingDocs (promote here; devtools.py: merge, finish, mrBody) and reproRow (bugFix, devtools.py).
# process.gates.<gate>: unset = pass · builtin:<name> · a command line (payload JSON on stdin, exit 0 = pass, stdout = why).
# Sections: L7 steps · L42 docs · L56 gate · L146 process docs · L212 waits · L238 api budget · L264 deploy words
# ---- steps: step / policy switches (skills/bossy/steps.registry.json _readme; kitbag.py step_resolve: tests/steps-vectors.json)
$script:KitStepReg = try { (Get-Content -LiteralPath (Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'bossy/steps.registry.json') -Raw -ErrorAction Stop | ConvertFrom-Json).steps } catch { $null }
function Get-KitDot($O, [string]$Path) { foreach ($p in $Path -split '\.') { if ($null -eq $O) { return $null }; $O = Get-KitMember $O $p }; if ("$O" -eq '' -and $O -isnot [array]) { $null } else { , $O } }
function Resolve-KitStep([string]$Key, $Reg, $Conf, $Ctx) {
  $e = Get-KitMember $Reg $Key; if (-not $e) { return [pscustomobject]@{ value = $null; source = 'unregistered'; class = ''; refused = $false; replacement = '' } }
  $cls = if ($e.class) { "$($e.class)" } else { 'a' }; $val = $e.default; $src = 'default'; $refused = $false
  $num = { param($v) $v -is [int] -or $v -is [long] -or $v -is [double] -or $v -is [decimal] }
  $ok = { param($v) if ($null -eq $v) { return $false }
    if ($e.modes) { return ($v -isnot [bool] -and @($e.modes) -ccontains $v) }
    if ($e.type -eq 'number') { return ((& $num $v) -and ($null -eq $e.min -or $v -ge $e.min) -and ($null -eq $e.max -or $v -le $e.max)) }
    if ($e.type -eq 'boolean') { return $v -is [bool] }; $true }
  $org = Get-KitMember $Ctx org; $lock = Get-KitMember (Get-KitMember $org '_locks') $Key   # an org lock: later layers cannot override it
  $ly = @(@(@('org', $org), @('personal', (Get-KitMember $Ctx personal)), @('machine', $Conf)) | Where-Object { $null -ne $_[1] -and -not ($lock -and $_[0] -ne 'org') })
  foreach ($l in $ly) { $c = $l[1]
    if ($e.alias -and $null -ne ($av = Get-KitDot $c $e.alias)) {
      $mv = if ($e.aliasMap) { $mk = if ($av -is [string]) { $av } else { $av | ConvertTo-Json -Compress }; if ($(if ($e.aliasMap -is [Collections.IDictionary]) { $e.aliasMap.Contains($mk) } else { (Get-KitProps $e.aliasMap).Name -contains $mk })) { Get-KitMember $e.aliasMap $mk } else { Get-KitMember $e.aliasMap '*' } } else { $av }   # "*": any other value
      if (& $ok $mv) { $val = $mv; $src = "$($l[0]) alias $($e.alias)" } }
    if (& $ok ($cv = Get-KitDot $c $Key)) { $val = $cv; $src = $l[0] } }
  $by = { param($m, $x) for ($i = $ly.Count - 1; $i -ge 0; $i--) { $v = Get-KitMember (Get-KitMember (Get-KitDot $ly[$i][1] "steps.$m") $x) $Key; if ($null -ne $v) { return , $v } } }
  $kind = "$(Get-KitMember $Ctx kind)"
  if (-not $lock -and $kind -and (& $ok ($kv = & $by byKind $kind))) { $val = $kv; $src = "kind $kind" }
  $rl = Get-KitMember $Ctx repos; $rv = @(foreach ($r in @($rl | Where-Object { $_ -and -not $lock })) { $v = & $by byRepo "$r"; if (& $ok $v) { [pscustomobject]@{ r = "$r"; v = $v } } })
  if ($rv.Count) { $rank = { param($v) if ($e.modes) { [array]::IndexOf(@($e.modes), $v) } elseif ($e.strict -eq 'min') { [double]$v } elseif (& $num $v) { - [double]$v } else { 0 } }
    $best = $rv[0]; foreach ($x in $rv) { if ((& $rank $x.v) -lt (& $rank $best.v)) { $best = $x } }; $val = $best.v; $src = "repo $($best.r)" }
  $run = Get-KitMember $Ctx run
  if ($null -ne ($sv = Get-KitMember (Get-KitMember $run steps) $Key)) {
    if ($cls -eq 'c' -or $lock -or ($cls -eq 'b' -and -not (Get-KitMember $run stepsDecision)) -or -not (& $ok $sv)) { $refused = $true } else { $val = $sv; $src = 'run' } }
  if ($cls -eq 'c' -and "$val" -cne "$($e.default)") { $val = $e.default; $src = 'clamp (class c)' }
  if ($lock -and $src -like 'org*') { $src += " (locked: $lock)" }
  [pscustomobject]@{ value = $val; source = $src; class = $cls; refused = $refused; replacement = $(if ("$val" -ceq 'off' -and $e.off.say) { "$($e.off.say)" } else { '' }) }
}
# a setting's value for this kit; -Info: value, source, class, refused, replacement
function Get-KitStep([Parameter(Mandatory)][string]$Key, [string]$Kind = '', [string[]]$Repos = @(), $Run, [switch]$Info) {
  $r = Resolve-KitStep $Key $script:KitStepReg $__cfg @{ kind = $Kind; repos = $Repos; run = $Run; org = $__orgCfg; personal = $__personal }; if ($Info) { $r } else { $r.value }   # $__cfg: the resolved view (callers and tests set it); org _locks still hold
}
# ---- docs: the document engine renders a kind (skills/bossy/formats/<kind>.json) from the data code computed (kitbag.py doc batch);
# -Many @(@{ kind; data }, ...): the texts in order, one python process
function Format-KitDoc([string]$Kind, $Data, [object[]]$Many) {
  $jobs = if ($Many) { @($Many) } else { @(@{ kind = $Kind; data = $Data }) }
  $jf = Join-Path (Get-KitTemp) "kit-doc-$PID-$([guid]::NewGuid().ToString('N').Substring(0, 8)).json"; [IO.File]::WriteAllText($jf, (ConvertTo-Json -InputObject $jobs -Depth 20 -Compress))
  $lec = $global:LASTEXITCODE
  $ef = "$jf.err"
  try { $o = & (Get-Python) -X utf8 $KitCmd.kitbag doc batch --data $jf 2>$ef; $rc = $global:LASTEXITCODE } catch { $rc = 127; "$_" | Set-Content -LiteralPath $ef }
  finally { Remove-Item -LiteralPath $jf -Force -ErrorAction SilentlyContinue; $global:LASTEXITCODE = $lec }
  $why = "$(Get-Content -LiteralPath $ef -Raw -ErrorAction SilentlyContinue)".Trim(); Remove-Item -LiteralPath $ef -Force -ErrorAction SilentlyContinue
  if ($rc -or -not $o) { throw "doc $(@($jobs.kind) -join ','): kitbag.py doc batch exit ${rc}: $(@($why -split "`n")[-1])" }   # the python reason (no definition, a bad override)
  $txt = "$(@($o) -join '')" | ConvertFrom-Json -NoEnumerate
  if ($Many) { , [string[]]@($txt) } else { "$(@($txt)[0])" }
}
# ---- gate: process gates, a bounded stdin command
# steps.buildy.merge: auto (default: agents merge after review, CI, local loop) | mr-only (ROUTER "MR only": no agent merges)
function Test-KitMrOnly { "$(Get-KitStep 'steps.buildy.merge')" -eq 'mr-only' }
# held = mr-only, or holdMerge (devtools.py held): true = all, a repo or list (names, repoAliases, paths)
function Test-KitMergeHeld([string]$Repo) { if (Test-KitMrOnly) { return $true }; $h = Get-KitSetting 'holdMerge' $null; if ($h -is [bool]) { return $h }; $b = "/$Repo".ToLower()
  [bool]@($h | Where-Object { $a = "$(Get-KitMember $KitConf.RepoAliases "$_")"; $a = "/$(if ($a) { $a } else { $_ })".ToLower(); $a -ne '/' -and $b.EndsWith($a) }).Count }
# Invoke-HostVerb mr.merge under mr-only throws; only a deploy MR (deploy-merge.ps1 deployMr, a person's deploy word) passes,
# its branches read from the host, never from the caller (crafty.ps1 host strips deployMr); holdMerge alone: the owner's yes merges
function Assert-KitMergeAllowed([hashtable]$A) { $dm = $A.deployMr; $A.Remove('deployMr'); if (-not (Test-KitMrOnly)) { return }
  $g = if ($dm) { $q = @{ repo = $A.repo; n = $A.n }; if ($A.type) { $q.type = $A.type }; Invoke-HostVerb 'mr.get' $q -NoMemo }
  if (-not ($g -and (Test-KitDeployMr "$($A.repo)" "$($g.source_branch)" "$($g.target_branch)"))) { throw "githost: $($A.repo)!$($A.n) not merged: MR only (steps.buildy.merge), a person merges it" } }
# a command with text on stdin, bounded: { code; out; err }
function Invoke-KitStdinExe([string]$Exe, [string[]]$A, [string]$In, [Alias('TimeoutSeconds')][int]$TimeoutSec = 120) {
  $cmd = Get-Command $Exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $cmd) { return [pscustomobject]@{ code = 127; out = ''; err = "$Exe is not on PATH" } }
  $si = [Diagnostics.ProcessStartInfo]::new($cmd.Source); foreach ($x in @($A)) { $si.ArgumentList.Add([string]$x) }
  $si.RedirectStandardInput = $si.RedirectStandardOutput = $si.RedirectStandardError = $si.CreateNoWindow = $true; $si.UseShellExecute = $false
  $si.StandardOutputEncoding = $si.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
  $p = [Diagnostics.Process]::Start($si); $so = $p.StandardOutput.ReadToEndAsync(); $se = $p.StandardError.ReadToEndAsync()
  $w = [IO.StreamWriter]::new($p.StandardInput.BaseStream, [Text.UTF8Encoding]::new($false)); $w.Write($In); $w.Close()
  if (-not $p.WaitForExit($TimeoutSec * 1000)) { Stop-KitProcessTree $p; return [pscustomobject]@{ code = -1; out = ''; err = "$Exe timed out after $TimeoutSec s" } }
  $p.WaitForExit(); [pscustomobject]@{ code = $p.ExitCode; out = $so.Result.TrimEnd(); err = $se.Result.TrimEnd() }
}
# wt commit: repos[].commitStyle = the repo's own subject rule (its commitlint hook may only warn): '' or why it refuses (-ProseOk too)
function Test-KitCommitStyle([string]$Repo, [string]$Message) {
  $cs = "$(Get-RepoConf (Get-KitCheckoutName $Repo) 'commitStyle' '')"; $sj = ("$Message" -split '\r?\n')[0]
  if (-not $cs -or $Message -match '^(wip|chore\(wip\))[:(]') { return '' }
  try { if ($sj -notmatch $cs) { "subject '$sj' misses repos[].commitStyle '$cs' (-ProseOk does not pass it)" } } catch { "repos[].commitStyle '$cs' is no valid regex: fix kit.local.json" }
}
# wt commit: repos[].commitMarker = the text the repo's commit hook adds to a message (its CI fails a head without it): the commit's
# exit code, or 1 naming the miss right after the commit, before any push (owner 2026-11-26: 22 of 51 failed MR pipelines)
function Test-KitCommitMarker([string]$Repo, [string]$Dir, [int]$Code) {
  $mk = "$(Get-RepoConf (Get-KitCheckoutName $Repo) 'commitMarker' '')"; if ($Code -or -not $mk) { return $Code }
  if ("$(git -C $Dir log -1 --format=%B)".Contains($mk)) { return 0 }
  [Console]::Error.WriteLine("commit made, but its message lacks repos[].commitMarker '$mk': the repo's commit hook did not run or add it, and CI fails a head without it. Fix the hook setup (core.hooksPath, its _ folder and deps), then git -C $Dir commit --amend --no-edit (the hook runs again); never type the marker, never push this head")
  1
}
# agent commits: commit.env {NAME: value} into this process before git commit, so the repo's hooks see it (e.g. a strict-mode switch)
#   -> the earlier values: Restore-KitCommitEnv puts them back after the commit (nothing leaks into later builds or services)
#   plus commit.precommitStrict's variable = 1 while Get-KitPrecommitStrict says on
function Set-KitCommitEnv {
  $prev = @{}; $vars = [ordered]@{}; $ce = Get-KitSetting 'commit.env' $null; foreach ($p in @(if ($ce) { Get-KitProps $ce })) { $vars["$($p.Name)"] = "$($p.Value)" }
  $st = Get-KitPrecommitStrict; if ($st.on) { $vars[$st.var] = '1' }
  foreach ($n in $vars.Keys) { $prev[$n] = [Environment]::GetEnvironmentVariable($n); [Environment]::SetEnvironmentVariable($n, $vars[$n]) }; $prev
}
function Restore-KitCommitEnv([hashtable]$Prev) { foreach ($n in @($Prev.Keys)) { [Environment]::SetEnvironmentVariable($n, $Prev[$n]) } }
# commit.precommitStrict {on (default true), env (default PRECOMMIT_STRICT), needs [{tool, args (default --version; {kit} = the kit), install}]}: the repo
# hooks' strict switch, on only while every needed tool runs (a strict hook fails a commit on a missing tool); checked at health
# (-Refresh) and cached 6 h in cache/precommit-strict.json (kitbag_settings.py org_push reads it too) -> {on, var, missing [{tool, install, why}]}
function Get-KitPrecommitStrict([switch]$Refresh) {
  $cfg = Get-KitSetting 'commit.precommitStrict' $null; $want = -not ($cfg -and $false -eq (Get-KitMember $cfg 'on'))
  $var = "$(Get-KitMember $cfg 'env')"; if (-not $var) { $var = 'PRECOMMIT_STRICT' }
  $needs = Get-KitMember $cfg 'needs'; $needs = @($needs | Where-Object { $_ })   # assigned first: Get-KitMember returns a list as one object
  $key = "$want|$var|$(ConvertTo-Json @($needs) -Compress -Depth 4)"
  $cf = Join-Path (Get-KitPath cache -Create) 'precommit-strict.json'; $c = try { Get-Content -LiteralPath $cf -Raw -ErrorAction Stop | ConvertFrom-Json } catch { $null }
  if (-not $Refresh -and $c -and $c.key -eq $key -and $c.ticks -and ([DateTime]::UtcNow.Ticks - [long]$c.ticks) / 36e9 -lt 6) { $miss = @($c.missing | Where-Object { $_ }) } else {
    $miss = @(foreach ($n in $needs) { $t = "$(Get-KitMember $n 'tool')"; if (-not $t) { continue }; $na = Get-KitMember $n 'args'; $na = @($na | Where-Object { $null -ne $_ } | ForEach-Object { "$_".Replace('{kit}', $KitConf.Kit) }); if (-not $na.Count) { $na = @('--version') }
      $r = Invoke-KitExe $t $na 60; if ($r.code) { [pscustomobject]@{ tool = $t; install = "$(Get-KitMember $n 'install')"; why = (("$($r.err) $($r.out)".Trim() -split "`r?`n")[0]) } } })
    Write-KitAtomic $cf (@{ key = $key; ticks = [DateTime]::UtcNow.Ticks; on = ($want -and -not $miss.Count); var = $var; missing = $miss } | ConvertTo-Json -Compress -Depth 4) }
  [pscustomobject]@{ on = ($want -and -not $miss.Count); var = $var; missing = $miss; want = $want }
}
function Get-KitPrecommitStrictLine([switch]$Refresh) {   # '' or the one ACT text: health and supervise
  $st = Get-KitPrecommitStrict -Refresh:$Refresh; if (-not ($st.want -and $st.missing.Count)) { return '' }
  "PRECOMMIT-STRICT off: $(@($st.missing | ForEach-Object { "$($_.tool) does not run ($($_.why)); install: $($_.install)" }) -join ' · '): agent commits run the repo hooks without $($st.var)=1 until it runs (health re-checks)"
}
function Get-KitHealthLinesPrecommitStrict { if ($l = Get-KitPrecommitStrictLine -Refresh) { "ACT $l" } }
function Get-KitSuperviseFlagsPrecommitStrict([switch]$AutoFix) { if ($l = Get-KitPrecommitStrictLine) { [pscustomobject]@{ level = 'ACT'; what = $l; action = 'the owner installs the tool(s) named; the next health turns strict on (commit.precommitStrict)' } } }
# -> { ok; why; how }: how = none | builtin:<name> | the command
# steps.policy.<gate> (steps.registry.json): block (default) | warn (a failure passes, why starts WARN) | off (not run)
function Test-KitProcessGate([Parameter(Mandatory)][ValidateSet('promote', 'merge', 'finish', 'bugFix', 'mrBody')][string]$Gate, [hashtable]$Payload = @{}) {
  $pol = Get-KitStep "steps.policy.$Gate"; if ($pol -eq 'off') { return [pscustomobject]@{ ok = $true; why = "steps.policy.$Gate off"; how = 'off' } }
  $r = Test-KitProcessGateRun $Gate $Payload; if (-not $r.ok -and $pol -eq 'warn') { $r.ok = $true; $r.why = "WARN (steps.policy.$Gate warn): $($r.why)" }; $r
}
function Test-KitProcessGateRun([string]$Gate, [hashtable]$Payload) {
  $how = "$(Get-KitSetting "process.gates.$Gate" '')".Trim(); $res = { param($ok, $why) [pscustomobject]@{ ok = [bool]$ok; why = "$why".Trim(); how = $(if ($how) { $how } else { 'none' }) } }
  if (-not $how) { return & $res $true '' }
  if ($how -match '^builtin:(?<n>[\w-]+)$') {
    $ad = $KitAdapters['process-gate'][$Matches.n]
    if (-not ($ad -and $ad.ContainsKey($Gate))) { return & $res $false "process.gates.$Gate = $how`: no such built-in for this gate in pwsh (built-ins: docs/reference/adapters.md process-gate)" }
    $r = & $ad[$Gate] $Payload $Gate; return & $res $r.ok $r.why
  }
  $t = @(Split-KitCommand $how @{}); $p = @{} + $Payload; $p.gate = $Gate
  $r = Invoke-KitStdinExe $t[0] @($t | Select-Object -Skip 1) (ConvertTo-Json -InputObject $p -Depth 8 -Compress)
  & $res ($r.code -eq 0) $(if ("$($r.out)".Trim() -or $r.code -eq 0) { $r.out } else { "process.gates.$Gate hook exit $($r.code): $($r.err)" })
}
Register-KitAdapter 'process-gate' 'testingDocs' @{
  promote = { param($a) if ($KitConf.TrackerType -eq 'none' -and $env:KIT_DOC_GATE -ne '1') { return @{ ok = $true } }   # no tracker: nothing to read (KIT_DOC_GATE=1: tests)
    $l = Test-KitTaskDocLink "$($a.task)"; $need = (@(Get-KitProcessDocs | Where-Object required | ForEach-Object { "'$($_.label):'" }) -join ' and ')
    @{ ok = $l -eq $true; why = $(if ($null -eq $l) { "task id not readable: $($a.task) (a kit key or a wrong id? pass the tracker's native id)" } elseif ($l -ne $true) { "its description lacks $need links (devtools.py finish writes them)" }) } }
}
# ---- process docs: testing docs (process.docs, else vocab.json), bug-run args, QA run gaps
function Get-KitProcessDocs {   # process.docs (an empty list = none), else vocab.json docs; required defaults to true
  $d = if ($__cfg -and $__cfg.process -and (Get-KitProps $__cfg.process).Name -contains 'docs') { $__cfg.process.docs } else { $script:KitVocab.docs }
  @(foreach ($x in @($d)) { if ($x.key -and $x.label) { [pscustomobject]@{ key = "$($x.key)"; label = "$($x.label)"; mrLabel = $(if ($x.mrLabel) { "$($x.mrLabel)" } else { "$($x.label)" })
          linkRx = $(if ($x.linkRx) { "$($x.linkRx)" } else { [regex]::Escape("$($x.label)") }); headerRx = "$($x.headerRx)"; required = $x.required -ne $false } } })
}
function Get-KitDocLabelRx { $l = @(Get-KitProcessDocs | ForEach-Object { [regex]::Escape($_.label) }); if ($l.Count) { "(?i)^\W{0,3}(?:$($l -join '|'))\W{0,3}:" } else { '' } }
# every required doc linked in the task description: $true / $false / $null (unread = unknown, never "no doc")
function Test-KitTaskDocLink([string]$Task) {
  try { $tt = Get-TrackerTask $Task } catch { return $null }
  if (-not $tt -or -not $tt.name) { return $null }
  $d = [string]$tt.description
  -not @(Get-KitProcessDocs | Where-Object required | Where-Object { $d -notmatch "(?im)^\W{0,3}$([regex]::Escape($_.label))\W{0,3}:[ \t*_]*[^\s*_]" }).Count   # an empty bold label is no link
}
# this request's mandate only (a stored one is older words); the models.build tier unless -Complex
function Get-BugWfArgs($Brief, $RunName, $Agent, $Items, $Area, [string[]]$Mandate, [bool]$Complex, $KitDir) {
  if (-not $Mandate) { Write-Warning "no -Mandate: replace the placeholder with the owner's words of this request (agents drop items for later chat messages without them)" }
  $a = [ordered]@{ id = $Agent; items = $Items; area = $Area.Substring(0, [math]::Min(160, $Area.Length)) }; if ($Complex) { $a.complex = $true }
  [ordered]@{ brief = $Brief; run = $RunName; mode = 'bugfix'; kitDir = ($KitDir -replace '\\', '/'); mandate = @(if ($Mandate) { $Mandate } else { "<the owner's words of this request, verbatim>" }); agents = @($a) }
}
# finalize writes <run>/<item>/report.md per tested item (none at the run root)
function Get-KitQaRunGap([string]$RunDir) {
  $items = @(Get-ChildItem -LiteralPath $RunDir -Directory -ErrorAction SilentlyContinue | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'results.json') })
  if (-not $items.Count) { return ', no item tested' }
  $miss = @($items | Where-Object { -not (Test-Path -LiteralPath (Join-Path $_.FullName 'report.md')) } | ForEach-Object Name)
  if ($miss.Count) { ", no report: $($miss -join ', ')" } else { '' }
}
# QA parents index (owner decision 2026-11-18): the tracker parent of every QA run of the last 30 days, written at finalize (and by
# supervise from recent runs), read per beat instead of every run.json: { <parent>: { at: last run, seen: last tracker view } }
function Update-KitQaParents([scriptblock]$Change) {
  $qf = Join-Path (Get-KitPath cache -Create) 'qa-parents.json'
  Invoke-KitLocked $qf { $q = try { Get-Content -ErrorAction Stop -LiteralPath $qf -Raw | ConvertFrom-Json -AsHashtable } catch { $null }; if (-not $q) { $q = @{} }
    & $Change $q
    $qKeep = [double](Get-KitParam 'qa.parentsKeepDays'); foreach ($qk in @($q.Keys)) { if (([datetime]::Now - [datetime]$q[$qk].at).TotalDays -gt $qKeep) { $q.Remove($qk) } }   # older runs: out of the window
    Write-KitAtomic $qf ($q | ConvertTo-Json -Depth 4 -Compress); $q }
}
function Add-KitQaParent([string]$Parent, [datetime]$At = [datetime]::Now) {
  if ($Parent) { $null = Update-KitQaParents { param($q) $o = $q[$Parent]; if (-not $o -or [datetime]$o.at -lt $At) { $q[$Parent] = @{ at = (Get-KitStamp stored $At); seen = $o.seen } } } }
}
# qa-runs/<run>/run.json or <run>/<code>/finalize.json at their fixed depth (a -Recurse walk listed every evidence file and
# matched scripts/run.json and round*/finalize.json copies); -SinceDays: written within that many days
function Get-KitQaRunFiles([ValidateSet('run.json', 'finalize.json')][string]$Name, [double]$SinceDays) {
  $root = Get-KitPath qa-runs; if (-not [IO.Directory]::Exists($root)) { return }
  $since = if ($SinceDays) { [datetime]::Now.AddDays(-$SinceDays) } else { [datetime]::MinValue }
  foreach ($rd in [IO.DirectoryInfo]::new($root).EnumerateDirectories()) {
    $dirs = if ($Name -eq 'run.json') { @($rd) } else { @(try { $rd.EnumerateDirectories() } catch { }) }
    foreach ($d in $dirs) { $f = [IO.FileInfo]::new((Join-Path $d.FullName $Name)); if ($f.Exists -and $f.LastWriteTime -gt $since) { $f } }
  }
}
# supervise "QA bug tasks": the beat's QA parents (run.json of 7 days; a 7-day parent each beat, an older one every 6 h, owner
# 2026-11-18) and their tracker views started with the sweep (2-3 s each, read in the section); $script:KitQaBugs
function Start-KitSupervisePrefetchQaBugs {
  $now = Get-Date; $qRecent = [double](Get-KitParam 'qa.bugsRecentDays'); $qOlder = [double](Get-KitParam 'qa.bugsOlderHours')
  $recent = @(foreach ($rf in @(Get-KitQaRunFiles run.json -SinceDays $qRecent)) { try { [pscustomobject]@{ dir = $rf.Directory; j = ([IO.File]::ReadAllText($rf.FullName) | ConvertFrom-Json) } } catch {} })
  $idx = Update-KitQaParents { param($q) foreach ($qr in $recent) { $qp = [string]$qr.j.tracker.parent; $qt = $qr.dir.LastWriteTime
      if ($qp -and (-not $q[$qp] -or [datetime]$q[$qp].at -lt $qt)) { $q[$qp] = @{ at = (Get-KitStamp stored $qt); seen = $q[$qp].seen } } } }
  $parents = @($idx.Keys | Where-Object { $qo = $idx[$_]; ($now - [datetime]$qo.at).TotalDays -le $qRecent -or -not $qo.seen -or ($now - [datetime]$qo.seen).TotalHours -ge $qOlder })
  $views = @{}; foreach ($qp in $parents) { $views[$qp] = try { Start-KitExe 'pwsh' @('-NoProfile', '-NonInteractive', '-File', $KitCmd.dev, 'tracker', 'view', $qp) } catch { $null } }
  $script:KitQaBugs = [pscustomobject]@{ recent = $recent; parents = $parents; views = $views }
}
# a prefetched parent's subtasks; a failed child: viewed inline; a timed-out one: none this beat (the next beat asks again)
function Get-KitQaBugSubtasks([string]$Parent, [double]$WaitSec = 20) {
  $v = if ($script:KitQaBugs) { $script:KitQaBugs.views[$Parent] }
  if ($v) { $r = Receive-KitExe $v $WaitSec; if ($r.timedOut) { return @() }; if (-not $r.code) { try { return @(($r.out | ConvertFrom-Json).subtasks) } catch { } } }
  try { @((Get-TrackerTask $Parent).subtasks) } catch { @() }
}
# ---- waits: poll backoff, file-change wake, kit log start, the memory floor
# the memory gate's floor (crafty gate, pokey seat capacity)
function Get-KitKeepFreeGB {
  if ($env:CLAUDE_GATE_KEEP_FREE_GB) { return [double]$env:CLAUDE_GATE_KEEP_FREE_GB }
  [double](Get-KitSetting 'gate.keepFreeGB' ([math]::Max(6, [math]::Round((Get-SysMem).TotalGB * 0.15))))
}
# a poll's wait: -Seen unchanged since the last round doubles it up to poll.maxSec, a change resets it to -Base; never past -End
function Wait-KitBackoff([hashtable]$State, [string]$Seen, [double]$Base, [datetime]$End) {
  if ($State.wait -and $Seen -cne $State.seen) { if ($State.since) { try { Add-KitParamObs 'poll.maxSec' ((Get-Date) - $State.since).TotalSeconds } catch {} }; $State.since = Get-Date }   # time between the changes it waits for
  elseif (-not $State.since) { $State.since = Get-Date }
  $State.wait = if ($Seen -cne $State.seen -or -not $State.wait) { $Base } else { [math]::Min([double](Get-KitParam 'poll.maxSec'), 2 * $State.wait) }; $State.seen = $Seen
  Start-Sleep -Seconds ([int][math]::Max(1.0, [math]::Min($State.wait, ($End - (Get-Date)).TotalSeconds + 1)))
}
# sleep up to -Seconds; a write to -File after the first 2 s ends it early (a loop's idle tick that a request wakes)
function Wait-KitFileChange([string]$File, [int]$Seconds) {
  $t0 = [IO.File]::GetLastWriteTimeUtc($File); for ($i = 0; $i -lt $Seconds; $i++) { Start-Sleep 1; if ($i -ge 2 -and [IO.File]::GetLastWriteTimeUtc($File) -ne $t0) { return } }
}
# Read-KitLog: rows append in time order ({"at":"<time>" first), so a binary search skips the older ones unparsed (a day's files
# parsed whole: ~0.8 s a call) -> the non-empty lines from 30 min before -Since on (slack for late rows; an unreadable time = late)
function Get-KitLogLines([string]$File, [datetime]$Since) {
  $Lines = "$(Get-Content -LiteralPath $File -Raw)" -split '\r?\n'
  $lo = 0; $hi = $Lines.Count; $atv = [datetimeoffset]::MinValue; $Cut = if ($Since.Year -gt 1) { $Since.AddMinutes(-[double](Get-KitParam 'log.sinceSlackMinutes')) } else { $Since }
  while ($lo -lt $hi) { $mid = [int][math]::Floor(($lo + $hi) / 2); $l = $Lines[$mid]
    if ($l.StartsWith('{"at":"') -and ($q = $l.IndexOf('"', 7)) -gt 7 -and [datetimeoffset]::TryParse($l.Substring(7, $q - 7), [ref]$atv) -and $atv.LocalDateTime -lt $Cut) { $lo = $mid + 1 } else { $hi = $mid } }
  for ($i = $lo; $i -lt $Lines.Count; $i++) { if ($Lines[$i]) { $Lines[$i] } }
}
# ---- api budget: host / ci / tracker calls of one supervise beat (KIT_API_LEDGER, inherited by its children): "<kind> <verb> <caller>"
function Add-KitApiCall([string]$Kind, [string]$Verb) {   # from lib.ps1 Invoke-KitAdapter
  # url / mr.url only format a string in every adapter (no request): 93-98 Get-TrackerUrl "calls" a beat were the WATCH (K93)
  if ($Kind -notin 'git-host', 'ci', 'tracker' -or $Verb -in 'url', 'mr.url') { return }
  # the caller past the wrappers (a lock, a memo, a bounded child, a hook): else every inline call reads as Invoke-KitLocked
  $fr = @(Get-PSCallStack | Select-Object -Skip 1 | Where-Object { $_.FunctionName -notmatch '^(Add-KitApiCall|Invoke-KitAdapter|Invoke-HostVerb|__TrA|<ScriptBlock>.*|Invoke-KitLocked|Get-KitMemo|Invoke-Bounded|Invoke-KitHooks|Invoke-KitSweepCall)$' })[0]
  $who = if ($fr) { "$(if ($fr.ScriptName) { Split-Path $fr.ScriptName -Leaf }):$($fr.FunctionName)" } else { 'script' }
  # shared append: parallel children each write their line (AppendAllText shares read only: a collision dropped the count)
  try { $fs = [IO.File]::Open($env:KIT_API_LEDGER, 'Append', 'Write', 'ReadWrite'); try { $b = [Text.Encoding]::UTF8.GetBytes("$Kind $Verb $who`n"); $fs.Write($b, 0, $b.Length) } finally { $fs.Dispose() } } catch {}   # never fails a call
}
# a supervise beat: an empty ledger (a cut beat's lines are never the next one's) and a name for its shared host answers (K93: pokey
# deployed-checks.ps1 Get-BeatShared); a cut beat's answers go after an hour -> the ledger path
function Start-KitApiBeat {
  $ld = Join-Path (Get-KitPath cache -Create) 'supervise-api.txt'; Remove-Item -LiteralPath $ld -Force -ErrorAction SilentlyContinue; $env:KIT_API_LEDGER = $ld; $env:KIT_API_BEAT = "$PID-$([DateTime]::UtcNow.Ticks)"
  Get-ChildItem (Join-Path (Get-KitPath cache) 'api-memo') -Directory -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -lt (Get-Date).AddHours(-1) } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue   # walk-ok: beat folders, one level
  $ld
}
# the beat's calls: over supervise.apiCallsPerBeat -> one WATCH naming the top 3 callers; the ledger starts empty for the next beat
function Get-KitApiBeatFlag([string]$Ledger) {
  $calls = @(Get-Content -LiteralPath $Ledger -ErrorAction SilentlyContinue | Where-Object { $_ }); Remove-Item -LiteralPath $Ledger -Force -ErrorAction SilentlyContinue
  if ($env:KIT_API_BEAT) { Remove-Item -LiteralPath (Join-Path (Get-KitPath cache) "api-memo/$env:KIT_API_BEAT") -Recurse -Force -ErrorAction SilentlyContinue; Remove-Item Env:KIT_API_BEAT }   # walk-ok: one beat's folder
  try { Add-KitParamObs 'supervise.apiCallsPerBeat' $calls.Count } catch {}   # one beat's adapter calls
  $cap = [double](Get-KitParam 'supervise.apiCallsPerBeat'); if ($calls.Count -le $cap) { return }
  $top = @($calls | Group-Object { ($_ -split ' ', 3)[2] } | Sort-Object Count -Descending | Select-Object -First 3 | ForEach-Object { "$($_.Name) $($_.Count)" })
  [pscustomobject]@{ level = 'WATCH'; what = "API budget: $($calls.Count) host / tracker adapter verbs this beat (supervise.apiCallsPerBeat $cap): $($top -join ', ')"; action = 'Cache or back off the top caller (kitty kind fix); raise the cap in kit.local.json only for a real need.' }
}
# ---- deploy words: single use, pins (decide check, deploy holds / merge / run / schedule)
# single-use words (owner 2026-11-25): a used event (decisions log) or usedAt on its record ends it; id -> the agent that used it
function Get-KitUsedWords([datetime]$Since = [datetime]'2000-01-01') {
  $u = @{}
  foreach ($l in @(Read-KitLog decisions-log $Since | Where-Object { $_.event -eq 'used' -and $_.id })) { $u["$($l.id)"] = "$($l.usedBy)" }
  foreach ($f in @(Read-KitJsonFiles (Get-KitPath decisions) | Where-Object { $_.usedAt -and $_.id })) { $u["$($f.id)"] = "$($f.usedBy)" }
  $u
}
# an MR ref, URL or group/repo!n -> repo!n (bossy.ps1 ConvertTo-MrRef when loaded)
function ConvertTo-KitPinRef([string]$R) { if (Get-Command ConvertTo-MrRef -ErrorAction SilentlyContinue) { ConvertTo-MrRef $R } else { $R.Trim() -replace '^[\w./-]+/(?=[\w.-]+!\d+$)' } }
# a word's pin: commit (-Commit, "pinned at / commit <sha>"), MRs (-Mrs, refs in a yes); per clause (; , but) refs after "except /
# without / not" or before "not included / excluded" are out; full: deploys.md "Full"
function Get-KitDeployWordPin($D) {
  $ans = "$($D.answer)"; $sha = "$($D.commit)".Trim().ToLowerInvariant(); $rx = '(?:https?://\S+?/-/merge_requests/\d+|https?://\S+?/pull/\d+|[\w./-]*![0-9]+)'
  if (-not $sha -and $ans -match '(?i)\b(?:pinned\s+(?:at|to)|pin|commit|sha|head)\s+((?=[0-9a-f]*\d)[0-9a-f]{7,40})\b') { $sha = $Matches[1].ToLowerInvariant() }
  $in = @(@($D.mrs) | Where-Object { $_ } | ForEach-Object { ConvertTo-KitPinRef "$_" }); $out = @()
  $refsOf = { param($s) @([regex]::Matches($s, $rx) | ForEach-Object { ConvertTo-KitPinRef $_.Value }) }
  foreach ($cl in @($ans -split '[;\r\n,]|\bbut\b')) { if (-not (& $refsOf $cl).Count) { continue }
    $ng = [regex]::Match($cl, '(?i)\b(not included|excluded?|left out|skipped|excluding|except|without|leave out|skip|do not deploy|not)\b(?!\s+(wait|urgent|now)\b)')
    if (-not $ng.Success) { $in += & $refsOf $cl }
    elseif ($ng.Value -match '(?i)^(not included|excluded?|left out|skipped)$') { $out += & $refsOf $cl }
    else { $in += & $refsOf $cl.Substring(0, $ng.Index); $out += & $refsOf $cl.Substring($ng.Index) } }
  $pd = [bool]($sha -or $in.Count -or $out.Count)
  [pscustomobject]@{ commit = $sha; mrs = @($in | Select-Object -Unique); not = @($out | Select-Object -Unique); pinned = $pd; full = (-not $pd -and $ans -match '(?i)^\W*(yes\W+)?(deploy\s+\S+\s+)?full\W*$|\bfull\s+deploy' -and $ans -notmatch '(?i)\b(not|no|never|don''?t|without|skip|except)\b(\W+\w+){0,3}?\W+full\b') }
}
# decide watch: the coordinator's push (Monitor, <= 30 min, re-armed): a line per new blocking ask / ENV-FIX at once; on start the
# last 30 min's (a re-arm gap); other harnesses: the sweep's ACT
function Watch-KitDecisions([string]$Dir, [double]$MaxMinutes) {
  $until = (Get-Date).AddMinutes([math]::Min($MaxMinutes, 29)); $seen = @{}; $from = (Get-Date).AddMinutes(-30)
  while ($true) {
    foreach ($f in @(Get-ChildItem $Dir -Filter '*.json' -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $from -and -not $seen[$_.Name] })) {
      $d = try { [IO.File]::ReadAllText($f.FullName) | ConvertFrom-Json } catch { $null }
      if (-not $d) { continue }; $seen[$f.Name] = 1   # a half-written file: next round
      if ($d.status -ne 'pending' -or ($d.kind -ne 'envfix' -and $d.blocking -eq $false)) { continue }
      if ($d.kind -eq 'envfix') { "ACT ENV-FIX $($d.id) ($($d.run)/$($d.agent), item $($d.item)): $($d.question) -> fix it, then decide answer -Id $($d.id) -By coordinator -Answer 'done: <what>'" }
      else { "ACT DECISION $($d.id) ($($d.run)/$($d.agent), item $($d.item)): $($d.question) -> ONE AskUserQuestion from decide list -Ask -Json, then decide answer per pick" }
    }
    if ((Get-Date) -ge $until) { return }
    Wait-KitPoll 5   # poll-ok: one local folder listing
  }
}
# decide check: an ask's list item ('scope-java!1,web!2', dec-scope-11): its entries, the '<gate>-' prefix off (.list), and their MR refs (.refs)
function Get-KitRecList($D) {
  $l = @(("$($D.item)" -replace "^$([regex]::Escape("$($D.gate)"))-", '') -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
  [pscustomobject]@{ list = $l; refs = @($l | Where-Object { $_ -match '!\d+$' } | ForEach-Object { ConvertTo-MrRef $_ }) }
}
# decide check -Gate deploy -Mrs without -Item: an env word (no MRs) serves only with -Item <env>: the NO-WORD hint, else nothing
function Get-KitEnvWordHint($Answered, [datetime]$Since) {
  $ew = @($Answered | Where-Object { $_.gate -eq 'deploy' -and -not @($_.mrs).Count -and $_.item -and [datetime]$_.answeredAt -ge $Since })
  if ($ew.Count) { "env word $(@($ew | ForEach-Object { "$($_.id) (deploy $($_.item))" }) -join ', '): add -Item <env>" }
}
# decide check: why a found word does not serve (used, or asked MRs / commit outside its pin), else $null; -Commit = the pin (7+
# prefix); an older commit: deploy merge -Commit checks ancestry
function Get-KitWordBlock($D, [string[]]$WantMrs, [string]$Commit, [datetime]$Since, [string]$Agent) {
  $ub = (Get-KitUsedWords $Since)["$($D.id)"]; if ($D.usedAt -and -not $ub) { $ub = "$($D.usedBy)" }   # used: its deploy agent only, by name (never unknown / guard), live on the board (2026-11-25)
  $own = $Agent -and $Agent -notin 'unknown', 'guard' -and $ub -eq $Agent -and @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { "$($_.agent)" -eq $Agent -and $_.status -ne 'left' }).Count
  if (($D.usedAt -or $null -ne $ub) -and -not $own) { return "$($D.id) already used$(if ($D.usedAt) { " by $($D.usedBy) at $($D.usedAt)" })" }
  $pn = Get-KitDeployWordPin $D; $po = @($WantMrs | Where-Object { -not (Test-KitDeployPinCovers $pn $_) }); $c = "$Commit".ToLowerInvariant()
  if ($po.Count -or ($c -and $pn.commit -and ($c.Length -lt 7 -or -not ($c.StartsWith($pn.commit, [StringComparison]::Ordinal) -or $pn.commit.StartsWith($c, [StringComparison]::Ordinal))))) { "$($D.id) pinned ($(@(@($pn.commit) + @($pn.mrs) | Where-Object { $_ }) -join ', ')), not $(@(@($po) + @($Commit) | Where-Object { $_ }) -join ', ')" }
}
# the WORD line's pin part
function Format-KitWordPin($D) { $pn = Get-KitDeployWordPin $D; if ($pn.pinned) { " | pin: $(@(@($pn.commit) + @($pn.mrs) | Where-Object { $_ }) -join ', ')$(if (@($pn.not).Count) { "; not $(@($pn.not) -join ', ')" }) only" } elseif ($pn.full) { ' | mode: full' } }
# an MR in a pin's lists ("!12" matches any repo's !12); a commit pin: deploy merge checks it
function Test-KitDeployPinCovers($Pin, [string]$Mr) {
  $cn = { param($x) if (Get-Command Get-CanonMr -ErrorAction SilentlyContinue) { Get-CanonMr $x } else { $x } }   # adapters/deploys.ps1: repo aliases
  $m = & $cn (ConvertTo-KitPinRef $Mr); $hit = { param($r) $c = & $cn "$r"; $c -eq $m -or ($c -like '!*' -and $m -like "*$c") }
  if (@($Pin.not | Where-Object { & $hit $_ }).Count) { return $false }
  -not @($Pin.mrs).Count -or [bool]@($Pin.mrs | Where-Object { & $hit $_ }).Count
}
