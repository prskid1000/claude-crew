"""settings-check: every reader goes through the layers (video.py, ctx_hook), kitbag.py settings check (SET-LAYER, SET-MISSPELT,
SET-UNDECLARED, explain on an unknown key), budget --accept caps, WF-CLOCK past a regex literal.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-settings-check. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, subprocess, sys
import os.path as osp

import pytest

from conftest import SRC, clean_env
from helpers import entry, git, save_git_repo, set_json, write_tree


def layer(k, name):
    return osp.join(k, 'skills', 'crafty', {'machine': 'kit.local.json', 'user': 'kit.personal.local.json'}[name])


def _env(k):
    return clean_env(osp.join(osp.dirname(k), 'home'), {'KIT_ORG_DIR': '', 'KIT_MEDIA_CONFIG': ''})


# ---- S1: a value only in the user layer reaches video.py (media) and ctx_hook (budget.window)
@pytest.fixture(scope='module')
def s1(module_kit):
    set_json(layer(module_kit, 'machine'), {'gitHost': 'git.test'})
    set_json(layer(module_kit, 'user'), {'media': {'stt': {'model': 'p-model'}}, 'budget': {'window': 10000}})
    yield module_kit
    os.remove(layer(module_kit, 'user'))


@pytest.mark.real
def test_s1_video(s1):
    code = "import sys; sys.path.insert(0, sys.argv[1]); import video; print(video.CFG['stt']['model'] + '|' + video.CFG['vidy']['model'])"
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code, osp.join(s1, 'kitlib', 'pokey')], capture_output=True, text=True, encoding='utf-8', env=_env(s1))
    assert r.stdout.strip() == 'p-model|sonnet', r.stdout + r.stderr


@pytest.mark.real
def test_s1_ctx_hook(s1, tmp_path):
    tf = tmp_path / 'sc-sess.jsonl'
    tf.write_text('{"type":"assistant","message":{"usage":{"input_tokens":50000,"output_tokens":10}}}\n')
    py = osp.join(s1, 'kitlib', 'bossy', 'ctx_hook.py')
    r = subprocess.run([sys.executable, '-X', 'utf8', py], input=json.dumps({'transcript_path': str(tf)}), capture_output=True, text=True, encoding='utf-8', env=_env(s1))
    assert 'CONTEXT-CHECK: context 50k' in r.stdout, r.stdout + r.stderr


# ---- the lint: one fixture per rule in the test kit (a git repo: the check reads tracked files)
BAD = """raw = json.load(open(osp.join(K, 'kit.local.json'), encoding='utf-8'))
ok = osp.join(K, 'kit.local.json')   # layer-ok: a writer
v = kit_param('zeta.unknownKey', 1)
"""


@pytest.fixture(scope='module')
def lint(module_kit):
    os.makedirs(osp.join(module_kit, 'skills', 'extra'), exist_ok=True)
    with open(osp.join(module_kit, 'skills', 'extra', 'bad.py'), 'w', encoding='utf-8') as fh:
        fh.write(BAD)
    set_json(layer(module_kit, 'machine'), {'gitHost': 'git.test', 'pool': {'sise': 3, 'qqzzxw': 1}, 'supervise': {'ramActPct': 85},
                                            'steps': {'buildy': {'spec': 'by-size'}, 'dev': {'spec': 'by-size'}}})
    reg = osp.join(module_kit, 'kitlib', 'bossy', 'steps.registry.json')   # the test kit holds few readers
    with open(reg, encoding='utf-8') as fh:
        t = fh.read()
    os.remove(reg)   # a hard link of the shared template: a new file, never an in-place write
    with open(reg, 'w', encoding='utf-8', newline='') as fh:
        fh.write(re.sub(r'"undeclared":\s*\d+', '"undeclared": 0', t))
    save_git_repo(module_kit, 'init')
    r = entry(module_kit, 'bossy', 'settings', 'check', '--json', script='kitbag.py')
    return r.returncode, json.loads(r.stdout)


@pytest.mark.real
def test_set_layer(lint):
    rc, j = lint
    codes = [f"{p['code']} {p['where']}" for p in j['problems']]
    assert len([c for c in codes if c.startswith('SET-LAYER ')]) == 1 and 'SET-LAYER skills/extra/bad.py:1' in codes and rc == 1, codes


@pytest.mark.real
def test_set_misspelt(lint):
    ms = {p['where']: p['problem'] for p in lint[1]['problems'] if p['code'] == 'SET-MISSPELT'}
    assert re.search(r'nearest: pool\.size', ms.pop('machine layer pool.sise'))
    assert 'settings unset pool.qqzzxw --level machine' in ms.pop('machine layer pool.qqzzxw') and not ms, ms   # nothing names or reads it


@pytest.mark.real
def test_set_misspelt_org_key_read_on_main(tmp_path, monkeypatch, kitbag):
    """An org key whose reader landed on main after this branch began is a setting; one no code reads, or whose reader this branch drops, stays flagged."""
    sc = kitbag.plugin('settings_check')
    write_tree(tmp_path, {'a.py': "x = cfg.get('droppedKey')\n"})
    save_git_repo(tmp_path, 'base')
    git(tmp_path, 'checkout', '-q', '-b', 'land')
    write_tree(tmp_path, {'a.py': "x = cfg.get('droppedKey', 0)\n", 'b.py': "y = cfg.get('landedKey')\n"})   # main edits the dropped key's line too
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-q', '-m', 'land')
    git(tmp_path, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    git(tmp_path, 'checkout', '-q', '-b', 'mine', 'HEAD~1')
    write_tree(tmp_path, {'a.py': 'x = 1\n'})
    vals = {'pool': {'landedKey': 1, 'droppedKey': 1, 'nowhereKey': 1, 'by': {'130': 1, 'mobil': 1}}}   # an id in a map is no misspelling, a word is
    monkeypatch.setattr(sc, 'config_layers', lambda _: [('org', vals), ('machine', {})])
    monkeypatch.setattr(sc, 'known_keys', lambda kit=None: ({'pool.by': {'base': 'map'}}, {'pool.size', 'pool.by', 'pool.by.mobile'}))
    monkeypatch.setattr(sc, 'org_dir', lambda kit=None: str(tmp_path / 'none'))
    got = [p[1] for p in sc.settings_check(str(tmp_path), files=[])[0] if p[0] == 'SET-MISSPELT']
    assert got == ['org layer pool.droppedKey', 'org layer pool.nowhereKey', 'org layer pool.by.mobil']


@pytest.mark.real
def test_set_renamed_both_names(lint):
    rn = [p['where'] for p in lint[1]['problems'] if p['code'] == 'SET-RENAMED' and 'also sets' in p['problem']]
    assert rn == ['machine layer steps.buildy.spec'], rn


@pytest.fixture
def unset_kit(monkeypatch, tmp_path, kitbag):
    s = kitbag.plugin('settings')
    body = {'pool': {'qqzzxw': 1, 'size': 2}, 'localEnv': {'x': 1}}
    for n in ('machine', 'org'):
        (tmp_path / f'{n}.json').write_text(json.dumps(body if n == 'machine' else {}), encoding='utf-8')
    monkeypatch.setattr(s, 'layer_file', lambda n, kit=None: str(tmp_path / f'{n}.json'))
    monkeypatch.setattr(s, 'catalog', lambda kit=None: {'pool.size': {}})
    monkeypatch.setattr(s, 'kitlog', lambda *a, **k: None)
    return s, tmp_path, body


def test_settings_unset_drops_dead_key(unset_kit):
    s, d, _ = unset_kit
    rc, msg, old = s.unset_setting('pool.qqzzxw')
    assert (rc, old) == (0, 1) and json.loads((d / 'machine.json').read_text(encoding='utf-8'))['pool'] == {'size': 2}, msg


def test_settings_unset_refuses(unset_kit, monkeypatch):
    """a live key, a section, a user map: refused, file unchanged; two layers without --level, a project level: usage; org not ready: refused."""
    s, d, body = unset_kit
    assert [s.unset_setting(k)[0] for k in ('pool.size', 'pool', 'localEnv')] == [1, 1, 1]
    assert json.loads((d / 'machine.json').read_text(encoding='utf-8')) == body
    (d / 'org.json').write_text(json.dumps({'pool': {'qqzzxw': 1}}), encoding='utf-8')
    assert s.unset_setting('pool.qqzzxw')[0] == 2 and s.unset_setting('pool.qqzzxw', 'project')[0] == 2
    monkeypatch.setattr(s, 'org_ready', lambda: 'org layer: no clone')
    assert s.unset_setting('pool.qqzzxw', 'org')[:2] == (1, 'org layer: no clone')


@pytest.mark.real
def test_set_undeclared(lint):
    j = lint[1]
    assert j['undeclared'].get('zeta.unknownKey') == 'skills/extra/bad.py:3'
    assert len([p for p in j['problems'] if p['code'] == 'SET-UNDECLARED' and f"baseline {j['baseline']}" in p['problem']]) == 1


def test_step_alias_per_layer(monkeypatch, kitbag):
    """STEP-ALIAS: a key and its old alias at odds in one layer are flagged on that layer's file; a later layer's key over an earlier alias is no conflict."""
    from types import SimpleNamespace
    monkeypatch.setattr(kitbag, 'leaves_lint', lambda *a: None)
    k, al, new = SimpleNamespace(dir=SRC, texts={}, files=[]), {'steps': {'buildy': {'spec': 'by-size'}}}, {'steps': {'dev': {'spec': 'spec-first'}}}

    def got(layers):
        out = []
        monkeypatch.setattr(kitbag, 'config_layers', lambda _: layers)
        kitbag.steps_lint(k, lambda *p: out.append(p))
        return [p[1] for p in out if p[0] == 'STEP-ALIAS']
    assert got([('org', al), ('user', new), ('machine', {})]) == []
    assert got([('org', {}), ('user', {}), ('machine', {'steps': {**al['steps'], **new['steps']}})]) == ['kit.local.json']
    fixed = lambda modes: {'steps.x.fixed': {'class': 'c', 'default': 'on', 'modes': modes, 'reads': ['a.py'], 'group': 'g'}}
    for modes, want in ((['on', 'off'], ['steps.x.fixed: class c (fixed) lists only its default in modes']), (['on'], [])):   # J19
        monkeypatch.setattr('_kit.steps.registry', lambda _k, m=modes: fixed(m))
        out = []
        kitbag.steps_lint(k, lambda *p: out.append(p))
        assert [p[2] for p in out if p[0] == 'STEP-REG'] == want


def test_guard_deadline_under_hook_timeout(tmp_path, kitbag):
    """H19: guard_client.py's deadline ends 500 ms before the settings.json guard hook timeout, else one problem."""
    st = kitbag.plugin('settings')
    for ms, n in ((29300, 0), (29900, 1)):
        write_tree(tmp_path, {'kitlib/crafty/guard_client.py': f"DUE = int(os.environ.get('KIT_GUARD_TIMEOUT_MS') or 0) or {ms})\n",
                              'settings.json': json.dumps({'hooks': {'PreToolUse': [{'hooks': [{'command': 'python guard_client.py', 'timeout': 30}]}]}})})
        assert len(st.guard_deadline_problems(str(tmp_path))) == n


