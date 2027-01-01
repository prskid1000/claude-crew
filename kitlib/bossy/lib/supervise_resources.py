"""Supervise resources: the machine's shared resources for bossy.py: helpers the split modules share (time, params, kit
commands, process snapshot, gate ledger), the land queue, reap checks, repeated build failures, the file cache flush
(gate.cacheFlush), lease rows and the browser sweep, the dashboard data (write_supervise_html), seats and leases in board show
and start -List, the kit origin's branch protection.
Hooks (bossy.lib.hooks) take keywords: auto_fix, sw (bossy.lib.supervise.Sweep: now epoch, state, board_active, deadline), quiet.
They return lines and flag dicts. Re-exported here (_MOVED): the resource flags (supervise_flags), background shells
(supervise_shells), release and cleanup (release_cleanup), pause and launch releases (pause), the page HTML (dash_page);
write_supervise_html hands the data to dash_live.write_dash_files.
Usage: imported by bossy.lib.supervise, bossy.lib.hooks and bossy.py verbs (release, pause) (no CLI).
Exit codes: none (library).
Sections: L25-144 helpers · L147-178 land · L181-193 reap · L196-285 builds · L288-354 shared · L357-671 page · L674-713 lines ·
  L716-755 origin · L758-788 moved
"""
import datetime, glob, importlib, json, os, re, shutil, subprocess, time
import os.path as osp

from _kit import config, gate, jsonio, leases, log, params, paths, proc
from _kit.clock import stored
from _kit.clock import parse as _dt
from bossy.lib import util

IS_WIN = os.name == 'nt'


# ---- helpers: time, params, cross-area calls, kit commands, process snapshot
UTC = datetime.timezone.utc
DISK_RX = re.compile(r'^\s*disk (\S+): ([\d.]+) GB free, (?:filling )?\+?(-?[\d.]+) GB/h(?:.*full in ([\d.]+) h)?')   # a sweep's disk line


def _now(sw=None):
    return datetime.datetime.fromtimestamp(sw.now, UTC) if sw is not None and getattr(sw, 'now', None) else util.now()


def _min(a, b):
    """Minutes from b to a (datetimes, naive = local: sweep.dt); a large number when b is missing."""
    a, b = _dt(a), _dt(b)
    return (a - b).total_seconds() / 60 if a and b else 1e9


def _p(key, default=None):
    return util.fparam(key, default)


def _hm(v, fmt='%H:%M'):
    t = _dt(v)
    return t.astimezone().strftime(fmt) if t else ''


def _within(sw, name):
    """Within '<section part>': the sweep's budget left (no sweep: yes)."""
    f = getattr(sw, 'within', None)
    if callable(f):
        return f(name)
    return sw is None or time.time() < getattr(sw, 'deadline', time.time() + 1)


def _left(sw):
    f = getattr(sw, 'left', None)
    if callable(f):
        return f()
    return max(1.0, getattr(sw, 'deadline', time.time() + 120) - time.time()) if sw is not None else 120.0


def flag(level, what, action, **cols):
    return {'level': level, 'what': what, 'action': action, **cols}


def kit_cmd(name):
    """Command argv for tool role `name`: python -X utf8 <skill>.py, or [] when absent (orch bossy, dev crafty, local envy,
    swarm phoney, qa pokey)."""
    py = proc.kit_entry(name)
    return [proc.python_exe(), '-X', 'utf8', py] if osp.isfile(py) else []


def kit_cmd_text(name):
    """The command as hint text (the entry's path)."""
    return proc.kit_entry(name).replace('\\', '/')   # pasted into Bash: backslashes vanish


def run_cmd(name, args, timeout=180):
    """Run a kit tool subcommand with its resolved argv and return the ExeResult."""
    argv = kit_cmd(name)
    if not argv:
        return proc.ExeResult(127, '', f'{name}: no entry')
    return proc.run_exe(argv[0], argv[1:] + list(args), timeout)


_PROCS = {}


def sweep_procs(fresh=False):
    """Return one process snapshot per sweep (shares _kit.os_.PROC_MEMO): [{pid, ppid, name, cmd, created (aware), ws (bytes), cpu (s)}]."""
    from _kit import os_
    if fresh:
        _PROCS.pop('all', None)
        if os_.PROC_MEMO is not None:
            os_.PROC_MEMO['all'] = None
    if os_.PROC_MEMO is not None or 'all' not in _PROCS:
        out = []
        for p in os_.sys_procs():
            c = p.get('Created')
            out.append({'pid': p['Id'], 'ppid': p.get('ParentId') or 0, 'name': p.get('Name') or '',
                        'cmd': p.get('CommandLine') or '', 'created': c.astimezone(UTC) if c else None,
                        'ws': int(p.get('WorkingSet') or 0), 'cpu': p.get('Cpu')})
        if os_.PROC_MEMO is None:
            _PROCS['all'] = out
        return out
    return _PROCS['all']


def _json_files(d, pattern='*.json'):
    return util.read_json_files(d, pattern)


def gate_ledger():
    """Return the build-gate ledger folder path via _kit.gate."""
    return gate.gate_ledger()


def lock_state():
    return gate.lock_state()


def _ledger_entries(queue=False):
    d = osp.join(gate_ledger(), 'queue') if queue else gate_ledger()
    out = []
    for f in sorted(glob.glob(osp.join(glob.escape(d), '*.json'))):
        if osp.basename(f) == 'history.json':
            continue
        t = jsonio.read_json(f)
        if isinstance(t, dict) and proc.pid_alive(t.get('pid'), t.get('start') or None):
            t['_file'] = f
            out.append(t)
    return out


