"""os_timer: the OS timer (lib/os_timer.py; owner 2026-12-07: it only keeps the dashboard server on or off): python tick.py every
supervise.osTimerTickMinutes: idle (no Claude Code, no live run) -> the server stops; live -> kitbag.py serve ensure (down: started; its
sweep late: restarted). The server runs the kit's sweep (sections, auto-fixes, flags, page); the session's heartbeat reads it.
  bossy.py heartbeat install [-Minutes <n>] | uninstall | status | tick   tick = the task's run (tick.py), never a model call;
    status exits 1 when missing or stale (no tick for 2 intervals); `setup` installs it too
Inputs: supervise.osTimer (unset: health offers it · true: health keeps it installed · false: off · or a scheduler name).
Outputs: <state>/programs/os-timer.json (installed adapter name minutes at lastTick result); one OS task,
claude-crew-heartbeat, changed only from the live clone; an old name with a code goes once the new task ran well.
Exit codes: 0 ok · 1 install / uninstall / tick failed, status missing or stale · 2 usage.
Sections: L22-195 adapters · L198-348 state · L351-411 verb"""
import contextlib, datetime, os, os.path as osp, re, sys, time
from typing import Literal
from xml.sax.saxutils import escape, unescape

from _kit import adapters, config, jsonio, locks, paths, proc
from bossy.lib import util

NAME = 'claude-crew-heartbeat'
NAME_RX = re.compile(NAME + r'(-[0-9a-f]{8})?$')   # with a code of the kit folder: the name before


# ---- adapters: scheduler windows (Task Scheduler XML), cron, launchd, none; verbs install, uninstall, status
def adapter_name():
    """Return configured lowercase supervise.osTimer adapter name."""
    v = str(config.setting('supervise.osTimer', '') or '').strip().lower()
    if v == 'false':
        return 'none'
    if v and v != 'true':
        return v
    return os_scheduler()


def os_scheduler():
    """This OS's own scheduler."""
    return 'windows' if os.name == 'nt' else 'launchd' if sys.platform == 'darwin' else 'cron'


def beat_args(minutes):
    """Compute OS-timer task name and command arguments executing this kit's tick.py."""
    py = proc.python_exe()
    tp = osp.join(paths.KITLIB, 'bossy', 'tick.py')
    tick = f'-X utf8 "{tp}"'
    return {'name': NAME, 'minutes': int(max(1, float(minutes or 0))), 'exe': py, 'tick': tick, 'argv': ['-X', 'utf8', tp], 'command': f'"{py}" {tick}',
            'script': tp}


def other_kit(command, script):
    """The tick.py of another live clone that the task runs; '' when it is this kit's (also by a link), moved away, or in a copy or worktree."""
    m = re.search(r'([^"\s][^"]*?[\\/]tick\.py)', re.sub(r'^.*-X utf8\s+', '', str(command or '')))
    p = m.group(1) if m else ''
    if not p or not stale_script(p, script) or not osp.isfile(p):
        return ''
    with contextlib.suppress(OSError):
        if osp.samefile(p, script):
            return ''
    return p if osp.isdir(osp.join(osp.dirname(osp.dirname(osp.dirname(p))), '.git')) else ''   # only a live clone can change it there


def stale_script(command, script):
    """The OS task runs another tick.py than this kit's (moved in a kit change): True; no command known: False."""
    norm = lambda x: osp.normcase(str(x).replace('/', '\\' if os.name == 'nt' else '/'))   # noqa: E731
    return bool(command) and norm(script) not in norm(command)


def sched_cmd(exe, args=(), stdin=None):
    """Invoke OS scheduler CLI command (overridable in tests) -> {code, out}."""
    if os.environ.get('KIT_TESTS_SNAPSHOT'):   # a test run never reaches this machine's scheduler
        return {'code': 1, 'out': f'{exe}: not run inside a kit test'}
    r = proc.run_exe(exe, list(args), timeout=60, stdin=stdin)   # param-ok: hang bound
    return {'code': r.code, 'out': '\n'.join(x for x in (r.out, r.err) if x).strip()}


