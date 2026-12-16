"""practice_capture: the practice-learning store (plan P1): owner turns (the UserPromptSubmit hook) -> <state>/practice/events.jsonl, the
kit's outward actions (adapters.invoke writes, wt push, the land train, pokey api writes, envy restart) -> kit-actions.jsonl; the world
(P2 C3: the supervise beat's own host / ci / tracker answers, tapped in adapters.invoke) -> person events in world.jsonl, attributed
against the ledger and deduped; compact lines, scrubbed (_kit.log.mask), each file capped at CAP_BYTES with one rotated copy; read()
is the P3 API. No model, no network call of its own, prints nothing.
Usage: python -X utf8 <kit>/kitlib/bossy/lib/practice_capture.py hook < hook input (settings.json UserPromptSubmit); or import
record_action / tap / poll / read. Exit codes: 0 always (fails open: a fault goes to the kit fault log).
Sections: L20-62 store · L65-93 owner turns · L96-139 actions · L142-304 world (C3) · L307-347 hook"""
import json, os, re, sys, time
import os.path as osp

KITLIB = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
if KITLIB not in sys.path:
    sys.path.insert(0, KITLIB)
CAP_BYTES = 1 << 20   # param-ok: storage bound; ~25 KB/day of turns + actions, so a file plus its .1 copy holds 30+ days
FILES = {'events': 'events.jsonl', 'actions': 'kit-actions.jsonl', 'world': 'world.jsonl', 'spool': 'world-spool.jsonl',
         'observed': 'observed.jsonl'}   # observed: agents' `learn -Kind observed` notes (C4), kept out of the retro's signals


# ---- store: append with rotation, read across the rotated copy
def _file(name):
    from _kit import paths
    return osp.join(paths.kit_path('practice', create=True), FILES[name])


