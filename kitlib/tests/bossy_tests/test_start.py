"""start (bossy/lib/start.py): area_state rebuilds each item's done steps from its task's MRs, the tracker and the tracking
store: merged, open, unknown (offline or an unreadable MR), done (tracker past dev); after a crash one ask, only the picks start; a cut run goes on;
a cut kitty goes on from its unit key alone (bossy/lib/units.py). Usage: python -X utf8 kitlib/tests/kit_tests.py --area start.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, re, subprocess
import os.path as osp

import pytest

from _kit import jsonio, paths, proc, work
from bossy import ctx_hook
from bossy.lib import board, crash, land_train, launch, orphans, start, units, util
from crafty.lib import checkpoint


def test_area_state_merged_open_unknown_and_done(kit_env, monkeypatch):
    from _kit import host, tracker
    from bossy.lib import track
    mrs = {'g/web!1': {'state': 'merged', 'source_branch': 'feat/abc12345', 'title': 'abc12345 login', 'web_url': 'https://h/web/1'},
           'g/api!2': {'state': 'opened', 'source_branch': 'feat/def67890', 'title': 'def67890 logout'}}
    status = {'abc12345': 'in progress', 'def67890': 'in progress'}
    up = {'v': True}
    monkeypatch.setattr(start, 'online', lambda *a, **k: up['v'])
    monkeypatch.setattr(start.kit_steps, 'off_under', lambda family, **ctx: [])
    monkeypatch.setattr(start.jsonio, 'read_tracking', lambda strict=False: {'tasks': {'abc12345': {'mrs': ['web!1']}}})
    monkeypatch.setattr(track, 'find_task_mrs', lambda task, repos=None, recent=False: {'abc12345': ['web!1'], 'def67890': ['api!2']}[task])
    monkeypatch.setattr(host, 'host_project', lambda r, raw=False: f'g/{r}')
    monkeypatch.setattr(host, 'invoke', lambda verb, a=None, no_memo=False: mrs[f"{a['repo']}!{a['n']}"])
    monkeypatch.setattr(host, 'LAST_FAILED', None, raising=False)
    monkeypatch.setattr(tracker, 'get_task', lambda task_id, fresh=False: {'status': status[task_id], 'description': ''})
    monkeypatch.setattr(tracker, 'get_comments', lambda task_id, *a, **k: [])
    monkeypatch.setattr(tracker, 'status_is', lambda status, logical, scope='': status == 'in test' and bool({'promoted', 'inTest'} & set(logical)))
    ag = {'items': 'abc12345 login, def67890 logout'}

    def state():
        monkeypatch.setattr(start, '_ONCE', {})
        r = start.area_state(ag)
        return r['state'], r['skip'], [(i['state'], i['done']) for i in r['items']]
    assert state() == ('open', ['build'], [('merged', ['build', 'review', 'ci', 'merge', 'tracker']), ('open', ['build'])])
    from _kit import jsonio, paths   # the open item's local loop: what a checkpoint recorded for the code the MR holds, never a guess
    from crafty.lib import checkpoint
    f = paths.kit_path('agents', create=True) + '/devy-a/resume-r1.json'

    def loop(**row):
        monkeypatch.setattr(start, '_ONCE', {})
        if row:
            jsonio.write_atomic(f, jsonio.dumps({'steps': [{'step': 'loop', 'item': 'def67890', 'at': '2026-12-04T10:00:00Z', **row}]}))
        return start.area_state(ag)['loop']
    assert loop() == {'status': 'NONE', 'evidence': 'def67890 logout: no local loop recorded'}
    mrs['g/api!2']['sha'] = 'aaaaaaa1111'
    for ev, head, want in (('round 2 PASS', 'aaaaaaa', 'PASS'), ('round 2 FAIL', 'aaaaaaa', 'FAIL'), ('round 2 PASS', 'bbbbbbb', 'NONE'), ('round 2 PASS', '', 'NONE'),
                           ('round 2 FAIL', 'bbbbbbb', 'NONE'), ('PASS owner word: skip it', 'bbbbbbb', 'PASS'), ('BLOCKED env', 'aaaaaaa', 'NONE'), ('PASS, no owner word needed', 'bbbbbbb', 'NONE'), ('PASS, owner word not needed', 'bbbbbbb', 'NONE')):
        assert loop(evidence=ev, head=head)['status'] == want, (ev, head)
    two = [{'state': 'opened', 'sha': s} for s in ('aaaaaaa1111', 'ccccccc2222')]   # two open MRs: the loop proves only the head it ran on
    for ev, want in (('round 2 PASS', 'NONE'), ('round 2 FAIL', 'FAIL')):
        loop(evidence=ev, head='aaaaaaa')
        assert start._loop_state([{'item': 'x', 'task': 'def67890', 'state': 'open', 'mrs': two}], (), {})['status'] == want
    assert checkpoint.newest_loop('abc12345', {'abc12345': {'mrs': ['web!1']}, 'def67890': {'mrs': ['web!1']}}) and not checkpoint.newest_loop('abc12345', {})   # a shared MR counts
    status['def67890'] = 'in test'   # tested on a deployed env: every dev step done
    got = state()
    assert got[0] == 'merged' and got[2][1] == ('done', start._STEPS)
    monkeypatch.setattr(host, 'invoke', lambda verb, a=None, no_memo=False: (_ for _ in ()).throw(OSError('down')) if a['repo'] == 'g/web' else mrs['g/api!2'])   # an MR read failed: its item is unknown, never guessed done
    assert state()[2][0] == ('unknown', [])
    up['v'] = False   # offline: nothing is known
    assert state() == ('unknown', [], [('unknown', []), ('done', start._STEPS)])


DEAD = {'holderPid': 999999, 'holderStart': '2026-01-01T00:00:00Z'}   # the session a power cut ended


@pytest.fixture
def cut(kit_env, monkeypatch):
    """A power cut: a /buildy run of 7 areas, a /testy run and a kitty, no live holder; the host is reached by fakes that count writes."""
    from _kit import host, jsonio, paths, tracker
    from bossy.lib import hooks, supervise_resources, track
    wrote = []
    at = paths.kit_stamp()
    monkeypatch.setattr(start, 'online', lambda *a, **k: True)
    monkeypatch.setattr(hooks, 'run', lambda *a, **k: [])
    monkeypatch.setattr(supervise_resources, 'stop_learn', lambda *a: [])
    monkeypatch.setattr(track, 'find_task_mrs', lambda t, *a, **k: ['web!1'] if t == 'aaaa0001' else [])
    monkeypatch.setattr(host, 'host_project', lambda r, raw=False: f'g/{r}')
    monkeypatch.setattr(host, 'LAST_FAILED', None, raising=False)
    monkeypatch.setattr(host, 'invoke', lambda v, a=None, **k: wrote.append(v) if v not in ('mr.get', 'mr.list') else
                        {'state': 'merged', 'source_branch': 'f/aaaa0001', 'title': 'aaaa0001', 'web_url': 'https://h/web/1'} if v == 'mr.get' else [])
    monkeypatch.setattr(tracker, 'get_task', lambda i, fresh=False: {'status': 'in test' if i == 'aaaa0001' else 'in progress'})
    monkeypatch.setattr(tracker, 'get_comments', lambda *a, **k: [])
    monkeypatch.setattr(tracker, 'status_is', lambda s, logical, scope='': s == 'in test')
    monkeypatch.setattr(tracker, 'flush_outbox', lambda **k: [])
    monkeypatch.setattr(launch, 'orphan_qa', lambda h: [])
    launch._ARGS.clear()

    def record(leaf, run, args, **k):
        jsonio.write_state(paths.osp.join(paths.kit_path('launches', create=True), f'self-{run}.json'), {'script': f'D:/k/workflows/{leaf}', 'run': run, 'at': paths.kit_stamp(), 'crashed': at, 'args': args, **DEAD, **k})
    record('buildy.js', 'wave', {'run': 'wave', 'brief': 'D:/b/wave.md', 'agents': [{'id': f'a{i}', 'items': f'aaaa000{i} part {i}', 'area': f'area {i}', **({'dependsOn': ['a1', 'a2']} if i == 3 else {})} for i in range(1, 8)]})
    record('testy.js', 'qa-1', {'runDir': 'D:/qa/qa-1'}, runDir='D:/qa/qa-1')
    for n, k in ((1, {'subject': 'crash'}), (2, {'type': 'revy'})):   # a reviewer without a checkpoint is its parent's to start again
        jsonio.write_state(paths.osp.join(paths.kit_path('board', create=True), f's{n}.json'), {'agent': f'kitty-{n}', 'type': 'kitty', 'session': f's{n}', 'run': f'kitty-r{n}', 'status': 'left', 'beat': at, 'crashed': at, **DEAD, **k})
    return wrote, record


def _ask(capsys):
    from bossy.lib import crash
    o = crash.refresh()
    capsys.readouterr()
    assert start.start(ask=o['id']) == 0
    return o['id'], capsys.readouterr().out


def _calls(out):
    return [json.loads(ln.split('args: ', 1)[1].removesuffix(' })')) for ln in out.splitlines() if 'RELAUNCH' in ln]


def test_after_a_crash_one_ask_then_only_the_picks_start(cut, capsys):
    from bossy.lib import crash
    wrote, record = cut
    first = crash.lines()
    assert len(first) == 1 and '9 unfinished task(s), start NONE' in first[0] and crash.lines() == first   # a second session: the same ask
    for word in ({'run': 'wave'}, {'task': 'aaaa0002'}, {'all_': True}):   # no other way in before the answer
        capsys.readouterr()
        assert start.start(**word) == 1, word
        out = capsys.readouterr().out
        assert 'has not answered' in out and 'Workflow(' not in out and 'Agent(' not in out, word
    assert crash.held('kitty-1') and not crash.held('kitty-9')
    assert start.start(ask=crash.refresh()['id'], pick='all') == 1 and 'Workflow(' not in capsys.readouterr().out   # an answer to questions nobody showed
    i, out = _ask(capsys)
    qs = [q for ln in out.splitlines() if ln.startswith('AskUserQuestion(') for q in json.loads(ln[16:-1])['questions']]
    labels = [o['label'] for q in qs for o in q['options']]
    assert labels[0].startswith('All') and all(2 <= len(q['options']) <= 4 and q['multiSelect'] for q in qs) and 'Agent(' not in out
    num = {lb.split(': ', 1)[1]: lb.split(':')[0] for lb in labels if ': ' in lb}
    assert sorted(map(int, num.values())) == list(range(1, 10)) and all(f'aaaa000{n}' in out for n in range(1, 8))
    record('tidy.js', 'late', {'x': 1})   # a second crash before the answer: the same record, not in what he saw
    assert crash.refresh()['id'] == i and start.start(ask=i, pick='99') == 2
    capsys.readouterr()
    assert start.start(ask=i, pick=f"{num['area 1']},{num['area 3']},{num['crash']}") == 0
    out = capsys.readouterr().out
    call, = _calls(out)
    assert [a['id'] for a in call['agents']] == ['a1', 'a3'] and call['mode'] == 'resume' and call['run'] == 'wave-2'
    assert call['agents'][1]['dependsOn'] == ['a1'] and 'Depends on a2, not in this run' in call['agents'][1]['note']   # buildy refuses an edge to an area it does not get
    assert 'launch -Done' not in out and set(start._STEPS) == set(call['resume']['a1']['skip']) and call['resume']['a3']['skip'] == []   # finished work is skipped
    assert '-Agent kitty-1' in out and 'qa-1' not in out and '1 more found since he was asked' in out
    assert wrote == [] and 'deploy' not in out.lower()
    assert any('never started' in x for x in crash.lines())   # the session died right after his answer: the picks are not lost, and not asked again
    capsys.readouterr()
    assert start.start(ask=i, max_seconds=0) == 0
    out = capsys.readouterr().out
    assert f'Rerun: bossy.py start -Ask {i}' in out and 'start -Run' not in out  # out of time: never the word that takes the rest too
    assert start.start(ask=i) == 0 and _calls(capsys.readouterr().out)[0]['run'] == 'wave-2'
    record('buildy.js', 'wave-2', call, holderPid=paths.os.getpid(), holderStart='')   # started: only the areas not picked stay
    launch._ARGS.clear()
    left, = [s for s in launch.stopped_runs(hours=168) if s['run'] == 'wave']
    assert left['left'] == ['a2', 'a4', 'a5', 'a6', 'a7'] and not any('wave' in u['run'] for u in crash.refresh()['units'])
    capsys.readouterr()
    start.start(list_=True)
    out = capsys.readouterr().out
    assert 'bossy.py start -Run wave' in out and 'a2 state' in out and 'Workflow(' not in out
    record('buildy.js', 'wave-2', call)   # it ended: closing it leaves the areas he left out with the old run
    launch._ARGS.clear()
    launch._launch_done('', 'wave-2', paths.kit_path('launches'), lambda x: x)
    launch._ARGS.clear()
    assert [s['left'] for s in launch.stopped_runs(hours=168) if s['run'] == 'wave'] == [['a2', 'a4', 'a5', 'a6', 'a7']]


def test_a_cut_buildy_and_testy_run_go_on_by_start_alone(cut, capsys):
    from bossy.lib import crash
    i, _ = _ask(capsys)
    assert start.start(ask=i, pick='none') == 0 and 'Workflow(' not in capsys.readouterr().out
    assert crash.lines() == [] and crash.held('kitty-1')   # asked once; what he did not pick stays held until his word
    assert start.start(all_=True) == 0   # -All is the word for what was stopped, not for what he left out
    out = capsys.readouterr().out
    assert 'wave not started: cut by the crash, not picked' in out and 'Workflow(' not in out and 'Agent(' not in out
    assert start.start(run='wave') == 0
    call, = _calls(capsys.readouterr().out)
    assert len(call['agents']) == 7 and call['run'] == 'wave' and set(call['resume']['a1']['skip']) == set(start._STEPS) and call['brief'].endswith('.resume.md')
    assert start.start(run='qa-1') == 0
    assert _calls(capsys.readouterr().out)[0]['runDir'] == 'D:/qa/qa-1'
    assert start.start(run='kitty-r1') == 0 and '-Agent kitty-1' in capsys.readouterr().out and not crash.held('kitty-1')


def test_a_stop_and_a_handoff_across_a_crash(cut, capsys):
    from _kit import jsonio, stops
    from bossy.lib import crash
    f = paths.osp.join(paths.kit_path('board'), 's3.json')
    jsonio.write_state(f, {'agent': 'devy-3', 'type': 'devy', 'session': 's3', 'run': 'r3', 'status': 'left', 'beat': paths.kit_stamp(), 'handoffBrief': 'D:/h.md', 'items': 'bbbb0001 x', **DEAD})
    s = stops.add_stop('run', 'wave')   # stopped by the owner, then the power went: never in the ask
    i, out = _ask(capsys)
    assert 'aaaa000' not in out and 'bbbb0001' in out
    assert start.start(ask=i, pick='none') == 0 and crash.held('devy-3', 'r3')
    capsys.readouterr()
    assert start.start(run='r3') == 0 and 'Continue from D:/h.md' in capsys.readouterr().out
    assert start.start(run='wave') == 0
    out = capsys.readouterr().out
    assert s['id'] in out and len(_calls(out)) == 1


def test_an_area_is_one_unit_by_its_devys_name(cut, capsys):
    """A /buildy area's devy joins as devy-<area>: its handoff, checkpoint and pool slot are the area's, started once and held."""
    from _kit import jsonio
    from bossy.lib import crash, orphans
    jsonio.write_state(paths.osp.join(paths.kit_path('board'), 's4.json'), {'agent': 'devy-a3', 'type': 'devy', 'session': 's4', 'run': 'wave', 'status': 'left', 'beat': paths.kit_stamp(), 'handoffBrief': 'D:/h3.md', 'items': 'aaaa0003 x', **DEAD})
    for n, k in ((3, {'next': 'tests', 'steps': [{'step': 'code', 'evidence': 'x'}]}), (4, {'done': True})):
        jsonio.write_state(paths.checkpoint_file(f'devy-a{n}', 'wave', write=True), {'agent': f'devy-a{n}', 'run': 'wave', **k})
    i, out = _ask(capsys)
    assert 'handed over' not in out and 'aaaa0004' not in out   # area 4 is finished
    for o in ({'agent': 'devy-a3'}, {'relaunch': 'Resume (checkpoint -Agent devy-a3 -Read)'}, {'agent': 'kitty-1'}):
        assert crash.held(orphans._agent_of(o)), o
    n = next(u['n'] for u in crash.refresh()['units'] if u['agent'] == 'a3')
    assert start.start(ask=i, pick=str(n)) == 0
    out = capsys.readouterr().out
    call, = _calls(out)
    with open(call['brief'], encoding='utf-8') as fh:
        brief = fh.read()
    assert 'Agent(' not in out and "devy-a3: resume at 'tests'" in out
    assert 'a3 checkpoint: next tests; done: code x' in brief and '-Agent devy-a3 -Run wave -Read' in brief and 'read D:/h3.md first' in brief


def test_the_first_ask_keeps_its_window(cut, capsys):
    import datetime

    from _kit import clock, jsonio
    from bossy.lib import crash, util
    old = clock.stored(util.now() - datetime.timedelta(hours=99))
    jsonio.write_state(paths.osp.join(paths.kit_path('board'), 's5.json'), {'agent': 'kitty-5', 'type': 'kitty', 'session': 's5', 'run': 'kitty-r5', 'status': 'left', 'beat': old, 'crashed': old, 'subject': 'old', **DEAD})
    for _ in range(2):
        assert 'kitty-5' not in [u['agent'] for u in crash.refresh()['units']]


# ---- units: a kitty works from its work record
OWN = units.own_transcript   # desk stubs it


@pytest.fixture
def desk(kit_env, tmp_path, monkeypatch):
    """A session process (pid 1, later 2), a repo as the kitty's worktree, no network."""
    dead, me = set(), {'pid': 1}
    monkeypatch.setattr(proc, 'pid_alive', lambda pid, start=None: pid not in dead)
    monkeypatch.setattr(proc, 'holder', lambda: {'holderPid': me['pid'], 'holderStart': ''})
    monkeypatch.setattr(util, 'holder_alive', lambda r: (r.get('holderPid') not in dead) if r.get('holderPid') else None)
    monkeypatch.setattr(start, 'online', lambda: True)
    monkeypatch.setattr(checkpoint.host, 'wip_snapshot', lambda *a: '')
    monkeypatch.setattr(units, 'own_transcript', lambda *a: '')
    d = tmp_path / 'wt'
    d.mkdir()
    (d / 'a.py').write_text('one\ntwo\n', encoding='utf-8')

    def crash_():
        dead.add(me['pid'])
        me['pid'] += 1
        board.set_crashed()
    return type('Desk', (), {'wt': str(d), 'crash': staticmethod(crash_), 'dead': dead})