def cron_lines(name):
    """Return existing crontab lines excluding this kit's scheduled entry."""
    return [x for x in _cron_read() if x and not re.search(r'#\s*' + re.escape(name) + r'\s*$', x)]


def _cron_read():
    """The crontab's lines, [] when there is none; any other failed read raises: a write after it would empty a person's crontab."""
    r = sched_cmd('crontab', ['-l'])
    if r['code'] and 'no crontab' not in r['out'].lower():
        raise RuntimeError(f"crontab -l exit {r['code']}: {r['out']}")
    return [] if r['code'] else r['out'].splitlines()


def _cron_names(a):
    return [m.group(1) for x in _cron_read() for m in [re.search(r'#\s*(\S+)\s*$', x)] if m]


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


def _ld_names(a):
    d = launch_agent_dir()
    return [f[:-len('.plist')] for f in (os.listdir(d) if osp.isdir(d) else []) if f.endswith('.plist')]


def _ld_run(a):
    """launchd starts the task now -> '' once it wrote its tick and ended with 0, else what went wrong."""
    t0 = util.now() - datetime.timedelta(seconds=1)   # a stored stamp may show whole seconds
    r = sched_cmd('launchctl', ['start', a['name']])
    if r['code']:
        return f"launchctl start exit {r['code']}: {r['out']}"
    end = time.time() + 40   # param-ok: hang bound (a tick takes seconds)
    while time.time() < end:
        o, at = sched_cmd('launchctl', ['list', a['name']])['out'], util.parse_at(read_beat().get('lastTick'))
        if at and at >= t0 and '"PID"' not in o and re.search(r'"LastExitStatus"\s*=\s*0;', o):
            return ''
        time.sleep(1)
    return 'no tick with result 0 after 40 s'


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
    if verb == 'names':
        return []
    if verb == 'status':
        return {'installed': False, 'state': 'off (supervise.osTimer false)'}
    raise RuntimeError('supervise.osTimer is false in kit.local.json')


def _v(fn):   # adapters.invoke passes (a, verb)
    return lambda a, verb=None: fn(a)


def _cron_run(a, verb=None):
    """One tick by the line's own command -> '' or what went wrong (cron starts nothing on demand; the crontab that ran the old line runs this one)."""
    r = tick()
    return '' if TICK_OK.match(r) else r


from bossy.lib import scheduler_windows  # noqa: E402,F401 (registers scheduler/windows)
adapters.register('scheduler', 'cron', {'install': _v(lambda a: _cron_write(cron_lines(a['name']) + [f"{cron_spec(a['minutes'])} {a['command']} >/dev/null 2>&1 # {a['name']}"])),
                                        'uninstall': _v(lambda a: _cron_write(cron_lines(a['name']))), 'status': _v(_cron_status), 'run': _cron_run, 'names': _v(_cron_names)})
adapters.register('scheduler', 'launchd', {'install': _v(_ld_install), 'uninstall': _v(_ld_uninstall), 'status': _v(_ld_status), 'run': _v(_ld_run), 'names': _v(_ld_names)})
adapters.register('scheduler', 'none', {'*': _none})


# ---- state: programs/os-timer.json, next sweep, install, tick
def beat_file():
    return osp.join(paths.kit_path('programs', create=True), 'os-timer.json')


def read_beat():
    s = jsonio.read_json(beat_file())
    return s if isinstance(s, dict) else {}


def next_sweep(at, now=None):
    """The dashboard server's next sweep after the one at `at` (at + dashboard.collectSec), or None when `at` is unreadable."""
    t = util.parse_at(at)
    return t + datetime.timedelta(seconds=util.fparam('dashboard.collectSec')) if t else None


def _is_worktree():
    """A worktree or a copy without git: only the live clone changes this machine's task."""
    return not osp.isdir(osp.join(paths.KIT_DIR, '.git'))


