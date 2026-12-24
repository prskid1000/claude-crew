"""waits (bossy/lib/waits.py): STALLED (a turn ended on a wait nothing wakes), WAIT OVER CAP (test lock and phone waits past the cap,
with their holder), QA SLOW (a QA seat past its learned time) and their supervise rows; DEPLOY IDLE: test_deploy_schedule.py.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area waits. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime as dt
import json
import os
import os.path as osp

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
