---
name: bossy
description: "Load when: you are the main session routed here: launching or supervising /buildy, /testy or /learny, a coordinator event (workflow finished, supervise flag, stopped agents, decision, a person's deploy <env>, QA results, SessionStart kit line, a restart), or a kit change. Not when: you are a crew agent (devy -> crafty, checky -> pokey); one small change -> crafty, directly."
---

**Load when** (all hold): the main session; the router matched a coordinator, dev-flow, test-only, deploy or kit row.
**Not when:** you are `devy` -> `crafty`; `checky` -> `pokey`; `revy` / `kitty` -> their agent steps; one small change ->
`crafty`.
**Hands off to:** `/buildy` (`devy` + `revy`), `/testy` (`checky`), `/learny` (`kitty`), `kitty` (parallel, disjoint `-Area`s;
audit / setup alone), the owner (decisions, debates).
**Files** (each only at its step or event row):

| File | Read / run at |
|---|---|
| `bossy.py`, `tick.py`, `ctx_hook.py` | every event row; hooks: SessionStart `health`, SendMessage `guard-sendmessage`, PostToolUse `ctx_hook.py` |
| `references/state.md` | step 3, E7: a state file changes, task links |
| `compact.json` | what a compaction keeps changes: edit, `bossy.py compact sections -Fix`; its record: `compact check` |
| `*.registry.json`, `settings.*.json` | a tunable (`param show`), step or its description changes |
| `lib/*` | bossy's code |
| `<kit>/.githooks/pre-commit`, `<kit>/.githooks/pre-push`, `<kit>/.githooks/post-merge`, `<kit>/.githooks/post-rewrite` | K3: run by git (`bossy.py setup` sets core.hooksPath) |
| `kitbag.py` (+ its `kitbag_*` plugins and assets, `lint-vocab.json`, `py-port-map.json`), `<kit>/skills/bossy/assets/formats.json`, `tests/formats.json`, `<kit>/README.md`, `<kit>/kitlib/tests/kit_tests.py`, `<kit>/workflows/_shared/prelude.js` | K1-K3 |
| `<kit>/skills/kitty/references/kit-admin.md`, `<kit>/SETUP.md` | K1-K3: `kitty` steps 0-9 (each part at its step), `revy` kind kit, setup |
| `<kit>/skills/opsy/references/deploys.md` | E5: `opsy` deploy steps |

## Steps (you = the coordinator)
Run state (references/state.md): `launch`, `board`, `track`, `decide`, contracts (`<brief>.contracts.md`, QA:
`lead-notes.md`), `report -Run <id>`, checkpoints, `bossy.py program set|get`. Workflows return `{ agents|results,
deployBatch?, decisions?, retroDue }`. Who called what: `bossy.py audit -Run <id> | -Agent <id> | -Task <id> [-Since 2h]`,
never journals. Tunables learn live: never a fixed cap or `maxMinutes`.

0. `kitbag.py note inject --role bossy`; facts: the brief, run.json, notes, the repo's CLAUDE.md. Several coordinator sessions:
   a task another run works on is refused.
1. **Scope:** group by area (disjoint screens / packages per agent), not item count; the local env per repo. **Whose work:**
   only `tracker.owner`'s tasks / MRs (others': drop, ack; another's report: read-only triage, ask before fixing); a new
   task's assignee = the asker.
