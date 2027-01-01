"""Plain words for a supervise flag: what the dashboard's Now tab says instead of the flag's own text (which stays in its hover and in
the unfolded row). One rule per flag form; test_dash_tabs reads every flag the kit's code can raise and fails on one without a rule.
Usage: imported by dash_tabs; no CLI of its own. Exit codes: none (library).

Sections: L182-186 _n · L189-208 _fill · L211-216 tidy · L219-233 plain"""
import re

KIT, CO, NONE = 'A kit agent repairs it', 'The coordinator handles it', 'Nothing to do'
SELF = 'It goes on by itself'
T = r'(?P<t>[^\s:,]+)'   # a task, agent or run id
N = r'(?P<n>[\d.]+)'

RULES = [(re.compile(p, re.S), w, a) for p, w, a in (
    # your word
    (r'^DECISION \d+ FYI:', '{c} {n:note|notes} for you to read', 'Read them when you like'),
    (r'^DECISION ', '{c} {n:question waits|questions wait} for your answer', 'Answer in the coordinator session'),
    (r'^DEPLOY (?:ASK|CONFIRM|GO) ' + T, 'A finished change for {t} is not deployed', 'The coordinator asks you, or deploys what you approved'),
    (r'^QA QUESTION · ' + T, 'Test run {t} has a question', CO),
    # tests and tasks
    (r'^kit tests \(full\): ' + N, 'The full kit test run has {n} failed {n:check|checks}', KIT),
    (r'^kit tests', 'The kit test run needs a look', KIT),
    (r'^QA findings on ' + T + r' not being fixed[^:]*: (?P<r>.*)', 'Test findings of task {t} wait for a fix: {r}', 'A builder fixes them in one go'),
    (r'^(?P<n>\d+) new QA bug task', '{n} new test {n:bug has|bugs have} no fix started', 'A builder starts'),
    (r'^(?P<n>\d+) QA bug task\(s\), their cut fix waits', '{n} test {n:bug waits|bugs wait}: the fix was put off', 'The coordinator starts it again'),
    (r'^QA bug tasks: parents not read', 'The list of test bugs could not be read', SELF),
    (r'^(?P<n>\S+) unproven QA finding', '{n} test {n:finding is|findings are} not proven yet', 'The logs of that time are checked'),
    (r'^(?P<n>\S+) task\(s\) failed testing, their cut', '{n} {n:task|tasks} failed testing; the rest of the work was put off', 'The coordinator starts it again'),
    (r'^(?P<n>\S+) task\(s\) failed testing.*?linked: (?P<r>.*)', '{n} {n:task|tasks} failed testing and {n:has|have} no fix yet: {ids}', 'A builder starts, or the fix is linked'),
    (r'^failedTesting views', 'The list of failed tasks could not be read', 'The sign-in to the task tracker is checked'),
    (r'^IN TEST UNTESTED ' + T + r':? *(?P<n>\S+)? h', 'Task {t} is ready to test for {n} h, no test run yet', 'A test run takes it'),
    (r'^LEFT-OUT ' + T, 'Task {t} was left out of its run', 'The next test run takes it'),
    (r'^TASK CLOCK over target, no step stuck: (?P<n>\d+) task', '{n} {n:task takes|tasks take} longer than planned, none is stuck', 'Nothing to do: a stuck one is shown by itself'),
    (r'^TASK CLOCK ' + T + r': investigating ' + N, 'Task {t}: {n} min of looking for the cause, more than planned', 'The coordinator tells the builder to act on what it knows'),
    (r'^TASK CLOCK ' + T + r': no MR at ' + N + r' min(?: \(budget (?P<b>\d+)\))?', 'Task {t} has no finished change after {n} min{b: (planned: |)}', 'The coordinator tells the builder to move on'),
    (r'^TASK CLOCK ' + T + r': not merged at ' + N + r' min(?: \(budget (?P<b>\d+)\))?.*?(?:waits on (?P<r>[^(;]+))?(?: \(|$)', 'Task {t} is not merged after {n} min{b: (planned: |)}{r:, it waits on |}', 'The coordinator tells the builder to move on'),
    (r'^TASK CLOCK ' + T, 'Task {t} takes longer than planned', 'The coordinator tells the builder to move on'),
    (r'^TEST OVER P90: ' + T, 'A test takes much longer than usual: {t}', 'The coordinator looks at it'),
    (r'^QA SLOW: ' + T, 'Tester {t} takes longer than usual', 'The coordinator looks at it'),
    (r'^HELD test items of ' + T, 'Test run {t} has results that were held back and never published', 'The coordinator has them tested again or published'),
    (r'^AREA TASK ' + T, 'Subtask {t} is still open though its work is merged', 'The task tracker is put right'),
    (r'^(?P<n>\S+) kit task\(s\) off the tag rule', '{n} {n:task|tasks} in the tracker {n:has a wrong tag|have wrong tags}', KIT),
    (r'^(?P<n>\S+) MR\(s\) of .*tracked by no task', '{n} merged {n:change belongs|changes belong} to no task', 'The coordinator links them'),
    (r'^untracked-MR watch', 'Merged changes without a task could not be checked', SELF),
    (r'^MR-SPREAD ' + T, 'The parts of task {t} were finished far apart', 'Nothing to do now: the next plan starts them together'),
    (r'^HOLD \S+: .*\(stale: ', 'A task is on hold for work that never started: {id}', 'The coordinator starts it or ends the hold'),
    (r'^HOLD (?P<t>\S+): its checks are green, the host did not merge it', '{t} is ready, but the host did not merge it', 'The coordinator looks at the reason'),
    (r'^HOLD (?P<t>\S+): it is in conflict with ', '{t} conflicts with newer work and is not merged', 'An agent brings it up to date'),
    (r'^HOLD (?P<t>\S+): its change was taken out by ', 'The merged change of task {t} was taken out again', 'It is built again, or the task is closed'),
    (r'^HOLD (?P<t>\S+): its only MRs are closed and ignored', 'Task {t} has no open change left', 'The coordinator adds the new one or ends the task'),
    (r'^HOLD (?P<t>\S+): (?:its (?:MRs were|status was) not read|.* could not be read, so)', 'The state of task {t} could not be read', SELF),
    (r'^MERGE-AFTER ' + T, 'A change of task {t} that waited for another one was not merged', 'The coordinator looks at the reason'),
    (r'^HOLD ' + T, 'Task {t} waits for its review or fix', SELF),
    (r'^LAG ' + T, 'Task {t} is behind its merged work in the tracker', 'The coordinator moves it on'),
    (r'^LAG', 'A task is behind its merged work in the tracker', 'The coordinator moves it on'),
    (r'^NEEDS REVIEW ' + T, '{t} changed after its review', 'It is reviewed again'),
    (r'^NEEDS CANCEL ' + T, 'The scheduled merge of {t} must be cancelled', 'The coordinator cancels it'),
    (r'^CONFIG', 'The kit does not know where a task belongs', KIT),
    (r'^ATTENTION .*no testing-doc link', 'A task has no link to its test guide: {id}', 'The link is added'),
    (r'^DANGLING ' + T, 'The fix for task {t} was sent to work that no longer exists', 'The coordinator sends it again'),
    (r'^BADREF ' + T, 'A change of task {t} is noted wrongly, so the task stands still', 'The coordinator puts it right'),
    (r'^re-armed .* for (?P<t>\S+) .*: FAILED', '{t} could not be set to merge by itself again', 'The coordinator merges it'),
    (r'^track: ', 'A step of the task tracking did not work', 'It is tried again; if it repeats, the coordinator looks at it'),
    (r'\bfailed part way\b', 'A regular check stopped before its end', 'It is started again by itself'),
    (r'^Answered, not yet carried out: area (?P<t>\S+)', 'You answered; {t} has not gone on with it yet', 'The coordinator starts it again with your answer'),
    (r'^area (?P<t>\S+) of run .* ended on decision', '{t} stopped at a question that is still open', 'The coordinator asks you, or passes your answer on'),
    (r'^run \S+: the plan summary .* has no owner yes', 'A plan is being built that you have not said yes to', 'The coordinator shows you the plan'),
    (r'^UNMAPPED STATUS ', 'The task tracker has a status the kit does not know', KIT),
    (r'^MISSING ROLE ', 'The task tracker has no status for a step the kit needs', KIT),
    (r'^ATTENTION ' + T, 'The task tracker did not take a change for {t}', 'The coordinator puts it right'),
    (r'^\S+!\d+ - being handled by', 'A change with a problem is being repaired', NONE),
    (r'^\S+ .*being handled by ', 'A change with a problem is being repaired', NONE),
    # deploys
    (r'^AUTO DEPLOY DUE ' + T, 'The automatic deploy of {t} is late', 'The coordinator starts it'),
    (r'^deploy (?P<t>\S+) held', 'The deploy of {t} is on hold', 'It goes on when the hold ends'),
    (r'^DEPLOY UNKNOWN ' + T, 'It is not known whether a deploy to {t} runs now, so nothing is deployed there', 'It is checked again; the sign-in to that server is looked at'),
    (r'^DEPLOY RETRY ' + T, 'The deploy of {t} must be tried again', 'The coordinator starts it'),
    (r'^DEPLOY FAILED: (?P<t>[^>]*?->\s*\S+)', 'A deploy failed: {t}', 'The coordinator has it tried again or taken back'),
    (r'^DEPLOY IDLE: (?P<t>[^>]*?->\s*\S+)', 'A deploy is ready but nobody finished it: {t}', 'The coordinator finishes it'),
    (r'^(?:FIX DEPLOYED, STATUS STALE|LIVE NOT IN TEST|STATUS) ' + T, 'Task {t} is live but the tracker does not say so', 'The tracker is put right'),
    (r'^ON HOLD ' + T, 'Task {t} is on hold in the tracker', 'A person moves it'),
    (r'^(?:deployed check|deploy intest|deploy plan): ', 'A check of the deployed work did not finish', SELF),
    # agents
    (r'^USAGE LIMIT ', 'Several agents stopped at once, most likely at the usage limit', 'The coordinator starts them again'),
    (r'^STUCK ' + T, 'Agent {t} made no progress for a while', 'The coordinator wakes or replaces it'),
    (r'^STALLED: ' + T, 'Agent {t} waits and nothing will wake it', 'The coordinator wakes it'),
    (r'^HUNG CALL ' + T + r': no answer for ' + N, '{t} has not answered for {n} min, work waits on it', 'The coordinator gets it going again'),
    (r'^WAKE UNREAD: ' + N, '{n} {n:message|messages} to the coordinator not read yet', CO),
    (r'^WAIT OVER CAP: ' + T, 'Agent {t} waits longer than allowed', 'The coordinator looks at it'),
    (r'^DUPLICATE agent ' + T, 'Agent {t} runs twice', 'The newer copy is stopped'),
    (r'^HANDOFF ' + T, 'Agent {t} handed its work over, nobody took it yet', 'The coordinator starts a fresh agent'),
    (r'^ORPHAN: ' + T, 'Work without an agent: {t}', 'It is taken up or closed'),
    (r'^ENV-FIX ' + T, 'A fault of the local test setup waits for repair', KIT),
    (r'^step failed: run ' + T, 'A step of run {t} failed', 'The coordinator starts it again'),
    (r'^(?P<t>\S+).* finished without MRs', 'Run {t} ended without a finished change', 'The coordinator starts it again, unless it was stopped on purpose'),
    (r'^.* in ' + T + r' reported a collision', 'Two agents of run {t} worked on the same files', 'The coordinator lets one finish first'),
    (r'^board entry ' + T, 'Agent {t} ended without signing off', SELF),
    (r'^(?P<t>\S+) has \S+ board entries', 'Agent {t} is listed more than once', SELF),
    (r'^run ' + T + r' at ' + N + '%', 'Run {t} used {n} % of its cost limit', 'No new part starts'),
    (r'^run ' + T + r' silent', 'Run {t} is silent with unfinished work', 'The coordinator goes on with it or closes it'),
    (r'^.* is open while agents still run', 'A stop is on while agents still run', 'The coordinator ends the stop or the agents'),
    (r'^retro due', 'It is time to look back at the last runs', 'The coordinator starts the review of the runs'),
    (r'^USAGE LIMIT', 'The usage limit of Claude is near or reached', 'New work waits until it is free again'),
    (r'^model override', 'Another model is in use for a while', NONE),
    (r'^(?P<t>\S+) \([^)]*\) .*(?:handoff|hand off|token|context|budget|turns)', 'Agent {t} used up its room', 'It hands over to a fresh agent'),
    # what agents cost
    (r'^context: full build / test logs pasted by ' + N, '{n} {n:agent|agents} pasted whole build or test logs', KIT),
    (r'^context: ' + N + r' agents re-read', '{n} {n:agent|agents} read the same file again and again', KIT),
    (r'^context: .*self-check', 'An agent was asked to check its own reading cost', NONE),
    (r'^context: ', 'Agents read more than planned', KIT),
    (r'^guard blocked ' + N, '{n} agent {n:command was|commands were} refused in the last hour', KIT),
    (r'^guard (?:timed out|crashed)', 'The safety check for agent commands had a fault', KIT),
    (r'^SCRIPT-FAULTS', 'The same agent commands fail again and again', KIT),
    (r'^PARITY next batch', 'Parts of the kit are not equal for all tools yet', KIT),
    (r'^kit to-do has ' + N, 'The kit has {n} open {n:job|jobs} for itself', KIT),
    (r'^auto-fixed settings drift', 'A setting of the kit was put right', NONE),
    (r'^(?:prior override|param )', 'The kit put a setting it had learned back', NONE),
    # builds, phones, slots
    (r'^gate: ' + N + ' builds queued', '{n} builds wait for their turn', SELF),
    (r'^gate: (?P<t>\S+) (?P<k>.*?) (?:queued|has waited) ' + N, 'A build or check of {t} waits {n} min for its turn', SELF),
    (r'^(?:gate|builds?)\b.*(?:no live holder)', 'A build runs on though its agent is gone', 'It is stopped'),
    (r"^builds '(?P<t>[^']*)' failed 3 times", 'The same build failed 3 times: {t}', 'The coordinator looks at it'),
    (r'^builds: ' + T, 'Agent {t} builds very often', 'The coordinator tells it to build less'),
    (r'^phone \S+ booted by hand', 'A test phone started by hand is still on', 'Whoever started it closes it'),
    (r'^phone ', 'A test phone is held by an agent that is gone', 'It is set free'),
    (r'^slot \S+ parked', 'A work folder is kept for unfinished work', 'It is taken up or set free'),
    (r'^slot |^.* held by .*: no live holder', 'Something is held by an agent that is gone', 'It is set free'),
    (r'^SHELL CHILD pid ' + N, 'A left-over process (pid {n}) cannot be stopped', 'It is ended by hand'),
    (r'^SHELL ', 'A command runs longer than it should', 'It is ended'),
    (r'^shell sweep failed', 'Running commands could not be checked', KIT),
    (r'^waiting for local AI|^local model', 'The AI model on this PC is slow or did not answer', SELF),
    # the PC
    (r'^RAM: ' + N + r' GB free', 'Memory is short: {n} GB free', 'New work waits; the biggest is closed first'),
    (r'^RAM ' + N + r'%? ?->', 'Memory was {n} % full and was cleaned up', NONE),
    (r'^RAM ' + N, 'Memory is {n} % full', 'New work waits; leftovers are closed'),
    (r'^cleanup: ', 'A leftover could not be cleaned up', 'The coordinator looks at the error'),
    (r'^RAM FLOOR', 'The kit changed how much memory it keeps free', NONE),
    (r'^MEMORY PRESSURE', 'Test servers were stopped because memory was short', 'Fewer agents run at once'),
    (r'^WRITE BUDGET: the kit wrote (?P<n>\S+) GB today \(budget \S+ (?P<b>\S+) GB', 'The kit wrote {n} GB to disk today, the limit is {b} GB', 'Find what writes and stop it'),
    (r'^WRITE BUDGET', 'The kit wrote more to disk than planned', 'Find what writes and stop it'),
    (r'^disk writes', 'The PC writes more to disk than usual', 'Find what writes and stop it'),
    (r'^disk ' + T + r' back to normal', 'Disk {t} has room again', NONE),
    (r'^disk (?P<t>[^\s:]+):?', 'Disk {t} gets full', 'Old files are cleaned up'),
    (r'^PROCESS STARTS', 'How many programs started in the last hour', NONE),
    (r'^file cache flush', 'Memory could not be cleaned up', SELF),
    (r'^storage round failed', 'The disk check did not finish', SELF),
    # local test setup
    (r'^SERVICE DOWN: (?P<t>\S+ \S+)', 'A local test server is down: {t}', 'It is started again'),
    (r'^ERROR SPIKE: \d+ new error.*?(?P<t>[\w.-]+)\.log', 'A local test server writes new errors: {t}', 'A builder or kit agent looks at them'),
    (r'^ERROR SPIKE: (?P<t>[^,:]+)', 'A local test server shows many errors: {t}', 'A builder or kit agent looks at them'),
    (r'^(?:auto-fixed: )?(?P<t>\S+ \S+) (?:failed to start|was down for memory).*FAILED', 'A local test server did not come back: {t}', KIT),
    (r'^(?P<t>\S+ \S+) kept up only by', 'A local test server runs for nobody', 'It is stopped'),
    (r'^RESTART LOOP: (?P<t>\S+ \S+)', 'A local test server keeps restarting: {t}', KIT),
    (r'^START WAITS: (?P<t>\S+ \S+)', 'A local test server waits to start: {t}', SELF),
    (r'^TRAIN (?:WAITS|STALLED): ' + T, 'Loading new code into the local setup {t} is stuck', 'It is started again'),
    (r'^HALF-RESTORED: ' + T, 'The local test data of {t} are only half put back', KIT),
    (r'^(?:MARKS EXPIRED|NO BASELINE MARK|BASELINE EXPIRES|SHORT BINLOG): ' + T, 'The saved start state of the local test data is old or missing', 'It is saved again'),
    (r'^SEED DRIFT', 'The local test data differ from their start state', 'They are loaded again'),
    (r'^DATA GROWTH: (?P<t>\S+ \S+)', 'A test left a lot of data behind: {t}', 'It is removed'),
    (r'^UNKNOWN: ', 'A program the kit did not start uses a test server address', 'The coordinator looks at it'),
    (r'^(?:DEP SOURCE MISSING|DEP STORE UNNAMED|STALE LAYER)', 'Shared program files of the local setup need care', KIT),
    (r'^LOCAL ENV STATUS unread', 'The state of the local test servers could not be read', SELF),
    (r'^runtime ' + T, 'Program {t} runs for nobody', 'It is stopped'),
    # the kit itself
    (r'^(?:JOB (?:STOPPED|LATE)) ' + T, 'A kit change is stuck on its way to main: {t}', 'Its agent or the coordinator goes on with it'),
    (r'^JOB HELD ' + T, 'A kit change waits for a word: {t}', NONE),
    (r'^LAND HELD', 'An agent that is gone blocks new kit changes', 'The coordinator sets it free'),
    (r'^SILENT FAILURE: tracker', 'Changes for the task tracker pile up', 'The sign-in and network are checked'),
    (r'^SILENT FAILURE', 'Some agent results were errors', 'The coordinator looks at them'),
    (r'^outbox', 'A change for the task tracker could not be sent', 'It is entered by hand'),
    (r'^API budget', 'The kit asks the code host and tracker too often', KIT),
    (r'^sweep hit its', 'The last check round ran out of time', 'The missing parts come first next time'),
    (r'^SETTINGS: ', 'The kit changed a setting to what it measured', NONE),
    (r'^state file ' + T, 'A state file of the kit has a problem: {t}', KIT),
    (r'^SETTINGS|^settings drift|^KIT MIRROR', 'Two copies of a kit setting or file differ', KIT),
    (r'^\S+ acknowledged flag\(s\) hidden', 'Some points are hidden because you have seen them', NONE),
    (r'^dashboard|^supervise page', 'This page could not be fully updated', SELF),
    (r'^.*(?:section failed|sweep check .* failed|outcomes sweep failed|param learn failed|the scan did not run|port check unreadable)', 'A part of the last check round failed', KIT),
    (r'^\S+![^\s:]+:? |^\S+!\d+', 'A change could not be merged: {id}', 'Its builder repairs it'),
)]


