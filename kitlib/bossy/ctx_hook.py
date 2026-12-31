"""ctx_hook.py: the PostToolUse hook (settings.json, Claude Code): the context self-check of every agent, workflow agent and the
coordinator (owner 2026-11-23; port of ctx_hook.py). At budget.reviewAt x budget.window tokens, then every budget.reviewEvery, it adds
one CONTEXT-CHECK line to the agent's context; the agent decides continue or a fresh agent and records it (bossy.py board check
-Decision). Matches `_kit.usage` context check format. Also drives the event queue: a joined agent's unread board msgs
(inbox_lines) and, while a stop covers it, the KIT STOP line (stop_line), notes saved since the agent started (notes.inject_live)
and notes whose task word came up (notes.inject_cue). A content Grep comes back grouped (grep_out): each path once, no line dropped.
A WebFetch page or MCP row result over usage.context.bigResultTokens comes back cut, the whole saved under <logs>/spill (spill_out).
Runs after every tool call: stdlib + _kit (paths; the steps.notes.liveInject switch reads the settings layers; _kit.notes one index
read; _kit.leases for a joined row); kit_config params only once a check may be due.
Usage: python -X utf8 <kit>/kitlib/bossy/ctx_hook.py < hook input | --snapshot <unit> <worktree> (its own detached call: _kit/wip.py). Exit codes: 0 always (a check never blocks a call).
Sections: L26-112 context · L115-298 events · L301-355 search · L358-424 spill · L427-566 main
"""
import json, os, re, sys, time
import os.path as osp

HERE = osp.dirname(osp.abspath(__file__))
KIT = osp.dirname(osp.dirname(HERE))
GONE = []   # this transcript's rows another agent took over
WIP_SEC = 600   # between two looks at a unit's uncommitted code
COMPACT_EARLY = 33000   # compaction starts this far below the window
COMPACT_ASK = 0.75   # the first check at this share of the point where the role is compacted
CUE_CHARS = 40000   # one call's text searched for task words
TASK_TEXT = re.compile(r'clickup|crafty\.py[\\"\']*\s+(?:tracker|prior)|devtools\.py[\\"\']*\s+doc|board inbox')   # calls whose output is searched too


# ---- context: helpers, a transcript and its last call's context
def _json(f):
    try:
        with open(f, encoding='utf-8-sig') as h:
            return json.load(h)
    except (OSError, ValueError):
        return None


def transcript_of(j):
    """A subagent's own transcript (the hook input names the session's): <session>/subagents[/workflows/<wf>]/agent-<id>.jsonl."""
    tp = str(j.get('transcript_path') or '')
    if not tp or not j.get('agent_id'):
        return tp
    sub, name = osp.join(re.sub(r'(?i)\.jsonl$', '', tp), 'subagents'), f"agent-{j['agent_id']}.jsonl"
    if osp.exists(osp.join(sub, name)):
        return osp.join(sub, name)
    try:
        for w in os.listdir(osp.join(sub, 'workflows')):
            f = osp.join(sub, 'workflows', w, name)
            if osp.exists(f):
                return f
    except OSError:
        pass
    return ''   # never the parent's context for a subagent


def _chunk(file, tail):
    with open(file, 'rb') as h:
        size = os.fstat(h.fileno()).st_size
        n = min(size, 512 * 1024)
        h.seek(size - n if tail else 0)
        return h.read(n).decode('utf-8', 'replace')


def _work_files(text):
    """The file names under a .runtime or .state folder in a call's input. Split, not one pattern: a long path must not cost seconds."""
    out = set()
    for word in re.split(r'["\s]+', text):
        parts = re.split(r'[\\/]+', word)
        at = next((i for i, p in enumerate(parts) if p in ('.runtime', '.state')), len(parts))
        out |= {m[0] for m in (re.match(r'.+\.(?:md|json|txt)\b', p) for p in parts[at + 1:]) if m}
    return out


def is_task(text, tf):
    """Does this call read what the agent's task is: the tracker, a doc, the board inbox, a brief or a work file its own prompt names (another list or log names other tasks)."""
    if TASK_TEXT.search(text):
        return True
    names = _work_files(text)
    return any(re.search(r'(?i)brief|^resume-', n) for n in names) or bool(names) and any(n in x and re.search(r'(?:(?<![\w.-])|(?<=(?<!\\)\\[nrt]))' + re.escape(n), x) for x in _prompt(tf) for n in names)   # raw JSON: a line break is \n


