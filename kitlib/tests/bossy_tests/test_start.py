"""start (bossy/lib/start.py): area_state rebuilds each item's done steps from its task's MRs, the tracker and the tracking
store: merged, open, unknown (offline or an unreadable MR), done (tracker past dev); after a crash one ask, only the picks start; a cut run goes on;
the gate of every start line (bossy/lib/crash.py). The work record's cases: test_units.py. Usage: python -X utf8 kitlib/tests/kit_tests.py --area start.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os
import os.path as osp

import pytest

from _kit import jsonio, paths, proc
from bossy.lib import crash, launch, start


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


def _world(monkeypatch, mrs=(), status=(), trees=()):
    """What host, tracker and git say: {task: MR state}, {task: tracker status} (else in test), {area: its tree}."""
    from _kit import host, tracker
    from bossy.lib import track
    mrs, status, trees = dict(mrs), dict(status), dict(trees)
    monkeypatch.setattr(start, '_ONCE', {})
    monkeypatch.setattr(track, 'find_task_mrs', lambda t, *a, **k: [f'web!{t}'.replace('aaaa', '')] if t in mrs else [])
    monkeypatch.setattr(host, 'invoke', lambda v, a=None, **k: [] if v != 'mr.get' else {'state': mrs[f"aaaa{a['n']}"], 'title': f"aaaa{a['n']}", 'sha': 'abc', 'source_branch': f"f/{a['n']}"})
    monkeypatch.setattr(tracker, 'get_task', lambda t, fresh=False: {'status': status.get(t, 'in test')} if status.get(t) != 'gone' else None)
    monkeypatch.setattr(start, '_area_dirs', lambda ag, *a: [{'dir': 'D:/t', 'branch': 'f/x'}] if ag['id'] in trees else [])
    monkeypatch.setattr(start, '_tree', lambda w: next(iter(trees.values())) | w)


def _row(name, of, **k):
    jsonio.write_state(osp.join(paths.kit_path('board'), f's-{name}.json'), {'agent': name, 'type': 'devy', 'session': f's-{name}', 'run': of, 'status': 'left', 'joined': paths.kit_stamp(), 'beat': paths.kit_stamp(), **DEAD, **k})


def _done_at(**at):
    f = paths.kit_path('tracking', create=True)
    jsonio.write_state(f, {'tasks': {t: {'done': True, 'doneAt': x} for t, x in at.items()}})


def test_the_ask_never_names_finished_work(cut, capsys, monkeypatch):
    """The checkpoint, else host and tracker, the same rule as start -List: what is over, and each sign that it is not."""
    before, after = '2020-01-01T00:00:00.000Z', '2099-01-01T00:00:00.000Z'
    tree = {'read': True, 'dirty': 0, 'unpushed': '0', 'head': 'zzz', 'target': 'main', 'ahead': '0', 'last': ''}
    _world(monkeypatch, mrs={'aaaa0001': 'merged', 'aaaa0005': 'opened'}, status={'aaaa0007': 'in progress'}, trees={'a6': {**tree, 'unpushed': '2'}})
    cut_ = {'crashed': paths.kit_stamp()}
    for n, k in {1: {}, 3: cut_, 4: cut_, 5: {}, 6: {}}.items():   # a2: no agent of it ever joined
        _row(f'devy-a{n}', 'wave', **k)
    _row('devy-s', 'solo', items='aaaa0008', **cut_)
    _done_at(aaaa0002=after, aaaa0003=after, aaaa0004=before, aaaa0006=after, aaaa0008=after)
    over, open_ = ('a1', 'a2', 'a3', 'devy-s'), ('a4', 'a5', 'a6', 'a7', 'kitty-1')   # a4: cut in a later round; a5: its MR is open; a6: commits no MR has; a7: not in test
    line, = crash.lines()
    assert '6 unfinished task(s)' in line   # with the /testy run
    assert [a for a in (*over, *open_) if crash.held(a if '-' in a else f'devy-{a}')] == list(open_)
    out = _ask(capsys)[1]
    assert [f'aaaa000{n}' in out for n in range(1, 9)] == [False] * 3 + [True] * 4 + [False]
    start.start(list_=True)
    out = capsys.readouterr().out
    assert '3 of 7 area(s) done: a1, a2, a3;' in out and 'devy-s' not in out


OVER = {'read': True, 'dirty': 0, 'unpushed': '0', 'ahead': '0', 'head': 'zzz', 'branch': 'f/x', 'dir': 'D:/t'}
SIGNS = {'nothing': {}, 'an open MR that names no task': {'mr': {'title': 'follow-up'}, 'pin': True}, 'an open MR older than the run': {'mr': {'created_at': '2026-11-01T00:00:00Z'}, 'refs': ['web!9']},
         'an open MR behind the newest 100': {'mr': {'title': 'aaaa0001'}, 'open': True}, 'more open MRs than a page': {'mr': {'title': 'aaaa0001'}, 'pages': 2}, 'and a host that does not page': {'mr': {'title': 'aaaa0001'}, 'pages': 1},
         'failed testing': {'status': 'failed testing', 'mr': {'state': 'merged', 'title': 'aaaa0001'}, 'refs': ['web!9']}, 'paused': {'row': {'paused': 'x', 'joined': '2026-12-01T13:00:00Z'}},
         'a relaunch before its agent joined': {'since': '2026-12-02T00:00:00Z'}, 'a tree git cannot read': {'tree': {'read': False}}, 'a pushed commit no MR has': {'tree': {'ahead': '1'}}}


@pytest.mark.parametrize('sign', SIGNS)
def test_each_sign_that_work_is_left(kit_env, monkeypatch, sign):
    from _kit import config, host, tracker
    from bossy.lib import track
    k = {'since': '2026-12-01T00:00:00Z', 'status': 'in test', **SIGNS[sign]}
    mr = {'iid': 9, 'state': 'opened', 'source_branch': 'f/y', 'sha': 'abc', **k.get('mr', {})}
    conf = config.conf()
    mine = type('C', (), {'tracker_repos': ['web'], 'tracker_tag': '', '__getattr__': lambda s, n: getattr(conf, n)})()
    monkeypatch.setattr(start, 'config', type('M', (), {'conf': staticmethod(lambda: mine)}))
    monkeypatch.setattr(start, '_ONCE', {})
    monkeypatch.setattr(start, 'online', lambda *a, **kw: True)
    monkeypatch.setattr(host, 'host_project', lambda r, raw=False: f'g/{r}')
    monkeypatch.setattr(track, 'proj_path', lambda r: f'g/{r}')
    searched, full = [], [{'iid': i} for i in range(100, 200)]
    monkeypatch.setattr(track, 'find_task_mrs', lambda t, repos=None, recent=False: k.get('refs', []) if recent else searched.append(t) or ['web!9'])
    opened = lambda pg: [mr] if k.get('open') or k.get('pages') == 2 and pg == 2 else full if k.get('pages') else []
    monkeypatch.setattr(host, 'invoke', lambda v, a=None, **kw: mr if v == 'mr.get' else opened(a.get('page', 1)) if a.get('state') == 'opened' else [])
    monkeypatch.setattr(tracker, 'get_task', lambda t, fresh=False: {'status': k['status'], 'description': 'Testing doc: https://d/x'})
    monkeypatch.setattr(tracker, 'get_comments', lambda *a, **kw: [])
    monkeypatch.setattr(tracker, 'status_is', lambda s, logical, scope='': s == 'in test')
    monkeypatch.setattr(jsonio, 'read_tracking', lambda strict=False: {'tasks': {'aaaa0001': {'mrs': ['web!9'], 'done': True, 'doneAt': '2026-12-01T12:00:00Z'}}})
    ag, trees = {'id': 'a1', 'items': 'aaaa0001 x, aaaa0002 y' if k.get('pin') else 'aaaa0001 x'}, [{**OVER, **k['tree']}] if 'tree' in k else []
    st = start.area_state(ag, ['https://gitlab.com/g/web/-/merge_requests/9'] if k.get('pin') else [], trees, '2026-12-01T00:00:00Z', recent=True)
    assert bool(searched) == (k.get('pages') == 1)   # about 10 s a task: only where the open list cannot be read to its end
    if k.get('pin'):
        assert st['unmerged'] and st['mrs'] == []   # else it is another case
    row = {'agent': 'devy-a1', 'status': 'left', 'joined': '2026-12-01T01:00:00Z', 'beat': '2026-12-01T02:00:00Z', **k.get('row', {})}
    assert start.is_finished('buildy.js', ag, {}, [row], k['since'], trees, st) is (sign == 'nothing')


@pytest.mark.real
def test_a_tree_cut_inside_a_rebase_is_seen(kit_env, monkeypatch, tmp_path):
    from _kit import config
    from helpers import repo
    d, conf = tmp_path / 'wts' / 'a1-x', config.conf()
    d.mkdir(parents=True)
    (d / 'a.py').write_text('one\n', encoding='utf-8')
    repo(str(d))
    mine = type('C', (), {'worktree_roots': [str(tmp_path / 'wts')], '__getattr__': lambda s, n: getattr(conf, n)})()
    monkeypatch.setattr(start, 'config', type('M', (), {'conf': staticmethod(lambda: mine)}))
    trees = lambda: [start._tree(w) for w in start._area_dirs({'id': 'a1', 'items': 'aaaa0001 x'}, [], {}, False)]
    proc.git_out(str(d), 'checkout', '-q', '--detach')
    assert trees() == []   # an idle slot
    (d / 'a.py').write_text('two\n', encoding='utf-8')
    assert [(t['branch'], t['dirty'], t['read']) for t in trees()] == [('', 1, True)]
    (d / '.git' / 'index').write_bytes(b'0' * 40)
    assert [t['read'] for t in trees()] == [False]


def test_tasks_are_read_side_by_side(cut, monkeypatch):
    import threading
    from _kit import tracker
    _world(monkeypatch)
    all_, met = threading.Barrier(3, timeout=10), []
    monkeypatch.setattr(tracker, 'get_task', lambda t, **k: all_.wait() and None or met.append(t) or 1 / 0)   # what fails here fails again where it is used
    start._warm(['a', 'b', 'c'])
    assert sorted(met) == ['a', 'b', 'c']


def test_a_check_out_of_time_goes_on_where_it_stopped(cut, capsys, monkeypatch):
    """Every area gets its turn, what was not reached is not in the questions, work cut meanwhile stays, a late thread writes in no memo but its own."""
    import time
    from _kit import tracker
    _world(monkeypatch, status={f'aaaa000{n}': 'in progress' for n in range(1, 8)})
    slow = tracker.get_task
    monkeypatch.setattr(tracker, 'get_task', lambda t, **k: time.sleep(0.25) or slow(t))
    i = crash.refresh()['id']
    start.start(ask=i, max_seconds=0.9)   # the reads side by side, then area by area
    out = capsys.readouterr().out
    assert 'more not checked' in out and 'aaaa0001' in out and 'aaaa0007' not in out
    fin = start.finished

    def meanwhile(us, seconds, hours=168):
        if not osp.exists(osp.join(paths.kit_path('board'), 's-devy-late.json')):
            _row('devy-late', 'late', items='aaaa0009', crashed=paths.kit_stamp())
            crash.refresh()   # another process asks about it
        return fin(us, seconds, hours)
    monkeypatch.setattr(start, 'finished', meanwhile)
    for _ in range(15):
        start._ONCE.clear()
        line, = crash.lines(seconds=0.9)
        assert not [u for u in crash._asks()[0]['units'] if u.get('gone')]
        time.sleep(0.4)
        assert start._ONCE == {}
        if 'not checked' not in line:
            break
    assert 'not checked' not in line


@pytest.mark.parametrize('why', ['offline', 'tracker', 'host', 'slow'])
def test_work_nobody_could_check_counts_as_unfinished(cut, capsys, monkeypatch, why):
    import threading, time
    from _kit import host, tracker
    from bossy.lib import track
    _world(monkeypatch, status={f'aaaa000{n}': 'gone' for n in range(1, 8)} if why == 'tracker' else {})
    for n in range(1, 8):
        _row(f'devy-a{n}', 'wave')
    hang = threading.Event()

    def fails(*a, **k):
        host._fail('one repo is down')
        host.LAST_FAILED = False   # the next one answers
        return []
    if why == 'offline':
        monkeypatch.setattr(start, 'online', lambda: False)
    elif why == 'host':
        monkeypatch.setattr(track, 'find_task_mrs', fails)
    elif why == 'slow':
        monkeypatch.setattr(tracker, 'get_task', lambda *a, **k: hang.wait(20) and {})
    t0 = time.monotonic()
    line, = crash.lines(seconds=0.5 if why == 'slow' else 20)
    hang.set()
    assert '9 unfinished task(s)' in line and time.monotonic() - t0 < 10
    assert ('not checked' in line and 'aaaa' not in line) if why == 'slow' else 'aaaa0001' in line


def test_an_ask_left_with_finished_work_only_closes_itself(cut, capsys, monkeypatch):
    for d in ('launches', 'board'):
        for f in os.listdir(paths.kit_path(d)):
            os.remove(osp.join(paths.kit_path(d), f))
    _world(monkeypatch, status={'aaaa0008': 'in progress'})
    _row('devy-s', 'solo', items='aaaa0008', crashed=paths.kit_stamp())
    _done_at(aaaa0008='2099-01-01T00:00:00.000Z')
    assert '1 unfinished' in crash.lines()[0]
    i = crash.refresh()['id']
    _world(monkeypatch)   # it was merged and closed meanwhile
    assert start.start(ask=i) == 1 and 'AskUserQuestion' not in capsys.readouterr().out
    with open(osp.join(paths.kit_path('decisions'), f'{i}.json'), encoding='utf-8') as h:
        o = json.load(h)
    assert o['status'] == 'withdrawn' and 'moot' in o['withdrawnWhy'] and not {'answer', 'by', 'answeredAt'} & set(o)
    assert crash.lines() == [] and crash.refresh() is None and not crash.held('devy-s')   # no second ask about it
