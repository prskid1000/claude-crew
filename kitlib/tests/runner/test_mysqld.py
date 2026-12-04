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


@pytest.mark.real
def test_take_answers_sql_and_resets_to_the_baseline(mysqld):
    assert mysqld.sql('SELECT 1') == ['1']
    mysqld.sql('CREATE DATABASE kit_probe')
    assert 'kit_probe' in mysqld.sql('SHOW DATABASES')
    assert tm.read_state(mysqld.home)['port'] == mysqld.port and mysqld.holder in tm.read_state(mysqld.home)['holders']
    tm._reset_baseline(mysqld, tm.read_state(mysqld.home))   # the next area's take: the last holder's schemas go, one binlog
    assert 'kit_probe' not in mysqld.sql('SHOW DATABASES') and len(mysqld.sql('SHOW BINARY LOGS')) == 1
