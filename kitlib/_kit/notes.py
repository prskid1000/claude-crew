"""notes: the kit's notes store: one fact per file, levels kit < org < project < user < machine (the same id at a higher level replaces the lower note).
Usage: python -X utf8 kitlib/bossy/kitbag.py note save|find|show|list|edit|bump|retire|promote|why|inject|fold|tidy|push|migrate|render (kitbag_note.py holds the CLI).
Inputs: <kit>/notes/*.md (kit), <org>/notes/org/*.md (org) and <org>/notes/project/<p>/*.md (project) in the private org repo only (no org
layer: <state>/notes/org/, <state>/notes/project/<p>/), <state>/notes/user/, <state>/notes/machine/ (never pushed),
<state>/notes/pending/ (a kit note saved on the live clone, until /learny folds it), <state>/notes/use.json (hits, last bump, last shown day).
Hooks: guard_client.py (Read) and guard.py (Edit / Write) inject_path, ctx_hook.py inject_live, bossy health view + reset_seen (compact) + bound (the main session's role-bound always notes).
Outputs: note files, use.json, one 'retired' signals row per retired note (a save of its text again: a 'regression' row), <cache>/notes-index.json, <cache>/guard-reads/<session>-<agent>.notes*
(seen once per agent), <kit>/rules/notes/ (the harness view: role-less always notes and path rules, git-ignored); render: a product repo's CLAUDE.md and area files.
Exit codes: 0 ok · 1 refused, similar or not found · 2 usage.
Sections: L17-155 model · L158-417 select · L420-590 hook · L593-911 write · L914-1045 tidy · L1048-1349 migrate ·
  L1352-1467 render"""
import json, os, re, time
import os.path as osp

from _kit import config, fmt, jsonio, locks, log, net, paths, proc

# ---- model: files, levels, front matter, hits
LEVELS = ('kit', 'org', 'project', 'user', 'machine')   # low -> high; org and project: the private org repo only; user, machine: never pushed
KINDS = ('rule', 'decision', 'lesson', 'fact', 'preference')   # rank order
LOADS = ('always', 'start', 'path', 'find')
LISTS = ('roles', 'phases', 'repos', 'paths', 'conflicts', 'when')   # repos: repo folder names; paths: repo-relative globs; conflicts: ids an open contradiction pairs it with; when: setting conditions (AND)
PHASES = ('code', 'local', 'ship')
START_CAP, START_MAX, ROLE_CAP = 1500, 25, 40   # step-0 tokens (default of notes.cap.start) and notes; start notes one role matches per level
DUP, SIMILAR = 0.6, 0.35   # word-set overlap: the same fact / a near one
OWNERS = ('owner', 'retro', 'migrated')   # sources whose notes start reviewed (status ok)
SECRET = re.compile(r'(?i)\b(?:passw(?:or)?d|pwd|token|secret|api[-_ ]?key|private[-_ ]?key)\b\s*[:=]\s*\S{6,}|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:ghp|glpat|xox[bap])[-_][\w-]{16,}')
STOP = frozenset('a an the and or of to in on for with is are be it its this that at by as from then than into one each'.split())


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
            n[key] = [x.strip().strip('"\'') for x in re.sub(r'^\[|\]$', '', v).split(',') if x.strip()]   # a glob may hold [ ]
        elif key == 'protect':
            n[key] = v.lower() == 'true'
        elif key == 'hits':
            n[key] = int(v) if v.isdigit() else 1
        else:
            n[key] = v.strip('"\'')
    n['body'] = m.group(2).replace('\r', '').strip()
    return n if n.get('id') else None


def render(n):
    fm = [f"id: {n['id']}", f"kind: {n['kind']}", f"load: {n['load']}"] + [f"{k}: [{', '.join(n[k])}]" for k in LISTS if n.get(k)]
    fm += [f'project: "{n["project"]}"'] if n.get('project') else []
    fm += [f"area: {n['area']}"] if n.get('area') else []
    fm += [f'workspace: "{n["workspace"]}"'] if n.get('workspace') else []
    fm += [f"source: {n.get('source') or 'agent'}"] + (['status: new'] if n.get('status') == 'new' else []) + (['protect: true'] if n.get('protect') else [])
    fm += [f"created: {n['created']}", f"updated: {n['updated']}", f"hits: {int(n.get('hits') or 1)}"]
    return '---\n' + '\n'.join(fm) + '\n---\n' + n['body'].strip() + '\n'


def load_all(kit=None):
    """Every note with its level, path and pending flag; a pending kit note already tracked is listed once (the tracked file)."""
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
    home = kit_ws(kit)
    top = winners([n for n in load_all(kit) if ws_ok(n, ws_norm(ws) or home, home)])[0]   # another folder's note never hides this one's
    out = losers(top)
    return [n for n in top if n['id'] not in out]


def use_file(kit=None):
    return osp.join(state_dir(kit), 'use.json')


def use(kit=None):
    u = jsonio.read_json(use_file(kit), {})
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
    u, one = use(kit), lambda n: line(dict(n, body=n['body'].split('\n')[0]), u) + ('\n' + n['body'].split('\n', 1)[1] if '\n' in n['body'] else '')   # a table keeps its lines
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


def start_text(roles, phase='', projects=(), kit=None, cap=None, ws='', over=None, held=False):
    """What `note inject --event start` prints ('' when the roles have no note): their bound always notes, then the capped start notes;
    held: the bound ones by id only (the main session: health's start context holds them, a compaction re-injects them)."""
    al = bound(roles, phase, projects, kit, ws)
    if held and al:
        ids = [m.group(1) for m in (re.match(r'- \[([\w-]+)\]', x) for x in al) if m]
        al = [f"({len(ids)} bound rules: in full in your SessionStart context, once; one: kitbag.py note show <id>) {', '.join(ids)}"]
    out, cut = start(roles, phase, projects, kit, cap, ws=ws, over=over)
    if not al and not out and not cut:
        return ''
    more = [f"({len(cut)} more, lower rank: kitbag.py note find " + (f"--role {','.join(roles)})" if roles else '<words>)')] if cut else []
    return '\n'.join([f"## notes: {', '.join(roles) or ws}"] + al + out + more)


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


def _dirs(kit=None):
    """Every note folder (each project's too): a saved, moved or removed note changes one's mtime."""
    out = []
    for lv, ds in roots(kit).items():
        for d, _ in ds:
            out += [d] + ([osp.join(d, p) for p in sorted(os.listdir(d)) if osp.isdir(osp.join(d, p))] if lv == 'project' and osp.isdir(d) else [])
    return out


