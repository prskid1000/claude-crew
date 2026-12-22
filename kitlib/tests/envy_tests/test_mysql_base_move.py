"""mysql-base-move: envy/lib/mysql_base_move.py (lane ini, the kit.local.json edit, dry run and refusals, -Rename / -Rollback, -Ids nn),
envy lane ids (laneIds bird / nn), the lane pick, the lane standard rows and lane resync, seed on a down DB, db_flashback offline parsing (touched slices, CREATE text, inverse ALTER), tenant plan / clone SQL / drop refusals, kitlib/tests/mysqld.py (the one test mysqld: lock takeover, holder exit, strays). Usage: python -X utf8 kitlib/tests/kit_tests.py --area mysql-base-move. Exit codes: pytest's (0 pass, 1 a test failed)."""
import glob, json, os, re, socket, subprocess, sys, time, types
import os.path as osp

import pytest

from conftest import SRC, copy_kit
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
def mk(tmp_path_factory):
    """A kit copy (skills/) to run mysql_base_move.py from, its test home beside it."""
    base = tmp_path_factory.mktemp('mbm')
    k = copy_kit(str(base / '.claude'), ['skills/', 'kitlib/'])
    os.makedirs(base / 'home', exist_ok=True)
    return k


def mbm(k, *args):
    return entry(k, 'envy', *args, script='lib/mysql_base_move.py')


def test_new_base_ini():
    from envy.lib.mysql_base_move import new_base_ini
    assert ' '.join(new_base_ini(TPL, 3316, 'D:/x/mysql-docs')) == (
        '[client] port=3316 [mysqld] innodb_doublewrite=OFF innodb_flush_log_at_trx_commit=2 general_log=0 slow_query_log=0 innodb_redo_log_capacity=64M '
        'binlog_row_metadata=FULL innodb_file_per_table=OFF innodb_adaptive_flushing=OFF innodb_io_capacity=100 innodb_io_capacity_max=200 sync_binlog=0 '
        'port=3316 datadir=D:/x/mysql-docs innodb_buffer_pool_size=1G log-bin=binlog')


def test_apply_writes_only_what_is_kept():
    with open(osp.join(SRC, 'kitlib', 'envy', 'lib', 'mysql_base_move.py'), encoding='utf-8') as fh:
        t = fh.read()
    assert "'--initialize-insecure'" in t and "'--single-transaction', '--no-tablespaces', '--routines', '--triggers', '--events'" in t
    assert not re.search('CLONE LOCAL|DROP DATABASE|INSTALL PLUGIN', t)
    assert "'--skip-log-bin', '--innodb-file-per-table=ON'" in t


def test_lane_standard_before(envy_conf):
    envy_conf(base_cfg())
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
    changed = m.update_base_move_config(cfg, ['shop:3305', 'docs:3316'], 3306, 'D:/s/lanes', m.DEFAULT_BIRDS)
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
        m.update_base_move_config(cfg, ['shop:3305', 'docs:3316'], 3306, 'D:/s/lanes', m.DEFAULT_BIRDS)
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


def test_config_apply_backup(mk, moved):
    kd, cf, _ = moved
    cc = osp.join(kd, 'cfg-copy.json')
    with open(cf, encoding='utf-8') as a, open(cc, 'w', encoding='utf-8') as b:
        b.write(a.read())
    r = mbm(mk, '-Config', '-Apply', '-ConfigFile', cc)
    assert 'written:' in r.out and osp.isfile(cc + '.bak') and not glob.glob(cc + '.bak-*'), r.out


@pytest.mark.real   # the area's smoke: envy's mysql_base_move.py as a child process
def test_dry_run(mk, moved):
    _, cf, ld = moved
    out = mbm(mk, '-Lanes', ld, '-Bin', ld, '-ConfigFile', cf).out
    assert 'shop: copy its schemas :3306 ->' in out and re.search(r'\w+_admin\.db_pool -> :3316', out) and 'mysql-shop-falcon exists' in out, out
    assert re.search(r'missing .*mysqld(\.exe)?', out) and 'net stop MySQL80' in out
    assert not osp.exists(f'{ld}/mysql-docs') and not osp.exists(f'{ld}/mysql-docs.ini')


