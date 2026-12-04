#Requires -Version 7
<#
kitbag.tests.ps1: kitbag.py prose, lint, budget; kit-wide script checks (port, cost, release: ports / kit-admin tests).
Usage: pwsh -NoProfile -File <kit>/tests/kitbag.tests.ps1 (or tests/kit-tests.ps1 -Area kitbag).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit kitbag
# sweeps over every kit .ps1: a keyword / unknown Verb-Noun run as a command ((if ...) without $); a helper nested in one
# function, called outside it (Update-BoardEntry in Invoke-Board; adapters' hooks and envy.ps1's top-level helpers use their verb's helpers)
$FD = [Management.Automation.Language.FunctionDefinitionAst]; $Up = { param($n) $p = $n.Parent; while ($p -and $p -isnot $FD) { $p = $p.Parent }; $p }
$asts = @(git -C $src ls-files '*.ps1' ':!tests' | ForEach-Object { , @($_, [Management.Automation.Language.Parser]::ParseFile((Join-Path $src $_), [ref]$null, [ref]$null)) })
$defs = @{}; foreach ($x in $asts) { foreach ($d in $x[1].FindAll({ $args[0] -is $FD }, $true)) { if (-not $defs.ContainsKey($d.Name)) { $defs[$d.Name] = [Collections.ArrayList]::new() }; $pa = & $Up $d; $null = $defs[$d.Name].Add($(if ($pa) { $pa } else { 'top' })) } }
$bad = foreach ($x in $asts) { foreach ($c in $x[1].FindAll({ $args[0] -is [Management.Automation.Language.CommandAst] }, $true)) { $n = $c.GetCommandName(); if (-not $n) { continue }
  if ($n -in 'if', 'foreach', 'switch', 'while', 'for', 'do', 'try' -or ($n -match '^[A-Z][a-z]+-[A-Z]\w+$' -and -not $defs[$n] -and -not (Get-Command $n -CommandType Cmdlet, Function, Alias -ErrorAction SilentlyContinue))) { "$($x[0]):$($c.Extent.StartLineNumber) $n" }
  elseif ($defs[$n] -and 'top' -notin $defs[$n] -and $x[0] -notmatch '/adapters/|/envy/envy\.ps1') { $p = $c; $ok = $false; while ($p = & $Up $p) { if ($defs[$n] -contains $p) { $ok = $true; break } }; if (-not $ok) { "$($x[0]):$($c.Extent.StartLineNumber) $n outside its function" } } } }
Expect "static: no keyword / unknown command, no nested helper called outside its function ($($bad -join ', '))" (-not $bad)
$out = "Merge branch 'feature/long-branch-name-for-testing' into deploy/staging-longer-name" | python -X utf8 (Join-Path $src 'skills/bossy/kitbag.py') prose --kind merge-commit - | Out-String
Expect 'prose: merge-commit kind (no conv, no 72-char subject)' ($LASTEXITCODE -eq 0)
$out = python -X utf8 (Join-Path $src 'skills/bossy/kitbag.py') doc render merge-commit --set from=master --set to=rm-staging-mobile-support-example-org-2 --set conflicts=true | python -X utf8 (Join-Path $src 'skills/bossy/kitbag.py') prose --kind commit - 2>&1 | Out-String
Expect "prose: deploy merge's conflict commit passes wt commit's check (long branch names; $out)" ($LASTEXITCODE -eq 0)
$KT = Join-Path $src 'skills/bossy/kitbag.py'; $pf = Join-Path $k 'mr.md'
function KtPy($code) { python -X utf8 -c "import sys; sys.path.insert(0, r'$(Split-Path $KT)'); import kitbag as k; $code" }   # kitbag internals
"## Summary`nhttps://t.example.com/T-1 — keep the offset`n## Changes`n- ISO dates`n## How tested`n- tests ``ExportTest```n## Risks`n- n/a — a date format only`n## Links`n- doc" | Set-Content $pf
$null = python -X utf8 $KT prose --kind mr-body $pf; Expect 'prose: a template-shaped MR body passes' ($LASTEXITCODE -eq 0)
"# Lead notes: r1`n**Result:** 2 in, 1 left out · target ``local```n`n## Prerequisites`n`n| Item | Flags / accounts / data ids | State |`n|---|---|---|`n| P1 | flag ``x`` ON | ready |" | Set-Content $pf
$tj = Get-Content (Join-Path $src 'workflows/tidy.js') -Raw
Expect 'retro + lead notes: tidy renders the retro (devtools.py render retro), checky names the lead-notes headings; a lead-notes sample passes' ($tj -match 'devtools\.py render retro' -and
  (Get-Content (Join-Path $src 'skills/pokey/lead.md') -Raw) -match '(?s)# Lead notes: .*## Prerequisites' -and (Test-Prose kit-report $pf))
# retro lessons go through a worktree commit: the live clone stays clean (a dirty LESSONS.md blocked the pull, 2026-11-23)
Expect 'tidy retro: learn, forget and lint run on the worktree W, which is committed and pushed; no learn on the live kit' ($tj -match 'wt new -Repo' -and $tj -match '& W/skills/bossy/bossy\.ps1 learn' -and $tj -match 'git -C W push origin HEAD:main' -and $tj -notmatch '\$\{C\}/skills/bossy/bossy\.ps1 learn' -and $tj -notmatch '\$\{C\}/skills/bossy/kitbag\.py (forget|lint)')
# K60b: kitty kinds fix (owner 2026-11-27) / docs / env / retro run on sonnet (tidy apply step, bossy K1); the rest keep the agent default
Expect 'kitty model per kind: tidy apply, bossy K1 fix / docs / env / retro -> sonnet' ($tj -match "'apply', phase[^\n]*agentType: 'kitty', model: A\.model \|\| 'sonnet'" -and
  (Get-Content (Join-Path $src 'skills/bossy/SKILL.md') -Raw) -match "fix / docs / env / retro pass ``model: 'sonnet'``" -and (Get-Content (Join-Path $src 'agents/kitty.md') -Raw) -match '(?m)^model: opus')
