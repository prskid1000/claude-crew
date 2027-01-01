"""stops (_kit/stops.py): every outward write refused under a stop, a stop between check and act, a broken stop file, units by task, branch, MR and run. Usage: python -X utf8 kitlib/tests/kit_tests.py --area stops. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, time

import pytest

from _kit import adapters, jsonio, paths, stops


@pytest.fixture
def fake(kit_env, monkeypatch):
    """Fake adapters for every kind that writes outside; the verbs that ran."""
    ran = []
    for kind in adapters.READS:
        monkeypatch.setitem(adapters.ADAPTERS.setdefault(kind, {}), 'fk', {'*': lambda a, v: ran.append(v) or v})
    for k in ('KIT_RUN', 'KIT_AGENT', 'CLAUDE_AGENT'):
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
    with pytest.raises(stops.Stopped):   # `dependencies` reads, but sets the links it is given
        adapters.invoke('tracker', 'fk', 'dependencies', {'id': 'T1', 'on': ['T2']})
    with pytest.raises(stops.Stopped):   # and removes the ones in off
        adapters.invoke('tracker', 'fk', 'dependencies', {'id': 'T1', 'off': ['T2']})
    stops.clear_stops([s['id']])
    assert adapters.invoke('tracker', 'fk', 'comment', {'id': 'T1'}) == 'comment'


def test_a_stop_by_kit_key_covers_the_native_id_and_back(fake):
    jsonio.write_state(paths.osp.join(paths.kit_path('cache', create=True), 'task-keys.json'), {'WEB-LOG-001': '86abc1'})
    for name in ('WEB-LOG-001', '86abc1'):
        s = stops.add_stop('task', name)
        for a in ({'id': '86abc1'}, {'parent': '86abc1'}, {'key': 'WEB-LOG-001'}):
            with pytest.raises(stops.Stopped):
                adapters.invoke('tracker', 'fk', 'describe', a)
        assert adapters.invoke('tracker', 'fk', 'describe', {'id': '86zzz9'})
        stops.clear_stops([s['id']])


def test_a_refusal_with_network_words_is_never_queued(fake):
    from _kit import tracker
    stops.add_stop('task', 'T1', word='the network is down, connection reset all day')
    with pytest.raises(stops.Stopped):
        tracker.write('comment', 'T1', 'hello', lambda: adapters.invoke('tracker', 'fk', 'comment', {'id': 'T1'}))
    assert not paths.osp.exists(paths.kit_path('outbox'))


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


def test_a_stop_between_check_and_act_sees_the_write_under_way(fake, monkeypatch):
    with stops.acting('push x', task='T1'):
        s = stops.add_stop('task', 'T1')
        assert [m['what'] for m in stops.in_flight(s)] == ['push x'] and not stops.in_flight({'scope': 'task', 'name': 'T9'})
    assert not stops.in_flight(s)
    with pytest.raises(stops.Stopped), stops.acting('push x', task='T1'):
        raise AssertionError('acted under a stop')
    stops.clear_stops([s['id']])
    monkeypatch.setenv('KIT_RUN', 'r1')
    with stops.acting('comment', task='T9'):   # the run only this process knows is in its mark
        monkeypatch.delenv('KIT_RUN')
        assert stops.in_flight({'scope': 'run', 'name': 'r1'})
    f = paths.osp.join(stops.marks(), '999999-0.json')   # a killed verb: its child may still push
    jsonio.write_atomic(f, json.dumps({'what': 'push y', 'pid': 999999, 'start': 'x', 'who': {'tasks': ['t1']}}))
    assert [m['dead'] for m in stops.in_flight({'scope': 'task', 'name': 'T1'})] == [True]
    paths.os.utime(f, (1, 1))
    assert not stops.in_flight({'scope': 'task', 'name': 'T1'}) and not paths.osp.exists(f)
    jsonio.write_atomic(f, json.dumps({'what': 'deploy z', 'pid': 999999, 'start': 'x', 'who': {'tasks': ['t1']}}))
    paths.os.utime(f, (1, 1))   # it had worked for long when it was killed: the 10 minutes start now
    assert stops.in_flight({'scope': 'task', 'name': 'T1'}) and paths.osp.exists(f)


def test_an_agent_without_a_board_row_is_named_by_its_run(fake, monkeypatch):
    stops.add_stop('task', 'T1')
    assert stops.stop_for(agent='opsy-9')
    monkeypatch.setenv('KIT_RUN', 'other')
    assert not stops.stop_for(agent='opsy-9')


def test_the_live_stop_file_is_out_of_reach_of_tests():
    assert not paths.same(paths.osp.dirname(stops._file()), paths.osp.dirname(paths.kit_path('stops', kit=paths.main_clone())))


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


def test_stop_and_start_verbs_of_one_task(crew, capsys, monkeypatch):
    from _kit import log
    from bossy.lib import board, start, stop, util
    monkeypatch.setitem(log.CALL, 'who', {'run': 'other-run', 'agent': '', 'task': ''})   # the command line's own names are not the MRs'
    jsonio.write_state(paths.osp.join(paths.kit_path('launches', create=True), 'o.json'), {'runId': 'o', 'script': 'buildy.js', 'args': {'run': 'other-run'}, 'at': paths.kit_stamp()})
    assert stop.stop(run='other-run', wait=0) == 0 and crew == [] and len(jsonio.read_tracking()['automerge']) == 2
    stops.clear_stops(['stop-1'])
    monkeypatch.setitem(log.CALL, 'who', {'run': '', 'agent': '', 'task': 'abc12345'})
    capsys.readouterr()
    assert stop.stop(task='abc12345', word='wait for me', wait=0) == 0
    out = capsys.readouterr().out
    assert crew == [('mr.unauto', 'grp/web!7')] and list(jsonio.read_tracking()['automerge']) == ['grp/web!8']
    assert all(x in out for x in ('STOPPED stop-2 (task abc12345', 'wait for me', 'merge when green taken back: grp/web!7', 'bossy.py start -Task abc12345'))
    assert util.active_pause('r1', 'devy-1') and not util.active_pause('r1', 'devy-2')   # one run, two tasks
    stops.add_stop('all')
    assert start.start(task='abc12345') == 1 and 'bossy.py start -All' in capsys.readouterr().out and len(stops.stops()) == 2   # the wider stop holds, the narrow one keeps what it took back
    stops.clear_stops(['stop-3'])
    assert start.start(list_=True) == 0 and 'stop-2 (task abc12345' in capsys.readouterr().out
    assert start.start(task='abc12345') == 0 and stops.stops() == []
    out = capsys.readouterr().out
    assert 'STARTED: stop-2' in out and 'set it again after a look at the head' in out and "board join -Agent devy-1 -Run 'r1' -Resume" in out
    assert crew == [('mr.unauto', 'grp/web!7')]   # start sends nothing: no merge, no deploy
    assert stop.stop() == 2 and start.start() == 2
    monkeypatch.setitem(log.CALL, 'who', None)
    monkeypatch.setenv('KIT_RUN', 'r9')   # typed in the shell of another run, which has its own stop: not this task's
    r9 = stops.add_stop('run', 'r9')
    assert start.start(task='zzz00000') == 0 and not util.active_pause('', 'opsy-3')
    stops.clear_stops([r9['id']])
    monkeypatch.delenv('KIT_RUN')
    capsys.readouterr()
    assert start.start(task='abc12345') == 0 and 'devy-1 still runs' in capsys.readouterr().out   # never stopped, still beating: no second copy
    cf = paths.checkpoint_file('devy-2', 'r1', write=True)   # agents started one by one: no launch record
    jsonio.write_state(cf, {'agent': 'devy-2', 'run': 'r1', 'next': 'review'})
    stop.stop(run='r1', wait=0)
    capsys.readouterr()
    assert start.start(run='r1') == 0
    out = capsys.readouterr().out
    assert "board join -Agent devy-2 -Run 'r1' -Resume" in out and 'devy-1' not in out.split('cleared')[1]   # devy-1 has no open checkpoint
    old = dict(jsonio.read_json(paths.osp.join(paths.kit_path('board'), 's2.json')), beat='2026-01-01T10:00:00Z')
    jsonio.write_state(paths.osp.join(paths.kit_path('board'), 's2.json'), old)
    jsonio.write_state(paths.osp.join(paths.kit_path('board'), 's3.json'), {**old, 'agent': 'revy-3', 'type': 'revy', 'session': 's3', 'beat': '2026-01-01T11:00:00Z'})
    jsonio.write_state(paths.checkpoint_file('revy-3', 'r1', write=True), {'agent': 'revy-3', 'run': 'r1', 'next': 'none', 'done': True})
    for scope in ({'run': 'r1'}, {'task': 'def67890'}):   # a long stop; a reviewer of the task finished later
        stop.stop(**scope, wait=0)
        capsys.readouterr()
        assert start.start(**scope) == 0
        out = capsys.readouterr().out
        assert '-Agent devy-2' in out and 'revy-3' not in out, scope
    row = lambda n, **k: jsonio.write_state(paths.osp.join(paths.kit_path('board'), f's{n}.json'), {**old, 'agent': f'devy-{n}', 'session': f's{n}', **k})
    row(4, beat='2026-01-01T10:30:00Z')   # on the task, no checkpoint yet
    for k, two in (({}, True), ({'handoffBrief': 'x'}, False)):   # both work on it; devy-2 handed over to devy-4
        row(2, **k)
        assert start.start(task='def67890') == 0
        out = capsys.readouterr().out
        assert '-Agent devy-4' in out and ('-Agent devy-2' in out) is two, k
    ago = lambda h: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - h * 3600))
    live = {**old, 'holderPid': paths.os.getpid()}
    own, other = {'scope': 'run', 'name': 'r1', 'at': ago(10)}, {'scope': 'run', 'name': 'r2', 'at': ago(0)}
    for beat, mine, warned in ((ago(0.02), [dict(own, at=ago(0.01))], True), (ago(5), [own, other], True), (ago(20), [own, other], False)):   # silent since just before the stop; beat after its own stop; long silent
        out = '\n'.join(start._agent_lines([{**live, 'beat': beat}], mine))
        assert ('may still run' in out) is warned and '-Agent devy-2' in out, beat
    jsonio.write_state(paths.checkpoint_file('devy-2', 'r2', write=True), {'agent': 'devy-2', 'run': 'r2', 'next': 'tests'})   # one agent name, two runs: each its line
    out = '\n'.join(start._agent_lines([{**old, 'run': 'r2', 'session': 's9'}, old], [own]))
    assert "-Run 'r1'" in out and "-Run 'r2'" in out
    monkeypatch.setattr(board, '_tx_moved', lambda b: True)   # silent for long, its transcript still moves
    assert 'may still run' in '\n'.join(start._agent_lines([{**live, 'beat': ago(20)}], [own]))
    monkeypatch.setattr(board, '_rejoined', lambda b: True)   # its work goes on under a newer row
    assert start._agent_lines([{**live, 'beat': ago(20)}], [own]) == []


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
    f.write_text(json.dumps({'run': 'r2', 'agents': [{'id': 'A', 'items': 'abc12345 login'}, {'id': 'B', 'items': 'abc67890 menu'}]}), encoding='utf-8')
    assert launch._launch_self('buildy.js', 'r2', str(f), '', '', '', '', False, False) == 1 and 'Only A is stopped: launch the other areas without it' in capsys.readouterr().out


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


@pytest.mark.real
def test_stopped_work_inside_a_deploy_head(crew, monkeypatch, tmp_path, capsys):
    """A real repo: main holds the stopped task's merged MR, no route ships it (deploy branch, tag, a pick with or without its trailer) until it is live."""
    from _kit.proc import ExeResult
    from helpers import git
    from bossy.lib import deploy_merge as dm, deploys, util
    from pokey.lib import deployed
    monkeypatch.setenv('KIT_RUN', 'opsy-1')
    git(tmp_path, 'init', '-q', '--bare', 'o.git')
    git(tmp_path, 'init', '-q', '-b', 'main', 'web')
    w = str(tmp_path / 'web')

    def commit(name):
        (tmp_path / 'web' / name).write_text(name, encoding='utf-8')
        git(w, 'add', '-A'), git(w, 'commit', '-q', '-m', name)
        return git(w, 'rev-parse', 'HEAD').stdout.strip()
    commit('base'), git(w, 'remote', 'add', 'origin', str(tmp_path / 'o.git')), git(w, 'push', '-q', 'origin', 'main', 'main:stg'), commit('other')
    c7 = commit('seven')
    git(w, 'push', '-q', 'origin', 'main'), git(w, 'fetch', '-q', 'origin')
    mr = {'state': 'merged', 'squash_commit_sha': c7}
    monkeypatch.setattr(dm.khost, 'invoke', lambda v, a, **k: mr)
    s = stops.add_stop('task', 'abc12345')   # no mrs in the stop: web!7 is found by its task
    inside = lambda head: dm.stopped_inside(w, 'web', head, 'origin/stg')
    tag = lambda: dm._tag(w, {'tag': 'stg-{n}'}, 'main', 'origin/main', 'stg', True, dict(repo=w, rc={'name': 'web'}, env_name='stg', to='', decision='', ha={}))
    monkeypatch.setattr(dm, 'deploy_word', lambda *a, **k: ('WORD config', ''))
    assert 'web!7' in inside('origin/main') and not inside('origin/main~1')
    assert tag() == 1 and 'web!7' in capsys.readouterr().out
    commit('later'), git(w, 'push', '-q', 'origin', 'main')
    assert tag() == 1 and 'web!7' in capsys.readouterr().out and not git(w, 'ls-remote', '--tags', 'origin').stdout   # the refused tag, left here, is not live
    for br, x in (('p1', ['-x']), ('p2', [])):
        git(w, 'checkout', '-q', '-b', br, 'origin/stg'), git(w, 'cherry-pick', *x, c7)
        assert 'web!7' in inside(br), br
    with monkeypatch.context() as mp:   # the exclusion check fetches: its MR is taken back on main in between, the tag still holds it
        git(w, 'checkout', '-q', 'main'), git(w, 'update-ref', 'refs/remotes/origin/clean', 'main~2')
        mp.setattr(dm, '_late_no', lambda c, ref: git(w, 'update-ref', 'refs/remotes/origin/moving', 'refs/remotes/origin/clean') and '')
        git(w, 'update-ref', 'refs/remotes/origin/moving', 'main')
        assert dm._tag(w, {'tag': 'stg-{n}'}, 'main', 'origin/moving', 'stg', True, dict(repo=w, rc={'name': 'web'}, env_name='stg', to='', decision='', ha={})) == 1 and 'web!7' in capsys.readouterr().out
    c = dict(repo=w, rc={'name': 'web', 'ci': {'mrPipelines': False}}, ha={'repo': 'web'}, to='stg', from_='main', dmm='merge', dmm_text='', wait_minutes=0, env_name='stg', decision='', agent='', heads={})
    asked, head = [], git(w, 'rev-parse', 'p1').stdout.strip()
    heads = {'900': head, '901': git(w, 'rev-parse', 'origin/stg').stdout.strip(), '902': 'e' * 40}
    monkeypatch.setattr(dm.khost, 'invoke', lambda v, a, **k: asked.append(v) or ({'state': 'opened', 'sha': heads[a['n']], 'detailed_merge_status': 'mergeable'} if a.get('n') in heads else mr))
    assert dm._merge_on_green(c, '900', 'web!900', None, '') == 1 and 'web!7' in capsys.readouterr().out and 'mr.merge' not in asked   # the pick MR named by hand
    assert dm._merge_on_green({**c, 'src': 'origin/stg'}, '902', 'web!902', None, '') == 1 and 'is not in' in capsys.readouterr().out and 'mr.merge' not in asked   # a head this checkout lacks
    row, me = {'name': 'web', 'checkout': w, 'deploys': []}, {'word': 'dec-1', 'target': 'stg', 'repo': 'web', 'commit': '', 'mrs': [], 'agent': 'a', 'at': 'x'}
    with monkeypatch.context() as mp:   # a fetch that fails: what is live and what would ship is unknown, on every route
        real = util.git
        mp.setattr(util, 'git', lambda *a, **k: ExeResult(1, '', 'offline') if a[0] == 'fetch' else real(*a, **k))
        mp.setattr(deploys.config, 'repo_row', lambda n: row), mp.setattr(deployed, 'run_deploy_kind', lambda *a, **k: None)
        assert deploys._stopped_in(row, {'branch': 'stg'}) == deploys.NO_FETCH
        assert deploys._claim_run(str(tmp_path / 'run.json'), {'branch': 'stg', 'kind': 'command'}, me, 'dec-1') == deploys.NO_FETCH and not (tmp_path / 'run.json').exists()
        git(w, 'checkout', '-q', 'origin/stg')   # a head that holds none of it
        assert dm._merge_on_green(c, '901', 'web!901', None, '') == 1 and deploys.NO_FETCH in capsys.readouterr().out and 'mr.merge' not in asked
        assert dm._open_mr({**c, 'mr': True}, w, 'deploy/stg', '', '1') == 1 and deploys.NO_FETCH in capsys.readouterr().out and 'mr.create' not in asked
    git(w, 'push', '-q', 'origin', 'p1:stg'), git(w, 'fetch', '-q', 'origin')
    assert not inside('origin/main')   # live by its pick: no longer held
    git(w, 'checkout', '-q', 'p1'), git(w, 'revert', '--no-edit', 'HEAD'), git(w, 'push', '-q', 'origin', 'p1:stg'), git(w, 'update-ref', 'refs/remotes/origin/stg', head)
    assert dm._merge_on_green(c, '900', 'web!900', None, '') == 1 and 'web!7' in capsys.readouterr().out and 'mr.merge' not in asked   # taken back there while the MR waited: this checkout had not fetched it
    assert 'web!7' in inside('origin/main')   # reverted there: main would bring it back
    git(w, 'checkout', '-q', '-b', 'p4', 'origin/stg'), git(w, 'merge', '-q', '--squash', 'main'), git(w, 'commit', '-q', '-m', 'all of main')
    assert 'web!7' in inside('p4')   # squashed with other MRs: no equal patch, no trailer
    git(w, 'checkout', '-q', '-b', 'm2', 'origin/stg'), (tmp_path / 'web' / 'base').write_text('two', encoding='utf-8')
    two = commit('pay')
    git(w, 'checkout', '-q', '-b', 'p5', 'origin/stg'), (tmp_path / 'web' / 'base').write_text('three', encoding='utf-8'), commit('pay')
    mr['squash_commit_sha'] = two
    assert 'web!7' in inside('p5')   # one of its files edited again, the other ships
    mr['squash_commit_sha'] = 'f' * 40
    assert 'unknown' in inside('p5')   # a commit this checkout does not have
    mr['squash_commit_sha'] = c7
    git(w, 'checkout', '-q', 'p1'), git(w, 'cherry-pick', 'main')
    assert not inside('p1')   # another MR's pick onto that branch: the reverted one is only in its past
    git(w, 'checkout', '-q', '-b', 'p3', 'main~3'), (tmp_path / 'web' / 'seven').write_text('seven, resolved', encoding='utf-8'), commit('ctx')
    assert 'web!7' in dm.stopped_inside(w, 'web', 'p3')   # a pick with other context lines, nothing known to be live
    mr['merged_at'] = '2026-01-01T00:00:00Z'   # into main long before the last deploy
    monkeypatch.setattr(deployed, 'run_deploy_kind', lambda *a, **k: {'at': '2099-01-01T00:00:00Z'})
    assert 'does not say which commit' in deploys._stopped_in({'name': 'web', 'checkout': w}, {'branch': 'main'})   # a target that does not say what it runs: dates prove nothing (a rebuilt branch, a merge pushed late)
    assert not deploys._stopped_in({'name': 'web', 'checkout': w}, {'branch': 'stg'})   # that head changes none of its files
    for ran, held in ((c7, False), (git(w, 'rev-parse', 'main~2').stdout.strip(), True), ('f' * 40, True)):   # the target says what it runs: that counts, whatever the dates say
        monkeypatch.setattr(deployed, 'run_deploy_kind', lambda *a, **k: {'at': '2099-01-01T00:00:00Z', 'commit': ran})
        assert bool(deploys._stopped_in({'name': 'web', 'checkout': w}, {'branch': 'main'})) is held, ran
    with monkeypatch.context() as mp:   # a head git cannot read waits, even when the target runs the stopped commit
        mp.setattr(deployed, '_head', lambda *a: ''), mp.setattr(deployed, 'run_deploy_kind', lambda *a, **k: {'at': '2099-01-01T00:00:00Z', 'commit': c7})
        assert 'unknown' in deploys._stopped_in({'name': 'web', 'checkout': w}, {'branch': 'main'})
    ff = dict(state='merged', sha=c7, diff_refs={'base_sha': git(w, 'rev-parse', 'main~2').stdout.strip()})
    mr.clear(), mr.update(ff)   # a fast-forward merge names no merge commit
    assert not dm.stopped_inside(w, 'web', 'origin/main', c7) and dm.stopped_inside(w, 'web', 'origin/main', 'main~3')
    assert not dm.stopped_inside(w, 'web', 'main~2')   # the head does not hold it
    git(w, 'checkout', '-q', '-b', 'f', 'main~1'), commit('feature'), git(w, 'merge', '-q', '--no-edit', 'main')   # main merged into the MR's branch, then landed by fast-forward
    mr.update(sha=git(w, 'rev-parse', 'f').stdout.strip(), diff_refs={'base_sha': git(w, 'rev-parse', 'main').stdout.strip()})
    assert 'web!7' in dm.stopped_inside(w, 'web', 'f', 'main') and not dm.stopped_inside(w, 'web', 'f', 'f')
    stops.clear_stops([s['id']])
    real, calls = util.git, []
    monkeypatch.setattr(util, 'git', lambda *a, **k: calls.append(a[0]) or real(*a, **k))
    assert tag() == 0 and 'refs/tags/stg-' in git(w, 'ls-remote', '--tags', 'origin').stdout
    assert 'push' in calls and 'ls-remote' not in calls   # no stop open: origin's tags are not listed
    git(w, 'checkout', '-q', 'main'), git(w, 'revert', '--no-edit', c7, env={'GIT_COMMITTER_DATE': '2090-01-01T00:00:00Z'})
    git(w, 'push', '-q', 'origin', 'HEAD:refs/tags/stg-undone'), git(w, 'revert', '--no-edit', 'HEAD'), git(w, 'push', '-q', 'origin', 'main')
    mr.clear(), mr.update(state='merged', squash_commit_sha=c7), stops.add_stop('task', 'abc12345')
    assert tag() == 1 and 'web!7' in capsys.readouterr().out   # the last deploy's tag, pushed from another machine, had it undone


