"""notes: the kit's notes store: one fact per file, levels kit < org < project < user < machine (the same id at a higher level replaces the lower note).
Usage: python -X utf8 kitlib/bossy/kitbag.py note save|find|show|list|edit|bump|retire|promote|why|inject|fold|tidy|push|migrate|render (kitbag_note.py holds the CLI; migrate, render: notes_port.py).
Inputs: <kit>/notes/*.md (kit), <org>/notes/org/*.md (org) and <org>/notes/project/<p>/*.md (project) in the private org repo only (no org
layer: <state>/notes/org/, <state>/notes/project/<p>/), <state>/notes/user/, <state>/notes/machine/ (never pushed),
<state>/notes/pending/ (a kit note saved on the live clone, until /learny folds it), <state>/notes/use.json (hits, last bump, last shown day).
Hooks: guard_client.py (Read) and guard.py (Edit / Write) inject_path, ctx_hook.py inject_live, bossy health view + reset_seen (compact) + bound (the main session's role-bound always notes).
Outputs: note files, use.json, one 'retired' signals row per retired note (a save of its text again: a 'regression' row), <cache>/notes-index.json, <cache>/guard-reads/<session>-<agent>.notes*
(seen once per agent), <kit>/rules/notes/ (the harness view: role-less always notes and path rules, git-ignored); render: a product repo's CLAUDE.md and area files.
Exit codes: 0 ok · 1 refused, similar or not found · 2 usage.
Sections: L16-180 model · L183-450 select · L453-737 hook · L740-1122 write · L1125-1341 tidy · L1344-1355 moved"""
import contextlib, importlib, json, os, re, time
import os.path as osp

from _kit import config, fmt, jsonio, locks, paths, proc, stops

# ---- model: files, levels, front matter, hits
LEVELS = ('kit', 'org', 'project', 'user', 'machine')   # low -> high; org and project: the private org repo only; user, machine: never pushed
KINDS = ('rule', 'decision', 'lesson', 'fact', 'preference')   # rank order
LOADS = ('always', 'start', 'path', 'cue', 'find')
LISTS = ('roles', 'phases', 'repos', 'paths', 'conflicts', 'when', 'cues', 'replaces')   # replaces: ids retired when this note was saved; cues: what a cue note waits for (CUE); repos: repo folder names; paths: repo-relative globs; conflicts: ids an open contradiction pairs it with; when: setting conditions (AND)
PHASES = ('code', 'local', 'ship')
START_CAP, START_MAX, ROLE_CAP = 1500, 25, 40   # step-0 tokens (default of notes.cap.start) and notes; start notes one role matches per level
DUP, SIMILAR, LIKE = 0.6, 0.35, 0.2   # word-set overlap: the same fact / a near one / only shown at save (7 of 100 notes have one)
OWNERS = ('owner', 'retro', 'migrated')   # sources whose notes start reviewed (status ok)
SECRET = re.compile(r'(?i)\b(?:passw(?:or)?d|pwd|token|secret|api[-_ ]?key|private[-_ ]?key)\b\s*[:=]\s*\S{6,}|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:ghp|glpat|xox[bap])[-_][\w-]{16,}'
                    rf'|(?-i:{fmt.KEY_SURE})')
STOP = frozenset('a an the and or of to in on for with is are be it its this that at by as from then than into one each'.split())


CUE = re.compile(r'^(!|task:)?(.+)$')   # a regex on a shell command; !: that command is refused once, with the note; task: on the prompt and every call's text


COMMA = re.compile(r',(?![^{}]*\})')   # a list's commas, never one in a regex {0,40} or a glob {a,b}


def cues_bad(n):
    """Why a note's cues are refused ('' = fine): a cue note needs a cue or files, and every cue compiles."""
    for c in n.get('cues') or []:
        try:
            re.compile(CUE.match(c).group(2))
        except (re.error, AttributeError) as e:
            return f'cue {c!r}: {e}'
    if n.get('load') == 'cue' and not (n.get('cues') or n.get('paths') or n.get('repos')):
        return 'a cue note needs --cues <regex>[,...] (a command; !<regex>: refused once first; task:<regex>: a task word), or --paths'
    return 'cues need --load cue' if n.get('cues') and n.get('load') != 'cue' else ''


def today():
    return time.strftime('%Y-%m-%d')


def is_worktree(kit=None):
    return osp.isfile(osp.join(kit or paths.KIT_DIR, '.git'))


def state_dir(kit=None):
    return paths.kit_path('notes', kit=paths.main_clone(kit or paths.KIT_DIR))


def roots(kit=None):
    """{level: [(folder, pending)]}: where each level's notes live (project: one subfolder per project)."""
    k, st, org = kit or paths.KIT_DIR, state_dir(kit), config.org_dir(kit)
    on = osp.join(org, 'notes') if osp.isdir(org) else st
    return {'kit': [(osp.join(k, 'notes'), False), (osp.join(st, 'pending'), True)],
            'org': [(osp.join(on, 'org'), False)], 'project': [(osp.join(on, 'project'), False)],
            'user': [(osp.join(st, 'user'), False)], 'machine': [(osp.join(st, 'machine'), False)]}


def proj_slug(p):
    """A project name as one safe folder name ('RM/HM web' -> 'rm-hm-web')."""
    return re.sub(r'[^a-z0-9.-]+', '-', str(p or '').lower()).strip('-.')


def folder(level, project='', kit=None):
    """The folder a new note of <level> goes to (a kit note on the live clone: pending), with its pending flag."""
    d, pend = roots(kit)[level][0 if level != 'kit' or is_worktree(kit) else 1]
    return (osp.join(d, proj_slug(project)) if level == 'project' else d), pend


def parse(text):
    """A note file -> its dict (front matter + body), None when it has no id."""
    m = re.match(r'^---\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)$', text or '', re.S)
    if not m:
        return None
    n = {'kind': 'lesson', 'load': 'start', **{k: [] for k in LISTS}, 'project': '', 'workspace': '', 'source': '', 'status': 'ok', 'protect': False,
         'created': '', 'updated': '', 'hits': 1}
    for line in m.group(1).splitlines():
        mm = re.match(r'^([\w-]+):\s*(.*?)\s*$', line)
        if not mm:
            continue
        key, v = mm.group(1), mm.group(2)
        if key in LISTS:
            n[key] = [x.strip().strip('"\'') for x in COMMA.split(re.sub(r'^\[|\]$', '', v)) if x.strip()]   # a glob may hold [ ]
        elif key == 'protect':
            n[key] = v.lower() == 'true'
        elif key == 'hits':
            n[key] = int(v) if v.isdigit() else 1
        else:   # short: free text, its quotes are words
            n[key] = v if key == 'short' else v.strip('"\'')
    n['body'] = m.group(2).replace('\r', '').strip()
    return n if n.get('id') else None


def render(n):
    fm = [f"id: {n['id']}", f"kind: {n['kind']}", f"load: {n['load']}"] + [f"{k}: [{', '.join(n[k])}]" for k in LISTS if n.get(k)]
    fm += [f'project: "{n["project"]}"'] if n.get('project') else []
    fm += [f"area: {n['area']}"] if n.get('area') else []
    fm += [f'workspace: "{n["workspace"]}"'] if n.get('workspace') else []
    fm += [f"short: {n['short']}"] if n.get('short') else []
    fm += [f"source: {n.get('source') or 'agent'}"] + (['status: new'] if n.get('status') == 'new' else []) + (['protect: true'] if n.get('protect') else [])
    fm += [f"created: {n['created']}", f"updated: {n['updated']}", f"hits: {int(n.get('hits') or 1)}"]
    return '---\n' + '\n'.join(fm) + '\n---\n' + n['body'].strip() + '\n'


def load_all(kit=None):
    """Every note with its level, path and pending flag; a pending kit note already tracked is listed once (the tracked file)."""
    return list(jsonio.once(('notes', kit or paths.KIT_DIR), lambda: _load_all(kit)))


def _load_all(kit):
    out = []
    for lv, dirs in roots(kit).items():
        seen = set()
        for top, pend in dirs:
            subs = [(osp.join(top, p), p) for p in sorted(os.listdir(top)) if osp.isdir(osp.join(top, p))] if lv == 'project' and osp.isdir(top) else [(top, '')]
            for d, proj in subs:
                for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
                    n = parse(jsonio.read_text(osp.join(d, f)) or '') if f.endswith('.md') else None
                    if n and (n['id'], proj) not in seen:
                        seen.add((n['id'], proj))
                        out.append(dict(n, level=lv, path=osp.join(d, f), pending=pend, project=proj or n['project']))
    return out


def winners(notes):
    """(the note that loads per id: the highest level, {id: [the notes it shadows]}); a new note never replaces an ok one until reviewed."""
    top, low = {}, {}
    for n in sorted(notes, key=lambda x: LEVELS.index(x['level'])):
        old = top.get(n['id'])
        if old and n['status'] == 'new' and old['status'] == 'ok':
            low.setdefault(n['id'], []).append(n)
            continue
        if old:
            low.setdefault(n['id'], []).append(old)
        top[n['id']] = n
    return list(top.values()), low


def losers(top):
    """Ids that lose an open contradiction (until /learny or the owner resolves it only the winner loads): owner words, then reviewed, then newer."""
    by, out = {n['id']: n for n in top}, set()
    key = lambda x: (str(x.get('source')).split(':')[0] == 'owner', x['status'] == 'ok', x['updated'], x['id'])
    for n in top:
        for o in [by[c] for c in n.get('conflicts') or [] if c in by]:
            out.add(min(n, o, key=key)['id'])
    return out


def live_notes(kit=None, ws=''):
    """The notes that load in folder <ws> (default: the kit's workspace): the winner per id among them, minus the losers of open contradictions."""
    def make():
        home = kit_ws(kit)
        top = winners([n for n in load_all(kit) if ws_ok(n, ws_norm(ws) or home, home)])[0]   # another folder's note never hides this one's
        out = losers(top)
        return [n for n in top if n['id'] not in out]
    return list(jsonio.once(('live_notes', kit or paths.KIT_DIR, ws), make))


def use_file(kit=None):
    return osp.join(state_dir(kit), 'use.json')


def use(kit=None):
    u = jsonio.once(('notes_use', kit or paths.KIT_DIR), lambda: jsonio.read_json(use_file(kit), {}))
    return u if isinstance(u, dict) else {}


