"""decide record -Rule (bossy/lib/decide.py): the standing rule named in steps.dev.localWaiverRule (unset: an approved auto rule that
waives the local proof) is the owner's word of a proof gate,
so /buildy can waive a devy's missing local proof. Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-rule-word. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import json
import os.path as osp
import re

import pytest
from helpers import set_json

pytestmark = pytest.mark.bossy
GATES = 'merge,scope,other,proof'
ENV = {'USERNAME': 'owner'}   # the clean test env has no user name: decide rules needs one


@pytest.fixture
def waiver(cli, kit):
    """The approved rule id, set as the configured waiver rule; call(*args) runs `bossy decide ...`."""
    call = lambda *a: cli('bossy', 'decide', *a, env=ENV)
    out = call('rules', '-Text', 'review only: waive the local screen proof of an area, a person checks the screens')
    rid = re.search(r'APPROVED (\S+):', out.stdout + out.stderr).group(1)
    set_json(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), {'steps': {'buildy': {'localWaiverRule': rid}}})
    return rid, call


def _text(r):
    return r.stdout + r.stderr


def test_rule_record_is_a_word_for_its_area(waiver):
    rid, call = waiver
    rec = call('record', '-Rule', rid, '-Item', 'area-a', '-NoPublish')
    did = re.search(r'RECORDED (\S+) ', _text(rec)).group(1)
    ok = call('check', '-Id', did, '-Gate', GATES, '-Item', 'area-a')
    assert rec.returncode == 0 and ok.returncode == 0 and _text(ok).startswith('WORD ') and f'standing rule {rid}' in _text(ok)


@pytest.mark.parametrize('check', [('-Gate', GATES, '-Item', 'area-b'), ('-Gate', 'merge', '-Item', 'area-a'), ('-Gate', 'deploy', '-Item', 'area-a'),
                                   ('-Item', 'area-a')])
def test_rule_word_only_for_proof_and_its_item(waiver, check):
    rid, call = waiver
    did = re.search(r'RECORDED (\S+) ', _text(call('record', '-Rule', rid, '-Item', 'area-a', '-NoPublish'))).group(1)
    r = call('check', '-Id', did, *check)
    assert r.returncode == 1 and not _text(r).startswith('WORD ')
    assert '-Gate' in check or 'standing-rule answer under gate proof' in _text(r)   # NO-WORD names the record's gate


@pytest.mark.parametrize('args', [('-Rule', 'rule-nope', '-Item', 'area-a'), ('-Item', 'area-a', '-Gate', 'deploy'), ('-Item', 'area-a', '-Gate', 'scope'),
                                  ('-Item', 'area-a', '-Question', 'Waive the deploy proof for area-a?'), ()])
def test_rule_record_refuses(waiver, args):
    rid, call = waiver
    r = call('record', *(args if '-Rule' in args else ('-Rule', rid, *args)), '-NoPublish')
    assert r.returncode == 1 and _text(r).startswith('REFUSED decide record: -Rule'), _text(r)


def test_rule_id_is_a_proof_word_for_its_item(waiver):   # _rule_id_word: a waiver id in a goals doc / buildy localWaiver may name the rule itself
    rid, call = waiver
    one = call('check', '-Id', rid, '-Gate', 'proof', '-Item', 'area-a')
    two = call('check', '-Id', rid, '-Gate', GATES, '-Item', 'area-a')
    ids = {re.match(r'WORD (\S+)', _text(r)).group(1) for r in (one, two) if _text(r).startswith('WORD ')}
    assert one.returncode == 0 and two.returncode == 0 and len(ids) == 1 and f'standing rule {rid}' in _text(one)   # recorded once, then reused
    for bad in (('-Gate', 'merge', '-Item', 'area-a'), ('-Gate', 'proof')):
        r = call('check', '-Id', rid, *bad)
        assert r.returncode == 1 and _text(r).startswith(f'NO-WORD id {rid}: standing rule'), _text(r)


def test_rule_answer_to_a_plain_ask_is_a_proof_word(waiver, kit):   # dec-local-env-57: the waiver rule answered a no-gate ask; -Gate proof takes it
    rid, call = waiver
    ddir, now = osp.join(kit, '.runtime', 'work', 'decisions'), datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    rec = {'id': 'dec-ask-1', 'kind': 'decision', 'status': 'answered', 'item': 'area-a', 'question': 'Local screen tests for area-a? Waive them?', 'answer': f'A: yes (standing rule {rid})',
           'by': f'standing rule {rid}', 'source': 'rule', 'gate': None, 'at': now, 'answeredAt': now}
    set_json(osp.join(ddir, 'dec-ask-1.json'), rec)
    ok = call('check', '-Id', 'dec-ask-1', '-Gate', 'proof', '-Item', 'area-a')
    bad = call('check', '-Id', 'dec-ask-1', '-Gate', 'merge', '-Item', 'area-a')
    noid = call('check', '-Gate', 'proof', '-Item', 'area-a')   # the no -Id route (repro-row gate, noneWordOk)
    assert ok.returncode == 0 and _text(ok).startswith('WORD dec-ask-1') and bad.returncode == 1 and _text(noid).startswith('WORD dec-ask-1'), _text(ok) + _text(bad) + _text(noid)


def test_workflow_config_names_the_rule(kit_env, kit_conf, monkeypatch):
    from bossy.lib import decide, outcomes, usage
    kit_conf({'steps': {'buildy': {'localWaiverRule': 'rule-x'}}})
    assert usage.workflow_config({}, 'buildy.js').get('localWaiverRule') == 'rule-x' and 'localWaiverRule' not in usage.workflow_config({}, 'testy.js')
    # key unset: approved auto rules that waive the local proof
    rules = [{'id': 'rule-env', 'status': 'approved', 'auto': True, 'question': 'Local env / screen tests today?', 'answer': 'waive local tests, merge on unit tests + review'},
             {'id': 'rule-guide', 'status': 'approved', 'auto': False, 'question': 'waive local loop', 'answer': 'yes'},
             {'id': 'rule-deploy', 'status': 'approved', 'auto': True, 'question': 'Waive the local check and deploy to prod?', 'answer': 'yes'},
             {'id': 'rule-css', 'status': 'approved', 'auto': True, 'question': 'Custom CSS size?', 'answer': '1,500 characters'},
             {'id': 'rule-no', 'status': 'approved', 'auto': True, 'gate': 'proof', 'question': 'Waive the local proof for B-T2?', 'answer': 'No, run it locally'},
             {'id': 'rule-prod', 'status': 'approved', 'auto': True, 'question': 'Waive the local loop?', 'answer': 'yes, also on prod'},
             {'id': 'rule-scope', 'status': 'approved', 'auto': True, 'gate': 'scope', 'question': 'Allow a local helper file outside the area?', 'answer': 'yes, waive it'},
             {'id': 'rule-other', 'status': 'approved', 'auto': True, 'person': 'someone@x', 'question': 'Waive the local loop?', 'answer': 'yes'}]
    monkeypatch.setattr(outcomes, 'read_standing_rules', lambda: rules)
    monkeypatch.setattr(outcomes, 'person_id', lambda: 'owner')
    kit_conf({})
    assert outcomes.local_waiver_rules() == ['rule-env'] and usage.workflow_config({}, 'buildy.js').get('localWaiverRule') == 'rule-env'
    rec = lambda rid: decide._rule_fill({'rule': rid, 'gate': '', 'item': 'B-T1', 'question': ''})
    assert rec('rule-env') == '' and all(rec(x).startswith('REFUSED') for x in ('rule-css', 'rule-deploy', 'rule-no', 'rule-prod', 'rule-scope', 'rule-other'))
    kit_conf({'steps': {'buildy': {'localWaiverRule': 'rule-css, rule-guide'}}})   # a named list wins
    assert outcomes.local_waiver_rules() == ['rule-css', 'rule-guide'] and rec('rule-env').startswith('REFUSED') and rec('rule-guide') == ''


# ---- workflows/buildy.js: noneIds / holdsMerge / ruleWaiver / mergeHeld run on stubs (the lines between two markers of the bundle)
HARNESS = r'''
const fs = require('fs'), src = fs.readFileSync(process.argv[2], 'utf8')
const a = src.indexOf('// BLOCKED, a FAIL beyond env gaps'), b = src.indexOf("// a fix round's local loop"), d = /^const DEC_ID = .*$/m.exec(src)[0] + '\n' + /^const NO_CODE_KINDS = .*$/m.exec(src)[0]
const cases = JSON.parse(process.argv[3]), res = []
const run = async (c) => {
  const steps = []
  const body = `${d}\nconst A = ${JSON.stringify(c.A || {})}, CFG = ${JSON.stringify(c.CFG || {})}, RUN = 'run-1', ORCH = 'bossy.py', say = () => {}, ls = (x) => [].concat(x || []), nu = (u) => u, repoNames = () => ['svc'], AREA_TASK = {}, fallbackOk = () => false, stepOf = (k, a, d) => (CFG.steps || {})[k] || d, stepOn = (k, a, d) => !['off', 'none', '', 0, false, null, undefined].includes(stepOf(k, a, d))
const runStep = async (cmd) => { steps.push(cmd); const m = /decide (record|check)/.exec(cmd), id = /-Id (\\S+)/.exec(cmd); return { output: m[1] === 'record' ? (WORDS.record || 'REFUSED') : !id ? (WORDS.found ? 'WORD ' + WORDS.found + ' (proof run-1) | question: ' + WORDS.q : 'NO-WORD') : (WORDS.ok.includes(id[1]) && (!(WORDS.ask || []).includes(id[1]) || / -Gate proof /.test(cmd)) ? 'WORD ' + id[1] + ' (ask a1): "' + (WORDS.idAns || 'A: yes') + '" by owner at t | question: ' + (WORDS.idQ || 'Allow it?') : 'NO-WORD') } }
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
    # a gateless ask passes only as a waiver: its question waives the loop, its answer is no 'B'
    ({'lt': {**NONE, 'decisionId': 'dec-ask-1'}, 'words': {'ok': ['dec-ask-1'], 'ask': ['dec-ask-1'], 'idQ': 'Waive the local screen check?', 'idAns': 'A: yes, waive'}}, False,
     ['decide check -Id dec-ask-1', 'decide check -Id dec-ask-1']),
    ({'lt': {**NONE, 'decisionId': 'dec-ask-1'}, 'words': {'ok': ['dec-ask-1'], 'ask': ['dec-ask-1'], 'idQ': 'Which UI?', 'idAns': 'A: new UI'}}, True,
     ['decide check -Id dec-ask-1', 'decide check -Id dec-ask-1', 'decide check -Gate proof']),
    ({'lt': {**NONE, 'decisionId': 'dec-ask-1'}, 'words': {'ok': ['dec-ask-1'], 'ask': ['dec-ask-1'], 'idQ': 'Waive the local screen check?', 'idAns': 'B: run it locally'}}, True,
     ['decide check -Id dec-ask-1', 'decide check -Id dec-ask-1', 'decide check -Gate proof']),
    ({'lt': NONE, 'words': {'ok': []}}, True, ['decide check -Gate proof']),
    # a waiver recorded on the area's task or run, not copied by the devy: found, no rule needed
    ({'lt': NONE, 'words': {'ok': ['dec-found-1'], 'found': 'dec-found-1', 'q': 'Review-only finish: waive the local lane proof?'}}, False,
     ['decide check -Gate proof', 'decide check -Id dec-found-1']),
    # another proof-gate word on the task (a repro gate override) is no local-test waiver
    ({'lt': NONE, 'words': {'ok': ['dec-found-1'], 'found': 'dec-found-1', 'q': 'merged with the bug-repro gate overridden'}}, True, ['decide check -Gate proof']),
    ({'lt': NONE, 'CFG': {'localWaiverRule': 'rule-x'}, 'words': {'ok': []}}, True, ['decide check -Gate proof', 'decide record -Rule rule-x']),
    ({'lt': NONE, 'ag': {'kind': 'doc'}, 'words': {'ok': []}}, False, []),
    ({'lt': NONE, 'CFG': {'steps': {'steps.dev.local': 'off'}}, 'words': {'ok': []}}, False, []),   # no local loop asked for
    ({'lt': NONE, 'CFG': {'steps': {'steps.dev.local': 'warn'}}, 'words': {'ok': []}}, False, []),   # warn: as the Python gates
]


def test_buildy_none_ids_in_turn(tmp_path):
    import json
    import subprocess
    out = subprocess.run(['node', '-', osp.join(osp.dirname(__file__), '..', '..', '..', 'workflows', 'buildy.js'), json.dumps([c for c, _, _ in CASES])],
                         input=HARNESS, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert [(g['held'], g['steps']) for g in got] == [(h, s) for _, h, s in CASES]


# fixLoop: a fix round reporting no loop keeps a NONE waiver, else gets one local round; its FAIL holds
FIX_HARNESS = HARNESS.replace("return mergeHeld(LT, AG, { mrs: [] })`",
                              "${/^const keepLocal = .*$/m.exec(src)[0]}\\n${/^const fixLoop = .*$/m.exec(src)[0]}\\n"
                              "return [(await fixLoop(AG, { mrs: [], localTest: LT }, WORDS.fix, 'Fix round')).held, R.length]`").replace(
    "fallbackOk = () => false", "fallbackOk = () => false, ltOf = (r) => r.localTest || {}, releasing = (a, p, fn) => fn(), mergeReports = (x, r2) => ({ ...x, ...r2 }), R = []\n"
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


def test_buildy_fix_round_keeps_review_verdict():
    import json
    import subprocess
    cases = [{'lt': lt, 'words': {'ok': ['dec-own-1'], 'fix': fix, 'round': rnd}} for lt, fix, rnd, _ in FIX_CASES]
    out = subprocess.run(['node', '-', osp.join(osp.dirname(__file__), '..', '..', '..', 'workflows', 'buildy.js'), json.dumps(cases)],
                         input=FIX_HARNESS, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert [g['held'] for g in json.loads(out.stdout)] == [h for _, _, _, h in FIX_CASES]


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
    ({**BLOCKED, 'decisionId': 'dec-waive-local-5'}, ['dec-waive-local-5'], {}, ['BLOCKED', 'dec-waive-local-5', True]),   # a yes that waives nothing: loop still owed
    ({**BLOCKED, 'decisionId': 'dec-waive-local-6'}, ['dec-waive-local-6'], {**WQ, 'idAns': 'B: run the local loop first'}, ['BLOCKED', 'dec-waive-local-6', True]),
    ({'status': 'BLOCKED', 'blockedKind': 'remote', 'decisionId': 'dec-x-1'}, ['dec-x-1'], WQ, ['BLOCKED', 'dec-x-1', True]),
]


def test_buildy_waived_block_is_none():
    import json
    import subprocess
    cases = [{'lt': lt, 'words': {'ok': ok, **w}} for lt, ok, w, _ in WAIVED_CASES]
    out = subprocess.run(['node', '-', osp.join(osp.dirname(__file__), '..', '..', '..', 'workflows', 'buildy.js'), json.dumps(cases)],
                         input=WAIVED_HARNESS, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert [g['held'] for g in json.loads(out.stdout)] == [w for _, _, _, w in WAIVED_CASES]


MR_HARNESS = r'''
const src = require('fs').readFileSync(process.argv[2], 'utf8'), logs = [], log = (s) => logs.push(s), ls = (x) => [].concat(x || [])
const nu = eval(/^const nu = (.*)$/m.exec(src)[1]), MR_LINK = eval(/^const MR_LINK = (.*)$/m.exec(src)[1]), MR_PAGE = eval(/^const MR_PAGE = (\/.*\/i)/m.exec(src)[1])
const mrRefs = eval(src.slice(src.indexOf('const mrRefs = ') + 15, src.indexOf('\n', src.indexOf('return bad.length ||'))))
const r = mrRefs({ mrs: [{ url: 'https://github.com/origin/f/CU-1-x' }, { url: 'https://gitlab.x/g/web/-/merge_requests/7/' }, { url: 'api!9' }, { url: 'https://gitlab.x/g/web/-/merge_requests/8/diffs' }, { url: 'https://gitlab.x/g/web/merge_requests/9/edit' }] }, 'build:a')
const same = { mrs: [{ url: 'api!1' }] }, uniqMr = eval(/^const uniqMr = (.*?)(\s+\/\/.*)?$/m.exec(src)[1])
const twice = uniqMr([{ url: 'https://gitlab.com/g/svc-api/merge_requests/9920', merged: false }, { url: 'https://gitlab.com/g/svc-api/-/merge_requests/9920', merged: true }, { url: 'g/svc-api!9921' }])
console.log(JSON.stringify({ mrs: r.mrs.map((m) => m.url), noMr: r.noMr, logs, same: mrRefs(same, 'x') === same, twice: twice.map((m) => [nu(m.url), !!m.merged]) }))
'''


def test_buildy_drops_a_built_branch_url_as_no_mr():
    """mrRefs: a branch URL is no MR (noMr, logged 'no MR yet'); MR URLs are trimmed; an all-valid list comes back as is; uniqMr keys both URL forms."""
    import json
    import subprocess
    out = subprocess.run(['node', '-', osp.join(osp.dirname(__file__), '..', '..', '..', 'workflows', 'buildy.js')], input=MR_HARNESS, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got['mrs'] == ['https://gitlab.x/g/web/-/merge_requests/7/', 'api!9', 'https://gitlab.x/g/web/-/merge_requests/8'] and got['noMr'] == ['https://github.com/origin/f/CU-1-x', 'https://gitlab.x/g/web/merge_requests/9/edit'] and got['same']
    assert 'no MR yet' in got['logs'][0]
    assert got['twice'] == [['svc-api!9920', True], ['svc-api!9921', False]]   # both URL forms: one MR, merged when any copy is


def test_buildy_refuses_a_bad_waiver_id():
    from helpers import run_workflow
    out = run_workflow('buildy.js', {'brief': 'b.md', 'mandate': ['m'], 'localWaiver': 'x', 'agents': [{'id': 'a', 'items': 'T-1', 'localWaiver': 'nope'}]}, {})
    bad = out.get('error', '')
    assert 'localWaiver (a decide id' in bad and 'agents.a.localWaiver (a decide id' in bad and not out['calls'], out
    ok = run_workflow('buildy.js', {'brief': 'b.md', 'mandate': ['m'], 'localWaiver': 'rule-local-env', 'agents': [{'id': 'a', 'items': 'T-1'}]}, {})
    assert 'localWaiver (a decide id' not in ok.get('error', ''), ok   # badId: a standing rule id is a waiver id


def test_buildy_reads_its_args_from_an_args_file():
    """args {argsFile} alone: its JSON is read and checked; an unreadable file is an error naming it."""
    from helpers import run_workflow
    body = {'brief': 'b.md', 'mandate': ['m'], 'agents': [{'id': 'a', 'items': 'T-1', 'localWaiver': 'nope'}]}
    out = run_workflow('buildy.js', {'argsFile': 'w/a.json'}, {'read-args': {'ok': True, 'output': '```json\n' + json.dumps(body, indent=1) + '\n```'}})
    assert 'agents.a.localWaiver (a decide id' in out.get('error', '') and [c['label'] for c in out['calls']] == ['read-args'], out
    assert 'w/a.json' in out['calls'][0]['prompt']
    out = run_workflow('buildy.js', {'argsFile': 'w/a.json'}, {'read-args': {'ok': False, 'output': 'no such file'}})
    assert 'args.argsFile w/a.json: not read (no such file)' in out.get('error', ''), out


def test_deploy_word_serves_one_deploy_session(kit_env, kit_conf, capsys):
    """One deploy word covers its env's targets and resumes under new run ids until deploy record; after it, a separate deploy is refused."""
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-a', 'branch': 'stage/svc'}]}]})
    decide('record', gate='deploy', item='env-a', question='Deploy env-a?', answer='yes', source='chat', by='owner', no_publish=True)
    did = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    use = lambda run: decide('check', id_=did, gate='deploy', item='env-a', use=bool(run), agent=run)
    assert [use('opsy-1'), use('opsy-2'), use('')] == [0, 0, 0], capsys.readouterr().out
    deploy('record', env=['env-a'])
    assert use('opsy-3') == 1 and 'already used' in capsys.readouterr().out


