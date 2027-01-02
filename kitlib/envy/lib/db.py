"""envy db hooks, smoke checks, marks, restore, and seed operations.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Module-level state: SHELL_OUT, HOOK_OUT (last shell/hook output lines), SCOPE_WARN, RESTORE_FALLBACK, SEED_BAD,
GONE_MARKS, MISCONFIGURED, MARK_MAX (computed on first use). Helpers return status strings/lines so callers print them.
Sections: L26-91 base · L94-217 hooks · L220-588 marks · L591-730 seed"""
import datetime, json, os, re, subprocess, time, uuid
import os.path as osp

from _kit import adapters, clock, params, paths, proc
from _kit import config as kc
from _kit.fmt import first_line, num_text as _num
from envy.lib import config, state, code, db, procs, daemon, cleanup, verbs, shared_builds, db_engines, db_presets, lane_standard, \
    tenant_models, tenant_schema, kitlib   # noqa: F401 (siblings called at run time)

MISCONFIGURED = (64, 127, 9009)   # usage error / command not found (sh, cmd): fail fast, never retried
SHELL_OUT = []
HOOK_OUT = []
SCOPE_WARN = []
RESTORE_FALLBACK = []
SEED_BAD = False
GONE_MARKS = []
_NONE = {'port': ''}


# ---- base: shared helpers of this module
def __getattr__(name):
    if name == 'MARK_MAX':
        v = int(float(params.param('localEnv.marks.max')))
        globals()[name] = v
        return v
    raise AttributeError(name)


# ---- private stand-ins for _kit


def _ws():
    return kc.conf().workspace


def _last(xs, n):
    """Return the last n items of xs (or [] when n <= 0)."""
    xs = list(xs)
    return xs[-n:] if n > 0 else []


def _add_content(log, lines):
    with open(log, 'a', encoding='utf-8') as fh:
        fh.write(''.join(f'{x}\n' for x in lines))


def _shell_exe(cmd, timeout):
    """Execute cmd raw through cmd.exe /d /s /c (Windows) or /bin/sh -c, killing the process tree on timeout."""
    if os.name == 'nt':
        args = f'cmd.exe /d /s /c "{cmd}"'
    else:
        args = ['/bin/sh', '-c', cmd]
    try:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
    except OSError as ex:
        return proc.ExeResult(127, '', str(ex))
    try:
        out, err = p.communicate(timeout=timeout)
        return proc.ExeResult(p.returncode, (out or '').rstrip('\r\n'), (err or '').rstrip('\r\n'))
    except subprocess.TimeoutExpired:
        proc.kill_tree(p.pid)
        try:
            out, err = p.communicate(timeout=5)   # param-ok: a detached child can hold the pipes open for good
        except subprocess.TimeoutExpired:
            out = err = ''
        return proc.ExeResult(-1, (out or '').rstrip('\r\n'), (err or '').rstrip('\r\n'), True)


def _at_key(m):
    """Sort-Object { [datetime]$_.at }: epoch seconds, 0.0 when unreadable."""
    return clock.epoch(m.get('at'))


def _x(v):
    return [x for x in (v if isinstance(v, list) else [v]) if x]


def read_only_sql(q, quotes=False):
    """ONE read (select / show / describe / explain / with / pragma, a Mongo find) with no write word (KILL, OUTFILE too) or second
    statement; quotes=False also refuses " and ` (a typed or configured query: the sql verb, cleanup -Quick). A write word anywhere,
    a comment or hint included, refuses (the REPLACE() function is no write word): no comment parsing (a stripped hint hid writes across quotes and line comments)."""
    return bool(re.search(r'^\s*(select|show|describe|desc|explain|with|pragma)\b|^\s*db\.\w+\.(find|findOne|count\w*|aggregate|distinct)\(', q, re.I)) \
        and not re.search(r';\s*\S' if quotes else r'["`]|;\s*\S', q) \
        and not re.search(r'\b(insert|update|delete|drop|alter|create|truncate|replace(?!\s*\()|merge|grant|revoke|rename|call|exec|execute|set|load|copy|'
                          r'attach|into|out|kill|outfile|dumpfile)\b|\.(insert|update|delete|drop|remove)\w*\(', q, re.I)


# ---- hooks: db query / exec / rollback / applied / tag, smoke checks; db.timeoutSec = seconds for every hook or { <hook>: seconds }
def run_shell(cmd, log, vars_=None, timeout_sec=1800):
    """A shell command, time-bounded (tree killed), output appended to log and kept in SHELL_OUT; -1 = timed out."""
    global SHELL_OUT
    with config.with_env(vars_ or {}):
        r = _shell_exe(cmd, timeout_sec)
    SHELL_OUT = [ln for x in (r.out, r.err) if x for ln in re.split(r'\r?\n', str(x))]
    if r.timed_out:
        SHELL_OUT.append(f'== timed out after {timeout_sec} s (killed)')
    if SHELL_OUT:
        _add_content(log, SHELL_OUT)
    pat = re.compile(r"^'[^']+' is not recognized as an internal or external command|^(/bin/)?(ba)?sh: (line )?\d*:? ?.+: (command )?not found$", re.I)
    if r.code > 0 and any(pat.search(x) for x in SHELL_OUT):   # cmd /c says 1
        return 127
    return r.code


