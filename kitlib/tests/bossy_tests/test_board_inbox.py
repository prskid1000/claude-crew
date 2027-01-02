"""board inbox -All (bossy/lib/board.py): read messages are listed again; a plain inbox shows unread ones once (main 2026-12-05); join warns on a kitty area overlap; a crash mark spares a resumed agent;
the PostToolUse hook (bossy/ctx_hook.py) answers a content Grep grouped.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area board-inbox. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest
from _kit import cli


@pytest.mark.smoke
@pytest.mark.real
def test_inbox_all_lists_read_messages(run):
    assert run('bossy', 'board', 'msg', '-To', 'agent-a', '-Agent', 'agent-b', '-Text', 'ping one').returncode == 0
    first = run('bossy', 'board', 'inbox', '-Agent', 'agent-a')
    again = run('bossy', 'board', 'inbox', '-Agent', 'agent-a')
    every = run('bossy', 'board', 'inbox', '-Agent', 'agent-a', '-All')
    assert 'ping one' in first.stdout and 'ping one' not in again.stdout
    assert every.returncode == 0 and 'ping one' in every.stdout and 'TypeError' not in every.stderr
    assert run('bossy', 'board', 'msg', '-To', 'agent-a', '-From', 'agent-b', '-Text', 'ping two').returncode == 0   # -From: the sender, as -Agent
    assert 'ping two' in run('bossy', 'board', 'inbox', '-Agent', 'agent-a').stdout
    assert run('bossy', 'board', 'inbox', '-From', 'agent-a').returncode == 2   # msg only
    bare = run('bossy', 'board', 'msg', '-To', 'agent-a', '-Text', 'ping four', env={'KIT_AGENT': '', 'CLAUDE_AGENT': ''})
    assert bare.returncode == 2 and '-From coordinator -To agent-a' in bare.stderr   # no sender: the example names it
    assert run('bossy', 'board', 'msg', 'agent-a', 'hello', 'there', '-Agent', 'agent-b').returncode == 0   # words: To, then the text
    assert 'hello there' in run('bossy', 'board', 'inbox', '-Agent', 'agent-a').stdout
    assert run('bossy', 'board', 'msg', '-Agent', 'agent-b', 'agent-a', 'after', 'flag').returncode == 0   # words a scalar id flag joined
    assert 'after flag' in run('bossy', 'board', 'inbox', '-Agent', 'agent-a').stdout
    assert run('bossy', 'board', 'show', 'x').returncode == 2   # a stray word: usage
    bc = run('bossy', 'board', 'check', '-Session', 'x')
    assert bc.returncode == 2 and 'pass -Worktree <wt>' in bc.stdout + bc.stderr   # cwd not in a linked kit worktree: no claim written, the fix named


def test_msg_to_a_left_agent_reaches_its_successor(kit_env, monkeypatch, capsys):   # supervise_report.send_board_msg -> the resolved target; read_inbox_new
    import json
    from bossy.lib import board
    from bossy.lib import supervise_report as srp
    row = {'run': 'r1', 'area': 'kit', 'type': 'kitty', 'beat': '2026-12-22T00:00:00Z'}
    for s, agent, status in (('s1', 'kitty-a', 'left'), ('s2', 'kitty-b', 'working')):
        with open(f'{board.board_dir()}/{s}.json', 'w', encoding='utf-8') as fh:
            json.dump({**row, 'agent': agent, 'session': s, 'status': status}, fh)
    assert srp.send_board_msg('coordinator', 'kitty-a', 'hi') == 'kitty-b'
    assert [x.split(': ', 1)[1] for x in srp.read_inbox_new('kitty-b')] == ['hi']
    from _kit.leases import msg_key   # ctx_hook's .pushed keys: a message it put in context is not listed again
    srp.send_board_msg('coordinator', 'kitty-b', 'pushed once')
    with open(srp.inbox_file('kitty-b'), encoding='utf-8') as fh:
        m = json.loads(fh.read().splitlines()[-1])
    with open(srp.inbox_file('kitty-b')[:-len('.jsonl')] + '.pushed', 'w', encoding='utf-8') as fh:
        fh.write(msg_key(m) + '\n')
    assert srp.read_inbox_new('kitty-b') == []
    with open(srp.inbox_file('kitty-c'), 'w', encoding='utf-8') as fh:
        fh.write('{"text":"no time"}\n')   # a row without at: listed, never a crash
    assert srp.read_inbox_new('kitty-c') == ['--:-- from : no time']
    from crafty.lib import task_items   # board msg: an old alias of a live id never takes its message; a gone id still follows it
    monkeypatch.setattr(task_items, 'resolve_agent_alias', lambda a: 'old-1')
    for to, got in (('kitty-b', 'kitty-b'), ('kitty-z', 'old-1')):
        assert board.board('msg', to=to, text='x', agent='c') == 0 and f'sent to {got}' in capsys.readouterr().out


def test_a_question_with_no_to_reaches_the_coordinator(kit_env, capsys):
    from bossy.lib import board
    assert board.board('msg', kind='blocked', text='x', agent='devy-a') == 0 and 'goes to the coordinator' in capsys.readouterr().out
    for over in ({'kind': 'note', 'agent': 'devy-a'}, {'kind': 'blocked', 'agent': 'coordinator'}):
        with pytest.raises(Exception, match='missing -To'):
            board.board('msg', text='x', **over)


def test_a_result_over_the_line_is_saved_whole_and_cut(tmp_path, monkeypatch):   # ctx_hook.spill_out: a web page, a row result
    import json
    from bossy import ctx_hook
    monkeypatch.setattr(ctx_hook, 'KIT', str(tmp_path))
    kept = {}
    monkeypatch.setattr(ctx_hook, '_keep', lambda text, ext: kept.setdefault(ext, text) and f'D:/x/{ext}')
    import os
    monkeypatch.syspath_prepend(os.path.join(os.path.dirname(os.path.dirname(ctx_hook.__file__)), 'crafty'))   # where spill_out finds it
    import kit_config
    monkeypatch.setattr(kit_config, 'kit_param', lambda kit, key: 5000)   # 20,000 chars
    page = '# Top\n' + 'word ' * 8000 + '\n## Deep part\nend'
    web = ctx_hook.spill_out({'tool_name': 'WebFetch', 'tool_response': {'result': page, 'code': 200}})
    assert web['code'] == 200 and len(web['result']) < 6000 and kept['md'] == page and '3: ## Deep part' in web['result'] and 'D:/x/md' in web['result']
    rows = json.dumps({'columns': ['id', 'body'], 'row_count': 20, 'rows': [[i, 'y' * 2999 + 'z'] for i in range(20)]})
    sql = ctx_hook.spill_out({'tool_name': 'mcp__db__run_sql', 'tool_response': [{'type': 'text', 'text': rows}]})
    d = json.loads(sql[0]['text'])
    assert len(d['rows']) == 20 and d['rows'][7][0] == 7 and '[2500 chars cut]' in d['rows'][7][1] and d['rows'][7][1].endswith('z') and 'D:/x/json' in d['cut'] and kept['json'] == rows
    short = json.dumps({'columns': ['n'], 'row_count': 9000, 'rows': [[i] for i in range(9000)]})   # no long cell: the first rows, told
    got = ctx_hook.spill_out({'tool_name': 'mcp__db__run_sql', 'tool_response': short})
    d = json.loads(got)
    assert 19000 < len(got) <= 20000 and d['rows'][-1] == [len(d['rows']) - 1] and d['row_count'] == 9000 and f"rows 1-{len(d['rows'])} of 9000" in d['cut'] and 'D:/x/json' in d['cut']
    wide = json.dumps({'columns': ['n'], 'rows': [list(range(9000))]})   # one row over the cap: never "0 of 1 shown"
    for j in ({'tool_name': 'Bash', 'tool_response': {'stdout': 'y' * 50000}}, {'tool_name': 'mcp__db__run_sql', 'tool_response': wide},
              {'tool_name': 'WebFetch', 'tool_response': {'result': 'short'}}):
        assert ctx_hook.spill_out(j) is None


def test_a_subagent_never_waits_as_the_coordinator(kit_env, monkeypatch):
    """N671: without -Agent it took the coordinator's wakes; its own wait and the main session's run as before."""
    from _kit import cli
    from bossy.lib import wake
    monkeypatch.setenv('KIT_TRANSCRIPT', 'C:/p/s1/subagents/agent-a1.jsonl')
    for k in ({}, {'agent': 'coordinator'}, {'agent': 'Coordinator'}):
        with pytest.raises(cli.Stop, match='-Agent <your board name>'):
            wake.wake(max_minutes=0, **k)
    assert wake.wake(max_minutes=0, agent='devy-1') == 4
    monkeypatch.setenv('KIT_TRANSCRIPT', 'C:/p/s1.jsonl')
    assert wake.wake(max_minutes=0) == 4


def test_wake_wait_relays_idle_agents_only(kit_env, tmp_path, monkeypatch, capsys):   # wake rows (board msg, wait verb end) -> bossy.py wake wait lines
    import json, os, time
    from _kit import wake as wk
    from bossy.lib import board, wake
    from bossy.lib import supervise_report as srp
    idle, busy = tmp_path / 'agent-a0123456789abc.jsonl', tmp_path / 'agent-a1111111111111.jsonl'
    for s, ag, tr in (('s1', 'devy-1', idle), ('s2', 'devy-2', busy)):
        tr.write_text('')
        with open(f'{board.board_dir()}/{s}.json', 'w', encoding='utf-8') as fh:
            json.dump({'agent': ag, 'session': s, 'status': 'working', 'transcript': str(tr)}, fh)
    os.utime(idle, (time.time() - 600,) * 2)
    os.utime(busy, (time.time() + 600,) * 2)   # its transcript moved after the row: the native notice woke it
    assert wake.wake(max_minutes=0) == wake.wake(max_minutes=0, agent='devy-3') == 4   # the first wait: earlier rows are not replayed
    srp.send_board_msg('devy-1', 'coordinator', 'merged\n?', 'question', ref='r1')
    monkeypatch.setenv('KIT_AGENT', 'devy-1')
    wk.post_verb('crafty.py', 'pipes', 1)   # cli.run_verb's end: a wait verb's row for its caller
    wk.post_verb('bossy.py', 'board show', 0)   # not a wait verb: no row
    wk.post('devy-2', 'envy.py wait', 0)
    wk.post('gone-9', 'board-msg')   # not on the board: no relay
    capsys.readouterr()
    assert wake.wake(max_minutes=0, grace_sec=0) == 0
    assert capsys.readouterr().out.splitlines() == [
        'WAKE coordinator board-msg from devy-1 [question]: merged ? (ref r1)',   # the text on one line with its ref: no inbox read, and board inbox skips it
        'WAKE devy-1 crafty.py pipes rc=1: SendMessage a0123456789abc (devy-1) "WAKE: crafty.py pipes rc=1; read its output, then go on"']
    assert srp.read_inbox_new('coordinator') == []
    assert wake.wake(max_minutes=0, grace_sec=0, agent='devy-3') == 4   # an agent's wait: another agent's row never wakes it, its own does
    wk.post('devy-3', 'envy.py wait', 0)
    capsys.readouterr()
    assert wake.wake(max_minutes=0, agent='devy-3') == 0 and capsys.readouterr().out.splitlines() == ['WAKE devy-3 envy.py wait rc=0']
    monkeypatch.setattr(wk.time, 'strftime', lambda f, *a: '20991231')   # the next day's file: read from its start
    wk.post('coordinator', 'decide-answer', None, 'dec-1: A')
    assert wake.wake(max_minutes=0) == 0 and capsys.readouterr().out.splitlines() == ['WAKE coordinator decide-answer dec-1: A']
    assert wake.wake(max_minutes=0) == 4   # re-armed: a handled row never prints again
    from _kit import log   # a job's owner by its folder: a relative claim or a name prefix is nobody's
    monkeypatch.delenv('KIT_AGENT')
    from _kit import paths
    monkeypatch.syspath_prepend(os.path.join(paths.KITLIB, 'bossy'))
    import kitbag
    monkeypatch.chdir(tmp_path)   # '.' read against the caller's own folder named devy-1
    own, main = tmp_path / 'wt-1', paths.main_clone()
    for claims, at, want in ((['.'], tmp_path, ''), ([main], main, ''), ([str(own)], tmp_path / 'wt-10', ''), ([str(own)], own / 'sub', 'devy-1'), ([str(own)], own, 'devy-1')):
        board._set(f'{board.board_dir()}/s1.json', worktrees=claims)
        assert log.who({'dir': str(at)})['agent'] == want, (claims, at)
        os.makedirs(at, exist_ok=True)
        assert kitbag.kit_who(['lint', str(at)])['agent'] == want, (claims, at)   # kitbag.py and devtools.py call lines: the same owner
    assert board.board('check', worktree='.', session='s1') == 0
    assert board.rows()[0]['worktrees'][-1] == os.getcwd()   # stored whole
    board._set(f'{board.board_dir()}/s1.json', worktrees=[str(own)])
    capsys.readouterr()
    assert board.board('check', session='s1') == 0   # no -Worktree outside a kit worktree: the folder the row claims
    assert str(own) in capsys.readouterr().out
    board._set(f'{board.board_dir()}/s1.json', worktrees=[main])
    with pytest.raises(cli.Stop):   # a row that claims only the main checkout
        board.board('check', session='s1')
    board._set(f'{board.board_dir()}/s1.json', worktrees=[str(own)])
    linked = {'--show-toplevel': str(tmp_path / 'app-wt'), '--absolute-git-dir': str(tmp_path / 'app.git' / 'wt'), '--git-common-dir': str(tmp_path / 'app.git')}
    monkeypatch.setattr(board.proc, 'git_out', lambda d, *a: linked.get(a[-1], ''))
    with pytest.raises(cli.Stop):   # in a linked app worktree: never checked as the folder the row claims
        board.board('check', session='s1')


@pytest.mark.parametrize('beat, wrote, row, there', [(25, 1, {}, True), (300, 1, {}, True), (10, 60, {}, True), (25, 25, {}, False), (25, 1, {'status': 'left'}, False),
                                                      (25, 1, {'holderPid': 2 ** 22 + 7, 'holderStart': 'x'}, False), (25, None, {}, False)])
def test_an_agent_that_works_without_a_beat_is_there(kit_env, tmp_path, monkeypatch, capsys, beat, wrote, row, there):
    """N556: a beat over 20 minutes old hid a working agent: a second one could write in its worktree, and a message said it is not there."""
    import datetime, json, os, time
    from bossy.lib import board, sessions, start, units
    at = lambda m: (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=m)).strftime('%Y-%m-%dT%H:%M:%SZ')
    tx, f, wt = tmp_path / 'agent-a1.jsonl', os.path.join(board.board_dir(), 's1.json'), str(tmp_path / 'wt-1')
    if wrote is not None:
        tx.write_text(json.dumps({'type': 'assistant', 'timestamp': at(wrote), 'message': {'content': [{'type': 'text', 'text': 'x'}]}}) + '\n', encoding='utf-8')
        os.utime(tx, (time.time() - wrote * 60,) * 2)
    with open(f, 'w', encoding='utf-8') as fh:
        me = {'agent': 'devy-1', 'session': 's1', 'run': 'r1', 'type': 'devy', 'status': 'working', 'beat': at(beat), 'joined': at(400), 'items': '86ab12cd3', 'worktrees': [wt], 'transcript': str(tx), **row}
        json.dump(me, fh)
    os.utime(f, (time.time() - beat * 60,) * 2)
    monkeypatch.setattr(board.proc, 'git_out', lambda d, *a: '')
    monkeypatch.setattr(board, '_was_running', lambda t: True)
    monkeypatch.setattr(units, 'state', lambda b: {'step': 'x', 'next': 'y'})
    assert any('still runs' in x for x in start._agent_lines([me], [])) is there   # no second start line
    assert bool(sessions.task_claims('r2')) is there
    assert board.board('check', worktree=wt, session='s2') == (1 if there else 0)
    assert ('OTHER WRITER' in capsys.readouterr().out) is there
    assert board.board('msg', to='devy-1', text='hi', agent='devy-2') == 0 and ('not on the board now' in capsys.readouterr().out) is not there
    assert board.board('show') == 0 and ('devy-1' in capsys.readouterr().out) is there
    with open(os.path.join(board.board_dir(), 's2.json'), 'w', encoding='utf-8') as fh:   # the same agent joined again: its older row is no other writer
        json.dump({**me, 'session': 's2', 'status': 'working', 'beat': at(0), 'joined': at(1), 'holderPid': None}, fh)
    if beat > 20:
        assert board.board('check', worktree=wt, session='s2') == 0


def test_what_rings_and_when(kit_env, tmp_path, monkeypatch, capsys):   # board msg -Kind progress waits for the next ring; another agent's row is relayed after 90 s
    import json, os, time
    from _kit import wake as wk
    from bossy.lib import board, wake
    from bossy.lib import supervise_report as srp
    ring = lambda: (wake.wake(max_minutes=0), [ln for ln in capsys.readouterr().out.splitlines() if not ln.startswith('WAKE none')])
    said = lambda *kinds: [f"WAKE coordinator board-msg from devy-1{'' if k == 'note' else f' [{k}]'}: {k}!" for k in kinds]

    def say(*kinds, to='coordinator'):
        assert all(board.board('msg', to=to, text=f'{k}!', agent='devy-1', kind=k) == 0 for k in kinds) and capsys.readouterr()
    ring()
    for to, kind in (('coordinator', 'note'), ('coordinator', 'report'), ('Coordinator', 'note')):   # no kind = note: delivered with the next ring, and the sender is told
        assert board.board('msg', to=to, text=f'{kind}!', agent='devy-1', kind=kind) == 0 and 'no ring' in capsys.readouterr().out
        assert ring() == (4, said(kind)), (to, kind)
    say('question', to='Coordinator')
    assert ring() == (0, said('question'))
    for kind in ('question', 'blocked', 'red', 'handoff'):
        say('progress', kind)
        assert ring() == (0, said(kind, 'progress')), kind
    say('progress')
    assert ring() == (4, said('progress')) and ring() == (4, [])   # alone it ends no wait; one that ends with no event shows it, once
    say('progress')
    assert len(srp.read_inbox_new('coordinator')) == 1 and ring() == (4, [])   # read in the inbox: not shown again
    for shown in (False, True):   # cut before its one print, or before the rows are marked shown: the next wait shows them all
        say('progress', 'red')

        def cut(*a, **k):
            if shown:
                print(*a, **k)
            raise StopIteration
        with monkeypatch.context() as mp, pytest.raises(StopIteration):
            mp.setattr(wake, 'print', cut, raising=False)
            wake.wake(max_minutes=0)
        assert capsys.readouterr().out.splitlines() == said('red', 'progress') * shown and ring() == (0, said('red', 'progress')), shown
    idle = tmp_path / 'agent-a0123456789abc.jsonl'
    idle.write_text('')
    os.utime(idle, (time.time() - 600,) * 2)
    with open(f'{board.board_dir()}/s1.json', 'w', encoding='utf-8') as fh:
        json.dump({'agent': 'devy-2', 'session': 's1', 'status': 'working', 'transcript': str(idle)}, fh)
    for age, rc in ((60, 4), (100, 0)):
        with open(f'{wk.wake_dir()}/devy-2.{age}.jsonl', 'w', encoding='utf-8') as fh:
            fh.write(json.dumps({'ts': time.time() - age, 'agent': 'devy-2', 'source': 'x', 'rc': 0}) + '\n')
        assert ring()[0] == rc, age
    say('progress', to='devy-2')   # to an idle agent: it reads it at its next call
    seen = json.load(open(f'{wk.wake_dir()}/.seen-coordinator.json', encoding='utf-8'))
    assert ring() == (4, []) and len(seen['pending']) == 1   # the 60 s row still waits for its time


def test_what_was_seen_or_said_elsewhere_rings_no_more(kit_env, monkeypatch, capsys):   # each fact rings once, also after a re-arm (a wait that starts later)
    import json
    from _kit import jsonio, paths
    from bossy import ctx_hook
    from bossy.lib import board, wake
    from bossy.lib import supervise_report as srp
    ring = lambda **k: (wake.wake(max_minutes=0, **k), [ln[17:] for ln in capsys.readouterr().out.splitlines() if not ln.startswith('WAKE none')])
    msg = lambda frm, kind, text: srp.send_board_msg(frm, 'coordinator', text, kind)
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'S1')

    def dec(i, agent='devy-1', status='pending', row=True, at=None):
        jsonio.write_state(f"{paths.kit_path('decisions', create=True)}/{i}.json", {'id': i, 'agent': agent, 'status': status, 'at': at or paths.kit_stamp()}, 2)
        if row:
            wake.wk.post('coordinator', 'decide-ask', None, f'{i} ({agent}): May I?')
    ring()
    msg('devy-1', 'question', 'read while no wait ran')
    assert len(srp.read_inbox_new('coordinator')) == 1
    msg('devy-1', 'question', 'new')
    assert ring() == (0, ['board-msg from devy-1 [question]: new']) and ring() == (4, [])
    msg('devy-1', 'question', 'inbox locked')
    with monkeypatch.context() as mp:
        mp.setattr(wake.jsonio, 'read_jsonl', lambda f: [])   # its rewrite blocks the read for a moment: never taken as read
        assert ring() == (0, ['board-msg from devy-1 [question]: inbox locked'])
    dec('dec-a'), dec('dec-b'), dec('dec-c'), dec('dec-d')
    dec('dec-a', status='answered', row=False)
    show = lambda i, **k: ctx_hook.decide_seen({'session_id': 'S1', 'tool_input': {'command': f'$B decide show {i}'}, 'tool_response': {'stdout': f'{i} pending'}, **k})
    show('dec-b'), show('dec-c', agent_id='a1'), show('dec-d', session_id='S2')   # read by this session, by an agent, by another session
    assert ring() == (0, ['decide-ask dec-c (devy-1): May I?', 'decide-ask dec-d (devy-1): May I?'])
    msg('devy-1', 'question', 'dec-c is open, I wait')   # its own open ask rang: with the next ring
    msg('devy-2', 'question', 'dec-c blocks me too')   # another agent's need
    assert ring() == (0, ['board-msg from devy-2 [question]: dec-c blocks me too', 'board-msg from devy-1 [question]: dec-c is open, I wait'])
    dec('dec-c', row=False, at='2026-01-01T00:00:00Z')
    msg('devy-1', 'blocked', 'the env is down, dec-c is open too')   # its ask rang long ago: new news
    assert ring() == (0, ['board-msg from devy-1 [blocked]: the env is down, dec-c is open too'])
    dec('dec-e')
    kept = open(f'{wake.wk.wake_dir()}/.seen-coordinator.json', encoding='utf-8').read()
    assert ring() == (0, ['decide-ask dec-e (devy-1): May I?'])
    jsonio.write_atomic(f'{wake.wk.wake_dir()}/.seen-coordinator.json', kept)   # cut before the state write, or a second wait
    assert ring() == (4, [])
    dec('dec-c', status='answered', row=False)
    msg('devy-1', 'blocked', 'dec-c is answered but refused')
    msg('devy-1', 'red', 'dec-d or not, main is red')
    assert ring()[1] == ['board-msg from devy-1 [blocked]: dec-c is answered but refused', 'board-msg from devy-1 [red]: dec-d or not, main is red']
    row = {'agent': 'devy-1', 'session': 's1', 'status': 'working', 'callerSession': 'S1', 'joined': '2026-01-01T00:00:00Z'}
    put = lambda **k: jsonio.write_atomic(f'{board.board_dir()}/s1.json', json.dumps({**row, **k}))
    put()
    msg('devy-1', 'landed', 'one LEFT: x')
    msg('land-jobs', 'landed', 'two LEFT: x')   # no agent: at once
    assert ring() == (0, ['board-msg from land-jobs [landed]: two LEFT: x'])   # held: does devy-1 end now?
    assert ring(grace_sec=0) == (0, ['board-msg from devy-1 [landed]: one LEFT: x'])   # it goes on, or crashed: rings once
    msg('devy-1', 'landed', 'three LEFT: x')
    put(status='left')   # its final report rings
    assert ring() == (4, ['board-msg from devy-1 [landed]: three LEFT: x']) and ring() == (4, [])
    for no_report in ({'callerSession': 'S9'}, {'transcript': 'C:/p/S1/subagents/workflows/wf_1/agent-a1.jsonl'}, {'crashed': 'x'}, {'closedBy': 'orphan'}):   # none reaches this session
        msg('devy-1', 'landed', 'four LEFT: x')
        put(status='left', **no_report)
        assert ring() == (0, ['board-msg from devy-1 [landed]: four LEFT: x']), no_report


@pytest.fixture
def ticks(kit_env, monkeypatch, capsys):   # a fake clock: todo {second: [(sender, reader, kind, text)]}; rings [(second, texts)]; run(s): waits started again after each ring until s
    from types import SimpleNamespace
    from _kit import os_, wake as wk
    from bossy.lib import supervise_report as srp, wake
    wake.wake(max_minutes=0)
    capsys.readouterr()
    t = SimpleNamespace(clock=[1000.0], rings=[], todo={}, at=lambda: round(t.clock[0] - 1000))
    monkeypatch.delenv('CLAUDE_CODE_SESSION_ID', raising=False)   # its real transcript is years after the fake clock
    monkeypatch.setattr(wake, '_host', dict)   # the fake clock is no process start time
    monkeypatch.setattr(wake.time, 'time', lambda: t.clock[0])
    monkeypatch.setattr(wake, 'print', lambda s, **k: t.rings.append((t.at(), s.splitlines())), raising=False)

    def wait_change(ready, dirs, seconds, *a, **k):   # a look every 5 s
        end = t.clock[0] + seconds
        while True:
            for frm, to, kind, text in t.todo.pop(t.at(), ()):
                wk.post(to, 'decide-ask', None, text) if kind == 'ask' else srp.send_board_msg(frm, to, text, kind)
            if (got := ready()) or t.clock[0] >= end:
                return got
            t.clock[0] += 5
    monkeypatch.setattr(os_, 'wait_change', wait_change)

    def post():
        for s in [s for s in t.todo if s <= t.at()]:
            for frm, to, kind, text in t.todo.pop(s):
                now, t.clock[0] = t.clock[0], 1000.0 + s
                wk.post(to, 'decide-ask', None, text) if kind == 'ask' else srp.send_board_msg(frm, to, text, kind)
                t.clock[0] = now

    def run(until, gap=0):   # gap: seconds from a ring to the next wait's start
        while t.at() < until:
            wake.wake(max_minutes=(until - t.at()) / 60)
            t.clock[0] += gap
            post()
        got, t.rings = [(s, [ln.split(': ')[1] if ': ' in ln else ln for ln in lines if not ln.startswith('WAKE none')]) for s, lines in t.rings], []
        return [x for x in got if x[1]]
    t.run = run
    return t


def test_a_burst_rings_once_and_red_at_once(ticks):   # supervise.wakeQuietSec 45, supervise.wakeMaxSec 120: every ask and failure as before the wake table
    m = lambda text, kind='question': ('devy-1', 'coordinator', kind, text)
    ticks.todo.update({0: [m('a')], 5: [m('b', 'blocked')], 10: [m('c', 'handoff')], 20: [m('d', 'dispute')], 30: [m('e', 'hold')],   # five in a burst
                       200: [m('f')], 210: [m('g', 'red')], 215: [m('h', 'rollback')], 220: [m('i')],   # an urgent one in the middle
                       **{400 + 30 * i: [m(f'm{i}')] for i in range(6)}})   # never quiet: the limit
    assert ticks.run(720) == [(75, list('abcde')), (210, ['f', 'g']), (215, ['h']), (265, ['i']), (520, ['m0', 'm1', 'm2', 'm3', 'm4']), (595, ['m5'])]
    for kind in ('question', 'blocked', 'handoff', 'dispute', 'hold', 'ask'):   # each alone: 45 s
        t0 = ticks.at()
        ticks.todo[t0] = [m(f'dec-{kind} (devy-1): x' if kind == 'ask' else 'x', kind)]
        assert ticks.run(t0 + 100) == [(t0 + 45, ['x'])], kind
    for gap, rings in ((5, 50), (30, 50), (60, 60), (120, 120)):   # written while no wait ran: 45 s after it was written, or at the restart
        t0 = ticks.at()
        ticks.todo.update({t0: [m('r', 'red')], t0 + 5: [m('q')]})
        assert ticks.run(t0 + 200, gap) == [(t0, ['r']), (t0 + rings, ['q'])], gap
    ticks.todo[ticks.at()] = [m('late')]   # the wait ends in a burst: printed, not lost
    assert ticks.run(ticks.at() + 5)[0][1] == ['late'] and ticks.run(ticks.at() + 60) == []


def test_a_clean_landing_waits_for_the_next_ring(ticks, tmp_path):   # one with LEFT: or HELD: rings as an ask does
    import json, os
    from pathlib import Path
    from bossy.lib import board
    tr = tmp_path / 'agent-a0123456789abc.jsonl'
    tr.write_text('')
    who = lambda **k: Path(board.board_dir(), 's1.json').write_text(json.dumps({'agent': 'devy-1', 'session': 's1', 'status': 'working', 'transcript': str(tr), **k}), encoding='utf-8')
    moved = lambda s: os.utime(tr, (1000 + s,) * 2)
    job = lambda x, more='': ('land-jobs', 'coordinator', 'landed', f'LANDED kit/{x} 0a1b: live clone current{more} (devy-1, job {x})')
    land = lambda t0, *rows: ticks.todo.update({t0: list(rows)})
    who(), moved(100)
    land(0, job('a'))
    land(60, ('devy-2', 'coordinator', 'question', 'q'))
    assert ticks.run(300) == [(105, ['q', 'LANDED kit/a 0a1b'])]   # with the ask's ring
    moved(400)
    land(300, job('b'))
    assert ticks.run(900) == [(745, ['LANDED kit/b 0a1b'])]   # its agent shows no activity for 5 min (400 + 300, then the 45 s of a burst): alone
    who(status='left')
    land(900, job('c'), ('land-train', 'coordinator', 'landed', 'LANDED kit/d 0a1b: on origin/main; crafty.py wt remove -Dir x -Session s1; ORDER finished'))
    assert ticks.run(1800) == [(1800, ['LANDED kit/c 0a1b', 'LANDED kit/d 0a1b'])]   # it left as planned: at the wait's end
    who(status='left', crashed='x')
    land(1800, job('e'))
    assert ticks.run(1900) == [(1845, ['LANDED kit/e 0a1b'])]
    who(), moved(9999)
    for more in ('; LEFT: worktree: busy', '; HELD: rows T1', ', rows ' + 'T1,' * 120 + '; LEFT: worktree'):   # the last: cut at 300 characters
        t0 = ticks.at()
        land(t0, job('f', more))
        assert ticks.run(t0 + 100) == [(t0 + 45, ['LANDED kit/f 0a1b'])], more


def test_relay_of_a_message_to_an_idle_agent(ticks, tmp_path):   # an ask, a failure, the coordinator's word: 90 s; an agent's news: 5 min; a supervise rule: never
    import json, os
    from bossy.lib import board
    for s, ag in (('s1', 'devy-1'), ('s2', 'devy-2')):
        tr = tmp_path / f'agent-a{s}123456789abc.jsonl'.replace('s', '0')
        tr.write_text('')
        os.utime(tr, (1.0, 1.0))
        with open(f'{board.board_dir()}/{s}.json', 'w', encoding='utf-8') as fh:
            json.dump({'agent': ag, 'session': s, 'status': 'working', 'transcript': str(tr)}, fh)
    for frm, kind, due in (*(('devy-2', k, 90) for k in ('question', 'blocked', 'red', 'rollback', 'handoff', 'dispute', 'hold', 'pause')), ('coordinator', 'note', 90), ('guard', 'rule', 90),
                           ('devy-2', 'note', 300), ('devy-2', 'report', 300), ('devy-2', 'landed', 300), ('land-train', 'landed', 300), ('land-train', 'red', 90),
                           ('supervise', 'rule', None), ('supervise', 'note', 90), ('devy-2', 'progress', None)):
        t0 = ticks.at()
        ticks.todo[t0] = [(frm, 'devy-1', kind, 'x')]
        got = [s - t0 for s, _ in ticks.run(t0 + 500)]
        assert got == ([] if due is None else [due + 45 * (kind not in ('red', 'rollback'))]), (frm, kind)   # + the quiet time of a burst
    for gap in (30, 120):   # written while no wait ran: 90 s + the quiet time after it was written
        t0 = ticks.at()
        ticks.todo.update({t0: [('devy-2', 'coordinator', 'red', 'r')], t0 + 5: [('devy-2', 'devy-1', 'question', 'x')]})
        assert [s - t0 for s, _ in ticks.run(t0 + 400, gap)] == [0, 140], gap


def test_the_wait_ends_when_the_session_is_still(ticks, monkeypatch, tmp_path):   # 55 min after the transcript's last write, not after its start; an agent's: after its start
    import os
    from bossy.lib import wake
    tx = tmp_path / 'S1.jsonl'
    tx.write_text('')
    monkeypatch.setattr(wake, '_transcript', lambda: str(tx))
    os.utime(tx, (1000 + 1800,) * 2)
    assert wake.wake() == 4 and ticks.rings == [(1800 + 3300, ['WAKE none within 55 min: rerun bossy.py wake wait'])]
    assert wake.wake(agent='devy-1') == 4 and ticks.at() == 1800 + 2 * 3300
    with monkeypatch.context() as mp:   # its session died, no message: it ends at the next look and frees the lock
        mp.setattr(wake, '_host', lambda: {'holderPid': -1})
        t0, ticks.rings = ticks.at(), []
        assert wake.wake() == 4 and ticks.at() == t0 and ticks.rings == []
    monkeypatch.undo()
    from _kit import adapters
    monkeypatch.setattr(adapters, 'invoke', lambda *a: {'dir': str(tmp_path)})
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'S1')
    assert os.path.samefile(wake._transcript(), tx)
    monkeypatch.setattr(adapters, 'invoke', lambda *a: {'dir': str(tmp_path / 'p1')})   # started in another folder
    (tmp_path / 'p2').mkdir()
    tx = tx.rename(tmp_path / 'p2' / 'S1.jsonl')
    assert os.path.samefile(wake._transcript(), tx)


@pytest.mark.real
def test_one_wait_per_reader(kit_env, capsys, monkeypatch):   # the second names the first and ends; a dead holder keeps nothing
    import subprocess, sys
    from _kit import jsonio, paths
    from bossy.lib import wake
    assert wake.health_lines_wake() is None   # nobody waited here yet
    wake.wake(max_minutes=0)
    assert wake._host().items() <= jsonio.read_json(wake._lock('coordinator') + '.json').items()   # the health line needs the host
    assert 'start it in the background' in wake.health_lines_wake()[0]
    with monkeypatch.context() as mp:
        mp.setenv('CLAUDE_CODE_ENTRYPOINT', 'sdk-cli')
        assert wake.health_lines_wake() is None
    code = f'import sys, time; sys.path.insert(0, {paths.KITLIB!r}); from _kit import locks; h = locks.os_hold({wake._lock("coordinator")!r}); print("held", flush=True); time.sleep(60)'
    p = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == 'held'
        capsys.readouterr()
        assert wake.wake(max_minutes=0) == 3 and capsys.readouterr().out.startswith('WAKE wait already runs (pid ')
        assert wake.health_lines_wake() is None and wake.wake(max_minutes=0, agent='devy-1') == 4   # another reader's own wait runs
        jsonio.write_atomic(wake._lock('coordinator') + '.json', '{"holderPid": -1}')   # held by a wait whose session died just now
        assert wake.health_lines_wake() and wake.wake(max_minutes=0) == 3 and 'dead session' in capsys.readouterr().out
    finally:
        p.kill()
        p.wait()
        p.stdout.close()
    assert wake.wake(max_minutes=0) == 4
    from bossy.lib import supervise_report as srp   # its session died, the wait lives on: it takes no row
    srp.send_board_msg('devy-1', 'coordinator', 'main is red', 'red')
    seen = f'{wake.wk.wake_dir()}/.seen-coordinator.json'
    was = open(seen, encoding='utf-8').read()
    capsys.readouterr()
    with monkeypatch.context() as mp:
        mp.setattr(wake, '_host', lambda: {'holderPid': p.pid, 'holderStart': '2026-01-01T00:00:00Z'})
        assert wake.wake(max_minutes=5) == 4
    assert capsys.readouterr().out == '' and open(seen, encoding='utf-8').read() == was
    assert wake.wake(max_minutes=0) == 0 and 'main is red' in capsys.readouterr().out


def test_the_sweep_names_a_row_no_wait_printed(ticks, monkeypatch):   # none runs, or it hangs: 5 min
    from _kit import jsonio, os_, paths
    from bossy.lib import supervise_report as srp, wake, waits
    srp.send_board_msg('devy-1', 'coordinator', 'May I?', 'question')
    srp.send_board_msg('devy-1', 'coordinator', 'merged', 'landed')
    srp.send_board_msg('devy-1', 'coordinator', 'half way', 'progress')
    srp.send_board_msg('devy-1', 'devy-2', 'yours', 'question')
    ticks.clock[0] += 290
    assert wake.unread() == []
    ticks.clock[0] += 20
    flag = [f for f in waits.supervise_flags_waits() if f['kind'] == 'WAKE']
    assert len(flag) == 1 and flag[0]['level'] == 'ACT' and '1 message(s)' in flag[0]['what'] and 'May I?' in flag[0]['what']
    assert wake.wake(max_minutes=0) == 0 and wake.unread() == []
    dec = lambda s: jsonio.write_state(f"{paths.kit_path('decisions', create=True)}/dec-a.json", {'id': 'dec-a', 'agent': 'devy-1', 'status': s, 'at': paths.kit_stamp()}, 2)
    dec('pending')
    srp.send_board_msg('devy-1', 'coordinator', 'dec-a is open, I wait', 'question')

    def killed(ready, *a, **k):
        ready()
        raise StopIteration
    monkeypatch.setattr(os_, 'wait_change', killed)
    with pytest.raises(StopIteration):   # a wait that looked once and still runs
        wake.wake()
    dec('answered')
    ticks.clock[0] += 400
    assert wake.unread() == []   # held on purpose: its own ask rang


def test_stop_hooks_block_a_wait_with_no_waker(tmp_path):   # bossy.py stop-wait: H1 (Stop) and H2 (SubagentStop) block once
    import json, re
    from bossy.lib.wake import stop_verdict, H1, H2, H3
    shell = {'type': 'shell', 'status': 'running', 'command': 'python bossy.py wake wait -MaxMinutes 55'}
    live = [{'agent': 'devy-1'}]
    assert stop_verdict({'background_tasks': []}, 'stop', live=live, holder='') == H1
    assert stop_verdict({'background_tasks': [shell]}, 'stop', live=live, holder='') == ''
    assert stop_verdict({'background_tasks': [dict(shell, command='python bossy.py wake wait -Agent devy-1')]}, 'stop', live=live, holder='') == H1   # an agent's own wait
    assert stop_verdict({'background_tasks': []}, 'stop', live=[], holder='') == ''   # nothing live: nothing to wait for
    assert stop_verdict({'background_tasks': [], 'stop_hook_active': True}, 'stop', live=live, holder='') == ''   # once
    assert stop_verdict({}, 'stop', live=live, holder='') == ''   # an input without background_tasks: allowed
    assert stop_verdict({'background_tasks': []}, 'stop', live=live, holder={'session': 'other'}) == ''   # another session coordinates
    assert stop_verdict({'background_tasks': [], 'agent_type': 'devy'}, 'stop', live=live, holder='') == ''   # not the main session
    said = {'last_assistant_message': 'Pipeline started; waiting for its exit notice.'}
    assert stop_verdict({**said, 'background_tasks': []}, 'subagent') == H2
    assert stop_verdict({**said, 'background_tasks': [dict(shell, command='crafty.py pipes')]}, 'subagent') == ''
    assert stop_verdict({**said, 'background_tasks': [dict(shell, status='completed')], 'stop_hook_active': True}, 'subagent') == ''
    revy = {'id': 'a2', 'type': 'subagent', 'agent_type': 'revy', 'status': 'running'}   # a live spawned revy wakes no ended turn
    me = {'id': 'a1', 'type': 'subagent', 'agent_type': 'kitty', 'status': 'running'}   # the parent session's row of the stopping agent
    assert stop_verdict({'last_assistant_message': 'Committed; waiting for revy.', 'background_tasks': [revy]}, 'subagent') == H3
    assert stop_verdict({'agent_id': 'a1', 'agent_type': 'kitty', 'last_assistant_message': '{"v": 1}', 'background_tasks': [me]}, 'subagent') == ''
    assert stop_verdict({'agent_id': 'a1', 'agent_type': 'kitty', **said, 'background_tasks': [me]}, 'subagent') == H2
    assert stop_verdict({'agent_type': 'kitty', **said, 'background_tasks': [me, revy]}, 'subagent') == H3
    tr = tmp_path / 'agent-a1.jsonl'   # its transcript names what it started: the coordinator's wait shell and other agents are not its wakers
    tr.write_text('{"agentId":"a1","toolUseResult":{"agentId":"a2"}}\n', encoding='utf-8')
    mine = {'agent_id': 'a1', 'agent_type': 'kitty', 'agent_transcript_path': str(tr), **said}
    assert stop_verdict({**mine, 'background_tasks': [shell, me, revy, dict(revy, id='a9', agent_type='devy')]}, 'subagent') == H3
    assert stop_verdict({**mine, 'background_tasks': [shell, me]}, 'subagent') == H2
    res = lambda s: {'message': {'content': [{'type': 'tool_result', 'content': s}]}}   # a workflow agent's line: no toolUseResult
    for line, own in (({'toolUseResult': {'backgroundTaskId': 'b0', 'timedOutAfterMs': 180000}}, True), ({'toolUseResult': {'taskId': 'b1'}}, True),   # a shell started or moved there, a Monitor
                      (res('Command running in background with ID: b3. Output'), True),
                      (res('Command did not complete within its 180s timeout and was moved to the background (ID: b4). Output'), True),
                      (res('{"content":"Command running in background with ID: b5. Output"}'), False),
                      ({'text': 'moved to the background (ID: b2) {"backgroundTaskId": "b2"}'}, False)):   # quoted: another agent's
        with open(tr, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(line) + '\n')
        task = dict(shell, id=re.search(r'b\d', json.dumps(line).replace('background', '')).group(0))
        assert stop_verdict({**mine, 'background_tasks': [task, me]}, 'subagent') == ('' if own else H2), line
        assert stop_verdict({**mine, 'background_tasks': [task, me, revy]}, 'subagent') == ('' if own else H3), line
    assert stop_verdict({'last_assistant_message': '{"verdict": "ok"}', 'background_tasks': [revy]}, 'subagent') == H3
    assert stop_verdict({'last_assistant_message': 'Waiting for revy.', 'background_tasks': [revy, shell]}, 'subagent') == ''   # an armed wait
    assert all(stop_verdict({'last_assistant_message': m, 'background_tasks': []}, 'subagent') == H2 for m in ('waiting for revy', 'WAITING: kit tests'))
    assert stop_verdict({'last_assistant_message': 'Done: 2 MRs merged; nothing is waiting.', 'background_tasks': []}, 'subagent') == ''
    for done in ('Done: 3 files fixed.', '{"verdict": "changes", "summary": "a Monitor finding; the land train is waiting"}',
                 'Reviewed: the Monitor rule and the waiting agents are fine.'):   # final reports: never a wait
        assert stop_verdict({'last_assistant_message': done, 'background_tasks': []}, 'subagent') == ''


@pytest.mark.smoke
@pytest.mark.real
def test_join_parallel_ids_unique(run, kit, monkeypatch):   # learny-5: a left retro row of the run lent its id to 3 parallel land spawns
    import glob, json, os.path as osp, pathlib, re
    monkeypatch.delenv('CLAUDE_RUNTIME', raising=False)   # the CLI's runtime (clean_env drops it): rows below are the ones it reads
    from _kit import paths
    from concurrent.futures import ThreadPoolExecutor
    join = lambda s: run('bossy', 'board', 'join', '-Type', 'kitty', '-Run', 'learny-9', '-Subject', s, '-Area', 'kit').stdout
    first = join('retro')
    s0 = re.search(r'SESSION (\S+)', first).group(1)
    assert first.rstrip().splitlines()[-1].startswith('SESSION ') and run('bossy', 'board', 'leave', '-Session', s0).returncode == 0
    with ThreadPoolExecutor(3) as ex:
        outs = list(ex.map(join, ['land-kit', 'land-kit', 'land-crafty']))
    ids, rid = [re.search(r'RUN-ID: you are (\S+)', o).group(1) for o in outs], re.search(r'RUN-ID: you are (\S+)', first).group(1)
    assert len(set(ids)) == 3 and rid not in ids, outs
    assert re.search(r'RUN-ID: you are (\S+)', join('retro')).group(1) == rid   # the same subject again: its id (checkpoint, inbox) back
    for f in map(pathlib.Path, glob.glob(osp.join(paths.kit_path('board', kit=kit), '*.json'))):   # a detached run's row: no holder process
        r = json.loads(f.read_text(encoding='utf-8'))
        if r.get('agent') == rid and r.get('status') != 'left':
            f.write_text(json.dumps({k: v for k, v in r.items() if k not in ('holderPid', 'holderStart')}), encoding='utf-8')
    assert 'PARALLEL:' in join('retro')   # holderless, under 3 min: still a peer
    import datetime, os   # a resume: its checkpoint + its quiet row under a live session process -> taken over, never a new id
    from _kit import proc
    assert run('crafty', 'checkpoint', '-Agent', rid, '-Run', 'learny-9', '-Step', '3').returncode == 0, 'checkpoint'
    def quiet_for(mins):
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=mins)).strftime('%Y-%m-%dT%H:%M:%SZ')
        for f in map(pathlib.Path, glob.glob(osp.join(paths.kit_path('board', kit=kit), '*.json'))):
            r = json.loads(f.read_text(encoding='utf-8'))
            if r.get('agent') == rid and r.get('status') != 'left':
                f.write_text(json.dumps({**r, 'beat': old, 'holderPid': os.getpid(), 'holderStart': proc.pid_start(os.getpid())}), encoding='utf-8')
        return run('bossy', 'board', 'join', '-Type', 'kitty', '-Agent', rid, '-Run', 'learny-9', '-Subject', 'retro', '-Area', 'kit').stdout   # the resume prompt's id
    assert 'PARALLEL:' in quiet_for(4)   # inside a Monitor wait (guard.warmSec): a live agent, never taken over
    back = quiet_for(10)
    assert 'RESUME:' in back and 'TAKEOVER' in back and 'PARALLEL:' not in back and f'SESSION {rid}-' in back, back
    sid = re.search(r'SESSION (\S+)', back).group(1)   # left open: listed as unfinished, its checkpoint stays for the next one
    assert run('bossy', 'board', 'leave', '-Session', sid, '-Status', 'open').returncode == 0
    row = json.loads(pathlib.Path(paths.kit_path('board', kit=kit), sid + '.json').read_text(encoding='utf-8'))
    assert row['status'] == 'left' and row.get('paused'), row
    assert re.search(r"UNIT kitty-retro\.kit#.*\nDONE \(never again\) 3", join('retro'))   # a kitty's place comes from its work record


def _run_with_steps(tmp_path):
    """A launch record of run r1 in the kit's launches folder + its journal: three open steps -> (started, launches())."""
    import json
    from _kit import paths
    from bossy.lib import util
    wf = tmp_path / 'wf_1'
    wf.mkdir()
    st = [{'type': 'started', 'agentId': i, 'label': l} for i, l in (('a1', 'test:T2'), ('a2', 'retest-strong:T3'), ('a3', 'test:T4'))]
    (wf / 'journal.jsonl').write_text('\n'.join(json.dumps(x) for x in st), encoding='utf-8')
    d = paths.kit_path('launches', create=True)
    with open(f'{d}/self-testy-r1.json', 'w', encoding='utf-8') as fh:
        json.dump({'run': 'r1', 'wfDir': str(wf)}, fh)
    return st, lambda: util.read_json_files(d)


