"""kitlib/crafty/guard_server.py: one request answered in the caller's env, stop ends it, any loaded kit module's edit ends it, an
unloadable guard exits 1 + marks; an endless or memory-eating call ends it and no caller is let through; a rule that crashes blocks the call.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-server. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib, json, os, subprocess, sys, threading, time
import os.path as osp

import pytest

from helpers import kit_import_path

kit_import_path('crafty')
import guard_server  # noqa: E402


def test_guard_server_answers_and_stops(kit_env, monkeypatch):
    from multiprocessing.connection import Client
    import guard_client
    from _kit import cli

    def guard(*, json_=''):
        return f"{os.environ.get('KIT_AGENT', '')}|{json.loads(json_)['tool']}"
    monkeypatch.setattr(guard_server, '_guard', lambda: (cli, cli.aliases(json_=['json'])(guard)))
    name = f'kit-test-gs-{os.getpid()}'
    rc = []
    t = threading.Thread(target=lambda: rc.append(guard_server.main(['-Pipe', name])), daemon=True)
    t.start()
    addr = guard_server.address(name)
    for _ in range(50):
        try:
            c = Client(addr)
            break
        except OSError:
            time.sleep(0.1)
    c.close()
    monkeypatch.setattr(guard_client, 'NAME', name)   # the client's own pipe calls, an answer longer than one read too
    for tool in ('Bash', 'x' * 200000):
        assert json.loads(guard_client._exchange(json.dumps({'env': {'KIT_AGENT': 'a1'}, 'input': json.dumps({'tool': tool})}).encode())) == {'code': 0, 'out': f'a1|{tool}'}
    assert os.environ.get('KIT_AGENT') != 'a1'   # the caller's env is put back after the call
    c = Client(addr)
    c.send_bytes(b'{"stop":true}')
    assert c.recv_bytes() == b'{"reload":true}'
    t.join(5)
    assert rc == [0]


def test_guard_client_wire_errors(monkeypatch):   # each connect failure maps to its fallback code (KA8-01t: ERROR was uncovered)
    import guard_client
    for exc, err in ((FileNotFoundError, 'ENOENT'), (OSError, 'BUSY'), (BrokenPipeError, 'CLOSED'), (ValueError, 'ERROR')):
        monkeypatch.setattr(guard_client, '_exchange', lambda a, e=exc: (_ for _ in ()).throw(e()))
        res = {}
        guard_client._talk(res)
        assert res == {'err': err}, exc
    monkeypatch.setattr(sys, 'pycache_prefix', 'D:/k/pyc')   # server and plain guard share the hook's bytecode folder
    c = guard_client._guard_cmd(True)
    assert c[1:5] == ['-X', 'utf8', '-X', 'pycache_prefix=D:/k/pyc'] and c[5].endswith('guard_server.py')
    monkeypatch.setattr(sys, 'pycache_prefix', None)
    assert guard_client._guard_cmd(False)[1:] == ['-X', 'utf8', osp.join(guard_client.HERE, 'crafty.py'), 'guard']


@pytest.mark.skipif(os.name != 'nt', reason='never here: a Windows pipe')
def test_client_queues_while_every_pipe_is_busy(monkeypatch):
    """_exchange: a wait that times out asks again instead of giving the call up."""
    import _winapi as w
    import guard_client as gc
    calls = []

    def fail(name, code):
        calls.append(name)
        if len(calls) < 5:
            raise OSError(0, name, None, code)
        return 7
    for k, v in {'CreateFile': lambda *a: fail('create', w.ERROR_PIPE_BUSY), 'WaitNamedPipe': lambda *a: fail('wait', w.ERROR_SEM_TIMEOUT), 'SetNamedPipeHandleState': lambda *a: None,
                 'WriteFile': lambda *a: None, 'ReadFile': lambda *a: (b'ok', 0), 'CloseHandle': lambda *a: None}.items():
        monkeypatch.setattr(w, k, v)
    assert gc._exchange(b'x') == b'ok' and calls == ['create', 'wait', 'create', 'wait', 'create']


def test_git_answers_last_one_hook_call(monkeypatch):
    """guard._git keeps an answer for one hook call: the warm server never judges on the last call's git state; a timed-out one is asked again."""
    from types import SimpleNamespace as NS
    from crafty.lib import guard as g
    asked, seen = [], []
    monkeypatch.setattr(g, 'proc', NS(which=lambda n: 'git', run_exe=lambda exe, args, timeout: asked.append(args) or NS(code=0, out=str(len(asked)), err='', timed_out=args[0] == 'slow')))

    class Two:
        def __init__(self, *a):
            pass

        def run(self):
            seen.append([g._git(x).out for x in ('head', 'head', 'slow', 'slow')])
            raise g._Done('')
    monkeypatch.setattr(g, '_Guard', Two)
    for _ in range(2):
        g.guard(json_='{"a":1}')
    assert seen == [['1', '1', '2', '3'], ['4', '4', '5', '6']] and [g._git('head').out for _ in range(2)] == ['7', '8']


