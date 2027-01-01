"""crash (bossy/lib/crash.py, crash_gate.py): the one ask after a crash: what the gate holds over time, whose work each asked unit is, what starts on his answer,
and that no unit is lost with its records or between two saves. Usage: python -X utf8 kitlib/tests/kit_tests.py --area crash.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, shutil, time, types
import os.path as osp

import pytest

from _kit import paths, stops, work
from bossy.lib import board, crash, crash_gate, start, util
from crafty.lib import checkpoint
from helpers import answer, asked, cut_runs, join, key_of, launched, sweep_after


# ---- the gate over time: what he left out, a cut nobody has marked, an agent resumed, who takes a task over
def _row(tok, **k):
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, **k})


def test_a_pick_is_started_by_its_agent_under_another_run_name(kit_env):
    from bossy.lib import crash
    row = {'agent': 'sheet-web', 'run': 'sheet-web', 'items': 'abc12345 sheet', 'joined': '2026-12-30T12:27:00Z'}
    recs = type('R', (), {'rows': [row], 'newest': {}, 'handed': set(), 'of': lambda *a: [], 'row': lambda *a: {}})()
    u = {'run': 'sprint', 'runs': ['sprint'], 'agent': '', 'kind': 'agent', 'tasks': ['abc12345'], 'members': []}
    m = {'name': 'sheet-web', 'run': 'sprint', 'type': 'devy', 'tasks': ['abc12345'], 'state': 'picked', 'pickedAt': '2026-12-30T10:00:00Z', 'noticed': '2026-12-30T09:00:00Z', 'cut': '2026-12-30T09:00:00Z', 'at': '2026-12-30T09:00:00Z', 'why': 'cut'}
    for b, want in ((dict(row, joined='2026-12-30T09:30:00Z'), 'picked'), (dict(row, items='zzz99999 other'), 'picked'), (dict(row, agent='api'), 'picked'), (row, 'started')):
        recs.rows, got = [b], dict(m)
        crash._event(u, got, recs)
        assert got['state'] == want, b


def _swept(*sections, auto_fix=True):
    from bossy.lib import supervise
    sw = supervise.Sweep(time.time(), {}, auto_fix, 'server')
    sw.active = []
    for f in sections:
        f(sw)
    return sw


def test_a_no_outlives_the_records_it_was_about(desk, capsys, monkeypatch):
    """Launch record cleaned, handoff a week old, board row gone: what he left out is neither offered nor asked again."""
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'a1', 'items': 'abc12345 x', 'area': 'x'}]})
    ho = join(capsys, type_='kitty', agent='kitty-h', run='rh', items=['abc12346'])[2]
    board.board('leave', session=ho, handoff='D:/h.md')
    kt = join(capsys, type_='kitty', agent='kitty-r', run='rr', items=['abc12347'])[2]
    cut_runs(desk)
    assert sorted(asked()) == ['a1', 'kitty-h', 'kitty-r']
    answer()
    for r in util.read_json_files(paths.kit_path('launches')):
        os.remove(r['_file'])
    os.remove(osp.join(board.board_dir(), f'{kt}.json'))
    names = [{'run': 'wave'}, {'agent': 'devy-a1', 'run': 'wave'}, {'task': 'abc12345'}, {'agent': 'kitty-r', 'run': 'rr'}, {'task': 'abc12347'}]
    assert crash.refresh() is None and [k for k in names if not crash_gate.ask_first(**k)] == []
    now = util.now
    monkeypatch.setattr(util, 'now', lambda: now() + datetime.timedelta(days=8))
    assert [k for k in [{'agent': 'kitty-h', 'run': 'rh'}, {'task': 'abc12346'}] if not crash_gate.ask_first(**k)] == []



def _wave(capsys, *agents, **k):
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'a1', 'items': 'abc12345 x', 'area': 'x'}]}, **k)
    for a in agents:
        join(capsys, type_='devy', agent=a, run='wave', items=['abc12345'])
        checkpoint.checkpoint(agent=a, run='wave', step='build', evidence='x', next='ship')


def _runs_started(monkeypatch):
    got = []
    monkeypatch.setattr(start, 'start_runs', lambda *a, **k: got.append(k) or 0)
    return got


def _no_launches():
    for r in util.read_json_files(paths.kit_path('launches')):
        os.remove(r['_file'])


def test_a_no_to_a_run_covers_every_agent_it_had(desk, capsys, monkeypatch):
    """The launch record is cleaned before the board rows: none of its agents is asked about as new work, and his later word finds them."""
    _runs_started(monkeypatch)
    launched('qa-1', script='D:/k/workflows/testy.js', args={'runDir': 'D:/qa/qa-1'})
    join(capsys, type_='checky', agent='checky-1', run='qa-1')
    checkpoint.checkpoint(agent='checky-1', run='qa-1', step='test', evidence='x', next='report')
    _wave(capsys, 'shippy-a1')
    cut_runs(desk)
    assert sorted(asked()) == ['', 'a1']
    answer()
    _no_launches()
    assert crash.refresh() is None and crash_gate.ask_first('checky-1', 'qa-1') and crash_gate.ask_first('shippy-a1', 'wave')
    capsys.readouterr()
    assert start.start(run='wave') == 0 and '-Agent shippy-a1' in capsys.readouterr().out and not crash_gate.ask_first('shippy-a1', 'wave')


def test_a_second_cut_after_his_yes_is_asked_again(desk, capsys, monkeypatch):
    got = _runs_started(monkeypatch)
    _wave(capsys, 'devy-a1')
    cut_runs(desk)
    i = crash.refresh()['id']
    start.start(ask=i)
    assert start.start(ask=i, pick='all') == 0 and got[0]['picks'] == {'wave': ['a1']}
    join(capsys, type_='devy', agent='devy-a1', run='wave', items=['abc12345'], resume=True)
    _no_launches()
    desk.crash()
    assert asked() == ['a1'] and crash_gate.ask_first('devy-a1', 'wave') and crash_gate.ask_first(task='abc12345')   # still its area's work


def test_a_yes_given_a_week_late_starts_all_of_it(desk, capsys, monkeypatch):
    got = _runs_started(monkeypatch)
    _wave(capsys)
    board.board('leave', session=join(capsys, type_='kitty', agent='kitty-h', run='rh', items=['abc12346'])[2], handoff='D:/h.md')
    join(capsys, type_='kitty', agent='kitty-k', run='rk', items=['abc12347'])
    cut_runs(desk)
    i, now = crash.refresh()['id'], util.now
    monkeypatch.setattr(util, 'now', lambda: now() + datetime.timedelta(days=8))
    start.start(ask=i)
    capsys.readouterr()
    assert start.start(ask=i, pick='all') == 0
    out = capsys.readouterr().out
    assert 'kitty-h' in out and 'kitty-k' in out and got[0]['picks'] == {'wave': ['a1']} and got[0]['hours'] == crash.AGE


def test_a_run_cut_more_than_a_week_ago_is_asked_and_starts_on_his_yes(desk, capsys, monkeypatch):
    """The newest crash is asked however late he looks; cut before anything of it wrote a line."""
    got = _runs_started(monkeypatch)
    _wave(capsys, at=(util.now() - datetime.timedelta(days=8)).isoformat())
    desk.dead.add(1)
    assert crash_gate.ask_first(task='abc12345') or crash_gate.ask_first(run='wave')
    assert start.start(run='wave') == 1 and not got and crash_gate.ask_first(task='abc12345')   # its question first
    _says(capsys, 'all')
    assert got[0]['hours'] == crash.AGE and got[0]['picks'] == {'wave': ['a1']} and not crash_gate.ask_first(task='abc12345')


def test_a_finished_run_nobody_closed_is_not_cut(desk, capsys, monkeypatch):
    from bossy.lib import stop, supervise
    _wave(capsys)
    monkeypatch.setattr(stop, 'close_finished_runs', lambda *a: [util.update_entry(r['_file'], lambda x: {**x, 'completed': paths.kit_stamp()}) for r in util.read_json_files(paths.kit_path('launches'))])
    desk.dead.add(1)
    _swept(supervise.sec_board)
    assert asked() == []


def test_a_join_after_a_long_forgotten_cut_puts_it_in_the_question(desk, capsys):
    old = join(capsys, type_='kitty', agent='kitty-o', run='ro', items=['abc12345'])[2]
    desk.crash()
    long_ago = (util.now() - datetime.timedelta(days=3)).isoformat()
    _row(old, crashed=long_ago, beat=long_ago, joined=long_ago)
    join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12346'])   # the first look since
    desk.crash()
    assert asked() == ['kitty-o', 'kitty-n']


def test_work_cut_long_before_the_first_ask_starts_on_his_word_only(desk, capsys, monkeypatch):
    old = join(capsys, type_='kitty', agent='kitty-o', run='ro', items=['abc12345'])[2]
    desk.crash()
    long_ago = (util.now() - datetime.timedelta(days=3)).isoformat()
    _row(old, crashed=long_ago, beat=long_ago, joined=long_ago)
    with monkeypatch.context() as m:   # nobody looked at the board since that cut; a join does
        m.setattr(board, '_join_waits', lambda *a: '')
        join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12346'])
    desk.crash()
    assert asked() == ['kitty-n'] and [x for x in crash.lines() if '1 older pieces of unfinished work, cut 7' in x]
    answer(('kitty-n', 'rn'))
    assert 'has not said that it goes on' in crash_gate.ask_first(task='abc12345') and [x for x in crash.left_lines() if x.startswith('older: ') and 'abc12345' in x]
    capsys.readouterr()
    assert start.start(run='ro') == 0 and key_of(capsys.readouterr().out)


@pytest.mark.parametrize('how', [{'run': 'rk'}, {'task': 'abc12345'}, {'all_': True}])
def test_start_never_goes_past_a_cut_nobody_has_marked(desk, capsys, monkeypatch, how):
    """Its transcript moved a minute ago, so no sweep marks it yet: start says so and starts nothing."""
    join(capsys, type_='kitty', agent='kitty-k', run='rk', items=['abc12345'])
    desk.dead.add(1)
    monkeypatch.setattr(board, '_tx_moved', lambda *a: time.time())
    monkeypatch.setattr(start, 'start_runs', lambda *a, **k: 0)
    assert start.start(**how) == (0 if 'all_' in how else 1)   # -All: it waits, the others start
    out = capsys.readouterr().out
    assert 'NOT STARTED' in out and 'Agent(' not in out


@pytest.mark.parametrize('route', ['start', 'sweep'])
def test_a_cut_run_is_asked_about_without_a_new_session(desk, capsys, route):
    from bossy.lib import supervise
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'a1', 'items': 'abc12345 x', 'area': 'x'}]})
    desk.dead.add(1)
    if route == 'start':
        assert start.start(run='wave') == 1 and 'Workflow(' not in capsys.readouterr().out
    else:
        _swept(supervise.sec_board)
    assert asked() == ['a1']


def test_a_resumed_agent_lives_before_its_first_beat(desk, capsys, tmp_path):
    tx = tmp_path / 't.jsonl'
    tx.write_text('x', encoding='utf-8')
    os.utime(tx, (time.time() - 90000,) * 2)
    tok = join(capsys, type_='devy', agent='devy-r', run='rr', items=['abc12345'])[2]
    _row(tok, transcript=str(tx))
    desk.crash()
    assert crash_gate.ask_first('devy-r', 'rr')
    os.utime(tx, (time.time() + 5,) * 2)   # resumed: it writes again
    board.set_crashed()
    assert not crash_gate.ask_first('devy-r', 'rr') and not board.send_to('devy-r').startswith('NOT NOW')
    board.board('beat', session=tok)
    desk.dead.add(2)
    assert crash_gate.ask_first('devy-r', 'rr')   # cut again: the old resume says nothing about now


def test_a_task_goes_by_the_last_beat_not_by_the_mark(desk, capsys, monkeypatch):
    """One who joined and ended in the dead session takes nothing over; one who joined after the cut does, though the mark came later."""
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'], area='api')
    tok = join(capsys, type_='kitty', agent='kitty-b', run='rb', items=['abc12345'], area='tests')[2]
    work.note(work.row(tok), 'done', next_='none')
    board.board('leave', session=tok)
    with monkeypatch.context() as m:
        m.setattr(board, 'set_crashed', lambda: [])
        desk.crash()
        assert crash_gate.ask_first(task='abc12345')
        join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12345'], area='docs')
    board.set_crashed()
    assert asked() == ['kitty-a'] and not crash_gate.ask_first(task='abc12345')


@pytest.mark.parametrize('who', [('revy', 'revy-1', 'rv'), ('checky', 'checky-1', 'rc'), ('kitty', 'kitty-b', 'rb')])
def test_a_helper_or_an_old_mate_takes_no_task_over(desk, capsys, who):
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'], area='api')
    tok = join(capsys, type_='kitty', agent='kitty-b', run='rb', items=['abc12345'], area='tests')[2]
    work.note(work.row(tok), 'done', next_='none')
    board.board('leave', session=tok)
    desk.crash()
    crash.refresh()
    answer()
    typ, name, run = who
    join(capsys, type_=typ, agent=name, run=run, items=['abc12345'], area='tests')
    assert crash_gate.ask_first(task='abc12345')
    join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12345'], area='docs')
    assert not crash_gate.ask_first(task='abc12345')


def test_a_living_row_without_a_run_is_not_its_namesake(desk, capsys):
    join(capsys, type_='opsy', agent='opsy-1', run='r1', items=['abc12345'])
    checkpoint.checkpoint(agent='opsy-1', run='r1', step='merge', evidence='x', next='verify')
    desk.crash()
    assert asked() == ['opsy-1']
    answer()
    _row(join(capsys, type_='opsy', agent='opsy-1', run='r2', items=['abc12346'])[2], run='')
    assert not board.send_to('opsy-1').startswith('NOT NOW') and crash_gate.ask_first('opsy-1', 'r1') and crash_gate.ask_first('opsy-1')


def test_a_task_id_of_digits_only_is_a_task(desk, capsys):
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['48213'])
    desk.crash()
    join(capsys, type_='kitty', agent='kitty-l', run='rl', items=['48214'])
    assert asked() == ['kitty-a'] and crash_gate.unanswered(task='48213') and not crash_gate.ask_first(task='48214')
    answer()
    assert crash_gate.ask_first(task='48213')
    capsys.readouterr()
    assert start.start(task='48213') == 0 and key_of(capsys.readouterr().out)


def test_a_place_nobody_knows_waits_while_a_record_is_unreadable(desk, capsys):
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'])
    desk.crash()
    crash.refresh()
    answer()
    assert not crash_gate.ask_first(branch='kit/x')
    f = work.unit_file('kitty-a.kit')
    for x in (f, f + '.bak'):
        with open(x, 'w', encoding='utf-8') as h:
            h.write('{')
    assert crash_gate.ask_first(branch='kit/x') and not crash_gate.ask_first(task='abc99999')


def _seat_at(capsys, name, **place):
    ses = join(capsys, type_='kitty', agent=name, run='r-' + name, items=['abc1' + name[-1] * 4])[2]
    assert not work.note(work.row(ses), place=place or {'worktree': 'D:/w/a'})
    return ses


def _proof():
    """The desk's living session process, with the start that tells it from a reused pid."""
    return {'holderPid': 1, 'holderStart': util.now().isoformat()}


