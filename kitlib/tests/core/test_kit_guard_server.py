"""kitlib/crafty/guard_server.py: one request answered in the caller's env, stop ends it, an unloadable guard exits 1 + marks.
Usage: python -X utf8 -m pytest kitlib/tests/core/test_kit_guard_server.py (through crafty.py gate). Exit codes: 0 pass · 1 a test failed."""
import json, os, sys, threading, time
import os.path as osp

sys.path.insert(0, osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib', 'crafty'))
import guard_server   # noqa: E402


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


def test_guard_server_unloadable_marks(kit_env, monkeypatch):
    monkeypatch.setattr(guard_server, '_guard', lambda: None)
    assert guard_server.main(['-Pipe', 'kit-test-noload']) == 1
    from _kit.paths import kit_path
    assert osp.isfile(osp.join(kit_path('cache'), 'kit-test-noload.noload'))
