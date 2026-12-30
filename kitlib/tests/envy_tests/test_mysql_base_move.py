"""mysql-base-move: envy/lib/mysql_base_move.py (lane ini, the kit.local.json edit, dry run and refusals, -Rename / -Rollback, -Ids nn),
envy lane ids (laneIds bird / nn), the lane pick, the lane standard rows and lane resync, db_flashback offline parsing (touched slices, CREATE text, inverse ALTER). Usage: python -X utf8 kitlib/tests/kit_tests.py --area mysql-base-move. Exit codes: pytest's (0 pass, 1 a test failed)."""
import glob, json, os, re, shutil, socket, types
import os.path as osp

import pytest

from _kit import cli
from conftest import SRC
from helpers import entry, get_json, set_json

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
        return {m.COUNT_SQL: ['shop\t3'], 'SELECT @@datadir': [lane_dir]}.get(q) or (["'app'@'%'"] if 'mysql.user' in q else ['GRANT USAGE ON *.* TO app'])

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
                                                           'shop-kestrel': {'env': {'BK': 'yes'}}, 'desk': {'services': [{'name': 'api', 'port': 9443}]}}}})
    ids = ec.env_names()
    assert ids == ['lane-01', 'lane-02', 'lane-03', 'lane-11']
    assert [ec.get_env_cfg(i)['services'][0]['port'] for i in ids] == [8443, 8543, 8643, 9443]
    assert ec.le()['envs']['lane-02']['env']['BK'] == 'yes'
    assert (ec.resolve_env_alias('shop-kestrel'), ec.resolve_env_alias('desk')) == ('lane-02', 'lane-11')
    capsys.readouterr()
    ec.get_env_cfg('shop2')
    assert len([l for l in capsys.readouterr().err.splitlines() if 'old lane id' in l]) == 1
    assert any(re.search(r'old lane id envs\.shop-kestrel: rename the key to lane-02', r) for r in rows('lane-01'))
    from envy.lib import mysql_base_move as m   # -Rename counts lanes as envy does: own, extends, defaults
    envs = {'shop': {'extends': 'base'}, 'base': {'lanes': {'max': 2}}, 'desk': {}}
    assert m.lane_ids(envs, {'lanes': {'max': 3}}) == ['shop', 'shop2', 'base', 'base2', 'desk', 'desk2', 'desk3']
    with pytest.raises(m.cli.Stop, match='at most 9'):   # lane-<10i+k> would repeat across base envs
        m.nn_pairs({'shop': {'lanes': {'max': 10}}, 'desk': {}}, ['falcon'])
    assert m._free_mb(str(tmp_path / 'not' / 'yet')) > 0   # the nearest existing folder's disk
    with pytest.raises(m.cli.Stop, match='non-ASCII'):   # lane inis are written ascii
        m.main(lanes=str(tmp_path / 'lanes-ü'), targets=['x'])
    ini, ok = tmp_path / 'mysql-shop.ini', tmp_path / 'mysql-ok.ini'
    ini.write_text('[mysqld]\n# café\n', encoding='utf-8')
    ok.write_text('[mysqld]\n', encoding='utf-8')
    assert m._ini_not_ascii(str(ini)) and not m._ini_not_ascii(str(ok))
    with pytest.raises(m.cli.Stop, match='non-ASCII lines'):   # before any datadir is removed or sql runs
        m._apply_copy(plan=[], ini_from=str(ini), mysql='', mysqld='', mysqldump='', bin='', donor_port=0, verify_port=0, admin_schema='', pool_table='')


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
    return set_json(f'{kd}/rename-nn.json', {'localEnv': {'laneIds': 'bird', 'envs': {'shop': {'lanes': {'max': 2}}, 'shop-kestrel': {'env': {'K': 'v'}},
                                                                                       'desk': {'lanes': {'max': 1}}}}})


