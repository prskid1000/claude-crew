---
name: envy
description: "Load when: you reproduce, debug or test a change on the local env (dev flow steps 2 and 5), or start, stop, refresh or inspect one (kit.local.json localEnv). Not when: no localEnv -> crafty automated tests only; deployed work on a test env -> pokey; phone lanes -> phoney."
---

**Load when** (all hold): `kit.local.json` has `localEnv.envs`, and you reproduce or test a change locally (crafty steps 2,
5) or you are the coordinator running or repairing an env.
**Not when:** no `localEnv` (`crafty`, automated tests only); a deployed test env (`pokey`); booting phones (`phoney`).
**Hands off to:** `crafty` step 6 after every goal passed; `pokey` tools for checks; `phoney` for a phone with the
local-env APK; `datay` for DB marks, restores, seed.
**Files** (read or run each only at its step):

| File | Read / run at |
|---|---|
| `envy.py`, `lib/*.py` | steps 1-6; owner verbs: Rules |
| `references/reference.md` | steps 2-4 (a NOTICE, wait or lane you do not follow); Rules (editing `localEnv`, owner verbs) |
| `references/db.md` | Local testing step 2 ("Test data"); Rules (DB drift, migration layers, `mark` / `restore` / `seed` / `tenant` / `dbtemp`) |
| `lib/db_engines.py`, `lib/db_presets.py`, `lib/tenant_*.py`, `adapters/db_*.py` | Rules: DB engines, marks, restore, tenants (db.md) |
| `lib/shared_builds.py`, `lib/lane_standard.py`, `lib/mysql_base_move.py` | step 2: shared builds, lanes; `doctor`; base env move (reference.md) |
| `adapters/*.local.py` | org-only: `adapters.register('envy-verb', <verb>, {ops, run})` adds a verb; db-engine / tenant-model / migration alike |

## Model
- An env is ONE shared running instance of its services (`localEnv.envs.<env>`). Release N = the target commit plus agent
  branches merged as **layers**.
- **Train:** the deploys queued when it starts make one merge, one gated build, one switch-over; a conflict refuses that
  branch, a failed build bisects to the culprit. **Lease** (`use`) keeps your services up. **Lanes:** side-by-side copies
  `<env>-<bird>` (API target `<target>-<bird>`); `deploy` and `use` pick yours (reference.md).
- Secrets live only in `<kit>/.state/localenv/<env>.env`. Dependencies are linked from one install per target, never
  installed here.

## Steps
```bash
L=<kit>/kitlib/envy/envy.py
python -X utf8 $L envs; python -X utf8 $L status -Env <env>   # 1. which env serves your repo; what is live
python -X utf8 $L deploy -Env <env> -Agent <id> -Dir <worktree>   # 2. committed work only; LIVE r<n> | REFUSED | REJECTED | ROLLED BACK
#  no check -Step build before it; one deploy per loop round (fixes batched), never per edit;
#  while it builds ("still ..."): the checks that need no env (check -Step test, devtools.py precheck)
python -X utf8 $L wait -Env <env> -Id <request>   # after "still ..."
python -X utf8 $L wait -Env <env> -Until up -Services <svc,..>   # one call (not up: rerun), never a status loop
python -X utf8 $L use -Env <env> -Agent <id> -Services <svc,..> -Session <board token> -Note "<goals>"   # 3. lease, then test
python -X utf8 $L status -Env <env> -Agent <id>   # 4. "CHANGED since your lease": re-run those goals
python -X utf8 $L logs -Env <env> -Service <svc> [-Grep <re>] [-Since <min>]; python -X utf8 $L events -Env <env>
python -X utf8 $L promote -Env <env> -Agent <id> -Branch <branch> -Note "<goals passed>"   # 5. every goal passed
python -X utf8 $L release -Env <env> -Agent <id>   # 6. always, also on early stop
```
- Step 2: "[<env>-<bird>] lane k": test there. REFUSED: `crafty.py wt sync`, resolve, deploy again. REJECTED / ROLLED
  BACK: read the message and `logs`, fix, deploy again.
- Step 3: lease only the services you test (dependencies come along; whole env only with `-All`), right before the
  checks; exit 3 = no lease yet, call again. On "deploy of <svc> starting, pause": stop checks on it until "deploy done"
  (`wait -Until up`), then re-run them. Release right after your last check.

## Local testing (dev flow step 5; when `steps.dev.local` and `repos[].localTest` allow it)
1. Write the testing-goals doc (crafty templates.md): each goal with its check, Expected and proof. Deploy.
2. Data: `seed -Check -Env <env>` (drift: ENV-FIX). Verify by id; create only what is missing through the env's API
   (`pokey.py api -Target <local target>`), never SQL; prefix it with your agent id, note it in the goals doc;
   limits: db.md "Test data".
3. Check each goal with the tool its proof names: `pokey.py api -Save`, `lib/browser.py`, or `phoney` (`build -Local`,
   `acquire -Apk local`). Evidence: pokey "Evidence".
4. A failed goal, log error or 5xx: Debug locally, fix, commit, deploy, re-run ALL goals. After `steps.dev.localRounds`
   rounds: FAIL with the failing goals and evidence (`steps.dev.localStrong`: one stronger round first).
5. Every goal PASS and logs clean: `promote`, `release`, crafty step 6; "Local env <env> r<n>: goals passed" in the MR.

## Debug locally (every bug)
1. Reproduce BEFORE fixing: lease, load the data the bug needs, run the reported steps.
2. Evidence: `logs`, `events`, DB state through the org's read-only DB tool, network (`s.net['failed']`, `save_net`); a
   `debugPort` (`envs` prints it) takes a debugger.
3. Record the reproduction in the goals doc's "Reproduction"; after the fix it is the first check, then all goals.
4. Not reproducible locally: make it local ("Unblock yourself"). A remote-only dependency: say why, reproduce on the test
   env (never production), continue.

## Unblock yourself (a local check never ends NOT_TESTED, a local loop never BLOCKED for an env reason)
- Data: the env API. Config, flags: `<env>.env` or the app's settings API. AI path: lease its `aiStack` service. Phone-only:
  a lane with the local-env APK. Missing integration: wire it, stub it, or use the test env's. List added env lines and
  stubs in the lease note; remove them before release.
- **ENV-FIX** (any coordinator-only fix: owner verbs, shared DB repair, a lane limit): `bossy.py decide ask -Kind envfix
  -Run <run> -Agent <id> -Item <item> -Question "<the fix>"`, `decide wait -Id <id>`, continue. After `ask.envFixCycles`
  the item is held. An env-blamed waiver ask needs `-Diagnostic "<checked>; <ENV-FIX id>"`.
  Only org-rule out-of-scope channels stay OUT_OF_SCOPE.
- An ENV-FIX editing `<env>.env` applies after the holder releases: the fixer runs `restart -Services <svc>`, rechecks,
  then `decide answer`.

## Rules
- No dev servers by hand (guarded); never edit env worktrees, push `lane/*` or install there.
- A migration layer changes the shared local DB for every layer: say so.
- Local DB drift that breaks a deploy is an ENV-FIX: `seed`, `restore -Mark <n>`, or `sql -Fix -Query <one DML>`
  (coordinator, kitty, datay; a mark first). Never repair the shared DB by hand.
- Owner or coordinator only: `up -Services`, `unhold`, `restart -Services` (keeps leases), `down`, `drop`, `refresh`,
  `restore`, `teardown`, `tenant`, `cleanup`. `priority high -Run <run>` (on the owner's word, 72 h): the run goes first.
- Out of RAM: starts wait, then fail naming the biggest users. Report it; never kill other processes.
