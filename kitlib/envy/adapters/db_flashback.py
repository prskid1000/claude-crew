"""db_flashback.py (run by envy.py): MySQL / MariaDB layered restore for envy.py marks (a mark = a binlog position).
  plan|apply --from <file>:<pos> [--to <file>:<pos>] --schemas a,b [--skip <f>:<p>~<f>:<p>[~s1|s2],..] [--exclude s.t,..] [--cut s.t@<f>:<p>,..] [--batch 1000]
      [--out <file.sql>]: row flashback: the row events after --from inverted newest first across all tables (WRITE -> DELETE,
      DELETE -> REPLACE of the before image, UPDATE -> the before image), whole transactions per batch; a statement group on a
      table with triggers or with cascade journal rows: its binlog row events inverted (BINLOG, no trigger fires; a group after
      DDL on its table: SQL with that table's triggers suspended); each batch checks FK orphans and unique keys of what it touched
      and rolls back if they grew; a table it cannot restore exactly -> fallback (left out, the rest goes on); then
      AUTO_INCREMENT of touched tables = max + 1. Lists the DDL after --from.
  slice --spec <json> --out <dir> [--objects a,b]: before a migration release, per touched table: its CREATE TABLE text, +
      (primary key, column) rows of a column it drops / retypes, + all rows of a table it drops / truncates (gzip); the view /
      routine / trigger / event definitions of the schemas; index.json with the bytes
  structure --dir <slice dir> --tables s.t,.. [--apply]: each table back to its CREATE text (inverse ALTER, recreate, drop),
      column / table slices refilled (triggers suspended), foreign keys added last, a recreated table's triggers back; verified
  objects --dir <slice dir> --names TYPE:s.n,.. [--apply]: each object dropped, created again when the slice has it
  guard --schemas a,b [--remove]: the cascade guard: BEFORE DELETE / key-UPDATE triggers on parents of CASCADE / SET NULL
      foreign keys copy the child rows (whole tree) into kit_journal mirrors (binlogged); --remove: triggers + kit_journal gone
  touched --files <f,..>: tables / columns the SQL (a tool's dry-run output) or migration files change -> slice spec items
  mask --schema <s> | --in <dump.sql> --out <file.sql> [--profile <json>] (db_mask.py): one schema (mysqldump from --host, password KIT_SRC_PWD,
      streamed: never stored unmasked) masked by the profile (rules table.column glob -> kind, extends the built-in 'personal';
      skipData, passwordHash, salt, keepValues, keepDomains, scanEmails); routines, triggers, events kept (bodies unmasked); DEFINER clauses dropped
Common: --host --port --user (password: MYSQL_PWD) [--mysql <exe>] [--mysqlbinlog <exe>] [--mysqldump <exe>]. Out: JSON.
Exit codes: 0 ok · 1 refused or failed · 2 usage.
Sections: L42-364 binlog · L367-503 row events · L506-844 flashback · L847-934 touched · L937-1050 slices · L1053-1218 structure ·
  L1221-1271 objects · L1274-1342 guard · L1345-1401 moved
"""
import argparse, base64, gzip, hashlib, html, importlib, json, os, re, struct, subprocess, sys, tempfile, zlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'bossy'))
from kitbag import kit_path   # tempfile.* lands in <runtime>/tmp (kitbag sets it)

SYSTEM = {'mysql', 'sys', 'performance_schema', 'information_schema'}
JOURNAL = 'kit_journal'   # the cascade guard's schema: one mirror table per cascaded child, cg_map, cg_fail
WRITE, UPDATE, DELETE, TMAP, FDE = 30, 31, 32, 19, 15
DIG = [0, 1, 1, 2, 2, 3, 3, 4, 4, 4]
TOOL = r'(?i)^(databasechangelog|flyway_schema_history|alembic_version|schema_migrations|__efmigrationshistory|knex_migrations|goose_db_version)$'
ESC = {ord('n'): 10, ord('t'): 9, ord('r'): 13, ord('b'): 8, ord('f'): 12, ord('v'): 11, ord('a'): 7, ord('0'): 0, ord('\\'): 92, ord("'"): 39, ord('"'): 34}
ROW = re.compile(rb'^### (INSERT INTO|UPDATE|DELETE FROM) `((?:[^`]|``)+)`\.`((?:[^`]|``)+)`')
ACTS = ('CASCADE', 'SET NULL', 'SET DEFAULT')
ROWS_END = '__kit_rows_end__'   # Db.rows: the last line of every answer
DUMP_END = b'-- Dump completed'   # mysqldump's last line (comments on, --skip-dump-date)


# ---- binlog: positions, values, the server's metadata, DDL statements, the scan
def key(fp):
    """'binlog.000012:4567' -> (12, 4567): binlog order"""
    f, p = fp.rsplit(':', 1)
    return (int(re.search(r'(\d+)$', f).group(1)), int(p))


def q(n): return '`' + n.replace('`', '``') + '`'


FOLD = False   # lower_case_table_names 1 (the Windows default): the server keeps names in lower case, DDL text, options and older slices may not


def low(n): return n.lower() if FOLD else n


def fold_ddl(d):
    """one ddl_of item with its names as the server stores them (a routine, trigger or event keeps its own)"""
    return d | {'schema': low(d['schema'])} | ({} if d['kind'] == 'object' and d['object'] != 'VIEW' else {'table': low(d['table'])}) | ({'to': low(d['to'])} if d.get('to') else {})


def unquote(b):
    """Unescape C-style byte escape sequences inside a mysqlbinlog string literal."""
    out, i = bytearray(), 0
    while i < len(b):
        c = b[i]
        if c == 92 and i + 1 < len(b):
            n = b[i + 1]
            if n == ord('x') and i + 3 < len(b): out.append(int(b[i + 2:i + 4], 16)); i += 4; continue
            out.append(ESC.get(n, n)); i += 2; continue
        out.append(c); i += 1
    return bytes(out)


def value(raw):
    """one ###   @N=<v> -> [kind, text]: null, str (hex), bits, num (+ the unsigned reading), partial (a partial JSON update)"""
    raw = raw.rstrip()
    if raw == b'NULL': return ['null', '']
    if raw.startswith(b"'") and raw.endswith(b"'"): return ['str', unquote(raw[1:-1]).hex()]
    if raw.startswith(b"b'"): return ['bits', raw[2:-1].decode()]
    if raw.startswith(b'JSON_'): return ['partial', '']
    m = re.match(rb'^(\S+)(?: \((\d+)\))?', raw)
    return ['num', m.group(1).decode(), (m.group(2) or b'').decode()]


DROP_DB = re.compile(r'(?i)^\s*(/\*.*?\*/\s*)?DROP\s')
GONE = re.compile(r'ERROR (?:1049|1146)\b')   # no such database / table


class Db:
    """Thin subprocess wrapper for invoking mysql client queries and scripts against host/port/user."""
    def __init__(s, a): s.a = a
    def base(s, exe): return [exe, '-h', s.a.host, '-P', str(s.a.port), '-u', s.a.user]
    def rows(s, sql):
        """read-only statements; --unbuffered: under CPU load the client lost its buffered output at exit (lib/db_engines.py); the end marker tells 0 rows from lost ones"""
        for _ in range(3):
            r = subprocess.run(s.base(s.a.mysql) + ['--default-character-set=utf8mb4', '-N', '-B', '--unbuffered'], input=f"{sql.rstrip().rstrip(';')};\nSELECT '{ROWS_END}';\n".encode(), capture_output=True, timeout=600)   # stdin: no command-line cap; param-ok: hang bound
            if r.returncode: raise RuntimeError(f'mysql: {r.stderr.decode(errors="replace").strip()[-300:]}')
            txt = r.stdout.decode('utf-8', errors='replace')   # only the client's own line end splits: -B leaves a carriage return of a value (a trigger's text) as it is
            out = [l for l in txt.split('\r\n' if txt.endswith('\r\n') else '\n') if l]
            if out and out[-1] == ROWS_END: break
        else: raise RuntimeError(f'mysql: no output 3 times (exit 0, no end marker): {sql[:80]}')
        bs = {'n': '\n', 't': '\t', '0': '\0', '\\': '\\'}   # -B escapes these in each field
        return [[re.sub(r'\\(.)', lambda x: bs.get(x.group(1), '\\' + x.group(1)), f) for f in l.split('\t')] for l in out[:-1]]
    def run_file(s, path):
        """a SQL file (its last statement terminated, or a client line such as SOURCE); the end marker goes on it: an exit 0
        without it as the last output raises, never retried (writes)"""
        with open(path, 'a', encoding='utf-8', newline='\n') as fh: fh.write(f"\nDELIMITER ;\nSELECT '{ROWS_END}';\n")
        with open(path, 'rb') as fh:
            r = subprocess.run(s.base(s.a.mysql) + ['--default-character-set=utf8mb4', '-N', '-B', '--unbuffered', '--comments'], stdin=fh, capture_output=True, timeout=7200)   # param-ok: hang bound
        if not r.returncode and not r.stdout.rstrip().endswith(ROWS_END.encode()):
            raise RuntimeError('mysql: exit 0 without the end marker: the statements may have run (a restore: earlier batches may be committed; plan again)')
        return r
    def script(s, sql):
        """statements (DELIMITER lines allowed; the last one terminated) through a temp file; raises on failure"""
        fd, path = tempfile.mkstemp(suffix='.sql'); os.close(fd)
        try:
            with open(path, 'w', encoding='utf-8', newline='\n') as fh: fh.write(sql)
            r = s.run_file(path)
        finally: os.remove(path)
        if r.returncode: raise RuntimeError(f'mysql: {r.stderr.decode(errors="replace").strip()[-300:]}')
        return r.stdout.decode('utf-8', errors='replace').replace(ROWS_END, '').rstrip('\r\n')
    def create(s, sch, t, tz='+00:00'):
        try: return s.rows(f"SET SESSION time_zone = '{tz}'; SHOW CREATE TABLE {q(sch)}.{q(t)}")[0][1]   # a TIMESTAMP default is shown in the session's zone; it is written back as UTC
        except RuntimeError as e:
            if GONE.search(str(e)): return None
            raise   # a failed query is no proof that the table is not there


def inl(xs): return ','.join("'" + x.replace('\\', '\\\\').replace("'", "''") + "'" for x in sorted(xs)) or "''"


def meta(db, schemas):
    """columns, primary keys, unique keys, FKs (child -> parent, rules), triggers of the schemas"""
    m = {'cols': {}, 'uniq': {}, 'fks': [], 'trig': {}}
    for sch, t, name, dt, ct, extra, ck, nul, cs in db.rows('SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, EXTRA, COLUMN_KEY, IS_NULLABLE, CHARACTER_SET_NAME FROM information_schema.COLUMNS '
                                                   f'WHERE TABLE_SCHEMA IN ({inl(schemas)}) ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION'):
        m['cols'].setdefault(f'{sch}.{t}', []).append({'name': name, 'type': dt.lower(), 'ctype': ct.lower(), 'gen': bool(re.search(r'(?i)\b(VIRTUAL|STORED) GENERATED', extra)), 'pk': ck == 'PRI', 'ai': 'auto_increment' in extra.lower(), 'upd': 'on update' in extra.lower(), 'null': nul == 'YES', 'cs': cs})
    for sch, t, ix, cols in db.rows("SELECT TABLE_SCHEMA, TABLE_NAME, INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX SEPARATOR ',') FROM information_schema.STATISTICS "
                                    f"WHERE TABLE_SCHEMA IN ({inl(schemas)}) AND NON_UNIQUE = 0 AND INDEX_NAME <> 'PRIMARY' GROUP BY 1, 2, 3"):
        m['uniq'].setdefault(f'{sch}.{t}', []).append((ix, cols.split(',')))
    fk = {}
    for sch, t, name, col, rs, rt, rc in db.rows('SELECT TABLE_SCHEMA, TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME '
                                                 f'FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA IN ({inl(schemas)}) AND REFERENCED_TABLE_NAME IS NOT NULL ORDER BY 1, 2, 3, ORDINAL_POSITION'):
        f = fk.setdefault((sch, name), {'name': name, 'child': f'{sch}.{t}', 'parent': f'{rs}.{rt}', 'cc': [], 'pc': [], 'del': '', 'upd': ''})
        f['cc'].append(col); f['pc'].append(rc)
    for sch, name, dr, ur in db.rows(f'SELECT CONSTRAINT_SCHEMA, CONSTRAINT_NAME, DELETE_RULE, UPDATE_RULE FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA IN ({inl(schemas)})'):
        if (sch, name) in fk: fk[(sch, name)].update({'del': dr, 'upd': ur})
    m['fks'] = list(fk.values())
    for sch, t, name in db.rows(f'SELECT EVENT_OBJECT_SCHEMA, EVENT_OBJECT_TABLE, TRIGGER_NAME FROM information_schema.TRIGGERS WHERE EVENT_OBJECT_SCHEMA IN ({inl(schemas)})'):
        m['trig'].setdefault(f'{sch}.{t}', []).append(name)
    return m


NAME = r'((?:`(?:[^`]|``)+`|[\w$]+)(?:\s*\.\s*(?:`(?:[^`]|``)+`|[\w$]+))?)'   # t, s.t, `s-1` . `my t`
DDL = [(r'(?i)^CREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?' + NAME, 'create'), (r'(?i)^DROP\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+EXISTS\s+)?(.+?)(?:\s*/\*.*)?$', 'drop'),
       (r'(?i)^TRUNCATE\s+(?:TABLE\s+)?' + NAME, 'truncate'), (r'(?i)^RENAME\s+TABLE\s+(.+)$', 'rename'), (r'(?i)^ALTER\s+TABLE\s+' + NAME, 'alter'),
       (r'(?i)^(?:CREATE|DROP)\s+(?:UNIQUE\s+|FULLTEXT\s+|SPATIAL\s+)?INDEX\s+(?:`(?:[^`]|``)+`|\S+)\s+ON\s+' + NAME, 'alter'),
       (r'(?i)^(?:CREATE|ALTER|DROP)\s+(?:OR\s+REPLACE\s+)?(?:(?:DEFINER\s*=\s*\S+|SQL\s+SECURITY\s+\w+|ALGORITHM\s*=\s*\w+)\s+)*(VIEW|PROCEDURE|FUNCTION|TRIGGER|EVENT)\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?' + NAME, 'object')]


def split_name(n, db):
    p = [x.strip('` ') for x in re.findall(r'`(?:[^`]|``)+`|[^.`\s]+', n.strip())]
    return (p[0], p[1]) if len(p) > 1 else (db, p[0] if p else '')


COL_OP = re.compile(r"""(?is)'(?:[^'\\]|\\.)*'|/\*.*?\*/|\b(DROP|MODIFY|CHANGE|RENAME(?=\s+COLUMN\b))(?:\s+|(?=`))(?:COLUMN(?:\s+|(?=`)))?(?:IF\s+EXISTS\s+)?
    (?!(?:COLUMN|INDEX|KEY|FOREIGN|PRIMARY|CONSTRAINT|CHECK|UNIQUE|PARTITION|DEFAULT)\b)(`(?:[^`]|``)+`|"[^"]+"|[\w$]+)(?:\s*(?:TO\s+)?(`(?:[^`]|``)+`|"[^"]+"|[\w$]+))?|"(?:[^"\\]|\\.)*"|`[^`]*`""", re.X)