def repo(d):
    for a in (['init', '-q', '-b', 'kit/x'], ['config', 'user.email', 'a@example.com'], ['config', 'user.name', 'a'], ['add', '-A'], ['commit', '-qm', 'base']):
        subprocess.run(['git', '-C', d, *a], check=True)


def join(capsys, **kw):
    rc = board.board('join', **kw)
    out = capsys.readouterr().out
    m = re.search(r'SESSION (\S+)', out)
    return rc, out, m[1] if m else ''


def key_of(text):
    return re.search(r'Work unit (\S+#\d+-[0-9a-f]{8})', text)[1]


@pytest.mark.real
def test_a_cut_kitty_goes_on_from_the_unit_key_alone(desk, capsys, tmp_path):
    repo(desk.wt)
    rc, out, tok = join(capsys, type_='kitty', agent='kitty-x', run='kitty-x', subject='pilot', area='kit')
    row = work.row(tok)
    assert rc == 0 and row['unit'].startswith('kitty-x.kit#1-') and 'UNIT ' not in out   # new work: nothing to go on with
    assert board.board('check', worktree=desk.wt, session=tok) == 0
    checkpoint.checkpoint(agent='kitty-x', run='kitty-x', step='commit', evidence='abc1234', next='write the second case', dir=desk.wt)
    work.note(work.row(tok), doing='wt commit -MessageFile m2.txt')   # cut in the minutes its hook runs
    tx = tmp_path / 'agent-a1.jsonl'
    say = lambda t, *use: {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': t}, *({'type': 'tool_use', 'name': n, 'input': i} for n, i in use)]}}
    rows = [{'type': 'user', 'message': {'content': 'Build the thing. Never touch b.py.'}}, {'type': 'user', 'isMeta': True, 'message': {'content': 'skill text'}},
            say('reading', ('Read', {'file_path': f'{desk.wt}/a.py', 'offset': 5, 'limit': 10})), {'type': 'user', 'message': {'content': 'Also do c.py'}},
            say('', ('Bash', {'command': f"cd {desk.wt}; sed -n 7,9p lib/s.py; cat lib/c.py | head"})),
            say('Half of a.py is done', ('Edit', {'file_path': f'{desk.wt}/a.py'}), ('Bash', {'command': 'python t.py'}))]
    tx.write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, 'transcript': str(tx)})
    os.utime(tx, (1, 1))
    with open(osp.join(desk.wt, 'a.py'), 'a', encoding='utf-8') as fh:
        fh.write('three\n')
    desk.crash()
    o = crash.refresh()
    assert [u['agent'] for u in o['units']] == ['kitty-x'] and start.start(run='kitty-x') == 1   # asked once, nothing starts before the answer
    capsys.readouterr()
    start.start(ask=o['id'])
    start.start(ask=o['id'], pick='all')
    first = key_of(capsys.readouterr().out)
    start.start(ask=o['id'])   # the session ended before it started the agent: printed again, no second ask
    out = capsys.readouterr().out
    key = key_of(out)
    assert key != first and '-Resume' not in out and join(capsys, unit=first)[0] == 1
    rc, out, tok2 = join(capsys, unit=key, agent='kitty-other')
    assert rc == 0 and len(out) < units.CHARS + 1500 and work.row(tok)['takenOverBy'] == tok2 and desk.wt.lower() in map(str.lower, work.row(tok2)['worktrees'])
    for has in ('Never touch b.py', 'Also do c.py', 'DONE (never again) commit abc1234', 'a.py:3', 'a.py:5-14 (edited)', 'lib/s.py:7-9', 'lib/c.py', 'python t.py', 'SAID last Half of a.py is done', '+three', 'NEXT write the second case', 'UNDER WAY when it ended: wt commit -MessageFile m2.txt'):
        assert has in out, has
    assert 'skill text' not in out and crash.refresh() is None
    assert 'not the live claim' in work.note(work.row(tok), 'late') and 'was replaced' in land_train.board_session_refusal('kitty-x', tok)
    tx.write_text(f'SESSION {tok}   (pass -Session {tok} to beat', encoding='utf-8')
    assert ctx_hook.row_of(str(tx), board.board_dir()) is None and tok2 in ctx_hook.replaced_line()
    quote = tmp_path / 'agent-q.jsonl'
    quote.write_text(tx.read_text(encoding='utf-8'), encoding='utf-8')
    assert ctx_hook.row_of(str(quote), board.board_dir()) is None and not ctx_hook.replaced_line()   # another agent that only quotes the line
    assert join(capsys, unit='kitty-x.kit')[0] == 1   # its agent lives
    assert join(capsys, unit='kitty-x.kit', session=tok2)[2] == tok2   # the same agent after its context was cut
    desk.crash()   # cut again: asked again
    assert [u['agent'] for u in crash.refresh()['units']] == ['kitty-other']
    os.remove(osp.join(board.board_dir(), f'{tok2}.json'))   # the board lost the row: the record still names the work
    assert [u['agent'] for u in crash.refresh()['units'] if not u.get('gone')] == ['kitty-other']


