"""kitbag budget (bossy/kitbag.py budget, start rows, cost): doc errors at start, budget modes, start rows and local rules, skill start parts, a run's cost per step;
lint START-BUDGET names the agent whose skill rule is cut, per mode, and the main session's step 0 at its target.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-budget. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp

from helpers import ROUTER_CRLF, _note


def test_start_doc_errors_flow_blocks_skill_names_and_dup_facts():
    import importlib
    from helpers import kit_import_path
    kit_import_path('bossy')
    real = osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))))
    same = 'Never print or copy a value from a local settings file anywhere.'
    texts = {'AGENTS.md': f'code -> goals doc -> local loop -> review -> merge\nHeartbeat every 120 min (`supervise.heartbeatMinutes`).\n{same}\n'
                          'one area\'s tasks per agent (`buildy.grouping`)\n| E7 | a run ends | the merge -> a test of it -> note it -> cleanup later |\n',
             'ROUTER.md': '<!-- when steps.dev.mr=off -->\ncode -> MR -> review -> merge\n<!-- /when -->\nonly `steps.dev.review` here\n',
             'agents/a.md': f'---\nname: a\n---\n**Kind** x\n**Load first:** y\n## Steps\n**Finish:** z\n{same}\n',
             'agents/b.md': '**Load first:** y\n**Kind** x\n## Rules\n**Finish:** z\n',
             'skills/envy/SKILL.md': '---\nname: local-env\n---\nlearn -Skill local-env\n**Files** read or run each only at its step, never in between.\n',
             'skills/pokey/SKILL.md': '---\nname: pokey\n---\n**Files** read or run each only at its step, never in between.\n',
             'skills/db/SKILL.md': '---\nname: db\n---\n', 'skills/sso/SKILL.md': '---\nname: login\n---\n',   # linked org skills: no manifest row, the name still checked
             'skills/extra/SKILL.md': '---\nname: extra\n---\n', 'skills/twin/SKILL.md': '---\nname: twin\n---\n'}   # kit skills the manifest misses (twin: an org skill has its name)
    k = type('K', (), {'dir': real, 'files': sorted(texts), 'texts': texts, 'repo_files': [], 'org_skills': ['db', 'sso', 'twin'], 'local_only': ['skills/db', 'skills/sso']})()
    probs = []
    mod = importlib.import_module('kitbag').plugin('note')
    mod.lint_hook(k, probs, {})   # errors, not warnings
    assert not [w for w in mod.warn_hook(k) if w[0] in ('FLOW-LITERAL', 'AGENT-BLOCK', 'SKILL-NAME', 'DUP-FACT')]   # reported once
    got = sorted((w[0], w[1]) for w in probs)
    assert got == [('AGENT-BLOCK', 'agents/b.md'), ('DUP-FACT', 'AGENTS.md:3'), ('FLOW-LITERAL', 'AGENTS.md:1'), ('FLOW-LITERAL', 'AGENTS.md:2'),
                   ('SKILL-NAME', 'skills/envy/SKILL.md'), ('SKILL-NAME', 'skills/envy/SKILL.md:4'),
                   ('SKILL-NAME', 'skills/extra/SKILL.md'), ('SKILL-NAME', 'skills/sso/SKILL.md'), ('SKILL-NAME', 'skills/twin/SKILL.md')]   # ROUTER when blocks, the Files block header: exempt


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


def test_start_rows_omit_claude_md_keeps_only_skill_descriptions(monkeypatch, kitbag):
    kb = kitbag
    texts = {'agents/steppy.md': '---\nname: steppy\nomitClaudeMd: true\n---\n', 'agents/devy.md': '---\nname: devy\n---\n',
             'skills/crafty/SKILL.md': '---\nname: crafty\ndescription: ' + 'x' * 40 + '\n---\n'}
    k = type('K', (), {'dir': 'kit', 'files': [], 'texts': texts, 'skills': ['crafty']})()
    monkeypatch.setattr(kb, 'manifest', lambda d: {'agents': {'devy': {}, 'steppy': {}}})
    monkeypatch.setattr(kb, 'read', lambda p: 'y' * 400)   # CLAUDE.md, AGENTS.md: 100 tokens each
    monkeypatch.setattr(kb, 'note_tokens', lambda *a, **kw: 0)
    monkeypatch.setattr(kb, 'start_local', lambda k: (None, 0))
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
    """In a worktree, start_local counts the main clone's local rules and notes."""
    kb = kitbag
    live, wt = tmp_path / 'live', tmp_path / 'wt'
    (live / 'rules' / 'notes').mkdir(parents=True)
    wt.mkdir()
    (live / 'rules' / 'org.local.md').write_text('r' * 400, encoding='utf-8')   # 100 tokens
    (live / 'rules' / 'notes' / 'n.md').write_text('n' * 40, encoding='utf-8')   # 10
    monkeypatch.setattr(kb, 'main_clone', lambda d: str(live))
    k = type('K', (), {'dir': str(wt), 'texts': {}, 'skills': [], 'local_rules': []})()
    assert kb.start_local(k) == (0, 110)
    # an org skill the main clone links: its description counts from the worktree too (worktree cost = live cost), once
    (live / 'skills' / 'db').mkdir(parents=True)
    (live / 'skills' / 'db' / 'SKILL.md').write_text('---\nname: db\ndescription: ' + 'd' * 40 + '\n---\n', encoding='utf-8')
    k.org_skills = ['db', 'unlinked']
    assert kb.start_local(k) == (10, 110) and kb.wt_org_descs(k) == 10
    k.skills = ['db']   # the live clone lists it itself
    assert kb.wt_org_descs(k) == 0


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
    assert kb.skill_start_tokens(k('`kitbag.py sections --show skills/s/SKILL.md E5 "Rule"` x'), 'x', 's') == (len('| E5 | ee |\n**Rule** rr\n\nmore') + 3) // 4   # a printed part: no top


