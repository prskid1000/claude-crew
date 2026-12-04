"""board inbox -All (bossy/lib/board.py): read messages are listed again; a plain inbox shows unread ones once (main 2026-12-05).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area board-inbox. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest


@pytest.mark.real
def test_inbox_all_lists_read_messages(run):
    assert run('bossy', 'board', 'msg', '-To', 'agent-a', '-Agent', 'agent-b', '-Text', 'ping one').returncode == 0
    first = run('bossy', 'board', 'inbox', '-Agent', 'agent-a')
    again = run('bossy', 'board', 'inbox', '-Agent', 'agent-a')
    every = run('bossy', 'board', 'inbox', '-Agent', 'agent-a', '-All')
    assert 'ping one' in first.stdout and 'ping one' not in again.stdout
    assert every.returncode == 0 and 'ping one' in every.stdout and 'TypeError' not in every.stderr
