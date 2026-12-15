---
id: devtools-py-lives-kitlib-crafty
kind: lesson
load: find
roles: [crafty]
source: agent
created: 2026-12-15
updated: 2026-12-15
hits: 1
---
devtools.py lives at kitlib/crafty/devtools.py, never kitlib/devtools/ -> use that path in commands
**Why:** 3 runs lost a finish round on the wrong path (g-abe90fb0); note only: no guard can guess an invented path
