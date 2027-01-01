"""Session history (owner 2026-12-04): per Claude Code session of this kit's project folders, active time, resumes, turns, tokens,
compactions, agents spawned, tool calls and cost, read from its transcript for the dashboard's Trends coordinator-hours row (dash_page.coord_day_row);
its own and its agents' hours, tokens, time split and shell calls for the Runs map (supervise_cards.runs_timeline: Sessions group, Shells rows).
Heavy tier only (write_supervise_html); incremental: a per-transcript cache keyed by size + mtime, only new whole lines parsed.
No message bodies kept: titles (the transcript's ai-title, else the first owner prompt) cut to 80 chars.
Usage: from bossy.lib import session_history as sh; sh.history(now[, dirs, starts]) -> {at, days, sessions, totals}
Exit codes: none (library).
Sections: L15-360 parse · L363-488 rows"""
import datetime, glob, json, os, re, shlex
import os.path as osp

from _kit import jsonio, log, os_, paths
from bossy.lib.util import fparam, parse_at

# ---- parse: transcript lines -> one session record
BLOCK = 64 * 2 ** 20   # param-ok: bytes of a transcript read at once
V = 5   # cache record version (5: 8 days of hours): a change re-reads every transcript
_CWD = re.compile(r'"cwd":"((?:[^"\\]|\\.)*)"')
_EP = re.compile(r'"entrypoint":"([^"]+)"')
_STEP = re.compile(r'STEP \(([\w-]+)[^)]*\):\s*((?:[^\\"]|\\[^rn])*)')   # a workflow step session's task: role + its first line
_TS = re.compile(r'"timestamp":"([^"]+)"')
_VER = re.compile(r'"version":"([^"]+)"')
_TOOL = re.compile(r'"type":"tool_use","id":"[^"]*","name":"([^"]+)"')
_MID = re.compile(r'"id":"(msg_[^"]+)"')
_SHELL = re.compile(r'"type":"tool_use","id":"([^"]+)","name":"(?:Bash|PowerShell)","input":\{"command":"((?:[^"\\]|\\.)*)"')   # a shell call
_RESULT = re.compile(r'"tool_use_id":"([^"]+)"')


def _part_label(part):
    """One command part's label (see cmd_label), '' for an empty part."""
    first = re.sub(r'^\s*(?:\w+=\S+\s+)+', '', re.sub(r'^\s*(?:do|then|else)\s+|^\s*\w+=\$\(', '', part))   # loop body, x=$(...) unwrapped
    try:
        words = shlex.split(first.replace('\\', '/'), posix=True)
    except ValueError:   # an open quote: plain words
        words = [w.strip('"\'') for w in first.replace('\\', '/').split()]
    while len(words) > 1 and words[0] in ('timeout', 'time', 'env', 'nice', '&'):   # a wrapper: the program it runs
        words = words[2:] if words[0] == 'timeout' and len(words) > 2 else words[1:]
    if not words:
        return ''
    prog = re.sub(r'\.exe$', '', osp.basename(words[0].rstrip('/')).rstrip(')'), flags=re.I)
    script = next((k for k, w in enumerate(words) if re.search(r'\.(py|ps1|sh)$', w)), None) if re.match(r'^(python3?|py|pwsh|powershell|bash|sh)$', prog, re.I) else None   # ref-ok: transcripts hold old calls
    if script is not None:   # an interpreter: its script + verb
        return ' '.join([osp.basename(words[script])] + [w for w in words[script + 1:script + 2] if re.match(r'^[a-z][\w-]*$', w)])
    if re.match(r'^(python3?|py)$', prog, re.I):
        mc = next((w for w in words[1:] if w in ('-c', '-m')), '')
        return f"python {mc}{' ' + words[words.index('-m') + 1] if mc == '-m' and words.index('-m') + 1 < len(words) else ''}".strip()
    while prog == 'git' and len(words) > 2 and words[1] in ('-C', '-c'):   # git -C <dir> <verb>: the verb
        words = words[:1] + words[3:]
    return f'{prog} {words[1]}' if prog in _VERB_TOOLS and len(words) > 1 and re.match(r'^[a-z][\w-]*$', words[1]) else prog


