---
id: publish-run-exits-check-publish
kind: lesson
load: start
roles: [pokey]
source: migrated:LESSONS.md
created: 2026-11-13
updated: 2026-11-13
hits: 5
---
A publish run exits 0 -> check the publish output and the tracker, not the exit code (fixed in kit 1fda997 + 711fa46: a finalize crash exits 1; seen again = regression).