def index(kit=None):
    """<cache>/notes-index.json, what the hooks read (no note file opened): path notes (not rules: the harness loads those) and
    always / start notes, ranked; rebuilt when a note folder changed since."""
    f, ds, t0 = osp.join(paths.kit_path('cache', kit=kit), 'notes-index.json'), _dirs(kit), time.time()
    old = jsonio.read_json(f)
    if isinstance(old, dict) and old.get('dirs') == ds and max(map(_mt, ds), default=0) < old.get('built', 0):
        return old
    u = use(kit)
    ent = lambda n: dict(id=n['id'], roles=n['roles'], line=line(n, u), tok=fmt.tokens(line(n, u)), at=_mt(n['path']), day=n['created'])
    top = sorted((n for n in live_notes(kit) if n['body']), key=lambda n: rank(n, u))   # the hooks run in the kit's workspace
    idx = {'dirs': ds, 'built': t0, 'path': [dict(ent(n), globs=globs(n)) for n in top if n['load'] == 'path' and n['kind'] != 'rule' and globs(n)],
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


def _seen(who, kit=None):
    """(ids this agent was shown, path-note tokens it got): its seen file, '<id>\\t<tokens | live>' per line."""
    rows = [x.split('\t') for x in (jsonio.read_text(_seen_file(who, kit)) or '').split('\n') if '\t' in x]
    return {r[0] for r in rows}, sum(int(r[1]) for r in rows if r[1].isdigit())


def _show(who, rows, kit=None):
    f = _seen_file(who, kit)
    os.makedirs(osp.dirname(f), exist_ok=True)
    with open(f, 'a', encoding='utf-8', newline='\n') as h:
        h.write(''.join(f'{i}\t{t}\n' for i, t in rows))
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


def _pick(cand, roles, seen, cap, most, room):
    """The candidates in rank order this agent has not seen, whose roles match, inside the call cap, note count and session room."""
    out, used = [], 0
    for e in cand:
        if e['id'] in seen or (e['roles'] and not any(_in(r, e['roles']) for r in roles)):
            continue
        if len(out) >= most:
            break
        if used + e['tok'] > min(cap, room):   # too big for what is left: a smaller one may still fit
            continue
        out.append(e)
        used += e['tok']
    return out


def inject_path(file, who, agent_type='', kit=None, session_cap=SESSION_CAP):
    """The Read / Edit hook text: path notes whose globs match <file> and the agent's roles, once per agent (who = <session>-<agent>), capped."""
    p = osp.abspath(str(file)).replace('\\', '/')
    hits = []
    for i, e in enumerate(index(kit).get('path') or []):
        m = max((len(g.replace('*', '')) for g in e['globs'] if glob_re(g).search(p)), default=-1)
        hits += [(-m, i, e)] if m >= 0 else []
    if not hits or not who:
        return ''
    seen, used = _seen(who, kit)
    got = _pick([e for _, _, e in sorted(hits, key=lambda x: x[:2])], agent_roles(agent_type, kit), seen, INJECT_CAP, INJECT_MAX, session_cap - used)
    if not got:
        return ''
    _show(who, [(e['id'], e['tok']) for e in got], kit)
    return f'NOTES for {osp.basename(p)} (path notes, once per agent):\n' + '\n'.join(e['line'] for e in got)


def inject_live(who, agent_type='', kit=None):
    """The PostToolUse text (ctx_hook.py): always / start notes saved after this agent's first tool call (its step 0 missed them), once each."""
    sf = _seen_file(who, kit, '.notes-start')
    since = _mt(sf)
    if not since:
        os.makedirs(osp.dirname(sf), exist_ok=True)
        open(sf, 'a').close()
        return ''
    day = time.strftime('%Y-%m-%d', time.localtime(since))   # created since: a pull or an edit of an old note is no news
    fresh = [e for e in index(kit).get('live') or [] if e['at'] > since and str(e.get('day')) >= day]
    if not fresh:
        return ''
    got = _pick(fresh, agent_roles(agent_type, kit), _seen(who, kit)[0], LIVE_CAP, LIVE_MAX, LIVE_CAP)
    if not got:
        return ''
    _show(who, [(e['id'], 'live') for e in got], kit)
    return 'NOTES saved since you started (they bind like your step-0 notes):\n' + '\n'.join(e['line'] for e in got)


def reset_seen(who, kit=None):
    """SessionStart source compact: the summary dropped the notes, so path and live notes inject again on their next match."""
    try:
        os.remove(_seen_file(who, kit))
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


def commit_org_terms(revs, terms, root=None):
    """The pre-push 'ORG TERM commit <sha> adds' lines: an org term on an added line of any commit (prepush; land board refuses early)."""
    rx, hits = [], []
    for t in (t.strip() for t in terms if t.strip()):
        stem = t.rstrip('*')
        rx.append((t, re.compile(r'(?<![\w-])' + re.escape(stem) + ('' if t.endswith('*') else r'(?![\w-])'), 0 if stem != stem.lower() else re.I)))
    for r0 in revs if rx else []:
        for line in str(proc.git(root or paths.KIT_DIR, 'show', '--format=', '--unified=0', '--no-color', r0).out or '').splitlines():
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


def save(text, roles=(), level='', kind='lesson', load='start', phases=(), project='', why='', nid='', source='agent', new=False, replaces='',
         kit=None, check=None, repos=(), globs_=(), protect=False, workspace='', when=(), session=''):
    """(rc, message): one new note; a duplicate bumps the old one, a similar one asks --new or --replaces, an opposite one is a CONFLICT? candidate.
    workspace: a user or machine fact of one folder outside the kit's workspace; protect: owner words only (never expire, only the owner edits);
    when: setting conditions a start note loads under (a mode-only rule)."""
    body = ' '.join(str(text or '').split()) + (f"\n**Why:** {' '.join(why.split())}" if why else '')
    if not body.strip():
        return 2, 'note save: no text'
    no_when = when_refused(when, load)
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
    if replaces:   # a refused retire must not leave both notes live
        old = get(replaces, kit=kit)
        no = _locked_why(old, kit, source.split(':')[0]) if old else f'note save: no note {replaces}'
        if no:
            return 1, no
    opp = None
    if not new and not replaces:
        near = sorted(((overlap(body, n['body']), n) for n in notes if n['body'] and n['id'] != nid and sorted(n.get('when') or []) == sorted(when) and (not roles or not n['roles'] or any(_in(r, n['roles']) for r in roles))),
                      key=lambda x: (-x[0], x[1]['id']))
        if near and near[0][0] >= DUP and not polar(body, near[0][1]['body']):   # the same fact wins over a contradiction elsewhere
            n = near[0][1]
            return 0, f"DUPLICATE {n['level']}/{n['id']} hits {bump(n['id'], kit)} (nothing written; a different fact: --new)"
        opp = next((n for s, n in near if s >= SIMILAR and polar(body, n['body'])), None)
        if opp and source.split(':')[0] != 'owner' and (opp['kind'] in ('rule', 'decision') or opp['protect'] or str(opp['source']).startswith('owner')):
            return 1, (f"CONFLICT? {opp['level']}/{opp['id']} ({opp['kind']}, owner words) says the opposite: nothing written. Ask the owner with both "
                       f"texts: bossy.py decide ask; the note: kitbag.py note show {opp['id']}")
        sim = [f"{n['level']}/{n['id']}" for s, n in near if s >= SIMILAR][:3]
        if sim and not opp:
            return 1, f"SIMILAR {', '.join(sim)}: nothing written. The same fact: note bump <id>; it replaces one: --replaces <id>; a different fact: --new"
    if nid and any(n['id'] == nid and n['level'] == level for n in notes):
        return 1, f'ID-TAKEN {level}/{nid}: note edit {nid}'
    nid = nid or new_id(body, {n['id'] for n in notes})
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,48}', nid):
        return 2, f'note save: --id is lowercase-kebab, 2 to 49 characters (not {nid!r})'
    d, pend = folder(level, project, kit)
    n = dict(id=nid, kind=kind, load=load, roles=list(roles), phases=list(phases), repos=list(repos), paths=list(globs_), conflicts=[opp['id']] if opp else [], when=list(when),
             project=project, source=source, status='ok' if source.split(':')[0] in OWNERS else 'new', protect=bool(protect), created=today(), updated=today(), hits=1, body=body,
             workspace=osp.abspath(workspace).replace('\\', '/') if workspace else '')
    _write(osp.join(d, nid + '.md'), n)
    low = [x for x in notes if x['id'] == nid and LEVELS.index(x['level']) < LEVELS.index(level)]
    ok_low = [x for x in low if x['status'] == 'ok'] if n['status'] == 'new' else []
    msg = f"SAVED {level}/{nid} ({load}; {scope_text(n)}) " + ('waiting (not loaded)' if ok_low else 'live')
    if opp:
        win = 'this note' if nid not in losers([n, opp]) else f"{opp['level']}/{opp['id']}"
        msg += f" · CONFLICT? {opp['level']}/{opp['id']} says the opposite: only {win} loads until /learny or the owner retires one (note retire <id> --why)"
    msg += ' · pending: /learny lands it in the kit repo' if pend else ' · commit it: kitbag.py note push' if level in ('org', 'project') and osp.isdir(config.org_dir(kit)) else ''
    msg += (f" · waits behind {ok_low[-1]['level']}/{nid} (ok): a new note replaces it once /learny or the owner reviews it" if ok_low
            else f" · replaces {low[-1]['level']}/{nid}" if low else '')
    back = regression(body, kit)
    if back:   # the digest's "seen again" list and kitty step 7 read this row
        _signal({'skill': str(back.get('skill') or 'kit').split(',')[0], 'kind': 'regression', 'text': body.split('\n')[0], 'ref': back.get('id') or back.get('ref')}, kit)
        msg += f" · REGRESSION {back.get('id') or back.get('text', '')[:40]}: retired {str(back.get('at'))[:10]} ({back.get('ref')}) and seen again: the fix did not hold"
    if replaces:
        msg += '\n' + retire(replaces, f'merged into {nid}', kit=kit, by=source.split(':')[0])[1]
    return 0, msg


