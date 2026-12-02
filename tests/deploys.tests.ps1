#Requires -Version 7
<#
tests/deploys.tests.ps1: deploy plan / request / record batching, trigger owner vs ask, UNKNOWN on a failed check.
Usage: pwsh -NoProfile -File tests/deploys.tests.ps1 (New-TestKit gets the deploys adapters: $TestKitFiles).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$env:KIT_TEST_SHIM = Join-Path $PSScriptRoot 'hostverb-shim.ps1'   # GitLab-path mocks behind host verbs
$TestKitFiles = @('skills/bossy/adapters/deploy-merge.ps1', 'skills/bossy/adapters/deploys.ps1', 'skills/bossy/deploys.md', 'skills/pokey/adapters/deployed-checks.ps1')   # copied into every New-TestKit kit
$k = New-TestKit deploys; $O = Join-Path $k 'skills/bossy/bossy.ps1'; $tf = Join-Path $k '.state/tracking.json'
$cfgF = Join-Path $k 'skills/crafty/kit.local.json'; $dep = { Px $O deploy @args }
$J0 = $J; $J = { param($o, $f, [int]$d = 8) if ($f -eq $tf) { Remove-Item (Join-Path $k '.state/tasks'), (Join-Path $k '.state/automerge.json') -Recurse -Force -ErrorAction SilentlyContinue }; & $J0 $o $f $d }   # a tracking.json fixture replaces the state it moved into
& $J @{ repos = @(@{ name = 'api'; deploys = @(@{ target = 'stage'; branch = 'staging'; job = 'deploy' }, @{ target = 'prod'; branch = 'production'; job = 'deploy' }, @{ target = 'live'; production = $true }, @{ target = 'preprod'; production = $false }) }); deploy = @{ productionPattern = '(?i)prod|critical'; trigger = 'ask'; minIntervalHours = @{ default = 4 } } } $cfgF
$null = New-Item -ItemType Directory -Force (Split-Path $tf); & $J @{ tasks = @{ t1 = @{ task = 't1'; mrs = @('api!1'); done = $true; doneAt = (Get-Date).ToString('s') }; t2 = @{ task = 't2'; mrs = @('api!2'); done = $false } }; automerge = @{} } $tf
$fx = Join-Path (Kd) 'deploy-fixture.json'
& $J @{ mrs = @{ 'api!1' = @{ rows = @(@{ target = 'stage'; state = 'NOT-DEPLOYED'; detail = 'x' }) }; 'api!2' = @{ rows = @(@{ target = 'stage'; state = 'DEPLOYED'; detail = 'live' }) }; 'api!3' = @{ rows = @(@{ target = 'stage'; state = 'NOT-DEPLOYED'; detail = 'x' }) } }; lastCi = @{ stage = (Get-Date).AddHours(-6).ToString('s') } } $fx
$plan = { @(& $dep plan -Offline $fx -Json | ConvertFrom-Json) }; $p = & $plan
Expect 'deploy plan: production by name / flag / false; one ASK batch for stage' (($p.target -join ',') -eq 'stage,preprod' -and $p[0].target -eq 'stage' -and $p[0].status -eq 'ASK' -and (@($p[0].mrs.mr) -join ',') -eq 'api!1')
$fxs = Join-Path (Kd) 'deploy-fixture-scope.json'; $fo = Read-Json $fx; $fo | Add-Member -Force NoteProperty scope @(@{ mr = 'api!1'; files = 3; source = @('src/Inv.java'); test = 2; globs = @('cypress/**'); outside = @('src/Inv.java') }); & $J $fo $fxs
$sj = @(& $dep plan -Offline $fxs -Json | ConvertFrom-Json)[0].mrs[0]; $st = & $dep plan -Offline $fxs | Out-String
Expect "deploy plan: each MR's source / test file counts; an OUT-OF-AREA MR named with its files (incident 2026-11-14)" ($sj.files -eq 3 -and "$($sj.outOfArea)" -eq 'src/Inv.java' -and $st -match '3 file\(s\): 1 source, 2 test' -and $st -match 'OUT-OF-AREA: api!1 changes 1 file\(s\) outside its area \(cypress/\*\*\): src/Inv\.java')
$null = & $dep request -Mrs 'https://git.example.com/g/api/-/merge_requests/3' -Run w2 -Offline $fx; $p = & $plan
Expect 'deploy request: another session''s MR joins the same batch' ((@($p[0].mrs.mr | Sort-Object) -join ',') -eq 'api!1,api!3')
$pcf = Join-Path (TkPath $k deploys -Create) 'plan-cache.json'; $bgp = Join-Path (TkPath $k background -Create) (& { . (Lib); ConvertTo-KitSlug 'bossy.ps1 deploy plan' })
foreach ($f in $pcf, "$bgp.out", "$bgp.json") { '{"at":"2020-01-01","ask":["stage: 1 MR(s) (api!1)"],"pid":1}' | Set-Content $f }
$null = & $dep record -Env stage -Mrs 'api!1','api!3' -By tester; $p = & $plan
Expect 'deploy record: WAIT in the window, the request cleared; the cached + background plan dropped (no second ask)' ($p[0].status -eq 'WAIT' -and -not @($p[0].pending).Count -and -not (Test-Path $pcf) -and -not (Test-Path "$bgp.out") -and -not (Test-Path "$bgp.json"))
# deploy.minIntervalScope: repo (default) = another repo's deploy to the env starts no window for web (owner 2026-11-19: a UI deploy waited on a backend one); env = it does
$fxw = Join-Path (Kd) 'deploy-fixture-w.json'; & $J @{ mrs = @{ 'web!1' = @{ rows = @(@{ target = 'stage'; state = 'NOT-DEPLOYED'; detail = 'x' }) } }; lastCi = @{ stage = (Get-Date).AddHours(-6).ToString('s') } } $fxw
$cfgW = { param($sc) @{ repos = @(@{ name = 'api'; deploys = @(@{ target = 'stage' }) }, @{ name = 'web'; deploys = @(@{ target = 'stage' }) }); deploy = @{ trigger = 'ask'; minIntervalHours = 4; minIntervalScope = $sc } } }
$null = & $dep request -Mrs 'web!1' -Run w6 -Offline $fxw; $wsc = foreach ($sc in 'repo', 'env') { & $J (& $cfgW $sc) $cfgF; $pw = @(@(& $dep plan -Offline $fxw -Json | ConvertFrom-Json) | Where-Object target -eq stage)[0]; "$sc=$($pw.status)/$($pw.windowScope)/$(@($pw.mrs.mr) -join ',')" }
$dlg = TkPath $k deploy-log; $dl0 = @(Get-Content $dlg); & $J (& $cfgW 'repo') $cfgF; Add-Content $dlg (@{ target = 'stage'; at = (Get-Date).ToString('s'); by = 'hand' } | ConvertTo-Json -Compress)   # a log line without MRs: every repo's window
$wsc += "nomrs=$(@(@(& $dep plan -Offline $fxw -Json | ConvertFrom-Json) | Where-Object target -eq stage)[0].status)"; Set-Content $dlg $dl0
& $J @{ repos = @(@{ name = 'api'; deploys = @(@{ target = 'stage'; branch = 'staging'; job = 'deploy' }, @{ target = 'prod'; branch = 'production'; job = 'deploy' }, @{ target = 'live'; production = $true }, @{ target = 'preprod'; production = $false }) }); deploy = @{ productionPattern = '(?i)prod|critical'; trigger = 'ask'; minIntervalHours = @{ default = 4 } } } $cfgF
Expect "deploy window per repo: api's record keeps web's batch askable (repo), env scope and a record without MRs wait ($($wsc -join ' '))" (($wsc -join ' ') -eq 'repo=ASK/repo/web!1 env=WAIT/env/web!1 nomrs=WAIT')
# a host-group name (no repos[].deploys target) is refused; a list records each target; a recorded MANUAL MR leaves the batch
$fxm = Join-Path (Kd) 'deploy-fixture-m.json'; & $J @{ mrs = @{ 'api!7' = @{ rows = @(@{ target = 'preprod'; state = 'MANUAL'; detail = 'by hand' }) } } } $fxm
$null = & $dep request -Mrs 'api!7' -Run w5 -Offline $fxm; $m0 = @(@(& $dep plan -Offline $fxm -Json | ConvertFrom-Json) | Where-Object target -eq preprod).mrs.Count
$ru = & $dep record -Env 'stage-group' -Mrs 'api!7' | Out-String; $ruc = $LASTEXITCODE; $rl0 = @(Get-Content (TkPath $k deploy-log)).Count
$null = & $dep record -Env 'stage,preprod' -Mrs 'api!7' -By tester; $rl = @(Get-Content (TkPath $k deploy-log) | ConvertFrom-Json | Select-Object -Last 2).target -join ','
$m1 = @(@(& $dep plan -Offline $fxm -Json | ConvertFrom-Json) | Where-Object target -eq preprod).mrs.Count
Expect "deploy record: an unknown target refused (exit 2, nothing logged), a list = one line per target, a recorded MANUAL MR leaves the batch ($ruc $rl $m0>$m1)" ($ruc -eq 2 -and $ru -match 'unknown target\(s\) stage-group' -and $rl0 -eq 1 -and $rl -eq 'stage,preprod' -and $m0 -eq 1 -and $m1 -eq 0)
& $J @{ repos = @(@{ name = 'api'; deploys = @(@{ target = 'stage'; branch = 'staging'; job = 'deploy' }) }, @{ name = 'py'; deploys = @(@{ target = 'pystage' }) }) } $cfgF
$fx2 = Join-Path (Kd) 'deploy-fixture2.json'; & $J @{ mrs = @{ 'api!5' = @{ rows = @(@{ target = 'stage'; state = 'UNKNOWN'; detail = 'cannot reach the host' }) } } } $fx2
$dr = & $dep request -Mrs 'api!5' -Run w4 -Offline $fx2 | Out-String
Expect 'deploy request: only the MR repo''s deploys; UNKNOWN names the deploy and why' ($dr -match 'DEPLOY stage: UNKNOWN: the deploy check failed: api!5: cannot reach the host' -and $dr -notmatch 'pystage')
$null = & $dep record -Env stage -Mrs 'api!5' -By tester
& $J @{ repos = @(@{ name = 'api'; deploys = @(@{ target = 'stage'; branch = 'staging'; job = 'deploy' }) }) } $cfgF
$null = & $dep request -Mrs 'api!3' -Run w3 -Offline $fx; $p = & $plan
Expect 'deploy plan: trigger owner -> READY in the window, never ASK / WAIT' ($p[0].status -eq 'READY' -and $p[0].trigger -eq 'owner')
# done + live on every test env (liveOn), or done without doneAt (an old record): not looked up, not in the batch
& $J @{ repos = @(@{ name = 'api'; deploys = @(@{ target = 'stage' }, @{ target = 'qa2' }) }) } $cfgF
$now = (Get-Date).ToString('s'); $nd = @{ rows = @(@{ target = 'stage'; state = 'NOT-DEPLOYED'; detail = 'x' }, @{ target = 'qa2'; state = 'NOT-DEPLOYED'; detail = 'x' }) }
& $J @{ tasks = @{ a = @{ task = 'a'; mrs = @('api!7'); done = $true; doneAt = $now; liveOn = @('stage', 'qa2') }; b = @{ task = 'b'; mrs = @('api!8'); done = $true }; c = @{ task = 'c'; mrs = @('api!9'); done = $true; doneAt = $now; liveOn = @('stage') } }; automerge = @{} } $tf
$fx3 = Join-Path (Kd) 'deploy-fixture3.json'; & $J @{ mrs = @{ 'api!7' = $nd; 'api!8' = $nd; 'api!9' = $nd } } $fx3
$p = @(& $dep plan -Offline $fx3 -Json | ConvertFrom-Json)
Expect 'deploy plan: skips a task live on every test env and a done task without doneAt' ((@($p | Where-Object target -eq 'stage' | ForEach-Object { $_.mrs.mr }) -join ',') -eq 'api!9')
# an open task untouched for -Days (14) is not this plan's: October's 94 MRs filled it
& $J @{ tasks = @{ d = @{ task = 'd'; mrs = @('api!10'); done = $false; created = (Get-Date).AddDays(-30).ToString('s') }; e = @{ task = 'e'; mrs = @('api!11'); done = $false; created = (Get-Date).AddDays(-30).ToString('s'); allMergedAt = $now } }; automerge = @{} } $tf
$fx5 = Join-Path (Kd) 'deploy-fixture5.json'; & $J @{ mrs = @{ 'api!10' = $nd; 'api!11' = $nd } } $fx5
$p = @(& $dep plan -Offline $fx5 -Json | ConvertFrom-Json)
Expect 'deploy plan: an open task with no activity in -Days is skipped; one merged recently stays' ((@($p | Where-Object target -eq 'stage' | ForEach-Object { $_.mrs.mr }) -join ',') -eq 'api!11')
# one repo, two products: an MR counts only where deploys[].from has its target branch and deploys[].paths a file it touched
& $J @{ repos = @(@{ name = 'web'; deploys = @(@{ target = 'a-st'; from = 'a-main' }, @{ target = 'b-st'; from = @('main'); paths = @('b/ui/**', 'b/[id]/*.ts') }, @{ target = 'c-st' }) }) } $cfgF
& $J @{ tasks = @{ f = @{ task = 'f'; mrs = @('web!1', 'web!2', 'web!3', 'web!4', 'web!5', 'web!6'); done = $true; doneAt = $now } }; automerge = @{} } $tf
$nd3 = { param($tb, $ps, $ov) @{ targetBranch = $tb; paths = $ps; overflow = $ov; rows = @('a-st', 'b-st', 'c-st' | ForEach-Object { @{ target = $_; state = 'NOT-DEPLOYED'; detail = 'x' } }) } }
$fx4 = Join-Path (Kd) 'deploy-fixture4.json'; & $J @{ mrs = @{ 'web!1' = (& $nd3 'a-main' @('a/ui/x.ts')); 'web!2' = (& $nd3 'main' @('b/ui/y.ts')); 'web!3' = (& $nd3 'main' @('a/old/z.ts')); 'web!4' = (& $nd3 $null $null); 'web!5' = (& $nd3 'main' @('b/[id]/p.ts')); 'web!6' = (& $nd3 'main' @('a/x.ts') $true) } } $fx4
$p = @(& $dep plan -Offline $fx4 -Json | ConvertFrom-Json); $by = { param($t) (@(@($p | Where-Object target -eq $t).mrs.mr) | Sort-Object) -join ',' }
Expect "deploy plan: deploys[].from / paths pick the targets an MR feeds; an unknown branch, a missing or cut file list keeps it; [id] is literal ($(& $by a-st) | $(& $by b-st) | $(& $by c-st))" ((& $by a-st) -eq 'web!1,web!4' -and (& $by b-st) -eq 'web!2,web!4,web!5,web!6' -and (& $by c-st) -eq 'web!1,web!2,web!3,web!4,web!5,web!6')
$sup = (Get-Content (Join-Path $k 'skills/bossy/adapters/deploys.ps1') -Raw) -match "deploy\.trigger' 'owner'\)\)\.ToLower\(\) -eq 'ask'"
Expect 'supervise: DEPLOY ASK only under trigger ask' $sup
$dps = Get-Content (Join-Path $k 'skills/bossy/adapters/deploys.ps1') -Raw
$preg = (Get-Content (Join-Path $src 'skills/bossy/params.registry.json') -Raw | ConvertFrom-Json).params
Expect 'deploy plan: -TimeoutSec from deploy.deployedTimeoutSec (100 s); supervise passes deploy.planTimeoutSec (600 s, params.registry.json); a record triggers a learn pass' ($dps -match "\[int\]\`$TimeoutSec = \(Get-KitParam 'deploy\.deployedTimeoutSec'\)\)" -and $preg.'deploy.deployedTimeoutSec' -match 'default=100\b' -and $dps -match "'-TimeoutSec', \[int\]\(Get-KitParam 'deploy\.planTimeoutSec'\)" -and $dps -match 'Add-KitParamTrigger deploy' -and (Get-Content (Join-Path $src 'skills/bossy/params.registry.json') -Raw | ConvertFrom-Json).params.'deploy.planTimeoutSec' -match 'default=600\b')
# one pokey.ps1 deployed per repo, in parallel, each MR on the targets it needs: a crashed or slow run is UNKNOWN (never NOTHING), the others stand
$fRepos = @(foreach ($n in 'bad', 'slow', 'good', 'part', 'crash', 'many') { @{ name = $n; deploys = @(@{ target = $n }) } }) + @(@{ name = 'two'; deploys = @(@{ target = 'ta' }, @{ target = 'tb' }) }, @{ name = 'fr'; deploys = @(@{ target = 'fa'; from = 'x-main' }, @{ target = 'fb' }) })
& $J @{ repos = $fRepos } $cfgF
& $J @{ tasks = @{ u = @{ task = 'u'; mrs = @(@(foreach ($n in 'bad', 'slow', 'good', 'part', 'crash', 'two') { "$n!1"; "$n!2" }) + @(1..9 | ForEach-Object { "many!$_" }) + @('fr!1', 'fr!2')); done = $false } }; automerge = @{} } $tf
$fq = Join-Path (Kd) 'fake-deployed.ps1'
Set-Content $fq @'
$t = $args[[array]::IndexOf($args, '-Target') + 1]; $ms = @($args[[array]::IndexOf($args, '-Mrs') + 1] -split ','); Set-Content (Join-Path $env:FAKE_LOG "$PID.txt") "$t|$($ms -join ',')"   # one file per child: parallel appends to one file tore lines
if ($t -eq 'good') { Set-Content $env:FAKE_TO $args[[array]::IndexOf($args, '-TimeoutSec') + 1] }
if ($t -eq 'slow' -and $env:FAKE_HANG) { Start-Sleep 120 }
if ($t -eq 'bad') { 'pokey.ps1: usage error'; exit 2 }
foreach ($y in $t -split ',') { "{`"mr`":`"$($ms[0])`",`"target`":`"$y`",`"state`":`"NOT-DEPLOYED`",`"detail`":`"x`"}" }
if ($t -eq 'part' -and $env:FAKE_HANG) { Start-Sleep 120 }; if ($t -eq 'crash') { exit 3 }   # <repo>!1 checked, <repo>!2 never
if ($t -match ',') { "{`"mr`":`"$($ms[1])`",`"target`":`"$t`",`"state`":`"UNKNOWN`",`"detail`":`"deadline`"}"; exit 1 }   # a row for no one target
foreach ($y in $t -split ',') { "{`"mr`":`"$($ms[1])`",`"target`":`"$y`",`"state`":`"DEPLOYED`",`"detail`":`"live`"}" }
'@ -Encoding utf8
$ut = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
$KitCmd.qa = $args[1]; $env:FAKE_TO = $args[2]; $env:FAKE_LOG = $args[3]; $null = New-Item -ItemType Directory -Force $env:FAKE_LOG; $sw = [Diagnostics.Stopwatch]::StartNew(); $script:KitMrTb = @{ 'fr!1' = 'y-main'; 'fr!2' = 'y-main' }
# no child hangs here: the plan ends when the last one exits, so a cold pwsh start under a loaded suite (4 s deadline: children killed unlogged) cannot cut it
$p = @(Invoke-Deploy plan -Json -TimeoutSec 100 | ConvertFrom-Json); $s = @{}; foreach ($x in $p) { $s[$x.target] = $x }
"bad:$($s.bad.status -eq 'UNKNOWN' -and $s.bad.why -match 'exit 2 on bad')"
"good:$($s.good.status -eq 'READY' -and (@($s.good.mrs.mr) -join ',') -eq 'good!1')"
"feeds:$($s.fa.status -eq 'NOTHING' -and -not $s.fa.why -and $s.fb.status -eq 'READY' -and $s.fb.why -match 'fr!2: deadline')"
"crash:$($s.crash.status -eq 'READY' -and $s.crash.why -match 'crash!2: not checked: pokey\.ps1 deployed exit 3 on crash')"
"childcap:$((Get-Content $env:FAKE_TO) -as [int] -in 1..88)"
# children run side by side and log in finish order: the slice sizes compare sorted
$lg = @(Get-ChildItem $env:FAKE_LOG -File | Get-Content); "slices:$((@($lg | Where-Object { $_ -like 'many|*' } | ForEach-Object { @(($_ -split '\|')[1] -split ',').Count } | Sort-Object -Descending) -join ',') -eq '4,4,1')";"perrepo:$($lg.Count -eq 10 -and $lg -contains 'ta,tb|two!1,two!2' -and $s.ta.status -eq 'READY' -and $s.tb.status -eq 'READY' -and $s.ta.why -match 'two!2: deadline' -and $s.tb.why -match 'two!2: deadline')"
Remove-Item (Join-Path $env:FAKE_LOG '*'); $null = Invoke-Deploy plan -Env tb -Json -TimeoutSec 100; "needed:$((@(Get-ChildItem $env:FAKE_LOG -File | Get-Content) -join ';') -eq 'tb|two!1,two!2')"
# slow / part hang until killed: the deadline (15 s -> 13.5 s) leaves part time to print its first row under load
$env:FAKE_HANG = '1'; $sw = [Diagnostics.Stopwatch]::StartNew(); $p = @(Invoke-Deploy plan -Json -TimeoutSec 15 | ConvertFrom-Json); $s = @{}; foreach ($x in $p) { $s[$x.target] = $x }
"slow:$($s.slow.status -eq 'UNKNOWN' -and $s.slow.why -match 'timed out after 15 s on slow')"
"part:$($s.part.status -eq 'READY' -and (@($s.part.mrs.mr) -join ',') -eq 'part!1' -and $s.part.why -match 'part!2: not checked: .*timed out after 15 s on part')"
"parallel:$($sw.Elapsed.TotalSeconds -lt 60)"
$null = Invoke-Deploy plan -TimeoutSec 15   # text mode: each row on stderr as it comes, a hanging env's too
'@
$res = Invoke-PsTest 'deploy-unknown' $ut @($O, $fq, (Join-Path (Kd) 'child-timeout.txt'), (Join-Path (Kd) 'child-calls'))
Expect-Each $res 'deploy plan: one run per repo (slices of 4+ MRs) in parallel with only the targets each MR needs, a failed one UNKNOWN; a timeout keeps the rows already checked; each child gets the time left as -TimeoutSec (#)' @('bad', 'slow', 'good', 'part', 'crash', 'parallel', 'childcap', 'perrepo', 'needed', 'slices', 'feeds')
$all = $res -join "`n"
Expect 'deploy plan: each NOT-DEPLOYED row printed as its check ends (a slow env''s too), DEPLOYED / UNKNOWN only counted per state' ($all -match '(?m)^\s+part!1 @ part: NOT-DEPLOYED x' -and $all -notmatch '(?m)^\s+good!2 @ good: DEPLOYED live' -and $all -match 'deploy plan probes: DEPLOYED \d+ · NOT-DEPLOYED \d+')
# an MR whose merge is in the deploy branch's last green job: DEPLOYED from one git rev-list, never probed; the request is on disk before the probe
$gr = Join-Path (Kd) 'anc-repo'; $null = git init -q -b main $gr; git -C $gr -c user.name=t -c user.email=t@t commit -q --allow-empty -m c1
$c1 = git -C $gr rev-parse HEAD; git -C $gr branch staging; git -C $gr -c user.name=t -c user.email=t@t commit -q --allow-empty -m c2; $c2 = git -C $gr rev-parse HEAD
& $J @{ repos = @(@{ name = 'api'; checkout = $gr; deploys = @(@{ target = 'stage'; branch = 'staging'; job = 'deploy' }) }) } $cfgF
& $J @{ tasks = @{ v = @{ task = 'v'; mrs = @('api!1'); done = $false } }; automerge = @{} } $tf
$fa = Join-Path (Kd) 'fake-deployed-anc.ps1'
Set-Content $fa @'
$m = $args[[array]::IndexOf($args, '-Mrs') + 1]; Add-Content $env:FAKE_ASKED $m
$pend = (Test-Path $env:FAKE_PENDING) -and (Get-Content $env:FAKE_PENDING -Raw) -match 'api!2'
foreach ($x in $m -split ',') { "{`"mr`":`"$x`",`"target`":`"stage`",`"state`":`"NOT-DEPLOYED`",`"detail`":`"pending:$pend`"}" }
exit 1
'@ -Encoding utf8
$ua = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
. $env:KIT_TEST_SHIM
$KitCmd.qa = $args[1]; $c1 = $args[2]; $c2 = $args[3]; $env:FAKE_ASKED = $args[4]; $env:FAKE_PENDING = Join-Path (Get-KitPath deploys -Create) 'pending.json'; Remove-Item $env:FAKE_PENDING -ErrorAction SilentlyContinue
function Invoke-HostApi([string]$Path) {
  if ($Path -match 'merge_requests\?') { if ($Path -match 'page=1') { @([pscustomobject]@{ iid = 1; merge_commit_sha = $c1; target_branch = 'main' }, [pscustomobject]@{ iid = 2; merge_commit_sha = $c2; target_branch = 'main' }) }; return }
  if ($Path -match 'pipelines/7/jobs') { return @([pscustomobject]@{ name = 'deploy'; status = 'success' }) }
  if ($Path -match 'pipelines\?') { return @([pscustomobject]@{ id = 7; sha = $c1; status = 'success'; updated_at = (Get-Date).AddHours(-6).ToString('s') }) }
}
$sum = @(@(Invoke-Deploy request -Mrs 'api!2' -Run w9 -Json) -join "`n" | ConvertFrom-Json); $p = @(Get-Content -Raw -LiteralPath $sum[0].file | ConvertFrom-Json); $asked = @(Get-Content $env:FAKE_ASKED)
"skip:$(($asked -join ';') -eq 'api!2')"
"batch:$($p[0].status -eq 'READY' -and (@($p[0].mrs.mr) -join ',') -eq 'api!2' -and (@($sum[0].mrs) -join ',') -eq 'api!2')"
"first:$($p[0].mrs[0].detail -eq 'pending:True')"
$rp = @(Get-KitValue 'repos' @()); $two = @([pscustomobject]@{ name = 'api'; checkout = $rp[0].checkout; deploys = @($rp[0].deploys[0], [pscustomobject]@{ target = 'stage'; ssh = @{ host = 'h' } }) })
$gone = @([pscustomobject]@{ name = 'api'; checkout = 'Z:/no-such-checkout'; deploys = $rp[0].deploys })
"degrade:$((Get-DeployedByAncestry @('api!1') $two @('stage')).Count -eq 0 -and (Get-DeployedByAncestry @('api!1') $gone @('stage')).Count -eq 0 -and (Get-DeployedByAncestry @('api!1') $rp @('stage') 14 (Get-Date).AddSeconds(-1)).Count -eq 0)"
# no -Until: a third of deploy.planTimeoutSec (deploy.ancestryBudgetSec was read only there, never learned: removed)
$ancUntil = @((Get-Command Get-DeployedByAncestry).ScriptBlock.Ast.Parameters) | Where-Object { $_.Name.VariablePath.UserPath -eq 'Until' }
$ancRx = 'deploy\.planTimeoutSec.{0,4}/ 3'; $ancOk = "$($ancUntil.DefaultValue)" -match $ancRx -and $null -eq (Get-KitParamSpec 'deploy.ancestryBudgetSec')
"until:$ancOk"
'@
$res = Invoke-PsTest 'deploy-ancestry' $ua @($O, $fa, $c1, $c2, (Join-Path (Kd) 'asked.txt'))
Expect-Each $res 'deploy plan: an MR in the last green deploy job is not probed; the request is recorded before the probe; another deploy to the same env, no checkout or a passed deadline -> probed; the default deadline from deploy.planTimeoutSec (#)' @('skip', 'batch', 'first', 'degrade', 'until') -Show 8
$pt = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
function Within($n) { $true }; function Invoke-Bounded { $script:calls++; $script:planOut }
$pc = Join-Path (Get-KitPath deploys -Create) 'plan-cache.json'; Remove-Item $pc -ErrorAction SilentlyContinue
$now = Get-Date; $script:planOut = @(); $r = @(Get-KitSuperviseFlagsDeploys)
"none:$(-not (Test-Path $pc) -and -not $r.Count)"
$script:planOut = @('[{"target":"stage","status":"READY","mrs":[{"mr":"api!1"}]}]'); $r = @(Get-KitSuperviseFlagsDeploys)
"good:$(($r.info -join ';') -match '^deploy ready: stage \(1 MR\(s\)\) \(waits for a person.s deploy <env>\)$')"
Remove-Item $pc; $script:planOut = @('[{"target":"stage","status":"READY","mrs":[{"mr":"api!1","outOfArea":["src/A.java"]}]}]'); $r = @(Get-KitSuperviseFlagsDeploys)
"oa:$(($r.info -join ';') -match '^deploy batch has OUT-OF-AREA MR\(s\): api!1 \(1 file\(s\) outside its area\) .*;deploy ready: stage')"
$now = (Get-Date).AddMinutes(90); $script:calls = 0; $script:planOut = @(); $r = @(Get-KitSuperviseFlagsDeploys)
"stale:$($script:calls -eq 1 -and ($r.info -join ';') -match 'deploy ready: stage .*plan 9\d min old, refresh pending' -and [int]($now - [datetime](Get-Content $pc -Raw | ConvertFrom-Json).asked).TotalMinutes -eq 90)"   # no output: the last ask's run still goes
$script:planOut = @('WATCH background x failed: boom'); $r = @(Get-KitSuperviseFlagsDeploys)
"watch:$(@($r | Where-Object level -eq 'WATCH').what -match 'deploy plan: background x failed: boom' -and ($r.info -join ';') -match 'stage')"
$now = $now.AddMinutes(5); $script:planOut = @('[]'); $r = @(Get-KitSuperviseFlagsDeploys)   # a background plan: as old as the ask that started it (5 min ago)
"empty:$(-not @($r | Where-Object info).Count -and [int]($now - [datetime](Get-Content $pc -Raw | ConvertFrom-Json).at).TotalMinutes -eq 5)"
Update-KitTracking { param($t) $t.tasks.d1 = @{ task = 'd1'; mrs = @('api!1'); done = $true; doneAt = $now.ToString('o') } }
$script:planOut = @('WATCH background d failed: boom'); $r = @(Get-KitSuperviseFlagsDeploys -AutoFix)   # a deployed check with no JSON: flagged, not stamped (asked again)
"live:$(@($r.what -match '^deployed check d1: background d failed').Count -and -not (Read-KitTracking).tasks.d1.liveCheckedAt)"
Set-KitTaskFields d1 @{ inTestDue = $now.ToString('o') }; Update-KitTracking { param($t) $t.tasks.d2 = @{ task = 'd2'; inTestDue = $now.ToString('o') } }
function Invoke-Bounded { param($s, $a) if ($a[1] -eq 'intest') { $script:it = $a; @('MARKED  d2  in test (api!2 on stage) | n', 'ERROR d1  could not set status: x', 'WAIT  d5  api!5 not checked | n', 'WAIT  d6  api!6 not live on: stage | n', 'mark-in-test: 4 task(s) checked: 1 moved to in test, 1 blocked (d1: x)') } }
$swf = Join-Path (Get-KitPath deploys) 'intest-sweep.json'; $null = Get-KitSuperviseFlagsDeploys -AutoFix; $thr = -not $script:it   # a sweep just ran: a due retry waits 10 min
Remove-Item $swf; $r = @(Get-KitSuperviseFlagsDeploys -AutoFix); $tk = (Read-KitTracking).tasks
"intest:$($thr -and ($script:it -join ' ') -eq 'deploy intest -Apply' -and @($r | Where-Object { "$($_.what)" -eq 'auto-fixed: FIXED d2: promoted -> in test, every MR live (api!2 on stage)' }).Count -eq 1 -and @($r | Where-Object { "$($_.what)" -match '^STATUS d5: deployed state unknown: api!5 not checked' }).Count -eq 1 -and -not @($r | Where-Object { "$($_.what)" -match 'd6' }).Count -and @($r | Where-Object { $_.level -eq 'WATCH' -and "$($_.what)" -match '^STATUS d1: every MR live' }).Count -eq 1 -and $tk.d1.inTestDue -and -not $tk.d2.inTestDue)"
# no due task: ALL promoted tasks every deploy.inTestSweepMinutes (no -Task), once per window; a QA run older than doneAt covers nothing
Update-KitTracking { param($t) foreach ($k in 'd1', 'd2') { $t.tasks[$k].inTestDue = $null }; $t.tasks.q1 = @{ task = 'q1'; mrs = @('api!7'); done = $true; doneAt = $now.ToString('o'); qaCovered = @('2020-01-01-120000-x') }; $t.tasks.q2 = @{ task = 'q2'; mrs = @('api!8'); done = $true; doneAt = $now.ToString('o'); qaCovered = @("$($now.AddHours(1).ToString('yyyy-MM-dd-HHmmss'))-y") }
  $t.tasks.q3 = @{ task = 'q3'; mrs = @('api!11'); done = $true; doneAt = $now.ToString('o'); qaCovered = @('2020-01-01-x') }; $t.tasks.q4 = @{ task = 'q4'; mrs = @('api!12'); done = $true; doneAt = $now.ToString('o'); qaCovered = @("$($now.AddDays(1).ToString('yyyy-MM-dd'))-z") } }   # date-only folders: midnight
