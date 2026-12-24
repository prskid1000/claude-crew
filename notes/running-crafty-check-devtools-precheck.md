---
id: running-crafty-check-devtools-precheck
kind: lesson
load: cue
roles: [crafty]
phases: [local, ship]
cues: [crafty\.py check\b|devtools\.py precheck]
short: `crafty.py check`: a plain foreground call. A build, test or `devtools.py precheck` that may pass 120 s: run_in_background unpiped, then end your turn, its exit wakes you. A workflow step, for all: a foreground <= 90 s until-loop on the output. No bare-sleep Monitor, no pipe to tail.
source: migrated:LESSONS.md
created: 2026-12-02
updated: 2026-12-24
hits: 3
---
`crafty.py check`: a plain foreground call. A build, test or `devtools.py precheck` that may pass 120 s: run_in_background unpiped, then end your turn, its exit wakes you. A workflow step, for all: a foreground <= 90 s until-loop on the output. No bare-sleep Monitor, no pipe to tail (300+ fgTimeout and 89 sleep denies).
