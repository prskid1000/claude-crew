"""kitbag_flow.py (plugin): the interactive kit-flow page and the FLOW-* lint checks (loop bounds, unresolved commands).

  python -X utf8 kitlib/bossy/kitbag.py flow [<kit>] --html [<file.html>] [--open] [--public]   # on demand only: default the kit-flow cache file (kit_path 'kit-flow')
  python -X utf8 kitlib/bossy/kitbag.py flow [<kit>] --impact <file | function | 'script verb' | config key | hook | event> [--depth N: 2, a file 1] [--json]
      the blast radius from the same model, no page: upstream, downstream, the test areas to run, broken chains, cycles (exit 1: no match);
      writes a receipt (<runtime>/work/impact/<branch>.json: files + blobs, downstream, areas) the kit's pre-commit / pre-push check
  python -X utf8 kitlib/bossy/kitbag.py flow [<kit>] --impact-diff [--base origin/main]   # every file changed since the merge-base: one receipt
  python -X utf8 kitlib/bossy/kitbag.py flow --steps dev|test[,..] [--repo <r>] [--mode <m>]   # the FLOW line from the steps.* / deploy.trigger values (_kit/steps.py flow_lines)
  python -X utf8 kitlib/bossy/kitbag.py lint ...   # adds FLOW-* problems (never draws the page)

kitbag.py loads it and shares its own names (read, load, graph, lint, kit_path). --impact / --impact-diff run in kitbag_impact.py
(re-exported here); the page template: kitbag_flow.html (PAGE_FILE).
Sections: L24-95 rules · L97-181 parts · L183-355 control · L357-672 parse · L674-932 link · L934-1012 cycles · L1014-1151 pack ·
  L1153-1174 page · L1175-1310 command
Exit codes: 0 ok · 1 --impact: no match · 2 usage error.
"""
import hashlib, json, os, re, subprocess, sys, time
import os.path as osp
from collections import defaultdict, deque

ARGS = {'flow': ({'--html', '--open', '--public', '--json', '--impact-diff', '--no-receipt', '--all'}, {'--out', '--impact', '--depth', '--base', '--steps', '--repo', '--mode'}, True)}

# ==== the flow model
# ---- rules: patterns for refs, control flow, loops, outcomes
# Nodes: kit parts per file (commands, functions, phases, agent() calls, steps, rows, decisions, control flow, state, config, CLIs).
# Edges: regex refs (reason + file:line, cached per content hash). Issues: dangling refs, unhandled outcomes, unbounded loops.
VER = 13
try:   # the cache key adds this file's own hash: a parser edit drops stale parses without a VER bump
    with open(__file__, 'rb') as _src:
        PARSER_KEY = f'{VER}:{hashlib.sha1(_src.read()).hexdigest()[:12]}'
except (OSError, NameError):
    PARSER_KEY = str(VER)
CODE = ('.py', '.js', '.sh')
STR = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"")
JS_RX = re.compile(r"(?<=[(=!,:&|?])\s*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|(?!\$\{)[^/\\\[\n])+/")   # a regex literal: its { is no block
PS_STR = re.compile(r"'(?:[^'\n]|'')*'|\"(?:[^\"`\n]|`.)*\"")   # the old shell's strings ('' escapes a quote, ` in "..."); lang 'ps1' is no longer mapped
FN = {'ps1': re.compile(r'^\s*function\s+([\w-]+)'),
 'js': re.compile(r'^\s*(?:export\s+)?(?:async\s+)?(?:function\s+(\w+)|const\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>)')}
GIT_VERBS = set('add am apply bisect branch checkout cherry-pick clean clone commit config diff fetch for-each-ref init log ls-files '
    'ls-remote merge merge-base mv pull push rebase remote reset restore rev-list rev-parse revert rm show stash status '
    'switch tag update-index worktree'.split())
EXT = [re.compile(r'\bgit(?:\.exe)?\s+(?:-C\s+\S+\s+|-c\s+\S+\s+)*([a-z][a-z-]+)'),
 re.compile(r"""['"]git['"]\s*,\s*(?:['"]-C['"]\s*,\s*[^,\]]+,\s*)?['"]([a-z][a-z-]+)['"]""")]
def tools_rx():
    """External CLI calls the graph draws: lint-vocab.json flowTools (host CLI + verb, other CLIs + verb, package runners, builds)."""
    try:
        with open(osp.join(osp.dirname(osp.abspath(__file__)), 'lint-vocab.json'), encoding='utf-8') as fh:
            ft = json.load(fh).get('flowTools') or {}
    except (OSError, ValueError):
        ft = {}
    alt = lambda k, esc=True: '|'.join(re.escape(w) if esc else w for w in ft.get(k) or []) or '(?!)'
    return re.compile(rf'\b({alt("hosts")})\s+({alt("hostVerbs")})\b|\b({alt("clis")})\b'
                      rf'(?:\s+(?:-s\s+\S+\s+)?([a-z][\w:-]*))?|\b({alt("packages")})\s+([a-z][\w-]*)|\b({alt("builds", False)})\b')
TOOLS = tools_rx()
PARSER_KEY += ':' + hashlib.sha1(TOOLS.pattern.encode()).hexdigest()[:8]   # a vocab edit re-parses too
CMD = re.compile(r'\b([\w-]+\.(?:ps1|py|mjs))[\'"`]?[ \t]+([a-z_][\w-]*)(?:[ \t]+([a-z][\w-]*))?')
ALIAS_CALL = re.compile(r'(?:\$KitCmd\.(\w+)|\$\{(\w+)\}|(?:&|python3? -X utf8)\s*\$(\w+))[\'"`]?[ \t]+([a-z_][\w-]*)(?:[ \t]+([a-z][\w-]*))?')
STATE = re.compile(r"(?:Get-KitPath\s+['\"]?|kit_path\(\s*['\"]|\brp\(\s*['\"]|kitPath\(\s*['\"])([\w-]+)")
JSONF = re.compile(r'(?<![\w/.-])((?:[\w-]+\.)?(?:run|results|launch|contracts|report|tracking|board|seed|decisions?|leases?|state|'
    r'checks|verdicts?|plan|history|outbox|deploys?|signals|learning)\.jsonl?)\b')
WRITE = re.compile(r'Set-Content|Out-File|Add-Content|WriteAll|AppendAll|Export-|New-Item|Move-Item|Copy-Item|Remove-Item|-Create\b|'
    r'write_text|write_log|create=True|json\.dump|open\([^)]*[\'"][wa]|writeFileSync|appendFileSync|mkdirSync|\b(?:write|append|record|save|update)s?\b', re.I)
# control flow: code on STRIPPED text (comments, strings blanked), docs on steps
CODE_CF = [('parallel', r'\bparallel\(|Promise\.all(?:Settled)?\(|\bpipeline\(|-Parallel\b|Start-ThreadJob|Start-Job\b|ThreadPoolExecutor'),
  ('wait', r'\bStart-Sleep\b|\btime\.sleep\(|\bsetTimeout\(|\bWait-(?:Job|Process|Event)\b|\.wait\(|\bWaitForExit\('),
  ('error', r'\bcatch\b|\btrap\b|\bexcept\b|\.catch\('),
  ('lock', r'\bLocked\b|\blocked\(|O_EXCL|\bMutex\b|\bflock\('),
  ('exit', r'\bexit\s+[0-9]\b|\bsys\.exit\(|\bprocess\.exit\(')]
DOC_CF = [('parallel', r'\bin parallel\b|\bparallel\(|\bpools?\b|\blanes?\b'),
  ('wait', r'\bdecide wait\b|\bwaits? (?:for|until)\b|merge-when-green|memory gate|\bholdMerge\b|\blease\b|seat acquire'),
  ('error', r'roll(?:ed)?[ -]?back|\bbisect\b|\bfallback\b|\brecover\w*\b'),
  ('event', r'\bnotification\b|\bsupervise (?:flag|prints)\b|\bon SessionStart\b'),
  ('human', r"(?:person|owner|tester|human|lead)\s+(?:says|answers|approves|tests|asks|decides)|\bby hand\b|a person's (?:word|yes)")]
CODE_CF = [(k, re.compile(x)) for k, x in CODE_CF]
DOC_CF = [(k, re.compile(x, re.I)) for k, x in DOC_CF]
LOOP_HEAD = {'ps1': re.compile(r'\b(foreach|for|while|until)\s*\(|\bdo\s*\{|\bForEach-Object\b|(?<![\w-])%\s*\{'),
   'js': re.compile(r'\b(for|while)\s*\(|\bdo\s*\{|\.forEach\('),
   'py': re.compile(r'^\s*(for|while)\b(.*):\s*(?:#.*)?$', re.M), 'sh': re.compile(r'\b(for|while|until)\b\s')}
LIMIT = r'(?:max|Max|MAX|cap\b|len\(|limit|Limit|round|Round|tries|Tries|TRIES|attempt|Attempt|timeout|Timeout|deadline|Deadline|budget|Budget|' \
  r'end|End|until|Until|Get-Date|Date\.now|time\.time|monotonic|elapsed|Elapsed|count|Count|length|Length|\$i\b|\bi\b|\bn\b|\d)'
CMP = r'(?:-lt|-le|-gt|-ge|<=?|>=?)'
CRON = re.compile(r"""['"`]([\d*/,-]+ [\d*/,-]+ [\d*/,-]+ [\d*/,-]+ [\d*/,-]+)['"`]""")
DOC_LOOP = re.compile(r'\b(repeat\w*|re-?run\w*|loop(?:s|ing)?)\b|\b(?:at most|max(?:imum)?|up to)\s+\d+\s+(?:rounds?|times|tries|attempts|cycles?)\b', re.I)
DOC_BOUND = re.compile(r'(?:at most|max(?:imum)?|up to|<=|≤)\s*(\d+)\s*(\w+)|(\d+)\s+(rounds?|times|tries|retries|attempts|cycles?)\b|'
     r'every\s+(\d+)\s*(\w+)|\b(weekly|daily|hourly|once|twice)\b', re.I)
OUTCOMES = ('PASS', 'FAIL', 'BLOCKED', 'NONE', 'NOT_TESTED', 'PASS_WITH_NOTE', 'OUT_OF_SCOPE', 'LIVE', 'REFUSED', 'REJECTED', 'ROLLED BACK',
   'NOTICE', 'ACT', 'WATCH', 'INFO', 'MERGED', 'SCHEDULED', 'WAIT', 'CONFLICT', 'PIPELINE_FAILED',
   # registry: flow words: crafty/vocab.json statuses + the kit result words
   'closed', 'failedTesting', 'failed testing', 'in test', 'promoted', '[Bug]', 'merged', 'held', 'deferred', 'blocked')
