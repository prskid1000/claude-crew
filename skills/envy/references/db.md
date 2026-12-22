# Local env DB (envy SKILL.md "Model" detail)
Sections: L11-19 Migration tool · L21-61 DB marks, restore, seed · L63-65 Test data · L67-71 DB temp · L73-76 DB buffer pool ·
  L78-117 Tenants

Read by: datay, devy (test data, migrations), the coordinator (owner verbs), kitty.
- `db.engine` = a `lib/db_engines.py` adapter (kind db-engine; missing verb refuses). Cascade guard and schema tenants need
  mysql / mariadb (`supportsMarks`); never a whole dump. Snapshot marks (sqlserver, sqlite, oracle, search engines) revert
  the scopes whole.
- Scopes: `db.schemas` + `db.schemasQuery`, else `db.name`; a mark records them, a restore uses the mark's.

## Migration tool (kind migration)
- `db.migrations.tool` (else top-level `migrations.tool`; default none: no tool verbs, touched tables from changed files).
  `liquibase` = `crafty/lib/liquibase.py` (verbs check, discover, pendingSql, tag, rollback, resetEdited, missingRoutines,
  rerunRoutines, historyScopes, unmerged).
- `db.migrations.sets` [ { name, tool, repo, changelog | dir, searchPath, schemas | schemasQuery, registry } ] (paths relative
  to the repo's service folder): one per changelog master. Unset: the tool discovers one; several masters then refuse tag /
  rollback / touched. Tag runs the registry's set and scope first, rollback last.
- `db.migrations.runAt` (what a tenant import runs after the load): start (the `tenants.import.restart` services migrate at
  start) | cmd (`db.migrations.cmd`, {tenant}) | none.

## DB marks, restore, seed
- Mark = binlog position (or snapshot) + the code live then: `mark -Name <n>` by hand, `release-<n>` before each release's
  code first runs, `use-<agent>` at each new lease.
- Baseline (`baseline-<nnnn>`, 2 kept): an init's copy, a green `seed`, a DB start with none; then in place when clean after
  a release or lease: no train, layer, lease or hold; seed and the seed file's `clean` [ { name, sql, expect `^0$` } ] green
  (none: never); tool verb `unmerged` empty.
- Slices: a release with migrations (layers or target) also keeps: the CREATE text of each table its migrations touch
  (`db.migrateSql` = the tool's dry-run SQL; unset: each set's pendingSql, e.g. `liquibase update-sql`; else the changed
  migration files' text); rows its DDL destroys (dropped / retyped column: primary key + column; dropped table: its rows);
  every view / routine / trigger / event definition.
- `restore -Mark <n> | -Release <n> [-DryRun]` (owner / coordinator): holders told to pause, the mark's code built, writers
  stopped, renames undone, each touched table back to its CREATE text (newest slice first), object definitions back, row
  changes after the mark flashed back newest first (FK orphans / duplicate keys checked per batch), AUTO_INCREMENT reset,
  started, "restore done". A running train (restore, deploy) holds the DB service: `down` leaves it up, `restart` refuses.
- A statement group on a table with triggers: undone as inverted binlog row events (no trigger fires).
- Cascade guard (`db.cascadeGuard` true; default off; `doctor` installs it, again after migrations, a tenant import and before
  a mark that sees a new scope; `teardown` removes it): journals child rows of CASCADE / SET NULL foreign keys; they come back
  the same way.
- Refused: a restore including the registry scope when a mark's scope is gone since (a dropped tenant); `restore -Schemas`
  with a tenant scope but not the registry's.
- A table not restorable exactly (structure changed with no slice, a cascade before the guard, a failed batch, FLOAT after
  DDL) falls back to its `seed` items (`tables`), named in the summary. Refused only when the binlog lacks the rows
  (statement-format DML).
- A schema dropped / created after the mark (a tenant reset): its tables fall back to seed; its objects stay as now (never
  dropped as new).
- `db.rollback` (a rollback command; the tool's name or `tool`: its tag `release-<n>` per set before each release's
  migrations, rolled back to) runs only with `db.restoreVia: tool-then-kit` or `-UseToolRollback`.
- `restore.after` [ { name, cmd } ] ({mark}): after a restore and before a release with migrations switches over
  (`onMigrations: false`: after restores only): marker resets (a "latest changeSet" marker skips a layer's changeSet
  included above the target's newest), reindex, cache clears.
- That release first runs the tool's `resetEdited` verb (liquibase: nulls `MD5SUM` of applied changeSets a rebuilt layer
  edited and its target lacks; the edited DDL is not re-applied), each named in the notes and `<env>-migrations.log`.
- Marks expire with the binlog (`binlog_expire_logs_seconds`; `marks.keepDays` 30, `marks.max` 60); need ROW format, FULL
  row image, FULL metadata.
- `seed [-Check]`: the env's baseline data (`envs.<env>.seed`, JSON `items` [ { name, check: { sql, expect } | { cmd },
  create: { cmd, upsert }, how, needs, tables } ], default `<state>/localenv/<env>.seed.json`). A create runs on MISSING,
  on DRIFT only with `create.upsert: true`, then the check again; the last line names each item not created and why.
- A tool with `missingRoutines` (liquibase) adds DRIFT `routines:<schema>` = a procedure / function an executed migration
  created that the schema lacks (fix: `rerunRoutines`, reset a migration skip marker, restart).
