"""lint: kitbag.py lint checks and their hits (adapter parity, section and script maps, size caps, literal sites, root strays, org
terms, refused shapes, clock parsing, hidden windows, layer imports, port, workflow TDZ, ampersand, practice lines, the per-code cap,
poll writes, dangling refs); state lint, prose (every over-long sentence), ui-check --open before clicks, the plugins' re-exports.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-lint. Exit codes: pytest's (0 pass, 1 a test failed).
The parity cases read the adapters' source text."""
import io, json, os, re, subprocess, sys
import os.path as osp
from unittest import mock

import pytest

from conftest import SRC
from helpers import git, kit_import_path, write_tree


@pytest.fixture(scope='module')
def mods(kitbag):
    """kitbag.py and its admin plugin (the plugin shares kitbag's names)."""
    return kitbag, kitbag.plugin('admin')


def _par(kit, man, mods):
    kt, _ = mods
    probs = []
    kt.adapter_lint(kit, man, lambda *x: probs.append(x[2]))
    return probs


@pytest.fixture(scope='module')
def parity(mods):
    kt, _ = mods
    kp = kt.load(kt.KIT_DIR)
    return kp, kt.manifest(kp.dir)


def test_lint_reads_once(kitbag, tmp_path, monkeypatch):
    """In a held() block notes and parsed sources are read once and shared; outside one each call reads again. The flat node list is ast.walk's."""
    import ast
    from _kit import jsonio, notes
    reads = []
    monkeypatch.setattr(notes, '_load_all', lambda kit: reads.append(kit) or [])
    src = 'def f(a, *b, c=1):\n    return [x for x in b if x] or {"k": lambda: a}\n'
    with jsonio.held():
        assert notes.load_all(str(tmp_path)) == notes.load_all(str(tmp_path)) == [] and len(reads) == 1
        assert kitbag.py_tree(src) is kitbag.py_tree(src)
        for _ in 'ab':
            with pytest.raises(SyntaxError):
                kitbag.py_tree('def f(:')
    notes.load_all(str(tmp_path)), notes.load_all(str(tmp_path))
    tree = kitbag.py_tree(src)
    assert len(reads) == 3 and kitbag.py_tree(src) is not tree and kitbag.py_nodes(tree) == list(ast.walk(tree))


def test_a_changed_note_is_linted_again(kitbag, tmp_path):
    """N114: the key of the reused clean lint left out notes/, so a note changed in the 30 minutes after it reached main unchecked."""
    from types import SimpleNamespace
    (tmp_path / 'notes').mkdir()
    k = SimpleNamespace(dir=str(tmp_path), files=[], texts={}, repo_files=['notes/a.md'], local_only=[])
    keys = {(tmp_path / 'notes' / 'a.md').write_text(t, encoding='utf-8') and kitbag.lint_key(k, {}) for t in ('one', 'two', 'one')}
    assert len(keys) == 2


def test_lint_parts_side_by_side(kitbag, monkeypatch, capsys):
    """A child's rows count only when it read the same files; one that failed or saw others is named and its steps run here."""
    limits = []
    kit, calls, reply = kitbag.KIT_DIR, [], {'arch': (0, json.dumps({'key': 'k1', 'rows': {'arch_lint': [['A', 'w', 'm']]}}), 'WARN said'),
                        'settings': (0, json.dumps({'key': 'other', 'rows': {'kitbag_settings': []}}), ''), 'code': (2, '', 'unknown option')}
    monkeypatch.setattr(kitbag, 'run', lambda cmd, timeout: limits.append(timeout) or calls.append(cmd[3:]) or reply[cmd[cmd.index('--part') + 1]])
    monkeypatch.setattr(kitbag, 'root_stray_warns', lambda kit: [('R', kit, '')])
    monkeypatch.setattr(kitbag.os, 'cpu_count', lambda: 16)
    monkeypatch.delenv('KIT_TESTS_SLOTS', raising=False)
    side = kitbag.lint_side(kit, 'k1', [], {'--warn': True})
    assert side['arch_lint']() == [('A', 'w', 'm')] and side['root_stray']() == [('R', kit, '')]
    assert [side[s]() for p in ('settings', 'code') for s in kitbag.LINT_PARTS[p]] == [None] * 5
    err = capsys.readouterr().err
    assert 'WARN said' in err and 'part settings ran in this process: it read other files or plugins' in err and 'part code ran in this process: its own failed (2) unknown option' in err
    assert all(c[1:] and kitbag.check_args(c[1], c[2:]) is None for c in calls) and len(calls) == 3   # the option the children get is a known one
    assert max(limits) <= 150   # a hung child and the rerun of its steps end inside the commit hook's 300 s
    assert kitbag.cmd_lint([kit, '--part', 'nope']) == 2 and 'one of arch, settings, code' in capsys.readouterr().err
    assert kitbag.lint_side(kit, 'k1', [], {'--ratchet': True}) == {} and len(calls) == 3
    monkeypatch.setenv('KIT_TESTS_SLOTS', '1')
    assert kitbag.lint_side(kit, 'k1', [], {}) == {}


def test_lint_hook_completes_earlier_rows(kitbag, tmp_path, monkeypatch, capsys):
    """A plugin's hook works on the problems found so far, not on a list of its own (kitbag_forget.py adds its hint to a BUDGET row)."""
    import types
    def hook(k, rows, flags):
        rows[:] = [(c, w, m + ' + hint') for c, w, m in rows]
    k = types.SimpleNamespace(dir=str(tmp_path), files=[], texts={}, repo_files=[], local_only=[])
    for name, v in {'load': lambda kit: k, 'graph': lambda k: None, 'lint': lambda *a: [('BUDGET', 'f.md', 'too big')], 'lint_side': lambda *a: {}, 'LINT_HOOKS': [hook]}.items():
        monkeypatch.setattr(kitbag, name, v)
    assert kitbag.cmd_lint([str(tmp_path), '--summary', '--json', str(tmp_path / 'p.json')]) == 1
    assert [p['problem'] for p in json.loads((tmp_path / 'p.json').read_text(encoding='utf-8'))] == ['too big + hint']


def test_live_rx_keeps_every_line_match(kitbag):
    """A file is skipped only for a regex that matches none of its lines: anchors hold per line, a lookaround is never judged on the whole text."""
    import re
    lines = ['x = 1', 'gh api', 'y', '  z']
    for p in (r'^gh\b', r'api$', r'(?<!\n)gh', r'gh api(?!\s*y)', r'\Agh', r'api\Z', r'nowhere'):
        rx = re.compile(p)
        assert bool(kitbag.live_rx([rx], '\n'.join(lines))) == any(rx.search(x) for x in lines), p


