#Requires -Version 7
<#
tests/disk-writes.tests.ps1: the kit's SSD-write cuts on one test kit: the Maven main-compile skip of crafty.ps1 check
(adapters/check-stamps.ps1 Get-KitMainSkip / Save-KitMainKey / Get-KitMainSlot, adapters/container-tests.ps1 Add-KitReactorTestFlags).
Usage: pwsh -NoProfile -File tests/disk-writes.tests.ps1 (tests/kit-tests.ps1 runs it). Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/crafty/adapters/check-stamps.ps1', 'skills/crafty/adapters/container-tests.ps1')   # copied into the test kit
$k = New-TestKit diskwrites
# main skip: a Maven step compiles main once per set of non-test inputs (2026-11-26: every step rewrote 8940 classes + 4289 files)
$mr = Join-Path (Kd) 'mvn-repo'; New-Item -ItemType Directory -Force "$mr/src/main/java/e2e", "$mr/src/test/java", "$mr/target/classes" | Out-Null
'<project><artifactId>invented-app</artifactId></project>' | Set-Content "$mr/pom.xml"; 'class A {}' | Set-Content "$mr/src/main/java/A.java"; 'class ATest {}' | Set-Content "$mr/src/test/java/ATest.java"
'target/' | Set-Content "$mr/.gitignore"; Save-GitRepo $mr 'first'
$ms = Invoke-PsTest 'main-skip' @'
param($lib, $repo)
. $lib *>$null
$cmd0 = 'mvn -o -q test -Dtest=ATest'; $log = Join-Path $repo 'target/run.log'; $out = [Collections.Generic.List[string]]::new()
$get = { param($c = $cmd0, [switch]$F) "$(Get-KitMainSkip $repo $c -Force:$F)" -replace '-Dmaven.main.skip=true', 'skip' }; $rec = { $null = & $get; Save-KitMainKey 0 }
$out.Add("first:[$(& $get)]"); Save-KitMainKey 0
$out.Add("same:[$(& $get)]"); Save-KitMainKey 0
'class ATest { int x; }' | Set-Content "$repo/src/test/java/ATest.java"; $out.Add("test-edit:[$(& $get)]")
$out.Add("force:[$(& $get -F)]"); Save-KitMainKey 0
$out.Add("own-pl:[$(& $get "$cmd0 -pl x")]"); $out.Add("after-pl:[$(& $get)]"); Save-KitMainKey 0; $out.Add("clean:[$(& $get 'mvn clean test')]"); $out.Add("no-maven:[$(& $get 'gradle test')]"); & $rec
# a step that compiles nothing records nothing; a failed compile, then the edit reverted: the old key is gone (the classes are the edit's)
'class A { int y; }' | Set-Content "$repo/src/main/java/A.java"; $null = & $get 'mvn -q validate'; Save-KitMainKey 0; $out.Add("validate-then-test:[$(& $get)]")
'BUILD FAILURE: cannot find symbol' | Set-Content $log; Save-KitMainKey 1 $log; 'class A {}' | Set-Content "$repo/src/main/java/A.java"; $out.Add("revert-after-failed:[$(& $get)]")
'Tests run: 3, Failures: 1' | Set-Content $log; Save-KitMainKey 1 $log; $out.Add("failed-tests:[$(& $get)]")
'class B {}' | Set-Content "$repo/src/main/java/B.java"; $out.Add("new-main-file:[$(& $get)]"); Save-KitMainKey 0
'class E {}' | Set-Content "$repo/src/main/java/e2e/E.java"; $out.Add("main-package-e2e:[$(& $get)]"); Save-KitMainKey 0
$out.Add("profile:[$(& $get 'mvn -P fast -o -q test')]"); Save-KitMainKey 0; $out.Add("other-profile:[$(& $get 'mvn -P slow -o -q test')]"); Save-KitMainKey 0; & $rec
# a step skipped by its stamp, or a non-Maven step, records nothing (its armed key would land on another step's save)
'class B { int v; }' | Set-Content "$repo/src/main/java/B.java"; $null = & $get; $st = @{ dir = $repo }; $Show = $false; $Force = $false; $null = Add-KitReactorTestFlags 'npx tsc --noEmit'; Save-KitMainKey 0; $out.Add("non-maven-step:[$(& $get)]"); Save-KitMainKey 0
$null = & $get -F; 'class B { int z; }' | Set-Content "$repo/src/main/java/B.java"; Save-KitMainKey 0; $out.Add("edit-during-run:[$(& $get)]"); Save-KitMainKey 0
$sk = & $get; 'class B { int w; }' | Set-Content "$repo/src/main/java/B.java"; $said = "$(Save-KitMainKey 0 6>&1)"; $out.Add("edit-while-skipped:[$sk>$(& $get)]$($said -match 'old classes; rerun')"); Save-KitMainKey 0
# the compile mark: the compiler plugin's lists, rewritten by any compile (a hand-run one too)
$md = New-Item -ItemType Directory -Force "$repo/target/maven-status/maven-compiler-plugin/compile/default-compile"; 'a' | Set-Content "$md/inputFiles.lst"; 'a' | Set-Content "$md/createdFiles.lst"
$null = & $get -F; Save-KitMainKey 0; $out.Add("mark-same:[$(& $get)]"); (Get-Item "$md/createdFiles.lst").LastWriteTime = (Get-Date).AddHours(1); $out.Add("hand-compile:[$(& $get)]"); Save-KitMainKey 0
Remove-Item "$repo/target/classes" -Recurse; $out.Add("no-classes:[$(& $get)]"); $null = New-Item -ItemType Directory "$repo/target/classes"; & $rec
$st = @{ dir = $repo }; $Show = $false; $Force = $false; $out.Add("step:[$(Add-KitReactorTestFlags '.\mvnw.cmd -o -q test -Dtest=ATest' 6>$null)]")
function Hash12($x) { "h$("$x".Length)" }; $cmd = '.\mvnw.cmd -Dmaven.main.skip=true -o test'; $s1 = Get-KitMainSlot 'test|zz'; $cmd = 'mvn test'; $out.Add("slot:[$s1,$(Get-KitMainSlot 'test|zz')]")
$out -join ' '
'@ @((Lib), $mr)
$want = 'first:[] same:[skip] test-edit:[skip] force:[] own-pl:[] after-pl:[] clean:[] no-maven:[] validate-then-test:[] revert-after-failed:[] failed-tests:[skip] new-main-file:[] ' +
  'main-package-e2e:[] profile:[] other-profile:[] non-maven-step:[] edit-during-run:[] edit-while-skipped:[skip>]True mark-same:[skip] hand-compile:[] no-classes:[] ' +
  'step:[.\mvnw.cmd -Dmaven.main.skip=true -o -q test -Dtest=ATest] slot:[test|h18,test|zz]'
