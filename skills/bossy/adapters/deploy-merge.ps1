#Requires -Version 7
# Usage: dot-sourced by bossy.ps1 from adapters/. Exit codes: none here (its verbs exit through bossy.ps1).
# deploys: bossy.ps1 deploy merge, dot-sourced by bossy.ps1.
# Merges the main line into a deploy branch through a deploy MR (-Mr: deploy/<env> pushed, reused per env; MR per deploy.mergeMethod, merged on
# green), or tags it (deploys[].tag, {n} = the deployed head's sha7; -Push pushes the tag). A deploy branch itself is never pushed to. Owner
# 2026-11-24: no date or counter in a ref (the time is in the tag message and the commit); old deploy/<env>-<n> branches still resume.
# Sections: L8 merge · L140 mr · L180 resume
# ---- merge: tag or trunk, the merge in a worktree
function Invoke-DeployMerge {
param(
  [Parameter(Mandatory)][string]$Repo, [Parameter(Mandatory)][string]$To, [string]$From, [string]$Commit, [string]$Branch,
  [string]$Check, [switch]$Push, [switch]$Mr, [string[]]$Mrs = @(), [string]$Decision, [int]$WaitMinutes = 8, [int]$History = 300, [string]$Agent, [string]$ProseOk
)
$ErrorActionPreference = 'Stop'
$rp = (Resolve-Path $Repo).Path.TrimEnd('\', '/')
$rc = @(Get-KitValue 'repos' @()) | Where-Object { $_.checkout -and ((Resolve-Path $_.checkout -ErrorAction SilentlyContinue).Path -eq $rp) } | Select-Object -First 1
# -To: a deploys[] target or branch; -Branch: the row of -To with that branch (two rows of one env, one branch named as the env); tag:
# tags origin/<From>; trunk (branch = From): no merge
$hit = { param($x) @($x.deploys) | Where-Object { ($_.target -eq $To -or $_.branch -eq $To) -and (-not $Branch -or $_.branch -eq $Branch) } }
if (-not $rc) {   # -Repo a worktree or another clone: the one repo whose deploys name -To
  $cand = @(@(Get-KitValue 'repos' @()) | Where-Object { & $hit $_ })
  if ($cand.Count -gt 1) { "deploy merge: -To $To names deploys of $(@($cand.name) -join ', '): pass -Repo <that repo's checkout>; nothing merged"; exit 2 }
  $rc = $cand | Select-Object -First 1
}
$deps = @(& $hit $rc); if ($deps.Count -gt 1) { "deploy merge: -To $To names $($deps.Count) deploys of $($rc.name) (branches $(@($deps.branch) -join ', ')): pass -To $To -Branch <one of those branches>; nothing merged"; exit 2 }
$dep = $deps | Select-Object -First 1
if ($dep.target -eq $To -and -not $dep.branch -and -not $dep.tag) { "deploy merge: deploys[] target $To has no branch (kit.local.json repos[].deploys[].branch = the branch its CI deploys from): add it or pass -To <branch>; nothing merged"; exit 2 }
if (-not $From) {
  $From = @($dep.from)[0]   # deploys[].from: one repo, two products on different main lines
  if (-not $From) { $ml = @(Get-KitMainLines "$($rc.name)"); $tb = if ($dep.branch) { "$($dep.branch)" } else { $To }; if ($ml.Count -gt 1 -and $tb -in $ml) { $From = $tb } elseif ($ml.Count -gt 1) { "deploy merge: $($rc.name) has $($ml.Count) main lines ($($ml -join ', ')): set repos[].deploys[].from for -To $To or pass -From <branch>; nothing merged"; exit 2 }; if (-not $From) { $From = $rc.target } }
  if (-not $From) { $h = (git -C $Repo symbolic-ref -q --short refs/remotes/origin/HEAD 2>$null); if ($h) { $From = ($h -replace '^origin/', '').Trim() } }
  if (-not $From) { "deploy merge: no source branch: pass -From <branch> or set repos[].target (origin/HEAD unknown); nothing merged"; exit 2 }   # no vendor default
  "source branch: $From"
}
$src = "origin/$From"; $pin = ''
if ($Commit) {   # -Commit: deploy one main-line commit, never a hand-pushed pin branch (retro 2026-11-25)
  git -C $Repo fetch -q origin $From
  $pin = "$(git -C $Repo rev-parse -q --verify "$Commit^{commit}" 2>$null)".Trim()
  if (-not $pin) { "deploy merge -Commit ${Commit}: no such commit in $Repo (fetch it first); nothing merged"; exit 2 }
  git -C $Repo merge-base --is-ancestor $pin "origin/$From"
  if ($LASTEXITCODE) { "deploy merge -Commit $Commit is not on origin/${From}: only a commit of the source branch deploys; nothing merged"; exit 2 }
  $src = $pin; "pinned: $($pin.Substring(0, 8)) of $From"
}
# a pinned word deploys only its pin (owner 2026-11-25): a commit at or before its commit, only its MRs
$wp = try { Get-KitDecisionPin $Decision } catch { "deploy merge: $_; nothing merged"; exit 2 }   # adapters/deploys.ps1
if ($wp.commit) {
  $wc = "$(git -C $Repo rev-parse -q --verify "$($wp.commit)^{commit}" 2>$null)".Trim()
  if ($wc -and $pin) { git -C $Repo merge-base --is-ancestor $pin $wc }
  if (-not $wc -or -not $pin -or $LASTEXITCODE) { "deploy merge: word $Decision is pinned at $($wp.commit)$(if (-not $wc) { ", not a commit of $Repo" } else { ": pass -Commit <it or an older commit>" }); nothing merged"; exit 2 }
}
$wo = @(@(Split-KitList $Mrs) | Where-Object { $wp -and -not (Test-KitDeployPinCovers $wp "$_") })
if ($wp.pinned -and -not $wp.commit -and (-not $pin -or -not @(Split-KitList $Mrs).Count)) { "deploy merge: word $Decision is pinned to MRs ($(@($wp.mrs) -join ', ')): pass -Mrs and -Commit (the newest commit they need); nothing merged"; exit 2 }
if ($wo.Count) { "deploy merge: word $Decision does not cover $($wo -join ', ') (its pin: $(@(@($wp.mrs) + @($wp.not | ForEach-Object { "not $_" })) -join ', ')); nothing merged"; exit 2 }
# the word is used here, at the first merge, never at opsy's pre-check (dec-staging-3 was spent on a conflict before any deploy); -Agent:
# its re-runs and later targets pass (its own word); without it the word is checked, not used
if ($Decision) { $wEnv = if ($dep.target) { "$($dep.target)" } else { $To }
  $wd = "$(& pwsh -NoProfile -File $KitCmd.orch decide check -Id $Decision -Gate deploy -Item $wEnv $(if ($Agent) { '-Use', '-Agent', $Agent }) 2>&1)"
  if ($wd -notmatch '^WORD ') { "REFUSED deploy merge -To ${wEnv}: no person's deploy word to use ($wd); nothing merged"; exit 1 } }
if ($dep.tag) {
  git -C $Repo fetch -q origin $From
  if ($LASTEXITCODE) { "fetch origin $From FAILED (exit ${LASTEXITCODE}: offline or wrong -From): no tag"; exit 1 }   # a stale origin/<From> would ship old code
  if ("$($dep.tag)".Contains('{date}')) { Write-Warning "deploys[].tag $($dep.tag): {date} is retired (no date in a ref name): use {n}; it gives the sha7 now" }
  $sha7 = "$(git -C $Repo rev-parse --short=7 $src 2>$null)".Trim(); $tag = ([string]$dep.tag).Replace('{n}', $sha7).Replace('{date}', $sha7)   # the same head twice: the same tag
  $had = "$(git -C $Repo rev-parse -q --verify "refs/tags/$tag^{commit}" 2>$null)".Trim()
  if (-not $had -and "$(git -C $Repo ls-remote --tags origin "refs/tags/$tag" 2>$null)".Trim()) { git -C $Repo fetch -q origin "refs/tags/${tag}:refs/tags/$tag" 2>$null; $had = "$(git -C $Repo rev-parse -q --verify "refs/tags/$tag^{commit}" 2>$null)".Trim() }
  if ($had -and $had -ne "$(git -C $Repo rev-parse $src)".Trim()) { "tag $tag exists on another commit: nothing tagged"; exit 1 }
  if (-not $had) { git -C $Repo tag -a $tag $src -m "deploy $To $(Get-KitStamp)"; if ($LASTEXITCODE) { "tag $tag FAILED"; exit 1 } }
  if (-not $Push) { "tagged ${tag}: git -C $Repo push origin $tag"; exit 0 }
  git -C $Repo push origin $tag; if ($LASTEXITCODE) { "push of $tag FAILED"; exit 1 }; "pushed $tag"; exit 0
}
$envName = if ($dep.target) { $dep.target } else { $To }
if ($dep.branch) { $To = $dep.branch }
if ($To -eq $From) { "trunk: $To deploys from itself, nothing to merge (deploy record, pokey.ps1 deployed)"; exit 0 }
# deploys[].branchPrefix (deploy.branchPrefix, default deploy/): the pushed source of the deploy MR; mergeMethod (default merge: a merge commit)
$bp = [string]$(if ($dep.branchPrefix) { $dep.branchPrefix } else { Get-KitSetting 'deploy.branchPrefix' 'deploy/' })
$dmm = [string]$(if ($dep.mergeMethod) { $dep.mergeMethod } else { Get-KitSetting 'deploy.mergeMethod' 'merge' })
$dmmText = if ($dmm -eq 'merge') { 'a merge commit, squash off' } else { "merge method $dmm" }   # the MR texts follow deploy.mergeMethod
# one repo, two deploy branches in one env (two UIs): the branch joins the slug, else both rows share one deploy branch
$envSlug = ($envName + $(if (@(@($rc.deploys) | Where-Object { $_.target -eq $envName }).Count -gt 1) { "-$To" })) -replace '[^\w]+', '-'
if ($Push) { "REFUSED: deploy merge -Push would push straight to $To (a deploy branch). It changes only through a deploy MR: re-run with -Mr (pushes $bp$envSlug, opens the MR ($dmmText), merges on a green pipeline)."; exit 2 }
if ($Mr) {   # host project + adapter from the origin URL (else repos[].name and gitHostType)
  $hostRepo = Get-HostProject "$($rc.name)" -Raw; $hostType = $script:HostType
  if ("$(git -C $Repo remote get-url origin 2>$null)".Trim() -match '^(?:https?://(?:[^@/]+@)?(?<host>[^/]+)/|[^@]+@(?<host>[^:]+):)(?<path>.+?)(?:\.git)?/?$') {
    $hostRepo = $Matches.path -replace '/_git/', '/' -replace '^v3/', ''; if ($Matches.host -ne $KitConf.GitHost) { $hostType = Get-HostKind $Matches.host }
    if ($hostType -eq 'gitlab') { $env:GITLAB_HOST = $Matches.host }
  }
  $ha = @{ repo = $hostRepo; type = $hostType }
  # a re-run after a cut wait (opsy's shell timeout, 2026-11-23 !651): the open deploy MR of this env resumes, no second branch or MR
  $listed = try { @(Invoke-HostVerb 'mr.list' ($ha + @{ state = 'opened'; target_branch = $To; per_page = 50 }) -NoMemo) } catch { "deploy merge: open deploy MRs unreadable ($($_.Exception.Message)): nothing done, run it again"; exit 1 }
  $open = @($listed | Where-Object { $_ -and "$($_.source_branch)" -match "^$([regex]::Escape("$bp$envSlug"))(?:-(?:\d{8}-\d{6}|\d{4,}))?$" -and "$($_.target_branch)" -eq $To } | Sort-Object { [long]"$($_.iid)" } -Descending)[0]   # a dated branch (old) too
}
# formats/merge-commit.json; the legacy deploys[].commitTemplate (deploy.commitTemplate: {from} {to} {env}) wins when set; set here: a resumed worktree skips the commit (2026-12-04)
$ct = [string]$(if ($dep.commitTemplate) { $dep.commitTemplate } else { Get-KitSetting 'deploy.commitTemplate' '' })
if ($open) {
  $iid = "$($open.iid)"; $br = "$($open.source_branch)"; $made = $null
  git -C $Repo fetch -q origin $From $br 2>$null; git -C $Repo merge-base --is-ancestor $src "origin/$br" 2>$null
  if ($LASTEXITCODE) { "deploy MR !$iid ($br) is open but lacks $(if ($pin) { "the pinned $($pin.Substring(0, 8))" } else { "origin/$From" }) (stale): close it, then run this again; nothing merged"; exit 1 }
  if ($pin -and "$(git -C $Repo merge-base "origin/$br" "origin/$From")".Trim() -ne $pin) { "deploy MR !$iid ($br) is open with $From commits past the pinned $($pin.Substring(0, 8)): close it, then run this again; nothing merged"; exit 1 }
  $url = if ($open.web_url) { $open.web_url } else { Invoke-HostVerb 'mr.url' ($ha + @{ n = $iid }) }
  "deploy MR: $url ($br -> $To; resumed: open from an earlier run)"
} else {
$name = 'deploymerge-' + ($To -replace '[^\w]+', '-')
# one deploy branch per env, reused (an open deploy MR on it resumed above); its old head is replaced, whatever the merge method
$br = "$bp$envSlug"; $oldHead = ("$(git -C $Repo ls-remote --heads origin "refs/heads/$br" 2>$null)".Trim() -split "\s+")[0]
$wt = Get-KitDeployResolved $Repo $br $src $To
if ($wt -like 'REFUSED*') { $wt; exit 1 }
if ($wt) { "worktree: $wt (resumed: its committed conflict resolution of $From)"; $ahead = "$(git -C $wt rev-list --count "origin/$To..$src")".Trim() } else {
git -C $Repo branch -D $br 2>$null | Out-Null   # a stale local copy: wt new starts from origin
$out = & $KitCmd.dev wt new -Repo $Repo -Branch $br -Target $To -Name $name -Override 'deploy merge: a dedicated worktree'
$wt = ($out | Where-Object { $_ -match '^worktree:\s+(.+)$' } | ForEach-Object { $Matches[1].Trim() }) | Select-Object -First 1
if (-not $wt) { throw "crafty.ps1 wt new failed: $out" }
"worktree: $wt"
git -C $wt fetch -q origin $From $To
if ($LASTEXITCODE) { "fetch origin $From $To FAILED (exit ${LASTEXITCODE}: wrong -From/-To or offline); worktree kept: $wt"; exit 1 }
git -C $wt reset -q --hard "origin/$To"   # a reused branch restarts at $To
$ahead = "$(git -C $wt rev-list --count "origin/$To..$src")".Trim()
if ($LASTEXITCODE -or $ahead -notmatch '^\d+$') { "rev-list origin/$To..$src FAILED: '$ahead'; worktree left at $wt"; exit 1 }  # [int]'' is 0
if ([int]$ahead -eq 0) { & $KitCmd.dev wt remove -Dir $wt -Force | Out-Null; git -C $Repo branch -D $br 2>$null | Out-Null; "nothing to merge: origin/$To has all of $src (worktree removed)"; exit 0 }
$mo = git -C $wt merge --no-ff --no-commit $src 2>&1; $mrc = $LASTEXITCODE
$mo | Select-Object -Last 3
$conf = @(git -C $wt diff --name-only --diff-filter=U)
if ($mrc -and -not $conf.Count) { "merge FAILED (not a conflict) in $wt"; exit 1 }
$left = @()
foreach ($f in $conf) {
  $theirs = git -C $wt rev-parse "origin/${To}:$f" 2>$null
  $known = $false
  $fromHas = $null -ne (git -C $wt rev-parse -q --verify "${src}:$f" 2>$null)  # modify/delete: no --theirs
  if ($theirs -and $fromHas) { foreach ($c in @(git -C $wt rev-list -n $History $src -- $f)) { if ((git -C $wt rev-parse "${c}:$f" 2>$null) -eq $theirs) { $known = $true; break } } }
  if ($known) { git -C $wt checkout --theirs -- $f; git -C $wt add -- $f; "auto: $f (deploy copy = an older $From version -> took $From)" }
  else { $left += $f }
}
if ($left.Count) { "UNRESOLVED (deploy branch has its own changes): "; $left | ForEach-Object { "  $_" }; "Resolve in $wt (a devy or a person: git add, crafty.ps1 wt commit -Dir $wt -NoStage; no push), then hand it back: the same deploy merge command again resumes this worktree, pushes $br and opens the deploy MR; never push to $To."; exit 2 }
$msg = if ($ct) { $ct.Replace('{from}', $From).Replace('{to}', $To).Replace('{env}', $envName) + $(if ($conf.Count) { "`n`nAdd/add conflicts (old squash merge): took the source's version over each older deploy copy." }) }   # <= 100 chars a line (prose commit)
else { Format-KitDoc merge-commit @{ from = $From; to = $To; env = "$envName"; conflicts = [bool]$conf.Count } }
$proseArgs = @(if ($ProseOk) { '-ProseOk', $ProseOk })   # a splat: $(...) would pass one array value, glued onto -Message
& $KitCmd.dev wt commit -Dir $wt -NoStage -Message $msg @proseArgs   # -ProseOk: a commitTemplate over the prose limits
if ($LASTEXITCODE) { "commit FAILED (hooks?) in $wt"; exit 1 }
}
if ($Check) { & $KitCmd.dev check -Dir (Join-Path $wt $Check); if ($LASTEXITCODE) { "compile FAILED - not pushing"; exit 1 } }
# ---- mr: deploy/<env> pushed, the deploy MR opened (deploy.mergeMethod), merged on green
if (-not $Mr) { "ready (nothing pushed): review $wt; the deploy MR: crafty.ps1 wt remove -Dir $wt, then the same command with -Mr"; exit 0 }
git -C $wt fetch -q origin $To
git -C $wt merge-base --is-ancestor "origin/$To" HEAD
if ($LASTEXITCODE) { "origin/$To moved while merging - re-run"; exit 1 }
git -C $wt push -q --force-with-lease="refs/heads/${br}:$oldHead" origin "HEAD:refs/heads/$br"   # only the head seen above (none: must not exist)
if ($LASTEXITCODE) { "push of $br FAILED (exit $LASTEXITCODE): no deploy MR; worktree kept: $wt"; exit 1 }
$refs = @(Split-KitList $Mrs | ForEach-Object { ConvertTo-MrRef $_ })
$trk = Read-KitTracking; $taskIds = @($trk.tasks.Keys | Where-Object { @(@($trk.tasks[$_].mrs) | Where-Object { $_ -in $refs }).Count } | Sort-Object)
$mrw = [string]$(if ("$(Get-KitMember $script:KitVocab.mrWord $script:HostType)") { Get-KitMember $script:KitVocab.mrWord $script:HostType } else { 'MR' })   # vocab.json mrWord: PR off GitLab
$body = "Deploy ${mrw}: $From into $To (bossy.ps1 deploy merge; $dmmText).`n`n- Env: $envName`n- ${mrw}s: $(if ($refs.Count) { $refs -join ', ' } else { 'none given' })`n- Tasks: $(if ($taskIds.Count) { $taskIds -join ', ' } else { 'none tracked' })`n- Deploy decision: $(if ($Decision) { $Decision } else { 'none given (deploy.trigger rule)' })`n- Commits from ${From}: $ahead$(if ($pin) { "`n- Pinned commit: $pin" })"
$made = Invoke-HostVerb 'mr.create' ($ha + @{ source = $br; target = $To; title = ($(if ($ct) { $ct.Replace('{from}', $From).Replace('{to}', $To).Replace('{env}', $envName) } else { @("$((Format-KitDoc merge-commit @{ from = $From; to = $To; env = "$envName"; conflicts = $false }) -join "`n")" -split "\r?\n" | Where-Object { $_ })[0] }) -replace '\bmerge (?=\S+ into)', '') + " ($envName)"; body = $body; method = $dmm })
$iid = "$($made.iid)"; if (-not $iid) { "deploy MR create FAILED for $br -> $To (host $hostType, repo $hostRepo): open it by hand ($dmmText); worktree kept: $wt"; exit 1 }
$url = if ($made.web_url) { $made.web_url } else { Invoke-HostVerb 'mr.url' ($ha + @{ n = $iid }) }
"deploy MR: $url ($br -> $To)"
}
# squash is a GitLab MR field; the other hosts take it per merge call (method merge)
if ($made.squash -eq $true -and $dmm -ne 'squash') { "deploy MR $url has squash ON (the project forces it?): turn it off, then merge it by hand on green; not merged"; exit 1 }
$noCi = $rc.ci.mrPipelines -eq $false; $end = (Get-Date).AddMinutes($WaitMinutes); $bk = @{}
do {   # wait for its pipeline: success merges, any other end state stops; an unchanged status backs off
  $cur = Invoke-HostVerb 'mr.get' ($ha + @{ n = $iid }) -NoMemo; $st = "$($cur.head_pipeline.status)"; $cs = if ($cur.head_pipeline) { ConvertTo-KitCiState $st } else { 'none' }
  if ($noCi -or ($cur -and $cur.state -ne 'opened') -or $cs -in 'success', 'failed', 'canceled' -or (__CiWord $st) -in 'skipped', 'manual' -or (Get-Date) -gt $end) { break }
  Wait-KitBackoff $bk $st (Get-KitParam 'deploy.mergePollSec') $end
} while ($true)
if ($cur.state -eq 'merged') { "deploy MR $url already merged"; exit 0 }
if ($cur.state -ne 'opened') { "deploy MR $url is $(if ($cur) { $cur.state } else { 'unreadable' }): not merged"; exit 1 }
if (-not $noCi -and $cs -ne 'success') { "deploy MR $url pipeline $(if ($st) { $st } else { 'none' })$(if ((Get-Date) -gt $end) { " after $WaitMinutes min" }): not merged$(if ($cs -notin 'failed', 'canceled') { '; re-run the same command: it resumes this MR' } else { " (crafty.ps1 pipes -Mrs $url; merge it on green)" })"; exit 1 }
$swm = [Diagnostics.Stopwatch]::StartNew(); $done = Invoke-HostVerb 'mr.merge' ($ha + @{ n = $iid; method = $dmm; sha = $cur.sha; deployMr = $true })
# the host merges asynchronously: 'opened' for some seconds after an accepted merge call
for ($i = 0; $i -lt 30 -and "$($done.state)" -ne 'merged'; $i++) { if ($i) { Start-Sleep (Get-KitParam 'deploy.mergeSettleSec') }; $done = Invoke-HostVerb 'mr.get' ($ha + @{ n = $iid }) -NoMemo; if ($done -and $done.state -notin 'opened', 'locked') { break } }
if ($done.state -eq 'merged') { try { Add-KitParamObs 'deploy.mergeSettleSec' $swm.Elapsed.TotalSeconds } catch { } }   # merge call to merged state
if ($done.state -ne 'merged') { "deploy MR $url merge FAILED (state $($done.state)): merge it by hand ($dmmText)"; exit 1 }
$msha = "$(@($done.merge_commit_sha, $done.squash_commit_sha) | Where-Object { $_ } | Select-Object -First 1)"
"merged deploy MR $url into $To (merge commit$(if ($msha) { " $($msha.Substring(0, [math]::Min(8, $msha.Length)))" })$(if ($ahead) { ", $ahead commits from $From" }))"
# the deploy pipeline: wait on the host's status (bounded), never only on a log line
# a deploy schedule names this branch: its one watch loop polls it with the others
$sched = @(Get-ChildItem -LiteralPath (Get-KitPath deploys -Create) -Filter 'schedule-*.json' -ErrorAction SilentlyContinue | ForEach-Object { try { Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json } catch { } } | Where-Object { @($_.items | Where-Object { $_.repo -eq $rc.name -and $_.branch -eq $To -and $_.status -eq 'pending' }).Count })[0]
if (-not $noCi -and $sched) { $sn = @($sched.items | Where-Object { $_.repo -eq $rc.name -and $_.branch -eq $To })[0].name; "Next: & $($KitCmd.orch) deploy watch -Env $(@($sched.envs) -join ',') -Started $sn=$(if ($msha) { $msha.Substring(0, [math]::Min(8, $msha.Length)) } else { '<merge sha>' }) (one loop for the schedule's pipelines; run it in the background)" }
elseif (-not $noCi) { "Next: & $($KitCmd.dev) pipes -Repo $($rc.name) -Branch $To$(if ($msha) { " -Sha $($msha.Substring(0, [math]::Min(8, $msha.Length)))" }) (polls the host up to deploy.pipelineWaitMinutes; JSON done + status; run it in the background)" }
}
# ---- resume: an UNRESOLVED merge's worktree, resolved and committed by a devy or a person, handed back (2026-12-02: no path existed)
# -> its path when it holds origin/<To> and $Src, clean; a REFUSED line when its own commits would be lost; '' when it has none
function Get-KitDeployResolved([string]$Repo, [string]$Br, [string]$Src, [string]$To) {
  $wl = @(git -C $Repo worktree list --porcelain 2>$null); $p = ''; $cur = ''
  foreach ($l in $wl) { if ($l -match '^worktree (.+)$') { $cur = $Matches[1] } elseif ($l -eq "branch refs/heads/$Br") { $p = $cur; break } }
  if (-not $p -or -not (Test-Path -LiteralPath $p)) { return '' }
  git -C $p fetch -q origin $To 2>$null
  $own = "$(git -C $p rev-list --count "origin/$To..HEAD" 2>$null)".Trim(); if ($own -eq '0' -or $own -notmatch '^\d+$') { return '' }   # nothing of its own: a fresh start loses nothing
  if (@(git -C $p status --porcelain 2>$null).Count) { return "REFUSED deploy merge: $p ($Br) has uncommitted changes: commit the resolution (crafty.ps1 wt commit -Dir $p -NoStage) or remove the worktree; nothing merged" }
  git -C $p merge-base --is-ancestor "origin/$To" HEAD 2>$null; $hasTo = -not $LASTEXITCODE
  git -C $p merge-base --is-ancestor $Src HEAD 2>$null; $hasSrc = -not $LASTEXITCODE
  if (-not $hasTo -or -not $hasSrc) { return "REFUSED deploy merge: $p ($Br) holds $own resolved commit(s) without $(if (-not $hasTo) { "origin/$To (it moved: merge it in there)" } else { "$Src (the source moved: re-run with -Commit <the source commit it merged>)" }), or remove the worktree to start over; nothing merged" }
  $p
}
