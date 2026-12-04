"""envy tenant models (lib/tenant_models.py L11-82 models, L84-124 the envy verb `tenant`): kind tenant-model none / schema /
database / column / instance and the envy-verb `tenant` (list / drop / import / orphans). Line verbs (drop, orphans, import) are
generators: like a former-shell pipeline, their lines come out one by one and a raise after them keeps the lines already given.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L14 base · L33 models · L85 column · L212 instance · L230 envy.py tenant"""
import os.path as osp
import re

from _kit import adapters, config as kc
from envy.lib import config, state, code, db, procs, daemon, cleanup, verbs, shared_builds, db_engines, db_presets, lane_standard, \
    tenant_models, tenant_schema, kitlib


# ---- base: shared helpers of this module
def _ci_in(v, xs):
    """former-shell -in: case-insensitive string match."""
    v = str(v).lower()
    return any(str(x).lower() == v for x in (xs or []) if x is not None)


def _flag(a, *keys):
    return any(bool(a.get(k)) for k in keys)


def _list(v):
    return [] if v is None else (list(v) if isinstance(v, (list, tuple)) else [v])


def _count(rows):
    return int(rows[0][0]) if rows else 0


# ---- models: the model lookup and each tenant-model registration
def get_tenant_model(e):
    m = str((config.get_env_cfg(e).get('tenants') or {}).get('model') or '').lower()
    return m or 'none'


def invoke_tenant_model(e, verb, a=None):
    """Invoke-TenantModel: the model's verb fn(a, verb); line verbs return a generator."""
    a = {} if a is None else a
    m = get_tenant_model(e)
    kinds = adapters.ADAPTERS.get('tenant-model', {})
    ad = kinds.get(m)
    if not ad:
        raise RuntimeError(f"[{e}] tenants.model {m} : no such tenant model ({', '.join(sorted(kinds))})")
    if not callable(ad.get(verb)):
        hint = f" (set envs.{e}.tenants.model: {' | '.join(sorted(k for k in kinds if k != 'none'))})" if m == 'none' else ''
        raise RuntimeError(f'[{e}] tenant-model {m}: verb {verb} not implemented{hint}')
    a['e'] = e
    return ad[verb](a, verb)


adapters.register('tenant-model', 'none', {'scopes': lambda a, v=None: []})


def _schema_scopes(a, verb=None):
    # an env with neither db.schemas nor db.schemasQuery: marks / restores cover the registry schema + every existing registered tenant schema
    e = a['e']
    dbc = config.get_env_cfg(e).get('db') or {}
    if [x for x in _list(dbc.get('schemas')) if x] or dbc.get('schemasQuery'):
        return []
    try:
        t = tenant_schema.tenant_cfg(e)
        have = [str(r[0]) for r in db_presets.invoke_db_sql(e, 'SELECT SCHEMA_NAME FROM information_schema.SCHEMATA')]
        return [x for x in [str(t['schema'])] + [str(r['name']) for r in tenant_schema.get_tenant_rows(e)] if _ci_in(x, have)]
    except Exception as ex:
        kitlib.warn(f'[{e}] tenant scopes: {ex} (db.name only)')
        return []


_SCHEMA = {
    'list': lambda a, v=None: tenant_schema.get_tenant_list(a['e']),
    'footprint': lambda a, v=None: tenant_schema.get_tenant_plan(a['e'], a.get('name'), [], no_users=True),
    'drop': lambda a, v=None: tenant_schema.invoke_tenant_drop(a['e'], _list(a.get('names')), dry_run=_flag(a, 'dryRun', 'dry_run')),
    'orphans': lambda a, v=None: tenant_schema.clear_tenant_orphans(a['e'], dry_run=_flag(a, 'dryRun', 'dry_run'), no_mark=_flag(a, 'noMark', 'no_mark')),
    'import': lambda a, v=None: tenant_schema.invoke_tenant_import(a['e'], a.get('from'), a.get('tenant'), a.get('as'), a.get('mask'),
                                                                   dry_run=_flag(a, 'dryRun', 'dry_run'), refresh=_flag(a, 'refresh')),
    'scopes': _schema_scopes,
}
adapters.register('tenant-model', 'schema', _SCHEMA)
adapters.register('tenant-model', 'database', dict(_SCHEMA))


# ---- column: one shared scope, tenants = the values of tenants.column { table, column }
_COL_NEED = 'tenants.model column needs tenants.column { table, column } (plain names)'


def _col_cfg(e):
    return (config.get_env_cfg(e).get('tenants') or {}).get('column') or {}


