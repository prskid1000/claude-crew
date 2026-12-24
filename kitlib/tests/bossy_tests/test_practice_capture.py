"""practice_capture (plan P1): owner turns tagged and scrubbed into events.jsonl, kit merges into kit-actions.jsonl, rotation at the cap.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area practice-capture. Exit codes: pytest's (0 pass, 1 a test failed)."""


def _reg(monkeypatch, kind, name, verbs):
    """A fake adapter in the live registry, removed after the test (as conftest fake_host)."""
    from _kit import adapters
    monkeypatch.setitem(adapters.ADAPTERS.setdefault(kind, {}), name, verbs)


def test_owner_turn_tagged_scrubbed_and_agents_skipped(kit_env, monkeypatch):
    from bossy.lib import practice_capture as pc
    pc.hook({'prompt': 'no, I said merge 14abc9def0x first on eu-staging, urgent; password=letmein99 mail a.b@x.io', 'session_id': 'sess12345'})
    pc.hook({'prompt': 'progress?'})
    pc.hook({'prompt': 'Progress?'})   # the same text again
    pc.hook({'prompt': 'agent turn', 'agent_id': 'a1'})
    pc.hook({'prompt': 'STEP: a local --agent job', 'agent_type': 'steppy'})   # a kit crew --agent run (local or headless)
    monkeypatch.setenv('KIT_AGENT', 'devy-1')
    pc.hook({'prompt': 'launched agent prompt'})
    monkeypatch.delenv('KIT_AGENT')
    note = '<task-notification>\n<task-id>a1</task-id>\n<summary>Agent "x" is %s</summary>\n<result>%s</result>\n<usage>1</usage>\n</task-notification>'
    waits, line = 'waiting on its own background work', 'WAITING: kit tests'
    assert '"decision": "block"' in pc.hook({'prompt': note % (waits, line)})   # an agent that only waits starts no coordinator turn
    for text in (note % (waits, '{"role": "revy", "findings": []}'), note % (waits, line + '\nVerdict: fail'), note % ('finished', line),
                 note % (waits, line) + '\n' + note % ('finished', 'done'), 'why did it say ' + note % (waits, line),
                 note % (waits, 'WAITING: owner yes on the deploy'), note % (waits, 'WAITING: need the test login'),
                 note % (waits, 'Verdict: fail, it said <summary>Agent "y" is %s</summary><result>%s</result>' % (waits, line))):
        assert pc.hook({'prompt': text}) is None, text   # a report, more lines, a second notice, a need or a quote passes
    ev = pc.read('events')
    assert len(ev) == 4 and ev.pop()['x'].startswith('why did it say'), ev
    e = ev[0]
    assert e['t'][0] == 'correction' and e['ids'] == ['14abc9def0x'] and e['env'] == ['eu-staging'] and e['u'] == ['urgent'] and e['s'] == 'sess1234'
    assert 'letmein99' not in e['x'] and 'a.b@x.io' not in e['x'] and len(e['x']) <= 300
    assert ev[1]['t'] == ['repeat-ask', 'question'] and ev[2]['t'][0] == 'repeat-ask'
    import os
    from _kit import jsonio, paths
    assert pc.unrecorded_line() == ''   # no decision yet: nothing printed
    jsonio.write_state(os.path.join(paths.kit_path('decisions', create=True), 'd1.json'), {'id': 'd1', 'answeredAt': '2000-01-01T00:00:00.000Z', 'status': 'answered'}, 2)
    assert pc.unrecorded_line().startswith('3 owner messages since the last decision (00:00 UTC)') and 'letmein99' not in pc.unrecorded_line()   # count and time, no text
    jsonio.write_state(os.path.join(paths.kit_path('decisions'), 'd2.json'), {'id': 'd2', 'at': '2999-01-01T00:00:00.000Z', 'status': 'pending'}, 2)
    assert pc.unrecorded_line().startswith('3 owner')   # a pending ask is no owner word
    assert pc.notice('{"agent_type": "steppy"}') == ''   # a kit crew --agent run: no coordinator line
    assert all('3 owner' in pc.notice(x) for x in ('', 'x', '{"agent_type": "my-main"}'))   # no input, bad input, a custom main-thread agent
    r = pc.turn_row('login admin password hunter2024x, key pk_84123456_ABCDEFGHIJKLMNOPQRST0123, call +44 7700 900123 on 2026-12-10')
    assert not any(s in str(r) for s in ('hunter2024x', 'pk_8412', '7700')) and '2026-12-10' in r['x'], r


