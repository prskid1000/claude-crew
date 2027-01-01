"""Sessions from the OS process list (bossy/lib/sessions.py process_sessions, owner 2026-12-04): this kit's claude processes joined to
their live-sessions rows; only hook-registered rows listed; claude outside the kit apart; the desktop app and gone rows dropped;
one row per process when the hook id and CLAUDE_CODE_SESSION_ID differ; caller_sessions.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area sessions. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import json
import os

import pytest

T0 = datetime.datetime(2026, 12, 4, 9, 0, tzinfo=datetime.timezone.utc)


def _p(pid, name, cl='', ppid=1, ws=2 ** 30, path=''):
    return {'Id': pid, 'ParentId': ppid, 'Name': name, 'CommandLine': cl, 'Path': path, 'WorkingSet': float(ws), 'Created': T0}


def test_process_sessions(kit_env, tmp_path, monkeypatch):
    from _kit import paths
    from bossy.lib import sessions, util
    clone = tmp_path / 'clone'
    (clone / 'kitlib' / 'bossy').mkdir(parents=True)
    other = os.path.abspath(os.sep)   # tmp_path may sit inside a kit (the runtime folder): the drive root holds none
    d = paths.kit_path('live-sessions', create=True)
    for sid, pid in (('s1', 100), ('gone', 999)):
        with open(os.path.join(d, f'{sid}.json'), 'w', encoding='utf-8') as f:
            json.dump({'session': sid, 'name': f'codebase-{sid}', 'holderPid': pid, 'holderStart': '2026-12-04T09:00:00.5000000Z',
                       'started': '2026-12-04T09:00:01Z', 'seen': paths.kit_stamp()}, f)
    monkeypatch.setattr(util, 'holder_alive', lambda r: str(r.get('holderPid')) == '100')
    monkeypatch.setattr(sessions, '_ROWS', None)
    monkeypatch.setattr(sessions, '_ME', {'holderPid': 100, 'holderStart': ''})
    procs = [_p(100, 'claude.exe.old.1764838000.100', r'C:\u\.local\bin\claude.exe'), _p(101, 'node.exe', 'node x.js', ppid=100),
             _p(200, 'node.exe', r'node C:\npm\node_modules\@anthropic-ai\claude-code\cli.js'),
             _p(300, 'claude.exe'), _p(400, 'claude.exe', r'C:\AnthropicClaude\claude.exe --type=renderer'),
             _p(600, 'claude', f'claude --add-dir "{clone}"'), _p(700, 'node.exe', r'python -X utf8 D:\x\.claude\kitlib\pokey\lib\browser.py')]
    cwd = {100: str(tmp_path), 200: os.path.join(kit_env, 'skills'), 300: other, 600: ''}
    r = sessions.process_sessions(procs, cwd_of=lambda pid: cwd.get(pid, ''))
    by = {s['holderPid']: s for s in r['sessions']}
    # only hook-registered rows: 200 / 600 (kit, no row) never listed; 999 gone, 300 outside the kit, 400 the desktop app, 700 a script
    assert set(by) == {100}
    assert by[100]['name'] == 'codebase-s1' and by[100]['registered'] and by[100]['me'] and by[100]['ram'] == 2.0   # renamed exe joins
    assert [(o['pid'], o['cwd']) for o in r['other']] == [(300, other)]
    json.dumps(r)   # the report writes it as is


def test_register_two_ids_one_row(kit_env, monkeypatch):
    from _kit import paths, proc
    from bossy.lib import sessions, util
    monkeypatch.setattr(sessions, '_ME', {'holderPid': 100, 'holderStart': ''})
    monkeypatch.setattr(proc, 'pid_alive', lambda pid, start=None: str(pid) == '100')
    monkeypatch.setattr(util, 'holder_alive', lambda r: str(r.get('holderPid')) == '100')
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'env-id')
    d = paths.kit_path('live-sessions', create=True)
    sessions.register_session({'session_id': 'hook-id', 'cwd': kit_env})
    for beat in (False, True, False):   # health by hand, a heartbeat, again: the hook's row stays the one row
        sessions.register_session(beat=beat)
        assert [r['session'] for r in util.read_json_files(d)] == ['hook-id']
    sessions.register_session({'session_id': 'new-id', 'cwd': kit_env})   # /clear: the hook's new id replaces it
    assert [r['session'] for r in util.read_json_files(d)] == ['new-id']


def test_health_hook_stdin(kit_env, monkeypatch):
    import sys
    import threading
    from bossy.lib import hooks, kit_admin

    class Stop(Exception):
        pass

    class Pipe:
        def __init__(self, text, gate=None):
            self.text, self.gate = text, gate

        def isatty(self):
            return False

        def read(self):
            if self.gate:
                self.gate.wait(10)   # a pipe nobody closes
            return self.text

    def run_health(pipe):
        seen = []

        def rec(name, **kw):
            seen.append(kw.get('hook'))
            raise Stop   # the rest of health is not under test
        monkeypatch.setattr(sys, 'stdin', pipe)
        monkeypatch.setattr(hooks, 'run', rec)
        monkeypatch.setattr(kit_admin, '_health_kit_lines', lambda kit: [])
        monkeypatch.setattr(kit_admin, '_HOOK_STDIN_SEC', 0.05)
        with pytest.raises(Stop):
            kit_admin.health()
        return seen
    gate = threading.Event()
    try:
        assert run_health(Pipe('', gate)) == [None]   # never closes: health returns, no hook
    finally:
        gate.set()
    assert run_health(Pipe('{"session_id":"s1"}')) == [{'session_id': 's1'}]


def test_health_overdue_beat_is_one_line(kit_env, monkeypatch):
    import io
    import sys
    from _kit import host, jsonio, paths
    from bossy.lib import hooks, kit_admin, outcomes, sessions, supervise_report, util
    old = (util.now() - datetime.timedelta(hours=5)).strftime('%Y-%m-%dT%H:%M:%SZ')
    jsonio.write_atomic(paths.kit_path('supervise-state'), json.dumps({'coordAt': old, 'report': {'at': old}}))
    d = paths.kit_path('board', create=True)
    jsonio.write_atomic(os.path.join(d, 'devy-x.json'), json.dumps({'agent': 'devy-x', 'status': 'active', 'beat': paths.kit_stamp()}))
    for mod, name, val in ((sessions, 'sessions', []), (hooks, 'run', []), (kit_admin, '_health_kit_lines', []), (kit_admin, 'pyc_line', ''),
                           (supervise_report, 'background_call', []), (host, 'repo_sweep', None), (outcomes, 'retro_due', None)):
        monkeypatch.setattr(mod, name, lambda *a, _v=val, **k: list(_v) if isinstance(_v, list) else _v)
    monkeypatch.setattr(hooks, 'targets', lambda point: [])
    msgs = []
    monkeypatch.setattr(kit_admin, 'fit_status', lambda m, room: msgs.extend(m) or '')
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"source":"compact","session_id":"s1"}'))
    assert kit_admin.health() == 0
    assert len(msgs) == 1 and msgs[0].startswith('heartbeat OVERDUE') and '1 agent(s) live' in msgs[0], msgs
    assert "cron '0 */2 * * *'" in msgs[0] and sessions.beat_cron(20) == '*/20 * * * *'   # 120 is no minute step


def test_health_compact_rules_never_wait_for_a_slow_part(kit_env, monkeypatch, capsys):
    """After a compaction: a part that hangs is named and the rules print; over the hook cap the cut is named (12-26: the hook's 15 s)."""
    import io
    import sys
    import threading
    import types
    from _kit import host, jsonio, notes, paths
    from bossy.lib import hooks, kit_admin, outcomes, supervise_report
    jsonio.write_atomic(os.path.join(paths.kit_path('decisions', create=True), 'dec-x.json'), json.dumps({'id': 'dec-x', 'status': 'pending'}))
    for i, more in (('envfix-y', {'kind': 'envfix'}), ('dec-fyi', {'blocking': False}), ('dec-crash', {'units': [{}]})):   # no owner ask
        jsonio.write_atomic(os.path.join(paths.kit_path('decisions'), f'{i}.json'), json.dumps({'id': i, 'status': 'pending', **more}))
    monkeypatch.setattr(host, 'repo_sweep', lambda: None)
    monkeypatch.setattr(outcomes, 'retro_due', lambda: None)
    gate, hung, asked, limits, within = threading.Event(), threading.Event(), [], [], kit_admin._within

    def clock():   # the start, then the limit check: the time is up once the slow part runs, never by a loaded machine
        asked.append(1)
        return 1000.0 if len(asked) % 2 else hung.wait(60) and 1099.0
    monkeypatch.setattr(kit_admin, 'time', types.SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(kit_admin, '_within', lambda parts, until: limits.append(until) or within(parts, until))
    monkeypatch.setattr(kit_admin, '_health_kit_lines', lambda kit: hung.set() or gate.wait(60) and [])
    monkeypatch.setattr(hooks, 'targets', lambda point: [])
    monkeypatch.setattr(hooks, 'run', lambda *a, **k: [])
    monkeypatch.setattr(supervise_report, 'background_call', lambda *a, **k: [])
    size = 200
    monkeypatch.setattr(notes, 'start_context', lambda router, roles: '## rules\n' + 'a rule line\n' * size)

    class Unread(io.StringIO):   # a busy machine: the hook's JSON not read in time
        def read(self, *a):
            gate.wait(60)
            return ''

    def run(stdin=None):
        monkeypatch.setattr(sys, 'stdin', stdin or io.StringIO('{"source":"compact"}'))
        hung.clear()
        assert kit_admin.health() == 0
        return json.loads(capsys.readouterr().out.strip().splitlines()[-1])['hookSpecificOutput']['additionalContext']
    try:
        ctx = run()
        assert ctx.startswith('## rules') and 'left out (not done in 6 s): kit repo' in ctx and 'owner asks open: 1 (dec-x)' in ctx
        monkeypatch.setattr(kit_admin, '_HOOK_STDIN_SEC', 0.05)
        assert 'left out (not done in 6 s): kit repo' in run(Unread())
        size = 2000
        ctx = run()
        assert ctx.startswith('## rules') and len(ctx) <= notes.HOOK_CAP and 'LEFT OUT at the 10000-character hook cap' in ctx
        assert limits == [1006.0] * 3   # 6 s from health's start
        waits = []

        class Clocked(threading.Thread):
            def join(self, timeout=None):
                waits.append(timeout)
        monkeypatch.setattr(kit_admin, 'threading', types.SimpleNamespace(Thread=Clocked))
        for now in (1002.0, 1099.0):   # what is left of the limit, never less than none
            monkeypatch.setattr(kit_admin, 'time', types.SimpleNamespace(monotonic=lambda: now))
            within([], 1006.0)
        assert waits == [4.0, 0.0]
    finally:
        gate.set()


def test_kit_of(kit_env, tmp_path):
    from bossy.lib import sessions
    assert sessions.kit_of(str(tmp_path)) == 'this' and sessions.kit_of(kit_env) == 'this'
    assert sessions.kit_of(os.path.join(kit_env, 'kitlib', 'crafty')) == 'this'
    assert sessions.kit_of('') == ''


def test_unparsable_stamp_is_never_fresh(kit_env):
    from bossy.lib import sessions
    assert not sessions.session_fresh({'beat': 'not a time'}) and not sessions.session_fresh({})
    assert sessions._mins('bad') == float('inf')


def test_caller_sessions():
    from bossy.lib.sessions import caller_sessions
    u = '5bdd82c4-35e0-4200-94e1-78b72fe9bd3b'
    row = lambda s, j, **k: dict({'session': s, 'joined': f'2026-12-08T09:{j}:00Z', 'holderPid': 1, 'holderStart': 't'}, **k)
    got = caller_sessions([row('a', 10, callerSession='S1'), row('b', 20, transcript=f'C:/p/D--x/{u}/subagents/agent-1.jsonl'),
                           row('c', 21), row('d', 22, holderPid=2), row('e', 11, holderStart='t2'), row('f', 15),
                           row('g', 30, holderPid=3, callerSession='X', transcript=f'C:/p/D--x/{u}.jsonl'), dict(row('h', 31, holderPid=3), joined='2026-12-15T09:31:00Z')])
    assert got == {'a': 'S1', 'b': u, 'c': u, 'g': u}   # stamped; transcript folder first; a cut join line: its holder's peer within 30 min