def hits(n, u):
    """Times the note's situation came back: the file's count or this machine's newer one."""
    return max(int(n.get('hits') or 1), int((u.get(n['id']) or {}).get('hits') or 0))


# ---- select: scope match, rank, the step-0 text
def _in(x, xs):
    return str(x).lower() in [str(y).lower() for y in xs]


def matches(n, roles=(), phase='', projects=()):
    """Every set selector matches (AND), one value inside it is enough (OR); an empty selector = any; phase code and local see
    every phase (their agent goes on through ship.md 6-9 under one inject: buildy.js PH), ship sees only ship."""
    see = ['code', 'local', 'ship'] if phase in ('code', 'local') else [phase]
    return ((not n['roles'] or not roles or any(_in(r, n['roles']) for r in roles))
            and (not n['phases'] or not phase or any(_in(p, see) for p in n['phases']))
            and (not n['project'] or not projects or _in(n['project'], projects)))


WHEN = re.compile(r'^([\w.-]+(?:\[\]\.[\w.-]+)?)\s*(!?=)\s*([^=\s].*)$')   # <key>=<v>[|<v>] or <key>!=<v>[|<v>]; * = any value set (alone); <list>[].<field>: any row's
UNREAD = object()   # a layer raised: the note loads (fail-open)


def when_parse(c):
    """One `when` condition -> (key, negated, values), None when it does not parse (no value, `==`, * among other values)."""
    m = WHEN.match(str(c).strip())
    vals = [v.strip().lower() for v in m.group(3).split('|') if v.strip()] if m else []
    return (m.group(1), m.group(2) == '!=', vals) if vals and ('*' not in vals or vals == ['*']) else None


def _defaults(kit=None):
    """(registry steps, kit.example.json): where a `when` key's default comes from when no layer sets it."""
    from . import steps   # family rows (docs.*.code) expanded to their leaves
    reg = steps.registry(kit or paths.KIT_DIR)
    return (reg if isinstance(reg, dict) else {}), config.example(kit)


def when_value(key, kit=None, over=None):
    """A `when` key's value: the overlay (a mode, a run's snapshot), the config layers, the registry default, the kit.example.json sample;
    None = set nowhere, UNREAD = a layer raised; `<list>[].<field>`: the rows' set values (e.g. repos[].localTest)."""
    if '[].' in key:
        base, _, field = key.partition('[].')
        rows = when_value(base, kit, over)
        return rows if rows is None or rows is UNREAD else [r[field] for r in rows if isinstance(r, dict) and r.get(field) is not None] if isinstance(rows, list) else UNREAD
    if over and key in over:
        return over[key]
    try:
        from . import steps
        if key in steps.registry(kit):   # a step leaf: its old name, org lock and default through the one resolver
            return steps.step(key, kit=kit)
        v = config.setting(key, None, kit)
        if v is None:
            reg, ex = _defaults(kit)
            v = reg[key].get('default') if isinstance(reg.get(key), dict) else config.cfg_at(ex, key)
    except Exception:   # a broken layer never hides a note (fail-open)
        return UNREAD
    return v


def when_check(n, kit=None, over=None):
    """(loads?, keys it could not read): every condition holds (AND), one value is enough (OR); an unparsable condition, a key set
    nowhere (except `=*` / `!=*`: unset is no value) or a layer that raised loads the note (fail-open, owner 2026-12-08)."""
    miss = []
    for c in n.get('when') or []:
        p = when_parse(c)
        v = when_value(p[0], kit, over) if p else UNREAD
        if v is None and p and p[2] == ['*']:
            v = ''
        if v is None or v is UNREAD:
            miss.append(p[0] if p else str(c))
            continue
        low = lambda x: 'true' if x is True else 'false' if x is False else str(x).lower()
        have = [k.lower() for k, x in v.items() if x] if isinstance(v, dict) else [low(x) for x in v] if isinstance(v, list) else [low(v)]
        hit = any(h not in ('', 'none', 'false') for h in have) if p[2] == ['*'] else any(w in have for w in p[2])
        if hit == p[1]:
            return False, miss
    return True, miss


WHEN_BLOCK = re.compile(r'<!-- when ([^>]+?) -->\r?\n(.*?)<!-- /when -->(?:\r?\n)?', re.S)


def when_blocks(text, kit=None, over=None):
    """The text with each `<!-- when <cond>[, <cond>] -->` ... `<!-- /when -->` block kept (markers dropped) while when_check holds
    (fail-open), else dropped: ROUTER.md's mode-only text as health injects it."""
    return WHEN_BLOCK.sub(lambda m: m.group(2) if when_check({'when': [c.strip() for c in m.group(1).split(',')]}, kit, over)[0] else '', text)


def when_refused(when, load):
    """Why a `when` list is refused ('' = fine): each condition parses; only a start note has one (step 0 checks it)."""
    bad = [c for c in when or [] if not when_parse(c)]
    return (f"--when {', '.join(bad)}: <key>=<value>[|<value>] or <key>!=<value>[|<value>], several comma-separated (AND)" if bad
            else '--when needs --load start (step 0 checks it)' if when and load != 'start' else '')


def kit_ws(kit=None):
    """The workspace the kit serves: the folder holding its main clone."""
    return ws_norm(osp.dirname(paths.main_clone(kit or paths.KIT_DIR)))


def ws_norm(p):
    return osp.normcase(osp.abspath(str(p))).replace('\\', '/').rstrip('/') if p else ''


def ws_ok(n, ws, home):
    """Loads in folder <ws>: a workspace note inside its folder (with roles: also those roles in the kit's workspace <home>); else inside
    <home>, or a person's or this machine's note with no role anywhere (the facts the user CLAUDE.md carried for every project)."""
    under = lambda p, root: p == root or p.startswith(root + '/')
    if n.get('workspace'):
        return under(ws, ws_norm(n['workspace'])) or (bool(n['roles']) and under(ws, home))
    return under(ws, home) or (n.get('level') in ('user', 'machine') and not n['roles'])


def rank(n, u, phase='', projects=()):
    """Sort key: protected, reviewed (a new note never beats an ok one), kind, matched selectors, level (machine first), hits, newest."""
    sel = bool(n['phases'] and phase) + bool(n['project'] and projects)
    return (not n['protect'], n['status'] == 'new', KINDS.index(n['kind']) if n['kind'] in KINDS else len(KINDS), -sel, -LEVELS.index(n['level']), -hits(n, u),
            [-ord(c) for c in n['updated']], n['id'])


def scope_text(n):
    return ' '.join(x for x in [','.join(n['roles']), '[' + '|'.join(n['phases']) + ']' if n['phases'] else '', n['project'], ','.join(n.get('repos') or []),
                                ','.join(n.get('paths') or []), n.get('workspace') or '', ' & '.join(n.get('when') or [])] if x) or 'any'


def line(n, u):
    h = hits(n, u)
    return (f"- [{n['id']}] " + ('[new] ' if n['status'] == 'new' else '') + ' '.join(n['body'].split()) + (f' ({h}×)' if h > 1 else '')
            + ('' if n['level'] == 'kit' else f" · {n['level']}"))


def start_cap(kit=None):
    """Step-0 note tokens per role: notes.cap.start; a non-number or <= 0 -> START_CAP (a typo never breaks step 0)."""
    raw = config.setting('notes.cap.start', START_CAP, kit)
    try:
        v = 0 if isinstance(raw, bool) else int(raw)   # int(True) is 1: a 1-token cap
    except (TypeError, ValueError):
        return START_CAP
    return v if v > 0 else START_CAP


WHY_PART = re.compile(r'\s+(?=\*\*(?:Why|How to apply|History|Why it still matters)\b[^*]*:\*\*|Related: \[\[)')   # a note's labelled parts
REASON = re.compile(r'\*\*(?:Why|History)\b|Related: \[\[')   # parts that give reasons, not the rule


def rule_part(text):
    """The rule with its How to apply parts; its Why / History / Related parts dropped."""
    parts = WHY_PART.split(text)
    return ' '.join(p for i, p in enumerate(parts) if i == 0 or not REASON.match(p)).rstrip()


def owner_text(n):
    """The owner's own words (owner source or the user's level): any part can hold a rule, so step 0 prints it whole."""
    return str(n.get('source')).split(':')[0] == 'owner' or n['level'] == 'user'


def start(roles, phase='', projects=(), kit=None, cap=None, max_=START_MAX, ws='', over=None):
    """(lines step 0 prints, notes cut by the cap): start notes of the roles that load in folder <ws> (default: the kit's workspace) and whose
    `when` holds (over: setting values that win, e.g. one mode's), ranked; owner-protected notes are never cut (max_ counts them, cap binds the rest)."""
    u = use(kit)
    top = live_notes(kit, ws)
    chk = {n['id']: when_check(n, kit, over) for n in top if n.get('when')}
    cand = sorted((n for n in top if n['load'] == 'start' and n['body'] and matches(n, roles, phase, projects) and chk.get(n['id'], (True,))[0]),
                  key=lambda n: rank(n, u, phase, projects))
    cap = start_cap(kit) if cap is None else cap
    out, used, cut = [], 0, []
    for i, n in enumerate(cand):
        keep = n.get('protect') and owner_text(n)   # the owner's protected words always print, outside the token cap (CTX-BOSSY-NOTES)
        miss = chk.get(n['id'], (True, []))[1]
        bd = n['body'].strip()   # a lesson: line 1 up to its first part; a protected rule: whole minus its reasons; protected owner words: whole
        one = (bd if owner_text(n) else rule_part(bd)) if n.get('protect') else WHY_PART.split(bd.split('\n')[0], 1)[0].rstrip()   # (ctxcut-5, revy-2318)
        ptr = f" (more: kitbag.py note show {n['id']})"
        if n.get('short'):   # its one-line form: the whole note stays one `note show` away
            one, ptr = n['short'], ' +'
        if one.split() != bd.split() and (not n.get('protect') or len(one) + len(ptr) < len(bd)):   # a protected rule: only when the pointer costs less
            n = dict(n, body=one + ptr)
        ln = line(n, u) + (f" · when: unreadable {', '.join(miss)}, loaded" if miss else '')
        if not keep and (cut or len(out) >= max_ or used + fmt.tokens(ln) > cap):
            cut.append(cand[i])
            continue
        out.append(ln)
        used += 0 if keep else fmt.tokens(ln)
    return out, cut


