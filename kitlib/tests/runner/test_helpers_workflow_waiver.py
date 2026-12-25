"""workflows/buildy.js: a local-test waiver (noneIds, holdsMerge, ruleWaiver, mergeHeld, fixLoop, waivedBlock) on stubs (helpers.node_js).
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py --area helpers-workflow-waiver. Exit codes: pytest's."""
import json

import pytest
from helpers import node_js


# ---- workflows/buildy.js: noneIds / holdsMerge / ruleWaiver / mergeHeld run on stubs (the lines between two markers of the bundle)
HARNESS = r'''
const fs = require('fs'), src = fs.readFileSync(process.argv[2], 'utf8')
const a = src.indexOf('// BLOCKED, a FAIL beyond env gaps'), b = src.indexOf("// a fix round's local loop"), d = /^const DEC_ID = .*$/m.exec(src)[0] + '\n' + /^const NO_CODE_KINDS = .*$/m.exec(src)[0]
const cases = JSON.parse(process.argv[3]), res = []
const run = async (c) => {
  const steps = []
  const body = `${d}\nconst A = ${JSON.stringify(c.A || {})}, CFG = ${JSON.stringify(c.CFG || {})}, RUN = 'run-1', ORCH = 'bossy.py', say = () => {}, ls = (x) => [].concat(x || []), nu = (u) => u, repoNames = () => ['svc'], AREA_TASK = {}, fallbackOk = () => false, stepOf = (k, a, d) => (CFG.steps || {})[k] || d, stepOn = (k, a, d) => !['off', 'none', '', 0, false, null, undefined].includes(stepOf(k, a, d))
const runStep = async (cmd) => { steps.push(cmd); const m = /decide (record|check)/.exec(cmd), id = /-Id (\\S+)/.exec(cmd); return { output: m[1] === 'record' ? (WORDS.record || 'REFUSED') : !id ? (WORDS.found ? 'WORD ' + WORDS.found + (WORDS.plain ? ' (proof run-1) |' : ' (waives local; proof run-1) |') + ' question: ' + WORDS.q : 'NO-WORD') : (WORDS.ok.includes(id[1]) && (!(WORDS.ask || []).includes(id[1]) || / -Gate proof /.test(cmd)) ? 'WORD ' + id[1] + (WORDS.plain ? ' (ask a1): "' : ' (waives local; ask a1): "') + (WORDS.idAns || 'A: yes') + '" by owner at t | question: ' + (WORDS.idQ || 'Allow it?') : 'NO-WORD') } }
${src.slice(a, b)}
return mergeHeld(LT, AG, { mrs: [] })`
  const fn = new (Object.getPrototypeOf(async function () {}).constructor)('steps', 'WORDS', 'LT', 'AG', body)
  const held = await fn(steps, c.words, c.lt, { id: 'area-a', kind: 'code', items: 'x', ...c.ag })
  return { held, steps: steps.map((s) => /decide (record|check)( -Id \S+| -Rule \S+| -Gate proof)/.exec(s)[0].replace(/'/g, '')) }
}
;(async () => { for (const c of cases) res.push(await run(c)); console.log(JSON.stringify(res)) })()
'''


NONE = {'status': 'NONE'}


