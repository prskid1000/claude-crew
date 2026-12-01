#Requires -Version 7
<#
bossy.tests.ps1: bossy.ps1 decide, launch, board, supervise, learn, budget (testy run time cap), setup (adapters: supervise-resources).
Usage: pwsh -NoProfile -File <kit>/tests/bossy.tests.ps1 (or tests/kit-tests.ps1 -Area bossy).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit orch; $O = Join-Path $k 'skills/bossy/bossy.ps1'; $tf = Join-Path $k '.state/tracking.json'
$lw = New-LinkedKit 'kit main' @{ localOnly = @('secret.txt') } 'skills/bossy/bossy.ps1', 'skills/bossy/adapters/supervise-resources.ps1', 'skills/bossy/adapters/outcomes.ps1', 'skills/crafty/adapters/supervise-report.ps1', 'skills/crafty/adapters/wt-pool.ps1'
$mk = "$(Kd)/kit main"; Add-Content "$mk/.git/info/exclude" "# >>> kit localOnly (managed by an older setup)`n/old.txt`n# <<< kit localOnly`n/mine.txt`n/skills/bossy/bossy.ps1"
$kx = (pwsh @np "$lw/skills/bossy/bossy.ps1" setup -Exclude 2>&1 | Out-String)
Expect 'setup -Exclude in a kit worktree: main clone excludes (old block replaced, own lines kept, tracked line dropped), no memory' ((Get-Content "$mk/.git/info/exclude" -Raw) -match '/secret\.txt' -and (Get-Content "$mk/.git/info/exclude" -Raw) -notmatch '(?m)/old\.txt|^/skills/bossy/bossy\.ps1' -and (Get-Content "$mk/.git/info/exclude" -Raw) -match '/mine\.txt' -and $kx -match 'dropped .*/skills/bossy/bossy\.ps1' -and $kx -notmatch 'memory' -and -not (Test-Path "$lw/memory"))
git -C $mk remote add origin https://github.com/o/r.git; git -C $mk update-ref refs/remotes/origin/main HEAD; git -C $mk symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main; git -C $mk update-ref refs/remotes/origin/trunk HEAD
$protect = @'
$null = . $args[0] 6>$null; $global:seen = @()
Register-KitAdapter 'git-host' 'github' @{ 'branch.protect' = { param($a) $global:seen += "$($a.repo)#$($a.branch)"; if ($args[1] -ne 'fail') { 'set' } } }
Set-KitOriginProtection; $global:seen -join ' '
'@
$po = Invoke-PsTest kit-protect ($protect -replace '\$args\[1\]', "'ok'") @("$mk/skills/bossy/bossy.ps1") | Out-String
$pf = Invoke-PsTest kit-protect-fail ($protect -replace '\$args\[1\]', "'fail'") @("$mk/skills/bossy/bossy.ps1") | Out-String
$ph = pwsh @np "$mk/skills/bossy/bossy.ps1" health 2>&1 | Out-String
Expect 'setup: protects origin main only (fake host), no verb -> by-hand line; health shows it' ($po -match 'protect: main set' -and $po -match 'o/r#main\s*$' -and
  $pf -match 'main failed: set it by hand on github\.com/o/r' -and $ph -match 'protection: main failed')
