# Changing the kit
Read by `kitty` at step 0 and by `revy` (kind kit); `[CODE]` = the lint code that enforces a rule.

## Parts
Add, rename or remove a part with the scaffold (`kitbag.py new | rename | remove <kind> <name>`, `new adr <title>`: template,
manifest, Router / Events rows, test stub; lint TODO-STUB refuses unfilled ones); then `tools --write`, lint 0, tests. A
vendor adapter sits in its skill's `adapters/`, runs only when config selects it.
- **Registry** [MANIFEST, OLD-NAME]: `_manifest` holds every agent, skill, workflow, Router / Events row and cap; doc tables,
  Character blocks and tools lines are generated from it; `renamed` lists old names (no aliases). New step label / kind
  [RUNON]: `workflows.<w>.units`.
- **Parity** [PARITY] (owner 2026-11-24; Claude Code only, 2026-11-27): a kit feature works on every adapter of its family
  (native, or a documented fallback, same outcome); done when `kitbag.py parity [next]` passes. `parity.json`: new verb in
  `verbs` / `fallback`, a sibling lacking it in `gaps`. `kitbag.py new adapter <kind> <name>` (`command`: a CLI per verb).
- **Renames**: no forwarders or old-name stand-ins; outside callers of a renamed path or name (settings, scheduled tasks,
  notes, local files) get the exact edit as a coordinator step in the report.
- **Formats** [SCHEMA, AGENT-TYPE]: SKILL.md and subagent front matter + the Character shape, JSON-Schema checked; every
  workflow `agent()` names a crew agentType.
- **Versions**: SemVer tags from Conventional Commits (`kitbag.py release`; no CHANGELOG). **Decisions**: ADR lines in
  LESSONS.md "Decisions".
- Every addition: front matter, manifest entry, reachability edge, test, flow node, docs row; lint refuses a half-added part.

