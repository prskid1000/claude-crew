#Requires -Version 7
<#
flow.tests.ps1: dev-flow plumbing: bossy.ps1 track add / run (task ids, promotion), board join / leave, health's overdue beat;
devtools.py finish / prior gate; pokey.ps1 api and seats (from pokey.tests: its cap); buildy.js MR dedupe (moved
from bossy.tests: its cap); decide publish (the task's Decisions checklist); pause -Status, finished runs closed, recover's
time budget (from bossy.tests: its cap).
Usage: pwsh -NoProfile -File <kit>/tests/flow.tests.ps1 (or tests/kit-tests.ps1 -Area flow).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$env:KIT_TEST_SHIM = Join-Path $PSScriptRoot 'hostverb-shim.ps1'   # GitLab-path mocks behind host verbs
$k = New-TestKit flow; $O = Join-Path $k 'skills/bossy/bossy.ps1'; $tf = Join-Path $k '.state/tracking.json'
$env:KIT_TRACKER_TYPE = 'clickup'   # tag CU- (type only: no clickup call)
$out = pwsh @np $O track add -Task 0 -Mrs 'web!1' 2>&1 | Out-String
Expect "track: placeholder task '0' refused" ($LASTEXITCODE -ne 0 -and $out -match 'needs a real -Task id')
& $J @{ tasks = @{ old1 = @{ task = 'old1'; mrs = @('api!9'); done = $true } } } $tf   # a tracking.json from before tasks/
$out = pwsh @np $O track add -Task 'CU-abc123' -Mrs 'web!1,web!2' -MergeAfter 'web!2>api!7' 2>&1 | Out-String
$trk = { & { . (Join-Path $k 'skills/crafty/lib.ps1'); (Read-KitTracking).tasks } }; $tasks = & $trk; $td = TkPath $k tasks
$tk = Read-Json "$td/abc123.json"; $am = Read-Json (Join-Path (Split-Path $td) 'automerge.json')
Expect 'state: tracking.json -> tasks/<id>.json (schemaVersion, holder, mrs in order) + automerge.json, deleted (no .migrated)' ($tk.schemaVersion -eq 1 -and $tk.holder.pid -and
  (@($tk.track.mrs) -join ',') -eq 'web!1,web!2' -and (Read-Json "$td/old1.json").track.done -and $am.schemaVersion -eq 1 -and -not (Test-Path $tf) -and -not (Test-Path "$tf.migrated"))
Copy-Item (Join-Path $src 'skills/bossy/STATE.md') (Join-Path $k 'skills/bossy'); '{bad' | Set-Content "$td/bad1.json"
$rtd = TkPath $k runtimes -Create; & $J @{ held = @{}; waiting = @() } "$rtd/locks.json"; & $J @{ isUp = $true } "$rtd/vm.json"
$sl = & $py -X utf8 (Join-Path $k 'skills/bossy/kitbag.py') state lint 2>&1 | Out-String; $slc = $LASTEXITCODE; Remove-Item "$td/bad1.json", "$rtd/locks.json", "$rtd/vm.json"
Expect "state lint: a broken task file is BAD (exit 1), readers skip it; locks.json has its own row ($slc)" ($slc -eq 1 -and $sl -match 'BAD .*bad1\.json: unreadable' -and $tasks.ContainsKey('old1') -and $sl -notmatch 'locks\.json' -and $sl -match 'vm\.json: missing leases')
Expect 'track: tag stripped, merge order echoed' ($tasks.ContainsKey('abc123') -and $out -match 'merge-after: web!2>api!7')
$null = pwsh @np $O track add -Task zero1 2>&1; $zr = pwsh @np $O track run -Detail 2>&1 | Out-String
$zt = pwsh @np $O track run -Task zero1 2>&1 | Out-String   # devtools.py finish runs this: the held task named, not "HOLD: 1 task(s)"
Expect 'track run: a task with 0 MRs is held, never promoted; -Task names it' (-not (& $trk).zero1.done -and $zr -match 'HOLD zero1: no MR' -and $zt -match 'HOLD zero1: no MR')
$mr = pwsh @np $O track add -Task 'web!3' -Mrs 'web!3' 2>&1 | Out-String; $mc = $LASTEXITCODE
$ti = pwsh @np $O track add -Task 'help lane - AR-17 (CU-ab12cd) (web)' -Mrs 'web!4' 2>&1 | Out-String
& { . (Lib); Update-KitTracking { param($t) $t.tasks['web!5'] = @{ task = 'web!5'; mrs = @('web!5'); onMerged = @('promoted'); done = $false }
  $t.tasks['fix x (CU-mv1) (web)'] = @{ task = 'fix x (CU-mv1) (web)'; mrs = @('web!6'); onMerged = @('promoted'); holdPromotion = 'h'; done = $false } } }
$dr = pwsh @np $O track run -Detail 2>&1 | Out-String; $tasks = & $trk
Expect "track: an MR ref as -Task refused, a title -> its tagged id; run drops an MR-ref task, moves a title one with its hold ($mc)" ($mc -ne 0 -and $mr -match 'needs a real -Task id' -and
  $ti -match 'tracking ab12cd : web!4' -and $dr -match 'ATTENTION web!5: no tracker id, dropped: register its MRs: bossy\.ps1 track add -Task <id> -Mrs web!5' -and -not $tasks.ContainsKey('web!5') -and
  $dr -match 'MOVED fix x \(CU-mv1\) \(web\): no tracker id; its MRs track under mv1' -and $tasks.mv1.holdPromotion -eq 'h' -and (@($tasks.mv1.mrs) -join ',') -eq 'web!6')
$tb = pwsh -NoProfile -Command ". '$O'; `$KitConf.TrackerTag = 'CU-'; `$KitConf.TrackerRepos = @('web'); `$KitConf.GitlabGroup = 'g'; function Invoke-HostApi(`$p) { if (`$p -match 'search=') { @{ iid = 5; state = 'merged' } } elseif (`$p -match 'merge_requests/5$') { @{ target_branch = 'rel/x' } } }; . `$env:KIT_TEST_SHIM; Get-TaskMrBranches 'abc', '' | ForEach-Object { `"`$(`$_.ref) `$(`$_.repo)@`$(`$_.branch)`" }"
Expect "bugbrief: the original task's MRs give repo@target" ($tb -eq 'web!5 web@rel/x')
Remove-Item Env:KIT_TRACKER_TYPE
# board: a quiet row of the same agent is STALE, not DUPLICATE; leave finds a lost token by -Agent
$bd = TkPath $k board -Create; $old = (Get-Date).AddMinutes(-10).ToString('o')
& $J @{ agent = 'ag'; session = 'ag-old'; run = 'r0'; status = 'working'; joined = $old; beat = $old; pid = 999999; pidStart = 'x'; worktrees = @() } "$bd/ag-old.json"
$bj = pwsh @np $O board join -Agent ag 2>&1 | Out-String
$null = pwsh @np $O board join -Agent solo -Run r9 2>&1; $bl = pwsh @np $O board leave -Agent solo -Run r9 2>&1 | Out-String; $blc = $LASTEXITCODE
Expect "board: a quiet same-agent row is STALE (no DUPLICATE); leave -Agent -Run without the token, exit 0 ($blc)" ($bj -match 'STALE: ag in session ag-old' -and $bj -cnotmatch 'DUPLICATE' -and $blc -eq 0 -and
  @(Get-ChildItem $bd -Filter *.json | ForEach-Object { Read-Json $_.FullName } | Where-Object { $_.agent -eq 'solo' -and $_.status -eq 'left' }).Count -eq 1)
# health: the beat supervise asked for passed while agents live
& $J @{ nextBeat = 15; report = @{ at = (Get-Date).AddMinutes(-40).ToString('o') } } (TkPath $k supervise-state -Create)
$hb = & { . $O; Get-KitBeatOverdue; Remove-Item (Join-Path (Get-KitPath board) '*.json'); "none:$(-not (Get-KitBeatOverdue))" }
Expect "health: an overdue heartbeat says by how much while agents live, nothing when none ($hb)" ("$hb" -match 'heartbeat OVERDUE 2[45] min: last beat \d\d:\d\d, next was due \d\d:\d\d' -and "$hb" -match 'none:True')
# devtools: finish promotes a tracked open task now; the prior gate passes a tracked sibling task, stops an unknown one
$fy = Join-Path (Kd) 'flow.py'; [IO.File]::WriteAllText($fy, @'
import sys; sys.path.insert(0, sys.argv[1]); import devtools as d
ran, tr = [], {'tasks': {'T1': {'done': False}, 'T2': {'mrs': ['web!1']}}}
for n, v in {'_pub_read': lambda k: {'url': 'https://d/x'}, 'prose_gate': lambda *a: None, 'local_pass': lambda t: (True, ''), 'case_gaps': lambda *a: [],
             'task': lambda t: {'id': t, 'name': 'n', 'status': 'review'}, '_doc_url': lambda t, k, doc: doc, 'links_block': lambda *a: 'x', '_tracker': lambda *a: '',
             'comment': lambda *a: None, 'refresh_mr_docs': lambda t: [], 'set_status': lambda *a: None, 'read_tracking': lambda *a: tr, '_run': lambda c, **k: ran.append(c) or 'DONE T1'}.items():
    setattr(d, n, v)
d.finish('T1', 'https://d/g', 'solution', ai='https://d/ai'); tr['tasks']['T1']['done'] = True; d.finish('T1', 'https://d/g', 'solution', ai='https://d/ai')
print('finish:', len(ran) == 1 and ran[0][-4:] == ['track', 'run', '-Task', 'T1'])
pr = lambda ref: {'prior': {'validUntil': '2999-01-01T00:00:00+00:00', 'found': [{'kind': 'task', 'ref': ref, 'title': 'sibling'}]}}
d.state_read = lambda p: pr('T2'); d.prior_gate('T1', 'web', 'x')
d.state_read = lambda p: pr('T9')
try: d.prior_gate('T1', 'web', 'x'); print('prior: False')
except SystemExit: print('prior: True')
d.CFG.update(repos=[{'name': 'web'}]); seen = []
d._host = lambda v, **kw: (seen.append((v, kw.get('repo'), kw.get('n'))), {'title': 't'} if v == 'mr.get' else {'web_url': 'u'})[1]
print('ref:', d._norm_ref('top/sub/web!5'), d._norm_ref('other/x!6'), d.followups([{'problem': 'p'}], 'top/web!7'), seen)
'@)
$fo = & $py -X utf8 $fy (Join-Path $k 'skills/crafty') 2>&1 | Out-String
Expect "devtools: finish runs track run -Task for a tracked open task only; prior gate: a tracked task is no duplicate, an unknown one stops; group/repo!n = a configured repo, followups takes a ref ($fo)" ($fo -match 'finish: True' -and $fo -match 'prior: True' -and $fo -match "\('web', '5'\) \('other/x', '6'\)" -and $fo -match "\('mr\.update', '[\w/]*web', '7'\)")
$Q = Join-Path $k 'skills/pokey/pokey.ps1'
# pokey seat claims and seats: live holders keep theirs, dead or unknown ones are taken over (moved from pokey.tests: its cap)
& $J @{ qa = @{ lanes = @{ web = @{ kind = 'web' }; api = @{ kind = 'api' } } } } (Join-Path $k 'skills/crafty/kit.local.json')
$sd = TkPath $k qa-seats; $crd = Join-Path (Kd) 'runs/CL'; New-Item -ItemType Directory -Force (Join-Path $sd 'claims'), $crd, (Join-Path $sd 'seats') | Out-Null
$myStart = (Get-Process -Id $PID).StartTime.ToUniversalTime().ToString('o'); $ago7h = (Get-Date).AddHours(-7).ToString('s')
& $J @{ run = 'CL'; code = 'C1'; owner = 'w9'; since = $ago7h; holderPid = $PID; holderStart = $myStart } (Join-Path $sd 'claims/CL__C1.json')
& $J @{ run = 'CL'; code = 'C2'; owner = 'w9'; since = $ago7h } (Join-Path $sd 'claims/CL__C2.json')
& $J @{ run = 'CL'; code = 'C4'; owner = 'w9'; since = (Get-Date).ToString('s'); holderPid = 999999; seen = '2000-01-01' } (Join-Path $sd 'claims/CL__C4.json')
$sq = { param($c, [double]$gb = 0.1) pwsh @np $Q seat acquire -Agent "test:$c" -Kind api -RunDir $crd -Code $c -Owner w1 -KeepFreeGB $gb -WaitMinutes 0 | Out-String; "rc=$LASTEXITCODE"; $null = pwsh @np $Q seat release -Agent "test:$c" }
$o1, $o2, $o4, $o3 = ('C1', 'C2', 'C4' | ForEach-Object { "$(& $sq $_)" }) + "$(& $sq C3 100000)"
Expect 'seat: a live holder keeps its claim past 6 h; an unknown holder''s old claim is free; a dead holder''s is taken over; still waiting exits 4' ($o1 -match 'ALREADY' -and $o1 -match 'rc=3' -and $o2 -notmatch 'ALREADY' -and
  $o4 -notmatch 'ALREADY' -and (Read-Json (Join-Path $sd 'claims/CL__C4.json')).owner -eq 'w1' -and $o3 -match 'rc=4')
$sw = { param($n, $o) & $J ($o + @{ agent = $n; lease = $n; need = 0; since = (Get-Date).AddHours(-4).ToString('s') }) (Join-Path $sd "seats/$n.json") }
& $sw L1 @{ holderPid = $PID; holderStart = $myStart }; & $sw L2 @{ holderPid = 999999; seen = '2000-01-01' }; & $sw L3 @{ holderPid = 999999 }
$null = pwsh @np $Q seat status
Expect 'seat: a live holder''s 4 h seat stays; a dead one''s goes after the grace' ((Test-Path (Join-Path $sd 'seats/L1.json')) -and -not (Test-Path (Join-Path $sd 'seats/L2.json')) -and (Get-Content (Join-Path $sd 'seats/L3.json') | ConvertFrom-Json).seen); Remove-Item (Join-Path $sd 'seats/L*')
Copy-Item (Join-Path $src 'skills/crafty/templates.md') (Join-Path $k 'skills/crafty')   # prose limits for the tracker texts below
# buildy: one MR listed twice ships once, merged only when every copy says so
$uq = node -e "const s = require('fs').readFileSync(process.argv[1], 'utf8'); eval(s.match(/^const nu = .*$/m)[0] + '\n' + s.match(/^const uniqMr = .*$/m)[0] + '\nglobalThis.u = uniqMr');
const r = u([{ url: 'https://h/g/a/-/merge_requests/1', merged: true }, { url: 'https://h/g/a/-/merge_requests/1/', merged: false }, { url: 'https://h/g/a/-/merge_requests/2', merged: true }]); console.log(r.length === 2 && !r[0].merged && r[1].merged)" (Join-Path $src 'workflows/buildy.js')
Expect "buildy: duplicate MRs collapse, MERGED only when every copy is ($uq)" ("$uq" -eq 'true')
# pokey api errors (moved from pokey.tests: its cap)
& $J @{ targets = @{ tq = @{ api = 'http://127.0.0.1:9'; auth = @{ type = 'none' } }; tw = @{ web = 'http://127.0.0.1:9'; auth = @{ type = 'none' } }; tx = @{ api = 'http://127.0.0.1:9'; auth = @{ type = 'key' }; users = @{ admin = 1 } } } } (Join-Path $k 'skills/pokey/targets.local.json') 5
$ao = Px $Q api -Target tq -Path '/x' -TimeoutSec 5 -Save "$(Kd)/q.json" 2>&1 | Out-String; $ac = $LASTEXITCODE; $bs = Px $Q api -Target tq -Path '/x' -Save "Q-T1_01`b_poll" 2>&1 | Out-String; $gx = Invoke-PsTest gx ". `$args[0]; Register-KitAdapter api-auth key @{ invoke = { param(`$a) `"`$(`$a.OutDir)|`$(`$a.Save)`" } }; Invoke-Api /x -Target tx -Save D:/z/q.json" @($Q)
$wo = Px $Q api -Target tw -Path '/x' 2>&1 | Out-String
$nu = Px $Q api -Target tx -As ghost -Path '/x' 2>&1 | Out-String; $nuc = $LASTEXITCODE
Expect 'api: a user missing from the target exits 2 NO-USER (not retried), known users named, no stack trace' ($nuc -eq 2 -and $nu -match "NO-USER 'ghost' in target tx \(not retried" -and $nu -match 'Known: admin' -and $nu -notmatch 'Exception|at line')
Expect 'api: no answer exits 1 (status shown); web-only target' ($ac -eq 1 -and $ao -match 'HTTP 0' -and $wo -match 'no api URL')
Expect 'api -Save: a full path is split (api-auth.ps1 too); a control character is named' ((Test-Path "$(Kd)/q.json") -and $bs -match "-Save 'Q-T1_01\?_poll' holds a control" -and "$gx" -eq 'D:\z|q')
$api = Start-TestApi; & $J @{ targets = @{ tb = @{ api = "http://127.0.0.1:$($api.port)"; auth = @{ type = 'login'; path = '/bad' }; users = @{ admin = 'u', 'K9' } } } } (Join-Path $k 'skills/pokey/targets.local.json') 6
$lb = (Px $Q api -Target tb -Path '/l' 2>&1 | Out-String) -replace '\s+(\|\s+)?', ' '; $api.proc.Kill($true); $lh = Px $Q api -Target tb -Path '/l' 2>&1 | Out-String
(Get-Item (Join-Path $k 'skills/pokey/targets.local.json')).LastWriteTime = Get-Date; $lr = Px $Q api -Target tb -Path '/l' 2>&1 | Out-String
Expect 'api: LOGIN-FAIL names target, tenant, user; held until targets.local.json changes' ($lb -match "LOGIN-FAIL target=tb tenant='' user=admin: login refused \(HTTP 401\): .*targets\.tb\.users\.admin" -and $lb -notmatch 'K9| char:' -and $lh -match 'not retried' -and $lr -notmatch 'not retried')
# gate words (deploy, merge, close ...): a recorded person's answer, never relayed text
$gcf = Join-Path (Kd) 'gate.contracts.md'; '# contracts' | Set-Content $gcf
$nw = Px $O decide check -Gate deploy -Item hx | Out-String; $c1 = $LASTEXITCODE
$null = Px $O decide record -Gate deploy -Item hx -Question q -Answer y -Source chat -By coordinator-2; $c2 = $LASTEXITCODE
$rec = Px $O decide record -Gate deploy -Item hx -Mrs 'api!8' -Question q -Answer 'Go (Recommended)' -Source askuser -Contracts $gcf | Out-String
$rid = if ($rec -match 'RECORDED (dec-[a-z0-9-]+)') { $Matches[1] }
$wm = Px $O decide check -Gate deploy -Mrs 'grp/api!8' | Out-String; $null = Px $O decide check -Gate merge -Item hx; $c3 = $LASTEXITCODE
$wu = Px $O decide check -Gate deploy -Id $rid -Use -Agent op1 | Out-String; $wv = Px $O decide check -Gate deploy -Item hx | Out-String; $c4 = $LASTEXITCODE
$aid = (Px $O decide ask -Run w1 -Agent X1 -Item A2 -Context 'T1 is tested' -Question 'Close T1?' -Options 'A: close — testers stop on it','B: keep — it stays in test' -Recommend A | Out-String) -replace '(?s).*DECISION (\S+) pending.*', '$1'
$null = Px $O decide answer -Id $aid -Answer 'A, close it'; $wl = Px $O decide check -Gate close -Id $aid -Item A2 | Out-String; $null = Px $O decide check -Gate deploy -Id $aid; $c6 = $LASTEXITCODE
$null = Px $O decide record -Gate deploy -Item hx -Question q -Answer y -Source chat -Agent opsy; $c7 = $LASTEXITCODE
Expect 'decide record/check: none, an agent -By / -Agent refused; found by MR (group/repo!n too), gate-bound, used once; an answered ask by -Id + its item only' ("$c1$c2$c3$c4$c6$c7" -eq '121112' -and $nw -match 'NO-WORD' -and $rid -and (Get-Content $gcf -Raw) -match "$rid RECORDED" -and
  $wm -match "WORD $rid .*Go \(Recommended\). by owner via askuser" -and $wu -match "WORD $rid" -and $wv -match 'used by op1' -and $wl -match "WORD $aid .*close it")
$sid = (Px $O decide record -Gate deploy -Item stg -Mrs 'api!9' -Question q -Answer y -Source chat | Out-String) -replace '(?s).*RECORDED (\S+) .*', '$1'
$null = Px $O decide check -Gate deploy -Item prd -Mrs 'api!9'; $c5 = $LASTEXITCODE
$sf = Get-ChildItem $k -Recurse -Filter "$sid.json" | Select-Object -First 1; $sj = Read-Json $sf.FullName; $sj.answeredAt = (Get-Date).AddHours(-13).ToString('o'); & $J $sj $sf.FullName
$so = Px $O decide check -Gate deploy -Item stg -Mrs 'api!9' | Out-String
Expect 'decide check: a staging yes never serves another env; a word older than -MaxHours (12) is none' ($c5 -eq 1 -and $so -match "NO-WORD.*$sid older than 12 h")
$dataId = (Px $O decide record -Gate data -Item stgdata -Question q -Answer y -Source chat | Out-String) -replace '(?s).*RECORDED (\S+) .*', '$1'
$null = Px $O decide record -Gate bogus -Item stgdata -Question q -Answer y -Source chat; $bogusCode = $LASTEXITCODE
$dataAsk = Px $O decide check -Gate ask -Id $dataId 2>&1 | Out-String; $dataBare = Px $O decide check -Id $dataId | Out-String
$null = Px $O decide check -Gate merge -Item stgdata; $dataMerge = $LASTEXITCODE; $null = Px $O decide check -Gate deploy -Id $dataId; $dataDeploy = $LASTEXITCODE
Expect 'decide: gate data recorded, an unknown gate refused; check -Id ignores a non-gate -Gate (ask, none); a real gate still binds' ($dataId -match '^dec-[a-z0-9-]+$' -and $bogusCode -eq 2 -and $dataAsk -match "WORD $dataId \(data stgdata\)" -and $dataBare -match "WORD $dataId" -and $dataMerge -eq 1 -and $dataDeploy -eq 1)
$D = Join-Path $k 'skills/crafty/crafty.ps1'
# checkpoints: two agents sharing a name, different runs = one file each; -Read -Run picks its own; an old resume.json is still read
$ckDirTwin = Join-Path (TkPath $k agents) 'twin'
$null = pwsh @np $D checkpoint -Agent twin -Run r-fix -Step commit 2>&1; $null = pwsh @np $D checkpoint -Agent twin -Run r-aud -Step goals 2>&1
$twinFix = Read-Json (Join-Path $ckDirTwin 'resume-r-fix.json'); $twinAud = Read-Json (Join-Path $ckDirTwin 'resume-r-aud.json')
$twinRead = pwsh @np $D checkpoint -Agent twin -Run r-fix -Read 2>&1 | Out-String
$legacyDir = Join-Path (TkPath $k agents) 'oldie'; New-Item -ItemType Directory -Force $legacyDir | Out-Null
& $J @{ agent = 'oldie'; run = 'r1'; next = 'mr'; steps = @() } (Join-Path $legacyDir 'resume.json'); 'old checkpoint md' | Set-Content (Join-Path $legacyDir 'resume.md')
$legacyRead = pwsh @np $D checkpoint -Agent oldie -Run r1 -Read 2>&1 | Out-String; $legacyNoRun = pwsh @np $D checkpoint -Agent oldie -Read 2>&1 | Out-String
$twinNewest = pwsh @np $D checkpoint -Agent twin -Read 2>&1 | Out-String
$legacyRj = Px $O board join -Agent oldie -Run r1 | Out-String; if ($legacyRj -match 'SESSION (\S+)') { $null = Px $O board leave -Session $Matches[1] }
$null = pwsh @np $D checkpoint -Agent oldie -Run r1 -Step mr 2>&1; $legacyKept = Read-Json (Join-Path $legacyDir 'resume.json')
Expect "checkpoint: same -Agent, two runs = two files (resume-<run>.json); -Read -Run its own; an old resume.json / .md still read; its run in flight keeps writing it" (
  @($legacyKept.steps).Count -eq 1 -and $legacyKept.next -eq 'review' -and -not (Test-Path (Join-Path $legacyDir 'resume-r1.json')) -and $twinFix.run -eq 'r-fix' -and
  @($twinFix.steps).Count -eq 1 -and $twinAud.run -eq 'r-aud' -and $twinRead -match 'run `r-fix`' -and $legacyRead -match 'old checkpoint md' -and $legacyNoRun -match 'old checkpoint md' -and $twinNewest -match 'run `r-aud`' -and $legacyRj -match "CHECKPOINT: start at step 'mr'.*oldie[\\/]resume\.md")
# R3: a hand-written resume-<run>.md keeps its text; the checkpoint goes below <!-- checkpoint -->
"# My brief`nkeep me" | Set-Content (Join-Path $ckDirTwin 'resume-r-fix.md'); $null = pwsh @np $D checkpoint -Agent twin -Run r-fix -Step mr 2>&1; $twinMd = Get-Content (Join-Path $ckDirTwin 'resume-r-fix.md') -Raw
Expect 'checkpoint: a hand-written resume-<run>.md keeps its text above the generated part' ($twinMd -match '(?s)^# My brief\s+keep me\s+<!-- checkpoint -->\s+# Checkpoint: twin')
$lf = Join-Path (Kd) 'mrs.ps1'; Set-Content $lf "'[]'"; & $J @{ gitHost = 'git.example'; gitHostType = 'command'; gitHostApi = @{ commands = @{ 'mr.list' = "pwsh -NoProfile -File `"$lf`"" } }; tracker = @{ type = 'none'; branchTag = 'TK-' }; pool = @{ size = 0 } } "$k/skills/crafty/kit.local.json"
$gr = Join-Path (Kd) 'pr'; git init -q -b main $gr; git -C $gr commit -q --allow-empty -m i; git -C $gr remote add origin $gr; git -C $gr branch TK-7-old
$w = { param($b, $o) $wa = @('wt', 'new', '-Repo', $gr, '-Branch', $b, '-Target', 'main', '-Name', $b, '-Root', (Join-Path (Kd) 'pw')) + @(if ($o) { '-Override', $o }); pwsh @np $D @wa 2>&1 | Out-String; $LASTEXITCODE }
$w0 = & $w TK-7-new; Set-Content $lf "'[{""iid"":4,""state"":""opened"",""source_branch"":""TK-7-old""}]'"; $p7 = pwsh @np $D prior -Task 7 -Repo $gr | Out-String; $p7c = $LASTEXITCODE; Set-Content $lf "'[]'"
$w1 = & $w TK-7-new; $w2 = & $w TK-7-new 'retest round'; $w4 = & $w TK-7-old
$p8 = pwsh @np $D prior -Task 8 -Repo $gr | Out-String; $p8c = $LASTEXITCODE; $w3 = & $w TK-8-a; git -C $gr branch TK-8-sib; $p8s = pwsh @np $D prior -Task 8 -Repo $gr | Out-String; $p8r = $LASTEXITCODE
$gd = '{"tool_name":"Bash","tool_input":{"command":"git checkout -b TK-9-x"}}' | pwsh @np $D guard | Out-String; $fy = & $py -X utf8 (Join-Path $k 'skills/crafty/devtools.py') finish 9 a b 2>&1 | Out-String
Expect 'prior gate: wt new refused before prior / on a found branch (hints); -Override or found branch + MR pass; NONE, own, sibling pass; guard + devtools.py finish need prior' ($w0[-1] -eq 1 -and "$w0" -match 'run crafty.ps1 prior' -and $p7c -eq 1 -and $p7 -match 'FOUND branch .*TK-7-old' -and $w1[-1] -eq 1 -and "$w1" -match 'already exists: branch' -and ($w1n = "$w1" -replace '[\s|]+', ' ') -match 'reuse: crafty\.ps1 wt new .*-Branch TK-7-old' -and $w1n -match "7-new -Override '<why>'" -and $w2[-1] -eq 0 -and $w4[-1] -eq 0 -and $p8c -eq 0 -and $p8 -match '^NONE' -and $w3[-1] -eq 0 -and $p8r -eq 0 -and $p8s -match 'INFO branch .*8-sib' -and $gd -match '"deny"' -and $gd -match 'prior -Task 9' -and $fy -match 'prior -Task 9 first')
Set-Content $lf "'[{""iid"":5,""state"":""opened"",""title"":""api"",""source_branch"":""TK-10-api""}]'"; $null = pwsh @np $D prior -Task 10 -Repo $gr; $f10 = & $py -X utf8 (Join-Path $k 'skills/crafty/devtools.py') finish 10 a b 2>&1 | Out-String; $m10 = & $py -X utf8 -c "import sys; sys.path[:0] = [sys.argv[1]]; import devtools as d; d.prior_gate('10', sys.argv[2], 'mr')" "$k/skills/crafty" $gr 2>&1 | Out-String; $w10 = & $w TK-10-web; $g10 = '{"tool_name":"Bash","tool_input":{"command":"git checkout -b TK-10-dup"}}' | pwsh @np $D guard | Out-String; Set-Content $lf "'[]'"
Expect 'prior gate: a tagged MR of the task is its own (finish, mr in its repo: INFO, passes); wt new there and the guard (repo unknown) still stop' ($f10 -match 'INFO devtools.py finish 10: paired mr pr!5' -and $f10 -notmatch 'already exists' -and $m10 -match '^INFO mr: paired mr pr!5' -and $w10[-1] -eq 1 -and "$w10" -match 'already exists: mr pr!5' -and $g10 -match '"deny"' -and $g10 -match 'already exists')
# audit 2026-11-27 (pick 3): in a wave (one launch, several areas: areaTasks) a sibling task and the task's own tagged branch are INFO,
# alone the same hits still stop (devtools.py prior_gate passes tracked tasks and tagged work already)
$wv = Invoke-PsTest wave-prior @'
. $args[0]; $vu = (Get-Date).AddHours(2).ToString('o')
$fd = @(@{ kind = 'task'; ref = 'W13'; title = 'twin' }, @{ kind = 'branch'; ref = 'TK-W12-b'; repo = 'pr'; tagged = $true })
Write-KitState (Get-KitTaskFile W12) @{ task = 'W12'; prior = @{ at = (Get-Date).ToString('o'); validUntil = $vu; found = $fd } }
$solo = try { Assert-KitPrior W12 pr 'wt x' '' ''; 'pass' } catch { 'stop' }
@{ areaTasks = @{ a = 'W12'; b = 'W13' } } | ConvertTo-Json | Set-Content ($wvRec = Join-Path (Get-KitPath launches -Create) 'wave-test-x.json')
$wave = try { Assert-KitPrior W12 pr 'wt x' '' '' 2>&1 | Out-Null; 'pass' } catch { 'stop' }; Remove-Item $wvRec   # later cases read the launch records
"$solo $wave"
'@ @((Join-Path $k 'skills/crafty/lib.ps1'))
Expect "prior gate: a wave's sibling task and the task's own tagged branch pass (INFO), alone they stop ($(("$wv" -split "`n")[0].Trim()))" ("$wv" -match '(?m)^stop pass' -and "$wv" -match 'INFO wt x: a sibling task of its run W13')
$gc = { git -C $gr -c user.name=t -c user.email=t@t @args }; & $gc checkout -q -b TK-11-a; & $gc commit -q --allow-empty -m 'TK-11 wip'; & $gc checkout -q main; & $gc commit -q --allow-empty -m 'TK-11 fix'
Set-Content $lf "'[{""state"":""merged"",""target_branch"":""main"",""source_branch"":""TK-11-a""},{""iid"":7,""state"":""merged"",""target_branch"":""stg"",""source_branch"":""TK-11-b""}]'"; $p11 = pwsh @np $D prior -Task 11 -Repo $gr | Out-String; Set-Content $lf "'[]'"
Expect 'prior gate: merged into target = fix round' ($p11 -match 'FOUND mr pr pr!7' -and $p11 -notmatch 'pr!6|TK-11-a|commit')
$env:KIT_TRACKER_TYPE = 'none'; $crPath = Join-Path $k 'skills/crafty/crafty.ps1'; $dt = (Px $crPath tracker create -Key qa-fx-flow-163 -List L1 -Name 'Decide me' -Description 'd' | ConvertFrom-Json).id
$null = pwsh -NoProfile -Command ". '$(Lib)'; Add-TrackerComment '$dt' ""Decisions``nship it"""   # a person's comment under the same heading
$dAsk = { param($dq, $di) ((Px $O decide ask -Run w2 -Agent X5 -Item $di -Context 'files sit on disk' -Question $dq -Options 'A: s3 — files move to S3','B: db — files go in the DB' -Recommend A | Out-String) -replace '(?s).*DECISION (\S+) pending.*', '$1').Trim() }
$da = & $dAsk 'Where? Long tail' $dt; $dn = Px $O decide answer -Id $da -Answer 'A: s3 (owner, 2026-11-10)' | Out-String; $d1 = Px $O decide publish -Task $dt | Out-String
$db = & $dAsk 'Where? Long tail' $dt; $null = Px $O decide answer -Id $db -Answer 'B: db'; $null = & $dAsk 'Pending?' $dt
$di = & $dAsk 'Item code?' 'A2'; $dx = Px $O decide answer -Id $di -Answer 'A' | Out-String
$rc = (Px $O decide record -Gate other -Item $dt -Task $dt -Question 'Caps?' -Answer '40 turns' -Source chat | Out-String) -replace '(?s).*RECORDED (\S+) .*', '$1'
$null = Px $O decide record -Gate other -Item $dt -Task $dt -Question 'Limits?' -Answer '50 starts' -Source chat -Supersedes $rc.Trim()
$null = Px $O decide record -Gate other -Item $dt -Task $dt -Question 'Ignored?' -Answer 'x' -Source chat -NoPublish
$all = @(Px $crPath tracker comments $dt | ConvertFrom-Json); $cm = @($all | Where-Object { $_.text -match '^\*\*Decisions\*\*' }); $ct = "$((Px $crPath tracker view $dt | ConvertFrom-Json).description)"
$sid = { param($i) [regex]::Escape(("$i".Trim() -replace '^(?:dec|envfix)-')) };   # the checklist short id: a word id without its kind $dv = @("- \[x\] $(& $sid $db) · Where\? → B: db · owner \d\d-\d\d", "- \[x\] $(& $sid $da) · Where\? → superseded by $(& $sid $db)", '- \[ \] [\w-]+ · Pending\? → open · asked \d\d-\d\d', "- \[x\] $(& $sid $rc) · Caps\? → superseded by [\w-]+", '- \[x\] [\w-]+ · Limits\? → 50 starts · owner')
Expect "decide: an unknown task (never indexed, item A2) or -NoPublish posts nothing, publish indexes it; ask / answer / record update ONE Decisions checklist by short id (answered resolved, pending open, same question or -Supersedes -> 'superseded by <id>'); no decisions comment, a person's 'Decisions' comment untouched ($ct)" ($dn -notmatch 'PUBLISHED' -and $d1 -match 'PUBLISHED' -and $dx -notmatch 'PUBLISHED' -and -not $cm.Count -and @($all.text -match '^Decisions\r?\nship it$').Count -eq 1 -and $ct -match '<!-- kit:decisions -->\r?\n\*\*Decisions\*\*' -and -not @($dv | Where-Object { $ct -notmatch $_ }).Count -and $ct -notmatch 'Ignored|Item code'); $env:KIT_TRACKER_TYPE = 'clickup'
# tracker create -Parent: the subtask template or refused, a [Bug] its own text; -NewTask under a parent logs matched [] (no WATCH)
$env:KIT_TRACKER_TYPE = 'none'; $sbSpec = Join-Path (Kd) 'sb-spec.json'
$sbPar = (Px $crPath tracker create -Key qa-fx-flow-177 -List L1 -Name 'Launch parent ask' -Description 'the ask' | ConvertFrom-Json).id
$sb0 = Px $crPath tracker create -Key qa-fx-flow-178 -List L1 -Name 'Phase two api' -Parent $sbPar -NewTask 'planned phase' 2>&1 | Out-String; $sb0c = $LASTEXITCODE
$sb1 = Px $crPath tracker create -List L1 -Name '[Feature] Phase two api' -Description "**Problem:** p`n**Goal:** g" -Key qa-sb-1 2>&1 | Out-String; $sb1c = $LASTEXITCODE
Set-JsonFile $sbSpec @{ title = 'Phase two api'; list = 'L1'; parent = $sbPar; newTask = 'planned phase'; problem = 'p'; goal = 'g'; items = @(@{ code = 'A1'; desc = 'first' }, @{ code = 'A2'; desc = 'second' }); acceptance = @('a'); links = @('https://x.example/1') }
$sbSub = (Px $crPath tracker create -Spec $sbSpec | ConvertFrom-Json).id
$sbBug = (Px $crPath tracker create -List L1 -Name '[Bug] ask — crash' -Parent $sbPar -NewTask x -Key qa-sb-bug -Description 'steps, saw, expected' | ConvertFrom-Json).id
$sbLog = pwsh -NoProfile -Command ". '$(Lib)'; @(Read-KitLog calls (Get-Date).AddMinutes(-9) | Where-Object { `$_.event -eq 'prior-override' -and `$_.parent -eq '$sbPar' } | ForEach-Object { `"`$(`$null -ne `$_.PSObject.Properties['matched'])/`$(@(`$_.matched | Where-Object { `$_ }).Count)`" }) -join ','"
Expect "tracker create: a subtask or a [Kind] task in free text refused (rc 1: -Spec; a keyed one without a description too); a spec and a keyed [Bug] pass; -NewTask logs matched [] ($sb0c $sb1c $sbLog)" ($sb0c -eq 1 -and $sb0 -match 'tracker create -Spec' -and
  $sb1c -eq 1 -and $sb1 -match 'tracker create -Spec' -and $sbSub -and $sbBug -and "$sbLog".Trim() -eq 'True/0,True/0')
# launch -Check / -Self (buildy): every item task an Items list (the owner's task: scope), a subtask the template + a parent delivery section
# the owner's own task: written by a person (a keyed kit create makes a [Bug], which has its own shape)
$sbTop = "$(@(Invoke-PsTest own-task '. $args[0]; (New-TrackerTask -List L1 -Name "Own task no items" -Description "the owner text").id' @((Lib)))[-1])".Trim()
$sbArgs = Join-Path (Kd) 'chk-args.json'; [IO.File]::WriteAllText($sbArgs, (@{ brief = (Join-Path (Kd) 'wave-c.md'); agents = @(@{ id = 'X1'; items = "$sbSub, $sbTop" }) } | ConvertTo-Json -Depth 4 -Compress))
$ck1 = Px $O launch -Check -ArgsFile $sbArgs 2>&1 | Out-String; $ck1c = $LASTEXITCODE
$null = Px $crPath tracker describe $sbPar "the ask`n<!-- kit:delivery -->`nx`n<!-- /kit:delivery -->"; $null = Px $crPath tracker scope -Task $sbTop -Add '**Items:** B1'
$ck2 = Px $O launch -Check -ArgsFile $sbArgs 2>&1 | Out-String; $ck2c = $LASTEXITCODE
$null = Invoke-PsTest bare '. $args[0]; $null = Set-TrackerDescription $args[1] bare' @((Lib), $sbSub);$ck3 = Px $O launch -Self -Script buildy.js -Run wave-c -ArgsFile $sbArgs 2>&1 | Out-String
Expect "launch -Check / -Self: TASKS REFUSED with the fix per gap, then ok ($ck1c $ck2c)" ($ck1c -eq 1 -and $ck1 -match "TASKS REFUSED ${sbSub}: parent $sbPar has no delivery section: bossy.ps1 track rollup -Task $sbPar" -and
  $ck1 -match "TASKS REFUSED ${sbTop}: its description lacks Items .*tracker scope -Task $sbTop" -and $ck2c -eq 0 -and $ck2 -match 'TASKS ok: 1 area' -and $ck3 -match 'RECORDED' -and $ck3 -match "TASKS REFUSED ${sbSub}: its description lacks Problem, Goal, Items, Acceptance, Links")
# an old-format subtask (Background, Summary, a spec link, Acceptance): -Check says what it would append, -Self appends Problem / Goal / Items / Links and keeps every old line, then no refusal
$lgOld = "**Spec:** [open](https://x.example/spec)`n`n**Background:** old reason`n`n## Summary`nthe old summary`n`n## Acceptance criteria`n- [ ] works"
$null = Invoke-PsTest legacy '. $args[0]; $null = Set-TrackerDescription $args[1] $args[2]' @((Lib), $sbSub, $lgOld)
$lgA = Join-Path (Kd) 'legacy-args.json'; [IO.File]::WriteAllText($lgA, (@{ brief = (Join-Path (Kd) 'wave-c.md'); agents = @(@{ id = 'X1'; items = $sbSub }) } | ConvertTo-Json -Depth 4 -Compress))
$lg1 = Px $O launch -Check -ArgsFile $lgA 2>&1 | Out-String; $lg1c = $LASTEXITCODE; $lgD1 = (Px $crPath tracker view $sbSub | ConvertFrom-Json).description
$lg2 = Px $O launch -Self -Script buildy.js -Run wave-lg -ArgsFile $lgA 2>&1 | Out-String; $lgD2 = (Px $crPath tracker view $sbSub | ConvertFrom-Json).description
$lg3 = Px $O launch -Self -Script buildy.js -Run wave-lg3 -ArgsFile $lgA 2>&1 | Out-String; $lgD3 = (Px $crPath tracker view $sbSub | ConvertFrom-Json).description
Expect "launch: an old-format subtask is not refused: -Check writes nothing, -Self appends derived Problem / Goal / Items / Links, old text kept ($lg1c)" ($lg1c -eq 0 -and $lg1 -match "TASKS LEGACY ${sbSub}: would append" -and $lg1 -notmatch 'REFUSED' -and "$lgD1" -notmatch 'Problem' -and
  $lg2 -match "TASKS LEGACY ${sbSub}: appended" -and $lg2 -notmatch 'REFUSED' -and $lgD2 -match 'Problem:\*\* old reason' -and $lgD2 -match 'Goal:\*\* the old summary' -and $lgD2 -match 'Items:\*\* MRs' -and $lgD2 -match '- Spec: https://x.example/spec' -and $lgD2 -match 'old reason' -and $lgD2 -match 'works' -and $lg3 -notmatch 'LEGACY|REFUSED' -and ([regex]::Matches("$lgD3", 'Problem:\*\*').Count -eq 1))
# launch -Self -NoTasks records at once (no task lines), -Tasks follows with TASKS DONE + SUM, -Verify only re-reads a record
$nt1 = Px $O launch -Self -Script buildy.js -Run wave-nt -ArgsFile $sbArgs -NoTasks 2>&1 | Out-String; $nt2 = Px $O launch -Tasks -Run wave-nt -ArgsFile $sbArgs 2>&1 | Out-String
$nt3 = Px $O launch -Self -Script buildy.js -Run wave-nt -ArgsFile $sbArgs -NoTasks -Verify 2>&1 | Out-String; $nt4 = Px $O launch -Self -Script buildy.js -Run wave-nt-none -ArgsFile $sbArgs -NoTasks -Verify 2>&1 | Out-String; $nt4c = $LASTEXITCODE; $nt5 = Px $O launch -Tasks -Run wave-nt-none -ArgsFile $sbArgs 2>&1 | Out-String
Expect 'launch -Self -NoTasks: RECORDED + SUM without task lines; -Tasks: TASKS DONE + SUM; -Verify: record kept, missing one -> MISSING exit 1' ($nt1 -match 'RECORDED' -and $nt1 -match '(?m)^SUM \w+' -and $nt1 -notmatch 'TASKS' -and $nt2 -match '(?m)^TASKS DONE' -and $nt2 -match '(?m)^SUM \w+' -and $nt3 -match 'RECORDED' -and $nt4 -match 'MISSING' -and $nt4c -eq 1 -and $nt5 -match 'MISSING' -and $nt5 -notmatch 'TASKS DONE')
# two areas on one task: a failed create (the local tracker refuses a spec without a URL) is a FAILED line per area, never a stop: TASKS DONE + SUM still print, rerun likewise
$ar2 = Join-Path (Kd) 'two-area-args.json'; [IO.File]::WriteAllText($ar2, (@{ brief = (Join-Path (Kd) 'wave-c.md'); agents = @(@{ id = 'X1'; task = $sbPar; items = 'B1'; area = 'first' }, @{ id = 'X2'; task = $sbPar; items = 'B2'; area = 'second' }) } | ConvertTo-Json -Depth 4 -Compress))
$null = Px $O launch -Self -Script buildy.js -Run wave-two -ArgsFile $ar2 -NoTasks 2>&1; $tw1 = Px $O launch -Tasks -Run wave-two -ArgsFile $ar2 2>&1 | Out-String; $tw2 = Px $O launch -Tasks -Run wave-two -ArgsFile $ar2 2>&1 | Out-String
Expect 'launch -Tasks: a failed area-task create is a FAILED line per area (never the one-item parent reused), then TASKS DONE + SUM (rerun the same)' ($tw1 -notmatch "AREA TASK X\d $sbPar" -and $tw1 -match 'AREA TASK X1 FAILED' -and $tw1 -match 'AREA TASK X2 FAILED' -and $tw1 -match '(?m)^TASKS DONE' -and $tw1 -match '(?m)^SUM \w+' -and $tw2 -match '(?m)^TASKS DONE')
# pause without -Wait: back in seconds, the wait runs in the background; -Status says when it is safe
$qs = if ((Px $O board join -Agent Q1 -Run pq | Out-String) -match 'SESSION (\S+)') { $Matches[1] }; $null = Px $O launch -RunId wf_pq -Script (Join-Path $k 'workflows/buildy.js') -ArgsJson '{"brief":"C:/b/pq.md"}' 2>&1
$sw = [Diagnostics.Stopwatch]::StartNew(); $qp = Px $O pause -Run pq -Reason 'go out' | Out-String; $qt = $sw.Elapsed.TotalSeconds
$qf = (Get-ChildItem (TkPath $k pauses -Create) -Filter 'pause-*.json' | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; $q0 = (Read-Json $qf).state
$qn = Invoke-TestScript $O pause -Status; $null = Px $O board leave -Session $qs -Status paused -Wait 0
for ($i = 0; $i -lt 300 -and (Read-Json $qf).state -ne 'paused'; $i++) { Start-Sleep -Milliseconds 200 }   # the background finisher: 60 s at most
$qy = Invoke-TestScript $O pause -Status; $qr = Read-Json $qf; $null = Px $O resume -Run pq
Expect 'pause: returns in seconds, PAUSING + -Status; finisher confirms in the background; -Status: NOT safe (exit 1), then safe (exit 0)' ($qt -lt (Get-TestBound 20 -Below 60) -and $qp -match 'PAUSING' -and $qp -match 'pause -Status' -and $q0 -eq 'pausing' -and
  $qn.code -eq 1 -and $qn.out -match 'NOT safe yet: Q1' -and $qr.state -eq 'paused' -and @($qr.agents | Where-Object confirmed).agent -eq 'Q1' -and $qy.code -eq 0 -and $qy.out -match 'Safe to power off')
# fast pause: the paused agent's long gated build (owner = its worktree's name) stops at once, a queued one is refused, another owner's runs; unconfirmed = safe only from a checkpoint after the pause, worktree clean
$kq = Join-Path (Kd) 'kq'; $null = New-Item -ItemType Directory -Force $kq; 'x' | Set-Content "$kq/a.txt"; Save-GitRepo $kq init
$null = Px $O board join -Agent Q2 -Run pk -Claims $kq; $ca = $env:CLAUDE_AGENT; Remove-Item Env:CLAUDE_AGENT -ErrorAction SilentlyContinue
try {
  $bj = Start-ThreadJob { & $using:pwshExe -NoProfile -File $using:crPath gate -Dir $using:kq -Cmd 'pwsh -NoProfile -Command Start-Sleep 300' 2>&1 | Out-String }
  $gl = TkPath $k build-gate; for ($i = 0; $i -lt 150 -and -not @(Get-ChildItem $gl -Filter '*.json' -ErrorAction SilentlyContinue | Where-Object Name -ne 'history.json').Count; $i++) { Start-Sleep -Milliseconds 200 }
  $sw = [Diagnostics.Stopwatch]::StartNew(); $kp = Px $O pause -Run pk -Reason 'power off' | Out-String; $kb = $bj | Wait-Job -Timeout 60 | Receive-Job; $kt = $sw.Elapsed.TotalSeconds
  $kg = Invoke-TestScript $crPath gate -Dir $kq -Cmd 'echo never'; $env:CLAUDE_AGENT = 'ZZ'; $ko = Invoke-TestScript $crPath gate -Dir (Kd) -Cmd 'echo free'; Remove-Item Env:CLAUDE_AGENT
  $null = Px $crPath checkpoint -Agent Q2 -Run pk -Step build -Next 'redo: test' -Dir $kq
  $kf = (Get-ChildItem (TkPath $k pauses) -Filter 'pause-*.json' | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; for ($i = 0; $i -lt 300 -and (Read-Json $kf).state -ne 'paused'; $i++) { Start-Sleep -Milliseconds 200 }
  $ks = Invoke-TestScript $O pause -Status; 'y' | Set-Content "$kq/b.txt"; $kd = Invoke-TestScript $O pause -Status
} finally { if ($ca) { $env:CLAUDE_AGENT = $ca } }
$null = Px $O resume -Run pk
Expect "fast pause: build stopped in $([int]$kt) s, gate says redo; queued gate refused (3), other owner runs; safe after a fresh checkpoint, not when dirty" ($kp -match '1 build\(s\) / test\(s\) stopped \(kq build' -and $kb -match 'stopped by the kit: PAUSE \(power off\): redo this step' -and $kt -lt 60 -and
  $kg.code -eq 3 -and $kg.out -match '\[gate\] PAUSE \(power off\): not started' -and $ko.code -eq 0 -and $ks.code -eq 0 -and $ks.out -match 'Safe to power off.*Q2: not confirmed, at a checkpoint' -and $kd.code -eq 1 -and $kd.out -match 'NOT safe yet: Q2')
# stopped = left the board paused (owner 2026-12-01): a stopped workflow's open rows close with board leave -Run -Status stopped, counted gone
$null = Px $O board join -Agent W1 -Run pw; $null = Px $O board join -Agent W2 -Run pw; $null = Px $O pause -Run pw -Reason drill -Wait 0
$wa = Invoke-TestScript $O pause -Status; $wl = Px $O board leave -Run pw -Status stopped | Out-String; $wb = Invoke-TestScript $O pause -Status; $wu = Invoke-TestScript $O board leave -Status stopped; $null = Px $O resume -Run pw; $wn = Invoke-TestScript $O board leave -Run pw-never -Status stopped
Expect "pause -Status: a killed workflow's agents are gone, never stopped; board leave -Run -Status stopped closes its rows ($($wb.out))" ($wa.out -match '0 of 2 agent\(s\) stopped \(left the board paused\)' -and $wa.out -match 'board leave -Run <run> -Status stopped \(pw\)' -and
  $wl -match 'left \(workflow stopped\): 2 row\(s\) of run pw: (W1, W2|W2, W1)' -and $wb.out -match '0 of 2 agent\(s\) stopped \(left the board paused\); gone without a pause \(workflow killed or crashed\): (W1, W2|W2, W1)' -and $wb.out -notmatch 'still working' -and $wu.code -eq 2 -and $wn.code -eq 1 -and $wn.out -match 'refused: no pause covers run pw-never')
# stale pauses closed by -Status: 3 days old with session and finisher gone; its run worked again (an unpaused agent joined after it); a live one kept, its missing finisher cache read quietly
$sps = TkPath $k pauses; $spStart = & { . (Lib); Get-KitPidStart $PID }
foreach ($sp in @('ps-old', -4320, 999999), @('ps-back', -60, $PID), @('ps-live', -30, $PID)) { & $J ([ordered]@{ at = (Get-Date).AddMinutes($sp[1]).ToString('o'); reason = 'test'; run = $sp[0]; kind = 'all'; state = 'paused'; agents = @(); runs = @(); released = @(); holderPid = $sp[2]; holderStart = $spStart }) (Join-Path $sps "pause-$($sp[0]).json") }
foreach ($br in @('B9', 'ps-back', 'left', -10), @('C9', 'ps-live', 'active', -2)) { & $J @{ agent = $br[0]; run = $br[1]; session = "$($br[0])-x"; status = $br[2]; joined = (Get-Date).AddMinutes($br[3]).ToString('o'); beat = (Get-Date).ToString('o') } (Join-Path (TkPath $k board) "$($br[0])-x.json") }   # C9 just joined: gets PAUSE, no proof
$spo = Invoke-TestScript $O pause -Status; $spState = @('ps-old', 'ps-back', 'ps-live' | ForEach-Object { (Read-Json (Join-Path $sps "pause-$_.json")).state })
Expect 'pause -Status: stale pauses closed (old: its missing finisher cache read quietly; run worked again), the live one kept (an agent that just joined is no proof)' (($spState -join ',') -eq 'resumed,resumed,paused' -and $spo.out -match 'closed pause pause-ps-old\.json.*session and finisher gone' -and $spo.out -match 'closed pause pause-ps-back\.json.*B9 joined' -and $spo.out -notmatch 'Cannot find path|ps-live')
foreach ($sp in 'ps-old', 'ps-back', 'ps-live') { Remove-Item -LiteralPath (Join-Path $sps "pause-$sp.json") -Force }; Remove-Item -LiteralPath (Join-Path (TkPath $k board) 'B9-x.json'), (Join-Path (TkPath $k board) 'C9-x.json') -Force
# a journal that ended at the workflow's last phase = finished: closed, never listed; the time budget cuts recover with a partial line
$env:KIT_TRANSCRIPTS = Join-Path (Kd) 'txf'; $lfd = TkPath $k launches
$fwf = Join-Path $k 'workflows/finwf.js'; New-Item -ItemType Directory -Force (Split-Path $fwf) | Out-Null; "phase('Build')`nphase('Learn')" | Set-Content $fwf   # its last phase: Learn
foreach ($w in @('wf_fin1', 'Learn', 'learn', $true), @('wf_open1', 'Build', 'build:X1', $false), @('wf_live1', 'Learn', 'learn', $true)) {   # live1: a live holder, quiet 5 < 10 min
  $wd = New-Item -ItemType Directory -Force (Join-Path $env:KIT_TRANSCRIPTS "s1/subagents/workflows/$($w[0])"); $jf = Join-Path $wd 'journal.jsonl'
  @('{"type":"started","agentId":"a1","label":"build:X1","phase":"Build"}', '{"type":"result","agentId":"a1","result":{}}', "{""type"":""started"",""agentId"":""a2"",""label"":""$($w[2])"",""phase"":""$($w[1])""}") + @(if ($w[3]) { '{"type":"result","agentId":"a2","result":{"signals":0}}' }) | Set-Content $jf
  (Get-Item $jf).LastWriteTime = (Get-Date).AddMinutes(-5)
  $null = Px $O launch -RunId $w[0] -Script $fwf -ArgsJson "{""brief"":""C:/b/$($w[0]).md""}" 2>&1; $lf = Join-Path $lfd "$($w[0]).json"; $x = Read-Json $lf; $x.holderPid = 999999; if ($w[0] -eq 'wf_live1') { $x.holderPid = $PID; $x.holderStart = & { . (Lib); Get-KitPidStart $PID } }; $x.at = (Get-Date).AddHours(-3).ToString('o'); & $J $x $lf 10   # 3 h back: no self record of this file pairs with it
}
$env:KIT_OFFLINE = 0; $fr = Px $O resume -All | Out-String; Remove-Item Env:KIT_OFFLINE; $fb = (Invoke-TestScript $O recover -MaxSeconds 0).out; Remove-Item Env:KIT_TRANSCRIPTS; Remove-Item $fwf
Expect 'resume: a finished journal closes its record (not listed); an open one is listed; recover -MaxSeconds 0: partial + rerun line' ($fr -match 'closed finished run .*\(wf_fin1\)' -and (Read-Json (Join-Path $lfd 'wf_fin1.json')).completed -and -not (Read-Json (Join-Path $lfd 'wf_live1.json')).completed -and $fr -notmatch '== \w+\.js run wf_fin1' -and
  $fr -match '== finwf\.js run wf_open1' -and $fb -match 'partial: time budget \(0 s\) used; \d+ run\(s\) not checked: .*Rerun: bossy\.ps1 recover -Run' -and $fb -notmatch '(?m)^== \w+\.js run')
Remove-TestKit $k
Complete-Tests
