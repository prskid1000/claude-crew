"""thoughts.py: who runs now and what they think, for the dashboard's "Running now" (thoughts.js) from the agents' transcripts. Only the
new bytes of the files in use are read, all of it stays in this process's memory, nothing goes to disk.
Usage: imported by kitbag_serve.py (/api/running); no CLI. Exit codes: none (library).

- Who: every agent transcript written in the last HOURS (a full look every LOOK s), joined to its board row by the row's transcript path.
- Life: from the transcript itself (life()). Its last answer ends it; an answer "WAITING: ..." keeps it while its board row stands; no
  new line for QUIET_MIN: "quiet"; for GONE_MIN, or its process gone: ended.
- Place (groups): the Runs tab's tree, session > run > agent. A run with a brief or two agents is a group; kit, deploy, review and watch work and a
  lone agent stand under their kind. A group keeps its place and its name while the server lives.
- Words: its thoughts; an agent without any: its written texts, else its steps' descriptions. Never a command or a tool's output.
- Cells (heat): the feed counts each agent's steps per SLOT as it reads, no extra read; what it did not read is marked, not shown as idle. An ended agent is a
  cell by its outcome.
- Privacy (clean): the kit's mask, then values, numbers like a phone's or a card's hidden; words that may hold a secret: dropped whole.
Sections: L32-95 words · L98-174 agents · L177-282 groups · L285-336 cells · L339-480 answers
"""
import datetime, functools, os, re, threading, time
import os.path as osp

from _kit import adapters, clock, jsonio, log, paths, status
from _kit.leases import holder_alive

HOURS, LOOK, KEEP = 3, 15.0, 2.0   # h an ended agent is listed, s between full looks, s an answer is reused
QUIET_MIN, GONE_MIN, WAIT_HOURS = 10, 60, 6
DONE, NEW, CUT = 60, 6, 700   # ended agents sent (a cell each), the newest of them (the page's rows), characters of one thought
SLOT, NAMED = 900, 3   # s of one cell of a run's strip, agents a cell names
_LOCK = threading.Lock()
_A = {}      # transcript path -> {st (the feed's state), meta, row, born}
_G = {}      # (session, run) -> its group: {at (first joined, epoch s), lead (kind), title, own (a group of its own)}
_AT = {'look': 0.0, 'last': 0.0, 'said': None, 'saidAt': 0.0}


# ---- words: what may be shown of a thought
# a word of these alone drops the thought: its value can stand anywhere, and look like any word
_PASS = re.compile(
    r'(?<![A-Za-z])(?:pass[ _-]?(?:word|wort|code|wd|phrase|key)\w*|pswd|p/?wd?|secret\w*|(?:api|access|private|client|signing|encryption|licen[sc]e|master)[ _-]?(?:keys?|secret)|otp|2fa|mfa|cvv|cvc|cred(?:s|entials?)|token(?!s\b)\w*|'
    r'user ?names?|bearer|cookies?|jwt|session id|auth(?:orization)? header|(?:seed|recovery) phrase|(?:auth|verification|one[ -]time|login|security|access|sms|recovery|backup|reset)[ -]codes?)(?![A-Za-z])|_pass\b|(?<=[a-z])(?:Password|Token)|'
    r'\bpass\s*(?:[=:/]|(?:is|was)\b)|/\s*pass\b|\buser\s+(?:and|or)\s+pass\b|\bpin\W{0,3}(?:(?:is|was|code)\W+)?\d|\bpin\s*(?:is\b|was\b|=|:)|\bcode\s*(?:is|was|=|:)\s*\d{3}|\bcode\s*\d{3}[ -]?\d|'
    r'\b(?:key|hash)\s*(?:is|was|=|:)\s*\S|\bkey\s+["\'“]|\blog-?ins?\s+(?!(?:page|screen|form|flow|step|check|button|error|url|route|endpoint|redirect|call|request|fail|work|in|on|at|as|by|to|from|with|because|so|first|again|is|was)(?:s|ed)?\b)\w'
    r'''|(?:(?<![A-Za-z])|(?-i:(?<=[a-z])(?=K)))key["']?\s*(?:(?:is|was)\b|=(?!=)|:)\s*\S|(?:(?<=user)|(?-i:(?<=[a-z])(?=P)))pass["']?\s*(?:(?:is|was)\b|=(?!=)|:)\s*\S|session[_-]?id["']?\s*(?:(?:is|was)\b|=(?!=)|:)\s*\S|'''
    r'/(?:magic|reset|invite|verify|activate)[\w-]{0,20}[/?](?=\S{8})\S{0,60}\d', re.I)
