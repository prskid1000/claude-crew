#!/usr/bin/env python3
"""kitbag.py: the kit's own tooling in one file - lint, audit stamp, prose, budget; plugins (kitbag_<name>.py) add commands.

  python -X utf8 kitbag.py lint  [<kit>] [--summary] [--warn (+ the uncounted warnings, exit 0)] [--no-flow [--reuse: skip when the same files passed within 30 min]] [--ratchet] [--org-terms <kit.local.json | a,b>] [--json <out>] [--all (every line; else 8 per code)]
  python -X utf8 kitbag.py flow [<kit>] --html [<out.html>] | --impact <x>   # on demand: the interactive kit map, the blast radius (kitbag_flow.py)
  python -X utf8 kitbag.py tools [--days 14] [--json] | --write | --deploy   # crew allowlists vs tool use (exit 1: a used tool not allowed); Character blocks + tools lines (kitbag_admin.py)
  python -X utf8 kitbag.py audit stamp | scan [--kit <dir>] [--json <file>]   # stamp resets the audit nudge; scan: kitbag_admin.py
  python -X utf8 kitbag.py cost  [<kit>] [--steps] [--json]   # start tokens per agent, workflow prompts (kitbag_admin.py)
  python -X utf8 kitbag.py prose --kind <kind> <file | -> [--json] [--target <t>] [--code-only] · prose --kinds   # vs templates.md "Writing standards" + docs.<kind>.code
  python -X utf8 kitbag.py release [--tag] [--publish]   # next SemVer + notes from Conventional Commits (kitbag_admin.py)
  python -X utf8 kitbag.py faults [next] [--n 3] [--days 7] [--json] · shape <file|-> [--depth 3]   # agents' failed commands -> recurring script-fault items; a JSON file's type tree (kitbag_admin.py)
  python -X utf8 kitbag.py sections [--fix] [<file> ...]   # `Sections: L<start>-<end>` maps by each type's generator (SEC_GEN; lint SECTION-*, HEADER-TYPE)
  python -X utf8 kitbag.py bundle [--check]   # workflows/<name>.js from its sources workflows/<name>/*.js (lint BUNDLE-STALE; kitbag_scaffold.py)
  python -X utf8 kitbag.py budget [show] [--accept "<why>"]   # start tokens per role vs budget.instructions.start (lint START-BUDGET: local and standing rules count too); repo and tests totals (INFO); --accept: the START-GROWTH baseline
  python -X utf8 kitbag.py budget --modes [--json <out>] [--compare <saved>]   # per role x work mode (notes' `when`), the delta against a saved run
  python -X utf8 kitbag.py naming check|next|make|scan|rename ...   # the naming standard: keys, titles, docs, runs, branches (kitbag_naming.py)
  python -X utf8 kitbag.py parity [--json] | parity next [--n 3; 0 = all]   # adapter x verb: native / fallback / gap (lint PARITY; kitlib/crafty/parity.json); next: cells to close first
  python -X utf8 kitbag.py settings list|explain|set|reset ...   # the registered settings: layers, the one writer (kitbag_settings.py)
  python -X utf8 kitbag.py doc schema|fill|render|read|check <kind> ...   # the document engine: definitions in skills/bossy/assets/formats.json (kitbag_docs.py)
  python -X utf8 kitbag.py migrate         # one-time: retired install records out (.githooks/post-merge runs it)
  python -X utf8 kitbag.py state lint [<file> ...] [--since <min>] [--json] | state writers | state todo add|done|lint <file> ...   # state and run files vs STATE.md (drift guard)
  python -X utf8 kitbag.py tests record|stats|audit ...   # kit test history: per-check results, stable / flaky / failing, the stable tier (kitbag_tests.py)
  python -X utf8 kitbag.py ui-check <page.html> [--widths 1920,1366,900,390] [--open id,id] [--click 'sel,sel;sel']   # headless shots (<shots>/ui-check) + clipped text; the served dashboard: each fact in one section

lint problem codes: each message says what is wrong and the fix; skills/kitty/references/kit-admin.md lists them.
audit output: `<LEVEL> <CODE> <where>: <what> [-> <fix>]`, LEVEL FIX | ACT | ASK | WARN | INFO.
Exit codes: 0 ok · 1 problems found (lint, ACT/ASK audit findings) · 2 usage error (an unknown command or flag,
a non-kit dir).

Sections: L45-61 coverage · L63-75 paths · L77-115 state · L116-295 the one name normaliser (owner 2026-11-25) · L297-412 kitlog ·
  L414-1119 load · L1121-1700 lint · L1702-2041 lint command · L2043-2173 audit · L2175-2207 registry · L2209-2266 runOn ·
  L2268-2354 tools · L2356-3129 parity · L3131-3412 arch lint · L3414-3556 prose · L3558-3755 code · L3757-3997 sections ·
  L3999-4074 budget · L4076-4352 migrate · L4354-4496 plugins · L4498-4691 state lint · L4693-4760 main"""
import ast, base64, contextlib, datetime, difflib, fnmatch, functools, html, importlib.util, io, json, os, re, shutil, subprocess, sys, tempfile, time, traceback
import os.path as osp
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

KIT_DIR = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))   # 3 levels up: <kit>
os.environ['GIT_OPTIONAL_LOCKS'] = '0'   # git probes (status, diff) never rewrite a repo's index (_kit sets it too)
if not os.environ.get('GIT_CONFIG_COUNT'):   # no auto maintenance per kit fetch / commit (_kit sets it too)
    os.environ.update({'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'maintenance.auto', 'GIT_CONFIG_VALUE_0': 'false'})

# ---- coverage: the python capture of the wide kit-tests runs
def _cov_hook(d, seg, seen):
    """Wide kit-tests runs (KIT_COV_DIR, crafty testing.md Test policy): each function this process runs, once (sys.monitoring)."""
    mon = sys.monitoring
    def hit(code, _off):
        seen.add((code.co_filename, code.co_name))
        return mon.DISABLE
    def dump():
        with contextlib.suppress(OSError), open(osp.join(d, f'py-{os.getpid()}.tsv'), 'a', encoding='utf-8') as fh:
            fh.writelines(f'{seg}\t{f}\t{n}\n' for f, n in seen)
    with contextlib.suppress(ValueError):   # the tool id is taken (a debugger, coverage.py): no capture
        mon.use_tool_id(mon.COVERAGE_ID, 'kit-cov')
        mon.register_callback(mon.COVERAGE_ID, mon.events.PY_START, hit)
        mon.set_events(mon.COVERAGE_ID, mon.events.PY_START)
        __import__('atexit').register(dump)
if os.environ.get('KIT_COV_DIR') and hasattr(sys, 'monitoring'):
    _cov_hook(os.environ['KIT_COV_DIR'], os.environ.get('KIT_COV_SEG', ''), {(osp.abspath(__file__), '<module>')})   # this file's top runs before the hook

# ---- paths: kit.example.json _paths (_kit.paths, _kit.locks: one copy)
if osp.join(KIT_DIR, 'kitlib') not in sys.path:
    sys.path.insert(0, osp.join(KIT_DIR, 'kitlib'))
from _kit.locks import _lock_byte, locked   # noqa: E402,F401  (devtools.py imports locked from here)
from _kit.paths import MAP, kit_path, kit_stamp, runtime_dir   # noqa: E402,F401
from _kit.config import ORG_PERSONAL, cfg_at, merge_config, org_dir   # noqa: E402,F401  (one layer reader; kitbag_*.py use them)
from _kit import jsonio   # noqa: E402
from _kit.jsonio import bak_name   # noqa: E402,F401
from _kit.log import append_line, log_file   # noqa: E402,F401
from _kit.paths import task_file   # noqa: E402,F401

with contextlib.suppress(OSError):   # a read-only kit keeps the OS default rather than failing every import
    tempfile.tempdir = kit_path('tmp', create=True)   # every tempfile.* call of a kit script (it imports kitbag): <runtime>/tmp, never the OS temp

# ---- state: cache/state read/write, task index updates, and tracking helpers
def state_read(path):
    """A state file's object; None when missing or unreadable (tolerant reader: state-lint flags the bad file)."""
    try:
        with open(path, encoding='utf-8-sig') as fh:
            o = json.load(fh)
        return o if isinstance(o, dict) else None
    except (OSError, ValueError):
        return None

state_write = jsonio.write_state   # the one state writer: skips a file whose only change is the stamp (owner 2026-12-09)

# names the kit makes (owner 2026-11-24): words first (next_name), a counter only where no word names it (next_id); never a date or padding
def _counter(group):
    """The next number of a counter group under its lock (.state naming.json: {group: last})."""
    f = kit_path('naming', create=True)
    with locked(f):
        x = state_read(f) or {}
        if group.startswith('id:') and group not in x:   # migrate: the old per-day counters of this kind fold into one, past every id they made
            days = [k for k in x if k.startswith(group + ':')]
            x[group] = sum(int(x.pop(k) or 0) for k in days)
        x[group] = int(x.get(group) or 0) + 1
        state_write(f, x)
        return x[group]

def next_id(kind):
    """<kind>-<n>, unpadded (owner 2026-11-24: a number only where no word names it; old <kind>-<nnnn> ids resolve, Resolve-KitIdAlias)."""
    if not re.match(r'^[a-z]+(?:-[a-z]+)*$', kind):
        raise SystemExit(f'naming next id: kind {kind!r}: lowercase words joined by -')
    live = board_live('run')
    for _ in range(100):   # a reset counter never hands out a run id live on the board
        rid = f'{kind}-{_counter(f"id:{kind}")}'
        if rid not in live:
            return rid
    raise SystemExit(f'naming next id: 100 {kind} ids live on the board')

NAME_STOP = {'a', 'an', 'the', 'and', 'or', 'of', 'for', 'to', 'in', 'on', 'at', 'by', 'with', 'after', 'before', 'from', 'via', 'all', 'are',
             'is', 'be', 'do', 'does', 'should', 'can', 'this', 'that', 'it', 'now', 'then', 'will', 'what', 'which', 'how', 'when', 'why',
             'who', 'we', 'you', 'every', 'each', 'any', 'some', 'not', 'yes', 'its', 'our', 'your'}
# ---- the one name normaliser (owner 2026-11-25): every id the kit makes or shows is `<role>-<2-3 topic words>`, its text
# `<short lowercase plain words>`: words split by single hyphens, codes, waves, versions, dates and padding out; lanes / slots never
NAME_VOCAB = frozenset('''ai ui ux api qa db sql e2e s3 k8s i18n css js ts img image edit fix test lane env deploy build cart pick wave
prompt reason cancel order account pay price list page menu run check lint name gate dev prod local data seed mark repo web app mobile
phone lease slot doc spec brief plan review retro tidy kit audit ask only create other type field lost new old auto merge task bug view
show hide sync report log user login cost time home flow item role tag key mr branch ship proof rest live envfix typecheck oauth2 http2
http3 ipv4 ipv6 utf8 sha256 base64 mp4 h264 s3'''.split())
NAME_DATE = r'(?<!\d)(?:19|20)\d\d-?(?:0[1-9]|1[0-2])-?(?:0[1-9]|[12]\d|3[01])(?:-\d{2,6})?(?!\d)'
CODE_RX = re.compile(r'(?<![\w-])[A-Za-z]{2,6}-[A-Za-z]{2,6}-\d+(?:\.\d+)?(?![\w-])|[\w.-]+![0-9]+\b|(?<![\w.])!\d+\b|#\d+\b|(?<![\w-])cu-[0-9a-z]{5,}\b'
                     r'|(?<![\w.])v?\d+(?:\.\d+)+\b|(?<![\w-])v\d+\b'
                     r'|(?<![a-z])waves?[\s-]*\d+\b|' + NAME_DATE, re.I)

@functools.lru_cache(None)
def role_words():
    """The crew and workflow names (_manifest agents + workflows)."""
    m = (load_json(osp.join(KIT_DIR, 'kitlib', 'crafty', 'kit.example.json'))[0] or {}).get('_manifest') or {}
    return {str(x).lower() for k in ('agents', 'workflows') for x in (m.get(k) or {})}

@functools.lru_cache(None)
def name_vocab():
    """NAME_VOCAB + the crew names + the words of naming.products / naming.areas (kit.local.json): the known words a jam splits into."""
    c = local_config(KIT_DIR, 'kit.local.json').get('naming') or {}
    org = {w for k in ('products', 'areas') for v in (c.get(k) or {}).values() for w in re.findall(r'[a-z0-9]+', str(v).lower())}
    return NAME_VOCAB | role_words() | org

def name_words(text, vocab=None):
    """Lowercase words of a name: camelCase and jams split (ask011 -> ask 11, aiedit -> ai edit: both halves known), padding off."""
    vocab = name_vocab() if vocab is None else vocab
    out = []
    for w in re.findall(r'[a-z0-9]+', re.sub(r'([a-z])([A-Z])', r'\1 \2', str(text or '')).lower()):
        m = w not in vocab and re.fullmatch(r'([a-z]{3,})(\d+)', w)
        for p in ([m[1], m[2]] if m else [w]):
            if p.isdigit():
                out.append(str(int(p)))
                continue
            cut = next((i for i in range(len(p) - 2, 1, -1) if p not in vocab and len(p) >= 5 and p[:i] in vocab and p[i:] in vocab), 0)
            out += [p[:cut], p[cut:]] if cut else [p]
    return out

def name_code(w, vocab):
    """A word that is a code, not a word: digits only, or letters and digits mixed (t15, s42, x7k9q2m4) and not a known word."""
    return w.isdigit() or (bool(re.search(r'\d', w)) and w not in vocab)

def name_describe(text, cap=60):
    """The text after an id (owner 2026-11-25): short lowercase plain words, no task code, wave, version, date or leading role word."""
    vocab = name_vocab()
    t = CODE_RX.sub(' ', str(text or ''))
    t = re.sub(r'\s*[:;|·—–]\s*|\s+-\s+', ' ', t).lower()
    toks = [' '.join(name_words(w, vocab)) if re.fullmatch(r'[a-z]+\d*', w) else w for w in re.findall(r"[\w'+&/.-]+|,", t)]   # jams split first (ask011 -> ask 11)
    toks = [w for w in toks if not (re.fullmatch(r'[\w -]+', w) and not w.replace(' ', '').isdigit() and all(name_code(p, vocab) for p in re.split(r'[\s-]+', w.strip('-')) if p))]
    while toks and (toks[0] in role_words() or toks[0] == ','):
        toks.pop(0)
    s = re.sub(r'\s+,', ',', ' '.join(toks))
    s = re.sub(r'\b(\w+)( \1\b)+', r'\1', re.sub(r'(?:,\s*)+', ', ', s)).strip(' ,.-')
    if len(s) > cap:   # a summary, never a cut word: the last whole clause, else the last whole word
        s = (s[:cap].rsplit(', ', 1)[0] if ', ' in s[:cap] else s[:cap].rsplit(' ', 1)[0]).strip(' ,.-')
    return s

def name_normal(kind, name, topic='', live=(), role=''):
    """The shown form of an id: words split by single hyphens; numbers and codes give way to <topic> words; a tie suffix
    (-b, -2) only when another live name has the same base; <role> leads when given. lane / slot: as given (owner)."""
    if kind in ('lane', 'slot') or not str(name or '').strip():
        return str(name or '')
    vocab, roles = name_vocab(), role_words()
    ws = name_words(re.sub(NAME_DATE, ' ', str(name)), vocab) or name_words(name, vocab)   # a dated old id (buildy-20261123-01) loses the date
    head = [ws[0]] if ws and ws[0] in roles else [role] if role in roles else []
    rest = ws[1:] if head and ws and ws[0] == head[0] else ws
    room = 16 - (len(head[0]) + 1 if head else 0)
    if topic and (not rest or any(name_code(w, vocab) for w in rest)):
        tt = CODE_RX.sub(' ', str(topic)).split(':', 1)   # 'Website v2 wave 3: payments, ...': the words after the colon say the work
        tp = name_slug(tt[1] if len(tt) > 1 and re.search(r'[a-z]{3}', tt[1], re.I) else tt[0], set(head), words=3, room=room, tail=kind == 'agent')
        rest = tp.split('-') if tp else rest
    elif len(rest) > 1 and re.fullmatch(r'[a-z]|\d+', rest[-1]):
        base = '-'.join(head + rest[:-1])
        if not any(name_normal(kind, o, '', (), role) == base for o in live if o != name and name_words(o, vocab) != ws):
            rest = rest[:-1]
    return '-'.join(head + (rest[:3] + rest[-1:] if len(rest) > 3 and re.fullmatch(r'[a-z]|\d+', rest[-1]) else rest[:3]))   # 2-3 topic words (+ a kept tie)

def name_shown(kind, name, topic='', live=(), role=''):
    """`<id> · <description>`; the description never repeats a word of the id or itself (owner 2026-11-25), under 2 words left: none."""
    if kind == 'desc':
        return name_describe(name)
    n, d = name_normal(kind, name, topic, live, role), name_describe(topic)
    seen, out = set(n.split('-')), []
    for tok in d.split(' '):
        core = tok.rstrip(',')
        parts = [p for p in core.split('-') if p and p not in seen and not any(w.startswith(p) for w in n.split('-'))]   # kit under kitty-ask
        seen.update(parts)
        out += ['-'.join(parts) + tok[len(core):]] if parts else []
    d = ' '.join(out).strip(' ,')
    return f'{n} · {d}' if len(re.findall(r'[a-z0-9]+', d)) >= 2 else n   # 'testy-retest · retest-staging rm-staging' -> 'testy-retest · staging rm'

def name_slug(text, drop=(), words=2, room=12, tail=False):
    """A topic as kebab words (no code, date, stop word or word <drop> says; 3+ letter words first), <= <words> words and <room>
    characters: too long drops the last word (tail: the first, a product word the run already says); one long word is cut."""
    vocab = name_vocab()
    ws = list(dict.fromkeys(w for w in name_words(CODE_RX.sub(' ', str(text or '')), vocab) if w not in drop and not name_code(w, vocab)))
    ws = [w for w in ws if w not in NAME_STOP] or ws   # only stop words (pause 'all'): they are the topic
    ws = [w for w in ws if len(w) > 2] or ws
    ws = ws[-words:] if tail else ws[:words]
    while len(ws) > 1 and len('-'.join(ws)) > room:
        ws.pop(0 if tail else -1)
    return '-'.join(ws)[:max(room + (0 if tail or len(ws) > 1 else 4), 0)].strip('-')   # one word stays whole up to 4 more (no gibberish)

def next_name(kind, topic='', folder='', cap=12):
    """<kind>-<topic> (owner 2026-11-24: short words, <= 12 characters; 16 for a <role>-<area> agent id); a tie gets -2, -3: against
    the names in <folder> (a record there), else every name issued before and the live board runs."""
    if not re.match(r'^[a-z]+(?:-[a-z0-9]+)*$', kind):
        raise SystemExit(f'naming next name: kind {kind!r}: lowercase words joined by -')
    slug = next((s for alt in str(topic or '').split(' ~ ') if (s := name_slug(alt, set(kind.split('-')), room=cap - len(kind) - 1, tail=cap > 12 and kind in role_words()))), '')   # 'a ~ b': the first with words; an agent's area: its last words
    base = '-'.join(x for x in (kind, slug) if x)
    cands = (base if n == 1 else f'{base}-{n}' for n in range(1, 10000))
    f, live = kit_path('naming', create=True), set() if folder else board_live('run')
    with locked(f):
        x = state_read(f) or {}
        if folder:   # vs its files, and a name handed out in the last 2 min under this lock (two parallel askers never share one)
            have, now, fk = {osp.splitext(n)[0] for n in os.listdir(folder)} if osp.isdir(folder) else set(), time.time(), osp.abspath(folder).lower()
            hold = {k: v for k, v in (x.get('hold') or {}).items() if now - float(v) < 120}
            name = next(c for c in cands if c not in have and f'{fk}|{c}' not in hold)
            hold[f'{fk}|{name}'] = now
            x['hold'] = hold
        else:
            used = set(x.get('names') or [])
            name = next(c for c in cands if c not in used and c not in live)
            x['names'] = (list(x.get('names') or []) + [name])[-5000:]
        state_write(f, x)
    return name

def board_live(field):
    """{field value} of the board rows not left (board join, kitbag.py naming next id)."""
    d, out = kit_path('board'), set()
    for f in (osp.join(d, n) for n in os.listdir(d) if n.endswith('.json')) if os.path.isdir(d) else []:
        row, err = load_json(f)
        if not err and isinstance(row, dict) and row.get('status') != 'left' and row.get(field):
            out.add(str(row[field]))
    return out

def owner_active(agent):
    """A board row of agent not left, beat within idle.beatMinutes: a stopped subagent keeps a stale row (2026-12-08, cases --replace)."""
    now, bm, d = datetime.datetime.now(datetime.timezone.utc), float(kit_param('idle.beatMinutes')), kit_path('board')
    for f in (osp.join(d, n) for n in os.listdir(d) if n.endswith('.json')) if os.path.isdir(d) else []:
        row = load_json(f)[0]
        b = str(row.get('beat') or '') if isinstance(row, dict) else ''
        if isinstance(row, dict) and str(row.get('agent')) == agent and row.get('status') != 'left' and (
                not b or (now - datetime.datetime.fromisoformat(b.replace('Z', '+00:00'))).total_seconds() < bm * 60):
            return True
    return False

def task_index(task, change, folder=None):
    """Change .state/tasks/<id>.json (docs.<kind>, comments.<kind>, envRuns, track) under its lock; folder: another tasks/ dir."""
    if not str(task) or str(task).startswith('-'):   # `cases round --help` wrote tasks/--help.json
        raise SystemExit(f'no task id: {task!r} (a flag is no task id)')
    f = osp.join(folder, re.sub(r'[^\w.-]', '_', str(task)) + '.json') if folder else task_file(task)
    os.makedirs(osp.dirname(f), exist_ok=True)
    with locked(f):
        x = state_read(f) or {'task': task}
        for k in ('docs', 'comments'):
            x[k] = x[k] if isinstance(x.get(k), dict) else {}
        x['envRuns'] = [r for r in x.get('envRuns') or [] if r]
        change(x)
        return state_write(f, x)

def read_tracking(legacy=None):
    """{tasks: {id: track}, automerge: {ref: at}} from tasks/*.json and automerge.json, plus tracking.json until its move;
    a bad tracking.json raises (callers wait, never read it as 'no tasks')."""
    t, old = {'tasks': {}, 'automerge': {}}, legacy or kit_path('tracking')
    if osp.exists(old):
        with open(old, encoding='utf-8-sig') as fh:
            d = json.load(fh) or {}
        t['tasks'].update(d.get('tasks') or {})
        t['automerge'].update(d.get('automerge') or {})
    if legacy:
        return t
    d = kit_path('tasks')
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        x = state_read(osp.join(d, f)) if f.endswith('.json') else None
        if x and x.get('task') and isinstance(x.get('track'), dict):
            t['tasks'][x['task']] = x['track']
    t['automerge'].update((state_read(kit_path('automerge')) or {}).get('refs') or {})
    return t

# ---- kitlog: every log line (_paths.log; _kit.log.write_log writes the same lines)
LOG = MAP['log']
_MASKS = [(re.compile(p, re.I), re.sub(r'\$(\d)', r'\\g<\1>', r)) for p, r in LOG['mask']]   # case-insensitive, as .NET -replace

def mask(v, d=0):
    """Secrets out of a value: keys matching secretKey -> [redacted], strings through the mask patterns."""
    if isinstance(v, str):
        for rx, r in _MASKS:
            v = rx.sub(r, v)
        return v
    if isinstance(v, dict) and d < 5:
        return {k: '[redacted]' if re.search(LOG['secretKey'], str(k)) else mask(x, d + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)) and d < 5:
        return [mask(x, d + 1) for x in v]
    return v if v is None or isinstance(v, (bool, int, float)) else mask(str(v))

def kit_who(args=()):
    """run / agent: KIT_RUN / KIT_AGENT, else the board entry claiming a folder among the arguments."""
    who = {'run': os.environ.get('KIT_RUN', ''), 'agent': os.environ.get('KIT_AGENT', '')}
    dirs = [osp.normcase(osp.abspath(a)) for a in args if isinstance(a, str) and len(a) > 3 and osp.isdir(a)]
    bd = kit_path('board')
    if not who['agent'] and dirs and osp.isdir(bd):
        for n in os.listdir(bd):
            p = osp.join(bd, n)
            if not n.endswith('.json') or time.time() - osp.getmtime(p) > 86400:
                continue
            try:
                e = json.load(open(p, encoding='utf-8-sig'))
            except (OSError, ValueError):
                continue
            if e.get('status') != 'left' and any(d.startswith(osp.normcase(osp.abspath(w))) for w in e.get('worktrees') or [] if w for d in dirs):
                who = {'run': who['run'] or e.get('run') or '', 'agent': e.get('agent') or ''}
                break
    return who

_CALL = {}

def kitlog(stream, event='', fields=None, who=None):
    """Append one masked JSON line to a stream; never raises."""
    try:
        o = {'at': kit_stamp()}
        o.update({k: v for k, v in (who or _CALL.get('who') or kit_who()).items() if v})
        o.update(script=_CALL.get('script', ''), verb=_CALL.get('verb', ''), **({'event': event} if event else {}))
        o.update(mask(fields or {}))
        append_line(log_file(stream, create=True), (json.dumps(o, ensure_ascii=False, default=str) + '\n').encode('utf-8'))
    except Exception:
        pass

def clock_of(script, argv, task_of=None):
    """Resolve clock phase for a invoked verb via crafty/vocab.json clockPhases -> `{phase, task?}`."""
    m = (load_json(osp.join(KIT_DIR, 'kitlib', 'crafty', 'vocab.json'))[0] or {}).get('clockPhases') or {}
    ph = argv and not {'--check', '--dry-run'} & set(argv) and (m.get(f'{script} {" ".join(argv[:2])}') or m.get(f'{script} {argv[0]}'))
    if not ph:
        return None
    for x in argv[1:]:
        t = ''
        if task_of and len(x) > 3 and osp.isdir(x):
            t = task_of(subprocess.run(['git', '-C', x, 'branch', '--show-current'], capture_output=True, text=True, timeout=20).stdout.strip())   # param-ok: hang bound
        elif re.fullmatch(r'[\w.-]+', x) and osp.isfile(task_file(x)):
            t = x
        elif task_of and re.search(r'[/-]', x) and not x.startswith('-'):
            t = task_of(x)
        if t:
            return {'phase': ph, 'task': t}
    return {'phase': ph}

def audited(script, argv, cli, task_of=None):
    """Runs a CLI (cli() -> exit code) between its call lines (stream calls): start with masked arguments, end with rc and ms;
    a task clock verb also between its clock rows (clock_of)."""
    sub = 2 if argv[1:2] and re.match(r'^[a-z][\w-]*$', argv[1]) else 1
    _CALL.update(script=script, verb=' '.join(argv[:sub]), who=kit_who(argv))
    out, hide = [], False
    for x in argv[sub:]:
        out.append('[redacted]' if hide else mask(re.sub(r'\s+', ' ', x))[:120])
        hide = x.startswith('-') and bool(re.search(LOG['secretKey'], x))
    kitlog('calls', 'start', {'pid': os.getpid(), 'args': ' '.join(out)[:500]})
    clk = None
    with contextlib.suppress(Exception):   # a clock failure never fails the verb
        clk = clock_of(script, [x for x in argv if isinstance(x, str)], task_of)
    if clk:
        kitlog('clock', 'start', clk)
    t0, rc, err = time.time(), 1, None
    real_err, said = sys.stderr, []

    class _Tee:   # a usage exit (2) prints its why to stderr only: the call line keeps it too
        def write(self, s):
            if sum(map(len, said)) < 2000:
                said.append(s)
            try:
                return real_err.write(s)
            except (OSError, ValueError):   # a gone or invalid stderr (Errno 22 on Windows) never fails the command (retro 2026-11-23: devtools.py doc)
                return len(s)

        def __getattr__(self, name):
            return getattr(real_err, name)
    sys.stderr = _Tee()
    try:
        rc = cli() or 0
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if rc and not isinstance(e.code, int):   # sys.exit('<why>') printed nothing here: callers saw a bare exit 1
            err = str(e.code)
            print(err, file=sys.stderr)
    except Exception as e:   # uncaught error: one readable line (where + why) in output and call log
        at = traceback.extract_tb(e.__traceback__)[-1]
        err = f'{script} {_CALL.get("verb") or ""}: {type(e).__name__}: {e} (at {os.path.basename(at.filename)}:{at.lineno})'
        print(err, file=sys.stderr)
    finally:
        sys.stderr = real_err
        if rc and not err:
            ls = [x.strip() for x in ''.join(said).splitlines() if x.strip()]
            err = next((x for x in ls if 'error:' in x), ls[0] if ls else None)   # argparse: usage first, the why after
        if clk:
            kitlog('clock', 'end', {**clk, 'rc': rc})
        kitlog('calls', 'end', {'pid': os.getpid(), 'rc': rc, 'ms': int((time.time() - t0) * 1000), **({'error': err[:300]} if err else {})})
    return rc

# ---- load: kit files, the reach graph
SKIP_DIRS = {'node_modules', '__pycache__', '.git', '.runtime', '.state', '.claude-runtime', 'worktrees', 'memory'}
# outside the graph: git / legal files, assets (README images, never loaded by agents)
REPO_ONLY = ('LICENSE', '.gitignore', '.gitattributes', '.github', 'assets', 'notes')
ASSETS = ('assets/', 'notes/')   # outside the per-file token budget and the file caps (a note: one fact, capped where it loads: START-BUDGET, NOTE-CAP)
# caps: content = read by agents / people; plumbing = read only by git, CI, harness
PLUMBING = ('LICENSE', '.gitignore', '.gitattributes', '.githooks/', '.github/', 'settings.json')

CONF_DOC = 'skills/crafty/references/configuration.md'   # every config key's row (lint CONFIG-UNDOC, scaffold, audit scan)
DOCS = ('README.md', 'FEATURES.md', 'SETUP.md', 'docs/')   # people's docs: README, FEATURES, SETUP ('docs/' reserved) (budget 'doc', no Files-index pointer)
REGISTRIES = ('skills/bossy/assets/formats.json', 'skills/bossy/tests/formats.json')   # kind -> entry; a reader loads one entry

def size_tokens(kdir, f):   # git blob size (LF: a CRLF checkout must not count more)
    """Estimate token count for file f under kdir using LF-normalized byte length / 4."""
    t = read(os.path.join(kdir, f))
    if f == CONF_DOC:   # the Configuration table is reference, read by lint and people, never loaded at start
        t = re.sub(r'(?ms)^## Configuration\n.*?(?=^## |\Z)', '', t)
    if osp.splitext(f)[1] in SEC_GEN and (mp := sec_parse(lines := t.split('\n'))):   # deliberate: a Sections: map is navigation, outside the content cap and the read sum
        i, j, tail = mp[0], mp[1], mp[4]
        t = '\n'.join(lines[:i] + ([tail.strip()] if tail else []) + lines[j + 1 + (f.endswith('.md') and lines[j + 1:j + 2] == ['']):])
    return len(t.encode('utf-8')) // 4

def cap_tokens(kdir, f, n):
    """The size a per-file cap judges: a registry's largest entry (the 'json' cap per kind, as when each kind was its own file)."""
    if f in REGISTRIES:
        with contextlib.suppress(ValueError, AttributeError):
            return max((len(json.dumps(v, indent=1, ensure_ascii=False).encode('utf-8')) // 4 for v in json.loads(read(os.path.join(kdir, f))).values()), default=0)
    return n

def counted_files(kdir):
    """Tracked files the budget counts: all but assets (a deletion not staged yet is gone)."""
    return [x for x in tracked(kdir) if not x.startswith(ASSETS) and osp.isfile(osp.join(kdir, x))]

def split_total(sizes):
    """(repo total, tests total) of {file: tokens}: INFO only; what agents load is capped per role (start_rows)."""
    tests = sum(n for f, n in sizes.items() if f.startswith('kitlib/tests/'))
    return sum(sizes.values()) - tests, tests

STANDING_MD = 'rules/standing-rules.local.md'   # never cut (owner 2026-12-01); in each role's start (owner 2026-12-03)

def start_local(k):
    """(local-only skill descriptions, rules/*.local.md + the org layer's rules/org/*.md + the notes view rules/notes/*.md) tokens: this
    machine's files that load at session start too (in start_rows), with start_standing. A linked worktree has none (git-ignored):
    the main clone's count."""
    tok = lambda s: (len(s.encode('utf-8')) + 3) // 4
    skills = sum(tok(frontmatter(k.texts.get(f'skills/{s}/SKILL.md', '')).get('description', '')) for s in k.skills if is_overlay(k, f'skills/{s}/SKILL.md'))
    base = main_clone(k.dir)
    rd = osp.join(base, 'rules')
    loc = [f'rules/{f}' for f in (sorted(os.listdir(rd)) if osp.isdir(rd) else []) if f.endswith('.local.md')]
    org = [osp.join(od, f) for od in (osp.join(rd, 'org'), osp.join(rd, 'notes')) for f in (sorted(os.listdir(od)) if osp.isdir(od) else []) if f.endswith('.md')]
    rules = sum(tok(t) for t in [read(osp.join(base, r)) or '' for r in loc if r != STANDING_MD] + [read(p) or '' for p in org] if 'paths' not in frontmatter(t))
    return skills, rules

def start_standing(k):
    """Tokens of the approved standing rules (decide rules writes them; every session loads them; never cut; a worktree: the main clone's)."""
    return (len((read(osp.join(main_clone(k.dir), STANDING_MD)) or '').encode('utf-8')) + 3) // 4

def step0_roles(k, agent, skill):
    """The --role values of the `note inject --event start` the agent file runs (else its skill's step 0; else agent + skill)."""
    for f in (f'agents/{agent}.md', f'skills/{skill}/SKILL.md'):
        got = re.findall(r'note inject (?:--event start )?--role ([\w,.-]+)', k.texts.get(f, '') or '')
        if got:
            return {r for g in got for r in g.split(',') if r}
    return {agent, skill}

def protected_start_lint(k, bad, over=None, mode=''):
    """lint START-BUDGET: a protected note the step-0 cap cuts, per manifest agent and devy phase (never cut silently; over: one mode's values)."""
    from _kit import notes
    for agent, m in (manifest(k.dir).get('agents') or {}).items():
        roles = sorted(r for r in step0_roles(k, agent, m.get('skill') or '') if r)
        for ph in [''] + list(PHASES.get(agent, {})):
            cut = notes.protected_cut(roles, ph, kit=k.dir, over=over)
            if cut:
                bad('START-BUDGET', f'agents/{agent}.md', f"{agent}{':' + ph if ph else ''}{' in mode ' + mode if mode else ''}: {len(cut)} protected note(s) cut by the step-0 cap "
                    f"(notes.cap.start {notes.start_cap(k.dir)} tokens, notes.START_MAX {notes.START_MAX} notes): {', '.join(n['level'] + '/' + n['id'] for n in cut[:5])}: "
                    'narrow their roles / phases, merge them, or raise the cap')

def main_start_lint(k, bad, over=None, mode=''):
    """lint START-BUDGET: the main session's SessionStart context (bound rules + ROUTER.md, notes.start_context) plus the status
    room over notes.START_TARGET chars (over the harness's HOOK_CAP only a 2 KB preview shows). Returns its chars."""
    from _kit import notes
    n = len(notes.start_context(k.texts.get('ROUTER.md', ''), notes.agent_roles('', k.dir), k.dir, over))
    if n + notes.STATUS_ROOM > notes.START_TARGET:
        bad('START-BUDGET', 'ROUTER.md', f"main session start context{' in mode ' + mode if mode else ''}: {n} chars + {notes.STATUS_ROOM} status "
            f'> {notes.START_TARGET} (hook cap {notes.HOOK_CAP}): move rarely used ROUTER.md text into its `<!-- at start: <pointer> -->` block, or narrow bound rules\' roles')
    return n

def note_tokens(k, roles, phase='', over=None):
    """Tokens of the roles' step 0: the real `note inject --event start` output for this kit (notes of every level; over: one mode's values)."""
    from _kit import notes
    return (len(notes.inject_start(sorted(r for r in roles if r), phase, kit=k.dir, over=over).encode('utf-8')) + 3) // 4

def mode_overlays(k):
    """{mode: its setting values} for each work mode (built-in + the person's saved) that sets a key some live note's `when` reads; the
    others start as the default does (one measure is enough)."""
    from _kit import notes
    keys = {p[0] for n in notes.live_notes(k.dir) for c in n.get('when') or [] if (p := notes.when_parse(c))}
    if not keys:
        return {}
    try:
        modes = plugin('modes').all_modes()
    except Exception:   # an unreadable personal layer: the built-ins still measure
        modes = plugin('modes').builtin_modes()
    return {m: e['set'] for m, e in modes.items() if isinstance(e, dict) and isinstance(e.get('set'), dict) and keys & set(e['set'])}

READ_TOP = 40   # crew skill "File inspection": the map lines first

def skill_start_tokens(k, agent, skill):
    """Tokens of the agent's skill at start: the whole SKILL.md, or, when the agent file names parts right after it (`"<heading or
    **bold** block>"`, `Steps a-b`, a table row id like E5), the top READ_TOP lines + those parts (what a ranged Read loads; a part
    that matches nothing: whole)."""
    text = (read(osp.join(k.dir, f'skills/{skill}/SKILL.md')) or '').replace('\r', '')
    m = re.search(rf'skills/{skill}/SKILL\.md` ((?:"[^"\n]+"|[Ss]teps? \d+(?:-\d+)?|[A-Z]\d+)(?:(?: and |, | )(?:"[^"\n]+"|[A-Z]\d+))*)', k.texts.get(f'agents/{agent}.md', '') or '')
    whole = (len(text.encode('utf-8')) + 3) // 4
    if not m:
        return whole
    ls, keep = text.split('\n'), set(range(min(READ_TOP, len(text.split('\n')))))
    for name, a, b, row in re.findall(r'"#*\s*([^"]+)"|[Ss]teps? (\d+)(?:-(\d+))?|\b([A-Z]\d+)\b', m.group(1)):
        if name:
            i = next((j for j, x in enumerate(ls) if re.match(rf'(#+ |\*\*){re.escape(name)}\b', x)), None)
            lv = len(ls[i]) - len(ls[i].lstrip('#')) if i is not None else 0
            stop = (lambda x: re.match(rf'#{{1,{lv}}} ', x)) if lv else (lambda x: x.startswith(('#', '**')))
        elif a:
            s0 = next((j for j, x in enumerate(ls) if re.match(r'#+ .*\bSteps\b', x)), 0)   # the numbered list under the Steps heading
            i = next((j for j in range(s0, len(ls)) if ls[j].startswith(f'{a}. ')), None)
            stop = lambda x, b=str(int(b or a) + 1): x.startswith((f'{b}. ', '#'))
        else:
            i = next((j for j, x in enumerate(ls) if x.startswith(f'| {row} |')), None)
            stop = lambda x: True
        if i is None:
            return whole
        j = i + 1
        while j < len(ls) and not stop(ls[j]):
            j += 1
        keep |= set(range(i, j))
    return (len('\n'.join(ls[j] for j in sorted(keep)).encode('utf-8')) + 3) // 4

def start_rows(k, over=None):
    """[(role, always, own)]: tokens a role loads at start: always-loaded files (CLAUDE.md, AGENTS.md, rules, local rules too; omitClaudeMd: none) + every
    skill description, then its agent file, its skill and its step-0 notes (note_tokens; over: one mode's values). Everything else loads
    later, through a pointer."""
    tok = lambda s: (len(s.encode('utf-8')) + 3) // 4
    ftok = lambda rel: tok(read(osp.join(k.dir, rel)) or '')   # the file as stored (k.texts inlines CLAUDE.md's @AGENTS.md)
    rules = [f for f in k.files if re.match(r'rules/[^/]+\.md$', f) and not f.endswith('.local.md') and 'paths' not in frontmatter(k.texts.get(f, ''))]
    descs = sum(tok(frontmatter(k.texts.get(f'skills/{s}/SKILL.md', '')).get('description', '')) for s in k.skills)
    always = descs + ftok('CLAUDE.md') + ftok('AGENTS.md') + sum(ftok(r) for r in rules) + start_local(k)[1] + start_standing(k)
    rows = []
    for agent, m in (manifest(k.dir).get('agents') or {}).items():
        skill = m.get('skill') or ''
        fm = frontmatter(k.texts.get(f'agents/{agent}.md', ''))
        own = ftok(f'agents/{agent}.md') + (skill_start_tokens(k, agent, skill) if skill else 0) + sum(ftok(f'skills/{s}/SKILL.md') for s in re.findall(r'[\w-]+', fm.get('skills') or '') if s != skill) + note_tokens(k, step0_roles(k, agent, skill), over=over)
        omit = fm.get('omitClaudeMd') == 'true'
        rows.append((agent, descs if omit else always, own))
    return rows


def start_kit_rows(k):
    """{role: start tokens from kit files only}: start_rows less this machine's local files, standing rules, step-0 notes and
    tools grants (kit.local.json tools.roles, smudged into agents/*.md) (the same on every clone)."""
    tok = lambda s: (len(s.encode('utf-8')) + 3) // 4
    loc_skills, loc_rules = start_local(k)
    out = {}
    for role, always, own in start_rows(k):
        m = (manifest(k.dir).get('agents') or {}).get(role) or {}
        omit = frontmatter(k.texts.get(f'agents/{role}.md', '')).get('omitClaudeMd') == 'true'
        raw = read(osp.join(k.dir, 'agents', f'{role}.md')) or ''
        grants = tok(raw) - tok(set_tools_line(raw, role_tools(role, k.dir) or ''))
        out[role] = always + own - (loc_skills or 0) - (0 if omit else (loc_rules or 0) + start_standing(k)) - note_tokens(k, step0_roles(k, role, m.get('skill') or '')) - grants
    return out


def start_growth(k):
    """lint START-GROWTH (owner 2026-12-10: no start-token growth): [(role, now, baseline)] over _manifest.caps.start; none set: []."""
    base = (manifest(k.dir).get('caps') or {}).get('start') or {}
    return [(r, n, base[r]) for r, n in start_kit_rows(k).items() if isinstance(base.get(r), int) and n > base[r]]

# buildy.js PH: a fresh devy per phase (crafty steps); its notes: the unphased ones + its phase's (note inject --phase; code and local read every phase, ship only its own)
PHASES = {'devy': {'code': 0, 'local': 5, 'ship': 6}}
def phase_rows(k, over=None):
    """[(role:phase, always, own)]: a phased role's start per phase: agent file, skill, its lessons for that phase and the entry
    doc the phase prompt names: a Files-index doc whose step range starts at the phase's first step (ship: ship.md); docs read
    later in the phase (templates.md, testing.md, envy) count in READ-BUDGET. Lint START-BUDGET, like start_rows."""
    tok = lambda s: (len(s.encode('utf-8')) + 3) // 4
    rows, base = [], {r: (a, o) for r, a, o in start_rows(k, over)}
    for role, phases in PHASES.items():
        skill = ((manifest(k.dir).get('agents') or {}).get(role) or {}).get('skill') or ''
        if role not in base:
            continue
        always, own = base[role]
        roles = step0_roles(k, role, skill)
        full = note_tokens(k, roles, over=over)
        for ph, first in phases.items():
            docs = sum(tok(read(osp.join(k.dir, f)) or '') for n, when, hits in k.index.get(skill, []) for f in hits[:1]
                       if f.endswith('.md') and (m := re.search(r'\bsteps? (\d+)(?:-\d+)?\b', when)) and int(m.group(1)) == first and first)
            rows.append((f'{role}:{ph}', always, own - full + note_tokens(k, roles, ph, over) + docs))
    return rows

def phase_sync(k):
    """Phases PHASES names that workflows/buildy.js PH no longer prompts (`PHASE <name>`): START-BUDGET would measure a ghost."""
    wf = k.texts.get('workflows/buildy.js') or ''
    return [f'{r}:{p}' for r, ps in PHASES.items() for p in ps if wf and f'PHASE {p} ' not in wf]
def instr_cap(kdir, key='cap'):
    """budget.instructions.<key>, the layers (org < user < machine) over kit.example.json: cap = kit-instruction tokens one agent may
    hold (the hard max: supervise ACT + handoff), start = a role's kit files at start (START-BUDGET), skillAlways = a SKILL.md (BUDGET skill)."""
    from _kit import config as kit_config
    dflt = {'cap': 50000, 'start': 12000, 'skillAlways': 3000, 'watchAt': 0.6}[key]   # only a kit.example.json without the key
    try:
        dflt = type(dflt)(json.loads(read(osp.join(kdir, PATHS_JSON)))['budget']['instructions'][key])
    except Exception:
        pass
    try:
        return type(dflt)(kit_config.setting(f'budget.instructions.{key}', dflt, kdir))
    except (TypeError, ValueError):
        return dflt

def instr_target(kdir):
    """watchAt x cap (30k): what a role's start + every doc its skill can read may total (READ-BUDGET); live: supervise WATCH."""
    return int(instr_cap(kdir) * instr_cap(kdir, 'watchAt'))

def read_rows(k, sizes):
    """[(role, start + required reads, largest reads)]: the worst case of one run: its start, every doc of its skill folder,
    templates.md and the path notes its Reads and Edits may add (notes.SESSION_CAP) (lint READ-BUDGET)."""
    from _kit import notes
    rows = []
    for role, always, own in start_rows(k):
        skill = (manifest(k.dir).get('agents') or {}).get(role, {}).get('skill') or ''
        docs = {f: n for f, n in sizes.items() if skill and f.startswith(f'skills/{skill}/') and f.endswith('.md') and not f.endswith('SKILL.md')}
        docs['skills/crafty/references/templates.md'] = sizes.get('skills/crafty/references/templates.md', 0)
        rows.append((role, always + own + sum(docs.values()) + notes.SESSION_CAP, [f for f, _ in sorted(docs.items(), key=lambda x: -x[1])]))
    return rows
# token budgets (UTF-8 bytes / 4), kit-admin.md "Hard rules"; skill = its always-part (budget.instructions.skillAlways): the rest in references
BUDGETS = {'always': 3500, 'skill': 3000, 'agent': 2400, 'rule': 900, 'template': 2600, 'templates': 4000, 'doc': 7000,
  'workflow': 17000, 'ps1': 58000, 'py': 77000, 'mjs': 8000, 'json': 7500, 'config': 11100, 'tests': 16000, 'desc': 22700}   # each cap = measured size + headroom (tests: owner 2026-11-27); why each moved: git log -S on this line

BUNDLE_SRC = re.compile(r'workflows/([\w-]+)/p\d+-[^/]+\.js$')   # a workflow's source module; kitbag.py bundle joins them into workflows/<name>.js

def is_bundle(f, files=None):
    """A generated workflow (workflows/<name>.js with sources in workflows/<name>/): no cap of its own, its sources have it."""
    return bool(re.match(r'workflows/[\w-]+\.js$', f)) and (any(BUNDLE_SRC.match(x) and x.startswith(f[:-3] + '/') for x in files)
                                                         if files is not None else osp.isdir(osp.join(KIT_DIR, f[:-3])))

def budget_type(f, files=None):
    """The BUDGETS key of a tracked kit file (relative, /), None = no per-file cap (CLAUDE.md, AGENTS.md: the 'always' cap; a bundle)."""
    b = osp.basename(f)
    if f in ('CLAUDE.md', 'AGENTS.md') or is_bundle(f, files):
        return None
    if f == 'ROUTER.md':   # the main session's start, one SessionStart hook output
        return 'always'
    if f.startswith('kitlib/tests/'):
        return 'tests'
    if b == 'SKILL.md':
        return 'skill'
    if f.startswith('agents/'):
        return 'agent'
    if f.startswith('rules/'):
        return 'rule'
    if f.startswith(DOCS):
        return 'doc'
    if f == 'skills/crafty/references/templates.md':   # every template + Writing standards
        return 'templates'
    if f.startswith('workflows/'):
        return 'workflow'
    if f == PATHS_JSON:   # every config key's sample + doc, read on demand (never at start)
        return 'config'
    if f == 'kitlib/bossy/settings.desc.json':   # a line per setting (dashboard, settings list); agents edit one line, never load it whole
        return 'desc'
    if f.endswith('.md'):
        return 'template'
    ext = osp.splitext(f)[1][1:]
    return ext if ext in BUDGETS else None
# files allowed raw runtime paths (lint RUNTIME-RAW)
PATHS_JSON = 'kitlib/crafty/kit.example.json'
RESULTS_PY = 'kitlib/pokey/lib/results.py'   # RESULT_ROW_KEYS: the rows pokey results patch takes
PATH_HELPERS = {PATHS_JSON, 'kitlib/crafty/devtools.py', 'kitlib/pokey/lib/browser.py', 'kitlib/bossy/kitbag.py', 'kitlib/crafty/spec.py',
                'kitlib/bossy/ctx_hook.py', 'kitlib/_kit/paths.py'}   # a per-call hook: no helper import (lib/browser.py loads puppeteer)
TEXT_EXT = ('.md', '.py', '.js', '.json', '.html', '.txt', '.sh', '.yml', '.yaml', '.ini')
JUNK_EXT = ('.apk', '.aab', '.log', '.zip', '.tmp')
RESERVED = {'nul', 'con', 'prn', 'aux'}
BLOCKS = ('Load when', 'Not when', 'Hands off to', 'Files')
FUZZY = re.compile(r'(?<!")read (it |this )?(only )?when (you need|needed)|\(read only when', re.I)   # quoted = named, not used
IMPORT_RE = re.compile(r'^@([\w./-]+\.md)\s*$', re.MULTILINE)

def resolve_imports(text, base_dir, _seen=None):
    """Expand Claude Code's `@<path>.md` import lines (CLAUDE.md -> AGENTS.md) so text checks see what Claude Code loads."""
    seen = _seen if _seen is not None else set()

    def repl(m):
        path = m.group(1)
        if path in seen:
            return ''
        full = osp.join(base_dir, path)
        if not osp.isfile(full):
            return m.group(0)
        seen.add(path)
        return resolve_imports(read(full), base_dir, seen)

    return IMPORT_RE.sub(repl, text)

def read(p, raw=False):
    """File text with LF line endings (a core.autocrlf clone checks out CRLF); raw=True keeps them (WF-CRLF)."""
    try:
        with open(p, encoding='utf-8', errors='replace', newline='') as f:
            text = f.read()
    except OSError:
        return ''
    return text if raw else text.replace('\r\n', '\n')

def frontmatter(text):
    """Parse YAML-style frontmatter key/value pairs from markdown header block."""
    m = re.match(r'^---\s*\n(.*?)\n---', text, re.S)
    fm, key = {}, None
    if not m:
        return fm
    for line in m.group(1).splitlines():
        mm = re.match(r'^([\w-]+):\s*(.*)$', line)
        if mm:
            key, val = mm.group(1), mm.group(2).strip()
            fm[key] = '' if val in ('>-', '>', '|', '|-') else val.strip('"\'')
        elif key and line.startswith((' ', '\t')):
            fm[key] = (fm[key] + ' ' + line.strip().strip('"\'')).strip()
    return fm

def section(text, heading):
    m = re.search(r'^##\s+' + re.escape(heading) + r'.*?$(.*?)(?=^##\s|\Z)', text, re.S | re.M)
    return m.group(1) if m else None

def conf_rows(kdir):
    """{'a, b': meaning}: the CONF_DOC Configuration table, the one config key doc (kit.example.json `_readme` covers the rest)."""
    out = {}
    for line in (section(read(osp.join(kdir, CONF_DOC)) or '', 'Configuration') or '').splitlines():
        cells = line.split(' | ', 2)   # names | example | meaning (a pipe inside backticks stays in its cell)
        if line.startswith('| `') and len(cells) == 3:
            names = ', '.join(re.findall(r'`([^`]+)`', cells[0]))
            out[names] = html.unescape(cells[2].rstrip().rstrip('|').rstrip())
    return out

def norm(s):
    return re.sub(r'\s+', ' ', re.sub(r'[`*_]', '', s)).strip().lower()

def table_rows(text):
    """Data rows of the Markdown tables in text, as lists of cells (each table's header row and separator skipped)."""
    rows = [l for l in (text or '').splitlines() if l.startswith('|')]
    out, sep = [], lambda l: re.match(r'^\|[\s:|-]+\|?$', l)
    for i, l in enumerate(rows[1:], 1):
        if sep(l) or (i + 1 < len(rows) and sep(rows[i + 1])):
            continue
        out.append([c.strip() for c in l.strip().strip('|').split('|')])
    return out

class Kit:
    """Everything load() reads (annotated for editors and type checkers)."""
    dir: str
    repo_files: List[str]
    all: List[str]
    junk: List[Tuple[str, str]]
    local_rules: List[str]
    files: List[str]
    fileset: Set[str]
    local_only: List[str]
    org_skills: List[str]
    skills: List[str]
    agents: Dict[str, str]
    workflows: Dict[str, str]
    texts: Dict[str, str]
    router: Optional[str]
    org_rows: str
    index: Dict[str, list]

_MAIN_CLONE = {}

def main_clone(d):
    """Main worktree of the repo holding d (d itself if not a linked worktree or git fails); a top folder reads .git, once per process."""
    d = osp.abspath(d)
    key = osp.normcase(d)
    if key in _MAIN_CLONE:
        return _MAIN_CLONE[key]
    dot, common = osp.join(d, '.git'), None
    if osp.isdir(dot):
        common = dot
    elif osp.isfile(dot):   # a linked worktree: gitdir: <main>/.git/worktrees/<name>, its commondir file points back (each config lookup ran git rev-parse: 800 git.exe per lint)
        try:
            with open(dot, encoding='utf-8') as f:
                gd = f.read().strip().split('gitdir:', 1)[-1].strip()
            gd = gd if osp.isabs(gd) else osp.join(d, gd)
            with open(osp.join(gd, 'commondir'), encoding='utf-8') as f:
                cd = f.read().strip()
            common = cd if osp.isabs(cd) else osp.join(gd, cd)
        except OSError:
            common = None
    if common is None:
        rc, out, _ = git(d, 'rev-parse', '--path-format=absolute', '--git-common-dir', timeout=20)   # param-ok: hang bound
        common = out if rc == 0 and out else None
    _MAIN_CLONE[key] = osp.dirname(osp.normpath(common)) if common else d
    return _MAIN_CLONE[key]

def stray_live(d, minutes=60, cap=2000):
    """True when a file or folder under d changed in the last `minutes` (a bounded walk: at most `cap` files)."""
    if stray_link(d):
        return False   # a junction into the kit runtime: its fresh files are the kit's own writes (a stuck WARN, 2026-11-23)
    cut, n = time.time() - minutes * 60, 0
    for root, _, files in os.walk(d):
        with contextlib.suppress(OSError):
            if os.path.getmtime(root) > cut:
                return True   # a live run's fresh, still empty cache/ or tmp/ (blocked unrelated commits, 2026-12-04)
        for f in files:
            n += 1
            with contextlib.suppress(OSError):
                if os.path.getmtime(osp.join(root, f)) > cut:
                    return True
            if n >= cap:
                return False
    # a process still sits in it (Windows: its cwd; 2026-11-27 an agent shell held a removed worktree's runtime): live too
    probe = d.rstrip('\\/') + '.held-probe'
    try:
        os.rename(d, probe)
    except OSError:
        return os.name == 'nt'
    os.rename(probe, d)
    return False


def stray_link(d):
    """True when d is a symlink or a Windows junction."""
    return osp.islink(d) or getattr(osp, 'isjunction', lambda _: False)(d)


def stray_runtimes(kit):
    """<workspace>/.runtime folders up to 3 levels deep that are no kit checkout's own (an installed <workspace>/.claude only)."""
    main = main_clone(kit)
    if osp.basename(osp.normpath(main)) != '.claude':
        return []
    ws, rt, out = osp.dirname(osp.normpath(main)), MAP['runtimeDir'], []
    level = [ws]
    for depth in range(3):
        out += [osp.join(d, rt) for d in level if osp.isdir(osp.join(d, rt)) and not any(   # a kit checkout (before or after the kitlib split)
            osp.isfile(osp.join(d, r, 'crafty', n)) for r in ('kitlib', 'skills') for n in ('crafty.py', 'kit.example.json'))]
        nxt = []
        for d in level if depth < 2 else []:
            with contextlib.suppress(OSError):
                nxt += [osp.join(d, x) for x in os.listdir(d) if x not in SKIP_DIRS and osp.isdir(osp.join(d, x))]
        level = nxt
    return [p for p in out if osp.normcase(osp.abspath(p)) != osp.normcase(osp.abspath(runtime_dir(main)))]

def load(kit):
    """Load tracked repository files and parsed metadata for kit into a Kit snapshot."""
    k = Kit()
    k.dir = osp.abspath(kit)
    ign = [l.strip() for l in read(osp.join(k.dir, '.gitignore')).splitlines() if l.strip() and not l.startswith('#')]

    def ignored(rel):
        parts = rel.split('/')
        for pat in ign:
            anchored = pat.startswith('/')
            pat = pat.lstrip('/').replace('**/', '')
            if pat.endswith('/'):
                d = pat.rstrip('/')
                if '/' in d or anchored:
                    if rel.startswith(d + '/') or fnmatch.fnmatch(rel, d + '/*'):
                        return True
                elif any(fnmatch.fnmatch(p, d) for p in parts[:-1]):
                    return True
            elif '/' in pat or anchored:
                if fnmatch.fnmatch(rel, pat):
                    return True
            elif fnmatch.fnmatch(parts[-1], pat):
                return True
        return False

    allf, junk, repo_files = [], [], []
    for d, dirs, fs in os.walk(k.dir):
        top = osp.relpath(d, k.dir) == '.'
        skip = (SKIP_DIRS if top else SKIP_DIRS - {'.runtime', '.state', '.claude-runtime', 'worktrees', 'memory'}) | {'org'}   # runtime, harness worktrees, memory: kit root only; org: the org layer, rules/org its link
        dirs[:] = [x for x in dirs if x not in skip]
        for f in fs:
            rel = osp.relpath(osp.join(d, f), k.dir).replace('\\', '/')
            if rel.split('/')[0] in REPO_ONLY:
                repo_files.append(rel)
            elif rel == '.git':   # a worktree's .git file
                continue
            elif f.lower() in RESERVED:
                junk.append((rel, 'reserved-name file (delete it)'))
            elif f.lower().endswith(JUNK_EXT):
                junk.append((rel, 'runtime output among the kit files (runtime belongs in <kit>/.runtime: paths.kit_path; delete it once unused)'))
            else:
                allf.append(rel)
    k.all = sorted(allf)
    k.repo_files = sorted(repo_files)
    k.junk = junk
    k.local_rules = [f for f in k.all if re.match(r'rules/[^/]+\.local\.md$', f)]
    try:
        lj = osp.join(k.dir, 'skills', 'crafty', 'kit.local.json')
        if not osp.isfile(lj):
            lj = osp.join(main_clone(k.dir), 'skills', 'crafty', 'kit.local.json')
        cfg = json.loads(read(lj) or '{}')
        k.local_only = [p.replace('\\', '/').rstrip('/') for p in cfg.get('localOnly', [])]
    except ValueError:
        k.local_only = []
    osk = osp.join(org_dir(k.dir), 'skills')   # org skills: linked into skills/ by setup (lib/kit_admin.py Update-KitOrgSkills), never published
    k.org_skills = sorted(n for n in (os.listdir(osk) if osp.isdir(osk) else []) if osp.isfile(osp.join(osk, n, 'SKILL.md')))
    tracked = git(k.dir, 'ls-files', '--', *[f'skills/{n}' for n in k.org_skills], timeout=20)[1].splitlines() if k.org_skills else []   # param-ok: hang bound
    k.local_only += [f'skills/{n}' for n in k.org_skills if f'skills/{n}' not in k.local_only and not any(t.startswith(f'skills/{n}/') for t in tracked)]   # a kit-tracked skill of that name stays public
    # published files + local overlay (local skills, project profiles); not configs, state, shims, other git-excluded strays
    gi = git_ignored(k.dir, k.all)
    k.files = sorted(f for f in k.all if (f in k.local_rules or not (ignored(f) or (f in gi and not is_overlay(k, f)))))
    k.fileset = set(k.files)
    k.skills = sorted({f.split('/')[1] for f in k.files if re.match(r'skills/[^/]+/SKILL\.md$', f)})
    k.agents = {f[7:-3]: f for f in k.files if re.match(r'agents/[^/]+\.md$', f)}
    als = {a for w in ((manifest(k.dir) or {}).get('workflows') or {}).values() for a in (w or {}).get('aliases') or []}   # BUNDLE-STALE checks an alias
    k.workflows = {f[10:-3]: f for f in k.files if re.match(r'workflows/[^/]+\.js$', f) and f[10:-3] not in als}
    k.texts = {f: read(osp.join(k.dir, f)) for f in k.files if f.lower().endswith(TEXT_EXT)}
    for f in k.texts:
        if f.lower().endswith('.md'):
            k.texts[f] = resolve_imports(k.texts[f], k.dir)
    claude = k.texts.get('CLAUDE.md', '')
    k.router = section(k.texts['ROUTER.md'], 'Router') if 'ROUTER.md' in k.texts else section(claude, 'Router')   # main session only
    ord_ = osp.join(org_dir(k.dir), 'rules')   # the org layer's rules (SETUP.md "Org layer"), then personal rules/*.local.md
    org_rules = [read(osp.join(ord_, f)) for f in sorted(os.listdir(ord_)) if f.endswith('.md')] if osp.isdir(ord_) else []
    k.org_rows = ''.join(section(t, 'Org router rows') or '' for t in org_rules + [k.texts.get(r, '') for r in k.local_rules]) + ''.join('\n' + n['body'] for n in importlib.import_module('_kit.notes').live_notes(k.dir) if n['id'] == 'org-router')   # + migrated rows
    k.index = {}   # skill -> [(entry as written, when-cell, [matching files])]
    for s in k.skills:
        base = f'skills/{s}/'
        text = k.texts.get(base + 'SKILL.md', '')
        m = re.search(r'^\*\*Files:?\*\*[^\n]*\n(?:[ \t]*\n)*((?:\|.*\n?)+)', text, re.M)
        entries = []
        for cells in table_rows(m.group(1) if m else ''):
            if len(cells) < 2 or cells[0].lower() in ('file', 'files'):
                continue
            for n in re.findall(r'`([^`]+)`', cells[0]):
                n = n.strip()
                if n.startswith('<kit>/'):   # a kit-level file bound to a skill step
                    hits = [f for f in k.files if f == n[6:]]
                    entries.append((n, cells[1], hits))
                    continue
                pat = re.sub(r'<[^>]+>', '*', n)
                hits = [f for f in k.files for b in (base, 'kitlib' + base[6:]) if f.startswith(b) and fnmatch.fnmatch(f[len(b):], pat)]
                entries.append((n, cells[1], hits))
        k.index[s] = entries
    return k

def skill_of(f):   # a skill's code lives in kitlib/<skill>/ (same depth as its docs in skills/<skill>/)
    return f.split('/')[1] if (f.startswith('skills/') or f.startswith('kitlib/') and not f.startswith('kitlib/tests/')) and f.count('/') >= 2 else None

def is_overlay(k, f):
    """An org-only file (*.local.*, a kit.local.json localOnly path): never published, never registered."""
    return '.local.' in osp.basename(f) or any(f == p or f.startswith(p + '/') for p in k.local_only)

def file_kind(f, texts, hook_targets):
    """Classify a tracked kit path into rule/code/doc/hook/asset categories for linting."""
    b = osp.basename(f)
    if f in ('CLAUDE.md', 'AGENTS.md', 'ROUTER.md'):
        return 'root'
    if f.startswith(DOCS):
        return 'doc'
    if f.startswith('.githooks/') or f in hook_targets:
        return 'hook'
    if f.startswith('kitlib/tests/'):
        return 'script'
    if f.startswith('examples/') or b == 'templates.md' or '/templates/' in f:
        return 'template'
    if f.startswith('rules/'):
        return 'rule-scoped' if 'paths' in frontmatter(texts.get(f, '')) else 'rule'
    if b.startswith('settings') and b.endswith('.json') and '/' not in f:
        return 'settings'
    if f.startswith('agents/'):
        return 'agent'
    if f.startswith('workflows/'):
        return 'workflow'
    if b == 'SKILL.md':
        return 'skill'
    if b == 'HISTORY.md':
        return 'history'
    if '/reference/' in f or '/references/' in f:
        return 'reference'
    if '.example.' in b or b.endswith('.local.json'):
        return 'config'
    if f.endswith(('.py', '.js', '.sh')):
        return 'script'
    return 'other'

def graph(k):
    """Kit files as nodes and the references between them as typed edges; reach = how a file is found from CLAUDE.md."""
    texts, fileset = k.texts, k.fileset
    by_base = defaultdict(list)
    for f in k.files:
        by_base[osp.basename(f).lower()].append(f)
    hook_targets = set()
    try:
        for blocks in (json.loads(texts.get('settings.json', '{}') or '{}').get('hooks') or {}).values():
            for h in (h for b in blocks for h in b.get('hooks', [])):
                m = re.search(r'\.claude[\\/]([\w./\\-]+\.(?:ps1|py|js|sh))', ' '.join([h.get('command', '')] + list(h.get('args', []))))
                if m and m.group(1).replace('\\', '/') in fileset:
                    hook_targets.add(m.group(1).replace('\\', '/'))
    except ValueError:
        pass
    nodes = {f: {'kind': file_kind(f, texts, hook_targets), 'local': is_overlay(k, f)} for f in k.files}
    always = {f for f, n in nodes.items() if n['kind'] in ('root', 'rule')}
    edges = {}

    def etype(src, dst):
        ks, kd = nodes[src]['kind'], nodes[dst]['kind']
        if ks == 'settings' and kd == 'hook':
            return 'hook'
        if src in always and kd in ('skill', 'workflow', 'agent'):
            return 'route'
        if ks == 'rule-scoped' and kd in ('skill', 'workflow', 'agent', 'reference', 'script'):
            return 'scoped'
        if ks == 'workflow' and kd == 'agent':
            return 'spawn'
        if ks == 'history':
            return 'mention'
        if ks == 'skill' and skill_of(dst) == skill_of(src):
            return 'index'
        if kd == 'skill':
            return 'loads'
        if ks in ('script', 'hook') and kd in ('script', 'hook'):
            return 'calls'
        if ks in ('reference', 'template') and skill_of(src) == skill_of(dst) and kd in ('reference', 'template', 'script'):
            return 'index'
        if ks == 'doc' and kd == 'doc':   # README indexes the other people's docs
            return 'index'
        return 'mention'

    def add(src, dst, typ=None):
        if src != dst and dst in nodes:
            if typ:
                edges[(src, dst)] = typ
            else:
                edges.setdefault((src, dst), etype(src, dst))

    for f, n in nodes.items():   # the harness loads settings and rules with CLAUDE.md
        if n['kind'] in ('settings', 'rule', 'rule-scoped') and 'CLAUDE.md' in nodes:
            add('CLAUDE.md', f, 'route')
    for s, entries in k.index.items():   # Files index = explicit path into a skill (globs cover overlay files)
        for _, _, hits in entries:
            for h in hits:
                add(f'skills/{s}/SKILL.md', h, 'index')
    if 'CLAUDE.md' in nodes and 'AGENTS.md' in nodes:
        add('CLAUDE.md', 'AGENTS.md', 'import')
    if 'CLAUDE.md' in nodes and 'ROUTER.md' in nodes:   # the main session's SessionStart (bossy.py health) adds it
        add('CLAUDE.md', 'ROUTER.md', 'import')
    router_file = next(f for f in ('ROUTER.md', 'AGENTS.md', 'CLAUDE.md') if f in nodes or f == 'CLAUDE.md')
    for cells in table_rows(k.router or ''):
        target = ' '.join(cells[2:3])
        for s in k.skills:
            if re.search(r'`' + re.escape(s) + r'[`\s]', target):
                add(router_file, f'skills/{s}/SKILL.md', 'route')
        for w, p in k.workflows.items():
            if '/' + w in target:
                add(router_file, p, 'route')
        for a, p in k.agents.items():
            if '`' + a + '`' in target:
                add(router_file, p, 'route')
    path_rx = re.compile(r'[\w./\\<>*{}$-]*?([\w.-]+\.(?:md|py|js|json|html|txt|sh|ini))\b')
    for src, text in texts.items():
        sdir = osp.dirname(src)
        for m in path_rx.finditer(text):
            full = m.group(0).replace('\\', '/').strip('`\'"()[],:;')
            hit = next((c for c in (osp.normpath(osp.join(sdir, full)).replace('\\', '/'), re.sub(r'^.*?\.claude/', '', full),
               ('skills/' + full.split('skills/', 1)[1]) if 'skills/' in full else None, ('kitlib/' + full.split('kitlib/', 1)[1]) if 'kitlib/' in full else None,
               *([f'{r}/{skill_of(src)}/{full}' for r in ('kitlib', 'skills')] if skill_of(src) else [])) if c and c in fileset), None)   # a skill's docs <-> its kitlib code
            if not hit:   # a bare name: the only file so named, or the one in the same skill
                hits = by_base.get(m.group(1).lower(), [])
                same = [h for h in hits if skill_of(h) and skill_of(h) == skill_of(src)]
                hit = (same or hits or [None])[0] if (len(hits) == 1 or same) else None
            if hit:
                add(src, hit)
        for name, f in [(s, f'skills/{s}/SKILL.md') for s in k.skills] + list(k.agents.items()):
            if re.search(r'(?<![\w-])' + re.escape(name) + r'(?![\w-])', text):
                add(src, f)
        for name, f in k.workflows.items():
            if re.search(r'(?<![\w-])/?' + re.escape(name) + r'(?![\w-])', text):
                add(src, f)
    for tgt in hook_targets:
        if 'settings.json' in nodes:
            edges[('settings.json', tgt)] = 'hook'
    for f in nodes:   # kitlib/tests/kit_tests.py runs every kitlib/tests/<area>/test_*.py (a glob, no names)
        if re.match(r'kitlib/tests/[^/]+/test_[^/]+\.py$', f):
            add('kitlib/tests/kit_tests.py', f, 'calls')
        elif re.match(r'kitlib/_kit/vendors/[^/]+\.py$', f):   # adapters.load imports a vendor by kind + name (no literal path)
            add('kitlib/_kit/adapters.py', f, 'calls')
        elif (m := BUNDLE_SRC.match(f)):   # a workflow's sources: its bundle is built from them (kitbag.py bundle)
            add(f'workflows/{m.group(1)}.js', f, 'index')
    for w, wm in ((manifest(k.dir) or {}).get('workflows') or {}).items():   # an alias: kitbag.py bundle copies its target
        for a in (wm or {}).get('aliases') or []:
            if f'workflows/{a}.js' in nodes:
                add(f'workflows/{w}.js', f'workflows/{a}.js', 'index')
    entries = [f for f in ('CLAUDE.md',) if f in nodes] or [f for f, n in nodes.items() if n['kind'] == 'root']   # ONE root
    out = defaultdict(list)
    for (a, b), typ in edges.items():
        out[a].append((b, typ))

    def reach(start, follow):
        seen, q = set(start), deque(start)
        while q:
            for nxt, typ in out[q.popleft()]:
                if follow(typ) and nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        return seen
    structural = reach(entries, lambda typ: typ != 'mention')
    anyhow = reach(structural, lambda typ: True)
    from_skill = reach([f for f, n in nodes.items() if n['kind'] == 'skill'], lambda typ: typ != 'mention')   # lint ORPHAN-DOC
    for f, n in nodes.items():
        n['reach'] = 'entry' if f in entries else 'structural' if f in structural else 'mention-only' if f in anyhow else 'none'
        n['from_skill'] = f in from_skill
    return {'nodes': nodes, 'edges': edges}

# ---- lint: the checks (problem codes: kit-admin.md)
def js_names(src, tmpl=None):
    """Workflow source with comments and literal text blanked, template ${} code and line breaks kept (tmpl: gets the line breaks inside template text)."""
    out, i, n, stack = [], 0, len(src), []   # stack: 'T' template text, '$' a ${ } in it, '{' a code brace
    while i < n:
        c, c2 = src[i], src[i:i + 2]
        if stack and stack[-1] == 'T':
            if c == '\\':
                out.append('  '); i += 2; continue
            if c == '`':
                stack.pop()
            elif c2 == '${':
                stack.append('$'); out.append('  '); i += 2; continue
            if c == '\n' and tmpl is not None:
                tmpl.add(i)   # the output keeps every offset: i is its offset there too
            out.append('\n' if c == '\n' else ' '); i += 1; continue
        if c2 in ('//', '/*'):
            j = src.find('\n' if c2 == '//' else '*/', i + 2); j = n if j < 0 else j + (0 if c2 == '//' else 2)
            out.append(re.sub(r'[^\n]', ' ', src[i:j])); i = j; continue
        if c in '\'"':
            j = i + 1
            while j < n and src[j] != c and src[j] != '\n':
                j += 2 if src[j] == '\\' else 1
            out.append('0' + ' ' * (j - i)); i = j + 1; continue   # a value stand-in: a later / divides
        if c == '/' and re.search(r'(?:^|[(,=:\[!&|?{};+\-*%<>~^]|\breturn|\btypeof)\s*$', ''.join(out[-40:])):   # a regex literal
            j, cls = i + 1, False
            while j < n and src[j] != '\n' and (cls or src[j] != '/'):
                cls = (cls or src[j] == '[') and src[j] != ']'
                j += 2 if src[j] == '\\' else 1
            j += 1
            while j < n and (src[j].isalnum() or src[j] in '_$'):   # its flags
                j += 1
            out.append('0' + ' ' * (j - i - 1)); i = j; continue
        if c == '`':
            stack.append('T')
        elif c == '{':
            stack.append('{')
        elif c == '}' and stack:
            c = ' ' if stack.pop() == '$' else c
        out.append(c); i += 1
    return ''.join(out)

def js_tdz(src):
    """(line, name, used at): a const / let that code running earlier in the same body reaches, directly or through the functions
    it calls (the temporal dead zone: 'Cannot access X before initialization'). The file, each function / method body and each
    block is its own body; class bodies and object literals only hold bodies (their methods run when called)."""
    tmpl = set()
    code = js_names(src, tmpl)
    n, depth, pair, kids, stack = len(code), [0] * (len(code) + 1), {}, {}, []   # depth before each offset; { -> its }; { -> the { inside it
    for i, ch in enumerate(code):
        depth[i + 1] = depth[i] + (ch in '([{') - (ch in ')]}' and bool(stack))
        if ch in '([{':
            if ch == '{':
                kids.setdefault(next((o for o in reversed(stack) if code[o] == '{'), -1), []).append(i)
            stack.append(i)
        elif ch in ')]}' and stack:
            pair[stack.pop()] = i
    line = lambda pos: code.count('\n', 0, pos) + 1

    def kind(o):   # what the { at o opens: 'run' (function, method, block: its statements run in order) or 'members' (class, object)
        pre = code[max(0, o - 300):o].rstrip()
        if pre.endswith((')', '=>')) or re.search(r'(?:^|[^\w$.])(?:else|try|finally|do)$', pre):
            return 'run'   # if / for / catch (...) {, name(...) {, => { and else / try { alike
        if re.search(r'(?:^|[^\w$.])(?:case\b[^:?]*|default)\s*:$', pre):
            return 'run'   # a switch-case block (a label: { reads as an object key: missed, never a false hit)
        if re.search(r'\bclass\b(?:\s+[\w$]+)?(?:\s+extends\b[^{};]*)?$', pre) or re.search(r'(?:[=(,:\[?&|]|\breturn)$', pre):
            return 'members'
        return 'run'   # a bare block

    def statements(a, b):   # (offset, text) per statement of the body a..b: a new line at its base indent, or after a ;
        first = {}   # line start -> its first non-blank offset (a line inside template text starts nothing)
        for p in (p + 1 for p in range(a, b) if code[p] == '\n' and p not in tmpl):
            first[p] = re.compile(r'[ \t]*').match(code, p).end()
        ls = list(first)
        heads = [p for p in ls if first[p] < b and code[first[p]] != '\n' and depth[first[p]] == depth[a]]
        base = min((first[p] - p for p in heads), default=0)
        cuts = sorted({a} | {p for p in heads if first[p] - p == base and code[first[p]] not in ')]}.'}
                      | {p + 1 for p in range(a, b) if code[p] == ';' and depth[p] == depth[a]})
        for s, e in zip(cuts, cuts[1:] + [b]):
            t = code[s:e]
            if t.strip():
                yield s + len(t) - len(t.lstrip()), t.strip()
    names = lambda t: set(re.findall(r'(?<![\w$.])[A-Za-z_$][\w$]*', re.sub(r'([{,]\s*)[A-Za-z_$][\w$]*\s*:(?!:)', r'\1', t)))   # object keys dropped

    def words(t):   # the names t reads, minus its own locals and parameters (they shadow top-level ones)
        own = set(re.findall(r'(?:\b(?:const|let|var)\s+|,\s*)([\w$]+)\s*=(?![=>])', t)) | set(re.findall(r'\b(?:const|let|var)\s+([\w$]+)', t)) | set(re.findall(r'([\w$]+)\s*=>', t))
        for grp in re.findall(r'\b(?:const|let|var)\s+[\[{]([^\]}=]*)[\]}]', t):
            own |= names(grp)
        for grp in re.findall(r'\(([^()]*)\)\s*=>|function\*?\s*[\w$]*\s*\(([^()]*)\)|catch\s*\(([^()]*)\)', t):
            own |= {nm for g in grp for p in g.split(',') for nm in names(p.split('=')[0])}
        return names(t) - own
    out = {}   # (name, its offset) -> the first offset that reaches it

    def scope(a, b):   # one body: its const / let vs its statements that run before them
        body, born, runs, since = {}, {}, [], {}   # function -> names it reads; const -> its offset; (offset, names read at once); wrapper -> its offset
        for no, st in statements(a, b):
            m = re.match(r'(?:export\s+)?(?:default\s+)?(?:async\s+)?function\*?\s+([\w$]+)', st)
            if m:
                body[m.group(1)] = words(st); continue
            if re.match(r'(?:export\s+)?(?:default\s+)?class\b', st):
                continue   # its methods: their own bodies
            m = re.match(r'(?:export\s+)?(?:const|let)\s+', st)
            wrap = re.match(r'(?:try\s*\{\s*)?([\w$]+)\s*=\s*(?:async\s+)?(?:\([^)]*\)|[\w$]+)\s*=>', st)   # a wrapper: runs when called
            if wrap:
                body[wrap.group(1)], since[wrap.group(1)] = words(st) - {wrap.group(1)}, no; continue
            if not m:
                runs.append((no, words(st))); continue
            part, d, rest = [], 0, st[m.end():] + ','
            for ch in rest:   # the declarators: split at depth-0 commas
                d += (ch in '([{') - (ch in ')]}')
                if ch == ',' and d == 0:
                    lhs, _, rhs = ''.join(part).partition('=')
                    for nm in words(lhs):
                        born[nm] = no
                    fn = re.match(r'\s*(?:async\s+)?(?:\([^)]*\)|[\w$]+)\s*=>|\s*(?:async\s+)?function\b|\s*[\w$]+\s*$', rhs)   # a function or an alias
                    if fn and re.fullmatch(r'\s*([\w$]+)\s*', lhs):
                        body[lhs.strip()] = words(rhs)
                    elif rhs.strip():
                        runs.append((no, words(rhs)))
                    part = []
                else:
                    part.append(ch)
        for no, seen in runs:
            todo, done = list(seen), set()
            while todo:
                nm = todo.pop()
                if nm not in done:
                    done.add(nm); todo.extend(body.get(nm, ()) if since.get(nm, 0) <= no else ())
            for nm in done:
                if born.get(nm, -1) > no:
                    out.setdefault((nm, born[nm]), no)

    def walk(o, runs_here):
        if runs_here:
            scope(o + 1, pair.get(o, n) if o >= 0 else n)
        for k in kids.get(o, ()):
            walk(k, kind(k) == 'run')
    walk(-1, True)
    return sorted({(line(at), nm, line(used)) for (nm, at), used in out.items()})

HIDDEN_JS = [(r'\bdetached:\s*true', r"platform\s*!==\s*'win32'", 'a detached child on Windows (no console: each console child opens a window)'),
             (r'(?:\bchild_process\.|\bcp\.|(?<![.\w$]))(?:spawn|spawnSync|exec|execSync|execFile|execFileSync|fork)\(', r'windowsHide:\s*true',
              'a child_process start without windowsHide: true')]
HIDDEN_RX = {   # (hit, its pass from 2 lines above to 3 below, tests/ too); arch-ok: flag names
    '.py': [(r'''(?:\bsubprocess\.|[=|(,'"]\s*|\bimport\s+[\w, ]*)(?:DETACHED_PROCESS|CREATE_NEW_CONSOLE)\b|\b(?:creationflags|fl|flags)\s*=(?!=)[^#]*\b0x0*(?:8|10)\b(?!\w)|\bcreationflags['"]?\]?\s*[=:]\s*(?:0x0*(?:8|10)|8|16)\b''', None,   # hidden-ok: the rule
             'DETACHED_PROCESS / CREATE_NEW_CONSOLE voids CREATE_NO_WINDOW (its console children each open a window)', True),   # arch-ok: flag names; hidden-ok: the message
            (r'''\b(?:creationflags|start_new_session)['"]?\]?\s*[=:](?!=)''', None, 'per-call window flags (_kit/proc.py spawn_hidden(group, extra) owns them)', False),
            (r'\bos\.(?:system|spawn[lv]p?e?|exec[lv]p?e?)\(', None, 'os.system / spawn* / exec* skip the _kit hidden default (subprocess or proc.spawn_hidden)', True)],
    '.js': HIDDEN_JS, '.mjs': HIDDEN_JS, '.cjs': HIDDEN_JS}   # ref-ok: node file kinds

def refused_shape_hits(ls):
    """REFUSED-SHAPE: line numbers of a message literal that opens with a bare REFUSED: or a lower-case refused: (no verb; kit-admin.md "Shapes"); raw strings (regexes) and a '# refused-ok: <why>' line (a compare-pinned text) pass."""
    rx = re.compile(r'''(?<![rR\w])[fF]?['"](?:REFUSED|[Rr]efused):''')
    return [i for i, line in enumerate(ls, 1) if not re.match(r'\s*#', line) and 'refused-ok' not in line and rx.search(line)]


CLOCK_PARSE_SCOPE = ('kitlib/_kit/',)   # each area joins once its copies move onto _kit.clock


def clock_parse_hits(path, ls):
    """CLOCK-PARSE: line numbers of a fromisoformat / strptime call in a .py file under CLOCK_PARSE_SCOPE, outside _kit/clock.py;
    a comment and a '# clock-ok: <why>' line pass."""
    if not (path.endswith('.py') and path.startswith(CLOCK_PARSE_SCOPE)) or path.endswith('_kit/clock.py'):
        return []
    return [i for i, line in enumerate(ls, 1) if not re.match(r'\s*#', line) and 'clock-ok' not in line and re.search(r'\b(?:fromisoformat|strptime)\(', line)]


def hidden_window_hits(ext, ls, path=''):
    """HIDDEN-WINDOW: (line no, why) of each start of a program that can put a console window on the desktop (path: kit-relative)."""
    out, text, test = [], '\n'.join(ls), path.replace('\\', '/').startswith(('tests/', 'kitlib/tests/'))
    for i, line in enumerate(ls):
        if re.match(r"\s*(#|//|@\(\s*')", line) or 'hidden-ok' in line:
            continue
        for hit, ok, why, *every in HIDDEN_RX.get(ext, []):
            if (every and not every[0] and (test or path.endswith('_kit/proc.py'))) or (ext != '.py' and 'child_process' not in text and 'detached' not in hit):
                continue
            if re.search(hit, line, re.I) and not (ok and re.search(ok, '\n'.join(ls[max(0, i - 2):i + 4]), re.I)):
                out.append((i + 1, why))
    spawn = next((i for i, x in enumerate(ls) if re.search(r'\bsubprocess\.(?:Popen|run|call|check_call|check_output)\(|\bos\.popen\(', x) and not re.match(r'\s*#', x)), None)
    if ext == '.py' and not test and spawn is not None and not re.search(r'^\s*(?:from|import)\s+(?:_kit|kitbag\w*|\.)', text, re.M) and not osp.basename(path).startswith('kitbag'):
        out.append((spawn + 1, 'spawns without importing _kit (its hidden default: no window from a console-less parent)'))
    return out

def lint(k, g=None, org_terms=None):
    """Run all kitbag lint rules (sections, naming, parity, params, arch, refs, flow) on Kit k."""
    probs = []

    def bad(code, where, msg):
        probs.append((code, where, msg))

    g = g or graph(k)
    # ---- router
    if any(p.startswith('skills/') and osp.isdir(osp.join(k.dir, p)) for p in k.local_only) and not k.org_rows:
        bad('OVERLAY-ROUTER', 'org/rules/*.md', 'org-only skills but no "## Org router rows" section (org layer or rules/*.local.md): add one (router format)')
    router = k.router
    if router is None:
        bad('ROUTER-MISSING', 'ROUTER.md', 'no "## Router" section')
        router = ''
    targets = set(k.skills) | set(k.org_skills) | {'/' + w for w in k.workflows} | set(k.agents)
    rows = table_rows(router)
    if not rows:
        bad('ROUTER-MISSING', 'ROUTER.md', 'the Router section has no table rows')
    for cells in rows + table_rows(k.org_rows):
        if len(cells) < 3:
            bad('ROUTER-TARGET', 'router', f'row needs # | conditions | target: {" | ".join(cells)[:60]}')
            continue
        found = {t for t in targets if re.search(r'`' + re.escape(t) + r'[`\s]', cells[2])}
        if len(found) + (1 if re.search(r'\bdirect\b|org row', cells[2], re.I) else 0) != 1:
            bad('ROUTER-TARGET', 'router', f'row {cells[0]}: exactly one target expected, got {sorted(found) or "none"}')
    routed = router + '\n' + k.org_rows
    for s in k.skills:
        if '`' + s + '`' not in routed:
            bad('ROUTER-UNROUTED', f'skills/{s}', 'skill not named (`name`) in the ROUTER.md router or the org router rows')
    for w in k.workflows:
        if '/' + w not in routed:
            bad('ROUTER-UNROUTED', f'workflows/{w}.js', 'workflow not named (/name) in the router')
    for a in k.agents:
        if '`' + a + '`' not in routed:
            bad('ROUTER-UNROUTED', f'agents/{a}.md', 'agent type not named in the router section (say who spawns it)')
    # ---- skills
    for s in k.skills:
        base, p = f'skills/{s}/', f'skills/{s}/SKILL.md'
        text = k.texts.get(p, '')
        desc = frontmatter(text).get('description', '')
        if not re.match(r'^Load when: .+ Not when: .+->', desc, re.S):
            bad('SKILL-DESC', p, 'description must read "Load when: <conditions>. Not when: <condition> -> <sibling>. ..."')
        if len(desc) > 450:
            bad('SKILL-DESC', p, f'description is {len(desc)} chars (keep it under 450)')
        for blk in BLOCKS:
            if not re.search(r'^\*\*' + blk + r':?\*\*', text, re.M):
                bad('SKILL-BLOCK', p, f'no **{blk}** block')
        listed = set()
        for n, when, hits in k.index.get(s, []):
            listed.update(hits)
            # absolute = a tool outside the kit: check on disk
            absolute = re.match(r'^(?:[A-Za-z]:[\\/]|/|~[\\/])', n)
            if absolute and osp.exists(osp.expanduser(n)):
                continue
            if not hits and '*' not in n and '<' not in n:
                bad('FILES-MISSING', p, f'Files index lists {n}, which does not exist' + (' (absolute path, not found on this machine)' if absolute else ''))
            if (re.match(r'(reference|templates)/', n) or n.endswith('templates.md')) and not re.search(r'\bsteps?\b|\b[A-Z]\d+[a-z]?\b', when, re.I):
                bad('FILES-UNBOUND', p, f'{n}: say at which step (or event row) it is read or filled')
        for f in k.files:
            for b in (base, 'kitlib' + base[6:]):   # the skill's docs and its code
                if f.startswith(b) and f != p and f not in listed:
                    bad('FILES-UNLISTED', p, f'{f[len(b):]} is not in the Files index (add it with the step that reads or runs it)')
        for f in [p] + [f for f in k.files if f.startswith(base + 'references/') and f.endswith('.md')]:
            if FUZZY.search(k.texts.get(f, '')):
                bad('SKILL-FUZZY', f, '"read when you need it" trigger: bind the file to a numbered step')
    # ---- workflows
    rnorm = norm(routed)
    for w, p in k.workflows.items():
        src = k.texts.get(p, '')
        m = re.search(r"whenToUse:\s*'((?:[^'\\]|\\.)*)'", src)
        if not m:
            bad('WF-WHEN', p, 'meta.whenToUse missing')
        elif norm(m.group(1)) not in rnorm:
            bad('WF-WHEN', p, 'meta.whenToUse is not word for word the conditions of a router row')
        if re.search(r'\bDate\.now\s*\(|\bnew\s+Date\s*\(', js_names(src)):
            bad('WF-CLOCK', p, 'workflow code reads the clock (Date.now / new Date): it breaks resume')
        for line, name, used in js_tdz(src):
            bad('WF-TDZ', p, f'L{line} {name} is reached from L{used} before it is declared ("Cannot access before initialization"): declare it above L{used}')
        if '\r' in read(osp.join(k.dir, p), raw=True):
            bad('WF-CRLF', p, 'CR line endings (workflow scripts must be LF)')
    # ---- agents
    agent_skill = {a: m.get('skill') for a, m in (manifest(k.dir).get('agents') or {}).items()}
    for a, p in k.agents.items():
        text = k.texts.get(p, '')
        desc = frontmatter(text).get('description', '')
        if 'Spawned by' not in desc:
            bad('AGENT-SPAWN', p, 'description must say "Spawned by <workflow / coordinator> ..."')
        if 'Not for' not in desc:
            bad('AGENT-SPAWN', p, 'description must say "Not for: ..."')
        if agent_skill.get(a) != '' and not any(f'skills/{s}/SKILL.md' in text for s in k.skills):   # _manifest skill "" = loads none
            bad('AGENT-SKILL', p, 'body must name the skill (skills/<name>/SKILL.md) it loads first')
    # ---- dangling kit paths (Markdown, workflow prompts)
    ext = r'\.(md|ps1|py|mjs|js|json|html|ini|txt)$'
    skip = re.compile(r'[<>*{}$]|\.local\.|^(examples)/|swarm\.(config\.)?json$|^https?:|\.(?:claude-)?runtime|\.state/|^~|^\.\.\./')
    basenames = {osp.basename(f) for f in k.files}
    kit_dirs = tuple(['skills/', 'rules/', 'agents/', 'workflows/'] + [s + '/' for s in k.skills])
    for f in k.files:
        if not f.endswith('.md'):
            continue
        fdir, sk = osp.dirname(f), skill_of(f)
        for tok in re.findall(r'`([^`\n]+)`', k.texts.get(f, '')):
            t = (tok.strip().split() or [''])[0].replace('\\', '/')
            t = re.sub(r'^(<workspace>/)?\.claude/|^<kit>/', '', t).rstrip('.,;:)')
            if not re.search(ext, t) or skip.search(t) or re.match(r'^([A-Za-z]:)?/', t):
                continue   # outside the kit on purpose
            if is_overlay(k, f) and not t.startswith(kit_dirs):
                continue   # org overlay: only kit paths checked
            if t.split('/')[0] in REPO_ONLY:   # docs/examples ship in every clone
                if t not in k.repo_files:
                    bad('REF-DANGLING', f, f'{t}: no such file in the kit repo')
                continue
            if osp.basename(t).startswith('.'):
                continue
            if '/' not in t:
                if t.endswith('.py') and t not in basenames:
                    bad('REF-DANGLING', f, f'{t}: no such kit script')
                continue
            cands = [t, osp.normpath(osp.join(fdir, t)).replace('\\', '/'), 'skills/' + t, 'kitlib/' + t]
            if sk:   # skill-relative, ../other-skill/ too; its code under kitlib/<skill>/
                cands += [osp.normpath(f'{r}/{sk}/{t}').replace('\\', '/') for r in ('skills', 'kitlib')]
            cands += [f'{r}/{s}/{t}' for s in k.skills for r in ('skills', 'kitlib')]   # skill-relative path in another part's text
            if not any(c in k.fileset or c in k.all for c in cands):
                bad('REF-DANGLING', f, f'{t}: no such kit file')
    for f in k.files:   # workflow prompts: an agent runs the path as written
        if f.startswith('workflows/') and f.endswith('.js'):
            for ln, t in wf_dead_paths(k.texts.get(f, ''), lambda p: p in k.fileset or p in k.all):
                bad('REF-DANGLING', f'{f}:{ln}', f'{t}: no such kit file')
    for f in k.files if 'AGENTS.md' in k.texts else []:   # AGENTS.md "<part>" pointers: code and docs quote its parts
        for ln, part in [] if f == 'CLAUDE.md' else agents_ref_misses(k.texts['AGENTS.md'], k.texts.get(f, '')):   # CLAUDE.md's text inlines AGENTS.md
            bad('REF-DANGLING', f'{f}:{ln}', f'AGENTS.md "{part}": no such heading or bold label there')
    # ---- reach from CLAUDE.md
    for f, n in sorted(g['nodes'].items()):
        if (n['kind'] in ('history', 'other', 'config') and n['local']) or (osp.basename(f).startswith('.') and not f.startswith('.githooks/')):
            continue   # git / harness dotfiles: not via the router
        if n['reach'] == 'none' and n['kind'] != 'history':
            bad('REACH-NONE', f, 'unreached: nothing in the kit leads here')
        elif n['reach'] == 'mention-only' and n['kind'] != 'history':
            bad('REACH-MENTION', f, 'reached only through a mention: list it in a Files index or the router')
    for f, why in k.junk:
        bad('JUNK', f, why)
    for why in artefact_lint(k.dir, {osp.basename(x) for x in k.files}):
        bad('ARTEFACT', STATE_DOC, why)
    sch = re.search(r'(?s)const CHECKS_SCHEMA = \{.*?checks: \{.*?properties: \{(.*?)\n {4}\},\n {4}required', k.texts.get('workflows/testy.js', ''))
    rk = re.search(r"(?s)^RESULT_ROW_KEYS = \((.*?)\)", k.texts.get(RESULTS_PY, ''), re.M)
    if sch and rk:   # pokey.py results patch refuses keys the tester schema lacks
        lost = sorted(set(re.findall(r'(?m)^ {5}(\w+):', sch.group(1))) - set(re.findall(r"'(\w+)'", rk.group(1))))
        if lost:
            bad('RESULT-KEYS', RESULTS_PY, f'RESULT_ROW_KEYS lacks testy.js CHECKS_SCHEMA row key(s) {", ".join(lost)}')
    elif k.texts.get('workflows/testy.js') and k.texts.get(RESULTS_PY):
        bad('RESULT-KEYS', 'workflows/testy.js', f'CHECKS_SCHEMA rows or {RESULTS_PY} RESULT_ROW_KEYS not found (the results row schema)')
    for d in stray_runtimes(k.dir):
        if stray_live(d):   # a live run still writes there: never block an unrelated commit; counted once it is idle
            print(f'WARN RUNTIME-STRAY {d}: a live run writes there (changed in the last hour): move it once that run ends', file=sys.stderr)
            continue
        if stray_link(d):
            print(f'WARN RUNTIME-STRAY {d}: a link to {osp.realpath(d)} (writes land there): repoint run.json files that name it, '
                  'then delete the link only (rmdir, never its content)', file=sys.stderr)
            continue
        bad('RUNTIME-STRAY', d, f'a {MAP["runtimeDir"]} outside the kit (a relative path from the wrong folder; the guard denies new ones): '
            f'move what is needed under <kit>/{MAP["runtimeDir"]} (crafty.py dir), then delete it')
    # ---- file caps, per group
    counted = counted_files(k.dir) or list(k.files)
    plumbing = [x for x in counted if x.startswith(PLUMBING)]
    content = [x for x in counted if x not in plumbing and x.endswith('.md')]   # docs agents or people read; scripts run, never read
    caps = manifest(k.dir).get('caps') or {}
    if not all(isinstance(caps.get(x), int) for x in ('content', 'plumbing')):
        bad('MANIFEST', PATHS_JSON, '_manifest.caps needs integer content and plumbing')
        caps = {'content': 30, 'plumbing': 8, **caps}
    cap_c, cap_p = caps['content'], caps['plumbing']
    if len(content) > cap_c:
        bad('FILE-CAP', 'kit', f'{len(content)} docs (cap {cap_c}: .md files outside .githooks / .github): merge docs '
         '(kit-admin.md "Hard rules")')
    if len(plumbing) > cap_p:
        bad('PLUMBING-CAP', 'kit', f'{len(plumbing)} plumbing files (cap {cap_p}: LICENSE, .gitignore, .gitattributes, .githooks/*, '
         f'.github/*, settings.json): {", ".join(plumbing)}')
    # ---- token budgets: per role (and devy phase) at start, per file type
    loc_skills, loc_rules = start_local(k)   # this machine's local-only files: a WARN, the kit's own files: the cap (same on every clone)
    loc_std = start_standing(k)   # owner 2026-12-03: the start cap counts what really loads, local and standing rules too
    base, start_cap = {}, instr_cap(k.dir, 'start')
    for mode, over in [('', None)] + list(mode_overlays(k).items()):   # one cap for every role x mode (owner 2026-12-08)
        for role, always, own in start_rows(k, over) + phase_rows(k, over):
            if mode and base.get(role) == always + own:
                continue   # the same as the default: reported once
            base.setdefault(role, always + own)
            if always + own > start_cap:
                bad('START-BUDGET', f'agents/{role.split(":")[0]}.md', f'{role}{" in mode " + mode if mode else ""} loads {always + own} tokens at start (kit files '
                    f'{always + own - loc_skills - loc_rules - loc_std}, local skill descriptions {loc_skills}, rules/*.local.md + rules/org {loc_rules}, '
                    f'standing rules {loc_std}; cap {start_cap}): move detail behind a pointer (a doc its skill names at the step that needs it), or trim the local rules')
        protected_start_lint(k, bad, over, mode)
        if 'ROUTER.md' in k.texts:
            main_start_lint(k, bad, over, mode)
    for role, n, was in start_growth(k):
        bad('START-GROWTH', f'agents/{role}.md', f'{role} starts with {n} kit tokens, {n - was} over the baseline {was} (owner 2026-12-10: no start growth): '
            'trim it, or record why in the change: kitbag.py budget --accept "<why>" (writes _manifest.caps.start)')
    for ghost in phase_sync(k):
        bad('START-BUDGET', 'workflows/buildy.js', f'{ghost}: kitbag.py PHASES names a phase PH no longer prompts ("PHASE <name> "): update PHASES')
    sizes = {f: size_tokens(k.dir, f) for f in counted}
    icap = instr_target(k.dir)
    for role, total, reads in read_rows(k, sizes):
        if total > icap:
            bad('READ-BUDGET', f'agents/{role}.md', f'{role} start + every doc its skill can read = {total} tokens (target {icap} = '
                f'budget.instructions.watchAt x cap): split a reference so a step reads only its section ({", ".join(reads[:4])})')
    caps_t = {**BUDGETS, 'skill': instr_cap(k.dir, 'skillAlways')}
    over = [(f, c, caps_t[b]) for f, n in sizes.items() if (b := budget_type(f, sizes)) and (c := cap_tokens(k.dir, f, n)) > caps_t[b]]
    always = sum(sizes.get(f, 0) for f in ('CLAUDE.md', 'AGENTS.md') + tuple(f for f in counted if re.match(r'rules/[^/]+\.md$', f) and 'paths' not in frontmatter(k.texts.get(f, ''))))
    if always > BUDGETS['always']:
        over.append(('always-loaded (CLAUDE.md + AGENTS.md + rules)', always, BUDGETS['always']))
    for f, n, cap in over:
        fix = 'move a self-contained block to an area file with room' if f.startswith('kitlib/tests/') else 'trim it (dense prose, dedupe) or move text to a file with room'
        bad('BUDGET', f, f'{n} tokens (cap {cap}): {fix}')
    # ---- ORPHAN-DOC: a doc outside the start set is found through a skill (its Files index, or a doc that one leads to)
    for f, n in sorted(g['nodes'].items()):
        if f.endswith('.md') and n['kind'] in ('reference', 'template', 'other', 'config') and not n['local'] and not n.get('from_skill') \
           and f != 'README.md' and not f.startswith(('.githooks/', '.github/')):
            bad('ORPHAN-DOC', f, 'no SKILL.md pointer leads here: name it in the Files index of the skill whose step reads it')
    for f in k.files:   # scripts are run (their --help, header, output), never loaded as reading
        for i, line in enumerate((k.texts.get(f, '') if f.endswith('.md') else '').split('\n')):
            if re.search(r'(?i)\b(read|open|load)s?\b[^.`]{0,20}`[^`]+\.(ps1|py|mjs|js)`', line):
                bad('SCRIPT-READ', f'{f}:{i + 1}', 'a doc names a script as text to read: say which verb to run (its header prints the usage)')
    # ---- CI workflow YAML (an invalid one fails its run in 0 s)
    for f in counted:
        if re.match(r'\.github/workflows/[^/]+\.ya?ml$', f):
            for ln, why in yaml_problems(read(osp.join(k.dir, f))):
                bad('YAML', f, f'line {ln}: {why}')
    # ---- script headers: usage + exit codes up top
    for f in counted:
        if not f.endswith('.py'):
            continue
        head = '\n'.join(k.texts.get(f, '').splitlines()[:40])
        if not re.search(r'Exit codes?:', head, re.I) or not re.search(r'usage|verbs?:|\bpython\b', head, re.I | re.M):
            bad('SCRIPT-HEADER', f, 'no header block with usage and "Exit codes:" in the first 40 lines (kit-admin.md "Script header")')
    # ---- section maps: "Sections:" line vs markers; every function and verb in a section
    for f in sec_files(list(counted)):
        for c, w, m in sec_check(f, read(osp.join(k.dir, f)))[0]:
            bad(c, w, m)
    for ext in sorted({osp.splitext(f)[1].lower() for f in counted} - set(SEC_GEN) - set(SEC_SKIP)):
        bad('HEADER-TYPE', next(f for f in counted if osp.splitext(f)[1].lower() == ext), f'"{ext}" files have no header rule: a generator (SEC_GEN) or a skip reason (SEC_SKIP) in kitbag.py sections')
    # ---- nothing opens on the desktop without --open / -Open
    rx_open = {'.py': r'os\.startfile\(|webbrowser\.open|\[\s*[\'"](?:xdg-open|open)[\'"]',
       '.js': r'\bexec(?:Sync)?\(\s*[\'"`](?:start|open|xdg-open)\s'}
    for f in counted:
        ext = osp.splitext(f)[1]
        if ext not in rx_open:
            continue
        ls = k.texts.get(f, '').splitlines()
        for i, line in enumerate(ls):
            if re.match(r'\s*(#|//|@\(\s*'')', line) or not re.search(rx_open[ext], line):   # comments, guard self-test data
                continue
            if not re.search(r'--open|\$Open\b|open_it|opts\.open', '\n'.join(ls[max(0, i - 5):i + 1])):
                bad('DESKTOP-OPEN', f'{f}:{i + 1}', 'opens a file, browser or app on the desktop without an explicit --open / -Open flag (kit-admin.md "Shapes")')
    # ---- a script refusal reads REFUSED <verb>: <why>; <fix> (kit-admin.md "Shapes")
    for f in counted:
        if f.startswith('kitlib/') and f.endswith('.py') and not f.startswith('kitlib/tests/'):
            for ln in refused_shape_hits(k.texts.get(f, '').splitlines()):
                bad('REFUSED-SHAPE', f'{f}:{ln}', 'a refusal without its verb: print REFUSED <verb>: <why>; <fix> and exit 1 (kit-admin.md "Shapes")')
    # ---- time text has one parser: _kit.clock (aware results, None on bad text)
    for f in counted:
        for ln in clock_parse_hits(f, k.texts.get(f, '').splitlines()):
            bad('CLOCK-PARSE', f'{f}:{ln}', 'fromisoformat / strptime outside _kit/clock.py: use _kit.clock.parse (None on bad text) or clock.since (-Since text)')
    # ---- a shell started without a hidden window opens a console on the owner's screen
    # (Windows Terminal hosts every new visible console); a detached child, or a scheduled task's action, has no console to inherit
    for f in counted:
        for ln, why in hidden_window_hits(osp.splitext(f)[1], k.texts.get(f, '').splitlines(), f):
            bad('HIDDEN-WINDOW', f'{f}:{ln}', f'{why}: a console window can open on the desktop (_kit/proc.py spawn_hidden; node: windowsHide: true; a scheduled task: conhost --headless)')   # arch-ok: message text
    # ---- waste guards (2026-11-18 audit): a short fixed sleep in a loop that calls the host, ssh or re-reads files polls
    # forever at full rate; a bossy -Recurse over the runtime trees walks ~140k files per sweep
    rx_call = r'host_verb|bounded_ssh|\bssh\b|\bglab\b|\bgh\b|json\.loads?\(|read_json\(|read_text\('
    for f in counted:
        if not f.endswith('.py') or f.startswith('kitlib/tests/'):
            continue
        ls = k.texts.get(f, '').splitlines()
        for i, line in enumerate(ls):
            if re.match(r'\s*#', line):
                continue
            m = re.search(r'\btime\.sleep\((\d+)\)|\bpoll_wait\((\d+)\)', line)
            if m and int(m.group(1) or m.group(2)) <= 60:
                win = '\n'.join(ls[max(0, i - 8):i + 1])
                if re.search(r'\b(while|for)\b', win) and re.search(rx_call, win) and not re.search(r'poll\.maxSec|backoff|poll-ok|\*\s*2\b|\*\*', win, re.I):
                    bad('POLL-BACKOFF', f'{f}:{i + 1}', 'a fixed short sleep in a loop that calls the host, ssh or re-reads a file: a local file wakes on its change (_kit/os_.py wait_change), '
                        'a remote one backs off (double up to poll.maxSec, reset on a change), or mark the loop "# poll-ok: <why>"')
            if f.startswith('kitlib/bossy/') and re.search(r'\bos\.walk\(', line) and not re.search(r'walk-ok|dn\[:\]', '\n'.join(ls[i:i + 4])) \
                    and re.search(r'qa-runs|\bwork\b|\bcache\b|\blanes\b|\baudit\b|kit_path\(|\brt\b', line):
                bad('DEEP-WALK', f'{f}:{i + 1}', 'an os.walk over the runtime trees with no depth bound: bound it (the qa-runs file helper) or mark the line "# walk-ok: <why>"')
        for ln, what in poll_write_hits(k.texts.get(f, '')):
            bad('POLL-WRITE', f'{f}:{ln}', f'a sleep loop writes state ({what}) each tick: write only on a change, wake on the event, or mark '
                'the loop line "# write-ok: <why a tick writes nothing new>" (owner 2026-12-09)')
    # ---- every lease or hold is written with its holder
    for f in counted:
        if f.endswith('.py') and not f.startswith('kitlib/tests/'):
            ls = k.texts.get(f, '').splitlines()
            for i, line in enumerate(ls):
                if re.search(r"""\[['"](leases|holds)['"]\]\[[^\]]+\]\s*=\s*\{""", line) and not re.search(r'new_(?:kit_)?lease|holder', '\n'.join(ls[i:i + 6])):
                    bad('LEASE-HOLDER', f'{f}:{i + 1}', 'a lease or hold written without _kit.leases.new_lease: nothing would free it')
    # ---- writing standards: kit files, lessons, History lines
    try:
        wkinds, wbanned = writing_standards(k.dir)
    except OSError:   # no templates.md yet
        wkinds, wbanned = {}, []
    if wkinds:
        for f in counted:
            kind = 'skill' if f.endswith('/SKILL.md') else 'agent' if f.startswith('agents/') else \
             'rule' if f.startswith('rules/') and f.endswith('.md') else ''
            if kind in wkinds:
                for p_ in prose_check(kind, k.texts.get(f, ''), wkinds[kind], wbanned):
                    bad('PROSE', f, f'{kind}: {p_} (templates.md "Writing standards")')
    # ---- runtime / durable paths: one map (_paths), resolved only by the helpers
    try:
        pmap = json.loads(k.texts.get(PATHS_JSON) or read(osp.join(k.dir, PATHS_JSON)) or '{}').get('_paths') or {}
    except ValueError:
        pmap = {}
        bad('RUNTIME-MAP', PATHS_JSON, 'invalid JSON')
    raw = [(re.compile(r'\.(?:claude-)?runtime[\\/]+[\w<$]'), 'a hard-coded .runtime/<sub> path'),
     (re.compile(r"""(\$env:|environ(\.get)?\(?['"\[]|process\.env\.)CLAUDE_RUNTIME"""), 'reads $CLAUDE_RUNTIME itself'),
     (re.compile(r'\$KitConf\.Runtime\b'), 'joins onto $KitConf.Runtime'),
     (re.compile(r'\$\{RT\}/'), 'builds ${RT}/<sub> by hand')]
    for f in k.files:
        if f in PATH_HELPERS or not f.endswith(('.py', '.js')):
            continue
        for ln, line in enumerate(k.texts.get(f, '').splitlines(), 1):
            if re.match(r'\s*const rp = ', line):
                continue   # the workflow helper itself
            for rx, what in raw:
                if rx.search(line):
                    bad('RUNTIME-RAW', f'{f}:{ln}', f'{what}: use paths.kit_path(<name>), workflows rp(<name>) (names in {PATHS_JSON})')
                    break
    # ---- log lines only through log_write / kitlog: no append to a .log / .jsonl / *-log / signals target
    app = re.compile(r'Add-Content|Out-File\b[^|\n]*-Append|AppendAllText|appendFile|\bopen\([^)]*[\'"]a[\'"]|(?<!>)>>(?!>)')
    tgt = re.compile(r'\.jsonl\b|\.log\b|[\w-]-log\b|\bsignals\b', re.I)
    for f in k.files:
        if f.endswith(('.py', '.js')) and not f.startswith('kitlib/tests/'):
            for ln, line in enumerate(k.texts.get(f, '').splitlines(), 1):
                if app.search(line) and tgt.search(line):
                    bad('LOG-DIRECT', f'{f}:{ln}', 'appends a log line by hand: _kit.log / kitlog() (kitbag.py), streams in kit.example.json _paths.log')
    if pmap:
        for w, p in k.workflows.items():
            m = re.search(r'^const KP = (\{.*\})\s*$', k.texts.get(p, ''), re.M)
            if not m:
                if re.search(r'\$\{RT\}|\brp\(', k.texts.get(p, '')):
                    bad('RUNTIME-MAP', p, 'uses runtime paths without a `const KP = {...}` map (copy the names from kit.example.json _paths)')
                continue
            try:
                kp = json.loads(m.group(1))
            except ValueError:
                bad('RUNTIME-MAP', p, 'const KP must be JSON (double quotes) so kit-lint can compare it with kit.example.json _paths')
                continue
            for sect in ('runtime', 'durable'):
                for n, v in (kp.get(sect) or {}).items():
                    if (pmap.get(sect) or {}).get(n) != v:
                        bad('RUNTIME-MAP', p, f'KP.{sect}["{n}"] = "{v}" but kit.example.json _paths says "{(pmap.get(sect) or {}).get(n)}"')
            known = set(kp.get('runtime') or {}) | set(kp.get('durable') or {})   # an rp(<name>) missing from KP resolves to <runtime>/undefined
            for n in sorted(set(re.findall(r"""\brp\(['"]([\w-]+)['"]\)""", k.texts.get(p, ''))) - known):
                bad('RUNTIME-MAP', p, f"rp('{n}') is not in const KP (resolves to .../undefined): add it from kit.example.json _paths")
    # ---- config keys documented (kit copy of the reference)
    conf = section(k.texts.get(CONF_DOC, ''), 'Configuration') or ''
    if conf:
        for f in k.files:
            if not f.endswith('.example.json'):
                continue
            try:
                data = json.loads(k.texts.get(f, '') or '{}')
            except ValueError:
                bad('CONFIG-UNDOC', f, 'invalid JSON')
                continue
            for key in data:
                if not key.startswith('_') and f'`{key}' not in conf and f'"{key}"' not in conf:
                    bad('CONFIG-UNDOC', f, f'key "{key}" is not documented in {CONF_DOC}')
    # ---- registry, schemas, old names, agent types, scaffold stubs
    registry_lint(k, bad)
    params_lint(k, bad)
    steps_lint(k, bad)
    for c, w, m in arch_lint(k):   # the rest print as WARN (cmd_lint)
        if c in ARCH_COUNTED or c == 'ARCH-VOCAB':
            bad(c, w, m)
    # ---- org terms (published files + README/docs/examples)
    if org_terms:
        scan = [(f, k.texts.get(f) or read(osp.join(k.dir, f))) for f in k.files if not is_overlay(k, f)]
        scan += [(f, read(osp.join(k.dir, f))) for f in k.repo_files if f.split('/')[0] != 'LICENSE']
        pats = [(t.strip(), r) for t in org_terms for r in org_term_rx([t])]
        for where, text in scan:
            for t, rx in pats:
                if rx.search(text):
                    bad('ORG-TERM', where, f'contains org term "{t}"')
    # ---- the retired optional-part word, in every tracked text file
    retired = re.compile(r'(?i)\bgood(?:y|ies)\b')
    for f in tracked(k.dir):
        if not (f.endswith(TEXT_EXT) or f.startswith(('.githooks/', '.github/'))) or not osp.isfile(osp.join(k.dir, f)):
            continue
        for i, line in enumerate((k.texts.get(f) or read(osp.join(k.dir, f)) or '').split('\n')):
            if retired.search(line):
                bad('RETIRED-WORD', f'{f}:{i + 1}', 'the retired optional-part word: name the file, adapter or feature instead')
    return probs

def cmd_flow(a):
    """The kitbag_flow.py plugin replaces this command (flow --html, --impact)."""
    print(__doc__)
    return 2

# ---- lint command: print, --json, exit code
def org_term_rx(terms):
    """One regex per org term: whole words; capitalised = case-sensitive; trailing * = prefix; <placeholders> skipped; a hyphenated term
    also inside a longer hyphenated name (rm-staging-<repo>)."""
    return [re.compile(('(?<!\\w)' if '-' in t else r'(?<![\w-])') + re.escape(t.strip().rstrip('*'))
                       + ('' if t.strip().endswith('*') else '(?!\\w)' if '-' in t else r'(?![\w-])'),
                       0 if t.strip() != t.strip().lower() else re.I) for t in terms if isinstance(t, str) and t.strip() and not t.strip().startswith('<')]

def org_terms_of(value):
    """--org-terms: a kit.local.json (its orgTerms + every layer's of its kit, as pre-push) or a comma list; an absent .json (a worktree has
    no kit.local.json): the pre-push list (KIT_ORG_TERMS, else every settings layer's orgTerms)."""
    if value.lower().endswith('.json') and not osp.isfile(value):   # a mistyped path as a "term" passes every file
        from _kit import notes
        terms = [t for t in os.environ.get('KIT_ORG_TERMS', '').split(',') if t.strip()] or notes.org_terms()
        if not terms:
            print(f'kitbag lint: --org-terms {value}: no such file and no pre-push orgTerms', file=sys.stderr); sys.exit(2)
        print(f'kitbag lint: --org-terms {value}: no such file; the pre-push list ({len(terms)} terms)', file=sys.stderr)
        return list(terms)
    if not osp.isfile(value):
        return [x for x in value.split(',') if x.strip()]
    data, err = load_json(value)
    if err:
        sys.exit(f'kitbag lint: {value}: {err}')
    kit = osp.dirname(osp.dirname(osp.dirname(osp.abspath(value))))
    from _kit import notes
    return list(dict.fromkeys((data.get('orgTerms') or []) + notes.repo_terms(data)
                              + [t for _, v in config_layers(kit) for t in (v.get('orgTerms') or []) + notes.repo_terms(v)]))

LINT_REUSE_MIN = 30   # pre-commit right after the agent's own clean lint: one full lint, not two (33 s a kit commit)

def lint_key(k, flags):
    """Hash of everything lint reads: tracked file list + texts, local-only list, the org-terms input."""
    import hashlib
    h = hashlib.sha1()
    for f in sorted(k.files):
        h.update(f.encode('utf-8') + b'\0' + (k.texts.get(f) or '').encode('utf-8', 'replace') + b'\0')
    ot = flags.get('--org-terms') or ''
    h.update(json.dumps([k.local_only, ot, read(ot) if ot and osp.isfile(ot) else '']).encode('utf-8', 'replace'))
    return h.hexdigest()

def lint_reused(stamp, key):
    """Return cached clean lint outcome for key when kit file stamps match."""
    try:
        with open(stamp, encoding='utf-8') as fh:
            s = json.load(fh)
        return s.get('key') == key and time.time() - float(s.get('at', 0)) < LINT_REUSE_MIN * 60
    except (OSError, ValueError, TypeError):
        return False

LINT_PER_CODE = 8   # lines printed per code; a long run of one code pasted ~5k tokens (supervise context ACT 2026-12-06)

def lint_cap(rows, every=False):
    """(code, where, problem) rows, at most LINT_PER_CODE per code (every: all), then one ('', '', '  ... N more <code>') line per cut code."""
    seen, out = {}, []
    for c, w, m in rows:
        seen[c] = seen.get(c, 0) + 1
        if every or seen[c] <= LINT_PER_CODE:
            out.append((c, w, m))
    return out + [('', '', f'  ... {n - LINT_PER_CODE} more {c} (all: lint --all > <file>, then Read a range)') for c, n in seen.items() if n > LINT_PER_CODE and not every]

def cmd_lint(a):
    """CLI handler for `kitbag.py lint` supporting --warn, --all, --no-flow, --json, and --org-terms."""
    flags, rest = parse_opts(a, {'--org-terms', '--json'})
    kit = osp.abspath(rest[0] if rest else KIT_DIR)
    k = load(kit)
    key, stamp = lint_key(k, flags), osp.join(kit_path('cache', create=True, kit=kit), 'lint-clean.json')
    if '--reuse' in flags and '--no-flow' in flags and lint_reused(stamp, key):
        if '--json' in flags:
            with open(flags['--json'], 'w', encoding='utf-8') as fh:
                fh.write('[]')
        print(f'kitbag lint: 0 problem(s) in {kit}: the same {len(k.files)} files passed a lint in the last {LINT_REUSE_MIN} min (--reuse)')
        for c, w, m in ui_check_warns(kit) + desc_near_warns(kit):
            print(f'WARN {c:10} {w}: {m}', file=sys.stderr)
        return 0
    problems = lint(k, graph(k), org_terms_of(flags['--org-terms']) if '--org-terms' in flags else None)
    for hook in LINT_HOOKS:   # plugins (kitbag_flow.py: FLOW-* issues)
        hook(k, problems, flags)
    if not problems:
        with contextlib.suppress(OSError):   # concurrent lints share the cache; a failure leaves the old file
            jsonio.write_atomic(stamp, json.dumps({'key': key, 'at': time.time()}))
    if '--json' in flags:
        with open(flags['--json'], 'w', encoding='utf-8') as fh:
            json.dump([{'code': c, 'where': w, 'problem': m} for c, w, m in problems], fh, indent=1)
    warns = [] if '--summary' in flags else literal_warns(k, '--ratchet' in flags) + nosrc_warns(k) + getattr(k, 'restates', []) + \
        [p for p in arch_lint(k) if p[0] not in ARCH_COUNTED | {'ARCH-VOCAB'}] + [p for h in WARN_HOOKS for p in h(k)] + root_stray_warns(kit)   # not counted (WARN; an error later)
    if '--summary' in flags:
        if problems:
            c, w, m = problems[0]
            print(f'kitbag lint: {len(problems)} problem(s), e.g. {c} {w}: {m} (list: python {osp.abspath(__file__)} lint)')
    else:
        for c, w, m in lint_cap(problems, '--all' in flags):
            print(f'{c:15} {w}: {m}' if w else m)
        for c, w, m in lint_cap(warns if '--warn' in flags else [], '--all' in flags):   # standing warnings: a count unless asked (they re-read as tokens on every run)
            print(f'WARN {c:10} {w}: {m}' if w else m)
        if warns and '--warn' not in flags:
            print(f'kitbag lint: {len(warns)} warning(s) not counted (--warn lists them)')
        unmerged = {x.split('\t', 1)[-1] for x in git(kit, 'ls-files', '-u')[1].splitlines() if x}
        if unmerged:   # said once, not per stage entry
            print(f'kitbag lint: rebase / merge in progress: {len(unmerged)} unmerged file(s), each counted once; resolve, then lint again')
        print(f'kitbag lint: {len(problems)} problem(s) in {kit} ({len(k.files)} files, {len(k.skills)} skills, '
         f'{len(k.workflows)} workflows, {len(k.agents)} agents)')
    for c, w, m in ui_check_warns(kit) + desc_near_warns(kit):   # stderr: the pre-commit hook drops lint's stdout
        print(f'WARN {c:10} {w}: {m}', file=sys.stderr)
    return 1 if problems and '--warn' not in flags else 0

UI_MARK = '<!doctype' + ' html'   # split: kitbag.py itself is no page generator

def ui_check_stamp(kit=None):
    return osp.join(kit_path('shots', kit=kit), 'ui-check', 'stamp.json')

ROOT_OK = re.compile(r'^(\.runtime|\.state|org|rules|scheduled_tasks\.(json|lock)|[^/]*\.local\.[^/]+)/?$')   # machine, org and personal layers (levels layout, owner 2026-12-04)


def root_stray_warns(kit):
    """WARN ROOT-STRAY: an untracked or ignored entry at the live clone's root outside ROOT_OK (generated output belongs under .runtime/)."""
    code, out, _ = git(main_clone(kit), 'status', '--porcelain', '--ignored', '--', '.')
    rows = [ln[3:].strip('"') for ln in ([] if code else out.splitlines()) if ln[:2] in ('??', '!!')]
    return [('ROOT-STRAY', p, 'not a kit layer file: generated output goes under .runtime/ (crafty.py dir); a layer file: add it to kitbag.py ROOT_OK')
            for p in rows if '/' not in p.rstrip('/') and not ROOT_OK.match(p)]


def desc_near_warns(kit):
    """WARN SETTINGS-DESC-NEAR: settings.desc.json at >= 98% of its cap, so the next edit trims first (BUDGET is the error at 100%; tidy-24: 15 tokens of room)."""
    f = 'kitlib/bossy/settings.desc.json'
    n, cap = size_tokens(kit, f), BUDGETS['desc']
    return [('SETTINGS-DESC-NEAR', f, f'{n} tokens, {n * 100 // cap}% of the cap {cap}: trim a line before you add one')] if cap * 0.98 <= n <= cap else []


def ui_check_warns(kit):
    """WARN UI-CHECK: a changed page generator (a script holding UI_MARK; spec.py only seeds a test DOM) newer than the last passing ui-check."""
    code, out, _ = git(kit, 'diff', 'HEAD', '--name-only')
    if code:
        return []
    stamp = ui_check_stamp(kit)
    since = osp.getmtime(stamp) if osp.isfile(stamp) else 0
    hits = []
    for rel in out.splitlines():
        p = osp.join(kit, rel)
        if rel.endswith(('.py', '.js')) and not rel.startswith('kitlib/tests/') and rel != 'kitlib/crafty/spec.py' and osp.isfile(p) and osp.getmtime(p) > since:
            with open(p, encoding='utf-8', errors='replace') as fh:
                if UI_MARK in fh.read().lower():
                    hits.append(rel)
    return [('UI-CHECK', r, 'page generator changed since the last passing ui-check -> kitbag.py ui-check <its page>, read the 3 shots, then commit') for r in hits]

# the in-page checks, set as window.__uic on every load; pokey/lib/ui_checks.py page_check drives them (Playwright) per width x theme x
# state (selectors clicked in order, fresh storage): a full-page shot and height as loaded, then every <details> open: a second shot
# (-open) + the text that is clipped (ellipsis, line-clamp, clip-path, hidden overflow; wider than its box outside a scroll box) or squeezed
PAGE_JS = r'''(() => {
// every <details> open; resolves once each one's own toggle event ran (a page re-lays out on toggle: its capture and earlier listeners
// run first); one the page closed again or removed is not waited for
const openAll = () => new Promise((done) => { const wait = new Set([...document.querySelectorAll('details')].filter((d) => !d.open)); if (!wait.size) return done()
  const chk = () => { for (const d of wait) if (!d.open || !d.isConnected) wait.delete(d); if (!wait.size) done() }
  for (const d of wait) d.addEventListener('toggle', () => { wait.delete(d); chk() }, { once: true })
  wait.forEach((d) => { d.open = true }); setTimeout(chk, 0) })
// the page at rest, never a fixed sleep (a loaded machine runs late): fonts in, finite time-based animations / transitions done, the
// page's own window.uiBusy() false (its pending timers), then 2 frames (250 ms each without rAF); 300 rounds max, then it fails loudly
const settle = async () => { const frame = () => new Promise((r) => { let n = 0; const f = () => n++ || r(); requestAnimationFrame(() => setTimeout(f, 0)); setTimeout(f, 250) })
  await document.fonts.ready
  for (let i = 0; i < 300; i++) { await frame(); await frame()
    const run = document.getAnimations().filter((a) => a.playState === 'running' && a.timeline instanceof DocumentTimeline && a.effect && a.effect.getComputedTiming().endTime !== Infinity)
    if (!run.length && !(typeof window.uiBusy === 'function' && window.uiBusy())) return 0 }
  return 1 }
const scan = () => {
  const res = [], name = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).join('.') : '')
  for (const e of document.querySelectorAll('body, body *')) {
    if (e.closest('svg,script,style,noscript,#tip') || !e.getClientRects().length) continue
    const cs = getComputedStyle(e), txt = (e.innerText || '').trim().replace(/\s+/g, ' '), fs = parseFloat(cs.fontSize), lh = parseFloat(cs.lineHeight) || fs * 1.2
    if (!txt) continue
    // owner 2026-11-19: a one-line ellipsis passes when it fits, or when a title on it or its tile holds the full text
    const tip = ((e.closest('[title]') || {}).title || '').replace(/\s+/g, ' ')
    const why = cs.textOverflow === 'ellipsis' ? (e.scrollWidth <= e.clientWidth + 1 || tip.includes(txt) ? '' : 'text-overflow: ellipsis without a title holding the full text') : cs.webkitLineClamp && cs.webkitLineClamp !== 'none' ? `line-clamp ${cs.webkitLineClamp}`
      : cs.clipPath !== 'none' ? `clip-path ${cs.clipPath}` : /hidden|clip/.test(cs.overflowY) && e.scrollHeight > e.clientHeight + 1 ? `scrollHeight ${e.scrollHeight} > clientHeight ${e.clientHeight}`
      : /auto|scroll/.test(cs.overflowX) || cs.display === 'inline' ? '' : e.scrollWidth > e.clientWidth + 1 ? `scrollWidth ${e.scrollWidth} > clientWidth ${e.clientWidth}`
      : e.clientWidth > 0 && e.clientWidth < 4 * fs && txt.length > 6 && e.clientHeight > 3 * lh ? `squeezed: ${e.clientWidth} px wide, ${Math.round(e.clientHeight / lh)} lines` : ''
    if (why) res.push({ el: name(e), why, text: txt.slice(0, 80) })
  }
  return res
}
// a canvas page exposes window.uiBoxes() = {view: [x0, y0, x1, y1], boxes: [{id, key?, own?, b: [x, y, w, h]}]} (page px): each box inside
// view, no two boxes meet (a label never against its own node: own === key); 12 listed per kind, then a count
const layout = () => {
  if (typeof window.uiBoxes !== 'function') return []
  const { view: [a, b, c, d], boxes } = window.uiBoxes(), tol = 0.5, hits = { 'off-screen': [], overlap: [] }
  for (const x of boxes) { const [l, t, w, h] = x.b; if (l < a - tol || t < b - tol || l + w > c + tol || t + h > d + tol) hits['off-screen'].push(x.id) }
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const p = boxes[i], q = boxes[j]
    if ((p.own && p.own === q.key) || (q.own && q.own === p.key)) continue
    const [pl, pt, pw, ph] = p.b, [ql, qt, qw, qh] = q.b
    if (pl + tol < ql + qw && ql + tol < pl + pw && pt + tol < qt + qh && qt + tol < pt + ph) hits.overlap.push(`${p.id} x ${q.id}`)
  }
  return Object.entries(hits).flatMap(([why, l]) => l.slice(0, 12).map((t) => ({ el: 'layout', why, text: t.slice(0, 120) }))
    .concat(l.length > 12 ? [{ el: 'layout', why, text: `and ${l.length - 12} more` }] : []))
}
// a box marked data-fit (a card) sized to its content: 24+ px blank between its content's bottom and its own padding is a gap
const fit = () => [...document.querySelectorAll('[data-fit]')].flatMap((e) => {
  if (!e.getClientRects().length) return []
  const cs = getComputedStyle(e), r = document.createRange(); r.selectNodeContents(e)
  const gap = Math.round(e.getBoundingClientRect().bottom - parseFloat(cs.paddingBottom) - parseFloat(cs.borderBottomWidth) - r.getBoundingClientRect().bottom)
  return gap >= 24 ? [{ el: 'fit', why: `blank ${gap} px below the content`, text: (e.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 60) }] : []
})
// a card grid or wrapping row (items [data-fit], details, article, figure, .ci, .st) at desktop width, as loaded: a row ending 24+ px short of its box is an empty column (an auto-fill slot, a lone card)
// a multi-column box (CSS columns) leaves its later columns empty when it holds few cards: the content must reach within 24 px of its right edge
const cols = () => innerWidth < 1280 ? [] : [...document.querySelectorAll('body *')].flatMap((g) => {
  const cs = getComputedStyle(g); if ((cs.columnCount === 'auto' && cs.columnWidth === 'auto') || !g.getClientRects().length || !g.children.length) return []
  const end = g.getBoundingClientRect().right - parseFloat(cs.paddingRight), right = Math.max(...[...g.children].map((c) => c.getBoundingClientRect().right)), short = Math.round(end - right)
  return short >= 24 ? [{ el: 'rows', why: `CSS columns end ${short} px short of their box (empty columns): use a stretching grid`, text: (g.className || g.tagName).toString().slice(0, 80) }] : []
})
// a stray element: absolutely placed outside its parent's box (a class shared by a chart dot and a legend mark), or text cut by a clipping box / the window edge
const stray = () => [...document.querySelectorAll('body *')].flatMap((e) => {
  if (e.closest('svg,#tip,script,style') || !e.getClientRects().length) return []   // a closed fold's body has no box; its summary is checked
  const cs = getComputedStyle(e), r = e.getBoundingClientRect(), out = []
  if (r.right <= 0 || r.bottom <= 0) return []   // parked off-screen on purpose: screen-reader-only text (.sr)
  if (cs.position === 'absolute' && cs.zIndex === 'auto' && e.parentElement) { const p = e.parentElement.getBoundingClientRect(), tol = 6   // a z-index = an overlay (menu, popover)
    if (r.left < p.left - tol || r.right > p.right + tol || r.top < p.top - tol || r.bottom > p.bottom + tol) out.push({ el: 'stray', why: `absolute element ${Math.round(r.left)},${Math.round(r.top)} outside its parent box ${Math.round(p.left)}-${Math.round(p.right)} x ${Math.round(p.top)}-${Math.round(p.bottom)}`, text: `${e.tagName.toLowerCase()}.${String(e.className)} in ${String(e.parentElement.className || e.parentElement.tagName)}`.slice(0, 120) }) }
  if (![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) return out
  if (r.right > innerWidth + 1 && !e.closest('.sc,.tw')) out.push({ el: 'clip', why: `text ends ${Math.round(r.right - innerWidth)} px past the window edge`, text: (e.innerText || '').trim().slice(0, 80) })
  for (let a = e.parentElement; a && a !== document.body; a = a.parentElement) {
    const as = getComputedStyle(a); if (/auto|scroll/.test(as.overflowX + as.overflowY)) break
    if (/hidden|clip/.test(as.overflowX) && r.right > a.getBoundingClientRect().right + 1) { out.push({ el: 'clip', why: `text cut ${Math.round(r.right - a.getBoundingClientRect().right)} px by ${a.tagName.toLowerCase()}.${String(a.className)} (overflow ${as.overflowX})`, text: (e.innerText || '').trim().slice(0, 80) }); break }
  }
  return out
})
const rows = () => innerWidth < 1280 ? [] : [...document.querySelectorAll('body *')].flatMap((g) => {
  const cs = getComputedStyle(g); if (!(/grid/.test(cs.display) || (/flex/.test(cs.display) && cs.flexWrap === 'wrap')) || !g.getClientRects().length || g.closest('details:not([open])') || g.classList.contains('msn')) return []   // packed masonry: own heights by design (the masonry gap check covers it)
  const kids = [...g.children].filter((c) => c.getClientRects().length && !/absolute|fixed/.test(getComputedStyle(c).position))
  if (!kids.length || !kids.some((c) => c.matches('[data-fit],details,article,figure,.ci,.st'))) return []
  if (kids.length < 2) { const r = kids[0].getBoundingClientRect(), short = Math.round(g.getBoundingClientRect().right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth) - r.right)   // a lone card in a grid row
    return /grid/.test(cs.display) && short >= 24 ? [{ el: 'rows', why: `a lone card ends ${short} px short of its grid (cards stretch: auto-fit)`, text: (g.className || g.tagName).toString().slice(0, 80) }] : [] }
  const end = g.getBoundingClientRect().right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth), rs = []   // a row: items whose heights overlap (a margin shifts one top)
  const nm = (c) => ((c.querySelector('.k,summary,h3') || {}).textContent || c.id || c.className).trim().replace(/\s+/g, ' ').slice(0, 30)
  for (const c of kids) { const r = c.getBoundingClientRect(), it = { n: nm(c), h: r.height, k: c.classList[0] || c.tagName }, row = rs.find((x) => r.top < x.bottom - 1 && r.bottom > x.top + 1); if (row) { row.right = Math.max(row.right, r.right); row.bottom = Math.max(row.bottom, r.bottom); row.ids.push(c.id || c.className); row.its.push(it) } else rs.push({ top: r.top, bottom: r.bottom, right: r.right, ids: [c.id || c.className], its: [it] }) }
  // an even grid (every card one width) that wrapped may end its last row short: leftover, no empty column; one short row still is
  const ws = kids.map((c) => c.getBoundingClientRect().width), even = /grid/.test(cs.display) && rs.length > 1 && Math.max(...ws) - Math.min(...ws) < 1
  const last = rs.reduce((a, x) => (x.right < a.right ? x : a)), short = even ? 0 : Math.round(end - last.right)
  // vertical: like tiles (one class) side by side end within 48 px of each other; tiles of different classes may differ (a fixed-height trend beside flag cards)
  const tall = rs.flatMap((x) => [...new Set(x.its.map((i) => i.k))].map((k) => x.its.filter((i) => i.k === k)).filter((g) => g.length > 1)).map((g) => ({ g, d: Math.round(Math.max(...g.map((i) => i.h)) - Math.min(...g.map((i) => i.h))) })).filter((y) => y.d > 48)
  return (short >= 24 ? [{ el: 'rows', why: `a card row ends ${short} px short of its box (an empty column)`, text: `${g.className || g.tagName}: ${last.ids.join(', ')}`.slice(0, 120) }] : [])
    .concat(tall.map((y) => ({ el: 'rows', why: `card heights in one row differ by ${y.d} px (max 48): restructure the row`, text: y.g.map((i) => `${i.n} ${Math.round(i.h)} px`).join(' | ').slice(0, 160) })))
})
// an svg drawn over a sibling tile (a stretched flex tile's svg sized from its aspect ratio), any width: svg boxes vs the other tiles of its grid / flex box
const svgs = () => [...document.querySelectorAll('body *')].flatMap((g) => {
  if (!/grid|flex/.test(getComputedStyle(g).display) || !g.getClientRects().length) return []
  const kids = [...g.children].filter((c) => c.getClientRects().length && !/absolute|fixed/.test(getComputedStyle(c).position)), out = []
  for (const c of kids) for (const s of c.querySelectorAll('svg')) {
    if (s.parentElement.closest('svg') || !s.getClientRects().length) continue
    const r = s.getBoundingClientRect().toJSON()   // what shows: cut by each clipping box up to its tile
    for (let e = s.parentElement; e; e = e === c ? null : e.parentElement) if (getComputedStyle(e).overflow !== 'visible') { const q = e.getBoundingClientRect(); r.left = Math.max(r.left, q.left); r.top = Math.max(r.top, q.top); r.right = Math.min(r.right, q.right); r.bottom = Math.min(r.bottom, q.bottom) }
    r.width = r.right - r.left; r.height = r.bottom - r.top; if (r.width <= 0 || r.height <= 0) continue
    for (const o of kids) { if (o === c) continue; const q = o.getBoundingClientRect()
      if (r.left + 1 < q.right && q.left + 1 < r.right && r.top + 1 < q.bottom && q.top + 1 < r.bottom) out.push({ el: 'svg', why: `svg ${Math.round(r.width)}x${Math.round(r.height)} px in one tile draws over a sibling tile (size it from its tile: absolute inset 0)`, text: `${String(c.className || c.tagName)} x ${String(o.className || o.tagName)}`.slice(0, 120) }) }
  }
  return out
})
// links never navigate the page away (owner, 2026-11-17): the kit's own pages (relative, file:) open in the page drawer (data-dw);
// web URLs (MR, task, doc) in a new tab; '#' anchors and app links (vscode:, mailto:) stay as they are
const links = () => [...document.querySelectorAll('a[href]')].flatMap((a) => {
  const h = a.getAttribute('href') || '', web = /^https?:/i.test(h), app = /^[a-z][a-z0-9+.-]*:/i.test(h) && !web && !/^file:/i.test(h)
  if (h.startsWith('#') || app || a.hasAttribute('data-dw') || (web && a.target === '_blank')) return []
  return [{ el: 'link', why: web ? 'a web link opens in this tab: target=_blank' : 'a link to a kit page navigates away: open it in the page drawer (data-dw)', text: `${a.textContent.trim().slice(0, 40)} -> ${h.slice(0, 80)}` }]
})
window.__uic = { openAll, settle, scan, layout, fit, cols, stray, rows, svgs, links }
})()'''

def lane_ids_shown(page, kit=None):
    """K55: bare lane ids in a page's shown text (<product><k> as a word, k >= 2; a base <product> before " · " or after "env " /
    "lane "), lanes from kit.local.json localEnv.envs (lanes.max); each hit with its context. No lanes configured: none."""
    le = local_config(kit or KIT_DIR, 'kit.local.json').get('localEnv') or {}
    envs = le.get('envs') or {}
    alts = [r'(?<![\w·./\\-])(?<!phone )lane-\d{2,}(?= · )|(?<=env )lane-\d{2,}(?![\w·./\\-])'] if envs and le.get('laneIds') == 'nn' else []   # N3 ids, a lane context only (phone lanes may share them)
    for e, v in envs.items():
        q = re.escape(e)
        alts.append(rf'(?<![\w·./\\-]){q}(?= · )|(?<=env ){q}(?![\w·./\\-])|(?<=lane ){q}(?![\w·./\\-])')
        alts += [rf'(?<![\w·./\\-]){q}{k}(?![\w·./\\-])' for k in range(2, int(((v or {}).get('lanes') or {}).get('max') or 1) + 1)]
    if not alts:
        return []
    with open(page, encoding='utf-8', errors='replace') as fh:
        page_html = fh.read()
    text = html.unescape(re.sub(r'<[^>]+>', ' ', re.sub(r'(?is)<(script|style)\b.*?</\1>', ' ', page_html)))
    return [f'{m.group(0)}: ...{text[max(0, m.start() - 30):m.end() + 30].strip()}...' for m in re.finditer('|'.join(alts), text)][:20]

def served_dupes(url):
    """The served dashboard's each-fact-once check (owner 2026-12-05; dash_live.section_dupes) on the section files it serves."""
    code, out, err = run([sys.executable, '-X', 'utf8', '-m', 'bossy.lib.dash_live', 'dupes', url], cwd=osp.join(KIT_DIR, 'kitlib'), timeout=120)   # param-ok: hang bound
    try:
        return [tuple(x) for x in json.loads(out.splitlines()[-1])]
    except (ValueError, IndexError):
        return [(f'check failed (exit {code}): {(err or out).strip()[-200:]}', ['?'])]


def cmd_ui_check(a):
    """ui-check <page.html> [--widths 1920,1366,900,390] [--open id,id] [--click 'sel,sel;sel']: PAGE_JS (light + dark; each --click state after
    the page as loaded; --open runs before every state: the page's window.uiOpen(id), the dashboard: a section with its lazy groups); exit 1 on clipped text, a failed click, a layout box (window.uiBoxes) off-screen or overlapping, an svg over a sibling tile or a [data-fit]
    card with 24+ px blank below its content, a card row 24+ px short of its box at 1280+ px or a link that navigates away (kit
    pages: the drawer, data-dw; web URLs: target=_blank), 0 = pass + stamp."""
    flags, rest = parse_opts(a, {'--widths', '--click', '--open'})
    widths = str(flags.get('--widths') or '1920,1366,900,390')
    url = bool(rest) and bool(re.match(r'http://127\.0\.0\.1:\d+/', rest[0]))   # the served dashboard (kitbag_serve.py)
    if len(rest) != 1 or not (url or osp.isfile(rest[0])) or not re.fullmatch(r'\d+(,\d+)*', widths):
        print('usage: kitbag.py ui-check <page.html> [--widths 1920,1366,900,390] [--open <id>,<id>] [--click "<selector>,<selector>;<selector>"]', file=sys.stderr)
        return 2
    if flags.get('--click') and stdout_is_file():   # an unquoted 'a > b' made the shell write stdout to a file named b (a stray 'summary')
        print('kitbag ui-check: stdout goes to a file: an unquoted ">" in --click redirects it; quote the selector '
              '(to keep a log on purpose: pipe through tee)', file=sys.stderr)
        return 2
    states = [[]] + [[x.strip() for x in s.split(',') if x.strip()] for s in str(flags.get('--click') or '').split(';') if s.strip()]
    shots = osp.join(kit_path('shots', create=True), 'ui-check')
    os.makedirs(shots, exist_ok=True)
    stem = 'served' if url else re.sub(r'\.html?$', '', osp.basename(rest[0]), flags=re.I)
    job = {'fns': PAGE_JS, 'href': rest[0] if url else Path(osp.abspath(rest[0])).as_uri(), 'widths': [int(w) for w in widths.split(',')],
           'states': states, 'out': shots.replace('\\', '/'), 'stem': stem, 'opens': [x.strip() for x in str(flags.get('--open') or '').split(',') if x.strip()]}
    code, out, err = run([sys.executable, '-X', 'utf8', '-m', 'pokey.lib.ui_checks', 'page-check'], cwd=osp.join(KIT_DIR, 'kitlib'),
                         timeout=kit_param('uiCheck.timeoutSec'), param='uiCheck.timeoutSec', stdin=json.dumps(job))
    try:
        res = json.loads(out.splitlines()[-1])
    except (ValueError, IndexError):
        why = next((ln.strip() for ln in reversed((err or out).splitlines()) if re.match(r'\s*[\w.]*(Error|Exception)\b', ln)), '')   # a traceback ends in its error line
        print(f'kitbag ui-check: the headless render failed (exit {code}): {why}\n{err or out}', file=sys.stderr)
        return 2
    bad = 0
    for r in res:
        print(f"{r['width']} px {r['theme']} {r['state']}: {r['shot']} · {r.get('height', 0)} px tall as loaded · {len(r['clipped'])} clipped")
        for c in r['clipped']:
            print(f"  CLIP {c['el']}: {c['why']} ({c['text']})")
        bad += len(r['clipped'])
    lane_bad = [] if url else lane_ids_shown(rest[0])   # served: the same file, checked as a file
    for ln in lane_bad:
        print(f'  LANE-ID {ln}')
    dup_bad = served_dupes(rest[0]) if url else []
    for fld, secs in dup_bad:
        print(f"  DUP-FACT {fld}: {', '.join(secs)}")
    if bad or lane_bad or dup_bad:
        print(f'kitbag ui-check: {bad + len(lane_bad) + len(dup_bad)} issue(s): content wraps, never truncates; lanes show as <product>·<Bird>; '
              'each fact in one section (kit-admin.md "Dashboard", envy reference.md "Names")')
        return 1
    stamp = ui_check_stamp()
    os.makedirs(osp.dirname(stamp), exist_ok=True)
    with open(stamp, 'w', encoding='utf-8') as fh:
        json.dump({'at': kit_stamp(), 'page': osp.abspath(rest[0]), 'widths': widths}, fh)
    print('kitbag ui-check: no clipped text; now read each shot (overlap, gaps, contrast) before the commit')
    return 0

# ---- audit: findings, shared helpers, stamp (scan: kitbag_admin.py)
# user-named subtrees (or samples): never "missing"
USER_MAPS = ('localEnv', 'repos', 'repoAliases', 'targets', 'linkFromByTarget', 'tracker.statuses', 'tracker._examples',
  'gate.startHeapGB', 'lanes', 'app', 'localFiles', 'deploy.minIntervalHours', 'tests', 'qa.targets', 'qa.lanes', 'qa.userRecipes', 'masking.rules', 'runtimes')
AUTOMATIC = {'input', 'args', 'matches', 'error', 'host', 'home', 'pid', 'pwd', 'profile', 'this', 'event', 'sender', 'ofs',
   'psitem', 'iswindows', 'islinux', 'ismacos', 'executioncontext', 'myinvocation', 'psboundparameters', 'lastexitcode'}
AUDIT_VERBS = {'stamp': lambda kit, flags: cmd_stamp(kit)}   # kitbag_admin.py adds setup, config, recover, scan
findings = []

def out(level, code, where, what, fix=''):
    findings.append({'level': level, 'code': code, 'where': where, 'what': what, 'fix': fix})

def stdout_is_file():
    """Return True when sys.stdout is redirected to a regular file."""
    try:
        import stat
        return stat.S_ISREG(os.fstat(sys.stdout.fileno()).st_mode)
    except (OSError, ValueError, AttributeError):
        return False


def run(cmd, cwd=None, timeout=60, stdin='', param='', shell=False):
    """(exit code, stdout, stderr); 124 = timeout, 127 = not runnable. param=<key>: its duration is that param's observation (src=elapsed)."""
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, shell=shell)
        if param and p.returncode == 0:   # a fast failure says nothing about the timeout
            param_obs(param, time.monotonic() - t0, unit='s')
        return p.returncode, (p.stdout or '').strip(), (p.stderr or '').strip()
    except subprocess.TimeoutExpired:
        if param:
            param_obs(param, time.monotonic() - t0, result='timeout', unit='s')
        return 124, '', f'timed out after {timeout} s'
    except OSError as e:
        return 127, '', str(e)

def git(kit, *a, timeout=60, param=''):
    return run(['git', '-C', kit, *a], timeout=timeout, param=param)

def load_json(path):
    """(data, error): data None when the file is missing or invalid."""
    if not osp.isfile(path):
        return None, 'missing'
    try:
        with open(path, encoding='utf-8-sig') as f:
            return json.load(f), None
    except json.JSONDecodeError as e:
        return None, f'invalid JSON ({e.msg}, line {e.lineno})'
    except (UnicodeDecodeError, OSError) as e:
        return None, f'unreadable ({e})'

def key_paths(d, prefix=''):
    """Dotted key paths of nested objects (lists and user-named maps are leaves)."""
    for k, v in (d or {}).items():
        if k.startswith('_'):
            continue
        p = f'{prefix}{k}'
        yield p
        if isinstance(v, dict) and not any(p == m or p.startswith(m + '.') for m in USER_MAPS):
            yield from key_paths(v, p + '.')

def git_ignored(kit, rels):
    """The rels git ignores (.gitignore, .git/info/exclude, core.excludesFile); empty when kit is no repo's top folder."""
    rc, top, _ = git(kit, 'rev-parse', '--show-toplevel')
    if rc or osp.normcase(osp.realpath(top)) != osp.normcase(osp.realpath(kit)):
        return set()
    rc, o, _ = run(['git', '-C', kit, 'check-ignore', '-z', '--stdin'], stdin='\0'.join(rels))
    return set(o.split('\0')) - {''} if rc in (0, 1) else set()

def tracked(kit):
    rc, o, _ = git(kit, 'ls-files')   # an unmerged file (a rebase with conflicts) has one entry per stage: once each
    return list(dict.fromkeys(x for x in o.splitlines() if x)) if rc == 0 else []

def strip_ps_comments(text):
    text = re.sub(r'<#.*?#>', lambda m: '\n' * m.group(0).count('\n'), text, flags=re.S)
    return '\n'.join(re.sub(r'(^|\s)#(?![>{]).*$', r'\1', l) if not re.search(r"""['"][^'"]*#""", l) else l for l in text.split('\n'))

def ps_case(t):
    """One variable assigned under two spellings ($L, $l) in one function (or the script body): [(line, b, a, line_a)]."""
    code = re.sub(r"""@'.*?'@|@".*?"@""", lambda m: '\n' * m.group(0).count('\n'), strip_ps_comments(t), flags=re.S)
    scopes, stack, depth, sid, pending = {}, [(0, -1)], 0, 0, None   # stack: (scope id, depth it closes at)
    for ln, line in enumerate(code.split('\n'), 1):
        if re.match(r'\s*function\s+[\w:-]+', line, re.I):
            sid += 1; pending = sid
        cur = pending if pending is not None else stack[-1][0]
        line = re.sub(r"""'[^']*'|"(?:[^"`]|`.)*\"""", '""', line)   # quoted text is data
        for m in re.finditer(r'\$(?:script:|local:)?([A-Za-z_]\w*)\s*(?:=(?![=~])|\+=)|foreach\s*\(\s*\$([A-Za-z_]\w*)\s+in\b', line, re.I):
            n = m.group(1) or m.group(2)
            if n.lower() not in AUTOMATIC:
                scopes.setdefault(cur, {}).setdefault(n.lower(), {}).setdefault(n, ln)
        for ch in line:
            if ch == '{':
                depth += 1
                if pending is not None:
                    stack.append((pending, depth)); pending = None
            elif ch == '}':
                if len(stack) > 1 and stack[-1][1] == depth:
                    stack.pop()
                depth -= 1
    hits = []
    for vars_ in scopes.values():
        for forms in vars_.values():
            if len(forms) > 1:
                (a, la), (b, lb) = sorted(forms.items(), key=lambda x: x[1])[:2]
                hits.append((lb, b, a, la))
    return sorted(hits)

def cmd_stamp(kit):
    """Write or update last-kitty-audit timestamp stamp file under state/cache."""
    p = kit_path('last-kitty-audit', create=True, kit=kit)
    now = kit_stamp()
    with open(p, 'w', encoding='utf-8') as f:
        f.write(now + '\n')
    out('FIX', 'AUDIT-STAMP', p, f'last kit audit = {now} (the SessionStart nudge resets)')

def audit_main(a):
    """CLI dispatcher for `kitbag.py audit` subcommands."""
    verb = a[0]
    flags, _ = parse_opts(a[1:], {'--kit', '--json'})
    # scan: this file's kit (the worktree being changed); other verbs: the live clone
    kit = osp.abspath(flags.get('--kit') or (KIT_DIR if verb == 'scan' else main_clone(KIT_DIR)))
    AUDIT_VERBS[verb](kit, flags)
    order = {'FIX': 0, 'ACT': 1, 'ASK': 2, 'WARN': 3, 'INFO': 4}
    for x in sorted(findings, key=lambda x: (order[x['level']], x['code'], x['where'])):
        print(f"{x['level']:4} {x['code']} {x['where']}: {x['what']}" + (f" -> {x['fix']}" if x['fix'] else ''))
    n = {lv: sum(1 for x in findings if x['level'] == lv) for lv in order}
    print(f'kitbag audit {verb} ({kit}): ' + (', '.join(f'{v} {k}' for k, v in n.items() if v) or 'nothing found'))
    if '--json' in flags:
        with open(flags['--json'], 'w', encoding='utf-8') as f:
            json.dump(findings, f, indent=1)
    return 1 if n['ACT'] or n['ASK'] else 0

# ---- registry: _manifest lists crew parts and caps, lint checks files and front matter (JSON Schema subset) against it
TODO = 'TODO(new)'   # stub left by kitbag.py new (kitbag_scaffold.py); lint TODO-STUB refuses it
SCHEMAS = {
 'skill': {'type': 'object', 'required': ['name', 'description'], 'additionalProperties': False,
   'properties': {'name': {'type': 'string', 'pattern': r'^[a-z][a-z0-9-]*$'},
       'description': {'type': 'string', 'pattern': r'^Load when: .+ Not when: .+->', 'maxLength': 450},
       'argument-hint': {'type': 'string'}}},
 'agent': {'type': 'object', 'required': ['name', 'description'], 'additionalProperties': False,
   'properties': {'name': {'type': 'string', 'pattern': r'^[a-z][a-z0-9-]*$'},
       'description': {'type': 'string', 'pattern': r'Spawned by .+Precondition: .+Not for', 'maxLength': 480},   # the Agent tool lists each in every role that has it
       'tools': {'type': 'string', 'minLength': 3}, 'disallowedTools': {'type': 'string', 'minLength': 3}, 'model': {'type': 'string', 'enum': ['fable', 'sonnet', 'opus', 'haiku', 'inherit']},
       'omitClaudeMd': {'type': 'string', 'enum': ['true']},   # no CLAUDE.md / AGENTS.md / rules at start
       'skills': {'type': 'string', 'minLength': 3},
       'experimental': {'type': 'string', 'pattern': r'^cacheTtl: (5m|1h)$'}}},   # Claude Code per-agent prompt cache TTL
 'character': {'type': 'object', 'required': ['traits', 'bias', 'catchphrase', 'never'], 'additionalProperties': False,
    'properties': {x: {'type': 'string', 'minLength': 3} for x in ('traits', 'bias', 'catchphrase', 'never')}},
 'manifest-agent': {'type': 'object', 'required': ['job', 'kinds', 'roles', 'skill', 'tools', 'usedIn', 'cant', 'character'], 'additionalProperties': False,
     'properties': {'job': {'type': 'string', 'minLength': 3}, 'kinds': {'type': 'array', 'items': {'type': 'string'}},
         'roles': {'type': 'array', 'items': {'type': 'string'}}, 'skill': {'type': 'string'},
         'tools': {'type': 'string', 'minLength': 3}, 'usedIn': {'type': 'array', 'items': {'type': 'string'}},
         'cant': {'type': 'string', 'minLength': 3}, 'character': {'type': 'object'}}},
}
from _kit.jsonio import schema_errors   # noqa: E402,F401  (one validator: lint formats, local step replies, the bench)

PARITY_JSON = 'kitlib/crafty/parity.json'   # the adapter families (manifest 'adapters')

def manifest(kit=None):
    """Load parsed `_manifest.json` from kit root (or KIT_DIR)."""
    try:
        man = json.loads(read(osp.join(kit or KIT_DIR, PATHS_JSON)) or '{}').get('_manifest') or {}
        return {**man, 'adapters': (json.loads(read(osp.join(kit or KIT_DIR, PARITY_JSON)) or '{}').get('adapters') or {})} if man else man
    except ValueError:
        return {}

# ---- runOn: the run units of models.runOn (cloud | local each): <agent> and <agent>@<kind | role> (coordinator spawns) from
# _manifest.agents, <agentType>:<step label> (workflow steps) from _manifest.workflows.<w>.units { <Phase>: "unit ..." };
# a unit ending ! runs before the workflow reads its CONFIG line: always cloud
def runon_units(kit=None):
    """{unit: {'by': 'coordinator' | '<workflow> <Phase>[, ...]', 'boot': bool}} in manifest order."""
    man, out = manifest(kit), {}
    for a, m in (man.get('agents') or {}).items():
        if a != 'steppy':   # steppy runs workflow steps only: steppy:<label>
            for u in [a] + [f'{a}@{x}' for x in list(m.get('kinds') or []) + list(m.get('roles') or [])]:
                out[u] = {'by': 'coordinator', 'boot': False}
    for w, wm in (man.get('workflows') or {}).items():
        for ph, us in ((wm or {}).get('units') or {}).items():
            for u in str(us).split():
                e = out.setdefault(u.rstrip('!'), {'by': '', 'boot': False})
                e['by'] = ', '.join(x for x in (e['by'], f'{w} {ph}') if x) if f'{w} ' not in e['by'] else e['by']
                e['boot'] = e['boot'] or u.endswith('!')
    return out


def runon_unit_of(agent_type, label, units=None):
    """A workflow step's unit, as the workflows compute it: <agentType>:<label up to : @ ~ or space, -retry cut>; with units
    given, an older <name>-<id> label (release-X1) maps to the longest unit it starts with."""
    u = f"{agent_type}:{re.sub(r'-retry$', '', re.split(r'[:@~ ]', str(label or ''))[0])}"
    if units is not None and u not in units:
        hit = [x for x in units if x.startswith(f'{agent_type}:') and u.startswith(x + '-')]
        return max(hit, key=len) if hit else u
    return u


def runon_lint(k, man, bad):
    """RUNON: kit.example.json models.runOn names every unit once, each cloud | local; a workflow step label maps to a declared unit."""
    units = runon_units(k.dir)
    try:
        ro = ((json.loads(k.texts.get(PATHS_JSON, '') or '{}').get('models') or {}).get('runOn')) or {}
    except ValueError:
        return
    for u in sorted(set(ro) - set(units)):
        bad('RUNON', PATHS_JSON, f'models.runOn "{u}" is no run unit (crafty.py local bench runon lists them): a typo, or register it in _manifest')
    for u in [x for x in units if x not in ro]:
        bad('RUNON', PATHS_JSON, f'models.runOn misses unit "{u}" ({units[u]["by"]}): crafty.py local bench runon -Write <file> adds it as cloud')
    for u, v in ro.items():
        on = v.get('on') if isinstance(v, dict) else v
        if on not in ('cloud', 'local'):
            bad('RUNON', PATHS_JSON, f'models.runOn "{u}" = {json.dumps(v)[:60]}: cloud | local | {{"on": .., "evidence": ..}}')
        elif on == 'local' and (units.get(u) or {}).get('boot'):
            bad('RUNON', PATHS_JSON, f'models.runOn "{u}" runs before the workflow reads CONFIG: always cloud, set it cloud')
    for w, p in k.workflows.items():
        mine = {x.rstrip('!') for us in (((man.get('workflows') or {}).get(w) or {}).get('units') or {}).values() for x in str(us).split()}
        src = k.texts.get(p, '')
        for m in re.finditer(r"""label:\s*[`']([a-z][\w-]*)[:`'@][^\n]*?agentType:\s*'([\w-]+)'|SO\([`']([a-z][\w-]*)[:`'][^\n]*?agentType:\s*'([\w-]+)'""", src):
            u = runon_unit_of(m.group(2) or m.group(4), m.group(1) or m.group(3))
            if u not in mine:
                bad('RUNON', f'{p}:{src.count(chr(10), 0, m.start()) + 1}', f'step unit {u} is not in _manifest.workflows.{w}.units: add it under its phase')
        for m in re.finditer(r"""runStep\([^
]*?[`'"],\s*[`']([a-z][\w-]*)[:`'@]""", src):   # runStep(cmd, 'label', 'Phase'): a steppy step
            u = runon_unit_of('steppy', m.group(1))
            if u not in mine:
                bad('RUNON', f'{p}:{src.count(chr(10), 0, m.start()) + 1}', f'step unit {u} is not in _manifest.workflows.{w}.units: add it under its phase')

# ---- tools: per-role allowlists (owner 2026-11-24: the coordinator keeps every tool, a crew role only what its list names)
TOOLS_LINE_RX = re.compile(r'^(?:tools|disallowedTools):[^\r\n]*(\r?\n)', re.M)

def tools_live(kit):
    """Grants render only into the installed kit (<workspace>/.claude: the agents Claude Code loads), never a worktree's files."""
    return osp.basename(osp.normpath(kit)) == '.claude' and not osp.isfile(osp.join(kit, '.git'))   # a linked worktree's .git is a file

def role_tools(name, kit=None, local=False):
    """A role's front matter tools: _manifest.agents.<name>.tools, toolSets expanded; local: + kit.local.json tools.roles.<name>
    (the org's MCP servers: their names never enter a tracked file). None = no manifest entry."""
    m = manifest(kit)
    spec = ((m.get('agents') or {}).get(name) or {}).get('tools')
    if not isinstance(spec, str):
        return None
    sets, out = m.get('toolSets') or {}, []
    for t in [x.strip() for x in spec.split(',') if x.strip()]:
        out += [u.strip() for u in (sets[t].split(',') if t in sets else [t]) if u.strip() and u.strip() not in out]
    grants = ((local_config(kit or KIT_DIR, 'kit.local.json').get('tools') or {}).get('roles') or {}).get(name) if local else None
    out += [g for g in (grants if isinstance(grants, list) else []) if isinstance(g, str) and re.fullmatch(r'mcp__[\w*-]+|[A-Z]\w*', g) and g not in out]   # one tool name each: no injected line
    return ', '.join(out)

def set_tools_line(text, tools):
    """The front matter with one `tools:` line (a disallowedTools line goes), the file's line ending kept."""
    head = re.match(r'^---\r?\n.*?\r?\n---', text, re.S)
    if not head or not tools:
        return text
    fm = head.group(0)
    eol = '\r\n' if '\r\n' in fm else '\n'
    body = TOOLS_LINE_RX.sub('', fm)
    at = re.search(r'^model:', body, re.M)
    pos = at.start() if at else body.rfind(eol + '---') + len(eol)
    return body[:pos] + f'tools: {tools}{eol}' + body[pos:] + text[len(fm):]

TOOL_WORDS = ('WebFetch', 'WebSearch', 'Monitor', 'TaskStop', 'ToolSearch', 'NotebookEdit', 'SendMessage', 'AskUserQuestion', 'TodoWrite',
  'CronCreate', 'CronDelete', 'CronList', 'Skill tool', 'Workflow(')

def tools_named(line):
    """The tools a step line calls (TOOLS-SCOPE): a spawn = Agent, `<Name> tool`, a distinctive tool name, an mcp__ name; front matter skipped."""
    if re.match(r'^(name|description|tools|disallowedTools|model):', line):
        return []
    out = ['Agent'] if re.search(r'\bspawns?\b|\bAgent tool\b', line) and not re.search(r'cannot spawn|No Agent tool', line) else []
    out += [m for m in re.findall(r'\b(Read|Write|Edit|Bash|PowerShell|Glob|Grep) tool\b', line)]   # ref-ok: a Claude Code tool name (a step naming it needs the grant)
    out += [w.split(' ')[0].rstrip('(') for w in TOOL_WORDS if re.search(r'\b' + re.escape(w) + (r'\b' if w[-1].isalnum() else ''), line)]
    return out + re.findall(r'\bmcp__[\w-]+', line)

CHAR_RX = re.compile(r'^\*\*Character:\*\*\s*(.*?)(?=\n\s*\n|\Z)', re.S | re.M)

def character_of(text):
    """The Character block of an agent file as {traits, bias, catchphrase, never} ({} when absent)."""
    m = CHAR_RX.search(text or '')
    if not m:
        return {}
    flat = re.sub(r'\s+', ' ', m.group(1)).strip()
    mm = re.match(r'^traits: (.+?) · bias: (.+?) · catchphrase: "(.+?)" · never: (.+?)\.?$', flat)
    return dict(zip(('traits', 'bias', 'catchphrase', 'never'), mm.groups())) if mm else {'_raw': flat}

def old_name_rx(old):
    # bare, file or joined name (last-<old>, <old>s, <old>-x); a same-stem <name>.stamp is none
    return re.compile(r'(?<![\w.-])((?:\w+-)*)' + re.escape(old) + r'((?:s|-\w+)*)(?![\w-])(?!\.(?:local\.)?stamp\b)')


def yaml_problems(text):
    """[(line, why)]: a plain scalar holding ': ' (or ending in ':') is invalid YAML; PyYAML, when installed, parses it too."""
    out, block = [], None
    for i, ln in enumerate(text.split('\n'), 1):
        s = ln.rstrip(); ind = len(s) - len(s.lstrip(' '))
        if block is not None:
            if not s.strip() or ind > block:
                continue
            block = None
        if not s.strip() or s.lstrip().startswith('#'):
            continue
        m = re.match(r'''^\s*(?:-\s+)?(?:"[^"]*"|'[^']*'|[^\s#'"{\[][^:#]*?)\s*:(?:\s+(.*))?$''', s)
        v = re.sub(r'\s+#.*$', '', (m.group(1) or '') if m else '').strip()
        if re.match(r'^[|>][-+0-9]*$', v):
            block = ind
        elif v and v[0] not in '"\'[{&*!|>' and (': ' in v or v.endswith(':')):
            out.append((i, f'plain scalar with ": " (quote it): {v[:60]}'))
    try:
        import yaml
        yaml.safe_load(text)
    except ImportError:
        pass
    except Exception as e:   # yaml.YAMLError
        mk = getattr(e, 'problem_mark', None)
        out.append(((mk.line + 1) if mk else 0, str(e).split('\n')[0]))
    return out

# ---- parity: every adapter x its family's verbs (kit-admin.md "Parity", kitlib/crafty/parity.json)
# a registration: Register-KitAdapter <kind> <name> <@{...} | $var[.Clone()]> (ps1) or ADAPTERS['<kind>']['<name>'] = {...} (py)
AD_REG = re.compile(r"""\bregister\(\s*['"]([\w-]+)['"],\s*['"]([\w-]+)['"],\s*|ADAPTERS(?:\[['"]([\w-]+)['"]\]|\.setdefault\(['"]([\w-]+)['"],\s*\{\}\))\[['"]([\w-]+)['"]\]\s*=""")
AD_KEY = re.compile(r"""(['"]?)([\w.*-]+)\1\s*(=(?!=)|:)""")   # a key of an adapter's hashtable / dict
AD_DELEGATE = re.compile(r"""\$KitAdapters(?:\.([\w-]+)|\[['"]([\w-]+)['"]\])(?:\.([\w-]+)|\[['"]([\w-]+)['"]\])""")   # '*' = another adapter's verbs
ktext = lambda k, rel: k.texts.get(rel) or read(osp.join(k.dir, rel))   # settings.json: not in every k.texts
AD_EXT, AD_COMMENT = ('.py',), r'(?m)^[ \t]*(#|//).*$'   # adapters.register(kind, name, {...}) or ADAPTERS['<kind>']['<name>'] = {...} (lib/browser.py)
kebab = lambda v: re.sub('([A-Z])', r'-\1', v).lower()   # Test-KitCap: cap commentEdit = verb comment-edit
# a verb whose whole body only refuses: { [param(..)] throw 'UNSUPPORTED ..' | '..not supported' } (ps1), lambda ..: sys.exit / raise (py)
AD_STUB = re.compile(r"""(?:\{\s*(?:param\([^)]*\)\s*;?\s*)?throw|lambda[^:\n]*:\s*(?:sys\.exit|raise\s+\w+)\()\s*\(?\s*[f$]?['"][^'"\n]*(?:UNSUPPORTED|not supported)[^\n]*""", re.I)
AD_ROUTERS = {'Invoke-HostVerb': ('git-host', {'ci.': 'ci'})}   # a dispatcher whose family is computed, not literal: (family, {verb prefix: family})

def adapter_calls(k):
    """{family: {verb: 'file:line'}} of every literal verb or cap the kit's code dispatches (owner 2026-11-24: cells from code, not
    only parity.json): Invoke-KitAdapter <fam> <name> <verb>, Test-KitCap <fam> <name> <cap>, any function that forwards $Verb /
    $Cap to them (found, never listed: __TrA, __TrCan), AD_ROUTERS, and Python `<var> = ADAPTERS['<fam>']...` then <var>['<verb>']
    / .get('<verb>') within 15 lines."""
    out, texts = {}, {f: re.sub(AD_COMMENT, '', t) for f, t in k.texts.items() if re.match(r'(skills|kitlib(?!/tests/)|workflows)/', f) and f.endswith(AD_EXT)
                      and '.local.' not in f and '/kitbag' not in f}
    def add(fam, v, f, t, i):
        if fam and re.match(r'^[A-Za-z][\w.-]*$', v or ''):
            out.setdefault(fam, {}).setdefault(v, f'{f}:{t.count(chr(10), 0, i) + 1}')
    fwd = {}   # forwarding function -> its family (a literal family, the verb or cap passed through)
    for f, t in texts.items():
        for m in re.finditer(r"""(?:Invoke-KitAdapter|Test-KitCap)\s+'?([\w-]+)'?\s+\S+\s+\$(?:Verb|Cap)\b""", t):
            fn = list(re.finditer(r'(?m)^\s*function\s+([\w-]+)', t[:m.start()]))
            if fn:
                fwd[fn[-1].group(1)] = (m.group(1), {})
    for f, t in texts.items():
        for m in re.finditer(r"""(?:Invoke-KitAdapter|Test-KitCap)\s+'([\w-]+)'\s+\S+\s+'?([A-Za-z][\w.-]*)'?|(?:Invoke-KitAdapter|Test-KitCap)\s+([a-z][\w-]*)\s+\S+\s+'?([A-Za-z][\w.-]*)'?""", t):
            add(m.group(1) or m.group(3), m.group(2) or m.group(4), f, t, m.start())
        for fn, (fam, pre) in {**fwd, **AD_ROUTERS}.items():
            for m in re.finditer(r"""(?<![\w$-])%s\s+'?([A-Za-z][\w.-]*)'?""" % re.escape(fn), t):
                p = next((x for x in pre if m.group(1).startswith(x)), None)
                add(pre[p] if p else fam, m.group(1)[len(p):] if p else m.group(1), f, t, m.start())
        if f.endswith('.py'):
            for m in re.finditer(r"""(?:(\w+)\s*=|for\s+\w+\s*,\s*(\w+)\s+in)\s*(?:\w+\.)?ADAPTERS\[['"]([\w-]+)['"]\]""", t):
                var, win = m.group(1) or m.group(2), t[m.end():m.end() + 15 * 120]
                for c in re.finditer(r"""(?<![\w.])\(?%s(?:\s+or\s+\{\}\))?(?:\[['"]([\w-]+)['"]\]|\.get\(['"]([\w-]+)['"]\))""" % re.escape(var), win):
                    add(m.group(3), c.group(1) or c.group(2), f, t, m.end() + c.start())
    return out

def _str_end(t, x, py):
    """Index of the closing quote of the string opening at t[x]: py / js backslash escapes; ps1 '..' literal, "..." with ` and ""
    escapes and $( ) code inside (nested strings), @' / @" here-strings to their '@ / "@ line."""
    q = t[x]
    if not py and t[x - 1:x] == '@' and t[x + 1:x + 2] in '\r\n':
        e = t.find('\n' + q + '@', x)
        return e + 1 if e >= 0 else len(t)
    x += 1
    while x < len(t):
        c = t[x]
        if (py and c == '\\') or (not py and q == '"' and c == '`'):
            x += 1
        elif c == q and not py and t[x + 1:x + 2] == q:
            x += 1
        elif c == q:
            return x
        elif not py and q == '"' and t[x:x + 2] == '$(':
            x, d = x + 2, 1
            while x < len(t) and d:
                d += {'(': 1, ')': -1}.get(t[x], 0)
                x = (_str_end(t, x, py) if t[x] in '\'"' else x) + 1
            x -= 1
        x += 1
    return x

def _braced(t, i, py=False):
    """t from its first { at or after i to the matching }; braces in strings and trailing comments skipped (a regex '@\\{' in a
    string broke the match, retro tidy-6)."""
    j, d, x = t.find('{', i), 0, t.find('{', i)
    while 0 <= x < len(t):
        c = t[x]
        if c in '\'"':
            x = _str_end(t, x, py)
        elif not py and t[x:x + 2] == '<#':   # a ps1 block comment
            e = t.find('#>', x + 2)
            x = e + 1 if e >= 0 else len(t)
        elif (c == '#' or (py and t[x:x + 2] == '//')) and t[x - 1:x] in ' \t\n':
            x = (t.find('\n', x) + 1 or len(t)) - 1
        else:
            d += {'{': 1, '}': -1}.get(c, 0)
            if not d:
                return t[j:x + 1]
        x += 1
    return t[j:] if j >= 0 else ''

PY_VAR = r'(?:dict\(\s*)?([A-Za-z_]\w*)\b(?!\s*\()'   # register(kind, name, VERBS) / dict(VERBS, caps=...): a named dict


def _py_var_code(t, name, before, depth=0):
    """The dict `name` holds before offset `before` (NAME = {...}; NAME = dict(OTHER, ...) follows OTHER), plus later NAME['key'] = sets."""
    defs = list(re.finditer(r'(?m)^[ \t]*' + name + r'\s*=\s*', t[:before]))
    if not defs or depth > 3:
        return ''
    d = defs[-1]
    c = None if t[d.end():d.end() + 1] == '{' else re.match(PY_VAR, t[d.end():])
    base = _py_var_code(t, c.group(1), d.start(), depth + 1) if c else _braced(t, d.end(), True)
    sets = re.findall(r"""\b%s\[['"]([\w.-]+)['"]\]""" % re.escape(name), t[d.end():before])
    return base[:-1] + ''.join(f", '{x}': None" for x in sets) + '}' if sets and base.endswith('}') else base

def _top_keys(b, py=False):
    """{key: its value is code} at brace depth 1 of an adapter's hashtable / dict (scriptblock bodies, nested tables, strings and
    comments skipped); `$var.<key> = ...` lines after it count too."""
    out, d, i, last = {}, 0, 0, ''
    while i < len(b):
        c = b[i]
        if d == 1 and last in ('{', ';', ',', '\n') and (m := AD_KEY.match(b, i)) and (not py or (m.group(1) and m.group(3) == ':')):   # py: 'key': only (lambda a, v: is no key)
            nx = b[m.end():m.end() + 40].lstrip()
            out[m.group(2)] = nx[:1] == '{' if m.group(3) == '=' else bool(re.match(r'lambda|[A-Za-z_]', nx))
            i, last = m.end(), '='
            continue
        if not py and b[i:i + 2] == '<#':   # a ps1 block comment
            e = b.find('#>', i + 2)
            i = e + 2 if e >= 0 else len(b)
            continue
        if c == '#' and (d == 1 or b[i - 1:i] in ' \t\n'):   # a trailing comment (an apostrophe in it is no string)
            i = b.find('\n', i) if '\n' in b[i:] else len(b)
            continue
        if c in '\'"':   # a string at any depth: a brace in it is no code (retro tidy-6: '@\{')
            i, last = _str_end(b, i, py) + 1, c
            continue
        d += (c == '{') - (c == '}')
        if c not in ' \t\r':
            last = c
        i += 1
    out.update({x: False for x in re.findall(r'\$\w+\.(\w+)\s*=', b)})
    return out

def adapter_code(k, kind):
    """{name: (code, file)} of every registration of `kind` in the kit's tracked kitlib/**/*.py (local overlays and
    comment lines excluded)."""
    out = {}
    for f, t in k.texts.items():
        if not (f.startswith('kitlib/') and not f.startswith('kitlib/tests/') and f.endswith(AD_EXT)) or '.local.' in f:
            continue
        t = re.sub(AD_COMMENT, '', t)
        for m in AD_REG.finditer(t):
            kn, n = (m.group(1), m.group(2)) if m.group(1) else (m.group(3) or m.group(4), m.group(5))
            if kn != kind:
                continue
            v = re.match(PY_VAR, t[m.end():])
            b = _py_var_code(t, v.group(1), m.start()) if v else _braced(t, m.end(), True)
            dc = re.match(r"""\{\s*\w+\s*:\s*(\w+)\s+for\s+\w+\s+in\s+(\w+)(?:\s+if\s+\w+\s+not\s+in\s+\(([^)]*)\))?\s*\}$""", b)
            if dc:   # {v: FN for v in NAMES [if v not in (...)]}: the keys of the NAMES literal
                lst = re.search(r'(?m)^%s\s*=\s*[(\[]([^)\]]*)' % dc.group(2), t)
                skip = set(re.findall(r"""['"]([\w.-]+)['"]""", dc.group(3) or ''))
                b = '{' + ', '.join(f"'{x}': {dc.group(1)}" for x in re.findall(r"""['"]([\w.-]+)['"]""", lst.group(1) if lst else '') if x not in skip) + '}'
            out[n] = (out.get(n, ('', f))[0] + b, f)
    return out

def adapter_kinds(k):
    """Every adapter kind the kit's code registers."""
    return {kn for f, t in k.texts.items() if f.startswith('kitlib/') and not f.startswith('kitlib/tests/') and f.endswith(AD_EXT) and '.local.' not in f
            for m in AD_REG.finditer(re.sub(AD_COMMENT, '', t)) for kn in [m.group(1) or m.group(3) or m.group(4)]}

def _gap_keys(gaps):
    """'a,b/v1,v2' keys -> {(name, verb): (key, why)}."""
    out = {}
    for key, why in (gaps or {}).items():
        ns, _, vs = key.partition('/')
        out.update({(n.strip(), v.strip()): (key, why) for n in ns.split(',') for v in vs.split(',')})
    return out

def adapter_matrix(k, fam, a, bad=None):
    """{name: {verb: native | config | fallback | gap | MISSING}} of one family ({} when its `parity` says why it is not walked);
    bad() gets each PARITY problem. Each verb, cap and fallback key of every adapter: native, else the family's fallback (same
    outcome), else a declared gap; capKeys: a cap read from its own keys (supportsMarks = $true, a sizes block)."""
    bad = bad or (lambda *x: None)
    if a.get('parity'):
        return {}
    verbs, caps, fb, ck = a.get('verbs', '').split(), a.get('caps', '').split(), a.get('fallback') or {}, a.get('capKeys') or {}
    gaps, used, code, out, delegates = _gap_keys(a.get('gaps')), set(), adapter_code(k, fam), {}, {}
    allv = list(dict.fromkeys(verbs + caps + [x for x in fb if not x.startswith('_')] + [v for _, v in gaps]))
    if not hasattr(k, 'ad_calls'):
        k.ad_calls = adapter_calls(k)
    known = set(allv) | {kebab(x) for x in allv}
    for v, at in (k.ad_calls.get(fam) or {}).items():   # a verb code calls that no list names: a cell on every adapter
        if v not in known:
            bad('PARITY', at.rsplit(':', 1)[0], f'{fam}: verb {v} is called ({at}) but in no family list: add it to adapters.{fam} verbs (required) or caps (optional) in {PARITY_JSON}')
            allv.append(v)
    names = a.get('names', '').split() + a.get('vendors', '').split()
    for n in sorted(set(code) - set(names)):   # registered in code, not declared: walked too, so its missing cells show
        bad('PARITY', code[n][1], f'{fam}/{n}: registered in code, but {PARITY_JSON} adapters.{fam} names / vendors do not list it: add it')
        names.append(n)
    for n in names:
        if n not in code:
            bad('PARITY', PARITY_JSON, f'{fam}/{n}: registered, but no Register-KitAdapter / ADAPTERS entry registers it')
            continue
        b, f = code[n]
        cm = re.search(r"""['"]caps['"]\s*:\s*""", b)
        lit = bool(cm) and b[cm.end():cm.end() + 1] == '{'   # 'caps': {...} literal; else a function (what the org's commands configure)
        ct = _braced(b, cm.end(), True) if lit else (re.match(r'[\w.]*', b[cm.end():]).group(0) or 'fn' if cm else '')
        cs = dict((x, y == 'True') for x, y in re.findall(r"""['"](\w+)['"]\s*:\s*(True|False)""", ct)) if lit else None
        body = b.replace(ct, '') if lit else b
        tops = _top_keys(body, True)
        star = '*' in tops
        dl = AD_DELEGATE.search(body) if star else None
        if dl and (dl.group(1) or dl.group(2)) == fam:
            delegates[n] = dl.group(3) or dl.group(4)
        has = lambda v: v in tops
        def state(v):
            if v in ck:   # bool keys: the last assignment wins (a Clone's override); others: present
                vals = [re.findall(rf"""['"]{re.escape(x)}['"]\s*:\s*(True|False)\b""", b) or ([None] if has(x) else []) for x in ck[v].split()]
                return 'native' if any(x and (x[-1] in (None, 'True')) for x in vals) else None
            if cs is not None and v in cs:
                return 'native' if cs[v] else None
            if ct and cs is None and v in caps:
                return 'config'   # a caps scriptblock: what the org's commands configure
            if has(v) or has(kebab(v)):
                return None if any(AD_STUB.match(body, m.end()) for x in (v, kebab(v))
                                   for m in re.finditer(r"""(['"]?)%s\1\s*[=:]\s*""" % re.escape(x), body)) else 'native'   # throws UNSUPPORTED only: no verb
            return ('config' if re.search(r'\brun_command\b|\b_cmd\b', body) else 'native') if star else None
        row = {}
        for v in allv:
            s = state(v)
            if s and (n, v) in gaps and n in delegates:   # a delegate's row is its target's: its own gap entry says why for it
                used.add(gaps[(n, v)][0])
            elif s and (n, v) in gaps:
                bad('PARITY', PARITY_JSON, f'{fam}/{n}/{v}: declared gap "{gaps[(n, v)][0]}", but the adapter has it now: drop it')
            if not s and (n, v) in gaps:
                s = 'gap'; used.add(gaps[(n, v)][0])
            elif not s:
                s = 'fallback' if v in fb else 'MISSING'
            if s == 'MISSING':
                bad('PARITY', f, f'{fam}/{n}/{v}: {"a required verb" if v in verbs else "an optional verb"} with no native code, '
                    f'fallback or declared gap: add the verb, or a fallback / gaps entry in {PARITY_JSON} adapters.{fam} (kit-admin.md "Parity")')
            row[v] = s
        known = set(allv) | {kebab(x) for x in allv} | {x for v in ck.values() for x in v.split()} | {'*', 'caps'}
        for x in sorted({x for x, code in tops.items() if code} - known):
            bad('PARITY', f, f'{fam}/{n}: verb {x} is in no family list: add it to adapters.{fam} verbs (every adapter) or fallback (optional) in {PARITY_JSON}, then check every sibling')
        out[n] = row
    for n, to in delegates.items():   # '*' -> another adapter: its row (jira-server = jira)
        if to in out:
            out[n] = dict(out[to])
    for v in [x for x in fb if not x.startswith('_')]:   # a declaration the code no longer needs is stale
        if out and not any(r.get(v) in ('fallback', 'gap') for r in out.values()):   # a gap's adapter runs the fallback too
            bad('PARITY', PARITY_JSON, f'{fam}: fallback "{v}" is used by no adapter (each is native or config now): drop it')
    for key in sorted({x[0] for x in gaps.values()} - used):
        if not any(gaps[g][0] == key and g[0] in out and out[g[0]].get(g[1]) != 'gap' for g in gaps):
            bad('PARITY', PARITY_JSON, f'{fam}: gaps "{key}" names no adapter or verb of the family: fix or drop it')
    for (n, v), (key, why) in _gap_keys(a.get('accepted')).items():   # a by-design fallback: its reason, and a cell still open
        if out.get(n, {}).get(v) not in ('fallback', 'gap'):
            bad('PARITY', PARITY_JSON, f'{fam}: accepted "{key}": {n}/{v} is {out.get(n, {}).get(v) or "no cell"}, no fallback: drop it')
        elif not why.strip():
            bad('PARITY', PARITY_JSON, f'{fam}: accepted "{key}" has no reason: say why the fallback is the design')
    return out

def adapter_lint(k, man, bad):
    """PARITY: every adapter family (kit-admin.md "Parity")."""
    fams = man.get('adapters') or {}
    for fam, a in fams.items():
        if isinstance(a, dict):
            adapter_matrix(k, fam, a, bad)
            for key, why in (a.get('gaps') or {}).items():   # a gap is open work unless the tool cannot have it (owner 2026-12-05)
                if not why.startswith('n/a: '):
                    bad('PARITY', PARITY_JSON, f'{fam}: gaps "{key}" is open: close it natively or with a fallback, else "n/a: <why>" where the tool cannot have it')
                elif not NA_GAP.match(why) and any(n.strip() != 'none' for n in key.partition('/')[0].split(',')):
                    bad('PARITY', PARITY_JSON, f'{fam}: gaps "{key}" is n/a without the tool\'s doc link: "n/a: https://<the tool\'s doc> <why>"')
    for kind in sorted(adapter_kinds(k) - set(fams)):
        bad('PARITY', PARITY_JSON, f'family {kind}: the code registers it, {PARITY_JSON} adapters has no entry: add it (or "parity": why it is not walked)')

NA_GAP = re.compile(r'^n/a: https?://\S+')   # a gap the tool itself cannot close (its doc says so): kept, never in parity next

def _org_adapters(cfg, spec):
    """Adapter names kit.local.json picks for a family's config spec ('tracker.type', 'localEnv db.engine', 'repos[].deploys[] (kind)'):
    every string under the spec's last word whose path holds its other words."""
    words, out = re.findall(r'\w+', spec), set()
    def walk(o, path):
        for key, v in (o.items() if isinstance(o, dict) else enumerate(o) if isinstance(o, list) else ()):
            if key == words[-1] and isinstance(v, str) and all(w in path for w in words[:-1]):
                out.add(v.lower())
            walk(v, path + [key])
    walk(cfg, [])
    return out

def parity_next(k, man, cfg):
    """[(rank key, fam, name, verb, state, line)] of the cells to close next (owner 2026-11-24): adapters the org's config picks first,
    then the verbs kit code uses most (no use: last), then the cheapest (most sibling adapters native: a pattern to copy). Skipped: native / config
    cells, `none` adapters (no tool to call), `n/a: <why>` gaps and `accepted` (by-design) fallbacks."""
    fams = {f: a for f, a in (man.get('adapters') or {}).items() if isinstance(a, dict)}
    org = {f: _org_adapters(cfg, a.get('config', '')) for f, a in fams.items()}
    if 'host' in org.get('ci', set()) or not org.get('ci'):   # ci.type host (the default) = the git host's vendor
        org['ci'] = (org.get('ci', set()) - {'host'}) | org.get('git-host', set())
    code = {f: re.sub(AD_COMMENT, '', t) for f, t in k.texts.items() if re.match(r'(skills|kitlib(?!/tests/)|workflows)/', f) and f.endswith(AD_EXT + ('.js',)) and '.local.' not in f and '/kitbag' not in f}
    out = []
    for fam, a in fams.items():
        rows, gaps, ok = adapter_matrix(k, fam, a), _gap_keys(a.get('gaps')), _gap_keys(a.get('accepted'))
        near = [t for t in code.values() if re.search(r"""['"]%s['"]""" % re.escape(fam), t)]
        for n, row in rows.items():
            for v, s in row.items():
                why = gaps.get((n, v), ('', a.get('fallback', {}).get(v, '')))[1]
                if s not in ('fallback', 'gap') or n == 'none' or (s == 'gap' and why.startswith('n/a: ')) or (n, v) in ok:
                    continue
                if '.' in v:   # a dotted git-host verb is its own name: 'mr.parseRef'
                    uses = sum(len(re.findall(r"""['"]%s['"]""" % re.escape(v), t)) for t in code.values())
                else:   # a quoted verb or -Cap / -Verb argument in code that names the family; a compared value ($d.kind -eq 'create') is no call
                    forms = '|'.join(map(re.escape, {v, kebab(v)}))
                    uses = sum(len(re.findall(r"""['"](?:%s)['"]|-(?:Cap|Verb)\s+(?:%s)\b""" % (forms, forms), t))
                               - len(re.findall(r"""(?:-c?(?:eq|ne|in|notin)|[=!]=)\s*['"](?:%s)['"]""" % forms, t)) for t in near)
                sib = sorted(x for x, r in rows.items() if r.get(v) == 'native' and x != 'none')
                mine = n in org.get(fam, ())
                out.append(((not uses, not mine, -uses, -len(sib), fam, n, v), fam, n, v, s,   # a verb no code calls: last
                            f'{fam}/{n}/{v}: {s} -> native{" · org uses it" if mine else ""} · {uses} code use(s) · native in '
                            f'{len(sib)}/{len(rows)}{" (" + " ".join(sib[:4]) + ")" if sib else ""} · now: {why or "-"}'))
    return sorted(out)

def cmd_parity(a):
    """parity [--json] | parity next [--n 3]: the family x adapter x verb matrix (kitlib/crafty/parity.json);
    next: the cells to close first (kit-admin.md "Parity")."""
    k = load(KIT_DIR)
    probs, man = [], manifest(KIT_DIR)
    if 'next' in a:
        flags, _ = parse_opts(a, ('--n',))
        cells = parity_next(k, man, local_config(KIT_DIR, 'kit.local.json'))
        for c in cells[:int(flags.get('--n') or 3) or None]:   # --n 0: every open cell (learny prep)
            print(c[5])
        print(f'parity next: {len(cells)} open cell(s) (fallback or gap; n/a gaps, accepted fallbacks and none adapters excluded)')
        return 0
    fams = {f: adapter_matrix(k, f, a) for f, a in (man.get('adapters') or {}).items() if isinstance(a, dict)}
    adapter_lint(k, man, lambda *x: probs.append(x))
    if '--json' in a:
        print(json.dumps({'adapters': fams,
                          'problems': [f'{c} {w}: {m}' for c, w, m in probs]}, indent=1))
        return 1 if probs else 0
    for fam, rows in fams.items():
        print(f'{fam}: {len(rows)} adapter(s)')
        for n, row in rows.items():
            odd = [f'{v}={s}' for v, s in row.items() if s != 'native']
            print(f'  {n:<14} {"all native" if not odd else " ".join(odd)}')
    print(f'parity: {len(probs)} problem(s)' + ''.join(f'\n  {c} {w}: {m}' for c, w, m in probs))
    return 1 if probs else 0


def registry_lint(k, bad):
    """MANIFEST / SCHEMA / OLD-NAME / AGENT-TYPE / TODO-STUB / NON-CREW / DECISION-WORDING / PRACTICE-LINE checks (part of lint)."""
    man = manifest(k.dir)
    if not man:
        bad('MANIFEST', PATHS_JSON, 'no _manifest section (the registry of agents, skills, workflows, Router and Events rows, caps)')
        return
    adapter_lint(k, man, bad)
    runon_lint(k, man, bad)
    ag, sk, wf = man.get('agents') or {}, man.get('skills') or [], man.get('workflows') or {}
    local = lambda p: '.local.' in p or any(p == x or p.startswith(x + '/') for x in k.local_only)   # the org overlay registers nothing
    pub = lambda d: {n for n, p in d.items() if not local(p)}
    for what, have, want in (('agent', pub(k.agents), set(ag)), ('skill', {s for s in k.skills if not local(f'skills/{s}/SKILL.md')}, set(sk)), ('workflow', pub(k.workflows), set(wf))):
        for x in sorted(have - want):
            bad('MANIFEST', PATHS_JSON, f'{what} {x} exists but is not registered in _manifest')
        for x in sorted(want - have):
            bad('MANIFEST', PATHS_JSON, f'{what} {x} is registered but has no file')
    rows = [c[0].strip('*') for c in table_rows(k.router or '')]
    if rows != list(man.get('router') or []):
        bad('MANIFEST', 'ROUTER.md', f'Router rows {rows} differ from _manifest.router {man.get("router")}')
    ev = re.findall(r'^\|\s*(E\d+)\s*\|', section(k.texts.get('skills/bossy/SKILL.md', ''), 'Events') or '', re.M)
    if ev != list(man.get('events') or []):
        bad('MANIFEST', 'skills/bossy/SKILL.md', f'Events rows {ev} differ from _manifest.events {man.get("events")}')
    rowtext = {c[0].strip('*'): c for c in table_rows(k.router or '')}
    for w, meta in wf.items():
        r = rowtext.get(meta.get('router', ''))
        if not r or f'/{w}' not in r[2]:
            bad('MANIFEST', f'workflows/{w}.js', f'_manifest.workflows.{w}.router {meta.get("router")} is no Router row targeting /{w}')
    for a, p in k.agents.items():
        text = k.texts.get(p, '')
        fm = frontmatter(text)
        for e in schema_errors(fm, SCHEMAS['agent'], 'front matter'):
            bad('SCHEMA', p, e)
        ch = character_of(text)
        for e in schema_errors(ch, SCHEMAS['character'], 'Character'):
            bad('SCHEMA', p, e + ' (shape: **Character:** traits: .. · bias: .. · catchphrase: ".." · never: ..)')
        m = ag.get(a)
        if m is None:
            continue
        for e in schema_errors(m, SCHEMAS['manifest-agent'], f'_manifest.agents.{a}') + schema_errors(m.get('character') or {}, SCHEMAS['character'], f'_manifest.agents.{a}.character'):
            bad('SCHEMA', PATHS_JSON, e)
        if ch and m.get('character') and ch != m['character']:
            bad('MANIFEST', p, 'the Character block differs from _manifest (kitbag.py tools --write writes it from the manifest)')
        want = {role_tools(a, k.dir), role_tools(a, k.dir, tools_live(k.dir))}
        if fm.get('tools') not in want:
            bad('MANIFEST', p, f'tools "{fm.get("tools")}" differ from _manifest.agents.{a}.tools expanded "{role_tools(a, k.dir)}" '
                '(a crew role carries an allowlist; kitbag.py tools --write writes it)')
        allow = set((role_tools(a, k.dir, True) or '').split(', '))
        for n, line in enumerate(text.splitlines(), 1):
            for t in tools_named(line):
                if t not in allow and not any(t.startswith(g + '__') for g in allow):
                    bad('TOOLS-SCOPE', f'{p}:{n}', f'its steps use {t}, its tools ({m.get("tools")}) omit it: add it to _manifest.agents.{a}.tools or reword the step')
        if m.get('skill') and f'skills/{m["skill"]}/SKILL.md' not in text:
            bad('MANIFEST', p, f'_manifest says it loads {m["skill"]}, its body never names skills/{m["skill"]}/SKILL.md')
    for s in k.skills:
        p = f'skills/{s}/SKILL.md'
        for e in schema_errors(frontmatter(k.texts.get(p, '')), SCHEMAS['skill'], 'front matter'):
            bad('SCHEMA', p, e)
    crew = set(ag)
    for w, p in k.workflows.items():
        src = k.texts.get(p, '')
        for m in re.finditer(r'\bawait\s+agent\(|=>\s*agent\(', src):
            end = src.find('})', src.find('label', m.start()))
            reg = src[m.start():end if end > 0 else m.start() + 4000]
            at = re.search(r"agentType:\s*'([\w-]+)'", reg)
            if not at or at.group(1) not in crew:
                ln = src.count('\n', 0, m.start()) + 1
                bad('AGENT-TYPE', f'{p}:{ln}', f'agent() without a crew agentType ({at.group(1) if at else "none: a general-purpose agent"}); use one of {sorted(crew)}')
    olds = man.get('renamed') or {}
    live = {osp.basename(x) for x in k.files}   # a live joined name (guard-<old>.py) is no old one
    # the literal each regex needs: a substring test skips the scan (22 s of a 54 s lint without it)
    pats = [(o, old_name_rx(o), o) for o in olds]
    for f in k.files:
        if '.local.' in f or f == 'kitlib/bossy/py-port-map.json' or any(f == x or f.startswith(x + '/') for x in k.local_only):
            continue   # the port map names every old source on purpose
        t = k.texts.get(f) or ''
        if f == PATHS_JSON:
            t = re.sub(r'"(renamed|moved)":\s*\{[^}]*\}', '', t)   # the migration notes themselves
        for o, rx, lit in pats:
            m = lit in t and next((x for x in rx.finditer(t) if x.group(0) not in live), None)
            if m:
                bad('OLD-NAME', f'{f}:{t.count(chr(10), 0, m.start()) + 1}', f'old name "{o}" (now "{olds[o]}"): no aliases, update the reference')
        if TODO in t and f not in ('kitlib/bossy/kitbag.py', 'kitlib/bossy/kitbag_scaffold.py'):   # the templates live here
            bad('TODO-STUB', f'{f}:{t.count(chr(10), 0, t.index(TODO)) + 1}', f'{TODO} stub left: fill it in')
        ln = lambda m: f'{f}:{t.count(chr(10), 0, m.start()) + 1}'
        for m in re.finditer(r'business[- ]logic change', t, re.I):   # the rule is what a user sees, not where the code sits
            if 'decide ask' in t[m.start():m.start() + 300] and 'user-visible' not in t[max(0, m.start() - 150):m.start() + 300]:
                bad('DECISION-WORDING', ln(m), 'a decision pause is a user-visible behaviour change (crew skill), not a "business-logic change"')
        m = re.search(r'(?<!no )\b(?:Explore|Plan|general-purpose) agents?\b', t) if f.startswith(('agents/', 'workflows/')) or f.endswith('SKILL.md') else None
        if m:
            bad('NON-CREW', ln(m), f'"{m.group(0)}": only crew agents ({", ".join(sorted(crew))}) are spawned')
    why = practice_line_gap(k.texts.get('skills/crew/SKILL.md'), k.texts.get('kitlib/bossy/lib/learn.py', ''))
    if why:
        bad('PRACTICE-LINE', 'skills/crew/SKILL.md', why)


def practice_line_gap(agents_md, learn_py):
    """lint PRACTICE-LINE (owner 2026-12-10, plan C4): the one crew line that has agents note a person's habit only they saw -> '' or why not."""
    if agents_md is None:
        return ''   # a kit without AGENTS.md (CLAUDE.md only) has no crew rules to hold it
    kinds = re.search(r"^\s*KINDS\s*=\s*(['\"])(.*?)\1", learn_py or '', re.M)
    if not kinds or 'observed' not in re.split(r'\s*\|\s*', kinds.group(2)):
        return 'bossy.py learn has no -Kind observed (lib/learn.py KINDS): practice.mine reads it as an agent\'s practice note'
    if not re.search(r'-Kind\s+observed\b', agents_md):
        return ('no crew line names `-Kind observed`: agents log a person\'s habit only they saw with it; '
                'keep one in the crew skill')
    return ''

# param/param_obs calls: keys must be registered without conflicting call-site defaults; code literals (PS AST, py ast,
# js regex, TODO-PARAM) ratchet down from _literals
PARAMS_JSON = 'kitlib/bossy/params.registry.json'
PARAM_HOWS = {'quantile', 'peak', 'ewma', 'aimd', 'config'}
PARAM_WINDOWS = {'structural': 60, 'timing': 14, 'counter': 7}   # observation window, days (_kit.params.spec: the same)
PARAM_TIERS = set(PARAM_WINDOWS) | {'behaviour'}   # behaviour: owner-set, never learned
PARAM_SRCS = {'elapsed', 'gap', 'age', 'peak', 'count', 'share', 'spend'}
# config fixed=<why> (owner 2026-12-03 "learn from data"): why a tunable stays owner-set; the settings "How it's learned" line
PARAM_FIXED = {'safety': 'an owner safety limit: no measurement may loosen it',
               'external': 'matches an outside limit (a tool or cache timeout), not a kit measurement',
               'target': 'an owner target: measured values would only mirror today\'s pace (a self-paced poll, a flag level, unfinished work)',
               'onesided': 'its only signal sees one side of the value (an idle limit ends the gap it measures; a window, cache or retry hides what lies past it)'}
PARAM_SITE = re.compile(r"(Get-KitParam|&\s*\$gp|kitParam\(|kit_param\(|param_obs\(|Add-KitParamObs|Add-KitParamElapsed|(?<!\w)(?:param|fparam|_p|num|pnum)\()\s*'([\w.]+)'(?:,?\s+(-?\d+(?:\.\d+)?)\b(?![.\w]))?")

def param_spec(s):
    """A registry entry as a dict: the shorthand '<how> k=v ...' or an object (kind config / learn)."""
    if isinstance(s, dict):
        return dict(s, how='config' if s.get('kind') not in (None, 'learn') else s.get('how', 'quantile'))
    w = str(s).split()
    return dict([('how', w[0] if w else '')] + [tuple((x.split('=', 1) + [''])[:2]) for x in w[1:]])

def param_hot():
    """_kit.params.hot's small copy of the param state when built from the state as it is now (src = write time in .NET ticks | size), else None."""
    try:
        s = os.stat(kit_path('param-state'))
        h = load_json(osp.join(kit_path('cache'), 'params-hot.json'))[0] or {}
        return h if h.get('src') == f'{s.st_mtime_ns // 100 + 621355968000000000}|{s.st_size}' else None
    except (OSError, ValueError, KeyError):
        return None


def kit_param(key):
    """A param as _kit.params.param (no context): KIT_PARAM_<KEY>, a settings-layer pin, a param pin, learned (params.learning on), else the registry default."""
    cfg = local_config(KIT_DIR, 'kit.local.json')
    pin = os.environ.get('KIT_PARAM_' + re.sub(r'\W', '_', key).upper()) or next((v for v in config_values(cfg, key) if isinstance(v, (int, float, str)) and v != ''), None)
    if pin is None:
        st = param_hot() or load_json(kit_path('param-state'))[0] or {}
        pin = ((st.get('pins') or {}).get(key + '|') or {}).get('value')
        if pin is None and next(iter(config_values(cfg, 'params.learning')), 'on') != 'off':
            pin = (((st.get('byKey') or {}).get(key) or {}).get('_') or {}).get('value')
    return float(pin if pin is not None else param_spec(((load_json(osp.join(KIT_DIR, PARAMS_JSON))[0] or {}).get('params') or {}).get(key, ''))['default'])

PARAM_UNITS = {'ms': 1000, 's': 1, 'min': 1 / 60, 'h': 1 / 3600}   # per second


def param_obs(key, value, ctx='', result='ok', unit=''):
    """_kit.params.add_obs for python sites: one params obs line (learned keys only; params.learning off: none); unit='s': value in
    seconds, stored in the key's unit; never raises."""
    try:
        sp = param_spec(((load_json(osp.join(KIT_DIR, PARAMS_JSON))[0] or {}).get('params') or {}).get(key, 'config'))
        if unit:
            value = float(value) * PARAM_UNITS[sp.get('unit', 's')]
        if sp['how'] != 'config' and next(iter(config_values(local_config(KIT_DIR, 'kit.local.json'), 'params.learning')), 'on') != 'off':
            kitlog('params', 'obs', {'key': key, 'ctx': ctx, 'v': round(float(value), 3), 'r': result, 'd': float(sp.get('default') or 0), 'w': 1})
    except Exception:
        pass


def _dot(o, path):
    for p in path.split('.'):
        if not isinstance(o, dict) or p not in o:
            return None
        o = o[p]
    return None if o == '' else o


from _kit.steps import resolve as step_resolve   # noqa: E402  (the one step resolver: _kit/steps.py)


STEPS_JSON = 'kitlib/bossy/steps.registry.json'
PERSONAL_JSON = 'kit.personal.local.json'   # the owner's own layer (skills/crafty/, git-ignored): above org, below machine (kit.local.json)


def steps_registry():
    """steps.registry.json steps (_kit.steps.registry)."""
    from _kit import steps as kit_steps
    return kit_steps.registry(KIT_DIR)


def step(key, conf=None, kind=None, repos=(), run=None):
    """A step key's value (_kit.steps.step); conf: that dict as the machine layer under the kit's org and user layers."""
    from _kit import steps as kit_steps
    if conf is None:
        return kit_steps.step(key, kind or '', repos, run, kit=KIT_DIR)
    ly = dict(config_layers(KIT_DIR))
    return step_resolve(key, steps_registry(), conf, {'kind': kind, 'repos': list(repos or []), 'run': run, 'org': ly['org'], 'user': ly['user']})['value']


STEP_SITE = re.compile(r"(?:Get-KitStep|\bstep|\bstepOf)\(?\s*'((?:steps|ask|policy|tracker|tags|flags|formats|docs|testing|tasks)\.[\w.-]+)'")


def steps_lint(k, bad):
    """STEP-REG (entry shape), STEP-UNREG (a key read in code but not registered), STEP-UNREAD (no file in its reads names the key
    or its alias), STEP-ALIAS (kit.local.json sets a key and its alias to different values), STEP-LEAF (leaves_lint)."""
    reg, err = load_json(osp.join(k.dir, STEPS_JSON))
    if err:
        bad('STEP-REG', STEPS_JSON, err)
        return
    steps = reg.get('steps') or {}
    for key, e in steps.items():
        num = e.get('type') == 'number'
        if e.get('class') not in ('a', 'b', 'c') or not (e.get('modes') or e.get('type') in ('number', 'boolean', 'list', 'map', 'string')) or not e.get('reads') or not e.get('group'):
            bad('STEP-REG', STEPS_JSON, f'{key}: needs class a|b|c, modes or type number|boolean|list|map|string, reads, group')
        elif step_resolve(key, steps, {})['value'] != e.get('default') or (num and isinstance(e.get('default'), bool)):
            bad('STEP-REG', STEPS_JSON, f'{key}: default {e.get("default")!r} is not one of its modes / in its range')
        elif e.get('class') == 'b' and 'off' in (e.get('modes') or []) and not (e.get('off') or {}).get('say'):
            bad('STEP-REG', STEPS_JSON, f'{key}: class b with an off mode needs off.say (the replacement)')
        for f in e.get('reads') or []:
            if f not in k.texts:
                bad('STEP-UNREAD', STEPS_JSON, f'{key}: reads names {f}, not a tracked file')
        fam = re.compile(re.escape(key.rsplit('.', 1)[0]) + r'\.[{$]')   # a family read by a built key: steps.policy.{gate}
        gen = re.sub(r'^(\w+)\.[\w-]+\.(\w+)$', r'\1.<kind>.\2', key)   # docs.<kind>.code: one generic read per kind
        if not any(key in (k.texts.get(f) or '') or fam.search(k.texts.get(f) or '') or (gen != key and gen in (k.texts.get(f) or '')) or (e.get('alias') and e['alias'] in (k.texts.get(f) or '')) for f in e.get('reads') or []):
            bad('STEP-UNREAD', STEPS_JSON, f'{key}: no file in its reads names it: wire it or drop the entry')
    for f in k.files:
        t = (k.texts.get(f) or '') if f.endswith(('.py', '.js')) and not f.startswith('kitlib/tests/') else ''
        for m in STEP_SITE.finditer(t):
            if m.group(1) not in steps:
                bad('STEP-UNREG', f'{f}:{t.count(chr(10), 0, m.start()) + 1}', f'{m.group(1)} is read here but not in {STEPS_JSON}: register it')
    ex = load_json(osp.join(k.dir, 'kitlib/crafty/kit.example.json'))[0] or {}
    for key, e in steps.items():
        if (xv := _dot(ex, key)) is not None and xv != e.get('default'):
            bad('STEP-REG', 'kitlib/crafty/kit.example.json', f'{key} = {xv!r}, the registry default is {e.get("default")!r}: make them equal')
    from _kit.steps import _alias   # the resolver's own mapping: an old value it maps to nothing is no conflict
    for ln, conf in config_layers(k.dir):   # per layer: a later layer's key overrides an earlier one's alias, as resolve does
        for key, e in steps.items():
            a, b = (_dot(conf, e['alias']) if e.get('alias') else None), _dot(conf, key)
            if a is not None and b is not None and (mv := _alias(e, a)) is not None and mv != b:
                bad('STEP-ALIAS', osp.join(org_dir(k.dir), 'kit.org.json') if ln == 'org' else local_config_path(k.dir, PERSONAL_JSON) if ln == 'user' else 'kit.local.json', f'{key} = {b!r} but its alias {e["alias"]} = {a!r}: drop the alias')
    leaves_lint(k, reg, steps, bad)


LEAF_CALL = r"(?:\bstep|\bstep_on|\bstep_gate|\bstepOn|\bstepOf|\bget_step)\(\s*f?['\"`]{}"   # a gate site asks the one resolver
LEAF_RAW = re.compile(r"(?:\bsetting|\bcfg_at|\bcfg|\b_dot|CFG\.get)\(\s*(?:[\w.()]+,\s*)?['\"]((?:steps|ask|testing|docs|deploy)\.[\w.-]+)['\"]")
LEAF_ARG = re.compile(r'\b[AR]\.(verify|learn|envFixCycles)\b(?!\s*[:,])')   # a launch arg standing in for a leaf key


def leaves_lint(k, reg, steps, bad):
    """STEP-LEAF (owner 2026-12-16: every step one leaf, one key): a steps.* key whose code reads (its reads) never ask the resolver
    (step / step_on / step_gate / stepOn with the key or its built family), a param of no leaf, two keys on one old name (no aliasMap),
    a raw read of a registered key (setting / cfg_at / cfg / _dot / CFG.get), a launch arg read where its key belongs; _fixed rows need a why;
    each checkpoint.py dev-flow stage needs a leaf whose "stage" names it, or a _fixed dev.<stage> row."""
    fixed = reg.get('_fixed') or {}
    for leaf, why in fixed.items():
        if not leaf.startswith('_') and not str(why or '').strip():
            bad('STEP-LEAF', STEPS_JSON, f'_fixed {leaf}: say why it is never switched')
    cp = next((n.value for n in ast.parse(k.texts.get('kitlib/crafty/lib/checkpoint.py') or '').body if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'STEPS'), None)
    for st in (ast.literal_eval(cp)[:-1] if cp else []):   # each dev-flow stage (checkpoint.py STEPS, without done): a leaf of its own or a _fixed why
        own = [x for x, e in steps.items() if e.get('stage') == st and e.get('class') != 'c' and len(e.get('modes') or []) > 1]
        if not own and f'dev.{st}' not in fixed:
            bad('STEP-LEAF', STEPS_JSON, f'dev-flow stage {st}: no leaf switches it off on its own: "stage": "{st}" on its key, or _fixed dev.{st} with why')
    olds = [e['alias'] for e in steps.values() if e.get('alias') and not e.get('aliasMap') and not e.get('param')]
    for key, e in steps.items():
        if not key.startswith('steps.'):
            continue
        if e.get('param') and e['param'] not in steps:
            bad('STEP-LEAF', STEPS_JSON, f'{key}: param of {e["param"]}, not a registered leaf')
        if e.get('alias') in olds and olds.count(e['alias']) > 1:
            bad('STEP-LEAF', STEPS_JSON, f'{key}: {e["alias"]} switches two leaves: one key per leaf (a sub-value: param)')
        fam = re.escape(key.rsplit('.', 1)[0])
        pat = re.compile(LEAF_CALL.format(f"{re.escape(key)}['\"`]") + f"|f['\"]{fam}\\.\\{{|\\boff_under\\(\\s*['\"]{fam}\\.['\"]")   # a built family key: f'steps.dev.gate.{{gate}}'; off_under('steps.docs.')
        for f in [f for f in e.get('reads') or [] if f.endswith(('.py', '.js'))]:
            if f in k.texts and not pat.search(k.texts[f]):
                bad('STEP-LEAF', f, f'reads {key} without step / step_on / step_gate / stepOn: gate it through the resolver (_kit/steps.py)')
    for f in k.files:
        t = (k.texts.get(f) or '') if f.endswith(('.py', '.js')) and not f.startswith('kitlib/tests/') and f != 'workflows/buildy.js' else ''
        for m in LEAF_RAW.finditer(t):
            if m.group(1) in steps:
                bad('STEP-LEAF', f'{f}:{t.count(chr(10), 0, m.start()) + 1}', f'raw read of {m.group(1)}: org locks, old names and run pins are lost -> _kit.steps step / step_on / step_gate')
        for m in LEAF_ARG.finditer(t if f.startswith('workflows/') else ''):
            bad('STEP-LEAF', f'{f}:{t.count(chr(10), 0, m.start()) + 1}', f'args.{m.group(1)} read as a switch: launch pins it into CONFIG steps (usage.workflow_steps); read stepOn(<key>)')


def params_lint(k, bad):
    """PARAM-REG (registry shape), PARAM-NORULE (a numeric param without a learn rule, tier or src; behaviour ones excepted),
    PARAM-UNREG (a key read or observed in code but not registered), PARAM-DEFAULT (a site literal other than the registry default)."""
    reg, err = load_json(osp.join(k.dir, PARAMS_JSON))
    if err:
        bad('PARAM-REG', PARAMS_JSON, err)
        return
    params = reg.get('params') or {}
    for key, s in params.items():
        sp = param_spec(s)
        if sp['how'] not in PARAM_HOWS:
            bad('PARAM-REG', PARAMS_JSON, f'{key}: how "{sp["how"]}" (one of {", ".join(sorted(PARAM_HOWS))})')
        elif sp['how'] == 'config' and not re.match(r'-?\d+(\.\d+)?$', str(sp.get('default', ''))):
            bad('PARAM-REG', PARAMS_JSON, f'{key}: a config key needs a number default=')
        elif sp.get('tier') not in PARAM_TIERS or (sp['how'] == 'config') != (sp['tier'] == 'behaviour'):
            bad('PARAM-NORULE', PARAMS_JSON, f'{key}: a numeric param learns (quantile|peak|ewma|aimd tier=structural|timing|counter src=...); '
                                             f'only an owner-set behaviour one stays "config tier=behaviour" (rule-data-driven)')
        elif sp['how'] == 'config' and key.split('.')[0] in ('guard', 'data', 'budget') and not sp.get('fixed'):
            bad('PARAM-REG', PARAMS_JSON, f'{key}: a fixed guard / data / budget key names why: fixed={"|".join(sorted(PARAM_FIXED))} (owner 2026-12-03)')
        elif sp.get('fixed') and (sp['how'] != 'config' or sp['fixed'] not in PARAM_FIXED):
            bad('PARAM-REG', PARAMS_JSON, f'{key}: fixed= is a config key\'s reason, one of {", ".join(sorted(PARAM_FIXED))}')
        elif sp['how'] != 'config' and sp.get('src') not in PARAM_SRCS:
            bad('PARAM-NORULE', PARAMS_JSON, f'{key}: src= one of {", ".join(sorted(PARAM_SRCS))} (what its observations measure)')
        elif sp.get('cap') and sp.get('default') and float(sp['cap']) < float(sp['default']):
            bad('PARAM-REG', PARAMS_JSON, f'{key}: cap={sp["cap"]} under its default={sp["default"]}')
    k.restates = []   # PARAM-DEFAULT WARN: a literal equal to the registry default (cmd_lint lists it)
    for f in k.files:
        t = (k.texts.get(f) or '') if f.endswith(('.py', '.js')) and not f.startswith('kitlib/tests/') else ''
        for m in PARAM_SITE.finditer(t):
            key, lit, where = m.group(2), m.group(3), f'{f}:{t.count(chr(10), 0, m.start()) + 1}'
            if key in (reg.get('_renamed') or {}):
                bad('PARAM-UNREG', where, f'{key} was merged into {reg["_renamed"][key]}: read that')
            elif key not in params:
                bad('PARAM-UNREG', where, f'{key} is read here but not in {PARAMS_JSON}: register it (how, default, unit)')
            elif lit is not None and not m.group(1).startswith(('Add-KitParam', 'param_obs')) and (d := param_spec(params[key]).get('default')) is not None:
                if float(lit) != float(d):
                    bad('PARAM-DEFAULT', where, f'{key}: {lit} here, default={d} in the registry: drop the literal')
                else:
                    k.restates.append(('PARAM-DEFAULT', where, f'{key}: {lit} restates the registry default'))


def literal_sites(k):
    """Return dict {file: sorted line numbers} of tunable numeric literals missing param registration; a `param-ok: <why>` line (not a tunable) passes."""
    files = [f for f in k.files if f.endswith(('.py', '.js')) and not f.startswith(('kitlib/tests/', '.githooks/')) and not is_bundle(f, k.files)]   # a bundle's literals: its sources'
    hits = defaultdict(set)
    for f in files:
        t = k.texts.get(f) or ''
        ok = {i for i, l in enumerate(t.split('\n'), 1) if re.search(r'param-ok:\s*\S', l)}
        for i, l in enumerate(t.split('\n'), 1):
            if 'TODO-PARAM' in l and re.search(r'\d', l):   # marked literal (no number: a mere mention)
                hits[f].add(i)
        if f.endswith('.py'):
            try:
                tree = ast.parse(t)
            except SyntaxError:
                continue
            num = lambda n: isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool) and abs(n.value) > 1
            for n in ast.walk(tree):
                if isinstance(n, ast.Call):
                    fn = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, 'id', '')
                    if (any(num(kw.value) and re.match(r'(timeout|stale|seconds|minutes|hours|days)$', kw.arg or '') for kw in n.keywords) or (fn in ('sleep', 'timedelta') and any(map(num, n.args)))) \
                            and not ok & set(range(n.lineno, (n.end_lineno or n.lineno) + 1)):   # a marker anywhere in the call passes
                        hits[f].add(n.lineno)
        elif f.endswith('.js'):
            code = js_names(t)   # line breaks kept: right line numbers
            for m in re.finditer(r'\b(?:timeout|\w+(?:Ms|Sec|Seconds|Minutes))\s*[:=]\s*\d{2,}|setTimeout\([^;]*?,\s*\d{2,}\s*\)', code):
                hits[f].add(code.count('\n', 0, m.start()) + 1)
        hits[f] -= ok
    return {f: sorted(v) for f, v in hits.items() if v}

OBS_SITE = re.compile(r'''(?:Add-KitParam(?:Obs|Elapsed)\s+|param_obs\(f?|\bparamObs\(|\bparam=|(?:\b|_)add_(?:obs|elapsed)\(f?|\b_obs\(f?|['"]-NeedKey['"],\s*)["']([\w.]+?)(\$|\{|["'])''')   # paramObs: a node hook's (guard_client.py); add_obs / add_elapsed: _kit.params; -NeedKey: the gate observes it


def obs_var_sites(texts):
    """(keys, families) an observation call gets through a variable: a helper's own key argument (_git_timed, take_lock: its
    callers' literals) or a local name (the string literals assigned or looped into it in that function)."""
    name = lambda n: n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, 'id', '')
    trees, wrap, keys, fams = {}, {}, set(), set()

    def tree(f):
        if f not in trees:
            try:
                trees[f] = ast.parse(texts[f])
            except (SyntaxError, ValueError):
                trees[f] = ast.Module(body=[], type_ignores=[])
        return trees[f]

    def lit(a):
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            keys.add(a.value)
        elif isinstance(a, ast.JoinedStr) and a.values and isinstance(a.values[0], ast.Constant):
            fams.add(str(a.values[0].value))

    def bound(fn, v):   # values a name gets: v = x, (.., v, ..) = (.., x, ..), for v in (x, y)
        for n in ast.walk(fn):
            pairs = [(t, n.value) for t in n.targets] if isinstance(n, ast.Assign) else [(n.target, n.iter)] if isinstance(n, ast.For) else []
            for t, val in pairs:
                if isinstance(t, ast.Name) and t.id == v:
                    yield from (val.elts if isinstance(n, ast.For) and isinstance(val, (ast.Tuple, ast.List)) else [val])
                elif isinstance(t, ast.Tuple) and isinstance(val, ast.Tuple) and len(t.elts) == len(val.elts):
                    yield from (x for y, x in zip(t.elts, val.elts) if isinstance(y, ast.Name) and y.id == v)
    for f in [f for f, t in texts.items() if re.search(r'(obs|elapsed)\(\w+\s*,', t)]:   # only a variable key needs this
        for fn in (n for n in ast.walk(tree(f)) if isinstance(n, ast.FunctionDef)):
            args = [a.arg for a in fn.args.args if a.arg not in ('self', 'cls')]
            for c in (n for n in ast.walk(fn) if isinstance(n, ast.Call) and name(n) in ('add_obs', '_add_obs', 'add_elapsed', 'param_obs', '_obs', 'obs')):
                if c.args and isinstance(c.args[0], ast.Name):
                    if c.args[0].id in args:
                        wrap[fn.name] = args.index(c.args[0].id)
                    for val in bound(fn, c.args[0].id):
                        lit(val)
    defs = Counter(n.name for f in texts if re.search(r'\bdef (' + '|'.join(map(re.escape, wrap)) + r')\(', texts[f]) for n in ast.walk(tree(f))
                               if isinstance(n, ast.FunctionDef)) if wrap else {}
    wrap = {w: i for w, i in wrap.items() if defs.get(w) == 1}   # a name defined twice credits no caller
    used = re.compile(r'\b(' + '|'.join(map(re.escape, wrap)) + r')\(') if wrap else None
    for f in [f for f, t in texts.items() if used and used.search(t)]:
        for c in (n for n in ast.walk(tree(f)) if isinstance(n, ast.Call) and name(n) in wrap and len(n.args) > wrap[name(n)]):
            lit(c.args[wrap[name(c)]])
    return keys, fams


def param_unmeasured(k=None, texts=None):
    """Return learned registry keys with no observed param_obs telemetry call site (collecting state)."""
    keys, fams = set(), set()
    py = {f: t or '' for f, t in (texts if texts is not None else k.texts).items() if f.endswith('.py') and not f.startswith('kitlib/tests/')}
    for t in py.values():
        for m in OBS_SITE.finditer(t):
            (fams if m.group(2) in '${' else keys).add(m.group(1))
    wk, wf = obs_var_sites(py)
    keys, fams = keys | wk, fams | wf
    params = (load_json(osp.join(k.dir if k else KIT_DIR, PARAMS_JSON))[0] or {}).get('params') or {}
    return sorted(x for x, s in params.items() if param_spec(s)['how'] != 'config' and x not in keys and not any(x.startswith(p) for p in fams))


def nosrc_warns(k):
    """WARN PARAM-NOSRC: one line naming the learned params no code observes yet (learning: collecting)."""
    todo = param_unmeasured(k)
    return [('PARAM-NOSRC', PARAMS_JSON, f'{len(todo)} learned param(s) with no params.add_obs site (learning: collecting): {", ".join(todo[:6])}'
             f'{" ..." if len(todo) > 6 else ""} -> log its src= measurement where the value is used')] if todo else []


def literal_warns(k, ratchet=False):
    """WARN PARAM-LITERAL lines: files over their _literals baseline (none: 0); --ratchet writes the lower counts (no _literals key
    yet: records all; {} = zero everywhere, so a file down to 0 literals stays held)."""
    p = osp.join(k.dir, PARAMS_JSON)
    reg, err = load_json(p)
    if err:
        return []
    sites, base = literal_sites(k), reg.get('_literals')
    if ratchet:
        new = {f: len(v) for f, v in sorted(sites.items())} if base is None else {f: min(n, len(sites.get(f, []))) for f, n in base.items() if f in sites}
        if new != base:
            t, lit = read(p), '"_literals": ' + json.dumps(new, separators=(', ', ': '))
            t = re.sub(r'"_literals":\s*\{[^}]*\}', lit, t) if base is not None else re.sub(r'\s*\}\s*$', lambda m: f',\n {lit}\n}}\n', t)
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(t)
            print(f'kitbag lint --ratchet: {PARAMS_JSON} _literals updated ({sum(new.values())} literal(s) in {len(new)} file(s))')
        base = new
    base = base or {}
    return [('PARAM-LITERAL', f,f'{len(v)} tunable literal(s), baseline {base.get(f, 0)}: lines {", ".join(map(str, v[:8]))}{" ..." if len(v) > 8 else ""} '
             f'-> a {PARAMS_JSON} key + params.param(<key>)') for f, v in sorted(sites.items()) if len(v) > base.get(f, 0)]

# ---- arch lint: ARCH-* (core stays neutral: defaults, enums, vendor calls, platform calls, lessons, dead keys); vocab in VOCAB_JSON
VOCAB_JSON = 'kitlib/bossy/lint-vocab.json'
ARCH_COUNTED = {'ARCH-DEAD-KEY', 'ARCH-DEFAULT', 'ARCH-VENDOR-API', 'ARCH-PLATFORM', 'ARCH-LESSON', 'NOTE-ORG', 'ARCH-TEMP', 'SERVE-SECTION'}
SERVE_SOURCES = re.compile(r"""_jsons\(\s*['"](board|qa-seats|launches|decisions|deploys)|kit_path\(\s*['"](board|qa-seats|launches|decisions|deploys|usage-cache|supervise-state)['"]|usage-cache|usage\.result|board_live|\[['"]stats['"]\]|get\(['"]stats['"]\)""")   # SERVE-SECTION   # counted; ARCH-ENUM stays WARN (vendor dispatch tables name vendors)
CODE_EXT = ('.py', '.js')

def word_rx(words):
    """Whole-word, case-insensitive alternation; a word ending in punctuation (CU-, [Unit Test]) needs no trailing boundary."""
    alt = '|'.join(re.escape(w) + (r'(?![\w-])' if re.match(r'.*\w$', w) else '') for w in sorted(words, key=len, reverse=True))
    return re.compile(r'(?<![\w-])(?:' + alt + ')', re.I) if words else None

def code_line(line, cm):
    """The line without its trailing comment (a comment marker inside quotes is data)."""
    q = None
    for i, ch in enumerate(line):
        if q:
            q = None if ch == q else q
        elif ch in '\'"`':
            q = ch
        elif line.startswith(cm, i) and (cm != '#' or i == 0 or line[i - 1] in ' \t;{(') and not line.startswith('#requires', i):
            return line[:i]
    return line

STATE_WRITES = frozenset({'write_atomic', 'write_state', 'update_entry', 'update_state', 'save_lock_state', 'save_gpu_state', 'write_text', 'dump'})


def poll_write_hits(text):
    """[(line, 'call/call')] of timer loops (while, for-range) that sleep and call a whole-file state write, minus `write-ok: <why>` loops."""
    import ast
    try:
        tree, ls = ast.parse(text), text.splitlines()
    except (SyntaxError, ValueError):
        return []
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.While) or isinstance(node, ast.For) and isinstance(node.iter, ast.Call) and getattr(node.iter.func, 'id', '') == 'range'):
            continue
        calls = [c for c in ast.walk(node) if isinstance(c, ast.Call)]
        hit = sorted({getattr(c.func, 'attr', getattr(c.func, 'id', '')) for c in calls} & STATE_WRITES)
        if hit and any(getattr(c.func, 'attr', '') == 'sleep' for c in calls) and not re.search(r'write-ok:\s*\S', ls[node.lineno - 1]):
            out.append((node.lineno, '/'.join(hit)))
    return out


def agents_ref_misses(agents, text):
    """[(line, part)] of `AGENTS.md "<part>"` pointers in text whose part is no whole-word start of a heading (whole, or up to ` (` / `:`)
    or bold label of agents; a `ref-ok` line (a fixture) passes."""
    parts = [x for h in re.findall(r'(?m)^#+\s+(.+)$', agents) for x in (h.strip(), re.split(r'\s*[(:]', h)[0])] + re.findall(r'\*\*([^*:]+?):?\*\*', agents)
    lines = text.splitlines()
    hits = [(text.count('\n', 0, m.start()) + 1, m.group(1)) for m in re.finditer(r'AGENTS\.md`?\s+\\?"([A-Z][^"\\\n]{1,59})\\?"', text)]
    return [(ln, q) for ln, q in hits if 'ref-ok' not in lines[ln - 1] and not any(p == q or p.startswith((q + ' ', q + ',')) for p in parts)]


def wf_dead_paths(src, exists):
    """[(line, path)] of kit script / doc paths a workflow prompt names (`${KIT}/x`, or a const built on one) that `exists` lacks."""
    base = {r: '' for r in re.findall(r'\b(\w+) = \(\w+\.kitDir\b', src)}   # const KIT = (A.kitDir || '.claude')...
    base.update({a: '' for a, r in re.findall(r'\bconst (\w+) = (\w+)\s*(?://.*)?$', src, re.M) if r in base})
    for _ in range(4):   # constants built on constants: QA = `${KIT}/skills/pokey`, Q = `${QA}/pokey.py`
        for name, root, rest in re.findall(r'\b(\w+) = `\$\{(\w+)\}/([\w./-]+)`', src):
            if root in base and name not in base:
                base[name] = f'{base[root]}/{rest}'.lstrip('/')
    out = set()
    for m in re.finditer(r'\$\{(\w+)\}/([\w./-]*\w)', src):
        t = f'{base.get(m.group(1), "")}/{m.group(2)}'.lstrip('/')
        if m.group(1) in base and re.search(r'\.(py|md|js|mjs|json|ps1)$', t) and '.local.' not in t and not exists(t):
            out.add((src.count('\n', 0, m.start()) + 1, t))
    return sorted(out)


def layer_hits(lines, apps):
    """[(line no, app module)] of arch_lines rows importing an app module (import / from / import_module / __import__)."""
    alt = '|'.join(sorted(map(re.escape, apps), key=len, reverse=True)) or '(?!)'
    rx = re.compile(rf'''^\s*(?:from|import)\s+({alt})\b|(?:import_module|__import__)\(\s*f?['"]({alt})\b''')
    return [(n, m.group(1) or m.group(2)) for n, c, _ in lines if (m := rx.search(c))]


def arch_lines(f, text):
    """[(line no, code without comment, raw line)] minus lines with `arch-ok: <why>` and lines inside legacy-defaults:start / :end."""
    cm = '#' if f.endswith('.py') else '//'
    if f.endswith('.py'):   # docstrings (a string alone as a statement) are prose, not calls
        import tokenize
        ls, prev = text.split('\n'), tokenize.NEWLINE
        try:
            for t in tokenize.generate_tokens(io.StringIO(text).readline):
                if t.type == tokenize.STRING and prev in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.NL):
                    for j in range(t.start[0] - 1, t.end[0]):
                        ls[j] = ''
                if t.type not in (tokenize.COMMENT, tokenize.NL):
                    prev = t.type
        except (tokenize.TokenError, SyntaxError, IndentationError):
            pass
        text = '\n'.join(ls)
    out, skip = [], False
    for n, raw in enumerate(text.split('\n'), 1):
        if 'legacy-defaults:start' in raw:
            skip = True
        elif 'legacy-defaults:end' in raw:
            skip = False
        elif not skip and not re.search(r'arch-ok:\s*\S', raw):
            out.append((n, code_line(raw, cm) if f.endswith(CODE_EXT) else raw, raw))
    return out

def default_expr(s):
    """The default expression at the start of s: up to an unbalanced ) ] }, or ; | at depth 0 (quotes kept)."""
    d, q = 0, None
    for i, ch in enumerate(s):
        if q:
            q = None if ch == q else q
        elif ch in '\'"':
            q = ch
        elif ch in '([{':
            d += 1
        elif ch in ')]}':
            d -= 1
            if d < 0:
                return s[:i]
        elif ch in ';|' and d == 0 and not s.startswith('||', i):
            return s[:i]
    return s

DEFAULT_RX = {'.py': (re.compile(r"""\.get\(\s*['"]([\w.]+)['"]\s*"""), re.compile(r',\s*|\)\s*or\s+')),   # (config read, default lead-in); lines that name a *CFG only
  '.js': (re.compile(r"\b(?:cfg|conf|config|kitConf|CFG)\w*(?:\?\.|\.)([\w?.]+)\s*"), re.compile(r'(?:\|\||\?\?)\s*'))}

def arch_lint(k):
    """ARCH-* problems [(code, where, msg)]. Exempt: tests/, *.local.*, vendor-named files (basename holds a vendor / stack
    word), `arch-ok: <why>` lines, legacy-defaults blocks; ENUM and VENDOR-API also adapters/ (DEFAULT, PLATFORM: core moved there too)."""
    if getattr(k, 'arch', None) is not None:
        return k.arch
    voc, err = load_json(osp.join(k.dir, VOCAB_JSON))
    probs = k.arch = []
    if err:
        probs.append(('ARCH-VOCAB', VOCAB_JSON, f'{err}: the ARCH-* rules need it'))
        return probs
    fams = voc.get('families') or {}
    rx_of = {n: word_rx(x.get('words') or []) for n, x in fams.items()}
    vendor_words = [w for n in ('vendors', 'stacks') for w in (fams.get(n) or {}).get('words', [])]
    named = lambda f: any(re.sub(r'[\s-]', '', w.lower()) in re.sub(r'[\s_-]', '', osp.basename(f).lower()) for w in vendor_words)
    base = [f for f in k.files if not f.startswith('kitlib/tests/') and not is_overlay(k, f) and f != VOCAB_JSON]   # org-only files (localOnly, *.local.*) are the org's own
    code = [f for f in base if f.endswith(CODE_EXT)]
    core = [f for f in code if '/adapters/' not in f and not named(f)]
    lines = {f: arch_lines(f, k.texts.get(f) or read(osp.join(k.dir, f))) for f in code}
    selftest = re.compile(r"^\s*@\(\s*'")   # guard self-test rows hold command text as data
    # ARCH-DEFAULT: a config key's default literal names a vendor, stack, status, env or org marker
    drx = [rx_of[n] for n, x in fams.items() if x.get('default') and rx_of[n]]
    for f in [f for f in code if not named(f)]:
        rx, lead = DEFAULT_RX.get(osp.splitext(f)[1])
        for n, c, _ in lines[f]:
            for m in (rx.finditer(c) if not f.endswith('.py') or re.search(r'\w*CFG\b', c) else ()):
                if m.group(1).isupper() or not (t := lead.match(c, m.end())):   # upper case: an env var, not a config key
                    continue
                expr = default_expr(c[t.end():])
                lits = [a or b for a, b in re.findall(r"'([^']*)'|\"([^\"]*)\"", expr) if not re.match(r'^<[^>]*>$', a or b)]
                hit = sorted({h.group(0) for lit in lits for r in drx for h in r.finditer(lit)}, key=str.lower)
                if hit:
                    probs.append(('ARCH-DEFAULT', f'{f}:{n}', f'{m.group(1)}: default names {", ".join(hit)}: neutral code default '
                                  '(off / none / empty), the value in kit.local.json (kitbag.py migrate legacy row)'))
    # ARCH-ENUM: 3+ values of one vocab family in one file, no `registry:` comment on or above the line
    for f in core:
        raw = (k.texts.get(f) or '').split('\n')
        for fam, x in fams.items():
            if not x.get('enum'):
                continue
            words = {w.lower(): w for w in x.get('words') or []}
            seen = {}
            for n, c, _ in lines[f]:
                if 'registry:' in raw[n - 1] or (n > 1 and 'registry:' in raw[n - 2]):
                    continue
                for a, b in re.findall(r"'([^'\n]{1,30})'|\"([^\"\n]{1,30})\"", c):
                    if (a or b).lower() in words:
                        seen.setdefault(words[(a or b).lower()], n)
            if len(seen) >= 3:
                first = min(seen.values())
                probs.append(('ARCH-ENUM', f'{f}:{first}', f'{len(seen)} {fam} values ({", ".join(f"{w}:{n}" for w, n in sorted(seen.items(), key=lambda t: t[1]))}): '
                              'one registry (adapter kind / config key), or a `registry: <where>` comment on the line'))
    # ARCH-VENDOR-API: vendor CLI / REST calls belong in adapters/ or vendor-named files
    vrx = [re.compile(p, re.I) for p in voc.get('vendorApi') or []]
    for f in core:
        for n, c, _ in lines[f]:
            if not selftest.match(c) and (h := next((m for r in vrx if (m := r.search(c))), None)):
                call = h.group(0).strip(' \t;|({=&\'"')[:40]
                probs.append(('ARCH-VENDOR-API', f'{f}:{n}', f'vendor call "{call}": move it to an adapter verb '
                              '(kitlib/<skill>/adapters/<vendor>.py) and call the verb'))
    # ARCH-PLATFORM: a Windows-only call needs a platform check on its line, an enclosing block header or an earlier early-exit
    plat = voc.get('platform') or {}
    prx, grd = [re.compile(p, re.I) for p in plat.get('calls') or []], re.compile(plat.get('guard') or r'(?!)')
    trx = [re.compile(p, re.I) for p in plat.get('tests') or []]   # tests run on every OS too (a macOS run died on -WindowStyle); lint-* hold fixtures
    tcode = [f for f in k.files if re.match(r'kitlib/tests/.*\.py$', f)]
    for f in [f for f in code + tcode if not re.search(r'(?i)windows|win32|schtasks', osp.basename(f))]:   # arch-ok: platform-named files
        ls, rxs = (lines[f], prx) if f in lines else (arch_lines(f, k.texts.get(f) or read(osp.join(k.dir, f))), trx)
        for i, (n, c, _) in enumerate(ls):
            if selftest.match(c) or not (h := next((m for r in rxs if (m := r.search(c))), None)) or grd.search(c):
                continue
            if not arch_guarded(f, ls, i, grd):
                probs.append(('ARCH-PLATFORM', f'{f}:{n}', f'Windows-only "{h.group(0).strip()[:30]}" without a platform check: '
                              'wrap it in if ($KitIsWindows) / os.name == "nt" with an other-OS branch'))
    # ARCH-TEMP: kit scratch lives in <runtime>/tmp, never the OS temp directory (kitbag sets tempfile.tempdir)
    trx, pyt = [re.compile(p) for p in voc.get('osTemp') or []], re.compile(r'\btempfile\.\w+|\bgettempdir\(|\bfrom\s+tempfile\s+import\b')
    for f in code:
        kb = osp.basename(f).startswith('kitbag') or re.search(r'^\s*(?:from kitbag import|import kitbag)', k.texts.get(f) or read(osp.join(k.dir, f)), re.M)
        for n, c, _ in lines[f]:
            h = None if selftest.match(c) else next((m for r in trx if (m := r.search(c))), None) or (pyt.search(c) if f.endswith('.py') and not kb else None)
            if h:
                probs.append(('ARCH-TEMP', f'{f}:{n}', f'OS temp "{h.group(0)[:30]}": _kit.paths tmp helpers, kitPath(\'tmp\') (node), '
                              'import kitbag (python tempfile then lands in <runtime>/tmp); an external tool\'s own temp: `arch-ok: <why>` on the line'))
    # ARCH-LAYER: _kit is the bottom layer; an app import there (bossy, crafty, kitbag ...) runs app code from every entry
    apps = {p[1] if len(p) > 3 else osp.splitext(p[2])[0] for f in k.files if (p := f.split('/'))[0] == 'kitlib' and len(p) > 2
            and f.endswith('.py') and p[1] not in ('_kit', 'tests')}
    for f in [f for f in code if f.startswith('kitlib/_kit/') and f.endswith('.py')]:
        for n, mod in layer_hits(lines[f], apps):
            probs.append(('ARCH-LAYER', f'{f}:{n}', f'_kit imports app module {mod}: move the code into _kit, or the app registers a callback (as cli.ON_ERROR)'))
    # ARCH-LESSON: tracked rules name a vendor or stack -> a rules/*.local.md; NOTE-ORG: <kit>/notes/ holds kit notes only:
    # a vendor / stack / runner word, an org-shaped name (lessonOrg) or a kit.local.json orgTerm -> the org level (the private org repo)
    lrx = word_rx([w for x in fams.values() if x.get('lesson') for w in x.get('words') or []])
    for f in [f for f in base if re.match(r'rules/[^/]+\.md$', f)]:
        for n, c, _ in arch_lines(f, k.texts.get(f) or ''):
            if lrx and (ws := sorted({m.group(0).lower() for m in lrx.finditer(c)})):
                probs.append(('ARCH-LESSON', f'{f}:{n}', f'names {", ".join(ws)}: a vendor / stack lesson goes in a rules/*.local.md'))
    terms = list(dict.fromkeys(t for _, v in config_layers(k.dir) for t in (v.get('orgTerms') or [])))   # every layer's: a merge keeps only the last list
    orx = [lrx] + [re.compile(p, re.I) for p in voc.get('lessonOrg') or []] + org_term_rx(terms)
    for f in sorted(x for x in k.repo_files if x.startswith('notes/') and x.endswith('.md')):
        body = re.sub(r'(?s)^---\n.*?\n---\n', '', read(osp.join(k.dir, f)))
        if hits := [r for r in orx if r and r.search(body)]:
            probs.append(('NOTE-ORG', f, f'{len(hits)} org / vendor / stack pattern(s): a kit note is generic; this one goes to the org level '
                          '(kitbag.py note save --level org, then note retire here; never quoted: an org term may be the hit)'))
    # SERVE-SECTION (owner 2026-12-03, one code path): the local server reads no section source; bossy.py supervise -Collect builds each
    sv = 'kitlib/bossy/kitbag_serve.py'
    for n, c in enumerate((k.texts.get(sv) or read(osp.join(k.dir, sv)) or '').splitlines() if sv in code else [], 1):
        if m := SERVE_SOURCES.search(c):
            probs.append(('SERVE-SECTION', f'{sv}:{n}', f'"{m.group(0)}": a section source read by the server: gather it in the sweep\'s collectors (bossy.py supervise -Collect)'))
    # ARCH-DEAD-KEY: a key kit.example.json samples or a configuration.md row names that no script reads
    probs += dead_keys(k)
    return probs

def arch_guarded(f, ls, i, grd):
    """A platform check on an enclosing block header (braces; py: indentation) or an early exit before line i, within its function."""
    py = f.endswith('.py')
    indent = lambda s: len(s) - len(s.lstrip())
    tot, top, cur = 0, 0, indent(ls[i][1])   # braces: walking up, a line that lifts the open-brace total to a new high encloses line i
    for n, c, _ in reversed(ls[max(0, i - 80):i]):
        if not c.strip():
            continue
        plain = re.sub(r"'[^']*'|\"[^\"]*\"", '', c)
        tot += plain.count('{') - plain.count('}')
        opener = (indent(c) < cur) if py else tot > top
        if opener:
            cur, top = indent(c), max(top, tot)
        if grd.search(c) and (opener or re.search(r'\b(return|exit|continue|throw|raise)\b', c)):
            return True
        if re.match(r'\s*(function\s|def\s|class\s)', c) and (opener or not py):
            return False
    return False

def dead_keys(k):
    """ARCH-DEAD-KEY: dotted keys of the kit.example.json sample and the CONF_DOC row names; read = the full key or its last part
    quoted or as a member (.x) in a code file or .githooks/ (tests and the example itself are no readers)."""
    ex, err = load_json(osp.join(k.dir, PATHS_JSON))
    if err or not isinstance(ex, dict):
        return []
    keys = dict.fromkeys(key_paths(ex))
    for d in conf_rows(k.dir):
        for x in re.split(r'[,\s]+', d):
            if re.match(r'^[A-Za-z][\w.]*$', x):
                keys.setdefault(x)
    readers = '\n'.join(k.texts.get(f) or read(osp.join(k.dir, f)) for f in k.files
                        if (f.endswith(CODE_EXT) or f.startswith('.githooks/')) and not f.startswith('kitlib/tests/'))
    probs = []
    for key in keys:
        leaf = key.rsplit('.', 1)[-1]
        if not re.match(r'^[A-Za-z_]\w*$', leaf):
            continue   # a data name in a map (model id, host), not a config key
        if not re.search(r"""['"`](?:""" + re.escape(key) + '|' + re.escape(leaf) + r""")['"`.]|[.$]""" + re.escape(leaf) + r'\b', readers):
            probs.append(('ARCH-DEAD-KEY', PATHS_JSON, f'"{key}" is documented but no script reads it: drop it (and its README row) or read it'))
    return probs

def _sub_file(kit, rel, fn):   # kitbag_scaffold.py and kitbag_admin.py edit kit files with it, keeping line endings
    p = osp.join(kit, rel)
    with open(p, encoding='utf-8', newline='') as fh:
        raw = fh.read()
    eol = '\r\n' if '\r\n' in raw else '\n'
    t = fn(raw.replace('\r\n', '\n'))
    with open(p, 'w', encoding='utf-8', newline='') as fh:
        fh.write(t.replace('\n', eol))

# ---- prose: check a text against templates.md "Writing standards"
REQ_RX = {'link': r'https?://\S+|\b[\w.-]+[!#]\d+\b|\b(?:MR|PR)\s*!?#?\d+',
  'id': r'\b[A-Z][A-Z0-9]*-\d+\b|#\d+\b|\b[A-Z]\d+\b|\b[0-9a-z]{7,}\b|\b[A-Z]{2,}-[A-Za-z0-9]+',   # any tracker tag + id
  'path': r'[\w./-]+\.(?:md|ps1|py|mjs|js|ts|json|java|xml|ya?ml|cs|go|rs|kt|sql|html?)\b(?::\d+)?|<kit>/\S+',
  'cmd': r'`[^`]*\b(?:pwsh|python|node|git|crafty\.py|bossy\.py|pokey\.py|phoney\.py|envy\.py|kitbag\.py|devtools\.py|npm|&)\b[^`]*`',   # ref-ok: a product's shell command in a text is still code
  'evidence': r'\.(?:png|jpe?g|json|log|txt|html?)\b|https?://\S+',
  'expected': r'(?i)\bexpected\b', 'options': r'(?m)^\s*[-*|]?\s*(?:Option\s+)?A(?:[:)]|\s+(?:\||\())', 'recommended': r'(?i)\brecommended\b',
  'verdict': r'\b(?:PASS|FAIL|BLOCKED|PASS_WITH_NOTE|NOT_TESTED)\b', 'today': r'(?m)^[^\w\n]*Today:[^\w\n]*\w',   # owner 2026-11-25: understand first
  'conv': r'^(?:feat|fix|refactor|perf|docs|test|chore|build|ci|style|revert)(?:\([^)]+\))?!?: \S'}

def writing_standards(kit):
    """templates.md "Writing standards" -> ({kind: {format, limits, required}}, [banned regex])."""
    t = read(osp.join(kit, 'skills', 'crafty', 'references', 'templates.md'))
    sec = section(t, 'Writing standards') or ''
    kinds = {}
    for row in sec.split('\n'):
        c = [x.strip() for x in row.strip().strip('|').split('|')]
        if len(c) == 5 and c[0] not in ('Kind', '---') and not c[0].startswith('-'):
            kinds[c[0]] = {'purpose': c[1], 'format': c[2], 'limits': c[3], 'required': [] if c[4] in ('—', '-', '') else c[4].split()}
    m = re.search(r'Banned everywhere:(.*?)(?:\n\n|\n\|)', sec, re.S)
    banned = [r'\b' + re.escape(b) + r'\b' for b in re.findall(r'"([^"]+)"', m.group(1))] if m else []
    if m and 'greetings' in m.group(1):
        banned += [r'^\s*(?:hi|hello|hey|dear)\b', r'\bthank(?:s| you)\b']
    return kinds, banned

def prose_parts(text):
    """(prose lines without fenced code, sections {name: [lines]}) of a Markdown text."""
    lines, fence = [], False
    text = re.sub(r'\A---\n.*?\n---\n', '', text.replace('\r\n', '\n'), flags=re.S)   # front matter: one-line fields
    text = re.sub(r'\\?<!-- kit:meta -->.*?<!-- /kit:meta -->', '', text, flags=re.S)   # dec-60: the kit table is no prose (out of every cap)
    for l in text.split('\n'):
        if l.lstrip().startswith('```'):
            fence = not fence
            continue
        if not fence:
            lines.append(l)
    secs, cur = {}, None
    for l in lines:
        h = re.match(r'^##\s+(.+?)\s*$', l)
        if h:
            cur = h.group(1)
            secs[cur] = []
        elif cur:
            secs[cur].append(l)
    return lines, secs

def words(s):   # CJK / kana / hangul: a word per character
    s, cjk = re.sub(r'`[^`]*`|https?://\S+', 'x', s), r'[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]'
    return len(re.findall(cjk, s)) + len(re.findall(r"[^\W_][\w'’.-]*", re.sub(cjk, ' ', s)))

NAME_RE = re.compile(r'(?<![^\s(\[,;])(?:\S*[\\/]\S*[\\/]\S*|\S*[\\/]\S*\.\w{1,5}|[\w.-]+\.(?:png|jpe?g|gif|webp|txt|log|json|md|py|ps1|js|mjs|ts|tsx'
                     r'|java|kt|sql|html|csv|xlsx|pdf|ya?ml))(?=[.!?]?(?:[\s)\],;:]|$))')   # paths, file names; and/or, v1.2 stay words


def sentence_words(s):
    """Words of one sentence; a comma-joined list (3+ items of <= 6 words, each a file, id or code span) counts as its longest item
    (tidy-27: 64 refusals); comma-chained prose still counts whole. Paths and file names are no words (an evidence list: testy-staging-14)."""
    n, cnt = 0, lambda p: words(NAME_RE.sub(' ', p))
    for cl in re.split(r'(?<=[;:])\s+', s):
        items = [p for p in re.split(r',\s+', cl) if p.strip()]
        lst = len(items) >= 3 and all(words(p) <= 6 and re.search(r'`|\.\w{2,4}\b|\b[A-Za-z]*\d', p) for p in items)
        n += max(map(cnt, items)) if lst else cnt(cl)
    return n

def fixed_words(kind, text):
    """Words of a rendered kind's text no writer chose, out of its (all) cap: its formats.json fixed text (title, text blocks, headings,
    list empties, table heads; placeholders stay counted) and links (a spec URL line)."""
    d = plugin('docs').doc_def(kind)
    if not d:
        return 0   # not a formats.json kind: its cap counts every word
    lab, temps = d.get('labels') or {}, [d.get('title') or '']
    for b in d.get('blocks') or []:
        temps += [b.get(k) or '' for k in ('text', 'title', 'empty') if isinstance(b.get(k), str)]
        cols = lab.get(str(b.get('columnsFrom') or '').removeprefix('labels.')) or []
        temps += ['| ' + ' | '.join(cols) + ' |'] if b.get('type') == 'table' and cols else []
    n, text = len(re.findall(r'https?://\S+', text)), re.sub(r'\n(?=[^\n#|*-])', ' ', text)   # a wrapped paragraph: one line
    for t in temps:
        lit = re.split(r'\{\{.*?\}\}', t)
        if not lit[0].split():   # no leading fixed text: no anchor (a lazy group at every start backtracks)
            continue
        m = re.search('([^\n]*?)'.join(r'\s+'.join(re.escape(w) for w in p.split()) for p in lit), text)
        if m:
            n += max(0, words(m.group(0)) - sum(words(g) for g in m.groups()))
            text = text[:m.start()] + ' ' + text[m.end():]   # matched once: a shared literal is never subtracted twice
    return n

def commit_rx():   # commitStyle: conventional | free | <regex>
    st = local_config(KIT_DIR, 'kit.local.json').get('commitStyle', 'conventional')
    return REQ_RX['conv'] if st == 'conventional' else r'\S' if st == 'free' else st

def locale_terms():   # locale.proseTerms: {expected, recommended, ...: regex} for non-English texts
    return (local_config(KIT_DIR, 'kit.local.json').get('locale') or {}).get('proseTerms') or {}

def prose_check(kind, text, spec, banned):
    """Findings (strings) for one produced text of one kind."""
    out = []
    lines, secs = prose_parts(text)
    body = [l for l in lines if l.strip()]
    flat = '\n'.join(lines)
    own = {(m.group(1).replace('_', ' '), m.group(3)) for t in spec['limits'].replace(';', ' ').split() if (m := re.match(r'^([A-Z][\w ()/-]*?):(\d+)(\w+)$', t))}   # a section's own cap beats each:
    for tok in spec['limits'].replace(';', ' ').split():
        m = re.match(r'^(?:(each|first|prose|[A-Z][\w ()/-]*?):)?(\d+)(w|t|l|ch|sw|b)$', tok)
        if not m:
            continue
        scope, n, u = (m.group(1) or '').replace('_', ' ') or None, int(m.group(2)), m.group(3)
        targets = {'(all)': body} if not scope else {'(first line)': body[:1]} if scope == 'first' else {k: v for k, v in secs.items() if (k, u) not in own} if scope == 'each' else {'(prose)': [l for l in body if not re.match(r'\s*(?:\|.*\||!\[.*\))\s*$', l)]} if scope == 'prose' else {scope: secs.get(scope, [])}   # prose: no table rows (cells have own caps), no image lines
        for name, ls in targets.items():
            txt = '\n'.join(ls)
            v = {'w': lambda: words(txt) - (fixed_words(kind, txt) if name == '(all)' else 0), 't': lambda: (len(txt.encode('utf-8')) + 3) // 4, 'l': lambda: len([l for l in ls if l.strip()]),
             'b': lambda: len([l for l in ls if re.match(r'^(?:[-*]|\d+\.)\s', l)])}.get(u, lambda: 0)()
            if v > n:
                out.append(f"{name}: {v} {dict(w='words', t='tokens', l='lines', b='bullets')[u]} (max {n})")
            elif u == 'ch':
                for i, l in enumerate(ls, 1):
                    if len(l) > n and not l.lstrip().startswith('|') and not re.search(r'https?://', l) and not re.fullmatch(r'\s*(?:\*\*[^*]+\*\*\s*)?`[^`]+`\s*', l):   # a lone command cannot wrap
                        out.append(f'{name}: line {i} is {len(l)} chars (max {n}): {l[:60]}...')   # every one: a fix per run cost 9 runs (2026-12-02)
            elif u == 'sw':
                prose = re.sub(r'(?m)^\s*\|.*$', '', txt)
                cells = [re.sub(r'!?\[[^\]]*\]\([^)]*\)|\bfile:|`[^`]*`|<br>', ' ', c) for l in txt.split('\n') if l.lstrip().startswith('|')
                         for c in l.strip().strip('|').split('|')]   # table docs: each cell's sentences; links, images not words
                for s in re.split(r'(?<=[.!?])\s+|\s+[|·]\s+|\n', prose) + [x for c in cells for x in re.split(r'(?<=[.!?])\s+|\s+·\s+', c)]:   # ' · ' joins two rendered fields (tidy-29)
                    if (sn := sentence_words(s)) > n:
                        out.append(f'{name}: a sentence of {sn} words (max {n}): {s.strip()[:60]}...')
    out += section_gaps(spec, secs)
    for r in spec['required']:
        rx = commit_rx() if r == 'conv' else (locale_terms().get(r) or REQ_RX.get(r))
        if rx and not re.search(rx, text if r != 'conv' else (body[0] if body else ''), re.M):
            out.append(f'required fact missing: {r}')
    unquoted = re.sub(r'`[^`\n]*`', ' ', flat)   # a backticked app text is evidence, never our filler
    for b in banned:
        mm = re.search(b, unquoted, re.I | re.M)
        if mm:
            out.append(f'filler: "{mm.group(0).strip()}"')
    if kind.startswith('testing-'):   # a tester never reconfigures or restarts a deployed env (it restarts it for every run on it)
        mm = env_change_rx().search(flat)
        if mm:
            out.append(f'env change "{mm.group(0).strip()[:60]}": a tester never toggles env config or restarts a deployed env; a feature whose '
                       'env switch is off there is NOT_TESTED (tool-down) + bossy.py decide ask')
    if re.match(r'(task|comment)-|decisions$', kind):   # tracker texts: a reader has no access to this machine
        mm = LOCAL_PATH_RX.search(re.sub(r'https?://\S+', ' ', flat))
        if mm:
            out.append(f'local path "{mm.group(0).strip()}": link the doc / MR URL instead, or leave it out')
    return out + code_findings(kind, text)

# ---- code: docs.<kind>.code none | ref | block (owner 2026-12-01: code lives in the repo or a linked file, never in tracker or MR text)
CODE_LINE = re.compile(r'^\s*(?:(?:SELECT\s.+\sFROM|INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|ALTER\s+TABLE|CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|INDEX|VIEW|FUNCTION|PROCEDURE|TRIGGER)|DROP\s+(?:TABLE|INDEX|VIEW)|TRUNCATE\s+TABLE)\b'
                       r'|.*[=(){}\[\]].*;\s*$|[{}\])]+[;,)]*\s*$|(?:def|class|function|import|return|if|for|while|const|let|var|public|private)\b.*(?:[({;=]|\)\s*:)\s*$'
                       r'|(?:\t| {4,})(?![ \t]*(?:[-*+]|\d+[.)])\s).*[=;(){}<>])')
CODE_MAX = {'none': 1, 'ref': 3}   # code-looking lines that refuse a text (3+ under ref; owner 2026-12-01)


def code_of(kind, target=None):
    """A text's code value: docs.<kind>.code, else docs.<target>.code (tracker, mr, chat, dashboard, gdoc, file), else block."""
    reg = steps_registry()
    for k in (kind, str(kind or '').split('-')[0], target):   # runbook-<name> -> runbook
        if k and f'docs.{k}.code' in reg:
            return step(f'docs.{k}.code')
    return 'block'


def code_findings(kind, text, target=None):
    """'code <value> ...' findings: a fenced block (none, ref), code-looking lines (SQL, `;` ends, braces, deep indents: none 1+, ref 3+),
    an inline span over 80 chars (ref) or holding code (none). An owner's 'paste it' passes one post (callers: -CodeOk / --code-ok)."""
    val = code_of(kind, target)
    if val not in CODE_MAX:
        return []
    t = re.sub(r'<!--.*?-->', '', str(text or '').replace('\r\n', '\n'), flags=re.S)
    where, hint = f'{kind}{"/" + target if target else ""}', 'attach it (crafty.py tracker attach <task> <file>) and link'
    dg = re.compile(r'(?ms)^\s*(```|~~~)\s*(?:mermaid|dot|graphviz)\b.*?^\s*\1[^\n]*$')   # docs.diagram: raw only where the target renders it
    raw = step('docs.diagram') == 'source' or ((target == 'mr' or kind.startswith('mr-')) and re.search(r'gitlab|github', ' '.join(str(local_config(KIT_DIR, 'kit.local.json').get(x) or '') for x in ('gitHostType', 'gitHost'))) is not None)
    out = [] if raw or not dg.search(t) else [f'code {val} ({where}): a diagram source: render it (kitbag.py doc diagram <file>), attach the image and link it']
    t = dg.sub('', t)
    out += [f'code {val} ({where}): a fenced code block: {hint}'] if re.search(r'(?m)^\s*(```|~~~)', t) else []
    rows = re.sub(r'(?ms)^\s*(```|~~~).*?^\s*\1[^\n]*$', '', t).split('\n')   # table cells: one line each
    lines = [l for l in rows if not l.lstrip().startswith('|')] + [c.strip() for l in rows if l.lstrip().startswith('|') for c in l.strip().strip('|').split('|')]
    n = sum(1 for l in lines if CODE_LINE.match(re.sub(r'`[^`]*`', lambda m: m.group(0) if val == 'none' else 'x', l)))
    if n >= CODE_MAX[val]:
        out.append(f'code {val} ({where}): {n} code-looking line(s) (SQL, `;` ends, braces, deep indents): {hint}')
    for sp in re.findall(r'`([^`\n]+)`', '\n'.join(lines)):
        codey = CODE_LINE.match(sp) or re.search(r'[;{}=$]|^\s*(?:&|pwsh|python|node|git|npm|npx|curl|java|mvn|gradle|docker)\b', sp)   # a quoted sentence is no code; ref-ok: a product's shell command is code
        if (len(sp) > 80 and codey) or (val == 'none' and CODE_LINE.match(sp)):
            out.append(f'code {val} ({where}): inline `{sp[:40]}`: {f"{len(sp)} chars (names, one-line commands <= 80)" if len(sp) > 80 else "a statement, not a name"}: {hint}')
    return out

def prose_fit(kind, text, kit=None):
    """A text whose `##` sections hold more bullets than their cap (`each:Nb`, `<Section>:Nb`): the bullets past the cap are joined
    to the last allowed one with '; ' (every fact kept, nothing cut), so the generator's call is not refused for the count alone
    (2026-11-26: 724 of 2755 `devtools.py mr` calls were refused, bullet counts the most frequent finding). Any other finding stays prose_check's."""
    try:
        lim = (writing_standards(kit or KIT_DIR)[0].get(kind) or {}).get('limits', '')
    except OSError:
        return text
    caps = {m.group(1).replace('_', ' '): int(m.group(2)) for t in lim.replace(';', ' ').split() if (m := re.match(r'^(each|[A-Z][\w ()/-]*?):(\d+)b$', t))}
    out, sec, n, fence, joined, at = [], None, 0, False, {}, None   # at: the last line of the last allowed bullet, None once a block follows it
    for l in text.replace('\r\n', '\n').split('\n'):
        if l.lstrip().startswith('```'):
            fence = not fence
        h = None if fence else re.match(r'^##\s+(.+?)\s*$', l)
        if h:
            sec, n, at = h.group(1), 0, None
        cap = caps.get(sec, caps.get('each')) if sec else None
        b = None if fence or not cap else re.match(r'^(?:[-*]|\d+\.)\s+(.*)$', l)
        if b:
            n += 1
        if b and n > cap and at is not None:
            out[at] = out[at].rstrip().rstrip(';.') + '; ' + b.group(1).strip()
            joined[sec] = n
            continue
        out.append(l)
        if b or (at is not None and l[:1] in (' ', '\t') and l.strip()):   # a bullet, or its indented continuation
            at = len(out) - 1
        elif l.strip():   # a fence, table, text line: nothing is joined past it
            at = None
    if not joined:
        return text
    for s, total in joined.items():
        print(f'[prose] {kind} fitted: {s} {total} bullets -> {caps.get(s, caps.get("each"))} (the rest joined to the last one; nothing cut)', file=sys.stderr)
    return '\n'.join(out)

NA_BARE = re.compile(r'(?i)^\s*(?:[-*]\s*)?(?:none|n/?a|-|—|tbd|todo|nothing)\.?\s*$')


def section_gaps(spec, secs):
    """A doc's `##` sections vs its kind's format (templates.md "Writing standards"): every one present, in order, never empty or a
    bare 'none' (A3: `n/a — <why>` when it does not apply); a name ending in `?` is optional: left out when empty, in order when there."""
    raw, out = re.findall(r'##\s+([^,#]+?)\s*(?:,|$)', spec['format']), []
    if not raw:
        return out
    want, opt = [w.rstrip('?').strip() for w in raw], {w.rstrip('?').strip() for w in raw if w.endswith('?')}
    have = list(secs)
    missing = [w for w in want if w not in have and w not in opt]
    if missing:
        out.append(f'missing sections: {", ".join("## " + w for w in missing)} (format: {spec["format"]})')
    order = [w for w in have if w in want]
    if not missing and order != [w for w in want if w in have]:
        out.append(f'sections out of order: {" > ".join(order)} (format: {" > ".join(want)})')
    for w in [w for w in want if w in secs]:
        body = [l for l in secs[w] if l.strip()]
        if not body or (len(body) == 1 and NA_BARE.match(body[0])):
            out.append(f'section ## {w} is {"empty" if not body else repr(body[0].strip())}: write it, or `n/a — <why it does not apply>`')
    return out


def env_change_rx():
    """A deployed-env change in a testing doc: a command of crafty/vocab.json envChangeCommands (the guard's list), or words that tell
    a tester to set / toggle an env variable, option or app setting, or to set an UPPER_CASE switch."""
    cmds = (load_json(osp.join(KIT_DIR, 'kitlib', 'crafty', 'vocab.json'))[0] or {}).get('envChangeCommands') or []
    cmds = cmds + [c for c in ((local_config(KIT_DIR, 'kit.local.json').get('guard') or {}).get('envChangeCommands') or []) if c]   # the guard's org additions
    words_rx = (r'(?i:\b(?:set|toggle|flip|enable|disable|turn\s+(?:on|off)|change|update|add|remove)\b[^.\n|]{0,60}?\b(?:env(?:ironment)?[ -]'
                r'var(?:iable)?s?|option[ -]settings?|(?:environment|server|container|pod|lambda|beanstalk)[ -](?:config(?:uration)?|propert(?:y|ies)))\b)'
                r'|(?i:\b(?:set|toggle|flip|enable|disable|turn\s+(?:on|off))\s+)`?[A-Z][A-Z0-9]*_[A-Z0-9_]+`?\s*(?:=|(?i:\bto\b|\bon\b))')
    return re.compile('|'.join([words_rx] + [f'(?i:{c})' for c in cmds]))

LOCAL_PATH_RX = re.compile(r'(?<![\w/.-])(?:[A-Za-z]:[\\/]|\\\\\w|~[\\/]|/(?:home|Users)/[\w.-]+/|/(?:tmp|mnt)/[\w.-]+/[\w.-]+|\.{1,2}[\\/]|\.(?:runtime|state|claude|claude-runtime)[\\/])\S*')

def result_notes(obj, at=''):
    """(field path, note) for every note string in a QA run JSON (results / run / bugs; any depth); a list entry by its id."""
    if isinstance(obj, dict):
        for k_, v in obj.items():
            if k_ in ('note', 'notes', 'finding', 'observed', 'what_was_done') and isinstance(v, str):
                yield f'{at}.{k_}'.lstrip('.'), v
            else:
                yield from result_notes(v, f'{at}.{k_}')
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from result_notes(v, f'{at}[{v.get("id") or v.get("code") or i if isinstance(v, dict) else i}]')

def notes_fit(path, evdir, code):
    """results.json rows whose `observed` / `what_was_done` break the result-note cap (words, one line): the field keeps its first
    words (<= the report's sentence cap too) + ' … (full text: <file>)', the whole text becomes that evidence file. -> 'FIT ...' lines."""
    ws = writing_standards(KIT_DIR)[0]
    lim, sw = (ws.get('result-note') or {}).get('limits', ''), re.search(r'(\d+)sw\b', (ws.get('qa-report') or {}).get('limits', ''))
    m, one = re.search(r'(?<![\w:])(\d+)w\b', lim), bool(re.search(r'(?<![\w:])1l\b', lim))
    cap = min(int(m.group(1)), int(sw.group(1)) if sw else 99) if m else 0
    data, out = json.loads(read(path)), []
    rid_of = lambda c: re.sub(r'[^A-Za-z0-9-]', '', str(c.get('id') or '')) if isinstance(c, dict) else ''
    ids = [rid_of(c) for c in (data.get('checks') or [])] if isinstance(data, dict) else []
    for c in (data.get('checks') or []) if m and isinstance(data, dict) else []:
        for fld, what in (('observed', '90_full-observed'), ('what_was_done', '91_full-steps')):
            t = c.get(fld) if isinstance(c, dict) else None
            if not isinstance(t, str) or (words(t) <= int(m.group(1)) and not (one and '\n' in t.strip())):
                continue
            rid = rid_of(c)
            name = f'{code}-{rid}_{what}.txt'
            if not rid or ids.count(rid) > 1:   # no file of its own: left to the prose stop
                continue
            tail, keep = f' … (full text: {name})', []
            for w in t.split():
                if words(' '.join(keep + [w]) + tail) > cap:
                    break
                keep.append(w)
            os.makedirs(evdir, exist_ok=True)
            with open(osp.join(evdir, name), 'w', encoding='utf-8', newline='\n') as f:
                f.write(f"{c.get('id')} — {c.get('screen') or ''}: {fld} in full\n\n{t}\n")
            c[fld] = ' '.join(keep) + tail
            ev = c.get('evidence')
            c['evidence'] = [e for e in ([ev] if isinstance(ev, str) else list(ev or [])) if e != name] + [name]
            out.append(f'FIT {osp.basename(path)} checks[{c.get("id")}].{fld}: {words(t)} words -> {words(c[fld])}, the full text in {name} (nothing cut)')
    if out:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    return out

def cmd_prose(a):
    """kitbag.py prose --kind <kind> <file | -> [--json] [--target <t>] [--code-only] | --kinds [--json]; result-note <results.json> --fit <evidence dir> --code <CODE>: notes_fit first.
    --target (tracker, mr, ...): the code rule of an unlisted kind; --code-only: docs.<kind>.code findings alone (the code-rule assert)."""
    kinds, banned = writing_standards(KIT_DIR)
    flags, files = parse_opts(a, PROSE_VALUED)
    if '--kinds' in flags:
        if '--json' in flags:   # {kind: limits}: pokey results patch names the caps in a refusal
            print(json.dumps({name: spec['limits'] for name, spec in kinds.items()}))
            return 0
        for name, spec in kinds.items():
            print(f'{name:17} {spec["limits"]:32} {spec["purpose"]}')
        return 0
    kind = flags.get('--kind', '')
    kind = kind if kind in kinds else next((k for k in kinds if '<' in k and re.fullmatch('.+'.join(map(re.escape, re.split(r'<[^>]+>', k))), kind)), kind)   # watch-<env>: watch-staging
    if files and ('--code-only' in flags or (kind not in kinds and flags.get('--target'))):
        found = code_findings(kind, sys.stdin.read() if files[0] == '-' else read(files[0]), flags.get('--target'))
        print(json.dumps({'kind': kind, 'file': files[0], 'findings': found}) if '--json' in flags else '\n'.join(f'PROSE {kind} {files[0]}: {f}' for f in found))
        return 1 if found else 0
    if kind not in kinds or not files:
        miss = ('--kind missing' if not kind else f'--kind {kind!r} unknown') if kind not in kinds else 'file missing'
        near = difflib.get_close_matches(kind, list(kinds), 1, 0.5) if kind and kind not in kinds else []
        print(f'kitbag prose: {miss}{f" (nearest: {near[0]})" if near else ""}; use --kind <{"|".join(kinds)}> <file | -> [--json]', file=sys.stderr)
        return 2
    src = files[0]
    if kind == 'result-note' and src.endswith('.json') and flags.get('--fit'):
        print('\n'.join(notes_fit(src, flags['--fit'], flags.get('--code', ''))))
    text = sys.stdin.read() if src == '-' else read(src)
    if kind == 'result-note' and src.endswith('.json'):
        found = []
        for at, n in result_notes(json.loads(text)):
            found += [f'{osp.basename(src)} {at} "{n[:50]}": {f}' for f in prose_check(kind, n, kinds[kind], banned)]
    else:
        found = prose_check(kind, text, kinds[kind], banned)
    if '--json' in flags:
        print(json.dumps({'kind': kind, 'file': src, 'findings': found}))
    else:
        for f in found:
            print(f'PROSE {kind} {src}: {f}')
    return 1 if found else 0

# ---- sections: the "Sections:" map in a file's first 40 lines vs its markers (`<comment> ---- <name>: <what>`; a doc: its headings)
SEC_LINES, SEC_BIG, SEC_WIDTH, SEC_DEFS_MAX = 80, 600, 130, 16   # lines that need a map; lines of a big section (audit WARN); map width; defs a marker-less script maps
SEC_MD_MIN = 3   # a doc's headings below this: its top lines are map enough
# a doc loaded whole at start (always-loaded, agent prompt, skill) or a person's: a map there only adds start tokens
SEC_MD_SKIP = re.compile(r'^(?:CLAUDE|AGENTS|ROUTER|README|LESSONS)\.md$|^(?:agents|rules|notes|assets|docs)/|/SKILL\.md$|\.local\.md$')
SEC_FN = {'.py': r'(?:async\s+)?(?:def|class)\s+(\w+)',
  '.js': r'(?:export\s+)?(?:async\s+)?function\s*\*?\s*(\w+)|(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>'}   # column 0 only
SEC_INDIRECT = re.compile(r'Assert-Kit\w+|Get-Command|Invoke-KitVerb')   # a handler looked up by name (an adapter's function)

def sec_files(files):
    """The files a Sections: map is generated for: a SEC_TYPES generator, minus path skips (tests: flat lists found by test name;
    a bundle source: its bundle holds the map; SEC_MD_SKIP docs)."""
    return [f for f in files if osp.splitext(f)[1].lower() in SEC_GEN and not f.startswith('kitlib/tests/') and not BUNDLE_SRC.match(f)
            and not (f.endswith('.md') and SEC_MD_SKIP.search(f))]

def sec_marker_rx(ext):
    return re.escape(SEC_GEN[ext][0]) + r' ---- ([^:·]+):'

def sec_ends(lines, starts):
    """End line of each start: the line before the next start (or the file's last), trailing blank lines trimmed."""
    out = []
    for n, s in enumerate(starts):
        e = starts[n + 1] - 1 if n + 1 < len(starts) else len(lines)
        while e > s and not lines[e - 1].strip():
            e -= 1
        out.append(e)
    return out

def sec_defs_py(lines):
    """[(start, end, name)] of a script's top-level def / class (ast: from its first decorator to its last line)."""
    try:
        tree = ast.parse('\n'.join(lines))
    except (SyntaxError, ValueError):
        return []
    return [(min([d.lineno for d in x.decorator_list] + [x.lineno]), x.end_lineno, x.name) for x in tree.body
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]

def sec_spans(lines, found):
    """[(start, end, name)] of [(start, name)]."""
    return [(s, e, nm) for (s, nm), e in zip(found, sec_ends(lines, [s for s, _ in found]))]

def sec_own(lines, ext):
    """A script's `<comment> ---- <name>:` markers: [(line, name)]."""
    return [(i + 1, m.group(1).strip()) for i, l in enumerate(lines) if (m := re.match(sec_marker_rx(ext), l))]

def sec_parts_py(lines):
    """A .py file's parts: its markers, else its top-level def / class (ast)."""
    own = sec_own(lines, '.py')
    return sec_spans(lines, own) if own else sec_defs_py(lines)

def sec_parts_js(lines):
    """A JS module's parts: its markers, else its column-0 `function` / arrow const lines."""
    own = sec_own(lines, '.js') or [(i + 1, next(g for g in m.groups() if g)) for i, l in enumerate(lines) if (m := re.match(SEC_FN['.js'], l))]
    return sec_spans(lines, own)

def sec_parts_md(lines):
    """A doc's parts: its `#` / `##` headings below the title, outside code fences (name up to ` (` or `:`)."""
    out, fence = [], ''
    for i, l in enumerate(lines):
        if (fm := re.match(r'\s{0,3}(`{3,}|~{3,})', l)) and (not fence or fm.group(1).startswith(fence)):   # ``` / ~~~, closed by its own kind
            fence = '' if fence else fm.group(1)
            continue
        if i and not fence and (m := re.match(r'#{1,2} (.+)', l)):
            out.append((i + 1, re.split(r' \(|:', m.group(1).replace(' · ', ', ').replace('·', ','))[0].strip()))
    return sec_spans(lines, out)

# the header registry: type -> (comment prefix, parts parser); sec_render draws the map, sec_check detects drift. A tracked type in
# neither dict: lint HEADER-TYPE. Skips say why a map does not help there.
SEC_GEN = {'.py': ('#', sec_parts_py), '.js': ('//', sec_parts_js), '.mjs': ('//', sec_parts_js), '.md': ('', sec_parts_md)}   # ref-ok: spec module is tracked
SEC_SKIP = {'.json': 'data, no comments: Grep the key (a registry reader loads one entry)', '.yml': 'CI config under SEC_LINES',
            '.ini': 'test config under SEC_LINES', '': 'plumbing (LICENSE, dotfiles, .githooks/*): PLUMBING-CAP keeps it short'}

def sec_marks(lines, ext):
    """[(start, end, name)] of a file's parts by its type's parser."""
    return SEC_GEN[ext][1](lines)

def sec_parse(lines):
    """(first, last index, prefix, [(start, name)], tail) of the map; a continuation line ends the previous with ' ·' or starts with L<n>."""
    for i, l in enumerate(lines[:40]):
        m = re.match(r'((?:#|//)?\s*)Sections:(.*)$', l)
        if not m:
            continue
        pre, body, j = m.group(1), m.group(2), i
        def strip(s):
            return s[len(pre):] if s.startswith(pre) else s
        while j + 1 < len(lines) and (body.rstrip().endswith('·') or re.match(r'\s*L\d+(?:-\d+)? \S', strip(lines[j + 1]))):
            j += 1
            body += ' ' + strip(lines[j]).strip()
        tail = (q.group(0) if (q := re.search(r'\s*("""|\'\'\'|#>)\s*$', body)) else '')   # a docstring / comment closer on the map line stays (retro tidy-3)
        ents = [x.strip() for x in re.split(r'·|\s(?=L\d+(?:-\d+)? )', body[:len(body) - len(tail)]) if x.strip()]
        return i, j, pre, [(int(e.group(1)), e.group(2)) if (e := re.match(r'L(\d+)(?:-\d+)? (.+)$', x)) else (0, x) for x in ents], tail
    return None

def sec_insert(f, ext, lines):
    """lines with an empty `Sections:` placeholder where the fixer writes a new map, or None: a doc under its title (front matter:
    none); a script in its module docstring before the closer, else after its leading comment lines."""
    if ext == '.md':
        if lines[0] == '---':   # front matter: a map line would break it
            return None
        at = 1 if lines[0].startswith('# ') else 0
        return lines[:at] + ['Sections:'] + ([''] if lines[at:at + 1] != [''] else []) + lines[at:]
    doc = None
    if ext == '.py':
        with contextlib.suppress(SyntaxError, ValueError):
            body = ast.parse('\n'.join(lines)).body
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant) and isinstance(body[0].value.value, str):
                doc = body[0].end_lineno - 1
    q, close = (lines[doc].rstrip()[-3:], lines[doc].rstrip()[:-3]) if doc is not None else ('', '')
    if doc is not None and doc <= 37 and q in ('"""', "'''"):   # else: a comment map above the code
        if close.strip():   # text before the closer stays on its line
            return lines[:doc] + [close, '', 'Sections:' + q] + lines[doc + 1:]
        return lines[:doc] + ([''] if lines[doc - 1].strip() else []) + ['Sections:' + q] + lines[doc + 1:]
    cm = SEC_GEN[ext][0]
    at = next((n for n, l in enumerate(lines) if not (l.startswith(cm) or l.startswith('#!'))), len(lines))
    return None if at > 38 else lines[:at] + [cm + ' Sections:'] + lines[at:]

def sec_render(pre, ents, tail=''):
    """The Sections: block of [(start, end, name)]: `L<start>-<end> <name>` (a one-line part: `L<start>`), wrapped at SEC_WIDTH."""
    out = [pre + 'Sections:']
    for n, (ln, end, name) in enumerate(ents):
        item = (f'L{ln}-{end} {name}' if end and end > ln else f'L{ln} {name}') + (' ·' if n + 1 < len(ents) else '')
        if len(out[-1]) + 1 + len(item) > SEC_WIDTH and out[-1] != out[0][:len(pre) + 9]:
            out.append(pre + '  ' + item)
        else:
            out[-1] += ' ' + item
    out[-1] += tail
    return out

def sec_verbs(ext, lines):
    """[(verb, its dispatch code, line)]: COMMANDS or `cmd == '<verb>':` arms (py)."""
    arms = []
    if ext == '.py':
        for i, l in enumerate(lines):
            if l.startswith('COMMANDS = {'):
                return [(v, h, i + 1) for v, h in re.findall(r"'([\w-]+)': (\w+)", l)]
        arms = [(i, m.group(1)) for i, l in enumerate(lines) if (m := re.match(r"\s+(?:el)?if cmd == '([\w-]+)':", l))]
    return [(v, '\n'.join(lines[i:arms[n + 1][0] if n + 1 < len(arms) else len(lines)]), i + 1) for n, (i, v) in enumerate(arms) if v]

def sec_check(f, text):
    """([(code, where, problem)], text with a current map or None) of one script or doc: lint SECTION-MAP, SECTION-UNMAPPED."""
    ext = osp.splitext(f)[1].lower()
    if text.startswith(BOM := chr(0xFEFF)):   # BOM: maps and ast work on the text after it; the fix keeps it first
        probs, fixed = sec_check(f, text[1:])
        return probs, fixed and BOM + fixed
    nl, doc = '\r\n' if '\r\n' in text else '\n', ext == '.md'
    if ext not in SEC_GEN:
        return [], None
    lines = [x.rstrip('\r') for x in text.split('\n')]   # mixed endings: read like lint, written with the main one
    mp = sec_parse(lines)
    if not mp and len(lines) - (lines[-1] == '') < SEC_LINES:
        return [], None
    marks = sec_marks(lines, ext)
    if doc and not mp and len(marks) < SEC_MD_MIN:
        return [], None
    if not marks:
        return [('SECTION-MAP', f, '"Sections:" line but no `#` / `##` headings: drop the line' if doc else
                 f'no section markers or top-level functions: a `{SEC_GEN[ext][0]} ---- <name>: <what>` line opens each part (kit-admin.md "Shapes")')], None
    if not doc and len(marks) > SEC_DEFS_MAX and not sec_own(lines, ext):
        return [('SECTION-MAP', f, f'{len(marks)} top-level functions (> {SEC_DEFS_MAX}): group them with `{SEC_GEN[ext][0]} ---- <name>: <what>` markers (kit-admin.md "Shapes")')], None
    if not mp:   # the fixer writes it (a doc: under the title, a blank line before the text; a script: in its header)
        placed = sec_insert(f, ext, lines)
        if placed is None:
            return ([] if doc else [('SECTION-MAP', f, 'no "Sections:" line in the first 40 lines and no header to hold one: add a docstring / top comment')]), None
        inner, fixed = sec_check(f, nl.join(placed))
        return ([('SECTION-MAP', f, 'no "Sections:" line -> kitbag.py sections --fix')] if fixed else inner), fixed
    i, j, pre, have, tail = mp
    dup = [(ln, nm) for n, (ln, _, nm) in enumerate(marks) if nm in [x for _, _, x in marks[:n]]]
    if dup:
        return [('SECTION-MAP', f'{f}:{ln}', f'section name "{nm}" repeats: rename one marker') for ln, nm in dup], None
    at, named = {nm: ln for ln, nm in have}, {nm for _, _, nm in marks}
    probs = [('SECTION-UNMAPPED', f'{f}:{ln}', f'section "{nm}" is missing from the Sections: map -> kitbag.py sections --fix')
             for ln, _, nm in marks if nm not in at]
    probs += [('SECTION-MAP', f, f'L{at[nm]} {nm} is off: it starts at L{ln} -> kitbag.py sections --fix')
              for ln, _, nm in marks if nm in at and at[nm] != ln]
    probs += [('SECTION-MAP', f, f'map entry "{(f"L{ln} " if ln else "") + nm}" has no part -> kitbag.py sections --fix')
              for ln, nm in have if nm not in named]
    rows = n = j - i + 1
    def moved(x):
        return x + rows - n if x > j + 1 else x
    for _ in range(4):   # the map's own length shifts every line below it
        want = sec_render(pre, [(moved(s), moved(e), nm) for s, e, nm in marks], tail)
        if len(want) == rows:
            break
        rows = len(want)
    legacy = sec_render(pre, [(s, 0, nm) for s, _, nm in marks], tail)   # a start-only map (before end lines): valid; --fix and pre-commit upgrade it
    if want != lines[i:j + 1] and legacy != lines[i:j + 1] and not probs:
        probs.append(('SECTION-MAP', f, 'the map differs from its parts (end lines, order, wrapping) -> kitbag.py sections --fix'))
    fns = {}
    for ln, l in enumerate([] if doc else lines, 1):
        if m := re.match(SEC_FN.get(ext, SEC_FN['.js']), l):
            fns.setdefault(next(g for g in m.groups() if g), ln)
    probs += [('SECTION-UNMAPPED', f'{f}:{ln}', f'{nm} sits before the first section marker: move it into a section or add a marker above it')
              for nm, ln in fns.items() if ln < marks[0][0]]
    for verb, body, ln in sec_verbs(ext, lines):
        if not SEC_INDIRECT.search(body) and not any(re.search(r'(?<![\w-])' + re.escape(fn) + r'(?![\w-])', body) for fn in fns):
            probs.append(('SECTION-UNMAPPED', f'{f}:{ln}', f'verb "{verb}" calls no function of this file: give it a handler in a section'))
    return probs, (nl.join(lines[:i] + want + lines[j + 1:]) if want != lines[i:j + 1] else None)

def sec_sizes(f, text):
    """[(line, name, lines)] of each section over SEC_BIG lines (audit WARN SECTION-BIG)."""
    ext = osp.splitext(f)[1].lower()
    return [(s, nm, e - s + 1) for s, e, nm in (sec_marks(text.split('\n'), ext) if ext in SEC_GEN else []) if e - s + 1 > SEC_BIG]

def sec_main_as_is(kit):
    """Tracked files of a kit worktree its branch leaves as origin/main holds them (no diff, staged or not); empty set off a worktree
    or without origin/main."""
    if not osp.isfile(osp.join(kit, '.git')):
        return set()
    g = ['git', '-C', kit, '-c', 'core.quotepath=false']
    rc, out, _ = run(g + ['diff', '--name-only', 'origin/main...HEAD'])   # the branch's commits, never what only main changed
    rc2, wd, _ = run(g + ['diff', '--name-only', 'HEAD']) if not rc else (1, '', '')
    rc3, tracked, _ = run(g + ['ls-files']) if not (rc or rc2) else (1, '', '')
    return set() if rc or rc2 or rc3 else set(tracked.splitlines()) - set(out.splitlines()) - set(wd.splitlines())


def cmd_sections(a):
    """kitbag.py sections [--fix] [<file> ...]: the Sections: map of each file (default: every counted file with a SEC_GEN generator); --fix rewrites it."""
    flags, rest = parse_opts(a)
    left = 0
    keep = sec_main_as_is(KIT_DIR) if '--fix' in flags and not rest else set()
    if keep:   # tidy-23: a fresh worktree rewrote 11 files the branch never touched
        print(f'kitbag sections: {len(keep)} file(s) the branch did not change left as main holds them (name a file to fix it)')
    for p in [osp.abspath(x) for x in rest] or [osp.join(KIT_DIR, f) for f in sec_files(counted_files(KIT_DIR)) if f not in keep]:
        rel = (osp.relpath(p, KIT_DIR) if osp.splitdrive(p)[0].lower() == osp.splitdrive(KIT_DIR)[0].lower() else p).replace('\\', '/')
        if not sec_files([rel]):
            continue
        if not osp.isfile(p):
            print(f'kitbag sections: no such file {p}', file=sys.stderr)
            left += 1
            continue
        text = read(p, raw=True)
        probs, fixed = sec_check(rel, text)
        if fixed and '--fix' in flags:
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(fixed)
            print(f'fixed {rel}')
            probs = sec_check(rel, fixed)[0]
        for c, w, m in probs:
            print(f'{c:16} {w}: {m}')
        left += len(probs)
    return 1 if left else 0

# ---- budget: start tokens per role vs budget.instructions.start; repo and tests totals as INFO
def budget_modes(k, flags):
    """kitbag.py budget --modes: start tokens per role x work mode, the mode-only share, the delta against a saved --json (--compare)."""
    from _kit import notes
    tok = lambda s: (len(s.encode('utf-8')) + 3) // 4
    rows = {m: {**{r: a + o for r, a, o in phase_rows(k, ov) + start_rows(k, ov)},
                'main': tok(notes.start_context(k.texts.get('ROUTER.md', ''), notes.agent_roles('', k.dir), k.dir, ov))}   # health's context, no status
            for m, ov in [('default', None)] + list(mode_overlays(k).items())}
    old, err = load_json(flags['--compare']) if isinstance(flags.get('--compare'), str) else ({}, None)
    if err or not isinstance(old, dict):
        print(f"kitbag budget: --compare {flags['--compare']}: {err or 'not a JSON object'}", file=sys.stderr)
        return 2
    for m, per in rows.items():
        print(f'mode {m}: ' + ' · '.join(f'{r} {t}' + (f' ({t - old[m][r]:+d})' if isinstance((old.get(m) or {}).get(r), int) else '')
                                     + (f' [mode-only {t - rows["default"][r]:+d}]' if m != 'default' and t != rows['default'][r] else '') for r, t in per.items()))
    start_cap = instr_cap(k.dir, 'start')
    over = sorted({f'{r} in {m}' for m, per in rows.items() for r, t in per.items() if t > start_cap})
    print(f'INFO not in a start row: the agent-type listing ~{sum(tok(frontmatter(k.texts.get(f, "")).get("description", "")) for f in k.files if re.match(r"agents/[^/]+[.]md$", f))} '
          f'tokens (roles with the Agent tool) · main = the main session\'s health context (bound rules + ROUTER.md; + status lines, '
          f'all within {notes.START_TARGET} chars)')
    if isinstance(flags.get('--json'), str):
        from _kit import jsonio
        jsonio.write_atomic(flags['--json'], json.dumps(rows, indent=1) + '\n')
        print(f"saved {flags['--json']}")
    print(f"OVER {start_cap}: {', '.join(over)}" if over else f'every role x mode fits {start_cap}')
    return 1 if over else 0

def caps_replace(text, caps):
    """text with its "caps" object span replaced by caps on one line (layout and line ends kept); '' when it has none."""
    at = re.search(r'"caps":\s*(?=\{)', text)
    try:
        end = json.JSONDecoder().raw_decode(text, at.end())[1] if at else -1   # a brace in a _why or a 2nd nested map still ends right
    except ValueError:
        return ''
    return text[:at.start()] + '"caps": ' + json.dumps(caps, ensure_ascii=False, separators=(', ', ': ')) + text[end:] if end > 0 else ''

def cmd_budget(a):
    """kitbag.py budget [show] [--modes [--json <out>] [--compare <saved json>]]: start tokens per role (always-loaded + own) vs budget.instructions.start,
    then INFO lines: repo and tests totals; --modes: per role x work mode (a note's `when`), the delta against a saved run;
    --accept "<why>": the kit-file start tokens per role become the START-GROWTH baseline (_manifest.caps.start, a kit worktree)."""
    flags, rest = parse_opts(a, {'--json', '--compare', '--accept'})
    if rest and rest[0] != 'show':
        print(cmd_budget.__doc__, file=sys.stderr)
        return 2
    k = load(KIT_DIR)
    if '--accept' in flags:
        if not str(flags['--accept']).strip() or osp.normcase(osp.abspath(main_clone(KIT_DIR))) == osp.normcase(osp.abspath(KIT_DIR)):
            print('kitbag budget --accept "<why>": a reason, in a kit worktree (the live clone is read-only)', file=sys.stderr)
            return 2
        rows, ex = start_kit_rows(k), osp.join(KIT_DIR, 'kitlib', 'crafty', 'kit.example.json')
        caps = {**(manifest(KIT_DIR).get('caps') or {}), 'start': {'_why': flags['--accept'], **rows}}
        new_text = caps_replace(read(ex), caps)
        if not new_text:
            print(f'kitbag budget --accept: no "caps" object in {ex}: nothing written', file=sys.stderr)
            return 1
        with open(ex, 'w', encoding='utf-8', newline='') as fh:
            fh.write(new_text)
        print(f'START-GROWTH baseline: {len(rows)} role(s), why: {flags["--accept"]}')
        return 0
    if ('--json' in flags or '--compare' in flags) and '--modes' not in flags:
        print('kitbag budget: --json / --compare need --modes', file=sys.stderr)
        return 2
    if '--modes' in flags:
        return budget_modes(k, flags)
    sizes = {f: size_tokens(KIT_DIR, f) for f in counted_files(KIT_DIR)}
    reads, start_cap = {r: t for r, t, _ in read_rows(k, sizes)}, instr_cap(KIT_DIR, 'start')
    for role, always, own in phase_rows(k):
        print(f'{role:10} start {always + own:6} of {start_cap} (always-loaded {always} + own {own}: phase lessons, entry docs)')
    for role, always, own in start_rows(k):
        print(f'{role:8} start {always + own:6} of {start_cap} (always-loaded {always} + own {own}) · with every read {reads.get(role, 0)} of {instr_target(KIT_DIR)} (live max {instr_cap(KIT_DIR)})')
    loc_skills, loc_rules = start_local(k)
    print(f'INFO always-loaded counts this machine\'s local-only files: skill descriptions {loc_skills} · rules/*.local.md + rules/org {loc_rules} tokens')
    print(f'INFO standing rules ({STANDING_MD}) {start_standing(k)} tokens: every session loads them; never cut (owner); in each role\'s start')
    total, tests = split_total(sizes)
    print(f'INFO repo total {total} tokens · tests {tests} (no cap: agents load per role, then through pointers)')
    return 0

# ---- migrate: one-time cleanup of the retired local-install path (2026-11-14); .githooks/post-merge runs it after a pull
BLOCK_LINE = re.compile(r'^# kitbag (\w+) (\S+)$')   # `# kitbag <marker> <part>` ... `# kitbag <marker> end` blocks in .git/info/exclude

def retire_ports(kit):
    """One-time (owner 2026-11-27: Claude Code only): the workspace copies the retired port deploy wrote, by its manifest
    <state>/ports-deployed.json: a file whose sha256 still matches goes, an edited one is kept and named; then its skill
    links, the emptied folders and the manifest. [what it did]."""
    import hashlib
    pm, out = osp.join(kit, '.state', 'ports-deployed.json'), []
    if osp.basename(osp.normpath(kit)) != '.claude' or not osp.isfile(pm):
        return out
    ws = osp.dirname(osp.normpath(osp.abspath(kit)))
    files = (load_json(pm)[0] or {}).get('files') or {}
    tops = sorted({r.split('/')[0] for r in files if '/' in r and r.startswith('.')} | {'.agents'})   # the port folders it wrote
    for rel, sha in sorted(files.items()):
        p = osp.normpath(osp.join(ws, rel))
        if osp.commonpath([ws, p]) != ws or not osp.isfile(p):
            continue
        with open(p, 'rb') as fh:
            same = hashlib.sha256(fh.read()).hexdigest() == sha
        if same:
            os.remove(p)
            out.append(f'<workspace>/{rel}: removed (retired port)')
        else:
            out.append(f'<workspace>/{rel}: kept (edited since the deploy): delete it by hand')
    sk = osp.join(ws, '.agents', 'skills')
    for n in (os.listdir(sk) if osp.isdir(sk) else []):
        q = osp.join(sk, n)
        if osp.islink(q) or osp.realpath(q) != osp.abspath(q):   # a link or junction only: never the skill it points to
            os.rmdir(q) if os.name == 'nt' else os.unlink(q)
    for top in tops:
        for r, _, _ in sorted(os.walk(osp.join(ws, top)), key=lambda x: -len(x[0])):
            with contextlib.suppress(OSError):
                os.rmdir(r)
    os.remove(pm)
    return out + ['ports-deployed.json: removed']

def stamp_standing_rules(kit):
    """Standing rules approved before they were keyed to a person: this kit's person (owner 2026-12-01: never a teammate's kit)."""
    p = kit_path('standing-rules')
    d = state_read(p) or {}
    rules = d.get('rules') or []
    todo = [r for r in rules if isinstance(r, dict) and not r.get('person')]
    if not todo:
        return []
    from bossy.lib.outcomes import person_id   # O9: the id rule checks read (a kit.local-only owner stamped another id)
    me = person_id()
    for r in todo:
        r['person'] = me
    state_write(p, {'rules': rules})
    return [f'standing rules: {len(todo)} keyed to this kit\'s person']

SPLIT_INSTALLS = (('skills/pokey/node_modules', 'kitlib/pokey/node_modules'), ('skills/pokey/package-lock.json', 'kitlib/pokey/package-lock.json'))

def move_split_installs(kit):
    """The skill split (code -> kitlib/): untracked installs follow their package.json; a held folder (Windows lock) waits for the next run."""
    done = []
    for old, new in SPLIT_INSTALLS:
        src, dst = osp.join(kit, *old.split('/')), osp.join(kit, *new.split('/'))
        if osp.lexists(src) and not osp.lexists(dst) and osp.isdir(osp.dirname(dst)):
            try:
                os.replace(src, dst)
                done.append(f'{old} -> {new}')
            except OSError as e:
                print(f'kitbag migrate: {old} not moved ({e.strerror}): runs again after the next pull', file=sys.stderr)
    return done

def cmd_migrate(a):
    """kitbag.py migrate: drops the retired install blocks from .git/info/exclude (shared by every worktree), deletes the
    files they listed that git no longer tracks (never a kit.local.json localOnly path), the install-use stamps
    (<state>/extras-used) and this kit's kit.local.json key named after the blocks' marker; the retired port copies
    (retire_ports). Idempotent; silent when done."""
    kit, done = KIT_DIR, []
    done += move_split_installs(kit)
    done += retire_ports(kit)
    done += stamp_standing_rules(kit)
    rc, ex, _ = git(kit, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude', timeout=20)   # param-ok: hang bound
    lines = read(ex).split('\n') if rc == 0 and ex and osp.isfile(ex) else []
    keep, listed, markers, inside = [], [], set(), False
    for line in lines:
        m = BLOCK_LINE.match(line.strip())
        if m:
            markers.add(m.group(1))
            inside = m.group(2) != 'end'
            continue
        if inside and line.strip():
            listed.append(line.strip().lstrip('/'))
            continue
        inside = False
        keep.append(line)
    cfg_path = osp.join(kit, 'skills', 'crafty', 'kit.local.json')
    cfg, cfg_err = load_json(cfg_path) if osp.isfile(cfg_path) else ({}, None)
    rc_ls, ls, _ = git(kit, 'ls-files')
    if listed and (rc_ls or not ls.strip() or cfg_err or not isinstance(cfg, dict)):   # never guess what is tracked or local-only
        print('kitbag migrate: git ls-files or kit.local.json unreadable: nothing changed (run it again)', file=sys.stderr)
        return 1
    cfg = cfg if isinstance(cfg, dict) else {}
    local = [str(p).replace('\\', '/').strip('/') for p in (cfg.get('localOnly') or [])]
    now, root = set(ls.split('\n')), osp.abspath(kit)
    for rel in sorted(set(listed)):
        path = osp.abspath(osp.join(kit, rel))
        if rel in now or any(rel == p or rel.startswith(p + '/') or fnmatch.fnmatch(rel, p) for p in local) or \
           osp.commonpath([root, path]) != root or not osp.isfile(path):
            continue
        os.remove(osp.join(kit, rel))
        d = osp.dirname(osp.join(kit, rel))
        while osp.normcase(d) != osp.normcase(kit) and osp.isdir(d) and not os.listdir(d):
            os.rmdir(d)
            d = osp.dirname(d)
        done.append(f'{rel}: removed (no longer part of the kit)')
    stamps = osp.join(kit, MAP.get('stateDir', '.state'), 'extras-used')
    if osp.isdir(stamps):
        shutil.rmtree(stamps, ignore_errors=True)
        done.append(f'{osp.relpath(stamps, kit)}: removed')
    keys = [k for k in (x[:-1] + 'ies' if x.endswith('y') else x + 's' for x in sorted(markers)) if k in cfg]   # the list named after a marker
    if keys:
        text = read(cfg_path)
        indent = len(re.search(r'\n( *)"', text).group(1)) if re.search(r'\n( *)"', text) else 2
        for key in keys:
            cfg.pop(key)
            done.append(f'skills/crafty/kit.local.json: key "{key}" removed')
        with open(cfg_path + '.tmp', 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps(cfg, indent=indent, ensure_ascii=False) + '\n')
        os.replace(cfg_path + '.tmp', cfg_path)
    if markers:   # last: a failed step above leaves the blocks for the next run
        with open(ex + '.tmp', 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('\n'.join(keep).rstrip('\n') + '\n')
        os.replace(ex + '.tmp', ex)
        done.insert(0, f'.git/info/exclude: {len(listed)} install line(s) dropped')
    if osp.isfile(cfg_path):
        bad, added = migrate_config(cfg_path)
        if bad:
            print(f'kitbag migrate: {bad}: configVersion unchanged (run it again)', file=sys.stderr)
            return 1
        done += [f'skills/crafty/kit.local.json: "{k}" set to the pre-{CONFIG_VERSION} default' for k in added]
    for fname in ('kit.local.json', PERSONAL_JSON):
        p = local_config_path(kit, fname)
        done += [f'{fname}: "{o}" renamed to "{n}"' for o, n in (rename_keys(p) if p and osp.isfile(p) else [])]
    for x in done:
        print(f'kitbag migrate: {x}')
    return 0

# Changed defaults: a kit.local.json older than a version gets, once, the value that reproduced the old default for each key it
# does not set; a new one (setup -WriteLocal: kit.example.json) starts at CONFIG_VERSION. Only kit-shaped rows ship here; an org's
# own old values (hosts, branch names, stack, tracker patterns) go in the git-ignored LEGACY_LOCAL next to kit.local.json.
CONFIG_VERSION = 5
# legacy-defaults:start
LEGACY_DEFAULTS = {   # version -> {dotted key -> the default before it} (skills/crafty/references/configuration.md has today's)
    2: {
        'process.gates': {'promote': 'builtin:testingDocs', 'merge': 'builtin:testingDocs', 'finish': 'builtin:testingDocs', 'mrBody': 'builtin:testingDocs', 'bugFix': 'builtin:reproRow'},
        'mr.footer': '\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)',
        'deploy.ssh.manager': 'systemd',
        'deploy.ssh.sudo': True,
        'api.tokenFields': ['access_token'],
        'localEnv.defaultService': 'api',
        'localEnv.defaults.db.cascadeGuard': True,
    },
    3: {
        'tests.fallbackRunner': 'spec',
        'build.mavenOffline': True,
    },
    4: {
        'budget.agentCap.devy': 0,
    },
    5: {   # owner 2026-12-02: cloud handoff 400k for every role
        'budget.agentCap.default': 0,
        'budget.agentCap.devy': 200000,
    },
}
# legacy-defaults:end
LEGACY_LOCAL = 'migrate.legacy.local.json'   # {"<version>": {"<dotted key>": value}}: merged over LEGACY_DEFAULTS

def legacy_rows(path, since):
    """[(dotted, value)] of every version above `since`: LEGACY_DEFAULTS, then the org's LEGACY_LOCAL beside `path` (error, rows)."""
    rows = {}
    extra, err = load_json(osp.join(osp.dirname(path), LEGACY_LOCAL)) if osp.isfile(osp.join(osp.dirname(path), LEGACY_LOCAL)) else ({}, None)
    if err or not isinstance(extra, dict):
        return f'{LEGACY_LOCAL} unreadable', []
    for ver in sorted({int(v) for v in list(LEGACY_DEFAULTS) + [x for x in extra if str(x).isdigit()]}):
        if since < ver <= CONFIG_VERSION:
            for k, v in {**(LEGACY_DEFAULTS.get(ver) or {}), **(extra.get(str(ver)) if isinstance(extra.get(str(ver)), dict) else {})}.items():
                rows.setdefault(k, v)   # a key two versions changed: the oldest default is the file's
    return None, list(rows.items())

def rename_keys(path):
    """[(old, new)] moved in a layer file: a merged setting's old name (params.registry.json _renamed, step leaf aliases) -> its new one; a set new key wins."""
    from _kit import steps as kit_steps
    cfg, err = load_json(path)
    ren = {**kit_steps.renames(KIT_DIR), **((load_json(osp.join(KIT_DIR, PARAMS_JSON))[0] or {}).get('_renamed') or {})}
    if err or not isinstance(cfg, dict) or not ren:
        return []
    moved = []
    for old, new in ren.items():
        *op, ol = old.split('.')
        par = _dot(cfg, '.'.join(op)) if op else cfg
        *np_, nl = new.split('.')
        if not isinstance(par, dict) or ol not in par or not all(isinstance(_dot(cfg, '.'.join(np_[:i + 1])), (dict, type(None))) for i in range(len(np_))):
            continue   # nothing to move, or a scalar where the new key's object is due: left for SET-RENAMED
        if _dot(cfg, new) is not None and _dot(cfg, new) != par[ol]:
            continue   # both set, different: never dropped; SET-RENAMED stays
        v, cur = par.pop(ol), cfg
        for part in np_:
            cur = cur.setdefault(part, {})
        cur.setdefault(nl, v)
        for i in range(len(op), 0, -1):   # an emptied old section goes too
            up = _dot(cfg, '.'.join(op[:i - 1])) if i > 1 else cfg
            if isinstance(up, dict) and up.get(op[i - 1]) == {}:
                up.pop(op[i - 1])
        moved.append((old, new))
    for old, news in kit_steps.splits(KIT_DIR).items():   # one old key -> each leaf's mapped value (docs.testingDocs -> steps.docs.*)
        *op, ol = old.split('.')
        par = _dot(cfg, '.'.join(op)) if op else cfg
        if not isinstance(par, dict) or par.get(ol) is None:
            continue
        got = [(n, v) for n in news if _dot(cfg, n) is None and (v := kit_steps.split_value(n, par[ol], KIT_DIR)) is not None]
        if any(not isinstance(_dot(cfg, '.'.join(n.split('.')[:i + 1])), (dict, type(None))) for n, _ in got for i in range(n.count('.'))):
            continue   # a scalar where a leaf's object is due: left for SET-RENAMED
        par.pop(ol)
        for n, v in got:
            *np_, nl = n.split('.')
            cur = cfg
            for part in np_:
                cur = cur.setdefault(part, {})
            cur[nl] = v
        for i in range(len(op), 0, -1):
            up = _dot(cfg, '.'.join(op[:i - 1])) if i > 1 else cfg
            if isinstance(up, dict) and up.get(op[i - 1]) == {}:
                up.pop(op[i - 1])
        moved.append((old, ', '.join(f'{n}={json.dumps(v)}' for n, v in got) or 'the defaults'))
    if moved:
        text = read(path)
        indent = len(re.search(r'\n( *)"', text).group(1)) if re.search(r'\n( *)"', text) else 2
        with open(path + '.tmp', 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps(cfg, indent=indent, ensure_ascii=False) + '\n')
        os.replace(path + '.tmp', path)
    return moved

def migrate_config(path):
    """(error, [dotted keys added]): the legacy rows of each version above the file's configVersion; keys it sets win."""
    cfg, err = load_json(path)
    if err or not isinstance(cfg, dict):
        return f'{osp.basename(path)} unreadable', []
    since = int(cfg.get('configVersion') or 1)
    if since >= CONFIG_VERSION:
        return None, []
    err, rows = legacy_rows(path, since)
    if err:
        return err, []
    added = []
    for dotted, value in rows:
        if dotted.split('.')[0] in ('localEnv', 'masking') and 'localEnv' not in cfg:   # no local env: nothing used them
            continue
        cur, parts = cfg, dotted.split('.')
        for part in parts[:-1]:
            if not isinstance(cur.get(part), dict):
                if part in cur:   # a scalar where an object is due: the clone's own choice, left alone
                    cur = None
                    break
                cur[part] = {}
            cur = cur[part]
        if cur is None:
            continue
        if parts[-1] not in cur:
            cur[parts[-1]] = value
            added.append(dotted)
        elif isinstance(value, dict) and isinstance(cur[parts[-1]], dict) and dotted not in USER_MAPS:   # a partial object: its missing fields
            for k, v in value.items():
                if k not in cur[parts[-1]]:
                    cur[parts[-1]][k] = v
                    added.append(f'{dotted}.{k}')
    cfg['configVersion'] = CONFIG_VERSION
    text = read(path)
    indent = len(re.search(r'\n( *)"', text).group(1)) if re.search(r'\n( *)"', text) else 2
    with open(path + '.tmp', 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(json.dumps(cfg, indent=indent, ensure_ascii=False) + '\n')
    os.replace(path + '.tmp', path)
    return None, added

# ---- plugins: kitlib/bossy/kitbag_<name>.py modules register commands, audit verbs, args, and lint hooks
PLUGINS = {}      # command -> handler, from the plugins (kitlib/bossy/kitbag_<name>.py)
LINT_HOOKS = []   # (kit, problems, flags) -> None: adds problems
WARN_HOOKS = []   # (kit) -> [(code, where, msg)]: lint warnings, not counted

def config_values(cfg, dotted):
    """Every value at a dotted path; `*` walks every key or list item."""
    cur = [cfg]
    for part in dotted.split('.'):
        nxt = []
        for x in cur:
            if part == '*':
                nxt += list(x.values()) if isinstance(x, dict) else x if isinstance(x, list) else []
            elif isinstance(x, dict) and part in x:
                nxt.append(x[part])
        cur = nxt
    return cur

def local_config_path(kit, fname):
    """A local config file (kit.local.json, targets.local.json, swarm.config.json) in skills/*/: this kit's, else the main
    clone's (a worktree has no git-ignored files); None when there is none."""
    for base in (kit, None):
        base = base or main_clone(kit)   # only when kit has none
        for d in sorted(os.listdir(osp.join(base, 'skills'))) if osp.isdir(osp.join(base, 'skills')) else []:
            if osp.isfile(osp.join(base, 'skills', d, fname)):
                return osp.join(base, 'skills', d, fname)
    return None


def org_config(kit=KIT_DIR):
    """org/kit.org.json without the person-keyed settings; {} when there is no org layer."""
    p = osp.join(org_dir(kit), 'kit.org.json')
    oc = (load_json(p)[0] or {}) if osp.isfile(p) else {}
    for key in ORG_PERSONAL:
        *head, last = key.split('.')
        node = oc
        for h in head:
            node = node.get(h) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(last, None)
        if isinstance(oc.get('_locks'), dict):
            oc['_locks'].pop(key, None)
    return oc

def config_layers(kit):
    """[(layer, values)], last wins (_kit.config.resolve_config): org < user (kit.personal.local.json) < machine (kit.local.json)."""
    def raw(fname):
        p = local_config_path(kit, fname)
        v = (load_json(p)[0] or {}) if p else {}
        return v if isinstance(v, dict) else {}
    return [('org', org_config(kit)), ('user', raw(PERSONAL_JSON)), ('machine', raw('kit.local.json'))]

def resolve_config(layers):
    """The merged config; a key in the org's "_locks" {key: reason} keeps the org value."""
    eff = {}
    for _, vals in layers:
        eff = merge_config(eff, vals)
    org = dict(layers)['org']
    for key in (org.get('_locks') or {}):
        *head, last = key.split('.')
        node = eff
        for h in head:
            node = node.setdefault(h, {}) if isinstance(node.get(h), dict) or h not in node else {}
        val = cfg_at(org, key)
        if val is None:
            node.pop(last, None)
        else:
            node[last] = val
    return eff

MAP_MERGED = ('budget.prices',)   # maps whose reader merges the kit's map under the layers (_kit.config.setting with a dict default)


def settings_explain(key, kit=None):
    """kitbag.py settings explain <key>: each layer's value and the winner (kit default = kit.example.json, else its registry)."""
    kit = kit or KIT_DIR
    layers = config_layers(kit)
    ex = load_json(osp.join(kit, 'kitlib', 'crafty', 'kit.example.json'))[0] or {}
    kd = smp = cfg_at(ex, key)
    if kd is None or plugin('settings')._sample(ex, key, kd):   # a sample: the default lives in params / steps registry, or there is none
        ps = ((load_json(osp.join(kit, PARAMS_JSON))[0] or {}).get('params') or {}).get(key)
        kd = (((load_json(osp.join(kit, STEPS_JSON))[0] or {}).get('steps') or {}).get(key) or {}).get('default') if ps is None else plugin('settings')._num(param_spec(ps).get('default'))
    org = dict(layers)['org']
    lock = (org.get('_locks') or {}).get(key)
    rows = [('kit', kd)] + [(n, cfg_at(v, key)) for n, v in layers]
    won = 'org (locked)' if lock is not None and cfg_at(org, key) is not None else next((n for n, v in reversed(rows) if v is not None), 'none')
    if won in ('kit', 'none') and key in ((load_json(osp.join(kit, PARAMS_JSON))[0] or {}).get('params') or {}):   # a learned key: what Get-KitParam reads
        lv, lw = plugin('settings')._learned_now(key, kd, load_json(kit_path('param-state', kit=kit))[0] or {}, str(cfg_at(resolve_config(layers), 'params.learning') or 'on') == 'on')
        if lw != 'default':
            rows, won, kd = rows + [(lw, lv)], lw, lv
    val = kd if won in ('kit', 'learned', 'pinned') else cfg_at(resolve_config(layers), key)
    if key in MAP_MERGED and isinstance(kd, dict) and isinstance(val, dict) and won not in ('kit', 'learned', 'pinned'):   # its reader passes the kit map as default
        val, won = merge_config(kd, val), f'{won} (merged over kit)'
    return {'key': key, 'layers': [{'layer': n, 'value': v} for n, v in rows], 'winner': won, 'locked': lock,
            'value': val,
            'example': smp if smp is not None and plugin('settings')._sample(ex, key, smp) else None}

def local_config(kit, fname):
    """Read local JSON override file (e.g. kit.local.json) resolving worktree fallback to main clone."""
    if fname == 'kit.local.json':
        return resolve_config(config_layers(kit))
    p = local_config_path(kit, fname)
    return (load_json(p)[0] or {}) if p else {}

_PLUGIN_MODS = {}


def plugin(name):
    """A plugin module (kitbag_<name>.py) with this module's names, loaded once: devtools.py renders through plugin('docs')."""
    if name not in _PLUGIN_MODS:
        spec = importlib.util.spec_from_file_location(f'kitbag_{name}', osp.join(osp.dirname(osp.abspath(__file__)), f'kitbag_{name}.py'))
        mod = importlib.util.module_from_spec(spec)
        mod.__dict__.update({n: v for n, v in globals().items() if not n.startswith('__')})
        spec.loader.exec_module(mod)
        _PLUGIN_MODS[name] = mod
    return _PLUGIN_MODS[name]


def load_plugins():
    """Load the plugins (kitbag_<name>.py): each sees this module's names, adds COMMANDS, AUDIT_VERBS, ARGS and a lint_hook."""
    here = osp.dirname(osp.abspath(__file__))
    for fname in sorted(os.listdir(here)):
        if not re.match(r'kitbag_[\w-]+\.py$', fname):
            continue
        spec = importlib.util.spec_from_file_location(fname[:-3], osp.join(here, fname))
        mod = importlib.util.module_from_spec(spec)
        shared = {n: v for n, v in globals().items() if not n.startswith('__')}
        mod.__dict__.update(shared)
        try:
            spec.loader.exec_module(mod)
        except Exception as e:   # a broken plugin must not break lint (the commit gate)
            print(f'kitbag: plugin {fname} not loaded: {e}', file=sys.stderr)
            continue
        own = {n: v for n, v in vars(mod).items() if n not in shared or v is not shared[n]}   # what the plugin itself defines
        PLUGINS.update(own.get('COMMANDS', {}))
        AUDIT_VERBS.update(own.get('AUDIT_VERBS', {}))
        for cmd, (switches, valued, positional) in own.get('ARGS', {}).items():
            have = ARGS.get(cmd, (set(), set(), positional))
            ARGS[cmd] = (have[0] | switches, have[1] | valued, have[2])
        if 'lint_hook' in own:
            LINT_HOOKS.append(own['lint_hook'])
        if 'warn_hook' in own:
            WARN_HOOKS.append(own['warn_hook'])

# ---- state lint: every file of skills/bossy/references/state.md "Inventory" (the schema registry)
ISO_TIME = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$')
STATE_DOC = 'skills/bossy/references/state.md'

def last_line(path, size=65536):
    """Read final non-empty line from path using a bounded tail seek."""
    with open(path, 'rb') as fh:
        fh.seek(max(0, osp.getsize(path) - size))
        lines = [x for x in fh.read().decode('utf-8', 'replace').splitlines() if x.strip()]
    return lines[-1] if lines else ''

def state_schemas(kit=None):
    """{name: schema} from the STATE.md Inventory rows: | `name` | owner | `schema` | ..."""
    return dict(re.findall(r'(?m)^\| `([\w:-]+)` \|[^|\n]*\| `([^`]+)` \|', section(read(osp.join(kit or KIT_DIR, STATE_DOC)), 'Inventory') or ''))

ART_ROW = re.compile(r'(?m)^\| `([\w<>-]+)` \| ([^|\n]+) \| (`[^`]+`|—) \| (`[^`]+`|—) \|')

def artefacts(kit=None):
    """[(kind, writer, where glob, shape)] from STATE.md "Artefacts (drift guard)"; '' for —."""
    sec = section(read(osp.join(kit or KIT_DIR, STATE_DOC)), 'Artefacts (drift guard)') or ''
    un = lambda x: '' if x == '—' else x.strip('`').replace('\\|', '|')
    return [(kd, w.strip(), un(g), un(s)) for kd, w, g, s in ART_ROW.findall(sec)]

def artefact_lint(kit, scripts):
    """ARTEFACT: a Writing-standards kind without a row (a new free-text kind), a writer that is no kit script verb and no
    "free: <who> (<plan>)", a shape that is no `md <regex>` / `json <keys>` / `any`."""
    rows, out = artefacts(kit), []
    have = {r[0] for r in rows}
    out += [f'Writing-standards kind {kd} has no "Artefacts" row: name its writer (a renderer from a spec), never free text' for kd in writing_standards(kit)[0] if kd not in have]
    for kd, w, g, s in rows:
        names = re.findall(r'`([\w.]+\.(?:ps1|py|mjs|js))\b', w)
        if not names and not w.startswith('free: '):
            out.append(f'{kd}: writer {w!r}: a backticked kit script verb or "free: <who> (<plan>)"')
        out += [f'{kd}: writer {n} is no kit script' for n in names if n not in scripts]
        try:
            if s and s != 'any' and not (s.startswith('json ') or (s.startswith(('md ', 'todo ')) and re.compile(s.partition(' ')[2]))):
                out.append(f'{kd}: shape {s!r}: md|todo <first-line regex> | json <keys> | any')
        except re.error as e:
            out.append(f'{kd}: shape regex {s.partition(" ")[2]!r}: {e}')
    return out

def shape_ok(shape, f):
    """A file vs an Artefacts shape: md = first line matches, json = an object with those keys."""
    if not shape or shape == 'any':
        return True
    if shape.startswith('json '):
        o = state_read(f)
        return isinstance(o, dict) and all(k in o for k in shape[5:].split())
    try:
        with open(f, encoding='utf-8-sig', errors='replace') as fh:
            lines = [ln.strip() for ln in fh if ln.strip()]
    except OSError:
        return False
    kind, _, rx = shape.partition(' ')   # todo: + every checkbox line is a TODO_ITEM
    return bool(lines and re.search(rx, lines[0])) and (kind != 'todo' or all(TODO_ITEM.match(x) for x in lines if x.startswith('- [')))

TODO_ITEM = re.compile(r'^- \[[ x]\] [\w.-]+ · [^·\n]+ · \S[^\n]*$')   # - [ ] <code> · <desc> · <ref>

def todo_cmd(a):
    """state todo add <file> <code> "<desc>" <ref> | done <file> <code> [<ref>] | lint <file>: a kitty to-do list; a bare name:
    <runtime>/work/agents/kitty/."""
    if len(a) < 2 or a[0] not in ('add', 'done', 'lint'):
        print(todo_cmd.__doc__, file=sys.stderr)
        return 2
    verb, f = a[0], a[1]
    if not re.search(r'[\\/]', f):
        f = osp.join(runtime_dir(), 'work', 'agents', 'kitty', f)
        f = f + '.md' if not osp.splitext(f)[1] and osp.isfile(f + '.md') else f   # kit-full-audit names kit-full-audit.md
        os.makedirs(osp.dirname(f), exist_ok=True)
    lines = read(f).replace('\r\n', '\n').split('\n') if osp.isfile(f) else ['# Kit to-do', '', '']
    if verb == 'lint':
        bad = [x for x in lines if x.startswith('- [') and not TODO_ITEM.match(x)]
        for x in bad:
            print(f'TODO-SHAPE {x[:100]} (want "- [ ] <code> · <desc> · <ref>")')
        return 1 if bad else 0
    code = a[2] if len(a) > 2 else ''
    at = next((i for i, x in enumerate(lines) if re.match(rf'^- \[[ x]\] {re.escape(code)} · ', x)), None)
    if verb == 'add':
        why = ('missing ' + ', '.join(['code', 'desc', 'ref'][len(a) - 2:]) if len(a) < 5 else 'desc holds a ·' if '·' in a[3]
               else f'code {code} is already in {f}' if at is not None else '')
        if why:   # name the slip and show a filled line: agents guessed the shape 3x
            raise SystemExit(f'state todo add: {why}; usage: state todo add <file> <code> "<desc, no ·>" <ref> (task, commit, file:line)\n'
                             '  e.g. kitbag.py state todo add todo.md L1 "lint skips unmerged entries" kitbag.py:812')
        lines.insert(len(lines) - (1 if lines[-1] == '' else 0), f'- [ ] {code} · {a[3]} · {a[4]}')
    elif at is None:
        raise SystemExit(f'state todo done: no item {code} in {f}')
    else:
        x = '- [x]' + lines[at][5:]
        lines[at] = x.rsplit(' · ', 1)[0] + f' · {a[3]}' if len(a) > 3 else x
    with open(f, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(lines).rstrip('\n') + '\n')
    print(f'{verb} {code}: {f}')
    return 0

def artefact_files(since_min=0):
    """Run files: a .md / .json no Artefacts / Inventory row lists = BAD; unlisted agent scratch and loose work/ files = WARN."""
    rt, now, out = runtime_dir(), time.time(), []
    rows = [(g, s) for _, _, g, s in artefacts() if g]
    for n, spec in state_schemas().items():   # Inventory dirs: their own files
        m = re.match(r'dir(?:=(\S+))?\s', spec)
        if m and n in MAP['runtime'] and MAP['runtime'][n].startswith('work/'):
            rows.append((MAP['runtime'][n] + (m.group(1) or '*.json'), 'any'))
    pats = ('work/*', 'work/docs/*', 'work/briefs/*', 'work/waves/*', 'work/qa-runs/*/*', 'work/agents/*/*')
    for pat in pats:
        for f in Path(rt).glob(pat):
            if not f.is_file() or (since_min and now - f.stat().st_mtime > since_min * 60) or (pat == 'work/agents/*/*' and f.name == 'notes.md'):
                continue
            rel = f.relative_to(rt).as_posix()
            if pat == 'work/*':
                out.append(('WARN', 'artefacts', rel, 'loose file in work/: an agent\'s files go where crafty.py dir -Agent <id> says'))
                continue
            hits = [(g, s) for g, s in rows if fnmatch.fnmatch(rel, g)]
            top = max((len(g) for g, _ in hits), default=0)   # the most specific place decides (docs/*-ai.md before docs/*)
            if f.suffix not in ('.md', '.json') or any(len(g) == top and shape_ok(s, str(f)) for g, s in hits):
                continue
            # work/docs: kept copies (publish gates them) -> WARN
            out.append(('WARN' if pat in ('work/agents/*/*', 'work/docs/*') else 'BAD', 'artefacts', rel,
                        'unlisted shape: no STATE.md "Artefacts" row names its writer (render it from a spec, or add the row with its renderer)'))
    for f in Path(rt).glob('work/agents/**/notes.md'):   # a retired kind, at any depth
        if not since_min or now - f.stat().st_mtime <= since_min * 60:
            out.append(('WARN', 'artefacts', f.relative_to(rt).as_posix(), 'notes.md is retired: a durable fact -> kitbag.py note save; scratch -> crafty.py checkpoint -Notes'))
    return out

def state_lint(since_min=0):
    """[(level, name, file, problem)]: BAD = unreadable, wrong schemaVersion or a required key missing; WARN = no schemaVersion
    or a time without an offset. since_min: files written in the last N minutes."""
    out, now, schemas = [], time.time(), state_schemas()
    own = {osp.normcase(kit_path(n)) for n, s in schemas.items() if not s.startswith('dir') and (n in MAP['runtime'] or n in MAP['durable'])}   # own-row files are not their dir's
    for name, spec in schemas.items():
        m = re.match(r'(json|jsonl|text|dir)(?:=(\S+))?\s+v(\d+)(?::\s*(.*))?$', spec)
        base = name.split(':')[0]   # <_paths name>:<part> = another file kind in that folder (qa-runs:results)
        if not m or (base not in MAP['runtime'] and base not in MAP['durable']):
            out.append(('BAD', name, STATE_DOC, f'Inventory {name}: {spec!r} (want "<form> v<n>: <keys> [+ <allowed keys>]" for a _paths name)'))
            continue
        form, pat, ver = m.group(1), m.group(2) or '*.json', int(m.group(3))
        req, _, allow = (m.group(4) or '').partition(' + ')   # allowed: '' = any key
        req, allow = req.split(), set(allow.split()) | set(req.split()) | {'schemaVersion', 'updated', 'holder'}
        p = kit_path(base)
        for f in sorted(str(x) for x in Path(p).glob(pat)) if form == 'dir' else [p]:
            if not osp.isfile(f) or (since_min and now - osp.getmtime(f) > since_min * 60) or form == 'text' or (form == 'dir' and osp.normcase(f) in own):
                continue
            rel = osp.relpath(f, KIT_DIR)
            try:
                o = json.loads(last_line(f)) if form == 'jsonl' else None
            except ValueError:
                o = None
            o = o if form == 'jsonl' else state_read(f)
            if not isinstance(o, dict):
                out.append(('BAD', name, rel, 'unreadable (not one JSON object' + (' on its last line)' if form == 'jsonl' else ')')))
                continue
            extra = sorted(k for k in o if k not in allow) if _ else []
            if extra:   # a writer added keys the schema does not list: drift (supervise WATCH); jsonl: its last line
                out.append(('BAD', name, rel, f'drift: key(s) {", ".join(extra[:6])} not in the schema ({name}: {spec}): add them to STATE.md or fix the writer'))
            miss = [k for k in req if k not in o]
            if miss:
                out.append(('BAD', name, rel, f'missing {", ".join(miss)} ({name}: {spec})'))
            if ver and form != 'jsonl' and o.get('schemaVersion') not in (ver, ver - 1):   # readers accept n-1 (STATE.md)
                out.append(('WARN' if 'schemaVersion' not in o else 'BAD', name, rel, f'schemaVersion {o.get("schemaVersion")}, want {ver}'))
            t = o.get('updated') or o.get('at')
            if isinstance(t, str) and t and not ISO_TIME.match(t):
                out.append(('WARN', name, rel, 'a time without an offset (ISO 8601 with offset: STATE.md)'))
    return out + artefact_files(since_min)

def cmd_state(a):
    """state lint ...: exit 1 on a BAD file."""
    flags, rest = parse_opts(a, ('--since',))
    if rest[:1] == ['todo']:
        return todo_cmd(rest[1:])
    if rest[:1] == ['writers']:   # the drift guard's registry: every agent-written kind and its writer
        rows = artefacts()
        for kd, w, g, s in rows:
            print(f'{kd:18} {w}' + (f'  [{g} {s}]' if g else ''))
        print(f'{len(rows)} kinds, {sum(w.startswith("free: ") for _, w, _, _ in rows)} still free text')
        return 0
    if rest[:1] != ['lint']:
        print('usage: kitbag.py state lint [<file> ...] [--since <min>] [--json]', file=sys.stderr)
        return 2
    found = state_lint(float(flags.get('--since') or 0))
    if rest[1:]:
        absf = lambda f: osp.normcase(osp.abspath(osp.join(runtime_dir() if f.startswith('work/') else KIT_DIR, f)))
        want = {osp.normcase(osp.abspath(w)) for w in rest[1:]}
        found = [x for x in found if absf(x[2]) in want]
        for w in sorted(want - {absf(x[2]) for x in found}):
            print(f'state lint: {w}: no finding', file=sys.stderr)
    if flags.get('--json'):
        print(json.dumps([{'level': l, 'name': n, 'file': f, 'problem': p} for l, n, f, p in found]))
    else:   # BAD one line each; WARN counted per name and problem (legacy files are many)
        for l, n, f, p in found:
            if l == 'BAD':
                print(f'BAD  {f}: {p}')
        for (n, p), c in sorted(Counter((n, p) for l, n, f, p in found if l == 'WARN').items()):
            print(f'WARN {n}: {c} file(s): {p}')
        print(f'kitbag state lint: {sum(1 for x in found if x[0] == "BAD")} bad, {sum(1 for x in found if x[0] == "WARN")} warn')
    return 1 if any(x[0] == 'BAD' for x in found) else 0

# ---- main: argument checks, command dispatch
# per command: switches, value flags, kit dir positional? (`lint --help` once became a kit dir)
PROSE_VALUED = {'--kind', '--fit', '--code', '--target'}   # prose's value flags: also its forget hint (kitbag_forget.py)
ARGS = {'lint': ({'--summary', '--warn', '--no-flow', '--ratchet', '--reuse', '--all'}, {'--org-terms', '--json'}, True),
  'flow': (set(), set(), True), 'audit': (set(), {'--kit', '--json'}, False), 'prose': ({'--json', '--kinds', '--code-only'}, PROSE_VALUED, False),
  'budget': ({'--modes'}, {'--json', '--compare', '--accept'}, False), 'migrate': (set(), set(), False), 'sections': ({'--fix'}, set(), False),
  'state': ({'--json'}, {'--since'}, False), 'ui-check': (set(), {'--widths', '--click', '--open'}, False), 'parity': ({'--json'}, {'--n'}, False)}
NAMED_ARGS = ('prose', 'budget', 'sections', 'new', 'rename', 'remove', 'state', 'ui-check', 'naming', 'parity', 'faults', 'shape', 'settings', 'doc', 'rules', 'serve', 'tests', 'note')   # positionals: files, verbs or names, never a kit dir
COMMANDS = {'lint': cmd_lint, 'flow': cmd_flow, 'audit': audit_main, 'prose': cmd_prose, 'budget': cmd_budget, 'migrate': cmd_migrate, 'sections': cmd_sections, 'state': cmd_state, 'ui-check': cmd_ui_check, 'parity': cmd_parity}

def parse_opts(a, valued=()):
    """(flags, positionals) of arguments check_args accepted: a switch maps to True, a value flag to its value."""
    flags, rest, i = {}, [], 0
    while i < len(a):
        if a[i] in valued and i + 1 < len(a):
            flags[a[i]] = a[i + 1]
            i += 2
            continue
        if a[i].startswith('-') and a[i] != '-':
            flags[a[i]] = True
        else:
            rest.append(a[i])
        i += 1
    return flags, rest

def is_kit(d):
    return osp.isdir(osp.join(d, 'skills')) and any(osp.isfile(osp.join(d, f)) for f in ('AGENTS.md', 'CLAUDE.md'))

def check_args(cmd, rest):
    """None = go on; else the exit code: --help/-h prints usage (0); an unknown command or flag, a non-kit dir is 2 (a plugin's command without its file: unknown)."""
    if cmd in ('-h', '--help', 'help') or (cmd in ARGS and any(x in ('-h', '--help') for x in rest)):
        print(__doc__)
        return 0
    verb = rest[0] if cmd == 'audit' and rest else ''
    if cmd not in ARGS or (cmd == 'audit' and verb not in AUDIT_VERBS):
        print(__doc__)
        return 2
    if '--kit' in rest and rest.index('--kit') + 1 < len(rest) and not is_kit(rest[rest.index('--kit') + 1]):
        print(f'kitbag {cmd}: --kit {rest[rest.index("--kit") + 1]!r} is not a kit folder', file=sys.stderr)
        return 2
    switches, valued, positional = ARGS[cmd]
    i = 0
    while i < len(rest):
        x = rest[i]
        if x in valued:
            if i + 1 >= len(rest):
                print(f'kitbag {cmd}: {x} needs a value', file=sys.stderr)
                return 2
            i += 2
            continue
        if x.startswith('-') and x != '-' and x not in switches:
            print(f'kitbag {cmd}: unknown option {x} (kitbag.py --help)', file=sys.stderr)
            return 2
        if i and rest[i - 1] == '--html':   # flow --html [<out>]: the optional page path
            i += 1
            continue
        if not x.startswith('-') and not (cmd == 'audit' and i == 0) and cmd not in NAMED_ARGS and (not positional or not is_kit(x)):
            print(f'kitbag {cmd}: {x!r} is not a kit folder (needs skills/ and AGENTS.md or CLAUDE.md)', file=sys.stderr)
            return 2
        i += 1
    return None

if __name__ == '__main__':
    getattr(sys.stdout, 'reconfigure', lambda **_: None)(encoding='utf-8')
    load_plugins()
    cmd, rest = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ('', [])
    rc = check_args(cmd, rest)
    sys.exit(rc if rc is not None else audited('kitbag.py', sys.argv[1:], lambda: (PLUGINS.get(cmd) or COMMANDS[cmd])(rest)))