CASES = [   # (case, held, the decide calls in order)
    ({'lt': {**NONE, 'decisionId': 'dec-own-1'}, 'words': {'ok': ['dec-own-1']}}, False, ['decide check -Id dec-own-1']),
    ({'lt': NONE, 'ag': {'localWaiver': 'dec-agent-1'}, 'words': {'ok': ['dec-agent-1']}}, False, ['decide check -Id dec-agent-1']),
    ({'lt': NONE, 'A': {'localWaiver': 'dec-run-1'}, 'words': {'ok': ['dec-run-1']}}, False, ['decide check -Id dec-run-1']),
    ({'lt': NONE, 'CFG': {'localWaiverRule': 'rule-x'}, 'words': {'ok': ['dec-made-1'], 'record': 'RECORDED dec-made-1 (proof area-a)'}}, False,
     ['decide check -Gate proof', 'decide record -Rule rule-x', 'decide check -Id dec-made-1']),
    ({'lt': {**NONE, 'decisionId': 'dec-wrong'}, 'CFG': {'localWaiverRule': 'rule-x'}, 'words': {'ok': ['dec-made-1'], 'record': 'RECORDED dec-made-1 (proof area-a)'}}, False,
     ['decide check -Id dec-wrong', 'decide check -Id dec-wrong', 'decide check -Gate proof', 'decide record -Rule rule-x', 'decide check -Id dec-made-1']),
    # a word decide check does not mark as a waiver never merges untested work, an id's too
    ({'lt': {**NONE, 'decisionId': 'dec-merge-1'}, 'words': {'ok': ['dec-merge-1'], 'plain': 1}}, True,
     ['decide check -Id dec-merge-1', 'decide check -Id dec-merge-1', 'decide check -Gate proof']),
    ({'lt': {**NONE, 'decisionId': 'dec-ask-1'}, 'words': {'ok': ['dec-ask-1'], 'ask': ['dec-ask-1'], 'idQ': 'Waive the local screen check?', 'idAns': 'A: yes, waive'}}, False,
     ['decide check -Id dec-ask-1', 'decide check -Id dec-ask-1']),
    ({'lt': {**NONE, 'decisionId': 'dec-ask-1'}, 'words': {'ok': ['dec-ask-1'], 'ask': ['dec-ask-1'], 'plain': 1, 'idQ': 'Which UI?', 'idAns': 'A: new UI'}}, True,
     ['decide check -Id dec-ask-1', 'decide check -Id dec-ask-1', 'decide check -Gate proof']),
    ({'lt': NONE, 'words': {'ok': []}}, True, ['decide check -Gate proof']),
    # a waiver recorded on the area's task or run, not copied by the devy: found, no rule needed
    ({'lt': NONE, 'words': {'ok': ['dec-found-1'], 'found': 'dec-found-1', 'q': 'Review-only finish: waive the local lane proof?'}}, False,
     ['decide check -Gate proof', 'decide check -Id dec-found-1']),
    # another proof-gate word on the task (a repro gate override) is no local-test waiver
    ({'lt': NONE, 'words': {'ok': ['dec-found-1'], 'found': 'dec-found-1', 'plain': 1, 'q': 'merged with the bug-repro gate overridden'}}, True, ['decide check -Gate proof']),
    ({'lt': NONE, 'CFG': {'localWaiverRule': 'rule-x'}, 'words': {'ok': []}}, True, ['decide check -Gate proof', 'decide record -Rule rule-x']),
    ({'lt': NONE, 'ag': {'kind': 'doc'}, 'words': {'ok': []}}, False, []),
    ({'lt': NONE, 'CFG': {'steps': {'steps.dev.local': 'off'}}, 'words': {'ok': []}}, False, []),   # no local loop asked for
    ({'lt': NONE, 'CFG': {'steps': {'steps.dev.local': 'warn'}}, 'words': {'ok': []}}, False, []),   # warn: as the Python gates
]


@pytest.mark.real
def test_buildy_none_ids_in_turn():
    got = node_js(HARNESS, 'buildy.js', json.dumps([c for c, _, _ in CASES]))
    assert [(g['held'], g['steps']) for g in got] == [(h, s) for _, h, s in CASES]


# fixLoop: a fix round reporting no loop keeps a NONE waiver, else gets one local round; its FAIL holds
FIX_HARNESS = HARNESS.replace("return mergeHeld(LT, AG, { mrs: [] })`",
                              "${/^const keepLocal = .*$/m.exec(src)[0]}\\n${/^const fixLoop = .*$/m.exec(src)[0]}\\n"
                              "return [(await fixLoop(AG, { mrs: [], localTest: LT }, WORDS.fix, 'Fix round')).held, R.length]`").replace(
    "fallbackOk = () => false", "fallbackOk = () => false, V2 = false, ltOf = (r) => r.localTest || {}, releasing = (a, p, fn) => fn(), mergeReports = (x, r2) => ({ ...x, ...r2 }), R = []\n"
    "const localLoop = async (a, r, n) => (n && ltOf(r).status === 'NONE' && await mergeHeld(ltOf(r), a, r) ? (R.push(1), { ...r, localTest: WORDS.round }) : r)")