def test_apply_and_only_refused(mk, moved):
    _, cf, ld = moved
    assert mbm(mk, '-Lanes', ld, '-Bin', ld, '-ConfigFile', cf, '-Apply').returncode == 1
    assert '-Only is a trial: pass a scratch -Lanes' in mbm(mk, '-Bin', ld, '-ConfigFile', cf, '-IniFrom', f'{ld}/mysql-docs2.ini', '-Only', 'testtenant').out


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
    assert verbs._lane_names() == ['shop-falcon', 'shop-kestrel', 'shop-osprey']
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
    assert verbs._lane_names() == ['lane-01', 'lane-02', 'lane-11']
    mbm(mk, '-Rename', '-Rollback', *R['a'], '-ConfigFile', nn)
    assert osp.exists(f'{wl}/shop-kestrel.json') and osp.exists(f'{wl}/desk-falcon.json') and not osp.exists(f'{wl}/lane-02.json')
    assert get_json(nn)['localEnv']['laneIds'] == 'bird'


@pytest.mark.skipif(os.name != 'nt', reason='an open file blocks a move only on Windows')
def test_rename_fails_midway(mk, ren, nn):
    R = ren
    wl, lg, ln = R['wl'], R['lg'], R['ln']
    with open(f'{lg}/shop-kestrel-api.log', 'a', encoding='utf-8'):   # a locked log: the move throws midway
        r = mbm(mk, '-Rename', '-Ids', 'nn', '-Apply', *R['a'], '-ConfigFile', nn)
    mid = osp.exists(f'{wl}/lane-02.json') and osp.exists(f'{ln}/rename-journal.json') and get_json(nn)['localEnv']['laneIds'] == 'bird'
    mbm(mk, '-Rename', '-Rollback', *R['a'], '-ConfigFile', nn)
    assert r.returncode != 0 and mid, r.out
    assert osp.exists(f'{wl}/shop-kestrel.json') and not osp.exists(f'{wl}/lane-02.json')


# ---- kitlib/tests/mysqld.py (the one kit-test mysqld; kitlib/tests/mysqld.py before)
HOLD = '''import sys, time, datetime
sys.path.insert(0, sys.argv[1]); import mysqld
d, run, age = sys.argv[2], sys.argv[3], float(sys.argv[4])
l = mysqld.enter_lock(d, 0)
s = mysqld.read_state(d); s['lock']['run'] = s['lock']['holder'] if run == 'self' else run
s['lock']['at'] = (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=age)).isoformat(); mysqld.save_state(d, s)
open(d + '/held', 'w').close(); time.sleep(60)
'''


def test_mysqld_lock_takeover(tmp_path, capsys):
    import mysqld
    got = []
    for run, age, wait in (('1:1', 0, 0.5), ('self', 20, 0.05)):
        d = tmp_path / f'lock-{len(got)}'
        d.mkdir()
        hp = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', HOLD, osp.join(SRC, 'kitlib', 'tests'), str(d), run, str(age)])   # hidden-ok: the runner's console
        try:
            for _ in range(100):
                if (d / 'held').exists():
                    break
                time.sleep(0.2)
            try:
                mysqld.enter_lock(str(d), wait).release()
                res = 'got'
            except RuntimeError as e:
                res = f'threw {e}'
            got.append(capsys.readouterr().err.strip() + ' / ' + res)
        finally:
            hp.kill()
            hp.wait(10)
    assert re.search(r'outlived its run 1:1: ended, lock taken over .*/ got$', got[0], re.S), got
    assert re.search(r'WATCH test mysqld lock held 2\d min by \d+:\d+ .* / threw .*held 0\.05 min by \d+:\d+', got[1], re.S), got


