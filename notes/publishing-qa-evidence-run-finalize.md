---
id: publishing-qa-evidence-run-finalize
kind: lesson
load: cue
roles: [pokey]
cues: [pokey\.py (finalize|publish)]
source: migrated:LESSONS.md
created: 2026-12-03
updated: 2026-12-23
hits: 6
---
Publishing QA evidence -> `finalize -Check -FixNames -ExpectChecks N` (renames files and every reference in results.json, lists and text), then `publish -FixNames` right after the clean Check; evidence entries are files (a stop between Check and publish left a run unpublished).