def test_cost_run_sums_each_steps_own_always(monkeypatch, capsys, kitbag):
    import json
    import pathlib, shutil
    ad = kitbag.plugin('cost')
    if shutil.which('node'):   # ref-ok: kitbag_cost.mjs stays JS; the real render: the mock launch CONFIG carries pokey RESULTS, or testy refuses to start (cost --steps had no testy rows)
        kit = str(pathlib.Path(__file__).resolve().parents[3])
        first = ad.workflow_calls(kit)
        assert any(c['wf'] == 'testy' and c['label'].startswith('test:') for c in first)
        assert any(c['wf'] == 'learny' and c['label'] == 'judge' for c in first)   # its launch record is refused: the sample run ends at the start
        sums = []
        for live in ('D:/k', 'D:/' + 'k' * 40):   # a worktree renders with the main clone's path: the prompts carry it, not the worktree's
            monkeypatch.setattr(ad, 'main_clone', lambda d, live=live: live)
            sums.append(sum(c['tokens'] for c in ad.workflow_calls(kit)))
        assert sums[1] > sums[0]
    monkeypatch.setattr(ad, 'start_rows', lambda k: [('devy', 210, 1), ('steppy', 10, 1)])
    monkeypatch.setattr(ad, 'load', lambda kit: None)
    monkeypatch.setattr(ad, 'preload_tokens', lambda k: {'devy': 40})   # devy's `skills: crew` loads whole per step; steppy preloads none
    monkeypatch.setattr(ad, 'workflow_calls', lambda kit: [{'wf': 'buildy', 'agentType': t, 'tokens': 5} for t in ('devy', 'steppy', 'steppy')])
    assert ad.cmd_cost(['--json']) == 0
    assert json.loads(capsys.readouterr().out)[-1] == {'agent': 'run: buildy (3 steps)', 'always': 270, 'files': 15, 'total': 285}
    assert ad.cmd_cost([]) == 0   # the totals in two lines, the table in the file
    out = capsys.readouterr().out.splitlines()
    assert out[0] == 'start tokens (always-loaded 210): devy 211, steppy 11' and out[1] == 'run tokens (start + prompts): buildy 285'
    assert '| run: buildy (3 steps) | 270 | 15 | 285 |' in pathlib.Path(out[2].removeprefix('full: ')).read_text(encoding='utf-8')


