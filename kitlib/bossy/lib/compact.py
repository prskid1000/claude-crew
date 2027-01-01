"""compact: what an agent keeps through a compaction (plan kitty-context-1, owner dec-build-4, dec-steer). Text source: kitlib/bossy/compact.json.
before (PreCompact hook): what the summary must hold: the common pieces; those of the role, run type, kind and active steps for every second run (steps.context.pieces).
after (SessionStart hook, source compact): the task and every message of the run word for word from the original transcript, each with its sender, and the
checkpoint's step and next step. The summary may not be on disk yet at that moment (the transcript is written on its own time), so
dropped (ctx_hook.py, the first tool call after): the exact ids and paths used before and missing in the summary, at most ID_CHARS; one `compact` log row.
Usage: python -X utf8 <kit>/kitlib/bossy/lib/compact.py before | after < hook input (settings.json); bossy.py compact find | check | sections
       compact find -Text "<word>" [-Max 8] | -At <n>: your own transcript, newest first, secrets masked; compact check [-Since 24h]: each compaction: did
       before and after run, sizes, ids missing, what the next CALLS calls did; compact sections [-Fix]: the generated Compact instructions.
Exit codes: hooks 0 always (a fault goes to the kit fault log, never stops a compaction); find, check, sections: 0 ok · 1 none found, stale · 2 usage.
Sections: L21-91 state and conditions · L94-285 transcript · L288-384 put back · L387-514 ids · L517-673 hooks · L676-723 record ·
  L726-942 verb"""
import contextlib, glob, hashlib, json, mmap, os, re, sys, textwrap, time
import os.path as osp
from typing import Literal

KITLIB = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
if KITLIB not in sys.path:
    sys.path.insert(0, KITLIB)
from bossy import ctx_hook   # noqa: E402

# ---- state and conditions: one small file per transcript, the switch, who compacts
CAP = 9500   # param-ok: under the 10,000 characters Claude Code shows whole of one hook's context
ID_CHARS = 6000   # param-ok: 1,500 tokens (owner dec-build-4)
OLD_CHARS = 2400   # param-ok: the main session's older owner limits
MAIN_TAIL = 20 << 20   # param-ok: the coordinator's transcript is 400 MB: its end, 70 ms; also the bytes before a compaction searched for ids (8 MB lost some)
KEPT = 200   # param-ok: the last lines before a boundary, where the messages Claude Code keeps whole stand
CALLS = 60   # param-ok: the calls after a compaction that are compared with as many before
STAGE = ('worktree', 'commit', 'goals', 'loop', 'mr', 'review', 'ci', 'doc', 'tracker', 'merge', 'done')


def pieces():
    with open(osp.join(KITLIB, 'bossy', 'compact.json'), encoding='utf-8') as h:
        return json.load(h)


def state_file(tf, ext='.json'):
    from _kit import paths
    return osp.join(paths.kit_path('compactions'), ctx_hook.stem(tf) + ext)


def state(tf, **new):
    """The transcript's state; new values are written."""
    f = state_file(tf)
    st = ctx_hook._json(f) or {}
    if new:
        from _kit import jsonio
        st.update(new, transcript=tf)
        os.makedirs(osp.dirname(f), exist_ok=True)
        jsonio.write_atomic(f, json.dumps(st, ensure_ascii=False))
    return st


def protect():
    from _kit.steps import step_on
    return step_on('steps.context.protect')


def arm(tf, role=''):
    """'pieces' or 'common': alternate = by the transcript's name, so one run keeps its group over all its compactions; the main session is one long run:
    always its piece."""
    from _kit.steps import step
    v = step('steps.context.pieces')
    return 'pieces' if v == 'on' or v == 'alternate' and (role == 'main' or int(hashlib.sha1(ctx_hook.stem(tf).encode()).hexdigest(), 16) % 2) else 'common'


def conditions(tf, j, P, task=''):
    """role, run, kind of the compacting agent; '' = not known: every piece of that condition stays."""
    sub = bool(j.get('agent_id')) or 'subagents' in tf.replace('\\', '/').split('/')
    m = ctx_hook._json(re.sub(r'\.jsonl$', '.meta.json', tf)) or {} if tf and sub else {}
    role = str(j.get('agent_type') or m.get('agentType') or ('' if sub else 'main'))
    label = str(m.get('description') or '') if m.get('inWorkflowRun') else ''
    known = {w for c, _ in P['roles'].get(role, []) for w in str(c.get('kind') or '').split()} | set(str(P['enough'].get(role) or '').split())
    named = re.search(r'\b[Kk]ind:? +`?([a-z][\w-]*)', task)
    kind = re.split(r'[:~@]', label)[0] if label else named[1] if named else ''
    return {'role': role, 'run': '' if not m else 'workflow' if label else 'alone', 'kind': kind if kind in known else ''}


def applies(c, k, on, stage):
    if any(c.get(x) and k.get(x) and k[x] not in c[x].split() for x in ('role', 'run', 'kind')):
        return False
    if c.get('on') and not on(c['on']):
        return False
    return not (c.get('before') and stage in STAGE and STAGE.index(stage) >= STAGE.index(c['before']))


def rules(P, k, group, stage=''):
    """The lines before a compaction; the main session has no run piece."""
    from _kit import steps
    on = lambda key: key not in steps.registry() or steps.step_on(key)
    more = P['roles'].get(k['role'], []) + ([] if k['role'] == 'main' else P['run']) if group == 'pieces' else []
    return [P['head']] + [f'- {t}' for c, t in P['common'] + more if applies(c, k, on, stage)]


# ---- transcript: its lines, the messages of a run, the calls of a stretch
CHOSEN = b'"toolUseResult":{"questions":['


def chosen(d):
    """The owner's answers to choice questions, each with its question, '' = this row is none: the fields Claude Code itself writes beside the result, no text a tool returned."""
    r, c = d.get('toolUseResult'), (d.get('message') or {}).get('content')
    said = str(c[0].get('content') or '') if isinstance(c, list) and len(c) == 1 and isinstance(c[0], dict) else ''
    if d.get('type') != 'user' or not isinstance(r, dict) or not isinstance(r.get('answers'), dict) or not re.match(r'(?:Your|The user) ', said):
        return ''
    notes = r.get('annotations') if isinstance(r.get('annotations'), dict) else {}
    note = lambda q: f" (note: {n})" if isinstance(notes.get(q), dict) and (n := notes[q].get('notes')) else ''
    return '\n'.join(f'Asked: {q}\nAnswer: {a}{note(q)}' for q, a in r['answers'].items())


