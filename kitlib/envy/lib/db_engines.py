"""envy db engines: kind db-engine registrations, mysql client helpers, other clients' rows.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).

Props per engine: defaultPort, passwordEnv, supportsMarks, supportsTemp, query / exec / jdbc (command presets), schemaSizes, tempSql;
verbs fn(a, verb): sql {e, sql, sec[, db]} -> rows, pos, binlogs, snap, unsnap, revert, sizes, kill.
Sections: L18-48 private stand-ins · L51-97 mysql / mariadb ·
  L100-123 other clients (postgres, sqlserver, sqlite, oracle, mongodb) · L126-427 engines"""
import glob, json, os, re, ssl, time, urllib.error, urllib.request
import os.path as osp

from _kit import adapters, proc, params
from envy.lib import config, state, code, db, procs, daemon, cleanup, verbs, shared_builds, db_presets, lane_standard, \
    tenant_models, tenant_schema, kitlib   # noqa: F401 (siblings called at run time)

DB_ALIAS = {'postgresql': 'postgres', 'pg': 'postgres', 'mssql': 'sqlserver', 'mongo': 'mongodb'}


# ---- private stand-ins: _kit
def _ps_str(v):
    """Format scalar value consistently: None -> '', integral float without '.0'."""
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _http(method, url, body=None, timeout=30, headers=None, raise_errors=True):
    """HTTP JSON/text helper with TLS verification disabled for local/test endpoints -> (status, parsed JSON or text)."""
    data = None
    h = dict(headers or {})
    if body is not None:
        data = (body if isinstance(body, str) else json.dumps(body, separators=(',', ':'))).encode('utf-8')
        h.setdefault('Content-Type', 'application/json')
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=h)
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            status, text = r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as ex:
        if raise_errors:
            raise
        status, text = ex.code, ex.read().decode('utf-8', 'replace')
    try:
        return status, json.loads(text) if text.strip() else None
    except ValueError:
        return status, text


# ---- mysql / mariadb: the mysql client; its quoting (tenant schema model, liquibase checksum resets: mysql-family paths only)
def sql_q(v):
    return "'" + str(v).replace('\\', '\\\\').replace("'", "''") + "'"


def sql_id(n, engine=''):
    """An identifier quoted for the engine (db.engine): "x" for postgres / oracle / sqlite, [x] for sqlserver, `x` for the mysql family (KA8-29f W13)."""
    if engine in ('postgres', 'oracle', 'sqlite'):
        return '"' + str(n).replace('"', '""') + '"'
    if engine == 'sqlserver':
        return '[' + str(n).replace(']', ']]') + ']'
    return '`' + str(n).replace('`', '``') + '`'


def db_conn(e):
    """Resolve host, port, credentials, db name, and MySQL client binaries for env e."""
    d = config.get_env_cfg(e).get('db') or {}
    b = str(d['bin']) if d.get('bin') else ''
    eng = db_presets.get_db_engine(e) or {}
    port = d.get('port') or eng.get('defaultPort') or 3306
    return {'host': _ps_str(d['host']) if d.get('host') else '127.0.0.1', 'port': _ps_str(port), 'user': _ps_str(d.get('user')),
            'userArgs': ['-u', _ps_str(d['user'])] if d.get('user') else [],   # no db.user: no -u (the client's own default login)
            'name': _ps_str(d.get('name')),
            'mysql': osp.join(b, 'mysql') if b else 'mysql', 'mysqlbinlog': osp.join(b, 'mysqlbinlog') if b else 'mysqlbinlog',
            'mysqldump': osp.join(b, 'mysqldump') if b else 'mysqldump'}


