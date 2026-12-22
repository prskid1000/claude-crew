"""envy db presets: db.engine presets, engine dispatch, marks, flashback, snapshot marks, temp watchdog, buffer pool, doctor rows.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L20-75 value helpers · L78-108 presets · L111-191 engine dispatch · L194-301 marks · L304-400 snapshot marks ·
  L403-517 temp · L520-634 pool"""
import ctypes, datetime, json, math, os, re, time, urllib.request, uuid
import os.path as osp

from _kit import adapters, config as kc, log, paths, proc, params
from envy.lib import config, state, code, db, procs, daemon, cleanup, verbs, shared_builds, db_engines, lane_standard, \
    tenant_models, tenant_schema, kitlib

DB_PRESETS = True   # envy.py checks this module is loaded (db.engine presets)
_PRESETS = {}       # engine -> { port, query, exec, jdbc, passwordEnv, marks }
DB_FLASHBACK_PY = osp.join(osp.dirname(osp.dirname(osp.abspath(__file__))), 'adapters', 'db_flashback.py')
DB_TEMP_OFF = {}    # env -> why: the server lacks the engine's temp columns (mariadb < 11.5): no watchdog, said once
DB_POOL_IDLE_SINCE = None
GB, MB, KB = 1024 ** 3, 1024 ** 2, 1024


# ---- value helpers: scalar string/numeric formatting helpers
def _s(v):
    """Stringify scalars (None -> '', bools True/False, integral floats without .0, sequences space-joined)."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, float):
        return _n(v)
    if isinstance(v, (list, tuple)):
        return ' '.join(_s(x) for x in v)
    return str(v)


def _n(x):
    """A [double] as the former shell prints it (7.0 -> 7)."""
    x = float(x)
    return str(int(x)) if x.is_integer() and abs(x) < 1e15 else repr(x)


def _d(v):
    """[double]$v: None / '' -> 0."""
    try:
        return float(v) if v not in (None, '') else 0.0
    except (TypeError, ValueError):
        return 0.0


def _l(v):
    """[long]$v: banker's rounding like .NET."""
    return int(round(_d(v)))


def _ieq(a, b):
    return _s(a).lower() == _s(b).lower()


def _first(ex):
    return str(ex).split('\n')[0]


def _ci_get(d, k):
    """A former-shell member / hashtable lookup: case-insensitive key."""
    if not isinstance(d, dict):
        return None
    if k in d:
        return d[k]
    return next((v for x, v in d.items() if str(x).lower() == str(k).lower()), None)


def _db(e):
    return config.get_env_cfg(e).get('db') or {}


def _row(level, what):
    return {'level': level, 'what': what}


# ---- presets: the db-engine adapters fill the query / exec / jdbc / passwordEnv an env leaves unset
def _fill_env_presets():
    for en, a in (adapters.ADAPTERS.get('db-engine') or {}).items():
        _PRESETS[en] = {'port': a.get('defaultPort'), 'query': a.get('query'), 'exec': a.get('exec'), 'jdbc': a.get('jdbc'),
                        'passwordEnv': a.get('passwordEnv'), 'marks': bool(a.get('supportsMarks'))}
    L = config.le() or {}
    alias = getattr(db_engines, 'DB_ALIAS', {}) or {}
    for n, c in (L.get('envs') or {}).items():
        dbc = (c or {}).get('db')
        if not isinstance(dbc, dict):
            continue
        if dbc.get('engine') and alias.get(_s(dbc['engine']).lower()):
            dbc['engine'] = alias[_s(dbc['engine']).lower()]
        p = _PRESETS.get(_s(dbc['engine']).lower()) if dbc.get('engine') else None
        if not p:
            continue
        port = dbc['port'] if dbc.get('port') else p['port']
        h = dbc['host'] if dbc.get('host') else '127.0.0.1'
        v = {'H': h, 'P': port, 'U': _s(dbc.get('user')), 'N': _s(dbc.get('name')),
             'URI': dbc['uri'] if dbc.get('uri') else f"mongodb://{h}:{_s(port)}/{_s(dbc.get('name'))}"}
        for pk in ('query', 'exec', 'jdbc', 'passwordEnv'):
            if p.get(pk) and not dbc.get(pk):
                t = str(p[pk])
                if not v['U']:   # no db.user: drop the flag, not just its value
                    t = re.sub(r'\s-[uU]\s\{U\}', '', t)
                for x in v:
                    t = t.replace('{' + x + '}', _s(v[x]))
                dbc[pk] = t


