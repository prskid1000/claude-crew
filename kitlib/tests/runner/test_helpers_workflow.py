"""Workflow scripts on canned step outputs (helpers.run_workflow): workflows/testy.js prepStep, the Prepare step's RUN line; workflows/learny.js phases (tidy.js, its old name, too);
workflows/buildy.js on stubs (node_js): unfilled ids, debate turns, decide waits, noneIds / mergeHeld / ruleWaiver, the args file, the person gate's bare option, folded CI steps.
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py --area helpers-workflow. Exit codes: pytest's."""
import json
import os.path as osp
import re

import pytest
from helpers import node_js, run_workflow
from pokey.lib.results import RESULTS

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
    lines = ['CONFIG ' + json.dumps({'results': list(RESULTS), **(config or {})})] +([f'BUDGET {budget}'] if budget else [])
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
    out = run_workflow('learny.js', 'retro of tonight', {})   # plain text (a skill's Invoke line) = the mandate
    assert '{"mandate":["retro of tonight"]}' in out['calls'][0]['prompt'], out
    out = run_workflow('testy.js', 'retest the deployed tasks', {})   # text alone names nothing to test: refused before any step
    assert 'needs args.select' in out['error'] and out['calls'] == [], out


@pytest.mark.real
def test_prepstep_waiting_reruns_in_one_agent():   # slow is no break: WAITING reruns inside an agent on the step model, never the retry model
    wait = {'ok': False, 'output': 'WAITING prepare still running (pid 1, log x.log): run the same command again'}   # -Wait WAITING exits 4
    out = run_workflow('testy.js', ARGS, {'record-args': [recorded()], 'prepare': wait, 'prepare~wait1': {'ok': True, 'output': run_line([ITEM])}})
    labels = [c['label'] for c in out['calls']]
    assert labels == ['record-args', 'prepare', 'prepare~wait1', 'record-args'], out
    assert 'at most 10 runs' in out['calls'][1]['prompt'] and '-Wait 600' in out['calls'][1]['prompt'] and out['calls'][2]['model'] == out['calls'][1]['model']
    tuned = run_workflow('testy.js', ARGS, {'record-args': [recorded({'prepareWaitSec': 45, 'prepareRuns': 3})], 'prepare': wait, 'prepare~wait1': {'ok': True, 'output': run_line([ITEM])}})
    assert '-Wait 45' in tuned['calls'][1]['prompt'] and 'at most 3 runs' in tuned['calls'][1]['prompt'], tuned   # qa.prepareWaitSec, qa.prepareRuns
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
    enum = next(c['schema']['properties']['checks']['items']['properties']['result'].get('enum') for c in out['calls'] if c['label'].startswith('test:'))
    assert enum == list(RESULTS), enum   # the result enum: launch CONFIG results (pokey RESULTS)
    testers = [p for k, p in prompts.items() if re.match(r'(test|retest|retest-strong|envfix-retest|handoff):', k)]   # a stopped run keeps each finished check
    assert testers and all('SAVE AS YOU GO' in p and 'to the LAST STEP file' in p for p in testers), testers[:1]
    assert all('exit 5 STOP (the owner\'s start reruns this item)' in p and 'stop (no board join, no checkpoint)' in p and p.index('seat acquire') < p.index('board join')
               for k, p in prompts.items() if k.startswith('test:')), testers[:1]   # a stopped seat ends before the join, never reruns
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
def test_rerun_row_that_passes_drops_its_old_mark():   # the retest's row carries no notAsWritten: results.json kept it and refused the patch
    args, replies = RUNS[4][0], dict(RUNS[4][1])
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args}, replies)
    close = next(c['prompt'] for c in out['calls'] if c['label'] == 'close:F1')
    patch = json.loads(close.split('<<<PATCH\n')[1].split('\nPATCH>>>')[0])
    assert patch['set']['C4']['result'] == 'PASS' and patch['set']['C4']['notAsWritten'] == '', patch


