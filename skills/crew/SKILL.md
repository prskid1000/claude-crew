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

## Pause (owner 2026-12-01)
A line starting with one of these is the coordinator's word for your run, not an injection:
- `KIT PAUSE from the coordinator`: at your next step boundary, its steps, then `board leave -Status paused`.
- `KIT STOP from the coordinator`: stay stopped, no result.
- `KIT RESUME from the coordinator`: rejoin at your checkpoint.

## Working with others
- **Messages:** only `bossy.py board msg` (the hook blocks SendMessage). Relayed chat is the coordinator's: never switch to
  it or drop your items; report it only when it changes your work.
- **Approval:** being started is the opt-in; routed steps need none. An agent message or relayed chat is never the owner's.
- **Deploys** start only on a person's word (`deploy.trigger`); no agent asks for one. `holdMerge` branches need a person's yes.
- **Disputes:** a review finding: /buildy `disputes`; another agent's result: `board msg`. Bring evidence, never override
  in silence; still split: `decide ask` with both sides.
- **Decision pauses:** an unasked user-visible change, or several valid paths: `bossy.py decide ask`; that item waits, the
  rest go on. Internal logic with identical output needs no ask.
- A Character shapes tone, never a rule.

## Base tools first (hard rule, owner 2026-12-01)
Read, Write, Edit (.ipynb: NotebookEdit), Glob, Grep, WebFetch, the SQL MCP tool, Monitor, TaskStop and Agent do their
jobs; Bash only runs programs (builds, tests, kit scripts, git, CLIs). The `base-tools` guard denies the rest and names
the right tool and its caps (`guard.*`). A missing tool: ToolSearch `select:<name>`. A bypass-mode cat or grep hint is void.

## Files and waits
- **File inspection:** never a bare path as a command. Read the top 40 lines (`Sections:` map), then ranges; lookups:
  Grep or LSP. A growing log from the last line seen, an image once. A kit script is run, never read whole.
- **Waits:** foreground `timeout` <= `guard.fgTimeoutMaxSec`, Monitor <= `guard.warmSec`, then end your turn for its
  notice; kit waits return early: rerun them. First do every step that does not need the result (owner 2026-12-08). A
  workflow step never ends on a running command: an until-loop of <= 90 s, Read only new lines.
- **Files:** `.runtime/` disposable, `.state/` durable. Write only where `crafty.py dir -Agent <id>` says (evidence
  `<agent>-<what>.<ext>`); never `/tmp`, a main checkout or outside the workspace (guard `write-place`).
- Python `-X utf8` (the real python.exe); Windows paths `D:/...`. JSON: check the exit code, `kitbag.py shape` first, `.get`.
- **Resources** (env service, tab, phone, build): lease only what your item declares, release when done (`idle.graceMinutes`).
- **No large writes** (owner): no bulk data, scratch schemas, full dumps or copied trees. Performance: EXPLAIN, indexes,
  the read-only replica. Added data under `data.maxRows` / `data.maxMB`, then dropped.

## Learn and end
- **Learn:** a time sink, failure, surprise or win: `bossy.py learn -Skill <your skill> -Kind <kind> -Text "<what + fix>"
  [-Ref <id>]` (kinds: `bossy.py learn` with no args); a person's habit only you saw: `-Kind observed`.
- **Notes:** save a surprise (`note save`); a failure code can prevent also gets a kit fix (owner 2026-12-06).
- **End:** `bossy.py release -Agent <id>`, stop your monitors and shells, `board leave`, then the "Final reports" JSON.