def test_stopped_step_leaves_the_running_steps(kit_env, tmp_path):   # board.mark_steps -> _kit/status.py step_mark, running_steps
    from _kit import status
    from bossy.lib import board
    st, launches = _run_with_steps(tmp_path)
    assert board.mark_steps('r1', 'T9', {'state': 'stopped'}, launches()) == []   # no such open step: nothing written
    assert board.mark_steps('r1', 'T2', {'state': 'stopped'}, launches()) == ['test:T2']
    assert board.mark_steps('r1', 'retest-strong:T3', {'state': 'paused', 'why': 'emulators off'}, launches()) == ['retest-strong:T3']
    assert [s['label'] for s in status.running_steps(st, [], launches())] == ['retest-strong:T3', 'test:T4']
    assert status.step_mark(launches(), st[1])['why'] == 'emulators off' and status.step_mark(launches(), st[2]) is None
    again = st + [{'type': 'started', 'agentId': 'a9', 'label': 'test:T2'}]   # the run started the step again: a new attempt
    assert 'a9' in [s['agentId'] for s in status.running_steps(again, [], launches())]


def test_parked_board_row_marks_its_step(kit_env, tmp_path):   # board._leave_row: a joined step keeps its journal row
    import json
    from _kit import status
    from bossy.lib import board
    st, launches = _run_with_steps(tmp_path)
    with open(f'{board.board_dir()}/s1.json', 'w', encoding='utf-8') as fh:
        json.dump({'agent': 'T2', 'run': 'r1', 'session': 's1', 'status': 'working', 'beat': '2020-01-01T00:00:00Z'}, fh)
    arg = lambda name: dict(run='r1', agent=name, status='parked', reason='emulators off', force=False)
    assert board._leave_row(arg('T9'), board.rows()) == 1 and board._leave_row(arg('T2'), board.rows()) == 0
    row = board.rows()[0]
    assert row['status'] == 'left' and row['paused'] == row['beat'] and row['closedBy'] == 'emulators off'
    assert status.step_mark(launches(), st[0])['state'] == 'paused'


