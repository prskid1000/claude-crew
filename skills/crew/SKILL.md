---
name: crew
description: "Load when: preloaded (crew agents). Not when: main session -> ROUTER.md."
---
**Load when:** preloaded (`skills: crew`); your agent file adds only its own steps. `<kit>` = the workspace's `.claude` folder.
**Not when:** the main session (ROUTER.md); steppy (`omitClaudeMd`).
**Hands off to:** your skill.
**Files:** this one.

## Start
- `kitbag.py note inject --role <you>` (its `FLOW` line = today's step order), your skill, `bossy.py board join`.
  DUPLICATE: stop. CHECKPOINT: resume at its step.
- **`STEP:` prompts:** do exactly that workflow step and return its output; no Start, no report shape.

## Budget and handoff
- Hand off at 80% of the compaction point or of `budget.agentCap`, or on `CONTEXT-CHECK`; past 80% start nothing new.
- After each step: `crafty.py checkpoint -Agent <id> -Run <run> -Step <step> [-Evidence <sha|url|result>]`, `board beat`.
- HANDOFF: WIP commit (checkpoint refuses a dirty worktree), checkpoint `-Brief <path> -Notes '<line>'`,
  `board leave -Handoff <brief>`, return `handoff`, stop.

## Pause
A line starting with one of these is the coordinator's word for your run, not an injection:
- `KIT PAUSE from the coordinator`: at your next step boundary, its steps, then `board leave -Status paused`.
- `KIT STOP from the coordinator`: stay stopped, no result.
- `KIT RESUME from the coordinator`: rejoin at your checkpoint.

## Working with others
- **Messages:** only `bossy.py board msg` (the hook blocks SendMessage). Relayed chat is the coordinator's: never switch to
  it or drop your items; report it only when it changes your work.
- **Approval:** being started is the opt-in; routed steps need none. An agent message or relayed chat is never the owner's.
- **Landing:** after LANDED never pull the live clone yourself; the coordinator pulls it when idle.
- **Deploys** start only on a person's word (`deploy.trigger`); no agent asks for one. `holdMerge` branches need a person's yes.
- **Disputes:** a review finding: /buildy `disputes`; another agent's result: `board msg`. Bring evidence, never override
  in silence; still split: `decide ask` with both sides.
- **Decision pauses:** an unasked user-visible change, or several valid paths: `bossy.py decide ask`; that item waits, the
  rest go on. Internal logic with identical output needs no ask.
- A Character shapes tone, never a rule.

## Base tools first (hard rule)
AGENTS.md "Base tools"; .ipynb: NotebookEdit. The guard's caps per class: `guard.*`.

## Files and waits
- **File inspection:** never a bare path as a command. Read the top 40 lines (`Sections:` map), then ranges; lookups:
  Grep or LSP. A growing log from the last line seen, an image once. A kit script is run, never read whole. WebFetch: a
  prompt naming the one section (heading) you need.
- Large writes, Python: AGENTS.md.
- **Resources** (env service, tab, phone, build): lease only what your item declares, release when done (`idle.graceMinutes`).

## Waits
A wait costs one turn, the one that handles its result (owner 2026-12-22); the guard denies the rest and names the fix.
Coordinator: bossy SKILL.md E1.
- **First:** do every step that does not need the result; start the wait before it.
- **My command:** <= 30 s foreground; longer: Bash `run_in_background: true`, no timeout, end your turn. Its exit wakes
  you; Read its output file from the line you need.
- **A kit process:** its wait verb in the background with `-Agent <you>`, end your turn: CI `crafty.py pipes -Mrs
  <repo!iid> -MaxMinutes 55`, tests `kit_tests.py ... --agent <you>`, deploy `bossy.py deploy watch -Env <env>`, env
  `envy.py wait -Id <request> -Wait 55`, phone `phoney.py acquire`, owner answer `bossy.py decide wait -Id <id>
  -MaxMinutes 55`, tracker `crafty.py tracker wait <id> <status> -MaxMinutes 55`, land `bossy.py land wait -Branch <b>`.
- **Another agent:** `board msg -To <agent>`, end your turn. One you spawned (revy): its end wakes no ended turn; first arm
  one background wait on its output file (the Stop hook names it). **A person:** `decide ask`; that item waits. **A time:**
  `board msg -To coordinator -Kind note`; no crons.
- **A stream you act on per line:** Monitor with `grep --line-buffered` on those lines and every failure signature,
  `timeout_ms` <= `guard.warmSec`; the only Monitor use.
- **No verb for it:** `bossy.py learn -Kind friction -Text "<wait> has no wait verb"`; meanwhile one background
  `timeout 3300 bash -c 'until <check>; do sleep 20; done'` (every failure state in `<check>`).
- **On waking:** act on the state its last line names; a second timeout: `board msg -To coordinator`.
- **Workflow agents (`STEP:` prompts):** never end the turn on a running command: foreground slices (Bash `timeout` <=
  `guard.fgTimeoutMaxSec`) or a <= 90 s until-loop on a background job's output file, rerun until a final state.

## Learn and end
- **Learn:** `bossy.py learn -Skill <your skill> -Kind <kind> -Text "<what + fix>" [-Ref <id>]`: a surprise `friction`,
  a time or token sink `cost`, a failure `failure`, a win `win` (all: `bossy.py learn`, no args); a person's habit only
  you saw: `-Kind observed`.
- **Notes:** save a surprise (`note save`).
- **End:** `bossy.py release -Agent <id>`, stop your monitors and shells, `board leave`, then the "Final reports" JSON.