def test_guard_server_stamps_loaded_kit_modules(tmp_path, monkeypatch):
    import types
    monkeypatch.setattr(guard_server, 'SKILLS', str(tmp_path))
    rule = tmp_path / 'bossy' / 'lib' / 'rule.py'   # a bossy guard rule module: outside crafty and _kit
    rule.parent.mkdir(parents=True)
    rule.write_text('x = 1\n', encoding='utf-8')
    monkeypatch.setitem(sys.modules, 'kit_test_rule', types.SimpleNamespace(__file__=str(rule)))
    seen = {}
    assert not guard_server._changed(seen) and not guard_server._changed(seen)
    os.utime(rule, ns=(rule.stat().st_atime_ns, rule.stat().st_mtime_ns + 10 ** 9))
    assert guard_server._changed(seen)


def test_a_changed_setting_ends_the_server(tmp_path, monkeypatch):
    """Kit review 2026-12-30: settings live as long as the process, so a warm guard judged by the old ones (holdMerge, protected branches) for up to hours."""
    from _kit import config
    monkeypatch.setattr(guard_server, 'SKILLS', str(tmp_path / 'none'))
    monkeypatch.setattr(config, 'config_file', lambda kit=None: str(tmp_path / 'kit.local.json'))
    monkeypatch.setattr(config, 'org_dir', lambda kit=None: str(tmp_path / 'org'))
    (tmp_path / 'org').mkdir()
    seen = {}
    guard_server._changed(seen)
    for n, f in enumerate(('kit.local.json', 'kit.personal.local.json', 'org/kit.org.json')):
        assert not guard_server._changed(seen)
        (tmp_path / f).write_text('{}')   # a new file, then an edit
        assert guard_server._changed(seen), f
        seen.clear()
        guard_server._changed(seen)
        os.utime(tmp_path / f, (n + 1, n + 1))
        assert guard_server._changed(seen), f
        seen.clear()
        guard_server._changed(seen)
    monkeypatch.setattr(config, 'org_dir', lambda kit=None: str(tmp_path / 'own'))   # a worktree got its own org folder: other files count now
    assert guard_server._changed(seen)

    def broken(kit=None):
        raise SyntaxError('config.py half written')
    monkeypatch.setattr(config, 'layer_files', broken)
    assert not guard_server._changed({})   # main marks a kit that does not load; a crash here started a server on every call


def test_guard_server_unloadable_marks(kit_env, monkeypatch):
    monkeypatch.setattr(guard_server, '_guard', lambda: None)
    assert guard_server.main(['-Pipe', 'kit-test-noload']) == 1
    from _kit.paths import kit_path
    assert osp.isfile(osp.join(kit_path('cache'), 'kit-test-noload.noload'))


