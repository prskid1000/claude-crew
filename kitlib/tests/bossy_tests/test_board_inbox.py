"""board inbox -All (bossy/lib/board.py): read messages are listed again; a plain inbox shows unread ones once (main 2026-12-05); join warns on a kitty area overlap.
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


def test_join_area_overlap_watch(kit_env):
    from bossy.lib import board
    live = [{'agent': 'kitty-a', 'type': 'kitty', 'run': 'r1', 'area': 'kitlib/bossy/lib ROUTER.md'},
            {'agent': 'kitty-b', 'type': 'kitty', 'run': 'r2', 'area': 'skills/envy'}, {'agent': 'devy-1', 'type': 'devy', 'run': 'r3', 'area': 'ROUTER.md'}]
    w = board.area_overlap('kitty', 'r9', 'kitlib\\bossy\\lib\\board.py, docs', live)
    assert len(w) == 1 and 'kitty-a' in w[0] and 'kitlib/bossy/lib/board.py' in w[0]
    assert board.area_overlap('kitty', 'r1', 'ROUTER.md', live) == [] and board.area_overlap('devy', 'r9', 'ROUTER.md', live) == []
