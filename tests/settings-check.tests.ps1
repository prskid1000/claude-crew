#Requires -Version 7
<#
tests/settings-check.tests.ps1: the settings audit (2026-12-02): every reader goes through the layers (video.py, ctx_hook.mjs),
kitbag.py settings check (SET-LAYER, SET-MISSPELT, SET-UNDECLARED, explain on an unknown key), launch -Check writes a live
models.override into run args, budget rows per local model (served context, CONTEXT MISMATCH), every over-long sentence reported.
Usage: pwsh -NoProfile -File <kit>/tests/settings-check.tests.ps1 (or tests/kit-tests.ps1 -Area settings-check).
Exit codes: 0 pass · 1 a check failed.
#>
. (Join-Path $PSScriptRoot 'harness.ps1')
$TestKitFiles = @('skills/bossy/ctx_hook.mjs', 'skills/pokey/video.py')
$k = New-TestKit setcheck; $scO = Join-Path $k 'skills/bossy/bossy.ps1'; $scKb = Join-Path $k 'skills/bossy/kitbag.py'
$env:KIT_ORG_DIR = $null; $env:KIT_MEDIA_CONFIG = $null
$scMachine = "$k/skills/crafty/kit.local.json"; $scPersonal = "$k/skills/crafty/kit.personal.local.json"

# S1: a value only in the personal layer reaches video.py (media) and ctx_hook.mjs (budget.window); both read kit.local.json alone before
& $J @{ gitHost = 'git.test' } $scMachine
& $J @{ media = @{ stt = @{ model = 'p-model' } }; budget = @{ window = 10000 } } $scPersonal
$scPy = Join-Path (Kd) 'sc-video.py'
"import sys; sys.path.insert(0, sys.argv[1]); import video; print(video.CFG['stt']['model'] + '|' + video.CFG['vidy']['model'])" | Set-Content $scPy
$scV = "$(& $py -X utf8 $scPy (Join-Path $k 'skills/pokey') 2>&1)".Trim()
Expect "S1 video.py: media.stt.model set only in the personal layer is in CFG, defaults kept ($scV)" ($scV -eq 'p-model|sonnet')
$scTf = Join-Path (Kd) 'sc-sess.jsonl'; '{"type":"assistant","message":{"usage":{"input_tokens":50000,"output_tokens":10}}}' | Set-Content $scTf
$scHook = (@{ transcript_path = $scTf } | ConvertTo-Json -Compress | node (Join-Path $k 'skills/bossy/ctx_hook.mjs')) -join ''
Expect "S1 ctx_hook.mjs: budget.window 10000 from the personal layer -> a 50k context gets its CONTEXT-CHECK ($($scHook.Length) chars)" ($scHook -match 'CONTEXT-CHECK: context 50k')

# the lint: one fixture per rule in the test kit (a git repo: the check reads tracked files)
New-Item -ItemType Directory -Force "$k/skills/extra" | Out-Null
@'
$raw = Get-Content (Join-Path $K 'kit.local.json') -Raw | ConvertFrom-Json
$ok = Join-Path $K 'kit.local.json'   # layer-ok: a writer
$v = Get-KitSetting 'zeta.unknownKey' 1
'@ | Set-Content "$k/skills/extra/bad.ps1"
& $J @{ gitHost = 'git.test'; pool = @{ sise = 3 }; supervise = @{ briefSeconds = 30 } } $scMachine
$scReg = "$k/skills/bossy/steps.registry.json"; Undo-TestKitLink $scReg; [IO.File]::WriteAllText($scReg, ([IO.File]::ReadAllText($scReg) -replace '"undeclared":\s*\d+', '"undeclared": 0'))   # the test kit holds few readers
Save-GitRepo $k init
$scRep = & $py -X utf8 $scKb settings check --json 2>&1 | Out-String; $scRc = $LASTEXITCODE; $scJ = $scRep | ConvertFrom-Json
$scCodes = @($scJ.problems | ForEach-Object { "$($_.code) $($_.where)" })
Expect "settings check SET-LAYER: a file that builds the kit.local.json path is named with its line; a layer-ok line and the resolvers are not ($($scCodes -join ' | '))" (@($scCodes -match '^SET-LAYER ').Count -eq 1 -and $scCodes -contains 'SET-LAYER skills/extra/bad.ps1:1' -and $scRc -eq 1)
Expect 'settings check SET-MISSPELT: pool.sise in the machine layer names pool.size; a known key (supervise.briefSeconds) passes' (@($scJ.problems | Where-Object { $_.code -eq 'SET-MISSPELT' -and $_.where -eq 'machine layer pool.sise' -and $_.problem -match 'nearest: pool\.size' }).Count -eq 1 -and @($scJ.problems | Where-Object code -eq 'SET-MISSPELT').Count -eq 1)
Expect "settings check SET-UNDECLARED: a key read outside the catalog is listed and one over the baseline fails ($($scJ.baseline))" ($scJ.undeclared.'zeta.unknownKey' -eq 'skills/extra/bad.ps1:3' -and @($scJ.problems | Where-Object { $_.code -eq 'SET-UNDECLARED' -and $_.problem -match "baseline $($scJ.baseline)" }).Count -eq 1)
$scEx = & $py -X utf8 $scKb settings explain pool.sizee 2>&1 | Out-String; $scExRc = $LASTEXITCODE; $null = & $py -X utf8 $scKb settings explain pool.size 2>&1; $scOkRc = $LASTEXITCODE
Expect "settings explain: an unknown key exits 2 naming the nearest; a real one exits 0 ($($scEx.Trim()))" ($scExRc -eq 2 -and $scEx -match 'pool\.sizee: not a setting, nearest: pool\.size' -and $scOkRc -eq 0)
Remove-Item "$k/skills/extra" -Recurse -Force; Remove-Item $scPersonal -Force

