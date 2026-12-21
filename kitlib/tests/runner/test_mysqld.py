"""mysqld: the ONE kit-test mysqld (kitlib/tests/mysqld.py, port of kitlib/tests/mysqld.py): a take starts or reuses it, answers SQL, resets to the baseline
(no schema of the last holder, one binlog), and a process stamp survives only for its own process.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area mysqld. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os

import pytest

import mysqld as tm

pytestmark = pytest.mark.needs_mysqld


def test_proc_stamp_is_this_process_only():
    s = tm.proc_stamp(os.getpid())
    assert tm.stamp_alive(s) and not tm.stamp_alive('999999:1') and not tm.stamp_alive('x')


@pytest.mark.skipif(os.name != 'nt', reason='job breakaway is Windows-only')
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


@pytest.mark.real
def test_take_answers_sql_and_resets_to_the_baseline(mysqld):
    assert mysqld.sql('SELECT 1') == ['1']
    mysqld.sql('CREATE DATABASE kit_probe')
    assert 'kit_probe' in mysqld.sql('SHOW DATABASES')
    assert tm.read_state(mysqld.home)['port'] == mysqld.port and mysqld.holder in tm.read_state(mysqld.home)['holders']
    tm._reset_baseline(mysqld, tm.read_state(mysqld.home))   # the next area's take: the last holder's schemas go, one binlog
    assert 'kit_probe' not in mysqld.sql('SHOW DATABASES') and len(mysqld.sql('SHOW BINARY LOGS')) == 1
