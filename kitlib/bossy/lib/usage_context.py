"""Usage context: what fills each agent's context per model call, the token ledger, the bossy.py usage -Context verb, context
flags (a WATCH per live agent, an ACT when a signal repeats) and waste (fixed · open · fixable · ignored) (moved from usage.py; usage
re-exports the names). Hook: supervise_flags_context.
Usage: bossy.py usage -Context [-Agent|-Run|-Type] [-Since 7d] [-Json] [-Refresh]
       bossy.py usage -Context -Ledger [-Type <role>] [-Since 24h] [-Json]   reads the window's transcripts
Exit codes: 0 ok · 1 no usage pass / no agent matches · 2 usage.
Sections: L24-56 context · L59-377 rows · L380-678 record · L681-804 ledger · L807-1037 summaries · L1040-1285 context flags ·
  L1288-1428 waste
"""
import contextlib, datetime, glob, hashlib, html, itertools, json, re
import os.path as osp

from _kit import cli, clock, jsonio, leases, log, params, paths
from _kit.clock import stored as _stamp
from bossy.lib import util
from bossy.lib.util import fparam, param, parse_at, read_json_files
from bossy.lib.budget import budget, instr_cap
from bossy.lib.usage import (
    _f, _fz, _git, _hour, _i, _keep_cut, _l, _live_since, _mtime, _num, _read_chunk, compact_num, get_usage, read_usage_result,
    transcript_root, usage_cost_split,
)


# ---- context: each call's size is exact, its items are sized (UTF-8 bytes / 4 x the text type's rate), the rest is 'unexplained'
CTX_CATS = [('ki', 'kit instructions'), ('ko', 'kit script output'), ('wf', 'kit work files'), ('cc', 'Claude Code'), ('po', 'project + owner text'), ('ti', 'task input'), ('cd', 'code reads'),
            ('bt', 'build + test output'), ('ot', 'other output + web'), ('mo', 'visible output'), ('th', 'thinking'), ('ux', 'unexplained')]
NC = len(CTX_CATS)
OT_KINDS = ('own script', 'inline python', 'git', 'glab / gh', 'sql', 'web', 'other shell', 'tools and texts')   # what is inside 'other output + web'
OT_SHOWN = ('Python / Node scripts', 'inline Python / Node', 'Git', 'GitLab / GitHub', 'database queries', 'web requests', 'other commands', 'other tools and messages')   # the hover's names, in OT_KINDS order
NK = len(OT_KINDS)
KI, KO, WF, CC, PO, TI, CD, BT, OT, MO, TH, UX = range(NC)
KIT = (KI, KO, WF)   # the Kit %
CTX_V = 7   # the record's version: an older one is read again from its start
CTX_RATE = {'schema': 1.12, 'text': 1.67, 'result': 1.81, 'diag': 0.71, 'queued': 1.95, 'out': 1.0}   # tokens per bytes / 4, fitted on the exact growth of 29,940 calls (2026-12-23, error 6%)
_CTX_P = {}
_CTX_DEF = {'imageTokens': 1600, 'compactMinTokens': 50000, 'compactDrop': 0.5, 'bigResultTokens': 8000, 'logTokens': 4000}


def context_param(key):
    """Read a `usage.context.<key>` setting once per process."""
    if key not in _CTX_P:
        _CTX_P[key] = fparam(f'usage.context.{key}', _CTX_DEF.get(key, 0))
    return _CTX_P[key]


def new_context_rec(role=''):
    """live = tokens in context now, fix = its part that outlives a compaction (tool schemas, system prompt), kl = kit instructions added after
    the start in bytes / 4 (the unit of budget.instructions); hours[clock hour] = [[add x NC, car x NC, w x 6, compactions, peak, calls],
    its 3 largest results, its most re-read file]: a row of the page counts only its own hours."""
    return {'v': CTX_V, 'role': role, 'off': 0, 'n': 0, 's0': 0, 'pk': 0, 'sum': 0, 'last': 0, 'cmp': 0, 'ho': 0, 'cut': 0, 'kl': 0, 'snap': 0, 'lastId': '', 'lastOut': 0, 'lastTh': 0,
            'add': [0] * NC, 'car': [0] * NC, 'ok': [0] * NK, 'live': [0.0] * NC, 'fix': [0.0] * NC, 'pend': {}, 'rd': {}, 'rmax': [0, ''], 'w': [0] * 6, 'top': [], 'hours': {}}


def recorded(cx):
    """A summary with a call and this version's categories (an older result file has fewer)."""
    return bool(cx) and _i(cx.get('n')) > 0 and len(_l(cx.get('car'))) == NC


# ---- rows: the category and item name of each text (an item names a verb, file kind or section, never its content)
_KIT_PATH = re.compile(r'(?i)[/-]\.claude(/|$)')
_HOME_PATH = re.compile(r'(?i)(^~|/(users|home)/[^/]+)/\.claude/')
_TASK_PATH = re.compile(r'(?i)resume-[\w.-]+\.md$|/briefs?/|/contracts?[\w-]*\.(md|json)$|/lead-notes[\w.-]*\.md$|/guides/[^/]+\.md$|/mandate[\w.-]*\.(md|json)$')
_KIT_CMD = re.compile(r'\b(bossy|crafty|kitbag|envy|devtools|pokey|phoney|kit_tests|kitbag_\w+|ctx_hook|video_bench)\.py["\']?((?:\s+-X\s+\S+)?(?:\s+[\w-]+){0,2})')
_KIT_RUN = re.compile(r'''(?:(?:(?<!\.)\bpy(?:thon[\d.]*)?(?:\.exe)?|\$\{?PY\w*\}?)["']?(?:\s+-[XW]\s*\S+|\s+-[\d.uBEIs]+)*\s+|(?:^|[\s;&|("'])\w+=)(?:"[^"\n]*|'[^'\n]*|[^\s;&|]*)$''')   # what stands before a script that is run (or named in a variable), not read
_VERB2 = ('board', 'land', 'state', 'note', 'mr', 'track', 'tracker', 'deploy', 'decide', 'wt', 'host')   # verbs whose sub-verb names the output
_KIT_NAMES = {}


def _kit_names(kind):
    """The kit's own agent or skill (and workflow) names."""
    if not _KIT_NAMES:
        ls = lambda p: glob.glob(osp.join(glob.escape(paths.KIT_DIR), p))
        _KIT_NAMES['agents'] = {osp.splitext(osp.basename(f))[0] for f in ls('agents/*.md')}
        _KIT_NAMES['skills'] = {osp.basename(osp.dirname(f)) for f in ls('skills/*/SKILL.md')} | {osp.splitext(osp.basename(f))[0] for f in ls('workflows/*.js')}
    return _KIT_NAMES[kind]


def context_path_cat(p, tool='Read'):
    """(category, item) of a file's text: a kit worktree's file is code under work, the live kit's .md an instruction, its run and state files kit work files."""
    q = str(p or '').replace('\\', '/')
    b = osp.basename(q.rstrip('/'))
    if re.search(r'(?i)/rules/(notes|org)/(project|org)-', q):
        return PO, f'rules {b}'
    if _HOME_PATH.search(q) and not _HOME_PATH.search(paths.KIT_DIR.replace('\\', '/') + '/'):
        return (OT, f'{tool} transcript') if re.search(r'(?i)/(projects|tasks)/', q) else (PO, f'global {b}')
    if '/.kit-worktrees/' in q.lower():
        return CD, f'{tool} kit source'
    if _TASK_PATH.search(q):
        return TI, 'brief / resume read'
    if _KIT_PATH.search(q):
        if re.search(r'(?i)/\.(runtime|state)/|\.(jsonl?|log)$', q):
            m = re.search(r'\.(runtime|state)(/.*)?$', q)
            return WF, f"{tool} {re.sub(r'[0-9]+', '#', '/'.join((m.group(0) if m else b).split('/')[:4]))[:80]} {osp.splitext(q)[1] or 'dir'}"
        return (KI, f'{tool} {b}') if q.lower().endswith('.md') else (CD, f'{tool} kit source')
    return (PO, b) if re.search(r'(?i)(^|/)(CLAUDE|AGENTS)\.md$', q) else (CD, f'{tool} product')


_READ = re.compile(r'(?i)^\s*(?:cd\s+\S+\s*(?:&&|;)\s*)?(?:cat|head|tail|sed\s+-n|grep|rg|ls|wc|awk|Get-Content|Select-String|git\s+(?:-C\s+\S+\s+)?(?:grep|show|diff|log|blame))\b'
                   r'(?!.*(?:&&|;|\|\||\n|\|\s*(?:python|py|node)\b))', re.S)   # one read: the scripts it names run nothing


def _kit_runs(c):
    """The kit scripts a command runs; one it only names (git diff <script>, grep x <script>) printed nothing."""
    return [m for m in _KIT_CMD.finditer(c) if _KIT_RUN.search(c[max(0, m.start() - 300):m.start()])]


