"""Session history (owner 2026-12-04): 2 fake transcripts, one resumed (a CLI version change), one compacted; the second read
parses only new lines; a workflow step session, a hidden one, context per call, unpriced tokens; the Trends coordinator-hours row
(coordinator + interactive sessions only); command labels (cmd_label); a board run joins the session that spawned it, a heartbeat
folds into the next /resume, two same-role agents get no guessed transcript.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area session-history. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json
DAY = '2026-12-04'   # history(NOW) prunes on NOW, never the real clock
NOW = datetime.datetime.fromisoformat(f'{DAY}T12:00').astimezone()


def _ln(kind, at, ver='2.0.1', **kw):
    o = {'type': kind, 'timestamp': f'{DAY}T{at}:00.000Z', 'version': ver, 'sessionId': 's'}
    o.update(kw)
    return json.dumps(o, separators=(',', ':'))


def _asst(at, mid, ver='2.0.1', tool=None, out=100):
    content = [{'type': 'tool_use', 'id': 'tu', 'name': tool, 'input': {}}] if tool else [{'type': 'text', 'text': 'ok'}]
    return _ln('assistant', at, ver, message={'id': mid, 'role': 'assistant', 'model': 'claude-opus-4-1', 'content': content,
                                              'usage': {'input_tokens': 10, 'output_tokens': out, 'cache_read_input_tokens': 1000, 'cache_creation_input_tokens': 50}})


def _user(at, text, ver='2.0.1', **kw):
    return _ln('user', at, ver, message={'role': 'user', 'content': text}, **kw)


def test_a_transcript_is_read_in_blocks(kit_env, tmp_path, monkeypatch):
    from bossy.lib import session_history as sh
    f = tmp_path / 'big.jsonl'
    f.write_text('\n'.join([_user('08:00', 'x' * 900), *(_asst(f'08:{n:02d}', f'msg_{n}') for n in range(1, 9))]) + '\n{"cut', encoding='utf-8')
    whole = sh.scan_file(str(f), None, [10 ** 9], 300)
    seen = []
    monkeypatch.setattr(sh, 'BLOCK', 300)   # shorter than one line: it grows
    real = open
    monkeypatch.setattr(sh, 'open', lambda *a, **k: seen.append(1) or real(*a, **k), raising=False)
    assert sh.scan_file(str(f), None, [10 ** 9], 300) == whole and len(seen) > 3 and whole['off'] == f.stat().st_size - 5


def test_one_bad_line_costs_only_itself(kit_env, tmp_path, monkeypatch):
    from bossy.lib import session_history as sh
    f, real, seen = tmp_path / 'a.jsonl', sh._line, []
    f.write_text('\n'.join(_asst(f'08:0{n}', f'msg_{n}') for n in range(1, 7)) + '\n', encoding='utf-8')
    monkeypatch.setattr(sh, '_line', lambda rec, ln, gap: 1 / 0 if 'msg_3' in ln or 'msg_4' in ln else (seen.append(ln), real(rec, ln, gap)))
    rows = []
    monkeypatch.setattr(sh.log, 'write_log', lambda *a: rows.append(a[2]['lines']))
    rec = sh.scan_file(str(f), None, [10 ** 9], 300)
    assert len(seen) == 4 and rows == [2] and rec['off'] == f.stat().st_size


def test_one_bad_transcript_costs_only_itself(kit_env, tmp_path, monkeypatch):
    from bossy.lib import session_history as sh
    shell = _ln('assistant', '08:01', message={'id': 'm1', 'model': 'x', 'content': [{'type': 'tool_use', 'id': 'tu', 'name': 'Bash', 'input': {'command': 'echo @'}}]}).replace('@', '\\ud83d')   # a cut emoji
    for n in ('a', 'b', 'c'):
        (tmp_path / f'{n}.jsonl').write_text('\n'.join([_user('08:00', 'hello ' + n), *([shell] if n == 'a' else []), _asst('08:02', 'm2')]) + '\n', encoding='utf-8')
    real = sh.scan_file
    monkeypatch.setattr(sh, 'scan_file', lambda p, *a: 1 / 0 if p.endswith('b.jsonl') else real(p, *a))
    hx = sh.history(NOW, dirs=[str(tmp_path)], cache_file=str(tmp_path / 'cache.json'))
    assert sorted(x['id'] for x in hx['sessions']) == ['a', 'c']


def test_session_history(kit_env, tmp_path):
    from bossy.lib import session_history as sh, supervise_resources as sr
    d = tmp_path / 'proj'
    d.mkdir()
    a = [_user('08:00', 'fix the login bug ' + 'x' * 200), _asst('08:01', 'msg_1', tool='Agent'), _asst('08:01', 'msg_1', tool='Bash'),
         _user('08:02', [{'type': 'tool_result', 'content': 'secret body'}]), _asst('08:03', 'msg_2'),
         _user('10:00', 'continue', ver='2.0.2'), _asst('10:05', 'msg_3', ver='2.0.2')]
    b = [_ln('ai-title', '09:00', aiTitle='Compaction run'), _user('09:00', 'hello'), _asst('09:02', 'msg_9'),
         _user('09:04', 'summary of the earlier part', isCompactSummary=True), _asst('09:05', 'msg_10')]
    (d / 'sa.jsonl').write_text('\n'.join(a) + '\n', encoding='utf-8')
    (d / 'sb.jsonl').write_text('\n'.join(b) + '\n', encoding='utf-8')
    nl = chr(13) + chr(10)
    w = [_user('11:00', '[Workflow harness - computed task] x' + nl + '  STEP (devy, role lead): fix T2.' + nl + ' more'),
         _ln('assistant', '11:01', message={'id': 'm_w', 'model': 'acme-x', 'content': [], 'usage': {'input_tokens': 5, 'output_tokens': 1, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}})]
    (d / 'sw.jsonl').write_text('\n'.join(w) + '\n', encoding='utf-8')
    (d / 'sh.jsonl').write_text(_user('11:30', 'hi') + '\n', encoding='utf-8')
    cf = str(tmp_path / 'cache.json')
    hx = sh.history(NOW, dirs=[str(d)], cache_file=cf)
    s = {x['id']: x for x in hx['sessions']}
    assert s['sa']['kind'] == 'coordinator' and s['sa']['calls'] == 3 and s['sa']['ctx'] == 1060 and s['sa']['ctxPk'] == 1060 and s['sa']['hit'] == 94.3
    assert s['sw']['kind'] == 'workflow' and s['sw']['step'] == 'devy · fix T2.' and s['sw']['unpriced'] == 6 and s['sw']['unpricedModels'] == ['acme-x'] and s['sw']['cost'] == 0.0
    assert s['sh']['hidden'] and hx['totals']['turns'] == 4   # sa 2 + sb 1 + sw 1; the hidden session is not counted
    assert s['sa']['resumes'] == 1 and len(s['sa']['segs']) == 2 and s['sa']['turns'] == 2
    assert s['sa']['title'] == 'fix the login bug ' + 'x' * 62 and len(s['sa']['title']) == 80
    assert s['sa']['agents'] == 1 and s['sa']['tools'] == 2 and s['sa']['tok']['out'] == 300   # msg_1 streamed twice: counted once
    assert s['sa']['active'] == 8 * 60   # 08:00-08:03 and 10:00-10:05; the 2 h gap is idle
    assert s['sb']['compactions'] == 1 and s['sb']['title'] == 'Compaction run' and s['sb']['resumes'] == 0
    assert 'secret body' not in open(cf, encoding='utf-8').read()
    with open(d / 'sb.jsonl', 'a', encoding='utf-8') as fh:   # incremental: only the new line is parsed
        fh.write(_user('09:06', 'one more') + '\n')
    off = json.load(open(cf, encoding='utf-8'))[str(d / 'sb.jsonl')]['off']
    hx = sh.history(NOW, dirs=[str(d)], cache_file=cf)
    assert {x['id']: x for x in hx['sessions']}['sb']['turns'] == 2 and off > 0
    s = {x['id']: x for x in hx['sessions']}
    day = next(iter(s['sa']['days']))
    want = sum(s[k]['days'].get(day, [0])[0] for k in ('sa', 'sb')) / 60   # coordinator + interactive; the workflow and hidden ones left out
    assert sr.coord_day_row(hx, [day])[0]['v'] == [want] and want > 0
    # the cache is rewritten at most every CACHE_WRITE_SEC: a fresh one is kept, a stale one is written
    import os
    off = lambda: json.load(open(cf, encoding='utf-8'))[str(d / 'sb.jsonl')]['off']
    o1 = off()
    with open(d / 'sb.jsonl', 'a', encoding='utf-8') as fh:   # appended lines change the cache (its rows advance in place)
        fh.write(_user('09:07', 'two more') + '\n')
    sh.history(NOW, dirs=[str(d)], cache_file=cf)
    assert off() == o1   # written moments ago: skipped
    os.utime(cf, (0, 0))
    sh.history(NOW, dirs=[str(d)], cache_file=cf)
    assert off() > o1


def test_agent_rows(kit_env, tmp_path):
    import os
    from bossy.lib import session_history as sh
    d = tmp_path / 'proj'
    w = d / 'S1' / 'subagents' / 'workflows' / 'wf1'
    w.mkdir(parents=True)
    (d / 'S1.jsonl').write_text(_user('08:00', 'go') + '\n' + _asst('08:01', 'm1') + '\n', encoding='utf-8')
    for n in ('a1', 'a2'):
        (w / f'agent-{n}.jsonl').write_text(_user('08:02', 'step') + '\n' + _asst('08:03', f'm-{n}') + '\n', encoding='utf-8')
    (w / 'agent-a1.meta.json').write_text('{"agentType": "devy"}', encoding='utf-8')
    (w / 'agent-a2.meta.json').write_text('[1]', encoding='utf-8')   # not an object: no role, no crash
    old = NOW.timestamp() - 26 * 3600
    os.utime(w / 'agent-a2.jsonl', (old, old))   # out of the 25 h window: no row
    hx = sh.history(NOW, dirs=[str(d)], cache_file=str(tmp_path / 'c.json'))
    assert [(a['id'], a['parent'], a['wf'], a['role']) for a in hx['agents']] == [('agent-a1', 'S1', 'wf1', 'devy')] and hx['agents'][0]['hourTok']


def test_shell_calls_per_hour(kit_env, tmp_path):
    from bossy.lib import session_history as sh
    d = tmp_path / 'proj'
    d.mkdir()
    call = _ln('assistant', '08:00', message={'id': 'm1', 'role': 'assistant', 'model': 'claude-opus-4-1', 'usage': {'input_tokens': 5, 'output_tokens': 7},
                                              'content': [{'type': 'tool_use', 'id': 'tu1', 'name': 'Bash', 'input': {'command': 'git status --short'}}]})
    res = _user('08:02', [{'type': 'tool_result', 'tool_use_id': 'tu1', 'content': 'M a.py ' * 40}], toolUseResult={'stdout': 'M a.py ' * 400, 'stderr': ''})
    (d / 'sc.jsonl').write_text('\n'.join([_user('07:59', 'go'), call, res]) + '\n', encoding='utf-8')
    (tmp_path / 'shell-cpu.json').write_text('{"tu1": [30, 1]}', encoding='utf-8')   # the sweep sampled it: 30 s CPU-busy
    s = sh.history(NOW, dirs=[str(d)], cache_file=str(tmp_path / 'c.json'))['sessions'][0]
    (hk, cmds), = s['shells'].items()
    mins, tin, tout, n, busy, sampled, s_wall = cmds['other|git status']
    assert mins == 2.0 and n == 1 and tin == 5 and tout == 70 and [sum(v) for v in s['hourTok'].values()] == [12]   # 18 chars in: 5 tokens; out: the 280-char result only, never toolUseResult
    assert (busy, sampled, s_wall) == (0.5, 1, 2.0)   # active 0.5 min, waiting 1.5 min of the sampled call
    assert s['tm'] == [1.0, 0.0, 0.0, 0.0, 2.0, 0.0]   # model 08:00 after the prompt, the shell call as other tool time
    assert 'M a.py' not in open(tmp_path / 'c.json', encoding='utf-8').read()   # the cache keeps labels and counts, never output


def test_cmd_group(tmp_path):
    from bossy.lib.session_history import cmd_group
    kit = tmp_path / 'kit'
    (kit / 'kitlib' / '_kit').mkdir(parents=True)
    (kit / 'kitlib' / '_kit' / 'paths.py').write_text('', encoding='utf-8')
    k, other = kit.as_posix(), (tmp_path / 'app').as_posix()
    assert cmd_group(f'python -X utf8 {k}/kitlib/bossy/bossy.py land board') == 'kit'
    assert cmd_group(f'cd {k} && python -X utf8 kitlib/crafty/crafty.py check') == 'kit'   # relative: its cd dir
    assert cmd_group('python -X utf8 kitlib/bossy/kitbag.py lint', cwd=k) == 'kit'   # relative: the transcript's cwd
    assert cmd_group('python -X utf8 kitlib/bossy/kitbag.py lint', cwd=other) == 'other'   # same name, no kit there
    assert cmd_group(f'cd {k} && git status') == 'other' and cmd_group(f'python {other}/tools/x.py') == 'other'


def test_cmd_label():
    from bossy.lib.session_history import cmd_label
    cases = {'cd D:/x && python -X utf8 D:/k/kitlib/bossy/bossy.py board beat -S': 'bossy.py board', 'git -C D:/x status': 'git status',
             '"C:/v/Scripts/python.exe" -X utf8 "D:/k/tool.py" check': 'tool.py check', 'd=$(node -e 1 dir)': 'node',
             'git status --short': 'git status', 'for m in 1 2; do echo; done': 'other', 'python -X utf8 -c "print(1)"': 'python -c',
             'for r in a b; do git -C D:/x/$r fetch -q 2>&1 | tail -1; done': 'git fetch', 'cd D:/k && L=$(python -X utf8 c.py dir -A x | tail -1); cat $L': 'c.py dir',
             'ls; pwsh -NoProfile -File D:/k/crafty.ps1 dir -Agent a': 'crafty.ps1 dir',   # ref-ok: transcripts hold old calls
             '(cd D:/x && make)': 'make', '$env:X=1; python a.py run': 'a.py run', 'if git diff --quiet; then echo; fi': 'git diff', 'Set-Location D:/x; Get-Content a': 'other',
             'FOO=1 npm test': 'npm test', 'py -m pytest -q': 'python -m pytest', 'timeout 115 python -X utf8 k.py ui-check': 'k.py ui-check', '': 'shell'}
    assert {c: cmd_label(c) for c in cases} == cases


def test_board_agent_ambiguous_transcript(kit_env, tmp_path):
    from bossy.lib import session_history as sh
    used = '{"type":"assistant","timestamp":"2026-12-04T09:00:05Z","message":{"id":"msg_1","model":"m","usage":{"input_tokens":2,"output_tokens":5}}}\n'
    for n, body in (('h', '{"type":"user","isMeta":true,"turnOrigin":"scheduled","timestamp":"2026-12-04T09:00:00Z","message":{"content":"Run x"}}\n' + used),
                    ('o', '{"type":"user","timestamp":"2026-12-04T09:00:00Z","message":{"content":"fix it"}}\n{"type":"user","isMeta":true,"turnOrigin":"scheduled","timestamp":"2026-12-04T09:01:00Z","message":{"content":"Run x"}}\n')):
        (tmp_path / f'{n * 8}.jsonl').write_text(body, encoding='utf-8')
    import datetime
    at = datetime.datetime(2026, 12, 4, 10, tzinfo=datetime.timezone.utc)   # the transcripts' day: a fixed date ages out of the 14-day window
    kinds = {s['id']: s['kind'] for s in sh.history(now=at, dirs=[str(tmp_path)], cache_file=str(tmp_path / 'c.json'))['sessions']}
    assert kinds.get('h' * 8) == 'heartbeat' and kinds.get('o' * 8) != 'heartbeat'   # only a session with no owner prompt
    s = _board_page(kit_env, extra_agent=True)
    assert '>No usage record<' in s   # two same-role agents alive at the join: no transcript guessed


def _board_page(kit_env, extra_agent=False):   # a board run whose join stamped the coordinator 'a', a heartbeat 'h' before its /resume
    import json
    from _kit import paths
    from bossy.lib import supervise_resources as sr
    b = {'agent': 'devy-x', 'type': 'devy', 'session': 'devy-x-1', 'run': 'r9', 'joined': '2026-12-04T09:00:00', 'beat': '2026-12-04T09:10:00', 'callerSession': 'a' * 8}
    with open(paths.kit_path('board', create=True) + '/devy-x-1.json', 'w', encoding='utf-8') as fh:
        json.dump(b, fh)
    h9 = '2026-12-04 09'
    ses = lambda i, k, f0, l0, **x: dict({'id': i * 8, 'kind': k, 'title': 'T' + i, 'first': f'2026-12-04T{f0}', 'last': f'2026-12-04T{l0}', 'hours': {h9: 1}, 'hourTok': {h9: [1, 2, 0, 0]}}, **x)
    ag = lambda i: {'id': i, 'parent': 'a' * 8, 'wf': '', 'tf': f'D:/p/aaaaaaaa/subagents/agent-{i}.jsonl', 'role': 'devy', 'desc': 'fix', 'done': True,
                    'first': '2026-12-04T08:59:30', 'last': '2026-12-04T09:10:00', 'hours': {h9: 10}, 'hourTok': {h9: [5, 6, 0, 0]}}
    hx = {'sessions': [ses('a', 'coordinator', '08:00:00', '09:29:00', segs=[['2026-12-04T08:00:00', '2026-12-04T08:30:00', 1800], ['2026-12-04T09:03:00', '2026-12-04T09:29:00', 1560]]),
                       ses('h', 'heartbeat', '09:02:00', '09:02:30')], 'agents': [ag('g1')] + ([ag('g2')] if extra_agent else [])}
    j = {'at': '2026-12-04T09:30:00', 'next': '', 'flags': [], 'agents': [], 'sessions': [], 'shells': [], 'stats': {}, 'sessionHistory': hx, 'boardLive': [b]}
    return sr.format_supervise_html(j, parts=True, only=('runs',))['secs']['runs']


def test_board_run_session_and_heartbeat(kit_env, tmp_path):
    from bossy.lib import session_history as sh
    f = tmp_path / 'x.jsonl'
    f.write_text('{"type":"user","isMeta":true,"turnOrigin":"scheduled"}\n', encoding='utf-8')
    assert sh.scheduled(str(f)) and not sh.scheduled(str(tmp_path / 'none.jsonl'))
    s = _board_page(kit_env)
    assert "-none'" not in s and '>No usage record<' not in s   # the board run joins the session that spawned it, its agent's transcript by role + join time
    assert 'rr-sess-hhhhhhhh' not in s and 'aaaaaaaa · Ta' in s   # the heartbeat folds into the session /resume opened next; an ended session: id + first prompt
