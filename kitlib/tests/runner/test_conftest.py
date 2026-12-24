"""runner: the kit copies of kitlib/tests/conftest.py: the kit template, a test slot's kit and git checkout, the .py store.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area conftest. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os, subprocess, time
import os.path as osp
from pathlib import Path

import pytest

from conftest import clean_env
from helpers import git, write_tree


def test_kit_template_links_stay_read_only_after_a_reset(tmp_path):   # a chmod through one link is the shared pristine's
    from conftest import KitTemplate, _build_once
    pr = tmp_path / 'pr'
    pr.mkdir()
    (pr / 'a.py').write_text('keep', encoding='utf-8')
    os.chmod(pr / 'a.py', 0o444)
    tpl = KitTemplate(str(pr))
    d1, d2 = tpl.fresh(str(tmp_path / 'd1')), tpl.fresh(str(tmp_path / 'd2'))
    os.rename(osp.join(d1, 'a.py'), osp.join(d1, 'b.py'))
    tpl.fresh(d1)
    with pytest.raises(PermissionError):
        open(osp.join(d2, 'a.py'), 'w')
    assert (pr / 'a.py').read_text(encoding='utf-8') == 'keep' and osp.isfile(osp.join(d1, 'a.py'))

    def boom(d):
        raise OSError('disk full')
    with pytest.raises(OSError):
        _build_once(str(tmp_path), 'tpl', boom)
    t0 = time.time()
    with pytest.raises(RuntimeError, match='disk full'):
        _build_once(str(tmp_path), 'tpl', boom)
    assert time.time() - t0 < 5   # waiters fail at once


def test_kit_template_links_writable_files_and_catches_an_in_place_write(tmp_path):   # 0.8 MB of .json / .md copied per kit
    from conftest import KitTemplate
    pr = tmp_path / 'pr'
    pr.mkdir()
    (pr / 'a.json').write_text('{}', encoding='utf-8')
    tpl = KitTemplate(str(pr))
    d1 = tpl.fresh(str(tmp_path / 'd1'))
    assert os.stat(osp.join(d1, 'a.json')).st_nlink == 2
    os.utime(osp.join(d1, 'a.json'), (1, 1))   # write_atomic's same-text touch: no change
    tpl.check()
    with open(osp.join(d1, 'a.json'), 'w', encoding='utf-8') as fh:
        fh.write('{"x": 1}')
    with pytest.raises(AssertionError, match='a.json: the kit template changed'):
        tpl.check()
    tpl.check()   # put back: only the writer's test fails
    assert (pr / 'a.json').read_text(encoding='utf-8') == '{}' and tpl.fresh(d1) and open(osp.join(d1, 'a.json')).read() == '{}'


def test_slot_kit_reuses_one_copy_and_resets_only_what_a_test_changed(tmp_path):
    """A slot kit is reused across tests; only what a test changed is reset."""
    from conftest import KitTemplate, slot_kit
    pr = tmp_path / 'pr'
    (pr / 'sub').mkdir(parents=True)
    (pr / 'a.json').write_text('{}', encoding='utf-8')
    (pr / 'sub' / 'b.md').write_text('b', encoding='utf-8')
    tpl, slot = KitTemplate(str(pr)), str(tmp_path / 'slot')
    run1 = slot_kit(tpl, slot, str(tmp_path / 't1' / '.claude'))
    os.makedirs(tmp_path / 't1')
    k1 = next(run1)
    os.makedirs(osp.join(k1, '.state'))
    os.remove(osp.join(k1, 'sub', 'b.md'))
    next(run1, None)
    assert osp.isdir(osp.join(slot, '.state')) and not osp.exists(k1)   # moved back as left
    keep = os.stat(osp.join(slot, 'a.json')).st_ino
    os.makedirs(tmp_path / 't2')
    run2 = slot_kit(tpl, slot, str(tmp_path / 't2' / '.claude'))
    k2 = next(run2)
    assert not osp.exists(osp.join(k2, '.state')) and open(osp.join(k2, 'sub', 'b.md')).read() == 'b'
    assert os.stat(osp.join(k2, 'a.json')).st_ino == keep and not osp.exists(slot)   # the untouched link kept: no new entry
    next(run2, None)
    assert osp.isdir(slot)


def test_slot_template_keeps_unchanged_files_across_runs(tmp_path, monkeypatch):
    """The next run's sync writes only what differs: same file kept, changed one new (the store's old version untouched), a removed one gone."""
    import conftest
    src, tpl, store = tmp_path / 'src', str(tmp_path / 'slot' / 'tpl'), str(tmp_path / 'store')
    write_tree(src, {'kitlib/a.py': 'x = 1', 'kitlib/b.py': 'y = 1', 'kitlib/old/c.py': 'z = 1', 'd.md': 'd'})
    monkeypatch.setattr(conftest, 'tracked', lambda src: ['d.md'])
    conftest.sync_template(tpl, None, store, src=str(src))
    ino = {n: os.stat(osp.join(tpl, n)).st_ino for n in ('kitlib/a.py', 'kitlib/b.py', 'd.md')}
    assert os.stat(osp.join(tpl, 'kitlib/a.py')).st_nlink == 2 and not os.access(osp.join(tpl, 'kitlib/a.py'), os.W_OK)
    (src / 'kitlib' / 'b.py').write_text('y = 2', encoding='utf-8')
    (src / 'kitlib' / 'old' / 'c.py').unlink()
    chmod, raced = os.chmod, []

    def another_worker_protects(p, mode):   # its link of the same file is read-only again before our remove
        if mode & 0o200 and p not in raced:
            return raced.append(p)
        chmod(p, mode)
    monkeypatch.setattr(os, 'chmod', another_worker_protects)
    conftest.sync_template(tpl, None, store, src=str(src))
    assert len(raced) == 2
    assert [os.stat(osp.join(tpl, n)).st_ino == i for n, i in ino.items()] == [True, False, True] and not osp.exists(osp.join(tpl, 'kitlib', 'old'))
    assert Path(tpl, 'kitlib', 'b.py').read_text(encoding='utf-8') == 'y = 2'
    assert sorted(p.read_text(encoding='utf-8') for p in Path(store).rglob('*.py')) == ['x = 1', 'y = 1', 'y = 2', 'z = 1']
    assert not [p for p in Path(store).rglob('*.py') if os.access(p, os.W_OK)]   # a removed link leaves the other runs' copies read-only


def test_slot_kit_copy_matches_the_next_runs_template(tmp_path):
    """A slot copy whose files match the next run's template is not relinked; writable files stay guarded."""
    import shutil
    from conftest import KitTemplate
    a = str(tmp_path / 'slot' / 'kit')
    src = tmp_path / 'src'
    src.mkdir()
    (src / 'a.json').write_text('{}', encoding='utf-8')
    (src / 'a.py').write_text('x = 1', encoding='utf-8')
    for run in ('r1', 'r2'):   # each run builds its template as copy_kit does: the source's time kept
        os.makedirs(tmp_path / run)
        shutil.copy2(src / 'a.json', tmp_path / run / 'a.json')
        os.link(src / 'a.py', tmp_path / run / 'a.py')   # .py: one store file per content
    KitTemplate(str(tmp_path / 'r1')).fresh(a)
    t2 = KitTemplate(str(tmp_path / 'r2'))
    ino = os.stat(osp.join(a, 'a.py')).st_ino
    t2.fresh(a)
    assert os.stat(osp.join(a, 'a.py')).st_ino == ino   # the next run's template matches: not relinked
    assert osp.samefile(osp.join(a, 'a.json'), tmp_path / 'r2' / 'a.json')   # writable: this run's pristine, check() guards it
    with open(osp.join(a, 'a.json'), 'w', encoding='utf-8') as fh:
        fh.write('{"x": 1}')
    with pytest.raises(AssertionError):
        t2.check()


