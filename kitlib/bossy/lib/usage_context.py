"""Usage context: what fills each agent's context per model call (tokens = UTF-8 bytes / 4), the bossy.py usage -Context verb, context
flags (a WATCH per live agent, an ACT when a signal repeats) and waste (fixed · open · fixable · ignored) (moved from usage.py; usage
re-exports the names). Hook: supervise_flags_context.
Usage: bossy.py usage -Context [-Agent|-Run|-Type] [-Since 7d] [-Json] [-Refresh]
Exit codes: 0 ok · 1 no usage pass / no agent matches · 2 usage.
Sections: L21-651 context · L654-891 context flags · L894-1034 waste
"""
import contextlib, datetime, glob, hashlib, html, json, re
import os.path as osp

from _kit import cli, clock, jsonio, leases, log, params, paths
from _kit.clock import stored as _stamp
from bossy.lib import util
from bossy.lib.util import fparam, param, parse_at, read_json_files
from bossy.lib.budget import budget, instr_cap
from bossy.lib.usage import (
    _day, _f, _fz, _git, _i, _keep_cut, _l, _live_since, _mtime, _num, _read_chunk, compact_num, get_usage, read_usage_result,
)


# ---- context: what fills each agent's context per model call (tokens = UTF-8 bytes / 4)
CTX_CATS = [('ki', 'kit instructions'), ('ti', 'task input'), ('cd', 'code reads'), ('kd', 'kit data'), ('bt', 'build + test output'), ('ot', 'other tool output'), ('wd', 'web + docs'), ('mo', 'model output')]
_CTX_P = {}
_CTX_DEF = {'imageTokens': 1600, 'compactMinTokens': 50000, 'compactDrop': 0.5, 'bigResultTokens': 8000, 'logTokens': 4000}


def context_param(key):
    """Read a `usage.context.<key>` setting once per process."""
    if key not in _CTX_P:
        _CTX_P[key] = fparam(f'usage.context.{key}', _CTX_DEF.get(key, 0))
    return _CTX_P[key]


def new_context_rec():
    return {'v': 3, 'off': 0, 'n': 0, 's0': 0, 'pk': 0, 'sum': 0, 'last': 0, 'cmp': 0, 'ho': 0, 'cut': 0, 'kpk': 0, 'lastId': '', 'lastOut': 0, 'add': [0] * 8, 'car': [0] * 8,
            'live': [0.0] * 8, 'pend': {}, 'q': [], 'rd': {}, 'rmax': [0, ''], 'w': [0] * 6, 'top': [], 'days': {}}


def context_cat(name, key):
    """Categorize a context item index (0 kit instructions · 1 task input · 2 code reads · 3 kit data · 4 build + test · 5 other tool · 6 web + docs)."""
    if re.match(r'^(Skill|skill)$', name):
        return 0
    if re.search(r'(?i)^(WebFetch|WebSearch)$|^mcp__.*(doc|drive|gws|google)', name):
        return 6
    if re.match(r'(?i)^(Read|NotebookRead|Grep|Glob|LSP)$', name):
        return context_path_cat(key, 2)
    if re.match(r'(?i)^(Bash|PowerShell)$', name):
        return context_cmd_cat(key)
    return 5


def context_path_cat(p, else_):
    """Classify a file path into its context category based on kit, runtime, brief, and repo structure."""
    p = str(p or '').replace('\\', '/')
    task = bool(re.search(r'(?i)resume-[\w.-]+\.md$|/briefs?/|/contracts?[\w-]*\.(md|json)$|/lead-notes[\w.-]*\.md$|/guides/[^/]+\.md$|/mandate[\w.-]*\.(md|json)$', p))
    if re.search(r'(?i)[/-]\.claude(/|$)', p):
        if task:
            return 1
        if re.search(r'(?i)/\.(runtime|state)/|\.(jsonl?|log)$', p):
            return 3
        if re.search(r'(?i)\.md$', p):
            return 0
    elif task:
        return 1
    return else_


_TOOL_RX = (r'^(?:(?:pwsh|powershell)\S*(?:\s+-\w+)*\s+-c\w*\s+["\']?(?:&\s+)?|timeout\s+\S+\s+|cmd(?:\.exe)?\s+//?c\s+["\']?|(?:ba|z)?sh\s+-l?c\s+["\']?|env\s+(?:\w+=\S*\s+)*|sudo\s+|xvfb-run\s+(?:-\S+\s+)*|time\s+)*'   # ref-ok: product build wrappers in any shell
            r'(?:(?:npx(?:\s+-\S+)*|yarn(?:\s+workspace\s+\S+)?|pnpm(?:\s+exec)?|npm\s+exec|py(?:thon\S*)?(?:\s+-X\s+\S+)?\s+-m|node)\s+)?["\']?(?:\S*[\\/])?(?:mvnw?|mvnd|gradlew?|cypress|pytest|jest|vitest|tsc|py_compile)(?:\.cmd|\.bat|\.js)?["\']?(?:\s|$)')
_BOUNDED = re.compile(r'(?i)\|\s*(tail|head|wc)\b|\|\s*Select-Object\b[^|]*-(First|Last)\b|\|\s*(grep|findstr|Select-String)\s+(?!-v\b)|(?:(?<![\d&>])|(?<=\s1)|(?<=&))>>?\s*(?!&)\S|\bpy_compile\b|\bnode\s+--check\b')   # a build part that cannot paste its full log
_FILED = re.compile(r'(?:^|[^\d&>])&?>>?\s*([^\s&|;>]+)')   # the file a build part writes its output to


def context_cmd_cat(c):
    """Classify a shell command into its context category (matching executed build tools, never operands)."""
    c = str(c or '')
    c1 = re.sub(r'(?i)^\s*cd\s+\S+\s*(&&|;)\s*', '', c)
    c1 = re.sub(r'^\s*(export\s+)?((\w+=\S*)\s+)+', '', c1)
    c1 = re.sub(r'(?i)^\s*(ba|z)?sh\s+-\w*c\s+', '', c1)
    c1 = re.sub(r'^["\']', '', c1)
    if re.match(r'(?i)^(cat|head|tail|sed\s+-n|grep|rg|wc|nl|less|Get-Content|Select-String|git\s+(grep|show|blame))\b', c1) and not re.search(r'&&|;|\|\|', c1):
        return context_path_cat(c1, 2)
    if re.match(r'(?i)^(git|glab|gh)\s', c1) and not re.search(r'&&|;|\|', c1):
        return 5
    segs = []
    for s in re.split(r'&&|\|\||;|\r?\n', c):
        s = re.sub(r'^\s*["\'(]*\s*', '', s)
        s = re.sub(r'(?i)^(?:(?:do|then|else|if|while|until|!)\s+)+', '', s)
        s = re.sub(r'(?i)^(?:(?:\w+=(?:"[^"]*"|\'[^\']*\'|\S*)|export\s+\S+)\s+)+', '', s)
        if _BOUNDED.search(s):
            f = _FILED.search(s)
            if f and f.group(1) != '/dev/null' and re.search(rf'(?i)\b(cat|type|Get-Content|awk\s+1)\s+\S*{re.escape(f.group(1))}(?![^;&|]*\|\s*(head|tail))', c):
                return 4   # the filed log is printed whole later in the call
            continue   # its output is cut or filed: a big result came from another part of the call (supervise 2026-12-09: 5 of 5 were)
        if not re.search(r'(?i)^(cd|cat|head|tail|sed|awk|grep|rg|wc|nl|less|ls|echo|printf|find|git|glab|gh|Get-Content|Select-String)\b|^$|^\w+=\S*\s*$', s):
            segs.append(s)
    run = ' ; '.join(segs)
    if re.search(r'(?i)crafty\.py\S*\s+check\b|(?<!\.)\bpy(thon[\d.]*)?(\.exe)?["\']?(\s+-[\w.]+(\s+\w+)?)*\s+("[^"]*|\'[^\']*|\S*)kit_tests\.py|\b(yarn|npm|pnpm)\s+(run\s+)?(test|build|lint|e2e)|\bdotnet\s+(test|build)|\bng\s+(build|test|lint)\b|kitbag\.py\S*\s+(lint|ui-check|port)\b', run) or any(re.search('(?i)' + _TOOL_RX, s) for s in segs):
        return 4
    inst = r'(?i)note\s+inject|\b(SKILL|kit-admin|templates|AGENTS|CLAUDE)\.md'
    if re.search(inst, c):   # a chained call: its other steps decide (CTX-2: board join after note inject counted as instructions)
        rest = [s for s in re.split(r'&&|\|\||;|\r?\n', c) if not re.search(inst, s) and re.search(r'(bossy|crafty|kitbag|envy|devtools)\.py\S*\s+\w', s)]   # another kit verb only (revy: a quoted ; split python -c)
        return context_cmd_cat(' ; '.join(rest)) if rest else 0
    if re.search(r'(?i)resume-[\w.-]+\.md|[\\/]briefs?[\\/]|contracts?[\w-]*\.(md|json)|lead-notes', c):
        return 1
    if re.search(r'(?i)\bgws\b|devtools\.py\S*\s+doc\b', c):
        return 6
    if re.search(r'(?i)bossy\.py\S*\s+(board|supervise|audit|status|track|decide|launch|report|learn|health|budget|usage|param|shells|storage|recover)\b|crafty\.py\S*\s+(checkpoint|dir|gate)\b|kitbag\.py\S*\s+(audit|budget|state|cost|sections)\b|[\\/]\.(state|runtime)[\\/]', c):
        return 3
    if re.match(r'(?i)^\s*(cd\s+\S+\s*(&&|;)\s*)?(cat|head|tail|sed\s+-n|grep|rg|wc|nl|Get-Content|Select-String|git\s+(grep|show|blame))\b', c):
        return 2
    return 5


