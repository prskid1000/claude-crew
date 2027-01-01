"""start (bossy/lib/start.py): area_state rebuilds each item's done steps from its task's MRs, the tracker and the tracking
store: merged, open, unknown (offline or an unreadable MR), done (tracker past dev); after a crash one ask, only the picks start; a cut run goes on;
the gate of every start line (bossy/lib/crash_gate.py). The work record's cases: test_units.py. Usage: python -X utf8 kitlib/tests/kit_tests.py --area start.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, re
import os.path as osp

import pytest

from _kit import jsonio, paths, proc, work
from bossy.lib import board, crash, crash_gate, launch, orphans, start, util
from crafty.lib import checkpoint
from helpers import answer, asked, cut_runs, join, key_of, launched, sweep_after


def test_areas_read_side_by_side_ask_once_per_task(monkeypatch):
    import concurrent.futures, time
    monkeypatch.setattr(start, '_ONCE', {})
    asked = []

    def get(k):
        asked.append(k)
        time.sleep(0.05)   # the others ask while it runs
        return None if k == 'down' else k
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda k: start._once(k, lambda: get(k)), ['t1', 'down', 't2'] * 4))
    assert got == ['t1', None, 't2'] * 4 and sorted(asked) == ['down', 't1', 't2']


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
    monkeypatch.setattr(track, 'find_task_mrs', lambda task, repos=None, recent=False, partial=False: {'abc12345': ['web!1'], 'def67890': ['api!2']}[task])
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
    record('buildy.js', 'wave', {'run': 'wave', 'kitDir': 'x/.claude', 'brief': 'D:/b/wave.md', 'agents': [{'id': f'a{i}', 'items': f'aaaa000{i} part {i}', 'area': f'area {i}', **({'dependsOn': ['a1', 'a2']} if i == 3 else {})} for i in range(1, 8)]})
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
    from bossy.lib import crash, crash_gate
    wrote, record = cut
    first = crash.lines()
    assert len(first) == 1 and '9 unfinished task(s), start NONE' in first[0] and crash.lines() == first   # a second session: the same ask
    for word in ({'run': 'wave'}, {'task': 'aaaa0002'}, {'all_': True}):   # no other way in before the answer
        capsys.readouterr()
        assert start.start(**word) == 1, word
        out = capsys.readouterr().out
        assert 'has not answered' in out and 'Workflow(' not in out and 'Agent(' not in out, word
    assert crash_gate.held('kitty-1') and not crash_gate.held('kitty-9')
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
    assert call['kitDir'] == start.paths.KIT_DIR.replace('\\', '/')   # the record's relative one would be refused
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
    record('buildy.js', 'wave-2', call, holderPid=paths.os.getpid(), holderStart='', crashed=None)   # started: only the areas not picked stay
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
    from bossy.lib import crash, crash_gate
    i, _ = _ask(capsys)
    assert start.start(ask=i, pick='none') == 0 and 'Workflow(' not in capsys.readouterr().out
    assert crash.lines() == [] and crash_gate.held('kitty-1')   # asked once; what he did not pick stays held until his word
    assert start.start(all_=True) == 0   # -All is the word for what was stopped, not for what he left out
    out = capsys.readouterr().out
    assert 'wave not started: cut by the crash, not picked' in out and 'Workflow(' not in out and 'Agent(' not in out
    assert start.start(run='wave') == 0
    call, = _calls(capsys.readouterr().out)
    assert len(call['agents']) == 7 and call['run'] == 'wave' and set(call['resume']['a1']['skip']) == set(start._STEPS) and call['brief'].endswith('.resume.md')
    assert start.start(run='qa-1') == 0
    assert _calls(capsys.readouterr().out)[0]['runDir'] == 'D:/qa/qa-1'
    assert start.start(run='kitty-r1') == 0 and '-Agent kitty-1' in capsys.readouterr().out and not crash_gate.held('kitty-1')
    for run, kd, want in (('l-rel', 'x/.claude', start.paths.KIT_DIR.replace(chr(92), '/')), ('l-abs', 'D:/other/.claude', 'D:/other/.claude')):   # only a relative one is replaced
        cut[1]('learny.js', run, {'run': run, 'kitDir': kd}, crashed=None)
        launch._ARGS.clear()
        assert start.start_runs(run) == 0
        assert _calls(capsys.readouterr().out)[0]['kitDir'] == want, run


def test_a_part_run_is_named_after_every_older_one(kit_env):
    from _kit import jsonio
    for n, run in enumerate(('sprint-8', 'wave')):
        jsonio.write_state(paths.osp.join(paths.kit_path('board', create=True), f's{n}.json'), {'agent': 'a', 'run': run})
    assert [start._free_name(r) for r in ('sprint-7', 'wave', 'sprint-12', 'mr-4711', 'plan-2026-12-31')] == ['sprint-9', 'wave-2', 'sprint-13', 'mr-4711-2', 'plan-2026-12-31-2']


def test_a_stop_and_a_handoff_across_a_crash(cut, capsys):
    from _kit import jsonio, stops
    from bossy.lib import crash_gate
    f = paths.osp.join(paths.kit_path('board'), 's3.json')
    jsonio.write_state(f, {'agent': 'devy-3', 'type': 'devy', 'session': 's3', 'run': 'r3', 'status': 'left', 'beat': paths.kit_stamp(), 'handoffBrief': 'D:/h.md', 'items': 'bbbb0001 x', **DEAD})
    s = stops.add_stop('run', 'wave')   # stopped by the owner, then the power went: never in the ask
    i, out = _ask(capsys)
    assert 'aaaa000' not in out and 'bbbb0001' in out
    assert start.start(ask=i, pick='none') == 0 and crash_gate.held('devy-3', 'r3')
    capsys.readouterr()
    assert start.start(run='r3') == 0 and 'Continue from D:/h.md' in capsys.readouterr().out
    assert start.start(run='wave') == 0
    out = capsys.readouterr().out
    assert s['id'] in out and len(_calls(out)) == 1


def test_an_area_is_one_unit_by_its_devys_name(cut, capsys):
    """A /buildy area's devy joins as devy-<area>: its handoff, checkpoint and pool slot are the area's, started once and held."""
    from _kit import jsonio
    from bossy.lib import crash, crash_gate, orphans
    jsonio.write_state(paths.osp.join(paths.kit_path('board'), 's4.json'), {'agent': 'devy-a3', 'type': 'devy', 'session': 's4', 'run': 'wave', 'status': 'left', 'beat': paths.kit_stamp(), 'handoffBrief': 'D:/h3.md', 'items': 'aaaa0003 x', **DEAD})
    for n, k in ((3, {'next': 'tests', 'steps': [{'step': 'code', 'evidence': 'x'}]}), (4, {'done': True, 'steps': [{'step': 'done', 'at': paths.kit_stamp()}]})):
        jsonio.write_state(paths.checkpoint_file(f'devy-a{n}', 'wave', write=True), {'agent': f'devy-a{n}', 'run': 'wave', **k})
    i, out = _ask(capsys)
    assert 'handed over' not in out and out.count('build ended') == 1 and 'open: wave a4: aaaa0004' in out   # area 4 is finished: marked
    for o in ({'agent': 'devy-a3'}, {'relaunch': 'Resume (checkpoint -Agent devy-a3 -Read)'}, {'agent': 'kitty-1'}):
        assert crash_gate.held(orphans._agent_of(o)), o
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
        assert 'kitty-5' not in asked() and [x for x in crash.left_lines() if x.startswith('older: ') and 'kitty-5' in x]   # named, with its command


# ---- gate: whose work a start line is about, and whether it may start
@pytest.mark.parametrize('state', ['cut', 'just cut', 'no row'])
@pytest.mark.parametrize('route', ['sweep', 'health', 'handoff'])
def test_cut_work_is_offered_by_no_route_before_the_ask(desk, capsys, monkeypatch, tmp_path, route, state):
    if route == 'handoff' and state != 'cut':
        pytest.skip('never here: a handoff has its row and its end')
    from bossy.lib import supervise, usage
    tok = join(capsys, type_='kitty', agent='kitty-k', run='kitty-k', items=['abc12345'])[2]
    board.claim_worktree(tok, desk.wt)
    rec = {'name': 'k-wt', 'kind': 'kit worktree', 'path': desk.wt, 'agent': '' if state == 'no row' else 'kitty-k', 'branch': 'kit/k', 'done': '2 uncommitted', 'since': paths.kit_stamp(), 'idleMin': 130, 'file': 'x', 'relaunch': orphans.format_agent('kitty', 'go on with kitty-k', 'Work unit kitty-k.kit')}
    monkeypatch.setattr(orphans, 'orphan_records', lambda *a: [rec])
    monkeypatch.setattr(orphans, 'unowned', lambda r, *a: r)
    if route == 'handoff':
        board.board('leave', session=tok, handoff='D:/k.md')
    f = osp.join(board.board_dir(), f'{tok}.json')
    if state == 'cut':
        sweep_after(tok, 3)
    else:   # silent for 15 minutes, its transcript as old: past the orphan's grace, not yet seen as crashed
        tx = tmp_path / 'agent-k.jsonl'
        tx.write_text('{}', encoding='utf-8')
        util.update_entry(f, lambda x: {**x, 'beat': (util.now() - datetime.timedelta(minutes=15)).isoformat(), 'transcript': str(tx)})
    desk.crash()
    if state == 'no row':
        os.remove(f)
    assert state != 'just cut' or work.row(tok)['status'] == 'working'
    sw = supervise.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server')
    if route == 'sweep':
        said = orphans.supervise_flags_orphans(auto_fix=True, sw=sw)
        assert [f['level'] for f in said] == ['WATCH'] and ('nothing starts it' if state == 'just cut' else 'only his word starts it') in said[0]['action']
    elif route == 'health':
        assert orphans.health_lines_orphans() is None
    else:
        monkeypatch.setattr(usage, 'handoffs', lambda *a, **k: [work.row(tok)])
        sw.active = []
        supervise.sec_handoffs(sw)
        assert not [f for f in sw.flags if f.get('kind') == 'HANDOFF']
    assert asked() == ([] if state == 'just cut' else ['kitty-k'])


@pytest.mark.parametrize('case', ['successor cut', 'branch only', 'handed over', 'two units'])
def test_an_orphan_record_waits_for_the_unit_it_belongs_to(desk, capsys, monkeypatch, tmp_path, case):
    """A record keeps the agent of its scan, or none: its unit is found by worktree, then branch, then name."""
    def flag(**kv):
        rec = {'name': 'a-wt', 'kind': 'kit worktree', 'path': desk.wt, 'agent': 'kitty-a', 'branch': 'kit/a', 'done': 'x', 'since': paths.kit_stamp(), 'idleMin': 130, 'file': 'x',
               'relaunch': orphans.format_agent('kitty', 'go on', 'Work unit kitty-a.kit'), **kv}
        monkeypatch.setattr(orphans, 'orphan_records', lambda *a: [rec])
        monkeypatch.setattr(orphans, 'unowned', lambda r, *a: r)
        return orphans.supervise_flags_orphans()[0]['level'], bool(orphans.health_lines_orphans())
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: None)

    def pick():
        o = crash.refresh()
        start.start(ask=o['id'])
        start.start(ask=o['id'], pick='all')
        return key_of(capsys.readouterr().out)
    tok = join(capsys, type_='kitty', agent='kitty-a', run='kitty-a', items=['abc12345'])[2]
    board.claim_worktree(tok, desk.wt)
    if case == 'successor cut':
        desk.crash()
        assert join(capsys, unit=pick(), agent='kitty-b')[0] == 0
        desk.crash()
        assert flag() == ('WATCH', False) and asked() == ['kitty-b']
    elif case == 'branch only':
        work.note(work.row(tok), 'worktree removed', desk.wt, 'kit/a', gone=desk.wt)
        desk.crash()
        assert flag(path='', agent='', kind='kit branch') == ('WATCH', False)
        pick()
        assert flag(path='', agent='', kind='kit branch') == ('ACT', True)
    elif case == 'handed over':
        board.board('leave', session=tok, handoff='D:/a.md')
        assert flag() == ('ACT', True)   # its agent wrote it, its session lives: no crash, nobody to ask
        desk.crash()
        assert flag() == ('WATCH', False)
        pick()
        assert flag() == ('ACT', True)
    else:
        desk.crash()
        pick()
        assert join(capsys, type_='kitty', agent='kitty-a', run='run-b', items=['abc12346'])[0] == 0   # the same id at work elsewhere
        assert flag() == ('ACT', True)


# start lines that need no gate, each with the reason; a new one: call crash_gate.ask_first, or put it in a sweep flag
NO_GATE = {
    '_kit/leases.py:beat_prompt': 'names supervise, whose flags ask',
    'bossy/kitbag.py:HIDDEN_RX': 'a lint text',
    'bossy/kitbag.py:tools_named': 'a pattern',
    'bossy/lib/crash_gate.py:START': 'the pattern itself',
    'bossy/lib/land_train.py:ensure_conductor': 'a process, no agent',
    'phoney/lib/phone.py:_ensure': 'an app, no agent',
    'bossy/lib/budget.py:model_note': 'which model, starts nothing',
    'bossy/lib/crash.py:_line': "prints the owner's picks",
    'bossy/lib/kit_admin.py:health': 'where a step runs, starts nothing',
    'bossy/lib/launch.py:_launch_self': 'to the workflow that runs now',
    'bossy/lib/orphans.py:orphan_work': 'saved; supervise_flags_orphans prints it',
    'bossy/lib/orphans.py:orphan_slot': 'saved; supervise_flags_orphans prints it',
    'bossy/lib/orphans.py:format_status_agents': 'names supervise, whose flags ask',
    'bossy/lib/start.py:_run_lines': 'start asked before',
    'bossy/lib/start.py:_agent_briefs': 'start asked before',
    'bossy/lib/start.py:_agent_lines': 'start asked before',
    'bossy/lib/start.py:start_runs': 'says there is nothing to start',
    'bossy/lib/start.py:step_evidence': 'a line of a brief',
    'bossy/lib/supervise.py:TRACK_RULES': 'track_flag makes them flags',
    'bossy/lib/task_clock.py:clock_move': 'supervise_flags_task_clock makes it a flag',
    'crafty/lib/local_model.py:local': 'to the caller of a step that failed',
    'pokey/video_bench.py:feedback': 'new work of a live agent',
}


def ungated(root):
    """{file:function} with a start line outside a sweep flag (gate_flags asks for those) that never asks the gate."""
    import ast, glob
    out, called = set(), lambda n: getattr(n.func, 'attr', getattr(n.func, 'id', '')) if isinstance(n, ast.Call) else ''
    for f in glob.glob(osp.join(root, '**', '*.py'), recursive=True):
        rel = osp.relpath(f, root).replace('\\', '/')
        if rel.startswith('tests/'):
            continue
        with open(f, encoding='utf-8') as h:
            tops = ast.parse(h.read()).body
        for d in [x for t in tops for x in (t.body if isinstance(t, ast.ClassDef) else [t])]:
            every = list(ast.walk(d))
            if {called(n) for n in every} & {'ask_first', 'gate_flags', '_join_waits'}:
                continue
            skip = {id(n.value) for n in every if isinstance(n, ast.Expr)}   # docstrings
            for n in every:
                if called(n) == 'flag' or isinstance(n, ast.Dict) and any(getattr(k, 'value', '') == 'action' for k in n.keys):
                    skip |= {id(x) for x in ast.walk(n)}
            if any(id(n) not in skip and (called(n) in ('format_agent', 'prompt') or isinstance(n, ast.Constant) and isinstance(n.value, str) and ' ' in n.value and crash_gate.START.search(n.value)) for n in every):
                out.add(f"{rel}:{getattr(d, 'name', '') or getattr((getattr(d, 'targets', None) or [d])[0], 'id', d.lineno)}")
    return out


def test_every_start_line_asks_the_gate(tmp_path):
    root = osp.dirname(osp.dirname(osp.dirname(osp.abspath(crash.__file__))))
    assert ungated(root) == set(NO_GATE)   # more: a new route without the gate; fewer: drop its row
    (tmp_path / 'new.py').write_text("def route(a):\n    print(f'{a} was cut: resume it from its checkpoint')\n\n\ndef asks(a):\n    print(ask_first(a) or f'{a}: resume it')\n", encoding='utf-8')
    assert ungated(str(tmp_path)) == {'new.py:route'}


def test_no_route_starts_anything_before_the_answer(desk, capsys, monkeypatch, tmp_path):
    """Every kind of start line, before the crash ask is answered and after a pick."""
    from bossy.lib import kit_admin, sessions, supervise, supervise_flags, usage, waits
    from _kit import tracker
    monkeypatch.setattr(tracker, 'flush_outbox', lambda **k: [])
    monkeypatch.setattr(launch, 'orphan_qa', lambda h: [])
    monkeypatch.setattr(orphans, 'orphan_work', lambda **k: None)
    monkeypatch.setattr(orphans, 'unowned', lambda r, *a: r)
    monkeypatch.setattr(orphans, 'orphan_records', lambda *a: [{'name': 'k-wt', 'kind': 'kit worktree', 'path': desk.wt, 'agent': 'kitty-k', 'branch': 'kit/k', 'done': 'x', 'since': paths.kit_stamp(),
                                                               'idleMin': 130, 'file': 'x', 'relaunch': orphans.format_agent('kitty', 'go on', 'Work unit kitty-k.kit')}])
    monkeypatch.setattr(sessions, 'coordinator_beat', lambda: None)
    monkeypatch.setattr(supervise, 'ensure_server', lambda: 'UP x')
    monkeypatch.setattr(supervise, 'owner_flags_now', lambda j: j)
    monkeypatch.setattr(supervise, '_owner_of', lambda *a: None)
    monkeypatch.setattr(waits, 'deploy_idle', lambda *a: [{'agent': 'no live opsy', 'to': '', 'name': 'web', 'target': 'dev', 'min': 9, 'notLive': '', 'gate': {'agent': 'opsy-o', 'run': 'ship'}}])
    for f in ('stalled_waits', 'waits_over_cap', 'qa_slow'):
        monkeypatch.setattr(waits, f, lambda *a: [])
    tok = join(capsys, type_='kitty', agent='kitty-k', run='kitty-k', items=['abc12345'])[2]
    board.claim_worktree(tok, desk.wt)
    op = join(capsys, type_='opsy', agent='opsy-o', run='ship', items=['abc12349'])[2]
    checkpoint.checkpoint(agent='opsy-o', run='ship', step='merge', evidence='x', next='verify')
    ho = join(capsys, type_='kitty', agent='kitty-h', run='kitty-h', items=['abc12347'])[2]
    board.board('leave', session=ho, handoff='D:/h.md')
    util.update_entry(osp.join(board.board_dir(), f'{ho}.json'), lambda x: {**x, 'beat': (util.now() - datetime.timedelta(minutes=20)).isoformat()})

    def flags(fill):
        sw = supervise.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server')
        sw.active = []
        fill(sw)
        return ' '.join(f['action'] for f in crash_gate.gate_flags(sw.flags))

    def printed(f, *a, **k):
        capsys.readouterr()
        f(*a, **k)
        return capsys.readouterr().out

    def beat(**gate):
        monkeypatch.setattr(supervise, 'last_report', lambda: {'at': paths.kit_stamp(), 'flags': [{'level': 'ACT', 'what': 'x', 'action': 'Spawn a fresh kitty', **gate}]})
        return json.loads(printed(supervise.heartbeat, json_=True))['flags'][0]['action']
    stuck = {'state': 'STUCK', 'name': 'kitty-k', 'run': 'kitty-k', 'task': 't', 'session': tok, 'last': None, 'next': 'read its transcript tail; bossy.py start -List'}
    kitty = {'orphan flag': lambda: ' '.join(f['action'] for f in orphans.supervise_flags_orphans()),
             'orphan health': lambda: orphans.health_lines_orphans() or '',
             'stuck': lambda: flags(lambda sw: [sw.add(x) for x in supervise_flags.stuck_flags([stuck], util.now(), 30)]),
             'tracker': lambda: flags(lambda sw: supervise.track_flag(sw, 'ATTENTION abc12345: web!1 opened (conflict)')),
             'message': lambda: re.sub('^SendMessage', 'resume it: SendMessage', board.send_to('kitty-k')),
             'stored beat': lambda: beat(gate={'agent': 'kitty-k', 'run': 'kitty-k'})}
    opsy = {'waiting deploy': lambda: flags(lambda sw: [sw.add(x) for x in waits.supervise_flags_waits()])}
    handed = {'handoff': lambda: flags(supervise.sec_handoffs), 'start -List': lambda: 'spawn' if 'crash' not in printed(start._owed, 168) else ''}
    new = {'new work': lambda: flags(lambda sw: sw.flag('ACT', 'x', 'Spawn kitty (kind fix)')), 'stored beat, new work': beat}
    says = lambda routes: {k for k, f in routes.items() if crash_gate.START.search(f())}
    assert says(handed) == set(handed) and says(new) == set(new)   # its agent wrote the handoff, the session lives: nobody to ask
    desk.dead.add(1)   # the power cut; no sweep has marked anything yet
    everything = {**kitty, **opsy, **handed}
    new['kit audit'] = lambda: kit_admin.health_lines_audit() or ''   # due only while no kitty works
    assert says(everything) == set()
    desk.crash()
    assert says({**everything, **new}) == set() and start.start(task='abc12345') == 1 and start.start(all_=True) == 1
    o = crash.refresh()
    assert sorted(u['agent'] for u in o['units']) == ['kitty-h', 'kitty-k', 'opsy-o']
    start.start(ask=o['id'])
    start.start(ask=o['id'], pick=str(next(u['n'] for u in o['units'] if u['agent'] == 'kitty-k')))
    assert says({**everything, **new}) == {*kitty, *new}   # only what he picked, and new work


@pytest.mark.parametrize('pick', ['all', '1', 'none'])
@pytest.mark.parametrize('order', ['task', 'run', 'new agent'])
def test_an_answered_ask_blocks_nothing(desk, capsys, pick, order):
    """New work is free at once; what he left out waits for his own word only."""
    items = {'kitty-a': 'abc12345', 'kitty-b': 'abc12346'}
    for name, item in items.items():
        join(capsys, type_='kitty', agent=name, run=name, items=[item])
    desk.crash()
    o = crash.refresh()
    assert crash_gate.ask_first() and all(crash_gate.ask_first(n, n) and crash_gate.ask_first(task=i) for n, i in items.items())
    start.start(ask=o['id'])
    assert start.start(ask=o['id'], pick=pick) == 0 and crash_gate.ask_first() == ''
    picked = {u['agent'] for u in crash._asks()[0]['units'] if crash._state(u) == 'picked'}
    assert len(picked) == {'all': 2, '1': 1, 'none': 0}[pick]
    for name, item in items.items():
        if name not in picked:
            assert crash_gate.ask_first(name, name) and crash_gate.ask_first(task=item)   # not on somebody's guess
            capsys.readouterr()
            if order == 'new agent':   # the task as new work, under a new id
                assert join(capsys, type_='kitty', agent=f'{name}-new', run=f'{name}-new', items=[item])[0] == 0
                assert not crash_gate.ask_first(f'{name}-new', f'{name}-new') and not crash_gate.ask_first(task=item)
                continue
            assert start.start(**{order: item if order == 'task' else name}) == 0
            assert join(capsys, unit=key_of(capsys.readouterr().out))[0] == 0
        assert not crash_gate.ask_first(name, name) and not crash_gate.ask_first(task=item)
    assert crash.refresh() is None


def test_a_handoff_in_a_live_session_waits_for_nobody_while_an_ask_is_open(desk, capsys):
    join(capsys, type_='kitty', agent='kitty-c', run='kitty-c', items=['abc12345'])
    desk.crash()
    tok = join(capsys, type_='kitty', agent='kitty-h', run='kitty-h', items=['abc12347'])[2]
    board.board('leave', session=tok, handoff='D:/h.md')
    assert asked() == ['kitty-c'] and crash_gate.ask_first('kitty-c', 'kitty-c') and not crash_gate.ask_first('kitty-h', 'kitty-h')


# every way to name one unit of work: (kind, the names)
FORMS = [(kind, form) for kind, forms in {
    'kitty': [{'agent': 'kitty-a', 'run': 'ra'}, {'agent': 'kitty-a'}, {'run': 'ra'}, {'run': 'RA'}, {'task': 'abc12345'}, {'path': 'WT'}, {'branch': 'kit/a'}, {'agent': 'kitty-old', 'path': 'WT'}],
    'devy': [{'agent': 'devy-w', 'run': 'rw'}, {'agent': 'devy-w'}, {'run': 'rw'}, {'task': 'abc12345'}, {'agent': 'devy-w', 'path': 'WT'}],
    'area': [{'agent': 'devy-a1', 'run': 'wave'}, {'agent': 'a1', 'run': 'wave'}, {'agent': 'shippy-a1', 'run': 'wave'}, {'agent': 'tidy', 'run': 'wave'}, {'agent': 'devy-a1'}, {'agent': 'shippy-a1'},
             {'run': 'wave'}, {'run': 'wf_12'}, {'agent': 'devy-a1', 'run': 'wf_12'}, {'task': 'abc12345'}],
    'run': [{'agent': 'checky-1', 'run': 'qa-1'}, {'agent': 'checky-1'}, {'run': 'qa-1'}, {'run': 'wf_34'}]}.items() for form in forms]


def unit_of_work(desk, capsys, kind):
    """One unit of this kind, at work in the session that runs now -> what the ask calls it."""
    if kind == 'kitty':
        tok = join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'])[2]
        board.claim_worktree(tok, desk.wt)
        work.note(work.row(tok), place={'worktree': desk.wt, 'branch': 'kit/a'})
        return 'kitty-a', 'ra'
    if kind == 'devy':
        board.claim_worktree(join(capsys, type_='devy', agent='devy-w', run='rw', items=['abc12345'])[2], desk.wt)
        return 'devy-w', 'rw'
    if kind == 'area':
        launched('wave', script='D:/k/workflows/buildy.js', wfDir='D:/s/workflows/wf_12', args={'run': 'wave', 'agents': [{'id': 'a1', 'items': 'abc12345 x', 'area': 'x'}]})
        join(capsys, type_='devy', agent='devy-a1', run='wave', items=['abc12345'])
        return 'a1', 'wave'
    launched('qa-1', script='D:/k/workflows/testy.js', wfDir='D:/s/workflows/wf_34', args={'runDir': 'D:/qa/qa-1'})
    join(capsys, type_='checky', agent='checky-1', run='qa-1')
    return '', 'qa-1'


@pytest.mark.parametrize('state', ['just cut', 'cut', 'picked', 'left out', 'living', 'unknown'])
@pytest.mark.parametrize('kind,form', FORMS, ids=lambda x: x if isinstance(x, str) else '+'.join(f'{k}={v}' for k, v in x.items()))
def test_whose_work_a_line_is_about(desk, capsys, monkeypatch, kind, form, state):
    """Every way to name a unit, in every state: cut and left-out work waits, picked and living work goes on, a name nobody knows waits while an ask is open."""
    monkeypatch.setattr(launch, 'orphan_qa', lambda h: [])
    form = {k: desk.wt if v == 'WT' else v for k, v in form.items()}
    join(capsys, type_='kitty', agent='kitty-z', run='rz', items=['abc99999'])   # another unit, cut too: the ask is open in every state
    if state in ('living', 'unknown'):
        cut_runs(desk)
    me = unit_of_work(desk, capsys, kind) if state != 'unknown' else None
    if state == 'just cut':
        desk.dead.add(1)   # no sweep has seen it yet
    elif state in ('cut', 'picked', 'left out'):
        cut_runs(desk)
        assert me in {(u['agent'], u['run']) for u in crash.refresh()['units']}
    if state in ('picked', 'left out'):
        answer(*([me] if state == 'picked' else []))
    lost = kind == 'kitty' and {'path', 'branch'} & set(form)   # an orphan's place whose agent lives: nobody starts a second one
    waits = state in ('just cut', 'cut', 'left out', 'unknown') or state == 'living' and bool(lost)
    assert bool(crash_gate.ask_first(**form)) is waits, crash_gate.ask_first(**form)
    assert 'gate failed' not in crash_gate.ask_first(**form)
    if state in ('living', 'unknown') and not lost:   # answered: it blocks nothing any more
        answer()
        assert not crash_gate.ask_first(**form)


@pytest.mark.parametrize('typ', ['kitty', 'devy'])
@pytest.mark.parametrize('said', ['asked', 'none', 'all'])
def test_one_agent_id_in_two_runs_is_two_units(desk, capsys, typ, said):
    name = f'{typ}-t'
    board.claim_worktree(join(capsys, type_=typ, agent=name, run='r1', items=['abc12345'])[2], desk.wt)
    desk.crash()
    if said != 'asked':
        crash.refresh()
        answer(*([(name, 'r1')] if said == 'all' else []))
    join(capsys, type_=typ, agent=name, run='r2', items=['abc12349'])
    cut = said != 'all'
    assert not crash_gate.ask_first(name, 'r2') and not crash_gate.ask_first(task='abc12349') and not board.send_to(name).startswith('NOT NOW')
    assert [bool(crash_gate.ask_first(**k)) for k in ({'agent': name, 'run': 'r1'}, {'task': 'abc12345'}, {'agent': name, 'path': desk.wt}, {'agent': name})] == [cut] * 4   # the id alone: both, so it waits


@pytest.mark.parametrize('case,waits', [('it finished before the cut', True), ('both cut, he picked the other', True), ('the other one is back', True), ('a new agent has the task', False), ('a new agent finished it', False)])
def test_two_agents_on_one_task(desk, capsys, case, waits):
    """The cut agent kitty-a waits on its task whatever another one of that time did; only somebody new on the task takes it over."""
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'], area='api')
    tok = join(capsys, type_='kitty', agent='kitty-b', run='rb', items=['abc12345'], area='tests')[2]
    if case == 'it finished before the cut':
        work.note(work.row(tok), 'done', next_='none')
        board.board('leave', session=tok)
    desk.crash()
    assert crash_gate.ask_first(task='abc12345')
    crash.refresh()
    answer(*([] if waits and 'finished' in case else [('kitty-b', 'rb')]))
    if case == 'the other one is back':
        assert join(capsys, type_='kitty', agent='kitty-b', run='rb', items=['abc12345'], area='tests')[0] == 0
    if not waits:
        new = join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12345'], area='docs')[2]
        if 'finished' in case:
            work.note(work.row(new), 'done', next_='none')
            board.board('leave', session=new)
    assert bool(crash_gate.ask_first(task='abc12345')) is waits and crash_gate.ask_first('kitty-a', 'ra')


def test_a_finished_area_does_not_speak_for_the_one_never_started(desk, capsys, monkeypatch):
    from bossy.lib import supervise
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': i, 'items': 'abc12345 x', 'area': i} for i in ('a1', 'a2')]})
    tok = join(capsys, type_='devy', agent='devy-a2', run='wave', items=['abc12345'])[2]
    checkpoint.checkpoint(agent='devy-a2', run='wave', step='done', evidence='x')
    board.board('leave', session=tok)
    cut_runs(desk)
    sw = supervise.Sweep(datetime.datetime.now().timestamp(), {}, True, 'server')
    supervise.track_flag(sw, 'HOLD abc12345: MRs merged, planned area(s) a1 not delivered yet (stale: its run ended)')
    assert asked() == ['a1', 'a2'] and [f['level'] for f in crash_gate.gate_flags(sw.flags)] == ['WATCH']


def test_live_work_keeps_its_flags_while_an_ask_is_open(desk, capsys, monkeypatch):
    from bossy.lib import task_clock
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'])
    desk.crash()
    join(capsys, type_='kitty', agent='kitty-l', run='rl', items=['abc12399'])
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'b1', 'items': 'ddd12345 x', 'area': 'x'}]})
    clock = lambda who, run, task: list(task_clock.supervise_flags_task_clock(clock=[{'done': False, 'idle': False, 'now': 'review', 'nowMin': 90, 'min': 9999, 'mrAt': 1, 'task': task, 'agent': who, 'run': run, 'mrs': []}], pending=[]))
    level = lambda flags: [f['level'] for f in crash_gate.gate_flags(flags)]
    assert asked() == ['kitty-a'] and level(clock('kitty-l', 'rl', 'abc12399')) == ['ACT'] and level(clock('', '', 'ddd12345')) == ['ACT']
    assert level(clock('kitty-a', 'ra', 'abc12345')) == ['WATCH']
    assert level([{'level': 'ACT', 'what': 'step failed: run wave', 'action': 'Redo: bossy.py report -Run wave', 'gate': {'run': 'wave'}}]) == ['ACT']


@pytest.mark.parametrize('broken', ['found', '_asks'])
def test_a_resolver_error_never_says_yes(desk, capsys, monkeypatch, broken):
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'])
    monkeypatch.setattr(crash, broken, lambda *a: 1 / 0)
    assert 'start nothing' in crash_gate.ask_first('kitty-a', 'ra') and board.send_to('kitty-a').startswith('NOT NOW')


# sweep flags that start work and name nobody (no 'gate'), each with the reason: they wait while any ask is open; one about an agent's, run's or task's work: give it its gate
NEW_WORK = {
    'bossy/lib/budget.py:supervise_flags_model_override': 'which model a new agent gets',
    'bossy/lib/deploy_supervise.py:supervise_flags_deploys': 'a new opsy for a trigger',
    'bossy/lib/outcomes.py:decision_loops': 'sec_workflows adds the gate of its run',
    'bossy/lib/supervise.py:sec_guard_log': 'a kit fix',
    'bossy/lib/supervise.py:sec_retro': 'a new retro run',
    'bossy/lib/supervise.py:sec_tracker_checks': 'a kit fix',
    'bossy/lib/supervise_flags.py:supervise_flags_kit_todo': 'a kit fix',
    'bossy/lib/supervise_flags.py:supervise_guard_resources': 'a new datay for a failing build',
    'bossy/lib/supervise_stats.py:silent_run': 'sec_workflows adds the gate of its run',
    'bossy/lib/supervise_stats.py:supervise_flags_faults': 'a kit fix',
    'bossy/lib/supervise_stats.py:supervise_flags_parity': 'a kit fix',
    'bossy/lib/usage_context.py:context_flags': 'a kit fix',
}


def loose(root):
    """{file:function} with a sweep flag whose action starts work and that has no gate."""
    import ast, glob
    out = set()
    for f in glob.glob(osp.join(root, '**', '*.py'), recursive=True):
        rel = osp.relpath(f, root).replace('\\', '/')
        if rel.startswith('tests/'):
            continue
        with open(f, encoding='utf-8') as h:
            tops = ast.parse(h.read()).body
        for d in tops:
            for n in ast.walk(d):
                if isinstance(n, ast.Dict):
                    keys = [getattr(k, 'value', '**') for k in n.keys]
                    said, gate = [v for k, v in zip(keys, n.values) if k == 'action'], 'gate' in keys
                elif isinstance(n, ast.Call) and getattr(n.func, 'attr', getattr(n.func, 'id', '')) == 'flag':
                    said, gate = n.args[2:], any(k.arg == 'gate' or k.arg is None for k in n.keywords)
                else:
                    continue
                if not gate and any(isinstance(x, ast.Constant) and isinstance(x.value, str) and crash_gate.START.search(x.value) or getattr(getattr(x, 'func', None), 'id', '') == 'clock_move' or isinstance(x, ast.Name) and x.id == 'mv'
                                    for v in said for x in ast.walk(v)):
                    out.add(f"{rel}:{getattr(d, 'name', d.lineno)}")
    return out


def test_every_flag_that_starts_work_says_whose(tmp_path):
    root = osp.dirname(osp.dirname(osp.dirname(osp.abspath(crash.__file__))))
    assert loose(root) == set(NEW_WORK)
    (tmp_path / 'new.py').write_text("def bad(sw):\n    sw.flag('ACT', 'x', 'Respawn devy')\n\n\ndef good(sw):\n    sw.flag('ACT', 'x', 'Respawn devy', gate={'agent': 'devy-1'})\n", encoding='utf-8')
    assert loose(str(tmp_path)) == {'new.py:bad'}


def test_a_start_cut_short_still_finds_its_run(cut, capsys, monkeypatch):
    """The pause mark went first: a call cut before its last line lost the run."""
    from _kit import stops
    f = osp.join(paths.kit_path('launches'), 'self-wave.json')
    jsonio.write_state(f, {**{k: v for k, v in jsonio.read_json(f).items() if k not in ('crashed', 'holderStart')}, 'holderPid': os.getpid()})   # its session lives
    stops.add_stop('run', 'wave')
    start.set_launch_field([f], 'paused', paths.kit_stamp())
    run_lines = start._run_lines

    def dies(*a):
        raise KeyboardInterrupt
    monkeypatch.setattr(start, '_run_lines', dies)
    with pytest.raises(KeyboardInterrupt):
        start.start_runs('wave')
    capsys.readouterr()
    monkeypatch.setattr(start, '_run_lines', run_lines)
    start.start_runs('wave')
    assert 'RELAUNCH' in capsys.readouterr().out and not jsonio.read_json(f).get('paused')


@pytest.mark.parametrize('held', [('aaaa0002',), tuple(f'aaaa000{i}' for i in range(1, 8))])
def test_a_stopped_task_holds_its_area_not_the_run(cut, capsys, held):
    from _kit import stops
    f = osp.join(paths.kit_path('launches'), 'self-wave.json')
    start.set_launch_field([f], 'paused', paths.kit_stamp())
    for t in held:
        stops.add_stop('task', t)
    start.start_runs('wave')
    out = capsys.readouterr().out
    assert 'a2 left out: stop-' in out
    if len(held) == 1:
        got = _calls(out)[0]
        assert [g['id'] for g in got['agents']] == ['a1', 'a3', 'a4', 'a5', 'a6', 'a7'] and 'a2' not in got['resume'] and got['run'] != 'wave'
        assert jsonio.read_json(f).get('paused') and 'start -Task aaaa0002; then bossy.py start -Run wave' in out   # a2 waits: the run stays on the list
        cut[1]('buildy.js', got['run'], got, crashed=None)
        launch._ARGS.clear()
        stops.clear_stops([s['id'] for s in stops.stops()])
        start.start_runs('wave')
        assert [g['id'] for g in _calls(capsys.readouterr().out)[0]['agents']] == ['a2'] and not jsonio.read_json(f).get('paused')
    else:
        assert not _calls(out) and jsonio.read_json(f).get('paused')   # nothing went on: it waits for his start


@pytest.mark.parametrize('days', [0, 2])
def test_start_of_a_task_names_its_waiting_handover(desk, capsys, days):
    row = {'agent': 'devy-1', 'type': 'devy', 'session': 'h1', 'run': 'r1', 'status': 'left', 'items': 'abc12345 login', 'beat': (util.now() - datetime.timedelta(days=days)).isoformat(), 'handoffBrief': 'D:/b/handoff.md'}
    f = osp.join(paths.kit_path('board', create=True), 'h1.json')
    jsonio.write_state(f, row)
    assert start.start(task='abc12345') == 0
    out = capsys.readouterr().out
    assert 'D:/b/handoff.md' in out and '-Agent devy-1' in out and 'as new work' not in out
    jsonio.write_state(f, {**row, 'continuedBy': 'h2'})
    start.start(task='abc12345')
    assert 'D:/b/handoff.md' not in capsys.readouterr().out
    jsonio.write_state(f, row)
    for route in ({'run': 'r1'}, {'run': 'r1', 'agent': 'devy-1'}, {'all_': True}):
        start.start(**route)
        out = capsys.readouterr().out
        assert out.count('D:/b/handoff.md') == 1 and 'go on with run r1' in out, (route, out)


def test_an_old_stop_kept_under_a_run_id_goes_too(desk, capsys):
    from _kit import stops
    jsonio.write_state(osp.join(paths.kit_path('launches', create=True), 'wf_1.json'), {'runId': 'wf_1', 'script': 'buildy.js', 'args': {'run': 'wave-1'}, 'at': paths.kit_stamp()})
    stops.add_stop('run', 'wf_1')
    start.start(run='wf_1')
    assert not stops.stops()


@pytest.mark.parametrize('two', [False, True])
def test_a_stopped_task_leaves_nobody_out_of_a_qa_run(cut, capsys, two):
    """Only buildy can start without an area; a tester was said to be left out and started, or the whole run was dropped without a word."""
    from _kit import stops
    start.set_launch_field([osp.join(paths.kit_path('launches'), 'self-qa-1.json')], 'paused', paths.kit_stamp())
    for n, items in ((1, 'aaaa0001 a, aaaa0002 b'), (2, 'aaaa0003 c'))[:1 + two]:
        jsonio.write_state(osp.join(paths.kit_path('board', create=True), f'q{n}.json'), {'agent': f'checky-{n}', 'type': 'checky', 'session': f'q{n}', 'run': 'qa-1', 'status': 'left', 'beat': paths.kit_stamp(), 'items': items})
    stops.add_stop('task', 'aaaa0002')
    start.start_runs('qa-1')
    out = capsys.readouterr().out
    assert 'left out' not in out and 'this run starts whole or not at all, so first: bossy.py start -Task aaaa0002; then bossy.py start -Run qa-1' in out and len(_calls(out)) == 1
    f = osp.join(paths.kit_path('launches'), 'self-qa-1.json')
    assert jsonio.read_json(f).get('paused')
    stops.clear_stops([s['id'] for s in stops.stops()])
    start.start_runs('qa-1')
    assert len(_calls(capsys.readouterr().out)) == 1 and not jsonio.read_json(f).get('paused')


def test_a_start_learns_a_cut_run_once(cut, monkeypatch):
    from bossy.lib import supervise_resources
    f = osp.join(paths.kit_path('launches'), 'self-wave.json')
    monkeypatch.setattr(supervise_resources, 'stop_learn', lambda s, by: start.set_launch_field([s.get('selfFile')], 'learned', by) or [])
    start.start_runs('wave')
    assert jsonio.read_json(f)['learned'] == 'start'   # launch -Done reads it: not a second time


def test_a_cut_fix_run_goes_on_as_fixes_and_names_each_producer(cut, capsys):
    """The relaunch is mode resume: the kind keeps reproduce-first; the merge gate reads one 'merges after' per producer."""
    from _kit import stops
    from crafty.lib import process_gates
    ag = [{'id': f'b{i}', 'items': f'bbbb000{i} part {i}', 'area': f'part {i}'} for i in (1, 2, 3)]
    cut[1]('buildy.js', 'fixes', {'run': 'fixes', 'kitDir': 'x/.claude', 'mode': 'bugfix', 'brief': 'D:/b/f.md', 'agents': [*ag[:2], {**ag[2], 'dependsOn': ['b1', 'b2']}]}, paused=paths.kit_stamp())
    for t in ('bbbb0001', 'bbbb0002'):
        stops.add_stop('task', t)
    start.start_runs('fixes')
    got, = _calls(capsys.readouterr().out)
    assert [(g['id'], g['kind']) for g in got['agents']] == [('b3', 'fix')] and got['mode'] == 'resume'
    assert process_gates.stated_order(['b1', 'b2', 'b3'], {'b3': []}, {'b3': got['agents'][0]['note']})['b3'] == ['b1', 'b2']
