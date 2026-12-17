# Deploy batch (bossy E5)
A person says `deploy <env>`. `deploy.trigger: ask` only: supervise DEPLOY ASK -> ask ONCE per env.
- The env's newest deploy word a no or a wait (`decide record -Gate deploy -Item <env> -Answer "no ..." | "wait: retry HH:mm"`):
  one muted held / waiting line, no ask, until a later yes or an MR the no did not cover (an env-wide no, "all / never /
  keep ... held", or kit.local.json `deploy.hold: [<env>]` covers new MRs too).
- A wait past its time, or a yes after it: DEPLOY RETRY. A no / wait `until run <run> done` / `until tasks <ids> merged` (or
  `until all of <run name> is merged`): muted until it holds, then one DEPLOY ASK.
- A yes: DEPLOY GO, once (a `used` event ends it). A pin (`-Commit` / `-Mrs`, or a commit / MR ref in the answer) covers only
  those: `decide check`, `deploy merge | run | schedule` refuse the rest; a commit pin every other repo too.
- Inside `deploy.minIntervalHours`, per repo and env (`minIntervalScope: env` = per env): say when. A `deploy.triggers` auto
  target has no interval: it deploys on every merge (owner 2026-12-11).
- The coordinator records the yes (`bossy.py decide record -Gate deploy -Item <env> -Source chat|askuser`) and spawns `opsy`
  with its id (router R7), which runs these steps at once, end to end, no question back:

1. `bossy.py deploy plan -Env <env> [-Decision <word>]`: every session's merged-not-deployed MRs for that env; `riding`
   (text: `RIDING` lines): every MR between the deploy branch and the pin (first-parent log), tracked or UNTRACKED: report the untracked.
2. Deploy per the org's deploy rules. A deploy branch changes only through a deploy MR:
   - `deploy merge -Repo <checkout> -To <env> -Mr -Mrs <refs> -Decision <id>` pushes `<deploy.branchPrefix, deploy/><env>`
     (one per env, reused; a repo with two rows in one env, e.g. two UIs: `-To <row branch>`, pushes
     `<prefix><env>-<branch>`; no date or counter in a ref; tags `deploys[].tag` `{n}` = the head's sha7), opens the MR
     (`deploy.mergeMethod`, merge: squash off; body: MRs, tasks, decision id), merges on green.
   - A call waits `-WaitMinutes` (8); a re-run resumes the open deploy MR. UNRESOLVED conflicts: a devy (or a person) resolves
     and commits in the printed worktree (no push), then the same command resumes (pushes, opens, merges).
   - `-Commit <sha>` deploys one commit of the source branch (never a hand-pushed pin branch). Never a push to the deploy
     branch (`-Push` there refused, the guard denies it) or a release-job trigger.
   - One fix onto a deploy branch (a critical env): `deploy pick -Repo <checkout> -To <env> -Mrs <main-line
     MR refs> -Decision <id> -Agent <you>` cherry-picks each merged MR's squash / merge commits onto the env's branch (no
     worktree), pushes `<prefix><env>-pick-<iids>`, opens the MR into the deploy branch and merges it on green like `deploy
     merge -Mrs <pick MR>` (each commit an equal patch of the source line; a conflict: REFUSED, fix through a main-line MR).
     A re-run resumes the open pick MR. Record and `deploy intest` with the main-line refs.
   - A service restart by hand only through `deploy restart -Env <target>` (busy check re-run on the host right before it;
     NOT RUN: host busy -> `decide ask`), never a bare service restart. ssh rows: `ssh.manager` systemd | docker | pm2 | custom
     restartCmd, `ssh.sudo`, `ssh.key` (else `deploy.ssh.key`: a personal path, kit.personal.local.json); awsStack:
     `ecsService` (`ecsCluster`): a new ECS deployment; laneApk: the app stopped on phones free or leased by -Agent, never
     another holder's; a row's `command.restart` wins over its kind.
   - ssh deploys hold `ssh.lockFile` (default `/tmp/kit-deploy-<target>.lock`: the pid) while they run: the plan's DEPLOYING;
     a CI deploy may write it too.
   - Any kind: `deploy run -To <env> -Mrs <refs> -Decision <id> -Agent <you>` (the word you used) runs each row's kind
     `deploy` verb (branch-mr / ci-job / tag: deploy merge; command, or any row's `command.deploy`; ssh: `ssh.deployCmd`;
     awsStack: `template` (repo path) at the deploy head; laneApk: phoney.py build; manual: prints `manual`, a person
     deploys); while it runs the plan says DEPLOYING; UNSUPPORTED / FAILED rows: by hand, then record.
   - Several targets or repos: `deploy schedule -Env <env> -Mrs <refs>` first. Shape (parallel, serial, staggered or mixed
     stages) from each row's p50 / p90 (the host's green runs on its deploy branch: start to the deploy job `deploys[].job` done = live, never
     the whole pipeline, build / deploy split; the deploy log's `timing` lines), edges (`repos[].role` producer -> consumer, `deploys[].after`, `-After` / `-Strict`) and limits
     (`deploy.schedule` maxParallel, `deploys[].lock`); a consumer finishes at or just after its producer goes live; no
     history: it waits for live.
   - A producer's migrations in the batch set the edge (owner 2026-11-25): breaking (drop, rename, type change, not null,
     delete; `deploy.schedule.breakingMigrationRx`) = strict (starts only once the producer's deploy succeeded, never on
     the predicted clock), additive (add column / table / index) = the p50 edge (runs in parallel).
   - `deploy watch -Env <env> -Started <name | target>=<sha>`: one bounded loop; a gate re-planned on elapsed time (past p90:
     wait for live); a row with a branch and a sha (ssh too) is polled by its pipeline; DONE when its deploy job succeeds and
     the target holds the sha (green, not live: `NOT LIVE`, watch again). Every line names the pipeline and job ids; the
     job manual or missing: `NO JOB`, it returns (never timed by the whole pipeline). Post-deploy test jobs (e2e) are reported apart
     (`pipeline <state> after the deploy job`), never waited for, never gate verify or record (`crafty.py pipes -Branch`,
     `deploy plan` DEPLOYING, last deploy time: the same).
3. `bossy.py deploy record -Env <target>[,<target>..] -Mrs <refs> -By <who>`: each a `repos[].deploys` target name (one
   per host deployed), never a host group.
4. `bossy.py deploy intest -Apply -Env <target> -Mrs <refs>` once live: those MRs' tasks move when all their MRs are live.
   No -Mrs / -Env: every promoted task, whoever deployed it (the dashboard server's sweep runs it while no opsy is live: FIXED
   lines; a deployed state it cannot read: a STATUS WATCH). `PAGE` -> the same command again (a cursor per env resumes).
   A task promoted after its MRs went live moves on its promote (`-Task <id>`, started then; due tasks retried by name); a
   parent named by `-Task` brings its promoted subtasks. Every MR live but not moved: `LIVE NOT IN TEST` ACT.
   `-Env` without -Mrs also takes every MR that reached the env's deploy branches in `-Since` (else `-Days`), a person's
   deploy outside the kit included (`REACH` lines). A full deploy moves every promoted task whose MRs are live, whoever the
   assignee (`tracker.mineOnly` does not apply to `deploy intest`, the `trackerLists` sweep included).
5. `bossy.py deploy compare -Repo <name> -From <a> -To <b> [-Since <date|Nd>] [-Until <date>]`: each side's own commits
   (a cherry-pick counts as present), first-parent merges and shared history, branch-into-branch merges, MR, task and status
   per row; `-Env <target>`: the deploy branches' pushes (CI runs: merge, fast-forward, reset, force-push; else the fetched
   ref's reflog, else git dates) and what they brought.
   Sidecar JSON path printed; `-Json` prints it.

Deploy kinds (`repos[].deploys[].kind`, else from the row keys): ci-job (branch + job), branch-mr, ssh, awsStack, probe,
tag, manual, laneApk, command (`{ isDeployed, lastDeploy, isRunning, restart, deploy }` command lines: `{sha} {target}
{branch} {repo} {mr} {service}`). Verbs: pokey lib/deployed.py; a verb a kind lacks = UNKNOWN. Production =
`deploys[].production`, else `deploy.productionPattern` (no default); a production target moves no task to inTest unless a
row of it has `deploys[].inTest: true` (a critical env testers check: live there is enough).

## Full
Owner 2026-11-27: `deploy <env> full` or "full deployment" (the recorded answer keeps `full`; `decide check` WORD:
`mode: full`; a pin wins) = the whole source branch, no per-MR batch:
1. Each repo's `deploys[]` row of the env: `deploy merge -Repo <checkout> -To <target> -Mr -Decision <id>`, no -Mrs (source
   `deploys[].from`, else `repos[].target`: the main line; production: `-From <the previous env's branch>`, required);
   other kinds `deploy run`.
2. Kept: no pipeline running on the deploy branch, migrations across repos in order (producers first, `repos[].role`; each
   repo's `git diff --name-only origin/<to>...origin/<from> -- <its migration paths>`), credentials, host, busy check.
   Skipped: the plan's per-MR list, OUT-OF-AREA, MR-body order, per-MR deployed check.
3. Verify per env: deploy job green, health / probe 200, smoke, error rate vs the hour before, no new log errors;
   `deploy record -Env <target> -By <who>`; `deploy intest -Apply` (no -Mrs / -Env: every task whose MRs are all live).

## Before an ask
An ask (`decide ask`, AskUserQuestion) about testing, deploying or a task's state: first `pokey.py deployed -Mrs <its MRs>`
and `crafty.py tracker view <id>`, their result in the ask. Every MR deployed and the task in test: no ask, route it (R8
`/testy` when it has a human testing doc and no org row sends it to a person). ENV-FIX and other decisions: as before.