# these drop it with something like a value in their sentence
_SECRET = re.compile(r'\b(?:tokens|log(?:ged|ging)?[ -]?ins?|sign(?:ed|ing)?[ -]?in|authorization)\b', re.I)
_SAYS = re.compile(r'\b(?:is|are|was|were|be|as|to|with)\s+\S|[=:/]\s*\S', re.I)
_VALUE = re.compile(r'\[redacted\]|["\'`“][^"\'`”\n]+["\'`”]|\d{4,}|\b(?=\w*[A-Za-z])(?=\w*\d)[\w-]{5,}|\b[a-z]+(?:-[a-z]+)*-\d+\b|(?:\bis|\bare|\bbe|\bwas|[=:])\s+\S*[\d_$#@!]\S*', re.I)
_ENV = re.compile(r'\b([A-Z][A-Z0-9]*_[A-Z0-9_]+|[A-Z]{3,})\s*=\s*(?!=)\S+')
_LONG_NO = re.compile(r'(?<![\w.])\+?\(?\d(?:[\s().\-/_‐-―]{0,2}\d){7,}(?!\w)')
_ACCOUNT = re.compile(r'\b(accounts?|customers?)\b\W{0,3}(?:(?:no|number|id)s?\b\W{0,3}(?:(?:is|are)\s+)?)?[A-Z]{0,3}[ -]?\d{4,}(?:\W{1,2}(?:and\s+)?[A-Z]{0,3}-?\d{4,})*', re.I)
_DATE = re.compile(r'((?<!\d)\d{4}-\d\d-\d\d(?!\d))')


def _odd(w):
    """A long run of letters and digits that is no word: a key, a token, a hash."""
    runs = re.findall(r'[A-Za-z0-9]{16,}', w)
    if any(re.search(r'\d', r) and re.search(r'[A-Za-z]', r) and not re.fullmatch(r'[0-9a-f]{16,19}', r) for r in runs):
        return True
    mixed = [p for p in re.split(r'[^A-Za-z0-9]', w) if re.search(r'\d', p) and re.search('[a-z]', p) and re.search('[A-Z]', p)]
    return len(w) >= 20 and len(mixed) >= 2


def clean(text):
    """text as the page may show it, one paragraph; '' when a secret may be in it (nothing is guessed: the whole thought goes)."""
    s = re.sub(r'```.*?(?:```|\Z)', ' ', str(text or ''), flags=re.S)[:4000]
    if _PASS.search(s):
        return ''
    s = log.mask(s)
    for part in re.split(r'(?<=[.!?])\s+|\n+', s):
        if _SECRET.search(part) and (_SAYS.search(part) or _VALUE.search(_SECRET.sub('', part))):
            return ''
    if any(_odd(w) for w in re.findall(r'[A-Za-z0-9+/_=-]{16,}', s)):
        return ''
    s = _ACCOUNT.sub(r'\1 [hidden]', _ENV.sub(r'\1=[hidden]', s))
    s = ''.join(x if _DATE.fullmatch(x) else _LONG_NO.sub('[hidden]', x) for x in _DATE.split(s))
    s = re.sub(r'\*\*|__|`|^\s*#+\s*|^\s*[-*]\s+', '', s, flags=re.M)
    s = ' '.join(s.split())
    return s if len(s) <= CUT else s[:CUT].rsplit(' ', 1)[0] + ' …'


