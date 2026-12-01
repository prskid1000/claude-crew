#Requires -Version 7
# Usage: pwsh -NoProfile -File tests/deployed-checks.tests.ps1 (tests/kit-tests.ps1 runs it). Exit codes: 0 pass · 1 a check failed.
# tests/deployed-checks.tests.ps1: probe cmd / url / tag / regex and the ssh script; schedule edges from migrations. Next to <kit>/tests/harness.ps1.
. (Join-Path $PSScriptRoot 'harness.ps1')
$env:KIT_TEST_SHIM = Join-Path $PSScriptRoot 'hostverb-shim.ps1'   # GitLab-path mocks behind host verbs
$TestKitFiles = @('skills/bossy/adapters/deploy-merge.ps1', 'skills/bossy/adapters/deploys.ps1', 'skills/bossy/deploys.md', 'skills/pokey/adapters/deployed-checks.ps1', 'skills/pokey/adapters/ui-android.ps1')   # copied into every New-TestKit kit
$k = New-TestKit qa; $Q = Join-Path $k 'skills/pokey/pokey.ps1'; $kl = Join-Path $k 'skills/crafty/kit.local.json'
$gr = Join-Path (Kd) 'pr'; git init -q $gr; git -C $gr commit -qm a --allow-empty; git -C $gr tag v1; $s1 = git -C $gr rev-parse HEAD; git -C $gr commit -qm b --allow-empty; $s2 = git -C $gr rev-parse HEAD
$api = Start-TestApi $s1; $P = $api.port   # the probe url target
Set-Content "$(Kd)/dp.ps1" @'
. $args[0]; $ast = (Get-Command Invoke-Deployed).ScriptBlock.Ast
foreach ($fn in $ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $true)) { . ([scriptblock]::Create($fn.Extent.Text)) }
$g, $a, $b = $args[1..3]; $r = @{ checkout = $g }; $memo = @{}; function ssh { $script:sh = $args[-1] }
"cmd:$((Probe @{ probe = "git -C $g rev-parse HEAD" } $r) -eq $b)"; "url:$((Probe @{ probe = $args[4]; probeField = 'v.sha' } $r) -eq $a)"
$v = Probe @{ tag = '^v\d' } $r; "tag:$($v -eq 'v1' -and (LocalAncestor $g $a $v) -and -not (LocalAncestor $g $b $v))"
$null = SshState @{ sudo = $false } 'x'; $x = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(($sh -split ' ')[1])); "ssh:$($x -match 'shasum -a 256' -and $x -notmatch 'sudo -n')"; "logs:$($x -match "X=\('\*\.log' '\*\.log\.\*'\)")"
"rx:$((Probe @{ probe = 'echo 1234567 rev dead123'; probeRegex = 'rev (\w+)' } $r) -eq 'dead123')"
function ssh { $script:n++; "HEAD=$($b.Substring(0, 7)) 2026-01-02"; 'ANC=yes'; 'RC=0'; 'FILES=1' }; $s3 = SshState @{ host = 'h2' } $a; $s4 = SshState @{ host = 'h2' } $b
function ssh { $script:m++ }; $null = SshState @{ host = 'h3' } $a; $null = SshState @{ host = 'h3' } $b   # no answer: asked once
"host:$($n -eq 1 -and $s3.anc -and $s4.anc -and $m -eq 1)"
function ssh { $script:ia = $args }; $null = SshState @{ host = 'h4' } $a; "keyfb:$($ia[1] -eq "$HOME/kp.pem" -and (Get-KitSshKey @{ key = 'own.pem' }) -eq 'own.pem')"
if ($KitIsWindows) { Remove-Item function:ssh; $sd = Join-Path $args[5] 'sshbin'; $null = New-Item -ItemType Directory -Force $sd; '@ping -n 20 127.0.0.1 >nul' | Set-Content "$sd/ssh.cmd"; $env:PATH = "$sd;$env:PATH"
  $t0 = Get-Date; $o = Invoke-BoundedSsh @('h') 1; "bound:$(-not $o.Count -and ((Get-Date) - $t0).TotalSeconds -lt [Math]::Min(7, 5 * [Math]::Min(3, [Math]::Max(1, [double]"0$env:KIT_TESTS_SLACK"))))" } else { 'bound:True' }