def test_release_keeps_the_slot_mid_loop(kit_env, monkeypatch):   # board.release: a worktree slot held with a loop not PASS stays, -Force frees it
    import json, os
    from _kit import paths
    from bossy.lib import board, supervise_resources
    loop = lambda ev, at: {'step': 'loop', 'evidence': ev, 'at': at}
    runs = {'dev-a': [loop('round 1 PASS', '2026-12-15T10:00:00Z'), loop('round 2 FAIL', '2026-12-15T11:00:00Z')],   # newest FAIL
            'dev-c': [loop('round 1 FAIL', '2026-12-15T10:00:00Z'), loop('round 2 PASS', '2026-12-15T12:00:00Z')],   # newest PASS: the normal end
            'dev-d': [loop('round 1 PASS', '2026-12-15T10:00:00+05:30'), loop('round 2 FAIL', '2026-12-15T05:00:00Z')],   # mixed stamps: +05:30 is the older instant? 04:30Z < 05:00Z
            'dev-e': [loop('round 1 FAIL', '2026-12-15T10:00:00+05:30'), loop('round 2 PASS', '2026-12-15T05:00:00Z')]}
    for who, steps in runs.items():
        ad = os.path.join(paths.kit_path('agents', create=True), who)
        os.makedirs(ad, exist_ok=True)
        slot = {'slot': 'p-' + who, 'agent': who, 'parked': who == 'dev-e'}
        for f, o in ((os.path.join(paths.kit_path('wt-slots', create=True), who + '.json'), slot), (os.path.join(ad, 'resume-r.json'), {'steps': steps})):
            with open(f, 'w', encoding='utf-8') as fh:
                json.dump(o, fh)
    got = []
    monkeypatch.setattr(supervise_resources, 'release_agent', lambda ids, reason='', session='', keep=(): got.append((ids, keep)) or [f'{i}: released' for i in ids])
    assert [board.mid_loop(a) for a in ('dev-a', 'dev-b', 'dev-c', 'dev-d', 'dev-e')] == ['round 2 FAIL', '', '', 'round 2 FAIL', '']   # dev-e: parked slot
    board.release(['dev-a', 'dev-b'])
    assert got == [(['dev-b'], ()), (['dev-a'], ('slot', 'env'))]   # dev-a: only its slot and env layer stay, its other leases go
    board.release(['dev-a'], force=True)
    assert got[-1] == (['dev-a'], ())