def _prompt(tf):
    """The rows before the agent's first answer that hold its prompt (a workflow agent's task is its second user row)."""
    out = []
    for x in _chunk(tf, False).split('\n'):
        if '"type":"assistant"' in x:
            break
        out += [x] if '"type":"user"' in x and '"isMeta":true' not in x else []
    return out


def compact_at(tf):
    """Where this agent's context is compacted: autoCompactWindow of its role (agents/<role>.md) less COMPACT_EARLY; 0 = its role sets none."""
    role = str((_json(re.sub(r'\.jsonl$', '.meta.json', tf)) or {}).get('agentType') or '')
    try:
        with open(osp.join(KIT, 'agents', re.sub(r'[^\w-]', '', role) + '.md'), encoding='utf-8') as h:
            m = re.search(r'(?m)^autoCompactWindow: *(\d+)', h.read(4000))
    except OSError:
        return 0
    return max(0, int(m[1]) - COMPACT_EARLY) if m else 0


def context_of(file):
    """The last model call's context (input + cache write + cache read + output), from the transcript's tail."""
    for line in reversed(_chunk(file, True).split('\n')):
        if '"usage"' not in line:
            continue
        try:
            u = (json.loads(line).get('message') or {}).get('usage')
        except (ValueError, AttributeError):
            continue
        if not u:
            continue
        return sum(int(u.get(k) or 0) for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens'))
    return 0


# ---- events: the board row, its unread msgs, the KIT STOP line
def _ms(at):
    """Date.parse: ISO text -> epoch ms (no zone = local), None when not a date."""
    import datetime
    try:
        d = datetime.datetime.fromisoformat(str(at).replace('Z', '+00:00'))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.astimezone()
    return (d - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)) // datetime.timedelta(milliseconds=1)


def stem(tf):
    """A transcript's name (its agent id or session id): the same however its folder is written."""
    return re.sub(r'\.jsonl$', '', osp.basename(str(tf or '').replace('\\', '/')).lower())


def pointer(tf, board):
    """The file that names the board session of a transcript's last join (written by board.bind)."""
    return osp.join(board, 'by-transcript', f'{stem(tf)}.json')


def _live(r):
    return isinstance(r, dict) and bool(r.get('agent')) and r.get('status') != 'left'


def _printed(text, tf, board):
    """The rows whose SESSION line is in the text, in its order; one bound to another transcript is a quoted line."""
    rows = [_json(osp.join(board, f'{s}.json')) for s in re.findall(r'SESSION ([\w.-]+) {3}\(pass -Session \1 to beat', text)]
    return [r for r in rows if isinstance(r, dict) and (not r.get('transcript') or stem(r['transcript']) == stem(tf))]


def _whole(tf):
    try:
        with open(tf, encoding='utf-8', errors='replace') as h:
            return h.read()
    except OSError:
        return ''


def _heir(r, tf, board):
    """(the row that took r over, True when that is a later join of this same transcript)."""
    h = _json(osp.join(board, f"{r['takenOverBy']}.json")) or {}
    tx = h.get('transcript')
    if not tx:   # that join did not know its transcript: the unit's claim may
        try:
            from _kit import work
            c = ((work.read(work.parse_key(r['unit'])[0]) or {}).get('claims') or {}).get('work') or {}
            tx = c.get('transcript') if c.get('agent') == r['takenOverBy'] else ''
        except Exception:
            tx = ''
    return h, stem(tx) == stem(tf) if tx else f"SESSION {r['takenOverBy']}   (pass" in _whole(tf)