def get_shell_why(code_):
    """Human-readable failure reason for a DB hook exit code."""
    if code_ == -1:
        return 'timed out'
    if code_ in MISCONFIGURED:
        return f'misconfigured (exit {code_}: command not found or bad usage; envy.py doctor)'
    return f'exit {code_}'


def hook_timeout(e, name):
    """Return timeout seconds for DB hook name on env e from db.timeoutSec or role defaults."""
    t = (config.get_env_cfg(e).get('db') or {}).get('timeoutSec')
    if isinstance(t, dict):
        t = t.get(name)
    if t:
        return int(t)
    return 120 if name in ('query', 'tag') else 300 if name == 'applied' else 1800   # param-ok: hang bounds per DB call kind


def get_hook_cmd(e, name, vars_=None):
    """Expand DB hook command template for name on env e with optional {var} substitutions."""
    d = config.get_env_cfg(e).get('db') or {}
    cmd = config.expand_placeholders(str(d[name]), e, _NONE, _ws(), '') if d.get(name) else None
    if not cmd:
        return None
    for k, v in (vars_ or {}).items():
        cmd = cmd.replace('{' + k + '}', '' if v is None else str(v))
    return cmd


def run_hook(e, name, vars_=None):
    """The env's db.<name> hook (no query hook: the engine's sql verb) -> None = ok, else the error line."""
    global HOOK_OUT
    vars_ = vars_ or {}
    cmd = get_hook_cmd(e, name, vars_)
    if not cmd and name == 'query' and callable((db_presets.get_db_engine(e) or {}).get('sql')):
        return db_presets.db_query_verb(e, str(vars_.get('sql') or ''))
    if not cmd:
        return f'no db.{name} hook configured'
    log = config.log_file(e, 'db')
    _add_content(log, [f'== {config.now()} {name} : {cmd}'])
    hv = config.env_vars(e, {})
    if 'KIT_DB_URI' in cmd:   # mongosh: db.uri off argv
        hv['KIT_DB_URI'] = str((config.get_env_cfg(e).get('db') or {}).get('uri') or '')
    code_ = run_shell(cmd, log, hv, hook_timeout(e, name))
    HOOK_OUT = list(SHELL_OUT)
    config.event(e, f'db-{name}', {'code': code_, 'vars': vars_})
    if code_:
        return f"db.{name} failed ({get_shell_why(code_)}): {' | '.join(_last(HOOK_OUT, 8))}"
    return None


def _smoke_x(t, e, lv):
    """login text: placeholders, then ${VAR} from the env file."""
    return re.sub(r'\$\{(\w+)\}', lambda m: str(lv.get(m.group(1)) or ''), config.expand_placeholders(str(t), e, _NONE, _ws(), '') or '')


def test_smoke(e):
    """The env's smoke checks (url / login / cmd), each retried every 5 s until its timeoutSec -> None or '<name>: <why>'."""
    for c in _x(config.get_env_cfg(e).get('smoke')):
        if c.get('service') and not procs.healthy(e, config.svc(e, c['service'])):
            x = state.read_state(e)['services'].get(c['service']) or {}
            if not (x.get('status') == 'up' and state.owned(x)):
                continue   # skip while its service is idle; one that runs and gives no answer is checked
        until = time.monotonic() + float(c.get('timeoutSec') or 60)
        why, final = 'not run', False
        while True:
            if c.get('url'):
                u = config.expand_placeholders(str(c['url']), e, _NONE, _ws(), '')
                want = str(c['status']) if c.get('status') else r'^[23]\d\d$|^401$|^403$'
                try:
                    st, _ = kitlib.http('GET', u, timeout=30, raise_errors=False)   # param-ok: hang bound
                    why = None if re.search(want, str(st), re.I) else f'{u} returned {st}'
                except Exception as ex:
                    why = f'{u} : {ex}'
            elif c.get('login'):   # POST login.body (${VAR}: env file) to login.url: a token in the reply passes; login.get: GET with it
                lg = c['login']
                lv = config.env_vars(e, {})
                body = {k: (_smoke_x(v, e, lv) if isinstance(v, str) else v) for k, v in (lg.get('body') or {}).items()}
                u = _smoke_x(lg.get('url'), e, lv)
                try:
                    _, r = kitlib.http('POST', u, body, timeout=30)   # param-ok: hang bound
                    r = r if isinstance(r, dict) else {}
                    cand = [r.get(lg['token'])] if lg.get('token') else [r.get('id_token'), r.get('access_token'), r.get('token')]
                    tok = next((x for x in cand if x), None)
                    why = f'{u} : login returned no token' if not tok else None
                    if tok and lg.get('get'):
                        kitlib.http('GET', _smoke_x(lg['get'], e, lv), timeout=30, headers={'Authorization': f'Bearer {tok}'})   # param-ok: hang bound
                except Exception as ex:
                    why = f'{u} : {ex}'
            elif c.get('cmd'):
                cmd = config.expand_placeholders(str(c['cmd']), e, _NONE, _ws(), '')
                slog = config.log_file(e, 'smoke')
                try:
                    os.remove(slog)
                except OSError:
                    pass
                code_ = run_shell(cmd, slog, config.env_vars(e, {}), int(max(5.0, until - time.monotonic())))
                final = code_ in MISCONFIGURED
                why = f"{get_shell_why(code_)} : {' | '.join(_last([x for x in SHELL_OUT if str(x).strip()], 3))}" if code_ else None
            if not why or final or time.monotonic() > until:
                break
            time.sleep(5)   # param-ok: local poll step
        if why:
            config.event(e, 'smoke-failed', {'check': c.get('name'), 'why': why})
            return f"{c.get('name')}: {why}"
    return None


