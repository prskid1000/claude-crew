"""The local env in bossy.py supervise (port of bossy/lib/localenv_supervise.py): env rows, owner holds, STALE LAYER drops,
RESTART LOOP, TRAIN STALLED, UNKNOWN port owners, ERROR SPIKE, status waits, CPU per service. Everything is read from envy
status -Json (never the env's state files) except the controller beat (status waits) and the services' pids (cpu groups).
Hooks (bossy.lib.hooks): supervise_prefetch_local_env, supervise_guard_local_env, supervise_flags_local_env (sw = the Sweep: now,
state, within, deadline), cpu_groups_local_env, status_wait_local_env (status rows).
Usage: imported by the hooks, no CLI. Exit codes: none (library).
Sections: L20-63 helpers · L66-143 logs · L146-199 rows · L202-288 spike · L291-628 status · L631-650 waits · L653-666 cpu
"""
import contextlib, datetime, json, os, re, socket, subprocess, time
import os.path as osp

from _kit import config, jsonio, locks, log, paths, proc
from bossy.lib import util
from bossy.lib.storage import stamp
from bossy.lib.util import fparam

MB = 1024 ** 2


# ---- helpers: the sweep's clock, budget and section gate
def _now(sw):
    t = getattr(sw, 'now', None)
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc) if isinstance(t, (int, float)) else (t or util.now())


def _left(sw):
    """Left: seconds of the sweep's budget left (no sweep: 120)."""
    d = getattr(sw, 'deadline', None)
    return max(1.0, d - time.time()) if d else 120.0


def _within(sw, name):
    """Within: the sweep still has budget for this optional part."""
    fn = getattr(sw, 'within', None)
    return fn(name) if callable(fn) else True


def _local():
    return proc.kit_entry('envy').replace('\\', '/')   # printed for Bash: backslashes vanish there


def _bossy():
    return proc.kit_entry('bossy').replace('\\', '/')


def _has_local():
    return osp.exists(_local()) or osp.exists(osp.join(paths.KITLIB, 'envy', 'envy.py'))


def _watch(what, action):
    return {'level': 'WATCH', 'what': what, 'action': action}


def _json_list(text):
    try:
        v = json.loads(str(text or ''))
    except ValueError:
        return []
    return v if isinstance(v, list) else [v] if isinstance(v, dict) else []


def _at(v):
    return util.parse_at(v)


# ---- logs: new error lines per log, their classes (generic defaults; localEnv.logClasses.<class> replaces one)
LOG_CLASSES = {
    'expected': r'(?i)\bbad[ .]request\b|\bnot[ .]found\b|\bvalidation\b|\b(status|HTTP/\S+)\W+4\d\d\b',
    'startup': r'(?i)failed to start|\b(start(up)?|boot|run) failed\b|could not start',
    'connection': r'(?i)connection refused|ECONNREFUSED|ConnectException|UnknownHostException|could not connect|connection (timed out|reset)',
    '5xx': r'(?i)\b(status|HTTP/\S+)\W+5\d\d\b',
}


def log_classes():
    c = dict(LOG_CLASSES)
    for k in c:
        v = config.setting(f'localEnv.logClasses.{k}', None)
        if v:
            c[k] = str(v)
    return c


def _rx(p):
    """A .NET pattern with a leading (?i) used inside an alternation: Python wants the flag once, at the start."""
    flags = re.I if '(?i)' in p else 0
    return re.compile(p.replace('(?i)', ''), flags)


ERR_RX = re.compile(r'\b(ERROR|FATAL)\b|Exception\b|Traceback|^\s*\w*Error:|(?i:\b(status|HTTP/\S+)\W+5\d\d\b)')


def log_errors(files, sizes):
    """Inspect each service log for new error lines since the last byte offset (from 0 on rotation, capped at 1 MB)."""
    sizes = sizes or {}
    first = all(k.startswith('pending ') for k in sizes)   # nothing read yet: old lines are not news; later a new log is read from its start
    c = log_classes()
    for x in files:
        try:
            full, ln = osp.abspath(x), osp.getsize(x)
        except OSError:
            continue
        frm = int(sizes.get(full) or 0)
        if full not in sizes:
            frm = ln if first else 0
        elif frm > ln:
            frm = 0
        frm = max(frm, ln - MB)
        new = ''
        if ln > frm:
            with open(full, 'rb') as fh:
                fh.seek(frm)
                new = fh.read().decode('utf-8', 'replace')
        hits = [h for h in re.split(r'\r?\n', new) if ERR_RX.search(h)]
        other = _rx(f"{c['startup']}|{c['connection']}|{c['5xx']}")
        real = [h for h in hits if not _rx(c['expected']).search(h) or other.search(h)]
        yield {'path': full, 'size': ln, 'expected': len(hits) - len(real), 'lines': real, **log_class(real, hits)}


def log_class(real, hits=()):
    """Classify error lines into count, class, first line, and dependency endpoint."""
    c = log_classes()
    cls = next((k for k in ('startup', 'connection', '5xx') if any(_rx(c[k]).search(r) for r in real)), None)
    top = next((r for r in real if _rx(c[cls]).search(r)), None) if cls else real[0] if real else (list(hits) or [None])[0]
    cl = next((r for r in real if _rx(c['connection']).search(r)), None)   # the address after the connection words, never a log timestamp
    dep = None
    if cl:
        m = re.search(r'(?:' + c['connection'].replace('(?i)', '') + r').*?\b(?P<h>localhost|\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z][\w-]*(?:\.[\w-]+)*):(?P<p>\d{2,5})\b', cl, re.I)
        if m:
            dep = f"{m['h']}:{m['p']}"
    return {'errors': len(real), 'cls': cls or 'error', 'first': str(top or '').strip(), 'dep': dep}


