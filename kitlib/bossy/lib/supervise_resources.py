"""Supervise resources: the machine's shared resources for bossy.py: build gate
holders and queue, repeated build failures, the file cache flush (gate.cacheFlush), phone / slot / env leases, QA seats and claims,
test browsers, idle daemons (cleanup.idleDaemons), the RAM rows of the supervise report, agents' background shells (ORPHAN /
STALLED, -AutoFix kills, never a shell whose agent holds or waits in the land queue), the dashboard data (write_supervise_html),
seats and leases in board show and recover, release (every lease of an agent), launch (self holder, stop-learn, pause release),
pause / pause -Status and its finisher, finished runs closed, the kit origin's branch protection.
Hooks (bossy.lib.hooks) take keywords: auto_fix, sw (bossy.lib.supervise.Sweep: now epoch, state, board_active, deadline), quiet;
cleanup hooks take ctx (now, dry_run, actions list, gone(path, why), old(path, hours)). They return lines and flag dicts.
The page HTML and page assets live in dash_page (re-exported here); write_supervise_html hands the data to dash_live.write_dash_files.
Usage: imported by bossy.lib.supervise, bossy.lib.hooks and bossy.py verbs (release, pause) (no CLI).
Exit codes: none (library; start_pause / show_pause return (lines, code)).
Sections: L27-146 helpers · L149-180 land · L183-195 reap · L198-287 builds · L290-1097 supervise · L1100-1525 shells ·
  L1528-1841 page · L1844-1943 release · L1946-1985 lines · L1988-2155 cleanup · L2158-2274 launch · L2277-2549 pause ·
  L2552-2591 origin · L2594-2608 moved
"""
import datetime, glob, importlib, json, os, re, shutil, subprocess, sys, time
import os.path as osp

from _kit import clock, config, gate, jsonio, leases, locks, log, params, paths, proc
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
    return re.sub(r'(^|[\s"\'=(;&|<>`:{,])/([a-z])/', r'\1\2:/', str(s or '').replace('\\', '/').lower())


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
    from crafty.lib import supervise_report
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


# ---- supervise: resource flags and report rows
def run_live(d, records):
    """Return True if a run holder is alive or its folder received a .jsonl write within supervise.stuckMinutes."""
    if any(r and util.holder_alive(r) is True for r in records or []):
        return True
    q = time.time() - 60 * _p('supervise.stuckMinutes')
    return bool(d) and any(osp.getmtime(f) > q for f in glob.glob(osp.join(glob.escape(str(d)), '*.jsonl')))


def stuck_flags(rows, now, stuck_min):
    """Collect STUCK flags (agents and steps): WATCH at threshold, ACT from 3x the threshold."""
    big = sys.maxsize
    for r in rows or []:
        if r.get('state') != 'STUCK' or r.get('left'):
            continue
        m = int(_min(now, _dt(r.get('last')))) if r.get('last') else big
        age = f'{m} min' if m < big else None
        nxt = re.sub(r'^.*; resume it or ', '', str(r.get('next') or ''))
        yield flag('ACT' if m >= 3 * stuck_min else 'WATCH', f"STUCK {r.get('name')} ({r.get('task')}): no progress for {age or 'its whole run'}, nothing it waits on",
                   f'Read its transcript tail; resume it with RESUME_BRIEF or {nxt}.', kind='STUCK', who=f"{r.get('name')} ({r.get('task')})", age=age, run=r.get('run'), session=r.get('session'),
                   problem=f"no progress{' for its whole run' if m == big else ''}, nothing it waits on")


def qa_run_held(run):
    """A QA run with a live holder: a board row (not left / crashed) or a launch record naming it whose holder process lives."""
    leaf = lambda p: re.split(r'[\\/]', str(p or '').rstrip('\\/'))[-1]
    for b in _json_files(paths.kit_path('board')):
        if b and b.get('status') not in ('left', 'crashed') and run in (str(b.get('run') or ''), leaf(b.get('runDir'))) and util.holder_alive(b) is not False:
            return True
    for lr in _json_files(paths.kit_path('launches')):
        if lr and not (lr.get('done') or lr.get('completed')) and leaf(lr.get('runDir')) == run and util.holder_alive(lr) is True:
            return True
    return False


def qa_question_flags(now=None, held=None):
    """Yield WATCH flags for unanswered tester questions in <qa-runs>/<run>/lead-notes.md older than
    qa.questionWatchMinutes on runs with a live holder."""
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
        for line in (jsonio.read_text(nf) or '').splitlines():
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


def left_out_link(tid):
    """AF-LEFTOUT: a 'no MRs' left-out task whose MRs the host names (title or branch) -> bossy.py track add; once a day per task
    (<cache>/left-out-links.json). Returns the MRs linked ([] none)."""
    f = osp.join(paths.kit_path('cache', create=True), 'left-out-links.json')
    seen = jsonio.read_json(f)
    seen = seen if isinstance(seen, dict) else {}
    now = time.time()
    if now - float(seen.get(tid) or 0) < 86400:
        return []
    seen = {k: v for k, v in seen.items() if now - float(v or 0) < 86400} | {tid: now}
    jsonio.write_atomic(f, json.dumps(seen))
    from bossy.lib import track
    mrs = list(track.find_task_mrs(tid) or [])
    if not mrs:
        return []
    r = run_cmd('orch', ['track', 'add', '-Task', tid, '-Mrs', ','.join(mrs)], timeout=120)   # param-ok: hang bound
    return [] if r.code else mrs


def still_in_test(tid, now, every_h, room):
    """False when the live tracker says the task left inTest (a tester closed it there: the kit never saw the write); its inTestAt
    is dropped. One view per task per every_h hours (inTestSeen) within room(); unreachable or unknown status: True (flag stays)."""
    seen = _dt((jsonio.read_state(jsonio.task_file(tid)) or {}).get('inTestSeen'))
    if (seen and (now - seen).total_seconds() < every_h * 3600) or room() <= 0:
        return True
    from _kit import tracker
    try:
        t = tracker.get_task(tid, fresh=True) or {}
        st = str(t.get('status') or '')
        k = str(tracker.hook('tracker_status_key')(st, str(t.get('list') or '')) or '') if st else ''   # the list's own status names
        if k == 'inTest' or k not in tracker.statuses():
            if st:
                jsonio.update_task_index(tid, lambda y: y.__setitem__('inTestSeen', paths.kit_stamp()))   # answered: ask again in an hour
            return True
        jsonio.update_task_index(tid, lambda y: (y.pop('inTestAt', None), y.pop('inTestSeen', None)))
    except Exception:
        return True
    return False


def qa_left_out_flags(now=None, cleared=None, room=None, link=None, held=None):
    """Flag LEFT-OUT tasks with a fix route until covered by a newer run or cleared on the live tracker (rate-limited by
    room() / supervise.apiCallsPerBeat), and flag IN TEST UNTESTED past qa.untestedHours (not: an item of a live run, or one the
    tracker no longer has in test). link (the server's sweep: left_out_link) links a 'no MRs' task's MRs instead of flagging it."""
    now = _dt(now) or util.now()
    from pokey.lib import prepare
    memo_f = osp.join(paths.kit_path('cache', create=True), 'left-out-seen.json') if cleared is None else ''   # live views only
    memo = (jsonio.read_json(memo_f) if memo_f else None) or {}
    cleared = cleared or prepare.left_out_cleared
    from crafty.lib import process_gates
    room = room or process_gates.api_room
    last = {}
    runs, run_ids, live_seen = [], [], {}
    held = held or qa_run_held
    live_run = lambda rn: live_seen.setdefault(rn, bool(held(rn)))   # one board read per run
    for rf in process_gates.qa_run_files('run.json', 3):
        r = jsonio.read_json(rf)
        if isinstance(r, dict) and r.get('started'):
            r['kitRunName'] = osp.basename(osp.dirname(rf))
            runs.append(r)
    runs.sort(key=lambda r: _dt(r['started']) or now)
    for r in runs:
        items = r.get('items') or {}
        items = items if isinstance(items, list) else [items]
        ids = [s.get('id') for it in items for s in (it.get('subtasks') or []) if isinstance(s, dict)] + [it.get('task') for it in items]
        run_ids.append((r['kitRunName'], {str(x) for x in ids if x}))
        for i in (x for x in ids if x):
            last[str(i)] = {'covered': _dt(r['started'])}
        for lo in r.get('left') or []:
            if lo.get('id') and lo.get('fix'):
                last[str(lo['id'])] = {'run': r['kitRunName'], 'reason': str(lo.get('reason') or ''), 'fix': str(lo['fix'])}
    for i in sorted(k for k in last if last[k].get('fix')):
        lo = last[i]
        if memo.get(i) == 'cleared':   # answered cleared: no view until a newer run drops it from last
            last[i] = {}
            continue
        seen = _dt(memo.get(i))
        try:   # a live 'still left out' answer holds an hour: 26 views a beat were the top API caller (heartbeat 12-21)
            if not (seen and 0 <= (now - seen).total_seconds() < 3600) and room() > 0:   # budget spent: the flag stays until a beat with room
                gone = cleared(i, lo['reason'])
                if memo_f:
                    memo[i] = 'cleared' if gone else paths.kit_stamp(t=now)
                    jsonio.write_atomic(memo_f, jsonio.dumps({k: v for k, v in memo.items() if k in last}))
                if gone:
                    last[i] = {}
                    continue
        except Exception:
            pass   # tracker unreachable: keep the flag
        try:
            got = link(i) if link and lo['reason'].startswith('no MRs') and room() > 0 else []
        except Exception:
            got = []   # host unreachable: the flag stays
        if got:
            yield flag('INFO', f"auto-fixed: LEFT-OUT {i} ({lo['run']}): linked {', '.join(got)} (bossy.py track add)", 'Nothing to do; the next /testy covers it.')
            continue
        yield flag('WATCH', f"LEFT-OUT {i} ({lo['run']}): {lo['reason']}", f"{lo['fix']}; then /testy again (bossy E6)", kind='LEFT-OUT', who=f"{i} ({lo['run']})", problem=lo['reason'])
    hrs = _p('qa.untestedHours')
    for tf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('tasks')), '*.json'))):
        x = jsonio.read_state(tf) or {}
        if not x.get('inTestAt') or x.get('notMine'):
            continue
        at = _dt(x['inTestAt'])
        if not at:
            continue
        h = (now - at).total_seconds() / 3600
        if h < hrs:
            continue
        b = osp.splitext(osp.basename(tf))[0]
        cov = (last.get(b) or {}).get('covered')
        if cov and cov >= at:
            continue
        if any(b in ids and live_run(rn) for rn, ids in run_ids):
            continue   # an item of a run being tested now
        if not still_in_test(b, now, hrs / 8, room):
            continue
        yield flag('WATCH', f'IN TEST UNTESTED {b}: {int(h)} h in test, no QA run since', 'Start /testy for it (ROUTER testy row), or fix its LEFT-OUT line',
                   kind='IN TEST UNTESTED', who=b, age=f'{int(h)} h', problem='no QA run covers it', group='tasks in test with no QA run')