@pytest.mark.real
def test_every_shape_of_stopped_work_in_a_head(crew, monkeypatch, tmp_path):
    """(what the host says of web!7, head, live) -> held or not; branches of one real repo, `x` = main's base plus an unrelated commit."""
    from _kit.proc import ExeResult
    from helpers import git
    from bossy.lib import deploy_merge as dm
    git(tmp_path, 'init', '-q', '-b', 'main', 'web')
    w, clock, lines = str(tmp_path / 'web'), iter(range(100, 1000)), [f'l{i}' for i in range(12)]

    def do(*a):   # its own second: a pick never gets the source's sha
        monkeypatch.setenv('GIT_COMMITTER_DATE', f'{1790000000 + next(clock)} +0000')
        git(w, *a)

    def on(branch, start, name='', text='x'):
        if not git(w, 'branch', '--list', branch).stdout:
            do('checkout', '-q', '-b', branch, *([start] if start else []))
        else:
            do('checkout', '-q', branch)
        if name:
            (tmp_path / 'web' / name).write_text(text, encoding='utf-8')
            do('add', '--', name)
            do('commit', '-q', '-m', name)
        return git(w, 'rev-parse', 'HEAD').stdout.strip()

    def held(head, live='', **says):
        monkeypatch.setattr(dm.khost, 'invoke', lambda v, a, **k: {'state': 'merged', **says})
        return dm.stopped_inside(w, 'web', head, live)
    (tmp_path / 'web' / 'f').write_text('\n'.join(lines), encoding='utf-8')
    do('add', '-A'), do('commit', '-q', '-m', 'base'), do('tag', 'base')
    on('x', 'base', 'other')
    stops.add_stop('task', 'abc12345')

    pay = on('a', 'base', 'pay', '\n'.join(f'pay {i}' for i in range(9)))   # renamed by a later MR
    do('mv', 'pay', 'billing'), do('commit', '-q', '-m', 'rename')
    on('xa', 'x'), do('cherry-pick', pay, 'a')
    on('xl', 'x', 'alike', '\n'.join(f'pay {i}' for i in range(9)))
    assert not held('xl', 'x', squash_commit_sha=pay)   # an unrelated new file that looks the same
    assert 'its commit is in' in held('a', 'x', squash_commit_sha=pay) and 'changes billing' in held('xa', 'x', squash_commit_sha=pay)
    assert not held('x', 'base', squash_commit_sha=pay) and not held('x', squash_commit_sha=pay)   # not in the head, whatever is live

    one, two = on('b', 'base', 'one'), on('b', '', 'two')   # a rebase merge of 2 commits; the host gives their count, or nothing
    pr = dict(dm.khost.gh_mr({'number': 7, 'merged_at': 'x', 'merge_commit_sha': two, 'commits': 2, 'head': {'sha': 'e' * 40}}))
    assert 'changes one, as' in held(one, 'x', **pr) and not held('x', 'base', **pr) and 'unknown' in held(one, 'x', **{**pr, 'commits': None})

    feat = on('ff', 'base', 'feat')   # main merged into the MR's branch, then a fast-forward the host calls the merge commit
    base = on('m1', 'base', 'mine')
    on('ff', ''), do('merge', '-q', '--no-edit', 'm1')
    tip = on('ff', '')
    on('xf', 'x'), do('cherry-pick', feat)
    assert 'changes feat' in held('xf', 'x', merge_commit_sha=tip, sha=tip, diff_refs={'base_sha': base})

    g1 = on('g', 'base', 'g1')
    on('g', '', 'g2'), on('gm', 'base'), do('merge', '-q', '--no-ff', '--no-edit', 'g')   # a merge commit, no other field; one of its commits picked
    on('xg', 'x'), do('cherry-pick', g1)
    assert 'changes g1' in held('xg', 'x', merge_commit_sha=on('gm', ''))

    top = on('t', 'base', 'f', '\n'.join(['TOP', *lines[1:]]))   # live by its pick; main edits the same file further down
    on('xt', 'x'), do('cherry-pick', top), on('t', '', 'f', '\n'.join(['TOP', *lines[1:-1], 'END']))
    assert not held('t', 'xt', squash_commit_sha=top) and held('t', 'x', squash_commit_sha=top)

    back = on('r', 'base', 'back')   # live by merge, reverted there; the head reverts the revert
    do('revert', '--no-edit', 'HEAD'), on('rr', 'r'), do('revert', '--no-edit', 'HEAD')
    assert held('rr', 'r', squash_commit_sha=back) and not held('x', back, squash_commit_sha=back)

    mine = on('v', 'base', 'f', '\n'.join(['TOP', *lines[1:]]))   # long live; the MR beside it is rolled back
    on('v', '', 'f', '\n'.join(['TOP', 'next', *lines[2:]])), do('branch', 'vl'), do('revert', '--no-edit', 'HEAD')
    assert not held('v', 'vl', squash_commit_sha=mine)

    mine = on('w', 'base', 'f', '\n'.join(['TOP', *lines[1:]]))   # live by pick, a later pick changed the same line; the merge of main changes neither
    on('w', '', 'f', '\n'.join(['TOPPER', *lines[1:]])), on('wl', 'x'), do('cherry-pick', mine, 'w')
    on('wm', 'wl'), do('merge', '-q', '--no-edit', 'w')
    assert not held('wm', 'wl', squash_commit_sha=mine)

    c1 = on('c', 'base', 'c1', '\n'.join(f'c {i}' for i in range(9)))   # renamed twice
    do('mv', 'c1', 'c2'), do('commit', '-q', '-m', 'c2'), do('mv', 'c2', 'c3'), do('commit', '-q', '-m', 'c3')
    on('xc', 'x'), do('cherry-pick', c1, 'c~1', 'c')
    assert 'changes c3' in held('xc', 'x', squash_commit_sha=c1)
    on('cm', 'xc', 'more'), do('merge', '-q', '--no-edit', 'c')
    assert not held('cm', 'xc', squash_commit_sha=c1)   # all three live by picks; the merge of main changes none of it
    on('cq', 'base'), do('merge', '-q', '--no-commit', '--no-ff', 'c'), do('mv', 'c3', 'c4'), do('commit', '-q', '-m', 'merge')
    assert held('cq', 'x', squash_commit_sha=c1)   # renamed inside the merge commit: git names no rename

    edit = on('e', 'base', 'f', '\n'.join(['TOP', *lines[1:]]))   # its file's rename is live by pick, the edit is not
    do('mv', 'f', 'moved'), do('commit', '-q', '-m', 'moved')
    on('el', 'x'), do('cherry-pick', 'e'), on('eh', 'el'), do('cherry-pick', edit)
    assert 'changes moved' in held('eh', 'el', squash_commit_sha=edit)

    part = on('h', 'base', 'f', '\n'.join(['TOP', *lines[1:-1], 'END']))   # live, one of its two edits taken back there; the head puts it in again
    on('h', '', 'f', '\n'.join([*lines[:-1], 'END'])), do('branch', 'hl'), do('revert', '--no-edit', 'HEAD')
    assert held('h', 'hl', squash_commit_sha=part)

    mine = on('q', 'base', 'f', '\n'.join(['if a {', '  x', '}', *lines[3:]]))   # live by merge, reverted there; then its revert is reverted with one of its lines edited again
    do('revert', '--no-edit', 'HEAD'), do('branch', 'ql'), do('branch', 'qo'), do('revert', '--no-edit', 'HEAD')
    on('q', '', 'f', '\n'.join(['if a {', '  x2', '}', *lines[3:]]))
    assert 'its commit is in' in held('q', 'ql', squash_commit_sha=mine)
    on('q', '', 'f', '\n'.join(['if b {', '  y', '}', *lines[3:]]))
    assert held('q', 'ql', squash_commit_sha=mine)   # each line of it edited: the lines it took out go again
    on('qo', '', 'f', '\n'.join([*lines[:9], 'if b {', '  y', '}', *lines[9:]]))
    assert not held('qo', 'ql', squash_commit_sha=mine)   # another block in its file: they share only a brace

    put = lambda *ls: '\n'.join([*lines[:6], *ls, *lines[6:]])   # live by merge, reverted there; it comes back changed: inside an if, a new file edited, that file under another name
    for i, (name, was, now, then) in enumerate((('f', put('calc one', 'calc two'), put('if on {', '    calc one', '    calc two', '}'), 'f'), ('conf', 'rate=1', 'rate=2', 'conf'), ('pay', put(), put(), 'bill'),
                                                ('f', '\n'.join([lines[1], lines[0], *lines[2:]]), '\n'.join([lines[1], lines[0], 'edited', *lines[3:]]), 'f'))):
        mine = on(f'y{i}', 'base', name, was)
        do('revert', '--no-edit', 'HEAD'), do('branch', f'yl{i}'), do('branch', f'yo{i}')
        on(f'y{i}', '', then, now), on(f'yo{i}', '', 'unrelated')
        assert held(f'y{i}', f'yl{i}', squash_commit_sha=mine) and not held(f'yo{i}', f'yl{i}', squash_commit_sha=mine), (name, then)
    on('zu', 'base', 'f', put('return null;', 'mid', 'return null;'))   # it comes back and its only own line is edited: each commit shows it, the whole diff does not
    for br, start, first, then in (('zu', '', put('return calc(1);', 'mid', 'return null;'), put('return calc(2);', 'mid', 'return null;')), ('zr', 'base', put('rate=1'), put('rate=2'))):
        mine = on(br, start, 'f', first)
        do('revert', '--no-edit', 'HEAD'), do('branch', f'{br}l'), do('revert', '--no-edit', 'HEAD'), on(br, '', 'f', then)
        assert held(br, f'{br}l', squash_commit_sha=mine), br
    on('zs', 'base', 'f', put('fn a', 'return null;', 'fn b', 'return null;', 'end'))   # the common line it took out stands elsewhere too; back and edited in one commit
    mine = on('zs', '', 'f', put('fn a', 'return null;', 'fn b', 'return calc(1);', 'end'))
    do('revert', '--no-edit', 'HEAD'), do('branch', 'zsl'), do('branch', 'zso')
    on('zs', '', 'f', put('fn a', 'return null;', 'fn b', 'return calc(2);', 'end')), on('zso', '', 'f', put('fn a', 'return calc(2);', 'fn b', 'return null;', 'end'))
    assert held('zs', 'zsl', squash_commit_sha=mine) and not held('zso', 'zsl', squash_commit_sha=mine)   # the other place is another MR's
    on('zsw', 'zsl', 'f', put('fn a', 'return null;', 'fn b', 'if x {', '  return null;', '}', 'end')), on('zsd', 'zsl', 'f', put('fn a', 'return null;', 'end'))
    assert not held('zsw', 'zsl', squash_commit_sha=mine) and not held('zsd', 'zsl', squash_commit_sha=mine)   # another MR wraps that line, or takes its whole block out
    twin = lambda *mid, end='l11': put('fn a', 'return null;', 'fn b', *mid, 'end').replace('l11', end)
    on('zw', 'base', 'f', twin('log(b)', 'return null;'))   # it only took that line out; the removal comes back in one block with another MR's
    mine = on('zw', '', 'f', twin('log(b)', end='far=1'))
    do('revert', '--no-edit', 'HEAD'), do('branch', 'zwl'), on('zw', '', 'f', twin())
    assert held('zw', 'zwl', squash_commit_sha=mine)

    mine = on('zc', 'base', 'f', put('rate=1'))   # taken back and returned on main; a branch cut before the return edits the same line, the conflict is settled for the branch
    do('revert', '--no-edit', 'HEAD'), do('branch', 'zcl'), on('zcs', 'zc', 'f', put('rate=2')), on('zc', ''), do('revert', '--no-edit', 'HEAD')
    do('merge', '-q', '--no-edit', '-X', 'theirs', 'zcs')
    assert 'rate=1' not in git(w, 'show', 'zc:f').stdout and held('zc', 'zcl', squash_commit_sha=mine)

    mine = on('zd', 'base', 'f', put('rate=1'))   # taken back on the deploy branch only
    on('zdl', 'zd'), do('revert', '--no-edit', 'HEAD'), on('zdb', 'zd'), do('revert', '--no-edit', 'HEAD')
    on('zd', '', 'f', put('rate=2')), on('zdh', 'zdl')   # main edits its one line, the conflict takes main's file
    assert git(w, 'merge', '--no-edit', 'zd', check=False).returncode == 1
    do('checkout', '--theirs', '--', 'f'), do('add', 'f'), do('commit', '-q', '-m', 'deploy')
    assert 'rate=2' in git(w, 'show', 'zdh:f').stdout and held('zdh', 'zdl', squash_commit_sha=mine)
    on('zdb', '', 'f', '\n'.join([*lines[:-1], 'END'])), on('zdo', 'zdl'), do('merge', '-q', '--no-edit', 'zdb')
    assert not held('zdo', 'zdl', squash_commit_sha=mine)   # taken back on main too, its file edited far away
    with monkeypatch.context() as mp:   # a git call that fails is no 'nothing changed'
        real = dm.util.git
        mp.setattr(dm.util, 'git', lambda *a, **k: ExeResult(1, '', 'cut') if a[:2] == ('diff', '--name-only') else real(*a, **k))
        assert held('zdh', 'zdl', squash_commit_sha=mine)
    mine = on('ze', 'base', 'f', put('rate=1'))   # live and edited live; a branch cut before that edit changes the same line
    on('zes', 'ze', 'f', put('rate=2', 'more')), on('ze', '', 'f', put('rate=5')), do('branch', 'zel'), do('merge', '-q', '--no-edit', '-X', 'theirs', 'zes')
    assert 'rate=2' in git(w, 'show', 'ze:f').stdout and not held('ze', 'zel', squash_commit_sha=mine)

    on('zga', 'base', 'f', put('rate=1')), on('zga', '', 'own')   # a branch stacked on the MR's own branch, merged after its squash went live and was edited there
    mine = on('zg', 'base', 'f', put('rate=1'))
    on('zg', '', 'f', put('rate=5')), do('branch', 'zgl'), do('merge', '-q', '--no-edit', '-X', 'ours', 'zga'), on('zg', '', 'f', put('rate=5').replace('l11', 'END'))
    assert not held('zg', 'zgl', squash_commit_sha=mine)
    start = on('zx', 'base', 'f', put('  sep\x01', 'tail'))   # a control character ends the line above it; half of the work returns
    mine = on('zx', '', 'f', put('  sep\x01', 'rate=1', 'tail').replace('l11', 'far=1'))
    do('revert', '--no-edit', 'HEAD'), do('branch', 'zxl'), on('zx', '', 'f', put('  sep\x01', 'rate=1', 'tail'))
    assert start and held('zx', 'zxl', squash_commit_sha=mine)

    mine = on('zn', 'base', 'zn1', put())   # long live, renamed live, renamed again by this deploy
    do('mv', 'zn1', 'zn2'), do('commit', '-q', '-m', 'zn2'), do('branch', 'znl'), do('mv', 'zn2', 'zn3'), do('commit', '-q', '-m', 'zn3')
    assert not held('zn', 'znl', squash_commit_sha=mine)

    mine = on('j', 'base', 'f', put('return null;', 'one more', 'return null;', 'its own'))   # long live; another MR dropped a common line of it, a third puts such a line in
    on('j', '', 'f', put('one more', 'return null;', 'its own')), do('branch', 'jl')
    on('j', '', 'f', put('one more', 'return null;', 'its own', 'third', 'return null;'))
    assert held('j', 'jl', squash_commit_sha=mine)   # 'return null;' was no line of the file before it: cannot be told from its return
    twice = on('jj', 'base', 'f', put('return null;'))
    mine = on('jj', '', 'f', put('return null;', 'its own', 'return null;'))
    on('jj', '', 'f', put('return null;', 'its own')), do('branch', 'jjl'), on('jj', '', 'f', put('return null;', 'its own', 'third', 'return null;'))
    assert twice and not held('jj', 'jjl', squash_commit_sha=mine)   # a line the file had before is anybody's

    new = on('n', 'base', 'n1', '\n'.join(f'n {i}' for i in range(9)))   # a hand squash of the new file and its later rename: only its own line knows the new name
    do('mv', 'n1', 'n2'), do('commit', '-q', '-m', 'n2'), do('update-ref', 'refs/remotes/origin/nline', 'n')
    on('xn', 'x'), do('cherry-pick', new, 'n'), on('xs', 'x'), do('merge', '-q', '--squash', 'xn'), do('commit', '-q', '-m', 'all')
    assert 'changes n2' in held('xs', 'x', squash_commit_sha=new, target_branch='nline')
    do('checkout', '-q', '-b', 'o', 'base'), do('mv', 'f', 'g'), do('commit', '-q', '-m', 'g')   # its file was renamed before it; the deploy branch still has the old name
    late = on('o', '', 'g', '\n'.join(['TOP', *lines[1:]]))
    on('xo', 'x'), do('cherry-pick', late)
    assert 'changes f' in held('xo', 'x', squash_commit_sha=late) and not held('xl', 'x', squash_commit_sha=late)
    with monkeypatch.context() as mp:   # the log that finds the old name fails
        real = dm.util.git
        mp.setattr(dm.util, 'git', lambda *a, **k: ExeResult(1, '', 'cut') if a[0] == 'log' and '--name-status' in a and '--reverse' not in a else real(*a, **k))
        assert held('xo', 'x', squash_commit_sha=late)

    do('checkout', '-q', '-b', 'k', 'base'), do('rm', '-q', 'f'), (tmp_path / 'web' / 'two').write_text('one', encoding='utf-8'), do('add', '-A'), do('commit', '-q', '-m', 'k')
    gone = on('k', '')   # it deletes f; live by pick, a later pick changed its other file
    on('k', '', 'two', 'next'), on('kl', 'x'), do('cherry-pick', gone, 'k'), on('km', 'kl'), do('merge', '-q', '--no-edit', 'k')
    assert not held('km', 'kl', squash_commit_sha=gone)

    sub = lambda n: (do('update-index', '--add', '--cacheinfo', f'160000,{str(n) * 40},lib'), do('commit', '-q', '-m', f'lib {n}'), git(w, 'rev-parse', 'HEAD').stdout.strip())[2]   # a submodule bump git diff is told to hide
    on('s', 'x', '.gitmodules', '[submodule "lib"]\n\tpath = lib\n\turl = ./lib\n\tignore = all\n'), sub(1)
    on('sx', 's', 'later'), on('s', '')
    bump = sub(2)
    on('sx', ''), do('tag', 'sx0'), sub(2)
    assert 'changes lib' in held('sx', 'sx0', squash_commit_sha=bump)