def bound(roles, phase='', projects=(), kit=None, ws=''):
    """Lines of the always notes that name roles (owner rules bound to some roles): every step 0 of those roles and the main session's
    SessionStart (health), never cut; the harness view holds only the role-less ones."""
    u, one = use(kit), lambda n: line(dict(n, body=n['short'] + ' +'), u) if n.get('short') else line(dict(n, body=n['body'].split('\n')[0]), u) + ('\n' + n['body'].split('\n', 1)[1] if '\n' in n['body'] else '')   # a table keeps its lines
    return [one(n) for n in sorted((n for n in live_notes(kit, ws) if n['load'] == 'always' and n['roles'] and n['body'] and n['status'] == 'ok'
                                         and not n['repos'] and any(_in(r, n['roles']) for r in roles) and matches(n, roles, phase, projects)),
                                        key=lambda n: rank(n, u, phase, projects))]


HOOK_CAP, START_TARGET, STATUS_ROOM = 10000, 9000, 600   # chars: over HOOK_CAP the harness shows a 2 KB preview of a SessionStart context
AT_START = re.compile(r'<!-- at start: (.*?) -->\n.*?<!-- /at start -->\n?', re.S)   # ROUTER.md text read on demand: its pointer line at start
FLOW_SKILLS = {'crafty': ('dev',), 'bossy': ('dev', 'test'), 'pokey': ('test',)}   # a role's skill -> the FLOW lines its step 0 prints
FLOW_MARK = re.compile(r'<!-- flow ([\w,]+) -->')   # ROUTER.md: where start_context puts the FLOW lines (none: after the bound rules)


def flow_text(roles, kit=None, over=None, repos=(), flows=None):
    """The rendered FLOW lines (_kit/steps.py flow_lines) for the roles' skills (a role is a skill or a manifest agent); '' on none or an error."""
    try:
        if flows is None:
            man = config.manifest(kit).get('agents') or {}
            skills = [r if r in FLOW_SKILLS else ((man.get(r) or {}).get('skill') or '') for r in roles or []]
            flows = [f for f in ('dev', 'test') if any(f in FLOW_SKILLS.get(s, ()) for s in skills)]
        from .steps import flow_lines
        return '\n'.join(x for x in flow_lines(flows, repos, over, kit) if not x.endswith(': ')) if flows else ''
    except Exception as e:   # fail-open: step 0 never breaks on a flow render
        return f'FLOW: not rendered ({e})'


def start_context(router, roles, kit=None, over=None):
    """The main session's SessionStart context before health's status lines: the roles' bound rules (their only full print), the
    FLOW lines (at a `<!-- flow dev,test -->` mark, else after the rules), then ROUTER.md with each `at start` block as its pointer line
    and its when blocks rendered (an error: the raw file); lint START-BUDGET keeps it plus STATUS_ROOM within START_TARGET."""
    got = bound(roles, kit=kit) if roles else []
    head = ('## Owner rules bound to your role (notes; they bind)\n' + '\n'.join(got)) if got else ''
    router = AT_START.sub(lambda m: m.group(1) + '\n', router.replace('\r', '').strip())
    try:
        router = when_blocks(router, kit, over)
    except Exception as e:   # fail-open: the whole file
        import sys
        print(f'start context: when blocks: {e}', file=sys.stderr)
    mark = FLOW_MARK.search(router)
    flows = flow_text(roles, kit, over, flows=mark.group(1).split(',') if mark else None) if roles else ''
    if mark:
        router, flows = FLOW_MARK.sub(lambda m: flows, router, count=1), ''
    return '\n\n'.join(x for x in (head, flows, router) if x)


def start_held(roles, kit=None, over=None):
    """True when <roles> are the main session's and health's start context shows its bound rules in full (under the hook cap)."""
    if not roles or roles != agent_roles('', kit):
        return False
    router = jsonio.read_text(osp.join(kit or paths.KIT_DIR, 'ROUTER.md')) or ''
    return len(start_context(router, roles, kit, over)) + STATUS_ROOM <= HOOK_CAP - 400


SOURCE_LINE = 'A note forbids or limits: open its source before you act on it (note show <id>, then the file, commit or link it names; owner words are the source).'


def start_text(roles, phase='', projects=(), kit=None, cap=None, ws='', over=None, held=False):
    """What `note inject --event start` prints ('' when the roles have no note): their bound always notes, then the capped start notes;
    held: the bound ones by id only (the main session: health's start context holds them, a compaction re-injects them)."""
    al = bound(roles, phase, projects, kit, ws)
    if held and al:
        ids = [m.group(1) for m in (re.match(r'- \[([\w-]+)\]', x) for x in al) if m]
        al = [f"({len(ids)} bound rules: in full in your SessionStart context, once; one: kitbag.py note show <id>) {', '.join(ids)}"]
    out, cut = start(roles, phase, projects, kit, cap, ws=ws, over=over)
    late = sum(n['load'] == 'cue' and any(_in(r, n['roles']) for r in roles) for n in live_notes(kit, ws))
    if not al and not out and not cut and not late:
        return ''
    more = ' · '.join(([f'{len(cut)} more, lower rank'] if cut else []) + ([f'{late} load when their command, file or task comes up'] if late else [])
                      + (['+ = shortened: kitbag.py note show <id>'] if any(' +' in x for x in al + out) else []))
    more = [f"({more} · all: kitbag.py note find " + (f"--role {','.join(roles)})" if roles else '<words>)')] if more else []
    return '\n'.join([f"## notes: {', '.join(roles) or ws}"] + al + out + more + [SOURCE_LINE])


def inject_start(roles, phase='', projects=(), kit=None, ws='', over=None):
    """The whole step-0 text (`note inject --event start`): the roles' start notes, rules first; START-BUDGET counts it.
    No roles: a session in folder <ws> outside the kit's workspace (its workspace notes and the person's and machine's).
    The main session's roles: bound rules by id while its start context holds them in full (start_held), which also holds the FLOW lines;
    any other role: its FLOW lines first (per repo of <projects> whose byRepo values change them)."""
    held = start_held(roles, kit, over)
    flows = '' if held else flow_text(roles, kit, over, projects)
    return '\n'.join(x for x in (flows, start_text(roles, phase, projects, kit, ws=ws, over=over, held=held)) if x)


def protected_cut(roles, phase='', projects=(), kit=None, over=None):
    """Protected notes the start cap cuts for these roles (lint START-BUDGET: a protected rule is never cut silently)."""
    return [n for n in start(roles, phase, projects, kit, over=over)[1] if n['protect']]


# ---- hook: path notes on Read / Edit, live notes after a tool call, compaction reset, the harness view
INJECT_CAP, INJECT_MAX, SESSION_CAP, LIVE_CAP, LIVE_MAX = 400, 5, 4000, 300, 3   # tokens, notes: one Read / Edit; one agent session; one tool call


def hook_line(n):
    """A note as a hook shows it: its one-line form, else its rule without the reasons (owner words whole); ' +' = `note show` has more."""
    bd = ' '.join(n['body'].split())
    one = n.get('short') or (bd if owner_text(n) else rule_part(bd))
    return f"- [{n['id']}] " + ('[new] ' if n['status'] == 'new' else '') + one + (' +' if one != bd else '')


def _told(title, got):
    """The hook text of the picked notes; how to open a shortened one only when there is one."""
    lines = [e['line'] for e in got]
    more = '; + = more: kitbag.py note show <id>' if any(x.endswith('+') for x in lines) else ''
    return f'NOTES {title} (binding{more}):\n' + '\n'.join(lines)


def globs(n):
    """A note's area as globs from the workspace root: its repo-relative paths under each repo folder ('<name>-<repo>' worktrees too)."""
    ps = [p.lstrip('/') for p in n.get('paths') or []] or ['**']
    return [g for r in n['repos'] for p in ps for g in (f'**/{r}/{p}', f'**/*-{r}/{p}')] if n.get('repos') else [p if p.startswith('**/') else '**/' + p for p in n.get('paths') or []]


def glob_re(g):
    """A ** glob -> a case-insensitive regex on a '/' path (the whole path: never a suffix of a folder name)."""
    return re.compile(paths.glob_rx(g, ci=True))


def _mt(f):
    try:
        return os.stat(f).st_mtime
    except OSError:
        return 0.0


def _mtime_ns(f):
    try:
        return os.stat(f).st_mtime_ns
    except OSError:
        return 0


def _dirs(kit=None):
    """Every note folder (each project's too): a saved, moved or removed note changes one's mtime."""
    out = []
    for lv, ds in roots(kit).items():
        for d, _ in ds:
            out += [d] + ([osp.join(d, p) for p in sorted(os.listdir(d)) if osp.isdir(osp.join(d, p))] if lv == 'project' and osp.isdir(d) else [])
    return out


_INDEX = {}   # index file -> (its write time, its text parsed): a hook asks twice, the guard server on every call


def index(kit=None):
    """<cache>/notes-index.json, what the hooks read (no note file opened): path notes (not rules: the harness loads those) and
    always / start notes, ranked; rebuilt when a note folder changed since."""
    f, ds, t0 = osp.join(paths.kit_path('cache', kit=kit), 'notes-index.json'), _dirs(kit), time.time()
    was = _mtime_ns(f)
    old = _INDEX[f][1] if was and _INDEX.get(f, (0,))[0] == was else jsonio.read_json(f)
    _INDEX[f] = (was, old)
    if isinstance(old, dict) and 'cue' in old and old.get('dirs') == ds and max(map(_mt, ds), default=0) < old.get('built', 0):
        return old
    u = use(kit)
    ent = lambda n: dict(id=n['id'], roles=n['roles'], line=hook_line(n), tok=fmt.tokens(hook_line(n)), at=_mt(n['path']), day=n['created'],
                         **({'must': True} if n['load'] == 'cue' and n['protect'] else {}))   # moved owner words: no cap drops them
    top = sorted((n for n in live_notes(kit) if n['body']), key=lambda n: rank(n, u))   # the hooks run in the kit's workspace
    idx = {'dirs': ds, 'built': t0, 'path': [dict(ent(n), globs=globs(n)) for n in top if (n['load'] == 'cue' or n['load'] == 'path' and n['kind'] != 'rule') and globs(n)],
           'cue': [dict(ent(n), cues=n['cues']) for n in top if n['load'] == 'cue' and n['cues']],
           'live': [ent(n) for n in top if n['load'] in ('always', 'start') and not n['repos']]}   # a repo's always notes: its generated CLAUDE.md
    os.makedirs(osp.dirname(f), exist_ok=True)
    jsonio.write_atomic(f, json.dumps(idx, ensure_ascii=False))
    return idx