def test_crash_mark_spares_a_moving_transcript(kit_env, tmp_path, monkeypatch):   # board.set_crashed / holder_gone: an agent resumed in a new session
    import json, os, time
    from bossy.lib import board, util
    monkeypatch.setattr(util, 'holder_alive', lambda e: False)   # every session process gone (a restart)
    tx = tmp_path / 'agent-a.jsonl'
    tx.write_text('{}', encoding='utf-8')
    tx2 = tmp_path / 'agent-b.jsonl'
    tx2.write_text('{}', encoding='utf-8')
    rows = (('s1', tx, '1'), ('s2', tmp_path / 'none.jsonl', '1'), ('s3', tx2, '1'), ('s4', tx2, '2'))   # s4: s3's agent re-joined
    for s, t, j in rows:
        with open(f'{board.board_dir()}/{s}.json', 'w', encoding='utf-8') as fh:
            json.dump({'agent': s, 'session': s, 'status': 'working', 'holderPid': 1, 'transcript': str(t), 'joined': j}, fh)
    later = f'{board.board_dir()}/s5.json'
    with open(later, 'w', encoding='utf-8') as fh:   # a second row of s1's agent that left: s1 is still its open row
        json.dump({'agent': 's5', 'session': 's5', 'status': 'left', 'transcript': str(tx), 'joined': '2'}, fh)
    assert sorted(e['session'] for e in board.set_crashed()) == ['s2', 's3']   # s1's transcript moves: it lives elsewhere
    os.utime(tx, (time.time() - 3600,) * 2)
    assert [e['session'] for e in board.set_crashed()] == ['s1']
    at = lambda s: util.parse_at(next(r for r in board.rows() if r['session'] == s)['crashed']).timestamp()
    os.utime(tx, (at('s1') + 1,) * 2)   # resumed after the mark
    assert board.set_crashed() == [] and next(r for r in board.rows() if r['session'] == 's1')['status'] == 'left'   # its re-join finished: not revived
    os.remove(later)
    assert board.set_crashed() == []
    row = {r['session']: r for r in board.rows()}
    assert row['s1']['status'] == 'working' and not row['s1'].get('crashed') and row['s1'].get('resumedAt') and row['s2']['status'] == 'left'
    assert row['s3']['status'] == 'left' and row['s4']['status'] == 'working'   # a superseded row stays left
    board._set(row['s1']['_file'], status='left', crashed=row['s3']['crashed'])   # crash-marked again; its transcript moved after
    from bossy.lib import outcomes
    assert outcomes.leave_miss('', 's1', '', False, board.rows(), 30)['code'] == 0   # its agent leaves the already-left row
    assert board.set_crashed() == [] and {r['session']: r for r in board.rows()}['s1']['status'] == 'left'