@pytest.mark.real
def test_close_step_failed_goes_to_a_checky_that_fixes_data():   # the steppy runs the commands; its failure: a checky lead with the FIX rule
    args, replies = RUNS[0][0], {**RUNS[0][1], 'close:F1': {'ok': False, 'output': 'EXIT=1 FAILED C9 no row'}, 'close-retry:F1': STEP}
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args}, replies)
    by = {c['label']: c for c in out['calls']}
    assert by['close:F1']['agentType'] == 'steppy' and 'FIX:' not in by['close:F1']['prompt'] and 'finalize -RunDir' in by['close:F1']['prompt'], out
    assert 'Read (offset, limit)' in by['close:F1']['prompt']   # TOOLS from the prelude (learny-14)
    assert by['close-retry:F1']['agentType'] == 'checky' and 'FIX:' in by['close-retry:F1']['prompt'] and 'C9 no row' in by['close-retry:F1']['prompt']
    assert 'what the refusal names' in by['close-retry:F1']['prompt'] and 'however long' in by['close:F1']['prompt']   # a refused patch is fixed; a step never gives up its command
    assert 'whatever request was relayed before them' in by['record-args']['prompt']
    sent = [re.findall(r'-ExpectOpen (\d+)', by[k]['prompt']) for k in ('close:F1', 'close-retry:F1')]
    assert all(len(x) == 2 and len(set(x)) == 1 for x in sent), sent   # the check and the publish carry the open-row count
    bare = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args}, {**replies, 'record-args': recorded({'results': None}, '{}')})
    assert 'CONFIG has no results' in bare.get('error', '') and not any(c['label'].startswith('test:') for c in bare['calls']), bare   # no enum, no testers


@pytest.mark.real
def test_plan_past_p90_keeps_testing():   # dec-kit-ask-3: an item past its p90 keeps testing, never NOT_TESTED for time
    rec = recorded(budget='{}')
    rec = {**rec, 'output': rec['output'] + '\nPLAN ' + json.dumps({'tasks': [{'code': 'F1', 'p50': 10, 'p90': 20, 'checks': 4}], 'levers': ['api first'], 'order': ['F1']})}
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **RUNS[0][0]}, {**RUNS[0][1], 'record-args': rec})
    test = next(c['prompt'] for c in out['calls'] if c['label'] == 'test:F1')
    assert 'p90 20' in test and 'Past the p90 with checks left: keep testing them' in test and 'not running on' not in test, test


@pytest.mark.real
def test_flow_2_measures_the_run_only_after_an_agent_that_works():
    bud, one = '{"cap": 100, "estimate": 10, "stopAt": 0.8, "runMinutes": 60}', {'ok': True, 'output': '{"spent": 1, "minutes": 1}'}
    n = []
    for cfg in ({}, {'flow': 2}):
        out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **RUNS[0][0]}, {**RUNS[0][1], 'record-args': recorded(cfg, bud), 'budget': [one] * 9})
        assert RUNS[0][3] in out['logs'], out
        n.append(sum(c['label'] == 'budget' for c in out['calls']))
    assert n == [5, 4], n   # the start, before the stronger retry, before the verify, the end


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


# ---- buildy.js folded steps: the build's lease release (ridesCi) and the Follow-ups (followUpPart) ride in the area's CI step
# (ciGate, ciPrompt's PART line); the whole run executes them on canned steps
def built(n, **k):
    return {'mrs': [{'url': f'https://h/g/api/-/merge_requests/{n}', 'repo': 'api', 'merged': False}], 'worktrees': [f'/w{n}'], 'done': ['T-1'], 'testerGuide': 'n/a: x', 'summary': 's',
            'localTest': {'status': 'PASS', 'env': 'e', 'rounds': 1, 'failing': [], 'goalsDoc': 'g'}, **{x: [] for x in ('deferred', 'needsDecision', 'needsLiveCheck', 'seed', 'foreignHooks', 'specRules', 'assumptions')}, **k}


def merged(n):
    r = built(n)
    return {**r, 'mrs': [{**r['mrs'][0], 'merged': True, 'mergeState': 'MERGED'}]}


def ci(part='release', code=0, out='devy-a: no lease held', findings=()):
    return {'done': True, 'findings': list(findings), 'output': f'{out}\nPART {part} exit {code}'}


