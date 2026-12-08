"""kitbag-modes: work modes (kitbag.py settings mode): one write per switch with undo, refusals, gates, the flow check, interview answers.
In-process: the user layer is a temp file (settings layer_file patched), no org layer, the params-changes log captured.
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
    files = {n: str(tmp_path / f'{n}.json') for n in ('user', 'machine', 'org')}
    for f in files.values():
        set_json(f, {})
    files['project'] = files['org']
    locks = {}
    monkeypatch.setattr(st, 'layer_file', lambda layer, kit=None: files[layer])
    org = {}
    monkeypatch.setattr(st, 'org_config', lambda kit=None: {**org, **({'_locks': dict(locks)} if locks else {})})
    logged = []
    monkeypatch.setattr(md, 'kitlog', lambda stream, event='', fields=None, who=None: logged.append(fields))
    live = set()   # board runs a use re-pins; launch records in tmp_path
    monkeypatch.setattr(md, 'board_live', lambda field: set(live))
    monkeypatch.setattr(md, 'kit_path', lambda name, create=False: str(tmp_path / name))
    md.files, md.locks, md.logged, md.org, md.live, md.st = files, locks, logged, org, live, st
    return md


def _read(md, n='user'):
    with open(md.files[n], encoding='utf-8') as fh:
        return json.load(fh)


def test_modes_use_writes_once_and_previous_undoes(modes):
    set_json(modes.files['user'], {'steps': {'buildy': {'spec': 'by-size'}}, 'gitHost': 'x'})
    rc, out = modes.use('bdd')
    p = _read(modes)
    assert rc == 0 and p['steps']['buildy'] == {'spec': 'spec-first', 'tests': 'bdd'}, out
    assert p['workModes']['active'] == 'bdd' and p['workModes']['previous']['values']['steps.buildy.spec'] == 'by-size' and p['gitHost'] == 'x'
    assert len(modes.logged) == 2 and all(e['via'] == 'mode' for e in modes.logged)
    rc, out = modes.use('tdd')   # bdd's spec key goes back to default: no residue
    p = _read(modes)
    assert rc == 0 and p['steps']['buildy'] == {'tests': 'test-first'}, out
    modes.use('previous')
    p = _read(modes)
    assert p['workModes']['active'] == 'bdd' and p['steps']['buildy'] == {'spec': 'spec-first', 'tests': 'bdd'}
    modes.use('autonomous')   # today's flow: every mode key back to default
    assert 'steps' not in _read(modes) or not _read(modes)['steps'].get('buildy')


def test_modes_builtins_are_the_standard_practices(modes):
    assert list(modes.builtin_modes()) == ['autonomous', 'tdd', 'bdd', 'spec-driven', 'code-review', 'qa-gated']
    assert modes.builtin_modes()['autonomous']['set'] == {} and all(m['doc'] for m in modes.builtin_modes().values())
    assert all(not modes.plan(n)['refused'] for n in modes.builtin_modes())   # every built-in passes the registry and flow checks


def test_modes_keep_own_keys_and_gate_on_the_applied_value(modes):
    # user merge auto over org mr-only: a mode that does not set merge leaves it; resetting code-review's merge to the org's needs no gate
    modes.org.update({'steps': {'buildy': {'merge': 'mr-only'}}})
    set_json(modes.files['user'], {'steps': {'buildy': {'merge': 'auto'}}})
    rc, out = modes.use('tdd')
    assert rc == 0 and _read(modes)['steps']['buildy'] == {'merge': 'auto', 'tests': 'test-first'}, out
    rc, out = modes.interview(json.dumps({'merge': 'Agents (today)'}), 'mine')   # a kit-default answer is kept against the org value
    assert rc == 0 and _read(modes)['steps']['buildy']['merge'] == 'auto', out
    assert modes.interview('{}', 'previous')[0] == 1 and modes.interview('{}', 'a.b')[0] == 1
    modes.interview(json.dumps({'review': 'Advisory'}), 'mine')   # what a deleted mode wrote is still reset (workModes.applied)
    modes.delete('mine')
    assert modes.use('autonomous', gates=True)[0] == 0 and not _read(modes).get('steps', {}).get('buildy')   # review is class b: --gates


@pytest.fixture
def levels(modes, monkeypatch):   # notes phase 7: settings --level; no org repo, no log
    for n, f in (('org_ready', lambda: ''), ('git', lambda *a, **k: (0, '', '')), ('org_push', lambda key: ''), ('kitlog', lambda *a, **k: None)):
        monkeypatch.setattr(modes.st, n, f)
    return modes


def test_settings_level_project_needs_repo(levels):
    st = levels.st
    assert st.set_setting('steps.buildy.merge', 'auto', layer='project')[0] == 2
    assert st.set_setting('steps.buildy.merge', 'auto', kind='bug', repo='r', layer='project')[0] == 2
    rc, msg, _ = st.set_setting('steps.buildy.merge', 'auto', repo='r', layer='project')
    assert rc == 0 and _read(levels, 'org')['steps']['byRepo']['r'] == {'steps.buildy.merge': 'auto'}, msg


def test_settings_level_kit_refused(levels, monkeypatch):
    st = levels.st   # a step default lives in its registry; any kit write on the live clone is refused
    assert st.set_setting('steps.buildy.merge', 'auto', layer='kit')[0] == 2
    monkeypatch.setattr(st, 'main_clone', lambda d: d)
    rc, msg, _ = st.set_setting('gitHost', 'x', layer='kit')
    assert rc == 1 and 'live clone' in msg


def test_machine_level_refuses_other_levels():
    from _kit import cli
    cli.machine_level('', 'log')
    cli.machine_level('Machine', 'artefact')
    with pytest.raises(cli.Stop) as x:
        cli.machine_level('org', 'log')
    assert x.value.code == 2 and 'machine only' in x.value.msg


def test_settings_old_personal_ctx_reads_as_user(modes, monkeypatch, tmp_path):
    st = modes.st
    log = tmp_path / 'pc.jsonl'
    log.write_text(json.dumps({'key': 'k.x', 'ctx': 'personal', 'at': 'a'}) + '\n', encoding='utf-8')
    monkeypatch.setattr(st, 'log_file', lambda name: str(log))
    assert st.last_changes()['k.x']['ctx'] == 'user'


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


def test_modes_use_refuses_lock_and_needs_gates(modes):
    modes.locks['steps.buildy.spec'] = 'org rule'
    rc, out = modes.use('spec-driven')
    assert rc == 1 and any('lock' in x for x in out) and 'workModes' not in _read(modes), out
    modes.locks.clear()
    rc, out = modes.use('code-review')
    assert rc == 1 and any('--gates' in x for x in out) and any('GATE steps.buildy.merge' in x for x in out) and 'workModes' not in _read(modes)
    rc, _ = modes.use('code-review', gates=True)
    b = _read(modes)['steps']['buildy']
    assert rc == 0 and b['merge'] == 'mr-only' and 'review:person' in b['flow']


def test_modes_use_previous_passes_the_same_gates(modes):
    assert modes.use('code-review', gates=True)[0] == 0 and modes.use('autonomous', gates=True)[0] == 0
    rc, out = modes.use('previous')   # back to code-review: merge mr-only is a gate key again
    assert rc == 1 and any('GATE steps.buildy.merge' in x for x in out) and _read(modes)['workModes']['active'] == 'autonomous', out
    assert modes.use('previous', gates=True)[0] == 0 and _read(modes)['workModes']['active'] == 'code-review'
    modes.use('spec-driven', gates=True)
    modes.locks['steps.buildy.spec'] = 'org rule'   # the undo would remove a locked key: refused, nothing written
    rc, out = modes.use('previous', gates=True)
    assert rc == 1 and any('locked by the org' in x for x in out) and _read(modes)['workModes']['active'] == 'spec-driven', out
    modes.locks.clear()
    fl = ['code', 'review', 'local', 'merge']   # a hand-set flow (settings set has no flow check) comes back on undo
    set_json(modes.files['user'], {'steps': {'buildy': {'flow': fl}}})
    assert modes.use('qa-gated', gates=True)[0] == 0 and modes.use('previous', gates=True)[0] == 0 and _read(modes)['steps']['buildy']['flow'] == fl


def test_modes_use_repins_a_live_run_for_inject(modes, tmp_path, monkeypatch):
    import bossy.lib.usage as usage
    d = tmp_path / 'launches'
    d.mkdir()
    rec = {'run': 'r1', 'at': '2026-12-08T10:00', 'script': 'x/buildy.js', 'args': {}, 'steps': {'_': {'steps.buildy.tests': 'after'}, 'by': {'a1': {'steps.buildy.review': 'advisory'}}}}
    set_json(str(d / 'self-buildy-r1-ab.json'), rec)   # an older attempt written last, and a finished one: never picked
    set_json(str(d / 'self-buildy-r1-00.json'), {**rec, 'at': '2026-12-08T09:00', 'steps': {'_': {'steps.buildy.tests': 'bdd'}}})
    set_json(str(d / 'self-buildy-r1-cd.json'), {**rec, 'at': '2026-12-08T11:00', 'completed': '2026-12-08T11:30'})
    assert modes.run_over('r1/a1') == {'steps.buildy.tests': 'after', 'steps.buildy.review': 'advisory'} and modes.run_over('r9') is None
    now = lambda: ((_read(modes).get('steps') or {}).get('buildy') or {}).get('tests', 'after')   # the layers as written
    monkeypatch.setattr(usage, 'workflow_steps', lambda a, leaf: {'_': {'steps.buildy.tests': now()}, 'by': {}, 'refused': []})
    assert not [x for x in modes.use('tdd')[1] if x.startswith('LIVE')]   # not on the board: the record stays
    modes.live.add('r1')
    modes.use('autonomous')
    rc, out = modes.use('tdd')
    assert rc == 0 and 'LIVE r1: steps.buildy.tests change for agents it spawns from now; its gates only before its first Review' in out, out
    assert modes.run_over('r1/a1') == {'steps.buildy.tests': 'test-first'} and 'refused' not in modes.run_record('r1')[1]['steps']
    monkeypatch.setattr(usage, 'workflow_steps', lambda a, leaf: 1 / 0)   # the mode is written; the re-pin failure is a line
    assert any('re-pin failed' in x for x in modes.use('autonomous')[1])


def test_modes_flow_problems_name_unsupported_orders(modes):
    assert modes.flow_problems(['code', 'local', 'review', 'merge']) == []
    assert modes.flow_problems(['code', 'local', 'local:person', 'review', 'review:person', 'merge']) == []
    assert modes.flow_problems(['code', 'review', 'local', 'merge'])   # agent order other than today's: next
    assert modes.flow_problems(['code', 'code:person', 'local', 'review', 'merge'])   # code by a person: not run yet
    assert modes.flow_problems(['code', 'local', 'review', 'merge', 'review:person'])   # after merge


def test_modes_interview_answers_set_keys_and_flow(modes):
    assert modes.answers_to_set({'plan': 'Never (today)', 'tests': 'BDD'})[0] == {'steps.buildy.spec': 'spec-first', 'steps.buildy.tests': 'bdd'}
    sets, nxt, bad = modes.answers_to_set({'tests': 'TDD', 'person': ['Review MRs', 'Test branch'], 'deploy': 'Batched ask', 'schedules': ['OS task']})
    assert not bad and sets['steps.buildy.tests'] == 'test-first' and sets['deploy.trigger'] == 'ask'
    assert sets['steps.buildy.flow'] == ['code', 'local', 'local:person', 'review', 'review:person', 'merge'] and 'heartbeat install' in nxt[0]
    assert modes.answers_to_set({'merge': 'Maybe'})[2]
    rc, out = modes.interview(json.dumps({'tests': 'TDD','deploy': 'Batched ask'}))
    p = _read(modes)
    assert rc == 0 and p['workModes']['active'] == 'mine' and p['deploy']['trigger'] == 'ask' and p['steps']['buildy']['tests'] == 'test-first', out


def test_write_keys_missing_parent_removal_writes_nothing(modes):
    st = importlib.import_module('kitbag').plugin('settings')
    f = modes.files['machine']
    before = open(f, encoding='utf-8').read()
    olds = st.write_keys(f, {'a.b.c': st.REMOVE})
    assert olds == {'a.b.c': None} and open(f, encoding='utf-8').read() == before