def test_run_proof_word_covers_the_runs_tasks(kit_env, kit_conf, capsys):
    """A proof word on a run (its name or its launch task) covers each area task of that run (buildy areaTasks); never another run's."""
    from _kit import paths
    from bossy.lib.decide import decide
    kit_conf({})
    for n, run, at in (('w1', 'buildy-u-w1', {'web': 'S-1'}), ('w2', 'buildy-u-w2', {'api': 'S-2'}), ('o', 'buildy-o', {'api': 'S-9'})):
        with open(osp.join(paths.kit_path('launches', create=True), f'self-{n}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'run': run, 'areaTasks': at, 'args': {'run': run, 'task': 'O-1' if n == 'o' else 'U-1', 'agents': ['plain-string-agent', {'id': next(iter(at)), 'items': 'A1'}]}}, fh)   # a string entry is skipped, never a crash
    decide('record', gate='proof', item='buildy-u-w1', task='U-1', question='Local tests?', answer='waive local tests', source='chat', by='owner', no_publish=True)
    did = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert [decide('check', id_=did, gate='proof', item=t) for t in ('S-1', 'S-2', 'S-9')] == [0, 0, 1]
    assert decide('check', gate='proof', item='S-2') == 0 and decide('check', gate='merge', item='S-2') == 1
    decide('record', gate='merge', run='buildy-u-w1', item='A1', question='Go?', answer='yes', source='chat', by='owner', no_publish=True)
    assert decide('check', gate='merge', item='S-1') == 1 and decide('check', gate='deploy', item='S-1') == 1   # only a proof word widens


def test_withdrawn_or_negative_deploy_word_is_no_word(kit_env, kit_conf, capsys):
    """A no outranks an older yes, a hold is no word, only a person's withdraw ends a yes, a take-back text is refused; a plan 'no, X' is a choice."""
    from bossy.lib.decide import decide
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-a'}]}]})
    rec = lambda ans: decide('record', gate='deploy', item='env-a', question='Deploy env-a?', answer=ans, source='chat', by='owner', no_publish=True)
    check = lambda **k: decide('check', gate='deploy', item='env-a', **k)
    assert rec('yes') == 0
    yes = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert check() == 0
    assert rec('no stop (owner withdrew dec-deploy-21)') == 1 and 'decide withdraw' in capsys.readouterr().out
    assert rec('hold') == 0 and 'HOLD' in capsys.readouterr().out
    assert check() == 1 and 'a hold, never a word' in capsys.readouterr().out
    assert check(id_=yes) == 0   # the yes itself, named: still answered
    capsys.readouterr()
    assert decide('withdraw', id_=yes, agent='devy-3') == 1 and check(id_=yes) == 0   # a take-back is a person's word
    capsys.readouterr()
    assert decide('withdraw', id_=yes) == 0 and 'WITHDRAWN' in capsys.readouterr().out
    assert check(id_=yes) == 1
    decide('record', gate='plan', item='CU-1', question='Split?', answer='no, keep one MR', source='chat', by='owner', no_publish=True)
    plan = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert decide('check', id_=plan) == 0 and 'WORD' in capsys.readouterr().out   # a plan 'no, X' is a choice
    assert decide('nospec', id_=plan) == 2 and decide('nospec', id_=plan, rationale='wording only') == 0 and 'NOSPEC' in capsys.readouterr().out   # a behaviour answer: no spec change, with a reason


WAIT_Q = 'wait for the web e2e job before recording and moving tasks to inTest?'
@pytest.mark.parametrize('ans, gate, q, neg', [
    ('no need (owner 2026-12-09): record now, move the DEPLOYED tasks to inTest', 'deploy', WAIT_Q, ''), ('no problem, go', 'merge', '', ''),
    ('no worries', 'deploy', '', ''), ('no issue with it', 'merge', '', ''), ('no wait, record now', 'deploy', WAIT_Q, ''), ('no need to wait', 'deploy', '', ''),
    ('no', 'deploy', '', 'no'), ('no, hold it', 'merge', '', 'no'), ('no need to deploy', 'deploy', WAIT_Q, 'no'), ('no problem, but hold the web part', 'deploy', '', 'no'),
    ('no need', 'rollback', 'Roll back svc-staging?', 'no'), ('no need, already there', 'deploy', 'Deploy web to staging?', 'no'),
    ('no wait, not that one', 'deploy', WAIT_Q, 'no'), ('no problem with the code, do not merge', 'merge', '', 'no'), ('No need - leave it', 'close', WAIT_Q, 'no'),
    ('no need', 'merge', 'Merge it before the release freeze?', 'no')])
def test_no_need_phrases_are_a_go(kit_env, ans, gate, q, neg):
    """decide._negative: 'no need / no problem / no wait' phrases are a go unless the rest of the answer holds or refuses."""
    from bossy.lib import decide
    assert decide._negative({'gate': gate, 'answer': ans, 'question': q}) == neg


def test_target_trigger_key_auto_and_its_holds(kit_env, kit_conf, capsys):
    """Owner 2026-12-08: deploy.triggers auto beats deploy.trigger ask for its targets; a shared target stays ask; a recorded hold beats auto."""
    from bossy.lib.decide import decide
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}},
              'repos': [{'name': 'svc', 'deploys': [{'target': 'solo'}, {'target': 'shared'}]}, {'name': 'web', 'deploys': [{'target': 'shared'}, {'target': 'askenv'}]}]})
    assert decide('check', gate='deploy', item='solo') == 0 and 'WORD config' in capsys.readouterr().out
    assert decide('check', gate='deploy', mrs=['g/svc!5']) == 1   # svc also deploys to the ask target shared
    # a word pinned to svc!1 never shadows auto; on an ask target the pin stays
    for env in ('solo', 'askenv'):
        decide('record', gate='deploy', item=env, question=f'Deploy {env}?', answer='yes, only svc!1', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='deploy', item='solo') == 0 and 'WORD config' in capsys.readouterr().out
    assert decide('check', gate='deploy', item='solo', mrs=['g/svc!1']) == 0 and capsys.readouterr().out.startswith('WORD dec-')
    assert decide('check', gate='deploy', item='askenv') == 0 and 'pin: ' in capsys.readouterr().out
    decide('record', gate='deploy', item='solo', question='Deploy solo?', answer='yes but not svc!2', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='deploy', item='solo') == 0 and '; not svc!2 only' in capsys.readouterr().out   # an exclusion stays the limit
    decide('record', gate='deploy', item='solo', question='Deploy solo?', answer='hold', source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    assert decide('check', gate='deploy', item='solo') == 1 and 'WORD config' not in capsys.readouterr().out
    kit_conf({'deploy': {'trigger': 'ask', 'triggers': {'svc': 'auto'}}, 'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-p', 'production': True}]}]})
    assert decide('check', gate='deploy', mrs=['g/svc!7']) == 1   # a repo key never covers production (supervise auto_word: same rule)