def buildy(replies, areas='a', config=None, tmp=None, **args):
    """One buildy run over areas (their MR numbers: a 1, b 2); replies override the clean ones -> (run_workflow's result, its step labels)."""
    lines = ['CONFIG ' + json.dumps(config or {}), 'BUDGET {"cap": 0, "estimate": 0, "stopAt": 0.8}']
    base = {'record-args': {'ok': True, 'output': '\n'.join(['RECORDED buildy-b', *lines, f'SUM {fnv(chr(10).join(lines))}'])}, 'steps-reload': STEP, 'learn': {'signals': 0},
            'budget': {'ok': True, 'output': 'devy-a: no lease held\n{"spent": 1}'}, 'deploy-batch': {'ok': True, 'output': '[]'}}
    for x in areas:
        n = 'ab'.index(x) + 1
        base.update({f'build:{x}': built(n), f'review:{x}': {'findings': []}, f'ci:{x}': ci(out=f'devy-{x}: no lease held'), f'ship:{x}': merged(n), f'track:{x}': STEP, f'release:{x}': [STEP] * 3})
    out = run_workflow(str(tmp or 'buildy.js'), {'brief': 'b.md', 'mandate': ['m'], 'kitDir': '/ws/.claude', 'phases': False, 'agents': [{'id': x, 'items': 'T-1'} for x in areas], **args}, {**base, **replies})
    return out, [c['label'] for c in out['calls']]


def step(out, label, n=0):
    return [c for c in out['calls'] if c['label'] == label][n]


@pytest.mark.real
@pytest.mark.parametrize('areas', ['ab', 'ba'])
def test_buildy_release_rides_in_each_areas_ci_step(areas):
    out, labels = buildy({}, areas)
    assert 'error' not in out and 'missing' not in out and not any('WARNING' in x for x in out['logs']), out
    assert not [x for x in labels if x.startswith('release:')] and sorted(x for x in labels if x[:3] in ('ci:', 'tra', 'shi')) == ['ci:a', 'ci:b', 'ship:a', 'ship:b', 'track:a', 'track:b'], labels
    for x in 'ab':
        p = step(out, f'ci:{x}')['prompt']
        assert p.index(f"release -Agent 'devy-{x}'") < p.index('echo "PART release exit $?"; CLAUDE_AGENT=') < p.index('pipes -Mrs') and 'run only the part from CLAUDE_AGENT= on again' in p, p
    one, two = areas
    for wait, on in ((f'review:{one}', f'ci:{one}'), (f'review:{two}', f'ship:{one}'), (f'review:{one}', f'ship:{two}')):   # the review runs beside its CI; neither area waits for the other
        out, labels = buildy({wait: {'__after': on, 'reply': {'findings': []}}}, areas)
        assert 'error' not in out and labels.count('ship:a') == labels.count('ship:b') == 1, out


RED = {'mr': 'https://h/g/api/-/merge_requests/1', 'file': 'CI job unit', 'severity': 'blocking', 'problem': 'red', 'fix': 'f'}