def test_a_beat_moves_a_crash_marked_row_to_its_new_process(kit_env, tmp_path, monkeypatch):
    from _kit import jsonio
    from bossy.lib import board, util
    monkeypatch.setattr(util, 'holder_alive', lambda e: False if e.get('holderPid') == 1 else True)
    monkeypatch.setattr(board.proc, 'holder', lambda *a: {'holderPid': 7, 'holderStart': ''})
    (tmp_path / 'x').write_text('{}', encoding='utf-8')
    for s, more in (('a-1', {'crashed': '2026-01-01T00:00:00Z', 'joined': '1'}), ('a-2', {'joined': '2'})):   # a-2: a later row that left
        jsonio.write_state(f'{board.board_dir()}/{s}.json', {'agent': 'a', 'session': s, 'run': 'r', 'type': 'revy', 'status': 'left', 'holderPid': 1, 'transcript': str(tmp_path / 'x'), **more})
    board.board('beat', session='a-1')
    row = next(r for r in board.rows() if r['session'] == 'a-1')
    assert (row['status'], row['holderPid']) == ('working', 7)


def test_leave_names_the_other_open_row_of_its_transcript(kit_env, tmp_path, capsys):
    from _kit import jsonio
    from bossy.lib import board
    for s, t in (('a-1', 'x'), ('a-2', 'x'), ('b-1', 'y')):
        jsonio.write_state(f'{board.board_dir()}/{s}.json', {'agent': s[0] + s[2], 'session': s, 'run': 'r', 'type': 'revy', 'status': 'working', 'transcript': str(tmp_path / t)})
    board.board('leave', session='a-2')
    assert 'its shells stay: a1 (a-1); finished there too' in capsys.readouterr().out
    board.board('leave', session='a-1')
    assert 'its shells stay' not in capsys.readouterr().out


