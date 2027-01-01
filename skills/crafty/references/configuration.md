# Configuration
Sections: L6-76 Configuration · L78-85 Dependency stores · L87-100 Rule examples

Every config key; lint CONFIG-UNDOC, `kitbag.py settings explain` and the scaffold read this table.

## Configuration
`skills/crafty/kit.local.json`, every key optional; each `kit.example.json` key has a row here (lint CONFIG-UNDOC). One row
per group; its keys (default, type, description) and full text: `settings-keys.md` "## <group>" (generated, lint SET-KEYS).
| Key | Example / default | Meaning |
|---|---|---|
| `gitHost`, `gitHostType`, `githubHost`, `gitHostGroup` | gitlab.com | the git host and its group |
| `reposRoot`, `worktreeRoots`, `repoAliases`, `protectedBranches` | /path/to/src | where checkouts and worktrees live; repo short names; protected branches |
| `commitStyle`, `mrTitleFormat`, `commitFormat`, `commit.ignore`, `commit.env`, `commit.precommitStrict`, `locale.testCommentPattern`, `locale.proseTerms` |  | commit and MR title rules, commit env vars and pre-commit strictness, locale words |
| `devices` | {"type": "none"} | phone and emulator lanes |
| `buildy` |  | how /buildy groups items and when coding routes to it |
| `trackerRepos`, `trackerLists`, `productTargets` | ["backend", "frontend", "mobile-app"] | repos and lists searched for a task's MRs; env per path |
| `holdMerge` | [] | repos whose MRs a person merges |
| `formats` | {"retro": {"blocks": [{"id": "lint", "off": true}]}, "destinations": {"wiki": ["<cmd>", "{{file}}", "{{id}}"]}} | document kinds and their destinations |
| `docs` | {"presets": {"compact": 15, "detailed": 50, "full": 85}, "weights": {"items": 6, "areas": 15, "repos": 15, "files": 1, "migrations": 25, "risks": 20, "decisions": 5}} | the document detail dial and code, diagram and shape choices |
| `steps` |  | step switches and their layers (steps.registry.json) |
| `workModes` | {} | user layer, written only by `kitbag.py settings mode` (list, show, diff, use, save, delete, interview): active, previous (undo: `use previous`), roles (SETUP.md "Interview"), saved.&lt;name&gt; {doc, set}; built-ins: FEATURES.md "Modes"; deploy.* and class b keys need `--gates`, org-locked keys refuse; a run pins its step values at launch, `use` re-pins live runs; interview: SETUP.md "Interview" |
| `repos` | [{"name": "backend", "aliases": ["api"], "checkout":… | per repo: pool, role, checks, local test, commits, lint and builds; `env`: variables its gated builds and tests get |
| `driveParent` | &lt;Drive folder or shared-drive id (gdocs)&gt; | Drive folder for testing docs and reports (gdocs) |
| `supervise` | {"ramActPct": 90, "minDiskFreeGB": 30} | the dashboard server's sweep: RAM, disk, stuck agents |
| `idle` |  | when an unheld lease is released |
| `cleanup` | {"maxBrowserProfiles": 4} | what cleanup keeps: browser profiles, worktrees, idle daemons |
| `kitBranch`, `kitMirrors`, `models` |  | kit branch (origin/HEAD); kitMirrors: more remotes of the kit clone that follow origin/main (unset: every remote, []: none; the land train and the server's sweep push them fast-forward, health and supervise flag a drift: KIT MIRROR; never a force push); &lt;phase&gt;: tier fast / balanced / strong / inherit, or a model id; tiers.&lt;tool&gt;: tier -&gt; model (unset: next stronger); mode cloud / local / mixed (runOn per run unit, only with production-shape evidence on 10+ tasks); local, bench.*, override {model, until}: `kitbag.py settings explain models.<key>` |
| `localOnly`, `orgTerms`, `org` | ["skills/&lt;org-only-skill&gt;", "&lt;another org-only path&gt;"] | org-only paths out of git; words pre-push blocks; org.repo: SETUP.md 'Org layer' |
| `localFiles` | {"skills/pokey/targets.local.json": {"_readme": "One entry per TEST… | example (setup -WriteLocal) |
| `localEnv` |  | local envs the dev flow tests on; `defaults` / `envs.&lt;env&gt;.extends` share one shape (envy reference.md); baseMove {targets, donorPort, verifyPort, bin, service, adminSchema, registryTable, poolTable}: lib/mysql_base_move.py; keepFreeGB: fixed free-RAM floor for service starts (unset: gate.keepFreeGB, else learned) |
| `runtimes` |  | runtimes agents lease (container engine, WSL distro, VM): &lt;name&gt;: isUp, up, down, match, needsOwnerClick (true or the step's text: the start waits on a person (UAC), runtimeProbe.ownerWaitMinutes; hold msg to the coordinator), needsOwnerClickIf (probe: exit 0 + output = a person is needed; unset = always); unleased: supervise stops it after idle.graceMinutes (kit-tuned, off the dashboard: `kitbag.py settings explain <key>`) |
| `media` | {"vidy": {"docTarget": "report", "attach": "item"}} | evidence videos to a text index (vidy media.md) |
| `writes` |  | disk-write tracer and per-drive write budgets |
| `findings` |  | fields every module-audit finding fills |
| `gpu` |  | one GPU kind at a time; free-memory floors |
| `steps.policy.gates` |  | the check each promote / merge / finish gate runs |
| `process` |  | human docs, bug-fix rule and the QA result rule |
| `mr` |  | MR body footer, required lines and comment ids |
| `protectedBranchesBase`, `protectedBranchesMode`, `linkDefaults`, `stack.presets` |  | protected branches (main/master/develop/release/*): never swept, force-pushed or pushed to (MR only), a deploy-MR source; dep folders wt lease / new link; stack.presets: null = all presets, a list = only those stack or adapter names (presets = all built-ins), [] or false = none; core always runs |
| `api`, `auth` |  | API logins and token fields |
| `secrets` |  | where secrets come from |
| `testing` |  | test plan depth and strategy |
| `masking`, `migrations` |  | masking.rules {table.column glob: kind}, logins, names {first, last, streets}; migrations.tool (none), lbcheck.*, historyTables (envy db.md) |
| `configVersion` | 5 | below 5: migrate adds old defaults |
| `gitHostApi` | {"commands": {}} | git host verb commands and more MR CLIs |
| `ci` | {"type": "host"} | the CI system and its commands |
| `naming` | {"products": {}} | product and area codes, tags, titles, branch names |
| `tracker` | {"type": "none", "repo": "&lt;owner/name, for github issues&gt;", "list":… | the tracker adapter, statuses and caps |
| `reports` | {"type": "markdown"} | where reports and evidence are published |
| `qa` | {"seatGB": {"web": 1.5, "api": 0.4, "app": 0.4}, "matrix":… | QA lanes, targets, matrix and seats |
| `deploy` | {"trigger": "owner", "minIntervalHours": {"default": 4, "&lt;target&gt;":… | who starts deploys and how they run |
| `notes` | {"cap": {"start": 1500}} | note tokens per role at start |
| `net` |  | CLI call timeouts, retries and the outbox |
| `testTraffic` | {"mark": true, "header": "X-Kit-Test", "userAgent": "kit-test"} | how kit requests mark themselves as test traffic |
| `tests` | {"maven": {"testFor": ["{name}Test", "{name}IT"]}} | per stack: test names, e2e, CI-only and container tests, test policy |
| `browsers` | {"chromePolicies": {}} | browser policies setup writes |
| `decide` | {"neverAuto": []} | words a question never gets a standing rule for |
| `guard` | {"layout": "warn", "writeRoots": []} | guard patterns, base-tool classes, write layout |
| `memory` | {"keepDefault": false} | Claude Code auto memory on / off |
| `kitAudit` |  | when SessionStart nudges a kitty audit |
| `launch` | {"pullWhileLive": false} | whether the live clone pulls while runs are live |
| `lint` | {"refLegacy": true} | lint switches |
| `build` | {"mavenOffline": false} | build switches |
| `kitTests` | {"slotRoot": ""} | kit test slots |
| `reverse` | {"toolsDir": ""} | reversy tool folder and pins |
| `gate` | {} | RAM the build gate keeps free; heaps; a cache flush the server's sweep runs at most every 30 min |
| `storage` | {"watch": [], "sampleSec": 60, "keepDays": 30, "watchFreeGB": 50,… | disk watch, rescue and scans |
| `setup` | {"presets": {...}} | bossy.py setup presets, checks and owner-only keys |
| `pool` | {"size": 10} | worktree pool size, warm slots and sync |
| `params` | {"learning": "on", "shadowDays": 14} | tunables: learning on / off and the shadow days |
| `budget` | {"window": 200000, "agentCap": {"_readme": "kit handoff budget per… | agent token budgets, run caps and prices |
| `tools` | {"roles": {}, "mainOnly": []} | tool and MCP grants per role |
Env vars: `CLAUDE_RUNTIME`, `CLAUDE_WT_ROOT`, `CLAUDE_AGENT`, `CLAUDE_GATE_KEEP_FREE_GB`, `KIT_TRACKER_TYPE`,
`KIT_TRACKER_DRYRUN`, `KIT_REPORT_TYPE`, `KIT_NET_TIMEOUT_SEC` / `KIT_NET_TRIES` / `KIT_NO_OUTBOX`, `CHROME_PATH`; adapters name
theirs (file header). A repo whose stack is detected wrongly: `.claude-stack.json` next to its build file (`{ "commands": {
"test": "make test T={tests}" } }`).

## Dependency stores
One install per target, `<worktree root>/_deps-<repo>-<target>[-<product>]` (`/` as `-`), named in
`repos[].linkFromByTarget.<target>` (a path or list; older `linkFrom`); worktrees link, never copy or install. A worktree
and an env lane (after its layers) link the store whose root lockfile (else `package.json` deps) matches theirs first: the
named ones, then any `_deps-*` beside them; none exactly: the one sharing most lockfile lines, with a warning. Make:
`git worktree add --detach <store> origin/<target>` + a frozen-lockfile install + the entry. Delete only an orphan (no
entry, no link: `bossy.py storage -Folders`); rename (no run live): `git worktree move` + the entry. Maven, Gradle, .NET:
the tool's user cache.

## Rule examples (a new repo's conventions, bossy E14)
Copy the block into the org layer's `rules/<name>.md` (personal: `rules/<name>.local.md`) and adapt it; a `paths:` rule
loads only when a matching file is opened.
```markdown
---
paths: ["**/liquibase/**", "**/db/migration/**", "**/Migrations/**", "**/migrations/**", "**/alembic/versions/**", "**/prisma/migrations/**"]
---
# Database migrations
- Only the id/timestamp range your brief assigns; never edit a merged migration; a rollback / down for every change the tool supports.
- Liquibase: the repo's file naming and include layout; append-only master conflicts: `python <kit>/kitlib/crafty/devtools.py keepboth <file>`;
  `crafty.py check -Step migrations` = ISSUES 0 before every push.
- Flyway `V<range>__desc.sql` · Alembic: re-point `down_revision` after a rebase (one head) · EF Core / Prisma / Django: regenerate
  on top of the latest after a rebase, never a merge migration.
```