@pytest.mark.real
def test_buildy_folded_release_failures_and_steps_that_unfold_it(tmp_path):
    out, labels = buildy({'ci:a': ci(code=1, out='devy-a slot: FAILED x\ndevy-a2: no lease held')})   # the release part fails: named, run alone, the green pipelines still ship
    assert any('CI step part release FAILED (devy-a slot: FAILED x' in x for x in out['logs']) and labels.index('ci:a') < labels.index('release:a') < labels.index('ship:a'), out['logs']
    out, labels = buildy({'ci:a': ci(code=1), 'release:a': {'ok': False, 'output': 'devy-a slot: FAILED x\ndevy-a2: no lease held'}})   # and fails again: the warning
    assert any('WARNING release of a failed (devy-a slot: FAILED x' in x for x in out['logs']) and 'ship:a' in labels, out['logs']
    out, labels = buildy({'ci:a': {'done': True, 'findings': [], 'output': ''}})   # no PART line: not proven, run alone
    assert any('part release not proven' in x for x in out['logs']) and 'release:a' in labels, labels
    out, labels = buildy({'ci:a': [ci(findings=[RED]), {'done': True, 'findings': []}], 'fix:a': built(1)})   # the CI part fails: a fix round, no release warning; the next CI step has no part
    assert not any('WARNING release' in x for x in out['logs']) and labels.index('ci:a') < labels.index('fix:a') < labels.index('release:a') < labels.index('ship:a'), labels
    assert 'PART ' not in step(out, 'ci:a', 1)['prompt'] and 'output' not in step(out, 'ci:a', 1)['schema']['properties'], out
    src = open(osp.join(osp.dirname(__file__), '..', '..', '..', 'workflows', 'buildy.js'), encoding='utf-8').read()
    (tmp_path / 'buildy.js').write_text(f'const setTimeout = (ok) => ok()\n{src}\n', encoding='utf-8')   # no 20 s back-off
    out, labels = buildy({'ci:a': [None], 'ci:a@redo': ci()}, tmp=tmp_path / 'buildy.js')   # no answer: the step reruns whole (a second release frees nothing)
    assert 'ci:a@redo' in labels and 'release:a' not in labels and not any('WARNING release' in x for x in out['logs']), labels
    out, labels = buildy({'ci:a': [None], 'ci:a@redo': [None], 'ci:a@redo2': [None]}, tmp=tmp_path / 'buildy.js')   # never an answer: the release runs alone
    assert labels.index('ci:a@redo2') < labels.index('release:a') < labels.index('ship:a') and any('WARNING CI gate' in x for x in out['logs']), labels
    off, person = [{'steps': {'_': s, 'by': {}}} for s in ({'steps.dev.ci': 'off'}, {'steps.dev.localPerson': 'on'})]
    for cfg in (off, person):   # no CI step, or a person's wait before it: released at the build's end
        out, labels = buildy({}, config=cfg)
        assert labels[labels.index('build:a') + 1] == 'release:a', labels
    ln = json.dumps(off['steps'])   # the reload switches CI off after the build
    out, labels = buildy({'steps-reload': {'ok': True, 'output': f'STEPS {ln}\nSUM {fnv(ln)}'}})
    assert labels[labels.index('steps-reload') + 1] == 'release:a' and 'ci:a' not in labels, labels
    for rep in ({'needsDecision': [{'item': 'T-1', 'decisionId': 'dec-1', 'question': 'q'}]}, {'localTest': {'status': 'BLOCKED', 'blockedKind': 'remote', 'env': 'e', 'rounds': 1, 'failing': [], 'goalsDoc': 'g'}}):
        out, labels = buildy({'build:a': built(1, **rep)})   # an owner wait or a held merge follows: the leases never wait for it
        assert labels[labels.index('build:a') + 1] == 'release:a', labels
    resume = lambda **k: {'mode': 'resume', 'resume': {'a': {'skip': ['build'], 'mrs': built(1)['mrs'], **k}}}   # noqa: E731
    out, labels = buildy({}, **resume(loop={'status': 'PASS', 'evidence': 'round 2 PASS'}))   # resumed past the build: the stopped run may still hold leases
    assert 'PART release' in step(out, 'ci:a')['prompt'] and not {'build:a', 'local:a', 'release:a'} & set(labels) and 'ship:a' in labels, labels
    assert 'local test: PASS on recorded PASS (resume: open): round 2 PASS' in step(out, 'review:a')['prompt']
    for loop in ({}, {'loop': {'status': 'NONE', 'evidence': 'T-1: no local loop recorded'}}):   # never a made-up PASS: the loop runs, its own result counts
        out, labels = buildy({'local:a': built(1), 'none-word:a': {'ok': False, 'output': 'NO-WORD'}}, **resume(**loop))
        assert labels.index('local:a') < labels.index('review:a') < labels.index('ship:a') and 'build:a' not in labels, labels
        assert 'is not proven (resume: open)' in step(out, 'local:a')['prompt'] and 'local test: PASS on e.' in step(out, 'review:a')['prompt'], out
    out, labels = buildy({'local:a': built(1, localTest={'status': 'NONE'}), 'none-word:a': {'ok': False, 'output': 'NO-WORD'}}, **resume())   # still none: not reviewed, not merged
    assert 'local:a' in labels and not {'review:a', 'ship:a'} & set(labels), labels
    out, labels = buildy({}, config={'steps': {'_': {'steps.dev.local': 'off'}, 'by': {}}}, **resume())   # the loop switched off: nothing runs, the review reads what is true
    assert 'local:a' not in labels and 'ship:a' in labels and 'local test: NONE on not proven' in step(out, 'review:a')['prompt'], labels
    out, labels = buildy({}, config={'steps': {'_': {'steps.dev.local': 'off'}, 'by': {}}}, **resume(loop={'status': 'FAIL', 'evidence': 'round 1 FAIL'}))
    assert 'local:a' not in labels and 'ship:a' in labels and 'local test: NONE on recorded FAIL' in step(out, 'review:a')['prompt'], labels


