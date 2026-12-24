"""crafty runtime: leases on machine runtimes agents start (container engine, WSL distro, VM); the kit stops only what it started (port of lib/runtimes.py).
Usage: crafty runtime use -Name <runtime> [-Agent a] [-Session s] · release [-Name n] [-Agent a] [-Session s] · status [-Name n] [-Json]
Exit codes: 0 ok · 1 problem (not configured, up or down failed) · 2 usage.
Sections: L19-79 state · L82-191 leases · L194-235 verb · L238-272 guard · L275-327 supervise
"""
import base64, contextlib, json, os, os.path as osp, re, sys, time
from typing import Literal

from _kit import adapters, cli, leases, net, params, paths
from _kit.config import conf, setting
from _kit.fmt import num_text as _n
from _kit.jsonio import dumps, read_json, write_atomic
from _kit.locks import lock_held, locked
from _kit.os_ import agent_id, start_detached
from _kit.proc import run_exe
from _kit import clock


# ---- state: names, state file, probes
def runtime_names():
    """Return names of configured runtimes defining an isUp check."""
    r = setting('runtimes', None)
    return [k for k, v in r.items() if not k.startswith('_') and isinstance(v, dict) and v.get('isUp')] if isinstance(r, dict) else []


def runtime_file(name):
    """Return path to runtime lease state JSON file."""
    return osp.join(paths.kit_path('runtimes', create=True), f'{name}.json')


def runtime_state(name):
    """Read active runtime lease state dict from disk."""
    s = read_json(runtime_file(name))
    if not isinstance(s, dict):
        s = {'name': name, 'startedByKit': False}
    s['leases'] = [x for x in (s.get('leases') or []) if x]
    return s


def update_runtime_state(name, change):
    """one writer at a time, so a use never races a stop."""
    f = runtime_file(name)
    with locked(f):
        st = runtime_state(name)
        change(st)
        write_atomic(f, dumps(st))


def runtime_cmd(line, timeout_sec):
    """Render configured runtime shell command (isUp | up | down) for execution."""
    os.environ['WSL_UTF8'] = '1'   # wsl.exe prints UTF-8 instead of UTF-16
    return run_exe('pwsh', ['-NoProfile', '-NonInteractive', '-Command', line], int(round(timeout_sec)))   # ref-ok: runtimes.* lines in the settings layers are PowerShell text


def runtime_up(name, timeout_sec=None):
    """Check runtime liveness: True if running, False if stopped, or None on probe timeout."""
    if timeout_sec is None:
        timeout_sec = params.num('runtimeProbe.isUpSec')
    timeout_sec = int(round(timeout_sec))
    t0 = time.time()
    r = runtime_cmd(str(setting(f'runtimes.{name}.isUp', '') or ''), timeout_sec)
    if r.timed_out:   # the cut probes (a quarter, a half) log their own limit as censored
        params.add_obs('runtimeProbe.isUpSec', timeout_sec, '', 'timeout')
        return None
    if not r.code:
        params.add_obs('runtimeProbe.isUpSec', time.time() - t0)
    return not r.code and bool((r.out or '').replace('\0', '').strip())


def runtime_lease_live(l):
    """Check whether an auto-managed runtime lease stays alive (active matching agent command or used within idle.beatMinutes)."""
    if l.get('auto'):
        used = clock.parse(l.get('used'), naive=True)
        return bool(used) and (clock.now(naive=True) - used).total_seconds() / 60 < params.num('idle.beatMinutes') and leases.holder_alive(l) is not False
    return bool(leases.live(l))


def _first_line(r):
    return next((x for x in f'{r.err}\n{r.out}'.split('\n') if x.strip()), '')


# ---- leases: use, release, stop
def stop_runtime(name, st):
    """Shut down a kit-started runtime under the state lock (keeping startedByKit if down fails for retry)."""
    down = setting(f'runtimes.{name}.down', '')
    if not down:
        return f'runtime {name}: no lease left; no runtimes.{name}.down: left running'
    r = runtime_cmd(down, params.num('runtimeProbe.downSec'))   # + isUp stays under the 130 s a waiting writer gives the lock
    if r.code:
        st['emptySince'] = paths.kit_stamp()
        return f'runtime {name}: down failed (exit {r.code}): {_first_line(r)}'
    st['startedByKit'] = False
    st.pop('startedAt', None)
    st.pop('emptySince', None)
    return f'runtime {name}: stopped ({down}): the kit started it, no lease left'