# ---- marks: a named binlog position + the code live then (zero bytes); restore = the row changes after it flashed back, the
# migrations recorded after it rolled back, its code started (binlog or snapshot engines: lib/db_presets.py)
def marks_on(e):
    return bool(db_presets.test_db_marks(e) or snap_on(e))


def snap_on(e):
    return bool(db_presets.test_db_snap(e))


def get_data_scopes(e):
    """The env's data scopes: db.schemas + db.schemasQuery rows, else db.name; + the tenant model's scopes verb."""
    c = config.get_env_cfg(e)
    d = c.get('db') or {}
    s = [str(x) for x in _x(d.get('schemas'))]
    if d.get('schemasQuery'):
        s += [r[0] for r in db_presets.db_sql(e, str(d['schemasQuery']))]
    if not s and d.get('name'):
        s = [str(d['name'])]
    m = str((c.get('tenants') or {}).get('model') or '').lower()
    ad = adapters.ADAPTERS.get('tenant-model', {}).get(m) if m else None
    if ad and callable(ad.get('scopes')):
        r = ad['scopes']({'e': e}, 'scopes')
        s += r if isinstance(r, list) else [r]
    return list(dict.fromkeys(x for x in s if x))


def env_schemas(e):
    return get_data_scopes(e)


def get_mark_scopes(e, m):
    """A restore's scopes: the mark's own the server still has, listed in the registry or not (its table may be what the migration took),
    else today's; a scope gone or made since: a SCOPE_WARN line, never a refusal."""
    global SCOPE_WARN
    now = get_data_scopes(e)
    SCOPE_WARN = []
    ms = _x(m.get('schemas'))
    if not ms:
        return now
    have = now if snap_on(e) else [str(r[0]) for r in db_presets.db_sql(e, 'SELECT SCHEMA_NAME FROM information_schema.SCHEMATA')]   # raises: never a shorter list
    gone = [x for x in ms if not kitlib.ci_in(x, have)]
    reg = code.get_registry_scope(e)
    if gone:
        SCOPE_WARN.append(f"scope(s) {', '.join(gone)} of mark {m.get('name')} are gone since" + (f': their {reg} rows come back without their data (re-import them, or drop them again)' if reg and reg in ms else ': not restored'))
    new = [x for x in now if x not in ms]
    if new:
        SCOPE_WARN.append(f"scope(s) {', '.join(new)} made after mark {m.get('name')}: left as they are" + (f' (their {reg} rows go: the tenant verb list shows them)' if reg else ''))
    return [x for x in ms if x not in gone]


def test_restore_scopes(e, schemas):
    """restore -Schemas without the registry scope: that tenant's registry rows stay as they are now (a SCOPE_WARN line)."""
    global SCOPE_WARN
    reg = code.get_registry_scope(e)
    SCOPE_WARN = []
    schemas = list(schemas or [])
    if reg and reg not in schemas and [x for x in schemas if x != reg] and reg in get_data_scopes(e):
        SCOPE_WARN.append(f"restore -Schemas {','.join(schemas)} leaves out the registry scope {reg}: their registry rows stay as they are now (add {reg} to restore them too)")
    return schemas


# the env's own DB service (a service it runs on db.port, e.g. a lane's copy); down = nothing writes: marks wait, watchdog rests
def db_svc(e):
    p = (config.get_env_cfg(e).get('db') or {}).get('port')
    if p:
        return next((s for s in config.env_services(e) if config.managed(s) and _num(s.get('port') if s.get('port') is not None else '') == _num(p)), None)
    return None


def db_svc_down(e):
    d = db_svc(e)
    return bool(d and not procs.test_port_listening(int(d['port'])))


def db_port_down(e):
    """A local db.port nothing listens on -> the fix line, never the client's raw ERROR 2003."""
    dc = config.get_env_cfg(e).get('db') or {}
    if not dc.get('port') or (dc.get('host') and str(dc['host']) not in ('127.0.0.1', 'localhost', '::1')) or procs.test_port_listening(int(dc['port'])):
        return None
    ds = db_svc(e)
    return f"[{e}] nothing listens on the env DB port {_num(dc['port'])} (db.port). Fix: envy.py up -Env {e} -Services {ds['name'] if ds else '<db service>'} (owner), or fix db.port"


