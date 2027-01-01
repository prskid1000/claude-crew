"""workflows/testy.js: every answer of the note audit becomes a row, every later tester joins; learny.js: its launch record; buildy.js: waits, disputes, merge answers (helpers.run_workflow, the canned run of test_helpers_workflow.py).
Usage: python -X utf8 <kit>/kitlib/tests/kit_tests.py --area helpers-workflow-audit. Exit codes: pytest's."""
import json

import pytest
from bossy.lib.launch import args_canon
from crafty.lib import process_gates
from helpers import run_workflow
from runner.test_helpers_workflow import LANES, RED, RUNS, RUN_DIR, STEP, TAIL, buildy, built, check, checks, ci, fnv, labels_of, learny_prep, merged, need, recorded, step, verdicts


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
    # N131: a new defect goes to the task of the check or finding it was seen in, else the task its text names, else the first
    add, _, _ = run(['DELETE of T-10 gives 500'], [bug('F1')], [{**new, 'from': 'F1'}])
    assert [c['subtask_id'] for c in add.values()] == ['T-10'], add   # the same defect on the same task: one row
    two = (check('C1', 'PASS'), check('C2', 'PASS_WITH_NOTE', subtask_id='T-10'))
    for x, want in (({'source': 'C2'}, 'T-10'), ({'source': 'F1'}, 'T-10'), ({'observed': 'T-10 lists nothing'}, 'T-10'), ({}, 'T-1')):
        assert run(['T-10 is slow'], [], [{**new, **x}], base=two)[0]['X1']['subtask_id'] == want, x
    # a link counts only for the same class on the same task
    add, _, _ = run(['the total is wrong'], [bug('F1', 'T-10 shows 0')], [{**new, 'from': 'F1'}])
    assert [c['subtask_id'] for c in add.values()] == ['T-10', 'T-1'], add
    for row in (check('9', 'FAIL', defect='other'), check('9', 'FAIL', defect='own', subtask_id='T-10')):
        assert len(run(['the total of T-1 is wrong'], [{**bug('F1'), 'sameAs': '9'}], base=(check('C1', 'PASS'), row))[0]) == 1, row
    seen = (check('C1', 'PASS'), check('K1', 'FAIL', defect='own', subtask_id='T-10'))   # no task named: that of the check it names, not the first one
    assert not run(['the total is wrong'], [{**bug('F1'), 'sameAs': 'K1'}], base=seen)[0]
    for i, said in (('3', 'the list shows 3 rows'), ('total', 'the total is wrong')):   # a plain word that is also a check id names no check
        assert run([said], [bug('F1', 'wrong')], base=(check('C1', 'PASS'), check(i, 'PASS', subtask_id='T-10')))[0]['X1']['subtask_id'] == 'T-1', i
    assert run(['the total is wrong'], [bug('F1', 'part of K1')], base=seen)[0]['X1']['subtask_id'] == 'T-10'
    assert run(['x'], [bug('F1', 'part of K1')], base=(check('C1', 'PASS'), check('K1', 'FAIL', defect='own', subtask_id='T-99')))[0]['X1']['subtask_id'] == 'T-1'   # a check of no task of this package
    add, _, _ = run(['T-1 is slow'], [{**bug('F1'), 'task': 'T-10'}], [{**new, 'source': 'C1', 'task': 'T-10', 'observed': 'no menu'}, {**new, 'source': 'C2', 'task': 'T-77'}])   # N644: the task the audit gives wins, an unknown one does not
    assert [c['subtask_id'] for c in add.values()] == ['T-10', 'T-10', 'T-1'], add
    add, set_, logs = run(['x'], [bug('C2'), bug('C2', 'again')])
    assert not add and set_['C2']['result'] == 'FAIL' and 'not applied: C2 (FAIL already)' in logs, (add, set_, logs)
    _, set_, _ = run([], [bug('C1')], base=(check('C1', 'NOT_TESTED', cause='tool-down'), check('C2', 'PASS_WITH_NOTE'), check('C3', 'PASS'), check('C4', 'PASS')), strong=[check('C1', 'PASS')])
    assert set_['C1']['result'] == 'FAIL' and set_['C1']['observed'].startswith('wrong total.') and not set_['C1']['cause'], set_   # the retry never turns the audit's defect into a pass