@pytest.mark.real
def test_a_rule_that_crashes_blocks_the_call(kit_env, tmp_path):   # 2026-12-31: a rule lost its import in a rebase; what it would have refused must not run
    kitlib = osp.dirname(osp.dirname(osp.abspath(guard_server.__file__)))
    f = tmp_path / 'broken.py'
    f.write_text(f"""import sys
sys.path[:0] = [{kitlib!r}, {osp.join(kitlib, 'crafty')!r}]
if sys.argv[1:] == ['plain']:
    from _kit import cli
    from crafty.lib import guard
    guard._Guard.check_deletes = lambda self: no_such_name
    sys.exit(cli.run_verb('crafty.py', 'guard', guard.guard, ['-Json', sys.stdin.read()]))
import guard_client as c
c._guard_cmd = lambda server: [sys.executable, '-X', 'utf8', __file__, 'plain']
c.guard_log = lambda stream='guard': __file__ + f'.{{stream}}.jsonl'
c.main()
""", encoding='utf-8')
    r = subprocess.run([sys.executable, '-X', 'utf8', str(f)], input=json.dumps({'tool_name': 'Bash', 'cwd': str(tmp_path), 'tool_input': {'command': 'echo hi'}}), capture_output=True, text=True, encoding='utf-8',
                       env={**os.environ, 'KIT_GUARD_WARM': '0'}, timeout=60)   # the warm guard hands a crash to this one
    assert r.returncode == 2 and not r.stdout and 'call blocked' in r.stderr and 'no_such_name' in r.stderr, r


FAKE = r"""
import json, os, re, sys, time
role, name, limit_s = sys.argv[1:4]
def judge(text):
    cmd = json.loads(text)['tool_input']['command']
    if 'loop' in cmd:
        re.fullmatch('(a+)+b', 'a' * 30)   # holds the GIL; longer than any wait here, not for ever
    if 'fill' in cmd:
        kept = 'y' * 300_000_000   # past the limit at once: 200 MB in 1 ms steps took 15-25 s at 100 % CPU
        time.sleep(600)
    return json.dumps({'hookSpecificOutput': {'permissionDecision': 'deny', 'permissionDecisionReason': f'{role} {os.getpid()}'}})
if role == 'plain':
    print(judge(sys.stdin.read()))
elif role == 'server':
    import guard_server as s
    from _kit import cli
    s._guard = lambda: (cli, cli.aliases(json_=['json'])(lambda *, json_='': judge(json_)))
    s.LIMIT_S, s.LIMIT_MB = float(limit_s), 200
    sys.exit(s.main(['-Pipe', name]))
else:
    import guard_client as c, guard_server as s
    s.LIMIT_MB = 200   # the cold guard's
    c.NAME, c._guard_cmd = name, lambda server: [sys.executable, '-X', 'utf8', __file__, 'server' if server else 'plain', name, limit_s]
    c.guard_log = lambda stream='guard': __file__ + f'.{stream}.jsonl'   # a third timeout of one input in the kit's log reads as a crash
    c.main()
"""