def set_flag_age(flags, state, now):
    """Track how long each ACT / WATCH flag text has been active (restarts if absent > flagGapMinutes)."""
    from crafty.lib import supervise_report
    key = supervise_report.flag_key
    seen = state.get('flagSeen') if isinstance(state.get('flagSeen'), dict) else {}
    keep = {}
    gap, keep_h = _p('supervise.flagGapMinutes'), _p('supervise.flagKeepHours')
    for f in (f for f in flags if f.get('level') in ('ACT', 'WATCH')):
        k = key(str(f.get('what') or ''))
        s = seen.get(k) or {}
        first = stored(_dt(s['first'])) if s.get('first') and s.get('last') and _min(now, _dt(s['last'])) <= gap else stored(now)
        keep[k] = {'first': first, 'last': stored(now)}
        if not str(f.get('age') or '').strip():
            f['age'] = f'{int(max(0.0, _min(now, _dt(first))))} min'
    for k, s in seen.items():
        if k not in keep and isinstance(s, dict) and _dt(s.get('last')) and _min(now, _dt(s['last'])) / 60 < keep_h:
            keep[k] = s
    state['flagSeen'] = keep


def deny_who(d, rows):
    """Return the agent associated with a guard deny event."""
    if str(d.get('agent') or '').strip():
        return str(d['agent'])
    i, sid = str(d.get('agentId') or ''), str(d.get('session') or '')
    hit = [r for r in rows or [] if r.get('tx') and ((i and i in str(r['tx'])) or (sid and osp.splitext(osp.basename(str(r['tx'])))[0] == sid))]
    if hit:
        return str(hit[0].get('name') or '').split(' ')[0]
    return f'session {sid[:8]}' if sid else 'unknown'


def guard_rule(why):
    """A guard line's rule: its last '(base-tool grep', '(script-fault path-missing', '(rule write-place' tag, else its first words (paths, numbers masked)."""
    m = re.findall(r'\((base-tool|script-fault|rule) ([\w.-]+)', str(why or ''))
    head = re.sub(r'\S*[\\/]\S*|\d+', '#', re.sub(r'^kit guard:\s*', '', str(why or '')))
    return (m[-1][1] if m[-1][0] == 'rule' else ' '.join(m[-1])) if m else ' '.join(head.split()[:4])


def wasted_trips(denies, rows, mx=3):
    """Summarize guard denies per agent; denied again = a deny of the same agent and rule within 5 min of its last one (tidy-27: a session's 883 'repeats'
    were other agents and rules; identical calls 3+ times: 42 of 2897 on 12-09, the guard's STOP covers those)."""
    groups = {}
    for d in denies:
        groups.setdefault(deny_who(d, rows), []).append(d)
    out = []
    rule = lambda x: guard_rule(x.get('why'))
    for name, g in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:mx]:
        t = sorted(((_dt(x.get('at')), str(x.get('agentId') or ''), rule(x)) for x in g if _dt(x.get('at'))), key=lambda p: p[0])
        last, again = {}, 0
        for at, who, why in t:
            again += (who, why) in last and (at - last[(who, why)]).total_seconds() <= 300
            last[(who, why)] = at
        out.append(f"{name} {len(g)}{f' ({again} denied again)' if again else ''}")
    return ', '.join(out)


def pause_flags(pauses, active, wf_agents):
    """Flag an active pause whose runs are still working (e.g. relaunched manually)."""
    for p in (p for p in pauses or [] if p.get('state') == 'paused'):
        hit = list(dict.fromkeys(a.get('run') for a in active or [] if not a.get('paused') and util.pause_covers(p, str(a.get('run') or ''))))
        if hit or (p.get('run') == '*' and str(p.get('kind')) != 'kit' and wf_agents):
            who = ', '.join(map(str, hit)) if hit else f'{wf_agents} workflow agent(s)'
            yield flag('ACT', f"pause {osp.basename(str(p.get('_file') or p.get('file') or ''))} ({p.get('reason')}, since {_hm(p.get('at'))}) is active while run(s) work: {who}; their agents stop at the next beat",
                       f'Reason gone: python -X utf8 {kit_cmd_text("orch")} resume -All (or -Run <run>); else pause those runs again.')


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


def browser_gb(root, kids, seen, holders):
    """A test browser's tree GB; its tab holders share it (a seat each), so qa.seatGB learns the per-holder share."""
    gb = _tree_gb(root, kids, seen)
    if holders and gb:
        params.add_obs('qa.seatGB', gb / holders, 'web')
    return gb


GATE_GO_ON_MIN = 10   # owner 2026-12-08: an agent whose check is queued this long overlaps, never idles


def gate_queue_flags(queue, now):
    """Gate queue -> (longest wait min, flags): the oldest past 30 min ACT (memory-bound); each owner queued 10+ min told to go on with independent steps."""
    oldest = min(queue, key=lambda q: _dt(q.get('since')) or now) if queue else None
    wait = int(_min(now, _dt(oldest.get('since')))) if oldest else 0
    is_agent = lambda o: bool(o) and not str(o).startswith('lane ')   # a lane train (no CLAUDE_AGENT) has no agent to message
    from bossy.lib import board
    go_on = lambda o: f'{board.send_to(o)}: do every step that does not need this check while it waits (other items, docs, MR text, tracker, review fixes)'
    out, told = [], set()
    if wait >= 30:
        told.add(oldest.get('owner'))
        tell = f"; {go_on(oldest.get('owner'))}" if is_agent(oldest.get('owner')) else ''
        out.append(flag('ACT', f"gate: {oldest.get('owner')} {oldest.get('kind')} has waited {wait} min",
                        f"Memory-bound: start no new agents, run bossy.py cleanup, ask the owner to close big apps; fewer agents per wave{tell}."))
    elif len(queue) >= 6:
        out.append(flag('WATCH', f'gate: {len(queue)} builds queued', 'Do not launch more build-heavy agents until the queue drains.'))
    for q in sorted(queue, key=lambda q: _dt(q.get('since')) or now):   # oldest first: each owner's longest wait
        o, since = q.get('owner'), _dt(q.get('since'))
        w = int(_min(now, since)) if since else 0
        if w >= GATE_GO_ON_MIN and o not in told and is_agent(o):
            told.add(o)
            out.append(flag('WATCH', f"gate: {o} {q.get('kind')} queued {w} min", f'{go_on(o)}.'))
    return wait, out


