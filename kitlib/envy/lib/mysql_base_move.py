"""mysql_base_move.py: moves the base envs' MySQL off the OS MySQL service onto one lane-style mysqld each (own datadir, own low-write
ini, envy starts it on a lease and stops it when idle). Writes only what is kept: an empty datadir (--initialize-insecure, the lane
low-write ini), the donor's accounts (hashes), then each kept schema `mysqldump --single-transaction | mysql` (load: flush 0, no binlog,
unique / FK checks off); never clone + drop (that churned 12.9 GB of mysql.ibd for one product).
  python -X utf8 <kit>/kitlib/envy/lib/mysql_base_move.py                      dry run: checks + the plan + the switch-over steps (changes nothing)
  python -X utf8 <kit>/kitlib/envy/lib/mysql_base_move.py -Apply [-Replace] [-Only <schemas>]   copy, point the db_pool at the new port, verify, MB written;
    MYSQL_PWD from the env file; -Only = a trial with those schemas (no orphan check; use a scratch -Lanes and target port)
  python -X utf8 <kit>/kitlib/envy/lib/mysql_base_move.py -Config [-Apply]     the kit.local.json edit (dry run prints it; -Apply writes, <file>.bak kept, the one before .bak.prev)
  python -X utf8 <kit>/kitlib/envy/lib/mysql_base_move.py -Rename [-Apply|-Rollback]   every lane-scoped name (mysql dirs + inis, envy state, logs, run dirs, cmd files, lane env files) to <product>-<bird>, everything down; journal kept
  python -X utf8 <kit>/kitlib/envy/lib/mysql_base_move.py -Rename -Ids nn [-Apply|-Rollback]   the same to lane-<nn> (N3; mysql dirs keep their {bird} template names) + kit.local.json laneIds nn, lane keys renamed
Targets `<env>:<port>` (next to the lane ports, never the service's). -Targets, -DonorPort, -VerifyPort (a free port the copy loads on), -Bin,
-Service, -AdminSchema, -RegistryTable, -PoolTable:
unset = kit.local.json localEnv.baseMove {targets, donorPort, verifyPort, bin, service, adminSchema, registryTable, poolTable}; -Bin else mysqld on PATH. Each keeps only its product's
schemas (-AdminSchema + the names in its -RegistryTable) and kit_journal (the cascade guard's triggers write it in the same server). Names `<service>-<product>-<bird>` (mysql-shop-falcon, search-docs-kestrel), the bird = the lane number's pool name (`{bird}` in the lane
templates); dir `<Lanes>/mysql-shop-falcon`, ini `<Lanes>/mysql-shop-falcon.ini` (copy of -IniFrom with its port and datadir changed).
Never stops, starts or reconfigures the service: the last steps print for the coordinator. -Apply refuses while a client runs a
statement on the donor (-Force: ignore).
Exit codes: 0 ok · 1 refused or failed.
Sections: L34-182 small helpers standing in for former-shell built-ins · L185-187 names · L190-299 ini and config edit ·
  L302-530 rename helpers · L533-854 sql"""
import datetime, glob, json, os, re, shutil, socket, subprocess, sys, time
from typing import Literal

if __name__ != '__main__':
    from _kit import cli, paths, proc
    from _kit.config import BIRDS   # lane names when pool.names is unset (one list: lane 9 is Raven everywhere)

IS_WIN = os.name == 'nt'
SYS_DRIVE = re.escape(os.environ['SystemDrive']) if os.environ.get('SystemDrive') else '(?!)'   # search data moves off it (none on POSIX)
SYS_SCHEMAS = "'information_schema','performance_schema','mysql','sys','kit_journal'"
COUNT_SQL = "SELECT table_schema, COUNT(*) FROM information_schema.tables WHERE table_schema NOT IN ('information_schema','performance_schema','mysql','sys') GROUP BY table_schema ORDER BY 1"


# ---- small helpers standing in for former-shell built-ins: small helpers standing in for former-shell built-ins
def _fail(msg):
    """throw: the message on stderr, exit 1 (python -X utf8 on an uncaught error)."""
    cli.stop(msg, 1)


def _read_cfg(path):
    with open(path, encoding='utf-8-sig') as f:
        return json.load(f)


def registry_name(path, env):
    """The tenant registry's name column, as envy tenant_cfg reads it (registry shape, else flat; the env, else defaults); 'name' when unset or not a plain name."""
    for ks in (('envs', env, 'tenants', 'registry', 'name'), ('envs', env, 'tenants', 'name'), ('defaults', 'tenants', 'registry', 'name'), ('defaults', 'tenants', 'name')):
        if v := str(_try_cfg(path, 'localEnv', *ks) or ''):
            return v if re.fullmatch(r'\w+', v) else 'name'
    return 'name'


def _try_cfg(path, *keys):
    try:
        o = _read_cfg(path)
        for k in keys:
            o = o[k]
        return o
    except Exception:
        return None


def _write_json(path, data):
    # write UTF-8 JSON without BOM and with a trailing newline
    _set_content(path, json.dumps(data, indent=2, ensure_ascii=False), 'utf-8')


def _set_content(path, text, encoding='utf-8', newline=True):
    data = text + (os.linesep if newline else '')
    with open(path, 'w', encoding=encoding, errors='replace', newline='') as f:
        f.write(data)


INI_ENC = 'mbcs' if os.name == 'nt' else 'utf-8'   # mysqld reads its ini in the ANSI code page: a utf-8 umlaut path fails


def _get_raw(path):
    try:
        with open(path, encoding='utf-8-sig', newline='') as f:
            return f.read()
    except UnicodeDecodeError:   # a lane ini in the code page
        with open(path, encoding=INI_ENC, newline='') as f:
            return f.read()


def _ini_unwritable(text):
    """Text the ini's code page cannot hold."""
    try:
        text.encode(INI_ENC)
    except UnicodeEncodeError:
        return True
    return False


def _num(x):
    """Format integral float cleanly without trailing '.0'."""
    return str(int(x)) if float(x).is_integer() else str(x)


def _now_o():
    """Return current local ISO timestamp with 7 fractional digits and timezone offset."""
    d = datetime.datetime.now().astimezone()
    s = d.isoformat(timespec='microseconds')
    return s[:26] + '0' + s[26:]


def _ieq(a, b):
    return isinstance(a, str) and a.lower() == b.lower()


def _join(*parts):
    """Join and normalize path segments with platform separators."""
    return os.path.normpath(os.path.join(*parts))


def _exists(p):
    return os.path.exists(p)