@pytest.mark.real
def test_what_a_retry_adds_is_audited_too():
    """N565: a defect hidden in the stronger try's note is found; what the first audit heard is not asked again."""
    first = {**checks('F1', check('C1', 'PASS_WITH_NOTE', observed='old note'), check('C2', 'NOT_TESTED', cause='env-data'), *(check(f'P{i}', 'PASS') for i in range(5))), 'findings': ['old finding']}
    again = {**checks('F1', check('C2', 'PASS_WITH_NOTE', observed='answers 500 at times')), 'findings': ['new finding']}
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **RUNS[0][0]},
                       {**TAIL, 'record-args': recorded(budget='{}'), 'test:F1': first, 'audit:F1': {'reclassify': [], 'newDefects': []}, 'retest-strong:F1': again,
                        'audit-retry:F1': {'reclassify': [{'id': 'C2', 'defect': True, 'own': True, 'reason': 'a 500'}, {'id': 'F1', 'defect': True, 'own': True, 'reason': 'r'}], 'newDefects': []},
                        'verify:F1': {'verdicts': []}, 'close:F1': STEP})
    by = {c['label']: c['prompt'] for c in out['calls']}
    lost = one_testy({'test:F1': first, 'retest-strong:F1': again, 'audit-retry:F1': [None, NONE_TOLD], 'verify:F1': {'verdicts': []}})[2]   # the first audit never answered, the second one once
    assert 'old note' in next(c['prompt'] for c in lost if c['label'] == 'audit-retry:F1') and any(c['label'] == 'audit-retry:F1~retry1' for c in lost)
    assert 'answers 500' in by['audit-retry:F1'] and 'F1: new finding' in by['audit-retry:F1'] and 'old note' not in by['audit-retry:F1'] and 'old finding' not in by['audit-retry:F1'], by['audit-retry:F1']
    patch = json.loads(by['close:F1'].split('<<<PATCH\n')[1].split('\nPATCH>>>')[0])
    assert patch['set']['C2']['result'] == 'FAIL' and 'new finding' in patch['add'][0]['observed'], patch


def one_testy(replies, args=RUNS[0][0], config=None, **k):
    """One item F1 on canned replies -> (result, rows by id of the published patch, all calls, logs)."""
    out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args, **k}, {**TAIL, 'record-args': recorded(config, '{}'), 'close:F1': STEP, 'hold:F1': STEP, **replies})
    send = next((c['prompt'] for c in out['calls'] if c['label'] in ('close:F1', 'hold:F1') and '<<<PATCH' in c['prompt']), '')
    patch = json.loads(send.split('<<<PATCH\n')[1].split('\nPATCH>>>')[0]) if send else {}
    return out['result'], {**{c['id']: c for c in patch.get('add', [])}, **patch.get('set', {}), **patch.get('top', {})}, out['calls'], out['logs']


OPEN = check('C2', 'NOT_TESTED', cause='env-data', env_fix='seed')
NONE_TOLD = {'reclassify': [], 'newDefects': []}


@pytest.mark.real
@pytest.mark.parametrize('second', ['handoff', 'retest', 'retest-strong'])
def test_every_later_tester_joins_the_item_the_same_way(second):
    """N145, N379, N485: his own X1, the data he made, the settings he changed and both forms of one check stay, whoever he is."""
    pad = [check(f'P{i}', 'PASS') for i in range(9 if second != 'retest' else 1)]
    first = {**checks('F1', *pad, check('X1', 'FAIL', defect='new', observed='wrong total'), *([] if second == 'handoff' else [OPEN])), 'data_created': ['order 1'], 'setup_changes': ['flag a on']}
    if second == 'handoff':
        first['handoff'] = 'h.md'
    more = {**checks('F1', check('C2', 'PASS'), check('C2', 'FAIL', defect='own', observed='second form'), check('X1', 'FAIL', defect='new', observed='no menu')), 'data_created': ['order 2'], 'setup_changes': ['flag b on'], 'findings': ['slow']}
    res, rows, calls, _ = one_testy({'test:F1': first, f'{second}:F1': more, 'audit:F1': NONE_TOLD, 'audit-retry:F1': NONE_TOLD, 'verify:F1': {'verdicts': []}})
    fails = sorted(c['observed'].split(' (')[0] for c in [*rows.values(), {'result': 'FAIL', 'observed': 'wrong total'}] if isinstance(c, dict) and c.get('result') == 'FAIL')
    assert fails == ['no menu', 'second form', 'wrong total'] and rows['C2']['result'] == 'PASS', rows
    assert rows['data_created'] == ['order 1', 'order 2'] and rows['setup_changes'] == ['flag a on', 'flag b on'] and rows['findings'] == ['slow'], rows
    assert res['held'] == [] and res['results'][0]['made'] == ['order 1', 'order 2'], res
    if second == 'handoff':   # what he says of a check already closed or failed is kept too
        first['checks'] += [check('C1', 'PASS'), check('C3', 'PASS'), check('C4', 'FAIL', defect='own', observed='form a')]
        more['checks'] = [OPEN | {'id': 'C1'}, check('C3', 'PASS_WITH_NOTE', observed='500 at times'), check('C4', 'FAIL', defect='own', observed='form b')]
        _, rows, calls, _ = one_testy({'test:F1': first, 'handoff:F1': more, 'audit:F1': NONE_TOLD, 'verify:F1': {'verdicts': []}, 'retest-strong:F1': checks('F1', OPEN | {'id': 'C1b'})})
        said = [c['prompt'] for c in calls if c['label'] == 'audit:F1'][0]
        assert '500 at times' in said and any(c.get('result') == 'NOT_TESTED' for c in rows.values() if isinstance(c, dict)), rows
        assert 'form a' in rows['C4']['observed'] and 'form b' in rows['C4']['observed'], rows
        forms = [OPEN | {'id': 'C5'}, check('C5', 'PASS')]
        for two in (forms, forms[::-1], *([OPEN | {'id': 'C5', k: o} for o in ('List', 'Edit')] for k in ('screen', 'case', 'what_was_done'))):   # two forms of one check from one tester: the untested one stays
            _, rows, calls, _ = one_testy({'test:F1': {**checks('F1', *pad, check('C3', 'PASS_WITH_NOTE', observed='label odd')), 'handoff': 'h.md'}, 'handoff:F1': checks('F1', *two, check('C3', 'PASS_WITH_NOTE', observed='500 at times')),
                                           'audit:F1': NONE_TOLD, 'verify:F1': {'verdicts': []}, 'retest-strong:F1': checks('F1', OPEN | {'id': 'C5'})})
            assert 'NOT_TESTED' in json.dumps(rows) and ('List' not in two[0].values() or all(w in json.dumps(rows) for w in ('List', 'Edit'))) and all(n in next(c['prompt'] for c in calls if c['label'] == 'audit:F1') for n in ('label odd', '500 at times')), rows