def supervise_guard_resources(auto_fix=False, sw=None):
    """Collect guard resource flags, sweep lines, report rows, and max RAM need."""
    out, rows, grace = [], [], {}
    now = _now(sw)
    state = sw.state if sw is not None else {}
    mem = getattr(sw, 'mem', None) or _mem()
    keep_free = float(getattr(sw, 'keep_free', 0) or gate.keep_free_gb(mem))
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
            out.append(flag('ACT', f"build {t.get('kind')} of {t.get('owner')} (pid {t['pid']}) runs with no live holder", "The server's sweep stops it."))
    wait, q_flags = gate_queue_flags(queue, now)
    out.append(f"gate: {len(builds)} running ({', '.join(str(b.get('kind') or '') for b in builds)}), {len(queue)} queued, longest wait {wait} min")
    out.extend(q_flags)
    hist = jsonio.read_json(osp.join(led, 'history.json'), {}) or {}
    b_log = list(log.read_log(['builds'], now - datetime.timedelta(hours=_p('supervise.windowHours'))))
    bph = int(_p('gate.buildsPerHour'))
    from bossy.lib import kit_admin, orphans, supervise_stats
    by_owner = supervise_stats.builds_by_owner
    ends = lambda a, b: [e for e in b_log if e.get('event') == 'end' and (t := _dt(e.get('at'))) and a <= t < b]
    h_end = now.astimezone().replace(minute=0, second=0, microsecond=0)
    h_key = h_end.strftime('%Y%m%d%H')   # one sample per builder per finished clock hour
    if state.get('buildsObsHour') != h_key:
        state['buildsObsHour'] = h_key
        for bo in by_owner(ends(h_end - datetime.timedelta(hours=1), h_end)):
            params.add_obs('gate.buildsPerHour', bo['n'])
    for bo in builds_over(ends(now - datetime.timedelta(hours=1), now + datetime.timedelta(days=1)), bph):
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
                out.append(flag('WATCH', f"phone {ls.get('lane')} booted by hand {int(age / 60)} h ago is still up", f'If you are done with it: python -X utf8 {swarm} release -Agent manual'))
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
            out.append(flag('ACT', f"phone lease {ls.get('lane')} held by {ls.get('agent')}: no live holder", f"python -X utf8 {swarm} release -Agent {ls.get('agent')}"))
    # worktree slot leases with no live holder: released (uncommitted work -> a WIP commit, else parked for its branch)
    for lf in sorted(glob.glob(osp.join(glob.escape(paths.kit_path('wt-slots')), '*.json'))):
        ls = jsonio.read_json(lf)
        if not isinstance(ls, dict) or not ls.get('slot'):
            continue
        if ls.get('parked'):
            pa = _dt(ls.get('parkedAt') or ls.get('since'))
            if pa and (now - pa).total_seconds() / 3600 >= _p('pool.parkedWatchHours'):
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
            out.append(flag('INFO', f"auto-fixed: released slot {ls['slot']} of {ls.get('agent')} (no live holder): {orphans.orphan_slot(ls)}", 'Nothing to do.'))
        else:
            out.append(flag('ACT', f"slot {ls['slot']} held by {ls.get('agent')}: no live holder", f"python -X utf8 {kit_cmd_text('dev')} wt release -Dir {ls.get('path')}"))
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
            out.append(flag('WATCH', what, "The server's sweep frees them."))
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
        who = list(dict.fromkeys(v.get('agent') for n, v in tabs.items() if n != '_key' and isinstance(v, dict) and v.get('agent')))
        rows.append({'name': f"browser {'·'.join(x for x in k.split('|') if x)}", 'by': ', '.join(who), 'gb': browser_gb(b, kids, seen, len(who)), 'pid': b['pid']})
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
    from crafty.lib import wt_pool
    label = wt_pool.pool_label
    for ev in (e for e in env_status or [] if e.get('env')):
        hs = [x['agent'] for x in ev.get('leases') or [] if x.get('agent')]
        if hs:
            rows.append({'name': f"env {label('env', ev['env'])}", 'by': ', '.join(hs), 'gb': 0})
    for t in (t for t in builds if t.get('kind') != 'emulator'):
        p = by_id.get(int(t['pid']))
        rows.append({'name': f"build {osp.basename(str(t.get('dir') or ''))} {t.get('kind')}", 'by': t.get('owner'), 'gb': max(_tree_gb(p, kids, seen), 0.1) if p else float(t.get('need') or 0), 'pid': int(t['pid'])})
    lks = lock_state()
    if auto_fix:   # a train stopped on the network resumes (kit_admin.ensure_conductor: boarded, transient stop > 10 min)
        tr = kit_admin.train_state().get('stopped') or {}
        if kit_admin.ensure_conductor():
            out.append(flag('INFO', 'auto-fixed: the land train resumed ' + ('after a network stop' if tr.get('transient') else '(no live conductor, branches boarded)'), 'Nothing to do.'))
    if land_line(lks):
        kit_admin.update_land('sweep')   # saves the grace clock, passes a dead holder's turn on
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
        if ir['key'].startswith('land|'):   # the lock state is the land store: a log row it no longer holds is closed, never flagged
            gone_l = land_log_gone(ir, land_line(lks))
            if gone_l and auto_fix:
                from _kit import leases
                for a in gone_l:
                    leases.write_lease_log('release', 'land', ir['key'].split('|', 1)[1], {'agent': a}, 'reclaim: not in the land queue (log row closed)')
                out.append(flag('INFO', f"auto-fixed: closed {ir['resource']} log rows of {', '.join(gone_l)} (not in the land queue)", 'Nothing to do.'))
            if len(gone_l) == len(ir['agents']):
                id_new.pop(ir['resource'], None)
                continue
        id_at = _dt(id_old.get(ir['resource'])) or now
        id_new[ir['resource']] = stored(id_at)
        q = int(min(float(ir['quiet']), _min(now, id_at)))
        dp = [a for a in ir['agents'] if re.match(r'^pid-(\d+)$', a) and not proc.pid_alive(int(a[4:]))]
        if auto_fix and ir['key'].startswith('tab|') and dp and len(dp) == len(ir['agents']) and q >= _p('idle.graceMinutes') and _within(sw, 'tab holds'):
            out.append(flag('INFO', f"auto-fixed: released {ir['resource']} of {ir['holder']} (holder process ended): {'; '.join(release_agent(dp, 'reclaim: holder process ended'))}", 'Nothing to do.'))
            id_new.pop(ir['resource'], None)
            continue
        if q >= quiet_min:
            out.append(flag('WATCH', f"{ir['resource']} held by {ir['holder']}: no live holder for {q} min", f"bossy.py release -Agent {str(ir['holder']).split(', ')[0]} -Force frees it"))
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
    return proc.kit_script('pokey/lib/browser.py', 'sweep', *([agent] if agent else []), timeout=timeout)


def supervise_flags_kit_todo(auto_fix=False, sw=None, board=None):
    """Supervise hook: flag open '- [ ]' items in <agents>/kitty/kit-*.md when no kitty is on the board."""
    td = osp.join(paths.kit_path('agents'), 'kitty')
    board = board if board is not None else (getattr(sw, 'board_active', None) or _json_files(paths.kit_path('board')))
    if not osp.isdir(td):
        return None
    lh = _p('supervise.kittyLiveHours')
    if any(e.get('status') != 'left' and e.get('beat') and _min(util.now(), _dt(e['beat'])) / 60 < lh and (e.get('type') == 'kitty' or str(e.get('agent') or '').startswith('kitty')) for e in board):
        return None
    n = sum(1 for f in glob.glob(osp.join(glob.escape(td), 'kit-*.md')) for line in (jsonio.read_text(f) or '').splitlines() if re.match(r'^\s*[-*] \[ \]', line))
    if n:
        return [flag('ACT', f'kit to-do has {n} open item(s), no kitty live', f'Spawn kitty (kind fix) on {td}\\kit-*.md (bossy K1).')]
    return None


def supervise_flags_prior(auto_fix=False):
    """Raise one WATCH per prior-gate override this beat whose hits hold other work."""
    briefs, out = None, []
    beat = leases.beat_minutes()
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
    """Return foreign prior-gate hits (not owned by the current step) from live launches or sibling subtasks."""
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
    """Return True if an ended step has empty MRs stating not done, unless another sibling or open tracked task already has MRs."""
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


def land_log_gone(row, line):
    """Agents a land row of leases.jsonl names that the land queue (lock state) no longer holds."""
    on = {str(e.get('agent')) for e in line}
    return [a for a in row['agents'] if a not in on]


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


def untracked_mr_flag(state, now, within=lambda: True):
    """Return ONE WATCH for owner MRs merged in windowHours not tracked by any task (repo host lists cached 2 beats, max 2/beat)."""
    from _kit import host
    um = state.get('untrackedMrs') if isinstance(state.get('untrackedMrs'), dict) else {}
    if not isinstance(um.get('repos'), dict):
        um = {'user': str(um.get('user') or ''), 'repos': {}}
    if not isinstance(um.get('ci'), dict):
        um['ci'] = {}
    ttl = max(_p('supervise.claimTtlMinutes'), 2 * float(leases.beat_minutes()))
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
                state['hostUser'] = {'at': stored(now), 'v': hu}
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
            um['repos'][rp] = {'at': stored(now), 'mrs': mrs}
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
        adds.append(f"python -X utf8 {kit_cmd_text('orch')} track add -Task {mt.group('id') if mt else '<task>'} -Mrs '{m['repo']}!{m['iid']}'")
    no_task = f" (no task yet: python -X utf8 {kit_cmd_text('dev')} tracker create -Spec <json> (crafty.py 'task spec'), never free text)" if any('<task>' in a for a in adds) else ''
    listed = '; '.join(f"{m['repo']}!{m['iid']} ({m['title'][:50]})" for m in un)
    return flag('WATCH', f"{len(un)} MR(s) of {um['user']} merged in {_p('supervise.windowHours'):g} h tracked by no task: {listed}",
                f"Link each to its task: {'; '.join(adds)}{no_task}; then track run (no task: supervise -Ack '{len(un)} MR(s) of {um['user']} merged' -Reason '<why>'; not the owner's: track ignore -Mrs <MR> -Reason '<why>').",
                kind='UNTRACKED MR', who=um['user'], problem=f"{', '.join(refs[:5])}{f' +{len(refs) - 5}' if len(refs) > 5 else ''} merged, no task",
                next='track add -Task <id> -Mrs <MR> each (full: report)', refs=refs)


