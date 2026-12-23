---
id: results-json-case-whose-firstattempt
kind: lesson
load: cue
roles: [pokey]
cues: [pokey\.py results]
source: agent
status: new
created: 2026-12-10
updated: 2026-12-23
hits: 1
---
A results.json case whose firstAttempt/workflow text says the pre-fix build was never run (NOT_TESTED) -> set its status NOT_TESTED in the same patch; publish counts the status field, not the text.
**Why:** T1, T14, T16 counted PASS while text said NOT_TESTED; lead decision needed each time