def use_runtime(name, agent, session='', auto=False, no_wait=False):
    """lease; down -> start it (no_wait: detached, for the guard hook). Raises RuntimeError when it never answers."""
    box = {}

    def change(st):
        box['up'] = runtime_up(name, params.num('runtimeProbe.isUpSec') / (4 if no_wait else 1))
        st['leases'] = [x for x in st['leases'] if not (x.get('agent') == agent and str(x.get('session') or '') == session)]   # one per agent + session
        l = leases.new_lease(agent, session)
        if auto:
            l['auto'], l['used'] = True, paths.kit_stamp()
        st['leases'].append(l)
        st.pop('emptySince', None)
        if box['up'] is False:
            st['startedByKit'], st['startedAt'] = True, paths.kit_stamp()
    update_runtime_state(name, change)
    up = box['up']
    if up:
        return f'runtime {name}: running; leased by {agent}'
    if up is None:
        return f'runtime {name}: state unknown (isUp timed out); leased by {agent}, nothing started'
    line = setting(f'runtimes.{name}.up', '')
    if not line:
        return f'runtime {name}: not running; leased by {agent} (no runtimes.{name}.up: your command starts it, the kit stops it after the last release)'
    click = runtime_owner_notice(name, agent, no_wait)
    wait_min = params.num('runtimeProbe.ownerWaitMinutes')
    if no_wait:   # the guard: a hook must answer in seconds
        start_detached('pwsh', ['-NoProfile', '-NonInteractive', '-ec', base64.b64encode(f"$env:WSL_UTF8 = '1'; {line}".encode('utf-16-le')).decode()])   # ref-ok: runtimes.* lines are PowerShell text
        return f'runtime {name}: was not running: starting it ({line}){f"; waits for the owner: {click}" if click else ""}; leased by {agent}'
    if click:
        print(f'runtime {name}: waiting up to {_n(wait_min)} min for the owner: {click}')
    wait_sec = 60 * wait_min if click else params.num('runtimeProbe.upSec')
    deadline = time.time() + wait_sec   # an owner step: one window for up + polls (up may block on the prompt)
    t0 = time.time()
    r = runtime_cmd(line, max(300, wait_sec))
    if not click:
        deadline = time.time() + wait_sec
    ok = runtime_up(name)
    while not ok and time.time() < deadline:
        net.poll_wait(3)
        ok = runtime_up(name)
    if click:   # how long the owner took to click
        with contextlib.suppress(Exception):
            params.add_elapsed('runtimeProbe.ownerWaitMinutes', time.time() - t0, failed=not ok)
    if not ok:
        raise RuntimeError(f'runtime {name}: started ({line}, exit {r.code}) but isUp does not answer after {_n(wait_sec)} s'
                           f'{f" (owner step not done: {click})" if click else ""}: {(r.err or "").split(chr(10))[0]}')
    return f'runtime {name}: started by the kit ({line}); leased by {agent}'


def runtime_owner_notice(name, agent, no_wait=False):
    """a start that waits on a person -> one hold msg to the coordinator per start window; returns the step ('' none)."""
    need = setting(f'runtimes.{name}.needsOwnerClick', False)
    if not need:
        return ''
    if_line = setting(f'runtimes.{name}.needsOwnerClickIf', '')   # exit 0 + output = a person is needed; timed out = needed
    if if_line:
        pr = runtime_cmd(if_line, params.num('runtimeProbe.isUpSec') / (4 if no_wait else 1))
        if not pr.timed_out and not (not pr.code and (pr.out or '').strip()):
            return ''
    step = need if isinstance(need, str) else f'approve the prompt the start of {name} raises (UAC or a dialog)'
    win = params.num('runtimeProbe.ownerWaitMinutes')
    text = f'OWNER: runtime {name} is starting for {agent} and needs you: {step}. The agent waits up to {_n(win)} min.'
    from crafty.lib.supervise_report import inbox_file, send_board_msg
    with contextlib.suppress(Exception):   # a notice never fails the start
        f, dup = inbox_file('coordinator'), False
        if osp.exists(f):
            with open(f, encoding='utf-8-sig') as h:
                for ln in h:
                    with contextlib.suppress(Exception):
                        m = json.loads(ln)
                        at = clock.parse(m.get('at'), naive=True)
                        dup = dup or (m.get('ref') == f'runtime-{name}' and at and (clock.now(naive=True) - at).total_seconds() / 60 < win)
        if not dup:   # other agents' guard leases while the prompt waits add none
            send_board_msg(agent, 'coordinator', text, 'hold', f'runtime-{name}')
    return step


