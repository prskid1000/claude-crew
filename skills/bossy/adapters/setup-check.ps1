<#
setup-check.ps1 (core): what a fresh machine needs to reach this kit's state, from config: bossy.ps1 setup -Check [-Layer n,..] [-Quick] [-Json],
setup -Size [-Apply] [-Preset machineNN] [-Machine <json>], setup -FromTemplate <kit.local.json | backup> [-Root <dir>] [-Apply], setup -Onboard -Template <file>,
backup-local -Out <file> [-Full] [-Force], restore-local -In <file> [-Force]; the health line.
Usage: dot-sourced by bossy.ps1 (skills/bossy/adapters/), not run on its own.
Layers, presets, services, new teammate: SETUP.md.
Inputs: kit.local.json (repos, localEnv, runtimes, devices, media, models, gate, pool, localOnly, setup {presets, checks, mcp, ownerOnly}), built-in presets below
Outputs: text (-Json: rows). Never installs, never logs in, never prints a value from a local file; passphrase: env KIT_BACKUP_PASSPHRASE or a hidden prompt.
Exit codes: 0 ok · 1 problem; setup -Check: the count of MISSING items.
Sections: L13 machine+presets · L142 check · L267 services · L391 template · L454 backup
#>
#Requires -Version 7
# ---- machine+presets: RAM, cores, GPU, disk -> a preset class; recommended counts (SETUP.md "Presets")
# setup -Check | -Size | -Services | -FromTemplate | -Onboard (bossy.ps1 dispatches here; plain setup stays Invoke-Setup)
function Invoke-KitSetupMachine {
param([switch]$Check, [string]$Layer, [switch]$Quick, [switch]$Json, [switch]$Size, [switch]$Apply, [string]$Preset, [string]$Machine, [string]$FromTemplate, [string]$Template, [string]$Root, [switch]$Onboard, [switch]$Services, [string]$Detect)
$ErrorActionPreference = 'Stop'
if ($Check) { $co = @(Invoke-KitSetupCheck $Layer -Quick:$Quick -Json:$Json); $co | Select-Object -SkipLast 1; exit ([int]$co[-1]) }
if ($Onboard) { Invoke-KitSetupOnboard $Template $Root $Preset $Machine; exit $LASTEXITCODE }
if ($FromTemplate) { Invoke-KitSetupTemplate $FromTemplate $Root $Preset $Machine -Apply:$Apply; exit 0 }
if ($Services) { Invoke-KitSetupServices -Apply:$Apply -Detect $Detect -Json:$Json; exit 0 }
if ($Size) { Invoke-KitSetupSize -Apply:$Apply -Preset $Preset -Machine $Machine -Json:$Json; exit 0 }
}
function Get-KitSetupMachine([string]$Json) {
  if ($Json) { $o = $Json | ConvertFrom-Json; return [pscustomobject]@{ ramGB = [double]$o.ramGB; cores = [int]($o.cores ?? 8); gpu = "$($o.gpu)"; vramGB = [double]($o.vramGB ?? 0); freeGB = [double]($o.freeGB ?? 500) } }
  $ram = 0.0; $gpu = ''; $vram = 0.0
  if ($IsWindows) {
    $ram = [math]::Round((Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue).TotalPhysicalMemory / 1GB, 1)
    $gpu = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object Name) -join ' + '
  } elseif ($IsMacOS) { $ram = [math]::Round([double](& sysctl -n hw.memsize 2>$null) / 1GB, 1) }
  elseif (Test-Path /proc/meminfo) { $ram = [math]::Round([double]((Get-Content /proc/meminfo -TotalCount 1) -replace '\D') / 1MB, 1) }
  $nvs = Get-Command nvidia-smi -ErrorAction SilentlyContinue
  if ($nvs) { $v = "$(& $nvs.Source --query-gpu=memory.total --format=csv,noheader,nounits 2>$null | Select-Object -First 1)".Trim(); if ($v -match '^\d+$') { $vram = [math]::Round([double]$v / 1024, 1) } }
  $free = try { [math]::Round(([IO.DriveInfo]::new([IO.Path]::GetPathRoot($KitConf.Kit))).AvailableFreeSpace / 1GB, 1) } catch { 0 }
  [pscustomobject]@{ ramGB = $ram; cores = [Environment]::ProcessorCount; gpu = $gpu; vramGB = $vram; freeGB = $free }
}
function Get-KitSetupPresetName([double]$Ram) { if ($Ram -lt 20) { 'machine16' } elseif ($Ram -lt 28) { 'machine24' } elseif ($Ram -lt 48) { 'machine32' } else { 'machine64' } }
# set = dotted keys written (parents created), existing = only where the key is there (* = every child); laneShare / phoneShare of free RAM; SETUP.md "Presets"
$script:KitSetupPresetJson = @'
{
 "machine16": {"note":"16 GB: one local lane, one browser seat, no phone beside a lane, no local model, 3 worktree slots, small-disk cleanup","laneShare":0.6,"phoneShare":0.25,"phoneLanes":0,"phoneNote":"1 only while no lane runs","set":{"pool.size":3,"pool.warm":1,"gate.keepFreeGB":6,"cleanup.maxBrowserProfiles":2,"idle.graceMinutes":5,"supervise.minDiskFreeGB":40,"models.tiers.claude.fast":"haiku","models.tiers.claude.balanced":"sonnet","models.tiers.claude.strong":"opus","models.mode":"cloud"},"existing":{"localEnv.envs.*.lanes.max":1,"qa.lanes.web.parallel":1,"qa.lanes.api.parallel":2,"models.runOn.*":"cloud","models.local.maxConcurrent":0}},
 "machine24": {"note":"24 GB: up to 2 lanes, 1 phone lane when at most 1 lane runs, no local model","laneShare":0.6,"phoneShare":0.25,"phoneLanes":1,"phoneNote":"1 when at most 1 lane runs","set":{"pool.size":5,"pool.warm":1,"gate.keepFreeGB":7,"cleanup.maxBrowserProfiles":3,"idle.graceMinutes":8,"supervise.minDiskFreeGB":35,"models.tiers.claude.fast":"haiku","models.tiers.claude.balanced":"sonnet","models.tiers.claude.strong":"opus","models.mode":"cloud"},"existing":{"localEnv.envs.*.lanes.max":2,"qa.lanes.web.parallel":2,"qa.lanes.api.parallel":3,"models.runOn.*":"cloud","models.local.maxConcurrent":0}},
 "machine32": {"note":"32 GB: 2 lanes + 2 phones, no local model (a 20 GB model does not fit beside them)","laneShare":0.6,"phoneShare":0.25,"phoneLanes":2,"phoneNote":"","set":{"pool.size":7,"pool.warm":2,"gate.keepFreeGB":8,"cleanup.maxBrowserProfiles":4,"idle.graceMinutes":10,"supervise.minDiskFreeGB":30,"models.tiers.claude.fast":"haiku","models.tiers.claude.balanced":"sonnet","models.tiers.claude.strong":"opus","models.mode":"cloud"},"existing":{"localEnv.envs.*.lanes.max":2,"qa.lanes.web.parallel":3,"qa.lanes.api.parallel":4,"models.runOn.*":"cloud","models.local.maxConcurrent":0}},
 "machine64": {"note":"64 GB: 3 lanes + 3 phones; a local model may run (models.local, set by hand)","laneShare":0.6,"phoneShare":0.25,"phoneLanes":3,"phoneNote":"","set":{"pool.size":10,"pool.warm":2,"gate.keepFreeGB":10,"cleanup.maxBrowserProfiles":4,"idle.graceMinutes":10,"supervise.minDiskFreeGB":30,"models.tiers.claude.fast":"haiku","models.tiers.claude.balanced":"sonnet","models.tiers.claude.strong":"opus"},"existing":{"localEnv.envs.*.lanes.max":3,"qa.lanes.web.parallel":5,"qa.lanes.api.parallel":5}}
}
'@
function Get-KitSetupPresets {   # built in, overridden per key by kit.local.json setup.presets.<name>
  $o = [ordered]@{}
  foreach ($src in @(($script:KitSetupPresetJson | ConvertFrom-Json), (Get-KitSetting 'setup.presets' $null))) { if ($src) { foreach ($p in (Get-KitProps $src)) { $o[$p.Name] = $p.Value } } }
  $o
}
# a node's child: the property, or $null (configs are PSCustomObject trees)
function Get-KitCfgChild($Node, [string]$Key) { if ($Node -is [pscustomobject]) { $p = $Node.PSObject.Members[$Key]; if ($p -and $p.MemberType -eq 'NoteProperty') { return , $p } } }
# Expand 'a.*.b' over a tree: one {Path; Parent; Key; Exists} per match; a path without * creates missing parents when -Create
function Expand-KitCfgPath($Root, [string]$Path, [switch]$Create) {
  $parts = $Path -split '\.'
  function Step($node, [int]$i, [string]$pre) {
    $last = $i -eq $parts.Count - 1; $k = $parts[$i]
    if ($last) {
      if ($k -eq '*') { foreach ($p in @(Get-KitProps $node)) { if ($p.Name -notlike '_*') { [pscustomobject]@{ Path = "$pre$($p.Name)"; Parent = $node; Key = $p.Name; Exists = $true } } } }
      else { [pscustomobject]@{ Path = "$pre$k"; Parent = $node; Key = $k; Exists = [bool](Get-KitCfgChild $node $k) } }
      return }
    $keys = if ($k -eq '*') { @(Get-KitProps $node | Where-Object { $_.Name -notlike '_*' -and $_.Value -is [pscustomobject] } | ForEach-Object Name) } else { @($k) }
    foreach ($kk in $keys) {
      $c = Get-KitCfgChild $node $kk
      if (-not $c -and $Create -and $Path -notmatch '\*') { $node | Add-Member -NotePropertyName $kk -NotePropertyValue ([pscustomobject]@{}) -Force; $c = Get-KitCfgChild $node $kk }
      if ($c -and $c.Value -is [pscustomobject]) { Step $c.Value ($i + 1) "$pre$kk." }
    }
  }
  Step $Root 0 ''
}
function Get-KitCfgNum($Root, [string]$Path, $Default) { $m = @(Expand-KitCfgPath $Root $Path | Where-Object Exists)[0]; if ($m) { (Get-KitCfgChild $m.Parent $m.Key).Value } else { $Default } }
# services' RAM of one env (its own list, else defaults): what one more lane costs
function Get-KitLaneGB($Cfg, $Env) {
  $sv = @(@($Env.services) | Where-Object { $_ }); if (-not $sv) { $sv = @(@($Cfg.localEnv.defaults.services) | Where-Object { $_ }) }
  $sum = [double](($sv | ForEach-Object { [double]($_.ramGB ?? 0) } | Measure-Object -Sum).Sum); if ($sum -lt 1) { 6.0 } else { $sum }
}
# the plan: rows {key; current; rec; why}; $Cfg = the config tree (read, never changed)
function Get-KitSizePlan($Cfg, $Machine, [string]$PresetName) {
  $presets = Get-KitSetupPresets; if (-not $PresetName) { $PresetName = Get-KitSetupPresetName $Machine.ramGB }
  $pr = $presets[$PresetName]; if (-not $pr) { throw "preset '$PresetName' unknown (have: $($presets.Keys -join ', '))" }
  $keep = [double]($pr.set.'gate.keepFreeGB' ?? [math]::Max(6.0, 0.15 * $Machine.ramGB)); $avail = [math]::Max(0.0, $Machine.ramGB - $keep)
  $rows = [Collections.Generic.List[object]]::new(); $small = $Machine.freeGB -gt 0 -and $Machine.freeGB -lt 100
  $add = { param($path, $cur, $rec, $why) $rows.Add([pscustomobject]@{ key = $path; current = $cur; rec = $rec; why = $why; sec = $script:KitSizeSec }) }
  foreach ($sec in 'set', 'existing') {
    $script:KitSizeSec = $sec
    foreach ($kv in @(Get-KitProps (Get-KitMember $pr $sec))) {
      $key = $kv.Name; $val = $kv.Value
      $ms = @(Expand-KitCfgPath $Cfg $key); if (-not $ms -and $sec -eq 'set' -and $key -notmatch '\*') { $ms = @([pscustomobject]@{ Path = $key; Exists = $false }) }
      foreach ($m in $ms) {
        $cur = if ($m.Exists) { (Get-KitCfgChild $m.Parent $m.Key).Value } else { $null }; $rec = $val; $why = "preset $PresetName"
        if ($key -eq 'pool.size' -and $small) { $rec = [math]::Min($rec, 3); $why += "; disk $($Machine.freeGB) GB free: 3 slots" }
        if ($key -eq 'pool.warm' -and $small) { $rec = [math]::Min($rec, 1) }
        if ($key -eq 'localEnv.envs.*.lanes.max') {
          $envNode = (Get-KitMember $Cfg.localEnv.envs (($m.Path -split '\.')[2]))
          $nl = [math]::Max(1, @(Get-KitProps $Cfg.localEnv.envs | Where-Object { $_.Value.lanes }).Count); $gb = Get-KitLaneGB $Cfg $envNode
          $cap = [math]::Max(1, [math]::Floor(([double]($pr.laneShare ?? 0.6) * $avail / $nl) / $gb)); if ($cap -lt $rec) { $rec = $cap; $why += "; RAM cap: $([math]::Round($avail,1)) GB x $($pr.laneShare ?? 0.6) / $nl env(s) / $([math]::Round($gb,1)) GB a lane" }
        }
        & $add $m.Path $cur $rec $why
      }
    }
  }
  # phone lanes: swarm.config.json lanes[] (4.5 GB each, devices.phoneGB), only with devices.type android / ios
  $pg = [double](Get-KitCfgNum $Cfg 'devices.phoneGB' 4.5); $pl = [math]::Min([int]($pr.phoneLanes ?? 0), [int][math]::Floor(([double]($pr.phoneShare ?? 0.25) * $avail) / $pg))
  if ("$($Cfg.devices.type)" -notin '', 'none') { $sw = Join-Path $KitConf.Kit 'skills/phoney/swarm.config.json'; $cnt = if (Test-Path -LiteralPath $sw) { try { @((Read-KitText $sw | ConvertFrom-Json).lanes).Count } catch { $null } }
    & $add 'swarm.config.json lanes' $cnt $pl "preset $PresetName; $pg GB a phone; $($pr.phoneNote ?? '')" }
  [pscustomobject]@{ preset = $PresetName; machine = $Machine; keepFreeGB = $keep; note = "$($pr.note)"; rows = @($rows) }
}
function Get-KitSetupLive { if (Get-Command Read-KitJsonFiles -ErrorAction SilentlyContinue) { @(Read-KitJsonFiles (Get-KitPath board) | Where-Object { $_.status -notin 'left', 'crashed' }).Count } else { 0 } }
function Write-KitCfgFile([string]$File, $Cfg) { if (Test-Path -LiteralPath $File) { Copy-Item -LiteralPath $File (Get-KitBakName $File) }; [IO.File]::WriteAllText($File, ($Cfg | ConvertTo-Json -Depth 50)) }
# apply a plan to $Cfg (in memory); live runs: raises only. Returns the lines printed
function Set-KitSizePlan($Cfg, $Plan, [int]$Live) {
  foreach ($r in $Plan.rows | Where-Object { $_.key -notlike 'swarm.config.json*' }) {
    if ($null -ne $r.current -and $r.current -eq $r.rec) { continue }
    if ($Live -and $r.current -is [ValueType] -and $r.rec -lt $r.current) { "kept   $($r.key) = $($r.current) ($Live run(s) live: raise only)"; continue }
    $m = @(Expand-KitCfgPath $Cfg $r.key -Create:($r.sec -eq 'set') | Where-Object { $_.Path -eq $r.key })[0]; if (-not $m) { continue }
    $m.Parent | Add-Member -NotePropertyName $m.Key -NotePropertyValue $r.rec -Force; "set    $($r.key) = $($r.rec)"
  }
}
function Invoke-KitSetupSize([switch]$Apply, [string]$Preset, [string]$Machine, [switch]$Json) {
  $mc = Get-KitSetupMachine $Machine; $file = $KitConf.ConfigFile
  $cfg = if (Test-Path -LiteralPath $file) { Read-KitText $file | ConvertFrom-Json } else { [pscustomobject]@{} }
  $plan = Get-KitSizePlan $cfg $mc $Preset
  if ($Json) { $plan | ConvertTo-Json -Depth 8; return }
  "machine: $($mc.ramGB) GB RAM, $($mc.cores) cores, GPU $(if ($mc.gpu) { $mc.gpu } else { 'none' })$(if ($mc.vramGB) { " ($($mc.vramGB) GB)" }), $($mc.freeGB) GB free disk -> preset $($plan.preset)"
  "$($plan.note)"
  '{0,-40} {1,-10} {2,-10} {3}' -f 'key', 'current', 'recommended', 'why'
  $diff = @($plan.rows | Where-Object { "$($_.current)" -ne "$($_.rec)" -and $_.key -notlike 'models.runOn.*' }); $ro = @($plan.rows | Where-Object { $_.key -like 'models.runOn.*' -and "$($_.current)" -ne "$($_.rec)" })
  foreach ($r in $diff) { '{0,-40} {1,-10} {2,-10} {3}' -f $r.key, "$($r.current)", "$($r.rec)", $r.why }
  if ($ro) { '{0,-40} {1,-10} {2,-10} {3}' -f 'models.runOn.*', "$($ro.Count) differ", "$($ro[0].rec)", $ro[0].why }
  "$(@($plan.rows).Count - $diff.Count - $ro.Count) key(s) already match"
  if (-not $Apply) { "dry run: add -Apply to write $file (backup next to it)"; return }
  $live = Get-KitSetupLive; $out = @(Set-KitSizePlan $cfg $plan $live); $out
  if ($out -match '^set ') { Write-KitCfgFile $file $cfg }
  $row = $plan.rows | Where-Object { $_.key -like 'swarm.config.json*' }; $sw = Join-Path $KitConf.Kit 'skills/phoney/swarm.config.json'
  if ($row -and $row.current -gt $row.rec -and (Test-Path -LiteralPath $sw)) {
    if ($live) { "skip   swarm.config.json lanes $($row.current) -> $($row.rec): runs are live (lower it once none runs)" }   # 2026-12-02: a silent skip
    else { $s = Read-KitText $sw | ConvertFrom-Json; $s.lanes = @($s.lanes | Select-Object -First ([int]$row.rec)); Write-KitCfgFile $sw $s; "set    swarm.config.json lanes = $($row.rec)" } }
  if ($out -match '^set ') { "written: $file" } else { "unchanged: $file" }
}