def context_tok(c):
    """text bytes / 4, an image usage.context.imageTokens."""
    if c is None:
        return 0.0
    if isinstance(c, str):
        return len(c.encode('utf-8')) / 4.0
    if isinstance(c, dict):
        if str(c.get('type')) == 'image':
            return context_param('imageTokens')
        return context_tok(c['text'] if c.get('text') is not None else c['content'] if c.get('content') is not None else c['output'] if c.get('output') is not None else '')
    if isinstance(c, list):
        return sum(context_tok(x) for x in c)
    return context_tok(str(c))


def _cx_day(cx, day):
    if day and cx['days'].get(day) is None:
        cx['days'][day] = [0] * 18
    return cx['days'].get(day) if day else None


def add_context_tok(cx, cat, tok, day):
    """Add token counts for a context category into overall, live, and daily buckets."""
    if tok <= 0 or cat < 0:
        return
    cx['live'][cat] = _f(cx['live'][cat]) + tok
    cx['add'][cat] = _i(cx['add'][cat]) + int(tok)
    dv = _cx_day(cx, day)
    if dv is not None:
        dv[cat] = _i(dv[cat]) + int(tok)


def add_context_call(cx, ctx, day):
    """Accumulate one assistant call's context size, compaction drops, and scaled mix."""
    if ctx <= 0:
        return
    lv = cx['live']
    rest = sum(_f(lv[i]) for i in range(1, 8))
    pre0 = -1
    if not _i(cx['n']):
        pre0 = _i(cx['add'][0])
        lv[0] = max(0.0, ctx - rest)
        cx['add'][0] = int(lv[0])
        cx['s0'] = int(ctx)
    elif not _i(cx['cut']) and _f(cx['last']) > context_param('compactMinTokens') and ctx < context_param('compactDrop') * _f(cx['last']):
        cx['cmp'] = _i(cx['cmp']) + 1
        lv[0] = min(_f(lv[0]), _f(cx['s0']))
    lv[0] = min(_f(lv[0]), ctx)
    rest = sum(_f(lv[i]) for i in range(1, 8))
    if rest > 0:
        f = (ctx - _f(lv[0])) / rest
        for i in range(1, 8):
            lv[i] = _f(lv[i]) * f
    else:
        lv[0] = ctx
    dv = _cx_day(cx, day)
    if pre0 >= 0 and dv is not None:
        dv[0] = _i(dv[0]) + _i(cx['add'][0]) - pre0
    for i in range(8):
        cx['car'][i] = _i(cx['car'][i]) + int(_f(lv[i]))
        if dv is not None:
            dv[8 + i] = _i(dv[8 + i]) + int(_f(lv[i]))
    if dv is not None and ctx > _f(dv[16]):
        dv[16] = int(ctx)
    if dv is not None and len(dv) > 17:
        dv[17] = _i(dv[17]) + 1
    if _f(lv[0]) > _f(cx['kpk']):
        cx['kpk'] = int(lv[0])
    cx['n'] = _i(cx['n']) + 1
    cx['sum'] = _i(cx['sum']) + int(ctx)
    cx['last'] = int(ctx)
    cx['cut'] = 0
    if ctx > _f(cx['pk']):
        cx['pk'] = int(ctx)


def reset_context_live(cx):
    """Reset live context breakdown upon a compaction marker while preserving initial load."""
    if not _i(cx['n']) or _i(cx['cut']):
        return
    cx['cmp'] = _i(cx['cmp']) + 1
    cx['cut'] = 1
    for i in range(1, 8):
        cx['live'][i] = 0.0
    cx['live'][0] = min(_f(cx['live'][0]), _f(cx['s0']))


def _mask(s):
    fn = getattr(log, 'mask', None)
    try:
        return str(fn(s)) if fn else s
    except Exception:
        return s


def add_context_result(cx, pend, tok, day, sig='', err=False):
    """Record a tool result's token count and detect context waste signals (`w`, `rmax`, `top`); a re-read = the same range with the same
    result (sig), as guard_client counts it: a re-shot screen or a grown file is new content, a failed Read (err) no read (supervise 2026-12-09)."""
    p = (str(pend or '').split('|', 2) + ['', '', ''])[:3]
    cat = int(p[0]) if re.fullmatch(r'\d', p[0]) else 5
    tool, rk = p[1], p[2]
    is_read = bool(re.match(r'^(Read|NotebookRead)$', tool))
    key = re.sub(r'#L[^#]*$', '', rk) if is_read else rk
    add_context_tok(cx, cat, tok, day)
    w = cx['w']
    if key and is_read and not err:
        k = rk.lower().replace('\\', '/') + (f'|{sig}' if sig else '')
        if k in cx['rd'] or len(cx['rd']) < 1000:
            c = 1 + _i(cx['rd'].get(k))
            cx['rd'][k] = c
            if c >= 2:
                w[0] = _i(w[0]) + 1
                w[1] = _i(w[1]) + int(tok)
            if c > _i(_l(cx['rmax'])[0]):
                cx['rmax'] = [c, key.replace('\\', '/')]
    if tok > context_param('bigResultTokens'):
        w[2] = _i(w[2]) + 1
        w[3] = _i(w[3]) + int(tok)
    if cat == 4 and tok > context_param('logTokens'):
        w[4] = _i(w[4]) + 1
        w[5] = _i(w[5]) + int(tok)
    cm = re.sub(r'^((\w+=\S*)\s+)+', '', re.sub(r'\s+', ' ', key).strip())
    cm = re.sub(r'(?i)(\s-{1,2}(?:p|pw|pwd|passw\w*|password|u|user|token|secret|api-?key|auth)\s+)\S+', r'\1[redacted]', cm)
    cm = re.sub(r'(?i)(\s-u\s*[^\s:]+:)\S+', r'\1[redacted]', cm)
    lb = f"{tool} {_mask(cm) if re.match(r'^(Bash|PowerShell|run_command|shell\w*|exec_command)$', tool) else osp.basename(key.replace(chr(92), '/').rstrip('/'))}"
    if len(lb) > 160:
        sp = lb.rfind(' ', 0, 160)
        lb = lb[:sp if sp > 100 else 159] + ' …'
    cx['top'] = sorted(list(cx.get('top') or []) + [f'{int(tok)}|{cat}|{_mask(lb.strip())}'], key=lambda s: -_f(str(s).split('|')[0]))[:3]


def context_pend(name, inp):
    """Extract a tool call's pending descriptor `'cat|tool|key'` from a dict or JSON input."""
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except ValueError:
            inp = {'command': inp}
    d = {str(k).lower(): v for k, v in inp.items()} if isinstance(inp, dict) else None

    def v(k):
        x = d.get(k)
        if isinstance(x, str) and x.startswith('"'):
            with contextlib.suppress(ValueError):
                x = json.loads(x)
        if isinstance(x, list):
            x = ' '.join(str(y) for y in x)
        return ('' if x is None else str(x)).strip('"').strip()

    key = ''
    if d is not None:
        for k in ('file_path', 'path', 'notebook_path', 'command', 'url', 'skill'):
            if k in d and v(k):
                key = v(k)
                break
    rg = ','.join(v(k) for k in ('offset', 'limit', 'pages')) if d is not None and re.match(r'^(Read|NotebookRead)$', name) else ''
    return f"{context_cat(name, key)}|{name}|{re.sub(r'[\r\n|]+', ' ', key)}{f'#L{rg}' if re.search(r'[^,]', rg or '') else ''}"


