"""Workflow scripts on canned step outputs (helpers.run_workflow): workflows/testy.js prepStep, the Prepare step's RUN line; workflows/learny.js phases.
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py --area helpers-workflow. Exit codes: pytest's."""
import json
import re

import pytest
from helpers import run_workflow

ARGS = {'select': {'statuses': ['inTest']}, 'target': 'env-a', 'kitDir': '/ws/.claude', 'mandate': ['test the deployed tasks']}
RUN_DIR = '/ws/runs/testy-env-a'
ITEM = {'code': 'F1', 'title': 'Guide one', 'guideFile': 'g.md', 'subtasks': [{'id': 'T-1', 'name': 'one'}]}


def fnv(s):
    """testy.js fnv(): FNV-1a 32 bit over UTF-16 code units (ASCII here)."""
    h = 0x811c9dc5
    for ch in s:
        h = ((h ^ ord(ch)) * 0x01000193) & 0xffffffff
    return f'{h:08x}'


def recorded(config=None, budget=None):
    """A launch -Self echo recOk() accepts: RECORDED, CONFIG (+ BUDGET), SUM over those lines."""
    lines = ['CONFIG ' + json.dumps(config or {})] + ([f'BUDGET {budget}'] if budget else [])
    return {'ok': True, 'output': '\n'.join(['RECORDED testy-env-a', *lines, f'SUM {fnv(chr(10).join(lines))}'])}


def run_line(items, left=(), indent=None):
    return 'RUN ' + json.dumps({'runDir': RUN_DIR, 'items': items, 'left': list(left)}, indent=indent)


@pytest.mark.real
def test_prepstep_full_run_line_starts_the_run():   # the step returns run.json's text: indented, many lines
    out = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': {'ok': True, 'output': run_line([ITEM], indent=2)}})
    assert [c['label'] for c in out['calls']] == ['record-args', 'prepare', 'record-args'], out
    assert out['stopped'] == 'record-args' and f"-RunDir '{RUN_DIR}'" in out['calls'][2]['prompt']
    assert 'the text of <runDir>/run.json whole' in out['calls'][1]['prompt']   # the file, never the echoed RUN line
    assert f'prepared {RUN_DIR}: 1 item(s), 0 left out' in out['logs'] and out['phases'] == ['Prepare']
    job = lambda o: json.loads(re.search(r'<<<JOB\n(.*)\nJOB>>>', o['calls'][1]['prompt']).group(1))
    assert job(out)['statuses'] == ['inTest'] and 'tasks' not in job(out)   # an object select passes as is
    for sel in ('T-1, T-2', ['T-1', 'T-2']):   # task ids name the tasks, never char keys
        ids = run_workflow('testy.js', {**ARGS, 'select': sel}, {'record-args': [recorded()], 'prepare': {'ok': True, 'output': run_line([ITEM])}})
        assert job(ids)['tasks'] == ['T-1', 'T-2'] and '0' not in job(ids)
    rel = run_workflow('testy.js', {**ARGS, 'kitDir': '.claude'}, {'record-args': [recorded()], 'prepare': {'ok': True, 'output': run_line([ITEM])}})
    assert 'error' not in rel and ' .claude/kitlib/pokey/pokey.py prepare' in rel['calls'][1]['prompt'], rel   # a relative kitDir runs, as buildy and learny
    assert all('relative to the workspace root' in c['prompt'] for c in rel['calls'][:2]) and 'relative to' not in out['calls'][0]['prompt'], rel
    worded = {'ok': True, 'output': 'RECORDED testy-env-a'}   # no CONFIG / SUM: retried once; testy records twice, so no -Verify pass (it checks only that a record exists)
    ver = run_workflow('testy.js', ARGS, {'record-args': worded, 'record-args-retry': [worded, recorded()], 'record-args-verify': [recorded()], 'prepare': {'ok': True, 'output': run_line([ITEM])}})
    assert [c['label'] for c in ver['calls']][:2] == ['record-args', 'record-args-retry'] and 'record-args-verify' not in [c['label'] for c in ver['calls']], ver
    assert 'not started' in ver.get('error', '') and not any(' -Verify ' in c['prompt'] for c in ver['calls']), ver


