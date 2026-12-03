#Requires -Version 7
# Usage: dot-sourced by envy.ps1 from adapters/. Exit codes: none (Get-Doctor: the doctor verb, its rows; lane worktrees: Ensure-Worktree, Sync-DepLinks, Stop-TreeHolders, Restart-TreeStopped, Resolve-SvcDir, Get-LaneWorktreeRows).
# lane-standard.ps1: Test-PortClash (one port, one owner) and the lane service standard (and, with localEnv.laneIds "bird" / "nn", no older lane ids in the config) (reference.md "Lane service standard"), checked per env by doctor; lane worktrees (deps links, sharedFiles): every service
# (mysql, search, api, web, any new one) runs per lane and per product, keeps its data and logs under the kit, off the system drive, starts at a lease and stops
# when idle. Rows: level `localEnv.laneStandard` (default WARN; FAIL stops a deploy), one per breach.
# Sections: L7 lane standard · L56 lane worktrees · L211 doctor · L281 baseline
# ---- lane standard: doctor rows, port clashes, env aliases
function Get-LanePathArgs([string]$Text) {
  @([regex]::Matches($Text, '(?i)(path\.data|path\.logs|datadir|data[-_]dir|log[-_]dir|log-error|defaults-file)[= ]\s*"?([^\s"]+)') | ForEach-Object { [pscustomobject]@{ key = $_.Groups[1].Value.ToLower(); path = $_.Groups[2].Value.Replace('\', '/').TrimEnd('/') } })
}
function Get-LaneStandardRows([string]$e) {
  $sysDrive = "$env:SystemDrive"   # Windows only: POSIX data paths have no system drive rule
  $lvl = [string](Opt 'laneStandard' 'WARN'); $out = [Collections.Generic.List[object]]::new()
  $row = { param($t) $out.Add([pscustomobject]@{ level = $lvl; what = "lane standard: $t" }) }
  if ("$(Get-KitSetting 'localEnv.laneIds' '')" -eq 'bird' -and $e -eq @(EnvNames)[0]) { foreach ($k in @($script:EnvKeysRaw | Where-Object { $_ -match '^(?<b>.+?)\d+$' -and $script:EnvKeysRaw -contains $Matches.b })) { & $row "old lane id envs.${k}: rename the key to <product>-<bird> (localEnv.laneIds bird)" } }
  if (($lm = @(Get-KitLaneMap)).Count -and $e -eq @(EnvNames)[0]) {   # laneIds "nn": override keys under their lane-<nn> id; an env's lanes stay inside its block of 10
    foreach ($r in @($lm | Where-Object { $_.k -gt 1 })) { foreach ($k in @($r.old, $r.bird | Where-Object { $_ -in $script:EnvKeysRaw })) { & $row "old lane id envs.${k}: rename the key to $($r.id) (localEnv.laneIds nn; mysql-base-move.ps1 -Config -Ids nn)" } }
    foreach ($g in @($lm | Group-Object env | Where-Object { $_.Count -gt 9 -and @($lm.env | Select-Object -Unique).Count -gt 1 })) { & $row "env $($g.Name): $($g.Count) lanes, laneIds nn allows 9 per env with 2+ envs (its ids would reach the next env's)" } }
  foreach ($s in EnvServices $e) {
    if ($s.external -and -not $s.start -and $s.port) { & $row "service $($s.name) :$($s.port) of $e is external (always on, shared by lanes and products): give it a start (+ init) per lane, data under the kit" }
    $cmds = @($s.start, $s.init.cmd, $s.prepare) | Where-Object { $_ }
    # a {token} no envy verb expands stays literal (the retired sandbox {suffix}: search ran on C:/.../rdata{suffix} folders)
    $known = 'port', 'debugPort', 'dir', 'wt', 'env', 'lane', 'bird', 'kit', 'workspace', 'artifact', 'javaArgs', 'lanIp', 'aot', 'aotFile', 'cache', 'reactor', 'tenant', 'mark', 'source', 'template', 'out'
    $txt = (@($cmds) + @($s.health) + @(Get-KitProps $s.env | ForEach-Object { "$($_.Value)" })) -join ' '
    foreach ($ph in @([regex]::Matches($txt, '(?<!\$)\{([A-Za-z]\w*)(?::[\w.-]+)?\}') | ForEach-Object { $_.Groups[1].Value } | Select-Object -Unique | Where-Object { $_ -notin $known })) { $out.Add([pscustomobject]@{ level = 'WARN'; what = "service $($s.name) of ${e}: {$ph} is no envy placeholder, it stays literal text (reference.md Lanes, Config)" }) }
    foreach ($a in @($cmds | ForEach-Object { Get-LanePathArgs ([string]$_) })) {
      if ($a.key -ne 'defaults-file' -and $sysDrive -and $a.path.StartsWith("$sysDrive/", 'OrdinalIgnoreCase')) { & $row "service $($s.name) of $e keeps $($a.key) on the system drive $sysDrive ($($a.path)): move it under the lane's folder (.state/localenv/lanes)" }
    }
    # one data path per lane and product: another env running the same service on the same path shares its data
    foreach ($a in @($s.start | Where-Object { $_ } | ForEach-Object { Get-LanePathArgs ([string]$_) } | Where-Object { $_.key -in 'path.data', 'datadir', 'data-dir', 'data_dir' })) {
      foreach ($o in @(EnvNames | Where-Object { $_ -ne $e })) {
        $os = @(EnvServices $o | Where-Object { $_.name -eq $s.name -and $_.start })[0]
        if ($os -and @(Get-LanePathArgs ([string]$os.start) | Where-Object { $_.key -eq $a.key -and $_.path -eq $a.path }).Count) { & $row "service $($s.name) of $e shares $($a.key) $($a.path) with ${o}: one folder per lane (use {lane} and the env name)" }
      }
    }
  }
  $out
}
function Test-PortClash {
  $by = @{}
  foreach ($n in EnvNames) {
    foreach ($s in @((Get-KitMember $script:LE.envs $n).services | Where-Object { $_ -and $_.port })) {
      foreach ($pp in @(@{ p = $s.port; w = "$n/$($s.name)"; x = [bool]$s.external; c = [string]$s.start }, $(if ($s.debugPort) { @{ p = $s.debugPort; w = "$n/$($s.name) (debug)"; x = $false; c = '' } })) | Where-Object { $_ }) {
        $by["$($pp.p)"] = @(@($by["$($pp.p)"]) + @([pscustomobject]@{ who = $pp.w; external = $pp.x; start = $pp.c }) | Where-Object { $_ })
      }
    }
  }
  foreach ($port in $by.Keys) {
    $u = @($by[$port]); if ($u.Count -lt 2) { continue }
    # one external service shared by several envs (same start or none) is fine
    if (@($u | Where-Object { -not $_.external }).Count -or @($u.start | Select-Object -Unique).Count -gt 1) { "port $port is claimed by $(($u.who) -join ', ')" }
  }
}
# an old lane id (shop, shop2; laneIds nn: shop-kestrel too) -> today's id (bird: <product>-<bird>, nn: lane-<nn>), with a warning
function Resolve-EnvAlias([string]$n) { if ($n -and $script:EnvAlias.ContainsKey($n) -and -not (Get-KitMember $script:LE.envs $n)) { Write-Warning "old lane id '$n': use $($script:EnvAlias[$n]) (accepted for now)"; $script:EnvAlias[$n] } else { $n } }
# ---- lane worktrees: a lane repo's worktree and its dependency links (moved from envy.ps1 at its cap)
# a service running from the env worktree holds its files open (git reset cannot unlink them on Windows): stopped before a train's sync, restarted after
$script:TreeStopped = [Collections.Generic.HashSet[string]]::new()
function Stop-TreeHolders([string]$e, $r) {
  $st = Read-State $e
  foreach ($s in EnvServices $e | Where-Object { $_.repo -and -not $_.artifact -and (Managed $_) -and (RepoOf $e $_) -eq $r.name }) {
    $x = $st.services[$s.name]; if (-not ($x.status -eq 'up' -or (Owned $x))) { continue }
    Write-Host "[$e] $($s.name) runs from $($r.wt): stopped for the sync, restarts with the release"
    Stop-Svc $e $s 'sync: frees the env worktree'; $null = $script:TreeStopped.Add($s.name)
  }
}
function Restart-TreeStopped([string]$e, [string[]]$NewRepos = @(), [int]$NewRelease = 0, [string[]]$Keep = @()) {   # -Keep: repos whose switch-over starts them
  foreach ($n in @($script:TreeStopped)) {
    $s = Svc $e $n; $x = (Read-State $e).services[$n]; if ((RepoOf $e $s) -in $Keep -and -not $s.hot) { continue }; $null = $script:TreeStopped.Remove($n)
    if ($x.status -eq 'up' -or (Owned $x)) { continue }
    $rel = if ($NewRelease -and (RepoOf $e $s) -in $NewRepos) { $NewRelease } else { [int]$x.release }
    try { Start-Svc $e $s $rel $null } catch { "[$e] $n did not come back after the sync: $("$_".Split("`n")[0]) (starts at its next lease)" }
  }
}
function Ensure-Worktree([string]$e, $r) {
  $co = $r.cfg.checkout; if ($r.wt -eq (Get-KitLaneWorktree $e $co -Old) -and -not (Test-Path "$($r.wt)/.git")) { $r.wt = Get-KitLaneWorktree $e $co -New }   # lanes -Migrate moved it since EnvRepos
  if ((Test-Path "$($r.wt)/.git") -and $r.wt -eq (Get-KitLaneWorktree $e $co -Old)) {   # old names: moved once the lane is idle (a service may run from it)
    $up = @((Read-State $e).services.Values | Where-Object { $_.status -in 'up', 'starting' }).Count
    $mv = Move-LaneWorktree $e $co $(if ($up) { "$up service(s) up" }); if ("$mv" -like 'moved*') { $r.wt = Get-KitLaneWorktree $e $co -New }; if ($mv) { Write-Host $mv }; return
  }
  if (Test-LaneWorktree $r.wt) { return }
  if (Test-Path -LiteralPath $r.wt) {   # a plain folder or a dead .git link: moved aside (cleanup sweep judges it), made again below
    if (-not (Test-DeadLaneDir $r.wt)) { throw "[$e] $($r.wt) has a live .git but is not its own git worktree (toplevel: $("$(git -C $r.wt rev-parse --show-toplevel 2>&1)".Trim())): check it by hand (never moved)" }
    $aside = "$($r.wt).stale-$(New-KitId stale -Number)"   # NAME-NUMBER: a tie only (the folder name says what it is); Move-Item into an existing folder nests
    Move-Item -LiteralPath $r.wt $aside; git -C $co worktree prune 2>$null | Out-Null
    Write-Warning "[$e] $($r.wt) was not its own git worktree: moved to $aside" }
  Write-Host "[$e] creating worktree $($r.wt) ($($r.name) @ $($r.target))"
  git -C $co branch -D "localenv/$e" 2>$null | Out-Null   # old names, no worktree: test merges only
  $wb = if ($r.branch) { $r.branch } else { Get-KitLaneBranch $e }; $wn = if ($r.wtName) { $r.wtName } else { "lane-$(Get-KitLaneSlug $e)" }   # a second target (EnvRepos): its own
  $env:KIT_NO_INBOX = '1'; try { $out = @(& $KitCmd.dev wt new -Repo $r.cfg.checkout -Branch $wb -Target $r.target -Name $wn *>&1 | ForEach-Object { "$_" } | Where-Object { $_ }); $wx = $LASTEXITCODE } finally { Remove-Item Env:KIT_NO_INBOX -ErrorAction SilentlyContinue }; $out | ForEach-Object { Write-Host "  $_" }
  # a failed wt new (a missing dep source) surfaced here, not as Sync-Repo's "toplevel: )"
  if (-not (Test-LaneWorktree $r.wt)) { throw "[$e] lane worktree $($r.wt) ($($r.name) @ $($r.target)) not created: $(if ($out) { $out[-1] } else { "wt new exit $wx, no output" })" }
}
function Test-LaneWorktree([string]$d) { $top = "$(git -C $d rev-parse --show-toplevel 2>$null)".Trim(); [bool]($top -and [string]::Equals([IO.Path]::GetFullPath($top).TrimEnd('\', '/'), [IO.Path]::GetFullPath($d).TrimEnd('\', '/'), $(if ($KitIsWindows) { 'OrdinalIgnoreCase' } else { 'Ordinal' }))) }
# a layer merge conflicting only in append-only files (owner 2026-11-25: two layers each adding a changelog include) -> both sides
# kept (devtools.py keepboth), the merge committed, $true; a file must match repos[].appendOnly globs or the migration tool's
# appendOnly verb (Liquibase: a changelog master whose conflict holds include lines only); any other conflict: $false, merge untouched
function Resolve-LaneKeepBoth([string]$e, $r, [string]$d, [string[]]$Files, [string]$HooksDir) {
  if (-not @($Files).Count) { return $false }
  $globs = @(Get-RepoConf $r.name 'appendOnly' @() | Where-Object { $_ }); $tool = Get-MigTool $e
  foreach ($f in $Files) { $rel = "$f".Replace('\', '/')
    # both sides present (no modify / delete), conflict markers in the file (no binary conflict)
    if (@(git -C $d ls-files -u -- $f 2>$null | Where-Object { $_ -match '^\d+ \S+ [23]\t' }).Count -ne 2 -or "$(Get-Content -LiteralPath (Join-Path $d $f) -Raw -ErrorAction SilentlyContinue)" -notmatch '(?m)^<<<<<<< ') { return $false }
    if (-not (@($globs | Where-Object { $rel -like "$_".Replace('\', '/') }).Count -or ((Test-MigVerb $tool 'appendOnly') -and (Invoke-MigVerb $tool 'appendOnly' @{ file = (Join-Path $d $f) })))) { return $false } }
  $null = & (Get-Python) -X utf8 $KitCmd.devtools keepboth @(@($Files) | ForEach-Object { Join-Path $d $_ }) 2>&1; if ($LASTEXITCODE) { return $false }
  if (@($Files | Where-Object { "$(Get-Content -LiteralPath (Join-Path $d $_) -Raw)" -match '(?m)^(<<<<<<<|>>>>>>>) ' }).Count) { return $false }
  git -C $d add -- @($Files) 2>$null | Out-Null
  $cev = Set-KitCommitEnv; $null = git -C $d -c "core.hooksPath=$HooksDir" -c user.name=localenv -c user.email=localenv@localhost commit -q --no-edit 2>&1; $lc = $LASTEXITCODE; Restore-KitCommitEnv $cev; -not $lc
}
# no .git, or a .git file whose gitdir is gone: safe to move aside; a live .git (another tree, a git error) never is
function Test-DeadLaneDir([string]$d) {
  $g = Join-Path $d '.git'; if (-not (Test-Path -LiteralPath $g)) { return $true }; if (Test-Path -LiteralPath $g -PathType Container) { return $false }
  $gd = ("$(Get-Content -LiteralPath $g -TotalCount 1)" -replace '^gitdir:\s*').Trim(); -not ($gd -and (Test-Path -LiteralPath $(if ([IO.Path]::IsPathRooted($gd)) { $gd } else { Join-Path $d $gd })))
}
# linkFromByTarget.<t>: a path or a list (per package folder the first source that has it), else linkFrom (its target), else the checkout
function Get-LaneDepSources($r) { $c = $r.cfg; @($(if ($c.linkFromByTarget -and (Get-KitMember $c.linkFromByTarget $r.target)) { (Get-KitMember $c.linkFromByTarget $r.target) } elseif ($c.linkFrom -and $r.target -eq $c.target) { $c.linkFrom } else { $c.checkout }) | ForEach-Object { "$_" }) }
# doctor: a missing dep source (WARN with a worktree, FAIL without: wt new refuses); a lane path that is not its own worktree: dead = WARN
# (refresh or -Fix, when the lane is idle, makes it again), a live .git = FAIL (by hand)
function Get-LaneWorktreeRows([string]$e, [switch]$Fix, $Repos) {
  if ($null -eq $Repos) { try { $Repos = @((EnvRepos $e).Values) } catch { return [pscustomobject]@{ level = 'FAIL'; what = "lane repos: $("$_".Split("`n")[0])" } } }
  foreach ($r in $Repos) {
    $ok = Test-LaneWorktree $r.wt; $miss = @(Get-LaneDepSources $r | Where-Object { -not (Test-Path -LiteralPath $_) })
    foreach ($m in $miss) { [pscustomobject]@{ level = $(if ($ok) { 'WARN' } else { 'FAIL' }); what = "$($r.name) @ $($r.target): dependency source $m is missing (kit.local.json repos[].linkFromByTarget): create it, else no new lane worktree" } }
    if ($ok -or -not (Test-Path -LiteralPath $r.wt)) { continue }   # not made yet: the next refresh makes it
    $what = "lane worktree $($r.wt) ($($r.name) @ $($r.target)) is not its own git worktree"
    if (-not (Test-DeadLaneDir $r.wt)) { [pscustomobject]@{ level = 'FAIL'; what = "${what}, its .git is live: check it by hand" }; continue }
    $busy = if ($Fix) { Get-LaneBusy $e (Read-State $e) }
    if ($Fix -and -not $miss.Count -and -not $busy) { try { Ensure-Worktree $e $r 6>$null 3>$null; Sync-DepLinks $e $r 6>$null; [pscustomobject]@{ level = 'OK'; what = "fixed: $what; made again" } } catch { [pscustomobject]@{ level = 'FAIL'; what = "-Fix: $("$_".Split("`n")[0])" } }; continue }
    [pscustomobject]@{ level = 'WARN'; what = "${what}: $(if ($miss.Count) { 'the missing dependency source blocks remaking it' } elseif ($busy) { "-Fix waits: lane in use ($busy)" } else { "refresh or envy.ps1 doctor -Env $e -Fix remakes it" })" }
  }
}
function Sync-DepLinks([string]$e, $r) {
  $srcs = Get-LaneDepSources $r
  foreach ($s in $srcs) { if (-not (Test-Path $s)) { Write-Warning "[$e] dependency source $s for $($r.name) @ $($r.target) does not exist"; return } }
  $srcs = @($srcs | ForEach-Object { (Resolve-Path $_).Path }); $src = $srcs[0]
  foreach ($pj in (git -C $r.wt ls-files -- 'package.json' '*/package.json' | Where-Object { $_ -notmatch 'node_modules/' })) {
    $rel = Split-Path $pj; if (-not $rel) { $rel = '.' }
    $src = @($srcs | Where-Object { Test-Path (Join-Path $_ (Join-Path $rel 'node_modules')) })[0]; if (-not $src) { $src = $srcs[0] }
    $from = Join-Path $src (Join-Path $rel 'node_modules'); $to = Join-Path $r.wt (Join-Path $rel 'node_modules')
    if ((Test-Path $from) -and (Set-NodeModules $to $from $src $r.wt)) { Write-Host "[$e] $($r.name): $(Join-Path $rel 'node_modules') linked from $src" }
  }
  foreach ($l in Get-DirLinks $r.wt 4 | Where-Object { $_.Name -eq '.venv' }) {
    $rel = [IO.Path]::GetRelativePath($r.wt, $l.FullName); $want = Join-Path $srcs[0] $rel
    if (-not (Test-Path $want) -or "$(@($l.Target)[0])".TrimEnd('\', '/') -eq $want.TrimEnd('\', '/')) { continue }
    Remove-DirLink $l.FullName; New-DirLink $l.FullName $want
    Write-Host "[$e] $($r.name): $rel now links $want"
  }
}
# services[].sharedFiles (owner 2026-12-01, disk wear F): tracked files a lane only reads (a large data file), service-dir
# relative: git never writes them in a lane worktree (sparse-checkout), each lane hard-links one read-only copy per blob;
# a file a lane writes stays out of the list (its own checkout)
function Get-LaneSharedFiles([string]$e, $r) {
  @(foreach ($s in EnvServices $e | Where-Object { $_.sharedFiles -and $_.repo -and (RepoOf $e $_) -eq $r.name }) {
    foreach ($f in @($s.sharedFiles)) { $rp = [IO.Path]::GetRelativePath($r.wt, (Join-Path (SvcDir $e $s) $f)).Replace('\', '/')
      if ($rp -match '^\.\.(/|$)' -or $rp -match '[*?\[\]!#]') { Write-Warning "[$e] $($s.name): sharedFiles '$f' skipped (outside the worktree or a pattern character)"; continue }; $rp } }) | Select-Object -Unique
}
function Remove-LaneFile([string]$lf) {   # a linked copy shares read-only with every lane: Sync-LaneShared sets it back
  if (Test-Path -LiteralPath $lf) { (Get-Item -LiteralPath $lf).Attributes = 'Normal'; Remove-Item -LiteralPath $lf -Force -ErrorAction Stop }
}
function Set-LaneSparse([string]$e, $r) {   # before a sync's reset: the listed paths leave the checkout (a delete, no write)
  $want = @(Get-LaneSharedFiles $e $r); $d = $r.wt
  $on = "$(git -C $d config --worktree --get core.sparseCheckout 2>$null)".Trim() -eq 'true'
  if (-not $want.Count) { if ($on) {
      try { foreach ($sk in @(git -C $d ls-files -t | Where-Object { $_ -like 'S *' })) { Remove-LaneFile (Join-Path $d $sk.Substring(2)) } }   # linked copies: git checks them out again
      catch { Write-Warning "[$e] $($r.name): shared files off next sync (a file is in use: $_)"; return }
      G $d sparse-checkout disable | Out-Null; Write-Host "[$e] $($r.name): shared files off: full checkout" }; return }
  $pat = @('/*') + @($want | ForEach-Object { "!/$_" }); $pf = "$(git -C $d rev-parse --git-path info/sparse-checkout)".Trim(); if ($pf -notmatch '^([A-Za-z]:)?[\\/]') { $pf = Join-Path $d $pf }
  if ($on -and (Test-Path $pf) -and ((@(Get-Content $pf | Where-Object { $_ }) -join "`n") -eq ($pat -join "`n"))) { return }
  try { foreach ($w in $want) { Remove-LaneFile (Join-Path $d $w) } }   # git keeps a file outside the patterns
  catch { Write-Warning "[$e] $($r.name): shared files from the next sync (a file is in use: $_)"; return }
  G $d sparse-checkout set --no-cone @pat | Out-Null; G $d config --worktree sparse.expectFilesOutsideOfPatterns true | Out-Null
  Write-Host "[$e] $($r.name): shared read-only copies for $($want -join ', ')"
}
function Sync-LaneShared([string]$e, $r) {   # after a sync: each listed file hard-linked from <localenv>/shared/<blob>/ (one write per new blob)
  $d = $r.wt; $root = Join-Path (Get-KitPath localenv) 'shared'
  foreach ($w in @(Get-LaneSharedFiles $e $r)) {
    $oid = "$(git -C $d rev-parse "HEAD:$w" 2>$null)".Trim(); if (-not $oid) { continue }   # not in this commit
    $lf = Join-Path $d $w
    if ("$(git -C $d cat-file -t $oid 2>$null)".Trim() -ne 'blob') { Write-Warning "[$e] $($r.name): sharedFiles $w is not a file: skipped"; continue }
    $sd = Join-Path $root $oid; $src = Join-Path $sd (Split-Path $w -Leaf)
    try {
      if (-not (Test-Path -LiteralPath $src)) {
        New-Item -ItemType Directory -Force $sd | Out-Null; $tmp = "$src.$PID.tmp"
        $p = Start-Process git -ArgumentList '-C', "`"$d`"", 'cat-file', '--filters', "`"HEAD:$w`"" -RedirectStandardOutput $tmp -NoNewWindow -Wait -PassThru   # binary-safe (a pipe re-encodes); LFS smudge applies
        if ($p.ExitCode) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue; throw "blob $oid not read (git exit $($p.ExitCode))" }
        try { Move-Item -LiteralPath $tmp $src -ErrorAction Stop } catch { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue; if (-not (Test-Path -LiteralPath $src)) { throw } }   # another lane wrote it first
      }
      (Get-Item -LiteralPath $sd).LastWriteTime = Get-Date   # in use: kept by the prune below
      $cur = Get-Item -LiteralPath $lf -ErrorAction SilentlyContinue; $sf = Get-Item -LiteralPath $src
      if ($cur -and $cur.Length -eq $sf.Length -and $cur.LastWriteTimeUtc -eq $sf.LastWriteTimeUtc) { continue }   # already this copy
      Remove-LaneFile $lf; New-Item -ItemType Directory -Force (Split-Path $lf) | Out-Null
      try { New-Item -ItemType HardLink -Path $lf -Target $src | Out-Null } catch { Copy-Item -LiteralPath $src $lf; Write-Warning "[$e] $($r.name): $w copied (no hard link: $_)" }
    } catch {   # this lane gets its own checkout of the file; the sync goes on
      Write-Warning "[$e] $($r.name): $w not shared ($_): checked out instead"
      try { if (-not (Test-Path -LiteralPath $lf)) { G $d checkout --ignore-skip-worktree-bits HEAD -- $w | Out-Null; G $d update-index --skip-worktree -- $w | Out-Null } } catch { Write-Warning "[$e] $($r.name): $w missing: $_" }
    }
  }
  Get-ChildItem $root -Directory -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-7) } | ForEach-Object { Get-ChildItem $_.FullName -File | ForEach-Object { $_.Attributes = 'Normal' }; Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }   # a lane still linked keeps its data
  Get-ChildItem $root -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike '*.tmp' -and -not ([IO.File]::GetAttributes($_.FullName) -band [IO.FileAttributes]::ReadOnly) } | ForEach-Object { [IO.File]::SetAttributes($_.FullName, 'ReadOnly') }   # every link read-only again (a listing shows a name's stale attributes: ask the file)
}
# a service's start: its config error, else its dir (the lane worktree made when missing)
# a service config that cannot start (a target with no repo ran from a cwd-relative dir: "folder ... does not exist", restarted 3x / 30 min)
function Get-SvcConfigError([string]$e, $s) { if (-not $s.repo -and $s.target) { "[$e] $($s.name): config: target $($s.target) needs a repo (kit.local.json localEnv.envs.$e.services[$($s.name)].repo): not started, no retry until the config changes" } }
# its lane worktree made at its start when no train made it yet (a second target, K61e)
function Resolve-SvcDir([string]$e, $s) {
  if (($ce = Get-SvcConfigError $e $s)) { throw $ce }
  $dir = SvcDir $e $s
  if (-not (Test-Path $dir) -and $s.repo -and ($r = (EnvRepos $e)[(RepoOf $e $s)]) -and -not (Test-Path "$($r.wt)/.git")) { try { Ensure-Worktree $e $r } catch { if (-not (Test-Path "$($r.wt)/.git")) { throw } }; Sync-DepLinks $e $r; $dir = SvcDir $e $s }
  $dir
}
# ---- doctor: what an env needs to run (doctor verb; deploy stops on a FAIL): config, env file, scripts, JAVA_HOME, builds, ports, health
function Get-Doctor([string]$e, [switch]$Fix) {
  $c = Get-EnvCfg $e; $r = [Collections.Generic.List[object]]::new()
  $add = { param($lvl, $what) $r.Add([pscustomobject]@{ level = $lvl; env = $e; what = $what }) }
  foreach ($x in @(Test-PortClash)) { & $add 'FAIL' $x }
  foreach ($x in @(Get-LaneStandardRows $e) + @(Get-LaneWorktreeRows $e -Fix:$Fix)) { & $add $x.level $x.what }
  foreach ($ds in @(Get-KitDepStoresUnnamed)) { & $add 'WARN' "dependency store $(Format-KitDepStore $ds) (docs/reference/worktrees.md 'Dependency stores')" }
  if ($c.sandbox) { & $add 'WARN' "envs.$e.sandbox: migration sandboxes are retired: remove the key" }
  foreach ($k in @('snapshot', 'restore', 'prune', 'keepDays', 'keep') | Where-Object { $null -ne (Get-KitMember $c.db $_) }) { & $add 'WARN' "envs.$e.db.$k : full-DB snapshots are retired (marks + restore + seed replace them): remove the key" }
  $dbDown = DbSvcDown $e   # a lane DB that starts with a lease: its checks wait for it
  if ($dbDown) { & $add OK "db service $((DbSvc $e).name) is down (it starts with a lease): db checks skipped" }
  elseif (Get-Command Get-DbMarkDoctor -ErrorAction SilentlyContinue) { foreach ($x in @(Get-DbMarkDoctor $e) + @(Get-DbTempDoctor $e) + @(if (Get-Command Get-DbExpectDoctor -ErrorAction SilentlyContinue) { Get-DbExpectDoctor $e }) + @(if (Get-Command Get-DbPoolDoctor -ErrorAction SilentlyContinue) { Get-DbPoolDoctor $e })) { & $add $x.level $x.what } }
  if ((MarksOn $e) -and -not $dbDown) {
    $st0 = Read-State $e; $b = @($st0.marks | Where-Object { $_ -and $_.kind -eq 'baseline' })[-1]
    if (-not $b) { & $add 'WARN' "no baseline mark: envy.ps1 seed -Env $e (a green seed marks baseline-<nnnn>)" }
    elseif ($st0.binlog.days -and ((Get-Date) - [datetime]$b.at).TotalDays -gt [double]$st0.binlog.days - 3) { & $add 'WARN' "baseline mark $($b.name) expires with the binlog ($($st0.binlog.days) d): seed -Env $e again" }   # TODO-PARAM (fixed default)
  }
  $f = if ($c.envFile) { [string]$c.envFile } else { Join-Path (Get-KitPath localenv-env) "$($c.group).env" }   # a lane's own file is optional
  if (-not (Test-Path -LiteralPath $f)) { & $add $(if ($c.envFile) { 'FAIL' } else { 'WARN' }) "env file $f is missing$(if (-not $c.envFile) { ' (secrets go there)' })" }
  $cmds = [ordered]@{}; $none = [pscustomobject]@{ port = '' }
  foreach ($p in @((Get-KitProps $c.db) | Where-Object { $_.Value -is [string] -and $_.Name -notmatch '^(_|engine$|name$|user$|host$|uri$|jdbc$|passwordEnv$|schemasQuery$|afterRevert$|flashbackExclude$|bin$)' -and $_.Value -ne 'liquibase' })) { $cmds["db.$($p.Name)"] = Expand-Placeholders $p.Value $e $none $KitConf.Workspace '' }
  foreach ($m in @($c.smoke | Where-Object { $_.cmd })) { $cmds["smoke '$($m.name)'"] = Expand-Placeholders ([string]$m.cmd) $e $none $KitConf.Workspace '' }
  foreach ($s in EnvServices $e) {
    if (($ce = Get-SvcConfigError $e $s)) { & $add 'FAIL' $ce; continue }
    $dir = try { SvcDir $e $s } catch { & $add 'FAIL' "$($s.name): $("$_".Split("`n")[0])"; continue }
    foreach ($k in 'start', 'build') { if ((Get-KitMember $s $k)) { $cmds["$($s.name).$k"] = Expand-Placeholders ([string](Get-KitMember $s $k)) $e $s $dir '' } }
    $v = try { EnvVars $e $s } catch { @{} }
    # a missing key starts a service that fails later (e.g. a 401); NAME=value pins a safety value (e.g. outbound calls to a closed port)
    foreach ($rk in @($s.requiredEnv | Where-Object { $_ })) {
      $rn, $rw = "$rk" -split '=', 2; $rg = "$($v[$rn])".Trim()
      if (-not $rg) { & $add 'FAIL' "$($s.name): requiredEnv $rn is not set (env file, envs.$e.env or the service's env)" }
      elseif ($null -ne $rw -and $rg -cne $rw) { & $add 'FAIL' "$($s.name): requiredEnv $rn must be '$rw' (envs.$e.env or localEnv.defaults.env)" }
    }
    $jh = if ($v.JAVA_HOME) { $v.JAVA_HOME } elseif ("$($s.start) $($s.build)" -match '\b(java|mvnw?|gradlew?)\b') { $env:JAVA_HOME } else { $null }
    if ($jh -and -not (Test-Path -LiteralPath (Join-Path $jh 'bin'))) { & $add 'FAIL' "$($s.name): JAVA_HOME $jh has no bin folder" }
    if ($s.reactor) { $rm = try { Get-ReactorModules $e $s } catch { $null }; if ($rm.skip.Count) { & $add 'WARN' "$($s.name).reactor: $($rm.skip -join ', ') not built (their parent is outside $($rm.me)'s chain: Maven default plugins); they come from the local repository" } }
    if ($jw = Get-JavaIncOffWarn $e $s) { & $add 'WARN' $jw }   # adapters/shared-builds.ps1
    if ($s.unpack) { $uf = @(Read-KitLog env (Get-Date).AddDays(-7) | Where-Object { $_.env -eq $e -and $_.event -eq 'unpack-fallback' -and $_.service -eq $s.name }); if ($uf.Count) { & $add 'WARN' "$($s.name).unpack failed $($uf.Count)x in 7 d (the plain artifact was staged): $($uf[-1].why)" } }
    if ($s.classpathFile) {   # thin jar: start reads the release's argfile
      if ("$($s.start)" -notmatch '\{javaArgs\}') { & $add 'WARN' "$($s.name).classpathFile is set but start has no @`"{javaArgs}`"" }
      $ra = "$((Read-State $e).services[$s.name].artifact)"; if ($ra -and (Test-Path -LiteralPath $ra) -and -not (Test-Path -LiteralPath (JavaArgsFile $ra))) { & $add 'WARN' "$($s.name): the running release $(Split-Path $ra) has no java.args (staged before classpathFile): a restart fails until the next deploy" }
    }
    if ($s.artifact -and $s.repo) {
      if (-not (Test-Path -LiteralPath $dir)) { & $add 'WARN' "$($s.name): $dir does not exist yet (the first deploy / refresh creates it)" }
      elseif (-not $(if ($s.static) { Test-Path -LiteralPath (Join-Path $dir $s.static) -PathType Container } else { @(Get-ChildItem (Join-Path $dir $s.artifact) -File -ErrorAction SilentlyContinue).Count })) { & $add 'WARN' "$($s.name): nothing matches artifact $($s.artifact) in $dir yet (the next deploy / refresh builds it)" }
    }
    foreach ($u in @(@($s.health) + @($c.smoke | Where-Object { $_.url -and $_.service -eq $s.name } | ForEach-Object url) | Where-Object { $_ })) {
      if ("$u" -match '//localhost[:/]') { & $add 'WARN' "$($s.name): $u uses localhost: use http://127.0.0.1:{port} (localhost can resolve to ::1 first)" }
    }
    if (-not $s.port -or -not (Managed $s)) { continue }
    $pp = @(Get-PortPids ([int]$s.port)); if (-not $pp.Count) { continue }
    if (-not (Test-PortListening ([int]$s.port))) { & $add 'WARN' "$($s.name): port $($s.port) listens, but not on IPv4 (127.0.0.1 or the LAN address): bind 127.0.0.1 or 0.0.0.0"; continue }
    $x = (Read-State $e).services[$s.name]; $mine = if (Owned $x) { TreeIds ([int]$x.pid) } else { @() }
    $foreign = @($pp | Where-Object { $_ -notin $mine -and -not (EnvProcess $_ $e) })
    if ($foreign.Count) { & $add 'WARN' "$($s.name): port $($s.port) held by pid $($foreign -join ','), which the env did not start: a restart there fails" }
    if ($s.health -and -not (Healthy $e $s)) { & $add 'WARN' "$($s.name): $($s.health) does not answer (< 500) while the port is up" }
  }
  # a lane worktree not made yet (a service of a newly added repo): its start or deploy makes it, so its scripts only WARN
  $unmade = @(try { @((EnvRepos $e).Values | Where-Object { -not (Test-Path -LiteralPath "$($_.wt)/.git") } | ForEach-Object { [IO.Path]::GetFullPath($_.wt).TrimEnd('\', '/') }) } catch { @() })
  foreach ($k in $cmds.Keys) {
    foreach ($m in [regex]::Matches("$($cmds[$k])", '"([^"]+\.(?:ps1|py|sh|cmd|bat|mjs|js|exe))"|(?<![\w"''])((?:[A-Za-z]:[\\/]|/)[^\s"'']+\.(?:ps1|py|sh|cmd|bat|mjs|js|exe))(?=[\s"'']|$)')) {
      $path = @($m.Groups[1].Value, $m.Groups[2].Value | Where-Object { $_ })[0]
      if ($path -match '[{}]' -or -not [IO.Path]::IsPathRooted($path)) { continue }
      $full = [IO.Path]::GetFullPath($path); $inUnmade = @($unmade | Where-Object { $full.StartsWith("$_\", 'OrdinalIgnoreCase') -or $full.StartsWith("$_/", 'OrdinalIgnoreCase') }).Count
      if ($inUnmade -and -not (Test-Path -LiteralPath $path)) { & $add 'WARN' "${k}: script $path is in a lane worktree not made yet (the first start or deploy makes it; checked again then)" }
      elseif (-not (Test-Path -LiteralPath $path)) { & $add 'FAIL' "${k}: script $path does not exist" }
    }
  }
  @($r)
}
# ---- baseline: a clean env's DB becomes its new baseline mark in place (no copy); a new lane's init copies only a clean donor
# the env's DB up with no baseline mark: a green seed -Check marks one (SQL checks only: a cmd check may need the app)
function Add-SeedBaseline([string]$e, [string]$by) {
  if (-not (MarksOn $e) -or @((Read-State $e).marks | Where-Object { $_ -and $_.kind -eq 'baseline' }).Count) { return }
  try {
    $f = SeedFile $e; if (-not (Test-Path -LiteralPath $f)) { return }
    if (@((Get-Content -LiteralPath $f -Raw | ConvertFrom-Json).items | Where-Object { $_ -and -not $_.check.sql }).Count) { return "[$e] no baseline mark: its seed has non-SQL checks (envy.ps1 seed -Env $e once the env is up)" }
    $script:SeedBad = $false; $null = Invoke-Seed $e -Check
    if ($script:SeedBad) { "[$e] no baseline mark: the seed check is not green (envy.ps1 seed -Env $e)" } else { "[$e] mark $(New-Mark $e (New-KitName baseline $e) 'baseline') (seed check green at the $by start)" }
  } catch { "[$e] no baseline mark: $("$_".Split("`n")[0])" }
}
# why the env's state says it is no clean baseline now ($null = none): a train or request, an unmerged layer, a lease, a hold (a
# person may test on it; -Donor: allowed, it keeps the donor up for the copy)
function Get-BaselineBusy([string]$e, [switch]$Donor) {
  $st = Read-State $e
  if ($st.train -or @($st.requests | Where-Object { $_.status -notin 'done', 'deferred' }).Count) { return 'a train or request is open' }
  $ly = @(foreach ($rn in @($st.release.repos.Keys)) { Layers $st $rn | ForEach-Object { "$($_.branch)" } }) | Select-Object -Unique
  if (@($ly).Count) { return "unmerged layer(s) $(@($ly) -join ', ')" }
  if ($st.leases.Count) { return "lease(s) of $(@($st.leases.Keys) -join ', ')" }
  if (-not $Donor -and $st.holds.Count) { return "hold(s) of $(@($st.holds.Keys) -join ', ')" }
}
# why the env's DB is no clean baseline now, cheapest check first ($null = clean): Get-BaselineBusy, its DB down, the seed check,
# test data (the seed file's clean [ { name, sql, expect: '^0$' } ]; none: never promoted), an applied migration its changelog
# lacks (the migration tool's unmerged verb: a dropped layer's stays applied; a tool without the verb: never promoted)
function Get-BaselineBlock([string]$e, [switch]$Donor) {
  if (-not $Donor -and -not (MarksOn $e)) { return 'no marks here (db.engine)' }
  if ($busy = Get-BaselineBusy $e -Donor:$Donor) { return $busy }
  if (DbSvcDown $e) { return 'its DB is down' }
  $f = SeedFile $e; if (-not (Test-Path -LiteralPath $f)) { return "no seed file $f" }
  $sd = Get-Content -LiteralPath $f -Raw | ConvertFrom-Json
  $cl = @($sd.clean | Where-Object { $_ -and $_.sql }); if (-not $cl.Count) { return "no test-data check: $f has no clean items ({ name, sql, expect })" }
  $script:SeedBad = $false; $null = Invoke-Seed $e -Check; if ($script:SeedBad) { return 'the seed check is not green (a cmd check needs its service up)' }
  foreach ($c in $cl) {
    $err = Invoke-Hook $e 'query' @{ sql = [string]$c.sql }; if ($err) { return "clean check $($c.name) failed: $err" }
    $v = "$(@($script:HookOut | Where-Object { "$_".Trim() })[0])".Trim()
    if ($v -notmatch $(if ($c.expect) { [string]$c.expect } else { '^0$' })) { return "test data left: $($c.name) = $v" }
  }
  $tool = Get-MigTool $e
  if ($tool -ne 'none' -and -not (Test-MigVerb $tool 'unmerged')) { return "migration tool $tool has no unmerged verb" }
  if ($tool -ne 'none') { $um = @(Invoke-MigVerb $tool 'unmerged' @{ e = $e }); if ($um.Count) { return "applied migration(s) its changelog lacks: $(@($um | ForEach-Object { "$($_.schema) $($_.count) ($($_.sample -join ', '))" }) -join '; ')" } }
  $null
}
# the loop's chore (every 10 min): the release or a lease moved past the newest baseline mark and the env is clean -> a new
# baseline mark; else why not, said once per reason (state baselineHold; the DB checks again at most once an hour). The first
# baseline: an init or a green seed. A lease, hold, train or mark that came while the checks ran: no mark this round
function Update-Baseline([string]$e, $st, [switch]$Checked) {   # -Checked: Get-BaselineBlock just passed (a donor)
  if (-not (MarksOn $e)) { return }
  $b = @($st.marks | Where-Object { $_ -and $_.kind -eq 'baseline' })[-1]; if (-not $b) { return }
  if ([int]$st.release.n -le [int]$b.release -and -not @($st.marks | Where-Object { $_ -and $_.kind -ne 'baseline' -and [datetime]$_.at -gt [datetime]$b.at }).Count) { return }
  $h = $st.baselineHold; $deep = $false; $why = if (-not $Checked) { Get-BaselineBusy $e }
  if (-not $why -and -not $Checked) {
    if ($h.deep -and ((Get-Date) - [datetime]$h.at).TotalMinutes -lt 60) { return }   # TODO-PARAM (fixed default)
    $deep = $true; $why = try { Get-BaselineBlock $e } catch { "check failed: $("$_".Split("`n")[0])" }
  }
  if ($why) {
    if ("$($h.why)" -ne $why -or $deep) { Update-State $e { param($x) $x.baselineHold = @{ why = $why; at = (Now); deep = $deep } } }
    if ("$($h.why)" -ne $why) { "baseline stays $($b.name): $why" }; return
  }
  $s2 = Read-State $e
  if ((Get-BaselineBusy $e) -or [int]$s2.release.n -ne [int]$st.release.n -or @($s2.marks).Count -ne @($st.marks).Count) { return }
  $n = New-Mark $e (New-KitName baseline $e) 'baseline'
  Update-State $e { param($x) $x.Remove('baselineHold') }; Event $e 'baseline' @{ name = $n; from = $b.name; release = [int]$st.release.n }
  "mark ${n}: clean on release $($st.release.n) (no layer, lease or hold, seed and clean checks green, no unmerged migration): the new baseline (was $($b.name))"
}
# services[].init.donor (an env or lane id): the init copies that env's DB, so it must be a clean baseline (owner 2026-11-26:
# never a lane's live DB): checked before the copy (the donor's baseline is promoted first, unless a hold keeps it up) and again
# after it (-Copied <the init.creates path>): a lease or train that came during the copy fails the init; its marker goes (a
# file) or is renamed <marker>.tainted (a folder: nothing is deleted), so the next start runs the init again
function Assert-InitDonor([string]$e, $s, [switch]$Copied, [string]$Marker) {
  $d = "$($s.init.donor)"; if (-not $d) { return }
  $why = Get-BaselineBlock $d -Donor
  if ($why -and $Copied) {
    if ($Marker -and (Test-Path -LiteralPath $Marker -PathType Leaf)) { Remove-Item -LiteralPath $Marker -Force } elseif ($Marker -and (Test-Path -LiteralPath $Marker)) { Move-Item -LiteralPath $Marker "$($Marker.TrimEnd('\', '/')).tainted" -Force }
    throw "[$e] $($s.name): init failed: donor $d was used during the copy ($why): remove the copied data, then start again once $d is clean"
  }
  if ($why) { throw "[$e] $($s.name): init refused: donor $d is no clean baseline ($why): retry once it is (envy.ps1 up -Env $d -Services <its db> keeps it up without a lease), or name another init.donor" }
  if (-not $Copied) { foreach ($k in @(Update-Baseline $d (Read-State $d) -Checked)) { "[$d] $k" } }
}
