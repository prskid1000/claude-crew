"""work (_kit/work.py, jsonio write_safe / read_safe): a write cut at every point, claims of two starts at once, roles, replaced agents, overlap, the size cap, the place read. Usage: python -X utf8 kitlib/tests/kit_tests.py --area work. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, shutil, subprocess, sys, time
import os.path as osp

import pytest

from _kit import jsonio, proc, wip, work
from _kit.paths import KIT_DIR, checkpoint_file, kit_path
from helpers import git

CUT = '''import os, sys
sys.path[:0] = [sys.argv[1]]
from _kit import jsonio
stop, real, seen = int(sys.argv[3]), {n: getattr(os, n) for n in ('replace', 'fsync', 'close')}, [0]
def cut(name):
    def f(*a):
        if seen[0] + 1 == stop:
            os._exit(9)
        r = real[name](*a)
        seen[0] += 1   # a refused rename is tried again: no cut point of its own
        return r
    return f
for n in real:
    setattr(os, n, cut(n))
jsonio.write_safe(sys.argv[2], {'v': 3, 'x': 'y' * 9000})
'''
START = '''import sys
sys.path[:0] = [sys.argv[1]]
from _kit import paths, work
paths.KIT_DIR = sys.argv[2]
print('READY', flush=True)
sys.stdin.readline()
try:
    print(work.reserve_unit('T1.web', tasks=['T1'], area='web'), flush=True)
except work.Held as e:
    print('HELD', e, flush=True)
sys.stdin.read()
'''


@pytest.fixture
def units(kit_env, monkeypatch):
    """Claims of this test live until dead names their pid."""
    dead = set()
    monkeypatch.setattr(proc, 'pid_alive', lambda pid, start=None: pid not in dead)
    monkeypatch.setattr(proc, 'holder', lambda: {'holderPid': 1, 'holderStart': ''})
    return dead


@pytest.mark.real
def test_write_safe_cut_at_every_point(tmp_path):
    """The writing process ends at each flush, rename and close: the old or the new version is read, never half of one or none."""
    seen = []
    for stop in range(1, 40):
        f = str(tmp_path / f'r{stop}.json')
        jsonio.write_safe(f, {'v': 1})
        jsonio.write_safe(f, {'v': 2})
        rc = subprocess.run([sys.executable, '-c', CUT, osp.join(KIT_DIR, 'kitlib'), f, str(stop)], timeout=60).returncode
        d, state = jsonio.read_safe(f)
        assert state == 'ok' and d['v'] in (2, 3), (stop, state)
        seen.append(d['v'])
        jsonio.write_safe(f, {'v': 4})   # what a cut write left behind stops no later one
        assert jsonio.read_safe(f) == ({'v': 4}, 'ok')
        if rc == 0:
            break
    assert rc == 0 and stop == 9 and seen == sorted(seen) and set(seen) == {2, 3}   # 4 flushes, 2 renames, 2 closes: a skipped flush is seen here
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_CONFIG_')}   # the test runner turns git's flush off for its own repos
    ask = "import subprocess, sys; sys.path[:0] = [sys.argv[1]]; from _kit import paths; subprocess.run(['git', 'config', 'core.fsync'])"
    r = subprocess.run([sys.executable, '-c', ask, osp.join(KIT_DIR, 'kitlib')], capture_output=True, text=True, timeout=60, env=env, cwd=tmp_path)
    assert r.stdout.strip() == 'committed,reference', r.stderr   # a kit process: git's own commits are on the disk too


def test_write_safe_flushes_each_file_before_and_after_its_rename(tmp_path, monkeypatch):
    """What a power cut needs beyond a killed process: the order of flush and rename, the copy first."""
    f, seen, sync, rep = str(tmp_path / 'r.json'), [], os.fsync, os.replace
    jsonio.write_safe(f, {'v': 1})
    monkeypatch.setattr(jsonio.os, 'fsync', lambda fd: (seen.append('sync'), sync(fd))[1])
    monkeypatch.setattr(jsonio.os, 'replace', lambda a, b: (seen.append(osp.basename(b)), rep(a, b))[1])
    jsonio.write_safe(f, {'v': 2})
    assert seen == ['sync', 'r.json.bak', 'sync', 'sync', 'r.json', 'sync']


def test_read_safe_never_calls_damage_a_first_start(tmp_path, monkeypatch):
    f = str(tmp_path / 'r.json')
    assert jsonio.read_safe(f) == (None, 'new')
    jsonio.write_safe(f, {'v': 1})
    jsonio.write_safe(f, {'v': 2})
    good = open(f, 'rb').read()
    for bad in (b'', b'\0' * len(good), good[:-9], good.replace(b'"v": 2', b'"v": 7'), None):
        os.remove(f) if bad is None else open(f, 'wb').write(bad)
        assert jsonio.read_safe(f) == ({'v': 1}, 'bak'), bad
    open(f, 'wb').write(b'\0')
    jsonio.write_safe(f, {'v': 3})   # the broken main does not replace the good copy
    assert jsonio.read_safe(f) == ({'v': 3}, 'ok') and jsonio.read_safe(f + '.bak') == ({'v': 1}, 'ok')
    for x in (f, f + '.bak'):
        open(x, 'wb').write(b'\0')
    assert jsonio.read_safe(f) == (None, 'lost')
    was = os.stat(f).st_mtime_ns
    monkeypatch.setattr(jsonio.time, 'sleep', lambda s: None)
    monkeypatch.setattr(jsonio.os, 'replace', lambda a, b: (_ for _ in ()).throw(PermissionError('held')))
    with pytest.raises(PermissionError):   # a refused rename is a failed write
        jsonio.write_safe(f, {'v': 5})
    assert os.stat(f).st_mtime_ns == was


@pytest.mark.real
def test_two_starts_at_once_give_one_claim(kit_env):
    kids = [subprocess.Popen([sys.executable, '-c', START, osp.join(KIT_DIR, 'kitlib'), kit_env], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8') for _ in range(4)]
    try:
        assert [k.stdout.readline().strip() for k in kids] == ['READY'] * 4
        for k in kids:
            k.stdin.write('go\n')
            k.stdin.flush()
        out = [k.stdout.readline().strip() for k in kids]
    finally:
        for k in kids:
            k.communicate(timeout=60)
    assert len([x for x in out if x.startswith('T1.web#1-')]) == 1 and len([x for x in out if x.startswith('HELD')]) == 3, out


def test_claims_roles_and_replaced_agents(units, monkeypatch):
    k = work.reserve_unit('T1.web', tasks=['T1'], area='web', run='r')
    with pytest.raises(work.Held):   # reserved: the bare unit key does not take it
        work.join_unit('T1.web', 'a0', 's')
    assert work.join_unit(k, 'a1', 's', name='devy-1')[1] == k == work.join_unit(k, 'a1', 's')[1] == work.join_unit('T1.web', 'a1', 's')[1]   # a woken agent gets its own again
    for other in (lambda: work.join_unit(k, 'a2', 's'), lambda: work.reserve_unit('T1.web'), lambda: work.join_unit('T1.web', 'a2', 's')):
        with pytest.raises(work.Held):
            other()
    r1, r2 = work.reserve_unit('T1.web/review:code'), work.reserve_unit('T1.web/review:migration')   # beside the work claim
    work.join_unit(r1, 'b1', 's'), work.join_unit(r2, 'b2', 's')
    for key, part in ((k, 'unit tests'), (r1, 'a.py'), (r2, 'x.sql')):
        with work.change(key) as rec:
            rec.setdefault('parts', []).append({'part': part})
    with pytest.raises(work.Held, match='names its claim'), work.change('T1.web'):
        pass
    k2 = work.reserve_unit('T1.web', takeover=True)
    work.join_unit(k2, 'a2', 's', name='devy-1')   # the same board id, another agent
    with pytest.raises(work.Held), work.change(k) as rec:
        rec['parts'] = []
    with pytest.raises(work.Held):
        work.join_unit(k, 'a1', 's')
    with pytest.raises(ZeroDivisionError), work.change(k2) as rec:   # an error in the block saves nothing
        rec['parts'] = 1 / 0
    assert [p['part'] for p in work.read('T1.web')['parts']] == ['unit tests', 'a.py', 'x.sql'] and k2.startswith('T1.web#2-')
    with pytest.raises(RuntimeError, match='change block'), work.change(k2):
        work.reserve_unit('T9.web')
    units.add(1)   # its session was started again under a new process: still its own
    monkeypatch.setattr(proc, 'holder', lambda: {'holderPid': 2, 'holderStart': ''})
    assert work.join_unit('T1.web', 'a2', 's')[1] == k2
    with pytest.raises(work.Held):
        work.join_unit('T1.web', 'a3', 's2')
    units.add(2)   # the session is gone: the unit key alone is enough
    assert work.join_unit('T1.web', 'a3', 's2')[1].startswith('T1.web#3-')
    with work.change(work.join_unit('T1.web', 'a3', 's2')[1]) as rec:
        rec['claims']['work']['state'] = 'ended'
    units.clear()
    k4 = work.join_unit('T1.web', 'c1', 's', step='build', attempt=1)[1]
    assert work.join_unit('T1.web', 'c2', 's', step='build', attempt=2)[1] != k4
    for step, attempt in (('build', 2), ('fix', 3)):   # only a later attempt of the same step
        with pytest.raises(work.Held):
            work.join_unit('T1.web', 'c3', 's', step=step, attempt=attempt)


@pytest.mark.parametrize('closed', [None, 'closed: kit/x landed'])
def test_a_closed_handover_ends_its_unit(units, monkeypatch, closed):
    from bossy.lib import board
    k = work.join_unit(work.reserve_unit('T1.web'), 'a1', 's')[1]
    ho = {'agent': 'kitty-1', 'session': 's1', 'unit': k, 'status': 'left', 'handoffBrief': 'x.md', 'beat': board.paths.kit_stamp(), 'continuedBy': closed}
    monkeypatch.setattr(board, 'read_json_files', lambda *a: [ho])
    monkeypatch.setattr(board, 'handoff_done', lambda *a: 'kit/x landed')
    board.handoffs(close=False)
    assert not work.read('T1.web').get('done')   # a look only
    if not closed:
        ho['_file'] = osp.join(kit_path('board', create=True), 's1.json')
        jsonio.write_state(ho['_file'], ho)
    assert board.handoffs(close=True) == [] and work.read('T1.web')['done']
    assert work.reserve_unit('T1.api').startswith('T1.api#1-')


def test_restored_record_and_old_number(units):
    """The newest write is damaged: the copy is used, its open effect is unknown, and the same number with another token is refused."""
    k = work.join_unit(work.reserve_unit('T1.web'), 'a1', 's')[1]
    with work.change(k) as rec:
        rec['effects'] = [{'key': 'deploy', 'state': 'intent'}, {'key': 'mr', 'state': 'done'}]
    k2 = work.reserve_unit('T1.web', takeover=True)
    f = work.unit_file('T1.web')
    open(f, 'wb').write(b'\0' * 50)
    rec = work.read('T1.web')
    assert rec['restored'] and [e['state'] for e in rec['effects']] == ['unknown', 'done']
    for refused in (lambda: work.join_unit(k, 'a1', 's'), lambda: work.join_unit('T1.web', 'a1', 's'), lambda: work.change(k).__enter__()):   # the copy still names the replaced a1
        with pytest.raises(work.Held):
            refused()
    k3 = work.reserve_unit('T1.web', takeover=True)
    assert k3.split('-')[0] == k2.split('-')[0] and k3 != k2
    with pytest.raises(work.Held):
        work.join_unit(k2, 'a2', 's')
    assert work.join_unit(k3, 'a3', 's')[0]['restored']
    for x in (f, f + '.bak'):
        open(x, 'wb').write(b'{')
    for call in (lambda: work.read('T1.web'), lambda: work.reserve_unit('T1.web'), lambda: work.reserve_unit('T2.web')):
        with pytest.raises(work.Lost):
            call()


def test_no_two_open_units_with_the_same_work(units, tmp_path):
    k = work.join_unit(work.reserve_unit('A.api', tasks=['A', 'B'], area='api', place={'repo': 'api', 'branch': 'f/x', 'mrs': ['api!1'], 'worktree': str(tmp_path)}), 'a1', 's')[1]
    for f in ({'tasks': ['b'], 'area': 'api'}, {'place': {'mrs': ['api!1']}}, {'place': {'repo': 'api', 'branch': 'f/x'}}, {'place': {'worktree': str(tmp_path) + os.sep}}):
        with pytest.raises(work.Held, match='A.api'):
            work.reserve_unit('B.x', **f)
    k2 = work.join_unit(work.reserve_unit('B.web', tasks=['B'], area='web', place={'repo': 'web', 'branch': 'f/x'}), 'a2', 's')[1]   # another area; one branch name in two repos
    with pytest.raises(work.Held), work.change(k2) as rec:
        rec['place']['mrs'] = ['api!1']
    with work.change(k) as rec:
        rec['done'] = 'now'
    with work.change(k2) as rec:   # a done unit holds nothing
        rec['place']['mrs'] = ['api!1']
    assert [r['unit'] for r in work.open_units()] == ['B.web']
    with pytest.raises(work.Held, match='B.web'):   # opened again it holds its work again
        work.reserve_unit('A.api', takeover=True)
    with pytest.raises(work.Held, match='B.web'), work.change(k) as rec:
        rec.pop('done')
    work.join_unit(work.reserve_unit('C.jsonio', place={'mrs': ['c!1']}), 'a3', 's')   # '.json' inside a unit's name
    for form in ('c!1', 'C!1', 'https://gitlab.com/c/-/merge_requests/1'):   # one MR, however it is written
        with pytest.raises(work.Held, match='C.jsonio'):
            work.reserve_unit('D.web', place={'mrs': [form]})
    k5 = work.join_unit(work.reserve_unit('E.web', tasks=['E'], area='web'), 'a5', 's')[1]
    for ch in (lambda r: r.update(done='now'), lambda r: r.pop('done')):   # closed, then opened again: the copy still says done
        with work.change(k5) as rec:
            ch(rec)
    open(work.unit_file('E.web'), 'wb').write(b'\0')
    assert work.read('E.web')['restored'] and not work.read('E.web').get('done')
    with pytest.raises(work.Held, match='E.web'):
        work.reserve_unit('F.web', tasks=['E'], area='web')


def test_a_claim_on_the_disk_stands_when_its_write_reports_an_error(units, monkeypatch):
    save = work._save
    monkeypatch.setattr(work, '_save', lambda rec, was=None: (save(rec, was), (_ for _ in ()).throw(OSError('dir flush')))[0])   # after the rename
    k = work.reserve_unit('T1.web')
    monkeypatch.setattr(work, '_save', lambda rec, was=None: (_ for _ in ()).throw(OSError('disk full')))   # before it
    with pytest.raises(OSError, match='disk full'):
        work.reserve_unit('T2.web')
    monkeypatch.setattr(work, '_save', save)
    assert work.join_unit(k, 'a1', 's')[1] == k and not work.read('T2.web')


def test_record_cap_folds_finished_parts_only(units):
    k = work.join_unit(work.reserve_unit('T1.web'), 'a1', 's')[1]
    with work.change(k) as rec:
        rec['findings'] = [{'id': i, 'text': 'x' * 200, 'state': 'open'} for i in range(20)]
        rec['parts'] = [{'part': i, 'log': 'y' * 200} for i in range(200)]
    rec, size = work.read('T1.web'), osp.getsize(work.unit_file('T1.web'))
    assert size < work.MAX + 200 and len(rec['findings']) == 20 and rec['folded'] + len(rec['parts']) == 200 and rec['parts'][-1]['part'] == 199
    with work.change(k) as rec:   # open rows over the cap do not push every part out
        rec['findings'] = [{'id': i, 'text': 'x' * 400, 'state': 'open'} for i in range(90)]
    rec = work.read('T1.web')
    assert len(rec['findings']) == 90 and rec['parts'] and rec['parts'][-1]['part'] == 199
    was = os.stat(work.unit_file('T1.web')).st_mtime_ns
    with work.change(k):
        pass
    assert os.stat(work.unit_file('T1.web')).st_mtime_ns == was   # nothing changed: no write


def test_place_reads_the_record_first_then_todays_files(units, tmp_path, monkeypatch):
    d = str(tmp_path)
    old = {'agent': 'devy-1', 'run': 'r', 'next': 'review', 'steps': [{'step': 'commit', 'dir': d}, {'step': 'mr', 'evidence': 'web!3', 'dir': d}]}
    for f, body in ((checkpoint_file('devy-1', 'r', write=True), old), (osp.join(kit_path('board', create=True), 'x.json'), {'agent': 'devy-1', 'run': 'r', 'beat': '2', 'handoffBrief': 'b.md'})):
        os.makedirs(osp.dirname(f), exist_ok=True)
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump(body, fh)
    assert work.place_of('devy-1', 'r') == {'unit': '', 'step': 'mr', 'next': 'review', 'worktrees': [d], 'mrs': ['web!3'], 'handoff': 'b.md'}
    assert work.place_of('nobody') == {'unit': '', 'step': '', 'next': '', 'worktrees': [], 'mrs': [], 'handoff': ''}
    k = work.join_unit(work.reserve_unit('T1.web', run='r', place={'worktree': d, 'mrs': ['web!4']}), 'a1', 's', name='devy-1')[1]
    with work.change(k) as rec:
        rec.update(parts=[{'part': 'ci'}], now={'next': 'merge'})
    assert work.place_of('devy-1', 'r') == {'unit': 'T1.web', 'step': 'ci', 'next': 'merge', 'worktrees': [d], 'mrs': ['web!4'], 'handoff': ''}
    work.join_unit(work.reserve_unit('T1.web/review:code'), 'b1', 's', name='revy-1')   # a review has no place in the unit
    assert work.place_of('revy-1') == {'unit': 'T1.web', 'step': '', 'next': '', 'worktrees': [], 'mrs': ['web!4'], 'handoff': ''}
    with work.change(k) as rec:
        rec['parts'].append({'part': 'a.py', 'role': 'review:code'})   # a review's part is not where the work stands
    assert work.place_of('devy-1', 'r')['step'] == 'ci'
    monkeypatch.setenv('KIT_NOW', '2099-01-01T00:00:00Z')   # the same board id on a later unit: the newest claim
    k2 = work.join_unit(work.reserve_unit('A9.web', run='r'), 'a7', 's', name='devy-1')[1]
    assert work.place_of('devy-1', 'r')['unit'] == 'A9.web'
    for x in (k, k2):
        with work.change(x) as rec:
            rec['claims']['work']['state'] = 'ended'
    assert work.place_of('devy-1', 'r')['unit'] == ''


# ---- wip: snapshots of uncommitted code, repair of a damaged worktree
@pytest.fixture
def tree(kit_env, origin_clone, tmp_path, monkeypatch):
    """A kit repo, the unit u.kit and its worktree with one committed file."""
    _, kc = origin_clone(seed=True)
    monkeypatch.setattr(wip.paths, 'KIT_DIR', str(kc))
    d = tmp_path / 'u-.claude'
    git(kc, 'worktree', 'add', '-q', '-b', 'kit/u', str(d), 'origin/main')
    (d / 'a.py').write_text('one\n', encoding='utf-8')
    git(d, 'add', '-A')
    git(d, 'commit', '-q', '-m', 'a')
    work.reserve_unit('u.kit', place={'worktree': str(d), 'branch': 'kit/u'})
    return d


def later(d, name, text, n):
    """A change newer than the last snapshot (file times and commit times are whole seconds apart)."""
    (d / name).write_text(text, encoding='utf-8')
    at = time.time() + n
    os.utime(d / name, (at, at))


@pytest.mark.real
def test_snapshots_hold_the_last_five_changes_and_go_with_the_unit(tree, monkeypatch):
    assert wip.snapshot('u.kit', str(tree)) == ''   # nothing uncommitted: nothing written
    (tree / 'big.bin').write_bytes(b'x' * (wip.BIG + 1))
    for f in ('my.key', 'prod.env', 'storageState.json', '.env/x.txt', 'AuthKey.p8', '.ssh/deploy', 'mcp.json', 'x.local.json'):   # private, one staged by hand
        (tree / f).parent.mkdir(exist_ok=True)
        (tree / f).write_text('k', encoding='utf-8')
    (tree / 'notes.txt').write_text('ghp_' + 'a1B2' * 9, encoding='utf-8')   # a key under a harmless name
    git(tree, 'add', 'my.key')
    before = git(tree, 'status', '--porcelain', '-uall').stdout
    stamps = iter(range(100))
    monkeypatch.setattr(wip, '_stamp', lambda: f'2099010100{next(stamps):04}')
    for n in range(7):
        later(tree, 'new.py', f'{n}\n', 5 + n)
        assert wip.snapshot('u.kit', str(tree))
        assert wip.snapshot('u.kit', str(tree)) == ''   # the same code again
    have = wip.taken(str(tree), 'u.kit')
    assert len(have) == wip.KEEP and git(tree, 'show', f'{have[-1][1]}:new.py').stdout == '6\n'
    assert git(tree, 'diff', '--name-only', 'HEAD', have[-1][1]).stdout.split() == ['new.py']   # no large and no secret-named file
    assert git(tree, 'status', '--porcelain', '-uall').stdout.replace('?? new.py\n', '') == before   # its index is as it was
    monkeypatch.setattr(wip, 'FILES', 1)
    assert wip.chosen(str(tree), ['new.py', 'a.py']) == ['new.py']   # past the cap the largest stay out
    later(tree, 'new.py', '\0' * 9, 30)
    assert wip.snapshot('u.kit', str(tree)) == '' and wip.taken(str(tree), 'u.kit') == have   # a damaged file never replaces a clean one
    assert wip.drop_ended() == 0   # open: kept
    rec = work.read('u.kit')
    work._save({**rec, 'done': 'x'})
    assert wip.drop_ended() == wip.KEEP and not wip.taken(str(tree), 'u.kit')


@pytest.mark.real
def test_snapshots_stay_apart_and_go_only_when_they_may(tree, tmp_path, monkeypatch):
    kc, two = wip.paths.KIT_DIR, tmp_path / 'v-.claude'
    git(kc, 'worktree', 'add', '-q', '-b', 'kit/v', str(two), 'origin/main')
    (tree / 'tokens.py').write_text('one\n', encoding='utf-8')
    (two / 'two.py').write_text('two\n', encoding='utf-8')
    monkeypatch.setattr(wip, '_stamp', lambda: '20200101000000')   # both in one second
    a, b = wip.snapshot('u.kit', str(tree)), wip.snapshot('u.kit', str(two))
    assert a and b and a != b and git(tree, 'ls-tree', '--name-only', a, 'tokens.py', 'two.py').stdout.split() == ['tokens.py']   # code is no secret by its name
    os.remove(tree / 'a.py')   # a deletion alone is a change
    monkeypatch.setattr(wip, '_stamp', lambda: '20200101000001')
    assert wip.snapshot('u.kit', str(tree))
    monkeypatch.setattr(wip.paths, 'KIT_DIR', str(two))
    assert wip.drop_ended() == 0   # run from another worktree: it knows no records of these
    monkeypatch.setattr(wip.paths, 'KIT_DIR', kc)
    assert wip.drop_ended() == 1 and len(wip.taken(str(tree), 'u.kit')) == len(wip.taken(str(two), 'u.kit')) == 1   # old and open: the newest stays
    shutil.rmtree(tree)
    git(kc, 'worktree', 'prune')
    git(kc, 'worktree', 'add', '-q', str(tmp_path / 'w-.claude'), 'kit/u')
    assert 'is checked out in' in wip.repair(work.read('u.kit'))[0] and not tree.exists()


def test_the_hook_looks_at_uncommitted_code_every_ten_minutes(tmp_path, monkeypatch):
    from _kit import os_
    from bossy import ctx_hook
    calls, d, cache = [], tmp_path / 'u-.claude', tmp_path / 'cache'
    d.mkdir()
    (tmp_path / 'product').mkdir()
    monkeypatch.setattr(os_, 'start_detached', lambda exe, args, **k: calls.append(args[-3:]))
    row = {'unit': 'u.kit#1-ab', 'session': 's', 'worktrees': [str(d), str(tmp_path / 'product'), str(tmp_path / 'gone-.claude')]}
    ctx_hook.save_wip(row, 'Read', str(cache))
    ctx_hook.save_wip({**row, 'unit': ''}, 'Bash', str(cache))
    assert calls == []   # changes no file; has no unit
    ctx_hook.save_wip(row, 'Bash', str(cache))
    ctx_hook.save_wip(row, 'Edit', str(cache))
    assert calls == [['--snapshot', 'u.kit', str(d)]]   # the kit's own tree, once
    at = time.time() - ctx_hook.WIP_SEC - 1
    os.utime(cache / 's.mark', (at, at))
    ctx_hook.save_wip(row, 'Write', str(cache))
    assert len(calls) == 2


@pytest.mark.real
def test_a_damaged_worktree_is_usable_for_the_next_agent(tree):
    rec = work.read('u.kit')
    d = str(tree)
    later(tree, 'a.py', 'one\ntwo\n', 1)
    later(tree, 'new.py', 'new\n', 1)
    assert wip.snapshot('u.kit', d) and wip.repair(rec) == []   # nothing to mend: nothing said or changed
    gd = git(d, 'rev-parse', '--absolute-git-dir').stdout.strip()
    (tree / 'a.py').write_bytes(b'\0' * 8)
    (tree / 'new.py').write_bytes(b'')   # emptied after the machine started: a person's or an agent's own act
    (tree / 'lost.py').write_bytes(b'\0' * 8)
    for f in ('HEAD', 'index'):
        with open(osp.join(gd, f), 'wb') as h:
            h.write(b'\0' * 40)
    out = '\n'.join(wip.repair(rec))
    assert 'HEAD set to kit/u' in out and 'index built again' in out and 'REPAIRED a.py' in out and 'DAMAGED lost.py: no snapshot' in out and 'new.py' not in out
    assert (tree / 'a.py').read_text(encoding='utf-8') == 'one\ntwo\n' and (tree / 'new.py').read_bytes() == b'' and any(n.endswith('.damaged') for n in os.listdir(kit_path('wip-patches')))
    (tree / 'a.py').write_bytes(b'')   # left empty by the stop, with the machine off for hours after it
    boot, sign = wip.boot_time().timestamp(), wip.boot_time().timestamp() - 9 * 3600
    os.utime(tree / 'a.py', (sign - 60, sign - 60))
    assert 'REPAIRED a.py' in ''.join(wip._files(d, 'u.kit', sign)) and boot
    wip._write(osp.join(d, '.git'), '\0' * 40)
    assert 'its .git link' in ''.join(wip.repair(rec)) and git(d, 'status', '--porcelain').returncode == 0
    os.remove(osp.join(gd, 'index'))
    open(osp.join(gd, 'index.lock'), 'w').close()   # fresh: it stays
    out = ''.join(wip.repair(rec))
    assert 'could not be built again' in out and 'index built again' not in out
    os.remove(osp.join(gd, 'index.lock'))
    assert 'index built again' in ''.join(wip.repair(rec))
    (tree / 'empty.py').write_bytes(b'')   # new and empty by intent
    os.utime(tree / 'empty.py', (sign - 60, sign - 60))
    assert 'empty.py' not in ''.join(wip._files(d, 'u.kit', sign))


@pytest.mark.real
def test_a_worktree_that_is_gone_comes_back_with_its_uncommitted_code(tree):
    later(tree, 'a.py', 'one\ntwo\n', 1)
    later(tree, 'new.py', 'new\n', 1)
    assert wip.snapshot('u.kit', str(tree))
    shutil.rmtree(tree)
    assert 'uncommitted code put back' in wip.repair(work.read('u.kit'))[0]
    assert (tree / 'a.py').read_text(encoding='utf-8') == 'one\ntwo\n' and (tree / 'new.py').read_text(encoding='utf-8') == 'new\n'
    git(tree, 'add', '-A')
    git(tree, 'commit', '-q', '-m', 'b')
    shutil.rmtree(tree)
    assert 'older than its last commit' in wip.repair(work.read('u.kit'))[0] and git(tree, 'status', '--porcelain').stdout == ''
