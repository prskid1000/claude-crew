"""db_mask.py: db_flashback.py's mask verb: one schema (mysqldump, streamed) or a dump file -> a masked SQL file (moved from
db_flashback.py; it re-exports the names). Usage: python -X utf8 db_flashback.py mask ... (no CLI of its own).
Exit codes: none (library).
Sections: L13-272 mask"""
import hashlib, json, os, re, subprocess, tempfile
try:
    from db_flashback import q   # run by db_flashback.py: the adapters folder leads sys.path
except ImportError:
    from envy.adapters.db_flashback import q
from kitbag import kit_path   # tempfile.* lands in <runtime>/tmp (kitbag sets it); db_flashback puts kitlib/bossy on sys.path


# ---- mask: one schema from a source server (mysqldump, streamed: never stored unmasked) or a dump file -> a masked SQL file;
#      each value masked by sha256(salt, value): the same value gives the same mask in every table (joins and logins stay)
# generic name pools (masking.names { first, last, streets } replaces them: e.g. a region's own names)
FIRST = 'Alex Sam Chris Jo Robin Kim Lee Pat Max Ash Drew Jamie Morgan Casey Taylor Jordan Riley Quinn Avery Charlie'.split()
LAST = 'Doe Roe Poe Lane Park Reed Fox Gray Stone Wells Hart Snow Rivers Hill Brook Field Cole Dale Frost Lake'.split()
STREETS = 'Main Street,First Avenue,Second Avenue,Park Road,Oak Lane,Elm Street,Lake Drive,Hill Road'.split(',')
PERSONAL = [   # the built-in profile 'personal': table.column globs (lower case, first match wins) -> kind; text columns only; generic
    # column names only: an app's own ones (its key / audit columns, name columns of exact tables) go in masking.rules
    ('*.*password*', 'password'), ('*.*passwd*', 'password'), ('*.*token*', 'hash'), ('*.*secret*', 'hash'), ('*.*api_key*', 'hash'),
    ('*.*email*', 'email'), ('*.*e_mail*', 'email'), ('*.login', 'login'), ('*.username', 'login'), ('*.user_name', 'login'),
    ('*.*phone*', 'shape'), ('*.*mobile*', 'shape'), ('*.*fax*', 'shape'), ('*.tel', 'shape'), ('*.telephone*', 'shape'), ('*.ip_address', 'shape'),
    ('*.first_name', 'first'), ('*.firstname', 'first'), ('*.forename', 'first'), ('*.given_name', 'first'),
    ('*.last_name', 'last'), ('*.lastname', 'last'), ('*.surname', 'last'), ('*.family_name', 'last'),
    ('*.full_name', 'name'), ('*.fullname', 'name'), ('*.contact_name', 'name'), ('*.contact_person', 'name'), ('*.person_name', 'name'),
    ('*.*address*', 'address'), ('*.street*', 'address'),
    ('*.postcode', 'shape'), ('*.post_code', 'shape'), ('*.postal_code', 'shape'), ('*.zip', 'shape'), ('*.zipcode', 'shape'), ('*.zip_code', 'shape')]
KINDS = {'keep', 'null', 'fixed', 'password', 'hash', 'email', 'login', 'shape', 'first', 'last', 'name', 'address', 'text'}
EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}')
_PART = r'''[^\s,;:<>()\[\]{}|"']+'''
WORD = re.compile(f"{_PART}(?:'{_PART})*")   # one part of an address list; an apostrophe inside it belongs to it
CELL = re.compile(r"""(?:_binary\s+)?'(?:[^'\\]|\\.)*'|[^,()'"]+""", re.S)
SPACE = re.compile(r'\s*')
NAME = r'(?:`(?:[^`]|``)+`|\w+)'
INSERT = re.compile(rf'\s*(?:INSERT|REPLACE)\b[\w\s]*?\bINTO\s+(?:{NAME}\.)?({NAME})\s*(?:\(((?:`[^`]*`|[^`)])*)\)\s*)?VALUES\s*', re.I)
WRITES = re.compile(r'(?:^\ufeff?|;|\*/|/\*M?!\d*)\s*(?:INSERT|REPLACE|UPDATE|LOAD\s+DATA)\b(?!\s*\()', re.I)   # a line that writes rows, whatever its form
QUOTED = re.compile(r"""'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|`[^`]*`|/\*(?!M?!).*?(?:\*/|\Z)""", re.S)


