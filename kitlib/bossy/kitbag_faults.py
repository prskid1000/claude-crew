"""kitbag_faults.py (plugin): agents' failed commands -> recurring script-fault items, a JSON file's type tree, the program
behind a console window that pops up.

  python -X utf8 kitlib/bossy/kitbag.py faults [next] [--n 3] [--days 7] [--all] [--json]   # recurring script-fault items
  python -X utf8 kitlib/bossy/kitbag.py shape <file|-> [--depth 3] [--get <path>,...]   # a JSON file's type tree before code indexes it
  python -X utf8 kitlib/bossy/kitbag.py popups [--minutes 30]   # Windows: the program behind each console window that pops up

kitbag.py loads it and shares its own names (out, run, log_file, kit_path).
Sections: L16-348 faults · L350-473 popups
Exit codes: 0 ok (faults next: open items too) · 1 shape: no JSON, a --get path missed or past the output cap · 2 usage error.
"""
import datetime, glob, json, os, re, sys, time
import os.path as osp
from _kit.config import claude_project_dir

# ---- faults: agents' failed commands -> signatures -> recurring script-fault items (owner 2026-11-25; supervise FAULTS ACT)
# the fault classes: kitbag_faults.json rows (its _readme: the row shape, first match wins); these constants fill their {{NAME}}s
FAULT_GUARD = 'guard (crafty lib/guard_scripts.py): '
FAULT_KIT = r'\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video)\.(ps1|py|mjs)\b'   # a kit verb in the command
FAULT_DATA = r"^(KeyError: |json\.decoder\.JSONDecodeError: Expecting value|IndexError: list index out of range|TypeError: ('\w+' object is not subscriptable|(string|list) indices must be integers)|AttributeError: '(str|list|dict|NoneType|int|float|bool)' object has no attribute )"   # a value of another shape than the code assumed
PY_CALL = r'(?<!\.)\bpy(thon[\d.]*)?(\.exe)?'   # a python call; a .py path before it runs nothing
FAULT_OWN_PY = PY_CALL + r'\s+(?:-X\s+\S+\s+|-[BI]\s+)*(?!-)(?!\S*\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video|kit_tests)\.py)\S+\.py\b'   # the caller's own script file
FAULT_OWN_PY += r'|\b(?P<pyv>\w+)=(?!\S*\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video|kit_tests)\.py)\S+\.py\b[\s\S]*' + PY_CALL + r'\s+(-X\s+\S+\s+)?"?\$\{?(?P=pyv)\b'   # S=<own>.py; python $S (faults 2026-12-10)
FAULT_LIVE = r'sys\.stdin|\bfrom\s+(?!(' + '|'.join(sorted(sys.stdlib_module_names)) + r'|kitbag\w*)\s)\w+\s+import\s+\*|(?:^|[;\n"]\s*)import\s+(?:\w+\s*,\s*)*(?P<hm>(?!(?:' + '|'.join(sorted(sys.stdlib_module_names)) + r'|kitbag\w*|crafty|bossy|pokey|envy|phoney|reversy|devtools|_kit|yaml|toml|numpy|pandas|openpyxl)\b)\w+)\b[\s\S]*\b(?P=hm)\.\w+\(|\|\s*py(thon[\d.]*)?(\.exe)?\s|\bpokey\.py\s+api\b[^\n]*\s-Save\s+(?P<sv>[\w.-]+)[^\n]*?[;&|]\s*[^\n]*\s-c\s[^\n]*\b(?P=sv)\.json\b|\burlopen\(|^(?![\s\S]*(?:\bkitlib\b|\bkit_tests\.py\b|\s-m\s+(?:_kit|bossy|crafty|pokey|envy|phoney|reversy|pytest)\b|\b(?:import|from)\s+(?:[\w.]+\s*,\s*)*(?:_kit|crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*)\b|' + FAULT_KIT + r'))[\s\S]*?' + PY_CALL + r'\s+(?:-X\s+\S+\s+|-I\s+)*(?:-c\s+(?P<tq>["\'])(?:(?!(?P=tq))[\s\S])*?|-\s+<<-?\s*["\']?(?P<hd>\w+)["\']?\s(?:(?!\s(?P=hd)\b)[\s\S])*?)\.claude[\\/]+projects\b[^\'"\s]*\.jsonl\b|' + FAULT_OWN_PY   # piped JSON, inline python (-c, a heredoc) reading session transcripts with no kit code in the call, an own helper's call (import h; h.call; requests too), a -Save file the same call writes, a stdlib HTTP read (faults 2026-12-21: json.load(urlopen(u))), or the caller's own script file
FAULT_SHAPE = FAULT_GUARD + ('python -c json.load(open(<one literal file, sys.argv[n] naming one or a $X the call sets, the one file a literal glob finds, or sorted(glob)[-1]>)): its reads run on the real file first ([k], [n], .get, .items, for loops, comprehensions, next(<generator>), any() / all(), the if tests '
                             'the data decides; for x in sorted(v, key=...) walks v; a kit_path(<literal>) that names no path too); the first one Python would refuse (a key one item lacks, .get on a string, a loop over null) is denied with the line and '
                             'the value\'s shape; files up to 4 MB are walked; a key the file lacks at any depth or a second document: noted; '
                             'a file with no JSON at all (empty - the writer failed and hid it - or not starting with one) under an unconditional load: denied; '
                             'a text cut at t.find(\'<literal>\') the file lacks (indented JSON) into json.loads / raw_decode: denied; helper kitbag.py shape <file|->; '
                             'the file an earlier pokey.py api -Save step of the same call writes (by name, v = glob(p); open(v[0]), v = glob(p)[0]; open(v) or for f in glob(p); python -c or python - <<EOF): walked on its layout {meta, request, response}; '
                             'a kit verb\'s --json / -Json > <f> then a python of the same call indexing <f>: denied (run it alone, kitbag.py shape <f>); a store into the data walks the reads before it; '
                             'f = \'<file>\' set once then open(f), for f in [\'a.json\', \'b.json\']: open(f) (f read again too) or for r in (1, 2): open(f\'run{r}.json\') or open(<text> + f + <text>) one file at a time, a text read parsed by json.loads and re-parsed by a second json.loads(x) / json.dump are walked too; a path built from another name is not walked: kitbag.py shape <file> first, per file; a kit log row (for r in read_log(...), or a list, sort or filter of it) indexed by a key write_log does not always write, with no .get, in test or try: denied; python -I <own>.py reading a live call: class data-live')