# ---- check: layers 0-8 (SETUP.md); MISSING counts in the exit code, WARN (optional / manual to do) and MANUAL do not
$script:KitSetupLayers = [ordered]@{ 0 = 'local files'; 1 = 'base tools'; 2 = 'CLIs and logins'; 3 = 'Claude Code wiring'; 4 = 'repos and toolchains'; 5 = 'local env'; 6 = 'phones'; 7 = 'optional services'; 8 = 'verify' }
function Invoke-KitSetupProbe([string]$Command, [int]$Sec = 20) {
  $pi = [Diagnostics.ProcessStartInfo]::new((Get-Process -Id $PID).Path); foreach ($a in '-NoProfile', '-Command', $Command) { $pi.ArgumentList.Add($a) }
  $pi.RedirectStandardOutput = $true; $pi.RedirectStandardError = $true; $pi.UseShellExecute = $false
  $p = [Diagnostics.Process]::Start($pi); $o = $p.StandardOutput.ReadToEndAsync(); $null = $p.StandardError.ReadToEndAsync()
  if (-not $p.WaitForExit($Sec * 1000)) { try { $p.Kill($true) } catch { }; return [pscustomobject]@{ code = 124; out = '' } }
  [pscustomobject]@{ code = $p.ExitCode; out = "$($o.GetAwaiter().GetResult())" }
}
# the main clone: local files live there, not in a kit worktree
function Get-KitSetupRoot { $gd = "$(git -C $KitConf.Kit rev-parse --path-format=absolute --git-dir 2>$null)".Trim(); $cd = "$(git -C $KitConf.Kit rev-parse --path-format=absolute --git-common-dir 2>$null)".Trim(); $global:LASTEXITCODE = 0; if ($gd -and $cd -and $gd -ne $cd) { Split-Path $cd } else { $KitConf.Kit } }   # a non-repo test kit: git's 128 must not become the verb's exit code
function Get-KitSetupItems([int[]]$Layer, [switch]$Quick) {
  $items = [Collections.Generic.List[object]]::new(); $kit = Get-KitSetupRoot
  $cfg = if (Test-Path -LiteralPath $KitConf.ConfigFile) { try { Read-KitText $KitConf.ConfigFile | ConvertFrom-Json } catch { $null } }
  $orgCfg = Read-KitOrgConfig $KitConf.OrgDir; if ($cfg -and $orgCfg) { $cfg = Merge-KitConfig $orgCfg $cfg }   # repos, git host: the org layer's
  $add = { param([int]$l, $id, $st, $what, $fix) if (-not $Layer -or $l -in $Layer) { $items.Add([pscustomobject]@{ layer = $l; id = $id; status = $st; what = $what; fix = "$fix" }) } }
  $has = { param($n) [bool](Get-Command $n -ErrorAction SilentlyContinue) }
  $inst = if ($IsWindows) { 'winget install' } elseif ($IsMacOS) { 'brew install' } else { 'apt install' }
  # L0 local files: not in git; restore-local brings them back
  $rest = 'restore-local -In <backup>, or setup -WriteLocal for a stub'
  & $add 0 'L0.config' $(if ($cfg) { 'PASS' } else { 'MISSING' }) 'skills/crafty/kit.local.json' "bossy.ps1 $rest"
  $ex = try { Read-KitText (Join-Path $kit 'skills/crafty/kit.example.json') | ConvertFrom-Json } catch { $null }
  foreach ($lf in @(Get-KitProps $ex.localFiles | Where-Object { $_.Name -notlike '_*' })) { & $add 0 'L0.localfile' $(if (Test-Path -LiteralPath (Join-Path $kit $lf.Name)) { 'PASS' } else { 'MISSING' }) $lf.Name "bossy.ps1 $rest; logins are per person, never copied" }
  $ol = if (Get-Command Get-KitOrgLayer -ErrorAction SilentlyContinue) { Get-KitOrgLayer } else { [pscustomobject]@{ state = 'none'; repo = '' } }   # adapters/kit-admin.ps1
  & $add 0 'L0.org' $(if ($ol.state -eq 'ok') { 'PASS' } elseif ($ol.state -eq 'none') { 'WARN' } else { 'MISSING' }) "org layer ($($ol.state)$(if ($ol.repo) { ": $($ol.repo)" }))" 'bossy.ps1 setup (clones / pulls it; SETUP.md "Org layer")'
  & $add 0 'L0.rules' $(if (@(Get-ChildItem (Join-Path $kit 'rules') -Filter '*.local.md' -ErrorAction SilentlyContinue).Count -or (Test-Path -LiteralPath (Join-Path $kit 'rules/org'))) { 'PASS' } else { 'WARN' }) 'rules/org (org layer) or rules/*.local.md (personal, standing rules)' "bossy.ps1 setup, or $rest"
  $lo = @($cfg.localOnly | Where-Object { $_ -and -not (Test-Path -LiteralPath (Join-Path $kit $_)) })
  & $add 0 'L0.localOnly' $(if ($lo) { 'WARN' } else { 'PASS' }) "localOnly paths$(if ($lo) { ' missing: ' + ($lo -join ', ') })" "bossy.ps1 $rest"
  & $add 0 'L0.state' $(if (Test-Path -LiteralPath (Join-Path $kit '.state/learning.jsonl')) { 'PASS' } else { 'WARN' }) '.state (lessons, decisions, outcomes, params)' "bossy.ps1 $rest; a new machine starts empty"
  # L1 base tools
  & $add 1 'L1.git' $(if (& $has git) { 'PASS' } else { 'MISSING' }) 'git' "$inst Git.Git"
  & $add 1 'L1.pwsh' $(if ($PSVersionTable.PSVersion.Major -ge 7) { 'PASS' } else { 'MISSING' }) "pwsh 7 (running $($PSVersionTable.PSVersion))" "$inst Microsoft.PowerShell"
  $py = Get-Python; $pv = if (-not $Quick -and (& $has $py)) { "$(& $py -X utf8 -c 'import sys; print(sys.version_info[0] * 100 + sys.version_info[1])' 2>$null | Select-Object -Last 1)".Trim() } else { '' }
  & $add 1 'L1.python' $(if ($Quick) { if (& $has $py) { 'PASS' } else { 'MISSING' } } elseif ($pv -match '^\d+$' -and [int]$pv -ge 308) { 'PASS' } else { 'MISSING' }) 'Python 3.8+ (a real python.exe first on PATH, not the Store stub or a .bat shim)' "$inst Python.Python.3.12 (pyenv-win: pyenv install 3.12; pyenv global 3.12)"
  $nv = if (-not $Quick -and (& $has node)) { "$(& node -v 2>$null)" -replace '^v(\d+).*', '$1' } else { '' }
  & $add 1 'L1.node' $(if ($Quick) { if (& $has node) { 'PASS' } else { 'MISSING' } } elseif ($nv -match '^\d+$' -and [int]$nv -ge 18) { 'PASS' } else { 'MISSING' }) 'Node 18+' "$inst OpenJS.NodeJS.LTS (or nvm install lts)"
  & $add 1 'L1.claude' $(if (& $has claude) { 'PASS' } else { 'WARN' }) 'Claude Code CLI (claude)' 'npm i -g @anthropic-ai/claude-code, or the desktop app'
  & $add 1 'L1.ffmpeg' $(if (& $has ffmpeg) { 'PASS' } else { 'WARN' }) 'ffmpeg (optional: evidence videos, pokey media)' "$inst Gyan.FFmpeg"
  & $add 1 'L1.jq' $(if (& $has jq) { 'PASS' } else { 'WARN' }) 'jq (optional)' "$inst jqlang.jq"
  # L2 CLIs: the git host's CLI + its login; setup.checks adds the org's (tracker, gws, aws, ...)
  foreach ($hx in @($script:KitHostCli[$script:HostType] | Where-Object { $_.exe })) {
    if ($Layer -and 2 -notin $Layer) { break }
    $ok = & $has $hx.exe; & $add 2 'L2.host' $(if ($ok) { 'PASS' } else { 'MISSING' }) "$($hx.exe) (git host CLI)" "$inst $($hx.exe)"
    if ($ok -and -not $Quick) { $r = Invoke-KitSetupProbe "$($hx.exe) auth status" 20; & $add 2 'L2.hostauth' $(if ($r.code -eq 0) { 'PASS' } else { 'MISSING' }) "$($hx.exe) logged in" "MANUAL log in: $($hx.exe) auth login" }
  }
  foreach ($c in @(Get-KitCfgList $cfg 'setup.checks')) {
    $l = [int]($c.layer ?? 2); if ($Layer -and $l -notin $Layer) { continue }
    $ok = if ($c.name) { & $has $c.name } else { $true }; $st = if ($ok) { 'PASS' } elseif ($c.optional) { 'WARN' } else { 'MISSING' }
    if ($ok -and $c.verify -and -not $Quick) { $r = Invoke-KitSetupProbe "$($c.verify)" 30; if ($r.code -ne 0) { $st = if ($c.optional) { 'WARN' } else { 'MISSING' } } }
    & $add $l "L$l.$($c.name ?? $c.what)" $st "$($c.what ?? $c.name)" "$($c.fix)"
  }
  # L3 Claude Code wiring
  & $add 3 'L3.hooks' $(if ((git -C $kit config core.hooksPath 2>$null) -eq '.githooks') { 'PASS' } else { 'MISSING' }) 'git hooks (core.hooksPath .githooks)' 'pwsh -File skills/bossy/bossy.ps1 setup'
  $sj = try { Read-KitText (Join-Path $kit 'settings.json') | ConvertFrom-Json } catch { $null }
  & $add 3 'L3.settings' $(if ($sj.hooks.PreToolUse -and $sj.hooks.SessionStart) { 'PASS' } else { 'MISSING' }) 'settings.json hooks (PreToolUse guard, SessionStart health)' 'git -C <kit> checkout settings.json'
  & $add 3 'L3.allow' $(if (Test-Path -LiteralPath (Join-Path $kit 'settings.local.json')) { 'PASS' } else { 'WARN' }) 'settings.local.json (allow-list, memory flag)' 'bossy.ps1 setup'
  $mcpFiles = @((Join-Path (Split-Path $kit) '.mcp.json'), (Join-Path $HOME '.claude.json'), (Join-Path $HOME '.claude/settings.json'), (Join-Path $kit '.mcp.json'))
  $mcpHave = @($mcpFiles | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { try { $mj = Read-KitText $_ | ConvertFrom-Json; @($mj.mcpServers) + @(Get-KitProps $mj.projects | ForEach-Object { $_.Value.mcpServers }) | Where-Object { $_ } | Get-KitProps | ForEach-Object Name } catch { } })
  foreach ($mn in @(Get-KitCfgList $cfg 'setup.mcp')) { & $add 3 "L3.mcp" $(if ("$mn" -in $mcpHave) { 'PASS' } else { 'MISSING' }) "MCP server $mn" "claude mcp add $mn ... (the org's setup note); its config file is local" }
  # L4 repos and toolchains
  foreach ($r in @($cfg.repos | Where-Object { $_.name })) {
    $ok = $r.checkout -and (Test-Path -LiteralPath (Join-Path "$($r.checkout)" '.git'))
    & $add 4 'L4.repo' $(if ($ok) { 'PASS' } else { 'MISSING' }) "repo $($r.name) at $($r.checkout)" "git clone <$($cfg.gitHost ?? 'host')>/$($cfg.gitHostGroup ?? '<group>')/$($r.name) $($r.checkout)"
  }
  $pk = Join-Path $kit 'skills/pokey'; $nm = Join-Path $pk 'node_modules'; $pl = Join-Path $pk 'package-lock.json'; $pi = Join-Path $nm '.package-lock.json'
  $pst = if (-not (Test-Path -LiteralPath $nm)) { 'MISSING' } elseif ((Test-Path -LiteralPath $pl) -and (Test-Path -LiteralPath $pi) -and (Get-Item -LiteralPath $pl).LastWriteTime -gt (Get-Item -LiteralPath $pi).LastWriteTime) { 'MISSING' } else { 'PASS' }
  & $add 4 'L4.pokey' $pst 'skills/pokey node_modules (browser tests; package-lock.json newer = packages added since the install)' 'npm ci --prefix skills/pokey'
  # L5 local env: runtimes up, sizing, browser policy, cache flush task
  $envs = $cfg.localEnv.envs
  if ($envs -and (-not $Layer -or 5 -in $Layer)) {
    foreach ($rt in @(Get-KitProps $cfg.runtimes | Where-Object { $_.Name -notlike '_*' -and $_.Value.isUp })) {
      $up = if ($Quick) { $null } else { (Invoke-KitSetupProbe "$($rt.Value.isUp)" 20) }; $isUp = $up -and $up.code -eq 0 -and "$($up.out)".Trim()
      # needsOwnerClickIf (a probe: exit 0 + output = a person is needed) narrows needsOwnerClick to when the start really waits on one
      $click = $rt.Value.needsOwnerClick -and -not $isUp -and -not $Quick -and $(if ($rt.Value.needsOwnerClickIf) { $cp = Invoke-KitSetupProbe "$($rt.Value.needsOwnerClickIf)" 20; $cp.code -eq 124 -or ($cp.code -eq 0 -and "$($cp.out)".Trim()) } else { $true })
      & $add 5 "L5.runtime" $(if ($Quick -or $isUp) { 'PASS' } else { 'WARN' }) "runtime $($rt.Name) running (started on lease)" $(if ($click) { "MANUAL start $($rt.Name): $(if ($rt.Value.needsOwnerClick -is [string]) { $rt.Value.needsOwnerClick } else { 'an owner click, e.g. UAC' })" } else { "none: a lease starts $($rt.Name) (runtimes.$($rt.Name).up, no click needed)" })
    }
    $mc = Get-KitSetupMachine; $plan = Get-KitSizePlan $cfg $mc; $over = @($plan.rows | Where-Object { $null -ne $_.current -and $_.current -is [ValueType] -and $_.current -gt $_.rec -and $_.key -match 'lanes|pool.size|parallel' })
    & $add 5 'L5.size' $(if ($over) { 'WARN' } else { 'PASS' }) "counts fit $($mc.ramGB) GB RAM (preset $($plan.preset))$(if ($over) { ': over: ' + (($over | ForEach-Object { "$($_.key) $($_.current) > $($_.rec)" }) -join ', ') })" 'bossy.ps1 setup -Size -Apply'
    if ($IsWindows -and $cfg.browsers.chromePolicies) { $bp = @(Get-KitProps $cfg.browsers.chromePolicies | Where-Object { Test-Path -LiteralPath "HKCU:\Software\Policies\$($_.Name -replace '/', '\')" }).Count; & $add 5 'L5.browser' $(if ($bp) { 'PASS' } else { 'WARN' }) 'browser policies (HKCU)' 'bossy.ps1 setup -BrowserPolicy' }
    if ($IsWindows -and "$($cfg.gate.cacheFlush)" -match '(?i)(?:-TaskName\s+|Start-ScheduledTask\s+)[''"]?(\w+)') { $tn = $Matches[1]; & $add 5 'L5.cacheTask' $(if (Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue) { 'PASS' } else { 'WARN' }) "scheduled task $tn (gate.cacheFlush)" 'register it from the org setup note (needs admin)' }
    $sf = Join-Path $kit '.state/setup-services.json'
    if (Test-Path -LiteralPath $sf) {
      $rec = try { Read-KitText $sf | ConvertFrom-Json } catch { $null }; $lp = if ($Quick) { @() } else { @((Get-KitServiceFound '').ports) }
      foreach ($r in @($rec.rows | Where-Object { $_.decision -in 'reuse', 'running' })) { & $add 5 'L5.service' $(if ($Quick -or [int]$r.port -in $lp) { 'PASS' } else { 'WARN' }) "$($r.service) ($($r.kind)) $($r.decision) on :$($r.port) still listening" 'bossy.ps1 setup -Services -Apply (re-detect)' }
    } else { & $add 5 'L5.services' 'WARN' 'services not inventoried (MySQL, search, cache, queue: reuse or container)' 'bossy.ps1 setup -Services -Apply' }
    & $add 5 'L5.env' 'MANUAL' 'lane services, tenant restore (~1 GB per lane, once), masking' 'envy.ps1 up -Services <svc> then envy.ps1 doctor; restore: envy.ps1 restore -Mark <n> (db.md)'
  }
  # L6 phones
  if ("$($cfg.devices.type)" -notin '', 'none' -and (-not $Layer -or 6 -in $Layer)) {
    if ("$($cfg.devices.type)" -ne 'android') { & $add 6 'L6.sdk' 'MANUAL' "devices.type $($cfg.devices.type): its toolchain (Xcode simulators) is checked by hand" 'xcrun simctl list devices' }
    else {
    $adb = (& $has adb) -or ($env:ANDROID_HOME -and (Test-Path (Join-Path $env:ANDROID_HOME 'platform-tools')))
    & $add 6 'L6.sdk' $(if ($adb) { 'PASS' } else { 'MISSING' }) 'Android SDK platform-tools (adb) + emulator' 'install Android Studio or cmdline-tools; set ANDROID_HOME'
    & $add 6 'L6.swarm' $(if (Test-Path -LiteralPath (Join-Path $kit 'skills/phoney/swarm.config.json')) { 'PASS' } else { 'MISSING' }) 'skills/phoney/swarm.config.json' "bossy.ps1 $rest"
    $avd = $env:ANDROID_AVD_HOME ?? (Join-Path $HOME '.android/avd'); & $add 6 'L6.avd' $(if (@(Get-ChildItem $avd -Filter '*.ini' -ErrorAction SilentlyContinue).Count) { 'PASS' } else { 'WARN' }) "virtual devices from devices.avd" 'phoney.ps1 avd create'
    }
  }
  # L7 optional services
  foreach ($u in @(@('media.stt.baseUrl', 'speech-to-text server'), @('models.local.baseUrl', 'local model server'))) {
    $url = Get-KitCfgNum $cfg $u[0] ''; if (-not $url -or $Quick -or ($Layer -and 7 -notin $Layer)) { continue }
    $swp = [Diagnostics.Stopwatch]::StartNew(); $up = try { $null = Invoke-WebRequest -Uri "$url" -TimeoutSec (Get-KitParam 'setup.httpProbeSec') -SkipHttpErrorCheck; $true } catch { $false }; Add-KitParamElapsed 'setup.httpProbeSec' $swp -Failed:(-not $up)
& $add 7 'L7.service' $(if ($up) { 'PASS' } else { 'WARN' }) "$($u[1]) answers ($($u[0]))" 'start it (optional; off on small machines, SETUP.md "Presets")'
  }
  # L8 verify: run by hand
  & $add 8 'L8.tests' 'MANUAL' 'kit tests, lint, parity' 'bossy.ps1 supervise -AutoFix while idle (runs the essential kit tests once); python -X utf8 skills/bossy/kitbag.py lint; python -X utf8 skills/bossy/kitbag.py parity'
  & $add 8 'L8.heartbeat' 'MANUAL' 'heartbeat: one recurring durable session cron (bossy E1)' 'bossy.ps1 health prints the CronCreate call'
  $items.ToArray()
}
function Get-KitCfgList($Cfg, [string]$Path) { $m = @(Expand-KitCfgPath $Cfg $Path | Where-Object Exists)[0]; if ($m) { @((Get-KitCfgChild $m.Parent $m.Key).Value) | Where-Object { $_ } } }
function Invoke-KitSetupCheck([string]$Layer, [switch]$Quick, [switch]$Json) {
  $ls = @($Layer -split ',' | Where-Object { $_ -match '^\d$' } | ForEach-Object { [int]$_ }); $items = @(Get-KitSetupItems $ls -Quick:$Quick)
  $miss = @($items | Where-Object status -eq 'MISSING').Count; $warn = @($items | Where-Object status -eq 'WARN').Count
  if ($Json) { $items | ConvertTo-Json -Depth 4; return $miss }
  foreach ($g in $items | Group-Object layer) {
    "-- layer $($g.Name): $($script:KitSetupLayers[[int]$g.Name])"
    foreach ($i in $g.Group) { "{0,-7} {1,-14} {2}{3}" -f $i.status, $i.id, $i.what, $(if ($i.status -ne 'PASS' -and $i.fix) { "  -> $($i.fix)" }) }
  }
  "setup -Check: $miss missing, $warn warn (MANUAL rows are steps for a person; nothing was installed or logged in)"; $miss
}
# health: one line, no network, no probes
function Get-KitHealthLinesSetup {
  try { $m = @(Get-KitSetupItems @(0, 1, 3, 4) -Quick | Where-Object status -eq 'MISSING') } catch { return }
  if ($m.Count) { "setup: $($m.Count) missing ($((@($m | ForEach-Object { $_.what -replace ' .*', '' }) | Select-Object -First 5) -join ', ')): bossy.ps1 setup -Check" }
}

