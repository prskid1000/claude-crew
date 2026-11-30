#Requires -Version 7
<#
flow-map.tests.ps1: the flow model's loop checks (skills/bossy/kitbag_flow.py) and the kit-flow page.
Usage: pwsh -NoProfile -File <kit>/tests/flow-map.tests.ps1 [-Kit <kit with skills/bossy/kitbag.py>] (or tests/kit-tests.ps1 -Area flow-map).
Exit codes: 0 pass · 1 a check failed.
#>
param([string]$Kit = (Split-Path $PSScriptRoot))
$py = if (Get-Command python -ErrorAction SilentlyContinue) { 'python' } else { 'python3' }
$fx = @'
import importlib.util, re, sys, types, collections
sys.path.insert(0, sys.argv[1])
import kitbag
spec = importlib.util.spec_from_file_location('kitbag_flow', sys.argv[3])
flow = importlib.util.module_from_spec(spec)
flow.__dict__.update({n: v for n, v in vars(kitbag).items() if not n.startswith('__')})
spec.loader.exec_module(flow)
T = {'fp.ps1': '''function Active { All | Where-Object { $_.status -ne 'left' -and ((Get-Date) - [datetime]$_.beat).TotalMinutes -lt $staleMin } }
function Hint { "== heartbeat: arm ONE: CronCreate (cron */10 * * * *), prompt: run supervise and retry when stale" }
function Keep($x, $rm) { $x.m = @(@($x.m) | Where-Object { $p = "$_" -split '>', 2; $p[0] -notin $rm }) }
function Label { $v = if ($Matches[1]) { ' (independent re-test)' } else { '' }; $v }
function Bounded { for ($i = 0; $i -lt 3; $i++) { Start-Sleep 1 }; foreach ($x in @(1, 2)) { $x }; while ((Get-Date) -lt $end) { Start-Sleep 5 } }
''', 'fp.py': 'def tools():\n    print("kitbag tools: a Character block stale or missing; retry later")\n',
     'fp.mjs': 'export function login(page, L) {\n  if (!page.url().includes(L.path)) {   // logged in as someone else: clear and retry\n    return 1\n  }\n}\n',
     'real.ps1': 'function Poll($f) {\n  while ($true) { Start-Sleep 5; if (Test-Path $f) { break } }\n}\n',
     'real.mjs': 'export async function waitDone(poll) {\n  let done = false\n  while (!done) { done = await poll() }\n}\n',
     'marked.ps1': 'function Watch($f) {\n  while ($true) { Start-Sleep 5 }   # flow: unbounded on purpose - watch until Ctrl+C\n}\n'}
M = {'agents/a.md': '---\nname: a\n---\n# a\n1. Spawn the `b` agent for each review.\n','agents/b.md': '---\nname: b\n---\n# b\n1. Report to `a`.\n',
     'workflows/w.js': "export async function run(agent) {\n  await agent({ agentType: 'a', prompt: 'go' })\n  await agent({ agentType: 'b', prompt: 'go' })\n}\n",
     'skills/bossy/SKILL.md': '# bossy\n## Steps\n1. Spawn the `a` agent.\n'}   # the page fixture: agent-agent, workflow-agent and skill-agent links
k = types.SimpleNamespace(files=list(T) + list(M), texts={**T, **M}, dir=sys.argv[2], skills=['bossy'], agents={'a': 'agents/a.md', 'b': 'agents/b.md'}, workflows={'w': 'workflows/w.js'})
d = flow.model(k, [])
flow.write(sys.argv[4], dict(d, home='https://example.org/kit', readme='https://example.org/kit#readme'), {})   # the page, for kitbag.py ui-check and the behaviour check
c = collections.Counter(m.group(0) for i in d['issues'] for m in [re.search(r'(fp|real|marked)\.\w+', i['text'])] if m)
print(' '.join(f'{f}={c.get(f, 0)}' for f in T), 'deliberate=' + str(sum(1 for i in d['deliberate'] if 'marked.ps1' in i['text'])))
V = {'tool.py': "def cmd_lint(a):\n    pass\n\nCOMMANDS = {'lint': cmd_lint, 'audit': cmd_lint}\nFORMATS = {'json': cmd_lint}\n",
     'a.ps1': "function Invoke-Board { }\nswitch ($__verb) {\n  'board' {\n    if ($x) { Invoke-KitVerb Invoke-Board $r }\n  }\n"
       "  'two' { switch ($m) { 'x' {1}  default {2} } }\n  'deploy' { $null = Assert-KitExtra Invoke-Deploy 'a.ps1 deploy' 'deploys'; Invoke-KitVerb Invoke-Deploy $r }\n"
       "  { $_ -in 'deployed', 'annotate' } {\n    Invoke-KitVerb $fn $r\n  }\n  default { exit 2 }\n}\n",
     'doc.md': '# d\n- `tool.py lint`, `tool.py audit scan`, `a.ps1 board`, `a.ps1 deploy request`, `a.ps1 annotate`, `a.ps1 nope`, `tool.py json`\n'}