def test_budget_prints_only_the_roles_over_a_cap(monkeypatch, capsys, kitbag):
    kb = kitbag
    for name, fake in (('load', lambda kit: None), ('counted_files', lambda d: []), ('instr_cap', lambda *a: 100), ('instr_target', lambda *a: 200), ('phase_rows', lambda k: []),
                       ('start_rows', lambda k: [('devy', 60, 50), ('revy', 60, 20), ('kitty', 10, 5)]), ('read_rows', lambda k, s: [('revy', 201, 0), ('kitty', 9, 0)]),
                       ('start_local', lambda k: (0, 0))):
        monkeypatch.setattr(kb, name, fake)
    assert kb.cmd_budget([]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [x.split()[0] for x in out] == ['devy', 'revy', 'budget:', 'full:'] and out[2].startswith('budget: 2 of 3 role start(s) over 100')
    assert kb.cmd_budget(['--all']) == 0
    out = capsys.readouterr().out
    assert 'kitty    start' in out and 'INFO repo total' in out and 'full: ' not in out


def test_report_prints_what_it_could_not_save(monkeypatch, capsys, kitbag):
    """Report: kept lines go to the named file; a failed write prints them (nothing is lost)."""
    rep = kitbag.Report('x/y z')
    rep.keep('green row')
    rep.say('verdict')
    rep.end()
    out = capsys.readouterr().out.splitlines()
    assert out[0] == 'verdict' and out[1].endswith('-x-y-z.txt') and open(out[1].removeprefix('full: '), encoding='utf-8').read() == 'green row\nverdict\n'
    monkeypatch.setattr(kitbag.os, 'makedirs', lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
    rep.end()
    assert capsys.readouterr().out.splitlines() == ['green row', '(not saved: disk full)']


def test_lint_names_the_agent_whose_skill_rule_is_cut(kit_conf, kitbag):
    kb, found = kitbag, []
    kit = kit_conf({'notes': {'cap': {'start': 12}}})
    k = type('K', (), {'dir': str(kit), 'texts': {}})()   # no agent file text: step 0 roles = agent + skill
    _note('bind-a', 'alpha beta gamma delta', kind='rule', protect=True, roles=['crafty'])   # devy's skill, not the agent id
    _note('bind-b', 'epsilon zeta eta theta', kind='rule', protect=True, roles=['crafty'])
    _note('lone', 'iota kappa lambda mu', kind='rule', protect=True, roles=['nobody'])   # no agent loads it: never a finding
    _note('main-a', 'nu xi omicron pi', kind='rule', protect=True, roles=['bossy'])   # the main session's step 0 counts too
    _note('main-b', 'rho sigma tau upsilon', kind='rule', protect=True, roles=['bossy'])
    kb.protected_start_lint(k, lambda code, where, msg: found.append((code, where, msg)))
    devy = [f for f in found if f[1] == 'agents/devy.md']
    assert devy and all(f[0] == 'START-BUDGET' and 'bind-b' in f[2] for f in devy) and not any('lone' in f[2] for f in found)
    main = [f for f in found if f[1] == 'ROUTER.md']
    assert len(main) == 1 and main[0][2].startswith('main session: 1 protected') and 'main-b' in main[0][2], found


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


def _main_lint(kit_dir, router):
    import importlib
    from helpers import kit_import_path
    kit_import_path('bossy')
    found, k = [], type('K', (), {'dir': str(kit_dir), 'texts': {'ROUTER.md': router}})()
    return importlib.import_module('kitbag').main_start_lint(k, lambda *f: found.append(f)), found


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
    kit = kit_conf({'budget': {'instructions': {'start': 5}}})   # owner notes are never cut: the step-0 total is bounded by the start cap
    _note('own', 'alpha beta gamma delta epsilon', protect=True, source='owner', roles=['bossy'])
    assert [f[2].split(':')[0] for f in _main_lint(kit, ROUTER_CRLF)[1]] == ['main session step 0']