def test_a_seat_that_left_cleanly_holds_nothing_at_its_place(desk, capsys):
    """Only a cut waits for him: a clean leave does not; a session gone without leaving, an audit's close and an unreadable record do."""
    ses = _seat_at(capsys, 'kitty-1')
    _row(ses, status='left')
    ask = lambda: crash_gate.ask_first(path='D:/w/a')
    assert not ask()
    _row(ses, leftBy='kitbag audit recover')
    assert ask()
    _row(ses, leftBy=None, takenOverBy='kitty-9-aaaa')
    assert ask()
    _row(ses, takenOverBy=None)
    with open(work.unit_file('kitty-9.kit'), 'w', encoding='utf-8') as h:
        h.write('{')
    assert ask()
    os.remove(work.unit_file('kitty-9.kit'))
    _row(ses, status='working', holderPid=None)
    assert ask()


def test_only_a_later_living_seat_takes_a_place_from_a_silent_one(desk, capsys):
    old, new = _seat_at(capsys, 'kitty-1', branch='kit/x'), _seat_at(capsys, 'kitty-2')
    ask = lambda: crash_gate.ask_first(path='D:/w/a', branch='kit/x')
    at = lambda h: (util.now() - datetime.timedelta(hours=h)).isoformat()
    silent_row = dict(joined=at(2), beat=at(2), resumedAt=None, holderPid=None, transcript=None)
    tx = os.path.join(desk.wt, 'a.py')   # written now: after the living one joined
    _row(old, **silent_row)
    _row(new, status='left')   # a clean leave at the worktree does not hide the silent one on the branch
    assert ask()
    live = dict(status='working', joined=at(1), **_proof())
    _row(new, **live)
    assert not ask()
    _row(old, **live, beat=at(0))   # both seats alive (one agent's second join): neither holds
    assert not ask()
    _row(old, **silent_row)
    assert crash_gate.ask_first(branch='kit/x')   # a branch alone may be another repo's
    for silent in ({'joined': at(0)}, {'joined': None}, {'joined': 'x'}, {'beat': at(0)}, {'resumedAt': at(0)}, {'transcript': tx}):   # came, beat, resumed or wrote after it; unknown
        _row(old, **silent)
        assert ask(), silent
        _row(old, **silent_row)
    for unproved in ({'holderPid': None}, {'holderStart': None}):   # nothing proves it alive; a pid alone may be reused
        _row(new, **unproved)
        assert ask(), unproved
        _row(new, **live)
    with open(work.unit_file('kitty-9.kit'), 'w', encoding='utf-8') as h:
        h.write('{')
    assert ask()