def _move(src, dst):
    shutil.move(src, dst)


def _test_listen(port):
    try:
        with socket.create_connection(('127.0.0.1', int(port)), timeout=1.5):   # param-ok: hang bound
            return True
    except Exception:
        return False


def _tree_write_mb(pid):
    """MB a process and its direct children wrote (mysqld on Windows runs the server in a child of its monitor process)."""
    if not IS_WIN:
        return 0
    import psutil
    total = 0
    try:
        p = psutil.Process(pid)
        for q in [p] + p.children(recursive=False):
            try:
                total += q.io_counters().write_bytes
            except Exception:
                pass
    except Exception:
        return 0
    return round(total / 1048576)


def _service_info(name):
    """Query OS service status/start type -> '<Status>, start <StartType>', or None when missing."""
    if IS_WIN:
        q = proc.run_exe('sc', ['query', name], timeout=30)   # param-ok: hang bound
        m = re.search(r'STATE\s*:\s*\d+\s+(\w+)', q.out)
        if q.code or not m:
            return None
        c = proc.run_exe('sc', ['qc', name], timeout=30)   # param-ok: hang bound
        t = re.search(r'START_TYPE\s*:\s*\d+\s+(\w+)', c.out)
        st = {'STOPPED': 'Stopped', 'START_PENDING': 'StartPending', 'STOP_PENDING': 'StopPending', 'RUNNING': 'Running',
              'CONTINUE_PENDING': 'ContinuePending', 'PAUSE_PENDING': 'PausePending', 'PAUSED': 'Paused'}.get(m.group(1), m.group(1))
        sm = {'AUTO_START': 'Automatic', 'DEMAND_START': 'Manual', 'DISABLED': 'Disabled', 'BOOT_START': 'Boot', 'SYSTEM_START': 'System'}
        return f"{st}, start {sm.get(t.group(1), t.group(1)) if t else ''}"
    r = proc.run_exe('systemctl', ['show', name, '-p', 'LoadState,ActiveState,UnitFileState'], timeout=30)   # param-ok: hang bound
    kv = dict(l.split('=', 1) for l in r.out.splitlines() if '=' in l)
    if r.code or kv.get('LoadState') in (None, 'not-found'):
        return None
    st = {'active': 'Running', 'inactive': 'Stopped', 'failed': 'Stopped'}.get(kv.get('ActiveState'), kv.get('ActiveState'))
    sm = {'enabled': 'Automatic', 'disabled': 'Disabled', 'static': 'Manual'}.get(kv.get('UnitFileState'), kv.get('UnitFileState'))
    return f'{st}, start {sm}'


def _free_mb(lanes):
    """Return free disk space in MB for the disk holding lanes (its nearest existing folder: a POSIX mount may hold it)."""
    root = os.path.abspath(lanes)
    while not os.path.isdir(root) and os.path.dirname(root) != root:
        root = os.path.dirname(root)
    return round(shutil.disk_usage(root).free / 1048576)


def _show(rows):
    for r in rows:
        print(f'  {r}')


# ---- names: the bird of a lane number
def _bird(birds, n):
    return str(birds[n - 1]).lower() if 1 <= n <= len(birds) else f'bird{n}'


# ---- ini and config edit: a lane ini from a template, the kit.local.json edit
# redo: mysqld 8.0.30+ rewrites its whole capacity at every start; file_per_table OFF, adaptive flushing OFF, io_capacity 100 / 200 measured 2026-11-20 (see the old script)
FORCE = ['innodb_doublewrite=OFF', 'innodb_flush_log_at_trx_commit=2', 'general_log=0', 'slow_query_log=0', 'innodb_redo_log_capacity=64M', 'binlog_row_metadata=FULL',
         'innodb_file_per_table=OFF', 'innodb_adaptive_flushing=OFF', 'innodb_io_capacity=100', 'innodb_io_capacity_max=200']
DROP = re.compile(r'^\s*(innodb[-_]doublewrite|innodb[-_]flush[-_]log[-_]at[-_]trx[-_]commit|innodb[-_]redo[-_]log[-_]capacity|general[-_]log|slow[-_]query[-_]log|binlog[-_]row[-_]metadata|innodb[-_]file[-_]per[-_]table|innodb[-_]adaptive[-_]flushing|innodb[-_]io[-_]capacity(?:[-_]max)?)\s*(=|$)', re.I)


def new_base_ini(template, port, d):
    """A lane ini made from a template: the port lines and datadir changed, the low-write settings forced under [mysqld], every other line kept."""
    out = []
    for l in template:
        if re.match(r'(?i)^\s*port\s*=', l):
            out.append(f'port={port}')
        elif re.match(r'(?i)^\s*datadir\s*=', l):
            out.append(f'datadir={d}')
        elif DROP.match(l):
            continue
        else:
            out.append(l)
        if re.match(r'(?i)^\s*\[mysqld\]\s*$', l):
            out += FORCE
    return out


def _copy_deep(o):
    return json.loads(json.dumps(o))


def _as_list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


