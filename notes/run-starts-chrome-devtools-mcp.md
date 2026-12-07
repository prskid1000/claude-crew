---
id: run-starts-chrome-devtools-mcp
kind: lesson
load: start
roles: [pokey]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-04
hits: 1
---
a run starts and chrome-devtools MCP may be down (CONNECT_TIMEOUT seen in 5 tests) -> health check the MCP once at run start; use kitlib/pokey/lib/browser.py when it is down (repeated connect failures in T1-T10 though no step needed it)
