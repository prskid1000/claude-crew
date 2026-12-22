# Lead steps (pokey; checky lead, a test-only run; bossy T1-T4)
Sections: L40-56 Lead notes file and human testing · L58-73 Note audit · L75-86 Verify verdicts · L88-98 Stronger retry ·
  L100-117 testy.js args

Readers: the `checky` lead, the coordinator (L1 Selection, "testy.js args") and a person testing by hand (H0-H3). Testers
read only the sections their prompt names.

- L0. Machine setup, once: `bossy.py setup -WriteLocal` (writes targets.local.json), `npm install` in `kitlib/pokey`,
  `swarm.config.json` for app lanes, and auth checks (tracker, git host, and `gws` when `reports.type` is gdocs).
- L1. Make the run folder `<runtime>/work/qa-runs/<run>/` with `run.json` ("testy.js args" form 3, one item per testing
  doc) and the guides exported to text. `lead-notes.md` holds the MANUAL deploy state and each guide's prerequisites:
  flags, accounts, roles, data by id (local env: `seed -Check`), reindex and server config. A blocker the lead cannot clear
  gets `skip` with its reason.
  **Selection:** `pokey.py prepare -Job <job JSON>` runs steps 1-5 (the workflow's Prepare step); by hand, do the same.
  1. The folder is `runFolder`; `<testy-id>` gives the run name `testy-<name words>`. A folder with files is refused; an
     empty one is reused. Candidates come from `crafty.py tracker list <container> <status>` for each of `lists` (empty:
     `trackerLists`, else `tracker.list` / `tracker.repo`) and each of `statuses` (logical names map through
     `tracker.statuses`, `in test` = `inTest`, other names pass through). With `tasks` given, only those and their subtasks
     in `statuses` count (none readable: refused). `exclude` removes tasks. `mine` keeps only the tracker login user's tasks
     (`tracker.mineOnly`); `tasks`, `lists`, `assignee: <person>` or `mine: false` widen it.
  2. Per task, find its MRs `<repo>!<iid>` (`tracking` `<id>.json` `track.mrs`, else the task's MR links) and its "Testing
     doc (human):" link, saved as `<run>/guides/<code>.md` (the kept copy, else the link). A task missing either is left
     out. Tasks that share a doc form one item.
  3. Target: when `target` names a `targets.local.json` entry, every item gets it. Otherwise `kit.local.json`
     `qa.targets.<target>` holds rules `[{ lists?, repos?, nameRegex?, pathRegex?, target, localEnv? }]`; the first match sets
     `item.target` (and `item.localEnv`). No match: left out.
  4. Live check on a test env: `pokey.py deployed -Mrs <MRs> -Target <t>`. DEPLOYED or N/A (MANUAL resolved) is in; a
     NO-TARGET MR next to a live one becomes `localParts` on the local env. All N/A for the target means another product:
     left out. A `localEnv` item is in after `envy.py status -Env <env>`. Anything else is left out with its state.
  5. Write `run.json` = `{ title, target, kitDir, runDir, mandate, tracker: { list }, items, left: [{ id, name, reason }] }`
     plus `runSettings`, then `lead-notes.md`. Return `{ runDir, items, left, summary }`.
- L2. Before launch, run `bossy.py plan -Workflow testy -RunDir <run>` (or `-Tasks <ids> -Target <env>`): it gives minutes,
  pool, order, wall p50 / p90 and budget. Never set a fixed "cap N minutes" or `maxMinutes`. For a task that `needs phone`
  when RAM allows a lane (`devices.phoneGB`), boot a lane first with `phoney.py acquire`; NOT_TESTED `phone-only` comes only
  after a failed boot or for hardware the emulator lacks. Launch `/testy` ("testy.js args" form 1 or 2) and write the
  `launch` record (bossy). Lead notes are the only channel to running testers.
- L3. After the run, publish what the workflow could not: `pokey.py finalize -RunDir <run> -Code <code>` (results.json). A fix
  that went live and needs a retest: `pokey.py retest -RunDir <run> -Task <id> -Code <code>R -Mrs <refs>`.

## Lead notes file and human testing (pokey)
`pokey.py prepare` writes `lead-notes.md`: `# Lead notes: <run>`, `**Result:** <n> in, <n> left out · target <env>`, then
`## Prerequisites` (table: Item, Flags / accounts / data ids, State), `## Left out` (Task, Reason) and `## Answers (newest
last)`. `pokey.py lead-notes add` appends answers as `- <time> <code>: <question> -> <answer>`; decision and ENV-FIX notes
append below.

**Human testing doc** (a person tests by hand):
- H0. Run `kitbag.py note inject --role pokey` and open the task's testing doc (templates.md "Test cases"). If it is missing
  or incomplete for this change, write it from that template first.
- H1. Turn every in-app switch in the doc's table ON (an env switch that is off: ask the owner); get the logins and data it
  names.
- H2. For each check, do the steps in the app and compare with Expected on screen. Always take a screenshot; network and log
  JSON are extra.
- H3. Apply the result rule (SKILL.md) with a comment per result (check ids, what you saw, evidence). Through `crafty.py
  tracker`, set `status <task> closed|failedTesting`. A defect with no subtask: in the same feature, `scope -Task <task> -Add
  'QA<n> (QA findings): <screen> · steps · saw · evidence'`; otherwise `bug -Key qa-<defect> -Name "<screen>"` (no -Task /
  -Parent) and put its URL on the task.

## Note audit (checky verify, testy.js)
- PASS_WITH_NOTE holds only for the four classes in pokey SKILL.md step 5: (a) guide text outdated by later intended work,
  intent holds; (b) a cosmetic difference with correct behaviour; (c) Expected blocked by a platform limit or imprecise
  wording, both quoted; (d) a guide condition that does not hold, with evidence. `pokey.py finalize` fails a note whose
  `observed` does not start with its class.
- DEFECT: 5xx or unexpected 4xx, crash, stuck flow, data changed wrongly or not saved, wrong records, broken navigation, a
  missing screen the feature needs, in the guide's scope or not. Not defects: test-data or setup notes, tester mistakes,
  intended decisions, platform limits, config missing on the target, guide-conditional checks whose condition does not hold
  (unless that is the defect).
- NOT EXERCISED (neither defect nor pass): a part of Expected that never ran (path not triggered, API-only because the UI was
  not reached). Return defect=false, notExercised=true, the part, and unreachable=true when the needed screen or endpoint is
  missing. It becomes its own check `<id>n`: NOT_TESTED, or FAIL when unreachable. Never leave it inside a note.
- Return per note check `{id, defect, reason, own}` (own = true: this task's expected behaviour) plus
  notExercised / part / unreachable. Defects go only in findings as newDefects: screen, what_was_done, observed with the
  failing call, and evidence names in the package's shots|evidence folders.
- Read evidence and code; API calls are GET only; change nothing.

## Verify verdicts (checky verify, testy.js)
Doubt the first tester. Each FAILED check gets one verdict with its attempts and basis:
- confirmed: it differs from Expected.
- refuted: not reproduced under the first tester's conditions (same login and session type, same window such as right after
  a restart, deploy or idle, at least as many attempts; one clean run never refutes). Saved first-run evidence keeps it a
  FAIL, marked flaky.
- inconclusive: those conditions could not be recreated; say which in observed. The FAIL stays.
- basis: your `_verify` evidence, the log window read (UTC) or the code path (file:line); a refutation without one is
  inconclusive. Read the current code of the failing path; for intermittent server failures, read the first tester's log
  window first.
- Keep or correct the defect class: own, new, other, or `knownBug: <task id>` (an open, untested task with the same text and
  signature).

## Stronger retry (checky test, testy.js)
Work around each blocker (change the data, user, path, use the API, or ask in the lead notes); return NOT_TESTED again only
when it is truly impossible.

| Cause | Workaround |
|---|---|
| `no-mail-sandbox` | check what the app sent through its API or job log (the channel itself is out of scope) |
| `phone-only` | a device lane (`phoney.py acquire`); no build on the target: `phoney.py build -Local` on a lane (a "local run"); else a web screen that shows the same result |
| `undeployed` | run `pokey.py deployed` again; still not live: NOT_TESTED `undeployed` |
| `env-data` | create the data through the API (`QA-<CODE>`) or ask in the lead notes |
| `tool-down` | another tool (screen, read endpoints, logs); a doc check still needs its screenshot |

## testy.js args
```
args, one of:
1. Select (Prepare, L1): { select: { statuses?: ['promoted', 'inTest'] (default inTest, else the next on-role), lists?, tasks?, exclude?, mine?, assignee? } or task ids,
 target: '<targets.local.json name | qa.targets group>', kitDir, name?, mandate? }
2. Short form (preferred): { runDir, kitDir (absolute), only?: [codes], lanes?, instance?: 'w2' (an extra worker), batch?: <items per run; rest -> next>, maxMinutes?: <owner override only>, config?: { tiers, models } (bossy.py recover: a resume) }; saved items: not rerun (pokey.py retest)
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
