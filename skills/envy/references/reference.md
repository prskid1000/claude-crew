# Local env reference (envy SKILL.md "Model" detail)
Sections: L7-28 Train and leases · L30-54 Lanes · L56-65 Lane service standard · L67-70 Names · L72-101 Config ·
  L103-128 Speed and disk · L130-133 Cleanup

Readers: kitty, the coordinator (`localEnv`, owner verbs), any agent puzzled by a NOTICE, wait or lane.

## Train and leases
- A train (SKILL.md "Model") also takes deploys queued during its lease wait.
- A layer also leaves when merged, gone from origin, its agent finished (`bossy.py release`; `-Force` if checks fail) or no
  live holder is left past the grace (supervise); never a paused or handed-off agent's. An env with no lease or hold drops
  at the next lease (`status`; leases.jsonl kind env-layer).
- A lease keeps services up while its live holder uses them (a gated check or a lib/browser.py session counts); one unused
  for `leaseIdleMinutes` is released. Only an `-Owner` lease ends at a set time.
- A train waits `leaseMinutes` (30) for leases on its services (`maxLeaseMinutes` 120 while a check runs or the lease is in
  use), tells holders "deploy of <svc> starting, pause" (inbox, `status -Agent` NOTICE), deploys, then says "deploy done,
  re-run your checks". Leases stay.
- A train worker gone (pid and start time) or quiet (phase, logs) for `trainStallMinutes` (45) is killed; its requests
  requeue (supervise ACT TRAIN STALLED).
- Only leases and holds start or crash-restart services, each in a start worker. With no holder a service stops after the
  idle grace, or at once under memory pressure (a start waiting for RAM; a CPU wait does not count).
- A dependency of a waiting, starting or train-switched service is never idle. An out-of-memory log line restarts its
  service. Idle services stop within one tick, also while a train waits.
- Starts wait for RAM (`roomWaitMinutes` 30, then fail; floor learned or `keepFreeGB`) and for CPU over `cpuMaxPct` 90
  (`cpuWaitMinutes` 2, then start; `status`: waiting CPU until HH:mm). Starts up to `cpuSmallStartSec` 30 skip the CPU
  wait; bigger ones share one machine-wide queue, shortest first with aging.
- A start also starts a down `dependsOn` nobody starts and waits until it is healthy; one failing on a dependency
  connection waits again and retries once. While a dependency stays down, the release stays staged.
- Restart backoff (3 / 30 min) counts only real starts.

## Lanes
- `envs.<env>.lanes` `{ max, portStep 100 }`: env copies, each with its own state, controller, train and folders.
- Lane 1 is `<env>`, lane k `<env><k>` ("Names"). All derive alike: service ports plus (k-1) x portStep; `{lane}` ('' or
  k), `{port:<svc>}` and `:<old port>` follow in every string.
- `envs.<lane id>` (or an older id) overrides that lane (its own DB service: `db.port` follows). Env files: `<env>.env`,
  `<env><k>.env`.
- `-Env <env>`: the agent's lane, else the named lane (use, task), else for deploy the least busy warm lane (services up or
  a train; shared when busy; skips one others lease for a free one with room).
- A cold lane opens when the warm queue wait reaches `localEnv.lanes.openAfterMinutes` (learned) and free RAM minus the
  keep-free floor holds its services. `-Env <lane id>` / `-Lane <k>` opens or pins one; owner verbs use the named lane.
