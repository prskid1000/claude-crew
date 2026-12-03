#Requires -Version 7
<#
kit-tests.ps1: offline kit tests (throw-away kit copies, local git repos, mocked CLIs, no real services).
Runs tests/<area>.tests.ps1 files in parallel, one pwsh each; each area file also runs on its own.
Usage: pwsh -NoProfile -File <kit>/tests/kit-tests.ps1 [-Area all|<any tests/<area>.tests.ps1>[,...]] [-Set essential|extended|all] [-Full] [-Slow] [-Detail] [-Detached]
 (none): the areas kitbag.py flow --impact-diff picks for the change since origin/main (its pick_areas: the areas naming each file, a hub's
 changed functions; the pre-push gate requires the same), with its why and WARN lines; -Full, -Area all, -Set all (KIT_TESTS_FULL=1): every area.
 -Set essential: the essential areas (every area not listed in $extended below); -Set extended: the rest. Owner 2026-12-01: essential = safety (guard, deploy / data / merge / inTest gates, decide and standing rules, pause, secrets, paths) and the core flows; unused adapters, analytics, the dashboard, the local bench / model, media and rare edges are extended; no layout or visual tests (kitbag.py ui-check by hand).
 rule-full-near (owner 2026-12-01): -Full, -Set and an -Area list over kitTests.maxAreas run only with KIT_TESTS_WIDE=1 (the idle runs of
 adapters/kit-admin.ps1, or a person); else exit 2. One run at a time machine-wide: a second run waits (its queue wait printed).
 -Slow: also the checks that need real tools and take seconds each (KIT_TESTS_SLOW=1, e.g. a real headless Chrome).
 -Detail: every area's full output here too (else a green area is one line; all of it in <runtime>/logs/kit-tests-last.txt).
 K79: a run ends with what started it (a process of its parent chain gone: the run, its areas and their children stop) and,
 on Windows, its areas die with it (a kill-on-close job); -Detached: no parent watch (the nightly run, started by a short beat).
Outputs: the picked areas and why, per area its time and pass count (a failed or crashed area: its counts and every line that is no PASS / FAIL; -Detail: whole), TEST-DUP lines (one case name in two places), TEST-WRITE lines (a test changed a shared snapshot file), TEST-ROOT lines (a new entry at a drive root), TEST-MYSQLD (the one test mysqld started twice: tests/test-mysql.ps1), a recap of the failed checks, then a total.
 A green full run of a clean tree stamps its tree and date in the main clone's cache (kit-tests-green.txt); every run logs each area's
 pass / fail for the working files' tree (logs/kit-tests-areas.jsonl: the pre-push impact gate reads it) and each check's result and seconds
 (kitbag.py tests record: the history the stable tier and the dashboard read; the pick skips a stable area only the graph names). No git hook runs it: the agent runs the touched areas before it
 commits and pushes; wide runs (KIT_TESTS_COVERAGE=1: any run) capture per-check coverage (docs/reference/test-policy.md); -Full runs from supervise -AutoFix while idle, every kitTests.fullEveryDays, else -Set essential once per changed tree, a stamped tree skipped (adapters/kit-admin.ps1). One setup per area: a new case
 joins the area that builds its setup, as a table row.
Exit codes: 0 pass · 1 a check failed or a TEST-DUP · 2 usage error, a wide run refused, no pick · 3 queued 60 min behind another run (QUEUED-SKIP): nothing ran.
#>
param([string[]]$Area = @(), [ValidateSet('', 'essential', 'extended', 'all')][string]$Set = '', [switch]$Slow, [switch]$Full, [switch]$Detail, [switch]$Detached)
$ErrorActionPreference = 'Stop'
if ($Slow) { $env:KIT_TESTS_SLOW = '1' }   # the area processes inherit it
Set-Location -LiteralPath (Split-Path $PSScriptRoot)   # areas run in the kit under test: a cwd in another clone (the live kit) failed local-env-3, runtimes
$extended = @('android-swarm', 'api-auth', 'bossy-generic', 'context', 'crafty-check-slow', 'crafty-slow', 'db-engine-presets', 'db-engine-presets-2', 'db-generic', 'devtools', 'disk-writes', 'flow-map', 'github', 'host-generic', 'host-rest', 'kit-admin', 'kitbag', 'layout', 'lint-arch', 'liquibase', 'local-bench', 'local-env', 'local-env-2', 'local-env-3', 'local-env-4', 'local-env-5', 'local-env-6', 'local-model', 'media-evidence', 'mysql-base-move', 'naming', 'os-timer', 'outcomes', 'params', 'pokey-visual', 'qa-config', 'render', 'reversy', 'runtimes', 'scaffold', 'specs', 'supervise-flags', 'supervise-generic', 'task-clock', 'task-rollup', 'testplan', 'tools', 'tracker-adapters', 'tracker-adapters-2')   # not on each change (the essential set is every other area)
# the real python first on PATH: a shim (pyenv-win python.bat runs chcp) flips the console code page all areas share, and a
# pwsh started meanwhile prints mojibake
$pyReal = foreach ($p in 'python', 'python3') { if (Get-Command $p -ErrorAction SilentlyContinue) { & $p -c 'import sys; print(sys.executable)' 2>$null | Select-Object -Last 1; break } }
if ($pyReal) { $env:PATH = (Split-Path $pyReal) + [IO.Path]::PathSeparator + $env:PATH }
# one file per area; each dot-sources harness.ps1
$files = @(Get-ChildItem $PSScriptRoot -Filter '*.tests.ps1' | Sort-Object Name | ForEach-Object Name)
$all = @($files | ForEach-Object { $_ -replace '\.tests\.ps1$' })
$Full = $Full -or $Area -contains 'all' -or $Set -eq 'all' -or ([bool]$env:KIT_TESTS_FULL -and -not $Area.Count -and -not $Set)
$areas = if ($Full) { $all } elseif ($Set -and -not $Area.Count) { @($all | Where-Object { ($_ -in $extended) -eq ($Set -eq 'extended') }) } elseif ($Area.Count) { @($Area | ForEach-Object { $_ -split ',' } | Where-Object { $_ }) }
# rule-full-near (owner 2026-12-01: no full or near-full run by an agent): a wide run only with KIT_TESTS_WIDE=1; the cap: kitTests.maxAreas
# (KIT_PARAM_ env, else the registry default; kitbag.py kit_param reads the same)
$regF = Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/params.registry.json'
function Get-TestParam([string]$Key, $Fallback, $Learned) {   # KIT_PARAM_ env > learned value > registry default > fallback (no lib.ps1: 10 s to load)
  $ev = [Environment]::GetEnvironmentVariable('KIT_PARAM_' + ($Key -replace '\W', '_').ToUpper()); if ($ev) { return [double]$ev }; if ($null -ne $Learned) { return [double]$Learned }
  if ((Test-Path -LiteralPath $regF) -and "$((Get-Content -LiteralPath $regF -Raw | ConvertFrom-Json).params.$Key)" -match 'default=([\d.]+)') { return [double]$Matches[1] }; $Fallback }