- `db.timeoutSec`: seconds, one or per hook (default 1800, query 120). `tasks` (`task -Task <name>`),
  `sql -Query` (read-only).

## Test data (SKILL.md "Local testing" step 2)
- Added data under `data.maxRows` / `data.maxMB` (guard blocks more; supervise warns `DATA GROWTH`), dropped when done.
- A suite's tenant reset (~1 GB): once per lease; re-runs name their specs.

## DB temp
- mysql: each minute the controller kills the connection with the most temp on disk (temp tablespaces + TempTable mmap
  files) above `db.tempMaxGB` (5).
- `dbtemp [-Kill <id>]` lists / kills them (env file credential); `storage.db.use` = `envy.py dbtemp -Env <env>`,
  `storage.db.kill` = the same `-Kill {id}`.

## DB buffer pool
- mysql, `db.bufferPool` set: a lease or train live on any env of that server grows `innodb_buffer_pool_size`
  online to `busyMB` (2048); none for `idle.graceMinutes`: shrinks to `idleMB` (256). Chunk-aligned, one resize at a time,
  never mid switch-over; `db.expect` skips it; `SET GLOBAL` only (my.cnf / `SET PERSIST` keeps the idle size).

## Tenants (owner upkeep)
- `tenants.model`: none (default; verbs refuse) | schema (a schema per tenant + a registry) | database (same, databases as
  schemas) | column (one scope; `tenants.column` { table, column }) | instance (`tenants.instances` [{ name, db }]: list,
  orphans). Non-SQL engines (redis, search): `sizes` only.
- `tenant list | drop -Name <t,..> [-DryRun]` (schema model: `tenants.registry` or flat `tenants` { schema, table, key,
  name (required, no defaults), tables, idColumns, nameColumns, users { table, key, tenantTable, tenantKey }, keep, keepFrom,
  verify }).
- `tenant orphans [-DryRun]` (also `restore.after`), after a mark, drops: `links` [{ table, tenant, column, target
  `<table>.<column>` }] rows of no target; column: rows no registry row names; instance: `links` of no instance.
- Kept = `keep` or a name in `keepFrom` (default none; files, { file, keys }, `builtin:kit-config` / `builtin:targets` /
  `builtin:seed`); no keep source refuses. Drop takes a mark first.
- Drop: refused while a lease, hold or train is on; per tenant one transaction (registry row, its FK children, `tables` rows
  by id / name column (an id column with an FK to another table: only through that FK), users no staying tenant has), then
  the schema; 0 references left checked, smoke + `verify` ({tenant}) per kept tenant. A planned row pointing at a staying
  row: `BLOCKED` in the dry run, whole drop refused.
- `tenant import -From <source> -Tenant <schema> [-As <name>] -Mask <profile> [-DryRun] [-Refresh]`. Config `tenants.import`:
  - `sources` { <name>: { creds (a command printing JSON host, port, user, password) | host, port, user, passwordEnv; prod;
    requireReadOnly (true); adminSchema; maxMB (`db.importMaxMB` 500) } }, `template`, `skipTables`, `set` { "<table>.<column>":
    "<value | {tenant} | {source:<table>.<column>}>" }, `restart`, `prodPattern`, `cacheHours` (unset: never expires).
  - `profiles` { <name>: { extends ('personal', built in: names, emails, phones, addresses, logins, secrets by column name;
    '' = none), rules { "<table>.<column> glob": kind | { kind, value } } (keep, null, fixed, password, hash, email, login,
    shape, first, last, name, address, text), skipData, passwordHash, salt (unset: random per machine,
    `<state>/localenv/mask-salt`), keepValues, keepDomains, scanEmails (true) } }.
  - Top-level `masking` { rules (an app's own columns, after the profile's, before the built-in), logins (kept as-is),
    names { first, last, streets } }: the org's masking for every 'personal' profile.
- Import refused: a prod source (marked or `prodPattern`), a writable one (`@@read_only` 0), a schema over `maxMB`, a
  taken name, a live lease, hold or train.
- Import flow: schema streamed through the mask (never stored unmasked; per salt, a value masks alike in every table),
  loaded as `<name>`; registered by cloning the `template` tenant's registry rows (new ids; name columns and text values
  equal to the template's name = `<name>`; `set` on top) in one transaction (failure drops the new schema and its registry
  rows); routines, triggers, events come along (DEFINER dropped); a routine the source lacks while its history says it ran
  is made pending (tool verb `rerunRoutines`); a mark before the load, `restore.after` hooks (marker resets), the cascade
  guard; then `db.migrations.runAt`, `verify`, `seed -Check`. `tenants.import.register`: builtin:clone (default) or a
  command ({tenant} {template} {source}).
- Saved copy: one masked dump per source + tenant + profile config (`profiles.<p>` + `masking`; kept over kit updates:
  migrations update it), reused until `-Refresh` or `cacheHours`; source read only with no usable copy (reuse reads only its
  metadata). Profile changed: old copy reused, warned (no unmasked copy to re-mask);
  `-Refresh` masks a new one. Lanes (own DB copies): import on each lane (`-Env <env><k>`), one source read.
- A failed load or registration deletes only the registry rows it inserted (auto-increment id above the max before it; a
  plan row pointing at a staying tenant's row: left, named); a template plan reaching other tenants' rows is refused.
