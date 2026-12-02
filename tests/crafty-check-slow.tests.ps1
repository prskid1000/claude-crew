#Requires -Version 7
<#
crafty-check-slow.tests.ps1: the slow or rare cases of crafty-check: ts-typecheck baseline, spec.mjs, long-name source keys, Maven / Android presets, the container engine, e2e spec picking, lane ports, the Maven reactor; the check digest and python stale-env (real check runs).
Usage: pwsh -NoProfile -File <kit>/tests/crafty-check-slow.tests.ps1 (or tests/kit-tests.ps1 -Area crafty-check-slow). Extended set: runs in the full run and when its own files change.
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/crafty/adapters/stack-presets.ps1', 'skills/crafty/adapters/ts-typecheck.ps1', 'skills/crafty/adapters/build-heap.ps1', 'skills/crafty/spec.mjs',
  'skills/crafty/adapters/container-tests.ps1', 'skills/crafty/adapters/runtimes.ps1')   # copied into the test kit
$k = New-TestKit check; $D = Join-Path $k 'skills/crafty/crafty.ps1'
# ts-typecheck: a huge tsc baseline is UNRUN, an error in a changed file fails
$ud = Join-Path (Kd) 'ts-repo'; New-Item -ItemType Directory -Force "$ud/src" | Out-Null
'{ "name": "x" }' | Set-Content "$ud/package.json"; '{ "stack": "custom", "commands": { "typecheck": "node tsc.js" } }' | Set-Content "$ud/.claude-stack.json"
'for (let i = 0; i < 250; i++) console.log(`src/old${i}.ts(1,1): error TS2322: x`); if (require("fs").existsSync("src/new.ts")) console.log("src/new.ts(2,3): error TS2304: y"); process.exit(2)' | Set-Content "$ud/tsc.js"
git -C $ud init -q; git -C $ud add -A; git -C $ud -c user.name=t -c user.email=t@t commit -q -m init
$out = pwsh @np $D check -Dir $ud -Step typecheck 2>&1 | Out-String; $c1 = $LASTEXITCODE
'let a = b' | Set-Content "$ud/src/new.ts"
$out2 = pwsh @np $D check -Dir $ud -Step typecheck 2>&1 | Out-String; $c2 = $LASTEXITCODE
Expect "ts-typecheck: > 200 baseline errors = UNRUN, exit 5 ($c1)" ($c1 -eq 5 -and $out -match 'UNRUN' -and $out -match 'BASELINE: 250 errors')
Expect "ts-typecheck: an error in a changed file fails, the baseline does not ($c2)" ($c2 -eq 1 -and $out2 -match 'src/new\.ts\(2,3\)' -and $out2 -match '1 errors in your changed files')

