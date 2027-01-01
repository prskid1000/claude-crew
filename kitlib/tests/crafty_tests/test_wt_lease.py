"""wt_lease: wt lease / release (kitlib/crafty/lib/wt_lease.py): branch-name clashes, the dry run, the off-standard name hint, a shared-name release.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area wt-lease. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json

import pytest
from crafty.lib import wt_lease as L, wt_pool as P
from helpers import git


def test_ref_name_clash_parent_and_child():
    refs = ['refs/heads/fix/14z-x', 'refs/remotes/origin/f/a', 'refs/heads/main']
    assert P.ref_name_clash('fix', refs) == 'fix/14z-x'   # `fix` cannot sit beside `fix/...`
    assert P.ref_name_clash('f/a/b', refs) == 'f/a'
    assert P.ref_name_clash('fix/other', refs) == '' and P.ref_name_clash('feature', refs) == ''
    # wt lease: an off-standard name cut off from one existing branch leases that branch; a stub (no whole task tag), none or two -> ''
    assert P.ref_name_prefix('fix/14z-', refs) == 'fix/14z-x' and P.ref_name_prefix('f/', refs) == ''
    assert P.ref_name_prefix('f/CU-1', ['refs/heads/f/CU-14z-a']) == '' and P.ref_name_prefix('f/CU-14z-', ['refs/heads/f/CU-14z-a']) == 'f/CU-14z-a'
    assert P.ref_name_prefix('fix', refs) == '' and P.ref_name_prefix('f/a', refs) == '' and P.ref_name_prefix('', refs) == ''
    # the lease hint names a bare task id only: a slashless non-id name gets none
    from _kit import tracker
    import re
    rx = tracker.task_tag_rx()
    if rx:
        m = re.search(rx.replace('(?<id>', '(?P<id>'), 'hotfix-login')
        assert not P._is_task_id('hotfix-login') and not P._is_task_id('fix/a') and (not m or m.group(0) != 'hotfix-login')


@pytest.mark.real
def test_new_branch_clash_reads_a_real_repo(tmp_path):
    import subprocess
    r = str(tmp_path)
    for a in (['init', '-q', '-b', 'main'], ['commit', '-q', '--allow-empty', '-m', 'i'], ['branch', 'fix/14z-x']):
        git(r, *a)   # no origin: its ls-remote adds nothing
    assert P.new_branch_clash(r, 'fix') == 'fix/14z-x' and P.new_branch_clash(r, 'fix/other') == ''
    # branch_line: an existing branch's own line wins over the repo default (learny-11: an HM branch on main leased against rm/x)
    o = str(tmp_path / 'o')
    for a in (['clone', '-q', r, o], ['-C', o, 'checkout', '-q', '-b', 'rm/x'], ['-C', o, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'rm'],
              ['-C', o, 'push', '-q', 'origin', 'rm/x'], ['-C', o, 'checkout', '-q', '-b', 'fix/hm', 'origin/main'],
              ['-C', o, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'hm']):
        subprocess.run(['git', *a], check=True, capture_output=True)
    assert P.branch_line(o, 'fix/hm', ['main', 'rm/x']) == 'main' and P.branch_line(o, 'fix/new', ['main', 'rm/x']) == ''


@pytest.mark.real
def test_lease_dry_run_takes_nothing(monkeypatch, tmp_path, capsys):
    """wt lease -DryRun previews: no wait file, slot lease, task claim or branch."""
    import subprocess
    from types import SimpleNamespace
    r, kit = str(tmp_path / 'repo'), tmp_path / 'kit'
    for a in (['init', '-q', '-b', 'main', r], ['-C', r, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'i'],
              ['-C', r, 'remote', 'add', 'origin', r]):
        subprocess.run(['git', *a], check=True, capture_output=True)
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, *a, **kw: str(kit / name))
    monkeypatch.setattr(L, 'resolve_wt_repo', lambda x: x)
    monkeypatch.setattr(L, 'pool_size', lambda x: 2)
    monkeypatch.setattr(L, '_task_items', lambda: SimpleNamespace(naming_on=lambda: False))
    gate = []
    monkeypatch.setattr(L, '_prior_gate', lambda o, repo, what, claim_it=True: gate.append(claim_it))
    o = SimpleNamespace(agent='devy-x', repo=r, branch='f/x-y', dir='', task='', session='s1', target='main', paths=[], override='', root='',
                        wait_minutes=0, scope='', link_from='', dry_run=True)
    P.wt_lease(o)
    assert capsys.readouterr().out.startswith('dry run:  would lease f/x-y (new, from origin/main)') and gate == [False]
    assert not list(kit.rglob('*.json')) and not (kit / 'wt-slots' / 'wait').exists() and subprocess.run(['git', '-C', r, 'show-ref', '--verify', '--quiet', 'refs/heads/f/x-y']).returncode != 0
    wtd = str(tmp_path / 'linked')   # a placeholder -Branch falls back to the linked worktree's branch, a real one is kept
    subprocess.run(['git', '-C', r, 'worktree', 'add', '-q', '-b', 'f/linked', wtd], check=True, capture_output=True)
    o.dir, o.branch = wtd, 'Unknown'
    P.wt_lease(o)
    assert o.branch == 'f/linked'
    o.dir, o.branch = wtd, 'HEAD'
    P.wt_lease(o)
    assert o.branch == 'f/linked'
    o.branch = 'f/x-y'
    P.wt_lease(o)
    assert o.branch == 'f/x-y'
    # no answer from git: the lease stops and every slot record stays (it once read as "no slot there" and freed them all)
    real, held = P.git, kit / 'wt-slots' / f"{P.slot_leaf(1, 'repo')}.json"
    monkeypatch.setattr(P, 'slot_file', lambda leaf: str(kit / 'wt-slots' / f'{leaf}.json'))
    monkeypatch.setattr(L, 'slot_file', P.slot_file)
    held.parent.mkdir(parents=True, exist_ok=True)
    held.write_text(json.dumps({'slot': 'S', 'n': 1, 'repo': r, 'branch': 'f/other', 'agent': 'devy-other'}), encoding='utf-8')
    monkeypatch.setattr(P, 'git', lambda d, *a, **kw: real(d, 'no-such-verb') if a[:2] == ('worktree', 'list') else real(d, *a, **kw))
    o.dry_run = False
    with pytest.raises(P.WtError, match='worktree list'):
        P.wt_lease(o)
    assert held.exists()
    o.wait_minutes, asked = 5, []   # with time left it asks again and keeps its place

    def wait(sec):
        asked.append(sec)
        if len(asked) > 1:
            raise KeyboardInterrupt
    monkeypatch.setattr('_kit.net.poll_wait', wait)
    with pytest.raises(KeyboardInterrupt):
        P.wt_lease(o)
    assert asked == [20, 20] and held.exists()
    monkeypatch.setattr(P, 'git', real)   # a slot whose holder is gone changes hands: the edits put aside for its branch stay in their file
    s, aside = tmp_path / P.slot_leaf(1, 'repo'), tmp_path / 'detached~1.patch'
    git(r, 'worktree', 'add', '-q', '--detach', str(s), 'main')
    P.set_meta(str(s), 'slot', 1)
    P.set_meta(str(s), 'carry', str(aside))
    aside.write_text('x')
    monkeypatch.setattr('_kit.leases.update_lease', lambda lo: False)

    def log(what, *a):
        if what == 'release':
            raise KeyboardInterrupt
    monkeypatch.setattr('_kit.leases.write_lease_log', log)
    capsys.readouterr()
    with pytest.raises(KeyboardInterrupt):
        P.wt_lease(o)
    assert not P.meta(str(s), 'carry') and aside.exists() and f'git -C <worktree> apply --3way {aside}' in capsys.readouterr().out   # no lease lists a detached one
    P.set_meta(str(s), 'carry', str(aside))
    monkeypatch.setattr(L, 'git', lambda d, *a, **kw: real(d, 'no-such-verb'))
    with pytest.raises(P.WtError, match='wt sync again'):   # an unread branch is no other branch
        P.own_carry(str(s))
    assert P.meta(str(s), 'carry')


@pytest.mark.real
def test_lease_off_standard_branch_hint(monkeypatch, tmp_path):
    """A branch off the naming standard errors with the tracker's valid name; a tracker failure drops the hint, a coding error surfaces."""
    import subprocess
    from types import SimpleNamespace
    r, kit = str(tmp_path / 'repo'), tmp_path / 'kit'
    for a in (['init', '-q', '-b', 'main', r], ['-C', r, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'i'],
              ['-C', r, 'remote', 'add', 'origin', r]):
        subprocess.run(['git', *a], check=True, capture_output=True)
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, *a, **kw: str(kit / name))
    monkeypatch.setattr(L, 'resolve_wt_repo', lambda x: x)
    monkeypatch.setattr(L, 'pool_size', lambda x: 2)
    state = {'tb': lambda t: 'f/t1-slug'}
    ti = SimpleNamespace(naming_on=lambda: True, test_task_branch=lambda t, b: None, task_branch=lambda t: state['tb'](t),
                         _kb=lambda: SimpleNamespace(plugin=lambda n: SimpleNamespace(name_problem=lambda k, b: 'bad shape')))
    monkeypatch.setattr(L, '_task_items', lambda: ti)
    o = SimpleNamespace(agent='devy-x', repo=r, branch='Weird', dir='', task='T1', session='s1', target='main', paths=[], override='', root='',
                        wait_minutes=0, scope='', link_from='', dry_run=True)
    with pytest.raises(P.WtError, match='valid name: f/t1-slug'):
        P.wt_lease(o)
    state['tb'] = lambda t: (_ for _ in ()).throw(OSError('offline'))
    with pytest.raises(P.WtError) as e:
        P.wt_lease(o)
    assert 'valid name' not in str(e.value)
    state['tb'] = lambda t: (_ for _ in ()).throw(TypeError('bug'))
    with pytest.raises(TypeError):
        P.wt_lease(o)

    def held(*a, **k):
        raise RuntimeError('T1 already exists')
    state['tb'], o.branch = lambda t: 'f/t1-slug', 'f/t1-slug'
    monkeypatch.setattr(L, '_prior_gate', held)
    monkeypatch.setattr(L, 'prior_reuse', lambda t, r: ['fix/a'])
    with pytest.raises(P.WtError, match='reuse: crafty.py wt lease .*-Branch fix/a'):
        P.wt_lease(o)
    from crafty.lib import wt
    o.name, o.root = 'n', str(tmp_path / 'trees')
    monkeypatch.setattr(wt.P, 'pool_size', lambda x: 0)
    monkeypatch.setattr(wt.P, 'resolve_wt_repo', lambda x: x)
    with pytest.raises(P.WtError, match='(?s)reuse: crafty.py wt new .*-Branch fix/a.*on purpose: .*-Branch f/t1-slug -Override'):
        wt._new(o)


