---
name: local-env
description: "Load when: you reproduce, debug or test a change on the local env (dev flow steps 2 and 5), or start, stop, refresh or inspect one (kit.local.json localEnv). Not when: no localEnv -> crafty automated tests only; deployed work on a test env -> pokey; phone lanes -> phoney."
---

**Load when** (all hold): `kit.local.json` has `localEnv.envs`; you reproduce or test a change locally (crafty steps 2, 5),
or you are the coordinator running / repairing an env.
**Not when:** no `localEnv` -> `crafty` (automated tests only); a deployed test env -> `pokey`; booting phones -> `phoney`.
**Hands off to:** `crafty` step 6 (MRs + human testing doc) after every goal passed; `pokey` tools (`pokey.py api`,
`lib/browser.py`, `ui`) for checks; `phoney` for a phone with the local-env APK; `datay` for DB marks, restores, seed.
**Files** (read or run each only at its step):

| File | Read / run at |
|---|---|
| `<kit>/LESSONS.md` | step 0: `bossy.py learn -Read -Skill local-env` |
| `envy.py`, `lib/*.py` | Steps 1-6; owner verbs: Rules |
| `reference.md` | "Train and leases", "Lanes", "Config" (shape + example), "Speed and disk", "Cleanup": kitty / coordinator editing `localEnv`, owner verbs; a NOTICE, wait or lane you do not follow |
| `db.md` | "DB marks, restore, seed", "DB temp", "DB buffer pool", "Tenants": datay, coordinator `mark` / `restore` / `seed` / `tenant` / `dbtemp`, a migration layer, DB drift |
| `lib/db_engines.py` | kind db-engine: each engine's presets and verbs (sql, pos, binlogs); a missing verb refuses (db.md) |
| `lib/db_presets.py` | dot-sourced by `envy.py`: engine db hooks, marks, restore, cascade guard, dbtemp, pool (db.md) |
| `lib/tenant_models.py` | kind tenant-model (`tenants.model`, default none), the `tenant` verb (kind envy-verb) (db.md "Tenants") |
| `lib/tenant_schema.py` | schema tenant model: list, drop, import (db.md "Tenants") |
| `lib/shared_builds.py` | deploy step 2: stages a lane's or check's build of the same code (reference.md `shareBuild`, `shareCheckBuild`); lane pick (reference.md "Lanes"); thin artifacts (`classpathFile`); Java changed-files builds (`javaIncremental`); start room (RAM, CPU queue) |
| `lib/lane_standard.py` | doctor rows for the lane service standard: external, on C:, shared data path (reference.md "Lane service standard") |
| `lib/mysql_base_move.py` | owner / coordinator: moves a base env's MySQL (+ search data) off the OS service onto its own lane server; dry run default (reference.md "Lane service standard") |
| `adapters/*.local.py` | org-only: `adapters.register('envy-verb', <verb>, {ops, run})` adds an envy verb; db-engine / tenant-model / migration alike |
| `adapters/db_flashback.py` | run by `envy.py` `restore`, release slices, cascade guard (`doctor`), `tenant import` masking (db.md) |

## Model
- Env = ONE shared running instance of its services (`localEnv.envs.<env>`, any stack; service = a start command in a
  folder; ports unique across envs). Release N = target commit + agent branches merged as **layers** (branch
  `lane/<product>-<bird>`, never pushed; docs/reference/worktrees.md).
- **Train**: every deploy queued when it starts = one merge, one gated build, one switch-over; a conflict refuses that
  branch; a failed build bisects to the culprit. **Lease** (`use`): keeps your tested services up; idle past
  `leaseIdleMinutes`: released (reference.md "Train and leases", docs/reference/leases.md).
- Starts wait for RAM + CPU; idle services stop after the grace. **Lanes**: side-by-side copies `<env>-<bird>` (API target
  `<target>-<bird>`); `deploy` / `use` pick yours (reference.md "Lanes").
- **DB** (`db.engine` mysql / mariadb): marks, restore, seed baseline; never dumped whole (db.md).
- Secrets: only `<kit>/.state/localenv/<env>.env` (dotenv). Dependencies linked from one install per target, never
  installed here.

## Steps
```bash
L=<kit>/skills/envy/envy.py
python -X utf8 $L envs; python -X utf8 $L status -Env <env>                                       # 1. which env serves your repo; what is live
python -X utf8 $L deploy -Env <env> -Agent <id> -Dir <worktree>                      # 2. committed work only -> LIVE r<n> | REFUSED | ...
#    no check -Step build before it: the train builds once; one deploy per loop round (fixes batched), never per edit;
#    while it builds ("still ..."): the checks that need no env (check -Step test, devtools.py precheck), then wait
python -X utf8 $L wait -Env <env> -Id <request>                                      #    when it printed "still ..."
python -X utf8 $L wait -Env <env> -Until up -Services <svc,..>                       #    a service to come up: one call (270 s; not up: rerun), never a status loop
python -X utf8 $L use -Env <env> -Agent <id> -Services <svc,..> -Session <board token> -Note "<goals>"   # 3. lease, then test
python -X utf8 $L status -Env <env> -Agent <id>                                      # 4. "CHANGED since your lease" -> re-run those goals
python -X utf8 $L logs -Env <env> -Service <svc> [-Grep <re>] [-Since <min>]; python -X utf8 $L events -Env <env>   #    debug ("Debug locally")
python -X utf8 $L promote -Env <env> -Agent <id> -Branch <branch> -Note "<goals passed>"   # 5. every goal passed (pre-staging stamp)
python -X utf8 $L release -Env <env> -Agent <id>                                     # 6. always, also on early stop
```
0. `bossy.py learn -Read -Skill local-env`.
1-2. `deploy` prints LIVE r<n> | REFUSED | REJECTED | ROLLED BACK; "[<env>-<bird>] lane k": test there (target
   `<target>-<bird>`). REFUSED: `crafty.py wt sync`, resolve, deploy again. REJECTED / ROLLED BACK: message + `logs`, fix,
   deploy again.
