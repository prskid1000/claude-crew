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


def test_leave_one_step_stopped_or_parked(kit_env, tmp_path):   # board leave -Run -Agent <step> -Status stopped | parked
    import json
    from _kit import paths, status
    from bossy.lib import board
    wf = tmp_path / 'wf_1'
    wf.mkdir()
    st = [{'type': 'started', 'agentId': i, 'label': l} for i, l in (('a1', 'test:T2'), ('a2', 'retest-strong:T3'), ('a3', 'test:T4'))]
    (wf / 'journal.jsonl').write_text('\n'.join(json.dumps(x) for x in st), encoding='utf-8')
    for s in st:
        (wf / f"agent-{s['agentId']}.jsonl").write_text('{}', encoding='utf-8')
    rec = tmp_path / 'self-testy-r1.json'
    rec.write_text(json.dumps({'run': 'r1', 'wfDir': str(wf)}), encoding='utf-8')
    arg = lambda name, status_: dict(run='r1', agent=name, status=status_, reason='emulators off', force=False)
    launches = lambda: [{**json.loads(rec.read_text(encoding='utf-8')), '_file': str(rec)}]
    assert board.mark_steps('r1', 'T9', {'state': 'stopped'}, launches()) == []   # no such open step: nothing written
    assert board.mark_steps('r1', 'T2', {'state': 'stopped', 'at': paths.kit_stamp()}, launches()) == ['test:T2']
    assert board.mark_steps('r1', 'retest-strong:T3', {'state': 'paused', 'at': paths.kit_stamp(), 'why': 'emulators off'}, launches()) == ['retest-strong:T3']
    recs = launches()
    assert [s['label'] for s in status.running_steps(st, [], recs, str(wf))] == ['retest-strong:T3', 'test:T4']   # stopped: no row
    assert status.step_mark(recs, st[1], str(wf))['why'] == 'emulators off' and status.step_mark(recs, st[2], str(wf)) is None
    old = [{'stepMarks': {'test:T2': {'state': 'stopped', 'at': '2020-01-01T00:00:00Z'}}}]   # the run started the step after the mark: lapsed
    assert len(status.running_steps(st, [], old, str(wf))) == 3
    cells = status.status_cells([status.set_status_state({'name': 'T3', 'wait': 'paused: emulators off'}), status.set_status_state({'name': 'T4'})])
    assert [c['state'] for c in cells] == ['STUCK (no progress seen)', 'PAUSED: emulators off']
    assert board._leave_row(arg('T9', 'parked'), []) == 1


def test_join_area_overlap_watch(kit_env):
    from bossy.lib import board
    live = [{'agent': 'kitty-a', 'type': 'kitty', 'run': 'r1', 'area': 'kitlib/bossy/lib ROUTER.md'},
            {'agent': 'kitty-b', 'type': 'kitty', 'run': 'r2', 'area': 'skills/envy'}, {'agent': 'devy-1', 'type': 'devy', 'run': 'r3', 'area': 'ROUTER.md'}]
    w = board.area_overlap('kitty', 'r9', 'kitlib\\bossy\\lib\\board.py, docs', live)
    assert len(w) == 1 and 'kitty-a' in w[0] and 'kitlib/bossy/lib/board.py' in w[0]
    assert board.area_overlap('kitty', 'r1', 'ROUTER.md', live) == [] and board.area_overlap('devy', 'r9', 'ROUTER.md', live) == []