def _live(o):
    """Return whether a lease row's holder is alive via _kit.leases."""
    return leases.live(o)


def _update_lease(o):
    """Return True while a lease holder lives or its grace window remains active."""
    return leases.update_lease(o)


# ---- land: who holds or waits in the land queue (<state>/runtimes/locks.json {held: {lock: entry}, waiting: [entry]})
def land_line(state=None):
    """Return land queue entries, holder first: [{agent | holder, session, dir, ...}]."""
    from bossy.lib.kit_admin import LAND
    st = state if isinstance(state, dict) else (jsonio.read_json(paths.kit_path('locks'), {}) or {})
    held = (st.get('held') or {}) if isinstance(st.get('held'), dict) else {}
    out = [held[LAND]] if isinstance(held.get(LAND), dict) else []
    out += sorted((w for w in (st.get('waiting') or []) if isinstance(w, dict) and w.get('lock') == LAND), key=lambda w: str(w.get('at') or ''))
    return out


def land_agents(state=None):
    """Agent names and sessions in the land queue (holder + waiters)."""
    names = set()
    for e in land_line(state):
        for k in ('agent', 'holder', 'session'):
            if e.get(k):
                names.add(str(e[k]))
    return names


def _norm_dir(s):
    """A path or command text compared across shells: lower case, forward slashes, Git Bash /d/x -> d:/x."""
    return re.sub(r'(^|[\s"\'=(;&|<>`:{,])(?<!\b[a-z]:)/([a-z])/', r'\1\2:/', str(s or '').replace('\\', '/').lower())   # not D:/w/: that /w/ is a folder


def held_dirs(board, state=None):
    """Worktrees a shell must keep: land queue entries' dir and live board rows' worktrees (a subagent's shell often has no
    board row of its own: its name and session do not match the land entry)."""
    ds = [e.get('dir') for e in land_line(state)]
    ds += [w for b in board if b.get('status') != 'left' and util.holder_alive(b) is not False for w in (b.get('worktrees') or [])]
    return {_norm_dir(d).rstrip('/') for d in ds if d and len(str(d)) > 3}


# ---- reap: may -AutoFix kill this orphan shell?
def reap_ok(owner, land=None, pid=None, made=None, cmd='', dirs=()):
    """Check whether an orphan shell owned by `owner` ({name, session?, finished, live}) may be reaped; False when in the
    land queue, working in held dirs, or the shell PID restarted after `made`."""
    land = land_agents() if land is None else land
    if str(owner.get('name') or '') in land or (owner.get('session') and str(owner['session']) in land):
        return False
    c = _norm_dir(cmd)
    if any(re.search(re.escape(d) + r'(?=$|[/\s"\';&|)<>`},])', c) for d in dirs):
        return False
    if pid is not None and made is not None and not proc.pid_alive(pid, made):
        return False
    return True


# ---- builds: repeated failures, cache flush
def build_failures(hist, now, log_rows=(), minutes=60):
    """Detect keys with 3 failed builds in a row -> {key, who}, ignoring >60 min old, gone agents, or later green runs."""
    out = []
    for k, rows in (hist or {}).items():
        last = list(rows or [])[-3:]
        if len(last) != 3 or any(x.get('ok') for x in last) or not last[-1].get('at') or _min(now, _dt(last[-1]['at'])) >= minutes:
            continue
        fail_at, d = _dt(last[-1]['at']), k.split('|', 1)[-1]
        ends = [e for e in log_rows if e.get('event') == 'end' and _dt(e.get('at'))]   # an unparsable stamp: skipped, never compared
        whos = [e.get('owner') for e in ends if f"{e.get('kind')}|{e.get('project')}" == k and int(e.get('code') or 0)]
        who = whos[-1] if whos else None
        if who:
            pj = lambda e: str(e.get('project') or '')
            green = [e for e in ends if e.get('owner') == who and not int(e.get('code') or 0) and _dt(e['at']) > fail_at and
                     (pj(e) == d or pj(e).startswith(d + '/') or d.startswith(pj(e) + '/'))]
            if _live({'agent': who}) is False or green:
                continue
        out.append({'key': k, 'who': who})
    return out


def builds_over(ends, mx):
    """Builders of `ends` (build end rows) over gate.buildsPerHour `mx`; a finished board agent dropped (no one to tell, as build_failures);
    an owner named after a run, lane or folder (wt_pool.build_owner) has no board row to finish: kept."""
    from bossy.lib import supervise_stats
    agents = {str(e.get('agent') or '') for e in util.read_json_files(paths.kit_path('board'))}
    return [b for b in supervise_stats.builds_by_owner(ends) if mx > 0 and b['n'] > mx and (b['name'] not in agents or _live({'agent': b['name']}) is not False)]


def send_builds_rule(owner, n, mx, now):
    """over gate.buildsPerHour: the batching rule to that owner's inbox, once per gate.ruleEveryMinutes."""
    from bossy.lib import supervise_report
    if not supervise_report.board_agent(owner):
        return None
    f = supervise_report.inbox_file(owner)
    last = None
    for o in jsonio.read_jsonl(f, contains='gate.buildsPerHour'):
        if str(o.get('ref')) == 'gate.buildsPerHour':
            last = o
    if last and _min(now, _dt(last.get('at'))) < _p('gate.ruleEveryMinutes'):
        return f"sent {_hm(last.get('at'))}"
    supervise_report.send_board_msg('supervise', owner, f'{n} gated builds in the last hour (gate.buildsPerHour {mx}): batch your fixes into one rebuild; only the changed module and named tests (-Tests); a flaky test rerun alone; no build per small edit (crafty SKILL.md Rules, Builds)', 'rule', 'gate.buildsPerHour')
    return f"sent {now.astimezone().strftime('%H:%M')}"


