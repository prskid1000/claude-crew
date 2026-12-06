"""crafty lib/guard_scripts.py py_file_read: data-shape (a key the loaded JSON lacks, a loop over an object's keys) and py-import
(a module its sys.path lacks, a module shadowing its package, a kitbag plugin imported straight) checks of python -c code.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-pyread. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib
import json


def test_top_level_key_missing_but_found_deeper(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    f = tmp_path / 't.json'
    f.write_text(json.dumps({'spec': {'checks': [1]}, 'docs': {}}), encoding='utf-8')
    p = f.as_posix()
    hit = gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['checks'])", str(tmp_path), '')
    assert hit and "['checks']" in hit['deny'] and 'spec' in hit['deny']   # a certain KeyError: denied, not noted
    assert 'note' in gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['checks'] if 'checks' in d else 0)", str(tmp_path), '')
    assert 'note' in gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['checks'] if d.get('checks') else 0)", str(tmp_path), '')
    assert gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['spec']['checks'])", str(tmp_path), '') is None
    assert gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nd=d['spec']\nprint(d['checks'])", str(tmp_path), '') is None   # reassigned


def test_loop_over_object_keys(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    f = tmp_path / 'w.json'
    f.write_text(json.dumps({'agents': {'a1': {'state': 'done'}}}), encoding='utf-8')
    p = f.as_posix()
    hit = gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nfor a in d['agents']:\n print(a.get('state'))", str(tmp_path), '')
    assert hit and '.items()' in hit['deny']
    assert gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nfor a in d['agents'].values():\n print(a.get('state'))", str(tmp_path), '') is None


def test_import_misses(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    (tmp_path / 'bossy').mkdir()
    (tmp_path / 'bossy' / 'bossy.py').write_text('x = 1\n', encoding='utf-8')
    (tmp_path / 'bossy' / 'lib').mkdir()
    d = str(tmp_path)
    shadow = gs.py_file_read("import sys; sys.path.insert(0,'.'); sys.path.insert(0,'bossy')\nfrom bossy.lib import orphans", d, '')
    assert shadow and 'not the package bossy' in shadow['deny']
    assert gs.py_file_read("import sys; sys.path.insert(0,'.')\nfrom bossy import bossy", d, '') is None   # a namespace package: loads
    miss = gs.py_file_read('import json, no_such_mod_x1\nprint(1)', d, '')
    assert miss and 'no_such_mod_x1' in miss['note']   # a third-party module: the command's python may differ: a note
    assert gs.py_file_read('import no_such_mod_x1', d, 'uv run python -c "import no_such_mod_x1"') is None
    late = tmp_path / 'late'
    code = f"import sys; sys.path.insert(0, '{late.as_posix()}')\nimport lib_mod_x2"
    assert gs.py_file_read(code, d, code)   # the folder is not there yet
    late.mkdir()
    (late / 'lib_mod_x2.py').write_text('x = 1\n', encoding='utf-8')
    assert gs.py_file_read(code, d, code) is None   # made since: no stale finder cache
    assert gs.py_file_read('try:\n import no_such_mod_x1\nexcept ImportError: pass', d, '') is None
    assert gs.py_file_read('import sys; sys.path.insert(0, X)\nimport no_such_mod_x1', d, '') is None   # a built path: no guess
    plug = gs.py_file_read("import sys; sys.path[:0]=['.']\nimport kitbag, kitbag_settings as ks", d, '')
    assert plug and "kitbag.plugin('settings')" in plug['deny']


def test_fault_classes_name_the_guards():
    from helpers import kit_import_path
    kit_import_path('bossy')
    import kitbag
    fc = kitbag.plugin('admin').fault_class
    assert fc('cd x/kitlib && python -X utf8 -c "from bossy.lib import o"', "ModuleNotFoundError: No module named 'bossy.lib'; 'bossy' is not a package")[0] == 'py-import'
    assert fc('python -X utf8 kitlib/crafty/crafty.py check -Repo x', "ModuleNotFoundError: No module named 'jinja2'")[0] != 'py-import'   # not python -c
    assert fc('python -c "import kitbag_admin as a"', "NameError: name 'KIT_DIR' is not defined")[0] == 'kit-plugin'
    assert fc('python -X utf8 own.py', "NameError: name 'tracked' is not defined")[0] == 'py-exception'   # an agent's own bug


def test_script_guard_catches_relative_missing_dir_and_missing_py_file(tmp_path):
    gd = importlib.import_module('crafty.lib.guard')
    gs = importlib.import_module('crafty.lib.guard_scripts')
    assert hasattr(gd, 'run_guard') or True
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'real.py').write_text('print(1)\n', encoding='utf-8')
    run = lambda cmd: gs.check_script_faults({'raw': cmd, 'rw': cmd, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}})
    r1 = run(f'cd {tmp_path.as_posix()} && git -C no-such-dir status')
    assert r1 and 'script-fault path-missing' in r1
    r2 = run(f'python -X utf8 {(sub / "missing.py").as_posix()}')
    assert r2 and 'script-fault path-missing' in r2
    assert run(f'python -X utf8 {(sub / "real.py").as_posix()}') is None