def remove_runtime_lease(name, which, why='released'):
    """Release matching runtime leases without immediate teardown (supervise -AutoFix stops unheld runtimes after grace)."""
    box = {'msg': ''}

    def change(st):
        gone = [x for x in st['leases'] if which(x)]
        st['leases'] = [x for x in st['leases'] if not which(x)]
        left = len(st['leases'])
        msg = f"runtime {name}: {len(gone)} lease(s) {why} ({', '.join(str(x.get('agent') or '') for x in gone)}){f'; {left} left' if left else ''}"
        if not left and st.get('startedByKit'):
            st['emptySince'] = st.get('emptySince') or paths.kit_stamp()
            msg += f"; no lease left: kept running, the server's sweep stops it after {_n(params.param('idle.graceMinutes', 10))} min without a lease"
        elif not left:
            msg += '; not started by the kit: left running'
        box['msg'] = msg
    update_runtime_state(name, change)
    return box['msg']


# ---- verb: crafty runtime
def runtime(action: Literal['use', 'release', 'status'], *, name='', agent='', session='', json_: bool = False):
    """Execute runtime lease CLI action (acquire, release, status, list, up, down)."""
    agent = agent or agent_id('main')
    names = runtime_names()
    if name and name not in names:
        print(f"runtime: no kit.local.json runtimes.{name}.isUp (configured: {', '.join(names) if names else 'none'})", file=sys.stderr)
        return 1
    if action == 'use':
        if not name:
            print('runtime use: -Name <runtime> is required', file=sys.stderr)
            return 2
        try:
            return use_runtime(name, agent, session)
        except RuntimeError as e:
            cli.fail('Runtime', str(e))
    if action == 'release':
        def mine(l):
            return l.get('agent') == agent and (not session or str(l.get('session') or '') == session)
        todo = [name] if name else [n for n in names if any(mine(l) for l in runtime_state(n)['leases'])]
        out = [remove_runtime_lease(n, mine) for n in todo]
        if not out:
            print(f'runtime: no lease of {agent}')
        for x in out:
            print(x)
        return 1 if any('down failed' in x for x in out) else 0
    rows = []
    for n in [name] if name else names:
        st = runtime_state(n)
        rows.append({'name': n, 'running': runtime_up(n), 'startedByKit': bool(st.get('startedByKit')),
                     'leases': [{'agent': l.get('agent'), 'session': l.get('session'), 'auto': bool(l.get('auto')), 'live': bool(runtime_lease_live(l)), 'at': l.get('at')}
                                for l in st['leases']]})
    if json_:
        return json.dumps(rows, indent=2, ensure_ascii=False)
    for r in rows:
        ls = ', '.join(f"{l['agent']}{' (auto)' if l['auto'] else ''}{'' if l['live'] else ' (no live holder)'}" for l in r['leases']) or 'none'
        print(f"runtime {r['name']}: {_state_word(r['running'])}{' (started by the kit)' if r['startedByKit'] else ''}; leases: {ls}")
    return 0


def _state_word(running):
    return {True: 'running', False: 'not running'}.get(running, 'unknown')


# ---- guard: a command matching runtimes.<n>.match from an agent without a lease -> an auto lease (started if down), one line
def guard_check(a):
    """the guard's runtimes check (the section header above)."""
    raw, rts = str(a.get('raw') or ''), runtime_names()
    if not rts or (a.get('hook') or {}).get('judge') or re.search(r'''crafty\.py["']?\s+runtime\b''', raw, re.I):
        return None
    # what runs: the command minus quoted data, plus what a shell -c / -Command or the gate's -Cmd is told to run (minus its quoted data)
    inner = [re.sub(r'''\\"(?:(?!\\").)*\\"|"(?:[^"\\]|\\.)*"|'[^']*\'''', '""', (m.group(1) or '') + (m.group(2) or ''))
             for m in re.finditer(r'''(?i)(?:(?:^|\s)-(?:c|Command|Cmd)|crafty\.py["']?\s+gate)\s+(?:"((?:[^"\\]|\\.)*)"|'([^']*)')''', raw)]
    text = f"{a.get('cmd') or ''}\n" + '\n'.join(inner)
    # match is tested at each segment's head (after &, (, VAR=x, sudo / time / nohup), never mid-text
    segs = [s for s in (re.sub(r'(?i)^(?:[&(]\s*|(?:env\s+)?\w+=\S*\s+|(?:sudo|time|nohup)\s+)*', '', x.strip())
                        for x in re.split(r'\r?\n|;|&&|\|\||\|', text)) if s]
    hook = a.get('hook') or {}
    m = re.search(r'''(?i)CLAUDE_AGENT\s*=\s*['"]?([\w.@:-]+)''', raw)
    who = m.group(1) if m else (f"{hook['agent_type']}{'-' + str(hook['agent_id'])[:8] if hook.get('agent_id') else ''}" if hook.get('agent_type') else 'main')
    dev = osp.join(conf().kit, 'kitlib/crafty/crafty.py')
    notes = []
    for n in rts:
        pat = str(setting(f'runtimes.{n}.match', '') or '')
        if not pat or not any(re.match(f'(?:{pat})', s, re.I) for s in segs):
            continue
        if lock_held(runtime_file(n)):   # a use / down in progress: never past the hook timeout; the next command retries
            continue
        mine = [l for l in runtime_state(n)['leases'] if l.get('agent') == who]
        if mine:
            if any(l.get('auto') for l in mine):
                update_runtime_state(n, lambda st: [l.__setitem__('used', paths.kit_stamp()) for l in st['leases'] if l.get('agent') == who and l.get('auto')])
            continue
        with contextlib.suppress(Exception):   # never fail a hook over a lease
            notes.append(f'{use_runtime(n, who, auto=True, no_wait=True)}. When done: python -X utf8 {dev} runtime release -Name {n} -Agent {who}')
    return {'note': '\n'.join(notes)} if notes else None


