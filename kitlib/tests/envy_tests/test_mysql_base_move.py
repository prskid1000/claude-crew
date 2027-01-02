"""mysql-base-move: envy/lib/mysql_base_move.py (lane ini, the kit.local.json edit, dry run and refusals, -Rename / -Rollback, -Ids nn),
envy lane ids (laneIds bird / nn), the lane pick, the lane standard rows and lane resync, db_flashback offline parsing (touched slices, CREATE text, inverse ALTER). Usage: python -X utf8 kitlib/tests/kit_tests.py --area mysql-base-move. Exit codes: pytest's (0 pass, 1 a test failed)."""
import glob, itertools, json, os, re, shutil, socket, types
import os.path as osp

import pytest

from _kit import cli
from conftest import SRC
from helpers import entry, get_json, mem_state as _mem_state, set_json

TPL = ['[client]', 'port=3317', '[mysqld]', 'sync_binlog=0', 'innodb_doublewrite=OFF', 'port=3317', 'datadir=D:/x/mysql-docs2', 'innodb_buffer_pool_size=1G',
       'log-bin=binlog', 'slow-query-log=1', 'innodb_flush_log_at_trx_commit=1', 'innodb_file_per_table=1', 'innodb_io_capacity=2000', 'innodb-io-capacity-max=4000',
       'innodb_io_capacity_max=4000', 'innodb-adaptive-flushing=1']


def lane(n):
    return {'name': 'mysql', 'external': False, 'port': n, 'start': '"mysqld" --defaults-file="D:/s/lanes/mysql-shop{lane}.ini"',
            'init': {'cmd': 'python -X utf8 lane.py -Port {port} -Dir "D:/s/lanes/mysql-shop{lane}"', 'creates': 'D:/s/lanes/mysql-shop{lane}/lane-ready.txt'}}


def base_cfg():
    """A base + lane layout like an org's: shop / docs with lanes, an external mysql default, search data on C:."""
    return {'localEnv': {'lanes': {}, 'defaults': {'services': [{'name': 'mysql', 'external': True, 'port': 3306}],
                                                   'db': {'engine': 'mysql', 'port': 3306, 'user': 'root', 'expect': {'innodb_buffer_pool_size': '2G'}}},
                         'envs': {'shop': {'lanes': {'max': 2}, 'services': [{'name': 'api', 'port': 8443}, {'name': 'search', 'port': 9200,
                                           'start': 'os.bat -Epath.data=C:/os/rdata{suffix}{lane} -Epath.logs=C:/os/logs-shop{suffix}{lane}'}],
                                           'env': {'SHOP_DbPort': '{port:mysql}'}},
                                  'shop2': {'services': [lane(3307)]},
                                  'docs': {'lanes': {'max': 2}, 'services': [{'name': 'api', 'port': 5000}, {'name': 'search', 'port': 9201,
                                           'start': 'os.bat -Epath.data=C:/os/rdata{suffix}{lane} -Epath.logs=C:/os/logs-docs{suffix}{lane}'}]},
                                  'docs2': {'services': [lane(3317)]}}}}


@pytest.fixture
def envy_conf(kit_conf, monkeypatch):
    """envy_conf(cfg) -> envy.lib.config with the temp kit's kit.local.json = cfg and envy's resolved localEnv reset."""
    from envy.lib import config as ec

    def put(cfg, sys_drive='C:'):
        kit_conf(cfg)
        monkeypatch.setattr(ec, '_LE', None)
        ec.ENV_ALIAS.clear()
        monkeypatch.setenv('SystemDrive', sys_drive)
        return ec
    return put


def rows(*envs):
    from envy.lib import lane_standard
    return [r['what'] for e in envs for r in lane_standard.get_lane_standard_rows(e)]


def mysql_svc(ec, n):
    return next(s for s in ec.le()['envs'][n]['services'] if s['name'] == 'mysql')


@pytest.fixture(scope='module')
def mk(module_kit):
    """The kit copy mysql_base_move.py runs from, its test home beside it."""
    return module_kit


def mbm(k, *args):
    return entry(k, 'envy', *args, script='lib/mysql_base_move.py')


def test_new_base_ini():
    from envy.lib.mysql_base_move import new_base_ini
    assert ' '.join(new_base_ini(TPL, 3316, 'D:/x/mysql-docs')) == (
        '[client] port=3316 [mysqld] innodb_doublewrite=OFF innodb_flush_log_at_trx_commit=2 general_log=0 slow_query_log=0 innodb_redo_log_capacity=64M '
        'binlog_row_metadata=FULL innodb_file_per_table=OFF innodb_adaptive_flushing=OFF innodb_io_capacity=100 innodb_io_capacity_max=200 sync_binlog=0 '
        'port=3316 datadir=D:/x/mysql-docs innodb_buffer_pool_size=1G log-bin=binlog')


def test_apply_writes_only_what_is_kept(tmp_path, monkeypatch):
    """_apply_copy: a fresh datadir, the kept schema dumped and loaded; never CLONE, DROP DATABASE or a plugin install; a silent dump failure stops it."""
    from envy.lib import mysql_base_move as m
    lane_dir, argvs, sent, dump_rc = str(tmp_path / 'lane1'), [], [], [0]

    def spawn(argv, **_):
        argvs.append(argv)
        if '--initialize-insecure' in argv:
            os.makedirs(lane_dir)
        return types.SimpleNamespace(poll=lambda: 0, returncode=dump_rc[0] if argv[0] == 'mysqldump' else 0, pid=1, stdout=types.SimpleNamespace(close=lambda: None), wait=lambda: 0, kill=lambda: None)

    def sql(mysql, port, q, raw=False, env=None):
        sent.append(q)
        return {m.COUNT_SQL: ['shop\t3'], 'SELECT HEX(@@datadir)': [lane_dir.encode(m.INI_ENC, 'replace').hex()]}.get(q) or (["'app'@'%'"] if 'mysql.user' in q else ['GRANT USAGE ON *.* TO app'])

    monkeypatch.setattr(m.proc, 'spawn_hidden', spawn)
    monkeypatch.setattr(m.proc, 'run_exe', lambda exe, args, **kw: sent.append(kw.get('stdin') or ' '.join(args)) or types.SimpleNamespace(code=0, out='', err=''))
    monkeypatch.setattr(m, '_sql', sql)
    monkeypatch.setattr(m, '_test_listen', lambda port: True)
    monkeypatch.setattr(m, '_tree_write_mb', lambda pid: 0)
    (tmp_path / 'from.ini').write_text('\n'.join(TPL), encoding='utf-8')
    copy = lambda: m._apply_copy(plan=[{'dir': lane_dir, 'ini': str(tmp_path / 'lane1.ini'), 'port': 3318, 'env': 'shop', 'keep': ['shop', 'gone']}], ini_from=str(tmp_path / 'from.ini'),
                                 mysql='mysql', mysqld='mysqld', mysqldump='mysqldump', bin=str(tmp_path), donor_port='3306', verify_port='3399', admin_schema='{env}', pool_table='')
    dump_rc[0] = 2
    with pytest.raises(cli.Stop, match='dump exit 2'):
        copy()
    shutil.rmtree(lane_dir)
    argvs.clear()
    dump_rc[0] = 0
    copy()
    init, serve, dump, load = argvs
    assert '--initialize-insecure' in init and {'--skip-log-bin', '--innodb-file-per-table=ON'} <= set(serve) and load[0] == 'mysql'
    assert {'--single-transaction', '--no-tablespaces', '--routines', '--triggers', '--events'} <= set(dump) and dump[-2:] == ['--databases', 'shop']
    assert not re.search('CLONE LOCAL|DROP DATABASE|INSTALL PLUGIN', ' '.join(sent + [' '.join(a) for a in argvs]), re.I)
    assert osp.isfile(osp.join(lane_dir, 'lane-ready.txt'))
    shutil.rmtree(lane_dir)
    ticks, killed = itertools.count(0, 60), []
    monkeypatch.setattr(m, 'time', types.SimpleNamespace(time=lambda: next(ticks), sleep=lambda s: None))
    monkeypatch.setattr(m.proc, 'kill_tree', killed.append)
    stuck = lambda argv, **kw: types.SimpleNamespace(**{**vars(spawn(argv)), 'pid': 7, 'poll': lambda: None})
    monkeypatch.setattr(m.proc, 'spawn_hidden', lambda argv, **kw: stuck(argv) if '--skip-log-bin' in argv else spawn(argv))
    lane_dir = str(tmp_path / 'lane-\u00fc')
    copy()
    assert killed == [7] and '\u00fc' in (tmp_path / 'lane1.ini').read_text(encoding='mbcs' if os.name == 'nt' else 'utf-8')
    lane_dir = str(tmp_path / 'lane-\u4e00')   # no ANSI code page of a Western Windows holds it
    if os.name == 'nt':
        with pytest.raises(cli.Stop, match='code page'):
            copy()
    cf = tmp_path / 'k.json'   # the kept schemas come from the registry name column envy tenant_cfg reads
    cf.write_text('{"localEnv": {"envs": {"shop": {"tenants": {"registry": {"name": "tenant_name"}}}, "docs": {"tenants": {"name": "x;y"}}},'
                  ' "defaults": {"tenants": {"name": "schema_name"}}}}', encoding='utf-8')
    assert [m.registry_name(str(cf), e) for e in ('shop', 'docs', 'crm')] == ['tenant_name', 'name', 'schema_name']


