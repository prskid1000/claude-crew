"""tools: crew tool allowlists, the kittools git filter, MCP lines, Character blocks (kitbag.py tools), migrate, state todo, recover,
setup, config rules, shape, script-fault classes (kitbag.py faults). Lint checks and adapter parity: test_kitbag_lint.py.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-admin-tools. Exit codes: pytest's (0 pass, 1 a test failed)."""
import hashlib, io, json, os, re, subprocess, sys
import os.path as osp
from pathlib import Path

import pytest

from conftest import SRC, clean_agent_text, copy_kit
from helpers import borrow_objects, entry, git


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
    (home / '.claude.json').write_text(json.dumps({'mcpServers': {'db': {}, 'heavy': {}, 'quiet': {'timeout': 120000}}, 'projects': {str(tk.parent).replace('\\', '/'): {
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
    assert pt.mcp_servers(home, tk.parent, untimed=True) == ['db', 'local1', 'plugin_browse_devtools', 'shared']   # N35: a call that hangs there holds its agent 30 min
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


def test_migrate_shelves_resumed_pauses_only(kit_env, kitbag):
    from _kit import paths, stops
    d = Path(paths.kit_path('pauses', create=True))
    d.mkdir(parents=True, exist_ok=True)
    for n, text in (('old', '{"run": "r1", "state": "resumed"}'), ('open', '{"run": "r2", "state": "paused"}'), ('bad', '{broken')):
        (d / f'{n}.json').write_text(text, encoding='utf-8')
    mg = kitbag.plugin('migrate')
    assert mg.shelve_pauses('') == ['pauses: 1 resumed one(s) moved to pauses/resumed'] and mg.shelve_pauses('') == []
    assert sorted(p.name for p in d.glob('*.json')) == ['bad.json', 'open.json'] and (d / 'resumed' / 'old.json').exists()
    assert [p['run'] for p in stops.open_holds()] == ['r2']


def test_state_todo_bare_name_lands_in_the_kitty_work_dir(tmp_path, mods, monkeypatch):
    """state todo: a bare file name goes under <runtime>/work/agents/kitty, never the cwd (a kit root); a path is kept."""
    kt, _ = mods
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(kt, 'runtime_dir', lambda: str(tmp_path / 'rt'))
    assert kt.todo_cmd(['add', 'kit-x.md', 'p1', 'one fix', 'a.py:1']) == 0
    assert (tmp_path / 'rt' / 'work' / 'agents' / 'kitty' / 'kit-x.md').is_file() and not (tmp_path / 'kit-x.md').exists()
    assert kt.todo_cmd(['done', 'kit-x', 'p1', 'sha1']) == 0   # the name without .md finds kit-x.md
    assert kt.todo_cmd(['add', str(tmp_path / 'y.md'), 'p1', 'two', 'b']) == 0 and (tmp_path / 'y.md').is_file()


def test_state_todo_show_list_and_archive(tmp_path, mods, capsys, monkeypatch):
    """state todo: show prints whole rows, list the open ones cut; a list over the size cap moves its done rows to <name>.done.md, still shown,
    never added or lost twice."""
    kt, _ = mods
    f, arc = str(tmp_path / 'big.md'), tmp_path / 'big.done.md'
    for c in ('a', 'b', 'c'):
        assert kt.todo_cmd(['add', f, c, f'{c} ' + 'x' * 1500, 'r:1']) == 0
    assert kt.todo_cmd(['done', f, 'a', 'sha1']) == 0 and not arc.exists()   # a small list stays one file
    assert kt.todo_cmd(['add', f, 'd', 'd ' + 'x' * 3000, 'r:1']) == 0
    assert '[x]' not in (tmp_path / 'big.md').read_text(encoding='utf-8') and arc.read_text(encoding='utf-8').count('- [x] a · ') == 1
    capsys.readouterr()
    assert kt.todo_cmd(['show', f, 'a', 'b']) == 0
    got = capsys.readouterr().out.splitlines()
    assert got[0].startswith('- [x] a · ') and got[0].endswith(' · sha1') and got[1] == '- [ ] b · b ' + 'x' * 1500 + ' · r:1'
    assert kt.todo_cmd(['show', f, 'zz']) == 1 and 'no item zz' in capsys.readouterr().out
    assert kt.todo_cmd(['list', f]) == 0
    got = capsys.readouterr().out.splitlines()
    assert len(got) == 4 and all(len(x) < 100 for x in got[:3]) and got[3].startswith('3 open, 1 done')
    for a in (['add', f, 'a', 'again', 'r:2'], ['done', f, 'a']):   # a done code is taken
        with pytest.raises(SystemExit, match='big.done.md'):
            kt.todo_cmd(a)
    real, before = open, (tmp_path / 'big.md').read_bytes() + arc.read_bytes()
    monkeypatch.setattr('builtins.open', lambda p, *x, **k: (_ for _ in ()).throw(PermissionError(p)) if str(p) == str(arc) else real(p, *x, **k))
    with pytest.raises(PermissionError):   # an unreadable archive is never replaced
        kt.todo_cmd(['done', f, 'b'])
    monkeypatch.undo()
    assert (tmp_path / 'big.md').read_bytes() + arc.read_bytes() == before
    assert kt.todo_cmd(['add', f, 'e', 'no ref']) == 0 and kt.todo_cmd(['lint', f]) == 0   # no ref: today's date, a well-formed row


def test_recover_worktree_push_state_and_slow_status(kit_env, tmp_path, mods, monkeypatch):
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
    from _kit import proc, stops
    monkeypatch.setattr(stops, 'push', lambda d, *a, **kw: calls.append('push') or proc.ExeResult(0, '', ''))   # the one push helper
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
    monkeypatch.setattr(pt, 'content_landed', lambda k, tip: tip in ('kit/a', 'main'))   # main: the sha the fake rev-parse gives
    pt.cmd_recover(kit, False)
    landed = {r[2]: r[4] for r in rows if r[1] == 'RECOVER-LANDED'}
    assert list(landed) == ['X:/a'] and 'wt remove -Dir X:/a && ' in landed['X:/a'] and 'push origin --delete kit/a' in landed['X:/a']
    from bossy.lib import land_train
    monkeypatch.setattr(land_train, 'land_busy', lambda: (set(), set()))
    answers['ls-remote'] = '1\trefs/heads/kit/a\n1\trefs/heads/wip/kit/a'
    from crafty.lib import wt_pool
    monkeypatch.setattr(wt_pool, 'delete_branch', lambda repo, br, tip: calls.append(tip) or '')
    for wip_landed, want in ((False, 'ACT'), (True, 'FIX')):   # --fix: its rescue copy's own work must be on main too
        monkeypatch.setattr(pt, 'content_landed', lambda k, tip: tip in ('kit/a', 'main') or (wip_landed and tip == 'origin/wip/kit/a'))
        rows[:], calls[:] = [], []
        pt.cmd_recover(kit, True)
        assert [r[0] for r in rows if r[1] == 'RECOVER-LANDED'] == [want] and ('push' in calls) == ('main' in calls) == wip_landed
    for landed_tips, refused, want in ((('kit/a', 'main', 'origin/wip/kit/a'), 'not deleted: moved', 'RECOVER-LANDED'), (('kit/a', 'origin/wip/kit/a'), '', 'RECOVER-HALF')):
        monkeypatch.setattr(pt, 'content_landed', lambda k, tip: tip in landed_tips)   # moved before the delete, or before the second look: kept here and on origin
        monkeypatch.setattr(wt_pool, 'delete_branch', lambda repo, br, tip: refused)
        rows[:], calls[:] = [], []
        pt.cmd_recover(kit, True)
        assert [(r[0], 'branch -D' in r[4]) for r in rows if r[1] == want and r[2] == 'X:/a'] == [('ACT' if refused else 'WARN', False)] and 'push' not in calls, rows
    monkeypatch.setattr(pt, 'content_landed', lambda k, tip: True)
    monkeypatch.setattr(pt, 'kit_run', lambda *a, **kw: (1, '', 'claimed by devy-1'))   # a living agent's worktree: no command that deletes its branch
    rows[:], calls[:] = [], []
    pt.cmd_recover(kit, True)
    assert [('claimed by devy-1' in r[3], '-D' in r[4] or '--delete' in r[4]) for r in rows if r[1] == 'RECOVER-LANDED' and r[2] == 'X:/a'] == [(True, False)] and 'push' not in calls, rows
    monkeypatch.setattr(pt, 'kit_run', lambda *a, **kw: (0, '', ''))
    monkeypatch.setattr(pt, 'kit_run', lambda *a, **kw: (0, 'WATCH background cleanup: x', ''))
    # --fix: an untracked root file equal to its work-dir copy is removed; a different one stays, reported
    wd = tmp_path / 'kit' / '.runtime' / 'work' / 'agents' / 'kitty'
    wd.mkdir(parents=True)
    for n, root_txt in (('same.md', 'a'), ('diff.md', 'b')):
        (wd / n).write_text('a')
        (tmp_path / 'kit' / n).write_text(root_txt)
    answers['status'] = '## main\n?? same.md\n?? diff.md'
    for fix in (False, True):
        rows[:] = []
        pt.cmd_recover(kit, fix)
    assert [r[0] for r in rows if r[1] == 'RECOVER-CLEANUP'] == ['WARN']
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
    rows[:] = []   # every deploy row but a phone lane names its health check
    hl = [None, 'https://w.example/', {'url': 'https://a.example/h', 'status': 'UP'}, {'url': 'https://a.example/h'}, 'none: no server', 'none:']
    ds = [{'target': f't{i}', 'branch': 'b', 'job': 'j', 'production': False, 'health': h} for i, h in enumerate(hl)] + [{'target': 'l', 'laneApk': True}]
    pt.config_rules(pt.KIT_DIR, {'gitHostType': 'gitlab', 'orgTerms': ['x'], 'repos': [{'name': 'r', 'deploys': ds}]})
    assert [r[2] for r in rows if r[2].endswith('.health')] == [f'kit.local.json repos[0].deploys[{i}].health' for i in (0, 3, 5)]
    assert pt.host_token_envs({'gitHostApi': {'tokenEnv': 'MY_TOK'}}, 'gitea') == ['MY_TOK'] and pt.host_token_envs({}, 'gitea') == ['GITEA_TOKEN']
    assert pt.host_token_envs({'gitHostApi': {'tokenEnv': 'MY_TOK'}}, 'github') == []   # a CLI host: its own auth status


def test_setup_lists_install_gaps_and_hook_faults(tmp_path, mods, monkeypatch):
    """audit setup: no clone; each install gap in one SETUP-INSTALL (FIX under --fix); bad hooks; tracker env unset."""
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
    from bossy.lib import setup as setup_state   # hooks_on / hides_tracked / protect_bad: the shared setup checks
    monkeypatch.setattr(setup_state.proc, 'git', lambda k, *a, **kw: setup_state.proc.ExeResult(0, 'hidden.txt' if a[0] == 'ls-files' and a[-1].endswith('hidden.txt') else answers[a[0]], ''))
    monkeypatch.setattr(setup_state.paths, 'kit_path', lambda name, create=False, kit=None: str(rt / name))
    runs = []
    monkeypatch.setattr(pt, 'kit_run', lambda *a, **kw: runs.append(a) or (1, 'boom\n', ''))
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
    pt.cmd_setup(str(kit), True)   # a failed --fix stays ACT, reason from stdout
    inst = [r for r in rows if r[1] == 'SETUP-INSTALL'][0]
    assert inst[0] == 'ACT' and 'bossy.py setup failed: boom' in inst[3] and runs[-2][1:] == ('setup',)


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
def test_precommit_stages_regenerated_tools(git_kit, fake_exe, monkeypatch, capsys):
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
    probs = [{'code': 'BUDGET', 'where': 'agents/revy.md', 'problem': 'over its cap'}, {'code': 'SET-X', 'where': 'user layer a'}]   # warned
    assert kit_admin.precommit() == 0 and linted and '--no-flow' in linted[0]
    probs.append({'code': 'BUDGET', 'where': 'kitlib/crafty/kit.example.json', 'problem': 'over its cap'})   # this commit's file: blocked
    assert kit_admin.precommit() == 1
    staged = git(kc, 'show', ':agents/devy.md').stdout
    assert any(ln.startswith('tools:') and 'NotebookEdit' in ln for ln in staged.splitlines())
    assert 'agents/revy.md' not in git(kc, 'diff', '--cached', '--name-only').stdout.split()
    assert 'person edit' in Path(kc, 'agents', 'revy.md').read_text(encoding='utf-8')
    git(kc, 'commit', '-q', '--no-verify', '-m', 'x')
    devy, probs[:] = Path(kc, 'agents', 'devy.md'), []
    now = devy.read_text(encoding='utf-8')
    devy.write_text(re.sub(r'(?m)^tools:.*$', 'tools: Read', now), encoding='utf-8')   # as a rebase over a manifest change leaves it
    Path(kc, 'SETUP.md').write_text('# x\n', encoding='utf-8')
    git(kc, 'add', '--', 'SETUP.md')   # neither an agent nor the manifest
    kit_admin.precommit()
    assert devy.read_text(encoding='utf-8') == now
    mj['_manifest']['agents']['devy']['tools'] += ', LSP'
    Path(mfx).write_text(json.dumps(mj, indent=2), encoding='utf-8')   # not staged: its lines are not this commit's
    kit_admin.precommit()
    assert git(kc, 'diff', '--cached', '--name-only').stdout.split() == ['SETUP.md']
    assert kit_admin.new_undefined('import os\nos.sep\nglob.glob\nown\n', 'own\n') == ['glob']   # own: undefined on main already
    Path(kc, 'kitbag_x.py').write_text('print(KIT_DIR)\n', encoding='utf-8')   # a part: its host defines the names
    git(kc, 'add', '--', 'kitbag_x.py')
    capsys.readouterr()
    assert kit_admin.precommit() == 0 and 'warning: undefined name in kitbag_x.py' in capsys.readouterr().out
    Path(kc, 'x.py').write_text('print(nope)\n', encoding='utf-8')
    git(kc, 'add', '--', 'x.py')
    assert kit_admin.precommit() == 1 and 'undefined name in x.py: nope' in capsys.readouterr().out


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
    borrow_objects(tg, git(SRC, 'rev-parse', '--path-format=absolute', '--git-path', 'objects').stdout.strip())   # add writes only blobs the source lacks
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
    wrapped = [h for h in cmds if h['args'][4:6] == ['-P', '-c']]   # PreCompact: python's own exit 2 on a missing script would block the compaction
    assert [h['args'][7:] for h in wrapped] == [['${CLAUDE_PROJECT_DIR}/.claude/kitlib/bossy/lib/compact.py', 'before']]
    assert cmds and all(h['command'] == 'python' and h['args'][:4] == pyc and (h in wrapped or h['args'][4].endswith('.py')) for h in cmds)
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


def test_a_prevented_fault_class_reopens_on_the_hits_after_it(tmp_path, monkeypatch, capsys):
    """Hits before a prevention's since never reopen it: minHits from minAgents (or 2+ days) after it do, or one kit crash; held shut: its late hits show."""
    import datetime as dt, json as js
    from helpers import kit_import_path
    kit_import_path('bossy')
    import kitbag
    adm = kitbag.plugin('faults')
    day = [str(dt.date.today() - dt.timedelta(days=i)) for i in range(3)]
    log = tmp_path / 'faults.jsonl'
    monkeypatch.setattr(adm, 'log_file', lambda s, d=None, create=False: str(log) if d == dt.date.today() else str(tmp_path / 'none.jsonl'))
    monkeypatch.setattr(adm, 'kit_param', {'scriptFaults.minHits': 3, 'scriptFaults.minAgents': 2}.get)
    monkeypatch.setattr(adm, 'fault_scan', lambda days=1: 0)
    monkeypatch.setattr(adm, 'FAULT_CLASSES', [('first', '(?!)', None, '', ''), ('leaky', '^Boom', None, 'guard (x): y', f'{day[1]}T12:00'), ('leaky', '^Bang', None, 'guard (x): y', '2000'), ('fine', '^Meh', None, 'accepted: z', day[1]), ('bare', '^Raw', None, '', '')])

    def item(*hits, line='Boom', cls='exit'):
        log.write_text(''.join(js.dumps({'at': at, 'agent': a, 'cls': cls, 'sig': 'x', 'cmd': 'c' if any(h[2] for h in hits) else f'c{i}', 'line': line, 'kit': kit, 'harness': 'claude'}) + '\n' for i, (at, a, kit) in enumerate(hits)), encoding='utf-8')
        g, = adm.fault_items(3)
        return g['due'], g.get('held', False), g.get('late', 0)
    old = [(f'{day[2]}T0{i}:00', f'o{i}', False) for i in range(4)]
    late = lambda *agents, kit=False: [(f'{day[0]}T0{i}:00', a, kit) for i, a in enumerate(agents)]
    assert item(*old) == (False, False, 0)
    assert item(*old, *late('a', 'b')) == (False, True, 2)
    assert item(*old, *late('a', 'a', 'a')) == (False, True, 3)   # one agent on one day
    assert item(*old, *late('a', 'a'), (f'{day[1]}T13:00', 'a', False)) == (True, False, 3)   # on 2 days
    assert item(*old, *late('a', 'a', 'b')) == (True, False, 3)
    assert item(*late('a', kit=True)) == (True, False, 1)   # a kit crash: the first hit
    assert item((f'{day[2]}T01:00', 'a', True), *late('a')) == (False, True, 1)   # a kit crash before the prevention
    assert item((f'{day[2]}T01:00', 'a', True), *late('a', 'a', kit=True)) == (True, False, 1)   # the same call and crash again after it: one new hit
    assert item((f'{day[0]}T00:00', 'a', False), *late('a', kit=True)) == (True, False, 2)   # a kit crash after the same call failed outside the kit
    assert item(*late('a', 'b')) == (False, True, 2)   # the hits before it left the window: a slow leak still shows
    assert item(*old, *late('a', 'b', 'c'), line='Meh') == (False, False, 0)   # accepted
    assert item(*old, line='Bang') == (True, False, 4) and item(*old, line='x', cls='leaky') == (False, False, 0)   # each row by its own since; a line no row matches by the class's newest
    assert item(*old, line='Raw') == (True, False, 0)   # no prevention: every hit counts
    assert item(*late('a', kit=True), (f'{day[0]}T09:00', 'b', False)) == (True, False, 2)
    assert adm.fault_items(3)[0]['examples'][0].startswith(f'kit crash {day[0]}T00:00 a ')   # the crash that opened it, not the newest hit
    item(*old, *late('a'))
    capsys.readouterr()
    adm.cmd_faults(['next'])
    nxt = capsys.readouterr().out.splitlines()
    adm.cmd_faults([])
    assert nxt == ['held: leaky Boom · 1 hit(s) since the prevention', 'faults next: 0 open script-fault(s) (0 new failed call(s) captured)']
    row = capsys.readouterr().out.splitlines()[0]
    assert row.startswith('held ') and row.endswith(' · 1 hit(s) since the prevention')
    rows = [('Raw', a) for a in 'abc'] + [(f'Boom {w}', 'a') for w in ('red', 'blue', 'green', 'pink', 'gray', 'teal', 'lime')] + [('Boom lime', 'b')]   # an open row first (supervise reads line 1), 5 held ones, the count of the rest
    log.write_text(''.join(js.dumps({'at': f'{day[0]}T01:00', 'agent': a, 'cls': 'exit', 'sig': 'x', 'cmd': 'c', 'line': ln, 'kit': False, 'harness': 'claude'}) + '\n' for ln, a in rows), encoding='utf-8')
    adm.cmd_faults(['next', '--n', '1'])
    o = capsys.readouterr().out.splitlines()
    assert o[0].startswith('x · 3 hit(s)') and sum(x.startswith('held: leaky Boom') for x in o) == 5 and o[-2].startswith('held: 2 more') and o[-1].startswith('faults next: 1 open')
    assert o[2] == 'held: leaky Boom lime · 2 hit(s) since the prevention'   # most late hits first
    adm.cmd_faults([])
    o = capsys.readouterr().out.splitlines()
    assert [x[:4] for x in o[:7]] == ['OPEN'] + ['held'] * 6 and 'Boom lime' in o[1] and o[6].startswith('held: 2 more')
    word = [chr(97 + i // 26) + chr(97 + i % 26) for i in range(45)]   # --all cuts at 40 rows, never a held one
    log.write_text(log.read_text(encoding='utf-8') + ''.join(js.dumps({'at': f'{day[2]}T01:00', 'agent': a, 'cls': 'exit', 'sig': 'x', 'cmd': 'c', 'line': f'Boom {w}', 'kit': False, 'harness': 'claude'}) + '\n' for w in word for a in 'abc'), encoding='utf-8')
    adm.cmd_faults(['--all'])
    assert sum(x.startswith('held ') for x in capsys.readouterr().out.splitlines()) == 7


def test_fault_classes_name_the_guards(tmp_path, monkeypatch, capsys):
    from helpers import kit_import_path
    kit_import_path('bossy')
    import kitbag
    adm = kitbag.plugin('faults')
    fc = adm.fault_class
    # rows: 5-tuples, names filled, regexes compile
    assert all(len(c) == 5 and '{{' not in str(c) and all(re.compile(x) for x in c[1:3] if x) for c in adm.FAULT_CLASSES) and 'sh-quote' in [c[0] for c in adm.FAULT_CLASSES]
    reg = tmp_path / 'faults.json'
    reg.write_text('{"classes": [["x", "{{PY_CALL}}a", "{{FAULT_KIT}}", "{{FAULT_GUARD}}b", "", "a note"], ["y", "(?!({{_kit_mods}})\\\\b)", null, "{{FAULT_GUARD}}", "d"]]}', encoding='utf-8')
    monkeypatch.setattr(adm, 'FAULT_JSON', str(reg))
    assert adm._fault_rows() == [('x', adm.PY_CALL + 'a', adm.FAULT_KIT, adm.FAULT_GUARD + 'b', ''), ('y', f'(?!({adm._kit_mods()})\\b)', None, adm.FAULT_GUARD, 'd')]
    mods = adm._kit_mods().split('|')   # longest first, ties by name: no PYTHONHASHSEED needed to compare rows
    assert mods == sorted(mods, key=lambda n: (-len(n), n))
    assert fc('cd x/kitlib && python -X utf8 -c "from bossy.lib import o"', "ModuleNotFoundError: No module named 'bossy.lib'; 'bossy' is not a package")[0] == 'py-import'
    assert fc("cd x; python -X utf8 -B - <<'E' import json from service.y import z E", "ModuleNotFoundError: No module named 'boto3'")[0] == 'py-import'   # code on stdin, as python -c
    assert fc('python -X utf8 kitlib/crafty/crafty.py check -Repo x', "ModuleNotFoundError: No module named 'jinja2'")[0] != 'py-import'   # not python -c
    assert fc('cd s && python -X utf8 x/rt/work/qa-runs/r/T9/scripts/s1.py 2>&1 | tail', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'
    assert fc('python -X utf8 -c "import bcrypt;print(bcrypt.__version__)"', "ModuleNotFoundError: No module named 'bcrypt'")[0] == 'py-probe'
    assert [fc(c, "ModuleNotFoundError: No module named 'fitz'")[0] for c in ('python -X utf8 -c "import fitz;print(\'fitz\')" 2>&1 | tail -1', 'python -c "import fitz, a as b; from x import y; print(1)"',
                                                                               'python -c "import fitz;fitz.open(1);print(1)"', 'python -X utf8 -c "import fitz" 2>&1 | tail -1', 'cd D:/k/work/x && python -c "import fitz"', 'python -c "import fitz"; python s1.py')] == ['py-probe', 'py-probe', 'py-import', 'py-probe', 'py-import', 'py-import']   # imports + at most one print, no work/ path or script: a probe
    assert [fc(f'wsl -- python3 -c "import fitz" 2>&1 | tail -1; python -X utf8 {s}.py', "ModuleNotFoundError: No module named 'fitz'")[0] for s in ('k/crafty/crafty', 'D:\\k\\bossy\\bossy', 'crafty', 'notcrafty')] == ['py-probe'] * 3 + ['py-import']   # a kit program beside a wsl probe, never another script
    assert fc('python k/bossy/bossy.py board; python -c "import fitz"', "ModuleNotFoundError: No module named 'fitz'")[0] == 'py-import'   # no wsl: the kit program itself may lack it
    assert fc('python k/bossy/bossy.py board msg -Text "wsl down"; python -c "import json"', "ModuleNotFoundError: No module named 'fitz'")[0] == 'py-import'   # the word wsl is no wsl probe
    assert [fc(f'python -c "import glob,json; [json.loads(l)[\'at\'] for f in glob.glob(\'{g}\') for l in open(f)]"', "KeyError: 'at'")[0] for g in ('~/.claude/projects/**/*.jsonl', 'a/*.jsonl')] == ['data-live', 'data-shape']   # session transcripts: rows of many kinds
    assert [fc(c, "KeyError: 'at'")[0] for c in ('python k/bossy/kitbag.py shape ~/.claude/projects/x/a.jsonl', 'ls ~/.claude/projects; python k/crafty/crafty.py check', 'grep -c x ~/.claude/projects/**/*.jsonl; python k/crafty/crafty.py check',
                                               'python -c "import json;json.load(open(\'~/.claude/projects/s/a.json\'))[\'at\']"')] == ['data-shape'] * 4   # a kit crash or one literal file stays open
    row = "import json{} f = r'{}' for l in open(f): print(json.loads(l)['at'])"
    t1, here = 'C:\\Users\\u\\.claude\\projects\\p\\s1.jsonl', "python -X utf8 - <<'E' {} E".format
    assert [fc(c, "KeyError: 'at'")[0] for c in (here(row.format('', t1)), here(row.format('', '~/.claude/projects/**/*.jsonl')), f'python -c "{row.format("", t1)}"', 'python -X utf8 r/work/agents/a/own.py ' + t1)] == ['data-live'] * 4   # each form agents use
    assert [fc(c, "KeyError: 'at'")[0] for c in (here(row.format('', 'a/s1.jsonl')), here('print(1)') + f'; ls {t1}', here(row.format('', t1)) + '; python k/crafty/crafty.py check',
                                               'cd k/kitlib; ' + here(row.format('', t1)), here(row.format('; from _kit import log;', t1)))] == ['data-shape'] * 5   # another file, a path outside the code, a kit program, kit modules
    tb = lambda *fs: 'Traceback (most recent call last):\n' + ''.join(f'  File "{f}", line 3, in f\n    x\n' for f in fs) + "KeyError: 'at'"
    beside, own_f, kit_f, std_f = 'python r/work/agents/a/own.py; python k/crafty/crafty.py check', 'D:/k/r/work/agents/a/own.py', 'D:\\k\\.claude\\kitlib\\_kit\\log.py', 'C:\\Py\\Lib\\json\\decoder.py'
    assert [fc(c, tb(*fs))[0] for c, fs in ((beside, (own_f,)), (beside, (kit_f, own_f)), (beside, (kit_f,)), (beside, (own_f, kit_f, std_f)), (here(row.format('; from _kit import log;', t1)), ('<stdin>', kit_f)))] == ['data-live'] * 2 + ['py-exception'] * 3   # the deepest frame tells a kit crash: never an accepted class
    at = lambda err, *fs: 'Traceback (most recent call last):\n' + ''.join(f'  File "{f}", line 3, in {n}\n    x\n' for f, n in fs) + err
    me, lib, wrap, part_f = (own_f, '<module>'), ('C:\\Py\\Lib\\subprocess.py', 'run'), ('D:/k/kitlib/_kit/proc.py', 'hidden_init'), ('D:/k/kitlib/bossy/kitbag_settings.py', 'catalog')
    gone, name = 'FileNotFoundError: [WinError 2] The system cannot find the file specified', "NameError: name 'load_json' is not defined"
    assert [adm.fault_kit(at(gone, *fs)) for fs in ((me, lib, wrap, lib), (me, part_f, lib, wrap, lib))] == [False, True]   # the kit's Popen wrapper only passes the caller's own missing program on
    assert [adm.fault_kit(at(e, *fs)) for e, fs in ((name, (me, part_f)), (name, (me, ('D:/k/kitlib/bossy/kitbag.py', 'main'), part_f)), ("KeyError: 'a'", (me, part_f)))] == [False, True, True]   # a part loaded without its entry: the caller's slip
    lost, half = (lambda m: f"ModuleNotFoundError: No module named '{m}" + "'" * (not m.endswith('package'))), ('D:/k/kitlib/envy/lib/config.py', '<module>')   # the caller put a part of kitlib on sys.path: its slip; a kit verb's own start, or a module kitlib lacks: a crash
    assert [adm.fault_kit(at(lost(m), *fs)) for m, fs in (('_kit', (me, half)), ("_kit.log'; '_kit' is not a package", (me, half)), ('_kit', (half,)), ('_kit_gone', (me, half)), ('_kit.gone', (me, half)))] == [False, False, True, True, True]
    guess = "KeyError: \"kit_path: unknown name 'stats' (see kitlib/crafty/kit.example.json _paths)\""
    paths_f, verb_f = ('D:/k/kitlib/_kit/paths.py', 'kit_path'), ('D:/k/kitlib/bossy/bossy.py', '<module>')
    assert [adm.fault_kit(at(e, *fs)) for e, fs in ((guess, (me, paths_f)), (guess, (verb_f, paths_f)), ("KeyError: 'other'", (me, paths_f)))] == [False, True, True]   # a path name the caller guessed; a kit verb's own wrong name stays a crash
    assert [fc(beside, guess, k)[0] for k in (False, True)] == ['kit-path-name'] * 2   # its own group, a stored record too: never counted with other KeyErrors
    assert fc(beside, "KeyError: 'at'", True)[0] == 'py-exception'   # a stored record keeps only the error line: its kit flag
    assert fc('python -c "import pokey.lib;print(1)"', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # a kit module: the guard's
    import datetime as dt, json as js
    log = tmp_path / 'faults.jsonl'   # records scanned before py-probe widened: relabelled on read
    log.write_text(''.join(js.dumps({'at': f'{dt.date.today()}T01:00', 'agent': a, 'cls': 'py-import', 'sig': 'py-import x', 'cmd': c, 'line': f"ModuleNotFoundError: No module named '{m}'"}) + '\n'
                           for a, c, m in (('a1', 'python -c "import fitz;print(1)"', 'fitz'), ('a2', 'python -c "import pokey.lib;print(1)"', 'pokey.lib'))), encoding='utf-8')
    monkeypatch.setattr(adm, 'log_file', lambda s, day=None, create=False: str(log) if day == dt.date.today() else str(tmp_path / 'none.jsonl'))
    assert sorted(g['cls'] for g in adm.fault_items(2)) == ['py-import', 'py-probe']
    log.unlink()   # a scanned kit crash keeps its flag: the stored line alone would read as the caller's own script
    tx, crash = tmp_path / 'tx', 'Exit code 1\nTraceback (most recent call last):\n  File "D:/k/kitlib/_kit/log.py", line 3, in f\n    x\nKeyError: \'at\''
    tx.mkdir()
    blocks = lambda i, out: [{'type': 'tool_use', 'id': i, 'name': 'Bash', 'input': {'command': f'python r/work/agents/a/{i}.py; python k/crafty/crafty.py check'}}, {'type': 'tool_result', 'tool_use_id': i, 'content': out}]
    (tx / 'agent-a1.jsonl').write_text(''.join(js.dumps({'timestamp': f'{dt.date.today()}T01:00:00Z', 'message': {'content': [b]}}) + '\n' for b in blocks('k1', crash) + blocks('o1', crash.replace('kitlib/_kit', 'own'))), encoding='utf-8')
    monkeypatch.setattr(adm, 'fault_roots', lambda: [('claude', str(tx), '*.jsonl')])
    monkeypatch.setattr(adm, 'kit_path', lambda *a: str(tmp_path / 'cursor.json'))
    assert adm.fault_scan(1) == 2 and [(r['cls'], r['kit']) for r in map(js.loads, log.read_text(encoding='utf-8').splitlines())] == [('py-exception', True), ('data-live', False)]
    assert sorted(g['cls'] for g in adm.fault_items(2)) == ['data-live', 'py-exception']
    row = lambda n, due, rec: {'sig': f'c{n} ' + 'x' * 200, 'cls': 'c', 'hits': 3, 'agents': 2, 'days': 2, 'due': due, 'held': False, 'late': 0, 'recurring': rec, 'prevent': 'guard script-faults: x (y)'}
    monkeypatch.setattr(adm, 'fault_scan', lambda days=1: 0)   # default: the open rows, the prevention's kind, the rest in the named file; --all: every row whole
    monkeypatch.setattr(adm, 'fault_items', lambda days=7: [row(i, i < 2, True) for i in range(14)] + [row(14, False, False)])
    capsys.readouterr()
    adm.cmd_faults([])
    out_l = capsys.readouterr().out.splitlines()
    assert len(out_l) == 4 and all(x.startswith('OPEN') and '[guard script-faults]' in x and len(x) < 170 for x in out_l[:2]) and out_l[2].endswith('--all)')
    full = Path(out_l[3].removeprefix('full: ')).read_text(encoding='utf-8')
    assert 'c14 ' in full and out_l[0] in full
    adm.cmd_faults(['--all'])
    assert sum('[guard script-faults: x (y)]' in x for x in capsys.readouterr().out.splitlines()) == 15
    assert fc('cd r/app && ../mcp/.venv/Scripts/python.exe -X utf8 -m pytest t.py; cd D:/k/rt/work/agents/a && ls', "ModuleNotFoundError: No module named 'google.adk'")[0] == 'repo-venv'   # faults 2026-12-09
    assert fc('r/.venv/Scripts/python.exe -X utf8 -c "import pokey.lib"', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # python -c: the guard's
    assert fc('cd r/app && ../mcp/.venv/Scripts/python.exe -X utf8 -c "from services import sd"', "ModuleNotFoundError: No module named 'google.adk'")[0] == 'repo-venv'   # third-party
    assert fc('cd D:/k/rt/work/evidence/t && "C:/u/mdb/.venv/Scripts/python.exe" -X utf8 dump.py', "ModuleNotFoundError: No module named 'openpyxl'")[0] == 'repo-venv'   # a quoted venv python
    assert fc('r/.venv/Scripts/python.exe -c "from lib import guard"', "ModuleNotFoundError: No module named 'lib'")[0] == 'py-import'   # a kit name
    assert adm.fault_known('python s1.py 2>&1 | tail', "Traceback (most recent call last):\n  File \"s1.py\"\nModuleNotFoundError: No module named 'pokey.lib'")
    assert not adm.fault_known('python -c "import bcrypt" 2>&1 || pip install bcrypt', "ModuleNotFoundError: No module named 'bcrypt'")
    assert fc('python -c "import kitbag_admin as a"', "NameError: name 'KIT_DIR' is not defined")[0] == 'kit-plugin'
    assert fc('cd kitlib && python -X utf8 bossy/tick.py', "NameError: name '_kit' is not defined")[0] == 'py-exception'
    assert [fc(f'cd w && python -X utf8 {s}.py', "NameError: name '_kit' is not defined")[0] for s in ('own', 'kitlib/crafty/crafty', 'kitlib/bossy/tick')] == ['own-name', 'kit-verb', 'py-exception']   # an agent's own bug, never a kit script's
    assert fc('python -X utf8 -c "import os"', "NameError: name 'load_json' is not defined")[0] == 'py-name'
    assert fc('python -X utf8 -c "import helpers"', "AttributeError: module 'helpers' has no attribute 'copy_kit'")[0] == 'py-attr'
    two = 'python -X utf8 -c " import sys,runpy sys.path.insert(0,\'w\') import dump runpy.run_path(\'fix.py\')"'   # the script wants another tree's package
    assert [fc(c, "AttributeError: module 'a.b' has no attribute 'c'")[0] for c in (two, two.replace("sys.path.insert(0,'w') ", ''), 'python -c "import a.b; a.b.c()"; ' + two.replace('import dump ', ''))] == ['py-two-trees', 'py-attr', 'py-attr']   # no path edit, or a guess in another -c: the guard's
    assert fc('cd r && git rev-parse --short origin/rm/x', 'fatal: Needed a single revision')[0] == 'ref-missing'
    assert fc('cd r && git cat-file -t 707bfbeeb0', 'fatal: Not a valid object name 707bfbeeb0')[0] == 'sha-missing'
    assert fc('git show --stat ed4006ca1', "fatal: ambiguous argument 'ed4006ca1': unknown revision or path not in the working tree.")[0] == 'sha-missing'
    pend, long_cmd = {}, 'python -c "' + 'x=1;' * 1100 + '"; pokey.py api -Path /a | python -c "import sys,json; json.load(sys.stdin)"'
    list(adm._fault_calls('claude', {'message': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': long_cmd}}]}}, pend))
    got = list(adm._fault_calls('claude', {'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'Exit code 1\njson.decoder.JSONDecodeError: Expecting value'}]}}, pend))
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
    own_miss = "python.exe: can't open file 'D:\\\\k\\\\work\\\\agents\\\\a\\\\t.py': [Errno 2] No such file or directory"   # its Write was refused
    assert [fc('cd w; python -I -X utf8 t.py go', t)[0] for t in (own_miss, own_miss.replace('work', 'kitlib'), "AttributeError: 'Assign' object has no attribute 'elts'", "ModuleNotFoundError: No module named 'slot'")] == ['own-file', 'path-missing', 'own-file', 'own-module']
    assert fc('python -B own.py 3', "AttributeError: 'float' object has no attribute 'tzinfo'", True)[0] == 'log-since' and fc('python -B own.py', "ModuleNotFoundError: No module named '_kit'")[0] != 'own-module'
    assert [fc('python own.py', t)[0] for t in ('isql failed: Statement failed, SQLSTATE = 42000', 'fatal: not a git repository (or any of the parent directories): .git')] == ['query-refused', 'probe']
    assert [fc(c, nf)[0] for c in ('git diff -- a.py b.py', 'S=w.py; git diff -- a.py $S')].count('own-file') == 0   # a path after another .py runs nothing
    assert fc('git diff -- a.py D:/w/work/x.py', 'ModuleNotFoundError: No module named x')[0] != 'py-import'
    for lit in ("python -X utf8 -c \"open('e/T2-x.json')\"", "python -X utf8 work/mk.py && python -X utf8 -c \"open('e/T2-x.json')\""):
        assert fc(lit, nf)[0] == 'path-missing', lit   # a literal in python -c: the guard's
    unsaved = "python -X utf8 pokey.py api -Path /x -Save T2-x -OutDir e >/dev/null; python -X utf8 -c \"import json;json.load(open('e/T2-x.json'))\""
    assert [fc(c, nf)[0] for c in (unsaved, unsaved.replace('/x -Save ', "'/x?a=0&b=5' -Save:"))] == ['api-not-saved'] * 2   # a later step opened the file a refused call never wrote
    assert [fc(c, nf)[0] for c in ('python -X utf8 pokey.py api -Path /x -Save T2-x', unsaved.replace('e/T2-x.json', 'cfg/other.json'))] == ['kit-verb'] * 2   # no open, another file
    silent, shot = '(Bash returned no output.', 'playwright._impl._errors.'
    for cmd, cls in (("timeout 9 bash -c 'until grep -q E f; do :; done'", 'wait-expired'), ("cd w; timeout 9 bash -c 'F=f; until [ -s \"$F\" ]; do :; done'", 'wait-expired'),
                     ('PYTHONUNBUFFERED=1 timeout 80 python -c "while 1: time.sleep(2)"', 'wait-expired'), ('PYTHONUNBUFFERED=1 timeout 9 python a.py', 'timeout-silent'),
                     ("cat > a.py <<'E'\nx\nE\ntimeout 9 python a.py", 'timeout-silent'), ("cat > a.py <<'E' x E timeout 9 python a.py", 'timeout-silent'), ('timeout 9 bash r.sh', 'timeout-silent'), ('timeout 60 node b.js', 'exit')):
        assert fc(cmd, silent)[0] == cls, cmd
    assert [fc('timeout 9 python a.py', shot + 'Error: Page crashed', rc=n)[0] for n in (124, 1)] == ['ui-killed', 'py-exception']
    assert [fc(c, t)[0] for c, t in (('ls', '[Tool call skipped: x'), ('ls', 'usage: crafty.py dir -Agent'),
                                     ('python a.py', shot + 'Error: x: TypeError: Cannot read properties of null'))] == ['turn-paused', 'dir-usage', 'ui-null']
    assert fc('python -c "import importlib.util as u; u.spec_from_file_location(\'dt\', \'devtools.py\')"', "KeyError: 'dt'")[0] == 'spec-load'
    assert [fc(c, 'usage: bossy.py land finish -Agent <RUN-ID>')[0] for c in ('cd w; python -X utf8 kitlib/bossy/bossy.py land finish', 'python bossy.py land finish -Sha abc')] == ['kit-help', 'kit-usage']
    assert [fc(c, 'SyntaxError: unterminated string literal (detected at line 9)')[0] for c in ('cd w && python -X utf8 fix.py', 'python -c "x"', "cat > f.py <<E\nE\npython f.py")] == ['own-syntax', 'py-shell-source', 'py-shell-source']
    assert fc('sed;python -W i f.py', 'SyntaxError: invalid syntax')[0] == 'own-syntax' and 'c7603' in fc('', 'usage: learny part ')[1]
    R = adm.FAULT_CLASSES
    assert all({c[0]: c[3] for c in R}[c[0]] for c in R if c[3])
    assert fc('glab api x --jq .id', 'ERROR')[0] == 'glab-jq'
    assert adm.fault_line('Exit code 1\n\n   ERROR  \n\n  Unknown flag: --jq.\n') == 'Unknown flag: --jq.'
    assert adm.fault_line('Exit codes: 0 ok · 1 problem / REFUSED\nboard msg: missing -To') == 'board msg: missing -To'
