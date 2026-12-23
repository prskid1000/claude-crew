---
id: finalize-check-results-results-retry
kind: lesson
load: cue
roles: [pokey]
cues: [pokey\.py finalize]
source: migrated:LESSONS.md
created: 2026-11-18
updated: 2026-12-23
hits: 1
---
finalize -Check -Results results-retry.json on a scoped retry -> check only rows in the retry file; expect docgaps to flag rows it does not cover and publish with the item results.json check instead (3 signals: false doc-check failures on unpublished rows)