@pytest.mark.real
def test_rename_ids_nn(mk, ren, nn, kit_conf):
    from envy.lib import verbs
    R = ren
    ln, wl, lg, kd = R['ln'], R['wl'], R['lg'], R['kd']
    dry = mbm(mk, '-Rename', '-Ids', 'nn', *R['a'], '-ConfigFile', nn).out
    assert re.search(r'laneIds nn, envs\.shop-kestrel -> envs\.lane-02', dry) and re.search(r'shop-kestrel\.json -> .*lane-02\.json', dry), dry
    mbm(mk, '-Rename', '-Ids', 'nn', '-Apply', *R['a'], '-ConfigFile', nn)
    for p in (f'{wl}/lane-02.json', f'{wl}/lane-11.json', f'{wl}/run/lane-02-api.cmd', f'{lg}/lane-02-api.log', f'{kd}/st/lane-02.env', f'{ln}/mysql-shop-kestrel'):
        assert osp.exists(p), p
    cfg = get_json(nn)
    assert cfg['localEnv']['laneIds'] == 'nn' and cfg['localEnv']['envs']['lane-02']['env']['K'] == 'v'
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
    from envy.adapters.db_flashback import body_end, ddl_of, inverse_alter, parts, structure_cmd, touched_cmd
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
    (tmp_path / 'index.json').write_text(json.dumps({'items': [{'schema': 's', 'table': 'a', 'kind': 'column', 'create': old, 'columns': {}, 'rows': '', 'pk': [], 'noPk': False}]}))
    res = structure_cmd(types.SimpleNamespace(dir=str(tmp_path), tables='s.a', emptied='', apply=False), types.SimpleNamespace(create=lambda s, t: cur))
    assert res['fallback'] == [{'table': 's.a', 'why': 'memo -> note paired by definition only: no slice proves a rename'}]   # a drop + add may look the same
    assert res['fallback'] and structure_cmd(types.SimpleNamespace(dir=str(tmp_path), tables='s.a,s.gone', emptied='', apply=False),
                                             types.SimpleNamespace(create=lambda s, t: old))['fallback'] == [{'table': 's.gone', 'why': 'its slice is not in the index of this mark'}]
    part = lambda sql: [(d['schema'], d['table'], d['kind']) for d in ddl_of(sql, 's')]   # rows that go with no row event
    assert part('ALTER TABLE a TRUNCATE PARTITION p0') == part('ALTER TABLE a DROP PARTITION p0') == part('ALTER TABLE a DISCARD TABLESPACE') == [('s', 'a', 'truncate')]
    assert part('ALTER TABLE a EXCHANGE PARTITION p0 WITH TABLE x.b') == [('s', 'a', 'truncate'), ('x', 'b', 'truncate')] and part('ALTER TABLE a DROP COLUMN c')[0][2] == 'alter'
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


def test_tenant_list_asks_only_envs_on_its_own_db_port(monkeypatch):
    from envy.lib import config, tenant_schema as ts
    port, rows = {'shop': 3306, 'same': 3306, 'far': 3406}, []
    with monkeypatch.context() as mp:
        for o, n, v in ((config, 'env_names', lambda: list(port)), (config, 'get_env_cfg', lambda e: {'db': {'port': port[e]}, 'tenants': {'schema': 'adm'}}),
                        (ts, 'tenant_cfg', lambda e: {}), (ts, 'get_tenant_rows', lambda e: rows.append(e) or [{'name': f't-{e}'}]), (ts, 'get_tenant_keep', lambda e, n: {}),
                        (ts, '_sql', lambda e, q, *a: [['t-same'], ['lost']] if 'SCHEMATA' in q else [])):
            mp.setattr(o, n, v)
        assert [t['name'] for t in ts.get_tenant_list('shop')] == ['t-shop', 'lost'] and rows == ['shop', 'same']


def test_column_tenant_drop_marks_first(monkeypatch, tmp_path):
    from envy.lib import config, db, db_presets, state, tenant_models as tm
    did = []
    with monkeypatch.context() as mp:
        for o, n, v in ((config, 'get_env_cfg', lambda e: {'tenants': {'column': {'table': 'tenant', 'column': 'tenant'}}}), (db, 'new_mark', lambda *a: did.append('mark') or 'm1'),
                        (tm, 'tenant_model', lambda *a: {'steps': [{'table': 'orders', 'where': 'x', 'rows': 2}]}), (db_presets, 'db_sql', lambda e, q, *a: did.append('delete'))):
            mp.setattr(o, n, v)
        mp.setattr(state, 'state_file', lambda e: str(tmp_path / 'st.json'))
        assert 'mark m1' in list(tm._col_drop({'e': 'shop', 'names': ['t1']}))[0] and did == ['mark', 'delete']
        state.update_state('shop', lambda x: x['holds'].update(dev={'services': ['api'], 'pid': os.getpid()}))
        with pytest.raises(RuntimeError, match='tenant drop refused: the env is in use .dev'):
            list(tm._col_drop({'e': 'shop', 'names': ['t1']}))
        assert did == ['mark', 'delete']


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

    def run(layers, fail, mig=(), drops=None, deps=None, kept=()):
        log = []
        svcs = [{'name': n, 'repo': n, 'dependsOn': (deps or {}).get(n) or []} for n in sorted(layers)]
        st = {'services': {n: {'release': 2} for n in layers}}
        clo = lambda e, ns_: [x for n in ns_ for x in [n, *(deps or {}).get(n, [])]]
        for n, f in {'config': ns(repo_of=lambda e, s: s['repo'], svc=lambda e, n: {'name': n, 'repo': n}, closure=clo),
                     'code': ns(sync_repo=lambda *a, **k: None, build_repo=lambda e, rn: ''), 'state': ns(update_state=lambda e, f: f(st)),
                     'procs': ns(start_svc=lambda e, s, n, a: log.append(f"{s['name']}{st['services'][s['name']]['release']}")),
                     '_train_restore_mark': lambda c, rs: log.append('restore') or c.flag.update(restored=True)}.items():
            monkeypatch.setattr(daemon, n, f)
        c = ns(e='x', ok=sorted(layers), rel_mark='m', flag={'restored': False}, mig_repos=list(mig), new_layers={r: [{'request': q} for q in qs] for r, qs in layers.items()},
               drops=drops or {}, results={}, repo_out={}, artifacts={}, kept_repos=list(kept), svcs=svcs, switch=svcs, notes=[], prev_svc={n: {'release': 1} for n in layers},
               env_repos={r: {} for r in layers}, cur={r: [] for r in layers})
        daemon._train_rollback(c, [fail], 'why')
        return log, c.ok, sorted(c.results), c.notes + c.kept_repos
    assert run({'a': ['q1'], 'b': ['q1', 'q2'], 'c': ['q2'], 'd': ['q4']}, 'a') == (['a1', 'b1', 'c1'], ['d'], ['q1', 'q2'], [])
    assert run({'a': ['q1'], 'b': ['q1'], 'c': ['q3'], 'd': ['q4']}, 'a', mig=['b', 'c']) == (['restore', 'a1', 'b1', 'c1'], ['d'], ['q1', 'q3'], [])
    assert run({'a': [], 'b': [], 'c': ['q3']}, 'b', drops={'a': ['q1'], 'b': ['q1']}) == (['b1', 'a1'], ['c'], ['q1'], [])
    assert run({'a': ['q1'], 'z': ['q1']}, 'a', mig=['z'], deps={'a': ['z']}, kept=['z']) == (
        ['restore', 'z1', 'a1'], [], ['q1'], ['z is rolled back after all: its request failed in another repo'])