_fill_env_presets()


# ---- engine dispatch: the env's db.engine adapter; a verb it lacks refuses (never the mysql client for another engine)
def get_db_engine_name(e):
    return _s(_db(e).get('engine')).lower()


def get_db_engine(e):
    n = get_db_engine_name(e)
    return (adapters.ADAPTERS.get('db-engine') or {}).get(n) if n else None


def db_engine(e, verb, a=None):
    """Dispatch verb to env e's registered db-engine adapter, injecting e into args."""
    a = {} if a is None else a
    n, ad = get_db_engine_name(e), get_db_engine(e)
    if not ad or not callable(ad.get(verb)):
        raise RuntimeError(f"engine {n if n else '(db.engine unset)'}: verb {verb} not implemented")
    a['e'] = e
    return ad[verb](a, verb)


def db_sql(e, sql, sec=120):
    return db_engine(e, 'sql', {'sql': sql, 'sec': sec})


def db_sql_fix(e, q, who):
    """envy.py sql -Fix (ENV-FIX): one DML statement with WHERE by the coordinator, kitty or datay, on a lane DB this machine runs."""
    c = config.get_env_cfg(e)
    dbc = c.get('db') or {}
    port = _s(dbc.get('port'))
    shared = [n for n in config.env_names() if n != e and _s((config.get_env_cfg(n).get('db') or {}).get('port')) == port]
    body = q.strip().rstrip(';')
    why = None
    if who != 'main' and not re.match(r'^(kitty|datay)\b', who, re.I):
        why = f'agent {who} (coordinator, kitty or datay only)'
    elif not re.match(r'^\s*(delete|update|insert|replace)\b', q, re.I | re.S) or ';' in body \
            or re.search(r'\b(drop|alter|create|truncate|grant|revoke|rename|outfile|dumpfile)\b', q, re.I):
        why = 'one INSERT / UPDATE / DELETE / REPLACE statement, no DDL'
    elif re.match(r'^\s*(delete|update)\b', q, re.I) and not re.search(r'\bwhere\b', q, re.I):
        why = 'an UPDATE / DELETE needs a WHERE'
    elif not c.get('lane'):
        why = f'[{e}] is no local lane env'
    elif dbc.get('host') and _s(dbc['host']).lower() not in ('127.0.0.1', 'localhost', '::1'):
        why = f"[{e}] db.host {_s(dbc['host'])} is remote"
    elif not port or port not in [_s(s.get('port')) for s in config.env_services(e)]:
        why = f'[{e}] db.port {port} is no port of its own services (a shared or base server)'
    elif shared:
        why = f"[{e}] db.port {port} is shared with {', '.join(shared)}"
    else:
        scopes = [str(x) for x in (db.get_data_scopes(e) or [])]
        out = [m.group(1) for m in re.finditer(r'\b(?:from|update|into|join)\s+`?(\w+)`?\.', q, re.I) if m.group(1).lower() not in [x.lower() for x in scopes]]
        if out:
            why = f"schema {', '.join(out)} is outside the mark's scopes ({', '.join(scopes)}): a restore could not undo it"
    if not why and (get_db_engine_name(e) not in ('mysql', 'mariadb') or not test_db_marks(e)):   # ROW_COUNT() is MySQL's: a snapshot engine would run the DML, then fail
        why = f'[{e}] db.engine {_s(_db(e).get("engine"))} has no affected-row count here (mysql / mariadb only)'
    if why:
        raise RuntimeError(f'sql -Fix refused: {why}')
    mk = db.new_mark(e, 'before-sql-fix', 'owner')
    if not mk:
        raise RuntimeError(f'sql -Fix refused: [{e}] no DB mark possible (an engine with marks): nothing to restore from')
    rows = list(db_sql(e, f'{body}; SELECT ROW_COUNT()', 600) or [])
    n = rows[-1][0] if rows and isinstance(rows[-1], (list, tuple)) else (rows[-1] if rows else None)
    config.event(e, 'sql-fix', {'by': who, 'mark': mk, 'rows': _s(n), 'sql': log.mask(q)})
    return f'[{e}] sql -Fix: {_s(n)} row(s); mark {mk}: envy.py restore -Env {e} -Mark {mk} undoes it'


