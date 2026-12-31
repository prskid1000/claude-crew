"""db (essential): the env database: tenant list, plan, clone, drop and import, restore.after orphans, the mask of a dump (salt, address
lists, insert forms), release marks and restore (one schema, a truncated table, a tenant list that fails).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area db. Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib
import json
import os
import re
import types

import pytest

from helpers import mem_state as _mem_state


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
        assert 'mark m1' in list(tm._col_drop({'e': 'shop', 'names': ['t1', 't2']}))[0] and did == ['mark', 'delete', 'delete']   # one undo for the run
        state.update_state('shop', lambda x: x['holds'].update(dev={'services': ['api'], 'pid': os.getpid()}))
        with pytest.raises(RuntimeError, match='tenant drop refused: the env is in use .dev'):
            list(tm._col_drop({'e': 'shop', 'names': ['t1']}))
        assert did == ['mark', 'delete', 'delete']


@pytest.mark.parametrize('case', ['events', 'no-schemas', 'no-hook'])
def test_a_restore_that_stops_before_its_first_change_says_so(monkeypatch, case):
    from envy.lib import config, db, db_presets, state
    ran = []

    def sql(e, q, *a):
        ran.append(q.split()[0])
        if case == 'events':
            raise RuntimeError('gone away')
        return []
    _mem_state(monkeypatch, state, {})
    for o, n, v in ((db, 'snap_on', lambda e: False), (config, 'get_env_cfg', lambda e: {'db': {'restoreVia': 'tool-then-kit'}}), (db_presets, 'db_sql', sql),
                    (db_presets, 'get_db_pos', lambda e: 'b.1:9')):
        monkeypatch.setattr(o, n, v)
    assert 'the DB is unchanged' in db.restore_db('shop', {'name': 'm1'}, [] if case == 'no-schemas' else ['adm'], {}) and set(ran) <= {'SELECT'}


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
                     (f'/*!40000 INSERT INTO `u` VALUES {r1} */;\n', 'cannot read'), (f'INSERT INTO `u` VALUES {r1},\n', 'cannot read'),
                     ("INSERT INTO `u` VALUES (1,0x616E6E407265616C2E636F,'b','c');\n", 'no quoted text'), (f'/* x */ INSERT INTO `u` VALUES {r1};\n', 'cannot read'),
                     (f'CREATE TABLE `w` (`email` varchar(9));\nINSERT INTO `u` VALUES {r1};\n', 'one column per line'),
                     (f'CREATE TABLE `w` (\n  `email` varchar(9)\n  );\nINSERT INTO `u` VALUES {r1};\n', 'rows inside'),
                     (f'\ufeffINSERT INTO `u` VALUES {r1};\n', 'cannot read'), ("UPDATE `u` SET `email`='ann@real.co';\n", 'cannot read'), ("LOAD DATA INFILE 'ann@real.co' INTO TABLE `u`;\n", 'cannot read')):
        if why is None:   # a bare name is read too
            assert 'real' not in run(sql)[1].lower()
            continue
        with pytest.raises(ValueError, match=f'mask: .*{why}') as x:
            run(sql)
        assert 'real' not in str(x.value).lower()   # the error names no value
    one = f'INSERT INTO `u` VALUES {r1};\n'
    for sql in ('SET x="it\'s"; ' + one, "ALTER TABLE `o'k` ENABLE KEYS; " + one, "UNLOCK TABLES /* o'k */; " + one.replace('INSERT', 'REPLACE'), "/* it's */ " + one, "/* a\nit's */ " + one,
                f'DELIMITER ;;\n{one}DELIMITER ;\n', f'DELIMITER ;;\nCREATE TRIGGER `t` BEFORE INSERT ON `u` FOR EACH ROW BEGIN\nEND ;;\n{one}DELIMITER ;\n',
                f'DELIMITER ;;\nCREATE TRIGGER `t` BEFORE INSERT ON `u` FOR EACH ROW BEGIN\nEND ;; -- x\n{one}DELIMITER ;\n',
                f'DELIMITER ;;\nCREATE TRIGGER `t` BEFORE INSERT ON `u` FOR EACH ROW BEGIN\nEND ;; /* x */\n{one}DELIMITER ;\n'):
        with pytest.raises(ValueError, match='mask: '):   # an odd quote in a text, a name or a comment hides no insert
            run(sql, scanEmails=False)
    assert run("INSERT INTO `o'k` VALUES\n(1,'x@real.co');\n".replace("`o'k`", '`u` (`id`,`note`)') + one)[2].rows == 2
    b = "CREATE TABLE `o'k` (\n  `id` int,\n  `d` blob,\n  `first_name` national varchar(90),\n  `login` nvarchar(90)\n) ENGINE=InnoDB;\nINSERT INTO `o'k` VALUES\n"
    got = run(f"{b}(1,_binary 'ann@real.co','Realname','cy'),\n(2,0x00FF,NULL,NULL);\n")[1].split('VALUES ')[1]
    assert got.startswith("(1,_binary 'u") and 'real' not in got.lower() and "'cy'" not in got and '(2,0x00FF,NULL,NULL);' in got
    for lead, end in (('', ''), ('_binary ', ''), ('_utf8mb4 ', ''), (' ', ' '), ('_utf8mb4 ', ' COLLATE utf8mb4_bin')):
        with pytest.raises(ValueError, match='0x value holds an e-mail address'):
            run(f"{b}(1,{lead}0x{'ann@real.co'.encode().hex()}{end},NULL,NULL);\n")
    assert run(f'INSERT IGNORE INTO `u` VALUES\n{r1},\n{r2};\n', skipData=['u'])[1] == '-- Dump completed\n'
    plain = 'CREATE TABLE `p` (\n  `n)o` int,\n  `m` blob\n) ENGINE=InnoDB;\n'
    with pytest.raises(ValueError, match='after row 1'):   # a second insert on the line of a table with nothing to mask
        run(f'{plain}INSERT INTO `p` VALUES (1,NULL); INSERT INTO `u` VALUES {r1};\n', scanEmails=False)
    trig = "/*!50003 CREATE*/ /*!50017 DEFINER=`a`@`%`*/ /*!50003 TRIGGER `g` AFTER INSERT ON `u` FOR EACH ROW BEGIN\nINSERT INTO `log` VALUES (new.id);\nEND */;;\n"
    (tmp_path / 'd.sql').write_text(f'{head}DELIMITER ;;;\n{trig}DELIMITER ;\n')
    assert dump_tables(str(tmp_path / 'd.sql')) == {'u': False}   # the insert of a routine is no row of the table
    trig = trig.replace('DEFINER=`a`@`%`', '')
    for code in (f'DELIMITER ;;\n{trig}DELIMITER ;\n', f'DELIMITER ;;;\n{trig}DELIMITER ;\n',
                 "/*!50001 CREATE VIEW `v` AS select '; replace me' AS `x` */;\n", f"{plain}INSERT INTO `p` (`n)o`, `m`) VALUES (1,_binary 'a');\n"):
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
    from envy.lib import code, config, daemon, db, db_presets, state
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


MOVED = {   # case: (SQL between the mark and its slice, the migration, SQL between the slice and the migration)
    'swap': ('', 'RENAME TABLE t TO t_old; CREATE TABLE t (id int AUTO_INCREMENT PRIMARY KEY, v varchar(9)); INSERT INTO t SELECT * FROM t_old; DROP TABLE t_old', ''),
    'renamed-truncated': ('', 'RENAME TABLE t TO t2; TRUNCATE TABLE t2', ''),
    'replaced-truncated': ('', "RENAME TABLE t TO t_old; CREATE TABLE t (id int AUTO_INCREMENT PRIMARY KEY, v varchar(9)); INSERT INTO t (v) VALUES ('n'), ('m'); TRUNCATE TABLE t; DROP TABLE t_old", ''),
    'key-reused': ('', 'TRUNCATE TABLE t', "UPDATE t SET id = 9 WHERE id = 1; INSERT INTO t VALUES (1, 'n')"),
    'key-reused-trigger': ('CREATE TRIGGER tr BEFORE INSERT ON t FOR EACH ROW SET NEW.v = NEW.v', 'TRUNCATE TABLE t', "UPDATE t SET id = 9 WHERE id = 1; INSERT INTO t VALUES (1, 'n')"),
    'unique-moved': ('ALTER TABLE t ADD UNIQUE KEY u (v)', 'TRUNCATE TABLE t', "UPDATE t SET v = 'q' WHERE id = 1; UPDATE t SET v = 'x' WHERE id = 2; DELETE FROM t WHERE id = 2"),
    'quoted': ('', 'TRUNCATE `kt_m` . `t`', ''),
    'column-first': ("INSERT INTO t (v) VALUES ('2')", "ALTER TABLE t ADD COLUMN c int FIRST; UPDATE t SET v = 'x2' WHERE id = 1", ''),
    'column-first-truncated': ("INSERT INTO t (v) VALUES ('2')", "ALTER TABLE t ADD COLUMN c int FIRST; UPDATE t SET v = 'x2' WHERE id = 1; TRUNCATE TABLE t", ''),
    'schema-dropped': ('', 'TRUNCATE TABLE t; DROP DATABASE kt_m; CREATE DATABASE kt_m', ''),
    'renamed-written': ('', "RENAME TABLE t TO t2; UPDATE t2 SET v = 'q' WHERE id = 1; DELETE FROM t2 WHERE id = 2; INSERT INTO t2 (v) VALUES ('n')", ''),
    'alter-renamed-written': ('', "ALTER TABLE t RENAME TO t2; ALTER TABLE t2 ADD COLUMN c int FIRST; UPDATE t2 SET v = 'q', c = 1 WHERE id = 1; INSERT INTO t2 (c, v) VALUES (4, 'n')", ''),
    'renamed-back': ('', "RENAME TABLE t TO t2; UPDATE t2 SET v = 'q' WHERE id = 1; RENAME TABLE t2 TO t; DELETE FROM t WHERE id = 3", ''),
    'renamed-written-trigger': ("CREATE TRIGGER tr BEFORE INSERT ON t FOR EACH ROW SET NEW.v = CONCAT(NEW.v, '!')", "RENAME TABLE t TO t2; UPDATE t2 SET v = 'q' WHERE id = 1; DELETE FROM t2 WHERE id = 2", ''),
    'comment-changed': ('', "ALTER TABLE t COMMENT = 'it''s new'; DELETE FROM t WHERE id = 1", ''),
    'comment-says-rename': ('', "ALTER TABLE t DROP COLUMN v, COMMENT 'rename it, soon'", ''),
    'column-dropped-row-known': ('', "UPDATE t SET v = 'q' WHERE id = 1; ALTER TABLE t DROP COLUMN v; DELETE FROM t WHERE id = 1", ''),
    'column-dropped-new-row': ('', "INSERT INTO t (v) VALUES ('n'); ALTER TABLE t DROP COLUMN v; DELETE FROM t WHERE id = 4", ''),
    # a value the binlog never held: the table is named, not called restored
    'lost: column-dropped': ('', 'ALTER TABLE t DROP COLUMN v; DELETE FROM t WHERE id = 1', ''),
    'column-renamed': ('', "ALTER TABLE t CHANGE v w varchar(9); DELETE FROM t WHERE id = 1", ''),
    'lost: key-moved': ('', 'ALTER TABLE t DROP COLUMN v; UPDATE t SET id = 9 WHERE id = 1', ''),
    'lost: key-taken': ('', 'UPDATE t SET id = 9 WHERE id = 1; ALTER TABLE t DROP COLUMN v; UPDATE t SET id = 1 WHERE id = 2; DELETE FROM t WHERE id = 1', ''),
    'key-renamed': ('ALTER TABLE t MODIFY id int', "ALTER TABLE t CHANGE id nid int; UPDATE t SET v = 'q'", ''),
    'key-renamed-insert': ('ALTER TABLE t MODIFY id int', "ALTER TABLE t CHANGE id nid int; INSERT INTO t VALUES (7, 'n')", ''),
    'lost: key-renamed-only': ('', 'ALTER TABLE t CHANGE id nid int', ''),
    'key-renamed-auto-only': ('', 'ALTER TABLE t CHANGE id nid int AUTO_INCREMENT', ''),
    'key-renamed-auto': ('', "ALTER TABLE t CHANGE id nid int AUTO_INCREMENT; UPDATE t SET v = 'q' WHERE nid = 2", ''),
    'comment-semicolon': ('', "ALTER TABLE t COMMENT 'a; b', DROP COLUMN v", ''),
    'column-comment-semicolon': ('', "ALTER TABLE t ADD COLUMN c int COMMENT 'a; -- b', DROP COLUMN v", ''),
    'renamed-column-dropped-back': ('', 'RENAME TABLE t TO t2; ALTER TABLE t2 DROP COLUMN v; RENAME TABLE t2 TO t', ''),
    'renamed-twice-column-dropped-back': ('', 'RENAME TABLE t TO t2; RENAME TABLE t2 TO t3; ALTER TABLE t3 DROP COLUMN v; RENAME TABLE t3 TO t', ''),
    'renamed-back-column-dropped': ('', 'RENAME TABLE t TO t2; RENAME TABLE t2 TO t; ALTER TABLE t DROP COLUMN v', ''),
    'renamed-back-twice-column-dropped': ('', 'RENAME TABLE t TO t2; RENAME TABLE t2 TO t; RENAME TABLE t TO t3; ALTER TABLE t3 DROP COLUMN v; RENAME TABLE t3 TO t', ''),
    'renamed-three-times-column-dropped': ('', 'RENAME TABLE t TO t2; RENAME TABLE t2 TO t3; ALTER TABLE t3 DROP COLUMN v; ALTER TABLE t3 RENAME TO t2', ''),
    'renamed-twice-name-reused': ('', "RENAME TABLE t TO t3; RENAME TABLE t3 TO t2; CREATE TABLE t3 (id int AUTO_INCREMENT PRIMARY KEY, v varchar(9)); INSERT INTO t3 (id, v) VALUES (1, 'n'); DELETE FROM t2 WHERE id = 2", ''),
    'column-made-again': ("UPDATE t SET v = 'q' WHERE id = 2", "ALTER TABLE t DROP COLUMN v; ALTER TABLE t ADD COLUMN v varchar(9) DEFAULT 'a;b'; UPDATE t SET v = 'n' WHERE id = 1", ''),
    'lost: column-made-again': ("UPDATE t SET v = 'q' WHERE id = 2", "ALTER TABLE t DROP COLUMN v; ALTER TABLE t ADD COLUMN v varchar(9) DEFAULT 'a;b'; DELETE FROM t WHERE id = 1", ''),
    'columns-swapped': ('', "ALTER TABLE t ADD COLUMN w varchar(9) DEFAULT 'a'; ALTER TABLE t CHANGE v w varchar(9), CHANGE w v varchar(9); DELETE FROM t WHERE id = 1", ''),
    'lost: column-type-changed': ("ALTER TABLE t ADD COLUMN d datetime DEFAULT '2020-01-01 10:00:00'", 'ALTER TABLE t MODIFY d date; DELETE FROM t WHERE id = 1', ''),
    'column-made-again-first': ('', 'ALTER TABLE t DROP COLUMN v; ALTER TABLE t ADD COLUMN v varchar(9) FIRST', ''),
    'column-made-again-first-truncated': ('', 'ALTER TABLE t DROP COLUMN v; TRUNCATE TABLE t; ALTER TABLE t ADD COLUMN v varchar(9) FIRST', 'DELETE FROM t WHERE id = 1'),
    'key-renamed-auto-insert': ('', "ALTER TABLE t CHANGE id nid int AUTO_INCREMENT; INSERT INTO t (nid, v) VALUES (9, 'n'); ALTER TABLE t DROP COLUMN v", ''),
    'column-renamed-and-back': ('', "ALTER TABLE t CHANGE v w varchar(9); ALTER TABLE t RENAME COLUMN w TO v; DELETE FROM t WHERE id = 1", ''),
    'comment-double-quoted': ('', 'ALTER TABLE t DROP COLUMN v, COMMENT "rename it, soon"', ''),
    'renamed-column-dropped': ('', 'RENAME TABLE t TO t2; ALTER TABLE t2 DROP COLUMN v', ''),
    'renamed-twice-column-dropped': ('', 'RENAME TABLE t TO t2; RENAME TABLE t2 TO t3; ALTER TABLE t3 DROP COLUMN v', ''),
    'renamed-with-column-dropped': ('', 'ALTER TABLE t RENAME TO t2, DROP COLUMN v', ''),
    'lost: null-refused': ('ALTER TABLE t ADD COLUMN w varchar(9)', "SET sql_mode = ''; ALTER TABLE t MODIFY w varchar(9) NOT NULL; DELETE FROM t WHERE id = 1", ''),
    'lost: charset-changed': ('ALTER TABLE t ADD COLUMN w varchar(9) CHARSET latin1', 'ALTER TABLE t MODIFY w varchar(9) CHARSET utf8mb4; DELETE FROM t WHERE id = 1', ''),
    'lost: key-on-a-new-column': ("ALTER TABLE t ADD COLUMN w varchar(9) NOT NULL DEFAULT 'a'", "ALTER TABLE t DROP PRIMARY KEY, DROP COLUMN w, ADD COLUMN w varchar(9) NOT NULL DEFAULT 'n', ADD PRIMARY KEY (id, w); DELETE FROM t WHERE id = 1", ''),
    'renamed-into-the-key': ('ALTER TABLE t MODIFY v varchar(9) NOT NULL', 'ALTER TABLE t DROP PRIMARY KEY, RENAME COLUMN v TO w, ADD PRIMARY KEY (id, w); DELETE FROM t WHERE id = 1', ''),
    'lost: key-column-made-again': ('ALTER TABLE t MODIFY v varchar(9) NOT NULL; ALTER TABLE t DROP PRIMARY KEY, ADD PRIMARY KEY (id, v)', "ALTER TABLE t DROP PRIMARY KEY, DROP COLUMN v, ADD COLUMN v varchar(9) NOT NULL DEFAULT 'n', ADD PRIMARY KEY (id, v)", ''),
    'lost: key-column-cut': ("ALTER TABLE t MODIFY v varchar(9) NOT NULL; ALTER TABLE t DROP PRIMARY KEY, ADD PRIMARY KEY (id, v); UPDATE t SET v = 'xyz' WHERE id = 1", "SET sql_mode = ''; ALTER TABLE t MODIFY v varchar(1) NOT NULL", ''),
    'lost: key-columns-swapped': ("ALTER TABLE t ADD COLUMN b int NOT NULL DEFAULT 5 AFTER id; ALTER TABLE t DROP PRIMARY KEY, ADD PRIMARY KEY (id, b)", 'ALTER TABLE t MODIFY id int NOT NULL; ALTER TABLE t RENAME COLUMN id TO b, RENAME COLUMN b TO id', ''),
    'lost: key-columns-swapped-after-writes': ("ALTER TABLE t ADD COLUMN b int NOT NULL DEFAULT 5 AFTER id; ALTER TABLE t DROP PRIMARY KEY, ADD PRIMARY KEY (id, b)", 'ALTER TABLE t MODIFY id int NOT NULL; ALTER TABLE t RENAME COLUMN id TO b, RENAME COLUMN b TO id', "UPDATE t SET v = 'q'"),
    'lost: id-made-new': ('ALTER TABLE t MODIFY id int NOT NULL; UPDATE t SET id = id + 10', 'ALTER TABLE t DROP PRIMARY KEY, CHANGE id old_id int NOT NULL, ADD COLUMN id int NOT NULL AUTO_INCREMENT PRIMARY KEY', ''),
    'key-copied-to-a-wider-column': ('', 'ALTER TABLE t ADD COLUMN new_id bigint FIRST; UPDATE t SET new_id = id; ALTER TABLE t MODIFY id int NOT NULL, DROP PRIMARY KEY; ALTER TABLE t DROP COLUMN id, CHANGE new_id id bigint NOT NULL, ADD PRIMARY KEY (id)', ''),
    'key-copied-old-one-kept-then-insert': ('', "ALTER TABLE t ADD COLUMN new_id bigint FIRST; UPDATE t SET new_id = id; ALTER TABLE t MODIFY id int NOT NULL, DROP PRIMARY KEY; ALTER TABLE t CHANGE id old_id int NULL, CHANGE new_id id bigint NOT NULL, ADD PRIMARY KEY (id); INSERT INTO t (id, v) VALUES (50, 'n')", ''),
    'key-copied-before-the-mark': ('ALTER TABLE t ADD COLUMN new_id bigint; UPDATE t SET new_id = id', "ALTER TABLE t MODIFY id int NOT NULL, DROP PRIMARY KEY; ALTER TABLE t DROP COLUMN id, CHANGE new_id id bigint NOT NULL, ADD PRIMARY KEY (id); UPDATE t SET v = 'q' WHERE id = 1", ''),
    'key-copied-then-filled': ('ALTER TABLE t ADD COLUMN new_id bigint; UPDATE t SET new_id = id WHERE id < 3', 'UPDATE t SET new_id = id WHERE new_id IS NULL; ALTER TABLE t MODIFY id int NOT NULL, DROP PRIMARY KEY; ALTER TABLE t DROP COLUMN id, CHANGE new_id id bigint NOT NULL, ADD PRIMARY KEY (id)', "INSERT INTO t (v) VALUES ('n')"),
    'lost: key-filled-with-other-values': ('ALTER TABLE t ADD COLUMN new_id bigint; UPDATE t SET new_id = 2 WHERE id = 1', 'UPDATE t SET new_id = 1 WHERE id = 2; UPDATE t SET new_id = 3 WHERE id = 3; ALTER TABLE t MODIFY id int NOT NULL, DROP PRIMARY KEY; ALTER TABLE t DROP COLUMN id, CHANGE new_id id bigint NOT NULL, ADD PRIMARY KEY (id)', ''),
    'date-key-moved-late': ("ALTER TABLE t ADD COLUMN d date NOT NULL DEFAULT '2026-01-01'; ALTER TABLE t DROP PRIMARY KEY, ADD PRIMARY KEY (id, d) | UPDATE t SET d = '2026-02-02' WHERE id = 2", 'ALTER TABLE t MODIFY v varchar(30)', ''),   # after the |: once the mark is set
    'lost: decimal-key-made-anew-after-late-writes': ("ALTER TABLE t MODIFY id decimal(9,0); UPDATE t SET id = id + 10 | UPDATE t SET v = 'l'", 'ALTER TABLE t DROP PRIMARY KEY, DROP COLUMN id, ADD COLUMN id bigint NOT NULL AUTO_INCREMENT PRIMARY KEY FIRST', ''),
    'lost: key-swapped-then-made-equal': ('ALTER TABLE t MODIFY id int NOT NULL, ADD COLUMN new_id int NOT NULL; UPDATE t SET new_id = 4 - id', 'ALTER TABLE t DROP PRIMARY KEY, RENAME COLUMN id TO new_id, RENAME COLUMN new_id TO id, ADD PRIMARY KEY (id); UPDATE t SET new_id = id', ''),
    'lost: key-taken-by-another-column': ('ALTER TABLE t ADD COLUMN new_id bigint; UPDATE t SET new_id = 4 - id', 'ALTER TABLE t MODIFY id int NOT NULL, DROP PRIMARY KEY; ALTER TABLE t DROP COLUMN id, CHANGE new_id id bigint NOT NULL, ADD PRIMARY KEY (id)', ''),
    'key-column-unsigned': ('', 'ALTER TABLE t MODIFY id int unsigned NOT NULL AUTO_INCREMENT', ''),
    'key-column-unsigned-after-writes': ("UPDATE t SET v = 'l' WHERE id = 1; UPDATE t SET id = 9 WHERE id = 2; INSERT INTO t (v) VALUES ('n')", 'ALTER TABLE t MODIFY id int unsigned NOT NULL AUTO_INCREMENT, MODIFY v varchar(30)', 'DELETE FROM t WHERE id = 3'),
    'key-column-wider': ('ALTER TABLE t MODIFY v varchar(9) NOT NULL; ALTER TABLE t DROP PRIMARY KEY, ADD PRIMARY KEY (id, v)', 'ALTER TABLE t MODIFY v varchar(20) NOT NULL, MODIFY id bigint NOT NULL AUTO_INCREMENT; DELETE FROM t WHERE id = 1', ''),
    'name-like-the-mark': ("ALTER TABLE t ADD COLUMN `api key` varchar(9) DEFAULT 'abc'", "SET sql_mode = ''; ALTER TABLE t MODIFY `api key` varchar(1)", ''),
    'lost: null-then-first-key': ('ALTER TABLE t MODIFY id int, DROP PRIMARY KEY; ALTER TABLE t MODIFY id int NULL', "SET sql_mode = ''; UPDATE t SET id = NULL WHERE id = 1; ALTER TABLE t ADD PRIMARY KEY (id)", ''),
    'first-key': ('ALTER TABLE t MODIFY id int NOT NULL, DROP PRIMARY KEY', 'ALTER TABLE t ADD PRIMARY KEY (id); DELETE FROM t WHERE id = 1', ''),
    'timestamp-dropped': ("ALTER TABLE t ADD COLUMN s timestamp NULL DEFAULT '2020-01-01 10:00:00'", 'ALTER TABLE t DROP COLUMN s', ''),
    'on-update-beside': ("ALTER TABLE t ADD COLUMN u datetime DEFAULT '2020-01-01 10:00:00' ON UPDATE CURRENT_TIMESTAMP", 'ALTER TABLE t DROP COLUMN v', ''),
    'on-update-dropped': ("ALTER TABLE t ADD COLUMN u datetime DEFAULT '2020-01-01 10:00:00' ON UPDATE CURRENT_TIMESTAMP", "ALTER TABLE t DROP COLUMN u; UPDATE t SET v = 'q' WHERE id = 1", ''),
    'trigger-with-windows-lines': ("CREATE TRIGGER tr BEFORE INSERT ON t FOR EACH ROW\r\nSET NEW.v =\r\nNEW.v", 'ALTER TABLE t DROP COLUMN v', ''),
    'column-with-dollar': ("ALTER TABLE t ADD COLUMN a$b varchar(9) DEFAULT 'k'", 'ALTER TABLE t DROP COLUMN a$b; ALTER TABLE t ADD COLUMN a$b varchar(9)', '')}


@pytest.mark.real
def test_restore_of_rows_that_moved(kit_env, monkeypatch, mysqld, tmp_path):
    """The rows of the mark come back when the migration renamed, replaced or re-laid the table, or a key moved after the slice."""
    from envy.adapters.db_flashback import touched_cmd
    from envy.lib import code, db
    st, mark, back = _live_db(monkeypatch, mysqld, ['kt_m'])
    sql, bad = mysqld.sql, {}
    try:
        for case, (late, mig, mid) in MOVED.items():
            st['marks'], st['undone'] = [], []
            sql("DROP DATABASE IF EXISTS kt_m; CREATE DATABASE kt_m; CREATE TABLE kt_m.t (id int AUTO_INCREMENT PRIMARY KEY, v varchar(9)); INSERT INTO kt_m.t (v) VALUES ('x'), ('y'), ('z')")
            ddl, late = (late.split(' | ') + [''])[:2] if late[:6] in ('CREATE', 'ALTER ') else ('', late)
            sql(f'USE kt_m; {ddl}')
            was = sql('SELECT * FROM kt_m.t ORDER BY id')
            db.new_mark('shop', 'm1', 'release')
            sql(f'USE kt_m; {late}')
            (tmp_path / 'm.sql').write_text(mig)
            mark('m1')['slices'] = code.save_slices('shop', 'm1', {'r': {'items': touched_cmd(types.SimpleNamespace(files=str(tmp_path / 'm.sql')))['items']}})
            sql(f'USE kt_m; {mid}')
            sql(f'USE kt_m; {mig}')
            err, left = back('m1', ['kt_m']), [f['table'] for f in db.RESTORE_FALLBACK if f['table'] != 'kt_m.*']
            got = 'not read' if case.startswith('lost: ') else sql('SELECT * FROM kt_m.t ORDER BY id') if sql("SHOW TABLES IN kt_m LIKE 't'") else 'no table'
            if err or (left != ['kt_m.t'] if case.startswith('lost: ') else left or got != was):
                bad[case] = (err, left, got)
    finally:
        sql('DROP DATABASE IF EXISTS kt_m')
    assert not bad


@pytest.mark.real
def test_restore_over_two_marks_names_lost_keys(kit_env, monkeypatch, mysqld, tmp_path):
    """The first mark's migration adds a column, the second one's takes the keys: the tables that lost rows are named, the others are whole."""
    from envy.adapters.db_flashback import touched_cmd
    from envy.lib import code, db
    st, mark, back = _live_db(monkeypatch, mysqld, ['kt_m'])
    sql, tabs = mysqld.sql, ('swap', 'made', 'again', 'mirror', 'whole')
    second = {'swap': 'RENAME COLUMN a TO b, RENAME COLUMN b TO a', 'made': 'DROP PRIMARY KEY, CHANGE a old_a int NOT NULL, ADD COLUMN a int NOT NULL AUTO_INCREMENT PRIMARY KEY',
              'again': 'DROP PRIMARY KEY, DROP COLUMN a, ADD COLUMN a int NOT NULL DEFAULT 7, ADD PRIMARY KEY (a, b)', 'mirror': 'RENAME COLUMN a TO b, RENAME COLUMN b TO a', 'whole': 'MODIFY a bigint NOT NULL'}
    try:
        sql('DROP DATABASE IF EXISTS kt_m; CREATE DATABASE kt_m; USE kt_m; ' + ' '.join(
            f"CREATE TABLE {t} (a int NOT NULL, b int NOT NULL, v varchar(9), PRIMARY KEY (a, b)); INSERT INTO {t} VALUES {"(1, 2, 'x'), (2, 1, 'y')" if t == 'mirror' else "(11, 5, 'x'), (12, 6, 'y')"};" for t in tabs))
        was = sql('SELECT * FROM kt_m.whole ORDER BY a')
        for n, mig in (('m1', ' '.join(f'ALTER TABLE {t} ADD COLUMN w int;' for t in tabs)), ('m2', ' '.join(f'ALTER TABLE {t} {x};' for t, x in second.items()))):
            db.new_mark('shop', n, 'release')
            (tmp_path / 'm.sql').write_text(mig)
            mark(n)['slices'] = code.save_slices('shop', n, {'r': {'items': touched_cmd(types.SimpleNamespace(files=str(tmp_path / 'm.sql')))['items']}})
            sql(f"USE kt_m; UPDATE whole SET v = 'q' WHERE a = 11; {mig}")
        assert not back('m1', ['kt_m'])
        assert sorted(f['table'] for f in db.RESTORE_FALLBACK) == ['kt_m.again', 'kt_m.made', 'kt_m.mirror', 'kt_m.swap'] and sql('SELECT * FROM kt_m.whole ORDER BY a') == was
    finally:
        sql('DROP DATABASE IF EXISTS kt_m')


def test_restore_keeps_a_schema_its_registry_lost(monkeypatch):
    """The migration took the registry table: a tenant schema still on the server stays in the restore; one gone from it is named."""
    from envy.lib import code, db, db_presets
    monkeypatch.setattr(db, 'snap_on', lambda e: False)
    monkeypatch.setattr(db, 'get_data_scopes', lambda e: ['adm'])
    monkeypatch.setattr(code, 'get_registry_scope', lambda e: 'adm')
    monkeypatch.setattr(db_presets, 'db_sql', lambda e, q, *a: [['adm'], ['ten_a']])
    assert db.get_mark_scopes('shop', {'name': 'm1', 'schemas': ['adm', 'ten_a']}) == ['adm', 'ten_a'] and db.SCOPE_WARN == []
    assert db.get_mark_scopes('shop', {'name': 'm1', 'schemas': ['adm', 'ten_b']}) == ['adm'] and 'ten_b' in db.SCOPE_WARN[0]


def test_release_notes_what_a_restore_left(monkeypatch):
    """The train's restore notes the plan's warnings and the scopes gone; a kept release mark that lost a schema is named before its migrations."""
    from envy.lib import daemon, db, procs, shared_builds, state
    st = _mem_state(monkeypatch, state, {'marks': [{'name': 'release-3', 'ran': 1, 'lost': ['kt_a']}]})
    c = types.SimpleNamespace(e='shop', new_n=3, notes=[], st2=st, repo_out={}, mig_repos=[], rel_mark='release-3', flag={}, block=[], affected=[])
    monkeypatch.setattr(db, 'new_mark', lambda *a, **k: 'release-3')
    daemon._train_release_mark(c)
    assert 'no longer holds kt_a' in c.notes[0]
    monkeypatch.setattr(db, 'get_mark_scopes', lambda e, m: ['adm'])
    monkeypatch.setattr(db, 'SCOPE_WARN', ['scope(s) ten_b gone'])
    monkeypatch.setattr(db, 'restore_db', lambda *a: None)
    monkeypatch.setattr(shared_builds, 'get_restore_plan', lambda *a: {'warnings': ['VIEW:adm.v left as it is now']})
    daemon._train_restore_mark(c, [])
    assert c.notes[-2:] == ['scope(s) ten_b gone', 'VIEW:adm.v left as it is now'] and not st.get('halfRestored')


def test_restart_of_the_previous_artifact(monkeypatch, tmp_path):
    """A rolled-back service whose old copy exists: its state row names that copy and release, though the start fails; its worktree goes back too."""
    from envy.lib import daemon
    log, old, st = [], tmp_path / 'old', {'services': {'a': {'release': 2, 'artifact': 'new'}}}
    old.write_text('')
    monkeypatch.setattr(daemon, 'code', types.SimpleNamespace(sync_repo=lambda e, r, ls, **k: log.append('sync ' + ','.join(ls))))
    monkeypatch.setattr(daemon, 'state', types.SimpleNamespace(update_state=lambda e, f: f(st)))

    def start(*a):
        log.append('start')
        raise RuntimeError('busy')
    monkeypatch.setattr(daemon, 'procs', types.SimpleNamespace(start_svc=start))
    c = types.SimpleNamespace(e='x', notes=[], prev_svc={'a': {'release': 1, 'artifact': str(old)}}, env_repos={'a': {}}, cur={'a': ['b0']}, st={})
    daemon._train_restart_previous(c, 'a', [{'name': 'a', 'artifact': True}])
    assert st['services']['a'] == {'release': 1, 'artifact': str(old)} and log == ['start', 'sync b0']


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


def test_tenant_plan_clone_and_drop(monkeypatch, tmp_path):
    """tenant_schema on a stub registry (tenant <- site.tenant_id): the plan walks the FK; the clone inserts the tenant row first and
    maps site.tenant_id to its new id; drop refuses unknown and kept names and drops the listed spelling; an FK walk past its bound refuses.
    Import: where table names fold, a case-only pair loads its one table with rows whatever the dump's order; both with rows refuse."""
    from envy.lib import code, config, db, db_engines, db_presets, state, tenant_schema as ts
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
    monkeypatch.setattr(state, 'state_file', lambda e: str(tmp_path / 'st.json'))
    monkeypatch.setattr(db, 'db_svc', lambda e: {'name': 'mysql'})
    monkeypatch.setattr(ts, 'tenant_cfg', lambda e: cfg)
    monkeypatch.setattr(ts, 'get_import_cfg', lambda e: {})
    monkeypatch.setattr(ts, '_sql', sql)
    assert [(s['table'], s['where'], s['rows']) for s in ts.get_tenant_plan('shop', 'Acme', [])['steps']] == [('tenant', "`id` IN ('1')", 1), ('site', "`tenant_id` IN ('1')", 1)]
    c = ts.get_tenant_clone_sql('shop', 'Acme', 'Neo', {})
    assert c['counts'] == ['tenant 1', 'site 1'] and "SELECT 'Neo' FROM `adm`.`tenant` WHERE `id` = '1'" in c['sql'] and "WHEN '1' THEN @kit_k0" in c['sql'], c['sql']
    cache = tmp_path / 'tenant-import'
    cache.mkdir()
    dump, meta, loaded, srv = cache / 'src-neo-personal-00000000.sql', cache / 'src-neo-personal-00000000.sql.meta.json', {}, {}

    def section(t, row, code_=''):
        return (f'--\n-- Table structure for table `{t}`\n--\n\nDROP TABLE IF EXISTS `{t}`;\nCREATE TABLE `{t}` (\n  `id` int\n);\n'
                f'--\n-- Dumping data for table `{t}`\n--\n' + (f'INSERT INTO `{t}` VALUES ({row});\n' if row else '') + code_)

    def load(exe, args, *a, **k):   # the server: DROP + CREATE replace a table of the same name, folded where names fold
        if 'mask' in args:   # the dump + mask step
            with open(args[args.index('--out') + 1], 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(srv['fresh'])
            return types.SimpleNamespace(code=0, out='{"tables": 2}', err='')
        body = False
        for ln in open(args[-1][len('source '):], encoding='utf-8'):
            body = ln.startswith('DELIMITER ;;') or (body and not ln.startswith('DELIMITER ;'))
            m = None if body else re.match(r'(?:CREATE TABLE|INSERT INTO) `(\w+)`(?: VALUES \((\d+)\))?', ln)
            if m:
                loaded[m[1] if srv['fold'] == '0' else m[1].lower()] = m[2]
        for _ in range(srv['lost']):
            loaded.popitem()
        return types.SimpleNamespace(code=0, out='', err='')

    def import_sql(e, q, *a):
        if 'lower_case_table_names' in q:
            return [[srv['fold']]]
        if q.startswith('SELECT COUNT(*) FROM information_schema.TABLES'):
            return [[str(len(loaded))]]
        if "`name` = 'neo'" in q:
            return [['7']]
        return [] if q.startswith(('CREATE DATABASE', 'DROP DATABASE')) or 'SCHEMATA' in q or 'MAX(' in q else sql(e, q, *a)
    body = 'DELIMITER ;;\n-- Table structure for table `x`\nCREATE TABLE `INNER` (\nINSERT INTO `log` VALUES (9);\nDELIMITER ;\n'   # code, no table of the dump
    big, small, one, end = section('LOG', 5, body), section('log', 0), section('a', 1), f"--\n-- Dumping routines for database 'neo'\n--\n{body}-- Dump completed\n"
    kept = {'log': '5', 'a': '1'}
    with monkeypatch.context() as mp:
        for o, n, v in ((ts, '_sql', import_sql), (ts, 'get_import_cfg', lambda e: {'template': 'Acme'}), (ts, 'get_import_source', lambda *a: {'cfg': {'maxMB': 9}, **dict.fromkeys(('host', 'port', 'user', 'password'), '')}),
                        (ts, 'src_sql', lambda c, e, q: [['1']] if 'read_only' in q else [['3', '0.5', '3']] if 'COUNT(*)' in q else [['utf8mb4', 'c']]),
                        (ts, 'get_tenant_rows', lambda e: [{'id': '1', 'name': 'Acme'}]), (ts.paths, 'kit_path', lambda *a, **k: str(tmp_path)),
                        (ts.proc, 'run_exe', load), (db_engines, 'db_conn', lambda e: {}), (config, 'env_vars', lambda *a: {}), (config, 'event', lambda *a, **k: None),
                        (db, 'new_mark', lambda *a: None), (db, 'reset_missing_routines', lambda *a: []),
                        (code, 'restore_after', lambda *a, **k: []), (db_presets, 'test_cascade_guard', lambda e: False)):
            mp.setattr(o, n, v)
        (cache / f'{dump.name}.profile.json').write_text('{"_salt":"machine-v2"}')
        for fold, lost, parts, saved, want in (   # saved: the source's table count (None: not known yet); want: the loaded tables, or the refusal
                ('1', 0, [big, small, one], 3, kept), ('1', 0, [small, one, big], 3, kept), ('2', 0, [one, big, small], None, kept),
                ('1', 0, [section('LOG', 0), small, one], 3, {'log': None, 'a': '1'}), ('1', 0, [big, section('log', 6), one], 3, 'refused.*LOG / log.*skipData'),
                ('1', 1, [big, small, one], 3, 'load incomplete: 1 of 2'), ('1', 1, [big, small, one], None, 'load incomplete: 1 of 2'),
                ('1', 0, [big, small], 3, 'load incomplete: 1 of 3'), ('0', 0, [big, small, one], 3, {'LOG': '5', 'log': None, 'a': '1'}),
                ('0', 1, [big, small, one], 3, 'load incomplete: 2 of 3')):
            loaded.clear()
            srv.update(fold=fold, lost=lost)
            dump.write_text(''.join(parts) + end, encoding='utf-8', newline='\n')
            meta.unlink(missing_ok=True)
            if saved:
                meta.write_text(f'{{"tables":{saved}}}')
            if isinstance(want, str):
                with pytest.raises(RuntimeError, match=want):
                    list(ts.tenant_import('shop', 'src', 'neo', mask='personal'))
            else:
                out = list(ts.tenant_import('shop', 'src', 'neo', mask='personal'))
                assert loaded == want and out[-1].startswith(f'[shop] tenant neo imported: {len(want)} table(s)'), (fold, loaded, out)
                assert json.loads(meta.read_text())['tables'] == 3   # the dump's own count: the next target may not fold
            assert not list(cache.glob('*.load'))
        srv.update(fold='1', lost=0)
        for parts, refresh, want in (([small, one], True, '2 of 3'), (None, False, '2 of 3'), ([small, one, section('b', 2)], True, None), (None, False, None)):
            loaded.clear()   # a fresh dump saves the source's count: a rerun still refuses a short one, a refresh replaces the count
            srv['fresh'] = parts and ''.join(parts) + end
            with pytest.raises(RuntimeError, match=f'load incomplete: {want}') if want else contextlib.nullcontext():
                list(ts.tenant_import('shop', 'src', 'neo', mask='personal', refresh=refresh))
    held = []   # the claims at each read of the tenant list
    monkeypatch.setattr(ts, 'get_tenant_list', lambda e: held.append(list(state.read_state(e)['holds'])) or [
        {'name': 'Acme', 'registry': True, 'keep': None}, {'name': 'Kept', 'registry': True, 'keep': 'tenants.keep'}])
    monkeypatch.setattr(db, 'new_mark', lambda *a: 'm1')
    monkeypatch.setattr(db, 'test_smoke', lambda e: None)
    monkeypatch.setattr(config, 'event', lambda *a, **k: None)
    with pytest.raises(RuntimeError, match='nope : no such tenant.*kept : kept'):
        list(ts.tenant_drop('shop', ['ACME', 'nope', 'kept']))
    with monkeypatch.context() as mp:   # no mark: nothing is deleted
        mp.setattr(db, 'new_mark', lambda *a: (_ for _ in ()).throw(RuntimeError('binlog off')))
        with pytest.raises(RuntimeError, match='nothing deleted: no mark to go back to .binlog off'):
            list(ts.tenant_drop('shop', ['ACME']))
        mp.setattr(ts, 'get_tenant_foreign', lambda e, *a: state.update_state(e, lambda x: x['leases'].update(a={'agent': 'a'})) or [])
        with pytest.raises(RuntimeError, match='the env is in use'):   # a lease taken while the plans were made
            list(ts.tenant_drop('shop', ['ACME']))
        assert not gone and not [q for q in ran if 'DELETE FROM' in q]
        state.update_state('shop', lambda x: x['leases'].clear())
    out = list(ts.tenant_drop('shop', ['ACME']))
    assert gone == ['DROP DATABASE IF EXISTS `Acme`'] and out[-1].startswith('[shop] tenant Acme dropped'), out
    assert held[-1] == ['tenant drop ACME'], held   # claimed before the list is read
    from envy.lib import tenant_models as tm   # the column model's live tenants skip NULL (NOT IN with a NULL matches nothing)
    monkeypatch.setattr(tm, '_col_cfg', lambda e: {'table': 'adm.tenants', 'column': 'tenant'})
    monkeypatch.setattr(tm, 'get_tenant_column_tables', lambda e: ['orders'])
    monkeypatch.setattr(tm, 'clear_tenant_key_orphans', lambda e, steps, live, dry_run=False: live)
    assert tm._col_orphans({'e': 'shop'}).endswith('WHERE tenant IS NOT NULL')
    cfg['users'] = {'table': 'user'}   # a tenant whose schema is gone has no users of its own
    for no, ok in (('1049', True), ('1146', True), ('1045', False)):
        def gone_schema(e, q, *a):
            if q.startswith('SELECT DISTINCT `login`'):
                raise RuntimeError(f'ERROR {no} (42000) at line 1')
            return sql(e, q, *a)
        monkeypatch.setattr(ts, '_sql', gone_schema)
        with contextlib.nullcontext() if ok else pytest.raises(RuntimeError, match='a kept user could go'):
            assert 'user' not in [s['table'] for s in ts.get_tenant_plan('shop', 'Acme', ['Kept'])['steps']]
    del cfg['users']
    monkeypatch.setattr(ts, '_sql', sql)
    fks[:] = [[f't{i + 1}', 'pid', f't{i}', 'id', f'fk{i}'] for i in range(600)]
    cfg['table'] = 't0'
    with pytest.raises(RuntimeError, match='FK walk passed 500 steps'):
        ts.get_tenant_plan('shop', 'Acme', [])
