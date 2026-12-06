"""os_timer: the OS heartbeat (lib/os_timer.py): python tick.py every supervise.osTimerTickMinutes (idle: exits); live: runs supervise
-AutoFix -Brief once the last sweep (any session) is a beat old, so the page, auto-fixes and flags stay fresh while sessions are busy or closed.
  bossy.py heartbeat install [-Minutes <n>] | uninstall | status | tick   tick = the task's run: skips while paused, steps aside under a beat,
    never a model call; status exits 1 when missing or stale (no tick for 2 intervals)
Inputs: supervise.osTimer (unset: health offers it · true: health keeps it installed · false: off · or a scheduler name).
Outputs: <state>/programs/os-timer.json (installed adapter name minutes at lastTick result); one OS task per kit folder.
Exit codes: 0 ok · 1 install / uninstall / tick failed, status missing or stale · 2 usage.
Sections: L17 adapters · L136 state · L222 verb"""
import contextlib, datetime, hashlib, os, os.path as osp, re, sys, time
from typing import Literal
from xml.sax.saxutils import escape, unescape

from _kit import adapters, config, jsonio, paths, proc
from bossy.lib import util


# ---- adapters: scheduler windows (Task Scheduler XML), cron, launchd, none; verbs install, uninstall, status
def adapter_name():
    """Return configured lowercase supervise.osTimer adapter name."""
    v = str(config.setting('supervise.osTimer', '') or '').strip().lower()
    if v == 'false':
        return 'none'
    if v and v != 'true':
        return v
    return 'windows' if os.name == 'nt' else 'launchd' if sys.platform == 'darwin' else 'cron'


def beat_args(minutes):
    """Compute OS-timer task name and command arguments executing tick.py for this kit folder."""
    py = proc.python_exe()
    tp = osp.join(paths.KITLIB, 'bossy', 'tick.py')
    tick = f'-X utf8 "{tp}"'
    name = 'claude-crew-heartbeat-' + hashlib.sha1(paths.KIT_DIR.lower().encode('utf-8')).hexdigest()[:8]
    return {'name': name, 'minutes': int(max(1, float(minutes or 0))), 'exe': py, 'tick': tick, 'argv': ['-X', 'utf8', tp], 'command': f'"{py}" {tick}',
            'script': tp}


def stale_script(command, script):
    """The OS task runs another tick.py than this kit's (moved in a kit change): True; no command known: False."""
    norm = lambda x: osp.normcase(str(x).replace('/', '\\' if os.name == 'nt' else '/'))   # noqa: E731
    return bool(command) and norm(script) not in norm(command)


def sched_cmd(exe, args=(), stdin=None):
    """Invoke OS scheduler CLI command (overridable in tests) -> {code, out}."""
    r = proc.run_exe(exe, list(args), timeout=60, stdin=stdin)
    return {'code': r.code, 'out': '\n'.join(x for x in (r.out, r.err) if x).strip()}


def cron_lines(name):
    """Return existing crontab lines excluding this kit's scheduled entry."""
    r = sched_cmd('crontab', ['-l'])
    return [x for x in r['out'].splitlines() if x and not re.search(r'#\s*' + re.escape(name) + r'\s*$', x)] if r['code'] == 0 else []


def cron_spec(minutes):
    return f'*/{minutes} * * * *' if minutes < 60 else f'0 */{max(1, round(minutes / 60))} * * *'


def _cron_write(lines):
    r = sched_cmd('crontab', ['-'], '\n'.join(lines) + '\n')
    if r['code']:
        raise RuntimeError(f"crontab - exit {r['code']}: {r['out']}")


def _cron_status(a):
    r = sched_cmd('crontab', ['-l'])
    line = next((x for x in r['out'].splitlines() if re.search(r'#\s*' + re.escape(a['name']) + r'\s*$', x)), None)
    if not line:
        return {'installed': False, 'state': 'no crontab line'}
    m, h = re.match(r'^\*/(\d+) ', line), re.match(r'^0 \*/(\d+) ', line)
    return {'installed': True, 'state': 'Ready', 'every': int(m.group(1)) if m else 60 * int(h.group(1)) if h else None, 'command': line}