def test_structure_compare_skips_the_system_tablespace():
    """A restored table compares equal when only the system tablespace clause or the counter differs; another tablespace or a column does not."""
    from envy.adapters.db_flashback import norm_create
    t = 'CREATE TABLE `a` (\n  `id` bigint NOT NULL\n){} ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4'
    old = norm_create(t.format(''))
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_system` */').replace('=7', '=9')) == old
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_file_per_table` */')) != old and norm_create(t.format('').replace(' NOT NULL', '')) != old


def test_mask_salt(tmp_path, monkeypatch):
    """db_flashback mask: with no profile salt every run on a machine uses one random salt from the state folder; a profile salt wins."""
    from envy.adapters import db_mask as fb
    monkeypatch.setattr(fb, 'kit_path', lambda name, create=False: str(tmp_path))
    a = fb.machine_salt()
    assert len(a) == 32 and fb.machine_salt() == a and fb.Masker({}).salt == a and fb.Masker({'salt': 'org'}).salt == b'org'
    assert not list(tmp_path.glob('*.part'))
    (tmp_path / 'mask-salt').write_text('')   # an empty salt is refused, never used
    with pytest.raises(RuntimeError, match='is empty'):
        fb.machine_salt()
    from envy.lib import tenant_schema as ts   # a saved dump masked under another salt mode (the old public one) is never reused
    (tmp_path / 'old.sql.profile.json').write_text('{"extends":"personal"}')
    (tmp_path / 'new.sql.profile.json').write_text('{"_salt":"machine-v1"}')
    assert not ts.same_salt(str(tmp_path / 'old.sql'), 'machine-v1') and ts.same_salt(str(tmp_path / 'new.sql'), 'machine-v1')


def test_mask_email_lists():
    """An email or login value with several addresses: each one is masked on its own, whatever the last one's domain; a kept address
    stays, a name beside an address goes, and a cut to the column's width never leaves half an address."""
    from envy.adapters.db_mask import Masker
    m = Masker({'salt': 's', 'passwordHash': 'h'})
    one = m.email('ann@real.co')
    for kind in ('email', 'login'):
        f = lambda v: m.value({'kind': kind}, v)
        assert f('ann@real.co') == one and f('qa@example.com') == 'qa@example.com'
        assert f('ann@real.co, qa@example.com') == f'{one}, qa@example.com' and f('qa@example.com;ann@real.co') == f'qa@example.com;{one}'
        assert f('Ann Real <ann@real.co>, qa@example.com') == f'x x <{one}>, qa@example.com'
        assert f('ann@real.co\nqa@example.com') == f'{one}\nqa@example.com' and f('a@example.com,b@example.org') == 'a@example.com,b@example.org'
        assert 'real' not in f('ann@real.co@example.com') and 'real' not in f('ann@real.co/qa@example.com')
        for v in ('Ann Real, qa@example.com', 'ann%40real.co, qa@example.com', 'ann.real[at]real.co, qa@example.com'):
            assert 'real' not in f(v).lower() and f(v).endswith(', qa@example.com')
        assert f("o'brien@real.co, qa@example.com") == f"{m.email("o'brien@real.co")}, qa@example.com" and f("'ann@real.co','b@example.org'") == f"'{one}','b@example.org'"
    assert all(m.cell(f"'ann@real.co{s}bob@real.co'", {'kind': 'email'}, 40) == f"'{one}'" for s in ',|')