def db_query_verb(e, sql):
    """Run sql through the engine's sql verb (fallback when no db.query hook exists), storing rows in db.HOOK_OUT."""
    try:
        db.HOOK_OUT = ['\t'.join(_s(x) for x in (r if isinstance(r, (list, tuple)) else [r])) for r in (db_sql(e, sql, db.hook_timeout(e, 'query')) or [])]
        return None
    except Exception as ex:
        db.HOOK_OUT = [str(ex)]
        return f'db.query (engine sql) failed: {_first(ex)}'


def get_db_pos(e):
    return db_engine(e, 'pos')


def get_db_binlogs(e):
    return list(db_engine(e, 'binlogs') or [])


# ---- marks: binlog positions (mysql / mariadb); a mark costs zero bytes, the binlog keeps the changes after it
def test_db_marks(e):
    return bool((get_db_engine(e) or {}).get('supportsMarks'))


def test_cascade_guard(e):
    """db.cascadeGuard (default false): the cascade guard's triggers on this env."""
    return _s(_db(e).get('cascadeGuard')).lower() == 'true' and test_db_marks(e)


def db_pos_key(fp):
    """'<file>:<pos>' -> [file number, position]: marks compare in binlog order."""
    parts = re.split(r':(?=\d+$)', fp)
    f, p = parts[0], (parts[1] if len(parts) > 1 else None)
    m = re.search(r'\d+$', f)
    return [int(m.group(0)) if m else 0, _l(p)]


def test_db_pos_before(a, b):
    x, y = db_pos_key(a), db_pos_key(b)
    return x[0] < y[0] or (x[0] == y[0] and x[1] < y[1])


def db_fb(e, verb, rest, fail=False):
    """db_flashback.py <verb> (plan / apply / slice / structure / touched) -> its JSON; fail: a refusal or error raises."""
    c = db_engines.db_conn(e) or {}
    rest = list(rest or [])
    ht = [x for x in (kc.setting('migrations.historyTables', []) or []) if x]
    if ht:   # migration history tables: never flashed back
        rest += ['--tool', f"(?i)^({'|'.join(re.escape(_s(x)) for x in ht)})$"]
    # the options go in an @file (argparse, one per line): a restore's skip / exclude lists outgrow the 8191-char cmd.exe limit
    arg_file = osp.join(paths.kit_path('tmp', create=True), f'kit-dbfb-{os.getpid()}-{uuid.uuid4().hex[:8]}.args')
    lines = [_s(x) for x in rest + ['--host', c.get('host'), '--port', c.get('port'), '--user', c.get('user'), '--mysql', c.get('mysql'),
                                     '--mysqlbinlog', c.get('mysqlbinlog'), '--mysqldump', c.get('mysqldump')]]
    with open(arg_file, 'w', encoding='utf-8', newline='') as fh:
        fh.write(''.join(x + os.linesep for x in lines))
    try:
        with config.with_env(config.env_vars(e, {})):
            r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', DB_FLASHBACK_PY, verb, f'@{arg_file}'], timeout=7200)   # param-ok: hang bound
    finally:
        try:
            os.remove(arg_file)
        except OSError:
            pass
    try:
        j = json.loads(r.out)
    except (ValueError, TypeError):
        j = None
    if j is None:   # an empty object is truthy in the former shell: only no JSON fails
        raise RuntimeError(f"db_flashback.py {verb} failed (exit {r.code}): {' | '.join(_s(r.err).split(chr(10))[-3:])}")
    if j.get('error') and (fail or verb not in ('apply', 'structure')):
        raise RuntimeError(f"db_flashback.py {verb}: {j['error']}")
    return j


def run_db_flashback(e, from_, to, schemas, skip=None, exclude=None, apply=False):
    a = ['--from', from_, '--schemas', ','.join(schemas or [])]
    if to:
        a += ['--to', to]
    if skip:
        a += ['--skip', ','.join(skip)]
    ex = [x for x in (exclude or []) if x]
    if ex:
        a += ['--exclude', ','.join(ex)]
    return db_fb(e, 'apply' if apply else 'plan', a)


def install_db_guard(e, remove=False):
    """The cascade guard (db_flashback.py guard): triggers journal the child rows the binlog would miss; remove: gone. -> its JSON."""
    a = ['--schemas', ','.join(str(x) for x in (db.env_schemas(e) or []))]
    if remove:
        a.append('--remove')
    return db_fb(e, 'guard', a, fail=True)


