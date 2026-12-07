---
id: unit-spec-mocks-client-request
kind: lesson
load: start
roles: [crafty]
phases: [code, local]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-04
hits: 2
---
a unit spec mocks the client request shape -> assert the shape against the server's reader (field names, multipart keys) or run one lane call before merge (6 signals: spec passed with files doc<i> while server read doc[i].file; 400 found only in the lane)