def update_base_move_config(cfg, spec, donor, lanes_dir, birds):
    """The kit.local.json edit (key order kept): each target env runs its own managed mysql and its search data and logs move off the system drive."""
    envs = cfg['localEnv']['envs']
    tpl = None
    for n in list(envs):
        for s in _as_list(envs[n].get('services')):
            if not tpl and s and _ieq(s.get('name'), 'mysql') and s.get('start') and s.get('init'):
                tpl = _copy_deep(s)
    if not tpl:
        _fail('no lane mysql service (start + init) in localEnv.envs to copy: nothing to base this on')
    tpl['init']['cmd'] = re.sub(r'(?i) -DonorPort \d+', '', str(tpl['init'].get('cmd') or ''))
    changed = []
    name_rx = r'mysql-[a-z]+(?:-\{bird\}|\{lane\})'
    for t in spec:
        parts = t.split(':')
        en, pt = parts[0], parts[1] if len(parts) > 1 else ''
        e = envs.get(en)
        if not e:
            _fail(f"env '{en}' is not in localEnv.envs")
        svc = _copy_deep(tpl)
        svc['port'] = int(pt)
        svc['external'] = False
        svc['start'] = re.sub(name_rx, f'mysql-{en}-{{bird}}', str(svc.get('start') or ''))
        svc['init']['cmd'] = re.sub(name_rx, f'mysql-{en}-{{bird}}', str(svc['init'].get('cmd') or '')).replace('-Port {port}', f'-Port {{port}} -DonorPort {donor}')
        svc['init']['creates'] = re.sub(name_rx, f'mysql-{en}-{{bird}}', str(svc['init'].get('creates') or ''))
        if f'mysql-{en}-{{bird}}' not in str(svc['start']):
            _fail("the template mysql service has no 'mysql-<product>{lane}' in its start: edit the template lane first")
        e['services'] = [svc] + [s for s in _as_list(e.get('services')) if s and not _ieq(s.get('name'), 'mysql')]
        if not e.get('db'):
            e['db'] = {}
        e['db']['port'] = int(pt)
        if not e['db'].get('expect'):
            e['db']['expect'] = {}
        e['db']['expect']['innodb_buffer_pool_size'] = '1G'
        for ln in [k for k in envs if re.match(rf'(?i)^{en}\d+$', k)]:
            for ls in _as_list(envs[ln].get('services')):
                if ls and ls.get('init') and ls['init'].get('cmd') and not re.search('(?i)-DonorPort', str(ls['init']['cmd'])):
                    ls['init']['cmd'] = str(ls['init']['cmd']).replace('-Port {port}', f'-Port {{port}} -DonorPort {pt}')   # a new lane of this env clones from its base server
        sr = next((s for s in _as_list(e['services']) if _ieq(s.get('name'), 'search') and s.get('start')), None)
        if lanes_dir and sr and re.search(rf'(?i)-Epath\.(data|logs)={SYS_DRIVE}', str(sr['start'])):
            sr['start'] = re.sub(rf'(?i)-Epath\.data={SYS_DRIVE}[^ ]+', lambda _: f'-Epath.data={lanes_dir}/search-{en}-{{bird}}/data', str(sr['start']))
            sr['start'] = re.sub(rf'(?i)-Epath\.logs={SYS_DRIVE}[^ ]+', lambda _: f'-Epath.logs={lanes_dir}/search-{en}-{{bird}}/logs', str(sr['start']))
            changed.append(f'envs.{en}.services[search] data + logs -> {lanes_dir}/search-{en}-{{bird}}/')
        changed.append(f'envs.{en}.services[mysql] port {pt} managed (init: clone from :{donor}; its lanes from :{pt}), envs.{en}.db.port {pt}, db.expect pool 1G')
    for n in list(envs):
        for s in _as_list(envs[n].get('services')):
            if not s or not _ieq(s.get('name'), 'mysql'):
                continue
            before = json.dumps(s)
            if s.get('start'):
                s['start'] = re.sub(r'mysql-([a-z]+)\{lane\}', r'mysql-\1-{bird}', str(s['start']))
            if s.get('init'):
                for k in ('cmd', 'creates'):
                    if s['init'].get(k):
                        s['init'][k] = re.sub(r'mysql-([a-z]+)\{lane\}', r'mysql-\1-{bird}', str(s['init'][k]))
            if json.dumps(s) != before:
                changed.append(f'envs.{n}.services[mysql] names -> bird ({{bird}} in the lane templates)')
    # the disk guard sizes only storage.watch paths (envy doctor: "storage.watch lacks the db datadir")
    if lanes_dir:
        if not cfg.get('storage'):
            cfg['storage'] = {}
        watch = [w for w in _as_list(cfg['storage'].get('watch')) if w]
        norm = lanes_dir.replace('\\', '/').rstrip('/')
        if not [w for w in watch if (norm + '/').lower().startswith(str(w).replace('\\', '/').rstrip('/').lower() + '/')]:
            cfg['storage']['watch'] = watch + [norm]
            changed.append(f'storage.watch + {norm} (the lane datadirs)')
    cfg['localEnv']['laneIds'] = 'bird'   # lane ids <product>-<bird>; the old <product><k> keys become the new ids, the old ids stay accepted aliases
    renamed = {}
    for n in list(envs):
        m = re.match(r'^(?P<b>.+?)(?P<k>\d+)$', n)
        if m and m.group('b') in envs:
            nn = f"{m.group('b')}-{_bird(birds, int(m.group('k')))}"
            renamed[nn] = envs[n]
            changed.append(f'envs.{n} -> envs.{nn} (localEnv.laneIds bird)')
        else:
            renamed[n] = envs[n]
    cfg['localEnv']['envs'] = renamed
    return changed


# ---- rename helpers: lane ids, slugs, nn pairs
def _lanes_max(envs, n, defaults=None, unset=1):
    from _kit.config import lanes_max   # the file's own config, resolved as envy and the lane map do
    return lanes_max(envs, n, defaults, unset)


def lane_ids(envs, defaults=None):
    """Expand base env configs into ordered list of lane ids (e.g. rm, rm2, rm3)."""
    out = []
    for n in list(envs):
        m = re.match(r'^(\D+)(\d+)$', n)
        if m and m.group(1) in envs:
            continue
        out.append(n)
        out += [f'{n}{k}' for k in range(2, _lanes_max(envs, n, defaults) + 1)]
    return out


def lane_slug(i, birds):
    if re.search(rf"(?i)-({'|'.join(map(str, birds))})$", i):
        return i
    m = re.match(r'^(\D+)(\d*)$', i)
    return f'{m.group(1)}-{_bird(birds, int(m.group(2)) if m.group(2) else 1)}' if m else i


def nn_pairs(envs, birds, defaults=None):
    """Assign numeric lane aliases (`-Ids nn`: lane k of i-th base env -> lane-<10i+k>, or k when single env)."""
    al = list(envs)
    bn = [_bird(birds, n) for n in range(1, 41)]
    low = [a.lower() for a in al]

    def derived(x):
        m = re.match(r'(?i)^(?P<b>.+?)\d+$', x)
        if m and m.group('b').lower() in low:
            return True
        m = re.match(r'(?i)^(?P<b>.+)-(?P<d>[a-z]+)$', x)
        if m and m.group('d').lower() in bn and m.group('b').lower() in low:
            return True
        return bool(re.match(r'(?i)^lane-\d{2,}$', x))
    base = [x for x in al if not derived(x)]
    rows = []
    for i, e in enumerate(base):
        mx = _lanes_max(envs, e, defaults)
        if mx > 9 and len(base) > 1:   # lane-<10i+k> would repeat the next base env's ids
            _fail(f'-Ids nn: {e} has lanes.max {mx}; with several base envs each takes at most 9')
        for k in range(1, mx + 1):
            rows.append({'id': 'lane-%02d' % ((10 * i if len(base) > 1 else 0) + k), 'k': k, 'old': f'{e}{k}' if k > 1 else e, 'bird': f'{e}-{_bird(birds, k)}'})
    return rows