@pytest.mark.real
def test_prepstep_cut_run_line_reloads_run_json():
    full = run_line([ITEM])
    cut = full[:full.index('"items"') + 12]   # the echo lost the line's end: runDir survives, items do not
    echoed = 'RUN ' + json.dumps({'runDir': RUN_DIR, 'file': f'{RUN_DIR}/run.json', 'itemCount': 1, 'leftOut': 0})   # prepare's summary copied, run.json unread
    for first in (cut, echoed):
        out = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': {'ok': True, 'output': first},
                                              'load-run': {'ok': True, 'output': run_line([ITEM])}})
        assert [c['label'] for c in out['calls']] == ['record-args', 'prepare', 'load-run', 'record-args'], out
        assert f"pokey.py prepare -RunDir '{RUN_DIR}'" in out['calls'][2]['prompt']
        assert f'prepared {RUN_DIR}: 1 item(s), 0 left out' in out['logs']


@pytest.mark.real
def test_prepare_nothing_live_returns_left():
    left = [{'id': 'T-9', 'reason': 'not deployed'}]
    out = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': {'ok': True, 'output': run_line([], left)}})
    assert out['result'] == {'prepared': RUN_DIR, 'left': left, 'results': [], 'next': 'nothing live to test (see left)'}, out
    assert 'left out T-9: not deployed' in out['logs']


@pytest.mark.real
def test_args_not_json_named_error():
    out = run_workflow('testy.js', '{"select": ', {})
    assert out['error'].startswith('args not JSON (') and 'lead.md "testy.js args"' in out['error'] and out['calls'] == [], out


@pytest.mark.real
def test_prepstep_waiting_reruns_in_one_agent():   # slow is no break: WAITING reruns inside an agent on the step model, never the retry model
    wait = {'ok': False, 'output': 'WAITING prepare still running (pid 1, log x.log): run the same command again'}   # -Wait WAITING exits 4
    out = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': wait, 'prepare~wait1': {'ok': True, 'output': run_line([ITEM])}})
    labels = [c['label'] for c in out['calls']]
    assert labels == ['record-args', 'prepare', 'prepare~wait1', 'record-args'], out
    assert 'at most 10 runs' in out['calls'][1]['prompt'] and out['calls'][2]['model'] == out['calls'][1]['model']
    slow = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': wait, 'prepare~wait1': wait, 'prepare~wait2': wait})
    cut = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': {'ok': True, 'output': f'RUN {{"runDir":"{RUN_DIR}","title":"WAITING fix"'},
                                          'load-run': {'ok': True, 'output': run_line([ITEM])}})   # WAITING inside a cut RUN line is no wait
    assert [c['label'] for c in cut['calls']][2] == 'load-run', cut
    empty = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': {'ok': True, 'output': ''}, 'prepare~wait1': {'ok': True, 'output': run_line([ITEM])}})
    assert [c['label'] for c in empty['calls']][:3] == ['record-args', 'prepare', 'prepare~wait1'], empty   # empty output of an ok step reruns
    failed = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': {'ok': False, 'output': ''}, 'prepare-retry': {'ok': True, 'output': run_line([ITEM])}})
    assert [c['label'] for c in failed['calls']][:3] == ['record-args', 'prepare', 'prepare-retry'], failed   # a failed empty step goes to the retry, no wait
    assert 'pokey.py prepare gave no run' in slow['error'] and 'prepare-retry' not in [c['label'] for c in slow['calls']], slow
    broke = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': {'ok': False, 'output': 'Exit code 4'}, 'prepare-retry': wait,
                                            'prepare-retry~wait1': {'ok': True, 'output': run_line([ITEM])}})
    by = {c['label']: c for c in broke['calls']}
    assert 'at most' not in by['prepare-retry']['prompt'] and by['prepare-retry']['model'] != by['prepare']['model'], broke
    assert by['prepare-retry~wait1']['model'] == by['prepare']['model'] and f'prepared {RUN_DIR}: 1 item(s)' in ' '.join(broke['logs'])