def edit(nid, level='', kit=None, by='agent', **ch):
    """(rc, message): change text, why, kind, load, roles, phases, project, protect or status of one note."""
    n = get(nid, level, kit)
    if not n:
        return 1, f'note edit: no note {nid}'
    no = _locked_why(n, kit, by)
    if no:
        return 1, no
    owner_note = n['kind'] in ('rule', 'decision') or str(n.get('source')).startswith('owner')   # a `when` would switch it off outside one mode
    if (ch.get('protect') is not None and by != 'owner') or ((ch.get('kind') in ('rule', 'decision') or ch.get('load') == 'always'
                                                              or (ch.get('when') is not None and owner_note)) and by not in OWNERS):
        return 1, 'REFUSED protect / rule / decision / load always / when on owner words: only the owner sets it (ask: bossy.py decide ask); keep it a lesson or fact'
    if ch.get('kind') not in (None, *KINDS) or ch.get('load') not in (None, *LOADS):
        return 2, f"note edit: --kind {' | '.join(KINDS)}; --load {' | '.join(LOADS)}"
    no_when = when_refused(n.get('when') if ch.get('when') is None else ch['when'], ch.get('load') or n['load'])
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
    n.update({k: v for k, v in ch.items() if k in ('kind', 'load', 'roles', 'phases', 'repos', 'paths', 'project', 'protect', 'status', 'area', 'when', 'workspace') and v is not None}, body=body, updated=today())
    _write(n['path'], n)
    return 0, f"EDITED {n['level']}/{nid}"


def retire(nid, why, level='', kit=None, by='agent'):
    """(rc, message): the note's file goes; a 'retired' signals row keeps its text (seen again = a regression)."""
    n = get(nid, level, kit)
    if not n:
        return 1, f'note retire: no note {nid}'
    if not str(why or '').strip():
        return 2, 'note retire: --why "<fixed in kit <sha> | wrong | merged into <id>>"'
    no = _locked_why(n, kit, by)
    if no:
        return 1, no
    os.remove(n['path'])
    _signal({'skill': ','.join(n['roles']) or 'kit', 'kind': 'retired', 'text': n['body'].split('\n')[0], 'ref': why, 'id': nid}, kit)
    return 0, f"RETIRED {n['level']}/{nid} ({why})"


def _signal(row, kit=None):
    """One row of the signals log (a worktree's own .state is lost with it: the main clone's)."""
    f = paths.kit_path('signals', create=True, kit=paths.main_clone(kit or paths.KIT_DIR))
    with locks.locked(f), open(f, 'a', encoding='utf-8', newline='\n') as fh:
        fh.write(json.dumps(dict({'at': log.kit_stamp()}, **row, source='note'), ensure_ascii=False) + '\n')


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


def retired(kit=None):
    """'<day> <roles> <text> (<why>)' per retired note, oldest first."""
    return [f"{str(x.get('at'))[:10]} {x.get('skill')} {x.get('text')} ({x.get('ref')})" for x in retired_rows(kit)]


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