_QUOTED = re.compile(r'''"(?:\\.|[^"\\])*"|'[^']*\'''')
_LEAD = re.compile(r'^(?:[({!]\s*|(?:do|then|else|if|while|until|time)\s+|timeout\s+\S+\s+|function\s+\w+\s*\{?\s*|\w+\(\)\s*\{\s*|\w+=(?:Q|\$\([^)]*\)|[^\s;|&]*)(?:\s+|$))+')
_SOURCE_READ = re.compile(r'(?:cat|head|tail|nl|awk|grep|rg|sed\s+(?:-\w+\s+)*-n|Get-Content|Select-String|git(?:\s+(?:-C\s+\S+|-c\s+\S+|--no-\S+))*\s+(?:grep|show|diff|blame))(?![\w-])')
_NO_SOURCE = re.compile(r'\s--(?:stat|shortstat|numstat|name-only|name-status)\b|(?:(?<![\d&>])|(?<=\s1)|(?<=&))>{1,2}(?![&|])|<<')   # a summary, or the text went to a file
_LOG_FILE = re.compile(r'(?i)\.(?:log|out)\b|surefire|(?:build|test)[\w-]*\.txt\b')


def shell_statements(c):
    """[(statement's first pipeline part without cd / export / VAR= leads, quoted text shown as Q; its raw text)]; heredoc bodies left out."""
    c = re.sub(r'(?ms)(<<-?[ \t]*([\'"]?)(\w+)\2[^\n]*)\n.*?^[ \t]*\3[ \t]*$', r'\1', str(c or ''))
    kept = []
    masked = _QUOTED.sub(lambda m: kept.append(m.group(0)) or 'Q', c.replace('\\\n', ' '))
    q, out = iter(kept), []
    for s in re.split(r'&&|\|\||;|\r?\n', masked):
        raw = re.sub(r'\bQ\b', lambda m: next(q, 'Q'), s)
        s = _LEAD.sub('', s.strip()).split('|')[0].strip()
        if s and not re.match(r'(?:cd|export|set|source|echo|printf)\b', s):
            out.append((s, raw))
    return out


def _source_read(c):
    """(category, item) when a statement anywhere in the chain prints a file's or a commit's text: a build log, else code; None."""
    hits = [raw for s, raw in shell_statements(c) if _SOURCE_READ.match(s) and not _NO_SOURCE.search(s)]
    if not hits:
        return None
    return (BT, 'build log read') if all(_LOG_FILE.search(x) for x in hits) else (CD, 'shell reads')


def _shell_kind(c):
    """The kind of a shell output that is no read and no kit script (a chain: the first of OT_KINDS it runs)."""
    ss = [s for s, _ in shell_statements(c)]
    py = r'(?:\S*[\\/])?(?:py|python[\d.]*|\$\{?PY\w*\}?)(?:\.exe)?(?:\s+-[XW]\s+\S+|\s+-[uBEIs])*\s+'
    for kind, rx in (('own script', py + r'(?!-c\b|-m\b|-\s|-$|<<)(?:Q|\S+\.py)|node\s+[^-\s]'), ('inline python', py + r'(?:-c\b|-\s|-$|<<)|node\s+-e\b'),
                     ('glab / gh', r'(?:glab|gh)\b'), ('sql', r'(?:mysql|psql|sqlcmd|sqlite3)\b'), ('web', r'(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod)\b'), ('git', r'git\b')):
        if any(re.match(rx, s) for s in ss):
            return kind
    return 'other shell'


def ot_kind(item):
    """The OT_KINDS index of an 'other output + web' item."""
    k = item[7:] if item.startswith('shell: ') else 'web' if item.startswith(('WebFetch', 'WebSearch')) else 'sql' if item == 'mcp sql' else 'tools and texts'
    return OT_KINDS.index(k.replace(' (image)', '')) if k.replace(' (image)', '') in OT_KINDS else NK - 1


def context_cmd_cat(c):
    """(category, item) of a shell command's output: the kit scripts it runs, a product build, a read anywhere in the chain, else other by its kind."""
    c = str(c or '')
    read = _READ.search(c)
    if not read and re.search(r'note\s+inject', c):
        return KI, 'note inject' + (' +' if any('inject' not in m.group(2) for m in _kit_runs(c)) else '')
    if not read and '.kit-worktrees' not in c and _kit_runs(c) and (m := re.search(r'sections\s+--show\s+["\']?(?:\S*?/)??([\w-]+/SKILL|[\w-]+)\.md', c)):   # a doc's parts: an instruction read
        return KI, f'show {m.group(1)}.md'
    vs = []
    for m in () if read else _kit_runs(c):
        w = [x for x in m.group(2).split() if not x.startswith('-')]
        vs.append(' '.join([m.group(1)] + ([] if m.group(1) == 'kit_tests' else w[:2] if w and w[0] in _VERB2 else w[:1])))
    if vs:
        if any(re.match(r'crafty (check|gate)$', v) for v in vs) and '.kit-worktrees' not in c:
            return BT, 'crafty check (product)'
        vs = [v for v in dict.fromkeys(vs) if v not in ('bossy board beat', 'crafty checkpoint')] or list(dict.fromkeys(vs))
        return KO, ' + '.join(vs[:2]) + (' +' if len(vs) > 2 else '')
    if not read and re.search(r'(?i)\b(mvnw?|mvnd|gradlew?|cypress|pytest|jest|vitest|tsc|yarn|npm|pnpm|npx|dotnet|ng)\b', c):
        return BT, 'product build / test'
    if re.search(r'(?i)resume-[\w.-]+\.md|[\\/]briefs?[\\/]|lead-notes', c):
        return TI, 'brief / resume read'
    if re.search(r'\b(SKILL|kit-admin|templates|AGENTS|CLAUDE)\.md', c) and not re.search(r'\.kit-worktrees|\bgit\b', c):
        return KI, 'shell reads of kit docs'
    if re.search(r'(?i)[\\/]\.(state|runtime)[\\/]', c) and re.search(r'(?i)\b(cat|head|tail|grep|sed|ls|wc|awk)\b', c):
        return WF, 'shell reads of ' + ('agents\' work folders' if re.search(r'(?i)[\\/]work[\\/]agents[\\/]', c) else '.runtime/.state')
    if read or re.search(r'(?i)^\s*(cd\s+\S+\s*(&&|;)\s*)?(cat|head|tail|sed\s+-n|grep|rg|Get-Content|Select-String|git\s+(-C\s+\S+\s+)?(grep|show|diff|blame))\b', c):
        return CD, 'shell reads'
    return _source_read(c) or (OT, f'shell: {_shell_kind(c)}')


_TOOL_RX = (r'^(?:(?:pwsh|powershell)\S*(?:\s+-\w+)*\s+-c\w*\s+["\']?(?:&\s+)?|timeout\s+\S+\s+|cmd(?:\.exe)?\s+//?c\s+["\']?|(?:ba|z)?sh\s+-l?c\s+["\']?|env\s+(?:\w+=\S*\s+)*|sudo\s+|xvfb-run\s+(?:-\S+\s+)*|time\s+)*'   # ref-ok: product build wrappers in any shell
            r'(?:(?:npx(?:\s+-\S+)*|yarn(?:\s+workspace\s+\S+)?|pnpm(?:\s+exec)?|npm\s+exec|py(?:thon\S*)?(?:\s+-X\s+\S+)?\s+-m|node)\s+)?["\']?(?:\S*[\\/])?(?:mvnw?|mvnd|gradlew?|cypress|pytest|jest|vitest|tsc|py_compile)(?:\.cmd|\.bat|\.js)?["\']?(?:\s|$)')
_BOUNDED = re.compile(r'(?i)\|\s*(tail|head|wc)\b|\|\s*Select-Object\b[^|]*-(First|Last)\b|\|\s*(grep|findstr|Select-String)\s+(?!-v\b)|(?:(?<![\d&>])|(?<=\s1)|(?<=&))>>?\s*(?!&)\S|\bpy_compile\b|\bnode\s+--check\b')   # a build part that cannot paste its full log
_GATE_LOG = re.compile(r'(?i)crafty\.py["\']?\s+gate\b.*\s-Log\s+["\']?([^\s"\';|&>]+)')
_HEREDOC = re.compile(r'(?s)(?<!<)(<<-?[ \t]*["\']?(\w+)\b["\']?[^\n]*\n).*?\n[ \t]*\2(?!\w)')
_SHELL = re.compile(r'(?i)(?<![\w./\\-])(?:(?:ba|z)?sh|ssh|pwsh|powershell)(?:\.exe)?(?![\w.])')  # ref-ok: a shell named in an agent's command
_INNER = re.compile(r'(?i)^(?:(?:ba|z)?sh\s+-\w*c|(?:pwsh|powershell)\S*(?:\s+-\w+(?:\s+(?!-)\w+)?)*?\s+-c\w*|cmd(?:\.exe)?\s+//?c|.*?crafty\.py["\']?\s+gate\b.*?\s-Cmd)\s+(["\'])(.*)\1')   # a command inside a command;# ref-ok: a shell named in an agent's command
_FILED = re.compile(r'(?:^|[^\d&>])&?>>?\s*([^\s&|;>]+)')   # the file a build part writes its output to