def test_plugin_state_shared(monkeypatch, kitbag):
    """load_plugins registers the module plugin() returns: one copy per plugin, so its caches and state are built once."""
    for n in ('PLUGINS', 'AUDIT_VERBS', 'ARGS'):
        monkeypatch.setattr(kitbag, n, dict(getattr(kitbag, n)))
    for n in ('LINT_HOOKS', 'WARN_HOOKS'):
        monkeypatch.setattr(kitbag, n, [])
    monkeypatch.setattr(kitbag, '_PLUGIN_MODS', {})   # modules built here hold the patched dicts: dropped after the test
    kitbag.ARGS.clear()   # what the plugins add alone
    kitbag.load_plugins()
    assert kitbag.PLUGINS['settings'].__globals__ is vars(kitbag.plugin('settings'))
    handlers, args = dict(kitbag.PLUGINS), dict(kitbag.ARGS)
    for cmd in sorted({*handlers, *args} - kitbag.NEEDS_ALL):   # one command loads its own plugins only, and gets the same handler and flags
        for n in ('PLUGINS', 'ARGS', '_PLUGIN_MODS'):
            getattr(kitbag, n).clear()
        kitbag.load_plugins(cmd)
        assert getattr(kitbag.PLUGINS.get(cmd), '__qualname__', '') == getattr(handlers.get(cmd), '__qualname__', ''), cmd
        assert kitbag.ARGS.get(cmd) == args.get(cmd) and len(kitbag._PLUGIN_MODS) < 9, cmd


