---
name: local-env
description: "Load when: you reproduce, debug or test a change on the local env (dev flow steps 2 and 5), or start, stop, refresh or inspect one (kit.local.json localEnv). Not when: no localEnv -> crafty automated tests only; deployed work on a test env -> pokey; phone lanes -> phoney."
---

**Load when** (all must hold): `kit.local.json` has `localEnv.envs`; you reproduce or test a change locally (crafty steps 2,
5), or you are the coordinator running / repairing an env.
**Not when:** no `localEnv` -> `crafty` (automated tests only); a deployed test env -> `pokey`; booting phones -> `phoney`.
**Hands off to:** `crafty` step 6 (MRs + human testing doc) after every goal passed; `pokey` tools (`pokey.py api`,
`lib/browser.py`, `ui`) for checks; `phoney` for a phone with the local-env APK; `datay` for DB marks, restores, seed.
**Files** (every file in this folder; read or run each only at its step):

| File | Read / run at |
|---|---|
| `<kit>/LESSONS.md` | step 0: `bossy.py learn -Read -Skill local-env` |
| `envy.py`, `lib/*.py` | Steps 1-6; owner verbs: Rules |
| `reference.md` | "Train and leases", "Lanes", "Config" (shape + example), "Speed and disk", "Cleanup": kitty / coordinator editing `localEnv` or running owner verbs; a NOTICE, wait or lane you do not follow |
| `db.md` | "DB marks, restore, seed", "DB temp", "DB buffer pool", "Tenants": datay, coordinator `mark` / `restore` / `seed` / `tenant` / `dbtemp`, a migration layer, DB drift |
| `lib/db_engines.py` | kind db-engine: each engine's presets and verbs (sql, pos, binlogs); a missing verb refuses (db.md) |
| `lib/db_presets.py` | dot-sourced by `envy.py`: db hooks from the engine, marks, restore, cascade guard, dbtemp, pool (db.md) |
| `lib/tenant_models.py` | kind tenant-model (`tenants.model`, default none) and the `tenant` verb (kind envy-verb) (db.md "Tenants") |
| `lib/tenant_schema.py` | the schema tenant model: list, drop, import (db.md "Tenants") |
| `lib/shared_builds.py` | deploy step 2: a lane's or a check's build of the same code staged, no build (reference.md `shareBuild`, `shareCheckBuild`); the lane pick (reference.md "Lanes"); thin artifacts (`classpathFile`); Java changed-files builds (`javaIncremental`); start room (RAM, CPU queue) |
| `lib/lane_standard.py` | doctor rows for the lane service standard: external, on C:, shared data path (reference.md "Lane service standard") |
| `lib/mysql_base_move.py` | owner / coordinator: moves a base env's MySQL (and its search data) off the OS service onto its own lane server; dry run default (reference.md "Lane service standard") |
| `adapters/*.local.py` | org-only adapters: `adapters.register('envy-verb', <verb>, {ops, run})` adds an envy verb; db-engine / tenant-model / migration the same way |
| `adapters/db_flashback.py` | run by `envy.py` `restore`, release slices, the cascade guard (`doctor`), `tenant import` masking (db.md) |

## Model
- Env = ONE shared running instance of its services (`localEnv.envs.<env>`: any stack; a service = a start command in a folder;
  ports unique across envs). Release N = target commit + agent branches merged as **layers** (branch `lane/<product>-<bird>`,
  never pushed; docs/reference/worktrees.md).
- **Train**: every deploy queued when it starts = one merge, one gated build, one switch-over; a conflict refuses that branch;
  a failed build bisects to the culprit (reference.md "Train and leases").
- **Lease** (`use`): keeps the services you test up while you use them (docs/reference/leases.md); unused past `leaseIdleMinutes`:
  released. A train changing a leased service tells you "deploy of <svc> starting, pause", then "deploy done, re-run your checks".
- Starts wait for RAM + CPU; idle services stop after the grace. **Lanes**: side-by-side copies `<env>-<bird>` (API target
  `<target>-<bird>`); `deploy` / `use` pick yours (reference.md "Lanes").
- **DB** (`db.engine` mysql / mariadb): marks, restore, seed baseline; nothing is ever dumped whole (db.md).
- Secrets: `<kit>/.state/localenv/<env>.env` (dotenv) only. Dependencies are linked from one install per target, never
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
1-2. `deploy` prints LIVE r<n> | REFUSED | REJECTED | ROLLED BACK; "[<env>-<bird>] lane k": test there (target `<target>-<bird>`).
   REFUSED: `crafty.py wt sync`, resolve, deploy again. REJECTED / ROLLED BACK: read the message + `logs`, fix, deploy again.
3. Lease only the services you test (`-Services`, their dependencies come along; no `-Services` = refused, the whole env only
   with `-All`), right before the checks; it lives while you use it (docs/reference/leases.md); exit 3 = no lease
   yet, call again. A NOTICE "deploy of <svc> starting, pause" (board inbox or `status -Agent`): stop checks there until
   "deploy done" (`wait -Until up -Services <svc>`), then re-run the checks of that service. Release right after your last check.
   Test data: prefix with your agent id.

