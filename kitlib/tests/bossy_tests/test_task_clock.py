"""task-clock: clock phases (vocab clockPhases), the per-task clock (bossy.lib.task_clock), supervise TASK CLOCK, the gate wait move.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area task-clock. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import os.path as osp

import pytest

from helpers import _py, set_json


# ---- phase map: -Step picks '<verb>:<step>', else the verb; the task from -Task; an unmapped verb: none
def test_clock_phase():
    from _kit.cli import clock_phase
    a, b = clock_phase('crafty.py', 'check', {'Step': 'test'}), clock_phase('crafty.py', 'check', {})
    c = clock_phase('crafty.py', 'wt lease', {'Task': 'T1'})
    assert (a['phase'], b['phase'], c['phase'], c.get('task')) == ('local', 'build', 'investigate', 'T1')
    assert clock_phase('crafty.py', 'tracker view', {'Task': 'T1'}) is None
    assert clock_phase('crafty.py', 'check', {'Step': 'e2e'})['phase'] == 'local'


@pytest.mark.real   # the entry wrapper writes the clock rows
def test_clock_rows(module_kit, monkeypatch):
    set_json(osp.join(module_kit, '.state', 'tasks', 'T7.json'), {'task': 'T7', 'schemaVersion': 1})
    for a in (['proof', 'T7'], ['docgaps'], ['mr', 'T7', '--check']):
        out = _py(module_kit, 'kitlib/crafty/devtools.py', *a).stdout
        if a[0] == 'proof':   # learny-14: an off proof says so, never a silent exit 0
            assert 'proof T7:' in out and ('nothing ran' in out or 'gap(s)' in out), out
    import _kit.config, _kit.log, _kit.paths
    monkeypatch.setattr(_kit.paths, 'KIT_DIR', module_kit)
    _kit.config.reload()
    try:
        rows = list(_kit.log.read_log(['clock'], datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)))
    finally:
        _kit.config.reload()
    got = [(r.get('event'), r.get('phase'), r.get('task')) for r in rows]
    assert got == [('start', 'local', 'T7'), ('end', 'local', 'T7')], got
    assert str(rows[1].get('rc', '')).lstrip('-').isdigit()


# ---- the clock + flags (one shared board / row set, as the old script builds it)
@pytest.fixture
def clock(kit_env):
    from _kit import paths
    from bossy.lib import task_clock as tc, util
    n = util.now()
    at = lambda m: (n - datetime.timedelta(minutes=m)).isoformat()

    def r(m, t, p, e, ag, rc=0):
        return {'at': at(m), 'task': t, 'phase': p, 'event': e, 'agent': ag, 'run': 'r1', 'rc': rc}
    rows = [r(40, 'T1', 'investigate', 'start', 'a1'), r(30, 'T1', 'investigate', 'end', 'a1'), r(29, '', 'code', 'start', 'a1'), r(28, '', 'code', 'end', 'a1'),
            r(5, 'T1', 'build', 'start', 'a1'), r(22, 'T2', 'investigate', 'start', 'a2'), r(21, 'T2', 'investigate', 'end', 'a2'),
            r(9, 'T3', 'investigate', 'start', 'a3'), r(2, 'T3', 'investigate', 'end', 'a3'), r(50, 'T4', 'investigate', 'start', 'a4'),
            r(45, 'T4', 'mr', 'end', 'a4'), r(300, 'T5', 'investigate', 'start', 'a5'), r(60, 'T6', 'build', 'start', 'a6'), r(9, 'T6', 'build', 'start', 'a6'),
            r(4, 'T6', 'build', 'end', 'a6'), r(3, 'T6', 'mr', 'end', 'a6'), r(2, 'T6', 'merge', 'start', 'a6'), r(1, 'T6', 'merge', 'end', 'a6'),
            r(45, '123', 'investigate', 'start', 'a7'), r(44, '124', 'investigate', 'start', 'a8'),
            r(600, 'T9', 'investigate', 'start', 'a9'), r(590, 'T9', 'investigate', 'end', 'a9'), r(60, 'T9', 'build', 'start', 'a9b'), r(50, 'T9', 'build', 'end', 'a9b'),
            r(260, 'T10', 'investigate', 'start', 'a10'), r(200, 'T10', 'local', 'end', 'a10'), r(40, 'T11', 'investigate', 'start', 'a11'),
            r(5, 'T12', 'code', 'start', 'a12'), r(-2, 'T12', 'local', 'start', 'a12'), r(100, 'T13', 'investigate', 'start', 'a13'),
            r(90, 'T13', 'investigate', 'end', 'a13')]

    def bo(ag, j, b, st='working', it=''):
        return {'agent': ag, 'items': it, 'status': st, 'joined': at(j), 'beat': at(b)}
    brd = [bo('a1', 45, 1), bo('a2', 25, 1), bo('a3', 10, 1), bo('a4', 55, 30, 'left'), bo('a6', 61, 1), bo('a7', 46, 1), bo('a8', 45, 1),
           bo('a9', 600, 560, 'left'), bo('x', 70, 1, 'waiting CI', 'T9 (fix round 2)'), bo('a10', 270, 200, 'left'), bo('a11', 45, 1), bo('a12', 6, 1),
           bo('a13', 100, 40)]
    set_json(paths.task_file('T4'), {'task': 'T4', 'schemaVersion': 1, 'track': {'done': True, 'doneAt': at(30)}})
    set_json(paths.task_file('T11'), {'task': 'T11', 'schemaVersion': 1, 'track': {'done': False, 'mergedSeenAt': at(10)}})
    cl = tc.task_clock(n, rows=rows, board=brd)
    fl = [f"{f['level']} {f['what']} => {f['action']}" for f in tc.supervise_flags_task_clock(pending=[{'id': 'd-9', 'agent': 'a7'}], at=n, clock=cl, limits={'investigate': 39, 'local': 44, 'merge': 120})]
    return {c['task']: c for c in cl}, ' || '.join(fl), n, at


def test_task_clock_core(clock):
    tx = clock[0]
    t1, t4, t6 = tx['T1'], tx['T4'], tx['T6']
    assert (int(t1['min']), t1['now'], int(t1['spent']['code']), t4['done'], int(t4['min']), int(t6['spent']['build'])) == (40, 'build', 1, True, 20, 5)


def test_task_clock_live(clock):
    tx = clock[0]
    got = (int(tx['T9']['min']), tx['T9']['stopped'], int(tx['T10']['min']), tx['T10']['stopped'], tx['T11']['done'], int(tx['T11']['min']),
           tx['T12']['now'], tx['T12']['nowMin'] >= 0, tx['T5']['stopped'])
    assert got == (110, False, 60, True, True, 30, 'code', True, True)


def test_task_clock_dead_beat(clock):
    assert (int(clock[0]['T13']['min']), clock[0]['T13']['stopped']) == (60, True)


def test_task_clock_tag_and_run(clock, monkeypatch):
    from _kit import config
    from bossy.lib import task_clock as tc
    _, _, n, at = clock
    monkeypatch.setattr(config.conf(), 'tracker_tag', 'CU-')
    rows = [{'at': at(30), 'task': 'CU-T14', 'phase': 'code', 'event': 'start', 'agent': 'a14', 'run': 'r1'},
            {'at': at(20), 'task': 'T14', 'phase': 'code', 'event': 'end', 'agent': 'a14', 'run': 'r1'},
            {'at': at(9), 'task': 'runx', 'phase': 'investigate', 'event': 'start', 'agent': 'a15', 'run': 'r1'},
            {'at': at(8), 'task': 'runx', 'phase': 'investigate', 'event': 'end', 'agent': 'a15', 'run': 'r1'}]
    brd = [{'agent': 'a14', 'items': '', 'status': 'working', 'joined': at(31), 'beat': at(1)},
           {'agent': 'a15', 'run': 'runx', 'items': '', 'status': 'working', 'joined': at(10), 'beat': at(0)}]
    c2 = tc.task_clock(n, rows=rows, board=brd)
    assert [c['task'] for c in c2] == ['T14'] and int(c2[0]['spent']['code']) == 10


def test_task_clock_board_agent(clock):
    from bossy.lib import task_clock as tc
    _, _, n, at = clock
    b = lambda ag, t: [{'agent': ag, 'run': 'rb', 'items': t, 'status': 'working', 'joined': at(20), 'beat': at(0)}]
    c3 = tc.task_clock(n, rows=[{'at': at(1200), 'task': 'T15', 'phase': 'precheck', 'event': ev, 'rc': 1} for ev in ('start', 'end')], board=b('a16', 'T15'))[0]
    c4 = tc.task_clock(n, rows=[{'at': at(60), 'task': 'T16', 'phase': 'local', 'event': 'start'}], board=b('a17', 'T16'))[0]
    left = [{**b('a18', 'dec-x')[0], 'status': 'left', 'joined': at(35), 'beat': at(25)}]
    c5 = tc.task_clock(n, rows=[{'at': at(30), 'task': 'T17', 'phase': 'investigate', 'event': 'start', 'agent': 'a18'}], board=left)[0]
    old = [{'at': at(m), 'task': 'T18', 'phase': 'investigate', 'event': e, 'agent': 'a19'} for m, e in ((300, 'start'), (290, 'end'))]
    c6 = tc.task_clock(n, rows=old, board=b('a19', 'TNEW'))[0]   # its agent lives on under other items: the 3 h rule still closes it
    two = [{'at': at(m), 'task': 'T19', 'phase': 'investigate', 'event': 'start', 'agent': a} for m, a in ((200, 'a20'), (5, 'a21'))]
    c7 = tc.task_clock(n, rows=two, board=[{**b('a20', 'T9')[0], 'status': 'left', 'beat': at(190)}])[0]   # an earlier agent's left row keeps the latest one's clock open
    assert (c3['agent'], c3['run'], c3['now'], int(c3['nowMin']), c4['now'], int(c4['nowMin']), c5['stopped'], c6['stopped'], c7['stopped']) == ('a16', 'rb', 'mr', 20, 'local', 60, True, True, False)
    quiet = lambda m, bd=(): tc.task_clock(n, rows=[{'at': at(x), 'task': 'T20', 'phase': 'investigate', 'event': e, 'agent': 'a22'} for x, e in ((m + 1, 'start'), (m, 'end'))], board=list(bd))[0]
    assert (quiet(30)['stopped'], quiet(5)['stopped'], quiet(30, b('a22', 'other-item'))['stopped']) == (True, False, False)   # no board row, no open phase: quiet past 2 x idle.graceMinutes = finished; a live row under other items keeps 3 h


def test_task_clock_failed_name(clock):   # a hand call with a made-up task id that failed: no clock, and the agent's later calls are not its work
    from bossy.lib import task_clock as tc
    _, _, n, at = clock
    r = lambda m, t, e, rc=0, ag='main': {'at': at(m), 'task': t, 'phase': 'investigate', 'event': e, 'agent': ag, **({'rc': rc} if e == 'end' else {})}
    bad = [r(9, 'made-up', 'start'), r(8, 'made-up', 'end', 1), r(7, '', 'start'), r(6, '', 'end')]
    names = lambda rows, bd=(): [c['task'] for c in tc.task_clock(n, rows=rows, board=list(bd))]
    row = {'agent': 'main', 'items': '', 'status': 'working', 'joined': at(10), 'beat': at(0)}
    assert (names(bad), names(bad, [row]), names(bad + [r(5, 'made-up', 'start')])) == ([], ['made-up'], ['made-up'])   # on the board, or a call still open: a clock
    real = [r(50, 'T21', 'start')]
    one = lambda rows: [(c['task'], int(c['min']), int(c['nowMin'])) for c in tc.task_clock(n, rows=rows, board=[])]
    assert one(real + bad[:2]) == one(real) == [('T21', 50, 50)]   # the failed call leaves the agent's real clock as it was


def test_flags_live(clock):
    fl = clock[1]
    assert 'ACT TASK CLOCK T9: not merged at 110 min' in fl and 'T10' not in fl and 'T11' not in fl


def test_flags_merged_numeric(clock):
    fl = clock[1]
    assert 'T6' not in fl and 'TASK CLOCK task_123: not merged' in fl and 'TASK CLOCK task_124:' in fl


def test_flags_budget(clock):
    fl = clock[1]
    assert ('ACT TASK CLOCK task_123: not merged at 45 min (budget 30); now investigate 45 min, waits on decision d-9 (a7) => Answer decision d-9 now' in fl
            and '|| WATCH TASK CLOCK T3: investigating 9 min (time-box 8)' in fl
            and '|| WATCH TASK CLOCK T2: investigating 22 min (time-box 8)' in fl and fl.endswith('|| WATCH TASK CLOCK over target, no step stuck: 1 task(s): T1 40 min (build 5) => nothing: a stuck step rings by itself')
            and 'T4' not in fl and 'T5' not in fl), fl


def test_only_a_stuck_step_rings(kit_env):   # owner 2027-01-01: over the target is no alarm by itself, a step far over its usual time is
    from bossy.lib import supervise_tick as tk, task_clock as tc, util
    n = util.now()
    row = lambda m, t, p, e='start': {'at': (n - datetime.timedelta(minutes=m)).isoformat(), 'task': t, 'phase': p, 'event': e}
    stays = lambda p, mins, nxt: [r for i, m in enumerate(mins) for r in (row(900 + m, f'{p}{i}', p), row(900, f'{p}{i}', nxt))]
    lim = tc.step_limits(30, stays('local', [22] * 30, 'mr') + stays('code', [2] * 30, 'build') + stays('merge', [999] * 30, 'code') + stays('review', [50] * 19, 'merge'), n)
    assert lim == {'local': 44, 'code': 30, 'merge': 120}   # twice the usual time, never under the target or over 4 x it; too few stays: no row
    c = lambda t, now, m, total=60: {'task': t, 'agent': f'a-{t}', 'run': 'r', 'done': False, 'idle': False, 'min': total, 'mrAt': None, 'now': now, 'nowMin': m, 'spent': {}}
    flags = lambda *cs, limits=lim: list(tc.supervise_flags_task_clock(clock=list(cs), limits=limits))
    on = lambda fs: [(f['level'], f['what'].split(':')[0]) for f in fs]
    assert on(flags(c('T1', 'local', 44), c('T2', 'review', 30), c('T3', 'merge', 2260, 2300))) == [('ACT', 'TASK CLOCK T3'), ('ACT', 'TASK CLOCK T1'), ('ACT', 'TASK CLOCK T2')]   # stuck, however slow the step is
    calm = flags(c('T1', 'local', 43), c('T2', 'code', 29, 119))
    assert on(calm) == [('WATCH', 'TASK CLOCK over target, no step stuck')] and 'T2 119 min (code 29), T1 60 min (local 43)' in calm[0]['what']
    going_round = c('T5', 'build', 5, 120)   # short steps without end
    assert (on(flags(going_round)), on(flags({**going_round, 'mrAt': 'x'})), on(flags({**going_round, 'mrs': True}))) == ([('ACT', 'TASK CLOCK T5')], on(calm), on(calm))
    assert on(flags(c('T1', 'local', 30), limits={})) == [('ACT', 'TASK CLOCK T1')]   # no history yet: the target
    assert tk.ring_key(calm[0]) == tk.ring_key(flags(c('T4', 'code', 3))[0])   # one line, whoever is in it


def test_an_mr_known_only_from_the_track_counts(kit_env):
    from _kit import paths
    from bossy.lib import task_clock as tc, util
    n = util.now()
    at = lambda m: (n - datetime.timedelta(minutes=m)).isoformat()

    def levels(mins, now, track):
        set_json(paths.task_file('T30'), {'task': 'T30', 'schemaVersion': 1, 'track': track})
        rows = [{'at': at(m), 'task': 'T30', 'phase': p, 'event': e, 'agent': 'a30', 'rc': 0} for m, p, e in ((mins, 'code', 'start'), (now + 1, 'code', 'end'), (now, 'local', 'start'))]
        brd = [{'agent': 'a30', 'items': 'T30', 'status': 'working', 'joined': at(mins), 'beat': at(1)}]
        return [f['level'] for f in tc.supervise_flags_task_clock(clock=tc.task_clock(n, rows=rows, board=brd), limits={'local': 20}, at=n)]
    has = {'mrs': ['r!1']}
    assert (levels(240, 3, {}), levels(240, 3, has), levels(25, 22, {}), levels(25, 22, has)) == (['ACT'], ['WATCH'], ['ACT'], [])


# ---- owner 2026-12-08: an agent waiting on a gated check is told to do its independent steps meanwhile
def test_gate_wait_go_on(kit_env):
    from bossy.lib.task_clock import clock_move
    from bossy.lib.supervise_resources import gate_queue_flags
    mv = [clock_move({'task': 'T1', 'agent': 'a1', 'now': n}, []) for n in ('build', 'local', 'code')]
    assert ['SendMessage a1: do every step that does not need this result' in m['move'] for m in mv] == [True, True, False], mv
    n = datetime.datetime.now()
    q = lambda o, m: {'owner': o, 'kind': 'maven', 'since': (n - datetime.timedelta(minutes=m)).isoformat()}
    wait, fl = gate_queue_flags([q('a1', 40), q('a2', 11), q('lane rm-1', 20), q('a2', 12), q('a3', 5)], n)
    got = [(f['level'], f['what'], 'SendMessage ' in f['action']) for f in fl]
    assert (wait, got) == (40, [('ACT', 'gate: a1 maven has waited 40 min', True), ('WATCH', 'gate: a2 maven queued 12 min', True)]), got
    from _kit import paths   # agents of one session share a harness name: the move names the transcript's agent id (learny-5 p5)
    set_json(osp.join(paths.kit_path('board', create=True), 'k9-s.json'), {'agent': 'k9', 'session': 'k9-s', 'status': 'working', 'transcript': 'x/subagents/agent-a0123456789abcd.jsonl'})
    set_json(osp.join(paths.kit_path('board'), 'w9-s.json'), {'agent': 'w9', 'session': 'w9-s', 'status': 'working', 'transcript': 'x/subagents/workflows/wf_1/agent-a0123456789abce.jsonl'})
    assert 'SendMessage a0123456789abcd (k9): time-box over' in clock_move({'task': 'T1', 'agent': 'k9', 'now': 'code'}, [])['move']
    assert clock_move({'task': 'T1', 'agent': 'w9', 'now': 'code'}, [])['move'].startswith('bossy.py board msg -To w9 ')   # a workflow agent: never SendMessage by id


def test_land_wait_is_no_step_time(kit_env, monkeypatch):
    import json
    from _kit import gate
    from bossy.lib import kit_admin as ka, sessions, util
    with open(gate.lock_file(), 'w', encoding='utf-8') as fh:
        json.dump({'held': {'kit-land': {'lock': 'kit-land', 'agent': 'k1', 'session': 's1'}}, 'waiting': [{'lock': 'kit-land', 'agent': 'k2', 'session': 's2'}]}, fh)
    from _kit import paths
    now = paths.kit_stamp()
    ka.train_state(lambda s: s.update(boarded=[{'agent': 'k3', 'session': 's3', 'branch': 'kit/k3'}],
                                      trains=[{'id': 't', 'at': 't', 'branches': [{'agent': 'k4', 'session': 's4', 'result': 'LANDED', 'at': now}]}]))
    assert ka.land_waiting('k2', 's2') is True and ka.land_waiting('k3', 's3') is True and not ka.land_waiting('k1', 's1')   # the solo holder works
    assert ka.land_waiting('k4', 's4') == now   # landed: step time counts again from the train's word
    monkeypatch.setattr(util, 'fparam', lambda k, *a, **kw: 2.0)
    monkeypatch.setattr(util, 'checkpoint', lambda *a: {'updated': '2026-01-01T00:00:00Z'})
    m = {'agent': 'k2', 'joined': '2026-01-01T00:00:00Z', 'run': 'r'}
    assert sessions.step_age_handoff(m, 's2') is None and 'HANDOFF' in sessions.step_age_handoff(dict(m, agent='k1'), 's1')
    assert sessions.step_age_handoff(dict(m, agent='k4'), 's4') is None


def test_a_held_task_is_not_said_to_wait_for_an_armed_merge(kit_env):
    from _kit import paths
    from bossy.lib import task_clock, util
    set_json(paths.task_file('T1'), {'task': 'T1', 'track': {'holdPromotion': 'deferred items: finding-9'}})
    n = util.now()
    rows = [{'at': (n - datetime.timedelta(minutes=5)).isoformat(), 'task': 'T1', 'phase': 'merge', 'event': 'end', 'rc': 0}]
    c = task_clock.task_clock(n, rows=rows, board=[])[0]
    mv = task_clock.clock_move(c, [])
    assert mv['wait'] == 'hold' and 'deferred items: finding-9' in mv['move']
    assert task_clock.clock_move({**c, 'hold': ''}, [])['wait'] == 'merge'
