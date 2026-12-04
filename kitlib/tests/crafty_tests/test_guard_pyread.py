"""crafty lib/guard_scripts.py py_file_read: a key indexed off the loaded JSON that only a deeper level holds gets a note (faults data-shape).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-pyread. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib
import json


def test_top_level_key_missing_but_found_deeper(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    f = tmp_path / 't.json'
    f.write_text(json.dumps({'spec': {'checks': [1]}, 'docs': {}}), encoding='utf-8')
    p = f.as_posix()
    note = gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['checks'])", str(tmp_path), '')
    assert note and "['checks']" in note['note'] and 'spec' in note['note']
    assert gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['spec']['checks'])", str(tmp_path), '') is None
    assert gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nd=d['spec']\nprint(d['checks'])", str(tmp_path), '') is None   # reassigned