def row_of(tf, board):
    """The live board row of a transcript: the one its last join is stored for. Another transcript took that over: None, and the row is in GONE.
    No join stored (it joined outside the guard, or before joins were stored): the SESSION lines of its first 512 KB; only a row bound to it is GONE."""
    GONE.clear()
    ptr = _json(pointer(tf, board))
    r = _json(osp.join(board, f"{ptr.get('session')}.json")) if isinstance(ptr, dict) else None
    if isinstance(r, dict) and r.get('transcript') and stem(r['transcript']) != stem(tf):
        r = None   # its id was given to another agent
    rows = [] if _live(r) else _printed(_chunk(tf, False), tf, board)
    if r is None and not ptr and not any(map(_live, rows)):
        r = next((x for x in reversed(rows) if x.get('unit') and x.get('takenOverBy') and x.get('transcript')), None)
    for _ in range(9):   # its own later joins, one after the other
        if not (isinstance(r, dict) and r.get('unit') and r.get('takenOverBy')):
            break
        heir, own = _heir(r, tf, board)
        if not own:   # another row of its own that it never left, or a join after it that nobody stored: not replaced
            later = [x for x in _printed(_whole(tf), tf, board) if _live(x) and x.get('session') != r['takenOverBy']
                     and (x.get('transcript') or str(x.get('joined') or '') > str(r.get('joined') or ''))]
            if not later:
                GONE.append(r)
            return next((x for x in reversed(later) if x.get('transcript')), later[-1]) if later else None   # a stored one before one only quoted
        r = heir
    return r if _live(r) else next((x for x in reversed(rows) if _live(x)), None)


def replaced_line():
    """A woken agent whose work unit another agent took (row_of read its rows): it must not write any more."""
    r = GONE[-1] if GONE else {}
    return f"REPLACED: session {r['takenOverBy']} goes on with your work unit since {str(r.get('takenOverAt') or '')[11:16]}: end your turn now, write nothing" if r else ''


def stop_line(row):
    """KIT STOP (skills/crew/SKILL.md "Stop"): every tool call of a live row an open stop covers."""
    from _kit import leases, stops   # only for a joined row: check() put kitlib/ on sys.path
    hit = [p for p in stops.open_holds() if leases.pause_covers(p, row.get('run'), row.get('agent'))]
    return stops.STOP_LINE.format(why=hit[-1].get('reason') or 'stop') if hit else ''


def save_wip(row, tool, cache):
    """Every WIP_SEC, after a call that can change a file: a detached look at the unit's worktree, which saves a snapshot when it changed."""
    trees = [w for w in row.get('worktrees') or [] if osp.basename(w).endswith('-.claude') and osp.isdir(w)]   # the kit's own: what wip.repair and drop_ended reach
    if not row.get('unit') or not trees or tool not in ('Edit', 'Write', 'Bash'):
        return
    mark = osp.join(cache, f"{row['session']}.mark")
    try:
        if time.time() - osp.getmtime(mark) < WIP_SEC:
            return
        os.utime(mark)
    except OSError:
        os.makedirs(cache, exist_ok=True)
        open(mark, 'w').close()
    from _kit.os_ import start_detached
    for w in trees:
        start_detached(sys.executable, ['-X', 'utf8', osp.abspath(__file__), '--snapshot', row['unit'].split('#')[0], w], cwd=HERE)


def _take_lock(lock):
    if osp.dirname(HERE) not in sys.path:
        sys.path.insert(0, osp.dirname(HERE))
    from _kit.locks import try_lock   # only on the rare paths (unread msgs, a due check): the hook stays stdlib-light
    fd = try_lock(lock, stale=10)   # param-ok: stale-lock bound
    if fd is None:
        return False
    os.close(fd)
    return True