def get_db_mark_doctor(e):
    """Doctor rows for marks: binlog on, ROW, FULL images, FULL metadata, retention vs the marks kept; installs the guard."""
    if not test_db_marks(e):
        return []
    out, w = [], {}
    try:
        for row in db_sql(e, "SHOW GLOBAL VARIABLES WHERE Variable_name IN ('log_bin', 'binlog_format', 'binlog_row_image', 'binlog_row_metadata', 'binlog_expire_logs_seconds')") or []:
            w[row[0]] = row[1]
    except Exception as ex:
        return [_row('WARN', f'db marks: {_first(ex)}')]
    if not _ieq(w.get('log_bin'), 'ON'):
        out.append(_row('WARN', 'db marks: log_bin is OFF: no marks or restores (enable log-bin in the server config, restart it)'))
    if not _ieq(w.get('binlog_format'), 'ROW'):
        out.append(_row('WARN', f"db marks: binlog_format {_s(w.get('binlog_format'))}: restores need ROW (SET PERSIST binlog_format = 'ROW')"))
    if not _ieq(w.get('binlog_row_image'), 'FULL'):
        out.append(_row('WARN', f"db marks: binlog_row_image {_s(w.get('binlog_row_image'))}: restores need FULL (SET PERSIST binlog_row_image = 'FULL')"))
    if w.get('binlog_row_metadata') and not _ieq(w['binlog_row_metadata'], 'FULL'):
        out.append(_row('WARN', f"db marks: binlog_row_metadata {_s(w['binlog_row_metadata'])}: a table changed after a mark cannot be restored by column name (SET PERSIST binlog_row_metadata = 'FULL')"))
    days, need = _d(w.get('binlog_expire_logs_seconds')) / 86400, _d(params.param('localEnv.marks.keepDays'))
    if 0 < days < need:
        out.append(_row('WARN', f'db marks: the binlog keeps {_n(round(days, 1))} d < marks.keepDays {_n(need)} d: older marks expire (SET PERSIST binlog_expire_logs_seconds = {int(round(need * 86400))})'))
    c = db_engines.db_conn(e) or {}
    if not proc.which(_s(c.get('mysqlbinlog'))):
        out.append(_row('FAIL', f"db marks: {_s(c.get('mysqlbinlog'))} not found (db.bin = the client folder)"))
    if not _ieq(w.get('log_bin'), 'ON') or not test_cascade_guard(e):
        return out
    try:
        g = install_db_guard(e)
        if g.get('installed') or g.get('removed'):
            out.append(_row('OK', f"cascade guard: {_s(g.get('installed'))} trigger(s) installed, {_s(g.get('removed'))} removed, {_s(g.get('kept'))} kept on {_s(g.get('parents'))} parent table(s)"))
    except Exception as ex:
        out.append(_row('WARN', f'cascade guard not installed: a restore past a cascading delete seeds the child tables ({_first(ex)})'))
    return out


# ---- snapshot marks: (sqlserver, sqlite, oracle, elasticsearch, opensearch: an engine with a revert verb): the mark's pos names its
# snapshot (or SCN); restore = the engine's revert of the scopes, later marks dropped
def test_db_snap(e):
    return callable((get_db_engine(e) or {}).get('revert'))


def new_db_snap_pos():
    return f'kitsnap{int(time.time() * 1000)}:0'


def get_db_snap_file(e, pos, ext):
    d = osp.join(code.mig_root(e), 'snaps')
    os.makedirs(d, exist_ok=True)
    return osp.join(d, f"{pos.split(':')[0]}{ext}")


def db_snap_rest(e, method, path, body=None):
    """Call OpenSearch/Elasticsearch _snapshot/kit-marks REST API and parse JSON or raw response text."""
    c = db_engines.db_conn(e) or {}
    url = f"http://{_s(c.get('host'))}:{_s(c.get('port'))}/_snapshot/kit-marks/{path}"
    data, hd = None, {}
    if body is not None:
        data, hd = json.dumps(body, separators=(',', ':')).encode('utf-8'), {'Content-Type': 'application/json'}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=hd, method=method), timeout=900) as r:   # param-ok: hang bound
            t = r.read().decode('utf-8', 'replace')
    except Exception as ex:
        raise RuntimeError(f'snapshot repository kit-marks: {_first(ex)} (register it: PUT _snapshot/kit-marks {{ type: fs, settings: {{ location }} }} under path.repo)')
    try:   # Invoke-RestMethod parses JSON, else the text
        return json.loads(t)
    except ValueError:
        return t


