"""waits (bossy/lib/waits.py): STALLED (a turn ended on a wait nothing wakes), WAIT OVER CAP (test lock and phone waits past the cap,
with their holder), QA SLOW (a QA seat past its learned time) and their supervise rows; HUNG CALL (a tool call without an answer); DEPLOY IDLE: test_deploy_schedule.py.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area waits. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt
import json
import os
import os.path as osp

import pytest

from _kit import paths
from bossy.lib import util, waits

NOW = dt.datetime.now(dt.timezone.utc)
ago = lambda m: (NOW - dt.timedelta(minutes=m)).strftime('%Y-%m-%dT%H:%M:%SZ')   # noqa: E731


def _put(folder, name, obj, age_min=0):
    base, _, sub = folder.partition('/')
    d = osp.join(paths.kit_path(base, create=True), sub)
    os.makedirs(d, exist_ok=True)
    f = osp.join(d, f'{name}.json')
    with open(f, 'w', encoding='utf-8') as fh:
        json.dump(obj, fh)
    os.utime(f, (NOW.timestamp() - 60 * age_min,) * 2)   # aged against the now the code is given
    return f


def _transcript(tmp_path, name, said, lines=(), age_min=30):
    t = tmp_path / f'{name}.jsonl'
    end = {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': said}]}}
    t.write_text('\n'.join([*lines, json.dumps(end, separators=(',', ':'))]) + '\n', encoding='utf-8')
    os.utime(t, (NOW.timestamp() - 60 * age_min,) * 2)   # aged against the now the code is given
    return str(t)


def test_waits_stalled_flags_a_wait_nothing_wakes(kit_env, tmp_path):
    """A turn that ended saying it waits, every background job done or past its expiry: STALLED; a live job, no wait words, a fresh or left row: none."""
    bg = 'Command running in background with ID: b1'
    done = '<task-id>b1</task-id><status>completed</status>'
    mon = lambda m, left: json.dumps({'timestamp': ago(m), 'text': f'Monitor started (task m1, expires in {left} unless the source ends first'})   # noqa: E731
    for agent, said, lines, age, status in (('mon-live', 'Waiting for CI.', (mon(20, '29m 30s'),), 15, 'working'),
                                            ('mon-hour', 'Waiting for CI.', (mon(40, '1h'),), 30, 'working'),
                                            ('mon-ended', 'Waiting for CI.', (mon(20, '29m 30s'), done.replace('b1', 'm1')), 15, 'working'),
                                            ('mon-expired', 'Waiting for CI.', (mon(40, '4m 30s'),), 30, 'working'),   # logged no end
                                            ('devy-1', "I'll wait for the pipeline.", (bg, done), 30, 'working'),
                                            ('devy-2', 'Waiting for the tests.', (bg,), 30, 'working'),
                                            ('devy-3', 'Done: MR opened.', (), 30, 'working'),
                                            ('devy-4', 'Waiting for CI.', (), 2, 'working'),
                                            ('devy-5', 'Waiting for CI.', (), 30, 'left')):
        _put('board', agent, {'agent': agent, 'status': status, 'transcript': _transcript(tmp_path, agent, said, lines, age)})
    got = waits.stalled_waits(NOW, 10)
    assert {s['agent']: s['said'] for s in got} == {'devy-1': "I'll wait for the pipeline.", 'mon-ended': 'Waiting for CI.', 'mon-expired': 'Waiting for CI.'}
    assert next(s for s in got if s['agent'] == 'devy-1')['min'] >= 29
    rows = [r for r in waits.supervise_flags_waits(at=NOW) if r['kind'] == 'STALLED']
    assert len(rows) == 3 and any(r['what'].startswith('STALLED: devy-1 ended its turn waiting') and r['level'] == 'ACT' for r in rows)


@pytest.mark.parametrize('item, polled, word', [
    ({'status': 'failed', 'finishedAt': ago(40)}, None, 'failed'),
    ({'status': 'running', 'sha': 'abc12300', 'branch': 'staging', 'kind': 'ci-job', 'repo': 'g/mc'}, 'failed', 'failed'),
    ({'status': 'running', 'sha': 'abc12300', 'branch': 'staging', 'kind': 'ci-job', 'repo': 'g/mc', 'notLive': 'green, not on the host'}, 'canceled', 'canceled')])
def test_a_failed_deploy_is_no_finished_one(kit_env, monkeypatch, item, polled, word):
    """N235: a failed or canceled deploy says so, since when, and to its own opsy: read the job log; never 'finished, record it'."""
    monkeypatch.setattr(waits.khost, 'host_project', lambda *a, **k: 'g/mc')
    monkeypatch.setattr(waits.khost, 'invoke', lambda *a, **k: [{'sha': 'abc12300'.ljust(40, '0'), 'status': polled, 'updated_at': ago(40)}])
    _put('deploys', 'schedule-x', {'items': [{'name': 'mc', 'target': 'env-s', **item}]})
    for n, joined in (('opsy-1', 90), ('opsy-2', 20)):   # the second one came after the failure
        _put('board', n, {'agent': n, 'type': 'opsy', 'status': 'working', 'joined': ago(joined), 'beat': NOW.isoformat()})
    rows = [r for r in waits.supervise_flags_waits(at=NOW) if str(r['kind']).startswith('DEPLOY')]
    assert [(r['kind'], r['who'], r['level']) for r in rows] == [('DEPLOY FAILED', 'opsy-1', 'ACT')], rows
    assert rows[0]['what'] == f'DEPLOY FAILED: mc -> env-s {word} since {util.hhmm(ago(40))}, no deploy record since (agent: opsy-1)'
    assert 'job log' in rows[0]['action'] and 'roll back' in rows[0]['action'] and 'opsy-2' not in rows[0]['action'] and 'steps 5-7' not in rows[0]['action']
    from bossy.lib import flag_words
    assert flag_words.plain(rows[0])[0] == 'A deploy failed: mc -> env-s'


@pytest.mark.parametrize('host, other, kinds', [
    ('failed', {}, ['DEPLOY FAILED']), ('running', {}, []), ('pending', {}, []), ('manual', {}, ['DEPLOY FAILED']), ('success', {}, ['DEPLOY IDLE']), ('skipped success', {}, ['DEPLOY IDLE']), ('skipped', {}, ['DEPLOY FAILED']), ('failed success', {}, ['DEPLOY FAILED']),
    ('failed', {'status': 'running', 'startedAt': ago(5)}, []), ('failed', {'status': 'success', 'startedAt': ago(50)}, ['DEPLOY FAILED']), ('failed stored', {'status': 'running', 'startedAt': ago(5)}, [])])
def test_a_failed_deploy_that_was_started_again_is_not_failed(kit_env, monkeypatch, host, other, kinds):
    """N235: 'retry or roll back' while the retry runs starts it twice: the host and the other plans are asked first."""
    monkeypatch.setattr(waits.khost, 'host_project', lambda *a, **k: 'g/mc')
    monkeypatch.setattr(waits.khost, 'invoke', lambda *a, **k: [{'sha': 'a' * 40, 'status': s, 'updated_at': ago(20 + 5 * n)} for n, s in enumerate(host.split()) if s != 'stored'])   # newest first
    item = {'name': 'mc', 'target': 'env-s', 'repo': 'g/mc', 'branch': 'staging', 'kind': 'ci-job'}
    _put('deploys', 'schedule-x', {'items': [{**item, **({'status': 'running', 'sha': 'a' * 8} if 'stored' in host else {'status': 'failed', 'finishedAt': ago(40)})}]})
    _put('deploys', 'schedule-y', {'items': [{**item, 'finishedAt': NOW.isoformat(), **other}] if other else []})
    assert [r['kind'] for r in waits.supervise_flags_waits(at=NOW) if str(r['kind']).startswith('DEPLOY')] == kinds


def test_waits_over_cap_names_the_wait_and_its_holder(kit_env, monkeypatch):
    """A test lock wait or a phone wait past the cap is flagged with its holder; a younger wait, a session's lock wait or a stale wait file is not."""
    monkeypatch.setattr(waits.gate, 'lock_state', lambda: {'held': {'tests': {'holder': 'devy-9'}}, 'waiting': [
        {'holder': 'devy-1', 'lock': 'tests', 'at': ago(40)}, {'holder': 'devy-2', 'lock': 'tests', 'at': ago(5)},
        {'holder': 'land', 'lock': 'tests', 'at': ago(90), 'session': 's1'}]})
    _put('phones', 'p1', {'lane': 'pixel', 'agent': 'checky-7'})
    _put('phones/wait', 'checky-1', {'agent': 'checky-1', 'since': ago(45), 'lane': 'pixel', 'cap': 'camera'})
    _put('phones/wait', 'checky-2', {'agent': 'checky-2', 'since': ago(45), 'lanes': ['tab']}, age_min=24 * 60)   # its waiter is gone
    got = waits.waits_over_cap(NOW, 30)
    assert [(w['agent'], w['why'], w['holder']) for w in got] == [('devy-1', 'test lock tests', 'devy-9'),
                                                                  ('checky-1', 'phone lane pixel (cap camera)', 'checky-7 (pixel)')]
    assert all(w['min'] >= 40 for w in got)