"Hi, I hope this is basically fine, merged successfully`n## Changes`n- a`n- b`n- c`n- d" | Set-Content $pf
$out = python -X utf8 $KT prose --kind mr-body $pf | Out-String
Expect 'prose: filler (the whole banned list), missing sections, a 4th bullet are findings' ($LASTEXITCODE -eq 1 -and $out -match 'filler: "basically"' -and $out -match '"I hope"' -and $out -match '"successfully"' -and $out -match 'missing sections' -and $out -match '4 bullets')
$out = KtPy "sys.exit(k.audited('x.py', ['v'], lambda: int('zz')))" 2>&1 | Out-String
Expect "audited: an uncaught error prints one line (script verb: type: why (at file:line)), exit 1 ($LASTEXITCODE)" ($LASTEXITCODE -eq 1 -and $out -match 'x\.py v: ValueError: .*zz.*\(at <string>:1\)' -and $out -notmatch 'Traceback')
$out = KtPy "g = []; k.kitlog = lambda *a: g.append(a[2]); k.audited('x', ['v'], lambda: (print('usage: x\nx: error: no verb', file=sys.stderr), sys.exit(2))); print(g[-1])" 2>&1 | Out-String
Expect 'audited: a usage exit 2 keeps its stderr why in the call line' ($out -match "'error': 'x: error: no verb'")
# retro 2026-11-23: a stderr write that raises Errno 22 (gone pipe) never fails the command (devtools.py doc died at kitbag.py:267)
$out = KtPy "k.kitlog = lambda *a, **b: None; sys.stderr = type('B', (), {'write': lambda self, s: (_ for _ in ()).throw(OSError(22, 'Invalid argument')), 'flush': lambda self: None})(); print('rc=%s' % k.audited('x', ['v'], lambda: print('note', file=sys.stderr)))" 2>&1 | Out-String
Expect "audited: an Errno 22 stderr write is swallowed, exit 0 ($($out.Trim()))" ($out.Trim() -eq 'rc=0')
$out = 'updated stuff' | python -X utf8 $KT prose --kind commit - | Out-String
Expect 'prose: a non-conventional commit subject is a finding' ($LASTEXITCODE -eq 1 -and $out -match 'conv')
# K56: a testing doc never tells a tester to change a deployed env's config (an UPPER_CASE switch, env-variable words, a cloud CLI verb)
$envOut = @('| 1 | UI | Set ASSISTANT_HELP_SEND=true on the env | x | | |', 'Run aws elasticbeanstalk update-environment --environment-name e', 'Enable the environment variable X', 'Set user_name to bob in the form') | ForEach-Object { $o = $_ | python -X utf8 $KT prose --kind testing-doc - | Out-String; "$([int]($o -match 'env change'))" }
Expect "prose: a testing doc that toggles env config or restarts an env is a finding; a form field is not ($($envOut -join ''))" (($envOut -join '') -eq '1110')
Expect 'harness: New-TestKit hard-links the suite snapshot, copies the files tests write ($TestKitWrites)' ((Get-Item "$k/skills/crafty/lib.ps1").LinkType -eq 'HardLink' -and -not (Get-Item "$k/LESSONS.md").LinkType)
$tiOut = KtPy "k.task_index('--help', lambda x: None)" 2>&1 | Out-String
Expect "task_index: a flag is no task id, no tasks/--help.json ($($tiOut.Trim()))" ($tiOut -match 'a flag is no task id' -and -not (Test-Path (Join-Path (TkPath $k tasks) '--help.json')))
$wc = KtPy "k.load_json = lambda p: ({'commitStyle': 'free'}, 0); print(k.words('日本 wörd ok'), k.commit_rx())"
Expect 'prose: CJK per char, any script''s words; commitStyle free' ("$wc" -eq '4 \S')
$um = Join-Path (Split-Path $k) 'unmerged'; $null = git init -q -b main $um; $gu = @('-C', $um, '-c', 'user.name=t', '-c', 'user.email=t@t')
'a' | Set-Content "$um/c.md"; $null = git @gu add -A; $null = git @gu commit -qm a; $null = git @gu checkout -qb side; 'b' | Set-Content "$um/c.md"; $null = git @gu commit -qam b
$null = git @gu checkout -q main; 'c' | Set-Content "$um/c.md"; $null = git @gu commit -qam c; $null = git @gu merge side 2>&1
$tu = KtPy "print(k.tracked(r'$um'), len(k.counted_files(r'$um')))"
Expect "lint file lists: an unmerged file (3 index stages) counts once ($tu)" ("$tu" -eq "['c.md'] 1" -and @(git -C $um ls-files).Count -eq 3)
$kpv = KtPy "import os; a = k.kit_param('uiCheck.timeoutSec'); os.environ['KIT_PARAM_UICHECK_TIMEOUTSEC'] = '5'; print(a, k.kit_param('uiCheck.timeoutSec'))"
Expect "kit_param: the registry default, KIT_PARAM_<KEY> wins ($kpv)" ("$kpv" -eq '600.0 5.0')
$yq = KtPy "print(len(k.yaml_problems('steps:\n  - name: Lint: x\n')) > 0, k.yaml_problems('steps:\n  - name: \'Lint: x\'\n  - run: |\n      a: b\n'), k.old_name_rx('pokey').search('see skills/pokey/pokey.ps1') is not None)"
Expect 'lint YAML: an unquoted ": " in a workflow fails, quoted / block scalars pass; old names after a /' ("$yq" -eq 'True [] True')
$pc = KtPy "print(k.ps_case('function A {\n  `$s = \'{\'\n  `$o = 1\n}\nfunction B {\n  `$O = 2\n}\n'), k.ps_case('function A {\n  `$o = 1\n  if (`$x) { `$O = 2 }\n}\n'))"
Expect "PS-CASE: per function, a brace in a string ignored ($pc)" ("$pc" -eq "[] [(3, 'O', 'o', 2)]")
$rj = Join-Path $k 'results.json'; '{"checks":[{"id":"T1","note":"ok"},{"id":"T2","note":"' + ('word ' * 45) + '"}]}' | Set-Content $rj
$out = python -X utf8 $KT prose --kind result-note $rj | Out-String
Expect 'prose: a results.json note over 40 words is a finding' ($LASTEXITCODE -eq 1 -and $out -match '45 words')
# kitbag internals (python)
$ktt = @'
import importlib.util, json, os, sys, tempfile, tomllib
from pathlib import Path
spec = importlib.util.spec_from_file_location('kitbag', sys.argv[1]); kt = importlib.util.module_from_spec(spec); spec.loader.exec_module(kt)
tmp = Path(tempfile.mkdtemp())
# a linked worktree reads localOnly from the main clone; a non-repo folder is its own main clone
ok_main = kt.main_clone(str(tmp)) == str(tmp)
# a linked worktree: the main clone from its .git file and commondir, no git start, once per process (800 git.exe per lint before)
import subprocess
rep, lw = tmp / 'rep', tmp / 'lw'
subprocess.run(['git', 'init', '-q', str(rep)]); subprocess.run(['git', '-C', str(rep), '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-q', '--allow-empty', '-m', 'i'])
subprocess.run(['git', '-C', str(rep), 'worktree', 'add', '-q', str(lw)], capture_output=True)
calls = []; real_run = kt.run; kt.run = lambda *a, **kw: (calls.append(a), real_run(*a, **kw))[1]
mc = [kt.main_clone(str(lw)) for _ in range(3)] + [kt.main_clone(str(rep))]
ok_files = not calls
sub = rep / 'sub'; sub.mkdir(); mc += [kt.main_clone(str(sub)), kt.main_clone(str(sub))]   # a subfolder: git once, then cached
kt.run = real_run
ok_main = ok_main and {os.path.normcase(x) for x in mc} == {os.path.normcase(str(rep))} and ok_files and len(calls) == 1
# lint measures PROSE against the linted kit's templates.md (k.dir), not the script's kit
src = open(sys.argv[1], encoding='utf-8').read()
ok_prose = 'writing_standards(k.dir)' in src and 'writing_standards(KIT)' not in src
print(f'kitbag-misc:{ok_main and ok_prose}')
'@
$kf = Join-Path ([IO.Path]::GetTempPath()) "kt-test-$PID.py"; Set-Content $kf $ktt -Encoding utf8
$res = @(& $py -X utf8 $kf (Join-Path $src 'skills/bossy/kitbag.py') 2>&1); Remove-Item $kf -Force
Expect-Each $res 'kitbag: #' 'kitbag-misc'
# a throw-away git copy of the kit: lint codes, budget
$kc = New-GitKitCopy (Join-Path ([IO.Path]::GetTempPath()) "kit-reg-$PID"); $KT2 = Join-Path $kc 'skills/bossy/kitbag.py'
# lint codes on the copy
$oldWf = 'dev' + '-wave'; $oldSk = 'tech' + '-audit'   # built: no old name in the kit (lint OLD-NAME)
Add-Content (Join-Path $kc 'workflows/tidy.js') "`nawait agent('x', { label: 'gp' })`nappendFileSync('a.jsonl', x)`nconst f = rp('agents')" -Encoding utf8; Add-Content (Join-Path $kc 'README.md') "`nsee $oldWf" -Encoding utf8
Add-Content (Join-Path $kc 'skills/crafty/templates.md') "`nsee last-${oldSk}s" -Encoding utf8
Add-Content (Join-Path $kc 'README.md') '', 'run `skills/gone/y.ps1`' -Encoding utf8
$ngw = 'Go' + 'odies'   # built: the retired word never sits in a kit file
Set-Content (Join-Path $kc '.githooks/ng') "$ngw here`nthe $ngw line kept (one-time migration)" -Encoding utf8; git -C $kc add -f .githooks/ng
$qa2 = Join-Path $kc 'skills/pokey/pokey.ps1'; @(Get-Content $qa2) | Where-Object { $_ -notmatch '^#Requires' } | Set-Content $qa2 -Encoding utf8; Add-Content $qa2 "Start-Process $('pw' + 'sh') -ArgumentList x", "`$nsa = $('New-Scheduled' + 'TaskAction') -Execute pwsh"   # PS-VERSION, HIDDEN-WINDOW (shell, scheduled task)
Add-Content (Join-Path $kc 'skills/pokey/browser.mjs') "if (process.platform !== 'win32') spawn('u', [], { detached: true })", "spawn('h', [], { detached: true })   // hidden-ok: test", '', '', '',
  "spawn('x', [], { detached: true, stdio: 'ignore', windowsHide: true })"   # HIDDEN-WINDOW: the last only (detached on Windows, windowsHide no help)
$stg = Join-Path $kc 'skills/bossy/adapters/storage.ps1'   # POLL-BACKOFF (unmarked loop only), DEEP-WALK
Add-Content $stg "while (`$true) { Invoke-HostVerb 'mr.get' @{}; Start-Sleep 30 }", "`$deep = Get-ChildItem (Get-KitPath work) -Recurse -File", '# poll-ok: test', "while (`$true) { Invoke-HostVerb 'mr.get' @{}; Start-Sleep 5 }"
$rv = "$kc/agents/revy.md"; (Get-Content $rv -Raw) -replace 'Show me', 'X' | Set-Content $rv -NoNewline
$l2 = & $py -X utf8 $KT2 lint --no-flow 2>&1 | Out-String
Expect 'kitbag lint: MANIFEST (Character), AGENT-TYPE, LOG-DIRECT, PS-VERSION, HIDDEN-WINDOW, OLD-NAME (also last-<old>s), REF-DANGLING, RUNTIME-MAP rp() name missing from KP' ($l2 -match "RUNTIME-MAP\s+workflows/tidy\.js: rp\('agents'\) is not in const KP" -and @([regex]::Matches($l2, 'HIDDEN-WINDOW\s+skills/pokey/pokey\.ps1:\d+')).Count -eq 2 -and @([regex]::Matches($l2, 'HIDDEN-WINDOW\s+skills/pokey/browser\.mjs:\d+')).Count -eq 1 -and $l2 -match 'AGENT-TYPE\s+workflows/tidy\.js' -and $l2 -match 'LOG-DIRECT\s+workflows/tidy\.js:\d+' -and $l2 -match "OLD-NAME\s+README\.md.*$oldWf" -and $l2 -match "OLD-NAME\s+skills/crafty/templates\.md.*$oldSk" -and
  $l2 -match 'MANIFEST\s+agents/revy\.md: the Character block differs' -and $l2 -match 'REF-DANGLING\s+README\.md: skills/gone/y\.ps1' -and $l2 -match 'PS-VERSION\s+skills/pokey/pokey\.ps1')