. $env:KIT_TEST_SHIM; function Invoke-HostApi($p) { $global:hc++; switch -Wildcard ($p) { '*requests/5' { @{ iid = 5; state = 'merged'; sha = 'F'; merged_at = '2026-01-02' } } '*merge_base*' { @{ id = 'F' } } '*ref=staging*' { , @(@{ id = 1; created_at = '2026-01-03'; sha = 'F' }) } '*jobs*' { , @(@{ name = 'deploy-eu'; status = 'success' }) } } }
$global:hc = 0; $env:KIT_API_BEAT = 'bt1'; $m1 = Invoke-Deployed -Mrs 'web!5' -Target stg -Json | ConvertFrom-Json; $c1 = $global:hc
$env:KIT_API_BEAT = 'bt2'; $m2 = Invoke-Deployed -Mrs 'web!5' -Target stg -Json | ConvertFrom-Json; $env:KIT_API_BEAT = $null
"memo:$($c1 -gt 0 -and $global:hc -eq $c1 -and $m1.state -eq 'DEPLOYED' -and $m2.state -eq 'DEPLOYED') $c1/$global:hc $($m1.state)/$($m2.state)"
$hostApi0 = ${function:Invoke-HostApi}; function Invoke-HostApi($p) { if ($p -like '*requests/6') { return @{ iid = 6; state = 'merged'; sha = 'G'; merged_at = '2026-01-02' } }; if ($p -like '*merge_base*') { return @{ id = $(if ($p -cmatch 'refs\[\]=G\b') { 'G' } else { 'F' }) } }; if ($p -like '*commits/staging*') { return @{ id = 'H1' } }; if ($p -like '*ref=staging*') { return , @(@{ id = 2; created_at = '2026-01-03'; sha = 'G' }) }; if ($p -like '*jobs*') { return , @(@{ name = 'deploy-eu'; status = $env:JOB_ST }) } }
$env:JOB_ST = 'running'; $env:KIT_API_BEAT = 'bt3'; $j1 = Invoke-Deployed -Mrs 'web!6' -Target stg -Json | ConvertFrom-Json
$env:JOB_ST = 'success'; $env:KIT_API_BEAT = 'bt4'; $j2 = Invoke-Deployed -Mrs 'web!6' -Target stg -Json | ConvertFrom-Json; $env:KIT_API_BEAT = $null
"job:$($j1.state -eq 'NOT-DEPLOYED' -and $j1.detail -match 'no successful' -and $j2.state -eq 'DEPLOYED') $($j1.state)/$($j2.state)"; Set-Item function:Invoke-HostApi $hostApi0
Invoke-Deployed -Mrs 'web!5' -Detail
'@
'{"repos":[{"name":"web","deploys":[{"target":"stg","branch":"staging","job":"deploy-*"},{"target":"phones","laneApk":true}]},{"name":"docs"}]}' | Set-Content $kl
$kpl = Join-Path $k 'skills/crafty/kit.personal.local.json'; '{"deploy":{"ssh":{"key":"~/kp.pem"}}}' | Set-Content $kpl   # the personal layer holds the key path
$res = @(Px "$(Kd)/dp.ps1" $Q $gr $s1 $s2 "http://127.0.0.1:$P/v" (Kd) 2>&1); $api.proc.Kill($true); Remove-Item $kpl
$dl = @(Px $Q deployed -Mrs 'nope,zz!1' -Lines 2>&1); $dlc = $LASTEXITCODE
$dt = @(Px $Q deployed -Mrs 'nope,zz!1' -Json -TimeoutSec 0 2>&1 | Out-String | ConvertFrom-Json)
$dDoc = Px $Q deployed -Mrs 'docs!2' -Target stg -Json 2>&1 | Out-String | ConvertFrom-Json; $dDocC = $LASTEXITCODE; Remove-Item $kl
Expect "deployed K106: a configured repo with no deploys[] is N/A (no host call), exit 0 ($dDocC $($dDoc.state))" ($dDocC -eq 0 -and $dDoc.state -eq 'N/A' -and $dDoc.detail -match 'no deploys configured')
Expect 'deployed -TimeoutSec: past the deadline the MRs left are UNKNOWN, the first is checked' ($dt.Count -eq 2 -and $dt[0].state -eq 'BAD-REF' -and $dt[1].state -eq 'UNKNOWN' -and $dt[1].detail -match 'TimeoutSec 0 reached')
# prepare calls Invoke-Deployed in-process: its -Json returns, so prepare (pwsh -File, as testy runs it) still writes run.json and prints RUN
$env:KIT_TRACKER_TYPE = 'none'; $craftyQ = Join-Path $k 'skills/crafty/crafty.ps1'
$tPrep = (pwsh -NoProfile -File $craftyQ tracker create -Key qa-fx-deployed-checks-33 -Name '[Bug] Sort' -Description "**Testing doc (human):** [open](https://docs.example/h1)`n`nMR: https://git.example/g/nope/-/merge_requests/1" -NewTask fixture 2>$null | ConvertFrom-Json).id
Add-TestDeployRecord $k; $null = pwsh -NoProfile -File $craftyQ tracker status $tPrep 'in test' -Deployed test 2>&1
$prepJob = @{ runFolder = "$(Kd)/qa-runs/<yyyy-MM-dd>-dep"; tasks = @($tPrep); target = 'stg'; kitDir = $k } | ConvertTo-Json -Compress
$prepOut = @(pwsh -NoProfile -File $Q prepare -Job $prepJob 2>&1); $prepCode = $LASTEXITCODE; $env:KIT_TRACKER_TYPE = $null
$prepRun = try { "$($prepOut[-1])" -replace '^RUN ' | ConvertFrom-Json } catch { $null }
Expect "prepare with deployed-checks.ps1: exit 0, RUN line, run.json; K106: a task whose MR is in a repo with no deploy config stays in ($prepCode $($prepOut[-2]))" ($prepCode -eq 0 -and $prepRun -and (Test-Path "$($prepRun.runDir)/run.json") -and -not @($prepRun.left).Count)
$dj = @($dl | ForEach-Object { try { "$_" | ConvertFrom-Json } catch {} })
Expect "deployed -Lines: one JSON row per line, exit 1 when not all deployed; K106: a repo not in kit.local.json = N/A, a bad ref BAD-REF ($dlc $(@($dj.state) -join ','))" ($dlc -eq 1 -and $dl.Count -eq 2 -and $dj[0].state -eq 'BAD-REF' -and $dj[1].state -eq 'N/A' -and $dj[1].mr -eq 'zz!1')
foreach ($x in 'cmd', 'url', 'tag', 'ssh', 'logs', 'rx') { Expect "deployed: $x probe" (@($res) -contains "${x}:True") }
Expect "deployed ssh: one ssh per host, a later MR's ancestry read locally; a hung ssh ends at deploy.sshTimeoutSeconds ($($res -match '^(host|bound):'))" (@($res) -contains 'host:True' -and @($res) -contains 'bound:True')
Expect "deployed ssh: no ssh.key -> deploy.ssh.key (personal layer, ~ expanded); a row's own key wins ($($res -match '^keyfb:'))" (@($res) -contains 'keyfb:True')
Expect 'deployed: a wildcard job matches a matrix job' ("$res" -match 'DEPLOYED\s+web!5')
Expect "deployed in a supervise beat (D13): a DEPLOYED row and its merged MR kept across beats, the next beat asks the host nothing ($(@($res) -match '^memo|rror' | Select-Object -First 3))" (@($res) -match '^memo:True ').Count
Expect "deployed in a supervise beat: an MR on the branch whose deploy job was still running is asked again next beat, head unchanged ($(@($res) -match '^job'))" (@($res) -match '^job:True ').Count
Expect 'deployed: a laneApk deploy with no lane APK stamp is UNKNOWN, naming phoney.ps1 build' ("$res" -match 'UNKNOWN\s+web!5\s+phones\s+no lane APK stamp .*phoney\.ps1 build')
# a squash-merged deploy MR counts; an unanswered git host is UNKNOWN, not NOT-DEPLOYED
$t = @'
. $args[0]; $ast = (Get-Command Invoke-Deployed).ScriptBlock.Ast
foreach ($fn in $ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $true)) { . ([scriptblock]::Create($fn.Extent.Text)) }
function K([string]$v, [hashtable]$a) { $a = @{ repo = 'g/web' } + $a; "$v|$(($a.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join '&')" }   # Hv's memo key
function Canned($deployMrs) {
  $script:memo = @{}; $p = 'g/web'
  $memo[(K 'repo.base' @{ a = 'F'; b = 'stg' })] = [pscustomobject]@{ id = 'OLD' }
  $memo[(K 'repo.commit' @{ ref = 'stg' })] = [pscustomobject]@{ committed_date = '2026-01-02T08:00:00Z' }
  $memo[(K 'repo.base' @{ a = 'F'; b = 'main' })] = [pscustomobject]@{ id = 'F' }
  $memo[(K 'mr.changes' @{ n = '5' })] = [pscustomobject]@{ changes = @([pscustomobject]@{ new_path = 'a.ts'; old_path = 'a.ts' }) }
  $memo[(K 'repo.compare' @{ from = 'stg'; to = 'main'; straight = 'true' })] = [pscustomobject]@{ diffs = @([pscustomobject]@{ new_path = 'a.ts'; old_path = 'a.ts' }) }
  $memo[(K 'mr.list' @{ state = 'merged'; target_branch = 'stg'; updated_after = '2026-01-02T07:00:00Z'; per_page = 50 })] = $deployMrs
  $memo[(K 'repo.base' @{ a = 'F'; b = 'S' })] = [pscustomobject]@{ id = 'F' }
  $memo[(K 'repo.base' @{ a = 'L'; b = 'stg' })] = [pscustomobject]@{ id = 'L' }
  $memo[(K 'repo.base' @{ a = 'F'; b = 'S0' })] = [pscustomobject]@{ id = 'X' }
  $p
}
$mr = [pscustomobject]@{ iid = 5; merged_at = '2026-01-02T07:00:00Z'; target_branch = 'main' }
function Invoke-HostVerb { $null }   # only the canned answers
$p = Canned @([pscustomobject]@{ iid = 9; sha = 'S'; squash_commit_sha = 'L'; merge_commit_sha = $null }); "squash:$(OnRef $p $mr 'F' 'stg')"
$p = Canned @([pscustomobject]@{ iid = 8; sha = 'S0'; squash_commit_sha = 'L'; merge_commit_sha = $null }); "other:$(-not (OnRef $p $mr 'F' 'stg'))"
$script:memo = @{}; $d = [pscustomobject]@{ target = 'stg'; branch = 'staging' }
"down:$((NotLiveRow 'g/web' 'web!5' $d 'not on staging yet').state -eq 'UNKNOWN')"
$memo[(K 'repo.commit' @{ ref = 'staging' })] = [pscustomobject]@{ id = 'abc' }
"up:$((NotLiveRow 'g/web' 'web!5' $d 'not on staging yet').state -eq 'NOT-DEPLOYED')"
# the local checkout answers ancestry and same content without host calls; a capped host compare proves nothing
$lr = Join-Path $env:TEMP "dc-local-$PID"; git init -q $lr; Set-Content "$lr/a.ts" 1; git -C $lr add a.ts; git -C $lr commit -qm a; $ca = git -C $lr rev-parse HEAD
Set-Content "$lr/b.ts" 1; git -C $lr add b.ts; git -C $lr commit -qm b; $cb = git -C $lr rev-parse HEAD; Set-Content "$lr/a.ts" 2; git -C $lr commit -qam c; $cc = git -C $lr rev-parse HEAD
$script:calls = @(); function Invoke-HostVerb($v) { $script:calls += $v; $null }
$r = @{ checkout = $lr }; $p = 'g/web'; $script:memo = @{ (K 'repo.commit' @{ ref = 'stg' }) = [pscustomobject]@{ id = $cb } }
"local:$((IsAncestor 'g/web' $ca 'stg') -and -not (IsAncestor 'g/web' $cc 'stg') -and -not @($calls -match 'repo.base').Count)"
"same:$((LocalSame $lr $ca $cb @('a.ts')) -and -not (LocalSame $lr $ca $cc @('a.ts')) -and $null -eq (LocalSame $lr $ca ('0' * 40) @('a.ts')))"
$r = @{}; $p = Canned @(); $memo[(K 'repo.compare' @{ from = 'stg'; to = 'main'; straight = 'true' })] = [pscustomobject]@{ diffs = @(); compare_timeout = $true }
"capped:$(-not (ContentOn $p $mr 'F' 'stg'))"
'@
Expect-Each (Invoke-PsTest 'deployed-refs' $t @($Q)) 'deployed: # (squash deploy MR, other deploy MR, git host down, host up, local checkout ancestry, local same content, capped compare)' 'squash', 'other', 'down', 'up', 'local', 'same', 'capped'
# a monorepo target (paths, else ssh.subdir) is N/A for an MR outside it: no ssh, not NOT-DEPLOYED, exit 0
& $J @{ repos = @(@{ name = 'py'; deploys = @(@{ target = 'mc'; ssh = @{ host = 'h1'; subdir = 'mcp/' } }, @{ target = 'pm'; ssh = @{ host = 'h2'; subdir = 'pm' } }, @{ target = 'px'; paths = @('pm/*.py'); ssh = @{ host = 'h3' } }) }) } $kl
Set-Content "$(Kd)/na.ps1" @'
. $args[0]; $global:hosts = @(); function ssh { $global:hosts += $args[-2]; 'HEAD=abc1234 2026-01-02'; 'ANC=yes'; 'RC=0'; 'FILES=1' }
. $env:KIT_TEST_SHIM; function Invoke-HostApi($p) { switch -Wildcard ($p) { '*requests/5' { @{ iid = 5; state = 'merged'; sha = 'F'; merged_at = '2026-01-02'; target_branch = 'main' } } '*requests/5/changes*' { @{ changes = @(@{ new_path = 'pm/a.py'; old_path = 'pm/a.py' }); overflow = [bool]$env:NA_OVF } } } }
"glob:$((Test-DeployTouched @{ paths = @('b/**') } @('b/x/y.ts')) -and -not (Test-DeployTouched @{ ssh = @{ subdir = 'mcp' } } @('mcpx/a.py')) -and (Test-DeployTouched @{ } @('z')))"
Invoke-Deployed -Mrs 'py!5' -Json -Target "$env:NA_TGT"   # exits
'@
$na = Px "$(Kd)/na.ps1" $Q 2>&1 | Out-String; $nac = $LASTEXITCODE; $nr = @(($na -replace '(?s)^.*?(\[.*\]).*$', '$1') | ConvertFrom-Json)
Expect "deployed: an MR outside a target's paths / ssh.subdir is N/A there (no ssh), exit 0 ($nac)" ($na -match 'glob:True' -and $nac -eq 0 -and ($nr | Where-Object target -eq 'mc').state -eq 'N/A' -and
  ($nr | Where-Object target -eq 'mc').detail -match 'n/a for mc: changes nothing under mcp/\*\*' -and ($nr | Where-Object target -eq 'pm').state -eq 'DEPLOYED' -and ($nr | Where-Object target -eq 'px').state -eq 'DEPLOYED')