PLAIN = re.compile(r"""(?is)(?:\s|/\*(?!!).*?\*/|(?:NOT\s+)?NULL\b|(?:UN)?SIGNED\b|AUTO_INCREMENT\b|FIRST\b|(?:IN)?VISIBLE\b|(?:UNIQUE|PRIMARY)\b|KEY\b|AFTER\s+(?:`(?:[^`]|``)+`|[\w$]+)
    |COMMENT\s*(?:(?:'(?:[^'\\]|\\.)*')+|(?:"(?:[^"\\]|\\.)*")+)|DEFAULT\s*(?:(?:'(?:[^'\\]|\\.)*')+|(?:"(?:[^"\\]|\\.)*")+|[\w.+-]+(?:\(\d*\))?)|ON\s+UPDATE\s+\w+(?:\(\d*\))?
    |(?:CHAR(?:ACTER)?\s+SET|CHARSET)\s*=?\s*utf8mb4\b|COLLATE\s*=?\s*utf8mb4\w*)*+""", re.X)   # what may follow a type and cuts no value; *+: no second reading, it runs long and lets a comment swallow the words behind it


def col_op(x, s):
    """(column, its name after ('': dropped), its new type ('': the same; ' ?' behind it: a word that is not in PLAIN)) of one COL_OP match in s"""
    op, c, to = x.group(1).upper(), *((x.group(i) or '').strip('`"') for i in (2, 3))
    to = {'DROP': '', 'MODIFY': c}.get(op, to)
    typ = re.match(r"""(?s)\s*(\w+(?:\s*\((?:'(?:[^'\\]|\\.)*'|[^)'])*\))?)((?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|/\*.*?\*/|\([^()]*\)|[^,'"(])*)(.?)""", s[x.end(2 if op == 'MODIFY' else 3):]) if op in ('MODIFY', 'CHANGE') else None
    if not typ: return c, to, '?' if op in ('MODIFY', 'CHANGE') else ''
    said = re.sub(r"""(?s)'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|/\*.*?\*/|\b(?i:UNIQUE\s+KEY)\b""", ' ', typ.group(2))
    has = ''.join(f' {w}' for w, rx in (('unsigned', r'(?i)\bUNSIGNED\b'), ('not null', r'(?i)\bNOT\s+NULL\b|\bPRIMARY\b|\bKEY\b|\bAUTO_INCREMENT\b'), ('auto_increment', r'(?i)\bAUTO_INCREMENT\b')) if re.search(rx, said))
    if typ.group(1).lower().startswith('timestamp') and not re.search(r'(?i)\bNULL\b', said): has += ' not null'   # without explicit_defaults_for_timestamp
    return c, to, typ.group(1).strip().lower() + has + ('' if PLAIN.fullmatch(typ.group(2)) and typ.group(3) in ('', ',') else ' ?')


FAMILY = [{'char', 'varchar', 'tinytext', 'text', 'mediumtext', 'longtext', 'character', 'nchar', 'nvarchar', 'national'}, {'binary', 'varbinary', 'tinyblob', 'blob', 'mediumblob', 'longblob'},
          {'tinyint', 'smallint', 'mediumint', 'int', 'integer', 'bigint', 'bool', 'boolean'}, {'decimal', 'dec', 'numeric', 'fixed'}]

CAP = {'tinytext': 255, 'text': 65535, 'mediumtext': 1 << 24, 'longtext': 1 << 32, 'tinyblob': 255, 'blob': 65535, 'mediumblob': 1 << 24, 'longblob': 1 << 32,
       'tinyint': 1, 'bool': 1, 'boolean': 1, 'smallint': 2, 'mediumint': 3, 'int': 4, 'integer': 4, 'bigint': 8}


def holds(old, new, null=False, cs='', ai=True):
    """does a column of type new still hold every value it had as old (null: it may hold NULL; cs: its charset; ai: it was AUTO_INCREMENT, else 0 gets a new number; a server that is not strict cuts without an error; char and binary pad or trim)"""
    a, b = (re.match(r'\w*', x).group(0) for x in (old, new))
    if new.endswith('?') or null and ' not null' in new or not ai and ' auto_increment' in new: return False
    if new == ' not null': return True   # only a new primary key
    if new and cs not in ('', 'NULL', 'utf8mb4', 'utf8mb3', 'utf8', 'ascii'): return False   # its bytes in the log are of the new charset
    if not new or a in ('enum', 'set') or b in ('enum', 'set'): return not new or new.replace(' ', '').startswith(old.replace(' ', '')[:-1])   # the binlog has the member's number
    size = lambda t: int((re.search(r',\s*(\d+)\)' if a == 'decimal' else r'\((\d+)\)', t) or [0, 0])[1]) if a in ('decimal', 'datetime', 'timestamp', 'time') else 0   # digits after the point are cut without a word
    text = lambda n: n.endswith(('text', 'blob'))
    cap = lambda t, n: CAP[n] if n in FAMILY[2] else int((re.search(r'\((\d+)', t) or [0, 0])[1]) * (4 if text(b) and not text(n) and 'binary' not in n else 1) or CAP.get(n, 1)   # a text type counts bytes, up to 4 for a character; text(50) is a tinytext
    if ('unsigned' in old) != ('unsigned' in new) or b != a and b in ('char', 'character', 'nchar', 'nvarchar', 'national', 'binary'): return False
    return (a == b or any(a in f and b in f for f in FAMILY)) and size(new) >= size(old) and (a in ('datetime', 'timestamp', 'time') or cap(new, b) - size(new) >= cap(old, a) - size(old))


def bare(sql):
    """sql without its comments (/*! .. */ stays: the server runs it)"""
    return SQL_TOKEN.sub(lambda m: m.group(0) if m.group(0)[0] in ';\'"`' or m.group(0).startswith('/*!') else ' ', sql).strip()


def ddl_of(sql, db):
    """[{schema, table, kind, to}] of one DDL statement"""
    s = re.sub(r'^/\*.*?\*/\s*', '', bare(sql), flags=re.S)
    for rx, kind in DDL:
        m = re.match(rx, s, re.S)
        if not m: continue
        if re.match(r'(?i)^(CREATE|DROP)\s+TEMPORARY\b', s): return []
        if kind == 'drop': return [dict(zip(('schema', 'table'), split_name(x, db)), kind='drop') for x in re.sub(r'(?i)\s+(CASCADE|RESTRICT)\s*;?\s*$', '', m.group(1)).split(',')]
        if kind == 'rename':
            out = []
            for pair in m.group(1).split(','):
                a, _, b = pair.partition(re.search(r'(?i)\s+TO\s+', pair).group(0) if re.search(r'(?i)\s+TO\s+', pair) else ' TO ')
                sa, ta = split_name(a, db); sb, tb = split_name(b, db)
                out.append({'schema': sa, 'table': ta, 'kind': 'rename', 'to': f'{sb}.{tb}'})
            return out
        if kind == 'object': sch, t = split_name(m.group(2), db); return [{'schema': sch, 'table': t, 'kind': 'object', 'object': m.group(1).upper(), 'op': s.split()[0].upper()}]
        sch, t = split_name(m.group(1), db)
        r = {'schema': sch, 'table': t, 'kind': kind}
        if kind == 'alter':
            r['cols'] = [col_op(x, s) for x in COL_OP.finditer(s) if x.group(1)]
            pk = [re.sub(r'(?i)\s*\(\s*\d+\s*\)|\s+(?:ASC|DESC)\s*$', '', c).strip(' `').lower() for x in re.findall(r'(?i)\bADD\s+(?:CONSTRAINT\s+(?:`[^`]*`\s*|\w+\s+)?)?PRIMARY\s+KEY\s*(?:USING\s+\w+\s*)?\(((?:[^()]|\(\s*\d+\s*\))*)\)', s) for c in x.split(',')]   # makes them NOT NULL
            r['cols'] = [(c, to, typ if to.lower() not in pk or typ.endswith('?') else typ + ' not null') for c, to, typ in r['cols']] + [(c, c, ' not null') for c in pk if c not in {n.lower() for x in r['cols'] for n in x[:2]}]   # one dropped or renamed here is a new column under that name
        rn = next((x for x in re.finditer(r"(?i)'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|/\*.*?\*/|\bRENAME\s+(?:(?:TO|AS)\s+)?" + NAME + r'\s*(?:,|$)|`[^`]*`', s) if x.group(1)), None) if kind == 'alter' else None   # not a word of a text or a name
        if rn: sb, tb = split_name(rn.group(1), sch); r.update(kind='rename', to=f'{sb}.{tb}')
        elif kind == 'alter' and re.search(r'(?i)\b(TRUNCATE|DROP|EXCHANGE|DISCARD)\s+(PARTITION|TABLESPACE)\b', s): 
            r['kind'] = 'truncate'   # its rows go with no row event
            ex = re.search(r'(?i)\bEXCHANGE\s+PARTITION\s+\S+\s+WITH\s+TABLE\s+' + NAME, s)
            if ex: return [r, dict(zip(('schema', 'table'), split_name(ex.group(1), db)), kind='truncate')]
        return [r]
    u = re.sub(r'/\*!\d*\s*(.*?)\s*\*/', r'\1', s, flags=re.S)   # mysqldump's /*!32312 IF NOT EXISTS*/
    m = re.match(r'(?i)^(CREATE|DROP|ALTER)\s+(?:DATABASE|SCHEMA)\b(?:\s+IF\s+(?:NOT\s+)?EXISTS)?(?:\s+(?!(?:DEFAULT|CHARACTER|CHARSET|COLLATE|ENCRYPTION|READ)\b)(`(?:[^`]|``)+`|\w+))?', u)
    if m: return [{'schema': split_name(m.group(2), db)[1] if m.group(2) else (db if m.group(1).upper() == 'ALTER' else ''), 'table': '', 'kind': 'database'}]   # the name, never a CHARACTER SET value
    return [{'schema': db, 'table': '', 'kind': 'unknown'}] if re.match(r'(?i)^(CREATE|DROP|ALTER|RENAME|TRUNCATE)\b', s) else []


def stmt_schemas(sql):
    """schema names a statement qualifies a table with (`s`.t, s.t), string literals left out"""
    q = re.sub(r"'(?:[^'\\]|\\.|'')*'|\"(?:[^\"\\]|\\.)*\"", "''", sql)
    return {x.replace('``', '`') for p in re.findall(r'`((?:[^`]|``)+)`\s*\.\s*[`\w]|(?<![.`\w])([A-Za-z_]\w*)\s*\.\s*[`A-Za-z_]', q) for x in p if x}


def scan(a, schemas, skips, frm, to, spool, keep=frozenset(), cmap=None, cut=None):
    """scan_once, again (spool emptied) while mysqlbinlog exits 0 without its '# End of log file' line: output lost under load"""
    for _ in range(3):
        spool.seek(0); spool.truncate()
        res = scan_once(a, schemas, skips, frm, to, spool, keep, cmap or {}, cut or {})
        if res is not None: return res
    raise RuntimeError('mysqlbinlog: no "# End of log file" line 3 times (exit 0): the binlog was not read whole')