def test_mask_reads_every_insert_form(tmp_path):
    """Each form of an insert is masked (rows on their own lines, IGNORE, REPLACE); one that cannot be read, or whose table or column the dump did
    not define, stops the mask; code in a routine body stays."""
    import io
    from envy.adapters.db_mask import Masker
    from envy.lib.tenant_schema import dump_tables
    head = '-- Table structure for table `u`\nCREATE TABLE `u` (\n  `id` int NOT NULL,\n  `email` varchar(90),\n  `first_name` varchar(90),\n  `note` text\n) ENGINE=InnoDB;\n'

    def run(sql, **prof):
        out, m = io.StringIO(), Masker({'salt': 's', 'passwordHash': 'h', **prof})
        return m.run(io.StringIO(head + sql + '-- Dump completed\n', newline=''), out), out.getvalue()[len(head):], m
    r1, r2 = "(1,'ann@real.co','Realname','call; bob@real.co')", "(2,'cy@real.co','Realname',NULL)"
    want = run(f'INSERT INTO `u` VALUES {r1},{r2};\n')[1]
    assert 'real' not in want.lower() and want.count('@example.com') == 3
    rows = want.split('VALUES ')[1]
    for sql in (f'INSERT INTO `u` VALUES\n{r1},\n{r2};\n', f'INSERT INTO `u` VALUES\r\n{r1},\r\n{r2};\r\n', f'INSERT  IGNORE INTO `u` VALUES {r1},{r2};\n',
                f'REPLACE INTO `u` VALUES {r1}, {r2} ;\n', f'insert into `app`.`u` (`id`, `email`, `first_name`, `note`)\nvalues\n{r1}\n,{r2}\n;\n'):
        done, got, m = run(sql)
        assert done and m.rows == 2 and got.lower().split('values ')[1].split() == rows.lower().split(), (sql, got)
        (tmp_path / 'd.sql').write_text(head + got)
        assert dump_tables(str(tmp_path / 'd.sql')) == {'u': True}   # the load sees its rows
    assert run("INSERT INTO `u` VALUES (1,'ann@real.co','a\nReal;\n','x');\n")[2].rows == 1   # a raw line end and a ';' inside a value
    for sql, why in ((f'INSERT INTO `gone` VALUES {r1};\n', 'gone'), (f'INSERT INTO u VALUES {r1};\n', None), ("INSERT INTO `u` (`id`,`mail`) VALUES (1,'ann@real.co');\n", 'mail'),
                     ("INSERT INTO `u` VALUES (1,'a','b','c','ann@real.co');\n", '5 values'), ('INSERT INTO `u` VALUES (1,"ann@real.co","b","c");\n', 'cannot read'),
                     ("INSERT INTO `u` SET `email`='ann@real.co';\n", 'cannot read'), (f'INSERT INTO `u` VALUES {r1} ON DUPLICATE KEY UPDATE `id`=1;\n', 'cannot read'),
                     (f'INSERT INTO `u` VALUES {r1}; INSERT INTO `u` VALUES {r2};\n', 'cannot read'), (f'SET x=1; INSERT INTO `u` VALUES {r1};\n', 'cannot read'),
                     (f'/*!40000 INSERT INTO `u` VALUES {r1} */;\n', 'cannot read'), (f'INSERT INTO `u` VALUES {r1},\n', 'cannot read')):
        if why is None:   # a bare name is read too
            assert 'real' not in run(sql)[1].lower()
            continue
        with pytest.raises(ValueError, match=f'mask: .*{why}') as x:
            run(sql)
        assert 'real' not in str(x.value).lower()   # the error names no value
    assert run(f'INSERT IGNORE INTO `u` VALUES\n{r1},\n{r2};\n', skipData=['u'])[1] == '-- Dump completed\n'
    code = "DELIMITER ;;\nINSERT INTO `log` VALUES (new.id);\nDELIMITER ;\n"
    assert run(code)[1].startswith(code)


def test_mask_names_stay_on_db_flashback():
    """The mask verb moved to db_mask.py: every moved name still resolves on db_flashback, as the same object."""
    from envy.adapters import db_flashback, db_mask
    assert all(getattr(db_flashback, n) is getattr(db_mask, n) for n in db_flashback._MOVED['db_mask'])