def inbox_lines(row, board):
    """Collect and pop unread board inbox notification lines for agent row."""
    name = re.sub(r'[^\w.-]', '_', str(row.get('agent')).lower())
    f, pf = osp.join(board, 'inbox', f'{name}.jsonl'), osp.join(board, 'inbox', f'{name}.pushed')
    if not osp.exists(f):
        return []
    unread = []
    with open(f, encoding='utf-8', errors='replace') as h:
        for line in h:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if isinstance(m, dict) and not m.get('read') and _ms(m.get('at')) is not None:
                unread.append(m)
    from _kit.leases import msg_key   # read_inbox_new skips the keys written here

    def new():
        with open(pf, 'a+', encoding='utf-8') as h:
            h.seek(0)
            seen = set(h.read().splitlines())
        return [m for m in unread if msg_key(m) not in seen]
    if not unread or not new():   # shown before and not marked read: no lock file on every tool call
        return []
    lock = pf + '.lock'
    if not _take_lock(lock):
        return []
    try:
        fresh = new()   # a parallel call may have shown them since
        if not fresh:
            return []
        with open(pf, 'a', encoding='utf-8', newline='\n') as h:
            h.write(''.join(f'{msg_key(m)}\n' for m in fresh))

        def hm(at):
            return time.strftime('%H:%M', time.localtime(_ms(at) / 1000))

        def said(m):   # a line of a message that looks like one of this hook's own is quoted: nobody writes in another's name
            return re.sub(r'(?m)^(?=[^\S\n]*(?:MESSAGE for |KIT STOP|CONTEXT-CHECK|NOTES |NOT IN YOUR SUMMARY|REPLACED: ))', '> ', f"{m.get('text')}{' (ref ' + str(m['ref']) + ')' if m.get('ref') else ''}")
        return [f"MESSAGE for {row.get('agent')} (follow it; a rule holds for your whole run): {hm(m.get('at'))} from {m.get('from')}"
                f"{' [' + str(m['kind']) + ']' if m.get('kind') and m.get('kind') != 'note' else ''}: {said(m)}"
                for m in fresh if m.get('kind') != 'pause']
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass


def decide_seen(j):
    """The main session read a pending ask (`decide show <id>`): a decide-seen wake row, so a later wake wait does not ring it (bossy/lib/wake.py)."""
    cmd = str((j.get('tool_input') or {}).get('command') or '')
    if 'decide show' not in cmd or j.get('agent_id') or j.get('agent_type') or os.environ.get('KIT_AGENT'):
        return
    said = json.dumps(j.get('tool_response'), ensure_ascii=False)
    ids = [i for i in dict.fromkeys(re.findall(r'\bdecide show\s+(?:-Id\s+)?((?:dec|envfix)-[\w-]*\w)', cmd)) if i in said and f'no decision {i}' not in said]
    if ids:
        if osp.dirname(HERE) not in sys.path:
            sys.path.insert(0, osp.dirname(HERE))
        from _kit import wake
        for i in ids:
            wake.post('coordinator', 'decide-seen', None, f"{i} {j.get('session_id') or ''}", quiet=True)


# ---- search: a content Grep's answer with each path once and the line range of the functions hit
def spans(file):
    """(first line, last line, name) of a Python file's functions, classes and methods, outer first; [] when it does not parse."""
    import ast
    try:
        with open(file, 'rb') as h:
            tree = ast.parse(h.read())
    except (OSError, ValueError, SyntaxError, RecursionError, MemoryError):
        return []
    defs = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    out = []
    for n in tree.body:
        for x, name in ([(n, n.name)] if isinstance(n, defs) else []) + [(m, f'{n.name}.{m.name}') for m in (n.body if isinstance(n, ast.ClassDef) else []) if isinstance(m, defs)]:
            out.append((min([x.lineno] + [d.lineno for d in x.decorator_list]), x.end_lineno, name))
    return out