$swf = Join-Path (Get-KitPath deploys) 'intest-sweep.json'; Remove-Item $swf -ErrorAction SilentlyContinue; $script:its = @(); $script:dep = @(); function Invoke-Bounded { param($s, $a) if ($a[1] -eq 'intest') { $script:its += ($a -join ' ') } elseif ($a[0] -eq 'deployed') { $script:dep += $a[2] } }
$null = Get-KitSuperviseFlagsDeploys -AutoFix; $null = Get-KitSuperviseFlagsDeploys -AutoFix
$bo = Join-Path (Get-KitPath board -Create) 'opsy-x.json'; @{ type = 'opsy'; agent = 'opsy-x'; status = 'working'; beat = $now.ToString('o') } | ConvertTo-Json | Set-Content $bo
Remove-Item $swf -ErrorAction SilentlyContinue; Set-KitTaskFields q1 @{ inTestDue = $now.ToString('o') }; $null = Get-KitSuperviseFlagsDeploys -AutoFix; Remove-Item $bo   # a live opsy moves them itself
"sweep:$(($script:its -join ';') -eq 'deploy intest -Apply' -and (Read-KitTracking).tasks.q1.inTestDue -and ($script:dep -join ';') -match '(^|;)api!7(;|$)' -and ($script:dep -join ';') -notmatch 'api!8' -and ($script:dep -join ';') -match 'api!11' -and ($script:dep -join ';') -notmatch 'api!12')"
$gs = ${function:Get-KitSetting}; Set-Item function:Get-KitSetting ({ if ($args[0] -eq 'deploy.trigger') { 'ask' } else { & $gs @args } }.GetNewClosure())   # trigger ask, the rest real
@{ at = $now.AddMinutes(-90).ToString('o'); ready = @('stage (1 MR(s))'); ask = @('stage: 1 MR(s) (api!1)') } | ConvertTo-Json | Set-Content $pc
$script:planOut = @(); $r = @(Get-KitSuperviseFlagsDeploys)
$a1 = @($r | Where-Object level -eq 'ACT').what -match '^DEPLOY ASK stage: .*window open .plan 9\d min old, refresh pending'
@{ at = $now.AddMinutes(-90).ToString('o'); ready = @(); ask = $null } | ConvertTo-Json | Set-Content $pc; $r = @(Get-KitSuperviseFlagsDeploys)   # no batch: no empty ask
"ask:$([bool]$a1 -and -not @($r | Where-Object { "$($_.what)" -match '^DEPLOY ASK' }).Count)"
'@
Expect-Each (Invoke-PsTest 'plan-cache' $pt @($O)) 'supervise deploy plan: a timed-out, pending or failed plan is never cached; the last good plan stays, marked stale (ready and ASK lines), and is retried next round; a real empty plan is cached, dated by the ask that started it; a deployed check without JSON asks again; due inTest moves = one background run, each line credited to the task it names, all promoted tasks moved (FIXED), a refused or unknown one = one STATUS WATCH; no due task: an hourly sweep; a live opsy: none (it moves them); a QA run from before doneAt covers nothing (#)' @('none', 'good', 'oa', 'stale', 'watch', 'empty', 'live', 'intest', 'sweep', 'ask')
# a deploy MR (into deploys[].branch) feeds its own target only; from / paths pick an MR's targets in the intest gate too; old requests expire
& $J @{ repos = @(@{ name = 'jc'; deploys = @(@{ target = 'a-st'; branch = 'st/a'; job = 'da' }, @{ target = 'b-st'; branch = 'st/b'; job = 'db' }) }) } $cfgF
& $J @{ tasks = @{ g = @{ task = 'g'; mrs = @('jc!1', 'jc!2', 'jc!5'); done = $true; doneAt = $now } }; automerge = @{} } $tf
$nd5 = { param($tb, $sb = 'f/x') @{ targetBranch = $tb; rows = @('a-st', 'b-st' | ForEach-Object { @{ target = $_; state = 'NOT-DEPLOYED'; detail = 'x'; mrState = 'merged'; mergedAt = '2026-01-02T03:04:05Z'; source = $sb } }) } }
$fx5 = Join-Path (Kd) 'deploy-fixture5.json'; & $J @{ mrs = @{ 'jc!1' = (& $nd5 'st/b' 'main'); 'jc!5' = (& $nd5 'st/b'); 'jc!2' = (& $nd5 'main'); 'jc!3' = (& $nd5 'main'); 'jc!4' = (& $nd5 'main') } } $fx5
$pdf = Join-Path (TkPath $k deploys -Create) 'pending.json'; & $J @{ requests = @(@{ at = (Get-Date).AddDays(-30).ToString('s'); run = 'old'; mrs = @('jc!3') }, @{ at = $now; run = 'new'; mrs = @('jc!4') }) } $pdf
$p = @(& $dep plan -Offline $fx5 -Json | ConvertFrom-Json); $by = { param($t) (@(@($p | Where-Object target -eq $t).mrs.mr) | Sort-Object) -join ',' }
$pt5 = & $dep plan -Offline $fx5 2>&1 | Out-String; $pn5 = @(& $dep plan -Offline $fx5 -Mrs 'jc!1' -Json | ConvertFrom-Json | Where-Object target -eq 'b-st').mrs.mr -join ','
Expect "deploy plan: a deploy MR (main -> a deploy branch) left out; a hotfix or -Mrs one stays ($(& $by b-st) | $pn5)" ((& $by a-st) -eq 'jc!2,jc!4' -and (& $by b-st) -eq 'jc!2,jc!4,jc!5' -and $pn5 -match 'jc!1' -and $pt5 -match 'deploy plan: 1 deploy MR\(s\) left out \(merged into a deploy branch, not work\): jc!1')
Expect "deploy plan: a batch MR shows the host's MR state + merge time (local)" ($pt5 -match 'jc!2 task g merged 2026-01-0[12]T\d\d:\d\d:05[+-]\d\d:\d\d, NOT-DEPLOYED: x' -and @(@($p | Where-Object target -eq 'a-st').mrs | Where-Object { $_.mrState -eq 'merged' }).Count -eq 2)
Expect 'deploy plan: a request older than -Days expires, a new one stays' ((@((Get-Content $pdf -Raw | ConvertFrom-Json).requests.run) -join ',') -eq 'new')
& $J @{ repos = @(@{ name = 'jc'; deploys = @(@{ target = 'a-st'; branch = 'st/a'; job = 'da'; paths = @('a/api/**', 'common/**') }, @{ target = 'b-st'; branch = 'st/b'; job = 'db'; paths = @('b/**', 'common/**') }) }); productTargets = @(@{ pathRegex = '^a/'; targetRegex = '^a-'; label = 'A env' }, @{ pathRegex = '^b/'; targetRegex = '^b-'; label = 'B env' }) } $cfgF
$fq2 = Join-Path (Kd) 'fake-deployed-gate.ps1'
Set-Content $fq2 @'
foreach ($m in @("$($args[[array]::IndexOf($args, '-Mrs') + 1])" -split ',')) { $live = @{ 'jc!1' = 'b-st'; 'jc!4' = 'b-st'; 'jc!5' = 'b-st' }[$m]
  if ($m -eq 'jc!6') { ConvertTo-Json -Compress @(@{ mr = $m; target = ''; state = 'NOT-MERGED'; detail = 'closed' }); continue }
  ConvertTo-Json -Compress @('a-st', 'b-st' | ForEach-Object { @{ mr = $m; target = $_; state = $(if ($_ -eq $live) { 'DEPLOYED' } else { 'NOT-DEPLOYED' }); detail = "not on $_ yet" } }) }