def test_release_by_shared_name_without_a_session_is_refused(monkeypatch, tmp_path):
    """wt release -Agent <id> with 2+ slots and no session refuses and asks for -Dir; nothing is freed."""
    import json
    from types import SimpleNamespace
    for n, repo in (('falcon-py.json', 'D:/r/svc-api'), ('heron-py.json', 'D:/r/svc-api')):
        (tmp_path / n).write_text(json.dumps({'slot': n[:-5], 'agent': 'devy-x', 'repo': repo, 'path': str(tmp_path / 'gone')}), encoding='utf-8')
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, **kw: str(tmp_path))
    monkeypatch.setattr(L, 'lease_session', lambda *a: '')
    for rp in ('', 'D:/r/svc-api'):
        with pytest.raises(P.WtError, match='-Dir'):
            P.wt_release(SimpleNamespace(agent='devy-x', dir='', repo=rp, session='', force=False, reason=''))
    assert len(list(tmp_path.glob('*.json'))) == 2


@pytest.mark.real
@pytest.mark.parametrize('hook', ['', '#!/bin/sh\nexit 1\n', *(f'#!/bin/sh\n{x}\nexit 1\n' for x in ('echo clobber > b.txt', 'echo clobber > b.txt; git add b.txt', 'git reset -q', 'git add -N .',
                                                                                  'git update-index --assume-unchanged b.txt; echo clobber > b.txt'))])
