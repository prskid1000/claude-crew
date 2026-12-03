#Requires -Version 7
<#
sessions.ps1: several Claude Code sessions on one machine, dot-sourced by bossy.ps1 (skills/bossy/adapters/): the live-session
registry (health registers, each heartbeat beats), run owners for pause / resume / recover / launch -List (-Takeover: logged), the
heartbeat's one owner and its health lines, a stepped-aside session's own flags, task claims, the step-age and instruction handoffs.
Usage: dot-sourced by bossy.ps1; health runs Register-KitSession and Format-KitSessionsLine (Invoke-KitHooks).
Exit codes: none (functions only).
Sections: L10 heartbeat · L30 sessions
#>
# ---- heartbeat: the E1 cron call, an overdue coordinator (health)
# a coordinator beat within one interval = a heartbeat cron fires: never a second CronCreate (owner 2026-11-24: two supervise crons at once)
function Get-KitBeatArmLine([datetime]$Now = (Get-Date), [switch]$Arm) {   # -Arm: overdue, the CronCreate text always
  $bmin = [double](Get-KitParam 'supervise.heartbeatMinutes')
  if (($hb = Get-KitBeatHolder)) { return "heartbeat held by live session $($hb.name) (last beat $(([datetime]$hb.beat).ToString('HH:mm'))): this session coordinates nothing, so it creates and deletes no heartbeat cron" }
  $lt = Get-KitBeatHolder -Late; $ltTxt = if ($lt) { "heartbeat held by live session $($lt.name) but $(if ($lt.beat) { "no beat since $(([datetime]$lt.beat).ToString('HH:mm'))" } else { 'no beat yet' }): a backup here (its sweep steps aside when it returns): " }
  $ca = try { [datetime](Read-KitText (Get-KitPath supervise-state) | ConvertFrom-Json).coordAt } catch { $null }
  if (-not $lt -and -not $Arm -and $ca -and ($Now - $ca).TotalMinutes -le $bmin + 2) { return "heartbeat present (last beat $($ca.ToString('HH:mm'))): no CronCreate; CronList shows 2+ heartbeat crons -> CronDelete all but one" }
  "$($ltTxt)CronList has no heartbeat -> CronCreate cron '*/$([int]$bmin) * * * *', recurring: true, durable: true, prompt ""$(Get-KitBeatPrompt)"""
}
# health: the coordinator's beat passed while agents live (coordAt: not the OS timer's)
function Get-KitBeatOverdue([datetime]$Now = (Get-Date)) {
  $s = try { Read-KitText (Get-KitPath supervise-state) | ConvertFrom-Json } catch { $null }
  if (-not $s.report.at) { return }
  $last = [datetime]$(if ($s.coordAt) { $s.coordAt } else { $s.report.at }); $due = $last.AddMinutes([double](Get-KitParam 'supervise.heartbeatMinutes')); $late = [int]($Now - $due).TotalMinutes
  $bm = [double](Get-KitParam 'idle.beatMinutes')
  $live = @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_.status -notin 'left', 'crashed' -and $_.beat -and ($Now - [datetime]$_.beat).TotalHours -lt [double](Get-KitParam 'board.rowHours') -and ($a = Get-KitLastActivity "$($_.transcript)" $_ "$($_.tool)") -and ($Now - $a).TotalMinutes -lt $bm })   # board Active or writing its transcript
  if ($late -gt 0 -and $live.Count -and ($hb = Get-KitBeatHolder)) { return "heartbeat held by live session $($hb.name), $late min late (its cron waits while it is busy): this session coordinates nothing, so it creates and deletes no heartbeat cron" }
  if ($late -gt 0 -and $live.Count) { "heartbeat OVERDUE $late min: last beat $($last.ToString('HH:mm')), next was due $($due.ToString('HH:mm')), $($live.Count) agent(s) live: run supervise now; $(Get-KitBeatArmLine -Arm)" }
}
# ---- sessions: several coordinators on one machine: run owners, routed flags, task claims, step age
# owner = the session process (holder) that wrote a launch record, board row or pause; this process's own, gone or unknown = mine
$script:KitMe = $null
# KIT_HOLDER_PID: tests, a detached shell; no session process above: cannot tell = mine
function Get-KitMe { if (-not $script:KitMe) { $script:KitMe = if ($env:KIT_HOLDER_PID) { [ordered]@{ holderPid = [int]$env:KIT_HOLDER_PID; holderStart = Get-KitPidStart $env:KIT_HOLDER_PID } } else { Get-KitHolder } }; $script:KitMe }
function Test-KitMine($R) { $m = Get-KitMe; -not $m.holderPid -or "$($R.holderPid)" -eq "$($m.holderPid)" }
function Get-KitRunOwner($S) {
  $recs = @(@($S.record) + @(if ($S.selfFile -and (Test-Path -LiteralPath $S.selfFile)) { try { Get-Content -LiteralPath $S.selfFile -Raw | ConvertFrom-Json } catch {} }) + @($S) | Where-Object { $_ -and $_.holderPid })
  if (@($recs | Where-Object { Test-KitMine $_ }).Count) { return }
  $o = @($recs | Where-Object { (Test-KitHolder $_) -eq $true })[0]; if ($o) { Get-KitSessionLabel $o }
}
function Get-KitSessionLabel($O) { $n = @(Get-KitSessionRows | Where-Object { "$($_.holderPid)" -eq "$($O.holderPid)" })[0].name; if ($n) { "live session $n (process $($O.holderPid))" } else { "the live session process $($O.holderPid)$(if ($O.tool) { " ($($O.tool))" })" } }
# per run: its launch records decide (an agent may run under another process); board rows only for a run without one; all foreign
function Get-KitForeignRuns($Items) {
  $f = @{}; foreach ($g in @($Items | Where-Object { $_ -and $_.run } | Group-Object { "$($_.run)" })) {
    $use = @($g.Group | Where-Object leaf); if (-not $use.Count) { $use = @($g.Group) }
    $ow = @($use | ForEach-Object { Get-KitRunOwner $_ }); if ($ow.Count -and -not @($ow | Where-Object { -not $_ }).Count) { $f[$g.Name] = $ow[0] }
  }; $f
}
# resume / recover: a live coordinator's run is relaunched only by it (-Everyone: anyway)
function Get-KitOwnedLine($S, [bool]$Everyone) { if (-not ($o = Get-KitRunOwner $S)) { return }
  if (-not $Everyone) { return "== OWNED: $($S.leaf) run $($S.run) belongs to $o (another coordinator): resume or recover it there, or add -Takeover" }
  if (-not $script:KitTookOver["$($S.run)"]) { $script:KitTookOver["$($S.run)"] = 1; Write-KitLog leases takeover @{ kind = 'run'; run = "$($S.run)"; owner = $o }; Write-Host "TAKEOVER: run $($S.run) of $o (logged)" } }