@functools.lru_cache(4096)
def _short(text):
    """clean() for a cell's popover: one short line without the marks the popover reads as a layout."""
    s = re.sub(r'\s*[|·]\s*', ', ', clean(text)).rstrip(' :')
    return s if len(s) <= 140 else s[:140].rsplit(' ', 1)[0] + ' …'


def words(st, n):
    """The newest n of what an agent said, newest first, and what they are: (thought | text | step | '', [{at, text}])."""
    for kind in ('thought', 'text', 'step'):
        out = []
        for x in reversed(st['items'].get(kind) or []):
            t = '' if kind == 'text' and x['text'].lstrip().startswith(('{', '```')) else clean(x['text'])   # a report's JSON is no sentence
            if t and len(out) < n:
                out.append({'at': x['at'], 'text': t})
        if out:
            return kind, out
    return '', []


# ---- agents: their transcripts, board rows and life
def _files():
    """Every agent transcript of the project (a workflow's too): (path, stat); names and times only."""
    r = adapters.invoke('transcript', 'claude', 'root') or {}
    todo = [(r.get('dir') or '', 0)]
    while todo:   # flow: folders of one tree, each once
        d, lv = todo.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.name.startswith('agent-') and e.name.endswith('.jsonl') and lv > 1:
                        yield osp.normpath(e.path), e.stat()
                    elif lv == 0 or lv == 1 and e.name == 'subagents' or lv == 2 and e.name == 'workflows' or lv == 3 and osp.basename(d) == 'workflows':
                        if e.is_dir():
                            todo.append((e.path, lv + 1))
        except OSError:
            continue


def _rows(now):
    """The newest board row of each transcript: {path: row}; every row's run joins its group."""
    from bossy.lib.screens import cached
    out, runs = {}, {}
    try:
        with os.scandir(paths.kit_path('board')) as it:
            fs = [(e.stat().st_mtime, e.path) for e in it if e.name.endswith('.json')]
    except OSError:
        return out
    for _, p in sorted(x for x in fs if now - x[0] < 86400):
        b = cached(p)
        if isinstance(b, dict) and b.get('transcript'):
            out[osp.normcase(osp.normpath(b['transcript']))] = b
            if b.get('run') and _epoch(b.get('joined')) and b.get('type') != 'coordinator':
                runs.setdefault((_session(b['transcript']), str(b['run'])), []).append(b)
    for k, bs in runs.items():
        _group(k, bs)
    return out


def look(now):
    """The agents of the last HOURS: new files join, old ones leave _A; each one's row and process are looked at again."""
    rows, seen = _rows(now), set()
    for f, s in _files():
        _AT['last'] = max(_AT['last'], s.st_mtime)
        if now - s.st_mtime > (WAIT_HOURS if f in _A else HOURS) * 3600:
            continue
        a = _A.get(f)
        if not a:
            meta = jsonio.read_json(f[:-6] + '.meta.json')
            if not isinstance(meta, dict) or not meta.get('agentType'):   # a compaction's helper: no agent
                continue
            a = _A[f] = {'st': {}, 'meta': meta, 'born': getattr(s, 'st_birthtime', s.st_ctime)}
        a['row'] = rows.get(osp.normcase(f)) or {}
        a['dead'] = holder_alive(a['row']) is False
        seen.add(f)
    for f in set(_A) - seen:
        del _A[f]


def still_waits(text):
    """An agent's last words say what it waits for."""
    return str(text or '').lstrip('`* \n').startswith('WAITING:')


def life(st, row, now, moved, dead=False):
    """(state, since epoch s): run | quiet | wait | done | stopped. moved: when its transcript was last written."""
    left, end = row.get('status') == 'left', st.get('end')
    if end:
        at = _epoch(end['at']) or moved
        if end['killed']:
            return 'stopped', at
        waits = still_waits(end['text']) and row and not left and not dead and now - at < WAIT_HOURS * 3600
        return ('wait' if waits else 'done'), at
    still = (now - moved) / 60
    if dead or still >= GONE_MIN or left and still >= 1:
        return ('done' if left else 'stopped'), moved
    return ('quiet' if still >= QUIET_MIN else 'run'), moved