# ---- a whole run (runItem, pool, the prompt builders testPrompt / seatBlock / localBlock / appBlock / laneBlock / planBlock /
# auditPrompt / verifyPrompt / closeStep / recordArgs) on canned checks: the step order and verdicts it reaches
def check(i, res, **k):
    return {'id': i, 'subtask_id': 'T-1', 'screen': 's', 'result': res, 'what_was_done': 'w', 'observed': 'o', 'evidence': [], 'attempts': 1, **k}


def checks(code, *rows):
    return {'code': code, 'checks': list(rows), 'findings': [], 'setup_changes': [], 'data_created': []}


STEP = {'ok': True, 'output': 'EXIT=0'}
TAIL = {'budget': [{'ok': True, 'output': '{"spent": 1, "minutes": 1}'}] * 3, 'learn': {'signals': 1},
        'saved': {'ok': True, 'output': 'SAVED {}'}}
F12 = [{'code': c, 'title': c, 'guideFile': 'g.md', 'subtasks': [{'id': 'T-1', 'name': 'n'}]} for c in ('F1', 'F2', 'F3')]
LANES = {'app': {'kind': 'app', 'devices': True, 'followUp': 'web'}, 'web': {'kind': 'web'}}
STILL = checks('L1', check('C1', 'NOT_TESTED', cause='env-data', env_fix='seed'))
RUNS = [   # (args, replies, step labels, DONE line)
    ({'items': [{'code': 'F1', 'title': 'One', 'guideFile': 'g.md', 'subtasks': [{'id': 'T-1', 'name': 'n'}]}]},
     {**TAIL, 'record-args': recorded(budget='{}'),
      'test:F1': {**checks('F1', check('C1', 'PASS'), check('C2', 'PASS_WITH_NOTE'), check('C3', 'FAIL', defect='own'),
                           check('C4', 'NOT_TESTED', cause='tool-down')), 'findings': ['f']},
      'audit:F1': {'reclassify': [{'id': 'C2', 'defect': False, 'notExercised': True, 'part': 'p', 'reason': 'r'}], 'newDefects': []},
      'retest-strong:F1': checks('F1', check('C4', 'PASS'), check('C2n', 'PASS')),
      'verify:F1': {'verdicts': [{'id': 'C3', 'outcome': 'refuted', 'attempts': 1, 'observed': 'fine', 'evidence': [], 'basis': 'a.js:3'}]},
      'close:F1': STEP},
     ['saved', 'record-args', 'test:F1', 'audit:F1', 'retest-strong:F1', 'verify:F1', 'close:F1', 'budget', 'learn'],
     'DONE: F1: pass 5/5, fail 0, not tested 0, out of scope 0, pending 0'),
    ({'localEnv': 'dev', 'lanes': [{'n': 1, 'name': 'p1', 'serial': 'emu-1'}],
      'items': [{'code': 'L1', 'title': 'Two', 'guideFile': 'g2.md', 'lane': 'app', 'localParts': ['!3'], 'subtasks': [{'id': 'T-2', 'name': 'n'}]}]},
     {**TAIL, 'record-args': recorded({'qaLanes': LANES}, '{}'),
      'test:L1@p1': checks('L1', check('C1', 'NOT_TESTED', cause='env-data', env_fix='seed'), check('C2', 'PENDING')),
      'retest:L1@p1': STILL, 'retest-strong:L1@p1': STILL, 'envfix-retest:L1@p1': [STILL] * 2,
      'envfix-ask:L1': [{'ok': True, 'output': 'ASKED envfix-abc'}] * 2, 'envfix-wait:L1': [{'ok': True, 'output': 'ANSWERED seeded'}] * 2,
      'hold:L1': STEP, 'release:p1': STEP, 'add-followups': STEP, 'test:L1W': checks('L1W', check('C2', 'PASS')), 'close:L1W': STEP},
     ['saved', 'record-args', 'test:L1@p1', 'retest:L1@p1', 'retest-strong:L1@p1'] + ['envfix-ask:L1', 'envfix-wait:L1', 'envfix-retest:L1@p1'] * 2 +
     ['hold:L1', 'release:p1', 'add-followups', 'test:L1W', 'close:L1W', 'budget', 'learn'],
     'DONE: L1: pass 0/2, fail 0, not tested 1, out of scope 0, pending 1 | L1W: pass 1/1, fail 0, not tested 0, out of scope 0, pending 0'),
    ({'items': [{'code': 'F1', 'title': 'One', 'guideFile': 'g.md', 'subtasks': [{'id': 'T-1', 'name': 'n'}]}]},   # a retry's FAILs count
     {**TAIL, 'record-args': recorded(budget='{}'),
      'test:F1': checks('F1', check('C1', 'PASS'), check('C2', 'PASS'), check('C3', 'PASS'), check('C4', 'NOT_TESTED', cause='env-data', env_fix='seed')),
      'retest-strong:F1': checks('F1', check('C4', 'PASS'), check('C1', 'FAIL', defect='own'), check('X1', 'FAIL', defect='new')),
      'verify:F1': {'verdicts': [{'id': i, 'outcome': 'confirmed', 'attempts': 1, 'observed': 'again', 'evidence': [], 'basis': 'a.js:3'} for i in ('X1', 'X2')]},
      'close:F1': STEP},
     ['saved', 'record-args', 'test:F1', 'retest-strong:F1', 'verify:F1', 'close:F1', 'budget', 'learn'],
     'DONE: F1: pass 4/6, fail 2, not tested 0, out of scope 0, pending 0'),
    ({'items': F12},   # a resumed run (dec-stopped): F1 published by the stopped try is not run again, its saved rows give its line
     {**TAIL, 'record-args': recorded(budget='{}'), 'saved': {'ok': True, 'output': 'SAVED {"F1":{"state":"published","n":{"PASS":1,"FAIL":1}},"F3":{"state":"partial","n":{"PASS":2}}}'},
      'test:F2': checks('F2', check('C1', 'FAIL', defect='own')), 'close:F2': STEP,
      'verify:F2': {'verdicts': [{'id': 'C1', 'outcome': 'confirmed', 'attempts': 1, 'observed': 'again', 'evidence': [], 'basis': 'a.js:3'}]}},
     ['saved', 'record-args', 'test:F2', 'verify:F2', 'close:F2', 'budget', 'learn'],
     'DONE: F1: pass 1/2, fail 1, not tested 0, out of scope 0, pending 0 (saved: published) | F3: pass 2/2, fail 0, not tested 0, out of scope 0, pending 0 (saved: partial) | F2: pass 0/1, fail 1, not tested 0, out of scope 0, pending 0'),
]
RUNS.append((RUNS[0][0], {**RUNS[0][1], 'record-args': recorded({'retestShare': 0.2}, '{}'), 'retest:F1': checks('F1', check('C4', 'PASS'))},   # CONFIG qa.retestShare: 1 of 4 > 20%
             ['saved', 'record-args', 'test:F1', 'retest:F1', 'audit:F1', 'retest-strong:F1', 'verify:F1', 'close:F1', 'budget', 'learn'], RUNS[0][3]))