def mysql_statement(e, sql, sec=120):
    """One statement through the mysql client (MYSQL_PWD from the env file) -> rows of fields; raises on failure.
    The Windows client under CPU load exited 0 and lost buffered output: --unbuffered + an end marker (a read retries, a write raises)."""
    c, end_mark = db_conn(e), '__kit_rows_end__'
    read = bool(re.match(r'^\s*(SELECT|SHOW|WITH)\b', sql, re.I)) and not re.search(
        r'(?i)\b(INSERT|UPDATE|DELETE|REPLACE|DROP|ALTER|CREATE|TRUNCATE|CALL|KILL|SET|OUTFILE|DUMPFILE)\b|;\s*\S', sql)
    t = 1
    while True:
        with config.with_env(config.env_vars(e, {})):   # stdin, never -e: a long statement overflows the command line
            r = proc.run_exe(c['mysql'], ['-h', c['host'], '-P', c['port'], *c['userArgs'], '-N', '-B', '--unbuffered'], sec,
                             stdin=f"{sql.rstrip().rstrip(';')};\nSELECT '{end_mark}';\n")
        if r.code:
            raise RuntimeError(f"mysql: {r.err if r.err else r.out}")
        lines = [x for x in re.split(r'\r?\n', r.out or '') if x]
        if lines and lines[-1] == end_mark:
            break
        if not read or t >= 3:
            raise RuntimeError(f"mysql: exit 0 without the end marker ({'3 tries' if read else 'a write: not retried, it may have run'}): {sql[:80]}")
        t += 1
    return [x.split('\t') for x in lines[:-1]]


# ---- other clients (postgres, sqlserver, sqlite, oracle, mongodb): the statement on stdin (None = argv only), rows = output lines
def db_cli_rows(e, exe, argv, stdin=None, sec=120, trim=False):
    """Rows split on tabs (trim: padded columns); the env file's variables (passwords) set for the call; raises on failure."""
    with config.with_env(config.env_vars(e, {})):
        r = proc.run_exe(exe, list(argv), sec or 120, stdin=None if stdin is None else str(stdin))
    if r.code:
        raise RuntimeError(f"{exe}: {r.err if r.err else r.out}")
    return [[f.strip() if trim else f for f in x.split('\t')] for x in re.split(r'\r?\n', r.out or '') if x.strip()]


def get_db_size_rows(e, statement):
    """Sizes through the engine's own sql verb -> 'scope TAB rows TAB MB' lines (the schemaSizes shape)."""
    return ['\t'.join(_ps_str(f) for f in (row if isinstance(row, (list, tuple)) else [row])) for row in db_presets.db_sql(e, statement)]


def mysql_pos(e):
    """Query current binlog file:pos on env e (supporting MySQL 8.0 and 8.4+), raising if log_bin is off."""
    try:
        row = (mysql_statement(e, 'SHOW MASTER STATUS') or [None])[0]
    except Exception:   # 8.4+ renamed it
        row = (mysql_statement(e, 'SHOW BINARY LOG STATUS') or [None])[0]
    if not row or not row[0]:
        raise RuntimeError('no binlog position (log_bin is OFF?): envy.py doctor')
    return f'{row[0]}:{row[1]}'


# ---- engines: one registration each (parity.json db-engine)
def _trim_sql(s):
    return str(s).rstrip().rstrip(';')


def _kill_check(a, pat, what):
    if not re.match(pat, _ps_str(a.get('id'))):
        raise RuntimeError(f"kill needs {what}, not '{_ps_str(a.get('id'))}'")


def _sqlserver_snap(a):
    d, t = db_conn(a['e'])['name'], str(a['pos']).split(':')[0]
    on = ', '.join(f"(NAME = [{r[0]}], FILENAME = '{osp.splitext(r[1])[0]}.{t}.ss')"
                   for r in db_presets.db_sql(a['e'], 'SELECT name, physical_name FROM sys.database_files WHERE type = 0'))
    db_presets.db_sql(a['e'], f'CREATE DATABASE [{d}_{t}] ON {on} AS SNAPSHOT OF [{d}]', 600)


def _sqlserver_binlogs(a):
    d = db_conn(a['e'])['name']
    return [re.sub('^' + re.escape(d) + '_', '', _ps_str(r[0]))
            for r in db_presets.db_sql(a['e'], f"SELECT name FROM sys.databases WHERE source_database_id = DB_ID('{d}')")]


def _sqlserver_revert(a):
    """A revert needs the other snapshots of the db gone: earlier marks expire too (the plan says so)."""
    e = a['e']
    d, t = db_conn(e)['name'], str(a['pos']).split(':')[0]
    for o in [x for x in (db_presets.db_engine(e, 'binlogs') or []) if x != t]:
        db_presets.db_engine(e, 'unsnap', {'pos': f'{o}:0'})
    db_presets.db_engine(e, 'sql', {'db': 'master', 'sec': 1800, 'sql': f"ALTER DATABASE [{d}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; RESTORE DATABASE [{d}] FROM DATABASE_SNAPSHOT = '{d}_{t}'; ALTER DATABASE [{d}] SET MULTI_USER"})
    return {'warnings': ['SQL Server keeps one snapshot of a database at a revert: the marks before this one expired']}