k = types.SimpleNamespace(files=list(V), texts=V, dir=sys.argv[2], skills=[], agents={}, workflows={})
print('verbs=' + ','.join(sorted(i['text'].split(':')[0] for i in flow.model(k, [])['issues'] if i['code'] == 'UNRESOLVED')))
R = {'skills/sk/SKILL.md': '# sk\n## Steps\n1. Run it.\n', 'skills/sk/lead.md': '# lead\n- L1. Select.\n- L2. Launch.\n',
     'doc.md': '# d\n- sk step L1 first, then sk step L9\n'}   # a step split out of SKILL.md into a reference of the same skill resolves
k = types.SimpleNamespace(files=list(R), texts=R, dir=sys.argv[2], skills=['sk'], agents={}, workflows={})
print('refsteps=' + ','.join(sorted(i['text'].split(':')[0] for i in flow.model(k, [])['issues'] if i['code'] == 'UNRESOLVED')))
tool ="function Invoke-Go { Set-Content run.json '{}' }\nswitch ($__verb) {\n  'go' { Invoke-KitVerb Invoke-Go $r }\n  default { exit 2 }\n}\n"
runread = "& pwsh tool.ps1 go\n$j = Get-Content run.json | ConvertFrom-Json\n"
for name, S in [('tests', {'tool.ps1': tool, 'tests/t.tests.ps1': runread}), ('driver', {'tool.ps1': tool, 'driver.ps1': runread}),
                ('doc', {'tool.ps1': tool, 'doc.md': '# d\n## Steps\n1. Run `tool.ps1 go`, then read run.json.\n'}),
                ('rmw', {'rmw.ps1': "$j = Get-Content run.json\n" + '#' * 100 + "\nSet-Content run.json $j\n"})]:   # a script is a loop; a test, a doc, a read-modify-write never
    k = types.SimpleNamespace(files=list(S), texts=S, dir=sys.argv[2], skills=[], agents={}, workflows={})
    print(f'scc-{name}=' + str(sum(1 for c in flow.model(k, [])['cycles'] if c['kind'] == 'scc')))
# flow --impact on a fixture graph: a file's parts, who runs / reads it, what it writes, its test areas (run + named), broken refs, its loop
I = {'tool.ps1': tool, 'driver.ps1': runread, 'tests/t.tests.ps1': runread, 'tests/named.tests.ps1': "# covers tool.ps1 by name\n", 'doc.md': '# d\n## Steps\n1. Run `tool.ps1 go`, then `tool.ps1 gone`.\n'}
di = flow.model(types.SimpleNamespace(files=list(I), texts=I, dir=sys.argv[2], skills=[], agents={}, workflows={}), [])
ia, ib, ic, iz = flow.impact(di, 'tool.ps1', 2, I), flow.impact(di, 'Invoke-Go', 1, I), flow.impact(di, 'run.json', 1, I), flow.impact(di, 'nope-xyz', 2, I)
lab = lambda rows: ','.join(sorted({x['label'] for x in rows}))
print('impact=' + '|'.join([ia['matched'], str(len(ia['seeds'])), str({'driver.ps1', 't.tests.ps1'} <= {x['label'] for x in ia['upstream']}), lab(ia['downstream']), ','.join(ia['areas']), ','.join(b['code'] for b in ia['broken']),
    ','.join(c['kind'] for c in ia['cycles']), ib['matched'], lab(ib['upstream']), lab(ib['downstream']), lab(ic['upstream']), lab(ic['downstream']), str(len(iz['seeds'])), str(flow.print_impact(iz))]))
