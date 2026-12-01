#Requires -Version 7
<#
flow-map.tests.ps1: the flow model's loop checks, parse cache and --impact (skills/bossy/kitbag_flow.py); the page itself: kitbag.py ui-check by hand.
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
# the pick's parts (rule-full-near): a JSON line -> its key path (an array of objects adds no key); a verb named as `$Script <verb>`, a python function as name(
J = '{\n "a": {\n  "list": [\n   {\n    "name": 1,\n    "port": 2\n   }\n  ],\n  "x": 1\n },\n "orgTerms": [\n  "t"\n ]\n}'
print('pickparts=' + str(flow.json_keys(J, [6, 9, 12]) == {'a.list.port', 'a.x', 'orgTerms'} and flow.part_hit(['crafty.ps1 check', 'cmd'], "$D = 'crafty.ps1'; & $D check -Dir x")
      and not flow.part_hit(['crafty.ps1 check', 'cmd'], 'check the crafty.ps1 log') and flow.part_hit(['lint()', 'fn'], 'k.lint(1)') and not flow.part_hit(['lint()', 'fn'], 'kitbag.py lint')))
# a PowerShell '\' is a whole string (no backslash escape): the function ends at its own brace, not past it (a hunk then held by no function)
print('psspan=' + str([s[:2] for s in flow.spans_of(['function A {', "  $q = $p -replace '/', '\\'; if ($q) { 1 }", "  \"a`\"{\"", '}', 'function B { 2 }'], 'ps1')] == [(0, 3), (4, 4)]))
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
Remove-Item $pgOut, ($pgOut -replace '\.html$', '-src.js') -Force -ErrorAction SilentlyContinue
$checks = [ordered]@{}
$checks += [ordered]@{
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
  'the pick: a JSON line maps to its key path (arrays of objects add none); a verb is named as $Script <verb>, a python function as name(' = $res -match 'pickparts=True'
  "a PowerShell '\' string ends no function early: the span closes at its own brace" = $res -match 'psspan=True'
}
$fails = 0
foreach ($c in $checks.GetEnumerator()) { if ($c.Value) { "PASS flow-map: $($c.Key)" } else { "FAIL flow-map: $($c.Key)"; $fails++ } }
exit [int]($fails -gt 0)
