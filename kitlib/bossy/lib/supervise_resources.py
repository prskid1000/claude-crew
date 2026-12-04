"""Supervise resources (port of bossy/lib/supervise_resources.py): the machine's shared resources for bossy.py: build gate
holders and queue, repeated build failures, the file cache flush (gate.cacheFlush), phone / slot / env leases, QA seats and claims,
test browsers, idle daemons (cleanup.idleDaemons), the RAM rows of the supervise report, agents' background shells (ORPHAN /
STALLED, -AutoFix kills, never a shell whose agent holds or waits in the land queue), the dashboard data (write_supervise_html),
seats and leases in board show and recover, release (every lease of an agent), launch (self holder, stop-learn, pause release),
pause / pause -Status and its finisher, finished runs closed, the kit origin's branch protection.
Hooks (bossy.lib.hooks) take keywords: auto_fix, sw (bossy.lib.supervise.Sweep: now epoch, state, board_active, deadline), quiet;
cleanup hooks take ctx (now, dry_run, actions list, gone(path, why), old(path, hours)). They return lines and flag dicts.
Not ported here: Format-KitSuperviseHtml + Get-KitSupervisePageCss (the page renderer, L700-1144 of the ps1): it renders the
cards of supervise-stats / usage / task-clock / settings-edit by dynamic scope; write_supervise_html hands the json to
dash_live.write_dash_files, which renders once that renderer is ported.
Usage: imported by bossy.lib.supervise, bossy.lib.hooks and bossy.py verbs (release, pause) (no CLI).
Exit codes: none (library; start_pause / show_pause return (lines, code)).
Sections: L28 helpers · L175 land · L208 reap · L224 builds · L313 supervise · L1011 shells · L1445 page · L2769 release ·
  L2890 lines · L2931 cleanup · L3066 launch · L3179 pause · L3456 origin · L3498 page assets
"""
import datetime, glob, json, os, re, shutil, subprocess, sys, time
import os.path as osp

from _kit import config, jsonio, log, paths, proc
from bossy.lib import util

LAND_LOCK = 'kit-land'   # lib/kit_admin.py $KitLandLock
IS_WIN = os.name == 'nt'
MSG_KINDS = ('note', 'hold', 'dispute', 'rule', 'rollback', 'report', 'pause')   # board msg schema {kind, to, text, ref}


# ---- helpers: time, params, cross-area calls, kit commands, process snapshot
UTC = datetime.timezone.utc


def _dt(v):
    return util.parse_at(v)


def _now(sw=None):
    return datetime.datetime.fromtimestamp(sw.now, UTC) if sw is not None and getattr(sw, 'now', None) else util.now()


def _min(a, b):
    """Minutes from b to a (datetimes, naive = local: sweep.dt); a large number when b is missing."""
    a, b = _dt(a), _dt(b)
    return (a - b).total_seconds() / 60 if a and b else 1e9


def _stamp(t=None):
    return paths.kit_stamp('stored', t or util.now())


def _p(key, default=None):
    return util.fparam(key, default)


def _hm(v, fmt='%H:%M'):
    t = _dt(v)
    return t.astimezone().strftime(fmt) if t else ''


def _need(target):
    return util.need(target)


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
    """$KitCmd.<name> as an argv: python -X utf8 the skill's .py entry, [] when absent (orch bossy, dev crafty, local envy,
    swarm phoney, qa pokey)."""
    skill = {'orch': 'bossy', 'dev': 'crafty', 'local': 'envy', 'swarm': 'phoney', 'qa': 'pokey'}.get(name, name)
    py = osp.join(paths.KITLIB, skill, f'{skill}.py')
    return [proc.python_exe(), '-X', 'utf8', py] if osp.isfile(py) else []


def kit_cmd_text(name):
    """The command as hint text (the entry's path)."""
    skill = {'orch': 'bossy', 'dev': 'crafty', 'local': 'envy', 'swarm': 'phoney', 'qa': 'pokey'}.get(name, name)
    return osp.join(paths.KITLIB, skill, f'{skill}.py')


def run_cmd(name, args, timeout=180):
    argv = kit_cmd(name)
    if not argv:
        return proc.ExeResult(127, '', f'{name}: no entry')
    return proc.run_exe(argv[0], argv[1:] + list(args), timeout)


_PROCS = {}


def sweep_procs(fresh=False):
    """Get-KitSweepProcs: one process snapshot per sweep: [{pid, ppid, name, cmd, created (aware), ws (bytes), cpu (s)}]."""
    if fresh or 'all' not in _PROCS:
        import psutil
        out = []
        for p in psutil.process_iter(['pid', 'ppid', 'name', 'cmdline', 'create_time', 'memory_info', 'cpu_times']):
            i = p.info
            try:
                ct = i.get('cpu_times')
                out.append({'pid': i['pid'], 'ppid': i.get('ppid') or 0, 'name': i.get('name') or '',
                            'cmd': subprocess.list2cmdline(i.get('cmdline') or []) if IS_WIN else ' '.join(i.get('cmdline') or []),
                            'created': datetime.datetime.fromtimestamp(i['create_time'], UTC) if i.get('create_time') else None,
                            'ws': (i.get('memory_info').rss if i.get('memory_info') else 0), 'cpu': (ct.user + ct.system) if ct else None})
            except (TypeError, AttributeError):
                continue
        _PROCS['all'] = out
    return _PROCS['all']


def _json_files(d, pattern='*.json'):
    return util.read_json_files(d, pattern)


def _read(f):
    return jsonio.read_json(f)


def gate_ledger():
    """Get-KitGateLedger (_kit.gate, area core): the ledger folder."""
    fn = util._core('gate', 'gate_ledger')
    return fn() if fn else paths.kit_path('build-gate')


def lock_state():
    fn = util._core('gate', 'lock_state')
    return fn() if fn else (jsonio.read_json(paths.kit_path('locks'), {}) or {})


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
    """Test-KitLive (_kit.leases, area core)."""
    fn = util._core('leases', 'live')
    if fn:
        return fn(o)
    h = util.holder_alive(o) if o.get('holderPid') else None
    if h is not None:
        return h
    a = str(o.get('agent') or '')
    return any(e.get('agent') == a and e.get('status') != 'left' and util.holder_alive(e) is not False
               for e in _json_files(paths.kit_path('board'))) if a else False


def _update_lease(o):
    """Update-KitLease (_kit.leases): True while a holder lives or its grace runs (graceLeft / graceMin set)."""
    return _need('_kit.leases:update_lease')(o)


# ---- land: who holds or waits in the land queue (<state>/runtimes/locks.json {held: {lock: entry}, waiting: [entry]})
def land_line(state=None):
    """The land queue's entries, holder first: [{agent | holder, session, dir, ...}] (lib/kit_admin.py Get-KitLandLine)."""
    st = state if isinstance(state, dict) else (jsonio.read_json(paths.kit_path('locks'), {}) or {})
    held = (st.get('held') or {}) if isinstance(st.get('held'), dict) else {}
    out = [held[LAND_LOCK]] if isinstance(held.get(LAND_LOCK), dict) else []
    out += sorted((w for w in (st.get('waiting') or []) if isinstance(w, dict) and w.get('lock') == LAND_LOCK), key=lambda w: str(w.get('at') or ''))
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
    return re.sub(r'(^|[\s"\'=(;&|<>`:{,])/([a-z])/', r'\1\2:/', str(s or '').replace('\\', '/').lower())


def held_dirs(board, state=None):
    """Worktrees a shell must keep: land queue entries' dir and live board rows' worktrees (a subagent's shell often has no
    board row of its own: its name and session do not match the land entry)."""
    ds = [e.get('dir') for e in land_line(state)]
    ds += [w for b in board if b.get('status') != 'left' and util.holder_alive(b) is not False for w in (b.get('worktrees') or [])]
    return {_norm_dir(d).rstrip('/') for d in ds if d and len(str(d)) > 3}


# ---- reap: may -AutoFix kill this orphan shell?
def reap_ok(owner, land=None, pid=None, made=None, cmd='', dirs=()):
    """owner: Get-KitShellOwner's {name, session?, finished, live}; False when its agent (name or session) is in the land queue,
    its command works in a held worktree (held_dirs), or the shell's pid is no longer the process that started at `made`
    (a reused PID: never the same shell)."""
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
    """Get-KitBuildFailures: keys with 3 failed builds in a row -> {key, who}, unless 60+ min old, agent gone or green since."""
    out = []
    for k, rows in (hist or {}).items():
        last = list(rows or [])[-3:]
        if len(last) != 3 or any(x.get('ok') for x in last) or not last[-1].get('at') or _min(now, _dt(last[-1]['at'])) >= minutes:
            continue
        fail_at, d = _dt(last[-1]['at']), k.split('|', 1)[-1]
        ends = [e for e in log_rows if e.get('event') == 'end' and e.get('at')]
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


def send_builds_rule(owner, n, mx, now):
    """Send-KitBuildsRule: over gate.buildsPerHour: the batching rule to that owner's inbox, once per gate.ruleEveryMinutes."""
    sr = 'crafty.lib.supervise_report'
    if not _need(f'{sr}:board_agent')(owner):
        return None
    f = _need(f'{sr}:inbox_file')(owner)
    last = None
    if osp.isfile(f):
        for line in open(f, encoding='utf-8', errors='replace'):
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if str(o.get('ref')) == 'gate.buildsPerHour':
                last = o
    if last and _min(now, _dt(last.get('at'))) < _p('gate.ruleEveryMinutes'):
        return f"sent {_hm(last.get('at'))}"
    _need(f'{sr}:send_board_msg')('supervise', owner, f'{n} gated builds in the last hour (gate.buildsPerHour {mx}): batch your fixes into one rebuild; only the changed module and named tests (-Tests); a flaky test rerun alone; no build per small edit (crafty SKILL.md Rules, Builds)', 'rule', 'gate.buildsPerHour')
    return f"sent {now.astimezone().strftime('%H:%M')}"


def _cache_gb():
    try:
        if os.name == 'nt':
            r = proc.run_exe('powershell', ['-NoProfile', '-Command', '(Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory).SystemCacheResidentBytes'], 30)   # ref-ok: the OS's built-in shell for one CIM query
            return float(r.out.strip() or 0) / 2 ** 30
        if osp.exists('/proc/meminfo'):
            m = re.search(r'(?m)^Cached:\s+(\d+)', open('/proc/meminfo').read())
            return float(m.group(1)) / 2 ** 20 if m else 0.0
    except (OSError, ValueError):
        pass
    return 0.0


def _mem():
    import psutil
    vm = psutil.virtual_memory()
    return {'TotalGB': vm.total / 2 ** 30, 'AvailGB': vm.available / 2 ** 30}


def cache_flush(wait_min, mem, now, timeout_sec=120):
    """Invoke-KitCacheFlush: gate head waited 10+ min, file cache 25%+ of RAM: run gate.cacheFlush, max once per gate.flushEveryMinutes."""
    cmd = str(config.setting('gate.cacheFlush', '') or '').strip()
    if not cmd or wait_min < 10:
        return None
    st = osp.join(paths.kit_path('cache', create=True), 'cache-flush.stamp')
    if osp.exists(st) and (now.timestamp() - osp.getmtime(st)) / 60 < _p('gate.flushEveryMinutes'):
        return None
    if _cache_gb() < 0.25 * float(mem.get('TotalGB') or 0):
        return None
    with open(st, 'w', encoding='utf-8') as fh:
        fh.write(_stamp(now))
    r = proc.run_exe('pwsh', ['-NoProfile', '-NonInteractive', '-Command', cmd], int(timeout_sec))   # ref-ok: gate.cacheFlush is a person's shell command, run as configured
    if r.timed_out or r.code:
        first = ([x for x in f'{r.err}\n{r.out}'.split('\n') if x.strip()] or [''])[0]
        why = f'timed out after {int(timeout_sec)} s' if r.timed_out else f'exit {r.code}: {first}'
        return flag('WATCH', f'file cache flush failed ({why})', 'Check kit.local.json gate.cacheFlush; the gate keeps waiting for RAM.')
    a0 = float(mem.get('AvailGB') or 0)
    after = a0
    for _ in range(min(5, int(timeout_sec / 2))):
        if after >= a0 + 0.5:
            break
        time.sleep(2)   # a scheduled task flushes after its start returns
        after = _mem()['AvailGB']
    return flag('INFO', f'auto-fixed: file cache flush: available {round(a0, 1)} -> {round(after, 1)} GB', 'Nothing to do.')


# ---- supervise: resource flags and report rows
def run_live(d, records):
    """Test-KitRunLive: a holder lives, or its folder got a .jsonl write within supervise.stuckMinutes."""
    if any(r and util.holder_alive(r) is True for r in records or []):
        return True
    q = time.time() - 60 * _p('supervise.stuckMinutes')
    return bool(d) and any(osp.getmtime(f) > q for f in glob.glob(osp.join(glob.escape(str(d)), '*.jsonl')))


def stuck_flags(rows, now, stuck_min):
    """Get-KitStuckFlags: STUCK rows (agents and steps): WATCH, ACT from 3x the threshold."""
    big = sys.maxsize
    for r in rows or []:
        if r.get('state') != 'STUCK' or r.get('left'):
            continue
        m = int(_min(now, _dt(r.get('last')))) if r.get('last') else big
        age = f'{m} min' if m < big else None
        nxt = re.sub(r'^.*; resume it or ', '', str(r.get('next') or ''))
        yield flag('ACT' if m >= 3 * stuck_min else 'WATCH', f"STUCK {r.get('name')} ({r.get('task')}): no progress for {age or 'its whole run'}, nothing it waits on",
                   f'Read its transcript tail; resume it with RESUME_BRIEF or {nxt}.', kind='STUCK', who=f"{r.get('name')} ({r.get('task')})", age=age,
                   problem=f"no progress{' for its whole run' if m == big else ''}, nothing it waits on")


def qa_run_held(run):
    """A QA run with a live holder: a board row (not left / crashed) or a launch record naming it whose holder process lives."""
    leaf = lambda p: re.split(r'[\\/]', str(p or '').rstrip('\\/'))[-1]
    for b in _json_files(paths.kit_path('board')):
        if b and b.get('status') not in ('left', 'crashed') and run in (str(b.get('run') or ''), leaf(b.get('runDir'))) and util.holder_alive(b) is not False:
            return True
    for lr in _json_files(paths.kit_path('launches')):
        if lr and not lr.get('done') and leaf(lr.get('runDir')) == run and util.holder_alive(lr) is True:
            return True
    return False


def qa_question_flags(now=None, held=None):
    """Get-KitQaQuestionFlags: a tester's question in <qa-runs>/<run>/lead-notes.md with no later line of its code, older than
    qa.questionWatchMinutes; only for a run with a live holder (coordinator 2026-12-04: a stopped run's open question reached the
    owner as live); held(run) -> bool, default qa_run_held."""
    now = _dt(now) or util.now()   # the sweep passes a naive local time: aware, like the file times
    held = held or qa_run_held
    seen = {}
    after, win = _p('qa.questionWatchMinutes'), _p('supervise.windowHours')
    root = paths.kit_path('qa-runs')
    for nf in sorted(glob.glob(osp.join(glob.escape(root), 'lead-notes.md')) + glob.glob(osp.join(glob.escape(root), '*', 'lead-notes.md'))):
        mt = datetime.datetime.fromtimestamp(osp.getmtime(nf)).astimezone()
        if (now - mt).total_seconds() > win * 3600:
            continue
        ls = []
        for line in open(nf, encoding='utf-8', errors='replace').read().splitlines():
            m = re.match(r'^- (\d\d):(\d\d) (\S+?): (.+)$', line)
            if m:
                ls.append({'t': mt.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(hours=int(m[1]), minutes=int(m[2])), 'c': m[3], 'x': m[4].strip()})
        for i, q in enumerate(ls):
            if not q['x'].endswith('?') or any(x['c'] == q['c'] for x in ls[i + 1:]):
                continue
            age = (now - q['t']).total_seconds() / 60
            if age < 0:
                age += 1440   # a line from before midnight
            if age < after:
                continue
            d = osp.dirname(nf)
            run = osp.basename(d)
            if run not in seen:
                seen[run] = bool(held(run))
            if not seen[run]:   # no live holder: nobody can answer it; dropped
                continue
            yield flag('WATCH', f"QA QUESTION · {run} {q['c']}: {q['x']}", f"Answer it: pokey.py lead-notes add -RunDir {d} -Code {q['c']} -Text '<answer>'",
                       kind='QA QUESTION', who=f"{run} {q['c']}", age=f'{int(age)} min', problem=q['x'])


def qa_left_out_flags(now=None, cleared=None):
    """Get-KitQaLeftOutFlags: LEFT-OUT tasks with a fix route until a newer run covers them or the live task no longer has the
    gap (cleared(id, reason) -> bool, default prepare.left_out_cleared; run.json is a snapshot); IN TEST UNTESTED past qa.untestedHours."""
    now = _dt(now) or util.now()
    cleared = cleared or _need('pokey.lib.prepare:left_out_cleared')
    last = {}
    runs = []
    for rf in _need('crafty.lib.process_gates:qa_run_files')('run.json', 3):
        r = jsonio.read_json(rf)
        if isinstance(r, dict) and r.get('started'):
            r['kitRunName'] = osp.basename(osp.dirname(rf))
            runs.append(r)
    runs.sort(key=lambda r: _dt(r['started']) or now)
    for r in runs:
        items = r.get('items') or {}
        items = items if isinstance(items, list) else [items]
        ids = [s.get('id') for it in items for s in (it.get('subtasks') or []) if isinstance(s, dict)] + [it.get('task') for it in items]
        for i in (x for x in ids if x):
            last[str(i)] = {'covered': _dt(r['started'])}
        for lo in r.get('left') or []:
            if lo.get('id') and lo.get('fix'):
                last[str(lo['id'])] = {'run': r['kitRunName'], 'reason': str(lo.get('reason') or ''), 'fix': str(lo['fix'])}
    for i in sorted(k for k in last if last[k].get('fix')):
        lo = last[i]
        try:
            if cleared(i, lo['reason']):
                last[i] = {}
                continue
        except Exception:
            pass   # tracker unreachable: keep the flag
        yield flag('WATCH', f"LEFT-OUT {i} ({lo['run']}): {lo['reason']}", f"{lo['fix']}; then /testy again (bossy E6)", kind='LEFT-OUT', who=f"{i} ({lo['run']})", problem=lo['reason'])
    hrs = _p('qa.untestedHours')
    for tf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('tasks')), '*.json'))):
        x = jsonio.read_state(tf) or {}
        if not x.get('inTestAt') or x.get('notMine'):
            continue
        at = _dt(x['inTestAt'])
        h = (now - at).total_seconds() / 3600
        if h < hrs:
            continue
        b = osp.splitext(osp.basename(tf))[0]
        cov = (last.get(b) or {}).get('covered')
        if cov and cov >= at:
            continue
        yield flag('WATCH', f'IN TEST UNTESTED {b}: {int(h)} h in test, no QA run since', 'Start /testy for it (ROUTER testy row), or fix its LEFT-OUT line',
                   kind='IN TEST UNTESTED', who=b, age=f'{int(h)} h', problem='no QA run covers it')


def set_flag_age(flags, state, now):
    """Set-KitFlagAge: every ACT / WATCH flag's age since its text first showed (state.flagSeen; gone over flagGapMinutes restarts)."""
    key = _need('crafty.lib.supervise_report:flag_key')
    seen = state.get('flagSeen') if isinstance(state.get('flagSeen'), dict) else {}
    keep = {}
    gap, keep_h = _p('supervise.flagGapMinutes'), _p('supervise.flagKeepHours')
    for f in (f for f in flags if f.get('level') in ('ACT', 'WATCH')):
        k = key(str(f.get('what') or ''))
        s = seen.get(k) or {}
        first = _stamp(_dt(s['first'])) if s.get('first') and s.get('last') and _min(now, _dt(s['last'])) <= gap else _stamp(now)
        keep[k] = {'first': first, 'last': _stamp(now)}
        if not str(f.get('age') or '').strip():
            f['age'] = f'{int(max(0.0, _min(now, _dt(first))))} min'
    for k, s in seen.items():
        if k not in keep and isinstance(s, dict) and _dt(s.get('last')) and _min(now, _dt(s['last'])) / 60 < keep_h:
            keep[k] = s
    state['flagSeen'] = keep


def deny_who(d, rows):
    """Get-KitDenyWho: a guard deny's agent."""
    if str(d.get('agent') or '').strip():
        return str(d['agent'])
    i, sid = str(d.get('agentId') or ''), str(d.get('session') or '')
    hit = [r for r in rows or [] if r.get('tx') and ((i and i in str(r['tx'])) or (sid and osp.splitext(osp.basename(str(r['tx'])))[0] == sid))]
    if hit:
        return str(hit[0].get('name') or '').split(' ')[0]
    return f'session {sid[:8]}' if sid else 'unknown'


def wasted_trips(denies, rows, mx=3):
    """Format-KitWastedTrips: denies per agent; 'denied again' = its next try within 5 min was denied too."""
    groups = {}
    for d in denies:
        groups.setdefault(deny_who(d, rows), []).append(d)
    out = []
    for name, g in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:mx]:
        t = sorted(_dt(x.get('at')) for x in g if _dt(x.get('at')))
        again = sum(1 for i in range(1, len(t)) if (t[i] - t[i - 1]).total_seconds() <= 300)
        out.append(f"{name} {len(g)}{f' ({again} denied again)' if again else ''}")
    return ', '.join(out)


def pause_flags(pauses, active, wf_agents):
    """Get-KitPauseFlags: an active pause whose runs work (relaunched by hand)."""
    for p in (p for p in pauses or [] if p.get('state') == 'paused'):
        hit = list(dict.fromkeys(a.get('run') for a in active or [] if not a.get('paused') and util.pause_covers(p, str(a.get('run') or ''))))
        if hit or (p.get('run') == '*' and str(p.get('kind')) != 'kit' and wf_agents):
            who = ', '.join(map(str, hit)) if hit else f'{wf_agents} workflow agent(s)'
            yield flag('ACT', f"pause {osp.basename(str(p.get('_file') or p.get('file') or ''))} ({p.get('reason')}, since {_hm(p.get('at'))}) is active while run(s) work: {who}; their agents stop at the next beat",
                       f'Reason gone: & {kit_cmd_text("orch")} resume -All (or -Run <run>); else pause those runs again.')


def _tree_gb(root, kids, seen):
    g, st = 0.0, [root]
    while st:
        q = st.pop()
        if not q or seen.get(q['pid']):
            continue
        seen[q['pid']] = 1
        g += q.get('ws') or 0
        st.extend(kids.get(q['pid'], []))
    return g / 2 ** 30


def supervise_guard_resources(auto_fix=False, sw=None):
    """Get-KitSuperviseGuardResources: flags, sweep lines, report rows (dicts with name/by/gb), {'ramNeed': GB} (section 3)."""
    out, rows, grace = [], [], {}
    now = _now(sw)
    state = sw.state if sw is not None else {}
    mem = getattr(sw, 'mem', None) or _mem()
    keep_free = float(getattr(sw, 'keep_free', 0) or config.setting('gate.keepFreeGB', 0) or 0)
    led = gate_ledger()
    queue, builds = _ledger_entries(True), _ledger_entries(False)
    # build gate: holders, queue, repeated failures; a holder in its grace shows its minutes left
    for t in (t for t in builds if t.get('gate')):
        bl = {'agent': t.get('owner'), 'pid': t.get('gate'), 'seen': t.get('seen')}
        keep = _update_lease(bl)
        if str(bl.get('seen')) != str(t.get('seen')):
            t['seen'] = bl['seen']
            jsonio.write_atomic(osp.join(led, f"{t['pid']}.json"), json.dumps({k: v for k, v in t.items() if k != '_file'}, indent=2))
        bp = next((p for p in sweep_procs() if p['pid'] == int(t['pid'])), None)
        st0 = _dt(t.get('started'))
        if not bp or (st0 and bp['created'] and bp['created'] > st0 + datetime.timedelta(seconds=_p('proc.startSlackSec'))):
            continue   # pid reused: not ours
        if keep:
            if bl.get('graceLeft') is not None:
                grace[f"build {osp.basename(str(t.get('dir') or ''))} {t.get('kind')}"] = bl['graceLeft']
            continue
        if auto_fix:
            t['reclaimed'] = f"reclaim: no live holder for {bl.get('graceMin')} min"
            jsonio.write_atomic(osp.join(led, f"{t['pid']}.json"), json.dumps({k: v for k, v in t.items() if k != '_file'}, indent=2))
            proc.kill_tree(int(t['pid']))
            out.append(flag('INFO', f"auto-fixed: stopped build {t.get('kind')} of {t.get('owner')} (pid {t['pid']}): no live holder", 'Nothing to do.'))
        else:
            out.append(flag('ACT', f"build {t.get('kind')} of {t.get('owner')} (pid {t['pid']}) runs with no live holder", 'supervise -AutoFix stops it.'))
    oldest = min(queue, key=lambda q: _dt(q.get('since')) or now) if queue else None
    wait = int(_min(now, _dt(oldest.get('since')))) if oldest else 0
    out.append(f"gate: {len(builds)} running ({', '.join(str(b.get('kind') or '') for b in builds)}), {len(queue)} queued, longest wait {wait} min")
    if wait >= 30:
        out.append(flag('ACT', f"gate: {oldest.get('owner')} {oldest.get('kind')} has waited {wait} min", 'Memory-bound: start no new agents, run bossy.py cleanup, ask the owner to close big apps; fewer agents per wave.'))
    elif len(queue) >= 6:
        out.append(flag('WATCH', f'gate: {len(queue)} builds queued', 'Do not launch more build-heavy agents until the queue drains.'))
    hist = jsonio.read_json(osp.join(led, 'history.json'), {}) or {}
    b_log = list(log.read_log(['builds'], now - datetime.timedelta(hours=_p('supervise.windowHours'))))
    bph = int(_p('gate.buildsPerHour'))
    by_owner = _need('bossy.lib.supervise_stats:builds_by_owner')
    ends = lambda a, b: [e for e in b_log if e.get('event') == 'end' and e.get('at') and a <= _dt(e['at']) < b]
    h_end = now.astimezone().replace(minute=0, second=0, microsecond=0)
    h_key = h_end.strftime('%Y%m%d%H')   # one sample per builder per finished clock hour
    if state.get('buildsObsHour') != h_key:
        state['buildsObsHour'] = h_key
        for bo in by_owner(ends(h_end - datetime.timedelta(hours=1), h_end)):
            _need('_kit.params:add_obs')('gate.buildsPerHour', bo['n'])
    for bo in (b for b in by_owner(ends(now - datetime.timedelta(hours=1), now + datetime.timedelta(days=1))) if bph > 0 and b['n'] > bph):
        sent = None
        if auto_fix:
            try:
                sent = send_builds_rule(bo['name'], bo['n'], bph, now)
            except Exception:
                sent = None
        out.append(flag('WATCH', f"builds: {bo['name']} ran {bo['n']} gated builds ({bo.get('min')} build-min, {bo.get('failed')} failed) in the last hour, over gate.buildsPerHour {bph}",
                        'crafty SKILL.md Rules "Builds": only what the change needs, fixes batched into one rebuild.', kind='BUILDS', who=bo['name'],
                        problem=f"{bo['name']}: {bo['n']} builds in an hour",
                        next=f'Rule {sent} to its inbox (its next gated build and beat print it); still over next hour: stop and brief it' if sent else 'Tell that agent: one rebuild per batch of fixes, named tests only, a flaky test rerun alone'))
    for bfx in build_failures(hist, now, b_log):
        k, who = bfx['key'], bfx['who']
        out.append(flag('WATCH', f"builds '{k}' failed 3 times in a row", 'Repeated failing builds burn memory and turns; a setup-data cause (fixture, seed drift) -> spawn datay kind fixture, else help it or fix its brief.',
                        kind='BUILDS', who=who or k, problem=f'{k} failed 3 times in a row', next="Check that agent's last build log"))
    if auto_fix and _within(sw, 'cache flush'):
        x = cache_flush(wait, mem, now, min(120.0, _left(sw)))
        if x:
            out.append(x)
    # phone leases with no live holder (dead emulators reboot on acquire)
    swarm = kit_cmd_text('swarm')
    for lf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('phones')), '*.json'))):
        ls = jsonio.read_json(lf)
        if not isinstance(ls, dict):
            continue
        age = int(_min(now, _dt(ls.get('since'))))
        if ls.get('agent') == 'manual':
            if age >= 240:
                out.append(flag('WATCH', f"phone {ls.get('lane')} booted by hand {int(age / 60)} h ago is still up", f'If you are done with it: & {swarm} release -Agent manual'))
            continue
        if ls.get('agent') == '__stopping__':
            continue
        s0 = str(ls.get('seen') or '')
        keep = _update_lease(ls)
        if keep and (not s0 or _min(_dt(ls.get('seen')), _dt(s0)) >= 1) and osp.exists(lf):
            jsonio.write_atomic(lf, json.dumps(ls, indent=2))   # atomic, never resurrects
        if keep:
            if ls.get('graceLeft') is not None:
                grace[f"phone {ls.get('lane')}"] = ls['graceLeft']
            continue
        if auto_fix and kit_cmd('swarm'):
            r = run_cmd('swarm', ['release', '-Agent', str(ls.get('agent'))])
            out.append(flag('INFO', f"auto-fixed: reclaimed phone {ls.get('lane')} of {ls.get('agent')} (no live holder): {(r.out + ' ' + r.err).strip()}", 'Nothing to do.'))
        else:
            out.append(flag('ACT', f"phone lease {ls.get('lane')} held by {ls.get('agent')}: no live holder", f"& {swarm} release -Agent {ls.get('agent')}"))
    # worktree slot leases with no live holder: released (uncommitted work -> a WIP commit, else parked for its branch)
    for lf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('wt-slots')), '*.json'))):
        ls = jsonio.read_json(lf)
        if not isinstance(ls, dict) or not ls.get('slot'):
            continue
        if ls.get('parked'):
            pa = _dt(ls.get('parkedAt') or ls.get('since'))
            if pa and (now - pa).total_seconds() / 3600 >= _p('phone.parkedWatchHours'):
                out.append(flag('WATCH', f"slot {ls['slot']} parked {int((now - pa).total_seconds() / 3600)} h: {ls.get('parkedWhy')}",
                                f"Its branch's next agent resumes it (crafty.py wt lease -Branch {ls.get('branch')}); else commit or drop the files in {ls.get('path')}, then wt release -Dir {ls.get('path')}"))
            continue
        s0 = str(ls.get('seen') or '')
        keep = _update_lease(ls)
        if keep and str(ls.get('seen') or '') != s0 and osp.exists(lf):
            jsonio.write_atomic(lf, json.dumps(ls, indent=2))
        if keep:
            if ls.get('graceLeft') is not None:
                grace[f"slot {ls['slot']}"] = ls['graceLeft']
            continue
        if auto_fix:
            out.append(flag('INFO', f"auto-fixed: released slot {ls['slot']} of {ls.get('agent')} (no live holder): {_need('bossy.lib.orphans:orphan_slot')(ls)}", 'Nothing to do.'))
        else:
            out.append(flag('ACT', f"slot {ls['slot']} held by {ls.get('agent')}: no live holder", f"& {kit_cmd_text('dev')} wt release -Dir {ls.get('path')}"))
    # env leases: envy status prunes (and logs) holderless ones past the grace, unless the local-env guard ran it
    env_status = getattr(sw, 'env_status', None)
    if auto_fix and env_status is None and _within(sw, 'env leases'):
        env_status = local_env_status()
        if sw is not None:
            sw.env_status = env_status
    # QA seats / claims of gone sessions (a line per session), orphan browser tabs
    seat_dir = paths.kit_path('qa-seats')
    gone = []
    for sub in ('seats', 'claims'):
        for sf in sorted(glob.glob(osp.join(glob.escape(osp.join(seat_dir, sub)), '*.json'))):
            so = jsonio.read_json(sf)
            if isinstance(so, dict) and util.holder_alive(so) is False:
                gone.append({'file': sf, 'holder': str(so.get('holderPid')), 'what': f'{sub}/{osp.splitext(osp.basename(sf))[0]}'})
    by_h = {}
    for g in gone:
        by_h.setdefault(g['holder'], []).append(g)
    for h, g in by_h.items():
        what = f"{len(g)} QA seat/claim file(s) of gone session process {h}: {', '.join(x['what'] for x in g[:3])}{', …' if len(g) > 3 else ''}"
        if auto_fix:
            for x in g:
                try:
                    os.remove(x['file'])
                except OSError:
                    pass
            out.append(flag('INFO', f'auto-fixed: freed {what}', 'Nothing to do.'))
        else:
            out.append(flag('WATCH', what, 'supervise -AutoFix frees them.'))
    if auto_fix and _within(sw, 'browser tabs') and _has_playwright() and glob.glob(osp.join(glob.escape(paths.kit_path('sessions')), 'tabs-*.json')):
        r = _browser_sweep('', int(_left(sw)))
        if r.code == 0 and re.fullmatch(r'[1-9]\d*', r.out.strip()):
            out.append(flag('INFO', f'auto-fixed: closed {r.out.strip()} orphan browser tab(s) (holder gone or left the board)', 'Nothing to do.'))
    taken = len(glob.glob(osp.join(glob.escape(osp.join(seat_dir, 'seats')), '*.json')))
    sg = util.param('qa.seatGB', 'web')
    try:
        seat_gb = max(0.1, float(sg if isinstance(sg, (int, float, str)) and sg != '' else 1))
    except ValueError:
        seat_gb = 1.0   # a malformed setting never breaks the sweep
    out.append(f"qa seats: {taken} taken of {taken + max(0, int((float(mem.get('AvailGB') or 0) - keep_free) // seat_gb))}")
    # RAM rows: browsers, phones, builds; one process snapshot, each counted once
    ps = sweep_procs()
    kids, by_id, seen = {}, {}, {}
    for p in ps:
        kids.setdefault(p['ppid'], []).append(p)
        by_id[p['pid']] = p
    ports = jsonio.read_json(paths.kit_path('browser-ports'), {}) or {}
    key_of = {str(v): k for k, v in ports.items()}
    is_b = lambda p: bool(p and re.match(r'^(chrome|msedge|chromium)(\.exe)?$', p['name'], re.I))
    for b in (p for p in ps if is_b(p) and not is_b(by_id.get(p['ppid']))):
        m = re.search(r'--remote-debugging-port=(\d+)', b['cmd'] or '')
        if not m or not key_of.get(m[1]):
            continue
        k = key_of[m[1]]
        tabs = jsonio.read_json(osp.join(paths.kit_path('sessions'), f"tabs-{k.replace('|', '__')}.json")) or {}
        idle_from = datetime.datetime.fromtimestamp(int(tabs['_idle']) / 1000, UTC) if tabs.get('_idle') else b['created']
        idle_m = _min(now, idle_from)
        if auto_fix and tabs.get('_idle') and not [n for n in tabs if not n.startswith('_')] and idle_m >= _p('idle.graceMinutes'):
            proc.kill_tree(b['pid'])
            out.append(flag('INFO', f'auto-fixed: closed test browser {k} (no tab holder for {int(idle_m)} min)', 'Nothing to do.'))
            continue
        by = ', '.join(dict.fromkeys(v.get('agent') for n, v in tabs.items() if n != '_key' and isinstance(v, dict) and v.get('agent')))
        rows.append({'name': f"browser {'·'.join(x for x in k.split('|') if x)}", 'by': by, 'gb': _tree_gb(b, kids, seen), 'pid': b['pid']})
    lanes = (jsonio.read_json(osp.join(paths.SKILLS, 'phoney', 'swarm.config.json'), {}) or {}).get('lanes') or []
    for p in (p for p in ps if re.match(r'^emulator', p['name']) and re.search(r'-port\s+(\d+)', p['cmd'] or '')):
        port = re.search(r'-port\s+(\d+)', p['cmd'])[1]
        ln = next((x for x in lanes if str(x.get('port')) == port), None)
        m = re.search(r'-avd\s+"?([^\s"]+)', p['cmd'])
        nm = ln['name'] if ln else (m[1] if m else f'emulator-{port}')
        ls = jsonio.read_json(osp.join(paths.kit_path('phones'), f'{nm}.json'))
        rows.append({'name': f'phone {nm}', 'by': ls.get('agent') if isinstance(ls, dict) else 'no lease', 'gb': _tree_gb(p, kids, seen), 'pid': p['pid']})
    wdir = osp.join(paths.kit_path('phones'), 'wait')
    phones = _json_files(paths.kit_path('phones'))
    for wq in sorted(glob.glob(osp.join(glob.escape(wdir), '*.json'))):
        if (time.time() - osp.getmtime(wq)) / 60 >= _p('supervise.waitFreshMinutes'):
            continue
        w = jsonio.read_json(wq)
        if not isinstance(w, dict):
            continue
        held = next((x for x in phones if x.get('agent') == w.get('agent')), None)
        rows.append({'name': f"phone {held['lane'] if held else (w.get('lane') or 'next lane')}", 'by': f"{w.get('agent')} {'(waiting for RAM)' if held else '(waiting for a lane)'}", 'gb': 0})
    for sl in (s for s in _json_files(paths.kit_path('wt-slots')) if isinstance(s, dict) and s.get('slot')):
        rows.append({'name': f"slot {sl['slot']}", 'by': f"parked: {sl.get('branch')}" if sl.get('parked') else f"{sl.get('agent')} ({sl.get('branch')})", 'gb': 0})
    label = _need('crafty.lib.wt_pool:pool_label')
    for ev in (e for e in env_status or [] if e.get('env')):
        hs = [x['agent'] for x in ev.get('leases') or [] if x.get('agent')]
        if hs:
            rows.append({'name': f"env {label('env', ev['env'])}", 'by': ', '.join(hs), 'gb': 0})
    for t in (t for t in builds if t.get('kind') != 'emulator'):
        p = by_id.get(int(t['pid']))
        rows.append({'name': f"build {osp.basename(str(t.get('dir') or ''))} {t.get('kind')}", 'by': t.get('owner'), 'gb': max(_tree_gb(p, kids, seen), 0.1) if p else float(t.get('need') or 0), 'pid': int(t['pid'])})
    lks = lock_state()
    if land_line(lks):
        try:
            _need('bossy.lib.kit_admin:update_land')('sweep')   # saves the grace clock, passes a dead holder's turn on
        except NotImplementedError:
            pass
        lks = lock_state()
    for k, h in (lks.get('held') or {}).items():
        wn = [w for w in lks.get('waiting') or [] if w.get('lock') == k]
        rows.append({'name': f'lock {k}', 'by': f"{h.get('holder')} since {_hm(h.get('at'))}{'; waiting: ' + ', '.join(str(w.get('holder')) for w in wn) if wn else ''}", 'gb': 0})
    for r in rows:
        if r['name'] in grace:
            r['by'] = f"{r['by']} (grace {grace[r['name']]} min)"
        out.append(r)
    for x in log.read_log(['leases'], now):   # the env and tab sweeps above log, not print
        if x.get('event') == 'reclaim' and x.get('kind') in ('env', 'tab'):
            out.append(flag('INFO', f"auto-fixed: reclaimed {x.get('kind')} {x.get('name')} of {x.get('agent')} ({x.get('reason')})", 'Nothing to do.'))
    # idle holders: a leased resource whose holders all went quiet 3x idle.graceMinutes, counted from the first beat that saw none
    quiet_min = 3 * _p('idle.graceMinutes')
    idf = osp.join(paths.kit_path('cache', create=True), 'idle-holders.json')
    id_old, id_new = jsonio.read_json(idf, {}) or {}, {}
    for ir in resource_rows(now - datetime.timedelta(hours=_p('supervise.windowHours'))):
        if ir.get('quiet') is None:
            continue
        id_at = _dt(id_old.get(ir['resource'])) or now
        id_new[ir['resource']] = _stamp(id_at)
        q = int(min(float(ir['quiet']), _min(now, id_at)))
        dp = [a for a in ir['agents'] if re.match(r'^pid-(\d+)$', a) and not proc.pid_alive(int(a[4:]))]
        if auto_fix and ir['key'].startswith('tab|') and dp and len(dp) == len(ir['agents']) and q >= _p('idle.graceMinutes') and _within(sw, 'tab holds'):
            out.append(flag('INFO', f"auto-fixed: released {ir['resource']} of {ir['holder']} (holder process ended): {'; '.join(release_agent(dp, 'reclaim: holder process ended'))}", 'Nothing to do.'))
            id_new.pop(ir['resource'], None)
            continue
        if q >= quiet_min:
            out.append(flag('WATCH', f"{ir['resource']} held by {ir['holder']}: no live holder for {q} min", f"bossy.py release -Agent {str(ir['holder']).split(', ')[0]} frees it"))
    jsonio.write_atomic(idf, json.dumps(id_new, separators=(',', ':')))
    need = max([float(q.get('need') or 0) for q in queue] + [0])
    if need:
        out.append({'ramNeed': need})   # bossy.py names the biggest rows of every adapter
    return out


