#Requires -Version 7
# Usage: dot-sourced by lib.ps1 from adapters/. Exit codes: none here (its verbs exit through lib.ps1).
# Sections: L9 poms · L57 reactor · L85 engine · L133 java incremental
# runtimes: before JVM tests that use Testcontainers (a *Container* / *IT* test, or testcontainers in the build file with
# -AllTests), crafty.ps1 check leases a configured runtimes.<docker|podman> (started when down), else asks `<engine> info`; none -> exit 4.
# Dot-sourced from skills/crafty/adapters/; runs inside Invoke-Check and uses its $st, $Tests, $AllTests, $Show.
# Maven: reactor modules this module depends on (transitively) whose sources are newer than their local-repo jar are built in
# one reactor with the tests (Add-KitReactorTestFlags), never installed: the local repository is shared by every agent and lane.
# ---- poms: reactor walk shared with envy lane builds (Get-KitReactorPoms, Get-KitReactorNeeds, Get-KitReactorBetween, Get-KitReactorStale, Add-ToolFlags)
function Get-KitPomInfo([string]$Pom) {
  $x = try { ([xml](Get-Content -ErrorAction Stop -LiteralPath $Pom -Raw)).project } catch { return $null }
  $g = if ($x.groupId) { "$($x.groupId)" } else { "$($x.parent.groupId)" }; $v = if ($x.version) { "$($x.version)" } else { "$($x.parent.version)" }
  # keyed by artifactId (a dependency's groupId is often ${project.groupId}); deps = "<groupId>|<artifactId>"
  [pscustomobject]@{ dir = Split-Path $Pom; key = "$($x.artifactId)"; g = $g; a = "$($x.artifactId)"; v = $v; pk = "$($x.packaging)"
    deps = @($x.dependencies.dependency | Where-Object { $_ } | ForEach-Object { "$($_.groupId)|$($_.artifactId)" }); mods = @($x.modules.module | Where-Object { $_ } | ForEach-Object { "$_" }) }
}
# the topmost aggregator above module folder $Dir (up to the repo root) -> @{ root; all = its modules by artifactId } (envy lane builds too)
function Get-KitReactorPoms([string]$Dir) {
  $root = $null; $d = Split-Path $Dir; $all = @{}
  # up to the git root; a folder without a pom between (<repo>/<product>/<module>, parent ../../pom.xml) does not stop it
  for ($i = 0; $d -and $i -lt 12; $i++) { $pf = Join-Path $d 'pom.xml'; if ((Test-Path -LiteralPath $pf) -and (Get-Content -LiteralPath $pf -Raw) -match '<modules>') { $root = $d }; if (Test-Path -LiteralPath (Join-Path $d '.git')) { break }; $d = Split-Path $d }
  $q = [Collections.Generic.Queue[string]]::new(); if ($root) { $q.Enqueue($root) }
  while ($q.Count -and $all.Count -lt 400) { $p = Get-KitPomInfo (Join-Path $q.Dequeue() 'pom.xml'); if (-not $p -or $all[$p.key]) { continue }; $all[$p.key] = $p; foreach ($m in $p.mods) { $md = Join-Path $p.dir $m; if (Test-Path -LiteralPath (Join-Path $md 'pom.xml')) { $q.Enqueue($md) } } }
  @{ root = $root; all = $all }
}
# the modules of $All that $Mine depends on (transitively) -> artifactId -> pom info
function Get-KitReactorNeeds($Mine, [hashtable]$All) {
  $need = @{}; $todo = [Collections.Generic.Queue[string]]::new(); foreach ($k in $Mine.deps) { $todo.Enqueue($k) }
  # an outside library sharing a module's artifactId (core, api) has another literal groupId: not a reactor module
  while ($todo.Count) { $dg, $k = $todo.Dequeue() -split '\|', 2; if ($need[$k] -or -not $All[$k] -or ($dg -and $dg -notmatch '^\$' -and $dg -ne $All[$k].g)) { continue }; $need[$k] = $All[$k]; foreach ($k2 in $All[$k].deps) { $todo.Enqueue($k2) } }
  $need
}
# the keys of $Need in $Mods (same folder) or depending, within $Need, on one: built together, none from the local repository
function Get-KitReactorBetween([hashtable]$Need, [hashtable]$Mods) {
  $keep = @{}; $visit = { param($k) if ($keep.ContainsKey($k)) { return $keep[$k] }; $keep[$k] = $false
    $v = $Mods[$k] -and $Mods[$k].dir -eq $Need[$k].dir; foreach ($dk in @($Need[$k].deps | ForEach-Object { ($_ -split '\|', 2)[1] })) { if ($Need[$dk] -and (& $visit $dk)) { $v = $true } }; $keep[$k] = [bool]$v; [bool]$v }
  @($Need.Keys | Where-Object { & $visit $_ })
}
# the $Need modules with no local-repo artefact or a pom / src/main file newer than it -> artifactId -> pom info; $Wt (envy
# lanes: clean checkouts whose file times are checkout times): the module's last commit time in $Wt instead
function Get-KitReactorStale([hashtable]$Need, [string]$Wt) {
  $repo = if ($env:MAVEN_REPO_LOCAL) { $env:MAVEN_REPO_LOCAL } else { Join-Path $HOME '.m2/repository' }
  $stale = @{}; foreach ($p in $Need.Values) {
    if (-not $p.v -or $p.v -match '\$') { continue }   # a ${revision} version: its artefact path is unknown here
    $art = Join-Path $repo "$($p.g -replace '\.', '/')/$($p.a)/$($p.v)/$($p.a)-$($p.v).$(if ($p.pk -eq 'pom') { 'pom' } else { 'jar' })"
    $jar = Get-Item -LiteralPath $art -ErrorAction SilentlyContinue
    $srcUtc = if ($Wt) { $ct = "$(git -C $Wt log -1 --format=%ct -- $p.dir 2>$null)".Trim(); if ($ct) { [DateTimeOffset]::FromUnixTimeSeconds([long]$ct).UtcDateTime } }
    else { @(@(Get-Item -LiteralPath (Join-Path $p.dir 'pom.xml')) + @(Get-ChildItem -LiteralPath (Join-Path $p.dir 'src/main') -Recurse -File -ErrorAction SilentlyContinue) | Sort-Object LastWriteTimeUtc -Descending)[0].LastWriteTimeUtc }
    if (-not $jar -or ($srcUtc -and $srcUtc -gt $jar.LastWriteTimeUtc)) { $stale[$p.key] = $p } }
  $stale
}
# $flags after every mvn / mvnw / mvnd / gradle(w) that starts a command step (a folder named so, an echo argument: untouched)
function Add-ToolFlags([string]$cmd, [string]$flags) {
  $re = '(?<=(?:^|&&|\|\||;|\||\()\s*(?:call\s+)?(?:cmd(?:\.exe)?\s+/[cs]\s+)?(?:"[^"]*[\\/]|"|[^\s"&|;()]*[\\/])?)(mvnw|mvnd|mvn|gradlew|gradle)(\.cmd|\.bat)?"?(?=[\s)]|$)'
  [regex]::new($re).Replace($cmd, { param($m) "$($m.Value) $flags" })
}
# ---- reactor: a Maven test step's $Cmd + '-f <aggregator in <root>/target> -pl :<module> -am' over the stale reactor deps and
# those between; unchanged: none stale, -Show (it prints the command without them), or an own -pl / -f (warned: local-repo jars)
function Add-KitReactorTestFlags([string]$Cmd) {
  $script:KitMainSkip = $script:KitJavaInc = $null   # armed per step (check-stamps.ps1 main skip, java incremental): a non-Maven step records nothing
  $me = Join-Path $st.dir 'pom.xml'
  if ($Show -or $Cmd -notmatch '\b(mvn|mvnw|mvnd)\b' -or -not (Test-Path -LiteralPath $me)) { return $Cmd }
  # no stale reactor dep: the step alone; its main compile is skipped when nothing but tests changed, else (repos[].javaIncremental)
  # it compiles the changed sources and their dependants only (adapters/check-stamps.ps1)
  $inc = { if (Get-Command Get-KitJavaIncCheck -ErrorAction SilentlyContinue) { Get-KitJavaIncCheck $st.dir $Cmd -Force:([bool]$Force) } else { $Cmd } }
  $plain = { $ms = if (Get-Command Get-KitMainSkip -ErrorAction SilentlyContinue) { Get-KitMainSkip $st.dir $Cmd -Force:([bool]$Force) }
    if ($ms) { Write-Host "[check] main sources unchanged since target/classes was compiled: $ms (no recompile; -Force compiles)"; Add-ToolFlags $Cmd $ms } else { & $inc } }
  $rp = Get-KitReactorPoms $st.dir; $root = $rp.root; if (-not $root) { return (& $plain) }
  $mine = Get-KitPomInfo $me; if (-not $mine) { return (& $plain) }
  $need = Get-KitReactorNeeds $mine $rp.all
  $stale = Get-KitReactorStale $need
  if (-not $stale.Count) { return (& $plain) }
  Remove-Item -LiteralPath (Join-Path $st.dir 'target/kit-main.key') -Force -ErrorAction SilentlyContinue   # this run compiles main: check-stamps.ps1 main skip
  $staleRel = @($stale.Values | ForEach-Object { [IO.Path]::GetRelativePath($root, $_.dir).Replace('\', '/') } | Sort-Object) -join ', '
  if ($Cmd -match '(^|\s)(-pl|--projects|-f|--file)(\s|=|$)') { Write-Host "[check] reactor module(s) newer than their local-repo artefact: $staleRel; the test command has its own -pl / -f, so the tests see the stale local-repo jars: add them to its -pl with -am"; return $Cmd }
  $out =New-Item -ItemType Directory -Force (Join-Path $root 'target'); $f = Join-Path $out.FullName "crafty-reactor-$($mine.a).xml"
  $use = @(@(Get-KitReactorBetween $need $stale | ForEach-Object { $need[$_].dir }) + $mine.dir | ForEach-Object { [IO.Path]::GetRelativePath($out.FullName, $_).Replace('\', '/') } | Sort-Object -Unique)
  Set-Content -LiteralPath $f "<project xmlns=`"http://maven.apache.org/POM/4.0.0`"><modelVersion>4.0.0</modelVersion><groupId>crafty</groupId><artifactId>reactor-$($mine.a)</artifactId><version>0</version><packaging>pom</packaging><modules>$(($use | ForEach-Object { "<module>$_</module>" }) -join '')</modules></project>" -Encoding utf8
  Write-Host "[check] reactor module(s) newer than their local-repo artefact: $staleRel`: built in one reactor with the tests, never installed$(if ($Cmd -notmatch '-D(it\.)?test=\S') { '; no test filter: their own suites run too' })"
  # the deps' own suites: no test matches a -Dtest / -Dit.test filter there; java incremental here too (a pool slot's file times are
  # its switch times: 2026-12-02 a slot's in-repo dep read as newer than its jar, so its steps took this path, without the main skip)
  $ic = & $inc; if ($script:KitJavaInc) { $script:KitJavaInc.reactor = $true }   # its exit code alone says this module compiled
  Add-ToolFlags $ic "-f `"$f`" -pl :$($mine.a) -am -Dsurefire.failIfNoSpecifiedTests=false -Dit.failIfNoSpecifiedTests=false"
}
# ---- engine: a container engine answers before Testcontainers tests (a configured runtime is leased)
function Invoke-KitJvmTestPrep { Test-DockerForContainerTests }
# tests.containerWhen {"<repo>/<module>" glob: [path globs]} (owner 2026-11-25: skip local container tests unless needed): a run of
# only container / integration tests goes on here when the diff touches one of the paths (persistence), else CI / staging runs them
function Exit-KitContainerLocal([bool]$OnlyContainer) {
  $cw = Get-KitSetting 'tests.containerWhen' $null; if ($Force -or $Show -or -not $cw) { return }
  $Repo = Get-CheckRepo; if (-not $Repo.top) { return }
  $key = "$(if ($Repo.conf.name) { $Repo.conf.name } else { Split-Path "$($Repo.top)" -Leaf })/$([IO.Path]::GetRelativePath("$($Repo.top)", $st.dir).Replace('\', '/'))".TrimEnd('/', '.')
  $globs = @(foreach ($p in @(Get-KitProps $cw)) { if ($key -match (ConvertTo-GlobRx $p.Name)) { @($p.Value) } }); if (-not $globs.Count) { return }
  $hit = @(Get-ChangedFiles | ForEach-Object { [IO.Path]::GetRelativePath("$($Repo.top)", $_).Replace('\', '/') } | Where-Object { Test-Glob $_ $globs })
  if ($hit.Count) { Write-Host "[check] container tests run here: the diff touches persistence ($($hit[0]))"; return }
  if (-not $OnlyContainer) { Write-Host "[check] container tests named with unit tests: no persistence change (tests.containerWhen '$key'): name the unit tests alone, CI runs the rest"; return }
  Write-Host "[check] NOT RUN: container / integration tests left to CI: the diff touches no persistence path (tests.containerWhen '$key'). Not a pass: a brief, decision or failing test that names them -> -Force runs them here (the engine is leased and started)"; exit 0
}
function Test-DockerForContainerTests {
  $names = @($Tests -split '[,\s]+' | Where-Object { $_ } | ForEach-Object { (($_ -split '#')[0] -split '\.')[-1] })
  $need = @($names | Where-Object { $_ -match '(Container|IT)(Test)?$' }).Count -gt 0
  if (-not $need) {
    $bf = @(@('pom.xml', 'build.gradle', 'build.gradle.kts', 'package.json', 'pyproject.toml', 'requirements.txt', 'go.mod') | ForEach-Object { Join-Path $st.dir $_ }) + @(Get-ChildItem -LiteralPath $st.dir -Filter *.csproj -File -ErrorAction SilentlyContinue | ForEach-Object FullName) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if ($bf -and (Get-Content -LiteralPath $bf -Raw) -match 'testcontainers') {
      if ($AllTests -and -not $names.Count) { $need = $true }
      else {
        $roots = @('src/test', 'src/integrationTest', 'test', 'tests', '__tests__') | ForEach-Object { Join-Path $st.dir $_ } | Where-Object { Test-Path -LiteralPath $_ }
        foreach ($n in $names) {
          $inc = @('.java', '.kt', '.py', '.ts', '.js', '.go', '.cs') | ForEach-Object { "$n$_"; "$n.*$_" }
          $src = @($roots | ForEach-Object { Get-ChildItem -LiteralPath $_ -Recurse -File -Include $inc -ErrorAction SilentlyContinue } | Select-Object -First 1)
          if ($src.Count -and (Get-Content -LiteralPath $src[0].FullName -Raw) -match '(?i)@Testcontainers|@Container\b|testcontainers|extends\s+\w*Container\w*Test\b') { $need = $true; break }
        }
      }
    }
  }
  if (-not $need) { return 0 }
  Exit-KitContainerLocal ($names.Count -gt 0 -and -not @($names | Where-Object { $_ -notmatch '(Container|IT)(Test)?$' }).Count)   # -AllTests: the unit tests run
  $why = 'neither docker nor podman is on PATH'   # Colima: the docker CLI; Podman for Testcontainers: DOCKER_HOST = its socket
  foreach ($x in 'docker', 'podman') {
    if ((Get-Command Use-KitRuntime -ErrorAction SilentlyContinue) -and (Get-KitSetting "runtimes.$x.isUp" '')) {   # a configured runtime: leased (started when down)
      $u = try { Use-KitRuntime $x $(if ($env:CLAUDE_AGENT) { $env:CLAUDE_AGENT } else { 'main' }) } catch { "$_" }
      if ($u -match ': (running|started)') { Write-Host "[check] container tests: $u (release when done: crafty.ps1 runtime release -Name $x)"; return 0 }
      $why = $u; continue
    }
    if (-not (Get-Command $x -ErrorAction SilentlyContinue)) { continue }
    $r = Invoke-KitExe $x @('info') 5; if (-not $r.code) { Write-Host "[check] container tests: $x is running"; return 0 }
    $why = "$x info failed: $(@("$($r.err)" -split "`n" | Where-Object { $_.Trim() })[0])"
  }
  Write-Host "[check] container tests need a container engine, and none answers ($why)."
  Write-Host "[check] Start it: crafty.ps1 runtime use -Name <docker|podman> (a kit.local.json runtimes entry: leases and starts it; an owner click it waits on is a hold, never left to CI), else Docker Desktop (docker desktop start) / podman machine start / colima start; re-run once '<engine> info' answers. A test failing on a down engine is no code failure."
  return 4
}
# ---- java incremental: the changed-sources compile shared by envy lane builds (adapters/shared-builds.ps1) and check steps (check-stamps.ps1)
function Get-JavaIncOpts($s) {
  $o = if ($s.javaIncremental -is [bool]) { $null } else { $s.javaIncremental }
  @{ fullEvery = [int]$(if ($o.fullEvery) { $o.fullEvery } else { 10 }); maxFiles = [int]$(if ($o.maxFiles) { $o.maxFiles } else { 2000 }); fullWhen = [string]$o.fullWhen
    alwaysWith = [string]$(if ($null -ne $o.alwaysWith) { $o.alwaysWith } else { '@Mapper([^A-Za-z0-9_]|$)' })   # git grep -E; generated from types they never name (nested mappings)
    mergeIndex = [string]$(if ($null -ne $o.mergeIndex) { $o.mergeIndex } else { 'entity/index' }) }   # an aggregating processor's index (JPA entities, enum values)
}
# file name -> @{ text; t } of an index folder
function Get-JavaIndexSnap([string]$root) {
  $h = @{}; if (Test-Path -LiteralPath $root) { foreach ($fi in [IO.DirectoryInfo]::new($root).EnumerateFiles()) { $h[$fi.Name] = @{ text = [IO.File]::ReadAllText($fi.FullName); t = $fi.LastWriteTimeUtc } } }
  $h
}
# the processor wrote only what this compile saw: a '.<value>' file (types holding that enum value) = what it wrote + the old types
# it did not see (a seen type's old entry it did not write: that value is gone); an entity file (one class) not rewritten whose class
# was compiled: that entity name is gone. Exact for the Hibernate processor's entity index (verify builds compare it)
function Merge-JavaIndex($p) {
  if (-not $p.idx -or -not (Test-Path -LiteralPath $p.idx)) { return }
  $now = Get-JavaIndexSnap $p.idx; $tok = { param($t) @("$t" -split '\s+' | Where-Object { $_ }) }
  $wrote = @($now.Keys | Where-Object { -not $p.snap[$_] -or $p.snap[$_].t -ne $now[$_].t })
  $seen = [Collections.Generic.HashSet[string]]::new([string[]]@($wrote | Where-Object { $_.StartsWith('.') } | ForEach-Object { & $tok $now[$_].text }))
  foreach ($name in @($p.snap.Keys)) {
    $f = Join-Path $p.idx $name; $old = $p.snap[$name].text
    if ($name.StartsWith('.')) {
      $keep = @(@(& $tok $old | Where-Object { -not $seen.Contains($_) }) + @(if ($name -in $wrote) { & $tok $now[$name].text }) | Select-Object -Unique)
      $txt = (@([Linq.Enumerable]::OrderBy([string[]]$keep, [Func[string, string]] { $args[0] }, [StringComparer]::Ordinal)) | ForEach-Object { "$_ " }) -join ''
      if (-not $keep.Count) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue } elseif ($txt -ne "$($now[$name].text)") { [IO.File]::WriteAllText($f, $txt) }
    } elseif ($name -notin $wrote -and "$old".Trim() -in $p.fqns) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
  }
}
# worktree paths of the changed sources + every source naming one of them, a subclass of one (transitively) or its metamodel
# (<Name>_) + every source whose last classes reference one (a chained call or var names its owner only in bytecode) + alwaysWith
# -Io: its .hier = the changed sources + their subclasses; -Base: the source root $changed sits under when $src is another one (tests)
function Get-JavaDependants([string]$wt, [string]$src, [string[]]$changed, [string]$always, [string]$cls, [hashtable]$Io, [string]$Base = $src) {
  $leaf = { param($f) [IO.Path]::GetFileNameWithoutExtension($f) }
  $names = [Collections.Generic.HashSet[string]]::new([string[]]@($changed | ForEach-Object { & $leaf $_ })); $hier = @($changed)
  $pf = Join-Path (Get-KitPath localenv -Create) "javainc-$PID.txt"; $w = '[^A-Za-z0-9_$]'
  $grep = { param([string[]]$pat, [string[]]$how) [IO.File]::WriteAllText($pf, (($pat -join "`n") + "`n")); @(git -C $wt -c core.quotepath=off grep -l @how -f $pf -- $src 2>$null | Where-Object { $_ }) }
  try {
    $todo = @($names)
    for ($i = 0; $todo.Count -and $i -lt 10; $i++) {
      $tx = "(extends|implements)[^{]*$w($(@($todo | ForEach-Object { [regex]::Escape($_) }) -join '|'))($w|$)"   # whole text: extends and the type on separate lines
      $sub = @(& $grep @($todo) @('-w', '-F') | Where-Object { [regex]::IsMatch([IO.File]::ReadAllText((Join-Path $wt $_)), $tx) -and $names.Add((& $leaf $_)) })
      $hier += $sub; $todo = @($sub | ForEach-Object { & $leaf $_ })
    }
    if ($Io) { $Io.hier = @($hier) }
    $out = @($changed) + @(& $grep @(@($names) + @($names | ForEach-Object { "$($_)_" })) @('-w', '-F'))
    if ($cls -and (Test-Path -LiteralPath $cls)) {
      $int = @($hier | ForEach-Object { $root = if ($_.StartsWith("$src/")) { $src } else { $Base }; [regex]::Escape(($_.Substring($root.Length + 1) -replace '\.java$')) })
      $rx = [regex]::new("($($int -join '|'))_?(?![A-Za-z0-9_])")
      foreach ($fi in [IO.DirectoryInfo]::new($cls).EnumerateFiles('*.class', [IO.SearchOption]::AllDirectories)) {
        if ($rx.IsMatch([Text.Encoding]::Latin1.GetString([IO.File]::ReadAllBytes($fi.FullName)))) {
          $sf = "$src/" + ([IO.Path]::GetRelativePath($cls, $fi.FullName).Replace('\', '/') -replace '(\$.*)?\.class$') + '.java'
          if (Test-Path -LiteralPath (Join-Path $wt $sf)) { $out += $sf }   # processor output (XImpl, X_) has no source: its source regenerates it
        }
      }
    }
    if ($always) { [IO.File]::WriteAllText($pf, "$always`n"); $out += @(& $grep @($always) @('-E')) }
    @($out | Select-Object -Unique)
  } finally { Remove-Item -LiteralPath $pf -Force -ErrorAction SilentlyContinue }
}
# the classes of these sources (X.class, X$*.class); -Generated: a deleted source's processor output too (X_, XImpl)
function Remove-JavaClasses([string]$wt, [string]$dir, [string]$src, [string[]]$files, [switch]$Generated, [string[]]$Roots = @('target/classes', 'target/generated-sources/annotations')) {
  foreach ($f in $files) {
    $pkg = Split-Path ($f.Substring($src.Length + 1)); $x = [IO.Path]::GetFileNameWithoutExtension($f)
    $pats = @("$x.class", "$x`$*.class") + @(if ($Generated) { "$($x)_.class", "$($x)_`$*.class", "$($x)Impl.class", "$($x)_.java", "$($x)Impl.java" })
    foreach ($root in @($Roots | ForEach-Object { Join-Path $dir "$_/$pkg" })) {
      if (Test-Path -LiteralPath $root) { foreach ($pt in $pats) { Get-ChildItem -LiteralPath $root -Filter $pt -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue } }
    }
  }
}
# a full run = a clean compile: no recorded inputs (maven-compiler recompiles the module), no class or processor file left over
# (Maven deletes old outputs only from the createdFiles.lst this removes: a removed inner class would ship)
function Reset-JavaIncStatus([string]$dir, [switch]$Tests) {   # -Tests: the test classes too (a check step compiles them)
  if (Test-Path -LiteralPath (Join-Path $dir 'target')) { [IO.File]::WriteAllText((Join-Path $dir 'target/javainc-full.pending'), '') }   # a good build removes it
  $mcp = Join-Path $dir 'target/maven-status/maven-compiler-plugin'
  Remove-Item -LiteralPath @(@((Join-Path $mcp 'compile'), (Join-Path $dir 'target/generated-sources/annotations')) + @(if ($Tests) { Join-Path $mcp 'testCompile' })) -Recurse -Force -ErrorAction SilentlyContinue
  foreach ($c in @('target/classes') + @(if ($Tests) { 'target/test-classes' }) | ForEach-Object { Join-Path $dir $_ }) { if (Test-Path -LiteralPath $c) { foreach ($f in [IO.Directory]::EnumerateFiles($c, '*.class', [IO.SearchOption]::AllDirectories)) { [IO.File]::Delete($f) } } }
}
# relative path -> MD5 of every class file and every processor resource (not .java: they carry dates)
function Get-JavaIncSums([string]$dir) {
  $h = @{}
  foreach ($r in 'target/classes', 'target/generated-sources/annotations') {
    $root = Join-Path $dir $r; if (-not (Test-Path -LiteralPath $root)) { continue }
    $fs = @([IO.DirectoryInfo]::new($root).EnumerateFiles('*', [IO.SearchOption]::AllDirectories) | Where-Object { -not ($r -eq 'target/classes' -and $_.Extension -ne '.class' -or $_.Extension -eq '.java') })
    if ($fs.Count) { foreach ($x in Get-FileHash -LiteralPath $fs.FullName -Algorithm MD5) { $h["$r/$([IO.Path]::GetRelativePath($root, $x.Path))"] = $x.Hash } }
  }
  $h
}
# repo-relative folders whose files feed module $dir's compile: the module and the reactor modules it depends on (their parent
# folders' own files count too: parent poms, lombok.config); $null = no aggregator or pom read (every path counts)
function Get-JavaIncScope([string]$wt, [string]$dir) {
  $rp = Get-KitReactorPoms $dir; $mine = Get-KitPomInfo (Join-Path $dir 'pom.xml'); if (-not $rp.root -or -not $mine) { return $null }
  @(@($dir) + @((Get-KitReactorNeeds $mine $rp.all).Values | ForEach-Object { $_.dir }) | ForEach-Object { [IO.Path]::GetRelativePath($wt, $_).Replace('\', '/') })
}
# @{ mode incremental | verify | full; cmd; base; why; head; n; touched } of module $dir in worktree $wt: $o = Get-JavaIncOpts, $rec = its
# last good build (@{ sha; n; dirty; deps }), $deps = today's dependency print; full (a clean compile): no baseline, a pom or other build
# input, a deleted main source, a source of a module it depends on, too many files, a compile set matching fullWhen. -WithTests (check
# steps compile tests too): test sources naming a changed class are touched, a deleted test's classes removed
function Get-KitJavaIncPlan([string]$wt, [string]$dir, [string]$cmd, $o, $rec, [string]$deps, [switch]$WithTests) {
  $rel = [IO.Path]::GetRelativePath($wt, $dir).Replace('\', '/'); $src = if ($rel -eq '.') { 'src/main/java' } else { "$rel/src/main/java" }; $tsrc = $src -replace 'main/java$', 'test/java'
  $p = @{ base = $cmd; cmd = $cmd; mode = 'full'; why = ''; head = "$(git -C $wt rev-parse HEAD 2>$null)".Trim(); n = [int]$rec.n; phase = 1; dir = $dir; wt = $wt; src = $src; touched = 0; tests = 0 }
  if ($WithTests) { $p.tsrc = $tsrc }
  $full = { param($why) $p.mode = 'full'; $p.cmd = $cmd; $p.why = $why; Reset-JavaIncStatus $dir -Tests:$WithTests; $p }
  $cls = Join-Path $dir 'target/classes'
  if (Test-Path -LiteralPath (Join-Path $dir 'target/javainc-full.pending')) { return (& $full 'last full run unfinished') }   # killed or failed after its clean
  if (-not $rec.sha -or -not (Test-Path -LiteralPath $cls) -or -not @([IO.Directory]::EnumerateFiles($cls, '*.class', [IO.SearchOption]::AllDirectories) | Select-Object -First 1).Count) { return (& $full 'no baseline build') }   # a cleaned full run that never finished: none
  $null = git -C $wt cat-file -e "$($rec.sha)^{commit}" 2>$null; if ($LASTEXITCODE) { return (& $full 'baseline commit gone') }
  if ($rec.deps -and $rec.deps -ne $deps) { return (& $full 'a dependency jar changed') }   # stale mode skips Maven's own dependency check
  $java = @(); $javaT = @(); $far = @(); $gone = @(); $goneT = @(); $scope = Get-JavaIncScope $wt $dir
  # another product's module (2 of 4 full lane builds in the 2026-11-27 trial): not an input of this compile
  $feeds = { param($f) $fd = (Split-Path $f) -replace '\\', '/'; -not $scope -or $f -match '^\.mvn/' -or @($scope | Where-Object { $_ -eq '.' -or $f.StartsWith("$_/") -or -not $fd -or "$_/".StartsWith("$fd/") }).Count }
  foreach ($row in @(git -C $wt -c core.quotepath=off diff --name-status --no-renames $rec.sha 2>$null | Where-Object { $_ })) {
    $how, $f = $row -split "`t", 2
    if (-not (& $feeds $f)) { continue }
    if ($f -match '(^|/)src/test/') { if ($WithTests -and $f.StartsWith("$tsrc/") -and $f -match '\.java$') { if ($how -eq 'D') { $goneT += $f } else { $javaT += $f } }; continue }
    if ($f -match '(^|/)(pom\.xml|lombok\.config|\.mvn/.+|src/main/(?!resources/|java/).+)$') { return (& $full "build input changed: $f") }   # .proto and other generated-source inputs
    if ($f -notmatch '\.java$') { continue }
    if (-not $f.StartsWith("$src/")) { $far += $f; continue }
    if ($how -eq 'D') { $gone += $f } else { $java += $f }
  }
  foreach ($f in @($rec.dirty | Where-Object { $_ -and $_ -notin $java -and $_ -notin $javaT -and $_ -notin $far })) {   # last build's uncommitted edits (maybe reverted)
    $here = Test-Path -LiteralPath (Join-Path $wt $f)
    if ($f.StartsWith("$src/")) { if ($here) { $java += $f } else { $gone += $f } }
    elseif ($f.StartsWith("$tsrc/")) { if (-not $here) { $goneT += $f } elseif ($WithTests) { $javaT += $f } }
    elseif ($f -notmatch '(^|/)src/test/') { $far += $f } }
  # a check record (rec.sums) lists the scope's uncommitted sources: a new untracked one in a module this one depends on is a change too
  if ($WithTests -and $null -ne $rec.sums) { $far += @(git -C $wt -c core.quotepath=off ls-files --others --exclude-standard -- @($scope ?? '.') 2>$null | Where-Object { $_ -match '\.java$' -and $_ -notmatch '(^|/)src/test/' -and -not $_.StartsWith("$src/") -and $_ -notin $far }) }
  # an uncommitted edit the last build compiled (rec.sums: its content hash) is not a change: else every step recompiles its dependants
  $had = @(if ($rec.sums) { @($java) + $javaT + $far | Where-Object { $rec.sums[$_] -and (Test-Path -LiteralPath (Join-Path $wt $_)) } })
  if ($had.Count) { $hs = @(git -C $wt hash-object --no-filters -- @($had) 2>$null)
    if ($hs.Count -eq $had.Count) { $same = @(for ($i = 0; $i -lt $had.Count; $i++) { if ($hs[$i] -eq $rec.sums[$had[$i]]) { $had[$i] } }); $java = @($java | Where-Object { $_ -notin $same }); $javaT = @($javaT | Where-Object { $_ -notin $same }); $far = @($far | Where-Object { $_ -notin $same }) } }
  if ($far.Count) { return (& $full "source outside the module: $($far[0])") }   # the reactor compiles it in stale mode too: its users would stay old
  if ($goneT.Count) { Remove-JavaClasses $wt $dir $tsrc $goneT -Roots 'target/test-classes' }   # a deleted test would still run from its class
  if ($gone.Count) { Remove-JavaClasses $wt $dir $src $gone -Generated; return (& $full "$($gone.Count) deleted source(s)") }
  $p.mode = if ($p.n + 1 -ge $o.fullEvery) { 'verify' } else { 'incremental' }
  $p.cmd = Add-ToolFlags $cmd '-Dmaven.compiler.useIncrementalCompilation=false'
  # a changed test source (a helper, a base class): stale mode compiles it alone, so the tests naming it compile again too
  $tc = Join-Path $dir 'target/test-classes'; $tset = @(if ($javaT.Count) { Get-JavaDependants $wt $tsrc $javaT '' $tc | Where-Object { $_.StartsWith("$tsrc/") } })
  $touch = { param($fs) $now = [datetime]::UtcNow; foreach ($f in @($fs | Select-Object -Unique)) { [IO.File]::SetLastWriteTimeUtc((Join-Path $wt $f), $now) }; $p.tests = @($tset | Select-Object -Unique).Count }   # stale = newer than its class
  $says = { if ($p.tests) { ", $($p.tests) test source(s)" } }
  if (-not $java.Count) { if ($javaT.Count) { Remove-JavaClasses $wt $dir $tsrc $javaT -Roots 'target/test-classes' }; & $touch $tset; $p.why = "no main source changed$(& $says)"; return $p }
  $io = @{}; $set = @(Get-JavaDependants $wt $src $java $o.alwaysWith $cls -Io $io)
  if ($set.Count -gt $o.maxFiles) { return (& $full "$($set.Count) sources to compile (maxFiles $($o.maxFiles))") }
  $hit = @(if ($o.fullWhen) { $set | Where-Object { [regex]::IsMatch([IO.File]::ReadAllText((Join-Path $wt $_)), $o.fullWhen) } | Select-Object -First 1 })
  if ($hit.Count) { return (& $full "fullWhen matches $($hit[0])") }
  Remove-JavaClasses $wt $dir $src $java; if ($javaT.Count) { Remove-JavaClasses $wt $dir $tsrc $javaT -Roots 'target/test-classes' }
  if ($o.mergeIndex) { $p.idx = Join-Path $dir "target/generated-sources/annotations/$($o.mergeIndex)"; $p.snap = Get-JavaIndexSnap $p.idx; $p.fqns = @($set | ForEach-Object { $_.Substring($src.Length + 1) -replace '\.java$' -replace '/', '.' }) }
  # a test class is compiled against the old main class: the tests naming a changed class or a subclass (text or bytecode) compile again
  $tset += @(if ($WithTests -and (Test-Path -LiteralPath (Join-Path $wt $tsrc))) { Get-JavaDependants $wt $tsrc @($io.hier) '' $tc -Base $src | Where-Object { $_.StartsWith("$tsrc/") } })
  & $touch (@($set) + $tset); $p.touched = $set.Count; $p.why = "$($java.Count) changed, $($set.Count) compiled$(& $says)"; $p
}