@pytest.mark.real
def test_parity_kit(mods, parity):
    p0 = _par(*parity, mods)
    assert not p0, p0[:3]


@pytest.mark.real
def test_parity_sibling(mods):
    kt, _ = mods
    kp = kt.load(kt.KIT_DIR)
    man = kt.manifest(kp.dir)
    gh = 'kitlib/_kit/vendors/host_github.py'
    kp.texts[gh] = kp.texts[gh].replace("adapters.register('tracker', 'github', {", "adapters.register('tracker', 'github', {\n    'tag-add': lambda a, v: 'x',", 1)
    p1 = _par(kp, man, mods)
    fam = json.loads(json.dumps(man))
    fam['adapters']['tracker']['caps'] += ' tagAdd'
    p2 = _par(kp, fam, mods)
    fam['adapters']['tracker']['fallback']['tagAdd'] = 'a Tags line'
    p3 = _par(kp, fam, mods)
    assert any('tracker/github: verb tag-add is in no family list' in x for x in p1)
    assert sum('/tagAdd: an optional verb' in x for x in p2) == 8 and not any('tagAdd' in x for x in p3)


@pytest.mark.real
def test_parity_gaps(mods):
    kt, _ = mods
    kp = kt.load(kt.KIT_DIR)
    fam = json.loads(json.dumps(kt.manifest(kp.dir)))
    fam['adapters']['tracker']['caps'] += ' tagAdd'
    fam['adapters']['tracker']['fallback']['tagAdd'] = 'a Tags line'
    fam['adapters']['tracker']['gaps'] = {'clickup/view': 'x', 'nosuch/view': 'y'}
    p3 = _par(kp, fam, mods)
    assert any('clickup/view: declared gap' in x for x in p3) and any('nosuch/view' in x for x in p3)


@pytest.mark.real
def test_parity_nested(mods):
    kt, _ = mods
    kq = kt.load(kt.KIT_DIR)
    ln = 'kitlib/_kit/vendors/tracker_linear.py'   # a verb renamed in the register table while other 'status' keys stay
    kq.texts[ln] = kq.texts[ln].replace("'status': status,", "'status-x': status,", 1)
    assert any('tracker/linear/status: a required verb' in x for x in _par(kq, kt.manifest(kq.dir), mods))


def test_parity_strings(mods):
    kt, _ = mods
    pb = "ADAPTERS['x']['y'] = {'list': lambda a: re.match('\\'{', a),  # don't\n 'view': lambda a: 1}"
    assert sorted(kt._top_keys(kt._braced(pb, 0))) == ['list', 'view']


@pytest.mark.real
def test_parity_from_code(mods):
    kt, _ = mods
    kc = kt.load(kt.KIT_DIR)
    man = kt.manifest(kc.dir)
    tl = 'kitlib/_kit/vendors/tracker_local.py'   # an undeclared adapter, a stub verb, a new called verb
    kc.texts[tl] += ("\nadapters.register('tracker', 'fakey', {'view': lambda a, v: 'x', 'url': lambda a, v: sys.exit('UNSUPPORTED tracker/fakey/url')})\n"
                     "def get_frob():\n    t = ADAPTERS['tracker']['local']\n    return t['frobnicate']({}, 'frobnicate')\n"
                     "def called():\n    tr_a('view', {})\n    host.invoke('ci.frob')\n    khost.invoke('mr.frob')\n    return adapters.invoke('secret-store', store(), 'peek', {})\n")
    pc = _par(kc, man, mods)
    fb2 = json.loads(json.dumps(man))
    fb2['adapters']['report']['fallback'] = {'publish': 'a kept file'}
    pf = _par(kt.load(kt.KIT_DIR), fb2, mods)
    assert any('tracker/fakey: registered in code' in x for x in pc)
    assert any('tracker/fakey/url: a required verb' in x for x in pc)
    assert any('tracker/fakey/status: a required verb' in x for x in pc)
    assert any('tracker: verb frobnicate is called (kitlib/_kit/vendors/tracker_local.py:' in x for x in pc)
    assert sum('/frobnicate: an optional verb' in x for x in pc) >= 8
    assert any('ci: verb frob is called' in x for x in pc) and any('git-host: verb mr.frob is called' in x for x in pc) and any('secret-store: verb peek is called' in x for x in pc)
    assert any('fallback "publish" is used by no adapter' in x for x in pf)


@pytest.mark.real
def test_parity_next(mods):
    kt, _ = mods
    kn = kt.load(kt.KIT_DIR)
    m0 = json.loads(json.dumps(kt.manifest(kn.dir)))
    for a in m0['adapters'].values():   # the registry's own gaps and accepted cells out: every fallback cell open
        if isinstance(a, dict):
            a.pop('accepted', None)
            a['gaps'] = {g: w for g, w in (a.get('gaps') or {}).items() if not g.endswith('/checklist')}
    nx = kt.parity_next(kn, m0, {'tracker': {'type': 'linear'}})
    cells = [(f, n, v) for _, f, n, v, s, _ in nx]
    fn = json.loads(json.dumps(m0))
    fn['adapters']['tracker']['gaps'] = {'jira/checklist': 'n/a: https://example.org/doc no checklist API'}
    fn['adapters']['tracker']['accepted'] = {'youtrack/checklist': 'description markdown is its checklist'}
    nf = [(f, n, v) for _, f, n, v, s, _ in kt.parity_next(kn, fn, {})]
    fn['adapters']['tracker']['gaps'] = {'jira/checklist': 'n/a: no link', 'jira-server/checklist': 'not built yet', 'none/checklist': 'n/a: no tool'}
    fn['adapters']['tracker']['accepted'] = {'clickup/checklist': 'x', 'linear/checklist': ' '}
    p8 = _par(kn, fn, mods)
    n_lin = sum(1 for f, n, v in cells if (f, n) == ('tracker', 'linear'))   # every org cell first (checklist, tagPrune), none later
    assert n_lin > 0 and all(c[:2] == ('tracker', 'linear') for c in cells[:n_lin])
    assert not [c for c in cells if c[1] == 'none'] and all(s in ('fallback', 'gap') for *_, s, _ in nx)
    assert ('tracker', 'jira', 'checklist') in cells and ('tracker', 'jira', 'checklist') not in nf
    assert ('tracker', 'youtrack', 'checklist') in cells and ('tracker', 'youtrack', 'checklist') not in nf and ('tracker', 'linear', 'checklist') in nf
    assert any('gaps "jira/checklist" is n/a without the tool\'s doc link' in x for x in p8) and not any('"none/checklist"' in x for x in p8)
    assert any('gaps "jira-server/checklist" is open' in x for x in p8)   # a gap without n/a counts (owner 2026-12-05)
    assert any('accepted "clickup/checklist": clickup/checklist is native' in x for x in p8) and any('accepted "linear/checklist" has no reason' in x for x in p8)


