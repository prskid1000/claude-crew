<#
Kit library (config, paths, OS, tracker + git-host adapters). Usage (pwsh 7): dot-source: . (Join-Path <kit> 'skills/crafty/lib.ps1')
Functions only, silent. Exit codes: none. Out: $KitConf, $KitCmd, Get-KitPath, Get-KitSetting, tracker, Invoke-HostVerb.
Sections: L12 paths · L97 state · L178 config · L309 OS · L532 leases · L994 status · L1190 tracker · L1527 prior ·
  L1546 ask bugs · L1753 git-host · L1958 kitlog · L2070 params · L2346 entry-scripts
#>
#Requires -Version 7
try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch { }   # stdout and child output UTF-8 (· → £ é), never the OEM code page
$env:GIT_OPTIONAL_LOCKS = '0'   # probes never rewrite the index; no gc per fetch / commit (pool -Sync)
$PSDefaultParameterValues['ConvertFrom-Json:DateKind'] = 'Local'   # ...Z times read as local (board hours, beat ages)
if (-not $env:GIT_CONFIG_COUNT) { $env:GIT_CONFIG_COUNT = 1; $env:GIT_CONFIG_KEY_0 = 'maintenance.auto'; $env:GIT_CONFIG_VALUE_0 = 'false' }
# ---- paths: kit.example.json _paths
$script:KitRoot = Split-Path (Split-Path $PSScriptRoot)
$script:KitExample = Get-Content (Join-Path $PSScriptRoot 'kit.example.json') -Raw | ConvertFrom-Json; $script:KitPathMap = $script:KitExample._paths
$script:KitVocab = try { Get-Content (Join-Path $PSScriptRoot 'vocab.json') -Raw -ErrorAction Stop | ConvertFrom-Json } catch { $null }   # statuses, tracker vendors, docs (devtools.py reads it too)
# an old numbered run id: its record gives the title; a word id is its own
$script:KitRunIdRx = '^[a-z]+(?:-[a-z]+)*-(?:\d{8}-\d{2,}|\d{4,})$'
# pwsh 7 logs a suspicious script's text (event 4104) each load: no "sbLog" words, no $o.$name (lint SBLOG): use these two
function Get-KitProps($InputObject) { if ($null -ne $InputObject) { $InputObject.PSObject.Members.Match('*', [System.Management.Automation.PSMemberTypes]'AliasProperty,CodeProperty,Property,NoteProperty,ScriptProperty,InferredProperty') } }
function Get-KitMember($InputObject, [string]$Name) {   # = $InputObject.$Name (keys, members, enumeration one level flat)
  if ($InputObject -is [System.Collections.IDictionary] -and $InputObject.Contains($Name)) { return , $InputObject[$Name] }
  if ($null -eq $InputObject) { return , $null }
  $m = $InputObject.PSObject.Members[$Name]; if ($m) { return , $m.Value }
  if ($InputObject -is [System.Collections.IEnumerable] -and $InputObject -isnot [string] -and $InputObject -isnot [System.Collections.IDictionary]) { $all = @(foreach ($item in $InputObject) { $v = Get-KitMember $item $Name; $v }); if ($all.Count -eq 1) { return , $all[0] }; if ($all.Count) { return , $all } }
  , $null
}
function Set-KitMember($InputObject, [string]$Name, $Value) {   # = $InputObject.$Name = $Value
  if ($InputObject -is [System.Collections.IDictionary]) { $InputObject[$Name] = $Value } else { $InputObject.PSObject.Members[$Name].Value = $Value }
}
# FNV-1a of the UTF-16 chars: the workflows' fnv() (launch -Self args, local run jobs)
function Get-KitFnv([string]$s) { [uint64]$h = 2166136261; foreach ($c in $s.ToCharArray()) { $h = (($h -bxor [uint64][int]$c) * 16777619) % 4294967296 }; ([uint32]$h).ToString('x8') }
function Get-KitHash([string]$Text, [ValidateSet('MD5', 'SHA1', 'SHA256')][string]$Algorithm = 'SHA256') { & (Join-Path $script:KitLibDir 'flagged.ps1') hash -Text $Text -Algorithm $Algorithm }   # upper hex of the UTF-8 bytes
$script:KitLibDir = $PSScriptRoot
# relative CLAUDE_RUNTIME: to the kit; starting with the kit's folder name: to the workspace
function Get-KitRuntime { $rt = if ($env:CLAUDE_RUNTIME) { if ([IO.Path]::IsPathRooted($env:CLAUDE_RUNTIME) -or -not $script:KitRoot) { $env:CLAUDE_RUNTIME } elseif (($env:CLAUDE_RUNTIME -split '[\\/]')[0] -eq (Split-Path $script:KitRoot -Leaf)) { Join-Path (Split-Path $script:KitRoot) $env:CLAUDE_RUNTIME } else { Join-Path $script:KitRoot $env:CLAUDE_RUNTIME } } elseif ($script:KitRoot -and $script:KitRoot -notin '/', '\') { Join-Path $script:KitRoot $script:KitPathMap.runtimeDir }; if (-not $rt -or $rt -in '/', '\') { throw "Get-KitRuntime: bad runtime '$rt'" }; $rt }
function Get-KitPath([Parameter(Mandatory)][string]$Name, [switch]$Create) {
  $m = $script:KitPathMap
  if ($Name -eq 'runtime') { $p = Get-KitRuntime; $dir = $true }
  elseif ((Get-KitProps $m.runtime).Name -contains $Name) { $rel = [string](Get-KitMember $m.runtime $Name); $p = Join-Path (Get-KitRuntime) $rel.TrimEnd('/'); $dir = $rel.EndsWith('/') }
  elseif ((Get-KitProps $m.durable).Name -contains $Name) { if (-not $script:KitRoot -or $script:KitRoot -in '/', '\') { throw 'Get-KitPath: bad KitRoot' }; $rel = [string](Get-KitMember $m.durable $Name); $p = Join-Path (Join-Path $script:KitRoot $m.stateDir) $rel.TrimEnd('/'); $dir = $rel.EndsWith('/') }
  else { throw "Get-KitPath: unknown name '$Name' (see skills/crafty/kit.example.json _paths)" }
  if (-not $p -or $p -in '/', '\' -or $p -match '^[A-Za-z]:[\\/]?$') { throw "Get-KitPath: root '$p'" }
  if ($Create) { New-Item -ItemType Directory -Force $(if ($dir) { $p } else { Split-Path $p }) | Out-Null }
  $p
}
# <file>.lock is kept: held = byte 0 locked (kitbag.py locked() too), freed by the OS on the holder's death; macOS:
# CreateNew + delete, stale after 2 min. -> the stream, or $null (held)
function Open-KitLockFile([Parameter(Mandatory)][string]$Lock) {
  if ($IsMacOS) { try { return [IO.File]::Open($Lock, 'CreateNew', 'Write', 'None') } catch { try { if (((Get-Date) - [IO.File]::GetLastWriteTime($Lock)).TotalMinutes -gt 2) { [IO.File]::Delete($Lock) } } catch {}; return $null } }
  $fs = $null; try { $fs = [IO.FileStream]::new($Lock, 'OpenOrCreate', 'ReadWrite', 'ReadWrite'); $fs.Lock(0, 1); $fs } catch { if ($fs) { $fs.Dispose() }; $null }
}
function Close-KitLockFile($Stream, [string]$Lock) { if ($Stream) { if (-not $IsMacOS) { try { $Stream.Unlock(0, 1) } catch {} }; $Stream.Dispose(); if ($IsMacOS) { try { [IO.File]::Delete($Lock) } catch {} } } }
function Test-KitLockHeld([Parameter(Mandatory)][string]$File) { $l = "$File.lock"; if (-not [IO.File]::Exists($l)) { return $false }; $fs = Open-KitLockFile $l; Close-KitLockFile $fs $l; -not $fs }
# cross-process <file>.lock; throws after 130 s, never runs unlocked; its file gone after: the lock goes too (Windows: an open
# handle refuses the delete; POSIX would unlink a held one)
function Invoke-KitLocked([Parameter(Mandatory)][string]$File, [Parameter(Mandatory)][scriptblock]$Body) {
  $lock = "$File.lock"; $fs = $null
  for ($i = 0; $i -lt 1300 -and -not ($fs = Open-KitLockFile $lock); $i++) { Start-Sleep -Milliseconds 100 }
  if (-not $fs) { $m = "Invoke-KitLocked: $lock held after 130 s"; Write-Warning $m; throw $m; return }
  try { & $Body } finally { Close-KitLockFile $fs $lock; if ($KitIsWindows -and -not [IO.File]::Exists($File)) { try { [IO.File]::Delete($lock) } catch {} } }
}
# temp + rename in one folder: a crash never leaves half a file
# same text: no write; -Volatile <regex>: only that part (a time) changed -> the file time moves (readers take `at` from it)
function Write-KitAtomic([Parameter(Mandatory)][string]$Path, [string]$Text, [string]$Volatile) {
  $p = [IO.Path]::GetFullPath($Path, (Get-Location -PSProvider FileSystem).ProviderPath); $t = "$p.$PID.tmp"
  try { $fi = [IO.FileInfo]::new($p)
    if ($fi.Exists -and $fi.Length -lt 8MB) {
      if ($fi.Length -eq [Text.Encoding]::UTF8.GetByteCount($Text) -and [IO.File]::ReadAllText($p) -ceq $Text) { if (([datetime]::UtcNow - $fi.LastWriteTimeUtc).TotalMinutes -gt 5) { $fi.LastWriteTimeUtc = [datetime]::UtcNow }; return }
      if ($Volatile -and ([IO.File]::ReadAllText($p) -replace $Volatile) -ceq ($Text -replace $Volatile)) { $fi.LastWriteTimeUtc = [datetime]::UtcNow; return } } } catch { }   # unreadable: write
  [IO.File]::WriteAllText($t, $Text, [Text.UTF8Encoding]::new($false))
  for ($i = 0; ; $i++) {
    try { [IO.File]::Move($t, $p, $true); return }
    catch {
      # Win32 87 never clears on a retry: copy over, not atomic
      if (Test-KitMoveUnsupported $_.Exception) { try { [IO.File]::Copy($t, $p, $true) } finally { [IO.File]::Delete($t) }; return }
      if ($i -ge 40) { [IO.File]::Delete($t); throw }; Start-Sleep -Milliseconds 50
    }
  }
}
# rename refused by the file system, unlike a reader holding the file (retried)
function Test-KitMoveUnsupported([Exception]$Err) {
  for ($e = $Err; $e; $e = $e.InnerException) {
    if ($e -is [ArgumentException] -or ($e.HResult -band 0xFFFF) -eq 87) { return $true }
    if ($e -is [IO.IOException] -or $e -is [UnauthorizedAccessException]) { return $false }
  }
  $false
}
# kit-made names (crafty.ps1 dir, briefs, checkpoints, snapshots)
function ConvertTo-KitSlug([string]$Text) { ("$Text".ToLower() -replace '[^a-z0-9.]+', '-').Trim('-.') }
# agents/<agent>/resume-<run>.json (same-named agents never overwrite); an old resume.json is still read
function Get-KitCheckpointFile([string]$Agent, [string]$Run = '', [switch]$Write) {
  $ckDir = Join-Path (Get-KitPath agents) (ConvertTo-KitSlug $Agent); $runFile = if ($Run) { Join-Path $ckDir "resume-$(ConvertTo-KitSlug $Run).json" }
  if ($runFile -and ((Test-Path -LiteralPath $runFile) -or ($Write -and "$((Read-KitState (Join-Path $ckDir 'resume.json')).run)" -ne $Run))) { return $runFile }
  if ($Run -or $Write) { return Join-Path $ckDir 'resume.json' }   # old file (same run in flight: keeps its steps); readers compare its .run
  @(@(Get-ChildItem -LiteralPath $ckDir -Filter 'resume*.json' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | ForEach-Object FullName) + (Join-Path $ckDir 'resume.json'))[0]
}
# ---- state: skills/bossy/STATE.md (tolerant reads, atomic writes, one file per key)
# a file's text, nothing when missing (a caught Get-Content -ErrorAction Stop logs pwsh event 4100)
function Read-KitText([string]$Path) { if ($Path -and (Test-Path -LiteralPath $Path -PathType Leaf)) { Get-Content -LiteralPath $Path -Raw -ErrorAction Stop } }
function Read-KitState([string]$Path) {   # never throws (state-lint flags the bad file)
  if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $null }
  try { $o = Get-Content -LiteralPath $Path -Raw -ErrorAction Stop | ConvertFrom-Json -AsHashtable; if ($o -is [Collections.IDictionary]) { $o } } catch { Write-KitLog calls state-bad @{ file = $Path; error = "$_" } }
}
function Write-KitState([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$Data, [int]$Version = 1) {   # a hashtable or a JSON object
  $w = if ($script:KitWho) { $script:KitWho } else { @{} }
  $h = [ordered]@{ agent = "$($w.agent)"; session = "$env:KIT_SESSION"; pid = $PID; pidStart = (Get-KitPidStart $PID) } + (Get-KitHolder)
  foreach ($p in ([ordered]@{ schemaVersion = $Version; updated = (Get-KitStamp); holder = $h }).GetEnumerator()) {
    if ($Data -is [Collections.IDictionary]) { $Data[$p.Key] = $p.Value } else { $Data | Add-Member -Force NoteProperty $p.Key $p.Value } }
  New-Item -ItemType Directory -Force (Split-Path $Path) | Out-Null; Write-KitAtomic $Path ($Data | ConvertTo-Json -Depth 32)
}
# .state/tasks/<id>.json (track, docs, comments, envRuns): agents read it, not tracker comments
function Get-KitTaskFile([string]$Task) { Join-Path (Get-KitPath tasks) "$($Task -replace '[^\w.-]', '_').json" }
function Test-KitTaskId([string]$Task) { $Task -match '^[^-\s]' }   # '--help', '-Task': a flag taken as the id
function Update-KitTaskIndex([Parameter(Mandatory)][string]$Task, [Parameter(Mandatory)][scriptblock]$Change) {
  if (-not (Test-KitTaskId $Task)) { throw "not a task id: '$Task' (a flag where the task id goes?)" }
  $f = Get-KitTaskFile $Task; New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null
  Invoke-KitLocked $f { $x = Read-KitState $f; if (-not $x) { $x = [ordered]@{ task = $Task } }; foreach ($k in 'docs', 'comments') { if ($x[$k] -isnot [Collections.IDictionary]) { $x[$k] = @{} } }; $x.envRuns = @($x.envRuns | Where-Object { $_ }); & $Change $x; Write-KitState $f $x }
}
# a legacy tracking.json is read until the first write migrates and deletes it
function Read-KitTracking([switch]$Strict) {
  $t = @{ tasks = @{}; automerge = @{} }; $f = Get-KitPath tracking
  if (Test-Path -LiteralPath $f) {
    try { $old = Get-Content -LiteralPath $f -Raw | ConvertFrom-Json -AsHashtable; foreach ($s in 'tasks', 'automerge') { if ((Get-KitMember $old $s) -is [Collections.IDictionary]) { foreach ($k in @((Get-KitMember $old $s).Keys)) { (Get-KitMember $t $s)[$k] = (Get-KitMember $old $s)[$k] } } } }
    catch { $m = "tracking: $f is not valid JSON ($_)"; if ($Strict) { Copy-Item $f (Get-KitBakName $f); throw "$m - fix or remove it; not writing" }; Write-Warning $m }
  }
  foreach ($g in @(Get-ChildItem -LiteralPath (Get-KitPath tasks) -Filter '*.json' -File -ErrorAction SilentlyContinue)) {
    $x = Read-KitState $g.FullName
    if ($x.track -is [Collections.IDictionary] -and $x.task) { $t.tasks[$x.task] = $x.track } elseif (-not $x -and $Strict -and -not (Test-Path "$($g.FullName).bak")) { Copy-Item $g.FullName (Get-KitBakName $g.FullName); Write-Warning "tracking: $($g.FullName) unreadable (copy kept)" }
  }
  $am = (Read-KitState (Get-KitPath automerge)).refs; if ($am -is [Collections.IDictionary]) { foreach ($k in @($am.Keys)) { $t.automerge[$k] = $am[$k] } }
  $t
}
function Update-KitTracking([Parameter(Mandatory)][scriptblock]$Change) {
  $lk = Join-Path (Get-KitPath tasks -Create) '_tracking'; $f = Get-KitPath tracking
  Invoke-KitLocked $lk {
    $t = Read-KitTracking -Strict; $was = @{}; foreach ($k in @($t.tasks.Keys)) { $was[$k] = $t.tasks[$k] | ConvertTo-Json -Depth 8 -Compress }
    $am0 = $t.automerge | ConvertTo-Json -Compress; $move = Test-Path -LiteralPath $f
    & $Change $t
    foreach ($k in @($t.tasks.Keys)) { if ($move -or $was[$k] -cne ($t.tasks[$k] | ConvertTo-Json -Depth 8 -Compress)) { $tr = $t.tasks[$k]; Update-KitTaskIndex $k { param($x) $x.track = $tr } } }
    foreach ($k in @($was.Keys | Where-Object { -not $t.tasks.ContainsKey($_) })) { Update-KitTaskIndex $k { param($x) $x.Remove('track') } }   # its docs and comments stay
    if ($move -or $am0 -cne ($t.automerge | ConvertTo-Json -Compress)) { Write-KitState (Get-KitPath automerge) ([ordered]@{ refs = $t.automerge }) }
    if ($move) { Remove-Item -LiteralPath $f -Force }
  }
}
# a task deleted in the tracker (404 + "not found", not an outage or no CLI): dropped from tracking
function Remove-KitGoneTask([string]$Id, $Err) {
  if ("$Err" -notmatch '(?is)(?=.*\b404\b)(?=.*\b(task|issue|item|ticket)\b[^.]{0,30}\b(not found|does not exist|deleted)\b)|could not resolve to an? issue') { return $false }
  Update-KitTracking { param($t) Write-KitLog calls task-gone @{ task = $Id; error = "$Err"; entry = $t.tasks[$Id] }; $t.tasks.Remove($Id) }; $true
}
function Set-KitTaskFields([Parameter(Mandatory)][string]$Task, [Parameter(Mandatory)][hashtable]$Fields) {
  Update-KitTracking { param($t) if ($t.tasks[$Task]) { foreach ($k in $Fields.Keys) { $t.tasks[$Task][$k] = $Fields[$k] } } }
}
# deployed-env changes (vocab.json envChangeCommands + guard.envChangeCommands): denied without the owner
function Get-KitEnvChangeRx { $alts = @(@($script:KitVocab.envChangeCommands) + @(Get-KitSetting 'guard.envChangeCommands' @()) | Where-Object { $_ }); if (-not $alts.Count) { return '' }
  "(?m)(?:^|[;&|(\n{]|\`$\(|\b(?:sudo|env|time|exec|xargs|nohup|call|start)\s)\s*(?:[\w:]+=\S*\s+)*(?:[^\s;&|]*[\\/])?(?<verb>(?:$($alts -join '|')))" }
# a task id in a branch or MR title: tracker.branchRx, else branchTag, else vocab.json branchRx / idPattern ('' = none)
function Get-KitTaskTagRx {
  $rx = [string](Get-KitSetting 'tracker.branchRx' ''); if ($rx) { return $rx }
  if ($KitConf.TrackerTag) { return "(?i)$([regex]::Escape($KitConf.TrackerTag))(?<id>[A-Za-z0-9]+)" }
  $v = (Get-KitMember $script:KitVocab.trackers ($KitConf.TrackerType))
  if ($v.branchRx) { "$($v.branchRx)" } elseif ($v.idPattern) { "(?<![A-Za-z0-9])(?<id>$($v.idPattern))(?![A-Za-z0-9])" } else { '' }
}
# repo!iid in some task's track: repos match on last path segment, via repoAliases
function Test-KitMrTracked([string]$Repo, [string]$Iid, $Tracking) {
  if (-not $Tracking) { $Tracking = Read-KitTracking }
  $al = @{}; if ($KitConf.RepoAliases) { foreach ($p in (Get-KitProps $KitConf.RepoAliases)) { $al[$p.Name.ToLower()] = [string]$p.Value } }
  $names = { param($r) $l = ("$r".TrimEnd('/') -split '/')[-1].ToLower(); @($l) + @(if ($al[$l]) { ($al[$l] -split '/')[-1].ToLower() }) }
  $want = @(& $names $Repo)
  foreach ($x in @($Tracking.tasks.Values)) {
    foreach ($r in @($x.mrs)) {
      $r = "$r".Trim(); if (($u = ConvertFrom-MrUrl $r)) { $r = "$($u.repo)!$($u.n)" }
      if ($r -match '^(?<r>[\w./-]+)!(?<i>\d+)$' -and $Matches.i -eq $Iid -and (-not $Repo -or @(& $names $Matches.r | Where-Object { $_ -in $want }).Count)) { return $true }
    }
  }
  $false
}

# ---- config: kit.local.json
$__devkit = $PSScriptRoot
$__kit = Split-Path (Split-Path $__devkit)
$__ws = Split-Path $__kit
$__cfg = $null
$__cfgFile = Join-Path $__devkit 'kit.local.json'
# reads .git: no git.exe start
function Get-KitCommonDir([string]$Dir) { $dot = "$Dir/.git"; $c = if (Test-Path -LiteralPath $dot -PathType Container) { $dot } else { try { $gd = [IO.Path]::Combine($Dir, ([IO.File]::ReadAllText($dot) -replace '^gitdir:\s*').Trim())
  if ([IO.File]::Exists("$gd/commondir")) { [IO.Path]::Combine($gd, [IO.File]::ReadAllText("$gd/commondir").Trim()) } elseif ([IO.File]::Exists("$gd/HEAD")) { $gd } else { throw } } catch { "$(git -C $Dir rev-parse --path-format=absolute --git-common-dir 2>$null)".Trim() } }; if ($c) { [IO.Path]::GetFullPath($c) } }
if (-not (Test-Path $__cfgFile) -and ($__cd = Get-KitCommonDir $__kit) -and (Test-Path ($__alt = Join-Path (Split-Path $__cd) 'skills/crafty/kit.local.json'))) { $__cfgFile = $__alt }
if (Test-Path $__cfgFile) { try { $__cfg = Get-Content $__cfgFile -Raw | ConvertFrom-Json } catch { Write-Warning "ignoring $__cfgFile (invalid JSON): $_" } }
# the org layer (SETUP.md "Org layer"): <kit>/org, a private org repo bossy.ps1 setup clones; kit.org.json sits under kit.local.json
function Get-KitOrgDir([string]$Kit = $__kit) { if ($env:KIT_ORG_DIR) { return $env:KIT_ORG_DIR }
  $own = Join-Path $Kit 'org'; if ((Test-Path -LiteralPath $own) -or -not (Test-Path -LiteralPath "$Kit/.git" -PathType Leaf) -or -not ($cd = Get-KitCommonDir $Kit)) { $own } else { Join-Path (Split-Path $cd) 'org' } }   # a kit worktree: the main clone's
# objects merge per key, lists of named objects per name, anything else: $Over wins
function Merge-KitConfig($Base, $Over) {
  if ($null -eq $Base) { return , $Over }; if ($null -eq $Over) { return , $Base }
  if ($Base -is [pscustomobject] -and $Over -is [pscustomobject]) {
    $mr = [pscustomobject]@{}; foreach ($p in @(Get-KitProps $Base)) { $mr | Add-Member NoteProperty $p.Name $p.Value }
    foreach ($p in @(Get-KitProps $Over)) { $mr | Add-Member -Force NoteProperty $p.Name (Merge-KitConfig (Get-KitMember $mr $p.Name) $p.Value) }
    return $mr
  }
  $named = { param($l) $l -is [array] -and $l.Count -and -not @($l | Where-Object { $_ -isnot [pscustomobject] -or -not "$($_.name)" }).Count }
  if ((& $named $Base) -and (& $named $Over)) {
    $byName = [ordered]@{}; foreach ($x in @($Base) + @($Over)) { $byName["$($x.name)"] = Merge-KitConfig $byName["$($x.name)"] $x }
    return , @($byName.Values)
  }
  , $Over
}
function Get-KitCfgAt($Obj, [string]$Path) { foreach ($seg in $Path -split '\.') { if ($Obj -isnot [pscustomobject]) { return , $null }; $Obj = Get-KitMember $Obj $seg }; , $Obj }
function Set-KitCfgAt($Obj, [string]$Path, $Value) {   # $null removes the key
  $pp = @($Path -split '\.'); foreach ($seg in @($pp | Select-Object -SkipLast 1)) { $nx = Get-KitMember $Obj $seg; if ($nx -isnot [pscustomobject]) { $nx = [pscustomobject]@{}; $Obj | Add-Member -Force NoteProperty $seg $nx }; $Obj = $nx }
  if ($null -eq $Value) { $Obj.PSObject.Members.Remove($pp[-1]) } else { $Obj | Add-Member -Force NoteProperty $pp[-1] $Value }
}
# person-keyed settings: never from the shared org layer (they act for one person only)
$script:KitOrgPersonal = @('tracker.owner', 'memory', 'guard.writeRoots', 'setup.ownerOnly', 'deploy.ssh.key')
function Read-KitOrgConfig([string]$Dir = (Get-KitOrgDir)) {
  $of = Join-Path $Dir 'kit.org.json'; if (-not (Test-Path -LiteralPath $of)) { return $null }
  $oc = try { Get-Content -LiteralPath $of -Raw | ConvertFrom-Json } catch { Write-Warning "ignoring $of (invalid JSON): $_"; return $null }
  foreach ($pk in $script:KitOrgPersonal) { if ($null -ne (Get-KitCfgAt $oc $pk)) { Set-KitCfgAt $oc $pk $null }; $lk = Get-KitMember $oc '_locks'; if ($lk -is [pscustomobject] -and $lk.PSObject.Members[$pk]) { $lk.PSObject.Members.Remove($pk) } }
  $oc
}
# settings layers, last wins (SETUP.md "Org layer"): kit default (the caller's) < org < personal (kit.personal.local.json) < machine
# (kit.local.json); a key in the org's "_locks" {key: reason} keeps the org value
function Resolve-KitConfig($Org, $Personal, $Machine) {
  $eff = Merge-KitConfig (Merge-KitConfig $Org $Personal) $Machine
  if ($eff -is [pscustomobject]) { foreach ($lk in @(Get-KitProps (Get-KitMember $Org '_locks'))) { Set-KitCfgAt $eff $lk.Name (Get-KitCfgAt $Org $lk.Name) } }
  , $eff
}
$__orgDir = Get-KitOrgDir; $__orgCfg = Read-KitOrgConfig $__orgDir
$__pf = Join-Path (Split-Path $__cfgFile) 'kit.personal.local.json'; $__personal = if (Test-Path -LiteralPath $__pf) { try { Get-Content -LiteralPath $__pf -Raw | ConvertFrom-Json } catch { Write-Warning "ignoring $__pf (invalid JSON): $_" } }
$__cfgMachine = $__cfg; $__cfg = Resolve-KitConfig $__orgCfg $__personal $__cfg   # the raw layers stay for Get-KitStep and Get-KitOrgTerms
function Get-KitValue([string]$Name, $Default) { if ($__cfg -and $null -ne (Get-KitMember $__cfg $Name) -and "$((Get-KitMember $__cfg $Name))" -ne '') { return (Get-KitMember $__cfg $Name) }; $Default }   # arrays stay whole
function Get-KitSetting([string]$Path, $Default) {
  $cur = $__cfg
  foreach ($part in $Path -split '\.') {
    if ($null -eq $cur -or -not ((Get-KitProps $cur).Name -contains $part)) { return $Default }
    $cur = (Get-KitMember $cur $part)
  }
  if ($cur -is [array]) { if (-not $cur.Count) { return $Default } } elseif ($null -eq $cur -or "$cur" -eq '') { return $Default }   # a list of objects stringifies to ''
  $cur
}
$__reportType = [string]$(if ($env:KIT_REPORT_TYPE) { $env:KIT_REPORT_TYPE } else { Get-KitSetting 'reports.type' 'markdown' })
$__trLp = [string](Get-KitSetting 'tracker.statusLabelPrefix' 'status:')   # github / gitlab status labels
$__trType = ([string]$(if ($env:KIT_TRACKER_TYPE) { $env:KIT_TRACKER_TYPE } else { Get-KitSetting 'tracker.type' 'none' })).ToLower()
$__trTag = [string](Get-KitSetting 'tracker.branchTag' "$((Get-KitMember $script:KitVocab.trackers $__trType).branchTag)")
$__repos = Get-KitValue 'reposRoot' $__ws
function Get-KitWtKitRoot { Join-Path $__ws '.kit-worktrees' }
# wt new's root: the first one; a kit worktree under a product's CLAUDE.md would load it (12k tokens)
function Get-KitWtRootFor([string]$Repo) {
  $fp = { [IO.Path]::GetFullPath($args[0]).TrimEnd('\', '/') }; $root = @($KitConf.WorktreeRoots)[0]; $ws = & $fp $KitConf.Workspace
  if ((& $fp $Repo) -eq (& $fp $KitConf.Kit)) { for ($up = & $fp $root; $up.Length -gt $ws.Length -and $up.StartsWith($ws, 'OrdinalIgnoreCase'); $up = Split-Path $up) {
      if ((Test-Path "$up/CLAUDE.md") -or (Test-Path "$up/AGENTS.md")) { return Get-KitWtKitRoot } } }
  $root
}
$__wtRoots = @(@($env:CLAUDE_WT_ROOT) + @(Get-KitValue 'worktreeRoots' @("$__repos-wt")) + @(if (Test-Path -LiteralPath (Get-KitWtKitRoot)) { Get-KitWtKitRoot }) | Where-Object { $_ } | Select-Object -Unique)
$KitConf = [pscustomobject]@{
  Kit = $__kit
  Workspace = $__ws
  Runtime = (Get-KitRuntime)
  ConfigFile = $__cfgFile
  OrgDir = $__orgDir   # the org layer (may not exist)
  ReposRoot = $__repos
  WorktreeRoots = $__wtRoots
  GitHost = [string](Get-KitValue 'gitHost' '')   # none: repos[].checkout's origin, else unknown
  GitHostGroup = [string](Get-KitValue 'gitHostGroup' (Get-KitValue 'gitlabGroup' ''))   # gitlabGroup: its old name
  GitlabGroup = [string](Get-KitValue 'gitHostGroup' (Get-KitValue 'gitlabGroup' ''))   # alias
  TrackerRepos = @(Get-KitValue 'trackerRepos' @())
  RepoAliases = (Get-KitValue 'repoAliases' $null)
  ProtectedBranches = @(Get-KitValue 'protectedBranches' @())     # besides protectedBranchesBase (Get-KitProtectedBranches)
  TrackerType = $__trType
  TrackerTag = $__trTag
  ReportType = $__reportType.ToLower()
  MaxBrowserProfiles = [int](Get-KitSetting 'cleanup.maxBrowserProfiles' 4)
  ClaudeProjectDir = (Join-Path (Join-Path $HOME '.claude/projects') ($__ws -replace '[^A-Za-z0-9]', '-'))
}

function Split-KitList([object[]]$Values, [string]$Sep = '[\s,]+') {
  @(foreach ($v in @($Values)) {
      $v = "$v"
      $q = [regex]::Matches($v, '''([^'']*)''|"([^"]*)"')
      if ($q.Count -and [regex]::Replace($v, '''[^'']*''|"[^"]*"', '') -match '^[\s,;]*$') { foreach ($m in $q) { $m.Groups[1].Value + $m.Groups[2].Value } }
      else { $v -split $Sep | ForEach-Object { $_.Trim().Trim("'", '"').Trim() } }
    }) | Where-Object { $_ }
}

# ----- git: no prompts, no hangs (< 1 KB/s for 30 s = abort)
if (-not $env:GIT_TERMINAL_PROMPT) { $env:GIT_TERMINAL_PROMPT = '0' }
if (-not $env:GIT_HTTP_LOW_SPEED_LIMIT) { $env:GIT_HTTP_LOW_SPEED_LIMIT = '1000'; $env:GIT_HTTP_LOW_SPEED_TIME = '30' }
if (-not $env:GIT_SSH_COMMAND) { $env:GIT_SSH_COMMAND = 'ssh -o BatchMode=yes -o ConnectTimeout=15' }
function Get-KitMemo([hashtable]$Cache, [string]$Key, [int]$TtlSec, [scriptblock]$Getter) {
  if ($Cache.ContainsKey($Key) -and ((Get-Date) - $Cache[$Key].at).TotalSeconds -lt $TtlSec) {
    if ($null -ne $Cache[$Key].v) { return $Cache[$Key].v }
    return $Cache[$Key].ok
  }
  $res = & $Getter
  if ($null -ne $res) { $Cache[$Key] = @{ at = Get-Date; v = $res; ok = $res } }
  $res
}
if (-not $global:KitFetched) { $global:KitFetched = @{} }
function Invoke-GitFetch([string]$Dir, [Alias('TimeoutSeconds')][int]$TimeoutSec = 60, [string[]]$Refs = @()) {
  if (-not ($common = Get-KitCommonDir $Dir)) { return $false }
  $key = "$common|$($Refs -join ',')"
  [bool](Get-KitMemo $global:KitFetched $key 600 {
    $a = @('-C', $Dir, 'fetch', '-q', '--prune', 'origin') + @($Refs | Where-Object { $_ })
    $r = Invoke-KitExe git $a $TimeoutSec
    if ($r.timedOut) { Write-Warning "git fetch in $Dir timed out after $TimeoutSec s (skipped)" }
    elseif ($r.code) { Write-Warning "git fetch in $Dir failed (exit $($r.code)): $("$($r.err)".Trim() -split "`n" | Select-Object -Last 1)" }
    if (-not $r.timedOut -and $r.code -eq 0) { $true }   # a failure is not memoized: the next caller fetches again
  })
}
# ---- OS: helpers (Windows, Linux, macOS)
$KitIsWindows = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
$KitIsMac = (-not $KitIsWindows) -and ($PSVersionTable.OS -match 'Darwin' -or ((Test-Path variable:IsMacOS) -and $IsMacOS))

function Get-KitTemp { Get-KitPath tmp -Create }   # kit scratch in <runtime>/tmp, never the OS temp (lint ARCH-TEMP)
function New-KitTempFile([string]$Extension = '.tmp') { $f = Join-Path (Get-KitTemp) "kit-$PID-$([guid]::NewGuid().ToString('N').Substring(0, 8))$Extension"; [IO.File]::WriteAllText($f, ''); $f }

# Src -> Dst with the fewest disk writes: Dst already equal (size + SHA1) -> none; an equal file among -Peers (never rewritten in place) -> a
# hard link; else a copy; Dst is removed first, never written through a link. -> 'same' | 'linked' | 'copied'
function Copy-KitFile([string]$Src, [string]$Dst, [string[]]$Peers = @()) {
  $len = (Get-Item -LiteralPath $Src).Length; $memo = @{}
  $eq = { param($f) if (-not $memo.h) { $memo.h = (Get-FileHash -LiteralPath $Src -Algorithm SHA1).Hash }; (Get-FileHash -LiteralPath $f -Algorithm SHA1).Hash -eq $memo.h }
  $dstF = Get-Item -LiteralPath $Dst -ErrorAction SilentlyContinue
  if ($dstF -and $dstF.Length -eq $len -and (& $eq $Dst)) { return 'same' }
  if ($dstF) { Remove-Item -LiteralPath $Dst -Force }
  foreach ($p in @($Peers | Where-Object { $_ -and $_ -ne $Dst -and (Test-Path -LiteralPath $_ -PathType Leaf) -and (Get-Item -LiteralPath $_).Length -eq $len })) {
    if (-not (& $eq $p)) { continue }
    try { $null = New-Item -ItemType HardLink -Path $Dst -Target $p -ErrorAction Stop; return 'linked' } catch { }
  }
  Copy-Item -LiteralPath $Src $Dst -Force; 'copied'
}

function Get-ExeName([string]$Name) { if ($KitIsWindows) { "$Name.exe" } else { $Name } }

function Get-SysMem {
  $kv = { param($lines, $re) $h = @{}; foreach ($l in $lines) { if ($l -match $re) { $h[$Matches[1]] = [double]$Matches[2] } }; $h }
  if ($KitIsWindows) {
    $total = (Get-CimInstance Win32_ComputerSystem -Property TotalPhysicalMemory).TotalPhysicalMemory / 1GB
    $pm = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -Property AvailableMBytes, CacheBytes, CommittedBytes
    $cache = $pm.CacheBytes / 1GB; $commit = $pm.CommittedBytes / 1GB
    $avail = $pm.AvailableMBytes / 1KB
    $free = (Get-CimInstance Win32_OperatingSystem -Property FreePhysicalMemory).FreePhysicalMemory / 1MB
  }
  elseif ($KitIsMac) {
    $total = [double](sysctl -n hw.memsize) / 1GB
    $vm = vm_stat
    $page = if (($vm | Select-Object -First 1) -match 'page size of (\d+)') { [double]$Matches[1] } else { 4096 }
    $n = & $kv $vm '^(Pages [^:]+):\s+(\d+)'
    $free = ($n['Pages free'] + $n['Pages speculative']) * $page / 1GB
    $avail = $free + ($n['Pages inactive'] + $n['Pages purgeable']) * $page / 1GB
  }
  else {
    $m = & $kv (Get-Content /proc/meminfo) '^(\w+):\s+(\d+)'
    $total = $m['MemTotal'] / 1MB
    $free = $m['MemFree'] / 1MB
    $avail = $(if ($m.ContainsKey('MemAvailable')) { $m['MemAvailable'] } else { $m['MemFree'] + $m['Cached'] + $m['Buffers'] }) / 1MB
    $commit = [double]$m['Committed_AS'] / 1MB
  }
  [pscustomobject]@{ TotalGB = [math]::Round($total, 1); AvailGB = [math]::Round($avail, 1); FreeGB = [math]::Round($free, 1); CacheGB = [math]::Round([double]$cache, 1); CommitGB = [math]::Round([double]$commit, 1) }
}

function Get-FreeGB { $m = Get-SysMem; if ($KitIsWindows) { $m.FreeGB } else { $m.AvailGB } }
# CPU busy % (non-Windows: 1-min load average per core)
function Get-SysCpu {
  try { if ($KitIsWindows) { [int](Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'" -Property PercentProcessorTime -ErrorAction Stop).PercentProcessorTime }
    else { $la = if ($KitIsMac) { [double]((sysctl -n vm.loadavg) -replace '[{}]' -split '\s+' | Where-Object { $_ })[0] } else { [double]((Get-Content /proc/loadavg) -split ' ')[0] }; [int][math]::Min(100.0, 100 * $la / [Environment]::ProcessorCount) } } catch { $null }
}
# RAM free for new starts: half the file cache counts; commit over gate.commitRatio x RAM is used (pagefile, owner 2026-12-01)
function Get-GateAvailGB($Mem) { [math]::Round([double]$Mem.AvailGB + 0.5 * [double]$Mem.CacheGB - [math]::Max(0.0, [double]$Mem.CommitGB - [double](Get-KitParam 'gate.commitRatio') * [double]$Mem.TotalGB), 1) }
# bossy.ps1 storage disk-rescue hold on a kit drive: crafty.ps1 gate holds new builds
function Get-KitDiskHold { $hs = try { (Read-KitText (Join-Path (Get-KitPath storage) 'state.json') | ConvertFrom-Json).rescues } catch { $null }; @((Get-KitProps $hs).Value | Where-Object { $_.kit -and ((Get-Date) - [datetime]$_.at).TotalMinutes -lt [double](Get-KitSetting 'storage.holdMinutes' 60) })[0] }
# after 20 min waiting, a start needs only a hard floor
function Test-GateStart([double]$Left, [double]$KeepFree, [double]$WaitedMin, [double]$TotalGB) {
  $Left -ge $KeepFree -or ($WaitedMin -ge 20 -and $Left -ge [math]::Max(3.0, $TotalGB * 0.05))
}
# gate ticket (owner 2026-11-19): class 0 agent, 1 QA, 2 background; since: a retried wait's first
function Get-GateTicket([string]$Kind, [string]$Cmd, [double]$MedianSec) {
  $p = switch ("$env:KIT_PRIORITY") { 'high' { -1 } 'agent' { 0 } 'qa' { 1 } 'background' { 2 } default { if ($Kind -eq 'local-ai') { 2 } elseif ($Kind -eq 'emulator' -or $Cmd -match '#qa-seat') { 1 } else { 0 } } }
  $sv = $env:KIT_GATE_SINCE -as [datetime]; $now = Get-Date
  @{ prio = $p; sec = $(if ($MedianSec -ge 0) { [int]$MedianSec } else { 600 }); since = (Get-KitStamp stored $(if ($sv -and $sv -lt $now -and ($now - $sv).TotalHours -lt 24) { $sv } else { $now })) }
}
function Get-GateAhead($Queue, [int]$Pos) { [math]::Ceiling(($Queue | Select-Object -First $Pos | Measure-Object sec -Sum).Sum / 60) }
# lane priority (envy.ps1 priority): params.json priority { <agent>: { run, until } } + the live board agents of priorityRuns
# { <run>: until } (a successor or fix-round agent that joined later); the state is read at most once a minute
function Get-KitHighAgents {
  $s = Get-KitParamState; $p = $s.priority; $r = $s.priorityRuns; $now = Get-Date
  $runs = @(if ($r -is [Collections.IDictionary]) { $r.Keys | Where-Object { [datetime]$r[$_] -gt $now } })
  @(if ($p -is [Collections.IDictionary]) { $p.Keys | Where-Object { [datetime]$p[$_].until -gt $now } }
    if ($runs.Count) { Read-KitJsonFiles (Get-KitPath board) | Where-Object { "$($_.run)" -in $runs -and "$($_.status)" -ne 'left' } | ForEach-Object { "$($_.agent)" } }) | Select-Object -Unique
}
function Test-KitHigh([string]$Agent) { [bool]($Agent -and $Agent -in @(Get-KitHighAgents)) }
# class (a high owner one class up); then a 20+ min wait, fewer recent starts, shorter, oldest
function Get-GateOrder($Tickets, [hashtable]$Recent, [datetime]$Now) {
  $high = @(Get-KitHighAgents)
  @($Tickets | Sort-Object @{ e = { [int]$_.prio - [int]("$($_.owner)" -in $high) } }, @{ e = { if (($Now - [datetime]$_.since).TotalMinutes -ge 20) { 0 } else { 1 } } }, @{ e = { [int]$Recent["$($_.owner)"] } }, @{ e = { [int]$_.sec } }, @{ e = { [datetime]$_.since } })
}
# one process snapshot shared by many Get-KitTreeGB calls
function Get-KitProcSnap {
  $snap = @{ procs = @{}; kids = @{}; names = @{} }
  foreach ($p in Get-SysProcs -NoCommandLine) {
    $snap.procs[$p.Id] = $p.WorkingSet; $snap.names[$p.Id] = $p.Name
    if (-not $snap.kids.ContainsKey($p.ParentId)) { $snap.kids[$p.ParentId] = [Collections.ArrayList]::new() }
    [void]$snap.kids[$p.ParentId].Add($p.Id)
  }
  $snap
}
function Get-KitTreeGB([int]$Root, $Snap = $(Get-KitProcSnap)) {
  $sum = 0; $stack = [Collections.Stack]::new(); $stack.Push($Root); $seen = [Collections.Generic.HashSet[int]]::new()
  while ($stack.Count) {
    $node = $stack.Pop()
    if (-not $seen.Add([int]$node)) { continue }   # a reused parent id or pid 0 loops
    if ($Snap.procs.ContainsKey($node)) { $sum += $Snap.procs[$node] }
    if ($Snap.kids.ContainsKey($node)) { foreach ($k in $Snap.kids[$node]) { $stack.Push($k) } }
  }
  $sum / 1GB
}
function ConvertFrom-PsElapsed([string]$e) {
  if ($e -notmatch '^(\d+-)?(\d+:){1,2}\d+$') { return $null }
  $d = 0; if ($e -match '^(\d+)-(.*)$') { $d = [int]$Matches[1]; $e = $Matches[2] }
  $s = 0; foreach ($x in $e -split ':') { $s = $s * 60 + [int]$x }
  (Get-Date).AddSeconds(-($s + 86400 * $d))
}
# Windows TCP rows (v4 + v6), netstat -ano: NetTCPIP cmdlets get logged (event 4104)
function Get-KitTcpRows {
  @(foreach ($l in @(netstat -ano 2>$null)) { $f = "$l".Trim() -split '\s+'
    if ($f.Count -eq 5 -and $f[0] -eq 'TCP' -and $f[4] -match '^\d+$' -and $f[2] -match '^\[?(.*?)\]?:(\d+)$') {
      [pscustomobject]@{ LocalPort = [int]($f[1] -replace '^.*:'); RemoteAddress = $Matches[1]; RemotePort = [int]$Matches[2]; State = $f[3]; OwningProcess = [int]$f[4] } } })
}
function Get-SysProcs([string]$Name, [switch]$NoCommandLine) {   # -NoCommandLine: faster on Windows, no CommandLine/Created
  $pm = $script:KitProcMemo   # a sweep (Start-KitSweepMemo): the first full scan serves later calls
  if ($null -ne $pm -and $pm.all) { $all = $pm.all; return $(if ($Name) { @($all | Where-Object { $_.Name -match $Name }) } else { @($all) }) }
  if ($null -ne $pm) { $NoCommandLine = $false }
  $all = if ($KitIsWindows) {
    $props = if ($NoCommandLine) { 'ProcessId', 'ParentProcessId', 'Name', 'WorkingSetSize' } else { 'ProcessId', 'ParentProcessId', 'Name', 'CommandLine', 'ExecutablePath', 'WorkingSetSize', 'CreationDate', 'PrivatePageCount', 'KernelModeTime', 'UserModeTime' }
    foreach ($p in Get-CimInstance Win32_Process -Property $props -ErrorAction SilentlyContinue) {   # Private: bytes; Cpu: seconds used
      [pscustomobject]@{ Id = [int]$p.ProcessId; ParentId = [int]$p.ParentProcessId; Name = $p.Name; CommandLine = $p.CommandLine; Path = $p.ExecutablePath; WorkingSet = [double]$p.WorkingSetSize; Created = $p.CreationDate; Private = [double]$p.PrivatePageCount; Cpu = ([double]$p.KernelModeTime + [double]$p.UserModeTime) / 1e7 }
    }
  }
  else {
    $names = @{}
    foreach ($l in (ps -A -o pid= -o comm= 2>$null)) { if ($l -match '^\s*(\d+)\s+(.*)$') { $names[[int]$Matches[1]] = Split-Path $Matches[2].Trim() -Leaf } }
    foreach ($l in (ps -A -o pid= -o ppid= -o rss= -o etime= -o args= 2>$null)) {
      if ($l -notmatch '^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s?(.*)$') { continue }
      $id = [int]$Matches[1]; $cl = $Matches[5]; $n = [string]$names[$id]
      $exe = Split-Path (($cl -split '\s+')[0]) -Leaf
      if ($n.Length -ge 15 -and $exe.StartsWith($n)) { $n = $exe }
      [pscustomobject]@{ Id = $id; ParentId = [int]$Matches[2]; Name = $n; CommandLine = $cl; Path = ($cl -split '\s+')[0]; WorkingSet = [double]$Matches[3] * 1KB; Created = (ConvertFrom-PsElapsed $Matches[4]); Private = [double]$Matches[3] * 1KB; Cpu = $null }
    }
  }
  if ($null -ne $pm) { $pm.all = @($all) }
  if ($Name) { @($all | Where-Object { $_.Name -match $Name }) } else { @($all) }
}

function Stop-SysProcess([int]$Id) { Stop-Process -Id $Id -Force -ErrorAction SilentlyContinue; if ($script:KitProcMemo) { $script:KitProcMemo.all = $null } }   # a sweep's snapshot: scanned again
# deepest first, the root last: Kill($true) first closed a starting pwsh child's stdout pipe (FailFast popup); last: stragglers
function Stop-KitProcessTree([Diagnostics.Process]$Proc) {
  if (-not $Proc) { return }
  if ($KitIsWindows) {
    try {
      $snap = Get-KitProcSnap; $order = [Collections.Generic.List[Diagnostics.Process]]::new(); $queue = [Collections.Generic.Queue[Diagnostics.Process]]::new(); $queue.Enqueue($Proc)
      while ($queue.Count) { $node = $queue.Dequeue()
        foreach ($kidId in @($snap.kids[$node.Id] | Where-Object { $_ -and $_ -ne $node.Id })) {
          $kidProc = try { [Diagnostics.Process]::GetProcessById($kidId) } catch { $null }
          if ($kidProc -and $(try { $kidProc.StartTime -ge $node.StartTime } catch { $false })) { $order.Add($kidProc); $queue.Enqueue($kidProc) } } }   # a reused parent id is no child
      for ($ix = $order.Count - 1; $ix -ge 0; $ix--) { try { $order[$ix].Kill(); $null = $order[$ix].WaitForExit(2000) } catch {} }   # gone before its parent is killed (Kill returns early)
    } catch {}
  }
  try { $Proc.Kill($true) } catch {}; if ($script:KitProcMemo) { $script:KitProcMemo.all = $null }
}
# reads only the last 512 KB (then 8 MB): Get-Content -Tail took 1.3 s per MB-sized transcript
function Get-KitSpend([string]$File) {
  if (-not $File -or -not (Test-Path -LiteralPath $File)) { return $null }
  foreach ($cap in 512KB, 8MB) {
    $fs = [IO.File]::Open($File, 'Open', 'Read', 'ReadWrite, Delete')
    try { $n = [int][math]::Min($fs.Length, $cap); $null = $fs.Seek(-$n, 'End'); $b = [byte[]]::new($n); $null = $fs.Read($b, 0, $n); $whole = $n -ge $fs.Length } finally { $fs.Dispose() }
    $t = @([Text.Encoding]::UTF8.GetString($b) -split "`r?`n" | Select-Object -Skip $(if ($whole) { 0 } else { 1 }))   # a cut tail's first line is partial
    $r = Read-KitSpendLines $t; if ($r -or $whole) { break }
  }
  if ($r) { return $r }
  # no usage fields: bytes / 4 after the last compaction (JSON overhead: hands off early, never late)
  $all = $(if ($whole) { $t } else { @() }); if (-not $all.Count) { return $null }
  # the markers unescaped: a tool result's text never matches
  $from = 0; for ($i = $all.Count - 1; $i -ge 0; $i--) { if ($all[$i] -match '"subtype":"compact_boundary"') { $from = $i + 1; break } }
  $est = [long]0; for ($i = $from; $i -lt $all.Count; $i++) { $est += [Text.Encoding]::UTF8.GetByteCount($all[$i]) }
  if ($est -le 0) { return $null }; [pscustomobject]@{ spend = [int]($est / 4); model = ''; estimated = $true }
}
function Read-KitSpendLines([string[]]$t) {
  for ($i = $t.Count - 1; $i -ge 0; $i--) {
    if ($t[$i] -notmatch '"usage"') { continue }
    $o = try { $t[$i] | ConvertFrom-Json -Depth 40 } catch { continue }; $u = $o.message.usage; if (-not $u) { continue }
    return [pscustomobject]@{ spend = [int]($u.input_tokens + $u.cache_creation_input_tokens + $u.cache_read_input_tokens + $u.output_tokens); model = "$($o.message.model)" }
  }
}
# Find-KitTranscript, Test-KitTranscriptMarker, Find-KitCallerSession, Get-KitTranscriptSessions: adapters/supervise-report.ps1
$script:KitShells = '^(pwsh|powershell|bash|sh|zsh|dash|fish|cmd|conhost|env|timeout|sudo|python\d*(\.\d+)?|py)$'
function Get-KitHolder {
  $p = Get-Process -Id $PID -ErrorAction SilentlyContinue
  for ($i = 0; $p -and $i -lt 12; $i++) {
    $q = $p.Parent; if (-not $q) { break }
    if ($q.ProcessName -notmatch $script:KitShells) { return [ordered]@{ holderPid = $q.Id; holderStart = $(try { $q.StartTime.ToUniversalTime().ToString('o') } catch { '' }) } }
    $p = $q
  }
  [ordered]@{ holderPid = $null; holderStart = '' }
}
# supervise lock owner = the heartbeat's session, not this pwsh (a new pid a round stepped aside from itself)
function Get-SuperviseOwner([string]$Session) {
  if ($Session) { return $Session }
  if ($env:CLAUDE_CODE_SESSION_ID) { return $env:CLAUDE_CODE_SESSION_ID }
  $h = Get-KitHolder; if ($h.holderPid) { return "holder$($h.holderPid)" }
  # only shells above (detached background shell): the topmost one is stable across rounds
  $top = $PID; $p = Get-Process -Id $PID -ErrorAction SilentlyContinue
  for ($i = 0; $p -and $i -lt 12; $i++) { $p = $p.Parent; if ($p) { $top = $p.Id } }
  if ($top -ne $PID) { "shell$top" } else { "pid$PID" }
}
# Linux / macOS monotonic clocks stop in suspend; Windows TickCount64 does not
function Get-KitBootTime { try { if ($KitIsWindows) { (Get-Date).AddMilliseconds(-[Environment]::TickCount64) } elseif ($KitIsMac) { [DateTimeOffset]::FromUnixTimeSeconds([long]([regex]::Match((sysctl -n kern.boottime), 'sec = (\d+)').Groups[1].Value)).LocalDateTime }
    else { [DateTimeOffset]::FromUnixTimeSeconds([long](((Get-Content /proc/stat) -match '^btime ' -split ' ')[1])).LocalDateTime } } catch { (Get-Date).AddMilliseconds(-[Environment]::TickCount64) } }
function Get-KitPidStart([int]$Id) { try { (Get-Process -Id $Id -ErrorAction Stop).StartTime.ToUniversalTime().ToString('o') } catch { '' } }
# same pid + start time: a cold boot reuses pids. $Start untyped: JSON gives a DateTime
function Test-KitPid($Id, $Start) {
  $p = if ($Id) { Get-Process -Id ([int]$Id) -ErrorAction SilentlyContinue }; if (-not $p) { return $false }
  if ($Start) { $s0 = try { [datetimeoffset]$Start } catch { return $false }   # a malformed start: not provably the same process
    try { return [math]::Abs(([datetimeoffset]$p.StartTime - $s0).TotalSeconds) -lt 2 } catch {} }
  $true
}
function Test-KitHolder($o) { if (-not $o -or -not $o.holderPid) { return $null }; Test-KitPid $o.holderPid $o.holderStart }
# a pause's scope: its run, or '*' minus released runs; kind product spares kit runs (kitty-*, tidy-*), kind kit spares the rest
function Test-KitPauseCovers($P, [string]$Run) { if ("$($P.run)" -ne '*') { return "$($P.run)" -eq $Run }; $kr = $Run -match '^(kitty|tidy|kit)-'
  $Run -notin @($P.released) -and -not ("$($P.kind)" -eq 'product' -and $kr) -and -not ("$($P.kind)" -eq 'kit' -and -not $kr) }
# a launch record's paused = its pause file (any name: pause-0001, pause-all); older records hold a time
function Get-KitPauseAt($Ref) { $v = "$(@($Ref | Where-Object { $_ })[0])"; if (-not $v) { return $null }
  $p = @(Read-KitJsonFiles (Get-KitPath pauses) | Where-Object { (Split-Path "$($_.file)" -Leaf) -eq (Split-Path $v -Leaf) })[0]
  if ($p) { $p.at } elseif ($v -as [datetimeoffset]) { $v } }
# ---- leases: docs/reference/leases.md; one rule for env services, browsers, phones, builds
function Set-KitProp($o, [string]$k, $v) { if ($o -is [Collections.IDictionary]) { $o[$k] = $v } else { $o | Add-Member -Force NoteProperty $k $v } }
function New-KitLease([string]$Agent, [string]$Session = '', [int]$OwnerMinutes = 0, [int]$ProcessId = 0) {
  $l = [ordered]@{ agent = $Agent; session = $Session; at = (Get-KitStamp) } + (Get-KitHolder); Test-KitLeaseBack $Agent
  $rn = if ($script:KitWho.run) { $script:KitWho.run } else { "$env:KIT_RUN" }; if ($rn) { $l.run = $rn }
  if ($OwnerMinutes) { $l.owner = $true; $l.until = (Get-KitStamp stored (Get-Date).AddMinutes($OwnerMinutes)) }   # only owner holds keep minutes
  if ($ProcessId) { $l.pid = $ProcessId; $l.pidStart = Get-KitPidStart $ProcessId }; $l
}
$script:KitLiveCache = @{}
function Get-KitGateLedger { Get-KitPath build-gate }   # one <pid>.json per running gated command (crafty.ps1 gate)
function New-KitGateMutex { [Threading.Mutex]::new($false, ($env:KIT_GATE_MUTEX ?? 'Global\claude-build-gate')) }
# an agent's check runs: a gated build / test (running or queued) or a browser.mjs session (busy-<pid>.json); envy: a use
function Test-KitAgentBusy([string]$Agent) {
  if (-not $Agent) { return $false }; $gl = Get-KitGateLedger
  [bool]@(@(Read-KitJsonFiles $gl) + @(Read-KitJsonFiles (Join-Path $gl 'queue')) | Where-Object { "$($_.owner)" -eq $Agent -and (Test-KitPid $_.pid $_.start) }).Count -or
  [bool]@(Read-KitJsonFiles (Join-Path (Get-KitPath agents) $Agent) 'busy-*.json' | Where-Object { Test-KitPid $_.pid $_.start }).Count
}
function Get-KitLiveCached([string]$k, [scriptblock]$b) { $c = $script:KitLiveCache[$k]; if (-not $c -or ((Get-Date) - $c.at).TotalSeconds -gt 15) { $c = @{ at = Get-Date; v = (& $b) }; $script:KitLiveCache[$k] = $c }; $c.v }
function Test-KitLive($l) {
  $now = Get-Date; $bm = [double](Get-KitParam 'idle.beatMinutes'); $a = "$($l.agent)"
  if ($l.owner -or ($l.until -and -not $a -and -not $l.holderPid)) { return [datetime]$l.until -gt $now }   # a pre-lease hold keeps its minutes
  if ($l.pid -and (Test-KitPid $l.pid $l.pidStart)) { return $true }
  $ls = Get-KitLiveCached steps { $lf = Get-KitPath live-steps; if ((Test-Path -LiteralPath $lf) -and ((Get-Date) - [IO.File]::GetLastWriteTime($lf)).TotalMinutes -lt $bm) { try { Get-Content -LiteralPath $lf -Raw | ConvertFrom-Json } catch {} } }   # the file time: an unchanged sweep only touches it
  $mine = @($ls.labels | Where-Object { ($a -and (($_ -split ':', 2)[-1] -split '@')[0] -eq $a) -or ($l.lane -and $_ -match "@$([regex]::Escape($l.lane))$") })
  if (@($mine | Where-Object { $_ -in @($ls.running) }).Count) { return $true }
  # a holder in a long gated command writes no transcript: its gate entry keeps it live
  if ($a -and @(Get-KitLiveCached gate { @(Get-ChildItem (Get-KitGateLedger) -Filter '*.json' -ErrorAction SilentlyContinue | ForEach-Object { try { Get-Content $_.FullName -Raw | ConvertFrom-Json } catch {} }) } | Where-Object { $_.owner -eq $a -and (Test-KitPid $_.pid $_.start) }).Count) { return $true }
  $all = @(Get-KitLiveCached board { @(Get-ChildItem (Get-KitPath board) -Filter '*.json' -ErrorAction SilentlyContinue | ForEach-Object { try { Get-Content $_.FullName -Raw | ConvertFrom-Json } catch {} }) } |
    Where-Object { if ($l.session) { $_.session -eq $l.session } else { ($_.agent -and ($_.agent -in @($a, $l.holder) -or ($a -and "$($_.agent)" -like "$a@*"))) -or ($l.holder -and $_.session -eq $l.holder) } })
  $fresh = { param($e, $m) $x = Get-KitLiveCached "act:$($e.session)/$($e.agent)/$($e.run)" { Get-KitLastActivity "$($e.transcript)" $e "$($e.tool)" }; $x -and ($now - $x).TotalMinutes -lt $m }   # a silent agent writing its transcript is live
  if (@($all | Where-Object { $_.status -ne 'left' -and ((& $fresh $_ $bm) -or ($_.pid -and (Test-KitPid $_.pid $_.pidStart))) }).Count) { return $true }
  if ($mine.Count -or $l.session) { return $false }   # its step finished / its board entry left or went quiet
  if ($a -match '^(main|coordinator)$') { $f = Get-Item (Get-KitPath supervise-state) -ErrorAction SilentlyContinue; if ($f -and ($now - $f.LastWriteTime).TotalMinutes -lt [math]::Max($bm, (Get-KitBeatMinutes) + 5)) { return $true } }   # its heartbeat writes it
  if ($all.Count -and -not @($all | Where-Object { $_.status -ne 'left' -and (& $fresh $_ (3 * $bm)) }).Count) { return $false }   # left / long quiet: the holder pid is the shared session's (a subagent)
  (Test-KitHolder $l) -eq $true
}
# last supervise NEXT; one older than 2 beats = coordinator stopped
function Get-KitBeatMinutes {
  $s = try { Read-KitText (Get-KitPath supervise-state) | ConvertFrom-Json } catch { $null }
  if ($s.nextBeat -and $s.report.at -and ((Get-Date) - [datetime]$s.report.at).TotalMinutes -lt 2 * [double]$s.nextBeat) { [double]$s.nextBeat } else { [double](Get-KitParam 'supervise.heartbeatMinutes') }
}
# bossy E1 prompt and cron call (a one-shot died with each restart)
function Get-KitBeatPrompt { "Run & '$($KitCmd.orch -replace '\\', '/')' supervise -AutoFix -Brief. Act on every ACT and WATCH line; no live run or agent left: stop this heartbeat. Reply = 1-4 lines of the actions taken this beat, plus one line only when an ACT needs the owner; never paste the stdout (detail: supervise-report.html) (bossy E1)." }
# base = learned heartbeatMinutes (15: how often new ACTs appear); drifts back halfway per beat
# Act / EnvFix = NEW since the last sweep: an ACT left open (owner's call, being fixed) keeps the normal pace
function Get-KitNextBeat([double]$Prev, [double]$Base, [int]$Act, [int]$EnvFix, [bool]$Storage, [int]$BuildFails, [int]$Agents, [int]$Live, [int]$Running) {
  $many = [int](Get-KitParam 'supervise.manyAgents'); if ($Agents -gt 0) { try { Add-KitParamObs 'supervise.manyAgents' $Agents } catch {} }   # once per sweep: the live-agent peak
  $r = if ($Act -or $EnvFix) { @(5, $(if ($EnvFix) { "fast pace: $EnvFix new ENV-FIX" } else { "fast pace: $Act new ACT" })) }
    elseif ($Storage -or $BuildFails -ge 3 -or $Agents -ge $many) { @([math]::Round($Base / 2), "quick pace: $(if ($Storage) { 'storage anomaly' } elseif ($BuildFails -ge 3) { "$BuildFails failed builds in a row" } else { "$Agents live agents" })") }
    elseif (-not $Running -and -not $Agents) { @(30, 'slow pace: nothing runs') }
    elseif (-not $Live) { @([math]::Round(($Base + 30) / 2), 'slow pace: every agent idle') }
    elseif ([math]::Abs($Prev - $Base) -le 2) { @($Base, 'normal pace') }
    else { @([math]::Round(($Prev + $Base) / 2), "easing back to $Base min") }
  [pscustomobject]@{ min = [int][math]::Min(30, [math]::Max(5, $r[0])); why = $r[1] }
}
function Update-KitLease($l) {
  $now = Get-Date
  if (Test-KitLive $l) {   # seen once a minute at most: re-confirming a live holder writes nothing
    if ($null -ne $l.graceLeft -and $l.seen) { Add-KitParamObs 'idle.graceMinutes' ($now - [datetime]$l.seen).TotalMinutes -Default 10 }   # how long a live holder went silent
    if (-not $l.seen -or ($now - [datetime]$l.seen).TotalSeconds -ge 60) { Set-KitProp $l seen (Get-KitStamp stored $now) }
    if ($null -ne $l.graceLeft) { Set-KitProp $l graceLeft $null; Set-KitProp $l graceMin $null; Set-KitProp $l released $null }; return $true
  }
  if ($l.owner -or ($l.until -and -not $l.agent -and -not $l.holderPid)) { return $false }
  if (-not $l.seen) { Set-KitProp $l seen (Get-KitStamp stored $now) }   # first seen dead: the grace starts now
  if ($null -eq $l.graceMin) { Set-KitProp $l graceMin ([double](Get-KitParam 'idle.graceMinutes')) }   # read once: a running grace keeps its value
  $left = [double]$l.graceMin - ($now - [datetime]$l.seen).TotalMinutes
  if ($left -le 0 -and $l.slot -and (Get-Command Move-KitSlotLease -ErrorAction SilentlyContinue) -and (Move-KitSlotLease $l)) { return $true }   # past the grace: a live successor's board row lists the slot
  Set-KitProp $l graceLeft ([math]::Max(0, [math]::Ceiling($left)))
  if ($left -le 0 -and "$($l.agent)" -and -not $l.released) { Set-KitProp $l released $true; Set-KitLeaseReleased "$($l.agent)" @{ at = (Get-KitStamp stored (Get-KitNow)); quiet = [math]::Round(($now - [datetime]$l.seen).TotalMinutes, 1); grace = $l.graceMin } }
  $left -gt 0
}
# releases by grace (params.json released.<agent>); never fails a lease
function Set-KitLeaseReleased([string]$Agent, $R) {
  if ("$(Get-KitSetting 'params.learning' 'on')" -eq 'off') { return }
  try { $f = Get-KitPath param-state -Create; Invoke-KitLocked $f { $s = Read-KitParams -Strict; if (-not $s.released) { $s.released = @{} }; if ($R) { $s.released[$Agent] = $R } else { $s.released.Remove($Agent) }; Write-KitAtomic $f ($s | ConvertTo-Json -Depth 8 -Compress) } } catch {}
}
# leasing again within 3 graces of a grace release: it was alive, grace too short
function Test-KitLeaseBack([string]$Agent) {
  $r = if ($Agent) { (Get-KitMember (Read-KitParams).released $Agent) }; if (-not $r) { return }; $now = Get-KitNow; $gap = ($now - [datetime]$r.at).TotalMinutes
  if ($gap -le 3 * [double]$r.grace) { Add-KitParamObs 'idle.graceMinutes' ([double]$r.quiet + $gap) '' 'short' 10 }
  Set-KitLeaseReleased $Agent $null
}
# leases.jsonl: newest half kept past the max
$script:KitLeaseLogMax = 1MB
function Write-KitLeaseLog([string]$Event, [string]$Kind, [string]$Name, $Lease = @{}, [string]$Reason) {
  if (-not $Reason) { $Reason = "$env:KIT_LEASE_REASON" }; if ($Event -eq 'release' -and $Reason -like 'reclaim*') { $Event = 'reclaim' }
  $iso = { param($v) if ($v -is [datetime]) { (Get-KitStamp stored $v) } else { "$v" } }
  $f = [ordered]@{ kind = $Kind; name = $Name; branch = "$($Lease.branch)"; agent = "$($Lease.agent)"; session = "$($Lease.session)"; holder = "$($Lease.holder)"; run = "$($Lease.run)"
    since = & $iso $(if ($Lease.at) { $Lease.at } else { $Lease.since }); seen = & $iso $Lease.seen; reason = $Reason; by = "$(if ($script:KitWho.agent) { $script:KitWho.agent } else { $env:KIT_AGENT })" }
  foreach ($k in @($f.Keys)) { if (-not $f[$k]) { $f.Remove($k) } }
  Write-KitLog leases $Event $f
  try { $lf = Get-KitLogFile leases; if ((Get-Item -LiteralPath $lf).Length -gt $script:KitLeaseLogMax) { Invoke-KitLocked $lf { $ls = [IO.File]::ReadAllLines($lf); Write-KitAtomic $lf ((@($ls | Select-Object -Last ([int]($ls.Count / 2))) -join "`n") + "`n") } } } catch {}
}
function Invoke-KitLeaseReason([string]$Reason, [scriptblock]$Body) { $o = $env:KIT_LEASE_REASON; $env:KIT_LEASE_REASON = $Reason; try { & $Body } finally { $env:KIT_LEASE_REASON = $o } }
# "<kind>|<name>" -> its newest release / reclaim line (status "last used")
function Get-KitLeaseLast {
  $m = @{}; $lf = Get-KitLogFile leases; $fi = Get-Item -LiteralPath $lf -ErrorAction SilentlyContinue; $sig = "$lf|$($fi.Length)|$($fi.LastWriteTimeUtc.Ticks)"
  if ($script:KitLeaseLast -and $script:KitLeaseLast.sig -eq $sig) { return $script:KitLeaseLast.m }   # one parse per log change
  $script:KitLeaseLast = @{ sig = $sig; m = $m }
  if ($fi) { foreach ($x in Get-Content -LiteralPath $lf) { $o = try { $x | ConvertFrom-Json } catch { $null }; if ($o.event -in 'release', 'reclaim') { $m["$($o.kind)|$($o.name)"] = $o } } }
  $m
}
function Format-KitLeaseLast($o) { if ($o) { "$(([datetime]$o.at).ToString('MM-dd HH:mm')) by $(if ($o.agent) { $o.agent } else { '?' }) ($(if ("$($o.reason)" -like "$($o.event)*") { $o.reason } else { "$($o.event)$(if ($o.reason) { ": $($o.reason)" })" }))" } else { 'never' } }
# GPU: exclusive per kind in gpu.exclusive (e.g. emulator lanes)
function Get-KitGpuFile { Join-Path (Get-KitPath runtimes -Create) 'gpu.json' }
function Get-KitGpuState {
  $s = try { Read-KitText (Get-KitGpuFile) | ConvertFrom-Json -AsHashtable } catch { $null }; if ($s -isnot [hashtable]) { $s = @{} }
  $script:KitGpuDropped = @($s.leases | Where-Object { $_ -and -not (Test-KitPid $_.pid $_.pidStart) })   # Save-KitGpuState logs them
  $s.leases = @($s.leases | Where-Object { $_ -and (Test-KitPid $_.pid $_.pidStart) }); $s.waiting = @($s.waiting | Where-Object { $_ -and (Test-KitPid $_.pid $_.pidStart) }); $s
}
function Save-KitGpuState([string]$File, $St) {
  Write-KitAtomic $File ($St | ConvertTo-Json -Depth 5)
  foreach ($d in @($script:KitGpuDropped)) { Write-KitLeaseLog release gpu $d.kind @{ agent = $d.holder; at = $d.at } 'holder process ended' }; $script:KitGpuDropped = @()
}
function Get-KitGpuHolders($St = (Get-KitGpuState)) {
  $ex = Get-KitSetting 'gpu.exclusive' $null; if (-not $ex) { return @() }
  @($St.leases) + @(foreach ($k in @((Get-KitProps $ex).Name)) { $rx = "$((Get-KitMember $ex $k).processes)"; if ($rx) { Get-SysProcs -Name $rx -NoCommandLine | ForEach-Object { @{ kind = $k; holder = "$($_.Name) pid $($_.Id)"; pid = $_.Id } } } })
}
# procs parsed from the table: --query-compute-apps omits graphics (G) users such as emulators
function Get-KitGpuProbe {
  if ($env:KIT_GPU_PROBE) { return (Get-Content $env:KIT_GPU_PROBE -Raw | ConvertFrom-Json -AsHashtable) }
  $r = Invoke-KitExe 'nvidia-smi' @() 20; if ($r.code) { return $null }
  $used = if ("$($r.out)" -match '(\d+)MiB\s*/\s*\d+MiB') { [int]$Matches[1] } else { 0 }
  $q = Invoke-KitExe 'nvidia-smi' @('--query-gpu=memory.free', '--format=csv,noheader,nounits') 20
  $free = if (-not $q.code -and "$($q.out)" -match '(\d+)') { [int]$Matches[1] } else { $null }
  @{ usedMB = $used; freeMB = $free; procs = @(foreach ($m in [regex]::Matches("$($r.out)", '(?m)^\|\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(?:C|G|C\+G)\s+(\S+)\s+(\d+MiB|N/A)')) {
        $id = [int]$m.Groups[1].Value; $n = (Get-Process -Id $id -ErrorAction SilentlyContinue).ProcessName
        @{ pid = $id; name = $(if ($n) { $n } else { $m.Groups[2].Value }); mb = $(if ($m.Groups[3].Value -match '\d+') { [int]$Matches[0] } else { $null }) } }) }
}
# idleExcept = its backend's process regex; another GPU process, or idleMaxMB used with it down, blocks
function Get-KitGpuBusy([string]$Kind, [int]$MinFreeMB = 0) {
  $rx = "$(Get-KitSetting "gpu.exclusive.$Kind.idleExcept" '')"; if (-not $rx -and $MinFreeMB -le 0) { return $null }
  $p = Get-KitGpuProbe
  if (-not $p) {
    if ($rx) { return @{ kind = 'gpu'; holder = 'state unknown (nvidia-smi does not answer)' } }
    if (-not $script:KitGpuNoSmiSaid) { Write-Warning "GPU free-memory check skipped: nvidia-smi does not answer (no NVIDIA GPU?)"; $script:KitGpuNoSmiSaid = $true }; return $null
  }
  $mb = { param($x) "$($x.name) pid $($x.pid) $(if ($null -ne $x.mb) { "$($x.mb) MB" } else { 'using the GPU' })" }
  if ($MinFreeMB -gt 0 -and $null -ne $p.freeMB -and [int]$p.freeMB -lt $MinFreeMB) {
    return @{ kind = 'gpu'; vram = $true; holder = "needs $MinFreeMB MB free GPU memory, $($p.freeMB) MB free (held by $(if (@($p.procs).Count) { @($p.procs | ForEach-Object { & $mb $_ }) -join ', ' } else { 'no listed process' }))" }
  }
  if (-not $rx) { return $null }
  $f = @($p.procs | Where-Object { "$($_.name)" -notmatch $rx }) | Select-Object -First 1
  if ($f) { return @{ kind = 'gpu'; holder = "$($f.name) pid $($f.pid) using $(if ($null -ne $f.mb) { "$($f.mb) MB" } else { 'the GPU' })" } }
  $max = [int](Get-KitSetting "gpu.exclusive.$Kind.idleMaxMB" 512)
  if (-not @($p.procs | Where-Object { "$($_.name)" -match $rx }).Count -and [int]$p.usedMB -gt $max) { return @{ kind = 'gpu'; holder = "$($p.usedMB) MB used (> idleMaxMB $max)" } }
}
# -MinFreeMB: default for gpu.exclusive.<kind>.minFreeMB, waited on even for unlisted kinds
function Use-KitGpu([string]$Kind, [string]$Holder, [int]$ProcessId = $PID, [double]$WaitMinutes = 30, [int]$MinFreeMB = 0) {
  $ex = Get-KitSetting 'gpu.exclusive' $null; $listed = $ex -and $Kind -in @((Get-KitProps $ex).Name)
  $min = if ($MinFreeMB -gt 0) { [int](Get-KitSetting "gpu.exclusive.$Kind.minFreeMB" $MinFreeMB) } else { 0 }
  if (-not $listed -and $min -le 0) { return $true }
  $me = @{ kind = $Kind; holder = $Holder; pid = $ProcessId; pidStart = (Get-KitPidStart $ProcessId); at = (Get-KitStamp) }
  $end = (Get-Date).AddMinutes($WaitMinutes); $said = $false; $f = Get-KitGpuFile; $script:KitGpuRefused = $null
  while ($true) {
    $busy = Get-KitGpuBusy $Kind $min
    $other = Invoke-KitLocked $f {
      $st = Get-KitGpuState; $o = @(@(if ($listed) { Get-KitGpuHolders $st | Where-Object { $_.kind -ne $Kind } }) + @($busy | Where-Object { $_ })) | Select-Object -First 1
      $st.waiting = @($st.waiting | Where-Object { $_.pid -ne $ProcessId }); $script:KitGpuNew = $false
      if ($o) { $st.waiting += $me + @{ heldBy = "$($o.kind) $($o.holder)" } } elseif ($listed) { $old = @($st.leases | Where-Object { $_.kind -ne $Kind -or ($_.pid -ne $ProcessId -and $_.holder -ne $Holder) }); $script:KitGpuNew = $old.Count -eq @($st.leases).Count; $st.leases = $old + $me }   # one per kind + holder (a lane: its boot, then its emulator)
      Save-KitGpuState $f $st; $o
    }
    if (-not $other) { if ($script:KitGpuNew) { Write-KitLeaseLog acquire gpu $Kind @{ agent = $Holder; at = $me.at } }; return $true }
    if (-not $said) { Write-Host "waiting for GPU: held by $($other.kind) $($other.holder)"; $said = $true }
    if ((Get-Date) -ge $end) { Remove-KitGpu -ProcessId $ProcessId; $script:KitGpuRefused = $other; return $false }
    Wait-KitPoll 30
  }
}
# -Holder: for bossy.ps1 release
function Remove-KitGpu([int]$ProcessId = $PID, [string]$Holder) {
  $f = Get-KitGpuFile; if (-not (Test-Path $f)) { return }
  $mine = { param($x) if ($Holder) { $x.holder -eq $Holder } else { $x.pid -eq $ProcessId } }
  $gone = Invoke-KitLocked $f { $st = Get-KitGpuState; $g = @($st.leases | Where-Object { & $mine $_ }); $st.leases = @($st.leases | Where-Object { -not (& $mine $_) }); $st.waiting = @($st.waiting | Where-Object { -not (& $mine $_) }); Save-KitGpuState $f $st; $g }
  foreach ($g in @($gone)) { Write-KitLeaseLog release gpu $g.kind @{ agent = $g.holder; at = $g.at } }
}
# machine-wide named locks (repos[].exclusiveTests, land): FIFO waiters, dead holders dropped
function Get-KitLockFile { Get-KitPath locks -Create }
# alive: its process, or a build its gate started (a killed check leaves its test process running)
function Test-KitLockHolder($H) {
  if (-not $H.pid) { return (-not $script:KitLandSweep -or (Test-KitDirTestsRunning "$($H.dir)" $H) -or (Update-KitLease $H)) }
  if (Test-KitPid $H.pid $H.pidStart) { return $true }
  @(Get-ChildItem (Get-KitGateLedger) -Filter '*.json' -ErrorAction SilentlyContinue | ForEach-Object { try { Get-Content $_.FullName -Raw | ConvertFrom-Json } catch {} } | Where-Object { "$($_.gate)" -eq "$($H.pid)" -and (Test-KitPid $_.pid $_.start) }).Count -gt 0
}
# a land holder in a long foreground kit-tests run writes no transcript (2026-12-03: it lost its turn past beat + grace): a live
# kit-tests.ps1 of its worktree (its kit-tests-src-<pid> snapshot) keeps the turn and restarts the grace clock
function Test-KitDirTestsRunning([string]$Dir, $H) {
  if (-not $Dir -or -not (Test-Path -LiteralPath $Dir)) { return $false }
  $tr = Join-Path (Join-Path $Dir $script:KitPathMap.runtimeDir) $script:KitPathMap.runtime.tmp.TrimEnd('/')
  $on = [bool]@(Get-ChildItem -LiteralPath $tr -Directory -Filter 'kit-tests-src-*' -ErrorAction SilentlyContinue | Where-Object { $sd = $_; $sd.Name -match '-(\d+)$' -and
    @(Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^pwsh' -and $_.StartTime -le $sd.CreationTime.AddSeconds(5) }).Count }).Count   # a reused pid started later
  if ($on -and $H) { Set-KitProp $H seen (Get-KitStamp stored (Get-Date)); if ($null -ne $H.graceLeft) { Set-KitProp $H graceLeft $null; Set-KitProp $H graceMin $null } }
  $on
}
function Get-KitLockState {
  $s = try { Read-KitText (Get-KitLockFile) | ConvertFrom-Json -AsHashtable } catch { $null }; if ($s -isnot [hashtable]) { $s = @{} }
  $h = if ($s.held -is [hashtable]) { $s.held } else { @{} }
  $script:KitLockDropped = @(foreach ($k in @($h.Keys)) { if (-not (Test-KitLockHolder $h[$k])) { $h[$k]; $h.Remove($k) } })
  @{ held = $h; waiting = @($s.waiting | Where-Object { $_ -and (Test-KitLockHolder $_) }) }
}
function Save-KitLockState($St) {
  Write-KitAtomic (Get-KitLockFile) ($St | ConvertTo-Json -Depth 5)
  foreach ($d in @($script:KitLockDropped)) { Write-KitLeaseLog release lock $d.lock @{ agent = $d.holder; at = $d.at } 'holder process ended' }; $script:KitLockDropped = @()
}
function Remove-KitLock([string]$Name, [int]$ProcessId = $PID) {
  $f = Get-KitLockFile; if (-not (Test-Path $f)) { return }
  $h = Invoke-KitLocked $f { $st = Get-KitLockState; $st.waiting = @($st.waiting | Where-Object { $_.pid -ne $ProcessId }); $x = $st.held[$Name]; if ($x -and $x.pid -eq $ProcessId) { $st.held.Remove($Name) } else { $x = $null }; Save-KitLockState $st; $x }
  if ($h) { Write-KitLeaseLog release lock $Name @{ agent = $h.holder; at = $h.at }; Add-KitParamObs 'gate.waitMinutes' ((Get-Date) - [datetime]$h.at).TotalMinutes "lock:$Name" -Default 90 }
}
# bossy.ps1 supervise GPU line; -AutoFix drops (and logs) leases of ended processes
function Get-KitSuperviseGuardGpu([switch]$AutoFix) {
  $st = Get-KitGpuState; $h = @(Get-KitGpuHolders $st)
  if ($AutoFix -and @($script:KitGpuDropped).Count) { $f = Get-KitGpuFile; Invoke-KitLocked $f { Save-KitGpuState $f (Get-KitGpuState) } }
  if ($h.Count -or $st.waiting.Count) { "gpu: $(if ($h.Count) { "held by $(@($h | ForEach-Object { "$($_.kind) $($_.holder)" }) -join ', ')" } else { 'free' })$(@($st.waiting | ForEach-Object { "; waiting for GPU: $($_.kind) $($_.holder) (held by $($_.heldBy))" }) -join '')" }
}

function Invoke-KitExe([string]$Exe, [string[]]$A, [Alias('TimeoutSeconds')][int]$TimeoutSec = 60, [string]$Raw, [string]$Cwd, [string]$In) {   # -Raw: arguments as is; -In: stdin text (command line caps at 32k)
  $res = { param($c, $o, $e, $t = $false) [pscustomobject]@{ code = $c; out = $o; err = $e; timedOut = $t } }
  $cmd = Get-Command $Exe -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd.CommandType -eq 'ExternalScript') { $app = Get-Command $Exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1; if ($app) { $cmd = $app } }   # an npm .ps1 shim: its .cmd keeps the timeout
  if (-not $cmd) { return & $res 127 '' "$Exe is not on PATH" }
  if ($cmd.CommandType -ne 'Application') {
    if ($Cwd) { Push-Location -LiteralPath $Cwd }
    try { $o = @(if ($PSBoundParameters.ContainsKey('In')) { $In | & $Exe @A 2>&1 } else { & $Exe @A 2>&1 }); $c = [int]$LASTEXITCODE } finally { if ($Cwd) { Pop-Location } }
    $so = @(); $se = @()
    foreach ($x in $o) { if ($x -is [Management.Automation.ErrorRecord]) { $se += "$x" } else { $so += "$x" } }
    return & $res $c ($so -join "`n") ($se -join "`n")
  }
  $feed = $PSBoundParameters.ContainsKey('In'); $h = Start-KitExe $cmd.Source $A $Raw $Cwd -Feed:$feed; $h.exe = $Exe; $p = $h.p
  if ($feed) {   # async + timed: a child that never reads stdin must not hang the write
    try { if (-not $p.StandardInput.WriteAsync($In).Wait($TimeoutSec * 1000)) { Stop-KitProcessTree $p; return & $res -1 '' "$Exe timed out after $TimeoutSec s (stdin not read)" $true }; $p.StandardInput.Close() } catch [IO.IOException] {} catch [AggregateException] {}
  }
  Receive-KitExe $h ([math]::Max(1.0, $TimeoutSec - ((Get-Date) - $h.at).TotalSeconds))
}
# an application started now, its output collected later (Receive-KitExe): supervise overlaps a slow child with its own work
function Start-KitExe([string]$Path, [string[]]$A, [string]$Raw, [string]$Cwd, [switch]$Feed) {
  if (-not [IO.Path]::IsPathRooted($Path)) { $app = Get-Command $Path -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1; if ($app) { $Path = $app.Source } }   # a name on PATH (python, pwsh)
  $si = [Diagnostics.ProcessStartInfo]::new($Path)
  if ($Raw) { $si.Arguments = $Raw } else { foreach ($x in @($A)) { $si.ArgumentList.Add([string]$x) } }
  if ($Cwd) { $si.WorkingDirectory = $Cwd }
  $si.RedirectStandardOutput = $si.RedirectStandardError = $si.CreateNoWindow = $true; $si.UseShellExecute = $false
  $si.StandardOutputEncoding = $si.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
  if ($Feed) { $si.RedirectStandardInput = $true; $si.StandardInputEncoding = [Text.UTF8Encoding]::new($false) }
  $p = [Diagnostics.Process]::Start($si)
  @{ p = $p; exe = $Path; at = Get-Date; so = $p.StandardOutput.ReadToEndAsync(); se = $p.StandardError.ReadToEndAsync() }   # readers first: a full stdout pipe would block the stdin write
}
# -> Invoke-KitExe's result; $TimeoutSec counts from now
function Receive-KitExe($H, [int]$TimeoutSec = 60) {
  $p = $H.p
  if (-not $p.WaitForExit($TimeoutSec * 1000)) { Stop-KitProcessTree $p; return [pscustomobject]@{ code = -1; out = ''; err = "$($H.exe) timed out after $TimeoutSec s"; timedOut = $true } }
  $p.WaitForExit()
  [pscustomobject]@{ code = $p.ExitCode; out = $H.so.Result.TrimEnd(); err = $H.se.Result.TrimEnd(); timedOut = $false }
}
$script:KitNoConnect = '(?i)could not resolve|no such host|connection refused|unreachable|dial tcp'
$script:KitTransient = $script:KitNoConnect + '|timed? ?out|connection (reset|closed|aborted)|\bEOF\b|TLS handshake|temporar|\b(429|50[0234])\b|bad gateway|service unavailable|too many requests'
function Test-KitTransient($Text, [switch]$Connect) {
  for ($x = $Text.Exception; $x; $x = $x.InnerException) {
    $c = "$($x.SocketErrorCode)$($x.HttpRequestError)"
    if ($c -match '^(HostNotFound|ConnectionRefused|\w+Unreachable|TryAgain|NameResolutionError|ConnectionError)$' -or (-not $Connect -and ($c -match '^(ConnectionReset|ConnectionAborted|TimedOut)$' -or
        $x -is [TimeoutException] -or $x -is [Threading.Tasks.TaskCanceledException] -or [int]$(if ($x.StatusCode) { $x.StatusCode } else { $x.Response.StatusCode }) -in 429, 500, 502, 503, 504))) { return $true }
  }
  "$(if ($Text.Exception) { $Text.Exception.Message } else { $Text })" -match $(if ($Connect) { $script:KitNoConnect } else { $script:KitTransient })
}
function Get-KitNetTimeout([string]$Cli = '') { if ($env:KIT_NET_TIMEOUT_SEC) { [int]$env:KIT_NET_TIMEOUT_SEC } else { [int](Get-KitParam 'net.timeoutSec' $null $Cli) } }
# net.timeoutSec learned per CLI or -Bucket; a timeout -> next call waits x1.5 (RFC 6298)
function Invoke-KitNetExe([string]$Exe, [string[]]$A, [string]$Bucket) {
  $cli = if ($Bucket) { $Bucket } else { [IO.Path]::GetFileNameWithoutExtension($Exe).ToLower() }; $t0 = Get-KitNetTimeout $cli; $t = [int]($t0 * $(if ($script:KitNetBackoff) { 1.5 } else { 1 })); $script:KitNetBackoff = $false
  $sw = [Diagnostics.Stopwatch]::StartNew(); $r = Invoke-KitExe $Exe $A $t; $null = Add-KitNetCount
  if (-not $r.timedOut -and $r.code -ne 127) { Add-KitParamObs 'net.timeoutSec' $sw.Elapsed.TotalSeconds $cli -Default 60 } elseif ($r.timedOut) { $script:KitNetBackoff = $true; if (-not $env:KIT_NET_TIMEOUT_SEC) { Add-KitParamObs 'net.timeoutSec' $t0 $cli 'timeout' 60 } }
  $r
}
# hang retries capped at 10% of network calls (10 min window, at least 1/min): no retry storm on a dead host
function Add-KitNetCount([switch]$Retry, [switch]$Check) {
  $f = Get-KitPath net-budget -Create; $m = (Get-Date).ToString('yyyyMMddHHmm'); $ok = $true; $lk = $null
  for ($i = 0; $i -lt 20 -and -not ($lk = Open-KitLockFile "$f.lock"); $i++) { [void][Threading.Thread]::Yield() }
  if (-not $lk) { return $true }   # busy: best effort (20 tries, no sleep), never waits on a network call
  try { $s = try { Read-KitText $f | ConvertFrom-Json -AsHashtable } catch { @{} }; if (-not $s) { $s = @{} }
    foreach ($k in @($s.Keys)) { if ([long]$k -lt [long](Get-Date).AddMinutes(-10).ToString('yyyyMMddHHmm')) { $s.Remove($k) } }
    if ($Check) { $c = ($s.Values | ForEach-Object { [int]$_.c } | Measure-Object -Sum).Sum; $rt = ($s.Values | ForEach-Object { [int]$_.r } | Measure-Object -Sum).Sum; $ok = [int]$s[$m].r -lt 1 -or $rt -lt 0.1 * $c }
    if ($ok) { if (-not $s[$m]) { $s[$m] = @{ c = 0; r = 0 } }; if ($Retry) { $s[$m].r = [int]$s[$m].r + 1 } else { $s[$m].c = [int]$s[$m].c + 1 }; Write-KitAtomic $f ($s | ConvertTo-Json -Compress) }
  } catch {} finally { Close-KitLockFile $lk "$f.lock" }
  $ok
}
# 0, or the seconds to wait after a rate limit (429): Retry-After, else X-RateLimit-Reset (epoch s / ms), else $Default; 1-90 s
function Get-KitRateWait([string]$Text, [int]$Default) {
  if ($Text -notmatch '(?i)(?:\bhttp|\bstatus(?: code)?|\bcode|\berror)\W{0,3}429\b|(?<![\w-])429\W{0,3}too many|too many requests|rate limit (?:reached|exceeded)') { return 0 }   # never an id like CU-429
  $s = if ($Text -match '(?i)retry-after\W+(\d+)') { [int]$Matches[1] } elseif ($Text -match '(?i)x-ratelimit-reset\W+(\d{10,13})') { $e = [long]$Matches[1]; if ($e -gt 1e12) { $e = [long]($e / 1000) }; [int]($e - [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) + 1 } else { $Default }
  [math]::Min(90, [math]::Max(1, $s))
}
function Wait-KitPoll([int]$Seconds) { Start-Sleep -Milliseconds $(if ($env:KIT_POLL_MS) { [int]$env:KIT_POLL_MS } else { 1000 * $Seconds }) }   # KIT_POLL_MS: the tests' fake clock
function Invoke-KitRetry([scriptblock]$Call, [int]$Tries = $(if ($env:KIT_NET_TRIES) { [int]$env:KIT_NET_TRIES } else { 3 }), [switch]$Connect) {
  $delay = 2; $rl = 0
  for ($i = 1; ; $i++) {
    $r = & $Call
    if ($r.code -and $rl -lt 6 -and ($w = Get-KitRateWait "$($r.err) $($r.out)" $delay)) { $rl++; $i--; Wait-KitPoll $w; $delay = [math]::Min(60, $delay * 3); continue }   # a 429 was refused, never done: writes retry too
    if ($r.code -eq 0 -or $i -ge $Tries -or -not (($r.timedOut -and -not $Connect) -or (Test-KitTransient "$($r.err) $($r.out)" -Connect:$Connect))) { return $r }
    if ($r.timedOut -and -not (Add-KitNetCount -Retry -Check)) { $r.err = "$($r.err) (hang retry budget spent: 10% of the calls of the last 10 min)".Trim(); return $r }
    Start-Sleep -Seconds $delay; $delay *= 3
  }
}

function New-DirLink([string]$Path, [string]$Target) {
  if ($KitIsWindows) { cmd /c mklink /J "$Path" "$Target" | Out-Null; if ($LASTEXITCODE) { throw "New-DirLink: mklink /J $Path -> $Target failed ($LASTEXITCODE)" } }
  else { New-Item -ItemType SymbolicLink -Path $Path -Value $Target | Out-Null }
}
function Remove-DirLink([string]$Path) {
  if ($KitIsWindows) { cmd /c rmdir "$Path" | Out-Null }
  else { & /bin/rm -f -- "$($Path.TrimEnd('/'))" }
}

function Set-NodeModules([string]$To, [string]$From, [string]$SrcRoot, [string]$WtRoot) {
  $norm = { param($x) [IO.Path]::GetFullPath($x).TrimEnd('\', '/') }   # a\.\x == a\x
  $To = & $norm $To; $From = & $norm $From; $SrcRoot = & $norm $SrcRoot; $WtRoot = & $norm $WtRoot
  $tgtOf = { param($i) $x = "$(@($i.Target)[0])"; if (-not [IO.Path]::IsPathRooted($x)) { $x = [IO.Path]::GetFullPath((Join-Path (Split-Path $i.FullName) $x)) }; $x.TrimEnd('\', '/') }
  $inSrc = { param($x) $x.StartsWith($SrcRoot + [IO.Path]::DirectorySeparatorChar, 'OrdinalIgnoreCase') -or $x.StartsWith($SrcRoot + '/', 'OrdinalIgnoreCase') }
  $ls = { param($d) Get-ChildItem -LiteralPath $d -Force -ErrorAction SilentlyContinue }
  $entries = @(& $ls $From)
  $ws = @(foreach ($e in $entries) {
      if ($e.LinkType -and (& $inSrc (& $tgtOf $e))) { $e }
      elseif ($e.Name.StartsWith('@') -and -not $e.LinkType -and $e.PSIsContainer) { & $ls $e.FullName | Where-Object { $_.LinkType -and (& $inSrc (& $tgtOf $_)) } }
    })
  $mk = { param($path, $target) $null = New-Item -ItemType $(if ($KitIsWindows) { 'Junction' } else { 'SymbolicLink' }) -Path $path -Value $target }
  $item = Get-Item -LiteralPath $To -Force -ErrorAction SilentlyContinue
  if (-not $ws.Count) {
    if ($item -and $item.LinkType -and (& $tgtOf $item) -eq $From) { return $false }
    if ($item) { Remove-NodeModules $To }
    New-DirLink $To $From; return $true
  }
  $marker = Join-Path $To '.kit-farm.json'; $want = "$From|$WtRoot"
  if ($item -and -not $item.LinkType -and (Test-Path $marker) -and (Get-Content $marker -Raw).Trim() -eq $want) { return $false }
  if ($item) { Remove-NodeModules $To }
  New-Item -ItemType Directory -Force $To | Out-Null
  $add = { param($e, $dest)
    if ($e.LinkType) { $x = & $tgtOf $e; if (& $inSrc $x) { $m = $WtRoot + $x.Substring($SrcRoot.Length); if (Test-Path $m) { $x = $m } }; & $mk $dest $x }
    elseif ($e.PSIsContainer) { & $mk $dest $e.FullName }
    else { Copy-Item -LiteralPath $e.FullName $dest }
  }
  foreach ($e in $entries) {
    $dest = Join-Path $To $e.Name
    if ($e.Name.StartsWith('@') -and -not $e.LinkType -and $e.PSIsContainer) {
      New-Item -ItemType Directory -Force $dest | Out-Null
      foreach ($c in (& $ls $e.FullName)) { & $add $c (Join-Path $dest $c.Name) }
    } else { & $add $e $dest }
  }
  Set-Content -LiteralPath $marker $want
  $true
}
function Remove-NodeModules([string]$Path) {
  $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
  if (-not $item) { return }
  if ($item.LinkType) { Remove-DirLink $Path; return }
  $unlink = { param($x) if ($KitIsWindows) { [IO.Directory]::Delete($x) } else { Remove-DirLink $x } }
  $kids = @(Get-ChildItem -LiteralPath $Path -Force)
  $no = { param($x, $why) throw "Remove-NodeModules: $x $why - $Path is not a link farm, nothing deleted" }
  foreach ($c in $kids) {
    if ($c.PSIsContainer -and -not $c.LinkType) {
      if (-not $c.Name.StartsWith('@')) { & $no $c.FullName 'is a real folder' }
      $real = @(Get-ChildItem -LiteralPath $c.FullName -Force | Where-Object { -not $_.LinkType }) | Select-Object -First 1
      if ($real) { & $no $real.FullName 'is not a link' }
    }
  }
  foreach ($c in $kids) {
    if ($c.LinkType) { & $unlink $c.FullName }
    elseif ($c.PSIsContainer) { foreach ($g in Get-ChildItem -LiteralPath $c.FullName -Force) { if ($g.LinkType) { & $unlink $g.FullName } else { throw "Remove-NodeModules: $($g.FullName) is not a link, not deleted" } }; Remove-Item -LiteralPath $c.FullName -Force }
    else { Remove-Item -LiteralPath $c.FullName -Force }
  }
  Remove-Item -LiteralPath $Path -Force
}
function Get-DirLinks([string]$Dir, [int]$Depth = 4) {
  if ($KitIsWindows) { Get-ChildItem $Dir -Recurse -Depth $Depth -Directory -Attributes ReparsePoint -ErrorAction SilentlyContinue }
  else { Get-ChildItem $Dir -Recurse -Depth $Depth -Force -ErrorAction SilentlyContinue | Where-Object { $_.LinkType -eq 'SymbolicLink' -and (Test-Path -PathType Container $_.FullName) } }
}

function Resolve-Tool {
  foreach ($n in $args) { $c = Get-Command $n -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1; if ($c) { return $c.Source } }
  $null
}

# one time format per use (kitbag.py kit_stamp): stored UTC ISO ms · file / dir UTC yyyyMMdd-HHmmss (day yyyyMMdd) · display local
function Get-KitStamp([ValidateSet('stored', 'file', 'day', 'display')][string]$Kind = 'stored', $At = [datetime]::UtcNow) {
  $u = if ($At -is [datetimeoffset]) { $At.UtcDateTime } else { ([datetime]$At).ToUniversalTime() }; $At = $u; switch ($Kind) { 'stored' { $u.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'") } 'file' { $u.ToString('yyyyMMdd-HHmmss') } 'day' { $u.ToString('yyyyMMdd') } 'display' { $At.ToLocalTime().ToString('yyyy-MM-dd HH:mm') } }
}
function Get-Python {
  if (-not $KitIsWindows) { $p = Resolve-Tool python3 python; if ($p) { return $p }; return 'python3' }
  if ($script:KitPythonExe) { return $script:KitPythonExe }
  # a .bat shim (pyenv-win) runs through cmd.exe: ( ) & | broke args (exit 255)
  $exe = 'python'; $shim = Resolve-Tool python
  if ($shim -match '\.(bat|cmd)$') { $real = "$(& $shim -c 'import sys; print(sys.executable)' 2>$null | Select-Object -Last 1)".Trim(); if ($real -and (Test-Path -LiteralPath $real)) { $exe = $real } }
  $script:KitPythonExe = $exe; $exe
}

# -WarnSkip: an unrun check warns; -Target / -CodeOnly: docs.<kind>.code (task-items.ps1 Assert-KitCode)
function Test-KitProse([string]$Kind, [string]$Text, [string]$Path, [switch]$WarnSkip, [string]$Target, [switch]$CodeOnly, [string]$Drop) {
  $skip = { param($why) if ($WarnSkip) { Write-Warning "[prose] $Kind`: not checked: $why (kitbag.py prose --kind $Kind)" }; @() }
  $kt = $KitCmd.kitbag; if (-not $kt -or -not (Test-Path $kt)) { return (& $skip "kitbag.py not found ($kt)") }
  $pyExe = try { Get-Python } catch { $null }; if (-not $pyExe) { return (& $skip 'python not found') }
  $tmp = $null
  if (-not $Path) { $tmp = Join-Path (Get-KitTemp) "kit-prose-$PID-$([guid]::NewGuid().ToString('N').Substring(0, 6)).md"; [IO.File]::WriteAllText($tmp, $Text); $Path = $tmp }
  $lec = $global:LASTEXITCODE   # kitbag's exit 1 on findings is no exit code of the caller
  $cx = @(if ($Target) { '--target', $Target }; if ($CodeOnly) { '--code-only' })
  try { $r = & $pyExe -X utf8 $kt prose --kind $Kind $Path --json @cx 2>$null | ConvertFrom-Json; $prc = $global:LASTEXITCODE } catch { $r = $null; $prc = "$_" } finally { if ($tmp) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }; $global:LASTEXITCODE = $lec }
  if (-not $r) { return (& $skip "kitbag.py prose gave no JSON (exit $prc)") }
  $found = @($r.findings | Where-Object { $_ -and -not ($Drop -and $_ -match $Drop) })   # -Drop: a rule another check owns
  foreach ($f in $found) { Write-Warning "[prose] $Kind`: $f (templates.md ""Writing standards"": rewrite, nothing was cut)" }
  $found
}
function Start-Detached([string]$FilePath, [string[]]$ArgumentList = @(), [string]$WorkingDirectory = (Get-Location).Path, [string]$Log) {
  if ($KitIsWindows) { $null = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -WorkingDirectory $WorkingDirectory -WindowStyle Hidden; return }
  if (-not $Log) { $Log = Join-Path (Get-KitTemp) "kit-bg-$([IO.Path]::GetFileNameWithoutExtension($FilePath))-$PID.log" }
  $psi = [Diagnostics.ProcessStartInfo]::new('/bin/sh'); $psi.UseShellExecute = $false
  $script = 'cd "$1" || exit 1; log=$2; shift 2; s=; command -v setsid >/dev/null 2>&1 && s=setsid; $s nohup "$@" >"$log" 2>&1 </dev/null &'
  foreach ($a in @('-c', $script, 'sh', $WorkingDirectory, $Log, $FilePath) + @($ArgumentList)) { $psi.ArgumentList.Add([string]$a) }
  ([Diagnostics.Process]::Start($psi)).WaitForExit()
}

# ----- adapters (docs/reference/adapters.md): kind -> name -> verb -> { param($a, $verb) }; '*' = any verb
if (-not $global:KitAdapters) { $global:KitAdapters = @{} }
function Register-KitAdapter([string]$Kind, [string]$Name, [hashtable]$Verbs) { if (-not $KitAdapters[$Kind]) { $KitAdapters[$Kind] = @{} }; $KitAdapters[$Kind][$Name] = $Verbs }
function Invoke-KitAdapter([string]$Kind, [string]$Name, [string]$Verb, [hashtable]$a = @{}) {
  $ad = $KitAdapters[$Kind][$Name]; $f = if (-not $ad) { $null } elseif ($ad.ContainsKey($Verb)) { $ad[$Verb] } else { $ad['*'] }
  if (-not $ad -and $Name) { throw "$Kind ${Name}: no such adapter (docs/reference/adapters.md)" }
  if (-not $f -and $ad.caps) { throw "UNSUPPORTED $Kind/$Name/$Verb (check Test-KitCap first, docs/reference/adapters.md)" }
  if (-not $f) { Write-Warning "$Kind ($Name): no adapter or verb $Verb (docs/reference/adapters.md)"; return $null }
  if ($env:KIT_API_LEDGER) { Add-KitApiCall $Kind $Verb }
  & $f $a $Verb
}
# a capability: config <kind>.caps.<cap> false switches it off; else the adapter's caps entry
# (hashtable or a scriptblock returning one), else its verb (cap name -> kebab verb: commentEdit -> comment-edit)
function Test-KitCap([string]$Kind, [string]$Name, [string]$Cap) {
  $ad = $KitAdapters[$Kind][$Name]; if (-not $ad -or (Get-KitSetting "$Kind.caps.$Cap" $true) -eq $false) { return $false }
  $c = $ad.caps; if ($c -is [scriptblock]) { $c = & $c }
  if ($c -is [hashtable] -and $c.ContainsKey($Cap)) { return [bool]$c[$Cap] }
  $ad.ContainsKey(($Cap -creplace '([A-Z])', '-$1').ToLower())
}
# a config command line -> argv: quotes group, {name} = $a.name
function Split-KitCommand([string]$Line, [hashtable]$a) { @([regex]::Matches($Line, '"([^"]*)"|''([^'']*)''|(\S+)') | ForEach-Object { [regex]::Replace($_.Groups[1].Value + $_.Groups[2].Value + $_.Groups[3].Value, '\{(\w+)\}', { param($m) [string]$a[$m.Groups[1].Value] }) }) }
function Invoke-KitCommand([string]$Kind, $Commands, [string]$Verb, [hashtable]$a) {
  $line = [string]$(if ($Commands) { (Get-KitMember $Commands $Verb) }); if (-not $line) { Write-Warning "$Kind (command): no commands.$Verb in kit.local.json"; return $null }
  $t = Split-KitCommand $line $a
  $r = Invoke-KitRetry { Invoke-KitNetExe $t[0] @($t | Select-Object -Skip 1) } -Connect:($Verb -match 'create|merge|comment|attach|publish')
  if ($r.code) { $global:KitHostFailed = $true; $global:KitHostError = "$Verb exit $($r.code): $($r.err)"; Write-Warning "$Kind (command) $Verb failed (exit $($r.code)): $($r.err)"; return $null }
  $o = "$($r.out)".Trim(); if ($o -match '^[\[{]') { try { return ($o | ConvertFrom-Json) } catch {} }; $o
}
function Invoke-KitHttp([string]$Method, [string]$Uri, $Body, [hashtable]$Headers = @{}) {
  $p = @{ Method = $Method; Uri = $Uri; Headers = $Headers; TimeoutSec = (Get-KitNetTimeout) }
  if ($Method -eq 'GET') { $p.MaximumRetryCount = 2; $p.RetryIntervalSec = 3 }
  if ($null -ne $Body) { $p.Body = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Depth 20 -Compress)); $p.ContentType = 'application/json' }
  for ($rl = 0; ; $rl++) {   # a 429 (refused, never done): wait per its headers, 6 times max
    $global:KitHttpCode = 0; try { return Invoke-RestMethod @p } catch { $h = $_.Exception.Response.Headers
      if ([int]$_.Exception.Response.StatusCode -eq 429 -and $rl -lt 6) { Wait-KitPoll (Get-KitRateWait "http 429$(if ($h.RetryAfter.Delta) { " retry-after $([int]$h.RetryAfter.Delta.TotalSeconds)" })$(try { " x-ratelimit-reset $(@($h.GetValues('X-RateLimit-Reset'))[0])" } catch { '' })" (2 * [math]::Pow(3, $rl))); continue }
      $global:KitHostFailed = $true; $global:KitHttpCode = [int]$_.Exception.Response.StatusCode; $global:KitHostError = "http $Method $($Uri -replace '\?.*'):$($_.Exception.Message) $($_.ErrorDetails.Message)".Trim(); Write-Warning "http $Method $($Uri -replace '\?.*') failed: $($_.Exception.Message)"; return $null } }
}
# testTraffic (owner 2026-12-02; kit-config.mjs testMark): kit requests to an env name <run>/<agent>: @{ headers; ua }; $null = off
function Get-KitTestMark {
  if ((Get-KitSetting 'testTraffic.mark' $true) -eq $false) { return $null }
  $id = (@($env:KIT_RUN, $(if ($env:CLAUDE_AGENT) { $env:CLAUDE_AGENT } else { $env:KIT_AGENT })) | Where-Object { $_ }) -join '/'; if (-not $id) { $id = 'main' }
  $id = $id -replace '[^\w./-]', '-'; $hn = "$(Get-KitSetting 'testTraffic.header' 'X-Kit-Test')"; if ($hn -notmatch '^[A-Za-z0-9-]+$') { $hn = 'X-Kit-Test' }
  @{ id = $id; headers = @{ $hn = $id }; ua = "Mozilla/5.0 PowerShell/$($PSVersionTable.PSVersion) $(Get-KitSetting 'testTraffic.userAgent' 'kit-test') ($id)" }
}
function Get-KitAuth([string]$Env, [string]$Kind = 'bearer') {
  $t = [Environment]::GetEnvironmentVariable($Env); if (-not $t) { return @{} }
  @{ Authorization = switch ($Kind) { 'basic' { 'Basic ' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($(if ($t -match ':') { $t } else { ":$t" }))) } 'token' { "token $t" } default { "Bearer $t" } } }
}
# ---- status: one row per agent and workflow run, from files only; no LLM, no network
# <Claude project dir>/<session>/subagents/workflows/<run>
function Get-KitWorkflowDirs([string]$Session) {
  @((Invoke-KitAdapter transcript claude root).dir) | ForEach-Object { Get-ChildItem $_ -Directory -ErrorAction SilentlyContinue } | Where-Object { -not $Session -or $_.Name -eq $Session } | ForEach-Object { Get-ChildItem (Join-Path $_.FullName 'subagents/workflows') -Directory -ErrorAction SilentlyContinue }
}
# launch records by run id or wfDir, plus the record-args step's "RECORDED <leaf> <run> (fnv <h>)" within 30 min
function Get-KitWorkflowRecords($Dir, $Events, $Launches) {
  @($Launches | Where-Object { $_.runId -eq $Dir.Name -or ($_.wfDir -and (Split-Path "$($_.wfDir)" -Leaf) -eq $Dir.Name) })
  $m = @($Events | Where-Object type -eq 'result' | ForEach-Object { [regex]::Match("$($_.result.output)", 'RECORDED (\S+) (\S+) \(fnv (\w+)\)') } | Where-Object Success)[0]
  if ($m) { $Launches | Where-Object { "$($_.fnv)" -eq $m.Groups[3].Value -and $_.run -eq $m.Groups[2].Value -and (Split-Path "$($_.script)" -Leaf) -eq $m.Groups[1].Value -and [math]::Abs(([datetime]$_.at - $Dir.CreationTime).TotalMinutes) -le 30 } | Select-Object -First 1 }
}
# no end marker (TaskStop, restart): completed, or quiet and every holder gone (none: every Claude process younger)
function Get-KitWorkflowStop($Dir, $Records) {
  if (@($Records | Where-Object completed).Count) { return 'completed' }
  if (Test-KitRunLive $Dir $Records) { return }   # bossy adapters/supervise-resources.ps1
  $h = @($Records | Where-Object holderPid); if ($h.Count) { if (-not @($h | Where-Object { (Test-KitHolder $_) -ne $false }).Count) { 'session gone' }; return }
  if (-not @($Records).Count -and ($cs = @(Get-KitClaudeStarts)).Count -and -not @($cs | Where-Object { $_ -le $Dir.CreationTime }).Count) { 'session gone' }   # no Claude process found: unknown
}
# a workflow folder's newest journal / transcript write (the folder's own time moves only when a file is added)
function Get-KitWorkflowLastWrite($Dir) { $m = (@(Get-ChildItem -LiteralPath "$Dir" -Filter '*.jsonl' -File -ErrorAction SilentlyContinue) | Measure-Object LastWriteTime -Maximum).Maximum; if ($m) { [datetime]$m } else { (Get-Item -LiteralPath "$Dir").CreationTime } }
# workflow folders written in $Hours, newest write last (a folder's own time missed a long run's later writes)
function Get-KitRecentWorkflowDirs([string]$Session, [double]$Hours = 48, [int]$Max = 12) { $cut = (Get-Date).AddHours(-$Hours)
  @(Get-KitWorkflowDirs $Session | Where-Object { $_.LastWriteTime -gt $cut.AddDays(-7) } | ForEach-Object { $lw = Get-KitWorkflowLastWrite $_; if ($lw -gt $cut) { $_ | Add-Member -Force NoteProperty KitLastWrite $lw -PassThru } } | Sort-Object KitLastWrite | Select-Object -Last $Max) }
# THE run state (Runs band, usage, supervise close; a live holder is no live run): ended | paused | stopped | running (a write within
# supervise.stuckMinutes) | stuck (a step still open, quiet under 3x) | stale (no end record and quiet: crashed or ended unrecorded)
function Get-KitRunState($Dir, $Records, $Events, [datetime]$Now = (Get-Date)) {
  if (@($Events | Where-Object { $_.type -in 'finished', 'completed', 'done' }).Count -or @($Records | Where-Object completed).Count) { return 'ended' }
  if (@($Records | Where-Object paused).Count) { return 'paused' }
  if (Get-KitWorkflowStop $Dir $Records) { return 'stopped' }
  $q = ($Now - (Get-KitWorkflowLastWrite $Dir)).TotalMinutes; $sm = [double](Get-KitParam 'supervise.stuckMinutes')
  $open = @(Get-JournalRunning @($Events | Where-Object type -eq 'started') @($Events | Where-Object type -eq 'result' | ForEach-Object agentId)).Count
  if (-not $open -and @($Events)[-1].type -eq 'result' -and "$(@($Events | Where-Object type -eq 'started')[-1].phase)" -eq 'Learn') { return 'ended' }   # the harness writes no end event: Learn is the last phase
  if ($q -lt $sm) { 'running' } elseif ($open -and $q -lt 3 * $sm) { 'stuck' } else { 'stale' }
}
# supervise -AutoFix closes a stale run's record: no open step, no live session or quiet 6x stuckMinutes (CI / merge waits)
function Test-KitRunCloseable($Dir, $Records, $Events, [datetime]$Now = (Get-Date)) {
  if ((Get-KitRunState $Dir $Records $Events $Now) -ne 'stale') { return $false }
  if (@(Get-JournalRunning @($Events | Where-Object type -eq 'started') @($Events | Where-Object type -eq 'result' | ForEach-Object agentId)).Count) { return $false }
  -not @($Records | Where-Object { $_ -and (Test-KitHolder $_) -eq $true }).Count -or ($Now - (Get-KitWorkflowLastWrite $Dir)).TotalMinutes -ge 6 * [double](Get-KitParam 'supervise.stuckMinutes')
}
function Get-KitClaudeStarts { @(Get-Process -ErrorAction SilentlyContinue | Where-Object ProcessName -match '^claude' | ForEach-Object { try { $_.StartTime } catch {} }) }
# a broken file is skipped
# -MaxAgeHours: only files written within it (a row's time never passes its file's)
function Read-KitJsonFiles([string]$Dir, [string]$Filter = '*.json', [double]$MaxAgeHours = 0) {
  if (-not $Dir) { return }
  $mk = "$Dir|$Filter$(if ($MaxAgeHours) { "|$MaxAgeHours" })"; $memo = $script:KitJsonMemo; $was = if ($null -ne $memo) { $memo[$mk] }; $now = if ($null -ne $memo) { @{} }
  $fl = @(Get-ChildItem -LiteralPath $Dir -Filter $Filter -File -ErrorAction SilentlyContinue); if ($MaxAgeHours) { $old = [datetime]::UtcNow.AddHours(-$MaxAgeHours); $fl = @($fl | Where-Object { $_.LastWriteTimeUtc -gt $old }) }; $got = [object[]]::new($fl.Count); $ri = [Collections.Generic.List[int]]::new(); $rt = [Collections.Generic.List[string]]::new()
  for ($fi = 0; $fi -lt $fl.Count; $fi++) { $f = $fl[$fi]; $m = if ($was) { $was[$f.FullName] }
    if ($m -and $m.t -eq $f.LastWriteTimeUtc.Ticks -and $m.n -eq $f.Length) { $now[$f.FullName] = $m; $got[$fi] = $m; continue }
    $t = (& { try { [IO.File]::ReadAllText($f.FullName) } catch { '' } }).Trim()   # its path as the last key (Add-Member: 1 ms a file)
    if ($t -match '^\{[\s\S]*\}$' -and $t -notmatch '(?i)"file"\s*:') { $b = $t.Substring(0, $t.Length - 1).TrimEnd(); $t = $b + $(if ($b -ne '{') { ',' }) + '"file":"' + $f.FullName.Replace('\', '\\').Replace('"', '\"') + '"}' }
    if ($t) { $ri.Add($fi); $rt.Add($t) } }
  # one parse for all (1.1k board files: 1.9 s -> 0.4 s); a broken file: each alone, it skipped
  $all = if ($rt.Count) { try { ConvertFrom-Json -InputObject ("[`n" + ($rt -join "`n,`n") + "`n]") -NoEnumerate } catch { $null } }
  for ($j = 0; $j -lt $ri.Count; $j++) { $f = $fl[$ri[$j]]
    $o = if ($null -ne $all -and $all.Count -eq $ri.Count) { $all[$j] } else { try { $rt[$j] | ConvertFrom-Json } catch { $null } }
    if (-not $o) { continue }
    if ($o -is [array] -or "$($o.file)" -ne $f.FullName) { $o | Add-Member -Force NoteProperty file $f.FullName }
    $got[$ri[$j]] = @{ t = $f.LastWriteTimeUtc.Ticks; n = $f.Length; o = $o }; if ($null -ne $now) { $now[$f.FullName] = $got[$ri[$j]] }
  }
  foreach ($m in $got) { if ($m) { if ($null -ne $now) { $m.o.PSObject.Copy() } else { $m.o } } }   # memo: a copy, callers set fields on it
  if ($null -ne $memo) { $memo[$mk] = $now }   # only this listing's files: deleted ones drop out
}
# one supervise sweep: Read-KitJsonFiles parses a file again only when its time or size changed (the board was read 6+ times a
# sweep, 1 s each at 1.4k entries), Get-SysProcs is one process snapshot (CIM scans per section)
function Start-KitSweepMemo { $script:KitJsonMemo = @{}; $script:KitProcMemo = @{} }
# running = no result and no later start of the same item or label (a 529-dead agent writes no result)
function Get-JournalRunning($Started, $DoneIds) {
  $itemOf = { param($label) (([string]$label -split ':', 2)[-1] -split '@')[0] }
  $lastDone = @{}; $lastStart = @{}
  for ($i = 0; $i -lt $Started.Count; $i++) {
    if ($Started[$i].agentId -in $DoneIds) { $lastDone[(& $itemOf $Started[$i].label)] = $i }
    $lastStart[[string]$Started[$i].label] = $i
  }
  @(for ($i = 0; $i -lt $Started.Count; $i++) { $s = $Started[$i]; if ($s.agentId -notin $DoneIds -and -not ($lastDone[(& $itemOf $s.label)] -gt $i) -and $lastStart[[string]$s.label] -eq $i) { $s } })
}
# a workflow label -> the board names its agent may use (X1, X1-review, review-X1)
function LabelNames($l) { $p = $l -split ':'; $n = ($p[-1] -split '@')[0]; @($n) + $(if ($p.Count -gt 1) { "$n-$($p[0])"; "$($p[0])-$n" }) }
# last 512 KB only (transcripts reach MBs), newest line first; $Each returns $true when done
function Read-KitTranscriptTail([string]$File, [string]$Want, [scriptblock]$Each) {
  $fi = if ($File) { Get-Item -LiteralPath $File -ErrorAction SilentlyContinue }; if (-not $fi) { return $null }
  $fs = [IO.File]::Open($fi.FullName, 'Open', 'Read', 'ReadWrite')
  try { $n = [int][math]::Min($fs.Length, 512KB); $null = $fs.Seek(-$n, 'End'); $b = [byte[]]::new($n); $null = $fs.Read($b, 0, $n) } finally { $fs.Dispose() }
  $s = [pscustomobject]@{ file = $fi.FullName; at = $fi.LastWriteTime; tool = ''; what = ''; say = ''; ended = $null; killed = $false; version = ''; outs = @(); raw = [Text.Encoding]::UTF8.GetString($b) }
  $lines = @($s.raw -split "`r?`n" | Select-Object -Skip $(if ($n -lt $fi.Length) { 1 } else { 0 }))   # the first line of a cut tail is partial
  for ($i = $lines.Count - 1; $i -ge 0; $i--) {
    if ($lines[$i] -notmatch $Want) { continue }
    $o = try { $lines[$i] | ConvertFrom-Json -Depth 80 } catch { $null }; if ($o -and (& $Each $o $s)) { break }
  }
  $s
}
# adapter:transcript/claude: <project dir>/<session>/subagents/**/agent-*.jsonl; its named task *.output files = progress
Register-KitAdapter 'transcript' 'claude' @{
  'root' = { @{ dir = $(if ($env:KIT_TRANSCRIPTS) { $env:KIT_TRANSCRIPTS } else { $KitConf.ClaudeProjectDir }); filter = '*.jsonl' } }
  'last' = { param($a) $seen = @{ n = 0 }   # up to 3 older assistant records for its one-line text
    $s = Read-KitTranscriptTail $a.file '"tool_use"|"type":"text"' { param($o, $s) if ($o.type -ne 'assistant') { return [bool]$s.tool -and ++$seen.n -ge 3 }
      $c = @($o.message.content); $tx = $null
      if (-not $s.tool) { $u = @($c | Where-Object { $_.type -eq 'tool_use' })[-1]; if (-not $u) { return $false }; $s.tool = "$($u.name)"; $s.what = Get-KitToolWhat $u; $tx = @($c[0..([array]::IndexOf($c, $u))] | Where-Object { $_.type -eq 'text' })[-1] }
      else { $tx = @($c | Where-Object { $_.type -eq 'text' })[-1] }
      $ln = "$(@("$($tx.text)" -split "`r?`n" | Where-Object { $_.Trim() })[0])".Trim(); if ($ln) { $ln = Protect-KitText $ln; $s.say = $(if ($ln.Length -gt 160) { $ln.Substring(0, 159) + '…' } else { $ln }); return $true }
      ++$seen.n -ge 3 }
    if (-not $s) { return }; if ($s.raw -match '"version":"([^"]+)"') { $s.version = "claude $($Matches[1])" }
    $end = "$(@($s.raw -split "`r?`n" | Where-Object { $_.Trim() })[-1])"; $s.ended = ($end -match '"role":"assistant"' -and $end -match '"stop_reason":"end_turn"') -or $end -match '"toolEndsTurn":true'   # last record = final answer
    $outs = foreach ($m in [regex]::Matches($s.raw, 'tasks(?:\\\\|/)\w+\.output')) { $i = $s.raw.LastIndexOfAny([char[]]'"<> ', $m.Index) + 1; $s.raw.Substring($i, $m.Index + $m.Length - $i) -replace '\\\\', '\' }   # scan back: a forward regex backtracks for seconds
    $s.outs = @($outs | Select-Object -Unique); foreach ($o in $s.outs) { $f = Get-Item -LiteralPath $o -ErrorAction SilentlyContinue; if ($f -and $f.LastWriteTime -gt $s.at) { $s.at = $f.LastWriteTime } }
    $s }
  # a workflow agent's meta file (any project of this user, as SendMessage can target any)
  'agent-meta' = { param($a) $p = if ($env:KIT_TRANSCRIPTS) { Join-Path $env:KIT_TRANSCRIPTS '*' } else { Join-Path (Split-Path $KitConf.ClaudeProjectDir) '*/*' }
    Get-ChildItem (Join-Path $p "subagents/workflows/*/agent-$($a.id).meta.json") -ErrorAction SilentlyContinue | Select-Object -First 1 }
}
# adapter:transcript/none: no transcript (another tool): board and journal only
Register-KitAdapter 'transcript' 'none' @{ caps = @{ agentMeta = $false }; 'root' = { $null }; 'last' = { $null } }
# adapter-end:transcript
# SessionStart output: additionalContext + a systemMessage
# $Context: model-only text (ROUTER.md), first so a long $Text never pushes it past the hook cap
function Format-KitSessionStart([string]$Text, $Hook, [string]$Context = '') {
  $all = (@($Context, $Text) | Where-Object { $_ }) -join "`n`n"
  if ($all) { $o = @{ hookSpecificOutput = @{ hookEventName = 'SessionStart'; additionalContext = $all } }; if ($Text) { $o.systemMessage = $Text }; $o | ConvertTo-Json -Compress -Depth 4 }
}
function Get-KitTranscriptKind([string]$Tool) { if (-not $Tool) { 'claude' } elseif ($KitAdapters.transcript[$Tool]) { $Tool } else { 'none' } }
# liveness (STUCK rows, stale board rows, lease grace, shell owners): newest board beat or transcript (+ task output) write
function Get-KitLastActivity([string]$Tx, $Entry, [string]$Tool) {
  $fi = if ($Tx) { Get-Item -LiteralPath $Tx -ErrorAction SilentlyContinue }   # one tail read per transcript write (sweeps ask per step, shell)
  $t = if ($fi) { Get-KitLiveCached "tx:$($fi.FullName)" { Get-KitTailCached (Get-KitTranscriptKind $Tool) $Tx } }
  @(@($t.at) + @($(if ($Entry.beat) { try { [datetime]$Entry.beat } catch {} })) | Where-Object { $_ } | ForEach-Object { [datetime]$_ } | Sort-Object)[-1]
}
# first that holds: STOPPED · FINISHED · WAITING · ACTIVE (progress within $StuckMin) · STUCK
function Set-KitStatusState($R, [datetime]$Now, [double]$StuckMin) {
  $s = if ($R.stopped) { 'STOPPED' } elseif ($R.done) { 'FINISHED' } elseif ($R.wait) { 'WAITING' } elseif ($R.last -and ($Now - [datetime]$R.last).TotalMinutes -lt $StuckMin) { 'ACTIVE' } else { 'STUCK' }
  $rc = "bossy.ps1 recover$(if ($R.run) { " -Run $($R.run)" })"
  $R | Add-Member -Force NoteProperty state $s
  $R | Add-Member -Force NoteProperty since $(switch ($s) { 'ACTIVE' { $R.started } 'WAITING' { $R.waitAt } 'STUCK' { $R.last } default { $R.ended } })
  $R | Add-Member -Force NoteProperty next $(switch ($s) { 'WAITING' { $R.waitNext } 'STUCK' { "read its transcript tail; resume it or $rc" } 'STOPPED' { $rc } default { $R.next } }); $R
}
# agent transcripts (not workflow steps), board row or not; the session-folder walk is cached 60 s
function Get-KitLiveTranscripts([datetime]$Now, [double]$Minutes, [string]$Kind = 'claude') {
  if ($Kind -eq '*') { $Kind = 'claude' }
  $r = Invoke-KitAdapter transcript $Kind root; if (-not $r.dir -or -not (Test-Path -LiteralPath $r.dir)) { return }
  $cf = Get-KitPath transcript-dirs -Create; $c = try { Read-KitText $cf | ConvertFrom-Json -AsHashtable } catch { @{} }; if (-not $c) { $c = @{} }
  $hit = $c[$r.dir]; $dirs = if ($hit -and ((Get-Date) - [datetime]$hit.at).TotalSeconds -lt 60) { @($hit.dirs) } else {
    $w = @(Get-Item -Force -Path (Join-Path ([WildcardPattern]::Escape($r.dir)) $(if ($r.sub) { $r.sub } else { '*/subagents' })) -ErrorAction SilentlyContinue | Where-Object PSIsContainer | ForEach-Object FullName)
    $c[$r.dir] = @{ at = (Get-KitStamp); dirs = $w }; try { Write-KitAtomic $cf ($c | ConvertTo-Json -Depth 4 -Compress) } catch {}; $w }
  foreach ($sd in $dirs) { Get-ChildItem -LiteralPath $sd -Filter $r.filter -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $Now.AddMinutes(-$Minutes) } }
}
# Claude Code wraps cells only at spaces and draws cards when a word does not fit
function Format-KitCell($Text, [int]$Max = 12, [switch]$Exact) {
  $t = "$Text" -replace '[\r\n]+', ' '
  if (-not $Exact) { $t = $t -replace '\bwf_([0-9a-f]{8})[0-9a-f-]*', '$1' -replace '\b20\d\d-\d\d-\d\d-(?=\S)', '' }
  $t = $t -replace '(\\*)\|', '$1$1\|'   # escaped before the split; never split inside \|
  $out = [Collections.Generic.List[string]]::new()
  foreach ($w in @($t -split '\s+' | Where-Object { $_ })) {
    if ($w.Length -le $Max -or $w -match '^-[A-Za-z]+$') { $out.Add($w); continue }   # a split -Parameter is a broken command (-Hold Promotion)
    $cur = ''
    foreach ($p in [regex]::Split($w, '(?<=[-_.:,;/\\=])(?!\\*\|)(?=.)|(?<=[a-z])(?=[A-Z])')) {
      if ($cur -and ($cur + $p).Length -gt $Max) { $out.Add($cur); $cur = '' }
      $cur += $p
      while ($cur.Length -gt $Max) {
        $c = $Max; while ($c -gt 1 -and $cur[$c - 1] -eq '\' -and $cur.Substring($c) -match '^\\*\|') { $c-- }
        if ($c -gt 1 -and [char]::IsHighSurrogate($cur[$c - 1])) { $c-- }   # never half an emoji
        $out.Add($cur.Substring(0, $c)); $cur = $cur.Substring($c)
      }
    }
    if ($cur) { $out.Add($cur) }
  }
  $out -join ' '
}
# at most $Max words; cut: the first $Max-1 words + $Tail (one word)
function Limit-KitWords([string]$Text, [int]$Max, [string]$Tail = '…') { $ws = @("$Text" -split '\s+' | Where-Object { $_ }); if ($ws.Count -le $Max) { $ws -join ' ' } else { "$(@($ws | Select-Object -First ($Max - 1)) -join ' ') $Tail" } }
# a cell over $Max chars turns the table into cards; full text in supervise-report.md
function Limit-KitCell($Text, [int]$Max = 80) {
  $t = ("$Text" -replace '\s+', ' ' -replace '&\s*\S*[\\/](\w+\.ps1)\b', '$1').Trim()   # a kit script by its name
  if ($Max -le 0 -or $t.Length -le $Max) { return $t }
  $c = $t.Substring(0, $Max); $cl = @([regex]::Matches($c, '[;:.](?=\s)|\s\(') | Where-Object Index -ge 12)[-1]
  if ($cl) { return $t.Substring(0, $cl.Index).TrimEnd() }
  $c = $t.Substring(0, $Max - 2); if ([char]::IsHighSurrogate($c[-1])) { $c = $c.Substring(0, $c.Length - 1) }; $sp = $c.LastIndexOf(' '); "$($c.Substring(0, $(if ($sp -gt 0) { $sp } else { $c.Length })).TrimEnd(' ', ',', ';', ':', '-')) …"
}
# worst states first
function Format-KitStatusTable($Rows, $Now, $Versions, [int]$Cap = 0) {
  '| Agent | Task / run | State | Since | Last progress | Next |'; '|---|---|---|---|---|---|'
  foreach ($c in @(Get-KitStatusCells $Rows $Now $Cap)) { "| $($c.agent) | $($c.task) | $($c.state) | $($c.since) | $($c.last) | $($c.next) |" }
  if ($Versions -and $Versions.Count) { "transcripts read: $(@($Versions.Values | Sort-Object) -join ', ')" }
}
# the status table's cells, cut and escaped (terminal table, formats/supervise-report.json)
function Get-KitStatusCells($Rows, $Now, [int]$Cap = 0) {
  $Now = if ($Now) { [datetime]$Now } else { Get-Date }
  $cut = { param($t) Format-KitCell (Limit-KitCell $t $Cap) }
  $hm = { param($t) if ($t) { ([datetime]$t).ToString('HH:mm') } else { '—' } }
  foreach ($r in @($Rows | Sort-Object { @{ STUCK = 0; STOPPED = 1; WAITING = 2; ACTIVE = 3; FINISHED = 4 }[$_.state] }, name)) {
    $sc = switch ($r.state) { 'ACTIVE' { "ACTIVE$(if ($r.left) { " ($($r.left) step$(if ($r.left -ne 1) { 's' }) left)" })" } 'WAITING' { "WAITING: $($r.wait)" } 'FINISHED' { "FINISHED: $($r.done)" }
      'STUCK' { "STUCK ($(if ($r.last) { "$([int]($Now - [datetime]$r.last).TotalMinutes) min" } else { 'no progress seen' }))" } default { "STOPPED ($($r.stopped))" } }
    @{ agent = "$(& $cut $r.name)"; task = "$(& $cut $r.task)"; state = "$(& $cut $sc)"; since = "$(& $hm $r.since)"; next = $(if ($r.next) { "$(& $cut $r.next)" } else { '—' })
      last = "$(& $hm $r.last)$(if ($r.doing) { ' ' + (Limit-KitCell (Format-KitCell $r.doing) $(if ($Cap) { $Cap - 6 } else { 0 })) })" }
  }
  if (-not @($Rows).Count) { @{ agent = '—'; task = 'nothing running'; state = '—'; since = '—'; last = '—'; next = '—' } }
}

# ---- tracker: adapter (a Register-KitAdapter block per tracker.type)

function Initialize-KitTracker([string]$Type, [switch]$DryRun) {
  $script:__trType = ([string]$(if ($Type) { $Type } elseif ($env:KIT_TRACKER_TYPE) { $env:KIT_TRACKER_TYPE } else { $KitConf.TrackerType })).ToLower()
  $script:__trDry = [bool]($DryRun -or $env:KIT_TRACKER_DRYRUN -eq '1')

}
$__trRepo = [string](Get-KitSetting 'tracker.repo' '')
$__trNoneDir = Get-KitPath tracker-none

# status roles (adapters/task-items.ps1): vocab.json statuses, tracker.statuses; null / [] = skipped
$__trStatus = [ordered]@{}
foreach ($__src in @($script:KitVocab.statuses, (Get-KitSetting 'tracker.statuses' $null))) { if ($__src) { foreach ($__p in (Get-KitProps $__src)) { $__trStatus[$__p.Name] = @($__p.Value | Where-Object { "$_".Trim() } | ForEach-Object { [string]$_ }) } } }

# in-test, in test -> inTest
function ConvertTo-TrackerStatusKey([string]$Status) { $n = $Status -replace '[\s_-]'; foreach ($k in @($__trStatus.Keys)) { if ($k -ieq $n) { return $k } }; $Status }
function Resolve-TrackerStatus([string]$Status, [string]$Scope) { $k = ConvertTo-TrackerStatusKey $Status; if ($__trStatus.Contains($k)) { "$(@(Get-KitRoleNames $k $Scope)[0])" } else { $Status } }   # '' = the status is off
function Test-TrackerStatusOff([string]$Status) { $k = ConvertTo-TrackerStatusKey $Status; ($__trStatus.Contains($k) -and -not @($__trStatus[$k]).Count) -or (Get-KitStep "steps.tracker.$k") -eq 'off' }   # null role or steps.tracker.<role> off
function Test-TrackerStatus([string]$Status, [string[]]$Logical, [string]$Scope) { $k = Get-TrackerStatusKey $Status $Scope; [bool]($k -and @($Logical | Where-Object { $_ -ieq $k }).Count) }
# a file-path-like line: drive / ./ / ~/ / UNC start, or one word ending .md / .txt / .json
function Test-KitPathLike([string]$s) { $t = "$s".Trim(); $t -and $t -notmatch '[\r\n]' -and $t -notmatch '^\w+://' -and ($t -match '^(?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|~[\\/]|\\\\)' -or ($t -notmatch '\s' -and $t -match '(?i)\.(md|txt|json)$')) }
# a body: a file's text, else the text; a path-like non-file throws
function __TrText([string]$s) {
  $isFile = $false; if ($s -and $s.Length -lt 260 -and $s -notmatch '[\r\n<>|"*?]') { try { $isFile = Test-Path -LiteralPath $s -PathType Leaf } catch {} }
  if ($isFile) { return Get-Content -LiteralPath $s -Raw -Encoding utf8 }
  if (Test-KitPathLike $s) { throw "tracker: no such file '$("$s".Trim())': nothing written (a body that looks like a path must be an existing file; pass the text itself or -File <existing file>)" }
  $s
}
function __TrQuote([string[]]$a) { ($a | ForEach-Object { if ("$_" -match '[\s"]' -or "$_" -eq '') { '"' + ("$_" -replace '"', '\"') + '"' } else { "$_" } }) -join ' ' }
function __TrShort([string]$s) { $s = $s -replace "`r?`n", '\n'; if ($s.Length -gt 160) { $s.Substring(0, 157) + '...' } else { $s } }
function __TrCli([string]$Exe, [string[]]$A) {
  if ($__trDry) { Write-Host "DRYRUN: $Exe $(__TrShort (__TrQuote $A))"; return $null }
  if (-not (Get-Command $Exe -ErrorAction SilentlyContinue)) { throw "tracker ($__trType): the '$Exe' CLI is not on PATH" }
  $h2 = "$($A[0..1] -join ' ')"; $all = "$($A -join ' ')"
  $write = ($h2 -match '(?i)\b(comment|create|add|edit|attach|upload|new)\b' -and $h2 -notmatch '(?i)status') -or ($all -match '(?i)(^|\s)(-X|--method)\s+(POST|PUT|PATCH|DELETE)\b' -and $all -notmatch '(?i)status')
  $r = Invoke-KitRetry { Invoke-KitNetExe $Exe $A } -Connect:$write
  $out = (@($r.out, $r.err) | Where-Object { $_ }) -join "`n"
  if ($r.code -and $out -notmatch 'no matching status') { throw "tracker ($__trType): $Exe $h2 failed (exit $($r.code)): $(__TrShort $out)" }
  $out
}
function __TrJson([string]$Out) {
  if (-not $Out) { return $null }
  $i = @($Out.IndexOf('{'), $Out.IndexOf('[')) | Where-Object { $_ -ge 0 } | Sort-Object | Select-Object -First 1
  if ($null -eq $i) { return $null }
  try { $Out.Substring($i) | ConvertFrom-Json } catch { $null }
}
function __TrTemp([string]$Text) { $f = New-KitTempFile;[IO.File]::WriteAllText($f, $Text, (New-Object Text.UTF8Encoding $false)); $f }
function __TrStub([string]$Id) { [pscustomobject]@{ id = $Id; name = ''; status = ''; url = (Get-TrackerUrl $Id); parent = $null; assignees = @(); subtasks = @(); list = ''; description = '' } }
function __TrDate($d) { if ($d -match '^\d{10,}$') { [DateTimeOffset]::FromUnixTimeMilliseconds([long]$d).UtcDateTime.ToString('s') } elseif ($d) { ([datetime]$d).ToUniversalTime().ToString('s') } else { '' } }
function __TrPrio([string]$p) { switch ($p) { '1' { 'urgent' } '2' { 'high' } '3' { 'normal' } '4' { 'low' } default { $p } } }
function __TrWho($id, $u) { [pscustomobject]@{ id = "$id"; username = "$u" } }
function __TrSub($i, $n, $s, $u) { [pscustomobject]@{ id = $i; name = $n; status = $s; url = $u } }
function __TrRow($i, $n, $s, $who) { [pscustomobject]@{ id = $i; name = $n; status = $s; assignees = $who } }
function __TrComment($u, $d, $t, $i) { [pscustomobject]@{ user = [string]$u; date = (__TrDate $d); text = [string]$t; id = [string]$i } }
function __TrTask($i, $n, $s, $u, $p, $who, $l, $subs, $d) { [pscustomobject]@{ id = $i; name = $n; status = $s; url = $u; parent = $p; assignees = $who; list = $l; subtasks = $subs; description = $d } }
function __TrPartOf($a) { if ($a.parent) { "Part of #$($a.parent -replace '^.*#', '')`n`n" } }
function __TrNote($a) { if ($a.text) { Add-TrackerComment $a.id "$($a.text) (attached: $($a.leaf))" } }
function __TrAttachText($a) {
  $b = Get-Content -LiteralPath $a.file -Raw -Encoding utf8
  if ($b.Length -gt 60000) { $b = $b.Substring(0, 60000) + "`n`n_(truncated: the full $($a.leaf) is in the QA run folder)_" }
  Add-TrackerComment $a.id ($(if ($a.text) { "$($a.text)`n`n" }) + $b)
}

function __TrRef([string]$Id) {
  if ($Id -match '^(?<r>[^#\s]+)#(?<n>\S+)$') { return @($Matches.r, $Matches.n) }
  if (-not $__trRepo -and -not $__trDry) { throw "tracker ($__trType): set ""tracker"": { ""repo"": ""owner/name"" } in kit.local.json" }
  @($(if ($__trRepo) { $__trRepo } else { '<tracker.repo>' }), ($Id -replace '^#', ''))
}
function __TrRepoOf([string]$List) { if ($List -match '/') { $List } else { (__TrRef '0')[0] } }
function __TrLabelStatus($labels, [bool]$closed) {
  if ($closed) { return @($__trStatus.closed)[0] }
  $l = @($labels | Where-Object { $_ -like "$__trLp*" } | Select-Object -First 1)
  if ($l) { return ([string]$l[0]).Substring($__trLp.Length) }
  @($__trStatus.open)[0]
}
function __TrIsClosed([string]$name) { Test-TrackerStatus $name 'closed' }
function __TrIssue($Num, $Name, $St, $Url, $Who, $Repo, [string]$Body, [scriptblock]$Sub) {
  __TrTask "$Num" $Name $St $Url $(if ($Body -match '(?m)^Part of #(\d+)') { $Matches[1] }) $Who $Repo @([regex]::Matches($Body, '(?m)^\s*[-*] \[[ xX]\] #(\d+)') | ForEach-Object { $_.Groups[1].Value } | Select-Object -Unique | ForEach-Object $Sub) $Body
}

function __TrNone([string]$Id, [string]$What, [scriptblock]$Change) {
  $d = Get-KitPath tracker-none -Create
  Write-KitLog calls tracker-none @{ id = $Id; what = (__TrShort $What) }
  if (-not $Id) { return $null }
  $f = Join-Path $d "$($Id -replace '[^\w.-]', '_').json"
  $o = if (Test-Path $f) { Get-Content $f -Raw | ConvertFrom-Json } else { $null }
  if ($Change) { if (-not $o) { $o = [pscustomobject]@{ id = $Id; name = ''; status = ''; parent = $null; list = ''; assignees = @(); description = ''; comments = @() } }; & $Change $o; $o | ConvertTo-Json -Depth 6 | Set-Content $f -Encoding utf8 }
  $o
}
function __TrNoneAll { Get-ChildItem $__trNoneDir -Filter '*.json' -ErrorAction SilentlyContinue | ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json } }
function __TrNoneNote($o, [string]$t) { $o.comments = @(@($o.comments) + [pscustomobject]@{ user = [Environment]::UserName; date = (Get-KitStamp); text = $t; id = "c$(@($o.comments).Count + 1)$([guid]::NewGuid().ToString('n').Substring(0, 6))" }) }

function __TrOsFullName {
  $n = ''
  if ($IsWindows -or $env:OS -eq 'Windows_NT') {
    try { $n = (Get-LocalUser $env:USERNAME -ErrorAction Stop).FullName } catch {}
    if (-not $n) { try { $n = [System.DirectoryServices.AccountManagement.UserPrincipal]::Current.DisplayName } catch {} }
  } else { try { $n = ((getent passwd $env:USER) -split ':')[4] -split ',' | Select-Object -First 1 } catch {} }
  if (-not $n) { try { $n = git config --global user.name } catch {} }
  ([string]$n).Trim()
}
# ----- backends: $a = id, text, status (tracker name), logical, name, list, parent, assignee, priority, file, leaf
# tracker clickup, github: adapters/tracker-clickup.ps1, adapters/github.ps1
# adapter-end:tracker
# adapters/*.ps1 register before the tracker type is resolved; a vendor file (names below) loads only when config selects one
# of its names: the tracker here, git host and ci once the host type is known (Import-KitVendorAdapters below)
# registry: vendor adapter files: crafty/adapters/<vendor>.ps1
$script:KitVendorOf = @{ github = 'github'; gitlab = 'gitlab'; bitbucket = 'bitbucket'; 'azure-devops' = 'azure'; gitea = 'gitea'; 'ci-jenkins' = 'jenkins'
  'tracker-azure' = 'azure'; 'tracker-clickup' = 'clickup'; 'tracker-jira' = @('jira', 'jira-server'); 'tracker-linear' = 'linear'; 'tracker-youtrack' = 'youtrack' }
function Import-KitVendorAdapters([string[]]$Want) {   # paths to dot-source (at script scope: functions stay defined)
  @(Get-ChildItem (Join-Path $PSScriptRoot 'adapters') -Filter '*.ps1' -ErrorAction SilentlyContinue | Where-Object {
    $v = $script:KitVendorOf[$_.BaseName]; $_.FullName -notin $script:KitAdapterFiles -and (-not $v -or @($v | Where-Object { $_ -in $Want }).Count) } | ForEach-Object FullName)
}
$script:KitAdapterFiles = @(); $script:KitAdapterFiles = Import-KitVendorAdapters @($__trType)
foreach ($__plugin in $script:KitAdapterFiles) { . $__plugin }
Initialize-KitTracker

# ----- verbs: dispatch to the tracker.type backend
# labels: a missing add / remove key is @() (else $a.remove = the hashtable's Remove method: a DELETE of tag "void remove(...)")
function __TrA([string]$Verb, [hashtable]$A) { if ($Verb -eq 'labels' -and $A) { foreach ($lk in 'add', 'remove') { if (-not $A.ContainsKey($lk)) { $A[$lk] = @() } } }; if ($A -and $A.id) { $A.id = Resolve-TrackerId "$($A.id)" -Soft:($Verb -eq 'url') }; if ($A -and $A.parent) { $A.parent = Resolve-TrackerId "$($A.parent)" }; Invoke-KitAdapter 'tracker' $__trType $Verb $A }
$script:KitTrUrl = @{}   # an id's URL once per process (98 adapter calls in one supervise beat)
function Get-TrackerUrl([string]$Id) { $k = "$__trType|$Id"; if (-not $script:KitTrUrl.ContainsKey($k)) { $script:KitTrUrl[$k] = __TrA 'url' @{ id = $Id } }; $script:KitTrUrl[$k] }

if (-not $global:KitTrackerMemo) { $global:KitTrackerMemo = @{} }
function Get-TrackerTask([string]$Id) {
  $res = Get-KitMemo $global:KitTrackerMemo "$($__trType)|$Id" 90 {
    $v = __Get-TrackerTask $Id
    if ($v -and $v.name) { $v } else { $null }
  }
  if ($null -ne $res) { $res } else { __Get-TrackerTask $Id }
}
function Clear-TrackerMemo([string]$Id) { $global:KitTrackerMemo.Remove("$($__trType)|$Id") }
function __Get-TrackerTask([string]$Id) { $v = __TrA 'view' @{ id = $Id }; if ($v.id) { Save-TrackerKey $v; Set-KitPlainMarkers $v; $v } else { __TrStub $Id } }
# the kit reads its markers in one form (<!-- kit:x -->); descriptionRaw: the stored text when it differed (track markers)
function Set-KitPlainMarkers($V) { if ($null -eq $V.description) { return }; $raw = "$($V.description)"; $pl = ConvertFrom-KitTrackerMarkers $raw
  if ($pl -cne $raw) { $V.description = $pl; $V | Add-Member -NotePropertyName descriptionRaw -NotePropertyValue $raw -Force } }

function Add-KitOutbox([string]$Op, [string]$Id, [string]$Arg, [string]$Why) {
  $f = Get-KitPath outbox -Create
  $line = [ordered]@{ at = (Get-KitStamp); op = $Op; id = $Id; arg = $Arg; tracker = $__trType; tries = 0; why = $Why } | ConvertTo-Json -Compress
  Invoke-KitLocked $f { Add-Content -LiteralPath $f $line -Encoding utf8 }
  Write-Warning "tracker ($__trType): $Op $Id failed on the network ($Why): queued; bossy.ps1 supervise replays it"
  "QUEUED $Op $Id (network; outbox replays it)"
}
function Invoke-TrackerWrite([string]$Op, [string]$Id, [string]$Arg, [scriptblock]$Call) {
  try { & $Call }
  catch {
    $m = "$($_.Exception.Message)"
    if ($__trDry -or $env:KIT_NO_OUTBOX -eq '1' -or -not (Test-KitTransient $_)) { throw }
    Add-KitOutbox $Op $Id $Arg (__TrShort $m)
  }
}
function Invoke-KitOutbox([switch]$DryRun) {
  $f = Get-KitPath outbox; if (-not (Test-Path $f)) { return }
  Invoke-KitLocked $f {
    $keep = [Collections.Generic.List[string]]::new()
    foreach ($l in @(Get-Content -LiteralPath $f | Where-Object { $_.Trim() })) {
      $e = try { $l | ConvertFrom-Json } catch { $null }; if (-not $e) { continue }
      if ($DryRun) { "QUEUED $($e.op) $($e.id) since $($e.at) (tries $($e.tries)): $($e.why)"; $keep.Add($l); continue }
      if ($e.op -eq 'status' -and ((Get-Date) - [datetime]$e.at).TotalHours -gt 24) { "GAVE UP $($e.op) $($e.id) -> $($e.arg): queued > 24 h ago (a person may have moved it)"; continue }
      try {
        $out = if ($e.op -eq 'status') { Send-KitQueuedStatus $e.id $e.arg } else { __Add-TrackerComment $e.id $e.arg }
        "SENT $($e.op) $($e.id) (queued $($e.at)): $(__TrShort "$out")"
      } catch {
        $m = "$($_.Exception.Message)"; $e.tries = [int]$e.tries + 1; $e.why = __TrShort $m
        if ((Test-KitTransient $_) -and $e.tries -lt 20) { $keep.Add(($e | ConvertTo-Json -Compress)) }
        else { "GAVE UP $($e.op) $($e.id) after $($e.tries) tries: $($e.why)" }
      }
    }
    if ($keep.Count) { [IO.File]::WriteAllLines($f, $keep) } else { Remove-Item -LiteralPath $f -Force }
  }
}
function Set-TrackerStatus([string]$Id, [string]$Status, [string]$Back, [string]$Deployed) {
  $raw = $Status; $Status = ConvertTo-TrackerStatusKey $Status
  if (Test-TrackerStatusOff $Status) { $skip = "SKIPPED: $Id kept: the org has no $Status status"; Write-Host "tracker: $skip"; return $skip }
  $was = try { if (-not $__trDry) { Clear-TrackerMemo $Id; Get-TrackerTask $Id } } catch { $null }
  $sc = "$($was.list)"; $Status = Resolve-KitInTestWrite $Id $raw $Status $Deployed $sc -Say
  if ($sc -and $__trStatus.Contains($Status) -and -not @(Get-KitRoleNames $Status $sc).Count) { $skip = "SKIPPED: $Id kept '$($was.status)': scope $sc has no $Status status (step skipped; crafty.ps1 tracker roles $sc)"; Write-Host "tracker: $skip"; return $skip }   # never invented
  if ($bad = Test-KitScopeStatus $sc $Status) { throw "tracker: $Id not set: $bad" }
  if ($skip = Test-KitStatusWrite $Id $Status $Back $was) { Write-Host "tracker: $skip"; return @($skip) -like 'SKIPPED*' }
  # promoted: process.gates.promote (an unread task fails closed)
  if (($Status -eq 'promoted' -or (Test-TrackerStatus $Status 'promoted')) -and -not ($pg = Test-KitProcessGate promote @{ task = $Id; status = $Status }).ok) {
    throw "tracker: $Id not set to $Status`: $($pg.why)"
  }
  $r = Invoke-TrackerWrite 'status' $Id $Status { __Set-TrackerStatus $Id $Status $sc }; Complete-KitStatusWrite $Id $Status $r $was $Back
  $r
}
function Add-TrackerComment([string]$Id, [string]$Text, [string]$Kind = 'comment') { if (-not "$Id".Trim()) { throw 'tracker comment: no task id (a tracker CLI would guess it from the branch name)' }; $t = __TrText $Text; if (-not "$t".Trim()) { throw "tracker comment: empty text for $Id (a tracker CLI would open an editor): pass the text or -File" }; Assert-KitCode $Kind $t -Ref $Id; Invoke-TrackerWrite 'comment' $Id $t { __Add-TrackerComment $Id $t } }
function __Set-TrackerStatus([string]$Id, [string]$Status, [string]$Scope) { Clear-TrackerMemo $Id; $k = ConvertTo-TrackerStatusKey $Status; $nm = @(if ($__trStatus.Contains($k)) { Get-KitRoleNames $k $Scope }); __TrA 'status' @{ id = $Id; status = $(if ($nm.Count) { $nm[0] } else { $Status }); logical = $Status; names = $nm } }
function __Add-TrackerComment([string]$Id, [string]$Text) { Clear-TrackerMemo $Id; __TrA 'comment' @{ id = $Id; text = (__TrText $Text) } }
function Get-TrackerComments([string]$Id) { @(__TrA 'comments' @{ id = $Id } | Where-Object { $_ } | Sort-Object date) }
# ONE kit comment per kind: edit, else post + delete old, else post; found by id, last text or '[kit:<kind>]'; people's never touched
function Get-KitCommentSig([string]$Text) { $n = ConvertTo-KitLetters ("$Text" -replace '\\?\[kit:[^\]\\]*\\?\]', ''); $n.Substring(0, [math]::Min(60, $n.Length)) }   # trackers re-render markdown: letters and digits only
$script:KitMrsHeading = 'MRs (merge order)'   # the retired MRs comment: never written (MR links: Items checklist)
function ConvertTo-KitLetters([string]$Text) { ("$Text" -replace '[^\p{L}\p{N}]', '').ToLower() }
function Test-KitHeadText([string]$Text, [string]$Heading) { (ConvertTo-KitLetters (("$Text".Trim() -split "`r?`n")[0])) -eq (ConvertTo-KitLetters $Heading) }
function Get-TrackerHeadComments([string]$Id, [string]$Heading, [scriptblock]$Match) { @(Get-TrackerComments $Id | Where-Object { $_.id -and (Test-KitHeadText $_.text $Heading) -and (-not $Match -or (& $Match $_)) }) }
# -Heading: found by heading, not this kit copy's index (agents run from several copies), under a machine-wide lock
function Set-TrackerKitComment([string]$Id, [string]$Kind, $Text, [string]$Heading, [scriptblock]$Match) {
  if ($Heading) { return Invoke-KitLocked (Join-Path (Get-KitTemp) "claude-kit-comment-$("$Id-$Kind" -replace '[^\w.-]', '_')") { Set-TrackerHeadComment $Id $Kind $Text $Heading $Match } }
  $body = (__TrText "$Text").TrimEnd(); if (-not $body.Trim()) { throw "tracker comment: empty $Kind text for $Id (a tracker CLI would open an editor): pass the text or -File" }; Assert-KitCode $Kind $body -Ref $Id; $ad = $KitAdapters['tracker'][$__trType]; $edit = __TrCan commentEdit; $sig = Get-KitCommentSig $body
  $keep = { param($cid) try { Update-KitTaskIndex $Id { param($x) if ($cid) { $x.comments[$Kind] = "$cid"; $x.comments.Remove("$Kind#text") } else { $x.comments["$Kind#text"] = $sig } } } catch { } }
  $ix = (Read-KitState (Get-KitTaskFile $Id)).comments; if ($ix -isnot [Collections.IDictionary]) { $ix = @{} }; $known = "$((Get-KitMember $ix $Kind))"; $last = "$($ix["$Kind#text"])"
  if ($known -and $edit) { try { Clear-TrackerMemo $Id; return __TrA 'comment-edit' @{ id = $Id; comment = $known; text = $body } } catch { Write-KitLog calls comment-index-stale @{ task = $Id; kind = $Kind; error = "$_" } } }
  $old = @(try { Get-TrackerComments $Id } catch { @() }) | Where-Object { $_.id -and ("$($_.text)" -match ('\\?\[kit:' + [regex]::Escape($Kind) + '\\?\]\s*$') -or ($last -and (Get-KitCommentSig $_.text) -eq $last)) } | Select-Object -Last 1
  if ($old -and $edit) { Clear-TrackerMemo $Id; $r = __TrA 'comment-edit' @{ id = $Id; comment = $old.id; text = $body }; & $keep $old.id; return $r }
  $r = Add-TrackerComment $Id $body $Kind; $cid = $r.id
  if (-not $cid -and "$r" -notmatch '^QUEUED') { $cid = (@(try { Get-TrackerComments $Id } catch { @() }) | Where-Object { $_.id -and (Get-KitCommentSig $_.text) -eq $sig } | Select-Object -Last 1).id }   # adapters that print no id
  & $keep $cid
  if ($old -and (__TrCan commentDelete) -and "$r" -notmatch '^QUEUED') { try { $null = __TrA 'comment-delete' @{ id = $Id; comment = $old.id } } catch { Write-Warning "tracker ($__trType): superseded comment $($old.id) not deleted: $_" } }
  $r
}
# $Text may be a scriptblock run under the lock, so a writer never drops another's MRs
function Set-TrackerHeadComment([string]$Id, [string]$Kind, $Text, [string]$Heading, [scriptblock]$Match) {
  if ($Text -is [scriptblock]) { $Text = & $Text }; if (-not "$Text".Trim()) { return }
  $body = (__TrText "$Text").TrimEnd(); if (-not $body.Trim()) { throw "tracker comment: empty $Kind text for $Id (a tracker CLI would open an editor): pass the text or -File" }; Assert-KitCode $Kind $body -Ref $Id; $ad = $KitAdapters['tracker'][$__trType]; if (-not $ad) { throw "tracker: no adapter for type '$__trType'" }
  $all = @(Get-TrackerHeadComments $Id $Heading $Match)   # a failed read throws: a duplicate is worse than a late one
  $first = $all | Select-Object -First 1; $extra = @($all | Select-Object -Skip 1)
  if ($first -and (__TrCan commentEdit)) { Clear-TrackerMemo $Id; $r = __TrA 'comment-edit' @{ id = $Id; comment = $first.id; text = $body }; $cid = $first.id }
  elseif ($all.Count -and -not (__TrCan commentDelete) -and (ConvertTo-KitLetters $all[-1].text) -eq (ConvertTo-KitLetters (ConvertTo-KitPlainText $body))) { return }   # no edit, no delete: post only on a change
  else {
    $r = Add-TrackerComment $Id $body $Kind; if ("$r" -match '^QUEUED') { return $r }
    $cid = (@(Get-TrackerHeadComments $Id $Heading $Match) | Where-Object { @($all.id) -notcontains $_.id } | Select-Object -Last 1).id; $extra = $all
  }
  if ($extra.Count -and -not (__TrCan commentDelete)) { Write-Warning "tracker ($__trType): earlier '$Heading' comment(s) $($extra.id -join ', ') on $Id (the adapter cannot delete): remove by hand" }
  elseif ($extra.Count) { foreach ($x in $extra) { try { $null = __TrA 'comment-delete' @{ id = $Id; comment = $x.id } } catch { Write-Warning "tracker ($__trType): duplicate '$Heading' comment $($x.id) on $Id not deleted: $_" } } }
  try { Update-KitTaskIndex $Id { param($ix) if ($cid) { $ix.comments[$Kind] = "$cid" } } } catch { }
  $r
}

$script:__trOwner = $null
function Get-TrackerOwner {
  if ($null -ne $script:__trOwner) { return $script:__trOwner }
  $o = [string](Get-KitSetting 'tracker.owner' '')
  if (-not $o -and -not $__trDry) {
    $name = __TrOsFullName
    try { $o = __TrA 'owner' @{ name = $name } } catch { Write-Warning "tracker: could not resolve the task owner '$name' ($($_.Exception.Message)); new tasks stay unassigned" }
  }
  $script:__trOwner = ([string]$o).Trim(); $script:__trOwner
}
# -NewTask '<why>' skips the duplicate check (logged); -Related: tasks the owner named this session
function New-TrackerTask([string]$List, [string]$Name, [string]$Description, [string]$Parent, [string]$Assignee, [string]$Priority, [string]$NewTask, [string[]]$Related, [string]$Area) {
  $sub = $Parent -and $Parent -ne '-'; $gap = @(if ($sub) { Get-KitTaskTextGaps $Name $Description -Subtask }); $Name = Resolve-KitTaskName $Name $Parent $Area -NoAllocate   # no bare subtasks (owner, 2026-11-11)
  if ($gap.Count) { throw "tracker create refused: subtask '$Name' of $Parent lacks $($gap -join ', ') (templates.md task-description): crafty.ps1 tracker create -Spec <json> (crafty.ps1 ""task spec"")" }
  if (-not $List) { $List = [string](Get-KitSetting 'tracker.list' '') }
  # under -Parent the check sees only siblings: the reason acks them
  if ($NewTask) { Write-KitLog calls prior-override (@{ what = "task $Name"; reason = $NewTask } + $(if ($sub) { @{ matched = @(); parent = $Parent } } else { @{} })) }
  else {
    $dup = try { @(Find-KitSimilarTasks $Name $List $Parent $Related) } catch { throw "tracker create: UNKNOWN: the duplicate check failed ($_): retry, or -NewTask '<why it differs>'" }
    if ($dup.Count) { Write-KitLog calls prior-refused @{ what = "task $Name"; found = $dup[0].id }
      throw "tracker create refused: possible duplicate of $($dup[0].id) $($dup[0].name) (score $($dup[0].score)): extend it (crafty.ps1 tracker scope -Task $($dup[0].id) -Add '<item>'), or -NewTask '<why it cannot be folded in>'" }
  }
  if (-not $Assignee) { $Assignee = Get-TrackerOwner }   # assignee: the kit runner unless '-' (nobody)
  if ("$($script:KitNameMeta.key)" -like '*-000') { $Name = Resolve-KitTaskName $Name $Parent $Area }   # naming: the key only after every check passed
  $ds = __TrText $Description; if ($script:KitNameMeta) { $mt = Get-KitShapeMeta @{ parent = $(if ($sub) { $Parent }) } "$($script:KitNameMeta.key)"; $mt.run = "$(if ($script:KitWho.run) { $script:KitWho.run } else { $env:KIT_RUN })"; $ds = Set-KitTaskMeta $ds $mt }   # dec-60: plain title, ids in the kit table
  $nt = __TrA 'create' @{ list = $List; name = $Name; description = (ConvertTo-KitTrackerMarkers $ds); parent = $(if ($Parent -and $Parent -ne '-') { $Parent }); assignee = $(if ($Assignee -and $Assignee -ne '-') { $Assignee }); priority = (ConvertTo-KitPriority $Priority) }
  Set-KitNewTaskTags "$($nt.id)" $(if ($sub -and $Parent -and $Parent -ne '-') { $Parent }); if ($sub -and $nt.id) { $null = Sync-TrackerParent "$($nt.id)" (Resolve-TrackerStatus 'open') -ParentId $Parent -NewChild; if (-not $__trDry -and $script:KitNameMeta) { try { Update-KitParentMeta $Parent } catch { Write-Warning "tracker: kit table of $Parent not updated: $_" } } }   # parent follows
  $nt
}
# a priority word -> the kit's 1 (urgent) .. 4 (low), as every adapter takes it (each maps the number to its own names)
function ConvertTo-KitPriority([string]$Priority) {
  $p = $Priority.Trim(); if (-not $p -or $p -match '^[1-4]$') { return $p }
  $n = @{ urgent = 1; highest = 1; critical = 1; high = 2; normal = 3; medium = 3; low = 4; lowest = 4 }[$p.ToLower()]
  if ($n) { "$n" } else { throw "tracker create: priority '$p' unknown: 1-4 or urgent / high / normal / low" }
}
# a description write: empty refused; the old text backed up first (desc-backups/<id>/, 10 kept; $script:KitDescBackup)
function Set-TrackerDescription([string]$Id, [string]$Text, [switch]$Resolved) {   # -Resolved: $Text is the body already (no second file lookup)
  $nd = if ($Resolved) { $Text } else { __TrText $Text }; if (-not "$nd".Trim()) { throw "tracker describe ${Id}: empty text refused (it would wipe the description)" }
  $script:KitDescBackup = ''
  if (-not $__trDry) { Clear-TrackerMemo $Id; $otk = Get-TrackerTask $Id; if (-not $otk.name) { throw "tracker describe ${Id}: the old description cannot be read for its backup: nothing written" }; $od = "$($otk.description)"
    $om = Get-KitTaskMeta $od; if ($om.Count) { $nd = Set-KitTaskMeta $nd $(if ((Get-KitTaskMeta $nd).Count) { @{} } else { $om }) }   # the kit table survives every rewrite, last (a new one wins)
    if ($od.Trim() -and ($od -replace "`r`n", "`n") -ne ("$nd" -replace "`r`n", "`n")) { $bd = Join-Path (Get-KitPath desc-backups -Create) ($Id -replace '[^\w.-]+', '_'); $null = New-Item -ItemType Directory -Force -Path $bd
      $bf = Join-Path $bd "$(New-KitName desc '' $bd).md"; [IO.File]::WriteAllText($bf, $od, [Text.UTF8Encoding]::new($false))   # desc, a tie desc-2 (the folder names the task)
      @(Get-ChildItem -LiteralPath $bd -Filter '*.md' | Sort-Object LastWriteTime -Descending | Select-Object -Skip 10) | Remove-Item -ErrorAction SilentlyContinue
      $script:KitDescBackup = $bf } }
  Clear-TrackerMemo $Id; __TrA 'describe' @{ id = $Id; text = (ConvertTo-KitTrackerMarkers $nd) }
}
# kit section markers: <!-- kit:<x> --> inside the kit; a tracker that shows HTML comments as text (caps linkMarkers; ClickUp
# escapes them to \<!--) stores each as a zero-width link [U+200B](https://kit.invalid/m/<marker>) or wiki [U+200B|..], hidden; reads take all
$script:KitMarkLinkRx = '\[\u200B(?:\]\(|\|)https?://kit\.invalid/m/([^)\]\s]+)[)\]]'
function ConvertFrom-KitTrackerMarkers([string]$Text) {
  if (-not $Text) { return $Text }
  $t = [regex]::Replace($Text, $script:KitMarkLinkRx, { param($m) "<!-- $([uri]::UnescapeDataString($m.Groups[1].Value)) -->" })
  $t -replace '\\*<!-- (/?kit:[^\r\n]*?) -->', '<!-- $1 -->'
}
function ConvertTo-KitTrackerMarkers([string]$Text) {
  if (-not $Text -or -not (Test-KitCap 'tracker' $__trType 'linkMarkers')) { return $Text }
  [regex]::Replace((ConvertFrom-KitTrackerMarkers $Text), '<!-- (/?kit:[^\r\n]*?) -->', { param($m) "[$([char]0x200B)](https://kit.invalid/m/$([uri]::EscapeDataString($m.Groups[1].Value)))" })
}
# only the <!-- kit:<name> --> block is replaced; new: after $After, else under the doc links
function Set-KitDescSection([string]$Desc, [string]$Name, [string]$Body, [string]$After) {
  $s = "<!-- kit:$Name -->"; $e = "<!-- /kit:$Name -->"; $block = "$s`n$Body`n$e"; $d = "$Desc" -replace "`r`n", "`n"
  $i = $d.IndexOf($s); $j = if ($i -ge 0) { $d.IndexOf($e, $i) } else { -1 }
  if ($i -ge 0 -and $j -gt $i) { return $d.Substring(0, $i) + $block + $d.Substring($j + $e.Length) }
  $ae = "<!-- /kit:$After -->"; $k = if ($After) { $d.IndexOf($ae) } else { -1 }
  if ($k -ge 0) { $p = $k + $ae.Length; return $d.Substring(0, $p) + "`n`n$block" + $d.Substring($p) }
  $lines = @($d -split "`n"); $last = 0
  $drx = Get-KitDocLabelRx; for ($x = 0; $x -lt $lines.Count; $x++) { if ($drx -and $lines[$x] -match $drx) { $last = $x + 1 } elseif ($lines[$x].Trim()) { break } }
  (@((@($lines | Select-Object -First $last) -join "`n").Trim(), $block, (@($lines | Select-Object -Skip $last) -join "`n").Trim()) | Where-Object { $_ }) -join "`n`n"
}
# checklist item "<id> · <plain words> · <URLs>" (links and a status suffix out of the words); task specs: crafty.ps1 "task spec"
function ConvertTo-KitOneLine([string]$Text) { ("$Text" -replace '\s+', ' ' -replace '\|', '/').Trim() }   # one line, never cut (Writing standards: text wraps, never truncates)
function Format-KitItemText([string]$Id, [string]$Desc, $Urls) {
  $Desc = $Desc -replace '`' -replace '\[([^\]]*)\]\([^)]*\)', '$1' -replace 'https?://\S+' -replace '(?<![\w-])[\w./-]+!\d+' -replace '(?i)(?:\s+[–—-]\s*|\s*\()(?:merged|done|deployed|closed)\)?\s*$' -replace '[\s·,;:–—-]+$'
  (@($Id, (ConvertTo-KitOneLine $Desc), (@($Urls | Where-Object { $_ } | Select-Object -Unique) -join ' ')) | Where-Object { $_ }) -join ' · ' }
function Set-TrackerName([string]$Id, [string]$Name) { $Name = Resolve-KitRenameName $Id $Name; Clear-TrackerMemo $Id; __TrA 'rename' @{ id = $Id; name = $Name } }
# move a task (K54): under -Parent, to another -List, or top-level (-Top); each adapter refuses what its tracker cannot do;
# command adapter: tracker.commands.move
function Move-TrackerTask([string]$Id, [string]$Parent = '', [string]$List = '', [switch]$Top) {
  if (-not ($Parent -or $List -or $Top)) { throw 'tracker move: -Parent, -List or -NoParent' }; if ($Top -and $Parent) { throw 'tracker move: -Parent or -NoParent, not both' }
  Clear-TrackerMemo $Id; $mvT0 = try { Get-TrackerTask $Id } catch { $null }; $mvOld = "$($mvT0.parent)"   # read first: the old parent follows the children it keeps
  $mv = __TrA 'move' @{ id = $Id; parent = $Parent; list = $List; top = [bool]$Top }; Clear-TrackerMemo $Id   # the read above memoised the old parent
  if (($Parent -or $Top) -and -not $__trDry -and ($mvM = Get-KitTaskMeta "$($mvT0.description)").Count -and "$($mvM.parent)" -ne $Parent -and ($mvT = Get-TrackerTask $Id)) { $null = Set-TrackerDescription $Id (Set-KitTaskMeta "$($mvT.description)" (Get-KitShapeMeta @{ parent = $Parent; subtasks = $mvT.subtasks } "$($mvM.key)")) }   # the kit table follows the new shape
  if ($Parent) { $null = Sync-TrackerParent $Id '' -ParentId $Parent -NewChild }
  if ($mvOld -and $mvOld -ne $Parent) { $null = Sync-TrackerParent -ParentId $mvOld }
  $mv }
function Add-TrackerAttachment([string]$Id, [string]$File, [string]$Text) {
  if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { throw "tracker: no such file $File" }
  if (-not (__TrCan attach)) { return Add-TrackerComment $Id "$Text (file $(Split-Path $File -Leaf) kept with the run: the tracker takes no attachments)".Trim() }
  __TrA 'attach' @{ id = $Id; file = $File; text = $Text; leaf = (Split-Path $File -Leaf) }
}
function Get-TrackerTasks([string]$List, [string]$Status) {
  if (-not $List) { $List = [string]$(if ($__trType -in 'github', 'gitlab') { $__trRepo } else { Get-KitSetting 'tracker.list' '' }) }
  # no -List, no tracker.list: every trackerLists container (15 'tracker list' calls without -List failed)
  $tlAll = @(if (-not $List) { @(Get-KitValue 'trackerLists' @()) | Where-Object { $_ } | Select-Object -Unique })
  if ($tlAll.Count) { $tlSeen = @{}; $tlErr = $null; $tlOk = 0
    foreach ($tl in $tlAll) { try { foreach ($t in @(Get-TrackerTasks "$tl" $Status)) { $tk = if ($t.id) { [string]$t.id } else { [guid]::NewGuid() }; if (-not $tlSeen[$tk]) { $tlSeen[$tk] = 1; $t } }; $tlOk++ } catch { if (-not $tlErr) { $tlErr = $_ }; Write-Warning "tracker list $tl failed: $_" } }
    if (-not $tlOk -and $tlErr) { throw $tlErr }; return }   # one list down never hides the others
  # every name of the role in this scope (lists differ: "in test" / "for test"); a role the scope lacks: none; not a role: as given
  $rk = ConvertTo-TrackerStatusKey $Status; $names = @(if ($__trStatus.Contains($rk)) { Get-KitRoleNames $rk $List } else { $Status })
  $seen = @{}; $err = $null; $ok = 0
  foreach ($n in $names) {
    try { foreach ($t in @(__TrA 'list' @{ list = $List; status = $n; logical = $Status })) { $tk = if ($t.id) { [string]$t.id } else { [guid]::NewGuid() }; if ($t -and -not $seen[$tk]) { $seen[$tk] = 1; $t } }; $ok++ }
    catch { if (-not $err) { $err = $_ }; Write-Warning "tracker list $List '$n' failed: $_" }   # a name the list lacks may throw
  }
  if (-not $ok -and $err) { throw $err }
}
# ---- prior: check before creating (owner rule: reuse an existing task, branch, MR or doc, or extend its scope)
# a title's key words (tags, ids, filler dropped)
function Get-KitTitleWords([string]$Text) {
  $stop = 'the', 'and', 'for', 'with', 'from', 'into', 'when', 'that', 'this', 'not', 'are', 'was', 'has', 'have', 'its', 'all', 'can', 'via', 'per', 'but', 'more'
  @(([regex]::Replace("$Text".ToLower(), '\[[^\]]*\]|\S*\d\S*', ' ') -split '[^a-z]+') | Where-Object { $_.Length -ge 3 -and $_ -notin $stop } | Select-Object -Unique)
}
# score = shared key words (2+) / the shorter title's, over tracker.duplicateScore
function Find-KitSimilarTasks([string]$Name, [string]$List, [string]$Parent, [string[]]$Related, [string[]]$Skip = @()) {
  $mine = @(Get-KitTitleWords $Name); if (-not $mine.Count) { return }
  $c = @{}; if (-not $Parent -or $Parent -eq '-') { foreach ($st in @($__trStatus.Keys | Where-Object { $_ -ne 'closed' })) { foreach ($x in @(Get-TrackerTasks $List $st)) { $c["$($x.id)"] = $x } } }
  foreach ($id in @(@($Parent) + @($Related) | Where-Object { $_ -and $_ -ne '-' })) { $v = Get-TrackerTask $id; if ($id -ne $Parent -and $v.name) { $c[$id] = $v }; foreach ($s in @($v.subtasks)) { if (-not (Test-TrackerStatus "$($s.status)" 'closed')) { $c["$($s.id)"] = $s } } }
  $min = [double](Get-KitParam 'tracker.duplicateScore')
  # a shared title prefix ("<wave> — ...", "[Area] ...") is no duplicate evidence: its words leave both sides
  $pfx = { param($t) if ("$t" -match '^(.{3,}?)(\s[—–-]\s|:\s|\]\s)') { "$(@(Get-KitTitleWords $Matches[1]))" } }; $myP = & $pfx $Name
  @(foreach ($x in $c.Values) { if ("$($x.id)" -in $Skip -or "$($x.id)" -eq $Parent) { continue }
      $w = @(Get-KitTitleWords $x.name); $me2 = $mine; if ($myP -and (& $pfx $x.name) -eq $myP) { $pw = $myP -split ' '; $w2 = @($w | Where-Object { $_ -notin $pw }); $m3 = @($mine | Where-Object { $_ -notin $pw }); if ($w2.Count -ge 2 -and $m3.Count -ge 2) { $w = $w2; $me2 = $m3 } }
      $n = @($w | Where-Object { $_ -in $me2 }).Count; $lo = [math]::Max(2, [math]::Min($w.Count, $me2.Count))
      if ($n -ge 2 -and $n / $lo -ge $min) { [pscustomobject]@{ id = "$($x.id)"; name = $x.name; score = [math]::Round($n / $lo, 2) } } }) | Sort-Object score -Descending
}
# ---- ask bugs: ONE open QA collector [Bug] per ask; a "[kit:bug:<key>]" section per source; known signatures = duplicates
function ConvertTo-KitBugNorm([string]$Text) { ((("$Text" -replace '\\(.)', '$1') -replace '/\d+(?=/|\b)', '/{id}') -replace '\s+', ' ').ToLower().Trim() }
# a whole signature in a text (vector.py:120 is not in vector.py:1205)
function Test-KitBugSig([string]$Hay, [string]$Sig) { $q = ConvertTo-KitBugNorm $Sig; $q.Length -ge 6 -and $Hay -match "(?<![\w.:-])$([regex]::Escape($q))(?![\w/:-])" }
# .signature, else file:line (not host:port) and URLs with a path (hash routes kept) in observed / cause
function Get-KitDefectSigs($Check) {
  if ($Check.signature) { return @(@($Check.signature) | ForEach-Object { "$_".Trim() } | Where-Object { $_.Length -ge 6 }) }
  $t = "$($Check.observed) $($Check.cause)"
  $fl = [regex]::Matches($t, '(?<![\w./\\:-])[\w./\\-]+\.(?<x>[A-Za-z]\w{0,4}):\d+(?![\w/])') | Where-Object { $_.Groups['x'].Value -notmatch '^(com|org|net|io|dev|app|co|uk|eu|local|internal|cloud|ai)$' }
  $url = [regex]::Matches($t, 'https?://[^/\s]+/[^\s)\]>"''`]+') | ForEach-Object { $_.Value -replace '\?[^#]*' -replace '#(?!/).*$' -replace '[.,;:]+$' } | Where-Object { $_ -notmatch '^https?://[^/]+/?$' }
  @(@(@($fl | ForEach-Object Value) + @($url)) | Select-Object -Unique)
}
# a QA collector [Bug]: text opens with a kit:bug marker or title says "— new defects (n)"; a hand-made [Bug] takes no sections
function Test-KitBugCollector($Task) { "$($Task.name)" -match "[—-]\s*$([regex]::Escape([string](Get-KitSetting 'tracker.bugCollectorTitle' 'new defects')))(\s*\(\d+\))?(:|\s*$)" -or "$($Task.description)".TrimStart() -match '^[^\r\n]*\\?\[kit:bug:[^\]\r\n]+?\\?\][ \t]*(\r?\n|$)' }
# $Defects: [{ label; sig = @(); md; group }]; -Id: the [Bug] this source wrote before; -Mine: its whole unmarked text is this source's
function Add-KitAskBug([string]$Ask, [string]$Key, [string]$Name, [string]$Head, [object[]]$Defects, [string]$List, [string]$Assignee, [string]$Priority = '2', [string]$Id, [switch]$Mine, [switch]$Single) {
  $Name = Format-KitBugName $Name
  $Key = ("$Key" -replace '[^\w.-]+', '_').Trim('_'); if (-not $Key) { throw 'Add-KitAskBug: -Key (the section key) is required' }
  if ($Key.Length -gt 80) { $Key = $Key.Substring(0, 70) + '-' + (Get-KitHash $Key SHA256).Substring(0, 8) }
  Invoke-KitLocked (Join-Path (Get-KitTemp) "claude-kit-bug-$("$(if ($Ask) { $Ask } else { $Key })" -replace '[^\w.-]', '_')") {
    $open = { param($i) if (-not $i) { return }; Clear-TrackerMemo $i; $v = Get-TrackerTask $i; if ($v.name -and -not (Test-TrackerStatus "$($v.status)" 'closed')) { $v } }
    $put = { param($bug)
      $text = "$($bug.description)".TrimEnd()   # markers read back markdown-escaped too ("\[kit:bug:a\_b\]")
      $ms = @([regex]::Matches($text, '(?m)^[^\r\n]*\\?\[kit:bug:(?<k>[^\]\r\n]+?)\\?\][ \t]*\r?$'))
      $lead = if ($ms.Count) { $text.Substring(0, $ms[0].Index).TrimEnd() } elseif ($Mine -and $bug.id -eq $Id) { '' } else { $text }
      $secs = [ordered]@{}; for ($j = 0; $j -lt $ms.Count; $j++) { $end = if ($j + 1 -lt $ms.Count) { $ms[$j + 1].Index } else { $text.Length }; $secs[($ms[$j].Groups['k'].Value -replace '\\')] = $text.Substring($ms[$j].Index, $end - $ms[$j].Index).TrimEnd() }
      $hay = ConvertTo-KitBugNorm ((@($lead) + @($secs.Keys | Where-Object { $_ -ne $Key } | ForEach-Object { $secs[$_] })) -join "`n")
      $new = @(); $dup = @()
      foreach ($d in @($Defects | Where-Object { $_ })) {
        $hit = @($d.sig | Where-Object { Test-KitBugSig $hay $_ }) | Select-Object -First 1
        if ($hit) { $dup += "$($d.label) (``$hit``)" } else { $new += $d } }
      $sec = Format-KitDoc bug-section @{ key = $Key; head = @($Head | Where-Object { $_ } | ForEach-Object { "$_".TrimEnd() }); dups = @($dup)   # formats/bug-section.json
        groups = @(foreach ($g in @($new | ForEach-Object { "$($_.group)" } | Select-Object -Unique)) { @{ group = $g; defects = @($new | Where-Object { "$($_.group)" -eq $g } | ForEach-Object { "$($_.md)".TrimEnd() }) } }) }
      if (-not $bug.id) { return [pscustomobject]@{ section = $sec; duplicates = $dup } }
      $secs[$Key] = $sec; $null = Set-TrackerDescription $bug.id ((@($lead | Where-Object { $_ }) + @($secs.Values)) -join "`n`n")
      [pscustomobject]@{ id = $bug.id; url = (Get-TrackerUrl $bug.id); action = $(if ($Id -and $bug.id -eq $Id) { 'updated' } else { 'appended' }); duplicates = $dup }
    }
    $bug = & $open $Id; if ($bug -and -not ($Mine -or (Test-KitBugCollector $bug))) { $bug = $null }   # a hand-made [Bug] adopted before
    if (-not $bug -and $Ask -and $Ask -ne '-' -and -not $Single) { Clear-TrackerMemo $Ask   # -Single: its own [Bug], never the ask's collector
      $bug = @(foreach ($sb in @((Get-TrackerTask $Ask).subtasks | Where-Object { (Test-KitBugTask $_) -and -not (Test-TrackerStatus "$($_.status)" 'closed') })) { if (($v = & $open $sb.id) -and (Test-KitBugCollector $v)) { $v; break } }) | Select-Object -First 1 }
    if ($bug) { return & $put $bug }
    $s0 = & $put ([pscustomobject]@{ id = $null; description = '' })
    $t = try { New-TrackerTask -List $List -Name $Name -Description $s0.section -Parent $Ask -Assignee $Assignee -Priority $Priority } catch {   # owner rule: grow a related open task
      if ("$_" -match 'UNKNOWN: the duplicate check failed') { New-TrackerTask -List $List -Name $Name -Description $s0.section -Parent $Ask -Assignee $Assignee -Priority $Priority -NewTask 'ask bug: duplicate check unavailable' }
      elseif ("$_" -match 'possible duplicate of (\S+)') { $rid = $Matches[1]; if (($b2 = & $open $rid) -and (Test-KitBugCollector $b2) -and (Test-KitSameArea $b2 $Ask)) { return & $put $b2 }   # naming: never another area's collector
        New-TrackerTask -List $List -Name $Name -Description $s0.section -Parent $Ask -Assignee $Assignee -Priority $Priority -NewTask "ask bug: the related task $rid is closed or not a QA collector" } else { throw } }
    if ($t.id) { [pscustomobject]@{ id = $t.id; url = $(if ($t.url) { $t.url } else { Get-TrackerUrl $t.id }); action = 'created'; duplicates = @() } }
  }
}
# the run (launch records' areaTasks, 14 days) that launched $Task with other areas: @{ wave = in one; tasks = its other task ids }
function Get-KitSiblingTasks([string]$Task) {
  $sibIds = [Collections.Generic.List[string]]::new(); $inWave = $false
  foreach ($lr in @(Get-ChildItem -LiteralPath (Get-KitPath launches) -Filter '*.json' -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-14) })) {
    $rec = try { Get-Content -LiteralPath $lr.FullName -Raw | ConvertFrom-Json } catch { $null }; if ($env:KIT_RUN -and "$($rec.run)" -ne $env:KIT_RUN) { continue }   # the caller's own run only
    $at = $rec.areaTasks
    $ids = @(if ($at) { (Get-KitProps $at).Value | ForEach-Object { "$_" } }); if ($ids.Count -lt 2 -or $ids -notcontains $Task) { continue }
    $inWave = $true; foreach ($x in $ids) { if ($x -and $x -ne $Task -and -not $sibIds.Contains($x)) { $sibIds.Add($x) } } }
  [pscustomobject]@{ wave = $inWave; tasks = @($sibIds) }
}
# gate before work (wt lease / new, devtools.py mr / finish / doc): -Override is logged. In a wave (one run, several areas: audit
# 2026-11-27, 1,823 overrides, most of them same-wave agents) this task's own refs and its run's sibling tasks are INFO, never a stop
function Assert-KitPrior([string]$Task, [string]$Repo, [string]$What, [string]$Override, [string]$Reuse) {
  if (-not $Task) { return }
  $p = (Read-KitState (Get-KitTaskFile $Task)).prior
  $fresh = $p.at -and ((Get-Date) - [datetime]$p.at).TotalHours -lt [double](Get-KitParam 'prior.validHours')
  if (-not $fresh -and -not $Override) { throw "$What refused: run crafty.ps1 prior -Task $Task first (check before create)" }
  $found = @($p.found | Where-Object { $_ -and $_.kind -notin '', 'doc', 'qa' -and -not ($Reuse -and (($_.kind -eq 'branch' -and ("$($_.ref)" -replace '^origin/') -eq $Reuse) -or @($_.branches) -contains $Reuse)) })   # -Reuse: that branch is this work
  $sib = if ($found.Count) { Get-KitSiblingTasks $Task } else { [pscustomobject]@{ wave = $false; tasks = @() } }
  $ownRefs = @(if ($sib.wave) { $found | Where-Object { $_.tagged -or ($_.kind -eq 'task' -and "$($_.ref)" -in $sib.tasks) } })
  $hit = @($found | Where-Object { $_ -notin $ownRefs -and ($_.kind -eq 'task' -or -not $_.repo -or -not $Repo -or ($_.repo -split '[\\/]')[-1] -eq ($Repo -split '[\\/]')[-1]) })   # no -Repo (guard, repo unknown): every hit stops
  if ($Override) { $lf = @{ task = $Task; what = $What; reason = $Override }; if ($fresh) { $lf.matched = @($hit | ForEach-Object { [ordered]@{ kind = $_.kind; ref = $_.ref; tagged = [bool]$_.tagged } }) }; Write-KitLog calls prior-override $lf; return }   # supervise flags only other tasks' matches
  foreach ($pf in $ownRefs) { [Console]::Error.WriteLine("INFO ${What}: $(if ($pf.tagged) { "task $Task's own $($pf.kind)" } else { 'a sibling task of its run' }) $($pf.ref): another area of the wave (reuse it if it is yours)") }
  foreach ($pf in @($found | Where-Object { $_.tagged -and $_ -notin $hit -and $_ -notin $ownRefs })) { [Console]::Error.WriteLine("INFO ${What}: paired $($pf.kind) $($pf.ref) (task $Task, another repo)") }   # same task, another repo: never a stop
  if ($hit.Count) { Write-KitLog calls prior-refused @{ task = $Task; what = $What; found = "$($hit[0].kind) $($hit[0].ref)" }
    throw "$What refused: already exists: $(@($hit | ForEach-Object { "$($_.kind) $($_.ref) $($_.title)" }) -join '; '): reuse it (a task: crafty.ps1 tracker scope -Task <id> -Add '<item>'), or rerun with -Override '<why>'" }
}

# failed checks in pokey.ps1 Format-Checks texts; env-data untested checks (not a code bug) skipped
function Get-KitFailedChecks([string[]]$Texts) {
  $seen = @{}
  foreach ($tx in $Texts) {
    $cur = $null; $sect = ''
    foreach ($line in @("$tx" -split '\r?\n') + '## end') {
      if ($line -match '^##\s+[^#]|^###\s+\S+\s+[—-]\s+') {
        if ($cur -and -not $seen[$cur.id] -and -not ($sect -match '^##\s+Untested' -and $cur.nt) -and $cur.screen -notmatch '\((PASS|NOT TESTED|PENDING|OUT OF SCOPE)\b.*\)$') { $seen[$cur.id] = 1; $cur.Remove('nt'); $cur }
        $cur = $null; if ($line -match '^###\s+(?<id>\S+)\s+[—-]\s+(?<screen>.+)$') { $cur = [ordered]@{ id = $Matches.id; screen = $Matches.screen.Trim(); saw = '' } } else { $sect = $line }
      } elseif ($cur -and $line -match '^\*\*Saw:\*\*\s*(?<s>.+)$') { $s = ($Matches.s -split '\| Independent re-test')[0].Trim(); $cur.nt = $s -match '\(cause: env-data\)'; $cur.saw = if ($s.Length -gt 500) { $s.Substring(0, 497) + '...' } else { $s } }
    }
  }
}
# a web link as [text](url)
function Format-KitMdLink([string]$Url, [string]$Text = 'open') { if ($Url -match '^https?://\S+$') { "[$Text]($Url)" } else { $Url } }
# for tracker fields that show text as typed
function ConvertTo-KitPlainText([string]$Text) {
  $t = [regex]::Replace($Text, '\[([^\]\n]+)\]\((https?://[^)\s]+)\)', { if ($args[0].Groups[1].Value -eq $args[0].Groups[2].Value) { $args[0].Groups[2].Value } else { "$($args[0].Groups[1].Value) ($($args[0].Groups[2].Value))" } })
  [regex]::Replace(($t -replace '\*\*([^*\n]+)\*\*', '$1'), '`([^`\n]+)`', '$1')
}
# Markdown -> blocks for trackers storing rich text (ADF, wiki, HTML): table (only with a |---| rule), item, para
function ConvertFrom-KitMarkdown([string]$Text) {
  $mdLines = @(("$Text" -replace "`r", '') -split "`n")
  for ($i = 0; $i -lt $mdLines.Count; $i++) {
    $t = $mdLines[$i].Trim(); if (-not $t) { continue }
    if ($t -match '^\|.*\|$' -and $i + 1 -lt $mdLines.Count -and $mdLines[$i + 1].Trim() -match '^\|(\s*:?-+:?\s*\|)+$') {
      $tblRows = [Collections.Generic.List[object]]::new()
      for ($j = $i; $j -lt $mdLines.Count -and $mdLines[$j].Trim() -match '^\|.*\|$'; $j++) {
        if ($j -eq $i + 1) { continue }; $r = $mdLines[$j].Trim()
        $tblRows.Add(@($r.Substring(1, $r.Length - 2) -split '(?<!\\)\|' | ForEach-Object { ($_ -replace '\\\|', '|').Trim() }))
      }
      [pscustomobject]@{ type = 'table'; rows = $tblRows.ToArray() }; $i = $j - 1; continue
    }
    if ($t -match '^[-*+]\s+(?<s>.*)$') { [pscustomobject]@{ type = 'item'; text = $Matches.s }; continue }
    [pscustomobject]@{ type = 'para'; text = $t }
  }
}
# inline Markdown -> runs (mark: '' / bold / code / link with url / br), adjacent plain text joined
function ConvertFrom-KitMdInline([string]$Text) {
  $runs = [Collections.Generic.List[object]]::new()
  foreach ($m in [regex]::Matches("$Text", '\*\*(?<b>[^*\n]+)\*\*|`(?<c>[^`\n]+)`|\[(?<lt>[^\]\n]+)\]\((?<lu>https?://[^)\s]+)\)|(?<br><br\s*/?>)|(?<t>[^*`\[<]+|.)')) {
    $g = $m.Groups
    $run = if ($g['b'].Success) { @{ text = $g['b'].Value; mark = 'bold' } } elseif ($g['c'].Success) { @{ text = $g['c'].Value; mark = 'code' } }
    elseif ($g['lt'].Success) { @{ text = $g['lt'].Value; mark = 'link'; url = $g['lu'].Value } } elseif ($g['br'].Success) { @{ text = ''; mark = 'br' } } else { @{ text = $m.Value; mark = '' } }
    if (-not $run.mark -and $runs.Count -and -not $runs[-1].mark) { $runs[-1].text += $run.text } else { $runs.Add($run) }
  }
  $runs.ToArray()
}
# rows: , @(cells)
function Format-KitMdTable([string[]]$Head, $Rows) {
  "| $($Head -join ' | ') |"; "|$('---|' * $Head.Count)"
  foreach ($r in @($Rows)) { "| $(@($r | ForEach-Object { Get-KitMdCell $_ }) -join ' | ') |" }
}
# one markdown table cell: one line, pipes escaped, empty -> — (engine callers pass cells through it)
function Get-KitMdCell($Text) { $s = ("$Text" -replace '[\r\n]+', ' ' -replace '\|', '\|').Trim(); if ($s) { $s } else { '—' } }
# "A: <label> — <trade-off>" -> the native question tools' shape
function Get-KitDecisionChoices([string[]]$Options, [string]$Recommend) {
  foreach ($o in $Options) {
    $k, $t = if ($o -match '^\s*(\w+)\s*[:)]\s*(.*)$') { $Matches[1], $Matches[2] } else { '', $o }
    $l, $d = "$t" -split '\s+[—–]\s+', 2
    [pscustomobject]@{ key = $k; label = "$l".Trim(); description = "$d".Trim(); recommended = [bool]($k -and $Recommend -match "^\s*$k\b") }
  }
}
# a decision's choices, recommended first (a v1 record holds "A: ..." strings)
function Get-KitDecisionOrder($d) {
  $ch = @(foreach ($o in @($d.options)) { if ($o -is [string]) { Get-KitDecisionChoices $o $d.recommend } else { $o } })
  @($ch | Where-Object recommended) + @($ch | Where-Object { -not $_.recommended })
}
# contracts note, and the fallback for a CLI with no question tool
function Format-KitDecision($d) { Format-KitDoc decision-request (ConvertTo-KitDecisionRequestData $d) }   # formats/decision-request.json
function ConvertTo-KitDecisionRequestData($d) {
  @{ id = "$($d.id)"; agent = "$($d.agent)"; item = "$($d.item)"; task = "$($d.task)"; mrs = @($d.mrs | Where-Object { $_ } | ForEach-Object { "$_" }); question = "$($d.question)"
    fyi = ($d.blocking -eq $false); recommend = "$($d.recommend)"
    options = @(foreach ($c in Get-KitDecisionOrder $d) { @{ key = Get-KitMdCell "$($c.key)$(if ($c.recommended) { ' (recommended)' })"; label = Get-KitMdCell $c.label; tradeoff = Get-KitMdCell $c.description } }) }
}
# numbered so the owner answers "1 A, 2 B"
function Format-KitFyiList($Decisions) { if (@($Decisions).Count) { Format-KitDecisionList $Decisions fyi } }
# decide list (log) and the FYI list: formats/decision-list.json
function Format-KitDecisionList($Decisions, [string]$Style) { Format-KitDoc decision-list (ConvertTo-KitDecisionListData $Decisions $Style) }
function ConvertTo-KitDecisionListData($Decisions, [string]$Style) {
  $n = 0; @{ style = $Style; decisions = @(foreach ($d in @($Decisions)) { $n++
      @{ n = $n; state = "$($d.status)".ToUpper(); id = "$($d.id)"; run = "$($d.run)"; agent = "$($d.agent)"; item = "$($d.item)"; task = "$($d.task)"; question = "$($d.question)"; recommend = "$($d.recommend)"; answer = "$($d.answer)"; rationale = "$($d.rationale)"
        options = @(Get-KitDecisionOrder $d | ForEach-Object { @{ key = "$($_.key)"; label = "$($_.label)"; recommended = [bool]$_.recommended } }) } }) }
}
# one task's decisions: the last publish (kept after the log trim), the log, live records (newest state wins)
function Get-KitTaskDecisionRows([string]$Task) {
  $rows = [ordered]@{}; $files = @(Read-KitJsonFiles (Get-KitPath decisions))
  foreach ($r in @((Read-KitState (Get-KitTaskFile $Task)).decisions.rows)) { if ($r.id) { $rows["$($r.id)"] = $r } }
  foreach ($d in @(Read-KitLog decisions-log ([datetime]'2000-01-01')) + $files) {
    if (-not ($d.id -and $d.question) -or $d.kind -eq 'envfix' -or ("$($d.task)" -ne $Task -and "$($d.item)" -ne $Task)) { continue }
    $at = if ($d.answeredAt) { $d.answeredAt } else { $d.at }; if ($at -is [datetime]) { $at = (Get-KitStamp stored $at) }   # JSON gives a DateTime: "$x" drops the fraction and offset
    $rows["$($d.id)"] = [ordered]@{ id = "$($d.id)"; at = "$at"; question = "$(if ($d.ask) { $d.ask } else { $d.question })"; answer = "$($d.answer)"
      by = "$($d.by)"; status = "$($d.status)"; supersedes = @($d.supersedes | Where-Object { $_ }) }
  }
  $live = @($files.id)   # a pending row whose record expired unanswered is no open question
  @($rows.Values | Where-Object { $_.status -ne 'pending' -or "$($_.id)" -in $live } | Sort-Object { Get-KitUtcTicks $_.at })
}
function Get-KitUtcTicks($At) { try { ([datetimeoffset]"$At").UtcTicks } catch { 0 } }
# templates.md decisions: one Decisions item per decision "<short id> · <question> → <answer> · <by> <MM-dd>" (resolved),
# a pending ask unresolved, an OLDER answer the same question, -Supersedes or "supersedes dec-<nnnn>" replaced -> "superseded by <id>"
function Format-KitDecisionItems($Rows, [string]$Link, [string]$Task) {
  $its = @(ConvertTo-KitDecisionData $Rows $Link $Task); if (-not $its.Count) { return }
  $tx = Format-KitDoc -Many @($its | ForEach-Object { @{ kind = 'decision-item'; data = $_ } })   # formats/decision-item.json
  for ($i = 0; $i -lt $its.Count; $i++) { [pscustomobject]@{ text = $tx[$i]; done = $its[$i].state -ne 'open' } }
}
function ConvertTo-KitDecisionData($Rows, [string]$Link, [string]$Task) {
  $ans = @($Rows | Where-Object { $_.status -eq 'answered' -and $_.answer }); $sup = @{}; $tk = @{}; foreach ($r in $ans) { $tk["$($r.id)"] = Get-KitUtcTicks $r.at }
  foreach ($r in $ans) {
    $ids = @($r.supersedes) + @([regex]::Matches("$($r.answer)", '(?i)\bsupersedes\s+((?:dec|envfix)-[a-z0-9]+(?:-[a-z0-9]+)*|d-\d{14}-[\w-]+)') | ForEach-Object { $_.Groups[1].Value })
    foreach ($o in $ans) { if ($tk["$($o.id)"] -lt $tk["$($r.id)"] -and ("$($o.id)" -in $ids -or (ConvertTo-KitLetters $o.question) -eq (ConvertTo-KitLetters $r.question))) { $sup["$($o.id)"] = $r.id } }
  }
  $dup = @($Rows | Group-Object { ("$($_.id)" -split '-')[-1] } | Where-Object Count -gt 1 | ForEach-Object Name)
  $sid = { param($i) if ("$i" -match '^(?:dec|envfix)-(.+)$') { return $Matches[1] }; $p = "$i" -split '-'; if ($p[-1] -in $dup) { $p[-2..-1] -join '-' } else { $p[-1] } }   # checklist key (dec-12: 12, dec-a-b: a-b; d-<stamp>: its tail)
  $day = { param($r) try { ([datetimeoffset]"$($r.at)").ToString('MM-dd') } catch { '' } }
  $q = { param($r) $t = ("$($r.question)" -replace "\s*\($([regex]::Escape($Task))\)", '').Trim(); if ($t -match '^(.{4,}?\?)(\s|$)') { $t = $Matches[1] }; $t }
  $a = { param($r) ("$($r.answer)" -replace '\s*\([\w ]+,? \d{4}-\d\d-\d\d(?: \d\d:\d\d)?\)', '' -replace '\([\w ]+,? \d{4}-\d\d-\d\d(?: \d\d:\d\d)?;\s*', '(').Trim() }   # "(owner, <date>)": the item says both
  foreach ($r in @($Rows | Where-Object { $_.status -eq 'pending' -or ($_.status -eq 'answered' -and $_.answer) })) {
    $f = $sup["$($r.id)"]; $hop = 0; while ($sup.ContainsKey("$f") -and $hop++ -lt 20) { $f = $sup["$f"] }
    @{ id = "$(& $sid $r.id)"; question = "$(& $q $r)"; state = $(if ($r.status -eq 'pending') { 'open' } elseif ($f) { 'superseded' } else { 'answered' }); day = "$(& $day $r)"
      newer = $(if ($f) { "$(& $sid $f)" } else { '' }); answer = "$(& $a $r)"; by = $(if ($r.by) { "$($r.by)" } else { 'owner' }) } }
  if ($Link) { @{ state = 'plan'; link = $Link } }
}
# blocking decisions as ONE native question call (AskUserQuestion: 4 questions, 4 options, header <= 12 chars)
function ConvertTo-KitAskPayload($Decisions, [int]$Max = 4) {
  $ds = @($Decisions | Where-Object { @(Get-KitDecisionOrder $_).Count -ge 2 } | Select-Object -First $Max)   # the tools need 2-4 options
  [pscustomobject]@{ ids = @($ds | ForEach-Object id); questions = @(foreach ($d in $ds) {
    $h = if ("$($d.item)") { "$($d.item)" } else { 'Decision' }
    [pscustomobject]@{ question = $d.question; header = $h.Substring(0, [math]::Min(12, $h.Length)); multiSelect = $false
      options = @(Get-KitDecisionOrder $d | Select-Object -First 4 | ForEach-Object { [pscustomobject]@{ label = "$($_.key): $($_.label)$(if ($_.recommended) { ' (Recommended)' })" -replace '^: ', ''; description = $_.description } }) } }) }
}
# ---- git-host: git-host + ci adapters (docs/reference/adapters.md); Invoke-HostVerb <verb> @{ repo = '<group/name>'; n; ... }
# host name -> adapter; '' = unknown (self-hosted on its own name: set gitHostType)
function Get-HostKind([string]$HostName) { switch -Regex ($HostName) { 'github' { 'github' } 'bitbucket' { 'bitbucket' } 'dev\.azure\.com|visualstudio\.com' { 'azure' } 'gitea|forgejo|codeberg' { 'gitea' } 'gitlab' { 'gitlab' } default { '' } } }
if (-not (Get-KitValue 'gitHost' '') -and ($__o = @(@(Get-KitValue 'repos' @()).checkout | Where-Object { $_ -and (Test-Path $_) })[0]) -and "$(git -C $__o remote get-url origin 2>$null)" -match '^(?:\w+://)?(?:[^@/]+@)?(?:ssh\.)?([^/:]+)') { $KitConf.GitHost = $Matches[1] }
$script:HostType = ([string](Get-KitValue 'gitHostType' (Get-HostKind $KitConf.GitHost))).ToLower()
# gitHost unset, no checkout origin: the vendor's public host
if (-not $KitConf.GitHost -and ($__hd = @{ gitlab = 'gitlab.com'; github = 'github.com'; bitbucket = 'bitbucket.org'; azure = 'dev.azure.com' }[$script:HostType])) { $KitConf.GitHost = $__hd }
$script:MrSegRx = '(?:-/merge_requests|pulls?|pull-requests|pullrequest)'
function ConvertFrom-MrUrl([string]$Url) {
  if ($Url -notmatch '^https?://(?<h>[^/\s]+)/(?<p>[^\s?#]+?)/(?<s>-/merge_requests|pulls?|pull-requests|pullrequest)/(?<n>\d+)') { return $null }
  $t = @{ '-/merge_requests' = 'gitlab'; pull = 'github'; pulls = 'gitea'; 'pull-requests' = 'bitbucket'; pullrequest = 'azure' }[$Matches.s]
  @{ repo = $Matches.p -replace '/_git/', '/'; n = $Matches.n; type = $(if ($t -eq 'github' -and (Get-HostKind $Matches.h) -eq 'gitea') { 'gitea' } else { $t }) }
}
function Get-HostProject([string]$Repo, [switch]$Raw) {
  $p = if ($Repo -match '/') { $Repo } elseif ($KitConf.GitlabGroup) { "$($KitConf.GitlabGroup)/$Repo" } else { $Repo }
  if ($Raw) { $p } else { [uri]::EscapeDataString($p) }
}
function Get-RepoConf([string]$Repo, [string]$Key, $Default) {
  $n = ("$Repo" -split '/')[-1]
  foreach ($r in @(Get-KitValue 'repos' @())) { if (($r.name -in $n, $Repo -or @($r.aliases) -contains $n) -and "$((Get-KitMember $r $Key))" -ne '') { return (Get-KitMember $r $Key) } }
  $Default
}
# Main lines of a repo: repos[].target (default) + repos[].targets [{branch, paths, label}]
function Get-KitMainLines([string]$Repo) { @(@(Get-RepoConf $Repo 'target' '') + @(@(Get-RepoConf $Repo 'targets' @()) | ForEach-Object { $_.branch }) | Where-Object { $_ } | Select-Object -Unique) }
# The main line for the paths a change touches: unmatched paths do not vote (none matched = the default); two lines = refused
function Resolve-KitTarget([string]$Repo, [string[]]$Paths = @()) {
  $ts = @(Get-RepoConf $Repo 'targets' @()); $def = "$(Get-RepoConf $Repo 'target' '')"
  $hit = @(foreach ($p in @(Split-KitList $Paths '[,\r\n]+')) { $q = ("$p" -replace '\\', '/') -replace '^\./', ''; $m = $ts | Where-Object { $t = $_; @($t.paths | Where-Object { $q -like $_ }).Count } | Select-Object -First 1; if ($m) { "$($m.branch)" } }) | Sort-Object -Unique
  if (@($hit).Count -gt 1) { throw "main lines: this change touches $(@($hit) -join ' and ') (repos[].targets of $Repo): split it into one change per main line" }
  if ($hit) { "$hit" } else { $def }
}
# repos[].ci: a CI type string or an object ({ type, mrPipelines }); only the type names the adapter
function Get-KitCiType([string]$Repo, [string]$HostT = $script:HostType) { $rc = Get-RepoConf $Repo 'ci' 'host'; $c = ([string]$(if ($rc -is [string]) { $rc } elseif ($rc.type) { $rc.type } else { 'host' })).ToLower(); if ($c -eq 'external') { $c = ([string](Get-KitSetting 'ci.type' 'host')).ToLower() }; if ($c -eq 'host') { $HostT } else { $c } }
function __HostJson($out) { $t = (@($out) | ForEach-Object { "$_" }) -join "`n"; if (-not $t.Trim()) { return $null }; try { $t | ConvertFrom-Json } catch { $null } }
function __Enc([string]$s) { [uri]::EscapeDataString($s) }
function __Del($a) { [bool](Get-RepoConf $a.repo 'deleteBranch' $true) }
function __Query([string]$q) { $h = @{}; foreach ($kv in ($q -split '&' | Where-Object { $_ })) { $k, $v = $kv -split '=', 2; $h[[uri]::UnescapeDataString($k)] = [uri]::UnescapeDataString("$v") }; $h }
function __HostSet([string]$Key, $Default) { Get-KitSetting "gitHostApi.$Key" $Default }
function __Cli([string]$Exe, [string]$Path, [string]$Method = 'GET', [hashtable]$Fields = @{}, [switch]$Json, [switch]$Res) {
  if (-not (Get-Command $Exe -ErrorAction SilentlyContinue)) { return $null }
  $a = @('api'); if ($Method -ne 'GET') { $a += @('-X', $Method) }; $a += $Path; $f = $null
  if ($Json) { $f = New-KitTempFile '.json';[IO.File]::WriteAllText($f, ($Fields | ConvertTo-Json -Compress -Depth 10)); $a += @('-H', 'Content-Type: application/json', '--input', $f) }
  else { foreach ($k in $Fields.Keys) { $a += @('-f', "$k=$($Fields[$k])") } }
  try { $r = Invoke-KitRetry { Invoke-KitNetExe $Exe $a } -Connect:($Method -ne 'GET') } finally { if ($f) { Remove-Item $f -Force -ErrorAction SilentlyContinue } }
  if ($Res) { return $r }
  if ($r.code) { $global:KitHostFailed = $true; $global:KitHostError = "$Exe api ${Path}: exit $($r.code): $("$($r.err) $($r.out)".Trim())"; if ($r.timedOut -or (Test-KitTransient $r.err)) { Write-Warning "githost: $Exe api $Path failed on the network: $($r.err)" }; return $null }
  if ($Path -match '/(trace|logs)$') { return $r.out }
  __HostJson $r.out
}
function __Files($files) { @($files | ForEach-Object { [pscustomobject]@{ new_path = $_.filename; old_path = $(if ($_.previous_filename) { $_.previous_filename } else { $_.filename }) } }) }
function __CiWord([string]$w) {
  switch -Regex ($w) { '^(success|successful|succeeded|neutral|passed)$' { 'success' } '^(skipped|not_built|not_executed)$' { 'skipped' } '^(cancel+ed|aborted|stopped)$' { 'canceled' }
    '^(fail|failure|failed|error|errored|broken|infrastructure_fail|timed_out|action_required|startup_failure|unstable|partiallysucceeded)$' { 'failed' } '^(manual|paused|blocked|waiting)$' { 'manual' } '^scheduled$' { 'scheduled' } '^(pending|queued|created|notstarted|postponed)$' { 'pending' } default { 'running' } }
}
function __CiRoll([string[]]$s) { $s = @($s | Where-Object { $_ }); if (-not $s.Count) { return $null }; foreach ($w in 'failed', 'canceled', 'running', 'pending', 'manual', 'scheduled') { if ($s -contains $w) { return $w } }; if ($s -contains 'success') { 'success' } else { 'skipped' } }
function __CiRun($Id, $Sha, $Status, $CreatedAt = $null, $UpdatedAt = $null, $Url = $null) { $o = [ordered]@{ id = $Id; sha = $Sha; created_at = $CreatedAt; updated_at = $(if ($UpdatedAt) { $UpdatedAt } else { $CreatedAt }); status = $Status }; if ($Url) { $o.url = $Url }; [pscustomobject]$o }
function __CiJob($Id, $Name, $Status, $FinishedAt = $null) { $o = [ordered]@{ id = $Id; name = $Name; status = $Status }; if ($FinishedAt) { $o.finished_at = $FinishedAt }; [pscustomobject]$o }
function __CiStat($Id, $Status) { if ($Status) { [pscustomobject]@{ id = $Id; status = $Status } } }
function __CommitObj($Sha, $Date = $null) { if ($Sha) { $o = [ordered]@{ id = $Sha }; if ($Date) { $o.committed_date = $Date }; [pscustomobject]$o } }

# MR objects (vendors: adapters/): __Mr fills the kit's shape; __GhMr maps a GitHub-shaped PR (github, gitea)
function __Mr([hashtable]$H) {
  $o = [ordered]@{ iid = $null; title = ''; state = ''; source_branch = ''; target_branch = ''; sha = ''; merge_commit_sha = $null; squash_commit_sha = $null; merged_at = $null; created_at = $null
    updated_at = $null; draft = $false; has_conflicts = $false; detailed_merge_status = ''; merge_when_pipeline_succeeds = $false; web_url = ''; head_pipeline = $null }
  foreach ($k in $H.Keys) { $o[$k] = $H[$k] }; [pscustomobject]$o
}
function __GhMr($p) {
  if (-not $p -or -not $p.number) { return $null }
  __Mr @{ iid = $p.number; title = $p.title; state = $(if ($p.merged_at -or $p.merged) { 'merged' } elseif ($p.state -eq 'open') { 'opened' } else { 'closed' }); source_branch = $p.head.ref; target_branch = $p.base.ref
    sha = $p.head.sha; merge_commit_sha = $p.merge_commit_sha; merged_at = $p.merged_at; created_at = $p.created_at; updated_at = $p.updated_at; draft = [bool]$p.draft; has_conflicts = ($p.mergeable -eq $false)
    detailed_merge_status = $(if ($p.mergeable_state -eq 'dirty' -or $p.mergeable -eq $false) { 'conflict' } else { [string]$p.mergeable_state }); merge_when_pipeline_succeeds = [bool]$p.auto_merge; web_url = $p.html_url; author = $p.user.login; description = [string]$p.body }
}
# adapter:git-host/command: gitHostApi.commands.<verb>
Register-KitAdapter 'git-host' 'command' @{ '*' = { param($a, $v) Invoke-KitCommand 'git-host' (__HostSet 'commands' $null) $v $a } }
# adapter-end:git-host

# adapter:ci/command: ci.commands.<verb>
Register-KitAdapter 'ci' 'command' @{ '*' = { param($a, $v) Invoke-KitCommand 'ci' (Get-KitSetting 'ci.commands' $null) $v $a } }
# adapter:ci/none
Register-KitAdapter 'ci' 'none' @{ 'runs' = { @() }; 'jobs' = { @() }; 'log' = { '' }; 'status' = { $null }; 'config' = { $false }; 'failure' = { $null }; 'parseUrl' = { @{} } }
# adapter-end:ci

$global:KitHostMemo = if ($global:KitHostMemo) { $global:KitHostMemo } else { @{} }
# a CI word -> .state: running | success | failed | canceled | pending | none
function ConvertTo-KitCiState([string]$Word) { if (-not "$Word".Trim()) { 'none' } else { $w = __CiWord $Word; if ($w -in 'success', 'failed', 'canceled', 'running') { $w } elseif ($w -eq 'skipped') { 'none' } else { 'pending' } } }
function __HostState($o) { foreach ($x in @($o | Where-Object { $_ -is [psobject] -and $_.PSObject.Members['status'] })) { $x | Add-Member -Force NoteProperty state (ConvertTo-KitCiState "$($x.status)") }; $o }
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) {
  $t = ([string]$(if ($A.type) { $A.type } else { $script:HostType })).ToLower()
  # no host known: UNKNOWN (null), one hint, never a vendor's call
  $ci = if ($t) { Get-KitCiType $A.repo $t } else { ([string](Get-KitSetting 'ci.type' '')).ToLower() }
  if (-not $(if ($Verb -like 'ci.*') { $ci } else { $t })) { if (-not $script:KitHostWarned) { $script:KitHostWarned = $true; Write-Warning 'githost: unknown git host: set gitHostType (gitlab | github | bitbucket | gitea | azure | command) in kit.local.json' }; $global:KitHostFailed = $true; return $null }
  if ($Verb -eq 'mr.merge') { Assert-KitMergeAllowed $A }
  if ($Verb -in 'mr.merge', 'mr.create' -and -not $A.method) { $A.method = [string](Get-RepoConf $A.repo 'mergeMethod' 'squash') }
  $kind, $name, $v2 = if ($Verb -like 'ci.*') { 'ci', $ci, $Verb.Substring(3) } else { 'git-host', $t, $Verb }
  $mk = "$name|$Verb|$(($A.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join '&')"
  if ($Verb -in 'mr.create', 'mr.update', 'mr.merge', 'mr.unauto') { $global:KitHostMemo.Clear() }
  elseif (-not $NoMemo) {
    $cached = Get-KitMemo $global:KitHostMemo $mk 90 { $null }
    if ($null -ne $cached) { return $cached }
  }
  $ad = $KitAdapters[$kind][$name]
  # core fallbacks: ci.failure, mr.parseRef
  $v = if ($Verb -eq 'ci.failure' -and $ad -and -not $ad.ContainsKey('failure')) { Get-KitCiFailure $A }
  elseif ($Verb -eq 'mr.parseRef' -and $ad -and -not $ad.ContainsKey('mr.parseRef')) { ConvertFrom-KitMrRef "$($A.ref)" }
  else { Invoke-KitAdapter $kind $name $v2 $A }
  if ($Verb -eq 'mr.get' -and $v.state -eq 'opened' -and ($t -ne 'gitlab' -or $ci -ne 'gitlab')) { $v | Add-Member -Force head_pipeline (Invoke-HostVerb 'ci.status' @{ type = $t; repo = $A.repo; sha = $v.sha; ref = $v.source_branch; n = $A.n } -NoMemo:$NoMemo) }
  if ($Verb -in 'ci.runs', 'ci.jobs', 'ci.status') { $null = __HostState $v } elseif ($Verb -in 'mr.get', 'mr.list') { foreach ($m in @($v | Where-Object { $_.head_pipeline })) { $null = __HostState $m.head_pipeline } }
  if ($Verb -notin 'mr.create', 'mr.update', 'mr.merge', 'mr.unauto' -and $null -ne $v) { $global:KitHostMemo[$mk] = @{ at = Get-Date; v = $v; ok = $v } }
  $v
}
# ci.failure: run $A.id's first failed job (-Job: the one a vendor's native failure verb picked) + its log excerpt
function Get-KitCiFailure([hashtable]$A, $Job) {
  $h = @{ repo = $A.repo; type = $A.type }; $j = if ($Job) { $Job } else { @(@(Invoke-HostVerb 'ci.jobs' ($h + @{ id = $A.id })) | Where-Object { $_ -and (ConvertTo-KitCiState "$($_.status)") -eq 'failed' })[0] }; if (-not $j) { return $null }
  $log = "$(Invoke-HostVerb 'ci.log' ($h + @{ id = $j.id }))" -replace '\x1b\[[0-9;]*m' -split "`n"
  [pscustomobject]@{ job = "$($j.name)"; id = $j.id; url = "$($j.web_url ?? $j.url)"; reason = "$($j.reason ?? 'unknown')"; raw = "$($j.failure_reason)"; excerpt = @($log -match '(?i)error|fail|invalid|exception' | Select-Object -Last 8) -join "`n" }
}
# mr.parseRef: MR URL or [<group>/]<repo>!<n> -> @{ repo; n; type }
# an MR ref or URL -> [repo!n](full URL) (owner: full URLs in tracker texts); no URL: the ref as is (devtools.py mr_link)
function Format-KitMrLink([string]$Ref) {
  $r = "$Ref".Trim(); $p = ConvertFrom-KitMrRef $r; if (-not $p) { return $r }
  $u = if ($r -match '^https?://') { $r } else { try { "$(Invoke-HostVerb 'mr.url' @{ repo = $p.repo; n = $p.n })".Trim() } catch { '' } }
  if ($u -notmatch '^https?://[^/\s]+/\S+$') { return $r }; "[$(if ($r -match '^https?://') { "$(($p.repo -split '/')[-1])!$($p.n)" } else { $r })]($u)"
}
# mr.parseRef of a vendor's short MR ref ($Pattern with an (?<n>) group, GitLab !7) in $A.repo; no repo: none
function ConvertFrom-KitMrShortRef([hashtable]$A, [string]$Pattern, [string]$Type) { $r = "$($A.ref)".Trim(); if ($r -notmatch $Pattern) { return (ConvertFrom-KitMrRef $r) }; if ($A.repo) { @{ repo = (Get-HostProject $(if ("$($A.repo)".Contains('/')) { "$($A.repo)" } else { Get-KitRepoName "$($A.repo)" }) -Raw); n = $Matches.n; type = $Type } } }
function ConvertFrom-KitMrRef([string]$Ref) { $r = "$Ref".Trim(); if ($u = ConvertFrom-MrUrl $r) { $u } elseif ($r -match '^(?<repo>[\w./-]+)[!#](?<n>\d+)$') { $rp = $Matches.repo; $rn = $Matches.n; @{ repo = (Get-HostProject $(if ($rp.Contains('/')) { $rp } else { Get-KitRepoName $rp }) -Raw); n = $rn; type = $script:HostType } } }   # an alias ref names its repo
# page links: MR ref / URL or task id -> @{ text = <repo>!<n> | <repo>#<n> | id; url }; no web URL: url '' (plain text)
function Get-KitMrLink([string]$Ref) {
  $r = "$Ref".Trim(); $p = ConvertFrom-KitMrRef $r; if (-not $p) { return @{ text = $r; url = '' } }
  $u = if ($r -match '^https?://') { $r } else { try { "$(Invoke-HostVerb 'mr.url' @{ repo = $p.repo; n = $p.n })".Trim() } catch { '' } }
  @{ text = "$(Get-KitRepoName (("$($p.repo)" -split '/')[-1]))$(if ("$($p.type)" -in 'gitlab', 'azure') { '!' } else { '#' })$($p.n)"; url = $(if ($u -match '^https?://[^/\s]+/\S+$') { $u } else { '' }) }
}
function Get-KitTaskLink([string]$Id) { $i = "$Id".Trim(); $u = if ($i) { try { "$(Get-TrackerUrl $i)".Trim() } catch { '' } }; @{ text = $i; url = $(if ($u -match '^https?://[^/\s]+/\S+$') { $u } else { '' }) } }
# a repo alias or host path leaf -> the repos[] name (api -> backend); unknown: as given
function ConvertTo-KitMrKeys($Mrs) {
  foreach ($x in @(@($Mrs) | ForEach-Object { "$_" -split '[,;\s]+' } | Where-Object { $_ })) {
    $u = ConvertFrom-MrUrl $x
    $r = if ($u) { "$(($u.repo -split '/')[-1])!$($u.n)" } else { $x -replace '^[\w./-]+/(?=[\w.-]+![0-9]+$)' }
    if ($r -match '^(?<r>.+?)!(?<n>\d+)$') { "$(Get-KitRepoName $Matches.r)!$($Matches.n)".ToLower() } else { $r.ToLower() }
  }
}
function Get-KitRepoName([string]$Name) {
  if (-not $script:KitRepoNames) { $script:KitRepoNames = @{}; foreach ($rp in @(Get-KitValue 'repos' @())) { foreach ($n in @(@($rp.name) + @($rp.aliases) | Where-Object { $_ })) { $script:KitRepoNames["$n".ToLower()] = "$($rp.name)" } } }
  $k = "$Name".Trim(); if ($script:KitRepoNames.ContainsKey($k.ToLower())) { $script:KitRepoNames[$k.ToLower()] } else { $k }
}
# MR CLIs the guard and setup -Allow read; gitHostApi.hostCli adds more
$script:KitHostCli = [ordered]@{
  gitlab = @{ exe = 'glab'; noun = 'mr'; allow = 'mr *', 'api *', 'auth status*'; source = '-s', '--source-branch'; target = '-b', '--target-branch'; title = '-t', '--title'; valued = '-R', '--repo', '-m', '--message', '--squash-message', '--sha' }
  github = @{ exe = 'gh'; noun = 'pr'; allow = 'pr *', 'auth status*'; source = '-H', '--head'; target = '-B', '--base'; title = '-t', '--title'; valued = '-R', '--repo', '-b', '--body', '-F', '--body-file', '-t', '--subject', '--match-head-commit', '-A', '--author-email'; noAuto = '--disable-auto' }
}
function Get-KitHostCli { @($script:KitHostCli.Values) + @(@(__HostSet 'hostCli' @()) | Where-Object exe | ForEach-Object { $h = @{}; (Get-KitProps $_) | ForEach-Object { $h[$_.Name] = $_.Value }; $h }) }
# LEGACY shim: a GitLab REST path -> a host verb (crafty.ps1 scope still calls it)
function Invoke-HostApi([string]$Path, [string]$Method = 'GET', [hashtable]$Fields = @{}, [switch]$NoMemo) {
  if ($Path -notmatch '^projects/(?<p>[^/?]+)/?(?<rest>[^?]*)\??(?<q>.*)$') { Write-Warning "githost: no verb for $Path"; return $null }
  $a = __Query $Matches.q; $a.repo = [uri]::UnescapeDataString($Matches.p); $v = $null
  switch -Regex ($Matches.rest) {
    '^merge_requests/(\d+)/?(\w*)$' { $a.n = $Matches[1]; $v = @{ '' = 'mr.get'; changes = 'mr.changes'; merge = 'mr.merge'; cancel_merge_when_pipeline_succeeds = 'mr.unauto' }[$Matches[2]] }
    '^merge_requests$' { $v = 'mr.list' }
    '^repository/merge_base$' { $r = @([regex]::Matches($Path, 'refs\[\]=([^&]+)') | ForEach-Object { [uri]::UnescapeDataString($_.Groups[1].Value) }); if ($r.Count -ge 2) { $a.a, $a.b = $r[0], $r[1]; $v = 'repo.base' } }
    '^repository/commits/(.+)$' { $a.ref = [uri]::UnescapeDataString($Matches[1]); $v = 'repo.commit' }
    '^repository/compare$' { $v = 'repo.compare' }
    '^pipelines$' { $v = 'ci.runs' }
    '^pipelines/(\d+)/jobs$' { $a.id = $Matches[1]; $v = 'ci.jobs' }
    '^jobs/(\d+)/trace$' { $a.id = $Matches[1]; $v = 'ci.log' }
  }
  if ($v -eq 'mr.merge') { if ($Fields.squash) { $a.method = if ($Fields.squash -eq 'true') { 'squash' } else { 'merge' } }; $a.sha = $Fields.sha; $a.auto = "$($Fields.merge_when_pipeline_succeeds)" -eq 'true' }
  if (-not $v) { Write-Warning "githost: no verb for $Path"; return $null }
  Invoke-HostVerb $v $a -NoMemo:$NoMemo
}
# from the host, not git: a squash merge's tip is never in the target
function Get-MergedMrs([string]$Dir, [string]$Branch, [string]$Target, [string]$State = 'merged', [string]$Iid) {   # -Iid: that MR, in that state
  $url = "$(git -C $Dir remote get-url origin 2>$null)".Trim()
  if ($url -notmatch '^(?:https?://(?:[^@/]+@)?(?<host>[^/]+)/|[^@]+@(?<host>[^:]+):)(?<path>.+?)(?:\.git)?/?$') { return @() }
  $hostName = $Matches.host; $path = $Matches.path -replace '/_git/', '/' -replace '^v3/', ''
  $type = if ($hostName -eq $KitConf.GitHost) { $script:HostType } else { Get-HostKind $hostName }
  if ($type -eq 'gitlab') { $env:GITLAB_HOST = $hostName }
  if ($Iid) { return @(Invoke-HostVerb 'mr.get' @{ repo = $path; type = $type; n = $Iid } | Where-Object { $_ -and $_.state -eq $State }) }
  $q = @{ repo = $path; type = $type; source_branch = $Branch; state = $State; per_page = 20 }; if ($Target) { $q.target_branch = $Target }
  @(Invoke-HostVerb 'mr.list' $q | Where-Object { $_ -and (-not $Target -or $_.target_branch -eq $Target) })
}
# track ignore: MRs the untracked-MR watch skips
function Add-KitMrIgnore([string[]]$Mrs, [string]$Reason) {
  if (-not ($Mrs.Count -and $Reason)) { Stop-KitVerb "usage: bossy.ps1 track ignore -Mrs '<repo>!<iid>' -Reason '<why>'" }
  $f = Get-KitPath mr-ignore -Create
  Invoke-KitLocked $f { $m = [ordered]@{}; $o = Read-KitState $f; if ($o.mrs) { foreach ($n in $o.mrs.Keys) { $m[$n] = $o.mrs[$n] } }
    foreach ($r in $Mrs) { $m[$r] = [ordered]@{ reason = $Reason; at = (Get-KitStamp) } }; Write-KitState $f ([ordered]@{ mrs = $m }) }
  $Mrs | ForEach-Object { "ignored $_ ($Reason): the untracked-MR watch skips it" }
}
# this machine's host login (verb whoami); '' = unknown
function Get-KitHostUser { [string]$(try { Invoke-HostVerb 'whoami' @{} -NoMemo } catch { '' }) }
# protected branch globs: protectedBranchesBase (mode replace: none) + protectedBranches; -Rx: one unanchored alternation, * = $Any
function Get-KitProtectedBranches([switch]$Rx, [string]$Any = '.+') {
  $base = if ((Get-KitSetting 'protectedBranchesMode' '') -eq 'replace') { @() } else { @(Get-KitSetting 'protectedBranchesBase' @('main', 'master', 'develop', 'release/*')) }
  $all = @(@($base) + @($KitConf.ProtectedBranches) | Where-Object { $_ } | ForEach-Object { "$_" } | Select-Object -Unique)
  if ($Rx) { @($all | ForEach-Object { [regex]::Escape($_) -replace '\\\*', $Any }) -join '|' } else { $all }
}
# deploy MR (no task): a protected or deploy/* source, or a repos[].deploys[].branch target other than the task target
function Test-KitDeployMr([string]$Repo, [string]$Source, [string]$Target) {
  $prx = Get-KitProtectedBranches -Rx
  if ($Source -match ('^(?:deploy/.+' + $(if ($prx) { "|$prx" }) + ')$')) { return $true }
  $r = @(Get-KitValue 'repos' @()) | Where-Object { $_.name -eq ($Repo -split '/')[-1] } | Select-Object -First 1
  [bool]($Target -and $r -and $Target -in @(@($r.deploys).branch | Where-Object { $_ -and $_ -notin @(Get-KitMainLines $r.name) }))
}
# owner 2026-12-03: the worktree (no secret-named file) as a commit on HEAD via a temp index -> origin wip/<branch>
function Push-KitWipSnapshot([string]$Dir, [string]$Why = 'checkpoint') {
  $g = { "$(git -C $Dir @args 2>$null)".Trim() }; $br = & $g branch --show-current
  if (-not $br -or $br -like 'wip/*' -or "origin/$br" -eq (& $g symbolic-ref -q --short refs/remotes/origin/HEAD)) { return 'wip: not a work branch' }
  $ti = "$(& $g rev-parse --path-format=absolute --git-path index).wip-$PID"; $tree = ''
  try { Copy-Item -LiteralPath ($ti -replace '\.wip-\d+$') $ti -ErrorAction Stop; $env:GIT_INDEX_FILE = $ti; $null = git -C $Dir add -A 2>$null
    $sec = @(git -C $Dir -c core.quotepath=off diff --cached --name-only --no-renames --diff-filter=A 2>$null | Where-Object { (Split-Path $_ -Leaf) -match '\.(pem|key|p12|pfx|jks|keystore)$|^\.env(\.|$)|^id_(rsa|ed25519|ecdsa)$|(?i)secret|credential|token' })
    if ($sec.Count) { $null = git -C $Dir rm -q --cached -- @sec 2>$null }; $tree = & $g write-tree
  } catch { } finally { Remove-Item Env:GIT_INDEX_FILE -ErrorAction SilentlyContinue; Remove-Item -LiteralPath $ti -Force -ErrorAction SilentlyContinue }
  $head = & $g rev-parse -q --verify HEAD; if (-not $tree -or -not $head) { return 'wip: no snapshot (git failed)' }
  $same = $tree -eq (& $g rev-parse "$head^{tree}"); if ($same -and (& $g rev-parse -q --verify "refs/remotes/origin/$br") -eq $head) { return "wip: nothing beyond origin/$br" }
  $at = & $g rev-parse -q --verify "refs/remotes/origin/wip/$br"
  if ($at -and $tree -eq (& $g rev-parse "$at^{tree}") -and $head -in $at, (& $g rev-parse "$at^")) { return "wip: origin/wip/$br already at $($at.Substring(0, 8))" }
  $sha = if ($same) { $head } else { & $g commit-tree $tree -p $head -m "wip($Why): $br" }
  $skip = if ((Get-HostKind (& $g remote get-url origin)) -eq 'gitlab') { '-o', 'ci.skip' } else { @() }
  $po = @(git -C $Dir push -q @skip origin "+${sha}:refs/heads/wip/$br" 2>&1)   # bounded: GIT_* env above
  if ($LASTEXITCODE) { "wip: push refused: $("$(@($po -match '^(fatal|error|remote: error|! \[)')[0] ?? $po[-1])".Trim())" } else { "wip: pushed origin/wip/$br $($sha.Substring(0, 8))" }
}
function Get-KitRepoSweep { $rf = Get-KitPath repo-sweep; if (Test-Path -LiteralPath $rf) { try { $o = Read-KitText $rf | ConvertFrom-Json; $o.at = (Get-KitStamp stored ([IO.File]::GetLastWriteTime($rf))); $o } catch { $null } } }   # last cleanup's counts per repo; at = the file time

# ---- kitlog: every log line (kit.example.json _paths.log)
$script:KitLogMap = $script:KitPathMap.log
function Protect-KitText([string]$s) { if ($s) { foreach ($m in $script:KitLogMap.mask) { $s = $s -replace $m[0], $m[1] } }; $s }
function Protect-KitValue($v, [int]$d = 0) {
  if ($null -eq $v -or $v -is [ValueType]) { return $v }
  if ($v -is [string]) { return Protect-KitText $v }
  $isD = $v -is [Collections.IDictionary]
  if (($isD -or $v -is [Management.Automation.PSCustomObject]) -and $d -lt 5) {
    $o = [ordered]@{}; foreach ($k in @(if ($isD) { $v.Keys } else { (Get-KitProps $v).Name })) { $x = $null; if ($isD) { $x = $v[$k] } else { $x = (Get-KitMember $v $k) }   # not $(...): it unrolls a one-item list
      $o["$k"] = if ("$k" -match $script:KitLogMap.secretKey) { '[redacted]' } else { Protect-KitValue $x ($d + 1) } }; return $o }
  if ($v -is [Collections.IEnumerable] -and $d -lt 5) { return , @($v | ForEach-Object { Protect-KitValue $_ ($d + 1) }) }
  Protect-KitText "$v"
}
function Get-KitLogFile([string]$Stream, [datetime]$Day = (Get-Date), [switch]$Create) {
  if ($Stream -notin $script:KitLogMap.streams) { throw "kitlog: unknown stream '$Stream' (kit.example.json _paths.log.streams)" }
  if ((Get-KitProps $script:KitPathMap.durable).Name -contains $Stream) { return Get-KitPath $Stream -Create:$Create }
  $p = Join-Path (Get-KitPath audit) "$($Day.ToString('yyyy-MM-dd'))/$Stream.jsonl"; if ($Create) { New-Item -ItemType Directory -Force (Split-Path $p) | Out-Null }; $p
}
# params, else the board entry (-Session, -Dir, -Worktree), else KIT_AGENT / KIT_RUN
function Get-KitWho([Collections.IDictionary]$Named = @{}) {
  $w = [ordered]@{ run = "$($Named.Run)"; agent = "$($Named.Agent)"; task = "$($Named.Task)" }
  $b = if ($Named.Session) { try { Read-KitText (Join-Path (Get-KitPath board) "$($Named.Session).json") | ConvertFrom-Json } catch {} }
  $dir = "$(@($Named.Dir, $Named.Worktree) | Where-Object { $_ } | Select-Object -First 1)"
  if (-not $b -and -not $w.agent -and $dir) { $d = try { [IO.Path]::GetFullPath($dir).TrimEnd('\', '/').ToLower() } catch { '' }
    $b = @(Get-ChildItem (Get-KitPath board) -Filter '*.json' -File -ErrorAction SilentlyContinue | Where-Object LastWriteTime -gt (Get-Date).AddDays(-1) | ForEach-Object { try { Get-Content $_.FullName -Raw | ConvertFrom-Json } catch {} } |
      Where-Object { $_.status -ne 'left' -and @($_.worktrees | Where-Object { $_ -and $d.StartsWith(([IO.Path]::GetFullPath("$_").TrimEnd('\', '/').ToLower())) }).Count })[0] }
  if ($b) { if (-not $w.agent) { $w.agent = "$($b.agent)" }; if (-not $w.run) { $w.run = "$($b.run)" } }
  if (-not $w.agent) { $w.agent = "$env:KIT_AGENT" }; if (-not $w.run) { $w.run = "$env:KIT_RUN" }
  $w
}
# one whole JSON line, shared append, retried; logging never breaks a verb
function Write-KitLog([Parameter(Mandatory)][string]$Stream, [string]$Event = '', $Fields = @{}, [Collections.IDictionary]$Who) {
  try {
    if (-not $Who) { $Who = if ($script:KitWho) { $script:KitWho } else { Get-KitWho } }
    $f = Protect-KitValue $Fields; $o = [ordered]@{ at = $(if ($f.at) { $f.at } else { (Get-KitStamp) }) }
    foreach ($k in 'run', 'agent', 'task') { if ($Who[$k]) { $o[$k] = $Who[$k] } }
    $o.script = "$script:KitScript"; $o.verb = "$script:KitVerb"; if ($Event) { $o.event = $Event }
    foreach ($k in $f.Keys) { $o[$k] = $f[$k] }
    $b = [Text.Encoding]::UTF8.GetBytes(($o | ConvertTo-Json -Compress -Depth 8) + "`n"); $file = Get-KitLogFile $Stream -Create
    for ($i = 0; $i -lt 40; $i++) { try { $fs = [IO.FileStream]::new($file, 'Append', 'Write', 'ReadWrite, Delete'); try { $fs.Write($b, 0, $b.Length) } finally { $fs.Dispose() }; break } catch [IO.IOException] { Start-Sleep -Milliseconds 25 } }
  } catch {}
}
# a bad line is skipped
function Read-KitLog([string[]]$Stream = $script:KitLogMap.streams, [datetime]$Since = (Get-Date).AddDays(-1)) {
  foreach ($s in $Stream) {
    $files = if ((Get-KitProps $script:KitPathMap.durable).Name -contains $s) { Get-KitPath $s } else { Get-ChildItem (Get-KitPath audit) -Directory -ErrorAction SilentlyContinue | Where-Object Name -ge $Since.ToString('yyyy-MM-dd') | Sort-Object Name | ForEach-Object { Join-Path $_.FullName "$s.jsonl" } }
    foreach ($f in @($files | Where-Object { Test-Path -LiteralPath $_ })) {
      foreach ($l in (Get-KitLogLines $f $Since)) { $o = try { $l | ConvertFrom-Json } catch { $null }; if ($o.at -and ([datetime]$o.at).ToUniversalTime() -ge $Since.ToUniversalTime()) { $o | Add-Member -Force NoteProperty stream $s; $o } }
    }
  }
}
# word sets and their overlap (Jaccard)
$script:KitTidyCommon = 'that this with from then when what they have were been into only also than after which there does fixed'.Split(' ')
function Get-KitWordSet([string]$Text) { $h = [Collections.Generic.HashSet[string]]::new(); foreach ($m in [regex]::Matches("$Text".ToLower(), '[a-z][a-z0-9_-]{3,}')) { if ($m.Value -notin $script:KitTidyCommon) { [void]$h.Add($m.Value) } }; , $h }
function Get-KitOverlap($A, $B) { if (-not $A.Count -or -not $B.Count) { return 0 }; $i = 0; foreach ($w in $A) { if ($B.Contains($w)) { $i++ } }; $i / ($A.Count + $B.Count - $i) }
function ConvertTo-KitArgs([object[]]$Tokens) {
  $hide = $false; $a = foreach ($t in $Tokens) { $s = Protect-KitText ("$t" -replace '\s+', ' '); $out = if ($hide) { '[redacted]' } elseif ($s.Length -gt 120) { $s.Substring(0, 117) + '...' } else { $s }; $hide = $s -match '^-' -and $s -match $script:KitLogMap.secretKey; $out }
  $j = Protect-KitText (@($a) -join ' '); if ($j.Length -gt 500) { $j.Substring(0, 497) + '...' } else { $j }
}

function Invoke-KitVerb([string]$Fn, [object[]]$Tokens) {
  $Tokens = @($Tokens)
  $src = $MyInvocation.PSCommandPath
  $help = { if ($src -and (Test-Path $src)) { (Get-Content $src -Raw) -replace '(?s)^\s*<#\s*(.*?)#>.*$', '$1' | Write-Output }; exit 0 }
  $fnc = Get-Command $Fn
  $meta = $fnc.Parameters
  $own = @($meta.Keys | Where-Object { $_ -notin [System.Management.Automation.PSCmdlet]::CommonParameters })
  $script:KitScript = if ($src) { Split-Path $src -Leaf } else { '' }; $sub = "$($Tokens[0])" -match '^[a-z][\w-]*$'; $script:KitVerb = (($Fn -replace '^Invoke-', '') + $(if ($sub) { " $($Tokens[0])" })).ToLower()
  # calls stream: start, then end with rc (0, 1 crash, 2 bad parameters, 'exit') and ms
  $script:KitLogOn = $Fn -notmatch '^Invoke-Guard|^Invoke-Shells$'; $sw = [Diagnostics.Stopwatch]::StartNew(); $script:KitRc = 'exit'   # guards: denials only; shells: none
  $end = { param([string]$EndWhy) if (-not $EndWhy) { $EndWhy = $script:KitWhy }; if ($script:KitLogOn) { $script:KitLogOn = $false; if ($script:KitClock) { Write-KitLog clock end ($script:KitClock + @{ rc = $script:KitRc }); $script:KitClock = $null }; Write-KitLog calls end (@{ pid = $PID; rc = $script:KitRc; ms = $sw.ElapsedMilliseconds } + $(if ($EndWhy) { @{ error = $EndWhy } } else { @{} })) } }   # rc 2 feeds tidy digest "Script errors"
  # bad parameters: exit 2 with the usage line, never a prompt
  $usage = { param([string]$why, [bool]$missing)
    # decide show: the set's read verb
    if ($why -match 'argument "(?<bad>[^"]+)" does not belong to the set "(?<set>[^"]+)"' -and $Matches.bad -in 'show', 'view', 'get', 'ls', 'read', 'info', 'status' -and ($rv = @(($Matches.set -split ',') | Where-Object { $_ -in 'list', 'show', 'view', 'status' })[0])) { $why += " Did you mean: $($rv)?" }
    $vs = @($meta.Values | Where-Object { $_.Attributes.Where({ $_ -is [Parameter] -and $_.Position -eq 0 }) } | ForEach-Object { $_.Attributes.Where({ $_ -is [ValidateSet] }).ValidValues } | Where-Object { $_ }); if ($vs.Count -and $missing) { $why += " Verbs: $($vs -join ', ')." }    $use = if ($src -and (Test-Path $src)) { [regex]::Match((Get-Content $src -Raw), "(?m)^\s+$([regex]::Escape(($Fn -replace '^Invoke-', '').ToLower()))\b[^\r\n]*").Value.Trim() }; if ($use) { $why += " Usage: $use" }
    $script:KitRc = 2; & $end $why; [Console]::Error.WriteLine($why); exit 2 }
  # a crash exits 1, never 0: a statement error alone lets `pwsh -File` exit 0
  $run = { param([object[]]$pa, [hashtable]$nm)
    $script:KitWho = Get-KitWho $nm; if ($script:KitLogOn) { Write-KitLog calls start @{ pid = $PID; args = (ConvertTo-KitArgs @($Tokens | Select-Object -Skip ([int]$sub))) }
      $script:KitClock = try { Get-KitClockPhase $script:KitScript $script:KitVerb $nm } catch { $null }; if ($script:KitClock) { Write-KitLog clock start $script:KitClock } }   # bossy adapters/task-clock.ps1
    try { try { & $Fn @pa @nm; $script:KitRc = 0 } catch {
    if ($_.Exception -is [Management.Automation.ParameterBindingException] -and $_.InvocationInfo.MyCommand.Name -eq $Fn) { & $usage "$($Fn -replace '^Invoke-', ''): $($_.Exception.Message)" ($_.Exception.ErrorId -eq 'MissingMandatoryParameter') }
    $script:KitRc = 1; Write-KitLog calls error @{ error = "$_ $($_.InvocationInfo.PositionMessage -replace '\s+', ' ')" }; & $end
    if ($KitVerbOnError) { & $KitVerbOnError $_ }; [Console]::Error.WriteLine("$($Fn -replace '^Invoke-', '') FAILED: $_$(if ($_.FullyQualifiedErrorId -ne "$($_.Exception.Message)") { ' ' + ($_.InvocationInfo.PositionMessage -replace '\s+', ' ') + " ($("$($_.ScriptStackTrace)" -replace '(?s)\r?\n.*'))" })"); exit 1 } } finally { & $end } }   # a bare throw: no position
  if (-not $own.Count) { if ($Tokens.Count -and "$($Tokens[0])" -in '--help', '-h', '-?', '-help') { & $help }; & $run $Tokens @{}; return }
  $named = @{}; $pos = [Collections.Generic.List[object]]::new(); $i = 0
  while ($i -lt $Tokens.Count) {
    $t = "$($Tokens[$i])"
    if ($t -eq '--') { $i++; while ($i -lt $Tokens.Count) { $pos.Add($Tokens[$i]); $i++ }; break }   # the rest: client args
    if ($t -in '--help', '-?' -or ($t -in '-h', '-help' -and -not @($own | Where-Object { $_ -ieq $t.TrimStart('-') }).Count)) { & $help }
    if ($t -match '^--\w') { [Console]::Error.WriteLine("$($Fn -replace '^Invoke-', ''): unknown option $t (parameters take one dash; --help prints the usage)"); exit 2 }
    if ($t -match '^-([A-Za-z][\w-]*)(?::(.*))?$') {
      $n = $Matches[1]; $inline = $Matches[2]
      $p = @($own | Where-Object { $_ -ieq $n }); if (-not $p.Count) { $p = @($own | Where-Object { @($meta[$_].Aliases) -contains $n }) }; if (-not $p.Count) { $p = @($own | Where-Object { $_ -like "$n*" }) }
      if ($p.Count -ne 1) { [Console]::Error.WriteLine("$($Fn -replace '^Invoke-', ''): unknown or ambiguous parameter -$n"); exit 2 }
      $pm = $meta[$p[0]]; $i++
      if ($inline -eq '') { $inline = $null; if ($pm.SwitchParameter -and $i -lt $Tokens.Count -and ($Tokens[$i] -is [bool] -or "$($Tokens[$i])" -match '^(true|false)$')) { $inline = "$($Tokens[$i])"; $i++ } }
      if ($pm.SwitchParameter) { $named[$p[0]] = if ($null -ne $inline) { $inline -notmatch '^(\$?false|0)$' } else { $true }; continue }
      $vals = [Collections.Generic.List[object]]::new(); if ($null -ne $inline) { $vals.Add($inline) }
      # -Run '-hm-1121' (digit or inner dash, no such param) is a value; a typo (-Agnet) fails
      if ($null -eq $inline -and $i -lt $Tokens.Count -and "$($Tokens[$i])" -match '^-([A-Za-z][\w-]*[\d-][\w-]*)$' -and -not @($own | Where-Object { $_ -like "$($Matches[1])*" -or @($meta[$_].Aliases) -contains $Matches[1] }).Count) { $vals.Add($Tokens[$i]); $i++ }
      while ($i -lt $Tokens.Count -and "$($Tokens[$i])" -ne '--' -and "$($Tokens[$i])" -notmatch '^-[A-Za-z][\w-]*(:.*)?$') { $vals.Add($Tokens[$i]); $i++ }
      $named[$p[0]] = if ($pm.ParameterType.IsArray) { @($vals) } elseif ($vals.Count -gt 1) { @($vals) -join ' ' } elseif ($vals.Count) { $vals[0] } else { '' }
    } else { $pos.Add($Tokens[$i]); $i++ }
  }
  $miss = @($own | Where-Object { $pa = @($meta[$_].Attributes | Where-Object { $_ -is [Parameter] -and $_.Mandatory -and $_.ParameterSetName -eq '__AllParameterSets' -and -not $_.ValueFromPipeline -and -not $_.ValueFromRemainingArguments }); $pa.Count -and -not $named.ContainsKey($_) -and -not ($pa[0].Position -ge 0 -and $pa[0].Position -lt $pos.Count) })
  if ($miss.Count) { & $usage "$($Fn -replace '^Invoke-', ''): missing -$($miss -join ', -')." $true }   # a host prompt would hang the tool call
  & $run $pos.ToArray() $named
}
# a verb's own refusal: the message to stderr and the calls log (tidy digest "Script errors"), then exit
function Stop-KitVerb([string]$Msg, [int]$Code = 2) { $script:KitRc = $Code; $script:KitWhy = $Msg; [Console]::Error.WriteLine($Msg); exit $Code }
# ---- params: tunable parameters (skills/bossy/params.registry.json)
$script:KitParamReg = try { (Get-Content -LiteralPath (Join-Path (Split-Path $PSScriptRoot) 'bossy/params.registry.json') -Raw -ErrorAction Stop | ConvertFrom-Json).params } catch { $null }
function Get-KitNow { if ($env:KIT_NOW) { [datetime]$env:KIT_NOW } else { Get-Date } }   # KIT_NOW: the tests' fake clock
# entry: '<how> q=.95 k=1.5 up=.25 down=.1 min=5 safe=up gate=accuracy class=timeout sample=10 default=60 unit=s floor=1 ceil=9' or
# an object; how config = fixed default, never learned
function Get-KitParamSpec([string]$Key) {
  $r = if ($script:KitParamReg) { (Get-KitMember $script:KitParamReg $Key) }; if (-not $r) { return $null }
  $o = @{ how = 'quantile'; q = 0.95; k = 1.5; up = 0.25; down = 0.1; min = 5; safe = 'up'; gate = ''; class = ''; sample = 1; spec = "$r" }
  if ($r -is [string]) { $w = @($r -split '\s+'); $o.how = $w[0]; foreach ($x in $w | Select-Object -Skip 1) { $kv = $x -split '=', 2; $o[$kv[0]] = if ($kv[1] -match '^[\d.]+$') { [double]$kv[1] } else { $kv[1] } } }
  else { foreach ($p in (Get-KitProps $r)) { $o[$p.Name] = $p.Value }; if ($r.kind -and $r.kind -ne 'learn') { $o.how = 'config' }; $o.spec = $r | ConvertTo-Json -Compress }
  $o.down = [math]::Min(0.1, $o.down)   # a risky step (toward failures): at most 10%
  if (-not $o.win) { $o.win = switch ("$($o.tier)") { 'structural' { 60 } 'timing' { 14 } 'counter' { 7 } default { 90 } } }; $o   # the observation window (days)
}
# learned range: floor..ceil, else default/4..x4; an owner cap= is a hard maximum
function Get-KitParamClamp($Spec, [double]$D) { $hi = if ($Spec.ceil) { [double]$Spec.ceil } elseif ("$($Spec.unit)" -eq '%') { [math]::Min(100, 4 * $D) } elseif ($D -le 1 -and ("$($Spec.unit)" -in 'ratio', 'share' -or "$($Spec.src)" -eq 'share')) { 1 } else { 4 * $D }; if ($Spec.cap) { $hi = [math]::Min($hi, [double]$Spec.cap) }; @($(if ($Spec.floor) { [double]$Spec.floor } else { $D / 4 }), $hi) }
function Get-KitParamKeys([switch]$Learned) { @(if ($script:KitParamReg) { (Get-KitProps $script:KitParamReg).Name | Where-Object { -not $Learned -or (Get-KitParamSpec $_).how -ne 'config' } }) }
function Read-KitParams([switch]$Strict) {   # -Strict (writers): a broken file throws, never overwritten
  $f = Get-KitPath param-state; if ($Strict -and -not (Test-Path -LiteralPath $f)) { return @{} }
  try { $s = Read-KitText $f | ConvertFrom-Json -AsHashtable; if ($s) { $s } else { @{} } } catch { if ($Strict) { throw "param state $f unreadable: $_" }; @{} }
}
# KIT_PARAM_<KEY> > kit.local.json <key>[.<context>] > param pin > learned (params.learning on) > default
function Resolve-KitParam([string]$Key, $Default, [string]$Context, $St) {
  $ev = [Environment]::GetEnvironmentVariable('KIT_PARAM_' + ($Key -replace '\W', '_').ToUpper()); if ($ev) { return @([double]$ev, 'env') }
  foreach ($p in @($Key) + @(if ($Context) { "$Key.$Context" })) { $c = Get-KitSetting $p $null; if ($null -ne $c -and ($c -is [ValueType] -or $c -is [string])) { return @($c, 'pin (kit.local.json)') } }
  $pn = (Get-KitMember $St.pins "$Key|$Context"); if ($null -eq $pn) { $pn = (Get-KitMember $St.pins "$Key|") }; if ($null -ne $pn) { return @($pn.value, 'pin') }   # a pin without context: every context
  $e = (Get-KitMember (Get-KitMember $St.byKey $Key) $(if ($Context) { $Context } else { '_' }))
  if ($null -ne $e.value -and "$(Get-KitSetting 'params.learning' 'on')" -eq 'on') { return @([double]$e.value, 'learned') }
  @($Default, $(if ($null -ne $e.rec) { 'default (learned in shadow)' } else { 'default' }))
}
$script:KitParamMemo = @{}
function Get-KitParamState { Get-KitMemo $script:KitParamMemo state 60 { Read-KitParamHot } }
# the effective values only (pins, learned values, wakeAt, priority; ~1 KB): <cache>/params-hot.json, rebuilt when param-state (~1.6 MB, ~400 ms
# to parse) changed since; src = the state's write time + size it was built from (kit-config.mjs, browser.mjs, kitbag.py read it too)
function Read-KitParamHot {
  $f = Get-KitPath param-state; $src = try { $fi = Get-Item -LiteralPath $f -ErrorAction Stop; "$($fi.LastWriteTimeUtc.Ticks)|$($fi.Length)" } catch { return @{} }
  $h = Join-Path (Get-KitPath cache) params-hot.json; try { $o = Read-KitText $h | ConvertFrom-Json -AsHashtable; if ($o -and $o.src -eq $src) { return $o } } catch {}
  $s = Read-KitParams; $hot = @{ src = $src; pins = $s.pins; wakeAt = $s.wakeAt; priority = $s.priority; priorityRuns = $s.priorityRuns; byKey = @{} }
  foreach ($k in @(if ($s.byKey -is [Collections.IDictionary]) { $s.byKey.Keys })) { foreach ($c in @(if ($s.byKey[$k] -is [Collections.IDictionary]) { $s.byKey[$k].Keys })) {
    $e = $s.byKey[$k][$c]; if ($e -is [Collections.IDictionary] -and $null -ne $e.value) { if (-not $hot.byKey[$k]) { $hot.byKey[$k] = @{} }; $hot.byKey[$k][$c] = @{ value = $e.value } } } }
  try { Write-KitAtomic (Join-Path (Get-KitPath cache -Create) params-hot.json) ($hot | ConvertTo-Json -Depth 6 -Compress) } catch {}
  $hot
}
# never throws: the default on any error; state cached 60 s
function Get-KitParam([Parameter(Mandatory)][string]$Key, $Default, [string]$Context = '') {
  if ($null -eq $Default) { $Default = (Get-KitParamSpec $Key).default }
  try { (Resolve-KitParam $Key $Default $Context (Get-KitParamState))[0] } catch { $Default }
}
# last sweep's load (under 1 h old); lb busy (cpu 80%+ or manyAgents) | calm
function Get-KitLoadTags { Get-KitMemo $script:KitParamMemo load 60 { $l = try { (Read-KitText (Get-KitPath supervise-state) | ConvertFrom-Json).load } catch { $null }
    if (-not $l.at -or ((Get-Date) - [datetime]$l.at).TotalHours -ge 1) { return @{ lb = '' } }
    @{ availGB = $l.availGB; cpu = $l.cpu; agents = $l.agents; lb = $(if ([double]$l.cpu -ge 80 -or [double]$l.agents -ge [double](Get-KitParam 'supervise.manyAgents')) { 'busy' } else { 'calm' }) } } }
# $Default = the call site's fixed default (clamps); Result ok | fail | timeout (censored) | oom | short; never throws (the measured call goes on)
function Add-KitParamObs([string]$Key, [double]$Value, [string]$Context = '', [string]$Result = 'ok', [double]$Default = 0) { try {
  $sp = Get-KitParamSpec $Key; if (-not $sp -or $sp.how -eq 'config' -or "$(Get-KitSetting 'params.learning' 'on')" -eq 'off') { return }; if ($Default -le 0 -and $sp.default) { $Default = [double]$sp.default }
  $w = if ($Result -eq 'ok' -and $sp.sample -gt 1) { if ([long]((Get-KitNow).Ticks / 10000) % [int]$sp.sample) { return }; [int]$sp.sample } else { 1 }   # 1 in N ok lines, weight N; failures always
  if (-not $script:KitBoot) { $script:KitBoot = (Get-KitBootTime).ToString('yyyy-MM-ddTHH:mmzzz') }   # a reboot changes it
  $now = Get-KitNow; $ld = Get-KitLoadTags; $o = [ordered]@{ at = (Get-KitStamp stored $now); key = $Key; ctx = $Context; v = [math]::Round($Value, 3); r = $Result; d = $Default; w = $w; boot = $script:KitBoot; host = [Environment]::MachineName; lb = $ld.lb }
  if ($null -ne $ld.availGB) { $o.load = [ordered]@{ availGB = $ld.availGB; cpu = $ld.cpu; agents = $ld.agents } }
  $wk = (Get-KitParamState).wakeAt; if ($wk -and ($now - [datetime]$wk).TotalMinutes -lt 60) { $o.wake = [int]($now - [datetime]$wk).TotalMinutes }
  Write-KitLog params obs $o } catch { }
}
# src=elapsed: a guarded call's duration (a stopwatch) in the param's unit; at 90% of the value: a timeout (censored);
# -Failed under that: a fast failure says nothing about the timeout, not logged
function Add-KitParamElapsed([string]$Key, [Diagnostics.Stopwatch]$Sw, [switch]$Failed, [string]$Context = '') {
  try {   # a measurement never breaks the call it measures
    $u = @{ ms = 1000; s = 1; min = 1 / 60; h = 1 / 3600 }[[string](Get-KitParamSpec $Key).unit]; if (-not $u) { return }
    $v = $Sw.Elapsed.TotalSeconds * $u; $to = $v -ge 0.9 * [double](Get-KitParam $Key $null $Context); if ($Failed -and -not $to) { return }
    Add-KitParamObs $Key $v $Context $(if ($to) { 'timeout' } else { 'ok' })
  } catch { }
}
# an outside trigger for the next learn pass: wake, reboot, deploy (key * = every key)
function Add-KitParamTrigger([string]$Why, [string]$Key = '*', [string]$Context = '') { Write-KitLog params trig ([ordered]@{ at = (Get-KitStamp stored (Get-KitNow)); key = $Key; ctx = $Context; why = $Why }) }
# SessionStart: a reboot (boot time moved) or a wake (Windows power event) since the last look
function Test-KitWake {
  $boot = Get-KitBootTime
  $wake = if ($KitIsWindows) { try { (Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Power-Troubleshooter'; Id = 1 } -MaxEvents 1 -ErrorAction Stop).TimeCreated } catch { $null } }
  $f = Get-KitPath param-state -Create; $res = @{}   # the locked body runs in a child scope
  Invoke-KitLocked $f { $s = Read-KitParams -Strict
    $res.why = if ($s.boot -and [math]::Abs(($boot - [datetime]$s.boot).TotalMinutes) -gt 2) { 'reboot' } elseif ($wake -and $s.wake -and $wake -gt ([datetime]$s.wake).AddSeconds(1)) { 'wake' }
    if ($res.why) { $s.wakeAt = Get-KitStamp stored $(if ($res.why -eq 'wake') { $wake } else { $boot }) }
    $s.boot = (Get-KitStamp stored $boot); if ($wake) { $s.wake = (Get-KitStamp stored $wake) }; Write-KitAtomic $f ($s | ConvertTo-Json -Depth 8 -Compress) }
  if ($res.why) { Add-KitParamTrigger $res.why }; $res.why
}
function Get-KitQuantile([double[]]$V, [double]$Q, [double[]]$W) {
  if (-not $V.Count) { return $null }; if (-not $W) { $W = @(foreach ($x in $V) { 1.0 }) }
  $ix = @(0..($V.Count - 1) | Sort-Object { $V[$_] }); $tot = ($W | Measure-Object -Sum).Sum; $acc = 0.0
  foreach ($i in $ix) { $acc += $W[$i]; if ($acc -ge $Q * $tot - 1e-9) { return $V[$i] } }; $V[$ix[-1]]
}
# DDSketch (2% relative accuracy) of an hour's ok observations; raw kept 14 d, hourly buckets 90 d
$script:KitSketchG = 1.02 / 0.98
function Add-KitSketch($H, [double]$V, [double]$W = 1) { $i = if ($V -gt 0) { [string][int][math]::Ceiling([math]::Log($V) / [math]::Log($script:KitSketchG)) } else { 'z' }; $H[$i] = [double]$H[$i] + $W }
function Get-KitSketchValue([string]$I) { if ($I -eq 'z') { 0.0 } else { 2 * [math]::Pow($script:KitSketchG, [int]$I) / ($script:KitSketchG + 1) } }
function Update-KitParamWindow($E, [datetime]$Now, $New) {   # $New: an observation; raw past 14 d or past 50 -> its hour's sketch
  if ($E.hr -isnot [Collections.IDictionary]) { $E.hr = @{} }
  $roll = { param($x) if ($x[2] -eq 'ok') { $hk = ([datetime]$x[0]).ToString('yyyy-MM-ddTHH:00'); if ($E.hr[$hk] -isnot [Collections.IDictionary]) { $E.hr[$hk] = @{} }; Add-KitSketch $E.hr[$hk] ([double]$x[1]) $(if ($x.Count -gt 3 -and [double]$x[3] -gt 0) { [double]$x[3] } else { 1 }) } }
  $all = [Collections.Generic.List[object]]::new(); foreach ($x in @($E.obs)) { $all.Add($x) }; if ($New) { $all.Add($New) }   # a List: @() would flatten a lone [at, v, r, w]
  $wl = [Collections.Generic.List[object]]::new(); foreach ($x in $all) { if (($Now - [datetime]$x[0]).TotalDays -le 14) { $wl.Add($x) } else { & $roll $x } }
  while ($wl.Count -gt 50) { & $roll $wl[0]; $wl.RemoveAt(0) }; $E.obs = $wl.ToArray()
  foreach ($hk in @($E.hr.Keys)) { if (($Now - [datetime]$hk).TotalDays -gt 90) { $E.hr.Remove($hk) } }
}
function Get-KitParamHistory($E) { @(foreach ($hk in @($E.hr.Keys | Sort-Object)) { foreach ($i in @($E.hr[$hk].Keys)) { , @($hk, (Get-KitSketchValue $i), 'ok', [double]$E.hr[$hk][$i]) } }) }   # sketch buckets as weighted observations
# quantile (under 5/(1-q) samples p90 x 2k; > 10% timeouts step up unless hangs) | peak (half-life 7 d) | ewma | aimd;
# spikes > median + 5 MAD dropped; two-sided CUSUM on logs (k 0.5, h 4.5 sigma) restarts the window on drift
function Get-KitParamRec($Spec, [object[]]$Obs, [double]$Cur, [datetime]$Now, $Since) {   # Since: last change (its timeouts already stepped)
  if ($Spec.how -eq 'config') { return $null }
  $all = @($Obs); $ok = @($all | Where-Object { $_[2] -in 'ok', 'short' }); $new = @($all | Where-Object { -not $Since -or [datetime]$_[0] -gt [datetime]$Since })
  if ($Spec.how -eq 'aimd') {
    if ($new.Count -lt $Spec.min -or @($new | Where-Object { $_[2] -ne 'ok' }).Count) { return $null }
    return @{ v = $Cur * 1.1; n = $all.Count; conf = 1; why = 'quiet: +10% (AIMD)' }
  }
  $okv = [double[]]@($ok | Where-Object { $_[2] -eq 'ok' } | ForEach-Object { [double]$_[1] }); $hang = $okv.Count -ge 5 -and (Get-KitQuantile $okv 0.99) -lt 0.1 * $Cur
  if ($Spec.how -eq 'quantile' -and $new.Count -ge $Spec.min -and @($new | Where-Object { $_[2] -eq 'timeout' }).Count -gt 0.1 * $new.Count) {
    if ($hang) { return @{ v = $Cur; n = $all.Count; conf = 1; why = 'timeouts are hangs (ok p99 < 0.1 x the value): retry, never raise' } }
    return @{ v = $Cur * (1 + $Spec.up); n = $all.Count; conf = 1; why = 'over 10% timed out: step up' }
  }
  $v = [double[]]@($ok | ForEach-Object { [double]$_[1] }); $wt = [double[]]@($ok | ForEach-Object { if ($_.Count -gt 3 -and [double]$_[3] -gt 0) { [double]$_[3] } else { 1.0 } })
  if ($v.Count -lt $Spec.min) { return $null }
  $med = Get-KitQuantile $v 0.5; $mad = Get-KitQuantile ([double[]]@($v | ForEach-Object { [math]::Abs($_ - $med) })) 0.5; $why = ''; $drift = $false
  if ($mad -gt 0) {
    $keep = @(0..($v.Count - 1) | Where-Object { $v[$_] -le $med + 5 * $mad }); if ($keep.Count -lt $v.Count) { $why = "$($v.Count - $keep.Count) spike(s) dropped; " }
    $ok = @($keep | ForEach-Object { , $ok[$_] }); $wt = [double[]]@($keep | ForEach-Object { $wt[$_] }); $v = [double[]]@($keep | ForEach-Object { $v[$_] })
  }
  $lg = [double[]]@($v | ForEach-Object { [math]::Log([math]::Max(1e-6, $_)) }); $lm = Get-KitQuantile $lg 0.5; $ls = 1.4826 * (Get-KitQuantile ([double[]]@($lg | ForEach-Object { [math]::Abs($_ - $lm) })) 0.5)
  if ($ls -gt 0 -and $v.Count -ge 10) {
    $hi = 0.0; $lo = 0.0; $cut = -1
    for ($i = 0; $i -lt $lg.Count; $i++) { $z = ($lg[$i] - $lm) / $ls; $hi = [math]::Max(0.0, $hi + $z - 0.5); $lo = [math]::Max(0.0, $lo - $z - 0.5); if ($hi -gt 4.5 -or $lo -gt 4.5) { $cut = $i; $hi = 0.0; $lo = 0.0 } }
    if ($cut -ge 0) { $from = [math]::Min($cut, $v.Count - $Spec.min); $ok = @($ok | Select-Object -Skip $from); $wt = [double[]]@($wt | Select-Object -Skip $from); $v = [double[]]@($v | Select-Object -Skip $from); $why += 'drift (CUSUM): window restarted; '; $drift = $true }
  }
  $x = switch ($Spec.how) {
    'peak' {
      $w = [double[]]@(for ($i = 0; $i -lt $ok.Count; $i++) { $wt[$i] * [math]::Pow(0.5, [math]::Max(0.0, ($Now - [datetime]$ok[$i][0]).TotalDays) / 7) })
      $p = (Get-KitQuantile $v 0.95 $w) * $Spec.k; $oom = @($all | Where-Object { $_[2] -eq 'oom' } | ForEach-Object { [double]$_[1] })
      if ($oom.Count) { $p = [math]::Max($p, 1.2 * ($oom | Measure-Object -Maximum).Maximum); $why += 'OOM bump; ' }; $p; $why += "peak q95 x$($Spec.k)" }
    'ewma' { $m = $v[0]; $var = 0.0; foreach ($y in $v) { $dl = $y - $m; $m += 0.3 * $dl; $var = 0.7 * ($var + 0.3 * $dl * $dl) }; $m + $Spec.k * [math]::Sqrt($var); $why += "ewma + $($Spec.k) sigma" }
    default {
      $nw = ($wt | Measure-Object -Sum).Sum
      if ($Spec.q -gt 0.9 -and $nw -lt 5 / (1 - $Spec.q)) { (Get-KitQuantile $v 0.9 $wt) * 2 * $Spec.k; $why += "p90 x$(2 * $Spec.k) (n $nw < $([int](5 / (1 - $Spec.q))) for p$([int](100 * $Spec.q)))" }
      else { (Get-KitQuantile $v $Spec.q $wt) * $Spec.k; $why += "p$([int](100 * $Spec.q)) x$($Spec.k)" } }
  }
  $mean = ($v | Measure-Object -Average).Average; $sd = [math]::Sqrt((($v | ForEach-Object { ($_ - $mean) * ($_ - $mean) }) | Measure-Object -Sum).Sum / $v.Count)
  $conf = $v.Count / ($v.Count + 5) * $(if ($Spec.how -eq 'quantile' -or -not $mean) { 1 } else { 1 - [math]::Min(1.0, $sd / $mean) })
  @{ v = $x; n = $v.Count; conf = [math]::Round($conf, 2); p50 = (Get-KitQuantile $v 0.5); p90 = (Get-KitQuantile $v 0.9); max = ($v | Measure-Object -Maximum).Maximum; why = $why; drift = $drift; hang = $hang }
}
# append-only params-changes.jsonl: learned, pinned, approved, reset; host + load bucket
function Write-KitParamChange([string]$Key, [string]$Ctx, $From, $To, [string]$Why, $Data) { $o = [ordered]@{ at = (Get-KitStamp stored (Get-KitNow)); key = $Key; ctx = $Ctx; from = $From; to = $To; why = $Why; host = [Environment]::MachineName; lb = (Get-KitLoadTags).lb }; if ($Data) { $o.data = $Data }; Write-KitLog params-changes change $o }
# heartbeat "Settings": changes since a time
function Get-KitParamChanges([datetime]$Since) { @(Read-KitLog params-changes $Since | ForEach-Object { "SETTINGS: $($_.key) [$($_.ctx)] $(if ($null -ne $_.from) { $_.from } else { 'default' }) -> $(if ($null -ne $_.to) { $_.to } else { 'default' }) ($($_.why))" }) }
# the one writer (supervise -AutoFix, tidy prep): one change a day per key (kit.example.json params._readme)
$script:KitUrgent = 'fail', 'newCtx', 'newRule', 'load', 'wake', 'reboot', 'deploy'
function Invoke-ParamLearn([switch]$Due, [datetime]$Deadline = [datetime]::MaxValue, [int]$MaxRows = 1500) {
  $mode = "$(Get-KitSetting 'params.learning' 'on')"; if ($mode -eq 'off') { return }
  $now = Get-KitNow; $file = Get-KitPath param-state -Create; $flags = [Collections.Generic.List[object]]::new()
  $shadow = [double](Get-KitSetting 'params.shadowDays' 14)
  $flag = { param($l, $w, $a) $flags.Add([pscustomobject]@{ level = $l; what = $w; action = $a }) }
  $enq = { param($k, $c, $why) $qk = "$k|$c"; if ($st.queue[$qk] -isnot [Collections.IDictionary]) { $st.queue[$qk] = @{ at = (Get-KitStamp stored $now); why = @() } }; if ($why -notin @($st.queue[$qk].why)) { $st.queue[$qk].why = @(@($st.queue[$qk].why) + $why) } }
  # registry entry changed: relearn from the default
  # tier / src / cap / win labels do not change how it learns: kept
  $respec = { param($e, $sp, $key, $ctx) if (("$($e.spec)" -replace '\s(tier|src|cap|win)=\S+') -ne ($sp.spec -replace '\s(tier|src|cap|win)=\S+')) { if ($e.spec) { foreach ($n in 'rec', 'value', 'hold', 'changed', 'clamp', 'dir', 'why', 'ask') { $e.Remove($n) }; $e.obs = @(); $e.hr = @{}; $e.fresh = 0; & $enq $key $ctx 'newRule'
        $st.history = @(@($st.history | Where-Object { $_ }) + @{ at = (Get-KitStamp stored $now); key = $key; ctx = $ctx; from = $null; to = $null; why = 'rule changed: relearn from the default' } | Select-Object -Last 200) }; $e.spec = $sp.spec } }
  Invoke-KitLocked $file {
    $st = Read-KitParams -Strict; foreach ($n in 'byKey', 'pins', 'approved', 'queue') { if ($st[$n] -isnot [Collections.IDictionary]) { $st[$n] = @{} } }
    if ($Due -and $st.lastPass -and ($now - [datetime]$st.lastPass).TotalMinutes -lt 15) { return }
    $since = if ($st.cursor) { [datetime]$st.cursor } else { $now.AddDays(-30) }
    # a pass: -MaxRows rows, none over 24 h old; the first 150 count (a lagging cursor broke the 3 s deadline)
    if ($st.cursor) { $floor = $now.AddHours(-24); if ($since -lt $floor) { $since = $floor } }
    $su = $since.ToUniversalTime()   # a row's time is UTC, the cursor local: compare as UTC
    $nRow = 0
    foreach ($o in @(Read-KitLog params $since | Where-Object { $_.event -in 'obs', 'trig' -and ([datetime]$_.at).ToUniversalTime() -gt $su } | Select-Object -First $MaxRows | Sort-Object { [datetime]$_.at })) {
      if ($nRow++ -ge 150 -and (Get-Date) -gt $Deadline) { break }
      $st.cursor = (Get-KitStamp stored ([datetime]$o.at))
      if ($o.event -eq 'trig') { foreach ($k in @($st.byKey.Keys | Where-Object { $o.key -in '*', $_ })) { foreach ($c in @($st.byKey[$k].Keys | Where-Object { -not $o.ctx -or $_ -eq $o.ctx })) { & $enq $k $c "$($o.why)" } }; continue }
      $sp = Get-KitParamSpec $o.key; if (-not $sp -or $sp.how -eq 'config') { continue }
      $ctx = if ($o.ctx) { "$($o.ctx)" } else { '_' }; if (-not $st.byKey[$o.key]) { $st.byKey[$o.key] = @{} }
      $e = $st.byKey[$o.key][$ctx]; if (-not $e) { $e = $st.byKey[$o.key][$ctx] = @{ since = $st.cursor; obs = @() }; & $enq $o.key $ctx 'newCtx' }
      & $respec $e $sp $o.key $ctx
      if ([double]$o.d) { $e.d = [double]$o.d }
      if ($sp.gate -eq 'accuracy' -and $o.r -eq 'ok' -and [double]$o.v) { $est = if ($null -ne $e.rec) { [double]$e.rec } else { [double]$e.d }; $e.errs = @(@($e.errs) + [math]::Round([math]::Abs($est - [double]$o.v) / [double]$o.v, 3) | Where-Object { $null -ne $_ } | Select-Object -Last 10) }
      Update-KitParamWindow $e $now @($st.cursor, [double]$o.v, "$($o.r)", [double]$(if ($o.w) { $o.w } else { 1 }), "$($o.lb)")
      $e.fresh = [int]$e.fresh + 1; if (-not ($e.fresh % 5)) { & $enq $o.key $ctx 'n:5' }
      $hr = ([datetime]$o.at).ToString('yyyy-MM-ddTHH'); if ($e.lastHour -and $e.lastHour -ne $hr) { & $enq $o.key $ctx 'hourly' }; $e.lastHour = $hr
      if ($o.lb -and $e.lb -and $o.lb -ne $e.lb) { & $enq $o.key $ctx 'load' }; if ($o.lb) { $e.lb = "$($o.lb)" }
      # timeout / oom / short: one safe step; timeout keys move 10%
      if ($o.r -in 'timeout', 'oom', 'short' -and [double]$e.d -gt 0) { & $enq $o.key $ctx 'fail'; $e.lastFail = $st.cursor }
      if ($o.r -eq 'timeout' -and $sp.class -eq 'timeout') {
        $okv = [double[]]@($e.obs | Where-Object { $_[2] -eq 'ok' } | ForEach-Object { [double]$_[1] })
        if ($okv.Count -ge 5 -and (Get-KitQuantile $okv 0.99) -lt 0.1 * [double]$o.v) { $e.hangs = [int]$e.hangs + 1 }
      }
      elseif ($o.r -in 'timeout', 'oom', 'short' -and [double]$e.d -gt 0) {
        $cur = if ($null -ne $e.value) { [double]$e.value } else { [double]$e.d }; $dn = $sp.safe -eq 'down'; $f = if ($sp.how -eq 'aimd') { 2 } else { 1.5 }
        $need = switch ($o.r) { 'oom' { 1.2 * [double]$o.v } 'short' { if ($sp.how -ne 'aimd') { $sp.k * [double]$o.v } } default { $null } }
        $t = if ($dn) { [math]::Min($cur / $f, $(if ($null -ne $need) { $need } else { $cur })) } else { [math]::Max($cur * $f, [double]$need) }
        $cl = Get-KitParamClamp $sp ([double]$e.d); $t = [math]::Round([math]::Min($cl[1], [math]::Max($cl[0], $t)), 2)
        $e.hold = (Get-KitStamp stored ([datetime]$st.cursor).AddDays(7)); $e.live = $true; $e.fresh = 0
        if ($t -ne $cur) { $e.rec = $t; $e.changed = $st.cursor; $e.dir = $(if ($dn) { 'down' } else { 'up' }); $e.why = "failure: $($o.r) at $($o.v)" }
      }
    }
    $evDl = if ($Deadline -lt [datetime]::MaxValue) { [datetime]::new([math]::Max($Deadline.Ticks, (Get-Date).Ticks)).AddSeconds(3) } else { [datetime]::MaxValue }
    # oldest first
    foreach ($kc in @(@(foreach ($k0 in @($st.byKey.Keys)) { foreach ($c0 in @($st.byKey[$k0].Keys)) { , @($k0, $c0, $st.byKey[$k0][$c0].evalAt) } }) | Sort-Object { if ($_[2]) { [datetime]$_[2] } })) {
      if ((Get-Date) -gt $evDl) { break }
      $key = $kc[0]; $sp = Get-KitParamSpec $key; if (-not $sp -or $sp.how -eq 'config') { continue }
      foreach ($ctx in @($kc[1])) {
        $e = $st.byKey[$key][$ctx]; & $respec $e $sp $key $ctx; $d = [double]$e.d; $q = $st.queue["$key|$ctx"]
        if ($d -le 0 -or ($e.frozen -and [datetime]$e.frozen -gt $now)) { $st.queue.Remove("$key|$ctx"); continue }
        $c = if ($e.cad -is [Collections.IDictionary]) { $e.cad } else { @{ min = 60; stable = 0 } }
        $mn = if (@($q.why | Where-Object { $_ -in $script:KitUrgent }).Count) { 15 } else { [double]$c.min }   # an urgent trigger waits 15 min at most
        if (-not (($q -and (-not $e.evalAt -or ($now - [datetime]$e.evalAt).TotalMinutes -ge $mn)) -or -not $c.due -or $now -ge [datetime]$c.due)) { continue }   # debounced to its cadence
        $whys = @(if ($q) { $q.why } else { 'cadence' }); $st.queue.Remove("$key|$ctx"); $e.evalAt = (Get-KitStamp stored $now); Update-KitParamWindow $e $now $null
        $lo, $hi = Get-KitParamClamp $sp $d
        # its own window: observations older than win days do not count
        $allo = @(@(Get-KitParamHistory $e) + @($e.obs) | Where-Object { $_ }); $win = @($allo | Where-Object { ($now - [datetime]$_[0]).TotalDays -le $sp.win })
        $span = if ($allo.Count) { [math]::Round(($now - @($allo | ForEach-Object { [datetime]$_[0] } | Sort-Object)[0]).TotalDays, 1) } else { 0 }   # data coverage, not the window
        # rollback: 2x the failure rate after a change (2+ failures) -> old value, frozen 7 d
        $fails = { param($xs) @($xs | Where-Object { $_[2] -in 'timeout', 'oom', 'short' }).Count }
        if ($e.changed -and $null -ne $e.value) { $af = @($e.obs | Where-Object { [datetime]$_[0] -gt [datetime]$e.changed }); $bf = @($e.obs | Where-Object { [datetime]$_[0] -le [datetime]$e.changed })
          $ra = if ($af.Count) { (& $fails $af) / $af.Count } else { 0 }; $rb = if ($bf.Count) { (& $fails $bf) / $bf.Count } else { 0 }
          if ($af.Count -ge 5 -and (& $fails $af) -ge 2 -and $ra -gt 2 * $rb) {
            $old = @($st.history | Where-Object { $_.key -eq $key -and $_.ctx -eq $ctx -and "$($_.to)" -eq "$($e.value)" })[-1].from
            $e.rec = $old; $e.why = "rollback: failures $([int](100 * $ra))% after the change vs $([int](100 * $rb))% before"; $e.frozen = (Get-KitStamp stored $now.AddDays(7)); $whys += 'rollback'
            $c.min = [math]::Min(1440.0, 4 * [double]$(if ($c.min) { $c.min } else { 60 }))
            & $flag 'WATCH' "param $key [$ctx] rolled back to $(if ($null -ne $old) { $old } else { "default $d" }) ($($e.why)); frozen 7 d" 'Nothing to do unless it repeats (bossy.ps1 param history).' } }
        $cur = if ($null -ne $e.rec) { [double]$e.rec } else { $d }; $r = if ($e.frozen -and [datetime]$e.frozen -gt $now) { $null } else { Get-KitParamRec $sp $win $cur $now $e.changed }
        $moved = $false
        if ($r) {
          foreach ($n in 'n', 'conf', 'p50', 'p90', 'max') { $e[$n] = $(if ($r[$n] -is [double]) { [math]::Round($r[$n], 3) } else { $r[$n] }) }
          if ($r.drift) { $whys += 'drift' }
          $t = [math]::Min($hi, [math]::Max($lo, $r.v)); $e.clamp = $t -ne $r.v
          $up = $t -gt $cur; $risky = $up -eq ($sp.safe -eq 'down'); $f = if ($risky) { $sp.down } else { $sp.up }
          # a structural value (sizes, lanes, seats) shrinks only on a full window of data
          $young = -not $up -and $t -lt $cur -and $sp.tier -eq 'structural' -and $span -lt $sp.win; $e.note = if ($young) { "structural: $span d of data < its $($sp.win) d window: no shrink" }
          if (-not $young -and (-not $e.changed -or ($now - [datetime]$e.changed).TotalHours -ge 24) -and -not ($risky -and ([int]$e.fresh -lt 5 -or ($e.hold -and [datetime]$e.hold -gt $now)))) {
            $t = [math]::Round($(if ($up) { [math]::Min($cur * (1 + $f), $t) } else { [math]::Max($cur * (1 - $f), $t) }), 2)
            if ($t -ne $cur -and [math]::Abs($t - $cur) -ge 0.99 * $cur * [math]::Min(0.1, $f)) { $e.rec = $t; $e.changed = (Get-KitStamp stored $now); $e.why = $r.why; $e.dir = $(if ($up) { 'up' } else { 'down' }); $e.fresh = 0; $moved = $true }   # 10% hysteresis
          }
        }
        $e.byLoad = @{}; foreach ($g in @($e.obs | Where-Object { $_.Count -gt 4 -and $_[4] -and $_[2] -eq 'ok' } | Group-Object { $_[4] })) { $e.byLoad[$g.Name] = @{ n = $g.Count; p90 = [math]::Round((Get-KitQuantile ([double[]]@($g.Group | ForEach-Object { [double]$_[1] })) 0.9), 3) } }   # per load bucket: shown, not applied
        # cadence: urgent -> the minimum (15); 3 stable passes -> x2 (max 1 d)
        if (@($whys | Where-Object { $_ -in @($script:KitUrgent) + 'drift' }).Count) { $c.min = 15; $c.stable = 0 }
        elseif ($moved) { $c.stable = 0 } elseif ([int]$c.stable -ge 2) { $c.min = [math]::Min(1440.0, 2 * [double]$c.min); $c.stable = 0 } else { $c.stable = [int]$c.stable + 1 }
        $c.lastTrig = "$($whys -join ',') $((Get-KitStamp stored $now))"; $c.due = (Get-KitStamp stored $now.AddMinutes([double]$c.min)); $e.cad = $c
        $acc = $sp.gate -ne 'accuracy' -or (@($e.errs).Count -ge 10 -and (@($e.errs) | Measure-Object -Average).Average -le 0.2)
        $val = if ($mode -eq 'on' -and $null -ne $e.rec -and $acc -and ($e.live -or (($now - [datetime]$e.since).TotalDays -ge $shadow -and [double]$e.conf -ge 0.5))) { [double]$e.rec } else { $null }
        if ($null -ne $val -and $val -gt 2 * $d -and -not $st.approved["$key|$(if ($ctx -ne '_') { $ctx })"] -and -not $st.approved["$key|"]) {
          if (-not $e.ask) { $e.ask = (Get-KitStamp stored $now); & $flag 'WATCH' "param $key [$ctx] learned $val, past 2x its default ${d}: held at $(2 * $d)" "Owner decision (bossy.ps1 decide ask); yes -> bossy.ps1 param approve $key$(if ($ctx -ne '_') { " -Context '$ctx'" })" }
          $val = 2 * $d
        }
        if ($null -ne $val) { $val = [math]::Min($hi, [math]::Max($lo, $val)) }   # an owner cap holds at once
        if ("$val" -ne "$($e.value)") {
          $data = [ordered]@{ src = "$($sp.src)"; tier = "$($sp.tier)"; win = $sp.win; span = $span; n = $e.n; p50 = $e.p50; p90 = $e.p90; max = $e.max; clamp = @($lo, $hi) }   # the data the change used
          $st.history = @(@($st.history | Where-Object { $_ }) + @{ at = (Get-KitStamp stored $now); key = $key; ctx = $ctx; from = $e.value; to = $val; why = "$($e.why)"; data = $data } | Select-Object -Last 200)
          Write-KitParamChange $key $ctx $e.value $val "$($e.why)" $data; $e.value = $val
        }
      }
    }
    $st.lastPass = (Get-KitStamp stored $now); Write-KitAtomic $file ($st | ConvertTo-Json -Depth 8 -Compress)
  }
  $script:KitParamMemo.Clear(); $flags
}
# setup -WriteLocal leaves learned keys out of kit.local.json (a value there pins)
function Add-KitSpendObs($E, [string]$R = 'ok') { $d = (Get-KitMember $script:KitExample.budget.estimate ([string]$E.type)); if ($E.type -and [double]$E.spend -gt 0 -and $null -ne $d) { Add-KitParamObs 'budget.estimate' $E.spend $E.type $R $d } }   # R short: a handoff (the estimate was too low)
function Add-KitActObs($State, [string[]]$Acts, [datetime]$Now, [hashtable]$Sec = @{}, [string[]]$Done = $null) {   # returns the ACT keys new since the last sweep
  # Sec: ACT key -> sweep section; Done: finished sections; an unfinished one keeps its last ACTs, adds none
  $was = @($State.acts | Where-Object { $_ }); $ps = if ($State.actSec -is [Collections.IDictionary]) { $State.actSec } else { @{} }
  $open = { param($k, $m) $null -ne $Done -and $m[$k] -and $m[$k] -notin $Done }
  $carry = @($was | Where-Object { $_ -notin $Acts -and (& $open $_ $ps) })
  $held = @($Acts | Where-Object { $_ -notin $was -and (& $open $_ $Sec) })   # new from an unfinished section: unseen until it finishes
  $fresh = @($Acts | Where-Object { $_ -notin $was -and $_ -notin $held }); $new = $fresh.Count   # 2+ new ACTs in one sweep: the beat was too long (short)
  # censored: a gap over 2 beats or a reboot since the last ACT
  $boot = Get-KitBootTime
  $gap = $State.report.at -and ($Now - [datetime]$State.report.at).TotalMinutes -gt 2 * [math]::Max(5.0, [double]$State.nextBeat)
  if ($gap -or ($State.lastAct -and $boot -gt [datetime]$State.lastAct)) { $State.lastAct = $null }
  if ($new) { if ($State.lastAct) { Add-KitParamObs 'supervise.heartbeatMinutes' ($Now - [datetime]$State.lastAct).TotalMinutes '' $(if ($new -ge 2) { 'short' } else { 'ok' }) 15 }; $State.lastAct = (Get-KitStamp stored $Now) }
  $State.acts = @($Acts | Where-Object { $_ -notin $held }) + $carry; $State.actSec = @{}
  foreach ($k in $State.acts) { $s = if ($Sec[$k]) { $Sec[$k] } else { $ps[$k] }; if ($s) { $State.actSec[$k] = $s } }; $fresh
}
function Remove-KitLearnedKeys($Cfg) { foreach ($pk in @(Get-KitParamKeys -Learned)) { $o = $Cfg; $pp = $pk -split '\.'; foreach ($x in $pp[0..($pp.Count - 2)]) { $o = (Get-KitMember $o $x) }; if ($o) { $o.PSObject.Members.Remove($pp[-1]) } } }
# ---- entry-scripts: one per area
$KitCmd = [pscustomobject]@{
  dev = Join-Path $KitConf.Kit 'skills/crafty/crafty.ps1'
  devtools = Join-Path $KitConf.Kit 'skills/crafty/devtools.py'
  spec     = Join-Path $KitConf.Kit 'skills/crafty/spec.mjs'
  qa       = Join-Path $KitConf.Kit 'skills/pokey/pokey.ps1'
  browser  = Join-Path $KitConf.Kit 'skills/pokey/browser.mjs'
  swarm    = Join-Path $KitConf.Kit 'skills/phoney/phoney.ps1'
  local    = Join-Path $KitConf.Kit 'skills/envy/envy.ps1'
  orch     = Join-Path $KitConf.Kit 'skills/bossy/bossy.ps1'
  kitbag  = Join-Path $KitConf.Kit 'skills/bossy/kitbag.py'
}
# the git host and ci vendor adapters config selects (host type known now; ci: ci.type and each repos[].ci), plus the host
# kind of the kit's and each repos[].checkout's origin (an MR on another host, the kit's main protection): read from
# .git/config (the host part only), no git process on every script start
function Get-KitOriginKind([string]$Dir = $KitConf.Kit) {
  $gd = Join-Path $Dir '.git'
  if (Test-Path -LiteralPath $gd -PathType Leaf) { $gd = ((Get-Content -LiteralPath $gd -Raw) -replace '^gitdir:\s*', '').Trim() -replace '[\\/]worktrees[\\/][^\\/]+$', '' }
  $cf = Join-Path $gd 'config'
  if ((Test-Path -LiteralPath $cf) -and (Get-Content -LiteralPath $cf -Raw) -match '(?m)^\[remote "origin"\]\s*(?:^\s+\w+ = .*\r?\n)*?^\s+url = (\S+)' -and
    $Matches[1] -match '^(?:\w+://)?(?:[^@/]+@)?(?<h>[^/:\\]{2,})') { Get-HostKind $Matches.h }
}
$__vendorWant = @($script:HostType, (Get-KitOriginKind), ([string](Get-KitSetting 'ci.type' '')).ToLower()) + @(@(Get-KitValue 'repos' @()) | ForEach-Object {
  $__repoCi = $_.ci; "$(if ($__repoCi -is [string]) { $__repoCi } else { $__repoCi.type })".ToLower()   # repos[].ci: a name or { type, ... }
  if ($_.checkout -and (Test-Path -LiteralPath $_.checkout)) { Get-KitOriginKind $_.checkout } } | Where-Object { $_ })
foreach ($__plugin in (Import-KitVendorAdapters $__vendorWant)) { . $__plugin; $script:KitAdapterFiles += $__plugin }