def error_signature(line):
    """Normalize a log error signature by stripping timestamps, threads, ids, numbers, and quoted literals."""
    t = re.sub(r'^\W*\d{4}-\d\d-\d\d[T ][\d:.,]+\S*\s*', '', line)
    t = re.sub(r'\[[^\]]*\]', '', t)
    t = re.sub(r'(?i)\b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\b', '<id>', t)
    t = re.sub(r'=\S+', '=<v>', t)
    t = re.sub(r'(?i)\b0x[0-9a-f]+\b|\d+', '#', t)
    t = re.sub(r'(["\']).*?\1', '<v>', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t[:100]


# ---- rows: env rows (pure on status -Json): up services + holders; a down one only while a lease / hold needs it
def env_rows(envs, now):
    """Return deduplicated local env resource rows, flags, and owner lines."""
    rows, fl, own, up = [], [], [], {}
    pd_min = fparam('localEnv.plannedDownActMinutes')
    hold_watch = fparam('localEnv.holdWatchMinutes')
    for ev in (e for e in envs if e.get('env') and e.get('services')):
        holders = [h for h in (ev.get('leases') or []) + (ev.get('holds') or []) if h]
        down = [s for s in ev['services'] if not re.match(r'^(up|waiting)', str(s.get('state') or '')) and any(s.get('service') in (h.get('services') or []) for h in holders)]
        for sv in (s for s in ev['services'] if re.match(r'^up', str(s.get('state') or ''))):
            hl = [h for h in holders if sv.get('service') in (h.get('services') or [])]
            gls = sorted(h['graceLeft'] for h in hl if h.get('graceLeft') is not None)
            key = f"{sv['service']}:{sv['port']}" if sv.get('port') else f"{ev['env']}/{sv['service']}"
            u = up.setdefault(key, {'svc': sv['service'], 'envs': [], 'who': [], 'gl': [], 'gb': 0.0, 'ext': False, 'port': sv.get('port')})
            u['envs'].append(ev['env'])
            u['ext'] = u['ext'] or 'external' in str(sv.get('state'))
            u['who'] += [h.get('agent') or h.get('who') for h in hl]
            u['gl'] += gls[:1]
            u['gb'] = max(float(u['gb']), float(sv.get('gb') or 0))
            why = list(sv.get('need') or [])
            h1 = next((h for h in (ev.get('holds') or []) if sv['service'] in (h.get('services') or []) and h.get('at') and (now - _at(h['at'])).total_seconds() / 60 >= hold_watch), None)
            if h1 and why and not [w for w in why if not str(w).startswith('hold:')]:
                fl.append(_watch(f"{ev['env']} {sv['service']} kept up only by {h1.get('who')}'s hold for {int((now - _at(h1['at'])).total_seconds() / 60)} min (no lease)",
                                 f"Done with it: python -X utf8 {_local()} unhold -Env {ev['env']} -Agent {h1.get('who')}"))
        for h in (h for h in (ev.get('holds') or []) if h.get('owner')):
            own.append(f"owner hold {ev['env']} [{','.join(h.get('services') or [])}] until {h.get('until')} (unhold -Env {ev['env']} -Agent {h.get('who')} when done)")
        # K20n: a down service a live (not grace) holder needs flags; a planned stop (why idle...) restarts on demand: WATCH until
        # a holder has used the lane for localEnv.plannedDownActMinutes with it still down
        for d1 in (d for d in down if not str(d.get('state') or '').startswith('start')):
            lho = [h for h in holders if h.get('graceLeft') is None and d1.get('service') in (h.get('services') or [])]
            lh = list(dict.fromkeys(h.get('agent') or h.get('who') for h in lho))
            planned = str(d1.get('why') or '').startswith('idle')
            stale = any(h.get('ageMin') is not None and float(h['ageMin']) >= pd_min and h.get('usedMinAgo') is not None and float(h['usedMinAgo']) <= pd_min for h in lho)
            lvl = 'WATCH' if d1.get('state') == 'blocked' or (planned and not stale) else 'ACT'
            if lh:
                act = (f"Nothing to do: it starts on its holder's next use (ACT if still down after {util._num(pd_min)} min of use)" if lvl == 'WATCH' and planned else
                       f"kitty kind env: python -X utf8 {_local()} logs -Env {ev['env']} -Service {d1['service']}, then restart -Env {ev['env']} -Services {d1['service']}")
                wy = f" ({d1['why']})" if d1.get('why') else ''
                fl.append({'level': lvl, 'what': f"SERVICE DOWN: {ev['env']} {d1['service']} is {d1.get('state')}{wy} while {', '.join(lh)} hold{'s' if len(lh) == 1 else ''} it", 'action': act})
        if down:
            by = []
            for d in down:
                w = str(d.get('why') or '')
                b = 'memory' if re.search(r'memory|RAM', w, re.I) else w[:30] if w else d.get('state')
                if b not in by:
                    by.append(b)
            rows.append({'kind': 'env', 'name': f"{ev['env']} · {' · '.join(d['service'] for d in down)} (down)", 'by': ', '.join(map(str, by)), 'gb': 0})
    ur = []
    for u in up.values():
        g = sorted(u['gl'])[0] if u['gl'] else None
        ur.append({'kind': 'env', 'name': f"{u['svc']} ({', '.join(u['envs'])})" if len(u['envs']) > 1 else f"{u['envs'][0]} · {u['svc']}",
                   'by': ', '.join(dict.fromkeys(str(w) for w in u['who'])) + (f' (grace {util._num(g)} min)' if g is not None else ''),
                   'gb': u['gb'], 'shared': u['ext'] or len(u['envs']) > 1, 'port': u['port']})   # shared: always on, never an orphan
    return {'rows': ur + rows, 'flags': fl, 'owner': own}


# ---- spike: ERROR SPIKE flags
def retry_due(key):
    """True once per localEnv.retryEveryMinutes per key, the try stamped in localenv-retries.json (an auto restart's window)."""
    rf, every = osp.join(paths.kit_path('cache', create=True), 'localenv-retries.json'), fparam('localEnv.retryEveryMinutes', 60)
    with locks.locked(rf):
        tried = jsonio.read_json(rf)
        tried = {k: v for k, v in (tried.items() if isinstance(tried, dict) else ()) if _at(v) and (util.now() - _at(v)).total_seconds() / 60 < every}
        if key in tried:
            return False
        tried[key] = stamp()
        jsonio.write_atomic(rf, json.dumps(tried, indent=2))
    return True


def _answers(dep):
    h, p = dep.split(':')
    try:
        with socket.create_connection((h, int(p)), timeout=1):
            return True
    except OSError:
        return False


def _product(env):
    """The env a lane copies: its group (rm-falcon -> rm); unknown: its name without an end number."""
    from envy.lib import config as envs
    try:
        g = envs.get_env_cfg(env).get('group')
    except Exception:   # noqa: BLE001 (no localEnv config here)
        g = ''
    return str(g or re.sub(r'\d+$', '', env))


def _is_up(ev, svc):
    return any(s.get('service') == svc and str(s.get('state') or '').startswith('up') for s in ev.get('services') or [])


def _restart(ev, svc, dep, sw=None):
    r = proc.kit_cmd('envy', 'restart', '-Env', ev['env'], '-Services', svc, '-Agent', 'supervise', timeout=min(120.0, _left(sw)))
    return {'level': 'ACT' if r.code else 'INFO', 'what': f"{'ERROR SPIKE' if r.code else 'auto-fixed'}: {ev['env']} {svc} (release r{ev.get('release')}) failed to start while {dep} was down; it is up now: restarted once"
            + (f' - FAILED: {str(r.out).strip()}' if r.code else ''), 'action': f"python -X utf8 {_local()} logs -Env {ev['env']} -Service {svc}"}


def spike_flag(lg, envs, auto_fix=False, known=(), sw=None):
    """Classify new log error spike into None, ACT (startup/connection/5xx), or WATCH (restarts recovered dependencies under auto_fix)."""
    base = osp.splitext(osp.basename(lg['path']))[0]
    ev = next(iter(sorted((e for e in envs if e.get('env') and base.startswith(f"{e['env']}-")), key=lambda e: -len(str(e['env'])))), None)
    svc = base[len(str(ev['env'])) + 1:] if ev else base
    where = f"{ev['env']} {svc} (release r{ev.get('release')})" if ev else lg['path']

    def sig(x):
        return f"noise:{ev['env'] if ev else base}:{error_signature(x)}"
    # expected on a local env:localEnv.expectedErrors and localEnv.envs.<env>.expectedErrors (a lane uses its env's)
    be = '' if not ev else str(ev['env']) if config.setting(f"localEnv.envs.{ev['env']}", None) is not None else _product(str(ev['env']))
    exp = [x for x in list(config.setting('localEnv.expectedErrors', []) or []) + (list(config.setting(f'localEnv.envs.{be}.expectedErrors', []) or []) if be else []) if x]

    def keep(x):
        if sig(x) in known:
            return False
        for p in exp:
            try:
                if re.search(p, x):
                    return False
            except re.error:
                pass
        return True
    if (known or exp) and lg.get('lines'):
        kl = [x for x in lg['lines'] if keep(x)]
        lg = {'path': lg['path'], 'expected': lg['expected'], 'lines': kl, **log_class(kl)}
    cnt = lg['errors'] + (0 if ev and ev.get('leases') else lg['expected'])   # 4xx with nobody testing: someone else's calls
    if cnt <= 0:
        return None
    who = f"{ev['env']} {svc}" if ev else base
    first = re.sub(r'\s+', ' ', str(lg['first'])).strip()
    cells = {'kind': 'ERROR SPIKE', 'who': who, 'problem': f"{cnt} new error line{'s' if cnt != 1 else ''} in {who} log", 'next': f"{lg['cls']}: {first[:60]}",
             'refs': list(dict.fromkeys(sig(x) for x in (lg.get('lines') or [])[:200]))}
    if lg['cls'] == 'error':
        return {'level': 'WATCH', 'what': f"ERROR SPIKE: {cnt} new error line(s) in {lg['path']}", 'action': f"first: {lg['first']}", **cells}
    if lg['cls'] == 'startup' and lg.get('dep') and ev:
        up = _answers(lg['dep'])
        if up and auto_fix and not _is_up(ev, svc) and retry_due(key := f"pending {ev['env']}/{svc}"):   # once per service per window; a service that runs is somebody's
            return {**_restart(ev, svc, lg['dep'], sw), 'restarted': key}
        if not up:
            return {'level': 'ACT', 'pending': f"{ev['env']}/{svc}", 'dep': lg['dep'], 'what': f"ERROR SPIKE: {where} failed to start: {lg['dep']} is down: {lg['first']}", 'action': f"Bring {lg['dep']} up; the server's next sweep restarts {svc} once.",
                    'kind': cells['kind'], 'who': cells['who'], 'problem': f"{svc} failed to start: {lg['dep']} is down", 'next': f"bring {lg['dep']} up"}
    return {'level': 'ACT', 'what': f"ERROR SPIKE: {where}, {cnt} new error line(s), {lg['cls']}: {lg['first']}",
            'action': f"python -X utf8 {_local()} logs -Env {ev['env'] if ev else '<env>'} -Service {svc}; a branch layer in that release caused it -> its agent (board msg), else kitty kind env", **cells}


# ---- status: envy status -Json, cached by what it reads; prefetched at sweep start
def env_status_err(le):
    """Return the failure/timeout reason from an env `status -Json` run, or None when healthy or unconfigured."""
    if not le.code and not le.timed_out:
        return None
    d = paths.kit_path('localenv')
    if not (osp.isdir(d) and any(f.endswith('.json') for f in os.listdir(d))):
        return None
    if le.timed_out:
        return 'timed out'
    first = next((x for x in f'{le.err}{le.out}'.splitlines() if x.strip()), '')
    return f'exit {le.code}: {first}'


def env_status_key():
    """status -Json runs again only when what it reads changed (state files minus clocks, live pids, config)."""
    import psutil
    ids = set(psutil.pids())
    parts = []
    d = paths.kit_path('localenv')
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if not re.fullmatch(r'[^.]+\.json', f):
            continue
        p = osp.join(d, f)
        t = jsonio.read_text(p)
        if t is None:   # unreadable now (a writer holds it) or removed since listdir
            try:
                t = f'unread {osp.getsize(p)} {osp.getmtime(p)}'
            except OSError:
                continue
        parts.append(f + '|' + re.sub(r'"(seen|lastUse|lastNeed|beat|gb|peakGB)":\s*("[^"]*"|[-\d.eE+]+|null)', '', t))
        parts += [f'|{m}={int(int(m) in ids)}' for m in re.findall(r'"(?:pid|waitPid)":\s*(\d+)', t)]
    for x in (config.conf().config_file, _local()):
        if x and osp.exists(x):
            parts.append(f'|{x}={int(osp.getmtime(x) * 1e7)}')
    return paths.hash_text(''.join(parts))


_RUN = None      # $script:KitEnvStatusRun: {key, out} cached or {key, h} a started child
_STATUS = None   # $script:KitEnvStatus / Err: the guard hook's read, for the flags hook
_STATUS_ERR = None


def _status_args():
    return [proc.python_exe(), '-X', 'utf8', _local(), 'status', '-Json']


def supervise_prefetch_local_env():
    """the cached answer, or the child started now (read by the guard hook)."""
    global _RUN
    _RUN = None
    if not _has_local():
        return None
    key = env_status_key()
    c = jsonio.read_json(osp.join(paths.kit_path('cache', create=True), 'localenv-status.json'))
    if isinstance(c, dict) and c.get('key') == key and str(c.get('out') or '').strip() and (util.minutes_since(c.get('at')) or 1e9) < fparam('localEnv.statusCacheMinutes', 10):
        _RUN = {'key': key, 'out': str(c['out'])}
        return None
    try:
        a = _status_args()
        exe = proc.which(a[0]) or a[0]
        h = subprocess.Popen([exe, *a[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
    except OSError:
        h = None
    _RUN = {'key': key, 'h': h}
    return None


def read_env_status(sw=None):
    """envy status -> proc.ExeResult; no prefetch (tests, a guard hook run alone): inline, uncached."""
    global _RUN
    r, _RUN = _RUN, None
    if r and r.get('out'):
        return proc.ExeResult(0, r['out'], '')
    if not r or not r.get('h'):
        return proc.kit_cmd('envy', 'status', '-Json', timeout=min(30.0, _left(sw)))
    h = r['h']
    try:
        out, err = h.communicate(timeout=min(30.0, _left(sw)))
        le = proc.ExeResult(h.returncode, (out or '').rstrip('\r\n'), (err or '').rstrip('\r\n'))
    except subprocess.TimeoutExpired:
        proc.kill_tree(h.pid)
        with contextlib.suppress(subprocess.TimeoutExpired):   # a left-over child may hold the pipe
            h.communicate(timeout=5)   # param-ok: hang bound
        le = proc.ExeResult(-1, '', 'status -Json timed out', True)
    if not le.code and not le.timed_out and le.out.strip():
        jsonio.write_atomic(osp.join(paths.kit_path('cache', create=True), 'localenv-status.json'), json.dumps({'key': r['key'], 'at': stamp(), 'out': le.out}, separators=(',', ':')))
    return le


def supervise_guard_local_env(auto_fix=False, sw=None):
    """the env rows early, among the machine guards (a sweep out of budget later still lists RAM)."""
    global _STATUS, _STATUS_ERR
    if not _has_local():
        return None
    le = read_env_status(sw)
    _STATUS, _STATUS_ERR = _json_list(le.out), env_status_err(le)
    return env_rows(_STATUS, _now(sw))['rows']


def dep_source_flags():
    """Return flags for missing configured dependency sources or unconfigured `_deps-*` folders."""
    out = []
    for rc in config.value('repos', []) or []:
        lb = rc.get('linkFromByTarget') or {}
        vals = [lb[t] for t in lb] if isinstance(lb, dict) else []
        srcs = sorted({str(x) for v in vals + [rc.get('linkFrom')] for x in (v if isinstance(v, list) else [v]) if x})   # a path or a list
        for src in (s for s in srcs if not osp.exists(s)):
            out.append(_watch(f"DEP SOURCE MISSING: {rc.get('name')} {src} (kit.local.json repos[].linkFrom / linkFromByTarget): wt new of that target fails",
                              'create it (git worktree add --detach <path> origin/<target> + frozen-lockfile install) or fix kit.local.json; envy.py doctor names the lanes it blocks'))
    from crafty.lib import wt_pool
    for o in wt_pool.dep_stores_unnamed():
        out.append(_watch(f'DEP STORE UNNAMED: {wt_pool.format_dep_store(o)}', 'Name it in kit.local.json repos[].linkFromByTarget (crafty configuration.md "Dependency stores"): worktrees link into it, never delete it.'
                          if o.get('links') else 'Nothing names or links it: name it in kit.local.json, or delete it by hand when no run is live.'))
    return out


def _background(name, skill, a, out):
    """the last finished run's lines, a fresh run behind; [] while a run is still going. The launcher's own WATCH lines (hung, failed) go to out."""
    from bossy.lib import supervise_report
    ls = [str(x) for x in (supervise_report.background_call(name, proc.kit_entry(skill), a) or [])]
    out += [_watch(x[6:], supervise_report.BACK_AGAIN) for x in ls if x.startswith('WATCH background ')]
    return [x for x in ls if not x.startswith('WATCH background ')]


def _known(sw):
    st = getattr(sw, 'state', None) or {}
    return [k for k in (st.get('known') or {}) if str(k).startswith('noise:')]


def mem_restarts(envs, sw, auto_fix, free_gb=None, restart=None):
    """AF-MEMSVC: a service a holder needs, down for memory, is restarted once per localEnv.retryEveryMinutes (localenv-retries.json)
    when free RAM covers the keep-free floor plus its GB -> INFO auto-fixed, or ACT when the restart fails."""
    if not auto_fix or not _within(sw, 'memory restarts'):
        return []
    if free_gb is None:
        import psutil
        free_gb = psutil.virtual_memory().available / 2 ** 30
    keep = float(getattr(sw, 'keep_free', 0) or config.setting('gate.keepFreeGB', 6) or 6)   # sec_memory did not run: the gate's floor
    restart = restart or (lambda env, svc: proc.kit_cmd('envy', 'restart', '-Env', env, '-Services', svc, '-Agent', 'supervise', timeout=min(120.0, _left(sw))))
    out = []
    for ev in envs or []:
        holders = [h for h in (ev.get('leases') or []) + (ev.get('holds') or []) if h and h.get('graceLeft') is None]   # a lease in grace needs nothing
        for s in ev.get('services') or []:
            svc, key, gb = s.get('service'), f"mem:{ev.get('env')}/{s.get('service')}", float(s.get('gb') or 0)
            if (re.match(r'^(up|waiting|start)', str(s.get('state') or '')) or not re.search(r'memory|RAM', str(s.get('why') or ''), re.I)
                    or not any(svc in (h.get('services') or []) for h in holders) or free_gb < keep + gb or not retry_due(key)):
                continue
            r = restart(ev['env'], svc)
            free_gb -= gb
            out.append({'level': 'ACT' if r.code else 'INFO', 'what': f"{'SERVICE DOWN' if r.code else 'auto-fixed'}: {ev['env']} {svc} was down for memory; "
                        f"{free_gb + gb:.1f} GB free now: restarted once" + (f' - FAILED: {str(r.out).strip()[:200]}' if r.code else ''),
                        'action': f"python -X utf8 {_local()} logs -Env {ev['env']} -Service {svc}" if r.code else 'Nothing to do.'})
    return out


def drop_restarted(flags, mr):
    """Drop the SERVICE DOWN flags of services mem_restarts brought back (INFO rows); a failed restart (ACT) keeps its flag."""
    fixed = [m['what'].split(' was down')[0].split(': ', 1)[1] for m in mr if m['level'] == 'INFO']   # '<env> <svc>'
    return [f for f in flags if not any(str(f.get('what') or '').startswith(f'SERVICE DOWN: {k} ') for k in fixed)]


def supervise_flags_local_env(auto_fix=False, sw=None):
    """Audit localenv health (stale layers, lane names, trains, marks, seed, pressure, data growth, unknown ports, error spikes)."""
    global _STATUS, _STATUS_ERR
    if not _has_local():
        return None
    now, out = _now(sw), []
    out += dep_source_flags()
    led = paths.kit_path('localenv')
    has_env = osp.isdir(led) and any(f.endswith('.json') for f in os.listdir(led))
    # layers merged into the target, gone from origin or with no live holder past the grace: -AutoFix drops them, else WATCH
    if has_env and _within(sw, 'stale layers'):
        da = ['drop', '-Stale'] + ([] if auto_fix else ['-DryRun'])
        for ln in _background(f"envy.py {' '.join(da)}", 'envy', da, out):
            if re.match(r'^\[[^\]]+\] (drop|stale) ', ln):
                out.append({'level': 'INFO', 'what': f'auto-fixed: {ln}', 'action': 'Nothing to do.'} if auto_fix else _watch(f'STALE LAYER: {ln}', "The server's sweep drops it (envy.py drop -Stale)."))
    # old lane names (localenv-<lane>-<repo> worktrees): moved once their lane is idle (envy lanes -Migrate -LanesOnly, background)
    wr0 = (list(config.conf().worktree_roots or []) or [None])[0]
    if wr0 and osp.isdir(wr0) and any(e.is_dir() and e.name.startswith('localenv-') for e in os.scandir(wr0)) and _within(sw, 'lane names'):
        for ln in _background('envy.py lanes -Migrate -LanesOnly', 'envy', ['lanes', '-Migrate', '-LanesOnly'], out):
            if re.match(r'^(moved|renamed|deleted|kept) ', ln):
                out.append({'info': f'LANE NAMES: {ln}'} if ln.startswith('kept ') else {'level': 'INFO', 'what': f'auto-fixed: {ln}', 'action': 'Nothing to do.'})
    early = _STATUS is not None   # the guard hook read status this round: its rows are out
    if early:
        envs, se = _STATUS, _STATUS_ERR
    else:
        le = read_env_status(sw)
        envs, se = _json_list(le.out), env_status_err(le)
    _STATUS = _STATUS_ERR = None
    er = env_rows(envs, now)
    if se:
        out.append(_watch(f'LOCAL ENV STATUS unread this sweep: {se} (down services cannot flag)', f'python -X utf8 {_local()} status; slow or failing: kitty kind env'))
    if not early:
        out += er['rows']
    mr = mem_restarts(envs, sw, auto_fix)
    out += drop_restarted(er['flags'], mr) + [{'info': o} for o in er['owner']] + mr
    cf = osp.join(paths.kit_path('cache', create=True), 'localenv-supervise.json')
    last, whole = _kept(cf)
    seen = dict(last) if se else {}   # status unread: what was flagged stays flagged
    wait_min, stuck_min = fparam('localEnv.trainWaitFlagMinutes'), fparam('supervise.stuckMinutes')
    for ev in envs:   # all from status -Json: never the env's state files
        e = ev.get('env')
        for s in (s for s in ev.get('services') or [] if s.get('waitMin') is not None and int(s['waitMin']) >= stuck_min):
            ls = ', '.join(x for x in (l.get('agent') for l in ev.get('leases') or []) if x)
            out.append(_watch(f"START WAITS: {e} {s['service']} {s.get('state')} for {s['waitMin']} min; leases: {ls}",
                              f"free RAM: python -X utf8 {_bossy()} cleanup (idle services, browsers), stop idle lanes; python -X utf8 {_local()} status -Env {e}"))
        for s in (s for s in ev.get('services') or [] if int(s.get('restarts30') or 0) > fparam('localEnv.restartLoopCount')):
            out.append(_watch(f"RESTART LOOP: {e} {s['service']} restarted {s['restarts30']} times in 30 min", f"evidence envy.py logs -Env {e} -Service {s['service']}"))
        tr = ev.get('train')
        if tr and tr.get('waitingFor') and tr.get('waitSince') and (now - _at(tr['waitSince'])).total_seconds() / 60 >= wait_min:
            out.append(_watch(f"TRAIN WAITS: {e} train {tr.get('id')} waits {int((now - _at(tr['waitSince'])).total_seconds() / 60)} min for the lease(s) of {', '.join(tr['waitingFor'])}",
                              'holders: release when done (it deploys at leaseMinutes and tells them)'))
        td = ev.get('trainDead')
        if td:
            seen[f'{e}/trainDead'] = td.get('id')   # envy Prune ended it: once per train
        if td and td.get('id') != last.get(f'{e}/trainDead'):
            fl = [x for x in td.get('failed') or [] if x]
            out.append({'level': 'ACT', 'what': f"TRAIN STALLED: {e} train {td.get('id')} in '{td.get('phase')}' ended {util.hhmm(td.get('at'))}: {td.get('why')}; {len(td.get('requests') or [])} request(s) requeued"
                        + (f", {', '.join(fl)} failed (stalled twice or died 3 times)" if fl else ''),
                        'action': f"python -X utf8 {_local()} status -Env {e} (the next train runs them); " + ('failed: their agents look at the build log and redeploy; ' if fl else '') + f'repeats: kitty kind env with envy.py logs -Env {e}'})
        hr = ev.get('halfRestored')
        if hr:
            out.append({'level': 'ACT', 'what': f"HALF-RESTORED: {e} restore to {hr.get('mark')} failed part way {util.hhmm(hr.get('at'))}: {hr.get('why')}",
                        'action': f"nobody tests on it: kitty kind env, envy.py restore -Env {e} -Mark {hr.get('mark')} again (or seed)"})
        kf, was = ev.get('keepFreeGB'), last.get(f'{e}/keepFreeGB')
        if kf is not None:
            seen[f'{e}/keepFreeGB'] = float(kf)   # a failed / older status has no floor: nothing cached
        if kf is not None and was is not None and abs(float(kf) - float(was)) >= 1:
            out.append({'level': 'INFO', 'what': f"RAM FLOOR: {e} keep-free moved {util._num(was)} -> {util._num(kf)} GB ({ev.get('keepFree')})", 'action': 'Nothing to do (learned from 24 h of free RAM; localEnv.keepFreeGB fixes it).'})
        mk = ev.get('marks')
        if mk:
            new = [x for x in mk.get('expired') or [] if x not in (last.get(f'{e}/expired') or [])]
            seen[f'{e}/expired'] = list(mk.get('expired') or [])
            if new:
                out.append(_watch(f"MARKS EXPIRED: {e} {', '.join(new)} (the binlog keeps {mk.get('binlogDays')} d)", f'restore to them is gone; envy.py doctor -Env {e}'))
            if not mk.get('baseline'):
                if not mk.get('dbDown'):   # a lane's DB at rest: its start marks it
                    out.append(_watch(f'NO BASELINE MARK: {e}', f'envy.py seed -Env {e} (a green seed marks baseline-<nnnn>)'))
            elif mk.get('binlogDays') and float(mk.get('baselineAgeDays') or 0) > float(mk['binlogDays']) - fparam('localEnv.baselineWarnDays'):
                out.append(_watch(f"BASELINE EXPIRES: {e} {mk['baseline']} is {mk.get('baselineAgeDays')} d old, the binlog keeps {mk['binlogDays']} d", f'envy.py seed -Env {e}'))
            if mk.get('binlogDays') and float(mk['binlogDays']) < fparam('localEnv.marks.keepDays'):
                out.append(_watch(f"SHORT BINLOG: {e} keeps {mk['binlogDays']} d < marks.keepDays", f"envy.py doctor -Env {e} (it names the DB's retention setting)"))
        sd = ev.get('seed')
        if sd and not sd.get('ok'):
            out.append(_watch(f"SEED DRIFT: {e} {', '.join(map(str, list(sd.get('missing') or []) + list(sd.get('drift') or [])))}", f'envy.py seed -Env {e} (ENV-FIX)'))
    # agent cap (2026-11-26): past localEnv.pressureStopsPerHour lane stops under memory pressure (0 = off) nothing new starts
    mp_max = int(fparam('localEnv.pressureStopsPerHour'))
    if mp_max > 0:
        mp_n = sum(1 for x in log.read_log(['env'], now - datetime.timedelta(hours=1)) if x.get('event') == 'stop' and 'memory pressure' in str(x.get('why')))
        bm = fparam('idle.beatMinutes')
        mp_live = sum(1 for b in util.read_json_files(paths.kit_path('board')) if str(b.get('status')) != 'left' and str(b.get('type')) in ('devy', 'checky')
                      and b.get('beat') and _at(b['beat']) and _at(b['beat']) > now - datetime.timedelta(minutes=bm))
        if mp_n >= mp_max:
            out.append(_watch(f'MEMORY PRESSURE: {mp_n} lane service stop(s) under memory pressure in 60 min (localEnv.pressureStopsPerHour {mp_max}), {mp_live} devy / checky agent(s) live',
                              f"Start no new run, agent or lane until it clears (agent cap now: {max(1, mp_live - 1)}); free RAM: python -X utf8 {_bossy()} cleanup"))
    # no large writes (owner 2026-11-18): a schema grown past data.maxRows / data.maxMB since its baseline -> WATCH (sizes: a background
    # envy sql -Query schemaSizes; rows may be estimates, so a row flag also needs 1 MB more)
    dc_rows, dc_mb, dc_base_h, dc_at = fparam('data.maxRows', 10000), fparam('data.maxMB'), fparam('localEnv.dataBaselineHours', 24), stamp(now)
    for dk in (k for k in last if str(k).endswith('/data')):
        seen[dk] = last[dk]   # a beat with no sizes (busy, DB down) keeps baselines
    for ev in (e for e in envs if e.get('schemaSizes') and not ((e.get('marks') or {}).get('dbDown'))):
        e, dc_now = ev['env'], {}
        for dl in _background(f'envy.py sql data {e}', 'envy', ['sql', '-Env', e, '-Query', 'schemaSizes'], out):
            dc = dl.split('\t')
            if len(dc) >= 3 and re.fullmatch(r'\d+', dc[1]):
                dc_now[dc[0]] = {'rows': int(dc[1]), 'mb': float(dc[2])}
        if not dc_now:
            continue
        key = f'{e}/data'
        old, new = last.get(key), {}   # old none: first sight (baselines, no flag)
        for ds, dn in dc_now.items():
            db = None if not old else old.get(ds) or {'rows': 0, 'mb': 0, 'at': dc_at}
            dr = dn['rows'] - int(db['rows']) if db else 0
            dm = dn['mb'] - float(db['mb']) if db else 0
            dfl = (dr > dc_rows and dm >= 1) or dm > dc_mb
            if dfl:
                out.append(_watch(f"DATA GROWTH: {e} {ds} +{dr} rows / +{round(dm)} MB since {_at(db['at']).astimezone().strftime('%m-%d %H:%M')} (data.maxRows {util._num(dc_rows)}, data.maxMB {util._num(dc_mb)})",
                                  'no large writes (AGENTS.md): find who loaded it (board, envy.py status), drop the synthetic data; performance -> EXPLAIN / plans / the read-only replica'))
            new[ds] = ({'rows': dn['rows'], 'mb': dn['mb'], 'at': dc_at} if not db or dfl or dr < 0 or dm < 0 or (now - _at(db['at'])).total_seconds() / 3600 >= dc_base_h else db)
        seen[key] = new
    if whole:
        jsonio.write_atomic(cf, json.dumps(seen, indent=2, ensure_ascii=False))
    for ev in envs:
        for s in (s for s in ev.get('services') or [] if s.get('state') == 'up (adopted)'):
            out.append(_watch(f"UNKNOWN: {ev['env']} {s['service']} port {s.get('port')} is served by a process the kit did not start", f"stop it or change the port (envy.py status -Env {ev['env']})"))
    return out + log_spikes(envs, auto_fix, sw)


def _kept(f):
    """(the dict a cache file holds, whether it may be written over): a file that is there and gives no text is held by somebody, never empty."""
    t = jsonio.read_text(f)   # one read: held now and free a moment later must not read as empty
    d = jsonio.loads_or_text(t) if t is not None else None
    return (d if isinstance(d, dict) else {}), t is not None or not osp.exists(f)


def log_spikes(envs, auto_fix=False, sw=None):
    """ERROR SPIKE flags of the service logs written within localEnv.logWindowHours; every log's size is kept, so an idle log's
    first errors count; beside them 'pending <env>/<service>': the address whose return restarts it, with or without a new line."""
    sizes_file = osp.join(paths.kit_path('cache', create=True), 'localenv-log-sizes.json')
    sizes, whole = _kept(sizes_file)
    if not whole:   # the next sweep reads on from the kept sizes
        return []
    ld, logs, seen_sz, out = paths.kit_path('localenv-logs'), [], {}, []
    cut = time.time() - fparam('localEnv.logWindowHours', 2) * 3600
    for f in os.listdir(ld) if osp.isdir(ld) else []:
        p = osp.abspath(osp.join(ld, f))
        if not f.endswith('.log') or re.search(r'-build$|^loop|\.fail-', osp.splitext(f)[0]):
            continue
        try:
            if osp.getmtime(p) > cut:
                logs.append(p)
            else:   # idle: its size now, so the lines after the idle are new ones
                seen_sz[p] = osp.getsize(p)
        except OSError:
            continue
    known = _known(sw)
    for lg in log_errors(logs, sizes):
        seen_sz[lg['path']] = lg['size']
        x = spike_flag(lg, envs, auto_fix, known, sw)
        if x:
            if 'pending' in x:
                sizes[f"pending {x.pop('pending')}"] = x.pop('dep')
            if (key := x.pop('restarted', '')) and x['level'] == 'INFO':   # done here: not once more below
                sizes.pop(key, None)
            out.append(x)
    for k, dep in ((k, v) for k, v in sizes.items() if k.startswith('pending ')):
        en, _, svc = k[8:].partition('/')
        ev = next((e for e in envs if e.get('env') == en), None)
        if ev and _is_up(ev, svc):
            continue
        if ev and auto_fix and _answers(dep) and retry_due(k):
            out.append(r := _restart(ev, svc, dep, sw))
            if r['level'] == 'INFO':   # a new failure writes a new line
                continue
        seen_sz[k] = dep
    jsonio.write_atomic(sizes_file, json.dumps(seen_sz, indent=2, ensure_ascii=False))
    return out


# ---- waits: status rows: an agent whose env request is queued or in a train is WAITING, not STUCK, while the controller beats
def status_wait_local_env():
    """Return status-wait lines for active local-env operations `[{agent, why, at, next}]`."""
    d, out = paths.kit_path('localenv'), []
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if not re.fullmatch(r'[^.]+\.json', f):   # <env>.json, not <env>.seed.json
            continue
        p = osp.join(d, f)
        with locks.locked(p):
            st = jsonio.read_json(p)
        if not isinstance(st, dict):
            continue
        lp = st.get('loop') or {}
        if not (lp.get('beat') and (util.minutes_since(lp['beat']) or 1e9) < fparam('localEnv.loopBeatMinutes') and proc.pid_alive(lp.get('pid'), lp.get('pstart'))):
            continue
        env, tr = f[:-5], st.get('train')
        for r in (r for r in st.get('requests') or [] if r.get('agent') and r.get('status') in ('queued', 'in-train')):
            why = f"{env} {r.get('kind')} {r.get('id')}" + (f" {r['status']}" if r['status'] != 'in-train' else '') + (f", train {tr.get('id')} {re.sub(r'^waiting for', 'waits for', str(tr.get('phase') or ''))}" if tr else '')
            out.append({'agent': r['agent'], 'why': why, 'at': r.get('at'), 'next': f"envy.py wait -Env {env} -Id {r.get('id')}; a hung train: TRAIN STALLED"})
    return out


# ---- cpu: CPU + RAM per lane service on the supervise page: its process tree root, pid + start checked (stopped: pid 0)
def cpu_groups_local_env():
    """Return local-env CPU process group descriptors `[{name, pid}]`."""
    d, out = paths.kit_path('localenv'), []
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if not f.endswith('.json'):
            continue
        s = jsonio.read_json(osp.join(d, f))
        if not isinstance(s, dict):
            continue
        for name, v in (s.get('services') or {}).items() if isinstance(s.get('services'), dict) else []:
            up = bool(v.get('pid')) and v.get('status') == 'up' and proc.pid_alive(v['pid'], v.get('pstart'))
            out.append({'name': f'{osp.splitext(f)[0]} · {name}', 'pid': int(v['pid']) if up else 0})
    return out