def test_doc_section_map_written_under_title(mods):
    kt, _ = mods
    pad = '\n'.join(['x'] * kt.SEC_LINES)
    doc = '\r\n'.join(['# Title', 'x', '## Alpha (detail)', '```md', '## fenced', '```', '~~~', '# tilde', '~~~', '## Beta: more', '# Gamma', *['x'] * kt.SEC_LINES, ''])
    probs, fixed = kt.sec_check('skills/s/references/r.md', doc)
    assert [c for c, _, _ in probs] == ['SECTION-MAP'] and fixed.split('\r\n')[1:3] == ['Sections: L5-11 Alpha · L12 Beta · L13-93 Gamma', '']
    assert kt.sec_check('skills/s/references/r.md', fixed) == ([], None) and '\n' not in fixed.replace('\r\n', '')   # CRLF kept, idempotent
    assert kt.sec_files(['skills/s/SKILL.md', 'AGENTS.md', 'skills/s/references/r.md']) == ['skills/s/references/r.md']
    assert kt.sec_check('r.md', '# T\n' + pad + '\n## A\n## B\n') == ([], None)   # under SEC_MD_MIN headings: no map
    assert 'repeats' in kt.sec_check('r.md', '# T\n' + pad + '\n## E: a\n## E: b\n## C\n')[0][0][2]   # the real cause, not "--fix"
    assert kt.sec_check('r.md', '---\nname: x\n---\n' + pad + '\n## A\n## B\n## C\n') == ([], None)   # front matter stays first


def test_sections_show_prints_only_the_named_parts(mods, tmp_path, capsys):
    """A heading, a bold block or item, an item id, a table row; a fenced `# ` line ends no part; a part inside a printed one once; exit 1 / 2."""
    kt, _ = mods
    p = tmp_path / 'r.md'
    p.write_text('# T\nintro\n## Steps (all)\n```\n# note\n## Rules\nrun\n```\n### Sub\ns\n- D1. one\n  more\n- D2. two\n## Rules\n- **Scope:** a\n  b\n- **Tests:** c\n| E5 | row |\n', encoding='utf-8', newline='\r\n')
    def show(*names):
        rc = kt.cmd_sections(['--show', str(p), *names])
        return rc, capsys.readouterr().out.replace('\r', '')
    assert show('Steps', 'D1') == (0, '## Steps (all)\n```\n# note\n## Rules\nrun\n```\n### Sub\ns\n- D1. one\n  more\n- D2. two\n')
    assert show('Scope', 'D1', 'E5') == (0, '- **Scope:** a\n  b\n\n- D1. one\n  more\n\n| E5 | row |\n')
    assert show('top') == (0, '# T\nintro\n')
    rc, out = show('Rules', 'Rule')
    assert rc == 1 and out.startswith('## Rules\n- **Scope') and 'no part Rule; parts: top · Steps ' in out
    assert kt.cmd_sections(['--show', 'no-such-doc.md', 'x']) == 2
    sec = kt.plugin('sections')
    with mock.patch.object(sec, 'counted_files', lambda k: ['skills/a/references/t.md']):   # a wrong folder: the one doc of that name
        assert sec.sec_doc('skills/b/references/t.md') == osp.join(sec.KIT_DIR,'skills/a/references/t.md')
    with mock.patch.object(sec, 'counted_files', lambda k: ['CLAUDE.md', 'skills/a/SKILL.md', 'skills/b/SKILL.md']):   # another repo's doc is not the kit's; two of a name: both listed
        assert sec.sec_doc('somerepo/CLAUDE.md') == [] and len(sec.sec_doc('nope/SKILL.md')) == 2
    with mock.patch.object(sec, 'counted_files', lambda k: ['r.md']), mock.patch.object(sec, 'KIT_DIR', str(tmp_path)):
        assert kt.cmd_sections(['--show', 'skills/b/r.md', 'top']) == 0 and 'skills/b/r.md: no such doc; showing r.md' in capsys.readouterr().err
    ls = ['# Router: all', 'x', '## Router', 'y', '## doc / qa', 'z']
    assert kt.plugin('sections').sec_part(ls, 'Router') == (2, 4) and kt.plugin('sections').sec_part(ls, 'qa') == (4, 6)   # the exact heading before a title that starts with it


def test_skill_blocks_skipped_only_for_a_preloaded_skill(mods):
    import types
    kt, _ = mods
    got = []
    k = types.SimpleNamespace(skills=['p', 'q'], index={}, dir='none', files=[],
                              texts={'agents/a.md': '---\nname: a\nskills: p\n---\n', 'skills/p/SKILL.md': '# p', 'skills/q/SKILL.md': '# q'})
    kt.skills_lint(k, lambda c, w, m: got.append((c, w)))
    assert {w for c, w in got if c == 'SKILL-BLOCK'} == {'skills/q/SKILL.md'}


def test_a_listed_reference_names_its_step(mods):
    import types
    kt, _ = mods
    got = []
    k = types.SimpleNamespace(skills=['p'], index={'p': [('references/a.md', 'facts', [])]}, dir='none', files=[], texts={'skills/p/SKILL.md': '# p\n'})
    kt.skills_lint(k, lambda c, w, m: got.append((c, m.split(':')[0])))
    assert ('FILES-UNBOUND', 'references/a.md') in got, got


@pytest.mark.real
def test_a_rule_the_caller_ignores_does_not_fail_the_check(tmp_path):
    md = tmp_path / 'm.md'
    md.write_text('Update the page\n\n- one change\n', encoding='utf-8')
    kb = osp.join(SRC, 'kitlib', 'bossy', 'kitbag.py')
    run = lambda *x: subprocess.run([sys.executable, '-X', 'utf8', kb, 'prose', '--kind', 'commit', str(md), *x], capture_output=True, text=True, encoding='utf-8')
    plain, dropped = run(), run('--drop', 'missing: conv')
    assert plain.returncode == 1 and 'missing: conv' in plain.stdout and dropped.returncode == 0, dropped.stdout + dropped.stderr


