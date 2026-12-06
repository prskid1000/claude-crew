"""tick.py: the OS timer's one command (owner 2026-12-03, kit-tick): no Claude Code process and no live run -> the dashboard
server stops and the tick exits in about a second; else the server is started when its port is dead and the sweep runs in this
process (bossy.lib.supervise.tick_sweep: paused skip, step-aside, the essential tier every tick, the heavy tier every
supervise.fullSweepMinutes; due ACT lines -> the wake file). No child process.

  python -X utf8 kitlib/bossy/tick.py                     # the scheduled task (bossy heartbeat install points at it)
  python -X utf8 kitlib/bossy/tick.py --plan              # what this tick would do (JSON), nothing run
  python -X utf8 kitlib/bossy/tick.py --wait [--since N] [--max-seconds S]   # the session's waiter: exits with the due ACT lines

Inputs: idle.beatMinutes, board.rowHours, supervise.fullSweepMinutes; KIT_TICK_CLAUDE=0|1 (tests: the process check's answer).
Outputs: the sweep's last line; idle: <state>/programs/os-timer.json lastTick + result; --wait: the ACT lines + 'WAKE seq <n>: ...'.
Exit codes: 0 ok · 1 the sweep failed · 2 usage error.
Sections: L27 state · L46 live · L125 tick
"""
import json, os, subprocess, sys, time
import os.path as osp

HERE = osp.dirname(osp.abspath(__file__))
sys.path[:] = [p for p in sys.path if osp.normcase(osp.abspath(p or '.')) != osp.normcase(HERE)]   # bossy/ first would make 'bossy' its bossy.py
sys.path.insert(0, osp.dirname(HERE))   # skills/: _kit + bossy.lib (the in-process sweep)
import bossy.lib   # noqa: E402  the namespace package, bound before kitbag's folder joins the path
sys.path.append(HERE)
import kitbag as kb   # noqa: E402  paths, params, the serve plugin
from _kit.clock import epoch as ts   # noqa: E402


# ---- state: small JSON files
def read_json(p, default=None):
    """Read UTF-8 JSON file p, returning default on missing or corrupt file."""
    try:
        with open(p, encoding='utf-8') as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else default
    except (OSError, ValueError):
        return default


def param(key):
    """Read raw param value from params registry/state safely without raising."""
    try:
        return float(kb.kit_param(key) or 0)
    except (KeyError, ValueError, TypeError):   # a key not in params.registry.json yet: the caller's default
        return 0.0


# ---- live: a Claude Code process, a live session row, board agent, open run or running deploy watch
def pid_alive(pid, start=None):
    """The pid runs and, given its stored start (holderStart), started within 2 s of it: a reused PID is not the holder."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    try:
        import psutil
        try:
            p = psutil.Process(pid)
            return not start or abs(p.create_time() - ts(start)) < 2
        except psutil.Error:
            return False
    except ImportError:
        pass
    if os.name == 'nt':
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        code = ctypes.c_ulong()
        ok = bool(h) and k32.GetExitCodeProcess(h, ctypes.byref(code))
        if h:
            k32.CloseHandle(h)
        return bool(ok) and code.value == 259   # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def holder_alive(r):
    """A board row's process: holderPid + holderStart, else pid + pidStart (rows from before holders)."""
    return pid_alive(r['holderPid'], r.get('holderStart')) if r.get('holderPid') else pid_alive(r.get('pid'), r.get('pidStart'))


def claude_running():
    """Return True if any Claude CLI process is currently running (KIT_TICK_CLAUDE overrides in tests)."""
    forced = os.environ.get('KIT_TICK_CLAUDE')
    if forced in ('0', '1'):
        return forced == '1'
    try:
        import psutil
        return any((n := (p.info['name'] or '').lower()) == 'claude' or n.startswith('claude.exe') for p in psutil.process_iter(['name']))  # self-update renames to claude.exe.old.*
    except ImportError:
        pass
    cmd = ['tasklist', '/FI', 'IMAGENAME eq claude.exe*', '/NH'] if os.name == 'nt' else ['pgrep', '-x', 'claude']
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return 'claude.exe' in r.stdout.lower() if os.name == 'nt' else r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return True   # cannot tell: tick (never stop the kit on a failed check)