## Hard rules
- **Doc and plumbing file caps** (`_manifest.caps`) [FILE-CAP, PLUMBING-CAP]: docs = tracked `.md` files; plumbing =
  LICENSE, .gitignore, .gitattributes, .githooks/*, .github/*, settings.json. Templates fold into a SKILL.md, an agent or
  `skills/crafty/templates.md`; tests in `tests/py/<area>/test_<name>.py` (fixtures: `tests/py/conftest.py`).
- **Token budgets** (UTF-8 bytes / 4): a role's start load (always-loaded + its agent file, skill and lessons)
  [START-BUDGET, 12000], each file by type [BUDGET] (kitbag `BUDGETS`, `kitbag.py budget`; LESSONS.md: 40 lines per skill).
  Over (forget on cap): `kitbag.py forget` first (least valuable items anywhere; never hard rules, owner decisions, guards;
  features only on the owner's yes), then trim (dense prose, dedupe, no golf) or move detail behind a pointer.
- **Progressive loading** [ORPHAN-DOC, SCRIPT-READ]: a doc outside the start set is named in the Files index of the skill
  whose step reads it; scripts are run (header prints usage), never named as text to read.
- **Reached from the root** [REACH-NONE, REACH-MENTION]: CLAUDE.md -> ROUTER.md -> skill / workflow / agent -> its Files
  row; mentions do not count; every edge has its reason.
- **Generic** [ORG-TERM, RETIRED-WORD]: no org, product, tenant, host, id, person, local path or assumed stack; org values,
  rules, roles, lessons -> the org layer (SETUP.md "Org layer") [LESSONS-ORG]; a person's -> `*.local.*`.
- **Neutral** [ARCH-*, `lint-vocab.json`]: defaults off / none; vendor calls in `adapters/`; Windows calls checked. A changed
  default = a `kitbag.py migrate` LEGACY_DEFAULTS row.
- **Tests** (owner 2026-12-01, rule-tests-only): one behaviour, one case; code-level logic only (a page: `ui-check`);
  `-Set essential` = safety gates + core flows; policy: crafty testing.md "Test policy". A prose rule gets a check (owner
  2026-12-03; crafty ship.md "Checks").

## Shapes
- **Script** [SCRIPT-HEADER, PS-VERSION, RUNTIME-RAW, RUNTIME-MAP, DESKTOP-OPEN, SECTION-MAP, SECTION-UNMAPPED]: one entry
  file per area with verbs; over ~2,000 tokens each part opens with `# ---- <name>: <what>` (`// ----` in JS), mapped in the
  `Sections:` line (`kitbag.py sections --fix`; a section over 600 lines: SECTION-BIG); docstring header: `<file>: <purpose>`,
  usage line, `Verbs:`, `Inputs:` / `Outputs:`, `Sections:` and `Exit codes:`
  (0 ok · 1 problem · 2 usage); shared params `-Env -Run -Item -Repo -Dir -Agent -Mr -Text -DryRun -Json -Quiet`; a failed
  call is UNKNOWN; paths via `Get-KitPath` / `kit_path` / `kitPath` / `rp()`; bounded network calls; no desktop opens
  without `--open` / `-Open`.
- **Skill** [SKILL-DESC, SKILL-BLOCK, FILES-*]: `description: "Load when: ... Not when: ... -> <sibling>."`; blocks Load
  when, Not when, Hands off to, Files (each file with its step), steps, Rules, Learn.
- **Agent** [AGENT-SPAWN, AGENT-SKILL, TOOLS-SCOPE]: description with "Spawned by", "Precondition", "Not for"; `tools`: the
  `_manifest` allowlist; body: Character, Kind, Load first, non-negotiables (+ Budget), `STEP:` rule, report,
  self-improvement.
- **Workflow** [WF-WHEN, WF-CLOCK, WF-CRLF]: `whenToUse` = its router row; every arg in the header; no clock calls; LF;
  plan + budget gate (config `budget`); ends with Learn + cleanup; check with `node --check` and `cost --steps`. Models
  (`MODELS`, owner 2026-11-26; `agents[].model` / `items[].model` win): build, fix, docs, test, debate, complex sonnet;
  review, verify, audit, spike, a stronger retry opus; steps haiku.
- **Rule**: always-loaded only for short hard rules; else `paths:` front matter (crafty ship.md "Rule examples").
- **Text** [PROSE]: a row in templates.md "Writing standards" per artefact type.
- **Config key** [CONFIG-UNDOC]: optional, a `skills/crafty/configuration.md` row, a `kit.example.json` sample.
- **Hook**: `python -X utf8` exec form, SessionStart < 2 s, slow work async.

## Before every push
- `agents/kitty.md` step 8; wide test runs: idle supervise -AutoFix only (full every `kitTests.fullEveryDays`, else
  essential per new tree).
- pre-commit regenerates staged `Sections:` maps and Character / tools lines, blocks on lint (`flow: <reason>`:
  deliberate); pre-push: org terms, local files.
- Impact gate (`kit/*`): each committed file in a `flow --impact[-diff]` receipt; push to main: its areas green on the tree.
- `main` is protected: fast-forward only (guard denies force, delete, move; `bossy.py setup` sets host protection, `health`
  flags it missing). Landing queue (`bossy.py land`): one `kit/*` branch at a time; pre-push blocks an out-of-turn push.

## Dashboard (`kitbag_serve.py`, `lib/dash_live.py`)
- Served at `127.0.0.1:<dashboard.port>`, always up (owner 2026-12-03: only `tick.py` stops it); a changing POST is signed;
  no section value computed in the server [SERVE-SECTION]; files written only when their bytes change.
- Routes: `GET /` (shell), `GET /<file>` (report folder), `/health`, `/api/live` (scripts), `/events`, `POST /api/settings`.
  Add one: `@route(method, '/api/<name>')` on `def h(req, path, body)` -> `(code, type, body)`; a changing POST checks a signed doc;
  a test in `tests/py/supervise/test_supervise_flags.py` "dashboard server".
- Live (owner 2026-12-04): a visible tab holds `GET /events` (server-sent): `/api/live`'s body at once and on each change (folder
  events on `supervise-data/`, a 60 s check), `ping` every `dashboard.keepAliveSeconds` (was `refreshSeconds`; `kitbag.py migrate`).
  A newer section swaps in place, never during a dialog, edit row or typing. Chip `live` / `stale` (no event for 3 pings, or the
  report older than 2 x the longer of `supervise.heartbeatMinutes` and its NEXT) / `new data`. Each tab holds 1 of 6 connections.
- Collector: a server thread while a page is open, event-woken, one gather at a time: sweep data older than
  `dashboard.collectSeconds` -> `supervise -Collect -Brief` (skipped under the memory floor); a Runs source changed or a page
  opened -> `-Collect -Sections runs`, at most once per `dashboard.sectionSeconds`. Its code folder changing restarts it.
- Land train: `land board` (default) boards a green committed branch; one `land conduct` (holder of `kit-land`) cherry-picks
  boarded branches onto `kit/train` (`-After` deps, `-Alone`), reruns red areas, retries a failed one once (FLAKY), bisects, bounces
  the culprit, pushes ff; LANDED / BOUNCED msgs. A leased worktree slot is kept while its session's row beat within `board.rowHours`.
- Owner layout rules (2026-11-13..24): each number once, in the order the owner acts on; flags one table, ACT first; short
  items in the one grid (`.cg`); 4.5:1 contrast in both themes; no parity panel; no request leaves the machine.

## kitty steps 1-3 (`$A` = `python -X utf8 <wt>/skills/bossy/kitbag.py audit`)
1. **Setup:** `setup -Check` first (SETUP.md; a new check: an id in lib/setup_check.py and SETUP.md). `$A setup` (clone,
   git hooks, `localOnly` excludes, runtime + state folders, clean fast hooks, CLIs and auth: check only). `$A setup --fix`
   runs `bossy.py setup` (idempotent).
2. **Missing config:** `$A config` (local files vs `kit.example.json`, the documented keys and the keys scripts read).
   `--fill` writes only documented defaults (backup next to the file). Org values (hosts, ids, credentials, `orgTerms`) =
   ASK lines `<file> <key>: why`; never guess them, never print or copy a value from a `*.local.*` file.
3. **Recover:** `$A recover` (uncommitted changes, behind/ahead, kit worktrees, merged kit branches, tracked local files,
   launch records of dead runs, stale board entries, orphan worktrees, cleanup dry run, runtime size). `--fix` only when
   step 0 found nothing running; unmerged work is listed with its exact command, never deleted.

## kitty steps 5-6 (audit; build / fix / docs: on what you change)
5. **Generic & agnostic:** `kitbag.py lint --org-terms <kit>/skills/crafty/kit.local.json` = 0 ORG-TERM; no hard-coded
   product, tenant, status, list id, host, path, stack, DB; each such value -> config key with default, org value in report
   additions. Any stack, local env shape, deploy mechanism and tracker works through config.
6. **Consistency:** Files indexes vs disk; documented config keys vs script keys; manifest vs agents, skills, workflows,
   Router and Events; DESKTOP-OPEN, reach from root, budgets (`kitbag.py budget`), script headers, parity
   (`kitbag.py parity`). Writing: lint PROSE for kit files; `kitbag.py prose --kind <kind> <file>` on sample artefacts
   (MR bodies, comments, briefs, testing docs, QA reports).

## Flows to trace (kitty step 4)
| Flow | Hops |
|---|---|
| dev | Router -> bossy -> `buildy.js` (build + local loop, decisions, review, fix, ci, ship, track, deploy batch, learn) -> `devy` -> `revy` -> crafty (`crafty.py wt/check/gate/stack`, `devtools.py mr/doc/merge`) -> local env -> `bossy.py track`, `deploy` |
| test-only | Router -> `testy.js` (prepare, load-run, test, audit, verify, close) -> `checky` lead / test / verify -> `pokey.py seat/deployed/api/finalize` -> result rule -> `bossy.py supervise` (failedTesting, [Bug]) -> bugfix /buildy |
| coordinator | `bossy.py supervise -AutoFix -Brief` -> board, track, decide, launch, recover, outbox, report, cleanup; adapter hooks |
| kit | `settings.json` hooks (`crafty.py guard`, `bossy.py health/guard-sendmessage`, `bossy.py cleanup -IfDue`), `.githooks`, `kitbag.py lint/flow`, `kitty` -> `revy` -> push main |

## Script pitfalls
Python: `encoding='utf-8'`, `shutil.which` for shims, timeouts. JS workflows: no `Date.now()` / `new Date()`, LF only,
every `agentType` a crew literal in the `agent()` call (lint AGENT-TYPE).

## Audit report
Saved to `<runtime>/logs/kitty-audits/<run>.md` (kitty step 9).
```markdown
# Kit audit <run> (<date>, <commit>, branch kit/<run>)
## Result
- <N> fixed (<commits>), <N> proposed, <N> ASK, <N> rejected · lint 0 · tests ok · org terms 0 · docs <n>/<cap> · plumbing <n>/<cap> · max start <n>
## ASK
- `<file> <key>`: <why> (never values)
## Findings
| # | Severity | Where | Problem (evidence) | Status |
|---|---|---|---|---|
## Improvements · kit.local.json additions · Next audit
```
