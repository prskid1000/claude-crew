"""decide ask (bossy/lib/decide.py option_parts, _kit/cli.py @whole, bossy/lib/outcomes.py ask_gap, rule_sensitive,
standing_rule_answer): an option label keeps its commas, the refusal names the bad option, a 'local' never word stays askable
by a rule, a matching rule that cannot pick passes to the next one, the plan gate (plan_gate) takes only the owner's yes, and a
scope word (item_keys) counts for its task id, branch and MR; buildy.js runs each debate turn itself and debate put
(bossy/lib/bugbrief.py) builds the rows and verdict; bugbrief finds a failed task's run checks; list -Ask drops merge asks of done MRs; a repeat ask reuses the earlier record (_repeat);
task_rollup find_parents skips QA [Bug] parents for delivery and refuses a missing -From; track links -Task writes only with -Apply.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area decide-ask. Exit codes: pytest's (0 pass, 1 a test failed)."""

import json

import pytest

from _kit import cli, decisions
from bossy.lib import decide, launch, outcomes
from helpers import node_js


# buildy.js runStep: a step holding an unfilled <...> id is refused; tid fills the order step's -Task
STEP_JS = r'''
const src = require('fs').readFileSync(process.argv[2], 'utf8'), seg = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)))
const run = new Function('agent', 'KITP', 'SO', `${seg('const BG_WAIT', '\n')}\n${seg('const STEP_BG', '\n')}\n${seg('const STEP_OWN', '\n')}\n${seg('const UNFILLED', '\n')}\n${seg('const runStep', '\n// launch -Self')}\nreturn runStep`)(async () => ({ ok: true, output: 'RAN' }), { paths: '' }, () => ({}))
const tid = new Function('a', 'A', 'AREA_TASK', 'ls', `${seg('const tid = ', '\n')}\nreturn tid`), ls = (x) => [].concat(x || [])
;(async () => console.log(JSON.stringify([(await run("bossy.py track add -Task '<task id: x>' -Mrs u", 'order:a')).output, (await run("bossy.py track add -Task 'T-1' -Mrs u", 'order:a')).output,
  tid({ id: 'a', tasks: ['T-1'] }, {}, { a: 'S-2' }, ls), tid({ id: 'a' }, {}, { a: 'S-2' }, ls), tid({ id: 'a', branch: "fix/x'" }, {}, {}, ls), tid({ id: 'a' }, {}, {}, ls)])))()
'''


@pytest.mark.real
def test_buildy_refuses_unfilled_ids_and_fills_the_order_task():
    refused, ran, *tids = node_js(STEP_JS, 'buildy.js')
    assert refused.startswith('REFUSED order:a') and ran == 'RAN' and tids == ['T-1', 'S-2', 'fix/x', '']


# buildy.js debateOrAsk: the workflow runs debate start, each turn and the ask itself
DEBATE_JS = r'''
const src = require('fs').readFileSync(process.argv[2], 'utf8'), seg = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)))
const calls = [], S = { type: 'string' }, obj = (p, req) => ({ type: 'object', properties: p, required: req })
const agent = async (p, o) => { calls.push([o.agentType, o.label, p]); return o.agentType === 'revy' ? { recommend: 'A', why: 'w', settleBy: 'run t' } : { ok: true, output: 'DEBATE PUT' } }
const runStep = async (c, l) => { calls.push(['step', l, c]); return { ok: true, output: /debate start/.test(c) ? 'DEBATE D:/k/debates/debate-x.json' : 'DECISION dec-9' } }
const f = new Function('agent', 'runStep', 'obj', 'S', 'cl', 'stepOf', 'gate', 'say', 'pick', 'DEB', 'DM', 'MODELS', 'OK_SCHEMA', 'ORCH', 'RUN', 'PATHS', 'VERDICT',
  `${seg('async function debateRun', '\n// producers open')}\nreturn debateOrAsk`)(agent, runStep, obj, S, (s) => String(s), () => process.argv[3] || 'once', async () => true, () => {}, () => ({}), { used: 0 }, [], {}, {}, 'bossy.py', 'r1', '', {})
const d = { item: 'I-1', question: 'q?', options: ['A: x', 'B: y'], trigger: 'low confidence' }
;(async () => console.log(JSON.stringify({ id: await f({ id: 'a' }, d, 'Decide'), id2: process.argv[3] ? await f({ id: 'a' }, d, 'Decide') : '', calls })))()
'''


@pytest.mark.real
def test_buildy_runs_each_debate_turn_itself():
    import os.path as osp
    import re
    wf = osp.join(osp.dirname(__file__), '..', '..', '..', 'workflows')
    r = node_js(DEBATE_JS, 'buildy.js')
    assert r['id'] == 'dec-9' and [c[1] for c in r['calls']] == ['debate-start:a', *[f'debate:a~{t}' for t in ['A0', 'B0', 'A1', 'B1', 'revy1', 'revy2']], 'debate-ask:a']
    assert all("debate brief -File 'D:/k/debates/debate-x.json'" in c[2] for c in r['calls'][1:-1])
    always = node_js(DEBATE_JS, 'buildy.js', 'always')   # mode always: every debate starts -Always, on the run
    assert [re.search(r'-Run (r1 -Always)', c[2]) is not None for c in always['calls'] if c[1] == 'debate-start:a'] == [True, True]
    assert '-Always' not in r['calls'][0][2]
    for name in ['buildy/p6-ship.js', 'buildy/p3-prompts.js', 'testy.js', 'learny.js']:   # no workflow prompt asks an agent to start agents or push past the land train
        assert not re.search(r'(?i)Agent tool|moderate|spawn|push origin HEAD:main', open(osp.join(wf, name), encoding='utf-8').read()), name