def add_db_snap(e, pos, scopes):
    if callable((get_db_engine(e) or {}).get('snap')):
        return db_engine(e, 'snap', {'pos': pos, 'scopes': scopes})
    return None


def update_snap_marks(e):
    """Daily: marks whose snapshot is gone expire; snapshots no mark holds (pruned past marks.max) are dropped."""
    ad = get_db_engine(e) or {}
    if not callable(ad.get('binlogs')):
        return f"[{e}] marks: {len([m for m in (state.read_state(e).get('marks') or []) if m])} kept (an SCN mark past the undo retention is refused at restore)"
    live = list(db_engine(e, 'binlogs') or [])
    o = {'gone': [], 'held': []}

    def change(x):
        ms = [m for m in (x.get('marks') or []) if m]
        o['gone'] = [m for m in ms if _s(m.get('pos')).split(':')[0] not in live]
        o['held'] = [_s(m.get('pos')).split(':')[0] for m in ms]
        if o['gone']:
            names = [m.get('name') for m in o['gone']]
            x['expiredMarks'] = [n for n in list(x.get('expiredMarks') or []) + names if n][-10:]
            x['marks'] = [m for m in (x.get('marks') or []) if m and m.get('name') not in names]
    state.update_state(e, change)
    young = int((time.time() - 600) * 1000)   # a snapshot New-Mark has not recorded yet is no orphan
    for t in live:
        m = re.match(r'^kitsnap(\d+)$', _s(t), re.I)
        if m and int(m.group(1)) < young and t not in o['held']:
            try:
                db_engine(e, 'unsnap', {'pos': f'{t}:0'})
            except Exception:
                pass
    gone = f", expired (snapshot gone): {', '.join(_s(m.get('name')) for m in o['gone'])}" if o['gone'] else ''
    return f"[{e}] marks: {len([m for m in (state.read_state(e).get('marks') or []) if m])} kept{gone}"


def get_snap_restore_plan(e, m, schemas):
    """A snapshot restore's plan (RestorePlanText shape): the scopes back whole; refused when its snapshot is gone."""
    p = {'statements': 0, 'tables': {}, 'steps': [], 'drops': [], 'renames': [], 'objects': [], 'objectDrops': [], 'fallback': [], 'warnings': [],
         'refused': [], 'bytes': 0, 'to': '', 'snapshot': f"{', '.join(schemas or [])} back whole to mark {_s(m.get('name'))} ({_s(m.get('pos'))})"}
    if callable((get_db_engine(e) or {}).get('binlogs')) and _s(m.get('pos')).split(':')[0] not in list(db_engine(e, 'binlogs') or []):
        p['refused'] = [f"mark {_s(m.get('name'))}: its snapshot is gone"]
    return p


def snap_restore_db(e, m, schemas):
    """Writers stopped: the engine's revert; its fallback tables seed (db.restore_fallback); marks after it dropped; None = ok."""
    try:
        r = db_engine(e, 'revert', {'pos': m.get('pos'), 'scopes': schemas}) or {}
    except Exception as ex:
        return f'snapshot revert failed: {_first(ex)}'
    db.RESTORE_FALLBACK = [x for x in (r.get('fallback') or []) if x]
    later = [x for x in (state.read_state(e).get('marks') or []) if x and test_db_pos_before(_s(m.get('pos')), _s(x.get('pos')))]
    for x in later:
        try:
            if callable((get_db_engine(e) or {}).get('unsnap')):
                db_engine(e, 'unsnap', {'pos': x.get('pos')})
        except Exception:
            pass
    names = [x.get('name') for x in later]
    state.update_state(e, lambda x: x.__setitem__('marks', [y for y in (x.get('marks') or []) if y and y.get('name') not in names]))
    config.event(e, 'restore-db', {'mark': m.get('name'), 'snapshot': True, 'fallback': [f.get('table') for f in db.RESTORE_FALLBACK if isinstance(f, dict)],
                                   'warnings': list(r.get('warnings') or [])})
    return None


# ---- temp: per connection temp on disk (the engine's tempSql), the watchdog; server caps (mysql)
def test_db_temp(e):
    return bool((get_db_engine(e) or {}).get('supportsTemp'))


def test_db_temp_use(e):
    return bool((get_db_engine(e) or {}).get('tempSql')) and not DB_TEMP_OFF.get(e)


