#Requires -Version 7
<#
tests/track-rebuild.tests.ps1: bossy.ps1 track -Rebuild, offline, on a throw-away test kit with adapters/track-rebuild.ps1; track remove; invalid task files;
status writes (debounce, no step back, a parent follows its subtasks); launch area subtasks; track route; -Ack of a no-fix-linked flag.
Usage: pwsh -NoProfile -File tests/track-rebuild.tests.ps1
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$env:KIT_TEST_SHIM = Join-Path $PSScriptRoot 'hostverb-shim.ps1'   # GitLab-path mocks behind host verbs   # New-TestKit adds $TestKitFiles
$TestKitFiles = @('skills/bossy/adapters/track-rebuild.ps1', 'skills/bossy/adapters/task-rollup.ps1')   # copied into every New-TestKit kit
$k = New-TestKit track-rebuild; $O = Join-Path $k 'skills/bossy/bossy.ps1'
$out = pwsh @np $O track -Rebuild 2>&1 | Out-String
Expect 'track -Rebuild without trackerRepos: no tasks and the config hint' ($out -match 'trackerRepos')
$null = pwsh @np $O track add -Task t9 -Mrs 'api!1' 2>&1; $out2 = pwsh @np $O track -Rebuild 2>&1 | Out-String
Expect 'track -Rebuild keeps existing tasks (no -Force)' ($out2 -match 'holds 1 task\(s\): nothing to rebuild')
$trA = pwsh @np $O track remove -Task t9 2>&1 | Out-String; $trAc = $LASTEXITCODE; $trB = pwsh @np $O track remove -Task t9 -Mrs 'api!7' 2>&1 | Out-String; $trBc = $LASTEXITCODE
Expect "track remove: no -Mrs = usage (exit 2); an MR not on the task is refused with its MRs (exit 1) ($trAc $trBc)" ($trAc -eq 2 -and $trA -match 'usage: bossy.ps1 track remove' -and $trBc -eq 1 -and $trB -match 'api!7 not on t9 \(its MRs: api!1\)')
$trF = pwsh @np $O track remove -Task t9 -Mrs ' , ' -Reason typo -Force 2>&1 | Out-String; $trFc = $LASTEXITCODE
$trC = pwsh @np $O track remove -Task t9 -Reason 'closed in the tracker' 2>&1 | Out-String; $trCc = $LASTEXITCODE; $trD = pwsh @np $O track remove -Task t9 -Reason 'closed in the tracker' -Force 2>&1 | Out-String
$trE = pwsh @np $O track remove -Task t9 -Reason again 2>&1 | Out-String; $trEc = $LASTEXITCODE; $null = pwsh @np $O track add -Task t9 -Mrs 'api!1' 2>&1
Expect "track remove -Reason, no -Mrs: an entry with MRs is kept without -Force (exit 2) and on an empty -Mrs list with -Force, -Force drops it, a second drop says not tracked (exit 1) ($trCc $trEc)" ($trFc -eq 1 -and $trF -match 'no MR ref in -Mrs' -and $trCc -eq 2 -and $trC -match 't9 holds api!1' -and $trD -match 'removed t9 from tracking \(closed in the tracker\): with api!1' -and $trEc -eq 1 -and $trE -match 't9 is not tracked')
# track remove in process: a wrong MR off and listed, discovery never re-adds it, add -Mrs re-attaches, an ignored closed MR blocks nothing
$trm = Invoke-PsTest 'track-remove' @'
$env:KIT_TRACKER_TYPE = 'none'; . $args[0]
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) { [pscustomobject]@{ state = $(if ("$($A.n)" -eq '61') { 'closed' } else { 'opened' }) } }
function Find-TaskMrs { 'g/web!61' }; function Get-TrackerTask($id) { [pscustomobject]@{ status = 'review'; subtasks = @() } }; function Set-TrackerStatus { }; function Start-Process { }
$KitConf.TrackerRepos = @('g/web'); $null = Invoke-Track add -Task t14 -Mrs 'g/web!60,g/web!61'; $rm1 = Invoke-Track remove -Task t14 -Mrs 'g/web!61' -Reason 'wrong task' | Out-String
$null = Invoke-Track add -Task t14 -Discover; $rm2 = (Read-KitTracking).tasks['t14']; $null = Invoke-Track add -Task t14 -Mrs 'g/web!61'; $rm3 = (Read-KitTracking).tasks['t14']
$null = Add-KitMrIgnore 'g/web!61' 'mislabelled'; $rm4 = Invoke-Track run -Task t14 -Detail | Out-String; $null = Invoke-Track add -Task t15 -Mrs 'g/web!61'; $rm5 = Invoke-Track run -Task t15 -Detail | Out-String
"off:$($rm1 -match 'removed g/web!61 from t14 \(wrong task\).*now g/web!60' -and (@($rm2.mrs) -join ',') -eq 'g/web!60' -and $rm2.removed[0].mr -eq 'g/web!61' -and $rm2.removed[0].reason -eq 'wrong task')"
"readd:$(@($rm3.mrs).Count -eq 2 -and -not $rm3.removed)"
"ignored:$($rm4 -notmatch 'ATTENTION t14' -and $rm5 -match 'HOLD t15: its only MRs are closed and ignored')"
Update-KitTracking { param($all) $all.tasks['t16'] = @{ task = 't16'; mrs = @(); track = 'open' } }; $rm6 = Invoke-Track remove -Task t16 -Reason 'deleted in the tracker' | Out-String
"drop:$($rm6 -match 'removed t16 from tracking \(deleted in the tracker\); its task index stays' -and -not (Read-KitTracking).tasks['t16'] -and (Read-KitTracking).tasks['t14'])"
'@ @($O)
Expect-Each $trm 'track remove: # (off: the MR leaves the task, listed with its reason, discovery never re-adds it; readd: track add -Mrs re-attaches; ignored: a closed ignored MR blocks nothing; drop: an entry without MRs goes whole with -Reason)' 'off', 'readd', 'ignored', 'drop' -Show 8
# invalid task files: a flag taken as the id is refused on write; cleanup removes an old one, real task files stay
$tkd = TkPath $k tasks -Create; '{"task":"--help"}' | Set-Content (Join-Path $tkd '--help.json')
$tkw = pwsh -NoProfile -Command ". '$O'; try { Update-KitTaskIndex '--help' { param(`$x) `$x.n = 1 }; 'written' } catch { `"`$_`" }"
$tkc = pwsh @np $O cleanup -Detail 2>&1 | Out-String
Expect "cleanup: task file of a flag id (--help.json) removed, t9.json kept; Update-KitTaskIndex refuses '--help' ($tkw)" ("$tkw" -match 'not a task id' -and $tkc -match 'invalid task id' -and -not (Test-Path -LiteralPath (Join-Path $tkd '--help.json')) -and (Test-Path (Join-Path $tkd 't9.json')))
# status writes (owner, 2026-11-19, 11 flips): debounced, never a step back without failedTesting / -Back, a parent with open subtasks follows them
$sw = Invoke-PsTest statuswrites @'
$env:KIT_TRACKER_TYPE = 'none'; . $args[0]; $ErrorActionPreference = 'Stop'
$global:Wr = [Collections.Generic.List[string]]::new(); $realSet = ${function:__Set-TrackerStatus}
${function:__Set-TrackerStatus} = { param($Id, $Status) $global:Wr.Add("$Id=$Status"); & $realSet $Id $Status }.GetNewClosure()
function Mk($n, $par) { (__TrA 'create' @{ name = $n; parent = $par }).id }; function Ky($i) { Clear-TrackerMemo $i; Get-TrackerStatusKey (Get-TrackerTask $i).status }
$t = Mk 'T' $null; Set-TrackerStatus $t 'inProgress' 6>$null; Set-TrackerStatus $t 'inProgress' 6>$null; "deb:$(@($Wr | Where-Object { $_ -like "$t=*" }).Count)"
Set-TrackerStatus $t 'review' 6>$null; Set-TrackerStatus $t 'inProgress' 6>$null; "rv:$(Ky $t)"; Set-TrackerStatus $t 'inTest' -Deployed deploy-intest 6>$null; Set-TrackerStatus $t 'review' 6>$null; "back:$(Ky $t)"
Set-TrackerStatus $t 'inProgress' 'fix round 2' 6>$null; "backok:$(Ky $t)"
Set-TrackerStatus $t 'promoted' 6>$null; Set-TrackerStatus $t 'failedTesting' 6>$null; "ft:$(Ky $t)"
$p = Mk 'P' $null; $a = Mk 'A' $p; $b = Mk 'B' $p; Set-TrackerStatus $a 'promoted' 6>$null; $pr = Set-TrackerStatus $p 'promoted' 6>$null; "par:$(Ky $p)|$("$pr" -like 'SKIPPED*')"
Set-TrackerStatus $b 'review' 6>$null; "roll:$(Ky $p)"; foreach ($c in $a, $b) { Set-TrackerStatus $c 'inTest' -Deployed deploy-intest 6>$null }; Set-TrackerStatus $p 'failedTesting' 6>$null; "pft:$(Ky $p)"; $q = Mk 'Q' $null; $null = Mk '[Bug] Q leak' $q; Set-TrackerStatus $q 'closed' 6>$null; "bug:$(Ky $q)"
# ROLLUP-OLDPARENT: a moved child's old parent follows the children it keeps (the one that left was its least advanced)
$m = Mk 'M' $null; $m1 = Mk 'M1' $m; Set-TrackerStatus (Mk 'M2' $m) 'promoted' 6>$null; $mb = Ky $m; $null = Move-TrackerTask $m1 -Parent (Mk 'N' $null) 6>$null; "old:$mb>$(Ky $m)"
'@ @((Join-Path $k 'skills/crafty/crafty.ps1'))
$sx = { param($key) "$(@($sw | Where-Object { "$_" -like "${key}:*" })[0])".Substring($key.Length + 1) }
# track run (supervise auto-fix): a parent whose own MRs merged but a subtask is open is KEPT (never "DONE -> promoted"); a plain task is
# promoted (2026-11-19: a parent reported promoted with its area subtasks open)
$tpw = @'
$env:KIT_TRACKER_TYPE = 'none'; . $args[0] 6>$null
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) { [pscustomobject]@{ state = 'merged' } }; function Start-Detached { }; function Find-TaskMrs { }
function Mk($n, $par) { (__TrA 'create' @{ name = $n; parent = $par }).id }; function Ky($i) { Clear-TrackerMemo $i; Get-TrackerStatusKey (Get-TrackerTask $i).status }
$p = Mk 'P' $null; $a = Mk 'A' $p; Set-TrackerStatus $a 'inProgress' 6>$null; $t = Mk 'T' $null
$po = Invoke-Track add -Task $p -Mrs 'g/web!70' 6>$null | Out-String; $to = Invoke-Track add -Task $t -Mrs 'g/web!71' 6>$null | Out-String
"par:$($po -match "KEPT ${p}: $p not set to promoted: it follows its 1 open subtask" -and $po -notmatch "DONE $p" -and (Ky $p) -ne 'promoted' -and [bool](Read-KitTracking).tasks[$p].done)"
Set-TrackerStatus $a 'inTest' -Deployed deploy-intest 6>$null; $pin = Ky $p; Set-TrackerStatus $a 'review' -Back 'new fix round' 6>$null; $pback = Ky $p
"derive:$($pin -eq 'inTest' -and $pback -eq 'review')"
"plain:$($to -match "DONE ${t}: all 1 MRs merged -> status promoted" -and (Ky $t) -eq 'promoted')"
'@
Expect-Each (Invoke-PsTest trackparent $tpw @($O)) 'track run: # (par: a parent with an open subtask KEPT, not promoted, tracking done; plain: a task without subtasks promoted; derive: an in-test parent goes back with its subtask''s new fix round)' 'par', 'derive', 'plain' -Show 8
# launch -Self, 2+ areas on one task: one subtask per area (named, parent's assignee, item titles from the brief), kept on a relaunch
$ab = Join-Path (Kd) 'areabrief'; New-Item -ItemType Directory -Force $ab | Out-Null; $tst = Join-Path $k '.state/tracker-none'; New-Item -ItemType Directory -Force $tst | Out-Null
& $J @{ id = 'PAR1'; url = 'https://t.test/PAR1'; name = 'Shop setup'; status = 'in progress'; parent = $null; list = 'L1'; assignees = @('Ann Lee'); description = "Problem: p`nItems: A-1"; comments = @() } (Join-Path $tst 'PAR1.json')
Set-Content (Join-Path $ab 'wave-brief.md') "# Wave brief: Site builder PAR1, 2026-01-01`n| Agent | Items | Area | Repos |`n|---|---|---|---|`n| API1 | A-1 A-2 | API guard, names | api@main |`n| WEB1 | W-1 | Grid | web@main |`n`n| ID | Area | Title |`n|---|---|---|`n| A-1 | API1 | Guard the path |"
$aj = (@{ brief = (Join-Path $ab 'wave-brief.md').Replace('\', '/'); task = 'PAR1'; mode = 'feature'; mandate = @('m'); agents = @(@{ id = 'API1'; items = 'A-1 A-2'; area = 'API guard, names' }, @{ id = 'WEB1'; items = 'W-1'; area = 'Grid' }) } | ConvertTo-Json -Depth 5 -Compress)
$af = Join-Path (Kd) 'args-area.json'; [IO.File]::WriteAllText($af, $aj)
$atOut = Invoke-PsTest areatasks @'
$env:KIT_TRACKER_TYPE = 'none'; . $args[0] 6>$null; $realGet = ${function:Get-TrackerTask}   # tracker none URLs are file paths: the parent gets a web one
$noneDir = $args[2]   # tracker none lists no subtasks: the fake adds its children, as a real tracker does
${function:Get-TrackerTask} = { param($Id) $v = & $realGet $Id; if ($v) { $v.url = "https://t.test/$Id"; if (-not @($v.subtasks | Where-Object { $_ }).Count) { $v.subtasks = @(Get-ChildItem $noneDir -Filter 'LOCAL-*.json' | ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json } | Where-Object { $_.parent -eq $Id } | ForEach-Object { [pscustomobject]@{ id = $_.id; name = $_.name; status = $_.status } }) } }; $v }.GetNewClosure()
$a = Get-Content -Raw $args[1] | ConvertFrom-Json -AsHashtable; $a1 = Get-Content -Raw $args[1] | ConvertFrom-Json -AsHashtable; $a1.agents = @($a1.agents[0]); @(New-KitAreaTasks $a1 'area-s' '') | ForEach-Object { "single:$_" }; @(New-KitAreaTasks $a 'area-r' '') | ForEach-Object { "one:$_" }; @(New-KitAreaTasks $a 'area-r' '') | ForEach-Object { "two:$_" }
Update-KitTaskIndex 'PAR1' { param($x) $x.Remove('areaTasks') }; @(New-KitAreaTasks $a 'area-r2' '') | ForEach-Object { "three:$_" }   # index lost: the stored task files
Update-KitTaskIndex 'PAR1' { param($x) $x.Remove('areaTasks') }; Get-ChildItem (Get-KitPath tasks) -Filter 'LOCAL-*.json' | Remove-Item; @(New-KitAreaTasks $a 'area-r3' '') | ForEach-Object { "four:$_" }   # and those: the tracker's subtasks
'@ @((Join-Path $k 'skills/bossy/bossy.ps1'), $af, $tst)
$at1 = @($atOut | Where-Object { "$_" -like 'one:*' } | ForEach-Object { "$_".Substring(4) }); $at2 = @($atOut | Where-Object { "$_" -like 'two:*' } | ForEach-Object { "$_".Substring(4) })
$subsA = @(Get-ChildItem $tst -Filter 'LOCAL-*.json' | ForEach-Object { Read-Json $_.FullName } | Where-Object { $_.parent -eq 'PAR1' })
$apiSub = @($subsA | Where-Object { $_.name -like '*API1*' })[0]
Expect "launch -Self: 2 areas on one task -> a subtask each under it, kept on a relaunch ($(@($at1 -match '^AREA TASK') -join ' | ') / $(@($at2 -match '^AREA TASK') -join ' | ') / $($apiSub.name))" (@($at1 -match '^AREA TASK (API1|WEB1) LOCAL-\d+').Count -eq 2 -and @($at2 -match '^AREA TASK \S+ LOCAL-\d+ \(kept\)').Count -eq 2 -and $subsA.Count -eq 2 -and
  $apiSub.name -eq '[Feature] Site builder — API1 API guard (api)' -and "$($apiSub.assignees)" -match 'Ann Lee' -and $apiSub.description -match 'A-1 · Guard the path' -and (Read-Json (Join-Path $ab 'area-tasks.json')).agents.Count -eq 2)
$at34 = @($atOut | Where-Object { "$_" -match '^(three|four):AREA TASK' }); $subsB = @(Get-ChildItem $tst -Filter 'LOCAL-*.json' | ForEach-Object { Read-Json $_.FullName } | Where-Object { $_.parent -eq 'PAR1' })
Expect "launch -Tasks relaunched with the area index lost: each area's subtask found again, never a second ($($at34 -join ' | '))" (@($at34 -match ':AREA TASK (API1|WEB1) LOCAL-\d+ \(found\)$').Count -eq 4 -and $subsB.Count -eq 2)
Expect "launch -Self: one area on a task -> no subtask, tracked on the task (owner 2026-11-30) ($(@($atOut -like 'single:*') -join ' | '))" (-not @($atOut -like 'single:AREA TASK*').Count)
Expect "status write: the same status twice = one write ($(& $sx 'deb'))" ((& $sx 'deb') -eq '1')
Expect "tracker move: the old parent re-syncs to the children it keeps ($(& $sx 'old'))" ((& $sx 'old') -eq 'open>promoted')
Expect "status write: review -> inProgress (review changes) moves; inTest -> review kept; -Back '<why>' (a new code round) moves it; promoted -> failedTesting ($(& $sx 'rv') $(& $sx 'back') $(& $sx 'backok') $(& $sx 'ft'))" ((& $sx 'rv') -eq 'inProgress' -and (& $sx 'back') -eq 'inTest' -and (& $sx 'backok') -eq 'inProgress' -and (& $sx 'ft') -eq 'failedTesting')
Expect "status write: a parent with open subtasks is never set directly (promoted refused: SKIPPED, follows them), failedTesting is; an open [Bug] child holds its ask's close ($($sw -join ' '))" ((& $sx 'par') -eq 'open|True' -and (& $sx 'bug') -eq 'open' -and (& $sx 'roll') -eq 'review' -and (& $sx 'pft') -eq 'failedTesting')
# status roles per scope (owner, 2026-11-19): fake trackers report their live names as each vendor does; roles by name and type,
# statusMap overrides, a missing role skipped, unmapped names listed, an unknown name re-read once, the round's owner
$rl = Invoke-PsTest roles @'
$env:KIT_TRACKER_TYPE = 'none'; . $args[0]; $ErrorActionPreference = 'Stop'
$global:Live = @{
  L1 = @(@{ name = 'Open'; type = 'open' }, @{ name = 'in progress'; type = 'custom' }, @{ name = 'in review'; type = 'custom' }, @{ name = 'failed review'; type = 'custom' }, @{ name = 'promoted'; type = 'custom' }, @{ name = 'in test'; type = 'custom' }, @{ name = 'failed testing'; type = 'custom' }, @{ name = 'blocked'; type = 'custom' }, @{ name = 'Closed'; type = 'closed' })
  P = @(@{ name = 'To Do'; type = 'open' }, @{ name = 'In Progress'; type = 'custom' }, @{ name = 'Code Review'; type = 'custom' }, @{ name = 'QA'; type = 'custom' }, @{ name = 'Shipped'; type = 'closed' })
  ENG = @(@{ name = 'Backlog'; type = 'open' }, @{ name = 'Todo'; type = 'open' }, @{ name = 'In Progress'; type = 'started' }, @{ name = 'In Review'; type = 'started' }, @{ name = 'Done'; type = 'closed' }, @{ name = 'Canceled'; type = 'canceled' })
  'o/r' = @(__TrLabelLive @('status:in progress', 'status:needs triage', 'bug')) }
$global:Tk = @{}; $global:W = [Collections.Generic.List[string]]::new()
foreach ($t in 'clickup', 'jira', 'linear', 'github') { Register-KitAdapter 'tracker' "fake-$t" @{ 'url' = { param($a) "https://t.test/$($a.id)" }
  'view' = { param($a) $x = $global:Tk[$a.id]; if ($x) { [pscustomobject]@{ id = $a.id; name = 'T'; status = $x.status; list = $x.list; parent = $null; subtasks = @(); url = ''; assignees = @() } } }
  'status' = { param($a) $global:Tk[$a.id].status = $a.status; $global:W.Add("$($a.id)=$($a.status)") }; 'statuses' = { param($a) $global:Live[$a.scope] } } }
function Rl($type, $scope) { Initialize-KitTracker -Type "fake-$type"; $m = Get-KitScopeRoles $scope -Refresh; (@($m.roles.Keys | ForEach-Object { "$_=$(@($m.roles[$_]) -join '/')" }) -join ';') + "|$(@($m.unmapped) -join '/')" }
"click:$(Rl clickup L1)"; "jira:$(Rl jira P)"; "lin:$(Rl linear ENG)"; "gh:$(Rl github 'o/r')"
if (-not $__cfg) { $__cfg = [pscustomobject]@{} }; if (-not $__cfg.tracker) { $__cfg | Add-Member -Force NoteProperty tracker ([pscustomobject]@{}) }
$__cfg.tracker | Add-Member -Force NoteProperty statusMap ([pscustomobject]@{ P = [pscustomobject]@{ review = 'Code Review'; inTest = 'QA' } })
"jmap:$(Rl jira P)"
# writes in scope P: names from the scope, a missing role skipped, the transition table, -Back
Initialize-KitTracker -Type 'fake-jira'; $global:Tk['P-1'] = @{ status = 'To Do'; list = 'P' }
$null = Set-TrackerStatus 'P-1' 'review' 6>$null; $pr = "$(Set-TrackerStatus 'P-1' 'promoted' 6>$null)"; $null = Set-TrackerStatus 'P-1' 'inTest' -Deployed deploy-intest 6>$null; $bk = "$(Set-TrackerStatus 'P-1' 'review' 6>$null)"
$null = Set-TrackerStatus 'P-1' 'closed' 6>$null; $nb = "$(Set-TrackerStatus 'P-1' 'inProgress' 6>$null)"; $null = Set-TrackerStatus 'P-1' 'inProgress' 'reopened: new round' 6>$null
"wr:$($global:W -join ',')|$($pr -match 'has no promoted')|$($bk -like 'SKIPPED*')|$($nb -like 'SKIPPED*')"
# a name the cache does not know: read again once
$global:Live['P'] += @{ name = 'Verified'; type = 'custom' }; $script:KitScopeRoles.Clear(); "unk:$(Get-TrackerStatusKey 'Verified' 'P')|$(@((Get-KitScopeRoles 'P').unmapped) -join '/')"
$rw = try { Set-TrackerStatus 'P-1' 'Shipping Soon' 6>$null; 'no throw' } catch { "$_" }; $rwx = [regex]::Escape("scope P has no status 'Shipping Soon' (its statuses: To Do, ")
"raw:$($rw -match $rwx -and -not ($global:W -match 'Shipping'))"
# the round's owner: another live agent's write is refused, the coordinator's passes
function Test-KitLive { $true }; $global:Tk['P-2'] = @{ status = 'To Do'; list = 'P' }
$script:KitWho = @{ agent = 'W1' }; $null = Set-TrackerStatus 'P-2' 'inProgress' 6>$null; $script:KitWho = @{ agent = 'W2' }; $o2 = "$(Set-TrackerStatus 'P-2' 'review' 6>$null)"
$script:KitWho = @{ agent = 'main' }; $null = Set-TrackerStatus 'P-2' 'review' 6>$null; "own:$($o2 -match 'W1 owns')|$($global:Tk['P-2'].status)"
'@ @((Join-Path $k 'skills/crafty/crafty.ps1'))
$rx = { param($key) "$(@($rl | Where-Object { "$_" -like "${key}:*" })[0])".Substring($key.Length + 1) }
$rClick = 'open=Open;inProgress=in progress;review=in review;failedReview=failed review;promoted=promoted;inTest=in test;failedTesting=failed testing;closed=Closed|'
Expect "roles: a ClickUp-shaped list maps every role by name, 'blocked' is no role ($(& $rx 'click'))" ((& $rx 'click') -eq $rClick)
Expect "roles: a Jira-shaped project: open / closed by type, missing roles empty, 'Code Review' + 'QA' unmapped; statusMap maps them ($(& $rx 'jira') / $(& $rx 'jmap'))" ((& $rx 'jira') -match '^open=To Do;inProgress=In Progress;review=;.*promoted=;inTest=;.*closed=Shipped\|Code Review/QA$' -and (& $rx 'jmap') -match 'review=Code Review;.*inTest=QA;.*\|$')
Expect "roles: Linear states (Todo = open, Done = closed, Backlog / Canceled no role) and GitHub labels (a custom status label unmapped) ($(& $rx 'lin') / $(& $rx 'gh'))" ((& $rx 'lin') -match '^open=Todo;inProgress=In Progress;review=In Review;.*closed=Done\|$' -and (& $rx 'gh') -match '^open=open;inProgress=in progress;.*closed=closed\|needs triage$')
Expect "roles: writes use the scope's names, a role it lacks is skipped (never invented), inTest -> review and closed -> inProgress refused, -Back reopens ($(& $rx 'wr'))" ((& $rx 'wr') -eq 'P-1=Code Review,P-1=QA,P-1=Shipped,P-1=In Progress|True|True|True')
Expect "roles: an unknown live name is read again once, then listed as unmapped ($(& $rx 'unk'))" ((& $rx 'unk') -eq '|Verified')
Expect "roles: a status name the scope's live list lacks is refused before the tracker call, with the list ($(& $rx 'raw'))" ((& $rx 'raw') -eq 'True')
Expect "roles: a live agent owns its task's code round; a sibling's write is refused, the coordinator's passes ($(& $rx 'own'))" ((& $rx 'own') -eq 'True|Code Review')
# track route (2026-11-22: 5 failed tasks fixed in another task's wave stayed failed): a failed task follows the wave task's NEW MRs
# (merged before the route: not counted), promoted with a -Back naming them when merged; a [Bug] collector follows a run's MRs
$route = Invoke-PsTest track-route @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
$KitConf.TrackerType = 'fake'; $global:sts = @{ rt1 = 'failed testing'; bg1 = 'open'; wv1 = 'review' }; $global:ms = @{ '1' = 'merged'; '9' = 'merged'; '2' = 'opened'; '4' = 'opened' }; $global:backs = @{}
function Get-TrackerTask($id) { [pscustomobject]@{ name = "task $id"; status = $global:sts[$id]; subtasks = @() } }
function Set-TrackerStatus($id, $s, $b) { $global:sts[$id] = $s; $global:backs[$id] = "$b" }
function Get-TrackerComments($id) { @() }; function Test-KitProcessGate { @{ ok = $true } }; function Test-KitTaskDocLink { $true }; function Update-KitTaskItems { }
function Start-Process { }; function ProjPath($r) { "g/$r" }
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) { if ($Verb -eq 'mr.get' -and $global:ms.ContainsKey("$($A.n)")) { [pscustomobject]@{ state = $global:ms["$($A.n)"] } } }
Update-KitTracking { param($t) $t.tasks['rt1'] = @{ task = 'rt1'; mrs = @('api!9'); onMerged = @('promoted'); done = $true; doneAt = (Get-Date).AddDays(-1).ToString('o') } }
$null = Invoke-Track add -Task wv1 -Mrs 'api!1'
$r1 = Invoke-Track route -From rt1 -To wv1 -Items X1 | Out-String; $o1 = (Read-KitTracking).tasks['rt1']
"wait:$($r1 -match 'already merged there, not counted: api!1' -and $r1 -match 'HOLD rt1: routed to wv1, no new fix MR' -and -not $o1.done -and $global:sts['rt1'] -eq 'failed testing' -and @($o1.routes)[0].items -contains 'X1')"
$null = Invoke-Track add -Task wv1 -Mrs 'api!2'; $null = Invoke-Track run -Task rt1; $o2 = (Read-KitTracking).tasks['rt1']
"joined:$(@($o2.mrs) -contains 'api!2' -and @($o2.routedMrs) -join ',' -eq 'api!2' -and $global:sts['rt1'] -eq 'failed testing')"
$global:ms['2'] = 'merged'; $r3 = Invoke-Track run -Task rt1 | Out-String
"promoted:$($global:sts['rt1'] -eq 'promoted' -and $global:backs['rt1'] -match 'fixed by api!2$' -and (Read-KitTracking).tasks['rt1'].done -and $r3 -match 'DONE rt1')"
$global:sts['rt1'] = 'failed testing'; $r5 = Invoke-Track route -From rt1 -To wv1 | Out-String   # failed again: the old route's api!2 is no fix for it
"again:$($global:sts['rt1'] -eq 'failed testing' -and $r5 -match 'HOLD rt1: routed to wv1, no new fix MR' -and -not (Read-KitTracking).tasks['rt1'].done)"
$wd = Get-KitPath waves -Create; Set-Content (Join-Path $wd 'run-a.json') (@{ run = 'run-a'; running = @(); agents = @{ a = @{ mrs = @(@{ url = 'https://h.example/g/api/-/merge_requests/4' }) } } } | ConvertTo-Json -Depth 6)
$null = Invoke-Track route -From bg1 -To run-a; $s4 = $global:sts['bg1']; $global:ms['4'] = 'merged'; $null = Invoke-Track run -Task bg1
"bug:$($s4 -eq 'open' -and $global:sts['bg1'] -eq 'promoted' -and @((Read-KitTracking).tasks['bg1'].routedMrs) -join ',' -eq 'g/api!4' -and (Read-KitTracking).tasks['bg1'].wave -eq 'run-a')"
$null = Invoke-Track add -Task wv2 -Mrs 'api!5'; $null = Invoke-Track route -From rt9 -To wv2   # api!5 unread: refused (exits 1)
'@ @($O)
Expect-Each $route 'track route: # (wait: merged-before MRs not counted, held; joined: a new wave MR joins the failed task; promoted: merged -> promoted, -Back lists it; again: a second route after a promotion holds; bug: a [Bug] collector follows a run''s MRs)' @('wait', 'joined', 'promoted', 'again', 'bug') 4
Expect "track route: an MR state not read refuses the route ($(@($route) -match 'not read' | Select-Object -First 1))" (@($route | Where-Object { "$_" -match 'route: MR state of api!5 not read' }).Count -eq 1)
# a FAILED TESTING / new [Bug] flag (no fix MR linked) hides only for an ack naming a decision id or an MR, 2 h; -Ack without one is refused
$ackRef = Invoke-PsTest ack-ref @'
. $args[0] 6>$null; $now = Get-Date; $ff = [pscustomobject]@{ level = 'ACT'; what = '2 task(s) failed testing, back to the dev flow, no fix MR linked: ft1 (q1); ft2 (q1)'; action = 'x'; ackNeeds = 'ref' }
$ok = { param($r, $h) $a = @{}; $a[(Get-KitFlagKey $ff.what)] = @{ at = $now.AddHours(-$h).ToString('o'); reason = $r }; -not @(Select-KitFlags @($ff) $a $now | Where-Object level -eq 'ACT').Count }
$dd = Get-KitPath decisions -Create; Set-Content (Join-Path $dd 'd-20261121120000-coordinator-ab12.json') '{}'   # api!2: tracked by the route checks above
$hv = "$(& $ok 'being fixed in the polish wave' 1)/$(& $ok 'fix in api!2' 1)/$(& $ok 'd-20261121120000-coordinator-ab12' 1)/$(& $ok 'fix in api!2' 3)/$(& $ok 'fix in api!9179' 1)/$(& $ok 'd-20261121000000-x-1' 1)"; Set-Content (Join-Path $dd 'dec-0042.json') '{}'; $hv += "/$(& $ok 'answered: dec-0042' 1)"; "hide:$($hv -eq 'False/True/True/False/False/False/True')"; $hv
$sf = Get-KitPath supervise-state -Create; Set-Content $sf (@{ lastFlags = @(@{ level = 'ACT'; what = $ff.what; action = 'x'; ackNeeds = 'ref' }) } | ConvertTo-Json -Depth 5)
$a1 = Add-KitFlagAck '2 task(s) failed testing, back to the dev flow' 'being fixed in the polish wave'; $n1 = @((Get-Content $sf -Raw | ConvertFrom-Json -AsHashtable).acks.Keys | Where-Object { $_ }).Count
$a2 = Add-KitFlagAck '2 task(s) failed testing, back to the dev flow' 'routed: api!2'
"refuse:$("$a1" -like 'REFUSED: no fix MR linked*' -and $n1 -eq 0 -and "$a2" -like 'acknowledged for 2 h*')"; Remove-Item -LiteralPath $sf   # its ack would hide the failedTesting checks below
'@ @($O)
Expect-Each $ackRef 'supervise -Ack, no fix MR linked: #' @('hide', 'refuse') 2
# track run: planned-area holds (S1) and LAG on the live status (S2), 2026-11-23
$stTest = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
$global:sets = @()
function Invoke-HostApi([string]$Path, [string]$Method = 'GET', [hashtable]$Fields = @{}, [switch]$NoMemo) { [pscustomobject]@{ state = 'merged' } }
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) { [pscustomobject]@{ state = 'merged' } }
function Set-TrackerStatus($id, $s) { $global:sets += "$id=$s" }
function Set-TrackerKitComment { }; function Get-TrackerComments { }; function Add-TrackerComment { }; function Start-Process { }
function Get-TrackerTask($id) { [pscustomobject]@{ status = 'for review'; subtasks = @() } }   # the stale cached status
# S1: an area whose agent left for good is delivered (MRs merged); one that never joined in an ended run = HOLD (stale) -> supervise ACT
@{ script = 'buildy.js'; run = 'pz'; at = (Get-Date).ToString('o'); completed = (Get-Date).ToString('o'); args = @{ agents = @(@{ id = 'Z1'; items = 'tz1' }, @{ id = 'Z2'; items = 'tz2' }) } } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path (Get-KitPath launches -Create) 'self-buildy-pz-1.json')
@{ agent = 'Z1'; run = 'pz'; status = 'left'; session = 'sz1' } | ConvertTo-Json | Set-Content (Join-Path (Get-KitPath board -Create) 'sz1.json')
$script:planRecs = $null; $null = Invoke-Track add -Task tz1 -Mrs 'g/web!5'; $null = Invoke-Track add -Task tz2 -Mrs 'g/web!6'; $h2 = Invoke-Track run -Detail | Out-String
"stale:$(-not ($h2 -match 'HOLD tz1') -and $global:sets -contains 'tz1=promoted' -and $h2 -match 'HOLD tz2: .*\(stale: Z2 never joined, run pz ended\)')"
# S2: LAG only when the live status (no memo) is still before promoted; a planned area not delivered (tz2) = its HOLD line, never a LAG
$global:liveSt = 'promoted'; function __Get-TrackerTask($id) { [pscustomobject]@{ id = $id; name = 'n'; status = $global:liveSt } }
$null = Invoke-Track add -Task tz3 -Mrs 'g/web!7'
$old = { param($t) foreach ($tk in 'tz2', 'tz3') { $t.tasks[$tk].mergedSeenAt = (Get-Date).AddHours(-2).ToString('o'); $t.tasks[$tk].lagAt = (Get-Date).AddHours(-1).ToString('o'); $t.tasks[$tk].done = $false } }
Update-KitTracking $old; $l1 = Invoke-Track run -Detail | Out-String; $global:liveSt = 'for review'; Update-KitTracking $old; $l2 = Invoke-Track run -Detail | Out-String
"lag:$($l1 -notmatch 'LAG tz3' -and $l2 -match 'LAG tz3: all MRs merged' -and $l2 -notmatch 'LAG tz2' -and $l2 -match 'HOLD tz2: ')"
# owner 2026-12-01: an item's area subtask (index areaTasks) gets the item's MRs (-Area, else the agent's board area); one left untracked
# under a done parent = supervise ACT with the fix command
Update-KitTaskIndex tz5 { param($x) $x.areaTasks = [ordered]@{ A1 = 'tz5a'; A2 = 'tz5b'; A3 = 'tz5c' } }; $null = Invoke-Track add -Task tz5 -Mrs 'g/web!9' -Area A1; $null = Invoke-Track add -Task tz5 -Mrs 'g/web!11'
@{ agents = @{ A2 = @{ mrs = @('g/web!11') } } } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path (Get-KitPath waves -Create) 'wv-area.json')   # A2 delivered; A3 never launched
$env:CLAUDE_AGENT = 'devy-a2'; @{ agent = 'devy-a2'; run = 'pa'; area = 'A2'; status = 'working'; session = 'sa2'; joined = (Get-Date).ToString('o'); beat = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content (Join-Path (Get-KitPath board) 'sa2.json')
Update-KitTaskIndex tz6 { param($x) $x.areaTasks = [ordered]@{ A2 = 'tz6b' } }; $null = Invoke-Track add -Task tz6 -Mrs 'g/web!10'; Remove-Item Env:CLAUDE_AGENT
Update-KitTracking { param($t) $t.tasks['tz5'].done = $true; $t.tasks['tz5'].doneAt = (Get-Date).ToString('o') }; $af = @(Get-KitSuperviseFlagsAreaTasks); $tk = (Read-KitTracking).tasks
"area:$((@($tk['tz5a'].mrs) -join ',') -eq 'g/web!9' -and (@($tk['tz6b'].mrs) -join ',') -eq 'g/web!10' -and -not $tk['tz5b'] -and $af.Count -eq 1 -and $af[0].what -match '^AREA TASK tz5b \(area A2 of tz5\)' -and $af[0].action -match "track add -Task tz5 -Area A2 -Mrs 'g/web!11'")"
'@
Expect-Each (Invoke-PsTest 'track-status' $stTest @($O)) 'track run: # (stale: a finished area is delivered, a never-joined one in an ended run = HOLD stale -> supervise ACT; lag: LAG only on the live status; area: the area subtask tracked with its item)' @('stale', 'lag', 'area') 2
# supervise false flags (2026-11-24): heir = a handoff's area continued by a new agent id in its run (a revy or another area: no);
# collision = cleared by a later run delivering its area; ended = a workflow agent whose step ended (toolEndsTurn) and whose transcript is found
$sfTest = @'
. $args[0]; $bd = Get-KitPath board -Create; Remove-Item (Join-Path $bd 'sz1.json') -ErrorAction SilentlyContinue; $env:KIT_TRANSCRIPTS = Join-Path $args[1] 'tx'
$row = { param($ag, $ty, $ar, $ago, $ho) $r = @{ agent = $ag; type = $ty; session = "$ag-s"; run = 'wv'; area = $ar; status = $(if ($ho) { 'left' } else { 'working' }); joined = (Get-Date).AddMinutes(-$ago).ToString('o'); beat = (Get-Date).AddMinutes(-$ago).ToString('o') }; if ($ho) { $r.handoffBrief = 'C:/b/h.md' }; $r | ConvertTo-Json | Set-Content (Join-Path $bd "$ag-s.json") }
& $row HA1 devy DOM 30 $true; & $row HR1 revy DOM 10 $false; & $row HB1 devy CAT 10 $false
$open = @(Get-KitHandoffs 24).agent -contains 'HA1'; & $row HA2 devy DOM 5 $false
"heir:$($open -and @(Get-KitHandoffs 24).agent -notcontains 'HA1')"
$irow = { param($ag, $ar, $ago, $ho) $r = @{ agent = $ag; type = 'devy'; session = "$ag-s"; run = 'wv'; area = $ar; items = 'FUA-groups'; status = $(if ($ho) { 'left' } else { 'working' }); joined = (Get-Date).AddMinutes(-$ago).ToString('o'); beat = (Get-Date).AddMinutes(-$ago).ToString('o') }; if ($ho) { $r.handoffBrief = 'C:/b/i.md' }; $r | ConvertTo-Json | Set-Content (Join-Path $bd "$ag-s.json") }
& $irow HI1 'ord-groups' 30 $true; $iOpen = @(Get-KitHandoffs 24).agent -contains 'HI1'; & $irow HI2 'Order Group window' 5 $false
"items:$($iOpen -and @(Get-KitHandoffs 24).agent -notcontains 'HI1')"
$hw = New-Item -ItemType Directory -Force (Join-Path $env:KIT_TRANSCRIPTS 's2/subagents/workflows/wf_h1'); $htf = Join-Path $hw 'agent-h1.jsonl'; '{}' | Set-Content $htf; $hoW = { param($rn, $ago) [pscustomobject]@{ transcript = $htf; run = $rn; beat = (Get-Date).AddMinutes(-$ago).ToString('o') } }
@{ run = 'wvh' } | ConvertTo-Json | Set-Content (Join-Path (Get-KitPath launches -Create) 'self-buildy-wvh-x.json'); @{ run = 'wvt' } | ConvertTo-Json | Set-Content (Join-Path (Get-KitPath launches) 'self-tidy-wvt-x.json')
$wfLive = Test-KitHandoffByWorkflow (& $hoW 'wvh' 1); $wfTidy = Test-KitHandoffByWorkflow (& $hoW 'wvt' 1); $wfOld = Test-KitHandoffByWorkflow (& $hoW 'wvh' 999)
New-Item -ItemType Directory -Force (Join-Path $env:KIT_TRANSCRIPTS 's2/workflows') | Out-Null; '{"status":"completed"}' | Set-Content (Join-Path $env:KIT_TRANSCRIPTS 's2/workflows/wf_h1.json')
"wfho:$($wfLive -and -not $wfTidy -and -not $wfOld -and -not (Test-KitHandoffByWorkflow (& $hoW 'wvh' 1)) -and -not (Test-KitHandoffByWorkflow ([pscustomobject]@{ transcript = 'C:/x/subagents/agent-z.jsonl'; run = 'wvh'; beat = (Get-Date).ToString('o') })))"
$c = @(@{ label = 'build:area-ASK-3'; created = (Get-Date).AddHours(-2) }, @{ label = 'build:CAT'; created = (Get-Date).AddHours(-2) }) | ForEach-Object { [pscustomobject]$_ }
"collision:$((@(Select-KitOpenCollisions $c @{ 'ASK-3' = (Get-Date).AddHours(-1); CAT = (Get-Date).AddHours(-3) }).label -join ',') -eq 'build:CAT')"
$wd = New-Item -ItemType Directory -Force (Join-Path $env:KIT_TRANSCRIPTS 's1/subagents/workflows/wf_e1'); '{"type":"started","agentId":"a1","label":"review:DOM"}' | Set-Content (Join-Path $wd 'journal.jsonl')
$tf = Join-Path $wd 'agent-a1.jsonl'; @('{"type":"user","message":{"role":"user","content":[{"type":"tool_result","content":"SESSION RV-s   (pass -Session RV-s to beat / check)"}]}}', '{"type":"user","message":{"role":"user","content":[{"type":"tool_result","content":"ok"}]},"toolEndsTurn":true}') | Set-Content $tf
@{ agent = 'RV'; type = 'revy'; session = 'RV-s'; run = ''; status = 'working'; joined = (Get-Date).AddMinutes(-90).ToString('o'); beat = (Get-Date).AddMinutes(-90).ToString('o') } | ConvertTo-Json | Set-Content (Join-Path $bd 'RV-s.json')
$rv = @(Get-KitStatusRows (Get-Date) | Where-Object name -eq 'RV (revy)')[0]
"ended:$($rv.done -eq 'turn complete' -and $rv.tx -eq $tf.ToString() -and $rv.state -ne 'STUCK')"
$pz = { param($kd) [pscustomobject]@{ run = '*'; kind = $kd; state = 'paused'; at = (Get-Date).ToString('o'); released = @() } }   # pause -Kind: product spares kit runs, kit spares product runs
"pausekind:$((Test-KitPauseCovers (& $pz product) 'buildy-0042') -and -not (Test-KitPauseCovers (& $pz product) 'kitty-fix-0011') -and -not (Test-KitPauseCovers (& $pz kit) 'testy-0001') -and (Test-KitPauseCovers (& $pz $null) 'kitty-fix-0011') -and -not @(Get-KitPauseFlags @(& $pz product) @([pscustomobject]@{ run = 'kitty-fix-0011' }) 0).Count)"
# a launch's paused = its pause file path (pause-0001 or pause-all); an old kind-less '*' pause covers kitty runs until resume -Run releases one
$pd = Get-KitPath pauses -Create; foreach ($pn in 'pause-0001', 'pause-all') { @{ run = '*'; state = 'paused'; at = '2026-11-24T15:50:03.688+05:30'; reason = 'owner pause' } | ConvertTo-Json | Set-Content (Join-Path $pd "$pn.json") }
$pa = @('pause-0001', 'pause-all' | ForEach-Object { Get-KitPauseAt (Join-Path $pd "$_.json") })
$po = [pscustomobject]@{ run = '*'; state = 'paused'; released = @('kitty-7') }
"pauseat:$($pa.Count -eq 2 -and -not @($pa | Where-Object { ([datetimeoffset]$_).ToString('HH:mm') -ne (([datetimeoffset]'2026-11-24T15:50:03.688+05:30').ToLocalTime().ToString('HH:mm')) }).Count -and (Get-KitPauseAt '2026-11-24T10:00:00Z') -and $null -eq (Get-KitPauseAt $null) -and (Test-KitPauseCovers $po 'kitty-8') -and -not (Test-KitPauseCovers $po 'kitty-7'))"
# 2026-12-01 (HANDOFF flags on finished work): items merged, the run's workflow completed after it, or a later agent of its type on its subject
# closes a handoff; -Close (supervise) marks it, so it never comes back; an unfinished one stays open (last: its rows and launch would change the cases above)
$drow = { param($ag, $ty, $rn, $it, $sj, $ago, $ho) $r = @{ agent = $ag; type = $ty; session = "$ag-s"; run = $rn; area = "a-$ag"; items = $it; subject = $sj; status = 'left'; joined = (Get-Date).AddMinutes(-$ago).ToString('o'); beat = (Get-Date).AddMinutes(-$ago).ToString('o') }; if ($ho) { $r.handoffBrief = "C:/b/$ag.md" }; $r | ConvertTo-Json | Set-Content (Join-Path $bd "$ag-s.json") }
Update-KitTracking { param($t) $t.tasks['td-1'] = @{ task = 'td-1'; done = $true; mrs = @('g/api!9') } }
@{ run = 'wvf'; completed = (Get-Date).AddMinutes(-5).ToString('o') } | ConvertTo-Json | Set-Content (Join-Path (Get-KitPath launches -Create) 'self-buildy-wvf-x.json')
& $drow HD1 devy wvd 'td-1' '' 40 $true; & $drow HF1 devy wvf '' '' 40 $true; & $drow HK1 kitty kk-1 '' 'subj' 40 $true; & $drow HK2 kitty kk-2 '' 'subj' 20 $false; & $drow HO1 devy wvo 'td-open' '' 40 $true
$hb = Join-Path $args[1] 'hb.md'; '# Handoff: compact layout (task td-1)', 'parent td-open' | Set-Content $hb; & $drow HB2 devy wvb '' '' 40 $false; $hbf = Join-Path $bd 'HB2-s.json'
$hbr = Get-Content $hbf -Raw | ConvertFrom-Json; $hbr | Add-Member handoffBrief $hb; $hbr | ConvertTo-Json | Set-Content $hbf   # no items: its brief's heading names td-1 (done)
$dOpen = @(Get-KitHandoffs 24 -Close).agent; $dMark = (Get-Content (Join-Path $bd 'HD1-s.json') -Raw | ConvertFrom-Json).continuedBy
"done:$(($dOpen -contains 'HO1') -and -not @($dOpen | Where-Object { $_ -in 'HD1', 'HF1', 'HK1', 'HB2' }).Count -and $dMark -eq 'closed: items td-1 merged')"
# 2026-12-02 (HANDOFF kitty-launches kept open after its heir pushed): a lineage heir that left (run <run>-<n>, name <agent>-<n>) closes it; run kn-4 -> kn-5: other work
& $drow HL1 kitty kl '' 'sa' 40 $true; & $drow HX9 kitty kl-2 '' 'sb' 20 $false; & $drow HM1 kitty km '' 'sc' 40 $true; & $drow HM1-2 kitty kmz '' 'sd' 20 $false; & $drow HN1 kitty kn-4 '' 'se' 40 $true; & $drow HN9 kitty kn-5 '' 'sf' 20 $false
# a shared pool slot (devy) is no lineage; the same items in another order are
$pwt = { param($f, $w) $j = Get-Content $f -Raw | ConvertFrom-Json; $j | Add-Member -Force NoteProperty worktrees @($w); $j | ConvertTo-Json | Set-Content $f }
& $drow HP1 devy pa 'tp-1' '' 40 $true; & $drow HP9 devy pb 'tp-9' '' 20 $false; & $pwt (Join-Path $bd 'HP1-s.json') 'D:/pool/java-1'; & $pwt (Join-Path $bd 'HP9-s.json') 'D:/pool/java-1'
& $drow HQ1 devy qa 'tq-1,tq-2' '' 40 $true; & $drow HQ9 devy qb 'tq-2 tq-1' '' 20 $false
$lOpen = @(Get-KitHandoffs 24 -Close).agent
"lineage:$(($lOpen -contains 'HN1') -and ($lOpen -contains 'HP1') -and -not @($lOpen | Where-Object { $_ -in 'HL1', 'HM1', 'HQ1' }).Count -and (Get-Content (Join-Path $bd 'HL1-s.json') -Raw | ConvertFrom-Json).continuedBy -eq 'closed: HX9 (kl-2) reported')"
'@
Expect-Each (Invoke-PsTest 'false-flags' $sfTest @($O, (Kd))) 'supervise false flags: # (heir: same-area new agent id continues a handoff; items: same items, re-worded area; done: merged items, a completed run, a subject heir close it; lineage: a finished heir <run>-<n> / <agent>-<n> closes it; wfho: a live workflow restarts its own handoff, an ended one or none -> the coordinator; collision: a later delivery clears it; ended: a finished workflow agent row is no STUCK)' @('heir', 'items', 'done', 'lineage', 'wfho', 'collision', 'ended', 'pausekind', 'pauseat') 4
Expect 'supervise: retro due only with no open workflow (paused, or between agents, counts as open)' ((Get-Content (Join-Path $src 'skills/bossy/bossy.ps1') -Raw) -like "*if (-not `$done) { `$wfOpen++ }*Phase 'retro'; if (-not `$runTotal -and -not `$wfOpen -and -not `$pausedRuns.Count)*")
Expect 'supervise: a stale planned-area HOLD line is an ACT, other HOLD lines INFO' ((Get-Content (Join-Path $src 'skills/bossy/bossy.ps1') -Raw) -like "*-match '^HOLD \S+: .*\(stale: ') { Flag 'ACT'*")
$tbr = Invoke-PsTest release-tabrow @'
$null = . $args[0] 6>$null
# L1: a release that freed a store lease (gpu) still closes the agent's log-only rows (a swept tab kept its idle WATCH)
Write-KitLeaseLog acquire tab 'stg|t|qa' @{ agent = 'DT' }; function Get-KitGpuState { @{ leases = @(@{ holder = 'DT' }) } }; function Remove-KitGpu { }
$r2 = "$(Invoke-KitReleaseAgent DT)"; "tabrow:$($r2 -match 'DT gpu: 1 lease' -and $r2 -match 'DT: 1 stale log hold' -and -not @(Get-KitResourceRows | Where-Object { $_.agents -contains 'DT' }).Count)"
'@ @($O)
Expect-Each $tbr 'release (from bossy-generic.tests.ps1: its token cap): #' 'tabrow'
# R1: deploy.triggers {<env | repo>: auto} = the owner's standing word: decide check -Gate deploy says WORD for those only
$klR = Join-Path $k 'skills/crafty/kit.local.json'; $klKeepR = if (Test-Path $klR) { [IO.File]::ReadAllText($klR) }
$cfgR = if ($klKeepR) { $klKeepR | ConvertFrom-Json -AsHashtable } else { @{} }; $cfgR.deploy = @{ triggers = @{ 'svc-staging' = 'auto'; 'svc' = 'auto'; 'pyx' = 'auto' } }; $cfgR.repos = @(@{ name = 'pycode'; deploys = @(@{ target = 'pyx-staging' }) }); $cfgR | ConvertTo-Json -Depth 9 | Set-Content $klR
$w5 = pwsh @np $O decide check -Gate deploy -Item pyx-staging | Out-String; $w6 = pwsh @np $O decide check -Gate deploy -Mrs 'grp/pycode!4' | Out-String; $w7 = pwsh @np $O decide check -Gate deploy -Item pyxa-staging | Out-String
Expect "deploy.triggers: a key covers its env group (<key>-*) and the repos deploying there; not a longer name ($(@($w5, $w6, $w7) -join ' / '))" ($w5 -match '^WORD config' -and $w6 -match '^WORD config \(deploy pycode\)' -and $w7 -match '^NO-WORD')
$w1 = pwsh @np $O decide check -Gate deploy -Item svc-staging | Out-String; $w2 = pwsh @np $O decide check -Gate deploy -Mrs 'grp/svc!3' | Out-String; $w3 = pwsh @np $O decide check -Gate deploy -Item web-staging | Out-String; $w4 = pwsh @np $O decide check -Gate deploy -Item 'svc-staging,web-staging' | Out-String
if ($null -ne $klKeepR) { [IO.File]::WriteAllText($klR, $klKeepR) } else { Remove-Item $klR }
Expect "decide check -Gate deploy: an auto env or repo in deploy.triggers = WORD (config); any other env, or a mix, = NO-WORD" ($w1 -match '^WORD config \(deploy svc-staging\)' -and $w2 -match '^WORD config \(deploy svc\)' -and $w3 -match '^NO-WORD' -and $w4 -match '^NO-WORD')
# parent rollup id compare: the strip is the tracker's own branch tag + '#', never one vendor's prefix
$idk = foreach ($tt in 'jira', 'linear', 'clickup') { Invoke-PsTest "idkey-$tt" @'
$env:KIT_TRACKER_TYPE = $args[1]; . $args[0]
"$($args[1]):" + ((@('PROJ-12', 'https://x.test/browse/x#ENG-7', 'CU-a1b2', ' CU-9 ') | ForEach-Object { ConvertTo-KitTrackerKey $_ }) -join ',')
'@ @((Join-Path $k 'skills/crafty/crafty.ps1'), $tt) }
Expect "parent rollup id key: jira / linear ids kept whole (PROJ-12, ENG-7, CU-a1b2 untouched), clickup strips its CU- tag ($($idk -join ' | '))" (
  @($idk -ceq 'jira:PROJ-12,ENG-7,CU-a1b2,CU-9').Count -eq 1 -and @($idk -ceq 'linear:PROJ-12,ENG-7,CU-a1b2,CU-9').Count -eq 1 -and @($idk -ceq 'clickup:PROJ-12,ENG-7,a1b2,9').Count -eq 1)
# own tasks (owner 2026-12-02): the login user's ids match what view / list return (linear: id and name); an unknown person never becomes the login user
$own = Invoke-PsTest 'owner-linear' @'
$env:KIT_TRACKER_TYPE = 'linear'; . $args[0]; . (Join-Path (Split-Path $args[0]) 'adapters/tracker-linear.ps1')
function __TrLin { @{ viewer = @{ id = 'u-1'; name = 'Me Dev' } } }; function __TrLinUser { }
$script:__trMe = $null; $script:__trDry = $false; "me:$(@(Get-TrackerMe) -join ',')|$(Test-TrackerAssigned @('Me Dev'))|$(Test-TrackerAssigned @('Other'))|$(@(Get-TrackerPerson 'No Body') -join ',')|$(@(Get-TrackerPerson 'me dev') -join ',')"
'@ @((Join-Path $k 'skills/crafty/crafty.ps1'))
Expect "own tasks, linear: owner = viewer id and name, an assignee name matches, an unknown person stays that name, the login user's own name = all its ids ($($own -join ' '))" (@($own -ceq 'me:u-1,Me Dev|True|False|No Body|u-1,Me Dev').Count -eq 1)
# an org without promoted / inTest (tracker.statuses.<role> null): each write of them is kept with a SKIPPED that names the role
# (deploys.ps1 intest reads 'has no inTest status' as kept, not MARKED), the parent follows the roles in use, reads match no off role
$ko = New-TestKit rollupoff; Set-JsonFile (Join-Path $ko 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'none'; statuses = @{ promoted = $null; inTest = $null } } }
$ro = Invoke-PsTest rolesoff @'
$env:KIT_TRACKER_TYPE = 'none'; . $args[0]; $ErrorActionPreference = 'Stop'
function Mk($n, $par) { (__TrA 'create' @{ name = $n; parent = $par }).id }; function St($i) { (Get-TrackerTask $i).status }
$p = Mk 'Ask' $null; $a = Mk 'A' $p; $b = Mk 'B' $p; Clear-TrackerMemo $p
Set-TrackerStatus $a 'review' | Out-Null; Set-TrackerStatus $b 'review' | Out-Null; "par:$(St $p)"
"pro:$(Set-TrackerStatus $a 'promoted')|$(St $a)"; "int:$(Set-TrackerStatus $a 'inTest' -Deployed deploy-intest)|$(St $a)"
Set-TrackerStatus $a 'closed' | Out-Null; "cls:$(St $a)|$(St $p)"
"rd:$(Test-TrackerStatus 'in test' 'inTest')|$(Test-TrackerStatus 'promoted' 'promoted')|$(Test-TrackerStatusOff 'inTest')|$(Test-TrackerStatusOff 'review')"
'@ @((Join-Path $ko 'skills/crafty/crafty.ps1'))
$ov = { param($key) "$(@($ro | Where-Object { "$_" -like "${key}:*" })[0])".Substring($key.Length + 1) }
Expect "org without promoted / inTest: writes kept with SKIPPED 'has no <role> status', parent follows review, reads match no off role ($($ro -join ' | '))" (
  (& $ov 'par') -eq 'for review' -and (& $ov 'pro') -match '^SKIPPED: \S+ kept: the org has no promoted status\|for review$' -and (& $ov 'int') -match 'has no inTest status.*\|for review$' -and
  (& $ov 'cls') -eq 'closed|for review' -and (& $ov 'rd') -eq 'False|False|True|False')
Remove-TestKit $ko
Remove-TestKit $k
Complete-Tests
