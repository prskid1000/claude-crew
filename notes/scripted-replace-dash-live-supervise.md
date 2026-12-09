---
id: scripted-replace-dash-live-supervise
kind: lesson
load: path
roles: [kitty]
paths: [kitlib/bossy/lib/dash_live.py, kitlib/bossy/lib/supervise_*.py]
source: migrated:LESSONS.md
created: 2026-12-05
updated: 2026-12-09
hits: 1
---
A scripted replace in dash_live / supervise_* misses although the text looks equal -> those files hold invisible private-use marks (U+E000 / U+E001); diff the line by repr first (an Edit and a CRLF replace both matched 0 times)
