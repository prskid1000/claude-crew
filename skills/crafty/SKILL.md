---
name: crafty
description: "Load when: you write, fix, test or ship code in a repo of this workspace: as devy from a brief, or directly for one small change. Not when: you coordinate several agents -> bossy; you test deployed work on a test env -> pokey; you audit code without changing it or review someone's MRs -> revy agent."
---

**Load when:** the description above.
**Not when:** the description; also local env admin -> `envy`.
**Hands off to:** `envy` (steps 2, 5), coordinator (merge, deploy), testers via human testing doc (step 6).
**Files** (every file in this folder; read or run each only at its step):

| File | Read / run at |
|---|---|
| `references/templates.md` | "Writing standards" whenever you write; steps 4 and 6, D1 |
| `references/testing.md` | steps 2, 4-5 (impact map, proof per channel, local loop, tests) |
| `references/ship.md` | steps 6-9 (MR, docs, tracker, merge, deploy batch) |
| `crafty.py` (`lib/*.py`) | steps 1-5, CI wait (`pipes`), the PreToolUse hook (`guard`) |
| `guard_client.py`, `guard_context.py`, `guard_server.py`, `kit_config.py`, `../_kit/*.py`, `adapters/*` | loaded by kit scripts (SETUP.md "Wiring"); never by hand |
| `lint_changed.py` | PostToolUse hook (lint on your changed lines), precheck LINT; never by hand |
| `devtools.py` (parts `devtools_merge.py`, `devtools_publish.py`, `devtools_render.py`, `devtools_selftest.py`) | steps 6-7, rebase conflicts (`keepboth`) |
| `spec.py`, `spec.mjs` | step 4: `check -Step test` runs them (node) for a web project with no unit-test target (ref-ok: stays JS) |
| `borrowed_pytest.py`, `no-canvas.js`, `ts-errors.js` | step 4: `check` runs them: pytest-style files in a venv without pytest; jsdom with an unbuilt canvas (ref-ok: preloaded by node); the type errors the merge base had |
| `<kit>/skills/revy/references/module-audit.md`, `<kit>/skills/revy/references/kinds.md` | `revy` kind module (`devtools.py findings`); kinds mr, doc, qa, plan, dispute |
| `kit.example.json`, `references/configuration.md`, `references/settings-keys.md` | setup (`bossy.py setup -WriteLocal`), bossy E14 ("Rule examples"); a key: `kitbag.py settings explain <key>`; a group's keys: Grep settings-keys.md; `_paths`: state paths |
| `parity.json` | a new adapter verb (kit-admin.md "Parity"; `kitbag.py parity`) |
| `vocab.json` | built-in defaults (statuses, tracker vendor ids and links, testing docs); config overrides them |

