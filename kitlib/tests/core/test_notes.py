"""_kit.notes: scope match (AND across selectors, OR inside one), id replace by level, rank + cap cut, duplicate / similar thresholds,
the org-term refusal and the default level of a save; path notes once per agent, the session cap, live notes once, contradictions;
tidy merges and expires but never an owner-bound note; a retired text saved again flags a regression.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area notes. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os
import os.path as osp
import pytest


def _note(nid, body, level='kit', **kw):
    from _kit import notes
    n = dict(id=nid, kind='lesson', load='start', roles=['devy'], phases=[], project='', source='migrated', status='ok', protect=False,
             created='2026-12-01', updated='2026-12-01', hits=1, body=body)
    n.update(kw)
    d, _ = notes.folder(level, n['project'])
    notes._write(osp.join(d if level != 'kit' else osp.join(notes.paths.KIT_DIR, 'notes'), nid + '.md'), n)


def test_match_and_across_or_inside(kit_env):
    from _kit import notes
    n = dict(roles=['devy', 'revy'], phases=['code'], project='')
    assert notes.matches(n, ['revy'], 'code') and notes.matches(n, ['revy'], 'local')   # local also sees code
    assert not notes.matches(n, ['checky'], 'code') and not notes.matches(n, ['devy'], 'ship')
    s = dict(n, phases=['ship'])   # a code / local agent goes on through ship: it sees ship notes
    assert notes.matches(s, ['devy'], 'code') and notes.matches(s, ['devy'], 'local') and notes.matches(s, ['devy'], 'ship')
    assert notes.matches(dict(n, project='shop'), ['devy'], 'code', ['shop']) and not notes.matches(dict(n, project='shop'), ['devy'], 'code', ['blog'])


def test_higher_level_replaces_by_id(kit_env):
    from _kit import notes
    _note('same', 'kit text about worktrees')
    _note('same', 'user text about worktrees', level='user')
    lines, cut = notes.start(['devy'])
    assert lines == ['- [same] user text about worktrees · user'] and cut == []
    top, low = notes.winners(notes.load_all())
    assert [n['level'] for n in top] == ['user'] and [n['level'] for n in low['same']] == ['kit']


def test_rank_then_cap_cut(kit_env):
    from _kit import notes
    _note('low-hits', 'alpha beta gamma delta', hits=1)
    _note('many-hits', 'epsilon zeta eta theta', hits=9)
    _note('guarded', 'iota kappa lambda mu', protect=True)
    _note('mine', 'nu xi omicron pi', level='machine')
    lines, cut = notes.start(['devy'], cap=10_000)
    assert [x.split(']')[0][3:] for x in lines] == ['guarded', 'mine', 'many-hits', 'low-hits']   # protect, level, hits
    lines, cut = notes.start(['devy'], cap=10_000, max_=2)
    assert len(lines) == 2 and [n['id'] for n in cut] == ['many-hits', 'low-hits']
    _note('long', 'first line rule\n\n**Why:** long history')   # detail behind a pointer
    _note('kept', 'owner rule\nrule two', protect=True)   # a protected rule prints whole
    lines = notes.start(['devy'], cap=10_000)[0]
    assert '- [long] first line rule (more: kitbag.py note show long)' in lines and '- [kept] owner rule rule two' in lines


def test_protected_rule_cut_is_reported(kit_conf):
    from _kit import notes
    _note('bind-a', 'alpha beta gamma delta', kind='rule', protect=True)
    _note('bind-b', 'epsilon zeta eta theta', kind='rule', protect=True)
    _note('tip', 'iota kappa lambda mu')
    assert notes.protected_cut(['devy']) == []   # the default cap holds all three
    kit_conf({'notes': {'cap': {'start': 12}}})   # room for one line: the second rule and the lesson are cut
    assert [n['id'] for n in notes.protected_cut(['devy'])] == ['bind-b']   # lint START-BUDGET fails on it; the lesson cut is fine
    assert notes.protected_cut(['revy']) == []   # another role's rules never count
    for typo in ('12k', 0, True):   # a non-number or <= 0 falls back to the default, step 0 never crashes
        kit_conf({'notes': {'cap': {'start': typo}}})
        assert notes.start_cap() == notes.START_CAP and notes.protected_cut(['devy']) == []


def test_when_loads_only_while_the_settings_hold(kit_conf):
    from _kit import notes
    _note('red-first', 'write the failing test first', when=['steps.dev.tests=test-first|bdd'])
    _note('person-review', 'a person reviews before merge', when=['steps.dev.reviewPerson=on', 'steps.dev.merge!=auto'])
    _note('odd-key', 'loads when its key is unknown', when=['no.such.key=on'])
    _note('any-set', 'only while the key is set', when=['other.key=*'])
    ids = lambda over=None: sorted(x.split(']')[0][3:] for x in notes.start(['devy'], cap=10_000, over=over)[0])
    kit_conf({'steps': {'buildy': {'tests': 'after', 'flow': ['code', 'review'], 'merge': 'auto'}}})
    assert ids() == ['odd-key']   # fail-open: a key set nowhere loads; =* on an unset key does not
    assert 'when: unreadable no.such.key, loaded' in notes.inject_start(['devy'])
    kit_conf({'steps': {'buildy': {'tests': 'bdd', 'flow': ['code', 'review:person'], 'merge': 'mr-only'}}})   # old names: read through their leaf keys
    assert ids() == ['odd-key', 'person-review', 'red-first']   # OR inside one value list, list membership, != (AND across)
    assert ids({'steps.dev.tests': 'after', 'no.such.key': 'off', 'other.key': 'x'}) == ['any-set', 'person-review']   # the overlay (one mode) wins
    assert all(notes.save('x y z', ['devy'], when=[c])[0] == 2 for c in ('steps.dev.tests', 'a==b', 'a=|', 'a=*|b'))
    assert notes.save('x y z', ['devy'], load='find', when=['a=b'])[0] == 2
    assert [n['id'] for n in notes.find(when='steps.dev.merge')] == ['person-review']
    kit_conf({'repos': [{'name': 'a'}, {'name': 'b', 'localTest': 'none'}]})   # <list>[].<field>: any row's set value
    assert notes.when_check({'when': ['repos[].localTest=optional|none']})[0] and not notes.when_check({'when': ['repos[].localTest=optional']})[0]
    blocks = 'a\n<!-- when repos[].localTest=none -->\nb\n<!-- /when -->\n<!-- when repos[].localTest=optional -->\nc\n<!-- /when -->\nd'
    assert notes.when_blocks(blocks) == 'a\nb\nd'   # ROUTER.md as health injects it


def test_when_edit_validates_and_clears(kit_conf):
    from _kit import notes
    _note('mode-only', 'a person reviews before merge', level='user', when=['steps.dev.merge!=auto'])   # a tracked kit note edits only in a worktree
    kit_conf({'steps': {'buildy': {'merge': 'auto'}}})
    assert 'when does not hold' in '\n'.join(notes.why('mode-only', ['devy']))
    assert notes.edit('mode-only', load='find')[0] == 2 and notes.edit('mode-only', when=['steps.dev.merge'])[0] == 2
    assert notes.edit('mode-only', when=[])[0] == 0 and notes.get('mode-only')['when'] == []   # --no-when
    _note('owner-rule', 'merge only after review', level='user', kind='rule')
    assert notes.edit('owner-rule', when=['steps.dev.merge=auto'])[0] == 1   # a when on owner words: the owner only


def test_lint_names_the_agent_whose_skill_rule_is_cut(kit_conf, kitbag):
    kb, found = kitbag, []
    kit = kit_conf({'notes': {'cap': {'start': 12}}})
    k = type('K', (), {'dir': str(kit), 'texts': {}})()   # no agent file text: step 0 roles = agent + skill
    _note('bind-a', 'alpha beta gamma delta', kind='rule', protect=True, roles=['crafty'])   # devy's skill, not the agent id
    _note('bind-b', 'epsilon zeta eta theta', kind='rule', protect=True, roles=['crafty'])
    _note('lone', 'iota kappa lambda mu', kind='rule', protect=True, roles=['nobody'])   # no agent loads it: never a finding
    kb.protected_start_lint(k, lambda code, where, msg: found.append((code, where, msg)))
    devy = [f for f in found if f[1] == 'agents/devy.md']
    assert devy and all(f[0] == 'START-BUDGET' and 'bind-b' in f[2] for f in devy) and not any('lone' in f[2] for f in found)


def test_lint_measures_each_mode_and_checks_when_tags(kit_conf, kitbag):
    kb, found = kitbag, []
    kit = kit_conf({'notes': {'cap': {'start': 12}}, 'steps': {'dev': {'tests': 'after'}}})
    k = type('K', (), {'dir': str(kit), 'texts': {}})()
    _note('bind-a', 'alpha beta gamma delta', kind='rule', protect=True, roles=['crafty'])
    _note('red-first', 'epsilon zeta eta theta', kind='rule', protect=True, roles=['crafty'], when=['steps.dev.tests=test-first'])
    kb.protected_start_lint(k, lambda *f: found.append(f))
    assert not found   # default mode: the tdd rule does not load, nothing is cut
    kb.protected_start_lint(k, lambda *f: found.append(f), {'steps.dev.tests': 'test-first'}, 'tdd')
    assert found and all('in mode tdd' in f[2] for f in found)
    real = type('K', (), {'dir': osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'texts': {}})()
    bad = kb.plugin('note').mode_tag(real, ['steps.dev.tests=red', 'no.such.key=on', 'steps.dev.merge=mr-only|auto'])
    assert len(bad) == 2 and 'red' in bad[0] and 'no.such.key' in bad[1]
    assert kb.plugin('note').mode_tag(real, ['steps.custom=on']) and not kb.plugin('note').mode_tag(real, ['steps.custom=*'])   # a map: set / unset only
    k2 = type('K', (), {'dir': real.dir, 'files': ['skills/x/SKILL.md', 'skills/x/references/a.md', 'ROUTER.md'],
                        'texts': {'skills/x/SKILL.md': '`steps.dev.tests: test-first`\n`steps.dev.tests: after`\nrun `steps.custom`',
                                  'skills/x/references/a.md': '`steps.dev.tests: bdd`', 'ROUTER.md': '`steps.dev.merge: mr-only`'}})()
    assert [w[1] for w in kb.plugin('note').warn_hook(k2) if w[0] == 'MODE-UNTAGGED'] == ['skills/x/SKILL.md:1', 'skills/x/SKILL.md:3']   # start docs only, non-default values, map keys
    k3, probs = type('K', (), {'dir': real.dir, 'repo_files': [], 'files': ['ROUTER.md', 'x.md'], 'texts': {
        'ROUTER.md': '<!-- when steps.dev.merge=red -->\nx\n<!-- /when -->\n', 'x.md': '<!-- when steps.custom=* -->\n<!-- /when -->\n'}})(), []
    kb.plugin('note').lint_hook(k3, probs, {})
    assert [(p[0], p[1]) for p in probs] == [('MODE-TAG', 'ROUTER.md'), ('MODE-TAG', 'x.md')] and 'red' in probs[0][2]   # a bad value; a block outside ROUTER.md


def test_start_doc_errors_flow_blocks_skill_names_and_dup_facts():
    import importlib
    from helpers import kit_import_path
    kit_import_path('bossy')
    real = osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))))
    same = 'Never print or copy a value from a local settings file anywhere.'
    texts = {'AGENTS.md': f'code -> goals doc -> local loop -> review -> merge\nHeartbeat every 15 min (`supervise.heartbeatMinutes`).\n{same}\n'
                          'one area\'s tasks per agent (`buildy.grouping`)\n| E7 | a run ends | the merge -> a test of it -> note it -> cleanup later |\n',
             'ROUTER.md': '<!-- when steps.dev.mr=off -->\ncode -> MR -> review -> merge\n<!-- /when -->\nonly `steps.dev.review` here\n',
             'agents/a.md': f'---\nname: a\n---\n**Kind** x\n**Load first:** y\n## Steps\n**Finish:** z\n{same}\n',
             'agents/b.md': '**Load first:** y\n**Kind** x\n## Rules\n**Finish:** z\n',
             'skills/envy/SKILL.md': '---\nname: local-env\n---\nlearn -Skill local-env\n**Files** read or run each only at its step, never in between.\n',
             'skills/pokey/SKILL.md': '---\nname: pokey\n---\n**Files** read or run each only at its step, never in between.\n'}
    k, probs = type('K', (), {'dir': real, 'files': sorted(texts), 'texts': texts, 'repo_files': []})(), []
    mod = importlib.import_module('kitbag').plugin('note')
    mod.lint_hook(k, probs, {})   # errors, not warnings
    assert not [w for w in mod.warn_hook(k) if w[0] in ('FLOW-LITERAL', 'AGENT-BLOCK', 'SKILL-NAME', 'DUP-FACT')]   # reported once
    got = sorted((w[0], w[1]) for w in probs)
    assert got == [('AGENT-BLOCK', 'agents/b.md'), ('DUP-FACT', 'AGENTS.md:3'), ('FLOW-LITERAL', 'AGENTS.md:1'), ('FLOW-LITERAL', 'AGENTS.md:2'),
                   ('SKILL-NAME', 'skills/envy/SKILL.md'), ('SKILL-NAME', 'skills/envy/SKILL.md:4')]   # ROUTER when blocks, the Files block header: exempt


def test_flow_line_renders_the_settings_at_step_0(kit_conf):
    from _kit import notes, steps
    kit_conf({'deploy': {'trigger': 'owner'}, 'holdMerge': []})
    assert steps.flow_line('dev') == ('FLOW dev: code -> tests -> goals doc -> local loop (rounds 1) -> MR -> review -> CI -> merge -> testing doc -> promoted'
                                      ' -> deploy word -> inTest')
    assert steps.flow_line('test') == 'FLOW test: prepare -> test -> retry NOT_TESTED -> verify -> note audit -> QA report -> comment -> closed -> cleanup'
    kit_conf({'steps': {'dev': {'localWaiverRule': 'rule-x'}, 'docs': {'goals': 'off'}, 'byRepo': {'web': {'steps.dev.review': 'off'}}},
              'holdMerge': ['web'], 'deploy': {'trigger': 'auto', 'triggers': {'staging': 'ask'}}})
    assert steps.flow_lines(['dev'], ['web', 'api'], {'steps.dev.ci': 'before-review'}) == [   # off drops, waiver and held repos shown, over wins, one repo line
        'FLOW dev: code -> tests -> local loop (rounds 1, waiver rule-x) -> MR -> review -> CI (before review) -> merge (held: web) -> testing doc -> promoted'
        ' -> auto deploy (by target: staging ask) -> inTest',
        'FLOW dev repo web: code -> tests -> local loop (rounds 1, waiver rule-x) -> MR -> CI (before review) -> merge (held: web) -> testing doc -> promoted'
        ' -> auto deploy (by target: staging ask) -> inTest']
    assert steps._shown({'a': 'auto', 'b': 'auto', 'c': 'auto', 'd': 'auto', 'e': 'ask'}) == '4 auto, e ask' and steps._shown(True) == 'all'   # a map over 3 keys: counted
    kit = kit_conf({'steps': {'dev': {'mr': 'off', 'local': 'off'}, 'test': {'verify': 'off'}}})
    own = steps.flow_line('dev', kit=kit, over={'steps.tracker.inTest': 'off'})   # the given kit's layers; a class c pin refused; deploy.trigger unset: owner
    assert 'push, no MR' in own and own.endswith('-> deploy word -> inTest')
    assert steps.flow_line('dev', over={'steps.dev.tests': 'test-first'}).startswith('FLOW dev: tests -> code -> goals doc -> push, no MR -> testing doc')   # mr off drops review, CI, merge
    assert notes.inject_start(['crafty']).startswith('FLOW dev: ') and notes.inject_start(['pokey']).startswith('FLOW test: prepare -> test -> retry NOT_TESTED -> note audit')
    assert 'FLOW' not in notes.inject_start(['kitty'])
    assert notes.start_context('# R\n<!-- flow test -->\nend', ['bossy']).startswith('# R\nFLOW test: ') and 'FLOW dev' not in notes.start_context('# R\n<!-- flow test -->', ['bossy'])
    assert notes.start_context('# R', ['bossy']).split('\n\n')[0].split('\n')[0].startswith('FLOW dev: ')   # no mark: before ROUTER.md


def test_budget_modes_compare_and_exit(kit_conf, tmp_path, capsys, monkeypatch, kitbag):
    kb = kitbag
    k = type('K', (), {'dir': str(kit_conf({})), 'texts': {}, 'files': []})()
    monkeypatch.setattr(kb, 'mode_overlays', lambda k: {'tdd': {'steps.dev.tests': 'test-first'}})
    monkeypatch.setattr(kb, 'start_rows', lambda k, ov=None: [('devy', 100, 50 if ov else 40)])
    monkeypatch.setattr(kb, 'phase_rows', lambda k, ov=None: [])
    old = tmp_path / 'old.json'
    old.write_text('{"tdd": {"devy": 140}}')
    assert kb.budget_modes(k, {'--compare': str(old)}) == 0
    out = capsys.readouterr().out
    assert '(+10)' in out and '[mode-only +10]' in out
    assert kb.budget_modes(k, {'--compare': str(tmp_path / 'none.json')}) == 2   # a missing saved run is no clean compare
    monkeypatch.setattr(kb, 'instr_cap', lambda *a: 120)
    assert kb.budget_modes(k, {}) == 1 and 'devy in tdd' in capsys.readouterr().out


ROUTER_CRLF = '# R\r\n<!-- when no.such.key=on -->\r\nmode text\r\n<!-- /when -->\r\n'


def _main_lint(kit, router):
    import importlib
    from helpers import kit_import_path
    kit_import_path('bossy')
    found, k = [], type('K', (), {'dir': str(kit), 'texts': {'ROUTER.md': router}})()
    return importlib.import_module('kitbag').main_start_lint(k, lambda *f: found.append(f)), found


def test_start_context_rules_first_no_cr(kit_conf):
    from _kit import notes
    kit_conf({})
    _note('own-rule', 'alpha beta gamma delta', kind='rule', load='always', protect=True, roles=['bossy'])
    ctx = notes.start_context(ROUTER_CRLF, ['bossy'])
    assert ctx.index('own-rule') < ctx.index('# R') and '\r' not in ctx and 'mode text' in ctx   # an unset key's block loads (fail-open)
    more = '# R\r\n<!-- at start: - rows: More -->\r\n| R9 | x | y |\r\n<!-- /at start -->\r\nend\r\n'
    assert notes.start_context(more, []) == '# R\n- rows: More\nend'   # an at-start block: its pointer line only


def test_main_start_lint_passes_at_target(kit_conf):
    from _kit import notes
    kit = kit_conf({})
    room = notes.START_TARGET - notes.STATUS_ROOM - len(notes.start_context(ROUTER_CRLF, ['bossy']))
    n, found = _main_lint(kit, ROUTER_CRLF + 'x' * room)
    assert n + notes.STATUS_ROOM == notes.START_TARGET and not found


def test_main_start_lint_fails_one_char_over(kit_conf):
    from _kit import notes
    kit = kit_conf({})
    room = notes.START_TARGET - notes.STATUS_ROOM - len(notes.start_context(ROUTER_CRLF, ['bossy']))
    assert [f[:2] for f in _main_lint(kit, ROUTER_CRLF + 'x' * (room + 1))[1]] == [('START-BUDGET', 'ROUTER.md')]


def test_inject_start_main_names_bound_by_id_while_context_fits(kit_conf):
    from _kit import notes
    import pathlib
    kit = pathlib.Path(kit_conf({}))
    _note('own-rule', 'alpha beta gamma delta', kind='rule', load='always', protect=True, roles=['bossy'])
    (kit / 'ROUTER.md').write_text(ROUTER_CRLF, encoding='utf-8')
    main = notes.inject_start(['bossy'])
    assert '(1 bound rules: in full in your SessionStart context' in main and 'alpha beta' not in main
    assert 'own-rule' not in notes.inject_start(['devy'])
    (kit / 'ROUTER.md').write_text('x' * notes.HOOK_CAP, encoding='utf-8')   # over the hook cap: step 0 prints them in full
    assert 'alpha beta' in notes.inject_start(['bossy'])


def test_fit_status_keeps_whole_lines_action_first():
    from bossy.lib import kit_admin
    beat, other = 'heartbeat: CronCreate ' + 'p' * 300, 'kit: ' + 'k' * 300
    assert kit_admin.fit_status([other, beat], 2000) == f'{other} | {beat} (bossy Events)'
    out = kit_admin.fit_status([other, beat], 500)
    assert out == f'{beat} (bossy Events; 1 more: bossy.py health)'   # whole lines only, the heartbeat first
    pc = 'D:/k/pyc'   # health's bytecode line: on when writes are off or no shared folder is set
    assert [bool(kit_admin.pyc_line(e)) for e in ({'PYTHONPYCACHEPREFIX': pc}, {'PYTHONPYCACHEPREFIX': pc, 'PYTHONDONTWRITEBYTECODE': ''},
                                                  {'PYTHONPYCACHEPREFIX': pc, 'PYTHONDONTWRITEBYTECODE': '1'}, {})] == [False, False, True, True]


@pytest.mark.real
def test_session_start_of_an_agent_session_skips_router_and_status(run, kit):
    """A kit crew agent run with --agent (local or headless): health adds no router or status; a custom main-thread agent keeps them."""
    import json
    from _kit import notes
    af, nf = osp.join(str(kit), 'agents', 'revy.md'), osp.join(str(kit), 'notes', 'own-revy.md')
    os.makedirs(osp.dirname(af), exist_ok=True)   # the copy has no agents/: one crew agent file, removed after (a reused slot)
    with open(af, 'w', encoding='utf-8') as fh:
        fh.write('---\nname: revy\n---\nStart: kitbag.py note inject --role revy\n')
    notes._write(nf, dict(id='own-revy', kind='rule', load='always', roles=['revy'], phases=[], project='', source='migrated', status='ok', protect=True,
                          created='2026-12-01', updated='2026-12-01', hits=1, body='alpha beta gamma delta'))
    hk = lambda src, at: json.dumps({'hook_event_name': 'SessionStart', 'source': src, 'session_id': 's9', 'agent_type': at})
    try:
        assert run('bossy', 'health', stdin=hk('startup', 'revy')).stdout.strip() == ''
        out = run('bossy', 'health', stdin=hk('compact', 'revy')).stdout   # after a compaction: its roles' rules only
        assert 'alpha beta gamma delta' in out and '# Router' not in out and 'bossy Events' not in out
        assert '# Router' in run('bossy', 'health', stdin=hk('startup', 'my-main')).stdout
    finally:
        for f in (af, nf):
            os.remove(f)


def test_start_rows_omit_claude_md_keeps_only_skill_descriptions(monkeypatch, kitbag):
    kb = kitbag
    texts = {'agents/steppy.md': '---\nname: steppy\nomitClaudeMd: true\n---\n', 'agents/devy.md': '---\nname: devy\n---\n',
             'skills/crafty/SKILL.md': '---\nname: crafty\ndescription: ' + 'x' * 40 + '\n---\n'}
    k = type('K', (), {'dir': 'kit', 'files': [], 'texts': texts, 'skills': ['crafty']})()
    monkeypatch.setattr(kb, 'manifest', lambda d: {'agents': {'devy': {}, 'steppy': {}}})
    monkeypatch.setattr(kb, 'read', lambda p: 'y' * 400)   # CLAUDE.md, AGENTS.md: 100 tokens each
    monkeypatch.setattr(kb, 'note_tokens', lambda *a, **kw: 0)
    monkeypatch.setattr(kb, 'start_local', lambda k: (None, 0))
    monkeypatch.setattr(kb, 'start_standing', lambda k: 0)
    monkeypatch.setattr(kb, 'step0_roles', lambda *a: [])
    assert {r: a for r, a, _ in kb.start_rows(k)} == {'devy': 210, 'steppy': 10}   # skill descriptions 10 + CLAUDE.md + AGENTS.md
    # frontmatter `skills: crew` preloads the shared crew contract: its SKILL.md counts in the agent's own tokens
    own = {r: o for r, _, o in kb.start_rows(k)}
    texts['agents/devy.md'] = '---\nname: devy\nskills: crew\n---\n'
    assert {r: o for r, _, o in kb.start_rows(k)} == {'devy': own['devy'] + 100, 'steppy': own['steppy']}
    texts['agents/devy.md'] = '---\nname: devy\n---\n'
    # lint START-GROWTH (owner 2026-12-10): kit-file start tokens over _manifest.caps.start fail until budget --accept records why
    monkeypatch.setattr(kb, 'manifest', lambda d: {'agents': {'devy': {}, 'steppy': {}}, 'caps': {'start': {'_why': 'x', 'devy': 300, 'steppy': 5}}})
    monkeypatch.setattr(kb, 'start_local', lambda k: (0, 7))   # local rules: never growth (not the same on every clone)
    assert kb.start_kit_rows(k) == {'devy': 310, 'steppy': 110} and kb.start_growth(k) == [('devy', 310, 300), ('steppy', 110, 5)]
    # installed kit: tools grants smudged into agents/*.md are machine-local, never growth (the clean file counts: 31 bytes = 8)
    monkeypatch.setattr(kb, 'manifest', lambda d: {'agents': {'devy': {'tools': 'Read'}, 'steppy': {}}, 'caps': {'start': {'devy': 218}}})
    monkeypatch.setattr(kb, 'read', lambda p: '---\nname: devy\ntools: Read, mcp__db\n---\n' if p.endswith('devy.md') else 'y' * 400)
    assert kb.start_kit_rows(k)['devy'] == 218 and kb.start_growth(k) == []


def test_start_local_counts_main_clone_rules_from_a_worktree(tmp_path, monkeypatch, kitbag):
    """In a worktree, start_local counts the main clone's local rules and notes; standing rules count apart."""
    kb = kitbag
    live, wt = tmp_path / 'live', tmp_path / 'wt'
    (live / 'rules' / 'notes').mkdir(parents=True)
    wt.mkdir()
    (live / 'rules' / 'org.local.md').write_text('r' * 400, encoding='utf-8')   # 100 tokens
    (live / 'rules' / 'notes' / 'n.md').write_text('n' * 40, encoding='utf-8')   # 10
    (live / kb.STANDING_MD).write_text('s' * 80, encoding='utf-8')   # 20, counted apart
    monkeypatch.setattr(kb, 'main_clone', lambda d: str(live))
    k = type('K', (), {'dir': str(wt), 'texts': {}, 'skills': [], 'local_rules': []})()
    assert kb.start_local(k) == (0, 110) and kb.start_standing(k) == 20