TERMINAL = {'PASS', 'closed', 'merged', 'MERGED', 'promoted', 'in test', 'LIVE', 'INFO', 'OUT_OF_SCOPE', 'NONE', 'PASS_WITH_NOTE'}
OUT_RX = re.compile(r'(?<![\w-])(' + '|'.join(re.escape(o) for o in sorted(OUTCOMES, key=len, reverse=True)) + r')(?![\w-])')
DSUBJ = {'mode', 'trigger', 'status', 'verdict', 'class', 'mclass', 'result', 'outcome', 'kind', 'state', 'level', 'severity', 'defect',
  'cause', 'trtype', '__trtype', 'reports', 'rtype', 'flag', 'decision', 'answer', 'review', 'learn'}
SUBVAR = ('Action', 'Sub', '__v', 'Verb', 'Op')
FLOW = {'calls', 'runs', 'impl', 'next', 'spawns', 'loads', 'routes', 'branch', 'loop', 'writes', 'reads', 'triggers', 'has'}

# ---- parts: the part model, text helpers
def short(s, n=44):
    s = re.sub(r'[`*]+', '', re.sub(r'\s+', ' ', s or '')).strip()
    return s if len(s) <= n else s[:n].rsplit(' ', 1)[0] + '…'

def lang(f):
    e = osp.splitext(f)[1]
    return {'.py': 'py', '.js': 'js', '.sh': 'sh', '.md': 'md', '.json': 'json'}.get(e, '')

class P:
    """One file's parse: parts [id, label, kind, line, desc] and refs (resolved later against every file)."""
    def __init__(s, f):
        s.f, s.parts, s.refs, s.text = f, [], [], {}

    def part(s, pid, label, kind, ln, desc='', end=0):
        s.parts.append([pid, label, kind, ln, short(desc, 260), end])
        return pid

    def ref(s, *r):
        s.refs.append(list(r))

def doc_bound(t):
    """The loop bound a doc line states ('max 3 rounds', 'every 5 min', a named stop), normalised; '' when none."""
    m = DOC_BOUND.search(t or '')
    if not m:
        return ''
    if m.group(7):
        return m.group(7).lower()
    if m.group(5):
        return f'every {m.group(5)} {m.group(6)}'
    return f'max {m.group(1) or m.group(3)} {m.group(2) or m.group(4)}'

def strip_code(text, lg, keep_tpl=False, keep_str=False):
    """text with comments and string literals blanked (same length, newlines kept), so keyword checks see only code."""
    out, i, n = list(text), 0, len(text)

    def blank(a, b):
        for j in range(a, min(b, n)):
            if out[j] != '\n':
                out[j] = ' '

    def close(q, a, esc):
        j = a
        while j < n and text[j] != q and not (text[j] == '\n' and lg in ('js', 'py')):
            j += 2 if text[j] == esc else 1
        return j + 1
    while i < n:
        c, two = text[i], text[i:i + 2]
        if lg == 'ps1' and two == '<#':
            j = text.find('#>', i)
            j = n if j < 0 else j + 2
        elif lg == 'ps1' and two in ("@'", '@"') and text[i + 2:i + 3] in ('\n', '\r'):
            j = text.find('\n' + two[1] + '@', i)
            j = n if j < 0 else j + 3
        elif (lg in ('ps1', 'py', 'sh') and c == '#') or (lg == 'js' and two == '//'):
            j = text.find('\n', i)
            j = n if j < 0 else j
        elif lg == 'js' and two == '/*':
            j = text.find('*/', i)
            j = n if j < 0 else j + 2
        elif lg == 'py' and text[i:i + 3] in ('"""', "'''"):
            j = text.find(text[i:i + 3], i + 3)
            j = n if j < 0 else j + 3
        elif lg == 'js' and c == '`':
            j, depth = i + 1, 0
            while j < n and not (text[j] == '`' and depth == 0):
                depth += text[j:j + 2] == '${'
                depth -= depth > 0 and text[j] == '}'
                j += 2 if text[j] == '\\' else 1
            j += 1
            if keep_tpl:
                i = j
                continue
        elif c in ('"', "'"):
            j = close(c, i + 1, '`' if lg == 'ps1' else '\\')
            if lg == 'ps1' and c == "'":
                while j < n and text[j] == "'":   # '' is an escaped quote
                    j = close("'", j + 1, '\0')
        else:
            i += 1
            continue
        if not (keep_str and (text[i] in '"\'`' or text[i:i + 2] in ('@"', "@'"))):
            blank(i, j)
        i = max(j, i + 1)
    return ''.join(out)

# ---- control: control flow and refs in code and docs
def code_control(p, src, raw, live, ln, lg, fname='', lns=None):
    """Control-flow points in one code block: loops with their bound (or none), schedules, parallel, waits, errors, locks, exits."""
    def at(pos):
        k = live.count('\n', 0, pos)
        return lns[min(k, len(lns) - 1)] if lns else ln + k
    for kind, rx in CODE_CF:
        m = rx.search(live)
        if m:
            cid = p.part(f'{src}~{kind}', m.group(0).strip('(. '), kind, at(m.start()), raw[max(0, m.start() - 40):m.end() + 120])
            p.ref('edge', src, cid, 'has', m.group(0).strip('(. '), '')
    loops = []
    rx = LOOP_HEAD.get(lg)
    for m in (rx.finditer(live) if rx else []):
        kw = (m.group(1) if m.groups() and m.group(1) else m.group(0)).strip('(.{ ')
        if kw in ('while', 'until') and re.search(r'\}\s*$', live[max(0, m.start() - 40):m.start()]):
            continue   # do { } while tail: the do loop carries it
        if lg == 'py':
            head = m.group(2)
        elif m.group(0).rstrip().endswith('('):
            j, d = m.end(), 1
            while j < len(live) and d:
                d += {'(': 1, ')': -1}.get(live[j], 0)
                j += 1
            head = live[m.end():j - 1]
        else:
            k = re.search(r'\}\s*(while|until)\s*\(([^\n]*)\)', live[m.end():m.end() + 6000])
            head = k.group(2) if k else ''
        body = live[m.end():m.end() + 2500]
        if kw.lower() in ('foreach', 'foreach-object', '%', 'map', 'filter', 'reduce', 'some', 'every') or \
          (lg == 'py' and kw == 'for') or (kw == 'for' and re.search(r'\b(of|in)\b', head) and ';' not in head):
            bound = 'collection'
        elif kw == 'for' and ';' in head:
            bound = 'counter' if re.search(CMP, head) else ''
        elif re.search(CMP, head):
            bound = 'condition'
        elif re.search(r'^\s*\$?\w+\.(?:Count|length)\s*$|^\s*\w+\s*$', head) and not re.search(r'^\s*\$?(true|True|1)\s*$', head):
            bound = 'drain' if re.search(r'Count|length|queue|stack|todo|work|^\s*\w*q\w*\s*$', head) else ''
        else:
            bound = ''
        if not bound and re.search(r'\b(if|elif|elseif)\b[^\n]*' + LIMIT + r'.{0,700}?\b(break|throw|return|raise|exit)\b', body, re.S):
            bound = 'guarded exit'
        if not bound and re.search(r'Split-Path|\.[Pp]arent\b|dirname|rsplit|(\w+)\s*=\s*\w+\[\s*\$?\1\s*\]|\w+\[\w+\[-1\]\]', body[:600] + head):
            bound = 'walk'
        if not bound and re.search(r'\.pop\(|\.shift\(|Dequeue|\+\+|\+=\s*1\b', raw[m.end():m.end() + 600]):
            bound = 'drain / counter'
        loops.append((kw, bound, at(m.start()), raw[m.start():m.start() + 160]))
    if fname and lg in ('ps1', 'py', 'js') and re.search(r'(?<![\w-])' + re.escape(fname) + r'\s*[\s(]', live.split('\n', 1)[-1]):
        loops.append(('recursion', 'structural', ln, fname))
    for m in CRON.finditer(raw):
        mm = re.match(r'\*/(\d+)', m.group(1))
        cid = p.part(f'{src}~timer', f'cron {m.group(1)}', 'timer', at(m.start()), m.group(1))
        p.ref('edge', cid, src, 'triggers', f'cron {m.group(1)}', '')
        p.ref('edge', cid, cid, 'loop', f'every {mm.group(1)} min' if mm else m.group(1), f'every {mm.group(1)} min' if mm else m.group(1))
    m = re.search(r'-IfDue\b|\beveryDays\b|IntervalHours\b|IdleHours\b', live)
    if m:
        cid = p.part(f'{src}~timer', m.group(0), 'timer', at(m.start()), raw[max(0, m.start() - 40):m.end() + 120])
        p.ref('edge', cid, src, 'triggers', m.group(0), '')
        p.ref('edge', cid, cid, 'loop', 'interval: ' + m.group(0).strip('-'), 'interval')
    if loops:
        free = [x for x in loops if not x[1]]
        lab = ', '.join(sorted({x[0] for x in loops}))
        cid = p.part(f'{src}~retry', f'loop: {lab}' + (' (no bound)' if free else ''), 'retry', (free or loops)[0][2],
           '; '.join(f'{k} [{b or "NO BOUND"}] :{l} {short(t, 60)}' for k, b, l, t in loops[:6]))
        p.ref('edge', src, cid, 'has', lab, '')
        b = '' if free else ', '.join(sorted({x[1] for x in loops}))
        p.ref('edge', cid, cid, 'loop', b or 'no bound', b)
        if free:
            p.ref('nobound', cid, f'{p.f}:{free[0][2]}', short(free[0][3], 80))

def doc_control(p, src, text, ln):
    """Control-flow points a doc step states: loops (repeat / rounds / retry, with their bound), schedules, waits, humans ..."""
    for kind, rx in DOC_CF:
        m = rx.search(text)
        if m:
            cid = p.part(f'{src}~{kind}', short(m.group(0), 28), kind, ln + text.count('\n', 0, m.start()), text[max(0, m.start() - 60):m.end() + 140])
            p.ref('edge', *((cid, src, 'triggers') if kind in ('human', 'event') else (src, cid, 'has')), short(m.group(0), 40), '')
    m = re.search(r'every\s+\d+\s*(?:min\w*|h\w*|days?)\b|every\s+`[\w.]+(?:Minutes|Min|Hours|Seconds|Sec|Days)`|\b(?:weekly|daily|hourly)\b|\bcron\b[^.\n]*\d', text, re.I)   # a number or the setting that holds it
    if m:
        b = doc_bound(text[m.start():m.end() + 40]) or short(m.group(0), 30)
        cid = p.part(f'{src}~timer', short(m.group(0), 40), 'timer', ln + text.count('\n', 0, m.start()), text[max(0, m.start() - 60):m.end() + 140])   # 40: a setting name stays whole
        p.ref('edge', cid, src, 'triggers', short(m.group(0), 40), '')
        p.ref('edge', src, cid, 'has', 'arms ' + short(m.group(0), 30), '')
        p.ref('edge', cid, cid, 'loop', b, b)
    m = DOC_LOOP.search(text)
    if m:
        b = doc_bound(text[max(0, m.start() - 160):m.end() + 200])
        cid = p.part(f'{src}~retry', short(m.group(0), 20) + (f' ({b})' if b else ' (no bound)'), 'retry', ln + text.count('\n', 0, m.start()),
           text[max(0, m.start() - 60):m.end() + 160])
        p.ref('edge', src, cid, 'has', short(m.group(0), 40), '')
        p.ref('edge', cid, cid, 'loop', b or 'no bound', b)
        if not b and re.search(r'(?i)\b(?:repeat\w*|loop\w*)\b[^.\n]{0,80}\buntil\b', text):
            p.ref('nobound', cid, f'{p.f}:{ln + text.count(chr(10), 0, m.start())}', short(text[max(0, m.start() - 40):m.end() + 60], 80))