def _may_hold(b):
    """A raw transcript line that can hold a message or a boundary; a tool's result (most of a file's bytes) never: anyone can write a MESSAGE line there.
    But the owner's answers to a choice question are one (chosen)."""
    if CHOSEN in b:
        return True
    if b'"type":"tool_result"' in b[:2000] or len(b) > 1200 and b'"type":"assistant"' in b[:400] + b[-800:] or b'"type":"tool_result"' in b:   # the head first: a result can be megabytes
        return False
    return b'"type":"user"' in b or b'"queued_command"' in b or b'"compact_boundary"' in b or b'MESSAGE for ' in b


def _used(b):
    """A raw line facts() reads: a call, a failed result (a long one is no refusal), a message."""
    if b'"type":"tool_result"' in b[:2000]:
        return len(b) < 50000 and b'"is_error":true' in b   # param-ok: a guard's refusal is short
    return b'"tool_use"' in b or _may_hold(b)


def _end(tf, tail=0):
    """(byte offset, the bytes from there); tail: about that many, from a line's start."""
    with open(tf, 'rb') as h:
        at = max(0, os.fstat(h.fileno()).st_size - tail) if tail else 0
        h.seek(at)
        if at:
            at += len(h.readline())
        return at, h.read()


def _rows(at, data, most=-1):
    """[(byte offset, raw line)]"""
    out = []
    for b in data.split(b'\n', most)[:most if most > 0 else None]:
        if b:
            out.append((at, b))
        at += len(b) + 1
    return out


def _text_of(rows):
    return [(n, b.decode('utf-8', 'replace')) for n, b in rows]


def read_lines(tf, tail=0, sent=False):
    """[(byte offset, line)]; tail: only the last bytes; sent: only what messages() reads."""
    rows = _rows(*_end(tf, tail))
    if sent:
        first = next((n for n, b in rows if b'"type":"assistant"' in b), -1)   # the task stands before it
        rows = [(n, b) for n, b in rows if n == first or _may_hold(b)]
    return _text_of(rows)


def last_stretch(tf):
    """The lines ids_of() needs, from the boundary before the newest one to the newest one's summary: messages, calls, failed results, the kept tail; [] no
    boundary."""
    if not osp.getsize(tf):
        return []
    with open(tf, 'rb') as h, mmap.mmap(h.fileno(), 0, access=mmap.ACCESS_READ) as data:   # searched from its end, only the stretch is copied
        b, k, low = [], len(data), max(0, len(data) - MAIN_TAIL)
        while len(b) < 2 and (k := data.rfind(b'"subtype":"compact_boundary"', low, k)) >= 0:
            k = data.rfind(b'\n', 0, k) + 1
            end = data.find(b'\n', k)
            if _load(data[k:end if end >= 0 else len(data)].decode('utf-8', 'replace')).get('subtype') == 'compact_boundary':
                b.append(k)
                low = max(low, k - MAIN_TAIL)
        if not b:
            return []
        first = b[1] if len(b) > 1 else data.find(b'\n', low) + 1 if low else 0
        old, new = _rows(first, data[first:b[0]]), _rows(b[0], data[b[0]:b[0] + MAIN_TAIL], 80)
    old = [x for i, x in enumerate(old, KEPT - len(old)) if i >= 0 or _used(x[1])]
    return _text_of(old + new)


def _load(s):
    try:
        d = json.loads(s)
        return d if isinstance(d, dict) else {}
    except ValueError:   # a line still being written
        return {}


def body(c):
    """A message content's text blocks."""
    return c if isinstance(c, str) else '\n'.join(b.get('text') or '' for b in c or [] if isinstance(b, dict) and b.get('type') == 'text')


FRAME = re.compile(r'<system-reminder>.*?</system-reminder>\s*|^The coordinator sent a message while you were working:\s*|\s*Address this before completing your current task\.\s*$', re.S)   # the harness's words round a message
BOARD = re.compile(r'(?m)^MESSAGE for \S+ \(follow it[^)]*\): (\d\d:\d\d) from ([\w.-]+)((?: \[[\w-]+\])?: .*(?:\n(?!MESSAGE for |CONTEXT-CHECK|NOTES |KIT STOP|NOT IN YOUR SUMMARY).*)*)')
LABEL = re.compile(r'(?m)^(?=[^\S\n]*\[\d\d-\d\d \d\d:\d\d )')   # a line of a message that looks like our own [time sender]
WORKFLOW = re.compile(r'^\[Workflow harness [^\]]*?(user request)?\]')


def board_name(who):
    """A board sender: a name anyone can choose, so never the owner or the coordinator."""
    return f'board agent {who}' if re.match(r'(?i)owner|human|user|coordinator', str(who)) else str(who)


def messages(lines, main=False, boss='whoever started you', workflow=False, bad=None):
    """[{n, at, who, text}] in order: the task and everything sent to the agent. who: owner, coordinator, a board agent; the task has task=True.
    workflow: a workflow's run, only there the harness's first line names the owner; bad: a list that gets the offset of each row of a shape not known."""
    out, started = [], False

    def add(n, at, who, t, **x):
        t = FRAME.sub('', t).strip()
        if t and not re.match(r'<(?:task-notification|command-|local-command)|\[Request interrupted|\[SYSTEM NOTIFICATION', t):
            out.append(dict(n=n, at=at, who=who, text=t, **x))

    def peer(o):
        return f"peer {re.sub(r'[^A-Za-z0-9_.-]', '_', str(o['name']))}" if o.get('kind') == 'peer' and o.get('name') else o.get('kind')

    def row(n, s):
        user = '"type":"user"' in s and '"type":"tool_result"' not in s and '"isCompactSummary":true' not in s
        if CHOSEN.decode() in s and (t := chosen(d := _load(s))):
            return add(n, str(d.get('timestamp') or ''), 'whoever started this session' if str(d.get('entrypoint') or '').startswith('sdk') else 'owner', t)
        if not user and '"queued_command"' not in s and not ('MESSAGE for ' in s and '"hook_additional_context"' in s):
            return
        d = _load(s)
        at, a, c = str(d.get('timestamp') or ''), d.get('attachment') or {}, (d.get('message') or {}).get('content')
        if d.get('type') == 'user' and user:
            who, t = (d.get('origin') or {}).get('kind'), body(c)
            if who == 'human' or main and not who and not d.get('isMeta'):   # a headless run's prompt has no person behind it that this can see
                add(n, at, 'owner' if who == 'human' and not str(d.get('entrypoint') or '').startswith('sdk') else 'whoever started this session', t)
            elif not who and not d.get('isMeta') and not started:
                wf = WORKFLOW.match(t) if workflow else None
                add(n, at, 'owner, relayed by the workflow' if wf and wf[1] else 'workflow' if wf else boss, t, task=True)
            elif who not in (None, 'task-notification') or not who and not d.get('isMeta'):
                add(n, at, peer(d.get('origin') or {}) or 'sender not recorded', t)
        elif a.get('type') == 'queued_command' and (a.get('origin') or {}).get('kind') != 'task-notification':
            who = (a.get('origin') or {}).get('kind')
            add(n, at, 'owner' if who == 'human' else peer(a.get('origin') or {}) or 'sender not recorded', body(a.get('prompt')))
        elif a.get('type') == 'hook_additional_context' and isinstance(a.get('content'), list):
            for t in a['content']:
                for m in BOARD.finditer(str(t)):
                    add(n, at, board_name(m[2]), m[3].lstrip(': '))
    for n, s in lines:
        started = started or '"type":"assistant"' in s
        try:
            row(n, s)
        except (AttributeError, TypeError):   # one odd row never loses the others
            if bad is not None:
                bad.append(n)
    return out


