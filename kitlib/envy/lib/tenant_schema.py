"""envy schema tenant model: schema-per-tenant lifecycle and registry management (mysql / mariadb), plus tenant import.
Line-producing verbs (tenant_drop, clear_tenant_orphans, tenant_import) are generators yielding lines as they execute.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L18-48 small helpers · L51-388 tenants · L391-830 tenant import"""
import collections, contextlib, copy, hashlib, json, os, re, subprocess, time
import os.path as osp

from _kit import config as kc, leases, log, params, paths, proc, jsonio
from _kit.config import to_list as _list
from _kit.fmt import first_line, num_text
from envy.lib import config, state, code, db, procs, daemon, cleanup, verbs, shared_builds, db_engines, db_presets, lane_standard, \
    tenant_models, tenant_schema, kitlib

_FK_SQL = ('SELECT TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME, CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE '
           'WHERE TABLE_SCHEMA = {a} AND REFERENCED_TABLE_SCHEMA = {a} AND REFERENCED_TABLE_NAME IS NOT NULL')


# ---- small helpers: case-insensitive key lookup and list normalization
def _lc(v):
    return str(v).lower()


def _ieq(a, b):
    return _lc(a) == _lc(b)


def _g(o, k):
    return o.get(k) if isinstance(o, dict) else getattr(o, k, None)


def _sql(e, q, sec=None):
    return list(db_presets.db_sql(e, q) if sec is None else db_presets.db_sql(e, q, sec))


def _q(v):
    return db_engines.sql_q(v)


def _id(v):
    return db_engines.sql_id(v)


def _shell_tail(n):
    return ' | '.join([str(x) for x in (getattr(db, 'SHELL_OUT', None) or [])][-n:])


def _no_port():
    return {'port': ''}


# ---- tenants: local tenants nobody keeps dropped (envs.<env>.tenants; mysql / mariadb)
def tenant_cfg(e):
    """TenantCfg: tenants with registry { schema, table, key, name, idColumns, nameColumns } flattened on top (flat keys: the older shape)."""
    t = config.get_env_cfg(e).get('tenants') or {}
    r = t.get('registry') or t
    if not db_presets.test_db_marks(e) or not r.get('schema') or not r.get('table'):
        raise RuntimeError(f'[{e}] tenant needs db.engine mysql / mariadb and envs.{e}.tenants.registry {{ schema, table, key, name }} (envy SKILL.md)')
    miss = [k for k in ('key', 'name') if not jsonio.member(r, k)]
    if miss:
        raise RuntimeError(f"[{e}] tenants.registry needs {', '.join(miss)}: the registry's id and name columns (no defaults)")
    o = copy.deepcopy(t)
    for k in ('schema', 'table', 'key', 'name'):
        v = jsonio.member(r, k)
        o[k] = '' if v is None else str(v)
    for k in ('idColumns', 'nameColumns'):
        o[k] = [str(x) for x in _list(jsonio.member(r, k)) if x]
    return o


def sql_in(col, vals):
    vals = _list(vals)
    if not vals:
        return '1 = 0'
    return f"{_id(col)} IN ({', '.join(_q(str(x)) for x in dict.fromkeys(str(v) for v in vals))})"


def get_tenant_rows(e):
    """Return {id: name} mapping from the tenant registry table."""
    t = tenant_cfg(e)
    return [{'id': r[0], 'name': r[1]} for r in _sql(e, f"SELECT {_id(t['key'])}, {_id(t['name'])} FROM {_id(t['schema'])}.{_id(t['table'])}")]


def get_tenant_keep(e, names):
    """Collect protected tenant names ({lower: reason}) from tenants.keep and tenants.keepFrom files."""
    t = tenant_cfg(e)
    why = {}
    for n in [x for x in _list(t.get('keep')) if x]:
        why[_lc(n)] = 'tenants.keep'
    cf = kc.conf()
    builtin = {'builtin:kit-config': lambda: cf.config_file, 'builtin:targets': lambda: osp.join(cf.kit, 'skills/pokey/targets.local.json'),
               'builtin:seed': lambda: db.seed_file(e)}
    read = 0
    for src in [x for x in _list(t.get('keepFrom')) if x]:
        bi = isinstance(src, str) and _lc(src).startswith('builtin:')
        if bi and _lc(src) not in builtin:
            raise RuntimeError(f"[{e}] tenants.keepFrom {src} : no such builtin ({', '.join(sorted(builtin))})")
        if bi:
            f = builtin[_lc(src)]()
        else:
            f = config.expand_placeholders(str(src if isinstance(src, str) else (src.get('file') or '')), e, _no_port(), cf.workspace, '')
        if not f or not osp.exists(f):
            if not bi:
                raise RuntimeError(f'[{e}] tenants.keepFrom {f} does not exist: fix the path (a keep source must be readable)')
            continue
        read += 1
        with open(f, encoding='utf-8-sig', errors='replace') as fh:
            text = fh.read()
        if not isinstance(src, str) and src.get('keys'):
            j = json.loads(text)
            text = '\n'.join(json.dumps(v, indent=2, ensure_ascii=False) for k, v in (j or {}).items() if re.search(str(src['keys']), k, re.I))
        for n in names or []:
            if not why.get(_lc(n)) and re.search(rf'(?i)(?<![\w-]){re.escape(str(n))}(?![\w-])', text):
                why[_lc(n)] = f'named in {osp.basename(f)}'
    if not read and not [x for x in _list(t.get('keep')) if x]:
        raise RuntimeError(f'[{e}] tenant: no keep source (tenants.keep empty, no keepFrom file readable): refused, nothing would be kept')
    return why


def _fk_rows(e, adm, sec=None):
    return _sql(e, _FK_SQL.format(a=_q(adm)), sec)


def _multi(fks):
    # a composite FK: a one-column match would over-delete
    c = collections.Counter(f'{_lc(r[0])}|{_lc(r[4])}' for r in fks)
    return {k for k, v in c.items() if v > 1}


