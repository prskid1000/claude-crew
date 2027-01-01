"""workflows/buildy.js: a local-test waiver (noneIds, holdsMerge, ruleWaiver, mergeHeld, fixLoop, waivedBlock), its waits (waitAnswer, the pickup) and mrRefs on stubs (helpers.node_js).
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py --area helpers-workflow-waiver. Exit codes: pytest's."""
import json

import pytest
from helpers import node_js
from runner.test_helpers_workflow import RED, RUNS, RUN_DIR, STEP, buildy, built, check, checks, ci, labels_of, merged, need, run_workflow, step   # test_helpers_workflow.py: a change there runs this area too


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
    "fallbackOk = () => false", "fallbackOk = () => false, V2 = false, ltOf = (r) => r.localTest || {}, releasing = (a, p, fn) => fn(), decideLoop = async (a, r) => r, mergeReports = (x, r2) => ({ ...x, ...r2 }), R = []\n"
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
  const f = new AsyncFunction('A0', 'out', 'PARKED', 'runStep', 'ORCH', 'ls', 'cnt', 'uniq', 'RES', 'BATCH', 'log', 'nextCall', 'outcome', 'ltOf', 'KNOWN', 'itemsOf', 'byId', 'debateOn', 'MODE', `${seg('const ENV_DONE =', '\n')}\n${seg('const orig =', 'const held =')}\nreturn outcome`)
  return (await f(A0, out, PARKED, runStep, 'b.py', ls, cnt, uniq, {}, 0, () => {}, (agents, extra) => ({ agents: agents.map((g) => g.id), ...extra }), outcome, () => ({}), {}, () => [], (x) => x, () => false, 'feature')).next }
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


# ---- workflows/buildy.js whole runs: what a death, a late question, a dispute or a rule verdict leaves
@pytest.mark.real
@pytest.mark.parametrize('flow', [1, 2])
def test_buildy_an_answered_item_the_budget_stops_is_built_next_run(flow):
    spent = {'ok': True, 'output': 'devy-a: no lease held\n{"spent": 90}'}
    env = [{'item': 'I-env-1', 'envFixId': 'env-1', 'blockedKind': 'env'}]
    for rep, ids, wait in ((built(1, needsEnvFix=env), ['env-1'], 'envfix:a'), (need('dec-1', 'dec-2'), ['dec-1', 'dec-2'], 'decide:a')):
        said = {'ok': True, 'output': f'ANSWERED {ids[0]}: done'}
        out, labels = buildy({'build:a': rep, wait: said, 'budget': [spent] * 9, f'pickup:{ids[0]}': said, 'pickup:dec-2': {'ok': False, 'output': 'PENDING dec-2'}}, config={'flow': flow}, cap=100)
        got, nxt = out['result'], out['result']['next']['args']
        assert [d['id'] for d in got['deferred']] == [f'I-{i}' for i in ids] and got['budget']['stopped'] and 'resume:a' not in labels and 'ship:a' not in labels, (labels, got['deferred'])
        r = nxt['resume']['a']
        assert nxt['mode'] == 'resume' and r['skip'] == [] and r['done'] == ['T-1'] and len(r['answers']) == 1 and f'ANSWERED {ids[0]}: done' in r['answers'][0], r


@pytest.mark.real
def test_buildy_an_area_whose_agent_dies_stays_in_the_result_and_goes_on_next_run():
    out, labels = buildy({}, areas='ab', without=['build:a', 'deploy-batch', 'learn'])   # a dies in the build, the last steps too: b ships, the result is there
    got = out['result']
    assert [x['id'] for x in got['agents']] == ['a', 'b'] and got['agents'][0]['error'] and got['blocked'][0]['agent'] == 'a' and 'ship:b' in labels, got
    assert [g['id'] for g in got['next']['args']['agents']] == ['a'] and got['next']['args']['resume']['a']['skip'] == [], got['next']
    assert got['deployBatch']['raw'] and got['retroDue'], got
    out, labels = buildy({}, without=['ship:a'])   # dies in the merge: its build is kept, the old test and heads are not
    got = out['result']
    r = got['next']['args']['resume']['a']
    assert got['agents'][0]['report']['mrs'] and got['agents'][0]['error'] and r['skip'] == ['build'] and r['loop']['status'] == 'NONE' and [m.get('head') for m in r['mrs']] == [None], (got['agents'], r)


def mute(label):
    """An agent that returns nothing, asked again too."""
    return {f'{label}{x}': None for x in ('', '@redo', '@redo2')}


def _next_a(*a, **kw):
    out, labels = buildy(*a, **kw)
    got = out['result']
    return got, labels, ((got.get('next') or {}).get('args', {}).get('resume') or {}).get('a') or {}


@pytest.mark.real
def test_buildy_a_death_loses_no_answer_mr_or_open_item():
    blocking = {'findings': [{'mr': 'https://h/a/r/-/merge_requests/1', 'file': 'x', 'line': 1, 'severity': 'blocking', 'problem': 'p', 'fix': 'f'}]}
    said = {'ok': True, 'output': 'ANSWERED dec-1: A'}
    old = {'mode': 'resume', 'resume': {'a': {'skip': [], 'answers': ['ENV-FIX env-1 (item I-1): fixed'], 'done': ['T-0']}}}
    r = _next_a({}, without=['build:a'], **old)[2]   # the answer of the run before waits one more run
    assert r['answers'] == old['resume']['a']['answers'], r
    r = _next_a({'build:a': built(1, deferred=[{'id': 'I-2', 'reason': 'later'}])}, without=['ship:a'], **old)[2]
    assert r['answers'] == old['resume']['a']['answers'] and r['done'] == ['T-0', 'T-1'], r
    got, _, r = _next_a({'build:a': built(1, handoff='h.md')}, without=['handoff:a'])   # the last report counts, not the stage's input
    assert got['agents'][0]['report']['mrs'] and len(r['mrs']) == 1, (got['agents'], r)
    r = _next_a({'review:a': [blocking], 'fix:a': built(1, done=[], deferred=[{'id': 'T-1', 'reason': 'later'}])})[2]   # its second pipeline step dies
    assert r['skip'] == [], r
    for flow in (1, 2):   # its devy dies with the answer in hand: kept, no second look
        got, labels, r = _next_a({'build:a': need('dec-1'), 'decide:a': said}, without=['resume:a'], config={'flow': flow})
        assert len(r['answers']) == 1 and 'dec-1' in r['answers'][0] and r['skip'] == [] and 'pickup:dec-1' not in labels, (flow, r, labels)
        got, labels, r = _next_a({'build:a': need('dec-1'), 'decide:a': said, **mute('resume:a')}, config={'flow': flow})   # it returns nothing: the item stays open
        assert len(r['answers']) == 1 and [d['id'] for d in got['deferred']] == ['I-dec-1'], (flow, r, got['deferred'])
    spent = {'ok': True, 'output': 'devy-a: no lease held\n{"spent": 90}'}   # the budget ends in the build: the open question is in the lists
    got, _, r = _next_a({'build:a': {**need('dec-1'), 'handoff': 'h.md'}, 'handoff:a': [{**need('dec-1'), 'handoff': 'h.md'}] * 9, 'budget': [spent] * 9, 'pickup:dec-1': said}, cap=100)
    assert [d['id'] for d in got['deferred']] == ['I-dec-1'] and len(r['answers']) == 1 and [d['decisionId'] for d in got['decisions']] == ['dec-1'], (got, r)
    r = _next_a({'review:a': [blocking], **mute('fix:a')})[2]   # a fix agent that returns nothing: the area goes on too
    assert r['loop']['status'] == 'NONE' and len(r['mrs']) == 1, r