def launch_agent_dir():   # tests replace it
    return osp.join(osp.expanduser('~'), 'Library', 'LaunchAgents')


def launch_plist(a):
    """Render macOS launchd plist XML definition for scheduled tick.py execution."""
    argv = '\n'.join(f'    <string>{escape(str(x))}</string>' for x in [a['exe']] + a['argv'])
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            f'<plist version="1.0">\n<dict>\n  <key>Label</key><string>{escape(a["name"])}</string>\n  <key>ProgramArguments</key>\n  <array>\n{argv}\n  </array>\n'
            f'  <key>StartInterval</key><integer>{60 * a["minutes"]}</integer>\n  <key>RunAtLoad</key><false/>\n</dict>\n</plist>\n')


def _ld_install(a):
    d = launch_agent_dir()
    p = osp.join(d, f"{a['name']}.plist")
    os.makedirs(d, exist_ok=True)
    if osp.exists(p):
        sched_cmd('launchctl', ['unload', p])
    with open(p, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(launch_plist(a))
    r = sched_cmd('launchctl', ['load', '-w', p])
    if r['code']:
        raise RuntimeError(f"launchctl load exit {r['code']}: {r['out']}")


def _ld_uninstall(a):
    p = osp.join(launch_agent_dir(), f"{a['name']}.plist")
    if osp.exists(p):
        sched_cmd('launchctl', ['unload', '-w', p])
        os.remove(p)


def _ld_status(a):
    p = osp.join(launch_agent_dir(), f"{a['name']}.plist")
    r = sched_cmd('launchctl', ['list', a['name']])
    if r['code'] or not osp.exists(p):
        return {'installed': False, 'state': 'plist not loaded' if osp.exists(p) else 'no plist'}
    txt = jsonio.read_text(p) or ''
    m = re.search(r'<key>StartInterval</key><integer>(\d+)</integer>', txt)
    args = re.search(r'<key>ProgramArguments</key>\s*<array>(.*?)</array>', txt, re.S)
    cmd = ' '.join(unescape(x) for x in re.findall(r'<string>(.*?)</string>', args.group(1))) if args else ''
    return {'installed': True, 'state': 'Ready', 'every': int(int(m.group(1)) / 60) if m else None, 'command': cmd}


def _none(a, verb):
    if verb == 'status':
        return {'installed': False, 'state': 'off (supervise.osTimer false)'}
    raise RuntimeError('supervise.osTimer is false in kit.local.json')


def _v(fn):   # adapters.invoke passes (a, verb)
    return lambda a, verb=None: fn(a)


from bossy.lib import scheduler_windows  # noqa: E402,F401 (registers scheduler/windows)
adapters.register('scheduler', 'cron', {'install': _v(lambda a: _cron_write(cron_lines(a['name']) + [f"{cron_spec(a['minutes'])} {a['command']} >/dev/null 2>&1 # {a['name']}"])),
                                        'uninstall': _v(lambda a: _cron_write(cron_lines(a['name']))), 'status': _v(_cron_status)})
adapters.register('scheduler', 'launchd', {'install': _v(_ld_install), 'uninstall': _v(_ld_uninstall), 'status': _v(_ld_status)})
adapters.register('scheduler', 'none', {'*': _none})


# ---- state: programs/os-timer.json, next sweep, install, tick
def beat_file():
    return osp.join(paths.kit_path('programs', create=True), 'os-timer.json')


def read_beat():
    s = jsonio.read_json(beat_file())
    return s if isinstance(s, dict) else {}


def aside_minutes():
    """The tick sweeps once the last sweep (any session, its own too) is a beat old; 0.5 min = its own start-up."""
    from _kit import leases
    return max(1.0, float(leases.beat_minutes()) - 0.5)


def next_sweep(at, now=None):
    """Compute next expected OS-timer sweep timestamp after `at`, or None when disabled/stopped."""
    import math
    now = now or util.now()
    s = read_beat()
    m = float(s.get('minutes') or 0)
    tk = util.parse_at(s.get('lastTick'))
    if not s.get('installed') or not tk or m <= 0 or (now - tk).total_seconds() / 60 > 2 * m + 2:
        return None
    due = util.parse_at(at) + datetime.timedelta(minutes=aside_minutes())
    k = max(1, math.ceil((due - tk).total_seconds() / 60 / m))
    return tk + datetime.timedelta(minutes=k * m)


def _is_worktree():
    return osp.isfile(osp.join(paths.KIT_DIR, '.git'))


def set_beat(on, minutes=0):
    """Install or uninstall the OS-timer task cleanly without raising."""
    ad = adapter_name()
    a = beat_args(minutes or util.param('supervise.osTimerTickMinutes'))
    if on and _is_worktree():
        return f'UNKNOWN: {paths.KIT_DIR} is a worktree (gone after its push): install from the live kit clone'
    verb = 'install' if on else 'uninstall'
    try:
        adapters.invoke('scheduler', ad, verb, a)
    except Exception as e:   # noqa: BLE001 (the line says it)
        return f'UNKNOWN: {ad} {verb} failed: {e}'
    s = read_beat()
    s.update(installed=on, adapter=ad, name=a['name'], minutes=a['minutes'], limit=util.fparam('supervise.osTimerLimitMinutes'), gate='tick-py', at=paths.kit_stamp())
    jsonio.write_state(beat_file(), s)
    if on:
        return (f"installed: {ad} task {a['name']}, every {a['minutes']} min: tick.py (idle: dashboard server stopped, exit; else bossy.py heartbeat tick: "
                'supervise -AutoFix -Brief, skips while paused)')
    return f"removed: {ad} task {a['name']}; health stays quiet (back: bossy.py heartbeat install)"


def tick():
    """Execute one OS-timer supervise beat in a child process (skipping when paused; zero model calls)."""
    s = read_beat()
    s['lastTick'] = paths.kit_stamp()
    with contextlib.suppress(Exception):   # paused or stepped aside too: the dashboard stays served (owner 2026-12-03)
        util.need('bossy.lib.supervise_resources:start_dash_server')()
    p = util.active_pause('')
    last = None
    with contextlib.suppress(Exception):
        last = util.parse_at(util.need('bossy.lib.supervise:last_sweep_at')())
    if p:
        s['result'] = f"skipped: paused ({p.get('reason')})"
    elif last and (ago := (util.now() - last).total_seconds() / 60) < aside_minutes():
        s['result'] = f'stepped aside: last sweep {int(ago)} min ago, under a beat'
    else:   # the child ends 30 s before the task's installed limit
        lim = float(s.get('limit') or 0) or util.fparam('supervise.osTimerLimitMinutes')
        sec = int(max(60, 60 * lim - 30))
        t0 = time.time()
        r = util.kit_cmd('orch', ['supervise', '-Session', 'os-timer', '-AutoFix', '-Brief'], timeout=sec)
        with contextlib.suppress(Exception):   # the tick's run time: the task's execution limit
            from _kit import params
            if r.timed_out:
                params.add_obs('supervise.osTimerLimitMinutes', sec / 60, '', 'timeout')
            elif not r.code:
                params.add_obs('supervise.osTimerLimitMinutes', (time.time() - t0) / 60)
        lst = ([x for x in r.out.splitlines() if x.strip()] or [''])[-1]
        s['result'] = (f'timed out after {sec} s' if r.timed_out else f'exit {r.code}: {lst}' if r.code else
                       'stepped aside: a session supervises' if 'steps aside' in r.out else f'ok: {lst}')
    jsonio.write_state(beat_file(), s)
    return s['result']


# ---- verb: bossy.py heartbeat
def heartbeat(action: Literal['install', 'uninstall', 'status', 'tick'], *, minutes: float = 0):
    """Manage `bossy.py heartbeat` OS-timer task installation, status, and manual ticks."""
    if action in ('install', 'uninstall'):
        o = set_beat(action == 'install', minutes if action == 'install' else 0)
        print(f'heartbeat: {o}')
        return 1 if o.startswith('UNKNOWN') else 0
    if action == 'tick':   # the task's last result
        r = tick()
        print(r)
        return 0 if re.match(r'^(ok|skipped|stepped)', r) else 1
    s, ad = read_beat(), adapter_name()
    a = beat_args(s.get('minutes') or util.param('supervise.heartbeatMinutes'))
    try:
        st = adapters.invoke('scheduler', ad, 'status', a) or {}
    except Exception as e:   # noqa: BLE001
        st = {'installed': None, 'state': f'UNKNOWN: {e}'}
    m = st.get('every') or a['minutes']
    tk = util.parse_at(s.get('lastTick'))
    inst = 'installed' if st.get('installed') else 'UNKNOWN' if st.get('installed') is None else 'not installed'
    print(f"heartbeat: {inst} · {ad} task {a['name']} · every {m} min · state {st.get('state', '')}")
    nxt = f" · next {util.hhmm(st['nextRun'])}" if st.get('nextRun') else ''
    res = f" · task result {st['lastResult']}" if st.get('lastRun') and st.get('lastResult') else ''
    print(f"last tick: {tk.astimezone().strftime('%m-%d %H:%M') + ' ' + str(s.get('result', '')) if tk else 'none yet'}{nxt}{res}")
    if not st.get('installed') or not tk or (util.now() - tk).total_seconds() / 60 > 2 * float(m) + 2:
        return 1
    return 0


def os_beat_health():
    """Verify OS-timer task health on SessionStart (reinstalling if missing or moved), returning status message or None."""
    ad, s = adapter_name(), read_beat()
    orch = osp.join(paths.KITLIB, 'bossy', 'bossy.py')
    if ad == 'none' or s.get('installed') is False:   # off, or removed on purpose
        return None
    if not s.get('installed') and not str(config.setting('supervise.osTimer', '') or ''):
        return f"OS heartbeat off: the dashboard and auto-fixes stop when no session supervises; turn it on: python -X utf8 '{orch}' heartbeat install"
    if s.get('installed') and s.get('gate') != 'tick-py' and not _is_worktree():   # a task from before tick.py: re-registered
        r = set_beat(True, 0)
        return (f'OS heartbeat still fires once a beat (re-register failed): {r}' if r.startswith('UNKNOWN') else
                f'OS heartbeat re-registered (python tick.py: idle exits at once, else sweeps once the last is a beat old): {r}')
    m = float(s.get('minutes') or util.param('supervise.heartbeatMinutes'))
    last = util.parse_at(s.get('lastTick') or s.get('at'))
    if last and (util.now() - last).total_seconds() / 60 < 2 * m + 2:
        return None
    try:
        st = adapters.invoke('scheduler', ad, 'status', beat_args(m)) or {}
    except Exception:   # noqa: BLE001
        st = {}
    if st.get('installed') is False:
        return f'OS heartbeat was missing: {set_beat(True, m)}'
    a = beat_args(m)
    if st.get('installed') and (stale_script(st.get('command'), a['script']) or stale_script(st.get('command'), a['exe'])) and not _is_worktree():   # tick.py or python moved
        r = str(set_beat(True, m))
        return f"OS heartbeat ran a moved tick.py or python ({st.get('command')}): " + (f're-register failed: {r}' if r.startswith('UNKNOWN') else f're-registered: {r}')
    fmt = (lambda t: t.astimezone().strftime('%m-%d %H:%M') if t else '')
    when = fmt(last) if s.get('lastTick') else f'never (installed {fmt(last)})'
    return f"OS heartbeat stale: last tick {when}{' (' + str(s['result']) + ')' if s.get('result') else ''}, task {st.get('state')}: python -X utf8 '{orch}' heartbeat status"
