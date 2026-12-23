"""stops (_kit/stops.py): every outward write refused under a stop, a stop between check and act, a broken stop file, units by task, branch, MR and run. Usage: python -X utf8 kitlib/tests/kit_tests.py --area stops. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json

import pytest

from _kit import adapters, jsonio, paths, stops


@pytest.fixture
def fake(kit_env, monkeypatch):
    """Fake adapters for every kind that writes outside; the verbs that ran."""
    ran = []
    for kind in adapters.READS:
        monkeypatch.setitem(adapters.ADAPTERS.setdefault(kind, {}), 'fk', {'*': lambda a, v: ran.append(v) or v})
    for k in ('KIT_RUN', 'KIT_AGENT'):
        monkeypatch.delenv(k, raising=False)
    return ran


def _verbs():
    with open(paths.osp.join(paths.KITLIB, 'crafty', 'parity.json'), encoding='utf-8') as fh:
        reg = json.load(fh)['adapters']
    for kind in ('tracker', 'git-host', 'ci', 'deploy-kind'):
        for v in f"{reg[kind].get('verbs') or ''} {reg[kind].get('caps') or ''}".split():
            yield kind, v


def test_stop_all_lets_reads_through_and_refuses_every_write(fake):
    s = stops.add_stop('all', word='stop')
    wrote = 0
    for kind, v in _verbs():
        if v in adapters.READS[kind]:
            adapters.invoke(kind, 'fk', v, {'id': 'T1'})
        else:
            wrote += 1
            with pytest.raises(stops.Stopped, match=s['id']):
                adapters.invoke(kind, 'fk', v, {'id': 'T1'})
    assert wrote > 12 and all(any(v in r for r in adapters.READS.values()) for v in fake)
    assert stops.push('.', 'origin', 'x', branch='x').code == 1
    stops.clear_stops([s['id']])
    assert adapters.invoke('tracker', 'fk', 'comment', {'id': 'T1'}) == 'comment'


def test_stop_of_a_task_or_run_covers_its_work_only(fake, monkeypatch):
    jsonio.write_state(paths.task_file('T1'), {'task': 'T1', 'track': {'mrs': ['web!7']}})
    a, b = stops.add_stop('task', 'T1'), stops.add_stop('run', 'kitty-x', branches=['f/y'])
    for who, hit in (({'task': 't1'}, a), ({'mr': 'grp/web!7'}, a), ({'branch': 'kit/kitty-x'}, b), ({'run': 'kitty-x'}, b), ({'branch': 'f/y'}, b), ({'task': 'T2'}, None), ({'run': 'other'}, None)):
        got = stops.stop_for(**who)
        assert (got or {}).get('id') == (hit or {}).get('id'), who
    line = stops.refusal(stops.stop_for(branch='somebody'), 'push x')   # names no unit: refused, with every open stop, its lift command and the way for other work
    assert all(x in line for x in (a['id'], b['id'], 'bossy.py start -Task T1', 'bossy.py start -Run kitty-x', 'KIT_RUN='))
    monkeypatch.setenv('KIT_RUN', 'other')
    assert not stops.stop_for(branch='somebody')
    monkeypatch.delenv('KIT_RUN')
    assert [s['id'] for s in stops.clear_stops([a['id']])] == [b['id']] and stops.stop_for(run='kitty-x')
    assert stops.add_stop('task', 'T3')['id'] == 'stop-3'


def test_a_stop_between_check_and_act_sees_the_write_under_way(fake):
    with stops.acting('push x', task='T1'):
        s = stops.add_stop('task', 'T1')
        assert [m['what'] for m in stops.in_flight(s)] == ['push x'] and not stops.in_flight({'scope': 'task', 'name': 'T9'})
    assert not stops.in_flight(s)
    with pytest.raises(stops.Stopped), stops.acting('push x', task='T1'):
        raise AssertionError('acted under a stop')


@pytest.fixture
def crew(fake, monkeypatch):
    """Two agents of run r1, one on each task; both tasks' MRs set to merge when green; no real host, build or launch record."""
    from bossy.lib import launch, release_cleanup, stop
    calls = []
    monkeypatch.setattr(stop.host, 'invoke', lambda v, a, **k: calls.append((v, f"{a['repo']}!{a['n']}")))
    monkeypatch.setattr(stop.host, 'LAST_FAILED', False)
    monkeypatch.setattr(launch, 'stopped_runs', lambda **k: [])
    monkeypatch.setattr(release_cleanup, 'stop_agent_builds', lambda *a: [])
    for n, t in ((1, 'abc12345'), (2, 'def67890')):
        jsonio.write_state(paths.osp.join(paths.kit_path('board', create=True), f's{n}.json'), {'agent': f'devy-{n}', 'type': 'devy', 'session': f's{n}', 'run': 'r1', 'status': 'working', 'items': f'{t} login', 'beat': paths.kit_stamp()})
    jsonio.update_tracking(lambda t: t.update(tasks={'abc12345': {'mrs': ['web!7']}, 'def67890': {'mrs': ['web!8']}}, automerge={'grp/web!7': {'sha': 'x'}, 'grp/web!8': {'sha': 'y'}}))
    return calls