def test_skill_start_counts_the_named_parts(monkeypatch, kitbag):
    kb = kitbag
    skill = '\n' * 39 + '1. early\n## Steps\n1. a\n2. b\n3. c\n## Events\n| E5 | ee |\n| E6 | ff |\n**Rule** rr\n\nmore\n**Next** ' + 'z' * 400
    monkeypatch.setattr(kb, 'read', lambda p: skill)
    k = lambda line: type('K', (), {'dir': 'kit', 'texts': {'agents/x.md': line}})()
    whole = (len(skill) + 3) // 4
    assert kb.skill_start_tokens(k('`<kit>/skills/s/SKILL.md`, follow it'), 'x', 's') == whole   # no part named: the whole file
    assert kb.skill_start_tokens(k('`<kit>/skills/s/SKILL.md` "Nope"'), 'x', 's') == whole   # a part that matches nothing: whole
    part = kb.skill_start_tokens(k('`<kit>/skills/s/SKILL.md` Steps 1-2, E5 and "Rule"'), 'x', 's')
    assert part == (len('\n' * 39 + '1. early\n1. a\n2. b\n| E5 | ee |\n**Rule** rr\n\nmore') + 3) // 4   # top 40 lines + each part (steps under ## Steps)


def test_cost_run_sums_each_steps_own_always(monkeypatch, capsys, kitbag):
    import json
    ad = kitbag.plugin('admin')
    monkeypatch.setattr(ad, 'start_rows', lambda k: [('devy', 210, 1), ('steppy', 10, 1)])
    monkeypatch.setattr(ad, 'load', lambda kit: None)
    monkeypatch.setattr(ad, 'preload_tokens', lambda k: {'devy': 40})   # devy's `skills: crew` loads whole per step; steppy preloads none
    monkeypatch.setattr(ad, 'workflow_calls', lambda kit: [{'wf': 'buildy', 'agentType': t, 'tokens': 5} for t in ('devy', 'steppy', 'steppy')])
    assert ad.cmd_cost(['--json']) == 0
    assert json.loads(capsys.readouterr().out)[-1] == {'agent': 'run: buildy (3 steps)', 'always': 270, 'files': 15, 'total': 285}