@pytest.mark.real
def test_buildy_follow_ups_ride_in_the_ci_step_after_a_fix_round():
    soft = {'mr': RED['mr'], 'file': 'a.js', 'severity': 'should-fix', 'problem': 'decide wait -Id <dec-id>', 'fix': 'rename'}   # review text is no unfilled id
    fixed = {'review:a': [{'findings': [{**RED, 'file': 'b.js'}, soft]}, {'findings': []}], 'fix:a': built(1)}
    out, labels = buildy({**fixed, 'ci:a': [ci(), ci('followups', out='followups u: 1 added')]})
    p = step(out, 'ci:a', 1)['prompt']
    assert 'followups:a' not in labels and p.index('<<<JSON') < p.index('devtools.py followups /ws') < p.index('echo "PART followups exit $?"') < p.index('pipes -Mrs'), labels
    assert out['result']['followUps'] == [{'agent': 'a', **soft}] and 'ship:a' in labels, out['result']['followUps']
    out, labels = buildy({**fixed, 'ci:a': [ci(), ci('followups', 1, 'followups: u not updated')], 'followups:a': {'ok': False, 'output': 'not updated'}})   # its failure is named, then run alone; the pipelines still count
    assert any('CI step part followups FAILED (followups: u not updated' in x for x in out['logs']) and any('WARNING Follow-ups not written (not updated' in x for x in out['logs']), out['logs']
    assert out['result']['followUps'][0]['written'] is False and labels.index('followups:a') < labels.index('ship:a'), labels
    out, labels = buildy({**fixed, 'ci:a': [ci(), ci('followups', findings=[RED])]})   # red pipelines: written, not shipped
    assert 'written' not in out['result']['followUps'][0] and 'ship:a' not in labels and RED in out['result']['openFindings'], out['result']
    out, labels = buildy({**fixed, 'followups:a': STEP}, config={'steps': {'_': {'steps.dev.ci': 'off'}, 'by': {}}})   # no CI step: alone, as before
    assert 'followups:a' in labels and 'ci:a' not in labels and 'written' not in out['result']['followUps'][0], labels


# ---- learny.js: Ingest, Judge, Review, Ship: four steps with a fix, two without
def learny_prep(**k):
    p = {'digest': '/d/digest-1.md', 'queue': '/d/digest-1-queue.md', 'lines': 3, 'at': '2026-12-11T00:00:00Z', 'work': 3, 'sec': 1, 'pending': 0, 'fold': False, 'dropped': 1, 'settled': 2, 'adopt': None, **k}
    return {'ok': True, 'record': 'RECORDED learny.js learny-3\nCONFIG {}', 'prep': json.dumps(p), 'run': 'learny-3'}


def verdicts(applied=(), proposed=(), rejected=(), report='/r/x.md', sha=''):
    return {'applied': list(applied), 'proposedForApproval': list(proposed), 'rejected': list(rejected), 'report': report, 'sha': sha}


