"""practice_capture: the practice-learning store (plan P1): owner turns (the UserPromptSubmit hook) -> <state>/practice/events.jsonl, the
kit's outward actions (adapters.invoke writes, wt push, the land train, pokey api writes, envy restart) -> kit-actions.jsonl; the world
(P2 C3: the supervise beat's own host / ci / tracker answers, tapped in adapters.invoke) -> person events in world.jsonl, attributed
against the ledger and deduped; compact lines, scrubbed (_kit.log.mask). The store, the action ledger and the tap: _kit/practice_ledger.py
(read() is the P3 API). No model, no network call of its own; prints only the block that drops an agent's WAITING notice and the
WAKE lines of an ended wake wait.
Usage: python -X utf8 <kit>/kitlib/bossy/lib/practice_capture.py hook < hook input (settings.json UserPromptSubmit); or import
poll / turn_row. Exit codes: 0 always (fails open: a fault goes to the kit fault log).
Sections: L20-56 owner turns · L59-143 world (C3) · L146-243 hook"""
import json, os, re, sys, time
import os.path as osp

KITLIB = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
if KITLIB not in sys.path:
    sys.path.insert(0, KITLIB)
from _kit.practice_ledger import (FAMILY, GRACE, HAND, KEEP_DAYS, REDO, _KNOWN, _file, _key, _norm, _poll_file, _t, agent,   # noqa: E402,F401
                          append, fault, read, record_action)   # record_action: wt, deploy_merge, kit_admin, envy and pokey import it from here


# ---- owner turns: tags, ids, env and urgency words by cheap rules
TAGS = (('correction', r"^(no|nope|wrong|not (that|this|what)|that'?s (wrong|not)|i (said|told|meant|asked)|why did you|instead|actually|undo|revert)\b"
                       r"|\b(not what i|you (missed|forgot|broke|didn'?t)|should (be|have)|i told you)\b"),
        ('override', r"\b(skip|waive|anyway|regardless|even if|just (do|merge|deploy|push|go)|go ahead|force|don'?t wait|no need to|without (asking|testing|waiting))\b"),
        ('repeat-ask', r"\b(again|still|already (said|told|asked)|as i said|how many times|any (progress|update))\b|^(progress|status|update)\W*$"),
        ('question', r"\?\s*$|^(what|why|how|when|where|who|which|is|are|can|could|do|does|did|will|should|has|have)\b"))
IDS = r"(?<![\w/.-])(?:[A-Z][A-Z0-9]{1,9}-\d+|[#!]\d+|(?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{9,13})(?![\w-])"
ENV = r"\b(?:[a-z0-9]+-)?(?:local|dev|qa|uat|staging|stage|preprod|prod|production)\b"
URGENT = r"\b(?:urgent(?:ly)?|asap|immediately|right (?:now|away)|hotfix|critical|blocker|blocking|today|tonight|priority|p[0-2]|customer|client)\b"
_GAP = r'(?:(?!</?task-notification>|<summary>|</?result>).)*'   # one notice, one result: a quoted notice breaks the match
WAITING = (r'\s*<task-notification>' + _GAP + r'<summary>Agent "(?:(?!</summary>)[^\n])*" is waiting on its own background work</summary>' + _GAP
           + r'<result>(?P<said>' + _GAP + r')</result>' + _GAP + r'</task-notification>\s*')
NOTICE = (r'\s*<task-notification>' + _GAP + r'<output-file>(?P<file>[^<>\n]+)</output-file>' + _GAP + r'<summary>Background command "[^\n]*</summary>' + _GAP
          + r'</task-notification>\s*')
