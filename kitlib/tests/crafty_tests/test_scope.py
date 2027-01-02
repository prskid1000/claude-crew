"""scope (crafty/lib/scope.py): area globs, the post-hoc WATCH, the -Mrs plan, the scope word (spec merge, tracker statuses: test_task_items.py).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area scope. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt, importlib.util, json, re
import os.path as osp

import pytest


# ---- area scope: globs, post-hoc WATCH, -Mrs plan, the scope word
@pytest.fixture
def scope_env(kit_env, monkeypatch, capsys):
    from _kit import host as khost, log
    from crafty.lib import scope as sc
    g = ['rm/api/cypress/**', 'rm/api/package.json']
    calls = []

    def invoke(v, a=None, no_memo=False):
        calls.append(v)
        if v == 'mr.changes':
            return {'changes': [{'new_path': 'rm/api/cypress/e2e/a.cy.js'}, {'new_path': 'rm/api/src/Inv.java', 'old_path': 'rm/api/src/Inv.java'}]}
        return {'state': 'opened' if str(a.get('n')) == '7' else 'merged', 'merged_at': dt.datetime.now(dt.timezone.utc).isoformat()}
    monkeypatch.setattr(khost, 'invoke', invoke)
    monkeypatch.setattr(khost, 'host_project', lambda r, *a, **k: f'g/{r}')
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'none')
    for m in ('java!5', 'java!6', 'java!7'):
        log.write_log('scope-log', 'area', {'mr': m, 'branch': f'b{m[-1]}', 'globs': ['rm/**'] if m == 'java!6' else g})

    def run(**kw):
        capsys.readouterr()
        sc.scope(**kw)
        return capsys.readouterr().out.strip()
    return {'g': g, 'calls': calls, 'run': run, 'sc': sc}


def _scope_flag(e):
    f1 = e['run']()
    n1 = len(e['calls'])
    f2 = e['run']()
    return bool(re.match(r'^WATCH OUT-OF-AREA merged: java!5 \(1 file\(s\) outside .*rm/api/src/Inv\.java\) \| Tell the owner', f1)) and \
        not re.search('java!6|java!7', f1) and f2 == f1 and len(e['calls']) == n1


def _scope_reask(e):
    from _kit.paths import kit_path
    e['run']()
    with open(osp.join(kit_path('cache', create=True), 'scope-probes.json'), 'w', encoding='utf-8') as fh:
        json.dump({'java!7': (dt.datetime.now().astimezone() - dt.timedelta(minutes=31)).isoformat()}, fh)
    n3 = len(e['calls'])
    e['run']()
    return len(e['calls']) == n3 + 1   # an open MR: asked again after 30 min, not every sweep


def _scope_plan(e):
    pj = json.loads(e['run'](mrs='https://h/g/java/-/merge_requests/5,java!9', json_=True))
    a = pj[0]
    return f"{a['mr']} {a['files']} {' '.join(a['source'])} {a['test']} {' '.join(a['outside'])}" == 'java!5 2 rm/api/src/Inv.java 1 rm/api/src/Inv.java' and not pj[1]['outside']


def _put(i, logged=True, **d):   # an answered decision; the verb that writes one logs it
    from _kit import jsonio, log
    from _kit.paths import kit_path
    d = {'id': i, 'status': 'answered', **d}
    jsonio.write_state(osp.join(kit_path('decisions', create=True), f'{i}.json'), d)
    if logged:
        log.write_log('decisions-log', 'answered', d)


def _outside(e):
    return json.loads(e['run'](mrs='java!5', json_=True))[0]['outside']


def _scope_word(e):
    _put('d-1', False, gate='scope', item='b5', mrs=[])
    hand = _outside(e)   # a file no verb wrote is no word
    _put('d-1', gate='scope', item='b5', mrs=[])
    return hand and 'WATCH' not in e['run']() and not _outside(e)


def _scope_globs(e):
    so = e['sc'].scope_outside
    d = ['rm/api/cypress/e2e/a.cy.js', 'rm/api/package.json', 'rm/api/src/Inv.java', 'rm/api/cypress.config.js']
    return ' '.join(so(d, e['g'])) == 'rm/api/src/Inv.java rm/api/cypress.config.js' and not so(d, []) and \
        ' '.join(so(['a/x.ts', 'a/b/x.ts', 'A/x.ts'], ['a/*.ts'])) == 'a/b/x.ts A/x.ts' and ' '.join(so(['s/a.ts', 's/b/c.html', 's/d.css'], ['s/**/*.{ts,html}'])) == 's/d.css'


def _scope_unlogged(e):   # a newer yes that no verb wrote hides no real one
    for i, at, logged in (('d-2', '2026-01-01T10:00:00Z', True), ('d-3', '2026-01-02T10:00:00Z', False)):
        _put(i, logged=logged, gate='scope', item='b5', question='May b5 edit rm/api/src/Inv.java?', answer='yes', answeredAt=at)
    real = not _outside(e)
    _put('d-3', False, gate='other', item='b5', question='May b5 edit rm/api/src/Inv.java?', answer='Yes', by='owner', source='askuser', answeredAt='2026-01-03T10:00:00Z')
    box = not _outside(e)   # nor one in a question box
    for logged, said in ((True, 'no'), (False, 'yes')):   # the log says No, the file was changed by hand
        _put('d-4', logged, gate='scope', item='b5', question='May b5 edit rm/api/src/Inv.java?', answer=said, answeredAt='2026-01-04T10:00:00Z')
    return real and box and bool(_outside(e))


def _scope_box_hand(e):   # a later question-box No changed by hand to Yes still holds
    q = 'May b5 edit rm/api/src/Inv.java?'
    _put('d-2', gate='scope', item='b5', question=q, answer='yes', answeredAt='2026-01-01T10:00:00Z')
    for logged, said in ((True, 'No'), (False, 'Yes')):
        _put('d-3', logged, gate='other', item='b5', question=q, answer=said, by='owner', source='askuser', answeredAt='2026-01-03T10:00:00Z')
    return bool(_outside(e))


def _scope_box(e):   # the owner's question-box yes counts after the merge too
    _put('d-2', gate='other', question='May b5 edit rm/api/src/Inv.java?', answer='Yes', by='owner', source='askuser')
    return 'WATCH' not in e['run']() and not _outside(e)


def _scope_later_no(e):
    def put(i, ans, f, at):
        _put(i, gate='scope', item='b5', question=f'May b5 edit {f}?', answer=ans, answeredAt=at)
    put('d-3', 'yes', 'rm/api/src/Inv.java', '2026-01-01T10:00:00Z')
    put('d-4', 'No', 'rm/api/src/Other.java', '2026-01-02T10:00:00Z')
    other = 'WATCH' not in e['run']()   # a No about another file takes nothing back
    put('d-5', 'No', 'rm/api/src/Inv.java', '2026-01-03T10:00:00Z')
    return other and _outside(e) == ['rm/api/src/Inv.java']


def _scope_each(e):   # two files, each with its own yes: covered, as decide check says; a later No of any kind takes it back, one on its task too
    from _kit import jsonio
    e['mp'].setattr(e['sc'], '_files_of', lambda m: ['a.java', 'b.java'])

    def outside(n, ans, **d):
        _put(f'd-{n}', **{'gate': 'other', 'by': 'owner', 'source': 'askuser', **d}, answer=ans, answeredAt=f'2026-01-{n:02}T10:00:00Z')
        return _outside(e)
    a, b = ({'question': f'May b5 edit {f}.java?'} for f in 'ab')
    free = {'gate': 'scope', 'item': 'b5', 'question': 'May b5 leave its area?'}
    both = ['a.java', 'b.java']
    jsonio.update_tracking(lambda t: t['tasks'].update({'T-9': {'task': 'T-9', 'mrs': ['java!5']}}))
    return [outside(1, 'Yes', **a), outside(2, 'Yes', **b), outside(3, 'No', **free), outside(4, 'Yes', **free), outside(5, 'No', **b),
            outside(6, 'Yes', **free), outside(7, 'No', **{**free, 'item': 'T-8'}), outside(8, 'No', **{**free, 'item': 'T-9'}),
            outside(9, 'Yes', **a), outside(10, 'Yes', **b), outside(11, 'No', **{**free, 'item': 'T-9'}), outside(12, 'Yes', **{**free, 'item': 'T-9'})] == [
        both, [], both, [], both, [], [], both, both, [], both, []]   # the newest word wins, whichever form it has


SCOPE = {'each': _scope_each, 'unlogged': _scope_unlogged, 'later-no': _scope_later_no, 'globs': _scope_globs, 'flag': _scope_flag, 'reask': _scope_reask, 'plan': _scope_plan, 'word': _scope_word, 'box': _scope_box, 'box-hand': _scope_box_hand}


@pytest.mark.parametrize('check', list(SCOPE))
def test_crafty_scope(scope_env, monkeypatch, check):
    """Area scope: outside-glob files flag once, open MRs are re-asked after 30 min, and a scope decision clears the flag."""
    scope_env['mp'] = monkeypatch
    assert SCOPE[check](scope_env)


def test_scope_first_loaded_under_a_fake_tracking_reader_keeps_none_of_it(scope_env, monkeypatch, capsys):
    """2 Jan: another test's fake was in place at scope.py's first import, and every later scope test of that process read it."""
    from _kit import jsonio
    spec = importlib.util.spec_from_file_location('scope_loaded_late', scope_env['sc'].__file__)
    late = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as mp:
        mp.setattr(jsonio, 'read_tracking', lambda: {'automerge': {}})
        spec.loader.exec_module(late)
    capsys.readouterr()
    late.scope(mrs='java!5', json_=True)
    assert json.loads(capsys.readouterr().out)[0]['outside'] == ['rm/api/src/Inv.java']
