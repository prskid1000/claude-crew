---
id: counting-errors-deployed-app-log
kind: lesson
load: cue
roles: [opsy]
cues: [ssh |journalctl|aws logs]
source: migrated:LESSONS.md
created: 2026-11-30
updated: 2026-12-23
hits: 1
---
counting errors in a deployed app log -> read one real error line first and grep its exact marker ('-ERROR ' has no leading space); a fresh instance logs a cold-start burst (' ERROR ' counted 0 of 268 errors)