@pytest.mark.real
def test_buildy_half_done_work_and_a_late_question_are_never_merged_unseen():
    blocking = {'findings': [{'mr': 'https://h/a/r/-/merge_requests/1', 'file': 'x', 'line': 1, 'severity': 'blocking', 'problem': 'p', 'fix': 'f'}]}
    got, labels, r = _next_a({'build:a': built(1, handoff='h.md'), **mute('handoff:a')})   # the builder who takes over gives no report
    assert 'review:a' not in labels and 'ship:a' not in labels and r['skip'] == [] and len(r['mrs']) == 1, (labels, r)
    got, labels, r = _next_a({'build:a': need('dec-1'), 'decide:a': {'ok': True, 'output': 'ANSWERED dec-1: A'}, **mute('resume:a')})
    assert 'ship:a' not in labels and [d['id'] for d in got['deferred']] == ['I-dec-1'] and len(r['answers']) == 1, (labels, got)
    late = {'ci:a': [ci()] * 3, 'review:a': [blocking, {'findings': []}], 'fix:a': need('dec-9')}   # asked in the fix round after the review
    got, labels, _ = _next_a({**late, 'decide:a': {'ok': True, 'output': 'ANSWERED dec-9: A'}, 'resume:a': built(1)})
    assert labels.index('fix:a') < labels.index('decide:a') < labels.index('resume:a') < labels.index('ship:a') and [d['decisionId'] for d in got['decisions']] == ['dec-9'], labels
    got, labels, _ = _next_a({**late, 'decide:a': [{'ok': False, 'output': 'PENDING dec-9'}] * 4, 'pickup:dec-9': {'ok': False, 'output': 'PENDING dec-9'}}, config={'steps': {'_': {'ask.waitMinutes': 2}, 'by': {}}})
    assert [d['decisionId'] for d in got['decisions']] == ['dec-9'] and [d['id'] for d in got['deferred']] == ['I-dec-9'], got


@pytest.mark.real
def test_buildy_the_owners_own_words_on_a_dispute_are_built_and_reviewed():
    raised = {'findings': [{'mr': 'https://h/g/api/-/merge_requests/1', 'file': 'x', 'line': 1, 'severity': 'blocking', 'problem': 'p', 'fix': 'f'}]}
    out, labels = buildy({'ci:a': [ci()] * 3, 'review:a': [raised, {'findings': []}], 'fix:a': [built(1, disputes=[{'finding': 'x:1', 'evidence': 'e'}]), built(1)],
                          'dispute:a': {'answers': [{'finding': 'x:1', 'verdict': 'upheld', 'evidence': 'e2'}]}, 'decide:a': {'ok': True, 'output': 'DECISION dec-7'},
                          'dispute-wait:a': {'ok': True, 'output': 'ANSWERED dec-7: both wrong, use the blue one'}}, config={'steps': {'_': {'steps.dev.debate': 'off'}, 'by': {}}})
    fixes, again = [c['prompt'] for c in out['calls'] if c['label'] == 'fix:a'], step(out, 'review:a', 1)['prompt']
    assert len(fixes) == 2 and 'use the blue one' in fixes[1] and 'use the blue one' in again and 'never raise again' not in again, (labels, again[-600:])
    assert labels.index('dispute-wait:a') < len(labels) - labels[::-1].index('fix:a') - 1 < labels.index('ship:a'), labels


@pytest.mark.real
def test_buildy_an_answer_to_one_finding_never_drops_another_in_the_file():
    one, two = [{'mr': 'https://h/g/api/-/merge_requests/1', 'file': 'x.js', 'severity': 'blocking', 'problem': p, 'fix': 'f'} for p in ('amount rounded twice', 'no tenant check')]
    off = {'steps': {'_': {'steps.dev.debate': 'off'}, 'by': {}}}
    seen, _ = buildy({'review:a': [{'findings': [one, two]}, {'findings': []}], 'fix:a': built(1), 'ci:a': [ci()] * 3}, config=off)
    ids = [ln.split(' ', 3)[3].split(': ')[0] for ln in step(seen, 'fix:a')['prompt'].split('\n') if ln.startswith('- F') and 'x.js' in ln]
    assert len(set(ids)) == 2, ids
    for name, dropped in ((ids[0], 1), ('x.js', 0)):   # the bare file name fits both: it answers none
        out, labels = buildy({'review:a': [{'findings': [one, two]}, {'findings': []}], 'fix:a': built(1, disputes=[{'finding': name, 'evidence': 'e'}]), 'ci:a': [ci()] * 3,
                              'dispute:a': {'answers': [{'finding': name, 'verdict': 'withdrawn', 'evidence': 'e2'}]}}, config=off)
        again = step(out, 'review:a', 1)['prompt'].split('RE-REVIEW')[1].split('Settled in a dispute')[0]
        assert 'no tenant check' in again and ('amount rounded twice' in again) == (not dropped), again
    new = {**two, 'problem': 'the log holds a password'}   # a later round: a new finding in a file whose first one was withdrawn
    out, labels = buildy({'review:a': [{'findings': [one]}, {'findings': [new]}, {'findings': []}], 'fix:a': [built(1, disputes=[{'finding': 'x.js', 'evidence': 'e'}])] + [built(1)] * 2, 'ci:a': [ci()] * 3,
                          'dispute:a': {'answers': [{'finding': 'x.js', 'verdict': 'withdrawn', 'evidence': 'e2'}]}, 'decide:a': {'ok': True, 'output': 'DECISION dec-1'}}, config=off)
    assert labels.count('fix:a') == 2 or 'ship:a' not in labels, labels


@pytest.mark.real
def test_a_failed_last_step_never_costs_the_result():
    calm = {'steps': {'_': {'steps.dev.learn': 'off'}, 'by': {}}}
    out, labels = buildy({}, without=['cleanup', 'deploy-batch', 'learn'], config=calm)
    got = out['result']
    assert got['agents'][0]['report']['mrs'][0]['merged'] and got['deployBatch']['raw'] and got['retroDue'] and any('deploy request failed' in x for x in out['logs']), (got, out['logs'])
    assert 'cleanup' in labels or 'learn' in labels, labels