$pr = $protect -replace '\$args\[1\]', "'ok'"; $pk = Invoke-PsTest kpk ($pr -replace 'Set-KitO', '$$__cfg = [pscustomobject]@{ kitBranch = ''trunk'' }; Set-KitO') @("$mk/skills/bossy/bossy.ps1") | Out-String
git -C $mk symbolic-ref --delete refs/remotes/origin/HEAD; $pn = Invoke-PsTest kpn $pr @("$mk/skills/bossy/bossy.ps1") | Out-String
Expect 'setup: protects kitBranch, else origin/HEAD, else a failed line' ($pk -match 'o/r#trunk\s*$' -and $pn -match 'protect: failed: no origin/HEAD' -and $pn -notmatch '#main')
$saved = $env:CLAUDE_CODE_SESSION_ID; Remove-Item Env:CLAUDE_CODE_SESSION_ID -ErrorAction SilentlyContinue
$ow = @(1, 2 | ForEach-Object { pwsh -NoProfile -Command ". '$O'; Get-SuperviseOwner ''" }); $ob = @(pwsh -NoProfile -Command ". '$O'; function Get-KitHolder { @{} }; Get-SuperviseOwner ''; Get-SuperviseOwner ''")
$env:CLAUDE_CODE_SESSION_ID = 's1'; $os = pwsh -NoProfile -Command ". '$O'; Get-SuperviseOwner ''"; Remove-Item Env:CLAUDE_CODE_SESSION_ID; if ($saved) { $env:CLAUDE_CODE_SESSION_ID = $saved }
Expect 'supervise: without -Session the lock owner is the session, stable per round' ($ow[0] -and $ow[0] -eq $ow[1] -and $ow[0] -notmatch '^pid' -and $os -eq 's1' -and $ob[0] -match '^shell\d' -and $ob[0] -eq $ob[1])
$i1, $i2 = @('A1'), @('A2', '-Fyi') | ForEach-Object { (Px $O decide ask -Run w1 -Agent X9 -Item $_[0] -Context 'c' -Question "q$($_[0])" -Options 'A: a — x','B: b — y' -Recommend B @($_ | Select-Object -Skip 1) | Out-String) -replace '(?s).*DECISION (\S+) pending.*', '$1' }
$ak = Px $O decide list -Ask -Json | ConvertFrom-Json; $fy = Px $O decide list -Fyi | Out-String
Expect "decide: unique ids, -Ask payload, -Fyi list ($($ak.questions[0].options[0].label) | $(($fy -split "`n")[0]))" ($i1 -ne $i2 -and "$($ak.ids)" -eq $i1 -and $ak.questions[0].header -eq 'A1' -and $ak.questions[0].options[0].label -match '^B: b' -and $fy -match "qA2 \(``$i2``\)")
$null = Px $O board check -Session s1 2>&1; $bc = $LASTEXITCODE
$hp = Px (Join-Path $k 'skills/bossy/bossy.ps1') setup --help 2>&1 | Out-String; $hc = $LASTEXITCODE
Expect 'board check w/o -Worktree exit 2; setup --help exit 0 (decide: debate.tests)' ($bc -eq 2 -and $hc -eq 0 -and $hp -match 'coordinator \+ kit commands' -and $hp -notmatch 'setup:')
$ld = TkPath $k launches -Create
# launch -Self <script> <run> <json> [fnv] [args]
$self = { param($s, $run, $json, $fnv) $f = Join-Path (Kd) "args-$(Get-Random).json"; [IO.File]::WriteAllText($f, $json); pwsh @np $O launch -Self -Script $s -Run $run -ArgsFile $f -Fnv ($fnv ?? (& { . $O; Get-KitFnv $json })) @args | Out-String }
$full = '{"brief":"C:/b/wave-x.md","agents":[{"id":"X1","items":"A1"}],"mandate":["do it"]}'
$bad = & $self buildy.js wave-x $full 00000000; $badCode = $LASTEXITCODE
$ok = & $self buildy.js wave-x $full
Expect 'launch -Self: wrong hash MISMATCH (exit 1), right one RECORDED' ($badCode -eq 1 -and $bad -match 'MISMATCH' -and $ok -match 'RECORDED')
$null = pwsh @np $O launch -RunId wf_t1 -Script (Join-Path $k 'workflows/buildy.js') -ArgsJson '{"brief":"C:/b/wave-x.md"}' 2>&1
$rj = Read-Json (Join-Path $ld 'wf_t1.json'); $rj.holderPid = 999999; & $J $rj (Join-Path $ld 'wf_t1.json') 10   # its session is gone
$l = pwsh @np $O launch -List -Brief | Out-String
$rc = pwsh @np $O recover | Out-String
$rsRx = "resumeFromRunId: 'wf_t1', args: " + [regex]::Escape($full.Substring(0, $full.Length - 1)) + ',"config":\{"tiers":\{[^\r\n]*"balanced":"[^"]+"[^\r\n]*\}\} \}\)'
Expect 'launch -List / recover: stopped run resumes, its RESUME line has the recorded args byte for byte + config (today''s tiers: a resume replays the cached CONFIG step)' ($l -match 'wf_t1' -and $l -match 'self-buildy-wave-x' -and $rc -match 'written by the workflow: exact' -and (Test-Path (Join-Path $ld 'wf-t1.resume.md')) -and $rc -match $rsRx -and $rc -match 'RESUME \(refused: its session ended')
$bwt = Join-Path (Kd) 'bwt'
$j1 = pwsh @np $O board join -Agent BX -Run rb -Claims $bwt | Out-String; $s1 = if ($j1 -match 'SESSION (\S+)') { $Matches[1] }
$j2 = pwsh @np $O board join -Agent BX -Run rb -Claims $bwt -Resume | Out-String
$bt = pwsh @np $O board beat -Session $s1 | Out-String; $btc = $LASTEXITCODE
$bd = TkPath $k board
$jr = pwsh @np $O board join -Agent RV -Run rv | Out-String; $sr = if ($jr -match 'SESSION (\S+)') { $Matches[1] }; $rf0 = Join-Path $bd "$sr.json"
$rw = Get-Content $rf0 -Raw | ConvertFrom-Json; $rw.status = 'left'; $rw | Add-Member -Force NoteProperty finished 'x'; $rw | ConvertTo-Json -Depth 5 | Set-Content $rf0
$null = pwsh @np $O board beat -Session $sr; Expect 'board: a beat revives a reaped row' ((Get-Content $rf0 -Raw | ConvertFrom-Json).status -eq 'working')
Expect 'board: beat after TAKEOVER exit 1, no lock held' ($j2 -match 'TAKEOVER' -and $btc -eq 1 -and $bt -match 'TAKEN OVER' -and -not @(Get-ChildItem $bd -Filter '*.lock' | Where-Object { Test-FileLockHeld ($_.FullName -replace '\.lock$') }).Count)
$jc = pwsh @np $O board join -Agent 'pokey:DZ1' -Run rc | Out-String; $sc = if ($jc -match 'SESSION (\S+)') { $Matches[1] }
[IO.File]::WriteAllText((Join-Path $ld 'args-rel.json'), $full)
$rl = pwsh @np $O launch -Self -Script buildy.js -Run rel -ArgsFile 'nowhere/args-rel.json' -Fnv (& { . $O; Get-KitFnv $full }) | Out-String; $null = pwsh @np $O launch -Done -Run rel 2>&1
Expect "board join: a ':' in the agent name -> a file-safe session ($sc); launch -Self: a relative args path found in the launches folder" ($sc -match '^pokey-DZ1-\w{8}$' -and (Test-Path (Join-Path $bd "$sc.json")) -and $rl -match 'RECORDED')
$lv = pwsh @np $O board leave -Session no-such-s -Handoff x.md | Out-String; $lvc = $LASTEXITCODE
$null = pwsh -NoProfile -Command "& '$O' board join -Agent IA -Items A1,B2"; $fl = pwsh @np $O board leave -Agent IA -Force; $rf = (Get-ChildItem $bd -Filter 'IA-*')[0]
(Get-Content $rf -Raw) -replace '"beat": "2', '"beat": "1' | Set-Content $rf; $fz = pwsh @np $O board leave -Agent IA -Force; $ir = Get-Content $rf -Raw | ConvertFrom-Json
Expect 'board leave: unknown session exits 1; -Force spares a live row, leaves a quiet one; -Items A1,B2 kept' ("$lvc $lv|$fl|$fz|$($ir.status) $($ir.items)" -match '(?s)^1 [^|]*unknown[^|]*\|[^|]*: kept[^|]*\|.*left \(IA-.*\|left A1,B2$')
$null = & $self buildy.js wave-x '{"brief":"C:/b/wave-y.md","agents":[{"id":"Y1","items":"B1"}]}'
# the holder is the test runner's first non-shell ancestor (claude.exe under the PowerShell tool: alive = a live run, not listed)
foreach ($wx in Get-ChildItem $ld -Filter 'self-buildy-wave-x-*.json') { $wr = Read-Json $wx.FullName; $wr.holderPid = $null; & $J $wr $wx.FullName }
Expect 'launch -Self: 2 launches, one run name: 2 records' (@(Get-ChildItem $ld -Filter 'self-buildy-wave-x-*.json').Count -eq 2)
'{"kitDir":"C:/k","runDir":"C:/r"}' | Set-Content (Join-Path $ld 'args-testy-r.json'); '{"script":"","at":"bad"}' | Set-Content (Join-Path $ld 'broken.json')
$ll = pwsh @np $O launch -List 2>&1 | Out-String; $cl = pwsh @np $O cleanup -IfDue -Quiet 2>&1 | Out-String; $clc = $LASTEXITCODE
Expect 'launch records: args dumps / broken ones skipped; -List points to recover; SessionStart shows no error' ($ll -notmatch 'Exception|Cannot bind' -and $ll.TrimEnd() -match 'resume calls, resume briefs, finalize lines: bossy.ps1 recover$' -and $cl -notmatch 'Exception|Cannot bind' -and $clc -eq 0)
$tt = @'
$env:KIT_TRACKER_TYPE = 'none'
. $args[0]
$global:sets = @(); $global:cmts = @()
$global:q = 0; function Invoke-HostApi([string]$Path, [string]$Method = 'GET', [hashtable]$Fields = @{}, [switch]$NoMemo) { if ($Path -match 'search=') { $global:q++ }; [pscustomobject]@{ state = 'merged' } }
function Invoke-HostVerb([string]$Verb, [hashtable]$A = @{}, [switch]$NoMemo) { if ($Verb -eq 'mr.list' -and $A.search) { $global:q++ }; [pscustomobject]@{ state = 'merged' } }   # no git-host adapter in the core
function Get-TrackerTask($id) { [pscustomobject]@{ status = 'promoted'; subtasks = @() } }
function Set-TrackerStatus($id, $s) { $global:sets += "$id=$s" }
function Add-TrackerComment($id, $text) { $global:cmts += [pscustomobject]@{ id = $id; text = $text } }
function Get-TrackerComments($id) { @($global:cmts | Where-Object { $_.id -eq $id }) }
function Set-TrackerKitComment($id, $kind, $text) { $global:cmts = @(@($global:cmts | Where-Object { -not ($_.id -eq $id -and $_.kind -eq $kind) }) + [pscustomobject]@{ id = $id; kind = $kind; text = "$(if ($text -is [scriptblock]) { & $text } else { $text })" }) }   # edited in place (crafty tests cover it)
function Start-Process { }   # no background cleanup from a test
$null = Invoke-Track add -Task t5 -Mrs 'g/web!9' -OnMerged 'review,promoted'; $d5 = (Read-KitTracking).tasks['t5'].done
$null = Invoke-Track run -Detail
Update-KitTracking { param($t) $t.tasks['t5'].done = $false }
$null = Invoke-Track run -Detail
"skip:$(-not @($global:sets | Where-Object { $_ -like 't5=*' }).Count)"
"once:$($d5 -and -not @($global:cmts | Where-Object { $_.id -eq 't5' }).Count)"   # no MRs or merged comment
$h = Invoke-Track add -Task t6 -Mrs 'g/web!8' -HoldPromotion 'deferred A2' | Out-String
$r1 = Invoke-Track run -Detail | Out-String
$c1 = [int][bool](Read-KitTracking).tasks['t6'].done
$null = Invoke-Track add -Task t6 -HoldPromotion ''; $c2 = [int][bool](Read-KitTracking).tasks['t6'].done   # the release itself promotes
$null = Invoke-Track run -Detail
"hold:$($h -match 'promotion HELD' -and $r1 -match 'HOLD t6: promotion held' -and $c1 -eq 0 -and $c2 -eq 1)"
$KitConf.TrackerRepos = @('g/web'); $KitConf.TrackerTag = 'CU-'; $global:q = 0; $null = Invoke-Track add -Task t7 -Discover -Mrs 'g/web!7'
$null = Invoke-Track run; $q1 = $global:q; $null = Invoke-Track run
"throttle:$($q1 -ge 1 -and $global:q -eq $q1 -and (Read-KitTracking).tasks['t7'].checkedAt)"
function Get-TrackerTask($id) { if ($id -eq 't8') { Update-KitTracking { param($t) $t.tasks['t8'].holdPromotion = 'late' } }; [pscustomobject]@{ status = 'promoted'; subtasks = @() } }   # a hold added mid-run
$null = Invoke-Track add -Task t8 -Mrs 'g/web!6'; $null = Invoke-Track run
"keep:$((Read-KitTracking).tasks['t8'].holdPromotion -eq 'late')"
function Get-TrackerTask($id) { $global:n13 += $id -eq 't13'; [pscustomobject]@{ status = $(if ($id -eq 't12') { 'closed' } else { 'promoted' }); subtasks = @() } }
$r12 = @(Invoke-Track add -Task t12 -Mrs 'g/web!2' -HoldPromotion Z1) + @(Invoke-Track run -Detail) | Out-String
$null = Invoke-Track add -Task t13 -Mrs 'g/web!7' -HoldPromotion Z; $global:n13 = 0; $r13 = 1, 2 | % { Invoke-Track run -Detail } | Out-String
"stalehold:$($r12 -match "DONE t12: status 'closed'.+ \(Z1\)" -and $r12 -notmatch 'HOLD t12' -and (Read-KitTracking).tasks['t12'].done -and ([regex]::Matches($r13, 'HOLD t13')).Count -eq 2 -and !$global:n13)"
# deferred to another tracked task that is done: released with a line; to itself, to an open task or free text: kept
Update-KitTracking { param($t) $t.tasks['t15'] = @{ task = 't15'; mrs = @('g/web!15'); done = $true }; $t.tasks['t18'] = @{ task = 't18'; mrs = @('g/web!18'); done = $false; holdPromotion = 'x' }; $t.tasks['t19'] = @{ task = 't19'; mrs = @('g/web!19'); done = $true; holdPromotion = 'deferred items: t15 z' } }
$adh = foreach ($dh in @(@('t14', 'deferred items: t15 B-2, t15 B-3'), @('t16', 'deferred items: t16 self'), @('t17', 'deferred items: t15 a, t18 b'))) { Invoke-Track add -Task $dh[0] -Mrs "g/web!$($dh[0].Substring(1))" -HoldPromotion $dh[1] -Detail }
$rdh = @(@($adh) + @(Invoke-Track run -Detail)) | Out-String; $tdh = (Read-KitTracking).tasks
"deferhold:$($rdh -match "RELEASED t14: hold 'deferred items: t15 B-2, t15 B-3' dropped: t15 done" -and $rdh -notmatch 'HOLD t14' -and -not $tdh.t14.holdPromotion -and $rdh -match 'HOLD t16' -and $rdh -match 'HOLD t17' -and $tdh.t17.holdPromotion -and $rdh -match 'RELEASED t19' -and -not $tdh.t19.holdPromotion)"
$__cfg = if ($__cfg) { $__cfg } else { [pscustomobject]@{} }; $__cfg | Add-Member -Force process ([pscustomobject]@{ gates = [pscustomobject]@{ promote = 'builtin:testingDocs' } })   # the legacy row
$KitConf.TrackerType = 'fake'; $global:tdesc = 'Testing doc (human): https://d/h'; function Get-TrackerTask($id) { [pscustomobject]@{ name = 'n'; status = 'review'; subtasks = @(); description = $global:tdesc } }
$null = Invoke-Track add -Task t9 -Mrs 'g/web!5'; $global:sets = @(); $nd = Invoke-Track run | Out-String; $s0 = @($global:sets)
$global:tdesc += "`nTesting doc (AI): https://d/g"; $null = Invoke-Track run; $unk = & { function Get-TrackerTask { throw 'down' }; Test-KitTaskDocLink t9 }
$global:tdesc = "**Testing doc (human):**`n`n**Testing doc (AI):** [open](https://d/g)"; $bl0 = Test-KitTaskDocLink t9; $global:tdesc = $global:tdesc -replace '(human\):\*\*)', '$1 [open](https://d/h)'; $bl1 = Test-KitTaskDocLink t9
"nodoc:$($nd -match 'ATTENTION t9: MRs merged, no testing-doc link.*finish t9 .*; MRs \S*web!5' -and -not $s0.Count -and $global:sets -contains 't9=promoted' -and $null -eq $unk -and -not $bl0 -and $bl1)"
$stl = 'ATTENTION t9: MRs merged, no testing-doc link (human + AI) or the task is unread: not promoted'; $st1 = Test-KitTrackLineStale $stl
$st2 = & { function Get-TrackerTask($id) { [pscustomobject]@{ name = 'n'; status = 'promoted'; subtasks = @() } }; Test-KitTrackLineStale $stl }
"staledoc:$(-not $st1 -and $st2 -and -not (Test-KitTrackLineStale 'ATTENTION t9: could not set status'))"
$KitConf.GitlabGroup = 'grp'; $null = Invoke-Track add -Task t10 -Mrs 'grp/web!4,https://h/grp/web/-/merge_requests/4,web!4'
Update-KitTaskIndex t11 { param($x) $x.track = @{ task = 't11'; mrs = @('web!3', 'grp/web!3'); done = $true } }; $null = Invoke-Track add -Task t11
$rt = Read-KitTracking; "mrref:$((@($rt.tasks['t10'].mrs) -join ',') -eq 'web!4' -and (@($rt.tasks['t11'].mrs) -join ',') -eq 'web!3')"
# revy pass 2: a held repo's automerge ref is pruned once the MR is merged (the mock: every MR merged), never kept forever
Update-KitTracking { param($t) $t.automerge['g/held!3'] = @{ at = 'x' } }; $__cfg | Add-Member -Force holdMerge $true; $null = Invoke-Track run; $__cfg.holdMerge = $false
"heldprune:$(-not (Read-KitTracking).automerge.ContainsKey('g/held!3'))"
'@
$res = Invoke-PsTest 'track-test' $tt @($O)
Expect-Each $res 'track: # (throttle: the MR search once per 30 min, tasks rotate by checkedAt; keep: a hold added mid-run survives; stalehold: closed = done, 1 read/30 min; deferhold: deferred to a done task = released; nodoc: promoted only with both doc links, the human one alone held; staledoc: a cached no-doc ATTENTION is dropped once the task is promoted; mrref: group/repo!n, URL and repo!n stored once, old duplicates dedupe on read)' @('skip', 'once', 'hold', 'throttle', 'keep', 'stalehold', 'deferhold', 'nodoc', 'staledoc', 'mrref', 'heldprune') 10
$dp = Start-Process pwsh -ArgumentList '-NoProfile', '-Command', 'exit' -PassThru @TkHide; $dp.WaitForExit()
$gb = Join-Path (TkPath $k board -Create) 'gone-s.json'; Set-JsonFile $gb @{ session = 'gone-s'; agent = 'X9'; run = 'r1'; status = 'working'; beat = (Get-Date).ToString('o'); joined = (Get-Date).ToString('o'); holderPid = $dp.Id }
$ad = New-Item -ItemType Directory -Force (Join-Path $k 'skills/bossy/adapters')
'function Get-KitSuperviseFlagsFake([switch]$AutoFix) { "fake line $AutoFix $($null -ne $now -and $null -ne $mem -and $null -ne $keepFree)"; [pscustomobject]@{ ramNeed = 9999 }; [pscustomobject]@{ level = "WATCH"; what = "fake flag"; action = "x" }; [pscustomobject]@{ name = "fake row"; by = "me"; gb = 1 }; [pscustomobject]@{ info = "fake info" } }' | Set-Content (Join-Path $ad 'fake.ps1')
'Start-Sleep 60' | Set-Content ($zs = Join-Path (Kd) 'z.ps1'); "function Get-KitSuperviseFlagsSlow { `$null = Invoke-KitBackground slow '$zs' @() }" | Set-Content (Join-Path $ad 'slow.ps1')
$w0 = Get-Date; $sv = pwsh @np $O supervise -AutoFix -Brief -Takeover -Session me 2>&1 | Out-String; $ws = ((Get-Date) - $w0).TotalSeconds
$sr = Get-Content (TkPath $k supervise-report) -Raw; $slowPid = (Read-Json (Join-Path (TkPath $k background) 'slow.json')).pid; $slowLive = [bool](Get-Process -Id $slowPid -ErrorAction SilentlyContinue); Stop-Process -Id $slowPid -ErrorAction SilentlyContinue
# proof by state, not wall time (a loaded machine stretched a 25 s budget: flaky): the child still runs when the caller returns, and
# no count reaches its 60 s
Expect "supervise: a 60 s background child never holds the caller: still running at return, sweep and sections under 60 s (wall $([int]$ws) s)" ($slowLive -and $ws -lt 58 -and $sr -match 'sweep: (\d+) s' -and [int]$Matches[1] -lt 58 -and -not @((Read-Json (TkPath $k supervise-state)).sweep.cost.PSObject.Properties.Value -ge 58).Count)
Expect 'supervise -AutoFix -Takeover: a gone session''s board entry is marked left (no "not recognized")' ((Read-Json $gb).status -eq 'left' -and $sv -notmatch 'not recognized'); Remove-Item $gb
Expect 'supervise: an adapter hook adds sweep line, flag, row, owner line, RAM need; kit-report shape' ($sr -match 'fake line True True' -and $sr -match 'RAM: .* largest waiting build 9999 GB.*Free the biggest: ' -and $sr -match '\| fake row \| me \| 1 \|' -and $sr -match '\| fake flag \| x \|' -and $sr -match '\| fake row \| me \| 1 \|' -and $sr -match '\| fake info' -and
  $sr -match '^# Supervise report .*\n\*\*Result:\*\* \d+ ACT · \d+ WATCH' -and $sr -match "\| ACT \| DECISION $i1 \(blocking.*AskUserQuestion.*-Ask -Json" -and $sr -match "DECISION 1 FYI: $i2 \|" -and (Test-Prose kit-report (TkPath $k supervise-report))); Remove-Item "$ad/fake.ps1", "$ad/slow.ps1"   # the core adapter stays
