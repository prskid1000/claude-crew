---
id: measuring-hook-time-run-whole
kind: lesson
load: start
roles: [kitty]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
Measuring a hook's time -> run it as a whole process under load, including the first call after a compaction, not in-process and idle
**Why:** in-process timing hid 442-755 ms calls (g-b6f7ad2e)
