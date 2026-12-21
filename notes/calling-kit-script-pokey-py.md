---
id: calling-kit-script-pokey-py
kind: lesson
load: start
roles: [pokey]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-22
hits: 4
---
Calling a kit script (pokey.py prepare, results patch) from Bash -> `python -X utf8 <kit>/kitlib/pokey/pokey.py <verb>` with the JSON in single quotes; never the script in command position or a stdin heredoc (guard denied it 13x on 2026-11-19 and 4x in tests).