def append(name, row):
    """One compact line (empty fields dropped); the file past CAP_BYTES becomes <file>.1 first (the older .1 goes)."""
    from _kit.steps import step_on
    if not step_on('steps.learn.practice'):   # off: no store write; the miner finds nothing new
        return
    f = _file(name)
    row = {k: v for k, v in row.items() if v not in (None, '', [], {})}
    line = (json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    try:
        if osp.getsize(f) + len(line) > CAP_BYTES:
            from _kit.locks import try_lock
            fd = try_lock(f + '.lock', stale=10)   # param-ok: stale-lock bound
            if fd is not None:   # one writer rotates; the others append and rotate on a later line
                try:
                    if osp.getsize(f) + len(line) > CAP_BYTES:   # rechecked: another writer may have rotated
                        os.replace(f, f + '.1')
                finally:
                    os.close(fd)
                    os.unlink(f + '.lock')
    except OSError:   # missing, or held open on Windows: the line still goes in
        pass
    with open(f, 'ab', buffering=0) as h:   # one write call per line
        h.write(line)


def read(name, since=''):
    """P2 / P3 read API: rows of 'events' | 'actions', oldest first (the .1 copy, then the live file); since = an ISO stamp floor."""
    rows = []
    for f in (_file(name) + '.1', _file(name)):
        for ln in open(f, encoding='utf-8', errors='replace') if osp.exists(f) else []:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and str(r.get('at', '')) >= since:
                rows.append(r)
    return rows


# ---- owner turns: tags, ids, env and urgency words by cheap rules
TAGS = (('correction', r"^(no|nope|wrong|not (that|this|what)|that'?s (wrong|not)|i (said|told|meant|asked)|why did you|instead|actually|undo|revert)\b"
                       r"|\b(not what i|you (missed|forgot|broke|didn'?t)|should (be|have)|i told you)\b"),
        ('override', r"\b(skip|waive|anyway|regardless|even if|just (do|merge|deploy|push|go)|go ahead|force|don'?t wait|no need to|without (asking|testing|waiting))\b"),
        ('repeat-ask', r"\b(again|still|already (said|told|asked)|as i said|how many times|any (progress|update))\b|^(progress|status|update)\W*$"),
        ('question', r"\?\s*$|^(what|why|how|when|where|who|which|is|are|can|could|do|does|did|will|should|has|have)\b"))
IDS = r"(?<![\w/.-])(?:[A-Z][A-Z0-9]{1,9}-\d+|[#!]\d+|(?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{9,13})(?![\w-])"
ENV = r"\b(?:[a-z0-9]+-)?(?:local|dev|qa|uat|staging|stage|preprod|prod|production)\b"
URGENT = r"\b(?:urgent(?:ly)?|asap|immediately|right (?:now|away)|hotfix|critical|blocker|blocking|today|tonight|priority|p[0-2]|customer|client)\b"
SKIP = r'^\s*<|bossy\.py supervise -Brief'   # injected notices and the heartbeat cron prompt: no owner turn
PROSE = ((r'(?i)\b(pass(?:word|wd|code)?|pwd|token|secret|api[ -]?key|otp)\b(\s+(?:is\s+)?|\s*[=:]\s*)\S+', r'\1\2[redacted]'),
         (r'\+\d[\d ().-]{7,}\d|\b\d{10,}\b', '[phone]'))   # chat secrets without key=value and phone numbers (log.mask covers the rest)


def turn_row(text, prior=()):
    """The event of one owner turn: at, t (tags), x (scrubbed, <= 300 chars), ids, env, u (urgency), h (text hash); prior = earlier rows."""
    from _kit import log, paths
    text = re.sub(r'\s+', ' ', text).strip()
    for rx, to in PROSE:
        text = re.sub(rx, to, text)
    text = log.mask(text)   # ids and words come from the scrubbed text only
    low = text.lower()
    h = paths.fnv(re.sub(r'[^\w ]', '', low))
    tags = [k for k, rx in TAGS if re.search(rx, low)]
    if h in {r.get('h') for r in prior} and 'repeat-ask' not in tags:
        tags.insert(0, 'repeat-ask')
    uniq = lambda xs: list(dict.fromkeys(xs))[:10]
    return {'at': paths.kit_stamp(), 't': tags or ['instruction'], 'x': text[:300],
            'ids': uniq(re.findall(IDS, text)), 'env': uniq(re.findall(ENV, low)), 'u': uniq(re.findall(URGENT, low)), 'h': h}


# ---- actions: the kit's outward writes (C2)
def agent():
    return os.environ.get('CLAUDE_AGENT') or os.environ.get('KIT_AGENT') or ''


def record_action(k, ids=(), sha='', **x):
    """One ledger line {at, k, ids, sha, a (agent; '' = the owner's shell), r (run), **x}; never raises."""
    try:
        from _kit import log, paths
        who = agent() or ('supervise' if os.environ.get('KIT_API_WHO') else 'main' if os.environ.get('CLAUDECODE') else '')   # '': a person's own shell
        append('actions', {'at': paths.kit_stamp(), 'k': k, 'ids': [str(i) for i in ids if i], 'sha': str(sha or '')[:12], 'a': who,
                           'r': os.environ.get('KIT_RUN', ''), **log.mask({a: b for a, b in x.items() if b not in (None, '')})})
    except Exception as e:   # noqa: BLE001 (fails open: logged)
        fault(e)


ADAPTER_KINDS = {('git-host', 'mr.merge'): 'merge', ('tracker', 'status'): 'tracker.status', ('tracker', 'comment'): 'tracker.comment',
                 ('tracker', 'comment-edit'): 'tracker.comment'}


def adapter_action(kind, verb, a, v):
    """adapters.invoke after a write verb returned: merge (deploy.merge for a deploy MR), tracker status / comment."""
    k = ADAPTER_KINDS.get((kind, verb))
    a = a if isinstance(a, dict) else {}
    tr = sys.modules.get('_kit.tracker')
    if not k or v is None or v is False or (kind == 'tracker' and tr and tr.DRY):   # None: a failed call; a dry run left nothing
        return
    if k == 'merge' and not (isinstance(v, dict) and (v.get('merged') or v.get('state') == 'merged' or a.get('auto'))):   # a failed merge returns the open MR
        return
    if k == 'merge':   # st: merged, or opened while an auto-merge waits on CI
        ref, st = f"{a.get('repo') or ''}!{a.get('n') or ''}", v.get('state') or ('merged' if v.get('merged') else '')
        return record_action('deploy.merge' if a.get('deployMr') else 'merge', [ref], a.get('sha') or v.get('sha') or v.get('merge_commit_sha'), st=st,
                             mc=str(v.get('merge_commit_sha') or v.get('squash_commit_sha') or '')[:12])   # mc: the commit its push pipeline runs on
    record_action(k, [a.get('id')], st=a.get('logical') if k == 'tracker.status' else '')


def fault(e):
    """The kit fault log (kitbag.py faults reads it): one line, never raises."""
    try:
        from _kit import log
        log.write_log('faults', 'practice-capture', {'harness': 'hook', 'agent': 'practice-capture', 'tool': 'python', 'rc': 1, 'cls': 'practice',
                                                       'sig': f'practice {type(e).__name__}', 'line': str(e)[:200]})
    except Exception:   # noqa: BLE001 (fail open)
        pass


# ---- world (C3): the beat's own host / ci / tracker answers -> person events, attributed against the ledger, deduped
WORLD = {('ci', 'runs'), ('git-host', 'mr.list'), ('git-host', 'mr.get'), ('tracker', 'view')}
HAND = {'web', 'workflow_dispatch', 'manual'}   # a pipeline a person started from the host's page
FAMILY = {'merge': {'merge', 'deploy.merge', 'land'}, 'tracker.status': {'tracker.status'}, 'env.restart': {'env.restart'}}   # id matches
REDO = {**FAMILY, 'push': {'push'}}   # id matches that mark a redo only (a person's push onto an agent's branch is still a person's)
GRACE = 600       # param-ok: ledger write lag; a younger event waits for the next tick
BUCKET = 900      # param-ok: dedupe time bucket of kind + id + sha
KEEP_DAYS = 4     # param-ok: seen keys and the redo look-back; an older event is history, not news


def _t(s):
    from _kit import clock
    t = clock.parse(str(s)) if s else None
    return t.timestamp() if t else 0.0


def _norm(i):
    """'grp/web!7' and 'web!7' -> 'web!7' (host paths vs short repo names)."""
    return re.sub(r'^.*/', '', str(i))


def world_rows(kind, a, v):
    """One read answer's rows: pipeline | push (ci runs), merge (merged MRs), tracker.status (a task and its subtasks)."""
    repo, out = _norm(a.get('repo') or ''), []
    for x in v if isinstance(v, list) else [v]:
        if not isinstance(x, dict):
            continue
        if kind == 'ci' and x.get('id') and x.get('sha'):
            src = str(x.get('source') or x.get('event') or '')
            out.append({'k': 'push' if src == 'push' else 'pipeline', 'id': f"{repo}:{x.get('ref') or a.get('ref') or ''}" if src == 'push' else f"{repo}#{x['id']}",
                        'sha': str(x['sha'])[:12], 'src': src, 'at': x.get('created_at')})
        elif kind == 'git-host' and x.get('iid') and x.get('merged_at'):
            out.append({'k': 'merge', 'id': f"{repo}!{x['iid']}", 'sha': str(x.get('merge_commit_sha') or x.get('squash_commit_sha') or x.get('sha') or '')[:12],
                        'at': x['merged_at']})
        elif kind == 'tracker':
            out += [{'k': 'tracker.status', 'id': str(t['id']), 'st': str(t['status'])} for t in [x, *(x.get('subtasks') or [])]
                    if isinstance(t, dict) and t.get('id') and t.get('status')]
    return out


def _key(r):
    return f"{r['k']}|{_norm(r['id'])}|{r.get('sha') or r.get('st') or ''}|{int(_t(r.get('at')) // BUCKET)}"   # a tracker row: its status


def _poll_file():
    return osp.join(osp.dirname(_file('world')), 'poll.json')


_KNOWN = {}   # this process's copy of the poll state: tap spools only what the last tick has not seen


def _news(r, now):
    if not _KNOWN:
        from _kit import jsonio
        _KNOWN.update(jsonio.read_json(_poll_file(), {}) or {'none': 1})
    if r['k'] == 'tracker.status':
        return ((_KNOWN.get('st') or {}).get(r['id']) or {}).get('st') != r['st']
    seen, t = _KNOWN.get('seen') or {}, _t(r.get('at'))
    return now - t < KEEP_DAYS * 86400 and t >= float(_KNOWN.get('since') or 0) - GRACE and _key(r) not in seen and \
        not (r['k'] == 'push' and f"sha|{r.get('sha')}" in seen)


def tap(kind, verb, a, v):
    """adapters.invoke after a read inside a live supervise beat (its ledger file exists): the answer's new world rows -> the spool."""
    ld = os.environ.get('KIT_API_LEDGER')
    if not v or (kind, verb) not in WORLD or not ld or not osp.exists(ld):   # a detached child outliving its beat: not the beat's answer
        return
    try:
        from _kit import paths
        f, now = _file('spool'), time.time()
        rows = [r for r in world_rows(kind, a if isinstance(a, dict) else {}, v) if _news(r, now)]
        if rows and not (osp.exists(f) and osp.getsize(f) > CAP_BYTES):   # no tick drains it: stop growing
            seen = paths.kit_stamp()
            with open(f, 'ab', buffering=0) as h:   # one write per answer
                h.write(''.join(json.dumps({**r, 'seen': seen}, ensure_ascii=False, separators=(',', ':')) + '\n' for r in rows).encode('utf-8'))
    except Exception as e:   # noqa: BLE001 (fails open: logged)
        fault(e)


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
def hook(j):
    text = str(j.get('prompt') or '')
    if not text.strip() or j.get('agent_id') or agent() or os.environ.get('KIT_RUN') or re.search(SKIP, text):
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
    crew = r'(?i)(standing rule|coordinator|devy|checky|revy|kitty|briefy|rechy|datay|opsy|watchy|vidy|steppy)\b'   # a pending ask, a rule or a crew answer is no owner word
    last = max([str(d.get('answeredAt') or '') for d in read_json_files(paths.kit_path('decisions')) if d.get('status') == 'answered' and d.get('kind') != 'envfix'
                and d.get('source') != 'rule' and not re.match(crew, str(d.get('by') or ''))] or [''])
    n = len([r for r in read('events', last) if r.get('t') != ['question']]) if last else 0
    return f'{n} owner messages since the last decision ({last[11:16]} UTC): record each that changes behaviour (decide record -Gate other -Task <id>), or none (-Item none)' if n else ''


if __name__ == '__main__' and sys.argv[1:] == ['notice']:   # SessionStart hook (startup, compact): one JSON line, its context reaches the coordinator
    try:
        nl = unrecorded_line()
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': nl}}, ensure_ascii=False) if nl else '', end='')
    except Exception as err:   # noqa: BLE001 (fails open: logged)
        fault(err)
    sys.exit(0)
if __name__ == '__main__' and sys.argv[1:] == ['hook']:
    try:
        hook(json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace') or '{}'))
    except Exception as err:   # noqa: BLE001 (fails open: logged)
        fault(err)
    sys.exit(0)