def test_deploy_holds_register_a_wait_and_a_hold_word(kit_env, kit_conf, capsys):
    """deploy_holds reads the decision log twice (withdrawn ids, then answers): an owner's wait or hold on an ask target shows as a hold."""
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy_holds
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'env-a'}, {'target': 'env-b'}]}]})
    for env, ans in (('env-a', 'wait'), ('env-b', 'hold')):
        decide('record', gate='deploy', item=env, question=f'Deploy {env}?', answer=ans, source='chat', by='owner', no_publish=True)
    capsys.readouterr()
    got = deploy_holds({'ask': ['env-a: svc!1', 'env-b: svc!2']})
    assert got['env-a']['state'] in ('waiting', 'due') and got['env-b']['state'] == 'held'


def test_deploy_word_on_a_target_stem_is_refused(kit_env, kit_conf, capsys):
    """decide record -Gate deploy -Item svc (repo / stem): refused naming svc-staging and svc-prod (production marked); an env outside
    repos[].deploys passes (env-option words)."""
    from bossy.lib.decide import decide
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-staging'}, {'target': 'svc-prod', 'production': True}]}]})
    rec = lambda item: decide('record', gate='deploy', item=item, question='Deploy?', answer='yes', source='chat', by='owner', no_publish=True)
    assert rec('svc') == 1
    out = capsys.readouterr().out
    assert 'svc-staging' in out and 'svc-prod (production: its own named word)' in out
    assert rec('svc-staging') == 0 and rec('eb-env-a') == 0
    capsys.readouterr()
    assert decide('record', gate='test', item='t-1', answer='yes', source='chat', no_publish=True) == 2   # faults 2026-12-14: an unknown gate, no -Question
    out = capsys.readouterr().out
    assert out.startswith('usage: decide record') and '-Gate test (one of deploy|' in out and '-Question' in out.splitlines()[1]
    assert decide('record', gate='other', task='t-1', question='Close t-1?', answer='yes', source='chat', no_publish=True) == 0   # -Task alone names the item
    capsys.readouterr()
    assert decide('record', gate='deploy', task='t-1', question='Deploy?', answer='yes', source='chat', no_publish=True) == 2   # a deploy word names its target, never a task
    assert '-Item' in capsys.readouterr().out.splitlines()[1]


