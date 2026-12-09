---
id: revy-has-no-write-tool
kind: lesson
load: start
roles: [revy]
source: agent
status: new
created: 2026-12-09
updated: 2026-12-09
hits: 1
---
revy has no Write tool and the inline cap is 8 lines -> run kit pytest via crafty.py gate -Dir <wt> -Cmd pytest; keep checks to 8 lines or ask the coordinator
**Why:** 4 signals: dead-code scans squeezed, check refuses kit
