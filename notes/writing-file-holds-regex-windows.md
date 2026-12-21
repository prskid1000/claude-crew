---
id: writing-file-holds-regex-windows
kind: lesson
load: start
roles: [kitty]
source: migrated:LESSONS.md
created: 2026-11-13
updated: 2026-12-22
hits: 5
---
Writing a file or edit script that holds regex, backslashes or Windows paths -> the Write tool, then run it; never a Bash heredoc (heredocs dropped backslashes, apostrophes and CRLF anchors: 5 missed replaces, broken test regexes).