def grep_out(j):
    """The replacement tool_response of a content Grep, or None (nothing to gain, or a form this does not know). The tool repeats the whole path on
    every line: a third of its text (kitty-read-cut, 2026-12-23). Every matched and context line stays, in its order, with its number."""
    ti, r = j.get('tool_input') or {}, j.get('tool_response')
    if j.get('tool_name') != 'Grep' or not isinstance(r, dict) or r.get('mode') != 'content' or not isinstance(r.get('content'), str) or str(ti.get('-n')).lower() == 'false':
        return None
    text, cwd = r['content'], str(j.get('cwd') or os.getcwd())
    real = {p: osp.join(cwd, p) for p in dict.fromkeys(re.findall(r'(?m)^((?:[A-Za-z]:)?[^:\n]+):\d+:', text))}
    real = {p: f for p, f in real.items() if osp.isfile(f)}
    if not real:
        return None
    line = re.compile(f"({'|'.join(re.escape(p) for p in sorted(real, key=len, reverse=True))})[:-](\\d+)([:-])")
    root = re.match(r'(.*[\\/])?', osp.commonprefix(list(real))).group(0) if len(real) > 1 else ''
    out, cur, fn, left, defs = [f'under {root}'] if root else [], None, None, 1_000_000, {}   # left: bytes of source still parsed for ranges, ~0.5 s in all
    for ln in text.split('\n'):
        m = line.match(ln)
        if m and m.group(3) == '-' and any(osp.isfile(osp.join(cwd, ln[:x.start()])) for x in re.finditer(r'-(?=\d+-)', ln) if x.start() > m.end(1)):
            m = None   # a longer file name fits too: the line stays whole
        if not m:   # `--` between two hits, or an unknown form: as it came
            out.append(ln)
            cur = cur if ln == '--' else None
            continue
        p, n = m.group(1), int(m.group(2))
        if p != cur:
            cur, fn = p, None
            name = p[len(root):]
            out.append(('./' if re.match(r'\d+[:-]', name) else '') + name)   # 001-init.sql reads as a context line
            if p not in defs:
                size = osp.getsize(real[p]) if p.endswith('.py') else left + 1
                defs[p] = spans(real[p]) if size <= left else []
                left -= size if size <= left else 0
        hit = next((d for d in reversed(defs[p]) if d[0] <= n <= d[1]), None)
        if hit and hit != fn:
            out.append(f'@{hit[2]} {hit[0]}..{hit[1]}')
        fn = hit
        out.append(ln[m.end(1) + 1:])
    new = '\n'.join(out)
    return dict(r, content=new) if len(new) < len(text) else None


# ---- spill: a web page or a row result over the big-result line, saved whole, the agent gets a part and the path
SPILL_MIN = 16000   # chars below this never load the settings
ROW_CUTS = (2000, 500, 200)   # a row result's long text cells, cut to the first of these that fits


def _keep(text, ext):
    """The whole result in <logs>/spill/, files over 2 days old dropped with each new one; its path."""
    import hashlib
    sys.path[1:1] = [osp.dirname(HERE)]
    from _kit import paths
    f = osp.join(paths.runtime_dir(KIT), paths.MAP['runtime']['logs'], 'spill', f"{hashlib.sha1(text.encode('utf-8', 'replace')).hexdigest()[:12]}.{ext}")
    os.makedirs(osp.dirname(f), exist_ok=True)
    for e in os.scandir(osp.dirname(f)):
        if time.time() - e.stat().st_mtime > 172800:   # param-ok: two days
            os.unlink(e.path)
    with open(f, 'w', encoding='utf-8', errors='replace', newline='\n') as h:
        h.write(text)
    return f.replace('\\', '/')


def _cut_rows(text, cap):
    """A {columns, rows} answer with its long text cells cut, then its last rows out (told). None: not that shape."""
    try:
        d = json.loads(text)
        rows = d['rows'] if isinstance(d.get('columns'), list) else None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(rows, list):
        return None
    dump = lambda o: json.dumps(o, ensure_ascii=False, separators=(',', ':'))
    whole = f'whole result: {_keep(text, "json")} (one line: kitbag.py shape <file> --get rows.<n>.<column>)'
    cut = rows
    for n in ROW_CUTS:
        cell = lambda v: f'{v[:n - n // 4]}...[{len(v) - n} chars cut]...{v[-(n // 4):]}' if isinstance(v, str) and len(v) > n else v
        cut = [{k: cell(v) for k, v in r.items()} if isinstance(r, dict) else [cell(v) for v in r] if isinstance(r, list) else r for r in rows]
        new = dict(d, rows=cut, cut=f'{"long cells cut" if cut != rows else "spaces dropped"}, all {len(rows)} rows kept; {whole}')
        if len(dump(new)) <= cap:
            return dump(new)
    fit, room = 0, cap - 400 - len(dump(dict(d, rows=[])))   # param-ok: 400 for the cut line
    while fit < len(cut) and (room := room - len(dump(cut[fit])) - 1) > 0:
        fit += 1
    if not fit:
        return None
    return dump(dict(d, rows=cut[:fit], cut=f'CUT: rows 1-{fit} of {len(rows)} shown, long cells cut; {whole}: count, filter or page with SQL (COUNT, GROUP BY, LIMIT)'))