PASS = {'status': 'PASS'}


FIX_CASES = [   # (review-stage verdict, fix round report, its local round's verdict, (held, local rounds))
    (PASS, {'mrs': [], 'localTest': NONE}, PASS, [False, 1]),
    (PASS, {'mrs': []}, PASS, [False, 0]),
    ({'status': 'FAIL', 'envGap': True}, {'mrs': [], 'localTest': NONE}, PASS, [False, 1]),
    ({**NONE, 'decisionId': 'dec-own-1'}, {'mrs': [], 'localTest': NONE}, PASS, [False, 0]),
    (NONE, {'mrs': [], 'localTest': NONE}, NONE, ['local test NONE after fix round', 1]),
    (PASS, {'mrs': [], 'localTest': {'status': 'FAIL'}}, PASS, ['local test FAIL after fix round', 0]),
]


@pytest.mark.real
def test_buildy_fix_round_keeps_review_verdict():
    cases = [{'lt': lt, 'words': {'ok': ['dec-own-1'], 'fix': fix, 'round': rnd}} for lt, fix, rnd, _ in FIX_CASES]
    assert [g['held'] for g in node_js(FIX_HARNESS, 'buildy.js', json.dumps(cases))] ==[h for _, _, _, h in FIX_CASES]


# waivedBlock: BLOCKED on an answered waiver word = NONE + its id, merge not held
WAIVED_HARNESS = HARNESS.replace("return mergeHeld(LT, AG, { mrs: [] })`",
                                 "const lt = (await waivedBlock(AG, { mrs: [], localTest: LT })).localTest\\nreturn [lt.status, lt.decisionId || '', await mergeHeld(lt, AG, { mrs: [] })]`").replace(
    "fallbackOk = () => false", "fallbackOk = () => false, ltOf = (r) => r.localTest || {}")


BLOCKED = {'status': 'BLOCKED', 'blockedKind': 'decision'}


WQ = {'idQ': 'Waive the local screen check of the hero focus ring, merging on CI and review?', 'idAns': 'A: yes, waive (standing rule rule-local-env)'}


WAIVED_CASES = [   # (localTest, answered ids, answer + question, [status, decisionId, held])
    ({**BLOCKED, 'decisionId': 'dec-waive-local-99', 'blockedReason': 'dec-waive-local-99 answered: waived by rule-local-env'}, ['dec-waive-local-99'], {**WQ, 'ask': ['dec-waive-local-99']}, ['NONE', 'dec-waive-local-99', False]),
    ({**BLOCKED, 'blockedReason': 'dec-waive-local-100 answered: waived by rule-local-env'}, ['dec-waive-local-100'], WQ, ['NONE', 'dec-waive-local-100', False]),
    ({**BLOCKED, 'decisionId': 'dec-open-1', 'blockedReason': 'waits for the owner'}, [], WQ, ['BLOCKED', 'dec-open-1', True]),
    ({**BLOCKED, 'decisionId': 'dec-waive-local-5'}, ['dec-waive-local-5'], {'plain': 1}, ['BLOCKED', 'dec-waive-local-5', True]),   # a yes that waives nothing: loop still owed
    ({'status': 'BLOCKED', 'blockedKind': 'remote', 'decisionId': 'dec-x-1'}, ['dec-x-1'], WQ, ['BLOCKED', 'dec-x-1', True]),
]


@pytest.mark.real
def test_buildy_waived_block_is_none():
    cases = [{'lt': lt, 'words': {'ok': ok, **w}} for lt, ok, w, _ in WAIVED_CASES]
    assert [g['held'] for g in node_js(WAIVED_HARNESS, 'buildy.js', json.dumps(cases))] ==[w for _, _, _, w in WAIVED_CASES]