def context_segments(ln, id_key):
    """Size tool results between assistant call boundaries (estimating images via usage.context.imageTokens)."""
    stop = ln.find('"toolUseResult"')
    stop = len(ln) if stop < 0 else stop
    ms = [m for m in re.finditer(rf'"{id_key}":"([^"]+)"', ln) if m.start() < stop]
    img = [m for m in re.finditer(r'"type":"base64"[^}]*?"data":"[^"]*"', ln) if m.start() < stop] if '"base64"' in ln else []
    out = []
    for i, m in enumerate(ms):
        s0 = m.start()
        e = ms[i + 1].start() if i + 1 < len(ms) else stop
        im = [x for x in img if s0 < x.start() < e]
        out.append({'id': m.group(1), 'tok': max(0.0, (e - s0 - 60 - sum(len(x.group(0)) for x in im)) / 4.0) + len(im) * context_param('imageTokens')})
    return out


def step_context_line(cx, ln):
    """one Claude Code transcript line."""
    if len(ln) < 20 or '"type":"api-request' in ln:
        return
    ti = ln.find('"timestamp":"')
    day = ''
    if ti >= 0:
        te = ln.find('"', ti + 13)
        day = _day(ln[ti + 13:te])

    def parse():
        try:
            return json.loads(ln)
        except ValueError:
            return None

    if '"compact_boundary"' in ln and '"type":"system"' in ln:
        reset_context_live(cx)
        return
    if '"type":"assistant"' in ln and '"message"' in ln:
        o = parse()
        m = (o or {}).get('message') if isinstance(o, dict) else None
        if not isinstance(m, dict) or str(o.get('type')) != 'assistant':
            return
        u, mid = m.get('usage'), str(m.get('id') or '')
        if u and mid and mid != str(cx.get('lastId') or ''):
            add_context_call(cx, _f(u.get('input_tokens')) + _f(u.get('cache_read_input_tokens')) + _f(u.get('cache_creation_input_tokens')), day)
            cx['lastId'], cx['lastOut'] = mid, 0
        if u:
            d = _i(u.get('output_tokens')) - _i(cx.get('lastOut'))
            if d > 0:
                add_context_tok(cx, 7, d, day)
                cx['lastOut'] = _i(u.get('output_tokens'))
        for b in _l(m.get('content')):
            if isinstance(b, dict) and b.get('type') == 'tool_use':
                cx['pend'][str(b.get('id'))] = context_pend(str(b.get('name') or ''), b.get('input'))
        return
    if '"type":"user"' in ln and '"tool_use_id"' in ln:
        o = parse() if any(re.search(r'\|(Notebook)?Read\|', str(cx['pend'].get(i))) for i in re.findall(r'"tool_use_id":"([^"]+)"', ln)) else None   # a Read's result only
        bl = {str(b.get('tool_use_id')): b for b in _l(((o or {}).get('message') or {}).get('content')) if isinstance(b, dict)} if isinstance(o, dict) and isinstance(o.get('message'), dict) else {}
        for sg in context_segments(ln, 'tool_use_id'):
            pd = cx['pend'].pop(sg['id'], None)
            b = bl.get(sg['id']) or {}   # the parsed block: same body = same content, whatever its neighbours or key order
            add_context_result(cx, str(pd or ''), sg['tok'], day, hashlib.sha1(json.dumps(b.get('content'), sort_keys=True).encode('utf-8', 'replace')).hexdigest()[:12] if b else '', b.get('is_error') is True)
        return
    if '"type":"user"' in ln:
        o = parse()
        if not isinstance(o, dict) or str(o.get('type')) != 'user':
            return
        c = (o.get('message') or {}).get('content') if isinstance(o.get('message'), dict) else None
        if o.get('isCompactSummary'):
            reset_context_live(cx)
            add_context_tok(cx, 7, context_tok(c), day)
            return
        tx = c if isinstance(c, str) else ' '.join(str(x.get('text')) for x in _l(c) if isinstance(x, dict) and x.get('type') == 'text')
        cat = 0 if re.match(r'^\s*Base directory for this skill', tx) else 5 if o.get('isMeta') else 1
        if cat == 1 and not _i(cx['n']) and re.search(r'resume-[\w.-]+\.md', tx):
            cx['ho'] = 1
        add_context_tok(cx, cat, context_tok(c), day)
        return
    if '"type":"attachment"' in ln and _i(cx['n']):
        o = parse()
        a = (o or {}).get('attachment') if isinstance(o, dict) else None
        if not isinstance(a, dict):
            return
        at = str(a.get('type') or '')
        if at in ('instructions', 'nested_memory'):
            fs = a.get('files') or (a['content'] if isinstance(a.get('content'), dict) else {'path': str(a.get('path') or ''), 'content': str(a.get('content') or '')})
            for nf in _l(fs):
                if isinstance(nf, dict):
                    add_context_tok(cx, context_path_cat(str(nf.get('path') or ''), 2), context_tok(str(nf.get('content') or '')), day)
            return
        if re.match(r'^(instructions|nested_memory|skill_listing|agent_listing_delta|mcp_instructions_delta|deferred_tools_\w+|hook_additional_context|total_tokens_reminder|todo_reminder)$', at):
            cat = 0
        elif at == 'queued_command':
            cat = 1
        elif at == 'edited_text_file':
            cat = context_path_cat(str(a.get('filename') or ''), 2)
        elif at == 'structured_output':
            cat = 7
        else:
            cat = -1
        if cat >= 0:
            body = a['content'] if a.get('content') is not None else a['prompt'] if a.get('prompt') is not None else a['snippet'] if a.get('snippet') is not None else 'x' * max(0, len(ln) - 300)
            add_context_tok(cx, cat, context_tok(body), day)


def update_context_file(path, rec, left):
    """Update per-call context tracking for a usage record up to the token pass offset."""
    if not rec or rec.get('off') is None:
        return rec
    if rec.get('cx') and _i(rec['cx'].get('v')) != 3 and left[0] <= 0:
        return rec
    if rec.get('cx') is None or _i(rec['cx'].get('v')) != 3 or _i(rec['cx'].get('off')) > _i(rec['off']):
        rec['cx'] = new_context_rec()
    cx = rec['cx']
    cx['live'] = [_f(x) for x in cx.get('live') or [0.0] * 8]
    n = int(min(_i(rec['off']) - _i(cx['off']), max(0, left[0]), 256 * 2 ** 20))
    if n <= 0:
        return rec
    b = _read_chunk(path, _i(cx['off']), n)
    end = b.rfind(b'\n')
    if not b or end < 0:
        return rec
    left[0] -= end + 1
    cx['off'] = _i(cx['off']) + end + 1
    for ln in b[:end].decode('utf-8', 'replace').split('\n'):
        step_context_line(cx, ln.rstrip('\r'))
    if cx['days']:
        cut = _keep_cut()
        for dk in [k for k in cx['days'] if str(k) < cut]:
            del cx['days'][dk]
    return rec


def instr_live(file, cache=''):
    """Return kit-instruction tokens currently held in an agent's live context."""
    if not file or not osp.exists(file):
        return 0
    rec = jsonio.read_json(cache) if cache and osp.exists(cache) else None
    if not isinstance(rec, dict) or str(rec.get('file')) != file or _i((rec.get('cx') or {}).get('v')) != 3:   # v3: re-read keys carry the result's hash (path|sig)
        rec = {'file': file, 'cx': new_context_rec()}
    rec['off'] = osp.getsize(file)
    left = [rec['off']]
    update_context_file(file, rec, left)
    if cache:
        with contextlib.suppress(Exception):
            jsonio.write_atomic(cache, jsonio.compact(rec))
    return int(max(0.0, _f(rec['cx']['live'][0]) - _f(rec['cx']['s0'])) + instr_cap(0)['start'])


def ctx_check_file(key):
    return osp.join(paths.kit_path('cache', create=True), 'ctx-checks', re.sub(r'[^\w.-]', '_', key) + '.json')


