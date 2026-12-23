---
id: local-db-drift-leftover-table
kind: lesson
load: cue
roles: [envy]
cues: [envy\.py|liquibase]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-23
hits: 2
---
Local DB drift (leftover table, missing definer or grant, orphan FK refs) fails migrations -> ENV-FIX (kitty NULLs the orphans, drops a half-added column, or `envy.py restore -Mark <mark>` / `seed`), never fix the shared DB by hand (a failed FK changeSet leaves a half-added column).