def test_waits_qa_slow_flags_a_seat_past_its_learned_time(kit_env, monkeypatch):
    """A QA seat older than qa.packageMinutes for its kind is flagged with its board state; a younger seat is not."""
    monkeypatch.setattr(util, 'param', lambda key, default=None, context='': {'web': 30, 'app': 90}.get(context, 0))
    _put('qa-seats/seats', 's1', {'agent': 'checky-1', 'lease': 'checky-1', 'kind': 'web', 'since': ago(50)})
    _put('qa-seats/seats', 's2', {'agent': 'checky-2', 'lease': 'checky-2', 'kind': 'app', 'since': ago(50)})
    _put('board', 'checky-1', {'agent': 'checky-1', 'status': 'working', 'beat': ago(3)})
    got = waits.qa_slow(NOW)
    assert [(q['agent'], q['kind'], q['expect']) for q in got] == [('checky-1', 'web', 30)] and got[0]['now'] == f"working, beat {util.hhmm(ago(3))}"


def test_a_hung_tool_call_is_named_once_per_server(tmp_path, monkeypatch):
    """N34: nine agents sat 30 to 60 min on one dead SQL server; the alarm came after an hour and never said which call."""
    from _kit import status
    from bossy.lib import supervise_resources as sr
    now = dt.datetime.now(dt.timezone.utc)
    at = lambda m: (now - dt.timedelta(minutes=m)).isoformat().replace('+00:00', 'Z')
    call = lambda i, tool, m, mid='m2': json.dumps({'type': 'assistant', 'timestamp': at(m), 'message': {'id': mid, 'role': 'assistant', 'content': [{'type': 'tool_use', 'id': i, 'name': tool, 'input': {}}]}})
    result = lambda i: json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': i, 'content': 'ok'}]}})
    sql = 'mcp__db__run_sql'

    def row(name, *lines, state='ACTIVE'):
        f = tmp_path / f'{name}.jsonl'
        f.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        for _ in (0, 1):   # as read, then as cached
            t = status.tail_cached('claude', str(f))
        return {'name': name, 'task': 'T', 'state': state, 'last': at(40 if state == 'STUCK' else 1), 'calls': t['calls']}
    rows = [row('devy-1', call('a', sql, 9, 'm1'), result('a'), call('b', sql, 8), call('c', 'Read', 8), result('c')),   # one of two calls of a message is open
            row('devy-2', call('d', sql, 31), state='STUCK'),
            row('devy-3', call('e', sql, 9, 'm1'), result('e')), row('devy-4', call('f', 'Bash', 50)), row('devy-5', call('g', sql, 2)),   # answered; a shell may run on; young
            row('devy-6', call('h', sql, 60, 'm1'), call('i', 'Bash', 1)),   # it went on: that call was dropped long ago
            row('devy-7', call('j', sql, 60), state='STOPPED'), row('devy-8', call('k', 'WebFetch', 7)),
            row('devy-9', call('l', 'Bash', 90), state='STUCK'), row('devy-0', call('m', sql, 60), state='WAITING')]   # the owner stopped it
    got = list(sr.stuck_flags(rows, now, 20))
    assert [(f['level'], f['what'].split(':')[0]) for f in got] == [('ACT', 'HUNG CALL db'), ('ACT', 'HUNG CALL WebFetch'), ('WATCH', 'STUCK devy-9 (T)')]
    assert '31 min' in got[0]['what'] and all(n in got[0]['action'] for n in ('devy-1 (run_sql, 8 min)', 'devy-2 (run_sql, 31 min)')) and not any(n in got[0]['action'] for n in ('devy-3', 'devy-0'))
    from bossy.lib import supervise_tick as tk
    later = next(iter(sr.stuck_flags(rows[1:], now + dt.timedelta(minutes=9), 20)))
    assert tk.ring_key(later) == tk.ring_key(got[0]) and tk.flag_key(later['what']) == tk.flag_key(got[0]['what'])   # one alarm, however long and for whom