def test_script_map_generated_per_type(mods):
    """py: ast top-level defs (decorators, nested, async, class) into the docstring; js: column-0 functions after the top comments;
    a start-only map stays valid; --fix twice: no change; a type with no generator: no map."""
    kt, _ = mods
    pad = ['# pad'] * kt.SEC_LINES
    py = '\n'.join(['"""m: purpose.', 'Exit codes: 0."""', 'import os', '', '@dec', '@dec2(1)', 'def a():', '    def inner():',
                    '        pass', '    return 1', '', 'async def b():', '    return 2', '', 'class C:', '    def m(self):', '        pass', *pad, ''])
    fixed = kt.sec_check('kitlib/x/m.py', py)[1]
    assert fixed.split('\n')[1:4] == ['Exit codes: 0.', '', 'Sections: L7-12 a · L14-15 b · L17-19 C"""']
    assert kt.sec_check('kitlib/x/m.py', fixed) == ([], None)
    one = kt.sec_check('kitlib/x/m.py', py.replace('"""m: purpose.\nExit codes: 0."""', '"""m: one line."""\n'))[1].split('\n')
    assert one[:4] == ['"""m: one line.', '', 'Sections: L7-12 a · L14-15 b · L17-19 C"""', '']
    js = '\n'.join(['#!/usr/bin/env node', '// j: purpose', 'function f() {', '}', 'const g = async (x) => x', *['//'] * kt.SEC_LINES, ''])
    assert kt.sec_check('kitlib/x/j.js', js)[1].split('\n')[2] == '// Sections: L4-5 f · L6-86 g'
    marked = '\n'.join(['"""m.', 'Sections: L4 one · L6 two"""', '', '# ---- one: a', 'x = 1', '# ---- two: b', *pad, ''])
    assert kt.sec_check('kitlib/x/k.py', marked)[0] == [] and kt.sec_check('kitlib/x/k.py', marked)[1].split('\n')[1] == 'Sections: L4-5 one · L6-86 two"""'
    assert kt.sec_check('kitlib/x/k.py', marked.replace('L6 two', 'L7 two'))[0][0][0] == 'SECTION-MAP'   # a wrong start: drift
    assert kt.sec_check('kitlib/x/d.json', py) == ([], None) and not set(kt.SEC_GEN) & set(kt.SEC_SKIP)
    assert kt.sec_check('kitlib/x/m.py', chr(0xFEFF) + py)[1] == chr(0xFEFF) + fixed   # a BOM stays first
    many = '\n'.join(['"""m."""', *[f'def f{i}():\n    pass' for i in range(kt.SEC_DEFS_MAX + 1)], *pad, ''])
    assert kt.sec_check('kitlib/x/m.py', many)[1] is None and f'(> {kt.SEC_DEFS_MAX})' in kt.sec_check('kitlib/x/m.py', many)[0][0][2]


def test_size_tokens_drops_a_map_of_every_type(tmp_path, mods):
    kt, _ = mods
    q = '"""'
    for name, text in {'r.md': '# T\nSections: L5 A · L6 B ·\n  L7 C\n\n## A\n## B\n## C\n', 's.md': '# T\n## A\n## B\n## C\n',   # the map and its blank line
                       'a.py': q + 'm.\nSections: L4-5 a · L6-9 b' + q + '\nx = 1\n', 'b.py': q + 'm.\n' + q + '\nx = 1\n',
                       'c.js': '// j\n// Sections: L3-4 f\nfunction f() {}\n', 'd.js': '// j\nfunction f() {}\n'}.items():
        (tmp_path / name).write_text(text, encoding='utf-8')
    size = lambda n: kt.size_tokens(str(tmp_path), n)
    assert size('r.md') == size('s.md') and size('a.py') == size('b.py') and size('c.js') == size('d.js')
    (tmp_path / 'e.md').write_text('abcde', encoding='utf-8')
    assert size('e.md') == 2   # fmt.tokens rounds up, as the cost report counts
    d, cap = tmp_path / 'kitlib' / 'bossy' / 'settings.desc.json', kt.BUDGETS['desc']   # WARN from 98% of the cap; over it BUDGET says it
    d.parent.mkdir(parents=True)
    for chars, codes in ((cap * 4 * 0.99, ['SETTINGS-DESC-NEAR']), (cap * 4 * 0.9, []), (cap * 4 + 8, [])):
        d.write_text('x' * int(chars), encoding='utf-8')
        assert [c for c, _, _ in kt.desc_near_warns(str(tmp_path))] == codes


def test_literal_sites_lines_and_param_ok(mods):
    """PARAM-LITERAL: a `param-ok: <why>` line passes; a JS hit keeps its real line past a multi-line template."""
    kt, _ = mods
    texts = {'a.py': 'import time\ntime.sleep(5)\ntime.sleep(5)   # param-ok: settle\nf(timeout=30)\ng(x,\n  timeout=30)   # param-ok: hang bound\n',
             'b.js': 'const s = `x\n${`y\nz`}`\nsetTimeout(ok, 20000)\nsetTimeout(ok, 20000)   // param-ok: back-off\n'}
    k = type('K', (), {'files': sorted(texts), 'texts': texts})()
    assert kt.literal_sites(k) == {'a.py': [2, 4], 'b.js': [4]}


@pytest.mark.real
def test_root_stray_warns_outside_the_layers(tmp_path, mods):
    """levels layout (owner 2026-12-04): generated output never at the kit root; layer files (.runtime, .state, org, *.local.*) pass."""
    kt, _ = mods
    git(tmp_path, 'init', '-q')
    (tmp_path / '.gitignore').write_text('.state/\n*.lock\nsettings.local.json\n', encoding='utf-8')
    for p in ('.state/x.json', 'org/a.md', 'settings.local.json', 'LESSONS.md.lock', 'shots/a.png', 'skills/s/new.md'):
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_text('x', encoding='utf-8')
    from _kit import os_
    (tmp_path / 'nest' / 'in').mkdir(parents=True)   # no file in it: no row
    (tmp_path / 'gone').mkdir()
    os_.dir_link(str(tmp_path / 'dangling'), str(tmp_path / 'gone'))
    (tmp_path / 'gone').rmdir()
    assert sorted(w for _, w, _ in kt.root_stray_warns(str(tmp_path))) == ['.gitignore', 'LESSONS.md.lock', 'dangling', 'shots/', 'skills/']


