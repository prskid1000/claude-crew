"""guard_server.py: the warm PreToolUse guard (K48): one long-lived Python keeps crafty's guard imported
and answers guard_client.py over a local pipe (Windows named pipe, else a Unix socket under the runtime cache), so a
tool call costs no interpreter start + kit import. The client starts it when absent and runs the plain guard for that call;
any kit code change, guard.serverIdleMinutes (default 30) idle or a failed request ends it (the next call restarts it).
  python -X utf8 <kit>/kitlib/crafty/guard_server.py -Pipe <name>   (the client starts it: never by hand)
Wire: multiprocessing.connection (send_bytes / recv_bytes), one UTF-8 JSON message each way:
  {"env":{...},"input":"<hook stdin>"} -> {"code":0,"out":"..."} | {"reload":true}; {"stop":true} -> {"reload":true}, ends.
address(name): the client's address for a pipe name (import this module, or the same rule).
Exit codes: 0 ended (idle, kit changed, failed request, stop) · 1 the pipe is taken (another server runs) or the guard did not load.

Sections: L19-24 address · L27-33 _stamp · L36-43 _guard · L46-52 _noload_mark · L55-77 _call · L80-142 main"""
import contextlib, io, json, os, sys, threading, time
import os.path as osp

SKILLS = osp.dirname(osp.dirname(osp.abspath(__file__)))
sys.path[0] = SKILLS   # replace the script dir: skills/crafty first would load crafty.py as package `crafty`


def address(name):
    """The listener address of a pipe name: \\\\.\\pipe\\<name> on Windows, <runtime>/<cache>/<name>.sock elsewhere."""
    if os.name == 'nt':
        return rf'\\.\pipe\{name}'
    from _kit.paths import kit_path
    return osp.join(kit_path('cache', create=True), f'{name}.sock')


def _stamp():
    """The code the answer depends on (crafty + _kit .py / .json): a change ends the server (no stale code)."""
    out = []
    for d in (osp.join(SKILLS, 'crafty'), osp.join(SKILLS, '_kit')):
        for root, _, names in os.walk(d):
            out += [f'{n}|{os.stat(osp.join(root, n)).st_mtime_ns}' for n in names if n.endswith(('.py', '.json'))]
    return ';'.join(sorted(out))


def _guard():
    """crafty.py's guard verb, or None (not loadable)."""
    try:
        from _kit import cli
        import crafty.crafty as entry   # noqa: F401 (kitlib/crafty/crafty.py)
        return cli, cli.resolve(entry.VERBS['guard'])
    except Exception:
        return None


def _noload_mark(name):
    """<cache>/<name>.noload = crafty.py + _kit/cli.py mtimes (ms): the client starts no server per call until either changes."""
    with contextlib.suppress(Exception):
        from _kit.paths import kit_path
        ms = [str(int(os.stat(osp.join(SKILLS, *p)).st_mtime * 1000)) for p in (('crafty', 'crafty.py'), ('_kit', 'cli.py'))]
        with open(osp.join(kit_path('cache', create=True), f'{name}.noload'), 'w', encoding='utf-8', newline='') as fh:
            fh.write(','.join(ms))


def _call(cli, fn, req):
    """One guard call in the caller's environment and cwd -> (code, out); code -1 = failed (reload)."""
    env0, cwd0 = dict(os.environ), os.getcwd()
    vars_ = dict(req.get('env') or {})
    for n in [n for n in env0 if (n.startswith(('CLAUDE_', 'KIT_')) or n == 'ANTHROPIC_BASE_URL') and n not in vars_]:
        os.environ.pop(n, None)
    os.environ.update({k: str(v) for k, v in vars_.items()})
    buf = io.StringIO()
    try:
        cwd = ''
        with contextlib.suppress(Exception):
            cwd = str(json.loads(req.get('input') or '{}').get('cwd') or '')
        if cwd and osp.isdir(cwd):
            os.chdir(cwd)
        with contextlib.redirect_stdout(buf):
            code = cli.run_verb('crafty.py', 'guard', fn, ['-Json', str(req.get('input') or '')])
        return code, buf.getvalue().rstrip('\n')
    except BaseException:
        return -1, ''
    finally:
        os.chdir(cwd0)
        os.environ.clear()
        os.environ.update(env0)


def main(argv):
    from multiprocessing.connection import Listener
    name = argv[argv.index('-Pipe') + 1] if '-Pipe' in argv and argv.index('-Pipe') + 1 < len(argv) else ''
    if not name or '--help' in argv:
        print('usage: guard_server.py -Pipe <name> (guard_client.py names it)')
        return 1 if not name else 0
    s0 = _stamp()
    g = _guard()
    from _kit.paths import kit_path
    mk = osp.join(kit_path('cache'), f'{name}.noload')
    if not g:   # a half-loaded guard would answer every call with an empty allow: the client's plain path decides
        _noload_mark(name)
        return 1
    with contextlib.suppress(OSError):
        os.remove(mk)
    cli, fn = g
    from _kit.params import param
    idle = float(param('guard.serverIdleMinutes', 30) or 0)
    idle = idle if idle > 0 else 30   # an unread key never makes a 0 min server (a restart per call)
    addr = address(name)
    if os.name != 'nt' and osp.exists(addr):
        from multiprocessing.connection import Client
        try:
            Client(addr).close()
            return 1   # another server answers
        except OSError:
            os.remove(addr)   # a dead server's socket
    try:
        srv = Listener(addr)   # Windows: the first pipe instance only (another server holds the name -> error)
    except OSError:
        return 1
    last = [time.monotonic()]

    def watchdog():
        while time.monotonic() - last[0] < idle * 60:
            time.sleep(5)   # param-ok: local poll step
        os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()
    while True:
        try:
            conn = srv.accept()
        except OSError:
            continue
        last[0] = time.monotonic()
        try:
            raw = conn.recv_bytes().decode('utf-8')
            stale = _stamp() != s0 or raw.strip() == '{"stop":true}'   # stop: tests, kitty
            if stale or not raw.strip():
                conn.send_bytes(b'{"reload":true}')
                if stale:
                    return 0
                continue
            code, out = _call(cli, fn, json.loads(raw))
            conn.send_bytes(b'{"reload":true}' if code < 0 else json.dumps({'code': code, 'out': out}, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))
            if code < 0:
                return 0
        except (EOFError, OSError):   # a queued caller that gave up (its plain path answered): serve the next one
            continue
        except Exception:
            return 0
        finally:
            with contextlib.suppress(Exception):
                conn.close()


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