def _parts(c):
    """c cut at && || ; and newlines outside quotes (gate -Cmd "a && b" is one part)."""
    out = ['']
    for i, x in enumerate(re.split(r'(\\.|"(?:\\.|[^"\\\n])*"|(?<!\w)\'[^\'\n]*\'|&&|\|\||;|\r?\n)', c)):
        if i % 2 and x[0] not in '"\'\\':
            out.append('')
        else:
            out[-1] += x
    return out


def pastes_log(c):
    """A shell command whose output is a full build, test or lint log (executed tools only, never operands; a cut, filed or digest (crafty check) log is none)."""
    diff = False
    c, segs = _HEREDOC.sub(lambda m: m[0] if _SHELL.search(m.string[m.string.rfind('\n', 0, m.start()) + 1:m.start()]) else m[1], str(c or '')), []   # a heredoc body is data, not a command
    for s in _parts(c):
        s = re.sub(r'^\s*["\'(]*\s*', '', s)
        s = re.sub(r'(?i)^(?:(?:do|then|else|if|while|until|!)\s+)+', '', s)
        s = re.sub(r'(?i)^(?:(?:\w+=(?:"[^"]*"|\'[^\']*\'|\S*)|export\s+\S+)\s+)+', '', s)
        gate = _GATE_LOG.search(s)   # gate -Log files the output and prints a digest
        inner = None if gate else _INNER.match(s)
        if inner and not _BOUNDED.search(s[inner.end():]):
            if pastes_log(inner[2]):
                return True
            continue
        if gate or _BOUNDED.search(s):
            f = gate or _FILED.search(s)
            if f and f.group(1) != '/dev/null' and re.search(rf'(?i)\b(cat|type|Get-Content|awk\s+1)\s+\S*{re.escape(f.group(1))}(?![^;&|]*\|\s*(head|tail))', c) \
                    and pastes_log(re.sub(r'(?i)(\s-Log)?[\s>&"\']*$', '', s[:f.start(1)]) + (s[f.end(1):].lstrip('"\'') if gate else '')):
                return True   # the filed log is printed whole later in the call
            continue   # its output is cut or filed: a big result came from another part of the call (supervise 2026-12-09: 5 of 5 were)
        diff = diff or bool(re.match(r'(?i)git\s+(-C\s+\S+\s+)?(diff|show|grep)\b(?!.*\s--(stat|shortstat|name-\w+|quiet)\b)', s))
        if not re.search(r'(?i)\s--help\b|^(cd|cat|head|tail|sed|awk|grep|rg|wc|nl|less|ls|echo|printf|find|git|glab|gh|Get-Content|Select-String)\b|^$|^\w+=\S*\s*$', s):
            segs.append(s)
    if diff:
        segs = [s for s in segs if not re.search(r'kitbag\.py\S*\s+lint\b|kit_tests\.py', s)]
    return bool(re.search(r'(?i)(?<!\.)\bpy(thon[\d.]*)?(\.exe)?["\']?(\s+-[\w.]+(\s+\w+)?)*\s+("[^"]*|\'[^\']*|\S*)kit_tests\.py|\b(yarn|npm|pnpm)\s+(run\s+)?(test|build|lint|e2e)|\bdotnet\s+(test|build)|\bng\s+(build|test|lint)\b|kitbag\.py\S*\s+(lint|ui-check|port)\b', ' ; '.join(segs))
                or any(re.search('(?i)' + _TOOL_RX, s) for s in segs))


def context_tool_cat(name, key):
    """(category, item) of a tool's result."""
    if re.match(r'^(Bash|PowerShell|run_command|shell\w*|exec_command)$', name):
        return context_cmd_cat(key)
    if re.match(r'^(Read|Grep|Glob|LSP|NotebookRead)$', name):
        return context_path_cat(key, name)
    return (CC, 'ToolSearch schemas') if name == 'ToolSearch' else (OT, 'mcp sql' if name.startswith('mcp__') and name.endswith('run_sql') else 'mcp' if name.startswith('mcp__') else name or 'result without its call')


def context_sections(txt, name):
    """[(item, text)] of a kit text, one per heading, so a cut can name a section."""
    return [(f"{name} § {m.group(1).strip() if (m := re.match(r'#{1,3} ([^\n(:]{1,40})', p)) else 'top'}", p) for p in re.split(r'(?m)^(?=#{1,3} )', txt) if p.strip()]


_CODE_READ = re.compile(r'(?:^|[;&({\n]|\b(?:do|then)\s)[ \t]*(?:git\s+(?:-C\s+\S+\s+|--no-\S+\s+)*(grep|show|diff)|(grep|rg))(?![\w-])')   # a statement's own first word: after a pipe it filters
_CODE_LINE = re.compile(r'(?:[0-9a-f]{7,40}:)?[\w./@-]+\.\w+[:-]\d+[:-]')   # a grep hit or its context: <file>:<line>:
_HUNK = re.compile(r'@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@')
_DIFF_HEAD = re.compile(r'---|\+\+\+|index |(?:new|deleted|old) (?:file )?mode |similarity |rename |copy |Binary ')


def _chain_reads(c):
    """What a call prints next to its kit scripts: 'd' a git diff / show, 'g' a grep, 'dg' both, '' neither."""
    ws = {m.group(1) or m.group(2) for m in _CODE_READ.finditer(c)} if _kit_runs(c) else set()
    return ('d' if ws & {'show', 'diff'} else '') + ('g' if ws & {'grep', 'rg'} else '')


_SOURCE_LINE = re.compile(r'\s{0,8}\d{1,5}(?:\t|\| |: |:(?=\s))')   # a numbered source line: '12\t', '12: ', '12| ' (a clock time is none)
_SCRIPT_ITEMS = ('shell: own script', 'shell: inline python', 'shell: other shell')


def _prints_source(txt):
    """Half or more of a script's 20+ lines are numbered source lines or <file>:<line>: hits: it read code."""
    ls = [x for x in txt.splitlines() if x.strip()]
    return len(ls) >= 20 and 2 * sum(1 for x in ls if _SOURCE_LINE.match(x) or _CODE_LINE.match(x)) >= len(ls)


def context_chain_items(cat, item, reads, txt):
    """[(category, item, text)] of a shell result: the diff and the numbered grep hits of a chain (reads: _chain_reads) are code reads, the
    rest stays the script's output; plain text a chain printed is not told apart."""
    if cat == OT and item in _SCRIPT_ITEMS and _prints_source(txt):
        return [(CD, 'shell reads', txt)]
    if cat != KO or not reads:
        return [(cat, item, txt)]
    out, seen, head, a, b = ([], []), False, False, 0, 0   # a, b: old and new lines the hunk still owes
    for ln in txt.splitlines(True):
        h = _HUNK.match(ln) if seen else None
        if 'd' in reads and ln.startswith('diff --git '):
            seen, head, a, b, diff = True, True, 0, 0, True
        elif h:
            head, a, b, diff = False, int(h.group(1) or 1), int(h.group(2) or 1), True
        elif (a > 0 or b > 0) and ln[0] in ' +-\n':
            a, b, diff = a - (ln[0] in ' -\n'), b - (ln[0] in ' +\n'), True
        elif seen and ln.startswith('\\ No newline'):
            diff = True
        else:
            head = diff = head and bool(_DIFF_HEAD.match(ln))
            a = b = 0
        out[diff or 'g' in reads and bool(_CODE_LINE.match(ln))].append(ln)
    return [(c, i, ''.join(t)) for c, i, t in ((KO, item, out[0]), (CD, 'shell reads', out[1])) if t]


def context_note_items(txt, chained):
    """[(category, item, text)] of a note inject call's output, one per note; what a chained kit verb prints after them is kit output."""
    out, ps = [], re.split(r'(?m)^(?=- \[)', txt)
    if chained and len(ps) > 1 and (m := re.search(r'\n(?!\*\*|\s|\(\d+ more|FLOW|#)', ps[-1])):
        ps[-1:] = [ps[-1][:m.start()], ps[-1][m.start():]]
    for i, p in enumerate(ps):
        m = re.match(r'- \[([\w.-]+)\]', p)
        if p.strip():
            out.append((KI, f'note {m.group(1)}', p) if m else (KI if not i else KO, 'note inject head' if not i else 'chained after note inject', p))
    return out


def context_text_cat(tx, meta, role, started):
    """(category, item) of a user message's text."""
    if m := re.match(r'\s*Base directory for this skill:\s*([^\n]+)', tx):
        d = m.group(1).strip().replace('\\', '/').rstrip('/')
        own = _HOME_PATH.search(paths.KIT_DIR.replace('\\', '/') + '/')   # a kit installed in the home folder
        return (KI if _KIT_PATH.search(d) and (own or not _HOME_PATH.search(d)) else PO), f'skill {osp.basename(d)}'
    if (m := re.search(r'<command-message>([\w-]+)', tx)) and m.group(1) in _kit_names('skills'):
        return KI, f'skill {m.group(1)}'
    if '<task-notification' in tx[:80]:
        return TI, 'agent and job notifications'
    if tx.startswith('Stop hook feedback'):
        return KI, 'hook text Stop'
    main = role == 'coordinator'
    if meta:
        return (TI, 'heartbeat prompt') if main else (OT, 'harness meta text')
    return TI, 'owner messages' if main else 'coordinator messages' if started else 'task prompt'