def test_set_feature_rows(tmp_path, kitbag):
    """SET-FEATURE: a switch or adapter choice needs a Switches row (<x> = any word); numbers, learned keys and names do not; a stale row is flagged."""
    s = kitbag.plugin('settings')
    c = lambda k, base, origin='config', **x: (k, {'key': k, 'base': base, 'origin': origin, **x})
    cat = dict([c('a.on', 'boolean'), c('steps.x', 'modes', 'step'), c('docs.mr.code', 'modes', 'step'), c('tracker.type', 'string'),
                c('gitHostType', 'string'), c('tracker.issueType', 'any'), c('a.timeoutSec', 'number'), c('p.k', 'number', 'param', learned=True),
                c('q.mode', 'string', spec={}), c('x.overflow', 'any', desc='cloud or wait (mode)'), c('x.name', 'any', desc='a name')])
    (tmp_path / 'FEATURES.md').write_text('# F\n## Switches\n| Key | x |\n|---|---|\n| `a.on`, `docs.<kind>.code` | x |\n| `gone.key` | x |\n'
                                          '## Other\n| `steps.x` | x |\n', encoding='utf-8')
    got = {w for _, w, _ in s.feature_problems(str(tmp_path), cat)}
    assert got == {'steps.x', 'tracker.type', 'gitHostType', 'x.overflow', 'FEATURES.md gone.key'}, got
    assert s.feature_problems(str(tmp_path / 'none'), cat) == []
    # the setup columns: a Needs key, role or mode the doc does not define is flagged (a sibling's typo too); a parent of
    # settings and a user map's entry (localEnv.envs) pass
    (tmp_path / 'FEATURES.md').write_text('# F\n## Roles\n| Role | Uses |\n|---|---|\n| `dev` | d |\n## Modes\n| Mode | Means |\n|---|---|\n'
                                          '| `manual` | m |\n## Switches\n| Key | Values | Roles | Needs | Modes |\n|---|---|---|---|---|\n'
                                          '| `a.on` | true / false | dev, qa | `gone.x=1`, `a.free`, `a.onn`, `localEnv.envs` | manual: false · turbo: true |\n'
                                          '| `steps.x`, `tracker.type`, `gitHostType`, `x.overflow` | a / b | all | `steps.x!=a` | |\n', encoding='utf-8')
    got = sorted(m for _, w, m in s.feature_problems(str(tmp_path), {**cat, 'a.free.k': cat['a.on']}) if w == 'FEATURES.md a.on')
    assert got == ['mode turbo (not in "Modes") -> fix the row', 'needs a.onn (no setting) -> fix the row',
                   'needs gone.x (no setting) -> fix the row', 'role qa (not in "Roles") -> fix the row'], got
    rows = s.feature_rows(str(tmp_path))
    assert rows[0]['needs'][:2] == [('gone.x', '=', '1'), ('a.free', '', '')] and rows[0]['modes'] == {'manual': False, 'turbo': True}
    assert rows[0]['options'] == [True, False] and rows[0]['default'] is True and s.feature_meta(str(tmp_path))['roles'] == {'dev': 'd'}


def test_set_needs_bdd_without_spec_first(kitbag):
    need = kitbag.plugin('settings').needs_problems
    got = need({'steps': {'dev': {'tests': 'bdd', 'spec': 'by-size'}}})
    assert [w for _, w, _ in got] == ['steps.dev.tests bdd'] and 'settings set steps.dev.spec spec-first' in got[0][2], got
    assert need({'steps': {'dev': {'tests': 'bdd'}}}) and 'the default' in need({'steps': {'dev': {'tests': 'bdd'}}})[0][2]
    assert need({'steps': {'dev': {'tests': 'bdd', 'spec': 'spec-first'}}}) == [] and need({'steps': {'dev': {'tests': 'test-first'}}}) == []


def test_conf_rows_one_doc(tmp_path, kitbag):
    """configuration.md is the one config doc: names cell, a pipe inside backticks stays in the meaning, &lt; unescaped."""
    p = tmp_path / 'skills' / 'crafty' / 'references'
    p.mkdir(parents=True)
    (p / 'configuration.md').write_text('## Configuration\n| Key | Example | Meaning |\n|---|---|---|\n| `a`, `b.c` | 1 | `x|y` on &lt;n&gt; |\n'
                                        '| `d` | {} |  |\n## Other\n| `e` | 2 | no |\n', encoding='utf-8')
    assert kitbag.conf_rows(str(tmp_path)) == {'a, b.c': '`x|y` on <n>', 'd': ''}


def test_cfg_bound_by_section_config_call(tmp_path, kitbag):
    """CFG = media_config() reading .get('media') binds CFG reads to media.*; an x_config() not reading .get('x') stays top level."""
    (tmp_path / 'v.py').write_text("def media_config():\n    return conf.get('media') or {}\nCFG = media_config()\nx = CFG.get('fps')\n", encoding='utf-8')
    (tmp_path / 'w.py').write_text("CFG = kit_config()\nx = CFG.get('fps')\n", encoding='utf-8')
    assert set(kitbag.plugin('admin').script_config_keys(str(tmp_path), ['v.py', 'w.py'])) == {'media.fps', 'fps'}


def test_cfg_part_file_uses_host_section(tmp_path, kitbag):
    """A part whose header says its host runs it (_part) reads the host's CFG section; a lone x_y.py stays top level."""
    (tmp_path / 'v.py').write_text("def media_config():\n    return conf.get('media') or {}\nCFG = media_config()\n", encoding='utf-8')
    (tmp_path / 'v_detect.py').write_text("# Usage: v.py runs it in its own namespace (_part('detect'))\nx = CFG['detect']\n", encoding='utf-8')
    (tmp_path / 'w_x.py').write_text("x = CFG.get('top')\n", encoding='utf-8')
    assert set(kitbag.plugin('admin').script_config_keys(str(tmp_path), ['v.py', 'v_detect.py', 'w_x.py'])) == {'media.detect', 'top'}


def test_config_doc_empty_row_falls_back_to_readme(kitbag):
    """A configuration.md row with an empty Meaning gives no doc: the nearest _readme wins."""
    st = kitbag.plugin('settings')
    assert st.config_doc('a.b', {'a': ''}, 'the readme') == st.config_doc('a.b', {}, 'the readme')
    assert st.config_doc('a', {'a': 'row text'}, 'the readme') == 'row text'


@pytest.mark.smoke
@pytest.mark.real
def test_settings_explain(module_kit):
    bad, ok, step = (entry(module_kit, 'bossy', 'settings', 'explain', key, script='kitbag.py') for key in ('pool.sizee', 'pool.size', 'steps.dev.precheck.SECRET'))
    assert bad.returncode == 2 and 'pool.sizee: not a setting, nearest: pool.size' in bad.out and ok.returncode == 0
    assert step.returncode == 0 and 'a secret' not in step.out   # a step named SECRET is a check, not a secret
    cut, whole = (entry(module_kit, 'bossy', 'settings', 'explain', 'repos', *f, script='kitbag.py') for f in ([], ['--full']))
    assert 'chars, more: --full)' in cut.out and 'more: --full' not in whole.out and len(whole.out) > len(cut.out), cut.out   # a long value: cut at 300 chars