def test_second_tenant_import_leaves_the_first_ones_schema(monkeypatch, tmp_path):
    """Two imports of one tenant: the second is refused while the first runs, and a CREATE that finds a schema never drops it; no train starts meanwhile."""
    from envy.lib import code, config, daemon, db, db_engines, db_presets, procs, state, tenant_models as tm, tenant_schema as ts, verbs
    schemas, ran, second = set(), [], []

    def sql(e, q, *a):
        ran.append(q)
        name = (re.search(r'DATABASE (?:IF EXISTS )?`(\w+)`', q) or [None, ''])[1]
        if q.startswith('CREATE DATABASE'):
            if name in schemas:
                raise RuntimeError(f"ERROR 1007 (HY000): Can't create database '{name}'; database exists")
            schemas.add(name)
        elif q.startswith('DROP DATABASE'):
            schemas.discard(name)
        elif 'SCHEMATA' in q:
            return [['1']] if any(f"'{s}'" in q for s in schemas) else []
        elif 'lower_case_table_names' in q:
            return [['0']]
        elif q.startswith('SELECT COUNT(*)'):
            return [['1']]
        return [['7']] if "`name` = 'kt_new'" in q else []

    def run():
        return list(ts.tenant_import('shop', 'src', 'kt_new', mask='personal'))

    def exe(name, args, *a, **k):
        if 'mask' in args:   # the dump takes minutes: a second session starts the same import, the loop looks for work
            open(args[args.index('--out') + 1], 'w').close()
            if during:
                during.pop()()
        return types.SimpleNamespace(code=0, out='{"tables": 1}', err='')

    def other():
        with monkeypatch.context() as mp, pytest.raises(RuntimeError, match='the env is in use .tenant import'):
            mp.setattr(ts, '_CLAIMED', {})   # another process
            run()
        second.append(1)
        for svc in (None, {'name': 'mysql', 'port': 3307}):   # a down of everything: the claim and the DB stay
            with monkeypatch.context() as mp:
                for o, n, v in ((db, 'db_svc', lambda e: svc), (config, 'env_services', lambda e: [svc] if svc else []), (config, 'managed', lambda s: True),
                                (procs, 'healthy', lambda *a: True), (procs, 'stop_svc', lambda *a: pytest.fail('the DB of a running import was stopped'))):
                    mp.setattr(o, n, v)
                verbs._v_down({'e': 'shop', 'services': []})
            assert list(state.read_state('shop')['holds']) == ['tenant import kt_new']
        state.update_state('shop', lambda x: x['requests'].append({'id': 'q', 'kind': 'refresh', 'status': 'queued'}))
        assert not daemon._loop_train('shop', state.read_state('shop')).get('train') and not started
    during, started = [other], []
    for o, n, v in ((ts, 'tenant_cfg', lambda e: {'schema': 'adm', 'table': 'tenant', 'key': 'id', 'name': 'name', 'idColumns': [], 'nameColumns': []}), (ts, '_sql', sql),
                    (ts, 'get_import_cfg', lambda e: {'template': 'Acme'}), (ts, 'get_tenant_rows', lambda e: [{'id': '1', 'name': 'Acme'}]),
                    (ts, 'get_import_source', lambda *a: {'cfg': {'maxMB': 9}, **dict.fromkeys(('host', 'port', 'user', 'password'), 'x')}),
                    (ts, 'src_sql', lambda c, e, q: [['1']] if 'read_only' in q else [['1', '0.5', '1']] if 'COUNT(*)' in q else [['utf8mb4', 'c']]),
                    (ts, 'get_tenant_clone_sql', lambda *a: {'sql': 'INSERT', 'counts': []}), (ts.paths, 'kit_path', lambda *a, **k: str(tmp_path)), (ts.proc, 'run_exe', exe),
                    (db_engines, 'db_conn', lambda e: {}), (config, 'env_vars', lambda *a: {}), (config, 'event', lambda *a, **k: None), (config, 'get_env_cfg', lambda e: {}),
                    (db, 'new_mark', lambda *a: None), (db, 'reset_missing_routines', lambda *a: []), (code, 'restore_after', lambda *a, **k: []),
                    (db_presets, 'test_cascade_guard', lambda e: False), (procs, 'start_pwsh', lambda *a: started.append(1) or os.getpid())):
        monkeypatch.setattr(o, n, v)
    assert run()[-1].startswith('[shop] tenant kt_new imported') and second and schemas == {'kt_new'}
    assert not state.read_state('shop')['holds'] and daemon._loop_train('shop', state.read_state('shop')).get('train') and started   # over: the queue goes on
    state.update_state('shop', lambda x: x.update(train=None))
    during.append(lambda: schemas.add('kt_two'))   # made by hand while the dump ran
    with pytest.raises(RuntimeError, match='kt_two was not created.*database exists'):
        list(ts.tenant_import('shop', 'src', 'kt_new', as_='kt_two', mask='personal', refresh=True))
    assert schemas == {'kt_new', 'kt_two'} and not [q for q in ran if q.startswith('DROP DATABASE')] and not state.read_state('shop')['holds']

    held = []
    with monkeypatch.context() as mp:   # the verb: its import and the migrations after it are one claim
        mp.setattr(tm, 'tenant_model', lambda e, verb, a=None: list(ts.tenant_import(e, a['from'], a['tenant'], mask=a['mask'])) if verb == 'import' else [])
        mp.setattr(config, 'get_env_cfg', lambda e: {'db': {'migrations': {'runAt': 'cmd', 'cmd': 'x'}}})

        def cmd(*a):
            state.update_state('shop', lambda x: x['requests'].append({'id': 'c', 'kind': 'refresh', 'status': 'queued'}))
            assert not daemon._loop_train('shop', state.read_state('shop')).get('train')
            state.update_state('shop', lambda x: x['requests'].clear())
            return held.append(list(state.read_state('shop')['holds'])) or 1
        mp.setattr(db, 'run_shell', cmd)
        mp.setattr(config, 'log_file', lambda e, n: str(tmp_path / n))
        mp.setattr(state, 'state_file', lambda e: str(tmp_path / 'st2.json'))
        schemas.clear()
        with pytest.raises(RuntimeError, match='kt_new imported, but db.migrations.cmd failed'):
            tm._tenant_import({'from': 'src', 'tenant': 'kt_new', 'mask': 'personal'}, 'shop', False)
        assert held == [['tenant import kt_new']] and not state.read_state('shop')['holds'] and not ts._CLAIMED
        begun = []

        def migrating(*a):   # the restarted service may need a build, a train of its own: that one is not held up
            begun.append((list(state.read_state('shop')['holds']), daemon._loop_train('shop', state.read_state('shop')).get('train')))
            return False
        for o, n, v in ((config, 'get_env_cfg', lambda e: {'tenants': {'import': {'restart': ['api']}}, 'db': {'migrations': {'runAt': 'start'}}}), (config, 'closure', lambda e, n: n),
                        (config, 'env_services', lambda e: []), (verbs, 'ensure_loop', lambda e: None), (verbs, 'wait_up', migrating)):
            mp.setattr(o, n, v)
        state.update_state('shop', lambda x: x['requests'].append({'id': 'q', 'kind': 'refresh', 'status': 'queued'}))
        schemas.clear()
        with pytest.raises(RuntimeError, match='kt_new imported, but api did not come up'):
            tm._tenant_import({'from': 'src', 'tenant': 'kt_new', 'mask': 'personal'}, 'shop', False)
        assert 'tenant import kt_new' in begun[0][0] and begun[0][1], begun
        state.update_state('shop', lambda x: x.update(train=None))
        with pytest.raises(RuntimeError, match='its claim on the env is gone'):
            with ts._claim_env('shop', 'tenant drop', ['kt_new']) as busy:
                state.update_state('shop', lambda x: x['holds'].clear())
                busy()

    def dead(x):   # its process is gone: nothing waits for it
        x['holds']['tenant import kt_x'] = {'services': [], 'agent': 'a', 'tenant': 'kt_x', 'pid': 999999999}
    state.update_state('shop', dead)
    state.update_state('shop', lambda x: state.prune(x, 'shop'))
    assert not state.read_state('shop')['holds']