def context_attach_items(a, role):
    """[(category, item, bytes / 4, rate kind)] of an attachment the model sees."""
    t, tok = str(a.get('type') or ''), context_tok
    if t in ('instructions', 'nested_memory'):
        fs, out = a.get('files') or (a['content'] if isinstance(a.get('content'), dict) else {'path': a.get('path'), 'content': a.get('content')}), []
        for f in (x for x in _l(fs) if isinstance(x, dict)):
            cat, it = context_path_cat(f.get('path'), 'auto')
            cat, tx = PO if cat == CD else cat, str(f.get('content') or '')
            it = f"{'start' if t == 'instructions' else 'nested'} {it}"
            out += [(cat, n, tok(p), 'text') for n, p in (context_sections(tx, it) if cat == KI else [(it, tx)])]
        return out
    if t == 'skill_listing':
        nm = lambda ln: (re.match(r'[-\s]*([\w:.-]*)', ln).group(1)).rstrip(':')
        return [(KI, 'skill listing (kit)', tok(ln), 'text') if nm(ln) in _kit_names('skills') else (PO, 'skill listing (account, plugins, built-in)', tok(ln), 'text') for ln in str(a.get('content') or '').split('\n- ')]
    if t == 'agent_listing_delta':
        nm = lambda ln: (re.match(r'[-\s]*([\w-]*)', str(ln)).group(1))
        return [(KI, 'agent listing (kit)', tok(ln), 'text') if nm(ln) in _kit_names('agents') else (CC, 'agent listing (built-in)', tok(ln), 'text') for ln in _l(a.get('addedLines'))]
    if t.startswith('deferred_tools'):
        return [(CC, 'deferred tool names', tok(a.get('addedLines') or a.get('content') or ''), 'text')]
    if t == 'mcp_instructions_delta':
        return [(PO, 'MCP server instructions', tok(a.get('addedBlocks') or a.get('content') or ''), 'text')]
    if t == 'hook_additional_context' or (t == 'hook_success' and a.get('hookEvent') in ('SessionStart', 'UserPromptSubmit')):
        return [(KI, f"hook text {re.match('[A-Za-z]*', str(a.get('hookEvent') or '')).group(0)}", tok(a.get('content')), 'text')]
    if t == 'queued_command':
        pt = a.get('prompt') if a.get('prompt') is not None else a.get('content')
        tx = pt if isinstance(pt, str) else ' '.join(str(x.get('text') or '') for x in _l(pt) if isinstance(x, dict))
        it = 'agent and job notifications' if '<task-notification' in tx[:80] or a.get('commandMode') == 'task-notification' else 'owner messages' if role == 'coordinator' and not a.get('isMeta') else 'coordinator messages'
        return [(TI, it, tok(pt), 'queued')]
    if t == 'invoked_skills':   # sent again after a compaction
        nm = lambda s: str(s.get('path') or s.get('name') or '').split(':')[-1]
        return [(KI if nm(s) in _kit_names('skills') else PO, f'skill {nm(s)}', tok(s.get('content')), 'text') for s in _l(a.get('skills')) if isinstance(s, dict)]
    if t == 'edited_text_file':
        return [(*context_path_cat(a.get('filename'), 'edited-file note'), tok(a.get('snippet') or ''), 'text')]
    if t == 'diagnostics':
        return [(CC, 'diagnostics', tok(json.dumps(a.get('files') or a.get('content') or '')), 'diag')]
    if t in ('hook_success', 'hook_system_message', 'model', 'credential_org', 'remote_session_change', 'structured_output'):
        return []
    x = a.get('content') or a.get('text') or a.get('snapshot') or a.get('context') or ''
    return [(CC, 'reminders, environment', tok(x if isinstance(x, (str, list)) else json.dumps(x)), 'text')]


def context_tok(c):
    """text bytes / 4, an image usage.context.imageTokens."""
    if c is None:
        return 0.0
    if isinstance(c, str):
        return len(c.encode('utf-8', 'replace')) / 4.0
    if isinstance(c, dict):
        if str(c.get('type')) == 'image':
            return context_param('imageTokens')
        return context_tok(next((c[k] for k in ('text', 'content', 'output') if c.get(k) is not None), ''))
    if isinstance(c, list):
        return sum(context_tok(x) for x in c)
    return context_tok(str(c))


# ---- record: one transcript's context, line by line (led: a ContextLedger that keeps every item of the same walk)
def _cx_hour(cx, hr):
    """The hour's [vector, largest results, most re-read file], None without an hour."""
    return cx['hours'].setdefault(hr, [[0] * (2 * NC + 9 + NK), [], [0, '']]) if hr else None   # add, car, w 6, ok NK, compactions, peak, calls


def _put(cx, cat, tok, hr):
    """tok (either sign) into the live, added and hour vectors."""
    cx['live'][cat] += tok
    cx['add'][cat] += round(tok)
    if (h := _cx_hour(cx, hr)) is not None:
        h[0][cat] += round(tok)


def add_context_tok(cx, cat, raw, hr, kind='text', item='', led=None):
    """Add a text of raw = bytes / 4 to a category."""
    if raw <= 0:
        return
    if cat == KI and _i(cx['s0']):
        cx['kl'] += round(raw)
    _put(cx, cat, raw * CTX_RATE[kind], hr)
    if cat == OT:
        k = ot_kind(item)
        cx['ok'][k] += round(raw * CTX_RATE[kind])
        if (h := _cx_hour(cx, hr)) is not None:
            h[0][2 * NC + 6 + k] += round(raw * CTX_RATE[kind])
    if led:
        led.add(cat, item, raw * CTX_RATE[kind])


def add_context_call(cx, ctx, hr, led=None, count=True):
    """One model call of exactly ctx tokens: what its items do not explain is 'unexplained', either sign (count: False for a call another transcript holds)."""
    if ctx <= 0:
        return
    if not _i(cx['s0']):
        cx['s0'] = int(ctx)
    elif not _i(cx['cut']) and _f(cx['last']) > context_param('compactMinTokens') and ctx < context_param('compactDrop') * _f(cx['last']):
        reset_context_live(cx, led, hr)
    gap = ctx - sum(cx['live'])
    _put(cx, UX, gap, hr)
    if led:
        led.add(UX, 'unexplained after a compaction' if cx['cut'] else 'unexplained growth', gap)
    cx['last'], cx['cut'] = int(ctx), 0
    if not count:
        return
    iv = [int(x) for x in cx['live'][:UX]]
    iv.append(int(ctx) - sum(iv))
    dv = (_cx_hour(cx, hr) or [None])[0]
    for i, x in enumerate(iv):
        cx['car'][i] += x
        if dv is not None:
            dv[NC + i] += x
    if dv is not None:
        dv[-2], dv[-1] = max(dv[-2], int(ctx)), dv[-1] + 1
    cx['n'], cx['sum'], cx['pk'] = cx['n'] + 1, cx['sum'] + int(ctx), max(cx['pk'], int(ctx))


def reset_context_live(cx, led=None, hr=''):
    """A compaction: only the tool schemas and the system prompt stay."""
    if not _i(cx['s0']) or _i(cx['cut']):
        return
    cx['cmp'], cx['cut'], cx['kl'], cx['live'] = cx['cmp'] + 1, 1, 0, list(cx['fix'])
    if h := _cx_hour(cx, hr):
        h[0][-3] += 1
    if led:
        led.reset()


def add_context_snapshot(cx, a, hr, led=None):
    """The first system prompt and the first tool schemas; those that arrive after the first call were in its unexplained part."""
    its = []
    sp = [str(x) for x in _l(a.get('systemPrompt'))]
    if sp and not cx['snap'] & 1:
        cx['snap'] |= 1
        its += [(KI, n, p, 'text') for n, p in context_sections(sp[0], f"agent body {cx['role']}")] if cx['role'] in _kit_names('agents') | {'fork'} else [(CC, 'system prompt', sp[0], 'text')]
        its += [(CC, 'system prompt', x, 'text') for x in sp[1:]]
    if a.get('tools') and not cx['snap'] & 2:
        cx['snap'] |= 2
        its += [(CC, f"tool schema {t.get('name')}", json.dumps(t, ensure_ascii=False), 'schema') for t in a['tools'] if isinstance(t, dict)]
    for cat, item, tx, kind in its:
        tok = context_tok(tx) * CTX_RATE[kind]
        cx['fix'][cat] += tok
        _put(cx, cat, tok, hr)
        if _i(cx['s0']):
            _put(cx, UX, -tok, hr)
        if led:
            led.add(cat, item, tok, fixed=True)
            if _i(cx['s0']):
                led.add(UX, 'unexplained growth', -tok)


def _mask(s):
    fn = getattr(log, 'mask', None)
    try:
        return str(fn(s)) if fn else s
    except Exception:
        return s


