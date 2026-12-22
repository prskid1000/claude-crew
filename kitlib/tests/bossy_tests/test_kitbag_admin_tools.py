"""tools: crew tool allowlists, the kittools git filter, MCP lines, Character blocks (kitbag.py tools), adapter parity, script-fault classes (kitbag.py faults).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-admin-tools. Exit codes: pytest's (0 pass, 1 a test failed).
The parity cases read the adapters' source text (today the old script adapters; area refs re-aims kitbag's adapter_lint to the .py ones)."""
import hashlib, io, json, os, re, subprocess, sys
import os.path as osp
from pathlib import Path

import pytest

from conftest import SRC, clean_agent_text, copy_kit
from helpers import entry, git, kit_import_path


@pytest.fixture(scope='module')
def mods(kitbag):
    """kitbag.py and its admin plugin (the plugin shares kitbag's names)."""
    return kitbag, kitbag.plugin('admin')


class Pipe:
    def __init__(self, b=b''):
        self.buffer = io.BytesIO(b)


@pytest.fixture
def role_kit(tmp_path, mods, monkeypatch):
    kt, pt = mods
    tk = tmp_path / 'tw' / '.claude'
    (tk / 'kitlib' / 'crafty').mkdir(parents=True)
    (tk / 'agents').mkdir()
    (tk / 'kitlib' / 'crafty' / 'kit.example.json').write_text(json.dumps({'_manifest': {'toolSets': {'crew': 'Read, Bash'}, 'agents': {
        'da': {'tools': 'crew, Agent'}, 'rv': {'tools': 'Read, Grep'}}}}), encoding='utf-8')
    grants = {'tools': {'roles': {'da': ['mcp__db', 'Read']}, 'mainOnly': ['quiet']}}
    monkeypatch.setattr(kt, 'local_config', lambda k, f: grants)
    return tk, grants


def test_write_tools_skips_a_locked_file(mods, role_kit, monkeypatch):
    """A file os.replace cannot swap (locked on Windows) leaves no .tmp and the other agents still render."""
    kt, pt = mods
    tk, _ = role_kit
    for n in ('da', 'rv'):
        (tk / 'agents' / f'{n}.md').write_text('---\nname: x\n---\nb\n', encoding='utf-8')
    real = os.replace
    def replace(a, b):
        if str(b).endswith('da.md'):
            raise PermissionError('locked')
        real(a, b)
    monkeypatch.setattr(os, 'replace', replace)
    done = pt.write_tools(str(tk))
    assert [osp.basename(p) for p in done] == ['rv.md'] and not (tk / 'agents' / 'da.md.tmp').exists()


def test_crew_tool_allowlists(tmp_path, mods, role_kit, monkeypatch):
    kt, pt = mods
    tk, grants = role_kit
    src_t = '---\r\nname: da\r\ndescription: "d"\r\ndisallowedTools: Skill, Workflow\r\nmodel: sonnet\r\n---\r\nspawn `vidy` with it\r\n'
    live = kt.set_tools_line(src_t, kt.role_tools('da', str(tk), True))
    assert kt.role_tools('da', str(tk)) == 'Read, Bash, Agent'
    assert live == src_t.replace('disallowedTools: Skill, Workflow', 'tools: Read, Bash, Agent, mcp__db')
    assert kt.role_tools('nope', str(tk)) is None and kt.tools_live(str(tk)) and not kt.tools_live(str(tmp_path / 'tw' / 'x-.claude'))
    (tmp_path / 'slot' / '.claude').mkdir(parents=True)
    (tmp_path / 'slot' / '.claude' / '.git').write_text('gitdir: x', encoding='utf-8')   # a linked worktree named .claude
    assert not kt.tools_live(str(tmp_path / 'slot' / '.claude')) and kt.sec_main_as_is(str(tk)) == set()
    assert kt.set_tools_line('---\nname: rv\n---\nb', 'Read') == '---\nname: rv\ntools: Read\n---\nb'

    def run_filter(mode, text):
        old = (sys.stdin, sys.stdout)
        monkeypatch.chdir(tk)
        sys.stdin, sys.stdout = Pipe(text.encode('utf-8')), Pipe()
        try:
            pt.tools_filter(mode, 'agents/da.md')
            return sys.stdout.buffer.getvalue().decode('utf-8')
        finally:
            sys.stdin, sys.stdout = old
    assert run_filter('clean', live) == src_t.replace('disallowedTools: Skill, Workflow', 'tools: Read, Bash, Agent')
    assert run_filter('smudge', src_t) == live and run_filter('clean', 'no front matter\n') == 'no front matter\n'
    monkeypatch.setattr(pt, 'role_tools', lambda *x: 1 / 0)   # a failing clean still drops the mcp__ grants (fail closed)
    assert run_filter('clean', live) == live.replace(', mcp__db', '') and run_filter('smudge', live) == live
    monkeypatch.undo()
    monkeypatch.setattr(kt, 'local_config', lambda k, f: grants)
    grants['tools']['roles']['da'].append('x\r\ntools: Bash')   # a grant with a line break: dropped
    assert kt.role_tools('da', str(tk), True) == 'Read, Bash, Agent, mcp__db'
    assert kt.tools_named('spawn `vidy` (R19)') == ['Agent'] and kt.tools_named('a vidy that cannot spawn reads') == []
    assert kt.tools_named('WebSearch then the Edit tool, mcp__db__run_sql') == ['Edit', 'WebSearch', 'mcp__db__run_sql']
    assert kt.tools_named('Monitoring the env') == [] and kt.tools_named('tools: WebFetch') == []
    home = tmp_path / 'home'
    (home / '.claude' / 'plugins' / 'cache' / 'p1' / '.claude-plugin').mkdir(parents=True)
    (home / '.claude.json').write_text(json.dumps({'mcpServers': {'db': {}, 'heavy': {}, 'quiet': {}}, 'projects': {str(tk.parent).replace('\\', '/'): {
        'mcpServers': {'local1': {}}, 'disabledMcpServers': ['heavy', 'plugin:off:srv']}}}), encoding='utf-8')
    (home / '.claude' / 'plugins' / 'cache' / 'p1' / '.claude-plugin' / 'plugin.json').write_text(json.dumps({'mcpServers': {'devtools': {}}}), encoding='utf-8')
    (home / 'p2' / '.claude-plugin').mkdir(parents=True)
    (home / 'p2' / '.claude-plugin' / 'plugin.json').write_text(json.dumps({'mcpServers': './.mcp.json'}), encoding='utf-8')
    (home / '.claude' / 'settings.json').write_text(json.dumps({'enabledPlugins': {'browse@m': True, 'off@m': True, 'unused@m': False, 'str@m': True}}), encoding='utf-8')
    (home / '.claude' / 'plugins' / 'installed_plugins.json').write_text(json.dumps({'plugins': {
        'browse@m': [{'installPath': str(home / '.claude' / 'plugins' / 'cache' / 'p1')}], 'off@m': [{'installPath': str(home / 'none')}],
        'str@m': [{'installPath': str(home / 'p2')}]}}), encoding='utf-8')
    (tk.parent / '.mcp.json').write_text(json.dumps({'mcpServers': {'shared': {}}}), encoding='utf-8')
    monkeypatch.setattr(pt, 'KIT_DIR', str(tk))
    monkeypatch.setattr(pt, 'local_config', kt.local_config)
    line = pt.mcp_line(home, tk.parent)
    assert pt.mcp_servers(home, tk.parent) == ['db', 'local1', 'plugin_browse_devtools', 'quiet', 'shared']
    assert all(s in line for s in ('local1', 'plugin_browse_devtools', 'shared')) and 'quiet' not in line and ' db' not in line
    ml = 'Checking MCP server health…\n\nplugin:dev-mcp:devtools: npx dev-mcp@1 - ✗ Failed to connect\ndb: py db.py - ✔ Connected\n'
    fl = pt.mcp_failed(lambda: ml)   # a server that fails to connect is named; connected ones and no CLI output: no line
    assert 'plugin:dev-mcp:devtools failed to connect' in fl and ' db' not in fl
    assert pt.mcp_failed(lambda: 'db: x - ✔ Connected\n') == '' and pt.mcp_failed(lambda: '') == ''
    assert pt.cmd_tools(['--days']) == 2 and pt.cmd_tools(['--days', 'x']) == 2   # in-process callers skip check_args: usage, no IndexError
    dc = kt.plugin('docs')
    assert dc.cmd_doc(['render', 'merge-commit', '--to', 'file']) == 2   # nothing to send without --out: refused, not exit 0
    assert dc._esc('[x](javascript:alert(1))') == 'x)' and 'onmouseover="' not in dc._esc('[x](https://a"onmouseover="alert(1))')
    assert dc._esc('[a](https://x)') == '<a href="https://x">a</a>' and dc._esc('[a](rel/x)') == '<a href="rel/x">a</a>'
    assert not any(dc._safe_url(u) for u in ('java\tscript:x', 'java\nscript:x', '\x01javascript:x', ' JavaScript:x'))   # read as a browser does
    link = lambda u: dc.render_block({'type': 'link', 'url': u, 'label': 'L'}, {}, 100, {}, html=True)
    assert link('java\tscript:alert(1)') == ['<p>L</p>'] and link('https://x/?a=1&b="2"') == ['<p><a href="https://x/?a=1&amp;b=&quot;2&quot;">L</a></p>']
    assert link('https://x/a_b_c**d**') == ['<p><a href="https://x/a_b_c**d**">L</a></p>']   # html.escape: no markdown inside a url
    assert [c['target'] for c in dc.test_plan({'smoke': {'web': 'home'}}, 'smoke')['checks'] if c['type'] == 'smoke'] == ['home']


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
    rb = "Register-KitAdapter 'x' 'y' @{ list = { $a -match '@\\{' }   # it's\n  view = { <# it's { #> \"$(\"a}\" + 'b')\" }; edit = { 1 } }"
    pb = "ADAPTERS['x']['y'] = {'list': lambda a: re.match('\\'{', a),  # don't\n 'view': lambda a: 1}"
    assert sorted(kt._top_keys(kt._braced(rb, 0))) == ['edit', 'list', 'view']
    assert sorted(kt._top_keys(kt._braced(pb, 0, True), True)) == ['list', 'view']


