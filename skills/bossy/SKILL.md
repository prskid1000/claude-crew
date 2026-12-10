---
name: bossy
description: "Load when: you are the main session routed here: launching or supervising /buildy, /testy or /tidy, a coordinator event (workflow finished, supervise flag, stopped agents, decision, a person's deploy <env>, QA results, SessionStart kit line, a restart), or a kit change. Not when: you are a crew agent (devy -> crafty, checky -> pokey); one small change -> crafty, directly."
---

**Load when** (all hold): the main session; the router matched a coordinator, dev-flow, test-only, deploy or kit row.
**Not when:** you are `devy` -> `crafty`; `checky` -> `pokey`; `revy` / `kitty` -> their agent steps; one small change ->
`crafty`.
**Hands off to:** `/buildy` (spawns `devy` + `revy`), `/testy` (spawns `checky` lead / test / verify), `/tidy`
(`kitty`), `kitty` (parallel, disjoint `-Area`s; audit / setup alone), the owner (decisions, debates).
**Files** (each only at its step or event row):

| File | Read / run at |
|---|---|
| `bossy.py`, `tick.py`, `ctx_hook.py` | every event row; hooks: SessionStart `health`, SendMessage `guard-sendmessage`, PostToolUse `ctx_hook.py`, `.githooks` `prepush` / `precommit` |
| `references/state.md` | a state file changes, task links |
| `*.registry.json`, `settings.desc.json` | a tunable (`param show`), step or its description changes |
| `lib/*` | bossy's code |
| `<kit>/.githooks/pre-commit`, `<kit>/.githooks/pre-push`, `<kit>/.githooks/post-merge`, `<kit>/.githooks/post-rewrite` | K3: run by git (`bossy.py setup` sets core.hooksPath) |
| `kitbag.py` (+ its `kitbag_*.py`, `lint-vocab.json`, `py-port-map.json`), `<kit>/skills/bossy/assets/formats.json`, `tests/formats.json`, `<kit>/README.md`, `<kit>/kitlib/tests/kit_tests.py`, `<kit>/workflows/_shared/prelude.js` | K1-K3 |
| `<kit>/skills/kitty/references/kit-admin.md`, `<kit>/SETUP.md` | K1-K3: `kitty` step 0, `revy` kind kit, setup |
| `<kit>/skills/opsy/references/deploys.md` | E5: `opsy` deploy steps |