def test_mysqld_exit_holder(tmp_path):
    import mysqld
    import psutil
    d = str(tmp_path)
    me, par = mysqld.proc_stamp(os.getpid()), mysqld.proc_stamp(psutil.Process().ppid())
    own = []
    for o in (me, par):
        mysqld.save_state(d, {'server': '1:1', 'port': 1, 'key': 'k', 'data': 'd', 'holders': [me, par], 'owner': o, 'starts': []})
        mysqld.exit_holder(d, os.getpid())
        s = mysqld.read_state(d)
        own.append(f"{s['server'] or ''}|{','.join(s['holders'])}")
    keys = set(s)
    mysqld.save_state(d, {'server': '1:1', 'port': 1, 'key': 'k', 'data': 'd', 'holders': [par], 'owner': par, 'starts': []})
    held, t0 = mysqld.enter_lock(d, 0), time.time()
    try:
        mysqld.exit_holder(d, os.getpid())
    finally:
        held.release()
    own.append(f"{mysqld.read_state(d)['server']}|{int(time.time() - t0)} s")
    mysqld.save_state(d, {'server': '1:1', 'port': 1, 'key': 'k', 'data': 'd', 'holders': [me], 'owner': me, 'starts': []})
    held, t0 = mysqld.enter_lock(d, 0), time.time()   # the starter's end waits wait_minutes for a lock another suite holds, then returns
    try:
        mysqld.exit_holder(d, os.getpid(), wait_minutes=0.02)
    finally:
        held.release()
    own.append(f"{mysqld.read_state(d)['server']}|{time.time() - t0 < 30}")
    with open(osp.join(SRC, 'skills', 'bossy', 'references', 'state.md'), encoding='utf-8') as fh:
        row = re.search(r'`kit-tests-db` \|[^|]+\| `json v\d+: ([^`]+)`', fh.read()).group(1).split(' ')
    assert own == [f'|{par}', f'1:1|{par}', '1:1|0 s', '1:1|True'], own
    assert len(row) >= 3 and not [k for k in row if k not in keys], (row, keys)


def test_mysqld_nested_home(tmp_path, monkeypatch):
    import mysqld
    outer = mysqld.mysql_home()
    nest = tmp_path / 'nest'
    (nest / 'kitlib' / 'crafty').mkdir(parents=True)
    subprocess.run(['git', '-C', str(nest), 'init', '-q'], check=True)
    with open(osp.join(SRC, 'kitlib', 'crafty', 'kit.example.json'), 'rb') as a, open(nest / 'kitlib' / 'crafty' / 'kit.example.json', 'wb') as b:
        b.write(a.read())
    monkeypatch.setenv('KIT_TEST_MYSQL_HOME', outer)
    got = mysqld.mysql_home(str(nest))
    assert got == outer and not got.startswith(str(nest))


class _P:
    def __init__(self, pid, ppid, cmd):
        self.info = {'pid': pid, 'ppid': ppid, 'name': 'mysqld.exe', 'cmdline': cmd.split(' ')}


def test_mysqld_one_holder_and_strays(tmp_path, monkeypatch):
    import mysqld
    import psutil
    held = mysqld.enter_lock(str(tmp_path), 0)
    try:
        mysqld.enter_lock(str(tmp_path), 0).release()
        second = 'got it'
    except RuntimeError:
        second = 'refused'
    finally:
        held.release()
    rt = get_json(osp.join(SRC, 'kitlib', 'crafty', 'kit.example.json'))['_paths']['runtimeDir']
    fakes = [_P(10, 1, '"mysqld.exe" --no-defaults "--datadir=D:\\k\\.state\\kit-tests\\mysql" --port=1'),
             _P(11, 10, 'mysqld.exe --no-defaults --datadir=D:\\k\\.state\\kit-tests\\mysql'),
             _P(20, 2, f'mysqld.exe --no-defaults "--datadir=D:\\w\\{rt}\\work\\tests\\mysqld-77" --port=2'),
             _P(30, 3, 'mysqld.exe --defaults-file=C:\\ProgramData\\my.ini')]
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs=None: iter(fakes))
    st = mysqld.strays('10:5')
    assert second == 'refused' and len(st) == 1 and re.match(r'^20 .*mysqld-77$', st[0]), st


def test_seed_refuses_when_db_down(monkeypatch, capsys):
    """seed on a lane whose DB is down prints one fix line, exits 1 and runs no item."""
    from envy.lib import db, verbs
    monkeypatch.setattr(db, 'db_port_down', lambda e: f'[{e}] nothing listens on the env DB port 3307 (db.port). Fix: envy.py up -Env {e} -Services mysql (owner)')
    monkeypatch.setattr(db, 'db_svc', lambda e: {'name': 'mysql'})
    monkeypatch.setattr(db, 'run_seed', lambda *a, **k: pytest.fail('seed ran with the DB down'))
    with pytest.raises(SystemExit) as ex:
        verbs._v_seed({'e': 'shop-kestrel', 'check': False})
    out = capsys.readouterr().out
    assert ex.value.code == 1 and 'use -Env shop-kestrel -Services mysql, then seed again' in out, out