$script:KitTookOver = @{}
# every heartbeat beats this session's `board join -Type coordinator` row (registry: board show lists each coordinator)
function Update-KitCoordinatorBeat { foreach ($e in @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_.type -eq 'coordinator' -and $_.status -ne 'left' -and $_.holderPid -and "$($_.holderPid)" -eq "$((Get-KitMe).holderPid)" })) { try { Update-BoardEntry $e.file { param($x) $x.beat = (Get-KitStamp); $x } } catch {} }
  Register-KitSession -Beat }
# live sessions (owner 2026-12-03): SessionStart health registers one row per session process, each heartbeat beats it; runs and
# agents it owns come from holders (launch records, board rows), never stored; no SessionStart hook (another tool): the first beat registers
function Register-KitSession($Hook, [switch]$Beat) { try {
  $me = Get-KitMe; if (-not $me.holderPid) { return }; $dir = Get-KitPath live-sessions -Create; $all = @(Read-KitJsonFiles $dir)
  $same = @($all | Where-Object { "$($_.holderPid)" -eq "$($me.holderPid)" -and (Test-KitPid $_.holderPid $_.holderStart) } | Sort-Object { [datetime]$_.started })   # JSON reads holderStart as a date: compare as times
  $id = "$(if ($Hook.session_id) { $Hook.session_id } elseif ($Beat -and $same.Count) { $same[-1].session } elseif ($env:CLAUDE_CODE_SESSION_ID) { $env:CLAUDE_CODE_SESSION_ID } else { "holder$($me.holderPid)" })"
  foreach ($o in $all) { if (($o.session -ne $id -and $o -in $same) -or (Test-KitHolder $o) -eq $false -or ($null -eq (Test-KitHolder $o) -and -not (Test-KitSessionFresh $o))) { Remove-Item -LiteralPath $o.file -Force -ErrorAction SilentlyContinue } }   # replaced (/clear), gone or expired
  $old = @($all | Where-Object { $_.session -eq $id })[0]; $leaf = ((Split-Path $(if ($Hook.cwd) { "$($Hook.cwd)" } else { Split-Path $KitConf.Kit }) -Leaf) -replace '[^\w]+', '-').ToLower()
  $name = if ($old.name) { $old.name } else { $tail = if ($id -match '^[0-9a-f]{8}-') { $id.Substring(0, 2) } else { $id }; $n = "$leaf-$tail"; if (@($all | Where-Object { $_.name -eq $n -and $_.session -ne $id }).Count) { "$leaf-$($id.Substring(0, [math]::Min(6, $id.Length)))" } else { $n } }
  $row = [ordered]@{ session = $id; name = $name; started = $(if ($old.started) { $old.started } else { Get-KitStamp }); seen = (Get-KitStamp); beat = $(if ($Beat) { Get-KitStamp } else { $old.beat }); tool = $(if ($Hook) { 'claude' } else { "$($old.tool)" }) } + $me
  $f = Join-Path $dir "$($id -replace '[^\w.-]', '_').json"; Invoke-KitLocked $f { Write-KitState $f $row } } catch {} }