def installed_as(ad, a):
    """The task's names on this machine: NAME, or NAME with a code. Raises when one of them runs another kit copy's tick.py."""
    names = sorted({n for n in adapters.invoke('scheduler', ad, 'names', a) or [] if NAME_RX.match(n)})
    for n in names:
        other = other_kit((adapters.invoke('scheduler', ad, 'status', {**a, 'name': n}) or {}).get('command'), a['script'])
        if other:
            raise RuntimeError(f'the task {n} runs another kit copy ({other}): change it there')
    return names


def _change(on, ad, a):
    """Bring the OS task to on / off. A task with an old name goes only after the new one ran well. True: nothing to change."""
    def do(verb, name=NAME):
        return adapters.invoke('scheduler', ad, verb, {**a, 'name': name})
    names, s = installed_as(ad, a), read_beat()
    old = [n for n in names if n != NAME]
    if not on:
        for n in names:
            do('uninstall', n)
        return False
    st = do('status') or {}
    right = st.get('installed') and st.get('every') == a['minutes'] and not any(stale_script(st.get('command'), a[k]) for k in ('script', 'exe'))
    if right and not old and s.get('installed') and (s.get('name'), s.get('minutes'), s.get('gate')) == (NAME, a['minutes'], 'tick-py'):
        return True
    do('install')
    if old:
        try:
            bad = do('run')
        except Exception as e:   # noqa: BLE001 (counts as a bad run)
            bad = str(e)
        if bad:
            if NAME not in names:   # only what this call added
                do('uninstall')
            raise RuntimeError(f"{NAME} did not run well ({bad}): {', '.join(old)} stays")
        for n in old:
            do('uninstall', n)
    return False


def setup_line():
    """`setup` keeps the task installed: its line, '' when switched off, removed on purpose, or this is not the live clone."""
    s = read_beat()
    if _is_worktree() or adapter_name() == 'none' or s.get('installed') is False:
        return ''
    return f"heartbeat: {set_beat(True, s.get('minutes') or 0)}"


def bad_tick(s):
    """The last tick ran and did not get the dashboard server up -> what it said, else ''."""
    r = str(s.get('result') or '')
    return f"its last tick failed: {r.splitlines()[0][:200]}" if r.startswith(('exit 1', 'RESTART FAILED')) else ''


def check_row():
    """The task for `setup -Check` -> (status, what, fix)."""
    s, ad = read_beat(), installed_adapter()
    off = adapter_name() == 'none' or s.get('installed') is False
    what, fix = f'{ad} task {NAME}', 'bossy.py heartbeat uninstall' if off else 'bossy.py setup (or bossy.py heartbeat install)'
    a = beat_args(s.get('minutes') or util.param('supervise.osTimerTickMinutes'))
    try:
        names = installed_as(ad, a)
        old = [n for n in names if n != NAME]
    except Exception as e:   # noqa: BLE001 (the row says it)
        return 'WARN', f'{what}: {e}', '' if 'another kit copy' in str(e) else fix
    if off:
        return ('WARN', f"{what}: switched off, still installed: {', '.join(names)}", fix) if names else ('PASS', f'{what}: off by choice', '')
    if old:
        return 'WARN', f"{what}: still under its old name {', '.join(old)}", fix
    if not names:
        return 'WARN', f'{what}: not installed', fix
    if bad := bad_tick(s):
        return 'WARN', f'{what}: {bad}', 'kitbag.py serve status'
    return 'PASS', f"{what}: every {(adapters.invoke('scheduler', ad, 'status', a) or {}).get('every') or a['minutes']} min", ''


def installed_adapter():
    """The scheduler that holds the task, also after supervise.osTimer went to false."""
    ad = adapter_name()
    return ad if ad != 'none' else str(read_beat().get('adapter') or '') or os_scheduler()


