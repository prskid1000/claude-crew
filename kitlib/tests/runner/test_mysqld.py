"""mysqld: the ONE kit-test mysqld (kitlib/tests/mysqld.py, port of kitlib/tests/mysqld.py): a take starts or reuses it, answers SQL, resets to the baseline
(no schema of the last holder, one binlog), and a process stamp survives only for its own process; the lock takeover, the exit holder,
a nested home, one holder and its strays.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area mysqld. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os, re, subprocess, sys, time
import os.path as osp

import pytest

import mysqld as tm
from conftest import SRC
from helpers import get_json


def test_proc_stamp_is_this_process_only():
    s = tm.proc_stamp(os.getpid())
    assert tm.stamp_alive(s) and not tm.stamp_alive('999999:1') and not tm.stamp_alive('x')


@pytest.mark.skipif(os.name != 'nt', reason='never here: job breakaway is Windows-only')
def test_start_kit_mysql_retries_without_breakaway_on_permission_error(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    (home / 'mysql').mkdir(parents=True)
    (home / 'mysql' / 'mysql.ibd').write_text('ok', encoding='utf-8')
    exe = tmp_path / 'mysqld.exe'
    exe.write_text('x', encoding='utf-8')
    seen = []
    monkeypatch.setattr(tm.shutil, 'which', lambda _: str(exe))
    monkeypatch.setattr(tm, 'mysql_home', lambda: str(home))
    monkeypatch.setattr(tm, 'enter_lock', lambda _: type('L', (), {'release': lambda self: None})())
    monkeypatch.setattr(tm, 'port_open', lambda p: len(seen) >= 2)
    monkeypatch.setattr(tm, '_reset_baseline', lambda *a: None)

    def fake_popen(args, **kw):
        cf = kw.get('creationflags', 0)
        seen.append(cf)
        if cf & getattr(tm.subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0):
            raise PermissionError(13, 'Access is denied', None, 5)
        return type('P', (), {'pid': os.getpid()})()
    monkeypatch.setattr(tm.subprocess, 'Popen', fake_popen)
    srv = tm.start_kit_mysql()
    assert len(seen) == 2 and (seen[0] & tm.subprocess.CREATE_BREAKAWAY_FROM_JOB) and not (seen[1] & tm.subprocess.CREATE_BREAKAWAY_FROM_JOB) and srv.port > 0


@pytest.mark.smoke
@pytest.mark.real
def test_take_answers_sql_and_resets_to_the_baseline(mysqld):
    assert mysqld.sql('SELECT 1') == ['1']
    mysqld.sql('CREATE DATABASE kit_probe')
    assert 'kit_probe' in mysqld.sql('SHOW DATABASES')
    assert tm.read_state(mysqld.home)['port'] == mysqld.port and mysqld.holder in tm.read_state(mysqld.home)['holders']
    tm._reset_baseline(mysqld)   # the next area's take: the last holder's schemas go, one binlog
    assert 'kit_probe' not in mysqld.sql('SHOW DATABASES') and len(mysqld.sql('SHOW BINARY LOGS')) == 1


# ---- kitlib/tests/mysqld.py (the one kit-test mysqld; kitlib/tests/mysqld.py before)
HOLD = '''import sys, time, datetime
sys.path.insert(0, sys.argv[1]); import mysqld
d, run, age = sys.argv[2], sys.argv[3], float(sys.argv[4])
l = mysqld.enter_lock(d, 0)
s = mysqld.read_state(d); s['lock']['run'] = s['lock']['holder'] if run == 'self' else run
s['lock']['at'] = (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=age)).isoformat(); mysqld.save_state(d, s)
open(d + '/held', 'w').close(); time.sleep(60)
'''


@pytest.mark.real
def test_mysqld_lock_takeover(tmp_path, capsys):
    import mysqld
    got = []
    for run, age, wait in (('1:1', 0, 0.5), ('self', 20, 0.05)):
        d = tmp_path / f'lock-{len(got)}'
        d.mkdir()
        hp = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', HOLD, osp.join(SRC, 'kitlib', 'tests'), str(d), run, str(age)])   # hidden-ok: the runner's console
        try:
            for _ in range(100):
                if (d / 'held').exists():
                    break
                time.sleep(0.2)
            try:
                mysqld.enter_lock(str(d), wait).release()
                res = 'got'
            except RuntimeError as e:
                res = f'threw {e}'
            got.append(capsys.readouterr().err.strip() + ' / ' + res)
        finally:
            hp.kill()
            hp.wait(10)
    assert re.search(r'outlived its run 1:1: ended, lock taken over .*/ got$', got[0], re.S), got
    assert re.search(r'WATCH test mysqld lock held 2\d min by \d+:\d+ .* / threw .*held 0\.05 min by \d+:\d+', got[1], re.S), got


def test_mysqld_exit_holder(tmp_path):
    import mysqld
    import psutil
    d = str(tmp_path)
    me, par = mysqld.proc_stamp(os.getpid()), mysqld.proc_stamp(psutil.Process().ppid())
    own = []
    for hs in ([me, par], [me]):   # the server outlives its last holder: the next run takes it
        mysqld.save_state(d, {'server': '1:1', 'port': 1, 'key': 'k', 'data': 'd', 'holders': hs, 'starts': []})
        mysqld.exit_holder(d, os.getpid())
        s = mysqld.read_state(d)
        own.append(f"{s['server'] or ''}|{','.join(s['holders'])}")
    keys = set(s)
    mysqld.save_state(d, {'server': '1:1', 'port': 1, 'key': 'k', 'data': 'd', 'holders': [par], 'starts': []})
    held, t0 = mysqld.enter_lock(d, 0), time.time()
    try:
        mysqld.exit_holder(d, os.getpid())
    finally:
        held.release()
    own.append(f"{mysqld.read_state(d)['server']}|{int(time.time() - t0)} s")
    mysqld.save_state(d, {'server': '1:1', 'port': 1, 'key': 'k', 'data': 'd', 'holders': [me], 'starts': []})
    held, t0 = mysqld.enter_lock(d, 0), time.time()   # a holder's end waits wait_minutes for a lock another suite holds, then returns
    try:
        mysqld.exit_holder(d, os.getpid(), wait_minutes=0.02)
    finally:
        held.release()
    own.append(f"{mysqld.read_state(d)['server']}|{time.time() - t0 < 30}")
    with open(osp.join(SRC, 'skills', 'bossy', 'references', 'state.md'), encoding='utf-8') as fh:
        row = re.search(r'`kit-tests-db` \|[^|]+\| `json v\d+: ([^`]+)`', fh.read()).group(1).split(' ')
    assert own == [f'1:1|{par}', '1:1|', '1:1|0 s', '1:1|True'], own
    assert len(row) >= 3 and not [k for k in row if k not in keys], (row, keys)


def test_each_chunk_of_a_run_counts_its_own_starts(tmp_path):
    import mysqld
    d, me = str(tmp_path), mysqld.proc_stamp(os.getpid())
    for n in (1, 1, 2):   # the idle stop between two chunks; two starts inside one chunk still count
        st = mysqld.read_state(d)
        mysqld.save_state(d, {**st, 'server': '1:1', 'holders': [me], 'starts': [*st.get('starts', ['9:9']), *[me] * n], 'strays': [f'{me} 7:7 x']})
        got = mysqld.exit_holder(d, os.getpid())
        assert got == {'starts': n, 'strays': [f'{me} 7:7 x']} and mysqld.read_state(d)['starts'] == ['9:9']


@pytest.mark.real
def test_mysqld_nested_home(tmp_path, monkeypatch):
    import mysqld
    outer = mysqld.mysql_home()
    nest = tmp_path / 'nest'
    (nest / 'kitlib' / 'crafty').mkdir(parents=True)
    subprocess.run(['git', '-C', str(nest), 'init', '-q'], check=True)
    with open(osp.join(SRC, 'kitlib', 'crafty', 'kit.example.json'), 'rb') as a, open(nest / 'kitlib' / 'crafty' / 'kit.example.json', 'wb') as b:
        b.write(a.read())
    monkeypatch.setenv('KIT_TEST_MYSQL_HOME', outer)
    got = mysqld.mysql_home(str(nest))
    assert got == outer and not got.startswith(str(nest))


class _P:
    def __init__(self, pid, ppid, cmd):
        self.info = {'pid': pid, 'ppid': ppid, 'name': 'mysqld.exe', 'cmdline': cmd.split(' ')}


def test_mysqld_one_holder_and_strays(tmp_path, monkeypatch):
    import mysqld
    import psutil
    held = mysqld.enter_lock(str(tmp_path), 0)
    try:
        mysqld.enter_lock(str(tmp_path), 0).release()
        second = 'got it'
    except RuntimeError:
        second = 'refused'
    finally:
        held.release()
    rt = get_json(osp.join(SRC, 'kitlib', 'crafty', 'kit.example.json'))['_paths']['runtimeDir']
    fakes = [_P(10, 1, '"mysqld.exe" --no-defaults "--datadir=D:\\k\\.state\\kit-tests\\mysql" --port=1'),
             _P(11, 10, 'mysqld.exe --no-defaults --datadir=D:\\k\\.state\\kit-tests\\mysql'),
             _P(20, 2, f'mysqld.exe --no-defaults "--datadir=D:\\w\\{rt}\\work\\tests\\mysqld-77" --port=2'),
             _P(30, 3, 'mysqld.exe --defaults-file=C:\\ProgramData\\my.ini')]
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs=None: iter(fakes))
    st = mysqld.strays('10:5')
    assert second == 'refused' and len(st) == 1 and re.match(r'^20 .*mysqld-77$', st[0]), st
