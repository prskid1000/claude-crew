# Lead steps (pokey; checky lead, a test-only run; bossy T1-T4)
Sections: L42-55 Lead notes file and human testing · L57-63 Coordinator · L65-78 Note audit · L80-89 Verify verdicts ·
  L91-98 Stronger retry · L100-117 testy.js args

Read by `checky` lead, the coordinator and a person testing by hand (H0-H3); testers only the
sections their prompt names.

- L0. Machine setup once: `bossy.py setup -WriteLocal` (writes targets.local.json), `npm install` in this folder,
  `swarm.config.json` for app lanes, auth checks (tracker, `gws` when `reports.type` = gdocs, git host).
- L1. Run folder `<runtime>/work/qa-runs/<run>/` + `run.json` (shape: the header of `workflows/testy.js`; one item per
  testing doc: `{code, title, guideFile, lane: a qa.lanes name, target?, services? (local: leased),
  subtasks:[{id,name,mrs}], retest?, only?}`), guides exported to text. `lead-notes.md`: MANUAL deploy state;
  prerequisites per guide: flags, accounts, roles, data (by id; local env: `seed -Check`), reindex, server config; what
  the lead cannot unblock -> `skip` + reason.
  **Selection** (`pokey.py prepare -Job <job JSON>` runs steps 1-5, the workflow's Prepare step; by hand the same):
  1. Folder = `runFolder`; `<testy-id>` -> run name `testy-<name words>` (old date placeholders
     expand); one with files refused, an empty one reused. Candidates: `crafty.py tracker list <container> <status>` per
     `lists` (empty: `trackerLists`, else `tracker.list` / `tracker.repo`) x `statuses` (logical names via
     `tracker.statuses`; `in test` = `inTest`; other names pass through); `tasks` given: only those + their subtasks in
     `statuses` (none readable: refused); minus `exclude`. `mine` = only the tracker login user's, default of an open
     sweep (`tracker.mineOnly`); `tasks`, `lists`, `assignee: <person>` or `mine: false` (all) widen it.
  2. Per task: MRs `<repo>!<iid>` (`tracking` `<id>.json` `track.mrs`, else the task's MR links); its "Testing doc
     (human):" link -> `<run>/guides/<code>.md` (kept copy, else the link). Missing either -> left out. Tasks sharing a
     doc = one item.
  3. Target: `target` names a `targets.local.json` entry -> every item; else `kit.local.json` `qa.targets.<target>` =
     rules `[{ lists?, repos?, nameRegex?, pathRegex?, target, localEnv? }]`, first match -> `item.target` (+
     `item.localEnv`); none -> left out.
  4. Live: test env -> `pokey.py deployed -Mrs <MRs> -Target <t>`, DEPLOYED or N/A (MANUAL resolved): in (NO-TARGET next
     to a live MR: `localParts`, local env); all N/A for the target: left out (other product); `localEnv` -> in after
     `envy.py status -Env <env>`. Else left out with the state.
  5. `run.json` = `{ title, target, kitDir, runDir, mandate, tracker: { list }, items, left: [{ id, name, reason }] }` +
     `runSettings`; then `lead-notes.md`. Return `{ runDir, items, left, summary }`.
- L2. Before launch: `bossy.py plan -Workflow testy -RunDir <run> | -Tasks <ids> -Target <env>` (history -> minutes,
  pool, order, wall p50 / p90, budget = p90 + margin); never a fixed "cap N minutes" or `maxMinutes` in the mandate or
  args. Plan task `needs phone` (app checks) and RAM allows (`devices.phoneGB`, ~4.5 GB a lane): `phoney.py acquire`, boot
  a lane first; NOT_TESTED `phone-only` only after a boot failed or for hardware the emulator lacks. Launch `/testy {
  runDir, kitDir }`, or let it select: `{ select: { statuses, lists?, tasks?, exclude? }, target, kitDir, mandate }`
  (Prepare = L1 Selection); `launch` record (bossy). Lead notes are the only channel to running testers.
- L3. After the run: items the workflow could not publish -> `pokey.py finalize -RunDir <run> -Code <code>`
  (results.json); a fix went live, needs a retest -> `pokey.py retest -RunDir <run> -Task <id> -Code <code>R -Mrs <refs>`.

## Lead notes file and human testing (pokey)
`lead-notes.md` (`pokey.py prepare` writes it) = `# Lead notes: <run>`, `**Result:** <n> in, <n> left out · target
<env>`, then `## Prerequisites` (table: Item, Flags / accounts / data ids, State), `## Left out` (Task, Reason), `##
Answers (newest last)` (`pokey.py lead-notes add`: `- <time> <code>: <question> -> <answer>`); decision and ENV-FIX notes
append below.

**Human testing doc** (a person tests by hand):
- H0. `kitbag.py note inject --role pokey`; the doc: the task's testing doc (`skills/crafty/references/templates.md` "Test cases"); missing
  or incomplete for this change: write it from that template first.
- H1. First: every in-app switch ON (the doc's table; env switch off: ask the owner), the logins and data it names.
- H2. Each check: do the steps in the app, compare with Expected on screen, screenshot always; network / log JSON: extra.
- H3. Result rule (SKILL.md), each with a comment (check ids, saw, evidence), `crafty.py tracker`: `status <task>
  closed|failedTesting`; a defect (no subtask): same feature `scope -Task <task> -Add 'QA<n> (QA findings):
  <screen> · steps · saw · evidence'`, else `bug -Key qa-<defect> -Name "<screen>"` (no -Task/-Parent) + its URL on the task.

## Coordinator (bossy T1-T4)
**Test-only flow** (/testy; steps: `workflows/testy.js`): result rule (SKILL.md; failedTesting, [Bug]: E6); local env
item still NOT_TESTED -> ENV-FIX (E4), then held, never failedTesting; unpublished items -> `pokey.py finalize` (`bossy.py
recover`).
- T1-T4: `/testy { select: { statuses: ['promoted', 'inTest'], lists?, tasks?, exclude? }, target, kitDir, mandate }`
  (Prepare agent builds the run: L1 Selection; `target` = an env or a `qa.targets` group), or a ready `{ runDir, kitDir }`
  -> `launch` record -> E1. Its log lists tasks left out (not live, no testing doc, no target).

## Note audit (checky verify, testy.js)
- PASS_WITH_NOTE ONLY for (a) guide text outdated by later intended work, intent holds, or (b) a purely cosmetic
  difference with correct behaviour.
- DEFECT: 5xx or unexpected 4xx, crash, stuck flow, data changed wrongly or not saved, wrong records, broken navigation,
  missing screen the feature needs, in the guide's scope or not. NOT defects: test-data/setup notes, tester mistakes,
  intended decisions, platform limits, config missing on the target, guide-conditional checks whose condition does not
  hold (unless that is the defect).
- NOT EXERCISED (neither defect nor pass): a part of Expected never exercised (path not triggered, API-only because the
  UI was not reached): defect=false, notExercised=true, part, unreachable=true when the needed screen/endpoint is
  missing; becomes its own check (<id>n: NOT_TESTED, FAIL when unreachable). Never left inside a note.
- Return per note check {id, defect, reason, own (true = this task's expected behaviour)} + notExercised/part/unreachable;
  defects only in findings -> newDefects (screen, what_was_done, observed with the failing call, evidence names in the
  package's shots|evidence folders).
- Read evidence and code, GET-only API calls; change nothing.

## Verify verdicts (checky verify, testy.js)
Skeptical of the first tester; per FAILED check one verdict, its attempts and basis:
- confirmed: really differs from Expected.
- refuted: not reproduced UNDER the first tester's conditions (same login / session type, same window, e.g. right after a
  restart, deploy or idle; at least as many attempts; one clean run never refutes); saved first-run evidence keeps it a
  FAIL, marked flaky.
- inconclusive: those conditions not recreated; say which in observed (the FAIL stays).
- basis: your `_verify` evidence, the log window read (UTC) or the code path (file:line); a refutation without one is
  inconclusive. Read the CURRENT code of the failing path; intermittent server failures: the first tester's log window first.
- Keep or correct the defect class (own / new / other / `knownBug: <task id>`: an open, untested task with the same text and signature).

## Stronger retry (checky test, testy.js)
Work around each blocker (else data, user, path, the API, the lead notes); NOT_TESTED again only when truly impossible:
- `no-mail-sandbox` -> what the app sent, through its API or job log (the channel itself is out of scope).
- `phone-only` -> a device lane (`phoney.py acquire`); no build on the target: `phoney.py build -Local` on a lane, a "local
  run"; else a web screen showing the same result.
- `undeployed` -> `pokey.py deployed` again; still not live: NOT_TESTED `undeployed`.
- `env-data` -> the data through the API (`QA-<CODE>`) or a lead-notes question.
- `tool-down` -> another tool (screen, read endpoints, logs); a doc check still needs its screenshot.

## testy.js args
```
args, one of:
1. Select (Prepare, pokey L1): { select: { statuses?: ['promoted', 'inTest'] (default inTest, else the next on-role), lists?, tasks?, exclude?, mine?, assignee? } or task ids,
 target: '<targets.local.json name | qa.targets group>', kitDir, name?, mandate? }
2. Short form (preferred): { runDir, kitDir (absolute: every form), only?: [codes], lanes?, instance?: 'w2' (an extra worker), batch?: <items per run; the rest -> next>, maxMinutes?: <owner override only; omit: the plan's p90 + margin>, config?: { tiers, models } (bossy.py recover: a resume) }
3. Full run.json (+ runDir; also written to <runDir>/run.json for pokey.py finalize):
{ runDir: '<runtime>/work/qa-runs/<run>', kitDir: '<abs .claude>', title: '<doc names, bug titles>', target: '<targets name>',
 tester: 'Full Name', mandate: ['<the request, verbatim>'], context: '<builds, accounts, data, screens>', contextFiles: ['<read first>'],
 envLines: ['Web: ...'], tracker: { list, parent: '<the run's ask>', owner, closeStatus: 'closed' },
 outOfScope: ['<channel>'] (default qa.outOfScope), <lane>Parallel (webParallel, apiParallel): a lane's parallel cap, verify: true (false: no FAIL re-test),
 learn: true | 'auto', lanes: [{ n, name, serial, user, notes }] (phoney), devices: 'android' | 'none',
 localEnv: '<local env of the run>' (envy), envFixCycles: 2, envFixWaitMinutes: 300 (unset: ask.envFixCycles, ask.waitMinutes), steps / stepsDecision (ship.md),
 items: [{ code: 'F2', title, guideFile, lane: '<qa.lanes name>' (default: the first; unknown: refused), target?, localEnv?, localParts? (MRs with no build on the target: their checks run on the local env), services? (leased, nothing else), subtasks: [{ id, name, mrs: '!12, !34' }],
  retest: false, only: ['L3'], skipClose: false (test + verify only; the lead publishes), alsoWeb: false, extra, taskFiles: [],
  model?, effort? (TEST step), role? (its seat login's role; default qa.userRecipes seats.roles.<lane>) }],
}
```
