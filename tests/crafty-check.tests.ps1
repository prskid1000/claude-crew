#Requires -Version 7
<#
tests/crafty-check.tests.ps1: crafty.ps1 check / gate / stack on one test kit: stack presets detect, the ts-typecheck baseline,
build heap and temp per stack, spec.mjs without esbuild, the container engine check (it leases a runtime), check -Step e2e spec picking (from guard.tests).
Usage: pwsh -NoProfile -File tests/crafty-check.tests.ps1 (tests/kit-tests.ps1 runs it). Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/crafty/adapters/stack-presets.ps1', 'skills/crafty/adapters/ts-typecheck.ps1', 'skills/crafty/adapters/build-heap.ps1', 'skills/crafty/spec.mjs',
  'skills/crafty/adapters/container-tests.ps1', 'skills/crafty/adapters/runtimes.ps1')   # copied into the test kit
$k = New-TestKit check; $D = Join-Path $k 'skills/crafty/crafty.ps1'
# gate queue (owner 2026-11-19): an agent's build > QA > background; in a class a 20+ min wait first, then fewer recent starts, the shorter build
$go = Invoke-PsTest 'gate-order' @'
. $args[0] *>$null; $gn = Get-Date; $tk = { param($o, $p, $m, $s) [pscustomobject]@{ owner = $o; prio = $p; since = $gn.AddMinutes(-$m).ToString('o'); sec = $s } }
(@(Get-GateOrder @((& $tk bg 2 30 10), (& $tk qa 1 5 60), (& $tk long 0 5 900), (& $tk short 0 2 60), (& $tk old 0 25 900), (& $tk busy 0 6 30)) @{ busy = 3 } $gn) | ForEach-Object owner) -join ','
'@ @($D)
Expect "gate order: class, then aged, fewer recent starts, shorter ($go)" ("$go" -eq 'old,short,long,busy,qa,bg')
# a board message reaches a workflow step between beats: its next gated build prints it once (marked read); supervise sends the
# build-batching rule once an hour per owner
$Bo = Join-Path $k 'skills/bossy/bossy.ps1'
$null = pwsh @np $Bo board join -Agent W9 -Run r9 2>&1   # off the board (a worktree-name owner): no message
$ib = & { . $Bo 6>$null; $n = Get-Date; $r0 = Send-KitBuildsRule 'wt9' 27 8 $n; $r1 = Send-KitBuildsRule 'W9' 27 8 $n; $r2 = Send-KitBuildsRule 'W9' 30 8 $n.AddMinutes(10)
  "$r0|$r1|$r2|$(@(Get-Content (Get-InboxFile 'W9')).Count)|$(@(Read-KitInboxNew 'W9').Count)|$(Test-Path (Get-InboxFile 'wt9'))" }