def writes(x):
    """a line that writes rows: not a word inside a text, a name or a comment; a line whose quotes do not pair counts"""
    if not WRITES.search(x): return False
    y = QUOTED.sub(lambda m: ('*/' if m.group(0).endswith('*/') else "'") if m.group(0).startswith('/*') else '0', x)
    return bool(WRITES.search(y) or re.search(r"""['"`]""", y))


unname = lambda x: x[1:-1].replace('``', '`') if x.startswith('`') else x
SQL_UNESC = {'0': '\0', "'": "'", '"': '"', 'b': '\b', 'n': '\n', 'r': '\r', 't': '\t', 'Z': '\x1a', '\\': '\\'}


def machine_salt():
    """The default mask salt: random per machine, kept in <state>/localenv/mask-salt (a public default makes masks guessable)."""
    p = os.path.join(kit_path('localenv-env', create=True), 'mask-salt')
    if not os.path.exists(p):
        tmp = f'{p}.{os.getpid()}.part'
        try:
            with open(tmp, 'w', encoding='ascii') as fh:
                fh.write(os.urandom(16).hex())
            os.link(tmp, p)   # whole file or none: a crash never leaves an empty salt
        except FileExistsError:
            pass   # another first run won: keep its salt
        except OSError:   # no hard links on this volume (FAT, exFAT, some shares): exclusive create; an empty file is refused below
            try:
                with open(p, 'x', encoding='ascii') as fh:
                    fh.write(os.urandom(16).hex())
            except FileExistsError:
                pass
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass   # a leftover .part is harmless
    with open(p, encoding='ascii') as fh:
        v = fh.read().strip()
    if not v:
        raise RuntimeError(f'mask salt {p} is empty: delete it and run again')
    return v.encode()