Expect 'kitbag lint: POLL-BACKOFF flags a fixed short sleep in a host-polling loop, not a "# poll-ok" one; DEEP-WALK flags a bossy -Recurse over work/ without -Depth' (@([regex]::Matches($l2, 'POLL-BACKOFF\s+skills/bossy/adapters/storage\.ps1:\d+')).Count -eq 1 -and $l2 -match 'DEEP-WALK\s+skills/bossy/adapters/storage\.ps1:\d+')
Expect 'kitbag lint: RETIRED-WORD flags the retired word in any tracked file (case-insensitive, .githooks too), no dated exemption line' ($l2 -match 'RETIRED-WORD\s+\.githooks/ng:1' -and $l2 -match 'RETIRED-WORD\s+\.githooks/ng:2')
# budget: start tokens per role vs 12000 (lint START-BUDGET); repo and tests totals are INFO; a doc no skill leads to = ORPHAN-DOC
$null = New-Item -ItemType Directory -Force (Join-Path $kc 'rules'); Set-Content (Join-Path $kc 'rules/zz.local.md') ('#' * 2000) -NoNewline   # a local rule loads at start too
# the org layer's rules/org/*.md and the standing rules load at start too, in every role (owner 2026-12-03)
$null = New-Item -ItemType Directory -Force (Join-Path $kc 'rules/org'); Set-Content (Join-Path $kc 'rules/org/o.md') ('#' * 400) -NoNewline; Set-Content (Join-Path $kc 'rules/standing-rules.local.md') ('#' * 4000) -NoNewline
$b2 = & $py -X utf8 $KT2 budget 2>&1 | Out-String
Add-Content (Join-Path $kc 'agents/rechy.md') ('#' * 40000), 'First read `skills/crafty/lib.ps1` end to end.'; Set-Content (Join-Path $kc 'zz-orphan.md') '# Orphan'
$shipKeep = [IO.File]::ReadAllText((Join-Path $kc 'skills/crafty/ship.md')); Add-Content (Join-Path $kc 'skills/crafty/ship.md') ('#' * 12000)   # the ship phase's entry doc only
$bjf = Join-Path $kc 'workflows/buildy.js'; $bjKeep = [IO.File]::ReadAllText($bjf); [IO.File]::WriteAllText($bjf, $bjKeep.Replace('PHASE local (', 'PHASE loop ('))   # PHASES vs PH
Set-Content (Join-Path $kc 'tests/zz.tests.ps1') ('#' * 140000) -NoNewline; git -C $kc add tests/zz.tests.ps1 zz-orphan.md
$l4 = & $py -X utf8 $KT2 lint --no-flow 2>&1 | Out-String
Expect "budget: a start line per role + INFO totals; START-BUDGET over 12000; a test file over 16000 = BUDGET, no total cap; ORPHAN-DOC ($($b2.Trim()))" ($b2 -match '(?m)^rechy\s+start\s+\d+ of 12000' -and
  $b2 -match 'INFO repo total \d+ tokens . tests \d+' -and $l4 -match 'START-BUDGET\s+agents/rechy\.md: rechy loads \d+ tokens at start' -and $l4 -match 'zz\.tests\.ps1: 35000 tokens \(cap 16000\)' -and
  $l4 -notmatch 'BUDGET-TESTS|BUDGET-CAP|kit total' -and $l4 -match 'ORPHAN-DOC\s+zz-orphan\.md' -and $l4 -match 'SCRIPT-READ\s+agents/rechy\.md:\d+')
Expect 'budget: rules/*.local.md + rules/org and the standing rules count in every start (owner 2026-12-03); START-BUDGET names each part' ($b2 -match 'INFO always-loaded counts .*skill descriptions \d+ . rules/\*\.local\.md \+ rules/org 600 tokens' -and
  $b2 -match 'INFO standing rules \(rules/standing-rules\.local\.md\) 1000 tokens: .*in each role' -and
  $l4 -match 'START-BUDGET\s+agents/rechy\.md: rechy loads \d+ tokens at start .*rules/\*\.local\.md \+ rules/org 600, standing rules 1000' -and $l4 -notmatch 'START-LOCAL')
Expect "budget: a row per devy phase (code, local, ship); START-BUDGET per phase: a padded ship.md fails devy:ship only" (@([regex]::Matches($b2, '(?m)^devy:(code|local|ship)\s+start\s+\d+ of 12000')).Count -eq 3 -and $l4 -match 'START-BUDGET\s+agents/devy\.md: devy:ship loads' -and $l4 -notmatch 'devy(:code|:local)? loads' -and $l4 -match 'START-BUDGET\s+workflows/buildy\.js: devy:local: kitbag\.py PHASES' -and $l4 -notmatch 'buildy\.js: devy:(code|ship)')
[IO.File]::WriteAllText((Join-Path $kc 'skills/crafty/ship.md'), $shipKeep); [IO.File]::WriteAllText($bjf, $bjKeep)
$kxj = Join-Path $kc 'skills/crafty/kit.example.json'; $kxKeep = [IO.File]::ReadAllText($kxj)
foreach ($kxPad in 0, 46000) { if ($kxPad) { [IO.File]::WriteAllText($kxj, ('{"_pad": "' + ('#' * [math]::Max(0, $kxPad - [Text.Encoding]::UTF8.GetByteCount($kxKeep) - 12)) + '", ' + $kxKeep.Substring($kxKeep.IndexOf('{') + 1))) }; Set-Variable "kxl$kxPad" (& $py -X utf8 $KT2 lint --no-flow 2>&1 | Out-String) }
[IO.File]::WriteAllText($kxj, $kxKeep)
Expect 'budget: kit.example.json has its own config cap (11100), not the json one (7000): the file as shipped passes, padded past 11100 flags' ($kxl0 -notmatch 'kit\.example\.json: \d+ tokens \(cap' -and $kxl46000 -match 'kit\.example\.json: \d+ tokens \(cap 11100\)')
# migrate: the retired install blocks leave .git/info/exclude; a listed file git no longer tracks goes, tracked and localOnly ones
# stay; the use stamps and the config key named after the marker go; a second run prints nothing (words built: no retired word here)
$mgw = 'go' + 'ody'; $mgKey = 'go' + 'odies'; $mgx = git -C $kc rev-parse --path-format=absolute --git-path info/exclude
Add-Content $mgx "# kitbag $mgw duel", '/skills/old/x.ps1', '/README.md', '/notes/mine.txt', "# kitbag $mgw end", '/keep-me.txt'
New-Item -ItemType Directory -Force "$kc/skills/old", "$kc/notes", "$kc/.state/extras-used" | Out-Null; 'x' | Set-Content "$kc/skills/old/x.ps1"; 'm' | Set-Content "$kc/notes/mine.txt"
& $J @{ localOnly = @('notes'); $mgKey = @('duel') } (Join-Path $kc 'skills/crafty/kit.local.json')
$mg1 = & $py -X utf8 $KT2 migrate 2>&1 | Out-String; $mg2 = & $py -X utf8 $KT2 migrate 2>&1 | Out-String
$mgEx = Get-Content $mgx -Raw; $mgCfg = Get-Content (Join-Path $kc 'skills/crafty/kit.local.json') -Raw | ConvertFrom-Json
Expect "kitbag migrate: install blocks out, other exclude lines kept, an untracked listed file removed, tracked + localOnly kept, stamps + config key gone, then silent ($($mg1.Trim() -replace '\s+', ' '))" ($mgEx -notmatch "kitbag $mgw" -and
  $mgEx -match '(?m)^/keep-me\.txt' -and -not (Test-Path "$kc/skills/old") -and (Test-Path "$kc/README.md") -and (Test-Path "$kc/notes/mine.txt") -and -not (Test-Path "$kc/.state/extras-used") -and
  -not $mgCfg.PSObject.Properties[$mgKey] -and @($mgCfg.localOnly).Count -eq 1 -and -not $mg2.Trim())