def test_a_living_seat_elsewhere_takes_nothing(desk, capsys):
    """The same branch name at another worktree (another repo) is not this place."""
    old, new = _seat_at(capsys, 'kitty-1', worktree='D:/w/a', branch='kit/x', repo='one'), _seat_at(capsys, 'kitty-2', worktree='D:/w/b', branch='kit/x', repo='two')
    then = (util.now() - datetime.timedelta(hours=2)).isoformat()
    _row(old, joined=then, beat=then, holderPid=None)
    _row(new, **_proof())
    assert crash_gate.ask_first(path='D:/w/a', branch='kit/x')


def test_a_cut_successor_that_only_its_row_names_holds_the_place(desk, capsys):
    """Its unit cannot take a place an open one has."""
    _row(_seat_at(capsys, 'kitty-1'), status='left')
    new = join(capsys, type_='kitty', agent='kitty-2', run='r-kitty-2', items=['abc12222'])[2]
    desk.dead.add(77)
    _row(new, worktrees=['D:/w/a'], holderPid=77)   # its session is gone
    assert crash_gate.ask_first(path='D:/w/a')


@pytest.mark.parametrize('said', ['', 'none'])
def test_a_cut_at_a_shared_place_waits_beside_a_living_seat(desk, capsys, said):
    """Asked and not answered, or left out: a seat that came later to the same place does not start it."""
    _seat_at(capsys, 'kitty-1', branch='kit/x')
    desk.crash()
    crash.refresh()
    if said:
        answer(said)
    new = _seat_at(capsys, 'kitty-2')
    _row(new, holderPid=desk.me['pid'], holderStart=util.now().isoformat())
    assert util.holder_alive(work.row(new)) is True and crash_gate.ask_first(path='D:/w/a', branch='kit/x')


def test_a_held_flag_shows_the_reason_and_a_bad_gate_says_no(desk):
    flags = [{'level': 'ACT', 'what': 'x', 'action': 'Spawn a fresh kitty', 'next': 'Spawn it', 'gate': g} for g in ({'agent': 'a', 'color': 'red'}, 'kitty-a')]
    assert [(f['level'], 'next' in f, 'gate failed' in f['action']) for f in crash_gate.gate_flags(flags)] == [('WATCH', False, True)] * 2


def test_qa_offers_no_fix_of_a_task_whose_work_is_cut(desk, capsys, monkeypatch, tmp_path):
    from _kit import tracker
    from bossy.lib import supervise
    from crafty.lib import process_gates as gates, task_items
    f = tmp_path / 'qa' / 'i1' / 'finalize.json'
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({'subtasks': [{'id': i, 'failedTesting': True} for i in ('abc12345', 'abc12346')]}), encoding='utf-8')
    monkeypatch.setattr(gates, 'qa_run_files', lambda *a: [str(f)])
    monkeypatch.setattr(gates, 'QA_BUGS', {'recent': [], 'parents': ['ppp12345']}, raising=False)
    monkeypatch.setattr(gates, 'qa_bug_subtasks', lambda *a: [{'id': i, 'name': 'x', 'status': 'open'} for i in ('abc12345', 'abc12346')])
    monkeypatch.setattr(task_items, 'bug_task', lambda s: True)
    monkeypatch.setattr(tracker, 'status_is', lambda *a, **k: True)
    monkeypatch.setattr(supervise, 'qa_findings', lambda: {'abc12345': ['QA1'], 'abc12346': ['QA2']})
    monkeypatch.setattr(supervise.Sweep, 'bounded', lambda *a, **k: [])
    monkeypatch.setattr(task_items, 'failed_live', lambda ids, *a: ids)
    monkeypatch.setattr(task_items, 'scope_watch', lambda: [])

    def offered():
        fl = crash_gate.gate_flags(_swept(supervise.sec_qa_bugs, supervise.sec_failed_testing, auto_fix=False).flags)
        assert all(any(i in x['what'] for x in fl) for i in ('abc12345', 'abc12346'))   # each is named, offered or waiting
        return sorted({(x.get('kind') or 'QA', i) for x in fl if x['level'] == 'ACT' for i in ('abc12345', 'abc12346') if i in x['what']})
    both = lambda *ids: sorted((k, i) for k in ('FAILED TESTING', 'QA') for i in ids)
    assert offered() == both('abc12345', 'abc12346')
    join(capsys, type_='devy', agent='devy-b', run='rb', items=['abc12345'])
    checkpoint.checkpoint(agent='devy-b', run='rb', step='build', evidence='x', next='ship')
    desk.crash()
    assert asked() == ['devy-b'] and offered() == []
    answer()
    assert offered() == both('abc12346')


def test_a_sweep_reads_the_crash_state_once(desk, capsys, monkeypatch):
    """One load reads every board row: with one per flag a sweep took a minute and a half longer."""
    from bossy.lib import supervise
    for i in range(3):
        tok = join(capsys, type_='kitty', agent=f'kitty-{i}', run=f'r{i}', items=[f'abc1234{i}'])[2]
        board.board('leave', session=tok, handoff='D:/h.md')
        _row(tok, beat=(util.now() - datetime.timedelta(minutes=20)).isoformat())
    n, real = [], crash.found
    monkeypatch.setattr(crash, 'found', lambda *a: n.append(1) or real(*a))
    sw = _swept(supervise.sec_handoffs)
    assert len(crash_gate.gate_flags(sw.flags, sw)) == 3 and len(n) == 1


# ---- members: an ask stores who belongs to each unit; every reader goes by that list, whatever was cleaned since
def _worker(capsys, agent, item, wave='wave', typ='devy', **k):
    tok = join(capsys, type_=typ, agent=agent, run=wave, items=[item], **k)[2]
    checkpoint.checkpoint(agent=agent, run=wave, step='build', evidence='x', next='ship')
    return tok


def _areas(*ids, wave='wave'):
    launched(wave, script='D:/k/workflows/buildy.js', args={'run': wave, 'agents': [{'id': a, 'items': f'abc1234{n} x', 'area': a} for n, a in enumerate(ids)]})


def _qa(capsys, *agents):
    launched('qa-1', script='D:/k/workflows/testy.js', args={'runDir': 'D:/qa/qa-1'})
    for n, a in enumerate(agents):
        _worker(capsys, a, f'abc1234{n}', 'qa-1', 'checky')


def _starts(monkeypatch):
    """start_runs starts only what a launch record still names."""
    def runs(run='', all_=False, picks=None, go=True, **k):
        if not go:
            util.emit([str(r.get('args')) for r in util.read_json_files(paths.kit_path('launches'))])
            return 0
        have = {str(r.get('run')) for r in util.read_json_files(paths.kit_path('launches'))}
        for r in {*(picks or {}), run} & have:
            print(f'Workflow({r} {sorted((picks or {}).get(r) or [])})')
        return 0
    monkeypatch.setattr(start, 'start_runs', runs)


def _out(capsys, f, *a, **k):
    capsys.readouterr()
    f(*a, **k)
    return capsys.readouterr().out


def _went(out):
    return 'Agent(' in out or 'Workflow(' in out


