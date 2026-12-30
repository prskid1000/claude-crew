"""workflows/buildy.js: a local-test waiver (noneIds, holdsMerge, ruleWaiver, mergeHeld, fixLoop, waivedBlock), its waits (waitAnswer, the pickup) and mrRefs on stubs (helpers.node_js).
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


# buildy.js waitAnswer: one foreground 1-min slice per call, PENDING returned at once; a failed step is tried twice more, PENDING again; no decision / 3 failures / the slices used up stop it;
# flow 2: one step reruns the slice, its T<epoch> lines tell the minutes gone; takeConfig: ask.waitMinutes minutes
WAIT_JS = r'''
const fs = require('fs'), src = fs.readFileSync(process.argv[2], 'utf8'), seg = (a, b, s = src) => s.slice(s.indexOf(a), s.indexOf(b, s.indexOf(a)))
const cfg = fs.readFileSync(process.argv[3] || process.argv[2], 'utf8'), slices = new Function('stepOf', `let ASK_SLICES; ${seg('ASK_SLICES = Math.ceil', ';', cfg)}; return ASK_SLICES`)(() => 3)
const run = (script, V2 = false) => { const calls = [], q = [...script], runStep = async (c, l, p, o) => { calls.push([c, o]); return q.shift() }
  return new Function('runStep', 'KITP', 'V2', 'unwrap', 'BUD', `${seg('const WAIT_STOP', '\n}\n')}\n}\nreturn [waitAnswer, WAIT_STOP]`)(runStep, { orch: 'python -X utf8 b.py' }, V2, (s) => String(s || ''), {}).concat([calls]) }
const P = { ok: false, output: 'PENDING d' }, F = { ok: false, output: 'No output yet' }, A = { ok: true, output: 'ANSWERED d: B' }, T = (m, s, ok = false) => ({ ok, output: `T${1700000000 + 60 * m}\n${s}\nEXIT=1` })
;(async () => { const o = []
  for (const [s, n] of [[[F, F, A], 5], [[F, F, F, A], 5], [[F, P, F, F, A], 5], [[P, P], 2], [[{ ok: false, output: 'no decision d' }], 5]]) { const [w, stop, calls] = run(s); o.push([await w('d', 'l', n), stop.get('d') || '', calls.length, calls[0][0], calls[0][1]]) }
  for (const [s, n] of [[[T(0, 'T1700001200\nPENDING d'), T(41, 'PENDING d'), A], 40], [[P, P, A], 10], [[T(0, 'PENDING d', true), T(20, 'PENDING e\nANSWERED d: B\nline 2', true)], 40], [[P, P, A], 30]]) { const [w, stop, calls] = run(s, true); o.push([await w('d', 'l', n), stop.get('d') || '', calls.length, calls[0][0], calls[0][1]]) }
  console.log(JSON.stringify([o, slices])) })()
'''


@pytest.mark.parametrize('files', [['buildy.js'], ['_shared/prelude.js', 'buildy/p2-args.js']])   # the built workflow and its parts
@pytest.mark.real
def test_buildy_decide_wait_is_one_foreground_slice_and_retries_a_failed_step(files):
    got, slices = node_js(WAIT_JS, *files)
    assert [(g[0], g[1], g[2]) for g in got] == [('ANSWERED d: B', '', 3), (None, 'wait failed: No output yet', 3), ('ANSWERED d: B', '', 5), (None, 'no answer within the wait', 2), (None, 'no decision record', 1),
                                                (None, 'no answer within the wait', 2), (None, 'no answer within the wait', 1), ('ANSWERED d: B\nline 2', '', 2), (None, 'no answer within the wait', 2)]   # flow 2: 41 minutes gone; no T line: all its runs count; an ok on PENDING is no answer
    assert got[0][3] == 'python -X utf8 b.py decide wait -Id d -MaxMinutes 1' and not got[0][4].get('slow') and 'at once' in got[0][4]['again'] and slices == 3
    assert got[5][3] == 'date +T%s; python -X utf8 b.py decide wait -Id d -MaxMinutes 1.7' and '12 run(s)' in got[5][4]['again'] and '6 run(s)' in got[6][4]['again']   # never past the minutes left


# buildy.js pickup: a parked wait answered meanwhile -> its area continues in outcome.next with the answer, done items and merged MRs
PICKUP_JS = r'''
const src = require('fs').readFileSync(process.argv[2], 'utf8'), seg = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)))
const ls = (x) => [].concat(x || []), cnt = (x) => ls(x).length, uniq = (x) => [...new Set(x)]
globalThis.V2 = false
const run = async (answers, boom) => { const outcome = {}, A0 = { agents: [{ id: 'a' }, { id: 'b' }] }
  const out = [{ id: 'a', report: { mrs: [{ url: 'm1', merged: true }, { url: 'm2' }], done: ['I1', 'I2'], worktrees: ['w'] } }, { id: 'b', budgetStopped: true, report: { mrs: [] } }]
  const PARKED = [{ agent: 'a', kind: 'decision', item: 'I2', id: 'd1' }, { agent: 'b', kind: 'ENV-FIX', item: 'I3', id: 'e1' }]
  const runStep = async (c) => { if (boom) throw new Error('cap'); const id = /-Id (\S+)/.exec(c)[1]; return answers[id] || { ok: false, output: 'PENDING ' + id } }
  const f = new AsyncFunction('A0', 'out', 'PARKED', 'runStep', 'ORCH', 'ls', 'cnt', 'uniq', 'RES', 'BATCH', 'log', 'nextCall', 'outcome', 'ltOf', `${seg('const orig =', 'const held =')}\nreturn outcome`)
  return (await f(A0, out, PARKED, runStep, 'b.py', ls, cnt, uniq, {}, 0, () => {}, (agents, extra) => ({ agents: agents.map((g) => g.id), ...extra }), outcome, () => ({}))).next }
const AsyncFunction = (async () => {}).constructor
;(async () => console.log(JSON.stringify([await run({ d1: { ok: true, output: 'ANSWERED d1: B' } }), await run({}), await run({ d1: { ok: true, output: 'ANSWERED d1: B' } }, true), await run({ e1: { ok: true, output: 'ANSWERED e1: cannot' } })])))()
'''


@pytest.mark.real
def test_buildy_picks_up_a_parked_wait_answered_meanwhile():
    answered, none, thrown, cannot = node_js(PICKUP_JS, 'buildy.js')
    assert answered['agents'] == ['b', 'a'] and answered['mode'] == 'resume'   # b: budget stop (no answer), a: picked up
    ra = answered['resume']['a']
    assert ra['answers'] == ['decision d1 (item I2): ANSWERED d1: B'] and ra['skip'] == [] and ra['done'] == ['I1'] and ra['merged'] == ['m1'] and [m['url'] for m in ra['mrs']] == ['m2']
    assert 'a' not in none['resume'] and 'a' not in thrown['resume'] and cannot['resume']['b']['answers'] == []   # PENDING / a step that threw / an env "cannot": no pickup


MR_HARNESS = r'''
const src = require('fs').readFileSync(process.argv[2], 'utf8'), logs = [], log = (s) => logs.push(s), ls = (x) => [].concat(x || [])
const nu = eval(/^const nu = (.*)$/m.exec(src)[1]), MR_LINK = eval(/^const MR_LINK = (.*)$/m.exec(src)[1]), MR_PAGE = eval(/^const MR_PAGE = (\/.*\/i)/m.exec(src)[1])
const mrRefs = eval(src.slice(src.indexOf('const mrRefs = ') + 15, src.indexOf('\n', src.indexOf('return bad.length ||'))))
const r = mrRefs({ mrs: [{ url: 'https://github.com/origin/f/CU-1-x' }, { url: 'https://gitlab.x/g/web/-/merge_requests/7/' }, { url: 'api!9' }, { url: 'https://gitlab.x/g/web/-/merge_requests/8/diffs' }, { url: 'https://gitlab.x/g/web/merge_requests/9/edit' }] }, 'build:a')
const same = { mrs: [{ url: 'api!1' }] }, uniqMr = eval(/^const uniqMr = (.*?)(\s+\/\/.*)?$/m.exec(src)[1])
const twice = uniqMr([{ url: 'https://gitlab.com/g/svc-api/merge_requests/9920', merged: false }, { url: 'https://gitlab.com/g/svc-api/-/merge_requests/9920', merged: true }, { url: 'g/svc-api!9921' }])
console.log(JSON.stringify({ mrs: r.mrs.map((m) => m.url), noMr: r.noMr, logs, same: mrRefs(same, 'x') === same, twice: twice.map((m) => [nu(m.url), !!m.merged]) }))
'''


@pytest.mark.real
def test_buildy_drops_a_built_branch_url_as_no_mr():
    """mrRefs: a branch URL is no MR (noMr, logged 'no MR yet'); MR URLs are trimmed; an all-valid list comes back as is; uniqMr keys both URL forms."""
    got = node_js(MR_HARNESS, 'buildy.js')
    assert got['mrs'] == ['https://gitlab.x/g/web/-/merge_requests/7/', 'api!9', 'https://gitlab.x/g/web/-/merge_requests/8'] and got['noMr'] == ['https://github.com/origin/f/CU-1-x', 'https://gitlab.x/g/web/merge_requests/9/edit'] and got['same']
    assert 'no MR yet' in got['logs'][0]
    assert got['twice'] == [['svc-api!9920', True], ['svc-api!9921', False]]   # both URL forms: one MR, merged when any copy is