def test_lane_standard_before(envy_conf):
    cfg = base_cfg()
    cfg['localEnv']['defaults']['db'].update(migrations={'tool': 'flyway'}, rollback='flyway')   # a db value naming the env's migration tool is no command
    envy_conf(cfg)
    before = rows('shop', 'docs')
    assert len(before) == 10, before
    assert len([r for r in before if re.match(r'^service search of (shop|docs): \{suffix\} is no envy placeholder', r)]) == 2
    assert len([r for r in before if 'external' in r]) == 2 and len([r for r in before if 'on the system drive C:' in r]) == 4
    assert len([r for r in before if 'shares path.data' in r]) == 2
    envy_conf(base_cfg(), sys_drive='Q:')   # the drive rule follows the OS system drive: another one flags no C:/ path
    assert not [r for r in rows('docs') if 'system drive' in r]


@pytest.fixture
def edited(envy_conf, monkeypatch):
    """The config edit for shop:3305 + docs:3316 (donor 3306, lanes D:/s/lanes) and baseMove, loaded by envy: (changed rows, cfg, envy config)."""
    from envy.lib import mysql_base_move as m
    monkeypatch.setattr(m, 'SYS_DRIVE', 'C:')
    cfg = base_cfg()
    changed = m.update_base_move_config(cfg, ['shop:3305', 'docs:3316'], 3306, 'D:/s/lanes', m.BIRDS)
    cfg['localEnv']['baseMove'] = {'targets': ['shop:3305', 'docs:3316'], 'donorPort': 3306, 'verifyPort': 3399, 'service': 'MySQL80',
                                   'adminSchema': '{env}_admin', 'registryTable': 'reg', 'poolTable': 'db_pool'}
    return changed, cfg, envy_conf(cfg)


def test_config_edit_ports(edited, envy_conf):
    from envy.lib import lane_standard
    _, cfg, ec = edited
    E = ec.le()['envs']
    got = {n: (mysql_svc(ec, n)['port'], E[n]['db']['port']) for n in ('shop-falcon', 'docs-falcon', 'shop-kestrel', 'docs-kestrel')}
    assert got == {'shop-falcon': (3305, 3305), 'docs-falcon': (3316, 3316), 'shop-kestrel': (3307, 3307), 'docs-kestrel': (3317, 3317)}
    assert mysql_svc(ec, 'shop-falcon')['external'] is False and lane_standard.test_port_clash() == []
    assert '-DonorPort 3316' in mysql_svc(ec, 'docs-kestrel')['init']['cmd']
    assert '-Port {port} -DonorPort 3306 -Dir "D:/s/lanes/mysql-docs-falcon"' in mysql_svc(ec, 'docs-falcon')['init']['cmd']
    assert E['docs-falcon']['db']['expect']['innodb_buffer_pool_size'] == '1G' and re.search(r'mysql-docs-falcon\.ini', mysql_svc(ec, 'docs-falcon')['start'])
    cfg['localEnv']['envs']['docs']['lanes']['max'] = 3   # a lane added after the move, no override: it would copy lane 1's source (:3306)
    ec = envy_conf(cfg)
    err = lane_standard.get_svc_config_error('docs-osprey', mysql_svc(ec, 'docs-osprey'))
    assert err and "lane 3 of docs inherits lane 1's init" in err and 'like docs-kestrel' in err and 'no retry' in err, err
    assert lane_standard.get_svc_config_error('docs-kestrel', mysql_svc(ec, 'docs-kestrel')) is None
    assert lane_standard.get_svc_config_error('docs-falcon', mysql_svc(ec, 'docs-falcon')) is None
    next(s for s in cfg['localEnv']['envs']['docs-kestrel']['services'] if s['name'] == 'mysql')['init'] = {'timeoutSec': 3600}   # a timeout-only override is no own source
    ec = envy_conf(cfg)
    assert lane_standard.get_svc_config_error('docs-osprey', mysql_svc(ec, 'docs-osprey')) is None


def test_config_edit_rows_and_after(edited):
    changed, cfg, ec = edited
    assert len(changed) == 9, changed
    assert 'D:/s/lanes' in cfg['storage']['watch']
    assert rows('shop-falcon', 'docs-falcon', 'shop-kestrel', 'docs-kestrel') == []
    search = next(s for s in ec.le()['envs']['shop-falcon']['services'] if s['name'] == 'search')
    assert search['start'] == 'os.bat -Epath.data=D:/s/lanes/search-shop-falcon/data -Epath.logs=D:/s/lanes/search-shop-falcon/logs'


@pytest.fixture(scope='module')
def moved(mk):
    """The edited config file (as test_config_edit writes it) and a lanes dir with an existing target dir + a template ini."""
    from envy.lib import mysql_base_move as m
    kd = osp.dirname(mk)
    cfg = base_cfg()
    saved = m.SYS_DRIVE
    m.SYS_DRIVE = 'C:'
    try:
        m.update_base_move_config(cfg, ['shop:3305', 'docs:3316'], 3306, 'D:/s/lanes', m.BIRDS)
    finally:
        m.SYS_DRIVE = saved
    cfg['localEnv']['baseMove'] = {'targets': ['shop:3305', 'docs:3316'], 'donorPort': 3306, 'verifyPort': 3399, 'service': 'MySQL80',
                                   'adminSchema': '{env}_admin', 'registryTable': 'reg', 'poolTable': 'db_pool'}
    cf = set_json(osp.join(kd, 'cfg.local.json'), cfg)
    ld = osp.join(kd, 'lanes').replace('\\', '/')
    os.makedirs(f'{ld}/mysql-shop-falcon', exist_ok=True)
    with open(f'{ld}/mysql-docs2.ini', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(TPL))
    return kd, cf, ld


@pytest.mark.real
def test_config_apply_backup(mk, moved):
    kd, cf, _ = moved
    cc = osp.join(kd, 'cfg-copy.json')
    with open(cf, encoding='utf-8') as a, open(cc, 'w', encoding='utf-8') as b:
        b.write(a.read())
    r = mbm(mk, '-Config', '-Apply', '-ConfigFile', cc)
    assert 'written:' in r.out and osp.isfile(cc + '.bak') and not glob.glob(cc + '.bak-*'), r.out


@pytest.mark.smoke
@pytest.mark.real   # the area's smoke: envy's mysql_base_move.py as a child process
def test_dry_run(mk, moved):
    _, cf, ld = moved
    out = mbm(mk, '-Lanes', ld, '-Bin', ld, '-ConfigFile', cf).out
    assert 'shop: copy its schemas :3306 ->' in out and re.search(r'\w+_admin\.db_pool -> :3316', out) and 'mysql-shop-falcon exists' in out, out
    assert re.search(r'missing .*mysqld(\.exe)?', out) and 'net stop MySQL80' in out
    assert not osp.exists(f'{ld}/mysql-docs') and not osp.exists(f'{ld}/mysql-docs.ini')


@pytest.mark.real
def test_apply_and_only_refused(mk, moved):
    _, cf, ld = moved
    assert mbm(mk, '-Lanes', ld, '-Bin', ld, '-ConfigFile', cf, '-Apply').returncode == 1
    assert '-Only is a trial: pass a scratch -Lanes' in mbm(mk, '-Bin', ld, '-ConfigFile', cf, '-IniFrom', f'{ld}/mysql-docs2.ini', '-Only', 'testtenant').out


@pytest.mark.real
def test_no_basemove_config(mk, moved):
    kd, _, ld = moved
    c0 = set_json(osp.join(kd, 'bare.local.json'), {})
    bare = mbm(mk, '-Lanes', ld, '-Bin', ld, '-ConfigFile', c0).out
    for want in ('no targets: pass -Targets', 'no donor / verify port', 'no kept-schema source', 'service: none named'):
        assert want in bare, bare
    assert not re.search('MySQL80|shop:|docs:', bare)
    r = mbm(mk, '-Config', '-ConfigFile', c0)
    assert 'REFUSED mysql-base-move: no targets' in r.out and r.returncode == 1


def test_lane_ids_bird(envy_conf, capsys):
    from envy.lib import kitlib, verbs
    ec = envy_conf({'localEnv': {'laneIds': 'bird', 'envs': {'shop': {'lanes': {'max': 3}, 'services': [{'name': 'api', 'port': 8443}], 'env': {'P': '{port:api}'}},
                                                             'shop2': {'env': {'OLDKEY': 'yes'}}, 'shop-osprey': {'env': {'NEWKEY': 'yes'}}}}})
    ids = ec.env_names()
    assert ids == ['shop-falcon', 'shop-kestrel', 'shop-osprey']
    assert [ec.get_env_cfg(i)['services'][0]['port'] for i in ids] == [8443, 8543, 8643] and [ec.get_env_cfg(i)['lane'] for i in ids] == [1, 2, 3]
    E = ec.le()['envs']
    assert E['shop-kestrel']['env']['OLDKEY'] == 'yes' and E['shop-osprey']['env']['NEWKEY'] == 'yes'
    capsys.readouterr()
    ec.get_env_cfg('shop2')
    assert len([l for l in capsys.readouterr().err.splitlines() if 'old lane id' in l]) == 1
    assert ec.resolve_env_alias('shop') == 'shop-falcon'
    assert kitlib.pool_label('env', 'shop-kestrel') == 'shop·Kestrel' and kitlib.lane_slug('shop-osprey') == 'shop-osprey'
    assert verbs.wt_pool.lane_names() == ['shop-falcon', 'shop-kestrel', 'shop-osprey']
    assert rows('shop-falcon')[0].startswith('lane standard: old lane id envs.shop2')