def test_a_release_that_runs_again_keeps_its_restore_point(monkeypatch, tmp_path):
    """A release that died or could not go back after its migrations runs again under the same number: its mark keeps the position and the table copies
    from before them; one whose migrations never ran, or whose restore passed, gets a new mark."""
    from envy.lib import code, config, daemon, db, db_presets, shared_builds, state
    pos, cut, sch, tool, tags = [100], [], ['kt_a'], [], []

    def sliced(e, args, *a, **k):
        cut.append(pos[0])
        return {'bytes': 1}
    for o, n, v in ((state, 'state_file', lambda e: str(tmp_path / 'st.json')), (code, 'mig_root', lambda e: str(tmp_path)), (config, 'log_file', lambda e, n: str(tmp_path / n)),
                    (config, 'event', lambda *a, **k: None), (config, 'get_env_cfg', lambda e: {}), (db, 'marks_on', lambda e: True), (db, 'snap_on', lambda e: False),
                    (db, 'db_svc_down', lambda e: False), (db, 'get_data_scopes', lambda e: list(sch)), (code, 'mig_tag_rollback', lambda e, *a: tags.append(a)), (db, 'env_schemas', lambda e: ['kt_a']),
                    (db_presets, 'get_db_pos', lambda e: f'binlog.1:{pos[0]}'), (db_presets, 'test_cascade_guard', lambda e: False), (db_presets, 'db_sql', lambda *a: []),
                    (db_presets, 'db_fb', sliced), (db_presets, 'run_db_flashback', lambda *a: {'applied': True}), (code, 'test_mig_tool_rollback', lambda e: bool(tool)),
                    (code, 'get_mig_touched', lambda *a: {'via': 'diff', 'items': [{'table': tb, 'kind': 'rows'} for tb in touched]}), (code, 'reset_edited_checksums', lambda *a: []),
                    (code, 'restore_after', lambda *a, **k: []), (daemon, 'phase', lambda *a, **k: None), (daemon.proc, 'git', lambda *a, **k: types.SimpleNamespace(out='h'))):
        monkeypatch.setattr(o, n, v)

    def run(migrates=True):   # one release worker, up to its first start of the new code
        pos[0] += 100
        c = types.SimpleNamespace(e='shop', new_n=2, notes=[], st=state.read_state('shop'), st2=state.read_state('shop'), repo_out={'api': f'sha{pos[0]}'}, ok=['api'], mig_repos=['api'], block=[],
                                  affected=[], env_repos={'api': {'wt': 'w', 'target': 'main'}}, new_layers={}, cur={})
        daemon._train_release_mark(c)
        if migrates:
            daemon._train_mig_checks(c)
        return db.find_mark(state.read_state('shop'), 'release-2', 0), '; '.join(c.notes)
    touched = ['t']
    assert run(migrates=False)[0]['pos'] == 'binlog.1:200'
    m, _ = run()   # nothing had run on the DB: a new mark
    assert m['pos'] == 'binlog.1:300' and cut == [200, 300]
    touched.append('late')
    m, notes = run()   # the first run died after its migrations
    assert m['pos'] == 'binlog.1:300' and cut == [200, 300] and m['slices']['tables'] == ['t'], (m, cut)
    assert m['repos'] == {'api': 'sha400'}   # restore to it deploys the code that went live, not the failed run's
    assert 'mark release-2 kept' in notes and 'no copy of late' in notes, notes
    assert not db.restore_db('shop', m, ['kt_a'], {})
    m, notes = run()   # back at the mark: what is written since then stays out of the next way back
    assert m['pos'] == 'binlog.1:500' and cut[-1] == 500 and m['slices']['tables'] == ['t', 'late'] and 'kept' not in notes, (m, notes)
    tool.append(1)
    sch.append('kt_b')
    db.restore_db('shop', m, ['kt_a'], {})
    run(), run()   # 600, then kept: the migration tool's tag stays where it was too
    m = db.find_mark(state.read_state('shop'), 'release-2', 0)
    assert m['pos'] == 'binlog.1:600' and len(tags) == 1
    with monkeypatch.context() as mp:   # the registry cannot be read (no scopes, no error): the server still lists kt_b
        mp.setattr(db, 'get_data_scopes', lambda e: [])
        mp.setattr(db_presets, 'db_sql', lambda e, q, *a: [['kt_a'], ['kt_b']] if 'SCHEMATA' in q else [])
        assert not db.restore_db('shop', m, ['kt_a'], {})
    assert run()[0]['pos'] == 'binlog.1:600'
    sch.remove('kt_b')   # a tenant dropped since: the restore brings back all that is there
    assert not db.restore_db('shop', m, ['kt_a'], {}) and run()[0]['pos'] == 'binlog.1:900'
    with monkeypatch.context() as mp:   # a snapshot engine
        mp.setattr(db, 'snap_on', lambda e: True)
        for o, n, v in ((db_presets, 'db_engine', lambda *a: {}), (db_presets, 'get_db_engine', lambda e: {}), (db, 'env_schemas', lambda e: ['kt_a'])):
            mp.setattr(o, n, v)
        assert not db.restore_db('shop', db.find_mark(state.read_state('shop'), 'release-2', 0), ['kt_a'], {})
    assert not db.find_mark(state.read_state('shop'), 'release-2', 0).get('ran')
    state.update_state('shop', lambda x: x.update(pendingMarks=[{'name': 'release-3'}]))   # its DB was down: taken at the next start
    db.set_mark_ran('shop', 'release-3')
    assert state.read_state('shop')['pendingMarks'][0]['ran']
    db.take_pending('shop', state.read_state('shop')['pendingMarks'][0])
    st = state.read_state('shop')
    assert not st['pendingMarks'] and db.find_mark(st, 'release-3', 0)['ran']
    at = db.find_mark(st, 'release-3', 0)['pos']
    pos[0] += 100
    db.new_mark('shop', 'release-3', 'release')   # that release runs again: its way back stays
    assert db.find_mark(state.read_state('shop'), 'release-3', 0)['pos'] == at


