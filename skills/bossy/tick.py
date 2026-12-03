"""tick.py: the OS timer's one command (owner 2026-12-03, kit-tick): no Claude Code process and no live run -> the dashboard
server stops and the tick exits in about a second without loading bossy; else the server is started when its port is dead and
`bossy.ps1 heartbeat tick` runs unchanged (paused skip, step-aside, supervise -AutoFix -Brief).

  python -X utf8 skills/bossy/tick.py           # the scheduled task (bossy.ps1 heartbeat install points at it)
  python -X utf8 skills/bossy/tick.py --plan    # what this tick would do (JSON), nothing run

Inputs: idle.beatMinutes, board.rowHours, supervise.osTimerLimitMinutes; KIT_TICK_CLAUDE=0|1 (tests: the process check's answer).
Outputs: the heartbeat tick's line; idle: <state>/programs/os-timer.json lastTick + result.
Exit codes: 0 ok · 1 the heartbeat tick failed or timed out · 2 usage error.
Sections: L20 state · L43 live · L111 tick
"""
import datetime, json, os, shutil, subprocess, sys, time
import os.path as osp

sys.path.insert(0, osp.dirname(osp.abspath(__file__)))
import kitbag as kb   # paths, params, the serve plugin; bossy.ps1 loads only when the kit is live


# ---- state: small JSON files
def read_json(p, default=None):
    try:
        with open(p, encoding='utf-8') as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else default
    except (OSError, ValueError):
        return default


def ts(s):
    """A stored stamp (ISO, Z or offset) -> epoch seconds; 0 when unreadable."""
    try:
        d = datetime.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
        return (d if d.tzinfo else d.astimezone()).timestamp()
    except ValueError:
        return 0.0


def param(key):
    return float(kb.kit_param(key) or 0)


# ---- live: a Claude Code process, a live session row, board agent, open run or running deploy watch
def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    try:
        import psutil
        return psutil.pid_exists(pid)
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


def claude_running():
    forced = os.environ.get('KIT_TICK_CLAUDE')
    if forced in ('0', '1'):
        return forced == '1'
    try:
        import psutil
        return any((p.info['name'] or '').lower() in ('claude', 'claude.exe') for p in psutil.process_iter(['name']))
    except ImportError:
        pass
    cmd = ['tasklist', '/FI', 'IMAGENAME eq claude.exe', '/NH'] if os.name == 'nt' else ['pgrep', '-x', 'claude']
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
    if any(pid_alive(r.get('holderPid')) for r in json_rows('live-sessions')):
        return 'a live session'   # a Claude Code under another process name (node)
    bm, rh = 60 * param('idle.beatMinutes'), 3600 * param('board.rowHours')
    if any(r.get('paused') or (r.get('status') not in ('left', 'crashed') and (pid_alive(r.get('holderPid') or r.get('pid')) or now - ts(r.get('beat')) < bm)) for r in json_rows('board')):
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
def plan(now):
    why = live_reason(now)
    return {'live': bool(why), 'why': why or 'no Claude Code, no live run', 'calls': [['heartbeat', 'tick']] if why else []}


def tick():
    now, serve = time.time(), kb.plugin('serve')
    try:
        p = plan(now)
    except Exception as e:   # a failed check never stops the kit
        p = {'live': True, 'why': f'check failed: {e}', 'calls': [['heartbeat', 'tick']]}
    if not p['live']:
        stopped = serve.stop()   # nobody to show it to (owner 2026-12-03)
        sf = osp.join(kb.kit_path('programs', create=True), 'os-timer.json')
        st = read_json(sf, {}) or {}
        st.update(lastTick=kb.kit_stamp(), result=f"idle: {p['why']}{'; dashboard server stopped' if stopped else ''}")
        with open(sf + '.tmp', 'w', encoding='utf-8') as fh:
            json.dump(st, fh, indent=1)
        os.replace(sf + '.tmp', sf)
        return st['result'], 0
    if not serve.server_url():
        serve.start(wait=False)
    sec = max(60, int(60 * (param('supervise.osTimerLimitMinutes') or 10) - 10))   # inside the task's limit; the tick's own child ends at limit - 30 s
    cmd = [shutil.which('pwsh') or 'pwsh', '-NoProfile', '-NonInteractive', '-File', osp.join(kb.KIT_DIR, 'skills', 'bossy', 'bossy.ps1'), 'heartbeat', 'tick']
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=sec, creationflags=0x08000000 if os.name == 'nt' else 0)
    except subprocess.TimeoutExpired:
        return f'timed out after {sec} s: bossy.ps1 heartbeat tick', 1
    return ([x for x in r.stdout.splitlines() if x.strip()] or [f'exit {r.returncode}'])[-1], 1 if r.returncode else 0


# ---- main
def main(argv):
    if argv == ['--plan']:
        print(json.dumps(plan(time.time())))
        return 0
    if argv:
        print(__doc__.split('\n\n')[1], file=sys.stderr)
        return 2
    res, code = tick()
    print(res)
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