def json_rows(name):
    d = kb.kit_path(name)
    return [r for f in (sorted(os.listdir(d)) if osp.isdir(d) else []) if f.endswith('.json') for r in [read_json(osp.join(d, f))] if r]


def live_reason(now):
    """Why the kit is live ('' = idle): the process check, then session rows, the board, open runs and deploy watches."""
    if claude_running():
        return 'Claude Code running'
    if any(pid_alive(r.get('holderPid'), r.get('holderStart')) for r in json_rows('live-sessions')):
        return 'a live session'   # a Claude Code under another process name (node)
    bm, rh = 60 * param('idle.beatMinutes'), 3600 * param('board.rowHours')
    if any(r.get('paused') or (r.get('status') not in ('left', 'crashed') and (holder_alive(r) or now - ts(r.get('beat')) < bm)) for r in json_rows('board')):
        return 'a live board agent'
    if any(not r.get('completed') and (r.get('paused') or now - ts(r.get('at')) < rh) for r in json_rows('launches')):
        return 'an open run'
    dd = kb.kit_path('deploys')
    for f in (os.listdir(dd) if osp.isdir(dd) else []):
        p = osp.join(dd, f)
        if f.startswith('schedule-') and now - osp.getmtime(p) < rh and any(isinstance(i, dict) and i.get('status') == 'running' for i in ((read_json(p, {}) or {}).get('items') or [])):
            return 'a deploy watch'
    return ''


# ---- tick: the scheduled task's run
def tiers_due(now):
    from bossy.lib import supervise_tick as tk
    st = read_json(kb.kit_path('supervise-state'), {}) or {}
    return list(tk.due_tiers(st, now, param('supervise.fullSweepMinutes') or 20))


def plan(now):
    why = live_reason(now)
    return {'live': bool(why), 'why': why or 'no Claude Code, no live run', 'calls': [['sweep', *tiers_due(now)]] if why else []}


def write_result(result):
    """Write os-timer last tick result JSON to programs state."""
    sf = osp.join(kb.kit_path('programs', create=True), 'os-timer.json')
    st = read_json(sf, {}) or {}
    st.update(lastTick=kb.kit_stamp(), result=result)
    with open(sf + '.tmp', 'w', encoding='utf-8') as fh:
        json.dump(st, fh, indent=1)
    os.replace(sf + '.tmp', sf)


def tick():
    """Execute one scheduled OS-timer tick (supervise check and idle dashboard stop)."""
    now, serve = time.time(), kb.plugin('serve')
    try:
        p = plan(now)
    except Exception as e:   # a failed check never stops the kit
        p = {'live': True, 'why': f'check failed: {e}', 'calls': [['sweep']]}
    if not p['live']:
        stopped = serve.stop()   # nobody to show it to (owner 2026-12-03)
        res = f"idle: {p['why']}{'; dashboard server stopped' if stopped else ''}"
        write_result(res)
        return res, 0
    if not serve.server_url():
        serve.start(wait=False)
    try:   # in-process (owner 2026-12-04): one python start per tick, both tiers in it when both are due
        from bossy.lib import supervise
        res, code = supervise.tick_sweep(now)
    except Exception as e:
        res, code = f'exit 1: sweep failed: {type(e).__name__}: {e}', 1
    write_result(res)
    return res, code


# ---- main
def main(argv):
    """CLI entrypoint for `tick.py` (--plan prints schedule plan; default runs one tick)."""
    if argv == ['--plan']:
        print(json.dumps(plan(time.time())))
        return 0
    if argv[:1] == ['--wait']:
        opts = dict(zip(argv[1::2], argv[2::2]))
        if len(argv) % 2 == 0 or set(opts) - {'--since', '--max-seconds'}:
            print(__doc__.split('\n\n')[1], file=sys.stderr)
            return 2
        from bossy.lib import supervise_tick as tk
        return tk.wait(since=opts.get('--since'), max_seconds=float(opts.get('--max-seconds') or 12 * 3600))
    if argv:
        print(__doc__.split('\n\n')[1], file=sys.stderr)
        return 2
    res, code = tick()
    print(res)
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