@pytest.mark.real
@pytest.mark.parametrize('second', ['retest-strong', 'envfix-retest'])
@pytest.mark.parametrize('two', [('C2', 'NOT_TESTED', 'C2', 'PASS'), ('C2', 'PASS', 'C2', 'NOT_TESTED'), ('C2', 'PASS', 'C2b', 'NOT_TESTED'), ('C2', 'PASS', 'C2b', 'PASS_WITH_NOTE')])
def test_no_form_of_an_open_check_is_lost(second, two):
    """Two forms of one check from a later tester, in either order, under one id or two: both rows are in the results (the patch holds only what changed)."""
    rs = [OPEN | {'id': i} if r == 'NOT_TESTED' else check(i, r, observed=f'seen {r}') for i, r in (two[:2], two[2:])]
    first = checks('F1', *(check(f'P{i}', 'PASS') for i in range(9)), OPEN)
    replies = {'test:F1': first, 'audit:F1': NONE_TOLD, 'audit-retry:F1': NONE_TOLD, 'verify:F1': {'verdicts': []}, 'retest-strong:F1': checks('F1', OPEN)}
    if second == 'envfix-retest':
        replies |= {'envfix-ask:F1': [{'ok': True, 'output': 'ASKED envfix-abc'}, {'ok': False, 'output': 'off'}], 'envfix-wait:F1': {'ok': True, 'output': 'ANSWERED envfix-abc: done: seeded'}}
    _, rows, calls, _ = one_testy({**replies, f'{second}:F1': checks('F1', *rs)}, args={**RUNS[0][0], **({'localEnv': 'dev'} if second == 'envfix-retest' else {})})
    got = [c['result'] for k, c in {'C2': OPEN, **rows}.items() if k.startswith('C2') and isinstance(c, dict)]
    assert f'{second}:F1' in [c['label'] for c in calls] and sorted(got) == sorted((two[1], two[3])), (rows, [c['label'] for c in calls])


@pytest.mark.real
def test_each_form_is_answered_under_its_own_number():
    """C2 passed, its other form C2b open: answers for both close C2b once; a second X1 that is no FAIL gets the next number."""
    first = {**checks('F1', *(check(f'P{i}', 'PASS') for i in range(9)), check('C2', 'PASS'), OPEN | {'id': 'C2b', 'guideId': 'C2'}, check('X1', 'FAIL', defect='new', observed='wrong total')), 'handoff': 'h.md'}
    more = checks('F1', check('C2', 'PASS'), check('C2b', 'PASS', observed='edit works'), check('X1', 'PASS_WITH_NOTE', observed='slow at times'), check('X1', 'PASS_WITH_NOTE', observed='slow at times'))
    _, rows, _, _ = one_testy({'test:F1': first, 'handoff:F1': more, 'audit:F1': NONE_TOLD, 'verify:F1': {'verdicts': []}})
    assert rows['C2b']['result'] == 'PASS' and rows['C2b']['observed'] == 'edit works' and rows['X2']['observed'] == 'slow at times' and not [k for k in rows if k in ('C2bb', 'C2c', 'X3')], rows
    seen = [check('C2', 'PASS', screen='List'), OPEN | {'id': 'C2b', 'guideId': 'C2', 'screen': 'Edit'}]
    swap = [OPEN | {'screen': 'Edit'}, check('C2b', 'PASS', screen='List')]   # the numbers swapped, the same words: the untested form stays open
    _, rows, _, _ = one_testy({'test:F1': {**first, 'checks': first['checks'][:9] + seen}, 'handoff:F1': checks('F1', *swap), 'audit:F1': NONE_TOLD, 'verify:F1': {'verdicts': []}, 'retest-strong:F1': checks('F1')})
    assert [c for c in rows.values() if isinstance(c, dict) and c.get('result') == 'NOT_TESTED' and c['screen'] == 'Edit'], rows


