---
id: editing-file-mixed-crlf-lf
kind: lesson
load: cue
roles: [crafty, kitty]
cues: [sed -i|perl -[pi]|newline=]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-23
hits: 21
---
Editing a CRLF or mixed-ending file -> the Edit tool, then `git diff`; a block spanning line ends: old_string holds the whole lines; a scripted edit: python with newline='' and absolute paths, never sed -i (it rewrites LF); then check the file parses (a newline-only old_string joined two lines).