class Masker:
    """Streaming SQL dump PII masker applying deterministic salted SHA-256 replacements per rule/column."""
    def __init__(s, prof):
        import fnmatch
        s.fn = fnmatch.fnmatchcase
        kit = prof.get('_kit') or {}   # kit.local.json masking: rules (after the profile's, before the built-in), logins, names
        rows = lambda x: list(x.items()) if isinstance(x, dict) else [tuple(r) for r in x or []]
        ext = prof.get('extends', 'personal') == 'personal'   # masking.rules extend the built-in profile only
        s.rules = [(k.lower(), v if isinstance(v, dict) else {'kind': v}) for k, v in rows(prof.get('rules')) + (rows(kit.get('rules')) if ext else [])]
        if ext: s.rules += [(k, {'kind': v}) for k, v in PERSONAL]
        s.logins = set(kit.get('logins') or ())   # login kind: service accounts kept (masking.logins, and keepValues)
        nm = kit.get('names') or {}
        s.first, s.last, s.streets = nm.get('first') or FIRST, nm.get('last') or LAST, nm.get('streets') or STREETS
        bad = [f'{k}: {r.get("kind")}' for k, r in s.rules if r.get('kind') not in KINDS]
        if bad: raise ValueError(f'unknown mask kind ({", ".join(bad)}); kinds: {", ".join(sorted(KINDS))}')
        s.salt = str(prof['salt']).encode() if prof.get('salt') else machine_salt()
        s.pw = prof.get('passwordHash')
        s.keep = set(prof.get('keepValues') or [])
        s.domains = {d.lower() for d in (prof.get('keepDomains') or ['example.com', 'example.org', 'example.net', 'example.test'])}
        s.skip = [x.lower() for x in prof.get('skipData') or []]
        s.scan = prof.get('scanEmails', True)
        s.cols, s.plan, s.count, s.emails, s.rows, s.skipped, s.schema = {}, {}, {}, 0, 0, set(), None

    def h(s, kind, v): return hashlib.sha256(s.salt + b'\0' + kind.encode() + b'\0' + v.encode('utf-8', 'surrogateescape')).digest()

    def email(s, v):
        if '@' not in v or v in s.keep: return v
        kept = v.split('@')[-1].strip().lower() in s.domains
        if (kept or v.count('@') > 1) and WORD.fullmatch(v.strip()) is None:   # a list: each address on its own, a name beside one goes
            return WORD.sub(lambda x: s.email(x.group(0)) if '@' in x.group(0) else 'x', v)
        if v.count('@') == 1 and kept: return v
        return 'u' + s.h('email', v.strip().lower()).hex()[:12] + '@example.com'

    def value(s, rule, v):
        k = rule['kind']; d = s.h(k, v)
        if k == 'keep' or v in s.keep: return v
        if k == 'null': return None
        if k == 'fixed': return str(rule.get('value', ''))
        if k == 'password':
            if not s.pw: raise ValueError('the profile masks a password column: set its passwordHash (the hash of the local test password)')
            return s.pw
        if k == 'hash': return (d.hex() * 4)[:max(len(v), 8)]
        if k == 'email': return s.email(v)
        if k == 'login': return v if v in s.logins or not v.strip() else s.email(v) if '@' in v else 'user_' + s.h('login', v.strip().lower()).hex()[:10]
        if k == 'shape':   # digits -> digits, letters -> letters (same case), the rest kept: formats and lengths stay
            out, i = [], 0
            for c in v:
                b = d[i % len(d)]; i += 1
                out.append(chr(48 + b % 10) if c.isdigit() else chr((65 if c.isupper() else 97) + b % 26) if c.isascii() and c.isalpha() else c)
            return ''.join(out)
        if k == 'first': return s.first[d[0] % len(s.first)]
        if k == 'last': return s.last[d[1] % len(s.last)]
        if k == 'name': return f'{s.first[d[0] % len(s.first)]} {s.last[d[1] % len(s.last)]}'
        if k == 'address': return f'{1 + d[2] % 199} {s.streets[d[3] % len(s.streets)]}'
        return 'masked ' + d.hex()[:8]   # text

    def table(s, t, lines):
        """a CREATE TABLE block -> the columns, the rule per text column"""
        cols = []
        for l in lines[1:]:
            m = re.match(r'\s*`((?:[^`]|``)+)`\s+(?:national\s+)?(\w+)(?:\((\d+)\))?', l, re.I)
            if m: cols.append((m.group(1).replace('``', '`'), m.group(2).lower(), int(m.group(3)) if m.group(3) else None))
        s.cols[t] = cols
        s.plan[t] = {}
        for c, typ, n in cols:
            if typ not in ('char', 'varchar', 'nchar', 'nvarchar', 'tinytext', 'text', 'mediumtext', 'longtext'): continue
            r = next((r for k, r in s.rules if s.fn(f'{t.lower()}.{c.lower()}', k)), None)
            if r and r['kind'] != 'keep': s.plan[t][c] = (r, n)

    def cell(s, raw, rule, n):
        if not raw.startswith("'"):
            if rule and raw.strip().upper() != 'NULL': raise ValueError('mask: a masked column holds a value that is no quoted text (0x..., _binary, a number)')
            if raw.startswith('_binary') and "'" in raw: i = raw.index("'"); return raw[:i] + s.cell(raw[i:], None, n)
            hx = re.search(r'\b0x([0-9A-Fa-f]+)\b', raw)
            if s.scan and hx and EMAIL.search(bytes.fromhex('0' * (len(hx.group(1)) % 2) + hx.group(1)).decode('latin-1')): raise ValueError('mask: a 0x value holds an e-mail address: give its column a rule or list its table in skipData')
            return raw
        v = re.sub(r'\\(.)', lambda x: SQL_UNESC.get(x.group(1), x.group(1)), raw[1:-1], flags=re.S)
        if rule:
            m = s.value(rule, v)
            if m is None: return 'NULL'
        elif s.scan and '@' in v:
            m = EMAIL.sub(lambda x: s.email(x.group(0)), v)
            if m != v: s.emails += 1
        else: return raw
        if n and len(m) > n: m = re.sub(r'[\s,;|<>]+[^\s,;|<>]*$', '', m[:n]) if m.count('@') > 1 else m[:n]   # no half address at the end of a list
        return "'" + m.replace('\\', '\\\\').replace("'", "\\'").replace('\n', '\\n').replace('\r', '\\r').replace('\0', '\\0').replace('\x1a', '\\Z') + "'"

    def insert(s, line):
        """one whole insert statement -> its masked text (None: skipData); what cannot be read stops the mask, no value in the message"""
        m = INSERT.match(line)
        if not m: raise ValueError(f'mask: cannot read an insert after table {next(reversed(s.cols), "(none)")}: only INSERT / REPLACE [IGNORE] INTO <table> [(columns)] VALUES')
        t = unname(m.group(1))
        if any(s.fn(t.lower(), g) for g in s.skip): s.skipped.add(t); return None
        if t not in s.cols: raise ValueError(f'mask: rows of {t}, but the dump has no CREATE TABLE of it before them: its columns are unknown')
        known = [c for c, _, _ in s.cols[t]]
        names = [unname(x) for x in re.findall(NAME, m.group(2))] if m.group(2) else known
        lost = [x for x in names if x not in known]
        if lost: raise ValueError(f'mask: rows of {t} name columns its CREATE TABLE lacks: {", ".join(lost)}')
        plan = s.plan[t]
        width = {c: n for c, _, n in s.cols[t]}   # a column without a rule is cut to its width too
        rules = [(plan.get(c, (None, None))[0], width.get(c)) for c in names]
        out, i, n = [], m.end(), len(line)
        while i < n and line[i] == '(':
            i += 1; cells = []
            while True:
                c = CELL.match(line, i)
                if not c: raise ValueError(f'mask: cannot read a row of {t} at column {len(cells) + 1}')
                k = len(cells); r, w = rules[k] if k < len(rules) else (None, None)
                cells.append(s.cell(c.group(0), r, w))
                if r: s.count[f'{t}.{names[k]}'] = s.count.get(f'{t}.{names[k]}', 0) + 1
                i = c.end()
                if line[i:i + 1] == ',': i += 1; continue
                if line[i:i + 1] == ')': i += 1; break
                raise ValueError(f'mask: cannot read a row of {t} after column {len(cells)}')
            if len(cells) != len(names): raise ValueError(f'mask: a row of {t} has {len(cells)} values for {len(names)} columns')
            out.append('(' + ','.join(cells) + ')'); s.rows += 1
            i = SPACE.match(line, i).end()
            if line[i:i + 1] == ',': i = SPACE.match(line, i + 1).end()
        if not out or line[i:].strip() != ';': raise ValueError(f'mask: cannot read the insert of {t} after row {len(out)}')
        return line[:m.end()].rstrip() + ' ' + ','.join(out) + line[i:]

    def statement(s, line, src):
        """an insert's first line + the lines up to its ';' outside a value (MariaDB writes each row on its own line)"""
        got, odd = [], False
        while line:
            got.append(line)
            rest = line
            if odd:   # a value opened on an earlier line
                end = re.match(r"[^'\\]*(?:\\.[^'\\]*)*'", line, re.S)
                rest = line[end.end():] if end else None
            odd = rest is None or "'" in QUOTED.sub('', rest)   # a quote inside a name or a comment opens nothing
            if not odd and line.rstrip().endswith(';'): break
            line = next(src, '')
        return ''.join(got)

    def run(s, src, dst):
        """src: dump lines (str); dst: a writable text file. -> True once the dump's end line was seen"""
        block, done, body, src = None, False, '', iter(src)
        for line in src:
            if body:   # between DELIMITER lines: the lines of a CREATE (routine, trigger, event) are code, never dump data
                if line.rstrip('\r\n') == 'DELIMITER ;': body = ''
                else:
                    if body == 'open' and re.match(r'\s*(?:/\*M?!\d*\s*)?CREATE\b', line, re.I): body = 'code'
                    elif body == 'open' and writes(line): raise ValueError('mask: cannot read an insert between DELIMITER lines, outside a routine')
                    if body == 'code' and re.search(r';;\s*(?:(?:--|#).*|/\*.*\*/)?$', line.rstrip()): body = 'open'
            elif re.fullmatch(r'DELIMITER ;;+', line.rstrip('\r\n')): body = 'open'
            elif block is not None:
                block.append(line)
                if writes(line): raise ValueError(f'mask: rows inside the CREATE TABLE of {block[0]}')
                if line.startswith(')'): s.table(block[0], block); block = None
            elif line.startswith('CREATE TABLE `'):
                t = re.match(r'CREATE TABLE `((?:[^`]|``)+)`', line).group(1).replace('``', '`'); block = [t]
                if not line.rstrip().endswith('('): raise ValueError(f'mask: the CREATE TABLE of {t} is not one column per line')
            elif writes(line):
                line = s.insert(s.statement(line, src))
                if line is not None: dst.write(line)
                continue
            elif line.startswith('-- Dump completed'): done = True
            line = re.sub(r'DEFINER=`(?:[^`]|``)*`@`(?:[^`]|``)*`', '', line)   # the source's users do not exist here
            if s.schema: line = line.replace(q(s.schema) + '.', '')   # view / routine bodies name the source schema: the copy loads under another name
            dst.write(line)
        return done