@pytest.mark.real
def test_a_handoff_nobody_finished_holds_the_item():
    """N381: the checks a tester left for the next one are tested once more, else the item is held and named, never 'pass 1/1'."""
    left = {**checks('F1', check('C1', 'PASS')), 'handoff': 'h.md'}
    for hand, conf, tries in ([None, None], {}, 2), ([], {}, 2), ([left, left], {'maxHandoffs': {'testy': 1}}, 2):
        res, _, calls, logs = one_testy({'test:F1': left, 'handoff:F1': hand}, config=conf)
        got = [c['label'] for c in calls]
        assert got.count('handoff:F1') == tries and 'hold:F1' in got and 'close:F1' not in got, got
        assert [h['code'] for h in res['held']] == ['F1'] and 'handoff not finished' in res['held'][0]['why'] and 'h.md' in res['held'][0]['why'], res
    res, _, calls, _ = one_testy({'test:F1': left, 'handoff:F1': [None, checks('F1', check('C2', 'PASS'))]})   # the second one answers
    assert res['held'] == [] and 'close:F1' in [c['label'] for c in calls]


@pytest.mark.real
@pytest.mark.parametrize('at', ['retest-strong', 'envfix-retest', 'verify'])
def test_a_stop_ends_the_item_at_every_later_tester(at):
    """N482: a stopped item is neither published, held nor asked an env fix for, so the owner's start tests it again."""
    halt = {'code': 'F1', 'skipped': True, 'reason': 'seat: STOP (owner)', 'checks': [], 'verdicts': []}
    row = check('C3', 'FAIL', defect='own') if at == 'verify' else OPEN
    args = {**RUNS[0][0], **({'localEnv': 'dev'} if at == 'envfix-retest' else {})}
    replies = {'test:F1': checks('F1', *(check(f'P{i}', 'PASS') for i in range(5)), row), 'retest-strong:F1': checks('F1', OPEN), 'envfix-ask:F1': {'ok': True, 'output': 'ASKED envfix-abc'},
               'envfix-wait:F1': {'ok': True, 'output': 'ANSWERED envfix-abc: done: seeded'}}
    res, _, calls, _ = one_testy({**replies, f'{at}:F1': halt}, args)
    got = [c['label'] for c in calls]
    assert f'{at}:F1' in got and not {'close:F1', 'hold:F1'} & set(got) and res['results'][0]['skipped'] and res['held'] == [], got


@pytest.mark.real
def test_a_broken_run_is_named_and_only_published_items_data_is_dropped():
    """N566: a held item stands in the result with its why. N144: test data goes when its item is published, not while a retest needs it."""
    items = [{'code': c, 'title': c, 'guideFile': 'g.md', 'subtasks': [{'id': 'T-1', 'name': 'n'}]} for c in ('F1', 'F2')]
    dead = {**checks('F1', OPEN), 'data_created': ['order held']}
    config = {'steps': {'_': {'steps.test.dataCleanup': 'on'}, 'by': {}}}
    res, _, calls, _ = one_testy({'test:F1': dead, 'retest:F1': dead, 'retest-strong:F1': dead, 'test:F2': {**checks('F2', check('C1', 'PASS')), 'data_created': ['order done']}, 'close:F2': STEP, 'data-cleanup': STEP},
                              {'items': items}, config)
    assert [h['code'] for h in res['held']] == ['F1'] and 'broken run' in res['held'][0]['why'] and res['unpublished'] == [], res
    clean = next(c['prompt'] for c in calls if c['label'] == 'data-cleanup')
    assert 'order done' in clean and 'order held' not in clean, clean


@pytest.mark.real
def test_learny_starts_only_on_a_whole_launch_record():
    """N481: a stop, or a settings line that is cut or missing, never runs on with every switch on."""
    go = lambda first, again=None: run_workflow('learny.js', {'kitDir': '/ws/.claude'}, {'prep': {**learny_prep(), 'record': first}, **({'prep-retry': again} if again else {}), 'judge': verdicts(rejected=['no'])})  # noqa: E731
    stop = 'STOPPED: launch of learny-3 not done: all work. Only the owner\'s word starts it again: "start"'
    out = go(stop)
    assert labels_of(out) == ['prep'] and out['result']['report'] == stop, out
    whole = learny_prep()['record']
    for bad in ('', 'RECORDED learny.js learny-3', whole.rsplit('\n', 1)[0], whole.replace('CONFIG {', 'CONFIG {"x":1,')):
        assert labels_of(go(bad, learny_prep())) == ['prep', 'prep-retry', 'judge'], bad
        out = go(bad, {**learny_prep(), 'record': bad})
        assert labels_of(out) == ['prep', 'prep-retry'] and 'failed twice' in out['result']['report'], (bad, out)


