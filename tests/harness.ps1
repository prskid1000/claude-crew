#Requires -Version 7
<#
harness.ps1: the shared helpers every tests/<area>.tests.ps1 dot-sources (not run on its own).
Usage: . (Join-Path $PSScriptRoot 'harness.ps1') at the top of an area file; Complete-Tests at its end.
Exit codes: none here; Complete-Tests ends the area file with 0 pass · 1 a check failed.
#>
$ErrorActionPreference = 'Stop'   # the area files inherit it (dot-sourced), as the single file did
$src = Split-Path $PSScriptRoot   # the kit
$script:fails = 0
Remove-Item Env:CLAUDE_RUNTIME -ErrorAction SilentlyContinue   # own runtime + state per test kit
# the nightly run inherits supervise's beat env: its API ledger (live cache) failed every host verb of a test kit without process-gates.ps1
Remove-Item Env:KIT_API_LEDGER, Env:KIT_NET_TIMEOUT_SEC, Env:KIT_NET_TRIES, Env:KIT_SUPERVISE_HTML, Env:KIT_SUPERVISE_RUNS -ErrorAction SilentlyContinue
# and its beat name + param pins (2026-11-24: an inherited KIT_API_BEAT memoized change lists and merge bases across cases: 3 deployed-checks FAILs)
Get-ChildItem Env: | Where-Object Name -match '^KIT_(API_BEAT|PARAM_\w+|GATE_SINCE|LEASE_REASON)$' | ForEach-Object { Remove-Item "Env:$($_.Name)" }
foreach ($v in 'AUTHOR', 'COMMITTER') { Set-Item "env:GIT_${v}_NAME" 't'; Set-Item "env:GIT_${v}_EMAIL" 't@t' }   # test repos commit without a git config
$np = '-NoProfile', '-File'   # pwsh @np <script>
$py = if (Get-Command python -ErrorAction SilentlyContinue) { 'python' } else { 'python3' }
if ($py -eq 'python3') { function python { & python3 @args } }   # macOS / Linux ship python3 only: every area's bare python runs
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); $env:PYTHONIOENCODING = 'utf-8'   # child output (· …) read as UTF-8 under any console code page
$env:KIT_GATE_MUTEX = "Global\kit-test-gate-$PID"   # the area's own gate lock: a real build holding the machine's never queues a test (2026-12-01: a wedged lock held every gated test)
$env:KIT_POLL_MS = '200'; $env:CLAUDE_GATE_KEEP_FREE_GB = '0'; $env:KIT_STORAGE_SCAN = '0'; $env:KIT_KEEP_DAEMONS = '1'   # Wait-KitPoll fake clock; test builds are tiny: never queue for RAM; no drive scans; no daemon kills
$env:KIT_SERVE = '0'   # no detached dashboard server per test kit (kitbag_serve.py spawn)
$env:KIT_GUARD_BASETOOLS = 'off'   # guard rows test their own rule; script-faults.tests.ps1 (base-tools block) turns it on
$tmpMap = (Get-Content (Join-Path $src 'skills/crafty/kit.example.json') -Raw | ConvertFrom-Json)._paths   # not lib.ps1: its adapters would register in this process
$tmpRoot = Join-Path (Join-Path $src $tmpMap.runtimeDir) $tmpMap.runtime.tmp.TrimEnd('/'); New-Item -ItemType Directory -Force $tmpRoot | Out-Null   # the source kit's <runtime>/tmp (CLAUDE_RUNTIME unset above)
$env:TEMP = $env:TMP = $env:TMPDIR = Join-Path $tmpRoot "kit-tests-$PID"; New-Item -ItemType Directory -Force $env:TEMP | Out-Null   # GetTempPath, python tempfile, node tmpdir of every test
# K2X: the area's own home and cwd under that root (child processes: ~/.claude, relative writes; USERPROFILE stays: Chrome
# refused a profile under a fake one); the drive roots now: Complete-Tests fails on a new entry
$env:HOME = $env:CLAUDE_CONFIG_DIR = (New-Item -ItemType Directory -Force (Join-Path $env:TEMP 'home')).FullName; Set-Location -LiteralPath $env:TEMP
$script:rootsAt = @{}; foreach ($dr in @($src, $env:TEMP | ForEach-Object { [IO.Path]::GetPathRoot($_) } | Select-Object -Unique)) { $script:rootsAt[$dr] = @(Get-ChildItem -LiteralPath $dr -Force -Name -ErrorAction SilentlyContinue) }
$env:GIT_CEILING_DIRECTORIES = $tmpRoot   # a non-git test kit under it never finds the kit's own repo
$env:GIT_TEMPLATE_DIR = (New-Item -ItemType Directory -Force (Join-Path $tmpRoot 'git-template/info')).Parent.FullName   # test init / clone: info/ only, no hook samples (11 entries, not 28)
$env:GIT_CONFIG_COUNT = '1'; $env:GIT_CONFIG_KEY_0 = 'maintenance.auto'; $env:GIT_CONFIG_VALUE_0 = 'false'   # test repos never start auto gc (lib.ps1 does the same)
$env:KIT_FLOW_CACHE_RO = Join-Path (Join-Path $src $tmpMap.runtimeDir) $tmpMap.runtime.'kit-flow-cache'   # flow parses: the source kit's cache, read only (each test kit wrote MBs)
# `pwsh -NoProfile -File <kit script>` runs in this process (0.07 s, not 0.7 s), seen as a child sees it (streams, exit code, cwd,
# env, globals); stdin readers, gate / check (their adapters' functions outlive the call) and KIT_TESTS_SPAWN=1: real processes
$pwshExe = (Get-Command pwsh -CommandType Application | Select-Object -First 1).Source
$TkHide = if ($IsWindows) { @{ WindowStyle = 'Hidden' } } else { @{} }   # Start-Process @TkHide: -WindowStyle is Windows-only (lint ARCH-PLATFORM)
function pwsh {
  $a = @($args); $in = @($input)
  if ($env:KIT_TESTS_SPAWN -or $in.Count -or $a.Count -lt 3 -or $a[0] -ne '-NoProfile' -or $a[1] -ne '-File' -or "$($a[2])" -notmatch '\.ps1$' -or "$($a[3])" -in 'gate', 'check' -or
    "$((Get-PSCallStack)[1].ScriptName)" -notlike "$PSScriptRoot*") { $in | & $pwshExe @a; return }
  $ErrorActionPreference = 'Continue'; $here = Get-Location; $envs = [Environment]::GetEnvironmentVariables(); $g0 = @((Get-Variable -Scope Global).Name)
  $ew = [IO.StringWriter]::new(); $e0 = [Console]::Error; [Console]::SetError($ew); $i0 = [Console]::In; [Console]::SetIn([IO.StringReader]::new('')); $global:LASTEXITCODE = 0
  $rest = @($a | Select-Object -Skip 3)
  try { & $a[2] @rest *>&1 | ForEach-Object { if ($_ -is [Management.Automation.ErrorRecord]) { Write-Error -ErrorRecord $_ } else { "$_" } } }
  catch { Write-Error -ErrorRecord $_; $global:LASTEXITCODE = 1 }
  finally {
    $code = $global:LASTEXITCODE; [Console]::SetError($e0); [Console]::SetIn($i0); Set-Location $here
    Get-Variable -Scope Global | Where-Object Name -NotIn $g0 | Remove-Variable -Scope Global -Force -ErrorAction SilentlyContinue   # memos ($KitTrackerMemo, ...) die with a process
    $now = [Environment]::GetEnvironmentVariables(); foreach ($n in $now.Keys) { if (-not $envs.Contains($n)) { [Environment]::SetEnvironmentVariable($n, [NullString]::Value) } }
    foreach ($n in $envs.Keys) { if ($now[$n] -ne $envs[$n]) { [Environment]::SetEnvironmentVariable($n, $envs[$n]) } }
    if ("$ew") { Write-Error "$ew".TrimEnd() }
    $global:LASTEXITCODE = $code
  }
}

