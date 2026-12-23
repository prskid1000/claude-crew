# Changing the kit
Sections: L7-21 Parts · L23-43 Hard rules · L45-66 Shapes · L68-75 Before every push · L77-82 Dashboard · L84-89 kitty steps 1-3 ·
  L91-93 Kind env · L95-99 kitty step 7 · L101-106 kitty steps 5-6 · L108-114 Flows to trace · L116-128 Audit report

Read by `kitty` (step 0), `revy` (kind kit); `[CODE]`: its lint code.

## Parts
Add, rename or remove a part with the scaffold (`kitbag.py new | rename | remove <kind> <name>`, `new adr <title>`: template,
manifest, Router / Events rows, test stub; lint TODO-STUB refuses unfilled ones); then `tools --write`, lint 0, tests. A
vendor adapter sits in `kitlib/<skill>/adapters/`, runs only when config selects it.
- **Registry** [MANIFEST, OLD-NAME]: `_manifest` holds every agent, skill, workflow, Router / Events row and cap; doc tables,
  Character blocks and tools lines are generated from it; `renamed` lists old names (owner-kept: `aliases`). New step label / kind
  [RUNON]: `workflows.<w>.units`.
- **Parity** [PARITY] (Claude Code only): a kit feature works on every adapter of its family
  (native, or a documented fallback, same outcome); done once `kitbag.py parity` passes. `parity.json`: new verb in
  `verbs` / `fallback`; gaps only `n/a: <doc link> <why>`. `kitbag.py new adapter <kind> <name>` (`command`: a CLI per verb).
- **Renames**: no forwarders or old-name stand-ins; outside callers of a renamed path or name (settings, scheduled tasks,
  notes, local files) get the exact edit as a report coordinator step.
- **Formats** [SCHEMA, AGENT-TYPE]: SKILL.md and subagent front matter + the Character shape, JSON-Schema checked; every
  workflow `agent()` names a crew agentType.
- **Versions**: SemVer from Conventional Commits (`kitbag.py release`).