# ---- shells: agents' background shells (Shells table, ORPHAN / STALLED, -AutoFix kills)
def shell_command(cl):
    """Extract the inner command body from an eval or -Command / -c shell invocation."""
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
    """Format a shell command into a compact 60-char table cell."""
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
    """Extract the working directory from leading `cd` or `-Dir`, normalized for Windows."""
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
    """Return True if a process record is an agent CLI (claude or node running Claude Code)."""
    if not p:
        return False
    n = str(p.get('name') or '')
    return bool(re.match(r'^claude(\.exe)?$', n, re.I) or (re.match(r'^node(\.exe)?$', n, re.I) and
                re.search(r'(?i)claude-code|@anthropic-ai[\\/]claude|[\\/]claude(\.exe|\.js|\.mjs)?(\s|"|$)', str(p.get('cmd') or ''))))   # ref-ok: the agent CLI's own file names


def agent_shells(procs):
    """Return background shells whose parent is an agent CLI, excluding this sweep's own process chain."""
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


def find_shell_transcripts(want):
    """per new shell (key -> {cmd, created}) the transcript whose tool call ran it, nearest its start."""
    out, frags, seen = {}, {}, {}
    for k, w in want.items():
        fs = sorted(re.findall(r'[^"\\\r\n\t]{8,}', w['cmd']), key=len, reverse=True)
        if fs:
            frags[k] = fs[0][:120]
    if not frags:
        return out
    frm = min(want[k]['created'] for k in frags) - datetime.timedelta(minutes=1)
    from bossy.lib import supervise_stats
    tail = supervise_stats.read_file_tail
    out_path = supervise_stats.find_shell_output_path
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
                        seen.setdefault(k, set()).add(_norm_path(f))
                    if gap <= 120 and (k not in out or gap < out[k]['gap']):
                        out[k] = {'file': f, 'bg': u['bg'], 'mon': u['mon'], 'gap': gap, 'tuid': u['id'], 'out': out_path(text, u['id']) if kind == 'claude' else ''}
    for k, v in out.items():
        v['shared'] = len(seen.get(k, ())) > 1   # the same command in two transcripts at that moment: owner unproven
    return out


def _norm_path(x):
    """A path compared across callers: absolute, '/' separators, no trailing '/'; case-folded on Windows (_norm_dir: command text)."""
    p = osp.abspath(str(x)).replace('\\', '/').rstrip('/')
    return p.lower() if IS_WIN else p


def shell_owner(tx, board):
    """Resolve shell ownership and finished state from coordinator transcript, workflow journal, .meta.json, and board entries."""
    if not tx:
        return {'name': 'unknown', 'finished': False, 'coordinator': False}
    root = _transcript_root('claude').get('dir')
    if root and _norm_path(osp.dirname(tx)) == _norm_path(root):
        return {'name': 'coordinator', 'finished': False, 'coordinator': True}
    es = sorted((b for b in board if b.get('transcript') and _norm_path(b['transcript']) == _norm_path(tx)), key=lambda b: _dt(b.get('joined')) or util.now())
    e = es[-1] if es else None
    name, fin = (e or {}).get('agent'), (e or {}).get('status') == 'left'
    m = re.search(r'agent-(\w+)\.jsonl$', tx)
    aid = m[1] if m else ''
    j = osp.join(osp.dirname(tx), 'journal.jsonl')
    if osp.isfile(j):
        for lo in jsonio.read_jsonl(j, contains=f'"{aid}"'):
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
    """Audit agent background shells for ORPHAN and STALLED states; -AutoFix reaps safe shells not held in the land queue."""
    procs = sweep_procs() if procs is None else procs
    from bossy.lib import supervise_stats
    sampler = sampler or supervise_stats.proc_sample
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
    tail, out_path, out_of = supervise_stats.read_file_tail, supervise_stats.find_shell_output_path, supervise_stats.shell_output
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
    delta = supervise_stats.tree_delta(trees, sampler, gap_seconds)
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
            s['activeTicks'] = clock.net_ticks(now_t)   # .NET ticks kept for a ps1 reader during the switch
        quiet = max(0.0, (now_t - float(s['activeAt'])) / 60)
        stuck = not act and quiet >= stuck_min and age >= stuck_min
        if not stuck:
            s['stuck'], s['stuckAt'] = 0, None
        elif not s.get('stuckAt') or _min(now, _dt(s['stuckAt'])) * 2 >= hb:
            s['stuck'], s['stuckAt'] = int(s.get('stuck') or 0) + 1, stored(now)
        idle = _min(now, o.get('last')) if o.get('last') else 1e9
        poll = bool(POLL_RX.search(cmd))
        owner_gone = o.get('finished') and not o.get('live') and not busy and idle >= grace
        if not owner_gone:
            s['gone'], s['goneAt'] = 0, None
        elif not s.get('goneAt') or _min(now, _dt(s['goneAt'])) * 2 >= hb:
            s['gone'], s['goneAt'] = int(s.get('gone') or 0) + 1, stored(now)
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
            nxt = f"the server's next sweep kills it; now: {tk}"
        elif o.get('live') or busy:
            nxt = f"board msg -To {o['name']} -Text '<message>' to end it (live agent or busy tree: no kill)"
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
    cpu_done = {}
    for k, g in old.items():
        if k not in new and isinstance(g, dict) and g.get('tuid') and g.get('cpu') is not None and not g.get('cpuSaved') and not g.get('bg'):   # a background call's result came at its start: no wall to split
            cpu_done[g['tuid']] = [round(float(g['cpu']), 1), round(now.timestamp())]   # its tree's CPU seconds at the last sample: the call's busy time
            g['cpuSaved'] = True
        if k in new or not isinstance(g, dict) or not g.get('listed'):
            continue
        if g.get('ended'):
            if (now.timestamp() - float(g.get('endedAt') or 0)) / 60 < fin_min:
                new[k] = g
            continue
        if not g.get('killed') and not read_only:
            params.add_obs('supervise.shellStuckMinutes', float(g.get('age') or 0), default=30)   # it ended on its own
        ot = out_of(g.get('out'))
        if ot:
            g['last'], g['outBytes'] = ot.get('last'), ot['bytes']
        g['ended'], g['endedAt'] = True, now.timestamp()   # where it ended
        new[k] = g
    state['shells'] = new
    if cpu_done and not read_only:   # one record per ended shell; the history pass adds it to the call (session_history.merge_cpu)
        from bossy.lib import session_history as shx
        cf = shx.cpu_file()
        keep = {x: v for x, v in (jsonio.read_json(cf, {}) or {}).items() if isinstance(v, list) and len(v) == 2 and v[1] >= now.timestamp() - 2 * 86400}
        jsonio.write_atomic(cf, json.dumps({**keep, **cpu_done}, separators=(',', ':')))
    return {'rows': rows, 'flags': flags}


def stop_left_shells(entry, procs=None, hits=None, kill=None, board=None, land_state=None):
    """Kill background shells belonging exclusively to a leaving session's transcript and holder process."""
    tx, ses = str(entry.get('transcript') or ''), str(entry.get('session') or '')
    if not tx or not ses:
        return []
    board = _json_files(paths.kit_path('board')) if board is None else board
    others = [b for b in board if str(b.get('session') or '') != ses]
    root = _transcript_root('claude').get('dir')
    if (root and _norm_path(osp.dirname(tx)) == _norm_path(root)) or any(
            b.get('status') != 'left' and b.get('transcript') and _norm_path(b['transcript']) == _norm_path(tx) for b in others):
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
        if not h or not h.get('bg') or h.get('shared') or _norm_path(h['file']) != _norm_path(tx):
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
    """Supervise hook: collect shell flags and populate sw.shell_rows."""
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


# ---- page: dashboard data (the server renders; supervise.output)
def dash_url():
    """Return the local dashboard base URL."""
    return f"http://127.0.0.1:{int(_p('dashboard.port'))}/"   # the port kitbag_serve.port_param binds (registry default)