def push(kit=None):
    """(rc, message): commit and push the org layer's notes/ and the rule files migrated out of rules/ (org and project facts: the private org repo only)."""
    org = config.org_dir(kit)
    if not osp.exists(osp.join(org, '.git')):
        return 1, f'note push: {org} is no git checkout (no org layer: org notes stay in <state>/notes/org/)'
    old = ('LESSONS.md', 'LESSONS.md.lock')   # the migrated store: its deletion goes with the notes
    st = proc.git(org, '-c', 'core.quotePath=false', 'status', '--porcelain', '--', 'notes', *old, 'rules')
    gone = re.findall(r'(?m)^ D "?(rules/[^"\n]+\.md)"?$', st.out)   # a rule file note migrate rules moved; an edited rule file stays out
    rows = [x for x in st.out.split('\n') if x.strip() and (not x[3:].strip('"').startswith('rules/') or x[3:].strip('"') in gone)]   # never strip: the XY columns
    if not rows:
        return 0, 'note push: nothing to commit'
    n, what = len(rows), ['notes'] + [f for f in old if re.search(rf'(?m) {re.escape(f)}$', st.out)] + gone
    for step in (('add', '-A', '--', *what), ('commit', '-m', f'docs(notes): {n} note file(s) changed', '--', *what), ('pull', '--rebase'), ('push',)):
        r = proc.git(org, *step)
        if r.code:
            return 1, f"note push: git {step[0]} failed: {(r.err or r.out).strip()[:300]}"
    return 0, f'note push: {n} note file(s) pushed to the org repo'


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
        return no or retire(n['id'], why, n['level'], kit)[1]
    for i, a in enumerate(top):   # rank order: a, the earlier one, is the one kept
        for b in top[i + 1:]:
            if a['id'] in gone or b['id'] in gone or key(a) != key(b) or polar(a['body'], b['body']):
                continue
            s = overlap(a['body'], b['body'])
            if s >= DUP and scope(a) == scope(b):
                gone.add(b['id'])
                plan['merge'] += 1
                out.append(f"MERGE {b['level']}/{b['id']} into {a['id']} ({s:.2f})")
                no = (_locked_why(a, kit, 'agent') or _locked_why(b, kit, 'agent')) if apply else ''
                if apply and not no:
                    _write(a['path'], dict(a, hits=hits(a, u) + hits(b, u), updated=today()))
                out += [f'  {no or act(b, "merged into " + a["id"])}'] if apply else []
            elif s >= SIMILAR and (not a['roles'] or not b['roles'] or set(a['roles']) & set(b['roles'])):
                plan['similar'] += 1
                out.append(f"SIMILAR {a['level']}/{a['id']} ~ {b['id']} ({s:.2f}): one fact? note save \"<both>\" --replaces {a['id']}, then note retire {b['id']} --why \"merged into <id>\"")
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


# ---- migrate: LESSONS.md, the org layer's, lessons-pending.jsonl -> notes (one-shot; goes with the last migration phase)
def _line_days(repo, rel):
    """The author day of each line of a tracked file ([] when git cannot say)."""
    r = proc.git(repo, 'blame', '--line-porcelain', '--', rel)
    return [time.strftime('%Y-%m-%d', time.gmtime(int(x.split()[1]))) for x in r.out.split('\n') if x.startswith('author-time ')] if r.code == 0 else []


def lessons_to_notes(text, days, source, taken):
    """LESSONS.md text -> (notes, lines that are no lesson): '## a, b' = roles, '### Project: p' = project, '- [local|ship] ' = phases, '(n×)' = hits."""
    roles, project, cur, out, dropped, body_on = [], '', None, [], [], False
    for i, ln in enumerate(text.replace('\r', '').split('\n')):
        if ln.startswith('## '):
            roles, project, cur, body_on = [x.strip() for x in ln[3:].split(',') if x.strip()], '', None, True
        elif ln.startswith('### '):
            m = re.match(r'^### Project:\s*(.+?)\s*$', ln, re.I)
            project, cur = (proj_slug(m.group(1)) if m else ''), None
            dropped += [] if m else [ln]
        elif ln.startswith('- ') and roles:
            body = ln[2:].strip()
            mp = re.match(r'^\[([a-z|]+)\]\s+', body, re.I)
            tags = mp.group(1).lower().split('|') if mp else []
            body = body[mp.end():] if mp else body
            mh = re.search(r'\s*\((\d+)\s*[x×]\)\s*$', body)
            body = body[:mh.start()] if mh else body
            dec, day = roles == ['Decisions'], days[i] if i < len(days) else today()
            cur = dict(id=new_id(body, taken), kind='decision' if dec else 'lesson', load='find' if dec else 'start', roles=[] if dec else roles,
                       phases=tags if tags and all(t in PHASES for t in tags) else [], project=project, source=source, status='ok', protect=dec,
                       created=day, updated=day, hits=int(mh.group(1)) if mh else 1, body=body)
            taken.add(cur['id'])
            out.append(cur)
        elif ln[:1] in (' ', '\t') and ln.strip() and cur:
            cur['body'] += ' ' + ln.strip()
        elif ln.strip() and body_on:
            dropped.append(ln)
    return out, dropped


MEMORY_KIND = {'feedback': 'decision', 'user': 'preference', 'project': 'fact', 'reference': 'fact'}   # harness memory type -> note kind


def memory_note(text, folder_name, workspace, source, home=''):
    """One harness memory file -> (note, refusal): '_global' reference -> machine, other '_global' -> user, a project folder -> user with its
    workspace; feedback = owner words: a protected decision (step 0 in its workspace, else note find); facts and preferences: note find."""
    m = re.match(r'^---\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)$', text or '', re.S)
    if not m:
        return None, 'no front matter'
    fm = dict(re.findall(r'(?m)^\s*(name|description|type|updated):\s*(.*?)\s*$', m.group(1)))
    desc, body = fm.get('description', '').strip('"\''), m.group(2).replace('\r', '').strip()
    body = (desc + '\n' + body).strip() if desc and desc not in body else body
    if SECRET.search(body):
        return None, 'secret: the secret store, never a note'
    if folder_name != '_global' and not workspace:
        return None, f'no folder for {folder_name}/ in MEMORY.md (<!-- notes in {folder_name}/: <path> -->)'
    kind = MEMORY_KIND.get(fm.get('type', ''), 'fact')
    day = (fm.get('updated') or today())[:10]
    nid = re.sub(r'[^a-z0-9-]+', '-', fm.get('name', '').lower()).strip('-')[:49]
    own = folder_name != '_global' and not (home + '/').startswith(ws_norm(workspace) + '/')   # a role-less protected start note loading in the
    # kit's workspace would sit in every kit role's step-0 cap (START-BUDGET): there it is note find
    return dict(id=nid or new_id(body, set()), kind=kind, load='start' if kind == 'decision' and own else 'find', roles=[], phases=[], project='', source=source,
                status='ok', protect=kind == 'decision', created=day, updated=day, hits=1, body=body,
                level='machine' if folder_name == '_global' and fm.get('type') == 'reference' else 'user',
                workspace=workspace.replace('\\', '/') if folder_name != '_global' else ''), ''