@pytest.mark.real
def test_the_records_the_kit_writes_have_the_shape_state_md_lists(desk, capsys, kitbag, monkeypatch):
    """12-23: supervise flagged each live record: fields a unit has not used yet are not in it, and its readers take it so."""
    monkeypatch.setattr(kitbag, 'state_schemas', lambda kit=None, own=kitbag.state_schemas, src=kitbag.KIT_DIR: own(src))
    monkeypatch.setattr(kitbag, 'KIT_DIR', paths.KIT_DIR)
    bad = lambda: [x[3].split(' (')[0] for x in kitbag.state_lint() if x[1] == 'work-units']
    work.reserve_unit('new.kit')   # the least a record has
    _, _, tok = join(capsys, type_='kitty', agent='kitty-s', run='kitty-s', items=['abc12345'])
    assert bad() == [] and {u['unit'] for u in work.open_units()} == {'new.kit', 'kitty-s.kit'}
    repo(desk.wt)
    board.claim_worktree(tok, desk.wt)
    work.note(work.row(tok), 'commit', 'abc', next_='go')
    assert join(capsys, unit=units.prompt('kitty-s.kit').split()[2].rstrip('.'))[0] == 0 and bad() == []   # gone on with: each field a takeover writes
    work._save({'unit': 'odd.kit', 'claims': {}, 'plase': {}})
    jsonio.write_state(work.unit_file('cut.kit'), {'unit': 'cut.kit'})
    assert sorted(x[:16] for x in bad()) == ['drift: key(s) pl', 'missing claims']


