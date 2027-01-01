"""kitbag-modes: work modes (kitbag.py settings mode): one write per switch with undo, refusals, gates, the flow check, interview answers.
In-process: the user layer is a temp file (settings layer_file patched), no org layer, the params-changes log captured.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-modes. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib, json
import os.path as osp

import pytest

from helpers import set_json, write_tree


@pytest.fixture
def modes(tmp_path, monkeypatch, kitbag):
    st, md = kitbag.plugin('settings'), kitbag.plugin('modes')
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
    set_json(modes.files['user'], {'steps': {'dev': {'spec': 'by-size'}}, 'gitHost': 'x'})
    rc, out = modes.use('bdd')
    p = _read(modes)
    assert rc == 0 and p['steps']['dev'] == {'spec': 'spec-first', 'tests': 'bdd'}, out
    assert p['workModes']['active'] == 'bdd' and p['workModes']['previous']['values']['steps.dev.spec'] == 'by-size' and p['gitHost'] == 'x'
    assert len(modes.logged) == 2 and all(e['via'] == 'mode' for e in modes.logged)
    rc, out = modes.use('tdd')   # bdd's spec key goes back to default: no residue
    p = _read(modes)
    assert rc == 0 and p['steps']['dev'] == {'tests': 'test-first'}, out
    modes.use('previous')
    p = _read(modes)
    assert p['workModes']['active'] == 'bdd' and p['steps']['dev'] == {'spec': 'spec-first', 'tests': 'bdd'}
    modes.use('autonomous')   # today's flow: every mode key back to default
    assert 'steps' not in _read(modes) or not _read(modes)['steps'].get('dev')


def test_modes_builtins_are_the_standard_practices(modes):
    assert list(modes.builtin_modes()) == ['autonomous', 'tdd', 'bdd', 'spec-driven', 'code-review', 'qa-gated', 'manual', 'semi-auto']
    assert modes.builtin_modes()['autonomous']['set'] == {} and all(m['doc'] for m in modes.builtin_modes().values())
    # every built-in passes the registry and flow checks (a FEATURES.md preset's class b off: the person's own word, via ui)
    assert all(not modes.plan(n, via='ui')['refused'] for n in modes.builtin_modes())
    assert modes.plan('manual')['refused'] and all('class b' in x for x in modes.plan('manual')['refused'])   # an agent (cli) needs --decision


def test_modes_keep_own_keys_and_gate_on_the_applied_value(modes):
    # user merge auto over org mr-only: a mode that does not set merge leaves it; resetting code-review's merge to the org's needs no gate
    modes.org.update({'steps': {'dev': {'merge': 'mr-only'}}})
    set_json(modes.files['user'], {'steps': {'dev': {'merge': 'auto'}}})
    rc, out = modes.use('tdd')
    assert rc == 0 and _read(modes)['steps']['dev'] == {'merge': 'auto', 'tests': 'test-first'}, out
    modes.save('mine')
    assert modes.use('mine')[0] and modes.use('mine', decision='d1')[0] == 0   # its personal merge auto loosens the org's: a decision (dec-may-personal)
    modes.delete('mine')   # what a deleted mode wrote is still reset (workModes.applied)
    assert modes.use('autonomous', gates=True)[0] == 0 and not _read(modes).get('steps', {}).get('dev')


@pytest.fixture
def levels(modes, monkeypatch):   # notes phase 7: settings --level; no org repo, no log
    for n, f in (('org_ready', lambda: ''), ('git', lambda *a, **k: (0, '', '')), ('org_push', lambda key: ''), ('kitlog', lambda *a, **k: None)):
        monkeypatch.setattr(modes.st, n, f)
    return modes


def test_settings_level_project_needs_repo(levels):
    st = levels.st
    assert st.set_setting('steps.dev.merge', 'auto', layer='project')[0] == 2
    assert st.set_setting('steps.dev.merge', 'auto', kind='bug', repo='r', layer='project')[0] == 2
    rc, msg, _ = st.set_setting('steps.dev.merge', 'mr-only', repo='r', layer='project')   # 'auto' under the org's mr-only: nothing would read it
    assert rc == 0 and _read(levels, 'org')['steps']['byRepo']['r'] == {'steps.dev.merge': 'mr-only'}, msg


def test_settings_level_kit_refused(levels, monkeypatch):
    st = levels.st   # a step default lives in its registry; any kit write on the live clone is refused
    assert st.set_setting('steps.dev.merge', 'auto', layer='kit')[0] == 2
    monkeypatch.setattr(st, 'main_clone', lambda d: d)
    rc, msg, _ = st.set_setting('gitHost', 'x', layer='kit')
    assert rc == 1 and 'live clone' in msg


def test_settings_owner_exact_then_longest_glob(kitbag):
    st = kitbag.plugin('settings')
    fr = {'owners': {'fixed': ['a.*', 'a.b.c'], 'setup': ['a.b.*']}}
    own = lambda k, lr=False: st.owner_of({'key': k, 'learned': lr}, fr)
    assert [own('a.x'), own('a.b.x'), own('a.b.c'), own('a.b.c', True), own('z')] == ['fixed', 'setup', 'fixed', 'learned', '']
    pd = {'d.*.c': 'Code in {entry}', 'd.x.c': 'own', 'm': 'map', 'm.*': 'entry {entry}'}   # a family row fills keys without their own; a map's .* is no family
    fam = st.family_rows(pd, {'m'})
    assert [st.desc_line(pd, k, fam) for k in ('d.mr-body.c', 'd.x.c', 'm.k', 'z')] == ['Code in mr-body', 'own', '', '']
    cat, sc = st.catalog(), importlib.import_module('bossy.lib.setup_check')   # a size preset pins no learned key but the pool's seed size
    assert {k for p in sc.PRESETS.values() for k in p['set'] if (cat.get(k) or {}).get('owner') == 'learned'} == {'pool.size'}


def test_settings_team_rules_and_drift(levels, monkeypatch, tmp_path):
    st = levels.st   # owner dec-may-personal: a looser personal value needs a decision; orgOnly: org level; fixed: a word; drift
    monkeypatch.setattr(st, 'live_path', lambda name, create=False: str(tmp_path / f'{name}.jsonl'))
    levels.org.update({'steps': {'dev': {'merge': 'mr-only', 'localRounds': 2, 'gate': {'merge': 'warn'}}}})
    assert 'dec-may-personal' in st.set_setting('steps.dev.merge', 'auto', layer='user', via='ui')[1]
    assert st.set_setting('steps.dev.merge', 'auto', layer='user', decision='d1')[0] == 0 and st.check_value('steps.dev.merge', 'mr-only', layer='user') == ''
    assert 'orgOnly' in st.check_value('deploy.trigger', 'ask', layer='user') and 'fixed' in st.check_value('ask.waitMinutes', 30, layer='user')
    assert st.check_value('ask.waitMinutes', 30, via='ui', layer='user') == '' and st.team_problem('commit.precommitStrict.on', True, 'user', '') == ''   # stricter: free
    set_json(levels.files['user'], {'steps': {'dev': {'merge': 'auto', 'localRounds': 2, 'gate': {'merge': 'warn'}}}})
    out = st.drift(auto_fix=True)
    assert 'localRounds' not in json.dumps(_read(levels).get('steps', {}).get('dev')) and [f['level'] for f in out] == ['ACT', 'INFO', 'ACT'], out   # class a reset; b asked
    (tmp_path / 'params-changes.jsonl').write_text(''.join(json.dumps({'key': k, 'ctx': 'user', 'to': v, 'why': 'x; decision d1'}) + '\n'
                                                           for k, v in (('steps.dev.merge', 'auto'), ('steps.dev.gate.merge', 'warn'))), encoding='utf-8')
    assert st.drift() == []   # a decision kept both: never asked again


def test_settings_old_personal_ctx_reads_as_user(modes, monkeypatch, tmp_path):
    st = modes.st
    log = tmp_path / 'pc.jsonl'
    log.write_text(json.dumps({'key': 'k.x', 'ctx': 'personal', 'at': 'a'}) + '\n', encoding='utf-8')
    monkeypatch.setattr(st, 'live_path', lambda name, create=False: str(log))
    assert st.last_changes()['k.x']['ctx'] == 'user'


def test_modes_use_refuses_lock_and_needs_gates(modes):
    modes.locks['steps.dev.spec'] = 'org rule'
    rc, out = modes.use('spec-driven')
    assert rc == 1 and any('lock' in x for x in out) and 'workModes' not in _read(modes), out
    modes.locks.clear()
    rc, out = modes.use('code-review')
    assert rc == 1 and any('--gates' in x for x in out) and any('GATE steps.dev.merge' in x for x in out) and 'workModes' not in _read(modes)
    rc, _ = modes.use('code-review', gates=True)
    b = _read(modes)['steps']['dev']
    assert rc == 0 and b['merge'] == 'mr-only' and b['reviewPerson'] == 'on'


def test_modes_use_previous_passes_the_same_gates(modes):
    assert modes.use('code-review', gates=True)[0] == 0 and modes.use('autonomous', gates=True)[0] == 0
    rc, out = modes.use('previous')   # back to code-review: merge mr-only is a gate key again
    assert rc == 1 and any('GATE steps.dev.merge' in x for x in out) and _read(modes)['workModes']['active'] == 'autonomous', out
    assert modes.use('previous', gates=True)[0] == 0 and _read(modes)['workModes']['active'] == 'code-review'
    modes.use('spec-driven', gates=True)
    modes.locks['steps.dev.spec'] = 'org rule'   # the undo would remove a locked key: refused, nothing written
    rc, out = modes.use('previous', gates=True)
    assert rc == 1 and any('locked by the org' in x for x in out) and _read(modes)['workModes']['active'] == 'spec-driven', out
    modes.locks.clear()
    fl = ['code', 'review', 'local', 'merge']   # a hand-set flow (settings set has no flow check) comes back on undo
    set_json(modes.files['user'], {'steps': {'buildy': {'flow': fl}}})
    assert modes.use('qa-gated', gates=True)[0] == 0 and modes.use('previous', gates=True)[0] == 0 and _read(modes)['steps']['buildy']['flow'] == fl


def test_modes_use_repins_a_live_run_for_inject(modes, tmp_path, monkeypatch):
    import bossy.lib.launch as usage
    d = tmp_path / 'launches'
    d.mkdir()
    rec = {'run': 'r1', 'at': '2026-12-08T10:00', 'script': 'x/buildy.js', 'args': {}, 'steps': {'_': {'steps.dev.tests': 'after'}, 'by': {'a1': {'steps.dev.review': 'advisory'}}}}
    set_json(str(d / 'self-buildy-r1-ab.json'), rec)   # an older attempt written last, and a finished one: never picked
    set_json(str(d / 'self-buildy-r1-00.json'), {**rec, 'at': '2026-12-08T09:00', 'steps': {'_': {'steps.dev.tests': 'bdd'}}})
    set_json(str(d / 'self-buildy-r1-cd.json'), {**rec, 'at': '2026-12-08T11:00', 'completed': '2026-12-08T11:30'})
    assert modes.run_over('r1/a1') == {'steps.dev.tests': 'after', 'steps.dev.review': 'advisory'} and modes.run_over('r9') is None
    now = lambda: ((_read(modes).get('steps') or {}).get('dev') or {}).get('tests', 'after')   # the layers as written
    monkeypatch.setattr(usage, 'workflow_steps', lambda a, leaf: {'_': {'steps.dev.tests': now()}, 'by': {}, 'refused': []})
    assert not [x for x in modes.use('tdd')[1] if x.startswith('LIVE')]   # not on the board: the record stays
    modes.live.add('r1')
    modes.use('autonomous')
    rc, out = modes.use('tdd')
    assert rc == 0 and 'LIVE r1: steps.dev.tests change for agents it spawns from now; its gates only before its first Review' in out, out
    assert modes.run_over('r1/a1') == {'steps.dev.tests': 'test-first'} and 'refused' not in modes.run_record('r1')[1]['steps']
    monkeypatch.setattr(usage, 'workflow_steps', lambda a, leaf: 1 / 0)   # the mode is written; the re-pin failure is a line
    assert any('re-pin failed' in x for x in modes.use('autonomous')[1])


@pytest.fixture
def setup_md(modes, monkeypatch):
    """The interview on the real FEATURES.md: nothing detected, nothing missing (tests never probe the machine)."""
    monkeypatch.setattr(modes, 'detect', lambda: ({}, []))
    monkeypatch.setattr(modes, 'person_items', lambda: [])
    for name in ('KIT_AGENT', 'CLAUDE_AGENT'):   # a person's session
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(modes.st, 'kitlog', lambda stream, event='', fields=None, who=None: modes.logged.append(fields))   # settings set's log
    modes.rows = {k: r for r in modes.st.feature_rows() for k in r['keys']}   # a row may name several leaves
    return modes


def modes_cfg(data, key):
    for part in key.split('.'):
        data = data.get(part) if isinstance(data, dict) else None
    return data


def _walk(md, ans, area='Review', pick=None, groups=None, seen=None):
    """Answer every open question with its first (recommended) option (pick: {id: label} wins), every area with `area` -> (asked row
    keys, final answers); groups: a list that collects the group and detail ids asked; seen: a dict that collects each question by id."""
    asked, pick = [], pick or {}
    for _ in range(60):
        qs = md.setup_questions(ans)[3]
        if not qs:
            return asked, ans
        for q in qs[:md.ROUND]:
            if seen is not None:
                seen[q['id']] = q
            first = pick.get(q['id']) or q['options'][0]['label']
            ans[q['id']] = area if q['id'].startswith('area:') else [first] if q['multiSelect'] else first
            if q['id'].startswith(('group:', 'detail:')):
                (groups if groups is not None else []).append(q['id'])
            elif not q['id'].startswith('area:') and q['id'] not in ('who', 'roles', 'mode'):
                asked.append(q['id'])
    raise AssertionError('the interview never closed')


def _grouped(md):
    return {k for g in md.st.setup_groups() for o in g['options'] for k in o['sets']}


@pytest.mark.parametrize('role', ['dev', 'test', 'ops', 'lead'])
def test_setup_asks_only_the_role_rows_a_parent_before_its_children(setup_md, role):
    asked, _ = _walk(setup_md, {'who': 'owner', 'roles': [role], 'mode': 'autonomous'})
    rows, cat = setup_md.rows, setup_md.st.catalog()
    assert asked and all('all' in rows[k]['roles'] or role in rows[k]['roles'] for k in asked), asked
    want = {k for k, r in rows.items() if ('all' in r['roles'] or role in r['roles']) and r['layer'] in ('org', 'user', 'machine')
            and len(r['options']) >= 2 and '<' not in k and not r['needs'] and k not in _grouped(setup_md)
            and (cat.get(k) or {}).get('class') != 'c'}   # every leaf of a several-key row; a fixed leaf: the kit's
    assert want <= set(asked), want - set(asked)   # no Needs: always asked once reviewed
    assert not set(asked) & _grouped(setup_md)   # a group's or the kit's key is never asked as a row
    if role == 'test':
        assert not [k for k in asked if rows[k]['area'] in ('local env', 'build')]   # a tester: no local-env or build questions
    if role == 'dev':
        assert not [k for k in asked if rows[k]['area'] in ('phones', 'test')]
    # tracker.type answered none first (its recommended): its children are skipped; devices.type none: no snapshot question
    assert 'steps.tracker.closed' not in asked and 'devices.snapshotSave' not in asked


def test_setup_a_parent_on_asks_its_children_after_it(setup_md):
    ans = {'who': 'owner', 'roles': ['lead'], 'mode': 'autonomous', 'area:adapters': 'Review'}
    qs = setup_md.setup_questions(ans)[3]
    assert 'tracker.type' in [q['id'] for q in qs] or any(q['id'].startswith('area:') for q in qs)
    ans.update({q['id']: 'Keep' for q in qs if q['id'].startswith('area:') and q['id'] != 'area:adapters'})
    ids = [q['id'] for q in setup_md.setup_questions(ans)[3]]
    assert 'tracker.type' in ids and not [i for i in ids if i.startswith('steps.tracker.')]   # the child waits for its parent
    ans['tracker.type'] = 'jira'
    _, done = _walk(setup_md, ans)
    assert 'steps.tags.kind' in done and 'steps.tracker.review' not in done   # a tracker-moves group key: never a row question


def test_setup_groups_adapt_to_roles_mode_and_earlier_answers(setup_md):
    auto, manual, tester = [], [], []
    _walk(setup_md, {'who': 'owner', 'roles': ['lead'], 'mode': 'autonomous'}, 'Keep', groups=auto)
    _walk(setup_md, {'who': 'owner', 'roles': ['lead'], 'mode': 'manual'}, 'Keep', groups=manual)
    _walk(setup_md, {'who': 'teammate', 'roles': ['test'], 'mode': 'autonomous'}, 'Keep', groups=tester)
    assert 'group:merge' not in auto and 'group:person-steps' not in auto and len(auto) < len(manual), (auto, manual)   # the mode settles them
    assert {'group:merge', 'group:person-steps'} <= set(manual) and 'group:tracker-moves' not in auto + manual   # tracker none: moot
    assert 'group:qa-depth' in tester and not {'group:dev-method', 'group:merge', 'group:deploy-asks'} & set(tester)   # roles pick groups
    qs = setup_md.setup_questions({'who': 'owner', 'roles': ['lead'], 'mode': 'manual'})[3]
    merge = next(q for q in qs if q['id'] == 'group:merge')['options'][0]
    assert merge['label'] == 'me (Recommended)' and 'your mode' in merge['description']   # manual's mr-only, recommended
    area = lambda who: next(q for q in setup_md.setup_questions({'who': who, 'roles': ['dev'], 'mode': 'autonomous', **dict.fromkeys(
        [f'group:{g}' for g in ('dev-method', 'local-tests', 'testing-docs', 'review')], 'x')})[3] if q['id'].startswith('area:'))['options'][0]['label']
    assert area('owner') == 'Review (Recommended)' and area('teammate') == 'Keep (Recommended)'   # fine-tune on the owner's first setup
    # an answer implies another group (not asked) or opens a Detail question; the plan writes every key of each option
    base = {'who': 'teammate', 'roles': ['dev'], 'mode': 'semi-auto', 'tracker.type': 'jira'}
    ids = [q['id'] for q in setup_md.setup_questions({**base, 'group:merge': 'me'})[3]]
    assert 'group:tracker-moves' not in ids and 'group:merge' not in ids
    p = setup_md.setup_plan(_walk(setup_md, {**base, 'group:merge': 'me'}, 'Keep')[1])
    assert p['groups']['tracker-moves'] == 'up to review (implied by merge)' and any(
        r['key'] == 'steps.tracker.promoted' and r['new'] == 'off' for r in p['rows']), p['groups']
    some = {**base, 'group:merge': 'agents, some repos me'}
    assert 'detail:holdMerge' not in [q['id'] for q in setup_md.setup_questions(some)[3]]   # a teammate never sets the org's merge holds
    assert not [r for r in setup_md.setup_plan(_walk(setup_md, {**some, 'detail:holdMerge': 'web'}, 'Keep')[1])['rows'] if r['key'] == 'holdMerge']
    assert 'detail:holdMerge' in [q['id'] for q in setup_md.setup_questions({**some, 'who': 'owner'})[3]]
    p = setup_md.setup_plan(_walk(setup_md, {**some, 'who': 'owner', 'detail:holdMerge': 'web, api'}, 'Keep')[1])
    assert any(r['key'] == 'holdMerge' and r['new'] == ['web', 'api'] for r in p['rows']), p['rows']
    assert any(x.startswith('Kit decides: ') for x in setup_md.plan_text(p))


def test_setup_group_answers_write_the_owners_flow(setup_md):
    pick = {'group:local-tests': 'only when I say', 'group:testing-docs': 'none at all'}   # owner 2026-12-15: code then MR; 12-16: no testing docs
    ans = _walk(setup_md, {'who': 'teammate', 'roles': ['dev'], 'mode': 'autonomous'}, 'Keep', pick)[1]
    rc, out = setup_md.setup_apply(ans)
    u = _read(setup_md)
    assert rc == 0 and u['steps']['dev']['local'] == 'off' and u['steps']['dev']['gate']['merge'] == 'warn', out
    assert u['steps']['docs'] == {'testing-doc': 'off', 'testing-ai': 'off', 'goals': 'off'} and any('OFF steps.dev.local' in x or 'SET steps.dev.local' in x for x in out), out


def test_setup_groups_lint_names_bad_rows(setup_md, tmp_path):
    assert not setup_md.st.group_problems(setup_md.st.KIT_DIR, setup_md.st.feature_rows())   # the shipped table is clean
    (tmp_path / 'SETUP.md').write_text('## Setup groups\n| Group | Roles | Ask if | Skip if | Question | Option | Sets | Implies | Detail |\n'
                                          '|---|---|---|---|---|---|---|---|---|\n| `g` | dev | `nope=1` | | Q? | a | `no.such=1` | `g=zz` | `x.y` |\n', encoding='utf-8')
    bad = ' '.join(x[2] for x in setup_md.st.group_problems(str(tmp_path), setup_md.st.feature_rows()))
    assert all(w in bad for w in ('Sets no.such', '1 option(s)', 'Detail x.y', 'Implies g=zz', 'condition nope')), bad


@pytest.mark.parametrize('mode', ['manual', 'semi-auto', 'autonomous'])
@pytest.mark.parametrize('role', ['dev', 'test', 'ops', 'lead'])
def test_setup_mode_presets_per_role_follow_features_md(setup_md, mode, role):
    ans = _walk(setup_md, {'who': 'teammate', 'roles': [role], 'mode': mode}, 'Keep')[1]   # every area kept: the preset alone
    p = setup_md.setup_plan(ans)
    preset = {k: r['modes'][mode] for k, r in setup_md.rows.items() if mode in r['modes']}
    got = {r['key']: r['new'] for r in p['rows'] if r['how'] == 'mode'}
    assert got == {k: v for k, v in preset.items() if v != setup_md.rows[k]['default']} or (mode == 'autonomous' and not got), got
    assert not [k for k in got if k.startswith('deploy.')]   # deploys always wait for a person's word
    assert p['roles'] == [role] and not p['refused'] and not p['pending'] and not [r for r in p['rows'] if r['how'] == 'answer']
    rc, out = setup_md.setup_apply(ans)
    u = _read(setup_md)
    assert rc == 0 and u['workModes']['roles'] == [role] and u['workModes']['active'] == mode, out
    assert all(modes_cfg(u, k) == v for k, v in got.items()), u   # what the summary showed is what was written


def test_setup_rows_recommend_a_saved_modes_value(setup_md):
    base = {'who': 'teammate', 'roles': ['dev']}
    asked, _ = _walk(setup_md, {**base, 'mode': 'autonomous'})
    k, v = next((k, o) for k in asked for o in setup_md.rows[k]['options'][::-1] if o != setup_md.rows[k]['default'])
    set_json(setup_md.files['user'], {'workModes': {'saved': {'mine': {'doc': 'mine', 'set': {k: v}}}}})
    seen = {}
    _walk(setup_md, {**base, 'mode': 'mine'}, seen=seen)
    first = seen[k]['options'][0]
    assert first['label'] == setup_md._fmt(v) + ' (Recommended)' and 'your mode' in first['description'], seen[k]


def test_setup_mode_never_loosens_an_org_lock(setup_md):
    setup_md.locks['steps.dev.merge'] = 'a person merges here'
    setup_md.org.update({'steps': {'dev': {'merge': 'mr-only'}}})
    assert 'steps.dev.merge' not in setup_md.builtin_modes()['manual']['set']
    lines = setup_md.plan_text(setup_md.setup_plan({'who': 'teammate', 'roles': ['dev'], 'mode': 'manual', 'steps.dev.merge': 'auto'}))
    assert any(x.startswith('  LOCKED steps.dev.merge "mr-only"') or x.startswith('  LOCKED steps.dev.merge mr-only') for x in lines), lines
    assert not any(' steps.dev.merge ' in x and '->' in x for x in lines)   # an answer to a locked key is dropped
    setup_md.locks['steps.policy.promote'] = 'org rule'   # a lock on the old name: the leaf is never asked
    asked = [r['key'] for r in setup_md._askable('owner', ['dev'], True)]
    assert 'steps.dev.gate.promote' not in asked and 'steps.dev.gate.finish' in asked, asked


def test_setup_summary_format(setup_md):
    p = setup_md.setup_plan({'who': 'teammate', 'roles': ['dev', 'test'], 'mode': 'semi-auto', 'steps.test.verify': 'off'})
    lines = setup_md.plan_text(p)
    assert lines[0] == 'SETUP PLAN · who teammate · roles dev, test (was none) · mode semi-auto (was none)', lines[0]
    rows = [x for x in lines if x.startswith('  ') and ' -> ' in x]
    assert rows and all(__import__('re').fullmatch(r'  (ON |OFF|SET) \S+  .+ -> .+ · .* · (org|personal|machine)( \((mode|detected)\))?', x) for x in rows), rows
    assert '  OFF steps.tracker.promoted  on -> off · agents set promoted (class b) · personal (mode)' in lines
    assert '  OFF steps.test.verify  on -> off · independent re-test of each FAIL (class b) · personal' in lines   # an org row: personal for a teammate
    areas = [x for x in lines[1:] if x and not x.startswith(' ') and ':' not in x]
    assert areas == [a for a in dict.fromkeys(r['area'] for r in setup_md.rows.values()) if a in areas]   # FEATURES.md order
    assert [x.split(':')[0] for x in lines[-4:]] == ['Detected', 'Needs a person', 'Next', 'Confirm']


def test_setup_apply_writes_each_layer_or_nothing(setup_md):
    assert setup_md.setup_apply({'who': 'owner'})[0] == 1 and not _read(setup_md)   # open questions: nothing written
    ans = _walk(setup_md, {'who': 'teammate', 'roles': ['test'], 'mode': 'autonomous'}, 'Keep')[1]
    rc, out = setup_md.setup_apply({**ans, 'devices.type': 'android', 'steps.test.verify': 'off'})
    assert rc == 0 and _read(setup_md, 'machine')['devices']['type'] == 'android' and _read(setup_md)['steps']['test']['verify'] == 'off', out
    assert 'applied machine: 1 key(s) in machine.json' in out and 'applied personal: 1 key(s) in user.json' in out, out
    before = _read(setup_md)
    rc, out = setup_md.setup_apply({'who': 'recover', 'steps.test.noteAudit': 'off', 'steps.test.verify': 'on'})
    assert rc == 0 and _read(setup_md)['steps']['test']['verify'] == 'on', out   # recover: personal answers still pass (on is no class b off)
    rc, out = setup_md.setup_apply({'who': 'recover', 'steps.test.verify': 'off'})
    assert rc == 1 and 'class b' in '\n'.join(out) and _read(setup_md)['steps']['test']['verify'] == 'on'   # an agent: no class b off
    assert before['workModes']['roles'] == ['test']


def test_setup_an_agent_needs_a_decision_and_an_answer_beats_the_mode(setup_md, monkeypatch):
    ans = _walk(setup_md, {'who': 'teammate', 'roles': ['dev'], 'mode': 'manual'}, 'Keep')[1]
    monkeypatch.setenv('KIT_AGENT', 'devy-1')   # a spawned agent: no owner word from a JSON field
    rc, out = setup_md.setup_apply({**ans, 'steps.dev.gate.merge': 'off'})
    assert rc == 1 and 'class b' in '\n'.join(out) and not _read(setup_md), out
    monkeypatch.delenv('KIT_AGENT')
    p = setup_md.setup_plan({**ans, 'steps.dev.merge': 'auto'})   # manual says mr-only; the person says agents merge
    assert any(r['key'] == 'steps.dev.merge' and r['new'] == 'auto' and r['layer'] == 'user' for r in p['rows']), p['rows']
    rc, out = setup_md.setup_apply({**ans, 'steps.dev.merge': 'auto'})
    u = _read(setup_md)
    assert rc == 0 and u['workModes']['active'] == 'manual' and u['steps']['dev']['merge'] == 'auto', out
    assert setup_md.setup_plan({'who': 'teammate', 'steps.test.verify': 'off'})['pending'] == 0   # set up before: one answer is enough
    assert setup_md.use('tdd', gates=True)[0] == 0   # manual's class b keys move back: --gates
    assert setup_md.setup_plan({'who': 'teammate', 'steps.test.verify': 'off'})['pending'] == 0   # a non-FEATURES mode is kept too
    setup_md.save('mine')
    assert setup_md.use('mine', gates=True)[0] == 0   # a saved mode that sets an org row: the owner's answer to it goes to personal, where the mode wrote
    p = setup_md.setup_plan({'who': 'owner', 'steps.dev.tests': 'after'})
    assert [r['layer'] for r in p['rows'] if r['key'] == 'steps.dev.tests'] == ['user'], p['rows']


def test_setup_cli_and_the_session_start_line(setup_md, capsys, monkeypatch):
    assert setup_md.cmd_mode(['interview', '--answers', json.dumps({'who': 'teammate'})]) == 0
    assert [q['id'] for q in json.loads(capsys.readouterr().out)['questions']] == ['roles', 'mode']
    assert setup_md.cmd_mode(['interview', '--answers', '{"who": "teammate", "roles": ["ops"], "mode": "semi-auto"}', '--plan']) == 0
    assert capsys.readouterr().out.startswith('SETUP PLAN · who teammate · roles ops')
    assert setup_md.cmd_mode(['interview', '--answers', 'not json', '--apply']) == 2
    sc = importlib.import_module('bossy.lib.setup_check')   # kit_import_path imported the bossy package first
    monkeypatch.setattr(sc, 'setup_items', lambda *a, **k: [])
    monkeypatch.setattr(sc.config, 'setting', lambda key, default=None, kit=None: {'active': 'manual', 'roles': ['dev', 'test']} if key == 'workModes' else default)
    assert sc.health_lines_setup() == ['you: mode manual · roles dev, test']
    monkeypatch.setattr(sc.config, 'setting', lambda key, default=None, kit=None: default)
    assert sc.health_lines_setup()[0].startswith('you: mode none · roles not chosen (say "set me up"')


def test_router_routes_a_persons_own_setup_change(setup_md):
    text = open(osp.join(setup_md.st.KIT_DIR, 'ROUTER.md'), encoding='utf-8').read()
    r21 = next(x for x in text.splitlines() if x.startswith('| R21 |'))
    assert 'switch me to semi-auto' in r21 and 'SETUP.md "Interview"' in r21
    assert 'R21' in next(x for x in text.splitlines() if x.startswith('| R2 |'))   # kit config changes skip a person's own switch
    assert 'R9-R21' in text and 'Interview' in open(osp.join(setup_md.st.KIT_DIR, 'SETUP.md'), encoding='utf-8').read()


def test_settings_code_scan_repeats_only_after_a_code_change(tmp_path, monkeypatch, kitbag):
    st, scans, text = kitbag.plugin('settings'), [], {'a.py': 'pool.size'}
    write_tree(tmp_path, {'params.json': json.dumps({'params': {'pool.size': {}, 'gone.key': {}}})})
    for name, v in {'PARAMS_JSON': 'params.json', '_CAND': {}, 'tracked': lambda kit: list(text), 'src_of': lambda kit, f: text[f],
                    'kit_path': lambda *a, **k: str(tmp_path), 'param_unmeasured': lambda texts: scans.append(1) or []}.items():
        monkeypatch.setattr(st, name, v)

    def dead():
        st._CAND.clear()   # as a new process
        return st.candidates(str(tmp_path))[0]
    assert dead() == dead() == {'gone.key'} and len(scans) == 1
    text['a.py'] = 'gone.key'
    assert dead() == {'pool.size'} and len(scans) == 2


def test_write_keys_missing_parent_removal_writes_nothing(modes, kitbag):
    st = kitbag.plugin('settings')
    f = modes.files['machine']
    before = open(f, encoding='utf-8').read()
    olds = st.write_keys(f, {'a.b.c': st.REMOVE})
    assert olds == {'a.b.c': None} and open(f, encoding='utf-8').read() == before


def test_release_tag_that_fails_exits_1(kitbag, tmp_path, monkeypatch, capsys):
    ad = kitbag.plugin('admin')
    log = 'abc1234\x1ffix(a): b\x1f\x1e'
    monkeypatch.setattr(ad, 'git', lambda kit, verb, *a: (1, '', 'tag exists') if verb == 'tag' else (0, log if verb == 'log' else '', ''))
    monkeypatch.setattr(ad, 'kit_path', lambda *a, **k: str(tmp_path))
    assert ad.cmd_release(['--tag']) == 1
    assert 'tag v0.0.1: tag exists' in capsys.readouterr().out


def test_a_fault_counts_on_this_machines_day(kitbag, tmp_path, monkeypatch):
    import datetime
    fx = kitbag.plugin('faults')
    now = datetime.datetime.now().astimezone()
    if not now.utcoffset():
        pytest.skip('UTC: the local day is the UTC day')
    at = now.replace(hour=0, minute=10) if now.utcoffset() > datetime.timedelta() else now.replace(hour=23, minute=50)   # another day in UTC
    stamp = at.astimezone(datetime.timezone.utc).isoformat()
    assert fx.local_day(stamp) == at.date() and fx.local_day('') is None
    tx, days = tmp_path / 'tx', []
    tx.mkdir()
    blocks = ({'type': 'tool_use', 'id': 'i', 'name': 'Bash', 'input': {'command': 'x'}}, {'type': 'tool_result', 'tool_use_id': 'i', 'content': 'Exit code 1\nTraceback (most recent call last):\nKeyError: 1'})
    (tx / 'agent-a.jsonl').write_text(''.join(json.dumps({'timestamp': stamp, 'message': {'content': [b]}}, separators=(',', ':')) + '\n' for b in blocks), encoding='utf-8')
    monkeypatch.setattr(fx, 'fault_roots', lambda: [('claude', str(tx), '*.jsonl')])
    monkeypatch.setattr(fx, 'kit_path', lambda *a, **k: str(tmp_path / 'cursor.json'))
    monkeypatch.setattr(fx, 'log_file', lambda s, day=None, create=False: days.append(day) or str(tmp_path / 'faults.jsonl'))
    assert fx.fault_scan(2) == 1 and days == [at.date()]


def test_a_save_that_changes_nothing_is_never_plain_success(levels):
    """N612: a repo or kind value nothing reads was saved as done. N72: a reset said 'default' while a lower level still won."""
    st = levels.st
    for key, value, kw in (('steps.dev.proof', 'off', {'repo': 'r'}), ('steps.dev.proof', 'block', {'kind': 'bug'}),
                           ('steps.dev.precheck.LINT', 'block', {'kind': 'bug'}), ('steps.dev.precheck.LINT', 'warn', {'repo': 'r'})):
        rc, msg, _ = st.set_setting(key, value, decision='d1', layer='user', **kw)
        assert rc == 1 and key in msg, (key, kw, msg)
    rc, msg, _ = st.set_setting('steps.dev.precheck.LINT', 'block', repo='r', layer='user')   # not looser than the team's: read
    assert rc == 0, msg
    for kw in ({'repo': 'r'}, {'kind': 'bug'}):   # the workflow reads these per area
        assert st.set_setting('steps.dev.local', 'off', decision='d1', layer='user', **kw)[0] == 0
    assert st.set_setting('steps.dev.precheck.LINT', 'off', decision='d1', layer='org')[0] == 0
    assert st.set_setting('steps.dev.precheck.LINT', 'block', layer='user')[0] == 0
    rc, msg, _ = st.set_setting('steps.dev.precheck.LINT', 'warn', repo='r', layer='project')   # stricter than the org's, whatever the saver's own
    assert rc == 0, msg
    for layer in ('user', 'machine'):
        assert st.set_setting('gitHost', f'{layer}.example', layer=layer)[0] == 0
    rc, msg, _ = st.set_setting('gitHost', None, layer='machine', reset=True)
    assert rc == 0 and 'still sets it and wins' in msg, msg
