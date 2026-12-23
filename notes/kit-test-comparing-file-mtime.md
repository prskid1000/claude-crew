---
id: kit-test-comparing-file-mtime
kind: lesson
load: start
roles: [kitty]
source: agent
created: 2026-12-23
updated: 2026-12-23
hits: 1
---
kit test comparing a file mtime with time.time() in one fast test flakes on Windows -> compare against os.stat of a file written in the same test, or sleep past clock grain
**Why:** train BOUNCED once, flaky under load