def agent_roles(agent_type, kit=None):
    """The roles whose notes an agent sees: its agent file's `note inject --role`, else the agent and its manifest skill; the main session: bossy."""
    k = kit or paths.KIT_DIR
    if not agent_type:
        return ['bossy']
    got = re.findall(r'note inject (?:--event start )?--role ([\w,.-]+)', jsonio.read_text(osp.join(k, 'agents', f'{agent_type}.md')) or '')
    if got:
        return sorted({r for g in got for r in g.split(',') if r})
    return [agent_type] + [s for s in [((config.manifest(k).get('agents') or {}).get(agent_type) or {}).get('skill')] if s]


def _seen_file(who, kit=None, ext='.notes.txt'):
    return osp.join(paths.kit_path('cache', kit=kit), 'guard-reads', re.sub(r'[^\w.-]', '_', who) + ext)   # guard_client prunes it after 48 h


def add_roles(who, cmd, kit=None):
    """The roles an agent's own `note inject --role` named: its later notes follow them too (kept over a compaction); a new role:
    its prompt is read again for `task:` cues (task_due)."""
    f = _seen_file(who, kit, '.notes-roles')
    got = {r for x in re.findall(r'note inject\b[^;&|\r\n]*?--role[ =]+["\']?([\w,.-]+)', cmd) for r in x.split(',') if r}
    got -= set((jsonio.read_text(f) or '').split()) if got else set()
    if got and who:
        os.makedirs(osp.dirname(f), exist_ok=True)
        with open(f, 'a', encoding='utf-8', newline='\n') as h:
            h.write(''.join(r + '\n' for r in sorted(got)))
        try:
            os.remove(_seen_file(who, kit, '.notes-task'))
        except OSError:
            pass


def _roles(who, agent_type, kit=None):
    return {*agent_roles(agent_type, kit), agent_type or 'coordinator', *(jsonio.read_text(_seen_file(who, kit, '.notes-roles')) or '').split()}


def _rows(who, kit=None):
    """The seen file's rows, without those of a call whose answer never arrived (guard_client.crashed)."""
    lost = set((jsonio.read_text(_seen_file(who, kit, '.notes-lost')) or '').split())
    rows = [x.split('\t') for x in (jsonio.read_text(_seen_file(who, kit)) or '').split('\n') if '\t' in x]
    return [r for r in rows if not (len(r) > 3 and r[3] in lost)]


def _seen(who, kit=None):
    """(ids this agent was shown, path-note tokens it got): its seen file, '<id>\\t<tokens | live | must>\\t<epoch>\\t<call id>\\t<its text's key>' per line."""
    rows = _rows(who, kit)
    return {r[0] for r in rows}, sum(int(r[1]) for r in rows if r[1].isdigit())


JUST = 3   # seconds: another command this soon after a note may be a parallel call of the same message


def _key(text):
    import hashlib
    return hashlib.sha1(text.encode('utf-8', 'replace')).hexdigest()[:12]


def _unread(who, call, text, kit=None):
    """Ids shown but maybe not read before this command: the same tool call checked again, or another command within JUST. The same
    command sent again is the answer to its refusal: read, however fast it comes (so an identical parallel call, or a second check without a call id, passes)."""
    by, k = {}, _key(text)
    for r in _rows(who, kit):
        if len(r) > 4:
            by.setdefault(r[0], []).append(r)
    return {i for i, rs in by.items() if (call and any(r[3] == call for r in rs)) or (all(r[4] != k for r in rs) and 0 <= time.time() - float(rs[0][2]) < JUST)}


def _show(who, rows, kit=None, call='', text=''):
    f = _seen_file(who, kit)
    os.makedirs(osp.dirname(f), exist_ok=True)
    with open(f, 'a', encoding='utf-8', newline='\n') as h:   # the time unrounded: one rounded up is in the future, so a call at once passed _unread
        h.write(''.join(f'{i}\t{t}\t{time.time()}\t{call}\t{_key(text)}\n' for i, t in rows))
    mark_shown([i for i, _ in rows], kit)


def mark_shown(ids, kit=None):
    """use.json `shown` = today for notes an agent was shown (expiry reads it); at most one write a day per note, never a failure."""
    d = today()
    u0 = use(kit) if ids else {}
    if not ids or all((u0.get(i) or {}).get('shown') == d for i in ids):
        return
    f = use_file(kit)
    try:
        os.makedirs(osp.dirname(f), exist_ok=True)
        with locks.locked(f):
            u = use(kit)
            u.setdefault('_shown_since', d)   # expiry waits a whole window after it
            for i in ids:
                u[i] = dict(u.get(i) or {}, shown=d)
            jsonio.write_atomic(f, jsonio.dumps(u))
    except OSError:   # a hook never fails on its bookkeeping
        pass


def _mine(key, who, agent_type, kit):
    """The index entries under key for this agent's roles: first, so a hook compiles no regex of another role's note (64 of them for `task:`)."""
    roles = _roles(who, agent_type, kit)
    return [e for e in index(kit).get(key) or [] if not e['roles'] or any(_in(r, e['roles']) for r in roles)]


def _pick(cand, seen, cap, most, room):
    """The candidates in rank order this agent has not seen, inside the call cap, note count and session room."""
    out, used = [], 0
    for e in cand:
        if e['id'] in seen:
            continue
        if not e.get('must'):
            if len(out) >= most or used + e['tok'] > min(cap, room):   # too big for what is left: a smaller one may still fit
                continue
            used += e['tok']
        out.append(e)
    return out


def inject_path(file, who, agent_type='', kit=None, session_cap=SESSION_CAP):
    """The Read / Edit hook text: path notes whose globs match <file> and the agent's roles, once per agent (who = <session>-<agent>), capped."""
    p = osp.abspath(str(file)).replace('\\', '/')
    hits = []
    for i, e in enumerate(_mine('path', who, agent_type, kit) if who else []):
        m = max((len(g.replace('*', '')) for g in e['globs'] if glob_re(g).search(p)), default=-1)
        hits += [(-m, i, e)] if m >= 0 else []
    if not hits:
        return ''
    seen, used = _seen(who, kit)
    got = _pick([e for _, _, e in sorted(hits, key=lambda x: x[:2])], seen, INJECT_CAP, INJECT_MAX, session_cap - used)
    if not got:
        return ''
    _show(who, [(e['id'], 'must' if e.get('must') else e['tok']) for e in got], kit)
    return _told(f'for {osp.basename(p)}', got)


def inject_cue(text, who, agent_type='', kit=None, task=False, call='', runs=''):
    """(the notes whose cue <text> matches, once per agent; True when one of them must be read before the command runs).
    task: <text> is a prompt or a call's input and output (`task:` cues); else a shell command, runs: it without the text it only stores (a ! cue there, or before --help, refuses nothing); call: its tool call id."""
    raw, runs = text, runs or text
    if not task:   # one spelling: `git -C <dir> <verb>` and a quoted script path match like the plain form
        text, runs = (re.sub(r'\bgit(?:\.exe)?(?:\s+(?:-[Cc]\s+(?:"[^"]*"|\'[^\']*\'|\S+)|--no-pager|--git-dir=\S+|--work-tree=\S+))*(?=\s)', 'git', re.sub(r'\.py["\']', '.py', x)) for x in (text, runs))
    hits, hard = [], set()
    for e in _mine('cue', who, agent_type, kit) if who else []:
        for c in e['cues']:
            pre, rx = CUE.match(c).groups()
            if (pre == 'task:') == task and re.search(rx, text, re.I):
                hits += [e] if e not in hits else []
                hard |= {e['id']} if pre == '!' and any(not re.match(r'\s+(--help|-h)(?=\s*(?:[;&|\r\n]|$))', runs[m.end():]) for m in re.finditer(rx, runs, re.I)) else set()
    if not hits:
        return '', False
    seen, used = _seen(who, kit)
    again = seen & hard & _unread(who, call, raw, kit) if hard else set()   # refused once more; the window runs from their first mark, so it ends
    seen = seen - again
    got = _pick([dict(e, must=True) if e['id'] in hard else e for e in hits], seen, INJECT_CAP, INJECT_MAX, SESSION_CAP - used)
    if not got:
        return '', False
    _show(who, [(e['id'], 'must' if e.get('must') else e['tok']) for e in got], kit, call, raw)
    return _told(f"for this {'task' if task else 'command'}", got), any(e['id'] in hard for e in got)


def task_due(who, kit=None):
    """True once per agent, and again after a compaction: its prompt is read for `task:` cues."""
    f = _seen_file(who, kit, '.notes-task')
    if osp.exists(f):
        return False
    os.makedirs(osp.dirname(f), exist_ok=True)
    open(f, 'a').close()
    return True


def inject_live(who, agent_type='', kit=None):
    """The PostToolUse text (ctx_hook.py): always / start notes saved after this agent's first tool call (its step 0 missed them), once each."""
    sf = _seen_file(who, kit, '.notes-start')
    since = _mt(sf)
    if not since:
        os.makedirs(osp.dirname(sf), exist_ok=True)
        open(sf, 'a').close()
        return ''
    day = time.strftime('%Y-%m-%d', time.localtime(since))   # created since: a pull or an edit of an old note is no news
    fresh = [e for e in _mine('live', who, agent_type, kit) if e['at'] > since and str(e.get('day')) >= day]
    if not fresh:
        return ''
    got = _pick(fresh, _seen(who, kit)[0], LIVE_CAP, LIVE_MAX, LIVE_CAP)
    if not got:
        return ''
    _show(who, [(e['id'], 'live') for e in got], kit)
    return _told('saved since you started', got)


def reset_seen(who, kit=None):
    """SessionStart source compact: the summary dropped the notes, so path and live notes inject again on their next match."""
    for ext in ('.notes.txt', '.notes-task'):
        try:
            os.remove(_seen_file(who, kit, ext))
        except OSError:
            pass