@pytest.mark.parametrize('args,replies,labels,done', RUNS, ids=['web-verify-refutes', 'local-envfix-app-followup', 'retry-keeps-its-fails', 'resume-skips-saved', 'config-retest-share'])
@pytest.mark.real
def test_runitem_canned_run_reaches_its_verdicts(args, replies, labels, done):
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args}, replies)
    assert [c['label'] for c in out['calls']] == labels and done in out['logs'] and 'missing' not in out, out
    assert out['result']['retroDue'] is True and out['result']['unpublished'] == (['F3'] if 'partial' in done else []), out   # a cut publish: finalize, no retest
    prompts = {c['label']: c['prompt'] for c in out['calls']}
    testers = [p for k, p in prompts.items() if re.match(r'(test|retest|retest-strong|envfix-retest|handoff):', k)]   # a stopped run keeps each finished check
    assert testers and all('SAVE AS YOU GO' in p and 'to the LAST STEP file' in p for p in testers), testers[:1]
    assert all('exit 5 "seat: PAUSE" (the run is paused; no board join, no checkpoint: a resume reruns this item)' in p and p.index('seat acquire') < p.index('board join')
               for k, p in prompts.items() if k.startswith('test:')), testers[:1]   # a paused seat stops before the join, never reruns
    patched = [p for k, p in prompts.items() if k.split(':')[0] in ('close', 'hold') and '<<<PATCH' in p]
    assert (patched or done.startswith('DONE: L1:')) and all("-File '/ws/runs/testy-env-a/" in p and '-Patch' not in p for p in patched), patched   # a long patch never inline
    end = [c['prompt'] for c in out['calls'] if c['label'] == 'budget'][-1]   # lanes, seat logins, plan record, then the spend: one step
    assert end.index('seat cleanup -RunDir') < end.index('plan -Record -RunDir') < end.index('budget -Run') and ('lanes' not in args or end.index('release -Agent') < end.index('seat cleanup')), end
    assert 'add-followups' not in prompts or "os.replace(f+'.tmp',f)" in prompts['add-followups']   # run.json: built, then swapped in whole
    steps = [p for p in prompts.values() if p.startswith('STEP: run exactly this')]   # step prompts: 90 s until-loops, no 600 s timeout
    assert steps and all('timeout 90 bash -c "until grep -q EXIT=' in p and 'leave that line out' in p and 'never cat' in p and '600000' not in p for p in steps), steps[:1]
    fg = [p for p in steps if 'at most 120000 ms' in p]   # foreground: EXIT= proves the exit; a call moved to the background is waited on, never rerun
    assert fg and all('as `<command>; echo EXIT=$?`' in p and 'never rerun it' in p and 'the EXIT= line stays out of the output' in p for p in fg), fg[:1]