Add-Content $mgx "# kitbag $mgw duel", '/notes/mine.txt', "# kitbag $mgw end"; '{ broken' | Set-Content (Join-Path $kc 'skills/crafty/kit.local.json')
$mg3 = & $py -X utf8 $KT2 migrate 2>&1 | Out-String; $mg3c = $LASTEXITCODE
Expect "kitbag migrate: an unreadable kit.local.json changes nothing, exit 1 ($($mg3.Trim()))" ($mg3c -eq 1 -and (Test-Path "$kc/notes/mine.txt") -and (Get-Content $mgx -Raw) -match "kitbag $mgw duel")
# configVersion: an older kit.local.json gets the old defaults once (its own values win); a new one and a second run: nothing
$mgf = Join-Path $kc 'skills/crafty/kit.local.json'; $mgn = Join-Path (Split-Path $kc) 'new.local.json'
& $J @{ localOnly = @('notes'); gitHost = 'git.corp'; deploy = @{ productionPattern = '(?i)live' }; localEnv = @{ envs = @{}; defaults = @{ tenants = @{ schema = 'adm'; idColumns = @('org') } } } } $mgf
$mg4 = & $py -X utf8 $KT2 migrate 2>&1 | Out-String; $mc4 = Get-Content $mgf -Raw | ConvertFrom-Json; $mg5 = & $py -X utf8 $KT2 migrate 2>&1 | Out-String
& $J @{ localOnly = @('notes') } $mgf; $null = & $py -X utf8 $KT2 migrate 2>&1; $mc6 = Get-Content $mgf -Raw | ConvertFrom-Json
& $J @{ configVersion = 2; localOnly = @('notes') } $mgf; $null = & $py -X utf8 $KT2 migrate 2>&1; $mc7 = Get-Content $mgf -Raw | ConvertFrom-Json
& $J @{ configVersion = 4; localOnly = @('notes') } $mgf; $null = & $py -X utf8 $KT2 migrate 2>&1; $mcA = Get-Content $mgf -Raw | ConvertFrom-Json   # v5 (2026-12-02): cloud handoff 400k
& $J @{ configVersion = 5; localOnly = @('notes') } $mgf; $mg8 = & $py -X utf8 $KT2 migrate 2>&1 | Out-String
# an org's own old values: the git-ignored migrate.legacy.local.json beside kit.local.json, merged per version
& $J @{ localOnly = @('notes') } $mgf; & $J @{ '2' = @{ 'qa.newDefectIdRx' = '^Z\d' } } (Join-Path (Split-Path $mgf) 'migrate.legacy.local.json'); $null = & $py -X utf8 $KT2 migrate 2>&1; $mc9 = Get-Content $mgf -Raw | ConvertFrom-Json
Remove-Item (Join-Path (Split-Path $mgf) 'migrate.legacy.local.json')
$mgOrg = @('gitHost', 'gitHostType', 'protectedBranchesBase', 'tracker', 'qa', 'devices', 'storage', 'migrations', 'masking', 'localEnv', 'reports', 'cleanup') | Where-Object { $mc6.PSObject.Properties[$_] }
Expect "kitbag migrate: an old config gets only kit-shaped old defaults per version (own values kept), once; an empty one nothing org-shaped ($($mgOrg -join ','))" ($mc4.configVersion -eq 5 -and $mcA.budget.agentCap.devy -eq 200000 -and $mcA.budget.agentCap.default -eq 0 -and
  $mc4.process.gates.merge -eq 'builtin:testingDocs' -and $mc4.deploy.productionPattern -eq '(?i)live' -and $mc4.deploy.ssh.manager -eq 'systemd' -and -not $mc4.localEnv.defaults.tenants.model -and $mc4.localEnv.defaults.tenants.schema -eq 'adm' -and "$($mc4.localEnv.defaults.tenants.idColumns)" -eq 'org' -and -not $mc4.gitHostType -and
  $mg4 -match '"process\.gates" set to the pre-5 default' -and $mc7.budget.agentCap.devy -eq 0 -and -not $mg5.Trim() -and -not $mgOrg -and $mc6.tests.fallbackRunner -eq 'spec' -and
  -not $mc7.process -and $mc7.tests.fallbackRunner -eq 'spec' -and $mc7.build.mavenOffline -eq $true -and -not $mg8.Trim() -and $mc9.qa.newDefectIdRx -eq '^Z\d' -and -not $mc9.qa.lanes)
Remove-Item (Split-Path $kc) -Recurse -Force -ErrorAction SilentlyContinue
# section maps: lint SECTION-MAP / SECTION-UNMAPPED, audit SECTION-BIG, sections --fix
$sp = Join-Path $k 'sec.py'; @'
import sys; sys.path.insert(0, sys.argv[1]); import kitbag as t
ps = "<#\nSections: L9 old\n#>\n\n# ---- a: one\nfunction A { }\n\n\n# ---- b: two\nswitch ($__verb) {\n  'go' { Invoke-KitVerb A $r }\n  'no' { Write-Host x }\n  'ex' { Assert-KitExtra X }\n}\n"
p, fx = t.sec_check('x.ps1', ps)
lg = '"""\nSections:\n"""\n' + ''.join(f'# ---- section-name-{n}: x\n' for n in range(15))
lf = t.sec_check('y.py', lg)[1]
print(sorted({c for c, _, _ in p}), fx.split('\n')[1], [w for _, w, _ in t.sec_check('x.ps1', fx)[0]], len(lf.split('\n')) - len(lg.split('\n')),
  t.sec_check('y.py', lf)[0], [w for _, w, _ in t.sec_check('z.py', '"""\nSections: L5 a\n"""\ndef f(): pass\n# ---- a: x\n')[0]],
  t.sec_check('w.py', 'x = 1\n' * 2000)[0][0][2][:19], [x[:2] for x in t.sec_sizes('v.py', '# ---- a: x\n' + 'y\n' * 700)],
  [w for _, w, _ in t.sec_check('u.ps1', fx.replace("'no' { Write-Host x }", "'no' { Write-Host x }\r").replace('Assert-KitExtra X', 'Write-Host y') + 'function Late { }\n')[0]],
  t.sec_check('d.ps1', '<#\r\nSections: L5 a\r\n#>\n\r\n# ---- a: x\r\n# ---- a: y\n')[0][0][2][:24])
