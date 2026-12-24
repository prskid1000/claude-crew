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


def test_qa_cap_takes_oldest_idle_published_media_first(tmp_path):
    for rel, n in (('T1/shots/a.png', 30), ('T1/evidence/shots/b.png', 10), ('T1/report.md', 5), ('T2/notes.txt', 5)):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b'x' * n)
    t, media, mb, pub = cleanup.qa_run_parts(str(tmp_path))
    assert (t, mb, pub, sorted(m[len(str(tmp_path)) + 1:].replace('\\', '/') for m in media)) == (50, 40, True, ['T1/evidence', 'T1/evidence/shots', 'T1/shots'])
    assert cleanup.qa_run_parts(str(tmp_path), {str(tmp_path / 'T1' / 'shots')})[:3:2] == (20, 10)   # a folder already going counts nowhere
    runs = [('r/held', 1, 50, 40, True), ('r/old', 2, 50, 40, True), ('r/fresh', 3, 50, 40, True), ('r/draft', 0, 50, 40, False),
            ('r/mid', 4, 50, 40, True), ('r/new', 5, 50, 40, True)]
    got = cleanup.qa_runs_over_cap(runs, 210, lambda n: n == 'held', lambda p: p != 'r/fresh')
    assert got == ['r/old', 'r/mid', 'r/new']   # a held and a fresh run stay; an unpublished one goes last; stops under the cap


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


def test_root_strays_are_untracked_root_files_not_local_only(tmp_path, fake_exe):
    for rel in ('download.txt', 'mine.json', '.gitignore', 'sub/x.txt'):
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_text('x')
    calls = fake_exe('git', lambda a, _in: 'download.txt\nmine.json\n.gitignore\nsub/x.txt\ngone.txt\n')   # git's untracked, not-ignored list
    got = {p.replace('\\', '/').rsplit('/', 1)[1] for p in cleanup.root_strays(str(tmp_path), ['mine.json'])}
    assert got == {'download.txt', '.gitignore'} and calls[0].endswith('ls-files --others --exclude-standard')   # a subfolder, a gone and a localOnly file stay


def test_gone_removes_read_only_files(tmp_path):
    f = tmp_path / 'b' / 'obj'
    f.parent.mkdir()
    f.write_text('x')
    f.chmod(0o444)
    ctx = cleanup._ctx(False)
    ctx.gone(str(f.parent), 'test')
    assert not f.parent.exists() and ctx.freed == 1


def test_dead_pyc_names_only_removed_sources(tmp_path):
    """A removed worktree and a removed folder of a live one go whole; a source on any drive keeps its bytecode."""
    d1, d2, pyc = tmp_path / 'd1', tmp_path / 'd2', tmp_path / 'pyc'
    for d in (d1 / 'wts' / 'live' / 'kitlib', d2 / 'lib' / 'x', *(pyc / p for p in ('wts/live/kitlib', 'wts/live/old/sub', 'wts/gone/kitlib', 'lib/x'))):
        d.mkdir(parents=True)
    assert sorted(cleanup.dead_pyc(str(pyc), [str(d1), str(d2)])) == [str(pyc / 'wts' / 'gone'), str(pyc / 'wts' / 'live' / 'old')]
    assert cleanup.dead_pyc(str(tmp_path / 'none'), [str(d1)]) == []