def test_budget_accept_caps_span(kitbag):
    """budget --accept rewrites only the caps object: a brace in a _why or a 2nd nested map ends right; no caps object -> '' (nothing written)."""
    text = '{\r\n  "_manifest": { "caps": {"start": {"_why": "trim {x}", "devy": 1}, "tests": {"a": 2}}, "z": 1 }\r\n}\r\n'
    caps = {'start': {'_why': 'grow {y}}', 'devy': 3}, 'tests': {'a': 2}}
    once = kitbag.caps_replace(text, caps)
    assert json.loads(once)['_manifest'] == {'caps': caps, 'z': 1} and once.count('\r\n') == 3, once
    assert kitbag.caps_replace(once, caps) == once and kitbag.caps_replace('{"a": 1}', caps) == ''


def test_wf_clock_sees_code_after_a_regex_literal(kitbag):
    """WF-CLOCK reads js_names: a quote inside a regex literal never hides the code after it."""
    code = kitbag.js_names("const q = /'/; const t = Date.now(); const s = 'Date.now()'")
    assert code.count('Date.now') == 1, code


def test_prose_filler_skips_backticked_app_text(kitbag, monkeypatch):
    kinds, banned = kitbag.writing_standards(SRC)
    spec = kinds['testing-ai']
    assert not [f for f in kitbag.prose_check('testing-ai', 'App shows `Saved successfully` on save.', spec, banned) if f.startswith('filler')]
    assert [f for f in kitbag.prose_check('testing-ai', 'App saved it successfully.', spec, banned) if f.startswith('filler')]
    eff = kitbag.resolve_config([('org', {}), ('user', {}), ('machine', {'commitStyle': None})])   # setup -WriteLocal's null sample: still conventional
    monkeypatch.setattr(kitbag.plugin('prose'), 'local_config', lambda kit, fname: eff)   # commit_rx reads it in kitbag_prose.py
    assert kitbag.commit_rx() == kitbag.REQ_RX['conv']


def test_prose_word_cap_leaves_out_the_format_fixed_text(kitbag):
    """fixed_words: a rendered kind's (all) cap counts what the writer chose; the format's fixed text and links stay out."""
    t = ('# Wave brief: w, d\n**Items:** T1 and T2 · **Decisions:** none; final, don\'t re-ask (a NEW choice -> crafty D1).\n'
         '**Specs** (build against their S-ids; `devtools.py spec show <task>`): T1 v2\nhttps://docs.example/d/1\n## openQuestions\nn/a — no open question\n')
    assert kitbag.words(t) - kitbag.fixed_words('wave-brief', t) == 8   # w, d, T1, and, T2, none, T1, v2


def test_prose_forget_hint_skips_value_flags(monkeypatch, kitbag):
    """prose-forget: value flags (--target, --fit) are skipped; only the file is planned; owner lines stay protected."""
    fg, seen = kitbag.plugin('forget'), []
    prot = [x['protected'] for x in fg._prose(['a rule (owner 2026-12-01)', 'a rule per dec-owner-28', 'plain text'])]
    assert prot == [True, True, False], prot
    monkeypatch.setattr(kitbag.plugin('prose'), 'cmd_prose', lambda a: 1)
    monkeypatch.setattr(fg, 'plan', lambda f, o: seen.append(f) or {'error': 'x'})
    fg.cmd_prose_forget(['--kind', 'testing-ai', '--target', 't', '--fit', '9', 'f.md'])
    assert seen == ['f.md']