def test_down_and_restart_keep_the_db_of_a_train(monkeypatch):
    """down while a train runs (or starts while the dependents stop) leaves the DB up and stops the rest; restart of it refuses; a train waiting for leases holds nothing."""
    from envy.lib import config, db, procs, state, verbs
    run, stopped = {'id': 't1', 'phase': 'restore to m1: code'}, []
    st = {'train': run, 'services': {}, 'leases': {}, 'holds': {}}
    svcs = [{'name': 'mysql', 'port': 3307}, {'name': 'api'}]
    monkeypatch.setattr(config, 'env_services', lambda e: svcs)
    monkeypatch.setattr(config, 'dependents', lambda e, n: [])
    monkeypatch.setattr(config, 'managed', lambda s: True)
    monkeypatch.setattr(db, 'db_svc', lambda e: svcs[0])
    monkeypatch.setattr(state, 'read_state', lambda e: st)
    monkeypatch.setattr(state, 'prune', lambda x, e: None)
    monkeypatch.setattr(state, 'update_state', lambda e, f: f(st))
    monkeypatch.setattr(procs, 'healthy', lambda e, s: True)

    def stop(e, s, why):
        stopped.append(s['name'])
        st['train'] = run
    monkeypatch.setattr(procs, 'stop_svc', stop)
    for train, want in ((run, ['api']), (None, ['api']), ({**run, 'phase': 'waiting for leases (code)'}, ['api'])):
        st['train'] = train
        stopped.clear()
        verbs._v_down({'e': 'shop', 'services': []})
        assert stopped == want, train
    stopped.clear()
    with pytest.raises(RuntimeError, match='mysql stays up: train t1'):
        verbs._v_restart({'e': 'shop', 'services': ['api', 'mysql']})
    st['train'] = {**run, 'phase': 'waiting for leases (code)'}
    assert not stopped and not state.db_hold('shop', 'mysql')


@pytest.mark.parametrize('case', ['ok', 'part', 'plan', 'restore-fails'])
def test_run_restore_order_and_failures(monkeypatch, case):
    """The DB is up again before the final plan, its error is in the result, and restore.after runs only after a good restore (no deletes when the registry is left out)."""
    from envy.lib import daemon, db, state
    log, plans, out = [], [], {}

    def plan(*a):
        log.append('plan')
        plans.append(1)
        if case == 'plan' and len(plans) == 2:
            raise RuntimeError('no db')
        return {'steps': [], 'statements': 0}
    for mod, name, f in ((daemon, 'phase', lambda *a, **k: None), (daemon, '_tree_stopped', lambda: []), (daemon, 'record_train', lambda t: out.update(t['results'])),
                         (daemon.config, 'env_repos', lambda e: {}), (daemon.config, 'env_services', lambda e: []), (daemon.config, 'get_env_cfg', lambda e: {}),
                         (daemon.procs, 'ensure_db_up', lambda e, n: log.append('up')), (daemon.shared_builds, 'get_restore_plan', plan),
                         (db, 'find_mark', lambda *a: {'name': 'm1'}), (db, 'restore_fallback', lambda e: None), (state, 'update_state', lambda e, f: f({})),
                         (db, 'restore_db', lambda *a, **k: log.append('restore') or ('row flashback failed: x' if case == 'restore-fails' else None)),
                         (daemon.code, 'get_registry_scope', lambda e: 'adm'), (daemon.code, 'restore_after', lambda e, m, purge: log.append(f'after purge={purge}') or [])):
        monkeypatch.setattr(mod, name, f)
    daemon.run_restore({'leases': {}, 'release': {}}, {'id': 'r1', 'schemas': ['t1'] if case == 'part' else ['adm', 't1']})
    tail = {'ok': ['restore', 'after purge=True'], 'part': ['restore', 'after purge=False'], 'plan': [], 'restore-fails': ['restore']}[case]
    assert log == ['up', 'plan', 'up', 'plan'] + tail, log
    want = {'plan': ('failed', 'no db; the DB is unchanged'), 'restore-fails': ('failed', 'row flashback failed: x')}.get(case, ('live', 'DB and code at mark m1'))
    assert out['r1']['outcome'] == want[0] and want[1] in out['r1']['message'], out