$env:NA_OVF = '1'; $no = Px "$(Kd)/na.ps1" $Q 2>&1 | Out-String; Remove-Item Env:NA_OVF; $nor = @(($no -replace '(?s)^.*?(\[.*\]).*$', '$1') | ConvertFrom-Json)
Expect 'deployed: a partial change list (overflow) never makes a target N/A' (($nor | Where-Object target -eq 'mc').state -eq 'DEPLOYED')
Expect 'deployed: every row carries the MR target branch (deploy plan: no feeds lookup per MR)' (@($nr).Count -ge 3 -and -not @($nr | Where-Object branch -ne 'main').Count)
$env:NA_TGT = 'mc,px'; $nt = Px "$(Kd)/na.ps1" $Q 2>&1 | Out-String; Remove-Item Env:NA_TGT; $ntr = @(($nt -replace '(?s)^.*?(\[.*\]).*$', '$1') | ConvertFrom-Json)
$dcs = Get-Content (Join-Path $k 'skills/pokey/adapters/deployed-checks.ps1') -Raw; $chU = @([regex]::Matches($dcs, "Hv 'mr\.changes' @\{ n = [^}]+\}") | ForEach-Object { $_.Value -replace '\$\(?[\w.]+\)?', 'I' } | Select-Object -Unique)
Expect "deployed: -Target takes a list (deploy plan: one run per repo); the paths filter and the content check share one change-list call ($(@($ntr.target) -join ',') | $($chU -join ' '))" ((@($ntr.target) -join ',') -eq 'mc,px' -and $chU.Count -eq 1)
# a merged MR's change list is kept across supervise beats: the next beat's paths check asks the host no mr.changes
Set-Content "$(Kd)/chg.ps1" @'
. $args[0]; $global:nc = 0; function ssh { 'HEAD=abc1234 2026-01-02'; 'ANC=yes'; 'RC=0'; 'FILES=1' }
. $env:KIT_TEST_SHIM; function Invoke-HostApi($p) { if ($p -like '*requests/5/changes*') { $global:nc++; return @{ changes = @(@{ new_path = 'pm/a.py'; old_path = 'pm/a.py' }) } }; if ($p -like '*requests/5') { @{ iid = 5; state = 'merged'; sha = 'F'; merged_at = '2026-01-02'; target_branch = 'main' } } }
$env:KIT_API_BEAT = 'cb1'; $a = Invoke-Deployed -Mrs 'py!5' -Json -Target mc | ConvertFrom-Json; $n1 = $global:nc
$env:KIT_API_BEAT = 'cb2'; $b = Invoke-Deployed -Mrs 'py!5' -Json -Target mc | ConvertFrom-Json; $env:KIT_API_BEAT = $null
"chg:$($n1 -eq 1 -and $global:nc -eq 1 -and $a.state -eq 'N/A' -and $b.state -eq 'N/A') $n1/$global:nc $($a.state)/$($b.state)"
$ast = (Get-Command Invoke-Deployed).ScriptBlock.Ast; foreach ($fn in $ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $true)) { . ([scriptblock]::Create($fn.Extent.Text)) }
$rcache = @{}; $rdirty = @{ on = $false }; $env:KIT_API_BEAT = 'cb3'; $r = @{ name = 'py' }; $p = 'g/py'; $memo = @{}; $ref = 'staging'   # ContentOn's $ref: a branch
function Invoke-HostVerb($v, $a) { @{ changes = @(@{ new_path = "f$($a.n).py"; old_path = "f$($a.n).py" }) } }
$mr = @{ iid = 5; state = 'merged' }; $c5 = (MrChanges 5).changes[0].new_path; $mr = @{ iid = 6; state = 'merged' }; $c6 = (MrChanges 6).changes[0].new_path; $env:KIT_API_BEAT = $null
"chgkey:$($c5 -eq 'f5.py' -and $c6 -eq 'f6.py') $c5/$c6"
'@
$chg = Px "$(Kd)/chg.ps1" $Q 2>&1 | Out-String
Expect "deployed in a supervise beat: a merged MR's change list kept across beats, one per MR whatever ref it is compared with ($($chg.Trim()))" ($chg -match 'chg:True ' -and $chg -match 'chgkey:True ')
# supervise: a done task's deployed probe is skipped while its repos' deploy-branch heads hold and its last answer settled (live, n/a,
# not on the branch); a head move, a new MR or an unsettled answer (on the branch, job not done) probes again
$hsk = @'
$env:KIT_TRACKER_TYPE = 'none'; . $args[0]; function Within($n) { $true }; $now = Get-Date; $global:probes = 0; $global:heads = 'h1'
function Get-KitDeployHeads { @{ web = $global:heads } }
$global:rows = '[{"mr":"web!5","target":"stg","state":"NOT-DEPLOYED","detail":"not on staging yet"}]'
function Invoke-Bounded { if ($args[1][0] -eq 'deployed') { $global:probes++; $global:rows } else { @() } }
$global:task = [pscustomobject]@{ task = 'T1'; done = $true; doneAt = $now.AddHours(-1).ToString('o'); mrs = @('web!5'); liveCheckedAt = $null }
function Read-KitTracking { [pscustomobject]@{ tasks = @{ T1 = $global:task } } }
function Set-KitTaskFields($t, $f) { foreach ($x in $f.Keys) { $global:task | Add-Member -Force NoteProperty $x $f[$x] } }
$o = foreach ($s in 'first', 'second', 'same', 'moved', 'onbranch', 'again') {
  if ($s -eq 'moved') { $global:heads = 'h2' }; if ($s -eq 'onbranch') { $global:heads = 'h3'; $global:rows = '[{"mr":"web!5","target":"stg","state":"NOT-DEPLOYED","detail":"on staging, but no successful deploy-* includes it yet"}]' }
  $null = @(Get-KitSuperviseFlagsDeploys -AutoFix); $global:task.liveCheckedAt = $null; "$s=$global:probes" }