FAULT_PATH = FAULT_GUARD + ('cd / git -C to a missing folder (typed, a $var the same call sets, or a for-loop word list), absolute or relative to the tracked cwd (unless its own 2>/dev/null, || or test -d of that folder) names the nearest parent\'s folders; '
                            'python <missing x.py> (a bare name too, right after its cd), pwsh -File <missing script> and python -c opening a missing literal file (open(\'x\'), for f in [\'x\'] and for f in sys.argv[1:] with its words; a grep / ls or a print(glob(...)) of the name in the same call does not skip it; code opening on a new line after cd counts as alone, a try after the open guards nothing) name the near files, for f in <words>; do python -c "open(sys.argv[N])" $f with a word naming no file (a glob matching nothing) is denied with [ -e "$f" ] || continue, a missing folder on the way its nearest existing one; python -c open(\'<folder>/x\', \'w\') into a missing folder is denied with os.makedirs; python <work/ script> whose code runs os.chdir() before it opens sys.argv[N] given a relative path is denied with the absolute path; pyflakes - (a file named \'-\' to it) runs without the \'-\' and reads stdin; git diff --name-only | xargs <a reader> gets --diff-filter=d (no deleted files)')   # ref-ok: classifies agents' past shell faults
def _kit_mods():
    """Kit module names (kitlib folders, their .py files and lib/ files): a missing one is the guard's, never a repo venv's."""
    lib, out = osp.join(KIT_DIR, 'kitlib'), {'kitlib', 'lib'}
    for d in (x for x in (os.listdir(lib) if osp.isdir(lib) else []) if osp.isdir(osp.join(lib, x))):
        out.add(d)
        for sub in (osp.join(lib, d), osp.join(lib, d, 'lib')):
            out.update(n[:-3] for n in (os.listdir(sub) if osp.isdir(sub) else []) if re.fullmatch(r'\w+\.py', n))
    return '|'.join(sorted(out, key=lambda n: (-len(n), n)))   # longest first; ties by name: the same text in every process
FAULT_JSON = osp.join(osp.dirname(osp.abspath(__file__)), 'kitbag_faults.json')
def _fault_rows():
    """FAULT_CLASSES from kitbag_faults.json: (class, output rx, command rx, prevention, since), each {{NAME}} filled from this module."""
    mods, names = _kit_mods(), globals()
    fill = lambda v: v if v is None else re.sub(r'\{\{(\w+)\}\}', lambda m: mods if m.group(1) == '_kit_mods' else names[m.group(1)], v)
    with open(FAULT_JSON, encoding='utf-8') as fh:
        return [tuple(fill(v) for v in r[:5]) for r in json.load(fh)['classes']]