def test_kit_merge_and_tracker_write_land_in_the_ledger(kit_env, monkeypatch):
    from _kit import adapters, host, tracker
    from bossy.lib import practice_capture as pc
    monkeypatch.setenv('KIT_AGENT', 'devy-2')
    _reg(monkeypatch, 'git-host', 'fakehost', {'mr.merge': lambda a, v: {'sha': 'f00dbeef1234567', 'state': 'merged'}, 'mr.get': lambda a, v: {}})
    _reg(monkeypatch, 'tracker', 'faketr', {'status': lambda a, v: 'status of t1', 'view': lambda a, v: {}})
    monkeypatch.setitem(host._ST, 'ctx', ('h', 'fakehost'))
    monkeypatch.setattr(host, '_crafty', lambda name: lambda a: a.pop('deployMr', None))   # assert_merge_allowed pops it
    host.invoke('mr.merge', {'repo': 'web', 'n': 7})
    host.invoke('mr.merge', {'repo': 'web', 'n': 8, 'deployMr': True, 'sha': 'abc1234'})
    host.invoke('mr.get', {'repo': 'web', 'n': 7})   # a read: no line
    for name, out in (('failhost', None), ('openhost', {'state': 'opened'})):   # a failed merge (None, or the open MR back): no line
        _reg(monkeypatch, 'git-host', name, {'mr.merge': lambda a, v, o=out: o})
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
    from _kit import practice_ledger
    from bossy.lib import practice_capture as pc
    monkeypatch.setattr(practice_ledger, 'CAP_BYTES', 400)
    for i in range(30):
        pc.record_action('push', [f'b{i}'])
    f = pc._file('actions')
    import os.path as osp
    assert osp.getsize(f) <= 400 and osp.getsize(f + '.1') <= 400
    ids = [r['ids'][0] for r in pc.read('actions')]
    assert ids[-1] == 'b29' and ids == sorted(ids, key=lambda x: int(x[1:])) and 0 < len(ids) < 30   # the oldest rotated out
    import json
    from _kit import config
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        json.dump({'steps': {'learn': {'practice': 'off'}}}, fh)
    config.reload()
    pc.record_action('push', ['b30'])
    assert [r['ids'][0] for r in pc.read('actions')][-1] == 'b29'   # steps.learn.practice off: nothing recorded


