"""guard_server.py: the warm PreToolUse guard (K48): one long-lived Python keeps crafty's guard imported
and answers guard_client.py over a local pipe (Windows named pipe, else a Unix socket under the runtime cache), so a
tool call costs no interpreter start + kit import. The client starts it when absent and runs the plain guard for that call;
any kit code or settings change, guard.serverIdleMinutes (default 30) idle, a failed request, a call past LIMIT_S or memory past LIMIT_MB ends it
(the next call restarts it; a caller still waiting gets the plain guard's answer).
  python -X utf8 <kit>/kitlib/crafty/guard_server.py -Pipe <name>   (the client starts it: never by hand)
Wire: multiprocessing.connection (send_bytes / recv_bytes), one UTF-8 JSON message each way:
  {"env":{...},"input":"<hook stdin>"} -> {"code":0,"out":"..."} | {"reload":true}; {"stop":true} -> {"reload":true}, ends.
address(name): the client's address for a pipe name (import this module, or the same rule).
Exit codes: 0 ended (idle, kit changed, failed request, stop) · 1 the pipe is taken (another server runs), the guard did not load, or a
limit was passed.

Sections: L26-31 address · L34-54 _changed · L57-64 _guard · L67-69 noload_ms · L72-77 _noload_mark · L80-102 _call ·
  L105-112 used_mb · L115-122 _slow_rule · L125-206 main"""
import contextlib, faulthandler, io, json, os, re, sys, threading, time
import os.path as osp

SKILLS = osp.dirname(osp.dirname(osp.abspath(__file__)))
LIMIT_S = 30   # one call: settings.json's hook timeout, no caller waits longer
FIRST_BYTE_S = 2   # a caller that connected and sends nothing: dropped, its plain path answers
LIMIT_MB = 500   # a guard process, warm or cold: about 40 in use; a poll (a burst can pass it; a call that holds the GIL here: LIMIT_S; no psutil: no limit)
if __name__ == '__main__':   # an importer's sys.path stays whole (a test's kitlib/crafty entry)
    sys.path[0] = SKILLS   # replace the script dir: skills/crafty first would load crafty.py as package `crafty`


def address(name):
    """The listener address of a pipe name: \\\\.\\pipe\\<name> on Windows, <runtime>/<cache>/<name>.sock elsewhere."""
    if os.name == 'nt':
        return rf'\\.\pipe\{name}'
    from _kit.paths import kit_path
    return osp.join(kit_path('cache', create=True), f'{name}.sock')


def _changed(seen):
    """True: a file the answer depends on (crafty + _kit .py / .json, every loaded kit module, the settings files) changed, came or went since
    seen first (seen: path -> mtime; a module loaded later joins at its first sight): a change ends the server (no stale code or setting)."""
    try:
        from _kit.config import layer_files
        layers = layer_files()
    except Exception:   # _kit does not load: _guard finds it too, and main leaves the .noload mark
        layers = []
    if seen.setdefault('layers', layers) != layers:   # a worktree got or lost its own settings file: other paths count now
        return True
    fs = [osp.join(root, n) for d in ('crafty', '_kit') for root, _, names in os.walk(osp.join(SKILLS, d)) for n in names if n.endswith(('.py', '.json'))]
    fs += [f for m in list(sys.modules.values()) if (f := getattr(m, '__file__', None) or '').startswith(SKILLS + os.sep)]   # bossy guard rules too
    fs += layers
    for f in dict.fromkeys(fs):
        try:
            t = os.stat(f).st_mtime_ns
        except OSError:
            t = None
        if seen.setdefault(f, t) != t:
            return True
    return False


def _guard():
    """crafty.py's guard verb, or None (not loadable)."""
    try:
        from _kit import cli
        import crafty.crafty as entry   # noqa: F401 (kitlib/crafty/crafty.py)
        return cli, cli.resolve(entry.VERBS['guard'])
    except Exception:
        return None


def noload_ms():
    """crafty.py + _kit/cli.py mtimes (ms): the .noload mark's content (guard_client.noload compares them)."""
    return [int(os.stat(osp.join(SKILLS, *p)).st_mtime * 1000) for p in (('crafty', 'crafty.py'), ('_kit', 'cli.py'))]


def _noload_mark(name):
    """<cache>/<name>.noload = noload_ms(): the client starts no server per call until either file changes."""
    with contextlib.suppress(Exception):
        from _kit.paths import kit_path
        with open(osp.join(kit_path('cache', create=True), f'{name}.noload'), 'w', encoding='utf-8', newline='') as fh:
            fh.write(','.join(str(x) for x in noload_ms()))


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


def used_mb(pid=None):
    """The process's (none: this one's) own memory; 0: not known (gone, no psutil)."""
    try:
        import psutil
        m = psutil.Process(pid).memory_info()
        return getattr(m, 'private', m.rss) >> 20
    except Exception:
        return 0


def _slow_rule(path):
    """Log what the last server hung on (its stack at LIMIT_S): the kit's own frames, innermost first."""
    with contextlib.suppress(Exception):   # a log line never keeps the server from starting
        with open(path, encoding='utf-8', errors='replace') as f:
            at = [(osp.basename(p), n, fn) for p, n, fn in re.findall(r'File "([^"]+)", line (\d+) in (\S+)', f.read()) if fn != 'watchdog' and osp.normcase(p).startswith(osp.normcase(SKILLS))]
        if at:
            from crafty import guard_client   # kitlib is on the path of a started server, kitlib/crafty is not
            guard_client.log_line({'event': 'slow-rule', 'why': ' < '.join(f'{p}:{n} {fn}' for p, n, fn in at[:4])})


def main(argv):
    from multiprocessing.connection import Listener
    name = argv[argv.index('-Pipe') + 1] if '-Pipe' in argv and argv.index('-Pipe') + 1 < len(argv) else ''
    if not name or '--help' in argv:
        print('usage: guard_server.py -Pipe <name> (guard_client.py names it)')
        return 1 if not name else 0
    seen = {}
    _changed(seen)   # before the import: an edit while it loads still ends the server
    g = _guard()
    _changed(seen)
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

    me = threading.current_thread()

    def watchdog():
        while time.monotonic() - last[0] < idle * 60:
            time.sleep(1)   # param-ok: local poll step
            if not me.is_alive():   # main() returned in a process that lives on (a test)
                return
            if used_mb() > LIMIT_MB:
                os._exit(1)
        os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()
    _slow_rule(slow := osp.join(kit_path('cache'), f'{name}.slow'))
    try:
        quiet = open(slow, 'w')   # noqa: SIM115 - as long as the process
    except OSError:
        quiet = open(os.devnull, 'w')   # noqa: SIM115
    while True:
        try:
            conn = srv.accept()
        except OSError:
            continue
        last[0] = time.monotonic()
        try:
            if not conn.poll(FIRST_BYTE_S):
                continue
            raw = conn.recv_bytes().decode('utf-8')
            stale = _changed(seen) or raw.strip() == '{"stop":true}'   # stop: tests, kitty
            if stale or not raw.strip():
                conn.send_bytes(b'{"reload":true}')
                if stale:
                    return 0
                continue
            faulthandler.dump_traceback_later(LIMIT_S, exit=True, file=quiet)   # a C thread: one endless regex holds the GIL, no Python thread runs
            try:
                code, out = _call(cli, fn, json.loads(raw))
            finally:
                faulthandler.cancel_dump_traceback_later()
            conn.send_bytes(b'{"reload":true}' if code < 0 else json.dumps({'code': code, 'out': out}, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))
            if code < 0 or _changed(seen):   # seeds the modules this call loaded; an edit since ends the server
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
