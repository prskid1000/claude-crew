---
id: unit-spec-mocks-client-request
kind: lesson
load: cue
roles: [crafty]
phases: [code]
paths: [**/*.spec.ts, **/*Test.java]
short: A unit spec mocks the client request: assert its shape against the server's reader (field names, multipart keys) or run one lane call before merge.
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-23
hits: 2
---
a unit spec mocks the client request shape -> assert the shape against the server's reader (field names, multipart keys) or run one lane call before merge (6 signals: spec passed with files doc<i> while server read doc[i].file; 400 found only in the lane)