def ctx_check_line(transcript, ctx, design):
    """The CONTEXT-CHECK line at budget.reviewAt * design, then every budget.reviewEvery tokens (ctx_hook.ask_line: one record and line)."""
    if not transcript or ctx <= 0:
        return None
    from bossy import ctx_hook
    return ctx_hook.ask_line(transcript, ctx, round(fparam('budget.reviewAt') * design), fparam('budget.reviewEvery'), osp.dirname(ctx_check_file('_')))


def set_ctx_check(key, decision, reason, board_file=''):
    """Record an agent's CONTEXT-CHECK decision onto its cache file, board entry, and calls log."""
    cf = ctx_check_file(key)
    rec = jsonio.read_json(cf)
    if not isinstance(rec, dict):
        return f"board check: no CONTEXT-CHECK asked for '{key}' (-Ctx: the key its line prints)"
    ck = {'decision': decision, 'reason': reason, 'at': _stamp(), 'ctx': _i(rec.get('asked'))}
    rec['check'] = ck
    jsonio.write_atomic(cf, jsonio.compact(rec))
    if board_file and osp.exists(board_file):
        util.update_entry(board_file, lambda x: dict(x, ctxCheck=ck))
    log.write_log('calls', 'context-check', {'key': key, 'decision': decision, 'reason': reason, 'ctx': _i(rec.get('asked'))})
    return f"context check recorded: {decision} at {round(_f(rec.get('asked')) / 1000)}k ({reason})"


def read_ctx_checks():
    """Return cached context check records keyed by lowercase transcript path."""
    m = {}
    for f in sorted(glob.glob(osp.join(glob.escape(osp.join(paths.kit_path('cache'), 'ctx-checks')), '*.json'))):
        r = jsonio.read_json(f)
        if isinstance(r, dict) and r.get('transcript'):
            m[str(r['transcript']).lower()] = r
    return m


def context_whole(cx):
    """Build a summary dict of overall totals, peaks, carried/added vectors, and top waste results for a context record."""
    return {'n': _i(cx['n']), 's0': _i(cx['s0']), 'pk': _i(cx['pk']), 'sum': _i(cx['sum']), 'last': _i(cx['last']), 'cmp': _i(cx['cmp']), 'ho': _i(cx['ho']), 'agents': 1, 'pks': _i(cx['pk']),
            'kl': int(max(0.0, _f(_l(cx.get('live'))[0] if cx.get('live') else 0) - _f(cx['s0']))), 'kpk': _i(cx.get('kpk')),
            'add': [_i(x) for x in cx['add']], 'car': [_i(x) for x in cx['car']], 'w': [_i(x) for x in cx['w']],
            'rr': [_i(_l(cx.get('rmax'))[0] if cx.get('rmax') else 0), str(_l(cx.get('rmax'))[1] if len(_l(cx.get('rmax'))) > 1 else '')], 'top': list(cx.get('top') or [])}


def context_summary(cx, day_keys=()):
    """Return context metrics for a step, scoped to `day_keys` when specified for multi-day sessions."""
    if not cx or not _i(cx.get('n')):
        return None
    o = context_whole(cx)
    dd = cx.get('days')
    if not day_keys or not isinstance(dd, dict):
        return o
    in_ = [k for k in dd if k in day_keys]
    if not in_ or len(in_) == len(dd):
        return o
    ad, ca, pk, nc, all_ = [0] * 8, [0] * 8, 0, 0, True
    for k in in_:
        dv = _l(dd[k])
        for i in range(8):
            ad[i] += _i(dv[i])
            ca[i] += _i(dv[8 + i])
        pk = max(pk, _i(dv[16]))
        if len(dv) > 17:
            nc += _i(dv[17])
        else:
            all_ = False
    sm = sum(ca)
    if not all_ or not nc:
        nc = int(max(1, round(o['n'] * sm / max(1.0, float(o['sum'])))))
    o.update({'add': ad, 'car': ca, 'sum': sm, 'pk': pk, 'pks': pk, 'n': int(nc)})
    return o


def join_context(lst):
    """summaries added up (sums, highest peak and reread, the 3 largest results; s0 averaged)."""
    ls = [x for x in lst or [] if x and _i(x.get('n'))]
    if not ls:
        return None
    s = lambda k: int(sum(_f(x.get(k)) for x in ls))
    vec = lambda k, n: [int(sum(_f(_l(x.get(k))[i] if i < len(_l(x.get(k))) else 0) for x in ls)) for i in range(n)]
    rr = sorted(ls, key=lambda x: -_i(_l(x.get('rr'))[0] if x.get('rr') else 0))[0].get('rr')
    return {'n': s('n'), 's0': int(s('s0') * 1.0 / max(1, len(ls))), 'pk': int(max(_f(x.get('pk')) for x in ls)), 'sum': s('sum'), 'last': _i(ls[-1].get('last')),
            'cmp': s('cmp'), 'ho': s('ho'), 'agents': s('agents'), 'pks': s('pks'), 'add': vec('add', 8), 'car': vec('car', 8), 'w': vec('w', 6), 'rr': list(_l(rr)),
            'top': sorted((t for x in ls for t in _l(x.get('top')) if t), key=lambda t: -_f(str(t).split('|')[0]))[:3]}


def context_waste(cx):
    """Return the top 3 context waste signals sorted worst first."""
    if not cx:
        return []
    w, rr = _l(cx.get('w')) + [0] * 6, _l(cx.get('rr')) + [0, '']
    o = []
    if _i(rr[0]) >= 2:
        o.append((_f(w[1]), f'read {osp.basename(str(rr[1]))} {rr[0]}x ({_fz(w[1])} tokens re-read)'))
    if _i(w[2]):
        o.append((_f(w[3]), f"{w[2]} result(s) over {_fz(context_param('bigResultTokens'))} tokens ({_fz(w[3])})"))
    if _i(w[4]):
        o.append((_f(w[5]), f'{w[4]} full build / test log(s) pasted ({_fz(w[5])})'))
    sh = _f(cx.get('s0')) * _f(cx.get('agents')) / _f(cx['pks']) if _f(cx.get('pks')) else 0
    if sh >= 0.3:
        o.append((_f(cx.get('s0')) * _f(cx.get('agents')), f"start load {round(100 * sh)}% of the peak (avg start {_fz(cx.get('s0'))})"))
    return [x[1] for x in sorted(o, key=lambda x: -x[0])[:3]]


def context_tip(cx, head=''):
    """Format a tooltip detailing context sizes, per-category carried/added breakdown, waste, and largest results."""
    if not cx:
        return f"{f'{head}{chr(10)}' if head else ''}context not recorded"
    car, add = _l(cx.get('car')), _l(cx.get('add'))
    ct = max(1.0, sum(_f(x) for x in car))
    ls = [head] if head else []
    ag = _i(cx.get('agents'))
    ls.append(f"context peak {_fz(cx.get('pk'))} · start {_fz(cx.get('s0'))}{' (avg)' if ag > 1 else ''} · avg {_fz(_f(cx.get('sum')) / max(1, _i(cx.get('n'))))} · {cx.get('n')} call(s)"
              + (f' · {ag} agents' if ag > 1 else '') + (f" · {cx['cmp']} compaction(s)" if _i(cx.get('cmp')) else '') + (f" · {cx['ho']} resumed from a handoff" if _i(cx.get('ho')) else ''))
    ls.append('carried (re-sent each call) · added:')
    for i in range(8):
        if _f(car[i]) > 0 or _f(add[i]) > 0:
            ls.append(f'{CTX_CATS[i][1]} {_fz(car[i])} ({round(100 * _f(car[i]) / ct)}%) · {_fz(add[i])}')
    ws = context_waste(cx)
    if ws:
        ls.append(f"waste: {' · '.join(ws)}")
    tp = [f'{p[2]} {_fz(p[0])}' for p in ((str(t).split('|', 2) + ['', ''])[:3] for t in _l(cx.get('top')) if t)]
    if tp:
        ls.append('largest results:')
        ls += tp
    return '\n'.join(ls)


def context_gradient(v):
    """Render a category vector as CSS linear-gradient stops."""
    v = _l(v)
    t = sum(_f(x) for x in v)
    if t <= 0:
        return ''
    acc, stops = 0.0, []
    for i in range(8):
        a1 = acc
        acc += 100 * max(0.0, _f(v[i] if i < len(v) else 0)) / t
        stops.append(f'var(--x-{CTX_CATS[i][0]}) {_num(round(a1, 2))}% {_num(round(acc, 2))}%')
    return f"linear-gradient(90deg,{','.join(stops)})"