def dash_up():
    """Return True if the dashboard server state names a live process started before the state timestamp."""
    st = jsonio.read_json(osp.join(paths.kit_path('cache'), 'dash-server.json')) or {}
    if not (st.get('port') and st.get('pid')):
        return False
    if not proc.pid_alive(st['pid']):
        return False
    if not st.get('started'):
        return True
    ps = _dt(proc.pid_start(st['pid']))
    return bool(ps and ps <= _dt(st['started']) + datetime.timedelta(seconds=5))   # param-ok: clock slack, pid start vs record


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
    """Count daily failed/blocked/error agent leaves from the calls log."""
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
        hb = 2 * _p('supervise.heartbeatMinutes')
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
        from bossy.lib import dash_live, os_timer, outcomes, session_history, settings_edit, supervise_stats, testplan, usage as usage_mod
        from crafty.lib import wt_pool
        rk ={'ACT': 0, 'WATCH': 1, 'INFO': 2}
        at = d['at']
        pj = re.sub(r'\.[^.\\/]*$', '', paths.kit_path('supervise-report', create=True)) + '.json'
        page = dash_live.dash_shell()
        prior = dash_live.read_dash_json(pj) or {}
        fl = sorted(list(d.get('flags') or []) + [flag('INFO', x, '') for x in d.get('info') or [] if x], key=lambda f: rk.get(str(f.get('level')), 3))
        fixed_n = sum(1 for f in fl if f.get('level') == 'INFO' and str(f.get('what')).startswith('auto-fixed:'))
        hist = ([{'at': stored(at), 'flags': [{'level': f['level'], 'what': f['what']} for f in d.get('flags') or [] if f.get('level') != 'INFO'],
                  'active': sum(1 for r in d.get('rows') or [] if r.get('state') != 'FINISHED'), 'fixed': fixed_n}] + [h for h in prior.get('history') or [] if h])[:int(_p('supervise.historySweeps'))]
        pst = prior.get('stats') or {}
        series = _try(None, 'series', lambda: supervise_series(list(sweep_lines) + [f.get('what') for f in fl], pst), {'disks': []})
        now_t = _try(None, 'now', lambda: supervise_now(sweep_lines, _p('idle.graceMinutes')))
        if now_t and not now_t['disks']:   # storage skipped this sweep: the last disk values
            now_t['disks'] = [{'drive': x['drive'], 'free': x['free'], 'rate': x['rate'], 'ttf': None} for x in series['disks'] if x]
        days_keep = _p('supervise.statsDays')
        samples = [s for s in pst.get('live') or [] if s and s.get('at') and (at - _dt(s['at'])).total_seconds() / 86400 < days_keep and _dt(s['at']) < at]
        if len(samples) >= 2 and _min(_dt(samples[-1]['at']), _dt(samples[-2]['at'])) < _p('supervise.heartbeatMinutes'):
            samples = samples[:-1]
        from _kit import host
        repos = _try(None, 'repos', lambda: host.repo_sweep())
        if now_t:
            rs = {str(r['name']): {'gb': r.get('gb'), 'by': str(r.get('by') or '')} for r in d.get('resources') or [] if r.get('name')}
            rsw = [r for r in (repos or {}).get('repos') or [] if r]
            samples.append({'at': stored(at), 'run': now_t['run'], 'mem': now_t['mem'], 'gq': now_t['gq'], 'gw': now_t['gw'], 'seats': now_t['seats'], 'secs': now_t['secs'],
                            'br': sum(int(r.get('branches') or 0) for r in rsw) if rsw else None, 'wt': sum(int(r.get('worktrees') or 0) for r in rsw) if rsw else None,
                            'rp': {str(r['repo']): [int(r.get('branches') or 0), int(r.get('worktrees') or 0)] for r in rsw if r.get('repo')} if rsw else None,
                            'disks': {x['drive']: x['free'] for x in now_t['disks']}, 'res': rs})
        serr = []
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
        st['waits'] = _try(None, 'waits', lambda: supervise_stats.lease_waits(at_n, stats_from=sf_n))
        st['qa'] = _try(None, 'qa', lambda: outcomes.qa_days(at, stats_from=stats_from))
        st['plan'] = _try(None, 'plan', lambda: testplan.plan_days(at))
        st['cpu'] = _try(serr, 'cpu', lambda: supervise_stats.update_cpu_stats(pst.get('cpu'), at, list(d.get('shells') or []), list(d.get('resources') or [])), pst.get('cpu'))

        def writes():
            wc = jsonio.read_json(osp.join(paths.kit_path('cache'), 'supervise-writes.json')) or {}
            if not wc.get('at'):
                return None
            hist_rows = list(jsonio.read_jsonl(paths.kit_path('disk-writes')))
            from bossy.lib import supervise_stats
            return supervise_stats.write_view(list(wc.get('samples') or []), hist_rows, at_n)
        st['writes'] = _try(None, 'writes', writes)
        st['flagHours'] = _try(serr, 'flag hours', lambda: supervise_stats.update_flag_hours(pst.get('flagHours'), at, fl), list(pst.get('flagHours') or []))
        # a failed source keeps its last data or none: the sweep says which, never a silent stale section
        if serr:
            st['errs'] = serr
            w2 = flag('WATCH', f"dashboard data not updated this sweep: {'; '.join(serr)}", 'Fix the named source (bossy/lib/supervise_stats.py); its section shows its last data.')
            fl.append(w2)
            d['flags'] = list(d.get('flags') or []) + [w2]
            if isinstance(flags, list):
                flags.append(w2)
        os_next = _try(None, 'os next', lambda: stored(os_timer.next_sweep(at)))
        sx = _try(None, 'sessions', lambda: claude_sessions(sweep_procs()), {}) or {}   # the sweep's one snapshot: the live sessions (Runs map rows, the supervising line)
        j = {'at': stored(at), 'next': nxt, 'osNext': os_next, 'flags': fl, 'agents': list(d.get('rows') or []), 'boardLive': dlive.get('boardLive'), 'mem': d.get('mem'),
             'keepFree': d.get('keepFree'), 'info': list(d.get('info') or []),
             'resources': list(d.get('resources') or []), 'sessions': list(sx.get('sessions') or []), 'shells': list(d.get('shells') or []), 'claude_other': list(sx.get('other') or []),
             'sessionHistory': _try(None, 'session history', lambda: session_history.history(at)), 'history': hist, 'stats': st}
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
        try:   # a failed build never leaves the last good page passing for this sweep
            import html
            ep = dash_live.dash_shell()
            os.makedirs(osp.dirname(ep), exist_ok=True)
            jsonio.write_atomic(ep, f"<!doctype html><meta charset=utf-8><title>Supervisor</title><body style='font:14px system-ui;padding:20px'><h1>Supervisor page failed</h1><p>{html.escape(datetime.datetime.now().strftime('%Y-%m-%d %H:%M') + ': ' + str(e))}</p><p>The sweep's flags and report still ran; the next sweep rebuilds this page.</p>")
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


# ---- release: every lease of an agent (release, board leave, workflows after each stage); idempotent
def agent_builds(agent, dirs=()):
    """Find live gated builds for `agent` ('*' matches all) via gate holder or worktree path."""
    def inside(p):
        p = _norm_path(p) if p else ''
        return bool(p) and any(w and (p == _norm_path(w) or p.startswith(_norm_path(w) + '/')) for w in dirs)   # kitty-1 never matches kitty-10
    return [t for t in _ledger_entries(False) if agent == '*' or t.get('owner') == agent or inside(t.get('dir'))]


def stop_agent_builds(agent, reason, dirs=()):
    """Kill live gated builds matching `agent` and annotate each with `reason`."""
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


def release_agent(agents, reason='agent finished', session='', keep=()):
    """Release every resource lease held by each named agent (phone, slot, env, gpu, seat, builds, land queue, tabs, stale log holds); keep: kinds ('slot', 'env') left held."""
    agents = config.split_list(agents if isinstance(agents, (list, tuple)) else [agents])
    if not agents:
        from _kit import cli
        cli.stop('usage: bossy.py release -Agent <id>[,<id>] [-Reason <why>]')

    def sub(name, a):
        r = run_cmd(name, a, 180)
        lines = [x.strip() for x in re.split(r'\r?\n', f'{r.out} {r.err}') if x.strip()]
        if r.code:
            return f"FAILED {' | '.join(lines[-4:])[:400]}"   # the last line alone was a bare 'env:' (its cause sat a line above)
        return (lines or [''])[-1]
    out = []
    from bossy.lib import kit_admin
    with leases.lease_reason(reason):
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
            if 'slot' not in keep and [s for s in slots() if not s.get('parked')]:   # WIP commit or parked: never lost
                out.append(f"{a} slot: {sub('dev', ['wt', 'release', '-Agent', a, '-Reason', reason] + (['-Session', session] if session else []))}")
                n += 1
            for ev in ([] if 'env' in keep else envs):
                if any(l.get('agent') == a for l in ev.get('leases') or []):
                    out.append(f"{a} env: {sub('local', ['release', '-Env', ev['env'], '-Agent', a])}")
                    n += 1
                if any(h.get('who') == a for h in ev.get('holds') or []):
                    out.append(f"{a} env: {sub('local', ['unhold', '-Env', ev['env'], '-Agent', a])}")
                    n += 1
                if any(l and l.get('agent') == a for r in ev.get('repos') or [] for l in r.get('layers') or []):
                    out.append(f"{a} env: {sub('local', ['drop', '-Env', ev['env'], '-Agent', a, '-Note', reason])}")
                    n += 1
            g0 = sum(1 for l in (gate.gpu_state() or {}).get('leases') or [] if l.get('holder') == a)
            if g0:
                gate.remove_gpu(holder=a)
                out.append(f'{a} gpu: {g0} lease(s) released')
                n += 1
            # a QA seat ('test:T1@<run>'): pokey releases it
            if any(s.get('agent') == a for s in _json_files(osp.join(paths.kit_path('qa-seats'), 'seats'))):
                out.append(f"{a} seat: {sub('qa', ['seat', 'release', '-Agent', a])}")
                n += 1
            for x in stop_agent_builds(a, reason):
                out.append(x)
                n += 1
            if any(e.get('agent') == a and (not session or e.get('session') == session) for e in land_line(lock_state())):
                kit_admin.update_land('release', a, session)
                out.append(f'{a} land: left the kit landing queue')
                n += 1
            mine_tabs = [t for t in tabs if t.get('agent') == a]
            swept = False
            if mine_tabs and has_pw:
                r = _browser_sweep(a, 120)
                out.append(f"{a} tabs: {r.out.strip() or '0'} closed" if r.code == 0 else f'{a} tabs: sweep failed (exit {r.code})')
                n += 1
                swept = True
            # a hold only the leases log still has: kinds whose stores were checked above and hold nothing of a
            kinds = ([] if 'env' in keep else ['env', 'env-layer']) + ['gpu'] + (['tab'] if swept or not mine_tabs else []) + ([] if slots() or 'slot' in keep else ['slot']) + ([] if any(p.get('agent') == a for p in phones()) else ['lane']) \
                + ([] if any(e.get('agent') == a for e in land_line(lock_state())) else ['land'])
            lo = [x for x in resource_rows(util.now() - datetime.timedelta(hours=_p('supervise.windowHours'))) if x['key'].split('|')[0] in kinds and a in x['agents']]
            for x in lo:
                xk, xn = x['key'].split('|', 1)
                leases.write_lease_log('release', xk, xn, {'agent': a}, f'{reason} (no store held it: log row closed)')
            if lo:
                out.append(f"{a}: {len(lo)} stale log hold(s) closed: {', '.join(x['resource'] for x in lo)}")
            elif not n:
                out.append(f'{a}: no lease held')
    return out