@pytest.mark.real
def test_buildy_half_done_items_are_built_by_the_next_run():
    spent = {'ok': True, 'output': 'devy-a: no lease held\n{"spent": 90}'}
    two = [{'id': 'a', 'items': 'T-1, T-2, T-3'}]
    late = {'id': 'T-3', 'reason': 'after the summer', 'ownerDecided': True}
    half = built(1, handoff='h.md', deferred=[late])   # T-2 not named
    for rep, kw in (({'build:a': half, 'handoff:a': [half] * 9}, {}), ({'build:a': built(1, deferred=[late]), 'budget': [spent] * 9, 'review:a': {'findings': [RED]}}, {'cap': 100})):
        got, labels, r = _next_a(rep, agents=two, **kw)
        assert 'ship:a' not in labels and r['skip'] == [] and r['done'] == ['T-1'] and [d['id'] for d in r['deferred']] == ['T-3'] and r.get('handoff', '') == rep['build:a'].get('handoff', ''), (labels, r)
        nxt, _ = buildy({'build:a': built(1, done=['T-2'])}, agents=two, mode='resume', resume={'a': r})
        text = step(nxt, 'build:a')['prompt']
        assert 'never redo: T-1' in text and 'put off by the owner, leave them: T-3' in text and ('h.md' in text) == bool(r.get('handoff')), text
    all_done = built(1, done=['T-1', 'T-2'], deferred=[late])
    r = _next_a({'build:a': all_done, 'budget': [spent] * 9, 'review:a': {'findings': [RED]}}, agents=two, cap=100)[2]
    assert r['skip'] == ['build'], r
    nxt = buildy({}, agents=two, mode='resume', resume={'a': r})[0]['result']
    assert nxt['agents'][0]['report']['done'] == ['T-1', 'T-2'] and [d['id'] for d in nxt['deferred']] == ['T-3'], nxt


@pytest.mark.real
def test_buildy_a_merge_stays_merged_when_the_step_after_it_dies():
    step = {'steps': {'_': {'steps.custom': {'merge': {'post': [{'run': 'x'}]}}}, 'by': {}}}
    out, _ = buildy({'ship:a': merged(1)}, without=['custom-merge-post:a'], config=step)
    got = out['result']
    assert 'custom-merge-post:a' in str(got['openFindings']) + str(out) and got['agents'][0]['report']['mrs'][0]['merged'] and not got['agents'][0].get('error') and not got.get('next'), got


@pytest.mark.real
def test_buildy_a_spec_rule_the_reviewer_marks_is_a_finding():
    off = {'steps': {'_': {'steps.dev.debate': 'off'}, 'by': {}}}
    row = lambda state, **k: {'findings': [], 'rules': [{'id': 'S-3', 'state': state, 'where': 'a.ts:4', **k}]}
    for bad in ('missing', 'different'):
        out, labels = buildy({'review:a': [row(bad), row('as-written')], 'fix:a': built(1), 'ci:a': [ci()] * 3}, config=off)
        assert 'rule S-3' in step(out, 'fix:a')['prompt'] and 'a.ts:4' in step(out, 'fix:a')['prompt'] and 'ship:a' in labels, labels
    out, labels = buildy({'review:a': [row('missing')] * 3, 'fix:a': [built(1)] * 2, 'ci:a': [ci()] * 3, 'decide:a': {'ok': True, 'output': 'DECISION dec-1'}}, config=off)
    assert 'ship:a' not in labels, labels   # still missing after the fix rounds
    soft = {'mr': RED['mr'], 'file': 'a.js', 'severity': 'should-fix', 'problem': 'S-3 shows cents', 'fix': 'f'}
    for calm in (row('as-written'), row('different', decision='dec-4'), {**row('different'), 'findings': [soft]}):
        assert 'fix:a' not in buildy({'review:a': calm, 'ci:a': [ci()] * 3}, config=off)[1], calm
    assert 'fix:a' in buildy({'review:a': [{**row('missing'), 'findings': [{**soft, 'problem': 'S-31 and S-3.1 differ'}]}, row('as-written')], 'fix:a': built(1), 'ci:a': [ci()] * 3}, config=off)[1]
    out, labels = buildy({'review:a': [row('different')] * 2, 'fix:a': built(1, disputes=[{'finding': 'rule S-3', 'evidence': 'dec-4'}]), 'ci:a': [ci()] * 3,
                          'dispute:a': {'answers': [{'finding': 'rule S-3', 'verdict': 'withdrawn', 'evidence': 'e2'}]}}, config=off)
    assert labels.count('fix:a') == 1 and 'ship:a' in labels, labels   # settled in a dispute: not raised again


OFF = {'steps': {'_': {'steps.dev.debate': 'off'}, 'by': {}}}
U1 = 'https://h/g/api/-/merge_requests/1'
CI3 = {'ci:a': [ci()] * 4}
DEC7 = {'ok': True, 'output': 'DECISION dec-7'}


def rule(state, i='S-3', **k):
    return {'findings': [], 'rules': [{'id': i, 'state': state, 'where': 'a.ts:4', **k}]}


def disputed(key, verdict='withdrawn'):
    return {'dispute:a': {'answers': [{'finding': key, 'verdict': verdict, 'evidence': 'e2'}]}}


def contest(key):
    return built(1, disputes=[{'finding': key, 'evidence': 'e'}])


def tour(n, item, head):
    return {'url': f'https://h/g/api/-/merge_requests/{n}', 'repo': 'api', 'merged': False, 'head': head, 'items': [item]}


@pytest.mark.real
def test_buildy_no_word_and_no_other_review_clears_a_broken_rule():
    for no in ('none', 'n/a', '-', 'No decision found'):   # says that nothing allows it
        assert 'fix:a' in buildy({**CI3, 'review:a': [rule('missing', decision=no), rule('as-written')], 'fix:a': built(1)}, config=OFF)[1], no
    first, then = need('dec-1'), built(1)
    first['mrs'], then['mrs'] = ([tour(1, 'T-1', 'aaaaaaa1'), tour(2, 'I-dec-1', h)] for h in ('bbbbbbb1', 'bbbbbbb2'))
    early = {**CI3, 'build:a': first, 'decide:a': {'ok': True, 'output': 'ANSWERED dec-1: A'}, 'resume:a': then, 'fix:a': then}
    for a, b, bad in (('as-written', 'different', True), ('missing', 'as-written', False)):   # MR 1 judged in the owner wait, MR 2 after it
        labels = buildy({**early, 'review:a': [rule(a), rule(b), rule('as-written')]}, config=OFF)[1]
        assert ('fix:a' in labels) == bad, (a, b, labels)
    out, labels = buildy({**CI3, 'review:a': [rule('missing'), rule('different'), rule('as-written')], 'fix:a': [contest('rule S-3'), built(1)], 'decide:a': DEC7, **disputed('rule S-3')}, config=OFF)
    assert labels.count('fix:a') == 2 or 'ship:a' not in labels, labels   # settled as missing, then built another way: new
    two = {**CI3, 'review:a': [rule('missing'), rule('different'), rule('different')], 'decide:a': DEC7}
    out, _ = buildy({**two, 'fix:a': [built(1)] * 2}, config=OFF)
    key = next(ln for ln in step(out, 'fix:a', 1)['prompt'].split('\n') if 'rule S-3' in ln).split(f'{U1} ')[1].split(': ')[0]
    out, labels = buildy({**two, 'fix:a': [built(1), contest(key)], **disputed(key)}, config=OFF)
    assert 'decide:a' not in labels and 'ship:a' in labels, (key, labels)   # its second id settled: not raised again


@pytest.mark.real
def test_buildy_the_review_knows_which_items_are_still_open():
    out, _ = buildy({**CI3, 'build:a': built(1, deferred=[{'id': 'T-8', 'reason': 'after the summer'}])}, config=OFF)
    text = step(out, 'review:a')['prompt']
    assert 'open: T-8 (after the summer): a rule only such an item builds gets decision' in text, text
    assert 'Not in these MRs' not in step(buildy({}, config=OFF)[0], 'review:a')['prompt']