function Kd {
  if (-not $k) { throw 'Kd: $k is unset or empty' }
  $p = Split-Path $k
  if (-not $p) { throw "Kd: Split-Path for '$k' returned empty" }
  $p
}
# a test dir a write goes under; empty ("$x/f" = "/f": the current drive's root, 2026-11-22 strays at D:\) or outside the test home -> throw
function Assert-TestPath([string]$Dir) {
  if (-not $Dir) { throw 'Assert-TestPath: the dir is empty (the write would land at the drive root)' }
  $full = [IO.Path]::GetFullPath($Dir); $home0 = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\', '/')
  if ($full -ne $home0 -and -not $full.StartsWith($home0 + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw "Assert-TestPath: $Dir is outside the test home $home0" }
  $Dir
}
# a test repo's git dir (rev-parse --git-dir), never empty
function Get-TestGitDir([string]$Dir) { Assert-TestPath "$(git -C (Assert-TestPath $Dir) rev-parse --path-format=absolute --git-dir 2>$null)".Trim() }
function Lib {
  if (-not $k) { throw 'Lib: $k is unset or empty' }
  Join-Path $k 'skills/crafty/lib.ps1'
}   # the test kit's lib.ps1
function Px { $input | pwsh -NoProfile -File @args }
# a "returns soon" bound in seconds, stretched by the run's CPU load (kit-tests.ps1 KIT_TESTS_SLACK, 1-3); -Below: never at or above it
function Get-TestBound([double]$Seconds, [double]$Below = 0) {
  $sl = 1.0; if (-not [double]::TryParse("$env:KIT_TESTS_SLACK", [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$sl)) { $sl = 1.0 }
  $b = $Seconds * [Math]::Min(3, [Math]::Max(1, $sl)); if ($Below -and $b -ge $Below) { $Below - 1 } else { $b }
}
# KIT_TESTS_TIME=1 (or N): Complete-Tests lists the 8 (N) slowest checks (time since the previous check)
$script:clock = [Diagnostics.Stopwatch]::StartNew(); $script:times = [Collections.Generic.List[object]]::new()
function Expect($what, $cond) {
  $script:times.Add([pscustomobject]@{ s = $script:clock.Elapsed.TotalSeconds; what = $what; ok = [bool]$cond }); $script:clock.Restart()
  if ($env:KIT_COV_DIR) { Step-TestCoverage }
  if ($cond) { "PASS $what" } else { "FAIL $what"; $script:fails++ }
}
# per-check coverage (wide runs: kit-tests.ps1 KIT_COV_DIR; docs/reference/test-policy.md): a check = the code run since the previous
# one (segment "<area>.<n>"); a line breakpoint on each kit function's first statement notes "<segment> <path> <line> <col>"; child
# python (kitbag.py) and node processes read the segment from the env; a real child pwsh is not traced
$script:covArea = [IO.Path]::GetFileName("$($MyInvocation.PSCommandPath)") -replace '\.tests\.ps1$', ''
if ($env:KIT_COV_DIR) {
  $global:KitCovHits = [Collections.Generic.HashSet[string]]::new(); $script:covFiles = [Collections.Generic.HashSet[string]]::new()
  $script:covUnits = @(Get-Content -LiteralPath (Join-Path $env:KIT_COV_DIR 'ps-units.json') -Raw | ConvertFrom-Json) | Group-Object f
  $script:covAct = { $null = $global:KitCovHits.Add("$env:KIT_COV_SEG`t$($_.Script)`t$($_.Line)`t$($_.Column)") }
}
function Set-TestCoverage([string]$Root) {   # the breakpoints of one kit copy's files (once per file)
  if (-not $env:KIT_COV_DIR) { return }
  foreach ($g in $script:covUnits) { $p = Join-Path $Root $g.Name; if (-not $script:covFiles.Contains($p) -and (Test-Path -LiteralPath $p)) { $null = $script:covFiles.Add($p)
    foreach ($u in $g.Group) { $null = Set-PSBreakpoint -Script $p -Line $u.l -Column $u.c -Action $script:covAct } } }
}
function Step-TestCoverage { $env:KIT_COV_SEG = "$script:covArea.$($script:times.Count)"; $env:NODE_V8_COVERAGE = Join-Path $env:KIT_COV_DIR "node/$env:KIT_COV_SEG" }
if ($env:KIT_COV_DIR) { Step-TestCoverage; Set-TestCoverage $src }
# one Expect per key: a "<key>:true" line in $res ('#' in $label = the key); -Show N: N lines on a miss
function Expect-Each($res, [string]$label, [string[]]$keys, [int]$Show = 0) {
  foreach ($x in $keys) { Expect $label.Replace('#', $x) (@($res | Where-Object { "$_" -eq "${x}:true" }).Count -eq 1) }
  if ($Show -and @($res | Where-Object { "$_" -match ':true$' }).Count -ne $keys.Count) { $res | Select-Object -First $Show }
}
# a script run in its own pwsh: .out = stdout + stderr as one string, .code = its exit code
function Invoke-TestScript {
  $out = $input | pwsh -NoProfile -File @args 2>&1 | Out-String
  [pscustomobject]@{ out = $out; code = $LASTEXITCODE }
}
# table-driven cases: each row = @(name, { run }, { param($r) check $r }); one Expect per row
function Expect-Cases([object[]]$Cases) {
  foreach ($case in $Cases) { $result = & $case[1]; Expect $case[0] (& $case[2] $result) }
}
function Invoke-PsTest([string]$Name, [string]$Script, $ArgsToPass = @()) { $f = Join-Path (Kd) "$Name.ps1"; Set-Content $f $Script -Encoding utf8; @(pwsh @np $f @ArgsToPass 2>&1) }
function Set-JsonFile([string]$Path, $Obj, [int]$Depth = 8) {
  $d = Split-Path $Path; if ($d -and -not (Test-Path $d)) { New-Item -ItemType Directory -Force $d | Out-Null }
  $Obj | ConvertTo-Json -Depth $Depth | Set-Content $Path -Encoding utf8
}
$J = { param($o, $f, [int]$d = 8) Set-JsonFile $f $o $d }
function Test-Prose($Kind, $File) { $null = python -X utf8 (Join-Path $src 'skills/bossy/kitbag.py') prose --kind $Kind $File; $LASTEXITCODE -eq 0 }   # vs the source kit's templates.md
# a file a background kit process is writing: "used by another process" retried for 2 s (a load flake, not a result)
function Read-Json($Path) { for ($rjTry = 0; ; $rjTry++) { try { return Get-Content $Path -Raw -ErrorAction Stop | ConvertFrom-Json } catch [IO.IOException] { if ($rjTry -ge 20) { throw }; Start-Sleep -Milliseconds 100 } } }
# a scratch mysqld batch as Invoke-MySqlStatement runs it (--unbuffered, the end marker): a lost read is asked again, a lost write throws (a re-run write is no repro)
function Invoke-TestMySql([string]$Sql, [string]$Port) {
  $tmRead = $Sql -match '^\s*(SELECT|SHOW|WITH|CHECKSUM)\b' -and ($Sql -replace '(?i)^\s*SHOW\s+CREATE\s+\w+', 'SHOW') -notmatch '(?i)\b(INSERT|UPDATE|DELETE|REPLACE|DROP|ALTER|CREATE|TRUNCATE|CALL|KILL|SET|INTO|OUTFILE|DUMPFILE|GRANT|RENAME|LOAD|FLUSH|LOCK)\b|;\s*\S'
  foreach ($tmTry in 1..3) { $tmOut = @("$($Sql.TrimEnd().TrimEnd(';'));`nSELECT '__kit_rows_end__';" | mysql -h 127.0.0.1 -P $Port -u root --default-character-set=utf8mb4 -N -B --unbuffered 2>&1); if ($LASTEXITCODE) { throw "$tmOut" }
    if ($tmOut.Count -and $tmOut[-1] -eq '__kit_rows_end__') { return $tmOut | Select-Object -SkipLast 1 }
    if (-not $tmRead) { throw "mysql: exit 0 without the end marker (a write: not re-run, it may have run): $($Sql.Substring(0, [math]::Min(80, $Sql.Length)))" } }
  throw "mysql: a read without the end marker 3 times: $Sql" }
# the one kit-test mysqld (K78): Start-TestMySql / Stop-TestMySql, shared by every area, run and worktree
. (Join-Path $PSScriptRoot 'test-mysql.ps1'); $null = Get-TestMySqlHome   # now: a nested suite in a test kit inherits it
# commit everything in $Dir (a git repo first if it is none)
# <file>.lock held by a process now (lib.ps1 Open-KitLockFile: the lock file stays, byte 0 locked while held)
function Test-FileLockHeld([string]$File) { $l = "$File.lock"; if (-not (Test-Path -LiteralPath $l)) { return $false }; if ($IsMacOS) { return $true }; $fs = $null; try { $fs = [IO.FileStream]::new($l, 'Open', 'ReadWrite', 'ReadWrite'); $fs.Lock(0, 1); $fs.Unlock(0, 1); $false } catch { $true } finally { if ($fs) { $fs.Dispose() } } }
function Save-GitRepo($Dir, $Message) { if (-not (Test-Path "$Dir/.git")) { git -C $Dir init -q }; git -C $Dir add -A; git -C $Dir commit -q -m $Message }
# one read-only copy of the source files per suite run (kit-tests.ps1 sets KIT_TESTS_SNAPSHOT; an area run alone: its own)
# a direct area run never reuses a finished suite's snapshot (an in-process kit-tests run leaves the variable set: stale copies, retro 1709)
$snapOwner = if ($env:KIT_TESTS_SNAPSHOT) { "$(Get-Content -LiteralPath (Join-Path $env:KIT_TESTS_SNAPSHOT '.owner') -ErrorAction SilentlyContinue)".Trim() }
if (-not ($snapOwner -match '^\d+$' -and (Get-Process -Id ([int]$snapOwner) -ErrorAction SilentlyContinue))) { if ($env:KIT_TESTS_SNAPSHOT) { Write-Warning "harness: snapshot $env:KIT_TESTS_SNAPSHOT has no live suite: a fresh one for this run" }; $env:KIT_TESTS_SNAPSHOT = Join-Path $env:TEMP 'src'; $null = New-Item -ItemType Directory -Force $env:KIT_TESTS_SNAPSHOT; Set-Content -LiteralPath (Join-Path $env:KIT_TESTS_SNAPSHOT '.owner') $PID }
# $src/$Rel copied as git stores it: an installed kit's agents/*.md carry the person's rendered grants (kittools smudge, ', mcp__x'):
# dropped as the filter's clean fallback does (kitbag_admin.py tools_filter), else test repos commit them and show agent files modified
function Copy-TestSourceFile([string]$Rel, [string]$To) {
  $s1 = Join-Path $src $Rel
  if (($Rel -replace '\\', '/') -match '^agents/[^/]+\.md$') { [IO.File]::WriteAllText($To, ([IO.File]::ReadAllText($s1) -replace '(?m)^(tools:[^\r\n]*?)(?:,\s*mcp__[\w*-]+)+(?=\r?$)', '$1')) }
  else { Copy-Item -LiteralPath $s1 $To -Force }
}
function Get-TestSnapshotFile([string]$Rel) {   # the snapshot's copy of $src/$Rel, made on first use (parallel areas: first rename wins)
  $sf = Join-Path $env:KIT_TESTS_SNAPSHOT $Rel; if (Test-Path -LiteralPath $sf) { return $sf }
  $s1 = Join-Path $src $Rel; if (-not (Test-Path -LiteralPath $s1 -PathType Leaf)) { return $null }
  $null = New-Item -ItemType Directory -Force (Split-Path $sf); $tf = "$sf.$PID.tmp"; Copy-TestSourceFile $Rel $tf
  try { [IO.File]::Move($tf, $sf) } catch { Remove-Item -LiteralPath $tf -Force -ErrorAction SilentlyContinue }; $sf
}
# files a test or a kit script writes in place: copied, never linked (a write through a hard link changes every area's kit)
$TestKitWrites = @('LESSONS.md')
# a throw-away kit (the scripts the tests run) in %TEMP%: hard links to the suite's snapshot (a copy where links fail and for
# $TestKitWrites); one per area file
function New-TestKit([string]$name) {
  $k = Join-Path ([IO.Path]::GetTempPath()) "kit-test-$name-$PID\.claude"
  foreach ($f in @('skills/crafty/lib.ps1', 'skills/crafty/flagged.ps1', 'skills/crafty/adapters/stack-presets.ps1', 'skills/crafty/adapters/tracker-local.ps1', 'skills/crafty/adapters/secret-store.ps1', 'skills/crafty/kit.example.json', 'skills/crafty/crafty.ps1', 'skills/crafty/devtools.py', 'skills/pokey/pokey.ps1',
      'skills/bossy/bossy.ps1', 'skills/bossy/adapters/supervise-resources.ps1', 'skills/bossy/adapters/sessions.ps1', 'skills/bossy/adapters/supervise-stats.ps1', 'skills/bossy/adapters/settings-edit.ps1', 'skills/bossy/adapters/dash-live.ps1', 'skills/bossy/adapters/usage.ps1', 'skills/bossy/adapters/outcomes.ps1','skills/bossy/adapters/testplan.ps1','skills/bossy/adapters/storage.ps1', 'skills/bossy/adapters/bugbrief.ps1', 'skills/bossy/adapters/guard-sendmessage.ps1', 'skills/bossy/kitbag.py', 'skills/bossy/kitbag_naming.py', 'skills/bossy/kitbag_docs.py', 'skills/bossy/kitbag_settings.py', 'skills/bossy/kitbag_serve.py', 'skills/bossy/kitbag_tests.py','skills/bossy/params.registry.json', 'skills/bossy/steps.registry.json', 'skills/bossy/settings.desc.json', 'LESSONS.md', 'skills/crafty/vocab.json', 'skills/crafty/adapters/process-gates.ps1', 'skills/crafty/adapters/task-items.ps1', 'skills/crafty/adapters/supervise-report.ps1', 'skills/crafty/adapters/wt-pool.ps1', 'skills/crafty/adapters/guard-localenv.ps1', 'skills/crafty/adapters/guard-scripts.ps1', 'skills/crafty/adapters/check-stamps.ps1', 'skills/crafty/kit-config.mjs') + @(Get-ChildItem "$src/skills/bossy/formats" -Filter *.json -ErrorAction SilentlyContinue | ForEach-Object { "skills/bossy/formats/$($_.Name)" }) + @($TestKitFiles | Where-Object { $_ })) {   # $TestKitFiles: the area's own scripts
    $d = Join-Path $k (Split-Path $f); New-Item -ItemType Directory -Force $d | Out-Null; $to = Join-Path $d (Split-Path $f -Leaf)
    $sf = if ($f -notin $TestKitWrites -and $f -notin $TestKitFiles) { Get-TestSnapshotFile $f }   # an area's own files: copied (areas copy over them)
    if ($sf -and -not (Test-Path -LiteralPath $to)) { try { $null = New-Item -ItemType HardLink -Path $to -Target $sf -ErrorAction Stop; continue } catch { } }
    Copy-TestSourceFile $f $to
  }
  Set-TestCoverage $k; $k
}
# a hard-linked kit file a test is about to change in place: made its own copy first
function Undo-TestKitLink([string]$Path) { $tl = Get-Item -LiteralPath $Path; if ($tl.LinkType -eq 'HardLink') { $tc = "$Path.$PID.copy"; Copy-Item -LiteralPath $Path $tc; Remove-Item -LiteralPath $Path -Force; Move-Item -LiteralPath $tc $Path } }
# a recorded deploy in a test kit: the proof `tracker status <id> inTest -Deployed test` needs
function Add-TestDeployRecord($tkDir, $tkTarget = 'test') { Add-Content -LiteralPath (Join-Path $tkDir '.state/deploys.jsonl') -Value (@{ at = (Get-Date).ToString('s'); event = 'record'; target = $tkTarget } | ConvertTo-Json -Compress) }
function TkPath($tkDir, $tkName, [switch]$Create) {
  if (-not $tkDir) { throw 'TkPath: $tkDir is unset or empty' }
  & { . (Join-Path $tkDir 'skills/crafty/lib.ps1'); Get-KitPath $tkName -Create:$Create }
}
function Remove-TestKit($k) {
  $nm = Get-Item "$k/skills/pokey/node_modules" -ErrorAction SilentlyContinue; if ($nm.LinkType) { [IO.Directory]::Delete($nm.FullName) }   # the link only, never the kit's packages
  Remove-Item (Kd) -Recurse -Force -ErrorAction SilentlyContinue
}
# every tracked kit file copied to $To (no git)
function Copy-KitTree([string]$To) {
  foreach ($f in @(git -C $src ls-files)) { $s1 = Join-Path $src $f; if (Test-Path $s1) { $d = Join-Path $To (Split-Path $f); New-Item -ItemType Directory -Force $d | Out-Null; Copy-TestSourceFile $f (Join-Path $d (Split-Path $f -Leaf)) } }
}
# Copy-KitTree into <Dir>/.claude as a git repo (one commit on main) with the bare <Dir>/origin.git; -Push: main on origin + fetched
# (a shared clone of one such repo per suite run, made on first use: no second copy of every file into git objects)
function New-GitKitCopy([string]$Dir, [switch]$Push) {
  $kc = Join-Path $Dir '.claude'; $tpl = Join-Path $env:KIT_TESTS_SNAPSHOT '_git'
  if (-not (Test-Path (Join-Path $tpl '.git'))) {
    $tn = "$tpl-$PID"; Copy-KitTree $tn; git -C $tn init -q -b main; git -C $tn add -A; git -C $tn commit -q -m 'feat: base'
    try { [IO.Directory]::Move($tn, $tpl) } catch { Remove-Item $tn -Recurse -Force -ErrorAction SilentlyContinue }   # a parallel area made it first
  }
  git clone -q --shared -b main $tpl $kc 2>&1 | Out-Null; git -C $kc remote remove origin
  # a push wrote a 3 MB pack per call (kit-admin 37 runs a day): a shared bare clone has main without one
  if ($Push) { git clone -q --bare --shared $tpl "$Dir/origin.git" 2>&1 | Out-Null } else { git init -q --bare "$Dir/origin.git" }
  git -C $kc remote add origin "$Dir/origin.git"; if ($Push) { git -C $kc fetch -q origin }
  Set-TestCoverage $kc; $kc
}
# git repo <Kd>/<Name>: lib.ps1, kit.example.json, $Files; kit.local.json = $Local (uncommitted); returns its worktree '<Name> wt'
function New-LinkedKit([string]$Name, [hashtable]$Local, [string[]]$Files = @()) {
  $mk = Join-Path (Kd) $Name
  foreach ($f in @('skills/crafty/lib.ps1', 'skills/crafty/kit.example.json') + $Files) { $d = New-Item -ItemType Directory -Force (Join-Path $mk (Split-Path $f)); Copy-Item (Join-Path $k $f) $d }
  Save-GitRepo $mk init
  & $J $Local "$mk/skills/crafty/kit.local.json"
  git -C $mk worktree add -q --detach "$mk wt" 2>$null; "$mk wt"
}
# a local JSON API for pokey.ps1 api: /login gives tokens + cookies; each other path answers 200 only with its auth; /v returns $Sha
function Start-TestApi([string]$Sha = '') {
  # an OS-picked free port (18000 + PID % 1000 collided: Windows PIDs are multiples of 4)
  $sv = Join-Path (Kd) 's.cjs'; $fp = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0); $fp.Start(); $port = $fp.LocalEndpoint.Port; $fp.Stop()
  Set-Content $sv @'
require('http').createServer((q, s) => { let b = ''; q.on('data', (d) => b += d); q.on('end', () => {
  const u = q.url, h = q.headers, j = (o, st = 200, hd = {}) => { s.writeHead(st, { 'content-type': 'application/json', ...hd }); s.end(JSON.stringify(o)) }
  if (u === '/login') return /R1/.test(b) ? j({ access_token: 'A2' }) : j({ access_token: 'A1', refresh_token: 'R1' }, 200, { 'set-cookie': ['sid=1', 'XSRF-TOKEN=x1'] })
  const ok = { '/l': h.authorization === 'Bearer A1', '/c': h.cookie && h['x-xsrf-token'] === 'x1', '/b': h.authorization === 'Bearer A2', '/q?api_key=K9': 1, '/t/acme/x': 1, '/t/acme/ct': h['content-type'] === 'text/plain', '/h': h['x-sig'] === 's1' }[u]
  if (u.startsWith('/mark')) return j({ ua: h['user-agent'], mark: h['x-kit-test'] || '' }, h['x-kit-test'] === 'R9/ag9' && /kit-test \(R9\/ag9\)$/.test(h['user-agent'] || '') ? 200 : 401)
  if (/^\/t\/acme\/(pdf|txt|empty)$/.test(u)) { s.writeHead(200, { 'content-type': 'application/octet-stream' }); return s.end({ pdf: '%PDF-1 x', txt: 'a,b' }[u.slice(8)] || '') }
  u === '/v' ? j({ v: { sha: process.argv[3] } }) : j({}, ok ? 200 : 401) }) }).listen(+process.argv[2], '127.0.0.1')
'@
  # own output files: a leftover server never holds the runner's stdout pipe open (macOS: the area hung idle on it)
  $taProc = Start-Process node -ArgumentList $sv, $port, $Sha -PassThru -NoNewWindow -RedirectStandardOutput "$sv.out" -RedirectStandardError "$sv.err"
  for ($taTry = 0; $taTry -lt 100; $taTry++) {   # ready when it accepts a connection (10 s at most), not after a fixed sleep
    $tc = [Net.Sockets.TcpClient]::new(); try { if ($tc.ConnectAsync('127.0.0.1', $port).Wait(200) -and $tc.Connected) { break } } catch { } finally { $tc.Dispose() }
    Start-Sleep -Milliseconds 100 }
  if ($taTry -ge 100) { try { $taProc.Kill($true) } catch { }; throw "Start-TestApi: node not listening on $port after 10 s" }
  [pscustomobject]@{ port = $port; proc = $taProc }
}
# browser.mjs + the kit's puppeteer-core linked ($false: none); NodeT <name> <js> [args]: $js after m = await import(BM)
function Use-BrowserKit {
  $nm = "$src/skills/pokey/node_modules"; if (-not (Test-Path "$nm/puppeteer-core")) { return $false }
  Copy-Item "$src/skills/pokey/browser.mjs", "$src/skills/pokey/matrix.mjs" "$k/skills/pokey"; Copy-Item "$src/skills/pokey/adapters/engine-playwright.mjs", "$src/skills/pokey/adapters/ui-checks.mjs" (New-Item -ItemType Directory -Force "$k/skills/pokey/adapters"); if (-not (Test-Path "$k/skills/pokey/node_modules")) { New-Item -ItemType $(if ($IsWindows) { 'Junction' } else { 'SymbolicLink' }) -Path "$k/skills/pokey/node_modules" -Value (Resolve-Path $nm).Path | Out-Null }; $true   # a second call in one area keeps the link
}
# NodeT head: login app at `web` (/login form; /sso-app -> /idp on localhost; a 6-digit c logs in; posts counted; gen++ logs out)
$LoginApp = @'
import http from 'node:http'
import { writeFileSync } from 'node:fs'
let posts = 0, gen = 1
const form = (to) => `<html><form method="post" action="${to}"><input id="u" name="u"><input id="c" name="c"><button>Go</button>`
const app = http.createServer((q, s) => {
  const go = (l, c) => { s.writeHead(302, { location: l, ...(c && { 'set-cookie': `sid=${gen}; HttpOnly` }) }); s.end() }
  if (q.method === 'POST') { posts++; let d = ''; q.on('data', (x) => (d += x)); return q.on('end', () => (/u=qa&c=\d{6}/.test(d) ? go(web + '/', 1) : go(q.url))) }
  if (/^\/(login|idp)$/.test(q.url)) return s.end(form(q.url === '/idp' ? web + '/sso' : '/login'))
  if (q.headers.cookie === `sid=${gen}`) return s.end('<html>home')
  go(q.url === '/sso-app' ? web.replace('127.0.0.1', 'localhost') + '/idp' : '/login')
})
await new Promise((r) => app.listen(0, r))
const web = `http://127.0.0.1:${app.address().port}`, U = { admin: ['qa', '', 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'] }
const login = async () => { const b = await import(BM + '?a'); return { b, home: async (s) => (await b.text(s.page)).includes('home'), out: async (k, f) => console.log(k + ':' + await f().catch((e) => e.message)) } }
'@ + "`n"
function NodeT($n, $js) { $f = Join-Path (Kd) "$n.mjs"; [IO.File]::WriteAllText($f, "const BM = '$([Uri]::new("$k/skills/pokey/browser.mjs").AbsoluteUri)', m = await import(BM)`n$js"); @(node $f @args 2>&1) }
# workflow sims: Invoke-Js <name> <js> <workflow>: $jsLib + $js in node, run() = the workflow body (agents mocked)
$jsLib = @'
import * as _fs from 'node:fs'
const _ck = (id, result, extra = {}) => ({ id, subtask_id: 'T1', screen: 's', result, what_was_done: 'w', observed: `o ${id}`, evidence: [], attempts: 1, ...extra })
const _res = (code, checks) => ({ code, checks, findings: [], setup_changes: [], data_created: [] })
const _rep = (localTest, more = {}) => ({ mrs: [{ url: 'https://h/g/api/-/merge_requests/1', repo: 'api', merged: false }], worktrees: ['C:/wt/x1'], done: ['A1'], deferred: [], needsDecision: [], needsEnvFix: [], localTest, needsLiveCheck: [], seed: [], foreignHooks: [], summary: 's', testerGuide: 'https://doc', ...more })
const _merged = (n) => ({ mrs: [{ url: `https://h/g/api/-/merge_requests/${n}`, repo: 'api', merged: true, mergeState: 'MERGED' }] })
const _CFG = 'CONFIG {"roles":{"api":"producer","app":"consumer"},"qaLanes":{"web":{"kind":"web","parallel":5,"followUp":"app"},"api":{"kind":"api","parallel":5,"followUp":"app"},"app":{"kind":"app","devices":"android"}}}'   // the legacy lanes + roles
const _rec = () => ({ ok: true, output: 'RECORDED\n' + _CFG })
const _ok = (output) => ({ ok: true, output, signals: 0, lessonsChanged: [] })
// a recording agent: calls = { label, model, prompt }; record-args RECORDED, ci green, else fn's answer or _ok(dflt)
const _mock = (fn, dflt = '') => { const calls = []; return { calls, agent: async (prompt, o) => { calls.push({ label: o.label, model: o.model, prompt })
  if (/^record-args/.test(o.label)) return _rec()
  if (/^ci:/.test(o.label)) return { done: true, mrs: [{ mr: '1', status: 'success' }] }
  return (await fn(prompt, o)) ?? _ok(dflt) } } }
// every step passes: build and ship return a merged MR
const _pass = async (p, o) => /^record-args/.test(o.label) ? _rec() : /^(build|ship):/.test(o.label) ? _rep({ status: 'PASS', failing: [] }, _merged(1)) : _ok('[]')
const _err = (e) => console.log('error:' + e)
const _n = () => {}
// every sim's args share these; a testy item on lane `lane`, subtask T1
const _kl = { kitDir: 'C:/kit', learn: false }
const _item = (code, lane = 'api', x = {}) => ({ code, title: code, guideFile: 'g.md', lane, subtasks: [{ id: 'T1' }], ...x })
const setTimeout = (f) => f()   // a step retry's wait is instant in sims
// a record-args fake without a SUM line gets launch -Self's own: a zero BUDGET when it has none, then SUM (fnv of the BUDGET / CONFIG / TASKS / AREA TASK lines); a line starting SUM (SUM-CUT: a relay cut short) = as given
const _sum = (s) => { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 } return h.toString(16).padStart(8, '0') }
const _seal = (o, r) => { if (!r || typeof r.output !== 'string' || !/^record-args/.test((o || {}).label || '') || /^SUM/m.test(r.output)) return r
 const out = /^BUDGET /m.test(r.output) ? r.output : r.output.replace(/^(?=CONFIG )/m, 'BUDGET {"cap":0,"estimate":0,"stopAt":0.8}\n')
 return { ...r, output: `${out}\nSUM ${_sum((out.match(/^(BUDGET|CONFIG|TASKS|AREA TASK).*/gm) || []).join('\n'))}` } }
// every step a sim runs: <agentType> TAB <label> TAB <phase> (runon tests: each maps to a models.runOn unit); KIT_UNITS_OUT: appended there
const _units = new Set(); process.on('exit', () => { if (process.env.KIT_UNITS_OUT && _units.size) _fs.appendFileSync(process.env.KIT_UNITS_OUT, [..._units].join('\n') + '\n') })
const run = async (args, _agent0, log, phase, pipeline, parallel) => { let agent = (p, o) => (_units.add(`${(o || {}).agentType}\t${(o || {}).label}\t${(o || {}).phase}`), /^record-args/.test((o || {}).label || '') ? Promise.resolve(_agent0(p, o)).then((r) => _seal(o, r)) : _agent0(p, o)); __BODY__ }
const pipeline = async (items, ...stages) => Promise.all(items.map(async (a) => { let x = await stages[0](a); for (const s of stages.slice(1)) x = await s(x, a); return x }))
'@
function Invoke-Js($name, $js, $wf) { $f = Join-Path (Kd) "$name.mjs"; [IO.File]::WriteAllText($f, ($jsLib + "`n" + $js).Replace('__BODY__', ([IO.File]::ReadAllText($wf) -replace '(?m)^export const meta', 'const meta'))); @(node $f 2>&1) }
function Complete-Tests {
  if ($env:KIT_TESTS_TIME) { $script:times | Sort-Object s -Descending | Select-Object -First ([Math]::Max(8, [int]("$env:KIT_TESTS_TIME" -replace '\D', ''))) | ForEach-Object { 'TIME {0,5:N1} s  {1}' -f $_.s, $_.what } }
  # per-check history (kit-tests.ps1 KIT_TESTS_REC -> kitbag.py tests record): seconds, P / F, name per line
  if ($env:KIT_TESTS_REC -and (Test-Path -LiteralPath $env:KIT_TESTS_REC)) { try { [IO.File]::WriteAllLines((Join-Path $env:KIT_TESTS_REC "$($MyInvocation.PSCommandPath | Split-Path -Leaf).tsv"), [string[]]@($script:times | ForEach-Object { '{0}{1}{2}{1}{3}' -f ([double]$_.s).ToString('0.0', [cultureinfo]::InvariantCulture), "`t", $(if ($_.ok) { 'P' } else { 'F' }), ("$($_.what)" -replace '[\t\r\n]+', ' ') })) } catch {} }
  if ($env:KIT_COV_DIR) { try {   # per-check coverage: the segments' names and this process's hits (kitbag.py tests coverage --build)
    Get-PSBreakpoint | Remove-PSBreakpoint
    [IO.File]::WriteAllLines((Join-Path $env:KIT_COV_DIR "seg-$script:covArea.tsv"), [string[]]@(for ($ci = 0; $ci -lt $script:times.Count; $ci++) { "$script:covArea.$ci`t$script:covArea`t$("$($script:times[$ci].what)" -replace '[\t\r\n]+', ' ')" }))
    [IO.File]::WriteAllLines((Join-Path $env:KIT_COV_DIR "ps-$script:covArea.tsv"), [string[]]@($global:KitCovHits)) } catch {} }
  foreach ($dr in $script:rootsAt.Keys) { foreach ($nw in @(Get-ChildItem -LiteralPath $dr -Force -Name -ErrorAction SilentlyContinue | Where-Object { $_ -notin $script:rootsAt[$dr] -and $_ -notmatch '^\$|\.sys$' })) {
    Expect "TEST-ROOT $(Join-Path $dr $nw): no new entry at a drive root while this area ran (a parallel area or process can make it too: rerun this area alone)" $false } }
  Set-Location $src; Remove-Item -LiteralPath (Join-Path $tmpRoot "kit-tests-$PID") -Recurse -Force -ErrorAction SilentlyContinue   # this area's own scratch; a held file: cleanup ages it out (_paths.keep tmp)
  "$script:fails failure(s)"
  # K79: [Environment]::Exit, not a return from main: a foreground thread a check left (guard-warm, 0 CPU) held an area 17+ min after its last check
  if ($Host.Name -eq 'ConsoleHost') { [Console]::Out.Flush(); [Environment]::Exit([int]($script:fails -gt 0)) }
  exit [int]($script:fails -gt 0)
}