def test_world_poll_attributes_and_dedupes(kit_env, monkeypatch, tmp_path):
    """P2: a supervise beat's own reads -> a hand-started pipeline is a person's (a redo of the kit's deploy), kit deploys' pipelines (tag
    sha, merge commit) are excluded, one merge seen through mr.list, mr.get and its push pipeline counts once, history before the first
    tick is skipped, a tracker move after its baseline counts, a kit move is the kit's and two person moves in one bucket count twice."""
    import datetime, time
    import os.path as osp
    from _kit import adapters, paths
    from bossy.lib import practice_capture as pc
    for k in ('CLAUDECODE', 'CLAUDE_AGENT', 'KIT_AGENT', 'KIT_API_WHO', 'KIT_API_LEDGER'):
        monkeypatch.delenv(k, raising=False)
    pc._KNOWN.clear()   # one dict shared with _kit.practice_ledger: tap and poll read the same copy
    now, clk = time.time(), [-20]
    iso = lambda s: datetime.datetime.fromtimestamp(now + s, datetime.timezone.utc).isoformat()
    monkeypatch.setattr(paths, 'kit_stamp', lambda *a: iso(clk[0]))   # ledger and tap stamps on the test's clock
    monkeypatch.setenv('KIT_AGENT', 'opsy-1')
    pc.record_action('deploy.merge', ['web:v1'], 'aaaa1111bbbb')   # a tag deploy: the tag's sha
    pc.record_action('deploy.merge', ['grp/web!12'], 'dddd4444aaaa', st='merged', mc='9999aaaa0000')   # a deploy MR: its merge commit
    monkeypatch.delenv('KIT_AGENT')
    task = {'id': 't1', 'status': 'open'}
    merged = {'iid': 9, 'state': 'merged', 'merged_at': iso(170), 'merge_commit_sha': 'cccc2222dddd'}
    _reg(monkeypatch, 'ci', 'fakeci', {'runs': lambda a, v: [
        {'id': 5, 'sha': 'aaaa1111bbbb', 'ref': 'v1', 'source': 'push', 'created_at': iso(60)},       # the kit's tag deploy
        {'id': 6, 'sha': 'aaaa1111bbbb', 'ref': 'staging', 'source': 'web', 'created_at': iso(120)},  # started by hand
        {'id': 7, 'sha': 'cccc2222dddd', 'ref': 'main', 'source': 'push', 'created_at': iso(180)},    # the merge commit's push
        {'id': 8, 'sha': 'eeee3333ffff', 'ref': 'main', 'source': 'schedule', 'created_at': iso(190)},
        {'id': 9, 'sha': '9999aaaa0000', 'ref': 'staging', 'source': 'push', 'created_at': iso(150)}]})   # the deploy MR's push
    _reg(monkeypatch, 'git-host', 'fakegh', {'mr.list': lambda a, v: [merged, {'iid': 3, 'merged_at': iso(-2 * 86400), 'sha': 'bbbb5555cccc'}],
                                             'mr.get': lambda a, v: merged})
    _reg(monkeypatch, 'tracker', 'faketr', {'view': lambda a, v: dict(task)})

    def beat():
        adapters.invoke('ci', 'fakeci', 'runs', {'repo': 'grp/web', 'ref': 'main'})
        adapters.invoke('git-host', 'fakegh', 'mr.list', {'repo': 'grp/web', 'state': 'merged'})
        adapters.invoke('git-host', 'fakegh', 'mr.get', {'repo': 'web', 'n': 9})
        adapters.invoke('tracker', 'faketr', 'view', {'id': 't1'})

    def move(st, at, agent=''):
        clk[0] = at
        if agent:
            monkeypatch.setenv('KIT_AGENT', agent)
            pc.record_action('tracker.status', ['t1'])
            monkeypatch.delenv('KIT_AGENT')
        task['status'], clk[0] = st, at + 10
        adapters.invoke('tracker', 'faketr', 'view', {'id': 't1'})
    adapters.invoke('tracker', 'faketr', 'view', {'id': 't1'})   # outside a beat: no row
    monkeypatch.setenv('KIT_API_LEDGER', str(tmp_path / 'ledger.txt'))
    adapters.invoke('tracker', 'faketr', 'view', {'id': 't1'})   # the beat is over (no ledger file): no row
    (tmp_path / 'ledger.txt').write_text('')
    clk[0] = -15
    adapters.invoke('tracker', 'faketr', 'view', {'id': 't1'})
    assert pc.poll(now - 10) == {'person': 0, 'agent': 0, 'unknown': 0, 'held': 0}   # the first tick: the baseline only
    clk[0] = 5
    task['status'] = 'in review'
    pc.record_action('env.restart', ['local:api'])   # a person's own shell
    beat()
    assert pc.poll(now + 200)['held'] == 7   # younger than GRACE: judged next tick (the push of the merge is already the merge's)
    assert pc.poll(now + 3600) == {'person': 4, 'agent': 2, 'unknown': 1, 'held': 0}
    clk[0] = 3650
    beat()
    assert not osp.exists(pc._file('spool')) and pc.poll(now + 3660)['person'] == 0   # seen before: not even spooled
    move('failed', 3700, 'devy-1')
    assert pc.poll(now + 4400) == {'person': 0, 'agent': 1, 'unknown': 0, 'held': 0}
    move('reopened', 3800)
    move('closed', 3815)   # the same 15 min bucket
    assert pc.poll(now + 5000)['person'] == 2
    rows = sorted((r['k'], r['id'], r.get('st'), bool(r.get('redo'))) for r in pc.read('world'))
    assert rows == [('env.restart', 'local:api', None, False), ('merge', 'web!9', None, False), ('pipeline', 'web#6', None, True),
                    ('tracker.status', 't1', 'closed', True), ('tracker.status', 't1', 'in review', False),
                    ('tracker.status', 't1', 'reopened', True)], rows