def context_cell(cx, head=''):
    """Render a Runs-band context cell showing peak tokens above a slim stacked bar."""
    enc = lambda s: html.escape(str(s))
    if not cx or not _i(cx.get('n')):
        return "<span class='gc cxc z' title='context not recorded (no model call read yet)'>—</span>"
    car = _l(cx.get('car'))
    t = max(1.0, sum(_f(x) for x in car))
    bar = ''.join(f"<i class=x-{CTX_CATS[i][0]} style='flex-grow:{max(1, round(1000 * _f(car[i]) / t))}'></i>" for i in range(8) if _f(car[i]) > 0)
    return f"<span class='gc cxc' title='{enc(context_tip(cx, head))}'><b>{enc(compact_num(cx.get('pk')))}</b><span class=cxb aria-hidden=true>{bar}</span></span>"


def context_steps(u):
    """Return workflow steps, standalone agents, and coordinator sessions that carry context records."""
    u = u or {}
    ss = [s for r in u.get('runs') or [] for s in r.get('steps') or []] + list(u.get('agentSteps') or [])
    ss += [{'label': f"session {c.get('session')}", 'role': 'coordinator', 'run': '', 'model': c.get('model'), 'at': c.get('at'), 'cx': c.get('cx'), 'tf': ''} for c in u.get('coord') or []]
    return [s for s in ss if s and s.get('cx') and _i(s['cx'].get('n'))]


def _mix(c):
    car = _l(c.get('car'))
    ct = max(1.0, sum(_f(x) for x in car))
    return ', '.join(f'{CTX_CATS[i][1]} {round(100 * _f(car[i]) / ct)}%' for i in sorted(range(8), key=lambda i: -_f(car[i]))[:3])


@cli.aliases()
def usage(*, context: bool = False, agent='', run='', type_='', since='7d', json_: bool = False, refresh: bool = False):
    """Display per-agent context breakdown for the matching run, role, or agent id."""
    if not context:
        cli.stop('usage: bossy.py usage -Context [-Agent <id> | -Run <run> | -Type <role>] [-Since 24h|7d] [-Json] [-Refresh]', 2)
    if re.fullmatch(r'\d+', since):
        since = f'{since}d'
    m = re.fullmatch(r'(\d+)([mhd])', since)
    if not m:
        cli.stop(f"usage -Context: -Since '{since}': <n>m, <n>h or <n>d", 2)
    cut = clock.now() - datetime.timedelta(minutes=float(m.group(1)) * {'m': 1, 'h': 60, 'd': 1440}[m.group(2)])
    u = get_usage(seconds=fparam('usage.passSec')) if refresh else read_usage_result()
    if not u:
        print('usage -Context: no usage pass yet (bossy.py budget -Usage, or -Refresh)')
        return 1
    tx_key = lambda p: str(p).lower().replace('\\', '/')
    run_tx = {tx_key(b['transcript']) for b in read_json_files(paths.kit_path('board')) if run and str(b.get('run')) == run and b.get('transcript')}

    def keep(s):
        at = parse_at(s.get('at'))
        return ((not at or at >= cut) and (not type_ or str(s.get('role')) == type_)
                and (not run or str(s.get('run')) == run or str(s.get('wid')) == run or (s.get('tf') and tx_key(s['tf']) in run_tx))
                and (not agent or agent.lower() in str(s.get('label')).lower() or agent.lower() in osp.splitext(osp.basename(str(s.get('tf') or '')))[0].lower()))

    ss = sorted((s for s in context_steps(u) if keep(s)), key=lambda s: -_f(s['cx'].get('pk')))
    if json_:
        out = []
        for s in ss:
            c = s['cx']
            o = {'label': str(s.get('label') or ''), 'role': str(s.get('role') or ''), 'run': str(s.get('run') or ''), 'model': str(s.get('model') or ''), 'calls': _i(c.get('n')), 'start': _i(c.get('s0')),
                 'peak': _i(c.get('pk')), 'avg': int(_f(c.get('sum')) / max(1, _i(c.get('n')))), 'compactions': _i(c.get('cmp')), 'handoff': _i(c.get('ho')), 'carried': {}, 'added': {},
                 'waste': context_waste(c), 'largest': [{'tokens': _i(p[0]), 'source': CTX_CATS[_i(p[1])][1], 'what': p[2]} for p in ((str(t).split('|', 2) + ['', ''])[:3] for t in _l(c.get('top')) if t)]}
            for i in range(8):
                o['carried'][CTX_CATS[i][1]] = _i(_l(c.get('car'))[i])
                o['added'][CTX_CATS[i][1]] = _i(_l(c.get('add'))[i])
            out.append(o)
        print(jsonio.compact(out))
        return 0
    cs = cut.strftime('%m-%d %H:%M')
    if not ss:
        print(f"usage -Context: no agent with a context record{' matches' if agent or run or type_ else ''} since {cs}")
        return 1
    al = join_context([s['cx'] for s in ss])
    print(f"context since {cs}: {len(ss)} agent(s) · avg start {_fz(al['s0'])} · avg peak {_fz(_f(al['pks']) / max(1, _i(al['agents'])))} · highest {_fz(al['pk'])} · carried: {_mix(al)}")
    for w in context_waste(al):
        print(f'  waste: {w}')
    if not type_ and not agent:
        print('by type:')
        g = {}
        for s in ss:
            g.setdefault(str(s.get('role') or ''), []).append(s)
        for name, grp in sorted(g.items(), key=lambda kv: -len(kv[1])):
            jc = join_context([s['cx'] for s in grp])
            wz = (context_waste(jc) or [None])[0]
            print(f"  {name} {len(grp)}: avg start {_fz(jc['s0'])} · avg peak {_fz(_f(jc['pks']) / max(1, _i(jc['agents'])))} · {_mix(jc)}{f' · {wz}' if wz else ''}")
    print('agents (largest peak first):')
    for s in ss[:25]:
        c = s['cx']
        wl = context_waste(c)
        print(f"  {s.get('role')} {s.get('label')}{f' [{s['run']}]' if s.get('run') else ''}: start {_fz(c.get('s0'))} · peak {_fz(c.get('pk'))} · avg {_fz(_f(c.get('sum')) / max(1, _i(c.get('n'))))} · {c.get('n')} calls"
              + (f" · {c['cmp']} compaction(s)" if _i(c.get('cmp')) else '') + f' · {_mix(c)}' + (f" · waste: {'; '.join(wl)}" if wl else ''))
    if len(ss) > 25:
        print(f'  ... {len(ss) - 25} more (-Json for all)')
    return 0


# ---- context flags: a WATCH per live agent, an ACT when a signal repeats in usage.context.actRuns+ agents
def supervise_flags_context(auto_fix: bool = False, sw=None):
    """Supervise hook: emit context usage Watch/ACT flags."""
    if sw is not None and hasattr(sw, 'within') and not sw.within('context'):
        return []
    u = read_usage_result()
    if not u:
        return []
    return context_flags(context_steps(u), clock.now(), observe=auto_fix)


def _resolve_learned(p, role):
    """params.resolve p for a role: the value only when learned or pinned (never the default)."""
    try:
        rv = params.resolve(p, None, role, params.state())
    except Exception:
        return None
    rv = _l(rv)
    return _f(rv[0]) if len(rv) > 1 and not str(rv[1]).startswith('default') else None


_PLAN = {1: 'link the brief, never paste it; a resume brief holds done steps, the next step and open findings', 2: "read ranges, note a file's facts once",
         3: 'ask kit verbs for the summary, details from their file', 4: 'failures only, one rebuild per batch', 5: 'narrow the call (a filter, LIMIT, the lines you need)',
         6: 'fetch only the needed section', 7: 'result first, no recaps; hand off at the phase end'}
_FIX = {4: 'trim build / test output to the failure lines at the source (crafty.py check prints the full log path)', 2: 'read big code files in ranges, keep their facts in notes',
        3: 'kit data commands print a summary, not the whole file', 5: 'make that command print only what the agent asks (a field filter, a line cap)',
        6: 'fetch only the needed section of web pages and docs', 0: 'move detail behind a pointer', 1: 'shorter briefs and prompts', 7: 'shorter agent reports'}


