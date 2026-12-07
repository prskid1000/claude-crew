---
id: lib-browser-py-script-killed
kind: lesson
load: start
roles: [pokey]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-04
hits: 1
---
a lib/browser.py script is killed by timeout or Stop-Process -> release its tab lease (browser release) before the next session() (tab stays leased; later session() blocks 300 s with all 8 tabs busy)