"heads:$(($o -join ' ') -eq 'first=1 second=2 same=2 moved=3 onbranch=4 again=5') $($o -join ' ')"
'@
$hsr = Invoke-PsTest 'deploy-heads' $hsk @((Join-Path $k 'skills/bossy/bossy.ps1'))
Expect "supervise deploy checks: no probe while deploy-branch heads hold and the answer settled ($(@($hsr) -match '^heads|rror' | Select-Object -First 2))" (@($hsr) -match '^heads:True ').Count
# deploys[].serves: an app env's check (-Target <app env>) covers the service hosts that back it; none -> NO-TARGET names serves
& $J @{ repos = @(@{ name = 'py'; deploys = @(@{ target = 'mc'; ssh = @{ host = 'h1'; subdir = 'mcp/' } }, @{ target = 'pm'; serves = @('app-stg'); ssh = @{ host = 'h2'; subdir = 'pm' } }) }) } $kl
$env:NA_TGT = 'app-stg'; $sv = Px "$(Kd)/na.ps1" $Q 2>&1 | Out-String; $env:NA_TGT = 'nope'; $sn = Px "$(Kd)/na.ps1" $Q 2>&1 | Out-String; Remove-Item Env:NA_TGT
$svr = @(($sv -replace '(?s)^.*?(\[.*\]|\{.*\}).*$', '$1') | ConvertFrom-Json); $snr = @(($sn -replace '(?s)^.*?(\[.*\]|\{.*\}).*$', '$1') | ConvertFrom-Json)   # one row: an object
Expect "deployed: -Target <app env> checks the deploys[] entries that serve it; none -> NO-TARGET naming deploys[].serves ($(@($svr.target) -join ','))" ((@($svr.target) -join ',') -eq 'pm' -and $svr[0].state -eq 'DEPLOYED' -and $snr[0].state -eq 'NO-TARGET' -and $snr[0].detail -match 'no deploys\[\] entry of py has target or serves nope.*deploys\[\]\.serves')
# ssh.shaFile (a CI deploy's record of the commit it installed): live = the merge is its ancestor, even when the host checkout is unreadable
& $J @{ repos = @(@{ name = 'py'; deploys = @(@{ target = 'sf'; branch = 'stage/py'; ssh = @{ host = 'h1'; shaFile = '/opt/a/deployed.sha' } }, @{ target = 'fx'; from = @('release'); ssh = @{ host = 'h2' } }) }) } $kl
Set-Content "$(Kd)/sf.ps1" @'
. $args[0]; function ssh { $x = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(($args[-1] -split ' ')[1])); if ($x -match "cat '/opt/a/deployed\.sha'") { "DSHA=$env:SF_SHA" }; 'HEAD= '; 'ANC=no'; 'RC=2'; 'DIFF=cannot cd' }
. $env:KIT_TEST_SHIM; function Invoke-HostApi($p) { switch -Wildcard ($p) { '*requests/5' { @{ iid = 5; state = 'merged'; sha = 'f' * 40; merged_at = '2026-01-02'; target_branch = 'main' } } '*requests/5/changes*' { @{ changes = @() } } '*commits/stage%2Fpy' { @{ id = 'b' * 40 } } '*merge_base*' { @{ id = $(if ($p -match 'refs\[\]=d{7}') { 'f' * 40 } elseif ($p -notmatch 'c{40}') { 'x' }) } } } }
Invoke-Deployed -Mrs 'py!5' -Json
'@
$all = foreach ($v in ('d' * 40), ('e' * 40), '', 'ddddddd main', ('c' * 40)) { $env:SF_SHA = $v; $o = Px "$(Kd)/sf.ps1" $Q 2>&1 | Out-String; , @(($o -replace '(?s)^.*?(\[.*\]).*$', '$1') | ConvertFrom-Json) }; Remove-Item Env:SF_SHA
$sf = @($all | ForEach-Object { @($_ | Where-Object target -eq 'sf')[0] }); $fx = @($all[0] | Where-Object target -eq 'fx')[0]
Expect "deployed ssh.shaFile: holds the merge (branch ahead: pending), lacks it, none, a short sha + text, host silent = UNKNOWN ($(@($sf.state) -join ','))" ((@($sf.state) -join ',') -eq 'DEPLOYED,NOT-DEPLOYED,UNKNOWN,DEPLOYED,UNKNOWN' -and $sf[4].detail -match 'git host did not answer' -and
  $sf[0].detail -match 'deployed commit dddddddd \(/opt/a/deployed\.sha\) holds ffffffff; stage/py is at bbbbbbbb: a deploy pending or failed' -and $sf[2].detail -match 'no commit in /opt/a/deployed\.sha on h1')