# a row without a checkable process lives board.rowHours (learned) after its last sign
function Test-KitSessionFresh($S) { $t = @($S.beat, $S.seen, $S.started | Where-Object { $_ })[0]; $t -and ((Get-Date) - [datetime]$t).TotalHours -lt [double](Get-KitParam 'board.rowHours') }
function Get-KitSessionRows { if ($null -eq $script:KitSessRows) { $script:KitSessRows = @(Read-KitJsonFiles (Get-KitPath live-sessions) | Where-Object { $h = Test-KitHolder $_; $h -or ($null -eq $h -and (Test-KitSessionFresh $_)) } | Group-Object { "$($_.holderPid)" } | ForEach-Object { @($_.Group | Sort-Object { [datetime]$_.seen })[-1] }) }; $script:KitSessRows }
# each live session with what it owns now: runs (open launch records, live agents' runs) and agents (board Active rows), by holder
function Get-KitSessions([switch]$Full) { if ($null -eq $script:KitSessMemo -or ($Full -and -not $script:KitSessFull)) { $script:KitSessFull = $Full -or @(Get-KitSessionRows).Count -ge 2; $script:KitSessMemo = @(Get-KitSessionsNow -Rows:$script:KitSessFull) }; $script:KitSessMemo }   # one session: no board read (SessionStart budget)
function Get-KitSessionsNow([switch]$Rows) {
  $bm = [double](Get-KitParam 'idle.beatMinutes'); $rh = [double](Get-KitParam 'board.rowHours'); $now = Get-Date
  $bd = @(@(if ($Rows) { Read-KitJsonFiles (Get-KitPath board) '*.json' ($bm / 60) }) | Where-Object { $_.status -notin 'left', 'crashed' -and "$($_.type)" -ne 'coordinator' -and $_.holderPid -and $_.beat -and ($now - [datetime]$_.beat).TotalMinutes -lt $bm })
  $ln = @(@(if ($Rows) { Read-KitJsonFiles (Get-KitPath launches) }) | Where-Object { $_.script -and -not $_.completed -and $_.holderPid -and $_.at -and ($_.paused -or ($now - [datetime]$_.at).TotalHours -lt $rh) })
  foreach ($s in Get-KitSessionRows) { $hp = "$($s.holderPid)"; $ag = @($bd | Where-Object { "$($_.holderPid)" -eq $hp })
    $rn = @(@($ln | Where-Object { "$($_.holderPid)" -eq $hp } | ForEach-Object { if ($_.run) { "$($_.run)" } else { Get-LaunchRunName $_.args } }) + @($ag | ForEach-Object { "$($_.run)" }) | Where-Object { $_ } | Select-Object -Unique)
    [pscustomobject]@{ session = $s.session; name = $s.name; holderPid = $s.holderPid; started = $s.started; beat = $s.beat; runs = $rn; agents = @($ag.agent | Select-Object -Unique); coordinating = [bool]($rn.Count -or $ag.Count); me = [bool]((Get-KitMe).holderPid -and $hp -eq "$((Get-KitMe).holderPid)") } }
}
function Format-KitSessionsLine($S = @(Get-KitSessions)) { $S = @($S | Where-Object { $_ }); if ($S.Count -lt 2) { return }
  "sessions: $($S.Count) live ($(@($S | ForEach-Object { "$($_.name)$(if ($_.me) { ' (this one)' }) $(if ($_.coordinating) { "coordinating $(@($_.runs).Count) runs, $(@($_.agents).Count) agents" } else { 'interactive' })" }) -join '; '))" }