def scan(p, src, text, ln, code, aliases, mask=None):
    """Refs in one block of text owned by part src: commands, external CLIs, state, config, names, outcomes."""
    base = osp.basename(p.f)
    spans = [(0, text)] if code else [(m.start(1), m.group(1)) for m in re.finditer(r'`([^`]+)`', text)]
    for off, t in spans:
        def at(m):
            pos = off + m.start()
            line = text[text.rfind('\n', 0, pos) + 1:pos]
            if mask is not None:
                return ln + text.count('\n', 0, pos), bool(code and pos < len(mask) and mask[pos] != text[pos])
            return ln + text.count('\n', 0, pos), bool(code and re.search(r'(^|\s)(#|//|\*)', line))
        for m in CMD.finditer(t):
            p.ref('cmd', src, m.group(1), m.group(2), m.group(3) or '', *at(m))
        for m in ALIAS_CALL.finditer(t):
            key = m.group(1) or m.group(2) or m.group(3)
            b = aliases.get(key) or ('kc:' + key if m.group(1) else None)
            if b:
                p.ref('cmd', src, b, m.group(4), m.group(5) or '', *at(m))
        for rx in EXT:
            for m in rx.finditer(t):
                if m.group(1) in GIT_VERBS and not at(m)[1]:
                    p.ref('edge', src, '@ext/git ' + m.group(1), 'calls', f'{base}:{at(m)[0]}', '')
        for m in TOOLS.finditer(t):
            if at(m)[1]:
                continue   # a CLI named in a message / comment is no call
            tool = m.group(1) or m.group(3) or m.group(5) or m.group(7)
            verb = m.group(2) or (m.group(4) if code else '') or m.group(6) or ''
            p.ref('edge', src, '@ext/' + (tool + ' ' + verb).strip(), 'calls', f'{base}:{at(m)[0]}', '')
        for m in re.finditer(r'[\'"`]([a-zA-Z]\w*(?:\.[\w<>-]+)+)[\'"`]|Get-KitSetting\s+[\'"]?([\w.]+)', t if code else '`' + t + '`'):
            p.ref('cfg', src, m.group(1) or m.group(2), at(m)[0])
    for m in STATE.finditer(text):
        p.ref('state', src, m.group(1), 'w' if WRITE.search(text[m.start():m.start() + 240]) else 'r', ln + text.count('\n', 0, m.start()))
    for m in JSONF.finditer(text):
        seg = text[max(0, m.start() - 80):m.end() + 80]
        p.ref('edge', *((src, '@file/' + m.group(1), 'writes') if WRITE.search(seg) else ('@file/' + m.group(1), src, 'reads')),
         f'{base}:{ln + text.count(chr(10), 0, m.start())}', '')
    toks, n, last = {}, ln, 0
    for m in re.finditer(r'(?<![\w$.-])/?[A-Za-z_][\w-]*', text):
        n += text.count('\n', last, m.start())
        last = m.start()
        toks.setdefault(m.group(0), n)
    p.ref('tok', src, sorted(toks.items()), ln)
    for m in re.finditer(r'(?<![\w/.-])((?:[\w-]+/)*[\w.-]+\.md)\b', text):
        p.ref('mdfile', src, m.group(1), ln + text.count('\n', 0, m.start()))
    if code:
        for m in re.finditer(r'\b(bossy|crafty|pokey|envy|phoney)\s+(?:steps?\s+)?([A-Z]{1,3}\d+[a-z]?|\d+)\b', text):
            p.ref('step', src, m.group(1), m.group(2), ln + text.count('\n', 0, m.start()))

def spans_of(lines, lg):
    """Compute function/block line spans (start, end, name) in source lines for language lg."""
    out = []
    if lg == 'py':
        for i, l in enumerate(lines):
            m = re.match(r'(\s*)(?:async\s+)?def\s+(\w+)', l)
            if m:
                ind, j = len(m.group(1)), i + 1
                while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > ind):
                    j += 1
                out.append((i, j - 1, m.group(2)))
        return out
    rx = FN.get(lg)
    for i, l in enumerate(lines if rx else []):
        m = rx.match(l)
        if not m:
            continue
        depth, seen, j = 0, False, i
        while j < len(lines):
            s = (PS_STR if lg == 'ps1' else STR).sub('""', lines[j])
            s = s.split('#')[0] if lg == 'ps1' else JS_RX.sub('', s)
            for ch in s:
                if ch == '{':
                    depth, seen = depth + 1, True
                elif ch == '}':
                    depth -= 1
            if (seen and depth <= 0) or (not seen and j == i and '=>' in l):
                break
            j += 1
        out.append((i, min(j, len(lines) - 1), next(g for g in m.groups() if g)))
    return out

