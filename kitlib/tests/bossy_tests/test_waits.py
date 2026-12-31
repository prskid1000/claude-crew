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
    ('failed', {}, ['DEPLOY FAILED']), ('running', {}, []), ('pending', {}, []), ('manual', {}, ['DEPLOY FAILED']), ('success', {}, ['DEPLOY IDLE']), ('failed success', {}, ['DEPLOY FAILED']),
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