def _has_playwright():
    import importlib.util
    return importlib.util.find_spec('playwright') is not None


def _browser_sweep(agent, timeout):
    """pokey/lib/browser.py sweep [<agent>]: closes orphan (or that agent's) tabs; stdout = the count."""
    return proc.run_exe(sys.executable, ['-X', 'utf8', osp.join(paths.KITLIB, 'pokey', 'lib', 'browser.py'), 'sweep', *([agent] if agent else [])], timeout)


def supervise_flags_kit_todo(auto_fix=False, sw=None, board=None):
    """Get-KitSuperviseFlagsKitTodo: open '- [ ]' lines in <agents>/kitty/kit-*.md and no kitty on the board (bossy K1)."""
    td = osp.join(paths.kit_path('agents'), 'kitty')
    board = board if board is not None else (getattr(sw, 'board_active', None) or _json_files(paths.kit_path('board')))
    if not osp.isdir(td):
        return None
    lh = _p('supervise.kittyLiveHours')
    if any(e.get('status') != 'left' and e.get('beat') and _min(util.now(), _dt(e['beat'])) / 60 < lh and (e.get('type') == 'kitty' or str(e.get('agent') or '').startswith('kitty')) for e in board):
        return None
    n = sum(1 for f in glob.glob(osp.join(glob.escape(td), 'kit-*.md')) for line in open(f, encoding='utf-8', errors='replace') if re.match(r'^\s*[-*] \[ \]', line))
    if n:
        return [flag('ACT', f'kit to-do has {n} open item(s), no kitty live', f'Spawn kitty (kind fix) on {td}\\kit-*.md (bossy K1).')]
    return None


def supervise_flags_prior(auto_fix=False):
    """Get-KitSuperviseFlagsPrior: a WATCH per prior-gate override this beat whose hits hold other work."""
    briefs, out = None, []
    beat = _need('_kit.leases:beat_minutes')()
    for e in log.read_log(['calls'], util.now() - datetime.timedelta(minutes=float(beat))):
        if e.get('event') != 'prior-override':
            continue
        hits = ''
        if 'matched' in e:
            if briefs is None:
                briefs = []
                for lr in _json_files(paths.kit_path('launches')):
                    a = lr.get('args') or {}
                    if not lr.get('completed') and a.get('brief'):
                        briefs.append(f"{jsonio.read_text(a['brief']) or ''}\n{json.dumps(a, separators=(',', ':'))}")
            other = list(prior_foreign(e, briefs))
            if not other:
                continue
            hits = ': matches ' + ', '.join(f"{h.get('kind')} {h.get('ref')}" for h in other)
        out.append(flag('WATCH', f"prior override: {e.get('what')} {e.get('task')} ({e.get('reason')}){hits}", 'Check it is no duplicate (crafty.py prior -Task <id>); a duplicate: stop it, reuse the existing work'))
    return out


def prior_foreign(entry, briefs):
    """Get-KitPriorForeign: hits not its own (tagged), named in a live launch with it or as a sibling subtask."""
    tag = str(config.conf().tracker_tag or '')   # tracker.branchTag (was a TrackerTag attr no conf has: always '')
    has = lambda t, i: bool(re.search(rf'(?i)(?<![A-Za-z0-9]){re.escape(str(i))}(?![A-Za-z0-9])', str(t or '')))
    parent_of = lambda i: str(((jsonio.read_state(paths.task_file(str(i))) or {}).get('spec') or {}).get('parent') or '')
    p0 = parent_of(entry.get('task')) if entry.get('task') else ''
    matched = [h for h in entry.get('matched') or [] if h]
    own_one = entry.get('task') and has(entry.get('reason'), entry['task']) and len(matched) == 1   # its own task, the only hit
    for h in matched:
        if h.get('tagged') or has(h.get('ref'), f"{tag}{entry.get('task')}") or own_one or has(entry.get('reason'), h.get('ref')):
            continue
        tid = str(h.get('ref')) if h.get('kind') == 'task' else None
        if not tid and tag:
            m = re.search(rf'(?i){re.escape(tag)}([A-Za-z0-9]+)', str(h.get('ref') or ''))
            tid = m[1] if m else None
        sib = tid and p0 and parent_of(tid) == p0
        if tid and any(b and has(b, tid) and (sib or has(b, entry.get('task'))) for b in briefs or []):
            continue
        yield h


_TRACK_NO_MRS = {}


def no_mrs(started, results, label, result, summary, tracking=None):
    """Test-KitNoMrs: NO MRS (ended runs only): mrs [] saying not done; stale when another step of its item has MRs or a named
    done / deferred task is open in tracking with an MR in its worktrees' repo."""
    if result.get('mrs') is None or list(result.get('mrs') or []) or not re.search(r'(?i)not done|no MRs', str(summary or '')):
        return False
    item_of = lambda l: str(l or '').split(':', 1)[-1].split('@')[0]
    item = item_of(label)
    for r in results or []:
        st = next((s for s in started or [] if s.get('agentId') == r.get('agentId')), {})
        if list((r.get('result') or {}).get('mrs') or []) and item_of(st.get('label')) == item:
            return False
    if not tracking:
        if 'v' not in _TRACK_NO_MRS:
            _TRACK_NO_MRS['v'] = jsonio.read_tracking()
        tracking = _TRACK_NO_MRS['v']
    repos = [re.split(r'[\\/]', str(w))[-1] for w in result.get('worktrees') or [] if w]
    tids = []
    for x in list(result.get('deferred') or []) + list(result.get('done') or []):
        i = x.get('id') if isinstance(x, dict) else x
        if i and i not in tids:
            tids.append(i)
    for tid in tids:
        rec = (tracking.get('tasks') or {}).get(str(tid))
        for t in rec if isinstance(rec, list) else [rec] if rec else []:   # @($Tracking.tasks[$tid]): one record or a list
            if not isinstance(t, dict) or t.get('done'):
                continue
            for m in t.get('mrs') or []:
                rp = str(m).split('!')[0]
                if not repos or any(x == rp or x.endswith(f'-{rp}') for x in repos):
                    return False
    return True


def status_wait_resources():
    """Get-KitStatusWaitResources: status rows of agents waiting for the build gate, a test lock or a phone lane."""
    for t in _ledger_entries(True):
        if t.get('owner'):
            yield {'agent': t['owner'], 'why': f"build gate: RAM for {t.get('kind')}", 'at': t.get('since'), 'next': 'the gate starts it when RAM frees'}
    for w in lock_state().get('waiting') or []:
        yield {'agent': w.get('holder'), 'why': f"{'landing queue' if w.get('session') else 'test lock'} {w.get('lock')}", 'at': w.get('at'),
               'next': 'bossy.py land: its turn comes as a board msg LAND HELD' if w.get('session') else 'crafty.py check takes it when its holder ends'}
    for f in sorted(glob.glob(osp.join(glob.escape(osp.join(paths.kit_path('phones'), 'wait')), '*.json'))):
        if (time.time() - osp.getmtime(f)) / 60 >= _p('supervise.waitFreshMinutes'):
            continue
        w = jsonio.read_json(f)
        if isinstance(w, dict):
            lane = f" {w['lane']}" if w.get('lane') else ''
            cap = f" (cap {w['cap']})" if w.get('cap') else ''
            yield {'agent': w.get('agent'), 'why': f'phone lane{lane}{cap}',
                   'at': _stamp(datetime.datetime.fromtimestamp(osp.getmtime(f), UTC)), 'next': 'phoney.py acquire hands it a lane'}


def resource_rows(since=None):
    """Get-KitResourceRows: a row per resource from leases.jsonl (holder = unreleased acquire < windowHours; lanes from lease files);
    quiet = minutes no holder lived."""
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
    label = _need('crafty.lib.wt_pool:pool_label')
    fmt_last = _need('_kit.leases:format_lease_last')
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
    """Format-KitResourceTable."""
    rows = list(rows or [])
    if not rows:
        return []
    out = ['', '| Resource | Holder | Since | Last seen | Last used |', '|---|---|---|---|---|']
    for r in sorted(rows, key=lambda r: r['resource']):
        out.append(f"| {r['resource']} | {r['holder']} | {_hm(r['since']) if r.get('since') else '—'} | {r['seen']} | {r['used']} |")
    return out


def untracked_mr_flag(state, now, within=lambda: True):
    """Get-KitUntrackedMrFlag: ONE WATCH for the owner's MRs merged in windowHours that no task tracks; each repo's host list
    cached 2 beats (min supervise.claimTtlMinutes), the login supervise.hostUserHours; 2 lists a beat at most, oldest first."""
    from _kit import host
    um = state.get('untrackedMrs') if isinstance(state.get('untrackedMrs'), dict) else {}
    if not isinstance(um.get('repos'), dict):
        um = {'user': str(um.get('user') or ''), 'repos': {}}
    if not isinstance(um.get('ci'), dict):
        um['ci'] = {}
    ttl = max(_p('supervise.claimTtlMinutes'), 2 * float(_need('_kit.leases:beat_minutes')()))
    since = (now.astimezone(UTC) - datetime.timedelta(hours=_p('supervise.windowHours'))).isoformat()
    conf = config.conf()
    names = list(getattr(conf, 'tracker_repos', None) or []) or [r.get('name') for r in config.value('repos', []) or [] if isinstance(r, dict)]
    rat = lambda rp: _dt((um['repos'].get(rp) or {}).get('at'))
    due = sorted((rp for rp in names if rp and (not um['repos'].get(rp) or _min(now, rat(rp)) >= ttl)), key=lambda rp: rat(rp) or datetime.datetime(1970, 1, 2, tzinfo=UTC))[:2]
    if due:
        hu = (state.get('hostUser') or {}).get('v') if (state.get('hostUser') or {}).get('v') and _min(now, _dt(state['hostUser'].get('at'))) / 60 < _p('supervise.hostUserHours') else None
        if not hu:
            try:
                hu = host.host_user()
            except Exception:
                hu = ''
            if hu:
                state['hostUser'] = {'at': _stamp(now), 'v': hu}
        if hu and hu != um.get('user'):
            um = {'user': hu, 'repos': {}, 'ci': {}}
        tr0 = jsonio.read_tracking()
        for rp in (due if hu else []):
            if not within():
                break
            try:
                got = list(host.invoke('mr.list', {'repo': host.host_project(rp, raw=True), 'state': 'merged', 'author_username': hu, 'updated_after': since, 'per_page': 50}) or [])
            except Exception:
                continue   # failed: retried next beat (an empty list is a result)
            mrs, cut = [], False
            for m in (m for m in got if m.get('iid')):
                ck = f"{rp}!{m['iid']}"
                ci = bool(re.match(r'^ci(\(.+?\))?!?:', str(m.get('title') or '')))
                au = (m.get('author') or {}).get('username') if isinstance(m.get('author'), dict) else None
                if not ci and au == hu and host.mr_tracked(rp, m['iid'], tr0):   # a tracked MR never flags: no changes call (~1 s each)
                    ci = um['ci'].get(ck)   # None: not asked; untracked later -> asked next beat
                elif not ci and au == hu:
                    if um['ci'].get(ck) is None:
                        if not within():
                            cut = True
                            break
                        fs = []
                        try:
                            ch = host.invoke('mr.changes', {'repo': host.host_project(rp, raw=True), 'n': m['iid']}) or {}
                            fs = [c.get('new_path') for c in ch.get('changes') or [] if c.get('new_path')]
                        except Exception:
                            pass
                        if fs:
                            um['ci'][ck] = not [f for f in fs if not re.search(r'(^|/)\.gitlab-ci[^/]*\.ya?ml$|^\.gitlab/ci/|^\.github/workflows/', f)]
                    ci = bool(um['ci'].get(ck))
                mrs.append({'repo': rp, 'iid': str(m['iid']), 'title': str(m.get('title') or ''), 'branch': str(m.get('source_branch') or ''), 'target': str(m.get('target_branch') or ''),
                            'author': au or str(m.get('author') or ''), 'merged_at': str(m.get('merged_at') or ''), 'ciOnly': ci})
            if cut:
                break
            um['repos'][rp] = {'at': _stamp(now), 'mrs': mrs}
            keep = {f"{rp}!{x['iid']}" for x in mrs}
            for ck in [c for c in um['ci'] if c.startswith(f'{rp}!') and c not in keep]:
                del um['ci'][ck]
        state['untrackedMrs'] = um
    allm = [m for r in um['repos'].values() for m in (r.get('mrs') or [])]
    tr = jsonio.read_tracking()
    for m in [m for m in allm if m.get('ciOnly') is None and not host.mr_tracked(m['repo'], m['iid'], tr)]:
        um['repos'].pop(m['repo'], None)   # tracked at list time, not now: its repo is listed again next beat
    cut_t = now.astimezone(UTC) - datetime.timedelta(hours=_p('supervise.windowHours'))
    ig = {'tasks': {'ignored': {'mrs': list(((jsonio.read_state(paths.kit_path('mr-ignore')) or {}).get('mrs') or {}).keys())}}}
    known = list((state.get('known') or {}).keys())
    un = [m for m in allm if m and um.get('user') and m.get('author') == um['user'] and m.get('ciOnly') is False and not host.deploy_mr(m['repo'], m['branch'], m['target'])
          and m.get('merged_at') and _dt(m['merged_at']) >= cut_t and f"{m['repo']}!{m['iid']}" not in known
          and not host.mr_tracked(m['repo'], m['iid'], tr) and not host.mr_tracked(m['repo'], m['iid'], ig)]
    if not un:
        return None
    tg = util.task_tag_rx()
    refs = [f"{m['repo']}!{m['iid']}" for m in un]
    adds = []
    for m in un:
        mt = re.search(tg, f"{m['branch']} {m['title']}") if tg else None
        adds.append(f"& {kit_cmd_text('orch')} track add -Task {mt.group('id') if mt else '<task>'} -Mrs '{m['repo']}!{m['iid']}'")
    no_task = f" (no task yet: & {kit_cmd_text('dev')} tracker create -Spec <json> (crafty.py 'task spec'), never free text)" if any('<task>' in a for a in adds) else ''
    listed = '; '.join(f"{m['repo']}!{m['iid']} ({m['title'][:50]})" for m in un)
    return flag('WATCH', f"{len(un)} MR(s) of {um['user']} merged in 24 h tracked by no task: {listed}",
                f"Link each to its task: {'; '.join(adds)}{no_task}; then track run (no task: supervise -Ack; not the owner's: track ignore -Mrs <MR> -Reason '<why>').",
                kind='UNTRACKED MR', who=um['user'], problem=f"{', '.join(refs[:5])}{f' +{len(refs) - 5}' if len(refs) > 5 else ''} merged, no task",
                next='track add -Task <id> -Mrs <MR> each (full: report)', refs=refs)


# ---- shells: agents' background shells (Shells table, ORPHAN / STALLED, -AutoFix kills)
def shell_command(cl):
    """Get-KitShellCommand: body of the harness's eval '...' (bash), else after -Command / -c."""
    c = str(cl or '')
    m = re.search(r"(?s)\beval '(.*)'\s*(<\s*/dev/null\s*)?&&\s*pwd -P", c) or re.search(r"(?s)\beval '(.*)'", c)
    if m:
        return m[1].replace("'\\''", "'").replace('\\"', '"').strip()
    m = re.search(r'(?i)\s-e(?:c|n[a-z]*)?\s+([A-Za-z0-9+/=]{8,})', c)
    if m:
        try:
            import base64
            return base64.b64decode(m[1]).decode('utf-16-le').strip()
        except (ValueError, UnicodeDecodeError):
            pass
    m = re.search(r'(?is)\s-(?:[a-z]?c|Command)\s+(.*)$', c)
    if m:
        s = re.sub(r"^'(.*)'$", r'\1', re.sub(r'^"(.*)"$', r'\1', m[1].strip(), flags=re.S), flags=re.S)
        return s.replace('\\"', '"').strip()
    return re.sub(r'^\s*("[^"]*"|\S+)\s*', '', c).strip()


_PRE = re.compile(r"^\s*(?:(?:cd|Set-Location|pushd|export)\s+(?:\"[^\"]*\"|'[^']*'|[^\s;&]+)[^;&]*|\$env:\w+\s*=\s*[^;&]+)\s*(?:&&|;|$)\s*", re.I)


def shell_short(cmd):
    """Get-KitShellShort: table cell: quoting undone, cd / export preambles skipped, heredoc as '<cmd> <<EOF (heredoc, N lines)', 60 chars."""
    lines = re.split(r'\r?\n', str(cmd or '').replace("'\"'\"'", "'").replace("'\\''", "'"))
    for i, s in enumerate(lines):
        for _ in range(9):
            if not _PRE.match(s):
                break
            s = _PRE.sub('', s, count=1)
        if not s.strip():
            continue
        m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", s)
        if m:
            w, end = m[1], len(lines)
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == w:
                    end = j
                    break
            s = f"{s[:s.index('<<')].strip()} <<{w} (heredoc, {end - i - 1} lines)"
        s = re.sub(r'\s+', ' ', s).strip()
        return s[:59] + '…' if len(s) > 60 else s
    return str(cmd or '').strip()


def shell_dir(cmd):
    """Get-KitShellDir: work dir: first cd, else -Dir (Git Bash /d/x -> D:/x); '' if unknown or relative."""
    c = str(cmd or '')
    m = re.search(r"(?:^|[\s;&|(])(?:cd|Set-Location|pushd)\s+(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)", c, re.I) or re.search(r"\s-Dir\s+(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)", c, re.I)
    if not m:
        return ''
    d = m[1].strip('"\'')
    if IS_WIN:
        d = re.sub(r'^/([A-Za-z])(?=/|$)', r'\1:', d)
    if re.search(r'[$%`~]', d) or (IS_WIN and not re.match(r'^[A-Za-z]:[\\/]|^\\\\', d)) or not osp.isabs(d):
        return ''
    return d


def agent_cli(p):
    """Test-KitAgentCli: an agent CLI (claude, or node running Claude Code)."""
    if not p:
        return False
    n = str(p.get('name') or '')
    return bool(re.match(r'^claude(\.exe)?$', n, re.I) or (re.match(r'^node(\.exe)?$', n, re.I) and
                re.search(r'(?i)claude-code|@anthropic-ai[\\/]claude|[\\/]claude(\.exe|\.js|\.mjs)?(\s|"|$)', str(p.get('cmd') or ''))))   # ref-ok: the agent CLI's own file names


def agent_shells(procs):
    """Get-KitAgentShells: shells whose parent is an agent CLI; never this sweep's own chain."""
    by_id = {p['pid']: p for p in procs}
    mine, q, i = set(), by_id.get(os.getpid()), 0
    while q and q['pid'] not in mine and i < 64:
        mine.add(q['pid'])
        q, i = by_id.get(q['ppid']), i + 1
    return [p for p in procs if re.match(r'^(bash|sh|zsh|pwsh|powershell)(\.exe)?$', p['name'], re.I) and p['pid'] not in mine and agent_cli(by_id.get(p['ppid']))]   # ref-ok: shell process names


def _claude_call(o, frag):
    """$KitShellCall.claude: the tool_use that ran the shell -> {bg, mon, id} (K104: a Monitor call is a background shell too)."""
    content = (o.get('message') or {}).get('content') or []
    for u in content if isinstance(content, list) else []:
        if isinstance(u, dict) and u.get('type') == 'tool_use' and frag in str((u.get('input') or {}).get('command') or ''):
            mon = str(u.get('name')) == 'Monitor'
            return {'bg': bool((u.get('input') or {}).get('run_in_background')) or mon, 'mon': mon, 'id': str(u.get('id') or '')}
    return None


SHELL_CALL = {'claude': {'want': '"tool_use"', 'call': _claude_call}}


def _transcript_root(kind):
    try:
        from _kit import adapters
        return adapters.invoke('transcript', kind, 'root') or {}
    except Exception:
        d = osp.join(osp.expanduser('~'), '.claude', 'projects')
        return {'dir': d, 'filter': '*.jsonl'} if kind == 'claude' else {}


def _stats(fn):
    return _need(f'bossy.lib.supervise_stats:{fn}')


def find_shell_transcripts(want):
    """Find-KitShellTranscripts: per new shell (key -> {cmd, created}) the transcript whose tool call ran it, nearest its start."""
    out, frags, seen = {}, {}, {}
    for k, w in want.items():
        fs = sorted(re.findall(r'[^"\\\r\n\t]{8,}', w['cmd']), key=len, reverse=True)
        if fs:
            frags[k] = fs[0][:120]
    if not frags:
        return out
    frm = min(want[k]['created'] for k in frags) - datetime.timedelta(minutes=1)
    tail = _stats('read_file_tail')
    out_path = _stats('find_shell_output_path')
    for kind, sc in SHELL_CALL.items():
        r = _transcript_root(kind)
        if not r.get('dir') or not osp.isdir(r['dir']):
            continue
        for f in glob.glob(osp.join(glob.escape(r['dir']), '**', r.get('filter') or '*.jsonl'), recursive=True):
            if datetime.datetime.fromtimestamp(osp.getmtime(f), UTC) < frm:
                continue
            text = tail(f, 16 * 2 ** 20)
            for k, fr in frags.items():
                i = text.find(fr)
                while i >= 0:
                    s0 = text.rfind('\n', 0, i) + 1
                    e = text.find('\n', i)
                    e = len(text) if e < 0 else e
                    line = text[s0:e]
                    i = text.find(fr, e)
                    m = re.search(r'"timestamp":"([^"]+)"', line)
                    if sc['want'] not in line or (m and abs((_dt(m[1]) - want[k]['created']).total_seconds()) > 120):
                        continue
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    u = sc['call'](o, fr)
                    if not u:
                        continue
                    gap = abs((_dt(o['timestamp']) - want[k]['created']).total_seconds()) if o.get('timestamp') else 119
                    if gap <= 120:
                        seen.setdefault(k, set()).add(_full(f))
                    if gap <= 120 and (k not in out or gap < out[k]['gap']):
                        out[k] = {'file': f, 'bg': u['bg'], 'mon': u['mon'], 'gap': gap, 'tuid': u['id'], 'out': out_path(text, u['id']) if kind == 'claude' else ''}
    for k, v in out.items():
        v['shared'] = len(seen.get(k, ())) > 1   # the same command in two transcripts at that moment: owner unproven
    return out


def _full(x):
    return osp.abspath(str(x)).rstrip('\\/').lower() if IS_WIN else osp.abspath(str(x)).rstrip('/')


def shell_owner(tx, board):
    """Get-KitShellOwner: main transcript = coordinator; step finished = journal result; subagent = .meta.json finished; board entry:
    finished once left, live while its holder runs."""
    if not tx:
        return {'name': 'unknown', 'finished': False, 'coordinator': False}
    root = _transcript_root('claude').get('dir')
    if root and _full(osp.dirname(tx)) == _full(root):
        return {'name': 'coordinator', 'finished': False, 'coordinator': True}
    es = sorted((b for b in board if b.get('transcript') and _full(b['transcript']) == _full(tx)), key=lambda b: _dt(b.get('joined')) or util.now())
    e = es[-1] if es else None
    name, fin = (e or {}).get('agent'), (e or {}).get('status') == 'left'
    m = re.search(r'agent-(\w+)\.jsonl$', tx)
    aid = m[1] if m else ''
    j = osp.join(osp.dirname(tx), 'journal.jsonl')
    if osp.isfile(j):
        for line in open(j, encoding='utf-8', errors='replace'):
            if f'"{aid}"' not in line:
                continue
            try:
                lo = json.loads(line)
            except ValueError:
                continue
            if lo.get('type') == 'started' and not name:
                name = str(lo.get('label') or '').split(':', 1)[-1].split('@')[0]
            if lo.get('type') == 'result':
                fin = True
    else:
        mt = jsonio.read_json(re.sub(r'\.jsonl$', '.meta.json', tx)) or {}
        name = name or mt.get('agentType')
        fin = fin or bool(mt.get('finished'))
    live = bool((e and e.get('status') != 'left' and util.holder_alive(e) is not False) or (name and _live({'agent': str(name)}) is True))
    from bossy.lib import sessions
    return {'name': str(name) if name else f'agent {aid}', 'finished': bool(fin), 'coordinator': False, 'live': live,
            'session': (e or {}).get('session'), 'last': sessions.last_activity(tx, e or {}, str((e or {}).get('tool') or ''))}


POLL_RX = re.compile(r'(^|[\s;&|(])(until|while|for)\s|\bsleep\s+[-\d]|\bglab api\b|\bgh run watch\b|--watch\b|\bpipes\b|\b(envy|pokey|bossy)\.(ps1|py)\s+(\w+\s+)*wait\b')


def _iso(t):
    return t.astimezone().strftime('%Y-%m-%dT%H:%M:%S')


def _kill_shell(pid, tree):
    if IS_WIN:
        proc.kill_tree(pid)
    else:
        for t in tree:
            try:
                os.kill(int(t), 15)
            except OSError:
                pass