FAULT_CLASSES = _fault_rows()
FAULT_KNOWN = re.compile('|'.join(c[1] for c in FAULT_CLASSES if c[0] in ('py-shim-quote', 'msys-path', 'java-escape', 'wrapper-path')))   # error text that marks a fault even under exit 0 (a pipe hides it)
FAULT_PYMOD = re.compile(r'(?m)^ModuleNotFoundError: ')   # python x.py | tail: exit 0, counted for a python run with no || fallback
FAULT_READ = re.compile(r'^\s*(cd\s+\S+\s*(&&|;)\s*)?(cat|grep|rg|sed|awk|head|tail|less|git\s+(-C\s+\S+\s+)?(show|diff|log|grep)|Get-Content|Select-String)\b|.*\blearn\b[^|;&\n]*\s-(Show|Stats)\b(?!.*(;|&&))|.*\bnote\s+(inject|find|list|show|why)\b(?!.*(;|&&))')   # signals and notes quote fault text

def fault_known(cmd, text):
    """Known fault text under exit 0: near the top of the output, never a read of a file that quotes it (a lesson, this code)."""
    t, c = str(text)[:400], cmd or ''
    if FAULT_READ.match(c):
        return False
    return bool(FAULT_KNOWN.search(t) or (FAULT_PYMOD.search(t) and re.search(PY_CALL + r'\s', c) and '||' not in c))

def fault_mask(t, n=200, tail=0):
    """mask(), then cut to n (+ its last `tail` chars)."""
    s = mask(str(t))
    return s if len(s) <= n + tail else s[:n] + (' ;...; ' + s[-tail:] if tail else '')   # ';': no class regex spans the cut
FAULT_SKIP = re.compile(r'(?i)kit guard|PreToolUse|hook (error|denied)|\[(Request|Tool call) interrupted|doesn.t want to proceed|Permission (to use|for this command)|<tool_use_error>(?!Error: No such tool)|user (rejected|denied)')
FAULT_ERR = re.compile(r"(?i)error|exception|not found|not recognized|denied|cannot|can't|failed|fatal|unexpected|invalid|illegal|no such|missing|refused|timed? ?out|^usage:")
FAULT_HEAD = re.compile(r'(?i)^(exit code|process exited with code|the command exited with code|chunk id|wall time|original token count|output:|created at|completed at)\b')
ANSI = re.compile(r'\x1b\[[\d;]*[A-Za-z]')

def fault_norm(line):
    """A signature line: masked, paths, quoted text and numbers folded, 140 chars."""
    s = re.sub(r'"[^"]{0,200}"|\'[^\']{0,200}\'|`[^`]{0,200}\'', '<s>', mask(line))
    s = re.sub(r'(?:[A-Za-z]:)?(?:[\\/][^\s\\/:\'",;()<>]+){2,}[\\/]?|[A-Za-z]:[\\/][^\s:\'",;()<>]*', '<path>', s)
    return re.sub(r'\s+', ' ', re.sub(r'\b(?=\w*\d)[0-9a-fA-F-]{6,}\b|\b\d+\b', '<n>', s)).strip()[:140]

def fault_line(text):
    """The first error line of a failed command's output ('' = none: nothing to act on)."""
    ls = [x.strip() for x in ANSI.sub('', str(text)).splitlines() if x.strip() and not FAULT_HEAD.match(x.strip())]
    if any(x.startswith('Traceback') for x in ls):
        return next((x for x in reversed(ls) if re.match(r'[\w.]+(Error|Exception|Exit)\b', x)), ls[-1])
    if 'ERROR' in ls[:-1]:   # a CLI's boxed header: the message is the line under it
        return ls[ls.index('ERROR') + 1]
    return next((x for x in ls if FAULT_ERR.search(x) and not re.match(r'(File "|at |\+ |\||- |Exit codes:)', x)), '')   # '- ' / '|': lesson and table lines a kit verb prints

FAULT_FRAME = re.compile(r'^\s*File "([^"\n]+)", line \d+(?:, in (\S+))?', re.M)
def fault_kit(text):
    """True when the last traceback's deepest frame outside python's own library is kit code: a kit crash, whatever the call ran beside it.
    Not one: the Popen wrapper's frame (_kit/proc.py hidden_init), a NameError in a part (kitbag_x, devtools_x) loaded without its entry."""
    kit, tb = re.compile(r'(?:^|[\\/])kitlib[\\/]'), str(text).rpartition('Traceback (most recent call last)')[2]
    fs = [f for f, fn in FAULT_FRAME.findall(tb) if fn != 'hidden_init' and (kit.search(f) or not re.search(r'(?i)^<frozen|[\\/]lib[\\/]', f))]
    part = re.search(r'[\\/](kitbag|devtools)_\w+\.py$', fs[-1]) if fs and re.search(r'^NameError: ', tb, re.M) else None
    return bool(fs) and bool(kit.search(fs[-1])) and not (part and not any(re.search(rf'[\\/]{part[1]}\.py$', f) for f in fs))