Expect "check main skip: on when only tests changed since a recorded compile; off (key dropped) on a main edit, a new file, a main package named e2e, another profile, a failed compile then a revert, an edit during the run, a hand-run compile, no classes, -Force, an own -pl, clean; a skipped step keeps its stamp slot ($ms)" ("$ms" -eq $want)
# java incremental (owner 2026-12-02, decided 2026-11-18, tried on one lane 2026-11-27, never rolled out): with repos[].javaIncremental a
# main edit compiles the changed sources + dependants (tests naming them too), never the module; -Force and every fullEvery-th: clean
$jxr = Join-Path (Kd) 'ji-repo'; New-Item -ItemType Directory -Force "$jxr/src/main/java", "$jxr/src/test/java" | Out-Null
'<project><artifactId>invented-ji</artifactId></project>' | Set-Content "$jxr/pom.xml"; 'class A {}' | Set-Content "$jxr/src/main/java/A.java"; 'class B {}' | Set-Content "$jxr/src/main/java/B.java"; 'class C {}' | Set-Content "$jxr/src/main/java/C.java"
'class ATest { A a; }' | Set-Content "$jxr/src/test/java/ATest.java"; 'class BTest {}' | Set-Content "$jxr/src/test/java/BTest.java"; 'target/' | Set-Content "$jxr/.gitignore"; Save-GitRepo $jxr 'first'
$jxr2 = Join-Path (Kd) 'ji-reactor'; New-Item -ItemType Directory -Force "$jxr2/app/src/main/java", "$jxr2/app/src/test/java", "$jxr2/lib/src/main/java" | Out-Null; $jxp = '<project><groupId>g</groupId><version>1</version><artifactId>'
"${jxp}root</artifactId><modules><module>lib</module><module>app</module></modules></project>" | Set-Content "$jxr2/pom.xml"; "${jxp}lib</artifactId></project>" | Set-Content "$jxr2/lib/pom.xml"
"${jxp}app</artifactId><dependencies><dependency><groupId>g</groupId><artifactId>lib</artifactId></dependency></dependencies></project>" | Set-Content "$jxr2/app/pom.xml"
'class A {}' | Set-Content "$jxr2/app/src/main/java/A.java"; 'class B {}' | Set-Content "$jxr2/app/src/main/java/B.java"; 'class L {}' | Set-Content "$jxr2/lib/src/main/java/L.java"; 'class H {}' | Set-Content "$jxr2/app/src/test/java/H.java"; 'class HTest { H h; }' | Set-Content "$jxr2/app/src/test/java/HTest.java"; 'target/' | Set-Content "$jxr2/.gitignore"; Save-GitRepo $jxr2 'first'
$jxo = Invoke-PsTest 'java-inc' @'
param($lib, $repo, $repo2)
. $lib *>$null
function Get-KitJavaIncConf { $global:jxConf }
function Hash12($x) { "h$("$x".Length)" }
$global:jxConf = [pscustomobject]@{ fullEvery = 3 }; $st = @{ dir = $repo }; $Show = $false; $Force = $false; $cmd0 = 'mvn -o -q test -Dtest=ATest'; $log = Join-Path $repo 'target/run.log'
$out = [Collections.Generic.List[string]]::new(); $cl = Join-Path $repo 'target/classes'; $tc = Join-Path $repo 'target/test-classes'; $null = New-Item -ItemType Directory -Force $cl, $tc
$fill = { 'c' | Set-Content "$cl/A.class"; 'c' | Set-Content "$cl/B.class"; 'c' | Set-Content "$cl/C.class"; 'xx A yy' | Set-Content "$tc/ATest.class"; if (Test-Path "$repo/src/test/java/BTest.java") { 'c' | Set-Content "$tc/BTest.class" } }
$have = { @(Get-ChildItem $cl, $tc -Filter *.class | ForEach-Object BaseName | Sort-Object) -join '' }
$old = { Get-ChildItem "$repo/src" -Recurse -File | ForEach-Object { $_.LastWriteTimeUtc = [datetime]::UtcNow.AddHours(-1) } }
$new = { @(Get-ChildItem "$repo/src" -Recurse -File | Where-Object { $_.LastWriteTimeUtc -gt [datetime]::UtcNow.AddMinutes(-5) } | ForEach-Object BaseName | Sort-Object) -join '' }
$rec = { (Get-Content "$repo/target/kit-javainc.json" -Raw | ConvertFrom-Json) }
$step = { $got = @(Add-KitReactorTestFlags $cmd0 6>&1 | ForEach-Object { "$_" }); $script:jxCmd = $got[-1]; $script:jxSaid = $got -join ' '; $md = if ("$($got -join ' ')" -match 'java (\w+):') { $Matches[1] } elseif ($got[-1] -match 'main\.skip') { 'skip' } else { 'none' }
  "$md$(if ($got[-1] -match 'useIncrementalCompilation=false') { '+flag' })" }