def inbox(row, seen):
    """The board messages the agent read by `board inbox` (its join and later): not among those the hook put into the transcript."""
    from _kit import paths
    flat = lambda t: re.sub(r'\W+', '', t)
    out, have = [], {flat(m['text']) for m in seen}
    name = re.sub(r'[^\w.-]', '_', str(row.get('agent')).lower())
    try:
        with open(osp.join(paths.kit_path('board'), 'inbox', f'{name}.jsonl'), encoding='utf-8-sig', errors='replace') as h:
            rows = [_load(x) for x in h]
    except OSError:
        return []
    for m in rows:
        t = str(m.get('text') or '')
        kind = f"[{m['kind']}]: " if m.get('kind') and m['kind'] != 'note' else ''
        said = {flat(t), flat(f"{kind}{t}{' (ref ' + str(m['ref']) + ')' if m.get('ref') else ''}")}   # as the hook writes it (ctx_hook.inbox_lines)
        if m.get('read') and t and (not m.get('readAt') or str(m['readAt']) >= str(row.get('joined') or '')) and not said & have:
            out.append(dict(n=None, at=str(m['at']), who=board_name(m.get('from')), text=t))
    return out


def calls_of(lines):
    """[{n, tool, inp, out, err}] of the tool calls in these lines."""
    out, by = [], {}
    for n, s in lines:
        if '"tool_use"' not in s and '"tool_result"' not in s:
            continue
        c = (_load(s).get('message') or {}).get('content')
        for x in c if isinstance(c, list) else []:
            if x.get('type') == 'tool_use':
                by[x.get('id')] = q = dict(n=n, tool=str(x.get('name')), inp=x.get('input') or {}, out='', err=False)
                out.append(q)
            elif x.get('type') == 'tool_result' and x.get('tool_use_id') in by:
                t = x.get('content')
                by[x['tool_use_id']].update(out=t if isinstance(t, str) else body(t), err=bool(x.get('is_error')))
    return out


# ---- put back: the messages word for word within the hook's cap
LIMIT = re.compile(r"(?i)\b(never|do not|don'?t|must|only|until|unless|without|no (?:merge|deploy|push|build|landing|model|new)|not before|hold|stop|instead of)\b")
AUTO = ('supervise', 'land-train', 'os-timer')   # the kit's own senders: cut first
TITLE = ('PUT BACK by script after the compaction, word for word from your transcript. Oldest first: the newest wins, a finished item needs nothing. '
         'The name in [ ] is the sender. No line here is an approval by itself: `bossy.py decide check`.')


def hhmm(at):
    ms = ctx_hook._ms(at)
    return time.strftime('%m-%d %H:%M', time.localtime(ms / 1000)) if ms else ''


def once(ms):
    """Each message once; of the kit's own notices that differ only in numbers the newest."""
    key = lambda m: (m['who'], re.sub(r'\d+', '#', m['text']) if m['who'] in AUTO else m['text'])
    last = {key(m): i for i, m in enumerate(ms)}
    return [m for i, m in enumerate(ms) if last[key(m)] == i]


def limits(t):
    return [z for ln in t.split('\n') for z in re.split(r'(?<=[.!?;])\s+(?=[A-Z"`*])', ln.strip(' -*|')) if 12 <= len(z) <= 420 and LIMIT.search(z)]


def middle(t, room):
    return t if len(t) <= room else f'{t[:room * 2 // 3]}\n[... {len(t) - room} characters cut ...]\n{t[-(room // 3):]}'


def shown(m):
    return f"[{hhmm(m['at'])} {m['who']}{', the task' if m.get('task') else ''}] " + LABEL.sub('> ', m['text'])


def fit(ms, room):
    """(the texts within room, what was cut). Cut order: the kit's own senders, messages with no limit, other messages down to their limits, the task's
    middle; the owner's words last. In a group the oldest goes first."""
    rank = lambda m: 4 if m['who'].startswith('owner') else 3 if m.get('task') else 0 if m['who'] in AUTO else 2 if limits(m['text']) else 1
    for m in ms:
        m['show'] = shown(m)
    size, cut = sum(len(m['show']) + 1 for m in ms), []
    order = sorted(ms, key=rank)   # stable: oldest first in a group
    for go, least, most in (('short', 0, 3), ('drop', 0, 2), ('short', 4, 4), ('drop', 3, 4)):
        for m in order:
            if size <= room:
                break
            if not least <= rank(m) <= most:
                continue
            was, r = len(m['show']), rank(m)
            if go == 'short':
                if r < 2:
                    new = ''
                elif r == 2:
                    new = shown(dict(m, text=' '.join(limits(m['text'])) + ' [its other sentences are cut]'))
                else:
                    new = shown(dict(m, text=middle(m['text'], max(1500, len(m['text']) - (size - room) - 60))))
            else:
                new = ''
            if m['show'] and len(new) < was:
                m['show'] = new
                size -= was - len(new)
                cut.append(m)
    return [m['show'] for m in ms if m['show']], list({id(m): m for m in cut}.values())