def test_a_leave_refused_for_a_running_check_logs_its_reason(kit_env, monkeypatch):
    from _kit import jsonio
    from bossy.lib import board, outcomes
    jsonio.write_state(f'{board.board_dir()}/c-1.json', {'agent': 'c1', 'session': 'c-1', 'run': 'r', 'type': 'revy', 'status': 'working'})
    monkeypatch.setattr(outcomes, 'leave_check', lambda f: 'REFUSED board leave: your check still runs')
    assert board.board('leave', session='c-1') == 1
    assert 'your check still runs' in board.log.CALL.pop('why', '')


@pytest.mark.parametrize('how', ['beat', 'beat after a handoff', 'leave', 'leave by name', 'forced by name', 'two of the name'])
def test_the_agents_own_beat_or_leave_ends_the_recover_mark(kit_env, how):
    """audit recover's leftBy holds a quiet agent's worktree: its own beat or leave ends that; a beat that leaves the row left, a forced leave, or a name two rows share does not."""
    import os
    from _kit import jsonio, proc
    from bossy.lib import board, outcomes
    from crafty.lib import wt_pool
    for s in ('k5-s', 'k5-t')[:2 if how == 'two of the name' else 1]:
        jsonio.write_state(f'{board.board_dir()}/{s}.json', {
            'agent': 'k5', 'session': s, 'run': 'r', 'type': 'revy', 'status': 'left', 'leftBy': 'kitbag audit recover', 'beat': '2026-01-01T00:00:00Z',
            'joined': '2026-01-01T00:00:00Z', 'worktrees': [board.board_dir()], 'holderPid': os.getpid(), 'holderStart': proc.pid_start(os.getpid()),
            **({'handoffBrief': 'x.md'} if how == 'beat after a handoff' else {})})
    held = lambda: 'k5-s' in [r['session'] for r in wt_pool.quiet_rows()]
    assert held()
    if how.split()[0] == 'beat' or how == 'leave':
        board.board(how.split()[0], session='k5-s')
    else:
        outcomes.leave_miss('', 'k5', '', how == 'forced by name', board.rows(), 30)
    row = next(r for r in board.rows() if r['session'] == 'k5-s')
    assert held() == (how in ('beat after a handoff', 'forced by name', 'two of the name')) and row['status'] == ('working' if how == 'beat' else 'left') and (how != 'beat' or 'leftBy' not in row), row