def test_words_and_messages_the_ended_agent_got_reach_the_next_one(desk, capsys, tmp_path):
    join(capsys, type_='kitty', agent='kitty-w', run='kitty-w', items=['abc12345'])
    board.board('msg', from_='coordinator', to='kitty-w', text='Drop item 2, do item 9.')
    board.board('inbox', agent='kitty-w')   # read by the agent that is cut now
    capsys.readouterr()
    assert start.start(task='abc12345') == 0 and 'kitty-w still runs' in capsys.readouterr().out
    start.start(task='abc12345', takeover='kitty-w')   # the coordinator ended it: one call
    key = key_of(capsys.readouterr().out)
    _, out, two = join(capsys, unit=key)
    assert 'TOLD last, newer than the order: coordinator: Drop item 2, do item 9.' in out
    tx = tmp_path / 'agent-two.jsonl'
    tx.write_text(json.dumps({'type': 'user', 'message': {'content': units.prompt('kitty-w.kit') + ' Item 9 only in a.py.'}}), encoding='utf-8')
    util.update_entry(osp.join(board.board_dir(), f'{two}.json'), lambda x: {**x, 'transcript': str(tx)})
    board.board('msg', from_='coordinator', to='kitty-w', text='And b.py.')   # nobody has read it
    capsys.readouterr()
    start.start(task='abc12345', takeover='kitty-w')
    _, out, _ = join(capsys, unit=key_of(capsys.readouterr().out), agent='kitty-v')   # another id: the hook would never give it that one
    start.start(task='abc12345', takeover='kitty-v')
    assert 'And b.py.' in join(capsys, unit=key_of(capsys.readouterr().out))[1]   # and the one after it
    assert 'TOLD Item 9 only in a.py.' in out and 'order: coordinator: And b.py.' in out and out.count('Drop item 2') == 1 and 'ORDER' not in out


def test_no_word_of_the_coordinator_is_lost_or_told_twice(desk, capsys, tmp_path, monkeypatch):
    from bossy.lib import supervise_report as sr
    go = lambda agent: join(capsys, unit=key_of(units.prompt('kitty-m.kit')), agent=agent)

    def msg(to, text, sec):
        os.makedirs(osp.dirname(sr.inbox_file(to)), exist_ok=True)
        with open(sr.inbox_file(to), 'a', encoding='utf-8') as h:
            h.write(json.dumps({'at': f'2026-12-24T10:00:{sec:02d}.000Z', 'from': 'coordinator', 'to': to, 'kind': 'note', 'text': text, 'read': False}) + '\n')

    def said(tok, *rows):
        tx = tmp_path / f'agent-{tok}.jsonl'
        tx.write_text('\n'.join(json.dumps({'type': 'user', 'timestamp': '2026-12-24T11:00:00.000Z', 'message': {'content': t}}) for t in rows), encoding='utf-8')
        if tok != 'own':
            util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, 'transcript': str(tx)})
        return str(tx)
    tok = join(capsys, type_='kitty', agent='kitty-m', run='kitty-m', items=['abc12345'])[2]
    old = said(tok, 'Build it. ' + 'x' * 4000 + ' NEVER PUSH', 'No, keep item 2.')
    msg('kitty-m', 'Drop item 2.', 1)
    _, out, tok = go('kitty-v')
    assert 'the order: No, keep item 2.' in out and f'the first message of {old})' in out   # the newest word last, whoever said it
    msg('kitty-v', 'M2 for v.', 2)
    msg('kitty-m', 'M3 for m. ' + 'y' * 1600, 3)
    _, out, tok = go('kitty-v')   # M2 is unread and its own: the hook gives it
    assert 'M2 for v.' not in out and '(cut: whole in' in out and 'M2 for v.' in ' '.join(ctx_hook.inbox_lines(work.row(tok), board.board_dir()))
    said(tok, 'Only a.py.\n' + units.prompt('kitty-m.kit'))
    _, out, tok = go('kitty-m')
    assert all(x in out for x in ('M2 for v.', 'Only a.py.', '(older ones) not shown')) and not ctx_hook.inbox_lines(work.row(tok), board.board_dir())   # M3 is told once
    monkeypatch.setattr(units, 'own_transcript', lambda *a: said('own', units.prompt('kitty-m.kit')))
    join(capsys, type_='kitty', agent='kitty-m', run='kitty-m', resume=True)
    assert work.read('kitty-m.kit')['order'].startswith('Build it.')   # its start line is no order
    monkeypatch.setattr(units, 'own_transcript', lambda *a: said('own', 'A new order.'))
    join(capsys, type_='kitty', agent='kitty-m', run='kitty-m', resume=True)
    rec = work.read('kitty-m.kit')
    assert rec['order'] == 'A new order.' and rec['told'][-1].startswith('(order before) Build it.') and 'last, newer' not in '\n'.join(units.place_lines(rec, 'kitty-m.kit'))


def test_a_takeover_names_its_agent_and_a_late_commit_leaves_its_key_good(desk, capsys):
    tok = join(capsys, type_='kitty', agent='kitty-a', run='r1', items=['abc12345'])[2]
    join(capsys, type_='kitty', agent='kitty-b', run='r1', items=['def67890'])
    row = work.row(tok)
    work.note(row, doing='wt commit')
    start.start(run='r1', takeover='kitty-a')
    out = capsys.readouterr().out
    assert out.count('Work unit') == 1 and 'kitty-b still runs' in out
    assert work.note(row, 'commit', 'abc', revive=False, doing='')   # its hook ends after the agent was
    work.note_kit(row['unit'], 'commit', 'abc')
    rc, out, tok = join(capsys, unit=key_of(out))
    assert rc == 0 and 'DONE (never again) commit abc' in out
    work.note(work.row(tok), doing='wt commit B')   # killed, the agent went on
    work.note(work.row(tok), 'tests', 'abc')
    assert 'doing' not in work.read(row['unit'])['now']


def test_a_new_session_goes_on_by_the_key_alone(desk, capsys, monkeypatch):
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'session-old')
    _, _, tok = join(capsys, type_='kitty', agent='kitty-q', run='kitty-q', items=['abc12345'])
    board.claim_worktree(tok, desk.wt)
    work.note(work.row(tok), 'commit', 'abc1', next_='the second case')
    start.start(task='abc12345', takeover='kitty-q')
    key = key_of(capsys.readouterr().out)
    desk.crash()   # the old session's process is gone, days pass, nobody asked or answered
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'session-new')
    rc, out, two = join(capsys, unit=key, agent='kitty-other')
    c = work.read('kitty-q.kit')['claims']['work']
    assert rc == 0 and (c['session'], c['name'], c['pid'], c['state']) == ('session-new', 'kitty-other', 2, 'live')
    assert desk.wt.lower() in out.lower() and 'DONE (never again) commit abc1' in out and 'NEXT the second case' in out
    assert work.note(work.row(two), 'tests', 'abc2') == '' and 'not the live claim' in work.note(work.row(tok), 'late')
    assert join(capsys, unit=key, agent='kitty-late')[0] == 1   # the line pasted a second time: refused, nothing taken
    assert work.read('kitty-q.kit')['claims']['work']['agent'] == two


def test_a_quiet_unit_is_cut_and_offered_never_closed(desk, capsys):
    """12-24: 30 quiet minutes with all run mates gone closed an open unit as done, and no start offered it again."""
    from bossy.lib import outcomes, supervise
    tok = {}

    def quiet(name, hours):   # its last sign of life, then a sweep
        at = (util.now() - datetime.timedelta(hours=hours)).isoformat()
        util.update_entry(osp.join(board.board_dir(), f'{tok[name]}.json'), lambda x: {**x, 'joined': at, 'beat': at, 'transcript': ''})
        sw = supervise.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server')
        sw.done_labels = [f'dev:{name}']   # a workflow step of its name has a result
        supervise.sec_board(sw)
        return work.row(tok[name]), work.read(f'{name}.kit')
    asked = lambda: [u['agent'] for u in (crash.refresh() or {'units': []})['units'] if not u.get('gone')]
    for name, item in (('mate', ''), ('kitty-q', 'abc12345'), ('kitty-n', 'abc12346'), ('kitty-f', 'abc12347')):
        tok[name] = join(capsys, type_='kitty', agent=name, run='r1', items=[item] if item else [])[2]
        work.note(work.row(tok[name]), 'commit', 'abc', next_='the second case')
    util.update_entry(osp.join(board.board_dir(), f"{tok['mate']}.json"), lambda x: {**x, 'joined': '2026-01-01T00:00:00Z'})
    for name in ('mate', 'kitty-n', 'kitty-f'):   # every run mate gone; only an agent's own leave closes its unit
        board.board('leave', session=tok[name])
    assert work.read('mate.kit')['done'] and asked() == []
    row, rec = quiet('kitty-q', 31 / 60)
    assert row['status'] == 'working' and not row.get('finished') and not rec.get('done') and supervise.mark_left(row, 'finished') is False
    capsys.readouterr()
    assert start.start(task='abc12345') == 0 and 'Work unit kitty-q.kit#' in capsys.readouterr().out
    row, rec = quiet('kitty-q', 24)   # a night with no sweep between
    assert row['status'] == 'left' and row['crashed'] and not rec.get('done') and asked() == ['kitty-q']
    tok['kitty-n'] = join(capsys, type_='kitty', agent='kitty-n', run='r1', items=['abc12346'])[2]
    tok['kitty-f'] = join(capsys, type_='kitty', agent='kitty-f', run='r1', items=['abc12347'])[2]
    util.update_entry(osp.join(board.board_dir(), f"{tok['kitty-f']}.json"), lambda x: {**x, 'beat': '2026-01-01T00:00:00Z'})
    assert board.board('leave', agent='kitty-f', force=True) == 0 and not work.read('kitty-f.kit').get('done')   # forced by another: cut
    assert outcomes.leave_miss('', 'kitty-f', '', True, board.rows(), 30)['code'] == 0 and not work.read('kitty-f.kit').get('done')
    util.update_entry(osp.join(board.board_dir(), f"{tok['kitty-q']}.json"), lambda x: {**x, 'finished': x['crashed']})   # an old sweep's mark: its agent worked on
    board.board('beat', session=tok['kitty-q'])
    assert quiet('kitty-q', 3)[0]['crashed'] and 'kitty-q' in asked()
    tok['kitty-l'] = join(capsys, type_='kitty', agent='kitty-l', run='r1', items=['abc12348'])[2]
    board.claim_worktree(tok['kitty-l'], desk.wt)
    work.note_kit('kitty-l.kit', 'LANDED', 'abc')
    work.note(work.row(tok['kitty-l']), 'done', next_='none')
    assert not quiet('kitty-l', 3)[1].get('done')   # landed, its worktree is there: more may come
    util.update_entry(osp.join(board.board_dir(), f"{tok['kitty-l']}.json"), lambda x: {**x, 'status': 'working', 'worktrees': []})
    work.note(work.row(tok['kitty-l']), gone=desk.wt)
    row, rec = quiet('kitty-l', 3)
    assert row['finished'] and rec['done'] and 'kitty-l' not in asked()   # only its leave was missing
    desk.crash()   # the session is gone, a new one asks
    board.set_crashed()
    assert sorted(asked()) == ['kitty-f', 'kitty-n', 'kitty-q'] and not work.read('kitty-n.kit').get('done')