@pytest.mark.real
def test_parity_from_code(mods):
    kt, _ = mods
    kc = kt.load(kt.KIT_DIR)
    man = kt.manifest(kc.dir)
    tl = 'kitlib/_kit/vendors/tracker_local.py'   # an undeclared adapter, a stub verb, a new called verb
    kc.texts[tl] += ("\nadapters.register('tracker', 'fakey', {'view': lambda a, v: 'x', 'url': lambda a, v: sys.exit('UNSUPPORTED tracker/fakey/url')})\n"
                     "def get_frob():\n    t = ADAPTERS['tracker']['local']\n    return t['frobnicate']({}, 'frobnicate')\n")
    pc = _par(kc, man, mods)
    fb2 = json.loads(json.dumps(man))
    fb2['adapters']['report']['fallback'] = {'publish': 'a kept file'}
    pf = _par(kt.load(kt.KIT_DIR), fb2, mods)
    assert any('tracker/fakey: registered in code' in x for x in pc)
    assert any('tracker/fakey/url: a required verb' in x for x in pc)
    assert any('tracker/fakey/status: a required verb' in x for x in pc)
    assert any('tracker: verb frobnicate is called (kitlib/_kit/vendors/tracker_local.py:' in x for x in pc)
    assert sum('/frobnicate: an optional verb' in x for x in pc) >= 8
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


def test_migrate_retires_port_copies(tmp_path, mods):
    kt, _ = mods
    rw = tmp_path / 'rw'
    rk = rw / '.claude'
    (rk / '.state').mkdir(parents=True)
    (rw / '.agents' / 'agents').mkdir(parents=True)
    (rw / 'X.md').write_text('gen', encoding='utf-8')
    (rw / '.agents' / 'agents' / 'a.md').write_text('gen2', encoding='utf-8')
    (rw / 'K.md').write_text('mine', encoding='utf-8')
    sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
    (rk / '.state' / 'ports-deployed.json').write_text(json.dumps({'files': {'X.md': sha('gen'), '.agents/agents/a.md': sha('gen2'), 'K.md': sha('other'), '../out.md': sha('x')}}), encoding='utf-8')
    said = kt.retire_ports(str(rk))
    again = kt.retire_ports(str(rk))
    assert not (rw / 'X.md').exists() and not (rw / '.agents').exists() and (rw / 'K.md').exists() and not (rk / '.state' / 'ports-deployed.json').exists()
    assert any('K.md: kept' in x for x in said) and again == [] and kt.retire_ports(str(tmp_path / 'tw' / 'x-claude')) == []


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
    assert sorted(w for _, w, _ in kt.root_stray_warns(str(tmp_path))) == ['.gitignore', 'LESSONS.md.lock', 'shots/', 'skills/']