def add_context_result(cx, pend, tok, sig='', err=False, hr=''):
    """The waste signals of a tool result of tok = bytes / 4 (`w`, `rmax`, `top`); a re-read = the same range with the same result (sig),
    as guard_client counts it: a re-shot screen or a grown file is new content, a failed Read (err) no read (supervise 2026-12-09)."""
    cat, _, is_log, tool, rk = pend[:5]
    is_read = bool(re.match(r'^(Read|NotebookRead)$', tool))
    key = re.sub(r'#L[^#]*$', '', rk) if is_read else rk
    h = _cx_hour(cx, hr)

    def waste(k):   # w[k] results, w[k + 1] their tokens: the transcript's and its hour's
        for w, o in [(cx['w'], 0)] + ([(h[0], 2 * NC)] if h else []):
            w[o + k], w[o + k + 1] = _i(w[o + k]) + 1, _i(w[o + k + 1]) + int(tok)
    if key and is_read and not err:
        k = rk.lower().replace('\\', '/') + (f'|{sig}' if sig else '')
        if k in cx['rd'] or len(cx['rd']) < 1000:
            c = 1 + _i(cx['rd'].get(k))
            cx['rd'][k] = c
            if c >= 2:
                waste(0)
                if h and c > h[2][0]:
                    h[2] = [c, key.replace('\\', '/')]
            if c > _i(_l(cx['rmax'])[0]):
                cx['rmax'] = [c, key.replace('\\', '/')]
    if tok > context_param('bigResultTokens'):
        waste(2)
    if is_log and tok > context_param('logTokens'):
        waste(4)
    tops = [x for x in [cx['top']] + ([h[1]] if h else []) if len(x) < 3 or tok > _f(str(x[-1]).split('|')[0])]
    if not tops:
        return
    cm = re.sub(r'^((\w+=\S*)\s+)+', '', re.sub(r'\s+', ' ', key).strip())
    cm = re.sub(r'(?i)(\s-{1,2}(?:pw?|u|user)\s+)\S+', r'\1[redacted]', cm)   # a label: hides a login of any program; the rest: log.mask
    lb = f"{tool} {_mask(cm) if re.match(r'^(Bash|PowerShell|run_command|shell\w*|exec_command)$', tool) else osp.basename(key.replace(chr(92), '/').rstrip('/'))}"
    if len(lb) > 160:
        sp = lb.rfind(' ', 0, 160)
        lb = lb[:sp if sp > 100 else 159] + ' …'
    for x in tops:
        x[:] = sorted([*x, f'{int(tok)}|{cat}|{_mask(lb.strip())}'], key=lambda s: -_f(str(s).split('|')[0]))[:3]


def context_pend(name, inp):
    """A tool call until its result: [category, item, pastes a log, tool, key, reads beside a kit script]."""
    d = {str(k).lower(): v for k, v in inp.items()} if isinstance(inp, dict) else {'command': inp}

    def v(k):
        x = d.get(k)
        if isinstance(x, list):
            x = ' '.join(str(y) for y in x)
        return ('' if x is None else str(x)).strip('"').strip()

    key = next((v(k) for k in ('file_path', 'path', 'notebook_path', 'command', 'url', 'skill') if v(k)), '')
    rg = ','.join(v(k) for k in ('offset', 'limit', 'pages')) if re.match(r'^(Read|NotebookRead)$', name) else ''
    cat, item = context_tool_cat(name, key)
    return [cat, item, int(bool(re.match(r'(?i)^(Bash|PowerShell)$', name)) and pastes_log(key)), name, re.sub(r'[\r\n|]+', ' ', key) + (f'#L{rg}' if re.search(r'[^,]', rg) else ''), _chain_reads(key) if cat == KO else '']


def _step_reply(cx, o, hr, led, skip):
    """An assistant line: a new message id is a call; its output joins the context as thinking and visible text."""
    m = o.get('message') or {}
    u, mid = m.get('usage'), str(m.get('id') or '')
    if m.get('model') == '<synthetic>':
        return
    if u and mid:
        if mid != cx['lastId']:
            count = mid not in skip
            ctx = _f(u.get('input_tokens')) + _f(u.get('cache_read_input_tokens')) + _f(u.get('cache_creation_input_tokens'))
            if led:
                led.flush()
                count = led.counts(mid, o.get('timestamp'))
            add_context_call(cx, ctx, hr, led, count)
            if led and count and ctx > 0:
                led.call(u, ctx, str(m.get('model') or ''))
            cx['lastId'], cx['lastOut'], cx['lastTh'] = mid, 0, 0
        out, th = max(cx['lastOut'], _i(u.get('output_tokens'))), max(cx['lastTh'], _i((u.get('output_tokens_details') or {}).get('thinking_tokens')))
        for cat, item, d in ((TH, 'thinking', th - cx['lastTh']), (MO, '', out - cx['lastOut'] - th + cx['lastTh'])):
            if d:
                _put(cx, cat, d, hr)
                if led:
                    led.add(cat, item, d)
        cx['lastOut'], cx['lastTh'] = out, th
    for b in _l(m.get('content')):
        if isinstance(b, dict) and b.get('type') == 'tool_use':
            cx['pend'][str(b.get('id'))] = context_pend(str(b.get('name') or ''), b.get('input'))
        if led and isinstance(b, dict) and b.get('type') in ('text', 'tool_use'):
            led.part('visible text' if b['type'] == 'text' else f"tool input {b.get('name')}", context_tok(b['text'] if b['type'] == 'text' else json.dumps(b.get('input'), ensure_ascii=False)))


def _step_result(cx, b, hr, led):
    """A tool result block: its waste signals in bytes / 4, its tokens by category."""
    pd, s = cx['pend'].pop(str(b.get('tool_use_id')), None) or [OT, 'result without its call', 0, '', ''], b.get('content')
    tx = s if isinstance(s, str) else ' '.join(str(x.get('text') or '') for x in _l(s) if isinstance(x, dict))
    img = sum(1 for x in _l(s) if isinstance(x, dict) and x.get('type') == 'image') * context_param('imageTokens')
    sig = hashlib.sha1(json.dumps(s, sort_keys=True).encode('utf-8', 'replace')).hexdigest()[:12] if re.match(r'^(Read|NotebookRead)$', pd[3]) else ''   # same body = same content, whatever its neighbours
    add_context_result(cx, pd, context_tok(tx) + img, sig, b.get('is_error') is True, hr)
    cat, item = (KO, 'guard denial') if 'hook error' in tx[:200] and 'kit guard' in tx[:400] else pd[:2]
    if cat == CD and re.search(r'(?i)[/-]\.claude/.*\.md(#L|$)', pd[4].replace('\\', '/')):   # a kit doc read in a worktree: code in the ledger, still instructions for the cap
        cx['kl'] += round(context_tok(tx))
    if img:
        add_context_tok(cx, cat, img / CTX_RATE['result'], hr, 'result', f'{item} (image)', led)
    for i, (c, it, p) in enumerate(context_note_items(tx, item[-1] == '+') if item.startswith('note inject') else context_chain_items(cat, item, ''.join(pd[5:]), tx) if tx else []):
        add_context_tok(cx, c, context_tok(p) + (0 if i else 8), hr, 'result', it, led)   # 8: one result's frame


def step_context_line(cx, ln, led=None, skip=()):
    """one Claude Code transcript line."""
    if len(ln) < 20 or not re.search(r'"type":"(assistant|user|attachment|system)"', ln) or '"type":"api-request' in ln:
        return
    try:
        o = json.loads(ln)
    except ValueError:
        return
    t, hr = o.get('type'), _hour(o.get('timestamp'))
    if t == 'system' and o.get('subtype') == 'compact_boundary':
        reset_context_live(cx, led, hr)
    elif t == 'assistant':
        _step_reply(cx, o, hr, led, skip)
    elif t == 'user':
        c = (o.get('message') or {}).get('content')
        if o.get('isCompactSummary'):
            reset_context_live(cx, led, hr)
            add_context_tok(cx, MO, context_tok(c), hr, 'text', 'compaction summary', led)
            return
        for b in c if isinstance(c, list) else [{'type': 'text', 'text': c}]:
            if isinstance(b, dict) and b.get('type') == 'tool_result':
                _step_result(cx, b, hr, led)
            elif isinstance(b, dict):
                tx = str(b.get('text') or '')
                cat, item = context_text_cat(tx, o.get('isMeta'), cx['role'], _i(cx['s0']))
                if item == 'task prompt' and re.search(r'resume-[\w.-]+\.md', tx):
                    cx['ho'] = 1
                for it, p in context_sections(tx, item) if cat == KI else [(item, b)]:
                    add_context_tok(cx, cat, context_tok(p) / (CTX_RATE['text'] if b.get('type') == 'image' else 1), hr, 'text', it, led)   # an image is sized in tokens
    elif t == 'attachment' and isinstance(a := o.get('attachment'), dict):
        if a.get('type') == 'prompt_snapshot':
            add_context_snapshot(cx, a, hr, led)
        else:
            for cat, item, raw, kind in context_attach_items(a, cx['role']):
                if item.startswith('nested rules ') and _i(cx['s0']):   # a project note: project text in the ledger, still instructions for the cap
                    cx['kl'] += round(raw)
                add_context_tok(cx, cat, raw, hr, kind, item, led)


def step_context_lines(cx, lines, led=None, skip=()):
    """The lines of a transcript's next part; at its start the tool schemas come first: Claude Code writes them after the first call they were in."""
    if not cx['snap'] and not _i(cx['s0']) and (sn := next((x for x in lines[:400] if '"type":"prompt_snapshot"' in x and '"tools":[' in x and '"type":"api-request' not in x), None)):
        step_context_line(cx, sn, led)
    for ln in lines:
        step_context_line(cx, ln.rstrip('\r'), led, skip)