def test_start_note_without_role_or_session_refused(kit_env):
    from _kit import notes
    assert notes.save('alpha rule for nobody', [])[0] == 2


def test_start_note_without_role_defaults_to_board_session_type(kit_env, monkeypatch, capsys):
    from helpers import kit_import_path
    kit_import_path('bossy')
    import kitbag_note
    from _kit import notes, paths
    os.makedirs(paths.kit_path('board'), exist_ok=True)
    for tok, row in (('kitty-x-1', '{"type": "kitty"}'), ('kitty-x-2', '{"type": "kitty", "status": "left"}'), ('co-1', '{"type": "coordinator"}')):
        with open(osp.join(paths.kit_path('board'), tok + '.json'), 'w', encoding='utf-8') as h:
            h.write(row)
    assert notes.save('alpha rule for nobody', [], session='kitty-x-2')[0] == 2   # left row
    assert notes.save('alpha rule for nobody', [], session='co-1')[0] == 2   # not a crew skill
    monkeypatch.setattr(kitbag_note, '_session', lambda given: given or 'kitty-x-1')   # the --session flag / lookup boundary
    assert notes.save('alpha rule for nobody', [], session=kitbag_note._session(''))[0] == 0
    assert notes.find('alpha rule')[0]['roles'] == ['kitty']
    assert notes.save('alpha beta for kitty', ['kitty'])[0] == 0
    import importlib
    plug = importlib.import_module('kitbag').plugin('note')   # a plugin gets kitbag's names only through kitbag
    monkeypatch.setattr(plug, 'FIND_ROWS', 1)   # note find <words>: the best rows, the rest counted
    capsys.readouterr()
    assert plug.cmd_note(['find', 'alpha', 'beta']) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2 and 'alpha beta' in out[0] and out[1] == '(1 more, lower rank: --n 0 for all)'
    assert plug.cmd_note(['find', 'alpha', '--n', '0']) == 0 and len(capsys.readouterr().out.splitlines()) == 2


