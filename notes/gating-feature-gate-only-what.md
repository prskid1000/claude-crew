---
id: gating-feature-gate-only-what
kind: lesson
load: cue
roles: [crafty]
phases: [code]
cues: [task:feature (flag|gate)]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-23
hits: 14
---
Gating a feature -> gate only what it introduced, on the flag, in the shared method (grep callers); on/off tests; status gates list every terminal status; shared-aggregate fixes keep existing numbers; flags whose safety lives in another service ship OFF (gates leaked into old paths).
