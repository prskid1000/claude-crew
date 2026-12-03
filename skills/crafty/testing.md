# Tests (crafty Rules > Tests)
Read by devy at steps 2 and 4-5 and revy (kinds mr, kit, config). Any stack; reviewers check them; CI may skip tests, the dev loop guards.

- **Ship:** unit tests for new/changed logic; a regression test per fixed bug (red before, green after); integration/API tests
  for endpoints touched; UI/component tests for screens touched where the stack supports it.
- **Shape:** arrange / act / assert; one behaviour per test; names `should_<behaviour>_when_<condition>` (or the repo's style);
  no sleeps or real clocks (fixed clock); no shared mutable state; deterministic builders / fixtures; mocks only at
  boundaries; no network unless tagged integration. Every assertion runs: a list is asserted non-empty before a loop over
  it; a success test calls the endpoint and never branches on an error status; a placeholder is a listed coverage gap,
  never counted. Shared env or tenant: unique ids from one helper (no random, no real clock); assert only records the
  test made; settings and cleanup in before/after hooks registered before the mutation; cleanup accepts 2xx/404 only,
  the MR lists leftovers.
- **Place:** next to the repo's existing tests (its convention wins; `crafty.ps1 stack` shows the runner; a web project without a
  unit-test target: `skills/crafty/spec.mjs` when `tests.fallbackRunner` is `spec`; `kit.local.json` `tests.<stack>.testFor` maps a source name to its test names for
  `-Touched`). node-spec cannot bundle code needing framework DI or a linker (forms, router, store, injectable services):
  move the logic into a pure helper the component calls, spec that helper (never a local copy), list the wiring as a live check.