def test_rule_or_decision_needs_owner_words(kit_env):
    from _kit import notes
    rc, msg = notes.save('never rebase a shared branch', ['devy'], kind='rule')
    assert rc == 1 and msg.startswith('REFUSED kind rule'), msg
    assert notes.save('never rebase a shared branch', ['devy'], kind='rule', source='owner')[1].startswith('SAVED user/')
    assert notes.edit(notes.find('rebase')[0]['id'], kind='decision')[0] == 1   # an agent cannot raise a note to a decision either
    assert notes.edit(notes.find('rebase')[0]['id'], kind='decision', by='owner')[0] == 0
    assert notes.save('merge producers before consumers', ['devy'], kind='decision', source='retro')[0] == 0   # a retro carries owner words
    assert notes.save('push straight to main', ['devy'], load='always')[1].startswith('REFUSED load always')   # agent text never loads everywhere


def test_duplicate_bumps_similar_asks(kit_env):
    from _kit import notes
    _note('wt-sync', 'rebase the worktree with wt sync before every push to main')
    rc, msg = notes.save('rebase the worktree with wt sync before every push', ['devy'])
    assert rc == 0 and msg.startswith('DUPLICATE kit/wt-sync hits 2'), msg
    rc, msg = notes.save('rebase the worktree with wt sync before every push to main', ['devy'], level='user', nid='wt-sync', source='retro')
    assert rc == 0 and msg.startswith('SAVED user/wt-sync') and 'replaces kit/wt-sync' in msg, msg   # an override is no duplicate of itself
    rc, msg = notes.save('rebase the worktree with wt sync before editing files', ['devy'])
    assert rc == 1 and msg.startswith('SIMILAR ') and 'wt-sync' in msg, msg
    rc, msg = notes.save('rebase the worktree with wt sync before editing files', ['devy'], new=True)
    assert rc == 0 and msg.startswith('SAVED kit/'), msg