WAKE_CHARS = 9000   # param-ok: under the 10,000 characters Claude Code shows whole of a hook's context
WAIT_LINE = r'(?m)^\W{0,3}WAITING: *(\S.*)'   # a last report under the same summary has no such line
ASKS_WHO = r'(?i)\b(?:owner|coordinator|your?|(?:a|the) (?:person|human|user))\b(?!-)|^(?:needs?|blocked)\b|\bI (?:also )?need\b|\b(?:am|is|are) blocked\b'
SKIP = r'^\s*<|bossy\.py supervise -Brief'   # injected notices and the heartbeat cron prompt: no owner turn
PROSE = ((r'(?i)\b(pass(?:code)?|otp|NAMES)\b(\s+(?:is\s+)?|\s*[=:]\s*)(?:"[^"]*"|\'[^\']*\'|\S+)', r'\1\2[redacted]'),   # NAMES: log.NAMES
         (r'\+\d[\d ().-]{7,}\d|\b\d{10,}\b', '[phone]'))   # chat secrets without key=value and phone numbers (log.mask covers the rest)


def turn_row(text, prior=()):
    """The event of one owner turn: at, t (tags), x (scrubbed, <= 300 chars), ids, env, u (urgency), h (text hash); prior = earlier rows."""
    from _kit import log, paths
    text = re.sub(r'\s+', ' ', text).strip()
    for rx, to in PROSE:
        text = re.sub(rx.replace('NAMES', log.NAMES), to, text)
    text = log.mask(text)   # ids and words come from the scrubbed text only
    low = text.lower()
    h = paths.fnv(re.sub(r'[^\w ]', '', low))
    tags = [k for k, rx in TAGS if re.search(rx, low)]
    if h in {r.get('h') for r in prior} and 'repeat-ask' not in tags:
        tags.insert(0, 'repeat-ask')
    uniq = lambda xs: list(dict.fromkeys(xs))[:10]
    return {'at': paths.kit_stamp(), 't': tags or ['instruction'], 'x': text[:300],
            'ids': uniq(re.findall(IDS, text)), 'env': uniq(re.findall(ENV, low)), 'u': uniq(re.findall(URGENT, low)), 'h': h}


# ---- world (C3): the tapped rows judged and deduped on the supervise tick
def judge(r, acts):
    """-> (agent | person | unknown, redo). A ledger match in the event's window is the kit's (a '' row: a person ran the kit verb);
    a hand-started pipeline is a person's; any other pipeline without a match (schedule, MR event, child, trigger) is unknown.
    redo: a person's event on an id / sha an agent acted on in the look-back (a strong kit-scope signal)."""
    t, sha, rid = _t(r.get('at')), r.get('sha') or '', _norm(r['id'])
    lo, hi = (_t(r['prev']), t) if r.get('prev') else (t - 86400, t + GRACE)   # a tracker move: since the last status seen; else a deploy's day
    same = lambda s: len(sha) >= 7 and len(s) >= 7 and (s.startswith(sha) or sha.startswith(s))
    ided = lambda x, fam: x.get('k') in fam.get(r['k'], ()) and rid in {_norm(i) for i in x.get('ids') or []}
    m = [x for x in acts if same(x.get('sha') or '') or same(x.get('mc') or '') or ided(x, FAMILY)]
    redo = any(x.get('a') for x in m) or any(x.get('a') for x in acts if ided(x, REDO))
    if r.get('by'):
        return r['by'], redo
    if r.get('src') in HAND:
        return 'person', redo
    now_m = [x for x in m if lo < _t(x.get('at')) <= hi]
    if now_m:
        return ('agent' if any(x.get('a') for x in now_m) else 'person'), False
    repo = rid.split(':')[0]
    if r['k'] == 'pipeline' or (r['k'] == 'push' and any(   # an auto-merge waiting on CI: its merge commit is not known yet
            x.get('st') == 'opened' and x.get('k') in ('merge', 'deploy.merge') and lo < _t(x.get('at')) <= t and
            repo in {_norm(i).split('!')[0] for i in x.get('ids') or []} for x in acts)):
        return 'unknown', False
    return 'person', redo


