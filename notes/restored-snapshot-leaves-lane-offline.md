---
id: restored-snapshot-leaves-lane-offline
kind: lesson
load: start
roles: [phoney]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-04
hits: 1
---
A restored snapshot leaves a lane "offline" in adb -> `phoney.py avd reset -Lanes <name> -Level cold` (a warm reset keeps the offline state).