# ---- lines: board show and recover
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


def recover_lines_resources():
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


# ---- cleanup: idle resources (ctx: now, dry_run, actions, gone(path, why), old(path, hours))
def _cn(ctx):
    return getattr(ctx, 'now', None) or util.now()


def cleanup_resources(ctx):
    """Clean up holderless test browsers, idle/surplus browser profiles, idle daemons and broken kit test slots."""
    from _kit import test_slots
    test_slots.prune(ctx.gone, dry_run=ctx.dry_run)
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
    """Delete unheld orphaned lock files older than 24 h (up to 4 levels deep); file-locks/ (locks.lock_path): unheld ones > 7 d."""
    fl = paths.kit_path('file-locks', kit=paths.main_clone())
    for lk in [osp.join(fl, f) for f in os.listdir(fl)] if osp.isdir(fl) else []:
        if not ctx.old(lk, 168) or (fd := locks.try_hold(lk)) is None:
            continue
        try:
            if os.name != 'nt':   # unlink under the hold: a waiter's inode recheck sees it
                ctx.gone(lk, 'unheld file lock > 7 d')
        finally:
            os.close(fd)
        if os.name == 'nt':   # Windows cannot delete an open file
            ctx.gone(lk, 'unheld file lock > 7 d')
    for rt in (paths.kit_path('work'), paths.kit_path('cache')):
        base = rt.rstrip('\\/').count(os.sep)
        for dp, dn, fn in os.walk(rt):
            if dp.count(os.sep) - base >= 3 or osp.normcase(dp) == osp.normcase(fl):
                dn[:] = []
                if osp.normcase(dp) == osp.normcase(fl):
                    continue
            for f in fn:
                if not f.endswith('.lock'):
                    continue
                lk = osp.join(dp, f)
                data = lk[:-5]
                try:
                    small = osp.getsize(lk) <= 64
                except OSError:
                    continue
                if small and re.search(r'\.(json|jsonl|md|txt)$', data) and not osp.exists(data) and ctx.old(lk, 24) and not locks.held_file(lk):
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


_SCRATCH_TREE = re.compile(r'^(pytest-of-.+|pytest-\d+|popen-gw\d+|kit-template-.+|kit-test-git)$')   # pytest basetemps, test kit templates and git kit pools


def scratch_trees(p, depth=3):
    """The kit tree copies (kitlib/_kit; older kits skills/bossy/kitbag.py) and pytest / kit-test temps at or under p within depth
    levels: only these go, never the agent files beside them; links and junctions are never followed."""
    if not osp.isdir(p) or osp.islink(p) or osp.isjunction(p):
        return []
    if _SCRATCH_TREE.match(osp.basename(p)) or osp.isdir(osp.join(p, 'kitlib', '_kit')) or osp.isfile(osp.join(p, 'skills', 'bossy', 'kitbag.py')):
        return [p]
    try:
        subs = [osp.join(p, n) for n in os.listdir(p) if n not in ('.git', 'node_modules')]
    except OSError:
        return []
    return [s for x in subs for s in scratch_trees(x, depth - 1)] if depth > 0 else []


def cleanup_agent_dirs(ctx):
    """work/agents/<id>: kit tree copies and pytest temps idle 24+ h go (agents' compares and test runs, rule-minimal-disk); then a
    folder over cleanup.agentDirMaxMB loses its entries idle 24+ h, oldest first."""
    cap = _p('cleanup.agentDirMaxMB') * 2 ** 20
    peak = 0
    for ad in (x for x in glob.glob(osp.join(glob.escape(paths.kit_path('agents')), '*')) if osp.isdir(x)):
        dropped = {}   # top entry -> bytes the scratch sweep took (a dry run keeps them on disk)
        for top in (osp.join(ad, x) for x in os.listdir(ad)):
            for sc in (s for s in scratch_trees(top) if ctx.old(s, 24)):
                dropped[top] = dropped.get(top, 0) + _size(sc)
                ctx.gone(sc, 'kit copy or test temp in an agent folder > 24 h')
        parts = [(top, _size(top) - (dropped.get(top, 0) if ctx.dry_run else 0)) for top in (osp.join(ad, x) for x in os.listdir(ad))
                 if osp.lexists(top) and not (ctx.dry_run and dropped.get(top) and _size(top) <= dropped[top])]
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
        params.add_obs('cleanup.agentDirMaxMB', peak / 2 ** 20)


def cleanup_task_files(ctx):
    """Remove malformed task state files named by a CLI flag (e.g. .state/tasks/--help.json)."""
    for tf in glob.glob(osp.join(glob.escape(paths.kit_path('tasks')), '*.json')):
        if not paths.task_id_ok(osp.splitext(osp.basename(tf))[0]):
            ctx.gone(tf, 'task file of an invalid task id')


def supervise_flags_scratch(auto_fix=False):
    """Supervise hook: flag scratch and suspended orphans."""
    from bossy.lib import storage
    ls = list(storage.stop_scratch_orphans(dry_run=not auto_fix)) + list(storage.stop_suspended_orphans(dry_run=not auto_fix))
    return [flag('INFO' if auto_fix else 'WATCH', f'auto-fixed: {l}' if auto_fix else l, 'Nothing to do.' if auto_fix else "The server's sweep or bossy.py cleanup stops it.") for l in ls]


# ---- launch: pauses a launch releases; a buildy launch's item tasks (launch -Self, launch -Check)
def update_self_holder(d, run_id, script):
    """Re-bind the self launch record to this session when resuming inside an existing run folder."""
    from _kit import status
    c, leaf, out = {}, osp.basename(str(script or '')), []

    def mine(s):
        if s.get('wfDir'):
            return osp.basename(str(s['wfDir']).rstrip('\\/')) == run_id
        if osp.basename(str(s.get('script') or '')) != leaf or not s.get('fnv') or _min(util.now(), _dt(s.get('at'))) / 60 > _p('launch.selfRecordHours'):
            return False
        if 'wd' not in c:
            c['wd'] = [w for w in status.workflow_dirs() if osp.basename(str(w)) == run_id]
        from bossy.lib import launch
        return bool(c['wd']) and launch.resolve_run_id({'selfFile': s['_file'], 'leaf': leaf, 'run': s.get('run')}, c['wd'], fnv_only=True) == run_id
    for so in _json_files(d, 'self-*.json'):
        if so.get('completed') or not mine(so):
            continue
        f = so['_file']
        with locks.locked(f):
            x = jsonio.read_json(f) or {}
            x.update(proc.holder())
            x.pop('crashed', None)
            x['rebound'] = stored()
            jsonio.write_state(f, x)
        out.append(f're-bound {osp.basename(f)} to this session')
    return out


def stop_learn(s, by):
    """Record retro signals once for runs stopped before learning."""
    from _kit import status
    recs = [f for f in (s.get('file'), s.get('selfFile')) if f and osp.exists(f)]
    if not recs or any((jsonio.read_json(f) or {}).get('learned') for f in recs):
        return []
    wfs = list(status.workflow_dirs())
    from bossy.lib import launch, recover
    rid = s.get('runId') or launch.resolve_run_id(s, wfs)
    # one run, several self records (record, retry, verify, resume): its signals once (tidy-19: recover, then launch -Done, 9x the same runs)
    if rid and not _stop_claim(rid):
        recover.set_launch_field(recs, 'learned', f'{stored()} ({by}; run {rid} already learned)')
        return []
    try:
        return _stop_signals(s, by, recs, wfs, rid)
    except Exception:
        if rid:
            _stop_claim(rid, drop=True)   # nothing recorded: the next stop tries again
        raise