@pytest.mark.real
@pytest.mark.parametrize('kind, limit_s', [('loop', 1), ('fill', 600)])   # fill: only the memory limit can end it in time
def test_an_endless_call_ends_the_server_and_every_caller_is_answered(kit_env, tmp_path, kind, limit_s):
    import subprocess
    import psutil
    fake, name = tmp_path / 'fake.py', f'kit-test-end-{kind}-{os.getpid()}'
    fake.write_text(FAKE, encoding='utf-8')
    env = {**os.environ, 'KIT_GUARD_TIMEOUT_MS': '14000' if kind == 'loop' else '40000', 'PYTHONPATH': os.pathsep.join([osp.dirname(guard_server.__file__), guard_server.SKILLS])}
    env.pop('KIT_GUARD_WARM', None)

    def call(cmd):
        p = subprocess.Popen([sys.executable, '-X', 'utf8', str(fake), 'client', name, str(limit_s)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', env=env)
        p.stdin.write(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': cmd}}))
        p.stdin.close()
        return p

    def said(p):
        out, err = p.stdout.read(), p.stderr.read()
        assert p.wait() == 0, err   # 0 with no JSON would let the call through
        return json.loads(out)['hookSpecificOutput']['permissionDecisionReason'].split()

    def warm():
        end = time.monotonic() + 40
        while time.monotonic() < end:
            by, pid = said(call('echo a'))
            if by == 'server':
                return pid
            time.sleep(0.2)
        raise AssertionError('no warm server')
    try:
        first = warm()
        if kind == 'loop':   # a finished call leaves no timer armed
            time.sleep(limit_s + 0.5)
            assert said(call('echo a')) == ['server', first]
        bad = call(f'echo {kind}')
        time.sleep(0.3)
        waiting = [call('echo b') for _ in range(4)]
        assert all(said(p)[0] in ('server', 'plain') for p in waiting)
        assert bad.wait() == 2 and ('timed out' if kind == 'loop' else 'ended past 200 MB') in bad.stderr.read()   # still refused, by the cold guard
        assert warm() != first
    finally:   # the server is detached: one that outlives its limit ends here, by pid
        for p in psutil.process_iter(['cmdline']):
            if name in (p.info['cmdline'] or []):
                with contextlib.suppress(psutil.Error):
                    p.kill()


LATE = r"""
import json, os, sys, time
role, name = sys.argv[1:3]
if role == 'plain':
    time.sleep(60)
import threading
import guard_client as c
c._guard_cmd = lambda server: [sys.executable, '-X', 'utf8', __file__, 'plain', name]
c.param = lambda key: 8000 if key == 'guard.plainMs' else 50
c.guard_log = lambda stream='guard': __file__ + f'.{stream}.jsonl'
def warm(msg):
    time.sleep(7)   # past the start of the cold guard (at 4 s: 12 - 8), before the hook's end
    return json.dumps({'code': 0, 'out': '{"warm":1}'}).encode()
c._exchange = warm
c.main()
"""


@pytest.mark.real
def test_a_late_warm_answer_counts_while_the_cold_guard_runs(tmp_path):
    """The warm guard's answer was thrown away once the cold guard had started, and the call was blocked at the time limit."""
    fake = tmp_path / 'late.py'
    fake.write_text(LATE, encoding='utf-8')
    env = {**os.environ, 'KIT_GUARD_TIMEOUT_MS': '12000', 'PYTHONPATH': os.pathsep.join([osp.dirname(guard_server.__file__), guard_server.SKILLS])}
    env.pop('KIT_GUARD_WARM', None)
    name = f'kit-test-late-{os.getpid()}'
    r = subprocess.run([sys.executable, '-X', 'utf8', str(fake), 'client', name], input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}), capture_output=True, text=True, encoding='utf-8', env=env, timeout=40)
    assert (r.returncode, r.stdout.strip()) == (0, '{"warm":1}'), r.stderr
    import psutil
    assert not [p for p in psutil.process_iter(['cmdline']) if name in (p.info['cmdline'] or [])]   # the cold guard ended with it


def test_a_late_answer_that_cannot_go_out_blocks_the_call(monkeypatch):
    """The late answer's thread holds the lock: what fails there must end the call, or the main thread waits for ever."""
    import types
    import guard_client as c

    def fails(*a):
        raise PermissionError(5, 'denied')
    ends = []
    monkeypatch.setattr(c, 'COLD', [types.SimpleNamespace(kill=fails)])
    monkeypatch.setattr(c, 'warm_answer', lambda res: (0, 'yes', ''))
    monkeypatch.setattr(c.os, '_exit', ends.append)
    monkeypatch.setattr(c, '_exit', lambda *a: ends.append(a))
    done = types.SimpleNamespace(join=lambda: None)
    c._late(done, {}, threading.Lock())
    assert ends[0] == (0, 'yes', '')   # the cold guard would not die: the answer still goes out
    ends[:] = []
    monkeypatch.setattr(c, '_exit', fails)
    with contextlib.suppress(PermissionError):
        c._late(done, {}, threading.Lock())
    assert ends == [2]


def test_a_frozen_client_does_not_hold_the_warm_guard(kit_env, monkeypatch):
    """One caller that connects and sends nothing blocked the one-at-a-time server for every other call."""
    from multiprocessing.connection import Client
    from _kit import cli
    monkeypatch.setattr(guard_server, '_guard', lambda: (cli, cli.aliases(json_=['json'])(lambda *, json_='': 'ok')))
    monkeypatch.setattr(guard_server, 'FIRST_BYTE_S', 0.3, raising=False)
    addr = guard_server.address(name := f'kit-test-frozen-{os.getpid()}')
    t = threading.Thread(target=guard_server.main, args=(['-Pipe', name],), daemon=True)
    t.start()

    def connect():
        for _ in range(100):
            try:
                return Client(addr)
            except OSError:
                time.sleep(0.1)
        raise AssertionError('no server')
    frozen = connect()
    got = []

    def ask():
        c = connect()
        c.send_bytes(json.dumps({'env': {}, 'input': '{}'}).encode())
        got.append(json.loads(c.recv_bytes()))
        c = connect()
        c.send_bytes(b'{"stop":true}')
        c.recv_bytes()
    a = threading.Thread(target=ask, daemon=True)
    a.start()
    a.join(8)
    early = list(got)
    frozen.close()   # an unfixed server goes on here
    t.join(10)
    assert early == [{'code': 0, 'out': 'ok'}] and not t.is_alive()


def test_the_next_server_logs_what_the_last_one_hung_on(tmp_path, monkeypatch):
    from crafty import guard_client
    said = []
    monkeypatch.setattr(guard_client, 'log_line', lambda f, *a: said.append(f))
    f = tmp_path / 'x.slow'
    guard_server._slow_rule(str(f))   # none yet
    f.write_text('', encoding='utf-8')
    guard_server._slow_rule(str(f))   # a server that hung on nothing
    lib = osp.join(osp.dirname(guard_server.__file__), 'lib', 'guard_rules.py')
    f.write_text(f'Timeout (0:00:30)!\nThread 0x1 (most recent call first):\n  File "{guard_server.__file__}", line 164 in watchdog\nThread 0x2 (most recent call first):\n  File "C:\\py\\re.py", line 5 in search\n  File "{lib}", line 41 in merge_rule\n  File "{lib}", line 9 in run\n', encoding='utf-8')
    guard_server._slow_rule(str(f))
    assert said == [{'event': 'slow-rule', 'why': 'guard_rules.py:41 merge_rule < guard_rules.py:9 run'}]


@pytest.mark.real
def test_a_server_process_starts_after_a_hang(tmp_path):
    """A started server has its own path (kitlib/crafty is not on it): what the last one left must not end it."""
    from multiprocessing.connection import Client
    name = f'kit-test-slow-{os.getpid()}'
    (tmp_path / 'cache').mkdir()
    slow = tmp_path / 'cache' / f'{name}.slow'
    with open(slow, 'w', encoding='utf-8') as f:
        f.write(f'  File "{osp.join(osp.dirname(guard_server.__file__), "lib", "guard_rules.py")}", line 41 in merge_rule\n')
    log = tmp_path / 'guard.jsonl'   # else its line goes into this checkout's audit log
    run = f'import runpy, sys; sys.path.insert(0, {guard_server.SKILLS!r}); from crafty import guard_client as c; c.guard_log = lambda s=0: {str(log)!r}; runpy.run_path({guard_server.__file__!r}, run_name="__main__")'
    p = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', run, '-Pipe', name], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={**os.environ, 'CLAUDE_RUNTIME': str(tmp_path)})
    got, end = None, time.time() + 30
    while got is None and p.poll() is None and time.time() < end:
        try:
            with Client(guard_server.address(name)) as c:
                c.send_bytes(b'{"stop":true}')
                got = c.recv_bytes()
        except OSError:
            time.sleep(0.1)
    if got is None:
        p.kill()
    err = p.communicate(timeout=20)[1]
    assert got == b'{"reload":true}' and slow.stat().st_size == 0 and 'guard_rules.py:41 merge_rule' in log.read_text(encoding='utf-8'), err


def test_client_denies_count_repeats(tmp_path, monkeypatch):
    """guard_client.repeat_why (both guards): the 3rd same call leads with STOP; the 5th of one rule in a row alerts the coordinator once, a probe's or one
    sent together with the last never (2026-12-25: 5 calls of one message, then the agent followed the rewrite)."""
    import types
    import guard_client
    clock = [1000.0]
    monkeypatch.setattr(guard_client.time, 'time', lambda: clock[0])

    def sends(agent, *gaps):
        out = []
        for gap in gaps:
            clock[0] += gap
            out.append(guard_client.repeat_why('kit guard: x (rule r1)', 'cmd', 's1', agent, str(tmp_path)))
        return out
    outs = sends('a1', 0, 4, 4, 4, 4, 4)
    assert not outs[1][0].startswith('kit guard STOP') and outs[2][0].startswith('kit guard STOP')
    assert ['rule r1' in x[1] for x in outs] == [False] * 4 + [True, False]
    assert [bool(x[1]) for x in sends('a2', 0, .1, .1, .3, .7)] == [False] * 5 and [bool(x[1]) for x in sends('a2', 2.3, .1)] == [True, False]
    sent = []
    for k, v in {'log_line': lambda *a: None, 'cache_dir': lambda: str(tmp_path), '_exit': lambda *a: None,
                 'kit_proc': lambda: types.SimpleNamespace(spawn_hidden=lambda cmd, **kw: sent.append(cmd))}.items():
        monkeypatch.setattr(guard_client, k, v)
    for i in range(12):   # 6-11: a probe, its transcript is no file
        clock[0] += 4
        monkeypatch.setattr(guard_client, 'HOOK', {'session_id': f's-{i // 6}', 'agent_id': 'a-1', 'transcript_path': [__file__, 'none'][i // 6], 'tool_input': {'command': f'x{i}'}})
        guard_client.deny('kit guard: x (rule r1)')
    assert [c[c.index('-Kind') + 1] for c in sent] == ['rule'] and 'session s-0' in sent[0][-1]


def test_one_text_for_a_list_setting_is_a_list_of_one(monkeypatch):   # its letters read as patterns refused `echo hello` for everybody
    from _kit import config
    from crafty.lib import guard
    for v, want in (('sbt test', ['sbt test']), (['a', None, 'b'], ['a', 'b']), ({'a': 1}, []), (None, [])):
        monkeypatch.setattr(config, 'setting', lambda k, d=None, *a, v=v: d if v is None else v)
        assert guard._texts('guard.heavyPatterns') == want


def test_a_kill_behind_a_name_a_split_or_an_or(monkeypatch, tmp_path):
    from crafty.lib import guard_basetools as gb
    monkeypatch.setattr(gb, 'base_mode', lambda cls: 'on' if cls == 'kill' else 'off')
    bt = lambda c: str(gb.check_base_tools({'raw': c, 'hook': {'tool_name': 'Bash', 'tool_input': {}, 'cwd': str(tmp_path)}}) or '')   # ref-ok: the tool's name
    py = lambda code: f"python - <<'E'\n{code}\nE"
    refused = [py("import os, subprocess, sys\npid = int(sys.argv[1]) or subprocess.Popen(['x']).pid\nos.kill(pid, 9)"), py("import subprocess\nsubprocess.run(['taskkill'] + '/F /IM node.exe'.split())"),   # arch-ok: guard input
               py("import subprocess\nfrom shlex import split\nsubprocess.run(split('pkill node'))"), "node - <<'E'\nconst c = 'pkill'; require('child_process').spawnSync(c, ['node'])\nE", 'docker compose -f a.yml -p b down -v']
    fine = [py('import os\ndef up(p, s):\n    os.kill(p, s)\nup(4242, 0)'), 'docker compose logs -f down -v', 'docker compose exec down ls -v', "node - <<'E'\nconst c = 'git'; require('child_process').spawnSync(c, ['status'])\nE"]
    assert [c for c in refused if 'base-tool kill' not in bt(c)] == [] and [c for c in fine if 'base-tool kill' in bt(c)] == []


def test_temp_root_counts_by_its_real_path_too(monkeypatch, tmp_path):
    """write-place: a temp folder that is a link (macOS /tmp) passes by its real path, as tools name it."""
    from _kit import os_
    from crafty.lib import guard
    (tmp_path / 'real').mkdir()
    os_.dir_link(str(tmp_path / 'link'), str(tmp_path / 'real'))
    monkeypatch.setenv('TEMP', str(tmp_path / 'link'))
    roots = guard._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}, 'cwd': str(tmp_path)}).tmp_roots
    assert {str(tmp_path / 'link'), os.path.realpath(tmp_path / 'real')} <= set(roots)


def test_a_hash_after_an_escaped_space_is_no_comment():
    from crafty.lib import guard, guard_basetools
    two = "echo \\\\ # don't\nrm x"   # an escaped backslash, then a comment
    assert [guard_basetools.split_shell_statements(c, 'Bash') for c in ('echo \\ #a > b; ls', 'echo x #a > b; ls', two)] == [[['echo \\ #a > b'], ['ls']], [['echo x']], [['echo \\\\'], ['rm x']]]
    assert [len(guard.split_command_segments(c, 'Bash')) for c in ('echo \\ #a > b; ls', 'echo x #a > b; ls', two)] == [2, 1, 2]


def test_a_kit_part_is_never_run_as_a_script(tmp_path, kitbag):
    """kitlib/<e>/<x>.py was rewritten to kitlib/<e>/lib/<x>.py, which cannot start: the note names <e>.py; a script that can start still runs."""
    from crafty.lib import guard_scripts as gs
    lib = tmp_path / 'kitlib' / 'crafty' / 'lib'
    lib.mkdir(parents=True)
    (lib.parent / 'crafty.py').write_text('')
    (lib / 'part.py').write_text('from _kit import cli')
    (lib / 'tool.py').write_text("if __name__ == '__main__':\n    pass")
    at = lib.parent.as_posix()

    def sf(raw):
        return str(gs.check_script_faults({'raw': raw, 'rw': raw, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}}) or '')
    for c in (f'python -X utf8 {at}/part.py commit -Dir x', f'python -X utf8 {at}/lib/part.py commit', 'python -X utf8 kitlib/crafty/part.py commit'):
        assert 'crafty/crafty.py --help' in sf(c) and 'lib/part.py runs' not in sf(c), c
    assert 'lib/tool.py runs' in sf(f'python -X utf8 {at}/tool.py') and 'kit-part' not in sf(f'python -X utf8 {at}/lib/tool.py {at}/crafty.py')
    cls = lambda c, e: kitbag.plugin('faults').fault_class(c, e)[0]
    lost = "Traceback (most recent call last):\n  File \"D:/k/kitlib/crafty/lib/wt.py\", line 11, in <module>\n    from _kit import cli\nModuleNotFoundError: No module named '_kit'"
    assert cls("python - <<'E'\nx\nE\npython -X utf8 D:/k/kitlib/crafty/wt.py commit", lost) == 'kit-part'
    denied = 'ec2-user@10.0.0.1: Permission denied (publickey,gssapi-with-mic).'
    assert cls('ssh -o BatchMode=yes ec2-user@10.0.0.1 date', denied) == 'ssh-key' and cls('ssh -i k.pem ec2-user@10.0.0.1 date', denied) == 'exit'   # with a key: a real refusal
    gone = "ModuleNotFoundError: No module named 'service'"
    assert cls('python -X utf8 tests/test_x.py; grep -c def tests/test_x.py', gone) == 'own-module' and cls('python -X utf8 -c "import service"; python x.py', gone) != 'own-module'
    for bad in ("sys.path.insert(0,'.claude/kitlib/envy'); sys.path.insert(0,'.claude/kitlib/envy/lib'); import config", r"sys.path.append(r'D:\k\kitlib\envy\lib'); import config"):
        assert 'rule kit-path' in sf(f"python -X utf8 - <<'E'\nimport sys\n{bad}\nE"), bad
    for ok in ("sys.path[:0] = ['k/kitlib']; sys.path.insert(0, 'k/kitlib/envy/lib')", "sys.path.insert(0, 'k/kitlib')", "sys.path.insert(0, 'k/kitlib/tests')", "print('k/kitlib/envy/lib')",
               "sys.path.insert(0, 'k/kitlib/bossy'); import kitbag", "sys.path.insert(0, 'k/kitlib/pokey/lib'); import browser"):   # both import today
        assert 'kit-path' not in sf(f"python -X utf8 - <<'E'\nimport sys\n{ok}\nE"), ok
    fa = kitbag.plugin('faults')
    half = "ModuleNotFoundError: No module named '_kit'"
    assert [fa.fault_class("python - <<'E' import sys E", half, k)[0] for k in (False, True)] == ['py-import', 'kit-path']   # a crash flag: open again when it comes back
    left = r"FileNotFoundError: [Errno 2] No such file or directory: 'D:\\k\\tmp\\build\\kitlib-tests\\kit-tests-rt-8np5\\.claude\\k"
    assert fa.fault_class('python -X utf8 $f spec show', left)[0] == 'test-copy'
    assert fa.fault_class('python -X utf8 work/agents/a/probe.py', "FileNotFoundError: [Errno 2] No such file or directory: 'C:/T/kit-tests-rt-a/state/a.json'")[0] == 'own-file'   # a running test's own folder
