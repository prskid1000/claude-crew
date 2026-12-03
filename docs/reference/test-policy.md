# Test policy
Reference behind the [README](../../README.md). One data-driven algorithm to add, keep, tier and remove tests, for any project;
the kit is its first user. Code: `skills/bossy/kitbag_tests.py`; dry run: `kitbag.py tests policy [--project <p>] [--dir <repo>]`.

## Turn on
- `tests.policy.<project>` (settings layers): `on`, `coverage` (adapters below), `results` (result format), `gapTargetPct`.
  Absent or `on: false`: off; the dry run still prints what it would select and flag. Kit default: `tests.policy.kit` on.
- A product repo stays off until the owner says yes (per-test coverage adds CI time; no CI edits before).

## Data
- **Results:** each run of a test group writes one row per group (seconds, each test's pass / fail, the tree) to
  `<state>/kit-tests/history.jsonl` (kit: `tests/kit-tests.ps1` -> `kitbag.py tests record`).
- **Coverage map:** per test, the units it ran (`<file>#<function>`; `#(main)` = top-level code), in
  `<state>/kit-tests/coverage-<project>.json`. Built in the wide runs only (weekly full, idle essential; `KIT_TESTS_COVERAGE=1`
  for an `-Area` run), never per change; a partial run replaces only its groups' tests.
- A kit check = the code run since the previous check (harness `Expect`); a check that only reads an earlier result has no units.

## Adapters (family `test-coverage`, `skills/crafty/parity.json`)
| Name | Code | Capture | Cost |
|---|---|---|---|
| `pwsh` | PowerShell | `tests/harness.ps1`: a line breakpoint on each function's first statement; real child pwsh processes are not traced | ~0.4 s per kit copy, ~40 us per hit |
| `python` | Python | `kitbag.py`: `sys.monitoring` PY_START, once per function | near zero |
| `node` | JS | `NODE_V8_COVERAGE` per check | one JSON per process |
| `jacoco` | JVM | slot: one JaCoCo XML report per test (a session dump per test) | one agent run + one report per test |
| `istanbul` | JS / Jest | slot: one `coverage-final.json` per test file (`jest --coverage` per file) | ~1.5-3x test time |
- Each adapter reads raw files into `(test, file, function)`; the map is the same for all. No map (off, slot not wired): the
  name-based fallback (`{name}Test`, `test_{name}`, `{name}.spec`, ...) selects and flags with the same outcome per file.

## Algorithm
1. **Select:** changed lines -> their innermost function -> the tests whose map holds it, plus the guards naming the file and
   the groups the map never ran (a partial map); a changed function the map lacks (new, or no test ran it): the name / graph
   pick for that file. Over `kitTests.maxAreas`:
   the smallest groups.
2. **Gap check (add):** changed code lines in functions no test runs or names (it, a direct caller or the verb it serves) = uncovered; diff coverage % = the rest; under
   `gapTargetPct` the kit push gate blocks (`COVER-GAP`, lists the functions). New code needs a covering test. `tests audit`
   lists uncovered functions in the files changed most (where to add tests first).
3. **Tier per check:** stable = green over the learned window (`kitTests.stableRuns` runs and `kitTests.stableDays` days,
   rule-data-driven); a young check rides on its group's stable record. A group whose every check is tiered leaves the
   per-change and essential runs for the weekly full run; one failure ends the tier at once. Changed code a stable check
   covers still runs it (step 1).
4. **Remove (owner proposal list, never automatic; `tests audit`):** redundant (units a subset of another test's), dead
   (covers only deleted code), long-stable (green over `kitTests.stableDays`' ceil with no unit only it runs).
5. **Never tiered or removed:** guards: guard areas, guard checks, a check citing an owner or hard rule.

## Metrics
Dashboard Kit health "kit tests min" row tooltip (`tests stats --json` `coverage`): coverage % (functions run / functions known), uncovered changed
lines (the newest impact receipt), removal proposals, time saved (tier seconds per run), checks tiered.