# ---- groups: session > run, or the kind of work, > agent
KINDS = (('checky', 'Test'), ('devy', 'Build'), ('kitty|learny', 'Kit'), ('opsy', 'Deploy'), ('revy', 'Review'), ('briefy|Plan', 'Plan'), ('rechy|Explore', 'Research'), ('datay', 'Data'), ('watchy', 'Watch'))


ALONE = ('Kit', 'Deploy', 'Review', 'Watch')   # a run of these is one job: it stands under its kind


def _epoch(stamp):
    t = clock.parse(stamp) if stamp else None
    return t.timestamp() if t else None


def _kind(role):
    return next((v for rx, v in KINDS if re.match(rx, role)), 'Agent')


def _session(f):
    """The session a transcript belongs to: <session>/subagents/...; its own name for a main one."""
    p = osp.splitext(str(f).replace('\\', '/'))[0].split('/')
    return p[p.index('subagents') - 1] if 'subagents' in p[1:] else p[-1]


def _title(b):
    """A run's name in words, from the heading of its brief's owner page, else of the brief; '' when they only repeat an id."""
    c = str(b.get('contracts') or '')
    if not c.endswith('.contracts.md'):
        return ''
    kit = osp.join(paths.kit_path('runtime'), '..')   # a relative one: from the workspace or from the kit
    for p in [osp.join(r, c[:-len('.contracts.md')]) + x for r in (osp.join(kit, '..'), kit) for x in ('.owner.md', '.md')]:
        try:
            with open(p, encoding='utf-8-sig', errors='replace') as fh:
                h = re.search(r'^# +(.+)$', fh.read(4096), re.M)
        except OSError:
            continue
        h = h.group(1).strip() if h else ''
        if not clean(h):   # judged whole: the part cut off below may be what names a secret
            continue
        s = re.sub(r'^(?:plan|(?:wave|bug-?fix) brief|bug-?fix wave)\b[^:]*:\s*(?:\[[^\]]*\]\s*)?|\s*\(\[.*$|,? *\d{4}-\d\d-\d\d\s*$', '', h, flags=re.I)
        s = clean(s)
        if ' ' in s and not all(re.search(r'\d', w) for w in s.split()):
            return s[:1].upper() + s[1:]
    return ''


def _group(k, bs):
    """A run's group from its board rows; what an earlier row said stays when that row is gone."""
    bs = sorted(bs, key=lambda b: str(b['joined']))
    g = _G.setdefault(k, {'at': float('inf'), 'lead': '', 'title': '', 'own': False})
    kinds = [_kind(str(b.get('type') or b.get('agent') or '')) for b in bs]
    at = _epoch(bs[0]['joined']) or g['at']
    lead = next((x for x in kinds if x != 'Review'), 'Review')
    if at <= g['at'] or g['lead'] == 'Review':
        g['lead'] = lead
    g['at'] = min(at, g['at'])
    g['title'] = g['title'] or next(filter(None, map(_title, bs)), '')
    g['own'] = g['own'] or g['lead'] not in ALONE and (bool(g['title']) or len({b.get('agent') for b, x in zip(bs, kinds) if x != 'Review'}) > 1)


def _place(f, a):
    """An agent's group: (session, order key, {id, name, run, since})."""
    sid, run, p = _session(f), str(a['row'].get('run') or ''), f.replace('\\', '/').split('/')
    g = _G.get((sid, run))
    if not run and p[-3] == 'workflows':   # a workflow's agents without a board row
        from bossy.lib import usage
        run = p[-2]
        g = _G.setdefault((sid, run), {'at': a['born'], 'lead': '', 'title': '', 'own': True})
        g['at'] = min(g['at'], a['born'])
        if not g['title']:   # its launch record may come later
            t = clean(usage.run_shown_row(run)[2])
            if ' ' not in t or len(t) > 80:   # its run's name reads better; judged before its dashes go
                t = clean(re.sub(r'[-_]+', ' ', clean(usage.launch_rec(run).get('run') or t)))
            g['title'] = t if len(t) <= 80 else t[:80].rsplit(' ', 1)[0] + ' …'
    if g and g['own']:
        name = g['title'] or ('Workflow' if run.startswith('wf_') else re.sub(r'[-_]+', ' ', run))
        return sid, (0, g['at'], run), {'id': f'nw-{sid[:8]}-r-{run}', 'name': name[:1].upper() + name[1:], 'run': run, 'since': int(g['at'] * 1000)}
    kind = g['lead'] if g else _kind(str(a['meta']['agentType']))
    return sid, (1, next((i for i, x in enumerate(KINDS) if x[1] == kind), len(KINDS)), kind), {'id': f'nw-{sid[:8]}-k-{kind}', 'name': kind, 'run': '', 'since': None}


