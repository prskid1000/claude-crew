"""workflows/testy.js: every answer of the note audit becomes a row (helpers.run_workflow, the canned run of test_helpers_workflow.py).
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py --area helpers-workflow-audit. Exit codes: pytest's."""
import json

import pytest
from helpers import run_workflow
from runner.test_helpers_workflow import RUN_DIR, RUNS, STEP, TAIL, check, checks, recorded


@pytest.mark.real
def test_audit_answer_on_a_finding_becomes_its_own_check():
    """The note audit names a finding (F<n>), no check or a plain PASS: each answer is a row, never lost while the log counts it."""
    item = {**RUNS[0][0]['items'][0], 'subtasks': [{'id': 'T-1', 'name': 'n'}, {'id': 'T-10', 'name': 'm'}]}

    def run(finds, rows, new=(), base=(check('C1', 'PASS'), check('C2', 'PASS')), strong=()):
        out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], 'items': [item]},
                           {**TAIL, 'record-args': recorded(budget='{}'), 'test:F1': {**checks('F1', *base), 'findings': finds}, 'audit:F1': {'reclassify': rows, 'newDefects': list(new)},
                            'retest-strong:F1': checks('F1', *strong), 'verify:F1': {'verdicts': []}, 'close:F1': STEP})
        close = next(c['prompt'] for c in out['calls'] if c['label'] == 'close:F1')
        patch = json.loads(close.split('<<<PATCH\n')[1].split('\nPATCH>>>')[0]) if '<<<PATCH' in close else {}
        return {c['id']: c for c in patch.get('add', [])}, patch.get('set', {}), '\n'.join(out['logs'])
    skip = lambda i, **k: {'id': i, 'defect': False, 'notExercised': True, 'part': 'the DELETE half', 'reason': 'never sent', **k}
    add, _, logs = run(['DELETE of T-10 not run', 'no screen'], [skip('F1'), skip('F2', unreachable=True), skip('Q9')])
    assert add['F1n']['result'] == 'NOT_TESTED' and add['F1n']['subtask_id'] == 'T-10' and 'the DELETE half' in add['F1n']['observed'], add
    assert add['F2n']['result'] == 'FAIL' and add['F2n']['subtask_id'] == 'T-1' and add['Q9n']['result'] == 'NOT_TESTED', add
    assert '3 not exercised' in logs and 'pass 2/5' in logs and 'Q9' in logs, logs
    bug = lambda i, reason='wrong total': {'id': i, 'defect': True, 'own': True, 'reason': reason}
    add, set_, logs = run(['the total is wrong'], [bug('F1'), bug('C2')])   # a defect on a finding, and one on a plain PASS
    assert add['X1']['result'] == 'FAIL' and 'the total is wrong' in add['X1']['observed'] and set_['C2']['result'] == 'FAIL' and '2 reclassified' in logs, (add, set_, logs)
    new = {'own': True, 'screen': 's', 'what_was_done': 'w', 'observed': 'total', 'evidence': []}
    add, _, logs = run(['the total is wrong'], [bug('F1')], [{**new, 'from': 'F1'}])   # told twice: as a new defect too
    assert list(add) == ['X1'] and 'not applied: F1' in logs, (add, logs)
    assert len(run(['the total is wrong'], [bug('F1')], [new])[0]) == 2   # no link named: both rows stay
    seen = (check('C1', 'PASS'), check('3', 'FAIL', defect='own'))
    assert len(run(['the total is wrong'], [bug('F1', 'the list shows 3 rows')], base=seen)[0]) == 1
    add, _, logs = run(['the total is wrong'], [{**bug('F1'), 'sameAs': '3'}], base=seen)
    assert not add and 'not applied: F1' in logs, (add, logs)
    add, _, _ = run(['the total is wrong'], [{**bug('F1'), 'sameAs': '3', 'notExercised': True, 'part': 'the DELETE half'}], base=seen)
    assert list(add) == ['F1n'] and 'the DELETE half' in add['F1n']['observed'], add   # the defect is told, its untested part is not
    away = {'own': False, 'other': True}   # a defect of another feature closes nothing here
    add, set_, _ = run([], [{**bug('C1'), **away}], base=(check('C1', 'NOT_TESTED', cause='env-data'), check('C2', 'PASS_WITH_NOTE'), *(check(f'C{i}', 'PASS') for i in range(3, 8))),
                       strong=[check('C1', 'NOT_TESTED', cause='env-data')])
    assert add['X1']['defect'] == 'other' and 'result' not in set_.get('C1', {}), (add, set_)
    for at in ('F1', 'C2'):
        add, set_, _ = run(['x'], [{**bug(at), **away, 'notExercised': True, 'part': 'the restore half'}])
        assert add[f'{at}n']['result'] == 'NOT_TESTED' and 'other' in (set_.get('C2', {}).get('defect'), add.get('X1', {}).get('defect')), (at, add, set_)
    add, set_, _ = run(['x'], [{**bug('C1'), **away}], base=(check('C1', 'PENDING', subtask_id='T-10'), check('C2', 'PASS')))
    assert 'result' not in set_.get('C1', {}) and (add['X1']['subtask_id'], add['X1']['defect']) == ('T-10', 'other'), (add, set_)
    add, set_, _ = run(['x'], [{**bug('C2'), **away}, bug('C2')])   # told twice on one check: the task's own defect stands too
    assert (set_['C2']['defect'], add['X1']['defect']) == ('other', 'own') and set_['C2']['observed'].startswith('wrong total.'), (add, set_)
    add, _, _ = run(['the total is wrong'], [bug('F1')], [{**new, 'own': False, 'from': 'F1'}])
    assert sorted(c['defect'] for c in add.values()) == ['new', 'own'], add
    # a link counts only for the same class on the same task
    add, _, _ = run(['DELETE of T-10 gives 500'], [bug('F1')], [{**new, 'from': 'F1'}])
    assert [c['subtask_id'] for c in add.values()] == ['T-10', 'T-1'], add
    for row in (check('9', 'FAIL', defect='other'), check('9', 'FAIL', defect='own', subtask_id='T-10')):
        assert len(run(['the total of T-1 is wrong'], [{**bug('F1'), 'sameAs': '9'}], base=(check('C1', 'PASS'), row))[0]) == 1, row
    seen = (check('C1', 'PASS'), check('K1', 'FAIL', defect='own', subtask_id='T-10'))   # no task named: that of the check it names, not the first one
    assert not run(['the total is wrong'], [{**bug('F1'), 'sameAs': 'K1'}], base=seen)[0]
    assert run(['the total is wrong'], [bug('F1', 'part of K1')], base=seen)[0]['X1']['subtask_id'] == 'T-10'
    add, set_, logs = run(['x'], [bug('C2'), bug('C2', 'again')])
    assert not add and set_['C2']['result'] == 'FAIL' and 'not applied: C2 (FAIL already)' in logs, (add, set_, logs)
    _, set_, _ = run([], [bug('C1')], base=(check('C1', 'NOT_TESTED', cause='tool-down'), check('C2', 'PASS_WITH_NOTE'), check('C3', 'PASS'), check('C4', 'PASS')), strong=[check('C1', 'PASS')])
    assert set_['C1']['result'] == 'FAIL' and set_['C1']['observed'].startswith('wrong total.') and not set_['C1']['cause'], set_   # the retry never turns the audit's defect into a pass