def fault_class(cmd, text, kit=False):
    """(class, prevention, since) of one failed command; a kit crash (kit, or its traceback says so) never gets an accepted class."""
    for m in re.finditer(r'[^\s\'";|&]+\.ps1\b', cmd or ''):   # ref-ok: an agent's own old script in a past command
        p = re.sub(r'^/([A-Za-z])/', r'\1:/', m.group(0).replace('\\', '/'))
        if '/work/agents/' in p and osp.isfile(p) and ps_case(read(p)):
            return FAULT_CLASSES[0][0], FAULT_CLASSES[0][3], FAULT_CLASSES[0][4]
    text = ANSI.sub('', text)
    kit = kit or fault_kit(text)
    for cls, orx, crx, prev, since in FAULT_CLASSES[1:]:
        if re.search(orx, text, re.M) and (not crx or re.search(crx, cmd or '')) and not (kit and prev.startswith('accepted')):
            return cls, prev, since
    return 'exit', '', ''

def fault_roots():
    """(harness, root, glob) of the Claude Code transcript tree (_kit.vendors transcript adapter; KIT_TRANSCRIPTS overrides)."""
    return [('claude', os.environ.get('KIT_TRANSCRIPTS') or claude_project_dir(main_clone(KIT_DIR)), '**/*.jsonl')]

def _fault_calls(h, o, pend):
    """Yield (tool, cmd, rc, text, at) failed calls of one transcript record; pend: call id -> (tool, cmd) across lines."""
    if h == 'claude':
        for c in ((o.get('message') or {}).get('content') or []) if isinstance((o.get('message') or {}).get('content'), list) else []:
            if c.get('type') == 'tool_use' and c.get('name') in FAULT_TOOLS:
                pend[c.get('id')] = (c['name'], fault_mask((c.get('input') or {}).get('command') or '', 600, 600))   # head + tail: a class's cue can sit at the end (| python ... sys.stdin)
            elif c.get('type') == 'tool_result' and c.get('tool_use_id') in pend:
                tool, cmd = pend.pop(c['tool_use_id'])
                body = c.get('content')
                text = body if isinstance(body, str) else '\n'.join(str(x.get('text') or '') for x in body or [] if isinstance(x, dict))
                m = re.match(r'\s*Exit code (\d+)', text)
                if m or c.get('is_error') or fault_known(cmd, text):
                    yield tool, cmd, int(m.group(1)) if m else int(bool(c.get('is_error'))), text, o.get('timestamp') or ''

FAULT_TOOLS = {'Bash', 'PowerShell'}
FAULT_WANT = re.compile(r'"tool_use"|"tool_result"')