@pytest.mark.real
def test_close_step_failed_goes_to_a_checky_that_fixes_data():   # the steppy runs the commands; its failure: a checky lead with the FIX rule
    args, replies = RUNS[0][0], {**RUNS[0][1], 'close:F1': {'ok': False, 'output': 'EXIT=1 FAILED C9 no row'}, 'close-retry:F1': STEP}
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args}, replies)
    by = {c['label']: c for c in out['calls']}
    assert by['close:F1']['agentType'] == 'steppy' and 'FIX:' not in by['close:F1']['prompt'] and 'finalize -RunDir' in by['close:F1']['prompt'], out
    assert 'Read (offset, limit)' in by['close:F1']['prompt']   # TOOLS from the prelude (learny-14)
    assert by['close-retry:F1']['agentType'] == 'checky' and 'FIX:' in by['close-retry:F1']['prompt'] and 'C9 no row' in by['close-retry:F1']['prompt']


@pytest.mark.real
def test_plan_past_p90_keeps_testing():   # dec-kit-ask-3: an item past its p90 keeps testing, never NOT_TESTED for time
    rec = recorded(budget='{}')
    rec = {**rec, 'output': rec['output'] + '\nPLAN ' + json.dumps({'tasks': [{'code': 'F1', 'p50': 10, 'p90': 20, 'checks': 4}], 'levers': ['api first'], 'order': ['F1']})}
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **RUNS[0][0]}, {**RUNS[0][1], 'record-args': rec})
    test = next(c['prompt'] for c in out['calls'] if c['label'] == 'test:F1')
    assert 'p90 20' in test and 'Past the p90 with checks left: keep testing them' in test and 'not running on' not in test, test


