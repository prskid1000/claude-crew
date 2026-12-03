#Requires -Version 7
<#
crafty.tests.ps1: crafty.ps1 wt / check / gate / guard adapter notes, lib.ps1 tracker adapters, devtools.py (git host: sessions.tests.ps1).
Usage: pwsh -NoProfile -File <kit>/tests/crafty.tests.ps1 (or tests/kit-tests.ps1 -Area crafty).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/crafty/adapters/precheck.py'); $k = New-TestKit dev; $D = Join-Path $k 'skills/crafty/crafty.ps1'; $O = Join-Path $k 'skills/bossy/bossy.ps1'
$dkl = "$k/skills/crafty/kit.local.json"
$onDeploy = Join-Path (Kd) 'ondeploy'; git init -q -b stage/app $onDeploy
'{"repos":[{"name":"app","target":"main","deploys":[{"target":"st","branch":"stage/app"},{"target":"trunk","branch":"main"}]}]}' | Set-Content $dkl
$dg = Invoke-PsTest 'guard-deploy-branch' @'
$d, $od = $args
foreach ($c in 'git push origin HEAD:stage/app', 'git -C x push -u origin HEAD:refs/heads/stage/app', "git -C `"$od`" push origin HEAD", "git -C `"$od`" push", 'git push origin HEAD:deploy/st-202611101200', 'git push origin HEAD:main', "git -C `"$od/push/x`" status", 'git commit -m "never git push origin HEAD:stage/app"') {
  $j = @{ tool_name = 'Bash'; cwd = $od; tool_input = @{ command = $c } } | ConvertTo-Json -Compress; "$((& $d guard -Json $j) -join '' -match 'is a deploy branch')" }
