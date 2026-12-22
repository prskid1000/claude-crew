"""scaffold: kitbag.py new / rename / remove (agent, event, adr, skill, adapter, config-key) and bundle on one throw-away git copy
of the kit (a module fixture); each part's case runs its whole lifecycle, so no case needs another to run first.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-scaffold. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, shutil, subprocess, sys
import os.path as osp
from pathlib import Path

import pytest

from conftest import SRC, copy_kit
from helpers import git, kit_import_path, save_git_repo


@pytest.fixture(scope='module')
def kc(tmp_path_factory):
    base = tmp_path_factory.mktemp('scaffold') / '.claude'
    copy_kit(str(base))   # copies, never store links: rename rewrites kit .py files
    git(base, 'init', '-q', '-b', 'main')
    objects = subprocess.run(['git', '-C', SRC, 'rev-parse', '--path-format=absolute', '--git-common-dir'], capture_output=True, text=True, check=True).stdout.strip()
    with open(osp.join(base, '.git', 'objects', 'info', 'alternates'), 'w', encoding='utf-8', newline='\n') as fh:   # add writes only blobs the source lacks
        fh.write(osp.join(objects, 'objects').replace('\\', '/') + '\n')
    for a in (['add', '-A'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'feat: base']):
        git(base, *a)
    return str(base)


def kb(kc, *args):
    return subprocess.run([sys.executable, '-X', 'utf8', osp.join(kc, 'kitlib', 'bossy', 'kitbag.py'), *args], capture_output=True, text=True, encoding='utf-8', cwd=kc)


def manifest(kc):
    return json.loads(Path(kc, 'kitlib', 'crafty', 'kit.example.json').read_text(encoding='utf-8'))['_manifest']


def text(kc, rel):
    return Path(kc, rel).read_text(encoding='utf-8')


def kitbag_mod():
    import importlib
    kit_import_path('bossy')
    return importlib.import_module('kitbag')


def test_table_rows_skips_each_tables_header():
    two = '| # | C | T |\n|---|---|---|\n| R1 | a | b |\n\n### More\n\n| # | C | T |\n|---|---|---|\n| R9 | c | d |\n'
    assert [r[0] for r in kitbag_mod().table_rows(two)] == ['R1', 'R9']   # the second header and separator skipped


def test_agent_new_rename_remove(kc):
    """One lifecycle: new (kit_tests.py still compiles; lint TODO-STUB holds the stub), rename (every reference), remove."""
    kb(kc, 'new', 'agent', 'zappy', '--skill', 'crafty')
    k, found = kitbag_mod(), []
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


def test_config_key_new_rename_remove(kc):
    """config-key edits are span edits (the example's layout stays byte for byte); rename also moves the key in the layer file that holds it."""
    ex, loc = Path(kc, 'kitlib', 'crafty', 'kit.example.json'), Path(kc, 'skills', 'crafty', 'kit.local.json')
    before = ex.read_bytes()
    assert kb(kc, 'new', 'config-key', 'zeta.zapKey').returncode == 0
    assert json.loads(ex.read_text(encoding='utf-8'))['zeta'] == {'zapKey': kitbag_mod().TODO + ': the default'}
    loc.write_text(json.dumps({'gitHost': 'git.test', 'zeta': {'zapKey': 5}}, indent=2), encoding='utf-8')
    r = kb(kc, 'rename', 'config-key', 'zeta.zapKey', 'zeta.zipKey')
    assert json.loads(loc.read_text(encoding='utf-8'))['zeta'] == {'zipKey': 5} and 'migrated skills' in r.stdout, r.stdout + r.stderr
    assert json.loads(text(kc, 'kitlib/bossy/params.registry.json'))['_renamed']['zeta.zapKey'] == 'zeta.zipKey'   # settings migrate: other clones
    kb(kc, 'remove', 'config-key', 'zeta')
    assert ex.read_bytes() == before and kb(kc, 'remove', 'config-key', 'zeta').returncode != 0
    sc, f = kitbag_mod().plugin('scaffold'), Path(kc, 'skills', 'crafty', 'kit.personal.local.json')   # in process: BOM, CRLF, a brace in a string
    f.write_bytes('\ufeff{\r\n  "a": { "x": 1, "y": [1, {"z": "}"}] },\r\n  "n": null,\r\n  "_manifest": {"k": 1}\r\n}\r\n'.encode('utf-8'))
    assert str(f) in sc._layer_files(kc) and sc._edit_key(str(f), 'a.q.r', 'add', 3) and sc._edit_key(str(f), 'top', 'add', 0)
    assert not sc._edit_key(str(f), 'a.x.w', 'add', 0) and sc._edit_key(str(f), 'a.q', 'rename', new='p') and sc._edit_key(str(f), 'a.x', 'remove')
    assert not sc._edit_key(str(f), 'a.y', 'rename', new='p') and sc._edit_key(str(f), 'n', 'rename', new='m')   # a taken name refused; null is a key
    assert sc._edit_key(str(f), 'a.p.r', 'remove') and sc._has_key(sc._read_json(str(f)), ['m'])   # an only member leaves an empty {}
    assert f.read_bytes() == '\ufeff{\r\n  "a": { "y": [1, {"z": "}"}], "p": {} },\r\n  "m": null,\r\n  "top": 0,\r\n  "_manifest": {"k": 1}\r\n}\r\n'.encode('utf-8')
    f.unlink()


def test_rename_event_and_adr(kc):
    ev = manifest(kc)['events']
    e1, e2 = ev[-1], f'E{int(ev[-1][1:]) + 1}'
    kb(kc, 'rename', 'event', e1, e2)
    kb(kc, 'new', 'adr', 'Budget per agent')
    m = manifest(kc)
    assert e2 in m['events'] and e1 not in m['events'] and re.search(rf'\|\s*{e2}\s*\|', text(kc, 'skills/bossy/SKILL.md'))
    adr = [f for f in os.listdir(osp.join(kc, 'notes')) if f.endswith('-budget-per-agent.md')]
    assert adr and re.search(r'kind: decision\n(?:.*\n)*\d{4}-\d\d-\d\d Budget per agent: context TODO\(new\)', text(kc, f'notes/{adr[0]}'))


def test_remove_empty_skill_refused(kc):
    count = lambda: sum(len(f) for _, _, f in os.walk(osp.join(kc, 'skills')))
    n = count()
    assert kb(kc, 'remove', 'skill', '').returncode != 0 and count() == n


@pytest.mark.xfail(strict=True, reason='awaiting refs porter: new adapter writes adapters/<name>.py after the switch (today _kit/vendors/secret_store.py)')
def test_new_adapter(kc):
    pj = osp.join(kc, 'kitlib', 'crafty', 'parity.json')
    kb(kc, 'new', 'adapter', 'secret-store', 'vaultx')
    assert json.loads(Path(pj).read_text(encoding='utf-8'))['adapters']['secret-store']['names'] == 'file env keychain command vaultx'
    assert re.search(r"Register-KitAdapter 'secret-store' 'vaultx'|register\('secret-store', 'vaultx'", text(kc, 'kitlib/_kit/vendors/secret_store.py'))


@pytest.mark.real   # the area's whole `kitbag.py lint` run (wiring: plugins' lint hooks, exit code, output)
def test_bundle_check_flags_and_rebuilds_stale(kc):
    srcs = sorted(Path(kc, 'workflows', 'buildy').glob('*.js'), key=lambda p: int(re.sub(r'^p(\d+).*', r'\1', p.name)))
    assert kb(kc, 'bundle', '--check').returncode == 0
    with open(srcs[-1], 'ab') as fh:
        fh.write(b'// bundle test marker\n// a CRLF line\r\n')   # one CRLF line: the bundle stays all LF
    chk = kb(kc, 'bundle', '--check')
    assert re.search(r'STALE workflows/buildy\.js', chk.stdout + chk.stderr) and re.search(r'BUNDLE-STALE\s+workflows/buildy\.js', kb(kc, 'lint', '--no-flow').stdout)
    assert not osp.exists(osp.join(os.environ['CLAUDE_RUNTIME'], 'cache', 'kit-flow-model.json'))   # conftest pytest_configure: a git test kit's lint reads the flow cache, writes none
    with open(srcs[-1], 'ab') as fh:   # a function declared twice: node --check passes, the module run fails
        fh.write(b'function DUPX() {}\nfunction DUPX() {}\n')
    kb(kc, 'bundle')
    assert re.search(r'WF-DUP-DECL\s+workflows/buildy\.js', kb(kc, 'lint', '--no-flow').stdout)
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
    joined = (src[0] + Path(kc, 'workflows', '_shared', 'prelude.js').read_text(encoding='utf-8') + ''.join(src[1:])).replace('\r\n', '\n')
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
    assert kb(kc, 'bundle', '--check').returncode == 0 and one.index('// shared test marker') < one.index('// ---- args:')
    with open(Path(kc, 'workflows', '_shared', 'prelude.js'), 'a', encoding='utf-8') as fh:   # a second marker would grow every refill: refused
        fh.write('// ---- more: x\n')
    kb(kc, 'bundle')
    assert text(kc, 'workflows/learny.js') == one and 'STALE workflows/_shared/prelude.js: holds 2' in kb(kc, 'bundle', '--check').stdout


def test_port_target_names_a_missing_function(tmp_path):
    """PORT-TARGET: a 'pkg.mod:fn' lookup (literal or f'{CONST}:fn') the module does not define; ref-ok lines skip."""
    import importlib
    kit_import_path('bossy')
    sc = importlib.import_module('kitbag').plugin('scaffold')
    Path(tmp_path, 'kitlib', 'bossy', 'lib').mkdir(parents=True)
    Path(tmp_path, 'kitlib', 'bossy', 'lib', 'usage.py').write_text('X = 1\ndef model_note():\n    pass\n', encoding='utf-8')
    src = "US = 'bossy.lib.usage'   # a comment\na = need(f'{US}:get_model_note')\nb = need('bossy.lib.usage:model_note')\nc = 'bossy.lib.usage:gone'  # ref-ok: x\n"
    assert [p[1] for p in sc.port_targets(str(tmp_path), 'skills/x.py', src)] == ['skills/x.py:2']
    # a tuple loop, a local module variable and a def _w(name) wrapper
    src = ("def _w(name):\n    return util.need(f'bossy.lib.usage:{name}')\n"
           "a, b = (need(f'bossy.lib.usage:{x}') for x in ('model_note', 'old_x'))\n"
           "def f():\n    us = 'bossy.lib.usage'\n    need(f'{us}:old_y')\n    _w('old_z')\n    _w('model_note')\n")
    assert [p[1] for p in sc.port_targets(str(tmp_path), 'skills/x.py', src)] == ['skills/x.py:3', 'skills/x.py:6', 'skills/x.py:7']


def test_refs_rewrite_keeps_ref_ok_lines(tmp_path):
    """refs --apply: a line carrying ref-ok: is never rewritten (spec.py names spec.mjs on purpose)."""
    import importlib
    kit_import_path('bossy')
    sc = importlib.import_module('kitbag').plugin('scaffold')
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
    for rel, body in (('.gitignore', '*.local.*\n/org/\n/.state/\n'), ('a.md', 'a'), ('b.local.md', 'b'), ('.state/c.md', 'c'), ('org/r.md', 'r')):
        Path(tmp_path, rel).parent.mkdir(exist_ok=True)
        Path(tmp_path, rel).write_text(body, encoding='utf-8')
    subprocess.run(['git', '-C', str(tmp_path), 'add', '.gitignore', 'a.md'], check=True)
    subprocess.run(['git', '-C', str(tmp_path / 'org'), 'add', 'r.md'], check=True)
    assert sc.ref_files(str(tmp_path), {}) == ['.gitignore', 'a.md']
    assert sorted(sc.ref_files(str(tmp_path), {}, True)) == ['.gitignore', 'a.md', 'b.local.md', 'org/r.md']


def _plugin(name):
    kit_import_path('bossy')
    import kitbag
    return kitbag.plugin(name)


def _write(root, files):
    for rel, text in files.items():
        os.makedirs(osp.dirname(osp.join(root, rel)), exist_ok=True)
        Path(root, rel).write_text(text, encoding='utf-8')
    return list(files)


def test_entry_verbs_forms():
    """_entry_verbs: every VERBS form (literal, update(), subscript, dict comprehension) in statement order; a later one wins."""
    text = ("VERBS = {'a': 'x:a', 'b': 'pending:core'}\nVERBS.update({'c': 'x:c'}, d='x:d')\nVERBS['b'] = 'x:b'\n"
            "OTHER = {'z': 'pending:no'}\nOTHER['y'] = 'pending:no'\n")
    ev = _plugin('scaffold')._entry_verbs
    assert ev(text) == {'a': 'x:a', 'b': 'x:b', 'c': 'x:c', 'd': 'x:d'}, ev(text)
    assert ev("VERBS = {v: 'pending:env' for v in ('e', 'f')}\n") == {'e': 'pending:env', 'f': 'pending:env'}


def test_port_lint_hit_and_miss(tmp_path):
    files = _write(tmp_path, {
        'kitlib/zz/zz.py': "VERBS = {'go': 'pending:zz', 'ok': 'zz.lib:ok'}\n",
        'skills/zz/run.js': "spawn('node', ['x.py'])\nspawn('node', ['x.py'])  // ref-ok: a fixture\n",
        'workflows/w.js': "say('$env:X = 1')\nsay('Test-Path a (Bash: [ -f a ])')\n",
        'kitlib/tests/t.js': "spawn('node', ['x.py'])\n"})
    got = sorted((c, w) for c, w, _ in _plugin('scaffold').port_lint(str(tmp_path), files))
    assert got == [('PORT-NODE-PY', 'skills/zz/run.js:1'), ('VERB-PENDING', 'kitlib/zz/zz.py'), ('WF-SHELL', 'workflows/w.js:1')], got


def test_wf_tdz_hit_and_miss():
    """WF-TDZ: a const reached before its line in its own body (file, function, method, block), directly or through a callee;
    locals, keys, strings, wrappers, sibling blocks and later calls miss."""
    kit_import_path('bossy')
    import kitbag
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


def test_amp_lint_hit_and_miss(tmp_path):
    files = _write(tmp_path, {'kitlib/zz/hints.py': (
        "a = f\"Do: & '{orch}' resume\"\n"
        "b = 'run & x.py now'\n"
        "c = f'cd android && {gw} assembleRelease'\n"
        "d = f'python -X utf8 {orch} resume'\n"
        "e = f'& \"{py}\"'   # ref-ok: a call-operator rewrite\n")})
    got = [w for _, w, _ in _plugin('scaffold').amp_lint(str(tmp_path), files)]
    assert sorted(got) == ['kitlib/zz/hints.py:1', 'kitlib/zz/hints.py:2'], got


def test_practice_line_hit_and_miss():
    """PRACTICE-LINE: AGENTS.md names `-Kind observed` and learn's KINDS holds it; a kit with no AGENTS.md misses."""
    kit_import_path('bossy')
    import kitbag
    kinds, line = "KINDS = 'friction | win | observed'\n", 'log signals (`bossy.py learn`; a habit only you saw: `-Kind observed`)\n'
    assert kitbag.practice_line_gap(line, kinds) == '' and kitbag.practice_line_gap(None, '') == ''
    assert 'no crew line' in kitbag.practice_line_gap('log signals (`bossy.py learn`)\n', kinds)
    assert 'no -Kind observed' in kitbag.practice_line_gap(line, "KINDS = 'friction | win'\n")
    assert kitbag.practice_line_gap('log signals (a habit only you saw: -Kind\n  observed)\n', '    KINDS = "friction|observed"\n') == ''   # wrapped, other quoting


def test_lint_cap_keeps_eight_per_code():
    kit_import_path('bossy')
    import kitbag
    rows = [('A', f'f:{i}', 'm') for i in range(10)] + [('B', 'g', 'm')]
    got = kitbag.lint_cap(rows)
    assert [r[1] for r in got[:9]] == [f'f:{i}' for i in range(8)] + ['g'] and got[-1][2].startswith('  ... 2 more A')
    assert kitbag.lint_cap(rows, every=True) == rows


def test_lint_poll_write_flags_a_sleep_loop_that_writes_state():   # owner 2026-12-09: writes only on a real change
    kit_import_path('bossy')
    import kitbag
    src = ('while True:\n    write_state(f, x)\n    time.sleep(3)\n'
           'for _ in range(9):   # write-ok: update_state skips unchanged\n    update_state(e, ch)\n    time.sleep(1)\n'
           'while True:\n    time.sleep(1)\n'
           'for x in rows:\n    jsonio.write_atomic(p, x)\n    time.sleep(1)\n')
    assert kitbag.poll_write_hits(src) == [(1, 'write_state')]


def test_ref_dangling_resolves_kit_paths_and_agents_parts():
    """REF-DANGLING in workflows: `${KIT}/x` and consts built on it (an alias, a chain) resolve to kit paths; local files and live paths miss;
    an AGENTS.md "<part>" pointer names a heading (whole or up to ` (`) or bold label there, as whole words."""
    kit_import_path('bossy')
    import kitbag
    src = ("const K0 = (R.kitDir || '.claude').replace(/x/, '')\nconst KIT = K0     // alias\nconst QA = `${KIT}/skills/pokey`\n"
           "const Q = `${QA}/pokey.py`\nsay(`${PY} ${KIT}/kitlib/pokey/pokey.py run; ${QA}/SKILL.md; ${QA}/targets.local.json; ${X}/gone.py`)\n")
    live = {'kitlib/pokey/pokey.py', 'skills/pokey/SKILL.md'}
    assert kitbag.wf_dead_paths(src, live.__contains__) == [(4, 'skills/pokey/pokey.py')], kitbag.wf_dead_paths(src, live.__contains__)
    agents = '## Agent contract (every agent)\n- **Decision pauses**: ask\n## Multi-agent work, builds\n'
    text = ('AGENTS.md "Agent contract" Learn\n(AGENTS.md \\"Decision pauses\\")\nAGENTS.md "Multi-agent work"\nAGENTS.md "Parity"\nAGENTS.md "<part>"\n'   # ref-ok: fixture
            'AGENTS.md "Agent contract (every agent)"\nAGENTS.md "Agen"\nAGENTS.md "Gone"  # ref-ok: quoted on purpose\n')   # ref-ok: fixture
    assert kitbag.agents_ref_misses(agents, text) == [(4, 'Parity'), (7, 'Agen')]   # whole heading, bold label, escaped quote pass; placeholder, ref-ok skipped


def test_tests_audit_expects_duplicates_dead_refs(tmp_path):
    """tests audit: expects keeps asserts inside test functions only; duplicates pairs one long condition under like names (digits
    ignored, a repeat in one test counts once); dead_refs lists SRC paths and kitfn functions the kit no longer has."""
    kt = _plugin('tests')
    cond = "out['state'] == 'merged' and out['by'] == 'bot'"
    texts = {'a': ("assert False\n" f"def test_merge_1():\n    assert {cond}\n    assert {cond}\n"
                   "def test_short():\n    assert ok\nx = 1\n    assert stray\n"),
             'b': f"def test_merge_2():\n    t = '''\nrow\n'''\n    assert   {cond}\n",
             'c': (f"def test_other():\n    assert {cond}\n"
                   "P = osp.join(SRC, 'skills', 'zz', 'gone.py')\nQ = osp.join(SRC, 'skills', 'zz', 'here.py')\n"
                   "R = osp.join(SRC, 'skills', 'zz', 'x.local.json')\n"
                   "f = kitfn('zz', 'alive')\ng = kitfn('zz', 'deleted')\n")}
    got = list(kt.expects(texts))
    assert [(a, n, name) for a, n, name, _ in got if a == 'a'] == [('a', 3, 'test_merge_1'), ('a', 4, 'test_merge_1'), ('a', 6, 'test_short')], got
    assert got[-1][3] == cond and ('b', 5, 'test_merge_2', cond) in got   # a column-0 string line stays in its test
    assert kt.duplicates(texts) == [{'where': ['a:3', 'b:5'], 'name': 'test merge #', 'cond': cond}]
    _write(tmp_path, {'skills/zz/here.py': "def alive():\n    pass\n"})
    save_git_repo(tmp_path, 'seed')   # dead_refs lists the kit's tracked files
    assert kt.dead_refs(str(tmp_path), texts) == {'c': {'paths': ['skills/zz/gone.py'], 'functions': ['zz.deleted']}}