def test_org_repo_names_are_org_terms(mods):
    """repo_terms: org repo names (not short one-word ones) are org terms; org_term_rx matches them as whole words, also inside a branch name."""
    kt, _ = mods
    from _kit import notes
    terms = notes.repo_terms({'repos': [{'name': 'shop-app'}, {'name': 'api'}, {'name': 'warehouse'}, 'x']})
    assert terms == ['shop-app', 'warehouse']   # a short one-word name is too common a word
    hit = lambda s: any(r.search(s) for r in kt.org_term_rx(terms))
    assert hit('to=falcon-staging-shop-app') and hit('repo shop-app') and hit('warehouse')
    assert not hit('shop-apps') and not hit('myshop-app2') and not hit('warehouses')


def test_lint_org_terms_absent_local_json_uses_the_prepush_list(mods, tmp_path, monkeypatch):
    """org_terms_of: an absent kit.local.json uses KIT_ORG_TERMS; with no list anywhere it exits 2."""
    from _kit import notes
    kt, _ = mods
    absent = str(tmp_path / 'skills' / 'crafty' / 'kit.local.json')
    monkeypatch.setenv('KIT_ORG_TERMS', 'acme,beta')
    assert kt.org_terms_of(absent) == ['acme', 'beta']
    monkeypatch.delenv('KIT_ORG_TERMS')
    monkeypatch.setattr(notes, 'org_terms', lambda: [])
    with pytest.raises(SystemExit) as e:
        kt.org_terms_of(absent)
    assert e.value.code == 2   # no list anywhere: a mistyped path never passes every file


def test_refused_shape_hits(mods):
    """REFUSED-SHAPE: a bare 'REFUSED:' or lower-case 'refused:' message hits; REFUSED <verb>:, a regex and a comment miss."""
    ls = ["print(f'REFUSED: no x')", "print('refused: y')", "print(f'REFUSED user create: z')", "rx = r'refused: \\d+'", "# 'REFUSED: old'",
          "print(f'commit refused: w')", "print('refused: v')   # refused-ok: compare pins it"]
    assert mods[0].refused_shape_hits(ls) == [1, 2]


def test_push_hits(mods):
    """PUSH-GATE: a git push outside stops.push / util.git hits; those two, a push-ok line, a comment and other words miss."""
    ls = ["r = proc.git(d, 'push', 'origin')", "r = run_exe('git', ['-C', d, 'push'])", "r = util.git('push', '-q', cwd=d)", "r = stops.push(d, 'origin')",
          "r = _git_timed('k', ['push'])   # push-ok: inside acting", "# git(d, 'push')", "r = git(d, 'fetch')   # before a 'push'"]
    assert mods[0].push_hits(ls) == [1, 2]


def test_clock_parse_hits(mods):
    """CLOCK-PARSE: fromisoformat / strptime under the scope hit; clock.py, a comment, clock-ok, other areas and non-.py miss."""
    ls = ['t = dt.datetime.fromisoformat(s)', '# fromisoformat(s)', 'd = datetime.strptime(s, f)   # clock-ok: git date', 'x = time.strptime(s)']
    hits = mods[0].clock_parse_hits
    assert hits('kitlib/_kit/log.py', ls) == [1, 4] and hits('kitlib/_kit/clock.py', ls) == [] and hits('kitlib/_kit/x.md', ls) == []
    assert hits('kitlib/bossy/lib/storage.py', ls) == []   # outside the scope until its area moves


def test_hidden_window_hits(mods):
    """HIDDEN-WINDOW: a detached spawn, per-call window flags, os.system, a spawning file without _kit, a node child without
    windowsHide hit; proc.spawn_hidden and a plain subprocess call under _kit miss (owner 2026-12-04/05 popups)."""
    hits = lambda *ls, ext='.py', path='skills/x.py': [n for n, _ in mods[0].hidden_window_hits(ext, [*ls, 'from _kit import proc'], path)]
    assert hits("p = subprocess.Popen(a, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)") == [1, 1]   # hidden-ok
    assert hits("fl = 0x00000008 | 0x00000200   # x") == [1]   # hidden-ok
    assert hits("p = Popen(a, creationflags=DETACHED_PROCESS)", path='kitlib/tests/t.py') == [1]   # hidden-ok
    assert hits("p = subprocess.Popen(a,", "  creationflags=NO_WINDOW)") == [2]   # hidden-ok
    assert hits("p = subprocess.Popen(a, start_new_session=True)") == [1]   # hidden-ok
    assert hits("p = subprocess.Popen(a, creationflags=NO_WINDOW)", path='kitlib/tests/t.py') == []   # hidden-ok
    assert hits("p = subprocess.Popen(a, creationflags=NO_WINDOW)", path='kitlib/_kit/proc.py') == []   # hidden-ok
    assert hits("os.system('dir')") == [1] and hits("os.spawnv(os.P_NOWAIT, exe, [exe])") == [1]   # hidden-ok
    assert hits("kw['creationflags'] = 0x08") == [1, 1] and hits("f = getattr(subprocess, 'DETACHED_PROCESS', 0)") == [1]   # hidden-ok
    assert [n for n, _ in mods[0].hidden_window_hits('.py', ['import subprocess', '# _kit gap', 'subprocess.run(a)'], 'skills/x.py')] == [3]
    assert hits("0x08: ('Param', ['2'])") == [] and hits("r = subprocess.run(['git', 'status'], capture_output=True)") == []
    assert hits("proc.spawn_hidden([proc.python_exe(), 'a.py'], stdout=PIPE)", "# subprocess.DETACHED_PROCESS") == []   # hidden-ok
    assert [n for n, _ in mods[0].hidden_window_hits('.py', ['import subprocess', 'subprocess.run(a)'], 'skills/x.py')] == [2]
    js = lambda *ls: hits("import { spawn } from 'node:child_process'", *ls, ext='.mjs', path='skills/x.mjs')   # ref-ok: node test input
    assert js("spawn('git', ['status'])") == [2] and js("spawn('git', ['status'], {", "  windowsHide: true })") == []
    assert js("const m = /x/.exec(s)") == [] and js("cp.spawn(a, { detached: true, windowsHide: true })") == [2]   # hidden-ok
    from _kit import proc
    fl = proc.hidden_flags(extra=0x40)
    assert fl == (0x08000000 | 0x200 | 0x40 if os.name == 'nt' else 0) and not fl & 0x08   # never DETACHED_PROCESS; hidden-ok