def test_lane_ids_nn(envy_conf, capsys, tmp_path):
    ec = envy_conf({'localEnv': {'laneIds': 'nn', 'envs': {'shop': {'lanes': {'max': 3}, 'services': [{'name': 'api', 'port': 8443}]},
                                                           'shop-falcon': {'env': {'BK': 'one'}}, 'shop-kestrel': {'env': {'BK': 'yes'}}, 'desk': {'services': [{'name': 'api', 'port': 9443}]}}}})
    ids = ec.env_names()
    assert ids == ['lane-01', 'lane-02', 'lane-03', 'lane-11']
    assert [ec.get_env_cfg(i)['services'][0]['port'] for i in ids] == [8443, 8543, 8643, 9443]
    assert ec.le()['envs']['lane-02']['env']['BK'] == 'yes'
    assert (ec.resolve_env_alias('shop-kestrel'), ec.resolve_env_alias('desk')) == ('lane-02', 'lane-11')
    capsys.readouterr()
    ec.get_env_cfg('shop2')
    assert len([l for l in capsys.readouterr().err.splitlines() if 'old lane id' in l]) == 1
    got = [r for r in rows('lane-01') if 'old lane id' in r]
    assert len(got) == 2 and all(any(f'envs.{k}: rename the key to {i} ' in r for r in got) for k, i in (('shop-falcon', 'lane-01'), ('shop-kestrel', 'lane-02'))), got   # the env itself is no old id
    from envy.lib import mysql_base_move as m   # -Rename counts lanes as envy does: own, extends, defaults
    envs = {'shop': {'extends': 'base'}, 'base': {'lanes': {'max': 2}}, 'desk': {}}
    assert m.lane_ids(envs, {'lanes': {'max': 3}}) == ['shop', 'shop2', 'base', 'base2', 'desk', 'desk2', 'desk3']
    with pytest.raises(m.cli.Stop, match='at most 9'):   # lane-<10i+k> would repeat across base envs
        m.nn_pairs({'shop': {'lanes': {'max': 10}}, 'desk': {}}, ['falcon'])
    assert m._free_mb(str(tmp_path / 'not' / 'yet')) > 0   # the nearest existing folder's disk