def poll(now=None):
    """The supervise sweep's tick: spool + held rows -> deduped (kind + id + sha + time bucket; a merge commit's push = its merge), judged
    after GRACE; person events -> world.jsonl; the state is written only on a change. An event before the first tick ('since') is
    history; a task's first status is its baseline. Returns {person, agent, unknown, held}."""
    from _kit import jsonio
    now = now or time.time()
    f, sf = _file('spool'), _poll_file()
    st = jsonio.read_json(sf, {}) or {}
    before = json.dumps(st, sort_keys=True)   # the loop changes seen / st in place
    since, rows, take = float(st.get('since') or now), list(st.get('hold') or []), f + '.take'
    if osp.exists(f) and not osp.exists(take):   # a crashed tick's .take goes first; the new spool waits
        os.replace(f, take)
    for ln in open(take, encoding='utf-8', errors='replace') if osp.exists(take) else []:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get('k') and r.get('id') and (r.get('k') != 'tracker.status' or r.get('st')):
            rows.append(r)
    acts = [x for x in read('actions') if now - _t(x.get('at')) < KEEP_DAYS * 86400]
    rows += [{'k': 'env.restart', 'id': i, 'at': x['at'], 'by': 'person'} for x in acts   # a person's own shell ran envy restart
             if x.get('k') == 'env.restart' and not x.get('a') for i in x.get('ids') or []]
    seen, tst, hold, out, n = st.get('seen') or {}, st.get('st') or {}, {}, [], {'person': 0, 'agent': 0, 'unknown': 0}
    merges = {f"sha|{r['sha']}" for r in rows if r.get('k') == 'merge' and r.get('sha')}   # a merge commit's push is the merge
    for r in rows:
        if r.get('k') == 'tracker.status' and not r.get('prev'):
            old = tst.get(r['id'])
            if not old or old['st'] != r['st']:
                tst[r['id']] = {'st': r['st'], 'at': r.get('seen')}
            if not old or old['st'] == r['st']:
                continue   # first sight: the baseline; the same status: no change
            r['prev'] = old['at']
        r['at'] = r.get('at') or r.get('seen')
        t, key = _t(r['at']), _key(r)
        if now - t > KEEP_DAYS * 86400 or key in seen or (r['k'] == 'push' and any(f"sha|{r.get('sha')}" in s for s in (merges, seen))):
            continue
        hist = t < since - GRACE   # before the first tick: history
        if not hist and now - t < GRACE:
            hold[key] = r
            continue
        seen[key] = now
        if r['k'] == 'merge' and r.get('sha'):
            seen[f"sha|{r['sha']}"] = now
        if hist:
            continue
        by, redo = judge(r, acts)
        n[by] += 1
        if by == 'person':
            out.append({**{k: r.get(k) for k in ('at', 'k', 'id', 'sha', 'src', 'st')}, 'redo': redo or None})
    for o in out:
        append('world', o)
    new = {'since': since, 'seen': {k: v for k, v in seen.items() if now - v < KEEP_DAYS * 86400}, 'hold': list(hold.values()),
           'st': {k: v for k, v in tst.items() if now - _t(v.get('at')) < 30 * 86400}}   # param-ok: a task untouched for a month re-baselines
    if json.dumps(new, sort_keys=True) != before:
        jsonio.write_atomic(sf, json.dumps(new, separators=(',', ':')))
    if osp.exists(take):
        os.remove(take)
    _KNOWN.clear()
    return {**n, 'held': len(hold)}


# ---- hook: UserPromptSubmit -> one event (owner sessions only: no agent id, no agent env)
def crew_run(j):
    """A --agent session of a kit crew agent (a local or headless crew run); a custom main-thread agent is the coordinator's session."""
    at = str(j.get('agent_type') or '') if isinstance(j, dict) else ''
    return bool(at) and osp.isfile(osp.join(osp.dirname(KITLIB), 'agents', f'{at}.md'))


def only_waits(text):
    """True: one agent's interim notice with a `WAITING: <what>` line (skills/crew/SKILL.md "Waits"), whatever else it tells: its last report
    repeats it. False when it waits for a person's word nobody was asked for: a decision it names has no record, or it names none."""
    m = re.fullmatch(WAITING, text, re.S)
    line = m and re.search(WAIT_LINE, m['said'])
    if not line:
        return False
    from _kit import paths
    from bossy.lib.wake import DEC
    if not all(osp.isfile(osp.join(paths.kit_path('decisions'), f'{i}.json')) for i in DEC.findall(m['said'])):
        return False
    return bool(DEC.search(line[1])) or not re.search(ASKS_WHO, line[1])   # an open ask rings itself (wake wait), an answered one wakes its agent


