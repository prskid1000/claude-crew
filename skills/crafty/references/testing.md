# Tests (crafty Rules > Tests)
Sections: L26-32 Test policy · L34-47 Impact map · L49-62 Preflight · L64-79 Proof · L81-92 Local loop · L94-109 Test cases

Readers: devy steps 2, 4-5; revy kinds mr, kit, config.

- **Ship:** unit tests for new or changed code-level logic; a fixed logic bug adds its missing case (red before, green
  after) to the feature's test, never a test per bug (a new test function for one bug: a should-fix that names the
  feature's test it joins); integration / API tests for endpoints touched; no new tests for
  UI-only changes, prose, config, docs or wiring (proof: build, lint, screenshots, the local loop). Never weaken, skip or
  delete a test to pass.
- **Shape:** arrange / act / assert; one behaviour per test; names `should_<behaviour>_when_<condition>` (or the repo's
  style); fixed clock, no sleeps; no shared mutable state; deterministic builders / fixtures; mocks only at boundaries; no
  network unless tagged integration. Every assertion runs (a list non-empty before looping it; a success test never
  branches on an error status); a placeholder is a listed coverage gap, never counted. Shared env or
  tenant: unique ids from one helper (no random, no real clock); assert only records the test made; settings and cleanup
  in before/after hooks registered before the mutation; cleanup accepts 2xx/404 only; the MR lists leftovers.
- **Place:** next to the repo's existing tests (its convention wins; runner: `crafty.py stack`). Web project
  without a unit-test target: `kitlib/crafty/spec.py` when `tests.fallbackRunner` is `spec`. `-Touched`
  maps a source name to its tests by `tests.<stack>.testFor` (kit.local.json); Java / .NET: also tests that name a changed class (20). node-spec cannot bundle code needing
  framework DI or a linker (forms, router, store, DI services): move the logic into a pure helper it calls,
  spec that (no copy), list the wiring as a live check.