def _mysqld_running_on(old):
    if not IS_WIN:
        return False
    import psutil
    for p in psutil.process_iter(['name', 'cmdline']):
        try:
            if (p.info['name'] or '').lower() == 'mysqld.exe' and old.lower() in ' '.join(p.info['cmdline'] or []).replace('\\', '/').lower():
                return True
        except Exception:
            pass
    return False


def _rename(*, lanes, runtime, config_file, pokey_file, birds, ids, apply, rollback):
    jf, bak = f'{lanes}/rename-journal.json', f'{lanes}/rename-backup'
    state_dir = os.path.dirname(lanes)
    wd, ld = f'{runtime}/work/localenv', f'{runtime}/logs/localenv'
    if rollback:
        if not _exists(jf):
            print('no journal: nothing to roll back')
            return 1
        j = _read_cfg(jf)
        for jb in [x for x in (j.get('pokey'), j.get('config')) if x and _exists(x['backup'])]:
            shutil.copyfile(jb['backup'], jb['file'])
            print(f"back: {jb['file']}")
        for m in _as_list(j.get('moves')):
            if m and _exists(m['to']):
                _move(m['to'], m['from'])
            print(f"back: {m['to']} -> {m['from']}")
        for m in _as_list(j.get('mysql')):
            if _exists(m['newDir']):
                _move(m['newDir'], m['oldDir'])
            if _exists(m['iniBackup']):
                shutil.copyfile(m['iniBackup'], m['oldIni'])
            if _exists(m['newIni']):
                os.remove(m['newIni'])
            rd = f"{m['oldDir']}/lane-ready.txt"
            if _exists(rd):
                _set_content(rd, _get_raw(rd).replace(m['newDir'], m['oldDir']).replace(m['newIni'], m['oldIni']), newline=False)
            print(f"back: {m['newDir']} -> {m['oldDir']}")
        os.remove(jf)
        print('rollback done: restore kit.local.json from its .bak too')
        return 0
    cfg = _read_cfg(config_file)
    envs = cfg['localEnv']['envs']
    mysql_moves, moves, bad = [], [], []
    dflt = cfg['localEnv'].get('defaults')
    nn_rows = nn_pairs(envs, birds, dflt) if ids == 'nn' else []
    from_bird = str(cfg['localEnv'].get('laneIds') or '').lower() == 'bird'   # nn: from today's ids (bird or old)
    if ids == 'nn':
        renames = [{'id': r['bird'] if from_bird else r['old'], 'slug': r['id'], 'k': r['k']} for r in nn_rows]
    else:
        renames = [{'id': x, 'slug': lane_slug(x, birds), 'k': int(re.search(r'(\d+)$', x).group(1)) if re.search(r'(\d+)$', x) else 1} for x in lane_ids(envs, dflt)]
    for rn in renames:
        i, slug, k = rn['id'], rn['slug'], rn['k']
        if slug == i:
            continue
        # envy's own state, logs, run dirs, cmd launchers, tmp, slices, and a lane's own env file
        sj = f'{wd}/{i}.json'
        if _exists(sj):
            try:
                lp = (_read_cfg(sj).get('loop') or {}).get('pid')
            except Exception:
                lp = None
            if lp and proc.pid_alive(int(lp)):
                bad.append(f'{i}: its envy loop (pid {lp}) is running: envy down -Env {i}')
        for a, b in ((f'{wd}/{i}.json', f'{wd}/{slug}.json'), (f'{wd}/{i}.json.lock', f'{wd}/{slug}.json.lock'), (f'{wd}/run/{i}', f'{wd}/run/{slug}'),
                     (f'{wd}/slices/{i}', f'{wd}/slices/{slug}'), (f'{state_dir}/{i}.env', f'{state_dir}/{slug}.env')):
            if a.endswith('.env') and k == 1:
                continue   # the base lane's <product>.env is shared by its lanes
            if _exists(a):
                if _exists(b):
                    bad.append(f'{b} exists')
                else:
                    moves.append({'from': a, 'to': b})
        for dn in (f'{wd}/run', ld, f'{wd}/tmp'):   # arch-ok: the env work dir's own tmp folder, not the OS temp
            try:
                names = os.listdir(dn)
            except OSError:
                names = []
            for f in names:
                if not f.startswith(f'{i}-'):
                    continue
                to = f'{dn}/{slug}-{f[len(i) + 1:]}'
                if _exists(to):
                    bad.append(f'{to} exists')
                else:
                    moves.append({'from': f'{dn}/{f}', 'to': to})
        # the lane's mysql server (after -Config -Apply: lane keys are bird names)
        ms = None
        if envs.get(i) and ids != 'nn':
            ms = next((s for s in _as_list(envs[i].get('services')) if s and _ieq(s.get('name'), 'mysql') and s.get('start')), None)
        old, new = f'{lanes}/mysql-{i}', f'{lanes}/mysql-{slug}'
        if ms and _exists(old):
            if _exists(new) or _exists(f'{new}.ini'):
                bad.append(f'{new} exists')
            else:
                if ms.get('port') and _test_listen(int(ms['port'])):
                    bad.append(f"{i} mysql :{ms['port']} is up: envy down -Env {i}")
                if _mysqld_running_on(old):
                    bad.append(f'{i} has a mysqld running on {old}')
                if _exists(f'{old}.ini') and _ini_unwritable(_get_raw(f'{old}.ini')):
                    bad.append(f'{old}.ini has text outside the Windows code page')
                mysql_moves.append({'env': i, 'oldDir': old, 'newDir': new, 'oldIni': f'{old}.ini', 'newIni': f'{new}.ini', 'iniBackup': f'{bak}/mysql-{i}.ini'})
    # pokey targets: an explicit lane key (local-docs2) -> <base>-<bird> (the derived <target><k> names need no key; pokey accepts the old ones)
    tg_keys, pk = [], None
    if _exists(pokey_file):
        pk = _read_cfg(pokey_file)
        for n in list(pk.get('targets') or {}):
            m = re.match(r'^(?P<b>.+?)(?P<k>\d+)$', n)
            if m and m.group('b') in pk['targets']:
                tg_keys.append({'from': n, 'to': f"{m.group('b')}-{_bird(birds, int(m.group('k')))}"})
    key_moves = []
    for r in nn_rows:   # lane 1's old id is the env itself
        for ok in (r['bird'], r['old'])[:1 if r['k'] == 1 else 2]:
            if ok in envs and r['id'] not in envs:
                key_moves.append({'from': ok, 'to': r['id']})
                break
    print('rename plan:')
    rows = []
    if nn_rows:
        rows.append(f'{config_file}: localEnv.laneIds nn' + ''.join(', envs.{} -> envs.{}'.format(m['from'], m['to']) for m in key_moves))
    rows += [f"{pokey_file}: target {t['from']} -> {t['to']}" for t in tg_keys]
    rows += [f"{m['oldDir']} -> {m['newDir']} (+ ini rewritten, lane-ready.txt)" for m in mysql_moves]
    rows += [f"{m['from']} -> {m['to']}" for m in moves]
    _show(rows)
    if bad:
        print('REFUSED mysql-base-move -Rename:')
        _show(bad)
        if apply:
            return 1
    if apply and (moves or mysql_moves or tg_keys or nn_rows):
        if _exists(jf):   # a second run would overwrite the journal and the backups: the first moves could not be undone
            _fail(f'REFUSED mysql-base-move -Rename: {jf} is there from an earlier -Apply: -Rename -Rollback undoes it, or move it and {bak} away to keep that rename')
        os.makedirs(bak, exist_ok=True)
        cj = pj = None
        # backups and the journal before the first change: a failed step leaves -Rollback all it needs (it undoes only what happened)
        if nn_rows:
            shutil.copyfile(config_file, f'{bak}/kit.local.json')
            cj = {'file': config_file, 'backup': f'{bak}/kit.local.json'}
        if tg_keys:
            shutil.copyfile(pokey_file, f'{bak}/targets.local.json')
            pj = {'file': pokey_file, 'backup': f'{bak}/targets.local.json'}
        _write_json(jf, {'moves': moves, 'mysql': mysql_moves, 'pokey': pj, 'config': cj})
        for m in moves:
            _move(m['from'], m['to'])
        for m in mysql_moves:
            _move(m['oldDir'], m['newDir'])
            if _exists(m['oldIni']):
                shutil.copyfile(m['oldIni'], m['iniBackup'])
                t = _get_raw(m['oldIni']).replace(m['oldDir'], m['newDir']).replace(m['oldDir'].replace('/', '\\'), m['newDir'].replace('/', '\\'))
                _set_content(m['newIni'], t, INI_ENC, newline=False)
                os.remove(m['oldIni'])
            rd = f"{m['newDir']}/lane-ready.txt"
            if _exists(rd):
                _set_content(rd, _get_raw(rd).replace(m['oldDir'], m['newDir']).replace(m['oldIni'], m['newIni']), newline=False)
        if tg_keys:
            nt = {}
            for n in list(pk['targets']):
                hit = next((t for t in tg_keys if t['from'] == n), None)
                nt[hit['to'] if hit else n] = pk['targets'][n]
            pk['targets'] = nt
            _write_json(pokey_file, pk)
        if nn_rows:   # the config last: the ids, then the keys envy reads them by
            ne = {}
            for n in list(envs):
                hit = next((m for m in key_moves if m['from'] == n), None)
                ne[hit['to'] if hit else n] = envs[n]
            to = {m['from']: m['to'] for m in key_moves}
            for v in ne.values():
                if isinstance(v, dict) and v.get('extends') in to:
                    v['extends'] = to[v['extends']]
            cfg['localEnv']['envs'] = ne
            cfg['localEnv']['laneIds'] = 'nn'
            _write_json(config_file, cfg)
        print(f'renamed {len(moves)} file(s)/dir(s) and {len(mysql_moves)} mysql lane(s); journal {jf} (-Rollback undoes it)')
    elif not apply:
        print('dry run: -Rename -Apply moves them')
    return 0