def test_a_stop_holds_the_mrs_a_deploy_merge_or_pick_carries(crew, monkeypatch, capsys):
    from bossy.lib import deploy_merge as dm
    monkeypatch.setenv('KIT_RUN', 'opsy-1')   # named, so only the MRs tie it to the stopped task
    s = stops.add_stop('task', 'abc12345')
    for verb in (dm.deploy_merge, dm.deploy_pick):   # refused before the checkout is read or the word is used
        assert verb(repo='no-such-checkout', to='stg', mrs=['web!8', 'web!7']) == 1 and s['id'] in capsys.readouterr().out
    mr = {'state': 'merged', 'merge_commit_sha': 'c7'}
    monkeypatch.setattr(dm.khost, 'invoke', lambda v, a, **k: mr)
    line = {('c7', 'head'), ('c7', 'later')}   # commit, tip that holds it
    monkeypatch.setattr(dm.util, 'git', lambda *a, **k: type('R', (), {'code': 0 if a[2:4] in line else 1, 'out': 'x' if a[0] == 'rev-parse' else '', 'err': ''})())
    inside = lambda head, live='': dm.stopped_inside('.', 'web', head, live)   # -Mrs names another MR, the head brings the stopped one
    assert 'web!7' in inside('head') and s['id'] in inside('head') and not inside('head', 'later') and not dm.stopped_inside('.', 'api', 'head')
    assert 'unknown' in inside('')   # deploy run: a row whose head cannot be read waits, whenever the MR was merged
    mr.clear()
    assert 'unknown' in inside('head')   # the host does not answer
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