# S2 + handoff points: launch -Check writes a live override into the args; a local model's own budget row
$scArgs = Join-Path (Kd) 'sc-args.json'; '{"runDir":"C:/runs/G","items":[]}' | Set-Content $scArgs -NoNewline
$scB = Invoke-PsTest sc-budget @'
$null = . $args[0] 6>$null; $env:KIT_TOOL = 'claude'; $env:KIT_NOW = '2026-11-29T23:59+05:30'; $env:KIT_LOCAL_CTX = ''; $env:LLAMA_ARG_CTX_SIZE = ''; $env:OLLAMA_CONTEXT_LENGTH = ''
$__cfg = [pscustomobject]@{ models = [pscustomobject]@{ override = [pscustomobject]@{ model = 'm-all'; until = '2026-11-30T00:00+05:30' } }
  budget = [pscustomobject]@{ models = @([pscustomobject]@{ match = 'moe-35b'; row = 'local-moe' }, [pscustomobject]@{ match = 'dense-27b'; row = 'local-dense' }) } }
"ov1:$(@(Add-KitLaunchOverride $args[1]) -match '^MODEL OVERRIDE m-all')"; "ov2:$(@(Add-KitLaunchOverride $args[1]).Count)"
$sa = Get-Content $args[1] -Raw | ConvertFrom-Json; "tiers:$($sa.config.tiers.fast)/$($sa.config.tiers.balanced)/$($sa.config.tiers.strong)|$($sa.runDir)"
$o = { param($b) "$($b.row)|$($b.budget)|$($b.handoff)" }
"moe:$(& $o (Get-KitBudget -Tool local -Model 'moe-35b-a3b' -Role devy))"; "dense:$(& $o (Get-KitBudget -Tool local -Model 'local/dense-27b' -Role devy))"; "other:$(& $o (Get-KitBudget -Tool local -Model 'tiny-4b'))"
"cloud:$(& $o (Get-KitBudget -Tool claude -Model 'claude-opus-5-5' -Role checky))"
$env:KIT_LOCAL_CTX = '64000'; $bm = Get-KitBudget -Tool local -Model 'moe-35b-a3b'; "served:$(& $o $bm)|$($bm.mismatch -match '^CONTEXT MISMATCH: moe-35b-a3b serves 64000 tokens, budget\.defaults\.local-moe\.tokens says 200000')"
$env:KIT_LOCAL_CTX = '200000'; "same:$([bool](Get-KitBudget -Tool local -Model 'moe-35b-a3b').mismatch)"
'@ @($scO, $scArgs)
Expect "S2 launch -Check: a live models.override is written into the args as config.tiers (other keys kept), once ($($scB[0..2] -join ' '))" ($scB[0] -match '^ov1:MODEL OVERRIDE m-all' -and $scB[1] -eq 'ov2:0' -and $scB[2] -eq 'tiers:m-all/m-all/m-all|C:/runs/G')
Expect "budget: a local model's row by budget.models: MoE 200k -> handoff 160k, dense 64k -> 51.2k, no match -> local ($($scB[3..5] -join ' '))" ($scB[3] -eq 'moe:local-moe|200000|160000' -and $scB[4] -eq 'dense:local-dense|64000|51200' -and $scB[5] -eq 'other:local|32000|25600')
Expect "budget: local rows in budget.models leave the claude rows alone; cloud handoff 400k for any role ($($scB[6]))" ($scB[6] -eq 'cloud:claude-1m|967000|400000')
Expect "budget: the served context (KIT_LOCAL_CTX) wins and a declared row that differs is flagged; an equal one is not ($($scB[7..8] -join ' '))" ($scB[7] -eq 'served:local-moe|64000|51200|True' -and $scB[8] -eq 'same:False')
$scWf = Join-Path $src 'workflows/testy.js'
$scJs = "const tw = []`nawait run({ ..._kl, ...$(Get-Content $scArgs -Raw), items: [_item('W1', '')] }, async (p, o) => { tw.push(o.label + '=' + o.model); return _ok('x') }, _n, _n, null).catch(() => {})`nconsole.log('first:' + tw[0])"
$scFirst = @(Invoke-Js sc-step1 $scJs $scWf) -join ' '
Expect "S2 testy: with those args the first step (before the CONFIG line) runs on the override model ($scFirst)" ($scFirst -match 'first:record-args=m-all')

# finalize -Check faults (2026-12-02): every over-long sentence in one run, not one per run
$scMd = Join-Path (Kd) 'sc-doc.md'; $scLong = (1..30 | ForEach-Object { 'word' }) -join ' '
"setup: none`n`n$scLong one.`n`n$scLong two.`n" | Set-Content $scMd
$scPr = & $py -X utf8 (Join-Path $src 'skills/bossy/kitbag.py') prose --kind testing-ai $scMd 2>&1 | Out-String   # the source kit's templates.md
Expect "prose: two over-long sentences are both reported in one run ($([regex]::Matches($scPr, 'a sentence of 31 words').Count))" ([regex]::Matches($scPr, 'a sentence of 31 words').Count -eq 2)
Remove-TestKit $k
Complete-Tests