def test_cleanup_dry_run_lists_without_removing_and_if_due_skips(kit_env, monkeypatch, capsys, tmp_path):
    """cleanup -DryRun: an orphan build cache, a stale pytest temp, the worktree sweep's actions listed, nothing removed, no
    mark written; -IfDue within 20 h of the last real run does nothing."""
    import json, os, types
    old = 1_000_000_000
    bd = cleanup.paths.kit_path('tmp') + '/build'
    for rel in ('gone-repo/x.bin', 'live/pytest-of-me/t.txt'):
        p = os.path.join(bd, rel)
        os.makedirs(os.path.dirname(p))
        with open(p, 'wb') as fh:
            fh.write(b'x' * 10)
        for q in (p, os.path.dirname(p), os.path.dirname(os.path.dirname(p))):
            os.utime(q, (old, old))
    dead = os.path.join(cleanup.paths.kit_path('pyc'), os.path.relpath(tmp_path / 'removed', tmp_path.anchor))   # beside a live source folder
    os.makedirs(dead)
    monkeypatch.setattr(cleanup.os_, 'tree_size', lambda p: 2 ** 40)   # live bytecode stays at any size (a 200 MB cap emptied the whole folder)
    sweep = []
    monkeypatch.setattr(cleanup.tempfile, 'gettempdir', lambda: str(tmp_path / 'ostmp'))   # never walk the host's temp
    monkeypatch.setattr(cleanup, '_live_builds', lambda dirs: {'live'})
    monkeypatch.setattr(cleanup, 'root_strays', lambda kit, local_only=(): [])
    monkeypatch.setattr(cleanup.hooks, 'run', lambda *a, **k: [])
    monkeypatch.setattr(cleanup.util, 'kit_cmd', lambda script, args, timeout=900: sweep.append(args) or types.SimpleNamespace(code=0, out=json.dumps(
        {'actions': [{'bytes': 2 ** 20, 'why': 'idle worktree', 'path': 'W:/wt/a'}], 'kept': ['W:/wt/b'], 'notes': []})))
    monkeypatch.setattr(cleanup.proc, 'run_exe', lambda exe, args=(), timeout=60, **kw: types.SimpleNamespace(code=0, out='would delete notes:n1\n'))
    from bossy.lib import storage
    monkeypatch.setattr(storage, 'log_caps', lambda actions, dry_run=False, gone=None, size=None: ([], 0))
    assert cleanup.cleanup(dry_run=True, detail=True) == 0
    out = capsys.readouterr().out
    assert [ln.strip() for ln in out.splitlines() if ln.startswith('  ') and os.sep + 'pyc' in ln and 'MB' not in ln] == [dead]
    for why in ('build cache of a removed checkout > 2 h', 'pytest temp in a build cache > 2 h', 'idle worktree', 'forgotten items past retention'):
        assert why in out
    assert out.startswith('[dry run] would free') and '-DryRun' in sweep[0] and 'kept (1):' in out
    assert os.path.isdir(os.path.join(bd, 'gone-repo')) and not os.path.exists(cleanup.paths.kit_path('last-cleanup'))
    cleanup.jsonio.write_atomic(cleanup.paths.kit_path('last-cleanup'), cleanup.paths.kit_stamp('stored', cleanup.util.now()))
    sweep.clear()
    assert cleanup.cleanup(if_due=True) == 0 and not sweep


def test_worktree_sweep_waits_for_the_other_steps_in_a_real_run(kit_env, monkeypatch, tmp_path):
    """cleanup: a real run starts the worktree sweep after its hooks stopped the daemons and shares no process scan (a stopped or new process
    must show); a dry run removes nothing, so both may overlap and share."""
    import json, time, types
    seen = []

    def hook(*a, **k):
        time.sleep(0.3)
        seen.append(('hooks', cleanup.os_.PROC_MEMO))
        return []
    monkeypatch.setattr(cleanup.os_, 'PROC_MEMO', None)
    monkeypatch.setattr(cleanup.tempfile, 'gettempdir', lambda: str(tmp_path / 'ostmp'))
    monkeypatch.setattr(cleanup, '_live_builds', lambda dirs: set())
    monkeypatch.setattr(cleanup, 'root_strays', lambda kit, local_only=(): [])
    monkeypatch.setattr(cleanup.hooks, 'run', hook)
    monkeypatch.setattr(cleanup.util, 'kit_cmd', lambda script, args, timeout=900: seen.append(('sweep', None)) or types.SimpleNamespace(code=0, out=json.dumps({})))
    monkeypatch.setattr(cleanup.proc, 'run_exe', lambda exe, args=(), timeout=60, **kw: types.SimpleNamespace(code=0, out=''))
    from bossy.lib import storage
    monkeypatch.setattr(storage, 'log_caps', lambda actions, dry_run=False, gone=None, size=None: ([], 0))
    assert cleanup.cleanup(quiet=True) == 0 and seen == [('hooks', None), ('sweep', None)]
    seen.clear()
    assert cleanup.cleanup(dry_run=True, quiet=True) == 0 and seen == [('sweep', None), ('hooks', {})] and cleanup.os_.PROC_MEMO is None