def scan_once(a, schemas, skips, frm, to, spool, keep, cmap, cut):
    """the binlog from frm: row events of the schemas -> spool (JSON lines, with their transaction and statement group); DDL +
    bookkeeping rows -> res; the raw events of a statement group that touches a table in keep (it has triggers) or the journal ->
    res['groups'] ('off': its tables left out there); a skip counts for its schemas only, a table in cut (loaded from the slice of the mark at that position): up to the DDL that emptied it or renamed it; res['names'] = the column name lists, a row's `n` its own; the format description event ->
    res['fde']; None without the end-of-log line"""
    res = {'tables': {}, 'ddl': [], 'toolRows': [], 'refused': [], 'warnings': [], 'names': [], 'groups': {}, 'fde': None}
    cmd = [a.mysqlbinlog, '-R', '-h', a.host, '-P', str(a.port), '-u', a.user, '-v', '--print-table-metadata',
           '--to-last-log', f'--start-position={frm[1]}', a.start_file]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    st = {'file': a.start_file, 'at': 0, 'db': '', 'tx': 0, 'q': None, 'row': None, 'part': None, 'tm': None, 'g': 0, 'b64': None, 'end': False}
    cols_of, lay, gone = {}, {}, set()   # lay: table -> its list in res['names']; gone: cut tables the log has emptied or renamed
    def pos(): return key(f"{st['file']}:{st['at']}")
    def inside(s=None, t=None):
        k = pos()
        if t in cut and k >= cut[t]: return t not in gone and (to is None or k < to)   # its slice was read after the mark: all up to the DDL that emptied it is undone on it, an undone range too
        return k >= frm and (to is None or k < to) and not any(b <= k < e and (who is None or s in who) for b, e, who in skips)
    def child(n): s, t = n.split('.', 1); return '.'.join(cmap[t]) if s == JOURNAL and t in cmap else n   # a journal mirror counts as its child
    def inside_any(): return any(inside(s) for s in schemas)
    def flush():
        row = st['row']; st['row'] = None
        if not row: return
        t = f"{row['s']}.{row['t']}"; c = child(t)
        if not inside(c.split('.', 1)[0], c): return
        if row['s'] != JOURNAL: c = res['tables'].setdefault(t, {'insert': 0, 'update': 0, 'delete': 0}); c[row['op']] += 1
        if t in cols_of:
            if t not in lay:
                if cols_of[t] not in res['names']: res['names'].append(cols_of[t])
                lay[t] = res['names'].index(cols_of[t])
            row['n'] = lay[t]
        row['tx'] = st['tx']; row['at'] = f"{st['file']}:{st['at']}"; row['g'] = st['g']
        spool.write(json.dumps(row) + '\n')
        if re.search(a.tool, row['t']) and row['op'] == 'insert' and t in cols_of:
            n = cols_of[t]
            res['toolRows'].append({'at': row['at'], 'schema': row['s'], 'table': row['t'], 'row': {(n[int(k) - 1] if int(k) <= len(n) else k): (bytes.fromhex(v[1]).decode('utf-8', 'replace') if v[0] == 'str' else v[1]) for k, v in row['after'].items()}})
    def block(text):   # one BINLOG '...' statement: the format description, or a statement group's table maps + rows events
        evs = b64_events(text)
        if evs and evs[0][4] == FDE: res['fde'] = res['fde'] or evs[0]; return
        st['g'] += 1
        g = parse_group(evs)
        g['off'] = {c for c in map(child, g['names'].values()) if not c.startswith(JOURNAL + '.') and not (c.split('.', 1)[0] in schemas and inside(c.split('.', 1)[0], c))}
        if (inside_any() or any(c in cut and c not in g['off'] for c in map(child, g['names'].values()))) and any(child(t) not in g['off'] and (t in keep or t.startswith(JOURNAL + '.')) for t in g['names'].values()): res['groups'][st['g']] = g | {'cut': {c for c in map(child, g['names'].values()) if c in cut}}
    for line in p.stdout:
        line = line.rstrip(b'\r\n')
        if st['b64'] is not None:
            if line.endswith(b"'/*!*/;"): st['b64'].append(line[:-7]); block(b''.join(st['b64']).decode('ascii', 'replace')); st['b64'] = None
            else: st['b64'].append(line)
            continue
        if line == b"BINLOG '": flush(); st['b64'] = []; continue
        if line == b'# End of log file': st['end'] = True; continue
        if line.startswith(b'# at '): flush(); st['at'] = int(line[5:]); continue
        m = re.search(rb'Rotate to (\S+)\s+pos: (\d+)', line)
        if m: flush(); st['file'] = m.group(1).decode(); continue
        if re.match(rb'^#\d{6} ', line):
            flush(); st['q'] = [] if b'\tQuery\t' in line else None
            if b'\tXid = ' in line: st['tx'] += 1
            m = re.search(rb'Table_map: `((?:[^`]|``)+)`\.`((?:[^`]|``)+)`', line)
            st['tm'] = f'{m.group(1).decode()}.{m.group(2).decode()}' if m else None
            continue
        if st['tm'] and (line.startswith(b'# Columns(') or line.startswith(b'#         `')):
            n = re.match(rb'^#(?: Columns\(|\s+)`((?:[^`]|``)+)`', line)
            if n:
                if line.startswith(b'# Columns('): cols_of[st['tm']] = []; lay.pop(st['tm'], None)
                cols_of.setdefault(st['tm'], []).append(n.group(1).decode())
            continue
        if st['q'] is not None and not line.startswith(b'#'):
            s = line.decode('utf-8', 'replace')
            m = re.match(r'^use `((?:[^`]|``)+)`/\*!\*/;$', s)
            if m: st['db'] = m.group(1); continue
            end = s.endswith('/*!*/;'); body = s[:-6] if end else s
            if body.strip() and not re.match(r'^(SET\s|/\*!)', body, re.I): st['q'].append(body)
            if end and st['q']:
                sql = bare('\n'.join(st['q'])); st['q'] = []   # its lines: a -- comment ends with its own; the readers of d['sql'] match at its start
                if re.match(r'(?i)^COMMIT$', sql): st['tx'] += 1; continue
                if re.match(r'(?i)^(BEGIN|ROLLBACK|SAVEPOINT\b.*|XA\b.*)$', sql): continue
                if inside_any() and re.match(r'(?i)^(INSERT|UPDATE|DELETE|REPLACE|LOAD)\b', sql) and {str(x).lower() for x in {st['db']} | stmt_schemas(sql)} & {x.lower() for x in schemas if inside(x)}:   # case-folded (lower_case_table_names)
                    res['refused'].append(f"statement-format DML at {st['file']}:{st['at']}: its rows are not in the binlog (binlog_format = ROW)"); continue
                st['tx'] += 1   # DDL commits implicitly
                for d in map(fold_ddl, ddl_of(sql, st['db'])):
                    if d['kind'] in ('truncate', 'drop', 'rename') or d['kind'] == 'database' and DROP_DB.match(sql):
                        gone |= {t for t, p in cut.items() if pos() >= p and (t in (f"{d['schema']}.{d.get('table')}", d.get('to')) or d['kind'] == 'database' and t.startswith(d['schema'] + '.'))}
                    if d['schema'] in schemas and inside(d['schema']): res['ddl'].append(d | {'at': f"{st['file']}:{st['at']}", 'sql': sql[:300]})
            continue
        m = ROW.match(line)
        if m:
            flush()
            s, t = m.group(2).decode().replace('``', '`'), m.group(3).decode().replace('``', '`')
            if s in schemas or s == JOURNAL:
                st['row'] = {'s': s, 't': t, 'op': {b'INSERT INTO': 'insert', b'UPDATE': 'update', b'DELETE FROM': 'delete'}[m.group(1)]}
                st['part'] = 'after' if st['row']['op'] == 'insert' else 'before'
            continue
        if st['row'] is not None:
            if line == b'### WHERE': st['part'] = 'before'
            elif line == b'### SET': st['part'] = 'after'
            else:
                m = re.match(rb'^###   @(\d+)=(.*)$', line)
                if m: st['row'].setdefault(st['part'], {})[m.group(1).decode()] = value(m.group(2))
    flush()
    err = p.stderr.read().decode(errors='replace').strip()
    if p.wait(): raise RuntimeError(f'mysqlbinlog exit {p.returncode}: {err[-400:]}')
    return res if st['end'] else None


# ---- row events: a statement group inverted as BINLOG '<base64>' (no trigger fires; the cascade journal back into its child)
def b64_events(text):
    """the base64 of one BINLOG statement -> raw events (each was encoded on its own: padding ends a chunk)"""
    raw = b''.join(base64.b64decode(c + '=' * (-len(c) % 4)) for c in re.findall(r'[A-Za-z0-9+/]+=*', re.sub(r'\s+', '', text)))
    out, i = [], 0
    while i + 19 <= len(raw):
        n = struct.unpack_from('<I', raw, i + 9)[0]; out.append(raw[i:i + n]); i += n
    return out


def packed(b, i):
    c = b[i]
    if c < 251: return c, i + 1
    if c == 252: return struct.unpack_from('<H', b, i + 1)[0], i + 3
    if c == 253: return int.from_bytes(b[i + 1:i + 4], 'little'), i + 4
    return struct.unpack_from('<Q', b, i + 1)[0], i + 9


def crc_on(ev): return len(ev) > 23 and zlib.crc32(ev[:-4]) & 0xffffffff == struct.unpack_from('<I', ev, len(ev) - 4)[0]


def seal(body, crc):
    """event bytes without a checksum -> size field set, CRC32 appended when the binlog has checksums"""
    ev = bytearray(body); struct.pack_into('<I', ev, 9, len(ev) + (4 if crc else 0))
    return bytes(ev) + (struct.pack('<I', zlib.crc32(bytes(ev)) & 0xffffffff) if crc else b'')


def tmap(ev, crc):
    """a Table_map event -> {id, db, table, types, meta (bytes per column), end (offset after the names)}"""
    b = ev[:-4] if crc else ev
    i = 27; dl = b[i]; db = b[i + 1:i + 1 + dl].decode(); i += dl + 2
    tl = b[i]; tb = b[i + 1:i + 1 + tl].decode(); i += tl + 2
    end = i
    n, i = packed(b, i); types = list(b[i:i + n]); i += n
    ml, i = packed(b, i); mb = b[i:i + ml]; j = 0; meta = []
    for t in types:
        w = 1 if t in (4, 5, 252, 255, 245, 17, 18, 19) else 2 if t in (15, 253, 254, 246, 16, 247, 248) else 0
        meta.append(mb[j:j + w]); j += w
    return {'id': int.from_bytes(b[19:25], 'little'), 'db': db, 'table': tb, 'types': types, 'meta': meta, 'end': end}


def retarget(ev, crc, db, table):
    """a Table_map event naming db.table instead (a journal mirror -> its child table: same column types)"""
    b = ev[:-4] if crc else ev
    nb = b''.join(bytes([len(x.encode())]) + x.encode() + b'\0' for x in (db, table))
    return seal(b[:27] + nb + b[tmap(ev, crc)['end']:], crc)


