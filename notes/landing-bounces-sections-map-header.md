---
id: landing-bounces-sections-map-header
kind: lesson
load: cue
roles: [kitty]
cues: [bossy\.py land |git rebase]
short: A landing bounces on a Sections-map header conflict: rebase, take HEAD's header line, regenerate it (kitbag.py sections --fix), never hand-merge it.
source: agent
created: 2026-12-23
updated: 2026-12-23
hits: 1
---
Landing bounces on Sections-map header-only conflicts after other kits land -> rebase, take HEAD for the header line, then regenerate it with kitbag.py sections --fix; never hand-merge it
**Why:** KA8-53 bounced 3x on header conflicts
