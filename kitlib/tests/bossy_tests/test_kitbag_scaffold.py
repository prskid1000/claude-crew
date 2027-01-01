"""scaffold: kitbag.py new / rename / remove (agent, event, adr, skill, adapter, config-key) and bundle on one throw-away git copy
of the kit (a module fixture); each part's case runs its whole lifecycle, so no case needs another to run first.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-scaffold. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, shutil, subprocess, sys
import os.path as osp
from pathlib import Path

import pytest

from helpers import git, run_workflow, write_tree


@pytest.fixture(scope='module')
def kc(module_git_kit):
    return module_git_kit


def kb(kc, *args):   # the caller's env, not entry's clean one: L120 needs this run's CLAUDE_RUNTIME and KIT_FLOW_CACHE_RO
    return subprocess.run([sys.executable, '-X', 'utf8', osp.join(kc, 'kitlib', 'bossy', 'kitbag.py'), *args], capture_output=True, text=True, encoding='utf-8', cwd=kc)


def manifest(kc):
    return json.loads(Path(kc, 'kitlib', 'crafty', 'kit.example.json').read_text(encoding='utf-8'))['_manifest']


def text(kc, rel):
    return Path(kc, rel).read_text(encoding='utf-8')


def test_table_rows_skips_each_tables_header(kitbag):
    two = '| # | C | T |\n|---|---|---|\n| R1 | a | b |\n\n### More\n\n| # | C | T |\n|---|---|---|\n| R9 | c | d |\n'
    assert [r[0] for r in kitbag.table_rows(two)] == ['R1', 'R9']   # the second header and separator skipped
    assert kitbag.table_rows('| a | b |\n|---|---|\n| `x\\|y` | z |\n') == [['`x|y`', 'z']]   # an escaped pipe stays in its cell


@pytest.mark.real
def test_agent_new_rename_remove(kc, kitbag):
    """One lifecycle: new (kit_tests.py still compiles; lint TODO-STUB holds the stub), rename (every reference), remove."""
    kb(kc, 'new', 'agent', 'zappy', '--skill', 'crafty')
    k, found = kitbag, []
    compile(text(kc, 'kitlib/tests/kit_tests.py'), 'kit_tests.py', 'exec')
    k.registry_lint(k.load(kc), lambda code, where, msg: found.append(code))   # lint's TODO-STUB rule in-process (a whole lint run: test_bundle)
    assert osp.isfile(osp.join(kc, 'agents', 'zappy.md')) and manifest(kc)['agents'].get('zappy')
    assert re.search(r'\| R\d+ \| TODO\(new\).*`zappy` agent', text(kc, 'ROUTER.md')) and 'TODO-STUB' in found
    stub = type('K', (), {'dir': kc, 'files': ['agents/zappy.md'], 'texts': {'agents/zappy.md': text(kc, 'agents/zappy.md')}})()
    assert not [w for w in k.plugin('note').doc_warns(stub) if w[0] == 'AGENT-BLOCK']   # the stub is the standard's block order
    with open(osp.join(kc, 'skills', 'crafty', 'references', 'templates.md'), 'a', encoding='utf-8') as fh:
        fh.write('\nsee last-zappys and zappy-stamp')
    kb(kc, 'rename', 'agent', 'zappy', 'zippy')
    assert osp.isfile(osp.join(kc, 'agents', 'zippy.md')) and not osp.exists(osp.join(kc, 'agents', 'zappy.md'))
    assert manifest(kc)['renamed']['zappy'] == 'zippy'
    assert 'see last-zippys and zippy-stamp' in text(kc, 'skills/crafty/references/templates.md') and '`zippy` agent' in text(kc, 'ROUTER.md')
    assert re.search(r'(?m)^tools: .+', text(kc, 'agents/zippy.md'))
    kb(kc, 'remove', 'agent', 'zippy')
    assert not osp.exists(osp.join(kc, 'agents', 'zippy.md')) and not manifest(kc)['agents'].get('zippy') and 'zippy' not in text(kc, 'ROUTER.md')


@pytest.mark.real
def test_config_key_new_rename_remove(kc, kitbag):
    """config-key edits are span edits (the example's layout stays byte for byte); rename also moves the key in the layer file that holds it."""
    ex, loc = Path(kc, 'kitlib', 'crafty', 'kit.example.json'), Path(kc, 'skills', 'crafty', 'kit.local.json')
    before = ex.read_bytes()
    assert kb(kc, 'new', 'config-key', 'zeta.zapKey').returncode == 0
    assert json.loads(ex.read_text(encoding='utf-8'))['zeta'] == {'zapKey': kitbag.TODO + ': the default'}
    keys = Path(kc, 'skills', 'crafty', 'references', 'settings-keys.md')
    assert f'| `zeta.zapKey` | "{kitbag.TODO}: the default" | string | {kitbag.TODO}: what it changes' in keys.read_text(encoding='utf-8')   # its row, regenerated
    loc.write_text(json.dumps({'gitHost': 'git.test', 'zeta': {'zapKey': 5}}, indent=2), encoding='utf-8')
    r = kb(kc, 'rename', 'config-key', 'zeta.zapKey', 'zeta.zipKey')
    assert json.loads(loc.read_text(encoding='utf-8'))['zeta'] == {'zipKey': 5} and 'migrated skills' in r.stdout, r.stdout + r.stderr
    assert json.loads(text(kc, 'kitlib/bossy/params.registry.json'))['_renamed']['zeta.zapKey'] == 'zeta.zipKey'   # settings migrate: other clones
    assert f'| `zeta.zipKey` |' in keys.read_text(encoding='utf-8') and '`zeta.zapKey`' not in keys.read_text(encoding='utf-8')
    kb(kc, 'remove', 'config-key', 'zeta')
    assert ex.read_bytes() == before and kb(kc, 'remove', 'config-key', 'zeta').returncode != 0 and '`zeta.' not in keys.read_text(encoding='utf-8')
    sc, f = kitbag.plugin('scaffold'), Path(kc, 'skills', 'crafty', 'kit.personal.local.json')   # in process: BOM, CRLF, a brace in a string
    f.write_bytes('\ufeff{\r\n  "a": { "x": 1, "y": [1, {"z": "}"}] },\r\n  "n": null,\r\n  "_manifest": {"k": 1}\r\n}\r\n'.encode('utf-8'))
    assert str(f) in sc._layer_files(kc) and sc._edit_key(str(f), 'a.q.r', 'add', 3) and sc._edit_key(str(f), 'top', 'add', 0)
    assert not sc._edit_key(str(f), 'a.x.w', 'add', 0) and sc._edit_key(str(f), 'a.q', 'rename', new='p') and sc._edit_key(str(f), 'a.x', 'remove')
    assert not sc._edit_key(str(f), 'a.y', 'rename', new='p') and sc._edit_key(str(f), 'n', 'rename', new='m')   # a taken name refused; null is a key
    assert sc._edit_key(str(f), 'a.p.r', 'remove') and sc._has_key(sc._read_json(str(f)), ['m'])   # an only member leaves an empty {}
    assert f.read_bytes() == '\ufeff{\r\n  "a": { "y": [1, {"z": "}"}], "p": {} },\r\n  "m": null,\r\n  "top": 0,\r\n  "_manifest": {"k": 1}\r\n}\r\n'.encode('utf-8')
    f.unlink()


@pytest.mark.real
def test_rename_event_and_adr(kc):
    ev = manifest(kc)['events']
    e1, e2 = ev[-1], f'E{int(ev[-1][1:]) + 1}'
    kb(kc, 'rename', 'event', e1, e2)
    kb(kc, 'new', 'adr', 'Budget per agent')
    m = manifest(kc)
    assert e2 in m['events'] and e1 not in m['events'] and re.search(rf'\|\s*{e2}\s*\|', text(kc, 'skills/bossy/SKILL.md'))
    adr = [f for f in os.listdir(osp.join(kc, 'notes')) if f.endswith('-budget-per-agent.md')]
    assert adr and re.search(r'kind: decision\n(?:.*\n)*\d{4}-\d\d-\d\d Budget per agent: context TODO\(new\)', text(kc, f'notes/{adr[0]}'))
    again = kb(kc, 'new', 'adr', 'Budget per agent')   # a filled record is never written over
    assert again.returncode and 'already exists' in again.stderr


@pytest.mark.real
def test_remove_empty_skill_refused(kc):
    count = lambda: sum(len(f) for _, _, f in os.walk(osp.join(kc, 'skills')))
    n = count()
    assert kb(kc, 'remove', 'skill', '').returncode != 0 and count() == n


@pytest.mark.real
def test_new_adapter_stubs_every_verb_in_the_kind_file(kc):
    """new adapter: the kind's file registers the name in its own form (every verb a stub that raises), parity.json lists it."""
    pj = osp.join(kc, 'kitlib', 'crafty', 'parity.json')
    kb(kc, 'new', 'adapter', 'secret-store', 'vaultx')
    assert json.loads(Path(pj).read_text(encoding='utf-8'))['adapters']['secret-store']['names'] == 'file env keychain command vaultx'
    src = text(kc, 'kitlib/_kit/vendors/secret_store.py')
    assert re.search(r"\nadapters\.register\('secret-store', 'vaultx', \{\n    'get': _secret_store_vaultx_todo,\n\}\)\n$", src)
    compile(src, 'secret_store.py', 'exec')
    assert kb(kc, 'new', 'adapter', 'device', 'x').returncode != 0   # its file keeps no registry: refused, nothing written


@pytest.mark.smoke
@pytest.mark.real   # the area's whole `kitbag.py lint` run (wiring: plugins' lint hooks, exit code, output)
def test_bundle_check_flags_and_rebuilds_stale(kc):
    srcs = sorted(Path(kc, 'workflows', 'buildy').glob('*.js'), key=lambda p: int(re.sub(r'^p(\d+).*', r'\1', p.name)))
    assert kb(kc, 'bundle', '--check').returncode == 0
    with open(srcs[-1], 'ab') as fh:
        fh.write(b'// bundle test marker\n// a CRLF line\r\n')   # one CRLF line: the bundle stays all LF
    chk = kb(kc, 'bundle', '--check')
    assert re.search(r'STALE workflows/buildy\.js', chk.stdout + chk.stderr)
    assert not osp.exists(osp.join(os.environ['CLAUDE_RUNTIME'], 'cache', 'kit-flow-model.json'))   # conftest pytest_configure: a git test kit's lint reads the flow cache, writes none
    with open(srcs[-1], 'ab') as fh:   # a function declared twice: node --check passes, the module run fails
        fh.write(b'function DUPX() {}\nfunction DUPX() {}\n')
    kb(kc, 'bundle')
    other = Path(kc, 'workflows', 'testy', 'p2-run.js')
    was = other.read_bytes()
    other.write_bytes(was + b'// stale\n')
    lint = kb(kc, 'lint', '--no-flow').stdout   # one whole lint (20 s) finds both
    other.write_bytes(was)
    assert re.search(r'WF-DUP-DECL\s+workflows/buildy\.js', lint) and re.search(r'BUNDLE-STALE\s+workflows/testy\.js', lint)
    with open(srcs[-1], 'rb') as fh:
        keep = fh.read().replace(b'function DUPX() {}\nfunction DUPX() {}\n', b'')
    Path(srcs[-1]).write_bytes(keep)
    kb(kc, 'bundle')
    assert kb(kc, 'bundle', '--check').returncode == 0
    bundle = Path(kc, 'workflows', 'buildy.js').read_bytes().decode('utf-8')
    if shutil.which('node'):
        assert subprocess.run(['node', '--check', osp.join(kc, 'workflows', 'buildy.js')], capture_output=True).returncode == 0
    body = re.sub(r'(?m)^// GENERATED by kitbag\.py bundle[^\n]*\n// Sections:[^\n]*\n(?://   L[^\n]*\n)*', '', bundle)
    src = [p.read_bytes().decode('utf-8') for p in srcs]   # the shared helpers sit between the meta source and the rest
    prelude = re.sub(r'(?m)^// Sections:[^\n]*\n', '', Path(kc, 'workflows', '_shared', 'prelude.js').read_text(encoding='utf-8'), count=1)   # one map: the bundle's
    joined = (src[0] + prelude + ''.join(src[1:])).replace('\r\n', '\n')
    joined = re.sub(r'\Aconst meta', 'export const meta', joined)   # p1's meta is exported only in the bundle
    assert '// bundle test marker' in bundle and '\r' not in bundle and body == joined and 'export const meta' not in srcs[0].read_text(encoding='utf-8')
    with open(Path(kc, 'workflows', 'learny.js'), 'ab') as fh:   # an alias (_manifest.workflows.<w>.aliases): its target's copy under the old name
        fh.write(b'// alias test marker\n')
    assert 'STALE workflows/tidy.js: differs from its target workflows/learny.js' in kb(kc, 'bundle', '--check').stdout
    kb(kc, 'bundle')
    old = text(kc, 'workflows/tidy.js')
    assert kb(kc, 'bundle', '--check').returncode == 0 and old.endswith('// alias test marker\n') and "name: 'tidy'," in old and 'whenToUse: \'Only a caller' in old
    assert '-Script tidy.js' in old and '-Script learny.js' not in old   # launch pairs its records by the file it ran
    with open(Path(kc, 'workflows', '_shared', 'prelude.js'), 'a', encoding='utf-8') as fh:   # a one-file workflow's shared section follows the prelude
        fh.write('// shared test marker\n')
    assert re.search(r'STALE workflows/learny\.js: its shared section', kb(kc, 'bundle', '--check').stdout)
    kb(kc, 'bundle')
    one = text(kc, 'workflows/learny.js')
    assert kb(kc, 'bundle', '--check').returncode == 0 and one.index('// shared test marker') < one.index('// ---- args:') and one.count('Sections:') == 1
    with open(Path(kc, 'workflows', '_shared', 'prelude.js'), 'a', encoding='utf-8') as fh:   # a second marker would grow every refill: refused
        fh.write('// ---- more: x\n')
    kb(kc, 'bundle')
    assert text(kc, 'workflows/learny.js') == one and 'STALE workflows/_shared/prelude.js: holds 2' in kb(kc, 'bundle', '--check').stdout


def test_port_target_names_a_missing_function(tmp_path, kitbag):
    """PORT-TARGET: a 'pkg.mod:fn' lookup (literal or f'{CONST}:fn') the module does not define; ref-ok lines skip."""
    sc = kitbag.plugin('scaffold')
    Path(tmp_path, 'kitlib', 'bossy', 'lib').mkdir(parents=True)
    Path(tmp_path, 'kitlib', 'bossy', 'lib', 'usage.py').write_text('X = 1\ndef model_note():\n    pass\n', encoding='utf-8')
    src = "US = 'bossy.lib.usage'   # a comment\na = need(f'{US}:get_model_note')\nb = need('bossy.lib.usage:model_note')\nc = 'bossy.lib.usage:gone'  # ref-ok: x\n"
    assert [p[1] for p in sc.port_targets(str(tmp_path), 'skills/x.py', src)] == ['skills/x.py:2']
    # a tuple loop, a local module variable and a def _w(name) wrapper
    src = ("def _w(name):\n    return util.need(f'bossy.lib.usage:{name}')\n"
           "a, b = (need(f'bossy.lib.usage:{x}') for x in ('model_note', 'old_x'))\n"
           "def f():\n    us = 'bossy.lib.usage'\n    need(f'{us}:old_y')\n    _w('old_z')\n    _w('model_note')\n")
    assert [p[1] for p in sc.port_targets(str(tmp_path), 'skills/x.py', src)] == ['skills/x.py:3', 'skills/x.py:6', 'skills/x.py:7']


@pytest.mark.real
def test_refs_rewrite_keeps_ref_ok_lines(tmp_path, kitbag):
    """refs --apply: a line carrying ref-ok: is never rewritten (spec.py names spec.mjs on purpose)."""
    sc = kitbag.plugin('scaffold')
    rules = ([(re.compile(r'x\.mjs'), 'x.py', None)], [], [], None, None, [])   # ref-ok: test vector
    new, _ = sc.ref_rewrite(str(tmp_path), {}, 'a.md', 'run x.mjs\r\nkeep x.mjs # ref-ok: js\r\nrun x.mjs\r\n', rules)
    assert new == 'run x.py\r\nkeep x.mjs # ref-ok: js\r\nrun x.py\r\n'
    real = json.loads(Path(__file__).parents[2].joinpath('bossy', 'py-port-map.json').read_text(encoding='utf-8'))   # the shipped map: node stays for a product repo's scripts
    prod = 'node scripts/copy-vendor-assets.mjs && node b.js && node c.cjs'   # ref-ok: test vector
    assert sc.ref_rewrite(str(tmp_path), real, 'a.md', prod, sc._ref_rules(str(tmp_path), real), have=set())[0] == prod
    assert sc.ref_rewrite(str(tmp_path), real, 'a.md', 'node skills/pokey/browser.mjs x', sc._ref_rules(str(tmp_path), real), have=set())[0].startswith('python -X utf8 ')   # ref-ok: test vector
    for d in (tmp_path, tmp_path / 'org'):   # local=True: git-ignored files and a nested repo's (the org layer), never runtime output
        d.mkdir(exist_ok=True)
        subprocess.run(['git', 'init', '-q', str(d)], check=True)
    write_tree(tmp_path, {'.gitignore': '*.local.*\n/org/\n/.state/\n', 'a.md': 'a', 'b.local.md': 'b', '.state/c.md': 'c', 'org/r.md': 'r'})
    git(tmp_path, 'add', '.gitignore', 'a.md')
    git(tmp_path / 'org', 'add', 'r.md')
    assert sc.ref_files(str(tmp_path), {}) == ['.gitignore', 'a.md']
    assert sorted(sc.ref_files(str(tmp_path), {}, True)) == ['.gitignore', 'a.md', 'b.local.md', 'org/r.md']


def test_entry_verbs_forms(kitbag):
    """_entry_verbs: every VERBS form (literal, update(), subscript, dict comprehension) in statement order; a later one wins."""
    text = ("VERBS = {'a': 'x:a', 'b': 'pending:core'}\nVERBS.update({'c': 'x:c'}, d='x:d')\nVERBS['b'] = 'x:b'\n"
            "OTHER = {'z': 'pending:no'}\nOTHER['y'] = 'pending:no'\n")
    ev = kitbag.plugin('scaffold')._entry_verbs
    assert ev(text) == {'a': 'x:a', 'b': 'x:b', 'c': 'x:c', 'd': 'x:d'}, ev(text)
    assert ev("VERBS = {v: 'pending:env' for v in ('e', 'f')}\n") == {'e': 'pending:env', 'f': 'pending:env'}


@pytest.mark.real
def test_new_workflow_refuses_a_relative_kitdir(kc, kitbag):
    assert kb(kc, 'new', 'workflow', 'zapflow').returncode == 0
    f = osp.join(kc, 'workflows', 'zapflow.js')
    bad = run_workflow(f, {'kitDir': 'x/.claude'}, {})
    ok = run_workflow(f, {'kitDir': '/ws/.claude'}, {'run': {'ok': True, 'summary': 's'}})
    git(kc, 'checkout', '--', '.')
    git(kc, 'clean', '-fdq')
    assert 'args.kitDir is relative (x/.claude)' in bad.get('error', '') and not bad['calls'], bad
    assert ok['result']['ok'] and '/ws/.claude' in ok['calls'][0]['prompt'], ok