def migrate_memory(src, kit=None):
    """(rc, message): the harness memory folder (MEMORY.md + <folder>/*.md) -> user and machine notes; counts per folder, refusals named."""
    if not osp.isfile(osp.join(src, 'MEMORY.md')):
        return 2, f'note migrate memory: no MEMORY.md in {src}'
    wss = dict(re.findall(r'<!--\s*notes in ([^/\s]+)/:\s*(.+?)\s*-->', jsonio.read_text(osp.join(src, 'MEMORY.md')) or ''))
    old, home = {n['id']: n for n in load_all(kit)}, kit_ws(kit)
    out, tot = [], [0, 0, 0, 0]   # in, notes, already there, refused
    for fo in sorted(x for x in os.listdir(src) if osp.isdir(osp.join(src, x))):
        files = sorted(f for f in os.listdir(osp.join(src, fo)) if f.endswith('.md'))
        got, refused, by = 0, [], {}
        for f in files:
            n, why = memory_note(jsonio.read_text(osp.join(src, fo, f)) or '', fo, wss.get(fo, ''), 'migrated:memory', home)
            if not n:
                refused.append(f'{fo}/{f}: {why}')
                continue
            by[n['level']] = by.get(n['level'], 0) + 1
            o = old.get(n['id'])
            if any(x['level'] == n['level'] and x['body'].strip() == n['body'].strip() for x in old.values()):   # migrated before (maybe renamed)
                tot[2] += 1
                continue
            if o:   # another note holds the id: never overwrite or shadow it
                n['id'] = new_id(n['body'], set(old))
            old[n['id']] = dict(n)
            _write(osp.join(folder(n.pop('level'), '', kit)[0], n['id'] + '.md'), n)
            got += 1
        tot = [tot[0] + len(files), tot[1] + got, tot[2], tot[3] + len(refused)]
        out.append(f"{fo}/ -> {', '.join(f'{lv} {c}' for lv, c in sorted(by.items()))}" + (f' (workspace {wss[fo]})' if fo in wss and fo != '_global' else '')
                   + f': {len(files)} in, {got} notes' + ''.join(f'\n  refused: {r}' for r in refused))
    drop = tot[0] - tot[1] - tot[2] - tot[3]
    out.append(f'memory: {tot[0]} in, {tot[1]} notes, {tot[2]} already there, {tot[3]} refused, {drop} dropped')
    return (1 if drop else 0), '\n'.join(out)


RULE_ITEM = re.compile(r'\s*\{#([a-z0-9][a-z0-9-]*)((?:\s+@[\w.-]+(?:,[\w.-]+)*)?)\}')   # {#id} or {#id @role,role}: one rule of a rule file


def rule_items(text):
    """([(id, roles, body)], the lines that stay): a list item or a `##` section whose first line holds {#id [@roles]} is one rule (its
    continuation lines joined, the marker cut); headings, tables and loose text stay in the file."""
    items, keep, cur = [], [], None
    for ln in text.split('\n'):
        m = RULE_ITEM.search(ln) if ln.startswith(('- ', '## ')) else None
        if m:
            head = RULE_ITEM.sub('', ln, count=1)
            cur = [m.group(1), [r for r in m.group(2).replace('@', '').strip().split(',') if r], [head[2:] if ln.startswith('- ') else f'**{head[3:].strip()}**:'],
                   ln.startswith('## ')]
            items.append(cur)
        elif cur and cur[3] and not re.match(r'#{1,2} ', ln):   # a section's text and ### parts, its lines kept (a table stays a table)
            cur[2].append(ln.rstrip())
        elif cur and ln.strip() and ln[:1] in (' ', '\t'):   # an item's indented lines
            cur[2].append(ln.strip())
        else:
            cur = None
            keep.append(ln)
    sep = lambda rest: '\n' if rest.startswith('|') else ' '   # a section that opens with a table: the table on its own lines
    return [(i, r, (b[0] + sep('\n'.join(b[1:]).strip()) + '\n'.join(b[1:]).strip()) if sec else ' '.join(b)) for i, r, b, sec in items], keep


def migrate_rules(files, project='', kit=None, level=''):
    """(rc, message): harness rule files (org layer rules/<f>.md; a path: any rule file) -> protected rule notes: each {#id [@roles]} item one
    note (the rest of the file stays; nothing left but headings: removed), a file without one: one note (id = file name, the body whole);
    path with the paths: globs (all `**/*<repo>/**`: repos), else always (with roles: their step 0, bound); level: project with <project>,
    else <level> (org, user); an id taken at that level, or a {#id} outside an item or section, is refused before any write."""
    k, out, got = kit or paths.KIT_DIR, [], 0
    lv = 'project' if project else level or 'org'
    if lv not in ('org', 'project', 'user'):
        return 2, 'note migrate rules: --level org | user (--project <p>: project)'
    taken = {n['id'] for n in load_all(kit) if n['level'] == lv}   # a higher level's note only shadows the new one
    src = [f if osp.isabs(f) else osp.join(config.org_dir(k), 'rules', f) for f in files]
    parsed, ids = {}, []
    for f in src:   # every check before the first write: a refusal keeps every file
        text = (jsonio.read_text(f) or '').replace('\r', '') if f.endswith('.md') and osp.isfile(f) else None
        m = re.match(r'^---\n(.*?)\n---[ \t]*\n?(.*)$', text or '', re.S)
        gl = re.findall(r'(?m)^\s*-\s*["\']?([^"\'\n]+?)["\']?\s*$', m.group(1)) if m else []
        if text is not None and not (m and re.search(r'(?m)^paths:', m.group(1)) and not gl):   # paths: only as a block list (- "glob")
            items, keep = rule_items(m.group(2) if m else text)
            parsed[f] = (text, m, gl, items, keep)
            ids += [i for i, _, _ in items] or [osp.splitext(osp.basename(f))[0]]
    stray = lambda f: parsed[f][3] and len(RULE_ITEM.findall(parsed[f][1].group(2) if parsed[f][1] else parsed[f][0])) > len(parsed[f][3])
    bad = [f for f in src if f not in parsed or stray(f) or any(i in taken or ids.count(i) > 1 for i in [x for x, _, _ in parsed[f][3]] or [osp.splitext(osp.basename(f))[0]])]
    if not src or bad:
        return 2, (f"note migrate rules <file.md>... [--project <p> | --level user]: {', '.join(bad) or 'no file'} missing, not .md, paths: not a block list, "
                   f'a {{#id}} outside a list item or ## section, or an id taken at {lv}')
    for f in src:
        text, m, gl, items, keep = parsed[f]
        repos = [re.match(r'^\*\*/\*?([\w.-]+)/\*\*$', g) for g in gl]
        day, base = today(), osp.basename(f)
        for nid, roles, body in items or [(osp.splitext(base)[0], [], (m.group(2) if m else text).strip())]:
            n = dict(id=nid, kind='rule', load='path' if gl else 'always', roles=roles, phases=[], repos=[r.group(1) for r in repos] if gl and all(repos) else [],
                     paths=[] if gl and all(repos) else gl, project=proj_slug(project), source=f'migrated:rules/{base}', status='ok', protect=True,
                     created=day, updated=day, hits=1, body=body)
            _write(osp.join(folder(lv, project, k)[0], nid + '.md'), n)
            got += 1
            out.append(f"rules/{base} -> {lv}/{nid} ({n['load']}; roles {','.join(roles) or '-'}; repos {n['repos'] or '-'}; paths {n['paths'] or '-'})")
        if items and any(x.strip() and not x.startswith('#') for x in keep):
            jsonio.write_atomic(f, (text[:m.start(2)] if m else '') + '\n'.join(keep).strip() + '\n')
            out.append(f'rules/{base}: kept without its rules (text outside them)')
        else:
            os.remove(f)
    return 0, '\n'.join(out + [f'rules: {got} in, {got} notes, 0 dropped'])