# ---- parse: parts per file kind
def parse_code(p, f, text):
    """Extract flow graph parts and references from source file f into parser collector p."""
    lg, base = lang(f), osp.basename(f)
    if re.match(r'kitlib/bossy/kitbag_\w+\.py$', f):   # a plugin's commands run as kitbag.py <verb>
        base = 'kitbag.py'
    elif re.match(r'kitlib/crafty/adapters/\w+\.py$', f):   # adapters/*.py register devtools.py verbs
        base = 'devtools.py'
    lines = text.split('\n')
    live = strip_code(text, lg).split('\n')
    tlive = strip_code(text, lg, keep_tpl=True).split('\n') if lg == 'js' else live
    sp = spans_of(lines, lg)
    own = [None] * len(lines)
    for a, b, name in sorted(sp, key=lambda x: x[1] - x[0], reverse=True):
        pid = p.part(f'{f}#{name}', name + ('()' if lg != 'ps1' else ''), 'fn', a + 1, lines[a].strip(), b + 1)
        for i in range(a, b + 1):
            own[i] = pid
    aliases = {}
    for m in re.finditer(r'(?:const\s+(\w+)\s*=|\$(\w+)\s*=)\s*[^\n;]*?[\\/]([\w-]+\.(?:ps1|py|mjs))', text):
        aliases[m.group(1) or m.group(2)] = m.group(3)
    consts = {m.group(1): m.group(2) for m in re.finditer(r'const\s+(\w+)\s*=.*?(\d+)\s*$', text, re.M)}
    # commands: dispatch lines (verb -> function) + its sub-verbs
    impl = {}
    for i, l in enumerate(lines):
        m = re.search(r"^\s*'([\w-]+)'\s*\{\s*(?:try\s*\{\s*)?Invoke-KitVerb\s+([\w-]+)|__verb -eq '([\w-]+)'\)\s*\{\s*Invoke-KitVerb\s+([\w-]+)|"
           r"\bcmd\s*==\s*'([\w-]+)'\s*:|'([\w-]+)':\s*lambda[^:]*:\s*(\w+)\(", l)
        if m:
            verb = m.group(1) or m.group(3) or m.group(5) or m.group(6)
            fn = m.group(2) or m.group(4) or m.group(7)
            if not fn and i + 1 < len(lines):
                fn = next((x for x in re.findall(r'(\w+)\(', lines[i + 1]) if x not in ('exit', 'print', 'len', 'str', 'int')), None)
            pre = (own[i].split('#')[-1].replace('_main', '').replace('cmd_', '') + ' ') if m.group(6) and own[i] else ''
            cid = p.part(f'{f}#>{pre}{verb}', f'{base} {pre}{verb}', 'cmd', i + 1, l.strip())
            if fn:
                p.ref('impl', cid, fn, i + 1)
                impl[fn] = (cid, f'{base} {pre}{verb}')
        m = re.search(r"\$_\s+-in\s+((?:'[\w-]+'\s*,?\s*)+)\}\s*\{\s*Invoke-KitVerb\s+([\w-]+)|choices=\[([^\]]+)\]", l)
        for v in re.findall(r"'([\w-]+)'", (m.group(1) or m.group(3)) if m else ''):
            cid = p.part(f'{f}#>{v}', f'{base} {v}', 'cmd', i + 1, l.strip())
            if m.group(2):
                p.ref('impl', cid, m.group(2), i + 1)
                impl.setdefault(m.group(2), (f, base))
        m = re.search(r'Invoke-KitVerb\s+([\w-]+)\s+@\(\$\w*[aA]rgs\)', l)   # args passed on (envy: $__envyArgs): the function's verbs are the script's
        if m:
            impl[m.group(1)] = (f, base)
        m = re.search(r"\bVERBS\['([\w-]+)'\]\s*=\s*([a-z_]\w*)", l) if lg == 'py' else None   # a plugin's register(): dt.VERBS['v'] = fn
        if m:
            cid = p.part(f'{f}#>{m.group(1)}', f'{base} {m.group(1)}', 'cmd', i + 1, l.strip())
            p.ref('impl', cid, m.group(2), i + 1)
            impl.setdefault(m.group(2), (cid, f'{base} {m.group(1)}'))
        m = re.match(r"\s*(COMMANDS|[A-Z_]*VERBS)\s*=\s*\{", l) if lg == 'py' else None   # verb tables: COMMANDS (verb: fn)
        tbl = ''
        for j in range(i, min(len(lines), i + 12)) if m else ():
            tbl += live[j] + '\n'
            if tbl.count('{') <= tbl.count('}'):
                break
        for v, fn in re.findall(r"'([\w -]+)':\s*([a-z_]\w*)\s*(?=[,}])", '\n'.join(lines[i:i + tbl.count('\n')]) if m else ''):
            if not any(nm == fn for _, _, nm in sp):
                continue
            cid = p.part(f'{f}#>{v}', f'{base} {v}', 'cmd', i + 1, l.strip())
            p.ref('impl', cid, fn, i + 1)
            impl.setdefault(fn, (cid, f'{base} {v}'))
        # an entry's VERBS table entries 'verb': 'pkg.mod:fn' / verb='pkg.mod:fn' (bossy.py, crafty.py, ...): the verb runs fn
        for q, kw, mod, fn in re.findall(r"(?:'([\w-]+)'\s*:\s*|\b([a-z_]\w*)=)'([\w.]+):([a-z_]\w*)'", l) if lg == 'py' else ():
            v = q or kw
            cid = p.part(f'{f}#>{v}', f'{base} {v}', 'cmd', i + 1, l.strip())
            p.ref('impl', cid, f"kitlib/{mod.replace('.', '/')}.py:{fn}", i + 1)
            impl.setdefault(fn, (cid, f'{base} {v}'))
        if lg == 'py' and re.match(r"\s*VERBS\s*=\s*\{\s*\w+\s*:.*\bfor\s+\w+\s+in\s*\(", l):   # VERBS = {v: X for v in ('a', ...)}: verbs only
            tup = '\n'.join(lines[i:i + 6])
            for v in re.findall(r"'([\w-]+)'", tup[tup.index('in', tup.index('for')):tup.index(')')]):
                p.part(f'{f}#>{v}', f'{base} {v}', 'cmd', i + 1, l.strip())
    # parse switch dispatch cases in shell/script dispatchers (for legacy graph extraction)
    for i, l in enumerate(lines):
        if lg != 'ps1' or not re.match(r'\s*switch\s*\(\s*\$__verb\s*\)\s*\{', l):
            continue
        cases = []
        for j in range(i + 1, len(lines)):
            mm = re.match(r"^(\s*)(?:'([\w-]+)'|\{\s*\$_\s+-in\s+((?:'[\w-]+'\s*,?\s*)+)\})\s*\{", lines[j])
            if mm and (not cases or len(mm.group(1)) == cases[0][1]):
                cases.append((j, len(mm.group(1)), [mm.group(2)] if mm.group(2) else re.findall(r"'([\w-]+)'", mm.group(3))))
            elif re.match(r'\s*default\s*\{', lines[j]) and (not cases or len(lines[j]) - len(lines[j].lstrip()) == cases[0][1]) or len(lines[j]) - len(lines[j].lstrip()) <= len(l) - len(l.lstrip()) and lines[j].strip() == '}':
                cases.append((j, -1, []))
                break
        for (j, _, vs), (nxt, _, _) in zip(cases, cases[1:]):
            fn = re.search(r'Invoke-KitVerb\s+(Invoke-[\w-]+)', '\n'.join(live[j:nxt]))
            for v in vs:
                if v.startswith('-') or v == 'help':
                    continue
                cid = p.part(f'{f}#>{v}', f'{base} {v}', 'cmd', j + 1, lines[j].strip())
                if fn:
                    p.ref('impl', cid, fn.group(1), j + 1)
                    impl.setdefault(fn.group(1), (cid, f'{base} {v}'))
    for a, b, name in sp:
        if name not in impl:
            continue
        cid, label = impl[name]
        vs = re.search(r"ValidateSet\(([^)]*)\)\]\s*\[string\]\s*\$(?:%s)\b" % '|'.join(SUBVAR), '\n'.join(lines[a:a + 6]))
        for sv in re.findall(r"'([\w-]+)'", vs.group(1) if vs else ''):
            sid = p.part(f'{f}#>{label.split(" ", 1)[-1] if label != base else ""} {sv}'.replace('> ', '>'), f'{label} {sv}', 'cmd', a + 1, lines[a].strip()[:200])
            p.ref('edge', sid, f'{f}#{name}', 'impl', f'{base}:{a + 1}', '')
            if cid != f:
                p.ref('edge', cid, sid, 'next', 'sub-verb', '')
        for i in range(a, b + 1):
            m = re.search(r"\$(?:%s)\s+-(?:c?eq|in)\s+'([\w-]+)'(?:\s*,\s*'([\w-]+)')*|^\s*'([\w-]+)'\s*(?:,\s*'[\w-]+'\s*)*\{" % '|'.join(SUBVAR), lines[i])
            if m and (m.group(1) or (m.group(3) and any(re.search(r'switch\s*\(\s*\$(?:%s)\s*\)' % '|'.join(SUBVAR), lines[j]) for j in range(max(a, i - 400), i)))):
                sv = m.group(1) or m.group(3)
                sid = p.part(f'{f}#>{label.split(" ", 1)[-1] if label != base else ""} {sv}'.replace('> ', '>'), f'{label} {sv}', 'cmd', i + 1, lines[i].strip())
                p.ref('edge', sid, f'{f}#{name}', 'impl', f'{base}:{i + 1}', '')
                if cid != f:
                    p.ref('edge', cid, sid, 'next', 'sub-verb', '')
    # decisions: comparisons, switches (outcome per case), enums
    ekeys = set(re.findall(r"(\w+):\s*\{\s*type:\s*'string',\s*enum:", text))
    for i, l in enumerate(lines):
        src = own[i] or f
        for m in re.finditer(r"([\w$.\]\[]+?)\s*(?:===?|!==?|-c?eq|-ne|==|!=)\s*'([^'\n]{1,24})'", l):
            if live[i][m.start():m.start() + 1] in (' ', ''):
                continue   # inside a comment or a string
            subj, val = m.group(1).lstrip('$').split('.')[-1].strip('[]'), m.group(2)
            if subj in SUBVAR + ('__verb', 'cmd') or not re.match(r'^[\w \[\]-]{1,24}$', val) or not (
              subj in ekeys or re.match(r'^[A-Z][A-Z_ ]+$', val) or subj.lower() in DSUBJ):
                continue
            decision(p, f, src, subj, val, lines, i, base)
        m = re.match(r'\s*switch\s*(?:-\w+\s*)*\(\s*\$([\w.]+)\s*\)', live[i])
        if m and m.group(1).split('.')[-1] not in SUBVAR + ('__verb',):
            ind = None
            for j in range(i + 1, min(len(lines), i + 200)):
                mm = re.match(r"^(\s*)'([^']+)'\s*\{", lines[j])
                if mm and (ind is None or len(mm.group(1)) == ind) and re.match(r'^[\w -]{1,24}$', mm.group(2)):
                    ind = len(mm.group(1))
                    decision(p, f, own[i] or f, m.group(1).split('.')[-1], mm.group(2), lines, j, base)
                elif ind is not None and lines[j].strip() == '}' and len(lines[j]) - len(lines[j].lstrip()) < ind:
                    break
    for m in re.finditer(r"(\w+):\s*\{\s*type:\s*'string',\s*enum:\s*\[([^\]]+)\]", text):
        did = f'{f}#?{m.group(1)}'
        p.part(did, m.group(1) + ' ?', 'decision', text.count('\n', 0, m.start()) + 1, m.group(0))
        p.ref('enum', did, re.findall(r"'([^']+)'", m.group(2)))
    # workflows: phases, slash entry, agent() calls + loops, exit
    if f.startswith('workflows/') and not BUNDLE_SRC.match(f):   # a source module: its bundle holds the phases
        name = base.rsplit('.', 1)[0]
        wd = re.search(r"whenToUse:\s*'((?:[^'\\]|\\.)*)'", text)
        slash = p.part(f'{f}#/{name}', '/' + name, 'slash', 1, wd.group(1) if wd else '')
        p.ref('edge', slash, f, 'runs', 'top-level code', '')
        phases = re.findall(r"\{\s*title:\s*'([^']+)',\s*detail:\s*'((?:[^'\\]|\\.)*)'", text)
        prev = slash
        for t, d in phases:
            pid = p.part(f'{f}#phase:{t}', t, 'phase', 1, d)
            p.ref('edge', prev, pid, 'next', 'then', '')
            prev = pid
        ex = p.part(f'{f}#exit', 'return report', 'exit', len(lines), 'the workflow returns its report to the coordinator')
        p.ref('edge', prev, ex, 'next', 'done', '')
        calls, last_phase = [], None
        for m in re.finditer(r"\bphase\('(\w+)'\)|\bawait\s+agent\(", text):
            if m.group(1):
                last_phase = m.group(1)
                continue
            ln = text.count('\n', 0, m.start()) + 1
            end = text.find('})', text.find('label', m.start()))
            reg = text[m.start():end if end > 0 else m.start() + 3000]
            lab = re.search(r"label(?::\s*[`']([\w-]+))?", reg)
            cname = (lab.group(1) if lab and lab.group(1) else f'agent@{ln}').rstrip('-:')
            ph = re.search(r"phase:\s*'(\w+)'", reg)
            cid = p.part(f'{f}#call:{cname}', 'agent ' + cname, 'call', ln, reg[:400])
            p.ref('edge', own[ln - 1] or f, cid, 'calls', f'{base}:{ln}', '')
            phn = ph.group(1) if ph else last_phase
            if phn:
                p.ref('edge', f'{f}#phase:{phn}', cid, 'runs', f'phase {phn}', '')
            at = re.search(r"agentType:\s*'([\w-]+)'", reg)
            if at:
                p.ref('edge', cid, f'agents/{at.group(1)}.md', 'spawns', f'agentType {at.group(1)}', '')
            pf = re.match(r'await\s+agent\(\s*(\w+)\(', reg)
            if pf:
                p.ref('fn', cid, [pf.group(1)], ln)
            scan(p, cid, reg, ln, True, aliases)
            back = '\n'.join(lines[max(0, ln - 7):ln])
            lm = re.search(r'for\s*\(let\s+\w+\s*=\s*0;\s*\w+\s*<\s*([\w.]+)', back)
            if lm:
                b = consts.get(lm.group(1), lm.group(1))
                p.ref('edge', cid, cid, 'loop', f'repeat, max {b}', f'max {b}')
            if re.search(r'retry|retest|strong|resume|again', cname) and calls:
                p.ref('edge', cid, calls[-1], 'loop', cname, '')
            calls.append(cid)
    # per-line refs, then control flow per part
    blocks = defaultdict(list)
    for i, l in enumerate(lines):
        blocks[own[i] or f].append((i + 1, l))
    for src, bl in blocks.items():
        t = '\n'.join(l for _, l in bl)
        scan(p, src, t, bl[0][0], True, aliases, '\n'.join(tlive[n - 1] for n, _ in bl))
        p.ref('fn', src, sorted(set(re.findall(r'([A-Za-z_][\w-]*)\s*\(' if lg != 'ps1' else r'(?<![\w$.-])([A-Za-z_][\w-]*)', t))), bl[0][0])
        if src != f:
            code_control(p, src, t, '\n'.join(live[n - 1] for n, _ in bl), bl[0][0], lg, src.split('#')[-1] if '#' in src else '', [n for n, _ in bl])