def mask_cmd(a):
    """Run Masker on --in dump or streamed mysqldump from --schema and write sanitized SQL atomically to --out."""
    prof = json.load(open(a.profile, encoding='utf-8')) if a.profile else {}
    mk = Masker(prof); mk.schema = a.schema
    part = f'{a.out}.{os.getpid()}.part'   # one per run: two lanes dumping the same key never interleave
    try:
        with open(part, 'w', encoding='utf-8', errors='surrogateescape', newline='') as dst:
            if a.__dict__['in']:
                with open(a.__dict__['in'], encoding='utf-8', errors='surrogateescape', newline='') as src: done = mk.run(src, dst)
            else:
                if not a.schema: raise ValueError('mask needs --schema (or --in <dump>)')
                env = dict(os.environ, MYSQL_PWD=os.environ.get('KIT_SRC_PWD', ''))   # the source's password, never an argument
                cmd = [a.mysqldump, '-h', a.host, '-P', str(a.port), '-u', a.user, '--single-transaction', '--skip-lock-tables', '--no-tablespaces',
                       '--routines', '--triggers', '--events', '--hex-blob', '--skip-dump-date', '--set-gtid-purged=OFF', '--default-character-set=utf8mb4', a.schema]
                with tempfile.TemporaryFile() as err:
                    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, env=env)
                    try:
                        import io
                        done = mk.run(io.TextIOWrapper(p.stdout, encoding='utf-8', errors='surrogateescape', newline=''), dst)
                        if p.wait(timeout=7200): err.seek(0); raise RuntimeError(f'mysqldump {a.schema}: exit {p.returncode}: {err.read().decode(errors="replace").strip()[-300:]}')   # param-ok: hang bound
                    finally:
                        if p.poll() is None: p.kill(); p.wait()
        if not done: raise RuntimeError('the dump ended without its "-- Dump completed" line: not read whole, nothing kept')
        os.replace(part, a.out)
    finally:
        if os.path.exists(part): os.remove(part)
    return {'file': os.path.abspath(a.out), 'bytes': os.path.getsize(a.out), 'tables': len(mk.cols), 'rows': mk.rows, 'masked': mk.count,
            'emailsInText': mk.emails, 'skippedData': sorted(mk.skipped)}