def _cache_gb():
    try:
        if os.name == 'nt':
            r = proc.run_exe('powershell', ['-NoProfile', '-Command', '(Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory).SystemCacheResidentBytes'], 30)   # ref-ok: the OS's built-in shell for one CIM query
            return float(r.out.strip() or 0) / 2 ** 30
        if osp.exists('/proc/meminfo'):
            m = re.search(r'(?m)^Cached:\s+(\d+)', jsonio.read_text('/proc/meminfo') or '')
            return float(m.group(1)) / 2 ** 20 if m else 0.0
    except (OSError, ValueError):
        pass
    return 0.0


def _mem():
    import psutil
    vm = psutil.virtual_memory()
    return {'TotalGB': vm.total / 2 ** 30, 'AvailGB': vm.available / 2 ** 30}


def cache_flush(wait_min, mem, now, timeout_sec=120):
    """Flush OS file cache via gate.cacheFlush when gate head waits 10+ min and cache >= 25% of RAM (rate-limited)."""
    cmd = str(config.setting('gate.cacheFlush', '') or '').strip()
    if not cmd or wait_min < 10:
        return None
    st = osp.join(paths.kit_path('cache', create=True), 'cache-flush.stamp')
    if osp.exists(st) and (now.timestamp() - osp.getmtime(st)) / 60 < _p('gate.flushEveryMinutes'):
        return None
    if _cache_gb() < 0.25 * float(mem.get('TotalGB') or 0):
        return None
    jsonio.write_atomic(st, stored(now))
    sh = ('pwsh', ['-NoProfile', '-NonInteractive', '-Command', cmd]) if IS_WIN else ('sh', ['-c', cmd])   # ref-ok: gate.cacheFlush is a person's shell command, run as configured
    r = proc.run_exe(sh[0], sh[1], int(timeout_sec))
    if r.timed_out or r.code:
        first = ([x for x in f'{r.err}\n{r.out}'.split('\n') if x.strip()] or [''])[0]
        why = f'timed out after {int(timeout_sec)} s' if r.timed_out else f'exit {r.code}: {first}'
        return flag('WATCH', f'file cache flush failed ({why})', 'Check kit.local.json gate.cacheFlush; the gate keeps waiting for RAM.')
    a0 = float(mem.get('AvailGB') or 0)
    after = a0
    for _ in range(min(5, int(timeout_sec / 2))):
        if after >= a0 + 0.5:
            break
        time.sleep(2)   # a scheduled task flushes after its start returns; param-ok: settle pause
        after = _mem()['AvailGB']
    return flag('INFO', f'auto-fixed: file cache flush: available {round(a0, 1)} -> {round(after, 1)} GB', 'Nothing to do.')


# ---- shared: lease rows, the browser sweep and path keys the moved flags, shells and release use
def _has_playwright():
    import importlib.util
    return importlib.util.find_spec('playwright') is not None


def _browser_sweep(agent, timeout):
    """pokey/lib/browser.py sweep [<agent>]: closes orphan (or that agent's) tabs; stdout = the count."""
    return proc.kit_script('pokey/lib/browser.py', 'sweep', *([agent] if agent else []), timeout=timeout)


def resource_rows(since=None):
    """Yield one status row per resource from leases.jsonl and active phone lease files."""
    held, last = {}, {}
    win = _p('supervise.windowHours')
    now = util.now()
    for o in log.read_log(['leases'], since or datetime.datetime(1970, 1, 2, tzinfo=UTC)):
        r = f"{o.get('kind')}|{o.get('name')}"
        if o.get('event') == 'acquire' and o.get('kind') != 'build' and _min(now, _dt(o.get('at'))) / 60 < win:
            held.setdefault(r, {})[str(o.get('agent'))] = o
            continue
        if o.get('event') != 'down':
            last[r] = o
        held.setdefault(r, {})
        if o.get('event') == 'down':
            held[r].clear()
        else:
            held[r].pop(str(o.get('agent')), None)
    for p in _json_files(paths.kit_path('phones')):
        if p.get('lane') and p.get('agent') != '__stopping__':
            held[f"lane|{p['lane']}"] = {str(p.get('agent')): {'agent': p.get('agent'), 'session': p.get('session'), 'holder': p.get('holder'), 'at': p.get('since'), 'seen': p.get('seen')}}
    from crafty.lib import wt_pool
    label = wt_pool.pool_label
    fmt_last = leases.format_lease_last
    for r, hm in held.items():
        if r.startswith('build|'):
            continue
        hs = list(hm.values())
        live = [h for h in hs if _live({'agent': h.get('agent'), 'session': h.get('session'), 'holder': h.get('holder')})]
        rk, rn = r.split('|', 1)
        seens = [h.get('seen') for h in hs if h.get('seen')]
        quiet = None
        if hs and not live:
            qt = sorted(t for t in (_dt(v) for h in hs for v in (h.get('seen'), h.get('since'), h.get('at')) if v) if t)
            quiet = int(_min(now, qt[-1])) if qt else None
        sinces = sorted(str(h.get('since') or h.get('at')) for h in hs if h.get('since') or h.get('at'))
        yield {'key': r, 'agents': [str(h.get('agent')) for h in hs], 'resource': f"{rk} {label(rk, rn).replace('|', ' ')}",
               'holder': ', '.join(str(h.get('agent')) for h in hs) if hs else 'free', 'since': sinces[0] if sinces else None,
               'seen': 'live now' if live else ((f'{_hm(seens[0])}, ' if seens else '') + 'no live holder' if hs else '—'),
               'used': fmt_last(last.get(r)), 'quiet': quiet}


