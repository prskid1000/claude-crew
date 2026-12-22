---
id: shared-test-helper-commit-pushes
kind: lesson
load: start
roles: [kitty]
source: agent
created: 2026-12-22
updated: 2026-12-22
hits: 1
---
A shared test-helper commit pushes a test file over its token BUDGET on origin/main -> every kit pre-commit then warns and the next edit of that file is refused; run kitbag.py budget on the file before landing helper moves, trim comments first.
**Why:** 2 kitties blocked on every commit after 2e2874f69
