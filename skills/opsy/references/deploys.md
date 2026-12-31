# Deploy batch (bossy E5)
A person says `deploy <env>`. `deploy.trigger: ask` only: supervise DEPLOY ASK -> ask ONCE per env.
- The env's newest deploy word a no or a wait (`decide record -Gate deploy -Item <env> -Answer "no ..." | "wait: retry HH:mm"`):
  one muted held / waiting line, no ask, until a later yes or an MR the no did not cover (an env-wide no, "all / never /
  keep ... held", or kit.local.json `deploy.hold: [<env>]` covers new MRs too).
- A wait past its time: DEPLOY RETRY; a yes after it: DEPLOY GO at once. A no / wait `until run <run> done` / `until tasks <ids> merged` (or
  `until all of <run name> is merged`): muted until it holds, then one DEPLOY ASK.
- A yes: DEPLOY GO, once (a `used` event ends it). A pin (`-Commit` / `-Mrs`, or a commit / MR ref in the answer) covers only
  those: `decide check`, `deploy merge | run | schedule` refuse the rest; a commit pin every other repo too.
- One word, one deploy: each repo's row of the env goes out once (its deploy MR resumes until merged; closed: a new one may go).
  A newer no on the env, a repo or a group (`staging`) beats every older yes and the auto word, on every route, until a later yes
  or `decide withdraw` (read back `deploy.wordsDays`); a used yes never lifts it for auto. A no on one MR (`-Item svc!5`) or `yes but
  not svc!5` keeps that MR out until a yes that covers it. An unreadable decision record refuses every deploy.
- Inside `deploy.minIntervalHours`, per repo and env (`minIntervalScope: env` = per env): say when. A `deploy.triggers` auto
  target has no interval: it deploys on every merge.
- **The list first:** a person's `deploy <env>` -> `bossy.py deploy list -Env <env> [-Commit <sha>] [-Mrs <the MRs they named>]`:
  every commit that would join the deploy branch, none left out (`NOT NAMED`: not an MR they named; `LEFT OUT by <id>`: an earlier answer holds it back, their yes to this list ends that). It is never checked against
  what runs: nothing the kit can read proves that (a retried job, a hand deploy, a failed app build), so each row says
  `list not checked: compare by hand`; say so. Show the person the count, the file and every line;
  their yes to it: `decide record -Gate deploy -Item <env> -Source chat|askuser -Answer yes -List <id>`. Never `-List` for a list
  they did not see, nor for a yes that limits it (`-Commit`, or `deploy pick`: its refusal prints the pick's own list).
  Each start with a `-Decision` compares again: another head, another deploy branch, or a yes without a list = REFUSED with
  the new list: show it, ask for a yes to it. The auto word (no `-Decision`) has no list: a yes on an auto target
  holds to its list only when its id is given.
  `deploy run` ships the commit it was checked at; a deploy command must take `{sha}` and deploy that: one that pulls the
  branch itself can ship what came later. `NOT IN THE LIST` after a merge: a push joined during it, tell the person at once. With a `-Decision` a lane APK
  starts only from a clean checkout at its branch's newest commit, and is built from it as it is.
- The coordinator records that yes and spawns `opsy` with its id (router R7), which runs these steps at once, end to end, no question back:

1. `bossy.py deploy plan -Env <env> [-Decision <word>]`: every session's merged-not-deployed MRs for that env; `riding`
   (text: `RIDING` lines): every MR between the deploy branch and the pin (first-parent log), tracked or UNTRACKED: report the untracked.
2. Deploy per the org's deploy rules. A deploy branch changes only through a deploy MR:
   - `deploy merge -Repo <checkout> -To <env> -Mr -Mrs <refs> -Decision <id>` pushes `<deploy.branchPrefix, deploy/><env>`
     (one per env, reused; a repo with two rows in one env, e.g. two UIs: `-To <row branch>`, pushes
     `<prefix><env>-<branch>`; no date or counter in a ref; tags `deploys[].tag` `{n}` = the head's sha7), opens the MR
     (`deploy.mergeMethod`, merge: squash off; body: MRs, tasks, decision id), merges on green.
   - No `-Decision`, or a plain yes given to no list: `deploy merge` and `deploy pick` pass only on the target's `deploy.triggers` auto word, as `deploy run`; else REFUSED.
   - A call waits `-WaitMinutes` (8); a re-run resumes the open deploy MR. UNRESOLVED conflicts: a devy (or a person) resolves
     and commits in the printed worktree (no push), then the same command resumes (pushes, opens, merges).
   - `-Commit <sha>` deploys one commit of the source branch (never a hand-pushed pin branch). Never a push to the deploy
     branch (`-Push` there refused, the guard denies it) or a release-job trigger.
   - One fix onto a deploy branch (a critical env): `deploy pick -Repo <checkout> -To <env> -Mrs <main-line
     MR refs> -Decision <id> -Agent <you>` cherry-picks each merged MR's squash / merge commits onto the env's branch (no
     worktree), pushes `<prefix><env>-pick-<iids>`, opens the MR into the deploy branch and merges it on green like `deploy
     merge -Mrs <pick MR>` (each commit on the source line or an equal patch of it; a conflict: REFUSED, fix through a main-line MR).
     A re-run resumes the open pick MR. Record and `deploy intest` with the main-line refs.
   - A service restart by hand only through `deploy restart -Env <target>` (busy check re-run on the host right before it;
     NOT RUN: host busy -> `decide ask`), never a bare service restart; laneApk: only phones free or leased by -Agent, never
     another holder's. Per kind: `ssh.manager` (systemd | docker | pm2 | custom `restartCmd`), `ssh.sudo`, `ssh.key` (else
     `deploy.ssh.key`, personal layer), `ecsService` (`ecsCluster`); a row's `command.restart` wins. ssh deploys hold
     `ssh.lockFile` while they run (the plan's DEPLOYING).
   - Any kind: `deploy run -To <env> -Mrs <refs> -Decision <id> -Agent <you>` (the word you used) runs each row's kind
     `deploy` verb (branch-mr / ci-job / tag: deploy merge; command, or any row's `command.deploy`; ssh: `ssh.deployCmd`;
     awsStack: `template` (repo path) at the deploy head; laneApk: phoney.py build; manual: prints `manual`, a person
     deploys); while it runs the plan says DEPLOYING; UNSUPPORTED / FAILED rows: by hand, then record. `REFUSED ... nothing
     started`: one runs, or a cut run on this word went out or may have: do what the line says, never start it another way. A yes given to no
     list never restarts a cut run, with or without `-Decision`; a yes to its list does.
   - Several targets or repos: `deploy schedule -Env <env> -Mrs <refs>` first. Its shape comes from each row's p50 / p90 to
     the deploy job (`deploys[].job`) done, never the whole pipeline; edges (`repos[].role`, `deploys[].after`, `-After` /
     `-Strict`) and limits (`deploy.schedule` maxParallel, `deploys[].lock`); a consumer finishes at or just after its
     producer goes live; no history: it waits for live.
   - A producer's migrations in the batch set the edge: breaking (drop, rename, type change, not null,
     delete; `deploy.schedule.breakingMigrationRx`) = strict (starts only once the producer's deploy succeeded, never on
     the predicted clock), additive (add column / table / index) = the p50 edge (runs in parallel).
   - `deploy watch -Env <env> -Started <name | target>=<sha>`: one bounded loop; DONE when the deploy job succeeds and the
     target holds the sha (`NOT LIVE`: watch again; `NO JOB`: the job is manual or missing, it returns).
     Post-deploy test jobs (e2e) are reported apart, never waited for, never gate verify or record.
3. `bossy.py deploy record -Env <target>[,<target>..] -Mrs <refs> -By <who>`: each a `repos[].deploys` target name (one
   per host deployed), never a host group.
4. `bossy.py deploy intest -Apply -Env <target> -Mrs <refs>` once live: those MRs' tasks move when all their MRs are live.
   No -Mrs / -Env: every promoted task, whoever deployed it (the dashboard sweep runs it while no opsy is live). `PAGE` ->
   the same command again. `-Env` without -Mrs also takes every MR that reached the env's deploy branches in `-Since`, a
   person's deploy outside the kit included. `tracker.mineOnly` does not apply here. Every MR live but not moved:
   `LIVE NOT IN TEST` ACT. A task promoted after its MRs went live: `-Task <id>` (a parent brings its promoted subtasks).
5. What differs between two branches or envs: `bossy.py deploy compare -Repo <name> -From <a> -To <b> [-Env <target>]
   [-Json]`.

Deploy kinds (`repos[].deploys[].kind`, else from the row keys): ci-job (branch + job), branch-mr, ssh, awsStack, probe,
tag, manual, laneApk, command (`{ isDeployed, lastDeploy, isRunning, restart, deploy }` command lines: `{sha} {target}
{branch} {repo} {mr} {service}`). Verbs: pokey lib/deployed.py; a verb a kind lacks = UNKNOWN. Production =
`deploys[].production`, else `deploy.productionPattern` (no default); a production target moves no task to inTest unless a
row of it has `deploys[].inTest: true` (a critical env testers check: live there is enough).
Health: `deploys[].health` = a page URL (2xx) | `{url, status}` (an API: 2xx and its JSON `status`, e.g. UP) | `none: <why>`;
`deploy health -Env <target>` asks each row once, redirects followed; a row without one: `audit config` ASK;
production without one: browser checks reach own and test hosts only (local: this machine).

## Full
`deploy <env> full` or "full deployment" (the recorded answer keeps `full`; `decide check` WORD:
`mode: full`; a pin wins) = the whole source branch, no per-MR batch:
1. Each repo's `deploys[]` row of the env: `deploy merge -Repo <checkout> -To <target> -Mr -Decision <id>`, no -Mrs (source
   `deploys[].from`, else `repos[].target`: the main line; production: `-From <the previous env's branch>`, required);
   other kinds `deploy run`.
2. Kept: no pipeline running on the deploy branch, migrations across repos in order (producers first, `repos[].role`; each
   repo's `git diff --name-only origin/<to>...origin/<from> -- <its migration paths>`), credentials, host, busy check.
   Skipped: the plan's per-MR list, OUT-OF-AREA, MR-body order, per-MR deployed check.
3. Verify per env: deploy job green, `deploy health -Env <target>` exit 0 (only MISSING / UNKNOWN: ASK, check by hand), `probe` URL 200, smoke, error rate vs the hour before, no new log errors;
   `deploy record -Env <target> -By <who>`; `deploy intest -Apply` (no -Mrs / -Env: every task whose MRs are all live).