def test_no_old_lane_ids():
    files = [f for f in glob.glob(osp.join(SRC, 'kitlib', 'envy', '**', '*.py'), recursive=True) if osp.basename(f) != 'mysql_base_move.py']
    files += glob.glob(osp.join(SRC, 'kitlib', 'bossy', '**', 'localenv*.py'), recursive=True)
    rx = re.compile(r'["\'/\-](shop|docs)[2-9]\b|\b(shop|docs)[2-9][-/.\\"\']')
    old = []
    for f in files:
        with open(f, encoding='utf-8') as fh:
            old += [f'{osp.basename(f)}:{i}' for i, l in enumerate(fh, 1) if rx.search(l) and not l.lstrip().startswith('#')]
    assert not old, old


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def write(p, text='x'):
    os.makedirs(osp.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as fh:
        fh.write(text)


def target_keys(pf):
    return ','.join(get_json(pf)['targets'])


@pytest.fixture(scope='module')
def ren(mk):
    """The -Rename layout: an old-id lane (shop2) with its mysql dir + ini, state, run dir, cmd, log and lane env file; pokey targets."""
    kd = osp.join(osp.dirname(mk), 'ren')
    p = free_port()   # a live lane on its port refuses the rename
    rt, ln = f'{kd}/rt'.replace('\\', '/'), f'{kd}/st/lanes'.replace('\\', '/')
    wl, lg = f'{rt}/work/localenv', f'{rt}/logs/localenv'
    for d in (f'{ln}/mysql-shop2', f'{wl}/run/shop2/api', lg, f'{wl}/tmp'):
        os.makedirs(d, exist_ok=True)
    write(f'{ln}/mysql-shop2.ini', f'datadir={ln}/mysql-shop2\nport={p}')
    write(f'{ln}/mysql-shop2/lane-ready.txt', f'cloned; ini {ln}/mysql-shop2.ini')
    write(f'{wl}/shop2.json', '{}')
    write(f'{wl}/run/shop2-api.cmd')
    write(f'{lg}/shop2-api.log')
    write(f'{kd}/st/shop2.env', 'A=1')
    write(f'{kd}/st/shop.env', 'A=1')
    rc = set_json(f'{kd}/rename.json', {'localEnv': {'envs': {'shop': {'lanes': {'max': 2}, 'services': [{'name': 'api'}]},
                                                              'shop2': {'services': [{'name': 'mysql', 'port': p, 'start': 'mysqld --defaults-file=x'}]}}}})
    pf = set_json(f'{kd}/targets.local.json', {'targets': {'local-shop': {'api': 'http://x:8443'}, 'local-shop2': {'api': 'http://x:8543'}, 'other': {'api': 'y'}}})
    a = ['-Lanes', ln, '-Runtime', rt, '-PokeyFile', pf]
    return {'kd': kd, 'p': p, 'ln': ln, 'wl': wl, 'lg': lg, 'rc': rc, 'pf': pf, 'a': a, 'before': target_keys(pf)}


@pytest.mark.real
def test_rename_apply_rollback(mk, ren):
    R = ren
    ln, wl, lg, kd = R['ln'], R['wl'], R['lg'], R['kd']
    rn = mbm(mk, '-Rename', *R['a'], '-ConfigFile', R['rc']).out
    for rx in (r'mysql-shop2 -> .*mysql-shop-kestrel', r'shop-kestrel\.json', r'shop-kestrel-api\.cmd', r'shop-kestrel-api\.log', r'shop-kestrel\.env'):
        assert re.search(rx, rn), (rx, rn)
    assert osp.exists(f'{ln}/mysql-shop2') and not osp.exists(f'{wl}/shop-kestrel.json')
    write(f'{ln}/rename-journal.json', '{"moves": []}')   # an earlier run's journal is never overwritten
    r = mbm(mk, '-Rename', '-Apply', *R['a'], '-ConfigFile', R['rc'])
    assert r.returncode and 'rename-journal.json is there' in r.out and osp.exists(f'{ln}/mysql-shop2') and get_json(f'{ln}/rename-journal.json') == {'moves': []}, r.out
    os.remove(f'{ln}/rename-journal.json')
    r = mbm(mk, '-Rename', '-Apply', *R['a'], '-ConfigFile', R['rc'])
    assert target_keys(R['pf']) == R['before'].replace('local-shop2', 'local-shop-kestrel'), r.out
    with open(f'{ln}/mysql-shop-kestrel.ini', encoding='utf-8') as fh:
        assert re.search(r'datadir=.*mysql-shop-kestrel', fh.read())
    with open(f'{ln}/mysql-shop-kestrel/lane-ready.txt', encoding='utf-8') as fh:
        assert 'mysql-shop-kestrel.ini' in fh.read()
    for p in (f'{wl}/shop-kestrel.json', f'{wl}/run/shop-kestrel/api', f'{wl}/run/shop-kestrel-api.cmd', f'{lg}/shop-kestrel-api.log', f'{kd}/st/shop-kestrel.env',
              f'{kd}/st/shop.env'):
        assert osp.exists(p), p
    assert not osp.exists(f'{ln}/mysql-shop2')
    mbm(mk, '-Rename', '-Rollback', *R['a'], '-ConfigFile', R['rc'])
    assert target_keys(R['pf']) == R['before']


@pytest.mark.real
def test_rename_rerun_bird(mk, ren):
    R = ren
    ln, wl, lg, kd = R['ln'], R['wl'], R['lg'], R['kd']
    rb = set_json(f'{kd}/rename-bird.json', {'localEnv': {'laneIds': 'bird', 'envs': {'shop': {'lanes': {'max': 2}, 'services': [{'name': 'api'}]},
                                                                                       'shop-kestrel': {'services': [{'name': 'mysql', 'port': R['p'], 'start': 'x'}]}}}})
    r = mbm(mk, '-Rename', *R['a'], '-ConfigFile', rb)
    assert r.returncode == 0 and not re.search('null array|kestrel-falcon|falcon-falcon|Traceback', r.out), r.out
    assert osp.exists(f'{ln}/mysql-shop2/lane-ready.txt')
    with open(f'{ln}/mysql-shop2.ini', encoding='utf-8') as fh:
        assert re.search(r'datadir=.*mysql-shop2', fh.read())
    for p in (f'{wl}/shop2.json', f'{wl}/run/shop2-api.cmd', f'{lg}/shop2-api.log', f'{kd}/st/shop2.env'):
        assert osp.exists(p), p
    assert not osp.exists(f'{wl}/shop-kestrel.json')


@pytest.fixture(scope='module')
def nn(mk, ren):
    """Bird-named files of the nn rename (shop-kestrel, desk-falcon) and its bird config."""
    R = ren
    ln, wl, lg, kd = R['ln'], R['wl'], R['lg'], R['kd']
    os.makedirs(f'{ln}/mysql-shop-kestrel', exist_ok=True)
    for f in (f'{wl}/shop-kestrel.json', f'{wl}/desk-falcon.json', f'{wl}/run/shop-kestrel-api.cmd', f'{lg}/shop-kestrel-api.log', f'{kd}/st/shop-kestrel.env'):
        write(f)
    return set_json(f'{kd}/rename-nn.json', {'localEnv': {'laneIds': 'bird', 'envs': {'shop': {'lanes': {'max': 2}}, 'shop-falcon': {'env': {'K': '1'}}, 'shop-kestrel': {'env': {'K': 'v'}},
                                                                                       'desk': {'lanes': {'max': 1}}}}})


@pytest.mark.real
def test_rename_ids_nn(mk, ren, nn, kit_conf):
    from envy.lib import verbs
    R = ren
    ln, wl, lg, kd = R['ln'], R['wl'], R['lg'], R['kd']
    dry = mbm(mk, '-Rename', '-Ids', 'nn', *R['a'], '-ConfigFile', nn).out
    assert re.search(r'laneIds nn, envs\.shop-falcon -> envs\.lane-01, envs\.shop-kestrel -> envs\.lane-02', dry) and re.search(r'shop-kestrel\.json -> .*lane-02\.json', dry), dry
    mbm(mk, '-Rename', '-Ids', 'nn', '-Apply', *R['a'], '-ConfigFile', nn)
    for p in (f'{wl}/lane-02.json', f'{wl}/lane-11.json', f'{wl}/run/lane-02-api.cmd', f'{lg}/lane-02-api.log', f'{kd}/st/lane-02.env', f'{ln}/mysql-shop-kestrel'):
        assert osp.exists(p), p
    cfg = get_json(nn)
    assert cfg['localEnv']['laneIds'] == 'nn' and cfg['localEnv']['envs']['lane-02']['env']['K'] == 'v' and cfg['localEnv']['envs']['lane-01']['env']['K'] == '1' and 'shop' in cfg['localEnv']['envs']
    kit_conf(cfg)
    assert verbs.wt_pool.lane_names() == ['lane-01', 'lane-02', 'lane-11']
    mbm(mk, '-Rename', '-Rollback', *R['a'], '-ConfigFile', nn)
    assert osp.exists(f'{wl}/shop-kestrel.json') and osp.exists(f'{wl}/desk-falcon.json') and not osp.exists(f'{wl}/lane-02.json')
    assert get_json(nn)['localEnv']['laneIds'] == 'bird'


@pytest.mark.skipif(os.name != 'nt', reason='never here: an open file blocks a move only on Windows')
@pytest.mark.real
def test_rename_fails_midway(mk, ren, nn):
    R = ren
    wl, lg, ln = R['wl'], R['lg'], R['ln']
    with open(f'{lg}/shop-kestrel-api.log', 'a', encoding='utf-8'):   # a locked log: the move throws midway
        r = mbm(mk, '-Rename', '-Ids', 'nn', '-Apply', *R['a'], '-ConfigFile', nn)
    mid = osp.exists(f'{wl}/lane-02.json') and osp.exists(f'{ln}/rename-journal.json') and get_json(nn)['localEnv']['laneIds'] == 'bird'
    mbm(mk, '-Rename', '-Rollback', *R['a'], '-ConfigFile', nn)
    assert r.returncode != 0 and mid, r.out
    assert osp.exists(f'{wl}/shop-kestrel.json') and not osp.exists(f'{wl}/lane-02.json')


def test_flashback_slices_and_inverse(tmp_path):
    """touched slices a renamed and a nested dropColumn column (XML, YAML); a COMMENT ')' does not end the column list; a renamed
    column goes back by CHANGE, a pair no slice proves is a fallback; CREATE DATABASE .. CHARACTER SET (mysqldump form too) names
    the database."""
    from envy.adapters.db_flashback import bare, body_end, ddl_of, holds, inverse_alter, parts, resolve, structure_cmd, touched_cmd
    from envy.lib.shared_builds import _emptied_at
    sql, xml, yml = tmp_path / 'm.sql', tmp_path / 'c.xml', tmp_path / 'e.yaml'
    sql.write_text('ALTER TABLE a RENAME COLUMN note TO memo;\nALTER TABLE b RENAME TO b2;')
    xml.write_text('<changeSet id="1" author="t"><dropColumn tableName="c"><column name="x"/><column name="y"/></dropColumn>'
                   '<renameColumn tableName="d" oldColumnName="old" newColumnName="new" columnDataType="int"/></changeSet>')
    yml.write_text('- changeSet:\n    changes:\n    - dropColumn:\n        tableName: e\n        columns:\n        - column:\n            name: p\n'
                   '        - column:\n            name: r\n    - dropTable:\n        tableName: f\n')
    js = tmp_path / 'g.json'   # a JSON changelog: the same changes (KA8-29f)
    js.write_text(json.dumps({'databaseChangeLog': [{'changeSet': {'changes': [{'dropColumn': {'tableName': 'g', 'columns': [{'column': {'name': 'q'}}]}}, {'sql': {'sql': 'DROP TABLE h'}}],
                                                                   'rollback': [{'dropTable': {'tableName': 'z'}}]}}]}))
    got = {i['table']: i['columns'] for i in touched_cmd(types.SimpleNamespace(files=f'{sql},{xml},{yml},{js}'))['items']}
    assert got == {'a': ['note'], 'b': [], 'b2': [], 'c': ['x', 'y'], 'd': ['old'], 'e': ['p', 'r'], 'f': [], 'g': ['q'], 'h': []}
    old = "CREATE TABLE `a` (\n  `id` int NOT NULL,\n  `note` text,\n  `k` int\n) ENGINE=InnoDB COMMENT='a (b) c'"
    assert list(parts(old)[0]) == ['id', 'note', 'k'] and old[body_end(old):] == ") ENGINE=InnoDB COMMENT='a (b) c'"
    cur = old.replace('`note`', '`memo`').replace('  `k` int\n', '  `k` int,\n  `z` int\n')
    assert inverse_alter('s', 'a', cur, old)[0] == ['ALTER TABLE `s`.`a` CHANGE COLUMN `memo` `note` text;', 'ALTER TABLE `s`.`a` DROP COLUMN `z`;']
    text = 'CREATE TABLE `a` (\n  `id` int NOT NULL AUTO_INCREMENT,\n  `v` text,\n  `w` text,\n  PRIMARY KEY (`id`){}\n) ENGINE=InnoDB'
    plain = text.format('').replace(' AUTO_INCREMENT', '').replace(',\n  PRIMARY KEY (`id`)', '')
    assert inverse_alter('s', 'a', plain, text.format(',\n  FULLTEXT KEY `f` (`v`),\n  FULLTEXT KEY `g` (`w`)'))[0] == [   # one ALTER for the key, one FULLTEXT in each
        'ALTER TABLE `s`.`a` MODIFY COLUMN `id` int NOT NULL AUTO_INCREMENT, ADD PRIMARY KEY (`id`), ADD FULLTEXT KEY `f` (`v`);', 'ALTER TABLE `s`.`a` ADD FULLTEXT KEY `g` (`w`);']
    (tmp_path / 'index.json').write_text(json.dumps({'items': [{'schema': 's', 'table': 'a', 'kind': 'column', 'create': old, 'columns': {}, 'rows': '', 'pk': [], 'noPk': False}], 'tz': '+00:00'}))
    res = structure_cmd(types.SimpleNamespace(dir=str(tmp_path), tables='s.a', emptied='', apply=False), types.SimpleNamespace(create=lambda s, t, tz: cur))
    assert res['fallback'] == [{'table': 's.a', 'why': 'memo -> note paired by definition only: no slice proves a rename'}]   # a drop + add may look the same
    assert res['fallback'] and structure_cmd(types.SimpleNamespace(dir=str(tmp_path), tables='s.a,s.gone', emptied='', apply=False),
                                             types.SimpleNamespace(create=lambda s, t, tz: old))['fallback'] == [{'table': 's.gone', 'why': 'its slice is not in the index of this mark'}]
    res = structure_cmd(types.SimpleNamespace(dir=str(tmp_path), tables='s.a', emptied='', apply=False), types.SimpleNamespace(create=lambda s, t, tz: old.replace(',\n  `k` int\n', '\n')))
    assert res['fallback'] == [{'table': 's.a', 'why': 'column k was dropped after the mark and no slice kept its values'}]
    idx, zones = json.loads((tmp_path / 'index.json').read_text()), []
    (tmp_path / 'index.json').write_text(json.dumps({'items': idx['items']}))   # made before the slices were read as UTC: back in the server's zone
    structure_cmd(types.SimpleNamespace(dir=str(tmp_path), tables='s.a', emptied='', apply=False), types.SimpleNamespace(create=lambda s, t, tz: zones.append(tz) or old, rows=lambda q: [['SYSTEM']]))
    assert zones == ['SYSTEM']
    part = lambda sql: [(d['schema'], d['table'], d['kind']) for d in ddl_of(sql, 's')]   # rows that go with no row event
    assert part('ALTER TABLE a TRUNCATE PARTITION p0') == part('ALTER TABLE a DROP PARTITION p0') == part('ALTER TABLE a DISCARD TABLESPACE') == [('s', 'a', 'truncate')]
    assert part('ALTER TABLE a EXCHANGE PARTITION p0 WITH TABLE x.b') == [('s', 'a', 'truncate'), ('x', 'b', 'truncate')] and part('ALTER TABLE a DROP COLUMN c')[0][2] == 'alter'
    assert part('TRUNCATE TABLE `ten-a`.`my-t`') == [('ten-a', 'my-t', 'truncate')] and part('TRUNCATE `x` . `b`') == [('x', 'b', 'truncate')]   # quoted names whole
    assert ddl_of('ALTER TABLE a RENAME TO `x-1`.`b 2`, ADD c int', 's')[0]['to'] == 'x-1.b 2' and part('CREATE INDEX `i 1` ON `a-b` (c)') == [('s', 'a-b', 'alter')]
    assert bare('-- c /* x */\nDROP DATABASE `a#b` # y') == 'DROP DATABASE `a#b`' and bare('/*!50003 CREATE*/ VIEW v') == '/*!50003 CREATE*/ VIEW v'
    assert part('-- 1: names\n# x\n/* y */ ALTER TABLE t ADD c int') == [('s', 't', 'alter')] and part('DROP TABLE a, -- old\n b') == [('s', 'a', 'drop'), ('s', 'b', 'drop')]
    kinds = lambda t, f: {i['table']: i['kind'] for i in [(tmp_path / f).write_text(t), touched_cmd(types.SimpleNamespace(files=str(tmp_path / f)))][1]['items']}   # rows kept of a table renamed away, then dropped or replaced
    assert kinds('RENAME TABLE a TO a_old; CREATE TABLE a (id int); DROP TABLE a_old', 'r.sql')['a'] == 'table' and kinds('RENAME TABLE a TO b', 'r.sql')['a'] == 'create'
    assert kinds('<renameTable oldTableName="a" newTableName="b"/><dropTable tableName="b"/>', 'r.xml')['a'] == 'table'
    assert kinds('[{"renameTable": {"oldTableName": "a", "newTableName": "b"}}, {"dropTable": {"tableName": "b"}}]', 'r.json')['a'] == 'table'
    assert part("ALTER TABLE a MODIFY v int COMMENT 'used to rename files, folders'") == part('ALTER TABLE a DROP COLUMN `rename x,`') == part('ALTER TABLE a DROP COLUMN v /* rename x, */, COMMENT "rename it, soon"') == [('s', 'a', 'alter')]
    assert kinds('RENAME TABLE a TO a_old; CREATE TABLE a (id int)', 'k.sql')['a'] == 'table'   # replaced, the old one kept
    assert kinds("ALTER TABLE a COMMENT 'x; y', DROP COLUMN v", 'k.sql')['a'] == 'column'
    for x in ('a ADD c int DEFAULT &#39;x&#39;; ALTER TABLE a DROP COLUMN v;', 'a COMMENT &apos;x&apos;, DROP COLUMN v;', 'a <!-- the; old --> DROP COLUMN v;', 'a <![CDATA[DROP COLUMN v]]>'):
        assert kinds(f'<changeSet id="1"><sql>ALTER TABLE {x}</sql></changeSet>', 'k.xml')['a'] == 'column', x
    cd = "<![CDATA[ALTER TABLE a COMMENT 'i&#39;s', DROP COLUMN v; ALTER TABLE a COMMENT 'a';]]>"   # XML decodes nothing in there, nor in a JSON text
    assert kinds(f'<changeSet id="1"><sql>{cd}</sql></changeSet>', 'k.xml')['a'] == kinds(json.dumps([{'sql': {'sql': cd[9:-3]}}]), 'k.json')['a'] == 'column'
    assert kinds('<changeSet id="1"><sql><!-- old: <![CDATA[x]]> --> ALTER TABLE a DROP COLUMN v;</sql></changeSet>', 'k.xml')['a'] == 'column'
    assert kinds('CREATE PROCEDURE p() BEGIN ALTER TABLE a DROP COLUMN v; ALTER TABLE a ADD COLUMN v int; END; CALL p()', 'k.sql')['a'] == 'column'
    for x in ('RENAME TABLE a TO b; ALTER TABLE b DROP COLUMN v; RENAME TABLE b TO a', 'RENAME TABLE a TO b; RENAME TABLE b TO a; ALTER TABLE a DROP COLUMN v',   # renamed back, by any way: its columns are kept
              'RENAME TABLE a TO b; RENAME TABLE b TO c; ALTER TABLE c DROP COLUMN v; ALTER TABLE c RENAME TO b'):
        (tmp_path / 'k.sql').write_text(x)
        assert touched_cmd(types.SimpleNamespace(files=str(tmp_path / 'k.sql')))['items'][0]['columns'] == ['v'], x
    ops = lambda sql: ddl_of(sql, 's')[0]['cols']
    (tmp_path / 'pk.sql').write_text('ALTER TABLE a ADD PRIMARY KEY (id)')
    assert ops('ALTER TABLE a DROP COLUMN a$b, MODIFY f int UNSIGNED, MODIFY g varchar(9) CHARSET latin1') == [('a$b', '', ''), ('f', 'f', 'int unsigned'), ('g', 'g', 'varchar(9) ?')]
    for x in ('COLLATE latin1_bin', "CHAR SET 'latin1'", 'ASCII', 'BINARY', 'ZEROFILL', '/*!40101 CHARSET latin1 */', "DEFAULT 'a' CHARSET utf8", 'DEFAULT (concat(1, 2)) ASCII', '/* a */ CHARSET latin1 /* b */', ' ' * 60 + 'ASCII'):   # no word that may cut a value is passed over
        assert ops(f'ALTER TABLE a MODIFY f varchar(9) {x}')[0][2][-1] == '?', x
    for x in ("COLLATE utf8mb4_bin COMMENT 'a, charset x'", "CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL DEFAULT 'it''s' AFTER `b c`", 'DEFAULT NULL FIRST, ALGORITHM=INPLACE', '/* ascii, */ COMMENT "x, y"'):
        assert ops(f'ALTER TABLE a MODIFY f varchar(9) {x}')[0][2] == 'varchar(9)', x
    assert ops('ALTER TABLE a MODIFY f datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3)')[0][2] == 'datetime(3) not null'
    assert ops("ALTER TABLE a MODIFY f enum('a)','b') NOT NULL COMMENT 'not null'")[0][2] == "enum('a)','b') not null" and holds('int', 'int not null') and not holds('int', 'int not null', True)
    assert [o[2] for o in ops('ALTER TABLE a MODIFY f int KEY, MODIFY g int PRIMARY KEY, MODIFY h int UNIQUE KEY, MODIFY i int AUTO_INCREMENT')] == ['int not null', 'int not null', 'int', 'int not null auto_increment']
    assert ops('ALTER TABLE a MODIFY`v`int, MODIFY s timestamp, ADD PRIMARY KEY (`v`, w)') == [('v', 'v', 'int not null'), ('s', 's', 'timestamp not null'), ('w', 'w', ' not null')]
    assert ops('ALTER TABLE a DROP COLUMN v, CHANGE x y int, ADD COLUMN v int, ADD COLUMN x int, ADD PRIMARY KEY (v, x)') == [('v', '', ''), ('x', 'y', 'int')]   # the key is on the new ones
    assert [i['columns'] for i in touched_cmd(types.SimpleNamespace(files=str(tmp_path / 'pk.sql')))['items']] == [['id key ']]
    (tmp_path / 'pk.sql').write_text('ALTER TABLE a RENAME COLUMN v TO w, DROP COLUMN `api key`, ADD PRIMARY KEY (id, w)')
    assert [i['columns'] for i in touched_cmd(types.SimpleNamespace(files=str(tmp_path / 'pk.sql')))['items']] == [['api key', 'id key ', 'v']]   # a rename needs its slice, a real name is no mark
    assert ops('ALTER TABLE a ADD PRIMARY KEY (`v`(5), w DESC)') == [('v', 'v', ' not null'), ('w', 'w', ' not null')]
    assert holds('varchar(9)', ' not null') and not holds('varchar(9)', ' not null', True)
    assert not holds('int', 'int not null auto_increment', False, '', False) and holds('int', 'bigint not null auto_increment', False, '', True)   # a 0 gets a new number
    assert not holds('varchar(9)', 'varchar(9)', False, 'latin1') and holds('varchar(9)', 'varchar(9)', False, 'utf8mb3') and holds('varchar(9)', '', False, 'latin1')
    assert ops("ALTER TABLE a DROP `x`, DROP INDEX i, CHANGE COLUMN b c int, RENAME COLUMN d TO e, MODIFY f int COMMENT 'drop g', DROP PRIMARY KEY") == [('x', '', ''), ('b', 'c', 'int'), ('d', 'e', ''), ('f', 'f', 'int')]
    for a, b, ok in (('varchar(9)', 'varchar(30)', 1), ('varchar(9)', 'text', 1), ('int', 'bigint', 1), ('int', '', 1), ('varchar(9)', 'int', 0), ('datetime', 'date', 0), ('datetime(6)', 'datetime', 0), ('decimal(10,4)', 'decimal(10, 2)', 0),
                     ('decimal(10,2)', 'numeric(12,2)', 1), ("enum('a','b')", "enum('a', 'b', 'c')", 1), ("enum('a','b')", "enum('b','a')", 0),
                     ('varchar(9)', 'varchar(2)', 0), ('int', 'int unsigned', 0), ('int unsigned', 'bigint unsigned', 1), ('bigint', 'int', 0), ('varchar(9)', 'char(9)', 0), ('text', 'varchar(99)', 0),   # a server that is not strict cuts
                     ('varchar(9)', 'varchar(9) ?', 0), ('varchar(9)', 'nvarchar(9)', 0), ('varchar(200)', 'tinytext', 0), ('varchar(60)', 'tinytext', 1), ('varchar(100)', 'text(50)', 0), ('int', 'int(11)', 1),
                      ('decimal(10,2)', 'decimal(8,2)', 0), ('decimal(10,2)', 'decimal(11,3)', 1)):
        assert holds(a, b) == bool(ok), (a, b)
    two = 'CREATE TABLE `a` (\n  `id` int,\n  `v` int,\n  `w` int\n) ENGINE=InnoDB'
    assert inverse_alter('s', 'a', two.replace('  `id` int,\n  `v` int', '  `v` int,\n  `id` int'), two)[0] == ['ALTER TABLE `s`.`a` MODIFY COLUMN `id` int FIRST;']   # only its order
    assert kinds('RENAME TABLE a TO b; ALTER TABLE b DROP COLUMN v; TRUNCATE TABLE b; RENAME TABLE b TO a', 'k.sql')['a'] == 'table'
    assert kinds('RENAME TABLE a TO b; ALTER TABLE b DROP COLUMN v', 'k.sql')['a'] == kinds('ALTER TABLE a RENAME TO b, DROP COLUMN v', 'k.sql')['a'] == 'column'
    assert resolve({'before': {'1': 'x'}}, [{'name': 'id'}, {'name': 'v'}], ['id', 'v']) is None   # an image shorter than its names
    ren = lambda *p: [{'schema': 's', 'table': a, 'to': f's.{b}', 'kind': 'rename', 'at': f'b.1:{i + 5}'} for i, (a, b) in enumerate(p)]
    assert _emptied_at('s.t', ren(('t', 'tmp'), ('u', 't'), ('tmp', 'u')), [], 'b.1:4') == ('b.1:6', '')   # two names swapped: nothing left to drop
    assert ddl_of('CREATE DATABASE x CHARACTER SET utf8mb4', '')[0]['schema'] == 'x'
    assert ddl_of('CREATE DATABASE /*!32312 IF NOT EXISTS*/ `t2` /*!40100 DEFAULT CHARACTER SET utf8mb4 */', 'cur')[0]['schema'] == 't2'
    assert ddl_of('ALTER DATABASE CHARACTER SET utf8mb4', 'cur')[0]['schema'] == 'cur'


def test_named_lane_is_a_lane_id_not_the_group(monkeypatch):
    """-Env as typed: a lane id names a lane; the group name (laneIds unset: lane 1 id) or an old alias picks."""
    from envy.lib import config, verbs
    groups = {'shop-falcon': 'shop', 'shop-kestrel': 'shop', 'docs': 'docs'}
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: {'group': groups[e]})
    names = list(groups)
    assert verbs._named_lane('shop-falcon', names) and verbs._named_lane('shop-kestrel', names)
    assert not verbs._named_lane('shop', names) and not verbs._named_lane('docs', names) and not verbs._named_lane('', names)
    assert verbs._named_lane('shop-falcon', names, 'shop\u00b7Falcon') and not verbs._named_lane('shop-falcon', names, 'Shop')   # the label lookup gave lane 1's id for both