def test_release_keeps_an_edit_beside_a_removed_file(monkeypatch, tmp_path, hook):
    """A git rm'd file and a non-ASCII name beside an edit: all saved (WIP commit, or a patch when the hook refuses), the slot clean, the secret-named file untouched."""
    import json
    import os
    from types import SimpleNamespace
    r, s, kit = tmp_path / 'repo', tmp_path / 'slot', tmp_path / 'kit'
    r.mkdir()
    git(r, 'init', '-q', '-b', 'main')
    git(r, 'config', 'core.autocrlf', 'false')
    for n in 'ab':
        (r / f'{n}.txt').write_text(n)
    (r / 'c.cs').write_bytes(b'c\r\n')
    git(r, 'add', '.')
    git(r, 'commit', '-qm', 'i')
    git(r, 'worktree', 'add', '-q', '-b', 'f/x', str(s))
    if hook:
        (r / '.git' / 'hooks').mkdir(exist_ok=True)
        (r / '.git' / 'hooks' / 'pre-commit').write_text(hook, newline='\n')
    git(s, 'rm', '-q', 'a.txt')
    (s / 'b.txt').write_text('my work')
    (s / 'caf\u00e9.txt').write_text('new')
    (s / 'credentials.json').write_text('mine')
    if hook == '#!/bin/sh\nexit 1\n':   # clean by its stat data only (a CRLF blob under `text`): not taken for a hook's edit
        os.utime(s / 'c.cs', (1e9, 1e9))
        git(s, 'add', 'c.cs')
        (r / '.git' / 'info').mkdir(exist_ok=True)
        (r / '.git' / 'info' / 'attributes').write_text('*.cs text\n')
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, *a, **kw: (kit / name).mkdir(parents=True, exist_ok=True) or str(kit / name))
    monkeypatch.setattr(L, 'lease_session', lambda *a: '')
    P.paths.kit_path('wt-slots')
    (kit / 'wt-slots' / 's.json').write_text(json.dumps({'slot': 'S', 'n': 1, 'repo': str(r), 'path': str(s), 'branch': 'f/x', 'agent': 'me'}), encoding='utf-8')
    aside = tmp_path / 'f_x~1.patch'   # edits wt sync put aside and never brought back: they leave the slot with their branch
    aside.write_text('x')
    P.set_meta(str(s), 'carry', str(aside))
    P.wt_release(SimpleNamespace(agent='', dir=str(s), repo='', session='', force=False, reason=''))
    assert not P.meta(str(s), 'carry') and aside.exists()
    kept = ''.join(p.read_text(encoding='utf-8') for p in (kit / 'wip-patches').glob('*.patch')) if hook else git(r, 'show', 'f/x').stdout
    assert 'my work' in kept and 'deleted file' in kept and '+new' in kept and git(s, 'status', '--porcelain').stdout.strip() == '?? credentials.json'
    parked = json.loads((kit / 'wt-slots' / 's.json').read_text(encoding='utf-8'))
    assert (s / 'credentials.json').read_text() == 'mine' and 'credentials' not in kept and 'credentials.json' in parked['parkedWhy']
    assert bool(list(kit.glob('wip-patches/*.hook-diff'))) == ('clobber' in hook)