$gt = @(& { $env:CLAUDE_AGENT = 'W9b'; . $Bo 6>$null; Send-BoardMsg 'supervise' 'W9b' 'batch your fixes' 'rule' 'gate.buildsPerHour'; foreach ($gi in 1, 2) { pwsh @np $D gate -Dir $k -Cmd 'echo built' -WaitMinutes 0 2>&1 }; $env:CLAUDE_AGENT = $null } | Out-String)
Expect "inbox: the rule sent once an hour per owner; the owner's next gated build prints it once ($ib; $(([regex]::Matches($gt, '\[gate\] MESSAGE for W9b')).Count))" ("$ib" -match '^\|sent \d\d:\d\d\|sent \d\d:\d\d\|1\|1\|False$' -and ([regex]::Matches($gt, '\[gate\] MESSAGE for W9b .*batch your fixes')).Count -eq 1)
# retro tidy-6: a ledger entry swept while the build runs (supervise, cleanup) ends quietly, no Get-Content error
$glS = TkPath $k build-gate -Create; $gsO = pwsh @np $D gate -Dir $k -Cmd "pwsh -NoProfile -Command Remove-Item $glS/[0-9]*.json" -WaitMinutes 5 2>&1 | Out-String; $gsC = $LASTEXITCODE
Expect "gate: its swept ledger entry is no error ($gsC $(@($gsO -split "`n" | Select-Object -Last 2) -join ' / '))" ($gsC -eq 0 -and $gsO -notmatch 'Cannot find path|PathNotFound')

# stack presets: detect finds Android Gradle, .NET, Go, Rust, CMake and Make projects (crafty.ps1 Invoke-Stack helpers, as there)
$cases = [ordered]@{ 'android-gradle' = @('build.gradle', 'android { productFlavors { create("store") } }'); dotnet = @('a.csproj', '<Project Sdk="Microsoft.NET.Sdk"></Project>'); go = @('go.mod', 'module x'); rust = @('Cargo.toml', '[package]')
  cmake = @('CMakeLists.txt', 'project(x)'); make = @('Makefile', "test:`n`techo ok") }
$sp = & { . (Lib); . (Join-Path $k 'skills/crafty/adapters/stack-presets.ps1')
  function Wrapper($d, $name, $winExt, $fallback) { $fallback }
  function ReadJson($f) { try { Get-Content -LiteralPath $f -Raw -ErrorAction Stop | ConvertFrom-Json } catch { $null } }
  foreach ($name in $cases.Keys) {
    $stackDir = Join-Path (Kd) "stack-$name"; New-Item -ItemType Directory -Force $stackDir | Out-Null; Set-Content (Join-Path $stackDir $cases[$name][0]) $cases[$name][1]
    if ($name -eq 'android-gradle') { New-Item -ItemType Directory -Force "$stackDir/src/main" | Out-Null; '<manifest/>' | Set-Content "$stackDir/src/main/AndroidManifest.xml" }
    $c = [ordered]@{ compile = $null; test = $null }; $got = & $KitAdapters.stack.presets.detect @{ dir = $stackDir; commands = $c }
    [pscustomobject]@{ name = $name; got = $got; compile = $c.compile; ok = $got -eq $name -and $c.compile -and $c.compile -notmatch '\{sln\}' -and ($name -ne 'android-gradle' -or $c.compile -match 'compileStoreDebugSources') } } }
foreach ($s in $sp) { Expect "$($s.name) -> $($s.got), compile: $($s.compile)" $s.ok }

# build-heap: Gradle gets -Dorg.gradle.jvmargs, Maven MAVEN_OPTS, Node NODE_OPTIONS; a gated build's temp
$bd = Join-Path (Kd) 'b'; New-Item -ItemType Directory -Force $bd | Out-Null
$env:CLAUDE_GATE_KEEP_FREE_GB = '0'; $env:MAVEN_OPTS = '-Xmx1g -Dkeep=1'
$cmds = @('echo gradlew build', 'echo mvn -q test & echo %MAVEN_OPTS%', 'echo jest x & echo %NODE_OPTIONS%', 'echo mvn -q test & echo tmp=%TMP%', 'echo gradlew test & echo tmp=%TMP%', 'echo vitest run y && echo tsc z')
$out = @(foreach ($c in $cmds) { pwsh @np $D gate -Dir $bd -Cmd $c 2>&1 | Out-String })
Remove-Item Env:MAVEN_OPTS; $env:CLAUDE_GATE_KEEP_FREE_GB = '0'   # the harness value
Expect 'gate: jest / vitest get --maxWorkers=2 right after the runner word, not on a later tool (K70g)' ($out[2] -match 'jest --maxWorkers=2 x' -and $out[5] -match 'vitest run --maxWorkers=2 y' -and $out[5] -notmatch 'tsc z --maxWorkers')
Expect 'build-heap: gradle gets -Dorg.gradle.jvmargs' ($out[0] -match 'gradlew "?-Dorg\.gradle\.jvmargs=-Xmx\d+g')
$gw = & { $go0 = $env:GRADLE_OPTS; try { foreach ($gwv in '', '2') { $env:GRADLE_OPTS = $null; $env:KIT_PARAM_GATE_GRADLEWORKERS = $(if ($gwv) { $gwv } else { $null }); . (Join-Path $k 'skills/crafty/lib.ps1'); $null = Get-GateHeap 'gradle' @() 0 0; $env:GRADLE_OPTS } } finally { $env:GRADLE_OPTS = $go0; Remove-Item Env:KIT_PARAM_GATE_GRADLEWORKERS -ErrorAction SilentlyContinue } }
Expect "build-heap: gradle workers from gate.gradleWorkers (default 4) ($($gw -join ' | '))" (($gw -join '|') -eq '-Dorg.gradle.workers.max=4|-Dorg.gradle.workers.max=2')
# GB defaults sized for 64 GB scale down with RAM (rounded up to 8 GB); a pin stays as set
$rs = Invoke-PsTest 'ram-scale' @'
. $args[0]; $ErrorActionPreference = 'Stop'
foreach ($ramGB in 63.4, 16, 6) { $script:GateRamScale = $null; function Get-SysMem { [pscustomobject]@{ TotalGB = $ramGB } }
  "${ramGB}:$(Get-GateKindGB 'android-build')/$((Get-GateHeap 'gradle' @() 0 0).heap)/$((Get-GateHeap 'maven' @() 0 0).heap)" }
$env:KIT_PARAM_GATE_KINDGB_ANDROID_BUILD = '9'; "pin:$(Get-GateKindGB 'android-build')"
'@ @((Join-Path $k 'skills/crafty/lib.ps1'))
# repos[].hooksPath: a fresh worktree gets <hooksPath>/_ (default .husky), never another tool's folder
$hk = Invoke-PsTest 'hooks-dir' @'
. $args[0] 6>$null; $ErrorActionPreference = 'Stop'; $hsrc = Join-Path $args[1] 'hsrc'
foreach ($hdn in '.husky', '.githooks') { New-Item -ItemType Directory -Force (Join-Path $hsrc "$hdn/_") | Out-Null; Set-Content (Join-Path $hsrc "$hdn/_/h") 'x' }
foreach ($hcase in @(@{ n = 'def'; rc = $null }, @{ n = 'own'; rc = [pscustomobject]@{ hooksPath = '.githooks' } })) {
  $hdst = Join-Path $args[1] "hdst-$($hcase.n)"; New-Item -ItemType Directory -Force $hdst | Out-Null; $hdir = Get-WtHooksDir $hcase.rc; Copy-HookDirs $hdst @($hsrc) $hdir
  "$($hcase.n):$hdir|$(Test-Path (Join-Path $hdst '.husky/_/h'))|$(Test-Path (Join-Path $hdst '.githooks/_/h'))" }
'@ @((Join-Path $k 'skills/crafty/lib.ps1'), (Kd))
Expect "wt hooks: default .husky/_ copied; repos[].hooksPath .githooks copies only its own ($($hk -join ' | '))" ((@($hk -match '^(def|own):') -join '|') -eq 'def:.husky|True|False|own:.githooks|False|True')
Expect "build-heap: kindGB and heap defaults scale with RAM (64 GB as is; 16 GB a quarter; 8 GB floor), a pin unscaled ($($rs -join ' | '))" (($rs -join '|') -eq '63.4:7/12/8|16:1.75/3/2|6:0.875/1.5/1|pin:9')
if ($IsWindows) {
  Expect 'build-heap: maven gets -Xmx in MAVEN_OPTS, its own -D kept, the old -Xmx gone' ($out[1] -match '-Dkeep=1 -Xmx\d+g' -and $out[1] -notmatch '-Xmx1g')
  Expect 'build-heap: node gets --max-old-space-size' ($out[2] -match '--max-old-space-size=\d+')
  $kt = TkPath $k tmp; Expect "build-heap: a gated build's temp is <runtime>/tmp/build/<checkout>, gradle keeps the OS temp (its daemon)" (
    $out[3] -match "tmp=$([regex]::Escape($kt))[\\/]build[\\/]kit-test-check-\d+-b\s" -and $out[4] -match 'tmp=' -and $out[4] -notmatch [regex]::Escape($kt))
}

# e2e runners (vocab.json testRunners): a bare playwright suite is refused like a bare cypress run; its package names the e2e step
$pwg = pwsh @np $D gate -Dir $an -Cmd 'npx playwright test' 2>&1 | Out-String; $pwc = $LASTEXITCODE
$pwDir = Join-Path (Kd) 'pw'; New-Item -ItemType Directory -Force $pwDir | Out-Null; '{ "devDependencies": { "@playwright/test": "1" } }' | Set-Content "$pwDir/package.json"
$pwe = "$((pwsh @np $D stack -Dir $pwDir -Json | ConvertFrom-Json).commands.e2e)"
Expect "e2e runners: bare playwright test refused (exit $pwc); @playwright/test -> its e2e step ($pwe)" ($pwc -eq 2 -and $pwg -match 'runs the whole e2e suite' -and $pwe -eq 'npx playwright test {specs}')

# digest (owner 2026-11-22: 60 agents pasted whole logs): a 200-line failing run prints its failure line (+2 after), the last 10 and
# the log path, never line 50; a passing run the last 10; a short run whole
$dg = Join-Path (Kd) 'digest-repo'; New-Item -ItemType Directory -Force $dg | Out-Null; '<project></project>' | Set-Content "$dg/pom.xml"
'param($n, $rc) 1..$n | ForEach-Object { if ($_ -eq 100) { "ERROR boom in Foo" } else { "noise $_" } }; exit $rc' | Set-Content "$dg/gen.ps1"
$dgr = foreach ($c in @(@('fail', 200, 1), @('pass', 200, 0), @('short', 5, 0))) {
  "{ ""stack"": ""java-maven"", ""commands"": { ""test"": ""pwsh -NoProfile -File gen.ps1 $($c[1]) $($c[2]) {tests}"" } }" | Set-Content "$dg/.claude-stack.json"
  $o = pwsh @np $D check -Dir $dg -Step test -Tests DigestTest -Force 2>&1 | Out-String
  "$($c[0]):$LASTEXITCODE,$($o -match 'ERROR boom in Foo'),$($o -match 'noise 101\b'),$($o -match 'noise [15]0\b'),$($o -match 'noise (200|5)\b'),$($o -match 'the full log: \S+\.log')" }
Expect "check digest: failure line + 2 after, the last 10, the log path; a pass only the tail; a short run whole ($($dgr -join ' '))" (($dgr -join ' ') -eq 'fail:1,True,True,False,True,True pass:0,False,False,False,True,True short:0,False,False,False,True,False')
'"x" * 900; ("y" * 300) + " AssertionError: b"; "tail-ok"; exit 1' | Set-Content "$dg/gen3.ps1"; '{ "stack": "java-maven", "commands": { "test": "pwsh -NoProfile -File gen3.ps1 {tests}" } }' | Set-Content "$dg/.claude-stack.json"
$lo = pwsh @np $D check -Dir $dg -Step test -Tests DigestTest -Force 2>&1 | Out-String; $loX = @($lo -split "`r?`n" | Where-Object { $_ -match '^x{20}' })
Expect "check digest (ACT 2026-11-25): a line cut to 200 + …, a marker past it found ($(@($loX | ForEach-Object Length) -join ','))" ($loX.Count -eq 1 -and $loX[0].Length -eq 202 -and $loX[0].EndsWith(' …') -and $lo -match 'tail-ok' -and $lo -match '\[gate\] first failures:\s+y{20}')
# first failures last (agents | tail -N): compile errors before test failures; zero counts and warnings are no failure
@'
1..40 | ForEach-Object { "[WARNING] deprecated API: errors may fail $_" }; '[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0'
'[ERROR]   FooTest.bar:42 expected: <1> but was: <2>'; '[ERROR] Tests run: 5, Failures: 1, Errors: 0, Skipped: 0'; 1..30 | ForEach-Object { "noise $_" }
'[ERROR] /w/src/main/java/a/Foo.java:[12,5] cannot find symbol'; 'BUILD FAILURE'; exit 1
'@ | Set-Content "$dg/gen2.ps1"
'{ "stack": "java-maven", "commands": { "test": "pwsh -NoProfile -File gen2.ps1 {tests}" } }' | Set-Content "$dg/.claude-stack.json"
$ff = @((pwsh @np $D check -Dir $dg -Step test -Tests DigestTest -Force 2>&1 | Out-String).Trim() -split "`r?`n"); $fi = [array]::IndexOf($ff, '[gate] first failures:')
Expect "check digest: first failures last, compile error first, no zero counts or warnings ($fi $($ff[$fi + 1]))" ($fi -gt 0 -and $ff[$fi + 1] -match 'Foo\.java:\[12,5\] cannot find symbol' -and $ff[$fi + 2] -match 'FooTest\.bar:42' -and $ff[$fi + 3] -match 'Failures: 1' -and -not @($ff | Select-Object -Skip $fi | Where-Object { $_ -match 'Failures: 0|WARNING' }).Count -and $ff[-1] -match 'FAILED \(exit 1\)')
# Invoke-KitVerb (moved here for the per-file test caps)
$dashRun = pwsh -NoProfile -Command ". '$(Lib)'; function Invoke-M { param([string]`$Run, [string]`$Message) ""`$Run|`$Message"" }; Invoke-KitVerb Invoke-M @('-Run', '-hm-1121', '-Message', 'm'); Invoke-KitVerb Invoke-M @('-Run', '-Mess', 'x')"
$dashTypo = pwsh -NoProfile -Command ". '$(Lib)'; function Invoke-M { param([string]`$Run) `$Run }; Invoke-KitVerb Invoke-M @('-Run', '-Agnet', 'x')" 2>&1 | Out-String; $dashRc = $LASTEXITCODE
Expect "Invoke-KitVerb: a dash-leading value naming no parameter is the value; a parameter name stays one; a typo exits 2 ($($dashRun -join ' / ') | $dashRc)" (($dashRun -join ' / ') -eq '-hm-1121|m / |x' -and $dashRc -eq 2 -and $dashTypo -match 'unknown or ambiguous parameter -Agnet')
Remove-TestKit $k
Complete-Tests