def get_tenant_plan(e, name, others, no_users=False):
    """Build deletion plan [{table, where, rows}] for one tenant (parents first plus schema), keeping users owned by others."""
    t = tenant_cfg(e)
    adm, key, nm = str(t['schema']), t['key'], t['name']
    q = lambda s: _sql(e, s, 600)   # param-ok: hang bound
    fks = q(_FK_SQL.format(a=_q(adm)))
    multi = _multi(fks)
    ids = [r[0] for r in q(f"SELECT {_id(key)} FROM {_id(adm)}.{_id(t['table'])} WHERE {_id(nm)} = {_q(name)}")]
    steps, seen, todo = [], set(), collections.deque()

    def push(tb, where):
        k = f'{_lc(tb)}|{_lc(where)}'
        if k not in seen and where != '1 = 0':
            seen.add(k)
            todo.append({'table': tb, 'where': where})
    if ids:
        push(t['table'], sql_in(key, ids))
    cols = {}
    for r in q(f'SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = {_q(adm)}'):
        cols.setdefault(_lc(r[0]), []).append(r[1])
    idc, nmc = t['idColumns'], t['nameColumns']
    for tb in [x for x in _list(t.get('tables')) if x and not _ieq(x, t['table'])]:
        # an id column whose FK points at another table holds that table's ids, not registry ids: the FK walk reaches it
        other = [r[1] for r in fks if _ieq(r[0], tb) and not _ieq(r[2], t['table'])]
        tc = cols.get(_lc(tb)) or []
        w = [x for x in [sql_in(c, ids) for c in tc if kitlib.ci_in(c, idc) and not kitlib.ci_in(c, other)] + [sql_in(c, [name]) for c in tc if kitlib.ci_in(c, nmc)]
             if x != '1 = 0']
        if w:
            push(tb, ' OR '.join(w))
        elif not tc:
            steps.append({'table': tb, 'missing': True})
    u = t.get('users') or {}
    if u and u.get('table') and not no_users:   # admin users of this tenant's own user table that no staying tenant schema has
        uk = str(u['key']) if u.get('key') else 'login'
        tt = str(u['tenantTable']) if u.get('tenantTable') else str(u['table'])
        tk = str(u['tenantKey']) if u.get('tenantKey') else uk

        def has(sc):
            try:
                return [r[0] for r in q(f'SELECT DISTINCT {_id(tk)} FROM {_id(sc)}.{_id(tt)}')]
            except Exception as ex:
                if re.search(r'\b(1146|1049)\b', str(ex)):   # no such table / no such schema
                    return []
                raise RuntimeError(f'[{e}] tenant: the users of {sc} are unreadable ({first_line(ex)}): refused, a kept user could go')
        mine = has(name)
        kept = {_lc(x) for o in (others or []) for x in has(o)}
        push(u['table'], sql_in(uk, [x for x in mine if _lc(x) not in kept]))
    i = 0
    while todo and i < 500:   # param-ok: walk bound
        n = todo.popleft()
        steps.append(n)
        for fk in [r for r in fks if _ieq(r[2], n['table'])]:
            if f'{_lc(fk[0])}|{_lc(fk[4])}' in multi:
                raise RuntimeError(f"[{e}] tenant: {fk[0]} references {n['table']} by the composite key {fk[4]}: not supported, drop by hand")
            vals = [r[0] for r in q(f"SELECT DISTINCT {_id(fk[3])} FROM {_id(adm)}.{_id(n['table'])} WHERE {n['where']}") if _lc(r[0]) != 'null']
            push(fk[0], sql_in(fk[1], vals))
        i += 1
    if todo:   # a partial plan deletes with FK checks off: refuse it
        raise RuntimeError(f'[{e}] tenant {name}: the FK walk passed {i} steps with {len(todo)} left: refused, drop by hand')
    for s in [s for s in steps if not s.get('missing')]:
        s['rows'] = kitlib.count(q(f"SELECT COUNT(*) FROM {_id(adm)}.{_id(s['table'])} WHERE {s['where']}"))
    mb = q(f'SELECT ROUND(IFNULL(SUM(DATA_LENGTH + INDEX_LENGTH), 0) / 1048576, 1), COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = {_q(name)}')[0]
    schema = bool(q(f'SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = {_q(name)}'))
    return {'name': name, 'ids': ids, 'steps': steps, 'schema': schema, 'mb': float(mb[0]), 'tables': int(mb[1])}


def get_tenant_foreign(e, steps, all_):
    """Find remaining table rows whose FKs into deleted tables still point to preserved rows -> 'table n (why)'."""
    adm = str(tenant_cfg(e)['schema'])
    planned = [s for s in _list(all_) if not s.get('missing')]
    fks = _fk_rows(e, adm, 600)
    multi = _multi(fks)
    out = []
    for s in [s for s in _list(steps) if not s.get('missing') and s.get('rows')]:
        nn, inn, why = [], [], []
        for fk in [r for r in fks if _ieq(r[0], s['table']) and f'{_lc(r[0])}|{_lc(r[4])}' not in multi]:
            pw = [f"({p['where']})" for p in planned if _ieq(p['table'], fk[2])]
            if not pw:
                continue
            c = _id(fk[1])
            nn.append(f'{c} IS NOT NULL')
            why.append(f'{fk[1]} -> {fk[2]}')
            inn.append(f"COALESCE({c} IN (SELECT {_id(fk[3])} FROM {_id(adm)}.{_id(fk[2])} WHERE ({' OR '.join(pw)}) AND {_id(fk[3])} IS NOT NULL), 0)")
        if not inn:
            continue   # one FK to a planned row is enough (a link row of this tenant and a shared user stays deletable)
        nf = kitlib.count(_sql(e, f"SELECT COUNT(*) FROM {_id(adm)}.{_id(s['table'])} WHERE ({s['where']}) AND ({' OR '.join(nn)}) AND NOT ({' OR '.join(inn)})", 600))
        if nf:
            out.append(f"{s['table']} {nf} ({', '.join(why)}: a row that stays)")
    return out


def get_tenant_list(e):
    """List all tenants (from registry and discovered schemas) with keep reasons and storage sizes."""
    tenant_cfg(e)
    rows = get_tenant_rows(e)
    mine = [r['name'] for r in rows]
    taken = []
    for n in config.env_names():   # every env's own schemas and admin schema
        dbc = config.get_env_cfg(n).get('db') or {}
        taken.append(str(dbc.get('name') or ''))
        taken += [x for x in _list(dbc.get('schemas')) if x]
        c = config.get_env_cfg(n).get('tenants') or {}
        if c.get('registry'):
            c = c['registry']
        if c.get('schema'):
            taken.append(str(c['schema']))
            if n != e and db_engines.db_conn(n)['port'] == db_engines.db_conn(e)['port']:   # another server holds none of these schemas
                try:
                    taken += [r['name'] for r in get_tenant_rows(n)]
                except Exception:
                    pass
    orph = [r[0] for r in _sql(e, 'SELECT SCHEMA_NAME FROM information_schema.SCHEMATA')
            if not kitlib.ci_in(r[0], db_engines.SYSTEM_SCHEMAS) and not kitlib.ci_in(r[0], mine) and not kitlib.ci_in(r[0], taken) and not _lc(r[0]).startswith('kit_')]
    keep = get_tenant_keep(e, mine + orph)
    size = {}
    for r in _sql(e, 'SELECT TABLE_SCHEMA, ROUND(IFNULL(SUM(DATA_LENGTH + INDEX_LENGTH), 0) / 1048576, 1) FROM information_schema.TABLES GROUP BY TABLE_SCHEMA'):
        size[_lc(r[0])] = float(r[1])
    return ([{'name': x, 'registry': True, 'keep': keep.get(_lc(x)), 'mb': float(size.get(_lc(x)) or 0)} for x in mine]
            + [{'name': x, 'registry': False, 'keep': keep.get(_lc(x)), 'mb': float(size.get(_lc(x)) or 0)} for x in orph])