'@ -Encoding utf8
# a probe that checks 2 MRs per call (its -TimeoutSec), the rest "not checked": rounds go on until every MR is checked
$fq3 = Join-Path (Kd) 'fake-deployed-slow.ps1'; $calls = Join-Path (Kd) 'probe-calls.txt'
Set-Content $fq3 @"
`$ms = @("`$(`$args[[array]::IndexOf(`$args, '-Mrs') + 1])" -split ','); Add-Content '$calls' `$ms.Count; `$i = 0
foreach (`$m in `$ms) { ConvertTo-Json -Compress @(if (`$i++ -lt 2) { @{ mr = `$m; target = 'a-st'; state = 'DEPLOYED'; detail = 'live' }, @{ mr = `$m; target = 'b-st'; state = 'DEPLOYED'; detail = 'live' } } else { @{ mr = `$m; target = 'b-st'; state = 'UNKNOWN'; detail = 'not checked: -TimeoutSec 2 reached' } }) }
"@ -Encoding utf8
$ug = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
. $env:KIT_TEST_SHIM
$KitCmd.qa = $args[1]
function Get-TrackerTask($id) { [pscustomobject]@{ id = $id; name = "n$id"; status = 'promoted' } }; function Test-TrackerStatus { $true }
function Set-TrackerStatus { }; function Add-TrackerComment { $global:kc += 'appended' }; function Set-TrackerKitComment($i, $kd, $tx) { $global:kc += "$i|$kd"; $global:kt = $tx }; $global:kc = @()
$tbs = @{ 1 = 'st/b'; 2 = 'st/b'; 3 = 'st/b'; 4 = 'main'; 5 = 'main' }; $fs = @{ 1 = 'a/x.java'; 4 = @('b/api/x.java', 'a/docs/r.md'); 5 = 'common/lib/x.java' }
function Invoke-HostApi([string]$Path) { $i = [int]($Path -replace '^.*merge_requests/(\d+).*$', '$1'); if ($Path -match '/changes(\?|$)') { [pscustomobject]@{ changes = @(@($fs[$i]) | ForEach-Object { [pscustomobject]@{ new_path = $_ } }) } } else { [pscustomobject]@{ target_branch = $tbs[$i] } } }
Write-KitLog deploy-log record ([ordered]@{ target = 'b-st'; mrs = @('jc!2'); by = 'opsy' }); Write-KitLog deploy-log record ([ordered]@{ target = 'a-st'; mrs = @('jc!3'); by = 'opsy' })   # the wrong target proves nothing
$o = @(foreach ($n in 1..5) { Invoke-MarkInTest -Task "t$n" -Quiet:$false | Where-Object { $_ -match '^(MARK|WAIT)' } | ForEach-Object { "$n=$_" } })
function Has($n, $rx) { [bool]@($o | Where-Object { $_ -match "^$n=$rx" }).Count }
"live:$(Has 1 'MARK .*jc!1 on b-st\b')"
"record:$(Has 2 'MARK .*jc!2 on b-st\b')"
"wait:$(Has 3 'WAIT .*jc!3 not live on: b-st \(NOT-DEPLOYED: not on b-st yet\)')"
"paths:$(Has 4 'MARK .*jc!4 on b-st\b')"
"shared:$(Has 5 'WAIT .*jc!5 not live on: a-st \(NOT-DEPLOYED: not on a-st yet\)')"
$KitCmd.qa = $args[2]; $hg = @(Invoke-MarkInTest -Task t3,t5 -TimeoutSec 2 -Quiet:$false | Where-Object { $_ -match '^WAIT' }); $KitCmd.qa = $args[1]   # K31: a hung check is bounded, per MR and per run
"hang:$($hg.Count -eq 2 -and @($hg -match 'jc!\d deployed check timed out after \d+ s').Count -eq 2)"   # one probe for both: a hung host ends the rounds
$KitCmd.qa = $args[3]; $many = @(Invoke-MarkInTest -Task (@(1..10 | ForEach-Object { "u$_" }) -join ',') -Quiet:$false); $KitCmd.qa = $args[1]   # 2026-11-18: 10 tasks, the budget checked 6
"rounds:$(@($many -match '^MARK ').Count -eq 10 -and (@(Get-Content $args[4]) -join ',') -eq '10,8,6,4,2' -and [bool]($many -match '^PROBE 10 MR\(s\) checked in 5 round'))"
$ci = @(Invoke-MarkInTest -Task t6,t7 -Quiet:$false | Where-Object { $_ -match '^(MARK|WAIT)' })   # jc!6: closed, track ignore
"closed:$([bool]($ci -match '^MARK\s+t6 .*jc!1 on b-st') -and -not ($ci -match 'jc!6 on') -and [bool]($ci -match '^WAIT\s+t7\s+its only MRs are closed and ignored'))"
$fs = Format-KitInTestSummary 63 62 1 14 $false ([ordered]@{ 'moved to in test' = @('a'); 'already closed' = @('b', 'c'); 'not deployed yet' = @('d'); 'blocked' = @('e: no status') })
"summary:$($fs -eq 'mark-in-test: 63 task(s) checked (62 promoted by the kit in 14 d, subtasks included, 1 more assigned to you in trackerLists): 1 moved to in test, 2 already closed, 1 not deployed yet, 1 blocked (e: no status)')"
'@
& $J @{ tasks = @{ t1 = @{ task = 't1'; mrs = @('jc!1') }; t2 = @{ task = 't2'; mrs = @('jc!2') }; t3 = @{ task = 't3'; mrs = @('jc!3') }; t4 = @{ task = 't4'; mrs = @('jc!4') }; t5 = @{ task = 't5'; mrs = @('jc!5') }; t6 = @{ task = 't6'; mrs = @('jc!1', 'jc!6') }; t7 = @{ task = 't7'; mrs = @('jc!6') } }; automerge = @{} } $tf
$tu = Read-Json $tf; foreach ($n in 1..10) { $tu.tasks | Add-Member -Force NoteProperty "u$n" @{ task = "u$n"; mrs = @("jc!$(10 + $n)") } }; & $J $tu $tf
$ign = Px $O track ignore -Mrs 'jc!6' -Reason 'wrong task' | Out-String
Expect 'track ignore: an MR of a task names track remove (ignore only hides the untracked-MR watch)' ($ign -match 'NOTE jc!6 is an MR of task t6: .*bossy\.ps1 track remove -Task t6 -Mrs jc!6' -and $ign -match 'task t7')
$hang = Join-Path (Kd) 'hang.ps1'; Set-Content $hang 'Start-Sleep 60'; $res = Invoke-PsTest 'intest-gate' $ug @($O, $fq2, $hang, $fq3, $calls)
Expect-Each $res 'deploy intest: a deploy MR is live on its own target (green job or recorded deploy); from / paths set the targets an MR must be live on, productTargets aside; ONE probe for all tasks, rounds until every MR is checked; a closed ignored MR is not the task''s work; no in-test comment (dec-remove); the summary counts each outcome and says where the tasks came from (#)' @('live', 'record', 'wait', 'paths', 'shared', 'hang', 'rounds', 'closed', 'summary') 20
Remove-TestKit $k
Complete-Tests