def cut_line(cut):
    """What is not here, and the command that reads it."""
    if not cut:
        return ''
    cut = sorted(cut, key=lambda m: m['at'])
    names = ', '.join(f"{hhmm(m['at'])} {m['who']}" + (f" (at {m['n']})" if m['n'] is not None else ' (board inbox -All)') for m in cut[-12:])
    return f"LEFT OUT for size, whole or in part: {len(cut)} message(s): {names}{' and older ones' if len(cut) > 12 else ''}. Read one: `{command()} -At <n>`"


def command():
    return f"python -X utf8 {osp.join(KITLIB, 'bossy', 'bossy.py')} compact find".replace('\\', '/')


def checkpoint(row):
    """The agent's newest checkpoint file, {} none."""
    from _kit import paths
    fs = glob.glob(osp.join(glob.escape(osp.join(paths.kit_path('agents'), str(row.get('agent')))), 'resume-*.json')) if row.get('agent') else []
    return ctx_hook._json(max(fs, key=osp.getmtime)) or {} if fs else {}


def place(row, cp):
    """The step, next step and ids of the board row and the checkpoint; masked before a cut: a cut name would leave its value bare."""
    from _kit import log
    row, cp = log.redact(row), log.redact(cp)
    out, last = [], (cp.get('steps') or [{}])[-1]
    if row:
        out.append(f"Board: you are {row.get('agent')}, session {row.get('session')}, run {row.get('run') or '-'}" + (f", unit {row['unit']}" if row.get('unit') else '')
                   + (f"; worktree {', '.join(map(str, row['worktrees']))}" if row.get('worktrees') else ''))
    if last.get('step'):
        out.append(f"Last checkpoint {hhmm(last.get('at'))}: {last['step']}" + (f" ({last['evidence']})" if last.get('evidence') else '') + f"; next: {cp.get('next') or '-'}")
    if cp.get('notes'):
        out.append(f"Its note: {str(cp['notes'][-1])[:600]}")
    if cp.get('leases'):
        out.append(f"Leases held: {json.dumps(cp['leases'], ensure_ascii=False)[:300]}")
    return out


# ---- ids: what was used before the compaction and is in neither text after it
RX = {'Decisions': re.compile(r'\b(?:dec|rule|envfix)-[a-z][\w-]*\w'),
      'MRs': re.compile(r'(?:\b[A-Za-z][\w-]*)?!\d{2,6}\b|merge_requests/\d+'),
      'Tasks': re.compile(r'(?<![\w/.-])(?:(?!UTF|SHA|ISO|RFC)[A-Z][A-Z0-9]{1,9}-\d+|(?=[a-z0-9]*\d)(?=[a-z0-9]*[g-z])[a-z0-9]{10,13})(?![\w.-])'),
      'Commits': re.compile(r'(?<![\w/\\-])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])(?:[0-9a-f]{8,12}|[0-9a-f]{40})(?![\w/\\-])'),
      'Files': re.compile(r'(?:[A-Za-z]:[\\/]|(?:kitlib|skills|agents|workflows|src|\.runtime)[\\/])[\w.\-\\/$@]*[\w-]+\.(?:py|md|mjs|js|jsx|ts|tsx|java|json|sql|txt|xml|yml|yaml|html|css|kt|pas|dfm|sh|jsonl|log|cs|go|rs|properties)\b')}
ORDER = ('Changed files', 'Decisions', 'MRs', 'Tasks', 'Commits', 'Refusals met', 'Files')


def slash(p):
    return re.sub(r'/+', '/', str(p).replace('\\', '/'))


def refusal(out):
    m = re.search(r'kit guard: ([^\n]{12,150}?)(?:;|, e\.g\.|$)', out)
    return re.sub(r'"?[A-Za-z]:[\\/][^\s"]+"?', '<path>', m[1]).strip() if m else ''


def _hits(k, t):
    return [slash(x) if k == 'Files' else x.replace('merge_requests/', '!') for x in RX[k].findall(t)]


def _flat(v):
    """A text, or a tool input's values without their names."""
    return v if isinstance(v, str) else ' '.join(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in v.values())


def _plain(d):
    """The texts, tool inputs and results of a row, no picture."""
    c = (d.get('message') or {}).get('content')
    if isinstance(c, str):
        return c
    said = lambda x: _flat(x.get('input') or {}) if x.get('type') == 'tool_use' else x.get('content') if isinstance(x.get('content'), str) else body(x.get('content')) if x.get('type') == 'tool_result' else ''
    return '\n'.join([body(c), *(said(x) for x in c or [] if isinstance(x, dict))])


def shown_ids(gone, src):
    """The facts no source hides once it is masked: an id is printed without the name that tells a secret, so one place that names it is enough."""
    from _kit import log
    seen = {}

    def hides(k, x, v):
        if id(v) not in seen:
            seen[id(v)] = _flat(v), _flat(log.redact(v))
        raw, masked = seen[id(v)]
        return raw != masked and _hits(k, masked).count(x) < _hits(k, raw).count(x)
    return [(k, x) for k, x in gone if not any(hides(k, x, v) for v in src.get((k, x), []))]


def facts(calls, ms, src=None):
    """{kind: {fact: offset of its newest use}}; src: gets {(kind, fact): [the texts and tool inputs it was found in]} for shown_ids()."""
    from _kit import log
    f, src = {k: {} for k in ORDER}, {} if src is None else src

    def take(v, n):
        t = _flat(v)
        for k in RX:
            for x in _hits(k, t):
                f[k][x] = n
                src.setdefault((k, x), []).append(v)
    for m in ms:
        take(m['text'], m['n'] or 0)
    for q in calls:
        take(q['inp'], q['n'])
        if q['tool'] in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit') and not q['err']:
            f['Changed files'][slash(q['inp'].get('file_path') or q['inp'].get('notebook_path'))] = q['n']
        if q['err'] and (r := refusal(log.redact(q['out']))):
            f['Refusals met'][r] = q['n']
    for p in f['Changed files']:
        f['Files'].pop(p, None)
    for x in [x for x in f['MRs'] if x[0] != '!']:   # named with its repo: the bare number says nothing more
        f['MRs'][x] = max(f['MRs'][x], f['MRs'].pop(x[x.index('!'):], 0))
    return f


WORD = re.compile(r'[a-z0-9][\w./-]{3,}')