def _busy_why(st):
    return ', '.join(list(st['leases']) + list(st['holds']) + ([f"train {st['train'].get('id')}"] if st.get('train') else []))


_CLAIMED = {}   # env -> this process's claim: an import inside its verb's claim takes no second one


@contextlib.contextmanager
def _claim_env(e, what, tenants, dry_run=False):
    """Hold env e for one tenant import or drop, from its first check to its end: no train starts, a second import or drop is refused.
    Yields the check to repeat before the write: a lease or hold may have come since."""
    k = _CLAIMED.get(e) or f"{what} {', '.join(tenants)}"

    def free(x, own=k):
        if x.get('train') or x['leases'] or [h for h in x['holds'] if h != own]:
            raise RuntimeError(f'[{e}] {what} refused: the env is in use ({_busy_why(x)}): run it with no lease, hold or train')
        if own and own not in x['holds']:
            raise RuntimeError(f'[{e}] {what} stopped: its claim on the env is gone: run it again')

    def take(x):
        state.prune(x, e)
        free(x, None)
        x['holds'][k] = {'services': [s for s in [(db.db_svc(e) or {}).get('name')] if s], 'tenant': list(tenants), **leases.new_lease(state.AGENT, pid=os.getpid())}
    if dry_run:
        yield lambda: None
        return
    if e in _CLAIMED:
        yield lambda: free(state.read_state(e))
        return
    state.update_state(e, take)
    _CLAIMED[e] = k
    try:
        yield lambda: free(state.read_state(e))
    finally:
        _CLAIMED.pop(e, None)
        state.update_state(e, lambda x: x['holds'].pop(k, None))


def _delete_sql(adm, dels):
    return '; '.join(['SET FOREIGN_KEY_CHECKS = 0', 'START TRANSACTION'] + [f"DELETE FROM {_id(adm)}.{_id(d['table'])} WHERE {d['where']}" for d in reversed(dels)]
                     + ['COMMIT', 'SET FOREIGN_KEY_CHECKS = 1'])


def tenant_drop(e, names, dry_run=False):
    """Generator dropping named tenants (refused for kept tenants or active lease/hold/train) in one transaction per tenant,
    dropping the schema after commit, then recounting and running tenants.verify."""
    with _claim_env(e, 'tenant drop', _list(names), dry_run) as busy:
        yield from _drop_tenants(e, names, busy, dry_run)


def _drop_tenants(e, names, busy, dry_run):
    """tenant_drop's work inside its claim: the list, every plan, the mark, then one tenant after the other."""
    t = tenant_cfg(e)
    lst = get_tenant_list(e)
    bad, canon = [], []
    for n in _list(names):
        x = next((r for r in lst if _ieq(r['name'], n)), None)
        if not x:
            bad.append(f'{n} : no such tenant (registry row or schema)')
        elif x.get('keep'):
            bad.append(f"{n} : kept ({x['keep']})")
        else:
            canon.append(x['name'])
    if bad:
        raise RuntimeError(f"[{e}] tenant drop refused: {'; '.join(bad)}")
    names = list(dict.fromkeys(canon))   # the listed name: a case-sensitive server drops only that spelling
    adm = str(t['schema'])
    stay = [r['name'] for r in lst if not kitlib.ci_in(r['name'], names)]
    plans = {n: get_tenant_plan(e, n, stay) for n in names}   # every plan before any delete: one blocked tenant stops them all
    all_ = [s for n in names for s in plans[n]['steps']]
    for n in names:   # rows of tenants dropped together are not foreign
        plans[n]['foreign'] = get_tenant_foreign(e, plans[n]['steps'], all_)
    for n in names:
        p = plans[n]
        dl = [s for s in p['steps'] if not s.get('missing')]
        miss = [s['table'] for s in p['steps'] if s.get('missing')]
        yield (f"[{e}] tenant {n} : schema {f'{num_text(p['mb'])} MB in {p['tables']} table(s)' if p['schema'] else 'gone'}; admin rows: "
               f"{', '.join(f'{s['table']} {s['rows']}' for s in dl) if dl else 'none'}"
               f"{f'; not in {adm} : ' + ', '.join(miss) if miss else ''}"
               f"{'; BLOCKED, rows of staying tenants: ' + ', '.join(p['foreign']) if p['foreign'] else ''}")
    blk = [n for n in names if plans[n]['foreign']]
    if blk:
        raise RuntimeError(f"[{e}] tenant drop refused, nothing deleted: the plan of {', '.join(blk)} reaches rows pointing at rows that stay "
                           '(a tenants.idColumns column holding another table\'s ids?): fix tenants.tables / idColumns or drop by hand')
    if dry_run:
        return
    busy()   # the plans can take minutes: a lease may have started since
    try:
        mk = db.new_mark(e, db.once_mark(f"before-tenant-drop-{'-'.join(names)}"), 'owner', None)
    except Exception as ex:
        raise RuntimeError(f'[{e}] tenant drop refused, nothing deleted: no mark to go back to ({first_line(ex)})') from ex
    if mk:
        yield f'[{e}] mark {mk}: envy.py restore -Env {e} -Mark {mk} brings the admin rows back, not a dropped schema (tenant -From imports it again)'
    for n in names:
        p = plans[n]
        dl = [s for s in p['steps'] if not s.get('missing')]
        _sql(e, _delete_sql(adm, dl), 1800)   # one transaction: an error rolls it all back (the client exits before COMMIT)
        if p['schema']:
            _sql(e, f'DROP DATABASE IF EXISTS {_id(n)}', 1800)
        left = [s['table'] for s in dl if kitlib.count(_sql(e, f"SELECT COUNT(*) FROM {_id(adm)}.{_id(s['table'])} WHERE {s['where']}"))]
        gone = not _sql(e, f'SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = {_q(n)}')
        config.event(e, 'tenant-drop', {'tenant': n, 'mb': p['mb'], 'rows': [f"{s['table']}={s['rows']}" for s in dl], 'left': left, 'schemaGone': gone})
        if left or not gone:
            raise RuntimeError(f"[{e}] tenant {n} : references left in {', '.join(left)}{'' if gone else '; the schema is still there'}")
        yield f"[{e}] tenant {n} dropped: {sum(s['rows'] for s in dl)} admin row(s), {num_text(p['mb'])} MB; 0 references left"
    sf = db.test_smoke(e)
    if sf:
        raise RuntimeError(f'[{e}] tenant drop: smoke check failed after it: {sf}')
    okv, bad = [], []
    for k in [r['name'] for r in lst if t.get('verify') and r.get('keep') and r.get('registry')]:
        rc = db.run_shell(config.expand_placeholders(str(t['verify']), e, _no_port(), kc.conf().workspace, '').replace('{tenant}', k),
                             config.log_file(e, 'tenant'), config.env_vars(e, {}), 120)
        if rc:
            bad.append(f'{k} ({db.get_shell_why(rc)}: {_shell_tail(1)})')
        else:
            okv.append(f'[{e}] kept tenant {k} : verify ok')
    yield from okv
    if bad:
        raise RuntimeError(f"[{e}] tenant drop done, but kept tenant(s) fail tenants.verify: {'; '.join(bad)}")