def test_forget_cut_restore_and_purge_retention(monkeypatch, tmp_path, kitbag, capsys):
    """forget: a cut keeps the file's CRLF and archives the span; --restore puts it back under its anchor and doubles the kind's
    days; --purge drops archive days past retention (a dry run only lists) and halves days after a window with no restore."""
    import time
    fg, ad = kitbag.plugin('forget'), tmp_path / 'forgotten'
    monkeypatch.setattr(fg, '_adir', lambda kind='': str(ad / kind) if kind else (ad.mkdir(exist_ok=True) or str(ad)))
    monkeypatch.setattr(kitbag.plugin('naming'), 'next_name', lambda kind, words, *a, **k: f'{kind}-{words[:2]}')
    monkeypatch.setattr(fg, 'kitlog', lambda *a: None)
    f, now = tmp_path / 'doc.md', time.time()
    f.write_bytes(b'A\r\nB\r\nC\r\nD\r\n')
    raw = f.read_bytes().decode()
    ids = fg._cut(dict(path=str(f), rel=str(f), kind='doc', lines=raw.replace('\r\n', '\n').split('\n'), raw=raw), [dict(start=1, end=3, text='B\nC', why='unused', label='bc')], now)
    assert ids == ['doc-bc'] and f.read_bytes() == b'A\r\nD\r\n'
    assert fg.restore('doc-bc', now) == 0 and f.read_bytes() == b'A\r\nB\r\nC\r\nD\r\n' and not list((ad / 'doc').iterdir())
    days = fg._retention()['doc']['days']
    assert days == 2 * fg.MIN_DAYS and fg.restore('doc-bc', now) == 1
    (ad / 'doc' / '2020-01-01.md').write_text('old', encoding='utf-8')
    fg._retention({'doc': {'days': days, 'restores': 1, 'since': now - (days + 1) * 86400}})
    assert fg.purge(now, True) == 0 and 'would delete doc/2020-01-01.md' in capsys.readouterr().out and (ad / 'doc' / '2020-01-01.md').exists()
    fg.purge(now, False)
    assert not (ad / 'doc' / '2020-01-01.md').exists() and fg._retention()['doc']['days'] == max(fg.MIN_DAYS, days // 2)


# ---- settings lifecycle (plan 5c): delete unread, merge near-duplicates, inline only over a full log window
def test_lifecycle_pick(kitbag):
    import datetime as dt
    pick = kitbag.plugin('settings').lifecycle_pick
    c = lambda g, d, **kw: {'group': g, 'base': 'number', 'unit': 'min', 'default': d, 'origin': 'config', **kw}
    cat = {'a.lockRetryMinutes': c('a', 10), 'a.lockRetryWaitMinutes': c('a', 10.5), 'b.lockRetryMinutes': c('b', 30),
           'a.syncEveryMinutes': c('a', 10), 'a.dead': c('a', 1), 'a.set': c('a', 5), 'a.learnt': c('a', 5, learned=True),
           'a.hooks': c('a', {}, base='map'), 'guard.capLines': c('guard', 8)}
    rd = {k: 'skills/x/y.py:1' for k in cat} | {'a.dead': '', 'b.lockRetryMinutes': 'skills/z/w.py:1'}
    now = dt.datetime(2026, 12, 4, tzinfo=dt.timezone.utc)
    old, new = now - dt.timedelta(days=90), now - dt.timedelta(days=10)
    r = pick(cat, rd, {'a.set': ['machine']}, set(), old, now, 2)
    assert r['delete'] == ['a.dead']
    assert r['merge'] == [['a.lockRetryMinutes', 'a.lockRetryWaitMinutes']]   # 30: not within 10%, another group; unit words alone: no pair
    assert r['inline'] == ['a.lockRetryMinutes', 'a.lockRetryWaitMinutes', 'a.syncEveryMinutes', 'b.lockRetryMinutes']   # set, learned, map, guard: kept
    assert pick(cat, rd, {}, set(), new, now, 2)['inline'] == []   # a log shorter than the window: no inline (rule-data-driven)
    assert 'a.syncEveryMinutes' not in pick(cat, rd, {}, {'a.syncEveryMinutes'}, old, now, 2)['inline']   # changed once: kept


# ---- the board property, "changed" (owner 2026-12-10: a person's change only; the kit's own learner and setup writes are no change), secrets
def test_board_and_person_changed(monkeypatch, tmp_path, kitbag):
    st = kitbag.plugin('settings')
    assert [bool(st.check_value(k, v, via='ui', layer='user')) for k, v in (('kitTests.slots', 'auto'), ('kitTests.slots', 8), ('kitTests.slots', 1), ('kitTests.stableRuns', 'auto'))] == [False, False, True, True]
    assert 'a secret' in st.check_value('steps.custom.dbPassword', 'x') and not st.is_secret('steps.dev.precheck.SECRET', {'origin': 'step'})   # a step map's child names its secret
    assert 'at most 100' in st.check_value('supervise.ramActPct', 900) and not st.check_value('supervise.ramActPct', 85)
    assert 'not a regex' in st.check_value('mr.uiFilesRx', '(') and not st.check_value('mr.uiFilesRx', 'a(b)?')
    assert 'one of warn|block' in st.check_value('guard.layout', 'blok') and not st.check_value('guard.layout', 'Block')   # N222: a misspelled word
    assert 'one of cloud|local|mixed' in st.check_value('models.mode', 'lokal') and not st.check_value('models.mode', 'mixed')
    log = tmp_path / 'params-changes.jsonl'
    log.write_text(''.join(json.dumps({'key': k, 'who': w}) + '\n' for k, w in (('a', 'cli'), ('a', 'learner'), ('b', 'cli'), ('b', 'setup'))))
    monkeypatch.setattr(st, 'live_path', lambda name, create=False: str(log))
    lc = st.last_changes()
    assert (st.person_changed('machine', lc['a']), st.person_changed('machine', lc['b'])) == (True, False)   # setup rewrote b's value
    fr = {'board': {'hidden': ['c.map']}}
    c = lambda k, e=None, sp=None, lr=False: {'key': k, 'entry': e or {}, 'spec': sp, 'learned': lr}
    assert [st.board_of(x, fr) for x in (c('s.k', {'board': 'hidden'}), c('p.k', sp={'board': 'hidden'}), c('c.map'), c('c.other'), c('l.k', lr=True),
                                         c('l.shown', sp={'board': 'shown'}, lr=True))] == ['hidden', 'hidden', 'hidden', 'shown', 'hidden', 'shown']   # kit-tuned: hidden by default
    pc = st.person_changed
    assert [pc(ly) for ly in ('user', 'org', 'byRepo', 'byKind', 'pinned', 'default', 'learned')] == [True] * 5 + [False] * 2
    assert [pc('machine', w) for w in ({'who': 'learner'}, {'who': 'setup'}, None, {'who': 'owner-ui'}, {'who': 'cli'},
                                         {'who': 'learner', 'person': {'who': 'cli'}})] == [False, False, False, True, True, True]   # a learner line after a person's: still changed


# ---- plan P6: a kit-tuned key untouched 30+ days gets one cause (learny prep: counts + sidecar + kitty to-do)
def test_stale_pick(monkeypatch, tmp_path, capsys, kitbag):
    import datetime as dt
    pick = kitbag.plugin('settings').stale_pick
    now = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)
    d = lambda n: (now - dt.timedelta(days=n)).isoformat()
    cat = {k: {'learned': True} for k in ('a.src', 'a.run', 'a.small', 'a.fail', 'a.held', 'a.fresh', 'a.byhand', 'a.hr')} | {'a.person': {}, 'a.dead': {'learned': True}}
    pst = {'a.run': {'_': {'n': 9, 'obs': [[d(40), 1]], 'evalAt': d(1)}}, 'a.small': {'_': {'n': 3, 'obs': [[d(2), 1]], 'evalAt': d(1)}},
           'a.fail': {'_': {'n': 9, 'obs': [[d(2), 1]], 'evalAt': d(1), 'lastFail': d(3)}}, 'a.held': {'_': {'n': 9, 'obs': [[d(2), 1]], 'evalAt': d(1)}},
           'a.fresh': {'_': {'n': 0, 'changed': d(5)}}, 'a.hr': {'_': {'n': 9, 'obs': [], 'evalAt': d(1),   # rolled into hourly sketches: still observed
                                                                         'hr': {(now - dt.timedelta(days=20)).astimezone().strftime('%Y-%m-%dT%H:00'): {'5': 1}}}}}
    r = pick(cat, pst, {'a.byhand': {'at': d(3)}}, {'a.src', 'a.fresh', 'a.byhand'}, {'a.dead'}, now)
    assert r == {'nosrc': ['a.src'], 'norun': ['a.run'], 'learner': ['a.fail', 'a.small'], 'dead': ['a.dead']}   # held, fresh, changed by hand, person-owned: none
    cat = {k: {'learned': True} for k in ('g.kind.go', 'g.kind.web', 'r.rare', 'r.seen', 'r.new', 'r.mix')}   # a variant never built, rare paths, a source first read today
    pst = {'g.kind.web': {'_': {'n': 9, 'obs': [[d(1), 1]], 'evalAt': d(1)}}, 'r.new': {'_': {'n': 0, 'since': d(1), 'obs': [[d(1), 1]]}},
           'r.seen': {'_': {'n': 2, 'since': d(90), 'obs': [[d(65), 1]]}},
           'r.mix': {'a': {'n': 50, 'since': d(200), 'obs': [[d(1), 1]], 'evalAt': d(1), 'lastFail': d(2)}, 'b': {'since': d(3), 'obs': [[d(3), 1]]}}}   # a new context hides no failure
    rp = lambda first: pick(cat, pst, {}, set(), set(), now, 30, {'g.kind.'}, 60, first)
    assert (rp(now - dt.timedelta(days=40))['norun'], rp(now - dt.timedelta(days=70))['norun'], pick(cat, pst, {}, set(), set(), now)['norun']) == ([], ['r.rare', 'r.seen'], ['g.kind.go', 'r.rare', 'r.seen'])
    assert rp(now - dt.timedelta(days=40))['learner'] == ['r.mix']
    # plan T5 d, the weekly settings audit: a class per key, drift since the last audit, hidden keys in person docs
    au = kitbag.plugin('settings').audit_pick
    cat = {'t.k': {'learned': True}, 't.shown': {'learned': True}, 'b.k': {}, 'c.k': {}, 'd.k': {}, 'n.k': {}}
    bd = {'t.k': 'hidden', 't.shown': 'shown', 'b.k': 'hidden', 'c.k': 'shown', 'd.k': 'shown', 'n.k': 'shown'}
    docs = {'SETUP.md': 'set `t.k` and `c.k`\nkit-tuned: `kitbag.py settings explain b.k` `b.k`\n`b.k`\n`t.k`'}
    cls, found = au(cat, bd, {'d.k': '', 'c.k': 'x.py:1'}, docs, {})
    assert cls == {'t.k': 'A', 't.shown': 'A', 'b.k': 'B', 'c.k': 'C', 'd.k': 'D', 'n.k': 'C'}   # a key not scanned (judgement:) is read
    assert found == [('board', 't.shown', ''), ('doc-b', 'b.k', 'SETUP.md:3'), ('doc', 't.k', 'SETUP.md:1,SETUP.md:4')]   # no last audit: no new / moved; a B key: its own hint
    assert au(cat, bd, {'d.k': ''}, {}, {'t.k': 'A', 't.shown': 'A', 'b.k': 'C', 'c.k': 'C', 'd.k': 'C'})[1] == [('board', 't.shown', ''), ('moved', 'b.k', 'C -> B'), ('new', 'n.k', 'C')]   # to D: stale owns it
    st, lf = kitbag.plugin('settings'), kitbag.plugin('settings_lifecycle')   # once per days; a finding keeps its first-seen time (a judged ledger row stays judged)
    live = lf.live_path
    for n, v in (('live_path', lambda name, create=False: str(tmp_path / 'sa.json')), ('catalog', lambda: {'t.shown': {'key': 't.shown', 'learned': True, 'entry': {}, 'spec': {'board': 'shown'}}}),
                 ('facet_rules', lambda: {}), ('key_readers', lambda kit, keys: {})):
        monkeypatch.setattr(lf, n, v)   # audit reads them in kitbag_settings_lifecycle.py
    a1 = st.audit(7, now=now)
    assert a1['found'] == [{'kind': 'board', 'key': 't.shown', 'where': '', 'at': now.isoformat()}] and (s6 := st.audit(7, now=now + dt.timedelta(days=6)))['found'] == a1['found'] and 'skip' in s6   # a skipped week keeps the last findings
    assert st.audit(7, True, now + dt.timedelta(days=7))['found'][0]['at'] == now.isoformat() and 'skip' not in st.audit(7, now=now + dt.timedelta(days=7))   # a dry run writes nothing
    main = str(tmp_path / 'main')   # a kit worktree: audit, rows, stale and the dashboard read and write the main clone's .state
    monkeypatch.setattr(lf, 'live_path', live)
    monkeypatch.setattr(st, 'main_clone', lambda d: main)
    assert st.cmd_settings(['stale']) == 1 and st.kit_path('param-state', kit=main) in capsys.readouterr().err   # no main state: its path, exit 1
    st.audit(0, now=now)
    log = st.kit_path('params-changes', create=True, kit=main)
    with open(log, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'key': 't.shown', 'who': 'cli', 'at': now.isoformat()}) + '\n')
    assert osp.isfile(st.kit_path('settings-audit', kit=main)) and st.last_changes()['t.shown']['who'] == 'cli'
    from _kit import log as klog
    monkeypatch.setattr(klog, 'main_clone', lambda: main)
    assert klog.log_file('params-changes') == log and [r['who'] for r in klog.read_log(['params-changes'], now - dt.timedelta(days=1))] == ['cli']   # the writers and readers share the main clone's log
    early, pick0 = (now - dt.timedelta(days=1)).isoformat(), st.audit_pick

    def racing(*a):   # another audit saves while this one scans: its earlier first-seen stays
        with open(st.kit_path('settings-audit', kit=main), 'w', encoding='utf-8') as fh:
            json.dump({'at': early, 'found': [{'kind': 'board', 'key': 't.shown', 'at': early}]}, fh)
        return pick0(*a)
    monkeypatch.setattr(lf, 'audit_pick', racing)
    assert st.audit(0, now=now + dt.timedelta(days=9))['found'][0]['at'] == early