## One orchestration model (both flows)
State every run shares (references/state.md): launch record (`bossy.py launch`), agent board (`board`), tracking (`track`),
decisions (`decide`), contracts (`<brief>.contracts.md` or `<runDir>/lead-notes.md`), the run report (`report -Run <id>`), agent
checkpoints (`crafty.py checkpoint`), your own program state (`bossy.py program set|get`). Both
workflows return `{ agents|results, deployBatch?, decisions?, retroDue }`.
Who called what: `bossy.py audit -Run <run|wf id> | -Agent <id> | -Task <id> [-Since 2h]` (never
read journals). Tunables learn live (sweep). /testy: `plan` first, relay its PLAN line;
never a fixed cap or `maxMinutes`. Launch by path:
`Workflow({ scriptPath: "<kit>/workflows/<wf>.js", args })` with `kitDir` (absolute); buildy / testy: `mandate` (owner's words).

**Dev flow** (/buildy = `devy` -> `revy` -> CI -> merge -> `devy` (doc, tracker), or one `devy`, or you on a small change;
steps: AGENTS.md "The two flows"): merged work waits for a person's deploy word (`deploy.trigger`) -> E5.
Your own small or urgent fix (R6) still needs a task (existing or new): `devtools.py mr`, `track add` before the merge;
a new task (merged MRs too): `crafty.py tracker create -Spec`, never free text.

Only these dev paths need you (`workflows/buildy.js` handles the rest):

| Dev path | You do |
|---|---|
| still FAIL after the stronger local round (MRs open, item held) | a follow-up wave, or ask the owner |
| ENV-FIX or needs decision (that item stops, the others continue) | E4 |
| held repo (`holdMerge`): MR reviewed, green | the owner's yes (`decide record`), then `devtools.py merge` |
| dispute / debate (`buildy.js`; `rechy` kind debate) | E4; the owner asks one: `rechy` kind debate (`debate start -Owner`), then `debate ask` |
| stopped / restarted (launch record without completion) | E3 |

**Test-only flow** (/testy) and T1-T4: `skills/checky/references/lead.md` "Coordinator".

## Steps (you = the coordinator)
0. `kitbag.py note inject --role bossy`. Project facts: the brief, run.json, memory, the repo's CLAUDE.md. Several coordinators
   (sessions): their heartbeats read one server sweep; pause / resume / recover act on your
   runs (`-Takeover`: all); a task another run works on is refused.
1. **Scope:** group work by area (disjoint screens / packages per agent), not item count; the local env each repo uses.
   **Whose work:** only `tracker.owner`'s tasks / MRs; others': drop, ack; another's report: read-only triage, ask before
   fixing; new tasks: assignee = asker.
2. **Brief:** spawn `briefy` (kind brief, bugs: bugfix; the owner's words verbatim): brief, `<brief>.contracts.md`, impact check,
   openQuestions, launch args; then one `revy` (kind plan) on it; openQuestions -> `/buildy` args `openQuestions` (phase Spike).
3. **Status:** before the first agent of ANY task (spikes, analysis, docs too): `crafty.py tracker status <task> inProgress`.
   **Launch** `/buildy` with `{ brief, agents:[{id, items, area, dependsOn?, migrations?}], mode, kitDir, mandate, holdMerge?,
   openQuestions? }`; then
   `bossy.py launch -RunId <id> -Script <path> -ArgsJson '<args>'` (the workflow records its args); then E1.
4. **Relay** (E8): decisions and contracts -> append to `<brief>.contracts.md`.
   An addendum fixing another task's defect: `track route` (E6).
5. **Close** (deploys only on a person's word, E5): reconcile backlog vs merged MRs; list only what is open, each with a reason.
~15 devy queue fine on the gate; beside app-lane QA cap `lanes` at 2.

## Events (check this table whenever something happens)
| # | Event | Action |
|---|---|---|
| E1 | Workflow/agent launched or active runs found, no heartbeat runs, no health line `heartbeat held by` | ONE heartbeat, recurring, durable, never one-shot: every 15 min (`supervise.heartbeatMinutes`, learned), prompt = stderr `HEARTBEAT_PROMPT=` word for word; it reads the server's sweep. No session: OS timer `bossy.py heartbeat install`; Claude Code: + a Monitor on `decide watch -MaxMinutes 29` (asks -> E4 at once; re-arm on exit) |
| E2 | supervise prints ACT / WATCH | do the printed action, WATCH too, no ask (stale board rows: cross-check; error spikes: QA 4xx ignore, 5xx / startup / connection act; close finished runs; finish merge-wait, tracker steps; setup-data build failures -> `datay` kind fixture); owner: real decisions only (E4); leave healthy agents alone; answered or false: `supervise -Ack '<flag or cell text>' -Reason '<why>'` (24 h; MRs, error signatures: kept). Seen 2+ rounds or context waste: root fix (`param`, config; script: `kitty`) |
| E3 | Agents/workflow stopped (crash, limits, restart, power loss), budget handoff, or the owner pauses (power off, offline) | pause: `bossy.py pause -All` (or `-Run <run>`, `-Reason`), then `pause -Status` until "safe to power off"; machine stays on: stop runs (then `board leave -Run <run> -Status stopped`) and heartbeat. Back or after a crash: `bossy.py resume -All` (network first; then `recover`'s `Workflow({ scriptPath, resumeFromRunId, args })`, refused -> its RELAUNCH line (`mode: 'resume'`, per-area `resume` skip list from host + tracker: done steps skipped, all done = no agent); unpublished QA -> `pokey.py finalize` lines); then E1. You stopped it: `launch -Done -RunId <id>` |
| E4 | DECISION <id> (supervise, decisions, debates) · ENV-FIX <id> (local-env fix for kitty/coordinator; `envFixes`) | deploys.md "Before an ask"; DECISION blocking: the one question-tool call its flag names; FYI: a numbered list (`decide list -Fyi`), owner answers "1 A, 2 B"; then `decide answer -Id <id> -Answer '<choice>'` per id; a debate: its table first; close ask (every subtask closed): `A` closes the parent. ENV-FIX: you or `kitty` (kind env) fix (config, paths, hung train, service starts only from live lease; shared DB data: `datay` kind localdb); fixer answers `decide answer -Id <id> -By kitty -Answer 'done: <what>'`; never ask owner. Item resumes; held after cycles: fix + `pokey.py retest` |
| E5 | A person's `deploy <env>`, supervise DEPLOY ASK or AUTO DEPLOY DUE | at once, no ask: one `opsy` per env (kind deploy, the `decide record` id of their words (`full` kept) or pick; `skills/opsy/references/deploys.md`); its `watch` -> E15; in test: testers or /testy; a word revoked: `decide withdraw -Id <id>` |
| E6 | failedTesting / new [Bug] tasks; LEFT-OUT, IN TEST UNTESTED: its fix at once, then /testy | `bossy.py bugbrief -Task <id> -Agent B-<code> -Repos <r> [-Only <ids>] [-Skip ...]` per task, then ONE /buildy `mode: 'bugfix'` for all (no subtask; reproduce locally first; fix: an AI doc round, retest: an "<env> run" section); fixed in another wave: `track route -From <id> -To <task or run>` (merged -> promoted); unlinked: `-Ack` needs a decision id or MR (2 h) |
| E7 | A workflow finished (notification) | `launch -Done -RunId <id>`; `report -Run <id>`; `next` (budget stop, batch, refusal; `spikeOpen`: answer its questions first) -> launch it; `afterMerge.next` once its `waitFor` merged; MR states from report; open findings -> follow-up wave; `deployBatch` waits for a person (E5); test data the run left -> `datay` kind cleanup; then E10 |
| E8 | The owner changes a rule or scope mid-run | `briefy` kind rule-change: appends to brief AND contracts file (QA: `lead-notes.md`), `board msg` each agent it touches; they read new lines before each push / check |
| E9 | The owner asks for something destructive while runs go on | do it yourself after they finish |
| E10 | A run finished or stopped (pause, `launch -Done`: their signals are recorded then), supervise says "retro due", or signals piled up | launch /tidy yourself, no owner ask, once no other workflow of this session runs (one retro covers several runs); a `kitty` applies its sound `proposedForApproval` (scripts: no run live) |
| E11 | HEAL: guard block wrong, script crash, workaround, kit friction | spawn `kitty` (kind fix; K1-K3) |
| E12 | LEARN: something cost time, failed or surprised you | `bossy.py learn -Skill <s> -Kind <kind> -Text "<what + fix>"`; 2x -> note (`kitbag.py note save "<when> -> <do>" --role <s> --why "<cost>"`); 3x -> script check / default |
| E13 | SessionStart kit line (git state, gates, lint, stopped runs, retro/audit due) | stopped runs -> E3 + E1; uncommitted -> commit + push; behind -> `git pull --rebase` when idle; audit due -> spawn ONE `kitty` (kind audit); pulls live clone when idle, relays ASK list |
| E14 | A new repo or stack joins | `crafty.py stack -Dir <module>`; wrong commands -> `.claude-stack.json`; conventions -> the org layer (configuration.md "Rule examples") |
| E15 | opsy reported `watch` (a deploy recorded), the nightly timer, or a watchy `ROLLBACK?` board msg | `watch`: one-shot timers (15 min, 2 h, 24 h), each spawning `watchy` kind window; nightly: one `watchy` kind sweep (model haiku); `ROLLBACK?` -> `decide ask` (roll back / fix forward / keep); the owner's answer -> `opsy` kind rollback |

## Change the kit (HEAL and extending)
- K1. Spawn ONE `kitty` (`subagent_type: 'kitty'`, kind build / fix / docs / audit / setup / env / recover) with the change or the
  friction in the owner's words; kinds fix / docs / env / retro pass `model: 'sonnet'`; a supervise `model override`
  line: that model on every spawn and tidy `args.model`. It works in its own kit worktree (never the
  live clone), keeps the kit generic (org values in `kit.local.json`), prefers a script check over a rule; its run id
  (HANDOFF: pass it on). A queued kit item (`- [ ]` in `work/agents/kitty/kit-*.md`) = a kitty spawned now or live.
- K2. Its checks and `revy` (kind kit) on the diff: kitty step 8.
- K3. It commits (pre-commit regenerates, lints), boards the land train (`land board`; LANDED / BOUNCED msgs; TRAIN STOPPED:
  fix main, `land conduct`; pre-push blocks org terms, local files, out-of-turn pushes), retires the fixed lesson
  (`learn -Fixed`). You pull the live clone when idle, relay ASK lines.

**Learn:** `bossy.py learn -Skill bossy -Kind <kind> -Text "<what + fix>"`.
