"""practice_capture (plan P1): owner turns tagged and scrubbed into events.jsonl, kit merges into kit-actions.jsonl, rotation at the cap.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area practice-capture. Exit codes: pytest's (0 pass, 1 a test failed)."""


def test_owner_turn_tagged_scrubbed_and_agents_skipped(kit_env, monkeypatch):
    from bossy.lib import practice_capture as pc
    pc.hook({'prompt': 'no, I said merge 14abc9def0x first on eu-staging, urgent; password=letmein99 mail a.b@x.io', 'session_id': 'sess12345'})
    pc.hook({'prompt': 'progress?'})
    pc.hook({'prompt': 'Progress?'})   # the same text again
    pc.hook({'prompt': 'agent turn', 'agent_id': 'a1'})
    monkeypatch.setenv('KIT_AGENT', 'devy-1')
    pc.hook({'prompt': 'launched agent prompt'})
    ev = pc.read('events')
    assert len(ev) == 3, ev
    e = ev[0]
    assert e['t'][0] == 'correction' and e['ids'] == ['14abc9def0x'] and e['env'] == ['eu-staging'] and e['u'] == ['urgent'] and e['s'] == 'sess1234'
    assert 'letmein99' not in e['x'] and 'a.b@x.io' not in e['x'] and len(e['x']) <= 300
    assert ev[1]['t'] == ['repeat-ask', 'question'] and ev[2]['t'][0] == 'repeat-ask'
    r = pc.turn_row('login admin password hunter2024x, key pk_84123456_ABCDEFGHIJKLMNOPQRST0123, call +44 7700 900123 on 2026-12-10')
    assert not any(s in str(r) for s in ('hunter2024x', 'pk_8412', '7700')) and '2026-12-10' in r['x'], r


def test_kit_merge_and_tracker_write_land_in_the_ledger(kit_env, monkeypatch):
    from _kit import adapters, host, tracker
    from bossy.lib import practice_capture as pc
    monkeypatch.setenv('KIT_AGENT', 'devy-2')
    adapters.register('git-host', 'fakehost', {'mr.merge': lambda a, v: {'sha': 'f00dbeef1234567', 'state': 'merged'}, 'mr.get': lambda a, v: {}})
    adapters.register('tracker', 'faketr', {'status': lambda a, v: 'status of t1', 'view': lambda a, v: {}})
    monkeypatch.setitem(host._ST, 'ctx', ('h', 'fakehost'))
    monkeypatch.setattr(host, '_crafty', lambda name: lambda a: a.pop('deployMr', None))   # assert_merge_allowed pops it
    host.invoke('mr.merge', {'repo': 'web', 'n': 7})
    host.invoke('mr.merge', {'repo': 'web', 'n': 8, 'deployMr': True, 'sha': 'abc1234'})
    host.invoke('mr.get', {'repo': 'web', 'n': 7})   # a read: no line
    for name, out in (('failhost', None), ('openhost', {'state': 'opened'})):   # a failed merge (None, or the open MR back): no line
        adapters.register('git-host', name, {'mr.merge': lambda a, v, o=out: o})
        adapters.invoke('git-host', name, 'mr.merge', {'repo': 'web', 'n': 9})
    monkeypatch.setattr(tracker, 'DRY', True)
    adapters.invoke('tracker', 'faketr', 'status', {'id': 't0', 'logical': 'promoted'})   # a dry run: no line
    monkeypatch.setattr(tracker, 'DRY', False)
    adapters.invoke('tracker', 'faketr', 'status', {'id': 't1', 'logical': 'promoted'})
    rows = [{k: r.get(k) for k in ('k', 'ids', 'sha', 'a', 'st')} for r in pc.read('actions')]
    assert rows == [{'k': 'merge', 'ids': ['web!7'], 'sha': 'f00dbeef1234', 'a': 'devy-2', 'st': 'merged'},
                    {'k': 'deploy.merge', 'ids': ['web!8'], 'sha': 'abc1234', 'a': 'devy-2', 'st': 'merged'},
                    {'k': 'tracker.status', 'ids': ['t1'], 'sha': None, 'a': 'devy-2', 'st': 'promoted'}], rows


def test_rotation_keeps_one_copy_and_read_spans_both(kit_env, monkeypatch):
    from bossy.lib import practice_capture as pc
    monkeypatch.setattr(pc, 'CAP_BYTES', 400)
    for i in range(30):
        pc.record_action('push', [f'b{i}'])
    f = pc._file('actions')
    import os.path as osp
    assert osp.getsize(f) <= 400 and osp.getsize(f + '.1') <= 400
    ids = [r['ids'][0] for r in pc.read('actions')]
    assert ids[-1] == 'b29' and ids == sorted(ids, key=lambda x: int(x[1:])) and 0 < len(ids) < 30   # the oldest rotated out
