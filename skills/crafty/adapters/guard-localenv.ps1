#Requires -Version 7
# Usage: dot-sourced by lib.ps1 from adapters/. Exit codes: none here (its verbs exit through lib.ps1).
# guard rules (crafty.ps1 guard): deployed-env (K56): no hand change of a deployed env's config or runtime without an owner's decision;
# large-writes: no synthetic bulk data into a DB, scratch schema on a shared DB, big import, full dump or copied dependency / data tree;
# secrets: no command reads the secret store (targets.local.json); full-tests: no wide kit-tests run or whole product suite by an agent.
# Retired 2026-11-27 (0 hits in 30 d): lane branch pushes, hand-started dev servers.
# Sections: L8 deployed-env · L25 large-writes · L56 secrets · L82 full-tests
# ---- deployed-env: hand changes of a deployed env (K56)
Register-KitAdapter 'guard' 'deployed-env' @{ check = { param($a)
  # a deployed env's config or runtime changed by hand restarts it under everyone (K56, 2026-11-17: a tester's env-option toggle restarted a
  # test env twice, 502s for other runs): only with an owner's deploy decision on the line (KIT_DECISION=<id>); kit deploy verbs run inside scripts
  # quoted text is data (a commit message), a quoted exe path counts as its name, a shell's -c / -Command payload is a command too
  $envChg = Get-KitEnvChangeRx
  if ($envChg) {
    $envDoc = [regex]::Replace((StripDocs $a.raw), '["''][^"''\r\n]*[\\/]([\w.-]+)["'']', ' $1')
    $envTxt = @(StripData $envDoc) + @([regex]::Matches($envDoc, '(?:^|\s)(?:-c|-Command|/c)\s+(?:"((?:[^"\\]|\\.)*)"|''([^'']*)'')') | ForEach-Object { $_.Groups[1].Value + $_.Groups[2].Value })
    $envHit = @(foreach ($et in $envTxt) { $em = [regex]::Match($et, $envChg); if ($em.Success) { $em.Groups['verb'].Value; break } })
    if ($envHit.Count) {
      # the owner's word for this target (the env / cluster / function / namespace on the line), used once
      $tgt = if ($a.raw -match '--(?:environment-name|cluster|function-name|service|name|namespace|app)[ =](?<t>[^\s;&|"'']+)|\s-n\s+(?<t>[^\s;&|"'']+)') { $Matches.t } else { '' }
      $dId = if ($a.raw -match '\bKIT_DECISION\s*=\s*[''"]?(?<d>dec(?:-[a-z0-9]+)*|d-\d{8,}-[\w-]+)\b') { $Matches.d }
      if (-not ($dId -and $tgt -and "$(pwsh -NoProfile -File $KitCmd.orch decide check -Id $dId -Gate deploy -Item $tgt -MaxHours 12 -Use -Agent guard)" -match '^WORD ')) {
        return "kit guard: that changes a deployed env's config or restarts it ($("$($envHit[0])" -replace '\s+', ' ')), which restarts it for every run and tester on it. A feature behind an env switch that is off there is NOT_TESTED (tool-down) plus bossy.ps1 decide ask; never toggle it. With the owner's yes for this one change: bossy.ps1 decide record -Gate deploy -Item <the env / cluster / function name on the line> ..., then KIT_DECISION=<decision id> <command> (one use)" } } }
  } }