## Hard rules
- **Doc and plumbing file caps** (`_manifest.caps`) [FILE-CAP, PLUMBING-CAP]: docs = tracked `.md` files; plumbing =
  LICENSE, .gitignore, .gitattributes, .githooks/*, .github/*, settings.json. Templates fold into a SKILL.md, an agent or
  crafty `templates.md`; tests mirror `kitlib` (conftest.py header) [NAME-TESTPREFIX].
- **Token budgets** (bytes / 4): a role's start (always-loaded, agent file, skill or the parts Load first names + top 40
  lines, real `note inject`; `budget [--modes]`) [START-BUDGET, 12000; main: 9000 chars]; per file [BUDGET]; notes [NOTE-SCHEMA, NOTE-CAP,
  NOTE-CONFLICT]; mode text: `--when` notes, ROUTER `when` blocks [MODE-UNTAGGED, MODE-TAG].
  Over: `kitbag.py forget` first (least valuable items anywhere; never hard rules, owner decisions, guards; features only
  on the owner's yes), then trim (dense prose, dedupe, no golf) or move detail behind a pointer.
- **Progressive loading** [ORPHAN-DOC, SCRIPT-READ, SECTION-MAP, HEADER-TYPE]: a doc outside the start set is named in the
  Files index of the skill whose step reads it; scripts are run, never named to read. 80+ lines: a
  generated `Sections: L<start>-<end>` map up top (`SEC_GEN`, else a `SEC_SKIP` reason; `sec_files`).
- **Reached from the root** [REACH-NONE, REACH-MENTION]: CLAUDE.md -> ROUTER.md -> skill / workflow / agent -> its Files
  row; mentions do not count; every edge has its reason.
- **Generic** [ORG-TERM, RETIRED-WORD]: no org, product, tenant, host, id, person, local path or assumed stack; org values,
  rules, roles, org and project notes -> the org layer (SETUP.md "Org layer") [NOTE-ORG]; a person's -> `*.local.*`, user notes.
- **Neutral** [ARCH-*, `lint-vocab.json`]: defaults off / none; vendor calls in `adapters/`; Windows calls checked. A changed
  default = a `kitbag.py migrate` LEGACY_DEFAULTS row.
- **Tests** (note rule-tests-only): one behaviour, one case; code-level logic only (a page: `ui-check`);
  `--set essential` = safety gates + core flows; policy: crafty testing.md "Test policy". A checkable prose rule gets its
  check (crafty ship.md "Checks").

## Shapes
- **Script** [SCRIPT-HEADER, PS-VERSION, RUNTIME-RAW, RUNTIME-MAP, DESKTOP-OPEN, SECTION-MAP, SECTION-UNMAPPED, REFUSED-SHAPE]: one entry
  file per area with verbs; each part opens with `# ---- <name>: <what>` (JS: `// ----`; none: <= 16 top-level
  functions), mapped in `Sections:` (over 600 lines: SECTION-BIG); docstring header: `<file>: <purpose>`,
  usage line, `Verbs:`, `Inputs:` / `Outputs:`, `Sections:`, `Exit codes:` (0 ok · 1 problem, crash, `REFUSED <verb>:
  <why>; <fix>` · 2 usage (compare pins it) · 3 not run: queued, busy · 4+ as listed);
  shared params `-Env -Run -Item -Repo -Dir -Agent -Mr -Text -DryRun -Json -Quiet`; a failed
  call is UNKNOWN; paths via `kit_path` / `rp()`; `encoding='utf-8'`, `shutil.which` for shims, bounded calls; no desktop
  opens without `--open`. State writes: temp + rename, or append-only; a lease, gate slot or board row keeps pid +
  its start time (a reused pid holds nothing).
- **Skill** [SKILL-DESC, SKILL-BLOCK, SKILL-NAME, FILES-*]: `name` = folder; `description: "Load when: ... Not when: ... ->
  <sibling>."`; blocks Load when, Not when, Hands off to, Files (each with its step), steps, Rules.
- **Agent** [AGENT-SPAWN, AGENT-SKILL, AGENT-BLOCK, TOOLS-SCOPE]: description with "Spawned by", "Precondition", "Not for";
  `tools` = `_manifest` allowlist; body = the `new agent` stub; the shared rest: skills/crew/SKILL.md (`skills: crew`).
  Start docs [FLOW-LITERAL, DUP-FACT]: no flow chain or key value, a fact in one file.
- **Workflow** [WF-WHEN, WF-CLOCK, WF-CRLF, WF-TDZ]: `whenToUse` = its router row; every arg in the header; no clock calls; LF;
  plan + config `budget` gate; ends with Learn + cleanup; checks: `node --check`, `cost --steps`. Models:
  the workflow's `MT`; `agents[].model`, `items[].model` win.
- **Rule**: always-loaded only if a short hard rule; else `paths:` front matter (configuration.md "Rule examples").
- **Text** [PROSE]: a row in templates.md "Writing standards" per artefact type.
- **Config key** [CONFIG-UNDOC, SET-KEYS]: optional, a `kit.example.json` sample, a `settings-keys.md` row.
- **Hook**: `python -X utf8` exec form, SessionStart < 2 s, slow work async.

## Before every push
- `agents/kitty.md` step 8; wide runs: idle sweeps only (`kitTests.fullEveryDays`; owner ask: coordinator `kit_tests.py --ask-full`).
- Before vs after: live clone vs `<wt>`, never a kit copy (cleanup drops them in 24 h).
- pre-commit regenerates staged `Sections:` maps and Character / tools lines, blocks on lint (`flow: <reason>`:
  deliberate); pre-push: org terms, local files.
- Impact gate (`kit/*`): each committed file in a `flow --impact[-diff]` receipt; push to main: its areas green on the tree.
- `main`: fast-forward only (guard; host protection: `bossy.py setup`, `health`).
  Landing queue (`bossy.py land`): one `kit/*` branch at a time (pre-push enforces).

## Dashboard (`kitbag_serve.py`, `lib/dash_live.py`)
- Served at `127.0.0.1:<dashboard.port>`, always up (only `tick.py` stops it); a changing POST is signed;
  no section value computed in the server [SERVE-SECTION]; files written only when their bytes change.
- Live: a tab holds `GET /events` (SSE, ping `dashboard.keepAliveSec`).
- Layout: each fact once, no empty group, in the owner's action order; flags one table, ACT first; short
  items in the one grid (`.cg`); 4.5:1 contrast in both themes; no parity panel; no request leaves the machine; every value HTML-escaped.

## kitty steps 1-3 (`$A` = `python -X utf8 <wt>/kitlib/bossy/kitbag.py audit`; kinds setup / recover: `SETUP.md` first)
1. **Setup:** `bossy.py setup -Check` first: the MISSING layers in order, safe ones run, the owner asked only for MANUAL
   rows (a new check: an id in lib/setup_check.py and SETUP.md). `$A setup` (CLIs and auth: check only); `$A setup --fix`
   runs `bossy.py setup` (idempotent).
2. **Missing config:** `$A config`; `--fill` rewrites legacy calls (never copies defaults). Org values = ASK lines `<file> <key>: why` (AGENTS.md "Secrets"), never guessed.
3. **Recover:** `$A recover`; `--fix` only when nothing runs; unmerged work: listed with its exact command, never deleted.

## Kind env
Read `<kit>/skills/envy/SKILL.md` Rules (owner verbs), `skills/envy/references/reference.md` (Config, Lanes); phone lanes:
`skills/phoney/SKILL.md` L2-L4.

## kitty step 7 (audit)
`$O learn -Stats`, `-Show -Last 300`, `kitbag.py note list --retired`, the newest `<runtime>/logs/retros/*.md`,
`bossy.py audit -Since 7d`, `kitbag.py faults`; a retired note seen again = a regression finding. Each pattern -> a kit fix
when a script, guard, check or default can prevent it (`learn -Skill <s> -Fixed '<signal>' -Ref <sha>`, `note retire <id>
--why "fixed in kit <sha>"`), else `note save` with the reason.

## kitty steps 5-6 (audit; build / fix / docs: on what you change)
5. **Generic & agnostic:** `kitbag.py lint --org-terms <kit>/skills/crafty/kit.local.json` = 0 ORG-TERM; each hard-coded org
   value ("Generic" above) -> config key with default, org value in report additions.
6. **Consistency:** Files indexes vs disk; documented config keys vs script keys; manifest vs agents, skills, workflows,
   Router and Events; DESKTOP-OPEN, reach from root, budgets (`kitbag.py budget`), script headers, parity
   (`kitbag.py parity`). Writing: lint PROSE for kit files; `kitbag.py prose --kind <kind> <file>` on sample artefacts.

## Flows to trace (kitty step 4)
| Flow | Hops |
|---|---|
| dev | Router -> bossy -> `buildy.js` (build + local loop, decisions, review, fix, ci, ship, track, deploy batch, learn) -> `devy` -> `revy` -> crafty (`crafty.py wt/check/gate/stack`, `devtools.py mr/doc/merge`) -> local env -> `bossy.py track`, `deploy` |
| test-only | Router -> `testy.js` (prepare, load-run, test, audit, verify, close) -> `checky` lead / test / verify -> `pokey.py seat/deployed/api/finalize` -> result rule -> `bossy.py supervise` (failedTesting, QA findings Items, [Bug]) -> bugfix /buildy |
| coordinator | server: `bossy.py supervise -Collect` -> board, track, decide, recover, report, cleanup, fixes; `-Brief` reads it |
| kit | `settings.json` hooks (`crafty.py guard`, `bossy.py health/guard-sendmessage`, `bossy.py cleanup -IfDue`), `.githooks`, `kitbag.py lint/flow`, `kitty` -> `revy` -> push main |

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