- **Run:** `check -Step test -Tests <new tests> -Touched` once, after all code, before the push; never `-AllTests` (people run
  suites); an app in `repos[].ci.fullTests`: `-Step test -Full` on the final commit: merge asks for it (red: on its base too). `-KnownBugs` runs the known bugs it left out. Each testing goal names its test or manual check. E2E: only `check -Step
  e2e` (the diff's specs with reasons, for the goals doc; none = NOT_TESTED).

## Test policy (`tests.policy.<project>`; `kitbag.py tests policy|audit`)
- On for the kit; a product repo: the owner's yes. Coverage map: from wide runs; without it, picks go by name / graph.
- Kit fix loop: `kit_tests.py --failed` or `--test <names>`, only what the fix touches; the plain run once, on the final sha.
- Push gate COVER-GAP: changed code lines no test runs or names, under `gapTargetPct`; new code needs a covering test.
- A check green over `kitTests.stableRuns` runs and `stableDays` leaves per-change runs for the weekly full run; one failure
  ends that. Removals (redundant, dead, long-stable) are an owner proposal list, never automatic; guards and checks citing
  an owner or hard rule are never tiered or removed.

## Impact map (crafty step 2, BEFORE any edit; `wt commit` refuses a task branch's code commit without it)
`impact` in the cases spec (templates.md "Test cases"; one-line fix: a short map); revy checks the diff touches or
excludes each item. Time box `budget.investigateMinutes`: past it stop reading; the Today: line and this map hold what
you know:
- `logic`: the existing logic you change and why: `git log -L` / blame of the touched lines, the tests that state it
  (a disabled test expecting the behaviour is the spec).
- `callers`: callers and consumers of each changed function, endpoint, DTO field and column (grep / LSP, every repo).
- `renders`: `[{item, result}]`: every screen, record type and state that renders or uses it (sibling screens, other
  record types, empty / deleted / flagged states); `result` = case id + PASS, or `excluded: <why>` (finish refuses open).
- `path`: the tester's end-to-end path (UI -> API -> DB / AI -> UI), cross-repo, run end to end once.
- Seed shaped like staging: read-only staging queries (counts, nulls, flags, deleted rows, volume; never rows copied out)
  set `data`; never assume a flag or field value.
- Inline task images: `crafty.py tracker images <task>`. Evidence links (videos, screenshots): `pokey.py evidence index
  <link>` first; `unread: run vidy` -> `<kit>/skills/vidy/references/media.md` "No vidy yet".

## Preflight (staging-shaped data, `qa.preflight` set; a gap refuses finish, a non-Draft `mr` and `merge`)
`preflight` in the cases spec, all four lists (`[]` = the change has none):
`{"queries": [{id, sql, table, scanOk}], "fields": [{table, column, values, nullOk}], "envKeys": [],
"calls": [{id, call, allow}]}`:
- each new or changed query as one SELECT with literal values, no `?` (UPDATE / DELETE: the SELECT of its WHERE);
- each field the change reads or branches on (`values`: the ones it handles); each env key it reads;
- each web call (`<METHOD> <path>`) with the roles that may make it (every `qa.preflight.roles` role checked against `allow`).
- A later `cases add` joins the lists (`"_del": true` removes an entry, `--replace` too); a task open when
  `qa.preflight` is first set declares it too.
1. `devtools.py proof <task> --preflight [--json]`: the checks to run and the result skeleton.
2. Run each read-only on `qa.preflight.env` with `.tool`, largest tenant (`.tenantSql`); save the filled skeleton in your
   evidence folder. Never a write, a secret's value or rows copied out.
3. `devtools.py proof <task> --preflight <results.json>` records the run and prints each gap (accept one with `scanOk` /
   `nullOk: <case id>`). A changed `preflight` needs a new run (merge: `--override "<why>"`, logged).

## Proof (`devtools.py proof <task>`; finish and a non-Draft `mr` refuse a gap)
Each check carries `channel`: `ui` (a person sees it on a screen) · `api` · `job` (no UI trigger) · `ai` (model output).
- **ui:** PASS case with a screenshot, video or trace of the human doc's exact steps at the testers' screen
  (`lib/browser.py tester_screen()`, `qa.testerViewport`; `mobile: true`: the mobile one, phone lane
  `viewport=device:<lane>`), app's global widgets on (chat, banners, help), `ui_checks.hit_test()` on each control touched:
  `cases result <task> <id> PASS <shot>=<link> viewport=1366x768 hit=PASS`. MRs in 2+ repos: one lane runs every branch,
  `repos=<a>,<b>`. API JSON, a stub or NOT_TESTED_LOCAL proves no ui goal; not runnable locally:
  `preverify` = staging run's evidence link, or `waiver` = owner's decision id (a clear yes to "Waive the UI proof of <goal>?").
- **ai:** a deterministic guard in code (validates output or plan: create-only plans, a cancel needs a reason, ids owned),
  its unit test in `guard`, plus the goal's `passRate` (`"4/5"`: k of n real model runs on a lane pass before merge;
  dec-came-back C): `cases result <task> <id> PASS runs=<passed>/<runs>` (runs >= n, share >= k/n).
  `qa.aiWaiver` (owner's decision id) waives the runs while the doc's `env` runs no `services[].aiStack` service; then due.
- **api, job:** a PASS case, or NOT_TESTED_LOCAL naming the stub. On every channel a case whose last result is FAIL is a gap.
- **Failure paths:** >= 1 negative or edge case (invalid input, a denial, empty data); not runnable locally: case `waiver`
  = owner's decision id (doc prints "waived by <id>"). `testing.missingValueCase: on`: one run case has
  `missing: true` (optional value left out, fallback proven), else the goals doc's `missingValue` says `n/a: <why>`.

## Local loop (crafty step 5; its steps: envy SKILL.md "Local testing")
- Lease ONLY your items' services (brief "Services"), `-Session <board token>`.
- Your rounds: until 0 open bugs and every goal PASS, max 3, then FAIL + failing goals (`qa.notLocal`: NOT_TESTED_LOCAL
  naming the stub passes api / job goals; ui needs `preverify` or `waiver`); each round republishes the AI doc + Rounds row.
- /buildy, while that FAIL blocks the merge: `steps.dev.localRounds` (0-3, default 1) fix rounds, then one stronger-model
  round (`steps.dev.localStrong` on), then `steps.dev.localOnFail`; a NONE report gets one round first (localRounds >= 1).
- Down container engine: `crafty.py runtime use -Name docker`; `NOT RUN ... left to CI` is no pass: a container test your
  brief or decision names runs when `-Tests` names it.
- Env or lane limit: ENV-FIX first, never a waiver ask (phoney "Lane capabilities"; a standing rule: crafty D1 `-Rule`).
- ENV GAP (engine start failed, owner's click timed out, empty local index, model limit; no ENV-FIX closes it): tests run
  in the MR pipeline: NOT_TESTED_LOCAL + pipeline link in the AI doc; localTest FAIL + envGap true (merged on green CI;
  a product failure: false).

## Test cases (the gates judge the rendered text)
- `checks` = the human doc (`| # | UI steps | Expected on screen | Screenshot | Extra evidence | Result |`), POSITIVE
  only, from the request (task, acceptance, stated qualities), never the code; UI-driven: what a person
  clicks or types and sees, a backend change through the UI action that triggers it; endpoints, payloads, code names
  refused. A screenshot per check; request / response JSON only from that action (network or app log) as extra;
  Screenshot / Extra evidence / Result left empty (an env run fills them: pokey finalize or a person, a dated "<env> run"
  section). Refused: empty `environment` / `logins` / `testData`; step 1 not `<Menu> > <Screen> >
  <Tab>`; needed data without numbered `dataSteps`; a label no repo holds.
- `cases` = every positive, negative, edge and regression case (invalid input, role denials, boundaries, empty data,
  concurrency, nearby features, impact edges); each human check run by a case naming it (`check`). Bug fix: a `repro` case
  (`steps.policy.gates.bugFix` `builtin:reproRow`: merge refuses without). UI cases at the variants the diff needs
  (`devtools.py matrix-scope <task> --dir <wt>`: layout / style / new screen = all of `qa.matrix`, else
  `qa.matrixRun.reduced`: tester web + mobile + one locale), run at once (pokey `lib/matrix.py`), its line in `matrix`.
  Failing case = FAIL, never "pre-existing"; `qa.notLocal` stub path = NOT_TESTED_LOCAL, never PASS; a result needs an
  evidence link (`devtools.py evidence`: screenshot, JSON, run output). UI files changed: a UI case;
  needed data: `setup` ids. `--quality-ok "<why>"` (finish, doc) waives, logged.
