"""orphans (bossy/lib/orphans.py): a clean worktree pushed under another name is no orphan and its old record closes; work only in
its checkpoint copy origin/wip/<branch> is rescued to origin/<branch>, its record open (main 2026-12-04).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area orphans-pushed. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, os, subprocess, sys, types
import os.path as osp

import pytest

from _kit import os_
from bossy.lib import orphans
from helpers import git


@pytest.mark.real
def test_pushed_elsewhere_and_checkpoint_copy(kit_env, tmp_path, monkeypatch, origin_clone):
    org, kc = origin_clone(seed=True)
    old = {'GIT_COMMITTER_DATE': (datetime.datetime.now() - datetime.timedelta(hours=3)).isoformat()}
    pu, c2 = tmp_path / 'pushed-.claude', tmp_path / 'ck2-.claude'
    git(kc, 'worktree', 'add', '-q', '-b', 'wip/pushed', str(pu), 'origin/main')
    git(pu, 'commit', '-q', '--allow-empty', '-m', 'pu', env=old)
    git(pu, 'push', '-q', 'origin', 'HEAD:refs/heads/wip/kit/pushed')   # pushed under another name
    git(kc, 'worktree', 'add', '-q', '-b', 'kit/ck2', str(c2), 'origin/main')
    git(c2, 'commit', '-q', '--allow-empty', '-m', 'c2', env=old)
    git(c2, 'push', '-q', 'origin', 'HEAD:refs/heads/wip/kit/ck2')   # only its checkpoint copy
    for n in ('n.txt', 'deploy.PFX'):   # a secret-named file, any case: kept untracked, never pushed
        (c2 / n).write_text('x', encoding='utf-8')
        os.utime(c2 / n, (0, (datetime.datetime.now() - datetime.timedelta(hours=3)).timestamp()))
    git(kc, 'fetch', '-q', 'origin')
    from crafty.lib import process_gates
    def fake_env():
        os.environ['KIT_ORPHAN_T'] = '1'
        return {'KIT_ORPHAN_T': None}   # its prior value: unset
    monkeypatch.setattr(process_gates, 'set_commit_env', fake_env)
    git(c2, 'add', 'n.txt')
    tx = tmp_path / 'agent-c2.jsonl'   # its agent still writes: a row a sweep marked left (12-22 kitty-settings-24) keeps the rescue out
    tx.write_text('{}', encoding='utf-8')
    orphans.orphan_work(auto_fix=True, kit=str(kc), board=[{'agent': 'k', 'run': 'ck2', 'status': 'left', 'transcript': str(tx)}], grace_min=10, rescue_min=10)
    assert git(c2, 'diff', '--cached', '--name-only').stdout.split() == ['n.txt'] and not osp.exists(osp.join(orphans.paths.kit_path('orphans'), 'ck2-.claude.json'))
    orphans.orphan_work(auto_fix=True, kit=str(kc), board=[{'agent': 'k', 'run': 'ck2', 'status': 'left', 'holderPid': os.getpid(), 'beat': '2026-01-01T00:00:00Z'}],
                        grace_min=10, rescue_min=10)   # marked left, its session process lives: recorded, never committed or reset
    assert git(c2, 'diff', '--cached', '--name-only').stdout.split() == ['n.txt'] and not git(org, 'branch', '--list', 'kit/ck2').stdout.strip()
    assert orphans.orphan_work(auto_fix=True, kit=str(kc), board=[], grace_min=10, rescue_min=10)[0].endswith('WIP pushed to origin/kit/ck2')
    assert 'KIT_ORPHAN_T' not in os.environ   # the rescue commit's env is restored
    rf = osp.join(orphans.paths.kit_path('orphans'), 'pushed-.claude.json')
    assert not osp.exists(rf) and not git(org, 'branch', '--list', 'wip/pushed').stdout.strip()
    orphans.save({'name': 'pushed-.claude', 'kind': 'kit worktree', 'path': str(pu), 'branch': 'wip/pushed', 'files': [], 'idleMin': 200,
                  'done': '1 unpushed commit(s)', 'rescued': True, 'patch': '', 'relaunch': ''})
    recs = orphans.orphan_records(str(kc))
    assert not [r for r in recs if r['branch'] == 'wip/pushed'] and not osp.exists(rf)   # its old record closes
    assert [r['rescued'] for r in recs if r['branch'] == 'kit/ck2'] == [True]
    assert git(org, 'log', '-1', '--format=%s', 'kit/ck2^').stdout.strip() == 'c2'
    assert git(org, 'ls-tree', '-r', '--name-only', 'kit/ck2').stdout.split() == ['n.txt'] and (c2 / 'deploy.PFX').exists()


@pytest.mark.real
def test_the_land_train_branch_is_no_orphan(kit_env, origin_clone):
    org, kc = origin_clone(seed=True)
    old = {'GIT_COMMITTER_DATE': (datetime.datetime.now() - datetime.timedelta(hours=3)).isoformat()}
    git(kc, 'commit', '-q', '--allow-empty', '-m', 'train work', env=old)
    git(kc, 'push', '-q', 'origin', 'HEAD:refs/heads/kit/train')   # commits not on main: the train's own tip
    git(kc, 'reset', '-q', '--hard', 'origin/main')
    git(kc, 'fetch', '-q', 'origin')
    orphans.orphan_work(kit=str(kc), board=[], grace_min=10)
    assert not osp.exists(osp.join(orphans.paths.kit_path('orphans'), 'kit-train.json'))
    assert (orphans._count(str(kc), 'origin/main..main'), orphans._count(str(kc), 'origin/gone..main')) == (0, 1)   # a failed count is no proof
    git(kc, 'push', '-q', 'origin', 'HEAD:refs/heads/wip/f/s')   # a slot's rescue, its work on main, its target deleted: closed
    orphans.save({'name': 's-f-s', 'kind': 'pool slot', 'path': '', 'repo': str(kc), 'branch': 'f/s', 'target': 'gone', 'files': [], 'idleMin': 200, 'done': 'x', 'rescued': True, 'patch': '', 'relaunch': ''})
    assert not [r for r in orphans.orphan_records(str(kc)) if r['name'] == 's-f-s']
    orphans.save({'name': 'kit-train', 'kind': 'kit branch', 'path': '', 'branch': 'kit/train', 'files': [], 'idleMin': 200, 'done': 'x', 'rescued': False, 'relaunch': ''})
    assert [r for r in orphans.orphan_records(str(kc)) if r['branch'] == 'kit/train'] == []
    git(kc, 'checkout', '-q', '-b', 'kit/picked', 'origin/main')   # its work cherry-picked onto main: a script drops it, no agent
    (kc / 'f.txt').write_text('x\n', encoding='utf-8')
    git(kc, 'add', 'f.txt')
    git(kc, 'commit', '-q', '-m', 'picked', env=old)
    git(kc, 'push', '-q', 'origin', 'HEAD:refs/heads/kit/picked')
    git(kc, 'checkout', '-q', 'main')
    git(kc, 'cherry-pick', 'kit/picked')
    git(kc, 'push', '-q', 'origin', 'main')
    git(kc, 'branch', '-q', '-D', 'kit/picked')
    git(kc, 'fetch', '-q', 'origin')
    orphans.orphan_work(kit=str(kc), board=[], grace_min=10)
    rec = orphans.jsonio.read_json(osp.join(orphans.paths.kit_path('orphans'), 'kit-picked.json'))
    assert 'audit recover --fix' in rec['relaunch'] and not orphans.content_landed(str(kc), 'origin/kit/train')
    wt = kc.parent / 'late-.claude'   # its commits are on main as other commits and its agent is gone: dropped by the script, no agent, no red row
    git(kc, 'worktree', 'add', '-q', '-b', 'kit/late', str(wt), 'origin/kit/picked')
    git(kc, 'push', '-q', 'origin', ':refs/heads/kit/picked')
    git(kc, 'fetch', '-q', '--prune', 'origin')
    rows = lambda: {f['who']: (f['level'], 'audit recover --fix' in f['action']) for f in orphans.supervise_flags_orphans(kit=str(kc), board=[{'agent': 'k', 'run': 'late', 'status': 'left'}])}
    assert rows()['late-.claude'] == ('WATCH', True)
    (wt / 'h.txt').write_text('h', encoding='utf-8')
    git(wt, 'add', 'h.txt')
    git(wt, 'commit', '-q', '-m', 'more', env=old)
    assert rows()['late-.claude'] == ('ACT', False)
    for brief in ('', 'D:/b/handoff.md'):   # handoff is the row's token budget, handoffBrief the file
        orphans.orphan_work(kit=str(kc), board=[{'agent': 'k', 'run': 'late', 'status': 'left', 'handoff': 400000, 'handoffBrief': brief}], grace_min=0)
        said = next(r for r in orphans.orphan_records(str(kc)) if r['branch'] == 'kit/late')['relaunch']
        assert '400000' not in said and ('its handoff D:/b/handoff.md' in said) is bool(brief)
    git(kc, 'worktree', 'remove', '--force', str(wt))
    git(kc, 'checkout', '-q', '-b', 'kit/ren')   # a rename: main got the new file but kept the old one
    git(kc, 'mv', 'f.txt', 'g.txt')
    git(kc, 'commit', '-q', '-m', 'ren')
    git(kc, 'checkout', '-q', 'main')
    (kc / 'g.txt').write_text('x\n', encoding='utf-8')
    git(kc, 'add', 'g.txt')
    git(kc, 'commit', '-q', '-m', 'copy')
    assert not orphans.content_landed(str(kc), 'kit/ren', 'main')


@pytest.mark.real
def test_orphan_done_retires_until_the_tip_moves(kit_env, tmp_path, monkeypatch, origin_clone):
    """bossy.py orphan done: a branch checked and kept out of main (pre-rewrite history) leaves the ORPHAN flags; a new commit reopens it."""
    org, kc = origin_clone(seed=True)
    ow = tmp_path / 'old-.claude'
    git(kc, 'worktree', 'add', '-q', '-b', 'kit/old', str(ow), 'origin/main')
    git(ow, 'commit', '-q', '--allow-empty', '-m', 'old history')
    git(ow, 'push', '-q', 'origin', 'HEAD:refs/heads/kit/old')
    git(kc, 'fetch', '-q', 'origin')
    orphans.save({'name': 'old-.claude', 'kind': 'kit worktree', 'path': str(ow), 'branch': 'kit/old', 'files': [], 'idleMin': 200,
                  'done': '1 unpushed commit(s)', 'rescued': False, 'patch': '', 'relaunch': ''})
    assert [r['name'] for r in orphans.orphan_records(str(kc))] == ['old-.claude']
    assert orphans.orphan('done', name='kit/nope', why='x', kit=str(kc)) == 1 and orphans.orphan('done', name='kit/old', kit=str(kc)) == 2
    assert orphans.orphan('done', name='kit/old', why='pre-rewrite history', kit=str(kc)) == 0
    assert orphans.orphan_records(str(kc)) == []
    orphans.save({'name': 'old-.claude', 'kind': 'kit worktree', 'path': str(ow), 'branch': 'kit/old', 'files': [], 'idleMin': 300,
                  'done': 'x', 'rescued': False, 'patch': '', 'relaunch': ''})   # a supervise sweep re-saves it: still retired
    with monkeypatch.context() as mp:
        mp.setattr(orphans, '_count', lambda *a: pytest.fail('a retired record had its commits counted'))
        assert orphans.orphan_records(str(kc)) == [] and orphans.health_lines_orphans(str(kc)) is None
    (ow / 'wip.txt').write_text('x', encoding='utf-8')
    assert 'old-.claude' in orphans.health_lines_orphans(str(kc))   # work on disk
    assert orphans.orphan('done', name='kit/old', why='again', kit=str(kc)) == 1   # work on disk: refused, never hidden
    (ow / 'wip.txt').unlink()
    git(ow, 'commit', '-q', '--allow-empty', '-m', 'new work')
    with monkeypatch.context() as mp:
        g, asked = orphans._g, []
        mp.setattr(orphans, '_g', lambda d, *a, **k: asked.append(a[0]) or ((128, []) if a[0] == 'for-each-ref' else g(d, *a, **k)))
        assert [r['name'] for r in orphans.orphan_records(str(kc))] == ['old-.claude'] and 'rev-parse' not in asked   # refs not listed: kept
    assert 'old-.claude' in orphans.health_lines_orphans(str(kc))   # session start lists reopened work too
    assert [r['name'] for r in orphans.orphan_records(str(kc))] == ['old-.claude']   # the tip moved: open again
    git(kc, 'commit', '-q', '--allow-empty', '-m', 'gone work')
    git(kc, 'push', '-q', 'origin', 'HEAD:refs/heads/wip/kit/gone')   # a branch deleted after its rescue: only origin/wip/<branch> is left
    git(kc, 'reset', '-q', '--hard', 'origin/main')
    git(kc, 'fetch', '-q', 'origin')
    orphans.save({'name': 'kit-gone', 'kind': 'kit branch', 'path': '', 'branch': 'kit/gone', 'files': [], 'idleMin': 300, 'done': 'x', 'rescued': False, 'relaunch': ''})
    assert sorted(r['name'] for r in orphans.orphan_records(str(kc))) == ['kit-gone', 'old-.claude']   # open before done
    git(org, 'update-ref', '-d', 'refs/heads/wip/kit/gone')   # deleted on origin, not pruned here; a second one still there
    git(kc, 'commit', '-q', '--allow-empty', '-m', 'here work')
    git(kc, 'push', '-q', 'origin', 'HEAD:refs/heads/kit/here')
    git(kc, 'reset', '-q', '--hard', 'origin/main')
    orphans.save({'name': 'kit-here', 'kind': 'kit branch', 'path': '', 'branch': 'kit/here', 'files': [], 'idleMin': 300, 'done': 'x', 'rescued': False, 'relaunch': ''})
    asked, run = [], orphans.proc.run_exe
    monkeypatch.setattr(orphans.proc, 'run_exe', lambda e, a, **k: (asked.append(a) if 'ls-remote' in a else None) or run(e, a, **k))
    assert sorted(r['name'] for r in orphans.orphan_records(str(kc))) == ['kit-here', 'old-.claude'] and len(asked) == 1   # one call for the repo's records
    git(org, 'update-ref', '-d', 'refs/heads/kit/here')
    git(kc, 'push', '-q', 'origin', 'refs/remotes/origin/wip/kit/gone:refs/heads/wip/kit/gone')
    orphans.save({'name': 'kit-gone', 'kind': 'kit branch', 'path': '', 'branch': 'kit/gone', 'files': [], 'idleMin': 300, 'done': 'x', 'rescued': False, 'relaunch': ''})
    assert orphans.orphan('done', name='kit/gone', why='on main', kit=str(kc)) == 0
    assert [r['name'] for r in orphans.orphan_records(str(kc))] == ['old-.claude']   # retired with no tip: stays out
    pf = tmp_path / 'old~orphan.patch'
    pf.write_bytes(b'\xe9')
    orphans.save({'name': 'old-.claude', 'kind': 'kit worktree', 'path': str(ow), 'branch': 'kit/old', 'files': [], 'idleMin': 300, 'done': 'x', 'rescued': True, 'patch': str(pf), 'relaunch': ''})
    assert orphans.orphan('done', name='kit/old', why='superseded', kit=str(kc)) == 0 and pf.exists() and orphans.orphan_records(str(kc)) == []   # its patch is kept
    pf.write_bytes(b'\xe8')
    assert 'old-.claude' in orphans.health_lines_orphans(str(kc))   # a newer patch
    assert [r['name'] for r in orphans.orphan_records(str(kc))] == ['old-.claude']   # a newer rescue reopens it


@pytest.mark.parametrize('said, whole', [('wip: pushed origin/wip/f/x', True), ('wip: pushed origin/wip/f/x; NOT the uncommitted work (git add failed)', False),
                                         ('wip: push refused: x', False)])
def test_a_slot_rescue_says_what_only_this_disk_holds(kit_env, tmp_path, monkeypatch, said, whole):
    recs = []
    monkeypatch.setattr(orphans.host, 'wip_snapshot', lambda *a: said)
    monkeypatch.setattr(orphans, 'save', recs.append)
    monkeypatch.setattr(orphans.util, 'kit_cmd', lambda *a: type('R', (), {'out': 'released'}))
    orphans.orphan_slot({'path': str(tmp_path), 'branch': 'f/x', 'repo': str(tmp_path), 'agent': 'devy-1', 'slot': 's1'})
    assert recs[0]['rescued'] is whole and ('holds the same work' in recs[0]['relaunch']) is whole


def test_a_slot_record_of_a_task_in_test_retires(kit_env, tmp_path, monkeypatch):
    """A pool slot record whose task is in test retires with an INFO; one with local-only work stays ACT."""
    from _kit import tracker
    monkeypatch.setattr(tracker, 'task_tag_rx', lambda: r'(?i)CU-(?P<id>[A-Za-z0-9]+)')
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'name': i, 'status': {'t1': 'in test', 't2': 'in progress', 't3': 'promoted'}.get(i, '')})
    monkeypatch.setattr(tracker, 'status_key', lambda s: {'in test': 'inTest'}.get(s, s))
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: None)
    for t in ('t1', 't2', 't3'):
        orphans.save({'name': f'slot-{t}', 'kind': 'pool slot', 'path': '', 'repo': str(tmp_path), 'branch': f'f/CU-{t}-x', 'files': [], 'idleMin': 40,
                      'done': 'wip: pushed', 'rescued': True, 'patch': '', 'relaunch': 'r'})
    refs = ['refs/heads/f/CU-t2-x sha', 'refs/heads/f/CU-t3-x sha', 'refs/remotes/origin/wip/f/CU-t1-x sha']   # t2, t3: local branches
    monkeypatch.setattr(orphans, '_g', lambda d, *a, **k: (0, refs) if a[0] == 'for-each-ref' else (1, []))
    monkeypatch.setattr(orphans, '_count', lambda d, *a: 1)   # their commits are on no origin ref
    assert len(orphans.orphan_records(str(tmp_path))) == 3   # health (no dropped list): reads only, no tracker call
    flags = orphans.supervise_flags_orphans(kit=str(tmp_path), board=[])
    assert [f['what'] for f in flags if f['level'] == 'INFO'] == ['ORPHAN retired: slot-t1: task t1 is in test, its WIP (origin/wip/f/CU-t1-x) is stale']
    assert sorted(f['who'] for f in flags if f['level'] == 'ACT') == ['slot-t2', 'slot-t3']   # t3: done, but work only on disk
    assert 'task t3 is promoted but local work' in next(f['what'] for f in flags if f.get('who') == 'slot-t3')
    assert not osp.exists(osp.join(orphans.paths.kit_path('orphans'), 'slot-t1.json'))
    got = []   # an auto-fix sweep only starts the rescue, detached, and prints the last one's lines; its flags step only reads
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: got.append(k.get('auto_fix')))
    monkeypatch.setattr(orphans.paths, 'KIT_DIR', str(tmp_path))
    sw = type('S', (), {'auto_fix': True, 'ran': {}, 'within': lambda s, n: True, 'background': lambda s, n, k, a: got.append(a) or ['pushed x', 'WATCH hung'],
                        'line': lambda s, x: got.append(x), 'flag': lambda s, *a: got.append(a[:2])})()
    orphans.supervise_prefetch_orphans(sw=sw)
    orphans.supervise_flags_orphans(auto_fix=True, kit=str(tmp_path), board=[], sw=sw)
    assert got == [['orphan', 'rescue'], 'pushed x', ('WATCH', 'hung')]
    orphans.supervise_flags_orphans(kit=str(tmp_path), board=[], sw=type('S', (), {'auto_fix': False})())   # no auto-fix: the flags step scans
    assert got[3:] == [False]


@pytest.mark.real
@pytest.mark.parametrize('late', ['claim', 'pause'])
def test_a_rescue_reads_claims_and_pauses_before_each_worktree(kit_env, tmp_path, monkeypatch, origin_clone, late):
    """The detached rescue outlives its first look at the board: an agent that claims the second worktree, or a pause, during the first push keeps it as it is."""
    org, kc = origin_clone(seed=True)
    ago = (datetime.datetime.now() - datetime.timedelta(hours=3)).timestamp()
    for n in ('aa', 'bb'):
        git(kc, 'worktree', 'add', '-q', '-b', f'kit/{n}', str(tmp_path / f'{n}-.claude'), 'origin/main')
        (tmp_path / f'{n}-.claude' / 'n.txt').write_text('x', encoding='utf-8')
        os.utime(tmp_path / f'{n}-.claude' / 'n.txt', (ago, ago))
    pushed, paused = [], []

    def push(p, *a, branch='', **k):
        pushed.append(branch)
        if late == 'pause':
            paused.append(1)
        else:
            orphans.jsonio.write_atomic(osp.join(orphans.paths.kit_path('board', create=True), 'k.json'),
                                        orphans.json.dumps({'agent': 'k', 'run': 'bb', 'status': 'working', 'beat': orphans.paths.kit_stamp()}))
        return type('R', (), {'code': 0, 'out': '', 'err': ''})()
    monkeypatch.setattr(orphans.stops, 'push', push)
    monkeypatch.setattr(orphans.util, 'active_pause', lambda run, agent='': bool(paused))
    orphans.orphan_work(auto_fix=True, kit=str(kc), grace_min=10, rescue_min=10)
    assert pushed == ['kit/aa'] and git(tmp_path / 'bb-.claude', 'status', '--porcelain').stdout.strip() == '?? n.txt'


@pytest.mark.real
def test_a_tree_in_use_is_no_orphan_and_its_idle_time_starts_at_the_last_write(kit_env, tmp_path, monkeypatch, origin_clone):
    """No row claims the tree but a script stands in it: not recorded, not rescued; the script gone: recorded. Written again: its idle time starts anew."""
    org, kc = origin_clone(seed=True)
    tree = tmp_path / 'used-.claude'
    git(kc, 'worktree', 'add', '-q', '-b', 'kit/used', str(tree), 'origin/main')

    def wrote(hours):
        t = (datetime.datetime.now() - datetime.timedelta(hours=hours)).timestamp()
        (tree / 'n.txt').write_text('x', encoding='utf-8')
        os.utime(tree / 'n.txt', (t, t))
    wrote(9)
    pushed, sweep = [], lambda fix=False: orphans.orphan_work(auto_fix=fix, kit=str(kc), grace_min=10, rescue_min=10)
    monkeypatch.setattr(orphans.stops, 'push', lambda p, *a, **k: pushed.append(p) or type('R', (), {'code': 0, 'out': '', 'err': ''})())
    p = subprocess.Popen([sys.executable, '-c', 'import sys; print(1, flush=True); sys.stdin.read()'], cwd=str(tree), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        p.stdout.readline()
        sweep(True)
        assert pushed == [] and orphans.orphan_records(str(kc)) == [] and git(tree, 'status', '--porcelain').stdout.strip() == '?? n.txt'
    finally:
        p.communicate()
    idle = lambda: orphans.util.minutes_since(orphans.orphan_records(str(kc))[0]['since']) // 60   # noqa: E731
    sweep()
    assert idle() == 9
    red = lambda: any('ORPHAN' in str(f) for f in orphans.supervise_flags_orphans(kit=str(kc)))   # noqa: E731
    row = {'Id': 2 ** 22 + 7, 'CommandLine': f'bash {tree}/x.sh', 'Created': datetime.datetime.now()}
    monkeypatch.setattr(os_, 'sys_procs', lambda *a, **k: [row])
    assert not red()   # recorded while nothing ran, a script works in it now
    row['Created'] -= datetime.timedelta(hours=3)
    assert red()   # a forgotten shell hides no dead tree
    wrote(2)
    sweep()
    assert idle() == 2
    git(tree, 'add', 'n.txt')
    (tree / 'n.txt').unlink()   # nothing on disk has a time: the known one stays
    sweep()
    assert idle() == 2
    sweep(True)
    assert not pushed


@pytest.mark.real
def test_a_new_tree_is_claimed_for_the_caller(kit_env, tmp_path, monkeypatch, origin_clone, capsys):
    """wt new of a kit tree without -Session claims it for the calling agent's own row; no row known: it says that nobody owns it. A product tree (a lane's): neither."""
    from bossy import ctx_hook
    from bossy.lib import units
    from crafty.lib import wt
    org, kc = origin_clone(seed=True)
    row = osp.join(orphans.paths.kit_path('board', create=True), 'k-s.json')
    orphans.jsonio.write_atomic(row, orphans.json.dumps({'agent': 'k', 'session': 'k-s', 'run': 'r', 'status': 'working', 'beat': orphans.paths.kit_stamp(), 'worktrees': []}))
    monkeypatch.setattr(ctx_hook, 'row_of', lambda tx, board: orphans.jsonio.read_json(row) if tx == 'mine' else None)
    for tx, name in (('mine', 'lane'), ('', 'free'), ('mine', 'one'), ('', 'two')):
        if name == 'one':   # from here on a kit repo
            (kc / 'kitlib' / 'bossy').mkdir(parents=True)
            (kc / 'kitlib' / 'bossy' / 'kitbag.py').write_text('x', encoding='utf-8')
            git(kc, 'add', '.')
            git(kc, 'commit', '-q', '-m', 'kit')
            git(kc, 'push', '-q', 'origin', 'main')
        monkeypatch.setattr(units, 'caller_tx', lambda tx=tx: tx)
        wt._new(types.SimpleNamespace(repo=str(kc), branch=f'kit/{name}', target='main', name=name, task='', paths=[], root=str(tmp_path / 'trees'),
                                      override='', link_from='', scope='', session='', agent='', dry_run=False))
        assert ('NO OWNER' in capsys.readouterr().out) == (name == 'two')
    assert [osp.basename(x).split('-')[0] for x in orphans.jsonio.read_json(row)['worktrees']] == ['one']


def test_one_rescue_at_a_time(kit_env, monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: ran.append(k['auto_fix']) or ['orphan rescue kit/a: pushed'][:2 - len(ran)])
    assert orphans.orphan('rescue') == 0 and orphans.orphan('rescue') == 0
    assert capsys.readouterr().out.splitlines() == ['orphan rescue kit/a: pushed', orphans.NO_RESCUE]
    monkeypatch.setattr(orphans.locks, 'try_hold', lambda p: None)
    monkeypatch.setattr(orphans.locks, 'try_lock', lambda p, stale=None: None)
    assert orphans.orphan('rescue') == 0 and 'another one runs' in capsys.readouterr().out and ran == [True, True]


def test_status_agents_reads_old_pid_rows(kit_env, tmp_path):
    """status -Agents: an old row's pid stands in for holderPid; a silent row with a live holder is STALLED, a gone one DEAD."""
    rows = [{'agent': 'a', 'run': 'r', 'pid': os.getpid(), 'beat': '2026-01-01T00:00:00Z'}, {'agent': 'b', 'run': 'r', 'holderPid': 2 ** 22 + 7},
            {'agent': 'c', 'run': 'r'}]
    got = [(x['agent'], x['state'], x['holder']) for x in orphans.status_agents(board=rows, grace_min=10)]
    assert got == [('a', 'STALLED', 'alive'), ('b', 'DEAD', 'gone'), ('c', 'unknown', '?')]
    tx = tmp_path / 'agent-a.jsonl'   # orphan_work: a row a sweep marked left whose transcript is still written is live
    tx.write_text('{}', encoding='utf-8')
    now = orphans.util.now()
    assert [r['agent'] for r in orphans._live_rows([{'agent': 'a', 'status': 'left', 'transcript': str(tx)}, {'agent': 'b', 'status': 'left'}], now, 10)] == ['a']
    os.utime(tx, (0, 0))   # a subagent's row carries its caller session's live process: only its own beat and transcript count
    sub = {'agent': 's', 'status': 'working', 'holderPid': os.getpid(), 'callerSession': 'sid', 'beat': '2026-01-01T00:00:00Z', 'transcript': str(tx)}
    main = dict(sub, agent='m', transcript=str(tmp_path / 'sid.jsonl'))   # a process's own agent (its session's transcript)
    wait = dict(sub, agent='w', beat=(now - datetime.timedelta(minutes=30)).isoformat())   # in a background wait under 3 x idle.beatMinutes: held
    assert [r['agent'] for r in orphans._live_rows([sub, main, dict(sub, agent='c', type='coordinator'), dict(sub, agent='o', callerSession=''), wait], now, 10)] == ['m', 'c', 'o', 'w']
    again = dict(wait, agent='n', beat=wait['beat'])   # it joined again and waits: its older row, with its worktrees, lives with it; a session's own transcript proves nothing
    old = {'agent': 'n', 'status': 'left', 'callerSession': 'sid', 'transcript': str(tx)}
    assert [r['status'] for r in orphans._live_rows([again, old], now, 10)] == ['working', 'left'] and orphans._live_rows([old], now, 10) == []
    assert [r['agent'] for r in orphans._live_rows([main, dict(old, transcript=main['transcript'])], now, 10)] == ['m']
    assert [r.get('paused') for r in orphans._live_rows([dict(sub, paused=True), old], now, 10)] == [True, True]   # paused with it: its record still shows