def fault_scan(days=1):
    """Read new transcript lines (byte cursor per file, durable faults-cursor) and append each failed command to audit/<day>/faults.jsonl."""
    cur_f = kit_path('faults-cursor', True)
    cur = (load_json(cur_f)[0] or {}) if osp.isfile(cur_f) else {}
    cut, n = time.time() - days * 86400, 0
    for h, root, pat in fault_roots():
        for f in glob.glob(osp.join(root, pat), recursive=True) if osp.isdir(root) else []:
            st = os.stat(f)
            if st.st_mtime < cut:
                continue
            c = cur.get(f) or {}
            off = c.get('off', 0) if c.get('off', 0) <= st.st_size else 0
            if off == st.st_size:
                continue
            pend = dict(c.get('pend') or {})
            old = '' if f in cur else datetime.datetime.fromtimestamp(cut - 86400, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')   # no cursor: older lines were scanned
            agent = re.sub(r'^agent-|\.jsonl$', '', osp.basename(f))
            with open(f, 'rb') as fh:
                fh.seek(off)
                data = fh.read()
            end = data.rfind(b'\n') + 1
            for raw in data[:end].split(b'\n'):
                line = raw.decode('utf-8', 'replace')
                if not FAULT_WANT.search(line):
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if not o.get('timestamp') or str(o['timestamp']) < old:   # api-request-blob lines replay earlier calls: once was a second hit stamped at scan time (a false leak)
                    continue
                for tool, cmd, rc, text, at in ([] if pend.get('skip') else _fault_calls(h, o, pend)):
                    first = fault_line(text)
                    if not first or FAULT_SKIP.search(text[:400]):
                        continue
                    cls, prev, _ = fault_class(cmd, text)
                    rec = {'at': at or kit_stamp(), 'harness': h, 'agent': agent, 'tool': tool, 'rc': rc, 'cls': cls, 'sig': f'{cls} {fault_norm(first)}',
                           'line': fault_mask(first), 'cmd': fault_mask(re.sub(r'\s+', ' ', cmd), 200, 300), 'prevent': prev, 'kit': fault_kit(ANSI.sub('', text))}   # the tail: a class shipped later relabels on it
                    day = datetime.date.fromisoformat(rec['at'][:10]) if re.match(r'\d{4}-\d\d-\d\d', rec['at']) else None
                    with open(log_file('faults', day, create=True), 'a', encoding='utf-8') as out_f:
                        out_f.write(json.dumps(rec, ensure_ascii=False) + '\n')
                    n += 1
            cur[f] = {'off': off + end, 'pend': dict(list(pend.items())[-50:])}
    # a cursor lives a day past the scan window (12k entries = 5.6 MB rewritten per scan, 2026-12-11); a resumed file skips its older lines
    state_write(cur_f, {f: c for f, c in cur.items() if osp.isfile(f) and os.stat(f).st_mtime >= cut - 86400})
    return n

def fault_items(days=7):
    """Signatures of the last `days` days: [{sig, cls, hits, agents, days, due (= open), late, held, recurring, prevent, examples}], most hits first. Recurring =
    scriptFaults.minHits hits from scriptFaults.minAgents agents or on 2+ days; open = recurring with no prevention, or recurring on the
    hits after its since alone (late), or one of those a kit crash (its kit flag); held = late hits, not open.
    One agent's same command and error counts once before its class's since and once after it, at its first time (a retry is no new hit)."""
    groups, mh, ma = {}, kit_param('scriptFaults.minHits'), kit_param('scriptFaults.minAgents')
    recur = lambda rs: len(rs) >= mh and (len({r.get('agent') for r in rs}) >= ma or len({r['at'][:10] for r in rs}) >= 2)
    known, recs, seen = {c[0]: c[3] for c in FAULT_CLASSES}, [], set()
    order = {c[0]: i for i, c in reversed(list(enumerate(FAULT_CLASSES)))}   # a class's first row
    for i in range(days):
        f = log_file('faults', datetime.date.today() - datetime.timedelta(days=i))
        for line in open(f, encoding='utf-8') if osp.isfile(f) else []:
            try:
                recs.append(json.loads(line))
            except ValueError:
                continue
    prev = {c[0]: (c[3], max(x[4] for x in FAULT_CLASSES if x[0] == c[0])) for c in FAULT_CLASSES}   # its rows' newest since: for a record whose line alone matches no row
    for r in sorted(recs, key=lambda x: str(x.get('at', ''))):
        c2, _, row_since = fault_class(r.get('cmd', ''), r.get('line', ''), r.get('kit'))   # a class shipped after the scan relabels older records (their first error line)
        if known.get(c2) and (not known.get(r['cls']) or order.get(c2, 99) < order.get(r['cls'], 99)):   # over no prevention, or a class listed after it
            r.update(cls=c2, sig=f"{c2} {fault_norm(r.get('line', ''))}", prevent=known[c2])
        p, since = prev.get(r['cls'], ('', ''))
        since = row_since if r['cls'] == c2 else since
        r['late'] = bool(p) and not p.startswith('accepted') and str(r.get('at', ''))[:len(since)] > since
        k = (r.get('agent'), r.get('cmd'), r.get('line'), r['late'], r['late'] and bool(r.get('kit')))   # a kit crash is no retry of a failure outside the kit
        r['dup'] = k in seen
        seen.add(k)
    for r in sorted((x for x in recs if not x['dup']), key=lambda x: str(x.get('at', '')), reverse=True):
            g = groups.setdefault(r['sig'], {'sig': r['sig'], 'cls': r['cls'], 'hits': 0, 'agents': set(), 'days': set(), 'harness': set(), 'recs': [], 'guarded': [], 'crash': False, 'examples': []})
            g['recs'].append(r); g['hits'] += 1; g['agents'].add(r.get('agent')); g['days'].add(r['at'][:10]); g['harness'].add(r.get('harness'))
            if r.get('harness', 'claude') == 'claude' or not str(r.get('prevent') or '').startswith(FAULT_GUARD):   # Bash-only guard checks skip the others
                g['guarded'].append(r)
            ex = f"{r['at'][:16]} {r.get('agent', '')[:10]} {r['cmd'][:110]} -> {r['line'][:110]}"
            if r['late'] and r.get('kit') and not g['crash']:   # the hit that opens it leads
                g['crash'] = True
                g['examples'] = ['kit crash ' + ex, *g['examples'][:2]]
            elif len(g['examples']) < 3:
                g['examples'].append(ex)
    out_l = []
    for g in groups.values():
        p = prev.get(g['cls'], ('', ''))[0]
        rec, seen_by = recur(g.pop('recs')), g.pop('guarded')
        late = [r for r in seen_by if r['late']]
        due = recur(late) or any(r.get('kit') for r in late) if p else rec
        g.update(prevent=p, due=due, late=len(late), held=bool(late) and not due, last=max((r['at'] for r in seen_by), default=''), recurring=rec, agents=len(g['agents']), days=len(g['days']), harness=sorted(x for x in g['harness'] if x))
        out_l.append(g)
    return sorted(out_l, key=lambda g: (not g['due'], not g['recurring'], -g['hits']))

def fault_late(g):
    """' · <n> hit(s) since the prevention' ('' for none): a slow leak of a class held shut stays visible."""
    return f" · {g['late']} hit(s) since the prevention" if g['late'] else ''

def cmd_faults(a):
    """faults [scan] [--days 7] [--all] [--json] | faults next [--n 3]: capture new failed commands, then the open, held and recurring script-fault items."""
    flags, rest = parse_opts(a, ('--n', '--days'))
    days = int(flags.get('--days') or 7)
    new = fault_scan(min(days, 2))   # transcripts written in the last 2 days (a byte cursor each); items: the whole window
    items = fault_items(days)
    if '--json' in flags:
        print(json.dumps({'new': new, 'items': items}, indent=1))
        return 0
    held = sorted((g for g in items if g['held']), key=lambda g: -g['late'])
    more = f'held: {len(held) - 5} more (kitbag.py faults --all)' if len(held) > 5 else ''
    if 'next' in rest:
        op = [g for g in items if g['due']]
        for g in op[:int(flags.get('--n') or 3)]:
            print(f"{g['sig']} · {g['hits']} hit(s), {g['agents']} agent(s), {g['days']} day(s){fault_late(g)} · {'leak: ' + g['prevent'] if g['prevent'] else 'no prevention'}\n  e.g. {g['examples'][0]}")
        for g in held[:5]:
            print(f"held: {g['sig'][:120]}{fault_late(g)}")
        if more:
            print(more)
        print(f'faults next: {len(op)} open script-fault(s) ({new} new failed call(s) captured)')
        return 0
    full = '--all' in flags   # default: the open rows and the 5 held ones with most late hits; another recurring one with its prevention goes to the file (an 18k-char list per call, ctx round 7)
    rep = Report('faults', every=full)
    for g in items[:40] + [x for x in items[40:] if x['held']] if full else sorted(items, key=lambda g: (not g['due'], -g['late'] if g['held'] else 0)):
        p = g['prevent'] if full else g['prevent'].split(':')[0].split(' (')[0]
        (rep.say if g['due'] or g in held[:5] else rep.keep)(f"{'OPEN' if g['due'] else 'held' if g['held'] else 'rec ' if g['recurring'] else '    '} {g['hits']:>4} {g['agents']:>3}a {g['days']}d  {g['sig'] if full else g['sig'][:120]}{'  [' + p + ']' if p else ''}{fault_late(g)}")
    if more and not full:
        rep.say(more)
    rep.say(f"faults: {len(items)} signature(s), {sum(g['recurring'] for g in items)} recurring, {sum(g['due'] for g in items)} open, {new} new call(s)" + ('' if full else ' (whole prevention, 40 rows and every held one: --all)'))
    rep.end()
    return 0

def json_shape(v, depth, pad=''):
    """Lines of v's type tree: dict keys, list length + item types, a JSON string flagged; depth levels deep."""
    if isinstance(v, dict):
        out_l = [f'{pad}{{{len(v)} key(s)}}']
        for k, x in list(v.items())[:30]:
            sub = json_shape(x, depth - 1, pad + '  ') if depth > 0 else [f'{pad}  {type(x).__name__}']
            out_l.append(f'{pad}  {k!r}: ' + sub[0].strip()); out_l += sub[1:]
        return out_l + ([f'{pad}  ... {len(v) - 30} more'] if len(v) > 30 else [])
    if isinstance(v, list):
        kinds = sorted({type(x).__name__ for x in v})
        head = f"{pad}[{len(v)}] of {' | '.join(kinds) or 'nothing'}"
        return [head] + (json_shape(v[0], depth - 1, pad + '  ')[1:] if v and depth > 0 and isinstance(v[0], (dict, list)) else [])
    if isinstance(v, str):
        return [f"{pad}str {v[:40]!r}{' (JSON text: json.loads it first)' if v.lstrip()[:1] in ('{', '[') else ''}"]
    return [f'{pad}{type(v).__name__} {v!r}'[:80]]

def json_get(v, path):
    """(value, '') at a dotted path (key, list index, or key=value: the first list item whose key holds value as JSON spells it), else (None, the
    segment that missed); the longest run of segments matches first (dotted keys usage.context.x, dotted values path=a/b.py)."""
    segs, i = [s for s in path.split('.') if s], 0
    while i < len(segs):
        for j in range(len(segs), i, -1):
            seg = '.'.join(segs[i:j])
            k, eq, want = seg.partition('=')
            if isinstance(v, list) and eq:
                hit = [x for x in v if isinstance(x, dict) and k in x and (x[k] if isinstance(x[k], str) else json.dumps(x[k])) == want]
            elif isinstance(v, list) and re.fullmatch(r'-?\d+', seg):
                hit = [v[int(seg)]] if -len(v) <= int(seg) < len(v) else []
            else:
                hit = [v[seg]] if isinstance(v, dict) and seg in v else []
            if hit:
                v, i = hit[0], j
                break
        else:
            return None, segs[i]
    return v, ''

def shape_get(doc, paths):
    """Print each --get path's value, capped near usage.context.bigResultTokens (an agent's own field-printing script: 12 results of 5.7k tokens, usage -Context 12-22)."""
    try:
        from _kit.params import num as pnum
        cap = int(pnum('usage.context.bigResultTokens') or 8000) * 3   # ~3 characters a token of indented JSON
    except Exception:
        cap = 24000
    rc = 0
    for p in (x.strip() for x in paths.split(',') if x.strip()):   # a comma inside a key or value cannot be named
        if cap <= 0:
            print(f'== {p}: not shown, the output cap is reached (ask for it alone)')
            rc = 1
            continue
        v, miss = json_get(doc, p)
        if miss:
            print(f'== {p}: no {miss!r} (kitbag.py shape <file> lists the keys)')
            rc = 1
            continue
        t = v if isinstance(v, str) else json.dumps(v, indent=1, ensure_ascii=False)
        print(f'== {p}\n{t[:cap]}' + (f'\n... {len(t) - cap} more characters cut: a deeper --get path' if len(t) > cap else ''))
        cap = max(0, cap - len(t) - len(p) - 4)
    return rc

def cmd_shape(a):
    """shape <file|-> [--depth 3] [--get <path>[,<path>]]: the type tree of a JSON file (several documents or JSON lines: each counted, the first
    shown); --get: only those values of the first, e.g. agents.id=B-1.findings."""
    flags, rest = parse_opts(a, ('--depth', '--get'))
    src = rest[0] if rest else '-'
    if src != '-' and not osp.isfile(src):
        print(f'shape: no file {src}')
        return 2
    if src == '-':
        text = sys.stdin.read()
    else:
        with open(src, encoding='utf-8-sig', errors='replace') as fh:
            text = fh.read()
    first, n, i, dec, ws = None, 0, 0, json.JSONDecoder(), re.compile(r'\s*')
    while (i := ws.match(text, i).end()) < len(text):   # match from i: no copy of the rest per document (JSON lines stay linear)
        try:
            doc, i = dec.raw_decode(text, i)
        except ValueError as e:
            print(f'shape: not JSON at char {i} ({e}); text: {text[i:i + 200]!r}')
            return 1
        first, n = (doc if n == 0 else first), n + 1
    if not n:
        print('shape: empty input')
        return 1
    if flags.get('--get'):
        return shape_get(first, flags['--get'])
    print(f'{n} JSON document(s); the first:' if n > 1 else 'one JSON document:')
    print('\n'.join(json_shape(first, int(flags.get('--depth') or 3))))
    return 0

# ---- popups: name the program behind a console window on the desktop (Windows Terminal's default-terminal handoff)
def _k32():
    """kernel32 / user32 with argtypes and restype set (64-bit handles and pointers kept whole)."""
    import ctypes
    from ctypes import wintypes as w
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32   # arch-ok: cmd_popups calls it on os.name == 'nt' only
    for fn, args, res in [('CreateToolhelp32Snapshot', [w.DWORD, w.DWORD], w.HANDLE), ('Process32FirstW', [w.HANDLE, ctypes.c_void_p], w.BOOL),
                          ('Process32NextW', [w.HANDLE, ctypes.c_void_p], w.BOOL), ('CloseHandle', [w.HANDLE], w.BOOL),
                          ('OpenProcess', [w.DWORD, w.BOOL, w.DWORD], w.HANDLE), ('QueryFullProcessImageNameW', [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)], w.BOOL),
                          ('FreeConsole', [], w.BOOL), ('AttachConsole', [w.DWORD], w.BOOL), ('GetConsoleWindow', [], w.HWND)]:
        getattr(k32, fn).argtypes, getattr(k32, fn).restype = args, res
    u32.IsWindowVisible.argtypes, u32.IsWindowVisible.restype = [w.HWND], w.BOOL
    return ctypes, w, k32, u32

