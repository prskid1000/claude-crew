---
id: crafty-check-gate-cmd-runs
kind: lesson
load: cue
roles: [devy]
cues: [crafty\.py (check|gate)]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
crafty check / gate -Cmd runs through cmd.exe -> write Windows paths and export variables, no POSIX VAR=x prefix
**Why:** gated run failed on syntax (g-819714e7)