$out.Add("first:$(& $step):[$(& $have)]"); & $fill; Save-KitMainKey 0; $out.Add("n$((& $rec).n)")
$out.Add("same:$(& $step)"); Save-KitMainKey 0
'class A { int x; }' | Set-Content "$repo/src/main/java/A.java"; & $old; $out.Add("edit-A:$(& $step):[$(& $have)]:[$(& $new)]"); $cmd = $script:jxCmd; $out.Add("slot:$(Get-KitMainSlot 'test|zz')"); & $fill; Save-KitMainKey 0; $out.Add("n$((& $rec).n):$((& $rec).dirty -join ',')")
'class B { int y; }' | Set-Content "$repo/src/main/java/B.java"; $out.Add("edit-B:$(& $step)"); 'COMPILATION ERROR : x' | Set-Content $log; $said = "$(Save-KitMainKey 1 $log 6>&1)"; $out.Add("failed:n$((& $rec).n):$($said -match 'rerun with -Force')")
$out.Add("again:$(& $step)"); & $fill; Save-KitMainKey 0; $out.Add("n$((& $rec).n)")
'class A { int z; }' | Set-Content "$repo/src/main/java/A.java"; $out.Add("third:$(& $step):[$(& $have)]"); & $fill; Save-KitMainKey 0; $out.Add("n$((& $rec).n)")
Remove-Item "$repo/src/test/java/BTest.java"; 'class A { int w; }' | Set-Content "$repo/src/main/java/A.java"; $out.Add("test-gone:$(& $step):[$(& $have)]"); & $fill; Save-KitMainKey 0
'class A { int v; }' | Set-Content "$repo/src/main/java/A.java"; $Force = $true; $out.Add("force:$(& $step):[$(& $have)]"); $Force = $false; & $fill; Save-KitMainKey 0
$global:jxConf = $null; 'class A { int u; }' | Set-Content "$repo/src/main/java/A.java"; $out.Add("off:$(& $step)")
# a stamp of the step on these sources: it will not run, so no plan (no class removed, nothing touched)
$global:jxConf = $true; $s = 'test'; $script:CheckSrcKey = $script:KitMainSkip = $null; Save-CheckStamp $repo 'test|zz' 0; $out.Add("stamped:$(& $step):[$(& $have)]"); $s = $null
# an in-repo module newer than its local-repo jar (every pool slot: file times are switch times): one reactor, the same plan
$global:jxConf = $true; $env:MAVEN_REPO_LOCAL = Join-Path $repo2 'no-repo'; $st = @{ dir = Join-Path $repo2 'app' }; $rcl = New-Item -ItemType Directory -Force "$repo2/app/target/classes"
$rs = { "$(& $step):$($script:jxCmd -match '-pl :app -am')" }
$out.Add("reactor:$(& $rs)"); 'c' | Set-Content "$rcl/A.class"; 'c' | Set-Content "$rcl/B.class"; Save-KitMainKey 0; $out.Add("saved:$(Test-Path "$repo2/app/target/kit-javainc.json")")
'class A { int x; }' | Set-Content "$repo2/app/src/main/java/A.java"; $out.Add("edit:$(& $rs)"); 'c' | Set-Content "$rcl/A.class"; Save-KitMainKey 0
$out.Add("dirty-same:$(& $rs):$($script:jxSaid -match 'no main source changed')"); Save-KitMainKey 0
# a test helper edited: the test naming it compiles again; a dependency module's source: full, also reverted or untracked (git diff shows neither)
$ht = "$repo2/app/src/test/java/HTest.java"; (Get-Item $ht).LastWriteTimeUtc = [datetime]::UtcNow.AddHours(-1); 'class H { int x; }' | Set-Content "$repo2/app/src/test/java/H.java"
$null = & $rs; $out.Add("test-helper:$($script:jxSaid -match 'no main source changed, 2 test'):$((Get-Item $ht).LastWriteTimeUtc -gt [datetime]::UtcNow.AddMinutes(-5))"); Save-KitMainKey 0
$refill = { 'c' | Set-Content "$rcl/A.class" }; $rlog = Join-Path $repo2 'run.log'
'class L { int x; }' | Set-Content "$repo2/lib/src/main/java/L.java"; $out.Add("dep-edit:$(& $rs)"); & $refill; Save-KitMainKey 0
$out.Add("dep-same:$(& $rs)"); Save-KitMainKey 0; git -C $repo2 checkout -q -- lib; $out.Add("dep-reverted:$(& $rs)"); & $refill; Save-KitMainKey 0
'class N {}' | Set-Content "$repo2/lib/src/main/java/N.java"; $out.Add("dep-untracked:$(& $rs)"); & $refill; 'Tests run: 5' | Set-Content $rlog; Save-KitMainKey 1 $rlog
$out.Add("dep-suite-ran-then-failed:$(& $rs)"); & $refill; Save-KitMainKey 0; $out.Add("then:$(& $rs)")
$out -join ' '
'@ @((Lib), $jxr, $jxr2)
$jxw = 'first:full:[] n0 same:skip edit-A:incremental+flag:[ATestBBTestC]:[AATest] slot:test|h27 n1:src/main/java/A.java edit-B:incremental+flag failed:n1:True again:incremental+flag n2 ' +
  'third:full:[] n0 test-gone:incremental+flag:[ATestBC] force:full:[] off:none stamped:none:[AATestBC] reactor:full:True saved:True edit:incremental+flag:True dirty-same:incremental+flag:True:True ' +
  'test-helper:True:True dep-edit:full:True dep-same:incremental+flag:True dep-reverted:full:True dep-untracked:full:True dep-suite-ran-then-failed:full:True then:incremental+flag:True'
Expect "check java incremental: full without a baseline; a main edit -> the flag, its class gone, the test naming it touched, the stamp slot of the plain command; a failed compile keeps the baseline and names -Force; every 3rd compile and -Force: a clean full one; a deleted test's class goes; off -> the plain command; a stale in-repo module: one reactor with the same plan, an uncommitted edit compiled once is no change the next step, a stamped step plans nothing, a test helper's users compile again, a dependency's source (edited, reverted, untracked) -> full, a failed reactor run is no baseline ($jxo)" ("$jxo" -eq $jxw)
Remove-TestKit $k
Complete-Tests
