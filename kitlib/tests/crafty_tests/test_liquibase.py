"""liquibase: devtools.py lbcheck on a small changelog (re-added column, no rollback, empty "not reversible" rollback, rollback beside
tagDatabase) and crafty.py check -Step migrations running it.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area liquibase. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os
import os.path as osp

import pytest

from conftest import copy_kit
from helpers import entry, save_git_repo, set_json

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
def lb(tmp_path_factory):
    """(kit, repo, master.xml, cfg path): a kit copy and a repo with config/liquibase (a git repo, a custom stack)."""
    base = tmp_path_factory.mktemp('lb')
    k = copy_kit(str(base / '.claude'), ['skills/', 'kitlib/', 'AGENTS.md'], store=os.environ.get('KIT_TESTS_STORE'))   # .py linked, as test_crafty
    os.makedirs(base / 'home', exist_ok=True)
    repo = base / 'lb-repo'
    d = repo / 'config' / 'liquibase'
    (d / 'changelog').mkdir(parents=True)
    (d / 'master.xml').write_text(MASTER)
    (d / 'changelog' / '20240101000000_a.xml').write_text(A)
    (d / 'changelog' / '20240102000000_b.xml').write_text(B)
    return k, repo, str(d / 'master.xml'), osp.join(k, 'skills', 'crafty', 'kit.local.json')


def lbcheck(k, master, since):
    return entry(k, 'crafty', 'lbcheck', master, since, script='devtools.py')


def test_lbcheck_default(lb):
    k, _, m, _ = lb
    r = lbcheck(k, m, '0')
    assert r.returncode == 1 and 'b1: addColumn orders.note already exists' in r.out and not any(f'{b}:' in r.out for b in ('b2', 'b3', 'b4'))
    assert 'ISSUES 1' in r.out


def test_lbcheck_default_nothing(lb):
    k, _, m, _ = lb
    r = lbcheck(k, m, '20240102000000')
    assert r.returncode == 0 and 'ISSUES 0' in r.out


@pytest.fixture(scope='module')
def legacy(lb):
    """The legacy rule set (what kitbag.py migrate writes for an older kit.local.json)."""
    set_json(lb[3], LEGACY)
    return lb


def test_lbcheck_rules(legacy):
    k, _, m, _ = legacy
    r = lbcheck(k, m, '20240102000000')
    for s in ('b1: addColumn orders.note already exists', 'b2: dropColumn without a <rollback>', 'b3: marked not reversible',
              'b4: <tagDatabase> beside <rollback>', 'ISSUES 4'):
        assert s in r.out, (s, r.out)
    assert r.returncode == 1 and 'b5:' not in r.out


def test_lbcheck_older_replayed(legacy):
    k, _, m, _ = legacy
    r = lbcheck(k, m, '20250101000000')
    assert r.returncode == 0 and 'ISSUES 0' in r.out


def test_lbcheck_changed_scope(lb, tmp_path):
    """lb_check lists the changelogs a branch adds past its merge-base with origin/*; with no origin ref, the files of the date window."""
    import subprocess
    import sys
    from conftest import clean_env

    def changed(repo):
        code = (f"import sys, os; sys.path[:0] = [r'{lb[0]}/kitlib', r'{lb[0]}/kitlib/crafty']\nfrom lib import liquibase as L\n"
                f"L.lb_check(r'{repo}', ['m-master.xml'], '20200101', show=True)\nprint('CH=' + os.environ['LBCHECK_CHANGED'])")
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
    (repo / 'y.xml').write_text(B)
    save_git_repo(repo, 'branch adds Y')
    assert changed(repo) == ['y.xml']
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')   # a branch with no changelog change: nothing from main's window
    assert changed(repo) == ['']


def check_migrations(k, d, *extra):
    return entry(k, 'crafty', 'check', '-Dir', d, '-Step', 'migrations', *extra)


def test_check_runs_lbcheck(legacy):
    k, repo, _, cfg = legacy
    (repo / '.claude-stack.json').write_text('{ "stack": "custom", "commands": { "compile": "echo ok" } }')
    if not (repo / '.git').exists():
        save_git_repo(repo, 'lb')
    set_json(cfg, LEGACY)
    r = check_migrations(k, repo, '-Since', '20240102000000')
    assert r.returncode == 1 and '[check] liquibase:' in r.out and 'ISSUES 4' in r.out, r.out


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
