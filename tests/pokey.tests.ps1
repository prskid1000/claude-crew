#Requires -Version 7
<#
pokey.tests.ps1: pokey.ps1 finalize (result rule, knownBug; the rest: pokey-2.tests); browser.mjs (api auth: guard.tests.ps1).
Usage: pwsh -NoProfile -File <kit>/tests/pokey.tests.ps1 (or tests/kit-tests.ps1 -Area pokey).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$k = New-TestKit qa; $Q = Join-Path $k 'skills/pokey/pokey.ps1'; $store = Join-Path $k '.state/tracker-none'
$env:KIT_TRACKER_TYPE = 'none'; $env:KIT_REPORT_TYPE = 'markdown'
$kl ="$k/skills/crafty/kit.local.json"; $klBase = '{"qa":{"newDefectIdRx":"^X\\d","holdCauses":["env-data","phone-only","tool-down","no-mail-sandbox"]}}'; $klBase | Set-Content $kl
function Read-Text($textPath) { Get-Content $textPath -Raw }
function New-TestDir($dirPaths) { New-Item -ItemType Directory -Force $dirPaths | Out-Null }
function New-Run($name, $items) {
  $d = Join-Path (Kd) "runs/$name"; New-TestDir $d
  & $J @{ title = "Run $name"; target = 't'; tracker = @{ list = 'L1'; parent = 'P1' }; items = @($items | ForEach-Object { @{ code = $_.code; title = $_.code; subtasks = @(@{ id = $_.task; name = "Task $($_.task)" }) } }) } "$d/run.json"
  foreach ($it in $items) {
    New-TestDir "$d/$($it.code)"
    & $J @{ code = $it.code; checks = @($it.checks | ForEach-Object { $c = @{ id = $_[0]; subtask_id = $it.task; screen = 's'; result = $_[1]; what_was_done = 'w'; observed = "o $($_[0])"; evidence = @() }; if ($_.Count -gt 2) { $c.defect = $_[2] }; $c }); findings = @(); setup_changes = @(); data_created = @() } "$d/$($it.code)/results.json"
  }
  $d
}
function Fin($d, $c) { Px $Q finalize -RunDir $d -Code $c @args 2>&1 | Out-String }   # $LASTEXITCODE = its exit
function Rec($d, $c) { (Read-Json "$d/$c/finalize.json").subtasks[0] }
function Task($id) { Read-Json (Join-Path $store "$id.json") }
function Bugs { @(Get-ChildItem $store -Filter 'LOCAL-*.json' -ErrorAction SilentlyContinue | ForEach-Object { Read-Text $_.FullName | ConvertFrom-Json } | Where-Object { $_.name -like '`[Bug`]*' }) }
# a task in the tracker-none store
function New-Task($id, $name, $parent = $null, $status = 'open', $desc = '') { & $J @{ id = $id; name = $name; status = $status; parent = $parent; list = 'L1'; assignees = @(); description = $desc; comments = @() } (Join-Path $store "$id.json") }
New-TestDir $store
foreach ($x in @(@('PA', 'Ask A'), @('PQ', '[Feature] Ask Q — q1'), @('TA', 'Task A', 'PA'), @('TQ', 'Task Q', 'PQ'), @('TA2', 'Task A2', 'PA'))) { New-Task @x }
$a = New-Run 'A' @(@{ code = 'A1'; task = 'T1'; checks = @(@('C1', 'PASS'), @('C2', 'NOT_TESTED')) })
$out = Fin $a 'A1'
Expect 'NOT_TESTED -> failedTesting' ((Rec $a 'A1').failedTesting -and -not (Rec $a 'A1').closed -and (Task 'T1').status -eq 'failed testing')
Expect 'the one-line comment names the untested check' (@((Task 'T1').comments | Where-Object { $_.text -match '1 not tested \(C2\)' -and $_.text -notmatch '##' }).Count -eq 1)
Expect 'no task created for untested checks' (-not @(Get-ChildItem $store -Filter 'LOCAL-*.json' -ErrorAction SilentlyContinue).Count)
$lo = New-Run 'LO' @(@{ code = 'L1'; task = 'TL'; checks = @(@('C1', 'PASS'), @('C2', 'NOT_TESTED')) })
$rj = Read-Json "$lo/run.json"; $rj | Add-Member localEnv 'shop'; & $J $rj "$lo/run.json"
$null = Fin $lo 'L1'; $rl = Rec $lo 'L1'
Expect 'local env: NOT_TESTED keeps the task open, not failedTesting' (-not $rl.failedTesting -and -not $rl.closed -and $rl.keptOpen -match 'ENV-FIX' -and (Task 'TL').status -ne 'failed testing')
$b = New-Run 'B' @(@{ code = 'B1'; task = 'T2'; checks = @(@('C1', 'PASS'), @('C2', 'FAIL')) })
$null = Fin $b 'B1'
Expect 'own FAIL -> failedTesting, no [Bug]' ((Rec $b 'B1').failedTesting -and (Rec $b 'B1').fail -eq 1 -and -not (Bugs).Count)
Expect 'the one-line comment names the failed check' (@((Task 'T2').comments | Where-Object { $_.text -match 'checks failed \(C2\)' -and $_.text -notmatch '\*\*Saw' }).Count -eq 1)
$c = New-Run 'C' @(@{ code = 'C1'; task = 'T4'; checks = @(@('C1', 'PASS'), @('C2', 'OUT_OF_SCOPE')) })
$null = Fin $c 'C1'
Expect 'all pass (+ OUT_OF_SCOPE) -> closed' ((Rec $c 'C1').closed -and (Rec $c 'C1').outOfScope -eq 1 -and (Read-Text "$c/C1/report.md") -match 'OUT OF SCOPE 1')
Copy-Item (Join-Path $src 'skills/crafty/templates.md') (Join-Path $k 'skills/crafty/')   # the prose limits
$pl = New-Run 'PL' @(@{ code = 'P1'; task = 'TP'; checks = @(1..3 | ForEach-Object { , @("C$_", 'PASS_WITH_NOTE') }) })
$rj = Read-Json "$pl/P1/results.json"; $rj.checks[0].observed = (1..60 | ForEach-Object { "word$_" }) -join ' '; $rj.checks[1].observed = '(b) pre-existing overlap'; $rj.checks[2] | Add-Member verify 'no'; & $J $rj "$pl/P1/results.json"
$rn = Read-Json "$pl/run.json"; $rn.items[0] | Add-Member -Force notes ((1..60 | ForEach-Object { "runword$_" }) -join ' '); & $J $rn "$pl/run.json"
$po = Fin $pl P1 -Check
Expect "finalize -Check: each prose block line names file + field; run.json notes checked too" ($po -match 'results\.json checks\[C1\]\.observed "word1' -and $po -match 'run\.json items\[P1\]\.notes "runword1')
Expect "finalize -Check: a 60-word observed fails prose; a note needs its (a)-(d) class; never pre-existing" ($LASTEXITCODE -eq 1 -and $po -match 'P1 prose check' -and $po -match 'word' -and $po -match '(?m)P1 note check: .*: C1\r?$' -and $po -match '(?m)P1 pre-existing check: .*: C2\r?$')
$pp = Fin $pl P1; $ppc = $LASTEXITCODE
Expect "finalize publish: over prose limits exits 1 like -Check, nothing published ($ppc)" ($ppc -eq 1 -and $pp -match 'P1 prose check' -and $pp -match 'nothing was published' -and -not (Test-Path "$pl/P1/report.md") -and -not (Test-Path "$pl/P1/finalize.json"))
# 2026-11-26: -FixNames fits a long note
$rj = Read-Json "$pl/P1/results.json"; $rj.checks[0].observed = "(a) $((1..3 | % { ((1..20 | % { "w$_" }) -join ' ') + '.' }) -join ' ') ignored pre-existing."; & $J $rj "$pl/P1/results.json"
$pf = Fin $pl P1 -Check -FixNames; $pfc = (Read-Json "$pl/P1/results.json").checks[0]; $pfn = 'P1-C1_90_full-observed.txt'
Expect 'finalize -FixNames: a long observed fitted; the guards read its full text' ($pf -match 'FIT .* words -> ' -and $pf -match 'pre-existing check: .*C1' -and $pf -notmatch 'P1 (prose|note) check' -and $pfc.observed -match "full text: $pfn\)$" -and (Read-Text "$pl/P1/evidence/$pfn") -match 'w20\. w1 ')
# 2026-12-02 (testy-staging-8): previews of the fitted note and a 150-char log line stay <= 80 chars, so the report passes its own check
$lg = New-Run 'LG' @(@{ code = 'G1'; task = 'TG'; checks = , @('C1', 'PASS') }); New-TestDir "$lg/G1/evidence"
"boot ok`nGET /api/x status=200; took=$('9' * 130) ms" | Set-Content "$lg/G1/evidence/G1-C1_02_server.log"
$rj = Read-Json "$lg/G1/results.json"; $rj.checks[0].observed = "$((1..3 | % { ((1..19 | % { "w$_" }) -join ' ') + ' id=7.' }) -join ' ')"; $rj.checks[0].evidence = @('G1-C1_02_server.log'); & $J $rj "$lg/G1/results.json"
$lgo = Fin $lg G1 -Check -FixNames; $lgc = $LASTEXITCODE; $lgp = Fin $lg G1; $lgr = if (Test-Path "$lg/G1/report.md") { Read-Text "$lg/G1/report.md" } else { $lgp }
Expect "finalize -Check: a fitted long note + a 150-char log line pass the report's own prose check ($lgc)" ($lgc -eq 0 -and $lgo -notmatch 'G1 prose check' -and $lgr -match '`GET /api/x status=200; took=9+…`' -and $lgr -match 'full log\]' -and -not @([regex]::Matches($lgr, '`([^`\n]*)`') | Where-Object { $_.Groups[1].Length -gt 80 }).Count)
# -FixNames: other cases' references rewritten; an old name written again resolves (rename log)
$rn = New-Run 'RN' @(@{ code = 'R1'; task = 'TR'; checks = , @('C1', 'PASS') }); New-TestDir "$rn/R1/shots"
[IO.File]::WriteAllBytes("$rn/R1/shots/shotone.png", [byte[]](1, 2, 3)); $rj = Read-Json "$rn/R1/results.json"; $rj.checks[0].evidence = @('ShotOne.PNG'); $rj.checks[0].what_was_done = 'Opened it, see ShotOne.PNG.'; & $J $rj "$rn/R1/results.json"
$fxo = Fin $rn R1 -Check -FixNames | Out-String; $f1 = Read-Text "$rn/R1/results.json"; $new = @(Get-ChildItem "$rn/R1/shots").Name; $p0 = Test-Path "$rn/R1/finalize.json"
& $J $rj "$rn/R1/results.json"; $null = Fin $rn R1 -Check; $f2c = $LASTEXITCODE
$null = Fin $rn R1 -FixNames; $f3 = Read-Text "$rn/R1/results.json"; $p1 = Test-Path "$rn/R1/finalize.json"
[IO.File]::WriteAllBytes("$rn/R1/shots/two.png", [byte[]](1, 2)); $rj = Read-Json "$rn/R1/results.json"; $rj.checks[0].evidence += 'two.png'; $o0 = $rj.checks[0].observed; $rj.checks[0].observed = "$(1..60)"; & $J $rj "$rn/R1/results.json"
$o1 = Fin $rn R1 -Check | Out-String; $rj = Read-Json "$rn/R1/results.json"; $rj.checks[0].observed = $o0; & $J $rj "$rn/R1/results.json"; $null = Fin $rn R1 -Check -FixNames; $o2c = $LASTEXITCODE
Expect "finalize -Check: prose and off-standard names in one pass, ONE -FixNames run passes ($o2c)" ($o1 -match 'R1 prose check' -and $o1 -match 'two\.png -> R1-C1_' -and $o1 -match '(?m)^  rename them all with: & .*pokey\.ps1. finalize .* -Code R1 -Check -FixNames\r?$' -and $o1 -match 'next: .*ONE run: .*-Check -FixNames' -and $o1 -match 'EXIT=1' -and $o2c -eq 0)
& $J @{ groups = @{ PZ = @{ id = 'BZ'; entries = @(@{ code = 'Z9'; observed = "$(1..400)" }) } } } "$rn/bugs.json"
$rjRun = Read-Text "$rn/run.json"; $rr = Read-Json "$rn/run.json"; $rr | Add-Member -Force runSettings @{ notes = "$(1..80)" }; & $J $rr "$rn/run.json"
[IO.File]::WriteAllBytes("$rn/R1/shots/X9-a.png", [byte[]](1, 2))
$ow = Fin $rn R1 -Check -FixNames | Out-String; $owc = $LASTEXITCODE; Remove-Item "$rn/bugs.json"; Set-Content "$rn/run.json" $rjRun -NoNewline
Expect "finalize -Check: bugs.json / runSettings.notes = WARN, exit 0; uncited X9- keeps its id ($owc)" ($owc -eq 0 -and $ow -match 'R1 prose WARN' -and (Test-Path "$rn/R1/shots/R1-X9_01_a.png"))
Expect "finalize -FixNames: each rename printed old -> new path; any-case refs renamed, in the text too; an old name after a rewrite resolves; alone it publishes ($new)" ($fxo -match "renamed shots/shotone\.png -> shots/$([regex]::Escape($new))" -and -not $p0 -and $p1 -and $new -match '^R1-C1_' -and $f1 -match "see $([regex]::Escape($new))\." -and $f1 -notmatch '(?i)[" ]shotone\.png' -and $f2c -eq 0 -and $f3 -match [regex]::Escape($new) -and $f3 -notmatch '(?i)[" ]shotone\.png')
$m = New-Run 'M' @(@{ code = 'M1'; task = 'TA'; checks = @(@('C1', 'PASS'), @('X1', 'FAIL')) }, @{ code = 'M2'; task = 'TA2'; checks = , @('C1', 'FAIL', 'new') }, @{ code = 'M3'; task = 'TQ'; checks = , @('X1', 'FAIL') })
$null = Fin $m 'M1'; $null = Fin $m 'M2'; $null = Fin $m 'M3'
$bA = @(Bugs | Where-Object { $_.parent -eq 'PA' }); $bQ = @(Bugs | Where-Object { $_.parent -eq 'PQ' })
$i = $bA[0].id; $tb = Task $i; $tb.name = '[Bug] mine'; & $J $tb "$store/$i.json"; $null = Fin $m 'M2'
Expect 'one [Bug] per ask: <ask, no [Feature]> — <defect> (+N more); a hand rename kept' ($bA.Count -eq 1 -and $bQ.Count -eq 1 -and $bA[0].name -eq '[Bug] Ask A — s (+1 more)' -and $bQ[0].name -eq '[Bug] Ask Q — s' -and (Task $i).name -eq '[Bug] mine')
$bd = (Task $i).description; Expect '[Bug] text: bold label bullet, code, task link' ($bd -match '(?m)^- \*\*Results report:\*\* ' -and $bd -match 'testing \[[^\]]+\]\([^)]+\), package `M1`')
Expect 'a task with only a new defect closes' ((Rec $m 'M1').closed -and (Rec $m 'M2').closed)
New-Task 'PL' 'Ask L'; New-Task 'TL' 'Task L' 'PL'; New-Task 'BL' '[Bug] renamed by hand' 'PL' 'open' "QA run **Run L** on t found`n`n### X1 — s"; $lr = New-Run 'L' @(@{ code = 'L1'; task = 'TL'; checks = , @('X1', 'FAIL') })
& $J @{ groups = @{ PL = @{ id = 'BL'; name = '[Bug] old'; entries = @(@{ code = 'L1'; task = 'TL'; md = "## old`n`n### X1 — s" }) } } } "$lr/bugs.json"; $null = Fin $lr 'L1'; $dl = (Task 'BL').description
Expect 'a running QA run''s legacy [Bug] (renamed, no section marker): its old text replaced, not kept twice' (([regex]::Matches($dl, 'QA run \*\*Run L\*\*')).Count -eq 1 -and ([regex]::Matches($dl, '### X1 ')).Count -eq 1 -and (Task 'BL').name -eq '[Bug] renamed by hand')
$n = New-Run 'N' @(@{ code = 'N1'; task = 'TA2'; checks = , @('X1', 'FAIL') })
$null = Fin $n 'N1'
$na = (Task $i).description
Expect 'a later run joins the open [Bug] of the ask as its own section, name and the earlier section kept' (@(Bugs | Where-Object { $_.parent -eq 'PA' }).Count -eq 1 -and (Task $i).name -eq '[Bug] mine' -and $na.StartsWith($bd) -and $na -match '(?m)^Source: qa-N \[kit:bug:qa-N\]$')
New-Task 'PW' 'Ask W'; New-Task 'TW' 'Task W' 'PW'; New-Task 'BW' '[Bug] Ask W — help links' 'PW' 'open' "Source: watch-s [kit:bug:watch-s]`n`nwatch: plain mode searches the whole index (vector.py:120)"
$wr = New-Run 'W' @(@{ code = 'W1'; task = 'TW'; checks = @(@('X1', 'FAIL'), @('X2', 'FAIL')) }); $rw = Read-Json "$wr/W1/results.json"
$rw.checks[0].observed = 'answer links HM pages; vector.py:120 plain mode'; $rw.checks[1].observed = 'GET https://h.example/api/help/42 gives 500'; & $J $rw "$wr/W1/results.json"
$null = Fin $wr 'W1'; $null = Fin $wr 'W1'; $dw = (Task 'BW').description; $bw = @(Bugs | Where-Object { $_.parent -eq 'PW' })
Expect "finalize: another agent's open [Bug] under the ask gets one section; the known defect is a duplicate line ($($bw.Count))" (-not $bw.Count -and $dw.StartsWith('Source: watch-s') -and ([regex]::Matches($dw, '\[kit:bug:qa-W\]')).Count -eq 1 -and $dw -match '### X2 ' -and $dw -notmatch '### X1 ' -and $dw -match 'Duplicates.*W1 X1 \(`vector\.py:120`\)' -and (Task 'BW').name -eq '[Bug] Ask W — help links' -and (Rec $wr 'W1').closed)
New-Task 'PK' 'Ask K'; New-Task 'TK' 'Task K' 'PK'; New-Task 'KB1' '[Bug] quick create 500' 'PK'; New-Task 'TK2' 'Task K2' 'PK' 'in test'; New-Task 'KBC' '[Bug] done' 'PK' 'closed'
$kr = New-Run 'KR' @(@{ code = 'K1'; task = 'TK'; checks = @(@('C1', 'PASS'), @('X1', 'FAIL')) }, @{ code = 'K2'; task = 'TK2'; checks = @(@('C1', 'FAIL'), @('X1', 'FAIL')) }, @{ code = 'K3'; task = 'TK3'; checks = @(@('C1', 'PASS'), @('X1', 'FAIL'), @('X2', 'FAIL'), @('X3', 'FAIL', 'own')) })
foreach ($kc in 'K1', 'K2', 'K3') { $rj = Read-Json "$kr/$kc/results.json"; $kn = @(if ($kc -eq 'K3') { 'NOPE9', 'KBC', 'KB1' } else { 'KB1' }); for ($ki = 0; $ki -lt $kn.Count; $ki++) { $rj.checks[$ki + 1] | Add-Member knownBug $kn[$ki] }; & $J $rj "$kr/$kc/results.json" }
$ko = Fin $kr 'K1'; $kRec = Rec $kr 'K1'; $kMd = Read-Text "$kr/K1/report.md"
Expect "knownBug: no new defect, the task closes, report FAIL (known: id), no comment on the known task ($($kRec.known))" ($kRec.closed -and $kRec.fail -eq 0 -and $kRec.newDefects -eq 0 -and "$($kRec.known)" -eq 'X1 -> KB1' -and
  -not @(Bugs | Where-Object { $_.parent -eq 'PK' -and $_.id -ne 'KB1' }).Count -and $kMd -match '\| \*\*X1\*\* s \| \*\*FAIL\*\* \(known: \[KB1\]\([^)]*\)\)' -and $kMd -match '\*\*Known defect:\*\* tracked in \[KB1\]' -and -not @((Task 'KB1').comments).Count -and @((Task 'TK').comments | Where-Object { $_.text -match 'Known defects seen again: X1 \(KB1\)' }).Count -eq 1)
