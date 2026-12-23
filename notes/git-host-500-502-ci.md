---
id: git-host-500-502-ci
kind: lesson
load: cue
roles: [crafty]
phases: [ship]
cues: [crafty\.py pipes, devtools\.py merge]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-23
hits: 6
---
Git host 500/502, a CI gateway timeout or merge's `INFRA <reason>` -> retry the failed job on the same sha, merge only after green, no code change (infra is not a code fault).