def test_a_second_tester_of_the_same_checks(kit_env, tmp_path, monkeypatch, capsys):   # board._twins, send_to: 12-24 a stopped tester was woken and ran beside its replacement
    import json, os
    from _kit import status, wake as wk
    from bossy.lib import board, wake
    from envy.lib import config as envs
    monkeypatch.setattr(envs, 'env_names', lambda: ['shop-a', 'shop-b'])
    wake.wake(max_minutes=0)
    say = lambda role, text, **k: json.dumps({'type': role, 'message': {'role': role, 'content': [{'type': 'text', 'text': text}], **k}})
    stopped, waits = say('user', '[Request interrupted by user for tool use]'), say('assistant', 'WAITING: the build', stop_reason='end_turn')

    def agent(n, prompt, *more, sub=''):
        f = tmp_path / sub / f'agent-a{n:012d}.jsonl'
        f.parent.mkdir(exist_ok=True)
        f.write_text('\n'.join([json.dumps({'type': 'user', 'message': {'role': 'user', 'content': prompt}}), *more]) + '\n', encoding='utf-8')
        return f

    def join(f, run, **k):
        monkeypatch.setenv('KIT_TRANSCRIPT', str(f))
        capsys.readouterr()
        return board.board('join', type_='checky', run=run, area=f'A{run}', **k), capsys.readouterr().out
    text = 'Local test (tasks abc12345 and abc12346). Env: {}, never shop-b.'.format
    old = agent(1, text('shop-a'), waits)
    assert join(old, 'r1', items=['G1', 'G2'])[0] == 0
    row = lambda: next(r for r in board.rows() if r['run'] == 'r1')
    new = agent(2, 'Test task abc12346 on shop-a.')
    rc, out = join(new, 'r2')
    assert rc == 1 and out.startswith(f"REFUSED board join: {row()['agent']} (run r1") and 'abc12346 on shop-a' in out, out
    assert join(new, 'r2', items=['g2'])[0] == 1
    for f, run, k in ((new, 'r3', {'items': ['H1']}), (agent(3, text('shop-b')), 'r4', {}), (agent(4, 'Test task abc12399 on shop-a'), 'r5', {}),
                      (agent(5, text('shop-a'), sub='workflows'), 'r6', {}), (agent(6, text('shop-a')), 'r1', {})):   # other checks, env, task; a workflow's; the same run
        assert join(f, run, **k)[0] == 0, run
        board._set(max(board.rows(), key=lambda r: os.path.getmtime(r['_file']))['_file'], status='left')
    board._set(row()['_file'], status='working')
    agent(1, text('shop-a'), json.dumps({**json.loads(say('assistant', 'You have hit your limit', stop_reason='stop_sequence')), 'isApiErrorMessage': True}, separators=(',', ':')))
    monkeypatch.setattr(envs, 'env_names', lambda: 1 / 0)   # an odd config: the join goes on
    rc, out = join(new, 'r8')
    assert rc == 0 and 'second-tester check not run: ZeroDivisionError' in out and row()['status'] == 'working', out
    board._set(next(r for r in board.rows() if r['run'] == 'r8')['_file'], status='left')
    monkeypatch.setattr(envs, 'env_names', lambda: ['shop-a', 'shop-b'])
    assert join(new, 'r9')[0] == 0 and row()['status'] == 'left'   # died on a limit: replaced
    board._set(row()['_file'], status='working', takenOverBy=None)
    agent(1, text('shop-a'), stopped)
    os.utime(old, (1.0, 1.0))
    status.tail_cached('claude', str(old))
    for k in ('killed', 'waits', 'cut', 'calls'):   # a copy an older kit cached
        status._TAILS['cache'][os.path.abspath(old)].pop(k)
    assert status.tail_cached('claude', str(old))['killed']
    wk.post(row()['agent'], 'board-msg', None, 'from devy-9 [question]: x')
    assert wake.wake(max_minutes=0, grace_sec=0) == 4 and board.send_to(row()['agent']).startswith('NOT NOW')   # no line that would start it again
    rc, out = join(new, 'r7')
    assert rc == 0 and 'was stopped or died on the same env and task' in out and row()['status'] == 'left', out
    capsys.readouterr()
    assert board.board('beat', session=row()['session']) == 1 and 'TAKEN OVER' in capsys.readouterr().out