def decision(p, f, src, subj, val, lines, i, base):
    """Record a parsed config/policy decision edge onto flow parser p."""
    did = f'{f}#?{subj}'
    if not any(x[0] == did for x in p.parts):
        p.part(did, subj + ' ?', 'decision', i + 1, lines[i].strip())
        p.ref('edge', src, did, 'calls', f'{base}:{i + 1} decides on {subj}', '')
    near = '\n'.join(lines[i:i + 8])
    lab = re.search(r"label:\s*[`']([\w-]+)", near)
    if lab:
        p.ref('edge', did, f'{f}#call:{lab.group(1).rstrip("-:")}', 'branch', f'= {val}', '')
        return
    p.ref('branch', did, val, near[:500], i + 1)

def parse_md(p, f, text):
    """Extract workflow/skill markdown sections, rules, steps, and decision links into parser p."""
    sec, cur, prev_step, buf, intable, tdec, fence = f, f, None, defaultdict(list), False, None, False
    cbuf, lines = defaultdict(list), text.split('\n')
    aliases = {m.group(1): m.group(2) for m in re.finditer(r"\$(\w+)\s*=\s*'[^'\n]*?([\w-]+\.(?:ps1|py|mjs))'", text)}
    for i, l in enumerate(lines):
        ln = i + 1
        if l.startswith('```'):
            fence = False if fence else ('skip' if 'mermaid' in l else True)
            continue
        im = re.match(r'^@([\w./-]+\.md)\s*$', l)
        if im:
            p.ref('edge', f, im.group(1), 'loads', 'import', '')
        if fence == 'skip':
            continue
        h = re.match(r'^(#{1,3})\s+(.+)', l) if not fence else None
        if h:
            p.ref('edge', sec, f'{f}#§{short(h.group(2), 40)}', 'next', 'then' if sec != f else 'first', '')
            sec = cur = p.part(f'{f}#§{short(h.group(2), 40)}', short(h.group(2), 40), 'section', ln, h.group(2))
            prev_step, intable = None, False
            continue
        st = re.match(r'^\s{0,2}(?:[-*]\s+)?\**([A-Z]{1,3}\d+[a-z]?)\.\**\s+(.*)|^(\d+)\.\s+(.*)', l)
        row = re.match(r'^\|\s*\**([A-Z]{1,3}\d+[a-z]?)\**\s*\|(.*)', l)
        if l.startswith('|') and not intable and i + 1 < len(lines) and re.match(r'^\|[\s:|-]+\|?$', lines[i + 1]):
            intable, tdec = True, None
            continue
        if not l.startswith('|'):
            intable = False
        if row:
            cells = [c.strip() for c in row.group(2).strip().strip('|').split('|')]
            if not tdec:
                tdec = p.part(f'{sec}?', short(sec.split('#§')[-1], 30) + ' ?', 'decision', ln, 'first matching row wins')
                p.ref('edge', sec, tdec, 'next', 'which row?', '')
            cur = p.part(f'{f}#{row.group(1)}', f'{row.group(1)} {short(cells[0], 34)}', 'row', ln, ' | '.join(cells))
            p.ref('edge', tdec, cur, 'branch', short(cells[0], 60), '')
            buf[cur].append((ln, ' '.join(cells[1:]) + ' ' + cells[0]))
            continue
        fs = re.search(r'#\s+(\d+[a-z]?)\.\s+(\S.*)$', l) if fence else None
        if fs:
            st = re.match(r'(?P<a>)?(?P<b>)?(\d+[a-z]?)\.\s+(.*)', fs.group(1) + '. ' + fs.group(2))
        if st and (not fence or fs):
            sid = st.group(1) or (short(sec.split('#§')[-1], 18) + '/' + st.group(3))
            cur = p.part(f'{f}#{sid}', f'{st.group(1) or st.group(3)}. {short(st.group(2) or st.group(4), 34)}', 'step', ln, st.group(2) or st.group(4))
            if prev_step:
                p.ref('edge', prev_step, cur, 'next', 'then', '')
            else:
                p.ref('edge', sec, cur, 'next', 'first', '')
            prev_step = cur
        elif not l.strip() and not fence:
            cur = sec
        (cbuf if fence else buf)[cur].append((ln, l))
    for src, bl in cbuf.items():
        scan(p, src, '\n'.join(l for _, l in bl), bl[0][0], True, aliases)
    for src, bl in buf.items():
        t = '\n'.join(l for _, l in bl)
        scan(p, src, t, bl[0][0], False, {})
        doc_control(p, src, t, bl[0][0]) if src != f else None
        for m in re.finditer(r'\b([\w-]+)(?: SKILL\.md)?\s+(?:steps?\s+(\d+|[A-Z]{1,3}\d+[a-z]?)|([A-Z]{1,3}\d+[a-z]?))\b', t):
            p.ref('step', src, m.group(1), m.group(2) or m.group(3), bl[0][0])
        for m in re.finditer(r'(?<![\w#-])([A-Z]{1,3}\d{1,2}[a-z]?)(?![\w-])', t):
            p.ref('step', src, '', m.group(1), bl[0][0])
        arrows = [a for a in re.split(r'\s[·;]\s|\.\s(?=[A-Z])|\n', t) if re.search(r'->|→', a)]
        for a in arrows:
            left, right = re.split(r'\s*(?:->|→)\s*', a, maxsplit=1)
            p.ref('arrow', src, short(left.split(':')[-1], 50), right[:300], bl[0][0], len(arrows))

def parse_json(p, f, text):
    """Extract adapter/manifest/config references from JSON file f into parser p."""
    try:
        d = json.loads(text)
    except ValueError:
        return
    if '.example.' in f and isinstance(d.get('_paths'), dict):
        for sect in ('runtime', 'durable'):
            for k, v in (d['_paths'].get(sect) or {}).items():
                p.part(f'@state/{k}', k, 'state', 1, f'{sect}: {v}')
    if osp.basename(f) == 'settings.json':
        for ev, bl in (d.get('hooks') or {}).items():
            for b in bl:
                eid = p.part(f'{f}#{ev}{" " + b["matcher"] if b.get("matcher") else ""}', ev + (f' ({b["matcher"]})' if b.get('matcher') else ''),
                   'event', 1, 'Claude Code runs these hooks on ' + ev)
                for h in b.get('hooks', []):
                    scan(p, eid, ' '.join([h.get('command', '')] + list(h.get('args', []))).replace('/', ' / '), 1, True, {})
                    scan(p, eid, ' '.join([h.get('command', '')] + [osp.basename(x) for x in h.get('args', [])]), 1, True, {})
    elif '.example.' in f:
        def walk(o, pre, depth):
            for k, v in o.items():
                if k.startswith('_') or k.startswith('<'):
                    continue
                key = pre + k
                p.part(f'@config/{key}', key, 'config', 1, json.dumps(v)[:200] if not isinstance(v, dict) else (v.get('_readme') or 'keys: ' + ', '.join(x for x in v if not x.startswith('_'))))
                if isinstance(v, dict) and depth < 2:
                    walk(v, key + '.', depth + 1)
        walk(d, '', 0)

def parse(f, text):
    """Dispatch flow graph extraction for file f based on extension and kind."""
    p = P(f)
    lg = lang(f)
    if f.startswith('.githooks/'):
        ev = {'pre-commit': 'git commit', 'pre-push': 'git push', 'post-merge': 'git pull / merge'}.get(osp.basename(f), 'git hook')
        eid = p.part(f'{f}#{ev}', ev, 'event', 1, f'git runs {f} (core.hooksPath)')
        scan(p, eid, text, 1, True, {})
    elif lg in ('ps1', 'py', 'js', 'sh'):
        parse_code(p, f, text)
    elif lg == 'md':
        parse_md(p, f, text)
    elif lg == 'json':
        parse_json(p, f, text)
    return {'parts': p.parts, 'refs': p.refs}

# ---- link: the model, edges, issues
def read_parses(path):
    """({file: {h, p}}, room) of the parse cache: line 1 = every file, each later line = the files changed since (null: gone). room: the bytes of
    changes it still takes before the next write is whole (half of line 1); 0 = none, damaged or another parser's."""
    try:
        with open(path, encoding='utf-8') as fh:
            head, rest = fh.readline(), fh.read()
        base = json.loads(head)
        if base.get('v') != PARSER_KEY:
            return {}, 0
        files = base['files']
        for ln in rest.splitlines():
            d = json.loads(ln)
            if d['v'] == PARSER_KEY:   # an older kit's process appended it: its parses are not ours
                files.update(d['files'])
        return {f: v for f, v in files.items() if v}, len(head) // 2 - len(rest)
    except (OSError, ValueError, KeyError, AttributeError):
        return {}, 0

def write_parses(path, files, changed, room):
    """Add the changed files as one line (a pull changes a few of 450 files, the whole cache is 16 MB), or write all when they do not fit in room."""
    add = json.dumps({'v': PARSER_KEY, 'files': changed}, separators=(',', ':')) + '\n'
    try:
        if len(add) > room:
            jsonio.write_atomic(path, json.dumps({'v': PARSER_KEY, 'files': files}, separators=(',', ':')) + '\n')
        else:
            with open(path, 'ab') as fh:
                fh.write(add.encode('utf-8'))
    except OSError:
        pass

def model(k, problems, cache_path=None, write=True):
    """The page data: files, nodes, edges (with back-edge / loop flags), cycles, issues."""
    cache, room = read_parses(cache_path) if cache_path else ({}, 0)
    parsed, changed = {}, {}
    for f in k.files:
        t = k.texts.get(f, '')
        if f.endswith('.md'):   # raw file (k.texts expands @imports)
            try:
                with open(osp.join(k.dir, f), encoding='utf-8', errors='replace') as fh:
                    t = fh.read().replace('\r\n', '\n')
            except OSError:
                pass
        h = hashlib.sha1(t.encode('utf-8', 'replace')).hexdigest()
        c = cache.get(f)
        if not c or c['h'] != h:
            c = cache[f] = changed[f] = {'h': h, 'p': parse(f, t)}
        parsed[f] = c['p']
    changed.update({f: None for f in cache if f not in parsed})
    if cache_path and changed and write:
        write_parses(cache_path, {f: cache[f] for f in parsed}, changed, room)
    return link(k, parsed, problems)

def fkind(f):
    b = osp.basename(f)
    return ('skill' if b == 'SKILL.md' else 'agent' if f.startswith('agents/') else 'workflow' if f.startswith('workflows/') and not BUNDLE_SRC.match(f) else
      'script' if f.endswith(CODE) or f.startswith('.githooks/') else 'doc')

