#Requires -Version 7
<#
flow-2.tests.ps1: bossy.ps1 pause without -Wait, the fast pause of a gated build, stopped workflows, stale pauses, finished journals and recover's time budget (split from flow.tests: its time).
Usage: pwsh -NoProfile -File <kit>/tests/flow-2.tests.ps1 (or tests/kit-tests.ps1 -Area flow-2).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$env:KIT_TEST_SHIM = Join-Path $PSScriptRoot 'hostverb-shim.ps1'   # GitLab-path mocks behind host verbs
$k = New-TestKit flow; $O = Join-Path $k 'skills/bossy/bossy.ps1'; $tf = Join-Path $k '.state/tracking.json'
$env:KIT_TRACKER_TYPE = 'none'; $crPath = Join-Path $k 'skills/crafty/crafty.ps1'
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
# an ended run needs no pause (2026-12-02: rows of a run whose session was gone stayed STUCK, leave refused): every holder gone -> its rows close
$null = Px $O board join -Agent W5 -Run pe; $wef = (Get-ChildItem (TkPath $k board) -Filter 'W5-*.json')[0].FullName; $wer = Read-Json $wef; $wlive = Invoke-TestScript $O board leave -Run pe -Status stopped
$wer | Add-Member -Force NoteProperty holderPid 999999; $wer | Add-Member -Force NoteProperty holderStart '2020-01-01T00:00:00'; $wer | ConvertTo-Json -Depth 6 | Set-Content $wef; $wend = Invoke-TestScript $O board leave -Run pe -Status stopped
Expect "board leave -Run -Status stopped, no pause: a live holder refuses, an ended run (every holder gone) closes ($($wlive.code) $($wend.out))" ($wlive.code -eq 1 -and $wlive.out -match 'refused: no pause covers run pe' -and $wend.code -eq 0 -and $wend.out -match 'left \(workflow stopped\): 1 row\(s\) of run pe: W5')
# stale pauses closed by -Status: 3 days old with session and finisher gone; its run worked again (an unpaused agent joined after it); a live one kept, its missing finisher cache read quietly
$sps = TkPath $k pauses; $spStart = & { . (Lib); Get-KitPidStart $PID }
foreach ($sp in @('ps-old', -4320, 999999), @('ps-back', -60, $PID), @('ps-live', -30, $PID)) { & $J ([ordered]@{ at = (Get-Date).AddMinutes($sp[1]).ToString('o'); reason = 'test'; run = $sp[0]; kind = 'all'; state = 'paused'; agents = @(); runs = @(); released = @(); holderPid = $sp[2]; holderStart = $spStart }) (Join-Path $sps "pause-$($sp[0]).json") }
foreach ($br in @('B9', 'ps-back', 'left', -10), @('C9', 'ps-live', 'active', -2)) { & $J @{ agent = $br[0]; run = $br[1]; session = "$($br[0])-x"; status = $br[2]; joined = (Get-Date).AddMinutes($br[3]).ToString('o'); beat = (Get-Date).ToString('o') } (Join-Path (TkPath $k board) "$($br[0])-x.json") }   # C9 just joined: gets PAUSE, no proof
$spo = Invoke-TestScript $O pause -Status; $spState = @('ps-old', 'ps-back', 'ps-live' | ForEach-Object { (Read-Json (Join-Path $sps "pause-$_.json")).state })
Expect 'pause -Status: stale pauses closed (old: its missing finisher cache read quietly; run worked again), the live one kept (an agent that just joined is no proof)' (($spState -join ',') -eq 'resumed,resumed,paused' -and $spo.out -match 'closed pause pause-ps-old\.json.*session and finisher gone' -and $spo.out -match 'closed pause pause-ps-back\.json.*B9 joined' -and $spo.out -notmatch 'Cannot find path|closed pause pause-ps-live' -and $spo.out -match 'pause-ps-live\.json: paused since')   # alone the live pause is the newest open one -Status shows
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