def test_state_todo_bare_name_lands_in_the_kitty_work_dir(tmp_path, mods, monkeypatch):
    """state todo: a bare file name goes under <runtime>/work/agents/kitty, never the cwd (a kit root); a path is kept."""
    kt, _ = mods
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(kt, 'runtime_dir', lambda: str(tmp_path / 'rt'))
    assert kt.todo_cmd(['add', 'kit-x.md', 'p1', 'one fix', 'a.py:1']) == 0
    assert (tmp_path / 'rt' / 'work' / 'agents' / 'kitty' / 'kit-x.md').is_file() and not (tmp_path / 'kit-x.md').exists()
    assert kt.todo_cmd(['done', 'kit-x', 'p1', 'sha1']) == 0   # the name without .md finds kit-x.md
    assert kt.todo_cmd(['add', str(tmp_path / 'y.md'), 'p1', 'two', 'b']) == 0 and (tmp_path / 'y.md').is_file()


def test_recover_worktree_push_state_and_slow_status(tmp_path, mods, monkeypatch):
    """audit recover: one ls-remote for all branches, exact names (a wip/ copy is not the branch); a timed-out status skips that worktree only."""
    _, pt = mods
    kit, rows, calls = str(tmp_path / 'kit'), [], []
    wl = '\n'.join(f'worktree {p}\nHEAD 1\nbranch refs/heads/{b}\n' for p, b in ((kit, 'main'), ('X:/a', 'kit/a'), ('X:/b', 'kit/b'), ('X:/c', 'kit/c'))) + '\nworktree X:/d\nHEAD 2\ndetached\n'
    answers = {'worktree': wl, 'ls-remote': '1\trefs/heads/kit/a\n1\trefs/heads/wip/kit/b', 'rev-list': '1', 'rev-parse': 'main', 'status': '## main'}

    def fake_git(where, *a, **kw):
        calls.append(a[0])
        if where == 'X:/c' or (a[0] == 'ls-remote' and answers['ls-remote'] is None):
            return 124, '', 'timed out'
        return 1 if a[0] == 'merge-base' else 0, '' if where != kit else answers.get(a[0], ''), ''
    monkeypatch.setattr(pt, 'git', fake_git)
    monkeypatch.setattr(pt, 'out', lambda *a: rows.append(a))
    monkeypatch.setattr(pt, 'kit_run', lambda *a, **kw: (0, '', ''))
    monkeypatch.setattr(pt, 'tracked', lambda k: [])
    monkeypatch.setattr(pt, 'local_config', lambda k, f: {})
    monkeypatch.setattr(pt, 'kit_path', lambda n, kit=None: str(tmp_path / 'none' / n))
    pt.cmd_recover(kit, False)
    half = {r[2]: r[3] for r in rows if r[1] == 'RECOVER-HALF'}
    assert calls.count('ls-remote') == 1 and ', pushed,' in half['X:/a'] and 'pushed as wip/kit/b only' in half['X:/b']
    assert 'git status timed out' in half['X:/c'] and 'NOT pushed' in half['X:/d'] and '(detached)' in half['X:/d']
    answers['ls-remote'], rows[:] = None, []   # no remote answer: no push state guessed
    pt.cmd_recover(kit, False)
    assert 'push state unknown' in {r[2]: r[3] for r in rows if r[1] == 'RECOVER-HALF'}['X:/a']
    answers['ls-remote'], rows[:] = '1\trefs/heads/kit/a', []   # its work on origin/main under other commits: listed with the drop commands
    monkeypatch.setattr(pt, 'content_landed', lambda k, tip: tip == 'kit/a')
    pt.cmd_recover(kit, False)
    landed = {r[2]: r[4] for r in rows if r[1] == 'RECOVER-LANDED'}
    assert list(landed) == ['X:/a'] and 'wt remove -Dir X:/a' in landed['X:/a'] and 'push origin --delete kit/a' in landed['X:/a']
    from bossy.lib import kit_admin
    monkeypatch.setattr(kit_admin, 'land_busy', lambda: (set(), set()))
    answers['ls-remote'] = '1\trefs/heads/kit/a\n1\trefs/heads/wip/kit/a'
    for wip_landed, want in ((False, 'ACT'), (True, 'FIX')):   # --fix: its rescue copy's own work must be on main too
        monkeypatch.setattr(pt, 'content_landed', lambda k, tip: tip == 'kit/a' or (wip_landed and tip == 'origin/wip/kit/a'))
        rows[:], calls[:] = [], []
        pt.cmd_recover(kit, True)
        assert [r[0] for r in rows if r[1] == 'RECOVER-LANDED'] == [want] and ('push' in calls) == wip_landed
    # --fix: an untracked root file identical to its kitty work-dir copy is removed; a different one stays and is reported
    wd = tmp_path / 'kit' / '.runtime' / 'work' / 'agents' / 'kitty'
    wd.mkdir(parents=True)
    for n, root_txt in (('same.md', 'a'), ('diff.md', 'b')):
        (wd / n).write_text('a')
        (tmp_path / 'kit' / n).write_text(root_txt)
    answers['status'] = '## main\n?? same.md\n?? diff.md'
    for fix in (False, True):
        rows[:] = []
        pt.cmd_recover(kit, fix)
    assert not (tmp_path / 'kit' / 'same.md').exists() and (tmp_path / 'kit' / 'diff.md').exists()
    assert [r[1] for r in rows if r[1] in ('RECOVER-STRAY', 'RECOVER-DIRTY')] == ['RECOVER-STRAY', 'RECOVER-DIRTY'] and '1 uncommitted' in [r for r in rows if r[1] == 'RECOVER-DIRTY'][0][3]
    bd = tmp_path / 'none' / 'board'   # a stale board entry is marked left; its .json.cx context sidecar is no entry: never listed or rewritten
    bd.mkdir(parents=True)
    (bd / 'a.json').write_text('{"agent": "a", "run": "r", "beat": "2000-01-01T00:00:00+00:00"}')
    (bd / 'a.json.cx').write_text('{"cx": {}}')
    rows[:] = []
    pt.cmd_recover(kit, True)
    assert [(r[0], r[2]) for r in rows if r[1] == 'RECOVER-BOARD'] == [('FIX', 'a.json')] and (bd / 'a.json.cx').read_text() == '{"cx": {}}'


