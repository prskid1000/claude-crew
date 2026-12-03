# Lead steps (pokey; checky lead, a test-only run; bossy T1-T4)
Read by `checky` lead, the coordinator and a person testing by hand (H0-H3); testers and verifiers never need it (pokey SKILL.md).

- L0. Machine setup once: `bossy.ps1 setup -WriteLocal` (writes targets.local.json),
  `npm install` in this folder, `swarm.config.json` for app lanes, auth checks (tracker, `gws` when `reports.type` =
  gdocs, git host).
- L1. Run folder `<runtime>/work/qa-runs/<run>/` + `run.json` (shape: the header of `workflows/testy.js`; one
  item per testing doc: `{code, title, guideFile, lane: a qa.lanes name, target?, services? (local: leased),
  subtasks:[{id,name,mrs}], retest?, only?}`),
  guides exported to text. `lead-notes.md`: MANUAL deploy state; prerequisites per guide: flags, accounts, roles, data (by
  id; local env: `seed -Check`), reindex, server config; what the lead cannot unblock -> `skip` + reason.
  **Selection** (`pokey.ps1 prepare -Job <job JSON>` runs steps 1-5, the workflow's Prepare step; by hand the same):
  1. Folder = `runFolder`, `<testy-id>` -> the run name `testy-<name words>` (testy-retest) (a caller's old date placeholders still expand); one with files is refused, an empty one reused.
     Candidates: `crafty.ps1 tracker list <container> <status>` per `lists` (empty: `trackerLists`, else `tracker.list` /
     `tracker.repo`) x `statuses` (logical names via `tracker.statuses`; `in test` = `inTest`; other names pass through);
     `tasks` given: only those + their subtasks in `statuses`; minus `exclude`; `mine` = only the tracker login user's: the default
     of an open sweep (`tracker.mineOnly`); `tasks`, `lists`, `assignee: <person>` or `mine: false` (all) widen it.
  2. Per task: MRs `<repo>!<iid>` (`tracking` `<id>.json` `track.mrs`, else the task's MR links); its "Testing doc
     (human):" link -> `<run>/guides/<code>.md` (its kept copy, else the link).
     None of either -> left out. Tasks sharing a doc = one item.
  3. Target: `target` names a `targets.local.json` entry -> every item; else `kit.local.json` `qa.targets.<target>` = rules
     `[{ lists?, repos?, nameRegex?, pathRegex?, target, localEnv? }]`, first match -> `item.target` (+ `item.localEnv`); none
     -> left out.
  4. Live: test env -> `pokey.ps1 deployed -Mrs <MRs> -Target <t>`, DEPLOYED or N/A (MANUAL resolved): in (NO-TARGET next to a
     live MR: `localParts`, local env); all N/A for the target: left out (other product); `localEnv` -> in after
     `envy.ps1 status -Env <env>`. Else left out with the state.
  5. `run.json` = `{ title, target, kitDir, runDir, mandate, tracker: { list }, items, left: [{ id, name, reason }] }` +
     `runSettings`; then `lead-notes.md`. Return `{ runDir, items, left, summary }`.
- L2. Before launch: `bossy.ps1 plan -Workflow testy -RunDir <run> | -Tasks <ids> -Target <env>` (history -> minutes, pool, order, wall p50 / p90,
  budget = p90 + margin); never write a fixed "cap N minutes" or `maxMinutes` into the mandate or args. A plan task `needs phone` (app checks) and RAM allows (`devices.phoneGB`, about 4.5 GB a lane): `phoney.ps1 acquire` and boot a lane first; NOT_TESTED `phone-only` only after a boot failed, or for hardware the emulator lacks. Launch `/testy { runDir, kitDir }`, or let it select: `{ select: { statuses, lists?, tasks?, exclude? }, target,
  kitDir, mandate }` (Prepare = L1 Selection); `launch` record (bossy). Lead notes are the only channel to running testers.
- L3. After the run: items the workflow could not publish -> `pokey.ps1 finalize -RunDir <run> -Code <code>` (results.json);
  a fix went live and needs a retest -> `pokey.ps1 retest -RunDir <run> -Task <id> -Code <code>R -Mrs <refs>`.

## Lead notes file and human testing (pokey)
`lead-notes.md` (`pokey.ps1 prepare` writes it) = `# Lead notes: <run>`, `**Result:** <n> in, <n> left out · target
<env>`, then `## Prerequisites` (table: Item, Flags / accounts / data ids, State), `## Left out` (Task, Reason), `## Answers
(newest last)` (`pokey.ps1 lead-notes add`: `- <time> <code>: <question> -> <answer>`); decision and ENV-FIX notes append below.

**Human testing doc** (a person tests by hand):
- H0. `bossy.ps1 learn -Read -Skill pokey`; the doc: the task's testing doc (`crafty/templates.md` "Test cases");
  missing or incomplete for this change: write it from that template first.
- H1. First: every in-app switch ON (the doc's table; an env switch off: ask the owner), the logins and data it names.
- H2. Each check: do the steps in the app, compare with Expected on screen, a screenshot always; its network / log JSON: extra.
- H3. Result rule (SKILL.md), each with a comment (check ids, saw, evidence) `crafty.ps1 tracker status <task> closed|failedTesting`;
  a new defect: `crafty.ps1 tracker create -Parent <ask> -Key qa-<ask>-<defect> -Name "<product> — <defect>"` (kit adds [Bug]).

## Coordinator (bossy T1-T4)
**Test-only flow** (/testy; steps: `workflows/testy.js`): all pass -> closed; own FAIL or incomplete -> failedTesting (E6); new
defect -> one [Bug] per ask (E6); a local env item still NOT_TESTED -> ENV-FIX (E4), then held, never failedTesting;
unpublished items -> `pokey.ps1 finalize` (`bossy.ps1 recover`).
- T1-T4 (test-only): `/testy { select: { statuses: ['promoted', 'inTest'], lists?, tasks?, exclude? }, target, kitDir,
  mandate }` (its Prepare agent builds the run: pokey L1 Selection; `target` = an env or a `qa.targets` group), or a ready
  `{ runDir, kitDir }` -> `launch` record -> E1. Its log lists the tasks left out (not live, no testing doc, no target).

## Note audit (checky verify, testy.js)
- PASS_WITH_NOTE is legitimate ONLY for (a) guide text outdated by later intended work while the intent holds, or (b) a purely
 cosmetic difference with correct behaviour.
- DEFECT: 5xx or unexpected 4xx, crash, stuck flow, data changed wrongly or not saved, wrong records, broken navigation, a missing
 screen the feature needs, in the guide's scope or not. NOT defects: test-data/setup notes, tester mistakes, intended decisions,
 platform limits, config missing on the target, guide-conditional checks whose condition does not hold (unless that is the defect).
- NOT EXERCISED (neither defect nor pass): a part of Expected never exercised (a path not triggered, API-only because the UI was not
 reached): defect=false, notExercised=true, part, unreachable=true when the needed screen/endpoint is missing; it becomes its own
 check (<id>n: NOT_TESTED, FAIL when unreachable). Never leave it inside a note.
- Return per note check {id, defect, reason, own (true = this task's expected behaviour)} plus notExercised/part/unreachable;
 defects only in findings -> newDefects (screen, what_was_done, observed with the failing call, evidence names in the package's shots|evidence folders).
- Read evidence and code, GET-only API calls; change nothing.

## testy.js args
```
args, one of:
1. Select (Prepare, pokey L1): { select: { statuses?: ['promoted', 'inTest'] (default inTest, else the next on-role), lists?, tasks?, exclude?, mine?, assignee? },
 target: '<targets.local.json name | qa.targets group>', kitDir, name?, mandate? }
2. Short form (preferred): { runDir, kitDir (absolute: every form), only?: [codes], lanes?, instance?: 'w2' (an extra worker), batch?: <items per run; the rest -> next>, maxMinutes?: <owner override only; omit: the plan's p90 + margin>, config?: { tiers, models } (bossy.ps1 recover: a resume) }
3. Full run.json (+ runDir; also written to <runDir>/run.json for pokey.ps1 finalize):
{ runDir: '<runtime>/work/qa-runs/<run>', kitDir: '<abs .claude>', title: '<doc names, bug titles>', target: '<targets name>',
 tester: 'Full Name', mandate: ['<the request, verbatim>'], context: '<builds, accounts, data, screens>', contextFiles: ['<read first>'],
 envLines: ['Web: ...'], tracker: { list, parent: '<ask of parentless tasks>', owner, closeStatus: 'closed' },
 outOfScope: ['<channel>'] (default qa.outOfScope), <lane>Parallel (webParallel, apiParallel): a lane's parallel cap, verify: true (false: no FAIL re-test),
 learn: true | 'auto', lanes: [{ n, name, serial, user, notes }] (phoney), devices: 'android' | 'none',
 localEnv: '<local env of the run>' (envy), envFixCycles: 2, envFixWaitMinutes: 300 (unset: ask.envFixCycles, ask.waitMinutes), steps / stepsDecision (ship.md),
 items: [{ code: 'F2', title, guideFile, lane: '<qa.lanes name>' (default: the first; unknown: refused), target?, localEnv?, localParts? (MRs with no build on the target: their checks run on the local env), services? (leased, nothing else), subtasks: [{ id, name, mrs: '!12, !34' }],
  retest: false, only: ['L3'], skipClose: false (test + verify only; the lead publishes), alsoWeb: false, extra, taskFiles: [],
  model?, effort? (TEST step), role? (its seat login's role; default qa.userRecipes seats.roles.<lane>) }],
}
```