$maxAreas = [int](Get-TestParam 'kitTests.maxAreas' 10)
if (($Full -or $Set -or $areas.Count -gt $maxAreas) -and $env:KIT_TESTS_WIDE -ne '1') {
  "kit-tests.ps1: refused (rule-full-near): -Full, -Set and -Area lists over $maxAreas areas run only in the idle runs (supervise -AutoFix, KIT_TESTS_WIDE=1). Run your change's pick: kit-tests.ps1 with no -Area (kitbag.py flow --impact-diff picks the areas)"; exit 2 }
# no -Area: the areas kitbag.py flow --impact-diff picks (one rule with the pre-push gate; it writes the receipt the gate reads)
if (-not $Full -and -not $Area.Count -and -not $Set) {
  $kb = Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/kitbag.py'
  if (-not (Test-Path -LiteralPath $kb)) { 'kit-tests.ps1: no skills/bossy/kitbag.py to pick the areas: name them (-Area)'; exit 2 }
  $pkOut = @(& python -X utf8 $kb flow (Split-Path $PSScriptRoot) --impact-diff --json 2>$null); $pkCode = $LASTEXITCODE
  $pk = try { $pkOut[-1] | ConvertFrom-Json } catch { $null }
  if ($pkCode -or -not $pk) { $pkTxt = "$($pkOut -join ' ')"; "kit-tests.ps1: kitbag.py flow --impact-diff failed (exit $pkCode): $($pkTxt.Substring(0, [Math]::Min(200, $pkTxt.Length)))"; exit 2 }
  foreach ($pw in @($pk.why)) { "  $pw" }
  $areas = @($all | Where-Object { $_ -in @($pk.areas) })
  "areas: kitbag.py flow --impact-diff picked $($areas.Count) of $($all.Count) for $($pk.changed) changed file(s) since $($pk.base)$(if ($areas.Count) { ": $($areas -join ',')" })"
  if (-not $areas.Count) { 'no area tests what changed: nothing to run'; exit 0 } }