def test_config_tracker_type_names_a_vendor(tmp_path, mods, monkeypatch):
    """audit config: tracker.type is valid when tracker.init loads it (an alias or kitlib/_kit/vendors/tracker_<name>.py), else CONFIG-VALUE."""
    _, pt = mods
    rows = []
    monkeypatch.setattr(pt, 'out', lambda *a: rows.append(a))
    monkeypatch.delenv('KIT_TRACKER_TYPE', raising=False)
    bad = {}
    for tt in ('clickup', 'github', 'nosuch'):
        rows[:] = []
        pt.config_rules(pt.KIT_DIR, {'tracker': {'type': tt, 'repo': 'o/n'}, 'gitHostType': 'gitlab', 'orgTerms': ['x']})
        bad[tt] = [r[3] for r in rows if r[2] == 'kit.local.json tracker.type']
    assert not bad['clickup'] and not bad['github'] and 'clickup' in bad['nosuch'][0]
    monkeypatch.delenv('KIT_REPORT_TYPE', raising=False)
    monkeypatch.setattr(pt.shutil, 'which', lambda x, *a: f'/bin/{x}')   # gws on PATH: reports stay markdown, as conf().report_type
    for rep, asks in ((None, False), ('gdocs', True)):
        rows[:] = []
        pt.config_rules(pt.KIT_DIR, {'tracker': {'type': 'clickup'}, 'gitHostType': 'gitlab', 'orgTerms': ['x'], **({'reports': {'type': rep}} if rep else {})})
        assert any(r[2] == 'kit.local.json driveParent' for r in rows) == asks
    assert pt.host_token_envs({'gitHostApi': {'tokenEnv': 'MY_TOK'}}, 'gitea') == ['MY_TOK'] and pt.host_token_envs({}, 'gitea') == ['GITEA_TOKEN']
    assert pt.host_token_envs({'gitHostApi': {'tokenEnv': 'MY_TOK'}}, 'github') == []   # a CLI host: its own auth status


def test_setup_lists_install_gaps_and_hook_faults(tmp_path, mods, monkeypatch):
    """audit setup: no clone; hooksPath, localOnly vs exclude, a tracked file hidden, runtime folders, origin protection -> one
    SETUP-INSTALL (FIX under --fix); a hook script missing or a SessionStart hook failing; tracker env vars unset."""
    _, pt = mods
    rows, kit = [], tmp_path / 'kit'
    monkeypatch.setattr(pt, 'out', lambda *a: rows.append(a))
    pt.cmd_setup(str(kit), False)
    assert [r[1] for r in rows] == ['SETUP-CLONE']
    (kit / '.git').mkdir(parents=True)
    (kit / 'hook.py').write_text('', encoding='utf-8')
    ex, rt = tmp_path / 'exclude', tmp_path / 'rt'
    ex.write_text('# >>> kit localOnly\n/x.json\n# <<< kit localOnly\nhidden.txt\nstray/\n', encoding='utf-8')
    (rt / 'work').mkdir(parents=True)
    (rt / 'kit-protect').write_text('origin/main ok\norigin/dev bad\n', encoding='utf-8')
    hook = lambda cmd, **kw: [{'hooks': [{'command': f'python {cmd}', **kw}]}]
    (kit / 'settings.json').write_text(json.dumps({'hooks': {'PreToolUse': hook('.claude/gone.py'), 'SessionStart': hook('.claude/hook.py')}}), encoding='utf-8')
    answers = {'config': '', 'rev-parse': str(ex), 'ls-files': ''}
    monkeypatch.setattr(pt, 'git', lambda k, *a, **kw: (0, 'hidden.txt' if a[0] == 'ls-files' and a[-1].endswith('hidden.txt') else answers[a[0]], ''))
    monkeypatch.setattr(pt, 'local_config', lambda k, f: {'localOnly': ['x.json', 'y.json'], 'tracker': {'type': 'jira'}})
    monkeypatch.setattr(pt, 'kit_path', lambda name, create=False, kit=None: str(rt / name))
    runs = []
    monkeypatch.setattr(pt, 'kit_run', lambda *a, **kw: runs.append(a) or (1, '', 'boom'))
    for v in ('KIT_TRACKER_TYPE', 'JIRA_BASE_URL', 'JIRA_EMAIL', 'JIRA_API_TOKEN'):
        monkeypatch.delenv(v, raising=False)
    rows[:] = []
    pt.cmd_setup(str(kit), False)
    got = {r[1]: r for r in rows}
    need = got['SETUP-INSTALL'][3]
    for gap in ('core.hooksPath', '1 localOnly path(s)', 'line hidden.txt hides tracked file(s) hidden.txt', 'cache/ missing', 'origin/dev bad'):
        assert gap in need
    assert 'work/' not in need and got['SETUP-EXCLUDE'][3].startswith('line stray/') and got['SETUP-INSTALL'][0] == 'ACT'
    assert got['SETUP-HOOKS'][3] == 'gone.py does not exist' and 'exit 1: boom' in got['SETUP-HOOK-FAIL'][3]
    assert sorted(r[2] for r in rows if r[1] == 'SETUP-AUTH') == ['JIRA_API_TOKEN', 'JIRA_BASE_URL', 'JIRA_EMAIL']
    rows[:] = []
    pt.cmd_setup(str(kit), True)   # --fix runs bossy.py setup once; its failure stays ACT with the reason
    inst = [r for r in rows if r[1] == 'SETUP-INSTALL'][0]
    assert inst[0] == 'ACT' and 'bossy.py setup failed: boom' in inst[3] and runs[-2][1:] == ('setup',)


def test_org_repo_names_are_org_terms(mods):
    """repo_terms: org repo names (not short one-word ones) are org terms; org_term_rx matches them as whole words, also inside a branch name."""
    kt, _ = mods
    from _kit import notes
    terms = notes.repo_terms({'repos': [{'name': 'shop-app'}, {'name': 'api'}, {'name': 'warehouse'}, 'x']})
    assert terms == ['shop-app', 'warehouse']   # a short one-word name is too common a word
    hit = lambda s: any(r.search(s) for r in kt.org_term_rx(terms))
    assert hit('to=falcon-staging-shop-app') and hit('repo shop-app') and hit('warehouse')
    assert not hit('shop-apps') and not hit('myshop-app2') and not hit('warehouses')


def _kitbag(kit, *args):
    return entry(kit, 'bossy', *args, cwd=kit, script='kitbag.py')


@pytest.mark.real
def test_tools_write_idempotent(kit):
    copy_kit(kit, ['agents/'])
    ag = osp.join(kit, 'agents', 'revy.md')
    before = Path(ag).read_bytes().decode('utf-8')
    r = _kitbag(kit, 'tools', '--write')
    assert r.returncode == 0, r.out
    assert Path(ag).read_bytes().decode('utf-8') == before
    Path(ag).write_bytes(re.sub(r'\*\*Character:\*\* traits: [^·]+', '**Character:** traits: drifted ', before).encode('utf-8'))
    _kitbag(kit, 'tools', '--write')
    assert Path(ag).read_bytes().decode('utf-8') == before