def transcript_role(path):
    """The agent type of a transcript's meta file, 'coordinator' for a main session."""
    if not osp.basename(path).startswith('agent-'):
        return 'coordinator'
    return str((jsonio.read_json(re.sub(r'\.jsonl$', '.meta.json', path)) or {}).get('agentType') or 'agent')


def update_context_file(path, rec, left):
    """Update per-call context tracking for a usage record up to the token pass offset."""
    if not rec or rec.get('off') is None:
        return rec
    was = rec.get('cx')
    old = was is None or _i(was.get('v')) != CTX_V
    if old and rec.get('cx') and left[0] <= 0:
        return rec
    if old or _i(rec['cx'].get('off')) > _i(rec['off']):
        rec['cx'] = new_context_rec(transcript_role(path))
    cx = rec['cx']
    n = int(min(_i(rec['off']) - _i(cx['off']), max(0, left[0]), 256 * 2 ** 20))
    if n <= 0:
        return rec
    b = _read_chunk(path, _i(cx['off']), n)
    end = b.rfind(b'\n')
    if not b or end < 0:
        if n < _i(rec['off']) - _i(cx['off']):   # the budget ends inside a line: the old record stays
            left[0], rec['cx'] = 0, was or cx
        return rec
    left[0] -= end + 1
    cx['off'] = _i(cx['off']) + end + 1
    step_context_lines(cx, b[:end].decode('utf-8', 'replace').split('\n'), skip=set(rec.get('skip') or []))
    cx['live'], cx['fix'] = [round(x, 1) for x in cx['live']], [round(x, 1) for x in cx['fix']]
    cut = _keep_cut()
    for k in [k for k in cx['hours'] if str(k) < cut]:
        del cx['hours'][k]
    return rec


def instr_live(file, cache=''):
    """Return kit-instruction tokens currently held in an agent's live context."""
    if not file or not osp.exists(file):
        return 0
    rec = jsonio.read_json(cache) if cache and osp.exists(cache) else None
    if not isinstance(rec, dict) or str(rec.get('file')) != file or _i((rec.get('cx') or {}).get('v')) != CTX_V:
        rec = {'file': file, 'cx': new_context_rec(transcript_role(file))}
    rec['off'] = osp.getsize(file)
    left = [rec['off']]
    update_context_file(file, rec, left)
    if cache:
        with contextlib.suppress(Exception):
            jsonio.write_atomic(cache, jsonio.compact(rec))
    return _i(rec['cx']['kl']) + instr_cap(0)['start']


# ---- ledger: every item of a window's calls, with its share of the tokens and input cost (bossy.py usage -Context -Ledger)
class ContextLedger:
    """items {(role, category, item): [tokens loaded, loads, calls that re-sent it, carried, input cost]}; a call's items sum to its exact size."""

    def __init__(self, beg, end):
        self.beg, self.end, self.items, self.exact, self.seen, self._pr, self.unp = beg, end, {}, {}, {}, {}, {}   # unp: {model without a price: its tokens}

    def begin(self, path, role):
        self.path, self.role, self.segs, self.parts, self.vis, self.n, self.rd = path, role, [], [], 0.0, 0, 0.0

    def add(self, cat, item, tok, fixed=False):
        if cat == MO and not item:
            self.vis += tok   # split over its parts once the message is whole
        else:
            self.segs.append([cat, item, tok, self.n, self.rd, 0.0, fixed])   # n, rd: the calls and read price before it

    def part(self, name, raw):
        self.parts.append((name, raw))

    def flush(self):
        s = sum(r for _, r in self.parts)
        for name, r in self.parts if s else [('visible text', 1)] if self.vis else []:
            self.add(MO, name, self.vis * r / (s or 1))
        self.parts, self.vis = [], 0.0

    def counts(self, mid, ts):
        """In the window, and not a call another transcript already holds."""
        at = parse_at(ts)
        return bool(at) and self.beg <= at <= self.end and self.seen.setdefault(mid, self.path) == self.path

    def call(self, u, ctx, model):
        if model not in self._pr:
            a, b = usage_cost_split([1, 0, 1, 1, 0], model), usage_cost_split([0, 0, 0, 1, 1], model)
            self._pr[model] = (a[0], a[2], a[3], b[3]) if a else None
        if not self._pr[model]:
            self.unp[model] = self.unp.get(model, 0) + int(ctx)
        pi, pr, p5, p1 = self._pr[model] or (0.0,) * 4
        i, r, w, w1 = _f(u.get('input_tokens')), _f(u.get('cache_read_input_tokens')), _f(u.get('cache_creation_input_tokens')), _f((u.get('cache_creation') or {}).get('ephemeral_1h_input_tokens'))
        pw = ((w - w1) * p5 + w1 * p1) / w if w else 0.0
        over = lambda x: max(0.0, min(x, r + w) - r) * (pw - pr) + max(0.0, x - r - w) * (pi - pr)   # what the first x tokens cost above the read price
        cum = ctx
        for s in reversed(self.segs):   # the newest items hold the written and uncached end of the context
            if cum <= r:
                break
            s[5] += over(cum) - over(cum - s[2])
            cum -= s[2]
        self.n, self.rd = self.n + 1, self.rd + pr
        e = self.exact.setdefault(self.role, [0, 0, 0.0])
        self.exact[self.role] = [e[0] + 1, e[1] + int(ctx), e[2] + i * pi + r * pr + w * pw]

    def reset(self, end=False):
        self.flush()
        for cat, item, tok, n0, rd0, extra, _ in (s for s in self.segs if end or not s[6]):
            if self.n > n0:
                r = self.items.setdefault((self.role, cat, item), [0.0, 0, 0, 0.0, 0.0])
                for i, x in enumerate((tok, 1, self.n - n0, tok * (self.n - n0), tok * (self.rd - rd0) + extra)):
                    r[i] += x
        self.segs = [] if end else [s for s in self.segs if s[6]]


def context_ledger(beg, end, role=''):
    """The ContextLedger of every transcript written since beg (role: only that agent type)."""
    led, root = ContextLedger(beg, end), glob.escape(transcript_root())
    for f in sorted(glob.glob(osp.join(root, '*', 'subagents', '**', 'agent-*.jsonl'), recursive=True)) + sorted(glob.glob(osp.join(root, '*.jsonl'))):
        at = _mtime(f)
        if not at or at < beg:
            continue
        r = transcript_role(f)
        if role and r != role:
            continue
        led.begin(f, r)
        cx = new_context_rec(r)
        with open(f, encoding='utf-8', errors='replace') as fh:
            for part in iter(lambda fh=fh: list(itertools.islice(fh, 5000)), []):   # a transcript can hold 100 MB: never whole in memory
                step_context_lines(cx, [x.rstrip('\n') for x in part], led)
        led.reset(end=True)
    return led


def priced(v, unp, tok, tx):
    """A cost's text: 'no price' when none of its tok tokens has one, a lower bound when unp of them have none (never $0 for unknown)."""
    return tx if not unp else 'no price' if unp >= tok or not v else f'≥{tx}'


def shown_item(it):
    """A ledger item as printed: a shell kind by its OT_SHOWN name, the stored item unchanged."""
    k = it[7:].replace(' (image)', '') if it.startswith('shell: ') else ''
    return f'shell: {OT_SHOWN[OT_KINDS.index(k)]}' + (' (image)' if it.endswith(' (image)') else '') if k in OT_KINDS else it