def _sqlserver_sql(a):
    c = db_conn(a['e'])
    argv = ['-S', f"{c['host']},{c['port']}"] + (['-U', c['user']] if c['user'] else ['-E']) + ['-d', a.get('db') or c['name'], '-h', '-1', '-W', '-s', '\t', '-b', '-I']
    return db_cli_rows(a['e'], 'sqlcmd', argv, f"SET NOCOUNT ON;\n{a.get('sql')}\nGO\n", a.get('sec'))


def _sqlite_sizes(a):
    """One scope (main): rows = leaf cells of the table b-trees (dbstat; a build without it: 0), MB = page_count x page_size."""
    mb = 'CAST(ROUND((SELECT page_count FROM pragma_page_count()) * (SELECT page_size FROM pragma_page_size()) / 1048576.0) AS INTEGER)'
    try:
        return get_db_size_rows(a['e'], f"SELECT 'main', COALESCE((SELECT SUM(d.ncell) FROM dbstat d JOIN sqlite_master m ON m.name = d.name AND m.type = 'table' WHERE d.pagetype = 'leaf'), 0), {mb}")
    except Exception as ex:
        if not re.search('no such table: dbstat', str(ex), re.I):
            raise
        return get_db_size_rows(a['e'], f"SELECT 'main', 0, {mb}")


def _sqlite_snap(a):
    """Marks = VACUUM INTO copies under data.maxMB (no large copies)."""
    f = db_presets.get_db_snap_file(a['e'], a['pos'], '.db')
    mb = osp.getsize(db_conn(a['e'])['name']) / 1048576
    mx = float(params.param('data.maxMB'))
    if mb > mx:
        raise RuntimeError(f"sqlite mark: the db is {round(mb)} MB > data.maxMB {_ps_str(mx)} (no large copies): restore by seed")
    db_presets.db_sql(a['e'], "VACUUM INTO '" + f.replace("'", "''") + "'")


def _sqlite_binlogs(a):
    d = osp.dirname(db_presets.get_db_snap_file(a['e'], 'x:0', '.db'))
    return [osp.splitext(osp.basename(p))[0] for p in sorted(glob.glob(osp.join(glob.escape(d), 'kitsnap*.db')))]


def _sqlite_unsnap(a):
    try:
        os.remove(db_presets.get_db_snap_file(a['e'], a['pos'], '.db'))
    except OSError:
        pass


def _sqlite_revert(a):
    f = db_presets.get_db_snap_file(a['e'], a['pos'], '.db').replace("'", "''")
    db_cli_rows(a['e'], 'sqlite3', ['-batch', '-bail', db_conn(a['e'])['name']], f".restore '{f}'\n", 1800)
    return {}


def _oq(t):
    return '"' + t.replace('"', '""') + '"'


def _oracle_sql(a):
    """The password (db.passwordEnv in the env file) goes in on stdin with CONNECT, never on the command line."""
    e = a['e']
    c = db_conn(e)
    pw = _ps_str(config.env_vars(e, {}).get(_ps_str((config.get_env_cfg(e).get('db') or {}).get('passwordEnv'))))
    stdin = (f"WHENEVER SQLERROR EXIT 1\nCONNECT {c['user']}/\"{pw}\"@//{c['host']}:{c['port']}/{c['name']}\n"
             f"SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 32767 TRIMOUT ON TAB OFF COLSEP '\t'\n{_trim_sql(a.get('sql'))};\nEXIT\n")
    return db_cli_rows(e, 'sqlplus', ['-s', '-l', '/nolog'], stdin, a.get('sec'), trim=True)


def _oracle_pos(a):
    """Marks = an SCN; row movement (FLASHBACK TABLE needs it) turned on before the SCN is read: that DDL never lands after a mark."""
    e = a['e']
    off = [_ps_str(r[0]) for r in db_presets.db_sql(e, "SELECT table_name FROM user_tables WHERE temporary = 'N' AND row_movement = 'DISABLED' AND table_name NOT LIKE 'BIN$%'")]
    if off:
        db_presets.db_sql(e, ';\n'.join(f'ALTER TABLE {_oq(t)} ENABLE ROW MOVEMENT' for t in off), 600)
    return f"scn:{db_presets.db_sql(e, 'SELECT TIMESTAMP_TO_SCN(SYSTIMESTAMP) FROM dual')[0][0]}"