def spill_out(j):
    """The replacement tool_response of a WebFetch page or an MCP row result over usage.context.bigResultTokens (usage -Context 12-26:
    17 pages and 3 query results of 11-12k tokens), or None."""
    tn, r = str(j.get('tool_name') or ''), j.get('tool_response')
    block = r[0] if isinstance(r, list) and len(r) == 1 and isinstance(r[0], dict) else None
    web = tn == 'WebFetch' and isinstance(r, dict)
    text = r.get('result') if web else (r if isinstance(r, str) else block.get('text') if block else None) if tn.startswith('mcp__') else None
    if not isinstance(text, str) or len(text) < SPILL_MIN:
        return None
    sys.path[1:1] = [osp.join(osp.dirname(HERE), 'crafty'), osp.dirname(HERE)]
    from kit_config import kit_param
    cap = int(kit_param(KIT, 'usage.context.bigResultTokens') or 0) * 4
    if cap <= 0 or len(text) <= cap:
        return None
    if not web:
        new = _cut_rows(text, cap)
        return None if new is None else new if isinstance(r, str) else [dict(block, text=new)]
    keep, heads = cap // 4, [f'{i}: {ln[:100]}' for i, ln in enumerate(text.split('\n'), 1) if ln.startswith('#')]
    new = (f'{text[:keep]}\n\n[kit: page cut at {keep} of {len(text)} chars; whole page: {_keep(text, "md")} (Grep a word in it, or Read a range).'
           + (' Its headings (line: text):\n' + '\n'.join(heads[:80]) if heads else '') + ']')
    return dict(r, result=new)


# ---- main: the grouped Grep, inbox lines, the KIT STOP line, then the context check
def _cfg_at(o, path):
    for k in path.split('.'):
        o = o.get(k) if isinstance(o, dict) else None
    return o


def check(j, out):
    """Evaluate prompt-cache age and context-budget thresholds from transcript/checkpoint into out hook lines."""
    tf = transcript_of(j)
    if not tf or not osp.exists(tf):
        return
    sys.path[1:1] = [osp.dirname(HERE), osp.join(osp.dirname(HERE), 'crafty')]   # skills/ (_kit), skills/crafty (kit_config)
    from _kit import paths
    ex = _json(osp.join(KIT, 'kitlib', 'crafty', 'kit.example.json')) or {}
    pm, rt, row = paths.MAP, paths.runtime_dir(KIT), None
    try:
        board = osp.join(rt, pm['runtime']['board'])
        row = row_of(tf, board)
        if row:
            out += inbox_lines(row, board)
            save_wip(row, str(j.get('tool_name') or ''), osp.join(rt, pm['runtime']['cache'], 'wip'))
            pl = stop_line(row)
            if pl:
                out.append(pl)
        elif gone := replaced_line():
            out.append(gone)
    except Exception:
        pass
    try:   # notes a task word calls for (_kit.notes.inject_cue): this agent's prompt once, then each call's input and a brief's or the tracker's text
        from _kit import notes
        who = f"{j['session_id']}-{j.get('agent_id') or 'main'}"
        text = json.dumps(j.get('tool_input'), ensure_ascii=False)
        if is_task(text[:CUE_CHARS], tf):   # code and logs name every task word: only a brief or the tracker says what the task is
            text += json.dumps(j.get('tool_response'), ensure_ascii=False)
        text = text[:CUE_CHARS]
        if j.get('agent_id') and notes.task_due(who, KIT):
            text += ''.join(_prompt(tf))
        text += '\n'.join([*out, str(j.get('cwd') or '')])   # a pushed board message or the folder can name the task
        out += [x for x in [notes.inject_cue(text, who, str(j.get('agent_type') or ''), KIT, task=True)[0]] if x]
    except Exception:
        pass
    try:   # notes saved after this agent started (_kit.notes.inject_live)
        from _kit.steps import step_on
        if j.get('session_id') and step_on('steps.notes.liveInject'):
            from _kit import notes
            out += [x for x in [notes.inject_live(f"{j['session_id']}-{j.get('agent_id') or 'main'}", str(j.get('agent_type') or ''), KIT)] if x]
    except Exception:
        pass
    try:   # the first call after a compaction: the ids its summary lacks (lib/compact.py); one hook's text is capped, so a full one leaves them to the next call
        if osp.exists(osp.join(rt, pm['runtime']['compactions'], stem(tf) + '.due')) and sum(map(len, out)) < 3500:
            from bossy.lib import compact
            out += [x for x in [compact.dropped(j, tf, row)] if x]
    except Exception as err:
        from _kit.practice_ledger import fault
        fault(err)
    ctx = context_of(tf)
    if not ctx:
        return
    from kit_config import kit_config, kit_param   # only once a check may be due
    win = float(_cfg_at(kit_config(KIT), 'budget.window') or _cfg_at(ex, 'budget.window') or 0)
    win = min(win, float(os.environ.get('KIT_LOCAL_CTX') or win))   # a local model: its served context
    out += [x for x in [ask_line(tf, ctx, int(kit_param(KIT, 'budget.reviewAt') * win + 0.5), kit_param(KIT, 'budget.reviewEvery'),
                                 osp.join(rt, pm['runtime']['cache'], 'ctx-checks'))] if x]