def resource_table(rows):
    """Format resource status rows as a Markdown table."""
    rows = list(rows or [])
    if not rows:
        return []
    out = ['', '| Resource | Holder | Since | Last seen | Last used |', '|---|---|---|---|---|']
    for r in sorted(rows, key=lambda r: r['resource']):
        out.append(f"| {r['resource']} | {r['holder']} | {_hm(r['since']) if r.get('since') else '—'} | {r['seen']} | {r['used']} |")
    return out


def _norm_path(x):
    """A path compared across callers: absolute, '/' separators, no trailing '/'; case-folded on Windows (_norm_dir: command text)."""
    p = osp.abspath(str(x)).replace('\\', '/').rstrip('/')
    return p.lower() if IS_WIN else p


# ---- page: dashboard data (the server renders; supervise.output)
def dash_url():
    """Return the local dashboard base URL."""
    return f"http://127.0.0.1:{int(_p('dashboard.port'))}/"   # the port kitbag_serve.port_param binds (registry default)


def dash_up():
    """True when the dashboard server answers /health with the pid its state names (a hung server or a reused pid: no)."""
    from _kit.net import server_alive
    st = jsonio.read_json(osp.join(paths.kit_path('cache'), 'dash-server.json')) or {}
    return bool(st.get('port') and st.get('pid')) and server_alive(st, 0.5)


def dash_link(path=''):
    """Return the URL to the sweep's JSON snapshot or dashboard root."""
    return f"{dash_url()}{osp.basename(path) if re.search(r'[.]json$', str(path or '')) else ''}"