def test_a_task_of_a_run_without_areas_waits_for_the_answer(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    _qa(capsys, 'checky-1')
    cut_runs(desk)
    assert asked() == ['']
    out = _out(capsys, start.start, task='abc12340')
    assert 'NOT STARTED' in out and not _went(out)


def test_a_picked_area_that_went_on_under_a_new_name_is_not_offered_again(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    _areas('a1', 'a2')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'devy-a2', 'abc12341')
    cut_runs(desk)
    i = crash.refresh()['id']
    answer(('a1', 'wave'))
    launched('wave-2', script='D:/k/workflows/buildy.js', args={'run': 'wave-2', 'brief': 'D:/l/wave.resume.md', 'agents': [{'id': 'a1', 'items': 'abc12340 x', 'area': 'a1'}]})
    _worker(capsys, 'devy-a1', 'abc12340', 'wave-2', resume=True)
    os.remove(osp.join(paths.kit_path('launches'), 'self-wave.json'))
    assert crash.lines() == [] and not _went(_out(capsys, start.start, ask=i))


def test_a_picked_area_waits_unnamed_while_its_run_goes_on_under_the_same_id(desk, capsys, monkeypatch, tmp_path):
    """A resume by run id writes no new launch record: its folder moves. What he did not pick stays held, and a run that ends again is named again."""
    _starts(monkeypatch)
    _areas('a1', 'a2')
    wd = tmp_path / 'wf_1'
    wd.mkdir()
    j = wd / 'journal.jsonl'
    j.write_text('x', encoding='utf-8')
    os.utime(j, (time.time() - 90000,) * 2)
    util.update_entry(osp.join(paths.kit_path('launches'), 'self-wave.json'), lambda x: {**x, 'wfDir': str(wd)})
    cut_runs(desk)
    i = crash.refresh()['id']
    answer(('a1', 'wave'))
    never = lambda: [x for x in crash.lines() if 'never started' in x]
    assert never()   # written before his word only: no sign that it went on
    os.utime(j, (time.time() + 5,) * 2)
    assert not never() and not _went(_out(capsys, start.start, ask=i))
    assert crash_gate.ask_first('devy-a2', 'wave') and not crash_gate.ask_first('devy-a1', 'wave')
    now = time.time
    monkeypatch.setattr(time, 'time', lambda: now() + 86400)
    assert never()


@pytest.mark.parametrize('by', ['health', 'sweep'])
def test_a_false_mark_heals_and_its_ask_closes_itself(desk, capsys, by):
    """12-30: a living session was read as gone once; the ask about its quiet agent stayed open with nothing to start."""
    tok = join(capsys, type_='opsy', agent='opsy-1', run='rd', items=['abc12345'])[2]
    checkpoint.checkpoint(agent='opsy-1', run='rd', step='build', evidence='x', next='ship')
    join(capsys, type_='kitty', agent='kitty-b', run='rb', items=['abc12346'])
    _row(tok, holderStart=util.now().isoformat())
    desk.dead.add(1)
    board.set_crashed() if by == 'health' else sweep_after(tok, 1)
    assert sorted(asked()) == ['kitty-b', 'opsy-1']
    desk.dead.clear()
    time.sleep(0.01)
    board.set_crashed()
    assert asked() == ['kitty-b'] and not crash_gate.ask_first('opsy-1', 'rd') and crash_gate.ask_first('kitty-b', 'rb')   # no start known: a pid alone may be reused
    i = crash.refresh()['id']
    _row(join(capsys, type_='kitty', agent='kitty-c', run='rc', items=['abc12347'])[2], status='left')
    row = next(r for r in board.rows() if r['agent'] == 'kitty-b')
    _row(row['session'], holderStart=util.now().isoformat())
    board.set_crashed()
    assert crash.refresh() is None and crash.lines() == [] and crash._asks() == []
    rec = json.load(open(osp.join(paths.kit_path('decisions'), f'{i}.json'), encoding='utf-8'))
    assert rec['status'] == 'withdrawn' and not rec.get('answer')   # closed, no answer of his
    time.sleep(1.1)
    desk.crash()
    assert sorted(asked()) == ['kitty-b', 'opsy-1'] and crash_gate.ask_first('opsy-1', 'rd')   # a real cut asks anew


@pytest.mark.parametrize('route', ['quiet', 'forced'])
def test_a_mark_for_a_quiet_agent_stays_his_to_answer(desk, capsys, route):
    """Its session process lives, so nothing but its own work or his word takes it back: only a mark that said `the process is gone` heals."""
    tok = join(capsys, type_='kitty', agent='kitty-q', run='r1', items=['abc12345'])[2]
    old = (util.now() - datetime.timedelta(hours=5)).isoformat()
    _row(tok, joined=old, beat=old, transcript='', holderStart=old)
    sweep_after(tok, 24) if route == 'quiet' else board.board('leave', agent='kitty-q', run='r1', force=True)
    before = asked(), bool(crash_gate.ask_first('kitty-q', 'r1'))
    time.sleep(0.01)
    board.set_crashed()
    row = next(r for r in board.rows() if r['agent'] == 'kitty-q')
    assert row['status'] == 'left' and row['crashed'] and (asked(), bool(crash_gate.ask_first('kitty-q', 'r1'))) == before == (['kitty-q'], True)


def test_his_word_for_one_agent_starts_that_agent_only(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    _qa(capsys, 'checky-1', 'checky-2')
    cut_runs(desk)
    crash.refresh()
    answer()
    _no_launches()
    out = _out(capsys, start.start, task='abc12340')
    assert 'checky-1' in out and 'checky-2' not in out
    assert not crash_gate.ask_first('checky-1', 'qa-1') and crash_gate.ask_first('checky-2', 'qa-1')


@pytest.mark.parametrize('ids', [('api', 'web-api'), ('web-api', 'api')])
@pytest.mark.parametrize('pick', ['api', 'web-api'])
def test_an_area_is_not_the_one_its_name_ends_with(desk, capsys, ids, pick):
    _areas(*ids)
    for n, a in enumerate(ids):
        _worker(capsys, f'shippy-{a}', f'abc1234{n}', typ='shippy')
    cut_runs(desk)
    assert asked() == asked() == list(ids)   # a second look drops none
    _says(capsys, str(ids.index(pick) + 1))
    _no_launches()
    for name in ('shippy-{}', '{}'):
        assert {a: bool(crash_gate.ask_first(name.format(a), 'wave')) for a in ids} == {a: a != pick for a in ids}


@pytest.mark.parametrize('picked', [(), (('a1', 'wave'),)])
def test_a_helper_of_an_answered_area_is_no_new_question(desk, capsys, picked):
    _areas('a1')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'revy-9', 'abc12340', typ='revy')
    cut_runs(desk)
    assert asked() == ['a1']
    answer(*picked)
    _no_launches()
    assert crash.refresh() is None and bool(crash_gate.ask_first('revy-9', 'wave')) is not bool(picked)


def test_start_all_starts_the_others_and_not_the_unseen(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    _worker(capsys, 'kitty-o', 'abc12346', 'ro', 'kitty')
    desk.crash()
    crash.refresh()
    answer(('kitty-o', 'ro'))
    _worker(capsys, 'kitty-k', 'abc12345', 'rk', 'kitty')
    desk.dead.add(2)
    monkeypatch.setattr(board, '_tx_moved', lambda *a: time.time())
    out = _out(capsys, start.start, all_=True)
    lines = [x for x in out.splitlines() if 'Agent(' in x]
    assert 'NOT STARTED' in out and len(lines) == 1 and 'kitty-o' in lines[0]


WORDS = ('not answered', 'left out', 'picked')
READERS = {   # reader -> (what it says of area a1, what it must say for each of WORDS)
    'gate agent': (lambda c: bool(crash_gate.ask_first('devy-a1', 'wave')), (True, True, False)),
    'gate task': (lambda c: bool(crash_gate.ask_first(task='abc12340')), (True, True, False)),
    'held': (lambda c: bool(crash_gate.held('devy-a1', 'wave')), (True, True, False)),
    'sweep flag': (lambda c: crash_gate.gate_flags([{'level': 'ACT', 'what': 'x', 'action': 'Spawn it', 'gate': {'agent': 'devy-a1', 'run': 'wave'}}])[0]['level'], ('WATCH', 'WATCH', 'ACT')),
    'asked again': (lambda c: asked(), (['a1', 'a2'], [], [])),
    'session start': (lambda c: ['never started' in x for x in crash.lines()], ([False], [], [True])),
    'start -List': (lambda c: 'abc12340' in _out(c, start.start, list_=True), (True, True, True)),
    'start -Ask': (lambda c: _went(_out(c, start.start, ask=crash._asks()[0]['id'])), (False, False, True)),
    'start -Task': (lambda c: _went(_out(c, start.start, task='abc12340')), (False, True, True)),
    'start -Run': (lambda c: _went(_out(c, start.start, run='wave')), (False, True, True)),
    'whose': (lambda c: [(w['area'], w['state']) for w in crash_gate.whose('devy-a1', 'wave')], ([('a1', 'pending')], [('a1', 'left out')], [('a1', 'picked')])),
}


@pytest.mark.parametrize('word', WORDS)
@pytest.mark.parametrize('rows', ['rows', 'no rows'])
@pytest.mark.parametrize('record', ['launch', 'no launch'])
@pytest.mark.parametrize('reader', list(READERS))
def test_every_reader_says_the_same_whatever_was_cleaned(desk, capsys, monkeypatch, reader, record, rows, word):
    _starts(monkeypatch)
    monkeypatch.setattr(start, '_owed', lambda *a: None)
    _areas('a1', 'a2')
    toks = [_worker(capsys, 'devy-a1', 'abc12340'), _worker(capsys, 'devy-a2', 'abc12341')]
    cut_runs(desk)
    assert asked() == ['a1', 'a2']
    if word != 'not answered':
        answer(*([('a1', 'wave')] if word == 'picked' else []))
    if record == 'no launch':
        _no_launches()
    for t in toks if rows == 'no rows' else []:
        os.remove(osp.join(board.board_dir(), f'{t}.json'))
    says, want = READERS[reader]
    assert says(capsys) == want[WORDS.index(word)]


def test_a_helper_no_area_claims_waits_with_them_and_starts_with_none(desk, capsys, monkeypatch):
    """It is held while one area waits; when the launch record is gone, the picks start their own agents, each once."""
    _starts(monkeypatch)
    _areas('a1', 'a2')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'devy-a2', 'abc12341')
    _worker(capsys, 'checky-7', 'abc12349', typ='checky')
    cut_runs(desk)
    i = crash.refresh()['id']
    answer(('a1', 'wave'))
    assert crash_gate.ask_first('checky-7', 'wave')
    _no_launches()
    out = _out(capsys, start.start, ask=i)
    assert out.count('Agent(') == 1 and 'devy-a1' in out
    out = _out(capsys, start.start, run='wave')
    assert [out.count(f'-Agent {n}') for n in ('devy-a1', 'devy-a2', 'checky-7')] == [1, 1, 1]   # the whole run by name: its own open work too


def test_cleanup_goes_by_what_the_owner_said_not_by_age(desk, capsys, monkeypatch, tmp_path):
    """Records of a unit not answered, or picked and not started, stay however old; one left out goes on from what the ask stored."""
    from bossy.lib import cleanup, storage
    def left():
        old = time.time() - 90 * 86400
        for d in ('launches', 'board', 'decisions'):
            for f in os.listdir(paths.kit_path(d)):
                os.utime(osp.join(paths.kit_path(d), f), (old, old))
        with monkeypatch.context() as m:
            m.setattr(cleanup.tempfile, 'gettempdir', lambda: str(tmp_path / 'ostmp'))
            m.setattr(cleanup, 'root_strays', lambda *a: [])
            m.setattr(cleanup.hooks, 'run', lambda *a, **k: [])
            m.setattr(cleanup.util, 'kit_cmd', lambda *a, **k: types.SimpleNamespace(code=0, out='{}'))
            m.setattr(cleanup.proc, 'run_exe', lambda *a, **k: types.SimpleNamespace(code=0, out=''))
            m.setattr(storage, 'log_caps', lambda *a, **k: ([], 0))
            assert cleanup.cleanup(quiet=True) == 0
        return [len(util.read_json_files(paths.kit_path('launches'))), sorted(b['agent'] for b in util.read_json_files(paths.kit_path('board'))), len(crash._asks())]
    _areas('a1', 'a2')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'devy-a2', 'abc12341')
    cut_runs(desk)
    assert asked() == ['a1', 'a2'] and left() == [1, ['devy-a1', 'devy-a2'], 1]
    answer(('a1', 'wave'))
    assert left() == [1, ['devy-a1'], 1]
    board.board('leave', session=_worker(capsys, 'devy-a1', 'abc12340', resume=True))   # went on, finished
    assert crash.refresh() is None and left() == [0, [], 1]
    assert crash_gate.ask_first('devy-a2', 'wave') and '-Agent devy-a2' in _out(capsys, start.start, run='wave')