# ---- services: what the lanes expect (localEnv services) vs what this machine already runs; reuse / docker / conflict, never touching a user's service
$script:KitSvcKinds = [ordered]@{ mysql = '(?i)mysql|maria|\bdb\b'; elastic = '(?i)elastic|opensearch|\bes\b'; redis = '(?i)redis|valkey'; queue = '(?i)rabbit|kafka|activemq|\bmq\b'; mail = '(?i)mail|smtp' }
$script:KitSvcPorts = @{ mysql = 3306; elastic = 9200; redis = 6379; queue = 5672; mail = 1025 }
$script:KitSvcWin = @{ mysql = '(?i)mysql|maria'; elastic = '(?i)elastic|opensearch'; redis = '(?i)redis|redis-|memurai'; queue = '(?i)rabbit|kafka'; mail = '(?i)mail' }
# the program a start command runs ("C:/x y/mysqld.exe" --opt, or bin/opensearch.bat -E..)
function Get-KitSvcExe($S) { $c = "$(Get-KitMember $S 'start')".Trim(); if ($c -match '^"([^"]+)"') { $Matches[1] } elseif ($c -match '^(\S+)') { $Matches[1] } }
# kind by service name, else by its program (a service called "search" that starts opensearch)
function Get-KitSvcKind($S) { foreach ($t in "$(Get-KitMember $S 'name')", "$(Get-KitSvcExe $S)".Split([char[]]"\/")[-1]) { if ($t) { $k = @($script:KitSvcKinds.Keys | Where-Object { $t -match $script:KitSvcKinds[$_] })[0]; if ($k) { return $k } } } }
function Get-KitServiceWant($Cfg) {
  $seen = @{}; $envs = $Cfg.localEnv.envs
  foreach ($e in @(Get-KitProps $envs | Where-Object { $_.Name -notlike '_*' })) {
    $sv = @(@($e.Value.services) | Where-Object { $_ }); if (-not $sv) { $sv = @(@($Cfg.localEnv.defaults.services) | Where-Object { $_ }) }
    $dbp = $e.Value.db.port ?? $Cfg.localEnv.defaults.db.port
    foreach ($x in $sv) {
      $kind = Get-KitSvcKind $x; if (-not $kind) { continue }
      $port = if ("$($x.port)" -match '^\d+$') { [int]$x.port } elseif ($kind -eq 'mysql' -and "$dbp" -match '^\d+$') { [int]$dbp } else { $null }
      $k = "$($e.Name)/$($x.name)"; if (-not $seen[$k]) { $seen[$k] = [pscustomobject]@{ env = $e.Name; service = "$($x.name)"; kind = $kind; port = $port; external = [bool]$x.external; managed = ([bool]$x.start -and -not $x.external); ramGB = [double]($x.ramGB ?? 0); version = "$($x.version)"; exe = "$(Get-KitSvcExe $x)" } }
    }
  }
  @($seen.Values)
}
# the version a server announces on its port, no login: MySQL / MariaDB greeting packet, Elasticsearch / OpenSearch root JSON, Redis INFO ("" when it wants credentials or is another program)
function Get-KitPortVersion([string]$Kind, [int]$Port) {
  try {
    if ($Kind -eq 'elastic') { return "$((Invoke-RestMethod "http://127.0.0.1:$Port" -TimeoutSec (Get-KitParam 'setup.httpProbeSec')).version.number)" }
    if ($Kind -notin 'mysql', 'redis') { return '' }
    $tc = [Net.Sockets.TcpClient]::new(); try {
      if (-not $tc.ConnectAsync('127.0.0.1', $Port).Wait(2000)) { return '' }
      $st = $tc.GetStream(); $st.ReadTimeout = 2000; $buf = [byte[]]::new(256)
      if ($Kind -eq 'redis') { $q = [Text.Encoding]::ASCII.GetBytes("INFO server`r`n"); $st.Write($q, 0, $q.Length) }
      $n = $st.Read($buf, 0, 256); $t = [Text.Encoding]::ASCII.GetString($buf, 0, $n)
      if ($Kind -eq 'redis') { return "$([regex]::Match($t, 'redis_version:(\S+)').Groups[1].Value)" }
      if ($n -gt 5 -and $buf[4] -eq 10) { $e = [Array]::IndexOf($buf, [byte]0, 5); if ($e -gt 5) { return ([Text.Encoding]::ASCII.GetString($buf, 5, $e - 5) -replace '^5\.5\.5-', '') } }   # protocol 10: version string up to the first NUL
    } finally { $tc.Dispose() }
  } catch { }
  ''
}
function Get-KitServiceFound([string]$Fixture, $Want) {
  if ($Fixture) { $f = $Fixture | ConvertFrom-Json; return [pscustomobject]@{ ports = @($f.ports | ForEach-Object { [int]$_ }); services = @($f.services); docker = @($f.docker); dockerUp = ($null -eq $f.dockerUp -or [bool]$f.dockerUp); wsl = @($f.wsl); versions = $f.versions; procs = $f.procs; paths = $f.paths } }
  $ports = @(); $svc = @(); $dk = @(); $wsl = @(); $ver = [ordered]@{}; $procs = [ordered]@{}; $paths = [ordered]@{}; $dkUp = $false
  if ($IsWindows) {
    foreach ($ln in @(& netstat -ano -p tcp 2>$null)) { if ($ln -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)') { $pt = [int]$Matches[1]; if ($pt -notin $ports) { $ports += $pt; $pr = Get-Process -Id ([int]$Matches[2]) -ErrorAction SilentlyContinue; $procs["$pt"] = "$($pr.ProcessName)"; $paths["$pt"] = "$(try { $pr.Path } catch { })" } } }; $global:LASTEXITCODE = 0
    $ports = @($ports | Sort-Object)
    $svc = @(Get-Service -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Running' -and $_.Name -match '(?i)mysql|maria|redis|redis-|memurai|elastic|opensearch|rabbit|kafka' } | ForEach-Object Name)
  } elseif (Get-Command ss -ErrorAction SilentlyContinue) { $ports = @(& ss -ltn 2>$null | ForEach-Object { if ($_ -match ':(\d+)\s') { [int]$Matches[1] } } | Sort-Object -Unique) }
  if (Get-Command docker -ErrorAction SilentlyContinue) {
    $r = Invoke-KitSetupProbe "docker ps --format '{{.Names}}|{{.Image}}|{{.Ports}}'" 8; $dkUp = ($r.code -eq 0)
    if ($dkUp) { $dk = @($r.out -split "`n" | Where-Object { $_ -match '\|' } | ForEach-Object { $p = $_.Trim() -split '\|'; [pscustomobject]@{ name = $p[0]; image = $p[1]; ports = @([regex]::Matches($p[2], ':(\d+)->') | ForEach-Object { [int]$_.Groups[1].Value }) } }) }
  } else { $dkUp = $null }
  if ($IsWindows -and (Get-Command wsl -ErrorAction SilentlyContinue)) { $r = Invoke-KitSetupProbe 'wsl -l -q' 6; if ($r.code -eq 0) { $wsl = @(($r.out -replace "`0") -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ }) } }
  # each wanted port (and the kind's default) that listens: its version, keyed kind:port, the default port's also by kind
  foreach ($p in @(@($Want | Where-Object { $_ } | ForEach-Object { [pscustomobject]@{ kind = $_.kind; port = [int]($_.port ?? $script:KitSvcPorts[$_.kind]) } }) + @(if ($Want) { $script:KitSvcPorts.Keys | ForEach-Object { [pscustomobject]@{ kind = $_; port = $script:KitSvcPorts[$_] } } }) | Where-Object { $_.port -in $ports })) {
    if ($ver["$($p.kind):$($p.port)"]) { continue }; $v = Get-KitPortVersion $p.kind $p.port
    if ($v) { $ver["$($p.kind):$($p.port)"] = $v; if ($p.port -eq $script:KitSvcPorts[$p.kind]) { $ver[$p.kind] = $v } }
  }
  [pscustomobject]@{ ports = $ports; services = $svc; docker = $dk; dockerUp = $dkUp; wsl = $wsl; versions = $ver; procs = $procs; paths = $paths }
}
# one row per wanted service: reuse (a running one of that kind), docker (none, or a version the lane cannot use), conflict (its port is taken by another program: shifted), running / kit (the lane's own, managed)
function Get-KitServicePlan($Cfg, $Found, [double]$RamGB) {
  $used = [Collections.Generic.HashSet[int]]::new([int[]]@($Found.ports)); $rows = @(); $want = @(Get-KitServiceWant $Cfg); $lanePorts = @($want | Where-Object port | ForEach-Object port) + @($script:KitSvcPorts.Values)   # a shifted port avoids the ports the lanes use
  foreach ($w in $want) {
    $def = $w.port ?? $script:KitSvcPorts[$w.kind]; $rx = $script:KitSvcKinds[$w.kind]
    $dockerHit = @($Found.docker | Where-Object { "$($_.image)$($_.name)" -match $rx } | Select-Object -First 1)[0]
    $winHit = @($Found.services | Where-Object { $_ -match $script:KitSvcWin[$w.kind] } | Select-Object -First 1)[0]; $wslHit = @($Found.wsl | Where-Object { $_ -match $rx } | Select-Object -First 1)[0]
    $ver = Get-KitMember $Found.versions "$($w.kind):$def"; if (-not $ver) { $ver = Get-KitMember $Found.versions $w.kind }
    $where = if ($winHit) { "windows service $winHit" } elseif ($dockerHit) { "docker $($dockerHit.name)" } elseif ($wslHit) { "wsl $wslHit" } elseif ($ver) { 'a local process' }
    $badVer = $w.version -and $ver -and "$ver" -notmatch "^$([regex]::Escape(($w.version -split '\.')[0]))"
    $own = "$(Get-KitMember $Found.procs "$def")"; $same = $own -and $own -match $script:KitSvcWin[$w.kind]
    # the lane's own instance: the listener runs from the folder its start command's program lives in (opensearch.bat starts a bundled java)
    $lp = "$(Get-KitMember $Found.paths "$def")" -replace '\\', '/'; $ld = if ($w.exe -match '[\\/].*[\\/]') { (Split-Path (Split-Path ($w.exe -replace '\\', '/'))) -replace '\\', '/' }; if ($ld -and $lp -and $lp.StartsWith($ld, [StringComparison]::OrdinalIgnoreCase)) { $same = $true }
    $dec = 'docker'; $port = $def; $why = "none found: the kit's container ($($w.ramGB) GB)"
    if ($w.managed) {
      if ($def -notin $used) { $dec = 'kit'; $why = 'the kit starts it from its own start command on lease: no container' }
      elseif ($same -or $where) { $dec = 'running'; $why = "an instance of it already listens on :$def ($(if ($own) { $own } else { $where }))" }
      else { $dec = 'conflict'; $port = @(($def + 1)..($def + 50) | Where-Object { $_ -notin $used -and $_ -notin $lanePorts })[0]; $why = ":$def is taken by $(if ($own) { $own } else { 'another program' }): the lane's services[].port becomes :$port"; $null = $used.Add($port) }
      $rows += [pscustomobject]@{ env = $w.env; service = $w.service; kind = $w.kind; want = $def; decision = $dec; host = '127.0.0.1'; port = $port; why = $why }; continue
    }
    if ($where -and $badVer) { $why = "$where v$ver, lane expects $($w.version): the kit's container instead" }
    elseif ($where -and $def -in $used) { $dec = 'reuse'; $why = "$where on :$def$(if ($ver) { " v$ver" } else { ', version unread' })" }
    elseif ($where) {
      $dec = 'reuse'; $dp = @($dockerHit.ports)[0]; if ($dp) { $port = $dp; $why = "$where, published on :$dp (the lane's services[].port becomes :$dp)" } else { $why = "$where, but not on :$def (its port is not readable: set the lane's services[].port)" }
    }
    elseif ($def -in $used) { $dec = 'conflict'; $port = @(($def + 1)..($def + 50) | Where-Object { $_ -notin $used -and $_ -notin $lanePorts })[0]; $why = ":$def is taken by another program: the lane's services[].port becomes :$port"; $null = $used.Add($port) }
    if ($dec -eq 'docker' -and $RamGB -lt 28) { $why += ' [low RAM: a native install of the right version saves the container]' }
    if ($dec -eq 'docker' -and $Found.dockerUp -eq $false) { $why += ' [docker is installed but its daemon is not running: start Docker Desktop first]' } elseif ($dec -eq 'docker' -and $null -eq $Found.dockerUp) { $why += ' [docker is not installed]' }
    $rows += [pscustomobject]@{ env = $w.env; service = $w.service; kind = $w.kind; want = $def; decision = $dec; host = '127.0.0.1'; port = $port; why = $why }
  }
  $rows
}
# the chosen host and port into the lanes' config (only where they differ): a service's port, a MySQL one's db.host / db.port; reuse, docker and shifted rows (running / kit rows are the lane's own)
function Set-KitServiceCfg($Cfg, $Rows) {
  foreach ($r in @($Rows | Where-Object { ($_.decision -in 'reuse', 'conflict', 'docker') -and $_.port })) {
    $en = Get-KitMember $Cfg.localEnv.envs $r.env; if (-not $en) { continue }
    $sv = @(@($en.services) | Where-Object { $_ -and $_.name -eq $r.service })[0]
    if (-not $sv) {   # a lane on the shared defaults gets its own copy: never write the shared entry
      if (-not @(@($Cfg.localEnv.defaults.services) | Where-Object { $_ -and $_.name -eq $r.service }).Count) { continue }
      $en | Add-Member -NotePropertyName services -NotePropertyValue @(@($Cfg.localEnv.defaults.services) | ForEach-Object { $_ | ConvertTo-Json -Depth 20 | ConvertFrom-Json }) -Force; $sv = @($en.services | Where-Object name -eq $r.service)[0] }
    if ("$($sv.port)" -ne "$($r.port)") { $sv | Add-Member -NotePropertyName port -NotePropertyValue ([int]$r.port) -Force; "set    localEnv.envs.$($r.env).services[$($r.service)].port = $($r.port)" }
    if ($r.kind -ne 'mysql') { continue }
    if (-not $en.db) { $en | Add-Member -NotePropertyName db -NotePropertyValue ([pscustomobject]@{}) -Force }
    foreach ($kv in @(@('host', $r.host), @('port', [int]$r.port))) { $cur = Get-KitMember $en.db $kv[0]; if (-not $cur) { $cur = Get-KitMember $Cfg.localEnv.defaults.db $kv[0] }; if ("$cur" -ne "$($kv[1])") { $en.db | Add-Member -NotePropertyName $kv[0] -NotePropertyValue $kv[1] -Force; "set    localEnv.envs.$($r.env).db.$($kv[0]) = $($kv[1])" } }
  }
}
function Invoke-KitSetupServices([switch]$Apply, [string]$Detect, [switch]$Json) {
  $cfg = try { Read-KitText $KitConf.ConfigFile | ConvertFrom-Json } catch { $null }; $mc = Get-KitSetupMachine; $rows = @(Get-KitServicePlan $cfg (Get-KitServiceFound $Detect @(Get-KitServiceWant $cfg)) $mc.ramGB)
  if ($Json) { $rows | ConvertTo-Json -Depth 4; return }
  if (-not $rows) { 'no localEnv services in kit.local.json'; return }
  '{0,-10} {1,-18} {2,-8} {3,-5} {4,-9} {5}' -f 'env', 'service', 'kind', 'want', 'decision', 'why'
  foreach ($r in $rows) { '{0,-10} {1,-18} {2,-8} {3,-5} {4,-9} {5}' -f $r.env, $r.service, $r.kind, $r.want, $r.decision, $r.why }
  'never stopped, reconfigured or written: your own services and data; a lane writes only its own new schema'
  if (-not $Apply) { 'dry run: add -Apply to write the chosen ports into the lane config (backup next to it) and check them with envy.ps1 doctor'; return }
  $f = Join-Path (Get-KitSetupRoot) '.state/setup-services.json'; New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null; [IO.File]::WriteAllText($f, (@{ at = (Get-Date).ToString('s'); rows = $rows } | ConvertTo-Json -Depth 5)); "recorded: $f (setup -Check flags a reused service that moved or went)"
  $out = @(Set-KitServiceCfg $cfg $rows); $out
  if (-not $out) { 'lane config already holds these hosts and ports'; return }
  Write-KitCfgFile $KitConf.ConfigFile $cfg; "written: $($KitConf.ConfigFile)"
  # envy must accept them: a port FAIL (a clash with another lane) puts the old file back
  $bad = @(foreach ($en in @($out | ForEach-Object { if ($_ -match 'envs\.([^.]+)\.') { $Matches[1] } } | Select-Object -Unique)) {
    $r = Invoke-KitSetupProbe "& '$($KitCmd.local)' doctor -Env '$en' -Json 3>`$null" 120
    $d = @(try { $r.out | ConvertFrom-Json -ErrorAction Stop } catch { [pscustomobject]@{ level = 'FAIL'; what = "port check unreadable (doctor exit $($r.code))" } }); foreach ($x in $d) { if ($x.level -eq 'FAIL' -and $x.what -match '(?i)port') { "[$en] $($x.what)" } }
  })
  if ($bad) { Copy-Item -LiteralPath "$($KitConf.ConfigFile).bak" $KitConf.ConfigFile -Force; $bad | ForEach-Object { "REJECTED $_" }; 'envy.ps1 doctor refuses these ports: the previous kit.local.json is back; fix the clash, rerun'; exit 1 }
  'verified: envy.ps1 doctor reports no port FAIL for the written lanes'
}

# ---- template: a teammate's kit.local.json from the owner's; org config kept, machine keys re-sized, paths rewritten, owner-only dropped, secrets never copied
# sealed backup -> a temp zip path (the caller deletes it); crypto lives in flagged.ps1 (pwsh logs scripts holding those calls)
function Open-KitBackup([string]$Path) {
  $pw = Get-KitBackupPass; $tmp = Join-Path (Get-KitPath tmp -Create) "unseal-$PID.zip"; $env:KIT_BACKUP_PASSPHRASE = $pw
  try { $global:LASTEXITCODE = 0; $r = & (Join-Path $script:KitLibDir 'flagged.ps1') unseal -Text $Path -To $tmp 2>&1; if ($LASTEXITCODE -ne 0) { throw "$r" } } finally { Remove-Item Env:KIT_BACKUP_PASSPHRASE -ErrorAction SilentlyContinue }
  $tmp
}
function Read-KitZipText($Zip, [string]$Name) { $e = $Zip.GetEntry($Name); if ($e) { $rd = [IO.StreamReader]::new($e.Open()); try { $rd.ReadToEnd() } finally { $rd.Dispose() } } }
function Convert-KitTemplate($T, [string]$NewRoot, [string]$UserHome) {
  $log = [ordered]@{ paths = 0; ask = @(); dropped = @(); secrets = @() }; $norm = { param($s) ("$s" -replace '\\', '/').TrimEnd('/') }
  $oldRoot = & $norm $T.reposRoot; $oldWt = @($T.worktreeRoots | Where-Object { $_ } | ForEach-Object { & $norm $_ }); $NewRoot = & $norm $NewRoot; $UserHome = & $norm $UserHome
  $wtNew = @{}; foreach ($w in $oldWt) { $wtNew[$w] = if ($oldRoot -and ($w -eq $oldRoot -or $w.StartsWith("$oldRoot/", 'OrdinalIgnoreCase'))) { $NewRoot + $w.Substring($oldRoot.Length) } else { (& $norm (Split-Path $NewRoot)) + '/' + (Split-Path $w -Leaf) } }
  # old -> new prefixes, longest first (a worktree root may sit inside the repos root)
  $pre = @(@($oldWt | ForEach-Object { [pscustomobject]@{ from = $_; to = $wtNew[$_] } }) + @(if ($oldRoot) { [pscustomobject]@{ from = $oldRoot; to = $NewRoot } }) | Sort-Object { $_.from.Length } -Descending)
  $homeRx = '(?<![A-Za-z0-9])(?:[A-Za-z]:)?[/\\](?:Users|home)[/\\](?!(?:Public|Shared|Default)(?:[/\\"\s]|$))[^/\\\s"'']+'
  $fix = { param([string]$s, [string]$at)
    $c = $s; $hit = $false
    foreach ($p in $pre) { $rx = '(?i)' + [regex]::Escape($p.from).Replace('/', '[/\\]') + '(?=[/\\"'' ]|$)'; if ($c -match $rx) { $c = [regex]::Replace($c, $rx, $p.to.Replace('$', '$$')); $hit = $true } }
    if ($UserHome -and $c -match $homeRx) { $c = [regex]::Replace($c, $homeRx, { param($m) if ((& $norm $m.Value) -ieq $UserHome) { $m.Value } else { $UserHome } }); $hit = $true }
    if ($hit -and $s -match '^[A-Za-z]:[/\\]\S*$') { $c = $c -replace '\\', '/' }
    if ($hit) { $log.paths++ }
    $left = $c; foreach ($t in @($NewRoot, $UserHome) + @($pre | ForEach-Object { $_.to })) { if ($t) { $left = $left.Replace($t, '') } }
    if ($left -match '(?<![A-Za-z0-9])[A-Za-z]:[/\\]') { $log.ask += $at }
    $c }
  $secRx = '(?i)token|passw|passphrase|secret|api_?key|credential|private_?key|cookie|bearer|^auth(orization)?$'
  $walk = { param($o, [string]$at, [bool]$sec)
    if ($o -is [pscustomobject]) { foreach ($p in @(Get-KitProps $o)) { if ($p.Name -eq 'orgTerms') { continue }; $k = "$at$($p.Name)"; $hot = $sec -or $p.Name -match $secRx
      if ($p.Value -is [string]) {
        if ($p.Value -and $p.Value -notmatch '^(env|secret):' -and ($hot -or $p.Value -match '^(Bearer|Basic)\s+\S' -or $p.Value -match '://[^/@\s:]+:[^@\s]+@')) { Set-KitMember $o $p.Name ''; $log.secrets += $k }
        else { Set-KitMember $o $p.Name (& $fix $p.Value $k) } }
      elseif ($null -ne $p.Value) { & $walk $p.Value "$k." $hot } } }
    elseif ($o -is [array]) { for ($i = 0; $i -lt $o.Count; $i++) { if ($o[$i] -is [string]) { if ($o[$i] -and $o[$i] -notmatch '^(env|secret):' -and $sec) { $o[$i] = ''; $log.secrets += "$at[$i]" } else { $o[$i] = & $fix $o[$i] "$at[$i]" } } else { & $walk $o[$i] "$at[$i]." $sec } } } }
  & $walk $T '' $false
  $own = @(@(Get-KitCfgList $T 'setup.ownerOnly') + @('models.local', 'media.stt') | Select-Object -Unique)
  foreach ($path in $own) { foreach ($m in @(Expand-KitCfgPath $T $path | Where-Object Exists)) { $m.Parent.PSObject.Members.Remove($m.Key); $log.dropped += $m.Path } }
  if ($log.dropped -match '^models\.') { foreach ($m in @(Expand-KitCfgPath $T 'models.runOn.*' | Where-Object Exists)) { if ((Get-KitCfgChild $m.Parent $m.Key).Value -eq 'local') { Set-KitMember $m.Parent $m.Key 'cloud' } }; $mo = Get-KitCfgChild $T.models 'mode'; if ($mo -and $mo.Value -ne 'cloud') { $T.models.mode = 'cloud' } }
  [pscustomobject]$log
}
# names to fill, no values: a login file's strings become <fill>, the targets keep their url / host / name
function ConvertTo-KitStub($O) {
  $nested = { param($v) $v -is [pscustomobject] -or $v -is [array] }
  if ($O -is [pscustomobject]) {
    $r = [ordered]@{}
    foreach ($p in (Get-KitProps $O)) { $keep = $p.Name -match '(?i)^(_.*|url|baseUrl|host|name|env|target|type|tenant|role|kind)$' -and $p.Value -is [string] -and $p.Value -notmatch '://[^/@\s:]+:[^@\s]+@'; $r[$p.Name] = if (& $nested $p.Value) { ConvertTo-KitStub $p.Value } elseif ($keep) { $p.Value } else { '<fill>' } }
    [pscustomobject]$r
  } elseif ($O -is [array]) { , @($O | ForEach-Object { if (& $nested $_) { ConvertTo-KitStub $_ } else { '<fill>' } }) } else { '<fill>' }
}
function Invoke-KitSetupTemplate([string]$FromTemplate, [string]$Root, [string]$Preset, [string]$Machine, [switch]$Size, [switch]$Apply) {
  $src = (Resolve-Path -LiteralPath $FromTemplate).Path; $stubSrc = $null
  $T = if ($src -match '\.json$') { Read-KitText $src | ConvertFrom-Json; $sd = Split-Path $src; $stubSrc = @((Join-Path $sd 'targets.local.json'), (Join-Path $sd '../pokey/targets.local.json')) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1 }
  else { $tz = Open-KitBackup $src; try { $zip = [IO.Compression.ZipFile]::OpenRead($tz); try { $j = Read-KitZipText $zip 'skills/crafty/kit.local.json'; $script:KitStubJson = Read-KitZipText $zip 'skills/pokey/targets.local.json' } finally { $zip.Dispose() } } finally { Remove-Item -LiteralPath $tz -Force -ErrorAction SilentlyContinue }; $j | ConvertFrom-Json }
  $T = @($T)[0]; if (-not $Root) { $Root = Split-Path $KitConf.Kit }
  $log = Convert-KitTemplate $T $Root $HOME
  $mc = Get-KitSetupMachine $Machine; $plan = Get-KitSizePlan $T $mc $Preset; $null = Set-KitSizePlan $T $plan 0
  "template: $($log.paths) path(s) rewritten to $Root / $HOME"; "preset: $($plan.preset) ($($mc.ramGB) GB RAM): $(@($plan.rows).Count) machine key(s) sized"
  foreach ($d in $log.dropped) { "dropped (owner-only): $d" }; foreach ($s in $log.secrets) { "blanked (secret): $s" }; foreach ($a in $log.ask) { "ASK path (not inferable): $a" }
  $file = $KitConf.ConfigFile; $tgt = Join-Path $KitConf.Kit 'skills/pokey/targets.local.json'
  if (-not $Apply) { "dry run: add -Apply to write $file (backup next to it)"; return }
  Write-KitCfgFile $file $T; "written: $file"
  $stub = if ($stubSrc) { Read-KitText $stubSrc } elseif ($script:KitStubJson) { $script:KitStubJson }
  if ($stub -and -not (Test-Path -LiteralPath $tgt)) { [IO.File]::WriteAllText($tgt, (ConvertTo-KitStub ($stub | ConvertFrom-Json) | ConvertTo-Json -Depth 20)); "written: $tgt (names only: fill your own logins)" }
}

# ---- backup: layer 0 (local files + .state without caches) -> one AES-GCM encrypted zip; restore never overwrites newer files unless -Force
function Get-KitBackupFiles([switch]$Full) {
  $kit = Get-KitSetupRoot; $cfg = try { Read-KitText $KitConf.ConfigFile | ConvertFrom-Json } catch { $null }
  $ex = try { Read-KitText (Join-Path $kit 'skills/crafty/kit.example.json') | ConvertFrom-Json } catch { $null }
  $names = @(@($cfg.localOnly) + @('skills/crafty/kit.local.json', 'settings.local.json', 'ROLES.local.md', 'LESSONS.local.md') + @(Get-KitProps $ex.localFiles | Where-Object { $_.Name -notlike '_*' } | ForEach-Object Name) + @(Get-ChildItem (Join-Path $kit 'rules') -Filter '*.local.*' -File -ErrorAction SilentlyContinue | ForEach-Object { "rules/$($_.Name)" }) | Where-Object { $_ })
  $files = [Collections.Generic.List[string]]::new()
  $ign = @(git -C $kit ls-files --others --ignored --exclude-standard 2>$null); $global:LASTEXITCODE = 0
  foreach ($f in $ign) { $f = $f -replace '\\', '/'; if ($f -match '^(\.runtime|\.state|node_modules)/|/node_modules/|__pycache__|\.lock$|\.bak') { continue }
    if ($f -match '\.local\.|^settings\.local|swarm(\.config)?\.json$' -or @($names | Where-Object { $f -eq ($_ -replace '\\', '/').Trim('/') -or $f.StartsWith(($_ -replace '\\', '/').Trim('/') + '/') }).Count) { $files.Add($f) } }
  foreach ($n in $names) { $p = ($n -replace '\\', '/').Trim('/'); $fp = Join-Path $kit $p
    if ((Test-Path -LiteralPath $fp -PathType Leaf) -and $p -notin $files) { $files.Add($p) }
    elseif (Test-Path -LiteralPath $fp -PathType Container) { Get-ChildItem -LiteralPath $fp -Recurse -File -Force | Where-Object { $_.FullName -notmatch 'node_modules|__pycache__' -and $_.Length -lt 20MB } | ForEach-Object { $r = $_.FullName.Substring($kit.Length).TrimStart('\', '/') -replace '\\', '/'; if ($r -notin $files) { $files.Add($r) } } } }
  $skip = if ($Full) { @() } else { @('local-bench', 'media', 'runtimes', 'kit-tests', 'backups', 'forgotten', 'published', 'desc-backups', 'storage', 'audit') }
  $sd = Join-Path $kit '.state'; $cap = if ($Full) { [long]::MaxValue } else { 20MB }
  if (Test-Path -LiteralPath $sd) { Get-ChildItem -LiteralPath $sd -Recurse -File -Force -ErrorAction SilentlyContinue | ForEach-Object {
    $rel = $_.FullName.Substring($sd.Length).TrimStart('\', '/') -replace '\\', '/'
    if ($_.Name -like '*.lock' -or $_.Length -gt $cap -or $skip -contains ($rel -split '/')[0]) { return }; $files.Add(".state/$rel") } }
  @($files | Select-Object -Unique)
}
function Get-KitBackupPass([switch]$Confirm) {
  if ($env:KIT_BACKUP_PASSPHRASE) { return $env:KIT_BACKUP_PASSPHRASE }
  $a = [Net.NetworkCredential]::new('', (Read-Host 'passphrase (>= 8 chars)' -AsSecureString)).Password
  if ($Confirm -and $a -ne [Net.NetworkCredential]::new('', (Read-Host 'again' -AsSecureString)).Password) { throw 'passphrases differ' }; $a
}
function Invoke-KitBackupLocal([Parameter(Mandatory)][string]$Out, [switch]$Full, [switch]$Force) {
  if ((Test-Path -LiteralPath $Out) -and -not $Force) { throw "$Out exists (-Force overwrites)" }
  $pw = Get-KitBackupPass -Confirm; if ($pw.Length -lt 8) { throw 'passphrase under 8 characters' }
  $kit = Get-KitSetupRoot; $files = @(Get-KitBackupFiles -Full:$Full); $tmp = Join-Path (Get-KitPath tmp -Create) "seal-$PID.zip"; $bytes = 0L
  try {
    $zf = [IO.File]::Create($tmp); $zip = [IO.Compression.ZipArchive]::new($zf, 'Create')
    foreach ($f in $files) { $abs = Join-Path $kit $f; $e = $zip.CreateEntry($f, 'Optimal'); $e.LastWriteTime = (Get-Item -LiteralPath $abs -Force).LastWriteTime
      $es = $e.Open(); try { $fs = [IO.File]::Open($abs, 'Open', 'Read', 'ReadWrite'); try { $fs.CopyTo($es); $bytes += $fs.Length } finally { $fs.Dispose() } } finally { $es.Dispose() } }
    $zip.Dispose(); $zf.Dispose()
    if ((Get-Item -LiteralPath $tmp).Length -gt 1GB) { throw 'backup over 1 GB: leave caches out (no -Full)' }
    $env:KIT_BACKUP_PASSPHRASE = $pw; $global:LASTEXITCODE = 0; $r = & (Join-Path $script:KitLibDir 'flagged.ps1') seal -Text $tmp -To $Out 2>&1; if ($LASTEXITCODE -ne 0) { throw "$r" }
  } finally { Remove-Item Env:KIT_BACKUP_PASSPHRASE -ErrorAction SilentlyContinue; Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
  "backup: $($files.Count) file(s), $([math]::Round($bytes / 1MB, 1)) MB -> $Out (AES-256-GCM, passphrase not stored)$(if (-not $Full) { '; caches and bench outputs left out (-Full keeps them)' })"
}
function Invoke-KitRestoreLocal([Parameter(Mandatory)][string]$In, [switch]$Force) {
  $tmp = Open-KitBackup $In; $kit = (Resolve-Path (Get-KitSetupRoot)).Path; $n = 0; $skip = @()
  try {
    $zip = [IO.Compression.ZipFile]::OpenRead($tmp)
    try {
      foreach ($e in $zip.Entries | Where-Object { $_.Name }) {
        $dest = [IO.Path]::GetFullPath((Join-Path $kit $e.FullName)); if (-not $dest.StartsWith($kit + [IO.Path]::DirectorySeparatorChar, 'OrdinalIgnoreCase')) { throw "unsafe path in backup: $($e.FullName)" }
        if ((Test-Path -LiteralPath $dest) -and -not $Force -and (Get-Item -LiteralPath $dest -Force).LastWriteTime -gt $e.LastWriteTime.LocalDateTime.AddSeconds((Get-KitParam 'setup.fileSkewSec'))) { $skip += $e.FullName; continue }
        New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null; $fs = [IO.File]::Create($dest); try { $es = $e.Open(); try { $es.CopyTo($fs) } finally { $es.Dispose() } } finally { $fs.Dispose() }
        (Get-Item -LiteralPath $dest -Force).LastWriteTime = $e.LastWriteTime.LocalDateTime; $n++
      }
    } finally { $zip.Dispose() }
  } finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
  "restore: $n file(s) written$(if ($skip) { "; $($skip.Count) newer on disk kept (-Force overwrites): $($skip -join ', ')" })"; if ($skip) { exit 1 }
}
# one command for a teammate: the template sized for this machine, then the hooks / stubs the template left (WriteLocal skips what exists), then the check (a fresh process reads the new config)
function Invoke-KitSetupOnboard([string]$Template, [string]$Root, [string]$Preset, [string]$Machine) {
  if (-not $Template) { throw 'setup -Onboard needs -Template <owner kit.local.json or backup>' }
  Invoke-KitSetupTemplate $Template $Root $Preset $Machine -Apply; & $KitCmd.orch setup -WriteLocal; & $KitCmd.orch setup -Check
}