def sweep_after(tok, hours):
    """The row's last sign of life was so long ago, then a sweep -> the row."""
    from bossy.lib import supervise
    at = (util.now() - datetime.timedelta(hours=hours)).isoformat()
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, 'joined': at, 'beat': at, 'transcript': ''})
    supervise.sec_board(supervise.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server'))
    return work.row(tok)


def asked():
    return [u['agent'] for u in (crash.refresh() or {'units': []})['units'] if not u.get('gone')]


def test_a_landing_closes_a_unit_only_after_its_agent_said_done(desk, capsys):
    """12-24: a landed first part closed the unit: an unlanded second branch and an order with more parts were lost."""
    def landed(name, item, *after):
        tok = join(capsys, type_='kitty', agent=name, run=name, items=[item])[2]
        work.note_kit(f'{name}.kit', 'LANDED', 'aaa', 'kit/one', 'what your ORDER still has open')
        for part, nxt in (('worktree removed', ''), *after):
            work.note(work.row(tok), part, 'x', next_=nxt)
        return sweep_after(tok, 3), work.read(f'{name}.kit')
    row, rec = landed('kitty-two', 'abc12341', ('commit', 'land kit/two'), ('worktree removed', ''))
    assert row['crashed'] and not rec.get('done')
    row, rec = landed('kitty-more', 'abc12342')   # nothing after the landing: its order may have more
    assert row['crashed'] and not rec.get('done') and asked() == ['kitty-two', 'kitty-more']
    row, rec = landed('kitty-old', 'abc12343', ('done', 'none'), ('commit', ''), ('worktree removed', ''))   # done was said before new work
    assert row['crashed'] and not rec.get('done')
    row, rec = landed('kitty-done', 'abc12344', ('done', 'none'))
    assert row['finished'] and rec['done'] and 'kitty-done' not in asked()


@pytest.mark.parametrize('route', ['sweep', 'health', 'handoff'])
def test_cut_work_is_offered_by_no_route_before_the_ask(desk, capsys, monkeypatch, route):
    from bossy.lib import supervise, usage
    tok = join(capsys, type_='kitty', agent='kitty-k', run='kitty-k', items=['abc12345'])[2]
    rec = {'name': 'k-wt', 'kind': 'kit worktree', 'agent': 'kitty-k', 'branch': 'kit/k', 'done': '2 uncommitted', 'since': paths.kit_stamp(), 'idleMin': 130, 'file': 'x', 'relaunch': 'START IT'}
    monkeypatch.setattr(orphans, 'orphan_records', lambda *a: [rec])
    monkeypatch.setattr(orphans, 'unowned', lambda r, *a: r)
    if route == 'handoff':
        board.board('leave', session=tok, handoff='D:/k.md')
    sweep_after(tok, 3)
    desk.crash()
    sw = supervise.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server')
    assert not crash._asks()   # nobody was asked yet
    if route == 'sweep':
        said = orphans.supervise_flags_orphans(auto_fix=True, sw=sw)
        assert [f['level'] for f in said] == ['WATCH'] and 'only his word starts it' in said[0]['action']
    elif route == 'health':
        assert orphans.health_lines_orphans() is None
    else:
        monkeypatch.setattr(usage, 'handoffs', lambda *a, **k: [work.row(tok)])
        sw.active = []
        supervise.sec_handoffs(sw)
        assert not [f for f in sw.flags if f.get('kind') == 'HANDOFF']
    assert asked() == ['kitty-k']


@pytest.mark.real
@pytest.mark.parametrize('ok', [True, False])
@pytest.mark.parametrize('cut', ['checks', 'hook'])
def test_a_commit_of_the_ended_agent_leaves_the_next_key_good(desk, capsys, monkeypatch, ok, cut):
    """The takeover comes while the old `wt commit` runs: in its checks, or in its hook, which then passes or fails."""
    from crafty.lib import wt
    repo(desk.wt)
    tok = join(capsys, type_='kitty', agent='kitty-c', run='kitty-c', items=['abc12345'])[2]
    board.claim_worktree(tok, desk.wt)
    if not ok:
        hook = osp.join(desk.wt, '.git', 'hooks', 'pre-commit')
        with open(hook, 'w', encoding='utf-8', newline='') as h:
            h.write('#!/bin/sh\nexit 1\n')
        os.chmod(hook, 0o755)
    with open(osp.join(desk.wt, 'a.py'), 'a', encoding='utf-8') as h:
        h.write('three\n')
    key, git, caller = [], wt.git, work.caller

    def takeover(on, value):
        if on == cut and not key:
            capsys.readouterr()
            start.start(task='abc12345', takeover='kitty-c')
            key.append(key_of(capsys.readouterr().out))
        return value
    monkeypatch.setattr(wt, 'git', lambda d, *a, **k: takeover('hook' if 'commit' in a and '-m' in a else '', None) or git(d, *a, **k))
    monkeypatch.setattr(work, 'caller', lambda *a, **k: takeover('checks', caller(*a, **k)))
    try:
        rc = wt.wt('commit', dir=desk.wt, message='fix: the third line')
    except SystemExit as e:
        rc = e.code
    assert bool(rc) is not ok
    rc, out, _ = join(capsys, unit=key[0])
    assert rc == 0 and ('DONE (never again) commit' in out) is ok, out


def test_a_land_board_of_the_ended_agent_leaves_the_next_key_good(desk, capsys, monkeypatch):
    tok = join(capsys, type_='kitty', agent='kitty-e', run='kitty-e', items=['abc12345'])[2]
    for k, v in {'_git': lambda *a, **k: ('', []), '_git1': lambda *a, **k: 'abc1234', 'lander_red': lambda *a: ([], []), 'land_wait_line': lambda b: '',
                 'update_land': lambda *a: [], 'ensure_conductor': lambda: '', 'train_state': lambda put=None: put({}) if put else {}}.items():
        monkeypatch.setattr(land_train, k, v)
    start.start(task='abc12345', takeover='kitty-e')   # the old call is still in its checks
    key = key_of(capsys.readouterr().out)
    assert land_train.land_board('kitty-e', tok, desk.wt, 'kit/e', [], False) == 0
    rc, out, _ = join(capsys, unit=key)
    assert rc == 0 and 'DONE (never again) land board abc1234 kit/e' in out


def test_recover_and_a_run_end_leave_an_open_unit_cut_or_working(desk, capsys, kitbag, tmp_path, monkeypatch):
    from bossy.lib import outcomes
    admin = kitbag.plugin('admin')
    tok = join(capsys, type_='kitty', agent='kitty-r', run='r1', items=['abc12345'])[2]
    f = osp.join(board.board_dir(), f'{tok}.json')
    old = lambda: util.update_entry(f, lambda x: {**x, 'joined': '2026-01-01T00:00:00+00:00', 'beat': '2026-01-01T00:00:00+00:00', 'transcript': ''})
    old()
    lf = tmp_path / 'launch.json'
    lf.write_text('{"run": "r1"}', encoding='utf-8')
    outcomes.close_run_rows([str(lf)])
    assert work.row(tok)['status'] == 'working' and not work.read('kitty-r.kit').get('done')
    monkeypatch.setattr(admin, 'kit_path', lambda n, kit=None, **k: paths.kit_path(n, **k))
    admin.cmd_recover(str(tmp_path), True)
    row = work.row(tok)
    assert row['status'] == 'left' and row['crashed'] and not row.get('finished') and not work.read('kitty-r.kit').get('done') and asked() == ['kitty-r']


def test_a_finished_unit_of_a_dead_session_is_closed_not_asked_about(desk, capsys):
    toks = {}
    for i, name in enumerate(('kitty-one', 'kitty-gone', 'kitty-rec')):
        toks[name] = join(capsys, type_='kitty', agent=name, run=name, items=[f'abc1235{i}'])[2]
        work.note_kit(f'{name}.kit', 'LANDED', 'aaa')
        work.note(work.row(toks[name]), 'done', next_='none')
    f = osp.join(board.board_dir(), f"{toks['kitty-rec']}.json")
    util.update_entry(f, lambda x: {**x, 'status': 'left', 'crashed': paths.kit_stamp()})   # as audit recover leaves it
    util.update_entry(osp.join(board.board_dir(), f"{toks['kitty-gone']}.json"), lambda x: {**x, 'beat': '2026-01-01T00:00:00Z'})
    board.board('leave', agent='kitty-gone', force=True)
    assert work.read('kitty-gone.kit')['done']
    desk.crash()
    assert work.read('kitty-rec.kit')['done'] and work.row(toks['kitty-rec'])['finished']   # whichever route marked it
    assert asked() == [] and work.read('kitty-one.kit')['done'] and work.row(toks['kitty-one'])['finished']


def test_a_cut_inside_the_join_keeps_the_words_of_the_agent_before(desk, capsys, tmp_path, monkeypatch):
    tok = join(capsys, type_='kitty', agent='kitty-h', run='kitty-h', items=['abc12345'])[2]
    tx = tmp_path / 'agent-h.jsonl'
    tx.write_text('\n'.join(json.dumps({'type': 'user', 'timestamp': f'2026-12-24T01:00:0{i}.000Z', 'message': {'content': t}}) for i, t in enumerate(('Build it.', 'NEVER push.'))), encoding='utf-8')
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, 'transcript': str(tx)})
    real, cuts = units.digest, [1, 1]

    def dies(t):
        if cuts:
            cuts.pop()
            raise KeyboardInterrupt
        return real(t)
    monkeypatch.setattr(units, 'digest', dies)
    for _ in (1, 2):   # cut twice while it reads the old transcript
        with pytest.raises(KeyboardInterrupt):
            join(capsys, unit=key_of(units.prompt('kitty-h.kit')))
    capsys.readouterr()
    _, out, tok = join(capsys, unit=key_of(units.prompt('kitty-h.kit')))
    assert 'Build it.' in out and 'NEVER push.' in out and 'from' not in work.read('kitty-h.kit')
    board.board('leave', session=tok)   # finished: its words are not the next work's
    out = join(capsys, type_='kitty', agent='kitty-h', run='kitty-h')[1]
    assert 'Build it.' not in out and not work.read('kitty-h.kit').get('told')