def _oracle_revert(a):
    """FLASHBACK TABLE of the user's tables (undo retention bounds it); a table with DDL since: seeded."""
    e = a['e']
    n = int(str(a['pos']).split(':')[-1])
    al = [_ps_str(r[0]) for r in db_presets.db_sql(e, "SELECT table_name FROM user_tables WHERE temporary = 'N' AND table_name NOT LIKE 'BIN$%'")]
    chg = [_ps_str(r[0]) for r in db_presets.db_sql(e, f"SELECT object_name FROM user_objects WHERE object_type = 'TABLE' AND (created > SCN_TO_TIMESTAMP({n}) OR last_ddl_time > SCN_TO_TIMESTAMP({n}))")]
    ok = [t for t in al if t not in chg]
    if ok:
        db_presets.db_sql(e, f"FLASHBACK TABLE {', '.join(_oq(t) for t in ok)} TO SCN {n}", 1800)
    return {'fallback': [{'table': t, 'why': 'created or changed (DDL) after the mark: FLASHBACK TABLE cannot cross it'} for t in chg]}


_MG = "db = connect(process.env.KIT_DB_URI || 'mongodb://{H}:{P}/{N}');"


def _mongo_sql(a):
    """db.uri (credentials) reaches only mongosh, as env KIT_DB_URI, never argv; unset: host / port / name."""
    e = a['e']
    c = db_conn(e)
    nm = re.sub(r"['\\]", lambda m: '\\' + m.group(0), c['name'])
    js = f"db = connect(process.env.KIT_DB_URI || 'mongodb://{c['host']}:{c['port']}/{nm}'); {a.get('sql')}"
    with config.with_env({'KIT_DB_URI': _ps_str((config.get_env_cfg(e).get('db') or {}).get('uri'))}):
        return db_cli_rows(e, 'mongosh', ['--nodb', '--quiet', '--eval', js], None, a.get('sec'))


def _redis_sizes(a):
    e = a['e']
    c = db_conn(e)
    with config.with_env(config.env_vars(e, {})):
        r = proc.run_exe('redis-cli', ['-h', c['host'], '-p', c['port'], 'INFO'], 30)
    if r.code:
        raise RuntimeError(f'redis-cli: {r.err}')
    um = re.search(r'used_memory:(\d+)', r.out or '')
    mb = round(float(um.group(1)) / 1048576) if um else 0
    ks = re.findall(r'(?m)^(db\d+):keys=(\d+)', r.out or '')
    al = sum(int(k) for _, k in ks)
    return [f"{d}\t{k}\t{round(mb * int(k) / al) if al else 0}" for d, k in ks]


def _search_base(e):
    c = db_conn(e)
    return f"http://{c['host']}:{c['port']}"


def _search_sizes(a):
    t0 = time.monotonic()
    try:
        _, ixs = _http('GET', _search_base(a['e']) + '/_cat/indices?format=json&bytes=mb', timeout=float(params.param('localEnv.db.httpReadSec')))
    except Exception:
        params.add_elapsed('localEnv.db.httpReadSec', time.monotonic() - t0, failed=True)
        raise
    params.add_elapsed('localEnv.db.httpReadSec', time.monotonic() - t0)
    return [f"{_ps_str(ix.get('index'))}\t{_ps_str(ix.get('docs.count'))}\t{_ps_str(ix.get('store.size'))}"
            for ix in (ixs or []) if not _ps_str(ix.get('index')).startswith('.')]


def _search_sql(a):
    """SQL over REST: elasticsearch _sql (columns, rows), opensearch the SQL plugin (datarows); pages followed by cursor."""
    e = a['e']
    os_ = db_presets.get_db_engine_name(e) == 'opensearch'
    u = _search_base(e) + ('/_plugins/_sql' if os_ else '/_sql?format=json')
    body, out, pg = {'query': _trim_sql(a.get('sql')), 'fetch_size': 1000}, [], 0
    while body and pg < 100:
        _, r = _http('POST', u, body, timeout=a.get('sec') or 120)
        r = r if isinstance(r, dict) else {}
        for row in (r.get('datarows') if os_ else r.get('rows')) or []:
            if row is not None:
                out.append([_ps_str(v) for v in (row if isinstance(row, list) else [row])])
        body = {'cursor': r['cursor']} if r.get('cursor') else None
        pg += 1
    return out