def get_db_temp_use(e):
    """-> [{ id, gb, secs, query }] per connection, most temp first (sleeping ones too)."""
    if not test_db_temp_use(e):
        return []
    try:
        rows = list(db_sql(e, _s(get_db_engine(e).get('tempSql'))) or [])
    except Exception as ex:
        if not re.search(r'Unknown column|does not exist|Invalid column|invalid identifier', str(ex), re.I):
            raise
        DB_TEMP_OFF[e] = _first(ex)
        kitlib.warn(f'[{e}] db temp: {DB_TEMP_OFF[e]}: no per-connection temp here')
        rows = []
    return [{'id': _s(r[0]).strip(), 'gb': _d(r[1]), 'secs': _l(r[2]), 'query': _s(r[3])} for r in rows]


def stop_db_conn(e, id_):
    return db_engine(e, 'kill', {'id': id_})


def _temp_max(e):
    t = _db(e).get('tempMaxGB')
    return _d(t if t else params.param('localEnv.db.tempMaxGB'))


def db_temp_watch(e):
    """The controller's watchdog: the connection using the most temp above db.tempMaxGB is killed -> its line, else None."""
    mx = _temp_max(e)
    use = get_db_temp_use(e)
    top = use[0] if use else None
    if not top or top['gb'] <= mx:
        return None
    stop_db_conn(e, top['id'])
    return f"killed db connection {top['id']}: {_n(top['gb'])} GB temp > db.tempMaxGB {_n(mx)}, {top['secs']} s: {log.mask(top['query'])}"


def _total_gb():
    """Return physical RAM size in GB."""
    if os.name == 'nt':
        class MS(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong), ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong), ('ullTotalVirtual', ctypes.c_ulonglong),
                        ('ullAvailVirtual', ctypes.c_ulonglong), ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys / GB
    return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / GB


def _gb(b):
    return round(_d(b) / GB, 2)


def get_db_temp_doctor(e):
    """Doctor rows: the server's temp caps, SELECT timeout, slow log, the datadir watched."""
    if not test_db_temp(e):
        return []
    w = {}
    try:
        for row in db_sql(e, "SHOW GLOBAL VARIABLES WHERE Variable_name IN ('temptable_max_ram', 'temptable_max_mmap', 'innodb_temp_data_file_path', 'max_execution_time', 'slow_query_log', 'log_output', 'datadir')") or []:
            w[row[0]] = row[1]
    except Exception as ex:
        return [_row('WARN', f'db temp: {_first(ex)}')]
    mx = _temp_max(e)
    tp = _s(w.get('innodb_temp_data_file_path'))
    m = re.search(r':max:(\d+)([KMG])', tp, re.I)
    ib = float(m.group(1)) * {'K': KB, 'M': MB, 'G': GB}[m.group(2).upper()] if m else (0 if not re.search('autoextend', tp, re.I) else -1)
    bad = []
    if ib < 0:
        bad.append('ibtmp1 has no max: it grows until the disk is full (server config [mysqld] innodb_temp_data_file_path = ibtmp1:12M:autoextend:max:1G, restart)')
    elif _gb(ib) > mx:
        bad.append(f'ibtmp1 max {_n(_gb(ib))} GB > db.tempMaxGB {_n(mx)}')
    if _gb(w.get('temptable_max_mmap')) > mx:
        bad.append(f"temptable_max_mmap {_n(_gb(w.get('temptable_max_mmap')))} GB > db.tempMaxGB {_n(mx)} (SET PERSIST temptable_max_mmap = {int(round(min(4, mx) * GB))})")
    try:
        ram = float(_total_gb())   # param-ok: MySQL's 1/8-of-RAM rule
    except Exception:
        ram = 0
    if ram and _gb(w.get('temptable_max_ram')) > ram / 8:
        bad.append(f"temptable_max_ram {_n(_gb(w.get('temptable_max_ram')))} GB > 1/8 of RAM (SET PERSIST temptable_max_ram = 1073741824)")
    if _s(w.get('max_execution_time')) == '0':
        bad.append('max_execution_time 0: a SELECT runs unbounded (SET PERSIST max_execution_time = 600000)')
    # K103: lanes run low-write (log-output=NONE, slow log off by decision): off on purpose is no WARN
    slow_off = _ieq(w.get('log_output'), 'NONE') or _s(((_db(e).get('expect') or {}).get('slow_query_log'))).upper() in ('OFF', '0')
    if not _ieq(w.get('slow_query_log'), 'ON') and not slow_off:
        bad.append(f"slow_query_log {_s(w.get('slow_query_log'))}: no record of the query that filled the disk (SET PERSIST slow_query_log = ON)")

    def nz(p):   # batch output escapes backslashes; a folder ends in the OS separator (macOS / Linux: never \Users\...)
        return _s(p).replace('\\\\', '\\').replace('\\', os.sep).replace('/', os.sep).rstrip(os.sep) + os.sep
    dd = nz(w.get('datadir')) if _s(w.get('datadir')).strip() else None
    wt = [nz(x) for x in (kc.setting('storage.watch', []) or []) if _s(x).strip()]
    if dd and not [x for x in wt if dd.lower().startswith(x.lower())]:
        bad.append(f"storage.watch lacks the db datadir {dd.rstrip(os.sep)} (kit.local.json storage.watch): the disk guard does not size it")
    try:
        r = list(db_sql(e, "SELECT COUNT(*) FROM information_schema.USER_PRIVILEGES WHERE PRIVILEGE_TYPE IN ('PROCESS', 'SUPER')") or [])
        pv = _s(r[0]) if r else ''
    except Exception:
        pv = ''
    if pv == '0':
        bad.append('the db user lacks PROCESS: dbtemp and the watchdog see only their own connection (GRANT PROCESS, CONNECTION_ADMIN)')
    out = [_row('WARN', f'db temp: {b}') for b in bad]
    if not bad:
        ibt = f'max {_n(_gb(ib))} GB' if ib else 'fixed size'
        out.append(_row('OK', f"db temp: temptable_max_ram {_n(_gb(w.get('temptable_max_ram')))} GB, temptable_max_mmap {_n(_gb(w.get('temptable_max_mmap')))} GB, ibtmp1 {ibt}, "
                              f"max_execution_time {_n(_l(w.get('max_execution_time')) / 1000)} s, slow log {'on' if _ieq(w.get('slow_query_log'), 'ON') else 'off (low-write)'}, watchdog at {_n(mx)} GB"))
    return out