def cmd_label(cmd):
    """A shell command's row name (cmd decoded): its first real program (cd, env assignments, loop heads and helpers such as ls, echo
    or cat skipped; x=$(...) and loop bodies unwrapped); an interpreter (python, shells): script + verb; git, npm and the like: + their verb;
    only helpers: 'other'."""
    return _labelled(cmd)[0]


def _labelled(cmd):
    """(cmd_label, the part it names or '', the cd dir before that part or '')."""
    parts = [re.sub(r'^\s*[({]+\s*|^\s*(?:if|while|until|!)\s+', '', x) for x in re.split(r'\s*(?:&&|\|\||;|\||\n)\s*', cmd or '')]   # (sub)shell, condition: its command
    labs, d = [], ''
    for x in parts:
        cd = re.match(r'(?i)^\s*(?:cd|pushd|set-location)\s+("[^"]*"|\'[^\']*\'|\S+)', x)
        if cd:
            d = _join(d, cd.group(1).strip('"\''))
        if x.strip() and not re.match(r'(?i)^\s*(?:cd|export|set|for|foreach|case|done|fi|esac|set-location)\b|^\s*\$env:\w+\s*=|^\s*\w+=\S*\s*$', x):
            lb = _part_label(x)
            if lb:
                labs.append((lb, x, d))
    if not labs:
        return 'shell', '', ''
    return next((t for t in labs if t[0].split(' ')[0].lower() not in _HELPERS and not t[0].startswith(('-', '$', '}', ')'))), ('other', '', ''))


def _join(d, p):
    p = re.sub(r'^/([A-Za-z])/', r'\1:/', p.replace('\\', '/'))   # Git Bash /d/x -> d:/x
    return p if re.match(r'^([A-Za-z]:)?/', p) else (osp.join(d, p).replace('\\', '/') if d else p)


_ROOTS = {}


def _kit_root(p):
    """True when path p sits under a kit clone's (or kit worktree's) kitlib/, skills/ or workflows/ folder: the folder above holds kitlib/_kit."""
    m = re.match(r'^(.*?)/(?:kitlib|skills|workflows)/', p.replace('\\', '/'))
    if not m or not re.match(r'^([A-Za-z]:)?/', m.group(1) + '/'):
        return False
    r = m.group(1)
    if r not in _ROOTS:
        _ROOTS[r] = osp.isfile(osp.join(r, 'kitlib', '_kit', 'paths.py'))
    return _ROOTS[r]


def cmd_group(cmd, cwd=''):
    """'kit' when the labelled part's program or script resolves (its cd dirs, then the transcript's cwd) to a file of a kit clone (_kit_root);
    else 'other' (git, hosts, builds, python on other files)."""
    _lb, part, d = _labelled(cmd)
    base = _join(cwd, d) if d else _join('', cwd) if cwd else ''
    try:
        words = shlex.split(part.replace('\\', '/'), posix=True)
    except ValueError:
        words = part.replace('\\', '/').split()
    cand = words[:1] + [w for w in words[1:8] if re.search(r'\.(py|ps1|sh|js|mjs)$', w)]
    return 'kit' if any(_kit_root(_join(base, w)) for w in cand if w) else 'other'


_VERB_TOOLS = ('git', 'gh', 'glab', 'npm', 'npx', 'pnpm', 'yarn', 'docker', 'kubectl', 'adb', 'mvn', 'gradle', 'dotnet', 'pip')   # their 2nd word is the verb
_HELPERS = frozenset(('ls', 'echo', 'date', 'printf', 'true', 'false', 'sleep', 'pwd', 'mkdir', 'wc', 'head', 'tail', 'cat', 'which', 'test', '[', '[[', 'exit',
                      'read', 'sort', 'uniq', 'cut', 'tee', 'tr', 'basename', 'dirname', 'touch', 'type', 'cd', 'export', 'set', 'unset', 'source', '.',
                      'get-content', 'write-output', 'write-host', 'get-childitem', 'select-object', 'out-null', 'where-object', 'foreach-object',
                      'measure-object', 'select-string'))   # 'other'
