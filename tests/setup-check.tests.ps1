#Requires -Version 7
<#
setup-check.tests.ps1: bossy.ps1 setup -Check / -Size / -Services / -FromTemplate and backup-local / restore-local on fixture machines (16 / 24 / 32 / 64 GB), no secret in any output.
Usage: pwsh -NoProfile -File <kit>/tests/setup-check.tests.ps1 (or tests/kit-tests.ps1 -Area setup-check).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit setupchk; $O = Join-Path $k 'skills/bossy/bossy.ps1'
Copy-Item (Join-Path $src 'skills/bossy/adapters/setup-check.ps1') (Join-Path $k 'skills/bossy/adapters/setup-check.ps1') -Force
$root = Join-Path $env:TEMP 'setupchk'; New-Item -ItemType Directory -Force $root | Out-Null
$SECRET = 'SECRETVALUE-9f3a'; $cf = Join-Path $k 'skills/crafty/kit.local.json'
New-Item -ItemType Directory -Force (Join-Path $root 'repos/api/.git'), (Join-Path $k 'rules'), (Join-Path $k '.state/local-bench'), (Join-Path $k 'skills/pokey') | Out-Null
$cfg = @{
  reposRoot = 'C:/old/src'; worktreeRoots = @('C:/old/src-wt'); gitHostType = 'gitlab'
  repos = @(@{ name = 'api'; checkout = (Join-Path $root 'repos/api') }, @{ name = 'web'; checkout = 'C:/old/src/web' })
  pool = @{ size = 10 }; localOnly = @('rules/x.local.md')
  localEnv = @{ envs = @{ rm = @{ lanes = @{ max = 3 }; services = @(@{ name = 'mysql'; port = 3305; ramGB = 2.5; start = 'mysqld' }, @{ name = 'api'; ramGB = 3 }) } }; defaults = @{ services = @() } }
  models = @{ mode = 'mixed'; runOn = @{ devy = 'local'; revy = 'cloud' }; local = @{ baseUrl = 'http://x'; token = $SECRET; maxConcurrent = 1 } }
  tracker = @{ type = 'none'; token = $SECRET }; qa = @{ lanes = @{ web = @{ kind = 'web' } } }
  logs = @{ path = 'C:/Users/owner/logs' }; other = @{ dir = 'E:/odd/place' }
}
Set-JsonFile $cf $cfg 8
Set-JsonFile (Join-Path $k 'skills/pokey/targets.local.json') @{ test = @{ url = 'https://t.example'; user = 'u1'; password = $SECRET } }
function Run-Setup([string[]]$a) { $r = Invoke-TestScript $O setup @a; $r }
function Rows($mach) { (Run-Setup '-Size', '-Preset', '', '-Machine', $mach, '-Json').out | ConvertFrom-Json }
# -Size: one preset per class, picked by RAM; counts and model tiers per class
$sz = @{}; foreach ($g in 16, 24, 32, 64) { $r = Invoke-TestScript $O setup -Size -Json -Machine "{`"ramGB`":$g,`"freeGB`":500}"; $sz[$g] = try { $r.out | ConvertFrom-Json } catch { $null } }
function Rec($g, $key) { @($sz[$g].rows | Where-Object key -eq $key)[0].rec }
Expect "setup -Size: preset by RAM ($($sz[16].preset) $($sz[24].preset) $($sz[32].preset) $($sz[64].preset))" ($sz[16].preset -eq 'machine16' -and $sz[24].preset -eq 'machine24' -and $sz[32].preset -eq 'machine32' -and $sz[64].preset -eq 'machine64')
Expect "setup -Size: pool slots 3 / 5 / 7 / 10 and lanes 1 / 1-2 / 2 / 3 ($((Rec 16 'pool.size')) $((Rec 24 'pool.size')) $((Rec 32 'pool.size')) $((Rec 64 'pool.size')); lanes $((Rec 16 'localEnv.envs.rm.lanes.max')) $((Rec 24 'localEnv.envs.rm.lanes.max')) $((Rec 32 'localEnv.envs.rm.lanes.max')) $((Rec 64 'localEnv.envs.rm.lanes.max')))" ((Rec 16 'pool.size') -eq 3 -and (Rec 24 'pool.size') -eq 5 -and (Rec 32 'pool.size') -eq 7 -and (Rec 64 'pool.size') -eq 10 -and (Rec 16 'localEnv.envs.rm.lanes.max') -eq 1 -and (Rec 24 'localEnv.envs.rm.lanes.max') -in 1, 2 -and (Rec 32 'localEnv.envs.rm.lanes.max') -eq 2 -and (Rec 64 'localEnv.envs.rm.lanes.max') -eq 3)
Expect 'setup -Size: cheap tiers and the local model off below 48 GB, left alone at 64 GB' ((Rec 16 'models.mode') -eq 'cloud' -and (Rec 32 'models.mode') -eq 'cloud' -and (Rec 16 'models.tiers.claude.fast') -eq 'haiku' -and (Rec 64 'models.tiers.claude.strong') -eq 'opus' -and -not (@($sz[64].rows | Where-Object key -like 'models.runOn*').Count) -and (Rec 16 'models.runOn.devy') -eq 'cloud')
Expect 'setup -Size: small machine keeps the gate floor, one browser seat, small-disk cleanup; builds queue instead of swapping' ((Rec 16 'gate.keepFreeGB') -eq 6 -and (Rec 64 'gate.keepFreeGB') -eq 10 -and (Rec 16 'cleanup.maxBrowserProfiles') -lt (Rec 64 'cleanup.maxBrowserProfiles') -and (Rec 16 'qa.lanes.web.parallel') -eq 1 -and (Rec 16 'idle.graceMinutes') -lt (Rec 64 'idle.graceMinutes'))
$low = Invoke-TestScript $O setup -Size -Json -Machine '{"ramGB":64,"freeGB":60}'; $lj = $low.out | ConvertFrom-Json
Expect 'setup -Size: under 100 GB free disk caps the pool at 3 slots' (@($lj.rows | Where-Object key -eq 'pool.size')[0].rec -eq 3)
# -Apply: writes with a backup; -Preset overrides the RAM pick; dry run writes nothing
$before = Get-Content $cf -Raw; $null = Invoke-TestScript $O setup -Size -Machine '{"ramGB":16}'
Expect 'setup -Size without -Apply writes nothing' ((Get-Content $cf -Raw) -eq $before)
$ap = Invoke-TestScript $O setup -Size -Apply -Machine '{"ramGB":16}'; $after = Get-Content $cf -Raw | ConvertFrom-Json
Expect "setup -Size -Apply: pool 3, lanes 1, runOn local -> cloud, keys it does not own kept, a backup next to the file ($($ap.code))" ($after.pool.size -eq 3 -and $after.localEnv.envs.rm.lanes.max -eq 1 -and $after.models.runOn.devy -eq 'cloud' -and $after.reposRoot -eq 'C:/old/src' -and (Test-Path "$cf.bak"))
Expect 'setup -Size: qa.lanes.api is not invented (existing-only keys)' (-not ($after.qa.lanes.PSObject.Properties.Name -contains 'api'))
$ap2 = Invoke-TestScript $O setup -Size -Apply -Machine '{"ramGB":16}'
Expect "setup -Size -Apply again: 'unchanged', never 'written' (2026-12-02)" ($ap2.out -match 'unchanged: ' -and $ap2.out -notmatch 'written: ')
Set-JsonFile $cf $cfg 8
$live = Invoke-PsTest livesize @'
$null = . $args[0] 6>$null; $cfg = Get-Content $KitConf.ConfigFile -Raw | ConvertFrom-Json
$plan = Get-KitSizePlan $cfg ([pscustomobject]@{ ramGB = 16; cores = 8; gpu = ''; vramGB = 0; freeGB = 500 }) ''
$out = @(Set-KitSizePlan $cfg $plan 2)
"kept:$($cfg.localEnv.envs.rm.lanes.max -eq 3 -and $cfg.pool.size -eq 10 -and ($out -match 'raise only').Count -ge 2)"
"raised:$($cfg.gate.keepFreeGB -eq 6)"
'@ @($O)
Expect-Each $live 'setup -Size -Apply while runs are live never shrinks a count (kept lines say so): #' 'kept', 'raised'
# -Check: layers, exit code = MISSING count, -Layer filter, no secret printed
$ck = Invoke-TestScript $O setup -Check -Quick; $cj = Invoke-TestScript $O setup -Check -Quick -Json
$items = try { ($cj.out -replace '(?s)^.*?(\[)', '$1' | ConvertFrom-Json) } catch { @() }
Expect "setup -Check: a missing repo checkout is MISSING with its clone line, a present one PASS; exit code = missing count ($($ck.code))" (@($items | Where-Object { $_.id -eq 'L4.repo' -and $_.status -eq 'MISSING' -and $_.what -match 'web' }).Count -eq 1 -and @($items | Where-Object { $_.id -eq 'L4.repo' -and $_.status -eq 'PASS' }).Count -eq 1 -and $ck.code -eq @($items | Where-Object status -eq 'MISSING').Count)
Expect 'setup -Check: base tools, local files and MANUAL steps are listed; nothing prints a secret' ($ck.out -match 'L1.git' -and $ck.out -match 'L0.localfile' -and $ck.out -match 'MANUAL' -and $ck.out -notmatch $SECRET -and $cj.out -notmatch $SECRET)
$l1 = Invoke-TestScript $O setup -Check -Quick -Layer 1
Expect 'setup -Check -Layer 1: only that layer' ($l1.out -match 'layer 1' -and $l1.out -notmatch 'layer 4' -and $l1.out -notmatch 'L4.repo')
# needsOwnerClickIf: MANUAL only while the probe says a person is needed (owner 2026-12-02: a running service raised no UAC prompt)
$rtWas = Get-Content $cf -Raw; $rtCfg = $rtWas | ConvertFrom-Json -AsHashtable
$rtCfg.runtimes = @{ ra = @{ isUp = 'exit 0'; needsOwnerClick = 'click Yes'; needsOwnerClickIf = 'exit 0' }; rb = @{ isUp = 'exit 0'; needsOwnerClick = 'click Yes'; needsOwnerClickIf = "'service stopped'" } }
Set-JsonFile $cf $rtCfg 8; $rtj = Invoke-TestScript $O setup -Check -Layer 5 -Json; Set-Content $cf $rtWas -NoNewline
$rtRows = @(try { ($rtj.out -replace '(?s)^.*?(\[)', '$1' | ConvertFrom-Json) } catch { }) | Where-Object id -eq 'L5.runtime'
Expect "setup -Check: needsOwnerClickIf narrows the MANUAL click to a start that needs one ($(@($rtRows.fix) -join ' | '))" ($rtRows.Count -eq 2 -and @($rtRows | Where-Object { $_.what -match ' ra ' -and $_.fix -match '^none: a lease starts ra' }).Count -eq 1 -and @($rtRows | Where-Object { $_.what -match ' rb ' -and $_.fix -match '^MANUAL start rb: click Yes' }).Count -eq 1)
$sc = Invoke-PsTest healthline @'
$null = . $args[0] 6>$null; Get-KitHealthLinesSetup
'@ @($O)
Expect "health: one line naming what is missing ($(($sc -join ' ').Substring(0, [math]::Min(80, ($sc -join ' ').Length))))" (($sc -join ' ') -match '^setup: \d+ missing' -and ($sc -join ' ') -match 'setup -Check')
# services: native MySQL 8 on 3306, search missing, Redis in WSL, a taken port shifts, a wrong version gets the container
Set-JsonFile $cf @{ localEnv = @{ envs = @{ a = @{ services = @(@{ name = 'mysql'; port = 3306; external = $true; version = '8.0'; ramGB = 2 }, @{ name = 'elasticsearch'; port = 9200; external = $true; ramGB = 1 }, @{ name = 'redis'; port = 6379; external = $true; ramGB = 0.2 }, @{ name = 'mailhog'; port = 1025; external = $true; ramGB = 0.1 }) }; b = @{ services = @(@{ name = 'mysql'; port = 3306; external = $true; version = '5.7'; ramGB = 2 }) } } } } 8
$sv = (Invoke-TestScript $O setup -Services -Json -Detect '{"ports":[3306,1025],"services":["MySQL80"],"docker":[],"wsl":["Ubuntu","redis"],"versions":{"mysql":"8.0.36"}}').out | ConvertFrom-Json
function Dec($e, $s) { @($sv | Where-Object { $_.env -eq $e -and $_.service -eq $s })[0] }
Expect "setup -Services: MySQL 8 reused, search missing -> container, Redis in WSL reused, taken mail port shifted, version mismatch -> container ($((Dec a mysql).decision) $((Dec a elasticsearch).decision) $((Dec a redis).decision) $((Dec a mailhog).decision)/$((Dec a mailhog).port) $((Dec b mysql).decision))" ((Dec a mysql).decision -eq 'reuse' -and (Dec a elasticsearch).decision -eq 'docker' -and (Dec a redis).decision -eq 'reuse' -and (Dec a mailhog).decision -eq 'conflict' -and (Dec a mailhog).port -eq 1026 -and (Dec b mysql).decision -eq 'docker')
Set-JsonFile $cf @{ localEnv = @{ envs = @{ a = @{ services = @(@{ name = 'mysql'; port = 3399; external = $true; ramGB = 2 }) } } } } 8
$ap2 = Invoke-TestScript $O setup -Services -Apply -Detect '{"ports":[3399],"services":["MySQL80"],"versions":{"mysql":"8.0.36"}}'
$sx = Invoke-TestScript $O setup -Check -Layer 5
Expect "setup -Services -Apply on an unchanged lane edits no config; -Check re-detects: the recorded mysql on :3399 is no longer listening = WARN ($($sx.out -split "`n" -match 'L5.service' -join ' '))" ($ap2.out -match 'recorded' -and (Get-Content $cf -Raw) -notmatch 'services\[' -and $sx.out -match '(?m)^WARN\s+L5\.service\s.*mysql')
# -Apply writes the chosen host and port into the lane config; envy.ps1 doctor (a stub that reports a port clash) must accept them, else the old file returns
New-Item -ItemType Directory -Force (Join-Path $k 'skills/envy') | Out-Null
Set-Content (Join-Path $k 'skills/envy/envy.ps1') @'
param([string]$Action, [string]$Env, [switch]$Json)
$c = Get-Content (Join-Path $PSScriptRoot '../crafty/kit.local.json') -Raw | ConvertFrom-Json; $p = @{}
foreach ($e in $c.localEnv.envs.PSObject.Properties) { foreach ($s in @($e.Value.services)) { if ($s.port) { $p["$($s.port)"] += @("$($e.Name)/$($s.name)") } } }
$r = @($p.GetEnumerator() | Where-Object { $_.Value.Count -gt 1 } | ForEach-Object { [pscustomobject]@{ level = 'FAIL'; env = $Env; what = "port $($_.Key) clash: $($_.Value -join ', ')" } }); if ($r) { Write-Warning 'localEnv port clash (stub)' }; if (-not $r) { $r = @([pscustomobject]@{ level = 'OK'; env = $Env; what = 'nothing to fix' }) }
ConvertTo-Json -InputObject $r -AsArray
'@
Set-JsonFile $cf @{ localEnv = @{ envs = @{ a = @{ services = @(@{ name = 'mysql'; port = 3306; external = $true; ramGB = 2 }) }; b = @{ services = @(@{ name = 'mysql'; port = 3316; start = 'mysqld'; ramGB = 2 }) } } } } 8
$dk = '{"ports":[],"docker":[{"name":"my8","image":"mysql:8","ports":[13306]}],"versions":{"mysql":"8.0.36"}}'
$wr = Invoke-TestScript $O setup -Services -Apply -Detect $dk; $wc = Get-Content $cf -Raw | ConvertFrom-Json
Expect "setup -Services -Apply: a container on :13306 is reused; the lane's mysql port, db.host and db.port are written and envy accepts them ($((@($wc.localEnv.envs.a.services)[0]).port) $($wc.localEnv.envs.a.db.host):$($wc.localEnv.envs.a.db.port))" ($wr.code -eq 0 -and $wr.out -match 'verified' -and (@($wc.localEnv.envs.a.services)[0]).port -eq 13306 -and $wc.localEnv.envs.a.db.port -eq 13306 -and $wc.localEnv.envs.a.db.host -eq '127.0.0.1' -and (Test-Path "$cf.bak"))
$wr2 = Invoke-TestScript $O setup -Services -Apply -Detect $dk
Expect 'setup -Services -Apply twice: the second run changes nothing' ($wr2.code -eq 0 -and $wr2.out -match 'already holds')
Set-JsonFile $cf @{ localEnv = @{ envs = @{ a = @{ services = @(@{ name = 'mysql'; port = 3306; external = $true; ramGB = 2 }) }; b = @{ services = @(@{ name = 'mysql'; port = 3316; start = 'mysqld'; ramGB = 2 }) } } } } 8
$rj = Invoke-TestScript $O setup -Services -Apply -Detect '{"ports":[],"docker":[{"name":"my8","image":"mysql:8","ports":[3316]}],"versions":{"mysql":"8.0.36"}}'; $rc = Get-Content $cf -Raw | ConvertFrom-Json
Expect "setup -Services -Apply: a port envy rejects (another lane's :3316) puts the old config back, exit 1 ($((@($rc.localEnv.envs.a.services)[0]).port))" ($rj.code -eq 1 -and $rj.out -match 'REJECTED' -and (@($rc.localEnv.envs.a.services)[0]).port -eq 3306)
# lanes on the shared defaults.services: each gets its own copy, the shared entry stays
Set-JsonFile $cf @{ localEnv = @{ defaults = @{ services = @(@{ name = 'mysql'; port = 3306; start = 'C:/m/bin/mysqld.exe'; ramGB = 2 }) }; envs = @{ a = @{ lanes = @{ max = 1 } }; b = @{ lanes = @{ max = 1 } } } } } 8
$dfa = Invoke-TestScript $O setup -Services -Apply -Detect '{"ports":[3306],"procs":{"3306":"postgres"},"paths":{"3306":"C:/pg/postgres.exe"}}'; $dfc = Get-Content $cf -Raw | ConvertFrom-Json
Expect "setup -Services -Apply: lanes on defaults.services get their own port; the shared entry keeps 3306 ($((@($dfc.localEnv.defaults.services)[0]).port) a=$((@($dfc.localEnv.envs.a.services)[0]).port)/$($dfc.localEnv.envs.a.db.port) b=$((@($dfc.localEnv.envs.b.services)[0]).port)/$($dfc.localEnv.envs.b.db.port))" ((@($dfc.localEnv.defaults.services)[0]).port -eq 3306 -and (@($dfc.localEnv.envs.a.services)[0]).port -eq $dfc.localEnv.envs.a.db.port -and (@($dfc.localEnv.envs.b.services)[0]).port -eq $dfc.localEnv.envs.b.db.port -and (@($dfc.localEnv.envs.a.services)[0]).port -ne (@($dfc.localEnv.envs.b.services)[0]).port)
# kind by the start program (a service named "search" starting opensearch), the lane's own bundled-java listener = running, docker installed but down is said
Set-JsonFile $cf @{ localEnv = @{ envs = @{ a = @{ services = @(@{ name = 'search'; port = 9200; start = '"C:/x/bin/opensearch.bat" -E1'; ramGB = 1 }) } ; b = @{ services = @(@{ name = 'redis'; port = 6379; external = $true; ramGB = 1 }) } } } } 8
$kd = (Invoke-TestScript $O setup -Services -Json -Detect '{"ports":[9200],"procs":{"9200":"java"},"paths":{"9200":"C:\\x\\jdk\\bin\\java.exe"},"dockerUp":false}').out | ConvertFrom-Json
Expect "setup -Services: kind from the start program; the lane's own listener is running; docker down is said ($(($kd | ForEach-Object { "$($_.service)=$($_.kind)/$($_.decision)" }) -join ' '))" ((@($kd | Where-Object service -eq 'search')[0]).kind -eq 'elastic' -and (@($kd | Where-Object service -eq 'search')[0]).decision -eq 'running' -and (@($kd | Where-Object service -eq 'redis')[0]).why -match 'daemon is not running')
$sl = Invoke-TestScript $O setup -Check -Layer 1 -Quick
Expect 'setup -Check -Layer 1 -Quick runs no layer-5 probe (the health line stays cheap)' ($sl.out -notmatch 'L5\.')
# template: org kept, paths rewritten, owner-only dropped, secrets blanked, login stub names only, sized for 16 and 24 GB
$td = Join-Path $root 'tpl'; New-Item -ItemType Directory -Force $td | Out-Null; Set-JsonFile (Join-Path $td 'kit.local.json') $cfg 8; Set-JsonFile (Join-Path $td 'targets.local.json') @{ test = @{ url = 'https://t.example'; user = 'u1'; password = $SECRET } }
foreach ($g in 16, 24) {
  Remove-Item (Join-Path $k 'skills/pokey/targets.local.json') -ErrorAction SilentlyContinue
  $tp = Invoke-TestScript $O setup -FromTemplate (Join-Path $td 'kit.local.json') -Root 'D:/work/src' -Machine "{`"ramGB`":$g}" -Apply; $t = Get-Content $cf -Raw | ConvertFrom-Json; $stub = Get-Content (Join-Path $k 'skills/pokey/targets.local.json') -Raw
  Expect "setup -FromTemplate $g GB: paths to D:/work/src and this home, models.local dropped, secrets blanked, org keys kept ($($tp.code))" ($t.reposRoot -eq 'D:/work/src' -and $t.repos[1].checkout -eq 'D:/work/src/web' -and $t.worktreeRoots[0] -match '^D:/work/src-wt$|/src-wt$' -and $t.logs.path -like "$(($HOME -replace '\\', '/'))/logs" -and -not ($t.models.PSObject.Properties.Name -contains 'local') -and $t.tracker.token -eq '' -and $t.tracker.type -eq 'none' -and $t.localOnly[0] -eq 'rules/x.local.md')
  Expect "setup -FromTemplate $g GB: sized (pool $($t.pool.size), lanes $($t.localEnv.envs.rm.lanes.max)), runOn all cloud, an uninferable path is asked, nothing secret printed or written" ($t.pool.size -eq $(if ($g -eq 16) { 3 } else { 5 }) -and $t.localEnv.envs.rm.lanes.max -eq 1 -and $t.models.runOn.devy -eq 'cloud' -and $tp.out -match 'ASK path .*other\.dir' -and $tp.out -notmatch $SECRET -and ($stub -notmatch $SECRET) -and $stub -match '<fill>' -and $stub -match 'https://t.example' -and (Get-Content $cf -Raw) -notmatch $SECRET)
}
$cfg2 = @{
  reposRoot = 'C:/old/src'; worktreeRoots = @('C:/old/src/.wt'); gitHostType = 'gitlab'
  repos = @(@{ name = 'a'; checkout = 'C:/old/src/.wt/a-1' }, @{ name = 'b'; checkout = 'c:\old\src\b' })
  secrets = @{ jira = $SECRET }; tokens = @($SECRET); auth = @{ header = "Bearer $SECRET" }; webhook = "https://bot:$SECRET@example.test/hook"
  runtimes = @{ x = @{ up = 'pwsh -File C:/old/src/x.ps1 -Flag' } }; share = @{ dir = 'C:/Users/Public/share' }; other = @{ dir = 'E:/odd/place'; cmd = 'tool E:/odd/bin/t.exe' }
  models = @{ mode = 'cloud' }
}
$td2 = Join-Path $root 'tpl2'; New-Item -ItemType Directory -Force $td2 | Out-Null; Set-JsonFile (Join-Path $td2 'kit.local.json') $cfg2 8
Set-JsonFile (Join-Path $td2 'targets.local.json') @{ test = @{ url = 'https://t.example'; user = 'u1'; password = $SECRET; pin = 1234; otp = @{ seed = 5; label = 'x' }; codes = @(7, 8) } }
Remove-Item (Join-Path $k 'skills/pokey/targets.local.json') -ErrorAction SilentlyContinue
$t2 = Invoke-TestScript $O setup -FromTemplate (Join-Path $td2 'kit.local.json') -Root 'D:/work' -Machine '{"ramGB":16}' -Apply; $o2 = Get-Content $cf -Raw | ConvertFrom-Json; $st2 = Get-Content (Join-Path $k 'skills/pokey/targets.local.json') -Raw
Expect "setup -FromTemplate: a worktree root inside the repos root maps under the new root, not the drive root, in any slash form ($($o2.worktreeRoots[0]) | $($o2.repos[0].checkout) | $($o2.repos[1].checkout))" ($o2.worktreeRoots[0] -eq 'D:/work/.wt' -and $o2.repos[0].checkout -eq 'D:/work/.wt/a-1' -and $o2.repos[1].checkout -eq 'D:/work/b')
Expect 'setup -FromTemplate: a command line is rewritten, the shared Users folder is left, a path nobody can infer is asked (commands too)' ($o2.runtimes.x.up -eq 'pwsh -File D:/work/x.ps1 -Flag' -and $o2.share.dir -eq 'C:/Users/Public/share' -and $t2.out -match 'ASK path .*other\.dir' -and $t2.out -match 'ASK path .*other\.cmd')
Expect "setup -FromTemplate: a secret-named key holding an object, an array, a Bearer value or a URL with a password is blanked; no secret in the output or the file ($($t2.out -split "`n" -match 'blanked' -join ' '))" ($o2.secrets.jira -eq '' -and $o2.tokens[0] -eq '' -and $o2.auth.header -eq '' -and $o2.webhook -eq '' -and $t2.out -notmatch $SECRET -and (Get-Content $cf -Raw) -notmatch $SECRET)
Expect 'setup -FromTemplate: the login stub keeps names and urls only: numbers, bools, nested values and passwords become <fill>' ($st2 -match 'https://t.example' -and $st2 -match '"pin"' -and $st2 -match '"seed"' -and $st2 -notmatch '1234' -and $st2 -notmatch $SECRET -and $st2 -notmatch '"seed":\s*5')
# -Onboard: the template and its login stub come first, then setup and the check
Remove-Item (Join-Path $k 'skills/pokey/targets.local.json') -ErrorAction SilentlyContinue
$ob = Invoke-TestScript $O setup -Onboard -Template (Join-Path $td2 'kit.local.json') -Root 'D:/work' -Machine '{"ramGB":24}'; $st3 = Get-Content (Join-Path $k 'skills/pokey/targets.local.json') -Raw
Expect "setup -Onboard: template applied (24 GB preset), the owner's login names in the stub, then the check ran; no secret printed ($(($ob.out -split "`n" | Where-Object { $_ -match '^(template|preset|setup -Check)' }) -join ' | '))" ($ob.out -match 'preset: machine24' -and $ob.out -match 'setup -Check: \d+ missing' -and $st3 -match '"url"' -and $st3 -match '"pin"' -and $st3 -notmatch '1234' -and $ob.out -notmatch $SECRET)
# backup-local / restore-local: encrypted, no plaintext on disk, caches left out, newer files kept
Set-JsonFile $cf @{ localOnly = @('rules/x.local.md'); marker = 'PLAINTEXT-MARK' } 4
[IO.File]::WriteAllText((Join-Path $k 'rules/x.local.md'), 'org rule PLAINTEXT-MARK'); [IO.File]::WriteAllText((Join-Path $k 'ROLES.local.md'), 'roles PLAINTEXT-MARK')
[IO.File]::WriteAllText((Join-Path $k '.state/learning.jsonl'), '{"l":"PLAINTEXT-MARK"}'); [IO.File]::WriteAllText((Join-Path $k '.state/local-bench/big.txt'), 'bench PLAINTEXT-MARK')
$bk = Join-Path $root 'b.kcb'; $env:KIT_BACKUP_PASSPHRASE = 'correct horse 42'
$b1 = Invoke-TestScript $O backup-local -Out $bk; $raw = [IO.File]::ReadAllBytes($bk); $txt = [Text.Encoding]::UTF8.GetString($raw)
Expect "backup-local: encrypted file (KCB1), no plaintext or passphrase in the file or output, bench folder left out ($($b1.out.Trim()))" ($b1.code -eq 0 -and $txt.StartsWith('KCB1', 'Ordinal') -and $txt -notmatch 'PLAINTEXT-MARK' -and $b1.out -notmatch 'correct horse' -and $b1.out -notmatch 'PLAINTEXT-MARK' -and $b1.out -match '\d+ file')
$b2 = Invoke-TestScript $O backup-local -Out $bk
Expect 'backup-local: refuses to overwrite a file without -Force' ($b2.code -ne 0 -and $b2.out -match 'exists')
$keep = Get-Content (Join-Path $k 'ROLES.local.md') -Raw; Remove-Item (Join-Path $k 'ROLES.local.md'), (Join-Path $k 'rules/x.local.md'), (Join-Path $k '.state/learning.jsonl')
$r1 = Invoke-TestScript $O restore-local -In $bk
Expect "restore-local: files back with their contents ($($r1.out.Trim()))" ($r1.code -eq 0 -and (Get-Content (Join-Path $k 'ROLES.local.md') -Raw) -eq $keep -and (Test-Path (Join-Path $k '.state/learning.jsonl')) -and $r1.out -match '\d+ file')
(Get-Item (Join-Path $k 'ROLES.local.md')).LastWriteTime = (Get-Date).AddHours(2); [IO.File]::WriteAllText((Join-Path $k 'ROLES.local.md'), 'newer local edit'); (Get-Item (Join-Path $k 'ROLES.local.md')).LastWriteTime = (Get-Date).AddHours(2)
$r2 = Invoke-TestScript $O restore-local -In $bk
Expect 'restore-local: a newer file on disk is kept, listed, exit 1' ($r2.code -eq 1 -and (Get-Content (Join-Path $k 'ROLES.local.md') -Raw) -eq 'newer local edit' -and $r2.out -match 'ROLES.local.md')
$r3 = Invoke-TestScript $O restore-local -In $bk -Force
Expect 'restore-local -Force: overwrites it' ($r3.code -eq 0 -and (Get-Content (Join-Path $k 'ROLES.local.md') -Raw) -eq $keep)
$env:KIT_BACKUP_PASSPHRASE = 'wrong passphrase'; $r4 = Invoke-TestScript $O restore-local -In $bk -Force
Expect 'restore-local: a wrong passphrase fails without writing' ($r4.code -ne 0 -and $r4.out -match 'wrong passphrase')
$env:KIT_BACKUP_PASSPHRASE = 'correct horse 42'
$ft = Invoke-TestScript $O setup -FromTemplate $bk -Root 'D:/work' -Machine '{"ramGB":32}'
Expect "setup -FromTemplate <backup>: reads kit.local.json out of the sealed zip ($($ft.out.Trim() -replace '\s+', ' '))" ($ft.code -eq 0 -and $ft.out -match '^template:' -and $ft.out -match 'preset: machine32')
$evil = Join-Path $root 'evil.zip'; $zf = [IO.File]::Create($evil); $za = [IO.Compression.ZipArchive]::new($zf, 'Create'); $ze = $za.CreateEntry('../evil-setupchk.txt'); $zs = $ze.Open(); $zs.WriteByte(65); $zs.Dispose(); $za.Dispose(); $zf.Dispose()
$evilk = Join-Path $root 'evil.kcb'; $sealed = & (Join-Path $k 'skills/crafty/flagged.ps1') seal -Text $evil -To $evilk
$zr = Invoke-TestScript $O restore-local -In $evilk
Expect 'restore-local: an entry that climbs out of the kit (../) is refused, nothing written outside' ($zr.code -ne 0 -and $zr.out -match 'unsafe path' -and -not (Test-Path (Join-Path (Split-Path $k) 'evil-setupchk.txt')))
Remove-Item Env:KIT_BACKUP_PASSPHRASE
Complete-Tests
