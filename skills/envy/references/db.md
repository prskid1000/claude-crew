# Local env DB (envy SKILL.md "Model" detail)
Sections: L12-16 Migration tool · L18-34 DB marks, restore, seed · L36-39 Test data · L41-43 DB temp · L45-47 DB buffer pool ·
  L49-65 Tenants

Readers: datay, devy (test data, migrations), coordinator (owner verbs), kitty.
- `db.engine`: a `lib/db_engines.py` adapter (a missing verb refuses). The cascade guard and schema tenants need mysql /
  mariadb (`supportsMarks`); never a whole dump. Snapshot engines revert their scopes whole.
- Scopes: `db.schemas` + `db.schemasQuery`, else `db.name`; a restore uses the mark's scopes; tenants that
  cannot be listed refuse it. On mysql / mariadb a restore of some schemas keeps
  the later marks for the others; a snapshot engine drops them.

## Migration tool (kind migration)
- `db.migrations.tool` (default none: touched tables come from changed files); `liquibase` = `crafty/lib/liquibase.py`.
- `db.migrations.sets` [ { name, tool, repo, changelog | dir, searchPath, schemas | schemasQuery, registry } ]: one per
  changelog master; unset: discovered (several masters refuse tag / rollback).
- `db.migrations.runAt` (after a tenant import): start | cmd (`db.migrations.cmd`, {tenant}) | none.

## DB marks, restore, seed
- A mark = a binlog position (or snapshot) plus the code live then: `mark -Name <n>`, auto `release-<n>` before each
  release and `use-<agent>` at each lease. Baselines `baseline-<nnnn>` (2 kept) are taken only when clean (no train, layer,
  lease or hold; seed and `clean` checks green). Marks need ROW binlog, FULL row image and metadata; they expire with the
  binlog (`marks.keepDays` 30, `marks.max` 60). A release that failed after its migrations and runs again keeps its first
  `release-<n>`, until a restore to it passes.
- `restore -Mark <n> | -Release <n> [-DryRun]` (owner, coordinator, kitty or datay): pauses holders, builds the mark's code, puts
  each touched table, object definition and row back, restarts, says "restore done". Tables it cannot restore exactly fall
  back to their `seed` items, named in the summary. A running train holds the DB service: `down` leaves it up, `restart`
  refuses.
- `db.cascadeGuard` (off): journals CASCADE / SET NULL child rows so a restore brings them back.
- `db.rollback` runs only with `db.restoreVia: tool-then-kit` or `-UseToolRollback`. `restore.after` [ { name, cmd } ]
  ({mark}): marker resets, reindex, cache clears after a restore and before a release with migrations.
- `seed [-Check]`: the env's baseline data (`envs.<env>.seed`, default `<state>/localenv/<env>.seed.json`, `items` with
  `check`, `create`, `tables`); creates on MISSING, on DRIFT only with `create.upsert`. DRIFT `routines:<schema>`: fix with
  the tool's `rerunRoutines`.
- `db.timeoutSec` (1800, query 120); `task -Task <name>`; `sql -Query` (read-only).

## Test data (SKILL.md "Local testing" step 2)
- Added data stays under `data.maxRows` / `data.maxMB` (the guard blocks more; supervise warns `DATA GROWTH`) and is
  dropped when done.
- A suite's tenant reset (~1 GB): once per lease; re-runs name their specs.

## DB temp
- mysql: each minute the controller kills the connection with the most temp on disk above `db.tempMaxGB` (5).
  `dbtemp [-Kill <id>]` lists / kills them.

## DB buffer pool
- mysql with `db.bufferPool`: a live lease or train grows `innodb_buffer_pool_size` to `busyMB` (2048); idle for
  `idle.graceMinutes` it shrinks to `idleMB` (256). `SET GLOBAL` only.

## Tenants (owner upkeep)
- `tenants.model`: none (default) | schema | database | column | instance; non-SQL engines: `sizes` only.
- `tenant list | drop -Name <t,..> [-DryRun] | orphans [-DryRun]` (config `tenants.registry`: schema, table, key, name,
  tables, idColumns, users, keep, keepFrom, verify). Kept tenants come from `keep` / `keepFrom`; no keep source refuses.
- An import or drop holds the env (`holds` in status) from its first check to its end: queued trains wait for it.
- Drop: refused while a lease, hold or train is on; takes a mark first; one transaction per tenant, then smoke + `verify`
  per kept tenant. A row of a staying tenant pointing at a dropped one: `BLOCKED` in the dry run, whole drop refused.
- `tenant import -From <source> -Tenant <schema> [-As <name>] -Mask <profile> [-DryRun] [-Refresh]`; config
  `tenants.import` (`sources`, `template`, `skipTables`, `set`, `restart`, `prodPattern`, `cacheHours`, `profiles`) and
  top-level `masking` (the org's rules for every 'personal' profile).
- Import refused: a prod source (marked or `prodPattern`), a writable one (`@@read_only` 0), over `maxMB`
  (`localEnv.db.importMaxMB` 500), a taken name, a live lease, hold or train; on a server that folds table names
  (`lower_case_table_names` not 0), two tables whose names differ only in case and both have rows (an empty one is left out).
- The schema streams through the mask and is never stored unmasked; registered by cloning the `template` tenant's rows;
  then `db.migrations.runAt` (start: trains run again from here, a restarted service may need its build), `verify`,
  `seed -Check`. One masked copy per source + tenant + profile is reused until
  `-Refresh` or `cacheHours`. Lanes: import per lane (`-Env <env><k>`). A failed load deletes only the rows it inserted.