# ---- large-writes: bulk data, scratch schemas, big imports, dumps, copied trees
# large writes (owner, 2026-11-18: a benchmark's 2.1M-row scratch schema on the shared DB wrote ~4 GB to C:): a row generator past
# data.maxRows, a scratch schema on a shared DB server, a load / import file past data.maxMB, a full dump, a recursive copy of a
# dependency or data tree; kit scripts (envy, tests) run their own SQL and are not agent commands
Register-KitAdapter 'guard' 'large-writes' @{ check = { param($a)
  $lw = "$($a.raw)"
  # cheap first: no trigger word, no rule; a lone envy.ps1 call (its own SQL) passes, an envy call chained with more does not
  if (-not $lw -or $lw -notmatch '(?i)create|generate_series|range|\bseq\b|executemany|recursive|infile|dump|\bcp\b|copy|robocopy|xcopy|archive|<|\.\.\d' -or
    ($lw -match '^\s*(&\s*)?(pwsh\s+(-\S+\s+)*)?["'']?[^\s"'']*envy\.ps1' -and $lw -notmatch '[;&|]')) { return }
  $lwRows = [long](Get-KitParam 'data.maxRows'); $lwMB = [double](Get-KitParam 'data.maxMB')
  $lwBig = { param($f) $lwF = $f.Trim('"', "'"); (Test-Path -LiteralPath $lwF -PathType Leaf) -and (Get-Item -LiteralPath $lwF).Length -gt $lwMB * 1MB }
  # a client at a command position (not a word in rg / git / gh text): a quoted Windows path, an env prefix, after ; & | or a new line
  $lwBare = [regex]::Replace($lw, '"[^"]*"|''[^'']*''', { param($q) if ($q.Value -match '[\\/](mysql|mariadb|psql|sqlcmd|mysqladmin)(\.exe)?["'']$') { $Matches[1] } else { '""' } })   # quoted text is data, a quoted exe path its name
  $lwClient = '(?im)(?:^|[;&|(]\s*|\n\s*)(?:&\s*)?(?:\w+=\S*\s+)*(mysql|mariadb|psql|sqlcmd|mysqladmin)(\.exe)?(\s|$)'
  $lwPort = if ($lw -match '(?:\s-P\s*|--port[= ]|\bpsql\b[^|;&]*\s-p\s*|\bMYSQL_TCP_PORT=)(\d+)') { [int]$Matches[1] } else { 0 }
  $lwShared = @(3306, 5432, 1433) + @(foreach ($lwE in @(Get-KitProps $a.config.localEnv.envs)) { @($lwE.Value.services | Where-Object { $_.external -and $_.port } | ForEach-Object { [int]$_.port }) })
  # the count bound to its generator: range(N) / range(a, N), generate_series(a, N), seq [a] N, n < N in a recursive CTE, a..N, 10**k,
  # 1ek (alone, at most 4 digits before e: a uuid / hex group such as 4eeb-93e6-cf44 or a commit sha 031832e5 is an id, not a count)
  $lwGen = '(?i)\brange\s*\(\s*(?:\d[\d_]*\s*,\s*)?(\d[\d_]*)\s*[,)]|\bgenerate_series\s*\(\s*\d+\s*,\s*(\d+)|\bseq\s+(?:\d+\s+)*(\d+)\b|\bRECURSIVE\b[\s\S]*?\b\w+\s*<=?\s*(\d+)\b|\b\d+\.\.(\d[\d_]*)\b|\b10\s*\*\*\s*(\d)\b|(?<![\w.:/-])\d{1,4}e(\d)(?![\w.:/-])'
  $lwGenHit = @([regex]::Matches($lw, $lwGen) | Where-Object { $m = $_; @(1..7 | Where-Object { $m.Groups[$_].Success } | ForEach-Object {
      $v = [long]($m.Groups[$_].Value -replace '_'); if ($_ -ge 6) { [Math]::Pow(10, $v) } else { $v } } | Where-Object { $_ -gt $lwRows }).Count }).Count
  # a generator counts only next to a DB or file write (audit 2026-11-27: a sha, a decision-id range and range/1e6 in a patch were no data)
  $lwSink = '(?i)\binsert\b|executemany|(?<![\d&>-])>{1,2}(?!&)\s*[^\s&|]|\b(tee|Out-File|Set-Content|Add-Content)\b|\.write\(|writelines|to_csv|open\([^)]*[''"][wa]|\bcopy\s+\w+\s+from\b|to_sql|bulk_?(insert|create|write)|\bload\s+data\b|\b(mysql|psql|sqlcmd|mariadb|sqlite3)\b|\.execute\('
  $lwWhy = if ($lwGenHit -and $lw -match $lwSink) { "a row generator past data.maxRows ($lwRows) into a DB or file" }
    elseif ((($lw -match '(?i)\bCREATE\s+(DATABASE|SCHEMA)\b' -and $lwBare -match $lwClient) -or $lw -match '\bmysqladmin\b[^|;&\r\n]*\bcreate\b') -and (-not $lwPort -or $lwPort -in $lwShared)) { "a scratch schema on a shared DB server (port $(if ($lwPort) { $lwPort } else { 'default' }))" }
    elseif (($lw -match '(?i)\bLOAD\s+DATA\s+(?:LOCAL\s+)?INFILE\s+(\S+)' -or $lw -match '\b(?:mysql|psql)\b[^|;&<\r\n]*<\s*(\S+)') -and (& $lwBig $Matches[1])) { "a load or import of a file past data.maxMB ($lwMB MB)" }
    elseif ($lw -match '\bmysqldump\b[^|;&\r\n]*(--all-databases|\s-A\b)|\bpg_dumpall\b') { 'a full dump' }
    elseif ($lw -match '(?i)(\bcp\s+-\w*[rR]|\bCopy-Item\b(?=[^|;&\r\n]*\s-Recurse\b)|\brobocopy\b|\bxcopy\b)[^|;&\r\n]*(node_modules|(?<![\w-])\.m2\b|(?<![\w-])\.gradle\b|\.worktrees|(?<![\w-])\.venv\b|datadir|[\\/]mysql[\\/]data\b|[\\/]mysql-\d[\w.-]*[\\/](data|var)\b)') { 'a recursive copy of a dependency, worktree or data tree (link or move it)' }
    elseif ($lw -match '(?i)\bgit\b(?:\s+(?:-[Cc]\s+\S+|--[\w-]+(?:=\S+)?))*\s+archive\b([^|;&<>\r\n]*)' -and @(($Matches[1] -replace '(?i)\s(-o|--output|--prefix|--remote|--format)(\s+|=)\S+', ' ' -split '\s+') | Where-Object { $_ -and $_ -notlike '-*' }).Count -eq 1) { 'a whole-repo export (git archive without a path: a review export wrote 323 MB; read the ref with git show <ref>:<path> / git diff, or a crafty.ps1 wt worktree)' }
  if ($lwWhy) { "kit guard: that writes large data ($lwWhy). No large writes (AGENTS.md): performance questions -> EXPLAIN / query plans, index checks, the fixtures, the read-only replica; data you add stays under data.maxRows / data.maxMB, on the kit-test or a leased lane DB, dropped at the run's end. A needed exception: bossy.ps1 decide ask (the owner runs it)." }
} }
# ---- secrets: test logins (owner 2026-11-19: QA agents printed passwords): no command reads targets.local.json; a grep of the bare name is a pattern
# crafty.ps1 guard on a file write: an agent work file with a password literal next to a login (2026-11-24: a setup.mjs held QA users' password)
function Test-KitLoginLiteral([string]$Path, [string]$Text) {
  # a browser's --user-data-dir is no login (retro tidy-6: a puppeteer launch was denied)
  if ("$Path" -notmatch '[\\/]work[\\/]agents[\\/]' -or ($Text -replace '(?i)\buser-data-dir\b', '') -notmatch '(?i)\b(login|user(name)?|email)\b' -or
    # a key, not a quoted value (a PASS / FAIL ternary); a value that is a form word or verdict, not a secret (audit 2026-11-27)
    $Text -notmatch '(?i)(?:(?<=[{,]\s*["''])|(?<!["''\w]))(pass(word)?|passwd|pwd|pw)\b["'']?\s*[:=]\s*["''](?![{<$])(?!(pass(word)?|passwd|pwd|fail(ed)?|ok|skip(ped)?|text|hidden|string|secret|true|false|null)["''])[^"''\s]{4,}["'']') { return '' }
  "kit guard: $Path holds a password literal next to a login; test logins live only in the secret store ($(@(Get-KitSecretPaths) -join ', ')). New login: pokey.ps1 user create -Target <t> -Name <login> -Role <role>; use it: session({ target, as }) / pokey.ps1 api -As <login>; a script: targetOf('<t>').users['<login>'][1]"
}
Register-KitAdapter 'guard' 'secrets' @{ check = { param($a)
  $secRead = '(?i)(^|[\s;|&(`])(cat|type|more|less|head|tail|sed|awk|jq|bat|strings|xxd|od|base64|cp|copy|Copy-Item|cpi|Get-Content|gc|Import-Csv|scp|curl)(\.exe)?\s|open\(|readFile|ReadAll(Text|Lines|Bytes)|json\.load'
  # a commit message is text, not a read (2026-11-21: a message quoting the file name was denied); $( ) or ` in it still runs
  $secCmd = "$($a.raw)"
  if ($secCmd -match '(?i)\bcommit\b') {
    $secCmd = $secCmd -replace '(?i)(-m|--message|-Message)(=|\s*)"\$\(cat\s+<<-?\s*''(\w+)''\r?\n[\s\S]*?\r?\n\s*\3\s*\r?\n?\s*\)"', '$1 MSG' `
      -replace '(?i)(-F|--file)(=|\s+)-\s+<<-?\s*''(\w+)''\r?\n[\s\S]*?\r?\n\s*\3(?=\s*(\r?\n|$))', '$1 - MSG' `
      -replace '(?i)(-m|--message|-Message)\s+@''\r?\n[\s\S]*?\r?\n''@', '$1 MSG' `
      -replace '(?i)(-m|--message|-Message)(=|\s+)''[^'']*''', '$1 MSG' `
      -replace '(?i)(-m|--message|-Message)(=|\s+)"[^"$`\\]*"', '$1 MSG'
    # no escapes inside: '' (pwsh) or \" (bash) means another quote in the other shell; unstripped text is checked (a safe deny)
  }
  # the secret store's backing files (secrets.<store>.paths; file store: targets.local.json)
  $secLeaf = '(?i)(' + ((@(Get-KitSecretPaths) | ForEach-Object { [regex]::Escape((Split-Path $_ -Leaf)) }) -join '|') + ')'
  $secHit = @($secCmd -split '[;&|\r\n]+' | Where-Object { $secLeaf -ne '(?i)()' -and $_ -match $secLeaf -and ($_ -match $secRead -or ($_ -match '(?i)\b(grep|egrep|rg|findstr|Select-String|sls)\b' -and $_ -match ('(?i)[\/]' + $secLeaf.Substring(4)))) })
  if ($secHit.Count) {
    "kit guard: $(@(Get-KitSecretPaths) -join ', ') holds test logins and secrets (secrets.store): never read or print it." + ' Instead: names + tenants: pokey.ps1 user list -Target <t> · a call: pokey.ps1 api -Target <t> -As <login> -Method GET -Path ''/...'' · a browser: session({ target, as }) · an app: pokey.ps1 ui login -Target <t> -As <login> · none fits: pokey.ps1 user create -Target <t> -Name <login> -Role <role> · keys: kitbag.py audit config' } } }