def test_use_named_lane_wins_over_pick(monkeypatch):
    """use -Env <lane 1 id>: that lane, not the least busy warm one; the agent's own lane still wins; deploy still picks."""
    from envy.lib import config, shared_builds as sb, state
    names = ['shop-falcon', 'shop-kestrel']
    loads = {'shop-falcon': {'env': 'shop-falcon', 'agents': ['other'], 'leased': ['other'], 'up': 5, 'train': False},
             'shop-kestrel': {'env': 'shop-kestrel', 'agents': [], 'leased': [], 'up': 3, 'train': False}}
    monkeypatch.setattr(config, 'lane_names', lambda e: names)
    monkeypatch.setattr(sb, 'get_lane_load', lambda n: loads[n])
    monkeypatch.setattr(sb.gate, 'high_agents', lambda fresh=False: [])
    monkeypatch.setattr(sb, 'sys_mem', lambda: {})
    monkeypatch.setattr(sb.gate, 'gate_avail_gb', lambda m, keep: 64.0)
    monkeypatch.setattr(sb.procs, 'keep_free_gb', lambda: 0.0)
    monkeypatch.setattr(state, 'update_state', lambda *a, **k: None)
    assert sb.select_lane('shop-falcon', 'kitty-1', 0, 'use', '', named=True) == 'shop-falcon'
    assert sb.select_lane('shop-falcon', 'kitty-1', 0, 'use', '') == 'shop-kestrel'   # the group alias still picks
    assert sb.select_lane('shop-falcon', 'kitty-1', 0, 'deploy', '', named=True) == 'shop-kestrel'
    loads['shop-kestrel']['agents'] = ['kitty-1']
    assert sb.select_lane('shop-falcon', 'kitty-1', 0, 'use', '', named=True) == 'shop-kestrel'