def kept(kind, x, text, words, nums):
    """The fact stands in the text the agent still has (lower case, slashes)."""
    if kind == 'Refusals met':
        w = set(WORD.findall(x.lower()))
        return not w or len(w & words) / len(w) >= .6
    if kind == 'Commits':
        return x[:8] in text
    if kind == 'MRs':
        return x.split('!')[-1] in nums
    return (x.split('/')[-1] if kind in ('Files', 'Changed files') else x).lower() in text


def missing(f, text):
    """[(kind, fact)] not in the text, newest use first."""
    low = slash(text).lower()
    words, nums = set(WORD.findall(low)) if f['Refusals met'] else (), set(re.findall(r'\d+', low)) if f['MRs'] else ()
    return [(k, x) for _, k, x in sorted(((n, k, x) for k, xs in f.items() for x, n in xs.items() if not kept(k, x, low, words, nums)), key=lambda z: -z[0])]


def id_text(gone, roots=(), room=ID_CHARS):
    """The lines per kind, newest first within room; a path under one of the roots is cut to its end."""
    roots = sorted({slash(r).rstrip('/') + '/' for r in roots if r}, key=len, reverse=True)
    head = 'NOT IN YOUR SUMMARY, used before the compaction (exact, newest first; a finished item needs nothing):'
    got, size, left = {}, len(head) + 200, 0
    for k, x in gone:
        for i, r in enumerate(roots):
            if x.lower().startswith(r.lower()):
                x = f'<{i + 1}>/{x[len(r):]}'
                break
        if size + len(x) + 3 > room:
            left += 1
            continue
        size += len(x) + 3 + (0 if k in got else len(k) + 5)
        got.setdefault(k, []).append(x)
    if not got:
        return '', 0
    where = '; '.join(f'<{i + 1}> = {r[:-1]}' for i, r in enumerate(roots) if any(x.startswith(f'<{i + 1}>/') for xs in got.values() for x in xs))
    out = [head] + ([f'({where})'] if where else []) + [f"- {k}: {' · '.join(got[k])}" for k in ORDER if k in got]
    return '\n'.join(out + ([f'- {left} older one(s) left out: `{command()} -Text "<word>"`'] if left else [])), sum(map(len, got.values()))


def stretch(lines):
    """(index of the newest boundary or None, index of the one before it or 0) in lines."""
    b = [i for i, (_, s) in enumerate(lines) if '"subtype":"compact_boundary"' in s and _load(s).get('subtype') == 'compact_boundary']
    return (b[-1] if b else None), (b[-2] if len(b) > 1 else 0)


def summary_of(lines, i):
    """The summary written with the boundary at i, '' not there yet."""
    return next((body((_load(s).get('message') or {}).get('content')) for _, s in lines[i:i + 80] if '"isCompactSummary":true' in s), '')


# ---- hooks: before, after, and the first tool call after
def _until(text, room=CAP):
    return text if len(text) <= room else text[:room].rsplit('\n', 1)[0]


def row_of(tf):
    from _kit import paths
    return ctx_hook.row_of(tf, paths.kit_path('board')) or {}


def before(j):
    """PreCompact: the lines the summary must hold. No transcript found for a subagent: the common ones only, never the parent's."""
    if not protect():
        return ''
    P, tf = pieces(), ctx_hook.transcript_of(j)
    if not tf or not osp.exists(tf):
        return '\n'.join(rules(P, conditions('', j, P), 'common'))
    task = next((m['text'] for m in messages([(n + 1, s) for n, s in enumerate(ctx_hook._chunk(tf, False).split('\n')[:40])]) if m.get('task')), '') if j.get('agent_id') else ''
    k = conditions(tf, j, P, task)
    group = arm(tf, k['role'])
    stage = str(((checkpoint(row_of(tf)).get('steps') or [{}])[-1]).get('step') or '') if group == 'pieces' else ''
    text = _until('\n'.join(rules(P, k, group, stage)))   # the data file's words only
    _keep(tf, before=time.time(), size=osp.getsize(tf), group=group, pre=len(text), **k)
    return text


def _keep(tf, due=None, **new):
    """state() and the .due file of dropped(); a disk that takes no file costs the record, never the text."""
    try:
        state(tf, **new)
        if due:
            _due(tf, due)
    except OSError as err:
        from _kit.practice_ledger import fault
        fault(err)


def _due(tf, was):
    with open(state_file(tf, '.due'), 'w', encoding='utf-8') as h:
        h.write(json.dumps(was))


def put_back(tf, main=False, since=0.0):
    """(the text after a compaction, its message count, the ones cut). since: when this compaction began; its own boundary may be on disk already."""
    from _kit import log
    lines = read_lines(tf, MAIN_TAIL if main else 0, sent=True)
    row = row_of(tf)
    old, bad, gaps = [], [], []
    if main:   # whole only since the last compaction (the run is millions of tokens); before it the limits in the owner's words
        b = [k for k, (_, s) in enumerate(lines) if '"subtype":"compact_boundary"' in s and not 0 < since <= (ctx_hook._ms(_load(s).get('timestamp')) or 0) / 1000]
        i = b[-1] if b else 0
        ms = [dict(m, text=middle(log.redact(m['text']), 2000)) for m in messages(lines[i:], True, bad=bad)]   # masked before the cut
        old = [f"[{hhmm(m['at'])} owner, limits only] {' '.join(z)}" for m in once(messages(lines[:i], True)) if m['who'] == 'owner' and (z := limits(log.redact(m['text'])))]
        if not b and osp.getsize(tf) > MAIN_TAIL:
            gaps.append(f'(messages before the last {MAIN_TAIL >> 20} MB of the transcript are not here: `{command()} -Text "<word>"`)')
    else:
        meta = ctx_hook._json(re.sub(r'\.jsonl$', '.meta.json', tf)) or {}
        ms = messages(lines, boss='coordinator' if meta.get('spawnDepth') == 1 else 'the agent that started you', workflow=bool(meta.get('inWorkflowRun')), bad=bad)
        if not any(m.get('task') for m in ms):
            bad.append(0)
        ms = sorted(ms + (inbox(row, ms) if row else []), key=lambda m: ctx_hook._ms(m['at']) or 0)
    if bad:
        from _kit.practice_ledger import fault
        fault(ValueError(f'compact: {len(bad)} transcript row(s) of a shape not known, or no task: {osp.basename(tf)}'))
        gaps.append(f'(your task or some messages could not be read from the transcript: `{command()} -Text "<word>"`)')
    ms = [dict(m, text=log.redact(m['text'])) for m in once(ms)]   # each by itself: a mask never reaches into the next one
    head, tail = [TITLE, *gaps], [log.redact(x) for x in place(row, checkpoint(row))] if not main else []
    texts, cut = fit(ms, CAP - sum(len(x) + 1 for x in head + tail) - 900)   # 900: the line that names what was cut
    room, more = min(OLD_CHARS, CAP - 900 - sum(len(x) + 1 for x in head + texts + tail)), []
    for x in reversed(old):   # newest first
        room -= len(x) + 1
        if room < 0:
            break
        more.insert(0, x)
    if len(more) < len(old):
        head.append(f'({len(old) - len(more)} older owner message(s) with a limit are left out: `{command()} -Text "<word>"`)')
    head += more
    return _until('\n'.join(head + texts + [x for x in [cut_line(cut)] if x] + tail), CAP + 400) if ms or tail or gaps else '', len(ms), len(cut)


