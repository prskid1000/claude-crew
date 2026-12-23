---
id: tracker-status-call-prints-only
kind: lesson
load: cue
roles: [devy]
cues: [crafty\.py tracker|clickup]
source: agent
created: 2026-12-22
updated: 2026-12-23
hits: 1
---
Tracker status call that prints only help text or names a status the scope lacks (failedReview) -> read the task status back once, keep 'for review' if the scope has no such status, never retry the same call
**Why:** 6x [g-d0b683c0][g-887e149e]: unconfirmed status, repeated calls
