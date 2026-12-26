---
id: retrying-payment-call-keep-idempotency
kind: lesson
load: start
roles: [devy]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
Retrying a payment call -> keep the idempotency key; change it only after an answer the provider stores (Stripe 400/402); count only 4xx as server refusals, never 5xx/408/429
**Why:** double charge risk and 500s counted as refusals (g-f3801846, g-7dc4261e)
