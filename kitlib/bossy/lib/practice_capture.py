"""practice_capture: the practice-learning store (plan P1): owner turns (the UserPromptSubmit hook) -> <state>/practice/events.jsonl, the
kit's outward actions (adapters.invoke writes, wt push, the land train, pokey api writes) -> kit-actions.jsonl; compact lines, scrubbed
(_kit.log.mask), each file capped at CAP_BYTES with one rotated copy; read() is the P2 / P3 API. No model, no network, prints nothing.
Usage: python -X utf8 <kit>/kitlib/bossy/lib/practice_capture.py hook < hook input (settings.json UserPromptSubmit); or import
record_action / read. Exit codes: 0 always (fails open: a fault goes to the kit fault log).
Sections: L17-56 store · L59-87 owner turns · L90-131 actions · L134-156 hook"""
import json, os, re, sys
import os.path as osp

KITLIB = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
if KITLIB not in sys.path:
    sys.path.insert(0, KITLIB)
CAP_BYTES = 1 << 20   # param-ok: storage bound; ~25 KB/day of turns + actions, so a file plus its .1 copy holds 30+ days
FILES = {'events': 'events.jsonl', 'actions': 'kit-actions.jsonl'}


# ---- store: append with rotation, read across the rotated copy
def _file(name):
    from _kit import paths
    return osp.join(paths.kit_path('practice', create=True), FILES[name])


def append(name, row):
    """One compact line (empty fields dropped); the file past CAP_BYTES becomes <file>.1 first (the older .1 goes)."""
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
        append('actions', {'at': paths.kit_stamp(), 'k': k, 'ids': [str(i) for i in ids if i], 'sha': str(sha or '')[:12], 'a': agent(),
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
        return record_action('deploy.merge' if a.get('deployMr') else 'merge', [ref], a.get('sha') or v.get('sha') or v.get('merge_commit_sha'), st=st)
    record_action(k, [a.get('id')], st=a.get('logical') if k == 'tracker.status' else '')


def fault(e):
    """The kit fault log (kitbag.py faults reads it): one line, never raises."""
    try:
        from _kit import log
        log.write_log('faults', 'practice-capture', {'harness': 'hook', 'agent': 'practice-capture', 'tool': 'python', 'rc': 1, 'cls': 'practice',
                                                       'sig': f'practice {type(e).__name__}', 'line': str(e)[:200]})
    except Exception:   # noqa: BLE001 (fail open)
        pass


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


if __name__ == '__main__' and sys.argv[1:] == ['hook']:
    try:
        hook(json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace') or '{}'))
    except Exception as err:   # noqa: BLE001 (fails open: logged)
        fault(err)
    sys.exit(0)
