---
id: read-only-db-tool-cannot
kind: lesson
load: cue
roles: [crafty]
phases: [code]
paths: [**/liquibase/**]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-23
hits: 4
---
A read-only DB tool cannot connect -> use the org's read-only fallback and note it in the MR; migration ids come from the coordinator, applied in id order (ids clashed between agents).
