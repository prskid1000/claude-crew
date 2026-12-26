---
id: review-fix-narrowing-sql-gate
kind: lesson
load: cue
roles: [devy]
cues: [\.sql\b]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
A review fix narrowing an SQL gate can leave an older clause untested -> add the row only that clause excludes
**Why:** silent untested clause (g-e164cb71)