CTX_FIX_GREP = r'^(fix|perf)\(([a-z-]+,)*context(,[a-z-]+)*\)'   # a multi-scope fix(context,tracker) counts too


def context_flags(steps, now, observe=False):
    """Emit WATCH flags for the top 8 live agents, ACT flags for repeated waste signals, and norm observations on ended agents."""
    fl = []
    big, rr_w, fac, n_act = fparam('usage.context.bigResultTokens'), int(fparam('usage.context.rereadWatch')), fparam('usage.context.startFactor'), int(fparam('usage.context.actRuns'))
    beat = leases.beat_minutes()
    ss = [s for s in steps if s.get('cx') and str(s.get('role')) != 'coordinator']
    tx_key = lambda p: str(p).lower().replace('\\', '/')
    rows = {tx_key(b['transcript']): b for b in read_json_files(paths.kit_path('board')) if b.get('transcript')}

    def is_live(s):
        tf = str(s.get('tf') or '')
        b = rows.get(tx_key(tf)) if tf else None
        if b and (b.get('status') in ('left', 'crashed') or util.holder_alive(b) is False):   # KA8-25: a left row or a dead holder flags nothing
            return False
        tw = _mtime(tf) if tf and osp.exists(tf) else None
        if tw and (now - tw).total_seconds() / 60 >= 2 * beat:
            return False
        if s.get('result'):
            return str(s['result']) in ('running', 'stuck')
        at = parse_at(s.get('at'))
        return bool(at) and (now - at).total_seconds() / 60 < 2 * beat

    sfac, sl_min, sl_over = fparam('usage.context.sliceFactor'), fparam('usage.context.wasteMinTokens'), []
    who = lambda s: f"{s.get('role')} {s['label'] if str(s.get('label') or '').strip() else osp.splitext(osp.basename(str(s.get('tf') or '')))[0]}".strip()
    wl, cks = [], read_ctx_checks()
    for s in (s for s in ss if is_live(s)):
        c, nm = s['cx'], who(s)
        w = _l(c.get('w')) + [0] * 6
        bo = budget(tool='local' if str(s.get('tool')) == 'local' else '', model=str(s.get('model') or ''))
        b = bo['budget']
        ck = cks.get(str(s.get('tf') or '').lower()) or {}
        dn = bool(ck.get('check')) and _f(ck['check'].get('ctx')) >= _f(ck.get('asked'))
        if dn:
            fl.append({'level': 'INFO', 'what': f"context: {nm} self-check {ck['check'].get('decision')} at {_fz(ck['check'].get('ctx'))}", 'action': str(ck['check'].get('reason') or '')})
        elif bo['design'] < b and _f(c.get('last')) > bo['design']:
            asked = f"self-check asked at {_fz(ck['asked'])}, no answer" if ck.get('asked') else 'no self-check'
            wl.append((3, f"context: {nm} past the {_fz(bo['design'])} design window", f"at {_fz(c.get('last'))} (the model holds {_fz(b)}), {asked}: board msg it to answer its CONTEXT-CHECK (continue or hand off)"))
        pw = fparam('usage.context.peakWatch')
        if not dn and b and _f(c.get('last')) > pw * b:
            wl.append((3, f'context: {nm} over {round(100 * pw)}% of its budget', f"at {_fz(c.get('last'))} of {_fz(b)}: hand it off now (crafty.py checkpoint -Brief, a fresh agent: crew skill Budget); bossy.py usage -Context -Agent <its label>"))
        ic = instr_cap(b)
        kl = _i(c.get('kl')) + ic['start']
        if kl > ic['cap']:
            fl.append({'level': 'ACT', 'what': f'context: {nm} holds kit instructions over the cap', 'action': f"{_fz(kl)} of cap {_fz(ic['cap'])}: its next board beat prints HANDOFF itself (checkpoint, fresh agent with its phase's instructions); no beat within 2 heartbeats: board msg it to hand off now"})
        elif kl > ic['watch']:
            wl.append((2, f'context: {nm} kit instructions near the cap', f"{_fz(kl)} of cap {_fz(ic['cap'])}: reads whole skills or references; tell it to read only the section its step names"))
        rr = _l(c.get('rr')) + [0, '']
        if _i(rr[0]) >= rr_w and _f(w[1]) >= big:
            wl.append((2, f'context: {nm} re-reads {osp.basename(str(rr[1]))}', f'{rr[0]}x, {_fz(w[1])} tokens re-read: tell it to note what it needs from that file once, or read a range (offset / limit)'))
        t0 = (str((_l(c.get('top')) or [''])[0]).split('|', 2) + ['', '', ''])[:3]
        if _f(t0[0]) > big:
            wl.append((1, f'context: {nm} took an oversized result ({t0[2]})', f'{_fz(t0[0])} tokens in one result: narrow that call (a range, a filter, the failure lines only)'))
        if _i(w[4]):
            wl.append((1, f'context: {nm} pasted full build / test logs', f'{w[4]} log(s), {_fz(w[5])} tokens: read only the failing tests and errors (crafty.py check prints them; the full log stays in its file)'))
        nr = _resolve_learned('usage.context.startNorm', str(s.get('role') or ''))
        if nr and _f(c.get('s0')) > fac * nr:
            wl.append((0, f'context: {nm} start load over its type\'s norm', f"started at {_fz(c.get('s0'))} vs the {s.get('role')} norm {_fz(nr)}: bossy.py usage -Context -Type {s.get('role')}, see what its start loads"))
        sl_w = []
        for si in range(1, 8):
            sn = _resolve_learned(f'usage.context.slice.{CTX_CATS[si][0]}', str(s.get('role') or ''))
            sa = _f(_l(c.get('add'))[si])
            if sn and sa > sfac * sn and sa - sn > sl_min:
                sl_w.append((sa / sn, si, sa, sn))
        sl_w.sort(key=lambda x: -x[0])
        for x in sl_w:
            sl_over.append((s, x[1]))
        if sl_w:
            x = sl_w[0]
            wl.append((0.5, f'context: {nm} {CTX_CATS[x[1]][1]} over its plan', f"{_fz(x[2])} added vs the {s.get('role')} p90 {_fz(x[3])}: {_PLAN[x[1]]}"))
    for x in sorted(wl, key=lambda x: -x[0])[:8]:
        fl.append({'level': 'WATCH', 'what': x[1], 'action': x[2]})
    wfx = waste_fixes()
    c_sha = _git('log', '-1', '-E', f'--grep={CTX_FIX_GREP}', '--format=%H').strip()
    c_at = parse_at(_live_since(c_sha)) if c_sha else None   # cached categories keep pre-fix labels until the clone ran the fix (T1.md: 12-10)

    def post(s, k):
        fs = [t for t in (c_at, (wfx.get(f"waste:{s.get('role')}:{k}") or {}).get('at')) if t]
        fa = sorted(fs)[-1] if fs else None
        if not fa:
            return True
        sa = parse_at(s.get('t0') or s.get('at'))
        return bool(sa) and sa > fa

    og = {}
    for s, si in sl_over:
        if post(s, f'slice{si}'):
            og.setdefault(f"{s.get('role')}|{si}", []).append(s)
    for name, g in sorted(og.items()):
        if len(g) >= n_act:
            r, si = name.split('|')
            fl.append({'level': 'ACT', 'what': f'context: {len(g)} live {r} agents over their {CTX_CATS[int(si)][1]} plan', 'action': f'Spawn kitty (kind fix): make it the default for {r}: {_PLAN[int(si)]} (bossy.py usage -Context -Type {r})'})
    grp_by = {}
    for s in (s for s in ss if post(s, 'bigresult')):
        for tp in (t for t in _l(s['cx'].get('top')) if t):
            p = (str(tp).split('|', 2) + ['', '', ''])[:3]
            if _f(p[0]) <= big:
                continue
            hd = ' '.join(re.sub(r'^(\S+)\s+(?:cd\s+\S+\s*(?:&&|;)\s*)?(?:export\s+)?(?:\w+=\S*\s+)*(?:cd\s+\S+\s*(?:&&|;)\s*)?', r'\1 ', p[2]).split()[:2])   # export A=x; git ..: the tool is git
            if hd.split()[-1].lower().startswith(('python', 'node')) and (sc := re.search(r'([\w.-]+\.(?:py|js|mjs))\b', p[2])):
                hd = f'{hd.split()[0]} {sc.group(1)}'   # the script, not 'python': an agent's own res.py read as a kit command (12-21)
            grp_by.setdefault(f'{p[1]}|{hd}', {})[who(s)] = str(s.get('role') or '')
    cg = {}
    for gk in (k for k in grp_by if len(grp_by[k]) >= n_act):
        cg.setdefault(int(gk.split('|', 1)[0]), []).append(gk)
    for cat in sorted(cg, key=str):
        hs = sorted(cg[cat], key=lambda k: (-len(grp_by[k]), k))
        who2 = {}
        for gk in hs:
            who2.update(grp_by[gk])
        top = ', '.join(f"{k.split('|', 1)[1]} {len(grp_by[k])}" for k in hs[:5]) + (f', +{len(hs) - 5} more' if len(hs) > 5 else '')
        fl.append({'level': 'ACT', 'what': f'context: {CTX_CATS[cat][1]} results over {int(big)} tokens in {len(who2)} agents',
                   'action': f"Spawn kitty (kind fix): {_FIX[cat]} (top: {top}; roles {', '.join(sorted(set(who2.values())))}; bossy.py usage -Context)"})
    lg = [s for s in ss if _i(_l(s['cx'].get('w'))[4]) and post(s, 'buildlog')]
    if len(lg) >= n_act:
        fl.append({'level': 'ACT', 'what': f'context: full build / test logs pasted by {len(lg)} agents', 'action': f"Spawn kitty (kind fix): {_FIX[4]} (roles {', '.join(sorted({str(s.get('role')) for s in lg}))})"})
    rr = [s for s in ss if _i(_l(s['cx'].get('rr'))[0]) >= rr_w and _f(_l(s['cx'].get('w'))[1]) >= big and post(s, 'reread')]
    if len(rr) >= n_act:
        fl.append({'level': 'ACT', 'what': f'context: {len(rr)} agents re-read one file {rr_w}+ times', 'action': f"Spawn kitty (kind fix): why guard_client read_rule / image_rule let these unchanged re-reads through (files: bossy.py usage -Context; roles {', '.join(sorted({str(s.get('role')) for s in rr}))})"})
    gr = {}
    for s in (s for s in ss if not is_live(s) and post(s, 'startload')):
        gr.setdefault(str(s.get('role') or ''), []).append(s)
    for name, g in gr.items():
        nr = _resolve_learned('usage.context.startNorm', name)
        if not nr:
            continue
        hi = [s for s in g if _f(s['cx'].get('s0')) > fac * nr]
        if len(hi) >= n_act:
            fl.append({'level': 'ACT', 'what': f'context: {name} start load over {_num(fac)} x its norm in {len(hi)} agents',
                       'action': f"Spawn kitty (kind fix): cut {name}'s start load (avg {_fz(sum(_f(s['cx'].get('s0')) for s in hi) / len(hi))} vs norm {_fz(nr)}; kitbag.py cost, its agent file and skill)"})
    if observe:
        ended = [s for s in ss if not is_live(s)]
        add_context_norm_obs(ended)
        add_waste_signals(waste_items(ss))
    return fl