def _search_snap(a):
    sc = list(a.get('scopes') or [])
    db_presets.db_snap_rest(a['e'], 'Put', f"{str(a['pos']).split(':')[0]}?wait_for_completion=true",
                                   {'indices': ','.join(sc) if sc else '*,-.*', 'include_global_state': False, 'ignore_unavailable': True})


def _search_binlogs(a):
    r = db_presets.db_snap_rest(a['e'], 'Get', '_all') or {}
    return [_ps_str(s.get('snapshot')) for s in (r.get('snapshots') or [])]


def _search_revert(a):
    """The scope's indices now are deleted (made after the mark, or replaced), then the snapshot's come back."""
    e = a['e']
    base, t, sc = _search_base(e), str(a['pos']).split(':')[0], list(a.get('scopes') or [])
    snaps = (db_presets.db_snap_rest(e, 'Get', t) or {}).get('snapshots') or [{}]
    back = [x for x in (snaps[0].get('indices') or []) if not _ps_str(x).startswith('.')]
    _, rows = _http('GET', base + '/_cat/indices?format=json&h=index', timeout=float(params.param('localEnv.db.httpReadSec')))
    now = [n for n in (_ps_str(x.get('index')) for x in (rows or [])) if not n.startswith('.') and (not sc or n in sc or n in back)]
    if now:
        t0 = time.monotonic()
        try:
            _http('DELETE', base + '/' + ','.join(now), timeout=float(params.param('localEnv.db.httpDeleteSec')))
        except Exception:
            params.add_elapsed('localEnv.db.httpDeleteSec', time.monotonic() - t0, failed=True)
            raise
        params.add_elapsed('localEnv.db.httpDeleteSec', time.monotonic() - t0)
    if back:
        db_presets.db_snap_rest(e, 'Post', f'{t}/_restore?wait_for_completion=true', {'indices': ','.join(back), 'include_global_state': False})
    return {}