## Local testing (dev flow step 5)
1. The testing-goals doc (`skills/crafty/templates.md`) lists every goal with its check, Expected and proof.
   Deploy your branch (step 2).
2. Data: `seed -Check -Env <env>` (the baseline fixtures; drift -> ENV-FIX: the coordinator runs `seed`); verify by id before
   creating anything; create only what is missing through the env's API (`pokey.py api -Target <local
   target>`), never SQL; prefix it with your agent id; note what you created in the goals doc.
3. Run each goal with the tool its proof names: API -> `pokey.py api -Target <local target> -Save`; web -> `lib/browser.py`
   (headless); app -> a phone with the local-env APK through the `phoney` skill: `build -Local [-AppDir <your app worktree>]`,
   then `acquire -Agent <id> -Apk local` (installs it, reverses `app.localReverse` ports to this machine; log in against the
   local server), `pokey.py ui ...`, `release` when done. Save evidence as in pokey "Evidence" (the AI doc links it).
4. A goal fails, a log shows an error, or a request returns 5xx: Debug locally, fix (crafty step 3), commit, deploy again,
   re-run ALL goals (a fix can break an earlier one). Max 3 rounds; then report FAIL with the failing goals and evidence (a
   stronger round follows, then the coordinator). Never BLOCKED for an env reason: "Unblock yourself".
5. Every goal PASS and the logs clean: `promote`, `release`, then crafty step 6. Put "Local env <env> r<n>: goals passed" in
   the MR and the report.

## Debug locally (every bug: QA run, [Bug] task, failedTesting task, user report, a failing local check)
1. Reproduce BEFORE fixing: lease the services, load the data the bug needs (baseline fixtures), run the reported steps with
   `pokey.py api` / headless browser / a phone lane with the local-env APK.
2. Read the evidence: `envy.py logs -Env <env> -Service <svc>` (+ `events`), DB state through the org's read-only DB tool's
   local target (org rules), the network calls (`lib/browser.py` `s.net['failed']`, `save_net`).
3. Attach a debugger when the service has a `debugPort` (`envy.py envs` prints it): JVM jdwp, node --inspect, debugpy, ...
4. Record the reproduction (steps, request/response, log lines, screenshots) in the testing-goals doc under "Reproduction".
5. Fix, then re-run the SAME reproduction as the first local check; then all goals.
6. Cannot reproduce locally (data, integration or config only on the test env): first make it local ("Unblock yourself"); a
   remote-only dependency: say why in the goals doc, then reproduce on the test env (pokey tools, never production) and continue.

## Unblock yourself (we own the local env: a local check never ends NOT_TESTED, a local loop never BLOCKED for an env reason)
- Data: the env API (baseline first, verify by id); config / flags / env vars: `<kit>/.state/localenv/<env>.env` or the app's
  settings API; services: `deploy`, `use`, `logs`, `events`; an AI path: lease its `aiStack` service (`envs` lists it; its
  chain comes along); not deployed: `deploy` the branch; phone-only: a lane with the
  local-env APK; a missing integration: wire it locally or point it at a stub or the test env's service; env-file lines and stubs
  you add go in the lease note and are removed before you release.
- Coordinator-only (`up`, `restart`, `down`, `refresh`, `drop`, shared DB repair): ENV-FIX `bossy.py decide ask -Kind envfix
  -Run <run> -Agent <id> -Item <item> -Question "<the fix>"`, then WAIT (`decide wait -Id <id>`) and continue: an env fix
  request, not a verdict. Only org-rule out-of-scope channels stay OUT_OF_SCOPE.
- An ENV-FIX that edits `<env>.env` takes effect only after a restart: once the holder releases, the fixer runs `envy restart
  -Services <svc>` (the services reading that line), then rechecks the failing step before `decide answer`.

**Rules**
- No dev servers by hand (the guard blocks them while `localEnv` is set); never edit env worktrees, push `lane/*` or install
  there.
- A migration layer changes the shared local DB for every layer: say so.
- Local DB drift (a leftover table, a missing user or grant) breaking a deploy: ENV-FIX to the coordinator ("Unblock
  yourself"; it runs `seed`, `restore -Mark <n>` or, for rows on a lane DB, `sql -Fix -Query <one DML>` (coordinator, kitty,
  datay: loopback lane port only, a mark first)), never repair the shared DB by hand.
- `up` (only named services), `unhold`, `restart -Services` (keeps leases; `down` ends them), `down`, `drop`, `refresh`,
  `restore`, `teardown`, `tenant`, `cleanup`: owner / coordinator only.
- `priority high | normal -Run <run>` (coordinator, on the owner's word; 72 h; no op: the list): the run's agents go first in the
  build gate and the start queue, their train tells holders at once (a running check: `leaseMinutes`), a cold lane opens for
  them without the queue wait.
- Out of RAM: starts wait, then fail with the biggest users listed; report it, never kill other processes.
- Learn: `bossy.py learn -Skill local-env -Kind <kind> -Text "<what + fix>"`.
