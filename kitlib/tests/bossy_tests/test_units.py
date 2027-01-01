"""units (bossy/lib/units.py, _kit/work.py): a cut kitty goes on from its unit key alone; joins, takeovers, handoffs, landings and late verbs keep one
record per unit. Usage: python -X utf8 kitlib/tests/kit_tests.py --area units.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, subprocess
import os.path as osp

import pytest

from _kit import jsonio, paths, work
from bossy import ctx_hook
from bossy.lib import board, crash, land_jobs, land_train, orphans, start, units, util
from crafty.lib import checkpoint
from helpers import answer, asked, git, join, key_of, repo, sweep_after


OWN = units.own_transcript   # desk stubs it


@pytest.mark.real
def test_a_cut_kitty_goes_on_from_the_unit_key_alone(desk, capsys, tmp_path):
    repo(desk.wt)
    rc, out, tok = join(capsys, type_='kitty', agent='kitty-x', run='kitty-x', subject='pilot', area='kit')
    row = work.row(tok)
    assert rc == 0 and row['unit'].startswith('kitty-x.kit#1-') and 'UNIT ' not in out   # new work: nothing to go on with
    assert board.board('check', worktree=desk.wt, session=tok) == 0
    work.note(work.row(tok), place={'branch': 'kit/other'})   # it worked in another tree before
    checkpoint.checkpoint(agent='kitty-x', run='kitty-x', step='commit', evidence='abc1234', next='write the second case', dir=desk.wt)
    assert work.read('kitty-x.kit')['place']['branch'] == 'kit/x'   # the old name would keep that branch from its next agent
    git(desk.wt, 'checkout', '-q', '--detach')   # in a rebase: no branch, the recorded one stays
    checkpoint.checkpoint(agent='kitty-x', run='kitty-x', step='commit', evidence='abc1234', next='write the second case', dir=desk.wt)
    assert work.read('kitty-x.kit')['place']['branch'] == 'kit/x'
    git(desk.wt, 'checkout', '-q', 'kit/x')
    work.note({'unit': work.row(tok)['unit']}, place={'worktree': str(tmp_path)})
    assert 'branch' not in work.read('kitty-x.kit')['place']   # another tree: not the old one's branch
    work.note({'unit': work.row(tok)['unit']}, place={'worktree': desk.wt, 'branch': 'kit/x'})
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
    assert asked() == ['kitty-other']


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
    jsonio.write_state(osp.join(paths.kit_path('decisions', create=True), 'dec-l.json'), {'id': 'dec-l', 'status': 'answered', 'question': 'q', 'list': 'list-1a'})
    from bossy.lib import decide
    assert decide.decide('ask', kind='envfix', agent='kitty-s', item='i1', question='The local DB is down: start it?') == 0
    assert not [x for x in kitbag.state_lint() if x[1] == 'decisions']   # `decide record -List` writes `list`, an ask `askedBy`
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


@pytest.mark.real
def test_a_verb_finds_its_unit_by_session_then_name_then_worktree(desk, capsys, monkeypatch, tmp_path):
    """A successor under another id uses the name of its order: its commit and its checkpoint reach the record."""
    from crafty.lib import wt
    repo(desk.wt)
    old = join(capsys, type_='kitty', agent='kitty-p', run='kitty-p', items=['abc12345'])[2]
    board.claim_worktree(old, desk.wt)
    two = join(capsys, unit=key_of(units.prompt('kitty-p.kit')), agent='kitty-n')[2]
    other = join(capsys, type_='kitty', agent='kitty-z', run='run-z')[2]
    who = lambda **k: work.caller(**k).get('session', '')
    assert who(session=two) == who(agent='kitty-p', run='kitty-p') == who(agent='kitty-order', dir=desk.wt) == two
    for kw in ({'session': old}, {'agent': 'kitty-z', 'run': 'other', 'dir': desk.wt}, {'agent': 'steppy-1', 'dir': desk.wt}):   # replaced, with its own row, another type
        assert who(**kw) == '', kw
    checkpoint.checkpoint(agent='kitty-p', run='kitty-p', step='4c', evidence='abc')
    checkpoint.checkpoint(agent='kitty-order', step='4d', evidence='abc', dir=desk.wt)
    with open(osp.join(desk.wt, 'a.py'), 'a', encoding='utf-8') as h:
        h.write('three\n')
    assert wt.wt('commit', dir=desk.wt, message='fix: the third line', agent='kitty-p') == 0
    assert [x['part'] for x in work.read('kitty-p.kit')['parts']] == ['4c', '4d', 'commit']
    put = lambda tok, **kw: util.update_entry(osp.join(board.board_dir(), f'{tok}.json'), lambda x: {**x, **kw})
    both = lambda: (who(agent='kitty-p'), who(agent='kitty-order', dir=desk.wt))
    for old_tx, new_tx, calls, want in (('', '', 'n', two), ('p', '', 'n', two), ('p', '', 'p', ''), ('p', 'n', 'n', two), ('p', 'n', 'p', ''), ('', 'n', 'P', ''), ('p', 'n', 'N', two)):
        put(old, transcript=old_tx and f'/t/agent-{old_tx}.jsonl')   # the guard says who calls: the replaced agent itself writes nothing
        put(two, transcript=new_tx and f'/t/agent-{new_tx}.jsonl')
        monkeypatch.setenv('KIT_TRANSCRIPT', f'/T/agent-{calls}.jsonl')
        assert both() == (want, want), (old_tx, new_tx, calls)
    monkeypatch.setenv('KIT_TRANSCRIPT', '')
    put(two, status='left', crashed='x')
    assert both() == (two, '')   # cut: by its name only
    put(two, status='working', crashed='')
    board.board('leave', session=other)
    assert who(agent='kitty-z', dir=desk.wt) == two   # its own row has ended
    three = join(capsys, unit=key_of(units.prompt('kitty-p.kit')), agent='kitty-m')[2]
    assert who(agent='kitty-p') == three
    again = join(capsys, type_='kitty', agent='kitty-p', run='run-2', items=['abc12346'])[2]   # the name comes back in another run and is taken over there too
    elsewhere = join(capsys, unit=key_of(units.prompt(work.row(again)['unit'].split('#')[0])), agent='kitty-q')[2]
    put(elsewhere, worktrees=[str(tmp_path / 'two')])
    assert who(agent='kitty-p') == '' and who(agent='kitty-p', dir=desk.wt) == three and who(agent='kitty-p', run='run-2') == elsewhere
    assert who(agent='kitty-p', dir=str(tmp_path / 'two')) == elsewhere and who(agent='kitty-p', dir=str(tmp_path / 'three')) == ''


def test_a_land_board_of_the_ended_agent_leaves_the_next_key_good(desk, capsys, monkeypatch):
    tok = join(capsys, type_='kitty', agent='kitty-e', run='kitty-e', items=['abc12345'])[2]
    for k, v in {'_git': lambda *a, **k: ('', []), '_git1': lambda *a, **k: 'abc1234', 'lander_red': lambda *a: ([], []), 'reviewed': lambda *a: True, 'land_wait_line': lambda b: '',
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


def test_a_second_number_held_by_another_agent_is_skipped(desk, capsys):
    """An open second unit whose agent is quiet, not done: a new agent of the run opens a third."""
    join(capsys, type_='kitty', agent='kitty-q', run='kitty-q')
    rec = work.read('kitty-q.kit')
    for unit, name, claims in (('kitty-q.kit', 'kitty-o', rec['claims']), ('kitty-q-2.kit', 'kitty-q9', {})):
        jsonio.write_safe(work.unit_file(unit), {**rec, 'unit': unit, 'last': {**rec['last'], 'name': name}, 'claims': claims})
    got = units.take('', 'kitty-q', 'kitty-q-new', {'unit': '', 'type': 'kitty', 'run': 'kitty-q', 'subject': '', 'area': '', 'items': []})
    assert got[1].startswith('kitty-q-3.kit#')


def test_a_finished_unit_is_closed_and_its_id_starts_empty(desk, capsys, tmp_path, monkeypatch):
    _, _, tok = join(capsys, type_='kitty', agent='kitty-y', run='kitty-y')
    work.note(work.row(tok), 'commit', 'abc')
    assert board.board('leave', session=tok, force=True) == 0 and work.read('kitty-y.kit')['done']
    desk.crash()
    assert crash.refresh() is None and 'is finished' in join(capsys, unit='kitty-y.kit')[1]
    _, out, tok = join(capsys, type_='kitty', agent='kitty-y', run='kitty-y')
    rec = work.read('kitty-y.kit')
    assert 'UNIT ' not in out and not rec.get('parts') and not rec.get('done')
    f = osp.join(board.board_dir(), f'{tok}.json')   # its unit landed while a second tree of its own holds work: the next join keeps that tree, not one a landing holds
    two, landing = str(tmp_path / 'two'), str(tmp_path / 'landing')
    for d in (two, landing):
        os.makedirs(d)
    util.update_entry(f, lambda x: {**x, 'worktrees': [two, landing]})
    monkeypatch.setattr(land_jobs, 'jobs', lambda kind='': [{'dir': landing}])
    assert board.board('leave', session=tok, force=True) == 0
    _, _, tok = join(capsys, type_='kitty', agent='kitty-y', run='kitty-y')
    assert [osp.basename(w) for w in work.row(tok).get('worktrees') or []] == ['two']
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
    answer(('kitty-m', 'kitty-m'))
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
    answer(('kitty-t', 'kitty-t'))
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
    answer(('kitty-p', 'kitty-p'))
    monkeypatch.setattr(work, 'TYPES', ('kitty',))
    _, out, tok = join(capsys, type_='kitty', agent='kitty-p', run='kitty-p', resume=True)
    assert "CHECKPOINT: start at step 'item 3'" in out
    work.note(work.row(tok), 'commit', 'aaa3')   # newer than each checkpoint step
    desk.crash()
    answer(('kitty-p', 'kitty-p'))
    out = join(capsys, unit='kitty-p.kit')[1]
    assert all(x in out for x in ('item1 aaa1', 'item2 aaa2', 'commit aaa3', 'NEXT item 3'))


def test_one_unreadable_record_keeps_no_handoff_back(desk, capsys):
    for n in ('kitty-h1', 'kitty-h2'):
        _, _, tok = join(capsys, type_='kitty', agent=n, run=n)
        board.board('leave', session=tok, handoff=f'D:/{n}.md')
    with open(work.unit_file('bad.kit'), 'w', encoding='utf-8') as fh:
        fh.write('{')
    desk.crash()
    o = crash.refresh()
    capsys.readouterr()
    assert crash.start_units([(o, u, u['members']) for u in o['units']]) == 0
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
    answer(('kitty-n', 'run-b'))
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
    assert 'UNIT ' not in out and work.row(new)['unit'].startswith('kitty-r-2.kit#') and [u['run'] for u in crash.refresh()['units'] if any(m['state'] == 'pending' for m in u['members'])] == ['run-a'] and o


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


@pytest.mark.real
def test_a_replaced_agent_is_refused_and_one_that_joined_again_is_not(desk, capsys, monkeypatch, tmp_path):
    from bossy.lib import supervise_report as sr
    from crafty.lib import wt
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 's1')
    d, kw = board.board_dir(), dict(type_='kitty', agent='kitty-x', run='kitty-x')
    line = lambda tok: f'SESSION {tok}   (pass -Session {tok} to beat\n'

    def on(name, text=''):   # the calls after it come from this agent, as the guard says it; '': the guard said nothing
        tx = tmp_path / f'agent-{name}.jsonl'
        if name:
            with open(tx, 'a', encoding='utf-8') as fh:
                fh.write(text)
        monkeypatch.setenv('KIT_TRANSCRIPT', str(tx) if name else '')
        return str(tx)

    def heir(of):
        desk.crash()
        return join(capsys, unit=key_of(units.prompt(work.row(of)['unit'].split('#')[0])), agent='kitty-y')[2]
    me = lambda tx: (ctx_hook.row_of(tx, d) or {}).get('session')
    repo(desk.wt)
    a = on('a')
    tok = join(capsys, **kw)[2]
    assert me(a) == tok == sr.find_caller_session('board beat') and units.replaced() == units.replaced(tok) == ('', '')   # known from its join on: no beat, no text
    b = on('b')
    tok2 = heir(tok)
    assert me(b) == tok2 == sr.find_caller_session('board beat') and units.replaced() == ('', '')
    on('a', line(tok) + line(tok2))   # it read its successor's join; its own call began hours ago
    os.utime(a, (1, 1))
    assert me(a) is None and tok2 in ctx_hook.replaced_line() and all(tok2 in units.replaced(s)[0] for s in ('', tok, tok2)) and sr.find_caller_session('board beat') is None
    (tmp_path / 'wt' / 'a.py').write_text('three\n', encoding='utf-8')
    for ses in ('', tok):
        with pytest.raises(SystemExit):
            wt.wt('commit', dir=desk.wt, message='fix: x', session=ses)
        assert 'nothing was staged' in capsys.readouterr().err and not subprocess.run(['git', '-C', desk.wt, 'diff', '--cached', '--name-only'], capture_output=True).stdout
    q = on('q', line(tok) + line(tok2))   # a reviewer or the main session only quotes the lines
    assert me(q) is None and not ctx_hook.replaced_line() and units.replaced() == units.replaced(tok) == ('', '')
    on('')
    assert tok2 in units.replaced(tok)[0] and units.replaced(tok2) == ('', '') and units.replaced()[0] == '' and '-Session' in units.replaced()[1]   # not known who calls: it goes on, with a notice
    on('a')
    tok3 = join(capsys, **kw)[2]   # replaced, then a join of its own
    assert me(a) == tok3 != tok2 and not ctx_hook.replaced_line() and units.replaced() == units.replaced(tok) == ('', '') and me(b) == tok2
    on('a', line(tok3) + 'x' * 600_000)
    desk.crash()
    tok4 = join(capsys, resume=True, **kw)[2]   # far down its transcript
    f = ctx_hook.pointer(a, d)
    for cut in (lambda: None, lambda: jsonio.write_state(f, {'session': tok3}), lambda: os.remove(f)):   # as stored; cut between row and pointer; joined before pointers
        cut()
        assert work.row(tok3)['takenOverBy'] == tok4 and me(a) == tok4 and not ctx_hook.replaced_line() and units.replaced() == ('', '')
    c = on('c')
    tok5 = heir(tok4)
    on('')
    tok6 = join(capsys, **kw)[2]   # a join the guard did not see
    jsonio.write_state(f, {'session': tok4})
    on('a', line(tok6))
    assert me(c) == tok5 and me(a) == tok6 and not ctx_hook.GONE   # the text has a newer live row of its own: not replaced
    monkeypatch.setattr(sr, 'transcript_sessions', lambda t: {tok6} if t == a else set())
    on('q')
    board.board('beat', session=tok6)   # a beat for another agent takes nothing
    assert not work.row(tok6).get('transcript') and not osp.exists(ctx_hook.pointer(q, d))
    on('a')
    board.board('beat', session=tok6)
    assert work.row(tok6)['transcript'] == a and jsonio.read_json(f)['session'] == tok6
    m = on('m')   # two rows in one transcript: the one it never left stays its own when the other goes to another agent
    boss = join(capsys, type_='coordinator', agent='coordinator')[2]
    tok7 = join(capsys, type_='kitty', agent='kitty-m', run='kitty-m')[2]
    on('m', 'x' * 600_000 + line(boss) + line(tok7))
    util.update_entry(osp.join(d, f'{tok7}.json'), lambda x: {**x, 'status': 'left', 'takenOverBy': tok5})
    assert me(m) == boss and not ctx_hook.replaced_line() and units.replaced() == ('', '')
    on('')
    tok8 = join(capsys, type_='kitty', agent='kitty-o', run='kitty-o')[2]   # another agent's row, stored without a transcript
    on('m', line(tok8))
    assert me(m) == boss   # only quoted: its own stored row stays its own
    util.update_entry(osp.join(d, f'{tok8}.json'), lambda x: {**x, 'status': 'left'})
    util.update_entry(osp.join(d, f'{boss}.json'), lambda x: {**x, 'status': 'left'})
    assert me(m) is None and tok5 in ctx_hook.replaced_line() and 'kitty-m.kit' in units.replaced()[0]
    util.update_entry(osp.join(d, f'{tok5}.json'), lambda x: {**x, 'transcript': m, 'status': 'left'})   # its own later join took the row over: the old -Session is no proof
    os.remove(ctx_hook.pointer(m, d))
    assert units.replaced(tok7) == ('', '')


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


@pytest.mark.real
def test_a_cut_unit_names_who_went_on_in_its_worktree(desk, capsys):
    repo(desk.wt)
    _, _, tok = join(capsys, type_='kitty', agent='kitty-a', run='r1', area='kit')
    work.note(work.row(tok), place={'worktree': desk.wt, 'branch': 'kit/x'})
    key = units.prompt('kitty-a.kit').split()[2].rstrip('.')
    _, _, other = join(capsys, type_='kitty', agent='kitty-b', run='r2', area='kit')
    assert board.claim_worktree(other, desk.wt) == 0
    rc, out, _ = join(capsys, unit=key, agent='kitty-c')
    assert rc == 0 and 'LATER in this worktree: kitty-b (' in out, out


def _board_row(tok, **kw):
    import os.path as osp
    from bossy.lib import board, util
    util.write_state(osp.join(board.board_dir(), f'{tok}.json'), {'session': tok, 'agent': 'kitty-q', 'type': 'kitty', 'run': 'r1', 'status': 'working',
                                                                 'joined': util.now().isoformat(), 'beat': util.now().isoformat(), **kw})


def _the_row(tok):
    from bossy.lib import board
    return next(r for r in board.rows() if r['session'] == tok)


def test_a_second_leave_by_id_keeps_the_paused_work(kit_env, monkeypatch, capsys):
    """N31: a row of the caller's transcript that already left is not left again: its checkpoint stays for the resume."""
    import json, os
    import os.path as osp
    from _kit import paths
    from bossy.lib import board, units
    _board_row('kitty-q-a', transcript='a/t.jsonl')
    cf = paths.checkpoint_file('kitty-q', 'r1')
    os.makedirs(osp.dirname(cf), exist_ok=True)
    with open(cf, 'w', encoding='utf-8') as fh:
        json.dump({'next': 'x', 'run': 'r1'}, fh)
    monkeypatch.setattr(units, 'caller_tx', lambda: 'a/t.jsonl')
    assert board.board('leave', agent='kitty-q', run='r1', status='paused') == 0 and _the_row('kitty-q-a')['status'] == 'left'
    capsys.readouterr()
    assert board.board('leave', agent='kitty-q', run='r1') == 0 and 'already left' in capsys.readouterr().out
    with open(cf, encoding='utf-8') as fh:
        assert not json.load(fh).get('done')