def show_ledger(beg, end, role='', json_=False):
    """Print the ledger's rows and largest items; every item goes to a JSON file."""
    led = context_ledger(beg, end, role)
    calls, ctx, cost = (sum(e[i] for e in led.exact.values()) for i in range(3))
    if not calls:
        print('usage -Ledger: no model call in the window')
        return 1
    by, its = [[0.0, 0.0] for _ in CTX_CATS], {}
    for (_, cat, item), v in led.items.items():
        by[cat] = [by[cat][0] + v[3], by[cat][1] + v[4]]
        its[cat, item] = [a + b for a, b in zip(its.get((cat, item), [0] * 5), v)]
    kit = [sum(by[c][i] for c in KIT) for i in (0, 1)]
    unp = sum(led.unp.values())
    usd = lambda v: priced(v, unp, ctx, f'${v:,.0f}')
    usd4 = lambda v, n: round(v, n) if v or not unp else None   # tokens without a price: null, never 0
    row = lambda n, v: {'row': n, 'share': round(100 * v[0] / ctx, 1), 'perCall': round(v[0] / calls), 'carried': round(v[0]), 'costUsd': round(v[1], 2) if unp < ctx else None}
    rows = [row(CTX_CATS[i][1], v) for i, v in sorted(enumerate(by), key=lambda x: -x[1][0])] + [row('kit total (first 3 kinds)', kit)]
    head = {'from': _stamp(beg), 'to': _stamp(end), 'calls': calls, 'carried': ctx, 'costUsd': round(cost, 2) if unp < ctx else None, 'unpriced': led.unp, 'itemsSum': round(sum(v[0] for v in by)), 'rows': rows}
    f = osp.join(paths.kit_path('cache', create=True), 'token-ledger.json')
    jsonio.write_atomic(f, jsonio.compact({**head, 'byRole': {r: {'calls': e[0], 'carried': e[1], 'costUsd': usd4(e[2], 2)} for r, e in led.exact.items()},
                                  'items': [{'role': r, 'row': CTX_CATS[c][1], 'item': it, 'avgSize': round(v[0] / v[1]), 'loads': v[1], 'resentCalls': v[2], 'carried': round(v[3]), 'costUsd': usd4(v[4], 4)}
                                            for (r, c, it), v in sorted(led.items.items(), key=lambda x: -x[1][3])]}))
    if json_:
        print(jsonio.compact({**head, 'file': f}))
        return 0
    print(f"ledger {beg.astimezone():%m-%d %H:%M} to {end.astimezone():%m-%d %H:%M}{f' · {role}' if role else ''}: {calls:,} calls · carried {ctx:,} (exact), its items {head['itemsSum']:,} · input {usd(cost)}"
          + (f" · no price for {', '.join(f'{m} ({_fz(v)} tokens)' for m, v in led.unp.items())}" if unp else ''))
    for r in rows:
        print(f"  {r['row']:<29}{r['share']:>6.1f}% {r['perCall']:>8,} a call  {usd(_f(r['costUsd']))}")
    print('largest items (average size, times loaded, share, cost):')
    for (c, it), v in sorted(its.items(), key=lambda x: -x[1][3])[:15]:
        print(f'  {CTX_CATS[c][1]} · {shown_item(it)}: {v[0] / v[1]:,.0f} tokens x {v[1]:,} loads · {100 * v[3] / ctx:.1f}% · {usd(v[4])}')
    print(f'every item: {f}')
    return 0


# ---- summaries: the CONTEXT-CHECK record, the tooltip, the cells and the usage -Context verb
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
            'kl': _i(cx.get('kl')),
            'add': [_i(x) for x in cx['add']], 'car': [_i(x) for x in cx['car']], 'ok': [_i(x) for x in cx['ok']], 'w': [_i(x) for x in cx['w']],
            'rr': [_i(_l(cx.get('rmax'))[0] if cx.get('rmax') else 0), str(_l(cx.get('rmax'))[1] if len(_l(cx.get('rmax'))) > 1 else '')], 'top': list(cx.get('top') or [])}


def context_cut(o, hours):
    """The summary o over some of its clock hours ({hour: its record}); None: no model call in them. Start, last size and handoff stay the transcript's."""
    vs = [h[0] for h in hours.values()]
    if not sum(_i(v[-1]) for v in vs):
        return None
    s, pk = [sum(_i(v[i]) for v in vs) for i in range(2 * NC + 7 + NK)], max(_i(v[-2]) for v in vs)
    return dict(o, n=sum(_i(v[-1]) for v in vs), add=s[:NC], car=s[NC:2 * NC], w=s[2 * NC:2 * NC + 6], ok=s[2 * NC + 6:-1], cmp=s[-1], sum=sum(s[NC:2 * NC]), pk=pk, pks=pk,
                rr=max((h[2] for h in hours.values()), key=lambda x: _i(x[0])), top=sorted((x for h in hours.values() for x in h[1]), key=lambda x: -_f(str(x).split('|')[0]))[:3])


def context_summary(cx, day_keys=()):
    """Return context metrics for a step, scoped to `day_keys` when specified for multi-day sessions."""
    if not cx or _i(cx.get('v')) != CTX_V or not _i(cx.get('n')):
        return None
    o, hs = context_whole(cx), cx.get('hours') or {}
    in_ = {k: v for k, v in hs.items() if k[:10] in day_keys}
    return o if not in_ or len(in_) == len(hs) else context_cut(o, in_)


def join_context(lst):
    """summaries added up (sums, highest peak and reread, the 3 largest results; s0 averaged over the agents)."""
    ls = [x for x in lst or [] if recorded(x)]
    if not ls:
        return None
    s = lambda k: int(sum(_f(x.get(k)) for x in ls))
    ag = [max(1, _i(x.get('agents'))) for x in ls]

    def vec(k, n):
        vs = [_l(x.get(k)) for x in ls]
        return [int(sum(_f(v[i]) for v in vs if i < len(v))) for i in range(n)]
    rr = sorted(ls, key=lambda x: -_i(_l(x.get('rr'))[0] if x.get('rr') else 0))[0].get('rr')
    return {'n': s('n'), 's0': int(sum(_f(x.get('s0')) * a for x, a in zip(ls, ag)) / sum(ag)), 'pk': int(max(_f(x.get('pk')) for x in ls)), 'sum': s('sum'), 'last': _i(ls[-1].get('last')),
            'cmp': s('cmp'), 'ho': s('ho'), 'agents': s('agents'), 'pks': s('pks'), 'add': vec('add', NC), 'car': vec('car', NC), 'ok': vec('ok', NK), 'w': vec('w', 6), 'rr': list(_l(rr)),
            'top': sorted((t for x in ls for t in _l(x.get('top')) if t), key=lambda t: -_f(str(t).split('|')[0]))[:3]}


def context_waste(cx):
    """Return the top 3 context waste signals sorted worst first."""
    if not cx:
        return []
    w, rr = _l(cx.get('w')) + [0] * 6, _l(cx.get('rr')) + [0, '']
    o = []
    if _i(rr[0]) >= 2:
        o.append((_f(w[1]), f'files read again unchanged ({_fz(w[1])} est. tokens), most: {osp.basename(str(rr[1]))} {rr[0]}x'))
    if _i(w[2]):
        o.append((_f(w[3]), f"{w[2]} result(s) over {_fz(context_param('bigResultTokens'))} each ({_fz(w[3])} est. tokens together)"))
    if _i(w[4]):
        o.append((_f(w[5]), f'{w[4]} full build / test log(s) pasted ({_fz(w[5])})'))
    sh = _f(cx.get('s0')) * _f(cx.get('agents')) / _f(cx['pks']) if _f(cx.get('pks')) else 0
    if sh >= 0.3:
        o.append((_f(cx.get('s0')) * _f(cx.get('agents')), f"start load {round(100 * sh)}% of the peak (avg start {_fz(cx.get('s0'))})"))
    return [x[1] for x in sorted(o, key=lambda x: -x[0])[:3]]


def context_tip(cx, head=''):
    """Format a tooltip detailing context sizes, per-category carried/added breakdown, waste, and largest results."""
    if not recorded(cx):
        return f"{f'{head}{chr(10)}' if head else ''}context not recorded"
    car, add = _l(cx.get('car')), _l(cx.get('add'))
    ct = max(1.0, sum(_f(x) for x in car))
    ls = [head] if head else []
    ag = _i(cx.get('agents'))
    ls.append(f"context peak {_fz(cx.get('pk'))} · start {_fz(cx.get('s0'))}{' (avg)' if ag > 1 else ''} · kit {round(100 * sum(_f(car[i]) for i in KIT) / ct)}% (instructions + scripts + work files) · {cx.get('n')} call(s)"
              + (f' · {ag} agents' if ag > 1 else '') + (f" · {cx['cmp']} compaction(s)" if _i(cx.get('cmp')) else '') + (f" · {cx['ho']} resumed from a handoff" if _i(cx.get('ho')) else ''))
    ls.append('category · carried (re-sent each call) · added:')
    for i in range(NC):
        if _f(car[i]) > 0 or _f(add[i]) > 0 or i == UX:   # 'unexplained' always shows, 0 when the estimates came out over the exact size
            ls.append(f'{CTX_CATS[i][1]} {_fz(car[i])} ({max(0, round(100 * _f(car[i]) / ct))}%) · {_fz(add[i])}')
        if i == OT and (ok := [(_f(v), OT_SHOWN[k]) for k, v in enumerate(_l(cx.get('ok'))) if _f(v) > 0]):
            # sub-rows of the row above ('↳': the hover draws them in its table): share of its new text and the amount added, nothing carried per kind
            tot = sum(v for v, _ in ok)
            ls += ['↳ new text by source · share · added'] + [f'↳ {n} {round(100 * v / tot)}% · {_fz(v)}' for v, n in sorted(ok, reverse=True) if round(100 * v / tot)]
    if _f(car[UX]) < -0.05 * ct:
        ls.append(f"note: the sizes are estimates; here they add up to {round(100 * (1 - _f(car[UX]) / ct))}% of the exact total")
    ws = context_waste(cx)
    if ws:
        ls.append(f"waste: {' · '.join(ws)}")
    tp = [f'{p[2]} {_fz(p[0])}' for p in ((str(t).split('|', 2) + ['', ''])[:3] for t in _l(cx.get('top')) if t)]
    if tp:
        ls.append('largest results, est. tokens (bytes / 4):')
        ls += tp
    return '\n'.join(ls)