'@ | Set-Content $sp; $r = (& $py -X utf8 $sp (Split-Path $KT) | Out-String).Trim()
Expect "sections: map from markers (wrapped), function / verb outside a section, no markers, big section, mixed endings, repeated name ($r)" ($r -eq "['SECTION-MAP', 'SECTION-UNMAPPED'] Sections: L5 a · L9 b ['x.ps1:12'] 2 [] ['z.py:4'] no section markers: [(1, 'a')] ['u.ps1:12', 'u.ps1:13'] section name ""a"" repeats")
$td = Join-Path (Kd) 'dup/tests'; New-Item -ItemType Directory -Force $td | Out-Null; Copy-Item (Join-Path $src 'tests/kit-tests.ps1') $td
foreach ($a in 'bossy', 'crafty') { "$(if ($a -eq 'bossy') { 'Start-Sleep 2; ' })'PASS same  Case'; 'PASS own $a'; 'FAIL x'; ""py `$((Get-Command python).Source -notmatch '\.(bat|cmd)`$')""; '1 failure(s)'" | Set-Content "$td/$a.tests.ps1" }   # bossy ends last
$tdr = Invoke-TestScript "$td/kit-tests.ps1" -Area bossy,crafty
Expect 'kit-tests: a case in two areas = TEST-DUP (area order, exit 1); real python, no shim; FAILs recapped by area; a failed area prints its count and other lines, no PASS / FAIL line' ($tdr.code -eq 1 -and $tdr.out -match '== bossy \(\d+ s\): 2 passed, 1 failed' -and $tdr.out -notmatch '(?m)^(PASS own|FAIL x)' -and $tdr.out -match 'Failed checks:\s+\[bossy\] x\s+\[crafty\] x' -and $tdr.out -match 'TEST-DUP same case: bossy, crafty' -and $tdr.out -notmatch 'TEST-DUP own' -and $tdr.out -match 'py True' -and $tdr.out -notmatch 'py False')
# K79: a run dies with what started it (its starter killed: the watchdog ends the run and its area) and its areas with it (the run killed: the job)
if ($IsWindows) {
  $wdT = Join-Path (Kd) 'k79/tests'; New-Item -ItemType Directory -Force $wdT | Out-Null; Copy-Item (Join-Path $src 'tests/kit-tests.ps1') $wdT
  '$PID | Set-Content (Join-Path $PSScriptRoot "area.pid"); Start-Sleep 120' | Set-Content "$wdT/slow.tests.ps1"
  $wdR = foreach ($wdHow in 'starter', 'run', 'detached') {
    Remove-Item "$wdT/area.pid" -ErrorAction SilentlyContinue
    $wdS = Start-Process $pwshExe -ArgumentList '-NoProfile', '-Command', "& '$pwshExe' -NoProfile -File '$wdT/kit-tests.ps1' -Area slow$(if ($wdHow -eq 'detached') { ' -Detached' })" @TkHide -PassThru
    for ($i = 0; $i -lt 5 * (Get-TestBound 60) -and -not (Test-Path "$wdT/area.pid"); $i++) { Start-Sleep -Milliseconds 200 }   # a loaded full run started the area after 30 s ("starter:no area")
    $wdA = [int]"$(Get-Content "$wdT/area.pid" -ErrorAction SilentlyContinue)"; $wdP = [int](Get-CimInstance Win32_Process -Filter "ProcessId=$wdA").ParentProcessId
    $wdKill = if ($wdHow -eq 'run') { $wdP } else { $wdS.Id }; if ($wdKill -gt 0) { Stop-Process -Id $wdKill -Force -ErrorAction SilentlyContinue }   # no area pid (never started): pid 0 is Idle, the check below fails by name
    $wdGone = $false; for ($i = 0; $i -lt $(if ($wdHow -eq 'detached') { 16 } else { 60 }) -and -not $wdGone; $i++) { Start-Sleep -Milliseconds 500; $wdGone = -not @(Get-Process -Id $wdA, $wdP -ErrorAction SilentlyContinue).Count }
    if (-not $wdGone) { Stop-Process -Id $wdA, $wdP -Force -ErrorAction SilentlyContinue }
    "${wdHow}:$(if ($wdA -le 0) { 'no area' } else { $wdGone })" }
  Expect "kit-tests K79: the run and its area end when its starter is killed, the area ends when the run is killed; -Detached outlives its starter ($($wdR -join ' '))" (($wdR -join ' ') -eq 'starter:True run:True detached:False')
}
# kit-tests default: the areas kitbag.py flow --impact-diff picks (a stub here prints its JSON), its why and WARN lines; a failed pick: exit 2
$cd = Join-Path (Kd) 'chg'; New-Item -ItemType Directory -Force "$cd/tests", "$cd/skills/bossy" | Out-Null; Copy-Item (Join-Path $src 'tests/kit-tests.ps1'), (Join-Path $src 'tests/harness.ps1') "$cd/tests"
New-Item -ItemType Directory -Force "$cd/skills/crafty" | Out-Null; Copy-Item (Join-Path $src 'skills/crafty/kit.example.json') "$cd/skills/crafty"; '.runtime/' | Set-Content "$cd/.gitignore"
"'PASS a uses skills/x/foo.ps1'" | Set-Content "$cd/tests/a.tests.ps1"; "'PASS b runs pokey.ps1'" | Set-Content "$cd/tests/b.tests.ps1"
"import os, sys; print(os.environ.get('FAKE_PICK', '')); sys.exit(int(os.environ.get('FAKE_PICK_RC', '0')))" | Set-Content "$cd/skills/bossy/kitbag.py"; Save-GitRepo $cd init; git -C $cd update-ref refs/remotes/origin/main HEAD
$areaOf = { param($o) (@([regex]::Matches($o, '(?m)^== (\w+)') | ForEach-Object { $_.Groups[1].Value }) -join '+') }
$wideWas = $env:KIT_TESTS_WIDE; $fullWas = $env:KIT_TESTS_FULL; Remove-Item Env:KIT_TESTS_WIDE, Env:KIT_TESTS_FULL -ErrorAction SilentlyContinue   # an idle wide run's own marker
$env:FAKE_PICK = '{"base":"origin/main","changed":2,"areas":["b"],"why":["skills/z/hub.ps1: hub (40 areas name it): 1 area(s) name its changed parts Get-Z -> b","WARN skills/z/q.ps1: no area names it: add a case to the area that owns it"]}'
$pk1 = Invoke-TestScript "$cd/tests/kit-tests.ps1"; $env:FAKE_PICK = '{"base":"origin/main","changed":1,"areas":[],"why":[]}'; $pk2 = Invoke-TestScript "$cd/tests/kit-tests.ps1"
$env:FAKE_PICK_RC = '1'; $pk3 = Invoke-TestScript "$cd/tests/kit-tests.ps1"; Remove-Item Env:FAKE_PICK, Env:FAKE_PICK_RC
Expect "kit-tests default: only the areas flow --impact-diff picks, its why and WARN lines; none picked: nothing to run; a failed pick: exit 2 ($(& $areaOf $pk1.out) | $($pk2.code) | $($pk3.code))" ((& $areaOf $pk1.out) -eq 'b' -and $pk1.out -match '(?m)^  WARN skills/z/q\.ps1: no area names it' -and $pk1.out -match 'picked 1 of 2 for 2 changed file' -and $pk2.out -match 'nothing to run' -and $pk2.code -eq 0 -and $pk3.code -eq 2 -and $pk3.out -match 'flow --impact-diff failed')
# kitbag.py tests (owner 2026-12-03): stable = every run green over 20 runs / 14 days; flaky = pass + fail on one tree; a full-run failure
# ends the tier at once; guard / owner-rule / no-code-file areas never tiered; record: ids, tenths, ! = FAIL, names once; rotation drops old detail
$thD = Join-Path (Kd) 'th'; New-Item -ItemType Directory -Force "$thD/tests", "$thD/skills/x" | Out-Null; '# x' | Set-Content "$thD/skills/x/foo.ps1"
foreach ($ta in 'a', 'd', 'e', 'g') { "Expect '$ta runs foo.ps1' (& foo.ps1)" | Set-Content "$thD/tests/$ta.tests.ps1" }
"Expect 'b keeps the owner 2026-12-03 rule' (& foo.ps1)" | Set-Content "$thD/tests/b.tests.ps1"; "Expect 'c' `$true" | Set-Content "$thD/tests/c.tests.ps1"; "Expect 'gd' (& foo.ps1)" | Set-Content "$thD/tests/guard-z.tests.ps1"; "Expect 'guard: blocks h' (& foo.ps1)" | Set-Content "$thD/tests/h.tests.ps1"
$thPy = @'
import sys, json, os, datetime as D; sys.path.insert(0, sys.argv[1]); import kitbag as K; T = K.plugin('tests'); kit = sys.argv[2]
now = D.datetime(2026, 12, 3, tzinfo=D.timezone.utc); ts = lambda d: K.kit_stamp('stored', now - D.timedelta(days=d))
rw = lambda a, n, fail=(), tree=None, k='pick': [{'at': ts(15 * (n - 1 - i) / (n - 1)), 'tr': tree or f't{i}', 'k': k, 'a': a, 's': 10, 'x': int(i in fail)} for i in range(n)]
ra = [dict(r, c='aaaaaaaa:5') for r in rw('a', 20)]
s = T.stats(kit, ra + rw('b', 20) + rw('c', 20) + rw('guard-z', 20) + rw('h', 20) + rw('d', 20, (18,), 't1') + rw('e', 3) + rw('g', 21, (20,), k='full'), now)
h1, h2 = os.path.join(kit, 'h1.jsonl'), os.path.join(kit, 'h2.jsonl'); run = {'tree': 'abcdef0123456789', 'kind': 'pick', 'areas': [{'a': 'a', 's': 3, 'x': 1, 'c': [{'n': 'One', 's': 1.26, 'r': 'P'}, {'n': 'two', 's': 0.5, 'r': 'F'}]}]}
T.record(run, h1, now); T.record(run, h1, now); L1 = [json.loads(x) for x in open(h1)]
open(h2, 'w').write(json.dumps({'at': ts(70), 'a': 'z', 'x': 0, 'c': 'abcd1234:5', 'n': {'abcd1234': 'old'}}) + '\n' + json.dumps({'at': ts(1), 'a': 'z', 'x': 0, 'c': 'abcd1234:6'}) + '\n')
T.record(run, h2, now); L2 = [json.loads(x) for x in open(h2)]
print(json.dumps({'tier': s['tier'], 'kept': sorted(s['kept']), 'n': {k: v['n'] for k, v in s['areas'].items()}, 'cs': s['checks']['stable']['n'], 'fix': [f['kind'] + ':' + f['area'] for f in s['fix']],
  'c': L1[0]['c'], 'tr': L1[0]['tr'], 'names': sorted(L1[0]['n'].values()), 'again': 'n' in L1[1], 'rot': ['c' in L2[0], L2[1].get('n')]}))
'@
$env:KIT_PARAM_KITTESTS_STABLERUNS = '20'; $env:KIT_PARAM_KITTESTS_STABLEDAYS = '14'
$thO = "$(& $py -X utf8 -c $thPy (Split-Path $KT) $thD 2>&1)"; $thJ = try { $thO | ConvertFrom-Json } catch { $null }
Remove-Item Env:KIT_PARAM_KITTESTS_STABLERUNS, Env:KIT_PARAM_KITTESTS_STABLEDAYS
$thId = { param($n) [Convert]::ToHexString([Security.Cryptography.SHA1]::HashData([Text.Encoding]::UTF8.GetBytes("a|$n"))).Substring(0, 8).ToLower() }
Expect "kitbag tests: tier a only (b owner rule, c no code file, guard-z, h guard check kept); a's check stable; d flaky, g failing after a full-run fail, e young; record ids, tenths, ! = FAIL, names once; rotation drops old detail, keeps the name ($thO)" ($thJ -and
  "$($thJ.tier)" -eq 'a' -and ($thJ.kept -join ',') -eq 'b,c,guard-z,h' -and $thJ.n.stable -eq 5 -and $thJ.cs -eq 1 -and $thJ.n.flaky -eq 1 -and $thJ.n.failing -eq 1 -and $thJ.n.young -eq 1 -and ($thJ.fix -join ',') -eq 'flaky:d,failing:g' -and
  $thJ.c -eq "$(& $thId 'one'):13 $(& $thId 'two'):5!" -and $thJ.tr -eq 'abcdef012345' -and ($thJ.names -join ',') -eq 'One,two' -and -not $thJ.again -and -not $thJ.rot[0] -and $thJ.rot[1].abcd1234 -eq 'old')
