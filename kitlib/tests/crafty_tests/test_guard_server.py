"""kitlib/crafty/guard_server.py: one request answered in the caller's env, stop ends it, any loaded kit module's edit ends it, an
unloadable guard exits 1 + marks.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-server. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, sys, threading, time
import os.path as osp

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