def clear_tenant_orphans(e, dry_run=False, no_mark=False):
    """Generator purging admin rows in tenants.links whose referenced tenant schema still exists but lacks the target row."""
    t = tenant_cfg(e)
    adm = str(t['schema'])
    have = [str(r[0]) for r in _sql(e, 'SELECT SCHEMA_NAME FROM information_schema.SCHEMATA')]
    plan = []
    for l in [x for x in _list(t.get('links')) if x]:
        tt, _, tc = str(l.get('target') or '').partition('.')
        if not (l.get('table') and l.get('tenant') and l.get('column') and tt and tc):
            raise RuntimeError(f'[{e}] tenants.links needs {{ table, tenant, column, target: <table>.<column> }}')
        for tn in [str(r[0]) for r in _sql(e, f"SELECT DISTINCT {_id(l['tenant'])} FROM {_id(adm)}.{_id(l['table'])}") if kitlib.ci_in(r[0], have)]:
            w = (f"{_id(l['tenant'])} = {_q(tn)} AND NOT EXISTS (SELECT 1 FROM {_id(tn)}.{_id(tt)} x WHERE x.{_id(tc)} = "
                 f"{_id(adm)}.{_id(l['table'])}.{_id(l['column'])})")
            n = kitlib.count(_sql(e, f"SELECT COUNT(*) FROM {_id(adm)}.{_id(l['table'])} WHERE {w}"))
            if n:
                plan.append({'line': f"{l['table']} {n} row(s) of {tn} point at no {tn} row", 'target': f"{_id(adm)}.{_id(l['table'])}", 'where': w,
                             'event': {'table': str(l['table']), 'tenant': tn, 'rows': n}})
    yield from tenant_models.apply_orphan_plan(e, plan, dry_run, no_mark, _sql)


# ---- tenant import: one tenant schema from a read-only, non-production source (tenants.import.sources), masked by a profile
def get_import_cfg(e):
    """Return tenants.import config dict for env e, raising if incomplete."""
    t = tenant_cfg(e)
    ic = t.get('import')
    if not ic or not ic.get('sources'):
        raise RuntimeError(f'[{e}] tenant import needs envs.{e}.tenants.import {{ sources, template, profiles, register }} (envy SKILL.md)')
    return ic


def get_import_prod_re(ic):
    return str(ic['prodPattern']) if (ic or {}).get('prodPattern') else '(?i)(^|[^a-z])(prod|production|live)([^a-z]|$)'


def _match(pat, s):
    return bool(re.search(pat, str(s), re.I))   # former-shell -match: case-insensitive


def _run_raw_cmd(cmdline, timeout):
    """Execute cmdline raw through cmd.exe /d /s /c (Windows) or /bin/sh -c without extra argv quoting."""
    if os.name == 'nt':
        try:
            r = subprocess.run(f'cmd.exe /d /s /c "{cmdline}"', capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)
            return proc.ExeResult(r.returncode, (r.stdout or '').rstrip('\r\n'), (r.stderr or '').rstrip('\r\n'))
        except subprocess.TimeoutExpired:
            return proc.ExeResult(-1, '', f'cmd.exe timed out after {timeout} s', True)
        except OSError as ex:
            return proc.ExeResult(127, '', f'cmd.exe: {ex}')
    return proc.run_exe('/bin/sh', ['-c', cmdline], timeout)


def get_import_source(e, frm):
    """Resolve non-production source DB credentials from tenants.import.sources (via creds command or host/port/user+passwordEnv)."""
    ic = get_import_cfg(e)
    s = jsonio.member(ic['sources'], frm)
    pp = get_import_prod_re(ic)
    if not s:
        raise RuntimeError(f"[{e}] no import source '{frm}' (tenants.import.sources: {', '.join(ic['sources'] or {})})")
    if s.get('prod') or _match(pp, frm):
        raise RuntimeError(f"[{e}] tenant import refused: source '{frm}' is production (prod: true or the name matches prodPattern); only test / staging copies are imported")
    c = {'host': str(s.get('host') or ''), 'port': str(s.get('port') or ''), 'user': str(s.get('user') or ''), 'password': '', 'cfg': s}
    if s.get('creds'):
        r = _run_raw_cmd(str(s['creds']), 120)   # param-ok: hang bound
        if r.code:
            raise RuntimeError(f"[{e}] import source '{frm}': its creds command failed (exit {r.code})")   # its output may hold the secret: never shown
        try:
            j = json.loads(r.out)
        except ValueError:
            j = None
        if not isinstance(j, dict) or not j.get('password'):
            raise RuntimeError(f"[{e}] import source '{frm}': its creds command printed no JSON object with host, user, password")
        c['host'] = c['host'] or str(j.get('host') or '')
        c['port'] = c['port'] or str(j.get('port') or '')
        c['user'] = c['user'] or str(j.get('user') or j.get('username') or '')
        c['password'] = str(j['password'])
    elif s.get('passwordEnv'):
        c['password'] = str(jsonio.member(config.env_vars(e, {}), str(s['passwordEnv'])) or '')
    if not c['port']:
        c['port'] = str(_g(db_presets.get_db_engine(e) or {}, 'defaultPort') or '')
    if not c['host'] or not c['user']:
        raise RuntimeError(f"[{e}] import source '{frm}': no host / user (set them, or a creds command that prints them)")
    if _match(pp, c['host']):
        raise RuntimeError(f"[{e}] tenant import refused: source '{frm}' host is production (matches prodPattern)")
    return c