def test_no_worktree_list_saves_no_branch_as_an_orphan(kit_env, monkeypatch):
    monkeypatch.setattr(orphans, '_g', lambda kit, *a: (1, []) if a[0] == 'worktree' else pytest.fail(f'went on: {a}'))
    assert not orphans.orphan_work(kit='D:/k', board=[], grace_min=10)


def test_a_record_with_a_live_owner_is_no_orphan(kit_env, monkeypatch, capsys):
    """A saved record leaves the flags while a live agent holds its worktree or run, or the train its branch, and is back when the agent dies."""
    from bossy.lib import land_train
    now = orphans.util.now()
    at = lambda m: (now - datetime.timedelta(minutes=m)).isoformat()
    rec = {'name': 'kitty-w-2-.claude', 'path': 'D:/w/kitty-w-2-.claude', 'branch': 'kit/kitty-w-2'}
    row = {'agent': 'kitty-9', 'run': 'other', 'status': 'working', 'beat': at(1), 'worktrees': ['D:\\w\\kitty-w-2-.claude']}
    monkeypatch.setattr(land_train, 'land_busy', lambda: (set(), {'kit/boarded'}))
    left = lambda *rows, r=rec: [o['name'] for o in orphans.unowned([r], now, list(rows))]
    assert left(row) == [] and left({**row, 'worktrees': [], 'run': 'kitty-w-2'}) == []
    assert left() == left({**row, 'beat': at(600)}) == left({**row, 'status': 'left'}) == left({**row, 'worktrees': []}) == left({**row, 'paused': at(5)}) == [rec['name']]
    monkeypatch.setattr(orphans, 'orphan_records', lambda kit=None: [{**rec, 'file': 'a', 'done': 'x'}, {**rec, 'file': 'b', 'branch': 'kit/boarded', 'done': 'y'}, {**rec, 'file': 'c', 'handedIn': 'f00', 'done': 'z'}])
    monkeypatch.setattr(orphans.util, 'read_json_files', lambda *a: [])
    monkeypatch.setattr(orphans, '_taken_up', lambda o: False)
    orphans.orphan('list')   # the verb says it too
    assert ['start nobody' in ln for ln in capsys.readouterr().out.splitlines()] == [False, True, True]
    small = {**rec, 'path': 'D:/w/kitty-small-.claude', 'branch': 'kit/kitty-small'}   # same run, other work: a claim elsewhere, a reviewer
    assert left({**row, 'run': 'kitty-small'}, r=small) == left({**row, 'run': 'kitty-small', 'type': 'revy', 'worktrees': []}, r=small) == [rec['name']]
    assert left(r={**rec, 'branch': 'kit/boarded'}) == []


