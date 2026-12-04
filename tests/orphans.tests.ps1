#Requires -Version 7
<#
orphans.tests.ps1: ORPHAN WORK (owner 2026-12-03): a killed agent's kit worktree is rescued by supervise -AutoFix with no model
(WIP commit, push to its own branch, record, ACT with the relaunch prompt, health line); a live row keeps it; fresh work waits; an
idle origin kit/* branch is flagged; a landed branch, or one pushed under another name, closes its record.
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
# a paused one (row left, paused), one mid-merge (record only), a kill test: a kitty that never joined the board (no row);
# the dead one also left a secret-named .env (never committed)
foreach ($orN in 'dead', 'live', 'young', 'paused', 'merge', 'norow') { $null = git -C $orC worktree add -q -b "kit/$orN" (Join-Path $orR "$orN-.claude") 2>&1
  foreach ($orF in @((Join-Path $orR "$orN-.claude/x.txt")) + @(if ($orN -eq 'dead') { Join-Path $orR 'dead-.claude/.env' })) { 'wip' | Set-Content $orF; if ($orN -ne 'young') { (Get-Item $orF).LastWriteTime = (Get-Date).AddHours(-3) } } }
'x' | Set-Content (Join-Path "$(git -C (Join-Path $orR 'merge-.claude') rev-parse --absolute-git-dir)" 'MERGE_HEAD')
# an origin branch 3 days old with a commit not on main, no worktree
$env:GIT_COMMITTER_DATE = (Get-Date).AddDays(-3).ToString('o'); $null = git -C $orC commit -q --allow-empty -m old; $null = git -C $orC push -q origin HEAD:refs/heads/kit/old 2>&1; git -C $orC reset -q --hard origin/main; Remove-Item Env:GIT_COMMITTER_DATE
$null = git -C $orC fetch -q origin 2>&1
$orBoard = @(@{ status = 'working'; type = 'kitty'; agent = 'kitty-dead'; run = 'dead'; subject = 'sub d'; handoff = 'C:/h/ho.md'; beat = (Get-Date).AddHours(-3).ToString('o') }, @{ status = 'working'; agent = 'kitty-live'; run = 'live'; beat = (Get-Date).ToString('o') },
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
  @($orOut.act | Where-Object { $_ -match '^ACT ORPHAN: kit worktree dead-\.claude \(kit/dead\).*=> Agent\(\{"subagent_type":"kitty","description":"resume dead","prompt":"Resume run dead of kitty-dead \(sub d\): .*checkpoint -Agent kitty-dead -Run dead -Read and its handoff C:/h/ho\.md.*worktree .*dead-\.claude \(branch kit/dead' }).Count -eq 1)
Expect "orphans: kill test: a kitty with no board row is rescued, its ACT a ready kitty recover call" (
  $orOut.recs -contains 'kit worktree|kit/norow|True' -and "$(git -C $orG show --name-only --format= kit/norow)".Trim() -eq 'x.txt' -and
  @($orOut.act | Where-Object { $_ -match '^ACT ORPHAN: kit worktree norow-\.claude .*=> Agent\(\{"subagent_type":"kitty","description":"recover orphan kit/norow","prompt":"Kind recover\. Orphan norow-\.claude: branch kit/norow .*no board row' }).Count -eq 1)
Expect "orphans: a live row's, a paused row's and a young worktree are left alone; a mid-merge one is recorded, never committed ($($orOut.recs -join ', '))" (
  -not @($orOut.recs | Where-Object { $_ -match 'kit/(live|young|paused)' }).Count -and @('live', 'young', 'paused', 'merge' | Where-Object { git -C (Join-Path $orR "$_-.claude") status --porcelain }).Count -eq 4 -and $orOut.recs -contains 'kit worktree|kit/merge|False')
Expect "orphans: an idle origin kit/* branch with commits not on main is an ACT ORPHAN; health prints open records ($($orOut.health))" (
  $orOut.recs -contains 'kit branch|kit/old|False' -and @($orOut.act | Where-Object { $_ -match '^ACT ORPHAN: kit branch kit-old .*1 commit\(s\) not on main' }).Count -eq 1 -and $orOut.health -match '^ORPHAN WORK: 4 open')
Expect "orphans: a record closes once its branch is on main or gone and no dirty work is left ($($orOut.after -join ','))" ("$($orOut.after)" -eq 'kit/merge kit/norow')
# a clean worktree pushed under another name (wip/pushed as wip/kit/pushed, 3 h old): no record, no rescue push; an old record of it closes
$puW = Join-Path $orR 'pushed-.claude'; $null = git -C $orC worktree add -q -b wip/pushed $puW origin/main 2>&1
$env:GIT_COMMITTER_DATE = (Get-Date).AddHours(-3).ToString('o'); $null = git -C $puW commit -q --allow-empty -m pu 2>&1; Remove-Item Env:GIT_COMMITTER_DATE
$null = git -C $puW push -q origin HEAD:refs/heads/wip/kit/pushed 2>&1
# a dead agent's clean kit/ck2 whose commit is only in its checkpoint copy origin/wip/kit/ck2: still an orphan, rescued, its record open
$c2W = Join-Path $orR 'ck2-.claude'; $null = git -C $orC worktree add -q -b kit/ck2 $c2W origin/main 2>&1
$env:GIT_COMMITTER_DATE = (Get-Date).AddHours(-3).ToString('o'); $null = git -C $c2W commit -q --allow-empty -m c2 2>&1; Remove-Item Env:GIT_COMMITTER_DATE
$null = git -C $c2W push -q origin HEAD:refs/heads/wip/kit/ck2 2>&1; $null = git -C $orC fetch -q origin 2>&1
$puOut = & { . $O; $puF = Join-Path (Get-KitPath orphans -Create) 'pushed-.claude.json'; $null = Get-KitOrphanWork -AutoFix -Kit $orC -Board $orBoard; $made = Test-Path -LiteralPath $puF
  $null = Save-KitOrphan ([ordered]@{ name = 'pushed-.claude'; kind = 'kit worktree'; path = $puW; branch = 'wip/pushed'; files = @(); idleMin = 200; done = '1 unpushed commit(s)'; rescued = $true; patch = ''; relaunch = '' })
  $recs = @(Get-KitOrphanRecords $orC); [pscustomobject]@{ made = $made; open = @($recs | Where-Object branch -eq 'wip/pushed').Count; kept = Test-Path -LiteralPath $puF; c2 = @($recs | Where-Object branch -eq 'kit/ck2' | ForEach-Object { "$($_.rescued)" }) -join ',' } }
Expect "orphans: a clean worktree pushed under another name is no orphan and its old record closes (made $($puOut.made), open $($puOut.open))" (
  -not $puOut.made -and -not "$(git -C $orG branch --list 'wip/pushed')" -and $puOut.open -eq 0 -and -not $puOut.kept)
Expect "orphans: work only in its checkpoint copy origin/wip/<branch> is rescued to origin/<branch>, its record stays open (rescued $($puOut.c2))" (
  $puOut.c2 -eq 'True' -and "$(git -C $orG log -1 --format=%s kit/ck2 2>$null)" -eq 'c2')
$null = git -C $orC push -q origin :wip/kit/pushed :wip/kit/ck2 2>&1   # the checkpoint check below expects no origin wip/*
# checkpoint -Dir (any agent): the worktree as it is goes to origin wip/<branch>; branch, index and files untouched; a secret stays out; done deletes it
$ckW = Join-Path $orR 'ck'; $null = git -C $orC worktree add -q -b feat/ck $ckW 2>&1; 'c' | Set-Content "$ckW/conf.json"; $null = git -C $ckW add conf.json; $null = git -C $ckW commit -q -m conf 2>&1; Move-Item "$ckW/conf.json" "$ckW/db-credential.json"   # a rename into a secret name
'a' | Set-Content "$ckW/a.txt"; 'k' | Set-Content "$ckW/api-token.json"; $ckH = "$(git -C $ckW rev-parse HEAD)"
$ck1 = (Invoke-TestScript (Join-Path $k 'skills/crafty/crafty.ps1') checkpoint -Agent devy-ck -Run ck -Step loop -Dir $ckW).out; $ck2 = (Invoke-TestScript (Join-Path $k 'skills/crafty/crafty.ps1') checkpoint -Agent devy-ck -Run ck -Step mr -Dir $ckW).out
$ckF = "$(git -C $orG show --name-only --no-renames --format= wip/feat/ck 2>$null)".Trim() -replace '\s+', ' '; $ckSt = "$(git -C $ckW status --porcelain)"
$ck3 = (Invoke-TestScript (Join-Path $k 'skills/crafty/crafty.ps1') checkpoint -Agent devy-ck -Run ck -Step done -Dir $ckW).out
Expect "checkpoint: WIP snapshot pushed to origin wip/<branch> (no secret-named file), HEAD and files untouched, repeat skipped, done deletes it ($ckF | $ckSt)" (
  $ck1 -match 'wip: pushed origin/wip/feat/ck [0-9a-f]{8}' -and $ckF -eq 'a.txt conf.json' -and "$(git -C $ckW rev-parse HEAD)" -eq $ckH -and $ckSt -match '\?\? a\.txt' -and $ckSt -match '\?\? db-credential\.json' -and $ck2 -match 'already at' -and
  $ck3 -match 'wip: origin/wip/feat/ck deleted' -and -not "$(git -C $orG branch --list 'wip/*')")
# wt remove of a branch with nothing to lose takes its origin wip/<branch> along (owner 2026-12-03)
$rmW = Join-Path $orR 'rm'; $null = git -C $orC worktree add -q -b feat/rm $rmW 2>&1; 'r' | Set-Content "$rmW/r.txt"
$null = Invoke-TestScript (Join-Path $k 'skills/crafty/crafty.ps1') checkpoint -Agent devy-rm -Run rm -Step loop -Dir $rmW
# its file is on the branch and the branch is merged: the snapshot holds nothing else
$null = git -C $rmW add r.txt; $null = git -C $rmW commit -q -m r 2>&1; $null = git -C $rmW push -q -f origin HEAD:main 2>&1; $null = git -C $orC fetch -q origin 2>&1
$rmPre = "$(git -C $orG branch --list 'wip/feat/rm')"; $rm1 = "$((Invoke-TestScript (Join-Path $k 'skills/crafty/crafty.ps1') wt remove -Dir $rmW -Repo $orC).out)"
Expect "wt remove: a deleted branch takes its origin wip/<branch> along ($rm1)" ($rmPre -match 'wip/feat/rm' -and $rm1 -match 'wip: origin/wip/feat/rm deleted \(merged\)' -and -not "$(git -C $orG branch --list 'wip/feat/rm')")
# a snapshot file the branch never had (dropped by wt remove -Force) keeps the snapshot: its last copy (revy 2026-12-03)
$rkW = Join-Path $orR 'rk'; $null = git -C $orC worktree add -q -b feat/rk $rkW 2>&1; 'q' | Set-Content "$rkW/q.txt"
$null = Invoke-TestScript (Join-Path $k 'skills/crafty/crafty.ps1') checkpoint -Agent devy-rk -Run rk -Step loop -Dir $rkW; Remove-Item "$rkW/q.txt"
$rk1 = "$((Invoke-TestScript (Join-Path $k 'skills/crafty/crafty.ps1') wt remove -Dir $rkW -Repo $orC -Force).out)"
Expect "wt remove: a snapshot file the deleted branch never had keeps origin wip/<branch> ($rk1)" ($rk1 -match 'wip: origin/wip/feat/rk kept' -and "$(git -C $orG branch --list 'wip/feat/rk')")
# kill test (devy with a dirty slot): its lease has no live holder past the grace -> supervise -AutoFix pushes the work, records it, then frees the slot
$slW = Join-Path $orR 'slot'; $null = git -C $orC worktree add -q -b feat/slot $slW 2>&1; 'b' | Set-Content "$slW/b.txt"
'rel' | Set-Content "$(git -C $slW rev-parse --path-format=absolute --git-path claude-target)"; $null = git -C $orC push -q origin main:rel 2>&1; $null = git -C $orC fetch -q origin 2>&1   # the slot's target, not origin/HEAD
$slOut = & { . $O; $old = (Get-Date).AddHours(-3).ToString('o')
  $ls = [pscustomobject]@{ slot = 'kit·Falcon'; n = 1; repo = $orC; path = $slW; branch = 'feat/slot'; since = $old; agent = 'devy-dead'; session = 's-dead'; holderPid = 999999; seen = $old; graceMin = 10 }
  Write-KitAtomic (Join-Path (Get-KitPath wt-slots -Create) 'falcon-kit.json') ($ls | ConvertTo-Json)
  $f = Invoke-KitOrphanSlot $ls; $rc = @(Get-KitOrphanRecords $orC | Where-Object kind -eq 'pool slot')[0]
  $null = git -C $slW switch -q -c feat/slot2 2>&1; 'c' | Set-Content "$slW/c.txt"; $null = Invoke-KitOrphanSlot ([pscustomobject]@{ slot = 'kit·Falcon'; repo = $orC; path = $slW; branch = 'feat/slot2'; agent = 'devy-dead2'; graceMin = 10 })
  [pscustomobject]@{ f = "$f"; rc = $rc; two = @(Get-KitOrphanRecords $orC | Where-Object kind -eq 'pool slot' | ForEach-Object branch | Sort-Object) -join ','; lease = Test-Path (Join-Path (Get-KitPath wt-slots) 'falcon-kit.json'); head = "$(git -C $slW log -1 --format=%s 2>$null)" } }
Expect "orphans: a dead devy's dirty slot: work on origin wip/feat/slot, a pool-slot record with the relaunch line, then the slot freed ($($slOut.f))" (
  "$(git -C $orG show --name-only --format= wip/feat/slot 2>$null)".Trim() -eq 'b.txt' -and $slOut.rc.done -match 'pushed origin/wip/feat/slot' -and $slOut.rc.relaunch -match '^Agent\(\{"subagent_type":"devy","description":"resume devy-dead","prompt":"Resume devy-dead from its checkpoint.*wt lease -Branch feat/slot' -and
  -not $slOut.lease -and $slOut.f -match '^wip: pushed .*; ' -and $slOut.rc.target -eq 'rel' -and $slOut.two -eq 'feat/slot,feat/slot2')
# status -Agents: a row claiming to run whose session lives but beat + transcript are old = STALLED; holder gone = DEAD
$saOut = & { . $O; $old = (Get-Date).AddHours(-2).ToString('o')
  $sb = @([pscustomobject]@{ status = 'working'; agent = 'a-live'; run = 'r'; beat = (Get-Date).ToString('o') }, [pscustomobject]@{ status = 'working'; agent = 'b-stall'; run = 'r'; beat = $old; holderPid = $PID },
    [pscustomobject]@{ status = 'working'; agent = 'c-dead'; run = 'r'; beat = $old }, [pscustomobject]@{ status = 'left'; agent = 'd-left'; run = 'r'; beat = $old })
  function Test-KitHolder($R) { if ($R.holderPid) { $true } else { $null } }
  $x = @(Get-KitStatusAgents -Board $sb); [pscustomobject]@{ s = @($x | ForEach-Object { "$($_.agent)=$($_.state)" }) -join ','; t = @(Format-KitStatusAgents $x)[-1] } }
Expect "status -Agents: live, STALLED (session alive, agent silent), DEAD; left rows skipped ($($saOut.s))" ($saOut.s -eq 'a-live=live,b-stall=STALLED,c-dead=DEAD' -and $saOut.t -match '^2 claim to run but are silent')
Remove-TestKit $k
Complete-Tests