def shell_sweep(state, now, auto_fix=False, procs=None, sampler=None, gap_seconds=2.0, read_only=False, sample_all=False, kill=None):
    """Get-KitShellSweep: ORPHAN (owner finished, not live, tree not busy, idle idle.graceMinutes; or dir gone), STALLED (no CPU, IO or
    output growth for supervise.shellStuckMinutes). -AutoFix kills on the 2nd gone sweep, or the 1st if no poll loop and owner idle
    20+ min, never a shell whose agent holds or waits in the land queue (reap_ok). read_only (bossy shells): no kill, no learning.
    Returns {rows, flags}; state['shells'] keeps ended shells for supervise.finishedMinutes."""
    procs = sweep_procs() if procs is None else procs
    sampler = sampler or _stats('proc_sample')
    kill = kill or _kill_shell
    grace, stuck_min = _p('idle.graceMinutes'), _p('supervise.shellStuckMinutes')
    old = state.get('shells') if isinstance(state.get('shells'), dict) else {}
    new, rows, flags = {}, [], []
    kids = {}
    for p in procs:
        kids.setdefault(p['ppid'], []).append(p)
    gated = {str(t.get('pid')) for t in _json_files(gate_ledger()) if proc.pid_alive(t.get('pid'), t.get('start') or None)}
    board = _json_files(paths.kit_path('board'))
    shells = agent_shells(procs)
    made0 = lambda p: p.get('created') or now
    # Git Bash exec kills a command's Windows parent: an orphan joins the shell whose command holds its arguments
    alive = {p['pid'] for p in procs}
    sh_cmd = {p['pid']: re.sub(r'\s+', ' ', shell_command(p['cmd'])) for p in shells}
    if sh_cmd:
        for q in procs:
            if q['ppid'] in alive or q['pid'] in sh_cmd:
                continue
            tail = re.sub(r'\s+', ' ', re.sub(r'^\s*("[^"]*"|\S+)\s*', '', str(q['cmd'] or ''))).strip()
            if len(tail) < 12:
                continue
            hit = [s for s in shells if tail in sh_cmd[s['pid']]]
            if not hit and re.search(r'(?i)\b(pre-?push|pre-?commit|commit-msg|prepare-commit-msg|post-(checkout|merge|rewrite))\b', tail):   # a git hook's run
                hit = [s for s in shells if re.search(r'\bgit(\.exe)?\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*(push|commit|merge|pull|rebase|checkout|switch|cherry-pick|am)\b', sh_cmd[s['pid']])]
            if len(hit) > 1 and q.get('created'):
                hit = sorted((s for s in hit if s.get('created') and s['created'] <= q['created']), key=lambda s: s['created'])[-1:]
            if len(hit) == 1:
                kids.setdefault(hit[0]['pid'], []).append(q)
    want = {}
    for p in shells:
        k0 = f"{p['pid']}@{_iso(made0(p))}"
        if not (isinstance(old.get(k0), dict) and 'tx' in old[k0]):
            want[k0] = {'cmd': shell_command(p['cmd']), 'created': made0(p)}
    found = find_shell_transcripts(want) if want else {}   # once per shell: the tool_use line is written before the shell starts
    tail, out_path, out_of = _stats('read_file_tail'), _stats('find_shell_output_path'), _stats('shell_output')
    seen, trees = [], {}
    for p in shells:
        made = made0(p)
        age = _min(now, made)
        key = f"{p['pid']}@{_iso(made)}"
        s = old[key] if isinstance(old.get(key), dict) else {}
        new[key] = s
        if s.get('killed'):
            continue
        cmd = shell_command(p['cmd'])
        if 'tx' not in s:
            f = found.get(key) or {}
            s.update(tx=str(f.get('file') or ''), bg=bool(f.get('bg')), mon=bool(f.get('mon')), tuid=str(f.get('tuid') or ''), out=str(f.get('out') or ''))
        if s.get('bg') and not s.get('out') and s.get('tuid') and int(s.get('outTries') or 0) < 5:   # its tool_result is written after the shell starts
            s['outTries'] = int(s.get('outTries') or 0) + 1
            s['out'] = out_path(tail(s['tx'], 16 * 2 ** 20), s['tuid'])
        tree, cpu, kc, st = {}, 0.0, {}, [p]
        while st:
            q = st.pop()
            if q['pid'] in tree:
                continue
            tree[q['pid']] = 1
            cpu += float(q.get('cpu') or 0)
            if q is not p:
                kc[f"{q['pid']}@{q.get('created')}"] = float(q.get('cpu') or 0)
            st.extend(kids.get(q['pid'], []))
        flat = p.get('cpu') is not None and s.get('cpu') is not None and abs(cpu - float(s['cpu'])) < 0.02
        moved = 'activeTicks' not in s or (p.get('cpu') is not None and not flat)
        base = s.get('kids') if isinstance(s.get('kids'), dict) else None
        busy = any(str(t) in gated for t in tree) or any(kc[k] - (float(base[k]) if base and k in base else 0) >= 1 for k in kc)
        s.update(cpu=cpu, kids=kc, age=round(age, 1))
        if not s.get('bg') and age < 10:
            continue   # a foreground tool call ends within the Bash tool's 10 min cap
        ot = out_of(s.get('out'))
        out_moved = bool(ot) and (ot['bytes'] != int(s.get('outBytes') or 0) or ot['ticks'] != int(s.get('outTicks') or 0))
        if ot:
            s.update(outBytes=ot['bytes'], outTicks=ot['ticks'], last=ot.get('last'))
        seen.append({'p': p, 's': s, 'key': key, 'made': made, 'age': age, 'cmd': cmd, 'tree': tree, 'cpu': cpu, 'busy': busy, 'moved': moved or out_moved, 'ot': ot})
        if sample_all or not (moved or out_moved):
            trees[key] = list(tree)   # the sample pair (and its wait) only for a shell that looks quiet
    delta = _stats('tree_delta')(trees, sampler, gap_seconds)
    hb = _p('supervise.heartbeatMinutes')
    land = land_agents()
    keep = held_dirs(board)
    for r in seen:
        p, s, made, age, cmd, tree, busy, ot = r['p'], r['s'], r['made'], r['age'], r['cmd'], r['tree'], r['busy'], r['ot']
        s['listed'] = True
        o = shell_owner(s.get('tx'), board)
        d = shell_dir(cmd)
        gone = bool(d) and not osp.exists(d)
        dl = delta.get(r['key'])
        act = r['moved'] or (dl and (dl.get('cpu', 0) >= 0.02 or dl.get('io', 0) > 0))
        now_t = now.timestamp()
        if act or not s.get('activeAt'):
            s['activeAt'] = now_t
            s['activeTicks'] = int((now_t + 62135596800) * 1e7)   # .NET ticks kept for a ps1 reader during the switch
        quiet = max(0.0, (now_t - float(s['activeAt'])) / 60)
        stuck = not act and quiet >= stuck_min and age >= stuck_min
        if not stuck:
            s['stuck'], s['stuckAt'] = 0, None
        elif not s.get('stuckAt') or _min(now, _dt(s['stuckAt'])) * 2 >= hb:
            s['stuck'], s['stuckAt'] = int(s.get('stuck') or 0) + 1, _stamp(now)
        idle = _min(now, o.get('last')) if o.get('last') else 1e9
        poll = bool(POLL_RX.search(cmd))
        owner_gone = o.get('finished') and not o.get('live') and not busy and idle >= grace
        if not owner_gone:
            s['gone'], s['goneAt'] = 0, None
        elif not s.get('goneAt') or _min(now, _dt(s['goneAt'])) * 2 >= hb:
            s['gone'], s['goneAt'] = int(s.get('gone') or 0) + 1, _stamp(now)
        why = '; '.join(x for x in (f"owner {o['name']} finished, idle {int(idle)} min" if owner_gone else '', f'dir gone: {d}' if gone else '',
                                    f"no CPU, IO or output for {int(quiet)} min, {s.get('stuck')} sweep(s)" if stuck else '') if x)
        short = f"{'monitor: ' if s.get('mon') else ''}{shell_short(cmd)}"
        one = re.sub(r'\s+', ' ', cmd).strip()
        s['owner'], s['short'] = o['name'], short
        if owner_gone and (s['gone'] >= 2 or (not poll and idle >= 20)) and auto_fix and not read_only and reap_ok(o, land, p['pid'], made.isoformat(), cmd, keep):
            kill(p['pid'], list(tree))
            s['killed'] = True
            log.write_log('calls', 'shell-kill', {'pid': p['pid'], 'owner': o['name'], 'why': why, 'dir': d, 'what': f"killed shell {p['pid']} ({why}): {one[:300]}"})
            flags.append(flag('INFO', f"auto-fixed: killed shell {p['pid']} of {o['name']} ({why}): {short}", 'Nothing to do.'))
            continue
        sstate = ', '.join(x for x in ('ORPHAN' if owner_gone or gone else '', 'STALLED' if stuck else '') if x) or 'running'
        tk = f"taskkill /PID {p['pid']} /T /F" if os.name == 'nt' else f"kill -TERM {p['pid']}"
        in_land = str(o.get('name')) in land or (o.get('session') and str(o['session']) in land)
        if sstate == 'running':
            nxt = ''
        elif o.get('coordinator'):
            nxt = f'yours: stop it (KillShell) or {tk}'
        elif owner_gone and in_land:
            nxt = f"{o['name']} holds or waits in the land queue: no kill (its land step may run here)"
        elif owner_gone:
            nxt = f'supervise -AutoFix kills it next sweep; now: {tk}'
        elif o.get('live') or busy:
            nxt = f"board msg {o['name']} to end it (live agent or busy tree: no kill)"
        else:
            nxt = f"{o['name']} ends it, else {tk}"
        rows.append({'pid': p['pid'], 'host': p['ppid'], 'short': short, 'cmd': cmd, 'owner': o['name'], 'age': round(age), 'state': sstate, 'next': nxt, 'dir': d,
                     'cpu': round(r['cpu'], 1), 'cpuNow': dl.get('pct') if dl else None, 'ioMB': round(dl['ioTotal'] / 2 ** 20, 1) if dl and dl.get('ioTotal') is not None else None,
                     'kids': len(tree) - 1, 'quiet': round(quiet), 'outKB': round(ot['bytes'] / 1024) if ot else None,
                     'outAge': round(max(0.0, _min(now, _dt(ot.get('at'))))) if ot else None, 'last': str(s.get('last') or '')})
        s60 = short[:60]
        if sstate != 'running':
            flags.append(flag('WATCH', f"SHELL {sstate} pid {p['pid']} of {o['name']} ({s60}): {why}", nxt, kind=f'SHELL {sstate}', who=o['name'], age=f'{int(age)} min', problem=f"pid {p['pid']} {s60}: {why}"))
    fin_min = _p('supervise.finishedMinutes')
    for k, g in old.items():
        if k in new or not isinstance(g, dict) or not g.get('listed'):
            continue
        if g.get('ended'):
            if (now.timestamp() - float(g.get('endedAt') or 0)) / 60 < fin_min:
                new[k] = g
            continue
        if not g.get('killed') and not read_only:
            try:
                _need('_kit.params:add_obs')('supervise.shellStuckMinutes', float(g.get('age') or 0), default=30)   # it ended on its own
            except NotImplementedError:
                pass
        ot = out_of(g.get('out'))
        if ot:
            g['last'], g['outBytes'] = ot.get('last'), ot['bytes']
        g['ended'], g['endedAt'] = True, now.timestamp()   # where it ended
        new[k] = g
    state['shells'] = new
    return {'rows': rows, 'flags': flags}


def stop_left_shells(entry, procs=None, hits=None, kill=None, board=None, land_state=None):
    """Stop-KitLeftShells: board leave: only the leaving session's own background shells (its row's transcript, started after
    it joined, child of its holder process) killed with their trees; never one whose transcript another live row or the coordinator
    shares, whose command another transcript ran at that moment, nor one working in a land queue or another live row's worktree (reap_ok)."""
    tx, ses = str(entry.get('transcript') or ''), str(entry.get('session') or '')
    if not tx or not ses:
        return []
    board = _json_files(paths.kit_path('board')) if board is None else board
    others = [b for b in board if str(b.get('session') or '') != ses]
    root = _transcript_root('claude').get('dir')
    if (root and _full(osp.dirname(tx)) == _full(root)) or any(
            b.get('status') != 'left' and b.get('transcript') and _full(b['transcript']) == _full(tx) for b in others):
        return []   # a shared transcript: no shell is provably this session's
    me = {'name': entry.get('agent'), 'session': ses}
    keep = held_dirs(others, land_state)   # land entries' dirs (its own too: a handoff's successor lands there) + live rows' worktrees
    joined, hp = _dt(entry.get('joined')), str(entry.get('holderPid') or '')
    procs = sweep_procs() if procs is None else procs
    kill = kill or (lambda pid: _kill_shell(pid, [pid]))
    hp = hp if any(str(q['pid']) == hp and agent_cli(q) for q in procs) else ''   # a holder that is no agent CLI proves nothing
    sh = agent_shells(procs)
    want = {str(p['pid']): {'cmd': shell_command(p['cmd']), 'created': p.get('created') or util.now()} for p in sh}
    if hits is None:
        hits = find_shell_transcripts(want) if want else {}
    out = []
    for p in sh:
        h = hits.get(str(p['pid']))
        w = want[str(p['pid'])]
        if not h or not h.get('bg') or h.get('shared') or _full(h['file']) != _full(tx):
            continue
        if hp and str(p.get('ppid')) != hp:
            continue   # another agent process's shell (pid ancestry: its parent is not this row's holder)
        if joined and w['created'] < joined - datetime.timedelta(minutes=1):
            continue   # older than this session's join: another holder's
        if not reap_ok(me, set(), p['pid'], w['created'].isoformat() if p.get('created') else None, w['cmd'], keep):
            continue
        kill(p['pid'])
        log.write_log('calls', 'shell-kill', {'pid': p['pid'], 'owner': str(entry.get('agent')), 'why': 'its agent left the board'})
        out.append(f"killed {'monitor' if h.get('mon') else 'shell'} {p['pid']} of {entry.get('agent')}: {shell_short(want[str(p['pid'])]['cmd'])}")
    return out


def supervise_guard_shells(auto_fix=False, sw=None):
    """Get-KitSuperviseGuardShells (section 3): flags only; rows go to sw.shell_rows."""
    if sw is not None:
        sw.shell_rows = []
    if not _within(sw, 'shells'):
        return None
    try:
        r = shell_sweep(sw.state if sw is not None else {}, _now(sw), auto_fix=auto_fix)
        if sw is not None:
            sw.shell_rows = r['rows']
        return r['flags']
    except Exception as e:
        return [flag('WATCH', f'shell sweep failed: {e}', 'Fix kitlib/bossy/lib/supervise_resources.py shell_sweep.')]


# ---- page: dashboard data (the server renders; supervise.output, publish)
def dash_url():
    """Get-KitDashUrl: http://127.0.0.1:<dashboard.port>/."""
    dp = int(_p('dashboard.port'))
    if dp < 1:
        try:
            dp = int(_need('_kit.params:spec')('dashboard.port').get('default'))
        except Exception:
            dp = 8765
    return f'http://127.0.0.1:{dp}/'


def dash_up():
    """Test-KitDashUp: the server's state names a running process that started before the state."""
    st = jsonio.read_json(osp.join(paths.kit_path('cache'), 'dash-server.json')) or {}
    if not (st.get('port') and st.get('pid')):
        return False
    if not proc.pid_alive(st['pid']):
        return False
    if not st.get('started'):
        return True
    ps = _dt(proc.pid_start(st['pid']))
    return bool(ps and ps <= _dt(st['started']) + datetime.timedelta(seconds=5))


def dash_link(path=''):
    """Get-KitDashLink: the sweep's .json (served from the report folder), else the page."""
    return f"{dash_url()}{osp.basename(path) if re.search(r'[.]json$', str(path or '')) else ''}"


