---
id: test-asserts-formatted-dates-times
kind: lesson
load: cue
roles: [crafty]
phases: [code]
paths: [**/*.spec.ts, **/*Test.java, **/test_*.py]
short: A test on formatted dates, times or currency: pin the locale in the test or assert the locale-independent value.
source: migrated:LESSONS.md
created: 2026-12-05
updated: 2026-12-23
hits: 2
---
A test asserts formatted dates, times or currency (AM/PM, AED 12.50) -> pin the locale in the test or assert on the locale-independent value (assertions passed only on en-US runners after formatting moved to the visitor locale).
