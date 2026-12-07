---
id: finalize-check-results-results-retry
kind: lesson
load: start
roles: [pokey]
source: migrated:LESSONS.md
created: 2026-11-18
updated: 2026-11-18
hits: 1
---
finalize -Check -Results results-retry.json on a scoped retry -> check only rows in the retry file; expect docgaps to flag rows it does not cover and publish with the item results.json check instead (3 signals: false doc-check failures on unpublished rows)
