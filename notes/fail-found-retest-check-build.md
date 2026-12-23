---
id: fail-found-retest-check-build
kind: lesson
load: cue
roles: [pokey]
cues: [pokey\.py retest]
source: migrated:LESSONS.md
created: 2026-11-13
updated: 2026-12-23
hits: 2
---
A FAIL found in a retest -> check the build from before the MR (old build or git blame); not caused by the MR: `defect: new` with that evidence (old defects were blamed on the MR).