@pytest.mark.real
def test_envfix_wait_is_one_minute_calls_for_the_whole_window():   # takeSteps / runOf: envFixWaitMinutes N = N one-minute decide wait steps
    args, replies = RUNS[1][0], dict(RUNS[1][1])
    replies['envfix-wait:L1'] = [{'ok': False, 'output': 'PENDING envfix-abc'}] * 3
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], 'envFixCycles': 1, 'envFixWaitMinutes': 3, **args}, replies)
    waits = [c['prompt'] for c in out['calls'] if c['label'] == 'envfix-wait:L1']
    assert len(waits) == 3 and all('decide wait -Id envfix-abc -MaxMinutes 1' in p for p in waits), out


@pytest.mark.real
def test_buildy_step_relaunch_reruns_the_command(tmp_path):   # a STEP prompt goes to Bash as written: its relaunch note holds no <...>
    from conftest import SRC
    with open(f'{SRC}/workflows/buildy.js', encoding='utf-8') as f:
        src = f.read()
    (tmp_path / 'buildy.js').write_text(f'const setTimeout = (ok) => ok()\n{src}\n', encoding='utf-8')   # no 20 s back-off
    lines = ['CONFIG {}', 'BUDGET {"cap": 100, "estimate": 70}']
    rec = {'ok': True, 'output': '\n'.join(['RECORDED buildy-x', *lines, f'SUM {fnv(chr(10).join(lines))}'])}
    out = run_workflow(str(tmp_path / 'buildy.js'), {'brief': 'b.md', 'mandate': ['m'], 'kitDir': '/ws/.claude', 'agents': [{'id': 'a', 'items': 'T-1'}]},
                       {'record-args': rec, 'build:a': {'mrs': [], 'worktrees': ['/w'], 'done': [], 'localTest': {'status': 'NONE'}}, 'budget@redo': {'ok': True, 'output': '{"spent": 1}'}})
    redo = next((c for c in out['calls'] if c['label'] == 'budget@redo'), {})
    assert redo.get('agentType') == 'steppy' and redo['prompt'].startswith('STEP: RELAUNCH 1 of 2: no report came back; rerun the same command.'), ([c['label'] for c in out['calls']], out.get('error'), out['logs'])
    assert '<' not in redo['prompt'].split('\n')[0] and 'budget -Run' in redo['prompt']
    done = {'mrs': [], 'worktrees': ['/w'], 'done': [], 'localTest': {'status': 'PASS', 'env': 'e', 'rounds': 1, 'failing': [], 'goalsDoc': 'g'}, 'testerGuide': 'n/a: x', 'summary': 's',
            **{k: [] for k in ('deferred', 'needsDecision', 'needsLiveCheck', 'seed', 'foreignHooks', 'specRules', 'assumptions')}}
    bad = run_workflow(str(tmp_path / 'buildy.js'), {'brief': 'b.md', 'mandate': ['m'], 'kitDir': '/ws/.claude', 'agents': [{'id': 'a', 'items': 'T-1'}], 'phases': False},
                       {'record-args': rec, 'build:a': done, 'release:a': STEP, 'learn': {'signals': 0}, 'budget': {'ok': True, 'output': 'release: FAILED (boom)\n{"spent": 1}'}})
    end = [c['prompt'] for c in bad['calls'] if c['label'] == 'budget'][-1]   # the end release rides in the budget step; its failure still warns
    assert end.index("release -Agent 'devy-a'") < end.index('budget -Run') and any('WARNING release of a failed (release: FAILED (boom))' in l for l in bad['logs']), (end, bad['logs'])


# ---- learny.js: Ingest, Route, Judge, Land, Close each a phase; Land only for judges with fix verdicts (+ the kit note fold)
def learny_prep(**k):
    p = {'digest': '/d/digest-1.md', 'at': '2026-12-11T00:00:00Z', 'work': 3, 'groups': 1, 'sec': 1, 'steps': [], 'pending': 0, **k}
    return {'ok': True, 'record': 'RECORDED learny.js learny-3\nCONFIG {}', 'prep': json.dumps(p), 'run': 'learny-3'}


def verdicts(applied=(), proposed=(), rejected=(), report='/r/x.md'):
    return {'applied': list(applied), 'proposedForApproval': list(proposed), 'rejected': list(rejected), 'report': report}