def link(k, parsed, problems):
    """Link parsed per-file nodes/edges into global kit flow graph and detect unresolved refs."""
    N, E, issues = {}, {}, []

    def node(i, label, kind, f, ln=0, d='', end=0):
        if i not in N:
            N[i] = [i, label, kind, f, ln, d, end]
        return i

    for f in k.files:
        lab = f.split('/')[1] if fkind(f) == 'skill' else osp.basename(f)
        node(f, lab, 'file', f, 1, '')
        for pid, label, kind, ln, d, *end in parsed[f]['parts']:
            node(pid, label, kind, f, ln, d, (end or [0])[0])
    node('@session', 'every session', 'event', '(events)', 0, 'the harness loads CLAUDE.md (+ imports) and the always-on rules')
    PSEUDO = {'ext': '(external CLIs)', 'file': '(shared files)', 'outcome': '(outcomes)', 'state': '(state)', 'config': '(config)'}

    def ensure(i):
        if i in N:
            return True
        m = re.match(r'@(\w+)/(.+)$', i)
        if m and m.group(1) in ('ext', 'file', 'outcome'):
            node(i, m.group(2), {'file': 'state'}.get(m.group(1), m.group(1)), PSEUDO[m.group(1)], 0, '')
            return True
        return False

    def edge(a, b, kind, label='', bound=''):
        if a and b and ensure(a) and ensure(b) and (a != b or kind == 'loop'):
            key = (a, b, kind)
            if key not in E:
                E[key] = [a, b, kind, (label or '')[:140], bound or '']

    fns = defaultdict(list)
    cmds = defaultdict(dict)
    steps = defaultdict(dict)
    for i, n in N.items():
        if n[2] == 'fn':
            fns[n[1].rstrip('()')].append(i)
        elif n[2] == 'cmd':
            parts = n[1].split(' ', 1)
            cmds[parts[0]][parts[1] if len(parts) > 1 else ''] = i
        elif n[2] in ('step', 'row'):
            steps[n[3]].setdefault(i.split('#', 1)[1].split('/')[-1], i)
    kc = {}   # $KitConf script-path variables: none since the Python port (branch_target keeps its kc: lookups)
    skills = {s: f'skills/{s}/SKILL.md' for s in k.skills}
    agents = dict(k.agents)
    wfs = {'/' + w: f'{p}#/{w}' for w, p in k.workflows.items()}
    cfg = {n[1] for n in N.values() if n[2] == 'config'}
    states = {n[1] for n in N.values() if n[2] == 'state' and n[0].startswith('@state/')} | {'runtime'}

    def resolve_fn(name, f):
        if ':' in name:   # 'kitlib/x/lib/y.py:fn' (an entry's VERBS table): that module's fn
            mod, name = name.rsplit(':', 1)
            hit = [x for x in fns.get(name, []) if x.startswith(mod + '#')]
            if hit:
                return hit[0]
        c = fns.get(name, [])
        same = [x for x in c if x.startswith(f + '#')]
        c = [x for x in c if lang(x.split('#')[0]) == lang(f) or (lang(f) == 'md' and lang(x.split('#')[0]) == 'py')]
        return (same or (c if len(c) == 1 else []) or [None])[0]

    def resolve_cmd(base, verb, sub):
        base = kc.get(base[3:], base) if base.startswith('kc:') else base
        if base not in cmds:
            return None, None
        if verb in ('-File', 'File'):
            return None, None
        c = cmds[base]
        hit = c.get(f'{verb} {sub}'.strip()) or c.get(verb)
        return hit, (None if hit or not c or verb in ('-', '') else f'{base} {verb}')

    for f in k.files:
        if f == 'CLAUDE.md' or re.match(r'rules/[^/]+\.md$', f) and 'paths:' not in k.texts.get(f, '')[:300]:
            E[('@session', f, 'triggers')] = ['@session', f, 'triggers', 'always loaded', '']
    unres = defaultdict(set)
    for f in k.files:
        for r in parsed[f]['refs']:
            kind, src = r[0], r[1]
            if kind == 'edge':
                edge(r[1], r[2], r[3], r[4], r[5])
            elif kind == 'impl':
                edge(src, resolve_fn(r[2], f), 'impl', f'{osp.basename(f)}:{r[3]}')
            elif kind == 'cmd':
                hit, miss = resolve_cmd(r[2], r[3], r[4])
                if hit and r[6] and hit.split('#')[0] == f:
                    continue   # own usage comment, not a call
                if hit:
                    edge(src, hit, 'calls' if N.get(src, [0, 0, ''])[2] == 'fn' else 'runs', f'{osp.basename(f)}:{r[5]}')
                elif miss and not r[6] and re.match(r'^[a-z][a-z-]+$', r[3]) and r[3] not in ('and', 'or', 'the', 'to', 'in', 'is', 'with', 'from', 'for', 'then', 'only'):
                    unres[miss].add(f'{f}:{r[5]}')
            elif kind == 'fn':
                for name in r[2]:
                    t = resolve_fn(name, f)
                    if t and t != src and not t.startswith(src + '~'):
                        edge(src, t, 'calls', f'{osp.basename(f)}:{r[3]}')
            elif kind == 'tok':
                for tok, r3 in r[2]:
                    if tok in skills and not f.startswith((f'skills/{tok}/', f'kitlib/{tok}/')):
                        edge(src, skills[tok], 'loads', f'{osp.basename(f)}:{r3} names {tok}')
                    elif tok in agents and agents[tok] != f:
                        edge(src, agents[tok], 'spawns' if 'spawn' in (N[src][5] or '').lower() or f.startswith('workflows/') else 'loads',
                         f'{osp.basename(f)}:{r3} names {tok}')
                    elif tok in wfs and not f.startswith('workflows/'):
                        edge(src, wfs[tok], 'loads' if f.startswith('agents/') else 'runs', f'{osp.basename(f)}:{r3} launches {tok}')
                    elif f.endswith('.md') and re.match(r'^[A-Z][\w]*-[A-Z]\w+$', tok) and tok in fns:
                        edge(src, resolve_fn(tok, f), 'runs', f'{osp.basename(f)}:{r3} names {tok}')
            elif kind == 'state':
                if r[2] in states:
                    if r[2] == 'runtime':
                        continue
                    edge(*((src, '@state/' + r[2], 'writes') if r[3] == 'w' else ('@state/' + r[2], src, 'reads')), f'{osp.basename(f)}:{r[4]}')
                else:
                    unres[f'state {r[2]}'].add(f'{f}:{r[4]}')
            elif kind == 'cfg':
                key = r[2]
                while key and key not in cfg:
                    key = key.rsplit('.', 1)[0] if '.' in key else ''
                if key and not re.search(r'\.(ps1|py|m?js|json|md|html|txt|sh|exe)$', r[2]):
                    edge('@config/' + key, src, 'reads', f'{osp.basename(f)}:{r[3]} reads {r[2]}')
            elif kind == 'step':
                sk, sid = r[2], r[3]
                tf = skills.get(sk) or (f if not sk else None)
                if sk in skills and sid not in steps.get(tf, {}):   # a step split out of SKILL.md into a reference of the same skill
                    tf = next((x for x in sorted(steps) if (x.startswith(f'skills/{sk}/') or x in k.texts.get(skills[sk], '')) and sid in steps[x]), tf)   # or a doc its Files index names
                if tf and sid in steps.get(tf, {}):
                    t = steps[tf][sid]
                    if t != src:
                        edge(src, t, 'loads' if tf != f else 'next', f'{osp.basename(f)}:{r[4]} {sk + " " if sk else ""}{sid}')
                elif sk in skills:
                    unres[f'{sk} step {sid}'].add(f'{f}:{r[4]}')
            elif kind == 'branch':
                tgt = branch_target(r[3], f, cmds, kc, N)
                edge(src, tgt or '@outcome/' + r[2], 'branch', f'= {r[2]}')
            elif kind == 'arrow':
                tgt = branch_target(r[3], f, cmds, kc, N, steps.get(f, {}), skills, wfs)
                if tgt:
                    s2 = src
                    if r[5] >= 2:
                        s2 = node(src + '?', short(N[src][1], 24) + ' ?', 'decision', f, N[src][4], N[src][5])
                        edge(src, s2, 'next', 'decides')
                    edge(s2, tgt, 'branch', r[2])
            elif kind == 'enum':
                pass
            elif kind == 'mdfile':
                hit = [x for x in k.files if x == r[2] or x.endswith('/' + r[2])]
                if len(hit) == 1 and hit[0] != f:
                    edge(src, hit[0], 'reads', f'{osp.basename(f)}:{r[3]} names {r[2]}')
    # handled = any branch, case, map key or row in the kit names it (code: outside comments)
    alltext = '\n'.join(strip_code(k.texts.get(f, ''), lang(f), keep_str=True) if lang(f) in ('ps1', 'py', 'js') else k.texts.get(f, '')
         for f in k.files)

    def handled(v):
        q = re.escape(v)
        rx = re.compile(r"(?:===?|!==?|==|!=|-c?eq|-c?ne|-c?in|-notin|\bin\b|includes\(|\bcase|has\()\s*[\[(]?\s*['\"]" + q + r"['\"]|"
             r"['\"]" + q + r"['\"]\s*(?::|=>|\)\s*\{|\s*\{)|^\|\s*`?" + q + r"`?\s*\||(?<![\w-])" + q + r"(?![\w-])[^\n]{0,40}?(?:->|→)", re.M)
        # every match holds v: search only around its occurrences (pos / endpos keep ^ and look-behind exact; 5 s of lint before)
        i = alltext.find(v)
        while i >= 0:
            if rx.search(alltext, max(0, i - 400), i + len(v) + 400):   # a match spans <= 400 chars around v
                return True
            i = alltext.find(v, i + 1)
        return False
    for f in k.files:
        for r in parsed[f]['refs']:
            if r[0] == 'enum':
                br = {e[3][2:] for e in E.values() if e[0] == r[1] and e[2] == 'branch'}
                for v in r[2]:
                    if v not in br:
                        edge(r[1], '@outcome/' + v, 'branch', f'= {v} (schema)')
                    if v not in br and v not in TERMINAL and not handled(v):
                        issues.append({'code': 'UNHANDLED', 'node': r[1], 'text': f'{N[r[1]][1]} outcome {v}: nothing branches on it ({f}:{N[r[1]][4]})'})
            elif r[0] == 'nobound':
                issues.append({'code': 'NO-BOUND', 'node': r[1], 'text': f'{r[2]}: loop with no bound ({r[3]})'})
    for miss, where in sorted(unres.items()):
        issues.append({'code': 'UNRESOLVED', 'node': sorted(where)[0].rsplit(':', 1)[0], 'text': f'{miss}: no such command/step ({", ".join(sorted(where)[:3])})'})
    for i, n in N.items():
        if n[2] == 'decision' and (n[3].endswith('.md') or n[3].startswith('workflows/')):
            outs = [e for e in E.values() if e[0] == i and e[2] == 'branch']
            vals = {e[1][9:] for e in outs}
            if outs and all(e[1].startswith('@outcome/') for e in outs) and not any(v in TERMINAL or handled(v) for v in vals):
                issues.append({'code': 'DEAD-END', 'node': i, 'text': f'{n[1]}: outcomes {", ".join(sorted(vals))} lead nowhere ({n[3]}:{n[4]})'})
    for i, n in list(N.items()):
        if not i.startswith('@outcome/'):
            continue
        rx = re.compile(r'(?<![\w-])' + re.escape(n[1]) + r'(?![\w-])')
        for j, r in N.items():
            if r[2] == 'row' and r[3].endswith('.md') and rx.search((r[5] or '').split(' | ')[0]):
                edge(i, j, 'triggers', 'handled by ' + r[1])
    named = named_cycles(N, E, issues)
    for it in issues:   # a deliberate one carries a `flow: <reason>` marker at its source line (or the line above): listed, not counted
        it['flow'] = True
        m = re.search(r'([\w./-]+\.(?:ps1|py|js|mjs|md)):(\d+)', it['text'])
        if m and m.group(1) in k.texts:
            ls = k.texts[m.group(1)].split('\n')
            near = ' '.join(ls[max(0, int(m.group(2)) - 2):int(m.group(2))])
            mk = re.search(r'flow:\s*([^\n]+?)\s*(?:#>|-->|\*/)?\s*$', near)
            if mk:
                it['deliberate'] = mk.group(1)
    for c, w, m in problems:
        issues.append({'code': c, 'node': w if w in N else None, 'text': f'{w}: {m}'})
    return pack(k, N, E, issues, named)

