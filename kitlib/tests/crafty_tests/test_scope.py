"""scope (crafty/lib/scope.py): area globs, the post-hoc WATCH, the -Mrs plan, the scope word, tracker statuses, spec merge.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area scope. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt, json, re
import os.path as osp

import pytest

from helpers import _patch_all, kitfn


# ---- area scope: globs, post-hoc WATCH, -Mrs plan, the scope word; tracker statuses; spec merge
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


def _scope_word(e):
    from _kit import jsonio
    from _kit.paths import kit_path
    jsonio.write_state(osp.join(kit_path('decisions', create=True), 'd-1.json'), {'id': 'd-1', 'gate': 'scope', 'status': 'answered', 'item': 'b5', 'mrs': []})
    return 'WATCH' not in e['run']() and not json.loads(e['run'](mrs='java!5', json_=True))[0]['outside']


def _scope_globs(e):
    so = e['sc'].scope_outside
    d = ['rm/api/cypress/e2e/a.cy.js', 'rm/api/package.json', 'rm/api/src/Inv.java', 'rm/api/cypress.config.js']
    return ' '.join(so(d, e['g'])) == 'rm/api/src/Inv.java rm/api/cypress.config.js' and not so(d, []) and \
        ' '.join(so(['a/x.ts', 'a/b/x.ts', 'A/x.ts'], ['a/*.ts'])) == 'a/b/x.ts A/x.ts' and ' '.join(so(['s/a.ts', 's/b/c.html', 's/d.css'], ['s/**/*.{ts,html}'])) == 's/d.css'


def _scope_spec(e):   # a spec merge leaves the stored spec as read, keeps entries without a key and merges docs by key
    o0 = {'items': [{'code': 'A1', 'desc': 'old'}], 'docs': {'spec': 'https://d/s'}}
    mg = kitfn('crafty.lib.task_items', 'merge_task_spec')(o0, {'items': [{'code': 'A1', 'desc': 'new'}, {'desc': 'no code'}], 'docs': {'testing-doc': 'https://d/t'}})
    return o0['items'][0]['desc'] == 'old' and mg['items'][0]['desc'] == 'new' and len(mg['items']) == 2 and mg['items'][1]['desc'] == 'no code' and \
        mg['docs'] == {'spec': 'https://d/s', 'testing-doc': 'https://d/t'} and o0['docs'] == {'spec': 'https://d/s'} and \
        kitfn('crafty.lib.task_items', 'merge_task_spec')(mg, {'docs': {'spec': ''}})['docs'] == {'spec': '', 'testing-doc': 'https://d/t'}


def _scope_statuses(e, monkeypatch=None):
    import _kit.tracker

    def get_task(i, fresh=False):
        if i == 'b':
            raise RuntimeError('down')
        return {'status': f'st {i}'}
    _patch_all(e['mp'], _kit.tracker, 'get_task', get_task)
    import contextlib, io
    with contextlib.redirect_stdout(io.StringIO()) as buf, contextlib.redirect_stderr(io.StringIO()):
        kitfn('crafty.lib.tracker_verb', 'tracker_')('statuses', 'a,b,c')
    lines = [re.sub(r' \d{4}-\d\d-\d\dT\S+ ', ' ', x) for x in buf.getvalue().splitlines()]
    return '|'.join(lines) == 'a st a|c st c'


SCOPE = {'globs': _scope_globs, 'spec': _scope_spec, 'flag': _scope_flag, 'reask': _scope_reask, 'statuses': _scope_statuses, 'plan': _scope_plan, 'word': _scope_word}


@pytest.mark.parametrize('check', list(SCOPE))
def test_crafty_scope(scope_env, monkeypatch, check):
    """Area scope: outside-glob files flag once, open MRs are re-asked after 30 min, and a scope decision clears the flag."""
    scope_env['mp'] = monkeypatch
    assert SCOPE[check](scope_env)