def test_a_replaced_row_names_its_later_session(kit_env, capsys):
    from bossy.lib import board
    _board_row('kitty-q-a', status='left', takenOverBy='kitty-q-b', transcript='a/t.jsonl')
    _board_row('kitty-q-b', transcript='a/t.jsonl')
    assert board.board('leave', session='kitty-q-a') == 0 and 'board leave -Session kitty-q-b' in capsys.readouterr().out
    assert _the_row('kitty-q-b')['status'] == 'working'


def test_suffixed_runs_are_one_line_only_with_the_same_items():
    from bossy.lib import board
    ho = {'run': 'small-7a', 'type': 'devy', 'items': ['a', 'b']}
    assert board.run_lineage(ho, {'run': 'small-7b', 'type': 'devy', 'items': ['a', 'b']})
    assert not board.run_lineage(ho, {'run': 'small-7b', 'type': 'devy', 'items': ['c']})


def test_a_crash_mark_is_not_lifted_over_a_newer_write(kit_env, monkeypatch):
    """A beat or an end written between the read and the revival stays."""
    from bossy.lib import board
    _board_row('kitty-q-a', status='left', crashed='2026-12-30T10:00:00+00:00', beat='2026-12-30T09:00:00+00:00')

    def moved(e, every):
        _board_row('kitty-q-a', status='left', stopped='now', beat='2026-12-30T11:00:00+00:00')
        return 9e12
    monkeypatch.setattr(board, '_tx_moved', moved)
    monkeypatch.setattr(board, 'holder_gone', lambda e, every: False)
    board.set_crashed()
    assert _the_row('kitty-q-a')['status'] == 'left' and _the_row('kitty-q-a')['stopped'] == 'now'