def _procs():
    """{pid: (ppid, exe name)} from one Toolhelp snapshot (no WMI: a 250 ms poll stays cheap)."""
    ctypes, w, k32, _ = _k32()
    class Entry(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('module', w.DWORD),
                    ('threads', w.DWORD), ('ppid', w.DWORD), ('prio', ctypes.c_long), ('flags', w.DWORD), ('exe', ctypes.c_wchar * 260)]
    snap, e, out = k32.CreateToolhelp32Snapshot(2, 0), Entry(), {}
    e.size = ctypes.sizeof(Entry)
    more = k32.Process32FirstW(snap, ctypes.byref(e))
    for _ in range(1 << 20):   # bound: more processes than any machine runs
        if not more:
            break
        out[e.pid] = (e.ppid, e.exe)
        more = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return out

def _exe_path(pid):
    ctypes, w, k32, _ = _k32()
    h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ''
    buf, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
    k32.CloseHandle(h)
    return buf.value if ok else ''

def _console_app(path, cache={}):
    """True for a console-subsystem exe (PE optional header Subsystem 3): only those get a console window."""
    if path not in cache:
        try:
            with open(path, 'rb') as f:
                head = f.read(4096)
            pe = int.from_bytes(head[0x3C:0x40], 'little')
            cache[path] = head[:2] == b'MZ' and int.from_bytes(head[pe + 0x5C:pe + 0x5E], 'little') == 3
        except (OSError, ValueError):
            cache[path] = False
    return cache[path]

