#Requires -Version 7
<#
orphans.ps1: ORPHAN WORK in bossy.ps1 supervise and health (dot-sourced by bossy.ps1 from skills/bossy/adapters/; owner 2026-12-03
"it could happen with any agent, how kit missed it?"): work a gone agent left only on disk is rescued by the script, no model needed.
- A kit worktree (never the main clone) with dirty files or unpushed commits, no live board row (beat within idle.graceMinutes)
  claiming it, running its run or named for its branch, untouched idle.graceMinutes: recorded in <state>/orphans/<name>.json
  (files, what was done, the relaunch prompt); untouched supervise.stuckMinutes too: supervise -AutoFix commits it as WIP (hooks
  run; refused: a patch in <state>/wip-patches) and pushes it to its own origin branch (never the kit branch).
- A pool slot lease with no live holder past the grace (supervise -AutoFix, Invoke-KitOrphanSlot): its work to origin wip/<branch>
  (lib.ps1 Push-KitWipSnapshot, also run by every crafty.ps1 checkpoint -Dir), a record with the relaunch line, then wt release.
- An origin kit/* branch with commits not on the kit branch, no worktree, no live row, its last commit idle.graceMinutes old: ACT.
- Never committed: secret-named untracked files; a merge, cherry-pick or rebase in progress (record only). Paused rows and rows
  whose process lives count as live. A kit/* branch of another author (shared origin) is not this person's.
- Unpushed = on no origin ref but its checkpoint copy wip/<branch> (pushed under another name is pushed). A record stays an ACT
  ORPHAN (and a SessionStart health line, bossy E13) until its branch is on the kit branch, gone, or its tip on an origin ref not
  its own or its rescue's. Its
  relaunch is a ready Agent call: the dead board row's type, run, checkpoint and handoff; no row (a kitty that never joined): kitty recover.
Usage: dot-sourced by bossy.ps1; supervise runs Get-KitSuperviseFlagsOrphans, health Get-KitHealthLinesOrphans.
Exit codes: none (functions only).
Sections: L22 orphans
#>
# ---- orphans: find, rescue, record, flag
function Get-KitOrphanBase([string]$Kit) {
  $kb = "$(Get-KitSetting 'kitBranch' '')".Trim(); if (-not $kb) { $kb = "$(git -C $Kit symbolic-ref -q --short refs/remotes/origin/HEAD 2>$null)".Trim() -replace '^origin/' }
  if ($kb) { $kb } else { 'main' }
}
# a live board row claims the worktree or runs the run its folder or branch names
function Test-KitOrphanLive([string]$Path, [string]$Branch, $Rows) {
  $full = { param($x) try { [IO.Path]::GetFullPath("$x").TrimEnd('\', '/').ToLower() } catch { "$x".ToLower() } }
  $p = if ($Path) { & $full $Path }; $names = @($(if ($Path) { (Split-Path $Path -Leaf) -replace '-?\.claude$' }), ($Branch -replace '^kit/') | Where-Object { $_ })
  [bool]@($Rows | Where-Object { "$($_.run)" -in $names -or ($p -and @(Split-KitList $_.worktrees | Where-Object { (& $full $_) -eq $p }).Count) }).Count
}
function Get-KitOrphanWork([datetime]$Now = (Get-Date), [switch]$AutoFix, [string]$Kit = $KitConf.Kit, $Board = $null, [double]$GraceMin = (Get-KitSetting 'idle.graceMinutes' 10), [double]$RescueMin = [math]::Max($GraceMin, [double](Get-KitParam 'supervise.stuckMinutes'))) {
  $base = Get-KitOrphanBase $Kit; $mainP = [IO.Path]::GetFullPath($Kit).TrimEnd('\', '/').ToLower()
  $all = @(if ($null -ne $Board) { $Board } else { Read-KitJsonFiles (Get-KitPath board) })
  $rows = @($all | Where-Object { $_.paused -or ($_.status -ne 'left' -and ((($_.holderPid -or $_.pid) -and (Test-KitHolder $_) -eq $true) -or ($_.beat -and ($Now - [datetime]$_.beat).TotalMinutes -lt $GraceMin))) })   # paused: it resumes; a live process mid-call
  $wts = [Collections.Generic.List[hashtable]]::new()
  foreach ($l in @(git -C $Kit worktree list --porcelain 2>$null)) { if ($l -like 'worktree *') { $wts.Add(@{ path = $l.Substring(9); branch = '' }) } elseif ($l -like 'branch refs/heads/*' -and $wts.Count) { $wts[-1].branch = $l.Substring(18) } }
  $seen = @{}
  foreach ($w in $wts) {
    $p = $w.path; $b = $w.branch; if ($b) { $seen[$b] = 1 }
    if ([IO.Path]::GetFullPath($p).TrimEnd('\', '/').ToLower() -eq $mainP -or -not (Test-Path -LiteralPath $p) -or -not $b -or $b -eq $base) { continue }
    $dirty = @(git -C $p status --porcelain -uall 2>$null | Where-Object { $_ })
    $ahead = [int]"$(git -C $p rev-list --count HEAD --not --exclude="origin/wip/$b" --remotes=origin 2>$null)"   # on no origin ref but its checkpoint copy (another name counts as pushed)
    if ((-not $dirty.Count -and -not $ahead) -or (Test-KitOrphanLive $p $b $rows)) { continue }
    $ts = @(@("$(if ($ahead) { git -C $p log -1 --format=%cI 2>$null })" | Where-Object { $_ } | ForEach-Object { [datetime]$_ }) + @($dirty | ForEach-Object { (Get-Item -LiteralPath (Join-Path $p (($_.Substring(3).Trim('"') -split ' -> ')[-1])) -ErrorAction SilentlyContinue).LastWriteTime } | Where-Object { $_ }))
    $min = if ($ts.Count) { [int]($Now - ($ts | Sort-Object -Descending)[0]).TotalMinutes } else { [int]$GraceMin }; if ($min -lt $GraceMin) { continue }
    $said = "$($dirty.Count) uncommitted file(s), $ahead unpushed commit(s)"; $fix = $AutoFix -and $ts.Count -and $min -ge $RescueMin; $pf = ''
    # never committed: a secret-named untracked file (it stays, named); a merge or cherry-pick in progress: record only
    $sec = @($dirty | Where-Object { $_.StartsWith('??') -and (Split-Path ($_.Substring(3).Trim('"')) -Leaf) -match '\.(pem|key|p12|pfx|jks|keystore)$|^\.env(\.|$)|^id_(rsa|ed25519|ecdsa)$|(?i)secret|credential|token' })
    $gd = "$(git -C $p rev-parse --absolute-git-dir 2>$null)".Trim(); $add = @($dirty | Where-Object { $_ -notin $sec } | ForEach-Object { ($_.Substring(3).Trim('"') -split ' -> ')[-1] })
    if (@($dirty | Where-Object { $_.Substring(0, 2) -match 'U|AA|DD' }).Count -or ($gd -and @('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REBASE_HEAD' | Where-Object { Test-Path -LiteralPath (Join-Path $gd $_) }).Count)) { $fix = $false; $said += '; mid-merge: record only' }
    if ($sec.Count) { $said += "; kept untracked $(@($sec | ForEach-Object { $_.Substring(3) }) -join ', ') (secret-named)" }
    if ($fix) {
      if ($add.Count) { $null = git -C $p add -A -- @add 2>&1; $cev = if (Get-Command Set-KitCommitEnv -ErrorAction SilentlyContinue) { Set-KitCommitEnv }
        $co = @(git -C $p commit -q -m "wip(orphan): $b rescued by supervise ($($add.Count) file(s), idle $min min)" 2>&1); $rc = $LASTEXITCODE; if ($cev) { Restore-KitCommitEnv $cev }
        if ($rc) { $pf = Join-Path (Get-KitPath wip-patches -Create) "$($b -replace '[^\w.-]', '_')~orphan.patch"; git -C $p diff --cached --binary --output="$pf" 2>$null; git -C $p reset -q 2>$null; $said = "WIP commit refused (exit $rc), patch $pf" } else { $ahead++ } }
      if ($ahead) { $po = @(git -C $p push -q origin "HEAD:refs/heads/$b" 2>&1); $said = if ($LASTEXITCODE) { "$said; push refused: $("$($po | Select-Object -Last 1)".Trim())" } else { "$said; WIP pushed to origin/$b" } }
    }
    $dead = @($all | Where-Object { $_ -notin $rows -and (Test-KitOrphanLive $p $b @($_)) } | Sort-Object { "$($_.status)" -ne 'left' }, { "$($_.beat)" } -Descending)[0]   # the coordinator's agent that died here (a cleanly left row last)
    $dRun = if ($dead.run) { " -Run $($dead.run)" } else { '' }   # a row can have no run
    $rl = if ($dead.agent) { Format-KitOrphanAgent "$(if ($dead.type) { $dead.type } else { 'kitty' })" "resume $(if ($dead.run) { $dead.run } else { $dead.agent })" "Resume $(if ($dead.run) { "run $($dead.run) of " })$($dead.agent) ($($dead.subject)): it died with unlanded work ($said). Read first: & $($KitCmd.dev) checkpoint -Agent $($dead.agent)$dRun -Read$(if ($dead.handoff) { " and its handoff $($dead.handoff)" }); its kind and next step are there. Continue in its worktree $p (branch $b; board check -Worktree claims it), never a second one; land through bossy.ps1 land take." }
      else { Format-KitOrphanAgent kitty "recover orphan $b" "Kind recover. Orphan $(Split-Path $p -Leaf): branch $b ($p), no board row: $said. Compare with origin/$base, then land, fold or drop it with the reason; remove its worktree and branch." }
    Save-KitOrphan ([ordered]@{ name = Split-Path $p -Leaf; kind = 'kit worktree'; path = $p; branch = $b; agent = "$($dead.agent)"; files = @($dirty | ForEach-Object { $_.Substring(3) }); idleMin = $min; done = $said; rescued = [bool]$fix; patch = $pf; relaunch = $rl }) | Out-Null
  }
  $me = "$(git -C $Kit config user.email 2>$null)".Trim()   # a shared kit origin: only this person's branches
  foreach ($r in @(git -C $Kit for-each-ref --format='%(refname:short) %(committerdate:iso-strict) %(authoremail)' refs/remotes/origin/kit/ 2>$null)) {
    $rb, $rt, $ra = "$r" -split ' ', 3; $b = $rb -replace '^origin/'; if ($seen[$b] -or ($me -and $ra.Trim('<', '>') -ne $me) -or (Test-KitOrphanLive '' $b $rows)) { continue }
    $min = [int]($Now - [datetime]$rt).TotalMinutes; $n = [int]"$(git -C $Kit rev-list --count "origin/$base..$rb" 2>$null)"; if (-not $n -or $min -lt $GraceMin) { continue }
    Save-KitOrphan ([ordered]@{ name = $b -replace '/', '-'; kind = 'kit branch'; path = ''; branch = $b; files = @(); idleMin = $min; done = "$n commit(s) not on $base"; rescued = $false
      relaunch = Format-KitOrphanAgent kitty "recover orphan $b" "Kind recover. Orphan branch $rb, $n commit(s) not on origin/$base, idle $([int]($min / 60)) h: land, fold or drop it with the reason, then delete the branch." }) | Out-Null
  }
}
# a pool slot lease with no live holder past the grace (supervise -AutoFix): its work goes to origin wip/<branch> and is
# recorded with the relaunch line, only then wt release frees the slot (WIP commit on its branch, else parked)
function Invoke-KitOrphanSlot($Ls) {
  $wipR = if ($Ls.branch -and (Test-Path -LiteralPath "$($Ls.path)")) { Push-KitWipSnapshot "$($Ls.path)" 'orphan' }
  if ($wipR -match '^wip: (pushed|push refused|origin/wip/.* already)') { $tf = "$(git -C "$($Ls.path)" rev-parse --path-format=absolute --git-path claude-target 2>$null)".Trim()   # the slot's own target (wt lease), else origin/HEAD
    $null = Save-KitOrphan ([ordered]@{ name = "$($Ls.slot)-$($Ls.branch)" -replace '\W+', '-'; kind = 'pool slot'; path = ''; slot = "$($Ls.path)"; repo = "$($Ls.repo)"; branch = "$($Ls.branch)"
      target = if ($tf -and (Test-Path -LiteralPath $tf)) { "$(Get-Content -LiteralPath $tf -TotalCount 1)".Trim() } else { "$(git -C "$($Ls.repo)" symbolic-ref -q --short refs/remotes/origin/HEAD 2>$null)".Trim() -replace '^origin/' }; files = @(git -C "$($Ls.path)" status --porcelain 2>$null | Where-Object { $_ } | ForEach-Object { $_.Substring(3) }); idleMin = [int]$Ls.graceMin; done = $wipR; rescued = $wipR -notmatch 'refused'; patch = ''
      relaunch = Format-KitOrphanAgent "$(if ("$($Ls.agent)" -match '^([a-z]+)-') { $Matches[1] } else { 'devy' })" "resume $($Ls.agent)" "Resume $($Ls.agent) from its checkpoint (& $($KitCmd.dev) checkpoint -Agent $($Ls.agent) -Read): crafty.ps1 wt lease -Branch $($Ls.branch) -Repo $(Split-Path "$($Ls.repo)" -Leaf) -Agent <new id> gets the slot back with its WIP commit; origin/wip/$($Ls.branch) holds the same work." }) }
  $r = Invoke-KitLeaseReason "reclaim: no live holder for $($Ls.graceMin) min" { & $KitCmd.dev wt release -Dir $Ls.path 2>&1 | Select-Object -Last 1 }
  "$(if ($wipR) { "$wipR; " })$r"
}
# the ACT line's relaunch: a ready Agent call the coordinator runs as is (owner 2026-12-03: recovery needs no recovery job)
function Format-KitOrphanAgent([string]$Type, [string]$Desc, [string]$Prompt) { "Agent($([ordered]@{ subagent_type = $Type; description = $Desc; prompt = $Prompt } | ConvertTo-Json -Compress))" }
# one record per orphan, kept until its branch lands or goes; returns the file
function Save-KitOrphan($Rec) {
  $f = Join-Path (Get-KitPath orphans -Create) "$($Rec.name -replace '[^\w.-]', '_').json"; $old = if (Test-Path -LiteralPath $f) { try { Get-Content -LiteralPath $f -Raw | ConvertFrom-Json } catch { } }
  $Rec.since = if ($old.since) { "$($old.since)" } else { Get-KitStamp }; Write-KitAtomic $f ($Rec | ConvertTo-Json -Depth 4); $f
}
# open records: one with no dirty worktree or patch left and its branch on the kit branch (or gone) is closed (removed)
function Get-KitOrphanRecords([string]$Kit = $KitConf.Kit) {
  $base = Get-KitOrphanBase $Kit
  foreach ($f in @(Get-ChildItem (Get-KitPath orphans) -Filter '*.json' -File -ErrorAction SilentlyContinue)) {
    $o = try { Get-Content -LiteralPath $f.FullName -Raw | ConvertFrom-Json } catch { continue }; $repo = if ($o.repo) { "$($o.repo)" } else { $Kit }
    $refs = @("refs/remotes/origin/$($o.branch)", "refs/heads/$($o.branch)", "refs/remotes/origin/wip/$($o.branch)" | Where-Object { git -C $repo rev-parse -q --verify $_ 2>$null })   # wip: until checkpoint -Step done deletes it
    $tgt = if ($o.target) { "$($o.target)" } else { $base }
    $left = ($o.path -and (Test-Path -LiteralPath "$($o.path)") -and @(git -C "$($o.path)" status --porcelain 2>$null).Count) -or ($o.patch -and (Test-Path -LiteralPath "$($o.patch)"))
    # a kit worktree whose tip is on an origin ref other than its own or its rescue's (pushed under another name): nothing to lose
    $onOrigin = $o.kind -eq 'kit worktree' -and (git -C $repo rev-parse -q --verify "refs/heads/$($o.branch)" 2>$null) -and -not [int]"$(git -C $repo rev-list --count "refs/heads/$($o.branch)" --not --exclude="origin/$($o.branch)" --exclude="origin/wip/$($o.branch)" --remotes=origin 2>$null)"
    if (-not $left -and ($onOrigin -or -not $refs.Count -or -not @($refs | Where-Object { [int]"$(git -C $repo rev-list --count "origin/$tgt..$_" 2>$null)" }).Count)) { Remove-Item -LiteralPath $f.FullName -Force; continue }
    $o | Add-Member -Force NoteProperty file $f.FullName; $o
  }
}
function Get-KitSuperviseFlagsOrphans([switch]$AutoFix, [datetime]$At = (Get-Date), [string]$Kit = $KitConf.Kit, $Board = $null) {
  if (-not $Kit) { return }
  Get-KitOrphanWork -Now $At -AutoFix:$AutoFix -Kit $Kit -Board $Board
  foreach ($o in @(Get-KitOrphanRecords $Kit)) { $age = [int]($At - [datetime]$o.since).TotalMinutes + [int]$o.idleMin
    [pscustomobject]@{ level = 'ACT'; what = "ORPHAN: $($o.kind) $($o.name) ($($o.branch)), idle $age min: $($o.done)"; kind = 'ORPHAN'; who = "$($o.name)"; age = "$age min"; problem = "$($o.done)"
      action = "$($o.relaunch) (record $($o.file))" } }
}
# bossy.ps1 status -Agents: each board row that claims to run vs what lives. A subagent shares its session's process, so the holder
# alone proves nothing: live = a beat or transcript write within idle.graceMinutes; STALLED = its session lives, the agent is silent;
# DEAD = holder gone too (its work: supervise ORPHAN)
function Get-KitStatusAgents([datetime]$Now = (Get-Date), $Board = $null, [double]$GraceMin = (Get-KitSetting 'idle.graceMinutes' 10)) {
  foreach ($r in @(@(if ($null -ne $Board) { $Board } else { Read-KitJsonFiles (Get-KitPath board) }) | Where-Object { "$($_.status)" -ne 'left' } | Sort-Object { "$($_.run)" }, { "$($_.agent)" })) {
    $h = if ($r.holderPid -or $r.pid) { Test-KitHolder $r }; $bm = if ($r.beat) { [int]($Now - [datetime]$r.beat).TotalMinutes }
    $tm = if ($r.transcript -and (Test-Path -LiteralPath "$($r.transcript)")) { [int]($Now - (Get-Item -LiteralPath "$($r.transcript)").LastWriteTime).TotalMinutes }
    $st = if ($r.paused) { 'paused' } elseif (@(@($bm, $tm) | Where-Object { $null -ne $_ -and $_ -lt $GraceMin }).Count) { 'live' } elseif ($h -eq $true) { 'STALLED' } elseif ($h -eq $false -or $null -ne $bm) { 'DEAD' } else { 'unknown' }
    [pscustomobject]@{ agent = "$($r.agent)"; run = "$($r.run)"; claims = "$($r.status)"; state = $st; holder = $(if ($null -eq $h) { '?' } elseif ($h) { 'alive' } else { 'gone' }); beatMin = $bm; transcriptMin = $tm; worktrees = "$(@($r.worktrees) -join ', ')" }
  }
}
function Format-KitStatusAgents($Rows) {
  if (-not @($Rows).Count) { return 'agents: no board row claims to run' }
  '{0,-28} {1,-24} {2,-8} {3,-7} {4,-6} {5}' -f 'agent', 'run', 'state', 'holder', 'beat', 'transcript'
  foreach ($x in $Rows) { '{0,-28} {1,-24} {2,-8} {3,-7} {4,-6} {5}' -f $x.agent, $x.run, $x.state, $x.holder, $(if ($null -ne $x.beatMin) { "$($x.beatMin)m" } else { '-' }), $(if ($null -ne $x.transcriptMin) { "$($x.transcriptMin)m" } else { '-' }) }
  $bad = @($Rows | Where-Object state -in 'DEAD', 'STALLED'); if ($bad.Count) { "$($bad.Count) claim to run but are silent: bossy.ps1 supervise rescues their work (ORPHAN) and prints the relaunch" }
}
# SessionStart: a dead session's orphans are seen by the next one
function Get-KitHealthLinesOrphans([string]$Kit = $KitConf.Kit) { $n = @(Get-KitOrphanRecords $Kit); if ($n.Count) { "ORPHAN WORK: $($n.Count) open ($(@($n | Select-Object -First 4 | ForEach-Object { "$($_.name) $($_.branch)" }) -join ', ')): relaunch each from its record (bossy.ps1 supervise lists the prompts)" } }
