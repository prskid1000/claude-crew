#Requires -Version 7
<#
kit-admin.tests.ps1: recover --fix keeps unmerged worktrees; release tags SemVer; budget raise steps x1.1 only over the
cap; cost lists every crew agent; learn lesson tools (-Lesson, -Bump, -Fixed, -History, -Stats; core tests the line without it); setup -BrowserPolicy (HKCU policies, model folders).
Usage: pwsh -NoProfile -File <kit>/tests/kit-admin.tests.ps1 (or tests/kit-tests.ps1 -Area kit-admin).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/bossy/adapters/kit-admin.ps1', 'skills/bossy/kit-admin.md', 'skills/bossy/kitbag_admin.py', 'skills/bossy/kitbag_scaffold.py', 'skills/bossy/kitbag_forget.py')   # copied into every New-TestKit kit
$root = Join-Path ([IO.Path]::GetTempPath()) "kit-admin-$PID"; $kc = New-GitKitCopy $root -Push
$KT = Join-Path $kc 'skills/bossy/kitbag.py'
# recover --fix never removes a detached worktree holding commits not on origin/main
$wt = Join-Path $root 'wt-detached'; git -C $kc worktree add -q --detach $wt 2>&1 | Out-Null
'work' | Set-Content (Join-Path $wt 'unmerged.txt'); git -C $wt add unmerged.txt; git -C $wt commit -q -m 'feat: unmerged work'
Get-ChildItem $wt -Force | ForEach-Object { $_.LastWriteTime = (Get-Date).AddHours(-5) }   # idle, like a forgotten worktree
'# resume' | Set-Content (Join-Path (TkPath $kc launches -Create) 'wf-x.resume.md'); '{}' | Set-Content (Join-Path (TkPath $kc launches) 'args-buildy-x.json')
$out = & $py -X utf8 $KT audit recover --fix --kit $kc 2>&1 | Out-String
Expect 'kit-admin: recover --fix keeps a detached worktree with unmerged commits (listed as RECOVER-HALF); a resume brief or workflow args file is no launch record' ((Test-Path (Join-Path $wt 'unmerged.txt')) -and $out -match 'RECOVER-HALF' -and $out -notmatch 'wf-x\.resume\.md|args-buildy-x')
git -C $kc worktree remove --force $wt 2>&1 | Out-Null
# kitMirrors (2026-12-02: a second remote drifted 15 commits unseen): a never-pushed or behind mirror is flagged, supervise -AutoFix
# pushes origin/main to it fast-forward; a mirror with its own commits is flagged diverged and never pushed
git init -q --bare "$root/mirror.git"; git -C $kc remote add mir "$root/mirror.git"; Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ kitMirrors = @('mir', 'origin') }
$mf = Join-Path $root 'mirror.ps1'; Set-Content $mf -Encoding utf8 @'
$null = . $args[0] 6>$null; $kc = $args[1]; $mr = "$($args[2])/mirror.git"; $mh = { "$(git -C $mr rev-parse -q --verify refs/heads/main 2>$null)".Trim() }; $oh = { "$(git -C $kc rev-parse refs/remotes/origin/main)".Trim() }
$w0 = @(Get-KitSuperviseFlagsMirror); $h0 = @(Get-KitHealthLinesMirror); $f1 = @(Get-KitSuperviseFlagsMirror -AutoFix)
"first:$($w0.Count -eq 1 -and $w0[0].level -eq 'WATCH' -and $w0[0].what -match '^KIT MIRROR: kit mirror mir never pushed' -and $h0.Count -eq 1 -and $f1.Count -eq 1 -and $f1[0].what -match '^auto-fixed: kit mirror pushed mir' -and (& $mh) -eq (& $oh) -and -not @(Get-KitHealthLinesMirror).Count)"
git -C $kc update-ref refs/remotes/origin/main (git -C $kc commit-tree -m 'chore: next' -p (& $oh) "$(& $oh)^{tree}"); $b0 = @(Get-KitMirrorState)[0]; $f2 = @(Get-KitSuperviseFlagsMirror -AutoFix)
"behind:$($b0.state -eq 'behind' -and $b0.behind -eq 1 -and $f2.Count -eq 1 -and $f2[0].level -eq 'INFO' -and (& $mh) -eq (& $oh))"
$own = git -C $mr -c user.name=t -c user.email=t@t.invalid commit-tree -m 'feat: its own' -p (& $mh) "$(& $mh)^{tree}"; git -C $mr update-ref refs/heads/main $own; git -C $kc fetch -q mir
git -C $kc update-ref refs/remotes/origin/main (git -C $kc commit-tree -m 'chore: third' -p (& $oh) "$(& $oh)^{tree}"); $f3 = @(Get-KitSuperviseFlagsMirror -AutoFix)
"diverged:$($f3.Count -eq 1 -and $f3[0].level -eq 'WATCH' -and $f3[0].what -match 'diverged from origin/main \(1 of its own, 1 behind\)' -and $f3[0].action -match 'never a force push' -and (& $mh) -eq $own)"
'@
$om = git -C $kc rev-parse refs/remotes/origin/main; $mir = @(pwsh @np $mf (Join-Path $kc 'skills/bossy/bossy.ps1') $kc $root 2>&1)
Expect-Each $mir 'kit mirror: #' @('first', 'behind', 'diverged') -Show 8
git -C $kc update-ref refs/remotes/origin/main $om; git -C $kc remote remove mir; Remove-Item (Join-Path $kc 'skills/crafty/kit.local.json')
# config: a vendor adapter's tracker name counts (adapter:tracker/<name>), a local file with no example (swarm.config.json) is no CONFIG-FILE; scan: sub-keys named plainly in a README row are documented
$cad = Join-Path $kc 'skills/crafty/adapters'; New-Item -ItemType Directory -Force $cad, (Join-Path $kc 'skills/phoney') | Out-Null; '# adapter:tracker/zzt' | Set-Content (Join-Path $cad 'tracker_zzt.ps1')
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' } }; '{"lanes": []}' | Set-Content (Join-Path $kc 'skills/phoney/swarm.config.json')
$cfo = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String; $sco = & $py -X utf8 $KT audit scan --kit $kc 2>&1 | Out-String
Expect "kit-admin: config knows vendor tracker names and example-less local files; scan reads plain sub-keys ($(($cfo + $sco) -split "`n" -match 'CONFIG-(VALUE|FILE|UNDOC)' -join ' '))" ($cfo -notmatch 'CONFIG-VALUE.+tracker\.type|CONFIG-FILE.+swarm' -and $sco -notmatch 'CONFIG-UNDOC kit\.example\.json supervise\.heartbeatMinutes')
# an ssh deploy row with no key reads deploy.ssh.key from the personal layer (a missing file = CONFIG-VALUE); none anywhere = CONFIG-NEED
$skPf = Join-Path $kc 'skills/crafty/kit.personal.local.json'; Set-JsonFile $skPf @{ deploy = @{ ssh = @{ key = '~/no-such-kit-key.pem' } } }
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' }; repos = @(@{ name = 'sk'; deploys = @(@{ target = 'sk-test'; production = $false; ssh = @{ host = 'u@h'; repoDir = '/r'; appDir = '/a' } }) }) }
$skOn = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String; Remove-Item $skPf; $skOff = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String
Expect "kit-admin: ssh.key falls back to the personal deploy.ssh.key ($(($skOn + $skOff) -split "`n" -match 'ssh\.key' -join ' '))" ($skOn -match 'CONFIG-VALUE.+ssh\.key' -and $skOn -notmatch 'CONFIG-NEED.+ssh\.key' -and $skOff -match 'CONFIG-NEED.+ssh\.key')
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' } }; $null = & $py -X utf8 $KT audit config --kit $kc --ack-caps 2>&1   # caps baseline back to before this block
# capabilities: the first config run writes the baseline; a capability on there and off now = ACT CAPS-LOST (gains pass)
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' }; devices = @{ type = 'android' }; migrations = @{ tool = 'liquibase' } }
$cp1 = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' }; migrations = @{ tool = 'liquibase' }; reports = @{ type = 'html' } }
$cp2 = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String
Expect "kit-admin: CAPS lists each capability; one switched off since the baseline = CAPS-LOST, a gain passes ($(($cp2 -split "`n" -match 'CAPS') -join ' '))" ($cp1 -match 'INFO CAPS .*phones=android' -and $cp1 -notmatch 'CAPS-LOST' -and
  $cp2 -match 'ACT\s+CAPS-LOST\s+kit\.local\.json phones' -and $cp2 -notmatch 'CAPS-LOST.*(docStore|migrations)' -and ((& $py -X utf8 $KT audit config --kit $kc --ack-caps 2>&1 | Out-String) -match 'CAPS-LOST') -and
  ((& $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String) -notmatch 'CAPS-LOST'))
# a per-repo migrations.tool counts as the capability (top level unset)
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' }; migrations = @{ tool = 'liquibase' }; reports = @{ type = 'html' }; repos = @(@{ name = 'jv'; migrations = @{ tool = 'liquibase' } }) }
$cpRepoTool = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' }; reports = @{ type = 'html' }; repos = @(@{ name = 'jv'; migrations = @{ tool = 'liquibase' } }) }
$cpRepoOnly = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String
Expect "kit-admin: CAPS migrations reads repos[].migrations.tool ($(($cpRepoOnly -split "`n" -match 'CAPS') -join ' '))" ($cpRepoTool -match 'migrations=liquibase' -and $cpRepoOnly -match 'migrations=liquibase' -and $cpRepoOnly -notmatch 'CAPS-LOST.*migrations')
# the org layer counts: a capability and orgTerms set only there are no CAPS-LOST / CONFIG-NEED (2026-12-03: 8 false CAPS-LOST)
$null = New-Item -ItemType Directory -Force (Join-Path $kc 'org'); Set-JsonFile (Join-Path $kc 'org/kit.org.json') @{ devices = @{ type = 'android' }; orgTerms = @('Acmeorg') }
$env:KIT_ORG_DIR = Join-Path $kc 'org'; $cpOrg = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String; Remove-Item Env:KIT_ORG_DIR; Remove-Item -Recurse -Force (Join-Path $kc 'org'); $null = & $py -X utf8 $KT audit config --kit $kc --ack-caps 2>&1
Expect "kit-admin: audit config resolves the org layer ($(($cpOrg -split "`n" -match 'CAPS|orgTerms') -join ' '))" ($cpOrg -match 'INFO CAPS .*phones=android' -and $cpOrg -notmatch 'CAPS-LOST' -and $cpOrg -notmatch 'CONFIG-NEED.+orgTerms')
# a lane entry <base>-<bird> takes its lane's URLs and the base's logins (pokey.ps1 Resolve-PokeyTarget): no false CONFIG-NEED (2026-12-03)
$tgF = Join-Path $kc 'skills/pokey/targets.local.json'; Set-JsonFile $tgF @{ targets = @{ 'loc-shop' = @{ web = 'http://localhost:1'; users = @{ a = @('a', 'b') } }; 'loc-shop-osprey' = @{}; 'loc-shop-aitest' = @{}; 'lone' = @{} } }
$tgOut = & $py -X utf8 $KT audit config --kit $kc 2>&1 | Out-String; Remove-Item $tgF
Expect "kit-admin: a local lane target entry (a pool bird) needs no URL or login of its own; a lone or non-bird entry does ($(($tgOut -split "`n" -match 'targets\.') -join ' '))" ($tgOut -notmatch 'loc-shop-osprey' -and $tgOut -match 'CONFIG-NEED targets\.local\.json targets\.lone:' -and $tgOut -match 'CONFIG-NEED targets\.local\.json targets\.loc-shop-aitest:')
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' }; repos = @(@{ name = 'pycode'; deploys = @(@{ target = 'pyx-staging' }) }); deploy = @{ triggers = @{ pyx = 'auto'; pycode = 'auto'; ghost = 'auto' } } }
$ctr = @((& $py -X utf8 $KT audit config --kit $kc 2>&1) -match 'CONFIG-TRIGGER')
Set-JsonFile (Join-Path $kc 'skills/crafty/kit.local.json') @{ tracker = @{ type = 'zzt' }; repos = @(@{ name = 'web'; linkFromByTarget = @{ 'rel/v2' = @("$root/_deps-web-rel-v2", "$root/_deps-web-rel-v2-shop", "$root/_deps-w-rel") } }) }
$cdn = @((& $py -X utf8 $KT audit config --kit $kc 2>&1) -match 'CONFIG-DEPNAME')
Expect "kit-admin: audit config names a dependency store off the standard _deps-<repo>-<target>[-<product>], the two on it pass ($($cdn -join ' '))" ($cdn.Count -eq 1 -and "$cdn" -match 'INFO +CONFIG-DEPNAME.+store _deps-w-rel is not named _deps-web-rel-v2\[-<product>\]')
Expect "kit-admin: audit config warns a deploy.triggers key that matches no env, env group or repo ($($ctr -join ' '))" ($ctr.Count -eq 1 -and "$ctr" -match 'deploy\.triggers\.ghost')
Remove-Item (Join-Path $kc '.state/caps-baseline.json') -ErrorAction SilentlyContinue
Remove-Item (Join-Path $cad 'tracker_zzt.ps1'), (Join-Path $kc 'skills/crafty/kit.local.json'), (Join-Path $kc 'skills/phoney/swarm.config.json') -ErrorAction SilentlyContinue
# prepush: a pushed git-ignored file = LOCAL FILE; a file an old `# kitbag <kind> <name>` exclude block lists (now tracked) is not
$ad = Join-Path $kc 'skills/bossy/adapters'; New-Item -ItemType Directory -Force $ad, (Join-Path $kc 'notes') | Out-Null
Copy-Item (Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/adapters/kit-admin.ps1') $ad
$xf = git -C $kc rev-parse --path-format=absolute --git-path info/exclude
Add-Content $xf "`n`n/notes/l.txt`n`n# kitbag part old-x`n/notes/g.txt`n# kitbag part end"
$base = git -C $kc rev-parse HEAD; 'l' | Set-Content (Join-Path $kc 'notes/l.txt'); 'g' | Set-Content (Join-Path $kc 'notes/g.txt'); git -C $kc add -f notes/l.txt notes/g.txt; git -C $kc commit -qm 'feat: notes'
$pp = "refs/heads/main $(git -C $kc rev-parse HEAD) refs/heads/main $base" | pwsh -NoProfile -File (Join-Path $kc 'skills/bossy/bossy.ps1') prepush 2>&1 | Out-String
Expect "kit-admin: prepush flags a git-ignored file, not one an old kitbag exclude block lists ($(($pp -split "`n" | Where-Object { $_ -match 'LOCAL FILE' }) -join ' '))" ($pp -match 'LOCAL FILE\s+notes/l\.txt' -and $pp -notmatch 'notes/g\.txt')
Add-Content $xf '/notes/none.txt'; $asu = & $py -X utf8 $KT audit setup --kit $kc 2>&1 | Out-String
Expect "kit-admin: audit setup names an exclude line hiding a tracked file (fix: bossy.ps1 setup) and one not in localOnly" ($asu -match 'SETUP-INSTALL.+line /notes/l\.txt hides tracked file\(s\) notes/l\.txt.+bossy\.ps1 setup' -and $asu -match 'SETUP-EXCLUDE.+line /notes/none\.txt is not in kit\.local\.json localOnly')
git -C $kc reset -q --hard $base
# prepush (owner 2026-11-19: tests are the agent's, before it commits and pushes): a push to main never runs the kit tests
$env:FAKE_RAN = Join-Path $root 'ran.txt'; Set-Content (Join-Path $kc 'tests/kit-tests.ps1') @'
"$args" | Add-Content $env:FAKE_RAN; if ($env:FAKE_HANG) { '  a done (1 s)'; Start-Sleep 60 }
if ($env:FAKE_GREEN -and $env:KIT_TESTS_WIDE -eq '1') { '0 failure(s) in 1 area(s), 1 s'; exit 0 }
'Failed checks:'; '  [x] y'; '1 failure(s) in 1 area(s), 1 s'; exit 1
'@
git -C $kc commit -qam 'test: fake runner'; $hd = git -C $kc rev-parse HEAD; $snap = $env:KIT_TESTS_SNAPSHOT; Remove-Item Env:KIT_TESTS_SNAPSHOT
$pr = "refs/heads/main $hd refs/heads/main $base" | pwsh @np (Join-Path $kc 'skills/bossy/bossy.ps1') prepush 2>&1 | Out-String; $prc = $LASTEXITCODE
Expect "kit-admin: prepush to main runs no kit tests, passes a clean push ($prc)" ($prc -eq 0 -and -not (Test-Path $env:FAKE_RAN) -and $pr -notmatch 'TESTS')
# impact gate (kit/* branch): no receipt -> commit refused; flow --impact writes one with the staged blob -> the gate passes; a push to
# main needs a pass record of its tree per receipt area; KIT_IMPACT_OK must name a decision, then passes and is logged
$Ob = Join-Path $kc 'skills/bossy/bossy.ps1'; $igF = 'skills/bossy/kit-admin.md'; git -C $kc checkout -q -b kit/gate
'gate edit' | Add-Content (Join-Path $kc $igF); git -C $kc add -- $igF; $igB = "$(git -C $kc rev-parse ":$igF")".Trim()
$ig1 = pwsh @np $Ob precommit 2>&1 | Out-String
$igR = & $py -X utf8 $KT flow $kc --impact $igF 2>&1 | Out-String; $igRf = Join-Path (TkPath $kc work) 'impact/kit-gate.json'
$ig2 = pwsh @np $Ob precommit 2>&1 | Out-String
Expect "kit-admin: impact gate refuses a staged file with no receipt, passes once flow --impact wrote it ($(($igR -split "`n" -match '^receipt') -join ''))" ($ig1 -match 'impact gate:[\s\S]*no impact receipt .*for 1 commit file\(s\).+kit-admin\.md' -and (Get-Content $igRf -Raw) -match [regex]::Escape($igB) -and $ig2 -notmatch 'impact gate')
git -C $kc commit -qm 'docs: gate edit'; $igH = "$(git -C $kc rev-parse HEAD)".Trim(); $igT = "$(git -C $kc rev-parse 'HEAD^{tree}')".Trim(); $igBase = "$(git -C $kc rev-parse HEAD~1)".Trim()
Set-JsonFile $igRf @{ receipts = @(@{ files = @{ $igF = $igB }; areas = @('kit-admin') }) }
$igPush = { "refs/heads/kit/gate $igH refs/heads/main $igBase" | pwsh @np $Ob prepush 2>&1 | Out-String }
$ip1 = & $igPush; $ip1c = $LASTEXITCODE; $igLog = Join-Path (TkPath $kc logs -Create) 'kit-tests-areas.jsonl'
# a base tree pass (kit-admin.md differs) never counts; one differing in an unmapped file does (its name built at run time: this test text names no such file)
$env:GIT_INDEX_FILE = Join-Path $root 'ig.index'; git -C $kc read-tree $igH; $igX = 'x' | git -C $kc hash-object -w --stdin; git -C $kc update-index --add --cacheinfo "100644,$igX,z$PID.txt"; $igO = "$(git -C $kc write-tree)".Trim(); Remove-Item Env:GIT_INDEX_FILE
Add-Content $igLog (@{ tree = "$(git -C $kc rev-parse "$igBase^{tree}")".Trim(); clean = $true; areas = @{ 'kit-admin' = 'pass' } } | ConvertTo-Json -Compress); $ip5 = & $igPush; $ip5c = $LASTEXITCODE
# tidy-12: a differing file its test names: no; dirty: yes
$env:GIT_INDEX_FILE = Join-Path $root 'ig.index'; git -C $kc read-tree $igH; git -C $kc update-index --add --cacheinfo "100644,$igX,skills/bossy/bossy.ps1"; $igM = "$(git -C $kc write-tree)".Trim(); Remove-Item Env:GIT_INDEX_FILE
Add-Content $igLog (@{ tree = $igM; clean = $true; areas = @{ 'kit-admin' = 'pass' } } | ConvertTo-Json -Compress); $ip8 = & $igPush; $ip8c = $LASTEXITCODE
Add-Content $igLog (@{ tree = $igO; clean = $false; areas = @{ 'kit-admin' = 'pass' } } | ConvertTo-Json -Compress); $ip2 = & $igPush; $ip2c = $LASTEXITCODE
Remove-Item $igLog; $env:KIT_IMPACT_OK = 'dec-none'; $ip3 = & $igPush; $ip3c = $LASTEXITCODE
Set-JsonFile (Join-Path (TkPath $kc decisions -Create) 'dec-pend.json') @{ status = 'pending'; by = '' }; $env:KIT_IMPACT_OK = 'dec-pend'; $ip6 = & $igPush; $ip6c = $LASTEXITCODE
Set-JsonFile (Join-Path (TkPath $kc decisions) 'dec-gate.json') @{ status = 'answered'; by = 'owner' }; $env:KIT_IMPACT_OK = 'dec-gate'; $ip4 = & $igPush; $ip4c = $LASTEXITCODE; Remove-Item Env:KIT_IMPACT_OK
$igG = @(Get-ChildItem (TkPath $kc audit) -Recurse -Filter guard.jsonl -ErrorAction SilentlyContinue | Get-Content) -match 'kit-impact-ok.+dec-gate'
$igNo = 'no green kit-tests run of this tree for area\(s\) kit-admin'
Expect "kit-admin: impact gate push: refused without a green run of this tree (or differing elsewhere); KIT_IMPACT_OK needs an owner answer ($ip1c $ip5c $ip8c $ip2c $ip3c $ip6c $ip4c)" ("$ip1c$ip5c$ip8c$ip6c" -eq '1111' -and $ip8 -match $igNo -and $ip1 -match $igNo -and $ip2c -eq 0 -and $ip3c -eq 1 -and $ip3 -match 'KIT_IMPACT_OK=dec-none names no answered owner decision' -and $ip4c -eq 0 -and $igG.Count -eq 1)
# a mirror push of commits already on origin/main (git push <other remote> main:main) is not gated again
git -C $kc push -q origin kit/gate:main 2>&1 | Out-Null; git -C $kc fetch -q origin; $ip7 = & $igPush; $ip7c = $LASTEXITCODE
Expect "kit-admin: impact gate skips a push of commits origin/main already has ($ip7c)" ($ip7c -eq 0 -and $ip7 -notmatch 'IMPACT')
# --impact-diff: a rename (both paths), a deletion (blob ''), an untracked file; the staged result passes the commit gate
git -C $kc mv LICENSE LICENSE.txt; git -C $kc rm -q .gitattributes; 'n' | Set-Content (Join-Path $kc 'notes-new.txt')
$idf = & $py -X utf8 $KT flow $kc --impact-diff --base origin/main 2>&1 | Out-String; git -C $kc add -A; $ig3 = pwsh @np $Ob precommit 2>&1 | Out-String
$idr = @((Get-Content $igRf -Raw | ConvertFrom-Json -AsHashtable).receipts)[-1]
Expect "kit-admin: flow --impact-diff receipts a rename's both paths, a deletion, an untracked file; the commit gate passes ($(($idf -split "`n" -match '^impact-diff') -join ''))" ($idr.files.ContainsKey('LICENSE') -and $idr.files['LICENSE'] -eq '' -and $idr.files['LICENSE.txt'] -and $idr.files['.gitattributes'] -eq '' -and $idr.files['notes-new.txt'] -and $idr.fileAreas.ContainsKey('notes-new.txt') -and $ig3 -notmatch 'impact gate|PreCommit FAILED')
# owner 2026-12-01 (gate follow-ups): a doc maps only to the areas naming it; a code file no area names is a gate hit (its name
# is built: written here it would be named by this area)
$zzRel = 'skills/bossy/zz-' + 'untested.ps1'; '# x' | Set-Content (Join-Path $kc $zzRel); 'doc' | Add-Content (Join-Path $kc 'README.md')
$null = & $py -X utf8 $KT flow $kc --impact-diff --base origin/main 2>&1; git -C $kc add -A; $ig8 = pwsh @np $Ob precommit 2>&1 | Out-String
$idr2 = @((Get-Content $igRf -Raw | ConvertFrom-Json -AsHashtable).receipts)[-1]; $rmA = @($idr2.fileAreas['README.md'] | Where-Object { $_ })
$rmBad = @($rmA | Where-Object { -not (Select-String -LiteralPath (Join-Path $src "tests/$_.tests.ps1") -SimpleMatch 'README.md' -Quiet -ErrorAction SilentlyContinue) })
Expect "kit-admin: impact gate: a doc's receipt areas are only those naming it ($($rmA -join ',')), a code file no area names is refused ($(@($ig8 -split "`n" -match 'IMPACT|FAILED') -join ' / '))" ($ig8 -match "no test area picked for 1 code file\(s\) \($([regex]::Escape($zzRel))\)" -and $idr2.fileAreas.ContainsKey('README.md') -and -not $rmBad.Count)
# one gate path rule: a relative CLAUDE_RUNTIME resolves the same in the gate (Get-KitMainPath) and the receipts (kitbag.py kit_path)
$rtOld = (Get-Item Env:CLAUDE_RUNTIME -ErrorAction SilentlyContinue).Value; Set-Item Env:CLAUDE_RUNTIME 'rtx'
$rtPs = pwsh -NoProfile -Command ". '$Ob' 6>`$null; Get-KitMainPath logs" 2>&1 | Select-Object -Last 1
$rtPy = & $py -X utf8 -c "import sys; sys.path.insert(0, sys.argv[1]); import kitbag; print(kitbag.kit_path('logs', kit=sys.argv[2]))" (Join-Path $kc 'skills/bossy') $kc 2>&1 | Select-Object -Last 1
if ($rtOld) { Set-Item Env:CLAUDE_RUNTIME $rtOld } else { Remove-Item Env:CLAUDE_RUNTIME }
Expect "kit-admin: gate and receipts share one runtime rule under CLAUDE_RUNTIME ($rtPs | $rtPy)" ("$rtPs".Trim() -and [IO.Path]::GetFullPath("$rtPs".Trim()).TrimEnd('\', '/') -eq [IO.Path]::GetFullPath("$rtPy".Trim()).TrimEnd('\', '/') -and "$rtPs" -match 'rtx')
git -C $kc reset -q --hard; git -C $kc clean -qfd -- notes-new.txt; git -C $kc checkout -q main; git -C $kc branch -qD kit/gate
# the pick (owner 2026-12-01, rule-full-near): a hub's changed function -> the areas naming its parts, not every area naming the hub; a test
# file -> its area; a doc many areas name -> none; a kit.example.json key -> the areas naming it; the push gate asks exactly that pick
git -C $kc checkout -q -b kit/pick; $pkCr = Join-Path $kc 'skills/crafty/crafty.ps1'; $pkT = [IO.File]::ReadAllText($pkCr); $pkNl = if ($pkT.Contains("`r`n")) { "`r`n" } else { "`n" }
[IO.File]::WriteAllText($pkCr, ([regex]'(?m)^(function Invoke-Guard\b[^\r\n]*\r?\n)').Replace($pkT, "`$1  # pick probe$pkNl", 1))
$pkX = Join-Path $kc 'skills/crafty/kit.example.json'; [IO.File]::WriteAllText($pkX, ([IO.File]::ReadAllText($pkX) -replace '"worktreeRoots":', '"worktreeRoots" :'))
Add-Content (Join-Path $kc 'tests/naming.tests.ps1') '# probe'
$pkJ = & $py -X utf8 $KT flow $kc --impact-diff --json 2>$null | Select-Object -Last 1 | ConvertFrom-Json
git -C $kc add -A; git -C $kc commit -qm 'test: pick'; $pkH = "$(git -C $kc rev-parse HEAD)".Trim(); $pkB = "$(git -C $kc rev-parse main)".Trim()
$pkP = "refs/heads/kit/pick $pkH refs/heads/main $pkB" | pwsh @np $Ob prepush 2>&1 | Out-String
$pkFa = @((Get-Content (Join-Path (TkPath $kc work) 'impact/kit-pick.json') -Raw | ConvertFrom-Json -AsHashtable).receipts)[-1].fileAreas
$pkGate = if ($pkP -match 'for area\(s\) (.+?): pwsh') { (@($Matches[1] -split ',\s*') | Sort-Object) -join ',' }; $pkHub = @($pkFa['skills/crafty/crafty.ps1'])
$pkNm = @($pkFa['tests/naming.tests.ps1']); $pkKx = @($pkFa['skills/crafty/kit.example.json'])
Expect "kit-admin: flow --impact-diff picks a hub's changed function's areas, a test file's area, a kit.example.json key's areas; the push gate asks that pick (hub $($pkHub -join ',') · test $($pkNm -join ',') · key $($pkKx -join ',') · gate same $($pkGate -eq ((@($pkJ.areas) | Sort-Object) -join ',')))" ($pkHub -contains 'guard' -and $pkHub.Count -le 20 -and @($pkJ.why -match '^skills/crafty/crafty\.ps1: hub \(\d+ areas').Count -and $pkNm -contains 'naming' -and $pkNm.Count -le 10 -and $pkKx.Count -and $pkKx.Count -le 10 -and $pkGate -eq ((@($pkJ.areas) | Sort-Object) -join ','))
git -C $kc checkout -q main; git -C $kc branch -qD kit/pick
# a pointer-only rewrite in a hub (a README pointer: 77 areas once): only the areas quoting a changed pointer
[IO.File]::WriteAllText($pkCr, $pkT.Replace('docs/reference/adapters.md', 'docs/reference/hosts.md')); $ptJ = & $py -X utf8 $KT flow $kc --impact-diff --json 2>$null | Select-Object -Last 1 | ConvertFrom-Json; git -C $kc checkout -q -- skills/crafty/crafty.ps1
Expect "kit-admin: flow --impact-diff on a pointer-only edit picks only the areas quoting the pointer ($(@($ptJ.areas) -join ',') | $(@($ptJ.why) -join ' '))" (@($ptJ.areas).Count -and -not @($ptJ.areas | Where-Object { $_ -notin 'adapters', 'sessions', 'kit-admin' }).Count -and @($ptJ.why -match '^skills/crafty/crafty\.ps1: pointer-only edit').Count)
$ptPy = @'
import sys; sys.path.insert(0, sys.argv[1]); import kitbag as K; P = K.plugin('flow').pointer_lines
print([P(['f = h[n](a, b)'], ['f = h[n](a, c)']), P(['p = join(k, "README.md")'], ['p = join(k, "SETUP.md")']), bool(P(['# README "Adapters" caps'], ['# docs/reference/adapters.md caps'])), bool(P(['see [a](README.md#x)'], ['see [a](SETUP.md#y)']))])
'@
$ptM = "$(& $py -X utf8 -c $ptPy (Split-Path $KT) 2>&1)"
Expect "kit-admin: pointer mask: an index-then-call or a doc path literal is code; a comment pointer and a markdown link are pointers ($ptM)" ($ptM -eq '[None, None, True, True]')
# kitty-kit-5: no merge-base (no origin/main): the working-tree diff against HEAD, with a WARN; never exit 2
Add-Content (Join-Path $kc 'tests/naming.tests.ps1') '# probe2'; $nbO = @(& $py -X utf8 $KT flow $kc --impact-diff --base no/such --json 2>&1); $nbC = $LASTEXITCODE; git -C $kc checkout -q -- tests/naming.tests.ps1
$nbJ = try { $nbO[-1] | ConvertFrom-Json } catch { $null }
Expect "kit-admin: flow --impact-diff with no merge-base picks from the working-tree diff (exit $nbC, $($nbJ.base), $(@($nbJ.areas) -join ','))" ($nbC -eq 0 -and @($nbJ.why)[0] -match '^WARN no merge-base with no/such' -and @($nbJ.areas) -contains 'naming' -and $nbJ.changed -eq 1)
# the stable tier (owner 2026-12-03, kitbag_tests.py): a stable area only the graph picks waits for the weekly full run; the area naming the file runs; tier off: both
$stH = Join-Path $kc '.state/kit-tests/history.jsonl'; $null = New-Item -ItemType Directory -Force (Split-Path $stH); $stN = (Get-Date).ToUniversalTime()
@(foreach ($sa in 'local-env-4', 'crafty-check-slow', 'disk-writes') { foreach ($si in 0..19) { @{ at = $stN.AddDays(-15 + $si * 0.75).ToString('o'); tr = "t$si"; k = 'pick'; a = $sa; s = 9; x = 0 } | ConvertTo-Json -Compress } }) | Set-Content $stH
$env:KIT_PARAM_KITTESTS_STABLERUNS = '20'; $env:KIT_PARAM_KITTESTS_STABLEDAYS = '14'; Add-Content (Join-Path $kc 'skills/crafty/adapters/check-stamps.ps1') '# tier probe'
$stJ = & $py -X utf8 $KT flow $kc --impact-diff --json 2>$null | Select-Object -Last 1 | ConvertFrom-Json; $env:KIT_TESTS_TIER = 'off'
$stOff = & $py -X utf8 $KT flow $kc --impact-diff --json 2>$null | Select-Object -Last 1 | ConvertFrom-Json; Remove-Item Env:KIT_TESTS_TIER, Env:KIT_PARAM_KITTESTS_STABLERUNS, Env:KIT_PARAM_KITTESTS_STABLEDAYS
git -C $kc checkout -q -- skills/crafty/adapters/check-stamps.ps1; Remove-Item $stH
Expect "kit-admin: stable tier: a stable graph-only area skipped with a why line, the stable area naming the file runs; tier off: all ($(@($stJ.areas) -join ',') | $(@($stOff.areas) -join ','))" (@($stJ.areas) -contains 'disk-writes' -and @($stJ.areas) -notcontains 'local-env-4' -and @($stJ.areas) -notcontains 'crafty-check-slow' -and
  @($stJ.why -match '^skills/crafty/adapters/check-stamps\.ps1: stable tier, graph only, weekly full run: crafty-check-slow,local-env-4$').Count -and @($stOff.areas) -contains 'local-env-4' -and @($stOff.areas) -contains 'crafty-check-slow')
# tests.policy (docs/reference/test-policy.md): a coverage map picks the areas whose checks ran the changed function (+ guards);
# a new function no check runs or names is a GAP in the receipt, and the push gate blocks under gapTargetPct (COVER-GAP)
$cvF = Join-Path $kc 'skills/crafty/adapters/check-stamps.ps1'; $cvT = [IO.File]::ReadAllText($cvF)
$cvFn = @([Management.Automation.Language.Parser]::ParseInput($cvT, [ref]$null, [ref]$null).FindAll({ param($x) $x -is [Management.Automation.Language.FunctionDefinitionAst] }, $true))[0]
$cvLn = $cvT -split "`n"; $cvLn[$cvFn.Extent.StartLineNumber - 1] = $cvLn[$cvFn.Extent.StartLineNumber - 1].TrimEnd("`r") + " # cover probe`r"; [IO.File]::WriteAllText($cvF, $cvLn -join "`n")
$cvM = Join-Path $kc '.state/kit-tests/coverage-kit.json'; $null = New-Item -ItemType Directory -Force (Split-Path $cvM)
@{ v = 1; at = '2026-12-03T00:00:00Z'; tree = 't'; project = 'kit'; units = @("skills/crafty/adapters/check-stamps.ps1#$($cvFn.Name)", 'skills/crafty/lib.ps1#Get-KitPath'); known = 4; tests = @{ c1 = @(0); c2 = @(1) }; names = @{ c1 = 'probe check'; c2 = 'other' }; area = @{ c1 = 'naming'; c2 = 'disk-writes' } } | ConvertTo-Json -Depth 4 | Set-Content $cvM
$cvJ = & $py -X utf8 $KT flow $kc --impact-diff --json 2>$null | Select-Object -Last 1 | ConvertFrom-Json
$cvN = 'Get-Cover' + 'ProbeZq'; Add-Content $cvF "function $cvN {`n  1`n}"   # built at run time: no test text names it
git -C $kc checkout -q -b kit/cover; $cvG = & $py -X utf8 $KT flow $kc --impact-diff --json 2>$null | Select-Object -Last 1 | ConvertFrom-Json
git -C $kc add -A; git -C $kc commit -qm 'test: cover'; $cvP = "refs/heads/kit/cover $("$(git -C $kc rev-parse HEAD)".Trim()) refs/heads/main $("$(git -C $kc rev-parse main)".Trim())" | pwsh @np $Ob prepush 2>&1 | Out-String
# a later one-file receipt (flow --impact <file>, no gap) never stands for the push: the older gap receipt no longer holds the file
Add-Content $cvF "function ${cvN}2 {`n  2`n}"; $null = & $py -X utf8 $KT flow $kc --impact skills/crafty/adapters/check-stamps.ps1 2>$null
git -C $kc add -A; git -C $kc commit -qm 'test: cover 2'; $cvS = "refs/heads/kit/cover $("$(git -C $kc rev-parse HEAD)".Trim()) refs/heads/main $("$(git -C $kc rev-parse main)".Trim())" | pwsh @np $Ob prepush 2>&1 | Out-String
git -C $kc checkout -q main; git -C $kc branch -qD kit/cover; Remove-Item $cvM
Expect "kit-admin: tests.policy: a one-file receipt after the gap receipt -> COVER-GAP asks for impact-diff, no stale gap passes ($(($cvS -split "`n" | Where-Object { $_ -match 'COVER-GAP|IMPACT ' }) -join ' / '))" ($cvS -match 'COVER-GAP\s+no impact-diff receipt holds every pushed code file' -and $cvS -notmatch 'IMPACT\s+no impact receipt')
Expect "kit-admin: tests.policy: a mapped changed function picks the areas whose checks ran it; an in-map area naming the file stays ($(@($cvJ.areas) -join ',') | $(@($cvJ.why) -join ' '))" (@($cvJ.areas) -contains 'naming' -and @($cvJ.areas) -contains 'disk-writes' -and @($cvJ.why -match '^skills/crafty/adapters/check-stamps\.ps1: coverage: 1 changed part\(s\) run by 1 area').Count)
Expect "kit-admin: tests.policy: a new unnamed function is a GAP, an unmapped part falls back to the name pick, the push gate says COVER-GAP ($($cvG.gap.gap) of $($cvG.gap.lines): $(@($cvG.gap.units) -join ','))" ($cvG.gap.gap -ge 1 -and @($cvG.gap.units) -contains "skills/crafty/adapters/check-stamps.ps1#$cvN" -and -not @($cvG.why -match 'coverage:').Count -and $cvP -match 'COVER-GAP\s+\d+ of \d+ changed code line')
# weekly (kitTests.fullEveryDays): idle + no green full run within the days -> one detached full run; read once; one try a day;
# a green run within the week -> none; a week old -> due again (catch-up), unless the tree is green-stamped (unchanged kit); health names the last green and the last run
$nf = Join-Path $root 'weekly.ps1'; Set-Content $nf @'
. $args[0]; . $args[1]; $sf = (Get-KitFullTestsState).file
$o1 = @(Invoke-KitWeeklyTests $false); $s0 = Test-Path $sf; $null = Invoke-KitWeeklyTests $true; $st = Get-Content $sf -Raw | ConvertFrom-Json
# the run starts BelowNormal (agents first): in a full kit-tests run the busy CPU starved it past the wait (read flaky): Normal here
try { (Get-Process -Id $st.pid -ErrorAction Stop).PriorityClass = 'Normal' } catch { }
$null = Wait-Process -Id $st.pid -Timeout 240 -ErrorAction SilentlyContinue; $o2 =@(Invoke-KitWeeklyTests $true); $o3 = @(Invoke-KitWeeklyTests $true)
"busy:$(-not $o1.Count -and -not $s0 -and $st.pid)"
"read:$($o2.Count -eq 1 -and $o2[0] -match '^kit tests \(full\): 1 failure\(s\) in 1 area\(s\), 1 s, 1 failed check' -and -not $o3.Count -and (Get-Content $sf -Raw | ConvertFrom-Json).pid -eq $st.pid -and (Get-Content $env:FAKE_RAN) -eq '-Full -Detached')"; "read detail: o2 $($o2 -join ' | ') · o3 $($o3 -join ' | ') · pid $($st.pid) alive $([bool](Get-Process -Id $st.pid -ErrorAction SilentlyContinue)) · ran $(Get-Content $env:FAKE_RAN -ErrorAction SilentlyContinue)"
$wkTree = "$(git -C $KitConf.Kit rev-parse 'HEAD^{tree}')".Trim()   # its essential run green: only the full run is due or not
$wk = { param($green, $at, $essTree = $wkTree) @{ at = $at.ToString('o'); start = $at.ToString('o'); greenAt = $green.ToString('o'); pid = 999999; read = $true; essTree = $essTree } | ConvertTo-Json -Compress | Set-Content $sf; Remove-Item $env:FAKE_RAN -ErrorAction SilentlyContinue }
$began = { (Get-Content $sf -Raw | ConvertFrom-Json).pid -ne 999999 }   # a started run stamps its pid (the detached runner writes FAKE_RAN later)
& $wk (Get-Date).AddDays(-2) (Get-Date).AddDays(-2); $null = Invoke-KitWeeklyTests $true; $w1 = & $began
& $wk (Get-Date).AddDays(-8) (Get-Date).AddDays(-8); $null = Invoke-KitWeeklyTests $true; $w2 = & $began; $hl = Get-KitHealthLinesFullTests
# that started run writes the log and FAKE_RAN later: done before the next cases (its late "1 failure(s)" line read as a total made cut flaky)
$w2p = (Get-Content $sf -Raw | ConvertFrom-Json).pid; try { (Get-Process -Id $w2p -ErrorAction Stop).PriorityClass = 'Normal' } catch { }; $null = Wait-Process -Id $w2p -Timeout 120 -ErrorAction SilentlyContinue
git -C $KitConf.Kit rev-parse 'HEAD^{tree}' | Set-Content (Join-Path (Get-KitPath cache -Create) 'kit-tests-green.txt'); & $wk (Get-Date).AddDays(-8) (Get-Date).AddDays(-8); $null = Invoke-KitWeeklyTests $true; $w3 = & $began
# a green manual full run of this tree ("<tree> <date>", kit-tests.ps1) after a failed weekly one: its date, no stale "last run"
"$(git -C $KitConf.Kit rev-parse 'HEAD^{tree}') $((Get-Date).ToString('o'))" | Set-Content (Join-Path (Get-KitPath cache) 'kit-tests-green.txt'); & $wk (Get-Date).AddDays(-8) (Get-Date).AddDays(-1); $hm = Get-KitHealthLinesFullTests
"manual:$($hm -match "last green $((Get-Date).ToString('yyyy-MM-dd'))\.$")"; "manual detail: $hm"
# 2026-11-27: a green stamp of another tree (the previous kit, a worktree's run) is the last green too: never 'never' with a stamp on disk
"deadbeef $((Get-Date).AddDays(-1).ToString('o'))" | Set-Content (Join-Path (Get-KitPath cache) 'kit-tests-green.txt'); @{ at = (Get-Date).AddDays(-2).ToString('o'); start = (Get-Date).AddDays(-2).ToString('o'); greenAt = ''; pid = 999999; read = $true } | ConvertTo-Json -Compress | Set-Content $sf
$ho = Get-KitHealthLinesFullTests; "other:$($ho -match "last green $((Get-Date).AddDays(-1).ToString('yyyy-MM-dd'))")"; "other detail: $ho"
"week:$(-not $w1 -and $w2 -and -not $w3 -and $hl -match '^Kit tests \(full, every 7 days while idle\): last green \d{4}-\d\d-\d\d, last run \d{4}-\d\d-\d\d')"; "week detail: $w1 $w2 $hl"
# essential (owner 2026-12-01): full not due, the tree not the last essential-green one -> one -Set essential run (KIT_TESTS_WIDE); green: its tree kept, no rerun
Remove-Item (Join-Path (Get-KitPath cache) 'kit-tests-green.txt') -ErrorAction SilentlyContinue
& $wk (Get-Date).AddDays(-2) (Get-Date).AddDays(-2); $null = Invoke-KitWeeklyTests $true; $e1 = & $began
& $wk (Get-Date).AddDays(-2) (Get-Date).AddDays(-2) 'deadbeef'; $env:FAKE_GREEN = '1'; $null = Invoke-KitWeeklyTests $true; $e2 = & $began; $ep = Get-Content $sf -Raw | ConvertFrom-Json
try { (Get-Process -Id $ep.pid -ErrorAction Stop).PriorityClass = 'Normal' } catch { }; $null = Wait-Process -Id $ep.pid -Timeout 120 -ErrorAction SilentlyContinue
$e3 = @(Invoke-KitWeeklyTests $true); $es = Get-Content $sf -Raw | ConvertFrom-Json; Remove-Item Env:FAKE_GREEN
"ess:$(-not $e1 -and $e2 -and $ep.set -eq 'essential' -and "$(Get-Content $env:FAKE_RAN)" -eq '-Set essential -Detached' -and -not $e3.Count -and $es.essTree -eq $wkTree -and $es.pid -eq $ep.pid)"; "ess detail: $e1 $e2 $($ep.set) ran $(Get-Content $env:FAKE_RAN -ErrorAction SilentlyContinue) e3 $($e3 -join ' ') essTree $($es.essTree) pid $($es.pid)/$($ep.pid)"
# no total: started before the last boot = cut by a machine restart (no ACT, due again); started after it = a crash (ACT)
$lfn = (Get-KitFullTestsState).log; $cutAt = { param($t) @{ at = $t.ToString('o'); start = $t.ToString('o'); pid = 999999; read = $false } | ConvertTo-Json -Compress | Set-Content $sf; '  x done (1 s)' | Set-Content $lfn }
& $cutAt (Get-KitBootTime).AddMinutes(-5); $o4 = @(Invoke-KitWeeklyTests $false); $s4 = Get-Content $sf -Raw | ConvertFrom-Json
& $cutAt (Get-Date).AddMinutes(-5); $o5 = @(Invoke-KitWeeklyTests $false)
"cut:$(-not $o4.Count -and $s4.read -and $s4.cut -eq 'machine restart' -and ((Get-Date) - [datetime]$s4.at).TotalHours -ge 24 -and $o5.Count -eq 1 -and $o5[0] -match 'no total \(crashed\)')"; "cut detail: $($o4 -join ' ') | $($o5 -join ' ')"
# kitty-kit-5: 60 min in the kit-tests queue (exit 3, QUEUED-SKIP) = skipped, due again; never a crash
& $cutAt (Get-Date).AddMinutes(-5); 'kit-tests: QUEUED-SKIP the other run held the queue 60 min: nothing ran, rerun later' | Set-Content $lfn; $o6 = @(Invoke-KitWeeklyTests $false); $s6 = Get-Content $sf -Raw | ConvertFrom-Json
"queued:$($o6.Count -eq 1 -and $o6[0] -match 'skipped, queued behind' -and $o6[0] -notmatch 'crash' -and $s6.cut -eq 'queued' -and ((Get-Date) - [datetime]$s6.at).TotalHours -ge 24)"; "queued detail: $($o6 -join ' ')"
'@; $ng = @(pwsh @np $nf (Join-Path $kc 'skills/crafty/lib.ps1') (Join-Path $kc 'skills/bossy/adapters/kit-admin.ps1') 2>&1)
Expect-Each $ng 'kit-admin: weekly full kit tests: #' 'busy', 'read', 'week', 'manual', 'other', 'cut', 'queued', 'ess' -Show 10
$env:KIT_TESTS_SNAPSHOT = $snap; git -C $kc reset -q --hard $base
# release: the next SemVer from Conventional Commits
$rel = & $py -X utf8 $KT release 2>&1 | Out-String
Expect 'kit-admin: release prints the next SemVer and its notes' ($rel -match '^# v\d+\.\d+\.\d+')
# cost: one start row per crew agent
$cost = & $py -X utf8 $KT cost --json 2>$null | Out-String | ConvertFrom-Json
Expect 'kit-admin: cost has a start row per crew agent' (@($cost | Where-Object { $_.agent -match '\(start\)$' }).Count -ge 1 -and @($cost | Where-Object { $_.total -le 0 }).Count -eq 0)
$cst = & $py -X utf8 $KT cost --steps 2>$null | Out-String
Expect 'kit-admin: cost --steps measures the tidy judge prompt (the prep mock returns its JSON)' ($cst -match '(?m)^tidy\s+apply\s')
# cost and lint START-BUDGET read one measure (start_rows)
$cstJ = & $py -X utf8 $KT cost --json 2>$null | ConvertFrom-Json; $bud = & $py -X utf8 $KT budget 2>&1 | Out-String
$cd = @($cstJ | Where-Object agent -eq 'devy (start)')[0]
Expect "kit-admin: cost start rows equal kitbag.py budget ($($cd.total))" ($cd -and $bud -match "(?m)^devy\s+start\s+$($cd.total) of 12000")
# learn lesson tools and the audit nudge (adapters/kit-admin.ps1): -Bump miss frees the lock; org terms go local; -Fixed shows in -History
$ad = New-Item -ItemType Directory -Force (Join-Path $kc 'skills/bossy/adapters'); Copy-Item (Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/adapters/kit-admin.ps1') $ad
$O = Join-Path $kc 'skills/bossy/bossy.ps1'; $lo = { pwsh -NoProfile -File $O learn @args 2>&1 | Out-String }
$au = & { . $O; Get-KitHealthLinesAudit }; $null = pwsh -NoProfile -File $O board join -Type kitty -Run kit-fix-0303; $auK = & { . $O; Get-KitHealthLinesAudit }; $null = pwsh -NoProfile -File $O board leave -Agent kitty-kit-fix-0303; $st =& { . (Join-Path $kc 'skills/crafty/lib.ps1'); Get-KitPath last-kitty-audit -Create }; (Get-Date).ToString('s') | Set-Content $st; $au2 = & { . $O; Get-KitHealthLinesAudit }
Expect 'kit-admin: health nudges a never-run kitty audit, quiet while a kitty-<run> works and right after one' ("$au" -match 'Kit audit due \(last never, every 7 days\)' -and -not $auK -and -not $au2)
'edited' | Add-Content (Join-Path $kc 'README.md'); $ue = & { . $O; Test-UnstagedEdits $kc 'README.md' }; git -C $kc checkout -q -- README.md
# the copy carries the tree under test: its lint verdict is lint's (a mid-edit tree blocked it: flaky); precommit's own part ran
$pc = pwsh -NoProfile -File $O precommit 2>&1 | Out-String; $pcc = $LASTEXITCODE
$pcJ = Join-Path $root 'pc-lint.json'; $null = & $py -X utf8 $KT lint $kc --no-flow --json $pcJ 2>&1; $pcLint = @(if (Test-Path $pcJ) { Get-Content $pcJ -Raw | ConvertFrom-Json }).Count   # precommit's verdict = lint's on the same tree
Expect "kit-admin: precommit runs from the adapter and sees unstaged README edits (it never stages them) ($pcc $(($pc.Trim() -split "`n")[0]))" ($ue -and ($pcc -eq 0) -eq (-not $pcLint) -and ($pcc -eq 0 -or $pc -match '(?m)^pre-commit: BLOCKED - kit-lint: ') -and $pc -notmatch 'not recognized|Exception|did not run')
$sx = Join-Path $kc 'skills/sx.ps1'; "<#`nSections: L9 a`n#>`n# ---- a: x`n" | Set-Content $sx -NoNewline; git -C $kc add -- skills/sx.ps1; $null = pwsh -NoProfile -File $O precommit 2>&1
Expect 'kit-admin: precommit rewrites and stages a stale Sections: map' (@(git -C $kc show :skills/sx.ps1) -contains 'Sections: L4 a'); git -C $kc rm -qf -- skills/sx.ps1
$null = & $lo -Skill revy -Bump 'no such lesson words'; $bc = $LASTEXITCODE
Expect 'kit-admin: learn -Bump miss exits 1, LESSONS.md lock released' ($bc -eq 1 -and -not (Test-FileLockHeld (Join-Path $kc 'LESSONS.md')))
Add-Content (Join-Path $kc 'LESSONS.md') "`n## zz`n- new one -> a (b)`n- hit -> a (b) (3×)`n- old one -> a (b)"; $rz = @((& $lo -Read -Skill zz -Max 2) -split "`r?`n" | Where-Object { $_ }) -join '|'
Expect "learn -Read cap: the most-hit lessons in file order, the oldest of the fewest-hit left out and counted (T7) ($rz)" ($rz -match '^## zz\|- new one -> a \(b\)\|- hit -> a \(b\) \(3×\)\|\(1 more, fewest hits' -and $rz -notmatch 'old one')
Add-Content (Join-Path $kc 'LESSONS.md') "`n## zy`n- [code] c1 -> a (b)`n- [ship] s1 -> a (b)`n- [local|ship] ls1 -> a (b)`n- all1 -> a (b)`n### Logins (pokey)`n- lg -> a (b)`n### Rules (owner)`n- ow -> a (b)`n### Project: p1`n- pj1 -> a (b)`n### Project: p2`n- pj2 -> a (b)`n## zx`n- zx1 -> a (b)"
$ry = (& $lo -Read -Skill zy -Phase code -Project p1) -join '|'; $ra = (& $lo -Read -Skill zy) -join '|'; $rl = (& $lo -Read -Skill zy -Phase local) -join '|'; $rv = & $lo -Read -Skill zy -Phase bogus 2>&1 | Out-String
Expect "learn -Read -Phase -Project: [phase] lines, '### (skills)' blocks, Project blocks scoped; '(owner)' never hides; local reads code; a bad phase refused ($ry / $rl / $ra)" ($ry -match 'c1' -and $ry -match 'all1' -and $ry -match 'pj1' -and $ry -match 'ow' -and $ry -notmatch 's1|lg|pj2' -and
  $rl -match 'c1' -and $rl -match 'ls1' -and $rl -notmatch '\|- \[ship\] s1' -and $ra -match 's1' -and $ra -match 'pj2' -and $ra -notmatch 'lg' -and $rv -match 'ValidateSet|does not belong')
'{ "orgTerms": ["Acmecorp"] }' | Set-Content (Join-Path $kc 'skills/crafty/kit.local.json')
$null = & $lo -Skill revy -When 'a generic case' -Do 'a generic lesson' -Why 'test'; $null = & $lo -Skill revy -When 'an Acmecorp case' -Do 'an Acmecorp lesson' -Why 'org'
$null = & $lo -Skill revy -Lesson 'free text, no shape'; $freeCode = $LASTEXITCODE
$r1 = & $lo -Read -Skill revy
Expect 'kit-admin: learn -When -Do -Why renders ''- <when> -> <do> (<why>)'': generic -> LESSONS.md, org term -> LESSONS.local.md; a free -Lesson refused (2)' ($freeCode -eq 2 -and $r1 -notmatch 'free text' -and $r1 -match '- a generic case -> a generic lesson \(test\)' -and $r1 -match '\(local\)' -and (Get-Content (Join-Path $kc 'LESSONS.local.md') -Raw) -match 'Acmecorp' -and (Get-Content (Join-Path $kc 'LESSONS.md') -Raw) -notmatch 'Acmecorp')
# no -Project: a runner word (lint-vocab.json lesson families) or an env-shaped name (lessonOrg) also goes local (lint LESSONS-ORG)
$null = & $lo -Skill revy -When 'cypress specs flake' -Do 'rerun one spec' -Why 'load'; $null = & $lo -Skill revy -When 'shop-staging login fails' -Do 'reseat the user' -Why 'expired'
Expect 'kit-admin: learn routes a runner word or an env-shaped name to LESSONS.local.md' ((Get-Content (Join-Path $kc 'LESSONS.local.md') -Raw) -match 'cypress specs' -and (Get-Content (Join-Path $kc 'LESSONS.local.md') -Raw) -match 'shop-staging' -and (Get-Content (Join-Path $kc 'LESSONS.md') -Raw) -notmatch 'cypress specs|shop-staging')
$null = & $lo -Skill revy -Lesson 'an ascii case -> an ascii counted lesson (why) (1x)'; $null = & $lo -Skill revy -Bump 'ascii counted'
Expect 'kit-admin: learn -Bump counts an ASCII (1x) up to (2×)' ((Get-Content (Join-Path $kc 'LESSONS.md') -Raw) -match 'an ascii counted lesson \(why\) \(2×\)')
$null = & $lo -Skill revy -Lesson "an overlong case $('padword ' * 50)-> refuse it (why)" 3>$null; $longCode = $LASTEXITCODE
Expect "kit-admin: learn refuses a lesson over the templates.md lesson word cap (2), nothing written ($longCode)" ($longCode -eq 2 -and (Get-Content (Join-Path $kc 'LESSONS.md') -Raw) -notmatch 'an overlong case')
$kbPy = Join-Path $kc 'skills/bossy/kitbag.py'; Move-Item $kbPy "$kbPy.off"
$nocap = & $lo -Skill revy -Lesson 'an unchecked case -> written with a warning (no kitbag)'; Move-Item "$kbPy.off" $kbPy
Expect "kit-admin: learn warns when kitbag.py cannot check the lesson word cap, the lesson still written ($($nocap.Trim()))" ($nocap -match '\[prose\] lesson: not checked: kitbag\.py not found' -and (Get-Content (Join-Path $kc 'LESSONS.md') -Raw) -match 'an unchecked case')
$null = & $lo -Skill revy -Fixed 'a generic lesson'; $hi = & $lo -History -Grep 'a generic lesson'; $st = & $lo -Stats
Expect 'kit-admin: learn -Fixed moves the line out, -History lists it, -Stats counts signals' ((Get-Content (Join-Path $kc 'LESSONS.md') -Raw) -notmatch 'a generic lesson' -and $hi -match '\(fixed in kit\) a generic case -> a generic lesson \(test\)' -and $st -match 'signals since last retro')
$splitOne = @("a`nb" -split "`n", -1).Count; $kaText = (Get-Content (Join-Path $src 'skills/bossy/kit-admin.md') -Raw) -replace '\s+', ' '
Expect "kit-admin.md Script pitfalls: -split with limit -1 returns one element ($splitOne): no limit" ($splitOne -eq 1 -and $kaText -match '`-split` limit -1 = one element: no limit')
# audit config: CFG / $cfg bound to one section -> its reads are that section's sub-keys (media.vidy, tests.e2e.specs), not top-level keys
$ck = Join-Path $root 'cfgkeys'; New-Item -ItemType Directory -Force $ck | Out-Null
"CFG = merge(D, load().get('media') or {})`nx = CFG['vidy']`ny = CFG.get('stt')" | Set-Content (Join-Path $ck 'a.py'); "`$cfg = Get-KitSetting 'tests.e2e' `$null`n`$s = `$cfg.specs`n`$p = Join-Path k 'kit.local.json'" | Set-Content (Join-Path $ck 'b.ps1')
$ckPy = Join-Path $root 'cfgkeys.py'; @('import importlib.util, sys', "sys.path.insert(0, r'$(Split-Path $KT)')", 'import kitbag', "spec = importlib.util.spec_from_file_location('ka', r'$(Join-Path (Split-Path $KT) 'kitbag_admin.py')')",
  'ka = importlib.util.module_from_spec(spec); ka.__dict__.update({n: v for n, v in vars(kitbag).items() if not n.startswith("__")}); spec.loader.exec_module(ka)', "print(','.join(sorted(ka.script_config_keys(r'$ck', ['a.py', 'b.ps1']))))") | Set-Content $ckPy
$ckOut = & $py -X utf8 $ckPy 2>&1 | Select-Object -Last 1
Expect "audit config: section-bound CFG / `$cfg reads are sub-keys ($ckOut)" ("$ckOut".Trim() -eq 'media.stt,media.vidy,tests.e2e,tests.e2e.specs')
# forget on cap (kitbag_forget.py): scoring, archive / restore, retention, purge, the feature gate, the cap hooks
$fgD = Join-Path $kc 'fg'; $null = New-Item -ItemType Directory -Force $fgD; $fgRun = { & $py -X utf8 $KT forget @args 2>&1 | Out-String }
$fgL = Join-Path $fgD 'LESSONS-fg.md'
[IO.File]::WriteAllText($fgL, "## alpha`n- a hot case -> keep it (seen) (3×)`n- a warm case -> keep it (5x: seen in five runs)`n- a cold case -> drop it (once)`n- (fixed in kit) an old case -> gone (fixed)`n- an owner case -> keep (owner, 2026-01-01)`n## Decisions`n- an ADR line`n")
$fo = & $fgRun --target $fgL --section alpha --to 3 --apply; $fgT = [IO.File]::ReadAllText($fgL)
Expect "forget: lessons over cap lose the fixed-in-kit line, then the lowest hits ('(5x: why)' counts 5); owner lines and Decisions stay ($($fo.Trim()))" ($fgT -notmatch 'an old case|a cold case' -and $fgT -match 'a hot case' -and $fgT -match 'a warm case' -and $fgT -match 'an owner case' -and $fgT -match 'an ADR line' -and $fo -match 'FORGOT .*2 item')
$fgId = [regex]::Match($fo, 'lessons-[a-z0-9]+(?:-[a-z0-9]+)*').Value; $ro = & $fgRun --restore $fgId
$fgRet = Get-Content (Join-Path (TkPath $kc forgotten) 'retention.json') -Raw | ConvertFrom-Json
Expect "forget --restore puts the line back after its anchor and doubles the kind's retention 7 -> 14 d ($($ro.Trim()))" ($ro -match "restored $fgId" -and [IO.File]::ReadAllText($fgL) -match '(cold|old) case' -and $fgRet.kinds.lessons.days -eq 14)
[IO.File]::WriteAllText((Join-Path $fgD 'doc.md'), "# Doc`n## Used part`nkept: named elsewhere`n## Old notes`nnobody names this`n## Hard rules`nnever cut`n")
[IO.File]::WriteAllText((Join-Path $fgD 'ref.md'), "see doc.md `"Used part`"`n")
$fgDn = 'zq' + '_unused_fn'   # built: the literal name in this file would count as a call site
[IO.File]::WriteAllText((Join-Path $fgD 'tool.py'), "def used_fn():`n    return 1`n`ndef $($fgDn)():`n    return 2`n`nprint(used_fn())`n")
git -C $kc add fg 2>&1 | Out-Null; git -C $kc commit -q -m 'test: forget fixtures' 2>&1 | Out-Null
$fo = & $fgRun --target (Join-Path $fgD 'doc.md') --to 5 --apply --unused-days 0; $fgT = [IO.File]::ReadAllText((Join-Path $fgD 'doc.md'))
Expect "forget: an unreferenced section goes; a referenced one and a protected heading stay ($($fo.Trim()))" ($fgT -notmatch 'Old notes' -and $fgT -match 'Used part' -and $fgT -match 'Hard rules')
$fo = & $fgRun --target (Join-Path $fgD 'tool.py') --to 1 --apply; $fgB = [regex]::Match($fo, 'BATCH (forget-\S+):').Groups[1].Value
$co = & $fgRun --confirm $fgB --decision d-fg-1; $coRc = $LASTEXITCODE
Expect "forget: a feature (0 call sites) is never cut by --apply: one BATCH + decide ask; --confirm without an answer refuses (1) ($($co.Trim()))" ($fo -match "CONFIRM .*$fgDn" -and $fo -match 'decide ask' -and $fgB -and $coRc -eq 1 -and [IO.File]::ReadAllText((Join-Path $fgD 'tool.py')) -match $fgDn)
$fgDl = TkPath $kc decisions-log -Create
'{"at":"2026-01-01T00:00:00+00:00","event":"answered","id":"d-fg-0","item":"deploy-x","answer":"yes","by":"owner"}', ('{"at":"2026-01-01T00:00:00+00:00","event":"answered","id":"d-fg-2","item":"forget-' + $fgB + '","answer":"yet to decide","by":"owner"}') | Add-Content $fgDl
$c0 = & $fgRun --confirm $fgB --decision d-fg-0; $c2 = & $fgRun --confirm $fgB --decision d-fg-2
Expect "forget --confirm refuses a yes to another ask and a 'yet ...' answer ($($c0.Trim()) | $($c2.Trim()))" ($c0 -match 'not the owner' -and $c2 -match 'kept' -and [IO.File]::ReadAllText((Join-Path $fgD 'tool.py')) -match $fgDn)
Push-Location $kc; $fo = & $fgRun --target fg/tool.py --to 1 --apply; Pop-Location; $fgB = [regex]::Match($fo, 'BATCH (forget-\S+):').Groups[1].Value
('{"at":"2026-01-01T00:00:00+00:00","event":"answered","id":"d-fg-1","item":"forget-' + $fgDn + '","answer":"yes","by":"owner"}') | Add-Content $fgDl   # item may name the feature instead of the batch
$co = & $fgRun --confirm $fgB --decision d-fg-1
Expect "forget --confirm after the owner's yes removes the feature, archived, used_fn stays ($($co.Trim()))" ($co -match 'forgot 1 feature' -and [IO.File]::ReadAllText((Join-Path $fgD 'tool.py')) -notmatch $fgDn -and [IO.File]::ReadAllText((Join-Path $fgD 'tool.py')) -match 'used_fn')
$fgK = 'zq' + 'key'; $fgJ = Join-Path $fgD 'c.json'; [IO.File]::WriteAllText($fgJ, "{`n  `"_meta`": {`n    `"$fgK`": 1,`n    `"z`": 2`n  },`n  `"$fgK`": {`n    `"a`": 1`n  },`n  `"last`": 1`n}`n")
$jo = & $fgRun --target $fgJ --to 1
Expect "forget: a config key is the top-level one, never a nested key of the same name ($($jo.Trim()))" ($jo -match "CONFIRM fg/c\.json:6 `"$fgK`"" -and $jo -notmatch 'c\.json:3 ')
$fgQ = '```'; $fgM = Join-Path $fgD 'fence.md'; [IO.File]::WriteAllText($fgM, "# F`n## A`n$fgQ`n## never cut: not a heading`n$fgQ`n`n## Zq bee`nb text`n`n## Zq sea`nc text`n")
$fo = & $fgRun --target $fgM --to 1 --apply --unused-days 0; $fgC = @([regex]::Matches($fo, '(?<=archived: (?:[\w-]+, )*)doc-[\w-]+') | ForEach-Object Value)   # readable ids (doc-bee), not numbers
$null = & $fgRun --restore $fgC[0]; $fgT = [IO.File]::ReadAllText($fgM) -split "`n"
Expect "forget --restore with a repeated anchor line (a code fence) lands after the nearest one, never inside the block ($($fgT -join '|'))" ($fgT[4] -eq '```' -and ($fgT[5..7] -join '|') -match '## Zq (bee|sea)')
$fgA = Join-Path (TkPath $kc forgotten) 'doc'; $null = New-Item -ItemType Directory -Force $fgA; 'x' | Set-Content (Join-Path $fgA '2026-01-01.md')
@{ kinds = @{ doc = @{ days = 28; restores = 1; since = [DateTimeOffset]::Parse('2026-01-01T00:00:00Z').ToUnixTimeSeconds() } } } | ConvertTo-Json -Depth 4 | Set-Content (Join-Path (TkPath $kc forgotten) 'retention.json')
$p1 = & $fgRun --purge --now 2026-01-20T00:00:00+00:00; $kept = Test-Path (Join-Path $fgA '2026-01-01.md')
$p2 = & $fgRun --purge --now 2026-02-15T00:00:00+00:00; $fgRet = Get-Content (Join-Path (TkPath $kc forgotten) 'retention.json') -Raw | ConvertFrom-Json
Expect "forget --purge keeps an archive inside its kind's days (28), deletes it after, and halves days after a window with no restore ($($p2.Trim()))" ($kept -and $p2 -match 'deleted doc/2026-01-01.md' -and -not (Test-Path (Join-Path $fgA '2026-01-01.md')) -and $fgRet.kinds.doc.days -eq 14)
$fgP = Join-Path $fgD 'status.md'; [IO.File]::WriteAllText($fgP, "Deployed the fix to the test env today for the team.`nDeployed the fix to the test env today for the team.`nGenerated with a tool, nothing to read here at all.`nNever close the task before the retest has passed fully.`n")
$po = & $py -X utf8 $KT prose --kind result-note $fgP 2>&1 | Out-String
Expect "prose over its word cap prints forget proposals: the duplicate first, a never-line protected ($($po.Trim()))" ($po -match 'FORGET PROPOSE .*status\.md:2 .*duplicate' -and $po -notmatch 'FORGET .*Never close')
[IO.File]::WriteAllText((Join-Path $fgD 'hook.md'), ("# Hook`n## Spare bit`nunused`n## Filler`n" + ('word ' * 2200))); $hk = Join-Path $root 'fg-hook.py'
Set-Content $hk @"
import importlib.util, sys, types
spec = importlib.util.spec_from_file_location('kitbag', r'$KT'); kb = importlib.util.module_from_spec(spec); spec.loader.exec_module(kb); kb.load_plugins()
probs = [('BUDGET', 'fg/hook.md', '9 tokens (cap 1)')]
for h in kb.LINT_HOOKS:
    h(types.SimpleNamespace(dir=r'$kc'), probs, {'--warn': True, '--no-flow': True})
print(probs[0][2])
"@
$ho = & $py -X utf8 $hk 2>&1 | Select-Object -Last 1
Expect "lint BUDGET over cap names the forget candidates ($ho)" ("$ho" -match 'forget first: ## Spare bit' -and "$ho" -match 'kitbag.py forget --target fg/hook.md')
$null = & $lo -Skill zeta -When 'a first case' -Do 'act one' -Why 'why one'; $null = & $lo -Skill zeta -When 'a second case' -Do 'act two' -Why 'why two'; $null = & $lo -Skill zeta -Bump 'a first case'
$tr = & $lo -Skill zeta -Trim -Max 1; $ls = [IO.File]::ReadAllText((Join-Path $kc 'LESSONS.md'))
Expect "learn -Trim forgets by score (the bumped lesson stays), archives it, -History lists it ($($tr.Trim()))" ($ls -match 'a first case' -and $ls -notmatch 'a second case' -and $tr -match 'retired 1' -and (& $lo -History) -match 'a second case')
Remove-Item $root -Recurse -Force -ErrorAction SilentlyContinue
# setup -BrowserPolicy: browsers.chromePolicies -> HKCU policy values (idempotent, undo leaves no key); model folders in kit and Cypress profiles reported, -Clean deletes them
# $k outside the Windows-only block: later blocks use (Kd) on every OS
$k = New-TestKit kitadminbp
if ($IsWindows) {
  $O = Join-Path $k 'skills/bossy/bossy.ps1'
  $bpKey = "KitTest$PID"
  & $J @{ browsers = @{ chromePolicies = @{ "$bpKey/Chrome" = [ordered]@{ GenAILocalFoundationalModelSettings = 1; ComponentUpdatesEnabled = 0; Note = 'x' } } } } (Join-Path $k 'skills/crafty/kit.local.json')
  $bp = Invoke-PsTest browserpolicy @'
$env:APPDATA = Join-Path $args[1] 'appdata'; $null = . $args[0] 6>$null; $rt = "HKCU:\Software\$($args[2])"; $key = "$rt\$($args[2])\Chrome"
$elev = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')
$dRx = '^browser policies: not written \(.*\): run once elevated \(one UAC prompt, same user\): .* -Verb RunAs -WindowStyle Hidden .*bossy\.ps1" setup -BrowserPolicy''$'
"denied:$($elev -or ((Set-KitBrowserPolicy) -match $dRx -and -not (Test-Path -LiteralPath "HKCU:\Software\Policies\$($args[2])")))"
New-Item -Path $rt -Force | Out-Null
$r1 = Set-KitBrowserPolicy -Root $rt; $p = Get-ItemProperty -LiteralPath $key
"set:$($r1 -match "$($args[2])/Chrome: GenAILocalFoundationalModelSettings=1, ComponentUpdatesEnabled=0, Note=x" -and $p.GenAILocalFoundationalModelSettings -eq 1 -and $p.ComponentUpdatesEnabled -eq 0 -and (Get-Item -LiteralPath $key).GetValueKind('Note') -eq 'String')"
"same:$(-not (Set-KitBrowserPolicy -Root $rt))"
Set-ItemProperty -LiteralPath $key -Name Note -Value 'admin'
$r2 = Set-KitBrowserPolicy -Undo -Root $rt; "undokeeps:$($r2 -match 'Chrome: GenAILocalFoundationalModelSettings, ComponentUpdatesEnabled$' -and (Get-ItemProperty -LiteralPath $key).Note -eq 'admin')"
Remove-ItemProperty -LiteralPath $key -Name Note; $null = Set-KitBrowserPolicy -Root $rt
$r3 = Set-KitBrowserPolicy -Undo -Root $rt; "undo:$($r3 -match '^browser policies removed: ' -and -not (Test-Path -LiteralPath "$rt\$($args[2])") -and (Test-Path -LiteralPath $rt))"
"undoagain:$(-not (Set-KitBrowserPolicy -Undo -Root $rt))"
$KitIsWindows = $false; "otheros:$((Set-KitBrowserPolicy -Root $rt) -match 'Windows' -and -not (Test-Path -LiteralPath $key))"; $KitIsWindows = $true
"nomodels:$(-not (Get-KitBrowserModelLine))"
foreach ($d in (Join-Path (Get-KitPath chrome-profiles -Create) 'stg__a/optimization_guide_model_store/13'), (Join-Path $env:APPDATA 'Cypress/cy/production/browsers/chrome-stable/run-1/OptGuideOnDeviceModel'), (Join-Path (Get-KitPath chrome-profiles) 'stg__a/Default/keep')) { New-Item -ItemType Directory -Force $d | Out-Null; [IO.File]::WriteAllBytes((Join-Path $d 'model.tflite'), [byte[]]::new(1MB)) }
"report:$((Get-KitBrowserModelLine) -match '^browser models: 2 folder\(s\), 2 MB left in test profiles; delete: bossy.ps1 setup -BrowserPolicy -Clean')"
$hk = @(Invoke-KitHooks Get-KitSetupLines); $null = Set-KitBrowserPolicy -Undo; "hook:$($hk.Count -eq 2 -and $hk[0] -match '^browser policies(?: set|: not written)' -and $hk[1] -match '^browser models: 2')"
"clean:$((Get-KitBrowserModelLine -Clean) -match '^browser models: deleted 2 folder' -and -not (Get-KitBrowserModelDirs) -and (Test-Path -LiteralPath (Join-Path (Get-KitPath chrome-profiles) 'stg__a/Default/keep/model.tflite')))"
'@ @($O, $k, $bpKey)
  Expect-Each $bp 'setup -BrowserPolicy: #' 'denied', 'set', 'same', 'undokeeps', 'undo', 'undoagain', 'otheros', 'nomodels', 'report', 'hook', 'clean' -Show 6
  foreach ($bk in "HKCU:\Software\$bpKey", "HKCU:\Software\Policies\$bpKey") { if (Test-Path -LiteralPath $bk) { Remove-Item -LiteralPath $bk -Recurse } }
} else { 'SKIP setup -BrowserPolicy (HKCU: Windows only)' }
# the MR spec repeats the mr-body / mr-title / commit limits next to its template (devtools.py mr refused MR prose 4x); a table edit keeps them equal
$tplMd = Get-Content (Join-Path (Split-Path $PSScriptRoot) 'skills/crafty/templates.md') -Raw
$tplLim = "$(@('mr-body', 'mr-title', 'commit') | ForEach-Object { if ($tplMd -match "(?m)^\| $_ \|[^|]*\|[^|]*\| ([^|]+) \|") { $Matches[1].Trim() } })"
$tplSpec = if ($tplMd -match '(?s)## MR spec.*?refuses over the caps(.*?)\)\.') { $Matches[1] -replace '\s+', ' ' } else { '' }   # the section names the schema's caps since the doc-schema move
Expect "templates: MR spec limits = the table ($tplLim)" ($tplLim -eq '260w each:3b Links:9b Summary:40w 1l 90ch first:72ch 12l 100ch' -and $tplSpec -match 'title 90 chars, commit subject 72, lines 100, body 260 words, Links 9')
# retro tidy-14: the org-layer git calls (net.timeoutSec per CLI) and the live-agent window (idle.beatMinutes) hold no tunable literal
$lsx14 = & $py -X utf8 -c "import sys; sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb; K = type('K', (), {}); k = K(); k.dir = sys.argv[1]; k.files = ['skills/bossy/adapters/kit-admin.ps1', 'skills/bossy/adapters/localenv-supervise.ps1']; k.texts = {f: open(k.dir + '/' + f, encoding='utf-8').read() for f in k.files}; print(dict(kb.literal_sites(k)))" (Split-Path $PSScriptRoot) 2>&1
Expect "lint: kit-admin.ps1 and localenv-supervise.ps1 read their timeouts and windows from the registry, 0 literals ($lsx14)" ("$lsx14" -eq '{}')
# revy tidy-14: the org clone learns its own timeout (not ls-remote's) and a timed-out half clone it made is removed
$hcT = Invoke-PsTest halfclone @'
. $args[0]; . $args[1]; $KitConf.Kit = Join-Path $args[2] 'hc-kit'; function Resolve-KitOrgRepo { 'https://h.example/o.git' }
function Invoke-KitNetExe { param($Exe, $A, $Bucket) $global:hcB = $Bucket; $null = New-Item -ItemType Directory -Force (Join-Path $KitConf.OrgDir '.git'); [pscustomobject]@{ code = -1; out = ''; err = 'git timed out'; timedOut = $true } }
foreach ($n in 'new', 'empty', 'full') { $KitConf.OrgDir = Join-Path $args[2] "hc-$n"; if ($n -ne 'new') { $null = New-Item -ItemType Directory -Force $KitConf.OrgDir }; if ($n -eq 'full') { 'x' | Set-Content (Join-Path $KitConf.OrgDir 'keep.txt') }
  $null = Get-KitSetupLinesOrg; "${n}:$(-not (Test-Path $KitConf.OrgDir))" }
"b:$global:hcB"
'@ @((Lib), (Join-Path $src 'skills/bossy/adapters/kit-admin.ps1'), (Kd))
Expect "kit-admin: a timed-out org clone (new or empty folder) is removed, a non-empty folder kept, timed in the git-clone bucket ($hcT)" ("$hcT" -match 'new:True' -and "$hcT" -match 'empty:True' -and "$hcT" -match 'full:False' -and "$hcT" -match 'b:git-clone')
# a direct area run with a finished suite's KIT_TESTS_SNAPSHOT left set: refused, a fresh snapshot (retro 1709: stale copies tested)
$stSnap = Join-Path (Kd) 'stale-snap'; $null = New-Item -ItemType Directory -Force $stSnap
$stOut = pwsh -NoProfile -Command "`$env:KIT_TESTS_SNAPSHOT = '$stSnap'; . '$(Join-Path $src 'tests/harness.ps1')' 3>&1; 'SNAP=' + `$env:KIT_TESTS_SNAPSHOT; 'OWN=' + (Get-Content (Join-Path `$env:KIT_TESTS_SNAPSHOT '.owner')) + '/' + `$PID" 2>&1 | Out-String
Expect "harness: a snapshot with no live suite is refused, the run makes its own (owner = its pid) ($($stOut.Trim() -replace '\s+', ' '))" ($stOut -match 'no live suite' -and $stOut -match 'SNAP=.*kit-tests-\d+[\\/]src' -and $stOut -match 'OWN=(\d+)/\1')
# kitbag.py sections (moved from kitbag.tests: room); $KT's copy is gone with $root: the source copy
$KS = Join-Path $src 'skills/bossy/kitbag.py'; $sf = Join-Path (Kd) 'sec.ps1'; [IO.File]::WriteAllText($sf, "<#`r`nSections: L4 a`r`n#>`r`n`r`n# ---- a: x`r`n")
$null = & $py -X utf8 $KS sections $sf (Join-Path (Kd) 'none.ps1') 2>$null; $c1 = $LASTEXITCODE; $null = & $py -X utf8 $KS sections --fix $sf
Expect 'sections: a shifted map or a missing file exits 1; --fix rewrites only the map, keeps CRLF' ($c1 -eq 1 -and $LASTEXITCODE -eq 0 -and [IO.File]::ReadAllText($sf) -eq "<#`r`nSections: L5 a`r`n#>`r`n`r`n# ---- a: x`r`n")
$sq = Join-Path (Kd) 'secq.py'; [IO.File]::WriteAllText($sq, "`"`"`"Doc.`nSections: L9 a`"`"`"`nimport os`n# ---- a: x`n"); $null = & $py -X utf8 $KS sections --fix $sq
Expect 'sections --fix: a docstring closer on the map line stays (the file still parses)' ([IO.File]::ReadAllText($sq) -eq "`"`"`"Doc.`nSections: L4 a`"`"`"`nimport os`n# ---- a: x`n")
Complete-Tests