def test_a_usage_limit_is_one_line_for_all_it_stopped():
    """N412: at the usage limit every agent stops at once; the sweep named each as stuck and its task as over time."""
    from bossy.lib import supervise_flags as sf, task_clock
    row = lambda n, m, **k: {'name': f'{n} (devy)', 'task': 'T', 'state': 'STUCK', 'last': ago(m), 'cut': True, 'calls': [['WebFetch', ago(m)]], **k}   # noqa: E731
    both = [row('devy-1', 40), row('devy-2', 35)]
    alone = [row('devy-3', 200), row('devy-4', 38, cut=False), row('devy-5', 39, state='WAITING'), row('devy-6', 37, left=5)]
    got = list(sf.stuck_flags(both + alone, NOW, 30))
    assert got[0]['kind'] == 'USAGE LIMIT' and sum(f['kind'] == 'USAGE LIMIT' for f in got) == 1
    assert got[0]['who'] == '2 agents' and 'Another API error: start them again now' in got[0]['action']   # any API error cuts so
    assert 'stopped 2 agents at once' in got[0]['what'] and all(n in got[0]['action'] for n in ('devy-1', 'devy-2')) and got[0]['level'] == 'WATCH'
    assert not any('devy-1' in str(f) or 'devy-2' in str(f) for f in got[1:]) and any('devy-3' in str(f) for f in got[1:]) and any('devy-4' in str(f) for f in got[1:])
    assert next(iter(sf.stuck_flags(both, NOW + dt.timedelta(minutes=60), 30)))['level'] == 'ACT'
    assert not [f for f in sf.stuck_flags(both[:1], NOW, 30) if f['kind'] == 'USAGE LIMIT']   # one API error alone: that agent's own trouble
    c = lambda a: {'task': f'T-{a}', 'agent': a, 'run': 'r', 'done': False, 'idle': False, 'min': 9999, 'mrAt': None, 'now': 'code', 'nowMin': 60, 'spent': {}}   # noqa: E731
    sw = type('S', (), {'rows': both + alone})
    assert [f['who'].split(' ')[0] for f in task_clock.supervise_flags_task_clock(clock=[c('devy-1'), c('devy-3')], sw=sw)] == ['devy-3']
    from _kit import status   # as the sweep makes them, 5 min after: not yet STUCK, and the clock still counts them as working
    fresh = [status.set_status_state({**row(f'devy-{i}', 5), 'state': None}, NOW, 20) for i in (1, 2)]
    assert [f['kind'] for f in sf.stuck_flags(fresh, NOW, 20)] == ['USAGE LIMIT'] and {r['state'] for r in fresh} == {'ACTIVE'}
    assert not list(task_clock.supervise_flags_task_clock(clock=[c('devy-1'), c('devy-2')], sw=type('S', (), {'rows': fresh})))