def test_no_db_user_drops_the_u_flag(monkeypatch):
    """With db.user unset, presets and mysql client calls pass no -u flag; a set user passes -u <user>."""
    from envy.lib import config, db_engines, db_presets
    envs = {'anon': {'db': {'engine': 'mysql', 'name': 'shop'}}, 'named': {'db': {'engine': 'mysql', 'name': 'shop', 'user': 'app'}},
            'pg': {'db': {'engine': 'postgres', 'name': 'shop'}}}
    monkeypatch.setattr(config, 'le', lambda: {'envs': envs})
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: envs[e])
    db_presets._fill_env_presets()
    assert ' -u ' not in envs['anon']['db']['query'] and ' -u app ' in envs['named']['db']['query']
    assert ' -U ' not in envs['pg']['db']['query']
    assert db_engines.db_conn('anon')['userArgs'] == [] and db_engines.db_conn('named')['userArgs'] == ['-u', 'app']


def test_lane_resync_keeps_the_built_target(monkeypatch, tmp_path):
    """lanes -Sync moves an idle lane's checkout but keeps the release's built targetSha: the next refresh sees the move and builds."""
    from envy.lib import config, state, code
    from crafty.lib import wt_pool as P
    (tmp_path / '.git').mkdir()
    st = {'release': {'n': 42, 'repos': {'java': {'target': 'main', 'targetSha': 'built', 'layers': []}}}, 'services': {}}
    monkeypatch.setattr(config, 'env_names', lambda: ['shop'])
    monkeypatch.setattr(config, 'env_repos', lambda e: {'java': {'name': 'java', 'wt': str(tmp_path), 'target': 'main', 'cfg': {}}})
    monkeypatch.setattr(config, 'env_services', lambda e: [])
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    monkeypatch.setattr(state, 'state_file', lambda e: str(tmp_path / 'state.json'))
    monkeypatch.setattr(state, 'read_state', lambda e: st)
    monkeypatch.setattr(code, 'sync_repo', lambda *a, **k: {'kept': [], 'targetSha': 'moved'})
    for n, f in (('git', lambda *a, **k: types.SimpleNamespace(out='', err='', code=0)), ('lane_busy', lambda e, s: ''), ('_rev', lambda d, ref='HEAD': 'old'),
                 ('lane_sync_key', lambda *a: 'moved'), ('set_index_format', lambda d, f: None), ('lane_sync_file', lambda: str(tmp_path / 'sync.json'))):
        monkeypatch.setattr(P, n, f)
    out = P.lane_resync()
    assert out == ['synced [shop] java: origin/main @ moved'] and st['release']['repos']['java']['targetSha'] == 'built'
    assert st['release']['repos']['java']['syncKey'] == 'moved'
    from envy.lib import shared_builds as sb   # a synced lane is never pinned back to the built sha (a dropped merged layer is only in 'moved')
    assert sb.get_train_pin_base(st, 'java', [], [], ['deploy']) == ''
    st['release']['repos']['java']['syncKept'] = 'conflict'
    assert sb.get_train_pin_base(st, 'java', [], [], ['deploy']) == 'built'
    monkeypatch.setattr(code, 'sync_repo', lambda *a, **k: pytest.fail('a tree git says nothing about was reset'))
    monkeypatch.setattr(P, 'git', lambda *a, **k: types.SimpleNamespace(out='', err='timed out', code=-1))
    assert 'git gave no status' in P.lane_resync()[0]


def test_a_sync_never_resets_a_tree_git_says_nothing_about(monkeypatch, tmp_path):
    from envy.lib import code
    from envy.lib import lane_standard as ls
    ran = []
    for n in ('ensure_worktree', 'stop_tree_holders', 'set_lane_sparse'):
        monkeypatch.setattr(ls, n, lambda *a: None)
    monkeypatch.setattr(ls, 'test_lane_worktree', lambda d: True)
    monkeypatch.setattr(code, '_git', lambda d, *a, **k: ran.append(a) or types.SimpleNamespace(out='', err='fatal: bad index', code=128))
    with pytest.raises(RuntimeError):
        code.sync_repo('shop', {'wt': str(tmp_path), 'target': 'main', 'name': 'java', 'cfg': {}}, [])
    assert ran and not any('reset' in a for a in ran)


def test_a_failed_migration_set_is_named_and_its_files_name_the_tables(monkeypatch, tmp_path):
    from envy.lib import code, config, db_presets
    mig = tmp_path / 'migrations' / 'b.sql'
    mig.parent.mkdir()
    mig.write_text('ALTER TABLE t ADD c int')

    def verb(tool, v, a):
        if a['set']['name'] == 'bad':
            return 'liquibase: no connection'
        with open(a['out'], 'w') as fh:
            fh.write('ALTER TABLE a ADD c int')
    asked = []
    with monkeypatch.context() as mp:
        for o, n, v in ((config, 'env_repos', lambda e: {'r': {'wt': str(tmp_path)}}), (config, 'get_env_cfg', lambda e: {}), (config, 'env_services', lambda e: []),
                        (code, 'resolve_mig_sets', lambda e: [{'name': x, 'tool': 'lb', 'schemas': ['s'], 'dir': str(mig.parent)} for x in ('good', 'bad')]),
                        (code, 'get_mig_tool', lambda e: 'lb'), (code, 'test_mig_verb', lambda *a: True), (code, 'mig_verb', verb), (code, 'mig_root', lambda e: str(tmp_path / 'm')),
                        (code, '_git', lambda *a: types.SimpleNamespace(out='migrations/b.sql\n')), (db_presets, 'db_fb', lambda e, v, a: asked.append(a[1]) or {'items': [{'table': 't'}]})):
            mp.setattr(o, n, v)
        got = [code.get_mig_touched('shop', 'r', 'a', 'b')]
        mp.setattr(code, '_git', lambda *a: types.SimpleNamespace(out=''))
        got.append(code.get_mig_touched('shop', 'r', 'a', 'b'))
        mp.setattr(code, '_git', lambda *a: types.SimpleNamespace(out='migrations/b.sql\n'))   # only the good set's file changed
        mp.setattr(code, 'resolve_mig_sets', lambda e: [{'name': x, 'tool': 'lb', 'schemas': ['s'], 'dir': str(d)} for x, d in (('good', mig.parent), ('bad', tmp_path / 'other'))])
        got.append(code.get_mig_touched('shop', 'r', 'a', 'b'))
        mp.setattr(code, 'resolve_mig_sets', lambda e: [{'name': '', 'tool': 'lb' + x, 'schemas': ['s'], 'dir': str(d)} for x, d in (('bad', tmp_path / 'other'), ('', mig.parent))])
        mp.setattr(code, 'mig_verb', lambda tool, v, a: 'no connection' if tool == 'lbbad' else verb(tool, v, a))   # sets without a name
        got.append(code.get_mig_touched('shop', 'r', 'a', 'b'))
        mp.setattr(code, 'mig_verb', verb)
        for names in (('', ''), ('app-1', 'app')):   # one pending file each
            mp.setattr(code, 'resolve_mig_sets', lambda e, names=names: [{'name': x, 'tool': 'lb', 'schemas': ['s'], 'dir': str(mig.parent)} for x in names])
            code.get_mig_touched('shop', 'r', 'a', 'b')
            assert len(set(asked[-1].split(','))) == 2, asked[-1]
        (mig.parent / 'bad').mkdir()
        (mig.parent / 'bad' / 'c.sql').write_text('ALTER TABLE t ADD d int')
        mp.setattr(code, '_git', lambda *a: types.SimpleNamespace(out='migrations/bad/c.sql\n'))
        for dirs in ((('good', str(mig.parent)), ('bad', str(mig.parent / 'bad'))), (('bad', None),)):   # the deepest set folder owns the file; a single set owns all
            mp.setattr(code, 'resolve_mig_sets', lambda e, dirs=dirs: [{'name': x, 'tool': 'lb', 'schemas': ['s'], 'dir': d} for x, d in dirs])
            got.append(code.get_mig_touched('shop', 'r', 'a', 'b'))
    via = got[0]['via']
    assert asked[0].endswith('migrations/b.sql') and 'pending-r-good.sql' in asked[0], asked
    assert via == 'lb update-sql (good), 1 migration file(s), failed set bad: liquibase: no connection'
    assert [x['unknown'] for x in got] == [False, True, True, True, False, False]   # no changed file for the failed set: a restore past it is refused