def src_sql(c, e, sql):
    """Run read-only SQL against import source and return parsed rows (verified via end marker)."""
    r, lines = db_engines.mysql_lines(_g(db_engines.db_conn(e), 'mysql'), ['-h', c['host'], '-P', c['port'], '-u', c['user'], '--default-character-set=utf8mb4'],
                                      sql, 300, {'MYSQL_PWD': c['password']})   # param-ok: hang bound
    if r.code:
        raise RuntimeError(f"source mysql: {log.mask(str(r.err or '').split(chr(10))[-1])}")
    if lines is None:
        raise RuntimeError(f'source mysql: exit 0 without the end marker: {sql[:80]}')
    return [x.split('\t') for x in lines]


def get_tenant_clone_sql(e, tpl, as_, set_):
    """Build transactional clone SQL copying registry rows for imported tenant as_ from template tpl, updating FK/idColumns references
    to new auto-increment ids and applying set_ overrides."""
    t = tenant_cfg(e)
    ic = get_import_cfg(e)
    adm, nm = str(t['schema']), t['name']
    idc, nmc = t['idColumns'], t['nameColumns']
    skip = _list(ic.get('skipTables'))
    steps = sorted([s for s in get_tenant_plan(e, tpl, [], no_users=True)['steps'] if not s.get('missing') and not kitlib.ci_in(s['table'], skip) and s.get('rows')],
                   key=lambda s: not _ieq(s['table'], t['table']))   # the tenant row first: a child's unique tenant FK gets the new id at insert
    fr = get_tenant_foreign(e, steps, steps)
    if fr:   # never copy another tenant's rows
        raise RuntimeError(f"[{e}] tenant import refused: the template {tpl}'s plan reaches rows of other tenants ({', '.join(fr)}): an id clash in "
                           'tenants.tables / idColumns; fix them or skipTables')
    fks = _sql(e, f'SELECT TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = {_q(adm)} '
                  f'AND REFERENCED_TABLE_SCHEMA = {_q(adm)} AND REFERENCED_TABLE_NAME IS NOT NULL')
    rows, mp, sql = [], set(), ['SET FOREIGN_KEY_CHECKS = 0', 'START TRANSACTION']
    for s in steps:
        cols = _sql(e, f"SELECT COLUMN_NAME, EXTRA, COLUMN_KEY, DATA_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = {_q(adm)} AND TABLE_NAME = {_q(s['table'])} ORDER BY ORDINAL_POSITION")
        pk = [c for c in cols if _ieq(c[2], 'PRI')]
        ai = [c for c in pk if _match('auto_increment', c[1])]
        if len(pk) != 1 or len(ai) != 1:
            raise RuntimeError(f"[{e}] tenant import: {adm}.{s['table']} has no single auto-increment primary key: its rows cannot be cloned (add it to tenants.import.skipTables)")
        pc = str(pk[0][0])
        plain = [str(c[0]) for c in cols if not _ieq(c[0], pc) and not _match('GENERATED', c[1])]
        txt = [str(c[0]) for c in cols if _match('char|text', c[3])]   # a text value equal to the template's name names the new tenant
        old = [r[0] for r in _sql(e, f"SELECT {_id(pc)} FROM {_id(adm)}.{_id(s['table'])} WHERE {s['where']}")]
        if len(rows) + len(old) > 200:   # param-ok: clone guard, its message names the fix
            raise RuntimeError(f"[{e}] tenant import: the template {tpl} has over 200 registry rows to clone ({s['table']}): add log / history tables to tenants.import.skipTables")
        refs = [[f[1], f[2]] for f in fks if _ieq(f[0], s['table'])]   # FK and idColumns values follow the cloned rows they point at
        refs += [[p, str(t['table'])] for p in plain if kitlib.ci_in(p, idc) and not kitlib.ci_in(p, [r[0] for r in refs])]
        for o in old:
            mk = f"{_lc(s['table'])}|{_lc(o)}"
            if mk in mp:   # a table reached twice (an FK and tenants.tables): each row once
                continue
            v = f'@kit_k{len(rows)}'
            mp.add(mk)
            seen = {}
            sel = []
            for pcol in plain:
                ref = next((rf for rf in refs if _ieq(rf[0], pcol)), None)
                to = [r for r in rows if _ieq(r['table'], ref[1])] if ref else []
                if kitlib.ci_in(pcol, nmc) or (_ieq(s['table'], t['table']) and _ieq(pcol, nm)):
                    sel.append(_q(as_))
                elif to:   # at insert: a unique key on it never sees the template's id
                    seen[_lc(pcol)] = len(to)
                    sel.append(f"CASE {_id(pcol)} {' '.join(f'WHEN {_q(x['old'])} THEN {x['var']}' for x in to)} ELSE {_id(pcol)} END")
                elif kitlib.ci_in(pcol, txt):
                    sel.append(f'IF({_id(pcol)} = {_q(tpl)}, {_q(as_)}, {_id(pcol)})')
                else:
                    sel.append(_id(pcol))
            sql.append(f"INSERT INTO {_id(adm)}.{_id(s['table'])} ({', '.join(_id(p) for p in plain)}) SELECT {', '.join(sel)} FROM {_id(adm)}.{_id(s['table'])} WHERE {_id(pc)} = {_q(o)}")
            sql.append(f'SET {v} = LAST_INSERT_ID()')
            rows.append({'table': s['table'], 'pk': pc, 'old': o, 'var': v, 'cols': plain, 'refs': refs, 'seen': seen})
    if not any(_ieq(r['table'], t['table']) for r in rows):
        raise RuntimeError(f"[{e}] tenant import: template {tpl} has no {adm}.{t['table']} row")
    for r in rows:   # references to rows cloned after this one (a cycle): an update; rows known at insert are mapped already, never twice
        for ref in r['refs']:
            to = [x for x in rows if _ieq(x['table'], ref[1])][int(r['seen'].get(_lc(ref[0])) or 0):]
            if not to:
                continue
            sql.append(f"UPDATE {_id(adm)}.{_id(r['table'])} SET {_id(ref[0])} = CASE {_id(ref[0])} {' '.join(f'WHEN {_q(x['old'])} THEN {x['var']}' for x in to)} "
                       f"ELSE {_id(ref[0])} END WHERE {_id(r['pk'])} = {r['var']}")
    for k in list((set_ or {}).keys()):
        tb, _, col = k.partition('.')
        to = [r for r in rows if _ieq(r['table'], tb)]
        if not to or not col:
            raise RuntimeError(f"[{e}] tenants.import.set {k} : no cloned {adm} table {tb} (cloned: {', '.join(dict.fromkeys(r['table'] for r in rows))})")
        val = 'NULL' if set_[k] is None else _q(str(set_[k]))
        sql.append(f"UPDATE {_id(adm)}.{_id(tb)} SET {_id(col)} = {val} WHERE {_id(to[0]['pk'])} IN ({', '.join(r['var'] for r in to)})")
    sql += ['COMMIT', 'SET FOREIGN_KEY_CHECKS = 1']
    groups = {}
    for r in rows:
        g = groups.setdefault(_lc(r['table']), [r['table'], 0])
        g[1] += 1
    return {'sql': '; '.join(sql), 'rows': rows, 'counts': [f'{n} {c}' for n, c in groups.values()]}