def test_env_option_change_records_against_its_word(kit_env, kit_conf, capsys):
    """deploy record -Env <env outside repos[].deploys> -Decision <its word> -Note: recorded and the word spent; another word or no note: refused."""
    from bossy.lib.decide import decide
    from bossy.lib.deploys import deploy
    kit_conf({'repos': [{'name': 'svc', 'deploys': [{'target': 'svc-staging'}]}]})
    decide('record', gate='deploy', item='eb-env-a', question='Set AI_ENGINE=genie on eb-env-a?', answer='yes', source='chat', by='owner', no_publish=True)
    did = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert deploy('record', env=['eb-env-a'], decision=did) == 1 and '-Note' in capsys.readouterr().out
    assert deploy('record', env=['eb-env-b'], decision=did, note='X=1') == 1
    assert deploy('record', env=['eb-env-a'], decision=did, note='AI_ENGINE=genie') == 0
    assert decide('check', id_=did, gate='deploy', item='eb-env-a', use=True, agent='opsy-9') == 1 and 'already used' in capsys.readouterr().out
    assert deploy('record', env=['eb-env-a'], decision=did, note='Y=2') == 1 and 'a new word' in capsys.readouterr().out
    decide('record', gate='deploy', item='eb-env-a', question='Set Z=3 on eb-env-a?', answer='no', source='chat', by='owner', no_publish=True)
    no = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    assert deploy('record', env=['eb-env-a'], decision=no, note='Z=3') == 1 and 'no go' in capsys.readouterr().out
    assert decide('record', gate='deploy', item='eb-env-a', question='Deploy eb-env-a?', answer='yes, deploy', source='coordinator', no_publish=True) == 1   # a person's gate
    assert decide('record', gate='other', item='eb-env-a', question='Which order?', answer='a first', source='coordinator', agent='devy-x', no_publish=True) == 1   # an agent as the coordinator
    assert 'REFUSED' in capsys.readouterr().out
    decide('record', gate='other', item='eb-env-a', question='Which order?', answer='a first', source='coordinator', no_publish=True)
    own = re.search(r'RECORDED (\S+) .* by coordinator via coordinator', capsys.readouterr().out).group(1)   # the coordinator's own choice
    assert decide('check', id_=own, gate='other', item='eb-env-a') == 1 and 'no person' in capsys.readouterr().out


