---
id: refactor-moving-wrapper-kit-config
kind: lesson
load: cue
roles: [kitty]
cues: [git mv|kitbag\.py (rename|new)]
source: agent
created: 2026-12-22
updated: 2026-12-23
hits: 1
---
A refactor moving a wrapper (kit_config -> _kit.config) can drop its side-effect sys.path insert -> exec'd parts fail at import; grep each moved module for sys.path edits and run the video/exec'd-part tests.
**Why:** video.py broke twice (kitty-w3-55, a2e7d325d)
