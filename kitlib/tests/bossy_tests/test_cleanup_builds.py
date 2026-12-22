"""cleanup (bossy/lib/cleanup.py): a tmp/build cache is pruned only when no checkout has its name and it is idle (main 2026-12-05);
an agent folder's kit copies and test temps are disposable (supervise_resources.scratch_tree).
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
    runs = [('r/old-live', 1, 50, 40), ('r/old', 2, 50, 40), ('r/fresh', 3, 50, 40), ('r/mid', 4, 50, 40), ('r/new', 5, 50, 40)]
    got = cleanup.qa_runs_over_cap(runs, 170, '[{"rundir": "d:/x/old-live", "note": "old-live2"}]', lambda p: p != 'r/fresh')
    assert got == ['r/old', 'r/mid']   # over the cap: oldest idle runs first; a live row's run and a fresh one stay; stops under the cap


def test_scratch_trees_are_kit_copies_and_test_temps_only(tmp_path):
    from bossy.lib.supervise_resources import scratch_trees
    for rel in ('cmp/.claude/kitlib/_kit', 'bt-after', 'item/run/pytest-of-x', 'old/.claude/skills/bossy', 'notes/x', 'wt/src/kitlib'):
        (tmp_path / rel).mkdir(parents=True)
    (tmp_path / 'old' / '.claude' / 'skills' / 'bossy' / 'kitbag.py').write_text('')   # a kit from before kitlib/
    (tmp_path / 'item' / 'repro.py').write_text('')
    (tmp_path / 'bt-after' / 'popen-gw0').mkdir()
    got = {n: [p[len(str(tmp_path)) + 1:].replace('\\', '/') for p in scratch_trees(str(tmp_path / n))] for n in ('cmp', 'bt-after', 'item', 'old', 'notes', 'wt')}
    assert got == {'cmp': ['cmp/.claude'], 'bt-after': ['bt-after/popen-gw0'], 'item': ['item/run/pytest-of-x'], 'old': ['old/.claude'], 'notes': [], 'wt': []}   # repro.py stays
    (tmp_path / 'deep' / 'a' / 'b' / 'c' / 'd' / 'kitlib' / '_kit').mkdir(parents=True)
    assert not scratch_trees(str(tmp_path / 'deep'))   # past 3 levels: an agent's own work, kept


def test_root_strays_are_untracked_root_files_not_local_only(tmp_path):
    import subprocess
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    for rel in ('download.txt', 'mine.json', '.hidden-ignored', 'sub/x.txt'):
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_text('x')
    (tmp_path / '.gitignore').write_text('.hidden-ignored\n')
    got = {p.replace('\\', '/').rsplit('/', 1)[1] for p in cleanup.root_strays(str(tmp_path), ['mine.json'])}
    assert got == {'download.txt', '.gitignore'}   # a subfolder, an ignored and a localOnly file stay


def test_gone_removes_read_only_files(tmp_path):
    f = tmp_path / 'b' / 'obj'
    f.parent.mkdir()
    f.write_text('x')
    f.chmod(0o444)
    ctx = cleanup._ctx(False)
    ctx.gone(str(f.parent), 'test')
    assert not f.parent.exists() and ctx.freed == 1