def test_a_killed_shell_whose_child_keeps_the_pipes_returns(monkeypatch):
    import subprocess
    from envy.lib import db

    class Stuck:
        pid, returncode = 1, None

        def communicate(self, timeout=None):
            assert timeout, 'an unbounded wait'
            raise subprocess.TimeoutExpired('x', timeout)
    with monkeypatch.context() as mp:
        mp.setattr(db.subprocess, 'Popen', lambda *a, **k: Stuck())
        mp.setattr(db.proc, 'kill_tree', lambda pid: None)
        r = db._shell_exe('x', 1)
        assert (r.code, r.out) == (-1, '')


def test_a_check_build_carries_the_file_time_staging_compares(monkeypatch, tmp_path):
    import datetime
    from envy.lib import shared_builds as sb
    jar = tmp_path / 'app.jar'
    jar.write_text('x')
    now = datetime.datetime.now().astimezone()
    rec = {'rel': 'api', 'cmd': 'mvn package', 'dir': str(tmp_path), 'start': (now - datetime.timedelta(minutes=1)).isoformat(), 'at': now.isoformat()}
    with monkeypatch.context() as mp:
        for n, v in (('_wt_of', lambda e, s: str(tmp_path)), ('_is_git', lambda w: True), ('_git1', lambda *a: 'tree1')):
            mp.setattr(sb, n, v)
        mp.setattr(sb.config, 'svc_dir', lambda e, s: str(tmp_path / 'api'))
        mp.setattr(sb.jsonio, 'read_json', lambda *a: rec)
        assert sb.find_check_build('shop', {'build': 'mvn package', 'artifact': '*.jar'})['t'] == osp.getmtime(jar)


def test_base_move_fails_when_robocopy_leaves_files_out(monkeypatch, tmp_path):
    from envy.lib import mysql_base_move as mb
    cfg, src = tmp_path / 'kit.json', tmp_path / 'es'
    src.mkdir()
    monkeypatch.setattr(mb, 'SYS_DRIVE', re.escape(tmp_path.as_posix()))
    monkeypatch.setattr(mb, '_lanes_max', lambda *a, **k: 1)
    monkeypatch.setattr(mb.proc, 'run_exe', lambda *a, **k: types.SimpleNamespace(code=9, out='ERROR 112 disk full'))
    cfg.write_text(json.dumps({'localEnv': {'envs': {'shop': {'services': [{'name': 'search', 'start': f'os -Epath.data={src.as_posix()}'}]}}}}))
    with pytest.raises(cli.Stop, match='robocopy exit 9'):
        mb._move_search(plan=[{'env': 'shop'}], config_file=str(cfg), lanes=str(tmp_path), birds=['falcon'])


def test_train_rollback_takes_whole_requests(monkeypatch):
    """daemon _train_rollback: it grows over shared requests, drops and migrated repos (one DB restore), a repo sharing nothing stays live;
    a dependency restarts first, its row back on the previous release; a kept repo taken in after all says so."""
    from envy.lib import daemon
    ns = types.SimpleNamespace

    def run(layers, fail, mig=(), drops=None, deps=None, kept=(), more=None):   # more: {a second service: its repo}
        log, own = [], {**{n: n for n in layers}, **(more or {})}
        svcs = [{'name': n, 'repo': own[n], 'dependsOn': (deps or {}).get(n) or []} for n in sorted(own)]
        st = {'services': {n: {'release': 2} for n in own}}
        clo = lambda e, ns_: [x for n in ns_ for x in [n, *(deps or {}).get(n, [])]]
        for n, f in {'config': ns(repo_of=lambda e, s: s['repo'], svc=lambda e, n: {'name': n, 'repo': own[n]}, closure=clo),
                     'code': ns(sync_repo=lambda *a, **k: None, build_repo=lambda e, rn: ''), 'state': ns(update_state=lambda e, f: f(st)),
                     'procs': ns(start_svc=lambda e, s, n, a: log.append(f"{s['name']}{st['services'][s['name']]['release']}")),
                     '_train_restore_mark': lambda c, rs: log.append('restore') or c.flag.update(restored=True)}.items():
            monkeypatch.setattr(daemon, n, f)
        c = ns(e='x', ok=sorted(layers), rel_mark='m', flag={'restored': False}, mig_repos=list(mig), new_layers={r: [{'request': q} for q in qs] for r, qs in layers.items()},
               drops=drops or {}, results={}, repo_out={}, artifacts={}, kept_repos=list(kept), svcs=svcs, switch=svcs, notes=[], prev_svc={n: {'release': 1} for n in own},
               env_repos={r: {} for r in layers}, cur={r: [] for r in layers}, reqs=[])
        daemon._train_rollback(c, [fail], 'why')
        return log, c.ok, sorted(c.results), c.notes + c.kept_repos
    assert run({'a': ['q1'], 'b': ['q1', 'q2'], 'c': ['q2'], 'd': ['q4']}, 'a') == (['a1', 'b1', 'c1'], ['d'], ['q1', 'q2'], [])
    assert run({'a': ['q1'], 'b': ['q1'], 'c': ['q3'], 'd': ['q4']}, 'a', mig=['b', 'c']) == (['restore', 'a1', 'b1', 'c1'], ['d'], ['q1', 'q3'], [])
    assert run({'a': [], 'b': [], 'c': ['q3']}, 'b', drops={'a': ['q1'], 'b': ['q1']}) == (['b1', 'a1'], ['c'], ['q1'], [])
    assert run({'a': ['q1']}, 'a', deps={'a': ['b']}, more={'b': 'a'})[0] == ['b1', 'a1']   # two services of one repo
    assert run({'a': ['q1'], 'z': ['q1']}, 'a', mig=['z'], deps={'a': ['z']}, kept=['z']) == (
        ['restore', 'z1', 'a1'], [], ['q1'], ['z is rolled back after all: its request failed in another repo'])


def test_structure_compare_skips_the_system_tablespace():
    """A restored table compares equal when only the system tablespace clause or the counter differs; another tablespace or a column does not."""
    from envy.adapters.db_flashback import norm_create
    t = 'CREATE TABLE `a` (\n  `id` bigint NOT NULL\n){} ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4'
    old = norm_create(t.format(''))
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_system` */').replace('=7', '=9')) == old
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_file_per_table` */')) != old and norm_create(t.format('').replace(' NOT NULL', '')) != old


def test_a_failed_restore_of_a_roll_back_raises_the_alarm(monkeypatch):
    """A restore that failed part way in a release's roll back is the half-restored alarm of status and supervise; one that never began is a
    note; a later roll back, good or not, leaves the alarm of an older mark."""
    from envy.lib import config, daemon, db, shared_builds, state
    st = _mem_state(monkeypatch, state, {'marks': [{'name': 'release-3'}]})
    monkeypatch.setattr(db, 'get_mark_scopes', lambda e, m: ['adm'])
    monkeypatch.setattr(shared_builds, 'get_restore_plan', lambda *a: {})
    failed = 'structure back failed'
    monkeypatch.setattr(daemon, 'E', 'shop')
    at = []
    monkeypatch.setattr(db, 'restore_db', lambda *a: at.append(st['train']['phase']) or failed)
    st['train'] = {'phase': 'switching over'}
    c = types.SimpleNamespace(e='shop', notes=[], rel_mark='release-3', flag={}, block=[], affected=[])
    daemon._train_restore_mark(c, [])
    assert re.match(r'^restore to release-3: \d+ structure', at[0]) and not st['train']['phase'].startswith('restore to')   # state.prune: a worker that dies in it raises the alarm
    assert st['halfRestored']['mark'] == 'release-3' and 'structure back failed' in st['halfRestored']['why']
    old = {'mark': 'm0'}
    for failed, had, left in ((None, {'mark': 'release-3'}, None), (None, old, old), ('structure back failed', old, old), ('events: the DB is unchanged by the kit', None, None)):
        st['halfRestored'] = had
        daemon._train_restore_mark(c, [])
        assert st['halfRestored'] == left, (failed, had)
    monkeypatch.setattr(shared_builds, 'get_restore_plan', lambda *a: {'refused': ['x']})
    for marks, why in (([{'name': 'release-3'}], 'refuses it: x'), ([], 'no mark release-3')):
        st['marks'] = marks
        daemon._train_restore_mark(c, [])
        assert c.flag['restored'] and why in c.notes[-1] and not st['halfRestored']
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    for p, had, left in ((at[0], None, 'release-3'), (at[0], old, 'm0'), ('restore to m2: 1 structure step(s), 2 row change(s)', old, 'm2')):   # its worker died in it
        s = {'leases': {}, 'holds': {}, 'notices': {}, 'requests': [], 'train': {'id': 't1', 'phase': p, 'at': '2026-01-01T00:00:00Z'}, 'halfRestored': had}
        state.prune(s, 'shop')
        assert not s['train'] and s['halfRestored']['mark'] == left, (p, had)