## Steps (every devy; your brief wins where it differs)
Start, budget, handoff, stop: skills/crew/SKILL.md; the order of steps today: the `FLOW` line of step 0.
```bash
D=<kit>/kitlib/crafty/crafty.py; O=<kit>/kitlib/bossy/bossy.py; P=<kit>/kitlib/crafty/devtools.py
python -X utf8 <kit>/kitlib/bossy/kitbag.py note inject --role crafty --phase <code|local|ship: your PHASE> --project <repos>   # 0. notes (no PHASE: no --phase)
python -X utf8 $D prior -Task <id> -Repo <repo>   # 0. FOUND: stop, tell the coordinator
python -X utf8 $O board join -Type <role> -Run <run> -Area "<area>" -Items "<ids>" -Claims <worktrees> -Contracts <brief>.contracts.md
python -X utf8 $D tracker status <task> inProgress
python -X utf8 $D wt lease -Repo <repo> -Task <task> -Agent <id> [-Target <t>] [-Scope '<globs>']; python -X utf8 $D wt sync -Dir <wt>   # 1. spec (steps.dev.spec; ROUTER): missing -> ask; pool slot <wt> = "worktree:"
#   2. INVESTIGATE (budget.investigateMinutes) before editing: testing.md "Impact map"; a bug: REPRODUCE locally first
#      (envy "Debug locally", case `repro`, steps.dev.gate.bugFix; fixed on the deployed branch -> stop, report);
#      `cases add` the map (wt commit refuses code without it)
#   3. CODE (Rules > Scope; a choice the task did not make -> D1). Test-first (`steps.dev.tests`; the prompt or a step-0 note
#      names it): the failing tests and goals cases before product code, each run red with its FAIL recorded (`cases result
#      <task> <case> FAIL <log>`), then code to green, then refactor; custom phases: step-0 notes
#   4. CASES SPEC first (templates.md "Test cases"): human checks from the request (never the code), UI-driven;
#      `devtools.py cases add <task> cases.json`; automated tests (testing.md)
python -X utf8 $D check -Dir <wt>/<module>   # all code first, then: compile, typecheck, lint
python -X utf8 $D check -Dir <wt>/<module> -Step test -Tests "<names>" -Touched   # targeted + every test of the touched files
python -X utf8 $D check -Dir <wt>/<module> -Step migrations   # migrations touched: ISSUES 0
python -X utf8 $D wt commit -Dir <wt> -Spec mr.json   # hooks run
#   5. LOCAL TEST LOOP (steps.dev.local; envy SKILL.md "Local testing", testing.md "Local loop"): each goal on its channel
#      (`devtools.py proof <task>` = 0 gaps); a failed goal or bug (yours, checky's) -> 3 (max 3 rounds, then FAIL +
#      failing goals); never BLOCKED for an env reason (D2); NOTICE "deploy of <svc> starting" -> pause checks until
#      "deploy done", re-run; 0 bugs, every goal met -> release -> 6
python -X utf8 $D checkpoint -Agent <id> -Run <run> -Step loop -Item <task> -Dir <wt> -Evidence "round <n> PASS"
#   6-9. ship (MR, docs, merge, deploy batch, leave): ship.md
```
- D1. **Decision pause** (skills/crew/SKILL.md "Decision pauses"; design, data handling, migration strategy, UX):
  `python -X utf8 $O decide ask -Run <run> -Agent <id> -Item <item> -Question "<q>" -Options "A: <label> — <why>" "B: .."
  -Recommend <A|B> -Context "<today, why>" -Contracts <brief>.contracts.md` (`-Fyi`: no wait); `needsDecision`; the answer
  lands in the contracts file (`decide wait -Id <id>`). NO-WORD (`decide check`): wait or build only the brief text, never
  an open option. A standing rule fits (`decide rules`): `-Rule <id> -Gate <its [gate]>` answers it, logged.
- D2. **ENV-FIX** (envy "Unblock yourself"): stop THAT item (`needsEnvFix`), continue the others. `localTest` BLOCKED only
  for an owner decision or a remote-only dependency (`blockedKind`, `blockedReason`); a waived local loop (answered waiver
  word) is NONE + `decisionId`, never BLOCKED.
- D3. **Deferred** person's step, no code: `kind: people` (holds no promotion).
- No `localEnv` for your repo: step 5 = automated tests only; "local env: none" in MR and report. `repos[].localTest`
  `required` (default): merge waits for a person's word (`localTest.decisionId`); `optional` / `none`: your step-0 note.

## Rules
- **Board** (join and leave: skills/crew/SKILL.md "Start"): `beat -Session <t> -Status "<doing>"` before builds and pushes;
  `check -Worktree <wt> -Session <t>` before each commit (claims it, cleanup keeps it; another writer -> stop, tell the
  coordinator); DUPLICATE -> write nothing.
- **Worktrees:** a fixed pool per repo: `wt lease` one per repo and branch (all busy:
  queues); `wt release -Agent <id>` when done (uncommitted work -> WIP commit, or the patch file `wt lease -Branch`
  prints). Fix round, resume, handoff: lease the work's branch (not `wip/`, never shared),
  use the printed path. `wt new` only for env, deploy merge,
  kit. Deps-differ warning -> `-LinkFrom <target checkout>`.
  Worktrees link the `repos[].linkFromByTarget` stores, never copy or install (configuration.md "Dependency stores").
- **Gate:** every build and test runs through `crafty.py check` (or `gate -Cmd "<cmd>"`, the memory gate); waits and kills
  are normal; run it in the foreground (no stdin read); past 3 min it goes on in the background: crew "Waits".
  Still queued when you must stop: push, Draft MR `Not run: <gate>`, report NOT_MERGED.
  No dev servers by hand; at most one headless browser; Docker / WSL / VMs: `crafty.py runtime use -Name
  <r>` first, `release` when done.
- **Builds** (75-450 MB each; WATCH past `gate.buildsPerHour`): changed module and named tests only (`-Tests`, `-Touched`);
  no `-Step build` (the env builds its own); review fixes in one rebuild; a flaky test rerun alone; docs and MR text need
  none (`-Force` reruns unchanged sources).
- **Tests:** testing.md (ship, shape, place, run; reviewers check them).
- **Commits:** subject per `commitStyle` (default Conventional Commits) + any attribution trailer your harness or org asks
  for; `wt commit` only; never type a hook's marker or change shared git config.
- **Checkpoint** at each step boundary: `python -X utf8 $D checkpoint -Agent <id> -Run <run> -Step
  <worktree|commit|goals|loop|mr|review|ci|doc|tracker|merge> -Evidence "<sha|url|result>" -Dir <wt> [-NoPush]`
  (`-NoPush`: a brief with no pushes, no wip snapshot); WIP commit (`chore(wip): <step>`) after steps 1-5. CHECKPOINT on
  join: verify done steps, never redo them, keep an uncommitted diff. Gate line `stopped by the kit: STOP`: end your
  turn, never a fix round.
- **Big modules** too big to read: spawn `rechy` (kind question: the question, the paths, "facts only, <= 30 lines":
  `file:line`, signatures, callers).
- **Scope:** your items, in the brief's area `paths` (`wt commit`, `mr`, `merge` refuse others unless the owner's `decide
  record -Gate scope` id, `-ScopeOk`); additive (optional fields, new params, flags); never remove features or inputs; DTOs
  not entities in APIs; foreign files: listed one-line hooks in `paths`; brief decisions final, a NEW one -> D1.
- **Shared code** (helper, hook, service, formatter, validator, default, global style): every caller in the impact map and
  the MR; overrides opt-in; formatters keyed by field; a round-trip test. A fix on one path fixes every path that writes,
  serves or proxies the same data (siblings, other products, render paths) in the same MR; an API status-code change
  drops stale known-bug blocks in its API / e2e specs.
- **Text files:** pass file paths (MR, commit, test docs: specs). A code comment is one line that says why; no code in tracker
  or MR text: `crafty.py tracker attach`, linked.
- **Migrations** (any tool): only your assigned range; never edit a merged migration; a down / rollback per change;
  append-only changelog conflicts: `python devtools.py keepboth <file>`; before every push `check -Step migrations` = exit 0
  (exit 5 = UNRUN: say so in the MR). Local DB drift: an ENV-FIX (envy Rules).
- **Evidence:** pokey SKILL.md "Evidence"; never production; 404/405 on an endpoint that exists on the target branch =
  stale deploy, not a code bug.
- **Ship, Tracker, Publish:** ship.md; read `<brief>.contracts.md` and the brief from your last line seen (offset)
  before the local loop and every push.

- **Git:** `wt sync` before edits, push and merge; no `git stash`, `--no-verify` or installs into linked `node_modules` /
  `.venv`; merge on green, producers first.
- **CLIs:** check auth first, never log in headlessly (`glab auth status` / `gh auth status`; tracker: only `crafty.py
  tracker`, check with `tracker view <id>`); Windows shims via `shutil.which()`. More: SETUP.md "Org layer".

A guard hook block names the right command.