def _obs(key, v, ctx=''):
    with contextlib.suppress(Exception):
        params.add_obs(key, v, ctx)


def add_context_norm_obs(ended):
    """Learn usage.context.startNorm priors from ended agent start sizes (up to 25 transcripts per sweep)."""
    sf = osp.join(paths.kit_path('cache', create=True), 'context-norm-seen.json')
    seen = jsonio.read_json(sf)
    seen = seen if isinstance(seen, dict) else {}
    cut = _stamp(clock.now() - datetime.timedelta(days=fparam('usage.keepDays')))
    new = 0
    for s in (s for s in ended if s.get('role') and _i(s['cx'].get('s0'))):
        if new >= 25:
            break
        k = str(s['tf'] if s.get('tf') else f"{s.get('run')}|{s.get('label')}")
        if k in seen:
            continue
        seen[k] = _stamp()
        new += 1
        _obs('usage.context.startNorm', _f(s['cx']['s0']), str(s['role']))
        if _i(s['cx'].get('n')) >= 3:
            for si in range(1, 8):
                _obs(f'usage.context.slice.{CTX_CATS[si][0]}', _f(_l(s['cx'].get('add'))[si]), str(s['role']))
            with contextlib.suppress(Exception):
                add_context_flag_obs(s)
    if new:
        for k in [k for k in seen if str(seen[k]) < cut]:
            del seen[k]
        with contextlib.suppress(Exception):
            jsonio.write_atomic(sf, jsonio.compact(seen))


def add_context_flag_obs(s):
    """Record observed parameter samples from ended session threshold crossings."""
    c, r = s['cx'], str(s.get('role') or '')
    _obs('usage.context.startAim', _f(c.get('s0')))
    _obs('usage.context.rereadWatch', _f(_l(c.get('rr'))[0]))
    tp = _f(str((_l(c.get('top')) or [''])[0]).split('|')[0])
    if tp:
        _obs('usage.context.bigResultTokens', tp)
    b = budget(tool='local' if str(s.get('tool')) == 'local' else '', model=str(s.get('model') or ''))['budget']
    if _f(b) and _f(c.get('pk')):
        _obs('usage.context.peakWatch', _f(c['pk']) / _f(b))
    nr = _resolve_learned('usage.context.startNorm', r)
    if nr:
        _obs('usage.context.startFactor', _f(c.get('s0')) / nr)
    sl = [_f(_l(c.get('add'))[si]) / sn for si in range(1, 8) if (sn := _resolve_learned(f'usage.context.slice.{CTX_CATS[si][0]}', r))]
    if sl:
        _obs('usage.context.sliceFactor', max(sl))


def context_role_cells(role, tk):
    """Compute role summary cells for context start, peak, ratio, and per-source share of re-sent tokens."""
    c = role.get('cx')
    if not c or not _i(c.get('n')):
        return {'v': [None] * 11, 'tx': [''] * 11, 'tips': ['context not recorded'] * 11, 'ag': 0}
    ag = max(1, _i(c.get('agents')))
    car = _l(c.get('car'))
    ct = max(1.0, sum(_f(x) for x in car))
    pa = _f(c.get('pks')) / ag
    sh = 100 * _f(c.get('s0')) / pa if pa else 0
    pc = [100 * _f(car[i]) / ct for i in range(8)]
    return {'ag': ag, 'v': [_f(c.get('s0')), pa, sh] + pc, 'tx': [tk(c.get('s0')), tk(pa), f'{round(sh)}%'] + [f'{round(x)}%' if x >= 0.5 else '' for x in pc],
            'tips': [f"avg start {tk(c.get('s0'))}: the first call's context (system prompt, tools, instructions, prompt)", f"avg peak {tk(pa)} (highest {tk(c.get('pk'))})",
                     f'the start load is {round(sh)}% of the avg peak'] + [f'{CTX_CATS[i][1]}: {tk(car[i])} re-sent, {round(pc[i])}%' for i in range(8)]}


def context_legend():
    return f"<span class=kleg>{' '.join(f'<i class={chr(39)}lgk x-{k}{chr(39)}></i>{n}' for k, n in CTX_CATS)}</span>"


# ---- waste: fixed · open · fixable · ignored (every item shown, each tagged)
WASTE_FIX = {'startload': "slim the role's start files (kitbag.py budget)", 'reread': 'a note-once / read-range lesson, or a reader agent',
             'bigresult': 'a narrower command (a filter, a range)', 'buildlog': 'the failure lines only (crafty.py check)'}
WASTE_DAYS = 7
_SHA_AT = {}


def _waste_signals():
    return [o for o in jsonio.read_jsonl(paths.kit_path('signals'), contains='waste:') if str(o.get('ref') or '').startswith('waste:')]


def waste_fixes(signals=None):
    """Collect fixed waste signal keys mapped to `{sha, at}` from signals and commit trailers."""
    signals = _waste_signals() if signals is None else signals
    fixed = {}
    for g in (g for g in signals if g and str(g.get('kind')) == 'win'):
        m = re.search(r'fixed in (\w+)', str(g.get('text') or ''))
        sha = m.group(1) if m else 'kit'
        if sha != 'kit' and sha not in _SHA_AT:
            _SHA_AT[sha] = parse_at(_git('log', '-1', '--format=%cI', sha).strip())
        ct = _SHA_AT.get(sha)
        fixed[str(g.get('ref'))] = {'sha': sha, 'at': ct or parse_at(g.get('at'))}
    for cl in _git('log', '--since=30.days', '--grep=Waste-Fix:', '--format=%h%x09%cI%x09%(trailers:key=Waste-Fix,valueonly,separator=%x2C)').splitlines():
        cp = cl.split('\t')
        if len(cp) < 3:
            continue
        for ck in (x for x in re.split(r'\s*,\s*', cp[2]) if x.startswith('waste:')):
            cat = parse_at(cp[1])
            if ck not in fixed or (cat and (not fixed[ck]['at'] or cat > fixed[ck]['at'])):
                fixed[ck] = {'sha': cp[0], 'at': cat}
    return fixed