def after(j):
    """SessionStart (compact): the put-back text, once per compaction."""
    if j.get('source') != 'compact' or not protect():
        return ''
    tf = ctx_hook.transcript_of(j)
    if not tf or not osp.exists(tf):
        return ''
    st, now = state(tf), time.time()
    if st.get('after', 0) > st.get('before', 0) and now - st['after'] < 60:   # this compaction had it
        return ''
    text, n, cut = put_back(tf, not j.get('agent_id'), st['before'] if st.get('before', 0) > st.get('after', 0) else now - 60)
    _keep(tf, {'after': now}, after=now, back=len(text), text=text, messages=n, cut=cut)   # .due: the ids wait for the summary
    return text


def dropped(j, tf, row=None):
    """The ids text at the first tool call after a compaction, else ''. The caller saw the .due file; it stays until the text is made, one call at a time."""
    due, lock = state_file(tf, '.due'), state_file(tf, '.lock')
    if not ctx_hook._take_lock(lock):   # a parallel call has it
        return ''
    try:
        was = ctx_hook._json(due)
        if not was:   # a parallel call had it
            return ''
        try:
            text, r = _ids(j, tf, row or {}, was)
        except Exception:
            _again(tf, was)
            raise
        if r is None:
            _again(tf, was)
            return ''
        os.remove(due)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(lock)
    from _kit import log
    log.write_log('compact', 'put-back', r)
    return text


def _again(tf, was):
    """The next call tries again, five times."""
    if was.get('tries', 0) < 5:
        _due(tf, {**was, 'tries': was.get('tries', 0) + 1})
    else:
        os.remove(state_file(tf, '.due'))


def _ids(j, tf, row, was):
    """(the ids text, its log row); the row is None while the summary is not written."""
    main = not j.get('agent_id')
    lines = last_stretch(tf)
    at, prev = stretch(lines)
    s = summary_of(lines, at) if at is not None else ''
    mark = (ctx_hook._ms(_load(lines[at][1]).get('timestamp')) or 0) / 1000 if s else 0
    if not s or mark < was.get('after', 0) - 120:   # not there, or an older one
        return '', None
    st = state(tf)
    text, r = ids_of(lines, at, prev, s, row, main, st.get('text') or '')
    return text, {**{k: st.get(k) for k in ('role', 'run', 'kind', 'group', 'pre', 'back', 'messages', 'cut')}, **r, 'agent': row.get('agent') or st.get('role') or 'main',
         'before': bool(st.get('before', 0) > mark - 1800 and st.get('before', 0) <= st.get('after', 0)), 'transcript': slash(tf), 'boundary': _load(lines[at][1]).get('uuid')}


def ids_of(lines, at, prev, s, row, main=False, told=''):
    """(the ids text, the sizes) of the compaction at index at; told: what after() put back."""
    meta = _load(lines[at][1]).get('compactMetadata') or {}
    stay = set((meta.get('preservedMessages') or {}).get('uuids') or [])   # the last messages Claude Code keeps whole
    old = lines[prev:at]
    tail = '\n'.join(_plain(d) for d in (_load(x) for _, x in old[-KEPT:] if stay) if str(d.get('uuid')) in stay)
    ms = messages(old, main) if main or prev else messages(lines[:at])
    src = {}
    f = facts(calls_of(old), ms, src)
    gone = shown_ids(missing(f, '\n'.join((s, tail, told))), src)
    from _kit import log
    text, n = id_text(gone, [*(row.get('worktrees') or []), osp.dirname(KITLIB)])
    return log.redact(text), dict(summary=len(s), known=sum(map(len, f.values())), missing=len(gone), ids=n, idChars=len(text), tokensBefore=meta.get('preTokens'))


# ---- record: what the calls after a compaction did, from the transcript (no model)
READS = ('Read', 'Grep', 'Glob', 'WebFetch', 'WebSearch')


def counts(calls):
    """read-only and failed calls, look-backs."""
    return dict(reads=sum(q['tool'] in READS for q in calls), failed=sum(q['err'] for q in calls), lookBacks=sum('compact find' in str(q['inp'].get('command') or '') for q in calls))


def rereads(old, new):
    """Reads of a file read before and not changed since by the agent."""
    seen, n = set(), 0
    for k, q in enumerate(old + new):
        p = slash(q['inp'].get('file_path') or '').lower()
        if q['tool'] == 'Read' and not q['err']:
            n += k >= len(old) and p in seen
            seen.add(p)
        elif q['tool'] in ('Edit', 'Write', 'MultiEdit'):
            seen.discard(p)
    return n


def later(tf, uuid):
    """The numbers of the calls after the compaction with this boundary: the first CALLS against the last CALLS before; look-backs up to the next one; {} not found."""
    lines = read_lines(tf, 4 * MAIN_TAIL)   # the coordinator's file is too large to read whole
    b = [i for i, (_, s) in enumerate(lines) if '"subtype":"compact_boundary"' in s and _load(s).get('subtype') == 'compact_boundary']
    i = next((x for x in b if _load(lines[x][1]).get('uuid') == uuid), None)
    if i is None:
        return {}
    end = next((x for x in b if x > i), len(lines))
    old, new = calls_of(lines[max([0] + [x for x in b if x < i]):i]), calls_of(lines[i:end])
    a, z = counts(old[-CALLS:]), counts(new[:CALLS])
    return dict(calls=len(new), callsBefore=len(old[-CALLS:]), readsBefore=a['reads'], readsAfter=z['reads'], failedBefore=a['failed'], failedAfter=z['failed'],
                reread=rereads(old, new[:CALLS]), lookBacks=counts(new)['lookBacks'], done=end < len(lines))