# ---- sql: the mysql client, MYSQL_PWD only through the child env
def _sql(mysql, port, q, raw=False, env=None):
    r = proc.run_exe(mysql, ['-h', '127.0.0.1', '-P', port, '-u', 'root', '-N', '-B', *(['-r'] if raw else []), '-e', q], timeout=600, env=env)   # param-ok: hang bound
    if r.code:
        _fail(f'mysql :{port}: {" ".join(x for x in (r.out, r.err) if x)}')
    return r.out.splitlines() if r.out else []


def _no_pwd_env():
    e = dict(os.environ)
    e.pop('MYSQL_PWD', None)
    return e


def _apply_copy(*, plan, ini_from, mysql, mysqld, mysqldump, bin, donor_port, verify_port, admin_schema, pool_table):
    """An empty datadir with the lane ini, the donor's accounts, only the kept schemas (mysqldump | mysql), verify, point the pool."""
    tmpl = _get_raw(ini_from).splitlines()
    if _ini_unwritable('\n'.join([*tmpl, *(p['dir'] for p in plan)])):   # refuse before any datadir is removed
        _fail(f'REFUSED mysql-base-move: {ini_from} or a lane dir has text outside the Windows code page')
    exe = '.exe' if IS_WIN else ''
    want = _sql(mysql, donor_port, COUNT_SQL)
    want_names = [w.split('\t')[0].lower() for w in want]
    # the donor's accounts as statements (auth as hex hashes, never a password): the copy answers the same logins and trigger definers
    acct = []
    for u in _sql(mysql, donor_port, "SELECT CONCAT(QUOTE(user), '@', QUOTE(host)) FROM mysql.user WHERE user NOT IN ('mysql.sys','mysql.session','mysql.infoschema')", raw=True):
        acct.append(f'CREATE USER IF NOT EXISTS {u};')
        cu = _sql(mysql, donor_port, f'SET SESSION print_identified_with_as_hex = ON; SHOW CREATE USER {u}', raw=True)
        acct.append(re.sub(r'(?i)^CREATE USER', 'ALTER USER', cu[0] if cu else '') + ';')
        acct += [f'{g};' for g in _sql(mysql, donor_port, f'SHOW GRANTS FOR {u}', raw=True)]
    for p in plan:
        if _exists(p['dir']):
            shutil.rmtree(p['dir'])
        # until lane-ready.txt: a half copy that -Replace may remove (envy never starts it: it waits for lane-ready.txt)
        _set_content(f"{p['dir']}.base-move.txt", f'started {_now_o()}')
        _set_content(p['ini'], os.linesep.join(new_base_ini(tmpl, p['port'], p['dir'])), INI_ENC)
        t0 = time.time()
        print(f"{p['env']}: empty datadir {p['dir']}")
        # spawn detached with hidden window so polled I/O progress can be tracked while initializing
        ip = proc.spawn_hidden([mysqld, f"--defaults-file={p['ini']}", '--initialize-insecure', '--innodb-redo-log-capacity=8M'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, group=False)
        init_mb, until = 0, time.time() + 600
        while ip.poll() is None and time.time() < until:
            init_mb = max(init_mb, _tree_write_mb(ip.pid))
            time.sleep(0.5)
        if ip.poll() is None:
            proc.kill_tree(ip.pid)
            _fail(f"mysqld --initialize-insecure hung for {p['env']} (see {p['dir']}/lane.err)")
        if ip.returncode:
            _fail(f"mysqld --initialize-insecure failed for {p['env']} (exit {ip.returncode}, see {p['dir']}/lane.err)")
        # start on the verify port (the final one may be the donor's) with the load settings; the kept data in own files (droppable)
        pr = proc.spawn_hidden([mysqld, f"--defaults-file={p['ini']}", f'--port={verify_port}', '--sql-mode=NO_ENGINE_SUBSTITUTION', '--innodb-flush-log-at-trx-commit=0', '--skip-log-bin', '--innodb-file-per-table=ON'],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, group=False)
        load_mb = 0
        try:
            until = time.time() + 300
            for _ in range(200):   # bounded: 300 s at 2 s a poll
                if _test_listen(verify_port):
                    break
                if pr.poll() is not None or time.time() > until:
                    _fail(f"mysqld did not start for {p['env']} (see {p['dir']}/lane.err)")
                time.sleep(2)   # param-ok: local poll step
            nopw = _no_pwd_env()   # the new root has no password until the donor's accounts land
            raw = ''.join(_sql(mysql, verify_port, 'SELECT HEX(@@datadir)', env=nopw))   # as text the client turns an ANSI umlaut into '?'
            dd = re.sub(r'/+', '/', bytes.fromhex(raw).decode(INI_ENC, 'replace').replace('\\', '/')).rstrip('/')
            if dd != re.sub(r'/+', '/', p['dir'].replace('\\', '/')).rstrip('/'):
                _fail(f"port {verify_port} serves {dd}, not the new {p['dir']}: nothing loaded")
            r = proc.run_exe(mysql, ['-h', '127.0.0.1', '-P', verify_port, '-u', 'root'], timeout=600, stdin='\n'.join(acct), env=nopw)   # param-ok: hang bound
            if r.code:
                _fail(f"{p['env']}: accounts: {re.sub(r'0x[0-9A-Fa-f]+', '0x<hash>', ' '.join(x for x in (r.out, r.err) if x))}")
            dump_err = f"{p['dir']}.dump.err"
            for s in [s for s in p['keep'] if s.lower() in want_names]:
                # a byte pipe dump -> load (GBs: never held in memory, so Popen, not run_exe)
                with open(dump_err, 'wb') as ef:
                    dp = proc.spawn_hidden([mysqldump, '-h', '127.0.0.1', '-P', str(donor_port), '-u', 'root', '--single-transaction', '--no-tablespaces', '--routines', '--triggers', '--events',
                                           '--hex-blob', '--set-gtid-purged=OFF', '--databases', s], stdout=subprocess.PIPE, stderr=ef, group=False)
                    lp = proc.spawn_hidden([mysql, '-h', '127.0.0.1', '-P', str(verify_port), '-u', 'root', '--init-command=SET unique_checks=0, foreign_key_checks=0, sql_log_bin=0'],
                                          stdin=dp.stdout, stdout=subprocess.DEVNULL, group=False)
                    dp.stdout.close()
                    lp.wait()
                    dp.wait()
                if lp.returncode or dp.returncode or os.path.getsize(dump_err):
                    _fail(f"{p['env']}: copy of {s} failed (load exit {lp.returncode}; dump exit {dp.returncode}: {_get_raw(dump_err)})")
                print(f"{p['env']}: copied {s}")
            got = _sql(mysql, verify_port, COUNT_SQL)
            exp = [w for w in want if w.split('\t')[0].lower() in [s.lower() for s in p['keep']]]
            if '|'.join(got) != '|'.join(exp):
                _fail(f"{p['env']}: table counts differ from the donor:\n donor {', '.join(exp)}\n copy {', '.join(got)}")
            sc = admin_schema.replace('{env}', p['env'])
            if pool_table and p['port'] != donor_port and ' '.join(_sql(mysql, verify_port, f"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='{sc}' AND table_name='{pool_table}'")).strip() == '1':
                _sql(mysql, verify_port, f"UPDATE `{sc}`.`{pool_table}` SET url = REPLACE(url, ':{donor_port}/', ':{p['port']}/') WHERE url LIKE '%:{donor_port}/%'")
                print(f"{sc}.{pool_table} -> :{p['port']}")
            print(f"{p['env']}: verified {len(got)} schemas")
        finally:
            load_mb = _tree_write_mb(pr.pid)
            proc.run_exe(_join(bin, f'mysqladmin{exe}'), ['-h', '127.0.0.1', '-P', verify_port, '-u', 'root', 'shutdown'], timeout=120)   # param-ok: hang bound
            until = time.time() + 120
            while pr.poll() is None and time.time() < until:
                load_mb = max(load_mb, _tree_write_mb(pr.pid))
                time.sleep(0.3)
            if pr.poll() is None:
                proc.kill_tree(pr.pid)
        dir_mb = round(sum(os.path.getsize(os.path.join(a, f)) for a, _, fs in os.walk(p['dir']) for f in fs) / 1048576)
        print(f"{p['env']}: written: initialise ~{init_mb} MB (polled) + load and shutdown ~{load_mb} MB (mysqld file I/O); datadir {dir_mb} MB; {round(time.time() - t0)} s")
        for f in (f"{p['dir']}.base-move.txt", f"{p['dir']}.dump.err"):
            try:
                os.remove(f)
            except OSError:
                pass
        _set_content(f"{p['dir']}/lane-ready.txt", f"copied {_now_o()} from :{donor_port} (mysql-base-move: {', '.join(p['keep'])}); port {p['port']}; ini {p['ini']}")


def _move_search(*, plan, config_file, lanes, birds):
    """Search data off the system drive (the old folders stay as the rollback); copied while that lane's search is down."""
    now = _read_cfg(config_file)
    for p in plan:
        e = ((now.get('localEnv') or {}).get('envs') or {}).get(p['env']) or {}
        sr = next((s for s in _as_list(e.get('services')) if s and _ieq(s.get('name'), 'search') and s.get('start')), None)
        m = re.search(rf'(?i)-Epath\.data=({SYS_DRIVE}[^ ]+)', str(sr['start'])) if sr else None
        if not m:
            continue
        old, sp = m.group(1), sr.get('port')
        lmx = _lanes_max(now['localEnv'].get('envs') or {}, p['env'], now['localEnv'].get('defaults'), unset=3)   # lane 1 = '', lane k = k; unset: 3 as before
        for k in [''] + ([str(n) for n in range(2, lmx + 1)] if lmx >= 2 else []):
            src = old.replace('{lane}', k)
            to = f"{lanes}/search-{p['env']}-{_bird(birds, int(k) if k else 1)}/data"
            if not _exists(src):
                if k == '':
                    print(f"search {p['env']}: no data at {src}, nothing to copy")
                continue
            if _exists(to):
                print(f"search {p['env']}: {to} exists, kept")
                continue
            if k == '' and sp and _test_listen(int(sp)):
                print(f"search {p['env']} is up: stop it, then re-run for its data")
                continue
            rc = proc.run_exe('robocopy', [src, to, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP'], timeout=None)
            if not 0 <= rc.code < 8:   # 8 and up: files not copied
                _fail(f'search data {src} -> {to}: robocopy exit {rc.code} {rc.out[-300:].strip()}; delete {to}, then run again')
            print(f'search data {src} -> {to}')


def main(*, targets: list = None, donor_port: int = 0, lanes='', ini_from='', bin='', service='', verify_port: int = 0, config_file='', admin_schema='',
         registry_table='', pool_table='', only: list = None, config: bool = False, runtime='', pokey_file='', rename: bool = False, rollback: bool = False,
         birds: list = None, ids: Literal['bird', 'nn'] = 'bird', apply: bool = False, replace: bool = False, force: bool = False):
    """Plan or execute MySQL/OpenSearch base data cloning from donor port into per-lane data directories."""
    lanes_given = bool(lanes)
    lanes = (lanes or os.path.join(paths.kit_path('localenv-env'), 'lanes')).replace('\\', '/').rstrip('/')
    if not ini_from:
        hits = sorted(glob.glob(os.path.join(lanes, 'mysql-*.ini')), key=lambda x: os.path.basename(x).lower())
        ini_from = os.path.normpath(hits[0]) if hits else ''
    runtime = runtime or paths.kit_path('runtime')   # CLAUDE_RUNTIME honoured
    from _kit import config as kc
    from _kit.vendors.secret_store import secret_file
    pokey_file = pokey_file or _join(secret_file())   # this kit's, else the main clone's (a worktree has neither)
    config_file = config_file or _join(kc.config_file())
    # org values: args, else localEnv.baseMove (no built-in product, port or service)
    bm = _try_cfg(config_file, 'localEnv', 'baseMove')
    if isinstance(bm, dict):
        if not targets:
            targets = [t for t in _as_list(bm.get('targets')) if t]
        donor_port = donor_port or int(bm.get('donorPort') or 0)
        verify_port = verify_port or int(bm.get('verifyPort') or 0)
        bin = bin or str(bm.get('bin') or '')
        service = service or str(bm.get('service') or '')
        admin_schema = admin_schema or str(bm.get('adminSchema') or '')
        registry_table = registry_table or str(bm.get('registryTable') or '')
        pool_table = pool_table or str(bm.get('poolTable') or '')
    targets = [x for t in (targets or []) for x in str(t).split(',') if x]
    if not bin:
        md = shutil.which('mysqld')
        bin = os.path.dirname(md) if md else ''
    if not birds:
        birds = _try_cfg(config_file, 'pool', 'names')
        birds = _as_list(birds) if birds else []
        if not birds or not birds[0]:
            birds = list(BIRDS)
    exe = '.exe' if IS_WIN else ''
    mysql, mysqld, mysqldump = (_join(bin, t) if bin else t for t in (f'mysql{exe}', f'mysqld{exe}', f'mysqldump{exe}'))
    bad, info = [], []

    if config:
        cfg = _read_cfg(config_file)
        if not targets:
            print('REFUSED mysql-base-move: no targets; pass -Targets <env>:<port>,... or set localEnv.baseMove.targets')
            return 1
        if not donor_port:
            print('REFUSED mysql-base-move: no donor port; pass -DonorPort <port> or set localEnv.baseMove.donorPort')
            return 1
        for c in update_base_move_config(cfg, targets, donor_port, lanes, birds):
            print(f'config: {c}')
        if apply:
            bak = f'{config_file}.bak'   # owner 2026-11-24: <file>.bak (latest) + .bak.prev, no counter or date
            if _exists(bak):
                os.replace(bak, f'{bak}.prev')
            shutil.copyfile(config_file, bak)
            _write_json(config_file, cfg)
            print(f'written: {config_file}')
        else:
            print('dry run: -Config -Apply writes it')
        return 0

    if rename or rollback:
        return _rename(lanes=lanes, runtime=runtime, config_file=config_file, pokey_file=pokey_file, birds=birds, ids=ids, apply=apply, rollback=rollback)

    # ---- checks: binaries, targets, ports, donor, space, schemas per product
    if not bin:
        bad.append('no MySQL bin folder: pass -Bin or set localEnv.baseMove.bin (mysqld is not on PATH)')
    else:
        bad += [f'missing {f}' for f in (mysql, mysqld, mysqldump) if not _exists(f)]
    if not targets:
        bad.append('no targets: pass -Targets <env>:<port>,... or set localEnv.baseMove.targets')
    if not donor_port or not verify_port:
        bad.append('no donor / verify port: pass -DonorPort and -VerifyPort or set localEnv.baseMove.donorPort / verifyPort')
    if not admin_schema or not registry_table:
        bad.append('no kept-schema source: pass -AdminSchema <name, {env} = the env> and -RegistryTable <its table of schema names> or set localEnv.baseMove')
    if not ini_from or not _exists(ini_from):
        bad.append('no template ini: pass -IniFrom <a lane ini>')
    plan = []
    for t in targets:
        m = re.match(r'^(\w+):(\d+)$', t)
        if not m:
            bad.append(f"target '{t}': use <env>:<port>")
            continue
        en, pt = m.group(1), int(m.group(2))
        d = f'{lanes}/mysql-{en}-{_bird(birds, 1)}'
        if _exists(d):
            if not replace:
                bad.append(f'{d} exists: -Replace removes it (only with its lane-ready.txt or {d}.base-move.txt marker)')
            elif not _exists(f'{d}/lane-ready.txt') and not _exists(f'{d}.base-move.txt'):
                bad.append(f'{d} exists without lane-ready.txt: remove it by hand')
        if pt != donor_port and _test_listen(pt):
            bad.append(f'port {pt} is in use')
        plan.append({'env': en, 'port': pt, 'dir': d, 'ini': f'{d}.ini', 'keep': [], 'admin': '', 'mb': 0.0})
    if only and not lanes_given:
        bad.append('-Only is a trial: pass a scratch -Lanes (a partial copy must never look like a base)')
    ports = [p['port'] for p in plan]
    if len(set(ports)) != len(plan):
        bad.append('two targets share a port')
    if verify_port and (verify_port == donor_port or verify_port in ports):
        bad.append(f"-VerifyPort {verify_port} is the donor's or a target's port")
    if verify_port and _test_listen(verify_port):
        bad.append(f'-VerifyPort {verify_port} is in use: the copy loads on it')
    if service:
        st = _service_info(service)
        info.append(f"service {service} : {st or 'not found'}")
    else:
        info.append('service: none named (-Service or localEnv.baseMove.service)')
    donor_up = bool(donor_port) and _test_listen(donor_port)
    if os.environ.get('MYSQL_PWD') and donor_up and admin_schema and registry_table:
        try:
            sizes = {}
            for r in _sql(mysql, donor_port, 'SELECT table_schema, ROUND(SUM(data_length + index_length) / 1048576) FROM information_schema.tables GROUP BY table_schema'):
                k, v = (r.split('\t') + [''])[:2]
                sizes[k.lower()] = float(v)   # a former-shell @{} is case-insensitive
            busy = (_sql(mysql, donor_port, "SELECT COUNT(*) FROM information_schema.processlist WHERE command NOT IN ('Sleep','Daemon') AND id <> CONNECTION_ID()") or [''])[0]
            sleep = (_sql(mysql, donor_port, "SELECT COUNT(*) FROM information_schema.processlist WHERE command = 'Sleep'") or [''])[0]
            for p in plan:
                adm = admin_schema.replace('{env}', p['env'])
                p['admin'] = adm
                p['keep'] = [adm] + _sql(mysql, donor_port, f"SELECT `{registry_name(config_file, p['env'])}` FROM `{adm}`.`{registry_table}`") + ['kit_journal']
                if only:
                    p['keep'] = [s for s in p['keep'] if s.lower() in [o.lower() for o in only]]
                gone = [s for s in p['keep'] if s.lower() not in sizes]
                if not p['keep'] or gone:
                    bad.append(f"{p['env']}: " + (f"kept schemas missing (or without tables) on the donor: {', '.join(gone)}" if gone else 'nothing to keep (-Only matches none of its schemas)'))
                p['mb'] = float(sum(sizes.get(s.lower(), 0) for s in p['keep']))
            # need per target: the kept data x 1.3, the redo (FORCE: 64M), the empty server (~200 MB), the rest of 800 MB a margin
            need = int(round(sum(p['mb'] * 1.3 + 800 for p in plan)))
            free = _free_mb(lanes)
            info.append(f'donor :{donor_port} clients: {busy} running, {sleep} idle; {lanes[0]}: free {free} MB, need {need} MB')
            if free < need:
                bad.append('not enough free space for the copies')
            al = _sql(mysql, donor_port, f'SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ({SYS_SCHEMAS})')
            kept = {s.lower() for p in plan for s in p['keep']}
            orphan = [s for s in al if s.lower() not in kept]
            for p in plan:
                info.append(f"{p['env']} keeps: {', '.join(p['keep'])} ({_num(p['mb'])} MB data + index)")
            if orphan and not only:
                bad.append(f"schemas of no target (would be left on the service only): {', '.join(orphan)}")
            if apply and int(busy) > 0 and not force:
                bad.append(f'{busy} statements running on :{donor_port}: stop the envs first (envy down), or -Force')
        except Exception as e:
            bad.append(f'donor: {getattr(e, "msg", None) or e}')
    else:
        info.append(f"donor :{donor_port} not checked ({'MYSQL_PWD unset' if not os.environ.get('MYSQL_PWD') else 'not listening'})")
        if apply:
            bad.append('-Apply needs MYSQL_PWD and the donor up')

    print('plan:')
    _show([f"{p['env']}: copy its schemas :{donor_port} -> {p['dir']} (empty datadir + mysqldump), ini {p['ini']}, port {p['port']}"
           + (f", {admin_schema.replace('{env}', p['env'])}.{pool_table} -> :{p['port']}" if p['port'] != donor_port and pool_table else '') for p in plan])
    print('checks:')
    _show(info)
    if bad:
        print('REFUSED mysql-base-move:')
        _show(bad)
        if apply:
            return 1

    if apply:
        _apply_copy(plan=plan, ini_from=ini_from, mysql=mysql, mysqld=mysqld, mysqldump=mysqldump, bin=bin, donor_port=donor_port, verify_port=verify_port,
                    admin_schema=admin_schema, pool_table=pool_table)
        if not only:
            _move_search(plan=plan, config_file=config_file, lanes=lanes, birds=birds)
    envs_txt = ', '.join(p['env'] for p in plan)
    print('switch-over (the coordinator, in this order):')
    _show([
        f'1. envy.py down for every env and lane of {envs_txt}: every holder released, nothing writes to the service, lane servers stopped',
        f'2. python -X utf8 lib/mysql_base_move.py -Apply   (copy + verify + search data; marks of :{donor_port} do not carry over)',
        '3. python -X utf8 lib/mysql_base_move.py -Rename -Apply   (lane dirs + inis to bird names; -Rename -Rollback undoes it)',
        f'4. net stop {service} ; sc config {service} start= demand   (rollback: sc config {service} start= auto ; net start {service})' if service
        else '4. stop the OS MySQL service and set it to manual start (none named: -Service)',
        '5. python -X utf8 lib/mysql_base_move.py -Config -Apply   (kit.local.json; envy resolves {bird}), then envy.py envs / doctor',
        '6. ' + ' ; '.join('envy.py up -Env {} -Services mysql'.format(p['env']) for p in plan) + ' ; then seed each (re-marks baseline-<nnnn>)',
        '7. the DB client config: ' + ', '.join('{} port {}'.format(p['env'], p['port']) for p in plan) + '; each answers only while its env runs'])
    return 0


if __name__ == '__main__':
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from _kit import cli, paths, proc
    from _kit.config import BIRDS
    sys.exit(cli.run_verb('mysql-base-move.py', 'mysql-base-move', main, sys.argv[1:], __doc__))