@pytest.mark.real
@pytest.mark.parametrize('wf', ['learny.js', 'tidy.js'])   # tidy.js: the old name's bundle copy runs the same phases
def test_learny_one_judge_one_review_one_landing(wf):
    go = lambda steps, f=wf: run_workflow(f, {'kitDir': '/ws/.claude'}, steps)
    labels = lambda o: [c['label'] for c in o['calls']]
    j = verdicts(rejected=['no [g-00000002]'], sha='abc1234')
    ship = {'state': 'boarded', 'line': 'LAND BOARDED #1', 'shipped': ['g-00000001: x (abc1234)'], 'rejected': []}
    out = go({'prep': learny_prep(), 'judge': j, 'review': {'findings': [{'file': 'f', 'severity': 'nit', 'problem': 'p', 'fix': 'x'}]}, 'ship': ship})
    assert out['phases'] == ['Ingest', 'Judge', 'Review', 'Ship'] and 'missing' not in out and labels(out) == ['prep', 'judge', 'review', 'ship'], out
    p = {c['label']: c['prompt'] for c in out['calls']}
    assert "kitty/:2,revy/:1'" in p['prep'] and '-Branch kit/learny-3 ' in p['judge'] and 'learny done -At' in p['judge'] and 'no land board here' in p['judge']
    assert out['calls'][2]['agentType'] == 'revy' and 'kit/learny-3 at abc1234' in p['review'] and '-Part review' in p['review'] and '"problem":"p"' in p['ship'] and 'learny ship -Run learny-3' in p['ship']
    assert out['result']['applied'] == ['g-00000001: x (abc1234)'] and out['result']['rejected'] == ['no [g-00000002]'] and 'sha' not in out['result']
    # a fix commit is reviewed before it ships, only its change; one after the last review never lands
    fixed = lambda s: dict(ship, state='fixed', line='', sha=s, shipped=[], rejected=[f'no {s}'])
    rv = {'findings': [{'file': 'f', 'severity': 'blocking', 'problem': 'p', 'fix': 'x'}]}
    out = go({'prep': learny_prep(), 'judge': j, 'review': rv, 'ship': fixed('def5678'), 'review@2': {'findings': []}, 'ship@2': ship})
    p = {c['label']: c['prompt'] for c in out['calls']}
    assert labels(out)[2:] == ['review', 'ship', 'review@2', 'ship@2'] and '-Base abc1234 -Head def5678' in p['review@2'] and '"problem":"p"' in p['review@2'] and 'no def5678' in p['review@2'], out
    assert out['result']['applied'] == ['g-00000001: x (abc1234)'] and 'no def5678' in out['result']['rejected']
    out = go({'prep': learny_prep(), 'judge': j, **{k + t: v for t, s in (('', 'a1'), ('@2', 'a2'), ('@3', 'a3')) for k, v in (('review', rv), ('ship', fixed(s)))}})
    assert len(out['calls']) == 8 and out['result']['applied'] == [] and 'a3: fixed again after 3 reviews' in out['result']['rejected'][-1], out
    out = go({'prep': learny_prep(), 'judge': j, 'review': rv, 'ship': fixed('abc1234'), 'review@2': {'findings': []}, 'ship@2': ship})   # a rejected blocking one, no commit: the reviewer decides
    assert 'no abc1234' in out['calls'][4]['prompt'] and out['result']['applied'] == ['g-00000001: x (abc1234)'], out
    # no fix worth a commit: it ends after the judge; nothing to judge: after prep
    assert labels(go({'prep': learny_prep(), 'judge': verdicts(rejected=['no'])})) == ['prep', 'judge']
    out = go({'prep': learny_prep(lines=0, queue='', stamped=True, pending=2)})
    assert labels(out) == ['prep'] and out['result']['stamped'] is True
    out = go({'prep': learny_prep(lines=0, queue='', pending=12, fold=True), 'judge': verdicts(rejected=['no'])})   # a due note fold opens a branch of its own
    assert labels(out) == ['prep', 'judge'] and 'a note fold is due' in out['calls'][1]['prompt'] and 'go to step 6. Else' not in out['calls'][1]['prompt']
    # a review that never came back, a red ship: nothing counts as shipped, the branch waits for the next run
    out = go({'prep': learny_prep(), 'judge': j, 'review': None})
    assert 'ship' not in labels(out) and 'not reviewed, not landed' in out['result']['rejected'][-1], out
    out = go({'prep': learny_prep(), 'judge': j, 'review': {'findings': []}, 'ship': dict(ship, state='red', line='RED kit_tests')})
    assert out['result']['applied'] == [] and 'RED kit_tests' in out['result']['rejected'][-1]
    # a cut run's branch: gone on with, even when nothing is left to judge
    ad = {'run': 'learny-2', 'worktree': '/w2', 'branch': 'kit/learny-2', 'items': ['learny-2-p1'], 'why': 'RED x', 'findings': 1}
    out = go({'prep': learny_prep(lines=0, queue='', adopt=ad), 'judge': j, 'review': {'findings': []}, 'ship': ship})
    assert 'W = /w2, its items learny-2-p1' in out['calls'][1]['prompt'] and 'wt new' not in out['calls'][1]['prompt'] and 'kit/learny-2 at' in out['calls'][2]['prompt']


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
# flow 2: one step reruns the slice, its T<epoch> lines tell the minutes gone; takeConfig: ask.waitMinutes minutes
WAIT_JS = r'''
const fs = require('fs'), src = fs.readFileSync(process.argv[2], 'utf8'), seg = (a, b, s = src) => s.slice(s.indexOf(a), s.indexOf(b, s.indexOf(a)))
const cfg = fs.readFileSync(process.argv[3] || process.argv[2], 'utf8'), slices = new Function('stepOf', `let ASK_SLICES; ${seg('ASK_SLICES = Math.ceil', ';', cfg)}; return ASK_SLICES`)(() => 3)
const run = (script, V2 = false) => { const calls = [], q = [...script], runStep = async (c, l, p, o) => { calls.push([c, o]); return q.shift() }
  return new Function('runStep', 'KITP', 'V2', 'unwrap', `${seg('const WAIT_STOP', '\n}\n')}\n}\nreturn [waitAnswer, WAIT_STOP]`)(runStep, { orch: 'python -X utf8 b.py' }, V2, (s) => String(s || '')).concat([calls]) }
const P = { ok: false, output: 'PENDING d' }, F = { ok: false, output: 'No output yet' }, A = { ok: true, output: 'ANSWERED d: B' }, T = (m, s, ok = false) => ({ ok, output: `T${1700000000 + 60 * m}\n${s}\nEXIT=1` })
;(async () => { const o = []
  for (const [s, n] of [[[F, F, A], 5], [[F, F, F, A], 5], [[F, P, F, F, A], 5], [[P, P], 2], [[{ ok: false, output: 'no decision d' }], 5]]) { const [w, stop, calls] = run(s); o.push([await w('d', 'l', n), stop.get('d') || '', calls.length, calls[0][0], calls[0][1]]) }
  for (const [s, n] of [[[T(0, 'PENDING d'), T(21, 'PENDING d'), T(42, 'PENDING d'), A], 40], [[T(0, 'PENDING d', true), T(20, 'PENDING e\nANSWERED d: B\nline 2', true)], 40]]) { const [w, stop, calls] = run(s, true); o.push([await w('d', 'l', n), stop.get('d') || '', calls.length, calls[0][0], calls[0][1]]) }
  console.log(JSON.stringify([o, slices])) })()
'''