def _stop_claim(rid, drop=False):
    """Claim (or drop) a workflow run id in cache/stop-learned.txt under its lock; -> False when another stop claimed it first."""
    f = osp.join(paths.kit_path('cache', create=True), 'stop-learned.txt')
    with locks.locked(f):
        seen = (jsonio.read_text(f) or '').split()
        if not drop and rid in seen:
            return False
        jsonio.write_atomic(f, ''.join(f'{x}\n' for x in ([x for x in seen if x != rid] if drop else [*seen[-499:], rid])))
    return True


def _stop_signals(s, by, recs, wfs, rid):
    """stop_learn's signals of one claimed run: its journal's failures, handoffs, findings, guard blocks, open ENV-FIXes."""
    wf = next((w for w in wfs if rid and osp.basename(str(w)) == rid), None)
    jl = list(jsonio.read_jsonl(osp.join(str(wf), 'journal.jsonl'))) if wf else []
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
            if not isinstance(rr, dict):   # a result can be a plain string
                continue
            if rr.get('error'):
                sig.append(('failure', f"{l}: {cut(rr['error'])}"))
            if rr.get('handoff'):
                sig.append(('friction', f"{l} handed off at its budget: {cut(rr['handoff'])}"))
            b = [f for f in rr.get('findings') or [] if isinstance(f, dict) and f.get('severity') == 'blocking']
            if str(l).startswith('review:') and b:
                sig.append(('defect-missed', f"{l}: {len(b)} blocking finding(s), first: {cut(b[0].get('problem'))}"))
            nt = [c for c in rr.get('checks') or [] if isinstance(c, dict) and c.get('result') == 'NOT_TESTED']
            if nt:
                sig.append(('friction', f"{l}: {len(nt)} check(s) NOT_TESTED, first {nt[0].get('id')}: {cut(nt[0].get('observed'))}"))
            nr = [c for c in rr.get('checks') or [] if isinstance(c, dict) and re.search(r'(?i)not reproduced|inconclusive', str(c.get('verify') or ''))]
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
    from bossy.lib import recover
    recover.set_launch_field(recs, 'learned', f'{stored()} ({by})')
    return [f"learn: run {s.get('run')} stopped by {by} - {f'{n} signal(s) recorded' if n else 'nothing to record (finished, its own Learn phase ran or a clean pause)'}"]


def pause_holds_for(run):
    """The open pauses covering a (re)launched run: a launch never releases one, only bossy.py resume does (kitty-faults-10:
    a launch released the owner's product pause and testers kept starting)."""
    return [f"PAUSE {osp.basename(p['_file'])} ({p.get('reason')}) holds run {run}: the launch does not release it; its agents pause at their first step."
            f" Only the owner's word ends it: bossy.py resume -Run {run}"
            for p in _json_files(paths.kit_path('pauses')) if p.get('state') != 'resumed' and util.pause_covers(p, run)]


# ---- pause: pause / pause -Status and the finisher behind them; finished runs closed (bossy pause, resume, recover, health)
def pause_line(reason, session):
    """Format a PAUSE directive line for an agent."""
    return (f'KIT PAUSE from the coordinator (bossy.py pause: {reason}): now: let a running git, push or MR call finish, never cut one; a build, test, env deploy or browser run stops '
            f'(the kit stopped gated builds: that step is not done); crafty.py checkpoint -Step <last done step> -Next \'redo: <the step you were in>\', crafty.py wt commit (WIP, no push), '
            f'release your leases, then board leave -Session {session} -Status paused once (it waits for the pause to end); return status paused, no result')


def start_pause(run='', all_=False, reason='owner pause', wait=10.0, status=False, finish='', everyone=False, kind='all', wait_given=False):
    """Initiate a run or kit-wide pause, notify live agents, stop builds, and wait or background completion."""
    if status:
        return show_pause()
    if finish:
        return complete_pause(finish, wait), 0
    if not (run or all_):
        return ['usage: bossy.py pause -Run <run> | -All [-Kind all|product|kit] [-Reason "<why>"] [-Wait <min>: block until agents leave] [-Everyone] | -Status'], 2
    from bossy.lib import sessions
    board0 = [e for e in _json_files(paths.kit_path('board')) if e.get('status') != 'left' and util.holder_alive(e) is not False]
    from bossy.lib import launch, recover
    stopped = launch.stopped_runs
    foreign = {} if everyone else sessions.foreign_runs(list(stopped(hours=24, all_=True)) + board0)   # param-ok: resume -All's 24 h window
    if run and foreign.get(run):
        return [f'OWNED: run {run} belongs to {foreign[run]}: pause it in that session, or add -Everyone'], 1
    pd = paths.kit_path('pauses', create=True)
    from crafty.lib import supervise_report, task_items
    pf = osp.join(pd, f"{task_items.new_name('pause', (kind or 'all') if all_ else run, pd)}.json")
    rec = {'at': stored(), 'reason': reason, 'line': pause_line(reason, '{session}'), 'run': '*' if all_ else run, 'kind': kind, 'state': 'pausing', 'wait': wait,
           'finisher': os.getpid() if wait_given else None, 'agents': [], 'runs': [], 'released': list(foreign), **sessions.me()}
    jsonio.write_state(pf, rec)   # from now every board beat prints PAUSE
    mine = lambda x: (all_ or x.get('run') == run) and not foreign.get(str(x.get('run'))) and util.pause_covers(rec, str(x.get('run') or ''))
    live = [b for b in board0 if mine(b) and (everyone or b.get('run') or not sessions.run_owner(b))]
    send = supervise_report.send_board_msg
    for b in live:
        send('coordinator', b['agent'], pause_line(reason, b.get('session')), 'pause')
    why = f'PAUSE ({reason}): redo this step after resume'
    if all_ and not foreign and kind == 'all':
        builds = stop_agent_builds('*', why)
    else:
        builds = [x for b in live for x in stop_agent_builds(b['agent'], why, list(b.get('worktrees') or []))]
    closed = close_finished_runs(24)   # after PAUSE went out: agents stop at once
    runs = [s for s in stopped(hours=24, all_=True) if mine(s)]   # param-ok: resume -All's 24 h window
    for s in runs:
        recover.set_launch_field([s.get('file'), s.get('selfFile')], 'paused', pf)
        rec['runs'].append({'run': s.get('run'), 'leaf': s.get('leaf'), 'runId': s.get('runId'), 'file': s.get('file'), 'selfFile': s.get('selfFile'), 'at': stored(_dt(s.get('at'))) if s.get('at') else None,
                            'launch': jsonio.read_json(s['file']) if s.get('file') else None, 'self': jsonio.read_json(s['selfFile']) if s.get('selfFile') else None})
    rec['agents'] = [{'agent': b.get('agent'), 'run': b.get('run'), 'session': b.get('session'), 'board': b['_file'], 'confirmed': False} for b in live]
    with locks.locked(pf):
        if (jsonio.read_json(pf) or {}).get('state') != 'resumed':   # a relaunch meanwhile released it
            jsonio.write_state(pf, rec)
    out = list(closed)
    out.append(f"PAUSE sent to {len(live)} agent(s){' (' + ', '.join(b['agent'] for b in live) + ')' if live else ''}; {len(runs)} run(s) marked paused{': ' + ', '.join(str(s.get('run')) for s in runs) if runs else ''}; "
               f"{len(builds)} build(s) / test(s) stopped{' (' + '; '.join(builds) + ')' if builds else ''}")
    if wait_given:
        out.append(f'waiting up to {wait} min for each to leave at a checkpoint')
        return out + complete_pause(pf, wait), 0
    supervise_report.background_call(f'pause-finish {osp.splitext(osp.basename(pf))[0]}', kit_cmd_text('orch'), ['pause', '-Finish', pf, '-Wait', f'{wait:g}'])
    out += [f"STOP THE WORKFLOW: {s.get('run')} ({s.get('runId') or 'run id never recorded: bossy.py recover finds it'}) keeps starting new agents under a pause: stop it now (TaskStop on its workflow task / the Workflow tool's stop); resume relaunches it"
            for s in runs]   # a pause reaches agents, never the workflow script that spawns them (/testy started new testers under a pause)
    out.append(f'PAUSING: agents stop at their next step boundary (up to {wait:g} min; builds and tests were stopped, a git or MR call finishes first); local env stops after that')
    out.append(f'check: bossy.py pause -Status (says when it is safe to power off); record: {pf}')
    return out, 0