def _mem_state(monkeypatch, state, st):
    monkeypatch.setattr(state, 'read_state', lambda e: st)
    monkeypatch.setattr(state, 'update_state', lambda e, change: change(st))
    return st


@pytest.mark.parametrize('model', ['schema', 'database'])
def test_a_failed_tenant_list_stops_mark_slice_and_restore(monkeypatch, model):
    """A failed or late query of the tenant databases raises through the scopes: no mark, slice or restore of the admin schema alone."""
    from envy.lib import code, config, db, db_presets, state, tenant_models, tenant_schema
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: {'db': {'name': 'adm'}, 'tenants': {'model': model}})
    monkeypatch.setattr(tenant_schema, 'tenant_cfg', lambda e: {'schema': 'adm', 'table': 'tenant'})
    monkeypatch.setattr(db_presets, 'db_sql', lambda *a, **k: [['adm'], ['ten_a']])
    monkeypatch.setattr(tenant_schema, 'get_tenant_rows', lambda e: [{'name': 'ten_a'}])
    st = _mem_state(monkeypatch, state, {'marks': []})
    assert db.get_data_scopes('shop') == ['adm', 'ten_a']
    if model == 'schema':   # a registry table that is not there yet is an empty list, not a failed one
        monkeypatch.setattr(db_presets, 'db_sql', lambda e, q, *a, **k: [] if 'information_schema.TABLES' in q else [['adm'], ['ten_a']])
        assert db.get_data_scopes('shop') == ['adm']
        monkeypatch.setattr(db_presets, 'db_sql', lambda *a, **k: [['adm'], ['ten_a']])

    def late(e):
        raise RuntimeError('mysql: no answer in 120 s')
    monkeypatch.setattr(tenant_schema, 'get_tenant_rows', late)
    monkeypatch.setattr(db, 'marks_on', lambda e: True)
    monkeypatch.setattr(db, 'db_svc_down', lambda e: False)
    monkeypatch.setattr(db, 'snap_on', lambda e: False)
    monkeypatch.setattr(db_presets, 'test_cascade_guard', lambda e: False)
    monkeypatch.setattr(db_presets, 'get_db_pos', lambda e: 'b.1:9')
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    for call in (lambda: db.new_mark('shop', 'm1', 'owner'), lambda: db.get_mark_scopes('shop', {'schemas': ['adm', 'ten_a']}),
                 lambda: code.save_slices('shop', 'm1', {})):
        with pytest.raises(RuntimeError, match='(?s)tenant databases could not be listed.*db.schemasQuery.*no answer'):
            call()
    assert st['marks'] == []


