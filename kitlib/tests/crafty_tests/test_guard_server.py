"""kitlib/crafty/guard_server.py: one request answered in the caller's env, stop ends it, any loaded kit module's edit ends it, an
unloadable guard exits 1 + marks; an endless or memory-eating call ends it and no caller is let through.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-server. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib, json, os, sys, threading, time
import os.path as osp

import pytest

from helpers import kit_import_path

kit_import_path('crafty')
import guard_server  # noqa: E402


def test_guard_server_answers_and_stops(kit_env, monkeypatch):
    from multiprocessing.connection import Client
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
    c.send_bytes(json.dumps({'env': {'KIT_AGENT': 'a1'}, 'input': json.dumps({'tool': 'Bash'})}).encode())
    assert json.loads(c.recv_bytes()) == {'code': 0, 'out': 'a1|Bash'}
    assert os.environ.get('KIT_AGENT') != 'a1'   # the caller's env is put back after the call
    c.close()
    c = Client(addr)
    c.send_bytes(b'{"stop":true}')
    assert c.recv_bytes() == b'{"reload":true}'
    t.join(5)
    assert rc == [0]


def test_guard_client_wire_errors(monkeypatch):   # each connect failure maps to its fallback code (KA8-01t: ERROR was uncovered)
    import multiprocessing.connection as mc
    import guard_client
    for exc, err in ((FileNotFoundError, 'ENOENT'), (OSError, 'BUSY'), (ValueError, 'ERROR')):
        monkeypatch.setattr(mc, 'Client', lambda a, e=exc: (_ for _ in ()).throw(e()))
        res = {}
        guard_client._talk(res)
        assert res == {'err': err}, exc
    monkeypatch.setattr(sys, 'pycache_prefix', 'D:/k/pyc')   # server and plain guard share the hook's bytecode folder
    c = guard_client._guard_cmd(True)
    assert c[1:5] == ['-X', 'utf8', '-X', 'pycache_prefix=D:/k/pyc'] and c[5].endswith('guard_server.py')
    monkeypatch.setattr(sys, 'pycache_prefix', None)
    assert guard_client._guard_cmd(False)[1:] == ['-X', 'utf8', osp.join(guard_client.HERE, 'crafty.py'), 'guard']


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


def test_guard_server_unloadable_marks(kit_env, monkeypatch):
    monkeypatch.setattr(guard_server, '_guard', lambda: None)
    assert guard_server.main(['-Pipe', 'kit-test-noload']) == 1
    from _kit.paths import kit_path
    assert osp.isfile(osp.join(kit_path('cache'), 'kit-test-noload.noload'))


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
