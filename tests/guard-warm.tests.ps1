#Requires -Version 7
<#
guard-warm.tests.ps1: the warm PreToolUse guard (guard_client.mjs + guard_server.ps1, K48): the same answers as crafty.ps1 guard,
a fast call once the server runs, a caller's env per call, a kit file change ends the server (the next call is plain again);
the plain guard's secrets and kit-evidence rules.
Usage: pwsh -NoProfile -File <kit>/tests/guard-warm.tests.ps1 (or tests/kit-tests.ps1 -Area guard-warm). Exit codes: 0 pass · 1 a check failed.
#>
param([string]$Kit)
. $(if ($Kit) { Join-Path $Kit 'tests/harness.ps1' } else { Join-Path $PSScriptRoot 'harness.ps1' })
$TestKitFiles = @('skills/crafty/guard_client.mjs', 'skills/crafty/guard_server.ps1')
$k = New-TestKit gwarm; $D = Join-Path $k 'skills/crafty/crafty.ps1'; $gc = Join-Path $k 'skills/crafty/guard_client.mjs'
$kw = (Resolve-Path -LiteralPath $k).Path.TrimEnd('\', '/'); $mine = { @($(if ($IsWindows) { Get-CimInstance Win32_Process -Filter "Name='pwsh.exe' AND CommandLine LIKE '%guard[_]server%'" -Property ProcessId, CommandLine -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ Id = [int]$_.ProcessId; CommandLine = $_.CommandLine } } } else { Get-Process pwsh -ErrorAction SilentlyContinue }) | Where-Object { "$($_.CommandLine)".Contains("$kw$([IO.Path]::DirectorySeparatorChar)skills") -and "$($_.CommandLine)" -like '*guard_server*' }) }   # this kit's servers only
# plain guard rules (moved from guard.tests.ps1: file cap)
# test logins (owner 2026-11-19): a command reading targets.local.json is denied; a grep of the bare name, check-ignore or ls pass
$sec = foreach ($c in @(@('cat', 'cat skills/pokey/targets.local.json'), @('gc', 'Get-Content D:\k\skills\pokey\targets.local.json | ConvertFrom-Json'), @('py', "python -c `"print(open('skills/pokey/targets.local.json').read())`""),
    @('sls', 'Select-String pass D:/k/skills/pokey/targets.local.json'), @('pattern', 'grep -n targets.local.json README.md; git check-ignore -q skills/pokey/targets.local.json; ls skills/pokey/targets.local.json'),
    @('msg', "git commit -m `"fix: never cat targets.local.json; copy names only`""), @('msgq', "git -C x commit -m 'docs: cp targets.local.json is denied'"),
    @('msgdoc', "git commit -m `"`$(cat <<'EOF'`nfix: a guard read of targets.local.json (copy)`nEOF`n)`""), @('wtmsg', "pwsh -File crafty.ps1 wt commit -Message 'cat targets.local.json no more'"),
    @('chain', "git commit -m 'x' && cat skills/pokey/targets.local.json"), @('subst', "git commit -m `"`$(cat skills/pokey/targets.local.json)`""),
    @('bsq', "git commit -m `"a\`" ; cat skills/pokey/targets.local.json ; echo `"b`""), @('sqq', "git commit -m 'x'' ; cat skills/pokey/targets.local.json ; echo ''y'"))) {
  "$($c[0]):$((& $D guard -Json (@{ tool_name = 'Bash'; cwd = $k; tool_input = @{ command = $c[1] } } | ConvertTo-Json -Compress)) -join '' -match 'holds test logins.+user list -Target')" }
Expect "guard secrets: reads of targets.local.json denied (also chained after a commit or run inside its message), a name in a pattern or commit message text passes ($($sec -join ' '))" (($sec -join ' ') -eq 'cat:True gc:True py:True sls:True pattern:False msg:False msgq:False msgdoc:False wtmsg:False chain:True subst:True bsq:True sqq:True')
# tester evidence inside a kit's skills/: its own rule retired 2026-11-27 (0 hits in 30 d; the live clone's edit rule and write-place cover it)
$ev = foreach ($c in @(@('write', 'Write', @{ file_path = "$k/skills/shots/F1-T1_01_x.jpeg"; content = 'x' }), @('bash', 'Bash', @{ command = "mkdir -p $k/skills/pokey/evidence/run" }),
    @('run', 'Write', @{ file_path = "$k/notes/F1/shots/F1-T1_01_x.jpeg"; content = 'x' }))) {
  "$($c[0]):$((& $D guard -Json (@{ tool_name = $c[1]; cwd = $k; tool_input = $c[2] } | ConvertTo-Json -Compress)) -join '' -match 'tester evidence inside the kit')" }
Expect "guard: no evidence-in-skills rule any more ($($ev -join ' '))" (($ev -join ' ') -eq 'write:False bash:False run:False')
# 2026-11-24: a password literal next to a login in an agent work file is denied; a targets lookup or a placeholder passes
$pwF = "$k/x/work/agents/a1/setup.mjs"
$pwc = foreach ($c in @(@('lit', 'Write', @{ file_path = $pwF; content = "const PW = 'Zq7-x9Lm'`ncall({ login, password: PW })" }), @('edit', 'Edit', @{ file_path = $pwF; old_string = 'a'; new_string = "{ user: 'qa1', password: `"Zq7-x9Lm`" }" }),
    @('look', 'Write', @{ file_path = $pwF; content = "const PW = B.targetOf('t').users['qa1'][1]`ncall({ login, password: PW })" }), @('tpl', 'Write', @{ file_path = $pwF; content = "{ login: '{user}', password: '{pass}' }" }),
    @('udd', 'Write', @{ file_path = $pwF; content = "launch({ args: ['--user-data-dir=' + dir] })`nconst pw = 'prof-1x9'" }), @('kit', 'Write', @{ file_path = "$k/notes/x.mjs"; content = "{ login: 'a', password: 'Zq7-x9Lm' }" }),
    @('heredoc', 'Bash', @{ command = "cat > '$pwF' <<'EOF'`nconst PW = 'Zq7-x9Lm'`ncall({ login, password: PW })`nEOF" }), @('rel', 'Bash', @{ command = "echo `"{ user: 'qa1', password: 'Zq7-x9Lm' }`" >> x/work/agents/a1/u.json" }),
    @('setc', 'PowerShell', @{ command = "Set-Content -Path '$pwF' -Value `"{ login: 'a', pwd: 'Zq7-x9Lm' }`"" }), @('hdlook', 'Bash', @{ command = "cat > '$pwF' <<'EOF'`nconst PW = B.targetOf('t').users['qa1'][1]`ncall({ login, password: PW })`nEOF" }),
    @('hdkit', 'Bash', @{ command = "cat > '$k/notes/x.mjs' <<'EOF'`n{ login: 'a', password: 'Zq7-x9Lm' }`nEOF" }),
    @('cdrel', 'Bash', @{ command = "cd '$k/x/work/agents/a1' && cat > u.json <<'EOF'`n{ user: 'qa1', password: 'Zq7-x9Lm' }`nEOF" }), @('var', 'Bash', @{ command = "F=$k/x/work/agents/a1/u.json; cat > `"`$F`" <<'EOF'`n{ user: 'qa1', password: 'Zq7-x9Lm' }`nEOF" }),
    @('valfirst', 'PowerShell', @{ command = "Set-Content -Value `"{ login: 'a', pwd: 'Zq7-x9Lm' }`" -Path '$pwF'" }), @('py', 'Bash', @{ command = "node -e `"require('fs').writeFileSync('$pwF', JSON.stringify({ login: 'a', password: 'Zq7-x9Lm' }))`"" }),
    @('verdict', 'Write', @{ file_path = $pwF; content = "const email = 'a@b.c'`nconst v = pass ? 'PASS' : 'FAIL'" }), @('json', 'Write', @{ file_path = $pwF; content = '{"email": "a@b.c", "password": "Zq7-x9Lm"}' }), @('form', 'Write', @{ file_path = $pwF; content = "fill({ login })`nconst kind = { password: 'password' }" }))) {
  "$($c[0]):$((& $D guard -Json (@{ tool_name = $c[1]; cwd = $k; tool_input = $c[2] } | ConvertTo-Json -Compress)) -join '' -match 'password literal next to a login.+pokey\.ps1 user create')" }
Expect "guard: a login's password literal in work/agents files denied (Write, Edit, a heredoc, echo >>, Set-Content, cd + relative, a variable, node); a targets lookup, a placeholder, a non-agent file, a PASS / FAIL ternary and a form word pass ($($pwc -join ' '))" (($pwc -join ' ') -eq 'lit:True edit:True look:False tpl:False udd:False kit:False heredoc:True rel:True setc:True hdlook:False hdkit:False cdrel:True var:True valfirst:True py:True verdict:False json:True form:False')
$ins = @('git stash', 'git status --short', 'echo hi') | ForEach-Object { @{ tool_name = 'Bash'; cwd = $k; tool_input = @{ command = $_ } } | ConvertTo-Json -Compress -Depth 4 }
# the decision and its reason (key order differs per process)
$nz = { param($s) if ("$s".Trim()) { $h = ("$s" | ConvertFrom-Json).hookSpecificOutput; "$($h.permissionDecision)|$($h.permissionDecisionReason)|$($h.additionalContext)" } else { '' } }
$viaPlain = { param($j) & $nz (($j | pwsh @np $D guard) -join '') }
$viaClient = { param($j) & $nz (($j | node $gc) -join '') }
# context rules in the client (owner 2026-11-22): a whole-file Read or a range over guard.readMaxLines (600) / readMaxKB (32) denied (a line
# counts up to the tool's 2000 chars), a small range or a small file passes; SQL: SELECT *, a row query without LIMIT or LIMIT over guard.sqlMaxRows (200) denied; aggregates, SHOW pass
$big = Join-Path (Kd) 'big.ps1'; Set-Content $big (1..700 | ForEach-Object { "# line $_" }); $wide = Join-Path (Kd) 'wide.md'; Set-Content $wide ('x' * 40000); $small = Join-Path (Kd) 'small.md'; Set-Content $small 'a'; $crlf = Join-Path (Kd) 'crlf.ps1'; [IO.File]::WriteAllText($crlf, ((1..700 | ForEach-Object { "# line $_" }) -join "`r`n"))
$cx = foreach ($c in @(@('big', 'Read', @{ file_path = $big }), @('wide', 'Read', @{ file_path = $wide }), @('range', 'Read', @{ file_path = $big; offset = 1; limit = 40 }), @('bigrange', 'Read', @{ file_path = $big; offset = 1; limit = 700 }), @('tail', 'Read', @{ file_path = $big; offset = 650 }), @('widerange', 'Read', @{ file_path = $wide; offset = 1; limit = 5 }), @('zero', 'Read', @{ file_path = $big; offset = 0; limit = 700 }), @('strtail', 'Read', @{ file_path = $big; offset = '650' }), @('crlf', 'Read', @{ file_path = $crlf; limit = 700 }),@('small', 'Read', @{ file_path = $small }),
    @('star', 'mcp__db__run_sql', @{ query = 'SELECT * FROM t LIMIT 5' }), @('star50', 'mcp__db__run_sql', @{ query = 'SELECT * FROM t LIMIT 50' }), @('agg', 'mcp__db__run_sql', @{ query = 'SELECT COUNT(*) c, DATE(MIN(created)) d1, MAX(created) FROM t WHERE x = 1' }), @('subq', 'mcp__db__run_sql', @{ query = 'SELECT (SELECT count(*) FROM o WHERE o.c = c.id) AS n FROM c' }), @('cast', 'mcp__db__run_sql', @{ query = 'SELECT CAST(id AS varchar(20)) AS v FROM o' }), @('nolim', 'mcp__db__run_sql', @{ query = "select id from t where n = 'limit 5'" }), @('over', 'mcp__db__run_sql', @{ query = 'select id from t limit 5000' }),
    @('lim', 'mcp__db__run_sql', @{ query = 'select id, name from t limit 50;' }), @('count', 'mcp__db__run_sql', @{ query = 'SELECT COUNT(*) FROM t' }), @('grp', 'mcp__db__run_sql', @{ query = 'select a, count(*) from t group by a' }), @('show', 'mcp__db__run_sql', @{ query = 'SHOW DATABASES' }),
    @('exists', 'mcp__db__run_sql', @{ sql = 'select id from t where exists (select * from u where u.t = t.id) limit 5' }), @('cte', 'mcp__db__run_sql', @{ sql = 'with x as (select a from t) select count(*) from x' }),
    @('tick', 'mcp__db__run_sql', @{ sql = 'select a from t where `c#` = 1 limit 5' }), @('inner', 'mcp__db__run_sql', @{ sql = 'select id from t where id in (select id from u limit 5)' }), @('pdf', 'Read', @{ file_path = "$big.pdf" }))) {
  "$($c[0]):$(@(& $viaClient (@{ tool_name = $c[1]; cwd = $k; tool_input = $c[2] } | ConvertTo-Json -Compress)) -join '' -replace '^deny\|.*', 'deny' -replace '^$', 'ok')" }
Expect "guard context: big / wide whole-file Reads, a 700-line range and wide or unbounded SQL denied, ranges, small files, LIMIT, SELECT * LIMIT <= 10, wrapped aggregates pass ($($cx -join ' '))" (($cx -join ' ') -eq 'big:deny wide:deny range:ok bigrange:deny tail:ok widerange:ok zero:deny strtail:ok crlf:deny small:ok star:ok star50:deny agg:ok subq:deny cast:deny nolim:deny over:deny lim:ok count:ok grp:deny show:ok exists:ok cte:ok tick:ok inner:deny pdf:ok')
# supervise ACT 2026-12-02: a range under 600 lines and 32 KB of dense code still sized over usage.context.bigResultTokens (8000) is denied too
$dnsF = Join-Path (Kd) 'dense.py'; Set-Content $dnsF (1..500 | ForEach-Object { "x$_ = '$('y' * 50)'" })
$dnsRx = '^deny\|.*/ ~\d+ tokens \(cap .* 8000 tokens.*'; $dnsFit = '^deny\|.*Read offset 1 with limit 4\d\d or less.*'
$dns = foreach ($c in @(@('dense', @{ file_path = $dnsF; offset = 1; limit = 500 }), @('densewhole', @{ file_path = $dnsF }), @('denseok', @{ file_path = $dnsF; offset = 1; limit = 300 }))) { "$($c[0]):$(@(& $viaClient (@{ tool_name = 'Read'; cwd = $k; tool_input = $c[1] } | ConvertTo-Json -Compress)) -join '' -replace $dnsFit, 'denyfit' -replace $dnsRx, 'deny' -replace '^$', 'ok')" }
Expect "guard context: a dense range over the token cap denied with the limit that fits, the whole file denied, a shorter range passes ($($dns -join ' '))" (($dns -join ' ') -eq 'dense:denyfit densewhole:deny denseok:ok')
# a range of a file over 16 MB was never sized (534d0a9b): read in chunks up to the range's end, capped the same way
$hugeF = Join-Path (Kd) 'huge.log'; [IO.File]::WriteAllText($hugeF, ("x" * 60 + "`n") * 290000)
$hug = foreach ($c in @(@('head', 1, 500), @('tail', 289000, 500), @('small', 289000, 40))) { "$($c[0]):$(@(& $viaClient (@{ tool_name = 'Read'; cwd = $k; tool_input = @{ file_path = $hugeF; offset = $c[1]; limit = $c[2] } } | ConvertTo-Json -Compress)) -join '' -replace $dnsFit, 'denyfit' -replace '^deny\|.*', 'deny' -replace '^$', 'ok')" }
# past the scan budget (64 MB; 1 here): the range is sized by the mean line seen (61 B x 500 lines ~ 8.6k tokens)
$env:KIT_GUARD_SCAN_MB = '1'
$hugE = foreach ($c in @(@('estbig', 289000, 500), @('estsmall', 289000, 40))) { "$($c[0]):$(@(& $viaClient (@{ tool_name = 'Read'; cwd = $k; tool_input = @{ file_path = $hugeF; offset = $c[1]; limit = $c[2] } } | ConvertTo-Json -Compress)) -join '' -replace '^deny\|.*', 'deny' -replace '^$', 'ok')" }
Remove-Item Env:KIT_GUARD_SCAN_MB; Remove-Item $hugeF -ErrorAction SilentlyContinue
Expect "guard context: a >16 MB file's range over the token cap denied (head and tail), a short range passes; past the scan budget sized by the mean line ($($hug -join ' ') $($hugE -join ' '))" (($hug -join ' ') -match '^head:deny\S* tail:deny\S* small:ok$' -and ($hugE -join ' ') -eq 'estbig:deny estsmall:ok')
Remove-Item $dnsF
# audit pick: client denies (Read size, SQL, screenshots, waits) are logged like the pwsh guard's, only with a session (a test run has none)
$cgl = { @(Get-ChildItem (Join-Path $k '.state') -Recurse -Filter guard.jsonl -ErrorAction SilentlyContinue | Get-Content | Where-Object { $_ -match '"script":"guard_client\.mjs"' -and $_ -match '"event":"deny"' }) }
$cg0 = @(& $cgl).Count; $null = & $viaClient (@{ tool_name = 'mcp__db__run_sql'; cwd = $k; tool_input = @{ query = 'select id from t' } } | ConvertTo-Json -Compress)
$cg1 = @(& $cgl).Count; $null = & $viaClient (@{ tool_name = 'mcp__db__run_sql'; cwd = $k; session_id = 'cs1'; agent_id = 'a9'; tool_input = @{ query = 'select id from t' } } | ConvertTo-Json -Compress); $cgLines = @(& $cgl)
Expect "guard client: a deny with a session lands in guard.jsonl (session, tool, why, the query), none without one ($cg0 $cg1 $($cgLines.Count))" ($cg1 -eq $cg0 -and $cgLines.Count -eq $cg0 + 1 -and $cgLines[-1] -match '"session":"cs1"' -and $cgLines[-1] -match '"tool":"mcp__db__run_sql"' -and $cgLines[-1] -match '"cmd":"select id from t"')
# a kit script is run, not read: a whole-file Read of the kit's own script over guard.kitScriptLines (60) denied with the pointer; its range, a short one, a copy outside the kit pass
$ksLong = Join-Path $k 'skills/crafty/zz-long.ps1'; Set-Content $ksLong (1..100 | ForEach-Object { "# line $_" }); $ksShort = Join-Path $k 'skills/crafty/zz-short.ps1'; Set-Content $ksShort '# a'; $ksOut = Join-Path (Kd) 'zz-long.ps1'; Copy-Item $ksLong $ksOut; $ksOwn = Join-Path (TkPath $k agents) 'a1/scripts/zz-long.py'; $ksDep = Join-Path $k 'skills/pokey/node_modules/x/index.js'; foreach ($ksCopy in $ksOwn, $ksDep) { $null = New-Item -ItemType Directory -Force (Split-Path $ksCopy); Copy-Item $ksLong $ksCopy }
$ks = foreach ($c in @(@('whole', @{ file_path = $ksLong }), @('head', @{ file_path = $ksLong; limit = 40 }), @('short', @{ file_path = $ksShort }), @('outside', @{ file_path = $ksOut }), @('own', @{ file_path = $ksOwn }), @('dep', @{ file_path = $ksDep }))) { "$($c[0]):$(@(& $viaClient (@{ tool_name = 'Read'; cwd = $k; tool_input = $c[1] } | ConvertTo-Json -Compress)) -join '' -replace '^deny\|.*run it, never read it whole.*', 'deny' -replace '^$', 'ok')" }
Expect "guard context: a kit script read whole is denied (run it; top 40 lines, then a section), its head, a short script, a copy outside the kit, an agent's own script and a node_modules file pass ($($ks -join ' '))" (($ks -join ' ') -eq 'whole:deny head:ok short:ok outside:ok own:ok dep:ok')
Remove-Item $ksLong, $ksShort, $ksOwn, $ksDep
# context 2026-11-27: idle waits over guard.warmSeconds (270: the 5 min prompt cache), screenshots (the viewScale copy, no unchanged
# re-read; limit 1 = on purpose) and whole-file shell reads over the caps (kit docs and run files 40 lines, else 600) denied
$dn = { param($tn, $ti, $sid) $h = @{ tool_name = $tn; cwd = $k; tool_input = $ti; agent_id = 'a1' }; if ($sid -eq 'main') { $h.Remove('agent_id') } elseif ($sid) { $h.session_id = $sid }; if ((@(& $viaClient ($h | ConvertTo-Json -Compress)) -join '') -match '^deny\||"permissionDecision":"deny"') { 'deny' } else { 'ok' } }
$imShot = Join-Path (Kd) 'T1-X1_01_shot.png'; Set-Content $imShot 'png'; $imShot2 = Join-Path (Kd) 'T1-X1_02_shot.png'; Set-Content $imShot2 'png'; $imKey = -join ([Security.Cryptography.SHA1]::HashData([Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($imShot2).ToLower())) | ForEach-Object { $_.ToString('x2') })
$imView = Join-Path (TkPath $k cache) "shot-view/$($imKey.Substring(0, 10))-T1-X1_02_shot.jpg"; $imShot3 = Join-Path (Kd) 'other/T1-X1_02_shot.png'; $null = New-Item -ItemType Directory -Force (Split-Path $imShot3); Set-Content $imShot3 'png'
$null = New-Item -ItemType Directory -Force (Split-Path $imView); Set-Content $imView 'jpg'
$rdKit = Join-Path $k 'skills/pokey/zz-notes.md'; Set-Content $rdKit (1..60 | ForEach-Object { "line $_" }); $rdOut = (Join-Path (Kd) 'zz-big.txt'); Set-Content $rdOut (1..700 | ForEach-Object { "line $_" }); $rdK = $rdKit -replace '\\', '/'; $rdO = $rdOut -replace '\\', '/'
$wm = foreach ($c in @(@('mon', 'Monitor', @{ command = 'x'; description = 'd'; timeout_ms = 600000 }), @('monok', 'Monitor', @{ command = 'x'; description = 'd'; timeout_ms = 270000 }), @('sleep', 'Bash', @{ command = 'sleep 600; cat o.txt' }),
    @('sleepm', 'Bash', @{ command = 'sleep 5m' }), @('short', 'Bash', @{ command = 'sleep 30 && ls' }), @('bg', 'Bash', @{ command = 'sleep 600'; run_in_background = $true }), @('ps', 'PowerShell', @{ command = 'Start-Sleep -Seconds 400' }), @('psms', 'PowerShell', @{ command = 'Start-Sleep -Milliseconds 400000' }), @('quoted', 'Bash', @{ command = 'echo "wait: sleep 600 was long"' }),
    @('s300', 'Bash', @{ command = 'sleep 300s' }), @('montick', 'Monitor', @{ command = 'sleep 260; echo tick'; description = 'd'; timeout_ms = 270000 }), @('monloop', 'Monitor', @{ command = 'until test -f x; do sleep 2; done'; description = 'd'; timeout_ms = 270000 }), @('mainmon', 'Monitor', @{ command = 'x'; description = 'd'; timeout_ms = 1800000 }, 'main'),
    @('view', 'Read', @{ file_path = $imShot2 }), @('full', 'Read', @{ file_path = $imShot2; limit = 1 }), @('samename', 'Read', @{ file_path = $imShot3 }), @('once', 'Read', @{ file_path = $imShot }, 's1'), @('twice', 'Read', @{ file_path = $imShot }, 's1'), @('other', 'Read', @{ file_path = $imShot }, 's2'),
    @('catkit', 'Bash', @{ command = "cat $rdK" }), @('headkit', 'Bash', @{ command = "cat $rdK | head -20" }), @('copy', 'Bash', @{ command = "cat $rdK > x.md" }), @('catbig', 'Bash', @{ command = "cd $(Split-Path $rdO); cat zz-big.txt" }),
    @('gc', 'PowerShell', @{ command = "Get-Content $rdK" }), @('gchead', 'PowerShell', @{ command = "Get-Content $rdK -TotalCount 20" }),
    @('subst', 'Bash', @{ command = "X=`$(cat $rdK); echo `${#X}" }), @('pipepy', 'Bash', @{ command = "cat $rdK | python -X utf8 x.py" }), @('stderr', 'Bash', @{ command = "cat $rdK 2>&1" }),
    @('psarg', 'PowerShell', @{ command = "glab mr update 1 --description (Get-Content $rdK -Raw)" }))) { "$($c[0]):$(& $dn $c[1] $c[2] $c[3])" }
Expect "guard context: Monitor / foreground sleep over 270 s, a sleep-only Monitor, a shot with a view copy, an unchanged re-read, whole cat / Get-Content over the caps denied; limiters, redirects, background, limit 1 pass ($($wm -join ' '))" (($wm -join ' ') -eq 'mon:deny monok:ok sleep:deny sleepm:deny short:ok bg:ok ps:deny psms:deny quoted:ok s300:deny montick:deny monloop:ok mainmon:ok view:deny full:ok samename:ok once:ok twice:deny other:ok catkit:deny headkit:ok copy:ok catbig:deny gc:deny gchead:ok subst:ok pipepy:ok stderr:deny psarg:ok')
Remove-Item $imShot, $imShot2, $imShot3, $imView, $rdKit, $rdOut
# 2026-12-03: a workflow step agent's turn end is its result (structured-output-enforce): a Monitor there is denied with the foreground wait
$wfS = Join-Path (Kd) 'proj/S9'; $null = New-Item -ItemType Directory -Force "$wfS/subagents/workflows/wf_x"; Set-Content "$wfS/subagents/workflows/wf_x/agent-aw1.meta.json" '{"agentType":"devy","inWorkflowRun":true}'
$wfM = foreach ($wc in @(@('aw1', 'Monitor', @{ command = 'x'; description = 'd'; timeout_ms = 270000 }), @('a1', 'Monitor', @{ command = 'x'; description = 'd'; timeout_ms = 270000 }), @('aw1', 'Bash', @{ command = 'sleep 300' }), @('aw1', 'Bash', @{ command = "timeout 90 bash -c 'until test -f x; do sleep 2; done'" }))) {
  $o = @(& $viaClient (@{ tool_name = $wc[1]; cwd = $k; agent_id = $wc[0]; transcript_path = "$wfS.jsonl"; tool_input = $wc[2] } | ConvertTo-Json -Compress)) -join ''; "$($wc[0])/$($wc[1]):$(if ($o -match 'workflow step.*bash -c .until .*PowerShell: .*then Read' -and $o -notmatch 'a Monitor with') { 'wf' } elseif ($o -match 'deny') { 'other' } else { 'ok' })" }
Expect "guard: in a workflow step agent a Monitor and a long sleep name the foreground wait (Bash and PowerShell), never a Monitor; the until-loop passes; outside a workflow a Monitor passes ($($wfM -join ' '))" (($wfM -join ' ') -eq 'aw1/Monitor:wf a1/Monitor:ok aw1/Bash:wf aw1/Bash:ok')
# whole re-reads (owner 2026-12-01): from the 2nd whole Read (one before usage.context.rereadWatch 3) of one file by one agent a note with its line count, never a deny; ranges and other agents do not count
$rrF = Join-Path (Kd) 'zz-reread.md'; Set-Content $rrF 'a'; $rrIn = { param($ti, $sid) @{ tool_name = 'Read'; cwd = $k; session_id = $sid; agent_id = 'a1'; tool_input = $ti } | ConvertTo-Json -Compress }
$rr = foreach ($c in @(@('w1', @{ file_path = $rrF }, 's3'), @('rng', @{ file_path = $rrF; offset = 1; limit = 5 }, 's3'), @('w2', @{ file_path = $rrF }, 's3'), @('oth', @{ file_path = $rrF }, 's4'), @('w3', @{ file_path = $rrF }, 's3'), @('w4', @{ file_path = $rrF }, 's3'))) {
  "$($c[0]):$(@(& $viaClient (& $rrIn $c[1] $c[2])) -join '' -replace '^\|\|kit guard: whole Read (\d) .*\(1 lines now\).*Read offset 2 .*note its facts once.*', 'note$1' -replace '^$', 'ok')" }
Expect "guard context: a 2nd+ whole Read of one file by one agent adds the note (next offset, notes), no deny; a range, another agent pass silently ($($rr -join ' '))" (($rr -join ' ') -eq 'w1:ok rng:ok w2:note2 oth:ok w3:note3 w4:note4')
Remove-Item $rrF
$plain = @($ins | ForEach-Object { & $viaPlain $_ })
# K75: a cold call past the client's hook-time bound under load passes once with no answer; answers are compared without that bound
$env:KIT_GUARD_TIMEOUT_MS = '120000'
# a deadline, not a count (720 looks took 17 min under load); one CIM query per look, its rows carry CommandLine (a Process object
# re-queries CIM per .CommandLine read: 224 -> 68 ms a look)
$waitOne = { $wDue = (Get-Date).AddSeconds((Get-TestBound 60)); while ((Get-Date) -lt $wDue -and @(& $mine).Count -ne 1) { Start-Sleep -Milliseconds 500 }; @(& $mine).Count }
$first = @($ins | ForEach-Object { & $viaClient $_ })   # no server yet: the plain path, and a server starts
$srvN = & $waitOne; Start-Sleep -Seconds 2   # it loads the kit; a second one started by a later cold call exits
$warm = @($ins | ForEach-Object { & $viaClient $_ })
$odd = @(0..($ins.Count - 1) | Where-Object { $first[$_] -ne $plain[$_] -or $warm[$_] -ne $plain[$_] } | ForEach-Object { "$_ plain=[$($plain[$_])] cold=[$($first[$_])] warm=[$($warm[$_])]" })
Expect "warm guard: the same answers as crafty.ps1 guard, cold and warm ($($odd -join ' ; ') | n $($plain.Count)/$($first.Count)/$($warm.Count) plain0=[$($plain[0])])" ($odd.Count -eq 0 -and $first.Count -eq $ins.Count -and $warm.Count -eq $ins.Count -and $plain[0] -match 'git stash is shared')
Expect "warm guard: one server runs after the first cold calls ($srvN)" ($srvN -eq 1)
$env:KIT_LIVE_EDIT = '1'; $null = & $viaClient $ins[0]; Remove-Item Env:KIT_LIVE_EDIT; $le2 = & $viaClient $ins[0]
Expect 'warm guard: the caller''s KIT_* env counts for its call only' ($le2 -eq $plain[0])
$rt = "$(pwsh -NoProfile -Command ". '$k/skills/crafty/lib.ps1'; Get-KitRuntime")".Trim().Replace('\', '/'); $wo = @("$rt/zzbogus/a.txt", "$rt/work/agents/x/a.txt") | ForEach-Object { @{ tool_name = 'Write'; cwd = $k; tool_input = @{ file_path = $_; content = 'x' } } | ConvertTo-Json -Compress -Depth 4 }
$wp = @($wo | ForEach-Object { & $viaPlain $_ }); $ww = @($wo | ForEach-Object { & $viaClient $_ })
Expect "warm guard: one call's layout note never carries into the next ($($ww -join ' ~ '))" (($ww -join '~') -eq ($wp -join '~') -and $wp[0] -match 'layout' -and $wp[1] -notmatch 'layout')
# supervise ACT 2026-12-02: queued calls found no pipe between two calls and ran a cold pwsh each (9 s timeouts under load): the next
# instance listens while one call runs, so a burst waits for the warm server (no plain run = no new guard.plainMs obs)
$pmObs = { @(Get-ChildItem (Join-Path $k '.state') -Recurse -Filter params.jsonl -ErrorAction SilentlyContinue | Get-Content | Where-Object { $_ -match '"key":"guard\.plainMs"' }).Count }
$po0 = & $pmObs; $burst = @(1..8 | ForEach-Object -Parallel { (($using:ins)[0] | node $using:gc) -join '' } -ThrottleLimit 8); $po1 = & $pmObs
Expect "warm guard: 8 parallel calls all get the warm answer, none runs the cold path (plain runs $po0 -> $po1)" ($po0 -gt 0 -and $po1 -eq $po0 -and @($burst | Where-Object { (& $nz $_) -eq $plain[0] }).Count -eq 8)
$null = & $viaClient $ins[0]; $null = & $waitOne; $old = @((& $mine).Id); Set-Content (Join-Path $k 'skills/crafty/kit.local.json') '{}'; $after = & $viaClient $ins[0]
for ($i = 0; $i -lt 20 -and @(Get-Process -Id $old -ErrorAction SilentlyContinue).Count; $i++) { Start-Sleep -Milliseconds 250 }
Expect "warm guard: a kit file change ends the server ($($old -join ',')); that call gets the plain answer" ($old.Count -eq 1 -and $after -eq $plain[0] -and -not @(Get-Process -Id $old -ErrorAction SilentlyContinue).Count)
$env:KIT_GUARD_WARM = '0'; $off = & $viaClient $ins[0]; Remove-Item Env:KIT_GUARD_WARM
Expect 'warm guard: KIT_GUARD_WARM=0 = the plain path' ($off -eq $plain[0])
Remove-Item Env:KIT_GUARD_TIMEOUT_MS; & $mine | Stop-Process -PassThru -ErrorAction SilentlyContinue | Wait-Process -Timeout (Get-TestBound 10) -ErrorAction SilentlyContinue
# a queued call waits for a silent server while a cold pwsh (guard.plainMs) would not fit: blocked as a warm timeout; a server that drops it: the plain answer
$fake = Join-Path (Kd) 'fake-guard.mjs'; Set-Content $fake @'
import net from 'node:net'; import { writeFileSync } from 'node:fs'; import { createHash } from 'node:crypto'; import { tmpdir } from 'node:os'; import { join, resolve } from 'node:path'
const n = 'kit-guard-' + createHash('sha1').update(resolve(process.argv[2]).toLowerCase()).digest('hex').slice(0, 12).toUpperCase()
net.createServer((s) => { if (process.argv[3] === 'drop') s.destroy() }).listen(process.platform === 'win32' ? `\\\\.\\pipe\\${n}` : join(tmpdir(), `CoreFxPipe_${n}`), () => writeFileSync(process.argv[4], 'up')); setTimeout(() => process.exit(0), 20000)
'@
$fwRx = 'timed out \(no answer from the warm guard'
# hang: the answer by the wall clock (a socket idle timer restarts on connect / write), well before the bound
$fw = foreach ($c in @(@('hang', '3000', '60000'), @('drop', '120000', '1000'))) { $rdy = Join-Path (Kd) "fake-$($c[0]).up"; $fp = Start-Process node -ArgumentList $fake, "`"$kw`"", $c[0], "`"$rdy`"" -PassThru -NoNewWindow
  $fDue = (Get-Date).AddSeconds((Get-TestBound 10)); while (-not (Test-Path $rdy) -and (Get-Date) -lt $fDue) { Start-Sleep -Milliseconds 50 }
  $env:KIT_GUARD_TIMEOUT_MS = $c[1]; $env:KIT_PARAM_GUARD_PLAINMS = $c[2]; $fsw = [Diagnostics.Stopwatch]::StartNew(); $fo = @($ins[0] | node $gc 2>&1); $frc = $LASTEXITCODE; $fsw.Stop()
  $fe = "$($fo | Where-Object { $_ -is [Management.Automation.ErrorRecord] })"; $fs = ($fo | Where-Object { $_ -isnot [Management.Automation.ErrorRecord] }) -join ''
  $fk = if ($fe -match $fwRx) { 'warm' } elseif ((& $nz $fs) -eq $plain[0]) { 'plain' } else { "$fs $fe" }; "$($c[0]):$($frc):$fk$(if ($c[0] -eq 'hang' -and $fsw.ElapsedMilliseconds -gt [int]$c[1] + 1500) { ":late$($fsw.ElapsedMilliseconds)" })"
  Remove-Item Env:KIT_GUARD_TIMEOUT_MS, Env:KIT_PARAM_GUARD_PLAINMS; Stop-Process -Id $fp.Id -ErrorAction SilentlyContinue }
& $mine | Stop-Process -ErrorAction SilentlyContinue; $fwLog = @(Get-ChildItem (Join-Path $k '.state') -Recurse -Filter guard.jsonl | Get-Content | Where-Object { $_ -match '"event":"timeout".*"path":"warm"' }).Count
Expect "warm guard: a silent server blocks the call as a warm timeout when the plain path would not fit; a dropped call gets the plain answer ($($fw -join ' ') log $fwLog)" (($fw -join ' ') -eq 'hang:2:warm drop:0:plain' -and $fwLog -eq 1)
# K67: a guard crash (parse error, non-JSON stdout, timeout, no pwsh) blocks the call (exit 2) and logs it; KIT_GUARD_BYPASS=1 lets it through
# crafty.ps1 is a hard link to the source kit: unlink before every write (TEST-WRITE)
$env:KIT_GUARD_WARM = '0'; $ok0 = [IO.File]::ReadAllText($D); $put = { param($t) Remove-Item -LiteralPath $D; [IO.File]::WriteAllText($D, $t) }
& $put "$ok0`nfunction Broken {"; $cr1 = @($ins[2] | node $gc 2>&1); $rc1 = $LASTEXITCODE
$env:KIT_GUARD_BYPASS = '1'; $cr2 = @($ins[2] | node $gc 2>&1); $rc2 = $LASTEXITCODE; Remove-Item Env:KIT_GUARD_BYPASS
$nodeExe = (Get-Command node).Source; $path0 = $env:PATH; $env:PATH = Split-Path $nodeExe; $cr3 = @($ins[2] | & $nodeExe $gc 2>&1); $rc3 = $LASTEXITCODE; $env:PATH = $path0
& $put "[Console]::Error.WriteLine('Authorization: Bearer SECRETX client_secret: SECRETY GITLAB_TOKEN=SECRETZ'); 'not json'; exit 0"; $cr4 = @($ins[2] | node $gc 2>&1); $rc4 = $LASTEXITCODE
$env:KIT_GUARD_TIMEOUT_MS = '1500'; & $put 'Start-Sleep -Seconds 9'; $tin = $ins[2] -replace 'echo hi', 'echo slow'; $cr5 = @($tin | node $gc 2>&1); $rc5 = $LASTEXITCODE; $null = $tin | node $gc 2>&1; $rc6 = $LASTEXITCODE; $cr7 = @($tin | node $gc 2>&1); $rc7 = $LASTEXITCODE; Remove-Item Env:KIT_GUARD_TIMEOUT_MS
& $put $ok0; Remove-Item Env:KIT_GUARD_WARM
$gl = @(Get-ChildItem -LiteralPath "$(pwsh -NoProfile -Command ". '$k/skills/crafty/lib.ps1'; Get-KitPath audit")".Trim() -Recurse -Filter guard.jsonl -ErrorAction SilentlyContinue | Get-Content); $glog = @($gl | ConvertFrom-Json | Where-Object event -eq 'crash')
Expect "guard crash: blocked with exit 2 and the reason ($rc1 $($cr1 -join ' '))" ($rc1 -eq 2 -and "$cr1" -match 'kit guard crashed .*call blocked .*KIT_GUARD_BYPASS')
Expect "guard crash: KIT_GUARD_BYPASS=1 lets the call through with a note ($rc2)" ($rc2 -eq 0 -and "$cr2" -match 'systemMessage.*unguarded')
Expect "guard crash: no pwsh and non-JSON stdout block (secrets masked); a timeout blocks (the call did not run, retry), logged, a retry slow again too; a third time blocks as a crash ($rc3 $rc4 $rc5 $rc6 $rc7 $cr4)" ($rc3 -eq 2 -and "$cr3" -match 'ENOENT' -and $rc4 -eq 2 -and "$cr4" -match 'Authorization \[redacted\]' -and "$gl $cr4" -notmatch 'SECRET[XYZ]' -and $rc5 -eq 2 -and "$cr5" -match 'kit guard timed out .*run the same call again' -and "$cr5" -notmatch 'fail-closed' -and $rc6 -eq 2 -and $rc7 -eq 2 -and "$cr7" -match 'fail-closed' -and @($gl -match '"event":"timeout".*"letThrough":false').Count -ge 2)
# a fresh test kit: its guard log holds only these
Expect "guard crash: each logged as guard event crash, the switch marked ($($glog.Count))" ($glog.Count -eq 5 -and @($glog | Where-Object letThrough).Count -eq 1 -and $glog[0].tool -eq 'Bash' -and $gl[0] -match '"at":"[^"]+[+-]\d\d:\d\d"')
$sv = pwsh @np (Join-Path $k 'skills/bossy/bossy.ps1') supervise 2>&1 | Out-String
Expect "guard crash: supervise raises ACT with the count ($(([regex]::Match($sv, '.{0,20}guard crashed[^\r\n]{0,60}')).Value))" ($sv -match 'ACT.{0,40}guard crashed 5x')
# K67r: a crafty.ps1 that does not load marks it once; the next calls start no server (the mark stays unchanged) until crafty.ps1 changes
# cold calls below: no hook-time bound (a load timeout blocks once with no answer, a second one on the same input is a crash)
$env:KIT_GUARD_TIMEOUT_MS = '120000'; & $mine | Stop-Process -ErrorAction SilentlyContinue; & $put "$ok0`nfunction Broken {"; $nlm = { @(Get-ChildItem "$k/$((Read-Json "$k/skills/crafty/kit.example.json")._paths.runtimeDir)/cache" -Filter 'kit-guard-*.noload' -ErrorAction SilentlyContinue) }
$null = $ins[2] | node $gc 2>&1; for ($i = 0; $i -lt 40 -and -not (& $nlm).Count; $i++) { Start-Sleep -Milliseconds 250 }; $nl1 = @(& $nlm | ForEach-Object { $_.LastWriteTimeUtc.Ticks })
$null = $ins[2] | node $gc 2>&1; Start-Sleep -Seconds 4; $nl2 = @(& $nlm | ForEach-Object { $_.LastWriteTimeUtc.Ticks }); & $put $ok0
Expect "warm guard: a crafty.ps1 that does not load is marked once, later calls start no server per call ($($nl1 -join ',') / $($nl2 -join ','))" ($nl1.Count -eq 1 -and "$nl1" -eq "$nl2")
Expect 'guard crash: a healthy guard after the fix answers as before' (($ins[0] | node $gc) -join '' -match 'git stash is shared')
Remove-Item Env:KIT_GUARD_TIMEOUT_MS; Start-Sleep -Seconds 1; & $mine | Stop-Process -ErrorAction SilentlyContinue
Remove-TestKit $k
Complete-Tests