def test_a_joiner_cut_inside_its_join_keeps_its_own_order_too(desk, capsys, tmp_path, monkeypatch):
    """A new kitty, then the heir of a handoff, both cut inside the take: the next agent has their orders, and the owner is asked once per work."""
    def said(name, text):
        f = tmp_path / f'agent-{name}.jsonl'
        f.write_text(json.dumps({'type': 'user', 'message': {'content': text}}), encoding='utf-8')
        return str(f)
    tx = {'kitty-one': said('one', 'Only docs.'), 'kitty-two': said('two', 'NEVER push.')}
    monkeypatch.setattr('bossy.lib.supervise_report.find_transcript', lambda t, *a, **k: next((f for n, f in tx.items() if n in t), ''))

    def dies(*a):
        raise KeyboardInterrupt

    def cut_join(**kw):
        with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
            m.setattr(units, 'own_transcript', dies)
            join(capsys, type_='kitty', area='kit', **kw)
        capsys.readouterr()
    cut_join(agent='kitty-one', run='r1', items=['abc12345'])   # nobody was before it
    out, tok = join(capsys, unit=key_of(units.prompt('kitty-one.kit')))[1:]
    assert 'ORDER Only docs.' in out
    board.board('leave', session=tok, handoff='D:/one.md')
    cut_join(agent='kitty-two', run='r1', items=['abc12346'])
    desk.crash()
    assert len(asked()) == 1
    cut_join(unit=key_of(units.prompt('kitty-one.kit')), agent='kitty-three')   # and the one after it
    out = join(capsys, unit=key_of(units.prompt('kitty-one.kit')))[1]
    assert 'Only docs.' in out and 'kitty-two was told: NEVER push.' in out


def test_an_adopted_handoff_is_closed_and_brings_all_it_had(desk, capsys, tmp_path):
    """Its start line died with the session, a message came while nobody had it, its worktree is another one."""
    d, e = tmp_path / 'd-.claude', tmp_path / 'e-.claude'
    a = join(capsys, type_='kitty', agent='kitty-a', run='r1', items=['abc12345'])[2]
    for w in (d, e):
        w.mkdir()
        board.claim_worktree(a, str(w))
    board.board('leave', session=a, handoff='D:/a.md')
    units.prompt('kitty-a.kit')
    board.board('msg', from_='coordinator', to='kitty-a', text='NEVER touch c.py')
    desk.crash()
    b = join(capsys, type_='kitty', agent='kitty-b', run='r2')[2]
    board.claim_worktree(b, str(d))
    rec = work.read('kitty-b.kit')
    assert work.read('kitty-a.kit')['done'] and board.norm(rec['place']['worktree']) == board.norm(d) and rec['tasks'] == ['abc12345']
    assert 'NEVER touch c.py' in str(rec['told']) and [board.norm(w) for w in work.row(b)['worktrees']] == [board.norm(d), board.norm(e)]


def test_a_key_takes_only_the_work_it_names(desk, capsys):
    """The start line of one unit is no answer for a handoff of the same run and area."""
    join(capsys, type_='kitty', agent='kitty-x', run='r1', items=['abc12345'], area='kit')
    tok = join(capsys, type_='kitty', agent='kitty-a', run='r1', items=['abc12346'], area='kit')[2]
    board.board('leave', session=tok, handoff='D:/a.md')
    assert join(capsys, unit=key_of(units.prompt('kitty-x.kit')))[0] == 0
    assert [h['agent'] for h in board.handoffs()] == ['kitty-a'] and not work.read('kitty-a.kit').get('done')


def test_messages_stay_while_the_unit_is_open_and_follow_its_agent(desk, capsys):
    from bossy.lib import supervise_report as sr
    old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=26)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    tok = join(capsys, type_='kitty', agent='kitty-i', run='kitty-i', items=['abc12345'])[2]
    for a in ('kitty-i', 'devy-x'):   # devy-x: no open unit names it
        os.makedirs(osp.dirname(sr.inbox_file(a)), exist_ok=True)
        with open(sr.inbox_file(a), 'w', encoding='utf-8') as h:
            h.write(json.dumps({'at': old, 'from': 'coordinator', 'to': a, 'kind': 'note', 'text': 'NEVER touch b.py', 'read': True}) + '\n')
        board.board('msg', from_='coordinator', to=a, text='and do c.py')
        board.board('inbox', agent=a)
    assert 'NEVER touch' not in jsonio.read_text(sr.inbox_file('devy-x'))
    _, out, two = join(capsys, unit=key_of(units.prompt('kitty-i.kit')), agent='kitty-j')
    assert 'NEVER touch b.py' in out and 'and do c.py' in out
    _, _, three = join(capsys, unit=key_of(units.prompt('kitty-i.kit')), agent='kitty-k')
    assert work.row(tok)['takenOverBy'] == two and sr.msg_target('kitty-i') == 'kitty-k'   # through both takeovers
    board.board('leave', session=three)
    assert sr.msg_target('kitty-i') == 'kitty-i'


def test_every_beat_form_clears_the_end_mark_and_no_leave_by_another_closes_a_unit(desk, capsys):
    tok = join(capsys, type_='kitty', agent='kitty-b', run='kitty-b', items=['abc12345'])[2]
    f = osp.join(board.board_dir(), f'{tok}.json')
    util.update_entry(f, lambda x: {**x, 'status': 'left', 'finished': paths.kit_stamp()})
    board.board('beat', session=tok, status='building')
    assert work.row(tok)['status'] == 'building' and not work.row(tok).get('finished')
    sweep_after(tok, 3)
    assert asked() == ['kitty-b']
    assert board.board('leave', agent='kitty-b') == 0 and not work.read('kitty-b.kit').get('done') and asked() == ['kitty-b']   # anyone tidying up
    two = join(capsys, type_='kitty', agent='kitty-c', run='kitty-c', items=['abc12346'])[2]
    util.update_entry(osp.join(board.board_dir(), f'{two}.json'), lambda x: {**x, 'beat': (util.now() - datetime.timedelta(hours=3)).isoformat()})
    board.board('leave', session=two, force=True)   # the coordinator, by the row's token
    assert not work.read('kitty-c.kit').get('done') and work.row(two)['crashed'] and asked() == ['kitty-b', 'kitty-c']
    board.board('beat', session=two)
    board.board('leave', session=two, force=True)   # its own, right after a beat
    assert work.read('kitty-c.kit')['done']