def test_layer_hits_flag_app_imports(mods):
    """ARCH-LAYER: from / import / import_module of an app module hit; _kit, relative, comment and docstring lines miss."""
    kt = mods[0]
    src = ['"""from bossy.lib import x"""', 'from . import paths', 'from _kit.proc import git', '    from bossy.lib.kit_admin import f',
           'import kitbag   # docs plugin', "m = importlib.import_module('crafty.lib.wt_pool')", '# from crafty import y', 'import crafty_x']
    assert kt.layer_hits(kt.arch_lines('kitlib/_kit/a.py', '\n'.join(src)), {'bossy', 'crafty', 'kitbag'}) == [(4, 'bossy'), (5, 'kitbag'), (6, 'crafty')]


def test_port_lint_hit_and_miss(tmp_path, kitbag):
    files = write_tree(tmp_path, {
        'kitlib/zz/zz.py': "VERBS = {'go': 'pending:zz', 'ok': 'zz.lib:ok'}\n",
        'skills/zz/run.js': "spawn('node', ['x.py'])\nspawn('node', ['x.py'])  // ref-ok: a fixture\n",
        'workflows/w.js': "say('$env:X = 1')\nsay('Test-Path a (Bash: [ -f a ])')\n",
        'kitlib/tests/t.js': "spawn('node', ['x.py'])\n"})
    got = sorted((c, w) for c, w, _ in kitbag.plugin('scaffold').port_lint(str(tmp_path), files))
    assert got == [('PORT-NODE-PY', 'skills/zz/run.js:1'), ('VERB-PENDING', 'kitlib/zz/zz.py'), ('WF-SHELL', 'workflows/w.js:1')], got


def test_wf_tdz_hit_and_miss(kitbag):
    """WF-TDZ: a const reached before its line in its own body (file, function, method, block), directly or through a callee;
    locals, keys, strings, wrappers, sibling blocks and later calls miss."""
    src = ("const agent1 = agent\nconst plain = (x) => `${x} LATE`\nfunction use(a) { const LOCAL = 1; return { LATE: 1, v: VERDICT, a, LOCAL } }\n"
           "try { agent = async (p) => WRAP } catch { }\nconst A = plain(1)\nconst r = await use(1)\n"
           "const q = String(r).replace(/[/'\"(]/gi, \"\") /* VERDICT */ // WRAP\nconst VERDICT = { type: 'object' }, WRAP = 1, gi = 2\n"
           "const after = use(2) + agent('y')\nconst d = '4' / 2 + late()\nfunction late() { return LATE }\nconst LATE = 1\n")
    assert kitbag.js_tdz(src) == [(8, 'VERDICT', 6), (12, 'LATE', 10)], kitbag.js_tdz(src)
    # each body is its own: a nested function, a class method and an object method hit; sibling blocks, a template line and later uses miss
    body = ("async function outer(a) {\n  helper()\n  const INNER = 1\n  function helper() { return INNER }\n"
            "  if (a) { log(SAME) } else { const SAME = 2; log(SAME) }\n  const p = () => `\n${LATER}\n`\n  const LATER = 3\n}\n"
            "class K {\n  run() {\n    say(CM)\n    const CM = 1\n  }\n  ok() { const OK = 1; return OK }\n}\n"
            "const o = { m() { use(OM); const OM = 1 }, k: { x: 1 } }\nswitch (o) { case 1: {\n  use(CB)\n  const CB = 1\n} }\n")
    assert kitbag.js_tdz(body) == [(3, 'INNER', 2), (14, 'CM', 13), (18, 'OM', 18), (21, 'CB', 20)], kitbag.js_tdz(body)


def test_amp_lint_hit_and_miss(tmp_path, kitbag):
    files = write_tree(tmp_path, {'kitlib/zz/hints.py': (
        "a = f\"Do: & '{orch}' resume\"\n"
        "b = 'run & x.py now'\n"
        "c = f'cd android && {gw} assembleRelease'\n"
        "d = f'python -X utf8 {orch} resume'\n"
        "e = f'& \"{py}\"'   # ref-ok: a call-operator rewrite\n")})
    got = [w for _, w, _ in kitbag.plugin('scaffold').amp_lint(str(tmp_path), files)]
    assert sorted(got) == ['kitlib/zz/hints.py:1', 'kitlib/zz/hints.py:2'], got


def test_practice_line_hit_and_miss(kitbag):
    """PRACTICE-LINE: AGENTS.md names `-Kind observed` and learn's KINDS holds it; a kit with no AGENTS.md misses."""
    kinds, line = "KINDS = 'friction | win | observed'\n", 'log signals (`bossy.py learn`; a habit only you saw: `-Kind observed`)\n'
    assert kitbag.practice_line_gap(line, kinds) == '' and kitbag.practice_line_gap(None, '') == ''
    assert 'no crew line' in kitbag.practice_line_gap('log signals (`bossy.py learn`)\n', kinds)
    assert 'no -Kind observed' in kitbag.practice_line_gap(line, "KINDS = 'friction | win'\n")
    assert kitbag.practice_line_gap('log signals (a habit only you saw: -Kind\n  observed)\n', '    KINDS = "friction|observed"\n') == ''   # wrapped, other quoting


def test_lint_cap_keeps_eight_per_code(kitbag):
    rows = [('A', f'f:{i}', 'm') for i in range(10)] + [('B', 'g', 'm')]
    got = kitbag.lint_cap(rows)
    assert [r[1] for r in got[:9]] == [f'f:{i}' for i in range(8)] + ['g'] and got[-1][2].startswith('  ... 2 more A')
    assert kitbag.lint_cap(rows, every=True) == rows