def _spawn_serve():
    kb = osp.join(paths.KITLIB, 'bossy', 'kitbag.py')
    proc.spawn_hidden([proc.python_exe(), '-X', 'utf8', kb, 'serve', 'ensure'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


def start_dash_server(spawn=None):
    """Ensure the dashboard server is running (starts detached unless KIT_SERVE=0)."""
    if dash_up():
        return 'up'
    if os.environ.get('KIT_SERVE') == '0':
        return 'off'
    why = (jsonio.read_text(osp.join(paths.kit_path('cache'), 'dash-server.err')) or '').strip()
    try:
        (spawn or _spawn_serve)()
        return f'not started: {why}' if why else 'started'
    except Exception as e:
        return f'not started: {e}'


def health_lines_dash():
    """Health check helper: start the dashboard server when down and report only on failure."""
    r = start_dash_server()
    return [f'dashboard server {r}'] if r.startswith('not started') else None


def supervise_flags_dash(auto_fix=False):
    """Supervise hook: keep the dashboard server up under -AutoFix or raise WATCH on failure."""
    if not auto_fix:
        return None
    r = start_dash_server()
    return [flag('WATCH', f'dashboard server {r}', 'Run kitbag.py serve run and fix what it prints.')] if r.startswith('not started') else None


def supervise_days(prev, now, days=7, stats_from=None):
    """Agents that went wrong a day: crashed ones (their board rows' mark), and leaves with status failed, blocked or error (the calls log)."""
    today = now.astimezone().strftime('%Y-%m-%d')
    cut = stats_from.astimezone().strftime('%Y-%m-%d') if stats_from and stats_from.year > 1970 else '0000-00-00'   # no reset: datetime.min (astimezone: Errno 22)
    kept = {str(p['day']): {'day': str(p['day']), 'final': True, 'failed': p['failed'], 'left': p['left'], 'v': 3}
            for p in prev or [] if p and p.get('final') and p.get('failed') is not None and p.get('left') is not None and int(p.get('v') or 0) >= 3}
    cut_on = {}   # day -> its crashed agents
    for b in util.read_json_files(paths.kit_path('board')):
        if (t := util.parse_at(b.get('crashed'))) and b.get('type') != 'coordinator':
            cut_on.setdefault(t.astimezone().strftime('%Y-%m-%d'), set()).add(f"{b['run']}|{b['agent']}" if b.get('agent') and b.get('run') else str(b.get('session')))
    out = []
    for i in range(days):
        day = (now.astimezone() - datetime.timedelta(days=i)).strftime('%Y-%m-%d')
        if day < cut:
            out.append({'day': day, 'final': False, 'failed': None, 'left': None})
            continue
        if day in kept:
            out.append(kept[day])
            continue
        rec = {'day': day, 'final': day != today, 'failed': None, 'left': None, 'v': 3}
        cf = osp.join(paths.kit_path('audit'), day, 'calls.jsonl')
        if osp.isfile(cf):
            rec['failed'] = rec['left'] = 0
            st_of, who = {}, {}
            for ev in jsonio.read_jsonl(cf, contains='"verb":"board leave"'):
                if ev.get('event') == 'start':
                    m = re.search(r'-Status\s+(\w+)', str(ev.get('args') or ''))
                    st_of[str(ev.get('pid'))] = m[1] if m else 'done'
                    continue
                if ev.get('event') != 'end' or str(ev.get('rc')) not in ('0', 'exit'):
                    continue
                wk = f"{ev['run']}|{ev['agent']}" if ev.get('agent') and ev.get('run') else f"pid {ev.get('pid')}"
                bad = st_of.get(str(ev.get('pid'))) in ('failed', 'blocked', 'error')
                if bad and who.get(wk) != 'bad':
                    rec['failed'] += 1
                if wk not in who:
                    rec['left'] += 1
                if bad or wk not in who:
                    who[wk] = 'bad' if bad else 'ok'
            rec['failed'] += len({w for w in cut_on.get(day) or () if who.get(w) != 'bad'})
        out.append(rec)
    return out


def supervise_series(lines, prev):
    """Compute each drive's free space and fill rate from disk lines and storage samples."""
    def thin(vals, n=48):
        vals = list(vals)
        if len(vals) <= n:
            return vals
        step = len(vals) / n
        return [vals[int(i * step)] for i in range(n)]
    seen, disks = set(), []
    from bossy.lib import storage
    for l in lines or []:
        m = DISK_RX.match(str(l))
        if not m or m[1] in seen:
            continue
        dv = m[1]
        seen.add(dv)
        try:
            tot = round(shutil.disk_usage(dv if dv.endswith(('\\', '/')) else dv + os.sep).total / 2 ** 30, 1)
        except OSError:
            tot = None
        sm = list(storage.storage_samples(dv, 480))
        h1 = None
        if sm:
            ago = [s for s in sm if sm[-1]['t'] - 5400 <= s['t'] <= sm[-1]['t'] - 3600]
            if ago:
                h1 = round(sm[-1]['free'] - ago[-1]['free'], 1)
        disks.append({'drive': dv, 'at': stored(), 'free': float(m[2]), 'rate': float(m[3]), 'h1': h1, 'total': tot, 'series': thin(s['free'] for s in sm)})
    if not disks:
        hb = 2 * leases.sweep_minutes()
        disks = [d for d in ((prev or {}).get('disks') or []) if d and d.get('at') and _min(util.now(), _dt(d['at'])) <= hb]
    return {'disks': disks}


def supervise_now(lines, grace_minutes=10.0):
    """Extract current dashboard tile values from sweep output lines."""
    o = {'wfr': [], 'run': 0, 'done': 0, 'total': None, 'stale': [], 'mem': None, 'avail': None, 'gr': None, 'gq': None, 'gw': None,
         'seats': None, 'seatsMax': None, 'disks': [], 'secs': None, 'slow': ''}
    num = lambda s: float(str(s).replace(',', '.'))
    for l in (str(x) for x in lines or []):
        m = re.match(r'^workflow (\S+): (\d+) agents, (\d+) finished, (\d+) running', l)
        if m:
            o['wfr'].append({'id': m[1], 'run': int(m[4]), 'done': int(m[3]), 'total': int(m[2])})
            o['total'] = (o['total'] or 0) + int(m[2])
            o['done'] += int(m[3])
            o['run'] += int(m[4])
            continue
        m = re.match(r'^\s+(.+?)\s+idle (\d+) min$', l)
        if m:
            if float(m[2]) > grace_minutes:
                o['stale'].append(f'{m[1]} {m[2]} min')
            continue
        m = re.match(r'^memory: (\d+)% used, ([\d.,]+) GB available', l)
        if m:
            o['mem'], o['avail'] = int(m[1]), num(m[2])
            continue
        m = re.match(r'^gate: (\d+) running .*, (\d+) queued, longest wait (\d+) min', l)
        if m:
            o['gr'], o['gq'], o['gw'] = int(m[1]), int(m[2]), int(m[3])
            continue
        m = re.match(r'^qa seats: (\d+) taken(?: of (\d+))?', l)
        if m:
            o['seats'] = int(m[1])
            if m[2]:
                o['seatsMax'] = int(m[2])
            continue
        m = DISK_RX.match(l)
        if m and m[1] not in [d['drive'] for d in o['disks']]:
            o['disks'].append({'drive': m[1], 'free': num(m[2]), 'rate': num(m[3]), 'ttf': num(m[4]) if m[4] else None})
            continue
        m = re.match(r'^slowest: (.+?)(?:, |$)', l)
        if m:
            o['slow'] = m[1]
            continue
        m = re.match(r'^sweep: (\d+) s', l)
        if m:
            o['secs'] = int(m[1])
    return o


def claude_sessions(procs):
    """bossy sessions.process_sessions on this sweep's process snapshot (sweep_procs rows as os_.sys_procs rows)."""
    rows = [{'Id': p['pid'], 'ParentId': p['ppid'], 'Name': p['name'], 'CommandLine': p['cmd'], 'Path': '', 'WorkingSet': p.get('ws') or 0,
             'Created': p.get('created')} for p in procs]
    from bossy.lib import sessions
    return sessions.process_sessions(rows)


def _try(errs, name, fn, default=None):
    try:
        return fn()
    except Exception as e:
        if errs is not None:
            errs.append(f'{name}: {e}')
        return default


def write_supervise_html(d, sweep_lines, nxt, flags=None):
    """Render and write `supervise-report.json` and changed section files on the heavy tier; return page path or '' with WATCH on error."""
    try:
        from bossy.lib import dash_live, os_timer, outcomes, session_history, settings_edit, supervise_report, supervise_stats, testplan, thoughts, usage as usage_mod
        from crafty.lib import wt_pool
        rk ={'ACT': 0, 'WATCH': 1, 'INFO': 2}
        at = d['at']
        pj = re.sub(r'\.[^.\\/]*$', '', paths.kit_path('supervise-report', create=True)) + '.json'
        page = dash_live.dash_shell()
        prior = dash_live.read_dash_json(pj) or {}
        fl = sorted(list(d.get('flags') or []) + [flag('INFO', x, '') for x in d.get('info') or [] if x], key=lambda f: rk.get(str(f.get('level')), 3))
        fixed_n = sum(1 for f in fl if f.get('level') == 'INFO' and str(f.get('what')).startswith('auto-fixed:'))
        hist = ([{'at': stored(at), 'flags': [{'level': f['level'], 'what': f['what']} for f in d.get('flags') or [] if f.get('level') != 'INFO'],
                  'active': supervise_report.active(d.get('rows')), 'fixed': fixed_n}] + [h for h in prior.get('history') or [] if h])[:int(_p('supervise.historySweeps'))]
        pst = prior.get('stats') or {}
        serr = []
        series = _try(serr, 'series', lambda: supervise_series(list(sweep_lines) + [f.get('what') for f in fl], pst), {'disks': []})
        now_t = _try(serr, 'now', lambda: supervise_now(sweep_lines, _p('idle.graceMinutes')))
        if now_t and not now_t['disks']:   # storage skipped this sweep: the last disk values
            now_t['disks'] = [{'drive': x['drive'], 'free': x['free'], 'rate': x['rate'], 'ttf': None} for x in series['disks'] if x]
        days_keep = _p('supervise.statsDays')
        samples = [s for s in pst.get('live') or [] if s and s.get('at') and (at - _dt(s['at'])).total_seconds() / 86400 < days_keep and _dt(s['at']) < at]
        if len(samples) >= 2 and _min(_dt(samples[-1]['at']), _dt(samples[-2]['at'])) < leases.sweep_minutes():
            samples = samples[:-1]
        from _kit import host
        repos = _try(serr, 'repos', lambda: host.repo_sweep())
        if now_t:
            rs = {str(r['name']): {'gb': r.get('gb'), 'by': str(r.get('by') or '')} for r in d.get('resources') or [] if r.get('name')}
            rsw = [r for r in (repos or {}).get('repos') or [] if r]
            samples.append({'at': stored(at), 'run': now_t['run'], 'mem': now_t['mem'], 'gq': now_t['gq'], 'gw': now_t['gw'], 'seats': now_t['seats'], 'secs': now_t['secs'],
                            'br': sum(int(r.get('branches') or 0) for r in rsw) if rsw else None, 'wt': sum(int(r.get('worktrees') or 0) for r in rsw) if rsw else None,
                            'rp': {str(r['repo']): [int(r.get('branches') or 0), int(r.get('worktrees') or 0)] for r in rsw if r.get('repo')} if rsw else None,
                            'disks': {x['drive']: x['free'] for x in now_t['disks']}, 'res': rs})
        stats_from = _try(serr, 'cutoff', lambda: usage_mod.stats_cutoff())
        at_n = supervise_stats.dt(at)   # supervise_stats compares naive local times (its dt()); no reset (datetime.min): None
        sf_n = supervise_stats.dt(stats_from) if stats_from and stats_from.year > 1970 else None
        dlive = _try(serr, 'live', lambda: dash_live.dash_live(), {}) or {}
        usage = dlive.get('usage')
        st = {'keepFree': d.get('keepFree'), 'usage': usage, 'repos': repos,
              'sync': _try(serr, 'repo sync', lambda: list(wt_pool.repo_sync_state()), []),
              'days': _try(serr, 'days', lambda: supervise_days(pst.get('days'), at, stats_from=stats_from), []),
              'disks': series['disks'], 'now': now_t, 'live': samples,
              'paramDays': _try(serr, 'param days', lambda: list(supervise_stats.param_days(at_n)), []),
              'params': _try(serr, 'params', lambda: _params_rows(), [])}
        st['settings'] = _try(serr, 'settings', lambda: settings_edit.supervise_settings(st['params']))

        def kitbag_json(args, ok_max, name):
            r = proc.kit_script('bossy/kitbag.py', *args, timeout=120)
            if r.code > ok_max:
                raise RuntimeError(f'{name} exit {r.code}: {r.err.strip()}')
            return json.loads(r.out)
        st['setx'] = _try(serr, 'settings', lambda: kitbag_json(['settings', 'dash', '--json'], 0, 'settings dash'))   # page only
        st['tests'] = _try(serr, 'kit tests', lambda: kitbag_json(['tests', 'stats', '--json'], 1, 'tests stats'))
        keep = ('tag', 'why', 'role', 'who', 'run', 'kind', 'tokens', 'what', 'runs')
        st['waste'] = _try(serr, 'waste', lambda: [{k: w.get(k) for k in keep} for w in usage_mod.waste_items(list(usage_mod.context_steps(usage)))], [])
        st['gate'] = _try(serr, 'gate', lambda: supervise_stats.gate_stats(at_n, list(d.get('resources') or []), stats_from=sf_n))
        st['waits'] = _try(serr, 'waits', lambda: supervise_stats.lease_waits(at_n, stats_from=sf_n))
        st['qa'] = _try(serr, 'qa', lambda: outcomes.qa_days(at, stats_from=stats_from))
        st['plan'] = _try(serr, 'plan', lambda: testplan.plan_days(at))
        st['cpu'] = _try(serr, 'cpu', lambda: supervise_stats.update_cpu_stats(pst.get('cpu'), at, list(d.get('shells') or []), list(d.get('resources') or [])), pst.get('cpu'))

        def writes():
            wc = jsonio.read_json(osp.join(paths.kit_path('cache'), 'supervise-writes.json')) or {}
            if not wc.get('at'):
                return None
            hist_rows = list(jsonio.read_jsonl(paths.kit_path('disk-writes')))
            from bossy.lib import supervise_stats
            return supervise_stats.write_view(list(wc.get('samples') or []), hist_rows, at_n)
        st['writes'] = _try(serr, 'writes', writes)
        st['flagHours'] = _try(serr, 'flag hours', lambda: supervise_stats.update_flag_hours(pst.get('flagHours'), at, fl), list(pst.get('flagHours') or []))
        os_next = _try(serr, 'os next', lambda: stored(os_timer.next_sweep(at)))
        sx = _try(serr, 'sessions', lambda: claude_sessions(sweep_procs()), {}) or {}   # the sweep's one snapshot: the live sessions (Runs map rows, the supervising line)
        j = {'at': stored(at), 'next': nxt, 'osNext': os_next, 'flags': fl, 'agents': list(d.get('rows') or []), 'boardLive': dlive.get('boardLive'), 'mem': d.get('mem'),
             'agentsLive': _try(serr, 'live agents', lambda: thoughts.at_work(dlive.get('boardLive') or [])),
             'keepFree': d.get('keepFree'), 'info': list(d.get('info') or []),
             'resources': list(d.get('resources') or []), 'sessions': list(sx.get('sessions') or []), 'shells': list(d.get('shells') or []), 'claude_other': list(sx.get('other') or []),
             'sessionHistory': _try(serr, 'session history', lambda: session_history.history(at)), 'history': hist, 'stats': st}
        # a failed source keeps its last data or none: the sweep says which, never a silent stale section
        if serr:
            st['errs'] = serr
            w2 = flag('WATCH', f"dashboard data not updated this sweep: {'; '.join(serr)}", 'Fix the named source (bossy/lib/supervise_stats.py); its section shows its last data.')
            fl.append(w2)   # j holds this list
            d['flags'] = list(d.get('flags') or []) + [w2]
            if isinstance(flags, list):
                flags.append(w2)
        dash_live.write_dash_json(pj, j)
        dash_live.write_dash_files(j, osp.dirname(pj))   # changed files only
        return page
    except Exception as e:
        import traceback
        tb = traceback.extract_tb(e.__traceback__)
        e = f"{e} (at {', '.join(f'{osp.basename(t.filename)}:{t.lineno}' for t in tb[-3:])})"   # the page and WATCH name the failing line
        w = flag('WATCH', f'supervise page failed: {e}', 'Fix kitlib/bossy/lib/supervise_resources.py write_supervise_html.')
        d['flags'] = list(d.get('flags') or []) + [w]
        if isinstance(flags, list):
            flags.append(w)
        try:   # a failed build never leaves the last good page passing for this sweep; the script: at an address with a #tab the meta tag only jumps
            import html
            from bossy.lib import dash_live   # a library before it in the list may be the one that failed
            ep = dash_live.dash_shell()
            os.makedirs(osp.dirname(ep), exist_ok=True)
            jsonio.write_atomic(ep, f"<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=30><script>setTimeout(function(){{location.reload()}},30000)</script><title>Supervisor</title><body style='font:14px system-ui;padding:20px'><h1>Supervisor page failed</h1><p>{html.escape(datetime.datetime.now().strftime('%Y-%m-%d %H:%M') + ': ' + str(e))}</p><p>The sweep's flags and report still ran; the next sweep rebuilds this page, which looks for it every 30 s.</p>")
        except Exception:
            pass
        return ''


def _params_rows():
    """The learned params' rows: param show -Json, source = approved | state (· config source)."""
    from _kit import params
    apv = (params.read_params() or {}).get('approved') or {}
    from bossy.lib import outcomes
    rows = json.loads(outcomes.param_verb('show', json_=True) or '[]')
    iso = outcomes.outcome_iso
    out = []
    for r in rows:
        ctx = '' if r.get('ctx') == '_' else str(r.get('ctx') or '')
        src = 'approved' if (f"{r['key']}|{ctx}" in apv or f"{r['key']}|" in apv) else str(r.get('state') or '')
        if not re.match(r'^(default|learned|pin$)', str(r.get('source') or '')):
            src += f" · {r.get('source')}"
        out.append({'key': r['key'], 'ctx': r.get('ctx'), 'value': r.get('effective'), 'source': src,
                    'learned': r.get('learned') if r.get('learned') is not None and r.get('learned') != r.get('effective') else '',
                    'default': r.get('default'), 'changed': iso(r.get('changed')), 'why': r.get('why')})
    return out


# ---- lines: board show and start -List
def board_lines_resources():
    """Format active QA seats, kit test slots and local-env leases for board show."""
    from _kit import test_slots
    out = test_slots.lines()
    for o in _json_files(osp.join(paths.kit_path('qa-seats'), 'seats')):
        out.append(f"  seat: {o.get('agent')} {o.get('kind')} {o.get('need')} GB since {o.get('since')}{' (holder gone)' if util.holder_alive(o) is False else ''}")
    for ev in local_env_status():
        for l in (x for x in ev.get('leases') or [] if x):
            out.append(f"  lease: {ev.get('env')} {l.get('agent')} on {', '.join(map(str, l.get('services') or []))} {'until ' + str(l['until']) if l.get('until') else 'while live'}")
    return out


def local_env_status():
    """Query local environment status via envy status -Json."""
    if not kit_cmd('local'):
        return []
    r = run_cmd('local', ['status', '-Json'], 60)
    try:
        v = json.loads(r.out)
    except ValueError:
        return []
    return v if isinstance(v, list) else [v] if isinstance(v, dict) else []


def lease_lines_resources():
    """Report env and phone leases whose holder process is no longer live."""
    out = []
    for ev in local_env_status():
        for l in (x for x in list(ev.get('leases') or []) + list(ev.get('holds') or []) if x and x.get('graceLeft') is not None):
            a = l.get('agent') or l.get('who')
            out.append(f"== LEASE {ev.get('env')} {a} [{','.join(map(str, l.get('services') or []))}]: no live holder, ends in {l['graceLeft']} min (now: envy.py release|unhold -Env {ev.get('env')} -Agent {a})")
    for o in _json_files(paths.kit_path('phones')):
        name = osp.splitext(osp.basename(o['_file']))[0]
        ls = {o.get('agent'): o} if o.get('lane') else {**(o.get('leases') or {}), **(o.get('holds') or {})}
        for k, v in ls.items():
            if k not in ('__stopping__', 'manual') and not _live(v if isinstance(v, dict) else {}):
                hint = f'phoney.py release -Agent {k}' if o.get('lane') else f'envy.py release|unhold -Env {name} -Agent {k}'
                out.append(f"== LEASE {name} {k} [{','.join(map(str, (v or {}).get('services') or []))}]: no live holder, ends after idle.graceMinutes (now: {hint})")
    return out


# ---- origin: the kit origin's default branch (kitBranch, else origin/HEAD): no force push or delete, direct push on
def set_origin_protection():
    """Protect configured origin kit branches (excluding product repos) and return status lines."""
    from _kit import host
    kit = paths.KIT_DIR
    saved = {k: os.environ.get(k) for k in ('GITLAB_HOST', 'GH_HOST')}
    git = lambda *a: proc.run_exe('git', ['-C', kit, *a], 30)
    url = git('remote', 'get-url', 'origin').out.strip()
    m = re.match(r'^(?:\w+://)?(?:[^@/]+@)?(?P<h>[^/:\\]{2,})(?::\d+)?[:/](?P<r>[^:\\]+?)(?:\.git)?/?$', url)
    lines = []
    try:
        if not m:
            lines = ['origin failed: no origin remote with a host']
        else:
            h, repo = m['h'], m['r']
            t = host.host_kind(h)
            if t == 'gitlab':
                os.environ['GITLAB_HOST'] = h
            elif t == 'github':
                os.environ['GH_HOST'] = h
            kb = str(config.setting('kitBranch', '') or '').strip() or re.sub(r'^origin/', '', git('symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD').out.strip())
            if not kb:
                lines.append('failed: no origin/HEAD (git remote set-head origin -a) and no kitBranch in kit.local.json')
            else:
                if git('rev-parse', '--verify', '-q', f'refs/remotes/origin/{kb}').code:
                    lines.append(f'{kb} failed: origin/{kb} not fetched (git fetch origin)')
                else:
                    try:
                        r = host.invoke('branch.protect', {'type': t, 'repo': repo, 'branch': kb}, no_memo=True)
                    except Exception as e:
                        r = f'failed: {e}'
                    lines.append(f"{kb} {r if r else f'failed: set it by hand on {h}/{repo} (force push off, deletion off, direct push on)'}")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    jsonio.write_atomic(paths.kit_path('kit-protect', create=True), '\n'.join(lines) + '\n')
    return [f'protect: {l}' for l in lines]


# ---- moved: flags, shells, release and cleanup, pause and the page HTML now in their own modules, loaded on first use (no import cycle)
_MOVED = {
    'bossy.lib.supervise_flags': (
        'GATE_GO_ON_MIN', '_TRACK_NO_MRS', '_tree_gb', 'browser_gb', 'deny_who', 'gate_queue_flags', 'guard_rule',
        'land_log_gone', 'left_out_link', 'no_mrs', 'pause_flags', 'prior_foreign', 'qa_left_out_flags', 'qa_question_flags',
        'qa_run_held', 'run_live', 'set_flag_age', 'still_in_test', 'stuck_flags', 'supervise_flags_kit_todo',
        'supervise_flags_prior', 'supervise_guard_resources', 'unread_mrs_flag', 'untracked_mr_flag', 'wasted_trips'
    ),
    'bossy.lib.supervise_shells': (
        'POLL_RX', 'SHELL_CALL', '_PRE', '_claude_call', '_iso', '_kill_shell', '_transcript_root', 'agent_cli',
        'agent_shells', 'find_shell_transcripts', 'shell_command', 'shell_dir', 'shell_owner', 'shell_short', 'shell_sweep',
        'stop_left_shells', 'supervise_guard_shells'
    ),
    'bossy.lib.release_cleanup': (
        '_SCRATCH_TREE', '_cn', 'agent_builds', 'cleanup_agent_dirs', 'cleanup_locks', 'cleanup_resources',
        'cleanup_task_files', 'release_agent', 'scratch_trees', 'stop_agent_builds', 'supervise_flags_scratch'
    ),
    'bossy.lib.stop': ('_stop_claim', '_stop_signals', 'close_finished_runs', 'journal_finished', 'stop_learn', 'update_self_holder'),
    'bossy.lib.dash_page': (
        'board_shown', 'coord_day_row', 'format_supervise_html', '_l', 'merge_folds', 'PAGE_CSS', 'page_helpers',
        'PAGE_JS', 'PageHelpers', '_run_pages', '_settings_html', 'signals_per_day', '_SUB_FOLD', '_sx_call'
    ),
}


def __getattr__(name):
    """old `supervise_resources.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