# ---- workflows/buildy.js: what a wait, a dispute or a silent step leaves
OFF = {'steps': {'_': {'steps.dev.debate': 'off'}, 'by': {}}}
U = 'https://h/g/api/-/merge_requests/%d'
DEC9 = {'decide:a': [{'ok': True, 'output': 'DECISION dec-9'}] * 2}


def finding(mr=U % 1, line=1, sev='blocking', **k):
    return {'mr': mr, 'file': 'src/a.ts', 'line': line, 'severity': sev, 'problem': f'p{line}', 'fix': 'f', **k}


def silent(label):
    return {x: [None] * 3 for x in (label, label + '@redo', label + '@redo2')}


@pytest.mark.real
@pytest.mark.parametrize('replies,agent', [
    (silent('review:a'), {}),
    ({**silent('review:a'), 'review:a': [{'findings': [finding()]}, None], 'fix:a': built(1)}, {}),
    (silent('migration-review:a'), {'migrations': True}),
    ({'review:a': [{'findings': [finding()]}] * 4, 'fix:a': [built(1)] * 3, **DEC9}, {}),
], ids=['reviewer', 'second-review', 'migration-reviewer', 'open-after-the-last-round'])
def test_buildy_never_ships_what_no_reviewer_passed(replies, agent):
    out, labels = buildy({'ci:a': [ci()] * 4, **replies}, config=OFF, agents=[{'id': 'a', 'items': 'T-1', **agent}])
    assert 'ship:a' not in labels and out['result']['openFindings'], (labels, out.get('error'))


@pytest.mark.real
def test_buildy_a_silent_merge_or_ship_step_is_said():
    got = buildy({**silent('ship:a')}, config=OFF)[0]['result']
    assert ['Merge state unknown' in f['problem'] for f in got['openFindings']] == [True], got['openFindings']
    got = buildy({'build:a': built(1, mrs=[])}, config=OFF)[0]['result']   # done items, no merge request
    assert 'no merge request for 1 done item(s)' in got['blocked'][0]['why'] and '/w1' in got['blocked'][0]['why'], got['blocked']
    assert 'no merge request' in buildy({'build:a': built(0, mrs=[])}, config=OFF)[0]['result']['blocked'][0]['why']
    no_mr = {'steps': {**OFF['steps'], '_': {**OFF['steps']['_'], 'steps.dev.mr': 'off'}}}
    assert not buildy({'build:a': built(1, mrs=[])}, config={**OFF, **no_mr})[0]['result']['blocked']


@pytest.mark.real
def test_buildy_the_next_call_stands_alone():
    """A batch: the producer first; the area put off gets a note for it, and no old args file."""
    ag = [{'id': 'b', 'items': 'T-2', 'dependsOn': ['a']}, {'id': 'a', 'items': 'T-1'}]
    tasks = {'ok': True, 'output': f"TASKS DONE\nSUM {fnv('TASKS DONE')}"}
    out, labels = buildy({'record-tasks': tasks}, agents=ag, batch=1, argsFile='old.args.json')
    nxt = out['result']['next']['args']
    assert 'build:a' in labels and 'argsFile' not in nxt and [g['id'] for g in nxt['agents']] == ['b'], (labels, nxt)
    assert nxt['agents'][0]['dependsOn'] == [] and 'Depends on a, not in this run' in nxt['agents'][0]['note'], nxt
    assert process_gates.stated_order(['a', 'b'], {'b': []}, {'b': nxt['agents'][0]['note']})['b'] == ['a']   # the merge gate reads the order
    canon = args_canon({'brief': 'b.md', 'mandate': ['m'], 'kitDir': '/ws/.claude', 'phases': False, 'agents': ag, 'batch': 1})
    assert step(out, 'record-args')['prompt'].split('-Canon ')[1].startswith(canon)   # of the list order as launched, else launch -Self prints MISMATCH
    out, _ = buildy({'spike': {'ok': False, 'output': 'Q1 open'}}, config=OFF, agents=ag, batch=1, openQuestions=['q'])
    assert len(out['result']['next']['args']['agents']) == 2, out['result']