def migrate(what, kit=None, src=''):
    """(rc, message): 'kit' = <kit>/LESSONS.md -> <kit>/notes/ (a kit worktree); 'org' = the org layer's LESSONS.md and the pending lessons;
    'memory' = the harness memory folder <src> (default ~/.claude/memory)."""
    k = kit or paths.KIT_DIR
    if what == 'memory':
        return migrate_memory(src or osp.join(osp.expanduser('~'), '.claude', 'memory'), k)
    taken, out = {n['id'] for n in load_all(k)}, []
    if what == 'kit':
        if not is_worktree(k):
            return 2, 'note migrate kit: run it from a kit worktree'
        jobs = [(k, 'LESSONS.md', osp.join(k, 'notes'), 'migrated:LESSONS.md')]
    elif what == 'org':
        org = config.org_dir(k)
        jobs = [(org, 'LESSONS.md', '', 'migrated:org/LESSONS.md')]   # '': org, a '### Project:' block -> project
    else:
        return 2, 'note migrate kit | org | memory [<dir>]'
    for repo, rel, dest, source in jobs:
        src = osp.join(repo, rel)
        if not osp.isfile(src):
            out.append(f'{src}: absent, nothing to migrate')
            continue
        notes, dropped = lessons_to_notes(jsonio.read_text(src) or '', _line_days(repo, rel), source, taken)
        for n in notes:
            _write(osp.join(dest or folder('project' if n['project'] else 'org', n['project'], k)[0], n['id'] + '.md'), n)
        for f in (src, src + '.lock'):
            if osp.isfile(f):
                os.remove(f)
        proj = sum(1 for n in notes if n['project'])
        out.append(f'{rel} ({what}): {len(notes)} in, {len(notes)} notes ({proj} project), {len(dropped)} dropped' + ''.join(f'\n  dropped: {d[:120]}' for d in dropped))
    pf = osp.join(osp.dirname(state_dir(k)), 'lessons-pending.jsonl')
    if what == 'org' and osp.isfile(pf):
        rows = [json.loads(x) for x in (jsonio.read_text(pf) or '').split('\n') if x.strip().startswith('{')]
        res = [save(re.sub(r'^-\s*', '', p['lesson'].strip()), roles=[p['skill']], project=p.get('project') or '', source='agent', new=True, kit=k) for p in rows]
        os.remove(pf)
        out.append(f'lessons-pending.jsonl: {len(rows)} in, {sum(1 for rc, _ in res if rc == 0)} notes' + ''.join(f'\n  refused: {m}' for rc, m in res if rc))
    return 0, '\n'.join(out)


def doc_sections(text):
    """Markdown -> [(title, body)]: front matter dropped; one section per '## ' and per '### ' ('<h2> > <h3>'), never split inside a code
    fence; the text before the first '## ' is title ''; a heading-only '## ' joins its first '### '."""
    t = re.sub(r'^---\n.*?\n---[ \t]*\n', '', (text or '').replace('\r\n', '\n'), count=1, flags=re.S)
    secs, h2, fence = [['', []]], '', False
    for ln in t.split('\n'):
        fence = fence != ln.lstrip().startswith('```')
        m = None if fence or ln.lstrip().startswith('```') else re.match(r'^(#{2,3}) (.+?)\s*$', ln)
        if m:
            h2 = m.group(2) if m.group(1) == '##' else h2
            secs.append([m.group(2) if m.group(1) == '##' else f'{h2}{SEP}{m.group(2)}', [ln]])
        else:
            secs[-1][1].append(ln)
    out = []
    for title, lines in secs:
        body = re.sub(r'(\n\s*-{3,}\s*)+$', '', '\n'.join(lines).strip()).strip()
        if out and title.startswith(out[-1][0] + SEP) and out[-1][1].count('\n') == 0 and out[-1][1].startswith('## '):
            out[-1] = (title, out[-1][1] + '\n\n' + body)
        elif body and body != '---':
            out.append((title, body))
    return out


SEP = ' > '   # '<h2> > <h3>' in a section title


def _spec_area(title, sections, default):
    """The area a section maps to: the longest matching key ('<h2>' covers its '<h2> > <h3>'), else the file's default."""
    keys = [k for k in sections if title == k or title.startswith(k + SEP)]
    return sections[max(keys, key=len)] if keys else default