def test_a_unit_he_was_not_shown_is_asked_next_with_all_it_carries(desk, capsys, monkeypatch):
    """All answers what he saw: a unit added or labelled since waits in the next ask, its label with it."""
    _starts(monkeypatch)
    _worker(capsys, 'kitty-s', 'abc12345', 'rs', 'kitty')
    _worker(capsys, 'kitty-l', 'abc12346', 'rl', 'kitty')
    desk.crash()
    o = crash.refresh()
    for u in o['units']:
        u.update({'shown': True} if u['agent'] == 'kitty-s' else {'label': 'looks finished'})
    crash._save(o)
    out = _out(capsys, start.start, ask=o['id'], pick='all')
    assert 'kitty-s' in out and '-Agent kitty-l' not in out and 'Work unit' in out
    n = crash.refresh()
    assert n['id'] != o['id'] and [(u['agent'], u['label'], u['n']) for u in n['units']] == [('kitty-l', 'looks finished', 1)]
    assert crash_gate.ask_first('kitty-l', 'rl') and not crash_gate.ask_first('kitty-s', 'rs')


def test_open_work_of_a_helper_is_named_and_starts_on_his_word_only(desk, capsys, monkeypatch):
    """The launch record is gone and every area picked: no area starts the helper, so he is asked about it."""
    _starts(monkeypatch)
    _areas('a1')
    _areas('b1', 'b2', wave='other')
    _worker(capsys, 'devy-b1', 'abc12340', 'other')
    _worker(capsys, 'checky-7', 'abc12349', 'other', 'checky')
    cut_runs(desk)
    i = crash.refresh()['id']
    answer(('a1', 'wave'), ('b1', 'other'), ('b2', 'other'))
    assert [x for x in crash.lines() if 'checky-7' in x] == ['CRASH: + checky-7, helper of other: asked after its areas']   # its run starts it again
    _no_launches()
    out = _out(capsys, start.start, ask=i)
    assert '-Agent checky-7' not in out and '1 more found' in out and asked() == ['checky-7']
    assert not _went(_out(capsys, start.start, task='abc12349'))   # its question first
    out = _says(capsys, 'all')
    assert out.count('Agent(') == 1 and '-Agent checky-7' in out
    _worker(capsys, 'checky-7', 'abc12349', 'other', 'checky', resume=True)
    assert not [x for x in crash.lines() if 'checky-7' in x]


@pytest.mark.parametrize('kind', ['area', 'agent'])
def test_a_finished_checkpoint_of_an_older_run_finishes_nothing_new(desk, capsys, kind):
    """The same run and agent name as last week: only a step made since this launch or join can finish it."""
    if kind == 'area':
        _areas('a1')
    board.board('leave', session=_worker(capsys, 'devy-a1', 'abc12340'))
    assert util.area_checkpoint('a1', ['wave'])['done']
    _no_launches()
    time.sleep(1.1)
    if kind == 'area':
        _areas('a1')
    join(capsys, type_='devy', agent='devy-a1', run='wave', items=['abc12340'])
    cut_runs(desk)
    assert asked() == ['a1' if kind == 'area' else 'devy-a1']


def _says(capsys, pick):
    """The owner's answer by the kit's own command -> what it printed."""
    i = crash.refresh()['id']
    crash.answer(i)
    return _out(capsys, crash.answer, i, pick)


def test_one_agent_cut_in_a_run_and_without_one_is_two_units(desk, capsys):
    _worker(capsys, 'kitty-a', 'abc12340', 'r1', 'kitty')
    _worker(capsys, 'kitty-a', 'abc12341', '', 'kitty')
    desk.crash()
    board.set_crashed()
    assert asked() == asked() == ['kitty-a', 'kitty-a'] and crash_gate.ask_first(task='abc12341')


def test_a_step_that_left_ends_no_area_he_left_out(desk, capsys, monkeypatch):
    """The area's first agent finished and left, its devy had not joined; then the launch record is cleaned."""
    _starts(monkeypatch)
    _areas('a1', 'a2')
    _worker(capsys, 'devy-a1', 'abc12340')
    board.board('leave', session=join(capsys, type_='planny', agent='planny-a2', run='wave', items=['abc12341'])[2])
    cut_runs(desk)
    assert asked() == ['a1', 'a2']
    _says(capsys, '1')
    _no_launches()
    crash.refresh()
    assert any('a2' in x for x in crash.left_lines()) and crash_gate.ask_first(task='abc12341')
    assert '-Agent devy-a2' in _out(capsys, start.start, run='wave')   # its known agent is done: the area goes on with its devy


@pytest.mark.parametrize('who', ['devy-a1', 'kitty-h', 'checky-9'])
def test_a_task_only_the_row_names_waits_for_the_answer(desk, capsys, monkeypatch, who):
    _starts(monkeypatch)
    _areas('a1', 'a2')
    _worker(capsys, 'devy-a2', 'abc12341')
    _worker(capsys, who, 'abc77777', typ=who.partition('-')[0])
    cut_runs(desk)
    out = _out(capsys, start.start, task='abc77777')
    assert 'NOT STARTED' in out and not _went(out)
    _says(capsys, 'none')
    assert crash_gate.ask_first(task='abc77777')


def test_a_check_code_two_areas_share_makes_no_tester_a_helper(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'a1', 'items': 'abc12340 F1'}, {'id': 'a2', 'items': 'abc12341 F1'}]})
    _worker(capsys, 'checky-5', 'abc12340 F1', typ='checky')
    cut_runs(desk)
    crash.refresh()
    _no_launches()
    assert '-Agent checky-5' in _says(capsys, '1') and not crash_gate.ask_first('checky-5', 'wave')