def test_the_report_rows_say_when_an_api_error_cut_the_agent(tmp_path):
    from _kit import status
    f = tmp_path / 'a.jsonl'
    f.write_text(json.dumps({'type': 'assistant', 'isApiErrorMessage': True, 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'limit'}]}}, separators=(',', ':')) + '\n', encoding='utf-8')
    assert status.tail_cached('claude', str(f))['cut'] is True
    src = open(osp.join(paths.KIT_DIR, 'kitlib', 'bossy', 'lib', 'supervise_report.py'), encoding='utf-8').read()
    assert src.count("'cut': t.get('cut')") == 1 and src.count("'cut': (st['tx'] or {}).get('cut')") == 1   # agents and workflow steps


def test_a_shell_is_ended_with_the_children_git_bash_cut_off(monkeypatch):
    """N536: on Windows the tree the sweep found was not used, and a kill that failed was still told as done and never tried again."""
    from bossy.lib import supervise_shells as sh
    t = lambda m: NOW - dt.timedelta(minutes=m)   # noqa: E731
    live, ended = {11: t(60), 12: t(50), 13: t(50), 14: t(90)}, []
    monkeypatch.setattr(sh.proc, 'pid_alive', lambda pid, made=None: pid in live and (made is None or live[pid] == made))
    end = lambda pid, *a: (ended.append(pid), live.pop(pid) if pid != 13 or stuck else None)   # noqa: E731
    stuck = True
    monkeypatch.setattr(sh.proc, 'kill_tree', end)
    monkeypatch.setattr(sh.os, 'kill', end)
    monkeypatch.setattr(sh.time, 'sleep', lambda s: None)
    tree = {11: t(60), 12: t(50), 13: t(40), 14: t(90), 15: None}   # 13: a reused pid; 14: older than the shell; 15: start unknown
    assert sh._kill_shell(11, tree) == [] and ended == [11, 12]
    live[11], live[13], stuck = t(60), t(50), False
    clock = iter(range(0, 99, 2))
    monkeypatch.setattr(sh.time, 'time', lambda: next(clock))
    assert sh._kill_shell(11, {11: t(60), 13: t(50)}) == [13]
    # the leaving agent's shells take the same way: the cut-off child is handed over, a failure is said
    procs = [{'pid': 1, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude', 'created': t(99)}, {'pid': 11, 'ppid': 1, 'name': 'bash.exe', 'cmd': "bash -c eval 'python long_job.py --all'", 'created': t(60)},
             {'pid': 12, 'ppid': 777, 'name': 'python.exe', 'cmd': 'python long_job.py --all', 'created': t(50)}]
    env = {12: {'KIT_TRANSCRIPT': 'D:/t/x/a.jsonl'}}
    monkeypatch.setattr('psutil.Process', lambda pid=None: type('P', (), {'environ': lambda s: env.get(pid, {})})())
    monkeypatch.setattr(sh, 'agent_shells', lambda ps: [procs[1]])
    monkeypatch.setattr(sh, 'reap_ok', lambda *a: True)
    monkeypatch.setattr(sh, '_transcript_root', lambda k: {'dir': 'D:/t'})
    given = []
    go = lambda left: sh.stop_left_shells({'agent': 'devy-1', 'session': 's', 'transcript': 'D:/t/x/a.jsonl', 'joined': None}, procs=procs, board=[], land_state={},   # noqa: E731
                                          hits={'11': {'file': 'D:/t/x/a.jsonl', 'bg': True}}, kill=lambda pid, tree: given.append(tree) or left)
    assert go([])[0].startswith('killed shell 11') and go([12])[0].startswith('could not end shell 11') and given == [{11: t(60), 12: t(50)}] * 2
    env[12] = {'KIT_TRANSCRIPT': 'D:/t/x/other.jsonl'}   # the same arguments, another owner's
    assert go([]) and given[-1] == {11: t(60)}


def test_a_shell_takes_only_its_own_down_with_it(monkeypatch, capsys):
    """N536: an orphan joins a shell by its arguments, a child by its parent's pid: neither proves that it is this shell's."""
    from bossy.lib import supervise_shells as sh
    t = lambda m: NOW - dt.timedelta(minutes=m)   # noqa: E731
    p = lambda pid, ppid, cmd, m, name='python.exe': {'pid': pid, 'ppid': ppid, 'name': name, 'cmd': cmd, 'created': t(m), 'cpu': 0.0}   # noqa: E731
    shell = p(11, 1, "bash -c eval 'while true; do git commit -m x; node run dev --port 3000; done'", 60, 'bash.exe')
    procs = [p(1, 0, 'claude', 99, 'claude.exe'), shell, p(20, 11, 'python child.py', 50), p(21, 20, 'app.exe', 75), p(22, 20, 'python grandchild.py', 40),   # 21: started before 20, the pid of its dead parent came back
             p(30, 700, 'python D:/other-repo/hooks/run.py pre-commit origin', 30), p(31, 701, 'node run dev --port 3000', 30), p(32, 702, 'node.exe run dev --port 3000', 30)]
    env = {31: {'KIT_TRANSCRIPT': 'D:/t/x/b.jsonl'}, 32: {'KIT_TRANSCRIPT': 'D:/t/x/a.jsonl'}}
    monkeypatch.setattr('psutil.Process', lambda pid=None: type('P', (), {'environ': lambda s: env.get(pid, {})})())
    own = {11: t(60), 20: t(50), 22: t(40), 32: t(30)}
    monkeypatch.setattr(sh, 'agent_shells', lambda ps: [q for q in ps if q['pid'] == 11])
    monkeypatch.setattr(sh, 'reap_ok', lambda *a: True)
    monkeypatch.setattr(sh, '_transcript_root', lambda k: {'dir': 'D:/t'})
    given = []
    sh.stop_left_shells({'agent': 'devy-1', 'session': 's', 'transcript': 'D:/t/x/a.jsonl', 'joined': None}, procs=procs, board=[], land_state={},
                        hits={'11': {'file': 'D:/t/x/a.jsonl', 'bg': True}}, kill=lambda pid, tree: given.append(tree) or [32])
    assert given == [own] and 'still running: pid 32' in capsys.readouterr().out   # board leave drops the lines it gets back
    # the sweep: the same set; what outlives its shell is tried again when the shell is gone
    monkeypatch.setattr(sh, 'shell_owner', lambda tx, board: {'name': 'devy-1', 'live': False, 'finished': True, 'idle': 99, 'coordinator': False})
    monkeypatch.setattr(sh, 'find_shell_transcripts', lambda want: {k: {'file': 'D:/t/x/a.jsonl', 'bg': True} for k in want})
    monkeypatch.setattr(sh, '_json_files', lambda d: [])
    left, state = [32], {}
    go = lambda ps, m=0: sh.shell_sweep(state, NOW + dt.timedelta(minutes=m), auto_fix=True, procs=ps, sampler=lambda *a, **k: {}, gap_seconds=0, kill=lambda pid, tree: given.append((pid, tree)) or list(left))   # noqa: E731
    given.clear()
    for m in (0, 30, 60):   # a poll loop: gone in two sweeps half a heartbeat apart
        go(procs, m)
        if given:
            break
    assert given == [(11, own)] and state['shellLeft'] == {'32': paths.kit_stamp('stored', t(30))}
    given.clear()
    rest = [q for q in procs if q['pid'] != 11]
    assert [f['what'] for f in go(rest)['flags']] == ['SHELL CHILD pid 32: ending it failed again'] and [g[0] for g in given] == [32]
    left.clear()
    assert go(rest)['flags'] == [] and state['shellLeft'] == {}
    state.clear()
    left[:] = [11, 32]   # both outlive the wait, then the shell ends by itself
    given.clear()
    for m in (0, 30, 60):
        go(procs, m)
    assert given and state['shellLeft'] == {'32': paths.kit_stamp('stored', t(30))}
