"""cleanup (bossy/lib/cleanup.py): a tmp/build cache is pruned only when no checkout has its name and it is idle (main 2026-12-05).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area cleanup-builds. Exit codes: pytest's (0 pass, 1 a test failed)."""
from bossy.lib import cleanup


def test_live_names_come_from_checkout_folders(tmp_path):
    (tmp_path / 'repo' / 'sub').mkdir(parents=True)
    (tmp_path / 'repo' / 'node_modules' / 'dep').mkdir(parents=True)
    live = cleanup._live_builds([str(tmp_path)])
    assert cleanup.paths.slug(f'{tmp_path.name}-repo') in live and 'repo-sub' in live
    assert not any('dep' in n or 'node-modules' in n for n in live)


def test_orphan_needs_no_checkout_and_idle():
    idle = {'live-idle': True, 'gone-idle': True, 'gone-fresh': False}
    assert cleanup.orphan_builds(list(idle), {'live-idle'}, idle.get) == ['gone-idle']


def test_gone_removes_read_only_files(tmp_path):
    f = tmp_path / 'b' / 'obj'
    f.parent.mkdir()
    f.write_text('x')
    f.chmod(0o444)
    ctx = cleanup._ctx(False)
    ctx.gone(str(f.parent), 'test')
    assert not f.parent.exists() and ctx.freed == 1