@pytest.mark.real
def test_buildy_waits_once_for_every_open_answer():
    """Two env fixes and a decision: one wait names all; each answer goes on when it is there, none waits for another."""
    env = [{'item': f'I-{i}', 'envFixId': f'env-{i}', 'need': 'p'} for i in (1, 2)]
    said = lambda *ids: {'ok': True, 'output': '\n'.join(f'ANSWERED {i}: done' for i in ids)}
    out, labels = buildy({'build:a': need('dec-1', needsEnvFix=env), 'envfix:a': [said('env-1'), said('dec-1'), said('env-2')], 'decide:a': said('dec-1'),
                          'envfix-resume:a': [built(1), built(1)], 'resume:a': built(1), 'release:a': [{'ok': True, 'output': 'ok'}] * 9}, config={**OFF, 'flow': 2})
    waits = [c['prompt'] for c in out['calls'] if c['label'] == 'envfix:a']
    assert ['-Id env-1,env-2,dec-1 ' in waits[0], '-Id env-2,dec-1 ' in waits[1], '-Id env-2 ' in waits[2]] == [True] * 3, (labels, waits)
    order = [x for x in labels if x in ('envfix-resume:a', 'resume:a', 'ship:a')]
    assert order == ['envfix-resume:a', 'resume:a', 'envfix-resume:a', 'ship:a'] and not out['result']['deferred'], (labels, out['result']['deferred'])
    assert 'Not fixed yet, leave them: I-2 (env-2)' in step(out, 'envfix-resume:a')['prompt'] and len(out['result']['envFixes']) == 2
    more = lambda n: built(1, needsEnvFix=[{'item': f'I-{i}', 'envFixId': f'env-{i}', 'need': 'p'} for i in (2, n)])
    out, labels = buildy({'build:a': built(1, needsEnvFix=env), 'envfix:a': [said('env-1'), said('env-3'), said('env-2')], 'envfix-resume:a': [more(3), more(4), built(1)],
                          'release:a': [{'ok': True, 'output': 'ok'}] * 9}, config={**OFF, 'flow': 2})
    assert [d['id'] for d in out['result']['deferred']] == ['I-4'], (labels, out['result']['deferred'])   # the cap ends the new request, not the one still waited for
    red = built(1, localTest={'status': 'FAIL', 'env': 'e', 'rounds': 1, 'failing': ['G1'], 'goalsDoc': 'g'})
    out, labels = buildy({'build:a': built(1, needsEnvFix=env), 'envfix:a': [said('env-1')] + [{'ok': True, 'output': 'no decision env-2'}] * 4, 'envfix-resume:a': red, 'local:a': built(1),
                          'pickup:env-2': {'ok': False, 'output': 'PENDING'}, 'release:a': [{'ok': True, 'output': 'ok'}] * 9}, config={**OFF, 'flow': 2})
    assert 'local:a' in labels and 'ship:a' in labels and [f['envFixId'] for f in out['result']['envFixes']] == ['env-1', 'env-2'], (labels, out['result'])   # the fix rounds run once no env fix is open
    late = {**red, 'needsEnvFix': [{'item': 'I-3', 'envFixId': 'env-3', 'need': 'p'}]}   # a new one nobody answers: the rounds still run, in both flows
    for flow in (1, 2):
        _, labels = buildy({'build:a': built(1, needsEnvFix=env[:1]), 'envfix:a': [said('env-1')] + [{'ok': False, 'output': 'no decision env-3'}] * 4, 'envfix-resume:a': late, 'local:a': built(1),
                            'pickup:env-3': {'ok': False, 'output': 'PENDING'}, 'release:a': [{'ok': True, 'output': 'ok'}] * 9}, config={**OFF, 'flow': flow})
        assert 'local:a' in labels, (flow, labels)
    nine = [{'item': f'I-{i}', 'envFixId': f'env-{i}', 'need': 'p'} for i in range(1, 10)]   # one by one: a wait for the rest is no new round
    out, labels = buildy({'build:a': built(1, needsEnvFix=nine), 'envfix:a': [said(f'env-{i}') for i in range(1, 10)], 'envfix-resume:a': [red] * 9, 'local:a': built(1),
                          'release:a': [{'ok': True, 'output': 'ok'}] * 12}, config={**OFF, 'flow': 2})
    assert 'local:a' in labels and not out['result']['deferred'], (labels, out['result']['deferred'])
    none = [{'ok': True, 'output': 'no decision env-1'}] * 4
    out, labels = buildy({'build:a': {**red, 'needsEnvFix': env[:1]}, 'envfix:a': [said('env-9')] * 3 + none, 'local:a': built(1),
                          'pickup:env-1': {'ok': False, 'output': 'PENDING'}, 'release:a': [{'ok': True, 'output': 'ok'}] * 9}, config={**OFF, 'flow': 2})
    assert labels.count('envfix:a') == 1 and 'local:a' in labels and [d['id'] for d in out['result']['deferred']] == ['I-1'], (labels, out['result']['deferred'])   # an answer for no asked id: no new wait
    ask = [need(f'dec-{i}') for i in range(12)]   # I-2 done without its fix: the cap of 8 rounds counts again
    out, labels = buildy({'build:a': built(1, needsEnvFix=env), 'envfix:a': [said('env-1')] + none, 'envfix-resume:a': {**ask[0], 'done': ['T-1', 'I-2'], 'needsEnvFix': []}, 'decide:a': [said(f'dec-{i}') for i in range(12)],
                          'resume:a': ask[1:], 'release:a': [{'ok': True, 'output': 'ok'}] * 30}, config={**OFF, 'flow': 2})
    assert labels.count('resume:a') < 9 and out['result']['deferred'], labels
    past = {'skip': ['build', 'review', 'ci', 'merge'], 'mrs': [{**merged(1)['mrs'][0], 'merged': True}], 'loop': {'status': 'FAIL', 'rounds': 1, 'failing': ['G1']}, 'answers': []}   # all merged: only its document was left
    out, labels = buildy({'postmerge:a': built(1, needsEnvFix=env[:1]), 'envfix:a': none, 'local:a': built(1), 'pickup:env-1': {'ok': False, 'output': 'PENDING'}, 'release:a': [{'ok': True, 'output': 'ok'}] * 9},
                         mode='resume', resume={'a': past}, config={'steps': {'_': {'steps.dev.debate': 'off', 'steps.dev.local': 'block'}, 'by': {}}, 'flow': 2})
    assert 'postmerge:a' in labels and 'envfix:a' in labels and 'local:a' not in labels, (labels, out['logs'])