@pytest.mark.real
def test_rescued_work_someone_took_up_again_is_no_orphan(kit_env, tmp_path, monkeypatch, origin_clone):
    """A slot record leaves the flags while a live lease holds its branch, or once its MR holds the rescued work (its lines, not only its files; only a newer MR: WATCH); a kit record once the landing holds every tip of its branch."""
    from _kit import leases
    from bossy.lib import land_jobs
    org, repo = origin_clone(seed=True)
    b, wip = 'f/CU-t2-x', 'refs/remotes/origin/wip/f/CU-t2-x'

    def commit(at, **files):
        for n, text in files.items():
            (repo / f'{n}.txt').write_text(text, encoding='utf-8')
        git(repo, 'add', '-A')
        git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x', env={**os.environ, 'GIT_COMMITTER_DATE': at})
        return git(repo, 'rev-parse', 'HEAD').stdout.strip()
    git(repo, 'checkout', '-q', '-b', b, 'origin/main')
    pushed = commit('2026-01-01T09:00:00Z', a='1')
    git(repo, 'update-ref', wip, commit('2026-01-01T10:00:00Z', a='2', b='1\n2\n3\n'))
    git(repo, 'reset', '-q', '--hard', pushed)
    half = commit('2026-01-01T11:00:00Z', a='2')
    whole = commit('2026-01-01T12:00:00Z', b='1\n2\n3\n')   # the same work in other commits
    git(repo, 'checkout', '-q', '-b', 'cont', wip)
    cont = commit('2026-01-01T12:10:00Z', a='5', more='x')   # goes on from the rescue
    git(repo, 'checkout', '-q', '-b', 'other', pushed)
    other = commit('2026-01-01T12:20:00Z', a='3', b='4\n')   # each rescued file, other lines
    git(repo, 'checkout', '-q', '-b', 'trunk', 'origin/main')
    commit('2026-01-01T12:30:00Z', b='the trunk\n')
    git(repo, 'checkout', '-q', '-b', 'pulled', half)
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'merge', '-q', '--no-edit', 'trunk')   # b.txt came with the trunk
    pulled = git(repo, 'rev-parse', 'HEAD').stdout.strip()
    git(repo, 'checkout', '-q', '-b', 'bin', pushed)
    old_bin = commit('2026-01-01T12:35:00Z', pic='\0rescue')
    git(repo, 'reset', '-q', '--hard', pushed)
    new_bin = commit('2026-01-01T12:40:00Z', pic='\0head')   # a conflict whose tree is the head's own
    git(repo, 'checkout', '-q', b)
    rec = {'name': 's1', 'kind': 'pool slot', 'agent': 'devy-half-web', 'path': '', 'repo': str(repo), 'branch': b, 'rescued': True, 'since': '2026-01-01T10:00:00Z', 'done': 'wip: pushed', 'relaunch': 'Agent(RELAUNCH)'}
    said = {}
    monkeypatch.setattr(orphans.host, 'host_project', lambda r, raw=False: r)
    monkeypatch.setattr(orphans.host, 'invoke', lambda v, a: said['mrs'])

    def held(sha, state='opened', **o):
        said['mrs'] = [{'sha': sha, 'state': state}]
        return orphans.in_mr({**rec, **o})
    assert held(whole) == held(whole, 'merged') == (whole, True) and held(cont) == (cont, True)
    assert [held(x) for x in (half, other, pulled)] == [(half, False), (other, False), (pulled, False)]   # newer, part of the rescue is not in it
    assert not orphans._holds(str(repo), new_bin, old_bin)
    assert [held(x) for x in (pushed, '0' * 40)] == [('', False)] * 2 and held(whole, 'closed') == held(whole, rescued=False) == ('', False)
    said['mrs'] = None   # the read failed
    assert orphans.in_mr(rec) == ('', False)
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: None)
    f = tmp_path / 'rec.json'
    f.write_text(orphans.json.dumps(rec), encoding='utf-8')
    monkeypatch.setattr(orphans, 'orphan_records', lambda *a: [dict(orphans.jsonio.read_json(str(f)), file=str(f))])
    flag = lambda: [f['level'] + ' ' + f['what'].split(' (')[0] for f in orphans.supervise_flags_orphans(kit=str(repo), board=[])]
    assert flag() == ['ACT ORPHAN: half-web: pool slot s1'] and 's1' in orphans.health_lines_orphans()   # named by its area
    held(whole)
    assert flag() == [] and orphans.health_lines_orphans() is None   # session start reads what the sweep proved
    said['mrs'] = None
    assert flag() == [] and orphans.health_lines_orphans() is None   # a failed read takes nothing back
    for x in (half, pulled):   # only newer, also when nobody but the trunk moved it: compare, and still told at session start
        held(x)
        assert 'Agent(RELAUNCH)' in orphans.supervise_flags_orphans(kit=str(repo), board=[])[0]['action']
        assert flag() == ['WATCH ORPHAN: half-web: pool slot s1'] and 's1' in orphans.health_lines_orphans()
    held(pushed)
    assert len(flag()) == 1 and 's1' in orphans.health_lines_orphans()   # its head moved back
    lease = {'slot': 'web·Kestrel', 'branch': b, 'repo': str(repo), 'agent': 'devy-half-web'}
    monkeypatch.setattr(leases, 'live', lambda ls: ls.get('agent') == 'devy-half-web')
    orphans.jsonio.write_atomic(leases.slot_file('order'), '[]')   # the folder holds a list too
    for got, x in (([], {}), (1, {'agent': 'gone'}), (1, {'released': True}), (1, {'branch': 'f/other'}), (1, {'repo': str(tmp_path)})):
        orphans.jsonio.write_atomic(leases.slot_file('kestrel-web'), orphans.json.dumps({**lease, **x}))
        assert len(flag()) == (got or 0), x
    kit = {'name': 'k-.claude', 'kind': 'kit worktree', 'path': str(tmp_path / 'gone'), 'repo': str(repo), 'branch': b}
    job = lambda landed: monkeypatch.setattr(land_jobs, 'job_of', lambda br: {'at': '2026-01-01T12:30:00Z', 'landed': landed})
    kept = lambda **o: bool(orphans.unowned([{**kit, **o}], None, []))
    job(whole)
    pf = tmp_path / 'p.patch'
    pf.write_text('in no commit', encoding='utf-8')
    assert not kept() and kept(path=str(tmp_path)) and kept(patch=str(pf))   # its worktree still there, a patch no commit took
    git(repo, 'update-ref', f'refs/heads/{b}', half)
    for landed in (half, '0' * 40, ''):   # its own tip, the checkpoint copy is not in it; not fetched; not landed
        job(landed)
        assert kept(), landed