def once_mark(name):
    """A mark name of its own per run: a second run leaves the undo of the first (new_mark replaces a mark of the same name)."""
    return f'{name}-{datetime.datetime.now():%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}'


def new_mark(e, name, kind, repos=None, release=-1):
    """kind: release | use | owner | baseline; repos = the code it stands for (default: the live release) -> the mark's name.
    A mark whose migrations ran (`ran`) with no restore since keeps its position and slices: the same release runs again, only its code is new."""
    if not marks_on(e):
        return None
    name = paths.slug(name)
    if kind == 'release' and [m for m in _x(state.read_state(e).get('marks')) if m.get('name') == name and m.get('ran')]:
        def recode(x):
            for m in [m for m in _x(x.get('marks')) if repos and m.get('name') == name]:
                m['repos'] = json.loads(json.dumps(repos, default=str))
        state.update_state(e, recode)
        return name
    if db_svc_down(e):   # taken when that service starts, before anything else connects (Start-SvcOnce)
        def pend(x):
            x['pendingMarks'] = [p for p in _x(x.get('pendingMarks')) if p.get('name') != name] + [{'name': name, 'kind': kind, 'repos': repos, 'release': release}]
        state.update_state(e, pend)
        return name
    sch = list(get_data_scopes(e))   # raises: a mark without its schemas would restore less than it says
    if db_presets.test_cascade_guard(e):   # a scope no earlier mark had: its triggers before the position
        last = next(iter(_last([m for m in _x(state.read_state(e).get('marks')) if _x(m.get('schemas'))], 1)), None)
        if last and [x for x in sch if x not in _x(last.get('schemas'))]:
            try:
                db_presets.install_db_guard(e)
            except Exception as ex:
                kitlib.warn(f'[{e}] mark {name}: cascade guard not reinstalled for the new scope(s): {first_line(ex)}')
    pos = db_presets.get_db_pos(e)
    if snap_on(e):
        db_presets.add_db_snap(e, pos, sch)

    gone = []

    def put(x):
        rel = x.get('release') or {}
        had = [str(y.get('name')) for y in _x(x.get('marks'))]
        cd = repos if repos else rel.get('repos')
        m = {'name': name, 'kind': kind, 'at': config.now(), 'pos': pos, 'schemas': sch,
             'release': release if release >= 0 else int(rel.get('n') or 0), 'repos': json.loads(json.dumps(cd, default=str))}
        al = [y for y in _x(x.get('marks')) if y.get('name') != name] + [m]
        before = _last([y for y in al if str(y.get('name')).startswith('before-')], max(db.MARK_MAX // 3, 1))   # the undo of a data fix: a third at most, many of them push no release out
        x['marks'] = sorted(_last([y for y in al if y.get('kind') != 'baseline' and not str(y.get('name')).startswith('before-')], db.MARK_MAX - len(before))
                            + _last([y for y in al if y.get('kind') == 'baseline'], 2) + before, key=_at_key)
        gone[:] = [n for n in had if n not in [str(y.get('name')) for y in x['marks']]]
    state.update_state(e, put)
    code.remove_mark_slices(e, gone)   # their table copies would stay on disk for ever
    config.event(e, 'mark', {'name': name, 'kind': kind, 'pos': pos})
    return name


def set_mark_ran(e, name, back=None):
    """Mark `name`: its release's migrations run now (`ran`); back = the schemas a restore just brought back: all of the mark's
    that still exist end that."""
    now = None
    if back is not None:
        try:
            now = get_data_scopes(e) + [str(r[0]) for r in db_presets.db_sql(e, 'SELECT SCHEMA_NAME FROM information_schema.SCHEMATA')]   # an unread registry gives no scopes
        except Exception:   # not known: every schema of the mark counts
            pass

    def ch(x):
        for m in _x(x.get('marks')) + (_x(x.get('pendingMarks')) if back is None else []):
            if m.get('name') == name and back is None:
                m['ran'] = m.get('ran') or config.now()
            elif m.get('name') == name and not [s for s in _x(m.get('schemas')) if (now is None or kitlib.ci_in(s, now)) and not kitlib.ci_in(s, back)]:
                m.pop('ran', None)
    state.update_state(e, ch)


def take_pending(e, m):
    """A mark queued while the DB was down, taken now; it leaves the queue only once taken -> its name."""
    name = new_mark(e, m['name'], m.get('kind'), m.get('repos'), int(m.get('release') or 0))
    if m.get('ran'):   # its release is past its migrations step: they run at this start
        set_mark_ran(e, m['name'])

    def drop(x):
        x['pendingMarks'] = [y for y in _x(x.get('pendingMarks')) if y.get('name') != m['name']]
    state.update_state(e, drop)
    return name


def _pos_file(p):
    return re.split(r':(?=\d+$)', str(p))[0]


def update_marks(e):
    """Daily: marks whose binlog file is gone expire; the binlog retention kept for status and doctor -> the status line."""
    if not marks_on(e):
        return None
    if snap_on(e):
        return db_presets.update_snap_marks(e)
    logs = list(db_presets.get_db_binlogs(e) or [])
    sec = float(db_presets.db_sql(e, "SHOW GLOBAL VARIABLES LIKE 'binlog_expire_logs_seconds'")[0][1])
    o = {'gone': []}

    def upd(x):
        o['gone'] = [m for m in _x(x.get('marks')) if _pos_file(m.get('pos')) not in logs]
        names = [m.get('name') for m in o['gone']]
        if o['gone']:
            x['expiredMarks'] = _last([n for n in _x(x.get('expiredMarks')) + names if n], 10)
            x['marks'] = [m for m in _x(x.get('marks')) if m.get('name') not in names]
        x['undone'] = [u for u in _x(x.get('undone')) if _pos_file((str(u).split('~') + [''])[1]) in logs]
        x['binlog'] = {'days': round(sec / 86400, 1),'oldest': logs[0] if logs else None, 'checkedAt': config.now()}
    state.update_state(e, upd)
    code.remove_mark_slices(e, [m.get('name') for m in o['gone']])
    gone = ', '.join(str(m.get('name')) for m in o['gone'])
    return (f"[{e}] marks: {len(_x(state.read_state(e).get('marks')))} kept" + (f', expired (binlog gone): {gone}' if o['gone'] else '')
            + f'; the binlog keeps {_num(round(sec / 86400, 1))} d')


def find_mark(st, mark, release):
    """Find mark dict in env state by slug name or release-<n>, raising if expired or pending."""
    n = paths.slug(mark) if mark else f'release-{release}'
    m = next((x for x in _x(st.get('marks')) if x.get('name') == n), None)
    if not m:
        why = (' (expired: its binlog is gone)' if n in _x(st.get('expiredMarks'))
               else ' yet: queued until the DB service starts (nothing changed since)' if n in [p.get('name') for p in _x(st.get('pendingMarks'))] else '')
        raise RuntimeError(f"no mark {n}{why} - marks: {', '.join(str(x.get('name')) for x in _x(st.get('marks')))}")
    return m


def _qt(t):
    """'a.b' -> `a`.`b` (backticks round each part)."""
    return '`' + '`.`'.join(str(t).split('.', 1)) + '`'


def _events_here(e, ev):
    """The (schema, event) pairs of ev the server still has (a restore drops jobs made after its mark); all when it cannot be read."""
    if not ev:
        return []
    try:
        here = {(str(r[0]).lower(), str(r[1]).lower()) for r in db_presets.db_sql(e, 'SELECT EVENT_SCHEMA, EVENT_NAME FROM information_schema.EVENTS') or []}
    except Exception:
        return list(ev)
    return [x for x in ev if (str(x[0]).lower(), str(x[1]).lower()) in here]


def resume_events(e, ev=None):
    """Switch scheduled jobs on again, by default those a killed restore left off (state pausedEvents); one that fails stays listed -> the lines to say."""
    ev = _x(state.read_state(e).get('pausedEvents')) if ev is None else ev
    if not ev:
        return []
    left = []
    for x in ev:
        try:
            db_presets.db_sql(e, f'ALTER EVENT `{x[0]}`.`{x[1]}` ENABLE')
        except Exception:
            left.append([x[0], x[1]])
    on = len(ev) - len(left)
    left = _events_here(e, left)
    state.update_state(e, lambda s: s.update(pausedEvents=left))
    return [f'{on} scheduled job(s) on again'] if on else []


def restore_db(e, m, schemas, plan, use_tool=False):
    """Restore env e's DB to mark m across schemas using plan (snapshots, tool rollback, DDL/structure, or binlog flashback)."""
    global RESTORE_FALLBACK, GONE_MARKS
    if snap_on(e):
        return db_presets.snap_restore_db(e, m, schemas)
    st = state.read_state(e)
    dc = config.get_env_cfg(e).get('db') or {}
    plan = plan or {}
    RESTORE_FALLBACK = _x(plan.get('fallback'))
    no_rows, cut = True, {}   # no_rows: until the row flashback runs; cut: table -> the mark its rows were loaded from
    schemas = list(schemas or [])
    if not schemas:
        return 'restore has no schemas, the DB is unchanged by the kit'
    inl = ', '.join("'" + str(s).replace("'", "''") + "'" for s in schemas)
    try:
        ev = list(db_presets.db_sql(e, f"SELECT EVENT_SCHEMA, EVENT_NAME FROM information_schema.EVENTS WHERE STATUS = 'ENABLED' AND EVENT_SCHEMA IN ({inl})") or [])
    except Exception as ex:
        return f'its events cannot be read, the DB is unchanged by the kit: {first_line(ex)}'
    ev = list(dict.fromkeys((x[0], x[1]) for x in [*ev, *_events_here(e, _x(st.get('pausedEvents')))]))   # with those a killed restore left off
    if ev:
        state.update_state(e, lambda s: s.update(pausedEvents=[list(x) for x in ev]))   # on disk before the first is off
    try:
        try:
            for x in ev:   # no writer while it runs; a failed one: the finally enables them all again
                db_presets.db_sql(e, f'ALTER EVENT `{x[0]}`.`{x[1]}` DISABLE')
        except Exception as ex:
            return f'its events cannot be paused, the DB is unchanged by the kit: {first_line(ex)}'
        if use_tool or str(dc.get('restoreVia') or '') == 'tool-then-kit':
            if not dc.get('rollback'):
                return 'restoreVia tool-then-kit needs db.rollback, the DB is unchanged by the kit'
            if code.test_mig_tool_rollback(e):
                err = code.mig_tag_rollback(e, 'rollback', f"release-{m.get('release')}")
            else:
                err = run_hook(e, 'rollback', {'mark': m.get('name'), 'release': str(m.get('release')), 'tag': f"release-{m.get('release')}"})
            if err:
                return (f'db.rollback failed part way (the DB is partly rolled back; restore again or seed): {err}' if re.search('; PARTLY: ', str(err), re.I)
                        else f'db.rollback failed, the DB is unchanged by the kit: {err}')
        ren = _x(plan.get('renames'))
        for i, r in enumerate(ren):   # newest first
            to, was = str(r.get('to')), f"{r.get('schema')}.{r.get('table')}"
            here = {f'{x[0]}.{x[1]}'.lower() for x in db_presets.db_sql(e, f"SELECT TABLE_SCHEMA, TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA IN ({inl})") or []}
            if to.lower() not in here:   # dropped since: its slice brings it back
                continue
            free = ''
            if was.lower() in here:   # a table made after this rename has the old name
                if not [x for x in ren[i + 1:] if str(x.get('to')).lower() == was.lower()]:   # the name at the mark: the slice fills it
                    continue
                free = f'SET FOREIGN_KEY_CHECKS = 0; DROP TABLE {_qt(was)}; SET FOREIGN_KEY_CHECKS = 1; '   # a name in between: in its way
            try:
                db_presets.db_sql(e, f'{free}RENAME TABLE {_qt(to)} TO {_qt(was)}')
            except Exception as x:
                return f'{to} not renamed back to {was}: {first_line(x)}'
        stay, seen = set(), set()   # left as they are by a newer step; worked on by one
        for s in _x(plan.get('steps')):
            j = db_presets.db_fb(e, 'structure', ['--dir', s.get('dir'), '--tables', ','.join(_x(s.get('tables'))), '--emptied', ','.join(_x(s.get('emptied'))), '--stay', ','.join(sorted(stay)), '--apply']) or {}
            fell, tabs = {str(f.get('table')).lower(): f for f in _x(j.get('fallback'))}, {str(t).lower() for t in _x(s.get('tables'))}
            whole = set() if j.get('error') else (stay & tabs) - set(fell)   # dropped or loaded whole by this step
            RESTORE_FALLBACK = [f for f in RESTORE_FALLBACK if str(f.get('table')).lower() not in whole] + [
                f | {'why': str(f.get('why')).replace('stays as it is now', "stays as a newer mark's step left it")} if t in seen else f for t, f in fell.items() if t not in stay]
            stay = stay - whole | {t for t, f in fell.items() if str(f.get('why')).endswith('stays as it is now')}
            seen |= tabs
            at = next((y.get('pos') for y in _x(st.get('marks')) if y.get('name') == s.get('mark')), None)
            cut.update({t: at for t in _x(j.get('reloaded')) if at})   # newest step first: the oldest load wins
            if j.get('error') or not j.get('verified'):
                return f"structure back to mark {s.get('mark')} failed: {j['error'] if j.get('error') else 'still differs: ' + ', '.join(_x(j.get('differs')))}"
        # one session, FK checks off: post-mark tables reference each other (mysql 3730)
        drop_list = ', '.join(_qt(d) for d in _x(plan.get('drops')))
        if drop_list:
            db_presets.db_sql(e, f'SET FOREIGN_KEY_CHECKS = 0; DROP TABLE IF EXISTS {drop_list}; SET FOREIGN_KEY_CHECKS = 1')
        for k in _x(plan.get('objectDrops')):
            t, n = (str(k).split(':', 1) + [''])[:2]
            db_presets.db_sql(e, f'DROP {t} IF EXISTS {_qt(n)}')
        for o in _x(plan.get('objects')):
            db_presets.db_fb(e, 'objects', ['--dir', o.get('dir'), '--names', ','.join(_x(o.get('names'))), '--apply'], True)
        ex = [f.get('table') for f in RESTORE_FALLBACK]
        pre_fb = db_presets.get_db_pos(e)
        try:
            fb = db_presets.run_db_flashback(e, m.get('pos'), plan.get('to'), schemas, _x(st.get('undone')), ex, True, cut, [s.get('dir') for s in reversed(_x(plan.get('steps')))]) or {}
        except Exception as x:
            no_rows = db_presets.get_db_pos(e) == pre_fb
            return f'row flashback failed: {first_line(x)}'
        RESTORE_FALLBACK += [f for f in _x(fb.get('fallback')) if f.get('table') not in ex]
        if _x(fb.get('refused')):
            wrote = use_tool or dc.get('restoreVia') == 'tool-then-kit' or any(plan.get(k) for k in ('renames', 'steps', 'drops', 'objectDrops', 'objects'))
            return f"row flashback refused{'' if wrote else ', the DB is unchanged by the kit'}: {'; '.join(str(r) for r in _x(fb.get('refused'))[:3])}"
        if not fb.get('applied'):
            return f"row flashback failed: {fb.get('error') if fb.get('error') is not None else ''}"
        no_rows = False   # recorded undone only now: a failed flashback recorded it and the next restore skipped the range
        set_mark_ran(e, m.get('name'), schemas)
    finally:
        resume_events(e, ev)
        end = db_presets.get_db_pos(e)
        # a flashback that wrote no row: not recorded undone (the next restore would skip them)
        if not no_rows:
            try:
                here = [str(r[0]) for r in db_presets.db_sql(e, 'SELECT SCHEMA_NAME FROM information_schema.SCHEMATA')]
            except Exception:
                here = None

            def rec(x):
                global GONE_MARKS
                x['undone'] = _x(x.get('undone')) + [f"{m.get('pos')}~{end}~{'|'.join(schemas)}"]
                GONE_MARKS = []
                for y in [y for y in _x(x.get('marks')) if db_presets.test_db_pos_before(m.get('pos'), y.get('pos'))]:
                    y['lost'] = sorted(set(_x(y.get('lost'))) | set(schemas))   # a later mark still holds for the schemas not restored
                    if not [s for s in _x(y.get('schemas')) if not kitlib.ci_in(s, y['lost']) and (here is None or kitlib.ci_in(s, here))]:
                        GONE_MARKS.append(y.get('name'))
                x['marks'] = [y for y in _x(x.get('marks')) if y.get('name') not in GONE_MARKS]
            state.update_state(e, rec)
            code.remove_mark_slices(e, GONE_MARKS)
        config.event(e, 'restore-db', {'mark': m.get('name'), 'end': end, 'fallback': [f.get('table') for f in RESTORE_FALLBACK], 'recorded': not no_rows})
    return None


def restore_fallback(e):
    """The tables a restore could not bring back exactly: the seed items that name them, else the whole seed -> a note (None: none)."""
    global SEED_BAD
    t = list(dict.fromkeys(f.get('table') for f in RESTORE_FALLBACK))
    if not t:
        return None
    SEED_BAD = False
    try:
        out = list(run_seed(e, tables=t))
    except Exception as ex:
        out = [f'seed failed: {first_line(ex)}']
        SEED_BAD = True
    items = '; '.join(f"{f.get('table')} ({f.get('why')})" for f in RESTORE_FALLBACK)
    return f"fallback (not restored exactly, seeded): {items} -> seed {'NOT green' if SEED_BAD else 'green'}: {out[0] if out else ''}"


# ---- seed: the env's baseline data (envs.<env>.seed; items format: envy db.md "seed")
def seed_file(e):
    c = config.get_env_cfg(e)
    if c.get('seed'):
        return config.expand_placeholders(str(c['seed']), e, _NONE, _ws(), '')
    return osp.join(paths.kit_path('localenv-env'), f"{c.get('group')}.seed.json")   # lanes share their envs fixtures


def test_seed_item(e, it):
    """-> {state: ok | missing | drift (the value differs from expect) | error, got}."""
    log = config.log_file(e, 'seed')
    ck = it.get('check') or {}
    if ck.get('cmd'):
        code_ = run_shell(config.expand_placeholders(str(ck['cmd']), e, _NONE, _ws(), ''), log, config.env_vars(e, {}), 120)
        return {'state': {0: 'ok', 1: 'missing'}.get(code_, 'error'), 'got': f'exit {code_}'}
    if not ck.get('sql'):
        return {'state': 'error', 'got': 'no check'}
    err = run_hook(e, 'query', {'sql': str(ck['sql'])})
    if err:
        return {'state': 'error', 'got': err}
    v = str(next((x for x in HOOK_OUT if str(x).strip()), '')).strip()
    want = str(ck['expect']) if ck.get('expect') else r'^[1-9]\d*$'
    return {'state': 'missing' if not v or v == '0' else 'drift' if not re.search(want, v, re.I) else 'ok', 'got': v}


def get_seed_skip_why(it, r):
    """Why seed skips a create (drift needs create.upsert: an insert adds rows); None = it runs."""
    cr = it.get('create') or {}
    if r.get('state') == 'blocked':
        return f"{r.get('got')} first"
    if r.get('state') == 'error':
        return f"check failed: {r.get('got')}"
    if not cr.get('cmd'):
        return 'no create.cmd'
    if r.get('state') != 'drift':
        return None
    if not cr.get('upsert'):
        return 'create.upsert not set'
    mt = re.match(r'^\^(\d+)\$$', str((it.get('check') or {}).get('expect') or ''))
    try:
        got = int(str(r.get('got')).strip())
    except ValueError:
        got = None
    if mt and got is not None and int(mt.group(1)) < got:
        return f"has {r.get('got')}, expects {mt.group(1)}: remove extras by hand"
    return None


def get_missing_routines(e):
    """The tool's missingRoutines verb: routines a scope's applied migrations made that it lacks -> [{schema; names; files}]."""
    tool = code.get_mig_tool(e)
    if code.test_mig_verb(tool, 'missingRoutines'):
        return code.mig_verb(tool, 'missingRoutines', {'e': e})
    return None


def reset_missing_routines(e, s):
    """rerunRoutines: a scope's missing routines made pending -> notes."""
    tool = code.get_mig_tool(e)
    if code.test_mig_verb(tool, 'rerunRoutines'):
        return code.mig_verb(tool, 'rerunRoutines', {'e': e, 'schema': s})
    return None


def run_seed(e, check=False, tables=None):
    """Seed check / create -> its output lines. tables (a restore's fallback): the items naming one (schema.table or table) + their needs."""
    global SEED_BAD
    f = seed_file(e)
    if not osp.exists(f):
        raise RuntimeError(f'[{e}] no seed file {f} (envs.{e}.seed)')
    with open(f, encoding='utf-8-sig') as fh:
        items = _x((json.load(fh) or {}).get('items'))
    tables = list(tables or [])
    if tables:
        short = [t.split('.', 1)[-1] for t in tables]
        pick = [i.get('name') for i in items if [t for t in _x(i.get('tables')) if t in tables or t in short]]
        for _ in range(10):   # param-ok: dependency closure depth bound
            pick = list(dict.fromkeys(x for x in pick + [n for i in items if i.get('name') in pick for n in _x(i.get('needs'))] if x))
        if pick:
            items = [i for i in items if i.get('name') in pick]
    res, lines, skipped = {}, [], []
    for it in items:
        blocked = [n for n in _x(it.get('needs')) if res.get(n) != 'ok']
        r = {'state': 'blocked', 'got': f"needs {', '.join(blocked)}"} if blocked else test_seed_item(e, it)
        why = get_seed_skip_why(it, r) if not check and r['state'] != 'ok' else None
        cr = it.get('create') or {}
        if not check and r['state'] in ('missing', 'drift') and not why:
            code_ = run_shell(config.expand_placeholders(str(cr.get('cmd')), e, _NONE, _ws(), ''), config.log_file(e, 'seed'), config.env_vars(e, {}), 600)
            if code_:
                r = {'state': 'error', 'got': f"create {get_shell_why(code_)}: {' | '.join(_last(SHELL_OUT, 2))}"}
            else:
                r = test_seed_item(e, it)
                r['created'] = True
            if r['state'] != 'ok':
                why = f"create ran, still {r['state']}: {r['got']}{shared_builds.get_seed_down_hint(e) or ''}"
        res[str(it.get('name'))] = r['state']
        if why:
            skipped.append(f"{it.get('name')} ({why})")
        if r['state'] == 'ok':
            tail = ' (created)' if r.get('created') else ''
        else:
            how = f"; how: {it['how']}" if it.get('how') and r['state'] != 'blocked' and (why or (r['state'] == 'missing' and not cr.get('cmd'))) else ''
            tail = f" - {why if why else r['got']}{how}"
        lines.append(f"  {r['state'].upper():<8} {it.get('name')}{tail}")
    if not tables:
        try:
            gs = _x(get_missing_routines(e))
        except Exception as ex:
            res['routines'] = 'error'
            items.append({'name': 'routines'})
            lines.append(f'  ERROR    routines - {first_line(ex)}')
            gs = []
        for g in gs:
            if not g.get('schema'):
                continue
            res[f"routines:{g['schema']}"] = 'drift'
            items.append({'name': f"routines:{g['schema']}"})
            lines.append(f"  DRIFT    routines:{g['schema']} - {', '.join(_x(g.get('names')))} missing, {g.get('history') or 'the migration history'} says {', '.join(_x(g.get('files')))} ran; how: delete those rows in {g['schema']}, reset its migration skip marker (restore.after) and restart the service")
    bad = [k for k in res if res[k] != 'ok']
    if not tables:
        def put(x):
            x['seed'] = {'at': config.now(), 'ok': not bad, 'missing': [k for k in bad if res[k] in ('missing', 'blocked')],
                         'drift': [k for k in bad if res[k] in ('drift', 'error')]}
        state.update_state(e, put)
    config.event(e, 'seed', {'check': bool(check), 'bad': bad})
    out = [f"[{e}] seed{' -Check' if check else ''}" + (f" ({len(items)} item(s) for {', '.join(tables)})" if tables else '') + f': {len(items) - len(bad)}/{len(items)} ok ({f})']
    out += lines
    if skipped:
        out.append(f"[{e}] seed could not create {len(skipped)}: {'; '.join(skipped)}")
    if not bad and not check and not tables:
        try:
            n = new_mark(e, lane_standard.new_kit_name('baseline', e), 'baseline', None)
        except Exception as ex:   # the seed itself is green
            n = None
            out.append(f'[{e}] no baseline mark: {first_line(ex)}')
        if n:
            out.append(f'[{e}] mark {n}: restore -Mark {n} brings the env back to this seed')
    if bad:
        SEED_BAD = True
    return out
