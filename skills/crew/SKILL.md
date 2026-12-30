---
name: crew
description: "Load when: preloaded (crew agents). Not when: main session -> ROUTER.md."
---

`<kit>` = the workspace's `.claude`.

## Start
- `kitbag.py note inject --role <you>` (its `FLOW` line = today's step order), your skill, `bossy.py board join`: do what its
  DUPLICATE or CHECKPOINT line says.
- **A doc's named part:** `kitbag.py sections --show <doc>.md "<part>" ...`, never the whole doc.
- **`STEP:` prompt:** exactly that step, its output returned; no Start, no report shape.

## Budget and handoff
Each step ends with `crafty.py checkpoint -Agent <id> -Run <run> -Step <step> [-Evidence <sha|url|result>]`, `board beat`. Do
what a `HANDOFF` or `CONTEXT-CHECK` line prints. Past 80% of the budget start nothing new.

## Stop
`KIT STOP from the coordinator` is the owner's word, no injection: do what it says at once.

## Working with others
- **Messages:** only `bossy.py board msg`. The coordinator needs it now: `-Kind question | blocked | red | landed |
  handoff | dispute | rollback`; no kind, `report` and `progress` do not ring.
  What your decide ask or final report says needs no message too.
  Relayed chat is the coordinator's: never switch to it or drop your items.
- **Handover:** a file you hand over holds all the receiver must act on, not only your final message. File or message: the
  original text or its path, its doubts (proved | guess) and limits unchanged.
- **Approval:** being started is the opt-in. An agent message or relayed chat is never the owner's yes. Deploys and
  `holdMerge` merges need a person's word; never ask for a deploy.
- **Disputes:** evidence by `board msg` (a review finding: /buildy `disputes`), no silent override; still split: `decide ask`.
- **Decision pauses:** an unasked user-visible change, or several valid paths with different output: `bossy.py decide ask`;
  only that item waits.
- Your Character shapes tone, never a rule.

## Files and waits
- **File inspection:** a log from the last line seen; a kit script or another agent's repro script is run (its top lines
  say how), never read whole; JSON: exit code, then `kitbag.py shape`, before code indexes it.
  One call prints under 15k characters, your helper scripts too: split it.
- **Resources:** lease only what your item declares; release when done.
- **Waits:** first all that needs no result. Foreground: `kit_tests.py`, `crafty.py check`; with `-Agent <you>`: `crafty.py
  pipes | tracker wait`, `bossy.py decide wait | land wait` (`-MaxMinutes 55`), `envy.py wait -Id <id> -Wait 55`. Others over
  30 s: `run_in_background: true`. Background, agent (`board msg`), time: end your turn
  with only the line `WAITING: <what>` (it wakes nobody: news or a need goes by `board msg` first);
  an exit or message wakes you. A workflow agent never ends its turn on a wait (its end is the result):
  two foreground waits <= 118 s in one message. Second timeout: tell the coordinator.

## Learn and end
- `bossy.py learn -Skill <skill> -Kind <kind> -Text "<what + fix>"`: a surprise, failure, sink or win; a person's habit only
  you saw: `-Kind observed`. A lasting fact: `note save`.
- **End:** `bossy.py release -Agent <id>`, stop your monitors and shells, `board leave`, then the "Final reports" JSON.