def test_a_task_the_tracker_lacks_gets_the_command_without_it(monkeypatch):
    """wt lease and wt new on an item without a tracker task: the refusal ends with the exact command that needs none."""
    from types import SimpleNamespace

    def gone(t):
        raise RuntimeError(f'tracker view {t} failed (Task not found)')
    monkeypatch.setattr(L, '_task_items', lambda: SimpleNamespace(task_branch=gone))
    o = SimpleNamespace(task='SEC-7', repo='shop', agent='devy-x')
    with pytest.raises(P.WtError) as ex:
        P.branch_of_task(o, 'lease', ' -Agent devy-x')
    assert str(ex.value).splitlines() == ['tracker view SEC-7 failed (Task not found)',
                                          "no tracker task for SEC-7: crafty.py wt lease -Repo shop -Branch fix/sec-7 -Agent devy-x -Override 'SEC-7 has no tracker task'"]

    def cut(t):
        raise RuntimeError(f'tracker (x): task view failed (exit 1): failed to fetch task {t}: API error (HT...')   # the CLI cuts its reason: said as a condition
    monkeypatch.setattr(L, '_task_items', lambda: SimpleNamespace(task_branch=cut))
    with pytest.raises(P.WtError, match=r"\nif the tracker has no task SEC-7 \(look first\): crafty.py wt lease -Repo shop -Branch fix/sec-7"):
        P.branch_of_task(o, 'lease', '')
    for why in ('HTTP 503 Service Unavailable', 'task view failed: 401 token expired', 'the tracker CLI is not on PATH', 'wt: task SEC-7 has no kit key: pass -Branch, or key the task first'):   # the task is there, or nobody knows

        def fail(t, why=why):
            raise RuntimeError(why)
        monkeypatch.setattr(L, '_task_items', lambda f=fail: SimpleNamespace(task_branch=f))
        with pytest.raises(RuntimeError) as ex:
            P.branch_of_task(o, 'lease', '')
        assert str(ex.value) == why
    monkeypatch.setattr(L, '_task_items', lambda: SimpleNamespace(task_branch=lambda t: 'fix/' + t))
    assert P.branch_of_task(o, 'lease', '') == 'fix/SEC-7'