def test_lint_poll_write_flags_a_sleep_loop_that_writes_state(kitbag):   # owner 2026-12-09: writes only on a real change
    src = ('while True:\n    write_state(f, x)\n    time.sleep(3)\n'
           'for _ in range(9):   # write-ok: update_state skips unchanged\n    update_state(e, ch)\n    time.sleep(1)\n'
           'while True:\n    time.sleep(1)\n'
           'for x in rows:\n    jsonio.write_atomic(p, x)\n    time.sleep(1)\n')
    assert kitbag.poll_write_hits(src) == [(1, 'write_state')]
    txt = ('Re-arm the Monitor when it times out\npoll land status every minute\n- **Never:** a Monitor as a wait, polling the board\n'
           'start a Monitor to wait for CI\nMonitor a log stream per line until it ends\nNo Monitor needed. Poll land status every minute\n')   # WAIT-WORDS
    assert [n for n, _ in kitbag.wait_words_hits(txt)] == [1, 2, 4, 6]   # a negation counts in its own sentence only


def test_ref_dangling_resolves_kit_paths_and_agents_parts(kitbag):
    """REF-DANGLING in workflows: `${KIT}/x` and consts built on it (an alias, a chain) resolve to kit paths; local files and live paths miss;
    an AGENTS.md "<part>" pointer names a heading (whole or up to ` (`) or bold label there, as whole words."""
    src = ("const K0 = (R.kitDir || '.claude').replace(/x/, '')\nconst KIT = K0     // alias\nconst QA = `${KIT}/skills/pokey`\n"
           "const Q = `${QA}/pokey.py`\nsay(`${PY} ${KIT}/kitlib/pokey/pokey.py run; ${QA}/SKILL.md; ${QA}/targets.local.json; ${X}/gone.py`)\n")
    live = {'kitlib/pokey/pokey.py', 'skills/pokey/SKILL.md'}
    assert kitbag.wf_dead_paths(src, live.__contains__) == [(4, 'skills/pokey/pokey.py')], kitbag.wf_dead_paths(src, live.__contains__)
    agents = '## Agent contract (every agent)\n- **Decision pauses**: ask\n## Multi-agent work, builds\n'
    text = ('AGENTS.md "Agent contract" Learn\n(AGENTS.md \\"Decision pauses\\")\nAGENTS.md "Multi-agent work"\nAGENTS.md "Parity"\nAGENTS.md "<part>"\n'   # ref-ok: fixture
            'AGENTS.md "Agent contract (every agent)"\nAGENTS.md "Agen"\nAGENTS.md "Gone"  # ref-ok: quoted on purpose\n')   # ref-ok: fixture
    assert kitbag.agents_ref_misses(agents, text) == [(4, 'Parity'), (7, 'Agen')]   # whole heading, bold label, escaped quote pass; placeholder, ref-ok skipped


def test_state_lint_names_a_file_with_no_finding(tmp_path, monkeypatch, capsys, kitbag):
    monkeypatch.setenv('CLAUDE_RUNTIME', str(tmp_path))   # its own: the worker's holds what earlier test files left
    assert kitbag.cmd_state(['lint', 'no-such-dir/none.json']) == 0
    assert 'no finding' in capsys.readouterr().err


def test_state_lint_reads_a_runtime_on_another_drive(tmp_path, monkeypatch, capsys, kitbag):
    monkeypatch.setenv('CLAUDE_RUNTIME', str(tmp_path))
    write_tree(tmp_path / 'work' / 'decisions', {'dec-x.json': '{}'})
    docs = kitbag.state_schemas(), kitbag.artefacts()
    monkeypatch.setattr(kitbag, 'state_schemas', lambda: docs[0])
    monkeypatch.setattr(kitbag, 'artefacts', lambda: docs[1])
    monkeypatch.setattr(kitbag, 'KIT_DIR', 'Q:/kit' if os.name == 'nt' else '/kit')
    assert kitbag.cmd_state(['lint', str(tmp_path / 'work' / 'decisions' / 'dec-x.json')]) == 1 and 'dec-x.json: missing id' in capsys.readouterr().out


def test_state_lint_finds_a_retired_notes_file_but_not_in_git_folders(tmp_path, monkeypatch, kitbag):
    monkeypatch.setattr(kitbag, 'runtime_dir', lambda *a: str(tmp_path))
    write_tree(tmp_path / 'work' / 'agents', {'a/deep/er/notes.md': 'x', 'a/copy/.git/notes.md': 'x', 'a/bare/HEAD': 'x', 'a/bare/objects/ab/notes.md': 'x'})
    assert [r[2] for r in kitbag.artefact_files() if 'notes.md is retired' in r[3]] == ['work/agents/a/deep/er/notes.md']


def test_a_generated_handoff_matches_its_shape_under_the_marker(tmp_path, kitbag):
    from crafty.lib.checkpoint import MARK
    f, shape = tmp_path / 'handoff-a.generated.md', next(s for k, _, _, s in kitbag.artefacts() if k == 'handoff')
    for text, ok in ((f'{MARK}\n# Resume brief: a', True), ('# Resume brief: a', True), (f'{MARK}\n# Notes', False), (MARK, False)):
        f.write_text(text, encoding='utf-8')
        assert kitbag.shape_ok(shape, str(f)) is ok, text