def _visible_console(pid):
    """True when pid's console has a visible window (attach, read, detach); hidden and no-window consoles have none."""
    _, _, k32, u32 = _k32()
    vis = False
    k32.FreeConsole()
    try:
        if k32.AttachConsole(pid) and (hw := k32.GetConsoleWindow()):
            vis = bool(u32.IsWindowVisible(hw))
    finally:
        k32.FreeConsole()
        k32.AttachConsole(0xFFFFFFFF)   # ATTACH_PARENT_PROCESS: back on the caller's console
    return vis

POPUPS_LOG_MB = 1   # popups.log rotates to popups.log.1 past this size

def cmd_popups(a):
    """popups [--minutes 30] | --exe <path>: on each OpenConsole -Embedding (svchost starts it: a new visible console handed to
    Windows Terminal), log the console programs that got a console of their own (a new conhost child) in the 4 s before; CULPRIT
    = the one whose console window is visible. --exe: console | gui for one program."""
    flags, _ = parse_opts(a, ('--minutes', '--exe'))
    if flags.get('--exe'):
        if not osp.isfile(flags['--exe']):
            print(f"popups: no such file {flags['--exe']}", file=sys.stderr)
            return 2
        print('console' if _console_app(flags['--exe']) else 'gui')
        return 0
    try:
        mins = float(flags.get('--minutes') or 30)
        if not 0 <= mins < float('inf'):   # also nan
            raise ValueError
    except ValueError:
        print('usage: kitbag.py popups [--minutes <n >= 0>] | --exe <path>', file=sys.stderr)
        return 2
    if os.name != 'nt':
        print('popups: Windows only (the default-terminal handoff); other OSes open no console window for a background child')
        return 0
    end, log, hits = time.time() + 60 * mins, osp.join(kit_path('logs', create=True), 'popups.log'), 0
    seen, born = _procs(), {}
    while time.time() < end:   # bounded by --minutes
        time.sleep(0.25)
        now, cur = time.time(), _procs()
        fresh = [p for p in cur if p not in seen]
        for pid in fresh:
            born[pid] = (now, cur[pid][0], cur[pid][1], _exe_path(pid))
        seen = cur
        born = {p: b for p, b in born.items() if now - b[0] <= 6}
        for pid in fresh:
            if born[pid][2].lower() != 'openconsole.exe' or cur.get(born[pid][1], (0, ''))[1].lower() != 'svchost.exe':
                continue
            chain = lambda p: ' <- '.join(n for n in [cur.get(p, (0, '?'))[1], cur.get(cur.get(p, (0, ''))[0], (0, '?'))[1]])
            sus = [(q, b) for q, b in born.items() if now - b[0] <= 4 and b[2].lower() not in ('conhost.exe', 'openconsole.exe') and b[3]
                   and _console_app(b[3]) and any(c[1] == q and c[2].lower() == 'conhost.exe' for c in born.values())]
            time.sleep(1.5)   # the client attaches to the handed-off console after it starts; param-ok: settle pause
            hit = {q for q, b in sus if _visible_console(q)}
            rows = [f"{time.strftime('%Y-%m-%dT%H:%M:%S')} WINDOW OpenConsole {pid}: {len(hit)} culprit(s) of {len(sus)} suspect(s)"] + [
                f"  {'CULPRIT' if q in hit else 'suspect'} {b[2]} {q} {b[3]} <- {chain(b[1])}" for q, b in sorted(sus, key=lambda x: x[0] not in hit)]
            hits += 1
            try:
                print('\n'.join(rows), flush=True)
            except OSError:   # a console stdout can go stale after the attach probe: the log has it
                pass
            if osp.isfile(log) and osp.getsize(log) > POPUPS_LOG_MB << 20:
                os.replace(log, log + '.1')
            with open(log, 'a', encoding='utf-8') as fh:
                fh.write('\n'.join(rows) + '\n')
    print(f'popups: {hits} window(s) in {mins:g} min; log {log}')
    return 0

COMMANDS = {'faults': cmd_faults, 'shape': cmd_shape, 'popups': cmd_popups}
ARGS = {'faults': ({'--json', '--all'}, {'--n', '--days'}, False), 'shape': (set(), {'--depth', '--get'}, False),
  'popups': (set(), {'--minutes', '--exe'}, False)}