@pytest.mark.real
def test_buildy_the_debate_question_is_asked_once_and_never_lost():
    ag = [{'id': 'a', 'items': 'T-1, T-2', 'debate': {'item': 'T-2', 'question': 'which?', 'options': ['x', 'y']}}]
    waits = 'ITEM T-2 WAITS for the owner'
    r = _next_a({'build:a': built(1, handoff='h.md')}, agents=ag, config=OFF)[2]   # its builder reports, then dies unasked
    out, labels = buildy({**CI3, 'build:a': built(1), 'decide:a': DEC7}, agents=ag, mode='resume', resume={'a': r}, config=OFF)
    assert waits in step(out, 'build:a')['prompt'] and 'decide:a' in labels, (r, labels)
    two = [{'id': 'b', 'items': 'T-1'}, *ag]
    out, _ = buildy({}, areas='b', without=['build:b'], agents=two, batch=1, config=OFF)   # a is put off by the batch: a resume run has no entry for it
    nxt = out['result']['next']['args']
    out, _ = buildy({**CI3, 'decide:a': DEC7}, areas='ab', agents=nxt['agents'], mode='resume', resume=nxt['resume'], config=OFF)
    assert 'a' not in nxt['resume'] and waits in step(out, 'build:a')['prompt'], nxt['resume']
    slow = {'steps': {'_': {'steps.dev.debate': 'off', 'ask.waitMinutes': 1}, 'by': {}}}
    no = {'ok': False, 'output': 'PENDING'}
    r = _next_a({**CI3, 'decide:a': [DEC7, no, no], 'pickup:dec-7': {'ok': True, 'output': 'ANSWERED dec-7: A'}}, agents=ag, mode='resume', resume={'a': {'skip': [], 'answers': [], 'debateDue': True}}, config=slow)[2]
    text = step(buildy({**CI3}, agents=ag, mode='resume', resume={'a': r}, config=OFF)[0], 'build:a')['prompt']
    assert waits not in text and 'ANSWERED dec-7: A' in text, text   # answered: not asked again


@pytest.mark.real
def test_buildy_a_death_in_the_fix_rounds_keeps_words_and_findings():
    leak = {'findings': [{'mr': U1, 'file': 'x', 'line': 1, 'severity': 'blocking', 'problem': 'tenant leak', 'fix': 'f'}]}
    own = {**CI3, 'review:a': [leak, {'findings': []}], **disputed('x:1', 'upheld'), 'decide:a': DEC7, 'dispute-wait:a': {'ok': True, 'output': 'ANSWERED dec-7: both wrong, use the blue one'}}
    for gone in ([contest('x:1')], [contest('x:1'), None]):   # the second fix agent dies, or returns nothing
        got, _, r = _next_a({**own, **mute('fix:a'), 'fix:a': gone}, config=OFF)
        assert any('use the blue one' in x for x in r['answers']) and r['skip'] == [], r
    got = _next_a({**CI3, 'review:a': [leak], 'fix:a': built(1)}, config=OFF)[0]   # the re-review dies
    assert [f['problem'] for f in got['openFindings']] == ['tenant leak'] and got['agents'][0]['error'], got['openFindings']
    got = _next_a({**CI3, 'review:a': [leak, {'findings': []}], 'fix:a': built(1)}, without=['ship:a'], config=OFF)[0]   # the merge dies: that finding is fixed
    assert not got['openFindings'] and got['agents'][0]['error'], got['openFindings']
    got = _next_a({**CI3, 'review:a': leak, **mute('migration-review:a')}, agents=[{'id': 'a', 'items': 'T-1', 'migrations': True}], config=OFF)[0]
    assert 'tenant leak' in [f['problem'] for f in got['openFindings']] and len(got['openFindings']) == 2, got['openFindings']
    labels = buildy({**CI3, 'build:a': need('dec-1'), 'decide:a': [{'ok': True, 'output': 'ANSWERED dec-1: A'}] * 3, 'resume:a': [built(1)] * 3, 'review:a': [leak, {'findings': []}], 'fix:a': need('dec-1')}, config=OFF)[1]
    assert labels.count('decide:a') == labels.count('resume:a') == 1, labels   # the fix round names the answered question again


@pytest.mark.real
def test_buildy_a_person_round_keeps_its_report_when_the_next_ask_ends():
    person = {'steps': {'_': {'steps.dev.debate': 'off', 'steps.dev.reviewPerson': 'on', 'ask.waitMinutes': 1}, 'by': {}}}
    got = _next_a({**CI3, 'fix:a': built(2, done=[], deferred=[{'id': 'T-1', 'reason': 'late'}]), 'decide:a': [DEC7, {'ok': True, 'output': 'DECISION dec-8'}],
                   'person-review:a': [{'ok': True, 'output': 'ANSWERED dec-7: B change it'}, {'ok': False, 'output': 'PENDING'}]}, config=person)[0]
    assert len(got['agents'][0]['report']['mrs']) == 2 and [d['id'] for d in got['deferred']] == ['T-1'] and got['blocked'], got


def run_testy(i, replies, *gone):
    args, seen = RUNS[i][:2]
    return run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args}, {k: v for k, v in {**seen, **replies}.items() if k.split(':')[0] not in gone})


@pytest.mark.real
def test_a_death_in_the_handoff_hold_or_follow_up_step_is_never_a_silent_pass():
    env = {'cause': 'env-data', 'env_fix': 's'}
    first = {**checks('F1', check('C1', 'PASS'), check('C2', 'NOT_TESTED', **env)), 'handoff': 'h.md'}
    more = {**checks('F1', check('C2', 'FAIL')), 'handoff': 'h2.md'}
    many = checks('F1', check('C2', 'FAIL'), check('C3', 'NOT_TESTED', **env), check('C4', 'NOT_TESTED', **env))
    out = run_testy(0, {'test:F1': first, 'handoff:F1': [more], 'hold:F1': STEP})   # the next handoff dies (N381): held, with what was found
    said = next(c['prompt'] for c in out['calls'] if c['label'] == 'hold:F1')
    assert [h['code'] for h in out['result']['held']] == ['F1'] and '"C2"' in said and '"FAIL"' in said, out['result']
    out = run_testy(0, {'test:F1': first, 'handoff:F1': [many]}, 'retest')   # the retest dies
    r = out['result']['results'][0]
    assert r['error'] and out['result']['unpublished'] == ['F1'] and '"C2"' in r['patch'] and '"FAIL"' in r['patch'], r
    out = run_testy(1, {}, 'hold')   # held, but the step that says so died: never finalized, its follow-up runs
    r = next(x for x in out['result']['results'] if x['code'] == 'L1')
    assert out['result']['unpublished'] == [] and out['result']['envFixOpen'] == ['L1'] and 'local env' in r['notHeld'] and any(x['code'] == 'L1W' for x in out['result']['results']), out['result']
    assert 'notHeld' not in str(run_testy(1, {})['result'])
    out = run_testy(1, {}, 'add-followups')
    assert any('WARNING follow-ups not added: L1W (' in x for x in out['logs']) and not any('checks: \n' in x + '\n' for x in out['logs']), out['logs']


