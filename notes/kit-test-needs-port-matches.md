---
id: kit-test-needs-port-matches
kind: lesson
load: start
roles: [kitty]
source: migrated:LESSONS.md
created: 2026-11-22
updated: 2026-11-22
hits: 1
---
A kit test needs a port or matches a CLI flag -> use a free port from TcpListener 0 and -cmatch (fixed port 3307 and case-insensitive match broke the test)