def test_restore_after_runs_the_tenant_orphans(monkeypatch):
    """restore.after with tenants.links: the orphan rows are deleted and each line is a note; purge False only lists them."""
    from envy.lib import code, config, tenant_schema as ts
    cfg = {'tenants': {'model': 'schema', 'schema': 'adm', 'links': [{'table': 'site', 'tenant': 'tenant', 'column': 'site_id', 'target': 'website.id'}]}}
    ran = []

    def sql(e, q, *a):
        ran.append(q)
        return [['t1']] if 'SCHEMATA' in q or 'DISTINCT' in q else [['2']] if 'COUNT(*)' in q else []
    monkeypatch.setattr(config, 'get_env_cfg', lambda e: cfg)
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    monkeypatch.setattr(ts, 'tenant_cfg', lambda e: cfg['tenants'])
    monkeypatch.setattr(ts, '_sql', sql)
    assert code.restore_after('shop', 'm1', purge=False)[-1].endswith('(dry run)') and not [q for q in ran if q.startswith('DELETE')]
    out = code.restore_after('shop', 'm1')
    assert out[-1] == '[shop] tenant orphans deleted: 2 row(s)' and ran[-1].startswith('DELETE FROM `adm`.`site`'), out


def test_tenant_plan_clone_and_drop(monkeypatch):
    """tenant_schema on a stub registry (tenant <- site.tenant_id): the plan walks the FK; the clone inserts the tenant row first and
    maps site.tenant_id to its new id; drop refuses unknown and kept names and drops the listed spelling; an FK walk past its bound refuses."""
    from envy.lib import config, db, state, tenant_schema as ts
    cfg = {'schema': 'adm', 'table': 'tenant', 'key': 'id', 'name': 'name', 'idColumns': [], 'nameColumns': []}
    fks = [['site', 'tenant_id', 'tenant', 'id', 'fk_site']]
    ran, gone = [], []

    def sql(e, q, *a):
        ran.append(q)
        if 'KEY_COLUMN_USAGE' in q:
            return fks if 'CONSTRAINT_NAME' in q else [f[:3] for f in fks]
        if 'COLUMNS WHERE' in q and 'TABLE_NAME =' in q:
            return [['id', 'auto_increment', 'PRI', 'bigint'], ['site' in q and 'tenant_id' or 'name', '', '', 'site' in q and 'bigint' or 'varchar']]
        if 'information_schema.COLUMNS' in q:
            return [['tenant', 'id'], ['tenant', 'name'], ['site', 'id'], ['site', 'tenant_id']]
        if 'WHERE `name` =' in q:
            return [['1']] if "'Acme'" in q else []
        if q.startswith(('SELECT DISTINCT', 'SELECT `id` FROM `adm`.`tenant`')):
            return [['1']]
        if q.startswith('SELECT `id` FROM `adm`.`site`'):
            return [['10']]
        if 'SUM(DATA_LENGTH' in q:
            return [['0.5', '2']]
        if 'SCHEMATA' in q:
            return [] if gone else [['1']]
        if 'COUNT(*)' in q:
            return [['0' if gone or 'NOT (' in q else '1']]
        if q.startswith('DROP DATABASE'):
            gone.append(q)
        return []
    monkeypatch.setattr(ts, 'tenant_cfg', lambda e: cfg)
    monkeypatch.setattr(ts, 'get_import_cfg', lambda e: {})
    monkeypatch.setattr(ts, '_sql', sql)
    assert [(s['table'], s['where'], s['rows']) for s in ts.get_tenant_plan('shop', 'Acme', [])['steps']] == [('tenant', "`id` IN ('1')", 1), ('site', "`tenant_id` IN ('1')", 1)]
    c = ts.get_tenant_clone_sql('shop', 'Acme', 'Neo', {})
    assert c['counts'] == ['tenant 1', 'site 1'] and "SELECT 'Neo' FROM `adm`.`tenant` WHERE `id` = '1'" in c['sql'] and "WHEN '1' THEN @kit_k0" in c['sql'], c['sql']
    monkeypatch.setattr(ts, 'get_tenant_list', lambda e: [{'name': 'Acme', 'registry': True, 'keep': None}, {'name': 'Kept', 'registry': True, 'keep': 'tenants.keep'}])
    monkeypatch.setattr(state, 'read_state', lambda e: {'leases': {}, 'holds': {}})
    monkeypatch.setattr(db, 'new_mark', lambda *a: 'm1')
    monkeypatch.setattr(db, 'test_smoke', lambda e: None)
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    with pytest.raises(RuntimeError, match='nope : no such tenant.*kept : kept'):
        list(ts.tenant_drop('shop', ['ACME', 'nope', 'kept']))
    out = list(ts.tenant_drop('shop', ['ACME']))
    assert gone == ['DROP DATABASE IF EXISTS `Acme`'] and out[-1].startswith('[shop] tenant Acme dropped'), out
    from envy.lib import tenant_models as tm   # the column model's live tenants skip NULL (NOT IN with a NULL matches nothing)
    monkeypatch.setattr(tm, '_col_cfg', lambda e: {'table': 'adm.tenants', 'column': 'tenant'})
    monkeypatch.setattr(tm, 'get_tenant_column_tables', lambda e: ['orders'])
    monkeypatch.setattr(tm, 'clear_tenant_key_orphans', lambda e, steps, live, dry_run=False: live)
    assert tm._col_orphans({'e': 'shop'}).endswith('WHERE tenant IS NOT NULL')
    fks[:] = [[f't{i + 1}', 'pid', f't{i}', 'id', f'fk{i}'] for i in range(600)]
    cfg['table'] = 't0'
    with pytest.raises(RuntimeError, match='FK walk passed 500 steps'):
        ts.get_tenant_plan('shop', 'Acme', [])


