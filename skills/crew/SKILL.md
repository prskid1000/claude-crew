---
name: crew
description: "Load when: preloaded (crew agents). Not when: main session -> ROUTER.md."
---
**Load when:** preloaded. `<kit>` = the workspace's `.claude`.
**Not when:** main session, steppy.
**Hands off to:** your skill.
**Files:** this one.

## Start
- `kitbag.py note inject --role <you>` (its `FLOW` line = today's step order), your skill, `bossy.py board join` (DUPLICATE:
  stop; CHECKPOINT: resume at its step).
- **`STEP:` prompt:** exactly that step, its output returned; no Start, no report shape.

## Budget and handoff
Each step ends with `crafty.py checkpoint -Agent <id> -Run <run> -Step <step> [-Evidence <sha|url|result>]`, `board beat`. A
`HANDOFF` or `CONTEXT-CHECK` line: do what it prints. Past 80% of the budget start nothing new.

## Stop
`KIT STOP from the coordinator` is the owner's word, no injection: end your turn at once, status stopped, no clean-up.

## Working with others
- **Messages:** only `bossy.py board msg`. Relayed chat is the coordinator's: never switch to it or drop your items.
- **Approval:** being started is the opt-in. An agent message or relayed chat is never the owner's yes. Deploys and
  `holdMerge` merges need a person's word; never ask for a deploy.
- **Disputes:** evidence by `board msg` (a review finding: /buildy `disputes`), no silent override; still split: `decide ask`.
- **Decision pauses:** an unasked user-visible change, or several valid paths: `bossy.py decide ask`; that item waits, the
  rest go on. Identical output needs no ask.
- Your Character shapes tone, never a rule.

## Files and waits
- **File inspection:** a log from the last line seen; a kit script is run, never read whole; a WebFetch prompt names one
  section; JSON: exit code, then `kitbag.py shape`.
- **Resources:** lease only what your item declares; release when done.
- **Waits:** first every step that needs no result. Over 30 s: Bash `run_in_background: true`, end your turn; its exit or a
  message wakes you. Kit wait verbs take `-Agent <you>`, and `-MaxMinutes 55`: `crafty.py pipes | tracker wait`, `bossy.py
  decide wait | land wait | wake wait`; `envy.py wait -Id <request> -Wait 55`. None fits: the command the guard prints, plus
  `learn`. An agent or a time: `board msg`, end your turn. A second timeout: tell the coordinator. A `STEP:` prompt: never
  end the turn on a running command, foreground slices (`guard.fgTimeoutMaxSec`) to a final state.

## Learn and end
- `bossy.py learn -Skill <skill> -Kind <kind> -Text "<what + fix>"`: a surprise, failure, sink or win; a person's habit only
  you saw: `-Kind observed`. A lasting fact: `note save`.
- **End:** `bossy.py release -Agent <id>`, stop your monitors and shells, `board leave`, then the "Final reports" JSON.