# tests.policy (docs/reference/test-policy.md): per-check tier (a young check rides on its stable area, an active check keeps its
# area out); every test-coverage adapter reads its raw files; build_map maps segments to checks; proposals: redundant, dead
'' | Set-Content "$thD/skills/x/bar.py"; '' | Set-Content "$thD/skills/x/w.mjs"; New-Item -ItemType Directory -Force "$thD/skills/crafty" | Out-Null
'{"tests": {"policy": {"kit": {"on": true, "coverage": ["pwsh", "python", "node"]}}}}' | Set-Content "$thD/skills/crafty/kit.example.json"
$tpPy = @'
import sys, json, os, datetime as D; sys.path.insert(0, sys.argv[1]); import kitbag as K; T = K.plugin('tests'); kit = sys.argv[2]
now = D.datetime(2026, 12, 3, tzinfo=D.timezone.utc); ts = lambda d: K.kit_stamp('stored', now - D.timedelta(days=d))
rw = lambda a, c: [{'at': ts(15 * (19 - i) / 19), 'tr': f't{i}', 'k': 'pick', 'a': a, 's': 10, 'x': 0, 'c': c(i)} for i in range(20)]
s = T.stats(kit, rw('a', lambda i: 'aaaaaaaa:5' + (' bbbbbbbb:5' if i == 19 else '')) + rw('e', lambda i: 'eeeeeeee:5' + ('!' if i == 10 else '')) + [dict(r, x=int(i == 10), c='' if i == 10 else r['c']) for i, r in enumerate(rw('g', lambda i: 'gggggggg:5'))], now)
raw = os.path.join(kit, 'raw'); [os.makedirs(os.path.join(raw, d), exist_ok=True) for d in ('node/a.1', 'jacoco', 'istanbul')]
w = lambda p, t: open(os.path.join(raw, p), 'w', encoding='utf-8').write(t)
w('ps-units.json', json.dumps([{'f': 'skills/x/foo.ps1', 'n': 'Get-Foo', 'l': 2, 'c': 3}])); w('seg-a.tsv', 'a.0\ta\tA one\na.1\ta\tA two\na.2\ta\tA three\n')
w('ps-a.tsv', 'a.0\tC:/t/kit-test-a-1/.claude/skills/x/foo.ps1\t2\t3\na.1\tC:/k/skills/x/foo.ps1\t2\t3\n'); w('py-9.tsv', f'a.1\t{kit}/skills/x/bar.py\thelper\n\t{kit}/skills/x/bar.py\tskip\n')
w('node/a.1/coverage-1.json', json.dumps({'result': [{'url': 'file:///C:/k/skills/x/w.mjs', 'functions': [{'functionName': 'run', 'ranges': [{'count': 1}]}, {'functionName': 'idle', 'ranges': [{'count': 0}]}]}]}))
w('jacoco/T1.xml', '<report><package name="com/x"><class name="com/x/Foo" sourcefilename="Foo.java"><method name="bar"><counter type="METHOD" covered="1"/></method><method name="baz"><counter type="METHOD" covered="0"/></method></class></package></report>')
w('istanbul/T2.json', json.dumps({'/r/src/a.js': {'fnMap': {'0': {'name': 'f'}, '1': {'name': 'g'}}, 'f': {'0': 2, '1': 0}}}))
m = T.build_map(raw, 'kit', 'tree0123456789', kit, known={'skills/x/bar.py#helper', 'skills/x/w.mjs#run'})
u = {m['names'][i]: sorted(m['units'][x] for x in v) for i, v in m['tests'].items()}
open(os.path.join(kit, 'skills/x/gap.py'), 'w').close(); T.changed_units = lambda *a: {'skills/x/gap.py#reach': 2, 'skills/x/gap.py#lone': 3}
gd = {'files': [{'id': 'skills/x/gap.py'}], 'nodes': [['reach()', 'fn', 0, 1, 0, 0, 5], ['kitbag.py dogap', 'cmd', 0, 1, 0, 0, 1], ['lone()', 'fn', 0, 6, 0, 0, 9]], 'edges': [[1, 0, 'call']]}
g = T.diff_gap(kit, gd, {'tests/z.tests.ps1': '& $py kitbag.py dogap'}, ['skills/x/gap.py'], '')
print(json.dumps({'tier': s['tier'], 'ct': s['checkTier'], 'u': u, 'sum': m['summary'], 'j': list(T.read_jacoco(raw)), 'i': list(T.read_istanbul(raw)), 'p': T.proposals(kit, m, [], {'skills/x/bar.py#helper', 'skills/x/w.mjs#run'}), 'g': g}))
'@
$env:KIT_PARAM_KITTESTS_STABLERUNS = '20'; $env:KIT_PARAM_KITTESTS_STABLEDAYS = '14'
$tpO = "$(& $py -X utf8 -c $tpPy (Split-Path $KT) $thD 2>&1)"; $tpJ = try { $tpO | ConvertFrom-Json } catch { $null }
Remove-Item Env:KIT_PARAM_KITTESTS_STABLERUNS, Env:KIT_PARAM_KITTESTS_STABLEDAYS
Expect "kitbag tests policy: tier per check (a: young check rides, e: active check out, g: a crashed run keeps the area out); pwsh / python / node / jacoco / istanbul read; segments -> checks; A one redundant within A two and dead ($tpO)" ($tpJ -and
  "$($tpJ.tier)" -eq 'a' -and $tpJ.ct -eq 2 -and ($tpJ.u.'A one' -join ',') -eq 'skills/x/foo.ps1#Get-Foo' -and ($tpJ.u.'A two' -join ',') -eq 'skills/x/bar.py#helper,skills/x/foo.ps1#Get-Foo,skills/x/w.mjs#run' -and
  @($tpJ.u.'A three').Count -eq 0 -and $tpJ.sum.empty -eq 1 -and ($tpJ.j[0] -join '|') -eq 'T1|com/x/Foo.java|bar' -and $tpJ.j.Count -eq 1 -and ($tpJ.i[0] -join '|') -eq 'T2|/r/src/a.js|f' -and $tpJ.i.Count -eq 1 -and
  @($tpJ.p.redundant | Where-Object { $_.name -eq 'A one' -and $_.within -match 'A two' }).Count -eq 1 -and ($tpJ.p.dead.name -join ',') -eq 'A one' -and
  $tpJ.g.named -eq 2 -and $tpJ.g.gap -eq 3 -and ($tpJ.g.units -join ',') -eq 'skills/x/gap.py#lone')   # gap: a function a test reaches through its verb is named
# rule-full-near (owner 2026-12-01): -Full, -Set, an -Area list over kitTests.maxAreas refused without KIT_TESTS_WIDE; with it, -Set: tools is listed extended, a, b essential
"'PASS g'" | Set-Content "$cd/tests/tools.tests.ps1"; $env:KIT_PARAM_KITTESTS_MAXAREAS = '1'
$wide = foreach ($wr in @((Invoke-TestScript "$cd/tests/kit-tests.ps1" -Full), (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Set essential), (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area 'a,b'), (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area a))) { "$($wr.code)$(if ($wr.out -match 'refused \(rule-full-near\)') { 'r' })" }
$env:KIT_TESTS_WIDE = '1'; $setE = & $areaOf (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Set essential).out; $setX = & $areaOf (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Set extended).out; $setA = & $areaOf (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Set all).out
Remove-Item Env:KIT_TESTS_WIDE, Env:KIT_PARAM_KITTESTS_MAXAREAS
Expect "kit-tests rule-full-near: -Full, -Set, an -Area list over kitTests.maxAreas exit 2 without KIT_TESTS_WIDE; with it -Set essential = not listed extended, extended = listed, all = both ($($wide -join ' ') | $setE | $setX | $setA)" (($wide -join ' ') -eq '2r 2r 2r 0' -and "$setE|$setX|$setA" -eq 'a+b|tools|a+b+tools')
Remove-Item "$cd/tests/tools.tests.ps1"
# kitTests.parallel slots machine-wide (owner 2026-12-01): a 2nd run takes slot 2 at once, a 4th of 3 queues, a wide run waits for all 4
# (KIT_TESTS_LOCK_DIR: a test lock dir; a holder process keeps the named slots 4 s)
$env:KIT_TESTS_LOCK_DIR = Join-Path (Kd) 'qlock'; New-Item -ItemType Directory -Force $env:KIT_TESTS_LOCK_DIR | Out-Null; $runnerWas = $env:KIT_TESTS_RUNNER; Remove-Item Env:KIT_TESTS_RUNNER -ErrorAction SilentlyContinue
$env:KIT_PARAM_KITTESTS_PARALLEL = '3'; $env:KIT_PARAM_SUPERVISE_RAMCLEANUPPCT = '101'; Remove-Item Env:KIT_TESTS_WIDE -ErrorAction SilentlyContinue   # this machine's RAM never forces 1 slot here
$slotRun = { param([int[]]$Held, [switch]$Wide)
  # by condition, not a 4 s hold (a loaded machine started the runner after the hold ended: no queue, flaky): the holder keeps its
  # slots until the release file; the runner runs async; release once it printed "queued" (+ 1.5 s) or ended; every wait <= 180 s
  $qd = $env:KIT_TESTS_LOCK_DIR; Remove-Item "$qd/*.holder", "$qd/release", "$qd/slot-out*.txt" -ErrorAction SilentlyContinue
  $qh = Start-Process $pwshExe -ArgumentList '-NoProfile', '-Command', "`$f = foreach (`$s in $($Held -join ',')) { [IO.File]::Open('$qd/run.lock.' + `$s, 'OpenOrCreate', 'ReadWrite', 'None'); 'pid holder' | Set-Content ('$qd/run.lock.' + `$s + '.holder') }; `$e = (Get-Date).AddSeconds(300); while (-not (Test-Path '$qd/release') -and (Get-Date) -lt `$e) { Start-Sleep -Milliseconds 100 }" @TkHide -PassThru
  $qEnd = (Get-Date).AddSeconds(180); while (-not (Test-Path "$qd/run.lock.$($Held[-1]).holder") -and (Get-Date) -lt $qEnd) { Start-Sleep -Milliseconds 100 }
  if ($Wide) { $env:KIT_TESTS_WIDE = '1' }
  $qr = Start-Process $pwshExe -ArgumentList '-NoProfile', '-File', "$cd/tests/kit-tests.ps1", '-Area', 'a' -RedirectStandardOutput "$qd/slot-out.txt" -RedirectStandardError "$qd/slot-out-err.txt" @TkHide -PassThru
  Remove-Item Env:KIT_TESTS_WIDE -ErrorAction SilentlyContinue
  $qEnd = (Get-Date).AddSeconds(180); while (-not $qr.HasExited -and (Get-Date) -lt $qEnd -and "$(Get-Content "$qd/slot-out.txt" -Raw -ErrorAction SilentlyContinue)" -notmatch 'kit-tests: queued') { Start-Sleep -Milliseconds 200 }
  if (-not $qr.HasExited) { Start-Sleep -Milliseconds 1500 }; New-Item -ItemType File -Force "$qd/release" | Out-Null
  $qr.WaitForExit(180000) | Out-Null; $qh.WaitForExit(10000) | Out-Null
  foreach ($qp in $qh.Id, $qr.Id) { if ($IsWindows) { $null = & taskkill /PID $qp /T /F 2>$null } else { Stop-Process -Id $qp -Force -ErrorAction SilentlyContinue } }   # its area children too
  "$(Get-Content "$qd/slot-out.txt" -Raw -ErrorAction SilentlyContinue)$(Get-Content "$qd/slot-out-err.txt" -Raw -ErrorAction SilentlyContinue)" }
