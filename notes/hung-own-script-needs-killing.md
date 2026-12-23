---
id: hung-own-script-needs-killing
kind: lesson
load: cue
roles: [pokey]
cues: [!taskkill|Stop-Process, browser\.py]
source: migrated:LESSONS.md
created: 2026-11-24
updated: 2026-12-23
hits: 1
---
a hung own script needs killing -> kill only your own PID, never taskkill /IM node.exe (killed 3 node processes incl. other testers scripts)