def test_code_reads_envy_opt_prefix(tmp_path, kitbag):
    """code_reads: envy's opt('<k>') reads localEnv.<k>, only under kitlib/envy/; a longer name (noopt) or an undotted key is no read."""
    files = {'kitlib/envy/lib/a.py': "x = config.opt('ports.base')\ny = opt(\"lanes.max\")\nz = noopt('no.read') + opt('flat')\n",
             'kitlib/other/b.py': "w = opt('ports.base')\n"}
    write_tree(tmp_path, files)
    got = {k: v for k, v in kitbag.plugin('settings').code_reads(str(tmp_path), list(files)).items() if k.startswith('localEnv.')}
    assert got == {'localEnv.ports.base': 'kitlib/envy/lib/a.py:1', 'localEnv.lanes.max': 'kitlib/envy/lib/a.py:2'}, got


def test_key_readers_bare_quoted_word_is_no_read(tmp_path, kitbag):
    """SET-NOREAD: a dict literal or compare naming the last word is no read; get('w') / ['w'] in a file naming the section is."""
    files = {'kitlib/a/x.py': "s = setting('supervise')\nA = {'publish': 1}\nif k == 'publish':\n    pass\n",
             'kitlib/b/y.py': "s = setting('supervise')\nv = s.get('output')\n"}
    write_tree(tmp_path, files)
    got = kitbag.plugin('settings').key_readers(str(tmp_path), ['supervise.publish', 'supervise.output'], list(files))
    assert got == {'supervise.publish': '', 'supervise.output': 'kitlib/b/y.py:2'}, got