@pytest.mark.real
@pytest.mark.parametrize('name,heard', [('F2', 2), ('api!1 src/a.ts:12', 12), ('src/a.ts:12: null not handled', 12), ('src/a.ts:1', 0), ('the null check', 0)])
def test_buildy_a_dispute_is_heard_by_number_or_place(name, heard):
    line = heard or 12
    rows = [finding(line=7), finding(line=line)]
    out, labels = buildy({'review:a': [{'findings': rows}, {'findings': []}], 'fix:a': built(1, disputes=[{'finding': name, 'evidence': 'e'}]), 'ci:a': [ci()] * 3,
                          'dispute:a': {'answers': [{'finding': 'F1', 'verdict': 'withdrawn', 'evidence': 'e2'}]}}, config=OFF)
    assert f'- F2 {U % 1} src/a.ts:{line}: p{line}' in step(out, 'fix:a')['prompt']
    assert ('dispute:a' in labels) == bool(heard) and any('contests' in x and 'WARNING' in x for x in out['logs']) == (not heard), (labels, out['logs'])
    if heard:
        again = step(out, 'review:a', 1)['prompt'].split('RE-REVIEW')[1]
        assert f'src/a.ts:{line}' in again.split('Settled in a dispute')[1] and f'src/a.ts:{line}:' not in again.split('Settled in a dispute')[0], again


@pytest.mark.real
@pytest.mark.parametrize('name', ['api!12', 'api!12:', 'web!3;api!12', f'[api!12]({U % 12})', f'{U % 12}.', f'`{U % 12}`', f'<{U % 12}>', f'{U % 12}:src/a.ts'])
def test_buildy_a_follow_up_with_the_short_name_goes_to_its_own_mr(name):
    two = built(1, mrs=[{'url': U % n, 'repo': 'api', 'merged': False} for n in (1, 12)])
    out, _ = buildy({'build:a': two, 'review:a': {'findings': [finding(name, sev='should-fix'), finding('g/api!1', line=2, sev='nit')]}, 'followups:a': {'ok': True, 'output': 'ok'}}, config=OFF)
    text = step(out, 'followups:a')['prompt']
    assert [f['mr'] for f in json.loads(text.split('<<<JSON\n')[1].split('\nJSON>>>')[0])] == [U % 12], text
    assert any(f'{U % 1}: no finding(s)' in x for x in out['logs']) and any(f'{U % 12}: should-fix' in x for x in out['logs']), out['logs']


LONG = {'cap': 100, 'estimate': 200, 'stopAt': 0.8}
ONE = RUNS[0][0]['items'][0]


def canned_testy(replies, config=None, budget='{}', **args):
    a = {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], 'items': [ONE], **args}
    return run_workflow('testy.js', a, {**TAIL, 'record-args': recorded(config, budget), **replies})


@pytest.mark.real
def test_testy_the_next_call_repeats_the_settings_and_is_never_refused_again():
    """N385, N386: the run's own switches travel; one item over the line gets no next call."""
    two = [{**ONE, 'code': c} for c in ('F1', 'F2')]
    opts = {'steps': {'test': {'retest': 'off'}}, 'stepsDecision': 'dec-4', 'runtimeDir': '/rt', 'batch': 2}
    got = canned_testy({}, budget=json.dumps(LONG), items=two, **opts)['result']
    assert got['refused'] and got['next']['args']['batch'] == 1 and {k: got['next']['args'].get(k) for k in opts} == {**opts, 'batch': 1}, got
    got = canned_testy({}, budget=json.dumps(LONG))
    assert got['result'] == {'refused': True, 'estimate': 200, 'cap': 100, 'unsplittable': True} and 'split the guide or raise the cap' in '\n'.join(got['logs']), got


