---
id: before-run-check-mcp-servers
kind: lesson
load: cue
roles: [pokey]
cues: [pokey\.py prepare]
source: migrated:LESSONS.md
created: 2026-11-13
updated: 2026-12-23
hits: 3
---
Before a run -> health-check each MCP server it uses once and record it in lead-notes.md; a down server (chrome-devtools CONNECT_TIMEOUT in 5 tests): `kitlib/pokey/lib/browser.py`, the API or scripts (a down server left checks untested; T1-T10 retried connects no step needed).