@pytest.mark.real
def test_work_in_other_hands_is_no_orphan(kit_env, tmp_path, monkeypatch, origin_clone):
    """A finished agent's branch leaves the flags once a live agent's branch has its commits (one solved by hand too), its tip was handed over to a live
    agent, or a process of its agent lives; back on a new or amended commit, a dirty file, more in its checkpoint copy or the taker's end. All on main,
    changed there: WATCH."""
    from bossy.lib import supervise_report
    _, kc = origin_clone(seed=True)
    monkeypatch.setattr(orphans.paths, 'KIT_DIR', str(kc))
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: None)
    procs = []
    monkeypatch.setattr(orphans, '_shells_at', lambda: procs)

    def commit(d, text, msg, when):
        (d / 'a.txt').write_text(text, encoding='utf-8')
        git(d, 'add', '-A')
        git(d, 'commit', '-q', '-m', msg, '--date', when)
        return git(d, 'rev-parse', 'HEAD').stdout.strip()
    done, join = tmp_path / 'done-.claude', tmp_path / 'join-.claude'
    for d, b in ((done, 'kit/done'), (join, 'kit/join')):
        git(kc, 'worktree', 'add', '-q', '-b', b, str(d), 'origin/main')
    tip = commit(done, 'mine', 'fix: one', '2026-01-01T09:00:00Z')
    orphans.save({'name': 'done-.claude', 'kind': 'kit worktree', 'path': str(done), 'branch': 'kit/done', 'agent': 'kitty-done', 'files': [], 'idleMin': 60, 'done': '1 unpushed', 'relaunch': 'Agent(RELAUNCH)'})
    taker = {'agent': 'kitty-join', 'run': 'join', 'status': 'working', 'beat': orphans.paths.kit_stamp(), 'worktrees': [str(join)]}
    flag = lambda *rows: [f['level'] for f in orphans.supervise_flags_orphans(kit=str(kc), board=list(rows))]   # noqa: E731
    assert flag(taker) == ['ACT']
    procs[:] = [('python kit_tests.py --agent kitty-done --area x', 'c:/x')]
    assert flag(taker) == []
    procs[:] = [('python kit_tests.py --agent kitty-done-2', 'c:/x'), ('grep kitty-done log', 'c:/x')]   # another agent, only its name
    assert flag(taker) == ['ACT']
    box = supervise_report.inbox_file('kitty-join')
    os.makedirs(osp.dirname(box), exist_ok=True)

    def say(kind, text):
        orphans.jsonio.write_atomic(box, orphans.json.dumps({'from': 'kitty-done', 'kind': kind, 'text': text}) + '\n')
    for kind, text, n in (('handoff', f'ready: kit/done head {tip[:9]}', 0), ('note', f'ready: kit/done head {tip}', 1), ('handoff', f'kit/done-2 head {tip}', 1), ('handoff', 'kit/done head 0123456', 1)):
        say(kind, text)
        assert len(flag(taker)) == n, (kind, text)
    say('handoff', f'ready: kit/done head {tip}')
    assert flag({**taker, 'status': 'left'}) == ['ACT'] and flag({**taker, 'agent': 'coordinator', 'type': 'coordinator'}) == ['ACT']
    wip = git(kc, 'commit-tree', 'origin/main^{tree}', '-p', tip, '-m', 'wip').stdout.strip()

    def copied(on):   # the checkpoint copy holds work the branch does not
        git(kc, 'update-ref', *(['refs/remotes/origin/wip/kit/done', wip] if on else ['-d', 'refs/remotes/origin/wip/kit/done']))
        return flag(taker)
    assert copied(True) == ['ACT'] and copied(False) == []
    for tree, parent, at in ((tip, f'{tip}~1', ''), ('origin/main', tip, '2020-01-01T00:00:00Z')):   # the same work; an older copy
        with monkeypatch.context() as m:
            if at:
                m.setenv('GIT_COMMITTER_DATE', at)
            sha = git(kc, 'commit-tree', tree + '^{tree}', '-p', parent, '-m', 'wip').stdout.strip()
        git(kc, 'update-ref', 'refs/remotes/origin/wip/kit/done', sha)
        assert flag(taker) == [], at
    copied(False)
    os.remove(box)
    git(join, 'reset', '-q', '--hard', tip)   # goes on from its tip, no commit of its own yet
    assert flag(taker) == []
    git(join, 'reset', '-q', '--hard', 'origin/main')
    commit(join, 'mine, joined by hand', 'fix: one', '2026-01-01T09:00:00Z')   # another content and sha: no git proof
    assert flag(taker) == [] and orphans.health_lines_orphans(str(kc)) is None   # session start reads what the sweep proved
    assert flag({**taker, 'status': 'left'}) == ['ACT'] and 'done-.claude' in orphans.health_lines_orphans(str(kc))
    assert copied(True) == ['ACT'] and copied(False) == []
    monkeypatch.setenv('GIT_COMMITTER_DATE', '2099-01-01T00:00:00Z')
    git(done, 'commit', '-q', '--amend', '--no-edit')
    monkeypatch.delenv('GIT_COMMITTER_DATE')
    assert flag(taker) == ['ACT']   # remade after it was taken
    git(done, 'reset', '-q', '--hard', tip)
    git(join, 'push', '-q', 'origin', 'HEAD:main')
    git(kc, 'fetch', '-q', 'origin')
    assert flag() == ['WATCH'] and 'orphan done -Name done-.claude' in orphans.supervise_flags_orphans(kit=str(kc), board=[])[0]['action']
    (done / 'b.txt').write_text('x', encoding='utf-8')
    assert flag(taker) == ['ACT']
    commit(done, 'more', 'fix: two', '2026-01-01T10:00:00Z')
    assert flag(taker) == ['ACT']
    git(join, 'reset', '-q', '--hard', 'origin/main~1')   # an older copy of one, two by hand; main has the newer one
    with monkeypatch.context() as m:
        m.setenv('GIT_COMMITTER_DATE', '2020-01-01T00:00:00Z')
        commit(join, 'mine', 'fix: one', '2026-01-01T09:00:00Z')
    commit(join, 'more', 'fix: two', '2026-01-01T10:00:00Z')
    assert flag(taker) == [] and flag() == ['ACT']