def _flashback_py():
    return db_presets.DB_FLASHBACK_PY


def _write_text(f, text):
    with open(f, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)


def same_salt(dump, mode):
    """A saved dump's profile was masked under salt mode <mode>; a copy masked with the old public salt (no mode) is never reused."""
    pf = f'{dump}.profile.json'
    return osp.exists(pf) and (json.loads(open(pf, encoding='utf-8-sig').read()) or {}).get('_salt') == mode


def _dump_lines(f):
    """(line, the table whose section holds it or '', in a DELIMITER ;; body) for each line of a mysqldump file, as bytes."""
    cur, body = '', False
    with open(f, 'rb') as fh:
        for ln in fh:
            if body:
                body = ln.rstrip() != b'DELIMITER ;'
                yield ln, cur, True
                continue
            body = bool(re.fullmatch(rb'DELIMITER ;;+', ln.rstrip()))
            m = re.match(rb'-- Table structure for table `((?:[^`]|``)+)`', ln)
            if m:
                cur = m[1].decode('utf-8', 'surrogateescape').replace('``', '`')
            elif re.match(rb'-- (Temporary|Final|Dump completed|Dumping (?!data ))', ln):   # views, routines, events: after the tables
                cur = ''
            yield ln, cur, body


def dump_tables(f):
    """{table: it has rows} of a dump, in load order."""
    out = {}
    for ln, t, body in _dump_lines(f):
        if t and not body and ln.startswith(b'CREATE TABLE `'):
            out[t] = False
        elif t in out and not body and re.match(rb'(?i)\s*(INSERT|REPLACE)\b', ln):
            out[t] = True
    return out


def folded_tables(tabs):
    """{lower name: the table to load} of dump_tables' answer where the server folds names: of a case-only pair the one with rows, else the last."""
    keep = {}
    for t, rows in tabs.items():
        o = keep.get(_lc(t))
        if o and rows and tabs[o]:
            raise RuntimeError(f'tables {o} / {t} differ only in case and both have rows; this server keeps one of them: list {_lc(t)} in the mask '
                               "profile's skipData (both load empty) and run with -Refresh, or import on a server with lower_case_table_names 0")
        if not o or rows or not tabs[o]:
            keep[_lc(t)] = t
    return keep


def tenant_import(e, frm, tenant, as_=None, mask=None, dry_run=False, refresh=False):
    """Generator importing/anonymizing one schema from a read-only non-prod source (refusing over maxMB or active lease/hold/train);
    dry_run runs checks only, and failed load/registration cleans up the created schema."""
    if not frm or not tenant or not mask:
        raise RuntimeError('tenant import needs -From <source> -Tenant <schema> -Mask <profile> [-As <name>]')
    as_ = as_ or tenant
    for x in (tenant, as_):
        if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', str(x)):
            raise RuntimeError(f"tenant import: '{x}' is no plain schema name (letters, digits, _)")
    with _claim_env(e, 'tenant import', [as_], dry_run) as busy:
        yield from _import_tenant(e, frm, tenant, as_, mask, busy, dry_run, refresh)