def _n(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 2.0


def _fill(tpl, m, what):
    g = m.groupdict()
    if what.startswith('DECISION '):   # DECISION a, b, c (..): how many
        g['c'] = g['n'] = str(len(re.findall(r'\bdec-[\w-]+', re.split(r'[(:]', re.sub(r'^\d+ FYI:', '', what[9:]))[0])) or 1)

    def sub(x):
        k, alt = x.group(1), x.group(2)
        if k == 'id':
            i = re.search(r'\S+!\d+|\b[\w-]*\d[\w-]*', what)
            return i.group(0).strip(':,;') if i else ''
        if k == 'ids':
            return ', '.join(dict.fromkeys(re.split(r'\s', p.strip())[0].strip(':,;()') for p in (g.get('r') or '').split(';') if p.strip()))
        v = g.get(k)
        if alt is None:
            return str(v or '').strip(' .;,')
        a, b = alt.split('|')
        if k == 'n':
            return a if _n(v) == 1 else b
        return f'{a}{v}'.rstrip() + (')' if '(' in a else '') if v else b
    return re.sub(r'\s+', ' ', re.sub(r'\{(\w+)(?::([^{}]*))?\}', sub, tpl)).strip(' :')


def tidy(t):
    """A text no rule knows: without paths, commands in brackets and the all-capitals tag, first letter large."""
    s = re.sub(r'(?:[A-Za-z]:)?(?:[^\s:()]*[\\/]){2,}([^\s\\/:()]+)', r'\1', str(t or ''))
    s = re.sub(r'\s*\([^()]*(?:\.py|-\w+ )[^()]*\)', '', s)
    s = re.sub(r'^[A-Z]{3,}(?:[ -][A-Z]{2,})*:?\s+(?=\S)', '', s).strip()
    return s if '-' in s.split(' ')[0] else s[:1].upper() + s[1:]   # a name with a dash stays as it is


def plain(f):
    """(sentence, next step, known) of one flag."""
    what = str((f or {}).get('what') or '')
    fixed = re.match(r'^auto-fixed:\s*(.*)', what, re.S | re.I)
    if fixed:
        w = fixed.group(1)
        if w.startswith('RAM '):
            return plain({'what': re.sub(r'(?s)->.*', '->', w)})
        return tidy(w), NONE, True
    for rx, w, a in RULES:
        m = rx.search(what)
        if m:
            s = _fill(w, m, what)
            return s[:1].upper() + s[1:], a, True
    return tidy(what), CO, False