# ---- cycles: named flows, hops, branch targets
# the crew's named cycles: each hop must exist within its edge limit (a third item; else 8); a missing hop is a GAP, never drawn
NAMED = [('heartbeat', [('timer', r'(?i)^cron |^every supervise\.heartbeat', 3), ('cmd', r'bossy\.py supervise$'), ('outcome|decision', r'^ACT\b'),
      ('row', r'^E\d+'), ('timer', r'(?i)^cron |^every supervise\.heartbeat')]),   # the real heartbeat: its setting, never another '30 min' row
  ('learn -> retro -> notes', [('cmd', r'bossy\.py learn$'), ('state', r'^signals$'), ('slash', r'^/learny$'),
          ('cmd', r'kitbag\.py note$')]),   # closes through agents: step 0 `note inject` prints the notes /learny saved, then they learn
  ('failedTesting -> dev -> deploy -> QA', [('outcome', r'^failedTesting$'), ('slash', r'^/buildy$'), ('row', r'^E5\b'),   # merged work waits for `deploy <env>`
            ('slash', r'^/testy$'), ('outcome', r'^failedTesting$')])]

def named_cycles(N, E, issues):
    """Detect cycles among named entities in flow graph and record cycle diagnostics."""
    out = defaultdict(list)
    for a, b, kind, _, _ in E.values():
        if kind in FLOW:
            out[a].append(b)
    found = []
    for name, hops in NAMED:
        sets = [[i for i, n in N.items() if re.fullmatch(h[0], n[2]) and re.search(h[1], n[1])] for h in hops]
        nodes, gaps = [], []
        for ha, hb, A, B in zip(hops, hops[1:], sets, sets[1:]):
            ra, rb = ha[1], hb[1]
            path = hop(out, A, set(B), ha[2] if len(ha) > 2 else 8) if A and B else None   # a near hop: a long detour through shared docs proves nothing
            if path:
                nodes += path
            else:
                gaps.append(f'{ra} -> {rb}' + ('' if A and B else ' (no such node)'))
        for g in gaps:
            issues.append({'code': 'GAP', 'node': (sets[0] or [None])[0], 'text': f'cycle "{name}": no edge {g} (the source never states it)'})
        found.append({'label': name + (f' ({len(gaps)} gap{"s" if len(gaps) > 1 else ""})' if gaps else ''), 'ids': list(dict.fromkeys(nodes)),
           'bound': '', 'kind': 'named', 'gaps': gaps})
    return found

def hop(out, A, B, depth=8):
    """Run BFS shortest path between source set A and target set B within hop limit."""
    prev = {a: None for a in A}
    fr = list(A)
    for _ in range(depth):
        nx = []
        for u in fr:
            for v in out[u]:
                if v not in prev:
                    prev[v] = u
                    if v in B:
                        path = [v]
                        while prev[path[-1]] is not None:
                            path.append(prev[path[-1]])
                        return path[::-1]
                    nx.append(v)
        fr = nx
    return None

def branch_target(text, f, cmds, kc, N, steps=None, skills=None, wfs=None):
    """Resolve branch edge target nodes from workflow/doc step label references."""
    for m in re.finditer(r"label:\s*[`']([\w-]+)", text):
        t = f'{f}#call:{m.group(1).rstrip("-:")}'
        if t in N:
            return t
    for m in CMD.finditer(text):
        c = cmds.get(m.group(1), {})
        t = c.get(f'{m.group(2)} {m.group(3) or ""}'.strip()) or c.get(m.group(2))
        if t:
            return t
    for m in ALIAS_CALL.finditer(text):
        base = kc.get(m.group(1) or '', '') or {'ORCH': 'bossy.py', 'DEV': 'crafty.py', 'DT': 'devtools.py'}.get(m.group(2) or m.group(3) or '', '')
        c = cmds.get(base, {})
        t = c.get(f'{m.group(4)} {m.group(5) or ""}'.strip()) or c.get(m.group(4))
        if t:
            return t
    for m in re.finditer(r'(?<![\w#-])([A-Z]{1,3}\d{1,2}[a-z]?)(?![\w-])', text):
        if steps and m.group(1) in steps:
            return steps[m.group(1)]
    for w, t in (wfs or {}).items():
        if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', text):
            return t
    for s, t in (skills or {}).items():
        if re.search(r'(?<![\w/-])' + re.escape(s) + r'(?![\w-])', text):
            return t
    m = OUT_RX.search(text[:80])
    return '@outcome/' + m.group(1) if m else None

# ---- pack: page data, shortest paths, loops
def pack(k, N, E, issues, named=()):
    """Serialize kit flow graph nodes, edges, groups, and issue summaries for UI/impact analysis."""
    ids = list(N)
    ix = {i: n for n, i in enumerate(ids)}
    files = sorted({n[3] for n in N.values()})
    fx = {f: n for n, f in enumerate(files)}
    edges = [[ix[a], ix[b], kind, lab, bnd, 0] for a, b, kind, lab, bnd in E.values()]
    out = defaultdict(list)
    for n, e in enumerate(edges):
        if e[2] in FLOW:
            out[e[0]].append((e[1], n))
    # back edges: iterative DFS from entry points, then the rest
    kinds = [N[i][2] for i in ids]
    order = sorted(range(len(ids)), key=lambda n: (kinds[n] not in ('event', 'slash', 'human', 'timer', 'row', 'cmd'), n))
    state = [0] * len(ids)
    for r in order:
        if state[r]:
            continue
        stack = [(r, iter(out[r]))]
        state[r] = 1
        while stack:
            u, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[u] = 2
                stack.pop()
                continue
            v, en = nxt
            if state[v] == 1:
                edges[en][5] = 1
            elif not state[v]:
                state[v] = 1
                stack.append((v, iter(out[v])))
    cycles = []
    for n, e in enumerate(edges):   # named loops: loop edge + shortest way back
        if e[2] != 'loop' and not (e[5] and e[2] in ('branch', 'next')):
            continue
        if e[0] == e[1] and N[ids[e[0]]][2] in ('retry', 'timer') and (not e[4] or (N[ids[e[0]]][2] == 'retry' and not N[ids[e[0]]][3].endswith('.md'))):
            continue   # bounded code loops: nodes, not chips
        path = [e[0]] if e[0] == e[1] else (shortest(out, e[1], e[0]) or [e[1], e[0]])
        if path:
            lab = f"{N[ids[e[0]]][1]} ↻{' ' + e[4] if e[4] else ''}"
            cycles.append({'label': short(lab, 50), 'nodes': path, 'bound': e[4], 'kind': N[ids[e[0]]][2]})
    proc = defaultdict(list)   # process cycles: no helper calls, no references (drawn, never a loop)
    wr = {(e[0], e[1]) for e in edges if e[2] == 'writes'}
    for n, e in enumerate(edges):
        if e[2] in FLOW - {'calls', 'loads', 'has'} and not reference(N[ids[e[0]]], N[ids[e[1]]], e, (e[1], e[0]) in wr):
            proc[e[0]].append((e[1], n))
    for comp in tarjan(len(ids), proc):
        if len(comp) >= 2:
            names = sorted(comp, key=lambda n: -len(out[n]))[:3]
            cycles.append({'label': short(' → '.join(N[ids[n]][1] for n in names), 50) + f' ({len(comp)})', 'nodes': comp, 'bound': '', 'kind': 'scc'})
    for c in named:
        cycles.append({'label': c['label'], 'nodes': [ix[i] for i in c['ids']], 'bound': '', 'kind': 'named', 'gaps': c['gaps']})
    seen, uniq = set(), []
    rank = {'named': -1, 'call': 0, 'phase': 0, 'step': 1, 'cmd': 1, 'row': 1, 'decision': 1, 'scc': 2}
    for c in sorted(cycles, key=lambda c: (rank.get(c['kind'], 3), len(c['nodes']))):
        key = tuple(sorted(c['nodes']))
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    nodes = [[N[i][1], N[i][2], fx[N[i][3]], N[i][4], N[i][5], i, N[i][6] if len(N[i]) > 6 else 0] for i in ids]
    fk = [{'id': f, 'kind': fkind(f) if not f.startswith('(') else 'pseudo'} for f in files]
    for it in issues:
        it['node'] = ix.get(it['node']) if it.get('node') in ix else (ix.get(it['node'].split(':')[0]) if it.get('node') else None)
    deliberate = [it for it in issues if it.get('deliberate')]
    counted = [it for it in issues if not it.get('deliberate')]
    counts = {'nodes': len(nodes), 'edges': len(edges), 'files': len([f for f in files if not f.startswith('(')]), 'issues': len(counted),
      'deliberate': len(deliberate), 'cycles': len(uniq)}
    return {'kit': k.dir, 'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'files': fk, 'nodes': nodes, 'edges': edges,
      'cycles': uniq[:80], 'issues': counted, 'deliberate': deliberate, 'counts': counts}

TESTF = re.compile(r'(?:^|/)tests?/|\.tests?\.\w+$')