def context_gradient(v):
    """Render a category vector as CSS linear-gradient stops."""
    v = _l(v)
    t = sum(_f(x) for x in v)
    if t <= 0:
        return ''
    acc, stops, t = 0.0, [], sum(max(0.0, _f(x)) for x in v)
    for i in range(NC):
        a1 = acc
        acc += 100 * max(0.0, _f(v[i] if i < len(v) else 0)) / t
        stops.append(f'var(--x-{CTX_CATS[i][0]}) {_num(round(a1, 2))}% {_num(round(acc, 2))}%')
    return f"linear-gradient(90deg,{','.join(stops)})"


def context_cell(cx, head=''):
    """Render a Runs-band context cell showing peak tokens above a slim stacked bar."""
    enc = lambda s: html.escape(str(s))
    if not recorded(cx):
        return "<span class='gc cxc z' title='context not recorded (no model call read yet)'>—</span>"
    car = _l(cx.get('car'))
    t = max(1.0, sum(_f(x) for x in car))
    bar = ''.join(f"<i class=x-{CTX_CATS[i][0]} style='flex-grow:{max(1, round(1000 * _f(car[i]) / t))}'></i>" for i in range(NC) if _f(car[i]) > 0)
    return f"<span class='gc cxc' title='{enc(context_tip(cx, head))}'><b>{enc(compact_num(cx.get('pk')))}</b><span class=cxb aria-hidden=true>{bar}</span></span>"


def context_steps(u):
    """Return workflow steps, standalone agents, and coordinator sessions that carry context records."""
    u = u or {}
    ss = [s for r in u.get('runs') or [] for s in r.get('steps') or []] + list(u.get('agentSteps') or [])
    ss += [{'label': f"session {c.get('session')}", 'role': 'coordinator', 'run': '', 'model': c.get('model'), 'at': c.get('at'), 'cx': c.get('cx'), 'tf': ''} for c in u.get('coord') or []]
    return [s for s in ss if s and recorded(s.get('cx'))]


def _mix(c):
    car = _l(c.get('car'))
    ct = max(1.0, sum(_f(x) for x in car))
    return ', '.join(f'{CTX_CATS[i][1]} {round(100 * _f(car[i]) / ct)}%' for i in sorted(range(NC), key=lambda i: -_f(car[i]))[:3])


@cli.aliases()
def usage(*, context: bool = False, ledger: bool = False, agent='', run='', type_='', since='', json_: bool = False, refresh: bool = False):
    """Display per-agent context breakdown for the matching run, role, or agent id; ledger: every token of the window by item."""
    if not context or (ledger and (agent or run)):
        cli.stop('usage: bossy.py usage -Context [-Agent <id> | -Run <run> | -Type <role>] [-Since 24h|7d] [-Json] [-Refresh] | -Context -Ledger [-Type <role>] [-Since 24h] [-Json]', 2)
    since = since or ('24h' if ledger else '7d')
    cut = cli.since(since)
    if ledger:
        return show_ledger(cut, clock.now(), type_, json_)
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
            for i in range(NC):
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


_PLAN = {TI: 'link the brief, never paste it; a resume brief holds done steps, the next step and open findings', CD: "read ranges, note a file's facts once",
         KO: 'ask kit verbs for the summary, details from their file', BT: 'failures only, one rebuild per batch', OT: 'narrow the call (a filter, LIMIT, the lines or section you need)',
         MO: 'result first, no recaps; hand off at the phase end'}   # the sources an agent's own calls add
_FIX = {BT: 'trim build / test output to the failure lines at the source (crafty.py check prints the full log path)', CD: 'read big code files in ranges, keep their facts in notes',
        KO: 'kit commands and data files print a summary, not the whole file', WF: 'read a work file in ranges, its summary first', KI: 'move detail behind a pointer', TI: 'shorter briefs and prompts'}
_FIX_ANY = 'make that command print only what the agent asks (a field filter, a line cap)'


BASH_RESULT_TOKENS = 7500   # param-ok: what Claude Code's Bash tool lets through (30,000 chars at 4 a token): below it no kit fix can cut a result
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
        for si in _PLAN:
            sn = _resolve_learned(f'usage.context.added.{CTX_CATS[si][0]}', str(s.get('role') or ''))
            sa = _added(c, si)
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
    grp_by, over, line = {}, {}, max(big, BASH_RESULT_TOKENS)   # the repeat ACT alone: the read and git caps keep the learned line
    for s in (s for s in ss if post(s, 'bigresult')):
        for tp in (t for t in _l(s['cx'].get('top')) if t):
            p = (str(tp).split('|', 2) + ['', '', ''])[:3]
            if _f(p[0]) <= line:
                continue
            hd = ' '.join(re.sub(r'^(\S+)\s+(?:cd\s+\S+\s*(?:&&|;)\s*)?(?:export\s+)?(?:\w+=\S*\s+)*(?:cd\s+\S+\s*(?:&&|;)\s*)?', r'\1 ', p[2]).split()[:2])   # export A=x; git ..: the tool is git
            if hd.split()[-1].lower().startswith(('python', 'node')) and (sc := re.search(r'([\w.-]+\.(?:py|js|mjs))\b', p[2])):
                hd = f'{hd.split()[0]} {sc.group(1)}'   # the script, not 'python': an agent's own res.py read as a kit command (12-21)
            grp_by.setdefault(f'{p[1]}|{hd}', {})[who(s)] = str(s.get('role') or '')
            over[f'{p[1]}|{hd}'] = over.get(f'{p[1]}|{hd}', 0) + _f(p[0]) - line
    cg = {}
    for gk in (k for k in grp_by if len(grp_by[k]) >= n_act and over[k] >= sl_min):   # tokens over the line decide, the agents only that it repeats
        cg.setdefault(int(gk.split('|', 1)[0]), []).append(gk)
    for cat in sorted(cg, key=str):
        hs = sorted(cg[cat], key=lambda k: (-len(grp_by[k]), k))
        who2 = {}
        for gk in hs:
            who2.update(grp_by[gk])
        top = ', '.join(f"{k.split('|', 1)[1]} {len(grp_by[k])}" for k in hs[:5]) + (f', +{len(hs) - 5} more' if len(hs) > 5 else '')
        fl.append({'level': 'ACT', 'what': f'context: {CTX_CATS[cat][1]} results over {int(line)} tokens in {len(who2)} agents',
                   'action': f"Spawn kitty (kind fix): {_FIX.get(cat, _FIX_ANY)} ({_fz(sum(over[k] for k in hs))} tokens over the line; top: {top}; roles {', '.join(sorted(set(who2.values())))}; bossy.py usage -Context)"})
    lg = [s for s in ss if _i(_l(s['cx'].get('w'))[4]) and post(s, 'buildlog')]
    if len(lg) >= n_act:
        fl.append({'level': 'ACT', 'what': f'context: full build / test logs pasted by {len(lg)} agents', 'action': f"Spawn kitty (kind fix): {_FIX[BT]} (roles {', '.join(sorted({str(s.get('role')) for s in lg}))})"})
    rr = [s for s in ss if _i(_l(s['cx'].get('rr'))[0]) >= rr_w and _f(_l(s['cx'].get('w'))[1]) >= big and post(s, 'reread')]
    if len(rr) >= n_act:
        fl.append({'level': 'ACT', 'what': f'context: {len(rr)} agents re-read one file {rr_w}+ times', 'action': f"Spawn kitty (kind fix): why these agents read the unchanged file again after the read_rule hint (files: bossy.py usage -Context; roles {', '.join(sorted({str(s.get('role')) for s in rr}))})"})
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


def _added(cx, si):
    """Tokens a source added; kit script output and work files share one plan (usage.context.added.ko)."""
    a = _l(cx.get('add'))
    return _f(a[si]) + (_f(a[WF]) if si == KO else 0.0)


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
            for si in _PLAN:
                _obs(f'usage.context.added.{CTX_CATS[si][0]}', _added(s['cx'], si), str(s['role']))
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
    sl = [_added(c, si) / sn for si in _PLAN if (sn := _resolve_learned(f'usage.context.added.{CTX_CATS[si][0]}', r))]
    if sl:
        _obs('usage.context.sliceFactor', max(sl))


def context_role_cells(role, tk):
    """Compute role summary cells for context start, peak, ratio, and per-source share of re-sent tokens."""
    c = role.get('cx')
    if not recorded(c):
        return {'v': [None] * (3 + NC), 'tx': [''] * (3 + NC), 'tips': ['context not recorded'] * (3 + NC), 'ag': 0}
    ag = max(1, _i(c.get('agents')))
    car = _l(c.get('car'))
    ct = max(1.0, sum(_f(x) for x in car))
    pa = _f(c.get('pks')) / ag
    sh = 100 * _f(c.get('s0')) / pa if pa else 0
    pc = [max(0.0, 100 * _f(car[i]) / ct) for i in range(NC)]
    return {'ag': ag, 'v': [_f(c.get('s0')), pa, sh] + pc, 'tx': [tk(c.get('s0')), tk(pa), f'{round(sh)}%'] + [f'{round(x)}%' if x >= 0.5 else '' for x in pc],
            'tips': [f"{tk(c.get('s0'))}: the first call's context (system prompt, tools, instructions, prompt)", f"{tk(pa)} (highest {tk(c.get('pk'))})",
                     f'the start load is {round(sh)}% of the avg peak'] + [f'{tk(car[i])} re-sent, {round(pc[i])}%' for i in range(NC)]}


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