# the heartbeat's one owner when this session coordinates nothing: the live coordinating session that beat last
function Get-KitBeatHolder([switch]$Late) {   # -Late: its last beat over 3 intervals ago (cron gone, a stuck turn): a backup cron here
  $ss = @(Get-KitSessions); if (-not @($ss | Where-Object me).Count -or @($ss | Where-Object { $_.me -and $_.coordinating }).Count) { return }
  $h = @($ss | Where-Object { -not $_.me -and $_.coordinating } | Sort-Object { "$($_.beat)" } -Descending)[0]; if (-not $h) { return }
  $fresh = [bool]($h.beat -and ((Get-Date) - [datetime]$h.beat).TotalMinutes -le 3 * [double](Get-KitParam 'supervise.heartbeatMinutes')); if ($fresh -ne [bool]$Late) { $h }
}
# one session supervises (lock); a session that steps aside prints that sweep's flags of its own runs (workflow folders, launch holders)
function Get-KitAsideFlags([string]$Me) {
  $st = try { Get-Content -ErrorAction Stop (Get-KitPath supervise-state) -Raw | ConvertFrom-Json -AsHashtable } catch { $null }; if (-not $st.lastFlags) { return }
  $rx = @(@(if ($Me) { Get-KitWorkflowDirs $Me | ForEach-Object { [regex]::Escape($_.Name) } }) + @(Read-KitJsonFiles (Get-KitPath launches) 'self-*.json' | Where-Object { -not $_.completed -and $_.holderPid -and (Test-KitMine $_) } | ForEach-Object { "\brun '?$([regex]::Escape($_.run))" }) |
    Select-Object -Unique | ForEach-Object { "(?<![\w-])$_(?![\w-])" })   # a workflow folder id anywhere; a run name only as 'run <name>' (short names hit other words)
  $fl = @($st.lastFlags | Where-Object { $t = "$($_.what) $($_.who)"; $_.level -and @($rx | Where-Object { $t -match $_ }).Count } | ForEach-Object { [pscustomobject]$_ })
  $fl = @(Select-KitFlags $fl $(if ($st.acks) { $st.acks } else { @{} }) (Get-Date) | Where-Object level -ne 'INFO'); if (-not $fl.Count) { return }
  "your runs' flags from that sweep ($(([datetime]$st.report.at).ToString('HH:mm'))):"; $fl | ForEach-Object { "[$($_.level)] $($_.what)`n        -> $($_.action)" }
}
# launch -Self / -Check: a task an active builder (devy, or an untyped crafty row) of another run (any session) works on; its
# items only (a parent task in .task spans runs); reviewers and testers never claim
function Get-KitTaskClaims([string]$Run) {
  $bm = [double](Get-KitParam 'idle.beatMinutes'); $c = @{}
  $act = @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_.status -ne 'left' -and "$($_.type)" -in 'devy', '' -and $_.run -and $_.run -ne $Run -and ((Get-Date) - [datetime]$_.beat).TotalMinutes -lt $bm -and (Test-KitHolder $_) -ne $false })
  $selfs = @(Read-KitJsonFiles (Get-KitPath launches) 'self-*.json' | Where-Object { -not $_.completed -and $_.run -in @($act.run) })
  foreach ($b in $act) {
    $txt = @("$($b.items)") + @($selfs | Where-Object run -eq $b.run | ForEach-Object { @($_.args.agents) | Where-Object { "$($_.id)" -eq $b.agent } | ForEach-Object { "$($_.items)" } })
    foreach ($t in @(Get-KitItemTasks ($txt -join ' '))) { if (-not $c[$t]) { $c[$t] = "run $($b.run) (agent $($b.agent), beat $(([datetime]$b.beat).ToString('HH:mm')))" } }
  }
  $c
}
# board beat: the HANDOFF line (spend at the handoff point, or one step longer than budget.stepHours)
function Get-KitHandoffLine($Me, [string]$Session, [string]$Why) { $hb = Join-Path (Get-KitPath briefs -Create) "$(ConvertTo-KitSlug "handoff-$($Me.agent)-$Session").md"; "HANDOFF: $Why`: code changed since your last check -> crafty.ps1 check -Dir <worktree> first, its result in -Notes; write a resume brief: crafty.ps1 checkpoint -Agent $($Me.agent)$(if ("$($Me.run)") { " -Run $($Me.run)" }) -Step <last done> -Notes '<one line>' -Brief $hb, commit WIP, board leave -Session $Session -Handoff $hb, return handoff = $hb and stop: a fresh agent continues" }
function Get-KitStepAgeHandoff($Me, [string]$Session) {
  $h = [double](Get-KitParam 'budget.stepHours'); if ($h -le 0 -or -not $Me.joined -or $Me.type -eq 'coordinator') { return }   # a coordinator has no steps
  $ck = Get-KitCheckpoint $Me.agent "$($Me.run)"; if (-not $ck.updated -or $ck.done) { return }   # agents that checkpoint their steps only
  $from = [datetimeoffset]$Me.joined; if ([datetimeoffset]$ck.updated -gt $from) { $from = [datetimeoffset]$ck.updated }   # the step since the last checkpoint (a resumed agent rejoins: joined)
  $age = ([datetimeoffset](Get-Date) - $from).TotalHours; if ($age -ge $h) { Get-KitHandoffLine $Me $Session ('one step running {0:0.0} h >= budget.stepHours {1}' -f $age, $h) }
}
# kit instructions held (owner 2026-11-23): over the cap = HANDOFF (a fresh agent loads only its phase's instructions), over watchAt = WATCH;
# the cap scales with the agent's window (Get-KitInstrCap); $Cache keeps the parse offset between beats
function Get-KitInstrHandoff($Me, [string]$Session, [string]$Transcript, [string]$Cache) {
  $ic = Get-KitInstrCap $(if ($Me.budget) { [double]$Me.budget } else { (Get-KitBudget).budget }); $ki = try { Get-KitInstrLive $Transcript $Cache } catch { 0 }   # a parse error never breaks a beat
  if ($ki -gt $ic.cap) { Get-KitHandoffLine $Me $Session "kit instructions in context $ki > cap $($ic.cap)" }
  elseif ($ki -gt $ic.watch) { "WATCH: kit instructions in context $ki of cap $($ic.cap): read only the section a step names, never a whole skill or reference again" }
}