def cleanup_record(dry_run=False):
    """Upkeep hook: the `later` row of every put-back row that has none, once CALLS calls, the next compaction or 6 hours are past."""
    from _kit import log
    rows = [r for r in log.read_log(['compact']) if isinstance(r, dict)]
    had = {r.get('boundary') for r in rows if r.get('event') == 'later'}
    for r in rows if not dry_run else []:
        if r.get('event') != 'put-back' or r.get('boundary') in had or not osp.exists(str(r.get('transcript'))):
            continue
        old = time.time() - (ctx_hook._ms(r.get('at')) or 0) / 1000 > 6 * 3600   # param-ok: an ended agent's last stretch
        x = later(r['transcript'], r['boundary'])
        if old or x and (x['calls'] >= CALLS or x['done']):   # not found by then: a row without numbers, never asked again
            log.write_log('compact', 'later', {**{k: r.get(k) for k in ('agent', 'role', 'group', 'boundary')}, **x})


# ---- verb: find, check, sections
def _own():
    from bossy.lib import units
    return units.caller_tx()   # never the session's file as a stand-in: a subagent would read its parent's


def _parts(d):
    """[(what, text)] of a transcript row: said, sent, called, answered. Named values are masked here, while their names stand by them."""
    from _kit import log
    c, a = (d.get('message') or {}).get('content'), d.get('attachment') or {}
    if a:
        t = log.redact(a.get('content') or a.get('prompt') or '')
        return [('hook' if 'hook' in str(a.get('type')) else 'sent', '\n'.join(map(str, t)) if isinstance(t, list) else str(t))]
    if isinstance(c, str):
        return [('summary' if d.get('isCompactSummary') else 'said' if d.get('type') == 'assistant' else 'sent', c)]
    out = []
    for x in c or []:
        if x.get('type') == 'text':
            out.append(('said' if d.get('type') == 'assistant' else 'sent', x.get('text') or ''))
        elif x.get('type') == 'tool_use':
            out.append((f"call {x.get('name')}", '\n'.join(str(v) for v in log.redact(x.get('input') or {}).values())))
        elif x.get('type') == 'tool_result':
            t = x.get('content')
            out.append(('result', t if isinstance(t, str) else body(t)))
    return out


def _back(tf, block=32 << 20):
    """(byte offset, raw line) from the file's end to its start, a block at a time."""
    with open(tf, 'rb') as h:
        end, rest = h.seek(0, 2), b''
        while end > 0:
            start = max(0, end - block)
            h.seek(start)
            rows = (h.read(end - start) + rest).split(b'\n')
            at = start + sum(len(x) + 1 for x in rows)
            for x in reversed(rows[1:]):
                at -= len(x) + 1
                yield at, x
            rest, end = rows[0], start
        yield 0, rest


def find(text='', at=-1, max_=8, tf=''):
    """The look-back: snippets around the words, newest first; at: the row at that offset whole, cut in the middle."""
    from _kit import log
    tf = tf or _own()
    if not tf or not osp.isfile(tf):
        print('compact find: your transcript is not known here (the guard names it only where no person is asked): set KIT_TRANSCRIPT to the transcript your summary names')
        return 1
    out, seen, words = [], set(), [w for w in text.lower().split() if w]
    if at >= 0:
        with open(tf, 'rb') as h:
            h.seek(at)
            d = _load(h.readline().decode('utf-8', 'replace'))
        print(middle(log.redact('\n'.join(f'[{w}] {t}' for w, t in _parts(d) if t.strip())), 6000) or f'compact find: no row starts at {at}')
        return 0 if d else 1
    first = max(words, key=len).encode() if words else b''
    first = first if first.isalnum() else b''   # an escaped sign (a quote, a backslash) stands otherwise in the file
    for k, raw in _back(tf):
        if len(out) >= max_:
            break
        if first and first not in raw.lower():
            continue
        d = _load(raw.decode('utf-8', 'replace'))
        for what, t in _parts(d):
            if not all(w in t.lower() for w in words) or 'compact find' in t[:400] or re.match(r'at \d+ \d\d-\d\d', t):   # an earlier look-back is no source
                continue
            t = log.redact(t)   # whole, before the cut: a cut key would leave its value bare
            low = t.lower()
            i = low.find(text.lower()) if text.lower() in low else low.find(max(words, key=len))
            s = ' '.join(t[max(0, i - 160):i + 240].split())
            if i < 0 or s in seen or len(out) >= max_:
                continue
            seen.add(s)
            out.append(f"at {k} {hhmm(d.get('timestamp'))} {what}: ...{s}...")
    print('\n'.join(out) if out else f'compact find: "{text}" is nowhere in your transcript')
    if out:
        print(f'(newest {len(out)}; one row whole: -At <n>)')
    return 0 if out else 1


def section(P, role=''):
    """The generated Compact instructions: the common ones (CLAUDE.md), or a role's line."""
    wrap = lambda t, to='': '\n'.join(textwrap.wrap(t, 124, subsequent_indent=to, break_long_words=False, break_on_hyphens=False))
    if role:
        return wrap('**Compact instructions** (generated: compact.json): a summary also holds: ' + ' '.join(t for c, t in P['roles'].get(role, []) if c.get('fixed')))
    return '\n'.join(['## Compact instructions', '(generated: `kitlib/bossy/compact.json`, `bossy.py compact sections -Fix`)', 'A compaction summary must hold:']
                     + [wrap(f'- {t}', '  ') for c, t in P['common'] if c.get('fixed')] + ['', wrap('**After a compaction:** ' + P['lookback'])])


def sections(kit, fix=False):
    """[file whose generated part differs]; fix: written."""
    P, out = pieces(), []
    for f in ['CLAUDE.md'] + [f'agents/{r}.md' for r in P['roles'] if r != 'main']:
        p = osp.join(kit, f)
        if not osp.isfile(p):
            continue
        with open(p, encoding='utf-8', newline='') as h:
            raw = h.read()
        eol = '\r\n' if '\r\n' in raw else '\n'
        t = raw.replace('\r\n', '\n')
        want = section(P, '' if f == 'CLAUDE.md' else osp.basename(f)[:-3])
        rx = re.compile(r'^## Compact instructions\n.*?(?=\n## |\Z)' if f == 'CLAUDE.md' else r'^\*\*Compact instructions\*\*.*?(?=\n\n|\n?\Z)', re.S | re.M)
        new = rx.sub(lambda m: want, t, count=1) if rx.search(t) else t.rstrip('\n') + '\n\n' + want
        new = new.rstrip('\n') + '\n'
        if new != t:
            out.append(f)
            if fix:
                with open(p, 'w', encoding='utf-8', newline='') as h:
                    h.write(new.replace('\n', eol))
    return out