def test_noread_judgement_and_family_rows(tmp_path, kitbag):
    """SET-NOREAD: a family row's 'judgement:' exempts its keys, a _readme's never; STEP-META: a family row has exactly one *."""
    ks, ex = kitbag.plugin('settings'), {'fam': {'a': {'k': 1}, 'b': {'k': 1}}, 'rd': {'_readme': 'judgement: docs only', 'z': 1}, 'docs': {'x': {'code': 1}}, 'nul': None, '_defaults': {'nul': 300}}
    desc = {'nul': 'cap; judgement: test', 'fam.*.k': 'x; judgement: why', 'docs.*.*': 'two stars', 'docs.*.code': 'one star'}
    write_tree(tmp_path, {'kitlib/crafty/kit.example.json': json.dumps(ex), 'kitlib/bossy/settings.desc.json': json.dumps({'desc': desc}),
                          'kitlib/bossy/settings.facets.json': json.dumps({'audiences': ['a'], 'kinds': ['k']})})
    noread = lambda: sorted(w for c, w, _ in ks.settings_check(str(tmp_path), [])[0] if c == 'SET-NOREAD')
    assert noread() == ['docs.x.code', 'rd.z']
    assert {x: ks._catalog(str(tmp_path))['nul'][x] for x in ('base', 'default')} == {'base': 'number', 'default': 300}   # a null sample: its _defaults row
    got = kitbag.settings_explain('nul', str(tmp_path))
    assert (got['winner'], got['value']) == ('kit', 300), got   # explain shows the catalog's default
    (tmp_path / 'kitlib/bossy/settings.desc.json').write_text(json.dumps({'desc': {**desc, 'fam.*.k': 'x'}}), encoding='utf-8')
    assert noread() == ['docs.x.code', 'fam.a.k', 'fam.b.k', 'rd.z']
    meta = [p for p in ks.meta_problems(str(tmp_path)) if 'not a setting' in p]
    assert len(meta) == 1 and 'desc.docs.*.*:' in meta[0] and 'one *' in meta[0], meta


def test_keys_rows_generated_and_kept(tmp_path, kitbag):
    """settings keys (dec-settings-2): a config key's Description and a group's text live in its settings-keys.md row and survive
    --write; a desc-file line for it moves in and is flagged; a _defaults-only key is a setting; a hand edit elsewhere is stale."""
    ks = kitbag.plugin('settings')
    write_tree(tmp_path, {'kitlib/crafty/kit.example.json': json.dumps({'g': {'a': 1, 'b': 'x|y'}, '_defaults': {'g': {'c': [2]}}}),
                          'kitlib/bossy/settings.desc.json': json.dumps({'desc': {'g.b': 'moved line'}}),
                          'kitlib/bossy/settings.facets.json': json.dumps({'audiences': ['a'], 'kinds': ['k']}),
                          ks.KEYS_MD: '# x\n\n## g\nGroup text.\n\nNames `topKey`.\n| Key | Default | Type | Description |\n|---|---|---|---|\n| `g.a` | 9 | n | Own \\| desc |\n'})
    k = str(tmp_path)
    cat = ks._catalog(k)
    assert (cat['g.a']['desc'], cat['g.c']['default'], cat['g.b']['desc']) == ('Own | desc', [2], 'moved line'), cat
    out = ks.render_keys(k)
    assert 'topKey' in kitbag.plugin('admin').config_doc_keys(k)[1]   # a key only a group's text names stays documented
    assert 'Group text.\n\nNames `topKey`.\n| Key' in out and '| `g.a` | 1 | number | Own \\| desc |' in out and '| `g.b` | "x\\|y" | string | moved line |' in out, out
    assert any('desc.g.b: a config key' in p for p in ks.meta_problems(k))
    assert 'stale' in ks.keys_stale(k)
    (tmp_path / ks.KEYS_MD).write_bytes(out.replace('\n', '\r\n').encode('utf-8'))
    ks._CAT.clear()
    assert ks.keys_stale(k) == ''   # CRLF checkout is no change
    (tmp_path / ks.KEYS_MD).write_text(out.replace('| number |', '| text |'), encoding='utf-8')
    ks._CAT.clear()
    assert 'stale' in ks.keys_stale(k)


def test_explain_map_merges_over_kit(kit_env, kitbag):
    """explain shows a merged map for a key its reader merges (budget.prices), the layer's own value for any other."""
    set_json(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), {'budget': {'prices': {'fable-5-2': [8, 40, 0.2, 10]}}})
    r = kitbag.settings_explain('budget.prices', kit_env)
    assert r['winner'] == 'machine (merged over kit)' and 'opus-5-5' in r['value'] and r['value']['fable-5-2'] == [8, 40, 0.2, 10], r


def test_default_drift_and_unit_spellings(tmp_path, kitbag):
    """SET-DEFAULT: a code fallback off the registry default (0 and `default-ok:` exempt); SET-UNIT: a time key spelt Min / Seconds over the baseline."""
    files = {'skills/x/a.py': "a = param('k.waitSec', 9)\nb = float(fparam('k.waitSec') or 5)\nc = param('k.waitSec') or 0\nd = param('k.waitSec', 9)   # default-ok: test\ne = param('k.other', 3)\n"}
    write_tree(tmp_path, files)
    ks = kitbag.plugin('settings')
    cat = {'k.waitSec': {'default': 5, 'unit': 's'}, 'k.other': {'default': 3}, 'k.setupMin': {'unit': 'min'}, 'k.patternMin': {'unit': 'count'}, 'k.pollSeconds': {}}
    assert [w for _, w, _ in ks.default_drift(str(tmp_path), cat, list(files))] == ['skills/x/a.py:1']
    assert ks.unit_spellings(cat, base=2) == [] and ks.unit_spellings(cat, base=None) == []
    got = ks.unit_spellings(cat, base=1)
    assert len(got) == 1 and 'k.pollSeconds, k.setupMin' in got[0][2], got


def test_legacy_names_and_dup_helpers(tmp_path, kitbag):
    """NAME-LEGACY: Verb-KitName words in Python over the baseline (tests skipped); NAME-DUP-HELPER: one body in two modules over the baseline."""
    body = 'def {}(xs):\n    """Doc {}."""\n    out = []\n    for x in xs:\n        out.append(x)\n    return out\n'
    files = {'kitlib/a.py': body.format('uniq', 1) + '# Get-KitParam reads it\n', 'kitlib/b.py': body.format('_uniq', 2) + 'x = "ConvertTo-KitLaneText"\n',
             'kitlib/tests/t.py': '# Get-KitParam\n'}
    write_tree(tmp_path, files)
    ks = kitbag.plugin('settings')
    assert ks.legacy_names(str(tmp_path), list(files), base=2) == [] and ks.legacy_names(str(tmp_path), list(files), base=None) == []
    got = ks.legacy_names(str(tmp_path), list(files), base=1)
    assert len(got) == 1 and got[0][0] == 'NAME-LEGACY' and got[0][2].startswith('2 '), got
    assert ks.dup_helpers(str(tmp_path), list(files), base=1) == []
    got = ks.dup_helpers(str(tmp_path), list(files), base=0)
    assert len(got) == 1 and 'kitlib/a.py:1 uniq = kitlib/b.py:1 _uniq' in got[0][2], got