def wake_lines(text):
    """The WAKE lines of an ended `bossy.py wake wait` from its notice's output file, '' for any other text or command: they save the coordinator the Read."""
    m = re.fullmatch(NOTICE, text, re.S)
    if not m or not re.search(r'[\\/]tasks[\\/][\w-]+\.output$', m['file']):
        return ''
    try:
        with open(m['file'], encoding='utf-8', errors='replace') as h:
            said = h.read(WAKE_CHARS + 1)
    except OSError:
        return ''
    if not said.startswith('WAKE '):
        return ''
    return said.strip() if len(said) <= WAKE_CHARS else f"{said[:WAKE_CHARS]}\n(cut: the rest is in {m['file']})"


def hook(j):
    """One owner turn -> its event. An agent's notice that it only waits -> the block JSON: no coordinator turn (5% of all tokens, 2026-12-24).
    The notice of an ended wake wait -> its WAKE lines as context."""
    text = str(j.get('prompt') or '')
    if not j.get('agent_id') and only_waits(text):
        return json.dumps({'decision': 'block', 'reason': 'an agent only waits: its next notice comes'})
    if not j.get('agent_id') and (said := wake_lines(text)):
        return json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': said}}, ensure_ascii=False)
    if not text.strip() or j.get('agent_id') or crew_run(j) or agent() or os.environ.get('KIT_RUN') or re.search(SKIP, text):
        return
    f, prior = _file('events'), []
    if osp.exists(f):
        with open(f, 'rb') as h:
            h.seek(max(0, osp.getsize(f) - 16384))
            for ln in h.read().decode('utf-8', 'replace').splitlines()[-30:]:
                try:
                    prior.append(json.loads(ln))
                except ValueError:
                    pass   # the cut first line
    append('events', {**turn_row(text, prior), 's': str(j.get('session_id') or '')[:8]})


def unrecorded_line():
    """One line when owner turns (not plain questions) came in since the newest decision record: count and time only, no text; '' when none (no model call)."""
    from _kit import paths
    from _kit.status import read_json_files
    from bossy.lib.kit_admin import crew_rx
    crew = crew_rx(rule=True)   # a pending ask, a rule or a crew answer is no owner word
    last = max([str(d.get('answeredAt') or '') for d in read_json_files(paths.kit_path('decisions')) if d.get('status') == 'answered' and d.get('kind') != 'envfix'
                and d.get('source') != 'rule' and not re.match(crew, str(d.get('by') or ''))] or [''])
    n = len([r for r in read('events', last) if r.get('t') != ['question']]) if last else 0
    return f'{n} owner messages since the last decision ({last[11:16]} UTC): record each that changes behaviour (decide record -Gate other -Task <id>), or none (-Item none)' if n else ''


def notice(raw):
    """SessionStart hook text from its raw input: the unrecorded line as hook JSON; '' for a crew run or none (bad input: the line still)."""
    try:
        sj = json.loads(raw or '{}')
    except ValueError:
        sj = {}
    nl = '' if crew_run(sj) else unrecorded_line()
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': nl}}, ensure_ascii=False) if nl else ''


if __name__ == '__main__' and sys.argv[1:] == ['notice']:   # SessionStart hook (startup, compact): one JSON line, its context reaches the coordinator
    try:
        import threading
        box = []
        if sys.stdin and not sys.stdin.isatty():   # a pipe nobody closes: 2 s, not a hang (as health)
            th = threading.Thread(target=lambda: box.append(sys.stdin.buffer.read()), daemon=True)
            th.start()
            th.join(2)   # param-ok: hang bound
        print(notice(box[0].decode('utf-8', 'replace') if box else ''), end='')
    except Exception as err:   # noqa: BLE001 (fails open: logged)
        fault(err)
    sys.exit(0)
if __name__ == '__main__' and sys.argv[1:] == ['hook']:
    try:
        print(hook(json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace') or '{}')) or '', end='')
    except Exception as err:   # noqa: BLE001 (fails open: logged)
        fault(err)
    sys.exit(0)