def test_one_process_list_serves_every_record(kit_env, tmp_path, monkeypatch):
    """A list per record read each process of the machine 11 times a sweep: 4 s quiet, more on a busy laptop."""
    for t in 'abc':
        (tmp_path / t).mkdir()
    recs = [{'name': t, 'kind': 'kit worktree', 'path': str(tmp_path / t), 'branch': f'kit/{t}', 'file': '', 'done': 'd', 'relaunch': 'r'} for t in 'abc']
    lists = []
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: None)
    monkeypatch.setattr(orphans, 'orphan_records', lambda *a: recs)
    monkeypatch.setattr(orphans, 'in_mr', lambda o: ('', False))
    monkeypatch.setattr(os_, 'sys_procs', lambda *a, **k: lists.append(1) or [{'Id': 2 ** 22 + 7, 'CommandLine': f'bash {tmp_path / "b"}/x.sh', 'Created': datetime.datetime.now()}])
    assert [f['who'] for f in orphans.supervise_flags_orphans(kit=str(tmp_path), board=[])] == ['a', 'c'] and lists == [1]


def test_records_are_checked_side_by_side(kit_env, tmp_path, monkeypatch):
    """One by one, each waiting on the tracker and the git host, they took up to 74 s of a sweep; the order stays."""
    import threading
    met = [threading.Barrier(3, timeout=20), threading.Barrier(3, timeout=20)]
    for t in 'abc':
        orphans.save({'name': f'slot-{t}', 'kind': 'pool slot', 'path': '', 'repo': str(tmp_path), 'branch': f'f/{t}', 'idleMin': 40, 'done': 'wip: pushed', 'rescued': True, 'relaunch': 'r'})
    monkeypatch.setattr(orphans, '_g', lambda d, *a, **k: (0, [f'refs/heads/f/{t} sha' for t in 'abc']) if a[0] == 'for-each-ref' else (1, []))
    monkeypatch.setattr(orphans, '_count', lambda d, *a: 1)
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: None)
    monkeypatch.setattr(orphans, 'task_done', lambda b: met[0].wait() and None)
    monkeypatch.setattr(orphans, 'in_mr', lambda o: met[1].wait() and ('', False) or ('', False))
    assert [f['who'] for f in orphans.supervise_flags_orphans(kit=str(tmp_path), board=[])] == ['slot-a', 'slot-b', 'slot-c']
    import time
    monkeypatch.setattr(orphans, '_count', lambda d, *x: 0)
    monkeypatch.setattr(orphans, 'task_done', lambda b: time.sleep(0.6 - 0.2 * 'abc'.index(b[-1])) or ('T1', 'closed'))
    assert [f['what'].split(':')[1].strip() for f in orphans.supervise_flags_orphans(kit=str(tmp_path), board=[])] == ['slot-a', 'slot-b', 'slot-c']   # retired rows too, whichever read ends first