@pytest.mark.smoke
@pytest.mark.real
def test_precommit_stages_regenerated_tools(git_kit, fake_exe, monkeypatch):
    """pre-commit in-process on a git kit: `tools --write` and git run real; its whole-kit lint is faked (its call asserted; lint's own
    run: scaffold test_bundle)."""
    import importlib, _kit.paths, _kit.proc
    monkeypatch.setattr(sys, 'path', [p for p in sys.path if osp.basename(p.rstrip('\\/')) != 'bossy'])   # mods put skills/bossy first: bossy.py
    if not hasattr(sys.modules.get('bossy'), '__path__'):   # would shadow the bossy package
        monkeypatch.delitem(sys.modules, 'bossy', raising=False)
    kit_admin = importlib.import_module('bossy.lib.kit_admin')
    kc = git_kit()
    mfx = osp.join(kc, 'kitlib', 'crafty', 'kit.example.json')
    mj = json.loads(Path(mfx).read_text(encoding='utf-8'))
    mj['_manifest']['agents']['devy']['tools'] += ', NotebookEdit'   # a tool devy lacks (WebFetch it had: the check passed unstaged)
    mj['_manifest']['agents']['revy']['tools'] += ', NotebookEdit'
    Path(mfx).write_text(json.dumps(mj, indent=2), encoding='utf-8')
    git(kc, 'add', '--', mfx)
    with open(osp.join(kc, 'agents', 'revy.md'), 'a', encoding='utf-8') as fh:
        fh.write('person edit\n')
    linted = []

    def python(args, stdin):
        if 'lint' not in args:
            return _kit.proc.run_exe.kit_real(sys.executable, args, timeout=300)
        linted.append(args)
        Path(args[args.index('--json') + 1]).write_text(json.dumps(probs), encoding='utf-8')
        return 0, '', ''
    fake_exe(re.sub(r'(?i)\.exe$', '', osp.basename(_kit.proc.python_exe())), python)
    monkeypatch.setattr(_kit.paths, 'KIT_DIR', kc)
    git(kc, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    probs = [{'code': 'BUDGET', 'where': 'agents/revy.md', 'problem': 'over its cap'}]   # over on origin/main, left as is: a warning, never a block
    assert kit_admin.precommit() == 0 and linted and '--no-flow' in linted[0]
    probs.append({'code': 'BUDGET', 'where': 'kitlib/crafty/kit.example.json', 'problem': 'over its cap'})   # this commit's file: blocked
    assert kit_admin.precommit() == 1
    staged = git(kc, 'show', ':agents/devy.md').stdout
    assert any(ln.startswith('tools:') and 'NotebookEdit' in ln for ln in staged.splitlines())
    assert 'agents/revy.md' not in git(kc, 'diff', '--cached', '--name-only').stdout.split()
    assert 'person edit' in Path(kc, 'agents', 'revy.md').read_text(encoding='utf-8')


@pytest.mark.real
def test_kittools_filter_in_a_repo(tmp_path):
    tg = tmp_path / 't g' / 'ws' / '.claude'   # a space: the quoted filter command
    for sub in ('kitlib/bossy', 'kitlib/crafty', 'skills/crafty', 'agents'):
        (tg / sub).mkdir(parents=True)
    import glob, shutil
    for f in glob.glob(osp.join(SRC, 'kitlib', 'bossy', '*.py')) + glob.glob(osp.join(SRC, 'kitlib', 'bossy', '*.json')):
        shutil.copyfile(f, tg / 'kitlib' / 'bossy' / osp.basename(f))
    shutil.copytree(osp.join(SRC, 'kitlib', '_kit'), tg / 'kitlib' / '_kit', ignore=shutil.ignore_patterns('__pycache__'))   # kitbag.py imports _kit
    shutil.copyfile(osp.join(SRC, 'kitlib', 'crafty', 'kit.example.json'), tg / 'kitlib' / 'crafty' / 'kit.example.json')
    with open(osp.join(SRC, 'agents', 'devy.md'), encoding='utf-8', newline='') as fh:   # a live clone's file carries rendered grants: commit it clean
        (tg / 'agents' / 'devy.md').write_bytes(clean_agent_text(fh.read()).encode('utf-8'))
    shutil.copyfile(osp.join(SRC, '.gitattributes'), tg / '.gitattributes')
    (tg / 'AGENTS.md').write_text('x')
    (tg / '.gitignore').write_text('\n'.join(['*.local.*', '.' + 'runtime/', '.state/', '__pycache__/', '']))
    git(tg, 'init', '-q', '-b', 'main')
    git(tg, 'add', '-A')
    git(tg, 'commit', '-qm', 'init')
    (tg / 'skills' / 'crafty' / 'kit.local.json').write_text('{"tools": {"roles": {"devy": ["mcp__db"]}}}')
    _kitbag(str(tg), 'tools', '--deploy')
    line = lambda text: next(ln for ln in text.splitlines() if ln.startswith('tools:'))
    rendered = line((tg / 'agents' / 'devy.md').read_text(encoding='utf-8'))
    status = git(tg, 'status', '--porcelain').stdout.strip()
    committed = line(git(tg, 'show', 'HEAD:agents/devy.md').stdout)
    (tg / 'agents' / 'devy.md').unlink()
    git(tg, 'checkout', '--', 'agents/devy.md')
    out = line((tg / 'agents' / 'devy.md').read_text(encoding='utf-8'))
    status += git(tg, 'status', '--porcelain').stdout.strip()
    cmd = git(tg, 'config', '--local', 'filter.kittools.smudge').stdout
    assert (tg / 'kitlib' / 'bossy').as_posix() in cmd and cmd.startswith('k=kitlib/bossy/kitbag.py;')   # the checkout's own code first
    old = tmp_path / 'old-.claude'   # a linked worktree on a commit without kitlib/: the shared filter must still pass its files through
    git(tg, 'worktree', 'add', '-q', '--orphan', '-b', 'old', str(old))
    (old / 'agents').mkdir()
    (old / 'agents' / 'devy.md').write_text('---\nname: devy\n---\nb\n', encoding='utf-8')
    (old / '.gitattributes').write_text('agents/*.md filter=kittools\n')
    git(old, 'add', '-A')
    assert 'filter' not in git(old, 'status', '--porcelain').stderr.lower() and not git(old, 'commit', '-qm', 'o').returncode
    assert not git(old, 'status', '--porcelain').stdout.strip()
    assert rendered.endswith(', mcp__db') and out == rendered and 'mcp__db' not in committed and not status


def test_copy_source_drops_rendered_grants():
    """conftest.copy_kit applies clean_agent_text: a live clone's rendered grants (kittools smudge) never reach a test copy."""
    src = '---\r\ntools: Read, Bash, mcp__db, mcp__x-y\r\nmodel: opus\r\n---\r\n'
    assert clean_agent_text(src) == '---\r\ntools: Read, Bash\r\nmodel: opus\r\n---\r\n'


@pytest.mark.smoke
@pytest.mark.real   # the git hook entry as git calls it
def test_switch_hooks_and_tools_are_python(kit, tmp_path):
    """The switch: every settings.json hook and .githooks gate runs python; no crew tools line grants the old shell tool. The pre-push run
    gets the test env (an empty org layer: no whole-kit org-term lint) and a kit copy
    (its writes stay in the copy's .runtime)."""
    from conftest import clean_env
    hooks = json.loads(Path(SRC, 'settings.json').read_text(encoding='utf-8'))['hooks']
    cmds = [h for blocks in hooks.values() for blk in blocks for h in blk['hooks']]   # every event
    pyc = ['-X', 'utf8', '-X', 'pycache_prefix=${CLAUDE_PROJECT_DIR}/.claude/.' + 'runtime/cache/pyc']   # one shared bytecode folder (owner dec-turn-one)
    assert cmds and all(h['command'] == 'python' and h['args'][:4] == pyc and h['args'][4].endswith('.py') for h in cmds)
    assert [h.get('onFailure') for h in cmds if h['args'][4].endswith('guard_client.py')] == ['block']   # the guard fails closed when its hook cannot run (owner dec-make-guard)
    assert json.loads(Path(SRC, 'settings.json').read_text(encoding='utf-8'))['env'].get('PYTHONDONTWRITEBYTECODE') == ''   # a re-set machine value is off in sessions
    code = ("import os, sys; sys.path.insert(0, sys.argv[1]); import _kit; "
            "print(sys.pycache_prefix == _kit.PYC == os.environ['PYTHONPYCACHEPREFIX'] == os.path.normpath(sys.argv[1] + '/../.' + 'runtime/cache/pyc'))")
    pe = {k: v for k, v in clean_env(str(tmp_path / 'home')).items() if k != 'PYTHONPYCACHEPREFIX'}   # any kit python: _kit sets the shared folder, children inherit it
    assert subprocess.run([sys.executable, '-c', code, osp.join(kit, 'kitlib')], capture_output=True, text=True, env=pe).stdout.strip() == 'True'
    for g in ('pre-commit', 'pre-push', 'post-merge'):
        t = Path(SRC, '.githooks', g).read_text(encoding='utf-8')
        assert 'bossy.py' in t or 'kitbag.py' in t, g
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(kit, 'kitlib', 'bossy', 'bossy.py'), 'prepush', 'origin', 'https://h/x'], input='',
                       capture_output=True, text=True, encoding='utf-8', cwd=kit, env=clean_env(str(tmp_path / 'home')))
    assert r.returncode == 0 and 'Traceback' not in r.stderr, r.stderr   # the pre-push hook passes git's <remote> <url>
    tools = [ln for f in Path(SRC, 'agents').glob('*.md') for ln in f.read_text(encoding='utf-8').splitlines() if ln.startswith('tools:')]
    assert tools and not [t for t in tools if ' PowerShell' in t]   # ref-ok: the check that the tool is gone