2. **Brief:** `briefy` (kind brief, bugs: bugfix; the owner's words verbatim) writes brief, contracts, impact check,
   openQuestions, launch args; then one `revy` (kind plan); openQuestions -> `/buildy` args (phase Spike).
3. **Status:** before the first agent of ANY task (spikes, analysis, docs too): `crafty.py tracker status <task> inProgress`.
   **Launch** by path: `Workflow({ scriptPath: "<kit>/workflows/<wf>.js", args })`, `kitDir` absolute, `mandate` = the
   owner's words. `/buildy`: `{ brief, agents:[{id, items, area, dependsOn?, migrations?}], mode, kitDir, mandate, holdMerge?,
   openQuestions? }`; `/testy`: T1. Then `bossy.py launch -RunId <id> -Script <path> -ArgsJson '<args>'`; then E1.
4. **Relay** (E8): decisions and contracts -> append to `<brief>.contracts.md`.
5. **Close** (deploys only on a person's word, E5): reconcile backlog vs merged MRs; list only what is open, with a reason.
   Never cap a wave's devy count (the build gate queues them); beside an app-lane QA run: `devices.maxLanesBusy` lanes.

**Dev flow** (`kitbag.py flow --steps dev`): merged work waits for a person's deploy word (`deploy.trigger`) -> E5. Your own
small fix (R6) needs a task too: `devtools.py mr`, `track add` before the merge; a new task (merged MRs too): `crafty.py
tracker create -Spec`, never free text.
`workflows/buildy.js` runs the rest; you only:

| Dev path | You do |
|---|---|
| still FAIL after the stronger local round (MRs open, item held) | a follow-up wave, or ask the owner |
| ENV-FIX or needs decision (that item stops, the others continue) | E4 |
| held repo (`holdMerge`): MR reviewed, green | the owner's yes (`decide record`), then `devtools.py merge` |
| dispute / debate | E4; the owner asks one: `debate start -Owner` prints the turns you start, then `debate ask` |
| stopped / restarted (launch record without completion) | E3 |

**Test-only flow** (`kitbag.py flow --steps test`; `workflows/testy.js`):
- T1-T4: `bossy.py plan -Workflow testy` first, relay its PLAN line; `/testy { select: { statuses: ['promoted', 'inTest'],
  lists?, tasks?, exclude? }, target, kitDir, mandate }` (Prepare: lead.md L1; `target`: env or `qa.targets`
  group) or `{ runDir, kitDir }` (lead.md "testy.js args") -> `launch` -> E1. Its log lists the tasks left out.
- Results: pokey SKILL.md "Result rule" (failedTesting, [Bug]: E6); a local-env item still NOT_TESTED -> ENV-FIX (E4), then
  held, never failedTesting; unpublished -> its `results[]` `patch`, if any, then `pokey.py
  finalize` (`bossy.py start -List`); `notHeld`: `results hold` instead.

## Events (check this table whenever something happens)
| # | Event | Action |
|---|---|---|
| E1 | Workflow/agent launched or active runs found, no heartbeat runs, no health line `heartbeat held by` | ONE recurring durable cron: CronList first; none -> the `CronCreate` health prints, nothing runs -> CronDelete; every `supervise.heartbeatMinutes` (a safety check: a new red item rings `wake wait`) runs `bossy.py supervise`, prompt = stderr `HEARTBEAT_PROMPT=` word for word (`unchanged`: `-Brief -Full`). No session: `bossy.py heartbeat install` (OS timer); Claude Code: + `bossy.py wake wait` in the background (no timeout), with no agent live too. Its notice brings WAKE lines (none: Read its output file in the same message): first call = start it again (exit 3: do what its line says), then relay each, asks -> E4 at once |
| E2 | supervise prints ACT / WATCH | do each printed action (WATCH too), no ask; reply per `ACCOUNT FOR` group: done / held (why, until) / needs you. Stale board rows: cross-check; errors: 5xx / startup / connection act, QA 4xx ignore; setup-data build failure -> `datay` kind fixture. Owner: real decisions only (E4); healthy agents: leave. Answered or false: `supervise -Ack '<flag or cell text>' -Reason '<why>'` (24 h). 2+ rounds or context waste: root fix (`param`, config; script: `kitty`) |
| E3 | The owner says stop or start, or agents / a workflow ended early (crash, limits, restart, power loss) | stop: `bossy.py stop -Task <id>` / `-Run <run>` / `-All`, then TaskStop what it names (`-All`: the heartbeat too). Only the owner's word starts it: `bossy.py start` with the same flag, then run the lines it prints; then E1. After a crash (health line CRASH): put the questions of `start -Ask <id>` and its line of what looks finished to him, start none before the answer, then `start -Ask <id> -Pick ..` and run the lines it prints. All done and left work: `start -List`. A run you drop: `launch -Done -RunId <id>` |
| E4 | DECISION <id> (supervise, decisions, debates) · ENV-FIX <id> (local-env fix for kitty/coordinator; `envFixes`) | Ask about testing, deploying or a task's state: first `pokey.py deployed -Mrs <MRs>` + `crafty.py tracker view <id>`, both in the ask; all live and in test: no ask, route (R8). Blocking: the one question-tool call its flag names; FYI: numbered (`decide list -Fyi`), owner answers "1 A, 2 B"; then `decide answer -Id <id> -Answer '<choice>'` (a question-box pick: `-Source askuser`) each (it prints an `Agent(` call: start it); debate: its table first; close ask (every subtask closed): `A` closes the parent. ENV-FIX: you or `kitty` (kind env; shared DB: `datay` kind localdb) fix it, then `decide answer -Id <id> -By kitty -Answer 'done: <what>'`; never ask the owner. Held after cycles: fix + `pokey.py retest` |
| E5 | A person's `deploy <env>`, supervise DEPLOY ASK or AUTO DEPLOY DUE | at once: `deploy list -Env <env>`, shown to the person; their yes to it (`decide record .. -List <id>`; deploys.md "The list first"; an auto target: none) -> one `opsy` per env (kind deploy, that id); its `watch` -> E15; in test: testers or /testy; a word revoked: `decide withdraw -Id <id>` |
| E6 | failedTesting / new [Bug] tasks; LEFT-OUT, IN TEST UNTESTED: its fix at once, then /testy | `bossy.py bugbrief -Tasks <id>:B-<code>,... -Run <name> -Repos <r>` (ONE args file; per task `-Task -Agent [-Only -Skip]`), then ONE /buildy `mode: 'bugfix'` (reproduce first; retest: an "<env> run" section); fixed elsewhere: `track route -From <id> -To <task or run>`; unlinked: `-Ack` with a decision id or MR (2 h) |
| E7 | A workflow finished (notification) | `launch -Done -RunId <id>`; `report -Run <id>`; `next` (budget stop, batch, refusal; `spikeOpen`: its questions first) -> launch it; `afterMerge.next` once `waitFor` merged; open findings -> follow-up wave; `deployBatch` waits for a person (E5); left test data -> `datay` kind cleanup; then E10 |
| E8 | The owner changes a rule or scope mid-run | `briefy` kind rule-change: appends to brief AND contracts (QA: `lead-notes.md`), `board msg` each agent it touches (they read new lines before each push / check); a behaviour answer (chat or relayed too): `spec write` + `change` naming its decision id, or `decide nospec -Id <id> -Rationale <why>` |
| E9 | The owner asks for something destructive while runs go on | do it yourself after they finish |
| E10 | A run finished or stopped (`launch -Done`: their signals are recorded then), supervise says "retro due", or signals piled up | /learny, no ask, once no other workflow of this session runs (one retro, several runs); its Ship lands one branch (a cut run's first), the rest become kit to-do items |
| E11 | HEAL: guard block wrong, script crash, workaround, kit friction | spawn `kitty` (kind fix; K1-K3) |
| E12 | LEARN: something cost time, failed or surprised you | `bossy.py learn -Skill <s>` (no args: the kinds); 2x -> `kitbag.py note save "<when> -> <do>" --role <s> --why "<cost>"`; 3x -> a script check / default |
| E13 | SessionStart kit line (git state, gates, lint, stopped runs, retro/audit due) | stopped runs -> E3 + E1; uncommitted -> commit + push; behind -> `git pull --rebase` when idle; audit due -> ONE `kitty` (kind audit); relay the ASK list |
| E14 | A new repo or stack joins | `crafty.py stack -Dir <module>`; wrong commands -> `.claude-stack.json`; conventions -> the org layer (configuration.md "Rule examples") |
| E15 | opsy reported `watch` (a deploy recorded), the nightly timer, or a watchy `ROLLBACK?` board msg | `watch`: one-shot timers (15 min, 2 h, 24 h), each a `watchy` kind window; nightly: one `watchy` kind sweep (model haiku); `ROLLBACK?` -> `decide ask` (roll back / fix forward / keep); the answer -> `opsy` kind rollback |

## Change the kit (HEAL and extending)
- K1. ONE `kitty` (`subagent_type: 'kitty'`, kind build / fix / docs / audit / setup / env / recover), the change in the
  owner's words; kinds fix / docs / env / retro: `model: 'sonnet'`; a supervise `model override` line: that model on every
  spawn and learny `args.model`. HANDOFF: pass its run id on. A queued `- [ ]` in `work/agents/kitty/kit-*.md` = a kitty now.
- K2. Its checks and `revy` (kind kit): kit-admin.md "Before every push", in its own kit worktree, never the live clone.
- K3. It boards the land train (`land board`; TRAIN STOPPED: fix main, `land conduct`), retires the lesson (`learn -Fixed`).
  You pull the live clone when idle and relay ASK lines.
