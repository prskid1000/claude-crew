# Local env reference (envy SKILL.md "Model" detail)
Sections: L7-21 Train and leases · L23-36 Lanes · L38-43 Lane service standard · L45-48 Names · L50-70 Config ·
  L72-81 Speed and disk · L83-85 Cleanup

Readers: kitty, the coordinator (`localEnv`, owner verbs), any agent puzzled by a NOTICE, wait or lane.

## Train and leases
- A train also takes deploys queued during its lease wait. It waits `leaseMinutes` (30; `maxLeaseMinutes` 120 while a
  check runs) for leases on its services, sends holders "deploy of <svc> starting, pause" (inbox, `status -Agent`
  NOTICE), deploys, then "deploy done, re-run your checks". Leases stay.
- A train worker gone or quiet for `trainStallMinutes` (45) is killed; its requests requeue (supervise ACT TRAIN STALLED).
- A layer leaves when merged, gone from origin, its agent released (`bossy.py release`, `-Force` if checks fail) or past
  the grace with no live holder; never a paused or handed-off agent's. An env with no lease or hold drops at the next lease.
- A lease keeps services up while its holder uses them (a gated check or a browser session counts); unused for
  `leaseIdleMinutes`: released. Only an `-Owner` lease ends at a set time.
- Only leases and holds start or crash-restart services. Unheld: stop after the idle grace, at once under memory pressure.
  A dependency of a waiting, starting or switched service is never idle; an out-of-memory log line restarts its service.
- Starts wait for RAM (`roomWaitMinutes` 30, floor learned or `keepFreeGB`) and CPU over `cpuMaxPct` 90 (`cpuWaitMinutes`
  2); starts under `cpuSmallStartSec` (30) skip the CPU wait, bigger ones share one queue, shortest first.
- A start brings up a down `dependsOn` and waits for its health; a dependency connection failure retries once. Restart
  backoff (3 / 30 min) counts real starts only.

## Lanes
- `envs.<env>.lanes` `{ max, portStep 100 }`: env copies with their own state, controller, train and folders. Lane k adds
  (k-1) x portStep to every port; `{lane}`, `{port:<svc>}` and `:<old port>` follow in every string. `envs.<lane id>`
  overrides one lane, lane 1 too; env files `<env>.env`, `<env><k>.env`.
- `-Env <env>`: the agent's lane, else the named lane, else for deploy the least busy warm lane. A cold lane opens when the
  warm queue wait reaches `localEnv.lanes.openAfterMinutes` (learned) and RAM holds its services; `-Env <lane id>` /
  `-Lane <k>` pins one. An extra lane stops unheld past `idle.graceMinutes`; `status` prints `lanes open N of M (why)`.
- API: `pokey.py api -Target <target>-<bird>`; seed files use `{bird}`. `envy.py sql`: `SHOW COLUMNS FROM <table>` first,
  no guessed columns.
- `services[].init` `{ cmd, creates, timeoutSec, donor }` runs while `creates` is missing; `donor` must be a clean baseline
  (db.md). A lane's own DB down pauses marks, db checks and the pool; a train starts it for DB steps.
- Build sharing: `sharedFiles` (read-only, one hard-linked copy); `shareBuild: true` (no per-lane value: stage another
  lane's copy); `shareCheckBuild` (default on for Maven `package` without `prepare` / build `env`: stage the `crafty.py check
  -Step build` jar of the same tree and flags; never Spring Boot).

## Lane service standard
`doctor` checks it (`lib/lane_standard.py`, WARN; `localEnv.laneStandard: "FAIL"` blocks `deploy`):
- One per lane and product, never shared; data folder, log folder and port carry the lane id.
- envy starts it at a lease and stops it idle; never `external`, never an OS service.
- Data and logs under `.state/localenv/lanes/<service>-<product>-<bird>`, never the system drive; low-write settings.
- Move a base env: `kitlib/envy/lib/mysql_base_move.py` (`-Apply`, `-Rename [-Ids nn]`, `-Config`; `localEnv.baseMove`).

## Names
- `localEnv.laneIds`: unset gives `<env>`, `<env>2` ..; `bird` gives `<product>-<bird>`, `nn` gives `lane-<10 x env index +
  k>`; used in `-Env`, state and logs.
- Layer branch `lane/<product>-<bird>[-<target>]` (`nn`: `lane/<nn>[-<target>]`), never pushed.

## Config
- Envs inherit `localEnv.defaults`, then `envs.<env>.extends`; named lists (`services`, `smoke`) merge by `name`.
- `services[].target`: another branch; it gets its own lane worktree, keyed `<repo>@<target>`.
- `envy.py doctor` checks hooks, env file, ports, JAVA_HOME, builds, health, `db.expect`, `requiredEnv`, dependency
  sources and lane worktrees (`-Fix` remakes one); its FAIL stops `deploy`. Logs roll to `.prev` past `logMaxMB` (100).
- Companion services (model runner, MCP server): `{port:<svc>}` in `env`, `dependsOn` top-down; jobs reaching shared
  systems off (`:9`). `aiStack`: testing.md "Proof".
- Example (`kit.local.json`):
```json
{ "localEnv": { "envs": { "shop": {
  "services": [
    { "name": "db", "external": true, "port": 5432 },
    { "name": "api", "repo": "backend", "dir": "api", "port": 8080, "health": "http://127.0.0.1:{port}/health",
      "dependsOn": ["db"], "build": "mvn -q package -DskipTests", "artifact": "target/api-*.jar",
      "start": "java -jar \"{artifact}\" --server.port={port}" },
    { "name": "web", "repo": "frontend", "port": 4200, "dependsOn": ["api"], "build": "npx ng build", "static": "dist/app" }
  ],
  "smoke": [ { "name": "api health", "service": "api", "url": "http://127.0.0.1:8080/health" } ],
  "db": { "engine": "mysql", "user": "root", "schemas": ["shop"] },
  "seed": "<kit>/.state/localenv/shop.seed.json" } } } }
```

## Speed and disk
Per service unless marked; defaults in brackets.
- `static`: the build's output folder, served from a staged copy; `routes` (first `match` wins): `rewrite` or `cmd`.
- `prepare`: a command after each sync (`{cache}`: a build cache outside the repo); `unpack`: `{artifact}` into `{out}`.
- `keepReleases` (2); `stageLinks` (true): unpacked and static files hard-linked per content hash, never written in place.
- `reuseBuilds` (false): same inputs and config re-stage, no build; `inputs`: the repo paths keying it.
- `aotTrain` / `aotUse`, `classpathFile` (off), `{reactor}` (`-f <aggregator> -pl <module> -am`; changed modules join,
  never installed); `mvnd` on PATH replaces mvn; `repos[].javaIncremental` (off).
- `readyPattern`, `logClasses`, `expectedErrors` (never-flagged lines), `defaultService` (`logs` without `-Service`).
- Editing kit.local.json, envy.py, `lib/`, `_kit` or `adapters/` restarts the loop between trains.

## Cleanup
- `cleanup [-Quick] [-DryRun]` (owner or coordinator): env worktrees (keeps uncommitted), logs, run files, unused
  `cleanup.dataRoots` children; `-Quick` adds old releases and `cleanup.quick` rows, never what runs.
