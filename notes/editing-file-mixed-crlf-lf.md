---
id: editing-file-mixed-crlf-lf
kind: lesson
load: start
roles: [crafty]
phases: [code, local]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-01
hits: 5
---
Editing a file with mixed CRLF / LF -> use the Edit tool + `git diff`, or a script with absolute paths (`-Raw .Replace` with `n no-ops, `[IO.File]` relative paths use the process cwd, python without newline='' drops CRLF).