def _col_list(a, verb=None):
    e = a['e']
    t = config.get_env_cfg(e).get('tenants') or {}
    c = t.get('column') or {}
    if not c.get('table') or not c.get('column') or not re.match(r'^[\w.]+$', f"{c['table']}{c['column']}"):
        raise RuntimeError(f'[{e}] {_COL_NEED}')
    vals = [str(r[0]) for r in db_presets.invoke_db_sql(e, f"SELECT DISTINCT {c['column']} FROM {c['table']}")]
    return [{'name': x, 'registry': True, 'keep': 'tenants.keep' if _ci_in(x, _list(t.get('keep'))) else None, 'mb': 0}
            for x in vals if x and x.lower() != 'null']


def _col_footprint(a, verb=None):
    # footprint: rows per table holding the column
    e = a['e']
    c = _col_cfg(e)
    if not re.match(r'^\w+$', str(c.get('column') or '')):
        raise RuntimeError(f'[{e}] {_COL_NEED}')
    n = str(a.get('name') or '')
    v = db_engines.sql_q(n) if db_presets.test_db_marks(e) else "'" + n.replace("'", "''") + "'"
    steps = [{'table': tb, 'where': f"{c['column']} = {v}",
              'rows': _count(db_presets.invoke_db_sql(e, f"SELECT COUNT(*) FROM {tb} WHERE {c['column']} = {v}"))}
             for tb in get_tenant_column_tables(e)]
    return {'steps': steps, 'schema': None, 'mb': 0}


def _col_drop(a, verb=None):
    # drop: those rows deleted, the registry table last, passes until foreign keys allow
    e = a['e']
    t = config.get_env_cfg(e).get('tenants') or {}
    reg = str((t.get('column') or {}).get('table') or '').split('.')[-1].lower()
    for n in _list(a.get('names')):
        if _ci_in(n, _list(t.get('keep'))):
            yield f'[{e}] tenant {n} kept (tenants.keep): not dropped'
            continue
        fp = invoke_tenant_model(e, 'footprint', {'name': n})
        todo = sorted([s for s in fp['steps'] if s.get('rows')], key=lambda s: s['table'].split('.')[-1].lower() == reg)   # the registry table last
        if _flag(a, 'dryRun', 'dry_run'):
            parts = ', '.join('%s row(s) from %s' % (s['rows'], s['table']) for s in todo)
            yield f'[{e}] tenant {n}: would delete {parts}'
            continue
        p = 0
        while todo and p < 5:
            left = []
            for s in todo:
                try:
                    db_presets.invoke_db_sql(e, f"DELETE FROM {s['table']} WHERE {s['where']}", 600)
                except Exception:
                    left.append(s)
            todo, p = left, p + 1
        if todo:
            yield (f"[{e}] tenant {n}: rows left in {', '.join(s['table'] for s in todo)} (foreign keys from tables without "
                   f"{(t.get('column') or {}).get('column') or ''}): delete them, then drop again")
        else:
            yield f"[{e}] tenant {n}: rows deleted from {len([s for s in fp['steps'] if s.get('rows')])} table(s)"


def _col_orphans(a, verb=None):
    # orphans: rows whose tenant value no registry row names; restore.after (noMark) only lists them
    e = a['e']
    c = _col_cfg(e)
    if not c.get('table') or not c.get('column') or not re.match(r'^[\w.]+$', f"{c['column']}{c['table']}"):
        raise RuntimeError(f'[{e}] {_COL_NEED}')
    reg = str(c['table']).split('.')[-1].lower()
    steps = [{'table': tb, 'column': str(c['column'])} for tb in get_tenant_column_tables(e) if tb.split('.')[-1].lower() != reg]
    return clear_tenant_key_orphans(e, steps, f"SELECT DISTINCT {c['column']} FROM {c['table']}",
                                    dry_run=_flag(a, 'dryRun', 'dry_run', 'noMark', 'no_mark'))


adapters.register('tenant-model', 'column', {'list': _col_list, 'footprint': _col_footprint, 'drop': _col_drop, 'orphans': _col_orphans,
                                             'scopes': lambda a, v=None: []})