import hashlib, json, os   # a cache from an older parser (same file text, old key) is dropped, never reused
cp = os.path.join(sys.argv[2], f'kit-flow-cache-{os.getpid()}.json'); S = {'fp.py': T['fp.py']}
with open(cp, 'w') as fh: json.dump({'v': flow.VER, 'files': {'fp.py': {'h': hashlib.sha1(S['fp.py'].encode()).hexdigest(), 'p': {'parts': [], 'refs': []}}}}, fh)
flow.model(types.SimpleNamespace(files=list(S), texts=S, dir=sys.argv[2], skills=[], agents={}, workflows={}), [], cp)
with open(cp) as fh: v = json.load(fh)
os.remove(cp); print('cachekey=' + str(v['v'] == flow.PARSER_KEY != str(flow.VER) and bool(v['files']['fp.py']['p']['parts'])))
kf = types.SimpleNamespace(files=list(S), texts=S, dir=sys.argv[2], skills=[], agents={}, workflows={})   # unchanged parses: no rewrite; write=False: never
flow.model(kf, [], cp); os.utime(cp, ns=(10**15, 10**15)); t0 = os.stat(cp).st_mtime_ns; flow.model(kf, [], cp); same = os.stat(cp).st_mtime_ns == t0; os.remove(cp)
flow.model(kf, [], cp, write=False); print('cachewrite=' + str(same and not os.path.exists(cp)))
pg = cp + '.html'; flow.write_changed(pg, 'x'); os.utime(pg, ns=(10**15, 10**15)); flow.write_changed(pg, 'x'); same = os.stat(pg).st_mtime_ns == 10**15
flow.write_changed(pg, 'y'); print('pagewrite=' + str(same and open(pg).read() == 'y')); os.remove(pg)
import shutil, subprocess   # the page is drawn by the live clone's lint only: a linked worktree or a copy outside git never
lv = cp + '-live'; g = lambda *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *a], capture_output=True)
g('init', '-q', lv); g('-C', lv, 'commit', '-q', '--allow-empty', '-m', 'x'); g('-C', lv, 'worktree', 'add', '-q', '--detach', lv + '-wt')
print('live=' + str(flow.is_live(lv) and not flow.is_live(lv + '-wt') and not flow.is_live(sys.argv[2])))
ws, m0 = [], flow.model; flow.model = lambda k, p, c=None, write=True: ws.append(write) or {}; os.environ.pop('KIT_FLOW_CACHE_RO', None)   # K48: only the live clone writes the parse cache
for d in (lv, lv + '-wt'): flow.page_data(types.SimpleNamespace(files=[], texts={}, dir=d), [])
flow.model = m0; print('cachelive=' + str(ws == [True, False]))
rd, r0 = [], flow.render; flow.render = lambda *a, **kw: rd.append('page')   # no --html: no page (usage, exit 2); --html: one page
flow.is_kit = lambda d: d == lv; r1 = flow.cmd_flow([lv]); flow.cmd_flow(['--html', '--out', cp + '.html', lv]); flow.cmd_flow([lv, '--html', cp + '.html']); flow.cmd_flow(['--html', cp + '.htm', lv]); flow.render = r0
print('htmlonly=' + str(r1 == 2 and rd == ['page', 'page', 'page'] and not hasattr(flow, 'write_readme') and kitbag.load_plugins() is None and kitbag.check_args('flow', ['--html', 'x.html']) is None and kitbag.check_args('flow', ['--html']) is None))
g('-C', lv, 'worktree', 'remove', '--force', lv + '-wt'); shutil.rmtree(lv, ignore_errors=True)
'@
$f = Join-Path ([IO.Path]::GetTempPath()) "kit-flow-fixture-$PID.py"; Set-Content $f $fx -Encoding utf8
$pgOut = Join-Path ([IO.Path]::GetTempPath()) "kit-flow-ui-$PID.html"
$res = "$(& $py -X utf8 $f (Join-Path $Kit 'skills/bossy') ([IO.Path]::GetTempPath()) (Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/kitbag_flow.py') $pgOut 2>&1)"
Remove-Item $f -Force
# the page: no clipped label, no node or label off-screen or overlapping (window.uiBoxes) at 1366 / 900 / 390, light + dark,
# as loaded, with each side tab open (key included) and in the Detail and Everything views
$uiRt = Join-Path ([IO.Path]::GetTempPath()) "kit-flow-ui-rt-$PID"; Set-Item Env:CLAUDE_RUNTIME $uiRt   # own shots and stamp, never the kit's
$uiKit = @($Kit) | Where-Object { Test-Path (Join-Path $_ 'skills/pokey/node_modules/puppeteer-core') } | Select-Object -First 1   # no node_modules: the page checks skip
$kb = { param($w, $c) @(& $py -X utf8 (Join-Path $uiKit 'skills/bossy/kitbag.py') ui-check $pgOut --widths $w --click $c 2>&1); $LASTEXITCODE }   # desktop clicks; a phone taps (its level buttons sit in the menu)
$ui = @(if ($uiKit) { & $kb '1366,900' '.ri[data-t=key];.ri[data-t=issues];.ri[data-t=loops];.ri[data-t=trace];.ri[data-t=code];#lv .b:nth-child(2);#lv .b:nth-child(3);#ix'; & $kb 390 '#vw;#vw,#mn,#lv .b:nth-child(3);.ri[data-t=key];#lst .li' } else { 'SKIP flow-map page check: no puppeteer-core in the kit' })   # @(): a bare string's [-1] is its last letter
# behaviour on the fixture page: what a person and a screen reader meet first (title, intro, buttons, deep links, keys, phone list, contrast)
$bh = @'
import puppeteer from 'puppeteer-core'
import { pathToFileURL } from 'node:url'
const [bm, file] = process.argv.slice(1), { CHROME, QUIET_ARGS } = await import(bm), url = pathToFileURL(file).href, o = {}
const b = await puppeteer.launch({ executablePath: CHROME, headless: true, args: [...QUIET_ARGS, '--disk-cache-size=1'], protocolTimeout: 180000 })   // a loaded machine: Network.enable took over the 30 s default
const open = async (w, hash = '', theme = 'light', c = null) => { c = c || await b.createBrowserContext(); const p = await c.newPage(); await p.setViewport({ width: w, height: 800 }); await p.emulateMediaFeatures([{ name: 'prefers-color-scheme', value: theme }]); await p.goto(url + hash); return p }
const ev = (p, f, ...a) => p.evaluate(f, ...a)
try {
  const p = await open(1366), xy = () => KF.N.map((n) => Math.round(n.x) + ',' + Math.round(n.y)).join(' ')
  Object.assign(o, await ev(p, () => ({ title: document.title, meta: (document.querySelector('meta[name=description]') || {}).content || '', noscript: /README/.test(document.querySelector('noscript').textContent),
    buttons: [...document.querySelectorAll('.b,.ri')].every((e) => /^(BUTTON|INPUT)$/.test(e.tagName)) && !!document.querySelector('.ri[aria-pressed]'),
    canvas: document.querySelector('#c').getAttribute('role') === 'img' && document.querySelector('#c').getAttribute('aria-label').length > 20,
    home: KF.sel && KF.sel.id, hash0: location.hash, intro: !document.querySelector('#intro').hidden, deskList: document.querySelector('#lst').classList.contains('sr') })))
  o.seed = (await ev(p, xy)) === (await ev(await open(1366), xy))
  await p.keyboard.press('Escape'); o.ov = await ev(p, () => [KF.drawnEdges(), KF.ovEdges(), KF.allEdges()])
  await ev(p, () => KF.select(KF.N.find((n) => n.id === 'agents/a.md'))); await p.keyboard.press('ArrowRight'); o.live = await ev(p, () => document.querySelector('#live').textContent)
  await p.keyboard.press('Enter'); o.keyPick = await ev(p, () => KF.sel.id)
  const p2 = await open(1366, '#sel=agents%2Fb.md&level=1'); o.deep = await ev(p2, () => KF.sel.id + '@' + KF.lvl); await ev(p2, () => KF.setLevel(2)); o.hash2 = await ev(p2, () => location.hash)
  await p.click('#ix'); await p.reload(); o.introKept = await ev(p, () => document.querySelector('#intro').hidden)
  const p3 = await open(390); o.phone = await ev(p3, () => { const l = document.querySelector('#lst'), r = l.getBoundingClientRect(); return !l.classList.contains('sr') && r.width > 300 && r.left >= 0 && l.querySelectorAll('button.li').length })
  for (const t of ['light', 'dark']) o['aa-' + t] = await ev(await open(1366, '', t), () => {
    const cs = getComputedStyle(document.documentElement), hex = (k) => cs.getPropertyValue(k).trim(), lum = (h) => { const c = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((x) => x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2] }
    const ratio = (a, z) => { const [x, y] = [lum(hex(a)), lum(hex(z))].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05) }
    return ['--fg', '--mut', '--cm', '--va', '--bad', '--st', '--kw', '--nu', '--lp'].flatMap((k) => ['--bg', '--pn'].map((z) => [k, z, ratio(k, z)])).filter((r) => r[2] < 4.5).map((r) => r.join(' ')).join('; ') || 'ok' })
} finally { await b.close() }
console.log(JSON.stringify(o))
'@
$bo = if ($uiKit) { Push-Location (Join-Path $uiKit 'skills/pokey'); try { $raw = @(& node --input-type=module -e $bh (([uri](Join-Path $uiKit 'skills/pokey/browser.mjs')).AbsoluteUri) $pgOut 2>&1); try { $raw[-1] | ConvertFrom-Json } catch { "$raw" } } finally { Pop-Location } }
Remove-Item Env:CLAUDE_RUNTIME; Remove-Item $pgOut, ($pgOut -replace '\.html$', '-src.js'), $uiRt -Recurse -Force -ErrorAction SilentlyContinue
$pg = Get-Content -Raw (Join-Path (Split-Path $PSScriptRoot) 'skills/bossy/kitbag_flow.py')
$checks = [ordered]@{}
if ($ui[-1] -is [string]) { $ui[-1] } else { $checks["page: no clipped text, every node + label in view, none overlapping (kitbag.py ui-check, 1366 / 900 click 9 states, 390 taps 5, x 2 themes; $(@($ui | Where-Object { "$_" -cmatch 'CLIP|failed' }) -join ' | '))"] = @($ui | Where-Object { $_ -is [int] -and $_ -ne 0 }).Count -eq 0 }
if ($bo -is [string]) { $checks["page behaviour check ran ($bo)"] = $false } elseif ($bo) { $checks += [ordered]@{
  "F1 title, meta description, noscript README link; an intro on the first visit, its dismissal kept ($($bo.title))" = $bo.title -eq 'Claude Crew kit map' -and $bo.meta.Length -gt 40 -and $bo.noscript -and $bo.intro -and $bo.introKept
  "F2 Overview at rest draws only agent-agent / workflow-agent links ($($bo.ov -join ' / ') drawn / ov / all); seeded layout; bossy selected first" = $bo.ov[0] -eq $bo.ov[1] -and $bo.ov[1] -gt 0 -and $bo.ov[2] -gt $bo.ov[1] -and $bo.seed -and $bo.home -eq 'skills/bossy/SKILL.md'
  "F3 controls are buttons, the canvas an img with a label, arrows step neighbours and Enter picks ($($bo.live) -> $($bo.keyPick))" = $bo.buttons -and $bo.canvas -and $bo.live -match ' of \d' -and $bo.keyPick -ne 'agents/a.md'
  "F4 deep links: #sel / level read on load, every change mirrored ($($bo.deep), $($bo.hash0), $($bo.hash2))" = $bo.deep -eq 'agents/b.md@1' -and $bo.hash0 -match 'sel=skills%2Fbossy%2FSKILL\.md' -and $bo.hash2 -match 'level=2'
  "F5 under 640 px the parts list is the default view ($($bo.phone) parts); a desktop keeps it off-screen for keyboards" = $bo.phone -ge 3 -and $bo.deskList
  "F6 text tokens AA (4.5:1) on --bg and --pn, light ($($bo.'aa-light')) and dark ($($bo.'aa-dark'))" = $bo.'aa-light' -eq 'ok' -and $bo.'aa-dark' -eq 'ok' } }