# ---- pool: db.bufferPool (mysql) = innodb_buffer_pool_size busyMB (2048) while a lease or train is live on any env of this db
#      server, idleMB (256) once none was for idle.graceMinutes; online, chunk-aligned, one resize at a time, never mid switch-over
def get_db_pool_vars(e):
    v = {}
    for r in db_sql(e, "SHOW GLOBAL VARIABLES WHERE Variable_name IN ('innodb_buffer_pool_size', 'innodb_buffer_pool_chunk_size', 'innodb_buffer_pool_instances')") or []:
        v[r[0]] = _l(r[1])
    return v


def run_db_pool(e, now=False):
    """Resize MySQL innodb_buffer_pool_size online between busyMB (active lease/train) and idleMB (idle past grace)."""
    global DB_POOL_IDLE_SINCE
    b = _db(e).get('bufferPool')
    if not b or not test_db_temp(e):
        return None
    me = db_engines.db_conn(e) or {}
    key = f"{_s(me.get('host'))}:{_s(me.get('port'))}"
    sts = []
    for n in config.env_names():
        if test_db_temp(n):
            c = db_engines.db_conn(n) or {}
            if f"{_s(c.get('host'))}:{_s(c.get('port'))}" == key:
                sts.append(state.read_state(n))
    if [s for s in sts if isinstance(s.get('train'), dict) and _s(s['train'].get('phase')).lower().startswith('switching')]:
        return None   # a train switching over: never under it
    b = b if isinstance(b, dict) else {}
    busy = bool([s for s in sts if s.get('leases') or s.get('train')])
    if busy:
        DB_POOL_IDLE_SINCE = None
    elif not DB_POOL_IDLE_SINCE:
        DB_POOL_IDLE_SINCE = datetime.datetime.now()
    if not busy and not now and (datetime.datetime.now() - DB_POOL_IDLE_SINCE).total_seconds() / 60 < _d(params.param('idle.graceMinutes', 10)):
        return None
    mb = _d((b.get('busyMB') or 2048) if busy else (b.get('idleMB') or 256))
    v = get_db_pool_vars(e)
    unit = max(1, v.get('innodb_buffer_pool_chunk_size') or 0) * max(1, v.get('innodb_buffer_pool_instances') or 0)
    want = int(math.ceil(mb * MB / unit) * unit)
    if want == v.get('innodb_buffer_pool_size'):
        return None
    rs = {}
    for r in db_sql(e, "SHOW GLOBAL STATUS LIKE 'Innodb_buffer_pool_resize_status%'") or []:
        rs[r[0]] = _s(r[1])
    code_ = _ci_get(rs, 'Innodb_buffer_pool_resize_status_code')
    has_code = any(k.lower() == 'innodb_buffer_pool_resize_status_code' for k in rs)
    st = _ci_get(rs, 'Innodb_buffer_pool_resize_status')
    if (code_ not in ('0', '') if has_code else (st and not re.match(r'^Completed', st, re.I))):
        return None
    db_sql(e, f'SET GLOBAL innodb_buffer_pool_size = {want}')
    return f"db pool: innodb_buffer_pool_size {_l(_d(v.get('innodb_buffer_pool_size')) / MB)} -> {_l(want / MB)} MB ({'a lease or train is live' if busy else 'idle'})"