# buildy.js waitAnswer: one foreground 1-min slice per call, PENDING returned at once; a failed step is tried twice more, PENDING again; no decision / 3 failures / the slices used up stop it;
# takeConfig: one slice per ask.waitMinutes minute
WAIT_JS = r'''
const fs = require('fs'), src = fs.readFileSync(process.argv[2], 'utf8'), seg = (a, b, s = src) => s.slice(s.indexOf(a), s.indexOf(b, s.indexOf(a)))
const cfg = fs.readFileSync(process.argv[3] || process.argv[2], 'utf8'), slices = new Function('stepOf', `let ASK_SLICES; ${seg('ASK_SLICES = Math.ceil', ';', cfg)}; return ASK_SLICES`)(() => 3)
const run = (script) => { const calls = [], q = [...script], runStep = async (c, l, p, o) => { calls.push([c, o]); return q.shift() }
  return new Function('runStep', 'KITP', `${seg('const WAIT_STOP', '\n}\n')}\n}\nreturn [waitAnswer, WAIT_STOP]`)(runStep, { orch: 'python -X utf8 b.py' }).concat([calls]) }
const P = { ok: false, output: 'PENDING d (no answer within 1 min; wait again)' }, F = { ok: false, output: 'No output yet' }, A = { ok: true, output: 'ANSWERED d: B' }
;(async () => { const o = []
  for (const [s, n] of [[[F, F, A], 5], [[F, F, F, A], 5], [[F, P, F, F, A], 5], [[P, P], 2], [[{ ok: false, output: 'no decision d' }], 5]]) { const [w, stop, calls] = run(s); o.push([await w('d', 'l', n), stop.get('d') || '', calls.length, calls[0][0], calls[0][1]]) }
  console.log(JSON.stringify([o, slices])) })()
'''


@pytest.mark.parametrize('files', [['buildy.js'], ['_shared/prelude.js', 'buildy/p2-args.js']])   # the built workflow and its parts
@pytest.mark.real
def test_buildy_decide_wait_is_one_foreground_slice_and_retries_a_failed_step(files):
    got, slices = node_js(WAIT_JS, *files)
    assert [(g[0], g[1], g[2]) for g in got] == [('ANSWERED d: B', '', 3), (None, 'wait failed: No output yet', 3), ('ANSWERED d: B', '', 5), (None, 'no answer within the wait', 2), (None, 'no decision record', 1)]
    assert got[0][3] == 'python -X utf8 b.py decide wait -Id d -MaxMinutes 1' and not got[0][4].get('slow') and 'at once' in got[0][4]['again'] and slices == 3


