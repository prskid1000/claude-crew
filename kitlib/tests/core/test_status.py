"""_kit/status.py: status_cells renders a stopped run's wait as STOPPED, the row state stays WAITING.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area status. Exit codes: pytest's (0 pass, 1 a test failed)."""


def test_paused_wait_renders_paused():   # _kit/status.py status_cells: the row state stays WAITING
    from _kit import status
    rows = [status.set_status_state({'name': 'T3', 'wait': 'paused: emulators off'}), status.set_status_state({'name': 'T5', 'wait': 'owner pause'}),
            status.set_status_state({'name': 'T4'})]
    assert [c['state'] for c in status.status_cells(rows)] == ['STUCK (no progress seen)', 'STOPPED: emulators off', 'STOPPED: by the owner']