def waste_items(steps, signals=None):
    """Rank context waste items `[{role, who, run, kind, tokens, what, key, at, tag, why, runs}]` worst first."""
    mn, n_act, aim = fparam('usage.context.wasteMinTokens'), int(fparam('usage.context.actRuns')), fparam('usage.context.startAim')
    signals = _waste_signals() if signals is None else signals
    raised, closed, fixed = {}, {}, waste_fixes(signals)
    for g in (g for g in signals if g and str(g.get('kind')) != 'win'):
        gk = str(g.get('ref'))
        if str(g.get('kind')) == 'false-positive':
            closed[gk] = str(g.get('text') or '')
        else:
            raised[gk] = str(g.get('at') or '')
    its = []
    for s in (s for s in steps if s and s.get('cx') and _i(s['cx'].get('n'))):
        c = s['cx']
        w, rr = _l(c.get('w')) + [0] * 6, _l(c.get('rr')) + [0, '']
        wh = s['label'] if str(s.get('label') or '').strip() else osp.splitext(osp.basename(str(s.get('tf') or '')))[0]
        mk = lambda k, t, what: {'role': str(s.get('role') or ''), 'who': wh, 'run': str(s['run'] if s.get('run') else wh), 'kind': k, 'tokens': int(_f(t)), 'what': what, 'key': f"waste:{s.get('role')}:{k}", 'at': str(s.get('at') or '')}
        if _i(rr[0]) >= 2:
            its.append(mk('reread', w[1], f're-read {osp.basename(str(rr[1]))} {rr[0]}x'))
        if _i(w[2]):
            its.append(mk('bigresult', w[3], f"{w[2]} result(s) over {compact_num(fparam('usage.context.bigResultTokens'))}"))
        if _i(w[4]):
            its.append(mk('buildlog', w[5], f'{w[4]} build / test log(s) pasted'))
    runs_of = {}
    for i in its:
        runs_of.setdefault(i['key'], set()).add(i['run'])
    runs_of = {k: len(v) for k, v in runs_of.items()}
    by_role = {}
    for s in (s for s in steps if s and s.get('cx') and _i(s['cx'].get('n')) and _f(s['cx'].get('s0'))):
        by_role.setdefault(str(s.get('role') or ''), []).append(s)
    for role, g in by_role.items():   # W3 start load: one item per role vs usage.context.startAim
        k = f'waste:{role}:startload'
        fx = fixed.get(k)
        post = [x for x in g if fx and fx.get('at') and parse_at(x.get('at')) and parse_at(x['at']) > fx['at']]
        use = post or g
        av = sum(_f(x['cx']['s0']) for x in use) / len(use)
        if not aim or (av <= aim and not fx):
            continue
        runs_of[k] = len({str(x['run'] if x.get('run') else x.get('label')) for x in use})
        its.append({'role': role, 'who': f'{len(use)} agent(s)', 'run': '', 'kind': 'startload', 'tokens': int(max(0, av - aim)), 'what': f'avg start {compact_num(av)} vs the {compact_num(aim)} aim',
                    'key': k, 'at': str(sorted(post, key=lambda x: str(x.get('at')))[-1].get('at')) if post and av > aim else None})
    rank = {'fixable': 0, 'open': 1, 'fixed': 2, 'ignored': 3}
    out = []
    for i in its:
        n, fx = runs_of.get(i['key'], 0), fixed.get(i['key'])
        ia = parse_at(i.get('at'))
        after = bool(fx and fx.get('at') and ia and ia > fx['at'])
        if fx and not after:
            tag, why = 'fixed', f"fixed in {fx['sha']}"
        elif after:
            tag, why = 'open', f"seen again after the fix {fx['sha']}: {WASTE_FIX[i['kind']]}"
        elif i['key'] in closed:
            tag, why = 'ignored', f"closed by /learny: {closed[i['key']]}"
        elif i['key'] in raised:
            tag, why = 'open', f"retro signal raised {raised[i['key']][:10]}, not fixed: {WASTE_FIX[i['kind']]}"
        elif i['tokens'] >= mn or n >= n_act:
            tag, why = 'fixable', f"{compact_num(i['tokens'])} tokens{f', over {compact_num(mn)}' if i['tokens'] >= mn else ''}{f', in {n} runs: a retro signal' if n >= n_act else ''} -> {WASTE_FIX[i['kind']]}"
        else:
            tag, why = 'ignored', f"{compact_num(i['tokens'])} tokens, under {compact_num(mn)}, one-off"
        out.append(dict(i, tag=tag, why=why, runs=n))
    return sorted(out, key=lambda i: (rank[i['tag']], -i['tokens']))


def add_waste_signals(items):
    """Emit a retro signal for waste patterns appearing across actRuns+ runs that are neither raised nor fixed."""
    n_act, n = int(fparam('usage.context.actRuns')), 0
    g = {}
    for i in (i for i in items if i['tag'] == 'fixable' and i['runs'] >= n_act):
        g.setdefault(i['key'], []).append(i)
    for key, gi in g.items():
        i, tk = gi[0], sum(x['tokens'] for x in gi)
        log.write_log('signals', '', {'skill': i['role'], 'kind': 'friction', 'text': f"waste: {i['role']} {i['kind']} in {i['runs']} runs, {compact_num(tk)} tokens; fix: {WASTE_FIX[i['kind']]}", 'ref': key, 'source': 'supervise'})
        n += 1
    return n


def group_waste_items(items):
    """one item per role + kind (its most urgent tag, its runs, tokens summed)."""
    rk = {'fixable': 0, 'open': 1, 'fixed': 2, 'ignored': 3}
    g = {}
    for i in (i for i in items if i):
        g.setdefault(f"{i['role']}|{i['kind']}", []).append(i)
    out = []
    for gi in g.values():
        gi = sorted(gi, key=lambda i: (rk[i['tag']], -_f(i['tokens'])))
        g0 = gi[0]
        gr = len({str(i['run'] or i['who']) for i in gi})
        out.append({'tag': g0['tag'], 'why': g0['why'], 'role': g0['role'], 'kind': g0['kind'], 'run': g0['run'], 'tokens': sum(_i(i['tokens']) for i in gi),
                    'what': f"{g0['what']} · {len(gi)} items" if len(gi) > 1 else g0['what'], 'who': f'{gr} runs' if gr > 1 else g0['who']})
    return sorted(out, key=lambda i: (rk[i['tag']], -i['tokens']))


def waste_role_cells(items):
    """Summarize waste counts, transcripts, tips, and ignored entries per agent role."""
    by, rg = {}, {}
    for i in group_waste_items(items):
        rg.setdefault(i['role'], []).append(i)
    for role, gi in rg.items():
        ln = lambda t: [f"{i['kind']}: {i['what']} · {i['who']} · {compact_num(_f(i['tokens']))}: {i['why']}" for i in gi if i['tag'] == t]
        c = [ln(t) for t in ('fixable', 'open', 'fixed')]
        by[role] = {'v': [float(len(x)) for x in c], 'tx': [str(len(x)) if x else '' for x in c], 'tips': ['\n'.join(x) if x else 'none' for x in c], 'ignored': '\n'.join(ln('ignored'))}
    return by


def waste_legend(days=WASTE_DAYS):
    return (f"waste, last {days} days, one item per role + kind: fixable = over {compact_num(fparam('usage.context.wasteMinTokens'))} tokens or in {_num(param('usage.context.actRuns'))}+ runs "
            '(supervise raises a retro signal) · open = signal raised, not fixed, or seen again after its fix · fixed = a win signal or a kit commit\'s Waste-Fix: trailer, no run after it shows the pattern · '
            "ignored (the role's tooltip) = under the threshold, one-off, or closed by /learny with its reason · hover a cell for its items")