def _spawn_serve():
    kb = osp.join(paths.KITLIB, 'bossy', 'kitbag.py')
    proc.spawn_hidden([proc.python_exe(), '-X', 'utf8', kb, 'serve', 'ensure'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


def start_dash_server(spawn=None):
    """Start-KitDashServer: up -> 'up'; down -> one detached kitbag.py serve ensure (KIT_SERVE=0: none) -> 'started'."""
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
    """Get-KitHealthLinesDash: start the server when down; a line only when it could not."""
    r = start_dash_server()
    return [f'dashboard server {r}'] if r.startswith('not started') else None


def supervise_flags_dash(auto_fix=False):
    """Get-KitSuperviseFlagsDash: the sweep (-AutoFix) keeps the server up; a WATCH when it could not."""
    if not auto_fix:
        return None
    r = start_dash_server()
    return [flag('WATCH', f'dashboard server {r}', 'Run kitbag.py serve run and fix what it prints.')] if r.startswith('not started') else None


def supervise_days(prev, now, days=7, stats_from=None):
    """Get-KitSuperviseDays: agents failed / left a day from the calls logs (board leave -Status failed / blocked / error)."""
    today = now.astimezone().strftime('%Y-%m-%d')
    cut = stats_from.astimezone().strftime('%Y-%m-%d') if stats_from and stats_from.year > 1970 else '0000-00-00'   # no reset: datetime.min (astimezone: Errno 22)
    kept = {str(p['day']): {'day': str(p['day']), 'final': True, 'failed': p['failed'], 'left': p['left'], 'v': 2}
            for p in prev or [] if p and p.get('final') and p.get('failed') is not None and p.get('left') is not None and int(p.get('v') or 0) >= 2}
    out = []
    for i in range(days):
        day = (now.astimezone() - datetime.timedelta(days=i)).strftime('%Y-%m-%d')
        if day < cut:
            out.append({'day': day, 'final': False, 'failed': None, 'left': None})
            continue
        if day in kept:
            out.append(kept[day])
            continue
        rec = {'day': day, 'final': day != today, 'failed': None, 'left': None, 'v': 2}
        cf = osp.join(paths.kit_path('audit'), day, 'calls.jsonl')
        if osp.isfile(cf):
            rec['failed'] = rec['left'] = 0
            st_of, who = {}, {}
            for line in open(cf, encoding='utf-8', errors='replace'):
                if '"verb":"board leave"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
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
        out.append(rec)
    return out


def supervise_series(lines, prev):
    """Get-KitSuperviseSeries: each drive's free and fill rate (disk lines, storage samples)."""
    def thin(vals, n=48):
        vals = list(vals)
        if len(vals) <= n:
            return vals
        step = len(vals) / n
        return [vals[int(i * step)] for i in range(n)]
    seen, disks = set(), []
    for l in lines or []:
        m = re.match(r'^\s*disk (\S+): ([\d.]+) GB free, (?:filling )?([+-]?[\d.]+) GB/h', str(l))
        if not m or m[1] in seen:
            continue
        dv = m[1]
        seen.add(dv)
        try:
            tot = round(shutil.disk_usage(dv if dv.endswith(('\\', '/')) else dv + os.sep).total / 2 ** 30, 1)
        except OSError:
            tot = None
        try:
            sm = list(_need('bossy.lib.storage:storage_samples')(dv, 480))
        except NotImplementedError:
            sm = []
        h1 = None
        if sm:
            ago = [s for s in sm if sm[-1]['t'] - 5400 <= s['t'] <= sm[-1]['t'] - 3600]
            if ago:
                h1 = round(sm[-1]['free'] - ago[-1]['free'], 1)
        disks.append({'drive': dv, 'at': _stamp(), 'free': float(m[2]), 'rate': float(m[3]), 'h1': h1, 'total': tot, 'series': thin(s['free'] for s in sm)})
    if not disks:
        hb = 2 * _p('supervise.heartbeatMinutes')
        disks = [d for d in ((prev or {}).get('disks') or []) if d and d.get('at') and _min(util.now(), _dt(d['at'])) <= hb]
    return {'disks': disks}


def supervise_now(lines, grace_minutes=10.0):
    """Get-KitSuperviseNow: this sweep's tile values from its lines; None = no line."""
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
        m = re.match(r'^disk (\S+): ([\d.,]+) GB free, \+?(-?[\d.,]+) GB/h(?:.*full in ([\d.,]+) h)?', l)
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


def session_groups(sess, shells):
    """Sessions + Shells as one tree (owner 2026-12-04): sessions[].agents[{name, shells}] and the session's own shells by the
    shell's host process (an agent CLI = a session's claude process); shells_other = shells of no live session."""
    out, by, other = [], {}, []
    for s in sess or []:
        g = {**s, 'agents': [a if isinstance(a, dict) else {'name': a, 'shells': []} for a in s.get('agents') or []], 'shells': []}
        out.append(g)
        by[str(s.get('holderPid'))] = g
    for x in shells or []:
        g = by.get(str(x.get('host')))
        if not g:
            other.append(x)
            continue
        a = next((a for a in g['agents'] if a['name'] == x.get('owner')), None)
        (a['shells'] if a else g['shells']).append(x)
    return {'sessions': out, 'shells_other': other}


def claude_sessions(procs):
    """bossy sessions.process_sessions on this sweep's process snapshot (sweep_procs rows as os_.sys_procs rows)."""
    rows = [{'Id': p['pid'], 'ParentId': p['ppid'], 'Name': p['name'], 'CommandLine': p['cmd'], 'Path': '', 'WorkingSet': p.get('ws') or 0,
             'Created': p.get('created')} for p in procs]
    return _need('bossy.lib.sessions:process_sessions')(rows)


def _dur(s):
    m = int(round((s or 0) / 60))
    return f'{m} min' if m < 60 else f'{m // 60} h {m % 60:02d}'


def history_html(h, hx, usage=None, board=None, live=None):
    """Sessions > History (owner 2026-12-04, refined): tiles (medians, coordinator vs agents, context per call, cache hit), ONE day
    heatmap in hours whose row groups (Coordinator, Agents by role, Workflow runs, Other) each lead with a prose line + chips, then
    a details drawer (numbers table, resume timelines) and the 24 h toggle. Same components as Resources / Trends; text carries every value."""
    try:
        return _history_html(h, hx, usage or {}, _l(board), _l(live))
    except Exception as ex:   # a failed block says so, never a silent gap
        return f"<p class=m>History view failed: {h.e(str(ex))}</p>"


def _hrs(v):
    """Hours as cells and totals show them: 21 h, 2.5 h, 25 m; none: ''."""
    v = float(v or 0)
    if v <= 0:
        return ''
    if v < 1:
        return f'{max(1, round(v * 60))} m'
    return f'{round(v)} h' if v >= 9.95 else f"{v:.1f}".rstrip('0').rstrip('.') + ' h'


def _usd(v):
    v = float(v or 0)
    return f'${v / 1000:.1f}k' if v >= 1000 else f'${v:.0f}' if v >= 100 else f'${v:.2f}'


def _step_days(st):
    """An agent step's active hours per local day: its active minutes spread by its tokens per clock hour (an estimate)."""
    from bossy.lib import supervise_stats as ss
    m = ss.num(st.get('act') if st.get('act') is not None else st.get('min'))
    per = {}
    for k, hv in (st.get('hrs') or {}).items():
        per[str(k)[:10]] = per.get(str(k)[:10], 0) + sum(ss.num(x) for x in _l(hv)[:4])
    tot = sum(per.values())
    if not tot:
        t = ss.dt(st.get('at'))
        return {t.strftime('%Y-%m-%d'): m / 60} if t and m else {}
    return {d: m / 60 * v / tot for d, v in per.items()}


def _agg(steps):
    """Agent steps (usage agentSteps / a run's steps) -> one row's numbers: cost, unpriced tokens + models, context per call, cache hit, compactions, hours per day."""
    from bossy.lib import supervise_stats as ss
    n, ps = ss.num, ss.ps
    o = {'cost': 0.0, 'unp': 0, 'um': set(), 'cxn': 0, 'cxs': 0, 'pk': 0, 'comp': 0, 'cr': 0, 'rd': 0, 'days': {}, 'tok': 0}
    for s in steps:
        o['tok'] += n(s.get('tok'))
        if s.get('cost') is None:
            o['unp'] += n(s.get('tok'))
            o['um'].add(re.sub('^claude-', '', ps(s.get('model')) or '(no model)'))
        else:
            o['cost'] += n(s['cost'])
        cx = s.get('cx') if isinstance(s.get('cx'), dict) else {}
        o['cxn'] += n(cx.get('n'))
        o['cxs'] += n(cx.get('sum'))
        o['pk'] = max(o['pk'], n(cx.get('pk')))
        o['comp'] += n(cx.get('cmp'))
        o['cr'] += n(s.get('cr'))
        o['rd'] += n(s.get('in')) + n(s.get('cr')) + n(s.get('cw'))
        for d, v in _step_days(s).items():
            o['days'][d] = o['days'].get(d, 0) + v
    o['ctx'] = o['cxs'] / o['cxn'] if o['cxn'] else None
    o['hit'] = 100 * o['cr'] / o['rd'] if o['rd'] else None
    return o


def _run_of(s, runs):
    """A workflow step session's run: its start inside the run (5 min slack); overlapping runs: the step's role first, then the latest start."""
    from bossy.lib import supervise_stats as ss
    t0, role = ss.dt(s.get('first')), ss.ps(s.get('step')).split(' · ')[0]
    pad = datetime.timedelta(minutes=5)
    c = [r for r in runs if t0 and (r0 := ss.dt(r.get('started'))) and r0 - pad <= t0 <= (ss.dt(r.get('at')) or t0) + pad]
    return max(c, key=lambda r: (bool(role) and role in ss.ps(r.get('roles')), ss.dt(r.get('started'))), default=None)


def _history_html(h, hx, usage, board, live):
    from bossy.lib import supervise_stats as ss
    e, ps, sh, n, cn = ss.enc, ss.ps, ss.heat_shade, ss.num, ss.compact_num
    sess = [s for s in _l((hx or {}).get('sessions')) if s]
    if not sess:
        return ''
    dates = list(hx.get('days') or [])
    top = [s for s in sess if not s.get('hidden') and s.get('kind', 'interactive') in ('coordinator', 'interactive')]
    steps = [s for s in _l(usage.get('agentSteps')) if isinstance(s, dict)]
    runs = [r for r in _l(usage.get('runs')) if isinstance(r, dict)]
    since = ss.dt(usage.get('since'))
    win = f" since {since.strftime('%m-%d')}" if since else ''

    def chips(cost, unp=0, um=(), ctx=None, hit=None, comp=0, pk=0):
        c = [f"<span class='chip ls' title='est. cost (budget.prices)'>{e(_usd(cost))}</span>"]
        if unp:
            c.append(f"<span class='chip warn' title='{e('not in budget.prices: ' + ', '.join(sorted(um)))}'>+{e(cn(unp))} tokens unpriced</span>")
        if ctx:
            c.append(f"<span class='chip ls' title='avg tokens the model read per call (fresh in + cache read + cache write){f' · peak {cn(pk)}' if pk else ''}'>context {e(cn(ctx))}</span>")
        if hit is not None:
            c.append(f"<span class='chip ls' title='cache read / all tokens read'>{round(hit)}% cache</span>")
        if comp:
            c.append(f"<span class='chip warn' title='context compactions: the context filled up'>{ss.rnd(comp)} compactions</span>")
        return ''.join(c)

    def day_row(name, sub, tip, days, keep=True, cls=''):   # days: {date: [hours, tokens, turns] or hours}
        vv = [days.get(d) for d in dates]
        hv = [(x[0] if isinstance(x, (list, tuple)) else x) or None for x in vv]
        tips = [(f"{_hrs(x[0]) or '0 m'} active · {cn(x[1]) or 0} tokens · {x[2]} turns" if isinstance(x, (list, tuple)) else f'{_hrs(x)} active (est.)') if x else 'idle' for x in vv]
        return {'n': name, 'subh': sub, 'title': tip, 'v': hv if keep else [None] * len(dates), 'tips': tips, 'fmt': _hrs, 'keep': keep, 'cls': cls, 'quiet': True,
                't': _hrs(sum(n(x) for x in hv if x))}

    def ctx_of(ss_):   # call-weighted context per call of sessions
        c = sum(n(s.get('calls')) for s in ss_ if s.get('ctx'))
        return sum(n(s['ctx']) * n(s.get('calls')) for s in ss_ if s.get('ctx')) / c if c else None

    def hit_of(ss_):
        rd = sum(n(s['tok']['in']) + n(s['tok']['cr']) + n(s['tok']['cw']) for s in ss_)
        return 100 * sum(n(s['tok']['cr']) for s in ss_) / rd if rd else None
    now_by, live_role = {}, {}
    for b in board:   # live board agents: by role, and under their session (the transcript sits in <session>/subagents)
        who = ps(b.get('agent')) + (f" ({ps(b.get('run'))})" if b.get('run') else '')
        live_role.setdefault(ps(b.get('type')), []).append(who)
        m = re.search(r'([0-9a-f]{8}-[0-9a-f-]{27})[\\/]subagents', ps(b.get('transcript')))
        if m:
            now_by.setdefault(m.group(1), []).append(who)
    lname = {ps(x.get('session')): ps(x.get('name')) for x in live if isinstance(x, dict) and x.get('session')}
    rows = []
    # coordinator: the owner's interactive sessions; role + live name, Claude's title under it, the resume command on a copy chip
    c_days = lambda s: {d: [v[0] / 60, v[1], v[2]] for d, v in (s.get('days') or {}).items()}
    tc = sum(s['active'] for s in top) / 3600
    rows.append({'hd': 'Coordinator', 'g': 'coord', 'cn': len(top),
                 'ex': e(f"{len(top)} sessions · {_hrs(tc) or '0 m'} active · {sum(s['turns'] for s in top)} turns · {sum(s['resumes'] for s in top)} resumes · "
                         f"{sum(s['agents'] for s in top)} agents spawned") + chips(sum(n(s.get('cost')) for s in top), sum(n(s.get('unpriced')) for s in top),
                                                                                   {m for s in top for m in _l(s.get('unpricedModels'))}, ctx_of(top), hit_of(top), sum(s['compactions'] for s in top))})
    for s in top:
        nw = now_by.get(s['id'])
        cp = f"<code class=cp data-cp='claude --resume {e(s['id'])}' title='click: copy claude --resume {e(s['id'])}'>copy resume</code>"
        sub = (e(s['title']) + (f" · now: {e(', '.join(nw))}" if nw else '') + f" · last {h.when(s['last'])} · {cp}"
               + chips(s.get('cost'), s.get('unpriced'), _l(s.get('unpricedModels')), s.get('ctx'), None, s['compactions'], s.get('ctxPk')))
        lab = s.get('kind', 'interactive') + (f" · {lname[s['id']]}" if s['id'] in lname else '')
        rows.append(day_row(lab, sub, f"session {s['id']} · {s['title']}", c_days(s)))
    # agents by role: the Agent-tool spawns of the usage pass (its window); live board agents named
    by_role = {}
    for s in steps:
        by_role.setdefault(ps(s.get('role')) or 'agent', []).append(s)
    ag = _agg(steps)
    rows.append({'hd': 'Agents by role', 'g': 'agents', 'cn': len(steps),
                 'ex': e(f"{len(steps)} spawns in {len(by_role)} roles{win} · {_hrs(sum(ag['days'].values())) or '0 m'} agent time (est.)")
                 + chips(ag['cost'], ag['unp'], ag['um'], ag['ctx'], ag['hit'], ag['comp'], ag['pk'])})
    for role, ss_ in sorted(by_role.items(), key=lambda kv: -len(kv[1])):
        a = _agg(ss_)
        last = max(ss_, key=lambda s: ps(s.get('at')))
        lr = live_role.get(role)
        sub = e(f"{len(ss_)} spawns") + (f" · now: {e(', '.join(lr))}" if lr else '') + chips(a['cost'], a['unp'], a['um'], comp=a['comp'])
        hit = f" · {round(a['hit'])}% cache" if a['hit'] is not None else ''
        tip = (f"{role}: {len(ss_)} Agent-tool spawns{win} · latest: {ps(last.get('label'))} · context {cn(a['ctx']) or '—'} per call{hit}"
               ' · cells: active hours spread by tokens per hour (est.)')
        rows.append(day_row(role, sub, tip, a['days']))
    # workflow runs: one row per run; its workflow step sessions (a harness-started CLI) fold into it by time
    wf_s = [s for s in sess if s.get('kind') == 'workflow']
    fold_of, left = {}, []
    for s in wf_s:
        r = _run_of(s, runs)
        (fold_of.setdefault(r['id'], []) if r else left).append(s)
    rows.append({'hd': 'Workflow runs', 'g': 'runs', 'cn': len(runs),
                 'ex': e(f"{len(runs)} runs{win} · {sum(int(n(r.get('done'))) for r in runs)}/{sum(int(n(r.get('total'))) for r in runs)} steps · "
                         f"{sum(int(n(r.get('merged'))) for r in runs)} MRs merged · {len(wf_s) - len(left)} step sessions folded in"
                         + (f', {len(left)} matched no run' if left else ''))
                 + chips(sum(n(r.get('cost')) for r in runs) + sum(n(s.get('cost')) for s in wf_s))})
    for r in runs:
        a = _agg(_l(r.get('steps')) or [r])
        fs = fold_of.get(r['id'], [])
        for s in fs:
            for d, v in c_days(s).items():
                a['days'][d] = a['days'].get(d, 0) + v[0]
        tasks = ', '.join(ps(t) for t in _l(r.get('tasks'))[:3])
        sub = (e(f"{ps(r.get('status'))} · {ps(r.get('done'))}/{ps(r.get('total'))} steps" + (f' · +{len(fs)} step sessions' if fs else ''))
               + chips(a['cost'] + sum(n(s.get('cost')) for s in fs), a['unp'], a['um'], comp=a['comp']))
        tip = ' · '.join(x for x in (f"run {ps(r.get('run'))} ({ps(r.get('id'))})", ps(r.get('label')), tasks and f'task {tasks}', ps(r.get('roles')),
                                     f"context {cn(a['ctx'])} per call" if a['ctx'] else '', 'cells: active hours (est.)') if x)
        rows.append(day_row(ps(r.get('run')), sub, tip, a['days'], cls='fh l-fixed'))
    if left:
        sub = e(f"{len(left)} sessions · roles: {', '.join(sorted({ps(s.get('step')).split(' · ')[0] for s in left if s.get('step')})) or '—'}") + chips(sum(n(s.get('cost')) for s in left))
        dd = {}
        for s in left:
            for d, v in c_days(s).items():
                dd[d] = dd.get(d, 0) + v[0]
        rows.append(day_row('step sessions, no run matched', sub, 'workflow step sessions whose start falls in no run of the usage window', dd))
    # other: headless calls, empty sessions; under 2 min with no tokens: folded behind the idle-rows toggle
    oth = [s for s in sess if s not in top and s.get('kind') != 'workflow']
    rows.append({'hd': 'Other', 'g': 'other', 'cn': len(oth),
                 'ex': e(f"{len([s for s in oth if s.get('kind') == 'headless'])} headless calls · {len([s for s in oth if s.get('kind') == 'empty'])} empty · "
                         f"{len([s for s in oth if s.get('hidden')])} under 2 min with no tokens (folded)")})
    for s in oth:
        rows.append(day_row(f"{s.get('kind', 'session')} · {ps(s['title'])[:30]}", '', f"session {s['id']} · {s['title']} · {_usd(s.get('cost'))}", c_days(s), keep=False))
    heat = ss.day_heat(rows, dates, 'Sessions — active per day', f'{len(dates)} d')
    heat = re.sub(r"<div class=rgg data-g='dg-(agents|runs|other)'><div class='gk rgh dgh'><button type=button class=rgb aria-expanded=true>",   # Resources' pattern: later groups start folded
                  r"<div class='rgg cl' data-g='dg-\1'><div class='gk rgh dgh'><button type=button class=rgb aria-expanded=false>", heat)
    leg = h.legend('cell = active hours that day · agents and runs: est.', 'a cell = active hours that day (gaps over idle.beatMinutes not counted); agent and run rows spread each spawn\'s '
                   'active minutes over its hours by tokens (an estimate); right column = the window total · chips: est. cost (budget.prices), avg context per model call, cache hit, compactions')
    # tiles: medians first, coordinator vs agents, context per call, cache hit
    def med(xs):
        xs = sorted(n(x) for x in xs if x is not None)
        return (xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2) if xs else None
    act = [s['active'] for s in top]
    md = med(act)
    tc_cost = sum(n(s.get('cost')) for s in top)
    rc = sum(n(r.get('cost')) for r in runs)
    wf_cost = sum(n(s.get('cost')) for s in wf_s)
    cx_c = ctx_of(top)
    hit_all = (100 * (sum(n(s['tok']['cr']) for s in top) + ag['cr']) / (sum(n(s['tok']['in']) + n(s['tok']['cr']) + n(s['tok']['cw']) for s in top) + ag['rd'])
               if sum(n(s['tok']['in']) + n(s['tok']['cr']) + n(s['tok']['cw']) for s in top) + ag['rd'] else None)
    comp = sum(s['compactions'] for s in top) + ag['comp']
    kt = [{'v': _dur(md) if md is not None else '—', 'l': 'median session', 'tip': f"median active time of {len(act)} coordinator sessions · avg {_dur(sum(act) / len(act)) if act else '—'}"},
          {'v': _hrs(tc) or '0 m', 'l': f'coordinator · {_usd(tc_cost)}', 'tip': f"coordinator sessions: {_hrs(tc)} active, est. {_usd(tc_cost)} ({len(dates)} d)"},
          {'v': str(len(steps)), 'l': f"agents · {_usd(ag['cost'] + rc + wf_cost)}",
           'tip': f"{len(steps)} Agent-tool spawns + {len(runs)} workflow runs{win} + {len(wf_s)} step sessions: est. {_usd(ag['cost'])} + {_usd(rc)} + {_usd(wf_cost)}"},
          {'v': cn(cx_c) if cx_c else '—', 'l': 'context per call · coordinator', 'tip': 'call-weighted avg tokens the model read per call (fresh in + cache read + cache write)'},
          {'v': cn(ag['ctx']) if ag['ctx'] else '—', 'l': 'context per call · agents', 'tip': f"avg over {ss.rnd(ag['cxn'])} agent calls{win}"},
          {'v': f'{round(hit_all)}' if hit_all is not None else '—', 'u': '%', 'l': 'cache hit', 'tip': 'cache read / all tokens read, coordinator + agents'},
          {'v': str(ss.rnd(comp)), 'l': 'compactions', 't': 'watch' if comp else None, 'tip': 'context compactions: coordinator + agents'}]
    at = h.at
    h0 = (at - datetime.timedelta(hours=23)).replace(minute=0, second=0, microsecond=0)
    hk = lambda s, i: n((s.get('hours') or {}).get((h0 + datetime.timedelta(hours=i)).strftime('%Y-%m-%d %H')))
    hrs = ''.join(f"<div class=gk><span class=gn title='{e(s['title'])}'>{e(s.get('kind', 'session'))}<small>{e(ps(s['title'])[:40])}</small></span>"
                  + ss.heat_cells([[hk(s, i)] for i in range(24)], h0, f"{s['title']} active minutes per hour", lambda hv: f'{ss.heat_num(hv[0]) or 0} min active',
                                  cell=lambda hv: [sh(n(hv[0]) / 60), ss.heat_num(hv[0])])
                  + f"<span class=gc>{_hrs(sum(hk(s, i) for i in range(24)) / 60)}</span></div>" for s in top)
    hrs = f"<div id=sh-hours class='gks w1' hidden>{hrs}</div>"

    def detail(s):
        segs = _l(s.get('segs'))
        lm = max([n(x[2]) for x in segs] + [1])
        tl = ''.join(f"<div class=shr><span class=shl>{e(_hm(a, '%m-%d %H:%M'))} → {e(_hm(b, '%m-%d %H:%M'))}</span><span class=shb><i class={'hi' if sh(n(m) / lm) >= 55 else ''} "
                     f"style='--a:{sh(n(m) / lm)}%;width:{max(2, round(100 * n(m) / lm))}%'></i></span><b>{e(_dur(m))}</b></div>" for a, b, m in segs)
        return h.fold(f"sh-{re.sub(r'[^\w-]', '', ps(s['id']))[:12]}", ps(s['title']), {'h': f"{s['resumes']} resumes · {e(_dur(s['active']))}"},
                      f"<p class=m>Resume timeline (process start → end)</p><div class=sht>{tl}</div>", tag='h4', cls='sub')
    pt = lambda v: '—' if v is None else (f'{ss.rnd(v / 60)} min' if v >= 60 else f'{ss.rnd(v)} s')
    table = h.table(['~Session', 'Resumes', 'Active', 'Longest', 'Turns', 'Per turn', 'Out', 'Cache read', 'Cache write', 'Context', 'Compactions', 'Agents', 'Tools', 'Cost'],
                    [[{'h': f"<b>{e(s.get('kind', 'session'))}</b> {e(s['title'])}"}, s['resumes'], _dur(s['active']), _dur(s['longest']), s['turns'], pt(s.get('perTurn')),
                      cn(s['tok']['out']) or '0', cn(s['tok']['cr']) or '0', cn(s['tok']['cw']) or '0', cn(s.get('ctx')) or '—', s['compactions'], s['agents'],
                      {'h': f"<span title='{e(' · '.join(f'{a} {b}' for a, b in _l(s.get('top'))))}'>{e(cn(s['tools']) or '0')}</span>"}, _usd(s.get('cost'))] for s in top])
    drawer = h.fold('sh-details', 'Session details', len(top), f"<div class='sxb shx'>{table}</div>{''.join(detail(s) for s in top)}", tag='h4', cls='sub')
    inner = (f"{ss.tiles(kt)}{heat}{leg}<button type=button class=ga data-tg=sh-hours aria-expanded=false>24 h</button>{hrs}{drawer}")
    return h.fold('ss-history', 'History', f"{len(top)} coordinator sessions · {len(steps)} agent spawns · {len(runs)} runs · {len(dates)} d", inner, cls='sub')


HISTORY_CSS = ('.shx .ht,.shs .ht{background:color-mix(in srgb,var(--slate) var(--a),var(--sf2))}.shx .ht{display:block;padding:1px 4px;border-radius:2px;'
               'font-variant-numeric:tabular-nums;white-space:nowrap}.shx .ht.hi,.shs .ht.hi,.shs .ht.hi>*{color:var(--hmt,var(--fg))}'
               '.sht{display:grid;gap:3px;margin:4px 0 8px}.shr{display:grid;grid-template-columns:minmax(0,22em) 1fr auto;gap:8px;align-items:center}'
               '.shb{display:block;height:12px;background:var(--sf2);border-radius:2px}.shb i{display:block;height:100%;border-radius:2px;'
               'background:color-mix(in srgb,var(--slate) var(--a),var(--sf2))}@media(max-width:700px){.shr{grid-template-columns:1fr auto}.shb{grid-column:1/-1;order:1}}')


def _try(errs, name, fn, default=None):
    try:
        return fn()
    except Exception as e:
        if errs is not None:
            errs.append(f'{name}: {e}')
        return default


def write_supervise_html(d, sweep_lines, nxt, flags=None):
    """Write-KitSuperviseHtml: the dashboard data (heavy tier): supervise-report.json + the section files (dash_live.write_dash_files:
    tuning.js / runs.js / machine.js written only when their text changed). Returns the page path; failure: a WATCH and ''.
    d: {at (datetime), flags, info, rows, resources, shells, mem, keepFree}; flags: the verb's list (a WATCH appended)."""
    dl_mod = 'bossy.lib.dash_live'
    try:
        rk = {'ACT': 0, 'WATCH': 1, 'INFO': 2}
        at = d['at']
        pj = re.sub(r'\.[^.\\/]*$', '', paths.kit_path('supervise-report', create=True)) + '.json'
        page = _need(f'{dl_mod}:dash_shell')()
        prior = _need(f'{dl_mod}:read_dash_json')(pj) or {}
        fl = sorted(list(d.get('flags') or []) + [flag('INFO', x, '') for x in d.get('info') or [] if x], key=lambda f: rk.get(str(f.get('level')), 3))
        fixed_n = sum(1 for f in fl if f.get('level') == 'INFO' and str(f.get('what')).startswith('auto-fixed:'))
        hist = ([{'at': _stamp(at), 'flags': [{'level': f['level'], 'what': f['what']} for f in d.get('flags') or [] if f.get('level') != 'INFO'],
                  'active': sum(1 for r in d.get('rows') or [] if r.get('state') != 'FINISHED'), 'fixed': fixed_n}] + [h for h in prior.get('history') or [] if h])[:int(_p('supervise.historySweeps', 12))]
        pst = prior.get('stats') or {}
        series = _try(None, 'series', lambda: supervise_series(list(sweep_lines) + [f.get('what') for f in fl], pst), {'disks': []})
        now_t = _try(None, 'now', lambda: supervise_now(sweep_lines, _p('idle.graceMinutes')))
        if now_t and not now_t['disks']:   # storage skipped this sweep: the last disk values
            now_t['disks'] = [{'drive': x['drive'], 'free': x['free'], 'rate': x['rate'], 'ttf': None} for x in series['disks'] if x]
        days_keep = _p('supervise.statsDays', 7)
        samples = [s for s in pst.get('live') or [] if s and s.get('at') and (at - _dt(s['at'])).total_seconds() / 86400 < days_keep and _dt(s['at']) < at]
        if len(samples) >= 2 and _min(_dt(samples[-1]['at']), _dt(samples[-2]['at'])) < _p('supervise.heartbeatMinutes'):
            samples = samples[:-1]
        from _kit import host
        if now_t:
            rs = {str(r['name']): {'gb': r.get('gb'), 'by': str(r.get('by') or '')} for r in d.get('resources') or [] if r.get('name')}
            rsw = [r for r in (_try(None, 'repos', lambda: host.repo_sweep(), {}) or {}).get('repos') or [] if r]
            samples.append({'at': _stamp(at), 'run': now_t['run'], 'mem': now_t['mem'], 'gq': now_t['gq'], 'gw': now_t['gw'], 'seats': now_t['seats'], 'secs': now_t['secs'],
                            'br': sum(int(r.get('branches') or 0) for r in rsw) if rsw else None, 'wt': sum(int(r.get('worktrees') or 0) for r in rsw) if rsw else None,
                            'rp': {str(r['repo']): [int(r.get('branches') or 0), int(r.get('worktrees') or 0)] for r in rsw if r.get('repo')} if rsw else None,
                            'disks': {x['drive']: x['free'] for x in now_t['disks']}, 'res': rs})
        serr = []
        stats_from = _try(serr, 'cutoff', lambda: _need('bossy.lib.usage:stats_cutoff')())
        at_n = _stats('dt')(at)   # supervise_stats compares naive local times (its dt()); no reset (datetime.min): None
        sf_n = _stats('dt')(stats_from) if stats_from and stats_from.year > 1970 else None
        dlive = _try(serr, 'live', lambda: _need(f'{dl_mod}:dash_live')(), {}) or {}
        usage = dlive.get('usage')
        st = {'keepFree': d.get('keepFree'), 'usage': usage, 'repos': _try(None, 'repos', lambda: host.repo_sweep()),
              'sync': _try(serr, 'repo sync', lambda: list(_need('crafty.lib.wt_pool:repo_sync_state')()), []),
              'days': _try(serr, 'days', lambda: supervise_days(pst.get('days'), at, stats_from=stats_from), []),
              'disks': series['disks'], 'now': now_t, 'live': samples,
              'paramDays': _try(serr, 'param days', lambda: list(_stats('param_days')(at_n)), []),
              'params': _try(serr, 'params', lambda: _params_rows(), [])}
        st['settings'] = _try(serr, 'settings', lambda: _need('bossy.lib.settings_edit:supervise_settings')(st['params']))
        kb = osp.join(paths.KITLIB, 'bossy', 'kitbag.py')

        def kitbag_json(args, ok_max, name):
            r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', kb] + args, 120)
            if r.code > ok_max:
                raise RuntimeError(f'{name} exit {r.code}: {r.err.strip()}')
            return json.loads(r.out)
        st['setx'] = _try(serr, 'settings', lambda: kitbag_json(['settings', 'dash', '--json'], 0, 'settings dash'))   # page only
        st['tests'] = _try(serr, 'kit tests', lambda: kitbag_json(['tests', 'stats', '--json'], 1, 'tests stats'))
        keep = ('tag', 'why', 'role', 'who', 'run', 'kind', 'tokens', 'what', 'runs')
        st['waste'] = _try(serr, 'waste', lambda: [{k: w.get(k) for k in keep} for w in _need('bossy.lib.usage:waste_items')(list(_need('bossy.lib.usage:context_steps')(usage)))], [])
        st['gate'] = _try(serr, 'gate', lambda: _stats('gate_stats')(at_n, list(d.get('resources') or []), stats_from=sf_n))
        st['waits'] = _try(None, 'waits', lambda: _stats('lease_waits')(at_n, stats_from=sf_n))
        st['qa'] = _try(None, 'qa', lambda: _need('bossy.lib.outcomes:qa_days')(at, stats_from=stats_from))
        st['plan'] = _try(None, 'plan', lambda: _need('bossy.lib.testplan:plan_days')(at))
        st['cpu'] = _try(serr, 'cpu', lambda: _stats('update_cpu_stats')(pst.get('cpu'), at, list(d.get('shells') or []), list(d.get('resources') or [])), pst.get('cpu'))

        def writes():
            wc = jsonio.read_json(osp.join(paths.kit_path('cache'), 'supervise-writes.json')) or {}
            if not wc.get('at'):
                return None
            hist_rows = []
            dw = paths.kit_path('disk-writes')
            if osp.isfile(dw):
                for line in open(dw, encoding='utf-8', errors='replace'):
                    try:
                        hist_rows.append(json.loads(line))
                    except ValueError:
                        pass
            return _stats('write_view')(list(wc.get('samples') or []), hist_rows, at_n)
        st['writes'] = _try(None, 'writes', writes)
        st['flagHours'] = _try(serr, 'flag hours', lambda: _stats('update_flag_hours')(pst.get('flagHours'), at, fl), list(pst.get('flagHours') or []))
        # a failed source keeps its last data or none: the sweep says which, never a silent stale section
        if serr:
            st['errs'] = serr
            w2 = flag('WATCH', f"dashboard data not updated this sweep: {'; '.join(serr)}", 'Fix the named source (bossy/lib/supervise_stats.py); its section shows its last data.')
            fl.append(w2)
            d['flags'] = list(d.get('flags') or []) + [w2]
            if isinstance(flags, list):
                flags.append(w2)
        os_next = _try(None, 'os next', lambda: _stamp(_need('bossy.lib.os_timer:next_sweep')(at)))
        sx = _try(None, 'sessions', lambda: claude_sessions(sweep_procs()), {}) or {}   # the sweep's one snapshot; none: every shell under Other shells
        grp = session_groups(sx.get('sessions'), d.get('shells'))
        j = {'at': _stamp(at), 'next': nxt, 'osNext': os_next, 'flags': fl, 'agents': list(d.get('rows') or []), 'boardLive': dlive.get('boardLive'), 'mem': d.get('mem'),
             'resources': list(d.get('resources') or []), 'sessions': grp['sessions'], 'shells_other': grp['shells_other'], 'claude_other': list(sx.get('other') or []),
             'sessionHistory': _try(None, 'session history', lambda: _need('bossy.lib.session_history:history')(at)), 'history': hist, 'stats': st}
        _need(f'{dl_mod}:write_dash_json')(pj, j)
        _need(f'{dl_mod}:write_dash_files')(j, osp.dirname(pj))   # changed files only
        return page
    except Exception as e:
        import traceback
        tb = traceback.extract_tb(e.__traceback__)
        e = f"{e} (at {', '.join(f'{osp.basename(t.filename)}:{t.lineno}' for t in tb[-3:])})"   # the page and WATCH name the failing line
        w = flag('WATCH', f'supervise page failed: {e}', 'Fix kitlib/bossy/lib/supervise_resources.py write_supervise_html.')
        d['flags'] = list(d.get('flags') or []) + [w]
        if isinstance(flags, list):
            flags.append(w)
        try:   # a failed build never leaves the last good page passing for this sweep
            import html
            ep = _need(f'{dl_mod}:dash_shell')()
            os.makedirs(osp.dirname(ep), exist_ok=True)
            jsonio.write_atomic(ep, f"<!doctype html><meta charset=utf-8><title>Supervisor</title><body style='font:14px system-ui;padding:20px'><h1>Supervisor page failed</h1><p>{html.escape(datetime.datetime.now().strftime('%Y-%m-%d %H:%M') + ': ' + str(e))}</p><p>The sweep's flags and report still ran; the next sweep rebuilds this page.</p>")
        except Exception:
            pass
        return ''


class PageHelpers(dict):
    """The page helpers of Format-KitSuperviseHtml (the ps1's dynamic scope): h['e'] and h.e both work."""
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k) from None


def page_helpers(j, only=()):
    """Format-KitSuperviseHtml L701-756: e, n1, at, when, min_ago, st_cls, bar, fold, section, table, grid, task_a, mr_a, icv, item,
    is_fin, long; j and st ride along (cards read h.j / h.st)."""
    from bossy.lib import supervise_stats as ss
    e, n1, ps = ss.enc, ss.n1, ss.ps
    j = j or {}
    h = PageHelpers(j=j, st=j.get('stats') or {}, e=e, n1=n1, want=lambda n: not only or n in only)
    at = ss.dt(j.get('at')) or datetime.datetime.now()
    h['at'] = at

    def ago(x):
        t = ss.dt(x)
        if not t:
            return ''
        m = ss.rnd(max(0.0, (at - t).total_seconds() / 60))
        return 'now' if m < 1 else f'{m} min' if m < 60 else f'{m // 60} h {m % 60} min' if m < 1440 else f'{m // 1440} d'

    def when(x):
        t = ss.dt(x)
        if not t:
            return '<span class=m>—</span>'
        return (f"<span class=tm>{t.strftime('%H:%M' if t.date() == at.date() else '%m-%d %H:%M')} · </span>"
                f"<span class=ago data-t='{ss.iso_o(t)}' title='{t.strftime('%Y-%m-%d %H:%M')}'>{ago(x)}</span>")   # .ago: the page JS recounts it live

    def min_ago(v):
        m = re.match(r'^\s*(\d+(?:\.\d+)?)(?: min)?\s*$', ps(v), re.I)
        return when(at - datetime.timedelta(minutes=float(m.group(1)))) if m else e(v)

    def st_cls(s):
        s = ps(s)
        return 's-stuck' if re.search('STUCK', s, re.I) else 's-act' if re.match('^ACTIVE', s, re.I) else 's-fin' if re.match('^FINISHED', s, re.I) else 's-oth'

    def bar(v, mx, label, tone=''):
        v, mx = ss.num(v), ss.num(mx)
        if mx <= 0:
            return ''
        pc = min(100.0, 100 * v / mx)
        bc = tone or ('act' if pc >= 100 else 'watch' if pc >= 80 else 'sage')
        return f"<span class=bar><i class={bc} style='width:{n1(pc)}%'></i></span><span class=bl>{e(label)}</span>"

    def fold(id_, title, count, inner='', open=False, tag='h3', cls='', extra=''):
        none = not isinstance(count, dict) and ps(count) == '0'
        cnt = f"<span class=cnt>({count['h'] if isinstance(count, dict) else e(count)})</span>" if isinstance(count, dict) or ps(count) != '' else ''
        return (f"<details class='sec {cls}{' none' if none else ''}' id=sec-{id_}{' open' if open and not none else ''}><summary><{tag}>{e(title)}</{tag}>{cnt}{extra}</summary>"
                f"{'' if none else f'<div class=bd>{inner}</div>'}</details>")

    def section(id_, title, count, inner, open=False, extra=''):
        return fold(id_, title, count, inner, open=open, tag='h2', cls='top', extra=extra)

    def table(cols, rows):
        rs = list(rows or [])
        if not rs:
            return '<p class=empty>None</p>'
        lo = [ps(c).startswith('~') for c in cols]
        cn = [ps(c).lstrip('~') for c in cols]
        th = ''.join(f"<th{' class=lo' if lo[ci] else ''}>{e(cn[ci])}</th>" for ci in range(len(cn)))
        trs = []
        for ri, r in enumerate(rs):
            r = r if isinstance(r, (list, tuple)) else [r]
            tds = []
            for ci, cv in enumerate(r):
                dk = f"data-k='{e(cn[ci] if ci < len(cn) else '')}'{' class=lo' if ci < len(lo) and lo[ci] else ''}"
                tds.append(f"<td {dk}>{cv['h']}</td>" if isinstance(cv, dict) else f"<td {dk}>{re.sub(r'([|/\\])', r'\1<wbr>', e(cv))}</td>")
            trs.append(f"<tr class={chr(39) + 'f more' + chr(39) if ri >= 10 else 'f'}>{''.join(tds)}</tr>")
        more = f"<button type=button class=sa data-n={len(rs)}>Show all ({len(rs)})</button>" if len(rs) > 10 else ''
        return f"<div class=tw><table><tr>{th}</tr>{''.join(trs)}</table>{more}</div>"   # <wbr>: keys and paths break at | / \

    def grid(cls, mn, items, mx=0, tag='div'):
        mas = '' if re.search(r'\bmach\b', cls) else f" data-mas{' data-fill' if re.search(r'\b(stats|res)\b', cls) else ''}"
        return f"<{tag} class='cg {cls}' style='--cmin:{mn}{f';--cmax:{mx}' if mx else ''}'{mas}>{''.join(x for x in items or [] if x)}</{tag}>"
    memo = {}

    def lnk(lk):
        return f"<a class=xl href='{e(lk.get('url'))}' target=_blank rel=noopener>{e(lk.get('text'))}</a>" if lk.get('url') else f"<span class=xl>{e(lk.get('text'))}</span>"

    def task_a(i):
        from _kit import host
        k = f't|{i}'
        if k not in memo:
            memo[k] = lnk(host.task_link(i))
        return memo[k]

    def mr_a(ref):
        from _kit import host
        k = f'm|{ref}'
        if k not in memo:
            memo[k] = lnk(host.mr_link(ref))
        return memo[k]

    def icv(ico, label, v, unit=''):
        return f"<span class='iv{' z' if re.match(r'^[0—]$', ps(v)) else ''}'>{ss.format_icon(ico, label)}{ps(v)}{f'<small>{unit}</small>' if unit else ''}</span>"

    def item(name, sub, inner='', tail=''):
        return f"<div class='ci f' title='{e(f'{name} · {sub}')}'><div class=tn>{e(name)}{tail}</div><div class=sm>{e(sub)}</div>{inner}</div>"
    nxt = re.search(r'(\d+(?:\.\d+)?)', ps(j.get('next')))
    h['next_min'] = float(nxt.group(1)) if nxt else 15.0
    hb = ss.num(ss.param('supervise.heartbeatMinutes'))
    h['hb_min'] = hb if hb > 0 else h['next_min']

    def is_fin(a):   # stopped / crashed with no progress for one heartbeat: finished
        s = ps(a.get('state'))
        if s == 'FINISHED':
            return True
        if not re.match('^(STOPPED|CRASHED)', s, re.I):
            return False
        lt = ss.dt(a.get('last') or a.get('since'))
        return bool(lt) and (at - lt).total_seconds() / 60 > h['hb_min']

    def brief(t):   # a flag over 25 words: a one-line summary
        s = re.sub(r'(?:[A-Za-z]:)?(?:[^\s:()]*[\\/]){2,}([^\s\\/:()]+)', r'\1', re.sub(r'\([^()]{40,}\)', '(…)', t))
        wd = [w for w in re.split(r'\s+', s) if w]
        return ' '.join(wd[:25]) + ' …' if len(wd) > 25 else s

    def long(t):
        t = ps(t)
        if len([w for w in re.split(r'\s+', t) if w]) <= 25:
            return e(t)
        return f"<details class=lx><summary>{e(brief(t))}</summary><div class=lf>{e(t)}</div></details>"
    h.update(ago=ago, when=when, min_ago=min_ago, st_cls=st_cls, bar=bar, fold=fold, section=section, table=table, grid=grid, task_a=task_a, mr_a=mr_a,
             icv=icv, item=item, is_fin=is_fin, brief=brief, long=long, day_key=lambda back: (at - datetime.timedelta(days=back)).strftime('%Y-%m-%d'))
    from bossy.lib import usage as us   # outcomes.format_delivery_html reads these four (the ps1 took them by dynamic scope)
    h.update(tiles=ss.tiles, day_heat=ss.day_heat, legend=us.legend, split_legend=us.split_legend)
    return h


def _l(v):
    """@($v) minus nulls."""
    return [x for x in (v if isinstance(v, (list, tuple)) else [v]) if x not in (None, '')]


def _member(o, k):
    """Get-KitMember: a dict's key (case-insensitive like a PS property), None when absent."""
    if not isinstance(o, dict):
        return None
    if k in o:
        return o[k]
    lk = str(k).lower()
    return next((v for kk, v in o.items() if str(kk).lower() == lk), None)


def _try_need(target, *a, default=None, **kw):
    try:
        return util.need(target)(*a, **kw)
    except NotImplementedError:
        return default


def _sx_call(fn, x):
    try:
        return fn(x)
    except Exception:
        return None


def format_supervise_html(j, pages=None, parts=False, only=()):
    """Format-KitSuperviseHtml: the page (or parts={shell, secs, names}); pages: filled with run id -> run page; only: just those sections."""
    import urllib.parse
    from bossy.lib import supervise_stats as ss
    from bossy.lib import usage as us
    from bossy.lib import dash_live as dl
    h = page_helpers(j, only)
    j, st, e, n1, ps, at, want = h.j, h.st, h.e, h.n1, ss.ps, h.at, h.want
    when, fold, section, table, task_a = h.when, h.fold, h.section, h.table, h.task_a
    num, rnd, dt = ss.num, ss.rnd, ss.dt
    nw_ = lambda: datetime.timedelta
    # L730-753: agents (one agent = one row: a QA run's board row joins its live workflow), counts, memory, disks
    agents = _l(j.get('agents'))
    flags = _l(j.get('flags'))
    qa_of = {}
    for w in ss._uniq([ps(a.get('run')) for a in agents if re.search(r'\(workflow\)$', ps(a.get('name')), re.I) and ps(a.get('run'))]):
        rds = []
        for lf in glob.glob(osp.join(glob.escape(paths.kit_path('launches')), f'self-*{w}*.json')):
            lr = _read(lf)
            if lr and ps(lr.get('run')) == w and ps(lr.get('runDir')):
                rds.append(osp.basename(ps(lr['runDir']).rstrip('\\/')))
        rds = ss._uniq(rds)
        if len(rds) == 1:
            qa_of[rds[0]] = w
    if qa_of:
        have = {f"{ps(a.get('run'))}|{ps(a.get('name'))}" for a in agents if ps(a.get('run')) not in qa_of}
        ag2 = []
        for a in agents:
            if ps(a.get('run')) not in qa_of:
                ag2.append(a)
                continue
            w = qa_of[ps(a.get('run'))]
            if f"{w}|{ps(a.get('name'))}" not in have:
                ag2.append(dict(a, run=w))
        agents = ag2
    n_act = sum(1 for f in flags if ps(f.get('level')).upper() == 'ACT')
    n_watch = sum(1 for f in flags if ps(f.get('level')).upper() == 'WATCH')
    next_min = h.next_min
    mt = re.search(r'\((.+)\)\s*$', ps(j.get('next')))
    nx_tail = f' · {mt.group(1)}' if mt else ''
    due_min = next_min
    os_next = dt(j.get('osNext'))
    if os_next:
        due_min = round((os_next - at).total_seconds() / 60, 1)
        nx_tail = f' · OS timer{nx_tail}'
    mem = j.get('mem') or {}
    tot, avail = num(mem.get('TotalGB')), num(mem.get('AvailGB'))
    used = tot - avail
    disk_lv = {}
    for f in flags:
        if ps(f.get('level')).upper() in ('ACT', 'WATCH'):
            md = re.match(r'^disk (\S+?):', ps(f.get('what')), re.I)
            if md and disk_lv.get(md.group(1)) != 'ACT':
                disk_lv[md.group(1)] = f.get('level')
    lv_rank = lambda dv: {'ACT': 0, 'WATCH': 1}.get(ps(disk_lv.get(ps(dv))).upper(), 2)
    disks = sorted(_l(st.get('disks')), key=lambda x: (lv_rank(x.get('drive')), num(x.get('free'))))   # every watched drive, a flagged one first

    def disk_tone(dv, hot='hot', warn='warn'):
        lvd = ps(disk_lv.get(ps(dv))).upper()
        return hot if lvd == 'ACT' else warn if lvd == 'WATCH' else ''

    def disk_rate(dk, short=False):   # rate: GB/h over 11 min; the last hour's net change shows a drop it hides
        r = num(dk.get('rate'))
        h1 = next((x.get('h1') for x in _l(st.get('disks')) if ps(x.get('drive')) == ps(dk.get('drive'))), None)
        rt = f'filling {n1(r)} GB/h' if r >= 0.05 else f'freeing {n1(-r)} GB/h' if r <= -0.05 else 'steady'
        if short:
            return rt
        return rt + ' (11 min)' + (f" · last hour {n1(abs(num(h1)))} GB {'used' if num(h1) < 0 else 'freed'}" if h1 is not None else '')
    mark_f = osp.join(paths.KIT_DIR, 'assets', 'claude-crew-mark.svg')
    mark = re.sub(r'\s+', ' ', re.sub(r'<\?xml[^>]*>\s*', '', jsonio.read_text(mark_f) or '')) if osp.isfile(mark_f) else ''
    day_key = h.day_key
    flag_html = ''
    if want('flags'):
        info = [f for f in flags if ps(f.get('level')).upper() == 'INFO']
        fixed_i = [f for f in info if ps(f.get('what')).lower().startswith('auto-fixed:')]
        hold_i = [f for f in info if re.match(r'^HOLD \S+:', ps(f.get('what')), re.I)]
        rest_i = [f for f in info if f not in fixed_i and f not in hold_i]

        def hold_row(w):   # a hold row: task (linked) · why (deferred count or who it waits on) · reason, wrapped
            m = re.match(r'^HOLD (?P<t>[^\s:]+):\s*(?P<why>.*?)(?:;\s*release:\s*(?P<cmd>.+))?$', w, re.I)
            tid, why = m.group('t'), ps(m.group('why'))
            m2 = re.search(r'\((?P<k>deferred items|waiting on [^:]+):\s*(?P<l>.+)\)\s*$', why, re.I)
            if m2:
                hk, its = m2.group('k'), [x.strip() for x in re.split(r',(?![^()]*\))', m2.group('l')) if x.strip()]
            else:
                hk, its = '', [why]
            hn = f'{len(its)} deferred' if hk.lower().startswith('deferred') else e(hk) if hk else 'held'
            return f"<li class='f hr'><b class=ht>{task_a(tid)}</b><span class=hn>{hn}</span><span class=hw>{e(', '.join(its))}</span></li>"
        hold_cmd = ss._uniq([re.sub(r'-Task \S+', '-Task <task>', m.group('c').strip(), flags=re.I) for m in (re.search(r';\s*release:\s*(?P<c>.+)$', ps(f.get('what')), re.I) for f in hold_i) if m])
        note_key = lambda w: re.match(r'^(?P<k>[A-Z][A-Z0-9 -]+):\s*(?P<s>\S+)\s+(?P<r>.+)$', w)
        notes = []
        for _, g in ss._group([ps(f.get('what')) for f in rest_i], lambda w: f"{note_key(w)['k']}|{note_key(w)['r']}" if note_key(w) else w):
            if len(g) > 1:
                m0 = note_key(g[0])
                notes.append(f"{m0['k']}: {', '.join(note_key(x)['s'] for x in g)} {m0['r']}")
            else:
                notes.append(g[0])
        flag_below = ''
        if hold_i:
            hc = f"<p class=hc>release: {' '.join(f'<code class=cp title={chr(39)}Click to copy{chr(39)}>{e(c)}</code>' for c in hold_cmd)}</p>" if hold_cmd else ''
            flag_below = fold('holds', 'Promotion holds', len(hold_i), f"<ul class=hold>{''.join(hold_row(ps(f.get('what'))) for f in hold_i)}</ul>{hc}", cls='sub')
        flag_html = f"{ss.flag_table(h, flags, fixed_i, notes)}<div id=fl-hist hidden>{ss.flag_heat(h, st.get('flagHours'))}</div>" + (f'<div class=fbl>{flag_below}</div>' if flag_below else '')
    row_c = None
    if want('runs') or want('trends'):
        try:
            row_c = dl.open_dash_row_cache()   # ended runs' rows and step tables
        except Exception:
            row_c = None
    h['row_c'] = row_c
    up = us.format_usage_html(st.get('usage'), h, runs_only=not want('trends')) if want('runs') or want('trends') else {'pages': None, 'dayRows': []}
    machine_html, day_more = None, []
    if want('machine') or want('trends'):
        days = _l(st.get('days'))
        fmt = lambda v: '—' if v is None else n1(v)
        nw = st.get('now') or {}
        lv = _l(st.get('live'))
        mem_pct = nw.get('mem') if nw.get('mem') is not None else rnd(100 * used / tot) if tot else None
        mem_free = nw.get('avail') if nw.get('avail') is not None else avail if tot else None

        def dk_tone(dk, ttf):
            dv = ps(dk.get('drive'))
            return disk_tone(dv) or ('' if ttf is None else 'hot' if ttf < 24 else 'warn')
        hr0 = at.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(hours=at.hour - 23)
        d_days = [day_key(i) for i in range(6, -1, -1)]
        tz_rank = lambda dk: 0 if disk_tone(dk.get('drive')) == 'hot' else 1 if disk_tone(dk.get('drive')) else 2
        disk_w = []
        for dk in sorted(_l(nw.get('disks')) or disks, key=tz_rank):
            dv = ps(dk.get('drive'))
            ttf = num(dk['ttf']) if dk.get('ttf') is not None and num(dk['ttf']) < 72 else None   # full-in only under 72 h
            tn = dk_tone(dk, ttf)
            dtot = num(next((x.get('total') for x in disks if ps(x.get('drive')) == dv), None))
            pu = rnd(100 * (dtot - num(dk.get('free'))) / dtot) if dtot else None
            ser = sorted([{'t': dt(x['at']), 'f': num(_member(x['disks'], dv))} for x in lv if x.get('at') and x.get('disks') and _member(x['disks'], dv) is not None], key=lambda s: s['t'])
            fh, fd7, fday = [0.0] * 24, 0.0, 0.0
            midnight = at.replace(hour=0, minute=0, second=0, microsecond=0)
            for si in range(1, len(ser)):   # filled = free GB dropped between two samples
                dd = max(0.0, ser[si - 1]['f'] - ser[si]['f'])
                fd7 += dd
                if ser[si]['t'] >= midnight:
                    fday += dd
                hi = int((ser[si]['t'] - hr0).total_seconds() // 3600)
                if 0 <= hi <= 23:
                    fh[hi] += dd
            free = []
            for dk0 in d_days:
                fs = [s['f'] for s in ser if s['t'].strftime('%Y-%m-%d') == dk0]
                free.append(fs[-1] if fs else None)
            disk_w.append({'n': f'disk {dv}', 'a': f"{fmt(dk.get('free'))} GB free" + (f' · {pu}% used' if pu is not None else '') + f' · {disk_rate(dk, short=True)}' + (f' · full in {n1(ttf)} h' if ttf is not None else ''),
                           'c': disk_rate(dk), 'tone': tn, 'fnow': dk.get('free'), 'h': fh, 'now': fh[23], 'peak': max(fh), 'avg': sum(fh) / 24, 'day': fday, 'd7': fd7, 'free': free})
        wr = st.get('writes') or {}
        wr_x = {'rows': _l(wr.get('rows')) + disk_w, 'more': _l(wr.get('more')), 'src': ps(wr.get('src'))}   # the drive rows ride the Writes rows
        l24 = [x for x in lv if x.get('at') and dt(x['at']) and dt(x['at']) >= at - datetime.timedelta(days=1)]
        gs = st.get('gate')
        mach_top = ss.machine_top(h, gs, nw, mem_pct, mem_free, tot, num(st.get('keepFree')))
        if want('machine'):
            machine_html = f"<div class=mcol>{ss.res_heat(h, st.get('cpu'), j.get('resources'), l24, tot, used if tot else None, wr_x, st.get('waits'), gs, mach_top)}</div>"
        # kit health per day: sweep s, agents failed / finished, branches and worktrees; 7 d: avg, sum or peak as the row's tooltip says
        d7 = d_days
        d_of = lambda x: dt(x).strftime('%Y-%m-%d') if dt(x) else ''

        def avg_of(vs):
            v1 = [v for v in vs if v is not None]
            return sum(v1) / len(v1) if v1 else None

        def per_day(src, pick, agg):
            out = []
            for dk in d7:
                inn = [x for x in src if d_of(x.get('at')) == dk]
                out.append(agg([pick(x) for x in inn]) if inn else None)
            return out
        sw = per_day([x for x in lv if x.get('secs') is not None], lambda x: num(x['secs']), avg_of)
        d_rec = lambda k: [_member(next((d for d in days if ps(d.get('day')) == dk), None), k) for dk in d7]
        fd, lf = d_rec('failed'), d_rec('left')
        last_of = lambda vs: vs[-1] if vs else None
        br = per_day([x for x in lv if x.get('br') is not None], lambda x: num(x['br']), last_of)
        wt = per_day([x for x in lv if x.get('wt') is not None], lambda x: num(x['wt']), last_of)
        nn = lambda vs: [num(v) for v in vs if v is not None]
        s7 = lambda vs: ss.compact_num(sum(nn(vs))) if nn(vs) else '—'
        a7 = lambda vs: ss.compact_num(avg_of(vs)) if avg_of(vs) is not None else '—'
        p7 = lambda vs: ss.compact_num(max(nn(vs))) if nn(vs) else '—'
        h_rows = [{'n': 'Sweep time (s)', 'mk': 'sweep-day', 'sub': f"now {fmt(nw.get('secs'))} s" if nw.get('secs') else None,
                   'title': "seconds per sweep, the day's average; 7 d: average" + (f" · slowest step now: {ps(nw.get('slow'))}" if nw.get('slow') else ''), 'v': sw, 't': a7(sw), 'keep': True},
                  {'n': 'agents failed', 'mk': 'agents-failed-day', 'title': 'agents that left the board failed, blocked or in error; 7 d: sum', 'v': fd, 't': s7(fd), 'cls': 'fh l-act'},
                  {'n': 'agents finished', 'mk': 'agents-left-day', 'title': 'agents that left the board (any status); 7 d: sum', 'v': lf, 't': s7(lf)}]
        kt = st.get('tests') or {}
        if kt and kt.get('byDay'):   # kit tests: short rows, numbers in the cell, detail in its tooltip (kitbag.py tests stats byDay)
            kt_b = [_member(kt['byDay'], dk) for dk in d7]
            kt_d = lambda k: [num(_member(b, k)) if b else None for b in kt_b]
            kt_slow = lambda b: ', '.join(f'{ps(s[0])} {n1(s[1])} min' for s in _l((b or {}).get('slow')))
            ii = lambda v: rnd(num(v))

            def kt_cls(c):
                c = c or {}
                return '\n'.join(f"{k} {ii((_member(c.get('areas'), k) or {}).get('n'))} areas {n1((_member(c.get('areas'), k) or {}).get('s'))} s · "
                                 f"{ii((_member(c.get('checks'), k) or {}).get('n'))} checks {n1((_member(c.get('checks'), k) or {}).get('s'))} s" for k in ('stable', 'flaky', 'failing', 'active', 'young'))
            win = kt.get('window') or {}
            kt_tip = [f"{ps(b.get('runs'))} runs · {ps(b.get('areas'))} areas run · {n1(b.get('min'))} area min · avg {n1(num(b.get('min')) / max(1, ii(b.get('runs'))))} min per run · "
                      f"{ps(b.get('failed'))} checks failed · {ps(b.get('flaky'))} areas flaky\nslowest: {kt_slow(b)}\nper run, as of that day (window {ps(win.get('runs'))} runs / {n1(win.get('days'))} d):\n{kt_cls(b.get('cls'))}"
                      if b else 'no kit-tests run' for b in kt_b]
            kt_wk = kt.get('week') or {}
            kt_see = 'detail: python -X utf8 kitlib/bossy/kitbag.py tests stats | tests audit'
            kc = kt.get('coverage')
            if kc:
                gp = kc.get('gap')
                kt_cov = (f"coverage: {n1(kc.get('pct'))} % of {ii(kc.get('known'))} functions run by {ii(kc.get('tests'))} checks (map {re.sub('T.*$', '', ps(kc.get('at')))}) · uncovered changed lines "
                          + (f"{ii(gp.get('gap'))} of {ii(gp.get('lines'))} ({n1(gp.get('pct'))} % covered)" if gp else 'none recorded')
                          + f" · removal proposals: {ii(kc.get('redundant'))} redundant, {ii(kc.get('dead'))} dead code, {ii(kc.get('idle'))} long-stable · time saved {n1(kt.get('tierSeconds'))} s per run, {ii(kt.get('checkTier'))} checks tiered")
            else:
                kt_cov = 'coverage: no map yet (the next wide run builds it; tests.policy.kit)'
            h_rows += [{'n': 'kit tests min', 'mk': 'kit-tests-min-day', 'sub': f"avg {n1(num(kt_wk.get('min')) / max(1, ii(kt_wk.get('runs'))))} min per run",
                        'title': f"minutes in kit test areas that day (summed per area); 7 d: sum · slowest: {kt_slow(kt_wk)} · {kt_cov} · {kt_see}", 'v': kt_d('min'), 't': n1(kt_wk.get('min')), 'tips': kt_tip},
                       {'n': 'kit tests runs', 'mk': 'kit-tests-runs-day', 'title': f"kit-tests runs that day ({ps(kt_wk.get('areas'))} areas run in 7 d); 7 d: sum · {kt_see}", 'v': kt_d('runs'), 't': f"{ii(kt_wk.get('runs'))}", 'tips': kt_tip},
                       {'n': 'kit tests failed', 'mk': 'kit-tests-failed-day', 'title': f'kit test checks that failed that day (a failed area with none: one); 7 d: distinct · {kt_see}', 'v': kt_d('failed'),
                        't': f"{ii(kt_wk.get('failed'))}", 'cls': 'fh l-act', 'tips': kt_tip},
                       {'n': 'kit tests flaky', 'mk': 'kit-tests-flaky-day', 'title': f'kit test areas whose tree failed and passed that day; 7 d: distinct areas · {kt_see}', 'v': kt_d('flaky'),
                        't': f"{ii(kt_wk.get('flaky'))}", 'cls': 'fh l-watch', 'tips': kt_tip}]
        r_tot = [{'n': 'all branches', 'mk': 'branches-day', 'title': "local branches over all repos, the day's last sample; 7 d: peak", 'v': br, 't': p7(br), 'cls': 'ws'},
                 {'n': 'all worktrees', 'mk': 'worktrees-day', 'title': "worktrees over all repos, the day's last sample; 7 d: peak", 'v': wt, 't': p7(wt), 'cls': 'ws'}]
        for dr in h_rows + r_tot:
            dr['d'] = d7   # Trends aligns the rows by date
        fd_w = sorted([{'d': d7[i], 'n': ii} for i in range(7) for ii in [rnd(num(fd[i]))] if ii], key=lambda x: -x['n'])[:1]
        kh_ex = f"{s7(fd)} agents failed, most on {fd_w[0]['d']} ({fd_w[0]['n']})" if fd_w else 'all green: no agent failed'
        day_more = (list(ss.qa_day_rows(h, st.get('qa')) or []) + list(_try_need('bossy.lib.testplan:plan_day_rows', st.get('plan'), default=[]) or []) + list(up.get('dayRows') or [])
                    + [{'hd': 'Kit health', 'g': 'kit', 'ex': e(kh_ex)}] + h_rows + list(ss.disk_day_rows(h, st.get('writes'), disk_w, d_days) or [])
                    + list(ss.repo_day_rows(h, st.get('repos'), st.get('sync'), lv, d7, r_tot) or []))

    def cmd_cell(c):   # a command on one line, cut at 120 chars with an ellipsis in the text, the whole one a click away
        full = ps(c).strip()
        one = re.sub(r'\s+', ' ', full)
        if one == full and len(one) <= 120:
            return one
        hd = one[:119].rstrip() + '…' if len(one) > 120 else one
        return {'h': f"<details class=cmd><summary title='{e(one)}'>{e(hd)}</summary><div class=cmdf>{e(full)}</div></details>"}
    sess_l = [dict(s, agents=[a if isinstance(a, dict) else {'name': a, 'shells': []} for a in _l(s.get('agents'))]) for s in _l(j.get('sessions')) if s]
    sh_other = _l(j.get('shells_other')) + ([] if 'shells_other' in j else _l(j.get('shells')))   # a report from before the merge: flat shells
    sh_rows = [x for s in sess_l for a in s['agents'] for x in _l(a.get('shells'))] + [x for s in sess_l for x in _l(s.get('shells'))] + sh_other
    kit_norm = paths.KIT_DIR.rstrip('\\/').replace('\\', '/').lower()

    def sh_dir(s):   # Dir only when a shell runs outside the kit
        dn = ps(s.get('dir')).rstrip('\\/').replace('\\', '/')
        return ps(s.get('dir')) if dn and dn.lower() != kit_norm else ''
    sh_dir_on = any(sh_dir(s) for s in sh_rows)
    sh_next_on = any(ps(s.get('next')).strip() for s in sh_rows)

    def sh_prog(s):   # progress under the state: CPU now, quiet min, output size + age
        out = []
        if s.get('cpuNow') is not None:
            out.append(f"CPU {ps(s['cpuNow'])}%")
        if s.get('quiet'):
            out.append(f"quiet {ps(s['quiet'])} min")
        if s.get('outKB') is not None:
            age = f"{ps(s.get('outAge'))} min ago" if s.get('outAge') else 'now'
            out.append(f"out {ps(s['outKB'])} KB {age}")
        return out

    def sh_state(s):
        pl = sh_prog(s)
        return ps(s.get('state')) if not pl else {'h': f"{e(s.get('state'))}<div class=sm>{'<br>'.join(e(x) for x in pl)}</div>"}

    def sh_cmd(s):
        cc = cmd_cell(ps(s.get('cmd')))
        if not ps(s.get('last')).strip():
            return cc
        wb = lambda x: re.sub(r'([|/\\])', r'\1<wbr>', e(x))
        return {'h': f"{cc['h'] if isinstance(cc, dict) else wb(cc)}<div class=sm>&#8250; {wb(s.get('last'))}</div>"}
    sh_prog_on = any(sh_prog(s) for s in sh_rows)
    sh_cols = ['PID', 'Owner', 'Age', 'State'] + (['Dir'] if sh_dir_on else []) + ['Command'] + (['Next'] if sh_next_on else [])
    sh_widths = ['64px', '12%', '64px', '118px' if sh_prog_on else '76px'] + (['14%'] if sh_dir_on else []) + ['auto'] + (['15%'] if sh_next_on else [])

    def sh_age(v):
        m = re.match(r'^\s*(\d+(?:\.\d+)?)(?: min)?\s*$', ps(v), re.I)
        if not m:
            return e(v)
        tx = at - datetime.timedelta(minutes=float(m.group(1)))
        return f"<span class=ago data-t='{ss.iso_o(tx)}' title='{tx.strftime('%Y-%m-%d %H:%M')}'>{h.ago(tx)}</span>"
    def sh_table(rows):
        t = table(sh_cols, [[s.get('pid'), s.get('owner'), {'h': sh_age(s.get('age'))}, sh_state(s)] + ([sh_dir(s)] if sh_dir_on else []) + [sh_cmd(s)] + ([ps(s.get('next'))] if sh_next_on else []) for s in rows])
        t = re.sub('^<div class=tw><table>', lambda _m: f"<div class=tw><table><colgroup>{''.join(f'<col style={chr(39)}width:{w}{chr(39)}>' for w in sh_widths)}</colgroup>", t)
        return f"<div class='sxb fx sh'>{t}</div>"

    def sh_flag(rows):   # STALLED / ORPHAN (stuck, idle reap): its group opens itself
        return any(ps(x.get('state')) not in ('', 'running') for x in rows)

    def k_id(*xs):   # a fold's id: stable across sweeps, so its open state survives the in-place refresh (kc-open)
        return 'ss-' + '-'.join(re.sub(r'[^\w-]+', '-', ps(x)).strip('-').lower()[:48] for x in xs)

    def sess_fold(s):
        own, ags = _l(s.get('shells')), s['agents']
        n_sh = sum(len(_l(a.get('shells'))) for a in ags) + len(own)
        rl = [ps(x) for x in _l(s.get('runs')) if x]
        name = ps(s.get('name')) + (f" {ps(s.get('holderPid'))}" if not s.get('session') else '')
        cnt = (f"{'coordinating' if s.get('coordinating') else 'interactive'} · {len(rl)} runs{': ' + e(', '.join(rl)) if rl else ''} · {len(ags)} agents · "
               f"started {when(s.get('started'))} · beat {when(s.get('beat'))} · {n_sh} shells" + (f" · RAM {n1(s['ram'])} GB" if s.get('ram') is not None else ''))
        body = (f"<p class=m>cwd {e(s['cwd'])}</p>" if s.get('cwd') and not s.get('session') else '') + ''.join(
            fold(k_id(s.get('session') or s.get('holderPid'), a['name']), ps(a['name']), len(_l(a.get('shells'))), sh_table(_l(a.get('shells'))), open=sh_flag(_l(a.get('shells'))), tag='h4', cls='sub')
            for a in ags) + fold(k_id(s.get('session') or s.get('holderPid'), 'own'), 'session shells', len(own), sh_table(own), open=sh_flag(own), tag='h4', cls='sub')
        return fold(k_id(s.get('session') or s.get('holderPid')), name + (' (supervising)' if s.get('me') else ''), {'h': cnt}, body, open=sh_flag(sh_rows_of(s)), cls='sub')

    def sh_rows_of(s):
        return [x for a in s['agents'] for x in _l(a.get('shells'))] + _l(s.get('shells'))
    c_oth = _l(j.get('claude_other'))
    sess_html = (''.join(sess_fold(s) for s in sess_l)
                 + fold('ss-other', 'Other shells', len(sh_other), sh_table(sh_other), open=sh_flag(sh_other), cls='sub')
                 + (fold('ss-claude-other', 'other claude (not this kit)', len(c_oth), table(['PID', 'Started', '~Dir', 'RAM GB'], [[x.get('pid'), {'h': when(x.get('created'))}, ps(x.get('cwd')), n1(x.get('ram'))] for x in c_oth]), cls='sub') if c_oth else '')
                 + history_html(h, j.get('sessionHistory'), st.get('usage'), j.get('boardLive'), sess_l))
    sx_p, set_html = {'json': None, 'keys': None}, ''
    if want('tuning'):
        set_html, sx_p = _tuning_html(h, st)
    css = PAGE_CSS + ss.STATS_CSS + HISTORY_CSS
    fav = f"<link rel=icon href='data:image/svg+xml,{urllib.parse.quote(mark, safe='-_.~')}'>" if mark else ''
    title = f"Supervisor {at.strftime('%H:%M')}" + (f' · {n_act} ACT' if n_act else '')
    brand = f'<header class=top><div class=brand>{mark}<span>claude-crew</span><small>Supervisor</small></div>'
    io = ss.iso_o(at)
    due_at = (at + datetime.timedelta(minutes=num(due_min))).strftime('%H:%M')
    head_sec = (f"<div class=meta><span id=age class=chip title='Last sweep {at.strftime('%Y-%m-%d %H:%M')} (times: UTC{io[-6:]})' data-at='{io}' data-next='{e(next_min)}'></span>"
                f"<span id=nx title='{e(j.get('next'))}' data-due='{due_at}' data-dn='{e(due_min)}' data-tail='{e(nx_tail)}'>next {due_at}</span>"
                f"<span id=lvs class=chip data-rs='{rnd(num(ss.param('dashboard.keepAliveSeconds')))}' title='the last sweep'>as of {at.strftime('%H:%M')}</span></div>"
                f"<nav class=jl aria-label='Sections'>{''.join(f'<a href={chr(39)}#sec-{a}{chr(39)}>{b}</a>' for a, b in (('flags', 'Flags'), ('runs', 'Runs'), ('machine', 'Machine'), ('trends', 'Trends'), ('internals', 'Kit internals')))}"
                f"<span class='chip lv ACT'>{n_act} ACT</span><span class='chip lv WATCH'>{n_watch} WATCH</span></nav><span id=kc-title hidden>{e(title)}</span>{ps(sx_p.get('keys'))}")
    tbar = ("<div class=sp></div>"
            "<div class=tb><input id=q type=search placeholder='Filter  ( / )' aria-label='Filter the page'><button id=ar class=ib type=button aria-pressed=true aria-label='Auto-refresh on each new sweep' title='Auto-refresh on each new sweep'>"
            "<svg viewBox='0 0 24 24' width=16 height=16 aria-hidden=true><path d='M20 12a8 8 0 1 1-2.3-5.7M20 4v4h-4' fill=none stroke=currentColor stroke-width=2 stroke-linecap=round /></svg></button>"
            "<button id=xa class=ga type=button>Expand all</button><button id=xc class=ga type=button>Collapse all</button><button id=tt class=ib type=button aria-label='Toggle theme' title='Toggle theme'>"
            "<svg viewBox='0 0 24 24' width=16 height=16 aria-hidden=true><path d='M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9z' fill=currentColor /></svg></button></div></header>")
    trends = None
    if want('trends'):   # Trends: Delivery + Usage + kit health in one day heatmap (outcomes)
        try:
            from bossy.lib import outcomes
            try:
                oc = outcomes.outcome_stats(stats_from=ss.stats_cutoff())
            except Exception:
                oc = None
            trends = outcomes.format_delivery_html(oc, up, day_more, ps(up.get('spend')), h=h)
        except Exception as ex:
            trends = f'<p class=m>Trends view failed: {e(str(ex))}</p>'
    row_full, runs_h = False, None
    if want('runs'):
        try:
            usg = st.get('usage') or {}
            runs_h = ss.runs_timeline(h, _l(usg.get('runs')), us.board_run_agents(up.get('boardRuns'), agents, _l(j.get('boardLive'))), list((up.get('pages') or {}).keys()),
                                      usg.get('at'), _l(usg.get('agentSteps')))
            row_full = True
        except Exception as ex:
            runs_h = f'<p class=m>Runs view failed: {e(str(ex))}</p>'
    if row_c:
        try:
            dl.save_dash_row_cache(row_c, full=row_full)   # full: every block Runs shows was asked for
        except Exception:
            pass
    pop_js = ss.popover_js()
    if pages is not None and up.get('pages'):
        for pk, pv in up['pages'].items():
            pages[str(pk)] = (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Run {e(pk)}</title><style>{css}</style>"
                              f"<script>try{{var t=localStorage.getItem('kc-theme');if(t)document.documentElement.dataset.theme=t}}catch(e){{}}</script></head><body><main class='wrap rpg'>{ss.label_case(pv)}</main>"
                              f"<script>{pop_js}</script></body></html>")
    as_of = "<span class=asof title='when this section''s data was gathered: it refreshes in place'></span>".replace("''", "'")
    secs = {}
    if want('head'):
        secs['head'] = head_sec
    if want('flags'):
        secs['flags'] = section('flags', 'Flags', '', flag_html, open=True, extra=f'{as_of}<button type=button class=ga data-tg=fl-hist aria-expanded=false>24 h history</button>')
    if want('runs'):
        cnt = (f"{ps(up.get('nRunning'))} running · " if up.get('nRunning') else '') + (ps(up.get('runsN')) if up.get('runsN') else 'none ended in 7 days')
        secs['runs'] = section('runs', 'Runs', cnt, f'<p class=fclr hidden>Runs: <b></b> <button type=button>Clear</button></p>{ps(runs_h)}', open=True, extra=as_of)
    if want('sessions'):
        secs['sessions'] = section('sessions', 'Sessions', f'{len(sess_l)} sessions · {len(sh_rows)} shells', sess_html, open=sh_flag(sh_rows), extra=as_of)   # owner 2026-12-04: sessions + shells, one section
    if want('machine'):
        secs['machine'] = section('machine', 'Machine and resources', '', ps(machine_html), extra=as_of)
    if want('trends'):
        secs['trends'] = fold('trends', 'Trends', '', ps(trends), cls='sub')
    if want('tuning'):
        secs['tuning'] = set_html
    secs = {k: ss.label_case(v) for k, v in secs.items()}
    lay = ss.label_case(f'{brand}<!--kc:head-->{tbar}<main class=wrap><!--kc:flags--><!--kc:runs--><!--kc:sessions--><!--kc:machine-->'
                        + section('internals', 'Kit internals', '', '<!--kc:trends--><!--kc:tuning-->', extra=as_of) + '<p id=nm class=empty hidden>No match.</p></main>')
    top = (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{'Supervisor' if parts else e(title)}</title>{fav}<style>{css}</style>"
           "<script>try{var t=localStorage.getItem('kc-theme');if(t)document.documentElement.dataset.theme=t}catch(e){}</script></head><body>")
    edit_js = _try_need('bossy.lib.settings_edit:edit_js', default='')
    tail = f'<script>{PAGE_JS}</script><script>{ss.STATS_JS}</script><script>{pop_js}</script><script>{dl.live_js()}</script><script>{ps(edit_js)}</script></body></html>'
    if not parts:
        return top + re.sub(r'<!--kc:(\w+)-->', lambda m: ps(secs.get(m.group(1))), lay) + tail
    names = ['head', 'flags', 'runs', 'sessions', 'machine', 'trends', 'tuning']   # the shell: each section's file by a script tag, then the layout
    shell = (top + "<noscript>This page needs JavaScript.</noscript><script>window.KC_SEC={};KC_T0=Date.now();function kcSec(n,h,t){KC_SEC[n]=[h,t||[]]}</script>"
             + ''.join(f"<script src='/supervise-data/{n}.js'></script>" for n in names) + f'<script>{dl.boot_js(lay)}</script>' + tail)
    return {'shell': shell, 'secs': secs, 'names': names}


def _tuning_html(h, st):
    """Format-KitSuperviseHtml's Tuning block: Settings tiles per key group (settings_edit rows), changed keys x day, copy as TSV -> (html, sx_p)."""
    from bossy.lib import supervise_stats as ss
    from bossy.lib.usage import legend
    e, ps, at, fold, dt, num = h.e, ss.ps, h.at, h.fold, ss.dt, ss.num
    set_rows = list((st.get('settings') or {}).items())
    prm = _l(st.get('params'))
    hm = lambda x: (dt(x).strftime('%m-%d %H:%M') if dt(x) else ps(x)) if x else ''   # '' keeps the cell

    def tv(v):
        if v is None:
            return ''
        if isinstance(v, (str, int, float, bool)):
            return ps(v)
        return json.dumps(v, separators=(',', ':'), ensure_ascii=False, default=lambda x: x.isoformat() if hasattr(x, 'isoformat') else str(x))

    def t_src(s, note, dflt):   # state (· suffix: config) -> words; pinned / frozen / shadow kept
        if re.search(r'· |config|override|local', s, re.I):
            return 'local config' + (f' (default {ps(dflt)})' if ps(dflt) != '' else '')
        if re.match('^(live|approved|learned)', s, re.I):
            return f"learned ({s}{f', {note}' if note else ''})"
        if re.match('^default', s, re.I):
            return 'default'
        return s + (f' ({note})' if note else '')
    sx_p = util.need('bossy.lib.settings_edit:edit_parts')(st.get('setx'), e, prm)
    sx_r, sx_f, sx_ly, prm_k = sx_p.get('rows') or {}, sx_p.get('f'), sx_p.get('ly'), sx_p.get('prmK') or {}
    prm_e = {}
    tun = []
    for p in prm:
        key, ctx = ps(p.get('key')), ps(p.get('ctx'))
        if not (ctx not in ('', '_') or prm_k.get(key) or not sx_r.get(key)):
            continue
        p1 = sx_r.get(key)
        top = ctx in ('', '_')
        pe = None if top else sx_r.get(f'{key}.{ctx}')
        if pe:
            prm_e[pe.get('k')] = 1
        s1 = t_src(ps(p.get('source')), ps(p.get('learned')), None)
        if top and p1 and not _sx_call(sx_ly, p1) and s1.lower().startswith('local config'):
            s1 = 'default'   # no layer sets it
        try:
            chg_at = paths.kit_stamp('stored', dt(p.get('changed'))) if dt(p.get('changed')) else ''
        except Exception:
            chg_at = ''
        c7 = bool(dt(p.get('changed')) and dt(p.get('changed')) >= at - datetime.timedelta(days=num(ss.param('supervise.statsDays'))))
        src = pe or p1 or {}
        tun.append({'key': key, 'ctx': '' if top else ctx, 'ent': ps(pe.get('e')) if pe else None, 'ek': ps(pe.get('k')) if pe else None, 'val': tv(p.get('value')), 'dflt': tv(p.get('default')),
                    'src': s1, 'chg': hm(p.get('changed')), 'chgAt': chg_at, 'c7': c7, 'why': ps(p.get('why')), 'f': _sx_call(sx_f, pe or p1),
                    'ed': bool((top and p1 and not p1.get('lk')) or (pe and not pe.get('lk'))), 'lk': ps(src.get('lk')), 'ly': _sx_call(sx_ly, pe or p1), 'ds': ps(src.get('ds')), 'lr': ps(src.get('lr')),
                    'ln': 'learning: collecting' if top and p1 and p1.get('rule') and re.match('^default', ps(p.get('source')), re.I) else None})
    if sx_r:
        tun += list(util.need('bossy.lib.settings_edit:key_rows')(sx_p, prm_e, tv, hm) or [])
    else:
        for sk, sv in set_rows:
            if prm_k.get(sk):
                continue
            has_src = isinstance(sv, dict) and 'source' in sv
            tun.append({'key': sk, 'ctx': '', 'val': tv(sv.get('value') if has_src else sv), 'dflt': tv(sv.get('default')) if has_src else '',
                        'src': t_src(ps(sv.get('source')), '', sv.get('default')) if has_src else '', 'chg': '', 'why': ''})
    is_num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    pv = lambda v: 'default' if v is None or ps(v) == '' else ss.fnum(v, '0.##') if is_num(v) else tv(v)
    pvc = lambda v: ss.compact_num(v) if is_num(v) and abs(v) >= 1e4 else pv(v)   # a cell: 154k (the tooltip keeps the full value)

    def p_scope(c):
        out = []
        for part in [x for x in ps(c).split('|') if x and x != '_']:
            pp = [x for x in re.split(r'[\\/]', part) if x]
            out.append('/'.join(pp[-2:]) if len(pp) > 2 else '/'.join(pp))
        return ' · '.join(out)
    pd = [p for p in _l(st.get('paramDays')) if p.get('key') and p.get('last') is not None]
    pd_dates = [h.day_key(i) for i in range(6, -1, -1)]
    drift = None
    if pd:   # changed keys: a row per key + scope, the latest change first; a day cell = old→new
        rows = []
        for pr in pd:
            dys = list(pr.get('days') or [])
            ds = [dys[i] if i < len(dys) else None for i in range(7)]
            has = lambda x: x not in (None, '')
            sc = p_scope(ps(pr.get('ctx')))
            full = ps(pr.get('key')) + (f" [{ps(pr.get('ctx'))}]" if ps(pr.get('ctx')) not in ('', '_') else '')

            def ddir(x):
                if not has(x):
                    return ''
                if x.get('t') is None or ps(x.get('t')) == '':
                    return 'rs'
                if is_num(x.get('f')) and is_num(x.get('t')) and float(x['t']) != float(x['f']):
                    return 'up' if float(x['t']) > float(x['f']) else 'dn'
                return 'ch'
            rows.append({'n': ps(pr.get('key')).split('.')[-1] + (f' · {sc}' if sc else ''), 'id': True,
                         'title': f"{full} = {pv(pr.get('cur'))} · {ps(pr.get('n'))} change(s) in 7 days, last {hm(pr.get('last'))}" + (f": {ps(pr.get('why'))}" if pr.get('why') else ''),
                         'mk': f"param-day-{ps(pr.get('key'))}-{ps(pr.get('ctx'))}", 'cls': 'pd', 'keep': True,
                         'v': [ss.rnd(num(x.get('c'))) if has(x) else None for x in ds], 'sh': [45 if has(x) else 0 for x in ds], 't': pv(pr.get('cur')),
                         'tx': ['' if not has(x) else '→default' if x.get('t') is None or ps(x.get('t')) == '' else f"→{pvc(x.get('t'))}" if x.get('f') is None else f"{pvc(x.get('f'))}→​{pvc(x.get('t'))}" for x in ds],
                         'dd': [ddir(x) for x in ds],
                         'tips': ['no change' if not has(x) else f"{pv(x.get('f'))} → {pv(x.get('t'))}" + (f" ({ps(x.get('c'))} changes)" if num(x.get('c')) > 1 else '') for x in ds]})
        drift = ss.day_heat(rows, pd_dates, 'changed key · day', 'now')
    src_k = lambda s: 'l' if s.lower().startswith('learned') else 's' if s.lower().startswith('shadow') else 'c' if s.lower().startswith('local') else 'd' if s.lower() in ('', 'default') else 'o'
    src_w = {'l': 'learned', 's': 'shadow', 'c': 'local', 'd': 'default'}
    pd_last = {f"{ps(pr.get('key'))}|{'' if ps(pr.get('ctx')) in ('', '_') else ps(pr.get('ctx'))}".lower(): f"{pv(pr.get('lf'))} → {pv(pr.get('cur'))}" for pr in pd}

    def ctx_p(c):   # a scope 'kind|path' -> kind and path columns; a lone path-like scope -> path
        if not c:
            return ['', '']
        if '|' in c:
            return c.split('|', 1)
        return ['', c] if re.search(r'[\\/]|^\.', c) else [c, '']
    c7_first = lambda g: (-int(any(r.get('c7') for r in g[1])), g[0].lower())
    tun_g = []
    for gname, grp in sorted(ss._group(tun, lambda r: ps(r['key']).split('.')[0]), key=c7_first):
        gp = f'{gname}.'
        gid = e(re.sub(r'[^\w-]', '-', gname))
        g7 = len(ss._uniq([r['key'] for r in grp if r.get('c7')]))
        g_n = len(ss._uniq([r['key'] for r in grp]))   # keys, not rows
        gk = ['c' if src_k(ps(r.get('src'))) == 'o' else src_k(ps(r.get('src'))) for r in grp]   # pinned / env: counted as local
        g_mix = [{'k': k, 'l': src_w[k], 'n': gk.count(k)} for k in ('l', 's', 'c', 'd')]
        g_say = f"{gname}: {g_n} key{'' if g_n == 1 else 's'}, {f'{g7} changed this week' if g7 else 'none changed this week'}, {', '.join(f'{x[chr(110)]} {x[chr(108)]}' for x in g_mix if x['n'])}"
        g_bar = f"<span class=tgx aria-hidden=true>{''.join(f'<i class=p{x[chr(107)]} style={chr(39)}flex-grow:{x[chr(110)]}{chr(39)}></i>' for x in g_mix if x['n'])}</span>"
        cp_of = lambda r: [ps(r.get('ent')), ''] if r.get('ent') else ctx_p(ps(r.get('ctx')))
        cps = [cp_of(r) for r in grp]
        has_k, has_p = any(c[0] for c in cps), any(c[1] for c in cps)
        rows_g = []
        for _, kg in sorted(ss._group(grp, lambda r: r['key']), key=c7_first):
            sk_s = lambda x: (x is None, ps(x).lower())
            rows_g += sorted(kg, key=lambda r: (int(not r.get('hd')), -int(bool(r.get('c7'))), sk_s(r.get('ctx')), sk_s(r.get('ent'))))
        trs = []
        for r in rows_g:
            sk = src_k(ps(r.get('src')))
            cp = cp_of(r)
            ft = pd_last.get(f"{ps(r['key'])}|{ps(r.get('ctx'))}".lower())
            sl = r['ly'] if r.get('ly') and sk in ('c', 'o') else src_w.get(sk) or re.split(r'[\s(]', ps(r.get('src')))[0]
            kk = r.get('ek') or r['key']
            trs.append(f"<tr class='f{' c7' if r.get('c7') else ''}{' thd' if r.get('hd') else ''}' data-k='{e(kk)}'{f' data-f={chr(39)}{e(r.get(chr(102)))}{chr(39)}' if r.get('f') else ''}"
                       f"{f' data-ln={chr(39)}{e(r.get(chr(108) + chr(110)))}{chr(39)}' if r.get('ln') else ''}><td class=tk data-s='{e(r['key'])}' title='{e(ps(kk) + (f' · {ps(r.get(chr(119) + chr(104) + chr(121)))}' if r.get('why') else ''))}'>"
                       f"{'<i class=cmk aria-hidden=true></i>' if r.get('c7') else ''}{e(r['key'][len(gp):] if ps(r['key']).startswith(gp) else r['key'])}</td>"
                       f"<td class=tds>{e(r.get('ds'))}</td><td class=tds>{e(r.get('lr'))}</td>"
                       + (f'<td class=pth>{e(cp[0])}</td>' if has_k else '') + (f"<td class=pth{f' title={chr(39)}{e(cp[1])}{chr(39)}' if cp[1] else ''}>{e(cp[1])}</td>" if has_p else '')
                       + f"<td class='tv{' tve' if r.get('ed') else ''}'{' tabindex=0' if r.get('ed') else (f' title={chr(39)}' + e('read-only: ' + ps(r.get('lk'))) + chr(39)) if r.get('lk') else ''}>"
                       f"{'<i class=slk aria-hidden=true></i>' if r.get('lk') else ''}{e(r.get('val'))}</td><td class=tv>{e(r.get('dflt'))}</td>"
                       + ('<td></td>' if r.get('hd') else f"<td title='{e(r.get('src') or 'default')}'><i class='lgk p{'c' if sk == 'o' else sk}'></i>{e(sl)}</td>")
                       + f"<td{f' data-s={chr(39)}{e(r.get(chr(99) + chr(104) + chr(103) + chr(65) + chr(116)))}{chr(39)}' if r.get('chgAt') else ''}>{e(ps(r.get('chg')) + (f' · {ft}' if ft else '')) if r.get('chg') else ''}</td></tr>")
        cols = ['key|11%', 'what it does|21%', "how it's learned|21%"] + (['scope|7%'] if has_k else []) + (['path|auto'] if has_p else []) + ['value|9%', 'default|8%', 'source|7%', f"changed · from → to|{'10%' if has_p else 'auto'}"]
        tbl = (f"<div class=tw><table class=tkt><colgroup>{''.join(f'<col style={chr(39)}width:{c.split(chr(124))[1]}{chr(39)}>' for c in cols)}</colgroup><thead><tr>"
               f"{''.join(f'<th aria-sort=none><button type=button class=tks>{e(c.split(chr(124))[0])}</button></th>' for c in cols)}</tr></thead><tbody>{''.join(trs)}</tbody></table></div>")
        bdg = f'<span class=bdg>{g7} changed</span>' if g7 else ''
        tun_g.append(f"<button type=button class='tgb{' c7g' if g7 else ''}' id=tg-{gid} aria-expanded=false aria-controls=tp-{gid} aria-label='{e(g_say)}'><span class=tgh><span class=tgn title='{e(gname)}'>{e(gname)}</span><small>{g_n}</small></span>"
                     f"<span class=tgm>{bdg}</span>{g_bar}</button>"
                     f"<section class='tgp f{' c7g' if g7 else ''}' id=tp-{gid} data-t=tg-{gid} aria-label='{e(gname)} keys'><div class=tph><b>{e(ss.format_label(gname, humanize=True))}</b><small>{g_n} key{'' if g_n == 1 else 's'}</small>{bdg}"
                     f"<button type=button class=tpx aria-label='Close {e(gname)}' title='Close (Esc)'>×</button></div>{tbl}</section>")
    n_keys = len(ss._uniq([r['key'] for r in tun]))
    n_c7 = len(ss._uniq([r['key'] for r in tun if r.get('c7')]))
    tg_bar = ("<div class=tgc><input id=tgq type=search placeholder='Search keys' aria-label='Search settings keys'><button type=button class=tgk data-tga=ch aria-pressed=false>Changed only</button>"
              "<button type=button class=tgk data-tga=all aria-pressed=false>Expand all</button><button type=button class=tgk data-tga=none>Collapse all</button>"
              + (f'<span class=tgst><span class=pill>{n_keys} keys</span><span class=pill>{n_c7} changed this week</span></span>' if tun else '') + '</div>')
    t_leg = legend("bar: <i class='lgk pl'></i>learned <i class='lgk ps'></i>shadow <i class='lgk pc'></i>local <i class='lgk pd'></i>default · <span class=bdg>n changed</span> = in 7 days",
                   'a tile = a key group; its bar = the share of its keys from each source (shadow = proposed, not applied; local = set in config or pinned) · tap a tile or press Enter: its keys open under its row; '
                   'again or Esc closes · Expand all = every group as a list · tap a table header to sort · chips filter')
    t_tsv = "key\twhat it does\thow it's learned\tscope\tpath\tvalue\tdefault\tsource\tchanged · from → to\twhy"   # header only: the page JS reads the rows from the tables
    t_copy = f"<button type=button class='chip tsv' data-tsv='{e(t_tsv)}' title='the {len(tun)} rows as tab-separated text'>copy as TSV</button>"
    t_set = fold('settings', 'Settings', '' if tun else 0, f"{tg_bar}{ps(sx_p.get('chips'))}{ps(sx_p.get('note'))}<div class=tgs data-mk=params-now>{''.join(tun_g)}</div>{t_leg}", cls='sub')
    pdh = ''
    if drift:
        pdh = fold('param-day', 'Changed key · day', len(pd), f"<div class=pdk data-mk=param-day>{drift}</div>" + legend("<i class='lgk pu'></i>up <i class='lgk pw'></i>down · →default = reset",
                                                                                                                             'now = the value today · hover a row for the full key, scope and why'), cls='sub')
    return fold('tuning', 'Tuning', len(tun), pdh + t_set, cls='sub', extra=t_copy), sx_p


def _params_rows():
    """The Tuning rows: param show -Json, source = approved | state (· config source)."""
    from _kit import params
    apv = (params.read_params() or {}).get('approved') or {}
    rows = json.loads(_need('bossy.lib.outcomes:invoke_param_verb')('show', json_=True) or '[]')
    iso = _need('bossy.lib.outcomes:outcome_iso')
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


# ---- release: every lease of an agent (release, board leave, workflows after each stage); idempotent
def agent_builds(agent, dirs=()):
    """Get-KitAgentBuilds: live gated builds of agent ('*' = all): its gate owner name, or a dir inside one of its worktrees."""
    def inside(p):
        p = str(p or '').rstrip('\\/').lower()
        return any(w and p.startswith(str(w).rstrip('\\/').lower()) for w in dirs)
    return [t for t in _ledger_entries(False) if agent == '*' or t.get('owner') == agent or inside(t.get('dir'))]


def stop_agent_builds(agent, reason, dirs=()):
    """Stop-KitAgentBuilds: killed, marked with reason (the gate prints it)."""
    out = []
    for t in agent_builds(agent, dirs):
        if not proc.pid_alive(int(t['pid'])):
            continue
        f = t.pop('_file')
        t['reclaimed'] = reason
        jsonio.write_atomic(f, json.dumps(t, indent=2))
        proc.kill_tree(int(t['pid']))
        out.append(f"{t.get('owner')} build: stopped {t.get('kind')} (pid {t['pid']})")
    return out


RELEASE_FAILED = {'v': False}


def release_agent(agents, reason='agent finished', session=''):
    """Invoke-KitReleaseAgent: every lease of each agent (phone, slot, env, gpu, seat, builds, land queue, tabs, stale log holds).
    session: the leaver's; a slot another live session leased stays."""
    agents = config.split_list(agents if isinstance(agents, (list, tuple)) else [agents])
    if not agents:
        from _kit import cli
        cli.stop('usage: bossy.py release -Agent <id>[,<id>] [-Reason <why>]')
    from _kit import leases

    def sub(name, a):
        r = run_cmd(name, a, 180)
        last = ([x for x in re.split(r'\r?\n', f'{r.out} {r.err}') if x.strip()] or [''])[-1]
        if r.code:
            RELEASE_FAILED['v'] = True
            return f'FAILED {last}'
        return last
    try:
        ctx = leases.lease_reason(reason)
    except NotImplementedError:
        import contextlib
        ctx = contextlib.nullcontext()
    out = []
    with ctx:
        envs = []
        lfs = glob.glob(osp.join(glob.escape(paths.kit_path('localenv')), '*.json'))
        if any(any(f'"{a}"' in (jsonio.read_text(f) or '') for a in agents) for f in lfs):
            envs = local_env_status()
        tabs = [v for o in _json_files(paths.kit_path('sessions'), 'tabs-*.json') for k, v in o.items() if k != '_file' and isinstance(v, dict) and v.get('agent')]
        has_pw = _has_playwright()
        for a in agents:
            n = 0
            phones = lambda: [p for p in _json_files(paths.kit_path('phones')) if isinstance(p, dict)]
            slots = lambda: [s for s in _json_files(paths.kit_path('wt-slots')) if isinstance(s, dict) and s.get('slot') and s.get('agent') == a]   # lanes.json there is a list
            if kit_cmd('swarm') and any(p.get('agent') == a for p in phones()):
                out.append(f"{a} phone: {sub('swarm', ['release', '-Agent', a])}")
                n += 1
            if [s for s in slots() if not s.get('parked')]:   # WIP commit or parked: never lost
                out.append(f"{a} slot: {sub('dev', ['wt', 'release', '-Agent', a, '-Reason', reason] + (['-Session', session] if session else []))}")
                n += 1
            for ev in envs:
                if any(l.get('agent') == a for l in ev.get('leases') or []):
                    out.append(f"{a} env: {sub('local', ['release', '-Env', ev['env'], '-Agent', a])}")
                    n += 1
                if any(h.get('who') == a for h in ev.get('holds') or []):
                    out.append(f"{a} env: {sub('local', ['unhold', '-Env', ev['env'], '-Agent', a])}")
                    n += 1
                if any(l and l.get('agent') == a for r in ev.get('repos') or [] for l in r.get('layers') or []):
                    out.append(f"{a} env: {sub('local', ['drop', '-Env', ev['env'], '-Agent', a, '-Note', reason])}")
                    n += 1
            try:
                from _kit import gate
                g0 = sum(1 for l in (gate.gpu_state() or {}).get('leases') or [] if l.get('holder') == a)
                if g0:
                    gate.remove_gpu(holder=a)
                    out.append(f'{a} gpu: {g0} lease(s) released')
                    n += 1
            except NotImplementedError:
                pass
            # a QA seat ('test:T1@<run>'): pokey releases it
            if any(s.get('agent') == a for s in _json_files(osp.join(paths.kit_path('qa-seats'), 'seats'))):
                out.append(f"{a} seat: {sub('qa', ['seat', 'release', '-Agent', a])}")
                n += 1
            for x in stop_agent_builds(a, reason):
                out.append(x)
                n += 1
            if any(e.get('agent') == a and (not session or e.get('session') == session) for e in land_line(lock_state())):
                try:
                    _need('bossy.lib.kit_admin:update_land')('release', a, session)
                    out.append(f'{a} land: left the kit landing queue')
                    n += 1
                except NotImplementedError:
                    pass
            mine_tabs = [t for t in tabs if t.get('agent') == a]
            swept = False
            if mine_tabs and has_pw:
                r = _browser_sweep(a, 120)
                out.append(f"{a} tabs: {r.out.strip() or '0'} closed" if r.code == 0 else f'{a} tabs: sweep failed (exit {r.code})')
                n += 1
                swept = True
            # a hold only the leases log still has: kinds whose stores were checked above and hold nothing of a
            kinds = ['env', 'env-layer', 'gpu'] + (['tab'] if swept or not mine_tabs else []) + ([] if slots() else ['slot']) + ([] if any(p.get('agent') == a for p in phones()) else ['lane'])
            lo = [x for x in resource_rows(util.now() - datetime.timedelta(hours=_p('supervise.windowHours'))) if x['key'].split('|')[0] in kinds and a in x['agents']]
            for x in lo:
                xk, xn = x['key'].split('|', 1)
                try:
                    leases.write_lease_log('release', xk, xn, {'agent': a}, f'{reason} (no store held it: log row closed)')
                except NotImplementedError:
                    log.write_log('leases', 'release', {'kind': xk, 'name': xn, 'agent': a, 'reason': f'{reason} (no store held it: log row closed)'})
            if lo:
                out.append(f"{a}: {len(lo)} stale log hold(s) closed: {', '.join(x['resource'] for x in lo)}")
            elif not n:
                out.append(f'{a}: no lease held')
    return out


# ---- lines: board show and recover
def board_lines_resources():
    """Get-KitBoardLinesResources: board show: QA seats and local-env leases."""
    out = []
    for o in _json_files(osp.join(paths.kit_path('qa-seats'), 'seats')):
        out.append(f"  seat: {o.get('agent')} {o.get('kind')} {o.get('need')} GB since {o.get('since')}{' (holder gone)' if util.holder_alive(o) is False else ''}")
    for ev in local_env_status():
        for l in (x for x in ev.get('leases') or [] if x):
            out.append(f"  lease: {ev.get('env')} {l.get('agent')} on {', '.join(map(str, l.get('services') or []))} {'until ' + str(l['until']) if l.get('until') else 'while live'}")
    return out


def local_env_status():
    """Get-KitLocalEnvStatus: envy status -Json: the env's own report, never its files."""
    if not kit_cmd('local'):
        return []
    r = run_cmd('local', ['status', '-Json'], 60)
    try:
        v = json.loads(r.out)
    except ValueError:
        return []
    return v if isinstance(v, list) else [v] if isinstance(v, dict) else []


def recover_lines_resources():
    """Get-KitRecoverLinesResources: env and phone leases with no live holder."""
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


# ---- cleanup: idle resources (ctx: now, dry_run, actions, gone(path, why), old(path, hours))
def _cn(ctx):
    return getattr(ctx, 'now', None) or util.now()


def cleanup_resources(ctx):
    """Invoke-KitCleanupResources: holderless test browsers, idle / surplus browser profiles, idle daemons (cleanup.idleDaemons)."""
    now = _cn(ctx)
    profiles = paths.kit_path('chrome-profiles')
    rx = re.compile(r'(?i)^(chrome|msedge|chromium(-browser)?|chrome-headless-shell|headless_shell|google chrome|microsoft edge|firefox|MiniBrowser|WebKitWebProcess)(\.exe)?$')
    chromes = [p for p in sweep_procs(True) if rx.match(p['name']) and re.search(r'--?headless|-juggler', p['cmd'] or '') and profiles in (p['cmd'] or '')]
    qa_runs = [osp.basename(x) for x in glob.glob(osp.join(glob.escape(paths.kit_path('qa-runs')), '*')) if osp.isdir(x)]
    bm = _p('idle.beatMinutes')
    qa_active = sum(1 for e in _json_files(paths.kit_path('board')) if e.get('status') != 'left' and _min(now, _dt(e.get('beat'))) < bm and (e.get('run') in qa_runs or 'chrome:' in str(e.get('worktrees') or '')))
    ports = jsonio.read_json(paths.kit_path('browser-ports'), {}) or {}
    key_of = {str(v): k for k, v in ports.items()}
    ids = {c['pid'] for c in chromes}
    for c in (c for c in chromes if c['ppid'] not in ids):
        tabs = None
        m = re.search(r'--remote-debugging-port=(\d+)', c['cmd'] or '')
        if m and key_of.get(m[1]):
            tabs = jsonio.read_json(osp.join(paths.kit_path('sessions'), f"tabs-{key_of[m[1]].replace('|', '__')}.json"))
        tabs = tabs if isinstance(tabs, dict) else {}
        if any(not n.startswith('_') and isinstance(v, dict) and v.get('pid') and proc.pid_alive(int(v['pid'])) for n, v in tabs.items()):
            continue
        since = datetime.datetime.fromtimestamp(int(tabs['_idle']) / 1000, UTC) if tabs.get('_idle') else c['created']
        if _min(now, since) >= _p('idle.graceMinutes'):
            ctx.actions.append(f"killed headless browser pid {c['pid']} (no live tab holder for {int(_min(now, since))} min)")
            if not ctx.dry_run:
                proc.kill_tree(c['pid'])
    in_use = sorted({m[1] for c in chromes for m in [re.search(r'chrome-profiles[\\/](\d+)', c['cmd'] or '')] if m})
    pdirs = [x for x in glob.glob(osp.join(glob.escape(profiles), '*')) if osp.isdir(x)]
    for p in pdirs:
        if osp.basename(p) not in in_use and ctx.old(p, 24):
            ctx.gone(p, 'idle browser profile')
    seats_active = sum(1 for s in _json_files(osp.join(paths.kit_path('qa-seats'), 'seats')) if util.holder_alive(s) is not False)
    mx = max(0, config.conf().max_browser_profiles)   # the one reader (default 4): 0 here deleted every idle profile (audit P4)
    if not seats_active and not qa_active:   # Chrome rewrites "Local State" on use
        left = []
        for p in (x for x in pdirs if osp.exists(x)):
            ls = osp.join(p, 'Local State')
            left.append((p, osp.getmtime(ls) if osp.exists(ls) else osp.getmtime(p)))
        for p, _u in sorted(left, key=lambda x: -x[1])[mx:]:
            if osp.basename(p) not in in_use:
                ctx.gone(p, f'browser profile beyond the newest {mx} (cleanup.maxBrowserProfiles)')
    # cleanup.idleDaemons: stopped after cleanup.idleDaemonMinutes while no gate build of busyKinds runs
    for dm in (x for x in (config.setting('cleanup.idleDaemons', []) or []) if isinstance(x, dict) and x.get('match')):
        if os.environ.get('KIT_KEEP_DAEMONS'):
            break   # tests: their own gate dir cannot see the machine's builds
        if dm.get('busyKinds') and any(re.search(dm['busyKinds'], str(e.get('kind') or '')) for e in _ledger_entries(False)):
            continue
        for d in sweep_procs():
            if not re.search(str(dm.get('process') or '.'), d['name']) or not re.search(dm['match'], d['cmd'] or ''):
                continue
            if d['created'] and _min(now, d['created']) > _p('cleanup.idleDaemonMinutes'):
                ctx.actions.append(f"stopped idle {dm.get('label') or dm['match']} pid {d['pid']} ({d['ws'] / 2 ** 30:.1f} GB)")
                if hasattr(ctx, 'freed'):
                    ctx.freed += int(d['ws'])
                if not ctx.dry_run:
                    proc.kill_tree(d['pid'])


def cleanup_locks(ctx):
    """Invoke-KitCleanupLocks: kept lock files whose file went outside the lock: unheld after a day -> gone (4 levels deep)."""
    for rt in (paths.kit_path('work'), paths.kit_path('cache')):
        base = rt.rstrip('\\/').count(os.sep)
        for dp, dn, fn in os.walk(rt):
            if dp.count(os.sep) - base >= 3:
                dn[:] = []
            for f in fn:
                if not f.endswith('.lock'):
                    continue
                lk = osp.join(dp, f)
                data = lk[:-5]
                try:
                    small = osp.getsize(lk) <= 64
                except OSError:
                    continue
                if small and re.search(r'\.(json|jsonl|md|txt)$', data) and not osp.exists(data) and ctx.old(lk, 24) and not jsonio.lock_held(data):
                    ctx.gone(lk, 'lock file of a gone file')


def _size(p):
    if osp.isfile(p):
        return osp.getsize(p)
    n = 0
    for dp, _dn, fn in os.walk(p):
        for f in fn:
            try:
                n += osp.getsize(osp.join(dp, f))
            except OSError:
                pass
    return n


def cleanup_agent_dirs(ctx):
    """Invoke-KitCleanupAgentDirs: work/agents/<id> over cleanup.agentDirMaxMB: its oldest entries idle 24 h+ go until it fits;
    still over = an OVER CAP line."""
    cap = _p('cleanup.agentDirMaxMB') * 2 ** 20
    peak = 0
    for ad in (x for x in glob.glob(osp.join(glob.escape(paths.kit_path('agents')), '*')) if osp.isdir(x)):
        parts = [(osp.join(ad, x), _size(osp.join(ad, x))) for x in os.listdir(ad)]
        total = sum(s for _p0, s in parts)
        peak = max(peak, total)   # the run's largest folder, before pruning
        if total <= cap:
            continue
        for pt, sz in sorted(parts, key=lambda x: osp.getmtime(x[0])):
            if total <= cap:
                break
            if ctx.old(pt, 24):
                ctx.gone(pt, f'agent folder over {int(cap / 2 ** 20)} MB')
                total -= sz
        if not ctx.dry_run and total > cap:
            ctx.actions.append({'mb': 0, 'why': f'OVER CAP agent folder {int(total / 2 ** 20)} MB > {int(cap / 2 ** 20)} MB, all of it written in the last 24 h', 'path': ad})
    if not ctx.dry_run and peak:
        try:
            _need('_kit.params:add_obs')('cleanup.agentDirMaxMB', peak / 2 ** 20)
        except NotImplementedError:
            pass


def cleanup_task_files(ctx):
    """Invoke-KitCleanupTaskFiles: task files named by a CLI flag (.state/tasks/--help.json)."""
    for tf in glob.glob(osp.join(glob.escape(paths.kit_path('tasks')), '*.json')):
        if not paths.task_id_ok(osp.splitext(osp.basename(tf))[0]):
            ctx.gone(tf, 'task file of an invalid task id')


def supervise_flags_scratch(auto_fix=False):
    """Get-KitSuperviseFlagsScratch: scratch and suspended orphans (storage)."""
    st = 'bossy.lib.storage'
    ls = list(_need(f'{st}:stop_scratch_orphans')(dry_run=not auto_fix)) + list(_need(f'{st}:stop_suspended_orphans')(dry_run=not auto_fix))
    return [flag('INFO' if auto_fix else 'WATCH', f'auto-fixed: {l}' if auto_fix else l, 'Nothing to do.' if auto_fix else 'supervise -AutoFix or bossy.py cleanup stops it.') for l in ls]


# ---- launch: pauses a launch releases; a buildy launch's item tasks (launch -Self, launch -Check)
_RUNS = {'stopped_runs': 'launch', 'resolve_run_id': 'launch', 'set_launch_field': 'recover', 'wt_state': 'recover'}   # no bossy.lib.runs


def _bossy(fn):
    return _need(f'bossy.lib.{_RUNS[fn]}:{fn}')


def update_self_holder(d, run_id, script):
    """Update-KitSelfHolder: resumeFromRunId keeps the folder: its self record re-bound to this session."""
    from _kit import status
    c, leaf, out = {}, osp.basename(str(script or '')), []

    def mine(s):
        if s.get('wfDir'):
            return osp.basename(str(s['wfDir']).rstrip('\\/')) == run_id
        if osp.basename(str(s.get('script') or '')) != leaf or not s.get('fnv') or _min(util.now(), _dt(s.get('at'))) / 60 > _p('launch.selfRecordHours'):
            return False
        if 'wd' not in c:
            c['wd'] = [w for w in status.workflow_dirs() if osp.basename(str(w)) == run_id]
        return bool(c['wd']) and _bossy('resolve_run_id')({'selfFile': s['_file'], 'leaf': leaf, 'run': s.get('run')}, c['wd'], fnv_only=True) == run_id
    for so in _json_files(d, 'self-*.json'):
        if so.get('completed') or not mine(so):
            continue
        f = so['_file']
        with jsonio.locked(f):
            x = jsonio.read_json(f) or {}
            x.update(proc.holder())
            x.pop('crashed', None)
            x['rebound'] = _stamp()
            jsonio.write_state(f, x)
        out.append(f're-bound {osp.basename(f)} to this session')
    return out


def stop_learn(s, by):
    """Invoke-KitStopLearn: run stopped before Learn: signals + report once (launch field learned)."""
    from _kit import status
    recs = [f for f in (s.get('file'), s.get('selfFile')) if f and osp.exists(f)]
    if not recs or any((jsonio.read_json(f) or {}).get('learned') for f in recs):
        return []
    wfs = list(status.workflow_dirs())
    rid = s.get('runId') or _bossy('resolve_run_id')(s, wfs)
    wf = next((w for w in wfs if rid and osp.basename(str(w)) == rid), None)
    jl = []
    if wf and osp.isfile(osp.join(str(wf), 'journal.jsonl')):
        for line in open(osp.join(str(wf), 'journal.jsonl'), encoding='utf-8', errors='replace'):
            try:
                jl.append(json.loads(line))
            except ValueError:
                pass
    lab = {e.get('agentId'): str(e.get('label')) for e in jl if e.get('type') == 'started'}
    res = [e for e in jl if e.get('type') == 'result']
    n = 0
    wfs_f = osp.join(paths.KIT_DIR, 'workflows', s['leaf']) if s.get('leaf') else None
    no_learn = bool(wfs_f and osp.isfile(wfs_f) and "phase('Learn')" not in (jsonio.read_text(wfs_f) or ''))
    if not any(e.get('type') in ('finished', 'completed', 'done') for e in jl) and 'learn' not in lab.values():
        leaf = str(s.get('leaf') or '')
        skill = 'crafty' if leaf.startswith('buildy') else 'pokey' if leaf.startswith('testy') else 'bossy'
        cut = lambda t: re.sub(r'\s+', ' ', str(t or ''))[:200]
        since = _dt(s.get('at')) or util.now() - datetime.timedelta(days=_p('launch.learnLookbackDays'))
        sig = []
        for r in res:
            l, rr = lab.get(r.get('agentId')), r.get('result') or {}
            if rr.get('error'):
                sig.append(('failure', f"{l}: {cut(rr['error'])}"))
            if rr.get('handoff'):
                sig.append(('friction', f"{l} handed off at its budget: {cut(rr['handoff'])}"))
            b = [f for f in rr.get('findings') or [] if f.get('severity') == 'blocking']
            if str(l).startswith('review:') and b:
                sig.append(('defect-missed', f"{l}: {len(b)} blocking finding(s), first: {cut(b[0].get('problem'))}"))
            nt = [c for c in rr.get('checks') or [] if c.get('result') == 'NOT_TESTED']
            if nt:
                sig.append(('friction', f"{l}: {len(nt)} check(s) NOT_TESTED, first {nt[0].get('id')}: {cut(nt[0].get('observed'))}"))
            nr = [c for c in rr.get('checks') or [] if re.search(r'(?i)not reproduced|inconclusive', str(c.get('verify') or ''))]
            if nr:
                sig.append(('false-positive', f"{l}: {len(nr)} check(s) not reproduced or inconclusive in verify, first {nr[0].get('id')}: {cut(nr[0].get('verify'))}"))
        g = [x for x in log.read_log(['guard'], since) if x.get('event') == 'deny' and x.get('run') == s.get('run')]
        if g:
            sig.append(('rule-violation', f"guard blocked {len(g)} command(s), first: {cut(g[0].get('why'))}"))
        for dd in log.read_log(['decisions-log'], since):
            if dd.get('kind') == 'envfix' and dd.get('status') == 'pending' and dd.get('run') == s.get('run'):
                sig.append(('stale-env', f"ENV-FIX {dd.get('agent')}: {cut(dd.get('question'))}"))
        if by != 'pause' and not no_learn:
            sig.append(('friction', f'run stopped by {by} before its Learn phase: {len(lab)} step(s), {len(res)} result(s)'))
        for k, t in sig:
            log.write_log('signals', '', {'skill': skill, 'kind': k, 'text': t, 'ref': s.get('run'), 'source': f'stop:{by}'})
            n += 1
        if rid:   # waves/<id>.json; bounded: pause must stay quick
            run_cmd('orch', ['report', '-Run', rid, '-Stopped'], 30)
    _bossy('set_launch_field')(recs, 'learned', f'{_stamp()} ({by})')
    return [f"learn: run {s.get('run')} stopped by {by} - {f'{n} signal(s) recorded' if n else 'nothing to record (finished, its own Learn phase ran or a clean pause)'}"]


def clear_pause_for(run):
    """Clear-KitPauseFor: a (re)launch ends its pause and leaves a '*' pause."""
    out = []
    for p in _json_files(paths.kit_path('pauses')):
        if p.get('state') == 'resumed' or not util.pause_covers(p, run):
            continue
        f = p['_file']
        with jsonio.locked(f):
            j = jsonio.read_json(f) or {}
            if j.get('run') == '*':
                j['released'] = [x for x in j.get('released') or [] if x] + [run]
            else:
                j['state'], j['resumedAt'] = 'resumed', _stamp()
            j['releasedBy'] = [x for x in j.get('releasedBy') or [] if x] + [f'launch {run} {_stamp()}']
            jsonio.write_atomic(f, json.dumps(j, indent=2, ensure_ascii=False))
        out.append(f"PAUSE {osp.basename(f)} ({p.get('reason')}) released for run {run}: it was launched again")
    return out


# ---- pause: pause / pause -Status and the finisher behind them; finished runs closed (bossy pause, resume, recover, health)
def pause_line(reason, session):
    """Get-KitPauseLine: one KIT PAUSE line (AGENTS.md 'Pause': the coordinator's word)."""
    return (f'KIT PAUSE from the coordinator (bossy.py pause: {reason}): now: let a running git, push or MR call finish, never cut one; a build, test, env deploy or browser run stops '
            f'(the kit stopped gated builds: that step is not done); crafty.py checkpoint -Step <last done step> -Next \'redo: <the step you were in>\', crafty.py wt commit (WIP, no push), '
            f'release your leases, then board leave -Session {session} -Status paused (again while it prints KIT STOP); return no result')


def start_pause(run='', all_=False, reason='owner pause', wait=10.0, status=False, finish='', everyone=False, kind='all', wait_given=False):
    """Start-KitPause: record + PAUSE messages + runs marked in seconds; waiting for agents, stop-learn and the local-env stop run in
    the background (wait_given: inline). Returns (lines, exit code)."""
    if status:
        return show_pause()
    if finish:
        return complete_pause(finish, wait), 0
    if not (run or all_):
        return ['usage: bossy.py pause -Run <run> | -All [-Kind all|product|kit] [-Reason "<why>"] [-Wait <min>: block until agents leave] [-Everyone] | -Status'], 2
    from bossy.lib import sessions
    sr = 'crafty.lib.supervise_report'
    board0 = [e for e in _json_files(paths.kit_path('board')) if e.get('status') != 'left' and util.holder_alive(e) is not False]
    stopped = _bossy('stopped_runs')
    foreign = {} if everyone else sessions.foreign_runs(list(stopped(hours=24, all_=True)) + board0)
    if run and foreign.get(run):
        return [f'OWNED: run {run} belongs to {foreign[run]}: pause it in that session, or add -Everyone'], 1
    pd = paths.kit_path('pauses', create=True)
    pf = osp.join(pd, f"{_need('crafty.lib.task_items:new_name')('pause', (kind or 'all') if all_ else run, pd)}.json")
    rec = {'at': _stamp(), 'reason': reason, 'line': pause_line(reason, '{session}'), 'run': '*' if all_ else run, 'kind': kind, 'state': 'pausing', 'wait': wait,
           'finisher': os.getpid() if wait_given else None, 'agents': [], 'runs': [], 'released': list(foreign), **sessions.me()}
    jsonio.write_state(pf, rec)   # from now every board beat prints PAUSE
    mine = lambda x: (all_ or x.get('run') == run) and not foreign.get(str(x.get('run'))) and util.pause_covers(rec, str(x.get('run') or ''))
    live = [b for b in board0 if mine(b) and (everyone or b.get('run') or not sessions.run_owner(b))]
    send = _need(f'{sr}:send_board_msg')
    for b in live:
        send('coordinator', b['agent'], pause_line(reason, b.get('session')), 'pause')
    why = f'PAUSE ({reason}): redo this step after resume'
    if all_ and not foreign and kind == 'all':
        builds = stop_agent_builds('*', why)
    else:
        builds = [x for b in live for x in stop_agent_builds(b['agent'], why, list(b.get('worktrees') or []))]
    closed = close_finished_runs(24)   # after PAUSE went out: agents stop at once
    runs = [s for s in stopped(hours=24, all_=True) if mine(s)]
    for s in runs:
        _bossy('set_launch_field')([s.get('file'), s.get('selfFile')], 'paused', pf)
        rec['runs'].append({'run': s.get('run'), 'leaf': s.get('leaf'), 'runId': s.get('runId'), 'file': s.get('file'), 'selfFile': s.get('selfFile'), 'at': _stamp(_dt(s.get('at'))) if s.get('at') else None,
                            'launch': jsonio.read_json(s['file']) if s.get('file') else None, 'self': jsonio.read_json(s['selfFile']) if s.get('selfFile') else None})
    rec['agents'] = [{'agent': b.get('agent'), 'run': b.get('run'), 'session': b.get('session'), 'board': b['_file'], 'confirmed': False} for b in live]
    with jsonio.locked(pf):
        if (jsonio.read_json(pf) or {}).get('state') != 'resumed':   # a relaunch meanwhile released it
            jsonio.write_state(pf, rec)
    out = list(closed)
    out.append(f"PAUSE sent to {len(live)} agent(s){' (' + ', '.join(b['agent'] for b in live) + ')' if live else ''}; {len(runs)} run(s) marked paused{': ' + ', '.join(str(s.get('run')) for s in runs) if runs else ''}; "
               f"{len(builds)} build(s) / test(s) stopped{' (' + '; '.join(builds) + ')' if builds else ''}")
    if wait_given:
        out.append(f'waiting up to {wait} min for each to leave at a checkpoint')
        return out + complete_pause(pf, wait), 0
    _need(f'{sr}:background_call')(f'pause-finish {osp.splitext(osp.basename(pf))[0]}', kit_cmd_text('orch'), ['pause', '-Finish', pf, '-Wait', f'{wait:g}'])
    out.append(f'PAUSING: agents stop at their next step boundary (up to {wait:g} min; builds and tests were stopped, a git or MR call finishes first); local env stops after that')
    out.append(f'check: bossy.py pause -Status (says when it is safe to power off); record: {pf}')
    return out, 0


def journal_finished(d, leaf, quiet_min=2.0):
    """Test-KitJournalFinished: an end marker, or its last step (the workflow's last phase) answered and none running."""
    from _kit import status
    j = osp.join(str(d or ''), 'journal.jsonl')
    if not d or not osp.isfile(j) or (time.time() - osp.getmtime(j)) / 60 < quiet_min:
        return False
    ev = []
    for line in open(j, encoding='utf-8', errors='replace'):
        try:
            ev.append(json.loads(line))
        except ValueError:
            pass
    if any(e.get('type') in ('finished', 'completed', 'done') for e in ev):
        return True
    st = [e for e in ev if e.get('type') == 'started']
    res = [e.get('agentId') for e in ev if e.get('type') == 'result']
    wf = osp.join(paths.KIT_DIR, 'workflows', str(leaf or ''))
    if not st or not leaf or not osp.isfile(wf) or st[-1].get('agentId') not in res or list(status.journal_running(st, res) or []):
        return False
    phases = re.findall(r"phase\('(\w+)'\)", jsonio.read_text(wf) or '')
    return bool(phases) and str(st[-1].get('phase')) == phases[-1]


def close_finished_runs(hours=168):
    """Close-KitFinishedRuns (hook close_finished_runs): open launch records whose journal finished -> completed."""
    from _kit import status
    wfs = list(status.workflow_dirs())
    now = _stamp()
    out = []
    for s in _bossy('stopped_runs')(hours=hours, raw=True):
        sj = jsonio.read_json(s['selfFile']) if not s.get('runId') and s.get('selfFile') else None
        sj = sj or {}
        rx = re.compile(re.escape(f"launch -Self -Script {s.get('leaf')} -Run '{s.get('run')}' ") + f".*-Fnv {re.escape(str(sj.get('fnv') or ''))}")
        wf = None
        if s.get('runId'):
            wf = next((w for w in wfs if osp.basename(str(w)) == s['runId']), None)
        elif sj.get('wfDir') and sj.get('fnv'):
            for w in wfs:
                if _full(w) == _full(str(sj['wfDir'])) and any(rx.search(jsonio.read_text(a) or '') for a in glob.glob(osp.join(glob.escape(str(w)), 'agent-*.jsonl'))):
                    wf = w
                    break
        hl = sum(1 for x in (s.get('record'), sj) if x and util.holder_alive(x) is True)
        if not wf or not journal_finished(str(wf), s.get('leaf'), 10 if hl else 2):
            continue
        fs = [f for f in (s.get('file'), s.get('selfFile')) if f]
        _bossy('set_launch_field')(fs, 'completed', now)
        for f in fs:   # its own Learn phase ran
            if not (jsonio.read_json(f) or {}).get('learned'):
                _bossy('set_launch_field')([f], 'learned', f'{now} (finished: journal)')
        out.append(f"closed finished run {s.get('run')} ({osp.basename(str(wf))}): its journal ended at the last phase")
    return out


def pause_job(pf):
    """Get-KitPauseJob: the background finisher's log and liveness."""
    b = osp.join(paths.kit_path('background', create=True), paths.slug(f'pause-finish {osp.splitext(osp.basename(pf))[0]}'))
    j = jsonio.read_json(f'{b}.json') or {}
    return {'log': f'{b}.out', 'live': bool(j and proc.pid_alive(j.get('pid'), j.get('start') or None))}


def close_stale_pauses(hours=24):
    """Close-KitStalePauses: an open pause nobody needs -> resumed (its run worked again, or old with session and finisher gone)."""
    rows = _json_files(paths.kit_path('board'))
    now = util.now()
    out = []
    for p in _json_files(paths.kit_path('pauses')):
        if p.get('state') not in ('paused', 'pausing') or not p.get('at'):
            continue
        at = _dt(p['at'])
        own = [a.get('session') for a in p.get('agents') or []]
        back = None
        if str(p.get('run')) != '*' and p.get('state') == 'paused':
            back = next((r for r in rows if r.get('run') == p['run'] and r.get('joined') and not r.get('paused') and r.get('session') not in own and _dt(r['joined']) > at
                         and (r.get('status') == 'left' or _min(now, _dt(r['joined'])) >= 15)), None)
        why = None
        if back:
            why = f"run {p['run']} worked again: {back.get('agent')} joined {_hm(back['joined'], '%m-%d %H:%M')}"
        else:
            age = (now - at).total_seconds() / 3600
            fin_live = p.get('finisher') and proc.pid_alive(p['finisher'])
            if age >= hours and not p.get('runs') and util.holder_alive(p) is not True and not pause_job(p['_file'])['live'] and not fin_live:
                why = f'{int(age)} h old, its session and finisher gone, no run to resume'
        if not why:
            continue
        f = p['_file']
        with jsonio.locked(f):
            j = jsonio.read_json(f) or {}
            if j.get('state') in ('paused', 'pausing'):
                j['state'], j['resumedAt'] = 'resumed', _stamp()
                j['releasedBy'] = [x for x in j.get('releasedBy') or [] if x] + [f'stale: {why}']
                jsonio.write_atomic(f, json.dumps(j, indent=2, ensure_ascii=False))
        out.append(f"closed pause {osp.basename(f)} ({p.get('reason')}): {why}")
    return out


def _board(a):
    return jsonio.read_json(a.get('board')) if a.get('board') else None


def pause_open(rec):
    """Get-KitPauseOpen: the record's agents still on the board with a live holder."""
    return [a for a in rec.get('agents') or [] if (lambda e: e and e.get('status') != 'left' and util.holder_alive(e) is not False)(_board(a))]


def pause_stopped(rec):
    """Get-KitPauseStopped: left the board with status paused."""
    return [a for a in rec.get('agents') or [] if (lambda e: e and e.get('status') == 'left' and e.get('paused'))(_board(a))]


def pause_count(rec, opn):
    """Get-KitPauseCount: the summary line, then the gone and workflow lines."""
    st = pause_stopped(rec)
    sts, ops = {a.get('session') for a in st}, {a.get('session') for a in opn}
    gone = [a for a in rec.get('agents') or [] if a.get('session') not in sts and a.get('session') not in ops]
    out = [f"{len(st)} of {len(rec.get('agents') or [])} agent(s) stopped (left the board paused)" +
           (f"; gone without a pause (workflow killed or crashed): {', '.join(str(a.get('agent')) for a in gone)} (resume starts them at their last checkpoint)" if gone else '')]
    wf = list(dict.fromkeys(a['run'] for a in opn if a.get('run')))
    if wf:
        out.append(f"a workflow you stopped keeps its rows working: & {kit_cmd_text('orch')} board leave -Run <run> -Status stopped ({', '.join(wf)})")
    return out


def pause_safe(a, at):
    """Test-KitPauseSafe: not confirmed, yet safe to power off (fails closed): a checkpoint since the pause, a clean worktree, no
    gated build, no local-env lease."""
    ck = util.checkpoint(a.get('agent'), str(a.get('run') or ''))
    if not ck or ck.get('done') or not ck.get('updated') or (at and _dt(ck['updated']) < _dt(at)):
        return False
    b = _board(a) or {}
    wts = list(dict.fromkeys(w for w in list(ck.get('worktrees') or []) + list(b.get('worktrees') or []) if re.search(r'[\\/]', str(w)) and osp.isdir(str(w))))
    if not wts or agent_builds(a.get('agent'), wts):
        return False
    if any(f'"{a.get("agent")}"' in (jsonio.read_text(f) or '') for f in glob.glob(osp.join(glob.escape(paths.kit_path('localenv')), '*.json'))):
        return False
    wt_state = _bossy('wt_state')
    for d in wts:
        r = proc.run_exe('git', ['-C', d, 'rev-parse', '--absolute-git-dir'], 30)
        gd = r.out.strip() if not r.code else ''
        if (wt_state(d) or {}).get('dirty') or (gd and any(osp.exists(osp.join(gd, x)) for x in ('index.lock', 'rebase-merge', 'rebase-apply', 'MERGE_HEAD', 'CHERRY_PICK_HEAD'))):
            return False
    return True


def complete_pause(pf, wait):
    """Complete-KitPause: wait for the agents, learn from the stopped runs, stop the local env, state paused; a resume meanwhile wins."""
    from bossy.lib import hooks
    rec = jsonio.read_json(pf) or {}
    until = time.time() + 60 * float(wait)
    resumed = lambda: (jsonio.read_json(pf) or {}).get('state') == 'resumed'
    while True:   # poll-ok: local pause file, bounded by wait minutes
        opn = pause_open(rec)
        if not [a for a in opn if not pause_safe(a, rec.get('at'))] or time.time() >= until or resumed():
            break
        time.sleep(15)
    if resumed():
        return [f'pause {pf} was resumed meanwhile: nothing stopped']
    out = []
    for s in rec.get('runs') or []:
        out += stop_learn({k: s.get(k) for k in ('run', 'leaf', 'runId', 'file', 'selfFile', 'at')}, 'pause')
    count, stopped = pause_count(rec, opn), pause_stopped(rec)
    sts = {a.get('session') for a in stopped}
    wt_state = _bossy('wt_state')
    for a in rec.get('agents') or []:
        b = _board(a) or {}
        ck = util.checkpoint(a.get('agent'), str(a.get('run') or '')) or {}
        dirs = list(dict.fromkeys(x for x in list(ck.get('worktrees') or []) + [w for w in b.get('worktrees') or [] if re.search(r'[\\/]', str(w)) and osp.isdir(str(w))] if x))
        a.update(confirmed=a.get('session') in sts, next=ck.get('next'), checkpoint=ck or None, worktrees=[wt_state(x) for x in dirs])
    if resumed():
        return [f'pause {pf} was resumed meanwhile: nothing stopped']
    hk = [str(x) for x in hooks.run('pause')]   # localenv_supervise: stops unheld services
    if resumed():
        out.append('resumed while the local env stopped: start what the run needs again (envy.py up)')
    with jsonio.locked(pf):   # only this finisher's fields onto the current record
        cur = jsonio.read_json(pf) or {}
        if cur.get('state') != 'resumed':
            cur.update(state='paused', finishedAt=_stamp(), notes=hk, agents=rec.get('agents') or [])
            jsonio.write_state(pf, cur)
    runs = rec.get('runs') or []
    out.append(f"PAUSED {count[0]}{'; not confirmed: ' + ', '.join(str(a.get('agent')) for a in opn) + ' (their last checkpoint and worktree hold the state; resume treats them as crashed)' if opn else ''}; "
               f"{len(runs)} run(s) marked paused{': ' + ', '.join(str(r.get('run')) for r in runs) if runs else ''}")
    out += count[1:] + hk + [f'record: {pf}']
    unsafe = [a for a in opn if not pause_safe(a, rec.get('at'))]
    if unsafe:
        out.append(f"NOT safe yet: {', '.join(str(a.get('agent')) for a in unsafe)} still working; wait (bossy.py pause -Status) or power off anyway = a crash for them (resume starts them at their last checkpoint)")
    else:
        out.append(f"Safe to power off: nothing after this needs the network.{' ' + ', '.join(str(a.get('agent')) for a in opn) + ': not confirmed, at a checkpoint with a clean worktree and no build (resume starts there)' if opn else ''}")
    out.append('Machine stays on: stop the workflow runs and the heartbeat (agents wait in board leave). Back: bossy.py resume -All (or -Run <run>)')
    return out


def show_pause():
    """Show-KitPause: the newest open pause: who still works, safe to power off -> (lines, exit code 0 safe | 1 not yet)."""
    out = close_stale_pauses()
    ps = sorted((p for p in _json_files(paths.kit_path('pauses')) if p.get('state') != 'resumed'), key=lambda p: _dt(p.get('at')) or util.now())
    if not ps:
        return out + ['no pause in effect'], 0
    p = ps[-1]
    job = pause_job(p['_file'])
    if p.get('finisher') and proc.pid_alive(p['finisher']):
        job['live'] = True   # a -Wait pause finishes inline
    if p.get('state') == 'pausing' and not job['live']:
        out += complete_pause(p['_file'], 0)
        return out, 1 if [a for a in pause_open(p) if not pause_safe(a, p.get('at'))] else 0
    opn = pause_open(p)
    unsafe = [a for a in opn if not pause_safe(a, p.get('at'))]
    pc = pause_count(p, opn)
    bg = f"; finishing in the background (log {job['log']})" if job['live'] else ''
    out.append(f"pause {p['_file']}: {p.get('state')} since {_hm(p.get('at'))} ({p.get('reason')}); {pc[0]}; {len(p.get('runs') or [])} run(s) paused{bg}")
    out += pc[1:] + [n for n in p.get('notes') or [] if n]
    if unsafe or p.get('state') != 'paused':
        out.append(f"NOT safe yet: {', '.join(str(a.get('agent')) for a in unsafe) + ' still working' if unsafe else 'local env still stopping'}; check again in a minute")
        return out, 1
    out.append(f"Safe to power off: nothing after this needs the network.{' ' + ', '.join(str(a.get('agent')) for a in opn) + ': not confirmed, at a checkpoint with a clean worktree and no build (resume starts there)' if opn else ''}")
    return out, 0


# ---- origin: the kit origin's default branch (kitBranch, else origin/HEAD): no force push or delete, direct push on
def set_origin_protection():
    """Set-KitOriginProtection (branch.protect; never product repos): lines 'protect: ...', also written to kit-protect."""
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


# ---- page assets: verbatim (byte-equal pages)
# page CSS (Get-KitSupervisePageCss): muted sage palette, light / dark
PAGE_CSS = (
    ':root{--bg:#f4f7f4;--sf:#ffffff;--sf2:#eaefea;--fg:#1a221a;--mt:#5e6c5e;--ln:#d5dfd5;--sage:#647c64;--sage2:#79a86a;--act:#ce8f8a;--watch:#c4b06a;--slate:#5e7f8c;--plum:#8f7a98;--k2:#7f9a78;'
    '--k3:#a98a74;--k4:#a6aca2;--kcap:.6;--hmt:#1a221a;--pop:#ffffff;--sh:0 1px 3px rgba(26,34,26,.06),0 1px 2px rgba(26,34,26,.04)}[data-theme=dark]{--bg:#0c0c0c;--sf:#161b16;--sf2:#212a21;--fg:#d8dee9;'
    '--mt:#8a948a;--ln:#2e3a2e;--sage:#79a86a;--sage2:#9fd48c;--act:#dc9089;--watch:#e0ce8a;--slate:#7f9caa;--plum:#a993b0;--k2:#86a87a;--k3:#ab8f78;--k4:#7a8277;--kcap:.42;--hmt:#0c0c0c;--pop:#1b221b;'
    '--sh:0 4px 20px rgba(0,0,0,0.45)}@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0c0c0c;--sf:#161b16;--sf2:#212a21;--fg:#d8dee9;--mt:#8a948a;--ln:#2e3a2e;--sage:#79a86a;'
    '--sage2:#9fd48c;--act:#dc9089;--watch:#e0ce8a;--slate:#7f9caa;--plum:#a993b0;--k2:#86a87a;--k3:#ab8f78;--k4:#7a8277;--kcap:.42;--hmt:#0c0c0c;--pop:#1b221b;--sh:0 4px 20px rgba(0,0,0,0.45)}}'
    '*{box-sizing:border-box;scrollbar-width:none}::-webkit-scrollbar{display:none}html{touch-action:manipulation}.sc{overscroll-behavior:contain;-webkit-overflow-scrolling:touch;--u:0px;--d:0px;--l:0px;'
    '--r:0px;mask:linear-gradient(#0000,#000 var(--u),#000 calc(100% - var(--d)),#0000),linear-gradient(90deg,#0000,#000 var(--l),#000 calc(100% - var(--r)),#0000);mask-composite:intersect}.sc.u{--u:28px}'
    '.sc.d{--d:28px}.sc.l{--l:28px}.sc.r{--r:28px}.sc:focus-visible{outline:2px solid var(--sage);outline-offset:-2px}#tip{position:fixed;z-index:20;left:0;top:0;width:max-content;'
    'max-width:min(420px,calc(100vw - 16px));padding:9px 11px;border-radius:10px;background:var(--pop);color:var(--fg);border:1px solid var(--ln);'
    'box-shadow:0 10px 30px rgba(0,0,0,.22),0 2px 6px rgba(0,0,0,.1);font-size:12px;line-height:1.4;text-align:left;font-variant-numeric:tabular-nums;pointer-events:none;overflow:auto;'
    'overflow-wrap:break-word;overscroll-behavior:contain}#tip.pin{pointer-events:auto;border-color:color-mix(in srgb,var(--sage) 55%,var(--ln))}#tip.one{padding:5px 9px}#tip>*+*{margin-top:7px}'
    '#tip>.tp-px+*{margin-top:3px}#tip p{margin:0}#tip .tp-pt{display:flex;flex-wrap:wrap;align-items:baseline;gap:1px 8px}#tip .tp-pt b{font-size:12.5px;font-weight:650}#tip.one .tp-pt b{font-weight:500}'
    '#tip .tp-pt span{color:var(--mt);font-size:11.5px}#tip .tp-ps{display:grid;grid-template-columns:repeat(auto-fit,minmax(84px,1fr));gap:5px}'
    '#tip .tp-ps>div{background:color-mix(in srgb,var(--fg) 6%,transparent);border-radius:7px;padding:4px 8px;min-width:0}#tip .tp-ps b{display:block;font-size:15px;font-weight:620;line-height:1.25;'
    'white-space:nowrap}#tip .tp-ps b small{font-size:11px;color:var(--mt);font-weight:500}#tip .tp-ps span{display:block;font-size:10.5px;color:var(--mt)}#tip .tp-ps em{display:block;font-style:normal;'
    'font-size:10px;line-height:1.3;color:var(--mt);white-space:pre-line}#tip .tp-pm,#tip .tp-ph,#tip .tp-pmo{color:var(--mt);font-size:11px}#tip .tp-ph{border-top:1px solid var(--ln);padding-top:5px}'
    '#tip .tp-px{font-size:11px;font-weight:600;color:var(--mt)}#tip .tp-pb{display:flex;gap:1px;height:6px;border-radius:3px;overflow:hidden;background:var(--sf2)}#tip .tp-pb i{display:block;'
    'min-width:2px}#tip table{width:100%;border-collapse:collapse;font-size:11.5px}#tip th{font-size:10.5px;font-weight:600;text-transform:none;letter-spacing:0;color:var(--mt);padding:0 4px 2px;'
    'border-bottom:1px solid var(--ln)}#tip td{padding:1px 4px;border:0;overflow-wrap:normal;white-space:nowrap}#tip td:first-child{white-space:normal;padding-left:0}#tip .n{text-align:right}'
    '#tip tr.tp-z td{opacity:.5}#tip tr.tp-tt td{font-weight:600;border-top:1px solid var(--ln)}#tip .tp-sw{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px}'
    '#tip ul{list-style:none;margin:0;padding:0;display:grid;gap:3px}#tip li{display:flex;gap:6px;align-items:baseline;min-width:0}#tip .tp-pl li:not(.tp-pc):not(.tp-pmo)::before{content:"";flex:none;'
    'width:4px;height:4px;border-radius:50%;background:var(--sage);transform:translateY(-2px)}#tip code{flex:1;min-width:0;font:11px/1.35 ui-monospace,Consolas,monospace;overflow-wrap:anywhere}'
    '#tip .tp-pk{flex:none;font-size:10px;font-weight:600;padding:0 5px;border-radius:4px;background:var(--sf2);color:var(--mt)}#tip .tp-pz{flex:none;margin-left:auto;font-weight:600;padding-left:6px}'
    '#tip .tp-pn i{flex:none;width:14px;height:14px;border-radius:50%;font:700 10px/14px sans-serif;text-align:center;font-style:normal;color:var(--pop);background:var(--watch)}'
    '#tip .tp-pn i.tp-in{background:var(--slate)}#tip dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:1px 10px;margin:0}#tip dt{color:var(--mt)}#tip dd{margin:0}'
    '.gs[tabindex]:focus-visible,.gc[tabindex]:focus-visible,.kst[tabindex]:focus-visible{outline:2px solid var(--sage);outline-offset:2px;border-radius:4px}.gs>.tp-kf{outline:2px solid var(--fg);'
    'outline-offset:-2px}#tip.wide{width:min(400px,calc(100vw - 16px))}.gs .tp-nf{font-size:0!important}body{margin:0;background:var(--bg);color:var(--fg);'
    'font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Inter",sans-serif;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}b{font-weight:600}.m,.sm{color:var(--mt)}'
    '.sm{font-size:11.5px;margin-top:2px}h3{font-size:11.5px;font-weight:600;color:var(--mt);text-transform:uppercase;letter-spacing:.06em;margin:12px 0 6px}header.top{position:sticky;top:0;z-index:5;'
    'display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;padding:6px 20px;background:color-mix(in srgb,var(--bg) 86%,transparent);backdrop-filter:blur(10px);border-bottom:1px solid var(--ln)}'
    '.brand{display:flex;align-items:center;gap:10px;font-weight:650;font-size:15px;letter-spacing:-.01em}.brand svg{width:26px;height:26px;flex:none}.brand small{color:var(--mt);font-weight:500;'
    'font-size:13px;padding-left:10px;border-left:1px solid var(--ln)}.meta{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;color:var(--mt);font-size:12.5px}.meta b{color:var(--fg)}.sp{flex:1}'
    'input[type=search]{font:inherit;font-size:12.5px;color:var(--fg);background:var(--sf);border:1px solid var(--ln);border-radius:8px;padding:6px 10px;width:clamp(150px,18vw,260px);outline:none}'
    '.tb{display:flex;gap:8px}input[type=search]:focus{border-color:var(--sage)}input[type=search],button{min-height:40px}button{min-width:40px;justify-content:center;font:inherit;font-size:12px;'
    'color:var(--mt);background:var(--sf);border:1px solid var(--ln);border-radius:8px;padding:6px 10px;cursor:pointer;display:inline-flex;align-items:center}button:hover{color:var(--fg)}'
    'button[aria-pressed=true]{color:var(--sage2)}.chip{display:inline-flex;align-items:center;gap:5px;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:600;letter-spacing:.03em;'
    'background:var(--sf2);color:var(--mt);white-space:nowrap}.chip::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;opacity:.85}.chip.ok,.s-act{color:var(--sage2);'
    'background:color-mix(in srgb,var(--sage) 17%,transparent)}.chip.warn,.s-oth,.lv.WATCH{color:color-mix(in srgb,var(--watch) 55%,var(--fg));background:color-mix(in srgb,var(--watch) 16%,transparent)}'
    '.chip.bad,.s-stuck,.lv.ACT{color:color-mix(in srgb,var(--act) 55%,var(--fg));background:color-mix(in srgb,var(--act) 15%,transparent)}.s-fin{color:color-mix(in srgb,var(--slate) 55%,var(--fg));'
    'background:color-mix(in srgb,var(--slate) 14%,transparent)}.wrap{max-width:1800px;margin:0 auto;padding:10px 20px 24px}.cg{display:flex;flex-wrap:wrap;gap:var(--cgap,8px);align-items:flex-start}'
    '.cg>*{flex:1 1 max(min(100%,var(--cmin,200px)),calc((100% - (var(--cmax,99) - 1) * var(--cgap,8px)) / var(--cmax,99)));min-width:0;box-sizing:border-box}details.sec{background:var(--sf);'
    'border:1px solid var(--ln);border-radius:10px;box-shadow:var(--sh);margin-top:10px}.st .k{font-size:11px;color:var(--mt);text-transform:uppercase;letter-spacing:.07em;font-weight:600}'
    '.spark{display:block;width:100%;height:22px;margin-top:4px}.spark .l{fill:none;stroke:currentColor;stroke-width:1.6;vector-effect:non-scaling-stroke;stroke-linejoin:round}.spark .a{fill:currentColor;'
    'opacity:.12}.sage{color:color-mix(in srgb,var(--sage) 55%,var(--fg))}.act{color:color-mix(in srgb,var(--act) 55%,var(--fg))}.watch{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}'
    '.slate{color:color-mix(in srgb,var(--slate) 55%,var(--fg))}.fbl>details>.bd,.sxb{max-height:clamp(150px,40dvh,480px);overflow-y:auto}.sxb{max-height:clamp(150px,30dvh,320px)}'
    '.fx table{table-layout:fixed;min-width:0}.fx th:last-child:nth-child(n+6){width:30%}tr.hl td{background:color-mix(in srgb,var(--sage) 12%,transparent)}.fx.sh th{width:auto!important}'
    '.sh .ago{white-space:nowrap}summary{list-style:none;cursor:pointer;display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;padding:6px 12px;min-height:36px;user-select:none}'
    'summary::-webkit-details-marker{display:none}summary h2{margin:0;font-size:12px;font-weight:650;text-transform:uppercase;letter-spacing:.07em}summary::after{content:"";margin-left:auto;width:7px;'
    'height:7px;border-right:1.5px solid var(--mt);border-bottom:1.5px solid var(--mt);transform:rotate(45deg);transition:transform .15s}details:not([open])>summary::after{transform:rotate(-45deg)}'
    '.cnt{font-size:11.5px;color:var(--mt);font-variant-numeric:tabular-nums}.asof{font-size:11px;color:var(--mt);white-space:nowrap;margin-left:8px}#lvs.ok::before{content:"";width:6px;height:6px;'
    'border-radius:50%;background:var(--sage)}.bd{padding:0 12px 10px}details.sub{border:1px solid var(--ln);border-radius:8px;margin-top:8px;align-self:start}details.sub>summary{min-height:30px;'
    'padding:4px 10px}summary :is(h3,h4){margin:0}details.st.sub{padding:0}details.st.sub>.bd{padding:0 10px 8px}details.none>summary{cursor:default}details.none>summary::after{display:none}'
    'summary:focus-visible{outline:2px solid var(--sage);outline-offset:-2px;border-radius:8px}.jl{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:12px}.jl a{color:var(--mt);'
    'text-decoration:none}.jl a:hover,.jl a:focus-visible{color:var(--fg)}.lv.FIX{color:color-mix(in srgb,var(--sage) 55%,var(--fg));background:color-mix(in srgb,var(--sage) 15%,transparent)}'
    'summary .chip.lv{margin-left:2px}.tw:not(.all) tr.more{display:none}:is(.sa,.ga){margin:6px 0 2px;font:inherit;font-size:12px;background:var(--sf2);color:var(--fg);border:1px solid var(--ln);'
    'border-radius:6px;padding:2px 10px;cursor:pointer}.bar.sb3{display:inline-flex;gap:1px}.bar.sb3 i{border-radius:0}.bar i.mt{background:var(--mt)}.tm{color:var(--mt)}.dots{display:flex;flex-wrap:wrap;'
    'gap:3px;margin-top:6px}.dots i{width:8px;height:8px;border-radius:50%;border:1px solid var(--mt)}.dots i.on{background:var(--slate);border-color:var(--slate)}'
    ':is(td[data-k=Key],td[data-k=Context],td[data-k=Dir],td[data-k=Command]){font-family:ui-monospace,Consolas,monospace;font-size:11.5px}.fmas{display:grid;'
    'grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:8px;align-content:start;align-items:start}.fmas>.flag{margin:0}.ftr{margin:0;border:1px solid var(--ln);border-radius:8px;'
    'padding:6px 8px 4px;background:var(--sf);display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:6px;min-width:0;align-self:start}.fmas:not(.msn)>.ftr{order:9}'
    '.ftr figcaption{grid-column:1/-1;display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 8px;font-size:11px;color:var(--mt);margin-bottom:4px}.ftr figcaption b{font-weight:600;'
    'color:var(--fg)}.lgs{white-space:nowrap}.ftr .lcp{height:100px}.fty{display:flex;flex-direction:column;justify-content:space-between;font-size:10.5px;color:var(--mt);text-align:right;'
    'font-variant-numeric:tabular-nums}.ftr .ax{grid-column:2;margin-top:2px}.fbl{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-start;margin-top:8px}.fbl>details.sub{margin-top:0;flex:1 1 260px;'
    'min-width:0}.fbl>details[open]{flex-basis:100%;order:1}.hold{list-style:none;margin:0;padding:0;display:grid;gap:4px}.hr{display:grid;grid-template-columns:minmax(90px,auto) auto minmax(0,1fr);'
    'gap:4px 10px;align-items:baseline;padding:4px 8px;font-size:12.5px;border-radius:6px;background:var(--sf2)}.hc{margin:6px 0 0;font-size:11.5px;color:var(--mt)}.hn{color:var(--mt);font-size:11.5px;'
    'white-space:nowrap}.hw{overflow-wrap:anywhere;color:var(--mt)}.ht a{color:inherit}code.cp{font:11px ui-monospace,Consolas,monospace;overflow-wrap:anywhere;cursor:copy;color:var(--fg)}'
    'code.cp.ok{color:var(--sage2)}@media(max-width:899px){.hr{grid-template-columns:minmax(0,auto) minmax(0,1fr)}.hr .hw{grid-column:1/-1}}.lgd{display:inline-block;width:14px;height:0;'
    'border-top:2px solid var(--c);vertical-align:middle;margin:0 3px 0 6px}.lgd.ds{border-top-style:dashed}.lgd.dd{border-top-style:dotted}.sh4{margin:6px 0 2px;font-size:12px;color:var(--mt)}'
    '.cmd>summary{cursor:pointer;overflow-wrap:anywhere;display:block;padding:0;min-height:0}.cmd>summary::after{content:none}.cmd>summary .cnt{white-space:nowrap}.cmdf{white-space:pre-wrap;'
    'overflow-wrap:anywhere;margin-top:4px;font-size:11.5px}.lc{display:flex;flex-wrap:wrap;gap:3px;margin-top:2px}.chip.ls{font-size:10.5px;padding:0 6px;background:var(--sf2);color:var(--mt)}'
    '.chip.k-build{color:color-mix(in srgb,var(--slate) 55%,var(--fg))}.chip.k-test{color:color-mix(in srgb,var(--plum) 55%,var(--fg))}.chip.k-kit{color:var(--mt)}.flag{border:1px solid var(--ln);'
    'border-left:3px solid var(--watch);border-radius:8px;padding:6px 10px}.flag.ACT{border-left-color:var(--act);background:color-mix(in srgb,var(--act) 5%,var(--sf))}.flag .h{display:flex;flex-wrap:wrap;'
    'gap:6px;align-items:center;font-size:12px;color:var(--mt)}.flag .w{margin:3px 0 2px;word-break:break-word}.flag .n{font-size:12.5px;color:var(--mt);word-break:break-word}.flag .n b{color:var(--sage2);'
    'margin-right:4px}.dot{opacity:.5}.info{list-style:none;margin:8px 0 0;padding:0;font-size:12.5px;color:var(--mt)}.info li{padding:2px 0 2px 14px;position:relative;word-break:break-word}'
    '.info li::before{content:"";position:absolute;left:2px;top:9px;width:5px;height:5px;border-radius:50%;background:var(--sage)}.empty{margin:0;padding:8px;text-align:center;color:var(--mt);'
    'border:1px dashed var(--ln);border-radius:8px;font-size:12.5px}.ax{display:flex;justify-content:space-between;gap:8px;font-size:11px;color:var(--mt);margin-top:4px}.tw{overflow-x:auto}'
    'table{width:100%;border-collapse:collapse;font-size:12.5px}th{text-align:left;font-weight:600;font-size:11px;color:var(--mt);text-transform:uppercase;letter-spacing:.06em;padding:4px 6px;'
    'border-bottom:1px solid var(--ln);overflow-wrap:break-word}td{padding:3px 6px;border-bottom:1px solid var(--ln);vertical-align:top;overflow-wrap:anywhere}tr:last-child td{border-bottom:0}'
    'tr.f:hover td{background:color-mix(in srgb,var(--sf2) 55%,transparent)}tr.gh th{background:var(--sf2);color:var(--fg);text-transform:none;letter-spacing:0;white-space:normal;font-size:12.5px;'
    'padding:4px 6px;border-radius:0}.gn0{font-weight:650}.gtg{all:unset;box-sizing:border-box;cursor:pointer;display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;width:100%}'
    '.gtg::before{content:"\\25B8";color:var(--mt);transition:transform .15s}tbody.grp:not(.cl) .gtg::before{transform:rotate(90deg)}.gtg:focus-visible{outline:2px solid var(--sage);outline-offset:2px;'
    'border-radius:4px}.gcn{font-size:11.5px;font-weight:500;color:var(--mt)}tbody.grp.cl>tr.f{display:none}.flq tbody.grp.cl>tr.f:not([hidden]){display:table-row}summary>.ga{margin:0 0 0 auto;'
    'min-height:28px}summary:has(>.ga)::after{margin-left:12px}html:not(.flq) table.ag:not(:has(tbody.grp:not(.cl)))>thead{display:none}.bar{display:inline-block;width:88px;height:6px;border-radius:3px;'
    'background:var(--sf2);overflow:hidden;vertical-align:middle;margin:0 6px 0 12px}.bar i{display:block;height:100%;border-radius:3px;background:var(--sage)}.bar i.watch{background:var(--watch)}'
    '.bar i.slate{background:var(--slate)}.bar i.act{background:var(--act)}.bar i.plum{background:var(--plum)}.bl{font-size:11.5px;color:var(--mt);font-weight:500}td .bar{margin-left:0;width:64px}'
    '.st{border:1px solid var(--ln);border-radius:8px;padding:6px 10px;min-width:0}.st .v{font-size:19px;font-weight:620;letter-spacing:-.01em;line-height:1.3}.st .v small{font-size:12px;color:var(--mt);'
    'font-weight:500}.st .w,.st .s{font-size:12px;color:var(--mt)}.st .s,.st .w,.st .v{overflow-wrap:anywhere}.st.warn{border-color:color-mix(in srgb,var(--watch) 50%,var(--ln))}'
    '.st.warn>.v,.dk.warn .v{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}.st.hot{border-color:color-mix(in srgb,var(--act) 50%,var(--ln))}'
    '.st.hot>.v,.dk.hot .v{color:color-mix(in srgb,var(--act) 55%,var(--fg))}.st.lo .v{font-size:16px}.dk .v{font-size:17px}.ci{border:1px solid var(--ln);border-radius:8px;padding:6px 10px;min-width:0}'
    '.ci .sm,.tn{overflow-wrap:anywhere}.ci .bar{display:block;width:100%;margin:4px 0 2px}.bl:empty{display:none}[hidden]{display:none!important}.spk{margin:4px 0 0}.spw{position:relative}'
    '.spk .spark{margin-top:0;height:40px}.ya{position:absolute;left:2px;font-size:10px;line-height:1;color:var(--mt);background:color-mix(in srgb,var(--sf) 70%,transparent);padding:0 2px;'
    'border-radius:2px}.ya.hi{top:0}.ya.lo{bottom:0}.nd{position:absolute;right:0;width:7px;height:7px;margin-bottom:-3.5px;border-radius:50%;background:currentColor}.spk figcaption,.mc{display:block;'
    'font-size:10.5px;line-height:1.3;color:var(--mt)}.spark .mk{stroke:var(--fg);stroke-width:1;stroke-dasharray:2 2;vector-effect:non-scaling-stroke}.mtr{display:flex;align-items:center;gap:8px;'
    'margin-top:3px}.mtr .mc{flex:none}.st .k small{text-transform:none;letter-spacing:0;font-weight:500}.mb{flex:1;position:relative;display:block;height:6px;border-radius:3px;background:var(--sf2)}'
    '.mb i{display:block;height:100%;border-radius:3px;background:var(--slate)}.mb i.act{background:var(--act)}.mb i.watch{background:var(--watch)}.mb .pk{position:absolute;top:-3px;width:2px;height:12px;'
    'margin-left:-1px;border-radius:1px;background:var(--fg)}.lt{display:flex;height:5px;margin-top:3px;border-radius:2px;overflow:hidden;background:var(--sf2)}.lt i{display:block}'
    '.lt .h0{background:var(--sage)}.lt .h1{background:var(--slate)}.lt .h2{background:var(--plum)}.lt .h3{background:var(--watch)}.lt .hx{background:none}.sbh{display:inline-flex;gap:1px;width:120px;'
    'height:8px;border-radius:4px;overflow:hidden;background:var(--sf2)}.sbh i.s-act{background:var(--sage)}.sbh i.s-oth{background:var(--watch)}.sbh i.s-stuck{background:var(--act)}'
    '.sbh i.s-fin{background:var(--slate)}.rch{display:flex;flex-wrap:wrap;gap:4px;margin:3px 0}.rch:empty{display:none}.rch .chip{white-space:normal;overflow-wrap:anywhere}.rh>*{color:var(--mt);'
    'font-size:10.5px}.dbr{margin:0}.dbr figcaption{font-size:10.5px;color:var(--mt)}.dbw,.dbx{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:3px;text-align:center}.dbw{height:46px;'
    'align-items:end;margin-top:4px}.dbc{display:flex;flex-direction:column;justify-content:flex-end;height:100%}.dbc i{min-height:1px;border-radius:2px 2px 0 0;background:var(--slate)}'
    '.dbc.on i{background:var(--act)}.dbc b{font-size:10px;line-height:12px}.dbc.z b{color:var(--mt);font-weight:500}.dbx{font-size:10px;color:var(--mt);border-top:1px solid var(--ln)}'
    '.dbx .x{color:var(--fg);font-weight:650}.fi{width:14px;height:14px;flex:none;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}'
    '@media(min-width:1340px){header.top{flex-wrap:nowrap;min-height:40px;padding:4px 16px}header.top :is(.brand,.meta,.jl,.tb){flex-wrap:nowrap;white-space:nowrap}}'
    '@media(min-width:1340px) and (max-width:1499px){.brand small{display:none}header.top input[type=search]{width:96px}}@media(pointer:fine){header.top :is(input,button){min-height:30px}'
    'header.top .ib{min-width:30px;padding:4px 7px}}header.top input[type=search]{width:120px;transition:width .15s}header.top input[type=search]:focus{width:220px}.sb{display:flex;height:10px;'
    'border-radius:5px;overflow:hidden;background:var(--sf2);margin:2px 0 4px}.sb i{display:block;min-width:2px}h4{font-size:11.5px;font-weight:600;color:var(--mt);margin:0 0 4px}'
    '.sy{max-height:clamp(200px,42dvh,440px);overflow:auto}.sy>.tw{overflow:visible}.sy th{position:sticky;top:0;z-index:1;background:var(--sf)}.sy td{white-space:nowrap}'
    '.sy td:first-child{white-space:normal}td{font-variant-numeric:tabular-nums}.ru{border:1px solid var(--ln);border-radius:8px;margin:0 0 4px}.ru>summary{display:flex;flex-wrap:wrap;align-items:center;'
    'gap:2px 10px;padding:4px 10px;min-height:32px;background:var(--sf2);border-radius:8px;font-size:12.5px;cursor:pointer}.ru[open]>summary{border-radius:8px 8px 0 0}.ru>summary .bar{margin:0}'
    '.ru>.sy,.ru>.tw{padding:0 4px 4px}.ru>.rh{display:flex;flex-wrap:wrap;align-items:center;gap:2px 10px;padding:4px 10px;min-height:32px;background:var(--sf2);border-radius:8px;font-size:12.5px}'
    '.ru>.rh .bar{margin:0;background:var(--sf)}.rk{font-size:12px;color:var(--sage2);margin-left:auto}.rfl{list-style:none;margin:6px 0 0;padding:0}.rfl>li{display:flex;flex-wrap:wrap;align-items:center;'
    'gap:2px 10px;padding:3px 6px;border-bottom:1px solid var(--ln);font-size:12.5px}.rfl .tm{color:var(--mt);font-variant-numeric:tabular-nums}.rpg h1{font-size:18px;margin:4px 0 8px}.ocb{font:inherit;'
    'color:inherit;background:none;border:1px solid transparent;border-radius:6px;padding:1px 5px;cursor:pointer}.ocb b{margin-left:4px}.ocb[aria-pressed=true]{border-color:var(--sage);'
    'background:var(--sf2)}'
    '[data-ocf=pass] #sec-runs [data-oc]:not([data-oc~=pass]),[data-ocf=empty] #sec-runs [data-oc]:not([data-oc~=empty]),[data-ocf=fail] #sec-runs [data-oc]:not([data-oc~=fail]),[data-ocf=stopped] #sec-runs [data-oc]:not([data-oc~=stopped]),[data-ocf=running] #sec-runs [data-oc]:not([data-oc~=running]),[data-ocf=stuck] #sec-runs [data-oc]:not([data-oc~=stuck]),[data-ocf=wait] #sec-runs [data-oc]:not([data-oc~=wait]){display:none}'
    '.ocl{display:none;margin:2px 0 8px}'
    '[data-ocf=empty] .ocl[data-ocl=empty],[data-ocf=fail] .ocl[data-ocl=fail],[data-ocf=stopped] .ocl[data-ocl=stopped],[data-ocf=running] .ocl[data-ocl=running],[data-ocf=stuck] .ocl[data-ocl=stuck],[data-ocf=wait] .ocl[data-ocl=wait]{display:block}'
    '.ug{display:grid;gap:8px;margin-top:8px;align-items:start;grid-template-columns:minmax(0,1fr)}.uc{padding:6px 10px;min-width:0}.ru>summary .bar{background:var(--sf)}'
    '@media(min-width:1100px){.ug{grid-template-columns:minmax(0,7fr) minmax(0,5fr)}.ur{grid-column:1/-1}}.lch{margin:4px 0 0}.lcp{position:relative}.lcp svg{position:absolute;inset:0;width:100%;'
    'height:100%;overflow:visible}.lcp ol{list-style:none;margin:0;padding:0;position:absolute;inset:0}svg .ar{stroke:none;fill:var(--c);opacity:.16}svg .ln{fill:none;stroke:var(--c);stroke-width:2;'
    'vector-effect:non-scaling-stroke;stroke-linejoin:round;stroke-linecap:round}.ln.dash{stroke-width:1.4;stroke-dasharray:5 3}.ln.dot{stroke-width:1.6;stroke-dasharray:1 3;opacity:1}'
    '.avg{stroke:var(--mt);stroke-width:1;stroke-dasharray:2 4;vector-effect:non-scaling-stroke}.t-sage{--c:var(--sage)}.t-slate{--c:var(--slate)}.t-act{--c:var(--act)}.t-watch{--c:var(--watch)}'
    '.t-plum{--c:var(--plum)}.lcp li{position:absolute;top:0;bottom:0;width:calc(100% / var(--n));transform:translateX(-50%);border-radius:6px}'
    '.lcp li:hover{background:color-mix(in srgb,var(--fg) 5%,transparent)}.dt{position:absolute;left:50%;width:7px;height:7px;margin:0 0 -3.5px -3.5px;border-radius:50%;background:var(--c);'
    'box-sizing:border-box}.dt.dash,.dt.dot{background:var(--sf);border:1.5px solid var(--c)}.lcp li.x .dt{width:11px;height:11px;margin:0 0 -5.5px -5.5px;'
    'box-shadow:0 0 0 3px color-mix(in srgb,var(--c) 28%,transparent)}.lcl{position:absolute;inset:0;pointer-events:none}.lcl b{position:absolute;transform:translate(-50%,-9px);display:flex;'
    'flex-direction:column;align-items:center;font-size:10.5px;font-weight:600;line-height:1.15;white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--fg)}.lcl b.x{color:var(--sage2)}'
    '.lcx{position:relative;height:16px;margin-top:3px;border-top:1px solid var(--ln);font-size:10.5px;color:var(--mt);font-variant-numeric:tabular-nums}.lcx span{position:absolute;top:2px;'
    'transform:translateX(-50%);white-space:nowrap}.lcx span.x{color:var(--fg);font-weight:650}.lk{font-style:normal;font-size:11px}.lk::before{content:"";display:inline-block;width:16px;height:0;'
    'border-top:2px solid var(--c);margin-right:5px;vertical-align:3px}.lk.dash::before{border-top-style:dashed}.lk.avg::before{border-top:1px dotted var(--mt)}.lcl b i{font-style:normal}'
    '.lcl b span:not(:first-child){font-size:10px;font-weight:500;color:var(--mt)}.lgb{display:flex;flex-wrap:wrap;gap:2px 6px;margin-top:4px}button.lgt{min-height:26px;min-width:0;padding:1px 6px;'
    'border-color:transparent;background:none}button.lgt[aria-pressed=false]{opacity:.45}button.lgt[aria-pressed=false] .lk{text-decoration:line-through}'
    '.lgw.h0 .s0,.lgw.h1 .s1,.lgw.h2 .s2,.lgw.h3 .s3,.lgw.h4 .s4{display:none}.lcp li{cursor:pointer}.lcp li[aria-pressed=true]{background:color-mix(in srgb,var(--sage) 18%,transparent)}'
    '.lcp li:focus-visible{outline:2px solid var(--sage);outline-offset:-2px}.fo{display:none!important}.ftl:not([data-fsel]){display:none}.fclr{margin:4px 0;font-size:12px;color:var(--mt)}'
    '.fclr b{color:var(--fg)}.fclr button{min-height:26px;padding:1px 8px;margin-left:6px}.ob-sage{background:color-mix(in srgb,var(--sage) 55%,var(--sf))}'
    '.ob-slate{background:color-mix(in srgb,var(--slate) 50%,var(--sf))}.ob-watch{background:color-mix(in srgb,var(--watch) 55%,var(--sf))}.ob-plum{background:color-mix(in srgb,var(--plum) 50%,var(--sf))}'
    '.ob-act{background:color-mix(in srgb,var(--act) 55%,var(--sf))}.ob-pale{background:color-mix(in srgb,var(--sage) 22%,var(--sf))}.ob-none{background:var(--sf2);box-shadow:inset 0 0 0 1px var(--ln)}'
    '.chip[class*=ob-]{color:var(--fg)}.otl{list-style:none;margin:4px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:3px 12px;font-size:12px}.otl li{display:flex;'
    'flex-wrap:wrap;gap:2px 8px;align-items:center}.tck{display:flex;flex:1 1 100%;flex-wrap:wrap;align-items:center;gap:2px 6px}.tck .bar{margin:0}.ftl{margin-top:8px}'
    '.xl{color:color-mix(in srgb,var(--slate) 60%,var(--fg));font-size:12px;text-decoration:none;overflow-wrap:anywhere}a.xl:hover{text-decoration:underline}.lks{display:inline-flex;flex-wrap:wrap;'
    'gap:2px 8px}.rpl{font-size:12.5px;margin:6px 0}.spt{width:100%;border-collapse:collapse;font-size:12.5px}.spt col.c0{width:22%}.spt col.cm{width:16%}.spt col.cs{width:110px}'
    'table.spt th{font-size:11px;font-weight:600;color:var(--mt);text-align:right;padding:3px 8px;border-bottom:1px solid var(--ln)}table.spt td{padding:3px 8px;text-align:right;'
    'font-variant-numeric:tabular-nums;border-top:1px solid var(--ln)}.spt tr :is(th,td):is(:first-child,:nth-child(4),:last-child){text-align:left}.spt tr :is(th,td):first-child{overflow-wrap:anywhere}'
    '.spt .bar{margin:0;width:56px}.sb.mix{margin:0;height:10px}.sb.mix i{background:var(--c);min-width:3px}.ocl i[class^=t-]{background:var(--c)}.spt tr.spr td:first-child{font-weight:600}'
    '.spt tr.sty td{border-top:0;color:var(--mt);font-size:12px}.spt tr.sty td:first-child{padding-left:22px}.spt tbody:not(.op) tr.sty{display:none}.spx{all:unset;cursor:pointer}'
    '.spx::before{content:"\\25B8  ";color:var(--mt)}.spx[aria-expanded=true]::before{content:"\\25BE  "}.spx:focus-visible{outline:2px solid var(--sage)}'
    '@media(max-width:640px){.spt :is(th,td):is(:nth-child(4),:nth-child(6)){display:none}}.rfl .gn0{overflow-wrap:anywhere;min-width:0}.mcol{display:grid;gap:var(--cgap,8px);min-width:0}'
    '.cg.mach{align-items:stretch}.mach>.st{display:flex;flex-direction:column}.mach>.st>:last-child{margin-top:auto}.gl{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:8px 20px;'
    'align-items:start}@media(max-width:900px){.gl{grid-template-columns:minmax(0,1fr)}}.gp{display:grid;gap:4px;margin-top:6px;min-width:0}.gp .s{overflow-wrap:anywhere}.gks{display:grid;'
    'grid-template-columns:max-content minmax(120px,1fr) repeat(6,max-content);gap:5px 12px;align-items:center;margin-top:6px;font-size:11.5px}.gk{display:contents}.gn{font-weight:600;white-space:nowrap}'
    '.gc{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.gc.z,.iv.z{color:color-mix(in srgb,var(--mt) 70%,var(--bg))}.iv.z .ic{color:inherit}.gk:not(.gh)>.gc .ic{display:none}'
    '.gc.nw,.gk:not(.gh)>.gc:nth-child(3):not(.z){color:var(--sage2);font-weight:650}.gk:not(.gh)>.gc:nth-child(4):not(.z){color:color-mix(in srgb,var(--watch) 55%,var(--fg));font-weight:650}'
    '.gh>*{color:var(--mt);font-size:10.5px;font-weight:600}.gh>.gc{display:inline-flex;justify-content:flex-end;align-items:center;gap:2px}.ic{width:13px;height:13px;flex:none;vertical-align:-2px;'
    'fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;color:var(--mt)}.ic.i-run{color:var(--sage2)}.ic.i-queue{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}'
    '.ic.i-stuck{color:color-mix(in srgb,var(--act) 55%,var(--fg))}.iv{display:inline-flex;align-items:center;gap:3px;white-space:nowrap;margin-right:10px}.st .v .ic{width:15px;height:15px}'
    '.cnt .iv{margin-right:6px}.tn .iv{float:right;margin:0 0 0 8px;font-size:12px;color:var(--mt)}:is(.msn,.msm){display:grid!important;grid-template-columns:repeat(var(--mc),minmax(0,1fr));'
    'align-items:start}.msn{grid-auto-rows:1px;row-gap:0!important}:is(.msn,.msm)>*{align-self:start!important;margin:0}.msn>.msl{align-self:stretch!important;display:flex;flex-direction:column}'
    '.msl>:last-child{margin-top:auto}.msl>:is(.spk,.dbr,.lcf):last-child{flex:1 1 auto;display:flex;flex-direction:column;max-height:170px}.msl>.lcf:last-child>.lcp{flex:1;height:auto!important;'
    'min-height:40px}.msl>.spk:last-child>.spw{flex:1;min-height:40px}.msl>.spk:last-child .spark{position:absolute;inset:0;width:100%;height:100%}.msl>.dbr:last-child>.dbw{flex:1;height:auto;'
    'min-height:46px}details.lx>summary{display:inline;padding:0;min-height:0;cursor:pointer}details.lx>summary::after{content:" · full text";border:0;width:auto;height:auto;transform:none;margin:0;'
    'color:var(--sage2);font-size:11px}details.lx[open]>summary::after{content:" · less"}.lf{margin-top:3px;padding:4px 6px;border-radius:6px;background:var(--sf2);overflow-wrap:anywhere}.hm{display:grid;'
    'grid-template-columns:repeat(24,minmax(0,1fr));gap:2px;height:16px}.hm i{border-radius:2px;font-style:normal;font-weight:600;font-size:10px;line-height:16px;text-align:center;'
    'font-variant-numeric:tabular-nums;letter-spacing:-.03em;color:var(--fg);overflow:hidden;white-space:nowrap;background:color-mix(in srgb,var(--slate) var(--a),var(--sf2));cursor:default}'
    '.hm i.nw{box-shadow:inset 0 0 0 1.5px var(--sage2)}.hm i:hover{box-shadow:inset 0 0 0 1.5px var(--fg)}.hrs{display:grid;grid-template-columns:repeat(24,minmax(0,1fr));gap:2px}.hrs b{font-weight:500;'
    'white-space:nowrap}.hrs b.nw{text-align:right;color:var(--sage2)}.hk{font-size:10.5px;color:var(--mt);margin-top:4px}@media(max-width:699px){.gks{grid-template-columns:minmax(0,1fr)}.gk{display:grid;'
    'grid-template-columns:repeat(6,minmax(0,1fr));gap:2px 6px}.gk>.gn,.gk>.gs,.gk>.gs0{grid-column:1/-1}.gh>.gn,.gh>.gc{display:none}.gk:not(.gh)>.gc .ic{display:inline-block;margin-right:2px}}'
    '.uc .sy{max-height:clamp(200px,36dvh,360px)}.uc .tw>table:not(.ag){min-width:0}.uc :is(th,td){padding:3px 4px}.uc td{overflow-wrap:normal}.us td:first-child{overflow-wrap:anywhere}'
    ':is(.uc,.us) .sy td,.us td{white-space:normal}.sty td:first-child{overflow-wrap:anywhere}'
    '@media(min-width:641px){.sty :is(th,td):not(:first-child),.us :is(th,td):nth-child(n+2):nth-child(-n+4),.rst :is(th,td):nth-child(n+4):nth-child(-n+6){text-align:right}}'
    '.tw>table:not(.ag){min-width:520px}@media(max-width:640px){.ag .tm{display:none}.ag .ago{white-space:nowrap}.wrap{padding:8px}header.top{padding:6px 10px;position:static}.hs{display:none}'
    '.tb{width:100%}input[type=search]{flex:1;width:auto}.tw>table:not(.ag){min-width:0}.tw>table:not(.ag) tr:first-child:has(th){display:none}'
    '.tw>table:not(.ag),.tw>table:not(.ag) :is(tbody,tr,td){display:block;width:auto}.tw>table:not(.ag) tr{border-bottom:1px solid var(--ln);padding:4px 0}.tw>table:not(.ag) tr{display:flex;flex-wrap:wrap}'
    '.tw>table:not(.ag) td{border:0;padding:1px 8px;display:block;flex:1 1 40%;min-width:0;text-align:left!important}.tw>table:not(.ag) td::before{content:attr(data-k);display:block;color:var(--mt);'
    'font-size:10.5px;text-transform:uppercase;letter-spacing:.06em}.tw .lo{display:none!important}.tw>table.tun td:empty{display:none}}'
)

# page JS (Format-KitSuperviseHtml $js): age chip, folds, filter, masonry, uiChecks, settings tiles
PAGE_JS = (
    "(function(){var d=document,L=localStorage,S=sessionStorage,r=d.documentElement,a=d.getElementById('age'),t=new Date(a.dataset.at),n=+a.dataset.next||15,nx=d.getElementById('nx'),same=S.getItem('kc-at')==a.dataset.at;"
    "S.setItem('kc-at',a.dataset.at);function ag(m){return m<1?'now':m<60?m+' min':m<1440?Math.floor(m/60)+' h '+m%60+' min':Math.floor(m/1440)+' d'}"
    'function u(){var w=Date.now(),t=new Date(a.dataset.at),n=+a.dataset.next||15,m=Math.round((w-t)/6e4),o=Math.round((t-w)/6e4+(+nx.dataset.dn||n));'
    "a.textContent='updated '+(m<1?'just now':m<60?m+' min ago':m<2880?Math.round(m/60)+' h ago':Math.round(m/1440)+' d ago');a.className='chip '+(m>4*n?'bad':m>2*n?'warn':'ok');"
    "nx.title='Next sweep '+nx.dataset.due+' ('+(o>0?'in '+ag(o):(same?'waiting for it':'due now')+(o<0?', overdue '+ag(-o):''))+')'+nx.dataset.tail;"
    "nx.textContent='next '+nx.dataset.due+(o<0?' (overdue)':'');d.querySelectorAll('.ago').forEach(function(e){e.textContent=ag(Math.max(0,Math.round((w-new Date(e.dataset.t))/6e4)))})}window.kcU=u;u();"
    "setInterval(u,1e4);d.getElementById('tt').onclick=function(){var k=r.dataset.theme?r.dataset.theme=='dark':matchMedia('(prefers-color-scheme: dark)').matches;r.dataset.theme=k?'light':'dark';"
    "L.setItem('kc-theme',r.dataset.theme)};var ar=d.getElementById('ar'),on=L.getItem('kc-ar')!=='0';window.kcAr=function(){return on};window.kcKeep=function(){var p={};"
    "d.querySelectorAll('details.sec').forEach(function(s){s.querySelectorAll(SC).forEach(function(e,i){if(e.scrollTop||e.scrollLeft)p[s.id+i]=[e.scrollTop,e.scrollLeft]})});"
    "S.setItem('kc-sp',JSON.stringify(p));S.setItem('kc-y',scrollY)};function sa(){ar.setAttribute('aria-pressed',on);ar.title=on?'Auto-refresh on each new sweep':'Auto-refresh off';"
    "ar.setAttribute('aria-label',ar.title)}ar.onclick=function(){on=!on;L.setItem('kc-ar',on?'1':'0');sa()};sa();function jp(k,f){try{return JSON.parse(L.getItem(k))||f}catch(e){return f}}"
    "var op=jp('kc-open',{});"
    "d.querySelectorAll('details.sec').forEach(function(s){if(s.classList.contains('none')){s.querySelector(':scope>summary').addEventListener('click',function(x){x.preventDefault()});return}"
    "if(s.id in op)s.open=op[s.id];s.querySelector(':scope>summary').addEventListener('click',function(){setTimeout(function(){delete s.dataset.fo;var o=jp('kc-open',{});o[s.id]=s.open;"
    "try{L.setItem('kc-open',JSON.stringify(o))}catch(e){}})})});function xs(o){var m=jp('kc-open',{});d.querySelectorAll('details.sec:not(.none)').forEach(function(s){s.open=o;m[s.id]=o});"
    "try{L.setItem('kc-open',JSON.stringify(m))}catch(e){}}[['xa',true],['xc',false]].forEach(function(b){var e=d.getElementById(b[0]);if(e)e.onclick=function(){xs(b[1])}});"
    "var q=d.getElementById('q'),nm=d.getElementById('nm'),AL=jp('kc-all',[]);function tk(t){var s=t.closest('details'),h=s&&s.querySelector(':scope>summary>:first-child'),r=t.querySelector('tr');"
    "return(h?h.textContent:'')+':'+(r?r.textContent:'')}function sa0(){d.querySelectorAll('.tw').forEach(function(t){var b=t.querySelector(':scope>.sa');if(!b)return;"
    "var on=!!q.value||AL.indexOf(tk(t))>=0;t.classList.toggle('all',on);b.textContent=on?'Show fewer':'Show all ('+b.dataset.n+')'})}d.addEventListener('click',function(x){var b=x.target.closest('.sa');"
    "if(!b)return;var k=tk(b.parentNode),i=AL.indexOf(k);if(i>=0)AL.splice(i,1);else AL.push(k);L.setItem('kc-all',JSON.stringify(AL));sa0();ca()});"
    "d.querySelectorAll('.jl a').forEach(function(a){a.addEventListener('click',function(){for(var s=d.querySelector(a.getAttribute('href'));s;"
    "s=s.parentElement&&s.parentElement.closest('details'))s.open=true})});function tx(x){var s=x.textContent;x.querySelectorAll('svg title').forEach(function(t){s=s.replace(t.textContent,'')});"
    "return s.toLowerCase()}function fl(){var v=q.value.toLowerCase();S.setItem('kc-q',q.value);d.documentElement.classList.toggle('flq',!!v);"
    "d.querySelectorAll('.f').forEach(function(x){x.hidden=!!v&&tx(x).indexOf(v)<0});d.querySelectorAll('tbody.grp').forEach(function(g){g.hidden=!g.querySelector('tr.f:not([hidden])')});"
    "d.querySelectorAll('details.lx').forEach(function(x){if(v&&tx(x).indexOf(v)>=0){if(!x.open){x.open=true;x.dataset.fo=1}}else if(!v&&x.dataset.fo){x.open=false;delete x.dataset.fo}});"
    "d.querySelectorAll('details.sec').forEach(function(s){if(v){if(!s.open&&s.querySelector('.f:not([hidden])')){s.open=true;s.dataset.fo=1}}else if(s.dataset.fo){s.open=false;delete s.dataset.fo}});"
    "nm.hidden=!v||!!d.querySelector('.f:not([hidden])');sa0()}q.oninput=fl;sa0();q.value=S.getItem('kc-q')||'';if(q.value)fl();"
    "d.addEventListener('keydown',function(x){if(x.key=='/'&&d.activeElement!=q){x.preventDefault();q.focus()}});var SC='.bd,.info,.tw,.sy,.sxb';"
    "function cu(e){var v=e.scrollHeight>e.clientHeight+1,h=e.scrollWidth>e.clientWidth+1,c=e.classList,o=v||h;c.toggle('sc',o);if(o)e.tabIndex=0;else e.removeAttribute('tabindex');"
    "c.toggle('u',v&&e.scrollTop>1);c.toggle('d',v&&e.scrollTop+e.clientHeight<e.scrollHeight-1);c.toggle('l',h&&e.scrollLeft>1);c.toggle('r',h&&e.scrollLeft+e.clientWidth<e.scrollWidth-1)}"
    "function ca(){d.querySelectorAll(SC).forEach(cu)}ca();addEventListener('resize',ca);d.addEventListener('toggle',ca,true);q.addEventListener('input',ca);"
    "function pk(g,it,n,gp){g.style.setProperty('--mc',n);g.classList.add('msm');var hs=it.map(function(c){return c.getBoundingClientRect().height}),tp=[],pl=[],i;g.classList.remove('msm');for(i=0;i<n;"
    "i++)tp.push(0);it.forEach(function(c,j){var h=Math.ceil(hs[j]+gp),k=c.hasAttribute('data-end')&&!tp[n-1]?n-1:tp.indexOf(Math.min.apply(0,tp));pl.push([k,tp[k],h]);tp[k]+=h});"
    "var L=it.length,hh=hs.map(function(x){return Math.ceil(x+gp)}),nz=Math.pow(n,L);if(nz<=20000&&!it.some(function(c){return c.hasAttribute('data-end')}"
    ')){var bm=Math.max.apply(0,tp),ba=null,a=[],t2=[],z,y;for(z=1;z<nz;z++){y=z;for(i=0;i<L;i++){a[i]=y%n;y=Math.floor(y/n)}for(i=0;i<n;i++)t2[i]=0;for(i=0;i<L;i++)t2[a[i]]+=hh[i];'
    'var m2=Math.max.apply(0,t2);if(m2<bm-1&&Math.min.apply(0,t2)>0){bm=m2;ba=a.slice()}}if(ba){for(i=0;i<n;i++)tp[i]=0;pl=[];for(i=0;i<L;i++){pl.push([ba[i],tp[ba[i]],hh[i]]);tp[ba[i]]+=hh[i]}}}'
    'var mh=Math.max.apply(0,tp),em=0;tp.forEach(function(t){em+=(mh-t)*(g.clientWidth-(n-1)*gp)/n});return{n:n,pl:pl,tp:tp,mh:mh,em:em}}'
    "function ms(){[].slice.call(d.querySelectorAll('[data-mas]')).reverse().forEach(function(g){var it=[].filter.call(g.children,function(c){return!c.hidden});g.classList.remove('msn','msm');"
    "it.forEach(function(c){c.style.gridColumn=c.style.gridRow=c.style.marginBottom='';c.classList.remove('msl');c.removeAttribute('data-short')});if(!g.clientWidth||it.length<2)return;"
    "var cs=getComputedStyle(g),gp=parseFloat(cs.columnGap)||8,st=g.getAttribute('style')||'',mn=parseFloat((st.match(/--cmin:\\s*([\\d.]+)/)||[])[1])||200,mx=parseInt((st.match(/--cmax:\\s*(\\d+)/)||[])[1])||99,n=Math.max(1,Math.min(mx,it.length,Math.floor((g.clientWidth+gp)/(mn+gp))));"
    "if(n<2)return;var fill=g.hasAttribute('data-fill'),b=pk(g,it,n,gp);if(fill)for(var m=n-1;m>=Math.max(2,n-2);m--){var r=pk(g,it,m,gp);if(r.em<b.em*0.8)b=r}g.style.setProperty('--mc',b.n);"
    "g.classList.add('msn');var la={};it.forEach(function(c,j){var p=b.pl[j];c.style.gridColumn=p[0]+1;c.style.gridRow=(p[1]+1)+' / span '+p[2];(la[p[0]]=la[p[0]]||[]).push(j)});"
    "if(fill)Object.keys(la).forEach(function(k){var js=la[k],ex=b.mh-b.tp[k],t=js[js.length-1],sh=0;js.forEach(function(j){var l=it[j].lastElementChild;if(l&&l.matches('.spk,.dbr,.lcf'))t=j});"
    "var lg=it[t].lastElementChild,e0=ex;ex=lg&&lg.matches('.spk,.dbr,.lcf')?Math.max(0,Math.min(ex,Math.floor(160-lg.getBoundingClientRect().height))):0;"
    "if(ex<e0)it[js[js.length-1]].setAttribute('data-short','');js.forEach(function(j){var c=it[j],p=b.pl[j];if(j==t&&ex>0){c.style.gridRow=(p[1]+1)+' / span '+(p[2]+ex);c.style.marginBottom=gp+'px';"
    "c.classList.add('msl');sh=ex}else if(sh)c.style.gridRow=(p[1]+1+sh)+' / span '+p[2]})})})}ms();ms();addEventListener('resize',ms);d.addEventListener('toggle',ms,true);q.addEventListener('input',ms);"
    "window.uiChecks=function(){var o=[],h=d.querySelector('header.top');"
    "if(innerWidth>=1340&&h.offsetHeight>48)o.push({el:'header.top',why:'header '+h.offsetHeight+' px tall: one row at desktop width',text:''});"
    "d.querySelectorAll('.bar,.mb,.sb,.lt,.sbh,svg.spark').forEach(function(b){var n=b.nextElementSibling;"
    "if(b.getClientRects().length&&!(b.getAttribute('aria-label')||b.getAttribute('title')||n&&n.textContent.trim()))o.push({el:b.getAttribute('class'),why:'a bar without a text label',text:''})});"
    "if(innerWidth>=1100)d.querySelectorAll('[data-row]').forEach(function(w){var hs=[].map.call(w.children,function(c){return c.getBoundingClientRect().height}).filter(function(h){return h>0}"
    "),g=hs.length>1?Math.max.apply(0,hs)-Math.min.apply(0,hs):0;if(g>48)o.push({el:w.className,why:'sibling heights differ by '+Math.round(g)+' px (max 48)',text:''})});"
    "d.querySelectorAll('[data-mas]').forEach(function(g){var it=[].filter.call(g.children,function(c){return c.getClientRects().length}).map(function(c){var r=c.getBoundingClientRect();"
    'return{l:Math.round(r.left),t:r.top,b:r.bottom}}),ls=[],g0=g.getBoundingClientRect().top;it.forEach(function(x){if(ls.indexOf(x.l)<0)ls.push(x.l)});if(ls.length<2)return;'
    'it.forEach(function(x){ls.forEach(function(l){if(l==x.l)return;var bt=g0;it.forEach(function(y){if(y.l==l&&y.t<x.t-1)bt=Math.max(bt,y.b)});'
    "if(x.t-bt>48)o.push({el:g.className,why:'a card starts '+Math.round(x.t-bt)+' px below free space in another column (max 48): pack the grid',text:''})})})});"
    "d.querySelectorAll('[data-fill].msn').forEach(function(g){var bt={},sk={};[].forEach.call(g.children,function(c){if(!c.getClientRects().length)return;"
    "var r=c.getBoundingClientRect(),l=Math.round(r.left);bt[l]=Math.max(bt[l]||0,r.bottom);if(c.hasAttribute('data-short'))sk[l]=1});var v=Object.keys(bt).filter(function(k){return!sk[k]}"
    ').map(function(k){return bt[k]}),df=v.length>1?Math.round(Math.max.apply(0,v)-Math.min.apply(0,v)):0;'
    "if(df>48)o.push({el:g.className,why:'tile columns end '+df+' px apart (max 48): the last tile of each column stretches',text:''})});"
    "d.querySelectorAll('.msl').forEach(function(c){var l=c.lastElementChild,p=l&&l.previousElementSibling;while(p&&!p.getClientRects().length)p=p.previousElementSibling;"
    'if(!p||!c.getClientRects().length)return;var lr=l.getBoundingClientRect(),gp=Math.round(lr.top-p.getBoundingClientRect().bottom);'
    "if(gp>48||lr.height>175)o.push({el:c.className,why:'a stretched tile: '+(gp>48?gp+' px empty above its graph (max 48)':'graph '+Math.round(lr.height)+' px tall (max 175)'),text:(c.firstElementChild||c).textContent.slice(0,40)}"
    ")});d.querySelectorAll('.ug,[data-mas].msn:not([data-fill])').forEach(function(g){var bt={};[].forEach.call(g.children,function(c){if(!c.getClientRects().length)return;"
    'var r=c.getBoundingClientRect(),l=Math.round(r.left);bt[l]=Math.max(bt[l]||0,r.bottom)});var v=Object.keys(bt).map(function(k){return bt[k]}'
    "),df=v.length>1?Math.round(Math.max.apply(0,v)-Math.min.apply(0,v)):0;if(df>80)o.push({el:g.className,why:'two-column section: columns end '+df+' px apart (max 80)',text:''})});"
    "d.querySelectorAll('details.sub,details.sub>.bd,.st').forEach(function(c){if(!c.getClientRects().length||c.classList.contains('msl'))return;var p=null;"
    "[].forEach.call(c.children,function(x){if(!x.getClientRects().length||getComputedStyle(x).position=='absolute')return;var r=x.getBoundingClientRect();"
    "if(p&&r.top-p.bottom>32&&r.left<p.right&&r.right>p.left)o.push({el:c.className,why:'an empty band of '+Math.round(r.top-p.bottom)+' px inside a card (max 32)',text:(x.textContent||'').slice(0,40)});"
    "p=r})});d.querySelectorAll('details.top').forEach(function(s){var c=s.querySelector(':scope>summary>.cnt'),b=s.querySelector(':scope>.bd');if(!c||!b)return;"
    '(c.textContent.match(/[$]?\\d[\\d.,]*(%|[kMB]\\b|\\s?GB\\b)|[$]\\d[\\d.,]*/g)||[]).forEach(function(v){var t=b.textContent,i=t.indexOf(v),hit=false;for(;i>=0&&!hit;'
    'i=t.indexOf(v,i+1))hit=!/[\\d.]/.test(t.charAt(i-1))&&!/[\\d.]/.test(t.charAt(i+v.length));'
    "if(hit)o.push({el:s.id,why:'headline value '+v+' in the band header and again inside it',text:c.textContent.trim()})})});return o};"
    "d.addEventListener('click',function(x){var c=x.target.closest('code.cp');if(!c)return;x.preventDefault();try{navigator.clipboard.writeText(c.dataset.cp||c.textContent).then(function(){c.classList.add('ok');"
    'setTimeout(function(){c.classList.remove(\'ok\')},1200)})}catch(e){}},true);var oc0=S.getItem(\'kc-oc\');if(oc0&&d.querySelector(\'.ocb[data-oc="\'+oc0+\'"]\')){r.dataset.ocf=oc0;'
    "d.querySelectorAll('.ocb').forEach(function(o){o.setAttribute('aria-pressed',o.dataset.oc==oc0)})}d.addEventListener('click',function(x){var b=x.target.closest('.ocb');if(!b)return;"
    "var k=b.dataset.oc,on=r.dataset.ocf!=k;if(on)r.dataset.ocf=k;else delete r.dataset.ocf;try{if(on)S.setItem('kc-oc',k);else S.removeItem('kc-oc')}catch(e){}"
    "d.querySelectorAll('.ocb').forEach(function(o){o.setAttribute('aria-pressed',on&&o.dataset.oc==k)});if(on){var l=d.querySelector('.ocl[data-ocl='+k+']');if(l)l.scrollIntoView({block:'nearest'})}ms();"
    "ca()});d.addEventListener('scroll',function(x){var e=x.target;if(e.matches&&e.matches(SC))cu(e)},true);function fca(){d.querySelectorAll('[data-fsel]').forEach(function(g){delete g.dataset.fsel;"
    "g.querySelectorAll('.fo').forEach(function(r){r.classList.remove('fo')});g.querySelectorAll('.fclr').forEach(function(c){c.hidden=true})});"
    "d.querySelectorAll('[data-ft]').forEach(function(e){e.setAttribute('aria-pressed',false)});ms();ca()}"
    "function fsel(src){var fv=src.dataset.fv,gs=d.querySelectorAll(src.dataset.ft),on=src.getAttribute('aria-pressed')!='true';fca();if(!on)return;gs.forEach(function(g){g.dataset.fsel=fv;"
    "g.querySelectorAll('[data-fk]').forEach(function(r){r.classList.toggle('fo',(' '+r.dataset.fk+' ').indexOf(' '+fv+' ')<0)});g.querySelectorAll('.fclr').forEach(function(c){c.hidden=false;"
    "c.querySelector('b').textContent=src.dataset.fl||fv});for(var p=g.closest('details');p;p=p.parentElement&&p.parentElement.closest('details'))p.open=true});src.setAttribute('aria-pressed',true);ms();"
    "ca()}d.addEventListener('click',function(x){if(x.target.closest('.fclr button')){fca();return}var b=x.target.closest('.lgt');if(b){var k=b.dataset.s,h=b.closest('.lgw').classList.toggle('h'+k);"
    "b.setAttribute('aria-pressed',!h);return}var s=x.target.closest('[data-ft]');if(s&&!x.target.closest('a'))fsel(s)});d.addEventListener('keydown',function(x){if(x.key=='Escape'){fca();return}"
    "var s=x.target.closest&&x.target.closest('[data-ft]');if(s&&(x.key=='Enter'||x.key==' ')){x.preventDefault();fsel(s)}});(function(){var g=d.querySelector('.tgs'),bx=d.getElementById('tgq');"
    "if(!g)return;var ts=jp('kc-tg',{}),fs={};function sv(){try{L.setItem('kc-tg',JSON.stringify(ts))}catch(e){}}function fon(){for(var k in fs)if(fs[k].length)return true;return false}"
    "function fok(r){for(var k in fs){if(!fs[k].length)continue;var t=' '+(r.dataset.f||'')+' ';if(!fs[k].some(function(v){return t.indexOf(' '+k+':'+v+' ')>=0}))return false}return true}"
    "function ap(){var lq=!!bx.value||fon();g.classList.toggle('ch',!!ts.ch);g.classList.toggle('all',!!ts.all||lq);g.querySelectorAll('.tgb').forEach(function(b){var on=!ts.all&&!lq&&b.id==ts.op;"
    "b.setAttribute('aria-expanded',on);d.getElementById(b.getAttribute('aria-controls')).classList.toggle('on',on)});d.querySelectorAll('[data-tga]').forEach(function(b){var k=b.dataset.tga;"
    "if(k!='none')b.setAttribute('aria-pressed',!!ts[k])});ca()}function sq(){var v=bx.value.toLowerCase();S.setItem('kc-tgq',bx.value);g.querySelectorAll('.tgp').forEach(function(p){var n=0;"
    "p.querySelectorAll('tbody tr[data-k]').forEach(function(r){var o=(!!v&&(r.dataset.k+' '+r.cells[0].dataset.s+' '+r.textContent).toLowerCase().indexOf(v)<0)||!fok(r);r.classList.toggle('sx',o);if(!o)n++});p.classList.toggle('sx',!n)});ap()}"
    "d.addEventListener('click',function(x){var a=x.target.closest('[data-tga]');if(a){var k=a.dataset.tga;if(k=='none'){ts.all=false;ts.op=''}else ts[k]=!ts[k];sv();ap();return}"
    "var cx=x.target.closest('[data-sfx]');if(cx){fs={};d.querySelectorAll('[data-sf]').forEach(function(b){b.setAttribute('aria-pressed',false)});cx.hidden=true;sq();return}"
    "var sf=x.target.closest('[data-sf]');if(sf){var q=sf.dataset.sf,i=q.indexOf(':'),fk=q.slice(0,i),fv=q.slice(i+1),l=fs[fk]=fs[fk]||[],j=l.indexOf(fv);if(j<0)l.push(fv);else l.splice(j,1);"
    "sf.setAttribute('aria-pressed',j<0);var cb=d.querySelector('[data-sfx]');if(cb)cb.hidden=!fon();sq();return}if(!g.contains(x.target))return;var b=x.target.closest('.tgb');"
    "if(b){ts.op=ts.op==b.id?'':b.id;sv();ap();return}var c=x.target.closest('.tpx');if(c){var t=c.closest('.tgp').dataset.t;ts.op='';ts.all=false;sv();ap();var tb=d.getElementById(t);if(tb)tb.focus();"
    "return}var h=x.target.closest('.tks');if(h){var th=h.parentNode,tr=th.parentNode,ci=[].indexOf.call(tr.children,th),dn=th.getAttribute('aria-sort')=='ascending',tb=th.closest('table').tBodies[0];"
    "tr.querySelectorAll('th').forEach(function(z){z.setAttribute('aria-sort','none')});th.setAttribute('aria-sort',dn?'descending':'ascending');[].slice.call(tb.rows).map(function(r){var cl=r.cells[ci];"
    'return[cl.dataset.s!=null?cl.dataset.s:cl.textContent.trim(),r]}'
    ').sort(function(p,q){var u=parseFloat(p[0]),w=parseFloat(q[0]),nu=String(u)==p[0],nv=String(w)==q[0],o=nu&&nv?u-w:nu?-1:nv?1:p[0].localeCompare(q[0]);return dn?-o:o}'
    ").forEach(function(z){tb.appendChild(z[1])})}});d.addEventListener('keydown',function(x){if(x.key=='Escape'&&ts.op&&!ts.all&&!bx.value){var b=d.getElementById(ts.op);ts.op='';sv();ap();if(b)b.focus()}"
    "});bx.value=S.getItem('kc-tgq')||'';bx.oninput=sq;sq()})();"
    # a header-only data-tsv: the rows come from the section's tables (the page carries each value once)
    "function tsv(b){var H=b.dataset.tsv.split('\\t'),o=[H.join('\\t')];b.closest('details').querySelectorAll('table.tkt').forEach(function(t){"
    "var h=[].map.call(t.tHead.rows[0].cells,function(c){return c.textContent.toLowerCase()});[].forEach.call(t.tBodies[0].rows,function(r){if(!r.dataset.k)return;var k=r.cells[0],w=k.title.split(' · ');"
    "o.push(H.map(function(l,i){var j=h.indexOf(l),c;if(i==0)return k.dataset.s;if(l=='why')return w.slice(1).join(' · ');if(j<0)return '';"
    "c=r.cells[j].cloneNode(true);c.querySelectorAll('.sst').forEach(function(z){z.remove()});return c.textContent.trim().replace(/\\s+/g,' ')}).join('\\t'))})});"
    "return o.join('\\n')}d.querySelectorAll('[data-tsv]').forEach(function(b){b.onclick=function(x){x.preventDefault();x.stopPropagation();"
    "navigator.clipboard.writeText(b.dataset.tsv.indexOf('\\n')<0?tsv(b):b.dataset.tsv).then(function(){b.textContent='copied'})}});var sp=JSON.parse(S.getItem('kc-sp')||'{}'),y=S.getItem('kc-y');S.removeItem('kc-sp');S.removeItem('kc-y');"
    "d.querySelectorAll('details.sec').forEach(function(s){s.querySelectorAll(SC).forEach(function(e,i){var v=sp[s.id+i];if(v){e.scrollTop=v[0];e.scrollLeft=v[1]}})});ca();if(y)scrollTo(0,+y)})()"
)
