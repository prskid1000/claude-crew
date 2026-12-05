"""crafty lint_changed.py flat_cfg_dir: eslint runs where the nearest eslint.config.* sits; none up to the root (a legacy
.eslintrc) -> the package's own cwd; lib/py_names.py reports pyflakes' undefined names only.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area lint-changed. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp

from helpers import kit_import_path

kit_import_path('crafty')
import lint_changed as L  # noqa: E402


def test_py_names_keeps_undefined_names_only(tmp_path):
    import pytest
    pytest.importorskip('pyflakes')
    from crafty.lib import py_names
    (tmp_path / 'a.py').write_text('import os\n\n\ndef f():\n    return genie.run()\n', encoding='utf-8')   # os unused: not reported
    hits = py_names.pyflakes_names(py_names.py_files([str(tmp_path)]))
    assert len(hits) == 1 and "undefined name 'genie'" in hits[0]


def test_flat_cfg_dir_nearest_config_else_legacy_cwd(tmp_path):
    app = tmp_path / 'packages' / 'app'
    (app / 'src').mkdir(parents=True)
    (tmp_path / 'packages' / 'lib' / 'src').mkdir(parents=True)
    (app / 'eslint.config.mjs').write_text('export default []', encoding='utf-8')   # ref-ok: an eslint fixture file name
    (tmp_path / '.eslintrc.json').write_text('{}', encoding='utf-8')
    root = str(tmp_path)
    assert osp.normpath(L.flat_cfg_dir(root, 'packages/app/src/a.ts', root)) == str(app)
    assert L.flat_cfg_dir(root, 'packages/lib/src/b.ts', 'CWD') == 'CWD'   # legacy config only: the package cwd