def test_default_level_pick():
    from _kit import notes
    assert notes.pick_level('owner', 'shop', True) == 'user'   # owner words stay the person's, whatever they name
    assert notes.pick_level('agent:devy-1', '', False, workspace='D:/other') == 'user'   # a fact of a folder outside the kit
    assert [notes.pick_level('agent', p, o) for p, o in (('shop', False), ('', True), ('', False))] == ['project', 'org', 'kit']


def test_new_never_beats_ok(kit_env):
    from _kit import notes
    _note('same', 'reviewed kit text')
    _note('same', 'unreviewed user text', level='user', status='new')
    _note('fresh', 'a new rule ranks after any reviewed note', kind='rule', status='new')
    _note('plain', 'a reviewed preference', kind='preference')
    lines, _ = notes.start(['devy'], cap=10_000)
    assert [x.split(']')[0][3:] for x in lines] == ['same', 'plain', 'fresh'] and 'reviewed kit text' in lines[0]


def test_workspace_notes_load_only_in_their_folder(kit_env, kitbag):
    from _kit import notes
    home, away = notes.kit_ws(), notes.ws_norm(osp.join(notes.kit_ws(), '..', 'elsewhere-ws'))
    _note('here-tip', 'a kit tip for devy')
    _note('away-rule', 'only in the other folder', level='user', roles=[], workspace=away)
    _note('mine', 'a person fact for every folder', level='user', roles=[])
    ids = lambda ws: sorted(x.split(']')[0][3:] for x in notes.inject_start([], ws=ws).splitlines()[1:])
    assert ids(away) == ['away-rule', 'mine'] and ids(home) == ['here-tip', 'mine']
    assert notes.save('only in the other folder too', ['devy'], workspace=away, level='kit')[0] == 2
    _note('here-tip', 'the same id for the other folder', level='user', roles=[], workspace=away)
    assert ids(home) == ['here-tip', 'mine'] and 'a kit tip' in notes.inject_start(['devy'])   # another folder's note never hides this one's
    assert not notes.ws_ok({'workspace': home, 'roles': []}, home + '2', home) and notes.ws_ok({'workspace': home, 'roles': []}, notes.ws_norm(home + '/x'), home)
    cmd_note = kitbag.plugin('note').cmd_note
    assert cmd_note(['edit', 'mine', '--level', 'user', '--role', 'kitty', '--workspace', away]) == 0   # dec-agents-see: its folder, plus kitty in the kit
    assert 'mine' in ids(away) and 'a person fact' in notes.inject_start(['kitty']) and 'a person fact' not in notes.inject_start(['devy'])


def test_memory_migrate_maps_levels_and_counts(kit_env, tmp_path):
    from _kit import notes
    fm = lambda name, typ, body: f'---\nname: {name}\ndescription: "{name} hook"\nmetadata:\n  type: {typ}\n  updated: 2026-11-01\n---\n{body}\n'
    (tmp_path / 'MEMORY.md').write_text('<!-- notes in app/: D:\\Work\\App -->\n<!-- notes in web/: D:\\Work\\Web -->\n', encoding='utf-8')
    for fo, name, typ, body in (('_global', 'disk-tool', 'reference', 'the disk report script'), ('_global', 'soft-colours', 'feedback', 'muted colours'),
                                ('app', 'no-bench', 'feedback', 'ask before a benchmark'), ('app', 'leak', 'project', 'password: hunter22secret'),
                                ('web', 'no-bench', 'feedback', 'never run the web load test'), ('lost', 'x', 'user', 'no folder in the index')):
        (tmp_path / fo).mkdir(exist_ok=True)
        (tmp_path / fo / f'{name}.md').write_text(fm(name, typ, body), encoding='utf-8')
    rc, msg = notes.migrate('memory', src=str(tmp_path))
    assert rc == 0 and 'memory: 6 in, 4 notes, 0 already there, 2 refused, 0 dropped' in msg, msg
    got = {n['id']: n for n in notes.load_all()}
    assert len([n for n in got.values() if 'bench' in n['body'] or 'load test' in n['body']]) == 2   # one file name in two folders: two notes
    assert got['disk-tool']['level'] == 'machine' and got['disk-tool']['load'] == 'find'
    assert got['soft-colours']['protect'] and got['soft-colours']['kind'] == 'decision' and got['soft-colours']['load'] == 'find'   # never in every role's cap
    assert got['no-bench']['workspace'] == 'D:/Work/App' and got['no-bench']['load'] == 'start' and 'leak' not in got and 'x' not in got
    assert 'memory: 6 in, 0 notes, 4 already there' in notes.migrate('memory', src=str(tmp_path))[1]   # a rerun writes nothing twice


def test_rules_migrate_keeps_globs_and_derives_repos(kit_env, tmp_path):
    from _kit import notes
    (tmp_path / 'repo-wide.md').write_text('---\npaths:\n  - "**/*shop-api/**"\n  - "**/blog-web/**"\n---\n\n# Repo rules\n\n- one\n', encoding='utf-8')
    (tmp_path / 'by-file.md').write_text('---\npaths:\n  - "**/*.sql"\n  - "**/shop-api/**"\n---\n- two\n', encoding='utf-8')
    (tmp_path / 'plain.md').write_text('- three\n', encoding='utf-8')
    rc, msg = notes.migrate_rules([str(tmp_path / f) for f in ('repo-wide.md', 'by-file.md', 'plain.md')], 'shop')
    assert rc == 0 and msg.endswith('rules: 3 in, 3 notes, 0 dropped') and not list(tmp_path.glob('*.md')), msg
    got = {n['id']: n for n in notes.load_all()}
    assert got['repo-wide']['repos'] == ['shop-api', 'blog-web'] and got['repo-wide']['paths'] == [] and got['repo-wide']['body'].startswith('# Repo rules')
    assert got['by-file']['repos'] == [] and got['by-file']['paths'] == ['**/*.sql', '**/shop-api/**']   # one file-level glob: all kept as written
    assert got['plain']['load'] == 'always' and all(n['kind'] == 'rule' and n['protect'] and n['level'] == 'project' for n in got.values() if n['id'] in ('repo-wide', 'by-file', 'plain'))
    (tmp_path / 'by-file.md').write_text('- again\n', encoding='utf-8')
    assert notes.migrate_rules([str(tmp_path / 'by-file.md')], 'shop')[0] == 2   # an id taken at its level: refused, the file stays
    (tmp_path / 'flow.md').write_text('---\npaths: ["**/*.sql"]\n---\n- four\n', encoding='utf-8')
    (tmp_path / 'twice.md').write_text('- five\n', encoding='utf-8')
    for args in ([str(tmp_path / 'flow.md')], [str(tmp_path / 'twice.md')] * 2):   # an unread paths: form, one id twice: refused, nothing written
        assert notes.migrate_rules(args)[0] == 2
    assert (tmp_path / 'flow.md').exists() and (tmp_path / 'twice.md').exists() and 'twice' not in {n['id'] for n in notes.load_all()}