adapters.register('guard', 'runtimes', {'check': lambda a, v: guard_check(a)})


# ---- supervise: idle leases, kit-started runtimes
def supervise_guard_runtimes(auto_fix=False):
    """Audit runtime lease liveness; when auto_fix=True, reclaim dead leases and stop orphaned kit-started runtimes."""
    grace, out = params.num('idle.graceMinutes', 10), []
    for n in runtime_names():
        if not osp.exists(runtime_file(n)):
            continue
        pre = runtime_state(n)
        if not pre['leases'] and not pre.get('startedByKit'):
            continue
        rt_out = []

        def change(st, n=n, rt_out=rt_out):
            now, live, dead = clock.now(naive=True), 0, []
            for l in st['leases']:
                if runtime_lease_live(l):
                    l['seen'] = paths.kit_stamp('stored', now)
                    live += 1
                    continue
                if not l.get('seen'):
                    l['seen'] = paths.kit_stamp('stored', now)
                if (now - (clock.parse(l['seen'], naive=True) or now)).total_seconds() / 60 >= grace:
                    dead.append(l)
            # probed only when a stop may follow (kit-started, no live lease): the probe cost 1-4 s a sweep under load
            running = runtime_up(n, params.num('runtimeProbe.isUpSec') / 2) if st.get('startedByKit') and not live else 'skip'
            started = clock.parse(st.get('startedAt'), naive=True)
            # stopped outside the kit: whoever starts it next owns it (not while the kit's own start may still be booting)
            if running is False and st.get('startedByKit') and not (started and (now - started).total_seconds() / 60 < grace):
                st['startedByKit'] = False
                st.pop('emptySince', None)
            for l in dead:
                if auto_fix:
                    st['leases'] = [x for x in st['leases'] if x is not l]
                    rt_out.append({'level': 'INFO', 'what': f"auto-fixed: runtime {n}: released the lease of {l.get('agent')} (no live holder for {_n(grace)}+ min)", 'action': 'Nothing to do.'})
                else:
                    rt_out.append({'level': 'WATCH', 'what': f"runtime {n}: the lease of {l.get('agent')} has no live holder",
                                   'action': "The server's sweep releases it (and stops the runtime when the kit started it)."})
            if st.get('startedByKit') and not st['leases'] and running is not None:   # unknown state: never a stop
                st['emptySince'] = st.get('emptySince') or paths.kit_stamp('stored', now)
                empty = (now - (clock.parse(st['emptySince'], naive=True) or now)).total_seconds() / 60
                if dead or empty >= grace:
                    if auto_fix:
                        msg = stop_runtime(n, st)
                        bad = 'failed' in msg
                        rt_out.append({'level': 'WATCH' if bad else 'INFO', 'what': msg if bad else f'auto-fixed: {msg}',
                                       'action': f'Run runtimes.{n}.down by hand; check the config.' if bad else 'Nothing to do.'})
                    else:
                        rt_out.append({'level': 'WATCH', 'what': f'runtime {n}: started by the kit, no lease since {int(round(empty))} min', 'action': "The server's sweep stops it."})
            word = 'not probed' if isinstance(running, str) else _state_word(running)
            rt_out.append(f"runtime {n}: {word}{' (kit-started)' if st.get('startedByKit') else ''}, {len(st['leases'])} lease(s)")
        update_runtime_state(n, change)
        out += rt_out
    return out