def _working_set_bytes(*names):
    """Sum process working set bytes across process names (tasklist on Windows, ps elsewhere)."""
    tot = 0
    for n in names:
        try:
            if os.name == 'nt':
                r = proc.run_exe('tasklist', ['/FO', 'CSV', '/NH', '/FI', f'IMAGENAME eq {n}.exe'], timeout=30)   # param-ok: hang bound
                for ln in r.out.splitlines():
                    f = [x.strip('"') for x in ln.split('","')]
                    if len(f) >= 5 and f[0].lower() == f'{n}.exe':
                        tot += int(re.sub(r'\D', '', f[4]) or 0) * 1024
            else:
                r = proc.run_exe('ps', ['-C', n, '-o', 'rss='], timeout=30)   # param-ok: hang bound
                tot += sum(int(x) for x in r.out.split() if x.isdigit()) * 1024
        except Exception:
            pass
    return tot


def get_db_pool_doctor(e):
    """Doctor row: the pool now, its two sizes, the server's RAM (Windows: the freed pool can stay in mysqld's working set until a restart)."""
    b = _db(e).get('bufferPool')
    if not b or not test_db_temp(e):
        return []
    try:
        v = get_db_pool_vars(e)
    except Exception as ex:
        return [_row('WARN', f'db pool: {_first(ex)}')]
    b = b if isinstance(b, dict) else {}
    ws = _working_set_bytes('mysqld', 'mariadbd')
    ram = f'{_l(ws / MB)} MB' if ws else 'unknown (no local mysqld)'
    return [_row('OK', f"db pool: innodb_buffer_pool_size {_l(_d(v.get('innodb_buffer_pool_size')) / MB)} MB (db.bufferPool busy {_s(b.get('busyMB') or 2048)} / idle {_s(b.get('idleMB') or 256)} MB); server RAM {ram}")]


def get_db_expect_doctor(e):
    """Doctor rows: db.expect { <server variable>: <value> } = the server settings the env wants."""
    x = _db(e).get('expect')
    if not test_db_marks(e) or not isinstance(x, dict) or not x:
        return []
    want = {k: _s(v) for k, v in x.items() if not k.startswith('_') and not (k == 'innodb_buffer_pool_size' and _db(e).get('bufferPool'))}   # db.bufferPool owns the pool
    if not want:
        return []
    cur = {}
    try:
        names = ', '.join("'" + k.replace("'", "''") + "'" for k in want)
        for r in db_sql(e, f'SHOW GLOBAL VARIABLES WHERE Variable_name IN ({names})') or []:
            cur[_s(r[0]).lower()] = r[1]
    except Exception as ex:
        return [_row('WARN', f'db.expect: {_first(ex)}')]

    def num(v):
        t = _s(v)
        m = re.match(r'^(\d+(?:\.\d+)?)([KMG])$', t, re.I)
        if m:
            return _n(float(m.group(1)) * {'K': KB, 'M': MB, 'G': GB}[m.group(2).upper()])
        if re.match(r'^\d+(\.\d+)?$', t):
            return _n(float(t))
        return t.upper()
    out = []
    for k in sorted(want, key=str.lower):
        c = cur.get(k.lower())
        if num(c) != num(want[k]):
            out.append(_row('WARN', f"db {k} = {_s(c) if c is not None else 'unknown'}, db.expect {want[k]} (server config [mysqld] {k} = {want[k]}; restart with no lease)"))
    return out