def _register():
    q, my, ss = '-h {H} -p {P} -U {U}', '-h {H} -P {P} -u {U}', 'sqlcmd -S {H},{P} -U {U}'
    mysql = {
        'defaultPort': 3306, 'passwordEnv': 'MYSQL_PWD', 'supportsMarks': True, 'supportsTemp': True,
        'query': f'mysql {my} -N -B --unbuffered -e "{{sql}}" {{N}}', 'exec': f'mysql {my} --default-character-set=utf8mb4 {{N}} < "{{file}}"',
        'jdbc': 'jdbc:mysql://{H}:{P}/{schema}?useSSL=false&allowPublicKeyRetrieval=true',
        'sql': lambda a, v: mysql_statement(a['e'], a.get('sql'), a.get('sec') or 120),
        'pos': lambda a, v: mysql_pos(a['e']),
        'binlogs': lambda a, v: [r[0] for r in mysql_statement(a['e'], 'SHOW BINARY LOGS', 120)],
        # fresh statistics (MySQL 8 caches them 24 h); rows are InnoDB estimates
        'schemaSizes': "SELECT /*+ SET_VAR(information_schema_stats_expiry=0) */ table_schema, COALESCE(SUM(table_rows), 0), ROUND(COALESCE(SUM(data_length + index_length), 0) / 1048576) FROM information_schema.tables WHERE table_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys') GROUP BY table_schema",
        # session temp tablespaces + TempTable mmap files per connection
        'tempSql': "SELECT p.ID, ROUND((IFNULL(s.b, 0) + IFNULL(m.b, 0)) / 1073741824, 3), p.TIME, IFNULL(REPLACE(REPLACE(REPLACE(LEFT(p.INFO, 300), '\\r', ' '), '\\n', ' '), '\\t', ' '), CONCAT('(', p.COMMAND, ')')) FROM information_schema.PROCESSLIST p LEFT JOIN (SELECT ID, SUM(SIZE) b FROM information_schema.INNODB_SESSION_TEMP_TABLESPACES WHERE ID > 0 GROUP BY ID) s ON s.ID = p.ID LEFT JOIN (SELECT t.PROCESSLIST_ID id, SUM(m.CURRENT_NUMBER_OF_BYTES_USED) b FROM performance_schema.memory_summary_by_thread_by_event_name m JOIN performance_schema.threads t ON t.THREAD_ID = m.THREAD_ID WHERE m.EVENT_NAME = 'memory/temptable/physical_disk' GROUP BY t.PROCESSLIST_ID) m ON m.id = p.ID WHERE p.ID <> CONNECTION_ID() AND p.USER NOT IN ('system user', 'event_scheduler') ORDER BY 2 DESC, p.TIME DESC LIMIT 20",
        'kill': lambda a, v: (_kill_check(a, r'^\d+$', 'a connection id'), mysql_statement(a['e'], f"KILL {a.get('id')}"))[0],
    }
    adapters.register('db-engine', 'mysql', mysql)
    # mariadb: no mysql 8 temp tables (doctor / pool rest); per connection temp from PROCESSLIST TMP_SPACE_USED (MariaDB 11.5+)
    maria = dict(mysql)
    maria['supportsTemp'] = False
    maria['tempSql'] = "SELECT ID, ROUND(TMP_SPACE_USED / 1073741824, 3), TIME, IFNULL(REPLACE(REPLACE(REPLACE(LEFT(INFO, 300), '\\r', ' '), '\\n', ' '), '\\t', ' '), CONCAT('(', COMMAND, ')')) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() AND USER NOT IN ('system user', 'event_scheduler') ORDER BY 2 DESC, TIME DESC LIMIT 20"
    adapters.register('db-engine', 'mariadb', maria)
    adapters.register('db-engine', 'postgres', {
        'defaultPort': 5432, 'passwordEnv': 'PGPASSWORD',
        'schemaSizes': 'SELECT schemaname || chr(9) || COALESCE(SUM(n_live_tup), 0) || chr(9) || ROUND(COALESCE(SUM(pg_total_relation_size(relid)), 0) / 1048576.0) FROM pg_stat_user_tables GROUP BY schemaname',
        'query': f'psql {q} -d {{N}} -At -c "{{sql}}"', 'exec': f'psql {q} -d {{N}} -v ON_ERROR_STOP=1 -f "{{file}}"', 'jdbc': 'jdbc:postgresql://{H}:{P}/{N}?currentSchema={schema}',
        'sql': lambda a, v: (lambda c: db_cli_rows(a['e'], 'psql', ['-h', c['host'], '-p', c['port'], *(['-U', c['user']] if c['user'] else []), '-d', c['name'], '-X', '-q', '-A', '-t', '-F', '\t', '-v', 'ON_ERROR_STOP=1'], f"{_trim_sql(a.get('sql'))};\n", a.get('sec')))(db_conn(a['e'])),
        # temp files per backend: pg_ls_tmpdir() names them pgsql_tmp<pid>.<n> (pg 12+, pg_monitor)
        'tempSql': "SELECT a.pid, ROUND(COALESCE(t.b, 0) / 1073741824.0, 3), COALESCE(EXTRACT(EPOCH FROM now() - a.query_start)::int, 0), LEFT(translate(COALESCE(a.query, '(' || a.state || ')'), chr(13) || chr(10) || chr(9), '   '), 300) FROM pg_stat_activity a LEFT JOIN (SELECT (regexp_match(name, '^pgsql_tmp(\\d+)'))[1]::int pid, SUM(size) b FROM pg_ls_tmpdir() GROUP BY 1) t ON t.pid = a.pid WHERE a.pid <> pg_backend_pid() AND a.backend_type = 'client backend' ORDER BY 2 DESC, 3 DESC LIMIT 20",
        'kill': lambda a, v: (_kill_check(a, r'^\d+$', 'a backend pid'), db_presets.db_sql(a['e'], f"SELECT pg_terminate_backend({a.get('id')})"))[0],
    })
    adapters.register('db-engine', 'sqlserver', {
        'defaultPort': 1433, 'passwordEnv': 'SQLCMDPASSWORD', 'query': f'{ss} -d {{N}} -h -1 -Q "{{sql}}"', 'exec': f'{ss} -d {{N}} -b -i "{{file}}"',
        'jdbc': 'jdbc:sqlserver://{H}:{P};databaseName={N};encrypt=false',
        'sql': lambda a, v: _sqlserver_sql(a),
        # tempdb pages per session (finished + running tasks), its request's text
        'tempSql': "SELECT s.session_id, CAST((ISNULL(su.p, 0) + ISNULL(tu.p, 0)) * 8 / 1048576.0 AS decimal(12, 3)), DATEDIFF(SECOND, COALESCE(r.start_time, s.last_request_start_time), GETDATE()), LEFT(REPLACE(REPLACE(REPLACE(ISNULL(t.text, '(' + s.status + ')'), CHAR(13), ' '), CHAR(10), ' '), CHAR(9), ' '), 300) FROM sys.dm_exec_sessions s LEFT JOIN (SELECT session_id, SUM(user_objects_alloc_page_count - user_objects_dealloc_page_count + internal_objects_alloc_page_count - internal_objects_dealloc_page_count) p FROM sys.dm_db_session_space_usage GROUP BY session_id) su ON su.session_id = s.session_id LEFT JOIN (SELECT session_id, SUM(user_objects_alloc_page_count - user_objects_dealloc_page_count + internal_objects_alloc_page_count - internal_objects_dealloc_page_count) p FROM sys.dm_db_task_space_usage GROUP BY session_id) tu ON tu.session_id = s.session_id LEFT JOIN sys.dm_exec_requests r ON r.session_id = s.session_id OUTER APPLY sys.dm_exec_sql_text(r.sql_handle) t WHERE s.is_user_process = 1 AND s.session_id <> @@SPID ORDER BY 2 DESC, 3 DESC OFFSET 0 ROWS FETCH NEXT 20 ROWS ONLY",
        'kill': lambda a, v: (_kill_check(a, r'^\d+$', 'a session id'), db_presets.db_sql(a['e'], f"KILL {a.get('id')}"))[0],
        # marks = database snapshots (copy-on-write): <db>_kitsnap<ms>
        'pos': lambda a, v: db_presets.new_db_snap_pos(),
        'snap': lambda a, v: _sqlserver_snap(a),
        'binlogs': lambda a, v: _sqlserver_binlogs(a),
        'unsnap': lambda a, v: db_presets.db_engine(a['e'], 'sql', {'sql': f"DROP DATABASE [{db_conn(a['e'])['name']}_{str(a['pos']).split(':')[0]}]", 'db': 'master'}) and None,
        'revert': lambda a, v: _sqlserver_revert(a),
        'sizes': lambda a, v: get_db_size_rows(a['e'], 'SELECT s.name, SUM(CASE WHEN ps.index_id IN (0, 1) THEN ps.row_count ELSE 0 END), CAST(ROUND(SUM(ps.reserved_page_count) * 8 / 1024.0, 0) AS bigint) FROM sys.dm_db_partition_stats ps JOIN sys.objects o ON o.object_id = ps.object_id JOIN sys.schemas s ON s.schema_id = o.schema_id WHERE o.is_ms_shipped = 0 GROUP BY s.name'),
    })
    adapters.register('db-engine', 'sqlite', {
        'query': 'sqlite3 "{N}" "{sql}"', 'exec': 'sqlite3 "{N}" ".read {file}"', 'jdbc': 'jdbc:sqlite:{N}',
        'sql': lambda a, v: db_cli_rows(a['e'], 'sqlite3', ['-batch', '-bail', '-noheader', '-separator', '\t', db_conn(a['e'])['name']], f"{_trim_sql(a.get('sql'))};\n", a.get('sec')),
        'sizes': lambda a, v: _sqlite_sizes(a),
        'pos': lambda a, v: db_presets.new_db_snap_pos(),
        'snap': lambda a, v: _sqlite_snap(a),
        'binlogs': lambda a, v: _sqlite_binlogs(a),
        'unsnap': lambda a, v: _sqlite_unsnap(a),
        'revert': lambda a, v: _sqlite_revert(a),
    })
    adapters.register('db-engine', 'oracle', {
        'defaultPort': 1521, 'passwordEnv': 'ORACLE_PWD', 'exec': 'sqlplus -s -l {U}@{H}:{P}/{N} @{file}', 'jdbc': 'jdbc:oracle:thin:@//{H}:{P}/{N}',
        'sql': lambda a, v: _oracle_sql(a),
        # the connected user's schema (user_tables statistics, user_segments: no DBA grant needed)
        'sizes': lambda a, v: get_db_size_rows(a['e'], 'SELECT USER, (SELECT NVL(SUM(num_rows), 0) FROM user_tables), (SELECT ROUND(NVL(SUM(bytes), 0) / 1048576) FROM user_segments) FROM dual'),
        # temp segments per session (SELECT_CATALOG_ROLE); kill: ALTER SYSTEM (sid,serial#)
        'tempSql': "SELECT s.sid || ',' || s.serial#, ROUND(SUM(u.blocks) * MAX(TO_NUMBER(p.value)) / 1073741824, 3), MAX(s.last_call_et), SUBSTR(MAX(TRANSLATE(q.sql_text, CHR(13) || CHR(10) || CHR(9), '   ')), 1, 300) FROM v$tempseg_usage u JOIN v$session s ON s.saddr = u.session_addr JOIN v$parameter p ON p.name = 'db_block_size' LEFT JOIN v$sql q ON q.sql_id = s.sql_id AND q.child_number = 0 WHERE s.audsid <> SYS_CONTEXT('USERENV', 'SESSIONID') GROUP BY s.sid, s.serial# ORDER BY 2 DESC FETCH FIRST 20 ROWS ONLY",
        'kill': lambda a, v: (_kill_check(a, r'^\d+,\d+$', 'sid,serial#'), db_presets.db_sql(a['e'], f"ALTER SYSTEM KILL SESSION '{a.get('id')}' IMMEDIATE"))[0],
        'pos': lambda a, v: _oracle_pos(a),
        'revert': lambda a, v: _oracle_revert(a),
    })
    # mongodb: the statement is mongosh JavaScript (print rows, fields joined by tabs); kit-built SQL fails there loudly
    adapters.register('db-engine', 'mongodb', {
        'defaultPort': 27017, 'query': f'mongosh --nodb --quiet --eval "{_MG} {{sql}}"', 'exec': f'mongosh --nodb --quiet --eval "{_MG}" "{{file}}"',
        'jdbc': 'jdbc:mongodb://{H}:{P}/{N}',
        'sql': lambda a, v: _mongo_sql(a),
        'sizes': lambda a, v: get_db_size_rows(a['e'], "db.adminCommand({ listDatabases: 1 }).databases.filter(d => !['admin', 'local', 'config'].includes(d.name)).forEach(d => { const s = db.getSiblingDB(d.name).stats(); print([d.name, s.objects, Math.round((s.dataSize + s.indexSize) / 1048576)].join(String.fromCharCode(9))) })"),
    })
    # key-value and search stores (no marks): sizes = the schemaSizes rows (scope TAB rows TAB MB)
    adapters.register('db-engine', 'redis', {
        'defaultPort': 6379, 'passwordEnv': 'REDISCLI_AUTH', 'query': 'redis-cli -h {H} -p {P} {sql}', 'exec': 'redis-cli -h {H} -p {P} < "{file}"',
        'sizes': lambda a, v: _redis_sizes(a),
    })
    search = {
        'defaultPort': 9200, 'query': 'curl -s http://{H}:{P}/{sql}', 'exec': 'curl -s -H "Content-Type: application/x-ndjson" -X POST http://{H}:{P}/_bulk --data-binary "@{file}"',
        'sizes': lambda a, v: _search_sizes(a),
        'sql': lambda a, v: _search_sql(a),
        # marks = snapshots in the repository kit-marks (an fs repo under path.repo, registered by the owner)
        'pos': lambda a, v: db_presets.new_db_snap_pos(),
        'snap': lambda a, v: _search_snap(a),
        'binlogs': lambda a, v: _search_binlogs(a),
        'unsnap': lambda a, v: db_presets.db_snap_rest(a['e'], 'Delete', str(a['pos']).split(':')[0]) and None,
        'revert': lambda a, v: _search_revert(a),
    }
    osearch = dict(search)
    search['jdbc'], osearch['jdbc'] = 'jdbc:es://http://{H}:{P}', 'jdbc:opensearch://http://{H}:{P}'
    adapters.register('db-engine', 'elasticsearch', search)
    adapters.register('db-engine', 'opensearch', osearch)


_register()
