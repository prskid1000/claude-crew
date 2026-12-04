"""crafty lint_changed.py flat_cfg_dir: eslint runs where the nearest eslint.config.* sits; none up to the root (a legacy
.eslintrc) -> the package's own cwd.
Usage: python -X utf8 -m pytest kitlib/tests/crafty_tests/test_lint_changed.py. Exit codes: pytest's (0 pass, 1 a test failed)."""
import sys
import os.path as osp

sys.path.insert(0, osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib', 'crafty'))
import lint_changed as L  # noqa: E402


def test_flat_cfg_dir_nearest_config_else_legacy_cwd(tmp_path):
    app = tmp_path / 'packages' / 'app'
    (app / 'src').mkdir(parents=True)
    (tmp_path / 'packages' / 'lib' / 'src').mkdir(parents=True)
    (app / 'eslint.config.mjs').write_text('export default []', encoding='utf-8')   # ref-ok: an eslint fixture file name
    (tmp_path / '.eslintrc.json').write_text('{}', encoding='utf-8')
    root = str(tmp_path)
    assert osp.normpath(L.flat_cfg_dir(root, 'packages/app/src/a.ts', root)) == str(app)
    assert L.flat_cfg_dir(root, 'packages/lib/src/b.ts', 'CWD') == 'CWD'   # legacy config only: the package cwd