$checks += [ordered]@{
  'F2 / F9 a resting label is one line of 28 chars + ellipsis (whole on hover and in the tooltip); label text never under 11 px' = $pg -match "const oneL = t => \{ t = String\(t\); return t\.length > 28" -and $pg -match 'const full = n === hover' -and $pg -notmatch '(?<![\d.])(10\.5|10|9) \* lw\}px'
  'F7 node glyphs 70% of the node; loop labels and badges on the --lp token, not a literal pink' = $pg -match 'r \* 1\.4, n\.col' -and $pg -notmatch '#db2777'
  'F8 node descriptions ride in the sidecar (KF_DESC), not the page' = $pg -match "window\.KF_DESC=" -and $pg -match "nodes=\[n\[:4\] \+ \[''\] \+ n\[5:\]"
  'F10 kit repo + README links in the code tab and the intro (D.home)' = ([regex]::Matches($pg, 'D\.home')).Count -ge 3 -and $pg -match 'README</a>'
  'legend lists use the kit''s one compact grid (.cg auto-fill via cgrid()), no fixed column counts' = $pg -match '\.cg\{display:grid;[^}]*repeat\(auto-fill,minmax\(min\(100%' -and $pg -notmatch 'repeat\([23],minmax\(0,1fr\)\)' -and ([regex]::Matches($pg, "\+ cgrid\(")).Count -eq 3
  'the fitted layout stays: rebuild never reheats; load, resize (until a pan or zoom) and every view button refit the whole graph' = $pg -notmatch 'heat\(\.15\)' -and $pg -match 'function setLevel\(L\) \{ LVL = L; rebuild\(\); fitView\(\); toHash\(\) \}' -and $pg -match 'if \(auto\) return fitView\(\)'
  'the key docks as a side tab (a bottom sheet on phones), never a panel over the graph' = $pg -match "key: \['key', 'Key'\]" -and $pg -notmatch 'id="leg"'
  "no false loop issues ($res)" = $res -match 'fp\.ps1=0 fp\.py=0 fp\.mjs=0'
  'real unbounded loops flagged once each' = $res -match 'real\.ps1=1 real\.mjs=1'
  'the flow cache key holds the parser hash: an old-parser cache is re-parsed' = $res -match 'cachekey=True'
  'the flow cache is rewritten only when a parse changed; a read-only cache (tests) is never written' = $res -match 'cachewrite=True'
  'only the live clone writes the flow parse cache, a linked worktree''s lint never (K48)' = $res -match 'cachelive=True'
  'the flow page is rewritten only when its bytes change' = $res -match 'pagewrite=True'
  'flow draws the page only with --html [out]; no README writer is left' = $res -match 'htmlonly=True'
  'is_live: the main worktree only, never a linked worktree or a kit copy' = $res -match 'live=True'
  'a loop marked `flow: <reason>` is deliberate, not counted' = $res -match 'marked\.ps1=0' -and $res -match 'deliberate=1'
  'run-then-read is a loop from a script, never from a test file, a doc step or one read-modify-write' = $res -match 'scc-tests=0 scc-driver=1 scc-doc=0 scc-rmw=0'
  'flow --impact (fixture): a file = its parts, upstream runners, downstream writes and readers, test areas run + named, the broken ref, its loop; a name; a state file; no match = exit 1' = $res -match 'impact=file\|4\|True\|driver\.ps1,run\.json,t\.tests\.ps1\|named,t\|UNRESOLVED\|scc\|name\|tool\.ps1,tool\.ps1 go\|run\.json\|Invoke-Go\|driver\.ps1,t\.tests\.ps1\|0\|1'
  'verbs from COMMANDS tables and multi-line switch ($__verb) cases resolve (a nested default does not end the scan); an unknown verb or a non-verb table does not' = $res -match 'verbs=a\.ps1 nope,tool\.py json(\s|$)'
  'a skill step moved from SKILL.md to a reference of the same skill resolves; an unknown one stays UNRESOLVED' = $res -match 'refsteps=sk step L9(\s|$)'
}
$fails = 0
foreach ($c in $checks.GetEnumerator()) { if ($c.Value) { "PASS flow-map: $($c.Key)" } else { "FAIL flow-map: $($c.Key)"; $fails++ } }
exit [int]($fails -gt 0)