def old_name():
    """The task's stored name from before NAME, '' when it has NAME, is off, or this is not the live clone."""
    s = read_beat()
    n = str(s.get('name') or NAME)
    return '' if n == NAME or not s.get('installed') or adapter_name() == 'none' or _is_worktree() else n


def change_over():
    """A laptop from before the plain name: `health -Fetch` (async at each session start, no 6 s limit) replaces the task by itself."""
    return f"heartbeat: {set_beat(True, read_beat().get('minutes') or 0)}" if old_name() else ''


def set_beat(on, minutes=0):
    """Install or uninstall the OS-timer task cleanly without raising."""
    ad = adapter_name() if on else installed_adapter()
    a = beat_args(minutes or util.param('supervise.osTimerTickMinutes'))
    verb = 'install' if on else 'uninstall'
    if _is_worktree():
        return f'UNKNOWN: {paths.KIT_DIR} is a worktree or a copy: {verb} from the live kit clone'
    lock = osp.join(paths.kit_path('cache', create=True), 'os-timer.lock')
    fd = locks.try_lock(lock, stale=300)   # param-ok: longer than a change-over with every call at its bound
    if fd is None:
        return f'UNKNOWN: another session changes the {ad} task now: try again in a minute'
    try:
        same = _change(on, ad, a)
    except Exception as e:   # noqa: BLE001 (the line says it)
        return f'UNKNOWN: {ad} {verb} failed: {e}'
    finally:
        os.close(fd)
        os.unlink(lock)
    if same:
        return f"unchanged: {ad} task {a['name']}, every {a['minutes']} min"
    s = read_beat()
    s.pop('limit', None)   # the old sweep's run limit
    s.update(installed=on, adapter=ad, name=a['name'], minutes=a['minutes'], gate='tick-py', at=paths.kit_stamp())
    jsonio.write_state(beat_file(), s)
    if on:
        return (f"installed: {ad} task {a['name']}, every {a['minutes']} min: tick.py (idle: dashboard server stopped; "
                'live: started when down or its sweep is late)')
    return f"removed: {ad} task {a['name']}; health stays quiet (back: bossy.py heartbeat install)"


TICK_OK = re.compile(r'^(UP|STARTED|RESTARTED|idle)')


def tick():
    """Run the task's tick.py once (a child, the task's own command) -> its result line (it writes os-timer.json itself)."""
    r = proc.run_exe(proc.python_exe(), beat_args(1)['argv'], timeout=120)   # param-ok: hang bound
    return ([x for x in r.out.splitlines() if x.strip()] or [r.err.strip() or f'exit {r.code}'])[-1] if not r.timed_out else 'timed out after 120 s'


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
        return 0 if TICK_OK.match(r) else 1
    s, ad = read_beat(), adapter_name()
    a = beat_args(s.get('minutes') or util.param('supervise.osTimerTickMinutes'))   # the interval set_beat installs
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
        return f"OS heartbeat off: nothing restarts the dashboard server (the kit's sweep) when no session beats; turn it on: python -X utf8 '{orch}' heartbeat install"
    if old := old_name():
        return f"OS heartbeat {old} gets the plain name {NAME} in the background; still there next session: python -X utf8 '{orch}' heartbeat install says why"
    if s.get('installed') and s.get('gate') != 'tick-py' and not _is_worktree():   # a task from before tick.py: re-registered
        r = set_beat(True, 0)
        return (f'OS heartbeat still fires once a beat (re-register failed): {r}' if r.startswith('UNKNOWN') else
                f'OS heartbeat re-registered (python tick.py: keeps the dashboard server up): {r}')
    m = float(s.get('minutes') or util.param('supervise.osTimerTickMinutes'))
    last = util.parse_at(s.get('lastTick') or s.get('at'))
    if last and (util.now() - last).total_seconds() / 60 < 2 * m + 2:
        bad = bad_tick(s)
        return f"OS heartbeat runs, {bad}: python -X utf8 '{osp.join(paths.KITLIB, 'bossy', 'kitbag.py')}' serve status" if bad else None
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