@pytest.mark.real
def test_learny_five_phases_land_only_fix_verdicts():
    route = {'digest': '/d/digest-1-kit.md', 'kit': 2, 'areas': [{'area': 'bossy', 'digest': '/d/digest-1-bossy.md', 'n': 2}], 'dropped': 1, 'faults': 0, 'ask': '', 'judges': 2, 'booked': 4, 'pending': 0}
    out = run_workflow('learny.js', {'kitDir': '/ws/.claude'}, {
        'prep': learny_prep(), 'route': {'ok': True, 'output': json.dumps(route)}, 'judge:bossy': verdicts(proposed=['fix x [g-00000001]']),
        'judge:kit': verdicts(rejected=['no [g-00000002]'], report='/r/learny-3.md'), 'land:bossy': dict(verdicts(applied=['g-00000001: x']), sha='abc1234', dir='/w', session='S', agent='kitty-1'),
        'review:bossy': {'findings': []}, 'land:bossy~ship': verdicts(applied=['g-00000001: x (abc1234)']),
        'close': {'ok': True, 'output': 'last retro = 2026-12-11T00:00:00'}})
    assert out['phases'] == ['Ingest', 'Route', 'Judge', 'Land', 'Close'] and 'missing' not in out, out
    calls = {c['label']: c for c in out['calls']}
    assert sorted(calls) == ['close', 'judge:bossy', 'judge:kit', 'land:bossy', 'land:bossy~ship', 'prep', 'review:bossy', 'route'] and calls['land:bossy']['phase'] == 'Land'   # no kit lander: no fix, no lesson
    assert calls['review:bossy']['agentType'] == 'revy' and 'abc1234' in calls['review:bossy']['prompt'] and 'land board' in calls['land:bossy~ship']['prompt']   # a workflow agent cannot start revy: its own step
    assert "-Plan 'step/haiku:2,kitty/:1,revy/:1'" in calls['prep']['prompt'] and 'learny route -Run' in calls['route']['prompt']
    rj = re.search(r"-Judged '([^']*)'", calls['close']['prompt']).group(1).split(',')   # the kit judge's report first, then each area's
    assert [x.rsplit('/', 1)[-1] for x in rj] == ['learny-3.json', 'learny-3-bossy.json']
    assert 'wt new' not in calls['judge:kit']['prompt'] and 'wt new' in calls['land:bossy']['prompt']   # judges never edit; landers ship
    assert out['result']['applied'] == ['g-00000001: x (abc1234)'] and out['result']['proposedForApproval'] == [] and out['result']['rejected'] == ['no [g-00000002]']
    # a no-news prep: Route still sends the owner ask, nothing else runs
    out = run_workflow('learny.js', {'kitDir': '/ws/.claude'}, {'prep': learny_prep(work=0, stamped=True), 'route': {'ok': True, 'output': json.dumps(dict(route, kit=0, areas=[], judges=0))}})
    assert [c['label'] for c in out['calls']] == ['prep', 'route'] and out['result']['stamped'] is True, out
    # the prep step's route line (its step 4): no route step
    out = run_workflow('learny.js', {'kitDir': '/ws/.claude'}, {'prep': dict(learny_prep(work=0, stamped=True), route=json.dumps(dict(route, kit=0, areas=[], judges=0)))})
    assert [c['label'] for c in out['calls']] == ['prep'] and 'learny route -Run' in out['calls'][0]['prompt'] and out['result']['stamped'] is True, out
    # a lesson saved: the kit lander folds notes even without a fix verdict
    out = run_workflow('learny.js', {'kitDir': '/ws/.claude'}, {'prep': learny_prep(), 'route': {'ok': True, 'output': json.dumps(dict(route, areas=[]))},
                                                              'judge:kit': verdicts(applied=['lesson']), 'land:kit': verdicts(), 'close': {'ok': True, 'output': 'ok'}})
    assert [c['label'] for c in out['calls']][2:] == ['judge:kit', 'land:kit', 'close'] and 'fold (the live clone' in out['calls'][3]['prompt'], out
