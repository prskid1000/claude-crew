---
name: pokey
description: "Load when: testing deployed work on a test env (checky test / verify, or one change checked directly), checky lead setting up a test-only run, or a person testing by hand from a human testing doc. Not when: agents test a batch of deployed tasks -> /testy via bossy; before merge -> envy; static audit -> revy agent; phone lanes -> phoney."
---

**Load when:** the description above (never production).
**Not when:** the description; also fixing what failed -> `crafty` (bugfix wave).
**Hands off to:** `pokey.py finalize` (report, tracker comment, result rule; run by /testy), the coordinator (failedTesting
tasks and new [Bug] tasks -> bugfix wave), the person testing by hand (H1-H3).
**Files** (every file in this folder; read or run each only at its step):

| File | Read / run at |
|---|---|
| `pokey.py` | steps 1-4, 6; L1, L3 (verbs: its header) |
| `<kit>/kitlib/crafty/crafty.py` | step 3 (`check -Step e2e`); L1 Selection (`tracker list/view/owner`; a local env: `envy.py status -Env`) |
| `lib/browser.py` | step 3 (web: read its header first; one logged-in headless Chrome per port) |
| `lib/matrix.py` | step 3 (a UI case at every variant at once; run it, its header prints the usage) |
| `adapters/*`, `lib/*` (port), `video.py` (parts `video_detect.py`, `video_bench.py`, `video_doc.py`) | used by the `pokey.py` / `lib/browser.py` verb that needs them |
| `<kit>/skills/vidy/references/media.md` | task videos (`pokey.py evidence`) |
| `<kit>/skills/checky/references/lead.md` | L0-L3, H0-H3: `checky` lead, the coordinator (a test-only run, Selection) |
| `package.json` | L0: `npm install` in this folder (puppeteer-core) |

