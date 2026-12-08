"""kitbag-modes: work modes (kitbag.py settings mode): one write per switch with undo, refusals, gates, the flow check, interview answers.
In-process: the personal layer is a temp file (settings layer_file patched), no org layer, the params-changes log captured.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-modes. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib, json
import os.path as osp

import pytest

from helpers import kit_import_path, set_json


@pytest.fixture
def modes(tmp_path, monkeypatch):
    kit_import_path('bossy')
    kb = importlib.import_module('kitbag')
    st, md = kb.plugin('settings'), kb.plugin('modes')
    files = {n: str(tmp_path / f'{n}.json') for n in ('personal', 'machine', 'org')}
    for f in files.values():
        set_json(f, {})
    locks = {}
    monkeypatch.setattr(st, 'layer_file', lambda layer, kit=None: files[layer])
    monkeypatch.setattr(st, 'org_config', lambda kit=None: {'_locks': dict(locks)} if locks else {})
    logged = []
    monkeypatch.setattr(md, 'kitlog', lambda stream, event='', fields=None, who=None: logged.append(fields))
    md.files, md.locks, md.logged = files, locks, logged
    return md


def _read(md, n='personal'):
    with open(md.files[n], encoding='utf-8') as fh:
        return json.load(fh)


def test_modes_use_writes_once_and_previous_undoes(modes):
    set_json(modes.files['personal'], {'steps': {'buildy': {'spec': 'by-size'}}, 'gitHost': 'x'})
    rc, out = modes.use('careful')
    p = _read(modes)
    assert rc == 0 and p['steps']['buildy']['spec'] == 'spec-first' and p['steps']['pipeline']['ci'] == 'before-review', out
    assert p['workModes']['active'] == 'careful' and p['workModes']['previous']['values']['steps.buildy.spec'] == 'by-size' and p['gitHost'] == 'x'
    assert len(modes.logged) == 5 and all(e['via'] == 'mode' for e in modes.logged)
    rc, out = modes.use('test-first')   # careful's keys go back to default: no residue
    p = _read(modes)
    assert rc == 0 and p['steps']['buildy'] == {'tests': 'test-first'} and 'pipeline' not in p['steps'], out
    modes.use('previous')
    p = _read(modes)
    assert p['workModes']['active'] == 'careful' and p['steps']['buildy']['spec'] == 'spec-first' and 'tests' not in p['steps']['buildy']


def test_modes_use_refuses_lock_and_needs_gates(modes):
    modes.locks['steps.buildy.debate'] = 'org rule'
    rc, out = modes.use('careful')
    assert rc == 1 and any('locked by the org' in x for x in out) and 'workModes' not in _read(modes)
    modes.locks.clear()
    rc, out = modes.use('mr-only')
    assert rc == 1 and any('--gates' in x for x in out) and any('GATE steps.buildy.merge' in x for x in out) and 'workModes' not in _read(modes)
    rc, _ = modes.use('mr-only', gates=True)
    assert rc == 0 and _read(modes)['steps']['buildy']['merge'] == 'mr-only'


def test_modes_flow_problems_name_unsupported_orders(modes):
    assert modes.flow_problems(['code', 'local', 'review', 'merge']) == []
    assert modes.flow_problems(['code', 'local', 'local:person', 'review', 'review:person', 'merge']) == []
    assert modes.flow_problems(['code', 'review', 'local', 'merge'])   # agent order other than today's: next
    assert modes.flow_problems(['code', 'code:person', 'local', 'review', 'merge'])   # code by a person: not run yet
    assert modes.flow_problems(['code', 'local', 'review', 'merge', 'review:person'])   # after merge


def test_modes_interview_answers_set_keys_and_flow(modes):
    sets, nxt, bad = modes.answers_to_set({'tests': 'Test-first', 'person': ['Review MRs', 'Test branch'], 'deploy': 'Batched ask', 'schedules': ['OS task']})
    assert not bad and sets['steps.buildy.tests'] == 'test-first' and sets['deploy.trigger'] == 'ask'
    assert sets['steps.buildy.flow'] == ['code', 'local', 'local:person', 'review', 'review:person', 'merge'] and 'heartbeat install' in nxt[0]
    assert modes.answers_to_set({'merge': 'Maybe'})[2]
    rc, out = modes.interview(json.dumps({'tests': 'Test-first', 'deploy': 'Batched ask'}))
    p = _read(modes)
    assert rc == 0 and p['workModes']['active'] == 'mine' and p['deploy']['trigger'] == 'ask' and p['steps']['buildy']['tests'] == 'test-first', out


def test_write_keys_missing_parent_removal_writes_nothing(modes):
    st = importlib.import_module('kitbag').plugin('settings')
    f = modes.files['machine']
    before = open(f, encoding='utf-8').read()
    olds = st.write_keys(f, {'a.b.c': st.REMOVE})
    assert olds == {'a.b.c': None} and open(f, encoding='utf-8').read() == before