def test_a_pick_without_records_starts_its_devy_or_says_why_not(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    _areas('a3')
    _worker(capsys, 'revy-a3', 'abc12340', typ='revy')
    _qa(capsys)
    cut_runs(desk)
    assert sorted(asked()) == ['', 'a3']
    _no_launches()
    out = _says(capsys, 'all')
    assert '-Agent devy-a3' in out and 'NOT STARTED qa-1' in out and out.count('Agent(') == 1


@pytest.mark.parametrize('stop', [('run', 'wave'), ('task', 'abc12340'), ('all', '')])
def test_what_the_owner_stopped_is_kept_until_he_starts_it(desk, capsys, stop):
    """N22: cleanup removed a stopped run's launch record after 72 h and its rows after 168 h: after a long weekend there was nothing to start."""
    _areas('a1')
    _worker(capsys, 'devy-a1', 'abc12340')
    checkpoint.checkpoint(agent='devy-a1', run='wave', step='build', evidence='x', next='ship')
    row, = [b for b in util.read_json_files(board.board_dir()) if b['agent'] == 'devy-a1']
    rec = next(r for r in util.read_json_files(paths.kit_path('launches')) if r.get('script'))
    want = {osp.normcase(osp.abspath(x)) for x in (row['_file'], osp.dirname(paths.checkpoint_file('devy-a1', 'wave')))}
    assert not want & crash.kept()
    s = stops.add_stop(*stop)
    assert want <= crash.kept()   # however old: no age is asked
    stops.clear_stops([s['id']])
    util.update_entry(rec['_file'], lambda x: {**x, 'paused': '2026-01-01T00:00:00Z'})
    assert want | {osp.normcase(osp.abspath(rec['_file']))} <= crash.kept()
    util.update_entry(rec['_file'], lambda x: {**x, 'completed': '2026-01-02T00:00:00Z'})
    assert not want & crash.kept()


def test_a_helpers_command_starts_the_helper_alone(desk, capsys, monkeypatch):
    """It is on the tasks of two areas: asked about once none of them is open, its row kept till then; one agent's word starts that agent, a stop of its task or run holds it."""
    _starts(monkeypatch)
    _areas('a1', 'a2')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'devy-a2', 'abc12341')
    join(capsys, type_='checky', agent='checky-9', run='wave', items=['abc12340', 'abc12341'])
    checkpoint.checkpoint(agent='checky-9', run='wave', step='build', evidence='x', next='ship')
    cut_runs(desk)
    row, = [b for b in util.read_json_files(board.board_dir()) if b['agent'] == 'checky-9']
    kept = lambda: osp.normcase(osp.abspath(row['_file'])) in crash.kept()
    crash.refresh()
    assert kept() and not _went(_out(capsys, start.start, run='wave', agent='checky-9'))   # its areas are open: the run starts it
    _says(capsys, 'none')
    assert asked() == ['checky-9'] and kept() and not _went(_out(capsys, start.start, run='wave', agent='checky-9'))   # its question first
    _says(capsys, 'none')
    for stop in (('task', 'abc12341'), ('run', 'wave')):   # one agent's word lifts no stop of its task or run
        stops.add_stop(*stop)
        assert not _went(_out(capsys, start.start, run='wave', agent='checky-9')) and stops.stops()
        stops.clear_stops([s['id'] for s in stops.stops()])
    assert start.start(task='abc12340', agent='checky-9') == 2
    out = _out(capsys, start.start, run='wave', agent='checky-9')
    assert out.count('Agent(') == 1 and '-Agent checky-9' in out and crash_gate.ask_first('devy-a1', 'wave')


@pytest.mark.parametrize('lost', ['question', 'at', 'id'])
def test_an_ask_file_that_lost_a_field_stops_no_session_start_and_no_question(desk, capsys, lost):
    _worker(capsys, 'kitty-a', 'abc12340', 'ra', 'kitty')
    desk.crash()
    i = crash.refresh()['id']
    util.update_entry(osp.join(paths.kit_path('decisions'), f'{i}.json'), lambda x: {k: v for k, v in x.items() if k != lost})
    assert len([x for x in crash.lines() if 'kitty-a' in x]) == 1
    out = _out(capsys, start.start, ask=crash.refresh()['id'])
    assert crash.QUESTION in out and 'abc12340' in out and '-Agent kitty-a' not in out


@pytest.mark.parametrize('save', [1, 2])
def test_a_session_that_dies_between_two_saves_loses_no_unit(desk, capsys, monkeypatch, save):
    """Cut again after his yes, the member moves to a new ask: the new one is stored first, then the old one lets go of it."""
    _worker(capsys, 'devy-a1', 'abc12340')
    desk.crash()
    i = crash.refresh()['id']
    _says(capsys, 'all')
    _worker(capsys, 'devy-a1', 'abc12340', resume=True)
    desk.crash()
    n, real = [], crash._save
    def dies(o):
        n.append(o['id'])
        if len(n) == save:
            raise KeyboardInterrupt
        real(o)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(crash, '_save', dies)
        crash.refresh()
    assert asked() == asked() == ['devy-a1']
    assert [u['members'] for a in crash._asks() if a['id'] == i for u in a['units']] == [[]]   # its copy there would hold the task for ever


@pytest.mark.parametrize('save', [1, 2])
def test_a_session_that_dies_while_it_stores_the_answer_asks_the_unshown_unit(desk, capsys, monkeypatch, save):
    _worker(capsys, 'kitty-s', 'abc12345', 'rs', 'kitty')
    _worker(capsys, 'kitty-l', 'abc12346', 'rl', 'kitty')
    desk.crash()
    o = crash.refresh()
    o['units'][0]['shown'] = True
    crash._save(o)
    n, real, files = [], crash._save, [r['_file'] for r in util.read_json_files(board.board_dir())]
    def dies(a):
        n.append(1)
        if len(n) == save:
            raise KeyboardInterrupt
        real(a)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(crash, '_save', dies)
        crash.answer(o['id'], 'all')
    for f in files:
        os.remove(f)
    assert sorted(asked()) == ['kitty-l', 'kitty-s']   # both saves or none: he is asked again about all, in one ask
    assert len([a for a in crash._asks() if a['status'] == 'pending']) == 1


def test_a_start_line_alone_is_no_sign_that_a_pick_went_on(desk, capsys):
    """Its board row is lost: the line reserves its work record, which nobody has taken yet."""
    tok = _worker(capsys, 'kitty-k', 'abc12345', 'rk', 'kitty')
    desk.crash()
    crash.refresh()
    os.remove(osp.join(board.board_dir(), f'{tok}.json'))
    assert 'Work unit' in _says(capsys, 'all')
    crash.refresh()
    assert any('kitty-k' in x for x in crash.lines())


@pytest.mark.parametrize('how', ['closed', 'relaunched', 'an agent of it joined'])
def test_a_run_without_areas_is_off_the_ask_once_it_goes_on(desk, capsys, how):
    """No agent of it ever joined: its own record speaks for it, or without one the first agent that starts."""
    _qa(capsys)
    cut_runs(desk)
    assert asked() == [''] and crash_gate.ask_first(run='qa-1')
    if how == 'closed':
        r, = util.read_json_files(paths.kit_path('launches'))
        util.update_entry(r['_file'], lambda x: {**x, 'completed': paths.kit_stamp()})
    elif how == 'relaunched':
        answer()
        launched('qa-1-b', script='D:/k/workflows/testy.js', args={'runDir': 'D:/qa/qa-1-b', 'brief': 'D:/b/qa-1.resume.md'})
    else:
        answer(('', 'qa-1'))   # its join needs his yes
        _no_launches()
        _worker(capsys, 'checky-3', 'abc12340', 'qa-1', 'checky')
    assert asked() == [] and crash.lines() == crash.left_lines() == [] and not crash_gate.ask_first(run='qa-1')


def test_a_handoff_somebody_closed_is_off_the_ask(desk, capsys):
    tok = join(capsys, type_='kitty', agent='kitty-h', run='rh', items=['abc12346'])[2]
    board.board('leave', session=tok, handoff='D:/h.md')
    desk.crash()
    assert asked() == ['kitty-h']
    _row(tok, continuedBy='closed: landed')
    assert asked() == [] and not crash_gate.ask_first('kitty-h', 'rh')


def test_a_lost_row_of_a_join_without_his_yes_is_asked_again(desk, capsys, monkeypatch):
    """A join no gate held, as before the gate or by a resumed window."""
    monkeypatch.setattr(board, '_join_waits', lambda *a, **k: '')
    _worker(capsys, 'kitty-k', 'abc12345', 'rk', 'kitty')
    desk.crash()
    assert asked() == ['kitty-k']
    tok = _worker(capsys, 'kitty-k', 'abc12345', 'rk', 'kitty', resume=True)
    os.remove(osp.join(board.board_dir(), f'{tok}.json'))
    desk.crash()
    assert asked() == ['kitty-k'] and crash_gate.ask_first('kitty-k', 'rk')


def test_a_lost_row_of_a_later_life_finishes_nothing(desk, capsys):
    """Resumed, cut again, its new row lost: the work record names the later life and is open, so the old row's word is no finish."""
    _worker(capsys, 'kitty-k', 'abc12345', 'rk', 'kitty')
    desk.crash()
    assert asked() == ['kitty-k']
    answer(('kitty-k', 'rk'))
    tok = _worker(capsys, 'kitty-k', 'abc12345', 'rk', 'kitty', resume=True)
    os.remove(osp.join(board.board_dir(), f'{tok}.json'))
    desk.crash()
    assert [x for x in crash.lines() if 'never started' in x and 'kitty-k' in x]   # its join needed his yes, and that still holds: named with its start line, not finished