def view(kit=None):
    """<kit>/rules/notes/<level>-<id>.md, the harness's copy of the winners that load always with no roles (bound: those with roles) or are path rules (paths: front matter);
    a file is written only when its text changes, a stale one removed. The file names."""
    d, want = osp.join(kit or paths.KIT_DIR, 'rules', 'notes'), {}
    for n in live_notes(kit):
        if n['body'] and n['status'] == 'ok' and ((n['load'] == 'always' and not n['repos'] and not n['roles']) or (n['load'] == 'path' and n['kind'] == 'rule' and globs(n))):   # a repo's always notes: its CLAUDE.md
            fm = ['---', 'paths:'] + [f'  - "{g}"' for g in globs(n)] + ['---'] if n['load'] == 'path' else []
            want[f"{n['level']}-{n['id']}.md"] = '\n'.join(fm + [f"<!-- generated from note {n['level']}/{n['id']}: kitbag.py note edit {n['id']} -->", n['body'], ''])
    for f, text in want.items():
        if jsonio.read_text(osp.join(d, f)) != text:
            os.makedirs(d, exist_ok=True)
            jsonio.write_atomic(osp.join(d, f), text)
    for f in os.listdir(d) if osp.isdir(d) else []:
        if f not in want:
            os.remove(osp.join(d, f))
    return sorted(want)


# ---- write:save, bump, edit, retire, find, why
def wordset(s):
    return {w for w in re.findall(r'[a-z0-9]+', str(s).lower()) if len(w) > 2 and w not in STOP}


def overlap(a, b):
    """Shared words / all words of two texts (0..1)."""
    A, B = wordset(a), wordset(b)
    return len(A & B) / len(A | B) if A and B else 0.0


def new_id(text, taken):
    ws = [w for w in re.findall(r'[a-z0-9]+', str(text).lower()) if w not in STOP and len(w) > 1][:5]
    base = '-'.join(ws)[:40].strip('-') or 'note'
    i, nid = 1, base
    while nid in taken:
        i += 1
        nid = f'{base}-{i}'
    return nid


def repo_terms(layer):
    """A settings layer's repo names as org terms (owner 2026-12-09: an org repo name reached the public kit); a short one-word name
    (api) is too common a word to refuse."""
    names = [str(r.get('name') or '') for r in ((layer or {}).get('repos') or []) if isinstance(r, dict)]
    return [n for n in names if re.search(r'[-_]', n) or len(n) >= 8]


def org_terms():
    """orgTerms of every settings layer (a merge keeps only the last list), plus its repo names (repo_terms)."""
    out = []
    for _, v in config.layers():
        for t in ((v or {}).get('orgTerms') or []) + repo_terms(v):
            if t and not str(t).startswith('<') and t not in out:
                out.append(t)
    return out


def push_terms():
    """The pre-push / land list: KIT_ORG_TERMS (comma list), else org_terms()."""
    return [t for t in os.environ.get('KIT_ORG_TERMS', '').split(',') if t.strip()] or org_terms()


def commit_org_terms(revs, terms, root=None):
    """The pre-push 'ORG TERM commit <sha> adds' lines: an org term on an added line of any commit (prepush; land board refuses early)."""
    rx, hits = [], []
    for t in (t.strip() for t in terms if t.strip()):
        stem = t.rstrip('*')
        rx.append((t, re.compile(r'(?<![\w-])' + re.escape(stem) + ('' if t.endswith('*') else r'(?![\w-])'), 0 if stem != stem.lower() else re.I)))
    for r0 in revs if rx else []:
        r = proc.git(root or paths.KIT_DIR, 'show', '--format=', '--unified=0', '--no-color', r0)
        if r.code or r.timed_out:   # unread is not clean
            hits.append(f"ORG TERM    commit {r0[:8]} was not searched for org terms (git show {'timed out' if r.timed_out else f'exit {r.code}'}): push again")
            continue
        for line in str(r.out or '').splitlines():
            if not line.startswith('+') or line.startswith('+++'):
                continue
            hit = next((t for t, x in rx if x.search(line)), None)
            if hit:
                hits.append(f'ORG TERM    commit {r0[:8]} adds "{hit}": {line[:120]}')
    return hits


def vendor_word(text):
    """A vendor / stack word of lint-vocab.json (families marked lesson) or a lessonOrg pattern is in the text."""
    voc = jsonio.read_json(osp.join(paths.KITLIB, 'bossy', 'lint-vocab.json'))
    if not isinstance(voc, dict):
        return False
    words = [w for fam in (voc.get('families') or {}).values() if isinstance(fam, dict) and fam.get('lesson') for w in (fam.get('words') or [])]
    return any(re.search(rf'(?<![\w-]){re.escape(w)}(?![\w-])', text, re.I) for w in words) or any(p and re.search(p, text, re.I) for p in (voc.get('lessonOrg') or []))


def org_word(text):
    """An org term or a vendor / stack word: the text is no kit-level fact."""
    return any(t.lower() in text.lower() for t in org_terms()) or vendor_word(text)


def pick_level(source, project, org, workspace=''):
    """The level of a save without --level: owner words or a workspace fact -> user; --project -> project; an org term -> org; else kit."""
    return 'user' if source.split(':')[0] == 'owner' or workspace else 'project' if project else 'org' if org else 'kit'


def get(nid, level='', kit=None):
    """The note <nid> at <level>, else the one that loads."""
    al = [n for n in load_all(kit) if n['id'] == nid and (not level or n['level'] == level)]
    return max(al, key=lambda n: LEVELS.index(n['level'])) if al else None


def _locked_why(n, kit, by):
    if n['protect'] and by != 'owner':
        return f"REFUSED {n['level']}/{n['id']} is protected: only the owner changes it; ask with bossy.py decide ask"
    if n['level'] == 'kit' and not n['pending'] and not is_worktree(kit):
        return (f"REFUSED kit/{n['id']} is a tracked kit note: it changes in a kit worktree (kitty, /learny). Here: note bump {n['id']}, "
                f"or a note at a higher --level ({' | '.join(LEVELS[1:])}) with --id {n['id']} replaces it")
    return ''


def _write(path, n):
    os.makedirs(osp.dirname(path), exist_ok=True)
    jsonio.write_atomic(path, render(n))


def bump(nid, kit=None):
    """hits + 1 in use.json (a tracked file stays clean); the new count, 0 when no such note."""
    n = get(nid, kit=kit)
    if not n:
        return 0
    f = use_file(kit)
    os.makedirs(osp.dirname(f), exist_ok=True)
    with locks.locked(f):
        u = use(kit)
        h = hits(n, u) + 1
        u[nid] = dict(u.get(nid) or {}, hits=h, last=today())
        jsonio.write_atomic(f, jsonio.dumps(u))
    return h


def polar(a, b):
    """One text says never / no / avoid and the other does not: a contradiction candidate (a reader decides)."""
    neg = lambda s: bool(re.search(r"(?i)\b(never|not|no|don't|dont|cannot|can't|avoid|without)\b", s))
    return neg(a) != neg(b)


def fact(s):
    """A note's text without its reason."""
    return str(s).split('\n**Why:**')[0]


def values(s):
    """The words of a fact that hold a digit (a date in brackets is its stamp, left out): a limit, version, id or count."""
    return set(re.findall(r'[\w!#-]*\d[\w-]*(?:\.\d+)*', re.sub(r'\([^()]*\)', lambda m: re.sub(r'\d{4}-\d\d-\d\d', ' ', m.group()), fact(s)).lower()))


def revalued(a, b):
    """The new text a holds a value that b lacks: a changed fact, never the same one."""
    return bool(values(a) - values(b))


LIMIT = re.compile(r"(?i)\b(never|not|no|don't|cannot|can't|only|avoid|must|forbidden|at most)\b")
SOURCED = re.compile(r'(?i)https?://|\w\.(?:py|js|ts|java|md|json|xml|sql|ya?ml|log)\b|\b(?=[a-f]*\d)[0-9a-f]{7,40}\b|\bdec-\w|\w!\d|\*\*Why:\*\*')


def owner_words(n):
    """A note only the owner replaces: protected, a rule, a decision, or saved from the owner's words."""
    return owner_bound(n) or str(n['source']).startswith('owner')


def _owner_why(n, by):
    """Why <by> may not replace, reword or retire a note that holds owner words ('' = it may)."""
    return '' if by in OWNERS or not owner_words(n) else f"REFUSED {_quote(n)} ({n['kind']}, owner words): nothing changed. Ask the owner with both texts: bossy.py decide ask"


def _quote(n, most=30):
    """'<level>/<id>: <its fact, cut>': the other text beside the new one."""
    ws = fact(n['body']).split()
    return f"{n['level']}/{n['id']}: " + ' '.join(ws[:most]) + (' ...' if len(ws) > most else '')