'@ @($D, $onDeploy)
Remove-Item $dkl
Expect "guard: a push to a deploy branch (refspec, HEAD or no refspec on it) denied; deploy/*, the trunk, a push path part and quoted text pass ($($dg -join ' '))" (($dg -join ' ') -eq 'True True True True False False False False')
$r = Join-Path (Kd) 'git'; New-Item -ItemType Directory -Force "$r/outer/inner" | Out-Null
$env:CLAUDE_WT_ROOT = "$r/wt"
try {
  git -C "$r/outer" init -q; git -C "$r/outer" commit -q --allow-empty -m init
  'x' | Set-Content "$r/outer/stray.txt"; 'y' | Set-Content "$r/outer/inner/a.txt"
  $out = (pwsh @np $D wt commit -Dir "$r/outer/inner" -Message m 2>&1 | Out-String) -replace '\s+(\|\s+)?', ' '   # the error view wraps
  Expect 'wt commit refuses a plain subfolder' ($LASTEXITCODE -ne 0 -and $out -match 'not the top of a git worktree' -and -not (git -C "$r/outer" diff --cached --name-only))
  'feat: from file' | Set-Content "$r/msg.txt"
  Push-Location "$r/outer"; $null = pwsh @np $D wt commit -MessageFile "$r/msg.txt" 2>&1; $code = $LASTEXITCODE; Pop-Location
  Expect 'wt commit -MessageFile from the current folder' ($code -eq 0 -and (git -C "$r/outer" log -1 --format=%s) -eq 'feat: from file')
  Copy-Item (Join-Path $src 'skills/crafty/templates.md') (Join-Path $k 'skills/crafty')
  'z' | Set-Content "$r/outer/z.txt"; $lm = 'feat: ' + ('long subject ' * 8)
  $po = @(pwsh @np $D wt commit -Dir "$r/outer" -Message $lm 2>&1); $pc = $LASTEXITCODE; $ps = git -C "$r/outer" log -1 --format=%s; $pe = $po | Where-Object { $_ -is [Management.Automation.ErrorRecord] } | Out-String
  $null = pwsh @np $D wt commit -Dir "$r/outer" -Message $lm -ProseOk 'test' 2>&1; $pk = $LASTEXITCODE
  'w' | Set-Content "$r/outer/w.txt"; $null = pwsh @np $D wt commit -Dir "$r/outer" -Message ('wip: ' + 'pause ' * 20) 2>&1; $pk += $LASTEXITCODE
  $null = pwsh @np $D wt commit -Dir "$r/outer" -Message 'chore: deploy marker' -AllowEmpty 2>&1; $pk += $LASTEXITCODE
  Expect "wt commit: a subject over its prose limit is refused on stderr, -ProseOk / a WIP / an -AllowEmpty commit pass ($pc $pk)" ($pc -eq 1 -and $pe -match '(?s)commit refused: \d+ prose.*line 1 is \d+ chars' -and $ps -eq 'feat: from file' -and $pk -eq 0 -and (git -C "$r/outer" log -3 --format=%s)[2] -eq $lm.Trim())
  'g1' | Set-Content "$r/outer/g1.txt"; 'g2' | Set-Content "$r/outer/g2.txt"
  $null = pwsh @np $D wt commit -Dir "$r/outer" -Message 'chore: group one' -Paths 'g1.txt' 2>&1; $gc = $LASTEXITCODE
  Expect "wt commit -Paths stages only the listed paths; the next group stays uncommitted ($gc)" ($gc -eq 0 -and "$(git -C "$r/outer" show --name-only --format= HEAD)".Trim() -eq 'g1.txt' -and "$(git -C "$r/outer" status --porcelain g2.txt)" -match '\?\? g2\.txt')
  $null = pwsh @np $D wt commit -Dir "$r/outer" -Message 'chore: group two' -Paths 'g2.txt' 2>&1
  # owner 2026-12-03: a secret never enters a commit (precheck --staged); commit.env reaches the repo's hooks (a strict switch)
  'aws = AKIAABCDEFGHIJKLMNOP' | Set-Content "$r/outer/sk.txt"; $so = (pwsh @np $D wt commit -Dir "$r/outer" -Message 'chore: add the aws settings' -Paths 'sk.txt' 2>&1 | ForEach-Object { "$_" }) -join ' '; $sc = $LASTEXITCODE
  Remove-Item "$r/outer/sk.txt"; git -C "$r/outer" reset -q -- sk.txt 2>$null
  $hk = "$r/outer/.git/hooks/pre-commit"; $null = New-Item -ItemType Directory -Force (Split-Path $hk); "#!/bin/sh`necho `"`$KIT_T_STRICT`" > '$($r -replace '\\', '/')/strict.txt'" | Set-Content $hk -NoNewline
  '{"commit":{"env":{"KIT_T_STRICT":"1"}}}' | Set-Content $dkl; 'e' | Set-Content "$r/outer/e.txt"; $null = pwsh @np $D wt commit -Dir "$r/outer" -Message 'chore: env for the hooks' -Paths 'e.txt' 2>&1; $ec = $LASTEXITCODE
  Remove-Item $dkl, $hk
  Expect "wt commit: a staged key is refused (SECRET, file:line, no value), nothing committed; commit.env reaches the pre-commit hook ($sc $ec $(git -C "$r/outer" log -1 --format=%s) [$("$(Get-Content "$r/strict.txt" -Raw -ErrorAction SilentlyContinue)".Trim())] $($so.Substring(0, [math]::Min(220, $so.Length))))" ($sc -eq 1 -and $so -match 'SECRET: 1 added line.*sk\.txt:1 (AWS key|gitleaks aws)' -and $so -notmatch 'AKIAABCD' -and (git -C "$r/outer" log -1 --format=%s) -eq 'chore: env for the hooks' -and $ec -eq 0 -and "$(Get-Content "$r/strict.txt" -Raw)".Trim() -eq '1')
  # commit.precommitStrict (coordinator 2026-12-03): its variable reaches the hooks only while every needed tool runs; a missing one = ACT line
  "#!/bin/sh`necho `"[`$KIT_T_PS]`" >> '$($r -replace '\\', '/')/ps.txt'" | Set-Content $hk -NoNewline; $psl = @()
  foreach ($pt in 'kit-no-such-tool-9', 'git') {
    @{ commit = @{ precommitStrict = @{ env = 'KIT_T_PS'; needs = @(@{ tool = $pt; install = 'get it' }) } } } | ConvertTo-Json -Depth 6 | Set-Content $dkl
    $psl += (pwsh -NoProfile -c ". '$k/skills/crafty/lib.ps1'; Get-KitPrecommitStrictLine; (Get-KitSuperviseFlagsPrecommitStrict).level" 2>&1 | ForEach-Object { "$_" }) -join ' '
    "p$pt" | Set-Content "$r/outer/p.txt"; $null = pwsh @np $D wt commit -Dir "$r/outer" -Message "chore: strict gate $pt" -Paths 'p.txt' 2>&1 }
  Remove-Item $dkl, $hk; $pss = @(Get-Content "$r/ps.txt")
  Expect "commit.precommitStrict: a needed tool that does not run keeps it off (hook sees no variable) with one ACT line naming it + install; changed needs miss the 6 h cache (its key); once it runs, strict = 1 ($($psl -join ' | ') | $($pss -join ' '))" ($psl[0] -match 'PRECOMMIT-STRICT off: kit-no-such-tool-9 does not run.*install: get it' -and $psl[0] -match 'ACT$' -and $psl[1].Trim() -eq '' -and $pss[0] -eq '[]' -and $pss[1] -eq '[1]')
  # 2026-12-03: settings set answered "not a setting": a map key, set / explain / reset on the personal layer, a wrong type refused
  $pcKb = Join-Path $k 'skills/bossy/kitbag.py'; $pcA = python -X utf8 $pcKb settings set commit.precommitStrict '{"on": false}' --layer personal 2>&1; $pcAc = $LASTEXITCODE; $pcE = "$(python -X utf8 $pcKb settings explain commit.precommitStrict 2>&1)"
  $pcB = python -X utf8 $pcKb settings set commit.precommitStrict 7 --layer personal 2>&1; $pcBc = $LASTEXITCODE; $pcR = python -X utf8 $pcKb settings reset commit.precommitStrict 2>&1; $pcRc = $LASTEXITCODE
  $pcX = @((Get-Content (Join-Path $k 'skills/crafty/kit.example.json') -Raw | ConvertFrom-Json).commit.precommitStrict.PSObject.Properties.Name) -join ','   # setup -WriteLocal copies it to the machine layer: on / needs there would outrank personal and org
  Expect "settings commit.precommitStrict: set a map on personal, explain names it, a number refused, reset; the sample holds env only ($pcA | $pcB | $pcR | $pcX)" ($pcAc -eq 0 -and $pcE -match '\{"on": false\} from personal' -and $pcBc -ne 0 -and $pcRc -eq 0 -and $pcX -eq 'env')
  foreach ($n in 'a', 'ab', 'c-1', 'c-2') { git -C "$r/outer" worktree add -q -b $n "$r/wt/$n-outer" 2>$null }
  Push-Location "$r/outer"
  $bad = @(@(), @('-Dir', "$r/outer"), @('-Name', 'zz'), @('-Name', 'c')) | ForEach-Object { $a = $_; $null = pwsh @np $D wt remove @a -Force 2>&1; $LASTEXITCODE }
  $null = pwsh @np $D wt remove -Name a 2>&1; $code = $LASTEXITCODE; Pop-Location
  Expect 'wt remove -Name: only that worktree; main tree, no args, no match, 2 matches -> refused' (-not ($bad -contains 0) -and $code -eq 0 -and -not (Test-Path "$r/wt/a-outer") -and @('ab', 'c-1', 'c-2' | Where-Object { Test-Path "$r/wt/$_-outer" }).Count -eq 3 -and (Test-Path "$r/outer/.git"))
  $uv = pwsh @np $D wt remove -Dir "$r/`$n" 2>&1
  Expect 'wt remove: -Dir with a $var refused' ($LASTEXITCODE -and "$uv" -match 'unexpanded variable \(\$n\)')
  foreach ($n in 'ci', 'cu') { $w = "$r/wt/$n"; git -C "$r/outer" worktree add -q -b $n $w 2>$null; [IO.File]::WriteAllBytes("$(Get-TestGitDir $w)/index", [byte[]]::new(64)) }
  'u' | Set-Content "$r/wt/cu/u.txt"; $ci, $cu = 'ci', 'cu' | ForEach-Object { "$(pwsh @np $D wt remove -Dir "$r/wt/$_" 2>&1) rc=$LASTEXITCODE" }
  Expect "wt remove: a corrupt index is rebuilt; clean: removed, untracked file: refused" ($ci -match '(?s)rebuilt the corrupt index.*rc=0' -and -not (Test-Path "$r/wt/ci") -and $cu -match '(?s)u\.txt.*rc=[1-9]' -and (Test-Path "$r/wt/cu/u.txt"))
  $w = "$r/wt/ab-outer"; git -C "$r/outer" worktree lock "$r/wt/c-1-outer"; 'main' | Set-Content "$(Get-TestGitDir $w)/claude-target"; 'y' | Set-Content "$w/stray.txt"
  $ws = (& { pwsh @np $D wt remove -Dir "$r/wt/c-1-outer" -Force; pwsh @np $D wt sync -Dir $w; pwsh @np $D wt sync -Dir "$r/wt" } 2>&1 | Out-String) -replace '\s*\r?\n\s*\|?\s*', ' '
  Expect 'wt remove: git''s why; wt sync: dirty -> wt commit line, worktrees root -> its worktrees' ($ws -match 'remove failed.*locked' -and $ws -match 'wt commit -Dir .*ab-outer -Message ''wip: ' -and $ws -match 'holds worktrees.*-outer')
  $g = "$r/gen"; git init -q --bare "$r/fix.git"; git clone -q "$r/fix.git" $g 2>$null; 'gen.bin binary' | Set-Content "$g/.gitattributes"; 'base' | Set-Content "$g/gen.bin"
  Save-GitRepo $g base; git -C $g push -q origin HEAD:main; git -C $g checkout -q -b f; 'mine' | Set-Content "$g/gen.bin"; 'a' | Set-Content "$g/a.txt"; Save-GitRepo $g mine; 'm2' | Set-Content "$g/gen.bin"; Save-GitRepo $g stamp
  git -C $g push -q origin f; git -C $g checkout -q main; 'theirs' | Set-Content "$g/gen.bin"; Save-GitRepo $g theirs; git -C $g push -q origin main
  git -C $g checkout -q f; 'main' | Set-Content "$g/.git/claude-target"; $kl = "$k/skills/crafty/kit.local.json"
  $sy = foreach ($run in 'node -e process.exit(3)', 'node -e "require(''fs'').writeFileSync(''gen.bin'', ''regen {mr} {target}'')"') {
    & $J @{ repos = @(@{ name = 'fix'; regenerate = @(@{ path = '*.bin'; run = $run }) }) } $kl 6
    "$(pwsh @np $D wt sync -Dir $g -Mrs '!7' 2>&1) rc=$LASTEXITCODE mid=$(Test-Path "$g/.git/rebase-merge")"; git -C $g rebase --abort 2>$null }
  Remove-Item $kl
  Expect "wt sync regenerate: failing command keeps the conflict; else target's copy + command, amended, pushed" ($sy[0] -match '(?s)regenerate failed.*REBASE CONFLICT.*rc=1 mid=True' -and $sy[1] -match 'regenerated gen\.bin.*pushed f.*rc=0' -and
    (Get-Content "$g/gen.bin") -eq 'regen 7 main' -and (git -C $g rev-list --count origin/main..origin/f) -eq 1 -and (git -C $g show --stat --format= origin/f) -match 'a\.txt')
  $wm = pwsh @np $D wt commit -Dir "$r/outer" 2>&1 | ForEach-Object { "$_" } | Out-String
  & $J @{ repos = @(@{ name = 'shop'; checkout = "$r/outer" }) } $kl
  $wn = foreach ($rn in 'nosuch', 'shop') { pwsh @np $D wt new -Repo $rn -Branch b9 -Target main -Name n9 2>&1 | ForEach-Object { "$_" } | Out-String }; Remove-Item $kl
  Push-Location (Kd); $pu = pwsh @np $D pipes 2>&1 | ForEach-Object { "$_" } | Out-String; $puc = $LASTEXITCODE; Pop-Location; $pue = & { . "$k/skills/crafty/lib.ps1"; @(Read-KitLog calls ([datetime]0) | Where-Object verb -eq pipes)[-1].error }
  $null = pwsh @np $D checkpoint -Agent c9 -Step build 2>&1; $cr = Read-Json (Join-Path (TkPath $k agents) 'c9/resume-adhoc-c9.json')
  Expect "wt commit names -MessageFile; wt new -Repo <name> via repos[].checkout; pipes: exit 2 + usage (calls log too); checkpoint run adhoc-<agent> ($($cr.run))" ($wm -match '-MessageFile <file>' -and
    $wn[0] -match 'no repo nosuch' -and $wn[1] -notmatch 'no repo' -and $puc -eq 2 -and $pu -match 'Usage: pipes -Mrs' -and $pue -match 'Usage: pipes' -and $cr.run -eq 'adhoc-c9' -and (Test-Prose kit-report (Join-Path (TkPath $k agents) 'c9/resume-adhoc-c9.md')))
  # budget.stepHours (owner 2026-12-03): a step = since max(board joined, last checkpoint), live board entry only; a handoff at the cap = timeout
  $s8 = [datetime]'2026-12-03T10:00:00'; $b8 = Join-Path (TkPath $k board) 'c8.json'; New-Item -ItemType Directory -Force (Split-Path $b8) | Out-Null
  & $J @{ agent = 'c8'; joined = $s8.AddHours(-3).ToString('o'); beat = $s8.ToString('o'); status = 'working' } $b8; $env:KIT_PARAM_BUDGET_STEPHOURS = '2'   # the cap, whatever this kit learned
  foreach ($c8 in @(0, 'commit', ''), @(3, 'mr', (Join-Path (Kd) 'h8.md')), @(4, 'ci', '')) { $env:KIT_NOW = $s8.AddHours($c8[0]).ToString('o'); if ($c8[0] -eq 4) { & $J @{ agent = 'c8'; joined = $s8.AddHours(-3).ToString('o'); status = 'left' } $b8 }
    $a8 = @('-Agent', 'c8', '-Run', 'r8', '-Step', $c8[1]) + @(if ($c8[2]) { '-Brief', $c8[2] }); $null = pwsh @np $D checkpoint @a8 2>&1 }   # splat: an inline @() reaches pwsh as one stringified array
  Remove-Item Env:KIT_NOW, Env:KIT_PARAM_BUDGET_STEPHOURS; $env:KIT_PARAM_GUARD_BASHPARSEMS = '1'
  $o8 = & { . "$k/skills/crafty/lib.ps1"; . "$k/skills/crafty/adapters/guard-scripts.ps1"; $p8 = Test-KitBashParse 'echo "x'; "$p8|" + (@(Read-KitLog params ([datetime]0) | Where-Object { $_.key -in 'budget.stepHours', 'guard.bashParseMs' } | ForEach-Object { "$($_.key)=$([math]::Round([double]$_.v, 1))/$($_.r)" }) -join ',') }
  Remove-Item Env:KIT_PARAM_GUARD_BASHPARSEMS
  Expect "observations: checkpoint gaps -> budget.stepHours (3 h ok from joined, 3 h handoff = timeout, a left board entry none); a bash -n past guard.bashParseMs = timeout ($o8)" ("$o8" -match '^\|budget\.stepHours=3/ok,budget\.stepHours=3/timeout,guard\.bashParseMs=[\d.]+/timeout$')
} finally { Remove-Item Env:CLAUDE_WT_ROOT -ErrorAction SilentlyContinue }
# migrations: own check, else the migrations.tool adapter, else UNRUN: liquibase.tests.ps1
$sd = Join-Path (Kd) 'stack-only'; New-Item -ItemType Directory -Force $sd | Out-Null; '{ "stack": "custom", "commands": { "compile": "echo ok" } }' | Set-Content "$sd/.claude-stack.json"
$out = pwsh @np $D gate -Dir $sd -Cmd 'echo gradlew build' 2>&1 | Out-String
Expect 'gate: runs the command; no heap cap without adapters/build-heap.ps1' ($out -match '(?m)^gradlew build' -and $out -notmatch 'jvmargs')
$lr = Join-Path (Kd) lock-repo; $null = mkdir -Force "$lr/api"; $env:LOCK_LOG = "$lr/log"
'{ "stack": "custom", "commands": { "test": "node t.js {tests}" } }' | Set-Content "$lr/api/.claude-stack.json"
'const f=require("fs"),a=w=>f.appendFileSync(process.env.LOCK_LOG,w);a("s");setTimeout(()=>a("e"),1500)' | Set-Content "$lr/api/t.js"
'BaseDb' | Set-Content "$lr/api/ADb.java"; 'C' | Set-Content "$lr/api/C.java"; Save-GitRepo $lr i
git init -q "$lr-s"; git -C "$lr-s" -c protocol.file.allow=always submodule add -q $lr sub; git -C "$lr-s/sub" worktree add -q "$lr-w"   # a submodule's worktree
& $J @{ repos = @(@{ name = 'lr'; checkout = "$lr-s/sub"; exclusiveTests = @(@{ dir = 'api'; match = 'BaseDb'; lock = 'db' }) }) } "$k/skills/crafty/kit.local.json"
$lp = { param($t, $c = '', $w = 5) Start-Process $pwshExe "-NoProfile -Command `$env:KIT_PARAM_GATE_WAITMINUTES='$w'; & '$D' check -Dir '$lr-w/api' -Step test -Tests $t -Force; exit `$LASTEXITCODE" -PassThru -NoNewWindow -RedirectStandardOutput "$lr/o$t$c" }
$wx = { foreach ($p in $args) { $null = $p.Handle; $p.WaitForExit() } }; $p1 = & $lp ADb; $p2 = & $lp ADb#m 2; & $wx $p1 $p2; $t = Get-Content $env:LOCK_LOG -Raw; $wt = Get-Content "$lr/oADb*" -Raw
$h = Start-Process $pwshExe "-NoProfile -Command . '$k/skills/crafty/crafty.ps1'; `$null = Use-KitLock db hx; sleep 60" -PassThru -NoNewWindow; for ($i = 0; $i -lt 50 -and -not (Select-String hx "$(TkPath $k runtimes)/locks.json" -Quiet -EA 0); $i++) { sleep -m 200 }
$c3 = & $lp C; $c4 = & $lp ADb 4 0.03; & $wx $c3 $c4; $h.Kill(); $h.WaitForExit(); $free = pwsh -NoProfile -Command ". '$(Lib)'; (Get-KitLockState).held.Count"
Expect "check: exclusiveTests serial ($t), non-match free, cap exit 3, dead holder dropped" ($t -eq 'sese' -and $p1.ExitCode + $p2.ExitCode + $c3.ExitCode -eq 0 -and (gc "$lr/oC" -Raw) -notmatch 'for lock' -and $wt -match 'waiting for lock db held by' -and $c4.ExitCode -eq 3 -and (gc "$lr/oADb4" -Raw) -match 'held by hx since' -and $free -eq 0)
Remove-Item "$k/skills/crafty/kit.local.json"
# gate: half the file cache counts; the queue head starts after 20 min above a 5% floor
$gt = @'
. $args[0]
"kinds:$((@('py -m unittest', 'py t/test_a.py', 'echo running tests', 'ng test', 'mvn package -DskipTests', 'mvn verify', 'npx tsc --noEmit -p cypress/tsconfig.json', 'npx cypress run', 'docker compose -f a.yml up -d', 'npx playwright test') | ForEach-Object { Get-GateKind $_ }) -join ',' -eq 'python,python,other,ng-test,maven,maven-test,typecheck,cypress,docker,e2e')"
$pk = Join-Path $args[1] 'gate-pkg'; New-Item -ItemType Directory -Force $pk | Out-Null; '{"scripts":{"test:api":"cypress run --spec x","test":"jest"},"devDependencies":{"@testcontainers/mysql":"1"}}' | Set-Content "$pk/package.json"
$pm = Join-Path $args[1] 'gate-pom/mod'; New-Item -ItemType Directory -Force $pm | Out-Null; '<artifactId>testcontainers</artifactId>' | Set-Content "$pm/pom.xml"
"pkgkind:$((Get-GateKind 'yarn test:api' $pk) -eq 'cypress' -and (Get-GateKind 'yarn test' $pk) -eq 'js-test' -and (Test-GateContainers $pk) -and (Test-GateContainers (Split-Path $pm)) -and -not (Test-GateContainers (New-Item -ItemType Directory -Force (Join-Path $args[1] 'gate-none')).FullName))"
function docker { $global:LASTEXITCODE = 0; "1.5GiB / 15GiB`n512MiB / 15GiB`n0B / 0B" }
"ctrgb:$((Get-GateContainerGB) -eq 2)"
"histcmd:$((Get-GateHistCmd 'mvn -f C:\w\a\p.xml' 'C:/W/a') -eq 'mvn -f .\p.xml' -and (Get-GateHistCmd ('x' * 200) 'C:\w').Length -eq 120)"
"cache:$((Get-GateAvailGB ([pscustomobject]@{ AvailGB = 13.6; CacheGB = 21 })) -eq 24.1)"
# commit over gate.commitRatio (0.95) x RAM counts as used: new starts queue before the pagefile takes it; under it: unchanged
"commit:$((Get-GateAvailGB ([pscustomobject]@{ AvailGB = 13.6; CacheGB = 21; TotalGB = 64; CommitGB = 70.8 })) -eq 14.1 -and (Get-GateAvailGB ([pscustomobject]@{ AvailGB = 13.6; CacheGB = 21; TotalGB = 64; CommitGB = 40 })) -eq 24.1)"
"keep:$((Test-GateStart 11 10 0 64) -and -not (Test-GateStart 9 10 5 64))"
"starved:$((Test-GateStart 4 10 25 64) -and -not (Test-GateStart 2 10 25 64))"
'@
Expect-Each (Invoke-PsTest 'gate-test' $gt @($D, $k)) 'gate: #' 'cache', 'commit', 'keep', 'starved', 'kinds', 'histcmd', 'pkgkind', 'ctrgb'
$na = Join-Path $k 'skills/crafty/adapters/note_test.ps1'; New-Item -ItemType Directory -Force (Split-Path $na) | Out-Null
"Register-KitAdapter 'guard' 'note' @{ check = { param(`$a) if (`$a.cmd -match 'notecmd') { @{ note = 'lease noted' } } } }" | Set-Content $na
$gn = Px $D guard -Json '{"tool_name":"Bash","tool_input":{"command":"notecmd x"}}' | Out-String; Remove-Item $na
Expect "guard: an adapter's note is context, no decision ($gn)" ($gn -match '"additionalContext":"lease noted"' -and $gn -notmatch 'permissionDecision')
$lw = New-LinkedKit 'main kit' @{ tracker = @{ type = 'jira' }; zz = @(@{ p = 'q' }) }
$tt = pwsh -NoProfile -Command ". '$lw/skills/crafty/lib.ps1'; Get-KitSetting 'tracker.type' 'none'; (Get-KitSetting 'zz' 'dflt').p; Invoke-GitFetch -Dir '$lw' -TimeoutSec 20" 2>&1 | Out-String
Expect 'lib: a linked worktree reads the main clone''s kit.local.json (a list of one object stays a list); fetch in a path with spaces runs (no origin: warning, $false)' ($tt -match '(?m)^jira' -and $tt -match '(?m)^q\r?$' -and $tt -match 'git fetch in .*kit wt failed' -and $tt -match '(?m)^False')
$jm = Join-Path (Kd) 'jm'; New-Item -ItemType Directory -Force $jm | Out-Null; '{"id":"old"}' | Set-Content "$jm/old.json"; '{"id":"new"}' | Set-Content "$jm/new.json"; (Get-Item "$jm/old.json").LastWriteTimeUtc = [datetime]::UtcNow.AddHours(-9)
$jmr = & { . (Lib); "$((Read-KitJsonFiles $jm '*.json' 6).id -join ',')|$((Read-KitJsonFiles $jm | Sort-Object id).id -join ',')" }
Expect "Read-KitJsonFiles -MaxAgeHours: files older than the window are skipped, none given reads all ($jmr)" ($jmr -eq 'new|new,old')
Remove-TestKit $k
# ---- OS helpers on Linux / macOS
$k = New-TestKit posix
if ($IsWindows) { 'SKIP posix (Linux / macOS only)' } else {
  $r = pwsh -NoProfile -Command ". '$k/skills/crafty/lib.ps1'; `$m = Get-SysMem; `$p = @(Get-SysProcs | Where-Object Id -eq `$PID); `$d = Join-Path '$(Kd)' 'l'; New-DirLink `$d '$(Kd)'; ""`$(`$m.TotalGB -gt 0 -and `$m.AvailGB -gt 0)|`$(`$p.Count)|`$(@(Get-DirLinks '$(Kd)' 1).Count)""" 2>&1 | Out-String
  Expect "posix: memory, own process, a directory link ($($r.Trim()))" ($r.Trim() -match '^True\|1\|1$')
}
$gf = Invoke-PsTest gitfetch '. $args[0]; $d = $args[1]; git init -q $d; git -C $d remote add origin "$d-o.git"; Invoke-GitFetch $d 10 3>$null; git init -q --bare "$d-o.git"; Invoke-GitFetch $d 10' @((Lib), (Join-Path (Kd) 'gf'))
Expect 'Invoke-GitFetch: a failed fetch is not memoized' (($gf -join ',') -eq 'False,True')
if ($IsWindows) {   # Stop-KitProcessTree: child first, root last (a root killed first: a starting child's FailFast popup)
  $tkF = Join-Path (Kd) 'tree-parent.ps1'; Set-Content $tkF '$treeOut = pwsh -NoProfile -Command "Start-Sleep 60"; $treeOut'
  $tkP = Start-Process pwsh -ArgumentList '-NoProfile', '-File', $tkF -PassThru @TkHide; $tkC = $null
  for ($i = 0; $i -lt 150 -and -not $tkC; $i++) { $tkC = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($tkP.Id) AND Name='pwsh.exe'" -ErrorAction SilentlyContinue | Select-Object -First 1; if (-not $tkC) { Start-Sleep -Milliseconds 200 } }
  $tkCp = Get-Process -Id $tkC.ProcessId; $null = $tkCp.Handle; & { . (Lib); Stop-KitProcessTree $tkP }; $null = $tkP.WaitForExit(10000); $null = $tkCp.WaitForExit(10000)
  Expect "Stop-KitProcessTree: a pwsh child and its root gone, the child first ($($tkCp.ExitTime.ToString('HH:mm:ss.fff')) <= $($tkP.ExitTime.ToString('HH:mm:ss.fff')))" ($tkP.HasExited -and $tkCp.HasExited -and $tkCp.ExitTime -le $tkP.ExitTime)
}
# 2026-12-01: a reused parent id (100 -> 200 -> 100) and pid 0 (its own parent) spun the gate 20+ min holding its lock
$tgb = & { . (Lib); $sn = @{ procs = @{ 0 = 1GB; 100 = 1GB; 200 = 2GB }; kids = @{ 0 = @(0, 100); 100 = @(200); 200 = @(100) } }; "$(Get-KitTreeGB 100 $sn)|$(Get-KitTreeGB 0 $sn)" }
Expect "Get-KitTreeGB: a parent-id cycle and pid 0 end, each process counted once ($tgb)" ($tgb -eq '3|4')
# tidy-12 (wt push tried 4x): no push verb, exit 2 with the sync + git push hint
$wtPush = pwsh -NoProfile -File (Join-Path $k 'skills/crafty/crafty.ps1') wt push 2>&1 | Out-String; $wtPushRc = $LASTEXITCODE
Expect "crafty wt push: exit 2 naming wt sync, then git push ($wtPushRc)" ($wtPushRc -eq 2 -and $wtPush -match 'wt sync -Dir <wt>, then git -C <wt> push')
Remove-TestKit $k
Complete-Tests