$null = Fin $kr 'K2'; $k2 = Rec $kr 'K2'
Expect 'knownBug next to an own FAIL: still failedTesting (own count 1), no [Bug]' ($k2.failedTesting -and $k2.fail -eq 1 -and $k2.newDefects -eq 0 -and -not @(Bugs | Where-Object { $_.parent -eq 'PK' -and $_.id -ne 'KB1' }).Count)
$k3c = Fin $kr 'K3' -Check; $k3cc = $LASTEXITCODE; $k3 = Fin $kr 'K3'
Expect "knownBug refused (unknown id, closed task, with defect own): -Check exits 1 naming each, nothing published ($k3cc)" ($k3cc -eq 1 -and $k3c -match 'K3 known-bug check: X1: knownBug NOPE9 not found in the tracker; X2: knownBug KBC is closed.*; X3: knownBug KB1 with defect own' -and $k3 -match 'nothing was published' -and -not (Test-Path "$kr/K3/finalize.json"))
$null = Fin $c 'C1'
Expect 'a re-run posts no second results comment' (@((Task 'T4').comments | Where-Object { $_.text -match 'Test results' }).Count -eq 1)
$h = New-Run 'H' @(@{ code = 'H1'; task = 'T10'; checks = , @('C1', 'PASS') }, @{ code = 'H2'; task = 'T10'; checks = , @('C2', 'FAIL') })
$null = Fin $h 'H1'; $w = Rec $h 'H1'; $null = Fin $h 'H2'
Expect 'shared task waits for its sibling, then failedTesting' ($w.waitingFor -contains 'H2' -and (Rec $h 'H2').failedTesting)
# run with & after -Check's exit 0: a crashing publish must still exit 1
$rc = Invoke-PsTest 'fin-crash' "pwsh -NoProfile -Command 'exit 0'; & `$args[0] finalize -RunDir `$args[1] -Code NOPE 2>`$null; `"rc=`$LASTEXITCODE`"; & `$args[0] finalize -RunDir `$args[1] -Code H1 | Select-Object -Last 1; `"rc=`$LASTEXITCODE`"" @($Q, $h)
Expect "finalize publish ends EXIT=<its exit>: a crash 1, a publish 0 ($rc)" ("$rc" -match '(?s)EXIT=1.*rc=1.*EXIT=0.*rc=0')
# browser.mjs: mocks, then local fixture servers
$qk = "$k/skills/pokey"
if (Use-BrowserKit) {
  # tab cap: 9 openers -> 8 tabs, the 9th waits; a full browser fails; dead / left holders swept
  $res = NodeT tabs @'
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs'
const { openTab, closeTab, kitPath, sweepAll } = m
let n = 0, max = 0; const tabs = [], K = 'k|t|a'
const mk = () => { const id = 'T' + (++n), p = { url: () => 'https://app/x', close: async () => { tabs.splice(tabs.indexOf(p), 1) },
  createCDPSession: async () => ({ send: async () => ({ targetInfo: { targetId: id } }), detach: async () => {} }) }; return p }
const browser = { pages: async () => [...tabs], newPage: async () => { await new Promise((r) => setTimeout(r, 20)); const p = mk(); tabs.push(p); max = Math.max(max, tabs.length); return p } }
let done = 0; const all = Array.from({ length: 9 }, () => openTab(browser, K, { agent: 'A' }).then((p) => { done++; return p }))
for (let i = 0; i < 100 && done < 8; i++) await new Promise((r) => setTimeout(r, 50))   // 8 open, then the 9th must still wait
await new Promise((r) => setTimeout(r, 300))
console.log('waits:' + (tabs.length === 8 && max === 8 && done === 8))
await closeTab(tabs[0], K); const got = await Promise.all(all)
console.log('ninth:' + (got.every(Boolean) && tabs.length === 8 && max === 8))
const e = await openTab(browser, K, { agent: 'A', waitMs: 1200 }).catch((x) => x.message)
console.log('fails:' + /all 8 tabs of k\|t\|a stayed busy for 1 s/.test(e))
const f = `${kitPath('sessions')}/tabs-k__t__a.json`, reg = JSON.parse(readFileSync(f, 'utf8'))
reg[tabs[1].__tid].pid = 999999; reg[tabs[2].__tid].agent = reg[tabs[3].__tid].agent = 'Z'; reg[tabs[2].__tid].at = reg[tabs[2].__tid].seen = 0; writeFileSync(f, JSON.stringify(reg))   // dead pid: closed at once; left agent: after the grace
mkdirSync(kitPath('board'), { recursive: true }); writeFileSync(`${kitPath('board')}/z.json`, JSON.stringify({ agent: 'Z', status: 'left' }))
const dead = tabs[1], left = tabs[2], grace = tabs[3], t = await openTab(browser, K, { agent: 'A', waitMs: 1200 }).catch(() => null)
console.log('orphans:' + (!!t && !tabs.includes(dead) && !tabs.includes(left) && tabs.includes(grace) && tabs.length === 7))
const S = kitPath('sessions'); writeFileSync(kitPath('browser-ports'), JSON.stringify({ 'k|t|a': 9, 'u__v|t|a': 9 }))
writeFileSync(`${S}/tabs-u____v__t__a.json`, JSON.stringify({ _key: 'u__v|t|a' })); writeFileSync(`${S}/tabs-gone.json`, JSON.stringify({ _key: 'gone' }))
await sweepAll(); console.log('sweep:' + (existsSync(f) && existsSync(`${S}/tabs-u____v__t__a.json`) && !existsSync(`${S}/tabs-gone.json`)))
'@
  Expect-Each $res 'browser.mjs tabs: #' 'waits', 'ninth', 'fails', 'orphans', 'sweep'
  Expect 'browser.mjs: never logs out' ((Read-Text "$qk/browser.mjs") -notmatch '(?i)localStorage\.clear|sessionStorage\.clear|logout|8 \* 3600')
  # owner 2026-12-02 (a monitoring alert fired on agent traffic): a tab's User-Agent names its sender; Playwright contexts the same
  $mkWas = $env:KIT_RUN, $env:CLAUDE_AGENT; $env:KIT_RUN = 'R9'; $env:CLAUDE_AGENT = 'ag9'
  $res = NodeT mark @'
let got = ''; const kc = await import(BM.replace('pokey/browser.mjs', 'crafty/kit-config.mjs')); await kc.markPage({ browser: () => ({ userAgent: async () => 'UA0' }), setUserAgent: async (u) => { got = u } }, m.kitConfig())
const ep = await import(BM.replace('browser.mjs', 'adapters/engine-playwright.mjs'))
const pb = { newContext: async () => ({ newPage: async () => ({ evaluate: async () => 'PW0' }), close: async () => {} }) }
console.log(`mark:${got === 'UA0 kit-test (R9/ag9)'}|${await ep.markedUA(pb) === 'PW0 kit-test (R9/ag9)'}`)
'@
  $env:KIT_RUN, $env:CLAUDE_AGENT = $mkWas
  Expect "browser test mark: a puppeteer tab and a Playwright context send '<UA> kit-test (<run>/<agent>)' ($res)" ("$res" -match 'mark:True\|True')
  # fixture app: form login, relogin (Chrome); firefox without Playwright: its install line
  $null = mkdir -Force "$qk/adapters"; cp "$src/skills/pokey/adapters/engine-playwright.mjs", "$src/skills/pokey/adapters/web-login.mjs" "$qk/adapters"
  $res = NodeT auth ($LoginApp + @'
const [TF, SLOW] = process.argv.slice(2), F = { '#u': '{user}', '#c': '123456' }, steps = [{ goto: '/sso-app' }, { fill: F }, { click: 'button', waitUrl: '/$' }]
writeFileSync(TF, JSON.stringify({ default: 'form', targets: { form: { web, webLogin: { path: '/login', fields: F, submit: 'button' }, users: U },
  sso: { web, webLogin: { type: 'sso-steps', steps }, users: U }, ff: { web, browser: { engine: 'firefox' }, webLogin: {}, users: U } } }))
const { b, home, out } = await login()
await out('engines', async () => /browser\.engine firefox: npm i playwright-core/.test(await b.session({ target: 'ff' }).then(() => '', (e) => e.message)))
process.env.KIT_QA_TARGETS = 'x'; await out('pin', () => b.session({ target: 'form' }).then(() => false, (e) => /QA run's target/.test(e.message))); delete process.env.KIT_QA_TARGETS
// a real headless Chrome only with KIT_TESTS_SLOW (seconds each)
if (SLOW) await out('chrome', async () => { const s = await b.session({ tenant: 'a' }), r = s.key === 'form|a|admin' && await home(s) && posts === 1; gen++; await b.go(s.page, '/'); const r2 = r && await home(s) && posts === 2; await s.done(); await b.killSession(s.port); return r2 })
process.exit(0)
'@) "$qk/targets.local.json" $(if ($env:KIT_TESTS_SLOW) { '1' } else { '' })
  Expect-Each $res 'browser.mjs login: #' (@('engines', 'pin') + @(if ($env:KIT_TESTS_SLOW) { 'chrome' }))
} else { 'SKIP browser.mjs (no puppeteer-core in skills/pokey)' }
Remove-TestKit $k
Complete-Tests