def journal_finished(d, leaf, quiet_min=2.0):
    """Return True if a workflow journal ended or its final step returned with no active steps."""
    from crafty.lib import supervise_report
    j = osp.join(str(d or ''), 'journal.jsonl')
    if not d or not osp.isfile(j) or (time.time() - osp.getmtime(j)) / 60 < quiet_min:
        return False
    ev = list(jsonio.read_jsonl(j))
    if any(e.get('type') in ('finished', 'completed', 'done') for e in ev):
        return True
    st = [e for e in ev if e.get('type') == 'started']
    res = [e.get('agentId') for e in ev if e.get('type') == 'result']
    wf = osp.join(paths.KIT_DIR, 'workflows', str(leaf or ''))
    if not st or not leaf or not osp.isfile(wf) or st[-1].get('agentId') not in res or list(supervise_report.running_now(st, res) or []):
        return False
    phases = re.findall(r"phase\('(\w+)'\)", jsonio.read_text(wf) or '')
    return bool(phases) and str(st[-1].get('phase')) == phases[-1]


def close_finished_runs(hours=168):
    """open launch records whose journal finished -> completed."""
    from _kit import status
    wfs = list(status.workflow_dirs())
    now = stored()
    out = []
    from bossy.lib import launch, recover
    for s in launch.stopped_runs(hours=hours, raw=True):
        sj = jsonio.read_json(s['selfFile']) if not s.get('runId') and s.get('selfFile') else None
        sj = sj or {}
        rx = re.compile(re.escape(f"launch -Self -Script {s.get('leaf')} -Run '{s.get('run')}' ") + f".*-Fnv {re.escape(str(sj.get('fnv') or ''))}")
        wf = None
        if s.get('runId'):
            wf = next((w for w in wfs if osp.basename(str(w)) == s['runId']), None)
        elif sj.get('wfDir') and sj.get('fnv'):
            for w in wfs:
                if _norm_path(w) == _norm_path(str(sj['wfDir'])) and any(rx.search(jsonio.read_text(a) or '') for a in glob.glob(osp.join(glob.escape(str(w)), 'agent-*.jsonl'))):
                    wf = w
                    break
        hl = sum(1 for x in (s.get('record'), sj) if x and util.holder_alive(x) is True)
        if not wf or not journal_finished(str(wf), s.get('leaf'), 10 if hl else 2):
            continue
        fs = [f for f in (s.get('file'), s.get('selfFile')) if f]
        recover.set_launch_field(fs, 'completed', now)
        for f in fs:   # its own Learn phase ran
            if not (jsonio.read_json(f) or {}).get('learned'):
                recover.set_launch_field([f], 'learned', f'{now} (finished: journal)')
        out.append(f"closed finished run {s.get('run')} ({osp.basename(str(wf))}): its journal ended at the last phase")
    return out


def pause_job(pf):
    """Check liveness and log tail of the background pause finisher job."""
    b = osp.join(paths.kit_path('background', create=True), paths.slug(f'pause-finish {osp.splitext(osp.basename(pf))[0]}'))
    j = jsonio.read_json(f'{b}.json') or {}
    return {'log': f'{b}.out', 'live': bool(j and proc.pid_alive(j.get('pid'), j.get('start') or None))}


def close_stale_pauses(hours=24):
    """an open pause nobody needs -> resumed (old, no run to resume, session and finisher gone). An agent
    joining under a pause never ends it (kitty-faults-10: two owner pauses closed that way); only bossy.py resume does."""
    now = util.now()
    out = []
    for p in _json_files(paths.kit_path('pauses')):
        if p.get('state') not in ('paused', 'pausing') or not p.get('at'):
            continue
        at = _dt(p['at'])
        if not at:
            continue
        why = None
        age = (now - at).total_seconds() / 3600
        fin_live = p.get('finisher') and proc.pid_alive(p['finisher'])
        if age >= hours and not p.get('runs') and util.holder_alive(p) is not True and not pause_job(p['_file'])['live'] and not fin_live:
            why = f'{int(age)} h old, its session and finisher gone, no run to resume'
        if not why:
            continue
        f = p['_file']
        with locks.locked(f):
            j = jsonio.read_json(f) or {}
            if j.get('state') in ('paused', 'pausing'):
                j['state'], j['resumedAt'] = 'resumed', stored()
                j['releasedBy'] = [x for x in j.get('releasedBy') or [] if x] + [f'stale: {why}']
                jsonio.write_atomic(f, json.dumps(j, indent=2, ensure_ascii=False))
        out.append(f"closed pause {osp.basename(f)} ({p.get('reason')}): {why}")
    return out


def _board(a):
    return jsonio.read_json(a.get('board')) if a.get('board') else None


def pause_open(rec):
    """Return pause record agent entries still on the board with a live holder."""
    return [a for a in rec.get('agents') or [] if (lambda e: e and e.get('status') != 'left' and util.holder_alive(e) is not False)(_board(a))]


def pause_stopped(rec):
    """Format summary line for agents that left with status paused."""
    return [a for a in rec.get('agents') or [] if (lambda e: e and e.get('status') == 'left' and e.get('paused'))(_board(a))]


def pause_count(rec, opn):
    """Format pause confirmation counts and remaining open/workflow lines."""
    st = pause_stopped(rec)
    sts, ops = {a.get('session') for a in st}, {a.get('session') for a in opn}
    gone = [a for a in rec.get('agents') or [] if a.get('session') not in sts and a.get('session') not in ops]
    out = [f"{len(st)} of {len(rec.get('agents') or [])} agent(s) stopped (left the board paused)" +
           (f"; gone without a pause (workflow killed or crashed): {', '.join(str(a.get('agent')) for a in gone)} (resume starts them at their last checkpoint)" if gone else '')]
    wf = list(dict.fromkeys(a['run'] for a in opn if a.get('run')))
    if wf:
        out.append(f"a workflow you stopped keeps its rows working: python -X utf8 {kit_cmd_text('orch')} board leave -Run <run> -Status stopped ({', '.join(wf)})")
    return out


def pause_safe(a, at):
    """Verify an unconfirmed paused agent is safe to power off (recent checkpoint, clean worktrees, no builds or local-env leases)."""
    ck = util.checkpoint(a.get('agent'), str(a.get('run') or ''))
    up, at = _dt((ck or {}).get('updated')), _dt(at) if at else None
    if not ck or ck.get('done') or not up or (at and up < at):
        return False
    b = _board(a) or {}
    wts = list(dict.fromkeys(w for w in list(ck.get('worktrees') or []) + list(b.get('worktrees') or []) if re.search(r'[\\/]', str(w)) and osp.isdir(str(w))))
    if not wts or agent_builds(a.get('agent'), wts):
        return False
    if any(f'"{a.get("agent")}"' in (jsonio.read_text(f) or '') for f in glob.glob(osp.join(glob.escape(paths.kit_path('localenv')), '*.json'))):
        return False
    from bossy.lib import recover
    wt_state = recover.wt_state
    for d in wts:
        r = proc.run_exe('git', ['-C', d, 'rev-parse', '--absolute-git-dir'], 30)
        gd = r.out.strip() if not r.code else ''
        if (wt_state(d) or {}).get('dirty') or (gd and any(osp.exists(osp.join(gd, x)) for x in ('index.lock', 'rebase-merge', 'rebase-apply', 'MERGE_HEAD', 'CHERRY_PICK_HEAD'))):
            return False
    return True


def complete_pause(pf, wait):
    """Wait for agents to stop safely, run stop-learn, stop local env, and transition pause state to paused unless resumed."""
    from bossy.lib import hooks
    rec = jsonio.read_json(pf) or {}
    resumed = lambda: (jsonio.read_json(pf) or {}).get('state') == 'resumed'
    from _kit.os_ import wait_change
    seen = {}

    def settled():   # every agent left or safe, or a resume: the pause file or a checkpoint changing wakes it
        seen['opn'] = pause_open(rec)
        return not [a for a in seen['opn'] if not pause_safe(a, rec.get('at'))] or resumed()
    dirs = {osp.dirname(pf)} | {osp.dirname(paths.checkpoint_file(str(a.get('agent') or ''), str(a.get('run') or ''))) for a in rec.get('agents') or []}
    # poll-ok: the 15 s backstop: the shared board folder wakes on every beat; a build ending or a worktree turning clean has no event
    wait_change(settled, sorted(x for x in dirs if osp.isdir(x)), 60 * float(wait), 15, backstop=15, min_gap=2)
    opn = seen.get('opn') or []
    if resumed():
        return [f'pause {pf} was resumed meanwhile: nothing stopped']
    out = []
    for s in rec.get('runs') or []:
        out += stop_learn({k: s.get(k) for k in ('run', 'leaf', 'runId', 'file', 'selfFile', 'at')}, 'pause')
    count, stopped = pause_count(rec, opn), pause_stopped(rec)
    sts = {a.get('session') for a in stopped}
    from bossy.lib import recover
    wt_state = recover.wt_state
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
    with locks.locked(pf):   # only this finisher's fields onto the current record
        cur = jsonio.read_json(pf) or {}
        if cur.get('state') != 'resumed':
            cur.update(state='paused', finishedAt=stored(), notes=hk, agents=rec.get('agents') or [])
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
    """the newest open pause: who still works, safe to power off -> (lines, exit code 0 safe | 1 not yet)."""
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


# ---- moved: the page HTML and page assets now in dash_page.py, loaded on first use (no import cycle)
_MOVED = {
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