# ---- prose: every over-long sentence in one run
@pytest.mark.real
def test_prose_reports_every_over_long_sentence(tmp_path):
    long_ = ' '.join(['word'] * 30)
    md = tmp_path / 'sc-doc.md'
    items = ', '.join(['shot c1 page.png', 'route list in routes.png'] * 6)   # a comma-joined evidence list: items, not one sentence (tidy-27)
    chain = ', '.join(['we opened the page again'] * 7)   # comma-chained prose: one sentence
    names = ' '.join([f'T8-C4_0{i}_menu-no-route-screen.png D:/k/qa/T8/shots/T8-C4_verify_0{i}_routes T8/evidence/get-order-{i}' for i in range(9)])   # paths, file names: no words
    piped = ' | '.join([' '.join(['fact'] * 20)] * 3)   # vJoin parts: one sentence each
    dotted = ' · '.join([' '.join(['note'] * 20)] * 3)   # ' · ' joins rendered fields (verify · note): one sentence each (tidy-29)
    md.write_text(f'setup: none\n\n{long_} one.\n\n{long_} two.\n\nevidence: {items}.\n\n{chain}.\n\nfiles: {names}\n\n{piped}.\n\n{dotted}.\n', encoding='utf-8')
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(SRC, 'kitlib', 'bossy', 'kitbag.py'), 'prose', '--kind', 'testing-ai', str(md)],
                       capture_output=True, text=True, encoding='utf-8')
    assert len(re.findall('a sentence of 31 words', r.stdout + r.stderr)) == 2 and len(re.findall('a sentence of 35 words', r.stdout + r.stderr)) == 1
    assert len(re.findall('a sentence of', r.stdout + r.stderr)) == 3
    kb = osp.join(SRC, 'kitlib', 'bossy', 'kitbag.py')   # usage errors: rc 2 on stderr, each branch names its gap
    bad = subprocess.run([sys.executable, '-X', 'utf8', kb, 'prose', '--kind', 'bogus', str(md)], capture_output=True, text=True, encoding='utf-8')
    nofile = subprocess.run([sys.executable, '-X', 'utf8', kb, 'prose', '--kind', 'mr-body'], capture_output=True, text=True, encoding='utf-8')
    typo = subprocess.run([sys.executable, '-X', 'utf8', kb, 'prose', '--kind', 'mr-bdy', str(md)], capture_output=True, text=True, encoding='utf-8')
    assert bad.returncode == 2 and "--kind 'bogus' unknown" in bad.stderr and 'file missing' in nofile.stderr
    assert typo.returncode == 2 and '(nearest: mr-body)' in typo.stderr and 'nearest' not in bad.stderr
    hlp, verb, key = (subprocess.run([sys.executable, '-X', 'utf8', kb, *x], capture_output=True, text=True, encoding='utf-8') for x in (['prose', '-h'], ['lnt'], ['status']))
    assert hlp.returncode == 0 and hlp.stdout.splitlines()[0].lstrip().startswith('python -X utf8 kitbag.py prose') and 'kitbag.py lint' not in hlp.stdout   # one command's lines
    assert verb.returncode == 2 and "unknown command 'lnt'" in verb.stdout and 'lint' in verb.stdout and len(verb.stdout) < 800   # the command list, not the usage
    assert key.returncode == 2 and key.stdout.replace("'status'", "'lnt'") == verb.stdout   # a typo that is a dict key of some plugin
    bc = subprocess.run([sys.executable, '-X', 'utf8', osp.join(SRC, 'kitlib', 'bossy', 'bossy.py'), 'board', 'check', '-Decision', 'continue', '-Ctx', 'k'], capture_output=True, text=True, encoding='utf-8')
    assert bc.returncode == 2 and '-Reason missing' in bc.stderr and '-Ctx' not in bc.stderr.split(':')[-1]


def test_ui_check_open_before_clicks(mods, monkeypatch, tmp_path):
    """ui-check --open a,b: page_check opens each id after every load, before the clicks; a failed open is a finding (exit 1)."""
    kt, calls, inits = mods[0], [], []
    kit_import_path('pokey')
    from _kit import paths
    from pokey.lib import browser, ui_checks as uc

    class Page:
        set_viewport_size = emulate_media = screenshot = lambda self, *a, **k: None
        goto = lambda self, *a, **k: calls.append('goto')
        click = lambda self, sel, timeout=0: calls.append(f'click {sel}')

        def evaluate(self, js, arg=None):
            if js == uc.OPEN_JS:
                calls.append(f'open {arg}')
                return '' if arg == 'runs' else f'no section sec-{arg}'
            return False if 'settle' in js else 900 if 'scrollHeight' in js else 0 if 'scrollWidth' in js else []
    ctx = type('Ctx', (), {'pages': [Page()], 'add_init_script': lambda self, s: inits.append(s), 'close': lambda self: None})()
    monkeypatch.setattr(uc.ep, 'playwright', lambda: type('P', (), {'chromium': type('C', (), {'launch_persistent_context': lambda self, *a, **k: ctx})()})())
    monkeypatch.setattr(uc.ep, 'quiet_profile', lambda d: d)
    monkeypatch.setattr(browser, 'CHROME', 'chrome')
    monkeypatch.setattr(paths, 'kit_path', lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(kt, 'kit_path', lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(kt, 'run', lambda argv, **k: (0, json.dumps(uc.page_check(**json.loads(k['stdin']))), ''))
    (tmp_path / 'p.html').write_text('<p>x</p>', encoding='utf-8')
    out = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', out)
    assert kt.cmd_ui_check([str(tmp_path / 'p.html'), '--widths', '900', '--open', 'runs,nosuch', '--click', '#b']) == 1
    assert calls[:7] == ['goto', 'open runs', 'open nosuch'] + ['goto', 'open runs', 'open nosuch', 'click #b'] and calls.count('open runs') == 4
    assert 'CLIP #nosuch: open failed: no section sec-nosuch' in out.getvalue() and 'CLIP #runs' not in out.getvalue()
    assert inits and inits[0] == kt.read(kt.PAGE_JS) and 'const openAll' in inits[0]   # the in-page checks: ui-checks.js, read by path


def test_moved_names_reexported(kitbag):
    """kitbag.py and kitbag_settings.py re-export the names moved to their plugins: attribute and from-import reach them; others raise."""
    st = kitbag.plugin('settings')
    assert all(getattr(kitbag, n) is getattr(kitbag.plugin(m), n) for m, ns in kitbag._MOVED.items() for n in ns)
    assert all(getattr(st, n) is getattr(kitbag.plugin(m), n) for m, ns in st._MOVED.items() for n in ns)
    from kitbag import name_shown, prose_check   # devtools, precheck, video_doc
    assert name_shown.__module__ == 'kitbag_naming' and prose_check.__module__ == 'kitbag_prose'
    with pytest.raises(AttributeError):
        kitbag.no_such_name
    with pytest.raises(AttributeError):
        st.no_such_name


def test_agent_spawn_wants_a_short_listing_and_a_router_need(kitbag):
    """AGENT-SPAWN: the description names no spawner or precondition; the agent's ROUTER.md line says what it needs."""
    row = '| R9 | x | `opsy` agent; needs the env |\n| R3 | y | `kitty` agent |\n'
    assert kitbag.agent_spawn_gaps('opsy', 'Deploys. Not for: code (devy).', row) == []
    assert len(kitbag.agent_spawn_gaps('kitty', 'Spawned by the coordinator. Not for: x.', row)) == 2


def test_agent_window_is_100k_or_more(kitbag):
    bad = lambda v: kitbag.schema_errors(kitbag.frontmatter(f'---\nname: da\ndescription: "A. Not for: b."\nautoCompactWindow: {v}\n---\n'), kitbag.SCHEMAS['agent'], 'fm')
    assert bad('100000') == bad('230000') == [] and all(bad(v) for v in ('99999', '230k', '0230000'))