if ($Set -and $Area.Count) { Write-Error 'kit-tests.ps1: -Set and -Area are exclusive' -ErrorAction Continue; exit 2 }
# the stable tier (owner 2026-12-03, kitbag.py tests stats): the essential set leaves it to the weekly full run (the pick runs it when a file it names changes)
if ($Set -eq 'essential' -and $env:KIT_TESTS_TIER -ne 'off') {
  $tierAreas = @(try { (@(& python -X utf8 (Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/kitbag.py') tests stats --json 2>$null)[-1] | ConvertFrom-Json).tier } catch { })
  $tierOut = @($areas | Where-Object { $_ -in $tierAreas }); if ($tierOut.Count) { $areas = @($areas | Where-Object { $_ -notin $tierOut }); "stable tier: $($tierOut.Count) area(s) wait for the weekly full run: $($tierOut -join ',')" } }
$unknown = @($areas | Where-Object { $_ -notin $all })
if (-not $areas -or $unknown) { Write-Error "kit-tests.ps1: unknown or no area(s) '$($unknown -join ', ')'; known: $($all -join ', ')" -ErrorAction Continue; exit 2 }
# a harness that does not parse loads no helpers (Kd, Assert-TestPath): an area then writes "$empty/app" at the drive root (D:\app, 2026-11-23)
$unparsed = foreach ($pf in @('harness.ps1') + @($areas | ForEach-Object { "$_.tests.ps1" }) | Where-Object { Test-Path -LiteralPath (Join-Path $PSScriptRoot $_) }) { $pe = $null; $null = [Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $pf), [ref]$null, [ref]$pe); if ($pe) { "$pf`:$($pe[0].Extent.StartLineNumber) $($pe[0].Message)" } }
if ($unparsed) { Write-Error "kit-tests.ps1: no area runs, parse errors: $($unparsed -join ' · ')" -ErrorAction Continue; exit 2 }

# one snapshot of the source files for every area (harness.ps1 New-TestKit links to it); scratch of dead area runs removed
$kx = Join-Path (Split-Path $PSScriptRoot) 'skills/crafty/kit.example.json'; $tmpMap = if (Test-Path $kx) { (Get-Content $kx -Raw | ConvertFrom-Json)._paths }
$tmpRoot = if ($tmpMap) { Join-Path (Join-Path (Split-Path $PSScriptRoot) $tmpMap.runtimeDir) $tmpMap.runtime.tmp.TrimEnd('/') } else { [IO.Path]::GetTempPath() }   # a bare tests/ copy (kitbag.tests)
foreach ($old in @(Get-ChildItem -LiteralPath $tmpRoot -Directory -Filter 'kit-tests-*' -ErrorAction SilentlyContinue)) {
  if ($old.Name -match '^kit-tests-(?:src-|rec-|cov-)?(\d+)$' -and -not (Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $old.FullName -Recurse -Force -ErrorAction SilentlyContinue } }
# impact gate (adapters/kit-admin.ps1 Test-KitImpactGate): the tree of the working files at the start (a temp index); each area's
# result for it goes to the main clone's logs at the end
$gIdx = "$(git -C (Split-Path $PSScriptRoot) rev-parse --path-format=absolute --git-path index 2>$null)".Trim(); $wTree = ''
if ($tmpMap -and $gIdx -and (Test-Path -LiteralPath $gIdx)) {
  $wClean = -not (git -C (Split-Path $PSScriptRoot) status --porcelain 2>$null)   # recorded; the gate counts any run whose tree differs only in files the area neither maps nor names
  $tIdx = "$gIdx.kit-tests-$PID"; Copy-Item -LiteralPath $gIdx $tIdx; $env:GIT_INDEX_FILE = $tIdx
  try { $null = git -C (Split-Path $PSScriptRoot) add -A 2>$null; $wTree = "$(git -C (Split-Path $PSScriptRoot) write-tree 2>$null)".Trim() } finally { Remove-Item Env:GIT_INDEX_FILE; Remove-Item -LiteralPath $tIdx -ErrorAction SilentlyContinue } }
$env:KIT_TESTS_SNAPSHOT = Join-Path $tmpRoot "kit-tests-src-$PID"; $null = New-Item -ItemType Directory -Force $env:KIT_TESTS_SNAPSHOT; Set-Content -LiteralPath (Join-Path $env:KIT_TESTS_SNAPSHOT '.owner') $PID   # harness: a snapshot whose owner is gone is stale
$env:KIT_TESTS_REC = Join-Path $tmpRoot "kit-tests-rec-$PID"; $null = New-Item -ItemType Directory -Force $env:KIT_TESTS_REC   # harness Complete-Tests: <area>.tests.ps1.tsv per area
# per-check coverage (docs/reference/test-policy.md, tests.policy.kit): wide runs only (KIT_TESTS_COVERAGE=1: an -Area run too, 0: never);
# ps-units.json = each kit function's first statement (the harness's breakpoints); kitbag.py tests coverage --build makes the map at the end
Remove-Item Env:KIT_COV_DIR, Env:KIT_COV_SEG, Env:NODE_V8_COVERAGE -ErrorAction SilentlyContinue   # a nested run (an area's own suite) never captures
$covKb = Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/kitbag.py'
if ($tmpMap -and -not ("$env:KIT_TESTS_RUNNER" -match '^\d+$' -and (Get-Process -Id ([int]$env:KIT_TESTS_RUNNER) -ErrorAction SilentlyContinue)) -and $env:KIT_TESTS_COVERAGE -ne '0' -and ($Full -or $Set -or $env:KIT_TESTS_COVERAGE -eq '1') -and (Test-Path -LiteralPath $covKb)) {
  $null = & python -X utf8 $covKb tests coverage --on 2>$null
  if (-not $LASTEXITCODE) {
    $covDir = (New-Item -ItemType Directory -Force (Join-Path $tmpRoot "kit-tests-cov-$PID")).FullName
    $covUnits = foreach ($cf in @(git -C (Split-Path $PSScriptRoot) ls-files '*.ps1' '*.psm1' 2>$null | Where-Object { $_ -notlike 'tests/*' })) {
      $cAst = [Management.Automation.Language.Parser]::ParseFile((Join-Path (Split-Path $PSScriptRoot) $cf), [ref]$null, [ref]$null)
      $cMain = @($cAst.EndBlock.Statements | Where-Object { $_ -isnot [Management.Automation.Language.FunctionDefinitionAst] })[0]
      if ($cMain) { [ordered]@{ f = $cf; n = '(main)'; l = $cMain.Extent.StartLineNumber; c = $cMain.Extent.StartColumnNumber } }
      foreach ($fd in $cAst.FindAll({ param($x) $x -is [Management.Automation.Language.FunctionDefinitionAst] }, $true)) {
        $fs = @($fd.Body.BeginBlock, $fd.Body.ProcessBlock, $fd.Body.EndBlock | Where-Object { $_ -and $_.Statements.Count })[0]
        if ($fs) { [ordered]@{ f = $cf; n = $fd.Name; l = $fs.Statements[0].Extent.StartLineNumber; c = $fs.Statements[0].Extent.StartColumnNumber } } } }
    ConvertTo-Json @($covUnits) -Compress -Depth 3 | Set-Content -LiteralPath (Join-Path $covDir 'ps-units.json') -Encoding utf8
    $env:KIT_COV_DIR = $covDir; "coverage: per-check capture on ($(@($covUnits).Count) PowerShell functions; tests.policy.kit)" } }
# timing bounds stretch with the load this run puts on the CPU (harness Get-TestBound): 1 alone, at most 3
if (-not $env:KIT_TESTS_SLACK) { $env:KIT_TESTS_SLACK = [Math]::Round([Math]::Min(3, [Math]::Max(1, $areas.Count / [Environment]::ProcessorCount)), 2).ToString([Globalization.CultureInfo]::InvariantCulture) }
$started = Get-Date
# TEST-ROOT: what each drive root holds now ("$empty/x" = "/x" wrote origin.git, repo, one.txt at D:\, 2026-11-22)
$driveRoots = @((Get-Location).Path, $tmpRoot | ForEach-Object { [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($_)) } | Select-Object -Unique)   # the cwd's and the tests' temp drive: where "/x" lands
$rootsBefore = @{}; foreach ($dr in $driveRoots) { $rootsBefore[$dr] = @(Get-ChildItem -LiteralPath $dr -Force -Name -ErrorAction SilentlyContinue) }
$outerRun = "$env:KIT_TESTS_RUNNER" -match '^\d+$' -and (Get-Process -Id ([int]$env:KIT_TESTS_RUNNER) -ErrorAction SilentlyContinue)   # a run inside an area (its own copy)
$env:KIT_TESTS_RUNNER = $PID   # the one test mysqld's holder for every area of this run (test-mysql.ps1)
$src = Split-Path $PSScriptRoot; $myMysqlRun = [pscustomobject]@{ starts = 0; strays = @() }; $myMysqlErr = ''
$myMysql = (Test-Path (Join-Path $PSScriptRoot 'test-mysql.ps1')) -and (Test-Path (Join-Path $src 'skills/crafty/kit.example.json'))   # a bare tests/ copy (kitbag.tests): none
if ($myMysql) { . (Join-Path $PSScriptRoot 'test-mysql.ps1') }
# K79 (finished agents left 2-5 h test trees; a push hung 25 min): areas and their children join a kill-on-close job (Windows)
if ($IsWindows -and -not [AppDomain]::CurrentDomain.GetData('kit-tests-job')) {
  try {
    if (-not ('KitTestJob' -as [type])) {   # compiled once per runtime (1.7 s), loaded after
      $jobCs = @'
using System; using System.Runtime.InteropServices;
public static class KitTestJob {
  [StructLayout(LayoutKind.Sequential)] struct Basic { public long a, b; public uint Flags; public UIntPtr c, d; public uint e; public UIntPtr f; public uint g, h; }
  [StructLayout(LayoutKind.Sequential)] struct Io { public ulong a, b, c, d, e, f; }
  [StructLayout(LayoutKind.Sequential)] struct Ext { public Basic B; public Io I; public UIntPtr p, j, pp, jp; }
  [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr a, string n);
  [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr j, int c, ref Ext i, uint l);
  [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr j, IntPtr p);
  [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
  public static IntPtr Bind() {   // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: the handle closes with this process, the job's processes end
    IntPtr j = CreateJobObject(IntPtr.Zero, null); Ext x = new Ext(); x.B.Flags = 0x2000;
    if (j == IntPtr.Zero || !SetInformationJobObject(j, 9, ref x, (uint)Marshal.SizeOf(typeof(Ext))) || !AssignProcessToJobObject(j, GetCurrentProcess())) throw new System.ComponentModel.Win32Exception();
    return j;
  }
}
'@
      if (-not $env:KIT_TESTS_JOB_DIR) { $env:KIT_TESTS_JOB_DIR = $tmpRoot }   # a nested run (kitbag's copied runner) loads it, no cold compile under load (K95)
      $jobDll = Join-Path (New-Item -ItemType Directory -Force $env:KIT_TESTS_JOB_DIR) "kit-test-job-$([Convert]::ToHexString([Security.Cryptography.SHA1]::HashData([Text.Encoding]::UTF8.GetBytes($jobCs))).Substring(0, 8)).dll"   # a changed source: a new file
      if (-not (Test-Path -LiteralPath $jobDll)) { $jobTmp = "$jobDll.$PID"; Add-Type -OutputAssembly $jobTmp -TypeDefinition $jobCs
        try { Move-Item -LiteralPath $jobTmp $jobDll -ErrorAction Stop } catch { Remove-Item -LiteralPath $jobTmp -ErrorAction SilentlyContinue } }   # a parallel run's copy won
      Add-Type -LiteralPath $jobDll }
    [AppDomain]::CurrentDomain.SetData('kit-tests-job', [KitTestJob]::Bind())
  } catch { "kit-tests: no kill-on-close job ($($_.Exception.Message)): a killed run may leave its areas running" }
}
# the parent chain (pid:start ticks, at most 8 up); one gone -> a thread ends this run's tree, lets the test mysqld go, then this process
$watch = @(if (-not $Detached -and -not [AppDomain]::CurrentDomain.GetData('kit-tests-watch')) {
  $wc = Get-Process -Id $PID
  for ($wi = 0; $wi -lt 8; $wi++) { $wp = try { $wc.Parent } catch { $null }; $ws = try { $wp.StartTime } catch { $null }
    if (-not $wp -or -not $ws -or $wp.Id -le 4 -or $ws -gt $wc.StartTime) { break }   # a reused parent id starts after its child
    "$($wp.Id):$($ws.ToUniversalTime().Ticks)"; $wc = $wp } })
if ($watch.Count) {
  [AppDomain]::CurrentDomain.SetData('kit-tests-watch', $true)
  $wd = [powershell]::Create(); $null = $wd.AddScript({ param($Watch, $Me, $MysqlFile, $Kit)
    $alive = { param($s) $s -match '^(\d+):(\d+)$' -and "$(try { (Get-Process -Id $Matches[1] -ErrorAction Stop).StartTime.ToUniversalTime().Ticks } catch {})" -eq $Matches[2] }
    while (-not ($gone = @($Watch | Where-Object { -not (& $alive $_) })[0])) { Start-Sleep 5 }
    [Console]::Out.WriteLine("kit-tests: process $gone that started this run is gone: the run, its areas and their children stop (K79)")
    $mine = (Get-Process -Id $Me).StartTime
    foreach ($kid in @(Get-Process | Where-Object { $(try { $_.Parent.Id -eq $Me -and $_.StartTime -ge $mine } catch { $false }) })) { try { $kid.Kill($true) } catch {} }
    if ($MysqlFile) { try { . $MysqlFile; $src = $Kit; $null = Exit-TestMySqlHolder (Get-TestMySqlHome) $Me } catch {} }   # areas gone: the lock is free
    [Diagnostics.Process]::GetCurrentProcess().Kill()
  }).AddArgument($watch).AddArgument($PID).AddArgument($(if ($myMysql) { Join-Path $PSScriptRoot 'test-mysql.ps1' })).AddArgument($src).BeginInvoke()
}
# N runs at a time machine-wide (owner 2026-12-01: 4 near-full runs ~30 processes; then one slot queued 5 kitties): slot files
# run.lock.1..N (an open file no one else may open) in the shared test home; N = kitTests.parallel (learned: AIMD on RAM headroom, 1..4),
# 1 while RAM use >= supervise.ramCleanupPct; a wide run (KIT_TESTS_WIDE) takes every slot, so it runs alone; a killed run frees its slots;
# a run inside an area never waits for its own outer run
function Get-TestRamUsedPct { try { if ($IsWindows) { $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop; 100 - 100 * $os.FreePhysicalMemory / $os.TotalVisibleMemorySize }
  elseif (Test-Path -LiteralPath '/proc/meminfo') { $mi = Get-Content -LiteralPath '/proc/meminfo' -Raw; if ($mi -match 'MemTotal:\s+(\d+)') { $mt = [double]$Matches[1] }; if ($mt -and $mi -match 'MemAvailable:\s+(\d+)') { 100 - 100 * [double]$Matches[1] / $mt } } } catch {} }
$kitDir = Split-Path $PSScriptRoot
$gMain = "$(git -C $kitDir rev-parse --path-format=absolute --git-common-dir 2>$null)".Trim() -replace '[\\/]\.git$', ''
$gRoot = if ($gMain -and (Test-Path (Join-Path $gMain 'skills/crafty/kit.example.json'))) { $gMain } else { $kitDir }
$lockDir = if ($outerRun) { '' } elseif ($env:KIT_TESTS_LOCK_DIR) { $env:KIT_TESTS_LOCK_DIR } elseif ($myMysql) { Get-TestMySqlHome }
$slotTop = 4; $runLocks = @(); $slotNo = 0; $ramCap = Get-TestParam 'supervise.ramCleanupPct' 85   # slotTop = kitTests.parallel's ceil
if ($lockDir) {
  $null = New-Item -ItemType Directory -Force $lockDir; $lockAt = Get-Date; $lockTold = $false; $wide = $env:KIT_TESTS_WIDE -eq '1'
  $learned = if ($tmpMap) { try { (Get-Content -LiteralPath (Join-Path (Join-Path $gRoot $tmpMap.stateDir) $tmpMap.durable.'param-state') -Raw -ErrorAction Stop | ConvertFrom-Json).byKey.'kitTests.parallel'.'_'.value } catch { $null } }
  $par = [int][Math]::Min($slotTop, [Math]::Max(1, [Math]::Floor((Get-TestParam 'kitTests.parallel' 3 $learned))))
  $ramNow = Get-TestRamUsedPct; if ($null -ne $ramNow -and $ramNow -ge $ramCap) { $par = 1; "kit-tests: RAM $([int]$ramNow)% used (supervise.ramCleanupPct $ramCap): 1 slot" }
  while ($true) {   # poll-ok: bounded, 60 min; the K79 watch ends a waiter whose starter is gone
    if ($wide) {   # slots in order (two wide runs never deadlock); held ones stay held
      foreach ($si in ($runLocks.Count + 1)..$slotTop) { try { $runLocks += [IO.File]::Open((Join-Path $lockDir "run.lock.$si"), 'OpenOrCreate', 'ReadWrite', 'None') } catch { break } }
      if ($runLocks.Count -eq $slotTop) { break } }
    else { foreach ($si in 1..$par) { try { $runLocks = @([IO.File]::Open((Join-Path $lockDir "run.lock.$si"), 'OpenOrCreate', 'ReadWrite', 'None')); $slotNo = $si; break } catch {} }
      if ($slotNo) { break } }
    if (-not $lockTold) { $lockTold = $true; "kit-tests: queued: $(if ($wide) { "a wide run waits for all $slotTop slots" } else { "all $par slots busy" }) ($(@(1..$slotTop | ForEach-Object { "$(Get-Content -LiteralPath (Join-Path $lockDir "run.lock.$_.holder") -ErrorAction SilentlyContinue)".Trim() } | Where-Object { $_ }) -join '; '))" }
    $qMax = if ("$env:KIT_TESTS_QUEUE_MINUTES" -match '^\d+(\.\d+)?$') { [double]$env:KIT_TESTS_QUEUE_MINUTES } else { 60 }   # env: tests only
    if (((Get-Date) - $lockAt).TotalMinutes -gt $qMax) { "kit-tests: QUEUED-SKIP other runs held the slots $qMax min: nothing ran, rerun later"; exit 3 }
    Start-Sleep -Seconds 2 }
  foreach ($si in $(if ($wide) { 1..$slotTop } else { $slotNo })) { "pid $PID, $(Split-Path $PSScriptRoot), since $((Get-Date).ToString('HH:mm:ss'))" | Set-Content -LiteralPath (Join-Path $lockDir "run.lock.$si.holder") }
  "kit-tests: $(if ($wide) { "all $slotTop slots (wide run, alone)" } else { "slot $slotNo of $par" }), queue wait $([int]((Get-Date) - $lockAt).TotalSeconds) s"
}
# what a failed area's timing and processes depended on (owner 2026-12-03: testplan / pokey-visual failed now and then, no log kept): sampled at the start and the end
function Get-TestEnvState([switch]$WithCpu) { $cpu = if ($WithCpu -and $IsWindows) { try { [int](Get-CimInstance Win32_Processor -ErrorAction Stop | Measure-Object LoadPercentage -Average).Average } catch { -1 } } else { -1 }
  $pr = @(Get-Process -ErrorAction SilentlyContinue | Group-Object ProcessName | Where-Object { $_.Name -in 'pwsh', 'node', 'python', 'chrome', 'chrome-headless-shell', 'msedge', 'mysqld' } | Sort-Object Name | ForEach-Object { "$($_.Name)=$($_.Count)" })
  $ram = Get-TestRamUsedPct; "ram $(if ($null -ne $ram) { "$([int]$ram)%" } else { '?' }) · cpu $cpu% · cores $([Environment]::ProcessorCount) · processes $($pr -join ' ')" }
$envStart = Get-TestEnvState
# area slots machine-wide (2 x cores, the shared test home): parallel runs share the CPU one run's timing bounds assume (K95)
$slotDir = if ($env:KIT_TESTS_SLOT_DIR) { $env:KIT_TESTS_SLOT_DIR } elseif ($myMysql) { New-Item -ItemType Directory -Force (Join-Path (Get-TestMySqlHome) 'area-slots') }
try {
$results = $areas | ForEach-Object -ThrottleLimit ([Math]::Min($areas.Count, 2 * [Environment]::ProcessorCount)) -Parallel {
  # a slot = an open file no one else may open; a killed run's slots free with its process. poll-ok: bounded, 30 min
  $slot = $null; $told = $false; $due = (Get-Date).AddMinutes(30)
  while ($using:slotDir -and -not $slot -and (Get-Date) -lt $due) {
    foreach ($si in 1..(2 * [Environment]::ProcessorCount)) { try { $slot = [IO.File]::Open((Join-Path $using:slotDir "$si.slot"), 'OpenOrCreate', 'ReadWrite', 'None'); break } catch {} }
    if (-not $slot -and -not $told) { $told = $true; Write-Host "  $_ waits for a test slot (other kit-tests runs hold all)"; try { [IO.File]::WriteAllText((Join-Path $using:slotDir 'waiting'), $_) } catch {} }
    if (-not $slot) { Start-Sleep -Milliseconds 500 } }
  $clock = [Diagnostics.Stopwatch]::StartNew()
  try { $out = pwsh -NoProfile -File (Join-Path $using:PSScriptRoot "$_.tests.ps1") 2>&1 | Out-String } finally { if ($slot) { $slot.Dispose() } }
  Write-Host "  $_ done ($([int]$clock.Elapsed.TotalSeconds) s)"   # progress while the slower areas run
  [pscustomobject]@{ area = $_; out = $out.TrimEnd(); code = $LASTEXITCODE; seconds = [int]$clock.Elapsed.TotalSeconds }
} | Sort-Object { [array]::IndexOf($areas, $_.area) }   # area order, not finish order: output and TEST-DUP lists stay stable
} finally {   # Ctrl-C or a crash too: this run lets the test mysqld go (it stops, data kept, when no other run holds it)
  if ($myMysql) { try { $myMysqlRun = Exit-TestMySqlHolder (Get-TestMySqlHome) $PID } catch { $myMysqlErr = $_.Exception.Message } }
  foreach ($rl in $runLocks) { $rl.Dispose() }   # areas done: the next queued run starts during this run's checks
}
$fails = 0; $logLines = [Collections.Generic.List[string]]::new(); $areaState = [ordered]@{}
foreach ($r in $results) {
  $f0 = $fails
  # a crash before Complete-Tests prints no count: its FAIL lines, at least one
  if ($r.out -match '(?m)^(\d+) failure\(s\)\s*\z') { $fails += [int]$Matches[1] }
  elseif ($r.code) { $fails += [Math]::Max(1, ([regex]::Matches($r.out, '(?m)^FAIL ')).Count) }
  $areaState[$r.area] = if ($fails -gt $f0 -or $r.code) { 'fail' } else { 'pass' }
  $logLines.Add("== $($r.area) ($($r.seconds) s)"); $logLines.Add($r.out)
  # a green area is one line here (its output reads tokens, not news); a failed one: what is neither PASS nor FAIL (a crash, a
  # warning): its FAILs are in the recap, its PASS lines in the log (2026-12-02: one failed area pasted 130 lines, 4 of them news)
  if ($Detail) { "== $($r.area) ($($r.seconds) s)"; $r.out }
  elseif ($fails -gt $f0 -or $r.code) { "== $($r.area) ($($r.seconds) s): $(([regex]::Matches($r.out, '(?m)^PASS ')).Count) passed, $($fails - $f0) failed"; @($r.out -split '\r?\n' | Where-Object { $_ -notmatch '^(PASS|FAIL|SKIP) |^\d+ failure\(s\)\s*$' }) } else { $sk = ([regex]::Matches($r.out, '(?m)^SKIP ')).Count; "== $($r.area) ($($r.seconds) s): $(([regex]::Matches($r.out, '(?m)^PASS ')).Count) passed$(if ($sk) { ", $sk skipped" })" }
}
if ($tmpMap) { $lastLog = Join-Path (Join-Path (Join-Path (Split-Path $PSScriptRoot) $tmpMap.runtimeDir) $tmpMap.runtime.logs) 'kit-tests-last.txt'; try { $null = New-Item -ItemType Directory -Force (Split-Path $lastLog); $logLines | Set-Content -LiteralPath $lastLog; "every area's output: $lastLog" } catch { "every area's output: not written ($($_.Exception.Message)): -Detail prints it" } }
elseif (-not $Detail) { 'no kit.example.json runtime map: no output log (-Detail prints every area)' }
# TEST-DUP: one behaviour, one case: a case name (its PASS / FAIL line, case and spaces ignored) twice fails the run
$cases = foreach ($r in $results) { $at = $r.area; foreach ($l in $r.out -split '\r?\n') {
  if ($l -match '^(PASS|FAIL) (.+)') { [pscustomobject]@{ name = $Matches[2].Trim().ToLower() -replace '\s+', ' '; at = $at; text = $Matches[2].Trim(); fail = $Matches[1] -eq 'FAIL' } } } }
foreach ($d in $cases | Group-Object name | Where-Object Count -gt 1) { "TEST-DUP $($d.Name): $($d.Group.at -join ', ')"; $fails++ }
# TEST-WRITE: a snapshot file changed in place (through a hard link) changed every area's kit: copy it first (harness $TestKitWrites, Undo-TestKitLink)
foreach ($sf in @(Get-ChildItem -LiteralPath $env:KIT_TESTS_SNAPSHOT -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notmatch '[\\/]_git[\\/]' })) {
  $rel = [IO.Path]::GetRelativePath($env:KIT_TESTS_SNAPSHOT, $sf.FullName); $s1 = Get-Item -LiteralPath (Join-Path (Split-Path $PSScriptRoot) $rel) -ErrorAction SilentlyContinue
  if ($s1 -and $s1.LastWriteTimeUtc -lt $started.ToUniversalTime() -and $s1.LastWriteTimeUtc -ne $sf.LastWriteTimeUtc) { "TEST-WRITE $rel`: a test changed it in place through a hard link"; $fails++ } }
Remove-Item -LiteralPath $env:KIT_TESTS_SNAPSHOT -Recurse -Force -ErrorAction SilentlyContinue
# TEST-MYSQLD (K78): at most one test mysqld start per run; it stops here (data kept) unless another run still holds it
if ($myMysqlErr) { "TEST-MYSQLD the test mysqld did not stop: $myMysqlErr" }
if ($myMysqlRun.starts -gt 1) { "TEST-MYSQLD this run started the test mysqld $($myMysqlRun.starts) times (at most 1: tests/test-mysql.ps1)"; $fails++ }
foreach ($sy in @($myMysqlRun.strays)) { "TEST-MYSQLD a second kit-test mysqld ran during this run (one at a time machine-wide): $(($sy -split " ", 2)[1])"; $fails++ }
foreach ($dr in $driveRoots) { foreach ($nw in @(Get-ChildItem -LiteralPath $dr -Force -Name -ErrorAction SilentlyContinue | Where-Object { $_ -notin $rootsBefore[$dr] -and $_ -notmatch '^\$|\.sys$' })) {
  "TEST-ROOT $(Join-Path $dr $nw): new at a drive root during this run (a test or another process; a test's `"`$empty/<name>`": build it with harness Assert-TestPath)"; $fails++ } }
# FAIL recap, indented: never counted twice
$failed = @($cases | Where-Object fail); if ($failed.Count) { 'Failed checks:'; $failed | ForEach-Object { "  [$($_.at)] $($_.text)" } }
"$fails failure(s) in $($areas.Count) area(s), $([int]((Get-Date) - $started).TotalSeconds) s"
# a green full run of a clean tree: "<tree id> <date>" in the main clone's cache (a worktree's cache goes with it): the weekly full
# run skips a stamped tree; health names the date of the kit's tree as its last green
# the one gate runtime rule (kit-admin.ps1 Get-KitMainPath, kitbag.py kit_path(kit=main)): lib.ps1 Get-KitRuntime with the main clone
# as the kit root; receipts, these records and the gate all use it
$gLib = Join-Path $kitDir 'skills/crafty/lib.ps1'   # a bare tests/ copy (kitbag.tests) has none: its runtimeDir
$ramEnd = Get-TestRamUsedPct   # kitTests.parallel learns: a slot run that left RAM at the cleanup line = oom (halves), quiet runs +10%
$gRt = if ($tmpMap -and (Test-Path -LiteralPath $gLib)) { & { . $gLib; $script:KitRoot = $gRoot; if ($slotNo) { $null = Add-KitParamObs 'kitTests.parallel' $slotNo '' $(if ($null -ne $ramEnd -and $ramEnd -ge $ramCap) { 'oom' } else { 'ok' }) }; Get-KitRuntime } } elseif ($tmpMap) { Join-Path $gRoot $tmpMap.runtimeDir }
if ($wTree) {
  $af = Join-Path (Join-Path $gRt $tmpMap.runtime.logs) 'kit-tests-areas.jsonl'
  $rec = [ordered]@{ at = (Get-Date).ToUniversalTime().ToString('o'); tree = $wTree; clean = $wClean; branch = "$(git -C $kitDir rev-parse --abbrev-ref HEAD 2>$null)".Trim(); areas = $areaState } | ConvertTo-Json -Compress
  $null = New-Item -ItemType Directory -Force (Split-Path $af); @(@(Get-Content -LiteralPath $af -ErrorAction SilentlyContinue) + $rec | Select-Object -Last 500) | Set-Content -LiteralPath $af
}
# per-check history (owner 2026-12-03): kitbag.py tests record, one row per area in the main clone's .state (stability, the stable tier);
# an area that crashed before Complete-Tests: its PASS / FAIL lines, no seconds
$hKb = Join-Path $kitDir 'skills/bossy/kitbag.py'
if ($tmpMap -and (Test-Path -LiteralPath $hKb)) {
  $hRun = [ordered]@{ tree = $wTree; kind = $(if ($Full) { 'full' } elseif ($Set) { 'set' } elseif ($Area.Count) { 'area' } else { 'pick' }); areas = @(foreach ($r in $results) {
    $tf = Join-Path $env:KIT_TESTS_REC "$($r.area).tests.ps1.tsv"
    $ck = if (Test-Path -LiteralPath $tf) { @(Get-Content -LiteralPath $tf | ForEach-Object { $tp = $_ -split "`t", 3; if ($tp.Count -eq 3) { [ordered]@{ n = $tp[2]; s = [double]::Parse($tp[0], [cultureinfo]::InvariantCulture); r = $tp[1] } } }) }
      else { @($cases | Where-Object at -eq $r.area | ForEach-Object { [ordered]@{ n = $_.text; r = $(if ($_.fail) { 'F' } else { 'P' }) } }) }
    [ordered]@{ a = $r.area; s = $r.seconds; x = [int]($areaState[$r.area] -eq 'fail'); c = @($ck) } }) }
  $hOut = "$(($hRun | ConvertTo-Json -Depth 5 -Compress) | python -X utf8 $hKb tests record - 2>&1)"; if ($LASTEXITCODE) { "kit-tests: history not recorded: $hOut" } }
# a failed area keeps its log (kit-tests-last.txt is overwritten by the next run): logs/kit-tests-fail/<area>-<time>-<pid>.txt = run state, env at start and end, slowest checks, the output; the newest 40 stay
if ($tmpMap -and $gRt) {
  $failDir = Join-Path (Join-Path $gRt $tmpMap.runtime.logs) 'kit-tests-fail'; $envEnd = $null
  foreach ($r in @($results | Where-Object { $areaState[$_.area] -eq 'fail' })) { try {
    if (-not $envEnd) { $envEnd = Get-TestEnvState -WithCpu; $null = New-Item -ItemType Directory -Force $failDir }
    $tf = Join-Path $env:KIT_TESTS_REC "$($r.area).tests.ps1.tsv"
    $slowest = if (Test-Path -LiteralPath $tf) { @(Get-Content -LiteralPath $tf | ForEach-Object { $tp = $_ -split "`t", 3; if ($tp.Count -eq 3) { [pscustomobject]@{ s = [double]::Parse($tp[0], [cultureinfo]::InvariantCulture); r = $tp[1]; n = $tp[2] } } } | Sort-Object s -Descending | Select-Object -First 8 | ForEach-Object { "  $($_.s) s $($_.r) $($_.n)" }) } else { @('  (no per-check times: the area crashed before its end)') }
    $fl = Join-Path $failDir "$($r.area)-$((Get-Date).ToString('yyyyMMdd-HHmmss'))-$PID.txt"
    @("area $($r.area) · exit $($r.code) · $($r.seconds) s · $((Get-Date).ToString('o'))", "kit $kitDir · branch $(git -C $kitDir rev-parse --abbrev-ref HEAD 2>$null) · tree $wTree · clean $wClean", "run: $($areas.Count) area(s) $($areas -join ',') · slot $slotNo · KIT_TESTS_SLACK $env:KIT_TESTS_SLACK · slow $env:KIT_TESTS_SLOW · wide $env:KIT_TESTS_WIDE", "env at start: $envStart", "env at end:   $envEnd", 'slowest checks:') + $slowest + @('---- output', $r.out) | Set-Content -LiteralPath $fl
    "failed area log: $fl" } catch { "kit-tests: failed area log of $($r.area) not written ($($_.Exception.Message))" } }
  @(Get-ChildItem -LiteralPath $failDir -File -Filter '*.txt' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -Skip 40) | Remove-Item -Force -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath $env:KIT_TESTS_REC -Recurse -Force -ErrorAction SilentlyContinue
if ($env:KIT_COV_DIR) {   # the coverage map of this run (tests.policy.kit); the raw hits go
  $covRaw = $env:KIT_COV_DIR; Remove-Item Env:KIT_COV_DIR, Env:KIT_COV_SEG, Env:NODE_V8_COVERAGE -ErrorAction SilentlyContinue
  "$(& python -X utf8 $covKb tests coverage --build $covRaw --tree $wTree 2>&1 | Select-Object -Last 1)"; Remove-Item -LiteralPath $covRaw -Recurse -Force -ErrorAction SilentlyContinue }
if ($Full -and -not $fails -and $tmpMap -and -not (git -C $kitDir status --porcelain 2>$null)) {
  $tree = "$(git -C $kitDir rev-parse 'HEAD^{tree}' 2>$null)".Trim(); $gf = Join-Path (Join-Path $gRt $tmpMap.runtime.cache) 'kit-tests-green.txt'
  if ($tree) { $null = New-Item -ItemType Directory -Force (Split-Path $gf); @(@(Get-Content -LiteralPath $gf -ErrorAction SilentlyContinue) + "$tree $((Get-Date).ToString('o'))" | Select-Object -Last 20) | Set-Content -LiteralPath $gf; "green full run: tree $tree stamped ($gf)" } }
exit [int]($fails -gt 0)