3. Lease only the services you test (`-Services`, dependencies come along; none = refused; whole env only with `-All`),
   right before the checks; exit 3 = no lease yet, call again. NOTICE "deploy of <svc> starting, pause" (board inbox or
   `status -Agent`): stop checks there until "deploy done" (`wait -Until up -Services <svc>`), then re-run that service's
   checks. Release right after your last check.

## Local testing (dev flow step 5)
1. The testing-goals doc (`skills/crafty/templates.md`): every goal with its check, Expected and proof. Deploy (step 2).
2. Data: `seed -Check -Env <env>` (baseline fixtures; drift -> ENV-FIX: the coordinator runs `seed`); verify by id; create
   only what is missing through the env's API (`pokey.py api -Target <local target>`), never SQL; prefix with your agent
   id; note it in the goals doc.
3. Each goal with the tool its proof names: API -> `pokey.py api -Target <local target> -Save`; web -> `lib/browser.py`;
   app -> `phoney`: `build -Local [-AppDir <your app worktree>]`, `acquire -Agent <id> -Apk local` (log in against the
   local server), `pokey.py ui ...`, `release`. Evidence as in pokey "Evidence" (the AI doc links it).
4. A goal fails, a log error, or a 5xx: Debug locally, fix (crafty step 3), commit, deploy, re-run ALL goals. Max 3 rounds;
   then FAIL with failing goals and evidence (a stronger round follows, then the coordinator). Never BLOCKED for an env
   reason: "Unblock yourself".
5. Every goal PASS, logs clean: `promote`, `release`, crafty step 6. "Local env <env> r<n>: goals passed" in the MR and the
   report.

## Debug locally (every bug: QA run, [Bug] task, failedTesting task, user report, a failing local check)
1. Reproduce BEFORE fixing: lease, load the data the bug needs (baseline fixtures), run the reported steps (`pokey.py api` /
   headless browser / phone lane with the local-env APK).
2. Evidence: `envy.py logs -Env <env> -Service <svc>` (+ `events`); DB state via the org's read-only DB tool's local target
   (org rules); network calls (`lib/browser.py` `s.net['failed']`, `save_net`).
3. A `debugPort` (`envy.py envs` prints it): attach a debugger (JVM jdwp, node --inspect, debugpy, ...).
4. Record the reproduction (steps, request/response, log lines, screenshots) in the goals doc's "Reproduction".
5. Fix; the SAME reproduction is the first local check, then all goals.
6. Not reproducible locally (data, integration or config only on the test env): make it local ("Unblock yourself"); a
   remote-only dependency: say why in the goals doc, reproduce on the test env (pokey tools, never production), continue.

## Unblock yourself (we own the local env: a local check never ends NOT_TESTED, a local loop never BLOCKED for an env reason)
- Data: env API (baseline first, verify by id). Config / flags / env vars: `<kit>/.state/localenv/<env>.env` or the app's
  settings API. Services: `deploy`, `use`, `logs`, `events`. AI path: lease its `aiStack` service (`envs` lists it; chain
  comes along). Not deployed: `deploy` the branch. Phone-only: a lane with the local-env APK. Missing integration: wire it
  locally, a stub, or the test env's service. Env-file lines and stubs you add: in the lease note, removed before release.
- Coordinator-only (`up`, `restart`, `down`, `refresh`, `drop`, shared DB repair): ENV-FIX `bossy.py decide ask -Kind envfix
  -Run <run> -Agent <id> -Item <item> -Question "<the fix>"`, then WAIT (`decide wait -Id <id>`) and continue: an env fix
  request, not a verdict. Only org-rule out-of-scope channels stay OUT_OF_SCOPE.
- ENV-FIX editing `<env>.env` applies after a restart: once the holder releases, the fixer runs `envy restart -Services
  <svc>` (services reading that line), rechecks the failing step, then `decide answer`.

**Rules**
- No dev servers by hand (guard blocks them while `localEnv` is set); never edit env worktrees, push `lane/*` or install there.
- A migration layer changes the shared local DB for every layer: say so.
- Local DB drift (leftover table, missing user or grant) breaking a deploy: ENV-FIX to the coordinator (runs `seed`,
  `restore -Mark <n>` or, for lane DB rows, `sql -Fix -Query <one DML>` (coordinator, kitty, datay: loopback lane port
  only, a mark first)); never repair the shared DB by hand.
- Owner / coordinator only: `up` (named services only), `unhold`, `restart -Services` (keeps leases; `down` ends them),
  `down`, `drop`, `refresh`, `restore`, `teardown`, `tenant`, `cleanup`.
- `priority high | normal -Run <run>` (coordinator, on the owner's word; 72 h; no op: the list): the run's agents go first
  in the build gate and start queue, their train tells holders at once (a running check: `leaseMinutes`), a cold lane
  opens for them without the queue wait.
- Out of RAM: starts wait, then fail listing the biggest users; report it, never kill other processes.
- Learn: `bossy.py learn -Skill local-env -Kind <kind> -Text "<what + fix>"`.