# ---- full-tests: rule-full-near (owner 2026-12-01 "dont allow full test run": 4 agents' near-full kit runs, ~30 processes): an agent runs
# the areas its change picks and named product tests; the wide runs are supervise -AutoFix's idle runs (KIT_TESTS_WIDE) or a person's
Register-KitAdapter 'guard' 'full-tests' @{ check = { param($a)
  if (-not "$($a.hook.agent_id)") { return }   # the main session: a person's word runs there
  $ftCmd = "$($a.cmd)"   # quoted text dropped: a commit message, -Text or grep pattern naming the flags is no run
  $ftAreas = if ($ftCmd -match '(?i)\s-Area[:\s]+([\w-]+(?:\s*,\s*[\w-]+)*)') { @($Matches[1] -split '\s*,\s*' | Where-Object { $_ }) } else { @() }
  $ftWhy = if ($ftCmd -match '(?i)(?:\$env:|\b(?:set|export)\s+|^|[;&|(]\s*)(KIT_TESTS_(?:WIDE|FULL)|KIT_E2E_ALL)\s*=') { "it sets $($Matches[1]) (the idle runs' marker)" }
    elseif ($ftCmd -match 'kit-tests\.ps1' -and $ftCmd -match '(?i)\s-(Full|Set)\b') { "kit-tests.ps1 -$($Matches[1]) runs most of the suite" }
    elseif ($ftCmd -match 'kit-tests\.ps1' -and ($ftAreas -contains 'all' -or $ftAreas.Count -gt [int](Get-KitParam 'kitTests.maxAreas'))) { "kit-tests.ps1 -Area with $(if ($ftAreas -contains 'all') { 'all' } else { "$($ftAreas.Count) areas (over kitTests.maxAreas)" })" }
    elseif ($ftCmd -match 'crafty\.ps1["'']?\s+check\b' -and $ftCmd -match '(?i)\s-AllTests\b') { 'crafty.ps1 check -AllTests runs the whole product suite' }
  if ($ftWhy) { "kit guard (rule-full-near): $ftWhy; agents never run a full or near-full suite. Kit: pwsh -NoProfile -File tests/kit-tests.ps1 (no -Area: the areas kitbag.py flow --impact-diff picks for your change); product: crafty.ps1 check -Dir <module> -Step test -Tests <names> -Touched (e2e: -Step e2e, the diff's specs). The wide runs are supervise -AutoFix's idle runs or a person's." } } }