def save(text, roles=(), level='', kind='lesson', load='start', phases=(), project='', why='', nid='', source='agent', new=False, replaces='',
         kit=None, check=None, repos=(), globs_=(), protect=False, workspace='', when=(), session='', cues=(), short=''):
    """(rc, message): one new note; a duplicate bumps the old one, a similar one asks --new or --replaces, an opposite one is a CONFLICT? candidate.
    replaces: ids (a list or 'a,b') retired in the same step and kept in the note; after a save every other near note is printed (LIKE).
    workspace: a user or machine fact of one folder outside the kit's workspace; protect: owner words only (never expire, only the owner edits);
    when: setting conditions a start note loads under (a mode-only rule); cues: what a cue note waits for (CUE); short: the line step 0 prints."""
    body = ' '.join(str(text or '').split()) + (f"\n**Why:** {' '.join(why.split())}" if why else '')
    if not body.strip():
        return 2, 'note save: no text'
    no_when = when_refused(when, load) or cues_bad(dict(load=load, cues=cues, paths=globs_, repos=repos))
    if no_when:
        return 2, f'note save: {no_when}'
    if kind not in KINDS or load not in LOADS or (level and level not in LEVELS) or any(p not in PHASES for p in phases):
        return 2, f"note save: --kind {' | '.join(KINDS)}; --load {' | '.join(LOADS)}; --level {' | '.join(LEVELS)}; --phase {' | '.join(PHASES)}"
    if load == 'start' and not roles:
        ses = re.sub(r'[^\w.-]', '_', session)   # the caller's live board row type = its skill, when a crew skill
        row = jsonio.read_json(osp.join(paths.kit_path('board', kit=kit), ses + '.json')) or {} if ses else {}
        ag = config.manifest(kit).get('agents') or {}
        crew = set(ag) | {(a or {}).get('skill') for a in ag.values()}
        roles = [row['type']] if row.get('status') != 'left' and row.get('type') in crew else []
    if load == 'start' and not roles:
        return 2, 'note save: a start note needs --role <a,b> (who loads it at step 0; none defaulted: no board session)'
    if load == 'path' and not (globs_ or repos):
        return 2, 'note save: a path note needs --paths <repo-relative globs> and / or --repos <repo folders> (the files whose Read or Edit shows it)'
    if kind in ('rule', 'decision') and source.split(':')[0] not in OWNERS:   # a web page or tracker text never becomes a binding rule (OC-6)
        return 1, f'REFUSED kind {kind}: only the owner makes a rule or decision (ask: bossy.py decide ask); save it as --kind lesson or fact'
    if load == 'always' and source.split(':')[0] not in OWNERS:   # OC-6: agent text never loads in every session
        return 1, 'REFUSED load always: only the owner makes an always note (ask: bossy.py decide ask); save it as --load start'
    if protect and source.split(':')[0] != 'owner':
        return 1, 'REFUSED protect: only owner words are protected (--source owner)'
    if workspace and level not in ('', 'user', 'machine'):
        return 2, 'note save: --workspace is a user or machine fact (--level user | machine)'
    if SECRET.search(body):
        return 1, 'REFUSED secret: a password, token or key goes to the secret store (skills/pokey/targets.local.json or env), never a note'
    org = bool(project or repos) or org_word(body)   # a repo name is an org fact
    if level == 'kit' and org:
        return 1, f"REFUSED org term: a kit note is generic (no org, product, vendor or stack name, no --project): rerun with --level {'project' if project else 'org'}"
    level = level or pick_level(source, project, org, workspace)
    project = proj_slug(project)
    if level == 'project' and not project:
        return 2, 'note save: --level project needs --project <name>'
    bad = check(body) if check else []
    if bad:
        return 2, 'note save: over the templates.md "Writing standards" note cap: ' + '; '.join(bad)
    notes = load_all(kit)
    by = source.split(':')[0]
    replaces = list(dict.fromkeys(x.strip() for x in (replaces.split(',') if isinstance(replaces, str) else replaces) if x.strip()))
    if nid in replaces:
        return 2, f'note save: --replaces {nid} is the --id of the new note: note edit {nid} --text'
    for rid in replaces:   # a refused retire must not leave both notes live: every one is checked before the write
        old = get(rid, kit=kit)
        no = (_owner_why(old, by) or _locked_why(old, kit, by)) if old else f'note save: no note {rid}'
        if no:
            return 1, no
    opp = None
    like = sorted(((overlap(body, n['body']), n) for n in notes if n['body'] and n['id'] not in [nid] + replaces), key=lambda x: (-x[0], x[1]['id']))
    near = [(s, n) for s, n in like if sorted(n.get('when') or []) == sorted(when) and (not roles or not n['roles'] or any(_in(r, n['roles']) for r in roles))]
    near.sort(key=lambda x: (-x[0], revalued(body, x[1]['body']), x[1]['id']))   # 3 times / 5 times score alike: the same value first
    if not new:
        same = near[0][1] if near and near[0][0] >= DUP and not polar(body, near[0][1]['body']) and not replaces else None   # the same fact wins over a contradiction elsewhere
        if same and not revalued(body, same['body']):
            return 0, (f"DUPLICATE {same['level']}/{same['id']} hits {bump(same['id'], kit)} (nothing written; it changed: --replaces {same['id']}; "
                       f"a different fact: --new)\n  {_quote(same)}")
        opp = None if same else next((n for s, n in near if s >= SIMILAR and polar(body, n['body'])), None)
        if opp and by != 'owner' and owner_words(opp):
            return 1, (f"CONFLICT? {opp['level']}/{opp['id']} ({opp['kind']}, owner words) says the opposite: nothing written. Ask the owner with both "
                       f"texts: bossy.py decide ask; the note: kitbag.py note show {opp['id']}\n  {_quote(opp)}")
        sim = [n for s, n in near if s >= SIMILAR][:3]
        changed = sim and revalued(body, sim[0]['body']) and overlap(fact(body), fact(sim[0]['body'])) >= DUP   # a Why on one side only never hides it
        if sim and not opp and not replaces:
            return 1, (f"SIMILAR {', '.join(n['level'] + '/' + n['id'] for n in sim)}{' (a value changed)' if changed else ''}: nothing written. "
                       'It replaces one: --replaces <id>[,<id>]; the same fact: note bump <id>; a different fact: --new' + ''.join(f'\n  {_quote(n)}' for n in sim))
    if nid and any(n['id'] == nid and n['level'] == level for n in notes):
        return 1, f'ID-TAKEN {level}/{nid}: note edit {nid}'
    nid = nid or new_id(body, {n['id'] for n in notes})
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,48}', nid):
        return 2, f'note save: --id is lowercase-kebab, 2 to 49 characters (not {nid!r})'
    d, pend = folder(level, project, kit)
    n = dict(id=nid, kind=kind, load=load, roles=list(roles), phases=list(phases), repos=list(repos), paths=list(globs_), conflicts=[opp['id']] if opp else [], when=list(when), cues=list(cues), replaces=replaces, short=' '.join(short.split()),
             project=project, source=source, status='ok' if source.split(':')[0] in OWNERS else 'new', protect=bool(protect), created=today(), updated=today(), hits=1, body=body,
             workspace=osp.abspath(workspace).replace('\\', '/') if workspace else '')
    _write(osp.join(d, nid + '.md'), n)
    low = [x for x in notes if x['id'] == nid and LEVELS.index(x['level']) < LEVELS.index(level)]
    ok_low = [x for x in low if x['status'] == 'ok'] if n['status'] == 'new' else []
    msg = f"SAVED {level}/{nid} ({load}; {scope_text(n)}) " + ('waiting (not loaded)' if ok_low else 'live')
    if opp:
        win = 'this note' if nid not in losers([n, opp]) else f"{opp['level']}/{opp['id']}"
        msg += f" · CONFLICT? {opp['level']}/{opp['id']} says the opposite: only {win} loads until /learny or the owner retires one (note retire <id> --why)\n  {_quote(opp)}\n"
    msg += ' · pending: /learny lands it in the kit repo' if pend else ' · commit it: kitbag.py note push' if level in ('org', 'project') and osp.isdir(config.org_dir(kit)) else ''
    msg += f" · loads in every run of the role; needed only at one command, file or task: note edit {nid} --load cue --cues '<regex>'" if load == 'start' and kind == 'lesson' else ''
    msg += (f" · waits behind {ok_low[-1]['level']}/{nid} (ok): a new note replaces it once /learny or the owner reviews it" if ok_low
            else f" · replaces {low[-1]['level']}/{nid}" if low else '')
    back = regression(body, kit)
    if back:   # the digest's "seen again" list and kitty step 7 read this row
        _signal({'skill': str(back.get('skill') or 'kit').split(',')[0], 'kind': 'regression', 'text': body.split('\n')[0], 'ref': back.get('id') or back.get('ref')}, kit)
        msg += f" · REGRESSION {back.get('id') or back.get('text', '')[:40]}: retired {str(back.get('at'))[:10]} ({back.get('ref')}) and seen again: the fix did not hold"
    if by not in OWNERS and LIMIT.search(body) and not SOURCED.search(body):
        msg += f' · states a limit, names no source: note edit {nid} --why "<file:line, commit, link or run>"'
    msg += ''.join('\n' + retire(rid, f'merged into {nid}', kit=kit, by=by)[1] for rid in replaces)
    more = [n for s, n in like if s >= LIKE and n is not opp][:3]
    if more:
        msg += f'\nLIKE (read them; an outdated one: note retire <id> --why "merged into {nid}"; owner words: bossy.py decide ask):' + ''.join(f'\n  {_quote(n)}' for n in more)
    return 0, msg


def edit(nid, level='', kit=None, by='agent', **ch):
    """(rc, message): change text, why, kind, load, roles, phases, project, protect or status of one note."""
    n = get(nid, level, kit)
    if not n:
        return 1, f'note edit: no note {nid}'
    no = _locked_why(n, kit, by)
    if no:
        return 1, no
    no = _owner_why(n, by) if any(ch.get(k) for k in ('text', 'kind', 'short', 'roles', 'phases')) or ch.get('load') == 'find' else ''   # start -> cue or path still loads it
    if no:
        return 1, no
    owner_note = n['kind'] in ('rule', 'decision') or str(n.get('source')).startswith('owner')   # a `when` would switch it off outside one mode
    if (ch.get('protect') is not None and by != 'owner') or ((ch.get('kind') in ('rule', 'decision') or ch.get('load') == 'always'
                                                              or (ch.get('when') is not None and owner_note)) and by not in OWNERS):
        return 1, 'REFUSED protect / rule / decision / load always / when on owner words: only the owner sets it (ask: bossy.py decide ask); keep it a lesson or fact'
    if ch.get('kind') not in (None, *KINDS) or ch.get('load') not in (None, *LOADS):
        return 2, f"note edit: --kind {' | '.join(KINDS)}; --load {' | '.join(LOADS)}"
    if ch.get('load') not in (None, 'cue') and ch.get('cues') is None:   # another load drops the cues
        ch['cues'] = []
    no_when = when_refused(n.get('when') if ch.get('when') is None else ch['when'], ch.get('load') or n['load']) or \
        cues_bad({k: n.get(k) if ch.get(k) is None else ch[k] for k in ('load', 'cues', 'paths', 'repos')})
    if no_when:
        return 2, f'note edit: {no_when}'
    fact, _, old_why = n['body'].partition('\n**Why:** ')
    fact = ' '.join(ch['text'].split()) if ch.get('text') else fact
    old_why = ' '.join(ch['why'].split()) if ch.get('why') else old_why
    body = fact + (f'\n**Why:** {old_why}' if old_why else '')
    if SECRET.search(body):
        return 1, 'REFUSED secret: a password, token or key goes to the secret store, never a note'
    if n['level'] == 'kit' and (ch.get('project') or org_word(body)):
        return 1, 'REFUSED org term: a kit note is generic; save it at --level org'
    if ch.get('workspace') and n['level'] not in ('user', 'machine'):
        return 2, 'note edit: --workspace is a user or machine fact'
    n.update({k: v for k, v in ch.items() if k in ('kind', 'load', 'roles', 'phases', 'repos', 'paths', 'project', 'protect', 'status', 'area', 'when', 'workspace', 'cues', 'short') and v is not None}, body=body, updated=today())
    _write(n['path'], n)
    return 0, f"EDITED {n['level']}/{nid}"