def vlen(t, m, b, i):
    """bytes of one column value of type t (metadata m) at b[i]"""
    fixed = {1: 1, 13: 1, 2: 2, 9: 3, 10: 3, 11: 3, 14: 3, 3: 4, 7: 4, 8: 8, 12: 8, 6: 0}
    if t in fixed: return fixed[t]
    if t in (4, 5): return m[0]
    if t in (15, 253): return 1 + b[i] if struct.unpack('<H', m)[0] < 256 else 2 + struct.unpack_from('<H', b, i)[0]
    if t == 16: return m[1] + (1 if m[0] else 0)
    if t in (17, 18, 19): return {17: 4, 18: 5, 19: 3}[t] + (m[0] + 1) // 2
    if t in (245, 252, 255): return m[0] + int.from_bytes(b[i:i + m[0]], 'little')
    if t == 246: g = m[0] - m[1]; return (g // 9) * 4 + DIG[g % 9] + (m[1] // 9) * 4 + DIG[m[1] % 9]
    if t in (247, 248): return m[1]
    if t == 254:
        real, fl = (m[0] | 0x30, m[1] | (((m[0] & 0x30) ^ 0x30) << 4)) if (m[0] & 0x30) != 0x30 else (m[0], m[1])
        if real in (247, 248): return fl
        return 1 + b[i] if fl < 256 else 2 + struct.unpack_from('<H', b, i)[0]
    raise ValueError(f'column type {t} is not supported in row events')


def image(tm, present, b, i):
    cols = [k for k in range(len(tm['types'])) if present[k // 8] >> (k % 8) & 1]
    nb = (len(cols) + 7) // 8; nulls = b[i:i + nb]; j = i + nb
    for x, k in enumerate(cols):
        if not nulls[x // 8] >> (x % 8) & 1: j += vlen(tm['types'][k], tm['meta'][k], b, j)
    return b[i:j], j


def invert_rows(ev, crc, tm, keep_type=False, last=False, over=False):
    """a rows event -> its inverse events: write <-> delete, update images swapped, rows newest first; FK checks off, unique checks
    relaxed, statement end on the last; keep_type: the same rows written again (a journal mirror's rows back into the child); over (rows loaded from a slice):
    an update as delete + write, right whatever row holds the key now"""
    b = ev[:-4] if crc else ev
    typ = b[4]
    if typ not in (WRITE, UPDATE, DELETE): raise ValueError(f'rows event type {typ} (partial JSON / v1 events) cannot be inverted')
    i = 27 + struct.unpack_from('<H', b, 27)[0]
    n, i = packed(b, i); bl = (n + 7) // 8
    head = bytearray(b[:i]); bm1 = b[i:i + bl]; i += bl
    if typ != WRITE and not all(bm1[k // 8] >> (k % 8) & 1 for k in range(n)): raise ValueError('the before image is not FULL (binlog_row_image)')
    bm2 = b''
    if typ == UPDATE: bm2 = b[i:i + bl]; i += bl
    imgs = []
    while i < len(b):
        im, i = image(tm, bm1, b, i)
        if typ == UPDATE: im2, i = image(tm, bm2, b, i); im = (im, im2)
        imgs.append(im)
    if over and typ == UPDATE:
        if not all(bm2[k // 8] >> (k % 8) & 1 for k in range(n)): raise ValueError('the after image is not FULL (binlog_row_image)')
        out = []
        for new, bm, ims, end in ((DELETE, bm2, [y for _, y in imgs], False), (WRITE, bm1, [x for x, _ in imgs], last)):
            head[4] = new; struct.pack_into('<H', head, 25, 0x2 | 0x4 | end); out.append(seal(bytes(head) + bm + b''.join(ims), crc))
        return out
    head[4] = typ if keep_type else {WRITE: DELETE, DELETE: WRITE, UPDATE: UPDATE}[typ]
    struct.pack_into('<H', head, 25, 0x2 | 0x4 | (0x1 if last else 0))
    body = bm2 + bm1 + b''.join(after + before for before, after in imgs[::-1]) if typ == UPDATE else bm1 + b''.join(imgs[::-1])
    return [seal(bytes(head) + body, crc)]


def parse_group(evs):
    """the events of one statement group -> {crc, tmes, rows, names {table id: schema.table}}"""
    crc = crc_on(evs[0]) if evs else False
    g = {'crc': crc, 'tmes': [e for e in evs if e[4] == TMAP], 'rows': [e for e in evs if e[4] != TMAP], 'names': {}}
    for e in g['tmes']: t = tmap(e, crc); g['names'][t['id']] = f"{t['db']}.{t['table']}"
    return g


def group_tables(g, cmap):
    """the env tables a group changes (journal mirrors as their child table)"""
    out = set()
    for n in g['names'].values():
        s, t = n.split('.', 1)
        if s != JOURNAL: out.add(n)
        elif t in cmap: out.add('.'.join(cmap[t]))
    return out - g.get('off', set())


def invert_group(g, schemas, fb, cmap):
    """BINLOG statement undoing one statement group: its table maps (journal mirrors retargeted to their child), then its rows
    events inverted newest first; tables outside the schemas or in fb are left out; '' when nothing is left"""
    crc, keep, tms, fb, over = g['crc'], {}, [], set(fb) | g.get('off', set()), set()
    for ev in g['tmes']:
        tm = tmap(ev, crc); n = f"{tm['db']}.{tm['table']}"
        if tm['db'] == JOURNAL:
            c = cmap.get(tm['table'])
            if c and '.'.join(c) not in fb: keep[tm['id']] = (tm, True); tms.append(retarget(ev, crc, *c))
        elif tm['db'] in schemas and n not in fb: keep[tm['id']] = (tm, False); tms.append(ev); over |= {tm['id']} if n in (g.get('cut') or ()) else set()
    rows = [ev for ev in g['rows'] if int.from_bytes(ev[19:25], 'little') in keep][::-1]
    if not rows: return ''
    inv = [x for k, ev in enumerate(rows) for i in [int.from_bytes(ev[19:25], 'little')] for x in invert_rows(ev, crc, *keep[i], last=k == len(rows) - 1, over=i in over)]
    mode = 'IDEMPOTENT' if g.get('cut') or any(j for _, j in keep.values()) else 'STRICT'   # a journal row overwrites a SET NULL child; a slice may hold some of the changes already
    return f"SET SESSION rbr_exec_mode = '{mode}';\nBINLOG '\n" + '\n'.join(base64.b64encode(e).decode() for e in tms + inv) + "\n';"


# ---- flashback: inverse statements, checks, cascades, batches
def literal(v, col):
    kind, dt, ct = v[0], col['type'], col['ctype']
    if kind == 'null': return 'NULL'
    if kind == 'bits': return str(int(v[1], 2)) if dt == 'set' else f"b'{v[1]}'"
    if kind == 'num':
        if dt == 'timestamp': return "'0000-00-00 00:00:00'" if v[1] in ('0', '0.0') else f'FROM_UNIXTIME({v[1]})'
        return v[2] if v[2] and 'unsigned' in ct else v[1]
    return hexlit(v[1], dt)


def hexlit(h, dt):
    b = bytes.fromhex(h)
    if dt == 'json': return f"CONVERT(X'{h}' USING utf8mb4)"
    if all(32 <= c < 127 for c in b) and b"'" not in b and b'\\' not in b: return "'" + b.decode() + "'"
    return f"X'{h}'" if b else "''"


def resolve(row, cols, names):
    """{column: value} of each image by column name; None when the values cannot be mapped (positions without names after DDL)"""
    by = {c['name']: c for c in cols}
    out = {}
    for part in ('before', 'after'):
        img = row.get(part)
        if img is None: continue
        if len(img) != len(cols) if not names else len(img) < len(names): return None   # not a FULL image (binlog_row_image)
        d = {}
        for i, v in img.items():
            n = names[int(i) - 1] if names and int(i) <= len(names) else (cols[int(i) - 1]['name'] if not names and int(i) <= len(cols) else None)
            if n is None: return None
            if n in by: d[n] = v   # a column dropped after the event: the table is at the mark's structure now
        out[part] = d
    return out


def inverse(row, cols, names, over=False):
    """the SQL that undoes one row event; over (rows loaded from a slice): an update as delete + write, right whatever row holds the key now"""
    s, t = q(row['s']), q(row['t'])
    by = {c['name']: c for c in cols}
    img = resolve(row, cols, names)
    if img is None: return None
    def where(d):
        ps = [(by[n], v) for n, v in d.items() if not by[n]['gen']]
        keyed = [(c, v) for c, v in ps if c['pk']] or [(c, v) for c, v in ps if c['type'] not in ('float', 'double', 'json')]
        return ' AND '.join(f"{q(c['name'])} <=> {literal(v, c)}" for c, v in keyed)
    if row['op'] == 'insert': return f"DELETE FROM {s}.{t} WHERE {where(img['after'])} LIMIT 1;"
    ps = [(by[n], v) for n, v in img['before'].items() if not by[n]['gen']]   # generated columns are never written
    back = f"REPLACE INTO {s}.{t} ({', '.join(q(c['name']) for c, _ in ps)}) VALUES ({', '.join(literal(v, c) for c, v in ps)});"
    if row['op'] == 'delete': return back
    if over: return f"DELETE FROM {s}.{t} WHERE {where(img['after'])} LIMIT 1; {back}"
    keep = ''.join(f", {q(c['name'])} = {q(c['name'])}" for c in cols if c['upd'] and c['name'] not in img['before'])   # ON UPDATE CURRENT_TIMESTAMP must not fire
    return f"UPDATE {s}.{t} SET {', '.join(f'{q(c['name'])} = {literal(v, c)}' for c, v in ps)}{keep} WHERE {where(img['after'])} LIMIT 1;"


def checks(m, touched, fb=()):
    """(name, count SQL) per FK and unique key of the touched tables: a batch may not grow them (tables in fb: not checked)"""
    out = []
    for f in m['fks']:
        if (f['child'] in touched or f['parent'] in touched) and f['child'] not in fb and f['parent'] not in fb:
            cs, ps = f['child'].split('.', 1), f['parent'].split('.', 1)
            on = ' AND '.join(f"c.{q(a)} = p.{q(b)}" for a, b in zip(f['cc'], f['pc']))
            out.append((f"orphans {f['child']} -> {f['parent']} ({f['name']})",
                        f"SELECT COUNT(*) FROM {q(cs[0])}.{q(cs[1])} c LEFT JOIN {q(ps[0])}.{q(ps[1])} p ON {on} WHERE {' AND '.join(f'c.{q(a)} IS NOT NULL' for a in f['cc'])} AND p.{q(f['pc'][0])} IS NULL"))
    for t in sorted(set(touched) - set(fb)):
        sch, tb = t.split('.', 1)
        for ix, cols in m['uniq'].get(t, []):
            out.append((f'duplicates {t} ({ix})', f"SELECT COUNT(*) FROM (SELECT 1 FROM {q(sch)}.{q(tb)} WHERE {' AND '.join(q(c) + ' IS NOT NULL' for c in cols)} GROUP BY {', '.join(q(c) for c in cols)} HAVING COUNT(*) > 1) x"))
    return out


def guard_name(kind, sch, t):
    """the cascade guard's names: trigger kit_cg_d_<t> / kit_cg_u_<t>, mirror <schema>__<table> (hashed past 64 chars)"""
    h = hashlib.sha1(f'{sch}.{t}'.encode()).hexdigest()
    if kind == 'mirror': n = f'{sch}__{t}'; return n if len(n) <= 64 and '__' not in sch + t else f'{sch[:24]}__{t[:24]}_{h[:10]}'   # one name per table
    n = f'kit_cg_{kind}_{t}'; return n if len(n) <= 64 else f'kit_cg_{kind}_{h[:20]}'


def guard_on(t, op, at, m, ddl):
    """was the guard trigger of parent t for op (d / u) installed at binlog position at? (DDL in the range, else it exists now)"""
    sch, tb = t.split('.', 1); n = guard_name(op, sch, tb)
    ops = [(key(d['at']), d.get('op')) for d in ddl if d['kind'] == 'object' and d.get('object') == 'TRIGGER' and d['schema'] == sch and d['table'] == n]
    on = ops[0][1] == 'DROP' if ops else n in m['trig'].get(t, [])
    for k, o in ops:
        if k < key(at): on = o == 'CREATE'
    return on


def cascade_gaps(rows, m, ddl):
    """children of parent deletes / key updates under CASCADE / SET NULL whose changed rows are neither in the binlog (explicit
    child changes first) nor journaled by the cascade guard (not installed then, or its journal insert failed) -> {child: why}"""
    gone, out, failed = {}, {}, {}
    for r in rows:
        if r['s'] == JOURNAL and r['t'] == 'cg_fail' and r['op'] == 'insert':
            v = (r.get('after') or {}).get('2')
            if v and v[0] == 'str': failed.setdefault(r.get('g'), set()).add(bytes.fromhex(v[1]).decode('utf-8', 'replace'))
    for r in rows:   # binlog order
        if r['s'] == JOURNAL: continue
        t = f"{r['s']}.{r['t']}"
        b = r.get('rimg', {}).get('before', {}); a = r.get('rimg', {}).get('after', {})
        for f in m['fks']:
            if f['child'] == t and r['op'] in ('delete', 'update'):
                k = tuple(str(b.get(c)) for c in f['cc'])
                if r['op'] == 'delete' or any(str(a.get(c)) != str(b.get(c)) for c in f['cc']): gone.setdefault(f"{f['child']}.{f['name']}", set()).add(k)
            if f['parent'] == t and 'rimg' in r:
                rule = f['del'] if r['op'] == 'delete' else (f['upd'] if r['op'] == 'update' else '')
                if rule not in ACTS: continue
                if r['op'] == 'update' and all(str(a.get(c)) == str(b.get(c)) for c in f['pc']): continue
                if tuple(str(b.get(c)) for c in f['pc']) in gone.get(f"{f['child']}.{f['name']}", set()): continue
                op = 'd' if r['op'] == 'delete' else 'u'
                if guard_on(t, op, r['at'], m, ddl) and t not in failed.get(r.get('g'), set()): continue
                why = 'its cascade guard journal insert failed' if t in failed.get(r.get('g'), set()) else 'no cascade guard then (envy.py doctor installs it)'
                out.setdefault(f['child'], f"{t} rows {'deleted' if op == 'd' else 're-keyed'} at {r['at']} with ON {'DELETE' if op == 'd' else 'UPDATE'} {rule} children here: the cascaded rows are not in the binlog ({why})")
    return out


def suspended_file(db): return os.path.join(kit_path('localenv', create=True), f'triggers-suspended-{db.a.host}-{db.a.port}.json')   # a killed run's record: no tmp age-out


def triggers_off(db, tables):
    """drop the triggers of tables (unlogged) -> what triggers_on creates again: the kit's own writes fire none; their CREATE
    text goes to a file first (a killed run: the next triggers_heal puts them back)"""
    tl = sorted(tables)
    if not tl: return []
    rows = db.rows("SELECT TRIGGER_SCHEMA, TRIGGER_NAME FROM information_schema.TRIGGERS WHERE CONCAT(EVENT_OBJECT_SCHEMA, '.', EVENT_OBJECT_TABLE) IN (" + inl(tl) + ") ORDER BY ACTION_ORDER")
    saved = [(sch, db.rows(f'SHOW CREATE TRIGGER {q(sch)}.{q(n)}')[0]) for sch, n in rows]
    if not saved: return []
    with open(suspended_file(db), 'w', encoding='utf-8') as fh: json.dump(saved, fh)
    try: db.script('SET SESSION sql_log_bin = 0;\n' + '\n'.join(f'DROP TRIGGER IF EXISTS {q(sch)}.{q(r[0])};' for sch, r in saved) + '\n')
    except RuntimeError: triggers_on(db, saved); raise
    return saved


def triggers_on(db, saved):
    """create the saved triggers that are missing (unlogged), then forget the file"""
    if not saved: return
    have = {(r[0], r[1]) for r in db.rows('SELECT TRIGGER_SCHEMA, TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA IN (' + inl({sch for sch, _ in saved}) + ')')}
    todo = [(sch, r) for sch, r in saved if (sch, r[0]) not in have]
    if todo: db.script('SET SESSION sql_log_bin = 0;\nDELIMITER //kit//\n' + ''.join(f"SET SESSION sql_mode = '{r[1]}'//kit//\nSET NAMES {r[3]}//kit//\nUSE {q(sch)}//kit//\n{r[2]}//kit//\n" for sch, r in todo) + 'DELIMITER ;\n')
    if os.path.exists(suspended_file(db)): os.remove(suspended_file(db))


def triggers_heal(db):
    """triggers a killed run left dropped: back (every command that changes data starts with it)"""
    p = suspended_file(db)
    if os.path.exists(p): triggers_on(db, [tuple(x) for x in json.load(open(p, encoding='utf-8'))])


def journal_map(db):
    """mirror table -> (schema, table) of the cascade guard (empty without the journal schema)"""
    try: return {r[0]: (r[1], r[2]) for r in db.rows(f'SELECT mirror, sch, tbl FROM {q(JOURNAL)}.cg_map')}
    except RuntimeError as e:
        if GONE.search(str(e)): return {}
        raise


def same_key(a, t, was, c, rows, cols):
    """did column c hold the key column was's value in every row when it took the name: the mark's first slice, then the row events since (rows: those of t, binlog order)"""
    def text(v): return 'NULL' if v[0] == 'null' else v[1].upper() if v[0] == 'str' else v[1].encode().hex().upper()
    for d in [x for x in (a.slices or '').split(',') if x]:
        with open(os.path.join(d, 'index.json'), encoding='utf-8') as fh: x = next((x for x in json.load(fh)['items'] if f"{low(x['schema'])}.{low(x['table'])}" == t), None)
        if not x: continue
        f, pk = {n.lower(): f for n, f in (x['columns'] or {}).items()}.get(c), [p.lower() for p in x['pk']]
        if not f or was not in pk: return False
        with gzip.open(os.path.join(d, f), 'rt', encoding='utf-8') as fh: off = {tuple(v[:len(pk)]) for v in (l.rstrip('\n').split('\t') for l in fh) if v[pk.index(was)] != v[len(pk)]}   # keys of the rows where they differ
        for r in rows:
            for part, i in (resolve(r, cols, r['names']) or {}).items():
                i = {n.lower(): v[:2] for n, v in i.items()}
                if was not in i or c not in i: continue   # written after the change of names
                k = tuple(text(i[p]) for p in pk if p in i)
                if part == 'before' or i[was] == i[c]: off.discard(k)
                elif len(k) < len(pk): return False   # the row cannot be followed
                else: off.add(k)
        return not off
    return False


def flashback(a, db, schemas, frm, to, skips):
    """Plan or apply reverse SQL/BINLOG flashback over binlog events from --from to --to, verifying FK and unique invariants."""
    m = meta(db, schemas)
    fb = {}   # table -> why: left out of the flashback, seed restores it (envy.py)
    for t in [x for x in (a.exclude or '').split(',') if x]: fb[t] = 'left out by the restore plan'
    cut = {t: key(p) for t, _, p in (x.rpartition('@') for x in (a.cut or '').split(',') if x)}   # table loaded from a slice -> the position of that slice's mark
    cmap = journal_map(db)
    with tempfile.TemporaryDirectory(prefix='flashback-') as tmp:
        sp = os.path.join(tmp, 'rows.jsonl')
        with open(sp, 'w', encoding='utf-8') as spool: res = scan(a, schemas, skips, frm, to, spool, frozenset(m['trig']) | {t for t, cs in m['cols'].items() if any(c['type'] == 'float' for c in cs)}, cmap, cut)
        names, groups, fde = res.pop('names'), res.pop('groups'), res.pop('fde')
        with open(sp, encoding='utf-8') as fh: rows = [json.loads(l) for l in fh]
        full = set()
        moved, late = set(), set()   # late: tables made after the mark
        for r in rows: r['names'] = names[r['n']] if 'n' in r else None   # its columns when it was written: a DDL may have moved them since
        ren = [(key(d['at']), f"{d['schema']}.{d['table']}", d.get('to') or '', d['kind']) for d in res['ddl'] if d['kind'] in ('rename', 'create', 'drop')]
        def was_name(t, k):   # the name table t had at the mark, t as it was at k; None: made later, under a name a rename or drop had freed
            for i, (at, was, now, kind) in reversed(list(enumerate(ren))):
                if at < k and kind == 'rename' and now == t: t = was
                elif at < k and kind == 'create' and was == t and next((x[1] == t and x[3] != 'create' for x in reversed(ren[:i]) if t in x[1:3]), False): return None   # IF NOT EXISTS on a live table made none
            return t
        offs = {}   # table (its name at the mark) -> its columns dropped / renamed, in order
        for d in res['ddl']:
            if d.get('cols'): offs.setdefault(was_name(f"{d['schema']}.{d['table']}", key(d['at'])), []).append((key(d['at']), [(c.lower(), to.lower(), typ) for c, to, typ in d['cols']]))
        twin = set()   # (table, key column) whose name went to a column of the mark with the same values
        for t in [t for t in offs if t not in cut and a.cmd == 'apply']:
            src = {c['name'].lower(): c['name'].lower() for c in m['cols'].get(t) or []}   # column name -> its name at the mark; not there: a column added since
            for _, ops in offs[t]: src = {c: s for c, s in src.items() if c not in {x[0] for x in ops}} | {to: src[c] for c, to, _ in ops if to and c in src}
            for was in [c['name'].lower() for c in m['cols'].get(t) or [] if c['pk'] and src.get(c['name'].lower(), c['name'].lower()) != c['name'].lower()]:   # the pairs (1, 2), (2, 1) then look whole to not_back; a copy of the key made after the mark is left to it
                took = max((at for at, ops in offs[t] if was in [to for c, to, _ in ops if c != was]), default=(0, 0))   # when it took the name: later writes prove nothing
                if src[was] and same_key(a, t, was, src[was], [r for r in rows if key(r['at']) < took and was_name(f"{r['s']}.{r['t']}", key(r['at'])) == t], m['cols'][t]): twin.add((t, was)); continue
                fb.setdefault(t, f'another column took the name of its key column {was} after the mark: its rows cannot be told apart')
        for r in rows if offs else []:   # a column dropped, renamed or of another type before the row was written: its values under its name at the mark, or none
            t = was_name('.'.join(cmap[r['t']]) if r['s'] == JOURNAL and r['t'] in cmap else f"{r['s']}.{r['t']}", key(r['at']))
            if not t or t not in offs: continue
            first, real = {}, {c['name'].lower(): c for c in m['cols'].get(t) or []}   # first: column name -> its name at the mark ('': none)
            for at, ops in offs[t]:
                if at < key(r['at']):   # one ALTER reads all names as they were before it
                    was = {c: first.get(c, c) for c, _, _ in ops}
                    first = first | {c: '' for c in was} | {to: was[c] if was[c] not in real or holds(real[was[c]]['ctype'], typ, *(real[was[c]][k] for k in ('null', 'cs', 'ai'))) else '' for c, to, typ in ops if to}
            took = {k for k in {n.lower() for n in r['names'] or []} & set(real) if real[k]['pk'] and ((t, k) in twin or first.get(k, k) and first.get(k) not in real)}   # the key's name is on a copy of it: the restored table has the copy's values
            if first: first = {n: '' if s in took else s for n, s in first.items()} | {k: k for k in took}
            if first and r['names']: r['names'] = [(real.get(first[n.lower()]) or {'name': first[n.lower()]})['name'] if n.lower() in first else n for n in r['names']]
        for r in rows:   # rows written under a later name of a table: undone on the name it has at the mark
            o = f"{r['s']}.{r['t']}"; t = was_name(o, key(r['at']))
            if t is None: late.add(o)
            if t == o or o in m['cols'] or t not in m['cols'] or t in cut: continue
            r['s'], r['t'] = t.split('.', 1)
            for x, n in ((o, -1), (t, 1)): res['tables'].setdefault(x, {'insert': 0, 'update': 0, 'delete': 0})[r['op']] += n
            if not any(res['tables'][o].values()): del res['tables'][o]
            moved.add(t)
        moved_at, late_rows = {}, {}   # table (its name at the mark) -> its first DDL, the keys of its rows written before that
        for d in [d for d in res['ddl'] if d['kind'] not in ('create', 'object')]: moved_at.setdefault(was_name(f"{d['schema']}.{d.get('table')}", key(d['at'])), key(d['at']))
        for r in rows:
            t = '.'.join(cmap[r['t']]) if r['s'] == JOURNAL and r['t'] in cmap else f"{r['s']}.{r['t']}"
            if t not in moved_at or key(r['at']) < moved_at[t]: k = slice_keys(r, m['cols'].get(t) or []); late_rows.setdefault(t, []).append(k if r['s'] != JOURNAL else (1, 1) if isinstance(k, tuple) else [k[1], set()])   # a journal insert holds the child's row before the cascade
        made = late | {f"{d['schema']}.{d['table']}" for d in res['ddl'] if d['kind'] == 'create'}   # created after the mark: gone again, rows too
        for t in sorted(res['tables']):
            if t not in m['cols'] and t not in made: fb.setdefault(t, 'it does not exist now and no mark kept its slice')
        ddl_at = {}
        for d in res['ddl']:
            if d['table'] and d['kind'] != 'object': ddl_at.setdefault(f"{d['schema']}.{d['table']}", []).append(key(d['at']))
        first = {}
        for r in rows: first.setdefault(r.get('g'), key(r['at']))
        misfit = set()   # groups whose row events no longer fit: a table changed by DDL before them, or events that cannot be inverted
        for gi, g in groups.items():
            if any(t in m['cols'] and any(k < first.get(gi, (0, 0)) for k in ddl_at.get(t, [])) for t in group_tables(g, cmap)): misfit.add(gi); continue
            try: invert_group(g, schemas, {}, cmap)
            except (ValueError, IndexError, struct.error): misfit.add(gi)
        suspend = {t for t in moved if t in m['trig']}   # their tables' triggers are dropped while the SQL inverse runs, then created again
        for gi in misfit:
            suspend |= {t for t in group_tables(groups[gi], cmap) if t in m['trig']}
            for t in group_tables(groups[gi], cmap):
                if any(c['type'] == 'float' for c in m['cols'].get(t, [])): fb.setdefault(t, 'FLOAT values: the binlog text has 6 digits and its row events no longer fit')
            del groups[gi]
        for r in rows:   # a misfit group's journal rows: the child's before image put back by SQL
            if r['s'] == JOURNAL and r.get('g') in misfit and r['op'] == 'insert' and r['t'] in cmap:
                cs, ct = cmap[r['t']]
                r.update(s=cs, t=ct, op='delete', before=r.pop('after'))
        for r in rows:
            t = f"{r['s']}.{r['t']}"
            if r['s'] == JOURNAL or t not in m['cols'] or t in fb: continue
            if any(v[0] == 'partial' for img in (r.get('before') or {}, r.get('after') or {}) for v in img.values()): fb[t] = 'partial JSON updates in the binlog (binlog_row_value_options = PARTIAL_JSON): no before image'; continue
            if not r['names'] and t in ddl_at: fb[t] = 'its structure changed after the mark and the binlog has no column names (binlog_row_metadata = FULL)'; continue
            img = resolve(r, m['cols'][t], r['names'])
            lost = [c['name'] for c in m['cols'][t] if not c['gen'] and c['name'] not in img['before']] if a.cmd != 'plan' and img and r['op'] != 'insert' else []
            pks = [c['name'] for c in m['cols'][t] if c['pk']]
            was, now = [(t, repr([d[p] for p in pks])) if pks and all(p in d for p in pks) else None for d in ((img or {}).get('before') or {}, (img or {}).get('after') or {})]   # None: no key to follow the row by
            if r['op'] == 'insert' and pks and not now and img and a.cmd != 'plan': fb[t] = f"a row added after the mark had no key {', '.join(pks)}: it cannot be found again"; continue
            if r['op'] == 'insert': full |= {now} - {None}
            elif not lost or was in full: full |= {was, now} - {None}   # an older row event of it has every column: its inverse, run last, puts them back
            elif r['op'] == 'delete' or was != now or not was: fb[t] = f"a row deleted or given a new key after the mark had no column {', '.join(lost)} any more: its value cannot be put back"; continue
            r['rimg'] = {k: {n: v[1] for n, v in d.items()} for k, d in (resolve(r, m['cols'][t], r['names']) or {}).items()}
        for t in {f"{r['s']}.{r['t']}" for r in rows} & set(cut):
            if t in m['cols'] and not any(c['pk'] for c in m['cols'][t]): fb.setdefault(t, 'no primary key: rows written between the mark and its slice cannot be told apart')
        for t, why in cascade_gaps(rows, m, res['ddl']).items(): fb.setdefault(t, why)
        res['suspended'] = sorted(suspend)
        txs, cur, seen = [], None, set()
        for r in reversed(rows):   # one global order, newest first: FK order holds by construction
            t, gi = f"{r['s']}.{r['t']}", r.get('g')
            if gi in groups:   # triggers or the cascade journal: the group as inverted row events
                if gi in seen: continue
                seen.add(gi); item = ('raw', gi, {x for x in group_tables(groups[gi], cmap) if x in m['cols']})
            else:
                if r['s'] == JOURNAL or t not in m['cols'] or t in fb: continue
                x = inverse(r, m['cols'][t], r['names'], t in cut)
                if x is None: fb[t] = 'its values cannot be mapped to columns (structure changed after the mark)'; continue
                item = ('sql', x, {t})
            if cur is None or cur['tx'] != r['tx']: cur = {'tx': r['tx'], 'items': []}; txs.append(cur)
            cur['items'].append(item)
        def live(): return {t: c for t, c in res['tables'].items() if t in m['cols'] and t not in fb}
        res['statements'] = sum(c['insert'] + c['update'] + c['delete'] for c in live().values())
        res['ai'] = sorted(t for t, c in live().items() if any(x['ai'] for x in m['cols'][t]) and c['insert'])
        res['fallback'] = [{'table': t, 'why': w} for t, w in sorted(fb.items())]
        if groups and not fde: res['refused'].append('the binlog gave no format description event: row events cannot be applied')
        if a.cmd == 'plan' or res['refused']: return res
        def sql_of(it): return (it[1] if not (it[2] & set(fb)) else '') if it[0] == 'sql' else invert_group(groups[it[1]], schemas, fb, cmap)
        out = a.out or os.path.join(tmp, 'flashback.sql')
        start, rounds = 0, 0
        saved = triggers_off(db, suspend)
        try:
            while True:   # whole transactions per batch; a batch that fails on one table: that table falls back, the rest goes on
                batches, i = [], start
                while i < len(txs):
                    b, tabs, s0 = [], set(), i
                    while i < len(txs) and (not b or len(b) + len(txs[i]['items']) <= a.batch):
                        for it in txs[i]['items']:
                            x = sql_of(it)
                            if x: b.append(x); tabs |= it[2] - set(fb)
                        i += 1
                    if b: batches.append((s0, b, tabs))
                with open(out, 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write("SET SESSION sql_log_bin = 0; SET SESSION foreign_key_checks = 0; SET SESSION unique_checks = 0; SET SESSION time_zone = '+00:00'; SET SESSION sql_mode = 'NO_AUTO_VALUE_ON_ZERO'; SET NAMES utf8mb4;\n")
                    if fde and groups: fh.write(f"BINLOG '{base64.b64encode(fde).decode()}';\n")
                    for n, (_, b, tabs) in enumerate(batches, 1):
                        cs = checks(m, tabs, fb)
                        fh.write(f"SELECT 'BATCH {n}';\nSTART TRANSACTION;\n")
                        for j, (_, sql) in enumerate(cs): fh.write(f'SET @c{j} = ({sql});\n')
                        fh.write('\n'.join(b) + '\n')
                        for j, (name, sql) in enumerate(cs): fh.write(f"SELECT {inl(['CHECK ' + name])}; DO JSON_EXTRACT('[1]', IF(({sql}) > @c{j}, 'grew', '$'));\n")
                        fh.write('COMMIT;\n')
                    for t in [x for x in res['ai'] if x not in fb]: fh.write(f"ALTER TABLE {q(t.split('.', 1)[0])}.{q(t.split('.', 1)[1])} AUTO_INCREMENT = 1;\n")   # InnoDB takes max + 1
                r = db.run_file(out)
                res['applied'] = r.returncode == 0; res['out'] = a.out or ''
                if not r.returncode: break
                said = re.findall(r'^(BATCH \d+|CHECK .+)$', r.stdout.decode(errors='replace'), re.M)
                err = r.stderr.decode(errors='replace').strip()
                nb = int(([x for x in said if x.startswith('BATCH')][-1:] or ['BATCH 1'])[0].split()[1])
                chk = said[-1][6:] if said and said[-1].startswith('CHECK') and 'Invalid JSON path' in err else ''
                tabs = batches[nb - 1][2] if nb <= len(batches) else set()
                hit = re.match(r'(?:orphans|duplicates) (\S+)', chk).group(1) if chk else next((t for t in sorted(tabs) if re.search(r'(?i)`?%s`?\.`?%s`?' % tuple(re.escape(x) for x in t.split('.', 1)), err)), None)
                if not hit and len(tabs) == 1: hit = next(iter(tabs))
                if not hit or hit in fb or rounds >= 50:   # param-ok: retry bound
                    res['error'] = f"BATCH {nb} rolled back{(': ' + chk + ' grew') if chk else ''} ({err[-200:]}); earlier batches are committed"; break
                fb[hit] = f"batch {nb} failed on it: {chk + ' grew' if chk else err[-160:]}"
                res['fallback'] = [{'table': t, 'why': w} for t, w in sorted(fb.items())]
                start, rounds = batches[nb - 1][0], rounds + 1
        finally: triggers_on(db, saved)   # the suspended triggers back, unlogged: the same definitions as before
        res['statements'] = sum(c['insert'] + c['update'] + c['delete'] for c in live().values())
        if a.slices and res['applied']:   # a value whose row was not found again went without an error
            for t, w in not_back(a, db, {t for t in m['cols'] if t.split('.', 1)[0] in schemas} - set(fb) - set(cut), late_rows, tmp).items(): fb[t] = w
            res['fallback'] = [{'table': t, 'why': w} for t, w in sorted(fb.items())]
        return res


# ---- touched: which tables / columns pending migrations change (their SQL, else their files' text: a superset)
SQL_TOKEN = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`|/\*.*?\*/|^[ \t]*--[^\n]*|--(?=\s|$)[^\n]*|#[^\n]*|;", re.S | re.M)


def touched_sql(sql, out):
    """Parse DDL statements in SQL text and append touched table/column slice descriptors to out."""
    sql = SQL_TOKEN.sub(lambda m: '\0' if m.group(0) == ';' else m.group(0) if m.group(0)[0] in '\'"`' else ' ', sql)   # a ';' or a comment mark inside a text or a name splits nothing
    for st in (' '.join(x.split()) for x in sql.split('\0')):
        inner = re.search(r'(?i)(?<=\W)(?:ALTER|DROP|TRUNCATE|RENAME)\s+TABLE\b.*', st)   # in a procedure body or an IF .. THEN
        for d in ddl_of(st, '') + (ddl_of(inner.group(0), '') if inner else []):
            if not d['table'] or d['kind'] in ('database', 'unknown', 'object'): continue
            kind = {'drop': 'table', 'truncate': 'table'}.get(d['kind'], 'create')
            cols = [c + (' key ' if typ == ' not null' and c == to else '') for c, to, typ in d.get('cols') or []]   # 'c key ': only a new key, sliced where it may hold NULL (no real name ends in a blank)
            out.append({'table': d['table'], 'kind': 'column' if cols else kind, 'columns': cols, 'to': (d.get('to') or '').split('.')[-1]})
            if d.get('to'): out.append({'table': d['to'].split('.')[-1], 'kind': 'create', 'columns': []})


def _json_as_xml(text):
    """A JSON Liquibase changelog as the XML tags touched_cmd reads ({"dropColumn": {"tableName": ..}} -> <dropColumn tableName=".."/>; KA8-29f W13)."""
    try:
        doc = json.loads(text)
    except ValueError:
        return text
    out = []

    def walk(v):
        if isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, dict):
            for k, x in v.items():
                if k == 'rollback':
                    continue   # never runs forward
                body = x.get('sql' if k == 'sql' else 'procedureBody') if isinstance(x, dict) and k in ('sql', 'createProcedure') else None
                if isinstance(body, str):
                    out.append(f'<{k}>{html.escape(body, False)}</{k}>')
                elif isinstance(x, dict) and (x.get('tableName') or x.get('baseTableName') or x.get('oldTableName')):
                    at = ' '.join(f'{n}="{x[n]}"' for n in ('tableName', 'baseTableName', 'columnName', 'oldColumnName', 'oldTableName', 'newTableName', 'column1Name', 'column2Name') if isinstance(x.get(n), str))
                    cols = [c.get('column', {}).get('name') for c in x.get('columns') or [] if isinstance(c, dict) and isinstance(c.get('column'), dict)]
                    out.append(f'<{k} {at}>' + ''.join(f'<column name="{c}"/>' for c in cols if c) + f'</{k}>' if k == 'dropColumn' and cols else f'<{k} {at}/>')
                    walk(x)
                else:
                    walk(x)
    walk(doc)
    return '\n'.join(out)


def touched_cmd(a):
    """Inspect migration files (SQL or Liquibase XML/YAML/JSON) and return normalized per-table slice items."""
    out = []
    for f in [x for x in (a.files or '').split(',') if x]:
        text = open(f, encoding='utf-8', errors='replace').read()
        if f.lower().endswith('.json'):
            text = _json_as_xml(text)
        if f.lower().endswith(('.xml', '.yaml', '.yml', '.json')):   # Liquibase-style changelogs: tags / keys naming tables
            text = re.sub(r'(?s)<rollback\b[^>]*/>|<rollback\b[^>]*>.*?</rollback>', ' ', text)   # never runs forward: its DROP is no slice (YAML / JSON: slice skips absent columns)
            for m in re.finditer(r'<(\w+)\b([^>]*)>|-\s*(\w+):\s*\n((?:\s+\w+:.*\n)+)', text):
                tag, attrs = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
                at = dict(re.findall(r'(\w+)\s*[=:]\s*"?([\w.]+)"?', attrs or ''))
                t, to = ((at.get(k) or at.get(b) or '').split('.')[-1] for k, b in (('tableName', 'baseTableName'), ('newTableName', '')))
                if tag == 'renameTable' and to:
                    out += [{'table': (at.get('oldTableName') or '').split('.')[-1], 'kind': 'create', 'columns': [], 'to': to}, {'table': to, 'kind': 'create', 'columns': []}]; continue
                if not t: continue
                if tag in ('dropColumn', 'modifyDataType', 'renameColumn', 'mergeColumns'):
                    cols = [at.get('column1Name'), at.get('column2Name')] if tag == 'mergeColumns' else [at.get('columnName') or at.get('oldColumnName')]
                    if tag == 'dropColumn' and not cols[0] and m.group(1) and not attrs.rstrip().endswith('/'):   # <column name> children
                        e = text.find('</dropColumn>', m.end())
                        cols = re.findall(r'<column\b[^>]*?\bname\s*=\s*"([\w.]+)"', text[m.end():max(e, m.end())])
                    elif tag == 'dropColumn' and not cols[0]:   # YAML: the "- column: name:" items indented under it
                        ind = m.start() - text.rfind('\n', 0, m.start()) - 1
                        cols = re.findall(r'(?m)^\s+name:\s*"?([\w.]+)', re.match(r'(?:[ \t]{%d,}\S.*\n?|[ \t]*\n)*' % (ind + 1), text[m.end():]).group(0))
                    out.append({'table': t, 'kind': 'column', 'columns': [c for c in cols if c]})
                elif tag == 'dropTable': out.append({'table': t, 'kind': 'table', 'columns': []})
                elif tag not in ('insert', 'update', 'delete', 'loadData', 'loadUpdateData', 'column', 'where'): out.append({'table': t, 'kind': 'create', 'columns': []})
            for m in re.finditer(r'(?s)<(sql|createProcedure)\b[^>]*>(.*?)</\1>', text): touched_sql(re.sub(r'(?s)<!--.*?-->|<!\[CDATA\[(.*?)\]\]>|([^<]+|<)', lambda y: html.unescape(y.group(2)) if y.group(2) else y.group(1) or ' ', m.group(2)), out)   # &#39; is a quote, no '#' comment; CDATA is read as it is
        else: touched_sql(text, out)
    for i, x in reversed(list(enumerate(out))):   # renamed away, then dropped / truncated there or its name used again: its rows go with no row event
        if x.get('to') and any(y['table'].lower() == x['table'].lower() or y['table'].lower() == x['to'].lower() and y['kind'] == 'table' for y in out[i + 1:]): x['kind'] = 'table'
        if x.get('to'):   # columns dropped / changed under a later name lie in the old one now (from the last: a chain of names, back again too)
            x['columns'] = x['columns'] + [c for y in out[i + 1:] if y['table'].lower() == x['to'].lower() for c in y['columns']]
            if x['columns'] and x['kind'] != 'table': x['kind'] = 'column'
    by = {}
    for x in out:   # one item per table: table > column > create, columns merged
        y = by.setdefault(x['table'].lower(), {'table': x['table'], 'kind': 'create', 'columns': []})
        rank = {'create': 0, 'column': 1, 'table': 2}
        if rank[x['kind']] > rank[y['kind']]: y['kind'] = x['kind']
        y['columns'] = sorted(set(y['columns']) | set(x['columns']))
    return {'items': sorted(by.values(), key=lambda x: x['table'].lower())}


# ---- slices: what a migration release destroys, kept before it runs
def pk_of(db, sch, t):
    return [r[0] for r in db.rows(f"SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = {inl([sch])} AND TABLE_NAME = {inl([t])} AND CONSTRAINT_NAME = 'PRIMARY' ORDER BY ORDINAL_POSITION")]


def stream_gz(cmd, f, end, what):
    """cmd's stdout -> gzip file f, its last line end dropped; under load a client can exit 0 with nothing written: without end
    the read goes again, 3 times, then fails (an empty slice is never kept as good)"""
    hold = len(end) + 3   # the end line, the line break before it and after it (CRLF) stay out of f until the stream ends
    for _ in range(3):
        p = None
        try:
            with gzip.open(f, 'wb') as gz, tempfile.TemporaryFile() as err:   # stderr to a file: a full stderr pipe would hang the stdout read
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err)
                held = b''
                for chunk in iter(lambda: p.stdout.read(1 << 20), b''):
                    held += chunk; gz.write(held[:-hold]); held = held[-hold:]
                if p.wait(): err.seek(0); raise RuntimeError(f'{what}: exit {p.returncode}: {err.read().decode(errors="replace").strip()[-200:]}')
                held = held.rstrip(b'\r\n')
                if held == end or held.endswith(b'\n' + end): gz.write(held[:-len(end)]); return
        except BaseException:
            if p and p.poll() is None: p.kill(); p.wait()
            if os.path.exists(f): os.remove(f)   # a partial slice is never left behind
            raise
    os.remove(f)
    raise RuntimeError(f'{what}: exit 0 without its end line 3 times: the slice was not read whole, none kept')


def read_col(db, a, sch, t, pk, c, tz, f):
    """One column of a table with its key, a line per row, into the gzip file f."""
    sel = ', '.join(f'HEX(CAST({q(k)} AS BINARY))' for k in pk) + f', HEX(CAST({q(c)} AS BINARY)), {q(c)} IS NULL'
    stream_gz(db.base(a.mysql) + ['-N', '-B', '--unbuffered', '-e', f"SET SESSION time_zone = '{tz}'; SELECT {sel} FROM {q(sch)}.{q(t)}; SELECT '{ROWS_END}'"], f, ROWS_END.encode(), f'slice {sch}.{t}.{c}')


def slice_keys(r, cols):
    """The key of a row event as a slice line starts with it, (before, after), each in both number readings. A key type whose text may differ: a tuple, the rows it can explain (missing, too many)."""
    pks, img = [c for c in cols if c['pk']], resolve(r, cols, r['names'])
    if not img or not all(re.search(r'int$|char$', c['type']) and 'zerofill' not in c['ctype'] and c['name'] in d for c in pks for d in img.values()):
        ks = [[d.get(c['name'], [None])[:2] for c in pks] for d in (img or {}).values()]
        return (1, 1) if not ks or [None] in sum(ks, []) else (int(r['op'] != 'delete'), int(r['op'] == 'delete' or ks[0] != ks[-1]))
    def text(v, u): return v[1].upper() if v[0] == 'str' else (u and v[2:] and v[2] or v[1]).encode().hex().upper()
    return [{'\t'.join(text(img[k][c['name']], u) for c in pks).encode() for u in (0, 1)} if k in img else set() for k in ('before', 'after')]


def not_back(a, db, tables, late, tmp):
    """After a restore: table -> why, for each one whose sliced columns are not again what the slices hold (late: the slice_keys of its rows written before its first DDL)."""
    out, seen = {}, set()
    for d in [x for x in (a.slices or '').split(',') if x]:   # oldest first: only a table's first slice is of the mark
        with open(os.path.join(d, 'index.json'), encoding='utf-8') as fh: idx = json.load(fh)
        tz = idx.get('tz') or db.rows('SELECT @@GLOBAL.time_zone')[0][0]
        for x in idx['items']:
            t = f"{low(x['schema'])}.{low(x['table'])}"
            gone, extra = [sum(k[i] for k in late.get(t, []) if isinstance(k, tuple)) for i in (0, 1)]   # what late rows of unknown key explain
            own, must, born = set(), [], set()   # late rows: every key they had; the keys the mark had; the keys made since
            for was, now in [k for k in late.get(t, []) if isinstance(k, list)]:
                if was and not was & (own | born): must.append(was)
                own |= was | now; born |= now
            for c, f in ({} if t in seen or t not in tables else x['columns'] or ({x['pk'][0]: x['keys']} if x.get('keys') else {})).items():
                got = os.path.join(tmp, 'now.gz')
                try: read_col(db, a, *t.split('.', 1), x['pk'], c, tz, got)
                except RuntimeError as e: out[t] = f'its column {c} cannot be read again: {str(e)[-160:]}'; continue
                have, keys, more = set(), set(), set()   # more: keys of rows that no late write explains
                with gzip.open(got, 'rb') as fh:
                    for l in fh:
                        k = l.rsplit(b'\t', 2)[0]; have.add(hash(l))
                        if k in own: keys.add(k)
                        else: more.add(hash(k))
                n = sum(not k & keys for k in must)
                with gzip.open(os.path.join(d, f), 'rb') as fh:
                    for l in fh: k = l.rsplit(b'\t', 2)[0]; n += hash(l) not in have and k not in own; more.discard(hash(k))
                many = len(more) + len((keys & born) - set().union(*must))
                if n > gone or many > extra: out[t] = f'{max(n, many)} row(s) differ from the mark in their key or in {c}'
            seen.add(t)
    return out


def slice_cmd(a, db):
    """Capture pre-migration CREATE TABLE DDL, table dumps, altered-column slices, and routines/triggers into --out/index.json."""
    spec = json.load(open(a.spec, encoding='utf-8'))
    os.makedirs(a.out, exist_ok=True)
    items, total = [], 0
    for it in spec:
        sch, t, kind = it['schema'], it['table'], it.get('kind', 'create')
        x = {'schema': sch, 'table': t, 'kind': kind, 'create': db.create(sch, t), 'columns': {}, 'rows': '', 'pk': [], 'noPk': False}
        if x['create'] is None: items.append(x); continue   # the migration creates it: the reverse is a drop
        total += len(x['create'])
        base = hashlib.sha1(f'{sch}.{t}'.encode()).hexdigest()[:12]
        if kind == 'table':
            f = os.path.join(a.out, f'{base}.rows.sql.gz')
            stream_gz([a.mysqldump, '-h', a.host, '-P', str(a.port), '-u', a.user, '--single-transaction', '--no-create-info', '--hex-blob', '--skip-triggers',   # --compact minus --skip-comments: the footer is the end line
                       '--skip-add-locks', '--skip-disable-keys', '--skip-set-charset', '--skip-dump-date', '--skip-extended-insert', '--set-gtid-purged=OFF', '--default-character-set=utf8mb4', sch, t],
                      f, DUMP_END, f'mysqldump {sch}.{t}')
            x['rows'] = os.path.basename(f); total += os.path.getsize(f)
        if kind == 'column' or it.get('columns'):   # a 'table' too: when it is not emptied, only its columns go back
            x['pk'], asked = pk_of(db, sch, t), it.get('columns') or []
            nul = {n.lower() for n, v in parts(x['create'])[0].items() if ' NOT NULL' not in v.split(" COMMENT '")[0]}
            cols = sorted({c.removesuffix(' key ') for c in asked if not c.endswith(' key ') or c[:-5].lower() in nul})
            if not x['pk'] and (cols or not asked): x['noPk'] = True   # a new key on a column that may hold NULL: the migration may write one first, its row is not found again
            have = {n.lower() for n in parts(x['create'])[0]}
            for c in [] if x['noPk'] else [c for c in cols if c.lower() in have]:   # a column not there yet holds nothing
                f = os.path.join(a.out, f'{base}.{hashlib.sha1(c.encode()).hexdigest()[:8]}.tsv.gz')
                read_col(db, a, sch, t, x['pk'], c, '+00:00', f)
                x['columns'][c] = os.path.basename(f); total += os.path.getsize(f)
        if not x['columns'] and not x['noPk']:   # its keys: a later migration may lose them, and only a table's first slice is compared
            x['pk'] = x['pk'] or pk_of(db, sch, t)
            if x['pk']:
                f = os.path.join(a.out, f'{base}.keys.tsv.gz'); read_col(db, a, sch, t, x['pk'], x['pk'][0], '+00:00', f)
                x['keys'] = os.path.basename(f); total += os.path.getsize(f)
        items.append(x)
    objs = objects_of(db, [x for x in (a.objects or '').split(',') if x]) if a.objects else []
    total += sum(len(o['create']) for o in objs)
    idx = {'items': items, 'bytes': total, 'objects': objs, 'tz': '+00:00'}
    with open(os.path.join(a.out, 'index.json'), 'w', encoding='utf-8') as fh: json.dump(idx, fh)
    return {'bytes': total, 'items': len(items), 'objects': len(objs), 'noPk': [f"{x['schema']}.{x['table']}" for x in items if x['noPk']], 'dir': os.path.abspath(a.out)}


# ---- structure: back to the CREATE text of a slice
def norm_create(t):
    """CREATE text without the counter and the system tablespace clause (MySQL prints it only once an ALTER rebuilt a table there; no
    ALTER takes the clause away); any other tablespace stays compared"""
    return re.sub(r' /\*!50100 TABLESPACE `innodb_system` \*/| AUTO_INCREMENT=\d+', '', (t or '').strip())


def body_end(create):
    """index of the ')' that closes the column list: the last line starting with ')' (a COMMENT or PARTITION ')' comes after it)"""
    i = create.rfind('\n)')
    return i + 1 if i >= 0 else create.rindex(')')


def parts(create):
    """(columns {name: def} in order, keys {name: line}, fks {name: line}) of a CREATE TABLE text"""
    cols, keys, fks = {}, {}, {}
    body = create[create.index('(') + 1:body_end(create)]
    for line in (l.strip().rstrip(',') for l in body.split('\n') if l.strip()):
        if line.startswith('`'):
            m = re.match(r'`((?:[^`]|``)+)`\s+(.*)$', line); cols[m.group(1)] = m.group(2)
        elif line.startswith('CONSTRAINT') and 'FOREIGN KEY' in line: fks[re.match(r'CONSTRAINT `([^`]+)`', line).group(1)] = line
        elif line.startswith('PRIMARY KEY'): keys['PRIMARY'] = line
        else:
            m = re.match(r'(?:UNIQUE |FULLTEXT |SPATIAL )?KEY `([^`]+)`|CONSTRAINT `([^`]+)`', line)
            if m: keys[m.group(1) or m.group(2)] = line
    return cols, keys, fks


def inverse_alter(sch, t, cur, old, one=False):
    """(ALTER statements, FK adds, renames [(cur name, old name)]) that turn CREATE text cur into old"""
    cc, ck, cf = parts(cur); oc, ok, of = parts(old)
    tn, out, ren = f'{q(sch)}.{q(t)}', [], []
    out += [f'ALTER TABLE {tn} DROP FOREIGN KEY {q(n)};' for n in cf if of.get(n) != cf[n]]
    for n in ck:
        if ok.get(n) != ck[n]: out.append(f'ALTER TABLE {tn} DROP PRIMARY KEY;' if n == 'PRIMARY' else (f'ALTER TABLE {tn} DROP CHECK {q(n)};' if ck[n].startswith('CONSTRAINT') else f'ALTER TABLE {tn} DROP INDEX {q(n)};'))
    names = list(oc)
    prev = lambda ns, n: ns[ns.index(n) - 1] if ns.index(n) else None
    for n in [x for x in cc if x not in oc]:   # a renamed column (same definition, same column before it) goes back by name, values kept
        was = next((o for o in names if o not in cc and oc[o] == cc[n] and prev(names, o) == prev(list(cc), n)), None)
        if was: out.append(f'ALTER TABLE {tn} CHANGE COLUMN {q(n)} {q(was)} {oc[was]};'); cc = {(was if k == n else k): v for k, v in cc.items()}; ren.append((n, was))
        else: out.append(f'ALTER TABLE {tn} DROP COLUMN {q(n)};')
    lay = [n for n in cc if n in oc]   # the columns' order, made the old one from the left
    for i, n in enumerate(names):
        at = 'FIRST' if i == 0 else 'AFTER ' + q(names[i - 1])
        if n not in lay: out.append(f'ALTER TABLE {tn} ADD COLUMN {q(n)} {oc[n]} {at};'); lay.insert(i, n)
        elif lay[i] != n: out.append(f'ALTER TABLE {tn} MODIFY COLUMN {q(n)} {oc[n]} {at};'); lay.remove(n); lay.insert(i, n)
        elif cc[n] != oc[n]: out.append(f'ALTER TABLE {tn} MODIFY COLUMN {q(n)} {oc[n]};')
    out += [f'ALTER TABLE {tn} ADD {ok[n]};' for n in ok if ck.get(n) != ok[n]]
    note = lambda c: (re.search(r" COMMENT=('(?:[^'\\]|\\.|'')*')", c[body_end(c) + 1:]) or [0, "''"])[1]
    if note(cur) != note(old): out.append(f'ALTER TABLE {tn} COMMENT = {note(old)};')
    if out and (one or ck.get('PRIMARY') != ok.get('PRIMARY')):   # one ALTER: an AUTO_INCREMENT column has to be a key at the end of each
        ft = [x for x in out if x.startswith(f'ALTER TABLE {tn} ADD FULLTEXT ')][1:]   # InnoDB makes one FULLTEXT index per ALTER
        out = [f'ALTER TABLE {tn} ' + ', '.join(x[len(f'ALTER TABLE {tn} '):-1] for x in out if x not in ft) + ';', *ft]
    return out, [f'ALTER TABLE {tn} ADD {of[n]};' for n in of if cf.get(n) != of[n]], ren


def null_retry(db, items, lines, err, tz):
    """The statements of a second try, or []: only when the first one failed at its first ALTER (line 2, so nothing is changed yet) on a NULL, and no other
    table of the step differs from the mark. The NULLs pass as empty values (the refill sets them, the row flashback removes the newer rows); every other
    value has to fit in strict mode first and the ALTER is one statement, so a stop leaves the rows whole."""
    name = lambda x: f"{q(x['schema'])}.{q(x['table'])}"
    x = next((x for x in items if lines[1].startswith(f'ALTER TABLE {name(x)} ')), None) if re.search(r'ERROR (1138|1265) \(\w+\) at line 2:', err) else None
    if not x or not all(l.startswith((f'ALTER TABLE {name(x)} ', f'UPDATE {name(x)} ')) for l in lines[1:]): return []
    tn, cur, old = name(x), db.create(x['schema'], x['table'], tz), x['create']
    alters, fadd, _ = inverse_alter(x['schema'], x['table'], cur, old, True)
    (cc, _, _), (oc, _, _) = parts(cur), parts(old)
    tail = [re.sub(r" COMMENT='(?:[^'\\]|\\.|'')*'", '', c[body_end(c):]) for c in map(norm_create, (cur, old))]
    turned = [c for c in cc if c in oc and cc[c] != oc[c] and ' GENERATED ALWAYS ' not in oc[c]]
    null = {c.lower() for c in turned if ' NOT NULL' in oc[c].split(" COMMENT '")[0] and db.rows(f'SELECT 1 FROM {tn} WHERE {q(c)} IS NULL LIMIT 1')}
    if (len(alters) != 1 or fadd or tail[0] != tail[1]   # what could stop the restore after the ALTER
            or any(norm_create(db.create(y['schema'], y['table'], tz)) != norm_create(y['create']) for y in items if y is not x)
            or null - {c.lower() for c in x['columns'] or {}} or null & {k.lower() for k in x['pk']}   # no refill
            or not all(re.match(r'\w*(int|char)\b(?!.* zerofill)', oc.get(k, '')) for k in x['pk'])): return []   # a rounded key finds no refill
    fit, cs = f"{q(x['schema'])}.kit_fit", re.search(r' DEFAULT CHARSET=\w+( COLLATE=\w+)?', tail[1])
    return [lines[0], "SET @kit_mode = @@SESSION.sql_mode, SESSION sql_mode = CONCAT(@@SESSION.sql_mode, ',STRICT_ALL_TABLES');",
            *[f"CREATE TEMPORARY TABLE {fit} (c {oc[c].replace(' AUTO_INCREMENT', '')}){cs[0] if cs else ''}; INSERT INTO {fit} SELECT {q(c)} FROM {tn} WHERE {q(c)} IS NOT NULL; DROP TEMPORARY TABLE {fit};" for c in turned],
            "SET SESSION sql_mode = REPLACE(REPLACE(REPLACE(@kit_mode, 'TRADITIONAL', ''), 'STRICT_TRANS_TABLES', ''), 'STRICT_ALL_TABLES', '');",
            *alters, 'SET SESSION sql_mode = @kit_mode;', *[l for l in lines if l.startswith('UPDATE ')]]


def structure_cmd(a, db):
    """Revert altered/dropped/created tables back to their sliced CREATE definitions and refill preserved row slices."""
    d = a.dir; idx = json.load(open(os.path.join(d, 'index.json'), encoding='utf-8'))
    want = {low(x) for x in (a.tables or '').split(',') if x}
    emptied, loads = {low(x) for x in (a.emptied or '').split(',') if x}, set()   # truncated, or dropped and made again, after the mark
    tz = idx.get('tz') or db.rows('SELECT @@GLOBAL.time_zone')[0][0]   # an index without it was read in the server's zone: back in the same one
    sql, fk_last, done, fb = [f"SET SESSION sql_log_bin = 0; SET SESSION foreign_key_checks = 0; SET NAMES utf8mb4; SET SESSION time_zone = '{tz}';"], [], [], {}
    items = [x | {'schema': low(x['schema']), 'table': low(x['table'])} for x in idx['items']]
    items = [x for x in items if f"{x['schema']}.{x['table']}" in want]
    for k in want - {f"{x['schema']}.{x['table']}" for x in items}: fb[k] = 'its slice is not in the index of this mark'
    for x in items:
        sch, t, tn = x['schema'], x['table'], f"{q(x['schema'])}.{q(x['table'])}"
        cur = db.create(sch, t, tz)
        if x['create'] is None:
            if cur: sql.append(f'DROP TABLE {tn};'); done.append(f'{sch}.{t}: dropped (created after the mark)')
            continue
        if cur is None:
            if x['kind'] != 'table' or not x['rows']: fb[f'{sch}.{t}'] = 'dropped after the mark and no row slice kept'; continue
            cols, keys, fks = parts(x['create'])
            body = ',\n'.join([f'  {q(n)} {v}' for n, v in cols.items()] + [f'  {v}' for v in keys.values()])
            tail = x['create'][body_end(x['create']) + 1:]
            sql.append(f'CREATE TABLE {tn} (\n{body}\n){tail};')
            sql += [f'USE {q(sch)};', f"SOURCE {os.path.join(d, x['rows'][:-3]).replace(os.sep, '/')}"]; loads.add(f'{sch}.{t}')
            fk_last += [f'ALTER TABLE {tn} ADD {v};' for v in fks.values()]
            done.append(f'{sch}.{t}: recreated, rows from the slice')
        if cur is not None and f'{sch}.{t}' in emptied:
            if x['kind'] != 'table' or not x['rows']: fb[f'{sch}.{t}'] = 'emptied after the mark and no row slice kept'; continue
            sql.append(f'TRUNCATE TABLE {tn};')   # before the ALTERs: rows on their way out could break them
        if cur is not None and norm_create(cur) != norm_create(x['create']):
            alters, fadd, ren = inverse_alter(sch, t, cur, x['create'])
            gone = [p for p in re.findall(r'`((?:[^`]|``)+)`', parts(x['create'])[1].get('PRIMARY', '')) if p not in parts(cur)[0] and p not in [w for _, w in ren]]
            if gone and f'{sch}.{t}' not in emptied: fb[f'{sch}.{t}'] = f"its key column {', '.join(gone)} was dropped or renamed with another definition: the table stays as it is now"; continue
            sql += alters; fk_last += fadd
            done.append(f'{sch}.{t}: {len(alters) + len(fadd)} inverse ALTER(s)')
            back = [w for _, w in ren] + list(parts(cur)[0]) + list(x['columns'] or {})
            bare = [c for c, v in parts(x['create'])[0].items() if c.lower() not in {b.lower() for b in back} and ' GENERATED ALWAYS ' not in v]
            if bare and f'{sch}.{t}' not in emptied: fb[f'{sch}.{t}'] = f"column {', '.join(bare)} was dropped after the mark and no slice kept its values"
            for n, was in ren:   # paired by definition only: without a slice a drop + add could pass as a rename
                if was not in (x['columns'] or {}) and f'{sch}.{t}' not in emptied: fb[f'{sch}.{t}'] = f'{n} -> {was} paired by definition only: no slice proves a rename'
        if cur is not None and f'{sch}.{t}' in emptied:
            sql += [f'USE {q(sch)};', f"SOURCE {os.path.join(d, x['rows'][:-3]).replace(os.sep, '/')}"]; loads.add(f'{sch}.{t}')
            done.append(f'{sch}.{t}: emptied after the mark, rows from the slice')
        if f'{sch}.{t}' in loads: continue   # its rows came whole from the slice
        if x['noPk']: fb[f'{sch}.{t}'] = 'no primary key: its dropped / changed column values cannot be put back exactly'
        for c, f in (x['columns'] or {}).items():
            cmap = {r[0]: r[1].lower() for r in db.rows(f"SELECT COLUMN_NAME, DATA_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = {inl([sch])} AND TABLE_NAME = {inl([t])}")} if cur else {}
            dt = cmap.get(c) or (re.match(r'(\w+)', parts(x['create'])[0].get(c, 'x')).group(1).lower())
            pkt = {p: (cmap.get(p) or re.match(r'(\w+)', parts(x['create'])[0].get(p, 'x')).group(1).lower()) for p in x['pk']}
            n, keep = 0, ''.join(f', {q(k)} = {q(k)}' for k, z in parts(x['create'])[0].items() if ' ON UPDATE CURRENT_TIMESTAMP' in z and k.lower() != c.lower())   # it must not fire
            with gzip.open(os.path.join(d, f), 'rt', encoding='utf-8') as fh:
                for line in fh:
                    v = line.rstrip('\n').split('\t'); k = len(x['pk'])
                    val = 'NULL' if v[k + 1] == '1' else hexlit(v[k], dt)
                    sql.append(f"UPDATE {tn} SET {q(c)} = {val}{keep} WHERE {' AND '.join(f'{q(p)} = {hexlit(h, pkt.get(p, ""))}' for p, h in zip(x['pk'], v[:k]))};"); n += 1
            done.append(f'{sch}.{t}.{c}: {n} value(s) refilled')
    fbl = [{'table': t, 'why': w} for t, w in sorted(fb.items())]
    if not a.apply: return {'refused': [], 'fallback': fbl, 'done': done, 'statements': len(sql) + len(fk_last) - 1}
    for x in items:   # dropped tables first (rows go in before FKs come back)
        if f"{x['schema']}.{x['table']}" in loads:
            with gzip.open(os.path.join(d, x['rows']), 'rb') as gz, open(os.path.join(d, x['rows'][:-3]), 'wb') as fh: fh.write(gz.read())
    path = a.out or os.path.join(tempfile.gettempdir(), f'structure-{os.getpid()}.sql')
    with open(path, 'w', encoding='utf-8', newline='\n') as fh: fh.write('\n'.join(sql + fk_last) + '\n')
    saved = triggers_off(db, {f"{x['schema']}.{x['table']}" for x in items if (x['columns'] or f"{x['schema']}.{x['table']}" in loads) and db.create(x['schema'], x['table'])})   # refills fire no app trigger
    try:
        r = db.run_file(path); err = r.stderr.decode(errors='replace').strip()[-300:]
        again = null_retry(db, items, sql + fk_last, err, tz) if r.returncode else []
        if again:
            with open(path, 'w', encoding='utf-8', newline='\n') as fh: fh.write('\n'.join(again) + '\n')
            r = db.run_file(path); err += f"; with empty values for the NULLs: {r.stderr.decode(errors='replace').strip()[-300:]}"
    finally:   # a run_file raise leaves no temp file or unpacked rows behind
        triggers_on(db, saved)
        if not a.out: os.remove(path)
        for x in items:
            if x['rows'] and os.path.exists(os.path.join(d, x['rows'][:-3])): os.remove(os.path.join(d, x['rows'][:-3]))
    if r.returncode:
        at = re.search(r'at line (\d+):', err)
        hit = re.findall(r'^(?:(?:ALTER|CREATE|DROP|TRUNCATE) TABLE|UPDATE) (`.+?`\.`.+?`)[ ;]', '\n'.join('\n'.join(sql + fk_last).split('\n')[:int(at[1])]), re.M) if at else []
        past = ', '.join(sorted(set(hit) - {hit[-1]})) if hit else ''
        return {'refused': [], 'fallback': fbl, 'done': done, 'error': (f'{hit[-1]}: ' if hit else '') + err + (f'; already changed: {past}' if past else '')}
    made = {(x['schema'], x['table']) for x in items if x['kind'] == 'table' and x['rows'] and f"{x['schema']}.{x['table']}" not in fb}
    have = {(r[0], r[1]) for r in db.rows('SELECT TRIGGER_SCHEMA, TRIGGER_NAME FROM information_schema.TRIGGERS')} if made else set()
    tg = [o for o in idx.get('objects') or [] if o['type'] == 'TRIGGER' and (o['schema'], o.get('table')) in made and (o['schema'], o['name']) not in have]
    triggers_on(db, [(o['schema'], [o['name'], o['sqlMode'], o['create'], o['cs'] or 'utf8mb4']) for o in tg]); done += [f"{o['schema']}.{o['table']}: trigger {o['name']} back" for o in tg]
    diff = [f"{x['schema']}.{x['table']}" for x in items if x['create'] is not None and f"{x['schema']}.{x['table']}" not in fb and norm_create(db.create(x['schema'], x['table'], tz)) != norm_create(x['create'])]
    diff += [f"{x['schema']}.{x['table']}" for x in items if x['create'] is None and db.create(x['schema'], x['table'])]
    return {'refused': [], 'fallback': fbl, 'done': done, 'verified': not diff, 'differs': diff, 'reloaded': sorted(loads)}


# ---- objects: view / procedure / function / trigger / event definitions (the guard's own triggers left out)
OBJ = {'VIEW': ('SHOW CREATE VIEW', 1, None, 2), 'PROCEDURE': ('SHOW CREATE PROCEDURE', 2, 1, 3), 'FUNCTION': ('SHOW CREATE FUNCTION', 2, 1, 3),
       'TRIGGER': ('SHOW CREATE TRIGGER', 2, 1, 3), 'EVENT': ('SHOW CREATE EVENT', 3, 1, 4)}   # statement, CREATE, sql_mode, character_set_client columns


def objects_of(db, schemas):
    """Dump CREATE definitions for views, routines, non-guard triggers, and events across schemas."""
    s = inl(schemas); found = []
    found += [('VIEW', r[0], r[1]) for r in db.rows(f'SELECT TABLE_SCHEMA, TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA IN ({s})')]
    found += [(r[2], r[0], r[1]) for r in db.rows(f'SELECT ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_TYPE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA IN ({s})')]
    on = {(r[0], r[1]): r[2] for r in db.rows(f"SELECT TRIGGER_SCHEMA, TRIGGER_NAME, EVENT_OBJECT_TABLE FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA IN ({s}) AND TRIGGER_NAME NOT LIKE 'kit\\_cg\\_%' ORDER BY ACTION_ORDER")}
    found += [('TRIGGER', sch, n) for sch, n in on]
    found += [('EVENT', r[0], r[1]) for r in db.rows(f'SELECT EVENT_SCHEMA, EVENT_NAME FROM information_schema.EVENTS WHERE EVENT_SCHEMA IN ({s})')]
    out = []
    for typ, sch, n in found:
        st, ci, mi, si = OBJ[typ]
        r = db.rows(f'{st} {q(sch)}.{q(n)}')[0]
        out.append({'type': typ, 'schema': sch, 'name': n, 'create': r[ci], 'sqlMode': r[mi] if mi is not None else '', 'cs': r[si], 'tz': r[2] if typ == 'EVENT' else '', 'table': on.get((sch, n), '') if typ == 'TRIGGER' else ''})
    return out


def objects_cmd(a, db):
    """--dir <slice dir> --names TYPE:schema.name,..: each object dropped, then created again from the slice when it existed then"""
    idx = json.load(open(os.path.join(a.dir, 'index.json'), encoding='utf-8'))
    have = {f"{o['type']}:{o['schema']}.{o['name']}": o for o in idx.get('objects') or []}
    want = [x for x in (a.names or '').split(',') if x]
    order = ['FUNCTION', 'PROCEDURE', 'VIEW', 'TRIGGER', 'EVENT']   # what a later one may call first
    bad = [n for n in want if n.split(':', 1)[0] not in OBJ or '.' not in n.split(':', 1)[-1]]
    if bad: raise ValueError(f"not TYPE:schema.name ({', '.join(OBJ)}): {', '.join(bad)}")
    drops, creates, done = [], [], []
    for n in want:
        typ, rest = n.split(':', 1); sch, name = rest.split('.', 1)
        drops.append(f'DROP {typ} IF EXISTS {q(sch)}.{q(name)};')
    for n in sorted(want, key=lambda x: order.index(x.split(':', 1)[0])):
        o = have.get(n)
        if not o: done.append(f'{n}: dropped (created after the mark)'); continue
        sql = [f"SET SESSION sql_mode = '{o['sqlMode']}'//kit//", f"SET NAMES {o['cs'] or 'utf8mb4'}//kit//", f"USE {q(o['schema'])}//kit//"]
        if o.get('tz'): sql.append(f"SET SESSION time_zone = '{o['tz']}'//kit//")
        creates.append((n, '\n'.join(sql + [o['create'] + '//kit//'])))
    if not a.apply: return {'done': done + [f'{n}: created again from the slice' for n, _ in creates]}
    db.script('SET SESSION sql_log_bin = 0;\n' + '\n'.join(drops) + '\n')
    left, err = creates, {}
    while left:   # a view on a view: what failed goes again after the rest, until a round makes no progress
        nxt = []
        for n, sql in left:
            try: db.script('SET SESSION sql_log_bin = 0;\nDELIMITER //kit//\n' + sql + '\nDELIMITER ;\n'); done.append(f'{n}: created again from the slice')
            except RuntimeError as e: nxt.append((n, sql)); err[n] = str(e)[-160:]
        if len(nxt) == len(left): break
        left = nxt
    if left: return {'done': done, 'error': '; '.join(f'{n} still missing: {err[n]}' for n, _ in left)}
    return {'done': done}


# ---- guard: BEFORE DELETE / key-UPDATE triggers on parents of CASCADE / SET NULL foreign keys copy the child rows (the whole
#      tree) into kit_journal mirrors, so the binlog has what InnoDB cascades change without logging
def guard_paths(m, parent, op, path=(), depth=0):
    """Collect cascading FK chains (CASCADE / SET NULL) rooted at parent table for BEFORE DELETE/UPDATE triggers."""
    out = []
    for f in m['fks']:
        rule = f['del'] if op == 'd' else f['upd']
        if f['parent'] != parent or rule not in ('CASCADE', 'SET NULL'): continue
        p = path + (f,); out.append(p)
        if rule == 'CASCADE' and depth < 5: out += guard_paths(m, f['child'], op, p, depth + 1)   # param-ok: cascade depth bound
    return out


def guard_cmd(a, db, schemas):
    """Install, prune, or remove cascade-guard BEFORE triggers and kit_journal mirror tables across schemas."""
    have = {(r[0], r[1]): r[2] for r in db.rows(f"SELECT TRIGGER_SCHEMA, TRIGGER_NAME, ACTION_STATEMENT FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA IN ({inl(schemas)}) AND TRIGGER_NAME LIKE 'kit\\_cg\\_%'")}
    if a.remove:
        sql = [f'DROP TRIGGER IF EXISTS {q(s)}.{q(n)};' for s, n in sorted(have)]
        db.script('\n'.join(sql + [f'DROP DATABASE IF EXISTS {q(JOURNAL)};']) + '\n')
        return {'removed': len(sql), 'installed': 0, 'kept': 0}
    m = meta(db, schemas)
    cdef = {}
    for sch, t, n, ct, cs, co in db.rows(f'SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IFNULL(CHARACTER_SET_NAME, \'\'), IFNULL(COLLATION_NAME, \'\') FROM information_schema.COLUMNS WHERE TABLE_SCHEMA IN ({inl(schemas)}) ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION'):
        cdef.setdefault(f'{sch}.{t}', []).append(f"{q(n)} {ct}{f' CHARACTER SET {cs} COLLATE {co}' if cs else ''} NULL")
    J = q(JOURNAL)
    pre = [f'CREATE DATABASE IF NOT EXISTS {J};', f'CREATE TABLE IF NOT EXISTS {J}.cg_map (mirror varchar(64) PRIMARY KEY, sch varchar(64), tbl varchar(64), sig char(40));',
           f'CREATE TABLE IF NOT EXISTS {J}.cg_fail (id bigint AUTO_INCREMENT PRIMARY KEY, tbl varchar(200), at datetime(6) DEFAULT CURRENT_TIMESTAMP(6));']
    db.script('\n'.join(pre) + '\n')
    sigs = {r[0]: r[1] for r in db.rows(f'SELECT mirror, sig FROM {J}.cg_map')}
    mirrors, trig = [], {}
    parents = sorted({f['parent'] for f in m['fks'] if f['del'] in ('CASCADE', 'SET NULL') or f['upd'] in ('CASCADE', 'SET NULL')})
    for p in parents:
        ps, pt = p.split('.', 1)
        for op in ('d', 'u'):
            paths = guard_paths(m, p, op)
            if not paths: continue
            stmts = []
            for path in paths:
                c = path[-1]['child']; cs, ct = c.split('.', 1); mn = guard_name('mirror', cs, ct)
                body = ', '.join(cdef.get(c, []))
                sig = hashlib.sha1(body.encode()).hexdigest()
                if sigs.get(mn) != sig:
                    mirrors += [f'DROP TABLE IF EXISTS {J}.{q(mn)};', f'CREATE TABLE {J}.{q(mn)} ({body}) ENGINE=InnoDB;',
                                f"REPLACE INTO {J}.cg_map VALUES ({inl([mn])}, {inl([cs])}, {inl([ct])}, '{sig}');"]; sigs[mn] = sig
                cols = [x['name'] for x in m['cols'][c]]
                frm = f"{q(cs)}.{q(ct)} x{len(path)}"
                for k in range(len(path) - 1, 0, -1):
                    f = path[k]; ss, st = f['parent'].split('.', 1)
                    frm += f" JOIN {q(ss)}.{q(st)} x{k} ON " + ' AND '.join(f'x{k + 1}.{q(a)} = x{k}.{q(b)}' for a, b in zip(f['cc'], f['pc']))
                w = ' AND '.join(f'x1.{q(a)} = OLD.{q(b)}' for a, b in zip(path[0]['cc'], path[0]['pc']))
                ins = f"INSERT INTO {J}.{q(mn)} ({', '.join(q(x) for x in cols)}) SELECT {', '.join(f'x{len(path)}.{q(x)}' for x in cols)} FROM {frm} WHERE {w};"
                if op == 'u': ins = f"IF NOT ({' AND '.join(f'OLD.{q(b)} <=> NEW.{q(b)}' for b in path[0]['pc'])}) THEN {ins} END IF;"
                stmts.append(ins)
            text = ' '.join(stmts)
            ver = hashlib.sha1(text.encode()).hexdigest()[:16]
            on_err = f"BEGIN DECLARE CONTINUE HANDLER FOR SQLEXCEPTION BEGIN END; INSERT INTO {J}.cg_fail (tbl) VALUES ({inl([p])}); END"
            tb = f"BEGIN DECLARE kit_cg_version CHAR(16) DEFAULT '{ver}'; DECLARE CONTINUE HANDLER FOR SQLEXCEPTION {on_err}; {text} END"
            trig[(ps, guard_name(op, ps, pt))] = (f"CREATE TRIGGER {q(ps)}.{q(guard_name(op, ps, pt))} BEFORE {'DELETE' if op == 'd' else 'UPDATE'} ON {q(ps)}.{q(pt)} FOR EACH ROW {tb}", ver)
    sql, kept = [], 0
    for k, (create, ver) in sorted(trig.items()):
        if ver in (have.get(k) or ''): kept += 1; continue
        sql += [f'DROP TRIGGER IF EXISTS {q(k[0])}.{q(k[1])}//kit//', create + '//kit//']
    gone = [k for k in have if k not in trig]
    sql += [f'DROP TRIGGER IF EXISTS {q(s)}.{q(n)}//kit//' for s, n in gone]
    old = [r[0] for r in db.rows(f"SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = '{JOURNAL}' AND TABLE_NAME NOT IN ('cg_map', 'cg_fail')")]
    full = [r[0] for r in db.rows(f"SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = '{JOURNAL}' AND TABLE_ROWS > 0")] if old else []
    prune = [f'TRUNCATE TABLE {J}.{q(t)};' for t in full]   # the binlog keeps the journal rows; the tables need none
    db.script('SET SESSION lock_wait_timeout = 10;\n' + '\n'.join(mirrors + prune) + '\nDELIMITER //kit//\n' + '\n'.join(sql) + '\nDELIMITER ;\n')   # param-ok: hang bound
    return {'installed': len(trig) - kept, 'kept': kept, 'removed': len(gone), 'parents': len(parents), 'triggers': len(trig)}


# ---- moved: the mask verb now in db_mask.py, loaded on first use (no import cycle)
_MOVED = {'db_mask': ('CELL', 'EMAIL', 'FIRST', 'KINDS', 'LAST', 'Masker', 'PERSONAL', 'SQL_UNESC', 'STREETS', 'machine_salt', 'mask_cmd')}


def __getattr__(name):
    """old `db_flashback.<name>` callers of the moved names keep working (a script run: the adapters folder leads sys.path)."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(f'{__package__}.{mod}' if __package__ else mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


# ---- cli
FAILS = (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError, AttributeError)   # -> {"error"} exit 1, never a traceback


def main(argv):
    """CLI entry point for db_flashback.py commands (plan, apply, slice, structure, objects, guard, touched, mask)."""
    ap = argparse.ArgumentParser(prog='db_flashback.py', fromfile_prefix_chars='@')   # @<file>: options one per line, past the command-line limit
    ap.add_argument('cmd', choices=['plan', 'apply', 'slice', 'structure', 'objects', 'guard', 'touched', 'mask'])
    for o in ('--from', '--to', '--schemas', '--host', '--port', '--user', '--skip', '--out', '--spec', '--dir', '--tables', '--files', '--exclude', '--cut', '--slices', '--emptied', '--objects', '--names', '--schema', '--profile', '--in'): ap.add_argument(o)
    ap.add_argument('--tool', default=TOOL); ap.add_argument('--batch', type=int, default=1000)   # param-ok: CLI default, --batch overrides
    ap.add_argument('--apply', action='store_true'); ap.add_argument('--remove', action='store_true')
    ap.add_argument('--mysqlbinlog', default='mysqlbinlog'); ap.add_argument('--mysql', default='mysql'); ap.add_argument('--mysqldump', default='mysqldump')
    a = ap.parse_args(argv)
    if a.cmd != 'touched' and (not a.user and not (a.cmd == 'mask' and a.__dict__['in']) or a.cmd == 'mask' and not a.out): ap.print_usage(sys.stderr); return 2
    a.host, a.port = a.host or '127.0.0.1', a.port or '3306'
    if a.cmd in ('mask', 'touched'):
        try: print(json.dumps(touched_cmd(a)) if a.cmd == 'touched' else json.dumps(__getattr__('mask_cmd')(a), indent=1)); return 0
        except FAILS as e: print(json.dumps({'error': f'{type(e).__name__}: {e}'})); return 1
    db = Db(a)
    try:
        global FOLD
        FOLD = db.rows('SELECT @@lower_case_table_names')[0][0] == '1'
        for o in ('schemas', 'tables', 'emptied', 'exclude'): setattr(a, o, low(getattr(a, o) or '') or None)
        a.cut = ','.join(f'{low(t)}@{p}' for t, _, p in (x.rpartition('@') for x in (a.cut or '').split(',') if x)) or None
        if a.cmd in ('apply', 'structure', 'objects') and a.apply or a.cmd == 'apply': triggers_heal(db)
        if a.cmd == 'slice': res = slice_cmd(a, db)
        elif a.cmd == 'structure': res = structure_cmd(a, db)
        elif a.cmd == 'objects': res = objects_cmd(a, db)
        elif a.cmd == 'guard':
            if not a.schemas: ap.print_usage(sys.stderr); return 2
            res = guard_cmd(a, db, sorted({x.strip() for x in a.schemas.split(',') if x.strip()} - SYSTEM - {JOURNAL}))
        else:
            if not (a.__dict__['from'] and a.schemas): ap.print_usage(sys.stderr); return 2
            a.start_file = a.__dict__['from'].rsplit(':', 1)[0]
            skips = [(key(b), key(e), frozenset(low(w[0]).split('|')) if w else None) for b, e, *w in (r.strip().split('~') for r in (a.skip or '').split(',') if r.strip())]   # no schemas (older state): all
            schemas = {x.strip() for x in a.schemas.split(',') if x.strip()} - SYSTEM - {JOURNAL}
            res = flashback(a, db, schemas, key(a.__dict__['from']), key(a.to) if a.to else None, skips)
    except FAILS as e:
        print(json.dumps({'error': f'{type(e).__name__}: {e}'})); return 1
    print(json.dumps(res, indent=1))
    return 1 if res.get('refused') or res.get('error') or (a.cmd == 'apply' and not res.get('applied')) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