def test_refused_shape_hits(mods):
    """REFUSED-SHAPE: a bare 'REFUSED:' or lower-case 'refused:' message hits; REFUSED <verb>:, a regex and a comment miss."""
    ls = ["print(f'REFUSED: no x')", "print('refused: y')", "print(f'REFUSED user create: z')", "rx = r'refused: \\d+'", "# 'REFUSED: old'",
          "print(f'commit refused: w')", "print('refused: v')   # refused-ok: compare pins it"]
    assert mods[0].refused_shape_hits(ls) == [1, 2]


def test_shape_get_paths(mods, capsys, monkeypatch):
    """shape --get: a key, a list index, key=value picks the first match; a miss names its segment; output past the cap is cut."""
    import _kit.params as kp
    monkeypatch.setattr(kp, 'num', lambda k: 10)   # cap 30 characters
    assert mods[1].shape_get({'a': 'x' * 40, 'b': 1}, 'a,b') == 1
    out = capsys.readouterr().out
    assert '10 more characters cut' in out and '== b: not shown' in out
    d = {'agents': [{'id': 'A', 'f': [1]}, {'id': 'B', 'f': [2, 3]}]}
    jg = mods[1].json_get
    assert jg(d, 'agents.id=B.f.-1') == (3, '') and jg(d, 'agents.0.id') == ('A', '') and jg(d, 'agents.id=C.f') == (None, 'id=C') and jg(d, 'x') == (None, 'x')
    e = {'a.b': 1, 'fs': [{'p': 'x/y.py', 'n': 2}, {'done': True}, {'o': 1}]}   # dotted keys and values; JSON spelling; no key: no match
    assert jg(e, 'a.b') == (1, '') and jg(e, 'fs.p=x/y.py.n') == (2, '') and jg(e, 'fs.done=true') == ({'done': True}, '') and jg(e, 'fs.p=None')[0] is None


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


def test_ui_check_open_before_clicks(mods, monkeypatch, tmp_path):
    """ui-check --open a,b: page_check opens each id after every load, before the clicks; a failed open is a finding (exit 1)."""
    kt, calls = mods[0], []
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
    ctx = type('Ctx', (), {'pages': [Page()], 'add_init_script': lambda self, s: None, 'close': lambda self: None})()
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
    assert calls[:9] == ['goto', 'goto', 'open runs', 'open nosuch'] + ['goto', 'goto', 'open runs', 'open nosuch', 'click #b'] and calls.count('open runs') == 4
    assert 'CLIP #nosuch: open failed: no section sec-nosuch' in out.getvalue() and 'CLIP #runs' not in out.getvalue()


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