def test_a_stop_of_a_run_holds_its_own_work_only(crew, capsys, monkeypatch):
    from bossy.lib import release_cleanup, start, stop
    row = lambda f, **k: jsonio.write_state(paths.osp.join(paths.kit_path('board', create=True), f'{f}.json'), {'type': 'devy', 'session': f, 'status': 'working', 'beat': paths.kit_stamp(), **k})
    wt = [paths.osp.join(paths.kit_path('tmp', create=True), n) for n in ('one', 'two')]
    for w in wt:
        paths.os.makedirs(w, exist_ok=True)
    monkeypatch.setattr(start, 'wt_state', lambda w: {'branch': f'feat/{paths.osp.basename(str(w))}'})
    row('o1', agent='devy-7', run='old', status='left', beat='2026-12-01T10:00:00Z', worktrees=wt)
    row('o2', agent='devy-8', run='old')
    row('n1', agent='devy-7', run='new', worktrees=[wt[0]])   # its name and its worktree, used again by another run
    ended = []
    monkeypatch.setattr(release_cleanup, 'stop_agent_builds', lambda a, *x: ended.append(a) or [])
    assert stop.stop(run='old', wait=0) == 0
    s = stops.stops()[0]
    assert s['branches'] == ['feat/two'] and s['agents'] == ['devy-8'] and ended == ['devy-8']
    assert stops.stop_for(agent='devy-8') and not stops.stop_for(agent='devy-7')


