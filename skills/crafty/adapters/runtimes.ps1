<#
runtimes.ps1: leases on machine runtimes agents start (a container engine, a WSL distro, a VM), so the kit
stops what it started idle.graceMinutes after the last agent is done; a runtime the kit did not start is never stopped.
  & <kit>/skills/crafty/crafty.ps1 runtime use -Name <runtime> [-Agent <a>] [-Session <board session>]   lease; down -> start it
  & <kit>/skills/crafty/crafty.ps1 runtime release [-Name <runtime>] [-Agent <a>] [-Session <s>]   drop the lease; last one + kit-started -> down by supervise after idle.graceMinutes
  & <kit>/skills/crafty/crafty.ps1 runtime status [-Name <runtime>] [-Json]
Inputs: kit.local.json `runtimes.<name>`: isUp (command line; running = exit 0 + some output), up (optional: else the agent's
own command starts it), down, match (regex of commands that use it, tested at each command's head: crafty.ps1 guard leases for an agent that forgot),
needsOwnerClick (a start that waits on a person: hold msg to the coordinator, wait runtimeProbe.ownerWaitMinutes), needsOwnerClickIf (probe line: needsOwnerClick only when it answers). -Agent
defaults to $env:CLAUDE_AGENT, else main. State: <state>/runtimes/<name>.json. Command lines run in pwsh -Command.
Dot-sourced by lib.ps1 (adapters/*.ps1): crafty.ps1 gets the verb and the guard rule, bossy.ps1 supervise its sweep
(Get-KitSuperviseGuardRuntimes: a lease with no live holder for idle.graceMinutes -> released; kit-started + no lease for idle.graceMinutes -> down).
Exit codes: 0 ok · 1 problem (not configured, up or down failed) · 2 usage.
Sections: L17 state · L48 leases · L119 verb · L165 supervise
#>
#Requires -Version 7
# ---- state: names, state file, probes
function Get-KitRuntimeNames { $r = Get-KitSetting 'runtimes' $null; if ($r) { @((Get-KitProps $r).Name | Where-Object { $_ -notlike '_*' -and (Get-KitMember $r $_).isUp }) } }
function Get-KitRuntimeFile([string]$Name) { Join-Path (Get-KitPath runtimes -Create) "$Name.json" }
function Get-KitRuntimeState([string]$Name) {
  $s = try { Read-KitText (Get-KitRuntimeFile $Name) | ConvertFrom-Json -AsHashtable } catch { $null }
  if ($s -isnot [hashtable]) { $s = @{ name = $Name; startedByKit = $false } }
  $s.leases = @($s.leases | Where-Object { $_ }); $s
}
# one writer at a time: up / down run under the lock, so a use never races a stop
function Update-KitRuntimeState([string]$Name, [scriptblock]$Change) {
  $rtFile = Get-KitRuntimeFile $Name
  Invoke-KitLocked $rtFile {
    $st = Get-KitRuntimeState $Name; & $Change $st
    $st | ConvertTo-Json -Depth 6 | Set-Content "$rtFile.tmp" -Encoding utf8; Move-Item "$rtFile.tmp" $rtFile -Force
  }
}
# WSL_UTF8: wsl.exe prints UTF-8 instead of UTF-16
function Invoke-KitRuntimeCmd([string]$Line, [Alias('TimeoutSeconds')][int]$TimeoutSec) { $env:WSL_UTF8 = '1'; Invoke-KitExe 'pwsh' @('-NoProfile', '-NonInteractive', '-Command', $Line) $TimeoutSec }
# $true running · $false not running · $null unknown (timed out): unknown is never a state, so it never starts or stops anything
# runtimeProbe.isUpSec: a full wait; the guard's no-wait probe a quarter, the sweep's a half (under load 5 s timed out: K76 flakes)
function Test-KitRuntimeUp([string]$Name, [int]$TimeoutSec = (Get-KitParam 'runtimeProbe.isUpSec')) {
  $swu = [Diagnostics.Stopwatch]::StartNew(); $r = Invoke-KitRuntimeCmd (Get-KitSetting "runtimes.$Name.isUp" '') $TimeoutSec
  try { if ($r.timedOut) { Add-KitParamObs 'runtimeProbe.isUpSec' $TimeoutSec '' 'timeout' } elseif (-not $r.code) { Add-KitParamObs 'runtimeProbe.isUpSec' $swu.Elapsed.TotalSeconds } } catch { }   # the cut probes (a quarter, a half) log their own limit as censored
  if ($r.timedOut) { return $null }
  -not $r.code -and [bool]("$($r.out)" -replace "`0").Trim()
}
# an auto lease (the guard's) lives while its agent keeps running matching commands; an explicit one by the docs/reference/leases.md rule
function Test-KitRuntimeLease($l) {
  if ($l.auto) { return ((Get-Date) - [datetime]$l.used).TotalMinutes -lt [double](Get-KitParam 'idle.beatMinutes') -and (Test-KitHolder $l) -ne $false }
  Test-KitLive $l
}
# ---- leases: use, release, stop
# under the state lock; a failed down keeps startedByKit (supervise retries after idle.graceMinutes)
function Stop-KitRuntime([string]$Name, [hashtable]$St) {
  $down = Get-KitSetting "runtimes.$Name.down" ''
  if (-not $down) { return "runtime ${Name}: no lease left; no runtimes.$Name.down: left running" }
  $r = Invoke-KitRuntimeCmd $down 90   # + isUp stays under the 130 s a waiting writer gives the lock
  if ($r.code) { $St.emptySince = (Get-KitStamp); return "runtime ${Name}: down failed (exit $($r.code)): $(@("$($r.err)`n$($r.out)" -split "`n" | Where-Object { $_.Trim() })[0])" }
  $St.startedByKit = $false; $St.Remove('startedAt'); $St.Remove('emptySince')
  "runtime ${Name}: stopped ($down): the kit started it, no lease left"
}

function Use-KitRuntime([string]$Name, [string]$Agent, [string]$Session, [switch]$Auto, [switch]$NoWait) {
 Update-KitRuntimeState $Name { param($st)
    $script:up = Test-KitRuntimeUp $Name ([double](Get-KitParam 'runtimeProbe.isUpSec') / $(if ($NoWait) { 4 } else { 1 }))
    $st.leases = @($st.leases | Where-Object { -not ($_.agent -eq $Agent -and "$($_.session)" -eq $Session) })   # one per agent + session
    $l = New-KitLease $Agent $Session; if ($Auto) { $l.auto = $true; $l.used = (Get-KitStamp) }
    $st.leases += $l; $st.Remove('emptySince')
    if ($script:up -eq $false) { $st.startedByKit = $true; $st.startedAt = (Get-KitStamp) }
  }
  $up = $script:up
  if ($up) { return "runtime ${Name}: running; leased by $Agent" }
  if ($null -eq $up) { return "runtime ${Name}: state unknown (isUp timed out); leased by $Agent, nothing started" }
  $line = Get-KitSetting "runtimes.$Name.up" ''
  if (-not $line) { return "runtime ${Name}: not running; leased by $Agent (no runtimes.$Name.up: your command starts it, the kit stops it after the last release)" }
  $click = Send-KitRuntimeOwnerNotice $Name $Agent -NoWait:$NoWait
  if ($NoWait) {   # the guard: a hook must answer in seconds
    Start-Detached 'pwsh' @('-NoProfile', '-NonInteractive', '-ec', [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes("`$env:WSL_UTF8 = '1'; $line")))
    return "runtime ${Name}: was not running: starting it ($line)$(if ($click) { "; waits for the owner: $click" }); leased by $Agent"
  }
  if ($click) { Write-Host "runtime ${Name}: waiting up to $(Get-KitParam 'runtimeProbe.ownerWaitMinutes') min for the owner: $click" }
  $waitSec = if ($click) { 60 * [double](Get-KitParam 'runtimeProbe.ownerWaitMinutes') } else { 120 }
  $deadline = (Get-Date).AddSeconds($waitSec)   # an owner step: one window for up + polls (up may block on the prompt)
  $swo = [Diagnostics.Stopwatch]::StartNew(); $r = Invoke-KitRuntimeCmd $line ([math]::Max(300, $waitSec))
  if (-not $click) { $deadline = (Get-Date).AddSeconds($waitSec) }
  while (-not ($ok = Test-KitRuntimeUp $Name) -and (Get-Date) -lt $deadline) { Wait-KitPoll 3 }
  if ($click) { Add-KitParamElapsed 'runtimeProbe.ownerWaitMinutes' $swo -Failed:(-not $ok) }   # how long the owner took to click
  if (-not $ok) { throw "runtime ${Name}: started ($line, exit $($r.code)) but isUp does not answer after $waitSec s$(if ($click) { " (owner step not done: $click)" }): $(@("$($r.err)" -split "`n")[0])" }
  "runtime ${Name}: started by the kit ($line); leased by $Agent"
}

# runtimes.<n>.needsOwnerClick (true or the step's text): the start waits on a person (UAC prompt, licence dialog): tell the coordinator, who tells the owner
function Send-KitRuntimeOwnerNotice([string]$Name, [string]$Agent, [switch]$NoWait) {
  $need = Get-KitSetting "runtimes.$Name.needsOwnerClick" $false
  if (-not $need) { return '' }
  # needsOwnerClickIf: a probe line (exit 0 + output = a person is needed, e.g. the privileged service is stopped); timed out = needed
  $ifLine = Get-KitSetting "runtimes.$Name.needsOwnerClickIf" ''
  if ($ifLine) { $pr = Invoke-KitRuntimeCmd $ifLine ([double](Get-KitParam 'runtimeProbe.isUpSec') / $(if ($NoWait) { 4 } else { 1 })); if (-not $pr.timedOut -and -not (-not $pr.code -and "$($pr.out)".Trim())) { return '' } }
  $step = if ($need -is [string]) { $need } else { "approve the prompt the start of $Name raises (UAC or a dialog)" }
  $text = "OWNER: runtime $Name is starting for $Agent and needs you: $step. The agent waits up to $(Get-KitParam 'runtimeProbe.ownerWaitMinutes') min."
  # one notice per start window: other agents' guard leases while the prompt waits add none
  try {
    $f = Get-InboxFile 'coordinator'; $win = [double](Get-KitParam 'runtimeProbe.ownerWaitMinutes')
    $dup = (Test-Path -LiteralPath $f) -and @(Get-Content -LiteralPath $f | ForEach-Object { try { $_ | ConvertFrom-Json } catch { } } |
        Where-Object { $_.ref -eq "runtime-$Name" -and ((Get-Date) - [datetime]$_.at).TotalMinutes -lt $win }).Count
    if (-not $dup) { Send-BoardMsg $Agent 'coordinator' $text 'hold' "runtime-$Name" }
  } catch { }   # a notice never fails the start
  $step
}

function Remove-KitRuntimeLease([string]$Name, [scriptblock]$Which, [string]$Why = 'released') {
  $script:rtMsg = ''
  Update-KitRuntimeState $Name { param($st)
    $gone = @($st.leases | Where-Object { & $Which $_ }); $st.leases = @($st.leases | Where-Object { -not (& $Which $_) })
    $script:rtMsg = "runtime ${Name}: $($gone.Count) lease(s) $Why ($((@($gone | ForEach-Object { $_.agent }) -join ', ')))$(if ($st.leases.Count) { "; $($st.leases.Count) left" })"
    # never an immediate down: queued work may lease it next; supervise -AutoFix stops it after idle.graceMinutes with no lease
    if (-not $st.leases.Count -and $st.startedByKit) { if (-not $st.emptySince) { $st.emptySince = (Get-KitStamp) }; $script:rtMsg += "; no lease left: kept running, supervise -AutoFix stops it after $(Get-KitParam 'idle.graceMinutes' 10) min without a lease" }
    elseif (-not $st.leases.Count) { $script:rtMsg += '; not started by the kit: left running' }
  }
  $script:rtMsg
}

# ---- verb: crafty.ps1 runtime
function Invoke-Runtime {
param([Parameter(Mandatory, Position = 0)][ValidateSet('use', 'release', 'status')][string]$Action, [string]$Name, [string]$Agent, [string]$Session, [switch]$Json)
$ErrorActionPreference = 'Stop'
if (-not $Agent) { $Agent = if ($env:CLAUDE_AGENT) { $env:CLAUDE_AGENT } else { 'main' } }
$names = @(Get-KitRuntimeNames)
if ($Name -and $Name -notin $names) { [Console]::Error.WriteLine("runtime: no kit.local.json runtimes.$Name.isUp (configured: $(if ($names.Count) { $names -join ', ' } else { 'none' }))"); exit 1 }
switch ($Action) {
  'use' { if (-not $Name) { [Console]::Error.WriteLine('runtime use: -Name <runtime> is required'); exit 2 }; Use-KitRuntime $Name $Agent $Session }
  'release' {
    $mine = { param($l) $l.agent -eq $Agent -and (-not $Session -or "$($l.session)" -eq $Session) }
    $out = foreach ($n in @(if ($Name) { $Name } else { $names | Where-Object { @((Get-KitRuntimeState $_).leases | Where-Object { & $mine $_ }).Count } })) { Remove-KitRuntimeLease $n $mine }
    if (-not $out) { "runtime: no lease of $Agent" }
    $out; if ("$out" -match 'down failed') { exit 1 }
  }
  'status' {
    $rows = foreach ($n in @(if ($Name) { $Name } else { $names })) {
      $st = Get-KitRuntimeState $n
      [pscustomobject]@{ name = $n; running = (Test-KitRuntimeUp $n); startedByKit = [bool]$st.startedByKit
        leases = @($st.leases | ForEach-Object { [pscustomobject]@{ agent = $_.agent; session = $_.session; auto = [bool]$_.auto; live = [bool](Test-KitRuntimeLease $_); at = $_.at } }) }
    }
    if ($Json) { ConvertTo-Json -InputObject @($rows) -Depth 5; return }
    foreach ($r in $rows) { "runtime $($r.name): $(switch ($r.running) { $true { 'running' } $false { 'not running' } default { 'unknown' } })$(if ($r.startedByKit) { ' (started by the kit)' }); leases: $(if ($r.leases.Count) { ($r.leases | ForEach-Object { "$($_.agent)$(if ($_.auto) { ' (auto)' })$(if (-not $_.live) { ' (no live holder)' })" }) -join ', ' } else { 'none' })" }
  }
}
}

# crafty.ps1 guard: a command matching runtimes.<n>.match from an agent without a lease -> an auto lease (started if down), one line for it
Register-KitAdapter 'guard' 'runtimes' @{ check = { param($a)
    $raw = "$($a.raw)"; $rts = @(Get-KitRuntimeNames)
    if (-not $rts.Count -or $raw -match 'crafty\.ps1["'']?\s+runtime\b') { return }
    # what runs, one segment per command: the command minus quoted data, plus what a shell -c / -Command or the gate's -Cmd is
    # told to run (minus its own quoted data); match is tested at each segment's head (after &, (, VAR=x, sudo / time / nohup), never mid-text
    $text = "$($a.cmd)`n" + ((@([regex]::Matches($raw, '(?i)(?:^|\s)-(?:c|Command|Cmd)\s+(?:"((?:[^"\\]|\\.)*)"|''([^'']*)'')') | ForEach-Object { ($_.Groups[1].Value + $_.Groups[2].Value) -replace '\\"(?:(?!\\").)*\\"|"(?:[^"\\]|\\.)*"|''[^'']*''', '""' })) -join "`n")
    $segs = @($text -split '\r?\n|;|&&|\|\||\|' | ForEach-Object { $_.Trim() -replace '^(?:[&(]\s*|(?:env\s+)?\w+=\S*\s+|(?:sudo|time|nohup)\s+)*' } | Where-Object { $_ })
    $who = if ($raw -match 'CLAUDE_AGENT\s*=\s*[''"]?([\w.@:-]+)') { $Matches[1] } elseif ($a.hook.agent_type) { "$($a.hook.agent_type)$(if ($a.hook.agent_id) { '-' + "$($a.hook.agent_id)".Substring(0, [math]::Min(8, "$($a.hook.agent_id)".Length)) })" } else { 'main' }
    $notes = foreach ($n in $rts) {
      $m = "$(Get-KitSetting "runtimes.$n.match" '')"; if (-not $m -or -not @($segs | Where-Object { $_ -match "^(?:$m)" }).Count) { continue }
      if (Test-KitLockHeld (Get-KitRuntimeFile $n)) { continue }   # a use / down in progress: never past the hook timeout; the next command retries
      $mine = @((Get-KitRuntimeState $n).leases | Where-Object { $_.agent -eq $who })
      if ($mine.Count) { if (@($mine | Where-Object { $_.auto }).Count) { Update-KitRuntimeState $n { param($st) foreach ($l in @($st.leases | Where-Object { $_.agent -eq $who -and $_.auto })) { $l.used = (Get-KitStamp) } } }; continue }
      try { "$(Use-KitRuntime $n $who -Auto -NoWait). When done: & $($KitCmd.dev) runtime release -Name $n -Agent $who" } catch {}   # never fail a hook over a lease
    }
    if ($notes) { @{ note = ($notes -join "`n") } }
  } }

# ---- supervise: idle leases, kit-started runtimes
# bossy.ps1 supervise (section 3): lease liveness, -AutoFix releases dead leases and stops a kit-started runtime nobody holds
function Get-KitSuperviseGuardRuntimes([switch]$AutoFix) {
  $grace = [double](Get-KitParam 'idle.graceMinutes' 10)
  foreach ($n in Get-KitRuntimeNames) {
    if (-not (Test-Path (Get-KitRuntimeFile $n))) { continue }
    $pre = Get-KitRuntimeState $n; if (-not $pre.leases.Count -and -not $pre.startedByKit) { continue }
    $script:rtOut = @()
    Update-KitRuntimeState $n { param($st)
      $now = Get-Date; $live = 0
      $dead = @(foreach ($l in $st.leases) {
          if (Test-KitRuntimeLease $l) { $l.seen = (Get-KitStamp stored $now); $live++; continue }
          if (-not $l.seen) { $l.seen = (Get-KitStamp stored $now) }
          if (($now - [datetime]$l.seen).TotalMinutes -ge $grace) { $l }
        })
      # probed only when a stop may follow (kit-started, no live lease): the probe cost 1-4 s a sweep under load
      $running = if ($st.startedByKit -and -not $live) { Test-KitRuntimeUp $n ([double](Get-KitParam 'runtimeProbe.isUpSec') / 2) } else { 'skip' }
      # stopped outside the kit: whoever starts it next owns it (not while the kit's own start may still be booting)
      if ($running -eq $false -and $st.startedByKit -and -not ($st.startedAt -and ($now - [datetime]$st.startedAt).TotalMinutes -lt $grace)) { $st.startedByKit = $false; $st.Remove('emptySince') }
      foreach ($l in $dead) {
        if ($AutoFix) { $st.leases = @($st.leases | Where-Object { $_ -ne $l }); $script:rtOut += [pscustomobject]@{ level = 'INFO'; what = "auto-fixed: runtime ${n}: released the lease of $($l.agent) (no live holder for $grace+ min)"; action = 'Nothing to do.' } }
        else { $script:rtOut += [pscustomobject]@{ level = 'WATCH'; what = "runtime ${n}: the lease of $($l.agent) has no live holder"; action = 'supervise -AutoFix releases it (and stops the runtime when the kit started it).' } }
      }
      if ($st.startedByKit -and -not $st.leases.Count -and $null -ne $running) {   # unknown state: never a stop
        if (-not $st.emptySince) { $st.emptySince = (Get-KitStamp stored $now) }
        if ($dead.Count -or ($now - [datetime]$st.emptySince).TotalMinutes -ge $grace) {
          if ($AutoFix) { $msg = Stop-KitRuntime $n $st; $script:rtOut += [pscustomobject]@{ level = $(if ($msg -match 'failed') { 'WATCH' } else { 'INFO' }); what = $(if ($msg -match 'failed') { $msg } else { "auto-fixed: $msg" }); action = $(if ($msg -match 'failed') { "Run runtimes.$n.down by hand; check the config." } else { 'Nothing to do.' }) } }
          else { $script:rtOut += [pscustomobject]@{ level = 'WATCH'; what = "runtime ${n}: started by the kit, no lease since $([int]($now - [datetime]$st.emptySince).TotalMinutes) min"; action = 'supervise -AutoFix stops it.' } }
        }
      }
      $script:rtOut += "runtime ${n}: $(if ($running -is [string]) { 'not probed' } else { switch ($running) { $true { 'running' } $false { 'not running' } default { 'unknown' } } })$(if ($st.startedByKit) { ' (kit-started)' }), $($st.leases.Count) lease(s)"
    }
    $script:rtOut
  }
}