@pytest.mark.real
def test_a_verb_finds_its_unit_by_session_then_name_then_worktree(desk, capsys):
    """12-24: a successor under another id committed with the name of its order: neither the commit nor its checkpoint reached the record."""
    from crafty.lib import wt
    repo(desk.wt)
    old = join(capsys, type_='kitty', agent='kitty-p', run='kitty-p', items=['abc12345'])[2]
    board.claim_worktree(old, desk.wt)
    two = join(capsys, unit=key_of(units.prompt('kitty-p.kit')), agent='kitty-n')[2]
    join(capsys, type_='devy', agent='devy-z', run='run-z')
    who = lambda **k: work.caller(**k).get('session', '')
    assert who(session=two, agent='kitty-p') == two and who(agent='kitty-p', run='kitty-p') == two and who(agent='name-of-the-order', dir=desk.wt) == two
    assert who(session=old, agent='kitty-n', dir=desk.wt) == '' and who(agent='devy-z', dir=desk.wt) == ''   # a replaced agent, one with its own row: never the successor's record
    checkpoint.checkpoint(agent='kitty-p', run='kitty-p', step='4c', evidence='abc')
    checkpoint.checkpoint(agent='kitty-n', step='5', evidence='x', dir=desk.wt)   # its own, the run left out
    checkpoint.checkpoint(agent='devy-z', step='review', evidence='x', dir=desk.wt)   # no -Run: its live row has another one
    checkpoint.checkpoint(agent='steppy-1', run='kitty-p', step='done', dir=desk.wt)   # a step without a row, in the tree
    for i, kw in enumerate(({'agent': 'kitty-p', 'session': two}, {'agent': 'devy-z'})):
        with open(osp.join(desk.wt, 'a.py'), 'a', encoding='utf-8') as h:
            h.write(f'{i}\n')
        capsys.readouterr()
        assert wt.wt('commit', dir=desk.wt, message=f'fix: line {i}', **kw) == 0
        assert ('not in the work record' in capsys.readouterr().out) is bool(i)
    assert [x['part'] for x in work.read('kitty-p.kit')['parts']] == ['4c', '5', 'commit']


def test_a_finished_unit_is_closed_and_its_id_starts_empty(desk, capsys):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-y', run='kitty-y')
    work.note(work.row(tok), 'commit', 'abc')
    assert board.board('leave', session=tok, force=True) == 0 and work.read('kitty-y.kit')['done']
    desk.crash()
    assert crash.refresh() is None and 'is finished' in join(capsys, unit='kitty-y.kit')[1]
    _, out, tok = join(capsys, type_='kitty', agent='kitty-y', run='kitty-y')
    rec = work.read('kitty-y.kit')
    assert 'UNIT ' not in out and not rec.get('parts') and not rec.get('done')
    board.board('leave', session=tok, handoff='D:/h.md')
    assert not work.read('kitty-y.kit').get('done') and 'NEXT read the handoff D:/h.md' in join(capsys, unit='kitty-y.kit')[1]   # handed over: open, free


def test_a_quiet_agent_keeps_its_unit_until_another_joins(desk, capsys):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-z', run='kitty-z')
    key = work.parse_key(units.prompt('kitty-z.kit').split()[2].rstrip('.'))
    assert work.note(work.row(tok), 'tests', 'abc') == '' and work.read('kitty-z.kit')['claims']['work']['state'] == 'live'   # it works: the printed key is void
    assert join(capsys, unit=f'{key[0]}#{key[2]}-{key[3]}')[0] == 1
    board.claim_worktree(tok, desk.wt)
    assert orphans._full(work.read('kitty-z.kit')['place']['worktree']) == orphans._full(desk.wt)


def test_a_step_the_record_missed_and_a_second_tree_lose_nothing(desk, capsys, tmp_path):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-m', run='kitty-m')
    board.claim_worktree(tok, desk.wt)
    two = tmp_path / 'two'
    two.mkdir()
    board.claim_worktree(tok, str(two))
    work.note(work.row(tok), 'worktree removed', str(two), gone=str(two))
    assert work.read('kitty-m.kit')['place']['worktree'] == board.full(desk.wt)
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, 'status': 'left', 'crashed': paths.kit_stamp()})   # the sweep took a quiet agent for dead; it works on
    checkpoint.checkpoint(agent='kitty-m', run='kitty-m', step='commit', evidence='aaa', next='b')
    assert work.read('kitty-m.kit')['parts'][-1]['proof'] == 'aaa'
    key = work.row(tok)['unit']
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {k: v for k, v in x.items() if k != 'unit'})
    checkpoint.checkpoint(agent='kitty-m', run='kitty-m', step='review', evidence='bbb', next='land it')   # a step only the checkpoint has
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, 'unit': key})
    desk.crash()
    out = join(capsys, unit='kitty-m.kit')[1]
    assert 'UNIT kitty-m.kit' in out and "CHECKPOINT: start at step 'land it'" in out


def test_two_worktrees_and_a_landed_step_after_a_missed_one(desk, capsys, tmp_path):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-t', run='kitty-t')
    one, two = tmp_path / 'one', tmp_path / 'two'
    for d in (one, two):
        d.mkdir()
        board.claim_worktree(tok, str(d))
    f = osp.join(board.board_dir(), f'{tok}.json')
    key = work.row(tok)['unit']
    util.update_entry(f, lambda x: {**x, 'unit': ''})
    checkpoint.checkpoint(agent='kitty-t', run='kitty-t', step='review', evidence='bbb', next='land it')
    util.update_entry(f, lambda x: {**x, 'unit': key})
    work.note_kit(key, 'LANDED', 'fff', next_='the next item')
    desk.crash()
    _, out, tok = join(capsys, unit='kitty-t.kit')
    assert f'ALSO yours: {board.full(str(two))}' in out and len(work.row(tok)['worktrees']) == 2 and 'NEXT the next item' in out and 'CHECKPOINT' not in out   # what landed later is newer
    one.rmdir()
    work.note(work.row(tok), 'worktree removed', str(one), gone=str(one))
    assert work.read('kitty-t.kit')['place']['worktree'] == board.full(str(two))   # the first tree goes: the other is the place


def test_a_kitty_from_before_the_record_brings_its_steps_along(desk, capsys, monkeypatch):
    monkeypatch.setattr(work, 'TYPES', ())
    join(capsys, type_='kitty', agent='kitty-p', run='kitty-p')
    for step, sha in (('item1', 'aaa1'), ('item2', 'aaa2')):
        checkpoint.checkpoint(agent='kitty-p', run='kitty-p', step=step, evidence=sha, next='item 3')
    desk.crash()
    monkeypatch.setattr(work, 'TYPES', ('kitty',))
    _, out, tok = join(capsys, type_='kitty', agent='kitty-p', run='kitty-p', resume=True)
    assert "CHECKPOINT: start at step 'item 3'" in out
    work.note(work.row(tok), 'commit', 'aaa3')   # newer than each checkpoint step
    desk.crash()
    out = join(capsys, unit='kitty-p.kit')[1]
    assert all(x in out for x in ('item1 aaa1', 'item2 aaa2', 'commit aaa3', 'NEXT item 3'))


def test_one_unreadable_record_keeps_no_handoff_back(desk, capsys):
    for n in ('kitty-h1', 'kitty-h2'):
        _, _, tok = join(capsys, type_='kitty', agent=n, run=n)
        board.board('leave', session=tok, handoff=f'D:/{n}.md')
    with open(work.unit_file('bad.kit'), 'w', encoding='utf-8') as fh:
        fh.write('{')
    capsys.readouterr()
    assert crash.start_units([{'kind': 'handoff', 'agent': n, 'run': n, 'what': n} for n in ('kitty-h1', 'kitty-h2')]) == 0
    out = capsys.readouterr().out
    assert 'NOT STARTED kitty-h1' in out and 'NOT STARTED kitty-h2' in out