RANK = {'run': 0, 'quiet': 1, 'wait': 2}


def tree(live):
    """[(path, agent, its list row)] as the page's tree, in an order only a change of state moves: [{id, name, groups: [{id, name, run, since, agents: [id], heat, blind, tip}]}]."""
    from bossy.lib.screens import cached
    ses = {}
    for f, a, d in sorted(live, key=lambda x: (RANK[x[2]['state']], x[1]['born'], x[2]['id'])):
        sid, key, g = _place(f, a)
        ses.setdefault(sid, {}).setdefault(key, {**g, 'agents': []})['agents'].append(d['id'])
    out = []
    for sid, gs in ses.items():
        s = cached(paths.kit_path('live-sessions') + f'/{sid}.json') or {}
        out.append((str(s.get('started') or ''), sid, {'id': f'nw-{sid[:8]}', 'name': clean(s.get('name')) or sid[:8], 'groups': [gs[k] for k in sorted(gs)]}))
    return [x[2] for x in sorted(out, key=lambda x: x[:2])]


def asks(groups, live):
    """Each group's open questions to the owner, asked for its run or by one of its agents: asks (a number); an FYI or an environment fix is none."""
    from bossy.lib.screens import cached
    who = {d['id']: (d['agent'], d['run']) for _, _, d in live}
    ds = [(str(d.get('agent') or ''), str(d.get('run') or '')) for d in cached(paths.kit_path('decisions'), status.read_json_files) or []   # an answer or a new one touches the folder
          if d.get('status') == 'pending' and not d.get('answer') and d.get('kind') != 'envfix' and d.get('blocking') is not False]
    for g in groups:
        mine = [who[i] for i in g['agents']]
        names, runs = {a for a, _ in mine}, {r for _, r in mine} | {g['run']}   # a lone agent's group has no run of its own
        g['asks'] = sum(r in runs if r else a in names for a, r in ds)


