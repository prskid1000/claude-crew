"""units (bossy/lib/units.py, _kit/work.py): a cut kitty goes on from its unit key alone; joins, takeovers, handoffs, landings and late verbs keep one
record per unit. Usage: python -X utf8 kitlib/tests/kit_tests.py --area units.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, subprocess, time, types
import os.path as osp

import pytest

from _kit import jsonio, paths, stops, work
from bossy import ctx_hook
from bossy.lib import board, crash, land_train, orphans, start, units, util
from crafty.lib import checkpoint
from helpers import answer, asked, cut_runs, join, key_of, launched, repo, sweep_after


OWN = units.own_transcript   # desk stubs it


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
    for has in ('Never touch b.py', 'Also do c.py', 'DONE (never again) commit abc1234', 'a.py:3', 'a.py:5-14 (edited)', 'RAN last python t.py', 'SAID last Half of a.py is done', '+three', 'NEXT write the second case', 'UNDER WAY when it ended: wt commit -MessageFile m2.txt'):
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
    for i, steps in enumerate(((), (('report', ''),))):
        row, rec = landed(f'kitty-done{i}', f'abc1235{i}', *steps, ('done', 'none'), ('worktree removed', ''))
        assert row['finished'] and rec['done'] and f'kitty-done{i}' not in asked()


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


@pytest.mark.real
@pytest.mark.parametrize('verb', ['remove', 'claim'])
def test_a_late_worktree_verb_leaves_the_next_key_good(desk, capsys, monkeypatch, tmp_path, verb):
    from crafty.lib import wt
    repo(desk.wt)
    two = str(tmp_path / 'two')
    subprocess.run(['git', '-C', desk.wt, 'worktree', 'add', '-q', '-b', 'kit/two', two], check=True)
    tok = join(capsys, type_='kitty', agent='kitty-r', run='kitty-r', items=['abc12345'])[2]
    if verb == 'remove':
        board.claim_worktree(tok, two)
    key, caller = [], work.caller

    def takeover(*a, **k):   # it comes after the git work, before the note
        got = caller(*a, **k)
        if not key:
            capsys.readouterr()
            start.start(task='abc12345', takeover='kitty-r')
            key.append(key_of(capsys.readouterr().out))
        return got
    if verb == 'claim':
        start.start(task='abc12345', takeover='kitty-r')
        key.append(key_of(capsys.readouterr().out))
        board.claim_worktree(tok, two)
    else:
        monkeypatch.setattr(work, 'caller', takeover)
        assert not wt.wt('remove', dir=two, session=tok, force=True) and not osp.exists(two)
    rc, out, _ = join(capsys, unit=key[0])
    assert rc == 0 and ('DONE (never again) worktree removed' in out) is (verb == 'remove'), out


@pytest.mark.parametrize('route', ['run end', 'recover'])
def test_recover_and_a_run_end_leave_an_open_unit_cut_or_working(desk, capsys, kitbag, tmp_path, monkeypatch, route):
    from bossy.lib import outcomes
    admin = kitbag.plugin('admin')
    tok = join(capsys, type_='kitty', agent='kitty-r', run='r1', items=['abc12345'])[2]
    f = osp.join(board.board_dir(), f'{tok}.json')
    util.update_entry(f, lambda x: {**x, 'joined': '2026-01-01T00:00:00+00:00', 'beat': '2026-01-01T00:00:00+00:00', 'transcript': ''})
    if route == 'run end':
        lf = tmp_path / 'launch.json'
        lf.write_text('{"run": "r1"}', encoding='utf-8')
        outcomes.close_run_rows([str(lf)])
        assert work.row(tok)['status'] == 'working' and not work.read('kitty-r.kit').get('done')
        return
    monkeypatch.setattr(admin, 'kit_path', lambda n, kit=None, **k: paths.kit_path(n, **k))
    admin.cmd_recover(str(tmp_path), True)
    row = work.row(tok)
    assert row['status'] == 'left' and row['crashed'] and not row.get('finished') and not work.read('kitty-r.kit').get('done') and asked() == ['kitty-r']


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
    assert crash.start_units([{'kind': 'handoff', 'agent': n, 'run': n, 'what': n, 'members': {'agents': {n: []}}} for n in ('kitty-h1', 'kitty-h2')]) == 0
    out = capsys.readouterr().out
    assert 'NOT STARTED kitty-h1' in out and 'NOT STARTED kitty-h2' in out


def test_a_handoff_with_the_same_task_gets_a_record_and_a_number_its_own_unit(desk, capsys):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-a', run='r1', items=['abc12345'], area='kit')
    board.board('leave', session=tok, handoff='D:/a.md')
    _, out, new = join(capsys, type_='kitty', agent='kitty-b', run='r1', items=['abc12345'], area='kit')
    assert work.row(new)['unit'].startswith('kitty-b.kit#') and 'no work record' not in out and work.read('kitty-a.kit')['done']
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
    _, _, a = join(capsys, type_='kitty', agent='kitty-a', run='r1')
    board.claim_worktree(a, str(wt))
    board.board('leave', session=a, handoff='D:/a.md')
    _, _, b = join(capsys, type_='kitty', agent='kitty-b', run='r2')
    board.claim_worktree(b, str(wt))   # claimed after the join: the old unit ends, this one has the place
    assert work.read('kitty-a.kit')['done'] and board.norm(work.read('kitty-b.kit')['place']['worktree']) == board.norm(wt)
    work.note(work.row(b), 'commit', 'bbb')
    board.board('leave', session=b, handoff='D:/b.md')
    take, fails = units.take, [OSError('busy')]

    def once(*a, **k):
        if fails:
            raise fails.pop()
        return take(*a, **k)
    monkeypatch.setattr(units, 'take', once)
    _, _, again = join(capsys, type_='kitty', agent='kitty-b', run='r2')
    assert work.row(again)['unit'].startswith('kitty-b.kit#') and [p['proof'] for p in work.read('kitty-b.kit')['parts']][-1] == 'bbb'


def test_an_id_from_another_run_never_takes_its_cut_unit(desk, capsys):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-r', run='run-a')
    work.note(work.row(tok), 'commit', 'aaa')
    desk.crash()
    o = crash.refresh()
    _, out, new = join(capsys, type_='kitty', agent='kitty-r', run='run-b')
    assert 'UNIT ' not in out and work.row(new)['unit'].startswith('kitty-r-2.kit#') and [u['run'] for u in crash.refresh()['units'] if not u.get('gone')] == ['run-a'] and o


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


# ---- the gate over time: what he left out, a cut nobody has marked, an agent resumed, who takes a task over
def _row(tok, **k):
    util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, **k})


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
    assert crash.refresh() is None and [k for k in names if not crash.ask_first(**k)] == []
    now = util.now
    monkeypatch.setattr(util, 'now', lambda: now() + datetime.timedelta(days=8))
    assert [k for k in [{'agent': 'kitty-h', 'run': 'rh'}, {'task': 'abc12346'}] if not crash.ask_first(**k)] == []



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
    assert crash.refresh() is None and crash.ask_first('checky-1', 'qa-1') and crash.ask_first('shippy-a1', 'wave')
    capsys.readouterr()
    assert start.start(run='wave') == 0 and '-Agent shippy-a1' in capsys.readouterr().out and not crash.ask_first('shippy-a1', 'wave')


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
    assert asked() == ['devy-a1'] and crash.ask_first('devy-a1', 'wave') and crash.ask_first(task='abc12345')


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


def test_a_run_cut_more_than_a_week_ago_starts_on_his_word(desk, capsys, monkeypatch):
    got = _runs_started(monkeypatch)
    _wave(capsys, at=(util.now() - datetime.timedelta(days=8)).isoformat())
    desk.dead.add(1)
    assert crash.ask_first(task='abc12345') or crash.ask_first(run='wave')
    assert start.start(run='wave') == 0 and got[0]['hours'] == crash.AGE
    assert 'never asked' in crash.ask_first(task='abc12345')


def test_a_finished_run_nobody_closed_is_not_cut(desk, capsys, monkeypatch):
    from bossy.lib import stop, supervise
    _wave(capsys)
    monkeypatch.setattr(stop, 'close_finished_runs', lambda *a: [util.update_entry(r['_file'], lambda x: {**x, 'completed': paths.kit_stamp()}) for r in util.read_json_files(paths.kit_path('launches'))])
    desk.dead.add(1)
    _swept(supervise.sec_board)
    assert asked() == []


def test_work_cut_long_before_the_first_ask_starts_on_his_word_only(desk, capsys):
    old = join(capsys, type_='kitty', agent='kitty-o', run='ro', items=['abc12345'])[2]
    desk.crash()
    long_ago = (util.now() - datetime.timedelta(days=3)).isoformat()
    _row(old, crashed=long_ago, beat=long_ago)
    join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12346'])
    desk.crash()
    assert asked() == ['kitty-n']
    answer(('kitty-n', 'rn'))
    assert 'never asked' in crash.ask_first(task='abc12345')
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
    assert crash.ask_first('devy-r', 'rr')
    os.utime(tx, (time.time() + 5,) * 2)   # resumed: it writes again
    board.set_crashed()
    assert not crash.ask_first('devy-r', 'rr') and not board.send_to('devy-r').startswith('NOT NOW')
    board.board('beat', session=tok)
    desk.dead.add(2)
    assert crash.ask_first('devy-r', 'rr')   # cut again: the old resume says nothing about now


def test_a_task_goes_by_the_last_beat_not_by_the_mark(desk, capsys, monkeypatch):
    """One who joined and ended in the dead session takes nothing over; one who joined after the cut does, though the mark came later."""
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'], area='api')
    tok = join(capsys, type_='kitty', agent='kitty-b', run='rb', items=['abc12345'], area='tests')[2]
    work.note(work.row(tok), 'done', next_='none')
    board.board('leave', session=tok)
    with monkeypatch.context() as m:
        m.setattr(board, 'set_crashed', lambda: [])
        desk.crash()
        assert crash.ask_first(task='abc12345')
        join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12345'], area='docs')
    board.set_crashed()
    assert asked() == ['kitty-a'] and not crash.ask_first(task='abc12345')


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
    assert crash.ask_first(task='abc12345')
    join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12345'], area='docs')
    assert not crash.ask_first(task='abc12345')


def test_a_living_row_without_a_run_is_not_its_namesake(desk, capsys):
    join(capsys, type_='opsy', agent='opsy-1', run='r1', items=['abc12345'])
    checkpoint.checkpoint(agent='opsy-1', run='r1', step='merge', evidence='x', next='verify')
    desk.crash()
    assert asked() == ['opsy-1']
    answer()
    _row(join(capsys, type_='opsy', agent='opsy-1', run='r2', items=['abc12346'])[2], run='')
    assert not board.send_to('opsy-1').startswith('NOT NOW') and crash.ask_first('opsy-1', 'r1') and crash.ask_first('opsy-1')


def test_a_task_id_of_digits_only_is_a_task(desk, capsys):
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['48213'])
    desk.crash()
    join(capsys, type_='kitty', agent='kitty-l', run='rl', items=['48214'])
    assert asked() == ['kitty-a'] and crash.unanswered(task='48213') and not crash.ask_first(task='48214')
    answer()
    assert crash.ask_first(task='48213')
    capsys.readouterr()
    assert start.start(task='48213') == 0 and key_of(capsys.readouterr().out)


def test_a_place_nobody_knows_waits_while_a_record_is_unreadable(desk, capsys):
    join(capsys, type_='kitty', agent='kitty-a', run='ra', items=['abc12345'])
    desk.crash()
    crash.refresh()
    answer()
    assert not crash.ask_first(branch='kit/x')
    f = work.unit_file('kitty-a.kit')
    for x in (f, f + '.bak'):
        with open(x, 'w', encoding='utf-8') as h:
            h.write('{')
    assert crash.ask_first(branch='kit/x') and not crash.ask_first(task='abc99999')


def test_a_held_flag_shows_the_reason_and_a_bad_gate_says_no(desk):
    flags = [{'level': 'ACT', 'what': 'x', 'action': 'Spawn a fresh kitty', 'next': 'Spawn it', 'gate': g} for g in ({'agent': 'a', 'color': 'red'}, 'kitty-a')]
    assert [(f['level'], 'next' in f, 'gate failed' in f['action']) for f in crash.gate_flags(flags)] == [('WATCH', False, True)] * 2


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
        fl = crash.gate_flags(_swept(supervise.sec_qa_bugs, supervise.sec_failed_testing, auto_fix=False).flags)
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
    n, real = [], crash.units
    monkeypatch.setattr(crash, 'units', lambda *a: n.append(1) or real(*a))
    sw = _swept(supervise.sec_handoffs)
    assert len(crash.gate_flags(sw.flags, sw)) == 3 and len(n) == 1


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


def test_his_word_for_one_agent_starts_that_agent_only(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    _qa(capsys, 'checky-1', 'checky-2')
    cut_runs(desk)
    crash.refresh()
    answer()
    _no_launches()
    out = _out(capsys, start.start, task='abc12340')
    assert 'checky-1' in out and 'checky-2' not in out
    assert not crash.ask_first('checky-1', 'qa-1') and crash.ask_first('checky-2', 'qa-1')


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
    assert {a: bool(crash.ask_first(f'shippy-{a}', 'wave')) for a in ids} == {a: a != pick for a in ids}


@pytest.mark.parametrize('picked', [(), (('a1', 'wave'),)])
def test_a_helper_of_an_answered_area_is_no_new_question(desk, capsys, picked):
    _areas('a1')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'revy-9', 'abc12340', typ='revy')
    cut_runs(desk)
    assert asked() == ['a1']
    answer(*picked)
    _no_launches()
    assert crash.refresh() is None and bool(crash.ask_first('revy-9', 'wave')) is not bool(picked)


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
    'gate agent': (lambda c: bool(crash.ask_first('devy-a1', 'wave')), (True, True, False)),
    'gate task': (lambda c: bool(crash.ask_first(task='abc12340')), (True, True, False)),
    'held': (lambda c: bool(crash.held('devy-a1', 'wave')), (True, True, False)),
    'sweep flag': (lambda c: crash.gate_flags([{'level': 'ACT', 'what': 'x', 'action': 'Spawn it', 'gate': {'agent': 'devy-a1', 'run': 'wave'}}])[0]['level'], ('WATCH', 'WATCH', 'ACT')),
    'asked again': (lambda c: asked(), (['a1', 'a2'], [], [])),
    'session start': (lambda c: ['never started' in x for x in crash.lines()], ([False], [], [True])),
    'start -List': (lambda c: 'abc12340' in _out(c, start.start, list_=True), (True, True, True)),
    'start -Ask': (lambda c: _went(_out(c, start.start, ask=crash._asks()[0]['id'])), (False, False, True)),
    'start -Task': (lambda c: _went(_out(c, start.start, task='abc12340')), (False, True, True)),
    'start -Run': (lambda c: _went(_out(c, start.start, run='wave')), (False, True, True)),
    'member_of': (lambda c: [(u['agent'], bool(u.get('picked'))) for _, u in crash.member_of('devy-a1', 'wave')], ([('a1', False)], [('a1', False)], [('a1', True)])),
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
    assert crash.ask_first('checky-7', 'wave')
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
    assert crash.ask_first('devy-a2', 'wave') and '-Agent devy-a2' in _out(capsys, start.start, run='wave')


def test_an_ask_of_the_old_kit_starts_only_what_its_records_place(desk, capsys, monkeypatch):
    """No members stored: worked out by exact run and area; a unit whose launch record is gone counts as not answered, and he is asked again."""
    _starts(monkeypatch)
    _areas('a1')
    _areas('b1', wave='lost')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'devy-b1', 'abc12345', 'lost')
    cut_runs(desk)
    i = crash.refresh()['id']
    answer(('a1', 'wave'), ('b1', 'lost'))
    f = osp.join(paths.kit_path('decisions'), f'{i}.json')
    util.update_entry(f, lambda x: {**x, 'units': [{k: v for k, v in u.items() if k not in ('members', 'life', 'unplaced')} for u in x['units']]})
    os.remove(osp.join(paths.kit_path('launches'), 'self-lost.json'))
    out = _out(capsys, start.start, ask=i)
    assert 'Workflow(wave' in out and 'lost' not in out.split('more found')[0] and 'devy-b1' not in out
    assert asked() == ['devy-b1'] and crash.ask_first('devy-b1', 'lost') and not crash.ask_first('devy-a1', 'wave')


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
    assert crash.ask_first('kitty-l', 'rl') and not crash.ask_first('kitty-s', 'rs')


def test_open_work_of_a_helper_is_named_and_starts_on_his_word_only(desk, capsys, monkeypatch):
    """The launch record is gone and every area picked: no area starts the helper, so the answer and the session start name it with its command."""
    _starts(monkeypatch)
    _areas('a1')
    _areas('b1', 'b2', wave='other')
    _worker(capsys, 'devy-b1', 'abc12340', 'other')
    _worker(capsys, 'checky-7', 'abc12349', 'other', 'checky')
    cut_runs(desk)
    i = crash.refresh()['id']
    answer(('a1', 'wave'), ('b1', 'other'), ('b2', 'other'))
    assert not [x for x in crash.lines() if 'checky-7' in x]   # its run starts it again
    _no_launches()
    out = _out(capsys, start.start, ask=i)
    line = [x for x in out.splitlines() if 'checky-7' in x]
    assert len(line) == 1 and 'not started by your answer' in line[0] and 'abc12349' in line[0] and 'start -Run other -Agent checky-7' in line[0] and 'Agent(' not in line[0]
    assert [x for x in crash.lines() if 'checky-7' in x]
    out = _out(capsys, start.start, task='abc12349')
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
    assert asked() == asked() == ['kitty-a', 'kitty-a'] and crash.ask_first(task='abc12341')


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
    assert any('a2' in x for x in crash.left_lines()) and crash.ask_first(task='abc12341')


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
    assert crash.ask_first(task='abc77777')


@pytest.mark.parametrize('rows', ['rows', 'no rows'])
@pytest.mark.parametrize('said', ['', 'all', 'none'])
def test_an_ask_of_the_old_kit_loses_no_unit_with_its_records(desk, capsys, monkeypatch, said, rows):
    _starts(monkeypatch)
    _areas('a1')
    _worker(capsys, 'devy-a1', 'abc12340')
    cut_runs(desk)
    i = crash.refresh()['id']
    if said:
        _says(capsys, said)
    util.update_entry(osp.join(paths.kit_path('decisions'), f'{i}.json'), lambda x: {**x, 'units': [{k: v for k, v in u.items() if k not in ('members', 'life', 'unplaced')} for u in x['units']]})
    _no_launches()
    for b in util.read_json_files(board.board_dir()) if rows == 'no rows' else []:
        os.remove(b['_file'])
    first = asked()
    assert len(first) == 1 and first[0].endswith('a1') and asked() == first and crash.ask_first(task='abc12340')
    assert '-Agent devy-a1' in _says(capsys, 'all')


def test_a_check_code_two_areas_share_makes_no_tester_a_helper(desk, capsys, monkeypatch):
    _starts(monkeypatch)
    launched('wave', script='D:/k/workflows/buildy.js', args={'run': 'wave', 'agents': [{'id': 'a1', 'items': 'abc12340 F1'}, {'id': 'a2', 'items': 'abc12341 F1'}]})
    _worker(capsys, 'checky-5', 'abc12340 F1', typ='checky')
    cut_runs(desk)
    crash.refresh()
    _no_launches()
    assert '-Agent checky-5' in _says(capsys, '1') and not crash.ask_first('checky-5', 'wave')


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


def test_a_helpers_command_starts_the_helper_alone(desk, capsys, monkeypatch):
    """It is on the tasks of two areas he said no to; its row stays while it is open."""
    _starts(monkeypatch)
    _areas('a1', 'a2')
    _worker(capsys, 'devy-a1', 'abc12340')
    _worker(capsys, 'devy-a2', 'abc12341')
    join(capsys, type_='checky', agent='checky-9', run='wave', items=['abc12340', 'abc12341'])
    checkpoint.checkpoint(agent='checky-9', run='wave', step='build', evidence='x', next='ship')
    cut_runs(desk)
    _says(capsys, 'none')
    _no_launches()
    line, = [x for x in crash.lines() if 'checky-9' in x]
    assert line.endswith('start -Run wave -Agent checky-9')
    row, = [b for b in util.read_json_files(board.board_dir()) if b['agent'] == 'checky-9']
    assert osp.normcase(osp.abspath(row['_file'])) in crash.kept()
    out = _out(capsys, start.start, run='wave', agent='checky-9')
    assert out.count('Agent(') == 1 and '-Agent checky-9' in out and crash.ask_first('devy-a1', 'wave')
    assert start.start(task='abc12340', agent='checky-9') == 2
    stops.add_stop('run', 'wave')
    assert not _went(_out(capsys, start.start, run='wave', agent='checky-9')) and stops.stops()   # one agent's word lifts no stop of its run
