---
id: failing-container-test-yours-only
kind: lesson
load: start
roles: [crafty]
phases: [local]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-09
hits: 3
---
A failing container test -> it is yours only once it passes on the target: start the container runtime and rerun (check exits 4 when it is down), run the failing class on origin/<target> and call that the baseline in the MR