def test_a_stop_takes_a_run_id_and_refuses_an_unknown_name(crew, capsys):
    from bossy.lib import start, stop
    jsonio.write_state(paths.osp.join(paths.kit_path('launches', create=True), 'wf_1.json'), {'runId': 'wf_1', 'script': 'buildy.js', 'args': {'run': 'wave-1'}, 'at': paths.kit_stamp()})
    assert stop.stop(run='wave-l', wait=0) == 1 and not stops.stops()
    out = capsys.readouterr().out
    assert 'nothing is known by the name wave-l' in out and 'r1' in out and not out.startswith('STOPPED')
    assert stop.stop(run='wf_1', wait=0) == 0 and stops.stops()[0]['name'] == 'wave-1' and stops.stop_for(run='wave-1')
    start.start(run='wf_1')
    assert not stops.stops()


@pytest.mark.parametrize('case', ['another run', 'the same run', 'both live'])
def test_a_stop_of_a_task_holds_its_own_work_only(crew, monkeypatch, case):
    from bossy.lib import release_cleanup, start, stop
    row = lambda f, **k: jsonio.write_state(paths.osp.join(paths.kit_path('board', create=True), f'{f}.json'), {'type': 'devy', 'session': f, 'status': 'working', 'beat': paths.kit_stamp(), **k})
    wt = paths.osp.join(paths.kit_path('tmp', create=True), 'one')
    paths.os.makedirs(wt, exist_ok=True)
    monkeypatch.setattr(start, 'wt_state', lambda w: {'branch': 'feat/other-now'})
    ended = []
    monkeypatch.setattr(release_cleanup, 'stop_agent_builds', lambda a, why, w, but: ended.append((a, len(w))) or [])
    row('o1', agent='devy-7', run='old', items='aaa11111 x', **({} if case == 'both live' else {'status': 'left', 'beat': '2026-12-01T10:00:00Z', 'worktrees': [wt]}))
    row('n1', agent='devy-9' if case == 'the same run' else 'devy-7', run='old' if case == 'the same run' else 'new', items='bbb22222 y', worktrees=[wt])
    assert stop.stop(task='aaa11111', wait=0) == 0
    s = stops.stops()[0]
    assert not s['branches'] and ended == ([('devy-7', 0)] if case == 'both live' else [])
    assert stops.stop_for(task='aaa11111') and not (stops.stop_for(run='old', agent='devy-9') if case == 'the same run' else stops.stop_for(run='new', agent='devy-7'))