_MODEL = re.compile(r'"model":"([^"]+)"')
_TITLE = re.compile(r'"aiTitle":"((?:[^"\\]|\\.)*)"')
SWEEP_BYTES = 64 * 2 ** 20   # parse budget per sweep: a huge first read spreads over sweeps
CACHE_WRITE_SEC = 900   # the ~5 MB cache changes every sweep (0.9 GB/day): rewritten at most this often; a skipped write only re-reads


def _enc(p):
    return re.sub(r'[^A-Za-z0-9]', '-', osp.abspath(p).rstrip('\\/'))


def project_dirs(root=None):
    """This kit's transcript folders: the kit's own and its workspace's (the folder Claude Code started in); never agent scratch dirs."""
    base = root or osp.join(osp.expanduser('~'), '.claude', 'projects')
    names = {_enc(paths.KIT_DIR), _enc(osp.dirname(paths.KIT_DIR.rstrip('\\/')))}
    try:   # the transcript adapter's root (config: claude project dir) names the session folder from any worktree too
        from bossy.lib import usage
        tr = usage.transcript_root()
        if tr:
            names.add(osp.basename(tr.rstrip('\\/')))
    except Exception:
        pass
    return [osp.join(base, n) for n in sorted(names) if osp.isdir(osp.join(base, n))]


def _new():
    return {'v': V, 'off': 0, 'size': 0, 'mt': 0.0, 'ai': '', 'fp': '', 'ver': '', 'lt': 0.0, 'st': 0.0, 'long': 0.0, 'act': 0.0,
            'turns': 0, 'comp': 0, 'agents': 0, 'tools': {}, 'tok': {}, 'lastId': '', 'lastU': [0] * 5, 'segs': [], 'd': {}, 'h': {},
            'ep': '', 'step': '', 'calls': 0, 'ctx': 0, 'ctxPk': 0}


def _day(t):
    return datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d')


def _prompt(ln):
    """The first owner prompt's first 80 chars (no tags, no body kept beyond the title)."""
    try:
        c = (json.loads(ln).get('message') or {}).get('content')
    except ValueError:
        return ''
    if isinstance(c, list):
        c = ' '.join(x.get('text') or '' for x in c if isinstance(x, dict) and x.get('type') == 'text')
    s = re.sub(r'\s+', ' ', str(c or '')).strip()
    return '' if not s or s.startswith('<') else s[:80]


