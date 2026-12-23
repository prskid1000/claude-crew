---
id: failing-container-test-yours-only
kind: lesson
load: cue
roles: [crafty]
phases: [local]
cues: [crafty\.py check\b|testcontainers]
short: A failing container test is yours only once it passes on the target: start the container runtime and rerun, run the class on origin/<target>, name that baseline in the MR.
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-23
hits: 3
---
A failing container test -> it is yours only once it passes on the target: start the container runtime and rerun (check exits 4 when it is down), run the failing class on origin/<target> and call that the baseline in the MR