Expect "deployed: a target whose from lacks the MR's branch is N/A before any probe ($($fx.state): $($fx.detail))" ($fx.state -eq 'N/A' -and $fx.detail -match 'merged into main, not release')
# prepare: a task whose every MR is N/A for the target (another product's change) is left out, never tested as undeployed
$env:KIT_TRACKER_TYPE = 'none'; $craftyQ = Join-Path $k 'skills/crafty/crafty.ps1'
$tOther = (pwsh -NoProfile -File $craftyQ tracker create -Key qa-fx-deployed-checks-160 -Name '[Bug] Other product' -Description "**Testing doc (human):** [open](https://docs.example/h9)`n`nMR: https://git.example/g/py/-/merge_requests/5" -NewTask fixture 2>$null | ConvertFrom-Json).id
Add-TestDeployRecord $k; $null = pwsh -NoProfile -File $craftyQ tracker status $tOther 'in test' -Deployed test 2>&1
Set-Content "$(Kd)/other.ps1" @'
. $args[0]; . $env:KIT_TEST_SHIM; function Invoke-HostApi($p) { if ($p -like '*requests/5*') { @{ iid = 5; state = 'merged'; sha = 'f' * 40; merged_at = '2026-01-02'; target_branch = 'main' } } }
Invoke-Prepare -Job $args[1]
'@
$otOut = @(Px "$(Kd)/other.ps1" $Q (@{ runFolder = "$(Kd)/qa-runs/<yyyy-MM-dd>-other"; tasks = @($tOther); target = 'fx'; kitDir = $k } | ConvertTo-Json -Compress) 2>&1); $env:KIT_TRACKER_TYPE = $null
$otRun = try { "$($otOut[-1])" -replace '^RUN ' | ConvertFrom-Json } catch { $null }
Expect "prepare: every MR N/A for the target -> left out 'other product / target', no item ($(@($otRun.left.reason) -join '; '))" ($otRun -and -not @($otRun.items).Count -and @($otRun.left | Where-Object { $_.id -eq $tOther -and $_.reason -match '^other product / target: py!5 N/A on fx' }).Count -eq 1)
# K93: a beat's parallel deployed probes share a branch-level host answer: one call, the others read it (16 processes asked the same ci.runs: 96 calls a beat)
$bsw = Join-Path (Kd) 'beat-shared.ps1'; $bsc = Join-Path (Kd) 'beat-calls.txt'
Set-Content $bsw '. $args[0]; . $args[1]; $env:KIT_API_BEAT = "b1"; $v = Get-BeatShared "ci.runs|ref=main&repo=o/r" { Add-Content $args2 x; Start-Sleep 2; @([pscustomobject]@{ id = 7; created_at = "2026-11-19T05:00:00Z" }) }; "$(@($v).Count)/$(@($v)[0].id)/$([datetimeoffset]@($v)[0].created_at -eq [datetimeoffset]"2026-11-19T05:00:00Z")"'.Replace('$args2', "'$bsc'")
$bsp = @(1..3 | ForEach-Object { Start-Process pwsh -ArgumentList '-NoProfile', '-File', $bsw, (Join-Path $k 'skills/crafty/lib.ps1'), (Join-Path $k 'skills/pokey/adapters/deployed-checks.ps1') -PassThru @TkHide -RedirectStandardOutput (Join-Path (Kd) "beat-$_.out") })
foreach ($bq in $bsp) { $null = $bq.WaitForExit(60000) }
$bso = @(1..3 | ForEach-Object { "$(Get-Content (Join-Path (Kd) "beat-$_.out") -Raw)".Trim() }) -join ' '
Expect "K93: 3 parallel probes of one beat: one host call, each reads the same answer ($bso, calls $(@(Get-Content $bsc -ErrorAction SilentlyContinue).Count))" ($bso -eq '1/7/True 1/7/True 1/7/True' -and @(Get-Content $bsc).Count -eq 1)
# a no-answer is shared too (16 probes queued on the lock, each asking a down host again); keys that differ only by / vs _ or case: their own answers
$bsn = Join-Path (Kd) 'beat-null.txt'; Set-Content $bsw ('. $args[0]; . $args[1]; $env:KIT_API_BEAT = "b2"; $v = Get-BeatShared "mr.list|ref=x" { Add-Content $args2 x; Start-Sleep 1; $null }; "n:$($null -eq $v)"').Replace('$args2', "'$bsn'")
$bsp = @(1..3 | ForEach-Object { Start-Process pwsh -ArgumentList '-NoProfile', '-File', $bsw, (Join-Path $k 'skills/crafty/lib.ps1'), (Join-Path $k 'skills/pokey/adapters/deployed-checks.ps1') -PassThru @TkHide -RedirectStandardOutput (Join-Path (Kd) "beatn-$_.out") }); foreach ($bq in $bsp) { $null = $bq.WaitForExit(60000) }
$bsk = & { . (Join-Path $k 'skills/crafty/lib.ps1'); . (Join-Path $k 'skills/pokey/adapters/deployed-checks.ps1'); $env:KIT_API_BEAT = 'b3'; @('ref=feat/a', 'ref=feat_a', 'ref=Main', 'ref=main') | ForEach-Object { $kv = $_; Get-BeatShared "ci.runs|$kv" { $kv } }; Remove-Item Env:KIT_API_BEAT }
Expect "K93: a null answer: one call for 3 probes; keys feat/a, feat_a, Main, main: 4 answers ($(@(Get-Content $bsn -ErrorAction SilentlyContinue).Count) call(s), $($bsk -join ','))" (@(Get-Content $bsn).Count -eq 1 -and ($bsk -join ',') -eq 'ref=feat/a,ref=feat_a,ref=Main,ref=main')
# migrations set the schedule edge (owner 2026-11-25): additive (rollback drops skipped, XML and compact YAML) = p50 edge, both start
# at once, -Strict kept; multi-line SQL MODIFY = strict; a code migration = strict; a pin from another repo = unknown, a why note
$migBossy = Join-Path $k 'skills/bossy/bossy.ps1'; $mg = Join-Path (Kd) 'mig'; $gq = @('-c', 'user.name=t', '-c', 'user.email=t@x'); $null = git init -q --bare "$mg/o.git"; $null = git clone -q "$mg/o.git" "$mg/c" 2>&1
$mgPut = { param($f, $body) $mgFile = Join-Path "$mg/c" $f; New-Item -ItemType Directory -Force (Split-Path $mgFile) | Out-Null; Set-Content $mgFile $body; git -C "$mg/c" add -A; git -C "$mg/c" @gq commit -qm $f; git -C "$mg/c" push -q origin HEAD:main 2>&1 | Out-Null }
git -C "$mg/c" checkout -q -b main; & $mgPut 'README' 'x'; git -C "$mg/c" push -q origin HEAD:staging 2>&1 | Out-Null
& $mgPut 'db/changelog/001.xml' "<changeSet id=`"1`">`n<addColumn tableName=`"t`"><column name=`"c`"/></addColumn>`n<rollback>`n<dropColumn tableName=`"t`" columnName=`"c`"/>`n</rollback>`n</changeSet>"
& $mgPut 'db/changelog/002.yaml' "- changeSet:`n    changes:`n      - createTable:`n          tableName: u`n    rollback:`n    - dropTable:`n        tableName: u"
$mgHead = @'
. $args[0]; $env:MG = $args[1]
function Get-KitDeployTiming { [pscustomobject]@{ n = 5; p50 = 20; p90 = 30; min = 15; basis = 't' } }
Set-Item function:Get-KitValue ({ if ($args[0] -eq 'repos') { @([pscustomobject]@{ name = 'be'; role = 'producer'; target = 'main'; checkout = "$env:MG/c"; deploys = @([pscustomobject]@{ target = 'st'; branch = 'staging' }) }, [pscustomobject]@{ name = 'ui'; role = 'consumer'; deploys = @([pscustomobject]@{ target = 'st'; branch = 'staging' }) }) } else { $args[1] } }.GetNewClosure())
$ui = { param($st) @((Invoke-DeploySchedule @('st') @() @('be', 'ui') @() $st 'auto' '' -Json | ConvertFrom-Json).items | Where-Object name -eq 'ui')[0] }
$a = Get-KitMigrationKind "$env:MG/c" staging origin/main; $u = & $ui @()
'@
$mgA = Invoke-PsTest 'mig-add' ($mgHead + "`n" + @'
$us = & $ui @('ui=be'); $np = Get-KitMigrationKind "$env:MG/c" staging 0badc0ffee12
"add:$($a.kind -eq 'additive' -and @($a.files).Count -eq 2 -and $u.start -eq 2 -and $u.gates[0].kind -eq 'left' -and $us.gates[0].kind -eq 'left90' -and -not $np.kind -and $np.note -match 'not in this checkout')"
'@) @($migBossy, $mg)
& $mgPut 'db/changelog/003.sql' "ALTER TABLE t`n  MODIFY c VARCHAR(10);"
$mgB = Invoke-PsTest 'mig-brk' ($mgHead + "`n" + @'
"brk:$($a.kind -eq 'breaking' -and $a.hit -eq 'MODIFY c VARCHAR(10);' -and $u.start -eq 17 -and $u.gates[0].kind -eq 'left90')"
'@) @($migBossy, $mg)
Remove-Item "$mg/c/db/changelog/003.sql"; & $mgPut 'db/migrations/0004_x.py' 'op.add_column("t", "d")'
$mgC = Invoke-PsTest 'mig-code' ($mgHead + "`n" + @'
"code:$($a.kind -eq 'breaking' -and $a.hit -match '0004_x.py .not read: code' -and $u.gates[0].kind -eq 'left90')"
'@) @($migBossy, $mg)
# a squash deploy (old merge base): live changelogs (the code one too) are not read again; a hotfix only on the branch
# adds no line; the new additive file counts
git -C "$mg/c" checkout -q -B sq origin/staging; git -C "$mg/c" checkout main -- .; git -C "$mg/c" @gq commit -qm squash
Add-Content "$mg/c/db/changelog/001.xml" '<!-- hotfix only on staging -->'; git -C "$mg/c" @gq commit -qam hotfix; git -C "$mg/c" push -q origin HEAD:staging 2>&1 | Out-Null; git -C "$mg/c" checkout -q main
& $mgPut 'db/changelog/005.xml' '<changeSet id="5"><createIndex tableName="t" indexName="i"/></changeSet>'
$mgD = Invoke-PsTest 'mig-squash' ($mgHead + "`n" + @'
"squash:$($a.kind -eq 'additive' -and 'db/changelog/005.xml' -in $a.files -and 'db/migrations/0004_x.py' -notin $a.files -and $u.gates[0].kind -eq 'left')"
'@) @($migBossy, $mg)
Expect-Each @(@($mgA) + @($mgB) + @($mgC) + @($mgD)) 'deploy schedule edge from migrations: #' @('add', 'brk', 'code', 'squash')
# owner 2026-11-26: testy prepare leaves out a task whose waits-on tasks are not live on the target (untested, never failedTesting)
$wo = Invoke-PsTest waits-on @'
. $args[0]; function Get-KitTaskWaitsOn { [pscustomobject]@{ waitsOn = @('w1', 'w2', 'w3'); wave = '' } }
function Read-KitState($f) { @{ track = @{ mrs = @(switch -Regex ($f) { 'w1' { 'api!1' } 'w2' { 'web!2' } }) } } }
$dep = { param($Mrs, $Target, [switch]$Json) if ("$Mrs" -eq 'api!1') { '[{"mr":"api!1","state":"DEPLOYED"}]' } else { '[{"mr":"web!2","state":"NOT-DEPLOYED"}]' } }
"off:$(@(Get-QaWaitsOnNotLive 't9' @{} 'stg' $dep) -join ',')"
'@ @($Q)
Expect "prepare waits-on: only a waits-on task with MRs not live here holds the task (w1 live, w3 no MR) ($wo)" ("$wo" -match 'off:w2$')
Remove-TestKit $k
Complete-Tests
