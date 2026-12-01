# Budget and handoff
Reference behind the [README](../../README.md).

## Models and handoff
The rule: [configuration.md](configuration.md) `budget`; per-tool defaults: `kit.example.json` `budget`. Models (`MODELS` in
each workflow; `agents[].model` / `items[].model` win; owner 2026-11-26): build, fix, docs, test, debate, `complex` = sonnet;
review, verify, audit, spike, one stronger retry = opus; steps (ci, ship, track, close, learn) = haiku. Agents spawned by hand:
their agent file's `model`.

Handoff: the first of 80% x the tool's cap and `budget.agentCap.<role>`; kit sized to min(`budget.window`, the cap) (past:
WATCH; self-check: C1).

## Context plan
Per session (`bossy.ps1 usage -Context`): kit instructions target 30k, max 50k (`budget.instructions`); the others: the role's
p90 (`usage.context.slice.<key>`); over: WATCH with its rule, then ACT. Rules: LESSONS.md "Decisions".