$qTwo = & $slotRun 1; $qFour = & $slotRun 1, 2, 3; $qWide = & $slotRun 4 -Wide
$env:KIT_TESTS_RUNNER = $runnerWas; Remove-Item Env:KIT_TESTS_LOCK_DIR, Env:KIT_PARAM_KITTESTS_PARALLEL, Env:KIT_PARAM_SUPERVISE_RAMCLEANUPPCT
$env:KIT_TESTS_WIDE = $wideWas; $env:KIT_TESTS_FULL = $fullWas
$qShow = @($qTwo, $qFour, $qWide | ForEach-Object { [regex]::Match($_, 'kit-tests: (slot|all).*?queue wait \d+ s').Value }) -join ' | '
Expect "kit-tests slots: 2 runs together (slot 2 of 3, never queued: a loaded start takes 1 s), a 4th queues for a free slot, a wide run waits for all 4, each prints its slot and wait ($qShow)" ($qTwo -match 'slot 2 of 3, queue wait \d+ s' -and $qTwo -notmatch 'kit-tests: queued' -and $qFour -match 'queued: all 3 slots busy \(pid holder' -and $qFour -match 'slot 1 of 3, queue wait [1-9]\d* s' -and $qWide -match 'queued: a wide run waits for all 4 slots' -and $qWide -match 'all 4 slots \(wide run, alone\), queue wait [1-9]\d* s' -and "$qTwo$qFour$qWide" -notmatch '(?m)^FAIL' -and $qWide -match '(?m)^== a')
$extList = [regex]::Match((Get-Content -Raw -LiteralPath (Join-Path $src 'tests/kit-tests.ps1')), '(?m)^\$extended = @\((.*?)\)').Groups[1].Value -split '[,\s'']+' | Where-Object { $_ }
Expect "kit-tests: every name in the runner's extended list has a tests/<name>.tests.ps1 (stale: $(@($extList | Where-Object { -not (Test-Path (Join-Path $src "tests/$_.tests.ps1")) }) -join ', '))" (@($extList).Count -gt 20 -and -not @($extList | Where-Object { -not (Test-Path (Join-Path $src "tests/$_.tests.ps1")) }).Count)
$qo = (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area a).out
$qd = (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area a -Detail).out; $cdp = (Read-Json "$cd/skills/crafty/kit.example.json")._paths; $ql = Get-Content -Raw -LiteralPath (Join-Path (Join-Path (Join-Path $cd $cdp.runtimeDir) $cdp.runtime.logs) 'kit-tests-last.txt') -ErrorAction SilentlyContinue
Expect "kit-tests: a green area prints one line, its PASS lines in <runtime>/logs/kit-tests-last.txt; -Detail prints them" ($qo -match '(?m)^== a \(\d+ s\): 1 passed\s*$' -and $qo -notmatch 'PASS a uses' -and $ql -match 'PASS a uses' -and $qd -match '(?m)^PASS a uses')
"'x' | Set-Content '$cd/pz.txt'; function Pz {" | Set-Content "$cd/tests/c.tests.ps1"; $pzo = Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area c
Expect "kit-tests: an area or harness that does not parse -> no area runs, exit 2 (no helpers: drive-root writes) ($($pzo.code))" ($pzo.code -eq 2 -and $pzo.out -match 'parse errors: c\.tests\.ps1:1' -and -not (Test-Path "$cd/pz.txt"))
'"cwd $((Get-Location).Path)"; ''PASS c''' | Set-Content "$cd/tests/c.tests.ps1"; $cwo = (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area c -Detail).out
Expect "kit-tests: areas run in the kit under test, whatever the caller's cwd" ($cwo -match "(?m)^cwd $([regex]::Escape((Resolve-Path $cd).Path))\s*$" -and (Get-Location).Path -ne (Resolve-Path $cd).Path)
# owner 2026-12-03 (testplan / pokey-visual failed now and then, no log kept): a failed area keeps its log; a green one writes none
'''FAIL f boom''; exit 1' | Set-Content "$cd/tests/f.tests.ps1"; Remove-Item -Recurse -Force (Join-Path (Join-Path (Join-Path $cd $cdp.runtimeDir) $cdp.runtime.logs) 'kit-tests-fail') -ErrorAction SilentlyContinue
$flo = (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area a,f).out; $flf = @(Get-ChildItem (Join-Path (Join-Path (Join-Path $cd $cdp.runtimeDir) $cdp.runtime.logs) 'kit-tests-fail') -Filter '*.txt' -ErrorAction SilentlyContinue); $flt = if ($flf.Count) { Get-Content -Raw -LiteralPath $flf[0].FullName }
Expect "kit-tests: a failed area keeps <runtime>/logs/kit-tests-fail/<area>-<time>-<pid>.txt (run state, env at start and end, slowest checks, its output), a green one none ($($flf.Name -join ','))" ($flf.Count -eq 1 -and $flf[0].Name -match '^f-\d{8}-\d{6}-\d+\.txt$' -and $flo -match 'failed area log: .*kit-tests-fail' -and $flt -match '(?m)^area f · exit 1 ' -and $flt -match '(?m)^env at start: ram (\d+%|\?) · cpu -?\d+% · cores \d+' -and $flt -match '(?m)^env at end: ' -and $flt -match '(?m)^slowest checks:' -and $flt -match '(?m)^FAIL f boom')
# K95: area slots are machine-wide: while another process holds every slot, an area waits, then runs
$sd = New-Item -ItemType Directory -Force (Join-Path (Kd) 'slots'); $env:KIT_TESTS_SLOT_DIR = $sd.FullName
$sh = Start-Process $pwshExe -ArgumentList '-NoProfile', '-Command', "`$h = 1..(2 * [Environment]::ProcessorCount) | ForEach-Object { [IO.File]::Open('$sd/' + `$_ + '.slot', 'OpenOrCreate', 'ReadWrite', 'None') }; 'x' | Set-Content '$sd/held'; `$d = (Get-Date).AddSeconds(120); while (-not (Test-Path '$sd/waiting') -and (Get-Date) -lt `$d) { Start-Sleep -Milliseconds 100 }; (Get-Date).ToUniversalTime().Ticks | Set-Content '$sd/freed'" @TkHide -PassThru
for ($i = 0; $i -lt 10 * (Get-TestBound 30) -and -not (Test-Path "$sd/held"); $i++) { Start-Sleep -Milliseconds 100 }
'(Get-Date).ToUniversalTime().Ticks | Set-Content (Join-Path $PSScriptRoot "s.at"); ''PASS s''' | Set-Content "$cd/tests/s.tests.ps1"; $so = (Invoke-TestScript "$cd/tests/kit-tests.ps1" -Area s).out; Remove-Item Env:KIT_TESTS_SLOT_DIR
$sh.WaitForExit(); $sAt = [long]"$(Get-Content "$cd/tests/s.at" -ErrorAction SilentlyContinue)"; $sFree = [long]"$(Get-Content "$sd/freed" -ErrorAction SilentlyContinue)"
Expect "kit-tests K95: an area waits while another process holds every slot, then runs ($so)" ($so -match 's waits for a test slot' -and $so -match '== s \(\d+ s\): 1 passed' -and $sFree -gt 0 -and $sAt -ge $sFree)
$null = & $py -X utf8 (Join-Path $src 'skills/bossy/kitbag.py') lint --org-terms (Join-Path (Kd) 'no-such.json') 2>&1
Expect 'lint --org-terms: a missing .json is a usage error (2), never a term' ($LASTEXITCODE -eq 2)
# lib.ps1 Add-KitAskBug (here for the guard area's cap): only a QA collector [Bug] takes sections
$env:KIT_TRACKER_TYPE = 'none'; $cbD = Join-Path $k 'skills/crafty/crafty.ps1'; $cbDir = Kd; 'defect one' | Set-Content "$cbDir/c1.md"; 'defect two' | Set-Content "$cbDir/c2.md"
$cbAsk = (pwsh @np $cbD tracker create -Key qa-fx-kitbag-164 -List L1 -Name 'Ask panel' -Description 'a' -NewTask fixture | ConvertFrom-Json).id
$cbHand = (pwsh @np $cbD tracker create -Key qa-fx-kitbag-165 -List L1 -Parent $cbAsk -Name '[Bug] Ask help icon does nothing' -Description 'hand scope' -NewTask fixture | ConvertFrom-Json).id
$cbFirst = pwsh @np $cbD tracker bug -Parent $cbAsk -Key qa-r1 -Name '[Bug] Ask help icon — new defects (1)' -File "$cbDir/c1.md" -List L1 | ConvertFrom-Json; $cbSecond = pwsh @np $cbD tracker bug -Parent $cbAsk -Key qa-r2 -Name '[Bug] Ask x' -File "$cbDir/c2.md" -List L1 | ConvertFrom-Json
$cbUnit = & { . (Lib); "$(Test-KitBugCollector ([pscustomobject]@{ name = '[Bug] a'; description = "hand`n`nSource: k [kit:bug:k]" }))$(Test-KitBugCollector ([pscustomobject]@{ name = '[Bug] a - new defects (2): x'; description = '' }))$(Test-KitBugCollector ([pscustomobject]@{ name = '[Bug] a'; description = "Source: a \[kit:bug:a\_b\]`r`n`r`nx" }))" }
Expect "tracker bug: a hand-made [Bug] under the ask never takes a section; a new collector does ($($cbFirst.action) $($cbSecond.action) $cbUnit)" ($cbFirst.action -eq 'created' -and $cbFirst.id -ne $cbHand -and $cbSecond.id -eq $cbFirst.id -and $cbSecond.action -eq 'appended' -and (pwsh @np $cbD tracker view $cbHand | ConvertFrom-Json).description -eq 'hand scope' -and $cbUnit -eq 'FalseTrueTrue')
Remove-Item Env:KIT_TRACKER_TYPE
# K105: every Kd / $k use sits above Remove-TestKit (it deletes Kd: redir.html had no folder)
$kbLines = [IO.File]::ReadAllLines($PSCommandPath); $kbRm = [array]::FindLastIndex($kbLines, [Predicate[string]] { param($l) $l -match '^Remove-TestKit \$k' })
$kbLate = @($kbLines[($kbRm + 1)..($kbLines.Count - 1)] | Where-Object { $_ -match '\(Kd\)|\$k\b' -and $_ -notmatch '^\s*#|kbLines' })
Expect "kitbag area: nothing uses Kd or `$k after Remove-TestKit ($($kbLate.Count))" ($kbRm -gt 0 -and -not $kbLate.Count)
# document engine (kitbag_docs.py): tests/docs-vectors.json (conditions, placeholders, block types md / html, detail, relevance, merge, validation,
# schema, test strategies); doc check: every formats/<kind>.json fixture renders to its goldens, no empty heading, more detail never drops a block
$docRunPy = @'
import json, sys
sys.path.insert(0, sys.argv[1] + '/skills/bossy'); import kitbag as kb
m, v, bad = kb.plugin('docs'), json.load(open(sys.argv[2], encoding='utf-8')), []
for e, data, want in v['cond']:
    if m.cond(e, data) != want: bad.append(f'cond {e}')