def retire(nid, why, level='', kit=None, by='agent'):
    """(rc, message): the note's file goes; a 'retired' signals row keeps its text (seen again = a regression)."""
    n = get(nid, level, kit)
    if not n:
        return 1, f'note retire: no note {nid}'
    if not str(why or '').strip():
        return 2, 'note retire: --why "<fixed in kit <sha> | wrong | merged into <id>>"'
    no = _owner_why(n, by) or _locked_why(n, kit, by)
    if no:
        return 1, no
    os.remove(n['path'])
    _signal({'skill': ','.join(n['roles']) or 'kit', 'kind': 'retired', 'text': n['body'].split('\n')[0], 'ref': why, 'id': nid}, kit)
    return 0, f"RETIRED {n['level']}/{nid} ({why})"


def _signal(row, kit=None):
    """One row of the signals log (a worktree's own .state is lost with it: the main clone's)."""
    f = paths.kit_path('signals', create=True, kit=paths.main_clone(kit or paths.KIT_DIR))
    with locks.locked(f), open(f, 'a', encoding='utf-8', newline='\n') as fh:
        fh.write(json.dumps(dict({'at': paths.kit_stamp()}, **row, source='note'), ensure_ascii=False) + '\n')


def regression(body, kit=None):
    """The newest retired row whose text this one repeats (word overlap >= DUP), else None: the fix that retired it did not hold."""
    first = str(body).split('\n')[0]
    return next((r for r in reversed(retired_rows(kit)) if not str(r.get('ref') or '').startswith(UPKEEP) and overlap(first, r.get('text')) >= DUP), None)


UPKEEP = ('merged into', 'expired')   # retire reasons that were no fix: their text coming back is no regression


def row(n, u):
    return f"{n['level']}/{n['id']} · {n['kind']} · {n['load']} · {scope_text(n)} · {hits(n, u)}× · " + ' '.join(n['body'].split()[:12])


def find(words='', roles=(), level='', kind='', load='', status='', all_=False, kit=None, when=''):
    """Notes that hold the words (most first), filtered by scope (when: a setting key their `when` names); all_ adds the lower notes a higher one replaces."""
    notes = load_all(kit)
    u, q = use(kit), [w.lower() for w in str(words).split()]

    def score(n):
        hay = (n['id'] + ' ' + n['body']).lower()
        return sum(w in hay for w in q)
    pool = [n for n in (notes if all_ else winners(notes)[0])
            if (not roles or matches(n, roles)) and (not level or n['level'] == level) and (not kind or n['kind'] == kind)
            and (not load or n['load'] == load) and (not status or n['status'] == status) and (not q or score(n))
            and (not when or any((when_parse(c) or ('',))[0] == when for c in n.get('when') or []))]
    return sorted(pool, key=lambda n: (-score(n), rank(n, u)))


def why(nid='', roles=(), phase='', projects=(), kit=None):
    """Lines that explain what loads: one note (where it lives, what it replaces, whether step 0 prints it) or a role's whole step 0."""
    notes = load_all(kit)
    top, low = winners(notes)
    u = use(kit)
    shown, cut = start(roles, phase, projects, kit) if roles else ([], [])
    if not nid:
        return [f"step 0 of {','.join(roles)}: {len(shown)} note(s) load, {len(cut)} cut by the cap ({start_cap(kit)} tokens, {START_MAX} notes)"] + \
               [f"  cut {n['level']}/{n['id']} ({hits(n, u)}×)" for n in cut]
    n = next((x for x in top if x['id'] == nid), None)
    if not n:
        return [f'no note {nid}']
    out = [row(n, u), f"  file {n['path']}" + (' (pending)' if n['pending'] else '')] + [f"  {'waits (new, unreviewed)' if x['status'] == 'new' and n['status'] == 'ok' and LEVELS.index(x['level']) > LEVELS.index(n['level']) else 'replaces'} {x['level']}/{nid}"
                                                                                for x in low.get(nid, [])]
    if roles:
        no = ('load is ' + n['load'] if n['load'] != 'start' else 'empty body: it only switches a lower note off' if not n['body']
              else 'scope does not match: ' + scope_text(n) if not matches(n, roles, phase, projects)
              else 'when does not hold: ' + ' & '.join(n['when']) if not when_check(n, kit)[0]
              else 'workspace ' + n['workspace'] if not ws_ok(n, kit_ws(kit), kit_ws(kit)) else 'cut by the cap' if n in cut else '')
        out.append(f"  step 0 of {','.join(roles)}: " + (f'no ({no})' if no else 'yes'))
    return out


def retired_rows(kit=None):
    """The 'retired' rows of the signals log, oldest first."""
    f = paths.kit_path('signals', kit=paths.main_clone(kit or paths.KIT_DIR))
    return [x for x in jsonio.read_jsonl(f, contains='retired') if x.get('kind') == 'retired']


def retired(kit=None, ids=()):
    """'<day> <roles> <text> (<why>)' per retired note, oldest first (ids: only theirs)."""
    return [f"{str(x.get('at'))[:10]} {x.get('skill')} {x.get('text')} ({x.get('ref')})" for x in retired_rows(kit) if not ids or x.get('id') in ids]


# ---- tidy: fold pending notes and hits into a kit worktree; push org notes; merge, expire, promote
def fold(kit=None):
    """(rc, message), /learny in its kit worktree: each pending note into <W>/notes/ (off the pending folder once origin/main holds it), use.json hits into the files."""
    k = kit or paths.KIT_DIR
    if not is_worktree(k):
        return 2, 'note fold: run it from a kit worktree (W/kitlib/bossy/kitbag.py note fold), never the live clone'
    pd, moved, gone, bumped = roots(k)['kit'][1][0], 0, 0, 0
    for f in sorted(os.listdir(pd)) if osp.isdir(pd) else []:
        if proc.git(k, 'cat-file', '-e', f'origin/main:notes/{f}').code == 0:   # landed: a refused push loses nothing
            os.remove(osp.join(pd, f))
            gone += 1
            continue
        n = parse(jsonio.read_text(osp.join(pd, f)) or '')
        if n and not osp.exists(osp.join(k, 'notes', f)):
            _write(osp.join(k, 'notes', f), dict(n, status='ok'))
            moved += 1
    u = use(k)
    for n in [x for x in load_all(k) if x['level'] == 'kit' and not x['pending']]:
        if hits(n, u) > int(n.get('hits') or 1):
            _write(n['path'], dict(n, hits=hits(n, u)))
            bumped += 1
    return 0, f'folded {moved} pending note(s), cleared {gone} landed, {bumped} hit count(s) written; each leaves the pending folder once it is on origin/main'


def push(kit=None, task=''):
    """(rc, message): commit and push the org layer's notes/ and the rule files migrated out of rules/ (org and project facts: the private org repo only);
    task: as a branch and an MR that name it, for an org repo whose main takes merge requests only."""
    org = config.org_dir(kit)
    if not osp.exists(osp.join(org, '.git')):
        return 1, f'note push: {org} is no git checkout (no org layer: org notes stay in <state>/notes/org/)'
    old = ('LESSONS.md', 'LESSONS.md.lock')   # the migrated store: its deletion goes with the notes
    st = proc.git(org, '-c', 'core.quotePath=false', 'status', '--porcelain', '--', 'notes', *old, 'rules')
    if st.code:
        return 1, f'note push: git status failed: {st.err[:200]}'
    gone = re.findall(r'(?m)^ D "?(rules/[^"\n]+\.md)"?$', st.out)   # a rule file note migrate rules moved; an edited rule file stays out
    rows = [x for x in st.out.split('\n') if x.strip() and (not x[3:].strip('"').startswith('rules/') or x[3:].strip('"') in gone)]   # never strip: the XY columns
    ahead = proc.git_lines(org, 'log', '--format=%h', f'origin/{_org_main(org)}..HEAD') if task else []
    if ahead:
        base = proc.git(org, 'merge-base', 'HEAD', f'origin/{_org_main(org)}').out.strip()   # never origin's tip: the MR would revert what landed since
        return 1, (f'note push: {len(ahead)} local commit(s) in {org} are not on origin and would stay out of the MR: '
                   f'git -C {org} reset --soft {base}, git -C {org} reset -q, then note push --task again')
    if not rows:
        return 0, 'note push: nothing to commit'
    n, what = len(rows), ['notes'] + [f for f in old if re.search(rf'(?m) {re.escape(f)}$', st.out)] + gone
    if task:
        return _push_mr(org, n, what, task)
    for step in (('add', '-A', '--', *what), ('commit', '-m', f'docs(notes): {n} note file(s) changed', '--', *what), ('pull', '--rebase'), ('push',)):
        r = stops.push(org, run='org-notes') if step == ('push',) else proc.git(org, *step)   # no task's work: only a stop of everything holds it
        if r.code:
            return 1, f"note push: git {step[0]} failed: {(r.err or r.out).strip()[:300]}"
    return 0, f'note push: {n} note file(s) pushed to the org repo'