def test_a_built_area_is_named_and_an_agent_cut_in_it_is_asked(desk, capsys):
    """Its devy finished: named as built, no question of its own; its shippy joins after that and is cut: an option, of the shippy alone."""
    _areas('a1')
    board.board('leave', session=_worker(capsys, 'devy-a1', 'abc12340'))
    cut_runs(desk)
    assert asked() == [] and [x for x in crash.lines() if '1 areas of wave: build ended, review / merge not confirmed' in x]
    _worker(capsys, 'shippy-a1', 'abc12340', typ='shippy')
    desk.crash()
    assert asked() == ['a1'] and not [x for x in crash.lines() if 'build ended' in x]
    assert [m['name'] for u in crash.refresh()['units'] for m in u['members']] == ['shippy-a1']


@pytest.mark.parametrize('word', ['all', 'none'])
def test_one_answer_covers_the_built_areas_of_a_cut_run(desk, capsys, monkeypatch, word):
    """Beside other work a built area is an option, marked; listing it starts nothing, an older one stays out of the question."""
    _areas('a1', 'a2')
    _starts(monkeypatch)
    board.board('leave', session=_worker(capsys, 'devy-a1', 'abc12340'))
    _worker(capsys, 'devy-a2', 'abc12341')
    cut_runs(desk)
    held = lambda: [bool(crash_gate.ask_first(a, 'wave')) for a in ('devy-a1', 'devy-a2')]
    assert asked() == ['a1', 'a2'] and held() == [True, True]
    o = crash.refresh()
    said = _out(capsys, crash.answer, o['id'])
    assert said.count('build ended, review / merge open: wave a1') == 1 and said.count('build ended') == 1 and held() == [True, True]
    f = osp.join(paths.kit_path('decisions'), f"{o['id']}.json")
    mark = lambda **k: util.update_entry(f, lambda x: {**x, 'units': [{**u, **k} if u['agent'] == 'a1' else u for u in x['units']]})
    mark(old=True)
    assert asked() == ['a2'] and [x for x in crash.left_lines() if 'wave a1' in x] and held() == [True, True]
    mark(old=False)
    _says(capsys, word)
    assert asked() == [] and held() == [word == 'none'] * 2
    for b in util.read_json_files(board.board_dir()):   # cleaned: only this row said that its build had ended
        if b.get('agent') == 'devy-a1' and word == 'none':
            os.remove(b['_file'])
            shutil.rmtree(osp.dirname(paths.checkpoint_file('devy-a1', 'wave')), ignore_errors=True)
    assert asked() == [] and held()[0] == (word == 'none')


def test_a_unit_that_cannot_be_read_is_kept_and_named_and_its_work_asked_again(desk, capsys):
    _worker(capsys, 'kitty-a', 'abc12340', 'ra', 'kitty')
    _worker(capsys, 'kitty-b', 'abc12341', 'rb', 'kitty')
    desk.crash()
    i = crash.refresh()['id']
    f = osp.join(paths.kit_path('decisions'), f'{i}.json')
    util.update_entry(f, lambda x: {**x, 'units': [{k: v for k, v in u.items() if k != 'what'} if u['agent'] == 'kitty-b' else u for u in x['units']]})
    assert asked() == ['kitty-a', 'kitty-b'] and [x for x in crash.lines() if f'1 unit(s) of {i} cannot be read' in x]
    _says(capsys, 'all')
    for a, t, r in (('kitty-a', 'abc12340', 'ra'), ('kitty-b', 'abc12341', 'rb')):
        board.board('leave', session=_worker(capsys, a, t, r, 'kitty', resume=True))
    crash.refresh()
    with open(f, encoding='utf-8') as h:   # nothing else is open in it: still on disk, still named
        assert [u['agent'] for u in json.load(h)['unread']] == ['kitty-b'] and osp.normcase(osp.abspath(f)) in crash.kept()
    assert [x for x in crash.lines() if 'cannot be read' in x]


@pytest.mark.parametrize('word', ['all', 'none'])
def test_an_answered_ask_takes_no_second_all_or_none(desk, capsys, word):
    _worker(capsys, 'kitty-a', 'abc12340', 'ra', 'kitty')
    _worker(capsys, 'kitty-b', 'abc12341', 'rb', 'kitty')
    desk.crash()
    i = crash.refresh()['id']
    _says(capsys, '1')
    capsys.readouterr()
    assert crash.answer(i, word) == 1 and 'is answered already' in (out := capsys.readouterr().out) and not _went(out)
    assert [bool(crash_gate.ask_first(a, r)) for a, r in (('kitty-a', 'ra'), ('kitty-b', 'rb'))] == [False, True]


def test_one_living_agent_is_not_started_twice_by_its_name(desk, capsys):
    """No ask knows it: it goes on by itself, unless the caller says he ended it; a name nobody has starts nothing."""
    _worker(capsys, 'kitty-k', 'abc12345', 'rk', 'kitty')
    out = _out(capsys, start.start, run='rk', agent='kitty-k')
    assert 'still runs' in out and not _went(out)
    out = _out(capsys, start.start, run='rk', agent='kitty-k', takeover='kitty-k')
    assert _went(out) and key_of(out), out
    out = _out(capsys, start.start, run='rk', agent='kitty-x')
    assert 'no open work of kitty-x' in out and not _went(out)


def test_one_launch_record_that_cannot_be_written_leaves_no_other_unmarked(desk, capsys, monkeypatch):
    from bossy.lib import launch
    _areas('a1')
    _areas('b1', wave='other')
    desk.dead.add(1)
    real = util.update_entry
    monkeypatch.setattr(util, 'update_entry', lambda f, *a, **k: 1 / 0 if 'self-wave' in f else real(f, *a, **k))
    launch.mark_cut()
    assert {r['run']: bool(r.get('crashed')) for r in util.read_json_files(paths.kit_path('launches'))} == {'wave': False, 'other': True}


@pytest.mark.parametrize('how', ['at once', 'after a no', 'a handoff', 'its row cleaned'])
def test_what_he_dropped_is_never_asked_nor_started_again(desk, capsys, how):
    tok = _worker(capsys, 'kitty-a', 'abc12340', 'ra', 'kitty')
    if how == 'a handoff':
        board.board('leave', session=tok, handoff='D:/h.md')
    desk.crash()
    i = crash.refresh()['id']
    if how != 'at once':
        answer()
    _out(capsys, start.start, ask=i, drop='1')
    if how == 'its row cleaned':
        os.remove(osp.join(board.board_dir(), f'{tok}.json'))
    assert asked() == asked() == [] and crash.lines() == [] and osp.normcase(osp.join(paths.kit_path('decisions'), f'{i}.json')) in crash.kept()
    assert crash_gate.ask_first('kitty-a', 'ra') and not _went(_out(capsys, start.start, all_=True))
    assert _went(_out(capsys, start.start, ask=i, pick='1'))   # only his later word


def test_an_agent_cut_after_its_unit_was_closed_is_asked(desk, capsys):
    """Its relaunch is closed while it still works: its last beat is older than that look, the cut is not."""
    _areas('a1')
    _worker(capsys, 'devy-a1', 'abc12340')
    cut_runs(desk)
    crash.refresh()
    answer(('a1', 'wave'))
    launched('wave-2', script='D:/k/workflows/buildy.js', args={'run': 'wave-2', 'brief': 'D:/l/wave.resume.md', 'agents': [{'id': 'a1', 'items': 'abc12340 x', 'area': 'a1'}]})
    _worker(capsys, 'devy-a1', 'abc12340', 'wave-2')
    util.update_entry(osp.join(paths.kit_path('launches'), 'self-wave-2.json'), lambda x: {**x, 'completed': paths.kit_stamp()})
    time.sleep(0.01)
    assert asked() == [] and [m['state'] for a in crash._asks() for u in a['units'] for m in u['members']] == ['ended']
    time.sleep(1.1)
    desk.crash()
    assert asked() and crash_gate.ask_first(task='abc12340')


@pytest.mark.parametrize('ended', [{'run': 'ra', 'agent': 'kitty-a', 'status': 'stopped', 'force': True}, {'status': 'open'}])
@pytest.mark.parametrize('dies', [False, True])
def test_a_unit_its_agent_left_open_or_was_stopped_in_starts_on_his_word(desk, capsys, ended, dies):
    tok = _worker(capsys, 'kitty-a', 'abc12340', 'ra', 'kitty')
    board.claim_worktree(tok, desk.wt)
    board.board('leave', **{**ended, **({} if 'run' in ended else {'session': tok})})
    if dies:
        desk.crash()
    assert not crash_gate.ask_first('kitty-a', 'ra') and not crash_gate.ask_first(path=desk.wt)
    assert _went(_out(capsys, start.start, task='abc12340')) and _went(_out(capsys, start.start, run='ra'))


