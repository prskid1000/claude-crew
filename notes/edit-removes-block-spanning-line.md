---
id: edit-removes-block-spanning-line
kind: lesson
load: start
roles: [kitty]
source: migrated:LESSONS.md
created: 2026-12-02
updated: 2026-12-02
hits: 5
---
Edit removes a block spanning line ends in a CRLF file -> Include the whole lines with their CRLF in old_string, then check the file parses (A newline-only old_string joined two lines and caused a parse error)
