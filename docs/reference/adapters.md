# Adapters
Reference behind the [README](../../README.md).

## Adapters
One interface per kind, chosen by config; `command` = your CLI per verb (`{placeholders}` in, JSON out); `kitbag.py new adapter
<kind> <name>` scaffolds one. Vendor adapters sit in `skills/crafty/adapters/` and load only when config selects them (env vars
/ keys: each file's header). Registry: `skills/crafty/parity.json` (per family: verbs, caps, fallbacks, declared gaps);
`kitbag.py parity [--json]` prints adapter x verb (native, config, fallback, gap); lint PARITY fails a verb with neither.
`kitbag.py parity next [--n 3]`: the cells to close next (kit-admin.md "Parity"); supervise ACT `PARITY next batch` only with
`steps.flags.parity: on` (default off: kitty keeps parity per adapter change). `kitbag.py faults [next]`: agents' failed
commands -> recurring script-fault items (ACT `SCRIPT-FAULTS`; guard: `adapters/guard-scripts.ps1`).
