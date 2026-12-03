#Requires -Version 7
<#
orphans.tests.ps1: ORPHAN WORK (owner 2026-12-03): a killed agent's kit worktree is rescued by supervise -AutoFix with no model
(WIP commit, push to its own branch, record, ACT with the relaunch prompt, health line); a live row keeps it; fresh work waits; an
idle origin kit/* branch is flagged; a landed branch closes its record.
Usage: pwsh -NoProfile -File <kit>/tests/orphans.tests.ps1 (or tests/kit-tests.ps1 -Area orphans).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/bossy/adapters/orphans.ps1')
$k = New-TestKit orphans; $O = Join-Path $k 'skills/bossy/bossy.ps1'
$orR = Join-Path (Kd) 'or'; $orG = Join-Path $orR 'origin.git'; $orC = Join-Path $orR 'kit'; $null = New-Item -ItemType Directory -Force $orR
$null = git init -q --bare -b main $orG 2>&1; $null = git clone -q $orG $orC 2>&1; git -C $orC config user.name t; git -C $orC config user.email t@t
git -C $orC commit -q --allow-empty -m init; $null = git -C $orC push -q origin main 2>&1; git -C $orC remote set-head origin main
# a killed kitty (board row left working, beat 3 h old), a live one (fresh beat, its run), a young one (file written now)
# a paused one (row left, paused), one mid-merge (record only); the dead one also left a secret-named .env (never committed)
foreach ($orN in 'dead', 'live', 'young', 'paused', 'merge') { $null = git -C $orC worktree add -q -b "kit/$orN" (Join-Path $orR "$orN-.claude") 2>&1
  foreach ($orF in @((Join-Path $orR "$orN-.claude/x.txt")) + @(if ($orN -eq 'dead') { Join-Path $orR 'dead-.claude/.env' })) { 'wip' | Set-Content $orF; if ($orN -ne 'young') { (Get-Item $orF).LastWriteTime = (Get-Date).AddHours(-3) } } }
'x' | Set-Content (Join-Path "$(git -C (Join-Path $orR 'merge-.claude') rev-parse --absolute-git-dir)" 'MERGE_HEAD')
# an origin branch 3 days old with a commit not on main, no worktree
$env:GIT_COMMITTER_DATE = (Get-Date).AddDays(-3).ToString('o'); $null = git -C $orC commit -q --allow-empty -m old; $null = git -C $orC push -q origin HEAD:refs/heads/kit/old 2>&1; git -C $orC reset -q --hard origin/main; Remove-Item Env:GIT_COMMITTER_DATE
$null = git -C $orC fetch -q origin 2>&1
$orBoard = @(@{ status = 'working'; agent = 'kitty-dead'; run = 'dead'; beat = (Get-Date).AddHours(-3).ToString('o') }, @{ status = 'working'; agent = 'kitty-live'; run = 'live'; beat = (Get-Date).ToString('o') },
  @{ status = 'left'; paused = $true; agent = 'kitty-paused'; run = 'paused'; beat = (Get-Date).AddHours(-3).ToString('o') })
$orOut = & { . $O
  $p0 = @(Get-KitSuperviseFlagsOrphans -Kit $orC -Board $orBoard | Where-Object what -match 'kit/dead'); $p1 = @(Get-KitOrphanRecords $orC | Where-Object { $_.branch -eq 'kit/dead' -and -not $_.rescued })
  $a = @(Get-KitSuperviseFlagsOrphans -AutoFix -Kit $orC -Board $orBoard)
  $recs = @(Get-KitOrphanRecords $orC); $dr = @($recs | Where-Object branch -eq 'kit/dead')[0]
  $h = Get-KitHealthLinesOrphans $orC
  $ds = "$(git -C (Join-Path $orR 'dead-.claude') status --porcelain)"; Remove-Item (Join-Path $orR 'dead-.claude/.env'); $null = git -C $orC push -q origin kit/dead:main 2>&1; $null = git -C $orC push -q origin :kit/old 2>&1; $null = git -C $orC fetch -q --prune origin 2>&1
  [pscustomobject]@{ act = @($a | ForEach-Object { "$($_.level) $($_.what) => $($_.action)" }); recs = @($recs | ForEach-Object { "$($_.kind)|$($_.branch)|$($_.rescued)" }); dead = $dr; health = "$h"; pre = "$($p0.Count)$($p1.Count)"; ds = $ds; after = @(Get-KitOrphanRecords $orC | ForEach-Object branch) } }
$orTop = "$(git -C $orG log -1 --format=%s kit/dead 2>$null)"
Expect "orphans: a killed kitty's dirty worktree is WIP-committed and pushed to its own branch, recorded, ACT with the relaunch prompt; a secret-named file stays untracked ($($orOut.ds))" (
  $orTop -match '^wip\(orphan\): kit/dead rescued by supervise' -and "$(git -C $orG show --name-only --format= kit/dead)".Trim() -eq 'x.txt' -and $orOut.ds -eq '?? .env' -and
  $orOut.dead.rescued -and $orOut.dead.done -match 'kept untracked \.env .*WIP pushed to origin/kit/dead' -and $orOut.pre -eq '11' -and
  @($orOut.act | Where-Object { $_ -match '^ACT ORPHAN: kit worktree dead-\.claude \(kit/dead\).*=> Agent kitty: Kind recover\. Orphan dead-\.claude' }).Count -eq 1)
Expect "orphans: a live row's, a paused row's and a young worktree are left alone; a mid-merge one is recorded, never committed ($($orOut.recs -join ', '))" (
  -not @($orOut.recs | Where-Object { $_ -match 'kit/(live|young|paused)' }).Count -and @('live', 'young', 'paused', 'merge' | Where-Object { git -C (Join-Path $orR "$_-.claude") status --porcelain }).Count -eq 4 -and $orOut.recs -contains 'kit worktree|kit/merge|False')
Expect "orphans: an idle origin kit/* branch with commits not on main is an ACT ORPHAN; health prints open records ($($orOut.health))" (
  $orOut.recs -contains 'kit branch|kit/old|False' -and @($orOut.act | Where-Object { $_ -match '^ACT ORPHAN: kit branch kit-old .*1 commit\(s\) not on main' }).Count -eq 1 -and $orOut.health -match '^ORPHAN WORK: 3 open')
Expect "orphans: a record closes once its branch is on main or gone and no dirty work is left ($($orOut.after -join ','))" ("$($orOut.after)" -eq 'kit/merge')
Remove-TestKit $k
Complete-Tests