def reference(a, b, e, rmw):
    """A mention, not a flow: a test file's edge, a name or doc-file token, a doc naming a state file, a read of what the
    same node writes (read-modify-write), a doc branch that names another skill (= load it)."""
    return bool(TESTF.search(a[3]) or TESTF.search(b[3]) or e[2] in ('reads', 'runs') and re.match(r'[\w.-]+:\d+ names ', e[3])
                or e[2] == 'reads' and (b[3].endswith('.md') or rmw)
                or e[2] == 'branch' and b[0].endswith('/SKILL.md') and a[3] != b[3])

def shortest(out, a, b, cap=4000):
    """Find shortest path from node a to node b in adjacency map out."""
    prev, q = {a: None}, deque([a])
    while q and len(prev) < cap:
        u = q.popleft()
        if u == b:
            path = []
            while u is not None:
                path.append(u)
                u = prev[u]
            return path[::-1]
        for v, _ in out[u]:
            if v not in prev:
                prev[v] = u
                q.append(v)
    return None

def tarjan(n, out):
    """Compute strongly connected components on integer-indexed graph out using Tarjan's algorithm."""
    index, low, on, st, comps, c = [None] * n, [0] * n, [False] * n, [], [], [0]
    for r in range(n):
        if index[r] is not None:
            continue
        work = [(r, iter(out[r]))]
        index[r] = low[r] = c[0]
        c[0] += 1
        st.append(r)
        on[r] = True
        while work:
            u, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                v = nxt[0]
                if index[v] is None:
                    index[v] = low[v] = c[0]
                    c[0] += 1
                    st.append(v)
                    on[v] = True
                    work.append((v, iter(out[v])))
                elif on[v]:
                    low[u] = min(low[u], index[v])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[u])
            if low[u] == index[u]:
                comp = []
                while True:
                    w = st.pop()
                    on[w] = False
                    comp.append(w)
                    if w == u:
                        break
                if len(comp) > 1:
                    comps.append(comp)
    return comps

# ---- page: the HTML page and its sidecar
PAGE_FILE = osp.join(osp.dirname(osp.abspath(__file__)), 'kitbag_flow.html')   # the page template: html() fills __README__ and __DATA__

def html(data, src_name=''):
    data = dict(data, src=src_name)
    with open(PAGE_FILE, encoding='utf-8') as fh:
        page = fh.read().replace('__README__', esc_attr(data.get('readme') or 'README.md'))
    return page.replace('__DATA__', json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/'))

def esc_attr(s):
    return str(s).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')

def write(out, data, texts):
    """The page plus its sidecar (<page>-src.js: every file's text and node descriptions, loaded when a node is first shown)."""
    side = out[:-5] + '-src.js' if out.endswith('.html') else out + '-src.js'
    js = lambda v: json.dumps(v, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    # write_atomic writes only new bytes: every lint rewrote the MB page and sidecar unchanged
    jsonio.write_atomic(side, 'window.KF_SRC=' + js(texts) + ';window.KF_DESC=' + js([n[4] for n in data['nodes']]) + ';')
    jsonio.write_atomic(out, html(dict(data, nodes=[n[:4] + [''] + n[5:] for n in data['nodes']]), osp.basename(side)))


# ==== the page command and the lint hook
# ---- command: flow, its output path, the lint hook
def live_root(kit):
    """The live clone (main worktree): a worktree's lint refreshes the page the owner opens."""
    main = main_clone(kit)
    return main if osp.isfile(osp.join(main, PATHS_JSON)) else kit

def is_live(kit):
    """kit is the main worktree of a git repo (not a linked worktree, not a copy outside git)."""
    rc, top, _ = git(kit, 'rev-parse', '--path-format=absolute', '--git-common-dir', timeout=kit_param('flow.gitTimeoutSec'), param='flow.gitTimeoutSec')
    return rc == 0 and osp.normcase(osp.realpath(osp.dirname(osp.normpath(top)))) == osp.normcase(osp.realpath(kit))

def default_out(kit):
    return kit_path('kit-flow', kit=live_root(kit))

def page_data(k, problems, kit=None):
    """Page model: the parts inside every file, the edges between them, loops, issues."""
    live = live_root(kit or k.dir)
    ro = os.environ.get('KIT_FLOW_CACHE_RO')   # tests: the source kit's cache, read only (each throw-away kit wrote MBs)
    # only the live clone writes the cache: a worktree's lint (other file texts) rewrote 7 MB each time, flip-flopping with the live lint (K48)
    data = model(k, problems, ro or kit_path('kit-flow-cache', kit=live), write=not ro and is_live(k.dir))
    data['kit'], data['_texts'] = live.replace('\\', '/'), {f: k.texts.get(f, '') for f in k.files}
    return data

def public_only(k):
    """--public (the published page): drop every local-only file."""
    keep = [f for f in k.files if not is_overlay(k, f)]
    k.files, k.fileset = keep, set(keep)
    k.texts = {f: t for f, t in k.texts.items() if f in k.fileset}
    k.skills = [x for x in k.skills if f'skills/{x}/SKILL.md' in k.fileset]
    k.agents = {n: f for n, f in k.agents.items() if f in k.fileset}
    k.workflows = {n: f for n, f in k.workflows.items() if f in k.fileset}
    return k

def build(kit, public=False):
    """Build full linked flow graph payload for kit."""
    k = load(kit)
    if public:
        k = public_only(k)
    data = page_data(k, lint(k))
    if public:   # no local paths; code links go to the CI repo host
        repo, sha = os.environ.get('GITHUB_REPOSITORY'), os.environ.get('GITHUB_SHA')
        home = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}" if repo else ''
        data['kit'], data['repoUrl'], data['home'] = '', (f'{home}/blob/{sha}' if home and sha else ''), home
        data['readme'] = f'{home}#readme' if home else ''
    return data   # local page: no README link (D.home unset hides it; a file:// link never opened from the served page)

def render(kit, out, quiet=False, data=None, public=False):
    """Write built flow graph HTML viewer and data bundle to out path."""
    data = data or build(kit, public)
    if osp.isdir(kit):   # the page's "uncommitted" badge only: lint never pays for a git status
        data['dirty'] = bool(git(kit, 'status', '--porcelain', timeout=kit_param('flow.gitTimeoutSec'), param='flow.gitTimeoutSec')[1])
    os.makedirs(osp.dirname(out), exist_ok=True)
    write(out, data, data.pop('_texts', {}))
    c = data['counts']
    if not quiet:
        print(f"kit-flow: {out}  ({c['files']} files, {c['nodes']} nodes, {c['edges']} edges, {c['cycles']} loops, {c['issues']} issues)")
    return data

def cmd_flow(a):
    """CLI handler for `kitbag.py flow` (graph build, HTML render, and --impact/--impact-diff)."""
    a = list(a)
    if '--html' in a:   # --html [<out>]: the optional path is the page file
        i = a.index('--html')
        if i + 1 < len(a) and not a[i + 1].startswith('-') and not is_kit(a[i + 1]):
            a[i:i + 2] = ['--html', '--out', a[i + 1]]
    flags, rest = parse_opts(a, ARGS['flow'][1])
    kit = osp.abspath(rest[0] if rest else KIT_DIR)
    if flags.get('--steps'):
        return cmd_steps(kit, flags)
    if '--impact-diff' in flags:
        return plugin('impact').cmd_impact_diff(kit, flags)
    if flags.get('--impact'):
        return plugin('impact').cmd_impact(kit, flags)
    if '--html' not in flags:
        print(__doc__)
        return 2
    if not is_kit(kit):
        print(f'kitbag flow: {kit!r} is not a kit folder', file=sys.stderr)
        return 2
    out = osp.abspath(flags.get('--out') or default_out(kit))
    render(kit, out, public='--public' in flags)
    if '--open' in flags:
        if sys.platform.startswith('win'):
            os.startfile(out)  # type: ignore[attr-defined]  # noqa
        else:
            subprocess.run(['open' if sys.platform == 'darwin' else 'xdg-open', out], check=False)
    return 0

def cmd_steps(kit, flags):
    """flow --steps dev|test [--repo <r>] [--mode <m>]: the FLOW line(s) the settings give (note inject and start_context print the same)."""
    from _kit.steps import FLOWS, flow_lines
    flows = [x for x in str(flags['--steps']).split(',') if x]
    if not flows or set(flows) - set(FLOWS):
        print(f"kitbag flow --steps {'|'.join(FLOWS)}[,...] [--repo <r>] [--mode <m>]", file=sys.stderr)
        return 2
    over = None
    if flags.get('--mode'):
        modes = plugin('modes').all_modes()
        if flags['--mode'] not in modes:
            print(f"kitbag flow: no mode {flags['--mode']!r} ({', '.join(sorted(modes))})", file=sys.stderr)
            return 2
        over = modes[flags['--mode']].get('set') or {}
    print('\n'.join(flow_lines(flows, [flags['--repo']] if flags.get('--repo') else (), over, kit)))
    return 0

def lint_hook(k, problems, flags):
    """The flow graph's own issues gate the commit too (a `flow: <reason>` marker at the source line makes one deliberate)."""
    if '--warn' in flags and '--no-flow' in flags:
        return   # report-only callers (SessionStart, pre-push, audit scan): stay fast
    try:
        data = page_data(k, problems)
        problems += [('FLOW-' + it['code'], 'flow', it['text']) for it in data['issues'] if it.get('flow')]
    except Exception as e:  # noqa - a model crash is itself a problem
        problems.append(('FLOW-MODEL', 'kitbag_flow.py', f'the flow model failed: {e}'))
        return

COMMANDS = {'flow': cmd_flow}


_MOVED = {   # moved to kitbag_impact.py
    'impact': (
        'AREA_RX', 'DEF_LINE', 'DOC_NAME', 'LOOKUP', 'NO_RECEIPT', 'PATH_LIT', 'POINTER', '_AREA_TEXTS', '_RENAMES', 'area_of',
        'area_path', 'area_texts', 'blobs', 'cmd_impact', 'cmd_impact_diff', 'def_dumps', 'diff_renames', 'diff_u0', 'file_rx',
        'fns_at', 'fns_of', 'hunk_lines', 'hunks', 'impact', 'impact_seeds', 'inbound', 'innermost', 'is_doc', 'json_keys',
        'key_areas', 'lookup_twin', 'merge_base', 'named_areas', 'part_hit', 'pick_areas', 'pointer_bare', 'pointer_edit',
        'pointer_lines', 'print_impact', 'ps_snake', 'receipt_file', 'rename_lines', 'renamed_from', 'write_receipt'
    ),
}


def __getattr__(name):
    """old `plugin('flow').<name>` callers of the moved names keep working (loaded on first use)."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(plugin(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