def clear_tenant_key_orphans(e, steps, live, dry_run=False, no_mark=False):
    """Clear-TenantKeyOrphans: rows in steps ({table, column}) whose tenant value is no live tenant (live: a query, or the names);
    a mark first unless no_mark (a generator of lines)."""
    is_q = isinstance(live, str)
    inn = live if is_q else ', '.join(db_engines.sql_q(str(x)) for x in _list(live))
    # no live tenant at all = a broken registry or config, never "every row is an orphan"
    if not inn or (is_q and not _count(db_presets.invoke_db_sql(e, f'SELECT COUNT(*) FROM ({live}) live_t'))):
        yield f'[{e}] tenant orphans: refused: no live tenant found (check the registry / tenants config)'
        return
    plan = []
    for s in _list(steps):
        if not re.match(r'^[\w.$]+$', f"{s.get('table')}{s.get('column')}"):
            continue
        w = f"{s['column']} IS NOT NULL AND {s['column']} NOT IN ({inn or 'NULL'})"
        n = _count(db_presets.invoke_db_sql(e, f"SELECT COUNT(*) FROM {s['table']} WHERE {w}"))
        if n:
            plan.append({'table': s['table'], 'rows': n, 'where': w})
    if not plan:
        yield f'[{e}] tenant orphans: none'
        return
    for p in plan:
        yield f"[{e}] tenant orphans: {p['table']} {p['rows']} row(s) of no live tenant{' (dry run)' if dry_run else ''}"
    if dry_run:
        return
    if not no_mark:
        mk = db.new_mark(e, 'before-tenant-orphans', 'owner', None)
        if mk:
            yield f'[{e}] mark {mk}: envy.py restore -Env {e} -Mark {mk} brings them back'
    for p in plan:
        db_presets.invoke_db_sql(e, f"DELETE FROM {p['table']} WHERE {p['where']}", 600)
        config.event(e, 'tenant-orphans', {'table': p['table'], 'rows': p['rows']})
    yield f"[{e}] tenant orphans deleted: {sum(p['rows'] for p in plan)} row(s)"


def get_tenant_column_tables(e):
    """Get-TenantColumnTables: tenants.column.tables, else information_schema.COLUMNS of the env's own scopes."""
    c = _col_cfg(e)
    tl = [x for x in _list(c.get('tables')) if x]
    if tl:
        return [str(x) for x in tl if re.match(r'^[\w.$]+$', str(x))]
    sql = (f"SELECT TABLE_SCHEMA, TABLE_NAME FROM information_schema.COLUMNS WHERE COLUMN_NAME = '{c.get('column') or ''}' AND TABLE_SCHEMA NOT IN "
           "('information_schema', 'mysql', 'performance_schema', 'sys', 'pg_catalog')")
    if db_presets.test_db_marks(e):
        sql += f" AND TABLE_SCHEMA IN ({', '.join(db_engines.sql_q(x) for x in db.get_data_scopes(e))})"
    return [x for x in (f'{r[0]}.{r[1]}' for r in db_presets.invoke_db_sql(e, sql)) if re.match(r'^[\w.$]+$', x)]


# ---- instance: one server per tenant (tenants.instances [{ name, db }])
def _inst_list(a, verb=None):
    t = config.get_env_cfg(a['e']).get('tenants') or {}
    return [{'name': str(i['name']), 'registry': True, 'keep': 'tenants.keep' if _ci_in(i['name'], _list(t.get('keep'))) else None, 'mb': 0}
            for i in _list(t.get('instances')) if i and i.get('name')]


def _inst_orphans(a, verb=None):
    # orphans: tenants.links rows of this env's db ({ table, tenant }) naming no tenants.instances entry
    t = config.get_env_cfg(a['e']).get('tenants') or {}
    steps = [{'table': str(l['table']), 'column': str(l['tenant'])} for l in _list(t.get('links')) if l and l.get('table') and l.get('tenant')]
    live = [str(i['name']) for i in _list(t.get('instances')) if i and i.get('name')]
    return clear_tenant_key_orphans(a['e'], steps, live, dry_run=_flag(a, 'dryRun', 'dry_run'), no_mark=_flag(a, 'noMark', 'no_mark'))


adapters.register('tenant-model', 'instance', {'list': _inst_list, 'orphans': _inst_orphans, 'scopes': lambda a, v=None: []})


# ---- envy.py tenant: list = keep / drop with sizes; drop -Name a,b [-DryRun]; import -From -Tenant [-As] -Mask [-DryRun] [-Refresh]
def _print_all(lines):
    for x in lines or []:
        print(x)


def _shell_tail(n):
    return ' | '.join([str(x) for x in (getattr(db, 'SHELL_OUT', None) or [])][-n:])


def _tenant_run(a, verb=None):
    e, op = a['e'], a.get('op') or ''
    dry = _flag(a, 'dry_run', 'dryRun')
    if op == 'orphans':
        _print_all(invoke_tenant_model(e, 'orphans', {'dryRun': dry}))
        return None
    if op == 'drop':
        tn = kc.split_list(a.get('name') or '')
        if not tn:
            raise RuntimeError('tenant drop needs -Name <tenant>[,<tenant>]')
        _print_all(invoke_tenant_model(e, 'drop', {'names': tn, 'dryRun': dry}))
        return None
    if op == 'import':
        return _tenant_import(a, e, dry)
    if op and op != 'list':
        raise RuntimeError(f'tenant {op} : unknown (list, drop, import, orphans)')
    for x in invoke_tenant_model(e, 'list'):
        why = x.get('keep') or ('schema without a registry row' if not x.get('registry') else 'nobody keeps it')
        print(f"  {'KEEP' if x.get('keep') else 'DROP':<5} {str(x.get('name')):<28} {float(x.get('mb') or 0):>9,.1f} MB  {why}")
    return None