def _import_tenant(e, frm, tenant, as_, mask, busy, dry_run, refresh):
    """tenant_import's work inside its claim: checks, dump + mask, the load, the registry rows."""
    t = tenant_cfg(e)
    ic = get_import_cfg(e)
    adm, key, nm = str(t['schema']), t['key'], t['name']
    prof = jsonio.member(ic.get('profiles'), mask)
    if not prof:
        if mask == 'personal':
            prof = {}
        else:
            raise RuntimeError(f"[{e}] no mask profile '{mask}' (tenants.import.profiles: {', '.join(ic.get('profiles') or {})}; built in: personal)")
    tpl = str(ic.get('template') or '')
    if not tpl:
        raise RuntimeError(f'[{e}] tenant import needs tenants.import.template (a local tenant whose registry rows are cloned)')
    c = get_import_source(e, frm)
    reg = get_tenant_rows(e)
    if _sql(e, f'SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = {_q(as_)}') or any(_ieq(r['name'], as_) for r in reg):
        raise RuntimeError(f'[{e}] tenant import refused: {as_} exists here (schema or registry row): envy.py tenant drop -Env {e} -Name {as_} first, or -As <another name>')
    if not any(_ieq(r['name'], tpl) for r in reg):
        raise RuntimeError(f'[{e}] tenant import: the template tenant {tpl} has no registry row here (tenants.import.template)')
    ro = src_sql(c, e, 'SELECT @@read_only')[0][0]
    rro = c['cfg'].get('requireReadOnly')
    if not (rro is False or _ieq(rro, 'false')) and str(ro) != '1':
        raise RuntimeError(f"[{e}] tenant import refused: source '{frm}' is writable (@@read_only = {ro}): import only from a read-only replica (requireReadOnly: false for a scratch copy)")
    sz = list(src_sql(c, e, "SELECT COUNT(*), ROUND(IFNULL(SUM(DATA_LENGTH + INDEX_LENGTH), 0) / 1048576, 1), SUM(TABLE_TYPE = 'BASE TABLE') "
                                   f'FROM information_schema.TABLES WHERE TABLE_SCHEMA = {_q(tenant)}')[0])
    cs = src_sql(c, e, f'SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = {_q(tenant)}')
    if not cs or not int(sz[0]):
        raise RuntimeError(f"[{e}] tenant import: no schema {tenant} with tables on source '{frm}'")
    mx = float(c['cfg']['maxMB']) if c['cfg'].get('maxMB') else float(params.param('localEnv.db.importMaxMB'))
    if float(sz[1]) > mx:
        raise RuntimeError(f"[{e}] tenant import refused: {tenant} is {sz[1]} MB on '{frm}', over maxMB {num_text(mx)} (a smaller tenant, or raise the source's maxMB)")
    idc, nmc = t['idColumns'], t['nameColumns']
    set_ = {}
    src_adm = str(c['cfg']['adminSchema']) if c['cfg'].get('adminSchema') else adm
    sid = [r[0] for r in src_sql(c, e, f"SELECT {_id(key)} FROM {_id(src_adm)}.{_id(t['table'])} WHERE {_id(nm)} = {_q(tenant)}")]
    for pn, v in (ic.get('set') or {}).items():   # {tenant} = the new name; {source:<table>.<column>} = that value of the tenant's source registry rows
        m = re.match(r'^\{source:(\w+)\.(\w+)\}$', v, re.I) if isinstance(v, str) else None
        if m:
            tb, col = m.group(1), m.group(2)
            if _ieq(tb, t['table']):
                w = f'{_id(nm)} = {_q(tenant)}'
            else:
                sc = [r[0] for r in src_sql(c, e, f'SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = {_q(src_adm)} AND TABLE_NAME = {_q(tb)}')]
                w = ' OR '.join(x for x in [sql_in(x, sid) for x in sc if kitlib.ci_in(x, idc)] + [sql_in(x, [tenant]) for x in sc if kitlib.ci_in(x, nmc)] if x != '1 = 0')
            got = src_sql(c, e, f'SELECT {_id(col)} FROM {_id(src_adm)}.{_id(tb)} WHERE {w} ORDER BY 1 DESC LIMIT 1') if w else []
            if not got:
                raise RuntimeError(f"[{e}] tenants.import.set {pn}: no {src_adm}.{tb} row of {tenant} on '{frm}'")
            v = None if _ieq(got[0][0], 'NULL') else got[0][0]
        elif isinstance(v, str):
            v = v.replace('{tenant}', as_)
        set_[pn] = v
    plan = get_tenant_clone_sql(e, tpl, as_, set_)
    yield (f"[{e}] tenant import {frm}/{tenant} -> {as_} : {sz[1]} MB in {sz[0]} table(s), source read_only {ro}; mask {mask}; registry rows from {tpl} "
           f"({', '.join(plan['counts'])}){'; set ' + ', '.join(set_) if set_ else ''}")
    if dry_run:
        return
    d = osp.join(paths.kit_path('cache', create=True), 'tenant-import')
    os.makedirs(d, exist_ok=True)
    pk = copy.deepcopy(prof)
    mcf = kc.setting('masking', None)
    if mcf:   # masking.rules / logins / names: the org's columns and values
        pk['_kit'] = mcf
    if not (mcf or {}).get('rules'):
        kitlib.warn(f'[{e}] tenant import: no kit.local.json masking.rules: only the generic column names (password, token, email, phone, name, address ...) '
                    "are masked; add the app's own (audit columns, name columns of exact tables) there (envy db.md)")
    pk['_salt'] = 'profile-v2' if (prof or {}).get('salt') else 'machine-v2'   # the salt mode, never its value: old public-salt dumps get a new key
    pj = jsonio.compact(pk)   # the cache key: source + tenant + the profile and masking config only
    ph = hashlib.sha256(pj.encode('utf-8')).hexdigest()[:8].lower()
    pre = f'{frm}-{tenant}-{mask}-'
    f = osp.join(d, f'{pre}{ph}.sql')
    hours = float(ic['cacheHours']) if ic.get('cacheHours') else 0.0   # 0: never expires

    def usable(p):
        return osp.exists(p) and (not hours or (time.time() - osp.getmtime(p)) / 3600 < hours)
    saved = sorted([osp.join(d, x) for x in os.listdir(d) if osp.isfile(osp.join(d, x)) and re.fullmatch(re.escape(pre) + r'[0-9a-f]{8}\.sql', x, re.I)],
                   key=osp.getmtime, reverse=True)
    use = None if refresh else (f if usable(f) else next((x for x in saved if usable(x) and same_salt(x, pk['_salt'])), None))
    if use:
        if use != f:
            kitlib.warn(f'[{e}] tenant import: the saved copy {osp.basename(use)} was masked with another config of profile {mask} or an older kit (no unmasked copy '
                        f'is kept to re-mask from): reused as is; -Refresh reads {frm} again with the current profile')
        f = use
        mf = f'{f}.meta.json'
        sz[2] = int((json.loads(open(mf, encoding='utf-8-sig').read()) or {}).get('tables')) if osp.exists(mf) else -1   # -1: none saved yet, the load sets it
        yield f'[{e}] masked dump reused: {f} (the source is not read again; -Refresh re-reads it)'
    else:
        pf = f'{f}.profile.json'
        _write_text(pf, pj)
        with config.with_env({'KIT_SRC_PWD': c['password']}):
            r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', _flashback_py(), 'mask', '--schema', tenant, '--out', f, '--profile', pf, '--host', c['host'],
                                                 '--port', c['port'], '--user', c['user'], '--mysqldump', _g(db_engines.db_conn(e), 'mysqldump')], 7200)   # param-ok: hang bound
        try:
            m = json.loads(r.out)
        except ValueError:
            m = None
        if r.code or not isinstance(m, dict) or m.get('error'):
            why = m.get('error') if isinstance(m, dict) and m.get('error') else f"exit {r.code} {str(r.err or '').split(chr(10))[-1]}"
            raise RuntimeError(f'[{e}] tenant import: dump + mask failed: {why}')
        for o in [x for x in saved if x != f]:   # one copy per source + tenant + profile
            for p in (o, f'{o}.profile.json', f'{o}.meta.json'):
                try:
                    os.remove(p)
                except OSError:
                    pass
        sk = _list(m.get('skippedData'))
        yield (f"[{e}] masked dump: {m.get('tables')} table(s), {m.get('rows')} row(s), {num_text(round(float(m.get('bytes') or 0) / 1048576, 1))} MB; "
               f"masked {len(m.get('masked') or {})} column(s), {m.get('emailsInText')} text value(s) with emails{'; data skipped: ' + ', '.join(map(str, sk)) if sk else ''}")
        _write_text(f'{f}.meta.json', jsonio.compact({'tables': int(sz[2])}))   # the source's count: a rerun still refuses a short dump
    want = int(sz[2])
    tabs, drop = {}, set()
    if str(_sql(e, 'SELECT @@lower_case_table_names')[0][0]) != '0':   # names fold here: the last table of a case-only pair would replace the first
        tabs = dump_tables(f)
        try:
            keep = folded_tables(tabs)
        except RuntimeError as ex:
            raise RuntimeError(f'[{e}] tenant import refused: {ex}') from ex
        drop = set(tabs) - set(keep.values())
        if tabs and want in (-1, len(tabs)):   # a dump short of the source keeps the source's count: refused after the load
            want = len(keep)
        if drop:
            yield f"[{e}] table names fold here: left out {', '.join(sorted(drop))} (empty; {', '.join(keep[_lc(x)] for x in sorted(drop))} is loaded)"
    dbc = db_engines.db_conn(e)
    busy()   # the dump can take minutes: a lease may have started since
    try:
        mk = db.new_mark(e, db.once_mark(f'before-tenant-import-{as_}'), 'owner', None)
    except Exception as ex:   # an import only adds: tenant -Drop takes it back too
        yield f'[{e}] no mark before the import: {first_line(ex)}'
        mk = None
    if mk:
        yield f'[{e}] mark {mk}: envy.py restore -Env {e} -Mark {mk} takes the import back'
    ws = kc.conf().workspace
    reg_cmd = None
    if ic.get('register') and str(ic['register']) != 'builtin:clone':
        reg_cmd = (config.expand_placeholders(str(ic['register']), e, _no_port(), ws, '').replace('{tenant}', as_).replace('{template}', tpl)
                   .replace('{source}', f'{frm}/{tenant}'))
    ai = _sql(e, f"SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = {_q(adm)} AND COLUMN_KEY = 'PRI' AND EXTRA LIKE '%auto_increment%'")
    top = {}   # rows above these ids are the ones this import inserts
    if ai:
        for r in _sql(e, ' UNION ALL '.join(f'SELECT {_q(x[0])}, {_q(x[1])}, IFNULL(MAX({_id(x[1])}), 0) FROM {_id(adm)}.{_id(x[0])}' for x in ai)):
            top[_lc(r[0])] = {'pk': r[1], 'max': r[2]}
    try:   # outside the clean-up below: a schema that is there already is not this import's to drop
        _sql(e, f'CREATE DATABASE {_id(as_)} CHARACTER SET {_q(cs[0][0])} COLLATE {_q(cs[0][1])}')
    except Exception as ex:
        raise RuntimeError(f'[{e}] tenant import: {as_} was not created, nothing here was changed: {first_line(ex)}') from ex
    try:
        src = f'{f}.{os.getpid()}.load' if drop else f
        try:
            if drop:
                with open(src, 'wb') as fh:
                    fh.writelines(ln for ln, tb, _ in _dump_lines(f) if tb not in drop)
            with config.with_env(config.env_vars(e, {})):
                ld = proc.run_exe(_g(dbc, 'mysql'), ['-h', _g(dbc, 'host'), '-P', _g(dbc, 'port'), *(_g(dbc, 'userArgs') or []), '--default-character-set=utf8mb4', as_,
                                                     '-e', f"source {src.replace(chr(92), '/')}"], 7200)   # param-ok: hang bound
        finally:
            if drop and osp.exists(src):
                os.remove(src)
        if ld.code:
            raise RuntimeError(f"load failed: {([x for x in str(ld.err or '').split(chr(10)) if x] or [''])[-1]}")
        have = kitlib.count(_sql(e, f"SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = {_q(as_)} AND TABLE_TYPE = 'BASE TABLE'"))
        if have != want and (want >= 0 or not have):
            raise RuntimeError(f'load incomplete: {have} of {want} table(s)')
        if not osp.exists(f'{f}.meta.json'):   # the copy's own table count (pairs not folded), from a verified load
            _write_text(f'{f}.meta.json', jsonio.compact({'tables': len(tabs) or have}))
            want = have
        if reg_cmd:
            rc = db.run_shell(reg_cmd, config.log_file(e, 'tenant'), config.env_vars(e, {}), 600)   # param-ok: hang bound
            if rc:
                raise RuntimeError(f'tenants.import.register failed ({db.get_shell_why(rc)}): {_shell_tail(2)}')
        else:
            _sql(e, plan['sql'], 600)   # param-ok: hang bound
        nid = _sql(e, f"SELECT {_id(key)} FROM {_id(adm)}.{_id(t['table'])} WHERE {_id(nm)} = {_q(as_)}")
        if len(nid) != 1:
            raise RuntimeError(f"registration: {len(nid)} {adm}.{t['table']} row(s) named {as_}")
    except Exception as ex:
        why = first_line(ex)
        left = 'its registry rows rolled back'
        try:   # registry rows that committed: only rows this import inserted (id above the max before it), never one another tenant has or points at
            if any(_ieq(r['name'], as_) for r in get_tenant_rows(e)):
                plan0 = [s for s in get_tenant_plan(e, as_, [], no_users=True)['steps'] if not s.get('missing') and s.get('rows')]
                dl = []
                for s in [s for s in plan0 if top.get(_lc(s['table']))]:
                    tp = top[_lc(s['table'])]
                    w = f"({s['where']}) AND {_id(tp['pk'])} > {tp['max']}"
                    dl.append({'table': s['table'], 'where': w, 'rows': kitlib.count(_sql(e, f"SELECT COUNT(*) FROM {_id(adm)}.{_id(s['table'])} WHERE {w}"))})
                fr = get_tenant_foreign(e, dl, dl)
                if fr:
                    raise RuntimeError(f"rows of staying tenants in its plan ({', '.join(fr)})")
                dl = [s for s in dl if s['rows']]
                _sql(e, _delete_sql(adm, dl), 600)
                rest = [s['table'] for s in get_tenant_plan(e, as_, [], no_users=True)['steps'] if not s.get('missing') and s.get('rows')]
                left = 'its registry rows deleted' + (f" but rows in {', '.join(rest)} (not inserted above the ids before it, or no auto-increment key): check them by hand" if rest else '')
        except Exception as ex2:
            left = f'its registry rows are left: envy.py tenant drop -Env {e} -Name {as_} ({first_line(ex2)})'
        try:   # only the schema this import created
            _sql(e, f'DROP DATABASE IF EXISTS {_id(as_)}', 600)
        except Exception:
            pass
        raise RuntimeError(f'[{e}] tenant import of {as_} failed, its schema dropped again, {left}: {why}') from ex
    config.event(e, 'tenant-import', {'tenant': as_, 'from': f'{frm}/{tenant}', 'mask': mask, 'tables': want, 'registry': plan['counts']})
    # routines come with the dump; one the source itself lacks while its history says it ran is made pending, before the migration run
    try:
        for n in _list(db.reset_missing_routines(e, as_)):
            yield f'[{e}] {n}'
    except Exception as ex:
        yield f'[{e}] missing routines of {as_} not checked: {first_line(ex)} (seed -Check lists them)'
    for n in _list(code.restore_after(e, f'tenant-import-{as_}', migrations=True, purge=bool(mk))):   # e.g. a migration skip marker the template's rows carried
        yield f'[{e}] {n}'
    if db_presets.test_cascade_guard(e):
        try:
            g = db_presets.install_db_guard(e)
            yield f"[{e}] cascade guard: {_g(g, 'installed')} trigger(s) installed, {_g(g, 'kept')} kept"
        except Exception as ex:
            yield f'[{e}] cascade guard not installed on {as_} : {first_line(ex)}'
    yield f"[{e}] tenant {as_} imported: {want} table(s), registry {adm}.{t['table']} id {nid[0][0]} ({', '.join(plan['counts'])})"