# spec.mjs: without the project's esbuild it exits 2 and says why; --help prints its header
$spec = Join-Path $k 'skills/crafty/spec.mjs'; $proj = Join-Path (Kd) 'node-spec'
New-Item -ItemType Directory -Force (Join-Path $proj 'src') | Out-Null
'{ "name": "p", "devDependencies": { "typescript": "5" } }' | Set-Content (Join-Path $proj 'package.json')
'{ "compilerOptions": {} }' | Set-Content (Join-Path $proj 'tsconfig.json')
"describe('a', () => it('b', () => expect(1).toBe(1)))" | Set-Content (Join-Path $proj 'src/a.spec.ts')
$out = node $spec --dir $proj a.spec 2>&1 | Out-String
Expect 'spec.mjs: no esbuild -> exit 2 with the reason' ($LASTEXITCODE -eq 2 -and $out -match 'no esbuild')
$spSrc = Get-Content -Raw $spec   # bundles run from memory (2.5 GB a day written, tracer 2026-12-02)
Expect 'spec.mjs: a bundle is compiled in memory, never written' ($spSrc.Contains('m._compile(code, out)') -and $spSrc -notmatch 'writeFileSync|mkdirSync' -and -not (Test-Path (Join-Path (TkPath $k cache) 'node-spec')))
# tests.specTimeoutMs: a kit.local.json pin wins over the registry default (5000), KIT_PARAM_ over both
$spK = Join-Path (Kd) 'spk'; New-Item -ItemType Directory -Force "$spK/skills/crafty", "$spK/skills/bossy" | Out-Null; & $J @{ params = @{ 'tests.specTimeoutMs' = 'config default=5000 unit=ms' } } "$spK/skills/bossy/params.registry.json"
$spJ = Join-Path (Kd) 'spk.mjs'; [IO.File]::WriteAllText($spJ, @'
import fs from 'node:fs'
const src = fs.readFileSync(process.argv[2], 'utf8'), KIT = process.argv[3]
const { kitParam } = await import(new URL('kit-config.mjs', 'file:///' + process.argv[2].replace(/\\/g, '/')).href)   // spec.mjs reads it from there
if (!src.includes("kitParam(KIT, 'tests.specTimeoutMs')")) throw new Error('spec.mjs no longer reads tests.specTimeoutMs through kitParam')
console.log(kitParam(KIT, 'tests.specTimeoutMs'))
'@)
$spD = node $spJ $spec $spK; & $J @{ tests = @{ specTimeoutMs = 20000 } } "$spK/skills/crafty/kit.local.json"; $spP = node $spJ $spec $spK
$env:KIT_PARAM_TESTS_SPECTIMEOUTMS = '7000'; $spE = node $spJ $spec $spK; $env:KIT_PARAM_TESTS_SPECTIMEOUTMS = $null
Expect "spec.mjs tests.specTimeoutMs: registry default, kit.local.json pin, KIT_PARAM_ env ($spD $spP $spE)" ("$spD|$spP|$spE" -eq '5000|20000|7000')

# a Spring Boot Maven module's check build skips the repackage (no fat jar a lane never stages); a plain one keeps package
$sb = Join-Path (Kd) 'sb'; $pl = Join-Path (Kd) 'plain'; New-Item -ItemType Directory -Force $sb, $pl | Out-Null
'<project><parent><artifactId>spring-boot-starter-parent</artifactId></parent></project>' | Set-Content "$sb/pom.xml"; '<project/>' | Set-Content "$pl/pom.xml"
$bs = (pwsh @np $D stack -Dir $sb -Json | ConvertFrom-Json).commands.build; $bpj = pwsh @np $D stack -Dir $pl -Json | ConvertFrom-Json; $bp = $bpj.commands.build
Expect "stack: the core preset names Maven; Spring Boot check build skips the repackage, a plain one does not; no -o unless build.mavenOffline ($bs | $bp)" ($bs -match 'package -DskipTests -Dspring-boot\.repackage\.skip=true$' -and $bp -match 'package -DskipTests$' -and $bpj.stack -eq 'java-maven' -and $bp -notmatch ' -o ')
# an Android Gradle module with root node tooling: the core preset leaves it to the Android preset (no node fall-through)
$an = Join-Path (Kd) 'and-rn'; New-Item -ItemType Directory -Force "$an/src/main" | Out-Null; 'android { }' | Set-Content "$an/build.gradle"; '<manifest/>' | Set-Content "$an/src/main/AndroidManifest.xml"; '{ "name": "x" }' | Set-Content "$an/package.json"
$ans = "$((pwsh @np $D stack -Dir $an -Json | ConvertFrom-Json).stack)"
Expect "stack: Android Gradle + a root package.json = android-gradle, not node ($ans)" ($ans -eq 'android-gradle')
# container-tests: no answering engine -> exit 4; a configured runtimes.docker is leased (started when down)
$jd = Join-Path (Kd) 'jvm-repo'; $bin = Join-Path (Kd) 'bin'; New-Item -ItemType Directory -Force $jd, $bin | Out-Null
'<project><dependency>org.testcontainers</dependency></project>' | Set-Content "$jd/pom.xml"; '{ "stack": "java-maven", "commands": { "test": "echo {tests}" } }' | Set-Content "$jd/.claude-stack.json"
if ($IsWindows) { '@exit /b 1' | Set-Content "$bin/docker.cmd"; '@exit /b 1' | Set-Content "$bin/podman.cmd" } else { foreach ($x in 'docker', 'podman') { "#!/bin/sh`nexit 1" | Set-Content "$bin/$x"; chmod +x "$bin/$x" } }
$path0 = $env:PATH; $env:PATH = "$bin$([IO.Path]::PathSeparator)$env:PATH"
$out = pwsh @np $D check -Dir $jd -Step test -Tests OrderIT 2>&1 | Out-String; $c1 = $LASTEXITCODE
$out2 = pwsh @np $D check -Dir $jd -Step test -Tests OrderTest 2>&1 | Out-String; $c2 = $LASTEXITCODE
$kl = Join-Path $k 'skills/crafty/kit.local.json'; $fl = Join-Path (Kd) 'eng.up'; & $J @{ runtimes = @{ docker = @{ isUp = "if (Test-Path '$fl') { 'up' }"; up = "New-Item -Force '$fl' | Out-Null" } } } $kl
$out3 = pwsh @np $D check -Dir $jd -Step test -Tests OrderIT 2>&1 | Out-String; $c3 = $LASTEXITCODE; $ls = pwsh @np $D runtime status -Name docker -Json | Out-String | ConvertFrom-Json; Remove-Item $kl
$env:PATH = $path0
Expect "container-tests: an IT test with no answering engine exits 4 ($c1)" ($c1 -eq 4 -and $out -match 'need a container engine')
Expect "container-tests: a plain unit test runs ($c2)" ($c2 -eq 0 -and $out2 -notmatch 'container engine')
Expect "container-tests: a configured engine that is down is leased and started for an IT test, a failing docker info aside ($c3)" ($c3 -eq 0 -and $out3 -match 'runtime docker: started by the kit' -and $ls[0].leases[0].agent -and $ls[0].startedByKit)
# e2e (from guard.tests: its cap): the changed specs, else the diff's specs (map, folder, name, imports, visits), none = NOT_TESTED, the whole suite only with -AllTests (logged)
$er = Join-Path (Kd) 'e2e-repo'; $ef = @{ 'cypress/e2e/02-orders/01.create.cy.ts' = 'x'; 'cypress/e2e/misc.cy.ts' = "import { a } from '../../src/app/orders/list.component'`nimport d from '../fixtures/d.json'"; 'cypress/fixtures/d.json' = '1'; 'cypress/e2e/pay.cy.ts' = 'x'; 'cypress/e2e/n.cy.ts.snap' = 'x'; 'src/app/pay/components/row/row.ts' = 'a'
  'cypress/e2e/nav.cy.ts' = "cy.visit('/orders?x=1')"; 'cypress/e2e/users.cy.ts' = "cy.visit('/users')"; 'cypress/e2e/invoices/a.cy.ts' = 'x'; 'src/app/orders/list.component.ts' = 'a'; 'src/billing/rate.ts' = 'a' }
foreach ($p in $ef.Keys) { New-Item -Force "$er/$p" -Value $ef[$p] | Out-Null }; '{ "commands": { "e2e": "node -e 0 cypress run --spec \"{specs}\"" }, "stack": "custom" }' | Set-Content "$er/.claude-stack.json"; Save-GitRepo $er i
& $J @{ tests = @{ e2e = @{ map = @(@{ paths = @('src/billing/**'); specs = @('cypress/e2e/invoices/**') }) } } } $kl
$e2 = { param($f, [string[]]$x = @()) git -C $er checkout -q -- .; foreach ($p in @($f)) { Add-Content "$er/$p" 'b' }; Invoke-TestScript $D check -Dir $er -Step e2e @x }
$cy = Join-Path (Kd) 'cy'; $null = mkdir -Force $cy; '{ "devDependencies": { "cypress": "13" } }' | Set-Content "$cy/package.json"; $cs = pwsh @np $D stack -Dir $cy 2>&1 | Out-String
Expect-Cases @(
  , @('check -Step e2e: the map picks its specs', { & $e2 'src/billing/rate.ts' '-Show' }, { param($r) $r.code -eq 0 -and $r.out -match 'invoices/a\.cy\.ts <- map src/billing/\*\*' -and $r.out -match '--spec "cypress/e2e/invoices/a\.cy\.ts"' -and $r.out -notmatch 'orders' })
  , @('check -Step e2e: unmapped -> folder, imports, visits; unrelated specs left out', { & $e2 'src/app/orders/list.component.ts' '-Show' },
      { param($r) $r.out -match '02-orders/01\.create\.cy\.ts <- folder orders' -and $r.out -match 'misc\.cy\.ts <- imports src/app/orders/list\.component\.ts' -and $r.out -match 'nav\.cy\.ts <- visits /orders\?x=1' -and $r.out -notmatch 'users\.cy|invoices' })
  , @('check -Step e2e: nested file -> its nearest named folder; a changed JSON a spec imports; a .snap is no spec', { & $e2 @('src/app/pay/components/row/row.ts', 'cypress/fixtures/d.json') '-Show' }, { param($r) $r.out -match 'pay\.cy\.ts <- folder pay' -and $r.out -match 'misc\.cy\.ts <- imports cypress/fixtures/d\.json' -and $r.out -match '\(of 6\)' })
  , @('check -Step e2e: changed specs only, related ones left out (named)', { & $e2 @('src/billing/rate.ts', 'cypress/e2e/pay.cy.ts') '-Show' }, { param($r) $r.out -match 'the 1 changed spec\(s\) only; 1 related' -and $r.out -match '--spec "cypress/e2e/pay\.cy\.ts"' -and $r.out -notmatch 'invoices/a' })
  , @('check -Step e2e: a changed fixture keeps its related specs next to a changed spec', { & $e2 @('cypress/fixtures/d.json', 'cypress/e2e/pay.cy.ts') '-Show' }, { param($r) $r.out -match 'misc\.cy\.ts <- imports' -and $r.out -notmatch 'changed spec\(s\) only' })
  , @('check -Step e2e: no related spec = NOT_TESTED (exit 5), nothing runs', { & $e2 'README.md' }, { param($r) $r.code -eq 5 -and $r.out -match 'e2e NOT_TESTED: no spec relates to the 1 changed file' -and $r.out -notmatch 'gate' })
  # bare -Tests names (2026-11-26: queued 26 min, then cypress found no spec): a name or dir/name -> its spec path; unknown: refused before the gate
  , @('check -Step e2e -Tests bare names: pay, invoices/a -> their paths', { & $e2 'README.md' @('-Tests', 'pay,invoices/a', '-Show') }, { param($r) $r.code -eq 0 -and $r.out -match '--spec "[^"]*cypress/e2e/pay\.cy\.ts' -and $r.out -match 'invoices/a\.cy\.ts <- named \(-Tests invoices/a\)' })
  , @('check -Step e2e -Tests unknown name: refused (exit 2), nothing queued', { & $e2 'README.md' @('-Tests', 'nosuchspec') }, { param($r) $r.code -eq 2 -and $r.out -match 'e2e refused: -Tests nosuchspec: no such spec' -and $r.out -notmatch 'gate' })
  , @('check -Step e2e -AllTests: the whole suite, logged; gate refuses a bare suite; cypress dep = e2e step', { $a = & $e2 'src/billing/rate.ts' '-AllTests'; $g = Invoke-TestScript $D gate -Dir $er -Cmd 'npx cypress run'; $a.out += "|$($g.code)|$(pwsh -NoProfile -Command ". '$(Lib)'; @(Read-KitLog builds | Where-Object event -eq e2e-all).Count")"; $a },
      { param($r) $r.code -eq 0 -and $r.out -match 'WHOLE suite' -and $r.out -match '\|2\|1' -and $cs -match 'e2e\s+npx cypress run --spec "\{specs\}"' })
)
& $J @{ tests = @{ e2e = @{ run = @(@{ dir = ''; cmd = 'x -r0 --spec "{specs}"'; env = @{ CY_L = '1' }; split = 'folder' }) } } } $kl
$er2 = "$((& $e2 'src/app/orders/list.component.ts' '-Show').out)|$((& $e2 'README.md' @('-AllTests', '-Show')).out)"
Expect 'check -Step e2e: tests.e2e.run = cmd + env, one run per spec folder; -AllTests: a folder glob each' ($er2 -match 'env: CY_L=1' -and $er2 -match 'e2e : x -r0 --spec "cypress/e2e/02-orders/01\.create\.cy\.ts"' -and
  $er2 -match '"cypress/e2e/(misc|nav)\.cy\.ts,cypress/e2e/(misc|nav)\.cy\.ts"' -and $er2 -match '"cypress/e2e/invoices/\*\.cy\.\*"' -and @([regex]::Matches($er2, 'e2e : ')).Count -eq 5)
# the run's lane (retro 2026-11-25: specs hit lane 1 :8443 while the branch was live on lane 2): the lane holding the branch's layer, its ports in cmd + env; -Lane names one
$elE = Join-Path $k 'skills/envy/envy.ps1'; New-Item -ItemType Directory -Force (Split-Path $elE) | Out-Null   # a stub of envy.ps1 envs -Json (env, group, lane, ports)
"'[{`"env`":`"shop`",`"group`":`"shop`",`"lane`":1,`"ports`":{`"web`":4200,`"api`":8443}},{`"env`":`"shop2`",`"group`":`"shop`",`"lane`":2,`"ports`":{`"web`":4300,`"api`":8543}}]'" | Set-Content $elE
& $J @{ tests = @{ e2e = @{ run = @(@{ dir = ''; cmd = 'x --grep t:4200 --config baseUrl=http://127.0.0.1:4200 --spec "{specs}"'; env = @{ CY_API = 'http://127.0.0.1:{port:api}' } }) } } } $kl
$elS = Join-Path (TkPath $k localenv -Create) 'shop2.json'; & $J @{ release = @{ repos = @{ web = @{ layers = @(@{ branch = "$(git -C $er branch --show-current)"; agent = 'a1' }) } } } } $elS
$el = (& $e2 'src/app/orders/list.component.ts' '-Show').out; $elN = (& $e2 'src/app/orders/list.component.ts' @('-Show', '-Lane', 'shop')).out
Expect "check -Step e2e: the branch's lane ports in cmd + env; -Lane shop = lane 1 ($(($el -split "`n" | Where-Object { $_ -match 'lane|e2e (env|:)' }) -join ' / '))" ($el -match 'lane shop2 \(holds .+\): its ports in the recipe' -and $el -match 'baseUrl=http://127\.0\.0\.1:4300 ' -and $el -match '--grep t:4200 ' -and $el -match 'CY_API=http://127\.0\.0\.1:8543' -and $elN -match 'baseUrl=http://127\.0\.0\.1:4200 ' -and $elN -match 'CY_API=http://127\.0\.0\.1:8443')
Remove-Item $elS, $elE
Remove-Item $kl
# a Maven test step builds the reactor modules it depends on (transitively) whose sources are newer than their local-repo artefact,
# and those between, in one reactor with the tests (retro: stale sibling jar); never installs into the shared local repository
$rx = Invoke-PsTest 'reactor-deps' @'
$r = Join-Path $args[1] 'reactor'; $repo = Join-Path $args[1] 'm2'; $env:MAVEN_REPO_LOCAL = $repo
$pom = { param($d, $a, $deps, $mods) New-Item -ItemType Directory -Force "$d/src/main" | Out-Null; 'x' | Set-Content "$d/src/main/X.java"
  "<project><groupId>org.example</groupId><artifactId>$a</artifactId><version>1.0</version>$(if ($mods) { "<modules>$(-join ($mods | ForEach-Object { "<module>$_</module>" }))</modules>" })<dependencies>$(-join ($deps | ForEach-Object { "<dependency><groupId>`${project.groupId}</groupId><artifactId>$_</artifactId></dependency>" }))</dependencies></project>" | Set-Content "$d/pom.xml" }
& $pom $r 'root' @() @('core', 'mid', 'app', 'other'); & $pom "$r/core" 'core' @() @(); & $pom "$r/mid" 'mid' @('core') @(); & $pom "$r/app" 'app' @('mid') @(); & $pom "$r/other" 'other' @() @()
New-Item -ItemType Directory -Force "$repo/org/example/mid/1.0" | Out-Null; 'j' | Set-Content "$repo/org/example/mid/1.0/mid-1.0.jar"   # mid fresh, core missing
$script:calls = @(); $KitCmd = @{ dev = 'fake' }; function fake { $script:calls += , @($args); $global:LASTEXITCODE = 0 }; function Get-CheckLog { 'log' }
. $args[0]; $st = @{ dir = "$r/app"; commands = @{ test = 'mvn test' } }; $Show = $false
$m2Before = @(Get-ChildItem -LiteralPath $repo -Recurse -File | ForEach-Object { "$($_.FullName)|$($_.LastWriteTimeUtc.Ticks)" }) -join ';'
$fl = Add-KitReactorTestFlags 'mvn -q test -Dtest=AppTest' 6>$null; $agg = Join-Path $r 'target/crafty-reactor-app.xml'
$m2After = @(Get-ChildItem -LiteralPath $repo -Recurse -File | ForEach-Object { "$($_.FullName)|$($_.LastWriteTimeUtc.Ticks)" }) -join ';'
"first:$fl|agg:$(if (Test-Path -LiteralPath $agg) { Get-Content -LiteralPath $agg -Raw })|m2:$($m2Before -eq $m2After)|gate:$($script:calls.Count)"
"ownpl:[$(@(Add-KitReactorTestFlags 'mvn test -pl app' 6>&1) -join ' / ')]"
"all:[$(@(Add-KitReactorTestFlags 'mvn test' 6>&1) -join ' / ')]"
$Show = $true; "show:[$(Add-KitReactorTestFlags 'mvn test' 6>$null)]"; $Show = $false; "gradle:[$(Add-KitReactorTestFlags './gradlew test' 6>$null)]"
New-Item -ItemType Directory -Force "$repo/org/example/core/1.0" | Out-Null; 'j' | Set-Content "$repo/org/example/core/1.0/core-1.0.jar"
"fresh:[$(Add-KitReactorTestFlags 'mvn test' 6>$null)]"
'@ @((Join-Path $k 'skills/crafty/adapters/container-tests.ps1'), (Kd))
$rxAgg = '<modules><module>../app</module><module>../core</module><module>../mid</module></modules>'
Expect "check -Step test (maven): a missing reactor dep (core) and the module between (mid), not an unrelated one, join the test run's reactor (-f <aggregator> -pl :app -am); the local repository and the gate untouched; no filter: their suites run, said; an own -pl: warned, unchanged; -Show, Gradle or fresh jars: unchanged ($rx)" (
  "$rx" -match 'first:mvn -f "\S*crafty-reactor-app\.xml" -pl :app -am -Dsurefire\.failIfNoSpecifiedTests=false -Dit\.failIfNoSpecifiedTests=false -q test -Dtest=AppTest\|' -and "$rx".Contains($rxAgg) -and "$rx" -notmatch 'other' -and
  "$rx" -match 'm2:True\|gate:0' -and "$rx" -match 'ownpl:\[\[check\] [^\]]*artefact: core; [^\]]*own -pl / -f, so the tests see the stale local-repo jars[^\]]* / mvn test -pl app\]' -and
  "$rx" -match 'all:\[\[check\] [^\]]*no test filter: their own suites run too / mvn -f ' -and "$rx" -match 'show:\[mvn test\]' -and "$rx" -match 'gradle:\[\./gradlew test\]' -and "$rx" -match 'fresh:\[mvn test\]')
$cfx = Get-Content (Join-Path $PSScriptRoot '../skills/crafty/crafty.ps1') -Raw
Expect 'check: crafty.ps1 adds the reactor flags to every Maven step but lint (compile too: a stale in-repo dep jar broke devy builds)' ($cfx -match "if \(\`$s -ne 'lint' -and \(Get-Command Add-KitReactorTestFlags[^
]*\{ \`$cmd = Add-KitReactorTestFlags \`$cmd \}" -and $cfx -notmatch 'exit \$rc \}; \$cmd = Add-KitReactorTestFlags')
# check stamps: a step that passed on the same sources with the same command is not rerun; a doc edit keeps the stamp, a
# source edit, other tests, -Force or a failed run rerun it
$sd = Join-Path (Kd) 'stamp-repo'; $cnt = Join-Path (Kd) 'stamp-count.js'; $runs = Join-Path (Kd) 'stamp-runs.txt'; $failFlag = Join-Path (Kd) 'stamp-fail.flag'
New-Item -ItemType Directory -Force "$sd/src" | Out-Null; 'a' | Set-Content "$sd/src/a.txt"; 'doc' | Set-Content "$sd/README.md"
"const fs = require('fs'); fs.appendFileSync(String.raw``$runs``, 'x'); process.exit(fs.existsSync(String.raw``$failFlag``) ? 1 : 0)" | Set-Content $cnt
(@{ stack = 'custom'; commands = @{ test = "node `"$cnt`" {tests}" } } | ConvertTo-Json) | Set-Content "$sd/.claude-stack.json"
git -C $sd init -q; git -C $sd add -A; git -C $sd -c user.name=t -c user.email=t@t commit -q -m init
$stampRun = { param([string[]]$More) $o = pwsh @np $D check -Dir $sd -Step test @More 2>&1 | Out-String; "${LASTEXITCODE}:$((Get-Content $runs -Raw -ErrorAction SilentlyContinue).Length):$([int]($o -match 'not rerun'))" }
$sr = @(& $stampRun '-Tests', 'A'; & $stampRun '-Tests', 'A'; ('doc 2' | Set-Content "$sd/README.md"); & $stampRun '-Tests', 'A'; & $stampRun '-Tests', 'A', '-Force'
  ('b' | Set-Content "$sd/src/b.txt"); & $stampRun '-Tests', 'A'; & $stampRun '-Tests', 'B'; (New-Item -Force $failFlag | Out-Null); ('c' | Set-Content "$sd/src/a.txt"); & $stampRun '-Tests', 'A'; & $stampRun '-Tests', 'A'; & $stampRun '-Tests', 'A', '-Force')
Expect "check stamps: rerun skipped on the same sources, doc edit kept, -Force / source edit / other tests rerun; a failure on unchanged sources refused with its exit until -Force ($($sr -join ' '))" (
  ($sr -join ' ') -eq '0:1:0 0:1:1 0:1:1 0:2:0 0:3:0 0:4:0 1:5:0 1:5:1 1:6:0')
# tests.ciRuns (owner 2026-11-25: time to promoted): a module whose MR pipeline runs the full build + suite skips them locally
# (exit 0, says why); named / touched tests, -Force and a module CI does not cover run
$cid = Join-Path (Kd) 'ci-repo'; $cim = Join-Path $cid 'mod'; $cin = Join-Path $cid 'own'; $ciRuns = Join-Path (Kd) 'ci-runs.txt'; $ciCnt = Join-Path (Kd) 'ci-count.js'
"require('fs').appendFileSync(String.raw``$ciRuns``, 'x')" | Set-Content $ciCnt
foreach ($m in $cim, $cin) { New-Item -ItemType Directory -Force $m | Out-Null; (@{ stack = 'custom'; commands = @{ test = "node `"$ciCnt`" {tests}"; build = "node `"$ciCnt`"" } } | ConvertTo-Json) | Set-Content "$m/.claude-stack.json" }
git -C $cid init -q; git -C $cid add -A; git -C $cid -c user.name=t -c user.email=t@t commit -q -m init
$ciCf = Join-Path $k 'skills/crafty/kit.local.json'; $ciWas = Get-Content $ciCf -Raw -ErrorAction SilentlyContinue; $ciObj = if ($ciWas) { $ciWas | ConvertFrom-Json -AsHashtable } else { @{} }
$ciObj.tests = @{ ciRuns = @('ci-repo/mod') }; & $J $ciObj $ciCf 8
$ciRun = { param([string]$Dir, [string[]]$More) $o = pwsh @np $D check -Dir $Dir @More 2>&1 | Out-String; "${LASTEXITCODE}:$("$(Get-Content $ciRuns -Raw -ErrorAction SilentlyContinue)".Trim().Length):$([int]($o -match 'left to CI'))" }
$ci = @(& $ciRun $cim '-Step', 'test', '-AllTests'; & $ciRun $cim '-Step', 'build'; & $ciRun $cim '-Step', 'test', '-Tests', 'A'; & $ciRun $cim '-Step', 'build', '-Force'; & $ciRun $cin '-Step', 'build'; & $ciRun $cim '-Step', 'test', '-AllTests', '-Touched')
if ($ciWas) { Set-Content $ciCf $ciWas -NoNewline } else { Remove-Item $ciCf }
Expect "check: tests.ciRuns skips the full suite and build of a module CI covers; named tests, -Force and other modules run ($($ci -join ' '))" (($ci -join ' ') -eq '0:0:1 0:0:1 0:1:0 0:2:0 0:3:0 1:3:0')
# source key: 400 untracked long names (past the Windows command line) still hash and see an edit; a .md under src/ counts,
# a top-level doc does not; a quoted name (not on Windows) is unescaped
$keyOf = { pwsh -NoProfile -Command ". '$(Lib)'; Get-CheckSourceKey '$sd'" }
$k0 = & $keyOf; New-Item -ItemType Directory -Force "$sd/gen" | Out-Null; foreach ($i in 1..400) { 'x' | Set-Content ("$sd/gen/" + ('n' * 90) + "$i.txt") }
$k1 = & $keyOf; 'y' | Set-Content ("$sd/gen/" + ('n' * 90) + '7.txt'); $k2 = & $keyOf; Remove-Item -Recurse -Force "$sd/gen"
'm' | Set-Content "$sd/src/tpl.md"; $k3 = & $keyOf; 'n' | Set-Content "$sd/NOTES.md"; $k4 = & $keyOf
$q = if (-not $IsWindows) { 'q1' | Set-Content "$sd/src/we`"ird.txt"; $q1 = & $keyOf; 'q2' | Set-Content "$sd/src/we`"ird.txt"; [int]($q1 -ne (& $keyOf)) } else { 1 }
Expect "check stamps: source key over many long untracked names, an edit among them, a src/ .md counted, a top-level doc not, a quoted name ($k0 $k1 $k2 $k3 $k4 $q)" (
  $k0 -match '^[0-9a-f]{40}$' -and $k1 -match '^[0-9a-f]{40}$' -and $k1 -ne $k0 -and $k2 -ne $k1 -and $k3 -ne $k0 -and $k4 -eq $k3 -and $q -eq 1)
# crafty.ps1 check, python stale-env (moved from sessions.tests: real python runs, not on each change)
$pyCase = { param([string]$caseName, [string]$imports, [string]$body, [string[]]$extra)
  $cd = Join-Path (Kd) "py-$caseName"; New-Item -ItemType Directory -Force "$cd/src/localpkg" | Out-Null; 'NoSuchMod-Kit-Probe[x]==1.0', 'kit-bare-absent' | Set-Content "$cd/requirements.txt"; '' | Set-Content "$cd/src/localpkg/__init__.py"
  "import unittest`n$imports`nclass T(unittest.TestCase):`n    def test_a(self): $body" | Set-Content "$cd/test_$caseName.py"
  $caseOut = pwsh @np $D check -Dir $cd -Step test @extra 2>&1 | Out-String; "$LASTEXITCODE|$caseOut" }
$pyOut = @{ pin = & $pyCase pin 'import nosuchmod_kit_probe' pass @('-Tests', 'test_pin.py'); all = & $pyCase all 'import yaml_kit_absent.sub' pass @('-AllTests')
  bare = & $pyCase bare 'import kit_bare_absent' pass @('-Tests', 'test_bare.py')
  fail = & $pyCase fail 'print("optional: No module named ''zz_kit''")' 'self.assertEqual(1, 2)' @('-Tests', 'test_fail.py'); src = & $pyCase src 'import localpkg' pass @('-Tests', 'test_src.py') }
Expect "check python: a ModuleNotFoundError line = stale-env, exit 5 + the pinned ENV-FIX command; -AllTests too (a bare requirements line counts; none: no command); a failed assert (a printed optional ImportError too) or a src/ module = FAILED" (
  $pyOut.pin -match '^5\|' -and $pyOut.pin -match 'stale-env: nosuchmod_kit_probe' -and $pyOut.pin -match 'never run it from a worktree\): ".*" -m pip install -c ".*constraints-\w+\.txt" "NoSuchMod-Kit-Probe\[x\]==1\.0"' -and
  $pyOut.bare -match '^5\|' -and $pyOut.bare -match '-m pip install -c ".*" "kit-bare-absent"' -and $pyOut.all -match '^5\|' -and $pyOut.all -match 'no requirements.txt line for yaml_kit_absent' -and $pyOut.all -notmatch 'pip install' -and
  $pyOut.fail -match '(?s)^1\|.*test FAILED' -and $pyOut.fail -notmatch 'stale-env' -and $pyOut.src -match '^1\|' -and $pyOut.src -notmatch 'stale-env')
# ---- check digest (moved from crafty-check.tests 2026-12-01: real check runs, not on each change)
# digest (owner 2026-11-22: 60 agents pasted whole logs): a 200-line failing run prints its failure line (+2 after), the last 10 and
# the log path, never line 50; a passing run the last 10; a short run whole
$dg = Join-Path (Kd) 'digest-repo'; New-Item -ItemType Directory -Force $dg | Out-Null; '<project></project>' | Set-Content "$dg/pom.xml"
'param($n, $rc) 1..$n | ForEach-Object { if ($_ -eq 100) { "ERROR boom in Foo" } else { "noise $_" } }; exit $rc' | Set-Content "$dg/gen.ps1"
$dgr = foreach ($c in @(@('fail', 200, 1), @('pass', 200, 0), @('short', 5, 0), @('pass55', 55, 0))) {
  "{ ""stack"": ""java-maven"", ""commands"": { ""test"": ""pwsh -NoProfile -File gen.ps1 $($c[1]) $($c[2]) {tests}"" } }" | Set-Content "$dg/.claude-stack.json"
  $o = pwsh @np $D check -Dir $dg -Step test -Tests DigestTest -Force 2>&1 | Out-String
  "$($c[0]):$LASTEXITCODE,$($o -match 'ERROR boom in Foo'),$($o -match 'noise 101\b'),$($o -match 'noise [15]0\b'),$($o -match 'noise (200|5)\b'),$($o -match 'the full log: \S+\.log')" }
Expect "check digest: failure line + 2 after, the last 10, the log path; a pass only the tail; a short run whole, a 55-line pass only the tail (12-02) ($($dgr -join ' '))" (($dgr -join ' ') -eq 'fail:1,True,True,False,True,True pass:0,False,False,False,True,True short:0,False,False,False,True,False pass55:0,False,False,True,False,True')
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
Remove-TestKit $k
Complete-Tests