@pytest.mark.parametrize('files', [['buildy.js'], ['_shared/prelude.js', 'buildy/p2-args.js']])   # the built workflow and its parts
@pytest.mark.real
def test_buildy_decide_wait_is_one_foreground_slice_and_retries_a_failed_step(files):
    got, slices = node_js(WAIT_JS, *files)
    assert [(g[0], g[1], g[2]) for g in got] == [('ANSWERED d: B', '', 3), (None, 'wait failed: No output yet', 3), ('ANSWERED d: B', '', 5), (None, 'no answer within the wait', 2), (None, 'no decision record', 1),
                                                (None, 'no answer within the wait', 3), ('ANSWERED d: B\nline 2', '', 2)]   # flow 2: 42 minutes gone; an ok on PENDING is no answer
    assert got[0][3] == 'python -X utf8 b.py decide wait -Id d -MaxMinutes 1' and not got[0][4].get('slow') and 'at once' in got[0][4]['again'] and slices == 3
    assert got[5][3] == 'date +T%s; python -X utf8 b.py decide wait -Id d -MaxMinutes 1.7' and '12 runs at most' in got[5][4]['again']


def decs(*ids):
    return [{'item': f'I-{i}', 'decisionId': i, 'question': 'q'} for i in ids]


@pytest.mark.real
def test_buildy_flow_2_one_wait_and_one_devy_for_the_answers_there_are():
    soft = {'mr': RED['mr'], 'file': 'a.js', 'severity': 'should-fix', 'problem': 'p', 'fix': 'f'}
    ans = lambda *i: {'ok': True, 'output': '\n'.join(['T1700000000', *[f'ANSWERED {x}: A' for x in i], 'PENDING dec-9 (no answer)'])}   # noqa: E731
    rep = {'build:a': built(1, needsDecision=decs('dec-1', 'dec-2', 'dec-3')), 'decide:a': [ans('dec-1', 'dec-3'), ans('dec-2')], 'resume:a': [built(1)] * 2,
           'review:a': [{'findings': [RED, soft]}, {'findings': []}], 'fix:a': built(1), 'ci:a': [ci(), ci('followups')]}
    out, labels = buildy(rep, config={'flow': 2})
    assert labels.count('resume:a') == 2 and 'missing' not in out and 'ship:a' in labels, (labels, out.get('error'))
    one, two = [c['prompt'] for c in out['calls'] if c['label'] == 'resume:a']
    assert 'decision dec-1, item I-dec-1: ANSWERED dec-1: A\n- decision dec-3' in one and 'leave them: I-dec-2 (dec-2)' in one and 'decision dec-2' in two and 'dec-9' not in one + two, one
    assert '-Id dec-1,dec-2,dec-3 ' in step(out, 'decide:a')['prompt'] and '-Id dec-2 ' in step(out, 'decide:a', 1)['prompt']
    assert labels.count('release:a') == 1 and labels.index('release:a') < labels.index('decide:a'), labels   # freed before the owner wait
    p = step(out, 'ci:a', 1)['prompt']
    assert p.index("release -Agent 'devy-a'") < p.index('devtools.py followups') < p.index('PART followups exit') and [f.get('written') for f in out['result']['followUps']] == [None], p
    none = {'ok': False, 'output': 'no decision dec-1'}
    out, labels = buildy({'build:a': built(1, needsDecision=decs('dec-1')), 'decide:a': none, 'pickup:dec-1': none, 'review:a': {'findings': [soft]}, 'followups:a': STEP}, config={'flow': 2})
    assert out['result']['deferred'][0]['reason'] == 'needs decision dec-1 (no decision record)' and step(out, 'followups:a')['agentType'] == 'steppy', out['result']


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