def test_a_prior_work_refusal_offers_the_found_branches_of_this_repo(monkeypatch):
    found = [{'kind': 'branch', 'repo': 'D:/r/api', 'ref': 'origin/fix/a'}, {'kind': 'commit', 'repo': 'api', 'ref': 'abc', 'branches': ['fix/b', 'fix/a']},
             {'kind': 'branch', 'repo': 'web', 'ref': 'fix/c'}, {'kind': 'commit', 'repo': 'api', 'branches': ['HEAD', 'staging']}]
    monkeypatch.setattr(L, 'keep_branch_rx', lambda r: '^(staging)$')
    monkeypatch.setattr(L, 'read_state', lambda f: {'prior': {'found': found}})
    monkeypatch.setattr(L.paths, 'task_file', lambda t: t)
    assert L.prior_reuse('T1', 'D:\\w\\api') == ['fix/a', 'fix/b']


def test_lease_refuses_a_passed_empty_branch():
    from _kit import cli
    from crafty.lib.wt import wt
    for tokens in (['lease', '-Repo', 'r', '-Branch', ''], ['lease', '-Branch', '-Agent', 'a']):
        args, named = cli.parse(wt, tokens, 'wt')
        with pytest.raises(cli.Stop, match='empty -Branch'):
            wt(*args, **named)


@pytest.fixture
def slot(monkeypatch, tmp_path):
    """A repo, its worktree s as slot S leased by me, and the release of it."""
    from types import SimpleNamespace
    r, s, kit = tmp_path / 'repo', tmp_path / 'slot', tmp_path / 'kit'
    r.mkdir()
    git(r, 'init', '-q', '-b', 'main')
    (r / 'a.txt').write_text('a')
    git(r, 'add', '.')
    git(r, 'commit', '-qm', 'i')
    git(r, 'worktree', 'add', '-q', '-b', 'f/x', str(s))
    monkeypatch.setattr(P.paths, 'kit_path', lambda name, *a, **kw: (kit / name).mkdir(parents=True, exist_ok=True) or str(kit / name))
    monkeypatch.setattr(L, 'lease_session', lambda *a: '')
    P.paths.kit_path('wt-slots')
    f = kit / 'wt-slots' / 'slot.json'

    def release():
        f.write_text(json.dumps({'slot': 'S', 'n': 1, 'repo': str(r), 'path': str(s), 'branch': 'f/x', 'agent': 'me'}), encoding='utf-8')
        P.wt_release(SimpleNamespace(agent='', dir=str(s), repo='', session='', force=False, reason=''))
        return json.loads(f.read_text(encoding='utf-8')) if f.exists() else None
    return SimpleNamespace(r=r, s=s, release=release, row=f)


@pytest.mark.real
def test_release_keeps_commits_no_branch_holds(slot, capsys):
    """Commits made on a detached HEAD went with the slot's next switch, without a word."""
    git(slot.s, 'switch', '-q', '--detach')
    git(slot.s, 'commit', '-q', '--allow-empty', '-m', 'lost work')
    sha = git(slot.s, 'rev-parse', 'HEAD').stdout.strip()
    assert slot.release() is None and f'refs/kit/tips/S-{sha[:12]}' in capsys.readouterr().out
    assert git(slot.r, 'rev-parse', f'refs/kit/tips/S-{sha[:12]}').stdout.strip() == sha
    assert slot.release() is None and 'refs/kit/tips' not in capsys.readouterr().out   # held now: said once


