---
id: consumer-mr-waits-producer-mrs
kind: lesson
load: cue
roles: [bossy]
cues: [track add|devtools\.py merge]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-23
hits: 9
---
A consumer MR waits on producer MRs -> register EVERY producer with `bossy.py track add -MergeAfter '<web>!<iid>><api>!<iid>'` before any merge, read the printed list back, confirm API MRs merged before QA, never merge a consumer by hand (a consumer merged first broke QA).