LEAK_V = {'findings': [{'mr': U1, 'file': 'x', 'line': 1, 'severity': 'blocking', 'problem': 'tenant leak', 'fix': 'f'}]}
NO_FINDING = {'findings': []}
ASKS = [{'id': 'a', 'items': 'T-1, T-2', 'debate': {'item': 'T-2', 'question': 'which?', 'options': ['x', 'y']}}]


def test_buildy_a_second_item_under_one_decision_is_never_lost():
    """Two items wait for one decision: each is built with the answer, or stays open."""
    yes, no = {'ok': True, 'output': 'ANSWERED dec-1: A'}, {'ok': False, 'output': 'PENDING'}
    slow = {'steps': {'_': {'steps.dev.debate': 'off', 'ask.waitMinutes': 1}, 'by': {}}}
    new = built(1, needsDecision=[{'item': 'I-2', 'decisionId': 'dec-1', 'question': 'q'}])   # the fix round finds a second item under the same decision
    base = {**CI3, 'build:a': need('dec-1'), 'resume:a': [built(1)] * 2, 'review:a': [LEAK_V, NO_FINDING], 'pickup:dec-1': no}
    out, labels = buildy({**base, 'decide:a': [yes] * 2, 'fix:a': new}, config=OFF)
    assert labels.count('resume:a') == 2 and 'item I-2' in step(out, 'resume:a', 1)['prompt'], labels
    for fix, left in ((new, ['I-dec-1', 'I-2']), (need('dec-1', done=['I-dec-1']), ['I-dec-1'])):
        got = buildy({**base, 'decide:a': [no] * 6, 'fix:a': fix}, config=slow)[0]['result']
        assert [d['id'] for d in got['deferred']] == left, got['deferred']


def test_buildy_a_dead_code_review_keeps_the_data_findings():
    """The review returned nothing: what datay found is still in openFindings."""
    got = _next_a({**CI3, **mute('review:a'), 'migration-review:a': LEAK_V}, agents=[{'id': 'a', 'items': 'T-1', 'migrations': True}], config=OFF)[0]
    assert 'tenant leak' in [f['problem'] for f in got['openFindings']], got['openFindings']


def test_buildy_an_area_the_batch_puts_off_keeps_its_resume_record():
    """Answers, MRs and done items of an area behind the batch go on to the next run."""
    ag = [{'id': 'b', 'items': 'T-1'}, {'id': 'a', 'items': 'T-1, T-2', 'debate': {'item': 'T-2', 'question': 'which?', 'options': ['x', 'y']}}]
    a = {'skip': [], 'answers': ['decision dec-7 (item T-2): ANSWERED dec-7: A'], 'mrs': [{'url': U1, 'repo': 'api'}]}
    nxt = buildy({}, areas='b', without=['build:b'], agents=ag, batch=1, mode='resume', resume={'a': a, 'b': {'skip': []}}, config=OFF)[0]['result']['next']['args']
    assert nxt['resume']['a'] == a, nxt['resume']


def test_buildy_words_that_name_no_decision_allow_no_missing_rule():
    """Only a decision or an item that waits allows a missing rule."""
    wait = built(1, deferred=[{'id': 'T-8', 'reason': 'after the summer'}])
    for d, bad in (('There is no decision', True), ('there is none', True), ('Not in these MRs, open: T-8 (after the summer)', False), ('dec-7: no fix needed', False)):
        labels = buildy({**CI3, 'build:a': wait, 'review:a': [rule('missing', decision=d), rule('as-written')], 'fix:a': wait}, config=OFF)[1]
        assert ('fix:a' in labels) == bad, (d, labels)


def test_buildy_a_rule_allowed_in_one_mr_is_still_missing_in_the_other():
    v = {'findings': [], 'rules': [rule('missing', decision='dec-7')['rules'][0], rule('missing')['rules'][0]]}   # allowed in one MR, not in the other
    assert 'fix:a' in buildy({**CI3, 'review:a': [v, rule('as-written')], 'fix:a': built(1)}, config=OFF)[1]


def test_buildy_the_owners_words_are_sent_once():
    own = {**CI3, 'review:a': [LEAK_V, NO_FINDING], **disputed('x:1', 'upheld'), 'decide:a': DEC7, 'dispute-wait:a': {'ok': True, 'output': 'ANSWERED dec-7: use the blue one'}}
    assert 'next' not in buildy({**own, 'fix:a': [contest('x:1'), built(1)]}, config=OFF)[0]['result']   # built and reviewed: no second run
    r = _next_a({**own, 'review:a': [LEAK_V], 'fix:a': [contest('x:1'), built(1)]}, config=OFF)[2]
    assert r['answers'] == [], r


def test_buildy_a_finding_of_the_re_review_outlives_a_death():
    second = {'findings': [{**LEAK_V['findings'][0], 'file': 'y', 'problem': 'second'}]}
    got = _next_a({**CI3, 'review:a': [LEAK_V, second], 'fix:a': [built(1)]}, config=OFF)[0]
    assert 'second' in [f['problem'] for f in got['openFindings']], got['openFindings']


def test_buildy_a_dead_review_keeps_the_red_pipeline():
    red = ci(findings=[{**LEAK_V['findings'][0], 'file': 'CI job x', 'problem': 'job red'}])
    got = _next_a({'ci:a': [red], **mute('review:a')}, config=OFF)[0]
    assert 'job red' in [f['problem'] for f in got['openFindings']], got['openFindings']


def test_buildy_a_settled_rule_stays_settled_with_a_new_mr():
    more = built(1)
    more['mrs'] = [tour(1, 'T-1', 'aaaaaaa1'), tour(2, 'T-1', 'bbbbbbb1')]
    labels = buildy({**CI3, 'review:a': [rule('missing'), rule('missing')], 'fix:a': {**more, 'disputes': [{'finding': 'rule S-3', 'evidence': 'e'}]}, **disputed('rule S-3')}, config=OFF)[1]
    assert labels.count('fix:a') == 1 and 'ship:a' in labels, labels   # the fix opened MR 2: the settled rule is still the same one


def test_buildy_an_answered_question_is_not_asked_again():
    r = _next_a({**CI3, 'decide:a': [DEC7, {'ok': True, 'output': 'ANSWERED dec-7: A'}]}, agents=ASKS, config=OFF)[2]   # answered, then its devy dies
    assert 'debateDue' not in r and any('dec-7' in x for x in r['answers']), r


def test_buildy_a_deferred_question_is_not_asked_again():
    r = _next_a({**CI3, 'build:a': built(1, deferred=[{'id': 'T-2', 'reason': 'owner: later', 'ownerDecided': True}], handoff='h.md')}, agents=ASKS, config=OFF)[2]
    assert 'debateDue' not in r, r