def test_push_takes_migrated_rule_deletions_only(kit_env, monkeypatch, tmp_path):
    from _kit import notes
    calls = []
    (tmp_path / '.git').mkdir()
    monkeypatch.setattr(notes.config, 'org_dir', lambda kit=None: str(tmp_path))
    out = ' M rules/edited.md\n D rules/moved.md\n D "rules/a b.md"\n?? notes/project/p/moved.md\n'

    def git(repo, *a):
        calls.append(a)
        return type('R', (), {'code': 0, 'out': out if 'status' in a else '', 'err': ''})()
    monkeypatch.setattr(notes.proc, 'git', git)
    assert notes.push() == (0, 'note push: 3 note file(s) pushed to the org repo')
    assert calls[1] == ('add', '-A', '--', 'notes', 'rules/moved.md', 'rules/a b.md')   # the edited rule file stays out
    out = ' M rules/edited.md\n'
    assert notes.push() == (0, 'note push: nothing to commit')


def test_pending_folds_into_worktree_notes(kit_env, monkeypatch):
    from _kit import notes
    rc, msg = notes.save('alpha beta gamma delta epsilon', ['devy'])
    assert rc == 0 and 'pending' in msg, msg   # the live clone stays clean
    monkeypatch.setattr(notes, 'is_worktree', lambda kit=None: True)
    monkeypatch.setattr(notes.proc, 'git', lambda *a: type('R', (), {'code': 1})())   # not on origin/main yet
    assert notes.fold()[0] == 0 and notes.fold()[0] == 0
    kit = [n for n in notes.load_all() if n['level'] == 'kit']
    assert [n['pending'] for n in kit] == [False] and kit[0]['status'] == 'ok'   # one tracked copy, reviewed


def test_project_name_is_one_folder():
    from _kit import notes
    ns, _ = notes.lessons_to_notes('## crafty, revy\n- [ship] do x -> y (3×)\n### Project: RM/HM web (shared)\n- z -> w\n', [], 'm', set())
    assert ns[0]['roles'] == ['crafty', 'revy'] and ns[0]['phases'] == ['ship'] and ns[0]['hits'] == 3
    assert ns[1]['project'] == 'rm-hm-web-shared' and notes.proj_slug('../x') == 'x'


def test_org_term_refused_at_kit_and_default_levels(kit_env, monkeypatch):
    from _kit import notes
    monkeypatch.setattr(notes, 'org_terms', lambda: ['acmecorp'])
    rc, msg = notes.save('the acmecorp tracker needs a login first', ['devy'], level='kit')
    assert rc == 1 and msg.startswith('REFUSED org term') and '--level org' in msg, msg
    assert notes.save('the acmecorp tracker needs a login first', ['devy'])[1].startswith('SAVED org/')
    assert notes.save('the shop api pages its lists by cursor', ['devy'], project='shop')[1].startswith('SAVED project/')
    assert osp.isdir(osp.join(notes.folder('project', 'shop')[0]))
    assert notes.save('never rebase a shared branch', ['devy'], source='owner')[1].startswith('SAVED user/')
    assert notes.save('password: hunter22secret', ['devy'])[1].startswith('REFUSED secret')


def test_repo_import_render_is_deterministic_and_check_finds_drift(kit_env, tmp_path):
    from _kit import notes
    repo = tmp_path / 'shop-api'
    (repo / 'docs' / 'agents').mkdir(parents=True)
    (repo / 'CLAUDE.md').write_text('# Shop API\n\n## Rules\n- typed DTOs only\n\n## Read on demand\n- `docs/agents/testing.md`\n\n'
                                    '## Testing\nrun `mvn test`, see `docs/agents/testing.md`\n```\n## not a heading\n```\n', encoding='utf-8')
    (repo / 'docs' / 'agents' / 'testing.md').write_text('# ref\nmoved\n\n## Containers\n- one heavy job at a time\n', encoding='utf-8')
    spec = {'project': 'shop', 'repo': str(repo), 'areas': {'testing': {'paths': ['**/test/**']}},
            'files': [{'file': 'CLAUDE.md', 'sections': {'Read on demand': '-', 'Testing': 'testing'}},
                      {'file': 'docs/agents/testing.md', 'area': 'testing', 'sections': {'': '-'}}]}
    assert notes.import_repo(spec)[0] == 0 and notes.import_repo(spec)[0] == 0   # a rerun replaces, never doubles
    assert len(notes.repo_notes('shop-api')) == 4
    rc, msg = notes.render_repo(str(repo))
    assert rc == 0 and 'REMOVED docs/agents/testing.md' in msg, msg   # its notes render to the area file
    mdc = (repo / '.cursor' / 'rules' / 'testing.mdc').read_text(encoding='utf-8')
    assert '## not a heading' in mdc and '.cursor/rules/testing.mdc' in mdc and 'docs/agents/testing.md' not in mdc   # fence kept, link follows
    first = {p: p.read_bytes() for p in repo.rglob('*') if p.is_file()}
    assert notes.render_repo(str(repo))[1].endswith('0 written, 0 removed, 2 unchanged (CLAUDE.md %d B)' % len(first[repo / 'CLAUDE.md']))
    assert {p: p.read_bytes() for p in repo.rglob('*') if p.is_file()} == first and notes.render_repo(str(repo), check=True)[0] == 0
    (repo / 'CLAUDE.md').write_bytes(first[repo / 'CLAUDE.md'].replace(b'\n', b'\r\n'))   # a CRLF checkout is no drift
    assert notes.render_repo(str(repo), check=True)[0] == 0
    (repo / 'CLAUDE.md').write_text('hand edit', encoding='utf-8')
    (repo / '.cursor' / 'rules' / 'old.mdc').write_text(f'<!-- {notes.GENERATED} -->\n', encoding='utf-8')
    rc, msg = notes.render_repo(str(repo), check=True)
    assert rc == 1 and 'DRIFT CLAUDE.md (differs)' in msg and 'DRIFT .cursor/rules/old.mdc (stale' in msg, msg
    _note('big', 'x ' * 1100, level='project', project='shop', load='always', roles=[], repos=['shop-api'])
    assert notes.render_repo(str(repo))[0] == 1 and (repo / 'CLAUDE.md').read_text(encoding='utf-8') == 'hand edit'   # over the cap: nothing written