def test_fault_classes_name_the_guards(tmp_path, monkeypatch, capsys):
    from helpers import kit_import_path
    kit_import_path('bossy')
    import kitbag
    fc = kitbag.plugin('admin').fault_class
    assert fc('cd x/kitlib && python -X utf8 -c "from bossy.lib import o"', "ModuleNotFoundError: No module named 'bossy.lib'; 'bossy' is not a package")[0] == 'py-import'
    assert fc('python -X utf8 kitlib/crafty/crafty.py check -Repo x', "ModuleNotFoundError: No module named 'jinja2'")[0] != 'py-import'   # not python -c
    assert fc('cd s && python -X utf8 x/rt/work/qa-runs/r/T9/scripts/s1.py 2>&1 | tail', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'
    assert fc('python -X utf8 -c "import bcrypt;print(bcrypt.__version__)"', "ModuleNotFoundError: No module named 'bcrypt'")[0] == 'py-probe'
    assert [fc(c, "ModuleNotFoundError: No module named 'fitz'")[0] for c in ('python -X utf8 -c "import fitz;print(\'fitz\')" 2>&1 | tail -1', 'python -c "import fitz, a as b; from x import y; print(1)"',
                                                                               'python -c "import fitz;fitz.open(1);print(1)"', 'python -X utf8 -c "import fitz" 2>&1 | tail -1', 'cd D:/k/work/x && python -c "import fitz"', 'python -c "import fitz"; python s1.py')] == ['py-probe', 'py-probe', 'py-import', 'py-probe', 'py-import', 'py-import']   # imports + at most one print, no work/ path or script: a probe
    assert fc('python -c "import pokey.lib;print(1)"', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # a kit module: the guard's
    import datetime as dt, json as js
    adm, log = kitbag.plugin('admin'), tmp_path / 'faults.jsonl'   # records scanned before py-probe widened: relabelled on read
    log.write_text(''.join(js.dumps({'at': f'{dt.date.today()}T01:00', 'agent': a, 'cls': 'py-import', 'sig': 'py-import x', 'cmd': c, 'line': f"ModuleNotFoundError: No module named '{m}'"}) + '\n'
                           for a, c, m in (('a1', 'python -c "import fitz;print(1)"', 'fitz'), ('a2', 'python -c "import pokey.lib;print(1)"', 'pokey.lib'))), encoding='utf-8')
    monkeypatch.setattr(adm, 'log_file', lambda s, day=None, create=False: str(log) if day == dt.date.today() else str(tmp_path / 'none.jsonl'))
    assert sorted(g['cls'] for g in adm.fault_items(2)) == ['py-import', 'py-probe']
    row = lambda n, due, rec: {'sig': f'c{n} ' + 'x' * 200, 'cls': 'c', 'hits': 3, 'agents': 2, 'days': 2, 'due': due, 'recurring': rec, 'prevent': 'guard script-faults: x (y)'}
    monkeypatch.setattr(adm, 'fault_scan', lambda days=1: 0)   # default: open + 10 recurring rows, the prevention's kind; --all: every row whole
    monkeypatch.setattr(adm, 'fault_items', lambda days=7: [row(i, i < 2, True) for i in range(14)] + [row(14, False, False)])
    capsys.readouterr()
    adm.cmd_faults([])
    out_l = capsys.readouterr().out.splitlines()
    assert len(out_l) == 13 and 'c14 ' not in '\n'.join(out_l) and all('[guard script-faults]' in x and len(x) < 170 for x in out_l[:-1]) and out_l[-1].endswith('--all)')
    adm.cmd_faults(['--all'])
    assert sum('[guard script-faults: x (y)]' in x for x in capsys.readouterr().out.splitlines()) == 15
    assert fc('cd r/app && ../mcp/.venv/Scripts/python.exe -X utf8 -m pytest t.py; cd D:/k/rt/work/agents/a && ls', "ModuleNotFoundError: No module named 'google.adk'")[0] == 'repo-venv'   # faults 2026-12-09
    assert fc('r/.venv/Scripts/python.exe -X utf8 -c "import pokey.lib"', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # python -c: the guard's
    assert fc('cd r/app && ../mcp/.venv/Scripts/python.exe -X utf8 -c "from services import sd"', "ModuleNotFoundError: No module named 'google.adk'")[0] == 'repo-venv'   # third-party
    assert fc('cd D:/k/rt/work/evidence/t && "C:/u/mdb/.venv/Scripts/python.exe" -X utf8 dump.py', "ModuleNotFoundError: No module named 'openpyxl'")[0] == 'repo-venv'   # a quoted venv python
    assert fc('r/.venv/Scripts/python.exe -c "from lib import guard"', "ModuleNotFoundError: No module named 'lib'")[0] == 'py-import'   # a kit name
    assert kitbag.plugin('admin').fault_known('python s1.py 2>&1 | tail', "Traceback (most recent call last):\n  File \"s1.py\"\nModuleNotFoundError: No module named 'pokey.lib'")
    assert not kitbag.plugin('admin').fault_known('python -c "import bcrypt" 2>&1 || pip install bcrypt', "ModuleNotFoundError: No module named 'bcrypt'")
    assert fc('python -c "import kitbag_admin as a"', "NameError: name 'KIT_DIR' is not defined")[0] == 'kit-plugin'
    assert fc('python -X utf8 own.py', "NameError: name 'tracked' is not defined")[0] == 'py-exception'   # an agent's own bug
    assert fc('python -X utf8 -c "import os"', "NameError: name 'load_json' is not defined")[0] == 'py-name'
    assert fc('python -X utf8 -c "import helpers"', "AttributeError: module 'helpers' has no attribute 'copy_kit'")[0] == 'py-attr'
    assert fc('cd r && git rev-parse --short origin/rm/x', 'fatal: Needed a single revision')[0] == 'ref-missing'
    assert fc('cd r && git cat-file -t 707bfbeeb0', 'fatal: Not a valid object name 707bfbeeb0')[0] == 'sha-missing'
    assert fc('git show --stat ed4006ca1', "fatal: ambiguous argument 'ed4006ca1': unknown revision or path not in the working tree.")[0] == 'sha-missing'
    pend, long_cmd = {}, 'python -c "' + 'x=1;' * 1100 + '"; pokey.py api -Path /a | python -c "import sys,json; json.load(sys.stdin)"'
    list(kitbag.plugin('admin')._fault_calls('claude', {'message': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': long_cmd}}]}}, pend))
    got = list(kitbag.plugin('admin')._fault_calls('claude', {'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'Exit code 1\njson.decoder.JSONDecodeError: Expecting value'}]}}, pend))
    assert fc(got[0][1], 'json.decoder.JSONDecodeError: Expecting value: line 1')[0] == 'json-pokey-pipe'   # the cue past 4000 chars is kept
    assert fc(adm.fault_mask(got[0][1], 200, 300), 'json.decoder.JSONDecodeError: Expecting value')[0] == 'json-pokey-pipe'   # the stored record: relabel reads its tail
    cut = adm.fault_mask('pokey.py api -Body ' + 'y' * 300 + ' ; ' + 'z' * 900 + ' --password hunter2 | python -c x', 200, 300)
    assert fc(cut, 'json.decoder.JSONDecodeError: Expecting value')[0] != 'json-pokey-pipe' and 'hunter2' not in cut   # no match across the cut; masked before it
    assert fc("python -c \"import json;d=json.load(open('a.json'))\"", "TypeError: string indices must be integers, not 'str'")[0] == 'data-shape'
    assert fc('python pokey.py api -Path /x | python -X utf8 -c "import sys,json"', "KeyError: 'items'")[0] == 'data-live'   # no shape before the run
    assert fc('cd scripts; python -X utf8 mk.py probe', "AttributeError: 'int' object has no attribute 'items'")[0] == 'data-live'
    assert fc("S=D:/r/work/qa-runs/t/scripts/setup.py; python -X utf8 $S get 'x'", "AttributeError: 'str' object has no attribute 'get'")[0] == 'data-live'   # its script in a variable
    assert fc('P=D:/k/kitlib/pokey/pokey.py; python -X utf8 $P api -Target x', "KeyError: 'code'")[0] == 'data-shape'   # a kit script in a variable stays open
    assert fc("python -X utf8 pokey.py api -Path /x -Save s -OutDir e >/dev/null; python -X utf8 -c \"import json;json.load(open('e/s.json'))['response']['body'][0]['k']\"", "KeyError: 'k'")[0] == 'data-live'   # its items come from the call's own -Save
    assert fc('python -X utf8 kitlib/pokey/pokey.py api -Target x -Path /x -Save s', "KeyError: 'token'")[0] == 'data-shape'   # a kit crash stays open
    assert fc("python -X utf8 pokey.py api -Path /x -Save s >/dev/null; python -X utf8 -c \"import json;json.load(open('o.json'))['k']\"", "KeyError: 'k'")[0] == 'data-shape'   # another file
    assert fc('cd T8/scripts; python -X utf8 -c " from h import * j=jbody(api(u))"', "AttributeError: 'str' object has no attribute 'get'")[0] == 'data-live'   # its own API helper
    assert [fc(f'python -c "import {i} ;...; {m}.call(1)"', "KeyError: 'c'")[0] for i, m in (('h,json', 'h'), ('json', 'json'), ('json, yaml', 'yaml'))] == ['data-live', 'data-shape', 'data-shape']
    assert fc('python -c "from bossy.lib import decide; decide._list([])"', "KeyError: 'c'")[0] == 'data-shape'   # a kit module: open
    for std in ('json', 'pprint'):
        assert fc(f'python -X utf8 -c "from {std} import *"', "KeyError: 'items'")[0] == 'data-shape'   # a stdlib star import: no live call
    jde = 'json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)'
    assert fc('x --json 2>&1 | python -X utf8 -c "import sys,json"', jde)[0] == 'json-stderr'
    assert fc('curl -o j.json u; python -c "json.load(open(\'j.json\'))"', jde)[0] == 'json-fetch'
    assert fc('x --json > c.json 2>&1; python -X utf8 -c "import json"', jde)[0] == 'json-stderr'   # into the file read next
    assert fc('glab mr view 1 -F json 2>/dev/null | python -X utf8 -c "import sys,json"', jde)[0] == 'data-live'   # an empty live answer
    assert fc('python -X utf8 -c "import urllib.request,json;print(json.load(urllib.request.urlopen(u)))"', jde)[0] == 'data-live'   # its own HTTP read
    assert fc("python -c \"import json;json.load(open('a.json'))\"", jde)[0] == 'data-shape'
    assert fc('python -X utf8 kitlib/crafty/crafty.py check', "KeyError: 'repo'")[0] == 'data-shape'   # a kit script's own crash stays open
    assert [fc('python -X utf8 q.py "SELECT 1"', t)[0] for t in ('"errorClass": "INVALID_INPUT",', '{"errorClass":"INVALID_INPUT"}', '"message": "NRQL Syntax Error: Error at line 1",')] == ['query-refused'] * 3   # the caller's own query
    assert fc('python -X utf8 -c "import re"', "AttributeError: 'NoneType' object has no attribute 'group'")[0] == 'own-value'
    assert [fc(c, 'ValueError: substring not found')[0] for c in ('python -c "1"', 'python w.py')] == ['py-anchor', 'own-anchor']
    assert fc('pwsh -NoProfile -File x/probe.ps1', "The argument 'x/probe.ps1' is not recognized as the name of a script file.")[0] == 'path-missing'   # ref-ok: a past command
    assert fc('cd D:/k/rt/work/qa-runs/t/T2/scripts && python -X utf8 web1.py 2>&1 | tail', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'
    assert fc('cd w; python -X utf8 -c " import sys,types sys.path.insert(0,\'.\')"', "ModuleNotFoundError: No module named 'secrets_manager'")[0] == 'py-foreign'   # stubs a foreign tree; faults 2026-12-14
    assert fc('python -c "import types, gone_mod"', "ModuleNotFoundError: No module named 'gone_mod'")[0] == 'py-probe'   # types alone is no stub: a bare import probe
    assert fc('python -c "import pokey.lib, types"',"ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # a kit module stays the guard's
    assert fc('python -X utf8 crafty.py tracker find "x"', 'usage: crafty.py tracker view|statuses')[0] == 'tracker-verb'
    assert fc('python -X utf8 s.py', 'playwright._impl._errors.TimeoutError: Locator.click: Timeout 20000ms exceeded.')[0] == 'ui-timeout'
    assert fc('cd s; python -X utf8 setup_roles.py','FileNotFoundError: [WinError 206] The filename or extension is too long')[0] == 'cmdline-long'   # faults 2026-12-08
    nf = "FileNotFoundError: [Errno 2] No such file or directory: 'e/T2-x.json'"
    assert fc('cd s; NN0=40 python -X utf8 verify_t2.py c9', nf)[0] == 'own-file'   # a name its own run built
    for lit in ("python -X utf8 -c \"open('e/T2-x.json')\"", "python -X utf8 work/mk.py && python -X utf8 -c \"open('e/T2-x.json')\""):
        assert fc(lit, nf)[0] == 'path-missing', lit   # a literal in python -c: the guard's
    for wait in ("timeout 90 bash -c 'until grep -q EXIT= f; do sleep 2; done'", "cd w; timeout 90 bash -c 'F=f; until [ -s \"$F\" ]; do sleep 2; done'",
                 'PYTHONUNBUFFERED=1 timeout 80 python -X utf8 -c "import time; while 1: time.sleep(2)"'):   # a cd or a variable first, an unbuffered python poll
        assert fc(wait, '(Bash returned no output. A program that `timeout` stops ...')[0] == 'wait-expired', wait
    assert fc('PYTHONUNBUFFERED=1 timeout 100 python -X utf8 a.py', '(Bash returned no output. A program that `timeout` stops ...')[0] == 'timeout-silent'   # no poll: a hang, even unbuffered
    assert fc('timeout 100 python -X utf8 a.py', '(Bash returned no output. A program that `timeout` stops ...')[0] == 'timeout-silent'
    assert fc('timeout 60 node b.js', '(Bash returned no output. A program that `timeout` stops ...')[0] != 'timeout-silent'   # python only
    assert fc('python -c "import importlib.util as u; u.spec_from_file_location(\'dt\', \'devtools.py\')"', "KeyError: 'dt'")[0] == 'spec-load'