@pytest.mark.real
def test_failed_deploy_run_leaves_the_word_unused(cli, kit):
    """deploy run of a target that fails before deploying (an awsStack row with no template) does not spend the word."""
    set_json(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), {'repos': [{'name': 'svc', 'deploys': [{'target': 'env-b', 'awsStack': 'stack-b'}]}]})
    call = lambda *a: cli('bossy', 'decide', *a, env=ENV)
    rec = call('record', '-Gate', 'deploy', '-Item', 'env-b', '-Question', 'Deploy env-b?', '-Answer', 'yes', '-Source', 'chat', '-By', 'owner', '-NoPublish')
    did = re.search(r'RECORDED (\S+) ', _text(rec)).group(1)
    run = cli('bossy', 'deploy', 'run', '-To', 'env-b', '-Decision', did, '-Agent', 'opsy-1', env=ENV)
    assert 'FAILED svc -> env-b' in _text(run), _text(run)
    cli('bossy', 'deploy', 'record', '-Env', 'env-b', env=ENV)   # a used word's session would end here
    later = call('check', '-Id', did, '-Gate', 'deploy', '-Item', 'env-b', '-Use', '-Agent', 'opsy-9')
    assert later.returncode == 0, _text(later)


@pytest.mark.real
def test_unconfigured_rule_is_refused(cli, kit):
    call = lambda *a: cli('bossy', 'decide', *a, env=ENV)
    rid = re.search(r'APPROVED (\S+):', _text(call('rules', '-Text', 'another rule: waive the local screen proof'))).group(1)
    r = call('record', '-Rule', rid, '-Item', 'area-a', '-NoPublish')
    assert r.returncode == 1 and 'RECORDED' not in _text(r)