def test_store_link_writes_a_py_version_once(tmp_path):
    """Each version of a file is stored once, read-only; a store entry written through a link is never reused."""
    from conftest import store_link, store_prune
    src, store, used = tmp_path / 'm.py', str(tmp_path / 'store'), set()
    src.write_text('X = 1\n', encoding='utf-8')
    a, b = str(tmp_path / 'a' / 'm.py'), str(tmp_path / 'b' / 'm.py')
    os.makedirs(osp.dirname(a)), os.makedirs(osp.dirname(b))
    assert store_link(str(src), a, store, used) and store_link(str(src), b, store, used)
    assert osp.samefile(a, b) and not os.access(b, os.W_OK)
    key = next(iter(used))
    os.chmod(osp.join(store, key, 'm.py'), 0o666)   # a write through a link (a cleanup left it writable): never trusted again
    with open(a, 'w', encoding='utf-8') as fh:
        fh.write('X = 2\n')
    c = str(tmp_path / 'c' / 'm.py')
    os.makedirs(osp.dirname(c))
    assert store_link(str(src), c, store) is False and not osp.exists(c)
    store_prune(store, set(), days=0)
    assert osp.isdir(osp.join(store, key))   # still linked by a and b: kept
    for p in (a, b):
        os.chmod(p, 0o666)
        os.remove(p)
    store_prune(store, {key}, days=0)
    assert osp.isdir(osp.join(store, key))   # this tree's version: kept
    store_prune(store, set(), days=0)
    assert not osp.exists(osp.join(store, key))
    assert store_link(str(src), str(tmp_path / 'none' / 'm.py'), store) is False   # no target folder: the caller copies