def test_a_passed_ci_job_never_closes_a_task_on_hold(monkeypatch):
    from _kit import tracker
    from bossy.lib import outcomes as oc
    done = []
    monkeypatch.setattr(oc, 'ci_task_job', lambda ci, mrs: {'state': 'pass', 'name': 'j', 'url': 'u'})
    monkeypatch.setattr(tracker, 'clear_memo', lambda i: None)
    monkeypatch.setattr(tracker, 'get_task', lambda i: {'status': 'onHold'})
    monkeypatch.setattr(tracker, 'status_is', lambda st, ks: st in ks)
    monkeypatch.setattr(tracker, 'set_status', lambda *a: done.append(a))
    assert oc.close_ci_task('T1', {'branch': 'main'}, [])['state'] == 'wait' and not done


def test_a_ci_task_on_hold_is_neither_promoted_nor_closed(failed_task, monkeypatch):
    """N512: the onMerged moves ran before close_ci_task's own look, so a held CI task was promoted, then closed."""
    from bossy.lib import outcomes, track
    st, sets = failed_task[0], failed_task[2]
    st['F1'] = 'on hold'
    monkeypatch.setattr(outcomes, 'ci_task', lambda t: {'branch': 'main', 'job': 'unit'})
    t = track._Track({**track._FLAGS, 'detail': True}, {}, [])
    t.promote(t.load('F1'), [])
    assert not sets and 'on hold' in t.out[-1], t.out