# ---- cells: a run's work per time slot, how an agent ended
def heat(groups, now):
    """Each group's strip from all its agents, the ended too: heat {slot number: {n (steps), more (agents not named), also (their names, for the filter), by: [{name, n, bad, at, end, step}]}},
    blind (ms; before it an agent's work was not read: the feed starts at a long transcript's end)."""
    by = {g['id']: g for g in groups}
    for g in groups:
        g.update(heat={}, blind=0, tip=_short(g['name']) or 'Run')
    k0 = int(now // SLOT) - HOURS * 3600 // SLOT + 1
    for f, a in _A.items():
        g = by.get(_place(f, a)[2]['id'])
        if not g:
            continue
        st = a['st']
        if not st.get('whole', True):
            g['blind'] = max(g['blind'], int((st['from'] or now) * 1000))
        name = f"{_name(a)} ({clean(a['row'].get('agent') or a['meta']['agentType']) or 'agent'})"
        acts = {k: x for k, x in (st.get('acts') or {}).items() if k >= k0}
        since = min((_epoch(x) or now for x in st['tools'].values()), default=None) if life(st, a['row'], now, a['moved'], a['dead'])[0] in ('run', 'quiet') else None
        if since:   # a step still runs: work up to now
            step = next((w for w in reversed(list(st['calls'].values())) if w), '')
            for k in range(max(k0, int(since // SLOT)), int(now // SLOT) + 1):
                x = acts.get(k) or {'n': 0, 'bad': 0, 'at': k * SLOT, 'end': 0, 'step': step, 'said': ''}
                acts[k] = {**x, 'end': max(x['end'], min(now, (k + 1) * SLOT - 1))}
        for k, x in acts.items():
            c = g['heat'].setdefault(str(k), {'n': 0, 'more': 0, 'also': [], 'by': []})
            c['n'] += x['n']
            c['by'].append({'name': _short(name), 'n': x['n'], 'bad': x['bad'], 'at': int(x['at'] * 1000), 'end': int(x['end'] * 1000), 'step': _short(x['step']) or ('' if x['said'].lstrip().startswith(('{', '```')) else _short(x['said']))})   # a report's JSON is no step
    for g in groups:
        for c in g['heat'].values():
            c['by'].sort(key=lambda x: (-x['n'], x['at'], x['name']))
            c['more'], c['also'], c['by'] = max(0, len(c['by']) - NAMED), [x['name'] for x in c['by'][NAMED:]], c['by'][:NAMED]


END = r'(?=\s*(?:[·:,.*(–—]|-\s|$))'   # the word stands alone: "Failed tests are fixed" is no failure


def outcome(state, text, kind=''):
    """How an ended agent ended: done | failed | blocked | stopped, its last words still wait for something: waited, a review whose verdict is fail: found (it did its work); judged on its raw answer, only this word leaves."""
    if state == 'stopped':
        return 'stopped'
    if still_waits(text):
        return 'waited'
    b = re.sub(r'^```\w*|```$', '', str(text or '').strip()).strip()
    j = jsonio.loads_or_text(b) if b.startswith('{') else None
    if isinstance(j, dict):
        w = next((j[k] for k in ('verdict', 'status', 'state') if isinstance(j.get(k), str) and j[k]), '')   # result may be a sentence
        m = re.match(r'(fail|red|error|block)(?:ed|ure)?' + (r'\b' if w else END), w or str(j.get('result') or ''), re.I)
    else:
        m = re.match(r'[\W_]*(?:verdict[\W_]+(fail|block)(?:ed)?\b|(?:result|status)[\W_]+(fail|block)(?:ed)?' + END + ')', b, re.I) \
            or re.match(r'[\W_]*(?:(?i:result|status)[\W_]+)?((?:FAIL|BLOCK)(?=(?:ED)?\b)|(?:Fail|Block)(?=ed' + END + r')|Fail(?=' + END + r'|\s+at\s+[`*]*[0-9a-f]{7,40}\b))', b)
    out = 'done' if not m else 'blocked' if m.group(m.lastindex).lower() == 'block' else 'failed'
    return 'found' if out == 'failed' and kind == 'Review' and m.group(m.lastindex).lower() == 'fail' else out


# ---- answers: the list, one agent's panel

def result(text):
    """An agent's last answer in one line: its report's words, else its first sentence; '' when there is none to show."""
    s = str(text or '').strip()
    b = re.sub(r'^```\w*|```$', '', s).strip()
    j = jsonio.loads_or_text(b) if b.startswith('{') else None
    s = re.sub(r'```.*?(?:```|\Z)', ' ', s, flags=re.S)[:4000]   # only what clean() looks at
    if isinstance(j, dict):
        say = lambda v: '; '.join(str(x) for x in v if isinstance(x, (str, int))) if isinstance(v, list) else str(v) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ''
        mrs = [str((m or {}).get('url') or '') if isinstance(m, dict) else str(m) for m in j.get('mrs') or [] if m] if isinstance(j.get('mrs'), list) else []
        n = lambda k, w: f"{len(j[k])} {w}{'' if len(j[k]) == 1 else 's'}" if isinstance(j.get(k), list) and j[k] else ''
        head = next((say(j[k]) for k in ('verdict', 'result', 'status', 'state') if say(j.get(k))), '')
        head = {'pass': 'Passed', 'fail': 'Failed', 'approve': 'Approved', 'ok': 'Passed'}.get(head.lower(), head)
        body = next((say(j[k]) for k in ('summary', 'answer', 'done', 'note', 'notes') if say(j.get(k))), '')
        s = ' · '.join(x for x in (head, body, ', '.join(re.sub(r'^.*/([\w.-]+)/-/merge_requests/(\d+).*$', r'\1!\2', m) for m in mrs[:3]), n('findings', 'finding'), n('commits', 'commit'),
                                   f"{j['fixed']} fixed" if j.get('fixed') and isinstance(j['fixed'], int) else '') if x)
    elif b.startswith('{') or not clean(s):   # a value may stand on another line than its name
        s = ''
    else:
        s = next((x for x in s.splitlines() if len(x.strip()) > 20 and not x.lstrip().startswith(('#', '|', '---')) and not x.rstrip(' *').endswith(':')), '')
    s = clean(s)
    return s if len(s) <= 180 else s[:180].rsplit(' ', 1)[0] + ' …'


def _name(a):
    """The job in words: what the launcher called it; else the board's subject, else the kind of agent."""
    s = str(a['meta'].get('description') or a['row'].get('subject') or '').strip()
    s = clean(re.sub(r'^([a-z]+):\s*(?=\S)', lambda m: m.group(1).capitalize() + ': ', s))
    return s[:1].upper() + s[1:] if s else f"{a['meta']['agentType']} at work"


def _item(f, a, now):
    st, row, role = a['st'], a['row'], str(a['meta']['agentType'])
    state, at = life(st, row, now, a['moved'], a['dead'])
    d = {'id': osp.basename(f)[:-6], 'name': _name(a), 'kind': _kind(role), 'agent': str(row.get('agent') or role),
         'run': str(row.get('run') or ''), 'since': int((_epoch(row.get('joined')) or a['born']) * 1000), 'state': state, 'at': int(at * 1000)}
    if state in ('done', 'stopped'):
        d['since'] = int(min(d['since'], d['at']))
        d['out'] = outcome(state, (st.get('end') or {}).get('text'), d['kind'])
        d['result'] = result((st.get('end') or {}).get('text'))
        if d['out'] == 'found':
            d['result'] = re.sub(r'^Failed\b', 'Found problems', d['result'])
        d['who'] = _short(', '.join(dict.fromkeys(x for x in (d['agent'], d['run']) if x)))
    elif state == 'wait':
        w = re.sub(r'^\W*WAITING:\s*', '', st['end']['text'])
        d['waits'] = clean(w.split('\n')[0]) if clean(w) else ''
    elif st['tools']:   # a long step runs: the row says how long
        d['busy'] = int(min(_epoch(x) or now for x in st['tools'].values()) * 1000)
    return d


def at_work(board, now=None):
    """The names of the agents at work: the live board rows, and each agent of the running list with none (the sweep's count: transcript tails only, cached)."""
    from _kit import status
    now, names = now or time.time(), [str(b.get('agent')) for b in board]
    seen = {osp.normcase(osp.normpath(b['transcript'])) for b in board if b.get('transcript')}
    for f, s in _files():
        if osp.normcase(f) in seen or now - s.st_mtime >= GONE_MIN * 60:
            continue
        meta, last = jsonio.read_json(f[:-6] + '.meta.json'), status.tail_cached('claude', f) or {}
        if isinstance(meta, dict) and meta.get('agentType') and not last.get('ended') and not last.get('killed'):
            names.append(str(meta['agentType']))
    return sorted(names)


def _fresh(now):
    if now - _AT['look'] >= LOOK or now < _AT['look']:
        look(now)
        _AT['look'] = now
    for f, a in list(_A.items()):
        try:
            a['moved'] = os.stat(f).st_mtime
            adapters.invoke('transcript', 'claude', 'feed', {'file': f, 'state': a['st'], 'slot': SLOT})
        except OSError:
            _A.pop(f, None)


def running(now=None):
    """The page's list: {now, on (thinking is stored), agents: running ones with their last 4 words, tree: their groups, done: the last ones ended, ended: how many by outcome, last: when anyone last wrote}."""
    with _LOCK:
        now = now or time.time()
        if _AT['said'] and 0 <= now - _AT['saidAt'] < KEEP:
            return _AT['said']
        _fresh(now)
        live, done = [], []
        for f, a in _A.items():
            d = _item(f, a, now)
            if d['state'] in ('done', 'stopped'):
                done += [d] if now * 1000 - d['at'] < HOURS * 3600e3 else []
            else:
                d['src'], d['words'] = words(a['st'], 4)
                live.append((f, a, d))
        groups = tree(live)
        gs = [g for s in groups for g in s['groups']]
        heat(gs, now)
        asks(gs, live)
        ended, done = {}, sorted(done, key=lambda d: -d['at'])
        for d in done:
            ended[d['out']] = ended.get(d['out'], 0) + 1
        first = sorted(done[NEW:], key=lambda d: d['out'] in ('done', 'found'))   # many ended: the ones that went wrong keep their cell
        _AT.update(saidAt=now, said={'now': int(now * 1000), 'on': adapters.invoke('transcript', 'claude', 'thinks'), 'agents': [d for _, _, d in live], 'tree': groups, 'slot': SLOT * 1000, 'slots': HOURS * 3600 // SLOT, 'ended': ended,
                                     'done': sorted(done[:NEW] + first[:DONE - NEW], key=lambda d: -d['at']), 'last': int(_AT['last'] * 1000)})
        return _AT['said']


def _links(text):
    """The merge requests and tasks a text names, and those tasks' own requests, as [{text, url}]; one without an address is left out."""
    from _kit import host, tracker
    text = re.sub(r'(https?://)(?:(?!https?://)\S)*@', r'\1', text)   # an address with a login in it
    refs = re.findall(r'https?://\S+?/merge_requests/\d+|https?://\S+?/pull/\d+|\b[a-z][\w.-]+![0-9]+', text)
    rx = tracker.task_tag_rx()
    ids = [m.group('id') for m in re.finditer(rx, text)] if rx else []
    tr = (jsonio.read_tracking() or {}).get('tasks') or {}
    ids += [w for w in re.findall(r'\b(?=[a-z]*\d)[a-z0-9]{8,12}\b', text) if w in tr or not re.fullmatch('[0-9a-f]+', w) and tracker.is_task_id(w)]
    refs += [str(m) for i in ids for m in (tr.get(i) or {}).get('mrs') or [] if m]
    out = {}
    for x in [host.mr_link(r) for r in refs] + [host.task_link(i) for i in ids]:
        if x['url']:
            out.setdefault(x['url'], x)
    return list(out.values())[:4]


def panel(i, now=None):
    """One agent's panel: its list row, the task in one sentence, its links, all words kept (newest first); None: not known (any more)."""
    now = now or time.time()
    running(now)
    with _LOCK:
        f = next((f for f in _A if osp.basename(f) == f'{i}.jsonl'), None)
        if not f:
            return None
        a = _A[f]
        if 'task' not in a:
            p = str(adapters.invoke('transcript', 'claude', 'first', {'file': f}) or '')
            p = '' if p.lstrip().startswith('[Workflow harness') else p   # a workflow's prompt opens with its frame and rules: the job's name says more
            ask = re.sub(r'^\s*(?:kind: \w+ · (?:kit \S+ · )?|(?:You are|STEP:)[^\n]*?(?:[.\n]|$)\s*)', '', p).strip()
            xs = re.split(r'(?<=[.!?])\s+|\n+', ask)
            line = next((x for b, x, c in zip([''] + xs, xs, xs[1:] + ['']) if len(x) > 20 and not re.match(r'\W*[\w ]{2,12}:\s', x) and clean(f'{b}\n{x}\n{c}')), '')
            a['task'], a['links'] = clean(line)[:300], _links(f"{a['meta'].get('description')} {a['row'].get('subject')} {line}")   # not the whole prompt: it names others' requests too
        d = _item(f, a, now)
        d['src'], d['words'] = words(a['st'], 40)
        return {**d, 'now': int(now * 1000), 'task': a['task'], 'links': a['links']}