- **Run:** `check -Step test -Tests <new tests> -Touched` once, after all code is written, before the push; never `-AllTests`
  (guard rule-full-near: a person runs whole suites). Each testing goal names its test or manual check. E2E: only `check -Step e2e`
  (the diff's specs, each with its reason, for the goals doc; none = e2e NOT_TESTED).

## Impact map (crafty step 2, BEFORE any edit; `wt commit` refuses a task branch's code commit without it)
`impact` in the cases spec (templates.md "Test cases"; a one-line fix: a short map); revy checks the diff touches or excludes each item:
- `logic`: the existing logic you change and why it is so: `git log -L` / blame of the touched lines, the tests that state it
  (disabled ones too: a disabled test that expects the behaviour is the spec).
- `callers`: callers and consumers of each changed function, endpoint, DTO field and column (grep / LSP in every repo: web, app,
  services, AI tools).
- `renders`: `[{item, result}]`: every screen, record type and state that renders or uses it (sibling screens, other record
  types, empty / deleted / flagged states); `result` = case id + PASS, or `excluded: <why>` (finish refuses an open one).
- `path`: the tester's end-to-end path (UI -> API -> DB / AI -> UI), cross-repo, run end to end once.
- Seed shaped like staging: read-only staging queries (counts, nulls, flags, deleted rows, volume; never rows copied out) set
  `data`; never assume a flag or field value.

## Preflight (staging-shaped data, `qa.preflight` set; owner 2026-11-26; a gap refuses finish, a non-Draft `mr` and `merge`)
`preflight` in the cases spec, all four lists (`[]` = the change has none):
`{"queries": [{id, sql, table, scanOk}], "fields": [{table, column, values, nullOk}], "envKeys": [], "calls": [{id, call, allow}]}`:
each new or changed query as one SELECT with literal values, no `?` (an UPDATE / DELETE: the SELECT of its WHERE), each field the change reads or branches
on (`values`: the ones it handles), each env key it reads, each web call with the roles that may make it (`<METHOD> <path>`;
every `qa.preflight.roles` role is checked against `allow`). A later `cases add` joins the lists (`"_del": true` removes an
entry, `--replace` starts over); a task open when `qa.preflight` is first set declares it too.
1. `devtools.py proof <task> --preflight`: the checks to run (EXPLAIN + row count per query, a NULL and a value scan per field,
   each env key by name, each call x role; `--json`: the result skeleton).
2. Run each read-only on `qa.preflight.env` with `.tool`, on the largest tenant (`.tenantSql`); save `{"env", "tenant", "results":
   {"<id>": <rows> | {present, source} | {status} | {allowed, source} | {error}}}` in your evidence folder. Never a write, a
   secret's value or rows copied out.
3. `devtools.py proof <task> --preflight <results.json>`: checks the file, records the run. Gaps: a missing, failed or unreadable
   check, a status that is no 2xx / 401 / 403, a full
   scan of a table over `.maxScanRows` (`scanOk: <why>`), NULL rows (`nullOk: <case id>`), a value `values` lacks, an env key not
   set, a role allowed or denied against `allow`; a changed `preflight` needs a new run (merge: `--override "<why>"`, logged).

## Proof (`devtools.py proof <task>`; finish and a non-Draft `mr` refuse a gap)
Each check carries `channel`: `ui` (a person sees it on a screen) · `api` · `job` (no UI trigger) · `ai` (model output).
- **ui:** a PASS case with a screenshot, video or trace of the human doc's exact steps at the testers' screen (`browser.mjs
  testerScreen()`, `qa.testerViewport`; `mobile: true`: the mobile one, a phone lane `viewport=device:<lane>`), the app's global
  widgets on (chat, banners, help) and `hitTest()` on each control touched: `cases result <task> <id> PASS <shot>=<link>
  viewport=1366x768 hit=PASS`; a task with MRs in 2+ repos: one lane runs every branch through it, `repos=<a>,<b>` (owner
  2026-11-26). API JSON, a stub or NOT_TESTED_LOCAL proves no ui goal; not runnable locally: `preverify` = the
  staging run's evidence link, or `waiver` = the owner's decision id.
- **ai:** a deterministic guard in code (validates the output or plan: create-only plans, a cancel needs a reason, ids owned),
  its unit test in `guard`, plus the goal's declared `passRate` (`"4/5"`: k of n real model runs pass; owner 2026-11-26,
  dec-came-back C): the pass rate = n real model runs on a lane before merge, `cases result <task> <id> PASS
  runs=<passed>/<runs>` (runs >= n, the share >= k/n). `qa.aiWaiver` (the owner's decision id) waives the runs while the doc's `env` runs no
  `services[].aiStack` service; once it does, they are due.
- **Failure paths:** at least one negative or edge case (what a tester tries: invalid input, a denial, empty data); not
  runnable locally: the case's `waiver` = the owner's decision id (no Evidence; the doc prints "waived by <id>").
  `testing.missingValueCase: on`: one run case has `missing: true` (an optional value left out, its fallback proven), else the
  goals doc's `missingValue` says `n/a: <why>`.
- **Local loop in a /buildy wave** (devy step 5): lease ONLY the services your items declare (brief "Services") with
  -Session <board token>; rounds until 0 open bugs and every goal PASS (a qa.notLocal path: NOT_TESTED_LOCAL naming the
  stub, passed for api / job goals; a ui goal needs `preverify` or `waiver`), each republishing the AI doc with its Rounds
  row (crafty step 4). A down container engine is no gap: `crafty.ps1 runtime use -Name docker` starts it; `NOT RUN ...
  left to CI` is no pass: a container test your brief or decision names runs with `-Force`. ENV GAP (engine start failed
  or the owner's click timed out, empty local index, a model limit; no ENV-FIX closes it): its tests run in the MR
  pipeline: NOT_TESTED_LOCAL + pipeline link in the AI doc; localTest FAIL + envGap true (merged on green CI). A product
  failure: envGap false.

## Test cases (the gates judge the rendered text)
- `checks` = the human doc (`| # | UI steps | Expected on screen | Screenshot | Extra evidence | Result |`), POSITIVE only, from
  the request (task, acceptance, stated qualities), never the code; driven from the UI (owner 2026-11-20): what a person clicks
  or types and sees, a backend change through the UI action that triggers it, no endpoints, payloads or code names (refused); a
  screenshot per check, request / response JSON only from that action (network or app log) as extra; Screenshot / Extra
  evidence / Result empty (an env run fills them: pokey finalize or a person, a dated "<env> run" section).
- `cases` = every positive, negative, edge and regression case (invalid input, role denials, boundaries, empty data,
  concurrency, nearby features, impact edges), each human check run by a case naming it (`check`); a bug fix: a `repro` case
  (`process.gates.bugFix` `builtin:reproRow`: merge refuses without); UI cases at the variants the diff needs (`devtools.py
  matrix-scope <task> --dir <wt>`: layout / style / a new screen = all of `qa.matrix`, else `qa.matrixRun.reduced`: tester web
  + mobile + one locale), run at once (pokey `matrix.mjs`), its line in `matrix`; a
  failing case is FAIL, never "pre-existing"; a `qa.notLocal` stub path NOT_TESTED_LOCAL, never PASS; a result needs an
  evidence link (screenshot, request / response JSON, run output: `devtools.py evidence`).

## Briefy: new tasks, data task
**Tasks** (new ones only): `crafty.ps1 tracker create -Spec <json>` each (fill `task` with `kitbag.py doc fill`; schema:
`doc schema task`; items = its item table rows, `desc` = Title plus ports; links = full URLs, never a local
path); 2+ related: the parent ask first, the rest with its `parent` (another list: an Items link); flat ones:
`tracker group -Parent <p> -Tasks <ids>`; the item table `items.md` (`ID | Area | Title`, optional Sev, Ports) beside
the brief with `{ agents: [{ id: <Area>, task }] }` in a `.json`, then `bossy.ps1 track rollup -Task <parent> -From
<brief dir>` (Items checklists, delivery section) and `crafty.ps1 tracker order <parent> -Apply <brief>.order.json`
(waits-on links + wave-<n> tags; titles stay clean).
**Data `task`** = the tracker task the areas build (`agents[].task` when they differ): 2+ areas on one task get a subtask each
at launch (`AREA TASK` lines); one item, one area or a bug under a bug: the task itself, no subtask (`tracker create` answers
`reused`; `-Force` only for a split the owner asked for).