for t, data, want in v['fill']:
    if m.fill(t, data, {'ok': 'Fine'}) != want: bad.append(f'fill {t}')
d = v['def']
for c in v['render']:
    got = m.render('t', c['data'], c['as'], c['detail'], d=c.get('def', d))
    if got != c['want']: bad.append(f'render {c["name"]}: {got!r}')
for c in v['merge']:
    if m.merge_existing('t', c['existing'], c['rendered'], c['origin'], c.get('mode')) != c['want']: bad.append(f'merge {c["name"]}')
for old, new, org, mode, want in v['title']:
    if m.merge_title(old, new, org, mode) != want: bad.append(f'title {mode}')
for c in v['validate']:
    if (got := m.validate(d, c['data'], c['detail'])) != c['want']: bad.append(f'validate {got}')
for c in v['schema']:
    if (got := sorted(f['field'] for f in m.schema(d, c['detail'], c['data']))) != c['want']: bad.append(f'schema {c["detail"]} {got}')
for kind, tgt, text, want in v['code']:   # docs.<kind>.code per family: tracker / human doc none, MR / chat ref, briefs / files block
    got = ' | '.join(kb.code_findings(kind, text, tgt))
    if (want not in got) if want else got: bad.append(f'code {kind}/{tgt}: {got!r}')
if not m.code_check('owner-message', {'destinations': ['chat']}, 'x\n```\ny\n```') or m.code_check('x', {'destinations': ['file']}, '```\ny\n```'): bad.append('code_check')
txt = m.render('t', {'name': 'x'}, 'markdown', 50, d={**d, 'dataMarker': True})
if m.read_doc(txt) != {'name': 'x'}: bad.append('read_doc')
for c in v['testplan']:
    pl = m.test_plan(c['data'], c['strategy'], c['detail'])
    if [x['type'] for x in pl['checks']] != c['types'] or [x['target'] for x in pl['checks']] != c['targets'] or len(pl['skipped']) != c['skipped'] or not all(pl['coverage'].values()) and c['strategy'] != 'regression':
        bad.append(f'testplan {c["name"]}: {pl}')
print('docs:' + ' / '.join(bad))
print('check:' + ' / '.join(m.check_defs(sys.argv[1])))
'@
$docRunFile = Join-Path (Kd) 'docvec.py'; Set-Content $docRunFile $docRunPy; $docRun = @(& $py -X utf8 $docRunFile $src (Join-Path $PSScriptRoot 'docs-vectors.json') 2>&1 | ForEach-Object { "$_" })
Expect "doc engine: every vector ($($docRun -match '^docs:'))" ($docRun -contains 'docs:')
Expect "doc check: definitions, fixtures, goldens ($($docRun -match '^check:'))" ($docRun -contains 'check:')
Remove-TestKit $k
$hk = -join @('.githooks/pre-commit', '.githooks/post-merge' | ForEach-Object { [IO.File]::ReadAllText((Join-Path $src $_)) }) + [IO.File]::ReadAllText((Join-Path $src 'skills/bossy/adapters/kit-admin.ps1')) + [IO.File]::ReadAllText((Join-Path $src 'settings.json'))
Expect 'hooks and health no longer build the kit map or README graph (flow --html is on demand; the impact gate only names flow --impact)' ($hk -notmatch 'kitbag(\.py)?"? flow(?! --impact)|flow --readme|"-Flow"' -and -not (Test-Path (Join-Path $src '.github/workflows/pages.yml')))
$szd = Join-Path ([IO.Path]::GetTempPath()) "kit-sz-$PID"; New-Item -ItemType Directory -Force $szd | Out-Null; $szb = "# t`n`n## A`nx`n`n## Configuration`n" + ('word ' * 400) + "`n"
$szc = 'docs/reference/configuration.md'; New-Item -ItemType Directory -Force (Join-Path $szd 'docs/reference') | Out-Null
[IO.File]::WriteAllText((Join-Path $szd $szc), $szb + "`n## Z`ny`n"); $sz1 = KtPy "print(k.size_tokens(r'$szd', '$szc'))"
[IO.File]::WriteAllText((Join-Path $szd $szc), $szb); $sz2 = KtPy "print(k.size_tokens(r'$szd', '$szc'), k.budget_type('$szc'), k.CONF_DOC == '$szc')"
Remove-Item $szd -Recurse -Force; Expect "size_tokens: the Configuration table of docs/reference/configuration.md is not counted, mid-file or last; budget type doc ($sz1 $sz2)" ([int]$sz1 -lt 20 -and $sz2 -match '^\d{1,2} doc True$')
$cpNoAgent = @(Get-ChildItem "$src/agents/*.md", "$src/skills/*/SKILL.md", "$src/workflows/*.js" | Select-String -Pattern '(crafty\.ps1|\$D) checkpoint (?!-Agent )' | ForEach-Object { "$($_.Filename):$($_.LineNumber)" })
Expect "every documented checkpoint call names -Agent (crafty.ps1 exits 2 without it): $($cpNoAgent -join ', ')" (-not $cpNoAgent.Count)
Complete-Tests