$hlp = pwsh @np $O --help | Out-String; $hc2 = $LASTEXITCODE; $null = pwsh @np $O nope; $nc = $LASTEXITCODE
Expect 'bossy.ps1 --help: header only, exit 0; bad verb exit 2' ($hc2 -eq 0 -and $hlp -match '^\s*bossy\.ps1: the coordinator' -and $hlp -notmatch '__verb|#>' -and $nc -eq 2)
$sm = Join-Path (Kd) 'subm'; New-Item -ItemType Directory -Force $sm | Out-Null
git init -q "$sm/sub"; git -C "$sm/sub" commit -q --allow-empty -m s; git init -q "$sm/super"; git -C "$sm/super" commit -q --allow-empty -m s
git -C "$sm/super" -c protocol.file.allow=always submodule add -q "$sm/sub" m 2>$null; git -C "$sm/super/m" remote set-url origin 'https://git.example.com/g/subrepo.git'
git -C "$sm/super" remote add origin 'https://git.example.com/g/superrepo.git'
$gd = "$(git -C "$sm/super/m" rev-parse --path-format=absolute --git-common-dir)".Trim()
$mt = & { . (Lib); $global:seen = @(); function Invoke-HostVerb([string]$Verb, [hashtable]$A) { $global:seen += $A.repo; @() }; $null = Get-MergedMrs $gd 'f/x'; $global:seen -join ' ' }
Expect 'Get-MergedMrs on a submodule''s git dir asks its project, not the superproject' ($mt -match 'g/subrepo' -and $mt -notmatch 'superrepo')
$sd = TkPath $k sessions -Create; foreach ($n in 'tabs-t__u.json', 'old-login.json') { $p = Join-Path $sd $n; '{}' | Set-Content $p; (Get-Item $p).LastWriteTime = (Get-Date).AddHours(-9) }
$rt = TkPath $k runtime; $ap = TkPath $k apks -Create; $bgd = TkPath $k background -Create
foreach ($p in @("$rt/h1-run.log", "$rt/work/x2/a.txt", "$rt/work/x2") + @(1..5 | ForEach-Object { "$ap/app-$_.apk" }) + @("$bgd/old-job.out", "$bgd/old-job.json")) { if (-not (Test-Path $p)) { New-Item -Force $p | Out-Null }; (Get-Item $p).LastWriteTime = (Get-Date).AddDays(-15) }
$lg5 = 1..5001; Set-Content "$(TkPath $k logs -Create)/k5.log" $lg5; Set-Content "$(TkPath $k localenv-logs -Create)/t-api.log" $lg5
$cd = pwsh @np $O cleanup -DryRun -WorktreeRoot (Join-Path (Kd) 'no-wt') 2>&1 | Out-String
Expect 'cleanup: a kit log over 5000 lines rotates, a local env service log never' ($cd -match '\b1 x\s+rotated.*k5\.log')
Expect 'cleanup: an 8 h session sweep keeps tab registries (live browsers own them)' ($cd -match 'old-login\.json' -and $cd -notmatch 'tabs-t__u')
Expect 'cleanup keep rules: newest N APKs, old job files and off-layout entries go' ($cd -match '2 x\s+apks > 72 h' -and $cd -match '2 x\s+background > 72 h' -and $cd -match 'layout \(runtime root\)' -and $cd -match 'layout \(work/\)')
$env:KIT_RUN = 'r-9'; $env:KIT_AGENT = 'K1'; $null = pwsh @np $O decide list; $null = pwsh @np $O learn -Skill kitty -Kind idea -Text 'Bearer abc123defghij token=abc1 a@b.co'
$null = python -X utf8 "$k/skills/bossy/kitbag.py" budget; $env:KIT_RUN = $env:KIT_AGENT = $null; $au = (pwsh @np $O audit -Run r-9 -Since 7 2>&1) -join "`n"
Expect 'kitlog: call lines (ps1 + py) masked; audit -Since 7 (days) merges the streams' ($au -match '(?s)^audit run r-9: [3-9] events.*bossy\.ps1 decide list -> rc 0.*learn kitty/idea -> Bearer \[redacted\] token=\[redacted\] \[email\].*kitbag\.py budget')
& $J @{ gitHostType = 'gitlab' } (Join-Path $k 'skills/crafty/kit.local.json')   # no load-time git lookup
$j1 = pwsh @np $O board join -Type devy -Agent X7 -Run w7 -Items 'A1' -Claims 'C:/wt/x7' | Out-String
$j2 = pwsh @np $O board join -Type revy -Agent R7 -Run w7 | Out-String
$null = pwsh @np $O board msg -Agent R7 -To X7 -Text 'I need a.ts'
$ib = pwsh @np $O board inbox -Agent X7 | Out-String
Expect 'board: join -Type shown; msg in inbox' ($j2 -match 'devy-x7 \(X7\)' -and $ib -match 'from R7: I need a\.ts')
$bh = pwsh @np $O board help 2>&1 | Out-String; $bhc = $LASTEXITCODE
Expect "board help: the board usage lines, exit 0 (retro 1709: failed validation) ($bhc)" ($bhc -eq 0 -and $bh -match 'board join\|beat' -and $bh -match 'check -Decision')
$dx = Invoke-TestScript $O board dispute -Agent X7 -With R7
$ad = Join-Path $k 'skills/bossy/adapters'; New-Item -ItemType Directory -Force $ad | Out-Null
'function Invoke-TrackRebuild { "fake rebuild $Force" }' | Set-Content (Join-Path $ad 'fake.ps1'); 'this is { not powershell' | Set-Content (Join-Path $ad 'broken.ps1')
$ld = Invoke-TestScript $O track -Rebuild -Force; Remove-Item "$ad/fake.ps1", "$ad/broken.ps1"
Expect 'board dispute: usage error naming /buildy, exit 2; an adapter file loads (sees its caller''s params); a broken one only warns' ($dx.code -eq 2 -and $dx.out -match 'no such verb; disputes run inside /buildy' -and $ld.code -eq 0 -and $ld.out -match 'fake rebuild True' -and $ld.out -match 'adapter broken\.ps1')
$bj = { param([string[]]$a) Px $O budget @a -Json | ConvertFrom-Json }
$b1 = & $bj '-Tool', 'claude', '-Model', 'claude-opus-5-5'; $b2 = & $bj '-Tool', 'claude', '-Model', 'claude-sonnet-4-6'; $b5 = & $bj '-Tool', 'unknown'
$bp = & $bj '-Tool', 'claude', '-Plan', 'devy/claude-opus-5-5:1,revy/claude-sonnet-4-6:1'
Expect "budget: per-tool defaults and the plan cap (sum)" ("$($b1.budget)/$($b1.handoff) $($b2.budget)/$($b2.handoff) $($b5.budget)/$($b5.handoff) $($bp.cap)" -eq '967000/773600 167000/133600 160000/128000 1134000')
$env:KIT_TRANSCRIPTS = Join-Path (Kd) 'tx'; New-Item -ItemType Directory -Force $env:KIT_TRANSCRIPTS | Out-Null
$hj = pwsh @np $O board join -Agent H1 -Run hr -Model claude-opus-5-5 | Out-String; $ht = if ($hj -match 'SESSION (\S+)') { $Matches[1] }
@("{""type"":""user"",""text"":""SESSION $ht   (pass -Session $ht to beat / check / leave)""}", '{"message":{"model":"claude-opus-5-5","usage":{"input_tokens":1,"cache_creation_input_tokens":0,"cache_read_input_tokens":799999,"output_tokens":0}}}') | Set-Content (Join-Path $env:KIT_TRANSCRIPTS 'agent-h1.jsonl')
$hb = Px $O board beat -Session $ht | Out-String; $hf = if ($hb -match 'leave -Session \S+ -Handoff (\S+),') { $Matches[1] }
$null = Px $O board leave -Session $ht -Handoff $hf; $hr = Px $O recover | Out-String
$h2 = Px $O board join -Agent H1 -Run hr | Out-String; Remove-Item Env:KIT_TRANSCRIPTS
Expect 'budget: join shows it, a beat at 80% = HANDOFF, recover lists the brief, a fresh join continues' ($hj -match 'budget: claude claude-opus-5-5 967000 tokens, handoff at 773600' -and $hj -match 'never earlier; .*design window \d+ \(no stop\)' -and $hb -match 'HANDOFF: spend 800000 >= 773600' -and $hf -and $hr -match "== HANDOFF H1 \(hr\).*$([regex]::Escape($hf))" -and $h2 -match "CONTINUE: .*$([regex]::Escape($hf))" -and $h2 -notmatch 'DUPLICATE')
$an = & { . $O; $c = @{ outbox = 4; toolErrors = 2; errorRun = 'wf1' }
  "$((Get-KitAnomalies $c @{ outbox = 1; toolErrors = 1 }).flags.what -join "`n")`n$((Get-KitAnomalies @{ outbox = 0 } @{}).flags.Count)" }
$want = 'outbox grew to 4', '1 new agent', '\n0$'
Expect "supervise anomalies: every flag from its fixture, none on a quiet round" (-not @($want | Where-Object { $an -notmatch $_ }).Count)
$hr = & { . $O; $n = Get-Date
  $q = @{}; $a = Get-KitSilentRun 'wf1' 60 $q $n; $b = Get-KitSilentRun 'wf1' 61 $q $n; $c = Get-KitSilentRun 'wf2' 3 $q $n; $null = Get-KitSilentRun 'wf1' 2 $q $n; $d = Get-KitSilentRun 'wf1' 50 $q $n
  "$($a.skip -and $a.flag.what -match 'silent 2 days')|$($b.skip -and -not $b.flag)|$(-not $c.skip)|$([bool]$d.flag)" }
Expect 'supervise: a run silent 2+ days is flagged once, then skipped' ($hr -eq 'True|True|True|True')
# crash, pause, resume (MR states: a fake git host)
$DV = Join-Path $k 'skills/crafty/crafty.ps1'; $cw = Join-Path (Kd) 'cwt'; New-Item -ItemType Directory -Force $cw | Out-Null; 'a' | Set-Content "$cw/a.txt"; Save-GitRepo $cw base
$cs = if ((Px $O board join -Agent C1 -Run cr -Claims $cw | Out-String) -match 'SESSION (\S+)') { $Matches[1] }
$mr = 'https://h.example/g/api/-/merge_requests/'
foreach ($c in @('C1', 'worktree', $cw), @('C1', 'commit', (git -C $cw rev-parse --short HEAD)), @('C2', 'commit', 'x'), @('C2', 'mr', "${mr}5"), @('C3', 'mr', "${mr}6")) { $null = Px $DV checkpoint -Agent $c[0] -Run $(if ($c[0] -eq 'C3') { 'cm' } else { 'cr' }) -Step $c[1] -Evidence $c[2] -Dir $cw }
'b' | Set-Content "$cw/b.txt"   # the interrupted step's diff
$bf = Join-Path (TkPath $k board) "$cs.json"
$kp = Start-Process $pwshExe -PassThru @TkHide -ArgumentList '-NoProfile', '-Command', ". '$(Lib)'; Invoke-KitLocked '$bf' { Start-Sleep 60 }"
for ($kw = 0; $kw -lt 300 -and -not (Test-FileLockHeld $bf); $kw++) { Start-Sleep -Milliseconds 100 }; $kp.Kill(); $kp.WaitForExit()   # killed mid-write
$e = Read-Json $bf; $e.holderPid = $kp.Id; & $J $e $bf
$null = Px $O launch -Done -RunId wf_t1
foreach ($r in 'cr', 'cm') { $null = & $self buildy.js $r "{""brief"":""C:/b/$r.md"",""agents"":[{""id"":""$(if ($r -eq 'cr') { 'C1"},{"id":"C2","items":"g/api!5' } else { 'C3","items":"tsk123 g/api!6' })""}]}"; $sx = Get-ChildItem (TkPath $k launches) -Filter "self-buildy-$r-*.json" | Select-Object -First 1; $x = Read-Json $sx.FullName; $x.holderPid = $kp.Id; & $J $x $sx.FullName 10 }
$ad = New-Item -ItemType Directory -Force (Join-Path $k 'skills/bossy/adapters')
'Register-KitAdapter ''git-host'' ''gitlab'' @{ ''mr.get'' = { param($a) [pscustomobject]@{ iid = $a.n; state = $(if ($a.n -eq ''6'') { ''merged'' } else { ''opened'' }); sha = ''s'' } } }; Register-KitAdapter ''tracker'' ''none'' @{ view = { param($a) [pscustomobject]@{ id = $a.id; name = ''n''; status = ''promoted'' } }; comments = { @() } }' | Set-Content "$ad/fakehost.ps1"
$sw = [Diagnostics.Stopwatch]::StartNew(); $hh = Px $O health | Out-String; $hs = $sw.Elapsed.TotalSeconds
$env:KIT_OFFLINE = '1'; $off = Invoke-TestScript $O resume -All; $env:KIT_OFFLINE = '0'
$wr = Join-Path (Kd) 'wr'; $c1w = "$wr/c1-wip"; New-Item -ItemType Directory -Force $c1w | Out-Null; 'a' | Set-Content "$c1w/a.txt"; Save-GitRepo $c1w base; 'u' | Set-Content "$c1w/u.txt"; $env:CLAUDE_WT_ROOT = $wr
$rs = Px $O resume -All | Out-String; $ag = TkPath $k agents; Remove-Item Env:CLAUDE_WT_ROOT
$b1 = Get-Content "$ag/c1/resume-cr-brief.md" -Raw; $b2 = Get-Content "$ag/c2/resume-cr-brief.md" -Raw; $rj = Px $O board join -Agent C1 -Run cr -Resume | Out-String
$bad = @(Get-ChildItem (TkPath $k work) -Recurse -Filter '*.json' | Where-Object { try { $null = Get-Content $_.FullName -Raw | ConvertFrom-Json; $false } catch { $true } })
Expect 'crash: agent killed holding the board lock -> health marks it crashed, the OS freed the lock, state parses' ($hh -match 'paused/crashed runs: \d' -and $hh -match 'resume -All' -and (Read-Json $bf).crashed -and $hs -lt (Get-TestBound 60 -Below 130) -and -not (Test-FileLockHeld $bf) -and -not $bad.Count)
Expect 'resume offline: says so, exit 1, nothing relaunched' ($off.code -eq 1 -and $off.out -match 'OFFLINE' -and $off.out -cnotmatch 'RESUME|RELAUNCH')
Expect 'resume after a crash: brief at the next step, done verified, diff kept; join: CHECKPOINT' ($b1 -match 'Start AT step: goals' -and $b1 -match 'commit \S+ present' -and $b1 -match '\| b\.txt \|' -and (Test-Prose kit-report "$ag/c1/resume-cr-brief.md") -and $rj -match "CHECKPOINT: start at step 'goals'" -and $rs -match 'RELAUNCH .*buildy\.js')
$rl = @($rs -split "`n" | Where-Object { $_ -match 'RELAUNCH .*finished steps skipped' } | ForEach-Object { ($_ -replace '^.*args: (\{.*\}) \}\)\s*$', '$1') | ConvertFrom-Json -AsHashtable })
Expect 'resume after MR opened: starts at review, MR verified; an all-merged run still relaunches' ($b2 -match 'Start AT step: review' -and $b2 -match 'merge_requests/5 \| MR opened' -and $rs -match '(?s)run cm.*all 1 MR\(s\) merged: the relaunch')
Expect 'recover: host + tracker state -> RELAUNCH skip list (open: build; merged + promoted: all), brief item table' ($rl.Count -eq 2 -and $rs -match 'UNCOMMITTED: C1 \S+c1-wip \(1 file\(s\)\): the' -and $rl[0].mode -eq 'resume' -and
  "$($rl.resume.C2.skip)" -eq 'build' -and "$($rl.resume.C1.state)" -eq 'start' -and "$($rl.resume.C3.skip)" -eq 'build review ci merge testing-doc tracker' -and
  (Get-Content (Join-Path (TkPath $k launches) 'cm.resume.md') -Raw) -match '\| tsk123 g/api!6 \| done \| build, .*, tracker \|  \| g/api!6 merged \| promoted')
$ps = if ((Px $O board join -Agent P1 -Run pr | Out-String) -match 'SESSION (\S+)') { $Matches[1] }; $null = Px $O board join -Agent P2 -Run pr; $null = & $self buildy.js pr '{"brief":"C:/b/pr.md"}'
$pd = TkPath $k pauses -Create; $pzWait = [math]::Round((Get-TestBound 30) / 60, 2)   # P1's beat + leave (2 pwsh starts) must land inside it: 12 s missed under a full run
$pj = Start-ThreadJob { & $using:pwshExe -NoProfile -File $using:O pause -Run pr -Reason 'power off' -Wait $using:pzWait 2>&1 | Out-String }   # P1 confirms, P2 never does
while (-not (Get-ChildItem $pd -Filter 'pause-*.json')) { Start-Sleep -Milliseconds 100 }
$pb = Px $O board beat -Session $ps | Out-String; $pl = Px $O board leave -Session $ps -Status paused -Wait 0 | Out-String; $pz = $pj | Wait-Job | Receive-Job
$pr = Read-Json (Get-ChildItem (TkPath $k pauses) -Filter 'pause-*.json' | Select-Object -Last 1).FullName; $pll = Px $O launch -List -Brief | Out-String
$pu = Px $O resume -Run pr | Out-String; $pl2 = Px $O board leave -Session $ps -Status paused -Wait 0 | Out-String; $pl3 = Px $O launch -List -Brief | Out-String; Remove-Item (Join-Path $ad 'fakehost.ps1') -Force   # the fake only: adapters/ holds kit files
Expect 'pause: record, PAUSE on beat, leave waits, launch paused; resume of a waiting run releases it' ($pz -match 'PAUSED 1 of 2 .*not confirmed: P2' -and $pz -match 'NOT safe yet: P2' -and $pr.state -eq 'paused' -and @($pr.agents | Where-Object confirmed).agent -eq 'P1' -and $pr.runs[0].self -and $pb -match 'KIT PAUSE from the coordinator \(bossy\.ps1 pause: power off\)' -and $pl -match '^KIT STOP from the coordinator' -and $pll -match 'paused buildy\.js' -and $pu -match 'still running: P1' -and $pu -cnotmatch 'RELAUNCH' -and $pl2 -match '^KIT RESUME from the coordinator' -and $pl3 -notmatch 'paused buildy')
# live: a fresh transcript, a running gated command
foreach ($n in 1, 40, 120) { $lf = Join-Path (Kd) "L$n.jsonl"; Set-Content $lf '{}'; (Get-Item $lf).LastWriteTime = (Get-Date).AddMinutes(-$n); & $J @{ session = "s-L$n"; agent = "L$n"; run = 'lr'; status = 'working'; beat = (Get-Date).AddMinutes(-[math]::Max(90, $n)).ToString('o'); joined = (Get-Date).AddHours(-3).ToString('o'); transcript = $lf } (Join-Path (TkPath $k board -Create) "s-L$n.json") }
$lv = Invoke-PsTest 'liveact' '. $args[0]; $g = New-Item -ItemType Directory -Force (Get-KitGateLedger); Set-Content "$g/1.json" "{`"pid`": $PID, `"owner`": `"G`"}";Test-KitLive @{ agent = "L1"; session = "s-L1" }; Test-KitLive @{ agent = "L40"; session = "s-L40" }; (Get-KitLastActivity $args[1] @{ beat = "2000-01-01" }) -gt (Get-Date).AddMinutes(-5); Test-KitLive (New-KitLease L1); Test-KitLive (New-KitLease L120); Test-KitLive @{ agent = "G" }' @($O, (Join-Path (Kd) 'L1.jsonl'))
Expect "Test-KitLive ($($lv -join ','))" (($lv -join ',') -eq 'True,False,True,True,False,True')
# testy maxMinutes (a "90 min" run took 4.5 h): past it no retest / verify / new item; NOT_TESTED says why; close still runs
$jsTc = @'
let b = 0; const { calls, agent } = _mock((p, o) => o.label === 'budget' ? _ok(JSON.stringify({ spent: 0, minutes: b++ ? 40 : 10 })) : /^test:/.test(o.label) ? _res('T1', [_ck('C1', 'FAIL'), _ck('C2', 'NOT_TESTED')]) : /^close/.test(o.label) ? { ok: false, output: 'x' } : undefined)
run({ runDir: 'C:/runs/R7', ..._kl, maxMinutes: 30, apiParallel: 1, items: [_item('T1'), _item('T2')] }, agent, _n, _n, null).then((o) => { const L = calls.map((c) => c.label), ck = o.results[0].result.checks
 console.log(`tc-cap:${!L.some((l) => /^(retest|verify|test:T2)/.test(l)) && L.includes('close:T1') && o.budget.timeCapped && o.next.args.only.includes('T2') && o.next.args.maxMinutes === 30 && /run time cap/.test(ck[1].observed) && /run time cap/.test(ck[0].verify)}`) }).catch(_err)
'@
Expect-Each (Invoke-Js tc-timecap $jsTc (Join-Path $src 'workflows/testy.js')) 'testy run time cap: #' 'tc-cap' -Show 8
Remove-TestKit $k
# spec first and MR only are settings (owner 2026-12-01): defaults current / auto keep the Dev flow; ROUTER, AGENTS.md and crafty
# step 1 name the setting, never a hard rule
$specRouter = Get-Content (Join-Path $src 'ROUTER.md') -Raw; $specAgents = Get-Content (Join-Path $src 'AGENTS.md') -Raw; $specCrafty = Get-Content (Join-Path $src 'skills/crafty/SKILL.md') -Raw
$specEx = Get-Content (Join-Path $src 'skills/crafty/kit.example.json') -Raw | ConvertFrom-Json
Expect 'settings: steps.buildy spec current / merge auto by default; ROUTER Spec first / MR only name them; AGENTS.md Dev flow unchanged; crafty step 1 conditional' ($specEx.steps.buildy.spec -eq 'current' -and $specEx.steps.buildy.merge -eq 'auto' -and @($specEx.holdMerge).Count -eq 0 -and $specRouter -match '\*\*Spec first\*\* \(`steps\.buildy\.spec: spec-first`; default `current`' -and $specRouter -match '\*\*MR only\*\* \(`steps\.buildy\.merge: mr-only`; default `auto`' -and $specRouter -match '\| R6 \|[^\n]*direct, crafty steps \(a task, `track add` before merge' -and $specAgents -match '(?s)\(every code change\): code -> testing-goals doc -> reproduce / debug \+ test on the local env \(loop\) -> review, merge,' -and $specAgents -match 'steps\.buildy\.merge: mr-only' -and $specCrafty -match '# 1\. spec-first: no spec -> ask')
Complete-Tests