def test_buildy_a_question_whose_wait_died_goes_to_the_next_run():
    """The wait step dies after the ask: the next run gets the answer, or asks again."""
    for pick, waits in (({'ok': False, 'output': 'PENDING'}, True), ({'ok': True, 'output': 'ANSWERED dec-7: A'}, False)):
        r = _next_a({**CI3, 'decide:a': [DEC7], 'pickup:dec-7': pick}, agents=ASKS, config=OFF)[2]
        out, labels = buildy({**CI3, 'decide:a': DEC7, 'build:a': built(1, done=['T-1', 'T-2'])}, agents=ASKS, mode='resume', resume={'a': r}, config=OFF)
        text = step(out, 'build:a')['prompt']
        assert ('ITEM T-2 WAITS' in text) == waits and ('ANSWERED dec-7' in text) != waits, (waits, r, labels, 'shipped' if 'ship:a' in labels else '')


def test_buildy_a_should_fix_of_the_last_review_outlives_a_death():
    """The re-review passed with a should-fix, then the follow-ups step died: outcome.followUps still holds it."""
    soft = {'findings': [{**LEAK_V['findings'][0], 'severity': 'should-fix', 'problem': 'soft one'}]}
    out = buildy({**CI3, 'review:a': [LEAK_V, soft], 'fix:a': [built(1)]}, without=['ship:a'], config=OFF)[0]['result']
    assert 'soft one' in [f['problem'] for f in out['followUps']], out['followUps']


def test_an_item_nobody_could_hold_is_named_in_the_result():
    """skipClose and the hold step dies: the outcome names the item, the log does not say 'results saved'."""
    a = {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **RUNS[0][0]}
    a['items'] = [{**a['items'][0], 'skipClose': True}]
    out = run_workflow('testy.js', a, RUNS[0][1])
    line = [x for x in out['logs'] if 'publish left' in x]
    assert out['result']['notHeld'] == ['F1'] and line and not any('results saved' in x for x in line), (out['result'].get('notHeld'), line)


YES, WAITS = {'ok': True, 'output': 'ANSWERED dec-1: A'}, {'ok': False, 'output': 'PENDING'}
SLOW = {'steps': {'_': {'steps.dev.debate': 'off', 'ask.waitMinutes': 1}, 'by': {}}}
TWO = [{'item': i, 'decisionId': 'dec-1', 'question': 'q'} for i in ('I-1', 'I-2')]


def test_buildy_one_answer_for_two_items_outlives_a_death():
    for cfg in (OFF, {**OFF, 'flow': 2}):
        r = _next_a({**CI3, 'build:a': built(1, needsDecision=TWO), 'decide:a': [YES], 'pickup:dec-1': [YES] * 2}, config=cfg)[2]   # answered, then its devy dies
        assert sorted(x[:25] for x in r['answers']) == ['decision dec-1 (item I-1)', 'decision dec-1 (item I-2)'], (cfg, r)


def test_buildy_two_items_under_one_decision_outlive_a_local_round():
    red = built(1, needsDecision=TWO)
    red['localTest'] = {**red['localTest'], 'status': 'FAIL', 'failing': ['x']}
    out = buildy({**CI3, 'build:a': red, 'local:a': built(1), 'decide:a': [YES] * 2, 'resume:a': [built(1)] * 2}, config={**OFF, 'flow': 2})[0]
    text = step(out, 'resume:a')['prompt']
    assert 'item I-1' in text and 'item I-2' in text, text[-600:]


def test_buildy_an_answered_item_named_open_again_is_deferred():
    base = {**CI3, 'build:a': need('dec-1'), 'decide:a': [YES] * 2, 'review:a': [LEAK_V, NO_FINDING]}
    for more, left in (({'resume:a': need('dec-1')}, ['I-dec-1']), ({'resume:a': built(1), 'fix:a': need('dec-1')}, ['I-dec-1']), ({'resume:a': built(1, done=['I-dec-1']), 'fix:a': need('dec-1')}, [])):
        got = buildy({'fix:a': built(1), **base, **more}, config=OFF)[0]['result']
        assert [d['id'] for d in got['deferred']] == left, (left, got['deferred'])


def test_buildy_a_dead_review_keeps_what_the_early_one_found():
    first, then = built(1, needsDecision=[{'item': 'T-2', 'decisionId': 'dec-1', 'question': 'q'}]), built(1)
    first['mrs'], then['mrs'] = ([tour(1, 'T-1', 'aaaaaaa1'), tour(2, 'T-2', h)] for h in ('bbbbbbb1', 'bbbbbbb2'))
    got = _next_a({**CI3, **mute('review:a'), 'review:a': [LEAK_V, None], 'build:a': first, 'decide:a': YES, 'resume:a': then}, config=OFF)[0]
    assert 'tenant leak' in [f['problem'] for f in got['openFindings']], got['openFindings']


def test_buildy_two_areas_wait_for_one_decision():
    """a is answered and its devy dies, b's wait dies: b still gets its own look."""
    q = lambda n: built(n, needsDecision=[{'item': 'T-1', 'decisionId': 'dec-1', 'question': 'q'}], done=[])
    out = buildy({'ci:a': [ci()] * 2, 'ci:b': [ci()] * 2, 'build:a': q(1), 'build:b': q(2), 'decide:a': YES, 'pickup:dec-1': [YES] * 2}, 'ab', config=OFF)[0]
    res = out['result']['next']['args']['resume']
    assert res['a']['answers'] and res['b']['answers'], {k: v['answers'] for k, v in res.items()}


def test_buildy_a_dead_wait_keeps_the_second_item():
    """I-1 is parked, then the wait for I-2 under the same decision dies: both answers go on."""
    r = _next_a({**CI3, 'build:a': built(1, needsDecision=TWO[:1]), 'decide:a': [WAITS], 'review:a': [LEAK_V], 'fix:a': built(1, needsDecision=TWO[1:]), 'pickup:dec-1': [YES] * 2}, config=SLOW)[2]
    assert sorted(x[:25] for x in r['answers']) == ['decision dec-1 (item I-1)', 'decision dec-1 (item I-2)'], r


def test_buildy_an_owners_deferral_keeps_his_words():
    """An item the owner put off keeps his word when the report also names it open."""
    late = {'id': 'I-1', 'reason': 'owner: later', 'ownerDecided': True}
    got = buildy({**CI3, 'build:a': built(1, needsDecision=TWO[:1]), 'decide:a': [WAITS] * 6, 'review:a': [LEAK_V, NO_FINDING], 'fix:a': built(1, needsDecision=TWO[:1], deferred=[late]), 'pickup:dec-1': WAITS}, config=SLOW)[0]['result']
    assert [d['reason'] for d in got['deferred']] == ['owner: later'], got['deferred']


def test_buildy_more_words_that_name_no_decision():
    wait = built(1, deferred=[{'id': 'T-8', 'reason': 'after the summer'}])
    for d, bad in (('without decision', True), ('undecided', True), ('TBD', True), ('nothing allows it', True), ('Decision: none', True), ('I cannot find a decision', True), ('pending', True), ('unclear', True), ('cannot find one', True), ('cannot find anything', True), ('cannot find an owner word', True), ('Decision: pending orders stay editable (dec-7)', False), ('Decision: unknown users are refused, dec-7', False), ('Decision: null is allowed (dec-7)', False), ('Decision: none of the old fields stay (dec-7)', False), ('cannot find a decision (dec-7)', True), ('cannot find a matching decision', True), ('cannot find it in the decisions', True), ('could not find a recorded decision', True), ('could not find any such decision', True), ('Decision: pending (dec-7)', True), ('Decision: none, asked in dec-12', True), ('dec-7: users cannot find the old one, it moved', False), ('owner: users cannot find the old button, so it moved', False), ('Decision none found', True), ('could not find any owner decision', True), ("can't find the decision", True), ('Decision dec-7', False), ('Decision not to validate here, dec-7', False), ('Decision: no retry (dec-7)', False), ('dec-7: users cannot find the old button, it moved', False), ('Not in these MRs, open: T-8.', False)):
        labels = buildy({**CI3, 'build:a': wait, 'review:a': [rule('missing', decision=d), rule('as-written')], 'fix:a': wait}, config=OFF)[1]
        assert ('fix:a' in labels) == bad, (d, labels)