def test_a_roll_back_restores_when_its_phase_is_not_saved(monkeypatch):
    from envy.lib import daemon, db, shared_builds, state
    _mem_state(monkeypatch, state, {'marks': [{'name': 'release-3'}]})

    def no_lock(*a):
        raise TimeoutError('could not lock')
    ran = []
    for o, n, v in ((db, 'get_mark_scopes', lambda e, m: ['adm']), (shared_builds, 'get_restore_plan', lambda *a: {}), (db, 'restore_db', lambda *a: ran.append(1)), (daemon, 'phase', no_lock)):
        monkeypatch.setattr(o, n, v)
    c = types.SimpleNamespace(e='shop', notes=[], rel_mark='release-3', flag={}, block=[], affected=[])
    daemon._train_restore_mark(c, [])
    assert ran and any('db restored to mark release-3' in n for n in c.notes), c.notes


def test_a_state_that_cannot_be_read_is_not_written_over(monkeypatch, tmp_path):
    """A state or history file another process holds stops its writer; broken JSON starts afresh with a copy kept."""
    from envy.lib import procs, state
    f, h = tmp_path / 'st.json', tmp_path / 'hist.json'
    f.write_text('{"leases": {"a": {"agent": "a"}}}'), h.write_text('{"shop/api": [2]}')
    monkeypatch.setattr(state, 'state_file', lambda e: str(f))
    real = procs.paths.kit_path
    monkeypatch.setattr(procs.paths, 'kit_path', lambda n, *a, **k: str(h) if n == 'localenv-history' else real(n, *a, **k))
    with monkeypatch.context() as mp:
        def held(*a, **k):
            raise PermissionError('held')
        mp.setattr(state.jsonio, '_unheld', held)
        mp.setattr(state.jsonio, 'read_text', lambda p: None)
        with pytest.raises(PermissionError):
            state.update_state('shop', lambda x: x.update(n=1))
        procs.save_local_env_history('shop/api', 3)
    assert 'agent' in f.read_text() and json.loads(h.read_text()) == {'shop/api': [2]}
    f.write_text('{"leases": {')
    state.update_state('shop', lambda x: x.update(n=1))
    assert json.loads(f.read_text())['n'] == 1 and (tmp_path / 'st.json.broken').read_text() == '{"leases": {'


def test_a_second_data_fix_keeps_the_undo_of_the_first(monkeypatch):
    """Each run's mark has its own name, and many of them push no release mark out."""
    from envy.lib import config, db, db_presets, state
    st = _mem_state(monkeypatch, state, {'marks': [{'name': 'release-1', 'kind': 'release', 'at': '2026-01-01T00:00:00Z'}]})
    for o, n, v in ((db, 'marks_on', lambda e: True), (db, 'snap_on', lambda e: False), (db, 'db_svc_down', lambda e: False), (db, 'get_data_scopes', lambda e: ['adm']), (config, 'event', lambda *a, **k: None),
                    (db_presets, 'get_db_pos', lambda e: 'b.1:1'), (db_presets, 'test_cascade_guard', lambda e: False), (db, 'MARK_MAX', 6)):
        monkeypatch.setattr(o, n, v, raising=False)
    from envy.lib import code
    removed = []
    monkeypatch.setattr(code, 'remove_mark_slices', lambda e, gone: removed.extend(gone))
    names = [db.new_mark('shop', db.once_mark('before-sql-fix'), 'owner') for _ in range(3)]
    assert [m['name'] for m in st['marks']] == ['release-1', *names[1:]] and removed == names[:1]   # N374
    monkeypatch.setattr(db_presets, 'get_db_binlogs', lambda e: ['b.2'])
    monkeypatch.setattr(db_presets, 'db_sql', lambda e, q, *a: [['x', '86400']])
    removed.clear()
    db.update_marks('shop')   # expired marks take their folders along
    assert sorted(removed) == sorted(['release-1', *names[1:]]) and not st['marks']


@pytest.mark.parametrize('case', ['events', 'pause', 'refused', 'no-schemas', 'no-hook'])
def test_a_restore_that_stops_before_its_first_change_says_so(monkeypatch, case):
    from envy.lib import config, db, db_presets, state
    ran = []

    def sql(e, q, *a):
        ran.append(q.split()[0])
        if case == 'events':
            raise RuntimeError('gone away')
        if case == 'pause' and 'DISABLE' in q:
            raise RuntimeError('Access denied')
        return [['adm', 'ev1']] if case == 'pause' and 'EVENTS' in q else []
    _mem_state(monkeypatch, state, {})
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    monkeypatch.setattr(db_presets, 'run_db_flashback', lambda *a: {'refused': ['x']})
    for o, n, v in ((db, 'snap_on', lambda e: False), (config, 'get_env_cfg', lambda e: {'db': {} if case == 'refused' else {'restoreVia': 'tool-then-kit'}}), (db_presets, 'db_sql', sql),
                    (db_presets, 'get_db_pos', lambda e: 'b.1:9')):
        monkeypatch.setattr(o, n, v)
    assert 'the DB is unchanged' in db.restore_db('shop', {'name': 'm1'}, [] if case == 'no-schemas' else ['adm'], {}) and set(ran) <= ({'SELECT', 'ALTER'} if case == 'pause' else {'SELECT'})


@pytest.mark.parametrize('plan, dc, tool', [*(({k: v}, {}, False) for k, v in (
    ('renames', [{'to': 'adm.b', 'schema': 'adm', 'table': 'a'}]), ('steps', [{'dir': 'd', 'tables': ['adm.t'], 'mark': 'm1'}]), ('drops', ['adm.t']),
    ('objectDrops', ['VIEW:adm.v']), ('objects', [{'dir': 'd', 'names': ['adm.v']}]))), ({}, {'restoreVia': 'tool-then-kit', 'rollback': 'x'}, False), ({}, {'rollback': 'x'}, True)])
def test_a_refused_flashback_after_a_change_never_says_unchanged(monkeypatch, plan, dc, tool):
    from envy.lib import code, config, db, db_presets, state
    _mem_state(monkeypatch, state, {})
    for o, n, v in ((db, 'snap_on', lambda e: False), (config, 'get_env_cfg', lambda e: {'db': dc}), (config, 'event', lambda *a, **k: None), (db, 'run_hook', lambda *a: None),
                    (code, 'test_mig_tool_rollback', lambda e: False), (db_presets, 'get_db_pos', lambda e: 'b.1:9'), (db_presets, 'db_fb', lambda *a: {'verified': True}),
                    (db_presets, 'db_sql', lambda e, q: [['adm', 'b']] if '.TABLES' in q else []), (db_presets, 'run_db_flashback', lambda *a: {'refused': ['x']})):
        monkeypatch.setattr(o, n, v)
    err = db.restore_db('shop', {'name': 'm1', 'release': 1}, ['adm'], plan, tool)
    assert 'flashback refused' in err and 'unchanged' not in err, err


def test_rename_keeps_the_ini_in_the_code_page(tmp_path):
    from envy.lib import mysql_base_move as m

    def run(name, enc, text=''):
        b = (tmp_path / name).as_posix()
        ln = f'{b}/st/lanes-\u00fc'
        os.makedirs(f'{ln}/mysql-shop2')
        with open(f'{ln}/mysql-shop2.ini', 'w', encoding=enc) as fh:
            fh.write(f'[mysqld]\ndatadir={ln}/mysql-shop2\n{text}')
        set_json(f'{b}/c.json', {'localEnv': {'envs': {'shop': {'lanes': {'max': 2}}, 'shop2': {'services': [{'name': 'mysql', 'start': 'x'}]}}}})
        rc = m._rename(lanes=ln, runtime=f'{b}/rt', config_file=f'{b}/c.json', pokey_file=f'{b}/none.json', birds=['falcon', 'kestrel'], ids='bird', apply=True, rollback=False)
        return rc, f'{ln}/mysql-shop-kestrel.ini'
    for name, enc in (('a', 'utf-8'), ('b', 'mbcs' if os.name == 'nt' else 'utf-8')):
        rc, p = run(name, enc)
        with open(p, 'rb') as fh:
            assert rc == 0 and 'lanes-\u00fc/mysql-shop-kestrel'.encode(m.INI_ENC) in fh.read()
    if os.name == 'nt':
        rc, p = run('c', 'utf-8', '# \u4e00')
        assert rc == 1 and not osp.exists(p)


def test_the_doctor_reads_an_umlaut_datadir_as_hex(monkeypatch):
    from envy.lib import db_presets as d
    enc = 'mbcs' if os.name == 'nt' else 'utf-8'

    def sql(e, q, *a):
        if 'HEX' in q:
            return [['/data/Bj\u00f6rn/'.encode(enc).hex()]]
        return [['datadir', '/data/Bj?rn/']] if 'VARIABLES' in q else []
    for o, n, v in ((d, 'test_db_temp', lambda e: True), (d, 'db_sql', sql), (d, '_temp_max', lambda e: 4), (d, '_db', lambda e: {}),
                    (d.gate, 'sys_mem', lambda: {'TotalGB': 32}), (d.kc, 'setting', lambda *a: ['/elsewhere'])):
        monkeypatch.setattr(o, n, v)
    assert 'lacks the db datadir' in str(d.get_db_temp_doctor('shop')) and 'Bj\u00f6rn' in str(d.get_db_temp_doctor('shop'))