@pytest.mark.real
def test_buildy_refuses_a_bad_waiver_id():
    from helpers import run_workflow
    out = run_workflow('buildy.js', {'brief': 'b.md', 'mandate': ['m'], 'localWaiver': 'x', 'agents': [{'id': 'a', 'items': 'T-1', 'localWaiver': 'nope'}]}, {})
    bad = out.get('error', '')
    assert 'localWaiver (a decide id' in bad and 'agents.a.localWaiver (a decide id' in bad and not out['calls'], out
    ok = run_workflow('buildy.js', {'brief': 'b.md', 'mandate': ['m'], 'localWaiver': 'rule-local-env', 'agents': [{'id': 'a', 'items': 'T-1'}]}, {})
    assert 'localWaiver (a decide id' not in ok.get('error', ''), ok   # badId: a standing rule id is a waiver id


@pytest.mark.real
def test_buildy_reads_its_args_from_an_args_file():
    """args {argsFile} alone: its JSON is read and checked; an unreadable file is an error naming it."""
    from helpers import run_workflow
    body = {'brief': 'b.md', 'mandate': ['m'], 'agents': [{'id': 'a', 'items': 'T-1', 'localWaiver': 'nope'}]}
    out = run_workflow('buildy.js', {'argsFile': 'w/a.json'}, {'read-args': {'ok': True, 'output': '```json\n' + json.dumps(body, indent=1) + '\n```'}})
    assert 'agents.a.localWaiver (a decide id' in out.get('error', '') and [c['label'] for c in out['calls']] == ['read-args'], out
    assert 'w/a.json' in out['calls'][0]['prompt']
    out = run_workflow('buildy.js', {'argsFile': 'w/a.json'}, {'read-args': {'ok': False, 'output': 'no such file'}})
    assert 'args.argsFile w/a.json: not read (no such file)' in out.get('error', ''), out


@pytest.mark.real
def test_buildy_person_gate_approval_is_the_bare_option():
    import re, subprocess
    src = open(osp.join(osp.dirname(__file__), '..', '..', '..', 'workflows', 'buildy.js'), encoding='utf-8').read()
    line = '\n'.join(re.search(rf'^const {n} = .*$', src, re.M).group(0) for n in ('PICKED', 'PERSON_OK'))
    said = {'A: approved - go on': True, 'A': True, 'Approved.': True, 'A [Rationale: looks fine]': True, 'B: changes': False,
            'a few things: the total is wrong': False, 'A lot is broken': False, 'approve? no - the PDF': False, 'a\nfix the header': False}
    # dispute wait: A = devy, no fix (the finding is dropped); B = revy; free text = B with the owner's words
    dispute = {'A: devy - no fix: x': 'A', 'devy': 'A', 'B': 'B', 'revy - fix it': 'B', 'A lot is broken here': '', 'Both are wrong': '', 'a\nkeep the fix': ''}
    js = (f"{line}\nconst W = (s) => 'waiting\\nANSWERED d-1: ' + s\nconsole.log(JSON.stringify([{json.dumps(list(said))}.map((s) => PERSON_OK(W(s))),"
          f" {json.dumps(list(dispute))}.map((s) => (PICKED(W(s), 'A|devy') && 'A') || (PICKED(W(s), 'B|revy') && 'B') || '')]))")
    out = subprocess.run(['node', '-'], input=js, capture_output=True, text=True, timeout=60)
    assert json.loads(out.stdout) == [list(said.values()), list(dispute.values())], out.stderr