## Tester / verifier steps (test environment only, never production)
0. `kitbag.py note inject --role pokey`; [Bug] / task: `crafty.py prior` (FOUND: tracker scope); read each file (the guide,
   the run's `context` / `contextFiles`, source, a saved result) once: facts into notes, then ranges, never whole again;
   a polled output from its last line. Check SQL/MCP tools once; a tool down is never NOT_TESTED (read APIs).
   Only the run's target (run.json `target`, `alsoTargets`; `api` refuses others); no load, stress or request floods on
   a shared env, even when a guide asks.
1. **Seat + board:** `pokey.py seat acquire` (exit 4 = still waiting: rerun); `bossy.py board join -Type checky -Run <run>
   -Area <CODE> -Claims <phone serial>`; CLAIM/DUPLICATE -> stop, report. Phones: `phoney.py acquire|release` (kept over
   waits < 30 min). Local env "pause": stop its checks; "deploy done": re-run.
2. **Deployed?** Before any FAIL: `pokey.py deployed -Mrs <repo>!<iid>,...` per task repo; not deployed -> NOT_TESTED "not
   deployed yet" (all N/A: another product, not undeployed); MANUAL -> lead notes say if live; unresolved -> NOT_TESTED,
   never FAIL.
3. **Test each check:**
   - API: `pokey.py api -Target <t> -As <user> -Method <M> -Path '/...' [-Body '<json>'|@<file>] [-Save <name> -OutDir <abs dir>]`
     (exit 1 on HTTP 0 / >= 400, body still printed). The `-Save` file is `{meta, request, response: {status, headers, body}}`;
     a body over 200 KB is `{_truncated, text}`: read `response.body`, `kitbag.py shape <file>` first.
   - Web: `lib/browser.py` (`session(path=...)`: its screen first; `ui_checks.wait_for(page, text | {selector, gone, url})`,
     never a fixed sleep; `mark`, `shot`, `sheet` (many shots, one Read); `save_net`, `hover_sel`; independent checks: parallel
     runs). UI checks at each variant the change needs, all at once in one browser: `devtools.py matrix-scope <task> --dir
     <wt>` first, then `python -X utf8 lib/matrix.py --task <id> --case <id> --script <case.py> --out <dir> --agent <you>`
     (a context per variant, per-variant results + the `Matrix:` line; a narrow variant opens its collapsed nav first:
     `ui_checks.open_nav(page)`) + `layout_issues(page)`; stated qualities measured (`contrast()`, timings).
   - App: `pokey.py ui dump|tap|tapid|type|swipe|shot|shotmark|wait|log` (`ANDROID_SERIAL=<serial>` on the command).
     E2e: `check -Step e2e`.
   - A human doc row: from the UI only, as its steps say (a backend change: the UI action that triggers it; `api` for
     setup data only). Check id = guide row id; variants
     (V1, V2): `case: <row id>`; rows covered earlier need no NOT_TESTED filler.
4. **Evidence** (below): name each file when you save it; mark every FAIL screenshot (`ui shotmark`, `mark()`, `pokey.py
   annotate`). Each verdict: `crafty.py checkpoint -Agent <CODE> -Run <run> -Step <check id> -Next <its next id> -Evidence
   "<verdict> <file>"` (a restart resumes there; KIT PAUSE: AGENTS.md "Pause"; a beat's HANDOFF: at that check boundary,
   never mid-check). Big module to read: a short `rechy` kind question returns `file:line` facts, never file dumps.
5. **Verdict per check — defects are never notes:**
   - **PASS**: expected behaviour seen. **PASS_WITH_NOTE** only for: (a) guide text stale from later intended work, intent
     holds; (b) cosmetic difference; (c) Expected blocked by platform limit or imprecise wording (check code/lead, quote
     both); (d) false conditional ("not applicable: <condition>", with evidence). `observed` starts with the class: `(b) <why>`.
   - **FAIL**: any defect: 5xx, unexpected 4xx, crash, stuck flow, unsaved data, broken navigation, missing screen, silent
     200 with empty data, wrong answer as fact, restart errors. **`defect`**: `own` = task expected behaviour failed, never
     "pre-existing" (failedTesting -> back to dev); `new` = regression outside change (`X1`... -> [Bug]; one naming its
     checks' pipeline / MR, the task's MR or title: finalize counts it `own`); **`knownBug: <id>`**: an open task tracks it.
   - **Upstream 5xx** (502/503/504 or a killed long turn from a service the change does not touch): check its health and
     restart times (log, a control call). Outage -> NOT_TESTED `tool-down`, re-run after recovery; a real defect there ->
     `defect: new` under that service's owner, one bug per shared cause.
   - **Retests of a fix** fail on the sibling path: run the whole flow end to end and every screen reading the same
     record/rule; date/shift fixes also cross midnight.
   - **NOT_TESTED** only when truly impossible: what you tried, `cause` (`no-mail-sandbox` | `phone-only` |
     `undeployed` | `env-data` | `tool-down`), `env_fix` = the exact blocker + what unblocks it (the owner ask and
     task comment quote it; finalize `-Check` refuses a vague one). An unexercised part of an Expected is its own
     NOT_TESTED check. `phone-only`: after `phoney.py acquire` failed to boot a lane, or hardware the emulator lacks. Env
     switch off on the target: `tool-down` + `decide ask`, never toggled (guard denies it). ONE stronger retry
     (`models.retest`, told your blocker); still NOT_TESTED -> failedTesting; never for "no time".
   - **Local env item** (`localEnv`): no cause is final (envy "Unblock yourself"); coordinator-only fix -> NOT_TESTED with
     `env_fix`: the workflow raises ENV-FIX, retests (`envFixCycles` 2), then holds it, never failedTesting. Env or lane
     failure ("the lane cannot X"): ENV-FIX first, never a waiver (`decide ask` refuses it without `-Diagnostic`); a phone
     lane's limits and their checks: phoney "Lane capabilities".
   - **LLM-driven checks:** ONE run in a fresh session, its answer's UTC time, `window` set; the dev-proven guard and pass
     rate (crafty testing.md "Proof") carry the variance; a tester never reruns it N times; a verifier recreates it to refute.
   - **Flaky**: a FAIL no re-test reproduces stays FAIL, `flaky: true` (own -> failedTesting, new -> [Bug] tagged flaky);
     no PASS_WITH_NOTE.
   - **Kit-caused console errors**: console errors come from `s.net['console']`; `kitCaused: true` (NG05604: the kit browser
     blocks the caching service worker) never fails a check, one naming it is judged on the rest (`(c) kit-caused: NG05604`).
   - **OUT_OF_SCOPE**: only a `qa.outOfScope` channel (run.json `outOfScope` wins), named, its in-app part tested. Part with
     no build on the target (NO-TARGET): local env (`phoney.py build -Local` + a lane), a "local run"; no lane: NOT_TESTED
     `phone-only`.
   - **PENDING**: tested later in another lane (the workflow adds `<code>A`). **findings**: context only.
6. **Leave:** write `results.json` (each `observed`: `<observed> vs <expected>; <evidence>`; retest/audit text: `verify`;
   limits: 40 words per finding, 25 per sentence, 900 per report; same for run.json `envLines`; `results patch` and `-Check`
   share one verdict: an over-40-word `observed` / `what_was_done` is fitted (full text to an evidence file), not refused).
   Run `pokey.py finalize -RunDir <run> -Code <CODE> -Check -FixNames` (scoped retry:
   `-Results results-retry.json`) until exit 0 (missing evidence: save the file or drop the name; duplicate ids: one each;
   `-Check` and publish: `run_in_background`, then a Bash `until` loop (<= 90 s, repeat; a workflow step gets no Monitor
   notice) on its output file's last line `EXIT=<n>`). Kill your
   background shells, `board leave`, release seat / phone, close your tab (`s.done()`, never `kill_session`); return the
   results.

**Result rule** (finalize applies it per task; same for agents and people):
all pass -> **closed** · own check FAILED or not all tested -> **failedTesting** (fallback `inProgress` + comment), one QA
comment (no doc link) names failed / untested checks, why; NO new task · a different defect -> ONE `[Bug] <product> —
<first defect> (+n)` under the ask (the tested task's top-level parent, else the task; one open collector; known `signature`:
duplicate line) · verify `inconclusive` + no request named: WATCH, no [Bug] · `knownBug` FAIL: not own, no task, named in
the result comment · PENDING: open.

**Shared environment:**
- Data prefixed `QA-<CODE>` (app lanes `QA-L<n>-<CODE>`); delete only what you created; an unexpected change may be
  another agent's.
- App setting (never env config) only when a check needs it, restored at once, in `setup_changes`.
- Test logins: `api -As` / `session()` / `ui login` only; never read (`targets.local.json`), deactivated, deleted or
  re-passworded (refused on a local lane: ENV-FIX, the fixer runs `user reset`); missing: `user create` (`SETUP_CHANGE`
  -> `setup_changes`); `seat acquire` SEAT_USER `<login>`: yours for the item (`api -As`, `session(as_=)`, `ui login
  -As`) unless the guide names another; SEAT_USER `shared`: the target's default login.
- One Chrome per target + tenant + user (`session()`: own tab, `relogin(s)` on 401, never log out), <= 2 tabs; app lanes:
  your serial, no `adb kill-server`.

## Evidence
- Where: `<run>/<CODE>/shots` (web `.jpeg`, app `.png`, `.mp4` <= 30 s), `/evidence` (`.json` request/response, `.jsonl`,
  `.log` +-20 lines, DB `{meta, query, rows}` <= 50 rows), `/scripts` (yours, never published).
- Name: `<CODE>-<checkId>[_verify]_<nn>_<what>.<ext>` (`what` lowercase-kebab <= 40 chars; marked copy `-marked`; setup
  evidence `<CODE>-<nn>-<what>`, 00 = before the checks, 90+ = cleanup), e.g. `F2-T4_01_before-edit.jpeg`. List only files
  that exist and are not 0 bytes; open each image with Read first.
- Minimum: a result shot (state change: before + after) per human doc check (`finalize -Check`; "No UI trigger": or a
  `.log`); JSON only from the UI action (`save_net`, app log); FAIL: + the failing call JSON or log; verify: own `_verify`
  files.
- Redaction: helpers write `[redacted]` for auth headers, cookies, tokens, passwords, secrets, keys; prefer QA-created
  records, mask real customer data.

## Human testing doc (a person tests by hand)
H0-H3: `lead.md` "Lead notes file and human testing".

## Lead steps (a test-only run; bossy T1-T4)
L0-L3 (machine setup, run folder, Selection, launch, after the run): `lead.md`.

**Learn:** `bossy.py learn -Skill pokey -Kind <kind> -Text "<what + fix>" -Ref <CODE-check>`.