@pytest.fixture
def end_builds():
    from bossy.lib import release_cleanup
    return release_cleanup.stop_agent_builds   # before crew puts its stub there


@pytest.mark.parametrize('by', ['run', 'task'])
def test_a_stop_ends_no_build_of_the_same_name_in_another_run(end_builds, crew, monkeypatch, by):
    from bossy.lib import release_cleanup, stop
    row = lambda f, **k: jsonio.write_state(paths.osp.join(paths.kit_path('board', create=True), f'{f}.json'), {'type': 'devy', 'agent': 'devy-7', 'session': f, 'status': 'working', 'beat': paths.kit_stamp(), **k})
    row('o1', run='old', items='aaa11111 x', worktrees=['D:/x/old-wt'])
    row('n1', run='new', items='bbb22222 y', worktrees=['D:/x/new-wt'])
    dirs = {1: 'D:/x/old-wt/api', 2: 'D:/x/new-wt/api', 3: None}
    monkeypatch.setattr(release_cleanup, '_ledger_entries', lambda queue=False: [] if queue else [{'pid': n, 'owner': 'devy-7', 'kind': 'build', 'dir': d, '_file': paths.osp.join(paths.kit_path('tmp', create=True), f'{n}.json')} for n, d in dirs.items()])
    monkeypatch.setattr(release_cleanup.proc, 'pid_alive', lambda *a: True)
    monkeypatch.setattr(release_cleanup, 'stop_agent_builds', end_builds)
    killed = []
    monkeypatch.setattr(release_cleanup.proc, 'kill_tree', killed.append)
    assert stop.stop(**({'run': 'old'} if by == 'run' else {'task': 'aaa11111'}), wait=0) == 0
    assert killed == [1, 3]   # 3 names no folder: whose it is, nobody can say, so a stop ends it
    # the run's own old row, its session dead without a leave: it spares nothing
    row('o0', run='old', items='aaa11111 x', worktrees=['D:/x/old-wt'])
    row('o1', run='old', items='aaa11111 x', worktrees=[])
    monkeypatch.setattr(stop.util, 'holder_alive', lambda b, *a: b.get('session') != 'o0')
    killed.clear()
    stop.stop(**({'run': 'old'} if by == 'run' else {'task': 'aaa11111'}), wait=0)
    assert killed == [1, 3]
    # the other way out: the board leave of one of the two
    monkeypatch.setattr(release_cleanup, 'local_env_status', lambda: [])
    monkeypatch.setattr(release_cleanup, '_has_playwright', lambda: False)
    killed.clear()
    release_cleanup.release_agent(['devy-7'], 'left', 'o1')
    assert killed == [1, 3]


def test_a_stop_typed_in_a_kit_worktree_knows_the_runs_of_the_main_clone(crew, monkeypatch, tmp_path):
    from bossy.lib import stop
    real = paths.kit_path
    monkeypatch.setattr(paths, 'main_clone', lambda kit=None: str(tmp_path))
    monkeypatch.setattr(paths, 'kit_path', lambda n, kit=None, **k: str(tmp_path / n) if kit == str(tmp_path) else real(n, kit=kit, **k))
    (tmp_path / 'board').mkdir()
    jsonio.write_state(str(tmp_path / 'board' / 'f1.json'), {'agent': 'devy-3', 'session': 'f1', 'run': 'far', 'status': 'working', 'beat': paths.kit_stamp()})
    (tmp_path / 'work-units').mkdir()
    for n, done in (('u-open', None), ('u-done', 'x')):
        jsonio.write_state(str(tmp_path / 'work-units' / f'{n}.json'), {'key': n, 'run': n, 'done': done})
    assert stop.run_of('FAR') == 'far' and not stop.run_of('nowhere') and stop.run_of('u-open') == 'u-open' and not stop.run_of('u-done')