def _git_src(tmp_path):
    """A tiny kit source repo (files staged, nothing committed) and a git runner -> (src, git, tree)."""
    src = tmp_path / 'src'
    (src / 'kitlib').mkdir(parents=True)
    for f, t in (('a.md', 'a'), ('gone.md', 'x'), ('kitlib/b.json', '{}')):
        (src / f).write_text(t, encoding='utf-8')
    g = lambda d, *a: git(d, *a).stdout.strip()
    g(src, 'init', '-q')
    g(src, 'add', '-A')
    return src, g, g(src, 'write-tree')


@pytest.mark.real   # real git
def test_a_test_repo_holds_no_hook_samples(tmp_path):   # the test process's own git and a child's (clean_env)
    git(tmp_path, 'init', '-q', 'own')
    subprocess.run(['git', 'init', '-q', str(tmp_path / 'child')], env=clean_env(str(tmp_path / 'home')), check=True)
    for d in ('own', 'child'):
        assert not os.listdir(tmp_path / d / '.git' / 'hooks') and (tmp_path / d / '.git' / 'info' / 'exclude').is_file()


@pytest.mark.smoke
@pytest.mark.real   # real git
def test_slot_git_resets_a_dirty_checkout_to_the_next_tree(tmp_path):   # a 12 MB git kit copy per test, 10.7 MB per worktree add
    from conftest import slot_git
    (src, git, t1), slot = _git_src(tmp_path), str(tmp_path / 'slot')
    kc = slot_git(slot, t1, push=True, src=str(src))
    og = osp.join(slot, 'git', 'origin.git')
    assert git(kc, 'rev-parse', 'HEAD') == git(og, 'rev-parse', 'main') == git(kc, 'rev-parse', 'origin/main')
    keep = os.stat(osp.join(kc, 'kitlib', 'b.json')).st_mtime_ns
    (Path(kc) / 'a.md').write_text('dirty', encoding='utf-8')
    (Path(kc) / 'new.txt').write_text('x', encoding='utf-8')
    (Path(kc) / '.git' / 'hooks' / 'pre-commit').write_text('exit 1', encoding='utf-8')
    git(kc, 'branch', 'extra')
    git(kc, 'remote', 'remove', 'origin')
    exclude = (Path(kc) / '.git' / 'info' / 'exclude').read_text(encoding='utf-8')
    (Path(kc) / '.git' / 'info' / 'exclude').write_text('new.txt\n', encoding='utf-8')
    (Path(kc) / '.git' / 'rebase-merge').mkdir()   # a rebase a test left half done
    git(kc, 'worktree', 'add', '-q', '-b', 'wt2', str(tmp_path / 'wt2'))
    (src / 'a.md').write_text('a2', encoding='utf-8')
    (src / 'gone.md').unlink()
    git(src, 'add', '-A')
    t2 = git(src, 'write-tree')
    assert slot_git(slot, t2, src=str(src)) == kc
    assert (Path(kc) / 'a.md').read_text(encoding='utf-8') == 'a2' and not (Path(kc) / 'gone.md').exists() and not (Path(kc) / 'new.txt').exists()
    assert os.stat(osp.join(kc, 'kitlib', 'b.json')).st_mtime_ns == keep   # an unchanged file is never written again
    assert git(kc, 'for-each-ref', '--format=%(refname)') == 'refs/heads/main' and not git(og, 'for-each-ref')   # push=False: origin empty
    assert not (Path(kc) / '.git' / 'hooks' / 'pre-commit').exists() and git(kc, 'remote') == 'origin' and not git(kc, 'status', '--porcelain')
    assert (Path(kc) / '.git' / 'info' / 'exclude').read_text(encoding='utf-8') == exclude and not (Path(kc) / '.git' / 'rebase-merge').exists()
    assert len(git(kc, 'worktree', 'list').splitlines()) == 1
    head = git(kc, 'rev-parse', 'HEAD')
    assert slot_git(slot, t2, src=str(src)) == kc and git(kc, 'rev-parse', 'HEAD') == head and git(kc, 'rev-list', '--count', 'HEAD') == '1'
