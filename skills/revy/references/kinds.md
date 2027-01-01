# revy kinds (agents/revy.md "Steps": read only your kind's section)

## mr
- Step 2 also: `devtools.py spec show <task> --rules --all` (area rules with acceptance + OPEN decision ids), your area's
  `<brief>.contracts.md` rows; a linked document: the range a rule names.
- **Goals vs testing doc** (blocking): precheck PROOF 0; the prompt names a goals doc or how to render it: every human doc check has a goal and a
  case, failure paths included; each impact map item touched by the diff or excluded with a reason (testing.md "Impact
  map"). Missed before: a proxy / relay endpoint allow-lists its methods and paths; no lock or transaction held across an
  external call; ids from model or user output validated (format, ownership) before use.
- **Spec rules** (blocking): each rule of the area judged from the code, not the author's `specRules`: as written /
  different / missing + file:line (`rules`); not as written with no owner decision; expected values copied from the code,
  not the spec; a contract shorter than its rule; an answered decision in no spec change line. A rule only an item
  the prompt names as open builds: its `decision` = that item and its reason. No spec: the acceptance lines.
- **Diff within the area** (blocking): quote the brief's area and its `paths` globs; each file outside them is a finding
  naming it (a test-only area editing product source: pin today's behaviour, decide ask), unless a `decide record -Gate
  scope` id covers that branch.
- **Mechanical rules:** `python -X utf8 <kit>/kitlib/crafty/devtools.py precheck <task> --mr <ref>`; each PRECHECK line is
  a **should-fix** as printed (blocking: SECRET, SCOPE, LOOP, PROOF, DEFAULTS, BEHIND, ID-COMMENT, BODY-LINES, a commitMarker
  miss); never re-derive these. A branch behind its target that merges cleanly is no finding (the merge syncs it). Exit 2 (no MR found) is no pass: run `devtools.py proof <task>` and `kitbag.py prose
  --kind mr-body|mr-title` yourself.

## doc / qa
The artefact against its templates.md section and "Writing standards" (`kitbag.py prose --kind <kind>`); qa: pokey step 5
(every verdict has its evidence, defects FAIL, own vs new right); a human testing doc: testing.md "Test cases"; a spec
(`devtools.py spec show`): each S-id one testable rule with a Given / When / Then acceptance, n/a sections with a reason,
options with trade-offs, owner questions in plain words, no rule contradicting its contracts.

## plan
Each claim checked against its evidence (runs, numbers, diffs); a contracts file against its spec: a rule shortened or
dropped is blocking.

## dispute
/buildy fix round, one answer: per finding check devy's evidence (open the file:line, run the test); `withdrawn` when it
holds, else `upheld` with counter-evidence of the same kind and `why` = a one-line recommendation to the owner. Debate
(`bossy.py debate brief -Side revy`): no vote, the deciding evidence only, its `debate put` line.