def ask_line(tf, ctx, first, every, cache):
    """The CONTEXT-CHECK line at first tokens (a role with its own compaction point: at COMPACT_ASK of it, if sooner), then every `every`: one per threshold and transcript (a lock: parallel calls ask
    once); None when not due. Also bossy.py board beat's (usage_context.ctx_check_line: tools without this hook)."""
    if first <= 0 or every <= 0:
        return None
    end = compact_at(tf)
    first = min(first, int(end * COMPACT_ASK)) if end else first
    key = re.sub(r'(?i)\.jsonl?$', '', osp.basename(tf))
    cf = osp.join(cache, re.sub(r'[^\w.-]', '_', key) + '.json')
    small = ctx < first / 2 and osp.exists(cf)   # asked before and small now: compacted, so the next cycle asks again
    if ctx < first and not small:
        return None
    th = first + every * ((ctx - first) // every)
    os.makedirs(cache, exist_ok=True)
    lock = cf + '.lock'
    if not _take_lock(lock):   # parallel tool calls: one hook asks
        return None
    ask = False
    try:
        rec = _json(cf) or {}
        ask = not small and (bool(rec.pop('again', None)) or float(rec.get('asked') or 0) < th)
        if ask:
            rec.update(transcript=tf, asked=th, askedAt=time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime()))
        if ask or small and rec.get('asked') and not rec.get('again'):
            if small:
                rec['again'] = True
            with open(cf, 'w', encoding='utf-8') as h:
                h.write(json.dumps(rec, separators=(',', ':'), ensure_ascii=False))
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass
    if not ask:
        return None
    orch = osp.join(HERE, 'bossy.py').replace('\\', '/')
    k = lambda n: f'{int(n / 1000 + 0.5)}k'
    return (f"CONTEXT-CHECK: context {k(ctx)} ({f'compacted at about {k(end)}, no check before' if end and ctx < end <= th + every else f'next check at {k(th + every)}'}): continue if the rest of this phase fits (ranged reads, "
            f"no new phase), else hand off at its end (crafty.py checkpoint -Brief, board leave -Handoff, a fresh agent); "
            f"record it: python -X utf8 '{orch}' board check -Decision continue|handoff -Reason '<why>' -Ctx {key}")


def main():
    """Hook entrypoint inspecting context/cache thresholds and delivering pending board inbox lines."""
    out, ans, j = [], {}, {}
    try:
        j = json.loads(sys.stdin.buffer.read().decode('utf-8'))
        check(j, out)
    except Exception:
        pass
    if out:
        ans['additionalContext'] = '\n'.join(out)
    try:
        decide_seen(j)
    except Exception:
        pass
    try:
        new = grep_out(j) or spill_out(j)
        if new:
            ans['updatedToolOutput'] = new
    except Exception:
        pass
    if ans:
        sys.stdout.buffer.write(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', **ans}}, ensure_ascii=False, separators=(',', ':')).encode('utf-8', 'replace'))
    return 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['--snapshot'] and len(sys.argv) == 4:
        sys.path.insert(1, osp.dirname(HERE))
        from _kit import wip
        wip.snapshot(sys.argv[2], sys.argv[3])
        sys.exit(0)
    sys.exit(main())