def test_has_migrations_compares_the_moved_target_with_the_live_sha(monkeypatch):
    """A branch is compared with its target; a moved target with the sha live before it, else its migrations get no slices."""
    from envy.lib import code
    asked = []
    monkeypatch.setattr(code, '_git', lambda d, *a: asked.append(a[-1]) or types.SimpleNamespace(code=0, out='db/changelog/1_add.xml\n'))
    r = {'cfg': {'checkout': 'r'}, 'target': 'main'}
    assert code.has_migrations('r', 'main', 'b1') and code.release_migrates(r, 'old', 'new', [])
    assert not code.release_migrates(r, 'new', 'new', []) and not code.release_migrates(r, None, 'new', []) and code.release_migrates(r, 'new', 'new', [{'migrations': True}])
    assert asked == ['origin/main...b1', 'old...new']


def test_structure_compare_skips_the_system_tablespace():
    """A restored table compares equal when only the system tablespace clause or the counter differs; another tablespace or a column does not."""
    from envy.adapters.db_flashback import norm_create
    t = 'CREATE TABLE `a` (\n  `id` bigint NOT NULL\n){} ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4'
    old = norm_create(t.format(''))
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_system` */').replace('=7', '=9')) == old
    assert norm_create(t.format(' /*!50100 TABLESPACE `innodb_file_per_table` */')) != old and norm_create(t.format('').replace(' NOT NULL', '')) != old


def test_mask_salt(tmp_path, monkeypatch):
    """db_flashback mask: with no profile salt every run on a machine uses one random salt from the state folder; a profile salt wins."""
    from envy.adapters import db_flashback as fb
    monkeypatch.setattr(fb, 'kit_path', lambda name, create=False: str(tmp_path))
    a = fb.machine_salt()
    assert len(a) == 32 and fb.machine_salt() == a and fb.Masker({}).salt == a and fb.Masker({'salt': 'org'}).salt == b'org'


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
    res = structure_cmd(types.SimpleNamespace(dir=str(tmp_path), tables='s.a', apply=False), types.SimpleNamespace(create=lambda s, t: cur))
    assert res['fallback'] == [{'table': 's.a', 'why': 'memo -> note paired by definition only: no slice proves a rename'}]   # a drop + add may look the same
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


def test_use_named_lane_wins_over_pick(monkeypatch):
    """use -Env <lane 1 id>: that lane, not the least busy warm one; the agent's own lane still wins; deploy still picks."""
    from envy.lib import config, shared_builds as sb, state
    names = ['shop-falcon', 'shop-kestrel']
    loads = {'shop-falcon': {'env': 'shop-falcon', 'agents': ['other'], 'leased': ['other'], 'up': 5, 'train': False},
             'shop-kestrel': {'env': 'shop-kestrel', 'agents': [], 'leased': [], 'up': 3, 'train': False}}
    monkeypatch.setattr(config, 'lane_names', lambda e: names)
    monkeypatch.setattr(sb, 'get_lane_load', lambda n: loads[n])
    monkeypatch.setattr(sb.gate, 'high_agents', lambda fresh=False: [])
    monkeypatch.setattr(sb, '_sys_mem', lambda: {})
    monkeypatch.setattr(sb.gate, 'gate_avail_gb', lambda m: 64.0)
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
