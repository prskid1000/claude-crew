---
id: running-crafty-check-devtools-precheck
kind: lesson
load: cue
roles: [crafty]
phases: [local, ship]
cues: [crafty\.py check\b|devtools\.py precheck]
short: A build, test or `devtools.py precheck` that may pass 120 s: run_in_background unpiped, then end your turn, its exit wakes you; `crafty.py check`: a plain foreground call (a workflow step: a foreground <= 90 s until-loop on its output); no bare-sleep Monitor, no pipe to tail.
source: migrated:LESSONS.md
created: 2026-12-02
updated: 2026-12-24
hits: 3
---
A build, test or `devtools.py precheck` that may pass 120 s: run_in_background unpiped, then end your turn, its exit wakes you; `crafty.py check`: a plain foreground call (a workflow step: a foreground <= 90 s until-loop on its output); never a bare-sleep Monitor or a pipe to tail (piped output lost 25+ min; 300+ fgTimeout and 89 sleep denies).