def test_buildy_one_answer_for_two_items_outlives_a_silent_devy():
    """Both answered, then the devy returns nothing: the next run gets both answers."""
    r = _next_a({**CI3, **mute('resume:a'), 'build:a': built(1, needsDecision=TWO), 'decide:a': YES}, config={**OFF, 'flow': 2})[2]
    assert sorted(x[:25] for x in r['answers']) == ['decision dec-1 (item I-1)', 'decision dec-1 (item I-2)'], r


def test_buildy_two_items_wait_for_one_env_fix():
    """A devy hands over with two items that wait for one ENV-FIX: both go on with its answer."""
    half = built(1, handoff='h.md', needsEnvFix=[{'item': i, 'envFixId': 'dec-1', 'problem': 'p'} for i in ('I-1', 'I-2')])
    out = buildy({**CI3, 'build:a': half, 'handoff:a': built(1), 'envfix:a': [{'ok': True, 'output': 'ANSWERED dec-1: done: up'}] * 2, 'envfix-resume:a': [built(1)] * 2}, config=OFF)[0]
    text = step(out, 'envfix-resume:a')['prompt']
    assert 'item I-1' in text and 'item I-2' in text, text[-600:]


def test_buildy_a_second_wait_that_dies_keeps_its_item():
    """I-1 is answered and built, then the wait for I-2 under the same decision dies: I-2 goes on with its answer."""
    r = _next_a({**CI3, 'build:a': built(1, needsDecision=TWO), 'decide:a': [YES], 'resume:a': [built(1, done=['T-1', 'I-1'])], 'pickup:dec-1': [YES] * 2}, config=OFF)[2]
    assert [x[:25] for x in r['answers']] == ['decision dec-1 (item I-2)'], r


def test_buildy_the_first_item_named_again_is_deferred():
    """The devy names I-1 open again, then I-2 under the same decision is built: I-1 is deferred, not dropped."""
    got = buildy({**CI3, 'build:a': built(1, needsDecision=TWO), 'decide:a': [YES] * 2, 'resume:a': [built(1, needsDecision=TWO[:1]), built(1, done=['T-1', 'I-2'])]}, config=OFF)[0]['result']
    assert [d['id'] for d in got['deferred']] == ['I-1'], got['deferred']


def test_buildy_an_item_finished_meanwhile_is_not_asked_again():
    """A later round finished one of two items under one id: only the other one waits."""
    red = built(1, needsDecision=TWO)
    red['localTest'] = {**red['localTest'], 'status': 'FAIL', 'failing': ['x']}
    got = buildy({**CI3, 'build:a': red, 'local:a': built(1, done=['T-1', 'I-1'], needsDecision=TWO[1:]), 'decide:a': [WAITS] * 9, 'pickup:dec-1': WAITS}, config={**SLOW, 'flow': 2})[0]['result']
    assert [d['id'] for d in got['deferred']] == ['I-2'], got['deferred']
    env = [{'item': i, 'envFixId': 'dec-1', 'need': 'p'} for i in ('I-1', 'I-2')]
    got = buildy({**CI3, 'build:a': built(1, handoff='h.md', needsEnvFix=env), 'handoff:a': built(1, done=['T-1', 'I-1'], needsEnvFix=env[1:]), 'envfix:a': [WAITS] * 9, 'pickup:dec-1': [WAITS] * 2}, config=SLOW)[0]['result']
    assert [d['id'] for d in got['deferred']] == ['I-2'], got['deferred']


@pytest.mark.parametrize('said,later,want', [({'findings': [], 'rules': rule('different')['rules']}, [None], 'S-3'), (LEAK_V, [], 'tenant leak')], ids=['rule', 'finding'])
def test_buildy_the_early_review_outlives_the_later_one(said, later, want):
    """A review in the owner's wait found something; the review of the rest returns nothing or dies."""
    first, then = built(1, needsDecision=[{'item': 'T-2', 'decisionId': 'dec-1', 'question': 'q'}]), built(1)
    first['mrs'], then['mrs'] = ([tour(1, 'T-1', 'aaaaaaa1'), tour(2, 'T-2', h)] for h in ('bbbbbbb1', 'bbbbbbb2'))
    got = _next_a({**CI3, **(mute('review:a') if later else {}), 'review:a': [said, *later], 'build:a': first, 'decide:a': YES, 'resume:a': then}, config=OFF)[0]
    assert want in ' '.join(f['problem'] for f in got['openFindings']), got['openFindings']


def test_buildy_one_areas_answer_is_not_the_others():
    """b holds the answer to dec-7; a's own wait and look for it died: a's debate question is still due."""
    ag = [{**ASKS[0], 'id': x} for x in 'ab']
    out = buildy({'ci:a': [ci()] * 2, 'ci:b': [ci()] * 2, 'decide:a': [DEC7], 'decide:b': [DEC7, {'ok': True, 'output': 'ANSWERED dec-7: A'}]}, 'ab', agents=ag, config=OFF)[0]
    res = out['result']['next']['args']['resume']
    assert res['b']['answers'] and not res['a']['answers'] and res['a'].get('debateDue'), res


def test_buildy_an_answered_question_stays_answered_when_another_item_waits():
    """T-2 is answered and built; T-1 then waits under the same decision and its wait dies: T-2 is not asked again."""
    then = built(1, done=['T-2'], needsDecision=[{'item': 'T-1', 'decisionId': 'dec-7', 'question': 'q'}])
    r = _next_a({**CI3, 'decide:a': [DEC7, {'ok': True, 'output': 'ANSWERED dec-7: A'}], 'resume:a': [then]}, agents=ASKS, config=OFF)[2]
    assert 'debateDue' not in r, r


def test_buildy_another_items_answer_leaves_the_question_due():
    """T-2's wait and look die; T-1 is answered under the same decision, its devy dies: T-2's question is still due."""
    first = built(1, needsDecision=[{'item': 'I-1', 'decisionId': 'dec-1', 'question': 'q'}])
    then = built(1, done=['I-1'], needsDecision=[{'item': 'T-1', 'decisionId': 'dec-7', 'question': 'q'}])
    said = [DEC7, YES, *[WAITS] * 3, {'ok': True, 'output': 'ANSWERED dec-7: A'}]
    r = _next_a({**CI3, 'build:a': first, 'decide:a': said, 'resume:a': [then]}, agents=ASKS, config=OFF)[2]
    assert r['debateDue'] and [x[:26] for x in r['answers']] == ['decision dec-7 (item T-1):'], r