# buildy.js pickup: a parked wait answered meanwhile -> its area continues in outcome.next with the answer, done items and merged MRs
PICKUP_JS = r'''
const src = require('fs').readFileSync(process.argv[2], 'utf8'), seg = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)))
const ls = (x) => [].concat(x || []), cnt = (x) => ls(x).length, uniq = (x) => [...new Set(x)]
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


def test_bugbrief_finds_the_run_item_of_a_bug_or_a_failed_task(kit_env, monkeypatch):
    """bugbrief _run_item: the run item that raised the [Bug] or failed the feature task, with that task's failed checks from results.json."""
    import os
    import os.path as osp
    from _kit import paths
    from bossy.lib import bugbrief
    it = osp.join(paths.kit_path('qa-runs', create=True), 'testy-1', 'T2')
    os.makedirs(it)
    for n, body in (('finalize.json', {'subtasks': [{'id': 'F-1', 'failIds': ['C2'], 'bug': 'B-1'}, {'id': 'F-2', 'failIds': []}]}),
                    ('results.json', {'checks': [{'id': 'C1', 'subtask_id': 'F-1', 'result': 'PASS'}, {'id': 'C2', 'subtask_id': 'F-1', 'screen': 'Cart', 'observed': 'no  total'}]})):
        with open(osp.join(it, n), 'w', encoding='utf-8') as fh:
            json.dump(body, fh)
    want = (it, [{'id': 'C2', 'screen': 'Cart', 'saw': 'no total'}])
    assert [bugbrief._run_item(t) for t in ('B-1', 'F-1', 'F-2')] == [want, want, (None, [])]
    # -Tasks: one brief (a section per agent), agents[] merged, run set, the args path printed
    one = bugbrief.bugbrief

    def fake(*, task, agent, run_name='', **kw):
        assert run_name == 'wave-1'   # every section names the wave's run
        b = osp.join(it, f'{task}.md')
        with open(b, 'w', encoding='utf-8') as fh:
            fh.write(f'brief of {task}\n')
        open(b[:-3] + '.args.json', 'w').close()   # its own args file: dropped, the wave launches from one
        print(json.dumps({'brief': b, 'run': f'bugfix-{task}', 'mode': 'bugfix', 'kitDir': 'k', 'mandate': ['m'], 'agents': [{'id': agent, 'items': task}]}))
        return 0
    with monkeypatch.context() as mp:
        mp.setattr(bugbrief, 'bugbrief', fake)
        assert bugbrief._merge(['X1:B-X1', 'X2:B-X2'], 'wave-1', it) == 0
    wf = json.load(open(osp.join(it, 'wave-1.args.json'), encoding='utf-8'))
    assert not osp.exists(osp.join(it, 'X1.args.json')) and wf['run'] == 'wave-1'
    from _kit import cli
    assert cli.parse(one, ['-Task', 'X1', '-Mandate', 'fix a, b and c', '-Repos', 'r1,r2'], 'bugbrief')[1] == {'task': 'X1', 'mandate': ['fix a, b and c'], 'repos': ['r1', 'r2']} and [a['id'] for a in wf['agents']] == ['B-X1', 'B-X2'] and wf['mode'] == 'bugfix'
    txt = open(osp.join(it, 'wave-1.md'), encoding='utf-8').read()
    assert '<!-- section B-X2 (X2) -->' in txt and 'brief of X1' in txt
    from crafty.lib import process_gates, scope   # area paths: the folders the task's and parent's MRs changed (precheck SCOPE had none)
    files = {'web!1': ['src/menu/a.ts', 'src/menu/b.ts', 'README.md'], 'api!2': ['svc/main/x/Y.java']}
    with monkeypatch.context() as mp:
        mp.setattr(scope, '_files_of', lambda m: files[m] if m in files else 1 / 0)
        ps = bugbrief._area_paths([{'ref': 'web!1'}, {'ref': 'api!2'}, {'ref': 'gone!3'}])
    assert ps == ['src/menu/**', 'README.md', 'svc/main/x/**', 'svc/test/x/**'] and process_gates.bug_wf_args('b', 'r', 'B-1', 'i', 'a', ['m'], False, 'k', ps)['agents'][0]['paths'] == ps
    assert 'paths' not in process_gates.bug_wf_args('b', 'r', 'B-1', 'i', 'a', ['m'], False, 'k')['agents'][0]
    # the bug's checks become the parent's item table (/buildy refuses a parent with no delivery section); a parent that has one is left alone
    from bossy.lib import task_rollup
    seen, closed = {}, []
    monkeypatch.setattr(task_rollup.tracker, 'get_task', lambda t: {'description': 'x'})
    monkeypatch.setattr(task_rollup, 'update_parent_rollup', lambda p, force=False: seen.setdefault('rolled', p))
    monkeypatch.setattr(task_rollup.jsonio, 'update_task_index', lambda p, fn: fn(seen.setdefault('x', {})))
    assert task_rollup.rollup_checks('P1', 'B-1.md', 'B-1', [('C2', 'Cart')]) and seen['rolled'] == 'P1'
    assert [r['id'] for r in seen['x']['rollup']['triage']['rows']] == ['C2']
    monkeypatch.setattr(task_rollup.tracker, 'get_task', lambda t: {'description': '<!-- kit:delivery -->'})
    assert not task_rollup.rollup_checks('P1', 'B-1.md', 'B-1', [('C2', 'Cart')]) and not task_rollup.rollup_checks('', 'B-1.md', 'B-1', [])
    calls = []   # markers rewrite: the memo is cleared after the describe write, so the next read sees the new text
    monkeypatch.setattr(task_rollup.tracker, 'get_task', lambda t: {'name': 'x', 'description': '<!-- kit:items -->a<!-- /kit:items -->'})
    monkeypatch.setattr(task_rollup.adapters, 'has_cap', lambda *a: True)
    monkeypatch.setattr(task_rollup.adapters, 'invoke', lambda *a, **k: calls.append(('invoke', a[2])))
    monkeypatch.setattr(task_rollup.tracker, 'clear_memo', lambda t: calls.append(('clear', t)))
    assert task_rollup.update_task_markers('T1') == 'MARKERS T1: rewritten' and calls[-2:] == [('invoke', 'describe'), ('clear', 'T1')]
    # every child closed: the rollup closes the parent, unless the parent has its own MRs (testing closes those)
    monkeypatch.setattr(task_rollup.tracker, 'set_status', lambda t, s: closed.append(t) or 'ok')
    for own, want in ((['java!9869'], []), ([], ['P1'])):
        monkeypatch.setattr(task_rollup.jsonio, 'read_tracking', lambda own=own: {'tasks': {'P1': {'mrs': own}}})
        pc = task_rollup.parent_close('P1', {'status': 'promoted'}, [{'id': 'Q1', 'name': '[Bug] x', 'closed': True}], {})
        assert closed == want and ('close by testing' in pc['note']) == bool(own)


def test_rollup_parent_discovery_and_from(kit_env, monkeypatch, tmp_path):
    """find_parents: a QA [Bug] child's parent gets no delivery rollup (the hook), only the status sweep names it; a stored
    parent tagged parentQa wins, an untagged one is read again; cap and open_only bound the hook. -From missing: refused."""
    from bossy.lib import task_rollup
    tasks = {k: {'task': k, 'done': k == 'D'} for k in ('A', 'Q', 'S', 'D', 'U')}
    st = {'A': {'parent': 'P-A', 'parentQa': ''}, 'U': {'parent': 'P-old'}}   # U: stored before the QA check
    monkeypatch.setattr(task_rollup.jsonio, 'read_tracking', lambda: {'tasks': tasks})
    monkeypatch.setattr(task_rollup.paths, 'task_file', lambda t: t)
    monkeypatch.setattr(task_rollup.jsonio, 'read_state', lambda f: st.get(f))
    monkeypatch.setattr(task_rollup.tracker, 'qa_bug', lambda t: t['name'] == '[Bug] q')
    monkeypatch.setattr(task_rollup.tracker, 'get_task', lambda t: {'name': '[Bug] q' if t in 'QU' else 's', 'parent': f'P-{t}'})
    stored = {}
    monkeypatch.setattr(task_rollup.jsonio, 'update_task_index', lambda t, fn: fn(stored.setdefault(t, {})))
    assert task_rollup.find_parents(False, cap=1, open_only=True) == {'P-A': 1}   # Q is the one read; D skipped
    assert task_rollup.find_parents(True, open_only=True) == {'P-A': 1, 'P-S': 1}
    assert stored == {'Q': {'parent': '', 'parentQa': 'P-Q'}, 'S': {'parent': 'P-S', 'parentQa': ''}, 'U': {'parent': '', 'parentQa': 'P-U'}}
    assert task_rollup.find_parents(False, with_qa=True) == {'P-A': 1, 'P-Q': 1, 'P-S': 1, 'P-D': 1, 'P-U': 1}
    (tmp_path / 'sibling.md').write_text('| ID | Area | Title |\n|---|---|---|\n| X1 | web | decoy |\n', encoding='utf-8')
    with pytest.raises(cli.Stop) as e:   # a missing -From file: refused, the sibling table never read
        task_rollup.task_rollup(task='P1', frm=str(tmp_path / 'missing.md'))
    assert e.value.code == 1 and 'not found' in str(e.value)
    wrote = []   # track links -Task: a dry run unless -Apply (dec-kit-ask-2)
    monkeypatch.setattr(task_rollup, 'update_task_mr_links', lambda t, dry_run=False: f'MRLINKS {t}: would link w!1' if dry_run else wrote.append(t) or f'MRLINKS {t}: w!1')
    assert task_rollup.task_mr_links('T1')[-1] == 'track links: dry run; -Apply writes' and not wrote
    assert task_rollup.task_mr_links('T1', apply=True) == ['MRLINKS T1: w!1'] and wrote == ['T1']


@pytest.mark.real
def test_debate_turns_record_rows_and_verdict(kit_env, tmp_path, capsys):
    from bossy.lib import bugbrief
    f = str(tmp_path / 'debate-x.json')
    open(f, 'w', encoding='utf-8').write(json.dumps({'id': 'debate-x', 'question': 'q?', 'options': ['A: x', 'B: y']}))
    row = {'label': 'x', 'change': 'c', 'cost': '1', 'risk': 'r', 'effort': 'e', 'evidence': ['a.py:1']}
    for side, rnd, v in [('A', 0, row), ('B', 0, {**row, 'label': 'y'}), ('A', 1, {'against': 'B breaks z'}), ('B', 1, {'against': 'A slow'}), ('revy', 1, {'recommend': 'A', 'why': 'w'})]:
        assert bugbrief.debate('put', file=f, side=side, round_=rnd, json_=json.dumps(v)) == 0
    d = json.load(open(f, encoding='utf-8'))
    assert [(x['option'], x['label'], x['against']) for x in d['rows']] == [('A', 'x', 'A slow'), ('B', 'y', 'B breaks z')] and d['verdict']['recommend'] == 'A'
    capsys.readouterr()
    assert bugbrief.debate('brief', file=f, side='B', round_=1) == 0
    seen = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith('SEEN ')]
    assert len(seen) == 1 and json.loads(seen[0][5:]) == {**row, 'option': 'A'}   # only the other side's round-0 case
    sees = lambda sd, rd: (bugbrief.debate('brief', file=f, side=sd, round_=rd), [json.loads(x[5:]) for x in capsys.readouterr().out.splitlines() if x.startswith('SEEN ')])[1]   # noqa: E731
    assert sees('A', 0) == [] and all('against' in x for x in sees('revy', 1))   # round 0 is blind; the summariser sees the rebuttals
    assert bugbrief.debate('put', file=f, side='revy', round_=1, json_=json.dumps({'recommend': 'A', 'why': "user's w", 'settleBy': 't'})) == 0
    assert len(r2 := sees('revy', 2)) == 3 and r2[-1]['settleBy'] == 't'
    assert bugbrief.debate('put', file=f, side='revy', round_=2, json_=json.dumps({'recommend': 'B', 'why': 'w', 'test': 't -> ok'})) == 0
    st = dict(run='r-deb', item='I-1', question='q?', options=['A: x', 'B: y'], why='low confidence')   # 1 debate per run, unless -Owner or -Always
    assert [bugbrief.debate('start', **st), bugbrief.debate('start', **st), bugbrief.debate('start', always=True, **st)] == [0, 1, 0]
    assert json.load(open(f, encoding='utf-8'))['verdict'] == {'recommend': 'B', 'why': 'w', 'test': 't -> ok'}
    assert bugbrief.debate('put', file=f, side='A', round_=2, json_='{}') == 2 and bugbrief.debate('put', file=f, json_='no') == 2
    # the printed put line runs in bash as printed: forward-slash path
    import os.path as osp
    import shutil
    import subprocess
    bash = shutil.which('bash')
    capsys.readouterr()
    f = str(tmp_path / 'debate-y.json')
    open(f, 'w', encoding='utf-8').write(json.dumps({'id': 'debate-y', 'question': 'q?', 'options': ['A: x', 'B: y']}))
    bugbrief.debate('brief', file=f, side='A', round_=0)
    out = capsys.readouterr().out
    cmd = out[out.index('python -X utf8 '):].replace('<your JSON>', json.dumps({'label': "it's x", 'evidence': []}))
    printed = cmd.split()[3]
    assert '\\' not in printed and printed.endswith('kitlib/bossy/bossy.py')
    if bash:
        if not osp.isfile(printed):   # the test kit copy holds no bossy.py: run this checkout's
            cmd = cmd.replace(printed, osp.abspath(osp.join(osp.dirname(__file__), '..', '..', 'bossy', 'bossy.py')).replace('\\', '/'))
        r = subprocess.run([bash, '-c', cmd], capture_output=True, text=True, timeout=60)
        assert 'DEBATE PUT A0' in r.stdout, r.stdout + r.stderr
        assert json.load(open(f, encoding='utf-8'))['rows'][0]['label'] == "it's x"
    else:
        pytest.skip('no bash: the printed put line was not run (forward-slash path checked)')


def test_show_lists_one_decision(kit_env, monkeypatch, capsys, tmp_path):
    """decide show -Id lists that one decision; an unknown id exits 1."""
    monkeypatch.setattr(decide, '_all', lambda d: [{'id': 'dec-a', 'status': 'pending'}, {'id': 'dec-b', 'status': 'pending'}])
    assert decide.decide('show', id_='dec-b', json_=True) == 0
    assert [o['id'] for o in json.loads(capsys.readouterr().out)] == ['dec-b']
    assert decide.decide('show', id_='dec-zz') == 1 and 'no decision dec-zz' in capsys.readouterr().out
    rows = [{'id': f'dec-{i}', 'status': 'answered', 'run': 'r1' if i == 0 else 'r2'} for i in range(decide.LIST_MAX + 2)] + [{'id': 'dec-p', 'status': 'pending'}]
    monkeypatch.setattr(decide, '_all', lambda d: rows)
    rows[1].update(item='i1', task='T1')
    for f, want in (({'run': 'r1'}, ['dec-0']), ({'item': 'i1'}, ['dec-1']), ({'task': 'T1'}, ['dec-1'])):   # -Run / -Item / -Task narrow
        assert decide.decide('list', json_=True, **f) == 0 and [o['id'] for o in json.loads(capsys.readouterr().out)] == want
    assert decide.decide('list', task='<task>') == 2 and 'no task id' in capsys.readouterr().out   # a placeholder: no uncapped log
    monkeypatch.setattr(decide.paths, 'kit_path', lambda n, create=False: str(tmp_path))
    assert decide.decide('list', json_=True) == 0   # all of them: counts + a file, never the store on stdout
    side = capsys.readouterr().out
    assert side.startswith(f'{len(rows)} decision(s), 1 pending -> ') and len(json.load(open(side.split(' -> ')[1].split(' (')[0], encoding='utf-8'))) == len(rows)
    monkeypatch.setattr(decide.decisions, 'decision_list', lambda al, style: [o['id'] for o in al])
    assert decide.decide('list') == 0
    out = capsys.readouterr().out
    assert 'dec-1\n' not in out and 'dec-2\n' in out and 'dec-p' in out and '+2 older answered' in out   # the log: newest answered + every pending
    rows[-1]['options'] = [{'key': 'A', 'label': 'x' * 300}]
    rows[-2].update(answer='B', options=[{'key': 'A', 'label': 'y' * 300}, {'key': 'B', 'label': 'b' * 5}])
    monkeypatch.setattr(decide.decisions, 'decision_list', lambda al, style: [len(o.get('question') or '') + sum(len(c['label']) for c in o.get('options') or []) for o in al])
    assert decide.decide('list') == 0 and '\n5\n80\n' in (out := capsys.readouterr().out) and '1 row(s) cut' in out   # a long label: cut; answered: the picked option only
    rows[-1]['question'] = 'q ' * 400
    assert decide.decide('list') == 0 and f'\n5\n{decide.ROW_MAX + 80}\n' in (out := capsys.readouterr().out) and '1 row(s) cut' in out   # a long question: cut
    assert decide.decide('show', id_='dec-p') == 0 and '1100\n' in capsys.readouterr().out   # show: whole


def test_answer_on_an_env_fix_record_is_refused(kit_env, monkeypatch, capsys):
    """decide answer on an ENV-FIX record prints REFUSED and exits 1 (2 = usage only)."""
    monkeypatch.setattr(decide, '_get', lambda d, i: {'id': i, 'kind': 'envfix', 'status': 'pending'})
    assert decide.decide('answer', id_='dec-e', answer='A') == 1 and capsys.readouterr().out.startswith('REFUSED decide answer: dec-e is an ENV-FIX')


def test_ask_and_answer_write_wake_rows(kit_env, capsys):   # the coordinator's wake wait brings each ask; an answer wakes the asking agent
    import glob
    from _kit import wake
    assert decide.decide('ask', kind='envfix', agent='devy-1', item='i1', question='The local DB is down: start it?') == 0
    did = capsys.readouterr().out.split()[1]
    assert decide.decide('answer', id_=did, answer='done: started', by='coordinator') == 0
    rows = [json.loads(ln) for f in sorted(glob.glob(f'{wake.wake_dir()}/*.jsonl')) for ln in open(f, encoding='utf-8')]
    assert [(r['agent'], r['source']) for r in rows] == [('coordinator', 'decide-ask'), ('devy-1', 'decide-answer')]


def test_option_label_keeps_its_comma():
    named = cli.parse(decide.decide, ['ask', '-Options', 'A: waive, merge on CI: yes — x', 'B: keep — y'], 'decide')[1]
    assert decide.option_parts(named['options']) == ['A: waive, merge on CI: yes — x', 'B: keep — y']
    assert decide.option_parts(['A: one — x,B: two — y']) == ['A: one — x', 'B: two — y']   # one shell value: split before '<key>:'
    assert cli.parse(decide.decide, ['list', '-Mrs', 'a,b'], 'decide')[1]['mrs'] == ['a', 'b']   # other lists still split


def test_ask_notes_land_in_the_rendered_contracts_file(tmp_path):
    old, new = tmp_path / 'wave.md.contracts.md', tmp_path / 'wave.contracts.md'
    old.write_text('DECISION dec-a ASKED\n', encoding='utf-8')
    decide._note(str(old), 'DECISION dec-b ASKED')   # the guessed name: its blocks move over once, then every note goes to the rendered file
    assert not old.exists() and new.read_text(encoding='utf-8') == 'DECISION dec-a ASKED\n\nDECISION dec-b ASKED\n'
    assert decide.contracts_path(str(tmp_path / 'wave.contracts.md')) == str(new) and decide.contracts_path('') == ''
    assert decide.contracts_name('b/w.md.contracts.md') == 'b/w.contracts.md'   # board join's pointer: the same name


def test_ask_gap_names_the_bad_option(tmp_path):
    opts = decisions.choices(['A: waive', 'B: keep the local checks — merge waits for a phone run'], 'A')
    gap = outcomes.ask_gap('decision', 'today: x', 'q?', opts, 'A', '', '', str(tmp_path))
    assert '"A: waive — <its effect>"' in gap and 'B: keep' not in gap


def test_repeat_ask_reuses_the_earlier_record(kit_env, monkeypatch, capsys):
    """The same ask on the same item: answered -> its answer, pending -> its id; a second scope ask joins the pending one; a merge ask is asked anew."""
    recs = []
    monkeypatch.setattr(decide, '_all', lambda d: [dict(r) for r in recs])
    monkeypatch.setattr(decide, '_save', lambda d, o: recs.__setitem__(slice(None), [r for r in recs if r['id'] != o['id']] + [dict(o)]))
    monkeypatch.setattr(decide, '_pub', lambda *a: None)
    recs += [{'id': 'dec-c2', 'run': 'r1', 'item': 'T1', 'ask': 'Check T1 untested?', 'status': 'answered', 'answer': 'A', 'by': 'owner'},
             {'id': 'dec-s1', 'run': 'r1', 'item': 'A', 'task': 'T1', 'ask': 'Allow a.java outside the area?', 'gate': 'scope', 'status': 'pending', 'mrs': ['web!1']},
             {'id': 'dec-m1', 'run': 'r1', 'item': 'T1', 'ask': 'Merge T1?', 'gate': 'merge', 'status': 'answered', 'answer': 'hold'}]
    assert decide._repeat('d', 'check  T1 untested?', '', 'T1', None, 'r1')['id'] == 'dec-c2' and decide._repeat('d', 'Check T1 untested?', '', 'T2', None, 'r1') is None
    assert decide._repeat('d', 'Check T1 untested?', '', 'T1', None, 'r2') is None   # another run
    assert decide._repeat('d', 'Allow b.java outside the area?', 'T9', 'A', 'scope', 'r1') is None   # agent id A of another task
    s = decide._repeat('d', 'Allow b.java outside the area?', 'T1', 'A', 'scope', 'r1')
    decide._repeat_say('d', s, 'Allow b.java outside the area?', ['web!2'])
    assert s['id'] == 'dec-s1' and 'Also: Allow b.java' in recs[-1]['ask'] and recs[-1]['mrs'] == ['web!1', 'web!2'] and 'dec-s1 pending' in capsys.readouterr().out
    assert decide._repeat('d', 'Merge T1?', '', 'T1', 'merge', 'r1') is None


def test_local_never_word_is_no_block():
    assert not outcomes.rule_sensitive('proof', 'Waive the screen checks; two cases fail on the local tenant as before?')
    assert outcomes.rule_sensitive('proof', 'Backfill the tenant rows?') and outcomes.rule_sensitive('merge', 'x')
    for q in ('Ship the local customer-visible label change?', 'Run the non-local tenant reset?', 'Run the local deploy?'):
        assert outcomes.rule_sensitive('proof', q), q


def test_rule_that_cannot_pick_passes_to_the_next(kit_env, monkeypatch):
    q = 'Waive the local screen checks and merge on unit proof with a person checking the screens on staging?'
    words = sorted(outcomes.topic_words(q))
    rules = [{'id': 'r-best', 'status': 'approved', 'auto': True, 'gate': 'proof', 'words': words, 'question': q, 'answer': 'Yes, waive all'},
             {'id': 'r-pick', 'status': 'approved', 'auto': True, 'gate': 'proof', 'words': words[:-1], 'question': q, 'answer': 'yes',
              'pick': '(?i)^(yes|waive|A:)'}]
    monkeypatch.setattr(outcomes, 'read_standing_rules', lambda: [dict(r) for r in rules])
    monkeypatch.setattr(outcomes, 'save_standing_rules', lambda r: None)
    monkeypatch.setattr(outcomes, 'person_id', lambda: '')
    ask = {'kind': 'decision', 'gate': 'proof', 'question': q,
           'options': decisions.choices(['A: waive per standing rule — merge on unit proof', 'B: keep the local screen checks — merge waits'], 'A')}
    assert outcomes.standing_rule_answer(ask) == ('A: waive per standing rule (standing rule r-pick)', 'r-pick')
    rules.pop()
    assert outcomes.standing_rule_answer(ask) is None   # no rule picks: the owner is asked


# ---- plan gate (owner 2026-12-07): briefy's summary is confirmed by the owner before /buildy starts
SUM = ('# Plan wave-x\n\n**Result:** feature, 1 area(s), 1 decision(s), 1 NEW (briefy decided, the owner has not seen): T1 D4\n\n'
       '## Areas (merge order)\n1. `api-x` (T1): S1\n\n## Decisions\n- d\n')


@pytest.fixture
def plan(kit_env, tmp_path):
    (tmp_path / 'w.owner.md').write_text(SUM, encoding='utf-8')   # beside the brief: devtools.py render wave-brief
    return {'brief': str(tmp_path / 'w.md'), 'run': 'wave-x', 'agents': [{'id': 'api-x'}]}


def test_plan_gate_off_without_a_summary(kit_env, tmp_path):   # a bugbrief wave, an older brief
    assert outcomes.plan_gate({'brief': str(tmp_path / 'none.md'), 'run': 'r'}, ask=True) == {'state': 'off'}


def test_plan_gate_reads_only_then_asks_once(plan):
    g0 = outcomes.plan_gate(plan)   # launch -Self, supervise: never ask
    assert g0['state'] == 'none' and 'launch -Check' in outcomes.plan_refusal(g0)
    g = outcomes.plan_gate(plan, ask=True)
    assert g['state'] == 'pending' and outcomes.plan_gate(plan, ask=True)['id'] == g['id'] and outcomes.rule_sensitive('plan', 'x')
    decide.decide('record', gate='plan', item='T9', question='Split T9?', answer='yes', source='chat', by='owner', no_publish=True)   # no start word
    decide.decide('record', gate='plan', item='wave', question='Start wave?', answer='yes', source='chat', by='coordinator', no_publish=True)   # crew
    assert outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]})['state'] == 'pending'
    rec = decide.decide('record', gate='plan', item='T9', question='Start /buildy on T9?', answer='do it all', source='chat', by='owner', no_publish=True)
    g2 = outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]}, ask=True)   # the owner's start word recorded first: ok, the open ask closed
    assert g2['state'] == 'ok' and g2['id'] != g['id'] and outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]})['state'] == 'ok', (rec, g2)
    decide.decide('record', gate='plan', item='T9', question='Start /buildy on T9?', answer='hold', source='chat', by='owner', no_publish=True)
    assert outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]})['state'] == 'none'   # a newer no wins over the older start word
    rec = lambda it, ans: decide.decide('record', gate='plan', item=it, question=f'Start /buildy on {it}?', answer=ans, source='chat', by='owner', no_publish=True)
    one, two = {**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}]}, {**plan, 'agents': [{'id': 'api-x', 'task': 'T9'}, {'id': 'api-x', 'task': 'T7'}]}
    rec('T7', 'hold'), rec('T9', 'do it all')
    assert outcomes.plan_gate(one)['state'] == 'ok' and outcomes.plan_gate(two)['state'] == 'none'   # T7's hold beats T9's newer go
    for no in ('do not start yet', 'A few changes first', 'yes but change area X first', "ok, can’t start it yet", 'yes, cancel that', 'ok cannot start today'):
        rec('T9', no)
        assert outcomes.plan_gate(one)['state'] == 'none', no   # no plain go
    rec('wave-x', 'go')
    assert outcomes.plan_gate(two)['state'] == 'ok'   # a go on the run clears its tasks' older holds


@pytest.mark.parametrize('answer,by,state', [('A: Start', 'owner', 'ok'), ('start', 'owner', 'ok'), ('A few changes first', 'owner', 'unclear'),
                                             ('A: Start, but not yet', 'owner', 'unclear'), ("Start: owner 2026-12-10 'do it all'", 'owner', 'ok'),
                                             ('A: Start (not yet)', 'owner', 'unclear'), ("start? I don't think it's ready", 'owner', 'unclear'),
                                             ('A: Start, no changes', 'owner', 'ok'), ('A: Start (owner AskUserQuestion 2026-12-14; told: Pause / Turn on in row menu, ...)', 'owner', 'ok'),
                                             ('A: Start (but not HM)', 'owner', 'unclear'), ('A: Start (owner AskUserQuestion 2026-12-14: but not HM)', 'owner', 'unclear'), ('A: yes, start once the T9 merge lands, after lunch', 'owner', 'ok'), ('A: yes, start after the freeze', 'owner', 'ok'), ('A: only after I approve the contracts', 'owner', 'unclear'), ('A: show me the contracts first', 'owner', 'unclear'), ('A: Start until I say so', 'owner', 'unclear'), ('B: change the split', 'owner', 'change'),('A: Start', 'briefy', 'crew'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: "yess but lets build tomorrow not today igues", plan files unchanged', 'owner', 'ok'),
                                             ('A: yes, but change the split. Owner chat 2026-12-14 17:53 IST, verbatim: "yes"', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: "yes but change the split first"', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: “yes but not HM”', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, but change the split, verbatim: "yes"', 'owner', 'unclear'),
                                             ('A: yes. Owner chat 2026-12-14 17:53 IST, verbatim: "no, hold"', 'owner', 'unclear'),
                                             ('A: yes, start after midnight: the owner said so', 'coordinator', 'crew')])
def test_plan_gate_takes_only_the_owners_start(plan, answer, by, state):
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer=answer, by=by)
    g = outcomes.plan_gate(plan)
    assert g['state'] == state and bool(outcomes.plan_refusal(g)) == (state != 'ok')
    if state != 'ok':   # the refusal opens a new ask: the line says why the answer was not taken
        g2 = outcomes.plan_gate(plan, ask=True)
        assert g2['state'] == 'pending' and f"{g['id']} (" in outcomes.plan_refusal(g2) and 'was not taken' in outcomes.plan_refusal(g2)


def test_plan_gate_resumed_area_reuses_the_start_yes(plan):   # same summary text, run name + area suffix: no new ask
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer='A')
    one = {**plan, 'run': 'wave-x-api', 'mode': 'resume'}
    assert outcomes.plan_gate(one, ask=True)['state'] == 'ok' and outcomes.plan_gate({**plan, 'run': 'other-x'})['state'] == 'none'
    decide.decide('record', gate='plan', item='wave-x', question='Start wave-x?', answer='hold', source='chat', by='owner', no_publish=True)
    assert outcomes.plan_gate(one)['state'] == 'held'   # the wave's later no reaches its resumed area


def test_plan_gate_changed_summary_or_area_needs_a_new_yes(plan, tmp_path):
    decide.decide('answer', id_=outcomes.plan_gate(plan, ask=True)['id'], answer='A')
    decide.decide('record', gate='plan', item='wave-x', question='Start wave-x?', answer='hold', source='chat', by='owner', no_publish=True)
    g = outcomes.plan_gate(plan, ask=True)
    assert g['state'] == 'held' and 'decide record -Gate plan' in outcomes.plan_refusal(g)   # a hold recorded after the summary's yes wins
    assert outcomes.plan_gate({**plan, 'agents': [{'id': 'api-x'}, {'id': 'web-y'}]})['state'] == 'areas'   # an area the owner never saw
    (tmp_path / 'w.owner.md').write_text(SUM + '- D5\n', encoding='utf-8')
    assert outcomes.plan_gate(plan)['state'] == 'none' and outcomes.plan_flags([{'script': 'x/buildy.js', 'args': plan}])[0]['cols']['kind'] == 'PLAN UNSEEN'
    decide.decide('record', gate='plan', item='wave-x', question='Start wave-x?', answer='go', source='chat', by='owner', no_publish=True)
    assert outcomes.plan_gate(plan)['state'] == 'ok'   # the owner's later go clears the hold


def test_launch_refuses_without_the_yes_and_check_asks_again(plan, tmp_path, capsys, monkeypatch):
    g = outcomes.plan_gate(plan, ask=True)
    decide.decide('answer', id_=g['id'], answer='B: change the split')
    assert [l for l in outcomes.launch_task_steps({**plan, 'mode': 'resume'}, 'wave-x', '') if 'TASKS REFUSED plan: the owner asked a change' in l]   # resume too
    (tmp_path / 'w.args.json').write_text(json.dumps(plan), encoding='utf-8')
    assert launch.launch(check=True, args_file=str(tmp_path / 'w.args.json')) == 1   # -Check reads the args file
    out = capsys.readouterr().out
    assert '\nOWNER SUMMARY ' in out and '\nPLAN pending: ' in out and outcomes.plan_gate(plan)['id'] != g['id']   # the same summary after B: asked again
    rs = {'mode': 'resume', 'agents': ['devy-x']}   # a resume names agents as strings: no task, never a crash
    outcomes.start_failed_tasks(rs, 'wave-x'), outcomes.new_area_tasks(rs, 'wave-x', '')
    assert not [l for l in outcomes.test_launch_tasks(rs)[0] if 'devy-x' in l]
    from _kit import tracker
    monkeypatch.setattr(tracker, 'get_task', lambda i: None)
    ns = [l for l in outcomes.test_launch_tasks({'agents': [{'id': 'a', 'task': 'T-1'}, {'id': 'b', 'task': 'T-2'}]})[0] if l.startswith('NO SPEC')]
    assert len(ns) == 1 and ns[0].startswith('NO SPEC T-1, T-2: built from')   # one line for every task with no spec
    monkeypatch.setattr(outcomes, 'plan_gate', lambda *a, **k: 1 / 0)
    assert 'TASKS REFUSED plan: gate check failed' in outcomes.launch_task_steps({**plan, 'mode': 'resume'}, 'wave-x', '')[0]   # fails closed


@pytest.fixture
def scope_rec(kit_conf, capsys):
    """Tasks T-7 (svc!12) and T-8 (svc!13) tracked, branches tagged T-<n>; rec(item) records a scope word and returns its id."""
    from _kit import jsonio
    import re
    kit_conf({'tracker': {'branchRx': r'(?i)(?P<id>T-\d+)'}})
    jsonio.update_tracking(lambda t: t['tasks'].update({'T-7': {'task': 'T-7', 'mrs': ['svc!12', 'svc!20']}, 'T-8': {'task': 'T-8', 'mrs': ['svc!13', 'svc!20']}}))

    def rec(item):
        decide.decide('record', gate='scope', item=item, question='Allow X.java?', answer='yes', source='chat', no_publish=True)
        return re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
    return rec


def test_scope_word_counts_for_task_branch_and_mr(scope_rec, capsys):
    """A scope word on a task id, its branch or its MR counts for the other two, never for another task's (an MR under two tasks is no hop)."""
    import re
    chk = lambda did, **k: decide.decide('check', id_=did, gate='scope', max_hours=720, **k)
    a, b = scope_rec('T-7'), scope_rec('https://h/g/svc/-/merge_requests/13')
    assert [chk(a, item='f/T-7-fix-x'), chk(a, mrs=['svc!12']), chk(a, item='https://h/g/svc/-/merge_requests/12')] == [0, 0, 0]
    assert [chk(a, item='f/T-8-other'), chk(a, mrs=['svc!13']), chk(a, item='T-8')] == [1, 1, 1]
    assert [chk(b, item='T-8'), chk(b, item='f/T-8-other'), chk(b, item='T-7')] == [0, 0, 1]
    def other(ans, **k):   # an owner answer under another gate (dec-today-2): its scopeId links the scope word; a bare yes / no under that gate is none
        decide.decide('record', gate='other', item='T-7', question='Allow the files outside the area?', answer=ans, source='chat', no_publish=True)
        i = re.search(r'RECORDED (\S+) ', capsys.readouterr().out).group(1)
        if k:
            from _kit import jsonio, paths
            import os.path as osp
            f = osp.join(paths.kit_path('decisions'), i + '.json')
            jsonio.write_state(f, {**jsonio.read_json(f), **k}, 2)
        return i
    linked, bare, no = other('A: allow', scopeId=a), other('yes'), other('No')
    assert [chk(linked, item='T-7'), chk(bare, item='T-7'), chk(no, item='T-7')] == [0, 1, 1]


@pytest.mark.parametrize('answer,linked', [('A: {did} (owner scope word)', True), ('A', True), ('B', False)])
def test_scope_answer_links_the_existing_word(scope_rec, capsys, answer, linked):
    """A scope ask links the owner's word already on the MR: named (even when the label quotes "No merge."), or unnamed on a
    non-deny pick; a split pick links none."""
    from _kit import jsonio, paths
    import os.path as osp
    did = scope_rec('https://h/g/svc/-/merge_requests/12')
    ask = {'id': 'dec-ask-1', 'kind': 'decision', 'status': 'pending', 'item': 'f/T-7-fix-x', 'agent': 'nobody', 'run': 'r',
           'question': 'Files outside the area paths: record the scope word?', 'options': [{'key': 'A', 'label': 'merge by hand (devy: No merge.)'
           if '{did}' in answer else 'record the scope word'}, {'key': 'B', 'label': 'split it into its own MR'}]}
    jsonio.write_state(osp.join(paths.kit_path('decisions'), 'dec-ask-1.json'), ask, 2)
    assert decide.decide('answer', id_='dec-ask-1', answer=answer.format(did=did), no_publish=True) == 0
    out, rec = capsys.readouterr().out, jsonio.read_json(osp.join(paths.kit_path('decisions'), 'dec-ask-1.json'))
    assert (f'SCOPE WORD {did} ' in out, rec.get('scopeId') == did) == (linked, linked)


def test_ask_list_leaves_out_merge_asks_of_done_mrs(kit_env, capsys, monkeypatch):
    """decide list -Ask: a merge / hold ask whose MRs are all merged or closed is left out; an open MR or a deploy ask stays."""
    from _kit import jsonio, paths
    from bossy.lib.track import _Track
    import os.path as osp
    monkeypatch.setattr(_Track, '_mr_state', staticmethod(lambda r: {'svc!1': 'merged', 'svc!2': 'closed'}.get(r, 'opened')))
    for i, item, q in (('dec-m1', 'https://h/g/svc/-/merge_requests/1 https://h/g/svc/-/merge_requests/2', 'Merge or hold?'), ('dec-m2', 'svc!1 svc!3', 'Merge or hold?'),
                       ('dec-m3', 'svc!1', 'Merged MRs outside the area: allow them into the next deploy?'), ('dec-m4', 'svc!1', 'Merge stops: one card or two?')):
        ops = [{'key': 'A', 'label': 'one card'}, {'key': 'B', 'label': 'two'}] if i == 'dec-m4' else [{'key': 'A', 'label': 'A: merge by hand'}, {'key': 'B', 'label': 'hold'}]
        jsonio.write_state(osp.join(paths.kit_path('decisions', create=True), f'{i}.json'), {'id': i, 'kind': 'decision', 'status': 'pending', 'blocking': True,
                                                                                            'item': item, 'question': q, 'options': ops}, 2)
    assert decide.decide('list', ask=True, json_=True) == 0
    out = capsys.readouterr()
    assert sorted(json.loads(out.out)['ids']) == ['dec-m2', 'dec-m3', 'dec-m4'] and 'left out: dec-m1 ' in out.err


def test_wait_unreadable_record_pending_then_fails_fast(tmp_path, capsys):
    """decide wait: an unreadable record is PENDING while fresh; after 5 s it fails as 'does not parse'."""
    import os
    f = tmp_path / 'dec-x.json'
    f.write_text('{')
    assert decide._wait(str(tmp_path), {'id': 'dec-x', 'max_minutes': 0}) == 1 and capsys.readouterr().out.startswith('PENDING dec-x')
    os.utime(f, (1, 1))   # unreadable over 5 s: corrupt, not mid-replace
    assert decide._wait(str(tmp_path), {'id': 'dec-x', 'max_minutes': 0}) == 1 and 'dec-x.json does not parse' in capsys.readouterr().out