def import_repo(spec, kit=None):
    """(rc, message): a product repo's agent docs (CLAUDE.md, docs/agents/*.md, .cursor/rules/*.mdc) -> project notes, one per section.
    spec: {project, repo (folder), ref (a git repo's docs come from it after a fetch; default origin/HEAD), areas: {<area>: {paths: [globs]}}, files: [{file, area, sections: {<title>: <area> | '-'}}]}; area 'core'
    loads always (the generated CLAUDE.md), an area with paths loads by path (.cursor/rules/<area>.mdc), else find (docs/agents/<area>.md)."""
    spec = jsonio.read_json(spec) if isinstance(spec, str) else spec
    if not isinstance(spec, dict):
        return 2, 'note migrate repo <spec.json>: a JSON object (notes.import_repo holds its shape)'
    k, project, repo = kit or paths.KIT_DIR, proj_slug(spec.get('project')), spec.get('repo') or ''
    areas, name = spec.get('areas') or {}, repo_name(repo) if osp.isdir(repo) else ''
    if not project or not name:
        return 2, 'note migrate repo: the spec needs project and an existing repo folder'
    if any(proj_slug(a) != a or a in ('core', '-') for a in areas):   # an area name becomes a file name
        return 2, f"note migrate repo: area names are slugs (a-z 0-9 . -): {sorted(a for a in areas if proj_slug(a) != a or a in ('core', '-'))}"
    dest, mine, files, texts = folder('project', project, k)[0], f'migrated:{name}/', [], {}
    ref, read = spec.get('ref') or 'origin/HEAD', lambda rel: jsonio.read_text(osp.join(repo, rel))
    if osp.exists(osp.join(repo, '.git')):   # the main line's docs, never a feature branch's checkout
        proc.git(repo, 'fetch', '--quiet', timeout=net.net_timeout())   # a product repo: the general bucket, never the kit's fast org-repo 'git' one
        if proc.git(repo, 'rev-parse', '--verify', '--quiet', ref + '^{commit}').code != 0:
            return 2, f"note migrate repo: {ref} does not resolve in {repo} (set spec.ref, or git remote set-head origin -a)"
        read = lambda rel: (lambda r: r.out if r.code == 0 else None)(proc.git(repo, 'show', f'{ref}:{rel}'))
    for f in spec.get('files') or []:   # every check before the first delete: a refused rerun keeps the earlier import
        rel = in_repo(repo, f.get('file'))
        if not rel:
            return 2, f"note migrate repo: file {f.get('file')!r} must be a path inside the repo"
        if not rel.endswith(('.md', '.mdc')):
            return 2, f'note migrate repo: {rel}: only agent docs (.md, .mdc) are imported'
        texts[rel] = read(rel)
        if texts[rel] is None or is_generated(texts[rel]):
            return 2, f'note migrate repo: {rel} is missing or generated (import reads hand-written docs only)'
        bad = [a for a in [f.get('area') or 'core', *(f.get('sections') or {}).values()] if a not in ('core', '-') and a not in areas]
        if bad:
            return 2, f"note migrate repo: {rel} maps to area {bad[0]}, not in the spec's areas"
        files.append(dict(f, file=rel))
    old = [n for n in load_all(k) if n['level'] == 'project' and str(n.get('source')).startswith(mine)]   # a rerun replaces them
    taken, seq, notes, out = {n['id'] for n in load_all(k)} - {n['id'] for n in old}, {}, [], []
    moved = {f['file']: f".cursor/rules/{f['area']}.mdc" if (areas.get(f['area']) or {}).get('paths') else f"docs/agents/{f['area']}.md"
             for f in files if f.get('area', 'core') not in ('core', '-')}   # a link to an imported file follows its notes
    for f in files:
        secs = doc_sections(texts[f['file']])
        fm = re.match(r'^---\r?\n(.*?)\r?\n---', texts[f['file']], re.S)
        pinned = bool(fm and re.search(r'(?m)^alwaysApply:\s*true\s*$', fm.group(1)))   # an .mdc Cursor always applies stays so
        dropped = []
        for title, body in secs:
            area = _spec_area(title, f.get('sections') or {}, f.get('area') or 'core')
            if area == '-':
                dropped.append(title or '(preamble)')
                continue
            seq[area] = seq.get(area, 0) + 1
            globs = (areas.get(area) or {}).get('paths') or []
            base = f"{name}-{area}-{seq[area]}-" + '-'.join(re.findall(r'[a-z0-9]+', (title.split(SEP)[-1] or 'intro').lower()))
            nid = base[:49].strip('-')
            nid = new_id(nid, taken) if nid in taken else nid
            taken.add(nid)
            for was, now in moved.items():
                body = body.replace(was, now) if was != now else body
            notes.append(dict(id=nid, kind='fact' if area != 'core' and not globs else 'rule', load='always' if area == 'core' or pinned else 'path' if globs else 'find',
                              roles=[], phases=[], repos=[name], paths=list(globs), area='' if area == 'core' else area, project=project,
                              source=f"migrated:{name}/{f['file']}", status='ok', protect=False, created=today(), updated=today(), hits=1, body=body))
        out.append(f"{f['file']}: {len(secs)} in, {len(secs) - len(dropped)} notes, {len(dropped)} dropped" + (f" ({'; '.join(dropped)})" if dropped else ''))
    for n in old:
        os.remove(n['path'])
    for n in notes:
        _write(osp.join(dest, n['id'] + '.md'), n)
    near = [f"  similar {a['id']} ~ {b['id']} ({overlap(a['body'], b['body']):.2f})" for i, a in enumerate(notes) for b in notes[i + 1:]
            if overlap(a['body'], b['body']) >= SIMILAR]
    return 0, '\n'.join(out + [f'{name}: {len(notes)} notes in {dest} (commit: kitbag.py note push)'] + near)


# ---- render: a product repo's agent files from its project notes (one-way, deterministic; devy commits them, kitty never touches a product repo)
RENDER_CAP = 2048   # bytes of the generated CLAUDE.md (OC-7): repo-wide rules only, area facts in their own files
GENERATED = 'GENERATED from kit notes'


def in_repo(repo, rel):
    """rel as a normalised repo-relative path when it names a file inside repo, else '' (rooted, drive, '..' and escapes refused)."""
    rel = osp.normpath(str(rel or '')).replace('\\', '/')
    if rel in ('', '.') or rel.startswith('/') or ':' in rel:
        return ''
    root, full = osp.realpath(repo), osp.realpath(osp.join(repo, rel))
    try:
        return rel if osp.normcase(osp.commonpath([root, full])) == osp.normcase(root) else ''
    except ValueError:   # another drive
        return ''


def is_generated(text):
    """The file is render's: its first line is the marker, or an .mdc's front matter carries it (never a mention further down)."""
    t = (text or '').replace('\r\n', '\n')
    return t.startswith(f'<!-- {GENERATED}') or (t.startswith('---\n') and f'({GENERATED})\n' in t.split('\n---\n', 1)[0])


def area_of(n):
    """The area a repo note renders in: its own, else none for an always note (CLAUDE.md), else 'notes' (never dropped)."""
    return proj_slug(n.get('area')) or ('' if n['load'] == 'always' else 'notes')   # a hand-edited area never builds a path


def repo_name(repo):
    """A product repo's name as notes' repos hold it: its origin's name (a worktree keeps it), else the folder name."""
    from _kit import host
    o = host.origin(repo) if osp.exists(osp.join(repo, '.git')) else None   # never an enclosing repo's origin
    return proj_slug((o or {}).get('name') or osp.basename(osp.abspath(repo)))


