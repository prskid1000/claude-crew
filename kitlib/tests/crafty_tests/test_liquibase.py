"""liquibase: devtools.py lbcheck on a small changelog (re-added column, no rollback, empty "not reversible" rollback, rollback beside
tagDatabase), crafty.py check -Step migrations running it, and the routine / history SQL against an SQL stub.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area liquibase. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os
import os.path as osp
from pathlib import Path

import pytest

from helpers import entry, get_json, save_git_repo, set_json

MASTER = '''<databaseChangeLog xmlns="http://www.liquibase.org/xml/ns/dbchangelog">
 <include file="changelog/20240101000000_a.xml" relativeToChangelogFile="true"/>
 <include file="changelog/20240102000000_b.xml" relativeToChangelogFile="true"/>
</databaseChangeLog>
'''
A = '''<databaseChangeLog xmlns="http://www.liquibase.org/xml/ns/dbchangelog">
 <changeSet id="a1" author="t"><createTable tableName="orders"><column name="id" type="int"/><column name="note" type="text"/></createTable></changeSet>
</databaseChangeLog>
'''
B = '''<databaseChangeLog xmlns="http://www.liquibase.org/xml/ns/dbchangelog">
 <changeSet id="b1" author="t"><addColumn tableName="orders"><column name="note" type="text"/></addColumn></changeSet>
 <changeSet id="b2" author="t"><dropColumn tableName="orders" columnName="note"/></changeSet>
 <changeSet id="b3" author="t"><!-- not reversible --><sql>update orders set id = id</sql><rollback/></changeSet>
 <changeSet id="b4" author="t"><tagDatabase tag="t4"/><rollback/></changeSet>
 <changeSet id="b5" author="t"><tagDatabase tag="t5"/></changeSet>
</databaseChangeLog>
'''
LEGACY = {'migrations': {'tool': 'liquibase', 'lbcheck': {'requireRollback': True, 'tagDatabaseAlone': True, 'stampPattern': r'(\d{14})',
                                                           'roots': [r'^(.*?)[\\/]config[\\/]liquibase[\\/]', r'^(.*[\\/]resources)[\\/]']}}}


@pytest.fixture(scope='module')
def lb(module_kit):
    """(kit, repo, master.xml, cfg path): a kit copy and a repo with config/liquibase (a git repo, a custom stack)."""
    k = module_kit
    repo = Path(k).parent / 'lb-repo'
    d = repo / 'config' / 'liquibase'
    (d / 'changelog').mkdir(parents=True)
    (d / 'master.xml').write_text(MASTER)
    (d / 'changelog' / '20240101000000_a.xml').write_text(A)
    (d / 'changelog' / '20240102000000_b.xml').write_text(B)
    return k, repo, str(d / 'master.xml'), osp.join(k, 'skills', 'crafty', 'kit.local.json')


def lbcheck(k, master, since):
    return entry(k, 'crafty', 'lbcheck', master, since, script='devtools.py')


@pytest.mark.real
def test_lbcheck_default(lb):
    k, _, m, _ = lb
    r = lbcheck(k, m, '0')
    assert r.returncode == 1 and 'b1: addColumn orders.note already exists' in r.out and not any(f'{b}:' in r.out for b in ('b2', 'b3', 'b4'))
    assert 'ISSUES 1' in r.out


@pytest.mark.real
def test_lbcheck_default_nothing(lb):
    k, _, m, _ = lb
    r = lbcheck(k, m, '20240102000000')
    assert r.returncode == 0 and 'ISSUES 0' in r.out


@pytest.fixture(scope='module')
def legacy(lb):
    """The legacy rule set (what kitbag.py migrate writes for an older kit.local.json)."""
    set_json(lb[3], LEGACY)
    return lb


@pytest.mark.real
def test_lbcheck_rules(legacy):
    k, _, m, _ = legacy
    r = lbcheck(k, m, '20240102000000')
    for s in ('b1: addColumn orders.note already exists', 'b2: dropColumn without a <rollback>', 'b3: marked not reversible',
              'b4: <tagDatabase> beside <rollback>', 'ISSUES 4'):
        assert s in r.out, (s, r.out)
    assert r.returncode == 1 and 'b5:' not in r.out


@pytest.mark.real
def test_lbcheck_older_replayed(legacy):
    k, _, m, _ = legacy
    r = lbcheck(k, m, '20250101000000')
    assert r.returncode == 0 and 'ISSUES 0' in r.out


@pytest.mark.real
def test_lbcheck_changed_scope(lb, tmp_path):
    """lb_check lists the changelogs a branch adds past its merge-base with the MR target (repos[].target, else origin/HEAD); with no target ref, the files of the date window."""
    import subprocess
    import sys
    from conftest import clean_env

    def changed(repo):
        code = (f"import sys, os; sys.path[:0] = [r'{lb[0]}/kitlib', r'{lb[0]}/kitlib/crafty']\nfrom lib import liquibase as L\n"
                f"print('CH=' + '|'.join(L.changed_logs(r'{repo}', '20200101')))")
        r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', env=clean_env(str(tmp_path / 'home')), timeout=60)
        return next((l[3:].split('|') for l in r.stdout.splitlines() if l.startswith('CH=')), [r.stderr[-300:]])
    repo = tmp_path / 'scope-repo'
    repo.mkdir()
    (repo / 'm-master.xml').write_text(MASTER)
    (repo / 'x.xml').write_text(A)
    save_git_repo(repo, 'main adds X')
    assert sorted(changed(repo)) == ['m-master.xml', 'x.xml']   # no origin ref: the date window
    from helpers import git
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    git(repo, 'remote', 'add', 'origin', 'https://host.invalid/g/scope-repo.git')
    (repo / 'y.xml').write_text(B)
    save_git_repo(repo, 'branch adds Y')
    assert sorted(changed(repo)) == ['m-master.xml', 'x.xml', 'y.xml']   # origin/main alone names no target: the date window
    cfg = lb[3]
    keep = get_json(cfg) if osp.exists(cfg) else None
    set_json(cfg, {**(keep or {}), 'repos': [{'name': 'scope-repo', 'target': 'main'}]})
    try:
        assert changed(repo) == ['y.xml']   # repos[].target
    finally:
        set_json(cfg, keep) if keep is not None else os.remove(cfg)
    git(repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
    assert changed(repo) == ['y.xml']   # the host's default branch
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')   # a branch with no changelog change: nothing from main's window
    assert changed(repo) == ['']
    (repo / 'z.xml').write_text(A)   # not added yet
    assert changed(repo) == ['z.xml']


@pytest.mark.real
def test_keepboth_reads_a_banner_as_text(kit, tmp_path):
    """devtools.py keepboth: a `-- =====` line inside a block is text, never the separator; both sides stay whole."""
    import importlib.util
    sp = importlib.util.spec_from_file_location('lb_t', osp.join(kit, 'kitlib', 'crafty', 'adapters', 'liquibase.py'))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    f = tmp_path / 'a.sql'
    f.write_text('<<<<<<< o\n-- ==========\nA=1\n||||||| b\nold\n=======\n-- ==========\nB=2\n>>>>>>> t\nend\n')
    assert m.keepboth([str(f)]) == 0 and f.read_text() == '-- ==========\nA=1\n-- ==========\nB=2\nend\n'


def test_routine_and_history_sql(monkeypatch, tmp_path):
    """missing_routines / rerun_routines / unmerged against an SQL stub: every schema goes through eng.sql_id (a postgres-style
    quote here), a missing routine's history row is deleted, an applied changeSet the files lack is listed; a set's base dir is a
    whole path part (api is no prefix of api-v2)."""
    import types
    from crafty.lib import liquibase as L
    (tmp_path / 'changelog').mkdir()
    (tmp_path / 'changelog' / 'r.xml').write_text('<databaseChangeLog>\n <changeSet id="r1" author="t"><sql>CREATE PROCEDURE p_one() BEGIN END</sql></changeSet>\n</databaseChangeLog>\n')
    seen = []

    def db_sql(e, sql):
        seen.append(sql)
        if 'MAX(ORDEREXECUTED)' in sql: return [('changelog/r.xml', 1)]
        if sql.startswith('SELECT AUTHOR'): return [('t', 'r1', 'changelog/r.xml'), ('t', 'gone', 'old.xml')]
        return []
    ms = {'tool': 'liquibase', 'name': 'default', 'dir': str(tmp_path), 'schemas': ['a"b']}
    from envy.lib import db_engines as eng   # the env's db.engine picks the quote (postgres here)
    monkeypatch.setattr(eng, 'sql_q', lambda v: "'" + str(v).replace("'", "''") + "'")
    monkeypatch.setattr(L, '_envy', lambda: (types.SimpleNamespace(resolve_mig_sets=lambda e: [ms]), None, None, eng, types.SimpleNamespace(db_sql=db_sql, get_db_engine_name=lambda e: 'postgres')))
    g = L.missing_routines('e1')[0]
    assert g['names'] == ['p_one'] and g['history'] == 'DATABASECHANGELOG'   # envy seed's DRIFT line names the tool's own table
    assert L.rerun_routines('e1')[-1].startswith('routines p_one missing in a"b: 1 changeSet row(s) deleted')
    assert "DELETE FROM \"a\"\"b\".DATABASECHANGELOG WHERE (FILENAME = 'changelog/r.xml' AND AUTHOR = 't' AND ID = 'r1')" in seen
    assert L.unmerged('e1') == [{'schema': 'a"b', 'set': 'default', 'count': 1, 'sample': ['t:gone@old.xml']}]
    assert all('"a""b"' in s or "'a\"b'" in s for s in seen) and not any('`' in s for s in seen)
    assert [eng.sql_id('a', x) for x in ('mysql', 'sqlserver')] == ['`a`', '[a]'] and L._show(str(tmp_path), 'HEAD:x.xml') == ''   # no repo: no old text
    v2 = str(tmp_path / 'api-v2')
    monkeypatch.setattr(L, 'master_files', lambda d: [osp.join(v2, 'liquibase', 'master.xml')] if d == v2 else [])
    monkeypatch.setattr(L, 'schemas', lambda e: [])
    assert L.discovered_set({'e': 'e1', 'dirs': [{'dir': str(tmp_path / 'api'), 'repo': 'api'}, {'dir': v2, 'repo': 'api-v2'}]})['repo'] == 'api-v2'


def check_migrations(k, d, *extra):
    return entry(k, 'crafty', 'check', '-Dir', d, '-Step', 'migrations', *extra)


@pytest.mark.real
def test_check_runs_lbcheck(legacy):
    k, repo, _, cfg = legacy
    (repo / '.claude-stack.json').write_text('{ "stack": "custom", "commands": { "compile": "echo ok" } }')
    if not (repo / '.git').exists():
        save_git_repo(repo, 'lb')
    set_json(cfg, LEGACY)
    r = check_migrations(k, repo, '-Since', '20240102000000')
    assert r.returncode == 1 and '[check] liquibase:' in r.out and 'ISSUES 4' in r.out, r.out


@pytest.mark.real
def test_check_tool_unset(legacy):
    k, repo, _, cfg = legacy
    if not (repo / '.git').exists():
        save_git_repo(repo, 'lb')
    set_json(cfg, {})
    try:
        r = check_migrations(k, repo, '-Since', '20240102000000')
    finally:
        set_json(cfg, LEGACY)
    assert r.returncode == 0 and 'no migration tool configured' in r.out and 'ISSUES' not in r.out


@pytest.mark.real
def test_check_tool_no_adapter(legacy):
    k, repo, _, cfg = legacy
    if not (repo / '.git').exists():
        save_git_repo(repo, 'lb')
    set_json(cfg, {'migrations': {'tool': 'flyway'}})
    try:
        r = check_migrations(k, repo, '-Since', '20240102000000')
    finally:
        set_json(cfg, LEGACY)
    assert r.returncode == 5 and 'migration tool flyway has no kit check' in r.out


# the liquibase adapter (legacy migrations.tool): other tools' migration files are UNRUN
@pytest.mark.parametrize('files,n', [({'db/migrate/20240101000000_x.rb': 'def change; end', 'CHANGELOG.md': 'x', 'database/migrations/2024_01_01_000000_x.php': '<?php'}, 2),
                                     ({'alembic/versions/a1_x.py': 'x', 'prisma/migrations/1_x/migration.sql': 'x', 'db/migration/V1__x.sql': 'x'}, 5)],
                         ids=['other-tools', 'flyway-alembic-prisma'])
@pytest.mark.real
def test_check_unrun_other_tools(lb, files, n, tmp_path_factory):
    k, _, _, cfg = lb
    ud = tmp_path_factory.getbasetemp() / 'unrun-repo'
    if not ud.exists():
        ud.mkdir()
        (ud / 'package.json').write_text('{ "name": "x" }')
        (ud / '.claude-stack.json').write_text('{ "stack": "custom", "commands": { "typecheck": "node tsc.js" } }')
        save_git_repo(ud, 'init')
    for p, v in files.items():
        (ud / p).parent.mkdir(parents=True, exist_ok=True)
        (ud / p).write_text(v)
    save_git_repo(ud, 'add')
    set_json(cfg, {'migrations': {'tool': 'liquibase'}})
    r = check_migrations(k, ud)
    assert r.returncode == 5 and f'UNRUN: {n} migration file(s) of another tool' in r.out
    if n == 2:
        assert '000000_x.php' in r.out and 'CHANGELOG' not in r.out


@pytest.mark.real
def test_a_change_file_no_master_includes_is_an_issue(lb, capsys, monkeypatch):
    """A forgotten include was green: the migration never ran. A changed .sql file is named as not checked."""
    from crafty.lib import liquibase as L
    k, repo, m, _ = lb
    new = ['config/liquibase/changelog/20240103000000_c.xml', 'config/liquibase/changelog/20240104000000_d.sql']
    for f in new:
        (repo / f).write_text(A.replace('orders', 'items').replace('a1', 'c1') if f.endswith('xml') else '--liquibase formatted sql\n')
    (repo / 'pom.xml').write_text('<project/>')
    try:
        assert not L._is_changelog(str(repo), 'pom.xml') and all(L._is_changelog(str(repo), f) for f in new)
        monkeypatch.setattr(L, 'changed_logs', lambda *a: new)
        rc = L.lb_check(str(repo), ['config/liquibase/master.xml'], '20250101000000')
        out = capsys.readouterr().out
        assert rc == 1 and all(f'{f}: not included by any master' in out for f in new) and 'UNSEEN' not in out
        keep = (repo / 'config/liquibase/master.xml').read_text()
        inc = ''.join(f' <include file="changelog/{f.rpartition("/")[2]}" relativeToChangelogFile="true"/>\n' for f in new)
        (repo / 'config/liquibase/master.xml').write_text(keep.replace('</databaseChangeLog>', inc + '</databaseChangeLog>'))
        rc = L.lb_check(str(repo), ['config/liquibase/master.xml'], '20250101000000')
        out = capsys.readouterr().out
        assert rc == 0 and 'not included' not in out and f'{new[1]}: changed, not checked' in out
        sub = 'config/liquibase/changelog/v2/20240105000000_e.XML'   # includeAll reads its sub folders
        (repo / sub).parent.mkdir()
        (repo / sub).write_text(A.replace('orders', 'parts').replace('a1', 'e1'))
        new.append(sub)
        (repo / 'config/liquibase/master.xml').write_text(keep.replace('</databaseChangeLog>', ' <includeAll path="changelog/v2" relativeToChangelogFile="true"/>\n</databaseChangeLog>'))
        L.lb_check(str(repo), ['config/liquibase/master.xml'], '20250101000000')
        assert f'{sub}: not included' not in capsys.readouterr().out
        (repo / 'config/liquibase/master.xml').write_text(keep)
        monkeypatch.setattr(L, 'masters', lambda top, other=False: ['db/changelog/master.yaml'] if other else [])   # a YAML master may include it: said, no red
        assert L.lb_check(str(repo), ['config/liquibase/master.xml'], '20250101000000') == 0 and 'or db/changelog/master.yaml includes it: not read' in capsys.readouterr().out
    finally:
        for f in [*new, 'pom.xml']:
            (repo / f).unlink()
