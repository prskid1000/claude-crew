---
id: re-reviewing-word-list-regex
kind: lesson
load: start
roles: [revy]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
Re-reviewing a word-list or regex guard fix -> probe 8+ other wordings of the same case with origin/main's verdict; the author's test repeats only the reported ones
**Why:** guard text fixes passed tests and still matched real failures (g-08db1731, g-a0c49e03, g-2aadc16a)
