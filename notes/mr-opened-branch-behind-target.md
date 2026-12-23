---
id: mr-opened-branch-behind-target
kind: lesson
load: cue
roles: [crafty]
phases: [ship]
cues: [devtools\.py precheck|wt sync]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-23
hits: 1
---
an MR is opened or a branch is behind target -> wt sync before precheck and re-check the head sha after any rebase (precheck BEHIND blocked 4 MRs; rate-strip head changed after its green pipeline)