def _line(rec, ln, gap):
    if '"type":"ai-title"' in ln:
        m = _TITLE.search(ln)
        if m:
            try:
                rec['ai'] = json.loads(f'"{m.group(1)}"')[:80]
            except ValueError:
                pass
        return
    m = _TS.search(ln)
    is_a, is_u = '"type":"assistant"' in ln, '"type":"user"' in ln
    if not m or not (is_a or is_u):
        return
    at = parse_at(m.group(1))
    if not at:
        return
    t, dk = at.timestamp(), _day(at.timestamp())
    rec.setdefault('tmd', {}), rec.setdefault('tmh', {})
    _usage().step_usage_time(rec, ln, m.group(1))   # tm (tmd per day, tmh per clock hour): seconds [model, builds, CI, browser, other tool, waiting] (the Runs rule)
    if cm := _CWD.search(ln):   # the latest cwd: a main session's cd persists across calls
        rec['cwd'] = cm.group(1).replace('\\\\', '/')
    if not rec['ep'] and (em := _EP.search(ln)):
        rec['ep'] = em.group(1)
    day = rec['d'].setdefault(dk, [0.0, 0, 0])   # [active s, tokens, turns]
    vm = _VER.search(ln)
    if not rec['segs'] or (vm and rec['ver'] and vm.group(1) != rec['ver']):   # a new CLI process (version change) = a resume
        rec['segs'].append([t, t])
    rec['segs'][-1][1] = max(rec['segs'][-1][1], t)
    if vm:
        rec['ver'] = vm.group(1)
    dt = t - rec['lt'] if rec['lt'] else -1
    if 0 < dt <= gap:   # active: gaps over idle.beatMinutes are not counted
        rec['act'] += dt
        day[0] += dt
        hk = datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H')
        rec['h'][hk] = rec['h'].get(hk, 0.0) + dt
        rec['long'] = max(rec['long'], t - rec['st'])
    elif dt < 0 or dt > gap:
        rec['st'] = t
    rec['lt'] = max(rec['lt'], t)
    if is_u:
        ids = [x for x in _RESULT.findall(ln) if x in (rec.get('pend') or {})] if '"tool_result"' in ln else []
        try:   # only the tool_result content the model got back, never the line's toolUseResult copy or its metadata
            body = {b.get('tool_use_id'): b.get('content') for b in ((json.loads(ln).get('message') or {}).get('content') or [])
                    if isinstance(b, dict) and b.get('type') == 'tool_result'} if ids else {}
        except (ValueError, AttributeError):
            body = {}
        for x in ids:   # a shell call ended: its running seconds and est. tokens (bytes / 4) in and out, by its start hour
            t0, tin, lab = rec['pend'].pop(x)
            hk = datetime.datetime.fromtimestamp(t0).strftime('%Y-%m-%d %H')
            hs = rec.setdefault('sh', {}).setdefault(hk, {}).setdefault(lab, [0.0, 0, 0, 0, 0.0, 0, 0.0])   # + CPU-busy s, calls with a CPU sample, their wall s
            hs[0] += max(0.0, t - t0)
            hs[1] += tin
            out = body.get(x) if isinstance(body.get(x), str) else json.dumps(body.get(x) or '', ensure_ascii=False)
            hs[2] += (len(out.encode('utf-8', 'replace')) + 3) // 4
            hs[3] += 1
            rec.setdefault('tu', {})[x] = [hk, lab, round(max(0.0, t - t0), 1)]   # waits for the shell sweep's CPU record (merge_cpu)
        if '"isCompactSummary":true' in ln:
            rec['comp'] += 1
        elif '"tool_result"' not in ln and '"isMeta":true' not in ln:
            rec['turns'] += 1
            day[2] += 1
            if not rec['fp']:
                rec['fp'] = _prompt(ln)
                sm = _STEP.search(ln) if rec['fp'].startswith('[Workflow harness') else None
                if sm:
                    rec['step'] = f"{sm.group(1)} · {sm.group(2).strip()[:80]}"
        return
    for name in _TOOL.findall(ln):
        rec['tools'][name] = rec['tools'].get(name, 0) + 1
        rec['agents'] += name in ('Agent', 'Task')
    for sid, raw in _SHELL.findall(ln):   # a streamed message repeats its tool_use: the first start counts
        if sid not in rec.setdefault('pend', {}):
            try:
                cmd = json.loads(f'"{raw}"')   # the JSON-escaped command, decoded
            except ValueError:
                cmd = raw
            rec['pend'][sid] = [t, (len(cmd.encode('utf-8', 'replace')) + 3) // 4, f"{cmd_group(cmd, rec.get('cwd') or '')}|{cmd_label(cmd)}"]
    if '"usage"' not in ln:
        return
    mm, md = _MID.search(ln), _MODEL.search(ln)
    mid = mm.group(1) if mm else ''
    model = md.group(1) if md and md.group(1) != '<synthetic>' else (rec.get('model') or '')
    rec['model'] = model
    uu = os_.usage_vector(ln)
    prev = rec['lastU'] if mid and mid == rec['lastId'] else [0] * 5   # one message streams over lines: count its last usage once
    dv = [uu[i] - prev[i] for i in range(5)]
    tv = rec['tok'].setdefault(model, [0] * 5)
    for i in range(5):
        tv[i] += dv[i]
    day[1] += sum(dv[:4])
    hk = datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H')
    ht = rec.setdefault('ht', {})   # tokens per clock hour: [fresh in, out, cache read, cache write]
    ht[hk] = [a + b for a, b in zip(ht.get(hk) or [0] * 4, dv[:4])]
    rec['calls'] += bool(sum(uu[:4])) and not (mid and mid == rec['lastId'])   # a synthetic 0-token message is no call; context per call = what the model read: fresh in + cache read + cache write
    rec['ctx'] += dv[0] + dv[2] + dv[3]
    rec['ctxPk'] = max(rec['ctxPk'], uu[0] + uu[2] + uu[3])
    rec['lastId'], rec['lastU'] = mid, uu


def scan_file(path, rec, left, gap, now_s=None):
    """One transcript: rec advanced over its new whole lines; unchanged size + mtime: no read. left = [bytes] (shared budget); now_s: prune clock (epoch s)."""
    try:
        size, mt = osp.getsize(path), osp.getmtime(path)
    except OSError:
        return rec
    if not rec or rec.get('v') != V or rec.get('off', 0) > size:
        rec = _new()
    if rec['size'] == size and rec['mt'] == mt and rec['off'] == size:
        return rec
    block = BLOCK
    while (n := int(min(size - rec['off'], max(0, left[0]), block))) > 0:
        with open(path, 'rb') as fh:
            fh.seek(rec['off'])
            b = fh.read(n)
        end = b.rfind(b'\n')
        if end < 0:
            if n < block:
                break   # no whole line left
            block *= 2   # one line longer than a block
            continue
        left[0] -= end + 1
        rec['off'] += end + 1
        bad = []
        for ln in b[:end].decode('utf-8', 'replace').split('\n'):
            try:
                _line(rec, ln, gap)
            except Exception as e:   # noqa: BLE001 (one line of an unknown shape never costs the lines behind it)
                bad.append(f'{type(e).__name__}: {e}'[:200])
        if bad:   # one row a block: a new format fails on every line
            log.write_log('calls', 'transcript-failed', {'file': osp.basename(path), 'lines': len(bad), 'error': bad[0]})
    rec['size'], rec['mt'], now_s = size, mt, now_s or datetime.datetime.now().timestamp()   # history's now, so a pinned clock prunes alike
    cut = _day(now_s - 15 * 86400)
    rec['d'] = {k: v for k, v in rec['d'].items() if k >= cut}
    rec['tmd'] = {k: v for k, v in (rec.get('tmd') or {}).items() if k >= cut}
    h_cut = _day(now_s - 2 * 86400)
    d_cut = _day(now_s - 8 * 86400)   # hour cells of the Runs map's older days (7) too; shell calls: 2 days
    rec['h'] = {k: v for k, v in rec['h'].items() if k >= d_cut}
    rec['ht'] = {k: v for k, v in (rec.get('ht') or {}).items() if k >= d_cut}
    rec['tmh'] = {k: v for k, v in (rec.get('tmh') or {}).items() if k >= d_cut}
    rec['sh'] = {k: v for k, v in (rec.get('sh') or {}).items() if k >= h_cut}
    rec['pend'] = {k: v for k, v in (rec.get('pend') or {}).items() if v[0] >= now_s - 86400}   # a call with no result in a day: dropped
    rec['tu'] = {k: v for k, v in (rec.get('tu') or {}).items() if v[0] >= h_cut}   # gone with its hour's entry: never sampled
    return rec


_US = []


def _usage():
    if not _US:
        from bossy.lib import usage
        _US.append(usage)
    return _US[0]


def cpu_file():
    """The shell sweep's CPU records of ended shells: {tool_use id: [CPU-busy s, ended epoch s]} (supervise_resources.shell_sweep writes)."""
    return osp.join(paths.kit_path('cache', create=True), 'shell-cpu.json')


def merge_cpu(recs, cpu):
    """A shell call whose CPU record exists: its busy seconds, one sampled call and its wall seconds join its hour + command entry.
    True when one joined (the rows changed in place)."""
    hit = False
    for rec in recs:
        for x in [x for x in (rec.get('tu') or {}) if x in cpu]:
            hit = True
            hk, lab, wall = rec['tu'].pop(x)
            hs = ((rec.get('sh') or {}).get(hk) or {}).get(lab)
            if hs and len(hs) >= 7:
                hs[4] += float(cpu[x][0])
                hs[5] += 1
                hs[6] += wall
    return hit


def _split(segs, s):
    """A recorded process start (live-sessions holderStart) inside a stretch splits it: one more resume."""
    for i, (a, b) in enumerate(segs):
        if a + 60 < s <= b:
            segs[i:i + 1] = [[a, s], [s, b]]
            return


def _cost(tok):
    """(USD of the priced models, tokens of models budget.prices lacks, those model names); a call with no model name: the session's main model."""
    from bossy.lib import usage
    main = max(((m, sum(v[:4])) for m, v in tok.items() if m), key=lambda x: x[1], default=('', 0))[0]
    c, unp, um = 0.0, 0, []
    for model, v in tok.items():
        x = usage.usage_cost(v, model or main)
        if x is None and sum(v[:4]):
            unp += sum(v[:4])
            um.append((model or main or '(no model)').replace('claude-', ''))
        elif x is not None:
            c += x
    return round(c, 2), unp, um


def _iso(t):
    return datetime.datetime.fromtimestamp(t).astimezone().isoformat(timespec='seconds')


# ---- rows: session summaries and the history the page reads
def summary(sid, rec, folder='', starts=()):
    """One session row of the page (numbers only, the title)."""
    segs = [list(x) for x in rec['segs']]
    for s in starts or ():
        _split(segs, s)
    tok = [sum(v[i] for v in rec['tok'].values()) for i in range(5)]
    turns = rec['turns']
    tools = sorted(rec['tools'].items(), key=lambda kv: -kv[1])
    cost, unp, um = _cost(rec['tok'])
    read = tok[0] + tok[2] + tok[3]
    harness = rec['fp'].startswith('[Workflow harness')
    kind = ('workflow' if harness or rec.get('step') else 'headless' if rec.get('ep', '').startswith('sdk') else
            'empty' if not turns and not sum(tok[:4]) else 'coordinator' if rec['agents'] else 'interactive')
    return {'id': sid, 'title': rec['ai'] or ('' if harness else rec['fp']) or rec.get('step') or sid[:8], 'dir': folder, 'resumes': max(0, len(segs) - 1),
            'kind': kind, 'step': rec.get('step') or '', 'hidden': rec['act'] < 120 and not sum(tok[:4]), 'calls': rec.get('calls') or 0,
            'ctx': round(rec.get('ctx', 0) / rec['calls']) if rec.get('calls') else None, 'ctxPk': rec.get('ctxPk') or 0,
            'hit': round(100 * tok[2] / read, 1) if read else None, 'unpriced': unp, 'unpricedModels': um,
            'active': round(rec['act']), 'longest': round(rec['long']), 'turns': turns,
            'perTurn': round(rec['act'] / turns) if turns else None,
            'tok': {'out': tok[1], 'in': tok[0], 'cr': tok[2], 'cw': tok[3]}, 'perTurnTok': round(sum(tok[:4]) / turns) if turns else None,
            'compactions': rec['comp'], 'agents': rec['agents'], 'tools': sum(rec['tools'].values()), 'top': [list(x) for x in tools[:3]],
            'first': _iso(segs[0][0]) if segs else '', 'last': _iso(rec['lt']) if rec['lt'] else '', 'cost': cost,
            'segs': [[_iso(a), _iso(b), round(b - a)] for a, b in segs],
            'days': {k: [round(v[0] / 60, 1), v[1], v[2]] for k, v in rec['d'].items()},
            'hours': {k: round(v / 60, 1) for k, v in rec['h'].items()}, 'hourTok': dict(rec.get('ht') or {}), 'tm': _tm(rec), **_split_by(rec),
            'shells': _shells(rec), 'partial': rec['off'] < rec['size']}


def _tm(rec):
    """The time split in minutes [model, builds, CI, browser, other tool, waiting]; None: a record from before it was counted."""
    return [round(float(x) / 60, 1) for x in rec['tm']] if isinstance(rec.get('tm'), list) and len(rec['tm']) == 6 else None


def _split_by(rec):
    """The main model and the time split per day and per clock hour (minutes): a row of one day or 24 h shows only its window."""
    mn = lambda d: {k: [round(float(x) / 60, 1) for x in v] for k, v in (d or {}).items()}
    return {'model': max(((m, sum(v[:4])) for m, v in rec['tok'].items() if m), key=lambda x: x[1], default=('', 0))[0],
            'tmd': mn(rec.get('tmd')), 'tmh': mn(rec.get('tmh'))}


def _shells(rec):
    """{hour: {'kit|label' or 'other|label': [min, in, out, calls, CPU-busy min, sampled calls, their wall min]}}."""
    return {k: {lb: [round(x[0] / 60, 1)] + x[1:4] + ([round(x[4] / 60, 2), x[5], round(x[6] / 60, 2)] if len(x) >= 7 else []) for lb, x in v.items()}
            for k, v in (rec.get('sh') or {}).items()}


def scheduled(f, head=262144):
    """True when the session's first prompt came from a scheduled task (a durable heartbeat cron firing as Claude Code starts, before a /resume)."""
    try:
        with open(f, encoding='utf-8', errors='replace') as fh:
            return '"turnOrigin":"scheduled"' in fh.read(head)
    except OSError:
        return False


def agent_row(f, rec):
    """One Agent-tool or workflow agent of a session (its transcript <session>/subagents[/workflows/<run>]/agent-*.jsonl): the 24 h map's
    hours, tokens and shell calls; role and task from its .meta.json."""
    try:
        with open(re.sub(r'\.jsonl$', '.meta.json', f), encoding='utf-8') as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        meta = {}
    meta = meta if isinstance(meta, dict) else {}
    m = re.search(r'([^\\/]+)[\\/]subagents[\\/](?:workflows[\\/]([^\\/]+)[\\/])?agent-', f)
    quiet = bool(rec['lt']) and datetime.datetime.now().timestamp() - rec['lt'] > fparam('idle.beatMinutes') * 60   # a workflow meta has no 'finished'
    tok = [sum(v[i] for v in rec['tok'].values()) for i in range(4)]
    return {'id': osp.splitext(osp.basename(f))[0], 'parent': m.group(1) if m else '', 'wf': (m.group(2) or '') if m else '', 'tf': f,
            'role': str(meta.get('agentType') or ''), 'desc': str(meta.get('description') or '')[:40], 'done': bool(meta.get('finished')) or quiet,
            'first': _iso(rec['segs'][0][0]) if rec['segs'] else '', 'last': _iso(rec['lt']) if rec['lt'] else '', 'hours': {k: round(v / 60, 1) for k, v in rec['h'].items()},
            'hourTok': dict(rec.get('ht') or {}), 'tok': {'in': tok[0], 'out': tok[1], 'cr': tok[2], 'cw': tok[3]}, 'cost': _cost(rec['tok'])[0], 'ctxPk': rec.get('ctxPk') or 0,
            'tm': _tm(rec), **_split_by(rec), 'shells': _shells(rec)}


def history(now=None, dirs=None, starts=None, cache_file=None, days=14, budget=SWEEP_BYTES):
    """The page data: sessions active in the last `days` days (newest first), the day keys, totals, and their agents of the last
    25 hours (agent_row; the Runs map), wfSess {workflow run id: session id} (its folder <session>/subagents/workflows/<run>).
    starts: {session id: [epoch s]}."""
    now = now or datetime.datetime.now().astimezone()
    cf = cache_file or osp.join(paths.kit_path('cache', create=True), 'session-history.json')
    cache = jsonio.read_json(cf, {}) or {}
    cache = cache if isinstance(cache, dict) else {}
    gap = fparam('idle.beatMinutes') * 60
    files = [f for d in (project_dirs() if dirs is None else dirs) for f in glob.glob(osp.join(glob.escape(d), '*.jsonl'))]
    cut, a_cut = now.timestamp() - days * 86400, now.timestamp() - 25 * 3600
    files = [f for f in files if osp.getmtime(f) >= cut]
    subs = {f: [a for pat in ('agent-*.jsonl', osp.join('workflows', '*', 'agent-*.jsonl'))
                for a in glob.glob(osp.join(glob.escape(f[:-6]), 'subagents', pat)) if osp.getmtime(a) >= a_cut] for f in files if osp.getmtime(f) >= a_cut}
    unread = lambda f: osp.getsize(f) - int((cache.get(f) or {}).get('off') or 0)   # least unread first: one huge file never starves the rest
    every = sorted(files, key=unread) + sorted((a for v in subs.values() for a in v), key=unread)   # sessions (Trends) before agents
    if not cache or any((r or {}).get('v') != V for r in cache.values()):
        budget = 10 ** 12   # a version bump re-reads every transcript: one go (~20 s once), so the map never shows half-read hours for ~10 sweeps
    left, out, keep, agents, moved = [budget], [], {}, [], False
    for f in every:
        was = tuple((cache.get(f) or {}).get(k) for k in ('off', 'size', 'mt'))   # scan_file advances the cached rec in place
        try:
            rec = scan_file(f, cache.get(f), left, gap, now.timestamp())
        except Exception as e:   # noqa: BLE001 (one unreadable transcript never costs the others: its last record stays)
            log.write_log('calls', 'transcript-failed', {'file': osp.basename(f), 'error': f'{type(e).__name__}: {e}'[:200]})
            rec = cache.get(f)
        if rec:   # None: the file went between glob and read
            keep[f] = rec
            moved = moved or tuple(rec.get(k) for k in ('off', 'size', 'mt')) != was
    cpu = jsonio.read_json(osp.join(osp.dirname(cf), 'shell-cpu.json'), {})   # cpu_file() beside the cache
    if isinstance(cpu, dict) and cpu:
        moved = merge_cpu(keep.values(), cpu) or moved
    for f in [f for f in files if f in keep]:
        rec = keep[f]
        if rec['lt'] >= cut:   # under 2 min with no tokens: kept, marked hidden (the page folds them behind its idle-rows toggle)
            sid = osp.splitext(osp.basename(f))[0]
            out.append(summary(sid, rec, osp.basename(osp.dirname(f)), (starts or {}).get(sid)))
            if out[-1]['kind'] == 'interactive' and not out[-1]['turns'] and scheduled(f):
                out[-1].update(kind='heartbeat', title='heartbeat (a scheduled task fired in a new session)')
        agents += [agent_row(a, keep[a]) for a in subs.get(f, ()) if a in keep and keep[a]['lt'] >= a_cut]
    fresh = budget < 10 ** 12 and left[0] > 0 and osp.isfile(cf) and datetime.datetime.now().timestamp() - osp.getmtime(cf) < CACHE_WRITE_SEC   # a full re-read is always kept
    if (moved or set(keep) != set(cache)) and not fresh:   # disk writes: an unchanged or recently written cache is not rewritten
        jsonio.write_atomic(cf, json.dumps(keep, separators=(',', ':')))
    out.sort(key=lambda s: s['last'], reverse=True)
    dk = [(now - datetime.timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days - 1, -1, -1)]
    shown = [s for s in out if not s['hidden']]
    tot = {k: sum(s[k] for s in shown) for k in ('resumes', 'active', 'turns', 'compactions', 'agents', 'tools', 'unpriced')}
    tot.update({k: sum(s['tok'][k] for s in shown) for k in ('out', 'in', 'cr', 'cw')})
    tot['cost'] = round(sum(s['cost'] or 0 for s in shown), 2)
    wf_sess = {osp.basename(w): osp.splitext(osp.basename(f))[0] for f in files for w in glob.glob(osp.join(glob.escape(f[:-6]), 'subagents', 'workflows', '*'))}
    return {'at': now.isoformat(timespec='seconds'), 'days': dk, 'sessions': out, 'totals': tot, 'agents': agents, 'wfSess': wf_sess}
