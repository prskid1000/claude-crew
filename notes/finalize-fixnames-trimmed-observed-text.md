---
id: finalize-fixnames-trimmed-observed-text
kind: lesson
load: cue
roles: [checky]
cues: [pokey\.py finalize]
source: agent
created: 2026-12-18
updated: 2026-12-23
hits: 1
---
finalize -FixNames trimmed observed text 42->40 words in the Check step (full text kept in *_90_full-observed.txt) -> keep -FixNames output verbatim or point to the full-observed file in the finding line
**Why:** 2x trimmed observed text caused re-check friction (g-fec67ffc)