- An extra lane's services stop unheld past `idle.graceMinutes` (at least 3 start times); `status` prints `lanes open N of M
  (why)`. Lanes with the same layers never move target (`refresh`).
- API calls: `pokey.py api -Target <target>-<bird>` (`-falcon` is lane 1); seed files use `{bird}` (`-Target
  local-shop-{bird}`).
- `envy.py sql`: `SHOW COLUMNS FROM <table>` first, no guessed columns.
- `services[].init` `{ cmd, creates, timeoutSec, donor }` runs before a start while `creates` is missing (the lane's own data
  copy); `donor` (a lane id) must be a clean baseline (db.md).
- A lane's own DB (`db.port`) down: marks wait; db checks, pool, mark expiry and temp watchdog pause; a train starts it
  for DB steps and keeps it up.
- A new release staged for a service in start backoff resets it, like `restart`.
- `services[].sharedFiles` (read-only paths): one hard-linked copy per blob, never checked out in lanes.
- `services[].shareBuild: true` (a build reading no per-lane value): stage another lane's copy of the same inputs and
  config, no build.
- `services[].shareCheckBuild` (unset: on for Maven `package` with no `prepare` or build `env`): stage the `crafty.py check
  -Step build` jar of the same clean tree, folder and -P / -D flags, no build. Never Spring Boot (no repackage).

## Lane service standard
Every local-env service; `doctor` checks it (`lib/lane_standard.py`; rows WARN; `localEnv.laneStandard: "FAIL"` makes a
breach stop `deploy`):
- One per lane and product, never shared; data folder, log folder and port carry the lane id (`{bird}` in a template).
- envy starts it at a lease (`start`, with `init` when it has data to copy) and stops it when idle (`idle.graceMinutes`);
  never `external` (always on), never an OS service.
- Data and logs under the kit (`.state/localenv/lanes/<service>-<product>-<bird>`), never the system drive; low-write
  settings (MySQL lane ini: doublewrite off, `sync_binlog=0`).
- Move a base env: `kitlib/envy/lib/mysql_base_move.py` (`-Apply` copies product schemas only, `-Rename [-Ids nn]` renames
  lanes, `-Config`; config `localEnv.baseMove`).

## Names
- `localEnv.laneIds` (default `bird`): `nn` gives `lane-<10 x env index + k>`, `bird` gives `<product>-<bird>` (shown
  `shop·Kestrel`); the id is used in `-Env`, state and logs. Older ids warn (`doctor`: old keys).
- Layer branch `lane/<product>-<bird>` (a second target adds `-<target>`), never pushed.

## Config
- Envs inherit `localEnv.defaults`, then `envs.<env>.extends` (another env); objects merge, named lists (`services`,
  `smoke`) merge by `name`.
- `services[].target`: a branch other than the repo's `target`; a second target of one repo gets its own lane worktree and
  branch `lane/<product>-<bird>-<target>`, keyed `<repo>@<target>`.
- `envy.py doctor` checks hook scripts, env file, ports, JAVA_HOME, builds, health, `db.expect`, `services[].requiredEnv`
  (set per lane; `NAME=value` pins it), dependency sources and lane worktrees (`-Fix` remakes one); its FAIL stops `deploy`.
- Logs move to `.prev` past `logMaxMB` (100; also per service).
- Companion services (model runner, MCP server): one each, `{port:<svc>}` in `env`, `dependsOn` top-down (`use -Services
  <top>` brings the chain); jobs reaching shared systems off (`:9`); no session-opening `health`. `aiStack`: testing.md
  "Proof".
- Example (`kit.local.json`):
```json
{ "localEnv": {
  "envs": { "shop": {
   "description": "API + web of the shop",
   "services": [
    { "name": "db", "external": true, "port": 5432 },
    { "name": "api", "repo": "backend", "dir": "api", "port": 8080, "health": "http://127.0.0.1:{port}/health",
     "dependsOn": ["db"], "build": "mvn -q package -DskipTests", "artifact": "target/api-*.jar", "debugPort": 5005,
     "start": "java -agentlib:jdwp=transport=dt_socket,server=y,suspend=n,address={debugPort} -jar \"{artifact}\" --server.port={port}" },
    { "name": "web", "repo": "frontend", "port": 4200, "dependsOn": ["api"], "build": "npx ng build", "static": "dist/app",
     "prepare": "npx ng config cli.cache.enabled true && npx ng config cli.cache.path \"{cache}\"" }
   ],
   "smoke": [ { "name": "api health", "service": "api", "url": "http://127.0.0.1:8080/health" } ],
   "db": { "engine": "mysql", "user": "root", "schemas": ["shop"], "schemasQuery": "<SELECT listing more env schemas>",
    "migrateSql": "<migration tool dry-run SQL command (service folder)>" },
   "seed": "<kit>/.state/localenv/shop.seed.json"
  } } } }
```

## Speed and disk
- `static`: the folder `build` writes; the kit's static server serves its staged copy (unknown routes get index.html).
  `routes` (first `match` regex wins): `rewrite` serves another path (`$1` captures), `cmd` its stdout (captures: path
  characters only; a failure is a 404; `type`, `cacheSeconds`).
- `prepare`: a command after each sync, its edits committed on the lane branch (`{cache}`: a build cache outside the repo).
- `unpack`: a command unpacking `{artifact}` into `{out}` (failed: plain artifact staged, `unpack-fallback`).
- `keepReleases` (2) per service, plus the running ones.
- `stageLinks` (true): the artifact moves out of the build (copied if another service stages it); unpacked and static
  files: one per content hash in `_lib`, hard-linked, never written in place.
- `reuseBuilds` (false): re-stage its own copy of the same inputs and config, no build (unchanged: no restart); only builds
  reading nothing outside the worktree (a local SNAPSHOT goes stale).
- `services[].inputs`: repo paths keying the build; unset: Maven `dir`'s top folder, in-repo deps, root files; else all.
- `aotTrain` (`{aotFile}`): one gated background run per artifact once up; then `{aot}` in `start` becomes `aotUse`
  (`-XX:AOTCache="{aotFile}"`).
- `classpathFile` (off): thin jar plus a per-release classpath argfile; `start`: `@"{javaArgs}" <main>`.
- `{reactor}` in `build` is `-f <aggregator> -pl <module> -am` over `reactor` (module folder globs; only modules whose
  parent is in the module's parent chain; others come from the local repository, and doctor lists them). Without it (or
  `-pl`), needed modules a layer changes or a stale jar holds join its reactor (Gradle `--include-build`), never installed.
- Editing kit.local.json, envy.py, `lib/`, `_kit` or `adapters/` restarts the loop between trains.
- `readyPattern`: a ready line checks health at once (else every 5 s; fail lines 1 s).
- `logClasses` `{ expected, startup, connection, 5xx, dependency }`: regexes replacing the generic log classes (supervise
  ERROR SPIKE; `dependency` drives the start retry).
- `expectedErrors` (`localEnv.` or `envs.<env>.`; lanes use their env's): line regexes never flagged (a job calling an
  unreachable system). `defaultService`: what `logs` shows without `-Service`.
- `mvnd` on PATH replaces mvn / mvnw in gated builds. `repos[].javaIncremental` (off; `services[]`: one service): lane and
  check builds compile changed sources and dependants; clean full: `check -Force` or a person's `refresh`.

## Cleanup
- `cleanup [-Quick] [-DryRun]` (owner or coordinator) removes env worktrees (keeps uncommitted ones), logs, run files and
  `cleanup.dataRoots` children no env uses. `-Quick` adds old releases and `cleanup.quick` `[ { name, paths, olderThanDays,
  cmd } ]`, never what runs.