@pytest.mark.parametrize('said,on', [('done: seeded', True), ('Fixed', True), ('deferred to Monday', False), ('not now', False), ('cannot: no rights', False)])
def test_buildy_goes_on_only_with_an_env_fix_that_is_done(said, on):
    """N487: an answer that is no fix is the coordinator's again, in the wait and in the last look."""
    first, ans = built(1, needsEnvFix=[{'item': 'I-1', 'envFixId': 'env-1', 'need': 'p'}]), {'ok': True, 'output': f'ANSWERED env-1: {said}'}
    for cfg in (OFF, {**OFF, 'flow': 2}):
        out, labels = buildy({**CI3, 'build:a': first, 'envfix:a': ans, 'envfix-resume:a': built(1)}, config=cfg)
        assert ('envfix-resume:a' in labels) == on and [said in d['reason'] for d in out['result']['deferred']] == [True] * (not on), (labels, out['result']['deferred'])
    res = _next_a({**CI3, 'build:a': first, 'envfix:a': [WAITS] * 9, 'pickup:env-1': ans}, config=SLOW)[2]
    assert bool(res.get('answers')) == on, res


def test_buildy_a_next_run_keeps_the_kind_of_a_fix():
    """N148: the next run is mode resume for all; an area that never started reproduces first and reads no word of a cut run."""
    ag = [{'id': x, 'items': 'T-1'} for x in 'ab']
    nxt = buildy({}, 'ab', agents=ag, mode='bugfix', batch=1, config=OFF)[0]['result']['next']['args']
    assert [g['kind'] for g in nxt['agents']] == ['fix'], nxt
    for kind, says in (({'kind': 'fix'}, 'mode bugfix,'), ({}, 'mode feature,')):
        out = buildy({}, 'ab', agents=[ag[0], {**ag[1], **kind}], mode='resume', resume={'a': {'skip': [], 'answers': []}}, config=OFF)[0]
        a, b = (step(out, f'build:{x}')['prompt'] for x in 'ab')
        assert 'RESUMING' in a and 'mode resume' in a and 'RESUMING' not in b and says in b and 'mode resume' not in b, b


def test_buildy_a_spike_that_never_answered_asks_again():
    """N149: a reviewer's 'open' is in the decide ids; no answer at all keeps the questions."""
    for said, kept in ((None, ['q']), ({'ok': False, 'output': 'dec-3 open'}, None)):
        got = buildy({'spike': [said] * 3, **({} if said else {f'spike{x}': None for x in ('@redo', '@redo2')})}, openQuestions=['q'], config=OFF)[0]['result']
        assert got['spikeOpen'] and got['next']['args'].get('openQuestions') == kept, got


def test_buildy_lists_only_what_is_still_open():
    """N383: a second review that blocks takes the place of the first round's findings, each once."""
    two = {'findings': [*LEAK_V['findings'], {**LEAK_V['findings'][0], 'line': 9, 'problem': 'no index'}]}
    for again, want in ((LEAK_V, ['tenant leak']), ({'findings': [{**LEAK_V['findings'][0], 'line': 3, 'problem': 'new one'}]}, ['new one'])):
        got = buildy({**CI3, 'review:a': [two, again, again], 'fix:a': [built(1)] * 2, 'decide:a': WAITS, 'pickup:dec-1': WAITS}, config=OFF)[0]['result']
        assert [f['problem'] for f in got['openFindings']] == want, got['openFindings']


def test_buildy_an_early_finding_is_told_on_every_way_out():
    """N636: reviewed in the owner's wait, then the area stops before its own review."""
    first = built(1, needsDecision=[{'item': 'T-2', 'decisionId': 'dec-1', 'question': 'q'}])
    red = built(1, localTest={'status': 'FAIL', 'env': 'e', 'rounds': 3, 'failing': ['G1'], 'goalsDoc': 'g'})
    first['mrs'] = red['mrs'] = [tour(1, 'T-1', 'aaaaaaa1'), tour(2, 'T-2', 'bbbbbbb1')]
    got, labels, _ = _next_a({**CI3, 'build:a': first, 'review:a': [LEAK_V], 'decide:a': YES, 'resume:a': red, 'local:a': [red] * 5, 'local-strong:a': [red] * 5}, config=OFF)
    assert labels.count('review:a') == 1 and 'tenant leak' in [f['problem'] for f in got['openFindings']], (labels, got['openFindings'])


def test_buildy_reads_a_step_s_json_through_its_fences():
    """N384: a fence or an unreadable answer ends no producer wait; an unreadable deploy answer never says nobody is asked."""
    ag = [{'id': 'a', 'items': 'T-1'}, {'id': 'b', 'items': 'T-1', 'dependsOn': ['a']}]
    due, bad = built(1), {'ok': True, 'output': 'still at it'}
    due['mrs'][0]['mergeState'] = 'SCHEDULED'
    done = {'ok': True, 'output': '```json\n' + json.dumps({'mrs': [{'mr': U1, 'status': 'merged'}]}) + '\n```'}
    for waits, ships in (([done], True), ([bad, bad, done], True), ([bad] * 3, False)):
        labels = buildy({'ship:a': due, 'producer-wait:b': waits}, 'ab', agents=ag, config=OFF)[1]
        assert ('ship:b' in labels) == ships, (waits, labels)
    for text, says in (('```json\n[{"trigger": "ask"}]\n```', 'DEPLOY ASK'), ('[]', 'nobody asks'), ('it failed', 'WARNING deploy request failed')):
        logs = '\n'.join(buildy({'deploy-batch': {'ok': True, 'output': text}}, config=OFF)[0]['logs'])
        assert [w for w in ('DEPLOY ASK', 'nobody asks', 'WARNING deploy request failed') if w in logs] == [says], (text, logs)


def test_buildy_the_reviewer_gets_what_the_builder_assumed_and_a_real_goals_doc():
    """N553: what was taken as given is joined over the rounds and judged. N29: 'n/a' is no doc to check."""
    lt = lambda g: {'status': 'PASS', 'env': 'e', 'rounds': 1, 'failing': [], 'goalsDoc': g}
    out = buildy({**CI3, 'build:a': built(1, assumptions=['ids are unique']), 'review:a': [LEAK_V, NO_FINDING], 'fix:a': built(1, assumptions=['null is allowed'])}, config=OFF)[0]
    one, two = (step(out, 'review:a', n)['prompt'] for n in (0, 1))
    assert 'ids are unique' in one and 'null' not in one and 'ids are unique | null is allowed' in two, two
    for g, named in (('/d/T-1-goals.md', True), ('n/a: a config change', False), ('none', False), ('', False)):
        text = step(buildy({'build:a': built(1, localTest=lt(g))}, config={**OFF, 'flow': 3})[0], 'review:a')['prompt']
        assert ('/d/T-1-goals.md' in text, '(none written' in text) == (named, not named) and 'cases render' not in text, text


def test_buildy_the_learn_step_hears_what_was_left_out():
    """N568: a long outcome is never cut in the middle."""
    text = step(buildy({'build:a': built(1, summary='x' * 70000), 'build:b': built(2, summary='short b')}, 'ab', config=OFF, learn=True)[0], 'learn')['prompt']
    assert 'LEFT OUT, too long: agent a' in text and 'short b' in text and '"agent b"' in text, text[-400:]
