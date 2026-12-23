---
id: deploy-plan-new-target-pass
kind: lesson
load: cue
roles: [opsy]
cues: [deploy plan]
source: migrated:LESSONS.md
created: 2026-11-30
updated: 2026-12-23
hits: 1
---
deploy plan on a new target -> pass the branch diff's MRs (git log --merges) with -Mrs; the plan lists only kit-tracked MRs (4 of 7 MRs missed)