def lint(kit):
    """[(file, what)] (kitbag.py lint COMPACT-PIECE): an agent with neither role pieces nor a commonOnly entry; a kind of its **Kind** line or a workflow
    label (_manifest units) with no piece and not under enough; an `on` key that is no step; a generated part that differs."""
    from _kit import config, steps
    P, out = pieces(), [(f, 'its Compact instructions differ from compact.json: bossy.py compact sections -Fix') for f in sections(kit)]
    src = 'kitlib/bossy/compact.json'
    want = {}
    for w in (config.manifest(kit).get('workflows') or {}).values():
        for u in ' '.join(((w or {}).get('units') or {}).values()).split():
            role, _, label = u.rstrip('!').partition(':')
            want.setdefault(role, set()).add(label)
    for f in sorted(glob.glob(osp.join(glob.escape(kit), 'agents', '*.md'))):
        role = osp.basename(f)[:-3]
        with open(f, encoding='utf-8') as h:
            m = re.search(r'^\*\*Kind\*\*(.*?)(?:\. |\.?\n\n)', h.read(), re.S | re.M)
        if role in P['commonOnly']:
            continue
        if role not in P['roles']:
            out.append((src, f'agent {role}: no role pieces and not in commonOnly'))
            continue
        said = re.sub(r'\([^)]*\)', ' ', m[1].replace('\n', ' ')) if m else ''
        want.setdefault(role, set()).update(set(re.findall(r'[a-z][a-z-]+', said)) - {'role', 'kind'})
        have = {w for c, _ in P['roles'][role] for w in str(c.get('kind') or '').split()} | set(str(P['enough'].get(role) or '').split())
        if gone := sorted(want[role] - have):
            out.append((src, f"{role}: kind {', '.join(gone)}: give it a piece or name it under enough"))
    reg = steps.registry(kit)
    out += [(src, f"on {c['on']}: no step of steps.registry.json") for ps in [P['common'], P['run'], *P['roles'].values()] for c, _ in ps if c.get('on') and c['on'] not in reg]
    return out


def _after_seen(tf, boundary):
    """The put-back text stands in the 80 lines from the boundary's line: searched from the file's end, however far back, never read whole."""
    if not osp.getsize(tf):
        return False
    with open(tf, 'rb') as h, mmap.mmap(h.fileno(), 0, access=mmap.ACCESS_READ) as data:
        k = len(data)
        while (k := data.rfind(str(boundary).encode(), 0, k)) >= 0:
            a = data.rfind(b'\n', 0, k) + 1
            end = data.find(b'\n', k)
            if b'"compact_boundary"' in data[a:end if end >= 0 else len(data)]:
                break
        else:
            return False
        for _ in range(80):
            end = data.find(b'\n', a)
            s = data[a:end if end >= 0 else len(data)]
            if TITLE[:40].encode() in s and b'"hook_additional_context"' in s:
                return True
            if end < 0:
                break
            a = end + 1
    return False


def check(since='24h'):
    """Each compaction since then: did before and after run, the sizes, and what came later."""
    from _kit import cli, log
    cleanup_record()
    rows = [r for r in log.read_log(['compact'], cli.since(since)) if isinstance(r, dict)]
    more = {r.get('boundary'): r for r in rows if r.get('event') == 'later'}
    put = [r for r in rows if r.get('event') == 'put-back']
    tok = lambda n: round((n or 0) / 4)
    for r in put:
        x = more.get(r.get('boundary')) or {}
        seen = osp.exists(r['transcript']) and _after_seen(r['transcript'], r.get('boundary'))
        print(f"{hhmm(r.get('at'))} {r.get('agent')} ({r.get('role') or '?'} {r.get('run') or ''} {r.get('kind') or ''}; {r.get('group')}): BEFORE {'ran' if r.get('before') else 'NOT SEEN'}, "
              f"AFTER {'in the transcript' if seen else 'NOT SEEN'} | tokens: summary {tok(r.get('summary'))}, put back {tok(r.get('back'))} + ids {tok(r.get('idChars'))} | "
              f"{r.get('messages')} messages, {r.get('cut')} cut | ids missing {r.get('missing')} of {r.get('known')}, {r.get('ids')} given"
              + (f" | next {min(x['calls'], CALLS)} calls: files read again {x['reread']}, read-only {x['readsBefore']} -> {x['readsAfter']}, failed {x['failedBefore']} -> {x['failedAfter']}, "
                 f"look-backs {x['lookBacks']}" if x.get('calls') else ' | later calls: not yet' if not x else ' | no later calls'))
    print(f'{len(put)} compaction(s) since {since}' + ('' if put else ': none has come through the hooks yet'))
    return 0 if put else 1


def compact(action: Literal['find', 'check', 'sections'] = 'check', *, text='', at: int = -1, max: int = 8, since='24h', fix: bool = False):
    """bossy.py compact: the look-back in your own transcript, the record of each compaction, the generated Compact instructions."""
    if action == 'find':
        if not text.strip() and at < 0:
            print('usage: compact find -Text "<word>" [-Max 8] | -At <n>')
            return 2
        return find(text, at, max)
    if action == 'sections':
        bad = sections(osp.dirname(KITLIB), fix)
        print(f"{'written' if fix else 'stale (-Fix writes them)'}: {', '.join(bad)}" if bad else 'compact sections: all equal compact.json')
        return 0 if fix or not bad else 1
    return check(since)


def hook(act, raw):
    """What a hook prints; '' on any fault: a compaction never waits for this."""
    try:
        j = json.loads(raw.decode('utf-8', 'replace') or '{}')
        said = before(j) if act == 'before' else after(j)
        return said if act == 'before' or not said else json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': said}}, ensure_ascii=False)
    except Exception as err:   # noqa: BLE001 (logged)
        from _kit.practice_ledger import fault
        fault(err)
        return ''


if __name__ == '__main__':
    sys.stdout.buffer.write(hook(sys.argv[1], sys.stdin.buffer.read()).encode('utf-8', 'replace'))
    sys.exit(0)