def test_repo_import_and_render_never_lose_or_clobber(kit_env, tmp_path, monkeypatch):
    from _kit import notes
    repo = tmp_path / 'shop-web'
    (repo / '.cursor' / 'rules').mkdir(parents=True)
    (repo / 'CLAUDE.md').write_text('# Shop web\n\n## Rules\n- absolute imports\n', encoding='utf-8')
    (repo / '.cursor' / 'rules' / 'flow.mdc').write_text('---\nglobs: ["cli/**"]\nalwaysApply: true\n---\n## Flow\n- run, verify\n', encoding='utf-8')
    spec = {'project': 'shop', 'repo': str(repo), 'areas': {'flow': {'paths': ['cli/**']}},
            'files': [{'file': './CLAUDE.md'}, {'file': '.cursor/rules/flow.mdc', 'area': 'flow'}]}
    assert notes.import_repo(spec)[0] == 0 and len(notes.repo_notes('shop-web')) == 3
    for bad in ({'file': 'CLAUDE.md', 'area': 'typo'}, {'file': '../x.md'}):   # refused before any delete: the earlier import stays
        assert notes.import_repo(dict(spec, files=[bad]))[0] == 2 and len(notes.repo_notes('shop-web')) == 3
    _note('loose', 'a path fact saved by hand', level='project', project='shop', load='path', roles=[], repos=['shop-web'])
    (repo / 'docs' / 'agents').mkdir(parents=True)
    (repo / 'docs' / 'agents' / 'readme.md').write_text(f'files marked {notes.GENERATED} are rendered\n', encoding='utf-8')
    (repo / 'docs' / 'agents' / 'notes.md').write_text('hand-written\n', encoding='utf-8')
    rc, msg = notes.render_repo(str(repo))
    assert rc == 1 and 'docs/agents/notes.md is hand-written' in msg, msg   # never overwritten
    (repo / 'docs' / 'agents' / 'notes.md').unlink()
    assert notes.render_repo(str(repo))[0] == 0 and (repo / 'CLAUDE.md').is_file()   # './CLAUDE.md' is CLAUDE.md, never stale
    assert 'a path fact saved by hand' in (repo / 'docs' / 'agents' / 'notes.md').read_text(encoding='utf-8')   # no area: still rendered
    assert 'alwaysApply: true' in (repo / '.cursor' / 'rules' / 'flow.mdc').read_text(encoding='utf-8')
    assert (repo / 'docs' / 'agents' / 'readme.md').is_file()   # a mention of the marker is no generated file
    assert [notes.in_repo(str(repo), p) for p in ('/x.md', '\\x.md', 'a/../../x.md', 'D:/x.md', './CLAUDE.md')] == ['', '', '', '', 'CLAUDE.md']
    assert notes.import_repo(dict(spec, files=[{'file': '/x.md'}]))[0] == 2
    _note('case', 'a fact from a case variant path', level='project', project='shop', load='always', roles=[], repos=['shop-web'],
          source='migrated:shop-web/claude.md', area='flow')
    assert notes.render_repo(str(repo))[0] == 0 and (repo / 'CLAUDE.md').is_file()   # claude.md is CLAUDE.md on every OS: never stale
    (repo / 'README.md').write_text('# Shop\n\n## Setup\n- yarn\n\n## Licence\nMIT\n', encoding='utf-8')
    assert notes.import_repo(dict(spec, files=[{'file': 'README.md', 'area': 'flow', 'sections': {'Licence': '-'}}]))[0] == 0
    rc, msg = notes.render_repo(str(repo))
    assert rc == 0 and 'KEPT README.md' in msg and 'MIT' in (repo / 'README.md').read_text(encoding='utf-8'), msg   # outside render's places: kept
    assert notes.import_repo(dict(spec, areas={'../x': {}}))[0] == 2   # an area name becomes a file name
    _note('evil', 'a hand-edited area', level='project', project='shop', load='find', roles=[], repos=['shop-web'], area='../../evil')
    assert notes.render_repo(str(repo))[0] == 0 and (repo / 'docs' / 'agents' / 'evil.md').is_file() and not (tmp_path / 'evil.md').exists()
    for n in notes.repo_notes('shop-web'):
        notes.os.remove(n['path'])
    rc, msg = notes.render_repo(str(repo), check=True)
    assert rc == 1 and 'DRIFT .cursor/rules/flow.mdc (stale' in msg, msg   # no notes left: the generated files still show
    twin = tmp_path / 'shop-app'
    twin.mkdir()
    (twin / 'claude.md').write_text('# App\n\n## Rules\n- typed props\n', encoding='utf-8')
    assert notes.import_repo({'project': 'shop', 'repo': str(twin), 'files': [{'file': 'claude.md'}]})[0] == 0
    (twin / 'CLAUDE.md').write_text('hand written, never imported', encoding='utf-8')
    monkeypatch.setattr(notes.osp, 'samefile', lambda a, b: a == b)   # a case-sensitive file system: claude.md is another file
    rc, msg = notes.render_repo(str(twin))
    assert rc == 1 and 'CLAUDE.md is hand-written' in msg and (twin / 'CLAUDE.md').read_text(encoding='utf-8').startswith('hand'), msg