def _live_db(monkeypatch, mysqld, schemas):
    """envy's marks and restores on the test mysqld with an in-memory state: (state, mark by name, restore -> its error or None)."""
    from envy.lib import config, db, shared_builds as sb, state
    cfg = {'db': {'engine': 'mysql', 'host': '127.0.0.1', 'port': mysqld.port, 'user': 'root', 'schemas': schemas}}
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: cfg)
    monkeypatch.setattr(config, 'env_vars', lambda e, s: {'MYSQL_PWD': ''})
    monkeypatch.setattr(config, 'env_services', lambda e: [])
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    st = _mem_state(monkeypatch, state, {'marks': [], 'undone': [], 'release': {}})
    mark = lambda n: next(m for m in st['marks'] if m['name'] == n)

    def back(n, schemas):
        plan = sb.get_restore_plan('shop', mark(n), schemas)
        return '; '.join(plan['refused']) or db.restore_db('shop', mark(n), schemas, plan)
    return st, mark, back


@pytest.mark.real
def test_restore_of_one_schema_and_of_a_truncated_table(kit_env, monkeypatch, mysqld):
    """On the test mysqld: a table a migration truncated comes back from its slice, rows the new ones reuse the ids of too; a restore of
    one schema leaves the other one's range and later marks usable, and refuses a later mark for the schema it no longer holds."""
    from envy.lib import code, db
    st, mark, back = _live_db(monkeypatch, mysqld, ['kt_a', 'kt_b'])
    sql = mysqld.sql
    rows = lambda s: sql(f"SELECT CONCAT(id, v) FROM {s}.t ORDER BY id")
    for s in ('kt_a', 'kt_b'):
        sql(f"CREATE DATABASE {s}; CREATE TABLE {s}.t (id int AUTO_INCREMENT PRIMARY KEY, v varchar(9)); INSERT INTO {s}.t (v) VALUES ('x'), ('y')")
    db.new_mark('shop', 'm0', 'owner')
    sql("UPDATE kt_a.t SET v = 'x2' WHERE id = 1; UPDATE kt_b.t SET v = 'b2' WHERE id = 1")
    db.new_mark('shop', 'm1', 'release')
    mark('m1')['slices'] = code.save_slices('shop', 'm1', {'r': {'items': [{'table': 't', 'kind': 'table', 'columns': []}]}})
    sql("DELETE FROM kt_a.t WHERE id = 2; TRUNCATE TABLE kt_a.t; INSERT INTO kt_a.t (v) VALUES ('new'); UPDATE kt_b.t SET v = 'b3' WHERE id = 1")
    try:
        assert back('m0', ['kt_a']) is None and rows('kt_a') == ['1x', '2y'] and db.RESTORE_FALLBACK == []
        assert rows('kt_b') == ['1b3', '2y'] and [m['name'] for m in st['marks']] == ['m0', 'm1']
        assert 'no longer holds kt_a' in back('m1', ['kt_a', 'kt_b']) and rows('kt_a') == ['1x', '2y']
        assert back('m1', ['kt_b']) is None and rows('kt_b') == ['1b2', '2y']
        assert back('m0', ['kt_b']) is None and rows('kt_b') == ['1x', '2y'] and [m['name'] for m in st['marks']] == ['m0']
        assert back('m0', ['kt_a', 'kt_b']) is None and rows('kt_a') == rows('kt_b') == ['1x', '2y']
    finally:
        sql('DROP DATABASE kt_a; DROP DATABASE kt_b')


@pytest.mark.real
def test_restore_undoes_rows_its_slice_already_held(kit_env, monkeypatch, mysqld):
    """Rows written between the mark and its slice are in the slice: gone after a restore, also when the range was undone before. A table
    name in another case and a schema dropped and made again count as emptied; the tables without a slice are named."""
    from envy.lib import code, db
    st, mark, back = _live_db(monkeypatch, mysqld, ['kt_c'])
    sql = mysqld.sql
    rows = lambda: sql("SELECT CONCAT(id, v) FROM kt_c.t ORDER BY id")
    make = "CREATE TABLE kt_c.t (id int AUTO_INCREMENT PRIMARY KEY, v varchar(9));"
    other = 'KT_C.T' if sql('SELECT @@lower_case_table_names')[0] == '1' else 'kt_c.t'
    sql(f"CREATE DATABASE kt_c; {make} INSERT INTO kt_c.t (v) VALUES ('x'), ('y'), ('z')")
    try:
        db.new_mark('shop', 'm1', 'release')
        sql("INSERT INTO kt_c.t (v) VALUES ('late'); UPDATE kt_c.t SET v = 'y2' WHERE id = 2; DELETE FROM kt_c.t WHERE id = 3")
        mark('m1')['slices'] = code.save_slices('shop', 'm1', {'r': {'items': [{'table': 't', 'kind': 'table', 'columns': []}]}})
        sql(f"UPDATE kt_c.t SET v = 'x2' WHERE id = 1; TRUNCATE TABLE {other}; INSERT INTO kt_c.t (v) VALUES ('new')")
        assert back('m1', ['kt_c']) is None and rows() == ['1x', '2y', '3z'] and db.RESTORE_FALLBACK == []
        sql(f"DROP DATABASE kt_c; CREATE DATABASE kt_c; {make} INSERT INTO kt_c.t (v) VALUES ('new')")
        assert back('m1', ['kt_c']) is None and rows() == ['1x', '2y', '3z']
        assert [f['table'] for f in db.RESTORE_FALLBACK] == ['kt_c.*']
    finally:
        sql('DROP DATABASE IF EXISTS kt_c')