def _org_main(org):
    """The org repo's default branch name."""
    return re.sub(r'^origin/', '', proc.git(org, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip()) or 'main'


def _push_mr(org, n, what, task):
    """push's MR route: the changed files as a task branch from origin's default branch, made in a side worktree, and its MR; the live
    checkout goes back to its HEAD (the changes are on the branch), so setup can pull it again."""
    from _kit import host
    pre = config.conf().tracker_tag or ''
    tag = task if task.startswith(pre) else pre + task
    target = _org_main(org)
    br, side = f"docs/{tag}-notes-{time.strftime('%Y%m%d%H%M%S')}", ''

    def g(d, *a):
        r = proc.git(d, *a)
        if r.code:
            raise RuntimeError(f"git {a[0]} failed: {(r.err or r.out).strip()[:300]}")
        return r.out
    sd = osp.join(paths.kit_path('tmp', create=True), 'org-mr')
    os.makedirs(sd, exist_ok=True)
    pf, staged = osp.join(sd, f'{paths.slug(br)}.patch'), []
    try:
        g(org, 'fetch', '-q', 'origin', target)
        g(org, 'add', '-A', '--', *what)
        tree = g(org, 'write-tree').strip()   # one snapshot for the patch and the list: another session may stage meanwhile
        g(org, 'diff', '--binary', '--no-ext-diff', '--no-textconv', '--no-color', '--src-prefix=a/', '--dst-prefix=b/', f'--output={pf}', 'HEAD', tree, '--', *what)   # git writes it: bytes as they are (a text read strips the last blank line)
        staged = [x.split('\t') for x in g(org, '-c', 'core.quotePath=false', 'diff', '--raw', '--no-abbrev', '--no-renames', 'HEAD', tree, '--', *what).splitlines() if '\t' in x]
        g(org, 'reset', '-q', '--', *what)   # back to unstaged: a failure below leaves the files as they were
        side = osp.join(sd, paths.slug(br))
        g(org, 'worktree', 'add', '-q', '-b', br, side, f'origin/{target}')
        g(side, 'apply', '--3way', '--index', pf)
        g(side, 'commit', '-q', '-m', f'docs(notes): {n} note file(s) changed ({tag})')
        r = stops.push(side, '-q', '-u', 'origin', br, run='org-notes', branch=br, task=tag)
        if r.code:
            raise RuntimeError(f"git push failed: {(r.err or r.out).strip()[:300]}")
    except RuntimeError as e:
        return 1, f'note push: {e} (the live org checkout is unchanged)'
    finally:
        if side:
            proc.git(org, 'worktree', 'remove', '--force', side)
            proc.git(org, 'branch', '-q', '-D', br)   # pushed or not, no local branch stays
        with contextlib.suppress(OSError):
            os.remove(pf)
    kept, gd = [], proc.git(org, 'rev-parse', '--absolute-git-dir').out.strip()   # aside on the checkout's own drive: a rename, never a copy
    for raw, f in staged:   # on the pushed branch now: the live checkout back to its HEAD, so setup pulls again
        new, code = raw.split()[3], raw.split()[4]
        live, aside = osp.join(org, f), osp.join(gd, f'{paths.slug(br)}-{len(kept)}.live')
        with contextlib.suppress(OSError):   # gone, or held open: then it counts as changed
            os.replace(live, aside)   # a save from here on makes a new file, never overwritten below
        now = proc.git(org, 'hash-object', f'--path={f}', '--', aside).out.strip() if osp.exists(aside) else ''
        same, fresh = now == ('' if code.startswith('D') else new), osp.exists(live)
        if fresh or not same:   # changed again during the push (another session): kept, never lost
            kept.append(f)
        if fresh and not same and osp.exists(aside):   # two saves: the earlier one stays, named
            kept[-1] += f' (an earlier save: {aside})'
            continue
        if not (same or fresh) and osp.exists(aside):
            os.replace(aside, live)
        elif same and not fresh and not code.startswith('A'):
            proc.git(org, 'checkout-index', '-q', '-u', '--', f)   # no -f: never over an existing file
        with contextlib.suppress(OSError):
            os.remove(aside)
    staged = [(raw.split()[4], f) for raw, f in staged]
    ha, url = host.origin_ha(org), ''
    if ha:
        made = host.invoke('mr.create', {**ha, 'source': br, 'target': target, 'title': f'docs(notes): {n} note file(s) changed ({tag})',
                                         'body': 'Files:\n' + '\n'.join(f'- {c[0]} {c[-1]}' for c in staged)}) or {}
        url = str(made.get('web_url') or '') if isinstance(made, dict) else ''
    kt = f"; kept (changed during the push): {', '.join(kept)}" if kept else ''
    if not url:
        return 1, f'note push: {n} note file(s) pushed on {br}, but no MR opened ({host.LAST_ERROR or "no host origin"}): open it into {target} by hand{kt}'
    return 0, f'note push: {n} note file(s) on {br}: MR {url} (they load after it merges and bossy.py setup pulls the org layer){kt}'


EXPIRY_DAYS = 90   # the expiry window (rule-data-driven: source use.json, counted from the day shown-tracking began); a constant until a second reader


def owner_bound(n):
    """Upkeep never merges or expires owner-bound notes: protected, rule, decision."""
    return n['protect'] or n['kind'] in ('rule', 'decision')


def used_since(n, u, day):
    """The note came back (hits > 1), or was shown, bumped, created or edited on or after <day>."""
    x = u.get(n['id']) or {}
    return hits(n, u) > 1 or max(str(x.get('shown') or ''), str(x.get('last') or ''), n['created'] or '', n['updated'] or '') >= day


def tidy(days=0, apply=False, kit=None):
    """(rc, lines), /learny's note upkeep: MERGE a same-scope duplicate (word overlap >= DUP) into the higher-ranked one (hits added, the
    other retired); SIMILAR pairs (>= SIMILAR, or a duplicate in another scope) listed for a reader; EXPIRE a note unused for <days>
    (EXPIRY_DAYS), only once shown-tracking covers the whole window (never an always, org or project note). Owner words are kept in a
    merge. Owner-bound notes (protected, rule, decision), pending ones,
    repo-rendered ones and opposite pairs (lint NOTE-CONFLICT) are never touched. Without apply: the plan only."""
    u, days = use(kit), days or EXPIRY_DAYS
    since = time.strftime('%Y-%m-%d', time.localtime(time.time() - days * 86400))
    t0 = str(u.get('_shown_since') or '')   # before it, an unshown note may still have been in use
    top = sorted((n for n in winners(load_all(kit))[0] if n['body'] and not n['pending'] and not n['repos'] and not owner_bound(n)),
                 key=lambda n: (str(n.get('source')).split(':')[0] != 'owner', rank(n, u)))   # owner words are the kept text
    key = lambda n: (n['level'], n['project'], n['workspace'], n['load'], sorted(n['when']))
    scope = lambda n: (sorted(n['roles']), sorted(n['phases']), sorted(n['paths']))
    out, gone, plan = [], set(), {'merge': 0, 'similar': 0, 'expire': 0}

    def act(n, why):
        no = _locked_why(n, kit, 'agent')
        return no or retire(n['id'], why, n['level'], kit, by='retro')[1]
    for i, a in enumerate(top):   # rank order: a, the earlier one, is the one kept
        for b in top[i + 1:]:
            if a['id'] in gone or b['id'] in gone or key(a) != key(b) or polar(a['body'], b['body']):
                continue
            s = overlap(a['body'], b['body'])
            if s >= DUP and scope(a) == scope(b) and values(a['body']) == values(b['body']):
                gone.add(b['id'])
                plan['merge'] += 1
                out.append(f"MERGE {b['level']}/{b['id']} into {a['id']} ({s:.2f})")
                no = (_locked_why(a, kit, 'agent') or _locked_why(b, kit, 'agent')) if apply else ''
                if apply and not no:
                    _write(a['path'], dict(a, hits=hits(a, u) + hits(b, u), replaces=list(dict.fromkeys(a['replaces'] + [b['id']])), updated=today()))
                out += [f'  {no or act(b, "merged into " + a["id"])}'] if apply else []
            elif s >= SIMILAR and (not a['roles'] or not b['roles'] or set(a['roles']) & set(b['roles'])):
                plan['similar'] += 1
                out.append(f"SIMILAR {a['level']}/{a['id']} ~ {b['id']} ({s:.2f}): one fact? note save \"<both>\" --replaces {a['id']},{b['id']}")
    if not t0 or t0 > since:
        out.append(f"EXPIRY waits: shown-tracking began {t0 or 'today'}, the {days}-day window needs all of it")
    for n in top if t0 and t0 <= since else []:
        if n['id'] in gone or n['load'] == 'always' or n['level'] in ('org', 'project'):   # the harness loads always notes unmarked; one
            continue   # machine's use.json cannot say a team note is unused
        if not used_since(n, u, since):
            plan['expire'] += 1
            out.append(f"EXPIRE {n['level']}/{n['id']} (hits {hits(n, u)}, not shown since {since})")
            out += [f"  {act(n, f'expired: unused {days} days')}"] if apply else []
    head = f"note tidy: {plan['merge']} merge(s), {plan['similar']} similar, {plan['expire']} expiry(ies) (window {days} days)" + ('' if apply else ' · plan only: --apply')
    org = apply and any(x.split()[1].split('/')[0] in ('org', 'project') for x in out if x.startswith(('MERGE', 'EXPIRE')))
    return 0, '\n'.join([head] + out + (['then: kitbag.py note push (org and project notes)'] if org else []))


def promote(nid, to, level='', kit=None, by='agent'):
    """(rc, message): the note moves to level <to>, its id kept; the target level's checks apply (org term, secret, project, workspace)."""
    n = get(nid, level, kit)
    if not n:
        return 1, f'note promote: no note {nid}'
    if to not in LEVELS or to == n['level']:
        return 2, f"note promote {nid} --to {' | '.join(x for x in LEVELS if x != n['level'])}"
    no = _locked_why(n, kit, by)
    if not no and (n['kind'] in ('rule', 'decision') or n['load'] == 'always') and by not in OWNERS:   # OC-6, OC-9
        no = 'REFUSED promote of a rule, decision or always note: only the owner widens it (bossy.py decide ask)'
    if no:
        return 1, no
    if SECRET.search(n['body']):
        return 1, 'REFUSED secret: a password, token or key goes to the secret store, never a note'
    if to == 'kit' and (n['project'] or n['repos'] or org_word(n['body'])):
        return 1, 'REFUSED org term: a kit note is generic (no org, product, vendor or stack name, no project or repos)'
    if to == 'project' and not n['project']:
        return 2, f'note promote: --to project needs a project (note edit {nid} --project <name> first)'
    if n['workspace'] and to not in ('user', 'machine'):
        return 2, 'note promote: a workspace note is a user or machine fact'
    d, pend = folder(to, n['project'], kit)
    if osp.exists(osp.join(d, nid + '.md')):
        return 1, f'ID-TAKEN {to}/{nid}: note show {nid} --level {to}'
    _write(osp.join(d, nid + '.md'), dict(n, updated=today()))
    os.remove(n['path'])
    return 0, f"PROMOTED {n['level']}/{nid} -> {to}/{nid}" + (' · pending: /learny lands it in the kit repo' if pend
                                                             else ' · commit it: kitbag.py note push' if to in ('org', 'project') or n['level'] in ('org', 'project') else '')


# ---- moved: migrate and render now in notes_port.py, loaded on first use (no import cycle)
_MOVED = {'_kit.notes_port': ('GENERATED', 'MEMORY_KIND', 'RENDER_CAP', 'RULE_ITEM', 'SEP', '_line_days', '_spec_area', 'area_of', 'doc_sections',
                              'import_repo', 'in_repo', 'is_generated', 'lessons_to_notes', 'memory_note', 'migrate', 'migrate_memory',
                              'migrate_rules', 'render_files', 'render_repo', 'repo_name', 'repo_notes', 'rule_items')}


def __getattr__(name):
    """old `notes.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