@pytest.mark.real
def test_release_parks_a_stopped_rebase_under_its_branch(slot, capsys):
    """A slot freed in a stopped rebase made each next lease fail at its switch."""
    (slot.s / 'a.txt').write_text('mine')
    git(slot.s, 'commit', '-qam', 'mine')
    (slot.r / 'a.txt').write_text('main')
    git(slot.r, 'commit', '-qam', 'main')
    git(slot.s, 'rebase', 'main', check=False)
    git(slot.s, 'checkout', '-q', '--theirs', 'a.txt')
    git(slot.s, 'add', 'a.txt')
    git(slot.s, 'commit', '-qm', 'half')   # clean, the rebase still open
    lease = slot.release()
    assert lease['parked'] and lease['branch'] == 'f/x' and 'wt lease -Branch f/x' in capsys.readouterr().out
    assert P.open_op(str(slot.s)) == ('rebase', 'f/x') and P.wt_dirty(str(slot.s)) == ['!! open rebase']


@pytest.mark.real
def test_a_lease_resumes_a_stopped_rebase_and_keeps_a_loose_commit(slot, monkeypatch, capsys):
    from types import SimpleNamespace
    git(slot.r, 'remote', 'add', 'origin', str(slot.r))
    git(slot.r, 'fetch', '-q', 'origin')
    P.set_meta(str(slot.s), 'slot', 1)
    for k, v in (('resolve_wt_repo', lambda x: x), ('pool_size', lambda x: 1), ('_task_items', lambda: SimpleNamespace(naming_on=lambda: False)), ('_prior_gate', lambda *a, **k: None)):
        monkeypatch.setattr(L, k, v)
    lease = lambda br: P.wt_lease(SimpleNamespace(agent='me', repo=str(slot.r), branch=br, dir='', task='', session='s1', target='main', paths=[], override='', root='',
                                                  wait_minutes=0, scope='', link_from='', dry_run=False))
    row = lambda: json.loads(slot.row.read_text(encoding='utf-8'))
    git(slot.s, 'commit', '-q', '--allow-empty', '-m', 'mine')
    git(slot.s, 'rebase', '-q', '--exec', 'false', 'HEAD~1', check=False)   # stopped, clean
    assert slot.release()['parked']
    lease('f/x')
    assert 'f/x: its rebase is still open' in capsys.readouterr().out and P.open_op(str(slot.s)) == ('rebase', 'f/x')
    assert not row().get('parked') and row()['branch'] == 'f/x'
    git(slot.s, 'rebase', '--abort')
    git(slot.s, 'switch', '-q', '--detach')
    git(slot.s, 'commit', '-q', '--allow-empty', '-m', 'loose')
    sha = git(slot.s, 'rev-parse', 'HEAD').stdout.strip()
    slot.row.unlink()   # a free slot
    lease('f/y')
    assert sha in git(slot.r, 'for-each-ref', '--format=%(objectname)', 'refs/kit/tips').stdout and git(slot.s, 'branch', '--show-current').stdout.strip() == 'f/y'


@pytest.mark.real
def test_release_in_a_bisect_or_a_loose_merge(slot, capsys):
    """A bisect stops no switch: the slot is free. A merge on no branch names the way out: no lease could resume it."""
    git(slot.s, 'commit', '-q', '--allow-empty', '-m', 'two')
    git(slot.s, 'bisect', 'start', 'HEAD', 'main')
    assert slot.release() is None
    git(slot.s, 'bisect', 'reset')
    git(slot.s, 'switch', '-q', '--detach')
    git(slot.r, 'commit', '-q', '--allow-empty', '-m', 'main')
    git(slot.s, 'merge', '-q', '--no-commit', '--no-ff', 'main')
    assert slot.release()['parked']
    out = capsys.readouterr().out
    assert f'then wt release -Dir {slot.s}' in out and '<branch>' not in out


@pytest.mark.real
def test_a_git_that_gives_no_status_frees_nothing(slot, monkeypatch, capsys):
    from _kit.proc import ExeResult
    real = P.git
    monkeypatch.setattr(P, 'git', lambda d, *a, **k: ExeResult(-1, '', 'git timed out', True) if 'status' in a or 'log' in a else real(d, *a, **k))
    assert P.wt_dirty(str(slot.s))[0].startswith('!! ' + P.NO_STATUS)
    assert not slot.release().get('parked') and 'KEPT S' in capsys.readouterr().out
    git(slot.r, 'branch', 'lane/x', 'f/x')
    git(slot.s, 'commit', '-q', '--allow-empty', '-m', 'own')
    git(slot.r, 'branch', '-f', 'lane/x', 'f/x')
    v = P.branch_verdict(str(slot.r), 'lane/x', {}, idle_hours=0, ignore_checkout=True)
    assert not v['delete'] and 'no commit list' in v['why'], v