def test_a_handoff_goes_on_in_its_unit_under_another_id_and_a_number_its_own_unit(desk, capsys):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-a', run='r1', items=['abc12345'], area='kit')
    work.note(work.row(tok), 'commit', 'aaa')
    board.board('leave', session=tok, handoff='D:/a.md')
    _, out, new = join(capsys, type_='kitty', agent='kitty-b', run='r1', items=['def67890'], area='kit')
    rec = work.read('kitty-a.kit')
    assert work.row(new)['unit'].startswith('kitty-a.kit#2-') and not rec.get('done') and not work.read('kitty-b.kit') and work.row(tok)['continuedBy'] == new
    assert all(x in out for x in ('commit aaa', 'read its resume brief D:/a.md', 'NEXT read the handoff D:/a.md')) and set(rec['tasks']) == {'abc12345', 'def67890'} and work.row(new)['items'] == 'abc12345,def67890'
    assert not work.note(work.row(new), 'commit', 'bbb')
    desk.crash()   # cut: the new id finds the unit it went on with
    _, out, again = join(capsys, type_='kitty', agent='kitty-b', run='r1', area='kit')
    assert work.row(again)['unit'].startswith('kitty-a.kit#') and 'commit aaa' in out and 'commit bbb' in out
    board.board('leave', session=again, handoff='D:/b.md')
    units.prompt('kitty-a.kit')   # a start line for it is out: another joiner leaves it alone
    _, _, third = join(capsys, type_='kitty', agent='kitty-c', run='r1', area='kit')
    assert not str(work.row(third).get('unit') or '').startswith('kitty-a.kit#') and not work.read('kitty-a.kit').get('done')
    assert not work.row(again).get('continuedBy') and [h['agent'] for h in board.handoffs()] == ['kitty-b']   # still open for its own successor
    desk.crash()   # the start line died with its session: nobody is on the way
    assert not board.awaited(work.row(again)) and [h['agent'] for h in board.handoffs()] == ['kitty-b'] and 'kitty-b' in asked()   # the third agent is no successor
    _, out, new = join(capsys, type_='kitty', agent='kitty-d', run='r1', items=['aaa11111'], area='kit')
    assert work.row(new)['unit'].startswith('kitty-a.kit#') and 'commit aaa' in out
    _, _, first = join(capsys, type_='kitty', agent='kitty-n', run='run-a')
    work.note(work.row(first), 'commit', 'a')
    desk.crash()
    _, _, second = join(capsys, type_='kitty', agent='kitty-n', run='run-b')
    work.note(work.row(second), 'commit', 'b')
    work.end(work.row(first), done=True)
    desk.crash()
    _, out, again = join(capsys, type_='kitty', agent='kitty-n', run='run-b')
    assert work.row(again)['unit'].startswith('kitty-n-2.kit#') and 'commit b' in out


def test_a_handoff_taken_late_or_after_a_failed_take_keeps_the_work(desk, capsys, monkeypatch, tmp_path):
    wt = tmp_path / 'x-.claude'
    wt.mkdir()
    _, _, a = join(capsys, type_='kitty', agent='kitty-a', run='r1', items=['abc12345'])
    with work.change(work.row(a)['unit']) as rec:
        rec['told'], rec['order'] = ['coordinator: NEVER touch b.py'], 'Build it.'
    board.claim_worktree(a, str(wt))
    work.note(work.row(a), 'commit', 'aaa')
    board.board('leave', session=a, handoff='D:/a.md')
    _, _, b = join(capsys, type_='kitty', agent='kitty-b', run='r2')
    change = work.change
    monkeypatch.setattr(work, 'change', lambda k, revive=True: (_ for _ in ()).throw(OSError('busy')))
    board.claim_worktree(b, str(wt))
    assert not work.read('kitty-a.kit').get('done') and not work.row(a).get('continuedBy') and 'NOT CONTINUED' in capsys.readouterr().out   # nothing carried over: nothing closed
    monkeypatch.setattr(work, 'change', change)
    board.claim_worktree(b, str(wt))   # claimed after the join: the old unit ends, this one has the place
    out, rec = capsys.readouterr().out, work.read('kitty-b.kit')
    assert 'commit aaa' in out and 'NEVER touch b.py' in out and rec['tasks'] == ['abc12345'] and work.row(b)['items'] == 'abc12345' and 'kitty-a' in rec['names'] and 'Build it.' in str(rec['told'])
    assert work.read('kitty-a.kit')['done'] and board.norm(work.read('kitty-b.kit')['place']['worktree']) == board.norm(wt) and [p['proof'] for p in work.read('kitty-b.kit')['parts']] == ['aaa']   # with its finished parts
    work.note(work.row(b), 'commit', 'bbb')
    board.board('leave', session=b, handoff='D:/b.md')
    take, fails = units.take, [OSError('busy'), OSError('busy')]

    def once(*a, **k):
        if fails:
            raise fails.pop()
        return take(*a, **k)
    monkeypatch.setattr(units, 'take', once)
    _, out, again = join(capsys, type_='kitty', agent='kitty-c', run='r2', area='', worktrees=[str(wt)])
    assert not fails and 'NOT CONTINUED' in out and [h['agent'] for h in board.handoffs()] == ['kitty-b'] and not work.row(b).get('continuedBy')   # both takes failed
    board.board('leave', session=again)
    fails.append(OSError('busy'))
    _, out, again = join(capsys, type_='kitty', agent='kitty-b', run='r2')   # the second take works: its place is printed, its row is whole
    assert 'commit bbb' in out and work.row(again)['items'] == 'abc12345' and work.row(again)['worktrees']
    assert work.row(again)['unit'].startswith('kitty-b.kit#') and [p['proof'] for p in work.read('kitty-b.kit')['parts']][-1] == 'bbb'


def test_an_id_from_another_run_never_takes_its_cut_unit(desk, capsys):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-r', run='run-a')
    work.note(work.row(tok), 'commit', 'aaa')
    desk.crash()
    o = crash.refresh()
    _, out, new = join(capsys, type_='kitty', agent='kitty-r', run='run-b')
    assert 'UNIT ' not in out and work.row(new)['unit'].startswith('kitty-r-2.kit#') and [u['run'] for u in crash.refresh()['units'] if not u.get('gone')] == ['run-a'] and o


def test_files_read_by_shell_and_an_edit_keep_their_line_ranges():
    reads = units._shell_reads
    assert reads("cd D:/r; sed -n '5,9p' lib/a.py && cat lib/b.py | head") == [('D:/r/lib/a.py', 5, 9), ('D:/r/lib/b.py', 1, 0)]
    assert reads('cat D:\\x\\c.py') == [('D:/x/c.py', 1, 0)] and reads('sed -n 1,2p /r/d.py') == [('/r/d.py', 1, 2)]
    assert reads("cat > out.py <<'E'") == reads('cat <<E') == reads('git log | cat') == reads('python t.py') == []   # a write or a pipe reads no file
    files = {}
    units._touch(files, 'a', 5, 9)
    units._touch(files, 'b', 1, 0)
    units._touch(files, 'a', 1, 0, edited=True)   # an edit names no lines: the range stays, the file is the newest
    assert files == {'a': [5, 9, True], 'b': [1, 0, False]} and list(files) == ['b', 'a']
    units._touch(files, 'a', 20, 30)
    assert files['a'] == [20, 30, True]   # read again: the new range, still edited


def test_own_transcript_is_the_callers_not_another_joiners(desk, monkeypatch, tmp_path):
    from _kit import adapters
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 's1')
    monkeypatch.setattr(adapters, 'invoke', lambda *a, **k: {'dir': str(tmp_path)})
    sub = tmp_path / 's1' / 'subagents'
    sub.mkdir(parents=True)
    say = lambda c: json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': c}}]}})
    (sub / 'agent-a.jsonl').write_text('\n'.join([say('bossy.py board join -Type kitty -Run r1'), *[say('note inject')] * 5]), encoding='utf-8')
    (sub / 'agent-b.jsonl').write_text(say('bossy.py board join -Type revy -Run r1'), encoding='utf-8')
    assert OWN('-Type kitty', 'r1').endswith('agent-a.jsonl') and OWN('-Type kitty', 'r2') == ''


def test_other_types_and_rows_without_a_unit_work_as_before(desk, capsys, monkeypatch):
    _, _, tok = join(capsys, type_='devy', run='run-1', agent='devy-a')
    assert 'unit' not in work.row(tok) and work.note(work.row(tok), 'x') == '' and not work.open_units()
    monkeypatch.setattr(work, 'TYPES', ())
    _, _, old = join(capsys, type_='kitty', agent='kitty-old', run='kitty-old')   # joined before the switch
    monkeypatch.setattr(work, 'TYPES', ('kitty',))
    checkpoint.checkpoint(agent='kitty-old', run='kitty-old', step='commit', evidence='abc', next='go')
    desk.crash()
    o = crash.refresh()
    capsys.readouterr()
    start.start(ask=o['id'])
    start.start(ask=o['id'], pick='all')
    out = capsys.readouterr().out
    assert 'board join -Agent kitty-old' in out and '-Resume' in out and 'Work unit' not in out
