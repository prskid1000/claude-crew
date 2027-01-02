"""cleanup (bossy/lib/cleanup.py): a tmp/build cache is pruned only when no checkout has its name and it is idle (main 2026-12-05);
an agent folder's kit copies and test temps are disposable (supervise_resources.scratch_tree).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area cleanup-builds. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os
import subprocess
import sys

import pytest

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


def test_an_idle_cache_of_a_live_checkout_is_trimmed(tmp_path):
    for rel in ('yarn--1-a/x', 'yarn--2-b/x', 'rm-unit-specs/aaa/x', 'rm-unit-specs/bbb/x', 'node-compile-cache/x'):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text('x')
    age = {'yarn--1-a': 3, 'yarn--2-b': 1, 'aaa': 73, 'bbb': 71, 'node-compile-cache': 500}
    old = lambda p, h: age[os.path.basename(p)] > h
    got = {p[len(str(tmp_path)) + 1:].replace('\\', '/') for p, _ in cleanup.stale_caches(str(tmp_path), old)}
    assert got == {'yarn--1-a', 'rm-unit-specs/aaa'}


def test_a_build_cache_over_its_cap_drops_the_least_recently_used(tmp_path):
    now = 2_000_000_000
    for rel, days in (('co/old/a', 9), ('co/mid/b', 5), ('co/used-today/c', 0), ('co/single', 7), ('busy/old/d', 30)):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'x' * 30)
        for q in (p, p.parent):
            os.utime(q, (now - days * 86400 - 60,) * 2) if q != tmp_path / 'co' else None
    got = lambda cap: [p[len(str(tmp_path)) + 1:].replace('\\', '/') for p in cleanup.over_cap(str(tmp_path), {'busy'}, cap, now)]
    assert got(1000) == [] and got(0) == []
    assert got(70) == ['co/old', 'co/single']
    os.utime(tmp_path / 'co' / 'old' / 'a', (now,) * 2)   # an old folder written today is in use
    assert got(1) == ['co/single', 'co/mid']


def test_the_cap_counts_compiled_specs_per_set(tmp_path):
    now = 2_000_000_000
    for rel, days in (('co/rm-unit-specs/aaa/x', 5), ('co/rm-unit-specs/bbb/x', 0)):
        p = tmp_path / rel
        p.parent.mkdir(parents=True)
        p.write_bytes(b'x' * 30)
        os.utime(p, (now - days * 86400 - 60,) * 2)
        os.utime(p.parent, (now - days * 86400 - 60,) * 2)
    aaa = str(tmp_path / 'co' / 'rm-unit-specs' / 'aaa')
    assert cleanup.over_cap(str(tmp_path), set(), 40, now) == [aaa]
    assert cleanup.over_cap(str(tmp_path), set(), 40, now, {aaa}) == []   # listed by an earlier step: neither counted nor listed again


@pytest.mark.parametrize('cap', [1e-9, 0])
def test_the_cap_never_takes_from_a_running_build(kit_env, monkeypatch, capsys, tmp_path, cap):
    import types
    bd = cleanup.paths.kit_path('tmp') + '/build'
    for d in ('a-run', 'b-idle'):
        os.makedirs(os.path.join(bd, d))
        p = os.path.join(bd, d, 'kept.bin')
        with open(p, 'wb') as fh:
            fh.write(b'x' * 10)
        os.utime(p, (1_000_000_000,) * 2)
    os.makedirs(cleanup.gate.gate_ledger(), exist_ok=True)
    cleanup.jsonio.write_atomic(os.path.join(cleanup.gate.gate_ledger(), 'one.json'), json.dumps({'pid': os.getpid(), 'dir': str(tmp_path / 'a' / 'run')}))
    num = cleanup.params.num
    monkeypatch.setattr(cleanup.params, 'num', lambda k, *a: cap if k == 'cleanup.buildCacheMaxMB' else num(k, *a))
    monkeypatch.setattr(cleanup.tempfile, 'gettempdir', lambda: str(tmp_path / 'ostmp'))
    monkeypatch.setattr(cleanup, '_live_builds', lambda dirs: {'a-run', 'b-idle'})
    monkeypatch.setattr(cleanup, 'root_strays', lambda kit, local_only=(): [])
    monkeypatch.setattr(cleanup.hooks, 'run', lambda *a, **k: [])
    monkeypatch.setattr(cleanup.util, 'kit_cmd', lambda script, args, timeout=900: types.SimpleNamespace(code=0, out='{}'))
    monkeypatch.setattr(cleanup.proc, 'run_exe', lambda exe, args=(), timeout=60, **kw: types.SimpleNamespace(code=0, out=''))
    from bossy.lib import storage
    monkeypatch.setattr(storage, 'log_caps', lambda actions, dry_run=False, gone=None, size=None: ([], 0))
    assert cleanup.cleanup(dry_run=True, detail=True) == 0
    out = capsys.readouterr().out
    assert ('b-idle' in out) is bool(cap) and 'a-run' not in out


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
    for rel in ('gone-repo/x.bin', 'live/pytest-of-me/t.txt', 'live/kit-tests-rt-a/t.txt', 'live/playwright-artifacts-a/t.txt', 'live/kept/t.txt'):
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
    bak = os.path.join(cleanup.paths.runtime_dir(), 'cache', 'x.local.json.bak.prev')
    os.makedirs(os.path.dirname(bak), exist_ok=True)
    with open(bak, 'w') as fh:
        fh.write('x')
    os.utime(bak, (old, old))
    young, due = (os.path.join(os.path.dirname(bak), f'{d}d.bak') for d in (6, 8))
    for d, f in ((6, young), (8, due)):
        with open(f, 'w') as fh:
            fh.write('x')
        at = cleanup.util.now().timestamp() - d * 86400
        os.utime(f, (at, at))
    assert cleanup.cleanup(dry_run=True, detail=True) == 0
    out = capsys.readouterr().out
    assert bak in out and 'a backup copy' in out and due in out and young not in out
    assert [ln.strip() for ln in out.splitlines() if ln.startswith('  ') and os.sep + 'pyc' in ln and 'MB' not in ln] == [dead]
    assert all(os.path.normpath(f'{bd}/live/{n}') in out for n in ('kit-tests-rt-a', 'playwright-artifacts-a')) and os.path.normpath(f'{bd}/live/kept') not in out
    for why in ('build cache of a removed checkout > 2 h', 'test temp in a build cache > 2 h', 'idle worktree', 'forgotten items past retention'):
        assert why in out
    assert out.startswith('[dry run] would free') and '-DryRun' in sweep[0] and 'kept (1):' in out
    assert os.path.isdir(os.path.join(bd, 'gone-repo')) and not os.path.exists(cleanup.paths.kit_path('last-cleanup'))
    cleanup.jsonio.write_atomic(cleanup.paths.kit_path('last-cleanup'), cleanup.paths.kit_stamp('stored', cleanup.util.now()))
    sweep.clear()
    assert cleanup.cleanup(if_due=True) == 0 and not sweep


def test_worktree_sweep_waits_for_the_other_steps_in_a_real_run(kit_env, monkeypatch, tmp_path, capsys):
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
    # a failure is one flag line with -Quiet too, its path in the log; a failed step is due again in 2 h, a folder that stays in 20
    mark = lambda: cleanup.util.minutes_since(cleanup.jsonio.read_text(cleanup.paths.kit_path('last-cleanup')).strip()) / 60
    assert capsys.readouterr().out == '' and mark() < 1
    monkeypatch.setattr(cleanup.hooks, 'run', lambda *a, **k: [{'mb': 0, 'why': 'FAILED old folder', 'path': 'W:/x: in use'}])
    cleanup.cleanup(quiet=True)
    assert capsys.readouterr().out.strip() == 'WATCH background cleanup: 1 failed, the first: FAILED old folder: W:/x: in use' and mark() < 1
    assert list(cleanup.log.read_log(['calls'], cleanup.log.ALL))[-1]['failed'] == ['FAILED old folder: W:/x: in use']
    monkeypatch.setattr(cleanup.hooks, 'run', lambda *a, **k: [])
    monkeypatch.setattr(cleanup.proc, 'run_exe', lambda exe, args=(), timeout=60, **kw: types.SimpleNamespace(code=1, out='boom'))
    cleanup.cleanup(quiet=True)
    assert 'purge exit 1: boom' in capsys.readouterr().out and 17 < mark() < 19


@pytest.mark.real
def test_leftovers_go_only_when_every_check_passes(tmp_path, monkeypatch):
    """-Stray: only an untracked, unignored file of the kit root made in the run; -Server: only a finished agent's loopback server."""
    root = tmp_path / 'kit'
    root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    for n, text in (('.gitignore', '*.local.json\n'), ('kept.txt', 'k'), ('a.local.json', '{}'), ('report.txt', 'r')):
        (root / n).write_text(text, encoding='utf-8')
    subprocess.run(['git', '-C', str(root), 'add', 'kept.txt', '.gitignore'], check=True)
    monkeypatch.setattr(cleanup.paths, 'KIT_DIR', str(root))
    run = tmp_path / 'qa-runs' / 'r'
    monkeypatch.setattr(cleanup.paths, 'kit_path', lambda name, **k: str(tmp_path / name))
    (run / 'T1').mkdir(parents=True)
    (run / 'run.json').write_text(json.dumps({'started': '2000-01-01T00:00:00.000Z'}), encoding='utf-8')
    for n in ('kept.txt', 'a.local.json', 'gone.txt'):
        assert cleanup.leftover(str(root / n), run='r') == 1, n
    assert cleanup.leftover(str(tmp_path / 'qa-runs' / 'r' / 'run.json'), run='r') == 1   # outside the kit root
    assert cleanup.leftover(str(root / 'report.txt'), run='nope') == 1
    os.utime(root / 'report.txt', (1, 1))
    assert cleanup.leftover(str(root / 'report.txt'), run='r') == 1 and (root / 'report.txt').exists()   # older than the run
    os.utime(root / 'report.txt')
    assert cleanup.leftover(str(root / 'report.txt'), run='r', dry_run=True) == 0 and (root / 'report.txt').exists()
    assert cleanup.leftover(str(root / 'report.txt'), run='r') == 0 and not (root / 'report.txt').exists()
    assert [p.read_text(encoding='utf-8') for p in (tmp_path / 'work' / 'stray').iterdir()] == ['r']   # moved, not deleted
    import psutil
    code = ('import os,socket,subprocess,sys,time; s=socket.socket(); s.bind((sys.argv[1],0)); s.listen()\n'
            'if len(sys.argv) > 2: subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"], env={**os.environ,"CLAUDE_AGENT":sys.argv[2]},'
            ' stdout=subprocess.DEVNULL)\n'
            'print(1,flush=True); time.sleep(60)')
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_AGENT'}
    (tmp_path / 'work').mkdir(exist_ok=True)
    procs = []

    def start(ip='127.0.0.1', cwd=tmp_path / 'work', child=(), **e):
        procs.append(subprocess.Popen([sys.executable, '-c', code, ip, *child], cwd=str(cwd), env={**env, **e}, stdout=subprocess.PIPE))
        procs[-1].stdout.readline()
        return procs[-1]
    try:
        mine, theirs = start(CLAUDE_AGENT='test:T1@r'), start()
        assert "owner's" in cleanup.server_problem(theirs.pid)
        assert 'above it' in cleanup.server_problem(os.getpid())
        assert 'not a local-port' in cleanup.server_problem(start('0.0.0.0', CLAUDE_AGENT='test:T1@r').pid)
        assert 'runtime work folder' in cleanup.server_problem(start(cwd=root, CLAUDE_AGENT='test:T1@r').pid)   # a kit service's folder
        board = tmp_path / 'board'
        board.mkdir()
        row = board / 'b.json'
        for held in ({'holderPid': os.getpid()}, {'pid': os.getpid()}, {}):   # live, an older row, unknown
            row.write_text(json.dumps({'agent': 'test:T1@r', 'status': 'working', **held}), encoding='utf-8')
            assert 'on the board' in cleanup.server_problem(mine.pid), held
        row.unlink()
        (run / 'T1' / 'held.json').write_text('{}', encoding='utf-8')
        os.utime(run / 'T1' / 'held.json', (1, 1))   # closed before this server started
        assert 'no record' in cleanup.server_problem(mine.pid)
        (tmp_path / 'qa-seats' / 'seats').mkdir(parents=True)
        seat = tmp_path / 'qa-seats' / 'seats' / 's.json'
        seat.write_text(json.dumps({'agent': 'test:T1@r'}), encoding='utf-8')
        os.utime(run / 'T1' / 'held.json')
        assert cleanup.leftover(server=mine.pid) == 1 and mine.poll() is None   # still on its seat
        seat.unlink()
        assert cleanup.leftover(server=mine.pid, dry_run=True) == 0 and mine.poll() is None
        parent = start(child=['other-1'], CLAUDE_AGENT='test:T1@r')
        kids = psutil.Process(parent.pid).children(recursive=True)
        try:
            assert 'child of other-1' in cleanup.server_problem(parent.pid)
            with monkeypatch.context() as m:   # adb as the server's child
                m.setattr(psutil.Process, 'name', lambda self: 'python.exe' if self.pid == parent.pid else 'adb.exe')
                assert 'adb server' in cleanup.server_problem(parent.pid)
        finally:
            for k in kids:
                k.kill()
        with monkeypatch.context() as m:
            m.setattr(psutil.Process, 'name', lambda self: 'adb.exe')
            assert 'adb server' in cleanup.server_problem(mine.pid)
            m.undo()
            m.setattr(cleanup.proc, 'pid_alive', lambda *a: False)
            assert cleanup.leftover(server=mine.pid) == 1 and mine.poll() is None   # ended or reused while it was checked
        assert cleanup.leftover(server=mine.pid) == 0 and mine.wait(timeout=30) is not None
    finally:
        for p in procs:
            p.kill()