def test_stop_and_start_verbs_of_one_task(crew, capsys):
    from bossy.lib import stop, util
    assert stop.stop(task='abc12345', word='wait for me', wait=0) == 0
    out = capsys.readouterr().out
    assert crew == [('mr.unauto', 'grp/web!7')] and list(jsonio.read_tracking()['automerge']) == ['grp/web!8']
    assert all(x in out for x in ('STOPPED stop-1 (task abc12345', 'wait for me', 'merge when green taken back: grp/web!7', 'bossy.py start -Task abc12345'))
    assert util.active_pause('r1', 'devy-1') and not util.active_pause('r1', 'devy-2')   # one run, two tasks
    stops.add_stop('all')
    assert stop.start(task='abc12345') == 1 and 'bossy.py start -All' in capsys.readouterr().out and len(stops.stops()) == 2   # the wider stop holds, the narrow one keeps what it took back
    stops.clear_stops(['stop-2'])
    assert stop.start(list_=True) == 0 and 'stop-1 (task abc12345' in capsys.readouterr().out
    assert stop.start(task='abc12345') == 0 and stops.stops() == []
    out = capsys.readouterr().out
    assert 'STARTED: stop-1' in out and 'set it again after a look at the head' in out and "board join -Agent devy-1 -Run 'r1' -Resume" in out
    assert crew == [('mr.unauto', 'grp/web!7')]   # start sends nothing: no merge, no deploy
    assert stop.stop() == 2 and stop.start() == 2


def test_a_stopped_agent_leaves_with_its_place_and_no_launch_starts(crew, capsys, tmp_path):
    from bossy.lib import board, launch, stop
    cf = paths.checkpoint_file('devy-1', 'r1', write=True)
    jsonio.write_state(cf, {'agent': 'devy-1', 'run': 'r1', 'next': 'review'})
    stop.stop(task='abc12345', wait=0)
    capsys.readouterr()
    arg = {'session': 's1', 'agent': '', 'run': '', 'status': '', 'force': False, 'handoff': '', 'reason': ''}
    assert board._leave(arg, board.board_dir(), 90) == 0 and 'under a stop' in capsys.readouterr().out
    assert not jsonio.read_json(cf).get('done')
    f = tmp_path / 'args.json'
    f.write_text(json.dumps({'run': 'r2', 'agents': [{'items': 'abc12345 login'}]}), encoding='utf-8')
    assert launch._launch_self('buildy.js', 'r2', str(f), '', '', '', '', False, False) == 1 and 'STOPPED: launch of r2' in capsys.readouterr().out


def test_a_stop_holds_deploys_docs_and_pushes_of_its_work(crew, monkeypatch):
    from bossy.lib import util
    from pokey.lib import deployed
    seen = []
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('deploy-kind', {}), 'fk', {v: lambda a, v: seen.append((v, paths.os.environ.get('KIT_RUN'))) or {'id': 1} for v in ('deploy', 'restart', 'isRunning')})
    d = {'kind': 'fk', 'target': 'stg'}
    s = stops.add_stop('task', 'abc12345')
    got = deployed.run_deploy_kind(d, 'deploy', {'mrs': ['web!7']})
    assert got['notStarted'] and 'STOPPED' in got['note'] and not seen
    assert deployed.run_deploy_kind(d, 'deploy', {'mrs': ['web!8']}) == {'id': 1} and seen == [('deploy', 'deploy-stg')]   # its child pushes under this name
    assert 'KIT_RUN' not in paths.os.environ and deployed.run_deploy_kind(d, 'isRunning')
    with pytest.raises(stops.Stopped):
        deployed.run_deploy_kind(d, 'restart')
    assert deployed.cmd_deploy({'d': {**d, 'command': {'deploy': 'x'}}, 'mrs': ['web!7']})['notStarted']
    monkeypatch.setitem(adapters.ADAPTERS['deploy-kind']['fk'], 'deploy', lambda a, v: adapters.invoke('tracker', 'fk', 'comment', {'id': 'abc12345'}))
    with pytest.raises(stops.Stopped):   # stopped half way: never "not started"
        deployed.run_deploy_kind(d, 'deploy', {'mrs': ['web!8']})
    r = util.git('push', 'origin', 'x', cwd='.')
    assert r.code == 1 and s['id'] in r.err


def test_a_stop_holds_the_mrs_a_deploy_merge_or_pick_carries(crew, monkeypatch, capsys):
    from bossy.lib import deploy_merge as dm
    monkeypatch.setenv('KIT_RUN', 'opsy-1')   # named, so only the MRs tie it to the stopped task
    s = stops.add_stop('task', 'abc12345')
    for verb in (dm.deploy_merge, dm.deploy_pick):   # refused before the checkout is read or the word is used
        assert verb(repo='no-such-checkout', to='stg', mrs=['web!8', 'web!7']) == 1 and s['id'] in capsys.readouterr().out
    ran = []

    @stops.carries_mrs('ship')
    def ship(*, mrs=None):
        ran.append('begun')
        stops.add_stop('task', 'def67890')   # it comes while the verb waits for green
        adapters.invoke('git-host', 'fk', 'mr.merge', {'repo': 'web', 'n': '99'})   # the deploy MR: no task of its own
        ran.append('merged')
    assert ship(mrs=['web!8']) == 1 and ran == ['begun'] and 'STOPPED: git-host mr.merge' in capsys.readouterr().out
    assert not stops._MRS


@pytest.mark.parametrize('damage', ['nul', 'gone'])
def test_a_broken_stop_file_stops_everything_until_start_all(fake, damage):
    a = stops.add_stop('task', 'T1')
    stops.add_stop('task', 'T2')
    f = paths.kit_path('stops')
    if damage == 'gone':
        paths.os.remove(f)
    else:
        with open(f, 'wb') as fh:
            fh.write(b'\0' * 40)
    assert stops.stop_for(run='other')['id'] == stops.BROKEN
    stops.clear_stops([a['id']])   # a narrower start does not end it
    assert stops.stop_for(run='other')['id'] == stops.BROKEN
    stops.clear_stops([s['id'] for s in stops.stops()])
    assert stops.stops() == []