@pytest.mark.real
def test_testy_names_every_item_that_was_not_tested():
    """N387 a full memory comes back, ALREADY and STOP do not; N489 no device; N488 a follow-up nobody wrote down, an unknown code."""
    skip = lambda why: {**checks('F1'), 'skipped': True, 'reason': why}
    for why, again in (('FAILED memory gate: 91 % used', ['F1']), ('seat: ALREADY tested by pokey-2', None), ('seat: STOP by the owner', None), ('STOP (owner stopped the run)', None)):
        got = canned_testy({'test:F1': skip(why)})['result']
        assert (got.get('next') or {'args': {}})['args'].get('only') == again, (why, got)
    phone = {**ONE, 'code': 'L1', 'lane': 'app'}
    got = canned_testy({'test:F1': checks('F1', check('C1', 'PASS')), 'audit:F1': NONE_TOLD, 'close:F1': STEP}, {'qaLanes': LANES}, items=[{**ONE, 'lane': 'web'}, phone], devices='none', localEnv='dev')['result']
    assert [(r['code'], 'needs a phone' in r['reason']) for r in got['results'] if r.get('skipped')] == [('L1', True)] and 'next' not in got, got
    for said, tries, left in (([{'ok': False, 'output': 'x'}, STEP], 2, []), ([{'ok': False, 'output': 'x'}, None], 2, ['L1W']), ([STEP], 1, [])):
        args, seen = RUNS[1][:2]
        out = canned_testy({**seen, 'add-followups': said[0], 'add-followups~retry1': (said[1:] or [None])[0]}, **args)
        assert sum(c['label'].startswith('add-followups') for c in out['calls']) == tries, out['calls']
        assert [r['code'] for r in out['result']['results'] if 'no follow-up item' in str(r.get('reason'))] == left, out['result']
    assert 'args.only names F9' in canned_testy({}, only=['F1', 'F9'])['error']


@pytest.mark.real
def test_testy_retests_only_after_a_fix_that_is_done():
    """N487: 'not now' is no fix: no retest, the coordinator's word is in the result."""
    args, seen = RUNS[1][:2]
    for said, again in (('not now', False), ('done: seeded', True)):
        out = run_workflow('testy.js', {'runDir': RUN_DIR, 'kitDir': '/ws/.claude', 'mandate': ['m'], **args}, {**seen, 'envfix-wait:L1': [{'ok': True, 'output': f'ANSWERED envfix-abc: {said}'}] * 2})
        assert any(c['label'] == 'envfix-retest:L1@p1' for c in out['calls']) == again and ('coordinator: not now' in json.dumps(out['result'])) != again, out['result']


@pytest.mark.real
def test_testy_the_learn_step_gets_one_short_row_per_item():
    """N568: 22 items of a big run fit; what does not is named."""
    two = [{**ONE, 'code': c} for c in ('F1', 'F2')]
    big = [check(f'C{i}', 'PASS', observed='fine ' * 400) for i in range(40)]
    rep = {k: v for c in ('F1', 'F2') for k, v in {f'test:{c}': {**checks(c, *big, check('X', 'FAIL', defect='own', observed=f'wrong {c}')), 'handoff': 'h.md'}, f'hold:{c}': STEP}.items()}   # no next tester came: held, its checks are in the result
    text = next(c['prompt'] for c in canned_testy(rep, items=two)['calls'] if c['label'] == 'learn')
    assert 'wrong F1' in text and 'wrong F2' in text and 'fine fine' not in text and len(text) < 9000 and 'LEFT OUT' not in text, (len(text), text[-500:])


@pytest.mark.real
@pytest.mark.parametrize('wf', ['learny.js', 'tidy.js'])
def test_learny_outlives_a_usage_limit_and_a_silent_last_step(wf):
    """N388: a usage limit takes the next model up, unless one is named. N490: the landing job's own record says how a silent ship step ended."""
    go = lambda steps, **k: run_workflow(wf, {'kitDir': '/ws/.claude', **k}, {'prep': learny_prep(), 'judge': verdicts(rejected=['no'], sha='abc1234'), 'review': {'findings': []}, **steps})
    full = {'__throw': 'You have hit your usage limit'}
    for named, want in (({}, True), ({'model': 'opus'}, False)):
        labels = labels_of(go({'judge': full, 'judge@up': verdicts(rejected=['no'])}, **named))
        assert ('judge@up' in labels) == want, labels
    dead = {f'ship{x}': None for x in ('', '@redo', '@redo2', '~retry1', '~retry2')}
    for line, held in (('LAND BOARDED #1', False), ('WAIT tests run', False), ('RED kit_tests', True), ('WAIT learny ship: HEAD moved under the running job, which ends NOT READY', True)):
        got = go({**dead, 'ship-end': {'ok': not held, 'output': f'x\n{line}'}})
        last = ' '.join(got['result']['rejected'])
        assert 'ship-end' in labels_of(got) and ('the next /learny goes on with it' in last) == held and (line in ' '.join(got['result']['applied'])) != held, got['result']
        assert not held or line in last, last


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