def test_join_area_overlap_watch(kit_env):
    from bossy.lib import board
    live = [{'agent': 'kitty-a', 'type': 'kitty', 'run': 'r1', 'area': 'kitlib/bossy/lib ROUTER.md'},
            {'agent': 'kitty-b', 'type': 'kitty', 'run': 'r2', 'area': 'skills/envy'}, {'agent': 'devy-1', 'type': 'devy', 'run': 'r3', 'area': 'ROUTER.md'}]
    w = board.area_overlap('kitty', 'r9', 'kitlib\\bossy\\lib\\board.py, docs', live)
    assert len(w) == 1 and 'kitty-a' in w[0] and 'kitlib/bossy/lib/board.py' in w[0]
    two = board.area_overlap('kitty', 'r9', 'ROUTER.md skills', live)
    assert len(two) == 1 and 'kitty-a (router.md) · kitty-b (skills)' in two[0], two   # one line for all of them
    assert board.area_overlap('kitty', 'r1', 'ROUTER.md', live) == [] and board.area_overlap('devy', 'r9', 'ROUTER.md', live) == []
    from bossy.lib import budget as usage   # a crew join's peers: one line per run, no padded beat / spend columns (board show keeps them)
    peers = [dict(a, items='T1,T2,T3', status='working', beat='2026-12-22T10:00:00Z', budget=400000) for a in live[:1]] + [{'agent': 'kitty-c', 'run': 'r1', 'status': 'check X (1/3)'}]
    rows = usage.show_board_rows(peers, brief=True)
    assert len(rows) == 2 and rows[1].endswith(': kitty-a T1,T2 +1 · kitty-c check X (1/3) (rows: board show -Run r1)') and 'beat' not in rows[1], rows


def test_grep_answer_grouped_and_whole(tmp_path):   # ctx_hook.grep_out: each path once, function ranges, every line kept in its order
    from bossy import ctx_hook
    (tmp_path / 'one.py').write_text('X = 1\n@deco\ndef run():\n    a = X\n    return a\n')
    (tmp_path / 'two-3-b.md').write_text('X\n')
    one, two = str(tmp_path / 'one.py'), str(tmp_path / 'two-3-b.md')
    text = '\n'.join([f'{one}:1:X = 1', f'{one}-2-@deco', '--', f'{one}:4:    a = X', f'{one}:5:    return 7:b', f'{two}:1:X'])
    j = {'tool_name': 'Grep', 'tool_input': {}, 'cwd': str(tmp_path), 'tool_response': {'mode': 'content', 'content': text, 'numLines': 6}}
    got = ctx_hook.grep_out(j)
    assert got['numLines'] == 6 and got['content'].split('\n') == [
        f"under {one[:-len('one.py')]}", 'one.py', '1:X = 1', '@run 2..5', '2-@deco', '--', '4:    a = X', '5:    return 7:b', 'two-3-b.md', '1:X']
    for over in ({'tool_name': 'Bash'}, {'tool_input': {'-n': False}}, {'tool_input': {'-n': 'false'}}, {'tool_response': dict(j['tool_response'], content='1:X = 1')}, {'tool_response': 'an error'}):
        assert ctx_hook.grep_out({**j, **over}) is None
    (tmp_path / 'm').mkdir()
    for f in ('m/run', 'm/run-20-b.txt', 'm/001-a.sql', 'm/002-b.sql'):
        (tmp_path / f).write_text('x\n')
    (tmp_path / 'm/f.py').write_text('def a():\n    x = 1\n\n\ndef b():\n    y = 1\n')

    def grouped(*ls):
        return ctx_hook.grep_out({**j, 'tool_response': {'mode': 'content', 'content': '\n'.join(ls)}})['content'].split('\n')
    assert grouped('m/run:1:x', 'm/run:2:x', 'm/run:3:x', 'm/run-20-b.txt-1-x')[-1] == 'm/run-20-b.txt-1-x'   # a name that goes on after a known one
    assert './001-a.sql' in grouped('m/001-a.sql:1:xx', 'm/001-a.sql:2:xx', 'm/002-b.sql:1:xx', 'm/002-b.sql:2:xx')   # never read as line 1
    got = grouped(*[f'm/f.py{s}{n}{s}x' for n, s in ((1, '-'), (2, ':'), (3, '-'), (4, '-'), (5, '-'), (6, ':'))])
    assert got.index('@b 5..6') < got.index('5-x')   # a context line under its own function


def test_a_revived_row_names_the_session_process_that_owns_its_transcript(kit_env, tmp_path, monkeypatch):
    import os, time
    from _kit import jsonio, paths
    from bossy.lib import board, util
    monkeypatch.setattr(util, 'holder_alive', lambda e: e.get('holderPid') == 9)
    monkeypatch.setattr(board, '_was_running', lambda at: True)
    tx = tmp_path / 'sess-1' / 'subagents' / 'agent-a.jsonl'
    tx.parent.mkdir(parents=True)
    tx.write_text('{}', encoding='utf-8')
    for s, pid in (('sess-1', 9), ('sess-2', 8)):
        jsonio.write_state(f"{paths.kit_path('live-sessions', create=True)}/{s}.json", {'session': s, 'holderPid': pid, 'holderStart': 'now'})
    jsonio.write_state(f'{board.board_dir()}/s1.json', {'agent': 'a', 'session': 's1', 'status': 'left', 'crashed': '2026-12-11T10:00:00.000Z', 'holderPid': 1, 'transcript': str(tx), 'joined': '1'})
    assert board.set_crashed() == []
    row = next(r for r in board.rows() if r['session'] == 's1')
    assert (row['status'], row['holderPid'], row['holderStart']) == ('working', 9, 'now')
    os.utime(tx, (time.time() - 3600,) * 2)   # one long build, no beat yet
    assert board.set_crashed() == []


def test_the_context_check_comes_before_the_compaction_of_the_role(kit_env, tmp_path, monkeypatch):
    import json
    from bossy import ctx_hook
    (tmp_path / 'agents').mkdir()
    (tmp_path / 'agents' / 'devy.md').write_text('---\nname: devy\nautoCompactWindow: 230000\n---\n', encoding='utf-8')
    monkeypatch.setattr(ctx_hook, 'KIT', str(tmp_path))
    for role, ctx, want in (('devy', 140000, None), ('devy', 150000, 'compacted at about 197k'), ('revy', 150000, None), ('revy', 185000, 'next check at 380k')):
        tf = tmp_path / f'agent-{role}{ctx}.jsonl'
        tf.with_suffix('.meta.json').write_text(json.dumps({'agentType': role}), encoding='utf-8')
        got = ctx_hook.ask_line(str(tf), ctx, 180000, 200000, str(tmp_path / 'c'))
        assert (want in got if want else got is None), (role, ctx, got)
    tf = str(tmp_path / 'agent-devy150000.jsonl')   # asked above; after the compaction the next cycle asks once more
    assert [bool(ctx_hook.ask_line(tf, ctx, 180000, 200000, str(tmp_path / 'c'))) for ctx in (160000, 40000, 50000, 150000, 160000)] == [False, False, False, True, False]