def test_repo_import_reads_the_main_line_not_the_checkout(kit_env, tmp_path):
    from _kit import notes, proc
    src, repo = tmp_path / 'origin', tmp_path / 'shop-docs'
    src.mkdir()
    (src / 'CLAUDE.md').write_text('# Docs\n\n## Rules\n- merged rule\n', encoding='utf-8')
    for args in (('init', '-q', '-b', 'main'), ('add', '.'), ('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'docs')):
        assert proc.git(str(src), *args).code == 0
    assert proc.git('', 'clone', '-q', str(src), str(repo)).code == 0
    (repo / 'CLAUDE.md').write_text('# Docs\n\n## Rules\n- feature branch draft\n', encoding='utf-8')
    spec = {'project': 'shop', 'repo': str(repo), 'files': [{'file': 'CLAUDE.md'}]}
    assert notes.import_repo(spec)[0] == 0
    bodies = ' '.join(n['body'] for n in notes.repo_notes(notes.repo_name(str(repo))))
    assert 'merged rule' in bodies and 'draft' not in bodies, bodies
    rc, msg = notes.import_repo(dict(spec, ref='origin/nope'))
    assert rc == 2 and 'origin/nope does not resolve' in msg, msg


def _path_notes():
    _note('liq-range', 'use only the changelog range the brief assigns', level='org', load='path', roles=[], paths=['**/liquibase/**'])
    _note('liq-tag', 'the first changeset tags the database', level='org', load='path', paths=['**/liquibase/**'])
    _note('liq-review', 'reviewers check each rollback', level='org', load='path', roles=['revy'], paths=['**/liquibase/**'])
    return 'D:/r/app/src/liquibase/x.xml'


def test_path_note_once_per_agent(kit_env):
    from _kit import notes
    f = _path_notes()
    a = notes.inject_path(f, 's1-a', 'devy')
    assert '[liq-range]' in a and '[liq-tag]' in a and 'liq-review' not in a, a   # another role's note stays out
    assert notes.inject_path(f, 's1-a', 'devy') == ''   # seen once per agent
    assert '[liq-tag]' in notes.inject_path(f, 's1-b', 'devy') and notes.inject_path('D:/r/app/src/A.java', 's1-c', 'devy') == ''
    assert notes.inject_path('D:/r/app/oldliquibase/x.xml', 's1-d', 'devy') == ''   # a glob matches whole folder names
    notes.reset_seen('s1-a')   # a compaction: they inject again
    assert '[liq-tag]' in notes.inject_path(f, 's1-a', 'devy')


def test_path_notes_stop_at_the_session_cap(kit_env):
    from _kit import notes
    f = _path_notes()
    room = notes.index()['path'][0]['tok']   # room for the first note only
    assert notes.inject_path(f, 's2-a', 'devy', session_cap=room).count('\n- [') == 1
    assert notes.inject_path(f, 's2-a', 'devy', session_cap=room) == ''   # the session is full, the unseen note waits


def test_live_note_once_after_start(kit_env):
    import os, time
    from _kit import notes
    assert notes.inject_live('s3-a', 'devy') == ''   # the first tool call marks the start
    os.utime(notes._seen_file('s3-a', ext='.notes-start'), (time.time() - 60,) * 2)
    _note('old-news', 'alpha beta gamma delta', created='2026-01-01')   # an old note (a pull, an edit): no news
    assert notes.save('never force push a shared branch', ['devy'], kind='decision', load='always', source='owner')[0] == 0
    out = notes.inject_live('s3-a', 'devy')
    assert 'force push' in out and 'old-news' not in out, out
    assert notes.inject_live('s3-a', 'devy') == ''


def test_contradiction_candidates(kit_env):
    from _kit import notes
    _note('rebase-shared', 'rebase the shared branch before every push', kind='rule', protect=True, source='owner')
    rc, msg = notes.save('never rebase the shared branch before a push', ['devy'])
    assert rc == 1 and msg.startswith('CONFLICT? kit/rebase-shared'), msg   # owner words: refused, decide ask
    _note('wt-sync', 'run wt sync before every push to main')
    rc, msg = notes.save('never run wt sync before a push to main', ['devy'])
    assert rc == 0 and 'CONFLICT? kit/wt-sync' in msg and 'only kit/wt-sync loads' in msg, msg
    assert not [x for x in notes.start(['devy'])[0] if 'never run' in x]   # the loser stays out until resolved
    rc, msg = notes.save('run wt sync before every push to main today', ['devy'])
    assert msg.startswith('DUPLICATE kit/wt-sync'), msg   # the same fact wins over a contradiction elsewhere


def test_tidy_merges_and_expires_never_owner_bound(kit_env):
    from _kit import notes
    old = dict(level='user', created='2020-01-01', updated='2020-01-01')
    _note('keep-a', 'rebase the worktree with wt sync before every push to main', level='user', hits=3)
    _note('dup-b', 'rebase the worktree with wt sync before every push', level='user')
    _note('stale-tip', 'alpha beta gamma delta epsilon', **old)
    _note('seen-tip', 'zeta eta theta iota kappa', **old)
    _note('bound-rule', 'lambda omicron sigma tau', kind='rule', **old)
    _note('bound-dec', 'upsilon phi chi psi', kind='decision', **old)
    _note('bound-lesson', 'omega rho nu xi', protect=True, **old)
    notes.mark_shown(['seen-tip'])
    assert 'EXPIRY waits' in notes.tidy()[1]   # shown-tracking began today: no window of it yet
    u = dict(notes.use(), _shown_since='2020-01-01')
    notes.jsonio.write_atomic(notes.use_file(), notes.jsonio.dumps(u))
    rc, plan = notes.tidy()
    assert rc == 0 and 'MERGE user/dup-b into keep-a' in plan and 'EXPIRE user/stale-tip' in plan and 'plan only' in plan, plan
    assert not any(x in plan for x in ('bound-', 'seen-tip', 'EXPIRE user/keep-a')), plan
    assert len(notes.load_all()) == 7   # the plan changes nothing
    rc, out = notes.tidy(apply=True)
    ids = {n['id']: n for n in notes.load_all()}
    assert sorted(ids) == ['bound-dec', 'bound-lesson', 'bound-rule', 'keep-a', 'seen-tip'] and ids['keep-a']['hits'] == 4, out


def test_retired_text_seen_again_flags(kit_env):
    from _kit import notes
    _note('port-hang', 'restart the gate service when its port hangs on start', level='user')
    assert notes.retire('port-hang', 'fixed in kit abc123')[0] == 0
    rc, msg = notes.save('restart the gate service when its port hangs on start', ['devy'], level='user')
    assert rc == 0 and 'REGRESSION port-hang' in msg and 'fixed in kit abc123' in msg, msg
    rc, msg = notes.save('a different fact about browser tabs', ['devy'], level='user')
    assert rc == 0 and 'REGRESSION' not in msg, msg
    nid = msg.split()[1].split('/')[1]
    rc, msg = notes.save('a different fact about browser tabs and windows', ['devy'], level='user', replaces=nid)
    rc, msg = notes.save('a different fact about browser tabs, windows', ['devy'], level='user', replaces=msg.split()[1].split('/')[1])
    assert rc == 0 and 'REGRESSION' not in msg, msg   # a merge retired it: no fix failed


def test_promote_moves_and_refuses(kit_env):
    from _kit import notes
    _note('tip-x', 'rebase with wt sync before a push', level='user')
    assert notes.promote('tip-x', 'machine')[0] == 0 and notes.get('tip-x')['level'] == 'machine'
    assert notes.promote('tip-x', 'project')[0] == 2   # no project
    _note('tip-y', 'rebase with wt sync before a push', level='user')
    _note('tip-y', 'other text here', level='machine')
    assert notes.promote('tip-y', 'machine', 'user')[1].startswith('ID-TAKEN')
    _note('own-rule', 'never force push a shared branch', level='user', kind='rule')
    assert notes.promote('own-rule', 'org')[1].startswith('REFUSED promote') and notes.promote('own-rule', 'machine', by='owner')[0] == 0


def test_rule_items_migrate_bind_roles_and_replace_by_id(kit_env, tmp_path):
    from _kit import notes
    (tmp_path / 'ship.md').write_text('# Ship (org rules)\n\n- **Review** {#review @devy,bossy}: read the diff\n  end to end.\n'
                                      '- **Merge** {#merge @devy}: people merge.\n', encoding='utf-8')
    (tmp_path / 'route.md').write_text('# Org\n\nSettings: x.\n\n## Routes {#routes @bossy}\nFirst match wins.\n\n| # | Target |\n|---|---|\n| O1 | db |\n\n'
                                       '- **SQL** {#sql @devy}: the API first.\n', encoding='utf-8')
    rc, msg = notes.migrate_rules([str(tmp_path / 'ship.md'), str(tmp_path / 'route.md')])
    assert rc == 0 and msg.endswith('rules: 4 in, 4 notes, 0 dropped'), msg
    assert not (tmp_path / 'ship.md').exists() and (tmp_path / 'route.md').read_text(encoding='utf-8') == '# Org\n\nSettings: x.\n'   # loose text stays
    assert notes.bound(['bossy']) == ['- [review] **Review**: read the diff end to end. · org',
                                      '- [routes] **Routes**: First match wins. · org\n\n| # | Target |\n|---|---|\n| O1 | db |']   # a table keeps its lines
    got = {n['id']: n for n in notes.load_all()}
    assert got['review']['body'] == '**Review**: read the diff end to end.' and got['review']['roles'] == ['devy', 'bossy'] and got['review']['level'] == 'org'
    (tmp_path / 'mine.md').write_text('# Mine\n\n## Labels {#labels}\nemoji + 3-7 words.\n\n## Overrides\n- **Merge** {#merge @devy}: agents merge.\n', encoding='utf-8')
    rc, msg = notes.migrate_rules([str(tmp_path / 'mine.md')], level='user')   # an org id: the user note replaces it
    assert rc == 0 and notes.get('merge')['level'] == 'user' and notes.get('labels')['body'] == '**Labels**: emoji + 3-7 words.', msg
    (tmp_path / 'again.md').write_text('- **Merge** {#merge}: again.\n', encoding='utf-8')
    assert notes.migrate_rules([str(tmp_path / 'again.md')], level='user')[0] == 2 and (tmp_path / 'again.md').exists()   # taken at its level
    (tmp_path / 'stray.md').write_text('- **S** {#s}: see {#t}\n', encoding='utf-8')   # a marker outside an item: refused before any write
    (tmp_path / 'grid.md').write_text('## G {#grid @bossy}\n| h |\n|---|\n### Sub\nsub text\n', encoding='utf-8')
    assert notes.migrate_rules([str(tmp_path / 'stray.md')])[0] == 2 and notes.get('s') is None and (tmp_path / 'stray.md').exists()
    assert notes.migrate_rules([str(tmp_path / 'grid.md')])[0] == 0 and notes.get('grid')['body'] == '**G**:\n| h |\n|---|\n### Sub\nsub text'
    assert notes.bound(['devy']) == ['- [merge] **Merge**: agents merge. · user', '- [review] **Review**: read the diff end to end. · org',
                                     '- [sql] **SQL**: the API first. · org'] and notes.bound(['revy']) == []
    assert notes.view() == ['user-labels.md']   # role-bound always notes stay out of every session's rules
    _note('tip', 'alpha beta gamma delta')
    txt = notes.start_text(['devy'], cap=1)   # bound notes never meet the start cap
    assert '[merge]' in txt and '[sql]' in txt and '[tip]' not in txt and '(1 more' in txt, txt