@pytest.mark.parametrize('scope', [('all', ''), ('run', 'ra')])
def test_start_all_starts_what_its_stop_held_through_a_cut(desk, capsys, scope):
    _worker(capsys, 'devy-a', 'abc12340', 'ra')
    stops.add_stop(*scope)
    desk.crash()
    assert asked() == [] and '-Agent devy-a' in _out(capsys, start.start, all_=True) and asked() == []


def test_a_stop_is_named_not_an_ask_that_does_not_show_the_work(desk, capsys):
    _worker(capsys, 'devy-a', 'abc12340', 'ra')
    desk.crash()
    crash.refresh()
    stops.add_stop('task', 'abc12340')
    out = _out(capsys, start.start, run='ra')
    assert not _went(out) and 'a stop holds it' in out and 'start -Ask' not in out


def _clean(what):
    """Records lost by force: launch records, board rows, or both; `kept`: all that no cleanup is told to keep."""
    keep = crash.kept() if what == 'kept' else set()
    for d in {'launch': ['launches'], 'rows': ['board'], 'both': ['launches', 'board'], 'kept': ['launches', 'board', 'decisions']}.get(what, []):
        for f in (osp.join(paths.kit_path(d), f) for f in os.listdir(paths.kit_path(d)) if f.endswith('.json')):
            if osp.normcase(osp.abspath(f)) not in keep:
                os.remove(f)


LOST = ('', 'launch', 'rows', 'both')


@pytest.mark.parametrize('before', LOST)
@pytest.mark.parametrize('word,after', [('', '')] + [(w, x) for w in ('all', 'none', '1') for x in LOST])
def test_every_unit_is_asked_or_named_whatever_happens(desk, capsys, monkeypatch, before, word, after):
    """Units stored = units asked + units a line names: with records lost before or after the answer, nine days, a cleanup."""
    _starts(monkeypatch)
    monkeypatch.setattr(start, '_owed', lambda *a: None)
    _areas('alpha', 'beta')
    _worker(capsys, 'devy-alpha', 'abc12340')
    _worker(capsys, 'kitty-gamma', 'abc12345', 'rk', 'kitty')
    board.board('leave', session=join(capsys, type_='kitty', agent='kitty-delta', run='rd', items=['abc12346'])[2], handoff='D:/h.md')
    cut_runs(desk)
    names = {'alpha', 'beta', 'kitty-gamma', 'kitty-delta'}
    crash.refresh()

    def nothing_lost(when):
        open_ = set(asked())
        said = _out(capsys, lambda: (util.emit(crash.lines()), start.start(list_=True)))
        assert {n for n in names if not any(a in (n, f'devy-{n}') for a in open_) and n not in said} == set(), when
        assert len(open_) == len(asked()), when   # each once

    _clean(before)
    nothing_lost('before the answer')
    if word:
        _says(capsys, word)
        _clean(after)
        nothing_lost('after the answer')
    now = util.now
    monkeypatch.setattr(util, 'now', lambda: now() + datetime.timedelta(days=9))
    nothing_lost('nine days later')
    _clean('kept')
    nothing_lost('after a cleanup')


def _quiet_row(capsys, minutes, **kw):
    tok = join(capsys, type_='kitty', agent='kitty-q', run='r1', **kw)[2]
    old = (util.now() - datetime.timedelta(minutes=minutes)).isoformat()
    _row(tok, joined=old, beat=old)
    return tok


def _status(tok):
    return next(r for r in board.rows() if r['session'] == tok)


def test_a_quiet_row_with_a_growing_transcript_is_not_taken_over(desk, capsys, tmp_path):
    """N559: an open checkpoint and no beat are not death while the transcript is written."""
    tx = tmp_path / 't.jsonl'
    tx.write_text('{}', encoding='utf-8')
    tok = _quiet_row(capsys, 8)
    _row(tok, transcript=str(tx))
    cf = paths.checkpoint_file('kitty-q', 'r1')
    os.makedirs(osp.dirname(cf), exist_ok=True)
    with open(cf, 'w', encoding='utf-8') as fh:
        json.dump({'next': 'x', 'run': 'r1'}, fh)
    assert 'RESUME' not in join(capsys, type_='kitty', agent='kitty-q', run='r1')[1] and _status(tok)['status'] == 'working'


@pytest.mark.parametrize('mark', [{'takenOverBy': 'kitty-q-new'}, {'status': 'left', 'handoffBrief': 'b.md'}])
def test_a_replaced_or_handed_off_row_leaves_nothing(desk, capsys, mark):
    """N31, N309: its late `board leave` writes nothing."""
    tok = _quiet_row(capsys, 1)
    _row(tok, **mark)
    cf = paths.checkpoint_file('kitty-q', 'r1')
    os.makedirs(osp.dirname(cf), exist_ok=True)
    with open(cf, 'w', encoding='utf-8') as fh:
        json.dump({'next': 'x', 'run': 'r1'}, fh)
    before = _status(tok)
    assert board.board('leave', session=tok) == 0 and 'nothing changed' in capsys.readouterr().out
    assert _status(tok) == before and not json.load(open(cf, encoding='utf-8')).get('done')


def test_two_empty_areas_are_not_one_line_of_work():
    """N560."""
    a, b = ({'type': 'kitty', 'run': r} for r in ('small-7a', 'small-7b'))
    assert not board.run_lineage(a, b) and board.run_lineage({**a, 'subject': 's'}, {**b, 'subject': 's'})


def test_a_sign_given_while_the_rows_are_read_wins(desk, capsys, monkeypatch):
    """N561."""
    tok = _quiet_row(capsys, 1)
    monkeypatch.setattr(board, 'holder_gone', lambda e, every=None: _row(e['session'], beat=util.now().isoformat()) or True)
    assert board.set_crashed() == [] and _status(tok)['status'] == 'working'


def test_a_join_that_dies_closes_no_row(desk, capsys, monkeypatch):
    """N563: the new row is written first."""
    tok = _quiet_row(capsys, 30, worktrees=['x'])
    _row(tok, holderPid=None)

    def boom(*a, **k):
        raise OSError('cut')
    monkeypatch.setattr(board.jsonio, 'write_state', boom)
    with pytest.raises(OSError):
        board.board('join', type_='kitty', agent='kitty-q', run='r1', resume=True, worktrees=['x'])
    assert _status(tok)['status'] == 'working'


def test_an_open_launch_without_a_name_hides_no_crash(desk, capsys):
    """N562."""
    join(capsys, type_='kitty', agent='kitty-n')
    desk.crash()
    with open(osp.join(paths.kit_path('launches'), 'self-x.json'), 'w', encoding='utf-8') as fh:
        json.dump({'script': 'x'}, fh)
    assert 'kitty-n' in asked()


def test_the_join_of_the_quiet_agent_itself_takes_its_row_over(desk, capsys, tmp_path, monkeypatch):
    """Its own transcript grows by the join: no second agent."""
    from bossy.lib import units
    tx = tmp_path / 't.jsonl'
    tx.write_text('{}', encoding='utf-8')
    tok = _quiet_row(capsys, 20)
    _row(tok, transcript=str(tx))
    cf = paths.checkpoint_file('kitty-q', 'r1')
    os.makedirs(osp.dirname(cf), exist_ok=True)
    with open(cf, 'w', encoding='utf-8') as fh:
        json.dump({'next': 'x', 'run': 'r1'}, fh)
    monkeypatch.setattr(units, 'caller_tx', lambda: str(tx))
    assert 'RESUME' in join(capsys, type_='kitty', agent='kitty-q', run='r1')[1] and _status(tok)['status'] == 'left'


def test_a_replaced_agent_that_leaves_by_id_spares_its_successor(desk, capsys, monkeypatch):
    """N31: two rows of one id; the old one's `leave -Agent` is about its own row, and one live twin keeps the checkpoint open."""
    from bossy.lib import units
    old = _quiet_row(capsys, 1)
    new = 'kitty-q-succ'
    util.write_state(osp.join(board.board_dir(), f'{new}.json'), {**_status(old), 'session': new, 'transcript': 'b/new.jsonl'})
    cf = paths.checkpoint_file('kitty-q', 'r1')
    os.makedirs(osp.dirname(cf), exist_ok=True)
    with open(cf, 'w', encoding='utf-8') as fh:
        json.dump({'next': 'x', 'run': 'r1'}, fh)
    done = lambda: json.load(open(cf, encoding='utf-8')).get('done')
    _row(old, takenOverBy=new, status='left', transcript='a/old.jsonl')
    monkeypatch.setattr(units, 'caller_tx', lambda: 'a/old.jsonl')
    assert board.board('leave', agent='kitty-q', run='r1') == 0 and _status(new)['status'] == 'working' and not done() and 'replaced you' in capsys.readouterr().out
    _row(old, takenOverBy='', status='working')
    assert board.board('leave', session=old, force=True) == 0 and not done()   # a live twin
