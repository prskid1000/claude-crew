#Requires -Version 7
<#
guard-2.tests.ps1: guard cases that start one pwsh each: new files outside every root, script rewrites, heredocs, the kit branch (and the org repo in a kit worktree), large writes, retired lane / dev-server rules.
Usage: pwsh -NoProfile -File <kit>/tests/guard-2.tests.ps1 (or tests/kit-tests.ps1 -Area guard-2). Extended set: the full run and a change to its own files.
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit guard2; $D = Join-Path $k 'skills/crafty/crafty.ps1'
$kl = "$k/skills/crafty/kit.local.json"
# (cap move from guard) stray writes (D:\tmpj.txt, D:\c.md): a new file at a drive root or outside every root is denied per write pattern; guard.writeRoots lets an owner-asked place through
$mvSwr = Invoke-PsTest 'guard-stray' @'
$d, $kd = $args; $dq = [IO.Path]::GetPathRoot($kd); $dm = '/' + $dq.Substring(0, 1).ToLower(); $sf = "kit-stray-$PID"; $dr = 'at a drive root'; $ou = 'outside the workspace'
$cases = @(@('Bash', "crafty.ps1 wt new x > $dq$sf.txt", $dr), @('Bash', "pokey.ps1 deployed > $dm/$sf.txt", $dr), @('Bash', "echo x >> `"$dq$sf.md`"", $dr),
  @('Bash', "git log | tee $dq$sf.txt", $dr), @('Bash', "cp a.txt $dq", $dr), @('Bash', "cd $dm/ && git log > $sf.txt", $dr),
  @('PowerShell', "git log | Out-File -FilePath $dq$sf.txt", $dr), @('PowerShell', "Set-Content -Path $dq$sf.txt -Value 1", $dr),
  @('PowerShell', "[IO.File]::WriteAllText('$dq$sf.txt', 'x')", $dr), @('PowerShell', "'p' | Set-Content `"/$sf.txt`"", $dr), @('PowerShell', "git init -q --bare /$sf.git", $dr),
  @('PowerShell', "git clone -q $kd /$sf", $dr), @('PowerShell', "git log > /dev/null; git log > /dev/stderr; git clone -q -b main /$sf.git; git init -b main; git clone https://h.example/r.git", ''),
  @('Bash', "git clone https://h.example/r.git $dm/$sf 2>&1", $dr), @('Bash', "git -c a=b clone git@h.example:r.git $dm/$sf", $dr), @('PowerShell', "git init $sf", $dr, $dq),@('Write', "$dq$sf.md", $dr), @('Bash', "echo x > ~/$sf.txt", $ou), @('Write', "~/$sf/notes.md", $ou),
  @('Bash', "cat $dq$sf.txt; git -C $dq status 2>/dev/null >/dev/null; echo x > nul; echo a > x:y; ls $dm > $kd/$sf.txt; echo x > ~/.claude/$sf/n.md", ''),
  @('PowerShell', "Get-Content $dq$sf.txt; 'x' | Out-File ~/Downloads/$sf.html; git log > $kd/$sf.txt; 1 > `$null", ''), @('Write', "~/Downloads/$sf.html", ''),
  @('PowerShell', "New-Item -ItemType Directory -Force -Path $kd/o; git log | Out-File -Encoding utf8 $kd/a.txt", '', $dq))   # option values from a cwd outside every root
foreach ($c in $cases) {
  $ti = if ($c[0] -eq 'Write') { @{ file_path = $c[1] } } else { @{ command = $c[1] } }
  $o = (& $d guard -Json (@{ tool_name = $c[0]; cwd = $(if ($c[3]) { $c[3] } else { $kd }); tool_input = $ti } | ConvertTo-Json -Compress)) -join ''
  $ok = if ($c[2]) { $o -match '"deny"' -and $o -match ([regex]::Escape($c[2]) + '.*dir -Agent') } else { $o -notmatch '"deny"' }; if (-not $ok) { "FAIL $($c[0]) $($c[1]) -> $o" }
}
$kl = "$kd/skills/crafty/kit.local.json"; '{"guard":{"writeRoots":["~/' + $sf + '"]}}' | Set-Content $kl
if (((& $d guard -Json (@{ tool_name = 'Write'; cwd = $kd; tool_input = @{ file_path = "~/$sf/notes.md" } } | ConvertTo-Json -Compress)) -join '') -match '"deny"') { 'FAIL writeRoots' }; Remove-Item $kl
'@ @($D, $k)
Expect "guard: new files at a drive root or outside every root denied (redirect, tee, cp, cd + redirect, Out-File, Set-Content, WriteAllText, Write, PowerShell /x, git init / clone <dir>); reads, /dev/null, nul, kit, ~/.claude, Downloads, guard.writeRoots pass ($mvSwr)" (-not "$mvSwr".Trim())
# guard: a script in command position is denied with its exact rewrite (retro 2026-11-17)
$mvRw = foreach ($mvC in 'skills/bossy/bossy.ps1 learn -Skill kitty -Kind win', 'cd x && tools/run.py --n 2', 'skills/pokey/pokey.ps1 results patch -Patch ''{"set":{"T1":{"verify":"a | b; c"}}}''', 'tools/a.py --msg it''s --n 2 | head', 'skills/pokey/pokey.ps1 api -Path "D:\x\" -Flag 1') { $mvJ = @{ tool_name = 'Bash'; cwd = $k; tool_input = @{ command = $mvC } } | ConvertTo-Json -Compress; (pwsh -NoProfile -File (Join-Path $k 'skills/crafty/crafty.ps1') guard -Json $mvJ) -join '' }
# owner 2026-11-27 (audit pick 1): the command runs rewritten (updatedInput), the rest of the line verbatim; what Bash cannot parse stays denied
$mvRwTo = @($mvRw | ForEach-Object { $ro = $_ | ConvertFrom-Json; if ($ro.hookSpecificOutput.updatedInput) { $ro.hookSpecificOutput.updatedInput.command } else { 'DENY ' + $ro.hookSpecificOutput.permissionDecisionReason } })
Expect "guard: a .ps1 / .py in command position runs rewritten through pwsh -File / python -X utf8, the rest verbatim ($($mvRwTo -join ' | '))" ($mvRwTo[0] -ceq 'pwsh -NoProfile -File skills/bossy/bossy.ps1 learn -Skill kitty -Kind win' -and $mvRwTo[1] -ceq 'cd x && python -X utf8 tools/run.py --n 2' -and
  $mvRwTo[2] -ceq 'pwsh -NoProfile -File skills/pokey/pokey.ps1 results patch -Patch ''{"set":{"T1":{"verify":"a | b; c"}}}''' -and $mvRwTo[3] -match '^DENY kit guard: Bash cannot parse' -and $mvRwTo[4] -match '^DENY kit guard: Bash cannot parse')
$mvEnv = foreach ($mvC in "export CLAUDE_AGENT='t'; & skills/bossy/bossy.ps1 track add -Mrs 'r!9' 2>&1 | tail -5", "`$env:CLAUDE_AGENT='p'; & skills/bossy/bossy.ps1 launch -List") { $mvJ = @{ tool_name = 'Bash'; cwd = $k; tool_input = @{ command = $mvC } } | ConvertTo-Json -Compress; "$(((pwsh -NoProfile -File (Join-Path $k 'skills/crafty/crafty.ps1') guard -Json $mvJ) -join '' | ConvertFrom-Json).hookSpecificOutput.updatedInput.command)" }
Expect "guard rewrite keeps 2>&1 and an env var set before it (Bash: `$env:X= becomes export X=; retro 2026-11-22: $($mvEnv -join ' | '))" ($mvEnv[0] -ceq "export CLAUDE_AGENT='t'; pwsh -NoProfile -File skills/bossy/bossy.ps1 track add -Mrs 'r!9' 2>&1 | tail -5" -and $mvEnv[1] -ceq "export CLAUDE_AGENT='p'; pwsh -NoProfile -File skills/bossy/bossy.ps1 launch -List")
# a heredoc fed to pwsh -Command - is PowerShell: & <script>.ps1 there runs in place (retro 2026-11-22: 50+ false blocks)
$mvHd = foreach ($mvC in "pwsh -NoProfile -Command - <<'EOF'`n`$j = 'a'`n& 'skills/pokey/pokey.ps1' results patch -Code T1`nEOF", "cat <<'PS' | pwsh -NoProfile -Command -`n& skills/pokey/pokey.ps1 api`nPS", "bash <<'EOF'`nskills/pokey/pokey.ps1 api`nEOF") {
  $mvJ = @{ tool_name = 'Bash'; cwd = $k; tool_input = @{ command = $mvC } } | ConvertTo-Json -Compress; $mvHo = (pwsh -NoProfile -File (Join-Path $k 'skills/crafty/crafty.ps1') guard -Json $mvJ) -join ''; $(if ($mvHo -match '"deny"') { 'deny' } elseif ($mvHo -match '"updatedInput"') { 'rw' } else { 'allow' }) }
Expect "guard: & pokey.ps1 in a pwsh heredoc (either form) runs; the same in a bash heredoc runs rewritten through pwsh -File ($($mvHd -join ','))" (($mvHd -join ',') -eq 'allow,allow,rw')
# guard: the kit's protected branch = kitBranch, else main
$mvGi = -not (Test-Path "$k/.git"); if ($mvGi) { git init -q $k }
$mvBr = foreach ($mvBv in '', 'trunk') { if ($mvBv) { & $J @{ kitBranch = $mvBv } $kl }; foreach ($mvBb in 'main', 'trunk') { "$($mvBv)/$($mvBb):$((& $D guard -Json (@{ tool_name = 'Bash'; cwd = $k; tool_input = @{ command = "git push origin --delete $mvBb" } } | ConvertTo-Json -Compress)) -join '' -match 'a protected kit branch')" } }
# the org repo cloned in a kit worktree (<wt>/org, kitty edits the org layer there): kit rules, main fast-forward pushes pass
$ogWt = Join-Path (Kd) 'kit-wt-org'; $ogLone = Join-Path (Kd) 'lone-org/org'
if ($mvGi) { git -C $k -c user.name=t -c user.email=t@t.t commit -q --allow-empty -m i }
git -C $k worktree add -q $ogWt -b kit/og 2>$null; git init -q "$ogWt/org"; git init -q $ogLone; & $J @{ org = @{ repo = 'https://h.example/team-org.git' } } $kl
git -C "$ogWt/org" remote add origin https://u@h.example/team-org; git -C $ogLone remote add origin https://h.example/team-org.git
$ogRes = foreach ($ogD in "$ogWt/org", 'product', $ogLone, 'remote') {
  if ($ogD -eq 'product') { git -C "$ogWt/org" remote set-url origin https://h.example/product.git; $ogD = "$ogWt/org" }
  if ($ogD -eq 'remote') { Remove-Item $kl; git -C $k remote add ogup https://h.example/kit.git; git -C "$ogWt/org" remote set-url origin https://h.example/kit-org.git; $ogD = "$ogWt/org" }   # no org.repo: a kit remote's <url>-org (.git once)
  $ogJ = @{ tool_name = 'Bash'; cwd = $k; tool_input = @{ command = 'git -C "' + $ogD + '" push origin HEAD:main' } } | ConvertTo-Json -Compress; [string](((& $D guard -Json $ogJ) -join '') -match 'push refused') }
git -C $k worktree remove --force $ogWt 2>$null; git -C $k remote remove ogup 2>$null
Expect "guard: a push to main from the org repo (origin = org.repo, or a kit remote's <url>-org) inside a kit worktree passes; the same folder with a product origin and a repo named org outside a worktree are refused ($($ogRes -join ','))" (($ogRes -join ',') -eq 'False,True,True,False')
if (Test-Path $kl) { Remove-Item $kl }; if ($mvGi) { Remove-Item -Recurse -Force "$k/.git" }
Expect "guard: kit branch = kitBranch, else main ($($mvBr -join ' '))" (($mvBr -join ' ') -eq '/main:True /trunk:False trunk/main:False trunk/trunk:True')
$lwk = New-TestKit lwguard
New-Item -ItemType Directory -Force (Join-Path $lwk 'skills/crafty/adapters') | Out-Null
if (-not (Test-Path (Join-Path $lwk 'skills/crafty/adapters/guard-localenv.ps1'))) { Copy-Item (Join-Path $(if ($Kit) { $Kit } else { $src }) 'skills/crafty/adapters/guard-localenv.ps1') (Join-Path $lwk 'skills/crafty/adapters') }
# large writes (owner 2026-11-18): bulk generators past data.maxRows, scratch schemas on a shared DB, big imports, full dumps, copied trees
$lwBigF = Join-Path $lwk 'big.sql'; $lwFs = [IO.File]::Create($lwBigF); $lwFs.SetLength(60MB); $lwFs.Dispose(); 'select 1;' | Set-Content (Join-Path $lwk 'small.sql')
$lwBad = @(foreach ($lwC in @(@('B', 'mysql -u root -e "CREATE DATABASE scratch_ie1"', $true), @('B', 'mysql -h 127.0.0.1 -P 3306 -u root -e "create schema if not exists bench"', $true),
    @('P', 'mysql -h 127.0.0.1 -P 53118 -u root -e "CREATE DATABASE t_area"', $false), @('B', 'mysqladmin -u root create bench', $true),
    @('B', 'mysql -P 3317 -e "INSERT INTO t (n) WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM s WHERE n < 2000000) SELECT n FROM s"', $true),
    @('B', 'mysql -P 3317 -e "WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM s WHERE n < 50) SELECT n FROM s"', $false),
    @('B', 'python -X utf8 -c "cur.executemany(q, [(i,) for i in range(1_000_000)])"', $true), @('B', 'psql -c "insert into t select generate_series(1, 500000)"', $true),
    @('B', "mysql -P 3317 db < $lwBigF", $true), @('B', "mysql -P 3317 db < $(Join-Path $lwk 'small.sql')", $false), @('B', 'mysqldump -u root --all-databases > all.sql', $true),
    @('B', 'mysqldump -u root shop orders > o.sql', $false), @('P', 'Copy-Item D:/w/api/node_modules D:/w2/api/node_modules -Recurse', $true), @('B', 'cp -r ../_deps/node_modules .', $true),
    @('B', 'cp -r src/fixtures tests/', $false), @('B', 'git log --grep "CREATE DATABASE" --oneline', $false), @('B', 'gh api repos/x/pulls/123456789', $false),
    @('B', 'for i in $(seq 1 5); do curl -s --port 53118 x; done', $false), @('B', 'bossy.ps1 learn -Text "bench made 2100000 rows via generate_series"', $false),
    @('B', 'rg -n "CREATE DATABASE|mysql " skills', $false), @('B', 'cp -r docs/mysql-notes docs2/', $false), @('B', 'cp -r app/build.gradle bak/', $false),
    @('P', '& "C:\Program Files\MySQL\bin\mysql.exe" -u root -e "CREATE DATABASE scratch"', $true), @('B', 'envy.ps1 status; mysql -e "CREATE DATABASE x"', $true),
    @('B', 'python -c "rows = range(10**6)"', $false), @('B', 'python -c "import pymysql; c.executemany(q, [(i,) for i in range(10**6)])"', $true), @('B', 'for i in {1..2000000}; do echo $i; done > ids.txt', $true), @('B', 'MYSQL_TCP_PORT=3317 mysql -e "CREATE DATABASE x"', $false),
    @('B', 'git -C ../api archive abc123 | tar -x -C x', $true), @('P', 'git archive --format=zip -o r.zip HEAD', $true), @('B', 'git archive HEAD svc/tools.py | tar -x', $false), @('B', 'git archive --list', $false), @('B', 'git log --grep archive', $false), @('B', 'git --no-pager -c a=b archive HEAD > r.tar', $true),
    @('B', 'python -c "for i in range(int(1e6)): pass"', $false), @('B', "python - <<'EOF'`ns = s.replace('range/1e6', 'range/1e3')`nEOF", $false), @('B', 'echo "decisions dec-12..20000 merged"', $false), @('B', 'seq 1 5000000 > ids.csv', $true), @('B', 'aws wafv2 get-web-acl --id 0b6a1c2d-1e2f-4a3b-93e6-5c4d3e2f1a0b; cat > d.json <<EOF
{"Quantity":2,"PriceClass":"PriceClass_100","CallerReference":"x-$(date +%s)"}
EOF', $false), @('B', 'bossy.ps1 board msg -Text "commit 031832e5 is pushed; range of work done"', $false))) {   # K98: a uuid group (93e6), a commit sha (031832e5) is no 10^k generator; audit 2026-11-27: a generator without a DB or file write is no data
  $lwJson = @{ tool_name = @{ P = 'PowerShell'; B = 'Bash' }[$lwC[0]]; cwd = $lwk; tool_input = @{ command = $lwC[1] } } | ConvertTo-Json -Compress   # cwd: a run from a drive root denies `> x` for its own reason
  $lwOut = pwsh @np (Join-Path $lwk 'skills/crafty/crafty.ps1') guard -Json $lwJson | Out-String
  if (($lwOut -match '"permissionDecision":"deny"' -and $lwOut -match 'writes large data') -ne $lwC[2]) { $lwC[1] } })
Expect "guard large-writes: bulk generators, shared-DB scratch schemas, big imports, full dumps, copied trees, whole-repo exports denied; small or scoped ones allowed ($($lwBad -join ' | '))" (-not $lwBad.Count)
# rule-full-near (owner 2026-12-01): an agent's wide kit-tests run, the idle runs' marker or a whole product suite denied; its pick, named tests, the main session pass; rows: command, agent, deny
$ftBad = @(foreach ($ftC in @(@('pwsh -NoProfile -File tests/kit-tests.ps1 -Full', 1, $true), @('pwsh -File tests/kit-tests.ps1 -Set essential', 1, $true), @('pwsh -File tests/kit-tests.ps1 -Area all', 1, $true),
    @('pwsh -File tests/kit-tests.ps1 -Area a,b,c,d,e,f,g,h,i,j,k', 1, $true), @('$env:KIT_TESTS_WIDE = 1; pwsh -File tests/kit-tests.ps1', 1, $true), @('& D:/k/skills/crafty/crafty.ps1 check -Dir api -Step test -AllTests', 1, $true),
    @('pwsh -File tests/kit-tests.ps1 -Area guard,guard-2', 1, $false), @('pwsh -File tests/kit-tests.ps1', 1, $false), @('& D:/k/skills/crafty/crafty.ps1 check -Dir api -Step test -Tests A -Touched', 1, $false),
    @('git commit -m "fix: kit-tests.ps1 -Full refused"', 1, $false), @('git log -S KIT_TESTS_WIDE --oneline', 1, $false), @('Remove-Item Env:KIT_TESTS_FULL', 1, $false),
    @('pwsh -File tests/kit-tests.ps1 -Full', 0, $false))) {
  $ftJson = @{ tool_name = 'PowerShell'; cwd = $lwk; tool_input = @{ command = $ftC[0] } }; if ($ftC[1]) { $ftJson.agent_id = 'a1b2c3' }
  $ftOut = pwsh @np (Join-Path $lwk 'skills/crafty/crafty.ps1') guard -Json ($ftJson | ConvertTo-Json -Compress) | Out-String
  if (($ftOut -match '"permissionDecision":"deny"' -and $ftOut -match 'rule-full-near') -ne $ftC[2]) { "$($ftC[0]) (agent $($ftC[1]))" } })
Expect "guard full-tests (rule-full-near): an agent's -Full / -Set / -Area all or over kitTests.maxAreas / KIT_TESTS_WIDE / check -AllTests denied; its pick, a short -Area list, named tests and the main session pass ($($ftBad -join ' | '))" (-not $ftBad.Count)
Remove-TestKit $lwk
# guard rules lane-push and dev-server retired 2026-11-27 (0 hits in 30 d, owner yes): lane pushes and hand-started dev servers pass the guard; rows: tool, command, deny
$lgk = New-TestKit leguard; New-Item -ItemType Directory -Force (Join-Path $lgk 'skills/crafty/adapters') | Out-Null
# New-TestKit links it already (harness list): a copy over the link failed while another area held the shared file
if (-not (Test-Path (Join-Path $lgk 'skills/crafty/adapters/guard-localenv.ps1'))) { Copy-Item (Join-Path $(if ($Kit) { $Kit } else { $src }) 'skills/crafty/adapters/guard-localenv.ps1') (Join-Path $lgk 'skills/crafty/adapters') }
$env:KIT_GUARD_SELFTEST_ACTIVE = '1'; $lgBad = @()
foreach ($lgC in @(@('P', 'git -C x push origin localenv/shop', $false), @('B', 'git push -u origin lane/shop-kestrel', $false), @('P', 'git push -u origin f/CU-1-x', $false), @('P', 'cd api; .\mvnw.cmd spring-boot:run', $false),
    @('B', 'npx ng serve --port 4200', $false), @('P', '& D:/kit/skills/envy/envy.ps1 up -Env shop', $false), @('B', 'yarn start', $false), @('P', 'dotnet watch run', $false),
    @('B', 'rg "ng serve" src', $false), @('B', 'git log -S bootRun --oneline', $false), @('P', 'git commit -m "fix: ng serve proxy"', $false), @('B', 'npm run dev:build', $false),
    @('P', 'dotnet run -- migrate', $false), @('B', 'cd web && yarn start', $false), @('B', 'git push origin --delete localenv/shop', $false),
    @('B', 'PORT=4201 npm start', $false), @('P', 'Start-Process yarn -ArgumentList start', $false),
    @('B', 'nohup yarn start &', $false), @('B', 'npx --yes ng serve', $false), @('B', 'yarn --cwd web start', $false), @('B', 'yarn workspace web start', $false),
    @('B', 'yarn lint --fix', $false), @('B', 'npm run dev:build -- --watch=false', $false))) {
  $lgJson = @{ tool_name = @{ P = 'PowerShell'; B = 'Bash' }[$lgC[0]]; tool_input = @{ command = $lgC[1] } } | ConvertTo-Json -Compress
  $lgDen = (pwsh @np (Join-Path $lgk 'skills/crafty/crafty.ps1') guard -Json $lgJson | Out-String) -match '"permissionDecision":"deny"'
  if ($lgDen -ne $lgC[2]) { $lgBad += $lgC[1] }
}
Remove-Item Env:KIT_GUARD_SELFTEST_ACTIVE
Expect "guard: lane pushes and hand-started dev servers pass (rules retired), the rest allowed ($($lgBad -join ' | '))" (-not $lgBad.Count)
Remove-TestKit $lgk
# MR only (steps.buildy.merge mr-only, a setting since 2026-12-01): the guard denies CLI merges (KIT_NO_TASK too), Invoke-HostVerb refuses mr.merge
# (a deploy MR passes), and the merge verb has no call site beyond the three that check the hold
'{"guard":{"layout":"block"},"steps":{"buildy":{"merge":"mr-only"}},"gitHostType":"command"}' | Set-Content $kl
$moShop = Join-Path (Kd) 'mo-shop'; git init -q -b f/TT-1-x $moShop; git -C $moShop remote add origin 'https://h.example/g/shop.git'
$mo = Invoke-PsTest 'guard-mr-only' @'
$d, $kd, $shop = $args; . $d
Update-KitTracking { param($t) $t.tasks['T1'] = @{ task = 'T1'; mrs = @('shop!12') } }
foreach ($c in @(@('cli-tracked', 'glab mr merge 12 --yes'), @('cli-gh', 'gh pr merge 12 --squash'), @('cli-escape', 'KIT_NO_TASK="x" glab mr merge 12'),
    @('rest-glab', 'glab api -X PUT projects/g%2Fshop/merge_requests/12/merge'), @('rest-gh', 'gh api -X PUT repos/g/shop/pulls/12/merge'),
    @('rest-curl', 'curl -s -X PUT -H "PRIVATE-TOKEN: $T" "https://h.example/api/v4/projects/7/merge_requests/12/merge"'))) {
  $j = @{ tool_name = 'Bash'; cwd = $shop; tool_input = @{ command = $c[1] } } | ConvertTo-Json -Compress
  "$($c[0]):$((& $d guard -Json $j) -join '' -match 'MR only')" }
$j = @{ tool_name = 'Bash'; cwd = $shop; tool_input = @{ command = 'glab mr create --title "fix: x" --fill' } } | ConvertTo-Json -Compress
"create-passes:$(-not ((& $d guard -Json $j) -join '' -match 'deny'))"
$j = @{ tool_name = 'Bash'; cwd = $shop; tool_input = @{ command = 'gh api repos/g/shop/pulls/12/merge --method GET; git commit -m "docs: glab api merge_requests/1/merge"' } } | ConvertTo-Json -Compress
"rest-get-passes:$(-not ((& $d guard -Json $j) -join '' -match 'deny'))"
# the host's own MR read decides a deploy MR: 13 is deploy/stage, 14 a work branch, 15 deploy/x (only a caller's claim stops it)
$global:hit = 0; Register-KitAdapter 'git-host' 'fakehost' @{ 'mr.merge' = { $global:hit++; @{ state = 'merged' } }
  'mr.get' = { param($a) @{ iid = $a.n; source_branch = @{ 13 = 'deploy/stage'; 14 = 'f/TT-1-x'; 15 = 'deploy/x' }[[int]$a.n]; target_branch = 'stage' } } }
$r1 = try { $null = Invoke-HostVerb 'mr.merge' @{ type = 'fakehost'; repo = 'g/shop'; n = 12; method = 'squash' }; 'merged' } catch { "$_" }
"host-refused:$($r1 -match 'MR only' -and $global:hit -eq 0)"
$r2 = try { $null = Invoke-HostVerb 'mr.merge' @{ type = 'fakehost'; repo = 'g/shop'; n = 13; method = 'merge'; deployMr = $true }; 'merged' } catch { "$_" }
"deploy-passes:$($r2 -eq 'merged' -and $global:hit -eq 1)"
$r3 = try { $null = Invoke-HostVerb 'mr.merge' @{ type = 'fakehost'; repo = 'g/shop'; n = 14; deployMr = @{ source = 'deploy/x'; target = 'main' } }; 'merged' } catch { "$_" }
"spoof-refused:$($r3 -match 'MR only' -and $global:hit -eq 1)"
$r4 = try { $null = Invoke-Host 'mr.merge' '{"type":"fakehost","repo":"g/shop","n":15,"deployMr":{"source":"deploy/x","target":"main"}}'; 'merged' } catch { "$_" }
"cli-spoof-refused:$($r4 -match 'MR only' -and $global:hit -eq 1)"
'@ @($D, $k, $moShop)
Expect-Each $mo 'MR only: # (guard denies CLI merges, host chokepoint refuses mr.merge, deploy MR passes, MR create passes)' @('cli-tracked', 'cli-gh', 'cli-escape', 'rest-glab', 'rest-gh', 'rest-curl', 'create-passes', 'rest-get-passes', 'host-refused', 'deploy-passes', 'spoof-refused', 'cli-spoof-refused') 8
# default (merge auto) and holdMerge alone (the owner's flow: a yes, then the merge): no MR-only deny
$mrlBad = @(foreach ($mrlK in '{"guard":{"layout":"block"},"gitHostType":"command"}', '{"guard":{"layout":"block"},"holdMerge":["shop"],"steps":{"buildy":{"merge":"auto"}},"gitHostType":"command"}') {
  $mrlK | Set-Content $kl
  foreach ($mrlC in 'KIT_NO_TASK=x glab mr merge 12', 'gh pr merge 12 --squash', 'glab api -X PUT projects/g%2Fshop/merge_requests/3/merge') {
    $mrlJ = @{ tool_name = 'Bash'; cwd = $moShop; tool_input = @{ command = $mrlC } } | ConvertTo-Json -Compress
    if ((pwsh @np $D guard -Json $mrlJ) -join '' -match 'MR only') { "$mrlC ($mrlK)" } } })
$mrlHost = Invoke-PsTest 'guard-hold-host' @'
$d = $args[0]; . $d
$global:hit = 0; Register-KitAdapter 'git-host' 'fakehost' @{ 'mr.merge' = { $global:hit++; @{ state = 'merged' } } }
$r = try { $null = Invoke-HostVerb 'mr.merge' @{ type = 'fakehost'; repo = 'g/shop'; n = 12; method = 'squash' }; 'merged' } catch { "$_" }; "hold-host:$($r -eq 'merged' -and $global:hit -eq 1)"
'@ @($D)
Expect "MR only off: default and holdMerge alone deny no CLI / REST merge, host mr.merge merges ($($mrlBad -join ' | ') $mrlHost)" (-not $mrlBad.Count -and "$mrlHost" -match 'hold-host:True')
$moSites = @(Get-ChildItem (Join-Path $src 'skills'), (Join-Path $src 'workflows') -Recurse -File -Include *.ps1, *.py, *.js, *.mjs | Select-String -Pattern "Invoke-HostVerb\s+'mr\.merge'|H\('mr\.merge'|Invoke-HostApi\b[^\n]*(?:merge_requests|pulls)/[^/\s]+/merge\b|\bhost\s+['`"]?mr\.merge\b" |
  ForEach-Object { "$($_.Filename):$(if ($_.Line -match 'deployMr') { 'deploy' } else { 'checked' })" } | Sort-Object)
$moBossy = Get-Content (Join-Path $src 'skills/bossy/bossy.ps1') -Raw; $moDev = Get-Content (Join-Path $src 'skills/crafty/devtools.py') -Raw
Expect "MR only: the merge verb is called only by devtools.py (after held()), bossy.ps1 track run (after Test-KitMergeHeld) and deploy-merge.ps1 (deployMr) ($($moSites -join ', '))" (
  ($moSites -join ',') -eq 'bossy.ps1:checked,deploy-merge.ps1:deploy,devtools.py:checked' -and $moBossy -match "(?s)Test-KitMergeHeld \`$amProj(?:(?!\n  '\w+' \{).)*Invoke-HostVerb 'mr\.merge'" -and
  $moDev -match "(?s)def _auto_merge\((?:(?!\ndef ).)*if held\(proj\):(?:(?!\ndef ).)*H\('mr\.merge'")
# tidy-12 (919 repeated denies in one session): one agent's 3rd identical deny is a STOP naming the allowed tool; another agent or call starts over
$rpCalls = @(@('a1', 'grep -r x skills'), @('a1', 'grep -r x skills'), @('a2', 'grep -r x skills'), @('a1', 'grep -r x skills'), @('a1', 'grep -r y skills'))
$rpBt = $env:KIT_GUARD_BASETOOLS; $env:KIT_GUARD_BASETOOLS = 'on'   # the harness turns base-tool rules off
$rpOut = foreach ($rpC in $rpCalls) { $rpJ = @{ tool_name = 'Bash'; cwd = $k; session_id = 'rp1'; agent_id = $rpC[0]; tool_input = @{ command = $rpC[1] } } | ConvertTo-Json -Compress
  "$(((pwsh -NoProfile -File $D guard -Json $rpJ) -join '' | ConvertFrom-Json).hookSpecificOutput.permissionDecisionReason)" }
$env:KIT_GUARD_BASETOOLS = $rpBt
$rpKind = @($rpOut | ForEach-Object { if ($_ -match '^kit guard STOP: .*denied 3 times.*use Grep\.') { 'stop' } elseif ($_) { 'deny' } else { 'ok' } })
Expect "guard: one agent's 3rd identical deny is a STOP naming Grep; another agent, another call start over ($($rpKind -join ' '))" (($rpKind -join ' ') -eq 'deny deny deny stop deny')
Remove-TestKit $k
Complete-Tests