def repo_notes(name, kit=None):
    """Project notes of repo <name> (its repos, or a project named after it) that load always / path / find, by area and id (numbers
    in an id sort as numbers: an import's section 10 follows 9)."""
    return sorted((n for n in load_all(kit) if n['level'] == 'project' and n['body'] and n['load'] != 'start'
                   and (_in(name, n.get('repos') or []) or n['project'] == name)),
                  key=lambda n: (area_of(n), [(0, int(t), '') if t.isdigit() else (1, 0, t) for t in re.split(r'(\d+)', n['id'])]))


def render_files(name, kit=None):
    """{repo-relative path: text} from the project notes of repo <name> that load always / path / find (start notes are kit lessons, not
    repo docs); notes sort by area and id, so the same notes give the same bytes. CLAUDE.md = always notes without an area + one line per area file."""
    mine = repo_notes(name, kit)
    mark = f'<!-- {GENERATED}: change a note (kitbag.py note find <words>, note edit <id>), then kitbag.py note render; a hand edit is drift -->'
    core = [n['body'] for n in mine if not area_of(n)]
    files, index = {}, []
    for area in sorted({area_of(n) for n in mine} - {''}):
        ns = [n for n in mine if area_of(n) == area]
        globs = list(dict.fromkeys(g for n in ns for g in (n.get('paths') or [])))
        body = '\n\n'.join(n['body'] for n in ns) + '\n'
        if globs or any(n['load'] == 'always' for n in ns):
            rel = f'.cursor/rules/{area}.mdc'
            files[rel] = (f'---\ndescription: {name} {area} ({GENERATED})\nglobs: {json.dumps(globs)}\n'
                          f"alwaysApply: {'true' if any(n['load'] == 'always' for n in ns) else 'false'}\n---\n{mark}\n\n{body}")
        else:
            rel = f'docs/agents/{area}.md'
            files[rel] = f'{mark}\n# {name}: {area}\n\n{body}'
        seen = {}
        for t in (n['body'].split('\n')[0].lstrip('#').strip() for n in ns if n['body'].startswith('#')):
            seen.setdefault(t.lower(), t)
        titles = ', '.join(seen.values())
        index.append(f'- `{rel}`' + (f': {titles[:90].rsplit(",", 1)[0] + ", ..." if len(titles) > 90 else titles}' if titles else ''))
    if core or index:
        head = '' if core and core[0].startswith('# ') else f'# {name}\n\n'
        files['CLAUDE.md'] = f'{mark}\n{head}' + '\n\n'.join(core + (['## Read on demand\n' + '\n'.join(index)] if index else [])) + '\n'
    return files


def render_repo(repo, check=False, name='', kit=None):
    """(rc, message): write the repo's generated files (stale generated ones go) or, with check, list the drift; rc 1 = drift or CLAUDE.md
    over RENDER_CAP (nothing written)."""
    if not osp.isdir(repo):
        return 2, f'note render: no folder {repo}'
    project = proj_slug(name) or repo_name(repo)
    want = render_files(project, kit)
    size = len(want['CLAUDE.md'].encode('utf-8')) if 'CLAUDE.md' in want else 0
    if size > RENDER_CAP:
        return 1, (f'note render {project}: CLAUDE.md would be {size} B (cap {RENDER_CAP}): move a core note to an area '
                   f'(kitbag.py note edit <id> --area <area> --load path), then render again')
    on = lambda r: jsonio.read_text(osp.join(repo, r))
    old = ['CLAUDE.md'] + [f'{d}/{x}' for d, ext in (('.cursor/rules', '.mdc'), ('docs/agents', '.md')) if osp.isdir(osp.join(repo, d))
           for x in sorted(os.listdir(osp.join(repo, d))) if x.endswith(ext)]
    src = {str(n.get('source')).split('/', 1)[1] for n in repo_notes(project, kit) if str(n.get('source')).startswith(f'migrated:{project}/')}
    src = {r for r in (in_repo(repo, x) for x in src) if r.endswith(('.md', '.mdc')) and not r.startswith('.git/')}   # only agent docs inside the repo
    fold = lambda p: p.replace('\\', '/').lower()   # stale only: a fold match keeps a file (Windows and macOS ignore case)
    keep, places = {fold(w) for w in want}, {fold(o) for o in old}   # places: render's own (CLAUDE.md, .cursor/rules/*.mdc, docs/agents/*.md)
    stale = sorted({r for r in old if fold(r) not in keep and is_generated(on(r))}
                   | {r for r in src if fold(r) not in keep and fold(r) in places and osp.isfile(osp.join(repo, r))})   # imported, its notes render elsewhere
    kept = sorted(r for r in src if fold(r) not in places and osp.isfile(osp.join(repo, r)))   # an imported README, AGENTS.md: never removed
    diff = [r for r, txt in sorted(want.items()) if (on(r) or '').replace('\r\n', '\n') != txt]
    same = lambda a, b: osp.exists(osp.join(repo, b)) and osp.samefile(osp.join(repo, a), osp.join(repo, b))   # one file on disk, whatever its case
    foreign = [r for r in diff if on(r) is not None and not any(same(r, s) for s in src) and not is_generated(on(r))]
    outside = [r for r in diff + stale if in_repo(repo, r) != r]   # a junctioned .cursor / docs folder pointing out of the repo
    if outside:
        return 1, f"note render {project}: {', '.join(outside)} resolves outside the repo, nothing written"
    if not want and not stale:
        return 0, f'note render {project}: no always / path / find notes for this repo, nothing to render'
    if foreign and not check:
        return 1, f"note render {project}: {', '.join(foreign)} is hand-written: import it first (kitbag.py note migrate repo), nothing written"
    if check:
        rows = ([f'DRIFT {r} ({"missing" if on(r) is None else "hand-written: import it first" if r in foreign else "differs"})' for r in diff]
                + [f'DRIFT {r} (stale: its notes render elsewhere)' for r in stale])
        return (1, '\n'.join(rows + [f'note render {project}: {len(rows)} file(s) drift: kitbag.py note render {repo}'])) if rows else \
               (0, f'note render {project}: {len(want)} file(s) match the notes (CLAUDE.md {size} B)')
    for r in diff:
        os.makedirs(osp.dirname(osp.join(repo, r)) or repo, exist_ok=True)
        with open(osp.join(repo, r), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(want[r])
    for r in stale:
        os.remove(osp.join(repo, r))
    return 0, '\n'.join([f'WROTE {r}' for r in diff] + [f'REMOVED {r}' for r in stale] + [f'KEPT {r}: imported, not a render file; remove only its imported sections by hand' for r in kept] +
                        [f'note render {project}: {len(diff)} written, {len(stale)} removed, {len(want) - len(diff)} unchanged (CLAUDE.md {size} B)'])