def test_key_readers_index_forms(tmp_path, kitbag):
    """_build_reader_index + key_readers match quoted keys, member chains, index pairs, .get() chains, template middles, dynamic prefixes, and weak reads."""
    files = {
        'kitlib/a.py': "x = cfg.get('alpha').get('beta')\ny = c['gamma']['delta']\nz = obj.eps\nf'dyn.{k}'\n'docs.{x}.code'\n'weakName'\n",
        'kitlib/c/miss.py': "check = 1\nother = 'else'\n",   # a bare section word is no read
    }
    write_tree(tmp_path, files)
    ks = kitbag.plugin('settings')
    got = ks.key_readers(str(tmp_path), ['alpha.beta', 'gamma.delta', 'obj.eps', 'dyn.sub', 'docs.api.code', 'obj.weakName', 'never.seen', 'check.waitSec', 'check.nope'], list(files))
    assert got == {
        'alpha.beta': 'kitlib/a.py:1', 'gamma.delta': 'kitlib/a.py:2', 'obj.eps': 'kitlib/a.py:3',
        'dyn.sub': 'kitlib/a.py:4', 'docs.api.code': 'kitlib/a.py:5', 'obj.weakName': 'kitlib/a.py:6', 'never.seen': '',
        'check.waitSec': '', 'check.nope': '',
    }


def test_settings_check_names_a_bad_value_in_a_layer_file(kitbag, tmp_path, monkeypatch):
    sc = kitbag.plugin('settings_check')
    vals = {'mr': {'uiFilesRx': '('}, 'supervise': {'ramActPct': 900}}
    monkeypatch.setattr(sc, 'config_layers', lambda _: [('machine', vals)])
    got = sorted(p[1] for p in sc.settings_check(str(tmp_path), files=[])[0] if p[0] == 'SET-VALUE')
    assert got == ['machine layer mr.uiFilesRx', 'machine layer supervise.ramActPct']


def test_every_key_the_code_reads_by_name_has_a_reference_row():
    """N284: settings-keys.md promises every key. A literal setting('x') / opt('x') read needs its row, a sub-key row or a parent's."""
    md = open(osp.join(SRC, 'skills', 'crafty', 'references', 'settings-keys.md'), encoding='utf-8').read()
    rows = set(re.findall(r'(?m)^\| `([^`]+)`', md))
    with open(osp.join(SRC, 'kitlib', 'bossy', 'settings.facets.json'), encoding='utf-8') as fh:
        rows |= set(json.load(fh)['skip'])
    readers = (('', r"""\bsetting\(\s*['"]([a-z]\w*(?:\.\w+)*)['"]"""), ('localEnv.', r"""(?<![\w.])opt\(\s*['"]([\w.]+)['"],"""))
    missing = set()
    for top, dirs, files in os.walk(osp.join(SRC, 'kitlib')):
        dirs[:] = [d for d in dirs if d != 'tests']
        for f in files:
            if not f.endswith('.py'):
                continue
            t = open(osp.join(top, f), encoding='utf-8', errors='replace').read()
            for head, rx in readers:
                if head and osp.basename(osp.dirname(top)) != 'envy' and osp.basename(top) != 'envy':
                    continue
                for k in (head + m for m in re.findall(rx, t)):
                    if not any(k == r or k.startswith(r + '.') or r.startswith(k + '.') for r in rows):
                        missing.add(k)
    assert not missing, sorted(missing)


def test_a_setting_with_an_empty_default_has_a_type(kitbag, monkeypatch):   # N214: the text "six" for keepFreeGB stopped the build gate
    sc, st = kitbag.plugin('settings_check'), kitbag.plugin('settings')
    assert [k for k, c in st.catalog().items() if c['base'] == 'any'] == [] and set(st.facet_rules()['emptyTypes']) <= {k for k, c in st.catalog().items() if 'also' in c}
    bad = {'gate': {'keepFreeGB': 'six'}, 'pool': {'names': 'a'}, 'org': {'repo': ['x']}, 'stack': {'presets': 'x'}, 'localEnv': {'idle': {'enabled': 'false'}}, 'tests': {'e2e': [1]}, 'cleanup': {'maxBrowserProfiles': 'two'}, 'idle': {'graceMinutes': [2]}, 'storage': {'actHours': True}}
    good = {'gate': {'keepFreeGB': 6}, 'localEnv': {'keepFreeGB': None}, 'stack': {'presets': False}, 'deploy': {'hold': 'x'}, 'qa': {'holdCauses': ['x']}, 'supervise': {'osTimer': True}}
    for vals, n in ((bad, 9), (good, 0)):   # a hand-edited file and `settings set` say the same
        monkeypatch.setattr(sc, 'config_layers', lambda _, v=vals: [('machine', v)])
        assert len([p for p in sc.settings_check(SRC, files=[])[0] if p[0] == 'SET-VALUE']) == n
        said = [st.check_value(k, st.cfg_at(vals, k), via='ui') for k in (f'{a}.{b}' + '.enabled' * (b == 'idle') for a, kv in vals.items() for b in kv)]
        assert [' the key takes a ' in x or ' is not a number' in x for x in said] == [n > 0] * len(said), said
    monkeypatch.setattr(st, 'config_layers', lambda _: [('machine', {'localEnv': {'defaults': {'services': ['a']}}})])   # a map of fields: a sibling sets no type
    assert (st.check_value('localEnv.defaults.db', {'engine': 'x'}), 'its entries take a list' in st.check_value('localEnv.defaults.services', 'x')) == ('', True)


def test_a_text_as_browser_profile_count_keeps_the_default(monkeypatch):   # every script loads this config: it must not stop them
    from _kit import config
    real = config.setting
    for v, n in (('two', 4), ('7', 7), (7.0, 7), (-1, -1), ('\u00b2', 4), (0, 0), (None, 4)):
        monkeypatch.setattr(config, 'setting', lambda k, d=None, *a, v=v: v if k == 'cleanup.maxBrowserProfiles' else real(k, d, *a))
        config.reload()
        assert config.conf().max_browser_profiles == n, v
    monkeypatch.undo()
    config.reload()
