---
id: running-crafty-check-devtools-precheck
kind: lesson
load: cue
roles: [crafty]
phases: [local, ship]
cues: [crafty\.py check|devtools\.py precheck]
short: A build, test, `crafty.py check` or `devtools.py precheck` that may pass 120 s: run_in_background unpiped, then Monitor an until-loop on its output's line count (<= 270 s; a workflow step: a foreground <= 90 s until-loop); no bare-sleep Monitor, no pipe to tail.
source: migrated:LESSONS.md
created: 2026-12-02
updated: 2026-12-23
hits: 3
---
A build, test, `crafty.py check` or `devtools.py precheck` that may pass 120 s -> run_in_background unpiped, then Monitor an until-loop on its output file's line count (<= 270 s; a workflow step: a foreground <= 90 s until-loop); never a bare-sleep Monitor or a pipe to tail (piped output lost 25+ min; 300+ fgTimeout and 89 sleep denies).
