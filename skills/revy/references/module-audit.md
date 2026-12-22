# Module audit (revy kind module)

Read by: revy kind module (one folder, feature or service; findings only, no code changes).

0. Run `python -X utf8 <kit>/kitlib/crafty/devtools.py findings schema` (key formats, an example, the profile shape). The
   profile is `<kit>/org/projects/<project>.md`, else `<kit>/skills/crafty/projects/<project>.local.md`; with none, return a
   draft in that shape for the caller to save. Golden rule: every finding cites evidence or is marked unverified; a wrong
   finding costs more than a missing one.
1. Scope: **Bug** (wrong output for a defined-correct input: logic, validation, race, leak, crash); **Performance** (N+1,
   leaked listeners, redundant renders, missing batch or index, oversized payloads, blocking I/O, unbounded caches); **Tech
   Debt** (duplication, type gaps, dead code, fragile APIs, schema standardisation, risky patterns, old or vulnerable deps).
   A schema absence is never a Bug. Functional Gap, UX and Reporting get `in_scope: "No"`, `product_decision: "Yes"`. Never
   invent features.
2. Evidence, strongest first: live or test data, code (`file:line`), DB / API schema, docs, git history. Map the module
   across layers and walk each area (settings, master data, transactions, calculations, sync, reports, jobs, API, schema).
   For a large module the caller runs one revy (kind module) per layer, then one more merges, dedupes and assigns ids. Read
   code in place (checkout or existing worktree; another ref: `git grep <pattern> <ref>`, `git show <ref>:<path>`); never
   copy a source tree into your agent folder.
3. False-positive pre-flight, per candidate:
   - Confirmed in code or data? If not, `current` starts `(unverified)` and severity is at most Medium.
   - Intended by docs, a setting, a decision or the by-design list?
   - Fixed on a branch or open MR (`git log --all --since=6.months --grep=<topic>`)?
   - Is the "missing" field required for this record type? Grep all layers before calling anything missing.
   - Default-OFF is often deliberate; a config state is not a product bug; never count twice ("Overlaps GAP-00X").
4. Severity: Critical is silent financial or data corruption, a security breach or an outage (code or live-data evidence
   only); High is wrong results or data loss in normal use; Medium is an edge case, recoverable, or indirect evidence; Low is
   cosmetic or latent.
5. Return the findings; you write no file (the caller saves `<module>.json` in the profile folder, else
   `<runtime>/work/audits/<project>/`). One array; each finding has exactly the 23 string keys `id`
   (`<MODULE>-<BUG|PERF|REF|GAP|UX|RPT>-NNN`), `module`, `area`, `title`, `subtype`, `source`, `layer`, `type`, `in_scope`,
   `severity`, `current`, `expected`, `suggested_fix` (1-2 sentences), `business_impact`, `root_cause`, `customer_impact`
   (in scope), `why_today`, `why_not_prod` (`(inferred)` unless evidenced), `db_migration`, `code_location`,
   `product_decision`, `effort`, `existing_notes`. The caller runs `devtools.py findings validate <file>` (= `schema
   problems: none`), `findings summary <file> --sources "<used>"`, `devtools.py doc` (HTML).
6. The reviewer of the findings turns accepted ones into a /buildy brief (bossy step 2) or bug tasks, and a false positive
   into a line in the profile ("Known by-design" or "Review lessons"). A lesson for any codebase: `kitbag.py note save "..."
   --role revy`.