def _tenant_import(a, e, dry):
    # then migrations for the new tenant (db.migrations.runAt: start = tenants.import.restart services, cmd = db.migrations.cmd), tenants.verify, seed -Check
    _print_all(invoke_tenant_model(e, 'import', {'from': a.get('from'), 'tenant': a.get('tenant'), 'as': a.get('as'), 'mask': a.get('mask'),
                                                 'dryRun': dry, 'refresh': _flag(a, 'refresh')}))
    if dry:
        return None
    nt = a.get('as') or a.get('tenant')
    cfg = config.get_env_cfg(e)
    tc = cfg.get('tenants') or {}
    mg = (cfg.get('db') or {}).get('migrations') or {}
    rs = [x for x in _list((tc.get('import') or {}).get('restart')) if x]
    run_at = str(mg['runAt']).lower() if mg.get('runAt') else ('start' if rs else 'none')
    ws = kc.conf().workspace
    if run_at == 'cmd':
        if not mg.get('cmd'):
            raise RuntimeError(f'[{e}] db.migrations.runAt cmd needs db.migrations.cmd ({{tenant}} = the new tenant)')
        rc = db.invoke_shell(config.expand_placeholders(str(mg['cmd']), e, {'port': ''}, ws, '').replace('{tenant}', nt),
                             config.log_file(e, 'migrations'), config.env_vars(e, {}), 1800)
        if rc:
            raise RuntimeError(f'[{e}] tenant {nt} imported, but db.migrations.cmd failed ({db.get_shell_why(rc)}: {_shell_tail(2)})')
        print(f'[{e}] db.migrations.cmd ran for {nt}')
    elif run_at == 'start' and rs:
        names = config.closure(e, rs)
        wait = max(float(a.get('wait') or 0), 30)   # TODO-PARAM (fixed default): migrations of every tenant run at start
        for s in [s for s in config.env_services(e) if s.get('name') in rs and config.managed(s) and procs.healthy(e, s)]:
            procs.stop_svc(e, s, 'tenant import: migrations run at start')
        ag = a.get('agent') or state.AGENT

        def hold(x):
            for s in rs:
                state.clear_start_backoff((x.get('services') or {}).get(s), 'tenant import')
            x['holds'][ag] = {'services': names, **kitlib.new_kit_lease(ag, a.get('session') or '')}
            x['suppress'] = None
        state.update_state(e, hold)
        verbs.ensure_loop(e)
        try:
            up = verbs.wait_up(e, names, wait)
        finally:
            state.update_state(e, lambda x: x['holds'].pop(ag, None))
        if not up:
            raise RuntimeError(f"[{e}] tenant {nt} imported, but {', '.join(rs)} did not come up: envy.py logs -Env {e} -Service {rs[0]}")
        print(f"[{e}] {', '.join(rs)} restarted: migrations ran for {nt}")
        if db_presets.test_cascade_guard(e):
            try:
                db_presets.install_db_guard(e)
            except Exception as ex:
                print(f"[{e}] cascade guard after the migrations failed: {str(ex).split(chr(10))[0]}")
    elif run_at == 'start':
        print(f'[{e}] tenants.import.restart unset: restart the services that run migrations (envy.py restart -Env {e} -Services <svc>)')
    else:
        print(f'[{e}] db.migrations.runAt none: run the migrations for {nt} yourself')
    if tc.get('verify'):
        rc = db.invoke_shell(config.expand_placeholders(str(tc['verify']), e, {'port': ''}, ws, '').replace('{tenant}', nt),
                             config.log_file(e, 'tenant'), config.env_vars(e, {}), 120)
        if rc:
            raise RuntimeError(f'[{e}] tenant {nt} imported, but tenants.verify fails ({db.get_shell_why(rc)}: {_shell_tail(1)})')
        print(f'[{e}] tenant {nt} : verify ok')
    sf = db.seed_file(e)
    if not osp.exists(sf):
        print(f'[{e}] no seed file {sf}: seed -Check skipped')
        return None
    db.invoke_seed(e, check=True)
    if getattr(db, 'SEED_BAD', False):
        print(f'[{e}] tenant {nt} imported; seed -Check not green: point the seed file at it, then envy.py seed -Env {e}')
        return 1
    return None


adapters.register('envy-verb', 'tenant', {'ops': ['list', 'drop', 'import', 'orphans'], 'run': _tenant_run})
