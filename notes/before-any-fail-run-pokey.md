---
id: before-any-fail-run-pokey
kind: lesson
load: cue
roles: [pokey]
cues: [pokey\.py (deployed|results|finalize)]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-29
hits: 8
---
Before any FAIL -> run `pokey.py deployed` for EVERY repo of the task; an owner-confirmed manual deploy counts after an API marker check; re-check the test app's version before finalising FAILs (undeployed fixes were failed). The tester's step: publishing (results, finalize) runs none.