@pytest.mark.parametrize('case', ['fresh big file', 'old big file', 'kept folder', 'small cap'])
def test_an_agent_folder_over_its_cap_keeps_the_way_back(kit_env, monkeypatch, case):
    """Fresh big files alone over the cap cost the folder every small entry, checkpoints too."""
    from bossy.lib import crash, release_cleanup
    d = cleanup.paths.osp.join(cleanup.paths.kit_path('agents', create=True), 'devy-1')
    os.makedirs(cleanup.paths.osp.join(d, 'old-dir'))
    size = {'resume-r1.json': 1, 'x-brief.md': 1, 'note.txt': 1, 'mid.log': 40, 'big.log': 200, 'old-dir/resume.json': 60}
    for n, s in size.items():
        f = cleanup.paths.osp.join(d, n)
        with open(f, 'wb') as h:
            h.write(b'x' * s)
        if n != 'big.log' or case != 'fresh big file':
            os.utime(f, (1, 1))
    os.utime(cleanup.paths.osp.join(d, 'old-dir'), (1, 1))
    monkeypatch.setattr(crash, 'kept', lambda: {os.path.normcase(os.path.abspath(d))} if case == 'kept folder' else set())
    monkeypatch.setattr(release_cleanup, '_p', lambda k: (65 if case == 'small cap' else 110) / 2 ** 20)
    ctx = cleanup._ctx(False)
    release_cleanup.cleanup_agent_dirs(ctx)
    gone = {'old big file': {'big.log'}, 'small cap': {'big.log', 'mid.log'}}.get(case, set())   # largest first, only when the cap can be reached, a checkpoint in a folder never
    assert {n for n in size if not os.path.exists(os.path.join(d, n))} == gone
    assert any(a['why'].startswith('OVER CAP') for a in ctx.actions) is not bool(gone)
