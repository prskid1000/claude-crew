---
id: node-qa-script-wrap-try
kind: lesson
load: cue
roles: [pokey]
cues: [browser\.py|\bnode]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-23
hits: 3
---
A node or lib/browser.py QA script -> wrap it in try/finally s.done(); after a timeout or hard kill run `bossy.py release -Agent <id>` before the next session() (leased tabs, 8 max, made session() block 300 s).
