"""Task items (port of crafty/lib/task_items.py): naming, the kit table, kind prefixes, task branches, tags; the _kit.tracker
hook() functions of area crafty live here (names = tracker.HOOK_DEFAULTS keys).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); a refusal raises RuntimeError.
Sections: L20-60 helpers · L63-129 kinds · L132-217 the kit table (dec-60) · L220-417 naming (owner 2026-11-24) ·
  L420-473 branches · L476-758 tags (kitbag.py naming tags) · L761-949 items · L952-1048 move · L1051-1489 status roles ·
  L1492-1557 task text · L1560-1576 track lines · L1579-1640 task ids · L1643-1740 order · L1743-1904 files
"""
import contextlib, io, os, os.path as osp, re, sys

from _kit import tracker
from _kit.config import conf, setting, split_list
from _kit.fmt import text_of as _s
from _kit.jsonio import bak_name  # noqa: F401  Get-KitBakName, re-exported
from _kit.jsonio import locked, read_state, update_task_index, write_state
from _kit.paths import KITLIB, kit_path, task_file

_S = {'title_kind': {}, 'title_key': {}, 'name_tags': [], 'name_meta': None, 'shown': {}}   # $script:KitTitleKind / Key / NameTags / NameMeta / Shown


# ---- helpers: text, kitbag naming in process
def _d(x):
    return x if isinstance(x, dict) else {}


def _title(s):
    """(Get-Culture).TextInfo.ToTitleCase."""
    return re.sub(r'[A-Za-z]+', lambda m: m.group(0)[:1].upper() + m.group(0)[1:], _s(s))


def _warn(m):
    print(f'WARNING: {m}', file=sys.stderr)


def _kb():
    d = osp.join(KITLIB, 'bossy')
    if d not in sys.path:
        sys.path.append(d)
    import kitbag
    return kitbag


def naming(argv):
    """Run `kitbag.py naming <verb>` in process and return last stdout line, raising on refusal."""
    out, err, rc = io.StringIO(), io.StringIO(), 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = _kb().plugin('naming').cmd_naming([_s(a) for a in argv])
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 1
        if not isinstance(e.code, int) and e.code is not None:
            err.write(str(e.code))
    lines = out.getvalue().splitlines()
    if rc:
        raise RuntimeError(f"kitbag.py naming {' '.join(_s(a) for a in argv)}: {' '.join(lines + err.getvalue().splitlines())}")
    return (lines[-1] if lines else '').strip()


def naming_on():
    """Return True if kit naming policy is enabled."""
    return bool(_d(setting('naming.areas', None)))


# ---- kinds: prefixes and the task template (tracker.kindPrefixes, taskTemplate)
def kind_prefix(kind):
    """Return title prefix for issue kind: tracker.kindPrefixes.<kind>, else [Kind] (e.g. '[Feature]', '[Bug]')."""
    kp = _d(setting('tracker.kindPrefixes', None))
    p = next((_s(v) for k, v in kp.items() if k.lower() == _s(kind).lower()), '')
    if p:
        return p
    return f'[{_title(_s(kind).lower())}]' if kind else ''


def is_kind_name(name):
    """Return True if name starts with a configured non-bug kind prefix."""
    kp = _d(setting('tracker.kindPrefixes', None))
    ks = [k for k in dict.fromkeys(['feature', 'chore'] + list(kp)) if k.lower() != 'bug']
    n = _s(name).lstrip()
    return any(n.lower().startswith(kind_prefix(k).lower()) for k in ks)


def name_kind(name):
    """Extract {kind, rest} from a configured or '[Kind]' title prefix (skipping leading kit key), defaulting to Feature."""
    kp = _d(setting('tracker.kindPrefixes', None))
    n = remove_name_key(name)
    for k in dict.fromkeys(list(kp) + ['Feature', 'Bug', 'Chore']):
        p = kind_prefix(k)
        if p and n.lower().startswith(p.lower()):
            return {'kind': k, 'rest': n[len(p):].strip()}
    m = re.match(r'^\[([^\]]+)\]\s*(.*)$', n)
    return {'kind': m.group(1), 'rest': m.group(2)} if m else {'kind': 'Feature', 'rest': n}


def bug_name(name):
    """Format-KitBugName: a typed [Bug] / [Kind] prefix swapped for tracker.kindPrefixes.bug."""
    bp = kind_prefix('bug')
    ky = (name_key(name) + ' ').lstrip()
    n = remove_name_key(name).strip()
    if n.lower().startswith(bp.lower()):
        return ky + n
    nk = name_kind(n)
    known = [x.lower() for x in ['Feature', 'Bug', 'Chore'] + list(_d(setting('tracker.kindPrefixes', None)))]
    return f"{ky}{bp} {nk['rest'] if nk['rest'].lower() != n.lower() and _s(nk['kind']).lower() in known else n}".strip()


def is_bug_name(name):
    """Return True if name starts with the configured bug prefix."""
    p = kind_prefix('bug')
    n = remove_name_key(name)
    return bool((p and n.lower().startswith(p.lower())) or re.match(r'^\W*Bug\]', n, re.I))


def task_template():
    """Return tracker task template sections from tracker.taskTemplate or defaults."""
    t = [x for x in (setting('tracker.taskTemplate', None) or []) if isinstance(x, dict) and x.get('label')]
    if t:
        return t
    return [{'key': 'problem', 'label': 'Problem', 'required': True}, {'key': 'goal', 'label': 'Goal', 'required': True},
            {'key': 'items', 'label': 'Items', 'alt': 'Bugs', 'required': 'subtask'}, {'key': 'acceptance', 'label': 'Acceptance', 'required': True},
            {'key': 'links', 'label': 'Links', 'required': True}]


def items_label(all_=False):
    """Return configured items section label (or all alternate labels when all_=True)."""
    s = next((x for x in task_template() if _s(x.get('key')) == 'items'), None)
    lb = _s(s.get('label')) if s else 'Items'
    if not all_:
        return lb
    alt = (s or {}).get('alt')
    return [lb] + [a for a in (alt if isinstance(alt, list) else [alt]) if a]


# ---- the kit table (dec-60): <!-- kit:meta --> | Kit | Value | rows Code (the key), Area, Product, Parent, Children, Run <!-- /kit:meta -->
META_RX = r'(?s)\\?<!-- kit:meta -->(.*?)\\?<!-- /kit:meta -->'   # ClickUp reads markers back as \<!--


def name_key(name):
    """Extract legacy `<P>-<A>-<nn>` key prefix from an old title, or ''."""
    m = re.match(r'^([A-Z]{2,6}-[A-Z]{2,6}-\d{2,})(?:\.\d+)?(?=\s|$)', _s(name).lstrip())
    return m.group(1) if m else ''


def remove_name_key(name):
    """Strip leading `<P>-<A>-<nn>` key prefix from task name."""
    return re.sub(r'^[A-Z]{2,6}-[A-Z]{2,6}-\d{2,}(?:\.\d+)?\s+', '', _s(name).lstrip(), count=1)


def task_meta(desc):
    """Parse the final `<!-- kit:meta -->` markdown table into {key, area, product, parent, children, run, ...}."""
    mo = {}
    mb = list(re.finditer(META_RX, _s(desc).replace('\r\n', '\n')))
    if not mb:
        return mo
    for ml in re.sub(r'\\(?=[\W_])', '', mb[-1].group(1)).split('\n'):
        m = re.match(r'^\s*\|\|?\s*([^|]+?)\s*\|\|?\s*([^|]*?)\s*\|\|?\s*$', ml)
        if m and not re.match(r'^(Kit|:?-+:?)$', m.group(1), re.I) and m.group(2).strip():
            mn = re.sub(r'\W+', '', m.group(1).lower())
            mo['key' if mn == 'code' else mn] = m.group(2).strip()
    return mo


def set_task_meta(desc, fields):
    """Update/insert `<!-- kit:meta -->` table rows in text (non-empty wins, '' keeps existing, '-' drops row)."""
    mm = task_meta(desc)
    for mk, v in list(_d(fields).items()):
        mv = _s(v).strip().replace('|', '/')
        if mv == '-':
            mm.pop(mk, None)
        elif mv:
            mm[mk] = mv
    rest = re.sub(META_RX + r'\n*', '', _s(desc).replace('\r\n', '\n')).rstrip()
    if not mm:
        return rest
    kro = ('key', 'area', 'product', 'parent', 'children', 'run')
    order = [k for k in kro if k in mm] + [k for k in mm if k not in kro]
    rows = '\n'.join(f"| {'Code' if k == 'key' else _title(k)} | {mm[k]} |" for k in order)
    return f"{rest + chr(10) + chr(10) if rest else ''}<!-- kit:meta -->\n\n| Kit | Value |\n|---|---|\n{rows}\n\n<!-- /kit:meta -->"


def key_meta(key):
    """Resolve slugged registry names {key, area, product} for a kit key."""
    m = re.match(r'^([A-Z]{2,6})-([A-Z]{2,6})-\d+$', _s(key))
    if not m:
        return {}

    def slug(reg, code):
        kv = next((_s(v) for k, v in _d(setting(f'naming.{reg}', None)).items() if k == code), '')
        return '-'.join(re.findall(r'[a-z0-9]+', (kv or code).lower())[:6])
    return {'key': key, 'area': slug('areas', m.group(2)), 'product': slug('products', m.group(1))}


def shape_meta(t, key):
    """Compute shape metadata dict (child: Code/Area/Parent; parent: Code/Product/Children; standalone: Code/Area/Product)."""
    sm = key_meta(key)
    if not sm:
        return sm
    t = _d(t)
    sn = len([s for s in t.get('subtasks') or [] if _d(s).get('id')])
    if _s(t.get('parent')) and _s(t.get('parent')) != '-':
        sm.update(product='-', parent=_s(t.get('parent')), children='-')
    elif sn:
        sm.update(area='-', parent='-', children=str(sn))
    else:
        sm.update(parent='-', children='-')
    return sm


def task_key(task, or_id=False):
    """Extract kit key from task metadata table or legacy title prefix (falling back to ID if or_id=True)."""
    if isinstance(task, str) or task is None:
        t = tracker.get_task(task) if task and task != '-' else None
    elif _d(task).get('id') and 'description' not in task:
        t = tracker.get_task(_s(task['id']))
    else:
        t = task
    t = _d(t)
    tk = task_meta(_s(t.get('description'))).get('key') or name_key(_s(t.get('name')))
    return _s(t.get('id')) if not tk and or_id else _s(tk)


# ---- naming (owner 2026-11-24): a name says what it is, a number only breaks a tie; never a date or padding
def new_name(kind, topic='', dir='', cap=12):
    """Allocate next sequential name `<kind>-<topic>` bounded by cap chars."""
    nid = naming(['next', 'name', kind, topic, '--cap', str(cap)] + (['--dir', dir] if dir else []))
    if not re.match(rf'^{re.escape(kind)}(?:-[a-z0-9]+)*$', nid, re.I):
        raise RuntimeError(f"kitbag.py naming next name {kind} gave '{nid}'")
    return nid


def register_shown_names(rows):
    """Register-KitShownNames: one batch for a page's rows [kind, name, topic, role] -> memo (no python: the name as given)."""
    rows = list(rows or [])
    if rows and isinstance(rows[0], str):
        rows = [rows]
    miss = []
    for r in rows:
        if r and len(r) > 1 and _s(r[1]):
            row = [_s(x) for x in (list(r) + ['', ''])[:4]]
            if '\t'.join(row) not in _S['shown'] and row not in miss:
                miss.append(row)
    if not miss:
        return
    try:
        kb, live = _kb(), {}
        for r in miss:
            live.setdefault(r[0], set()).add(r[1])
        got = [kb.name_shown(r[0], r[1], r[2], live.get(r[0], ()), r[3]) for r in miss]
    except Exception:
        got = []
    for i, r in enumerate(miss):
        _S['shown']['\t'.join(r)] = _s(got[i]) if i < len(got) and _s(got[i]) else r[1]


def shown_name(kind, name, topic='', role=''):
    """Format human-friendly agent display label `<role>-<topic words> · <plain words>`."""
    if not name:
        return ''
    sk = '\t'.join(_s(x) for x in (kind, name, topic, role))
    if sk not in _S['shown']:
        register_shown_names([[kind, name, topic, role]])
    return _S['shown'].get(sk, name)


def new_agent_id(type_, legacy='', area='', items=(), subject=''):
    """Generate unique agent ID `<role>-<words>` (or `<role>-<n>`), avoiding active collisions."""
    from _kit.status import read_json_files
    f, role = kit_path('naming', create=True), _s(type_).lower()
    ar = re.sub(r'(?i)^area-', '', _s(area)).lower().strip()
    first = (split_list(items) or [''])[0]
    parts = [ar if re.search('[a-z0-9]', ar, re.I) and not role.lower().startswith(ar) else '', subject, first]
    topic = ' ~ '.join(x for x in (_s(p).strip().replace('~', ' ') for p in parts) if x)
    named = new_name(role, topic, cap=16) if re.search('[a-z0-9]', topic, re.I) else None
    if named and re.match(rf'^{re.escape(role)}(?:-\d+)?$', named, re.I):
        named = None
    live = [_s(b.get('agent')) for b in read_json_files(kit_path('board')) if b.get('status') != 'left']
    with locked(f):
        x = read_state(f)
        x = x if isinstance(x, dict) else {}
        k, aid = f'agent:{role}', named
        while not aid or (aid in live and not named and int(x.get(k) or 0) < 999):
            x[k] = 1 + int(x.get(k) or 0)
            aid = f'{role}-{x[k]}'
        if legacy:
            if not isinstance(x.get('aliases'), dict):
                x['aliases'] = {}
            x['aliases'].setdefault(legacy, aid)
        write_state(f, x)
    return aid


def resolve_agent_alias(aid):
    """Resolve-KitAgentAlias."""
    a = _d(read_state(kit_path('naming'))).get('aliases')
    return _s(a[aid]) if isinstance(a, dict) and a.get(aid) else aid


def new_id(kind, dir='', number=False):
    """Generate next unused numeric ID `<kind>-<n>` avoiding existing records in dir."""
    for _ in range(100):
        nid = naming(['next', 'id', kind])
        if not re.match(rf'^{re.escape(kind)}-[1-9]\d*$', nid, re.I):
            raise RuntimeError(f"kitbag.py naming next id {kind} gave '{nid}'")
        if not dir or not any(osp.exists(osp.join(dir, c)) for c in (nid, nid + '.json', nid + '.md')):
            return nid[len(kind) + 1:] if number else nid
    raise RuntimeError(f'new_id {kind}: 100 ids taken in {dir}')   # NAME-NUMBER: the maker itself


def resolve_id_alias(id, dir):
    """Resolve-KitIdAlias: dec-12 <-> dec-0012, whichever <id>[.json|.md] exists in dir; none: id as given."""
    def has(c):
        return any(osp.exists(osp.join(dir, x)) for x in (c, c + '.json', c + '.md'))
    m = re.match(r'^(?P<k>[a-z]+(?:-[a-z]+)*)-0*(?P<n>\d+)$', _s(id), re.I) if id and dir else None
    if not m or has(id):
        return id
    n = str(int(m.group('n')))
    return next((a for a in (f"{m.group('k')}-{n}", f"{m.group('k')}-{n.zfill(4)}") if a != id and has(a)), id)


def rename_name(id, name):
    """Resolve-KitRenameName (Set-TrackerName, dec-60): the new name plain; a typed or old-title key moves to the kit table first."""
    if not naming_on():
        return name
    t = _d(tracker.get_task(id))
    key = name_key(name) or name_key(_s(t.get('name'))) or task_meta(_s(t.get('description'))).get('key')
    if not key:
        return remove_name_key(name).strip()
    if t.get('name') and not task_meta(_s(t.get('description'))).get('key'):
        tracker.set_description(id, set_task_meta(_s(t.get('description')), key_meta(key)))
    if not remove_name_key(name).lstrip().startswith('['):
        name = f"[{'Bug' if bug_task(t) else name_kind(_s(t.get('name')))['kind']}] {remove_name_key(name)}"
    return format_keyed_name(name, key)


def new_task_key(name, parent='', area='', no_allocate=False):
    """Resolve or allocate a new task's kit key from explicit key, area/product, or parent key."""
    k = name_key(name)
    tk = _s(_S['title_key'].get(_s(name).strip().lower()))
    if not k and tk.endswith('-000'):
        k = tk   # a plain title this create made: its <P>-<A>-000
    if k and not k.endswith('-000'):
        return k
    if k and not area:
        area = re.sub(r'-\d+$', '', k)
    pk = task_key(parent) if parent and parent != '-' else ''
    pp = pk.split('-') + ['', '']
    ar = [x for x in _s(area).upper().split('-') if x]
    pmap = _d(setting('naming.products', None))
    prods = list(pmap)
    a = ar[-1] if ar else (pp[1] if pk else '')
    p = ar[0] if len(ar) > 1 else (pp[0] if pk else (prods[0] if len(prods) == 1 else ''))
    if p and p not in prods:   # a product named by its name (-Product "web shop"): the code of the naming.products entry with that name
        flat = lambda x: re.sub(r'[^a-z0-9]', '', _s(x).lower())
        p = next((c for c, n in pmap.items() if flat(n) == flat(p)), p)
    if not (a and p):
        areas = ' '.join(_d(setting('naming.areas', None)))
        print(f"WARNING: naming: '{name}' gets no key (pass the spec's area: one of {areas}, or a parent with a key); old-style names are accepted one version", file=sys.stderr)
        return ''
    if no_allocate:
        return f'{p}-{a}-000'   # a dry run: the counter is not used
    return naming(['next', 'key', p, a])


def format_keyed_name(name, key):
    """Format-KitKeyedName: the plain <outcome> (kitbag.py naming make title); a re-format keeps kind and key."""
    if not key:
        return name
    bare = remove_name_key(name).strip()
    nk = name_kind(bare)
    if nk['rest'] != bare:
        ty = _title(_s(nk['kind']).lower())
        ty = ty if ty in ('Feature', 'Bug', 'Chore', 'Spike') else 'Feature'
    else:
        ty = _S['title_kind'].get(bare.lower()) or 'Feature'
    nm = naming(['make', 'title', f'key={key}', f'type={ty}', f"outcome={nk['rest']}"]).strip()
    _S['title_kind'][nm.lower()], _S['title_key'][nm.lower()] = ty, key
    _S['name_tags'], _S['name_meta'] = [f'key={key}', f'kind={ty}'], key_meta(key)
    return nm


def kept_name(task, spec, rendered, key=''):
    """Preserve existing live task title unless spec explicitly provides one."""
    live = ''
    if task:
        tracker.clear_memo(task)
        live = _s(_d(tracker.get_task(task)).get('name'))
    return rendered if not live or _s(_d(spec).get('title')).strip() else live


def save_keyed_task(file, key, id):
    """Save-KitKeyedTask."""
    write_state(file, {'key': key, 'id': id, 'name': _s(_d(tracker.get_task(id)).get('name'))})


def update_keyed_task(file, old, live, name, key):
    """Update-KitKeyedTask: renamed while it holds the recorded name; an older record only learns the live name."""
    old = _d(old)
    if old.get('name') and live == _s(old['name']):
        tracker.set_name(old.get('id'), name)
    if not old.get('name') or live == _s(old['name']):
        save_keyed_task(file, key, old.get('id'))


def resolve_task_name(name, parent='', area='', no_allocate=False):
    """Resolve-KitTaskName: naming off -> the name as given; else keyed (name_meta() / name_tags() then hold its rows)."""
    _S['name_tags'], _S['name_meta'] = [], None
    if not naming_on():
        return name
    return format_keyed_name(name, new_task_key(name, parent, area, no_allocate))


def name_meta():
    """Return cached kit metadata table rows from the last generated name."""
    return _S['name_meta']


def name_tags():
    """Return cached tag slugs derived from the last generated name."""
    return list(_S['name_tags'])


# ---- branches: task branches, same area, spec key
def task_branch(task):
    """Build standard branch name `<feat|fix>/<KEY>-<tag><id>-<slug>`, raising if task key is missing."""
    t = _d(tracker.get_task(task))
    nm, ky = _s(t.get('name')), task_key(t)
    if not ky and not re.search(r'^$|\{key\}', _s(setting('naming.branchFormat', '')), re.I):
        ky = ''
    elif not ky:
        raise RuntimeError(f"wt: task {task} has no kit key (a kit table or an old title prefix; '{nm}'): pass -Branch, or key the task first (kitbag.py naming)")
    rest = re.sub(r'\s*\(was [^)]*\)\s*$', '', name_kind(nm)['rest'])
    return naming(['make', 'branch', f'key={ky}', f"type={'fix' if bug_task(t) else 'feat'}", f'slug={rest}', f'tag={conf().tracker_tag}{task}'])


def test_task_branch(task, branch):
    """Check explicit `-Branch` against standard naming convention (warning if non-standard)."""
    if not (task and naming_on()):
        return
    tag = f'{conf().tracker_tag}{task}'
    if re.search(r'\{task\}', _s(setting('naming.branchFormat', '')), re.I):
        if not re.search(rf'(?i)(^|[/-]){re.escape(tag)}(-|$)', _s(branch)):
            print(f"WARNING: wt: branch '{branch}' misses {tag} (naming.branchFormat; omit -Branch to get it)", file=sys.stderr)
        return
    ky = task_key(task)
    if ky and not re.search(rf'/{re.escape(ky)}-', _s(branch)):
        print(f"WARNING: wt: branch '{branch}' of {ky} is off the naming standard (<type>/{ky}-<slug>; omit -Branch to get it): accepted one version", file=sys.stderr)


def same_area(t, ask):
    """Verify task key area matches the requested area key when naming is active."""
    if not (naming_on() and ask and ask != '-'):
        return True
    ak = task_key(ask)
    if not ak:
        return True
    nk = name_key(t) if isinstance(t, str) else task_key(t)
    return bool(nk and (nk.split('-') + [''])[1] == (ak.split('-') + [''])[1])


def set_spec_key(spec, task='', allocate=False):
    """Assign or allocate task key onto spec (preferring live task key, explicit key, title key, or allocation)."""
    if not naming_on():
        return
    if task:
        lk = task_key(task)
        if lk:
            spec['key'] = lk
            return
    if spec.get('key'):
        return
    tk = name_key(_s(spec.get('title')))
    ar = '-'.join(x for x in (spec.get('product'), spec.get('area')) if x) if spec.get('area') else ('-'.join(tk.split('-')[:2]) if tk else '')
    k = task_key(task) if task else new_task_key(remove_name_key(_s(spec.get('title'))), _s(spec.get('parent')), ar, no_allocate=not allocate)
    if k:
        spec['key'] = k


# ---- tags (kitbag.py naming tags): native labels when the adapter can, else a "**Tags:** a, b" description line
def task_tags(task, t=None):
    """Read current tracker tags assigned to task ID."""
    if not t:
        tracker.clear_memo(task)
        t = tracker.get_task(task)
    t = _d(t)
    if tracker.tr_can('labels'):
        return [x for x in t.get('tags') or [] if x]
    m = re.search(r'(?m)^\*\*Tags:\*\* (.+)$', _s(t.get('description')).replace('\r\n', '\n'), re.I)
    return [x for x in re.split(r',\s*', m.group(1)) if x.strip()] if m else []


def bug_task(t):
    """Return True if task is a bug (by title prefix, live tag, or task index)."""
    t = _d(t)
    if is_bug_name(_s(t.get('name'))):
        return True
    tid = _s(t.get('id'))
    tg = list(t.get('tags') or []) + (list(_d(read_state(task_file(tid))).get('tags') or []) if tid else [])
    if not [x for x in tg if x] and tid and 'tags' not in t and naming_on():
        tf = tracker.get_task(tid)
        if task_key(tf):
            tg = task_tags(tid, tf)
    return 'bug' in [_s(x).lower() for x in tg]


def set_task_tags(task, parts, soft=False):
    """Update task tags from `group=value|a,b|-` or `key=<KEY>` specs -> 'tags of <id>: ...'."""
    import json
    parts = [p for p in parts or [] if _s(p).strip()]
    if not (task and parts and naming_on()):
        return None
    try:
        t = None
        if not tracker.DRY:
            tracker.clear_memo(task)
            t = _d(tracker.get_task(task))
            if not t.get('name'):
                raise RuntimeError(f'tracker read of {task} failed')
        have = task_tags(task, t) if t else []
        j = json.loads(naming(['tags'] + (['--have', ','.join(have)] if have else []) + parts))
        tl = f"tags of {task}: {', '.join(j.get('tags') or [])}{'' if tracker.tr_can('labels') else ' (description)'}"
        if not (len(j.get('add') or []) + len(j.get('remove') or [])):
            return f'{tl} (unchanged)'
        write_task_tags(task, t, j)
        return tl
    except Exception as e:
        if not soft:
            raise
        print(f'WARNING: tracker tags on {task} not set ({e})', file=sys.stderr)   # stderr: stdout is JSON
        return None


def write_task_tags(task, t, j):
    """Write-KitTaskTags: {tags, add, remove} onto the task: the labels verb, else its description line; the task index keeps the set."""
    if not (len(j.get('add') or []) + len(j.get('remove') or [])):
        return
    if tracker.tr_can('labels'):
        tracker.tr_a('labels', {'id': task, 'add': list(j.get('add') or []), 'remove': list(j.get('remove') or [])})
    elif t:
        tags = j.get('tags') or []
        tracker.set_description(task, tracker.set_desc_section(_s(t.get('description')), 'tags', f"**Tags:** {', '.join(tags)}" if tags else '', ''))
    tracker.clear_memo(task)
    if not tracker.DRY:
        update_task_index(task, lambda x: x.__setitem__('tags', list(j.get('tags') or [])))


def tag_gap_flag():
    """Build one WATCH flag dict when kit tasks drift from naming tag rules (`kitbag.py naming scan`), else None."""
    import json
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            _kb().plugin('naming').cmd_naming(['scan', '--json'])
        rows = [r for r in json.loads(out.getvalue() or '[]') if r.get('kind') == 'tags']
    except (Exception, SystemExit):
        rows = []
    if not rows:
        return None
    ids = [re.sub(r'^tracking ', '', _s(r.get('where'))) for r in rows]
    first = '; '.join(f"{re.sub(r'^tracking ', '', _s(r.get('where')))} ({r.get('why')})" for r in rows[:5])
    dev = osp.join(KITLIB, 'crafty', 'crafty.py')
    return {'level': 'WATCH', 'what': f'{len(rows)} kit task(s) off the tag rule: {first}', 'kind': 'TAGS', 'who': 'tracker',
            'action': f"Dry run, then apply: python -X utf8 {dev} tracker retag {','.join(ids)} -DryRun; then without -DryRun (a person's own tags stay).",
            'problem': f'{len(rows)} task(s): a kind / broad area / product tag missing or doubled, or a narrow area / wave tag', 'next': 'tracker retag <ids> -DryRun'}


def set_shape_tags(task):
    """Synchronize task tags and kit:meta table rows with the task's structural shape."""
    if not naming_on():
        return None
    tracker.clear_memo(task)
    st = _d(tracker.get_task(task))
    sk = task_key(st)
    if not st.get('name'):
        return None
    sd = _s(st.get('description')).replace('\r\n', '\n').rstrip()
    if sk:
        sn = set_task_meta(sd, shape_meta(st, sk))
        if sd != sn and task_meta(sd):
            tracker.set_description(task, sn, resolved=True)
    level = 'sub' if st.get('parent') else 'parent' if st.get('subtasks') else 'solo'
    return set_task_tags(task, ([f'key={sk}'] if sk else []) + [f'level={level}'], soft=True)


def new_task_tags(task, parent=''):
    """Apply initial kind + area/product tags when creating a subtask or parent task."""
    if task and _S['name_tags']:
        set_task_tags(task, _S['name_tags'] + [f"level={'sub' if parent else 'solo'}"], soft=True)
        if parent:
            set_task_tags(parent, ['level=parent'], soft=True)


def tag_verb(verb, id, rest, opt=None):
    """Execute `tracker tags ... | tags prune | retag ...` subcommands and return output lines."""
    import json
    from _kit.jsonio import write_atomic
    opt = opt or {}
    if verb == 'tags' and id == 'prune':
        return tag_prune(_s(opt.get('Name')).split(','), _s(opt.get('List')), bool(opt.get('Unused')), bool(opt.get('Json')))
    if verb == 'tags':
        if not (id and rest):
            print('usage: tracker tags <id> <group>=<value> ... (kitbag.py naming tags: kind area product repo flow) | tracker tags prune -Unused [-DryRun]')
            sys.exit(2)
        return [set_task_tags(id, rest)]
    if not id:
        print('usage: tracker retag <parent>[,<parent>] [-DryRun]')
        sys.exit(2)
    out_f = osp.join(kit_path('cache', create=True), f"retag-{re.sub(r'[^\w.-]', '_', split_list(id)[0])}.md")
    dry, tracker.DRY = tracker.DRY, False   # the reads run for real; the writes below only without -DryRun
    seen, todo, items = {}, list(split_list(id)), []
    while todo:
        k = todo.pop(0)
        if k in seen:
            continue
        tracker.clear_memo(k)
        tk = _d(tracker.get_task(k))
        seen[k] = tk
        if not tk.get('name'):
            _warn(f'retag: {k} not readable: skipped')
            continue
        todo += [_s(s.get('id')) for s in tk.get('subtasks') or [] if _d(s).get('id')]
        ky = task_key(tk)
        if ky:
            m = re.search(r'\*\*Old title:\*\* ([^\r\n]+)', _s(tk.get('description')))
            ot = f"{ky} {remove_name_key(re.sub(r'\\([\[\]_*`#])', r'\1', m.group(1)) if m else _s(tk.get('name')))}"
            items.append({'id': k, 'title': ot, 'tags': task_tags(k, tk), 'level': 'sub' if tk.get('parent') else 'parent' if tk.get('subtasks') else 'solo',
                          'wave': _s(_d(_d(read_state(task_file(k))).get('order')).get('wave'))})
    from _kit.os_ import new_temp_file
    pf = new_temp_file('.json')
    with open(pf, 'w', encoding='utf-8') as fh:
        json.dump({'items': items}, fh, indent=1)
    try:
        md = [x for x in _naming_lines(['rename', '--plan', pf]) if not x.startswith('DRY RUN: nothing renamed')]
        rows = json.loads('\n'.join(_naming_lines(['rename', '--plan', pf, '--json'])) or '[]')
    finally:
        os.remove(pf)
    write_atomic(out_f, '\n'.join(md) + '\n')
    ok = [r for r in rows if not r.get('problems')]
    rt_n = len([r for r in ok if r['title'] != _s(seen[r['id']].get('name'))])
    nds = {}
    for r in ok:
        tk = seen[r['id']]
        nd = set_task_meta(_s(tk.get('description')).replace('\r\n', '\n').rstrip(), shape_meta(tk, _s(r.get('key'))))
        if r['title'] != _s(tk.get('name')) and '<!-- kit:was -->' not in nd:
            nd = tracker.set_desc_section(nd, 'was', f"**Old title:** {tk.get('name')}", '')
        nds[r['id']] = nd
    rm_n = len([r for r in ok if nds[r['id']] != _s(seen[r['id']].get('description')).replace('\r\n', '\n').rstrip()])
    rg_n = len([r for r in ok if len(r.get('add') or []) + len(r.get('remove') or [])])
    lines = [f'retag: {len(rows)} keyed task(s): {rt_n} title(s) to strip · {rm_n} description(s) to set (kit table) · {rg_n} tag fix(es) · {len(rows) - len(ok)} skipped (problems)']
    tx = []
    for r in ok:
        tx += [f"## {r['id']}: {seen[r['id']].get('name')} -> {r['title']}", '### Description now', '````md', _s(seen[r['id']].get('description')).rstrip(), '````',
               '### After', '````md', nds[r['id']], '````']
    write_atomic(re.sub(r'\.md$', '-texts.md', out_f), '\n'.join(tx) + '\n')
    done_f = re.sub(r'\.md$', '.done.json', out_f)
    done = {}
    if osp.isfile(done_f):
        try:
            done = {k: _s(v) for k, v in (json.load(open(done_f, encoding='utf-8')) or {}).items()}
        except (OSError, ValueError):
            _warn(f'retag: {done_f} unreadable: every task planned again')

    def sig(r):
        return f"{r.get('title')}|{','.join(r.get('tags') or [])}"
    n_done = len([r for r in ok if done.get(r['id']) == sig(r)])
    lines += md
    if dry:
        tracker.DRY = dry
        return lines + [f"DRY RUN: {len(rows)} keyed task(s){f', {n_done} done by an earlier apply (skipped)' if n_done else ''}, nothing changed; table: {out_f}; texts before / after: {re.sub(r'.md$', '-texts.md', out_f)}"]
    for r in ok:
        if done.get(r['id']) == sig(r):
            lines.append(f"DONE {r['id']}: an earlier apply")
            continue
        try:
            tk = seen[r['id']]
            od = _s(tk.get('description')).replace('\r\n', '\n').rstrip()
            if nds[r['id']] != od:
                tracker.set_description(r['id'], nds[r['id']], resolved=True)
            if r['title'] != _s(tk.get('name')):
                tracker.set_name(r['id'], r['title'])   # the kit table first: the rename finds it
            tracker.clear_memo(r['id'])
            write_task_tags(r['id'], _d(tracker.get_task(r['id'])), r)
            done[r['id']] = sig(r)
            write_atomic(done_f, json.dumps(done, indent=1))
        except Exception as e:
            print('\n'.join(lines + [f"STOPPED at {r['id']}: {e}; rerun the same command: done tasks are skipped"]))
            sys.exit(1)
        lines.append(f"RETAGGED {r['id']}: {r['title']} · Code {r.get('key')} · {', '.join(r.get('tags') or [])}")
    lines += [f"SKIPPED {r['id']}: {'; '.join(r['problems'])}" for r in rows if r.get('problems')]
    for p in [k for k, v in seen.items() if v.get('subtasks')]:
        try:
            lines.append(update_parent_items(p))
        except Exception as e:
            lines.append(f'parent items {p}: {e}')
    return [x for x in lines if x]


def _naming_lines(argv):
    """kitbag.py naming <verb> in process -> all its stdout lines (any exit code)."""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            _kb().plugin('naming').cmd_naming(list(argv))
    except SystemExit:
        pass
    return out.getvalue().splitlines()


def tag_prune(names, list_='', unused=False, json_=False):
    """Prune unused non-status tracker tags (`tracker tags prune -Unused`) and return report lines."""
    import json
    from _kit.config import value
    if not unused:
        print('usage: tracker tags prune -Unused [-Name <tag,tag>] [-List <id>] [-DryRun] [-Json] (deletes only tags no task carries)')
        sys.exit(2)
    if not tracker.tr_can('tagPrune'):
        print(f'UNSUPPORTED tracker ({tracker.TYPE}) tags prune: no tag catalogue verb; delete the unused tags in the tool\'s label settings by hand (parity.json fallback tagPrune)')
        sys.exit(1)
    ls = list(dict.fromkeys(x for x in ([list_] if list_ else [setting('tracker.list', '')] + list(value('trackerLists', []) or [])) if x))
    rows = list(tracker.tr_a('tag-prune', {'names': [n.strip() for n in names or [] if _s(n).strip()], 'lists': ls}) or [])
    if json_:
        lines = [json.dumps(rows, indent=1)]
    else:
        lines = [f"{_s(r.get('result')).upper()}: {r.get('tag')} · space {r.get('space')} · {r.get('uses')} task(s)" for r in rows]
        gone = len([r for r in rows if re.match(r'^(deleted|would delete)', _s(r.get('result')))])
        lines.append(f"tags prune: {gone} of {len(rows)} {'would go (DRY RUN)' if tracker.DRY else 'deleted'}")
    if any(re.search(r'^failed|count failed', _s(r.get('result'))) for r in rows):
        print('\n'.join(lines))
        sys.exit(1)
    return lines


def tag_prune_rows(space, have, names, count, delete, keep=''):
    """Collect per-tag prune eligibility rows {space, tag, uses, result} skipping status and used tags."""
    rows = []
    for t0 in (names if names else have) or []:
        t = next((h for h in have or [] if _s(h).lower() == _s(t0).lower()), None)
        if not t:
            rows.append({'space': space, 'tag': _s(t0), 'uses': 0, 'result': 'not in catalogue'})
            continue
        if keep and _s(t).lower().startswith(keep.lower()):
            rows.append({'space': space, 'tag': t, 'uses': 0, 'result': 'skipped (status label)'})
            continue
        try:
            n = count(t)
        except Exception:
            n = None
        if n is None:
            res = 'skipped (count failed)'
        elif int(n):
            res = 'skipped (in use)'
        elif tracker.DRY:
            res = 'would delete'
        else:
            try:
                delete(t)
                res = 'deleted'
            except Exception as e:
                res = f'failed: {e}'
        rows.append({'space': space, 'tag': t, 'uses': int(n or 0), 'result': res})
    return rows


# ---- items: checklists, holds, the parent's Items
ITEMS_SIG_V = 'prune1'   # in every Items signature: a new value rewrites each list once


def _item_key(text):
    return _s(text).split(' · ', 1)[0].strip()


def set_task_checklist(task, name, items, prune=False, keep_done=False):
    """Write named checklist to task via native adapter verb or markdown `<!-- kit:<name> -->` section."""
    seen, its = set(), []
    for i in items or []:
        k = _item_key(_d(i).get('text'))
        if k not in seen:
            seen.add(k)
            its.append(i)
    if tracker.tr_can('checklist'):
        return tracker.tr_a('checklist', {'id': task, 'name': name, 'prune': bool(prune), 'keepDone': bool(keep_done),
                                          'items': [{'text': i.get('text'), 'done': bool(i.get('done'))} for i in its]})
    return set_desc_checklist(task, name, its, keep_done=keep_done)


def set_desc_checklist(task, name, items, keep_done=False):
    """Render and replace a `<!-- kit:<name> -->` markdown task checklist section in description."""
    tracker.clear_memo(task)
    tk = _d(tracker.get_task(task))
    if not tk.get('name'):
        raise RuntimeError(f'tracker read of {task} failed')
    desc = _s(tk.get('description')).replace('\r\n', '\n')
    sx = re.search(rf'(?s)<!-- kit:{re.escape(_s(name).lower())} -->\n(.*?)\n<!-- /kit:', desc)
    wk = [_item_key(_d(i).get('text')) for i in items or []]
    gone = []
    if sx:
        for ln in sx.group(1).split('\n'):
            m = re.match(r'^- \[( |x)\] (?P<t>.+)$', ln, re.I)
            if m and _item_key(m.group('t')) not in wk:
                gone.append(ln)
    kd = [g for g in gone if g.lower().startswith('- [x]')] if keep_done else []
    body = '\n'.join([f'**{name}**'] + [f"- [{'x' if _d(i).get('done') else ' '}] {_d(i).get('text')}" for i in items or []] + kd)
    nd = tracker.set_desc_section(tk.get('description'), _s(name).lower(), body, '')
    if nd.lower() != desc.lower():
        tracker.set_description(task, nd)
    return f'checklist {name} on {task}: {len(gone) - len(kd)} removed'


def item_holds(task, items, tracking=None):
    """Compute hold reasons per item ID ('held: ...' / 'not delivered: ...', '' for task-level hold)."""
    from _kit.jsonio import read_tracking
    if not tracking:
        tracking = _d(_d(read_tracking()).get('tasks'))
    h, free, me_ = {}, [], False
    ids = [_s(i.get('id')) for i in items or [] if _d(i).get('id')]

    def rx_of(i):
        return rf'(?<![\w-]){re.escape(i)}(?![\w-])'
    for t in tracking.values():
        t = _d(t)
        if not (t.get('holdPromotion') and (_s(t.get('task')) == task or not t.get('done'))):
            continue
        own, hp = _s(t.get('task')) == task, _s(t.get('holdPromotion')).strip()
        m = re.match(r'^deferred items:\s*(?P<l>.+)$', hp, re.I | re.S)
        ps = [x.strip() for x in re.split(r',(?![^()]*\))', m.group('l')) if x.strip()] if m else ([hp] if own else [])
        for p in ps:
            hit = [i for i in ids if re.search(rx_of(i), p, re.I)]
            for i in hit:
                why = re.sub(rx_of(i), '', p, flags=re.I).strip(' \t:·,;–—-')
                h.setdefault(i, f"held: {why or 'deferred'}")
            if hit or not own:
                continue
            tok = re.split(r'[\s:]', p, maxsplit=1)[0]
            if tok == task:
                me_ = True
                continue
            if tok in tracking or re.match(r'^(?=\S*\d)[A-Za-z][\w.]*(?:-[\w.]+)+$', tok):
                continue   # another task or another task's item
            ph = [x for x in re.split(r'\s*/\s*', p) if x]
            mt = [i for i in items if _s(i.get('desc')) and all(x.lower() in _s(i.get('desc')).lower() for x in ph)]
            if len(mt) == 1:
                h.setdefault(_s(mt[0].get('id')), f'held: {p}')
            else:
                free.append(p)
    try:
        from bossy.lib.outcomes import planned_areas   # Get-KitPlannedAreas (bossy port), when present
        pl = planned_areas(task, _d(tracking.get(task)).get('planReleased')) if task in tracking else []
    except ImportError:
        pl = []
    for it in items or []:
        ar = next((x for x in (it.get('area'), it.get('id')) if x and x in pl), None)
        if ar and it.get('id') not in h:
            h[_s(it.get('id'))] = f'not delivered: {ar}'
    o = {i: h[i] for i in dict.fromkeys(ids) if i in h}
    if free:
        o[''] = f"held: {'; '.join(free)}"
    elif me_ and not o:
        o[''] = 'held: deferred'
    return o


def set_item_holds(items, holds):
    """Format held items unticked with inline reasons and optional task-level held summary line."""
    holds = holds or {}
    out = []
    for i in items or []:
        w = holds.get(_s(i.get('id'))) if i.get('id') else None
        if w:
            i['text'], i['done'] = f"{i.get('text')} · {w}", False
        out.append(i)
    if holds.get(''):
        out.append({'id': 'held', 'text': f"held · {re.sub(r'^held:\s*', '', _s(holds['']))}", 'done': False})
    return out


def held_note(holds):
    """Format held-reason summary note for a held subtask or task."""
    k = [x for x in (holds or {}) if x]
    return f"held: {', '.join(k)}" if k else _s((holds or {}).get(''))


def spec_items(spec, task=''):
    """ConvertTo-KitSpecItems."""
    its = [{'id': _s(i.get('code')), 'desc': _s(i.get('desc')), 'text': tracker.item_text(_s(i.get('code')), _s(i.get('desc')), list(i.get('mrs') or [])),
            'done': bool(i.get('done'))} for i in (_d(spec).get('items') or []) if _d(i).get('code')]
    return set_item_holds(its, item_holds(task, its)) if task and its else its


def update_parent_items(parent, pt=None, code_of=None):
    """Update-KitParentItems: spec items + one line per subtask, ticked once closed and not held -> 'parent items ...' or None."""
    from _kit.markdown import letters
    code_of = code_of or {}
    if not pt:
        tracker.clear_memo(parent)
        pt = tracker.get_task(parent)
    pt = _d(pt)
    subs = [s for s in pt.get('subtasks') or [] if _d(s).get('id')]
    if not subs:
        return None
    update_parent_meta(parent, pt)
    px = _d(read_state(task_file(parent)))
    items = spec_items(px.get('spec'), parent)
    for s in subs:
        sx = _d(read_state(task_file(_s(s['id']))))
        sc = _d(sx.get('spec')).get('code') or next((x.get('code') for x in _d(px.get('spec')).get('subtasks') or [] if _s(_d(x).get('id')) == _s(s['id'])), None)
        code = _s(sc) if sc else _s(code_of.get(s['id'])) if code_of.get(s['id']) else _s(s['id'])
        txt = tracker.item_text(code, re.sub(r'^\s*\[[^\]]*\]\s*', '', _s(s.get('name'))), [s['url']] if s.get('url') else [])
        items.append({'text': txt + (f" · {sx['heldNote']}" if sx.get('heldNote') else ''),
                      'done': bool(not sx.get('heldNote') and tracker.status_is(_s(s.get('status')), 'closed'))})
    sig = letters(';'.join([ITEMS_SIG_V] + [f"{i.get('text')}|{'True' if i.get('done') else 'False'}" for i in items]))
    if sig == _s(px.get('parentItemsSig')):
        return None
    set_task_checklist(parent, items_label(), items, prune=True)
    update_task_index(parent, lambda x: x.update(parentItemsSig=sig, itemsFrom='subtasks'))
    return f"parent items {parent}: {len([i for i in items if i.get('done')])}/{len(items)} done"


def update_parent_meta(parent, pt=None):
    """Update-KitParentMeta: a keyed parent's Children count and shape follow its subtasks."""
    if not pt:
        tracker.clear_memo(parent)
        pt = tracker.get_task(parent)
    pt = _d(pt)
    pm = task_meta(_s(pt.get('description')))
    if not pm.get('key') or _s(pm.get('children')) == str(len([s for s in pt.get('subtasks') or [] if _d(s).get('id')])):
        return
    tracker.clear_memo(parent)
    fp = _d(tracker.get_task(parent))
    tracker.set_description(parent, set_task_meta(_s(fp.get('description')), shape_meta(fp, pm['key'])))


def merge_task_spec(old, new):
    """Merge-KitTaskSpec: items / subtasks by code, decisions by id, docs by doc key; any other field replaces; an entry without its key is kept."""
    m = dict(old or {})
    for k, v in (new or {}).items():
        key = {'items': 'code', 'subtasks': 'code', 'decisions': 'id'}.get(k)
        if k == 'docs' and isinstance(v, dict) and isinstance(m.get(k), dict):   # one doc link never drops the others (Spec)
            m[k] = {**m[k], **v}
            continue
        if not key:
            m[k] = v
            continue
        by, loose = {}, []
        for e in list(m.get(k) or []) + list(v or []):
            if not e:
                continue
            if not isinstance(e, dict) or not e.get(key):
                loose.append(e)
                continue
            by.setdefault(_s(e[key]), {}).update(e)
        m[k] = list(by.values()) + loose
    return m


# ---- move: tracker move and group
def move_task(id, parent='', list_='', top=False, dry_run=False):
    """Move-KitTask (K54): the adapter's move, then the task state and both parents' Items and tags."""
    from _kit.paths import kit_stamp
    frm = _s(_d(tracker.get_task(id)).get('parent'))
    out = tracker.move_task(id, parent, list_, top)
    if dry_run:
        return out

    def ch(x):
        sp = x.get('spec')
        if isinstance(sp, dict):
            if top:
                sp.pop('parent', None)
            elif parent:
                sp['parent'] = parent
            if list_:
                sp['list'] = list_
        x['moves'] = [m for m in x.get('moves') or [] if m] + [{'at': kit_stamp(), 'from': frm, 'parent': '' if top else parent, 'list': list_}]
    update_task_index(id, ch)
    ps = list(dict.fromkeys(p for p in (frm, parent) if p))
    tags = [set_shape_tags(id)] + [set_shape_tags(p) for p in ps]
    items = []
    for p in ps:
        try:
            items.append(update_parent_items(p))
        except Exception as e:
            items.append(f'parent items {p}: {e}')
    return ' · '.join(_s(x) for x in [out] + items + tags if x)


def task_group(parent, tasks, spec, dry_run=False):
    """Group subtasks under one parent task (moving or linking cross-list items per K54) -> output lines."""
    from crafty.lib.tracker_verb import publish_task_spec
    if not parent:
        if dry_run:
            return [f"would create the parent from the spec ({_d(spec).get('title')}), then group: {', '.join(tasks)}"]
        parent = _s(_d(publish_task_spec(spec)).get('id'))
        if not parent:
            raise RuntimeError('tracker group: the parent was not created')
    pt = _d(tracker.get_task(parent))
    if not pt.get('name'):
        raise RuntimeError(f'tracker group: no task {parent} (UNKNOWN)')
    px = _d(read_state(task_file(parent)))
    if not isinstance(px.get('spec'), dict):
        raise RuntimeError(f'tracker group: {parent} has no kit spec: tracker update {parent} -Spec <json> (crafty.py "task spec") first')
    sp = px['spec']
    its = [i for i in sp.get('items') or [] if i]
    plan = []
    for tid in dict.fromkeys(t for t in tasks if t and t != parent):
        t = _d(tracker.get_task(tid))
        if not t.get('name'):
            plan.append({'id': tid, 'how': 'missing', 'code': '', 'list': ''})
            continue
        tu = _s(t.get('url')) or tracker.url(tid)
        hit = next((i for i in its if tu in f"{i.get('desc')} {' '.join(i.get('mrs') or [])}"), None)
        if not hit and not re.match(r'^\d+$', tid):
            hit = next((i for i in its if re.search(rf'(?<![\w!#/-]){re.escape(tid)}(?![\w])', _s(i.get('desc')), re.I)), None)
        code = _s(_d(hit).get('code')) or _s(_d(_d(read_state(task_file(tid))).get('spec')).get('code')) or tid
        how = 'already' if _s(t.get('parent')) == parent else 'subtask' if not _s(pt.get('list')) or _s(t.get('list')) == _s(pt.get('list')) else 'link'
        if hit:
            sd = re.sub(r'[\s·,;]+$', '', re.sub(r'https?://\S+', '', _s(hit.get('desc')))).strip()
        else:
            sd = _s(next((x.get('desc') for x in sp.get('subtasks') or [] if _s(_d(x).get('id')) == tid), ''))
        plan.append({'id': tid, 'code': code, 'how': how, 'name': sd or re.sub(r'^\s*\[[^\]]*\]\s*', '', _s(t.get('name'))), 'url': tu, 'list': _s(t.get('list'))})
    lines = [f"{p['how']} {p['id']}{f' ({p['code']})' if p['code'] and p['code'] != p['id'] else ''}"
             f"{f' · list {p['list']}, parent list {pt.get('list')}: Items link' if p['how'] == 'link' else ''}" for p in plan]
    if dry_run:
        return [f"group under {parent} ({pt.get('name')}):"] + lines
    mv = []
    for p in [p for p in plan if p['how'] == 'subtask']:
        try:
            move_task(p['id'], parent)
        except Exception as e:
            p['how'] = 'failed'
            mv.append(f"  {p['id']}: {e}")
    subs = [p for p in plan if p['how'] in ('subtask', 'already')]
    sub_codes, sub_ids = [p['code'] for p in subs], [p['id'] for p in subs]
    lk = {p['code']: p for p in plan if p['how'] == 'link'}
    new_items = []
    for i in its:
        if _s(i.get('code')) in sub_codes:
            continue
        if _s(i.get('code')) in lk:
            i['mrs'] = list(dict.fromkeys(x for x in list(i.get('mrs') or []) + [lk.pop(_s(i['code']))['url']] if x))
        new_items.append(i)
    sp['items'] = new_items + [{'code': p['code'], 'desc': p['name'], 'mrs': [p['url']]} for p in lk.values()]
    sp['subtasks'] = [s for s in sp.get('subtasks') or [] if s and _s(s.get('id')) not in sub_ids] + [{'code': p['code'], 'desc': p['name'], 'id': p['id']} for p in subs]
    update_task_index(parent, lambda x: x.update(spec=sp, parentItemsSig=''))
    try:
        pub = _d(publish_task_spec({}, task=parent))
    except Exception as e:
        pub = {'parent': f'the moves stand; {parent} text not re-rendered: {e} -> tracker update {parent} -Spec <shorter items / subtasks desc>'}
    n = {h: len([p for p in plan if p['how'] == h]) for h in ('subtask', 'already', 'link')}
    bad = len([p for p in plan if p['how'] in ('missing', 'failed')])
    head = f"grouped under {parent} ({tracker.url(parent)}): {n['subtask']} moved, {n['already']} already, {n['link']} linked{f', {bad} not grouped' if bad else ''}"
    return [head] + lines + mv + ([_s(pub['parent'])] if pub.get('parent') else [])


# ---- status roles: fixed roles, the transition table, live names per scope (owner, 2026-11-19)
STATUS_ROLES = ('open', 'inProgress', 'review', 'failedReview', 'promoted', 'inTest', 'failedTesting', 'closed', 'onHold')   # onHold: no rank, never set
STATUS_RANK = {'open': 0, 'inProgress': 1, 'failedReview': 1, 'failedTesting': 1, 'review': 2, 'promoted': 3, 'inTest': 4, 'closed': 5}
STATUS_EDGES = {'review': ('failedReview', 'inProgress'), 'failedReview': ('inProgress',), 'promoted': ('failedTesting',), 'inTest': ('failedTesting',), 'failedTesting': ('inProgress',)}
_SCOPES = {'roles': {}, 'all': None, 'set': {}, 'loud': set()}


def status_edge(frm, to):
    """Check whether status role transition is allowed (returns True when role is unreadable by kit)."""
    if frm not in STATUS_RANK or to not in STATUS_RANK:
        return True
    return to in STATUS_EDGES.get(frm, ()) or (to not in ('failedReview', 'failedTesting') and STATUS_RANK[to] > STATUS_RANK[frm])


def status_word(name):
    """ConvertTo-KitStatusWord."""
    return re.sub(r'[\W_]', '', _s(name)).lower()


def scope_roles(scope, refresh=False):
    """Fetch and cache live scope status names mapped by role (cached tracker.statusCacheHours), or None."""
    import json, time
    from _kit import adapters
    from _kit.params import param
    from _kit.paths import kit_stamp
    scope = _s(scope).strip()
    if not scope:
        return None
    tracker._ensure()
    ty = tracker.TYPE
    key = f'{ty}|{scope}'
    if not refresh and key in _SCOPES['roles']:
        return _SCOPES['roles'][key]
    f = osp.join(kit_path('tracker-statuses', create=True), re.sub(r'[^\w.-]', '_', f'{ty}-{scope}') + '.json')
    c = None
    if not refresh and osp.isfile(f) and (time.time() - osp.getmtime(f)) / 3600 < float(param('tracker.statusCacheHours') or 24):
        try:
            c = json.load(open(f, encoding='utf-8-sig'))
        except (OSError, ValueError):
            c = None
    c = c if isinstance(c, dict) else None
    live = [x for x in c.get('statuses') or [] if isinstance(x, dict)] if c else None   # a null / non-object entry (old or test cache) is skipped
    ad = _d(adapters.ADAPTERS.get('tracker', {}).get(ty))
    if not c and not tracker.DRY and ad and (tracker.tr_can('statuses') or ('*' in ad and ty != 'command')):
        try:
            live = [{'name': _s(x.get('name')).strip(), 'type': _s(x.get('type')).lower()} for x in tracker.tr_a('statuses', {'scope': scope}) or [] if _s(_d(x).get('name')).strip()]
        except Exception as e:
            _warn(f"tracker ({ty}): statuses of {scope} not read ({_s(e).splitlines()[0] if _s(e) else e}): default names")
            live = None
        if live:
            with open(f, 'w', encoding='utf-8') as fh:
                json.dump({'scope': scope, 'type': ty, 'at': kit_stamp(), 'statuses': live}, fh, indent=1)
        else:
            live = None
    m = to_scope_roles(scope, live)
    m['fresh'] = not c
    _SCOPES['roles'][key] = m
    return m


def to_scope_roles(scope, live):
    """ConvertTo-KitScopeRoles: an override, else the role's default names found live, else (open, closed) the tracker's own type."""
    from _kit.config import vocab
    ov = _d(_d(setting('tracker.statusMap', None)).get(scope))
    st = tracker.statuses()
    roles = {}
    for r in STATUS_ROLES:
        want = ov.get(r) if r in ov else st.get(r)
        want = [_s(x) for x in (want if isinstance(want, list) else [want]) if _s(x).strip()]
        if live is None or r in ov:
            names = want
        else:
            names = [x['name'] for w in (status_word(y) for y in want) for x in live if status_word(x.get('name')) == w]
        roles[r] = list(dict.fromkeys(names))
    oth = ov.get('other') if 'other' in ov else vocab().get('statusOther')
    other = [_s(x) for x in (oth if isinstance(oth, list) else [oth]) if _s(x).strip()]
    known = {status_word(x) for v in roles.values() for x in v} | {status_word(x) for x in other}
    for r, ks in (('open', ('open', 'new', 'unstarted')), ('closed', ('closed', 'done', 'completed'))):   # a name of no role: the tracker's own type
        if live and r not in ov:
            roles[r] += [x['name'] for x in live if x.get('type') in ks and status_word(x.get('name')) not in known]
    known |= {status_word(x) for r in ('open', 'closed') for x in roles[r]}
    return {'scope': scope, 'live': live is not None, 'names': [x.get('name') for x in live or []], 'roles': roles, 'other': other, 'fresh': False,
            'unmapped': [x.get('name') for x in live or [] if status_word(x.get('name')) not in known]}


def label_live(labels):
    """__TrLabelLive: github / gitlab statuses: open, closed, each status label, every role's default name."""
    lp, st = tracker.label_prefix(), tracker.statuses()
    ls = [_s(x)[len(lp):] for x in labels or [] if _s(x).lower().startswith(lp.lower())]
    out = [{'name': _s((st.get('open') or [''])[0]), 'type': 'open'}, {'name': _s((st.get('closed') or [''])[0]), 'type': 'closed'}]
    extra = ls + [(st[r] or [''])[0] for r in st if r not in ('open', 'closed') and not any(x in (st[r] or []) for x in ls)]
    return out + [{'name': x, 'type': 'custom'} for x in extra if x]


def missing_roles(m):
    """Roles a live scope lacks that dead-end the deploy flow: promoted there, inTest not (deploy intest keeps its tasks)."""
    r, ov = _d(m).get('roles') or {}, _d(_d(setting('tracker.statusMap', None)).get(_d(m).get('scope')))
    off = 'inTest' in ov or tracker.status_off('inTest')   # turned off on purpose: statusMap.<list>.inTest null, steps.tracker.inTest off
    return ['inTest'] if _d(m).get('live') and r.get('promoted') and not r.get('inTest') and not off else []


def scopes_check(scopes=None):
    """Every tracked list read live -> ([(scope, unmapped names)], [scopes not read]): the setup -Check row."""
    ms = [scope_roles(sc, refresh=True) or {'scope': sc} for sc in (tracked_scopes() if scopes is None else scopes)]
    return [(m['scope'], m['unmapped']) for m in ms if m.get('unmapped')], [m['scope'] for m in ms if not m.get('live')]


def tracked_scopes():
    """The configured containers: tracker.list, then every trackerLists entry."""
    from _kit.config import value
    return list(dict.fromkeys(_s(x) for x in [setting('tracker.list', '')] + list(value('trackerLists', []) or []) if _s(x).strip()))


def show_scope_roles(scope):
    """Show-KitScopeRoles: tracker roles [<scope>] (read live; none: every tracked list) -> lines; unmapped names exit 1."""
    scopes = [scope] if scope else tracked_scopes()
    if not scopes:
        print('tracker: usage: tracker roles [<scope: list / project / team id, repo>] (none: tracker.list + trackerLists)')
        sys.exit(2)
    lines, bad = [], 0
    for sc in scopes:
        m = scope_roles(sc, refresh=True) or {}
        lines += [f"scope {m['scope']} ({tracker.TYPE}, {'live names' if m['live'] else 'default names: no live list'}):"]
        lines += ['  {0:<14} {1}'.format(r, ' / '.join(v) if v else '- (step skipped)') for r, v in m['roles'].items()]
        o = [x for x in m['names'] if x in m['other']]
        if o:
            lines.append('  {0:<14} {1}'.format('other (no role)', ' / '.join(o)))
        lines += [f"MISSING ROLE {r} in scope {m['scope']}: its promoted tasks never reach {r} (deploy intest keeps them); add the status on the board or tracker.statusMap.{m['scope']}.{r}" for r in missing_roles(m)]
        if m['unmapped']:
            bad += 1
            lines.append(f"UNMAPPED: {', '.join(m['unmapped'])}: kit.local.json tracker.statusMap.{m['scope']}.<role> (or .other)")
    if bad:
        print('\n'.join(lines))
        sys.exit(1)
    return lines


def scope_watch():
    """Return one WATCH flag per cached tracker scope with unmapped live status names (UNMAPPED STATUS) or a dead-end role (MISSING ROLE)."""
    return [{'what': f"UNMAPPED STATUS tracker scope {m['scope']}: status(es) {', '.join(repr(x) for x in m['unmapped'])} map to no role",
             'action': f"kit.local.json tracker.statusMap.{m['scope']}.<role> = '<name>' (.other: names that are no role); check: crafty.py tracker roles {m['scope']}"}
            for m in cached_scope_roles() if m.get('unmapped')] + \
        [{'what': f"MISSING ROLE {r} in tracker scope {m['scope']}: its statuses ({', '.join(m.get('names') or [])}) have none for {r}; deploy intest keeps its promoted tasks",
          'action': f"the owner adds a {r} status to that list, or kit.local.json tracker.statusMap.{m['scope']}.{r} = '<name>'; check: crafty.py tracker roles {m['scope']}"}
         for m in cached_scope_roles() for r in missing_roles(m)]


def failed_live(ids, trk, cache):
    """Select-KitFailedLive: ids still back in the dev flow (a cached view -> the live role decides; the live view renews the cache)."""
    from _kit.paths import kit_stamp

    def bk(i, st, sc=''):
        return tracker.status_is(st, 'failedTesting', sc) or (_d(trk.get(i)).get('done') and tracker.status_is(st, 'inProgress', sc))
    out = []
    for i in ids:
        if not bk(i, _s(_d(cache.get(i)).get('st'))):
            continue
        try:
            tracker.clear_memo(i)
            lv = _d(tracker.get_task(i))
        except Exception:
            lv = {}
        if lv.get('status'):
            cache[i] = {'at': kit_stamp(), 'st': _s(lv['status'])}
            if not bk(i, _s(lv['status']), _s(lv.get('list'))):
                continue
        out.append(i)
    return out


def cached_scope_roles():
    """Return cached status-role mappings for all scopes of active tracker type."""
    import glob, json
    if _SCOPES['all'] is None:
        tracker._ensure()
        sc = []
        for f in glob.glob(osp.join(kit_path('tracker-statuses'), f'{tracker.TYPE}-*.json')):
            try:
                s = _s(json.load(open(f, encoding='utf-8-sig')).get('scope'))
            except (OSError, ValueError, AttributeError):
                s = ''
            if s:
                sc.append(s)
        _SCOPES['all'] = [m for m in (scope_roles(s) for s in sc) if m]
    return _SCOPES['all']


def scope_status(scope, status):
    """Validate a raw status name against scope's live status list (returns '' if valid)."""
    if not scope or status in tracker.statuses():
        return ''
    m = scope_roles(scope)
    if not m or not m['names'] or any(status_word(x) == status_word(status) for x in m['names']):
        return ''
    return f"scope {scope} has no status '{status}' (its statuses: {', '.join(m['names'])}; a kit role: crafty.py tracker roles {scope})"


def role_names(role, scope=''):
    """Return status names mapped to role within scope (or default names if unconfigured)."""
    m = scope_roles(scope) if scope else None
    if m and role in m['roles']:
        return list(m['roles'][role])
    return [x for x in tracker.statuses().get(role) or [] if x]


def _role_of(roles, name):
    w = status_word(name)
    return next((k for k, v in roles.items() if any(status_word(x) == w for x in v or [])), '')


def tracker_status_key(name, scope=''):
    """Get-TrackerStatusKey: a live name -> its role: the task's scope (re-read once), the default names, any cached scope; '' = none."""
    if not _s(name).strip():
        return ''
    m = scope_roles(scope) if scope else None
    if m:
        k = _role_of(m['roles'], name)
        if not k and m['live'] and not m['fresh'] and name not in m['other']:
            k = _role_of((scope_roles(scope, refresh=True) or {}).get('roles') or {}, name)
        if k:
            return k
    k = _role_of(tracker.statuses(), name)
    if k:
        return k
    return next((k for k in (_role_of(m['roles'], name) for m in cached_scope_roles()) if k), '')


def status_writer():
    """Return current non-privileged writer agent ID (or '' for coordinator, supervise, human)."""
    from _kit.log import who
    a = _s(_d(who()).get('agent'))
    return a if a and not re.match(r'^(main|coordinator|supervise)$', a, re.I) else ''


def open_subtasks(was):
    """The open subtasks a parent's status follows ([]: it sets its own; also when one is held or has a status the kit does not know)."""
    sc = _s(_d(was).get('list'))
    subs = [s for s in _d(was).get('subtasks') or [] if _d(s).get('id')]
    opn = [s for s in subs if not tracker.status_is(_s(s.get('status')), 'closed', sc)]
    return [] if any(tracker_status_key(_s(s.get('status')), sc) in ('', 'onHold') for s in subs) else opn


def unmapped_status(name, scope=''):
    """One loud UNMAPPED STATUS line per name and scope (stderr), never a silent skip; returns it."""
    ln = f"UNMAPPED STATUS {name} (list {scope or '?'}): no kit role; crafty.py tracker roles {scope}, then tracker.statuses.<role> or tracker.statusMap.<list>.<role>"
    if (name, scope) not in _SCOPES['loud']:
        _SCOPES['loud'].add((name, scope))
        print(ln, file=sys.stderr)
    return ln


def status_write(id, status, back, was):
    """Check if status update should be skipped (returning UNCHANGED / SKIPPED reason, or '' to proceed)."""
    from _kit.leases import live
    was = _d(was)
    sc = _s(was.get('list'))
    cur = tracker_status_key(_s(was.get('status')), sc) if was.get('status') else ''
    if status == cur or (not cur and _s(_SCOPES['set'].get(id)) == status):
        return f'UNCHANGED: {id} status {status} (no write)'
    ag = status_writer()
    own = _s(_d(read_state(task_file(id))).get('statusOwner')) if ag and cur in ('inProgress', 'review', 'failedReview') else ''
    if own and own != ag and live({'agent': own}):
        return f"SKIPPED: {id} kept '{was.get('status')}': {own} owns its code round, not {ag}"
    if not back and cur and not status_edge(cur, status):
        return f"SKIPPED: {id} kept '{was.get('status')}': {cur} -> {status} is no role transition (a new code round on it: -Back '<why>')"
    opn = open_subtasks(was)
    if status == 'failedTesting' or not opn:
        return ''
    sy = sync_tracker_parent(parent_id=id)
    if _s(sy).endswith(f'-> {tracker.resolve_status(status)} (follows its open subtasks)'):
        return f'MOVED: {id} set to {status} by its open subtasks ({sy})'   # not SKIPPED: the caller sees it moved
    return f"SKIPPED: {id} not set to {status}: it follows its {len(opn)} open subtask(s){f' ({sy})' if sy else ''}"


def in_test_write(id, raw, status, proof, scope, say=True):
    """Resolve-KitInTestWrite: an inTest alias is refused without a deploy proof ('deploy-intest' or a deploy-log record listing its MRs)."""
    import datetime as dt
    from _kit.host import mr_keys
    from _kit.jsonio import read_tracking
    from _kit.log import read_log
    rk = status if status in tracker.statuses() else tracker_status_key(raw, scope)
    if say and rk and rk != raw:
        print(f"tracker: status '{raw}' -> {rk}")
    if rk != 'inTest':
        return status
    p = _s(proof).strip()
    if proof != 'deploy-intest':
        recs = [r for r in read_log(['deploy-log'], dt.datetime.now() - dt.timedelta(days=30))   # param-ok: lookback for a proof id
                if r.get('event') == 'record' and p and (_s(r.get('target')).lower() == p.lower() or _s(r.get('at')) == p)]
        if not recs:
            raise RuntimeError(f'tracker: {id} not set: inTest only after a deploy: use promoted for merged work (deploy intest, or -Deployed <deploy record: its target or time>)')
        tf = _d(read_state(task_file(id)))
        mrs = tf['track'].get('mrs') if isinstance(tf.get('track'), dict) else _d(_d(_d(read_tracking()).get('tasks')).get(id)).get('mrs')
        mine = list(dict.fromkeys(mr_keys(mrs or [])))
        listed = mr_keys([m for r in recs for m in (r.get('mrs') or [])])
        miss = [m for m in mine if m not in listed]
        if miss:
            raise RuntimeError(f"tracker: {id} not set: no deploy record of '{p}' lists its MR(s) {', '.join(miss)}: deploy record -Env <target> -Mrs ... first")
    return 'inTest'


def send_queued_status(id, status):
    """Send-KitQueuedStatus: a queued status checked again when sent."""
    try:
        tracker.clear_memo(id)
        w = tracker.get_task(id)
    except Exception:
        w = None
    sk = status_write(id, status, '', w)
    if sk:
        return f'dropped: {sk}'
    return tracker._set_status_raw(id, status, _s(_d(w).get('list')))


def complete_status_write(id, status, r, was, back):
    """Complete-KitStatusWrite: this process's memo, the round's owner, inTestAt, then the parent follows its children."""
    from _kit.paths import kit_stamp
    if re.match(r'^QUEUED', _s(r)) or tracker.DRY:
        return
    _SCOPES['set'][id] = status
    was = _d(was)
    ag = status_writer()
    try:
        tf = task_file(id)
        x0 = _d(read_state(tf))
        if status in ('promoted', 'inTest', 'closed') and x0.get('statusOwner'):
            update_task_index(id, lambda x: x.pop('statusOwner', None))
        elif ag and status in ('inProgress', 'review') and (back or not x0.get('statusOwner')):
            update_task_index(id, lambda x: x.__setitem__('statusOwner', ag))
        nm = bool(status == 'inTest' and was and tracker.mine_only() and tracker.me() and not tracker.assigned(was.get('assignees')))
        if status == 'inTest':
            def ch(x):
                x['inTestAt'] = kit_stamp()
                if nm:
                    x['notMine'] = True
                else:
                    x.pop('notMine', None)
            update_task_index(id, ch)
        elif _d(read_state(tf)).get('inTestAt'):
            update_task_index(id, lambda x: x.pop('inTestAt', None))
    except Exception as e:
        _warn(f'tracker: round owner of {id} not kept: {e}')
    if status == 'promoted':
        promoted_live_check(id)
    if was.get('parent'):
        sync_tracker_parent(id, tracker.resolve_status(status), _s(was['parent']), reopen=tracker.status_is(_s(was.get('status')), 'closed'))


def promoted_live_check(id):
    """A promoted task whose MRs went live before it was promoted moves to inTest now: due for supervise's named retry, and
    one detached deploy intest -Task for every due task (the deploy already ran on a person's word; its probe is the proof)."""
    import datetime, json, time
    from _kit import jsonio, os_, proc
    from _kit.params import param
    from _kit.paths import kit_stamp
    try:
        jsonio.set_task_fields(id, {'inTestDue': kit_stamp('stored')})
        pf = osp.join(kit_path('deploys', create=True), 'intest-promote.json')
        pj, now = _d(jsonio.read_json(pf)), time.time()
        busy = now - float(pj.get('at') or 0) < 120 or proc.pid_alive(pj.get('pid'), pj.get('start'))   # POSIX: the pid is the exited sh launcher
        if not os.environ.get('KIT_TESTS_SNAPSHOT') and not busy:   # one child at a time; a later promote stays due for supervise
            cut = kit_stamp('stored', datetime.datetime.fromtimestamp(now - 3600 * float(param('deploy.inTestDueHours') or 24), datetime.timezone.utc))
            due = sorted(k for k, t in jsonio.read_tracking()['tasks'].items() if str(_d(t).get('inTestDue') or '') > cut) or [id]
            pid = os_.start_detached(proc.python_exe(), ['-X', 'utf8', osp.join(KITLIB, 'bossy', 'bossy.py'), 'deploy', 'intest', '-Apply', '-Quiet', '-Task', ','.join(due)])
            jsonio.write_atomic(pf, json.dumps({'pid': pid, 'start': proc.pid_start(pid), 'at': now}))
    except Exception as e:
        _warn(f'tracker: in-test check of {id} not started (supervise retries it): {e}')


def parent_status_target(parent_key, child_keys, new_child=False, reopen=False):
    """Derive target parent status role from least-advanced open subtask (reopening closed parents on new children); a held
    subtask: no guess (as an unknown one); a held parent moves only to inTest, once every open subtask is in test (owner 2026-12-21)."""
    opn = [k for k in child_keys if k and k in STATUS_RANK and k != 'closed']
    if 'onHold' in child_keys:
        return ''
    if parent_key == 'onHold':
        return 'inTest' if opn and all(STATUS_RANK[k] == STATUS_RANK['inTest'] for k in opn) else ''
    if parent_key not in STATUS_RANK:
        return ''
    if not opn:
        return ''
    t = sorted(opn, key=lambda k: STATUS_RANK[k])[0]
    if t in ('failedTesting', 'failedReview'):
        t = 'inProgress'
    go = (new_child or reopen) if parent_key == 'closed' else STATUS_RANK[t] != STATUS_RANK[parent_key]
    return t if go and t != parent_key else ''


def tracker_key(id):
    """ConvertTo-KitTrackerKey: '...#id' and the branch tag cut -> the bare id."""
    v = re.sub(r'^.*#', '', _s(id).strip())
    tag = conf().tracker_tag
    return re.sub('^' + re.escape(tag), '', v, flags=re.I) if tag else v


def sync_tracker_parent(child_id='', child_status='', parent_id='', new_child=False, reopen=False, dry_run=False, depth=0):
    """Sync-TrackerParent: the parent follows its open subtasks; dry_run returns the plan; never raises."""
    from _kit.log import write_log
    if tracker.DRY or depth > 3:
        return None
    try:
        if not parent_id and child_id:
            parent_id = _s(_d(tracker.get_task(child_id)).get('parent'))
        if not parent_id:
            return None
        tracker.clear_memo(parent_id)
        p = _d(tracker.get_task(parent_id))
        if not p.get('name'):
            return None
        names, found, sc = [], False, _s(p.get('list'))
        for s in p.get('subtasks') or []:
            if child_status and child_id and tracker_key(_d(s).get('id')) == tracker_key(child_id):
                found = True
                names.append(child_status)
            else:
                names.append(_s(_d(s).get('status')))
        if child_status and child_id and not found:
            names.append(child_status)
        keys = [tracker_status_key(n, sc) for n in names]   # the parent's list: its type fallback too
        if any(not k for k in keys):
            for n in [n for n, k in zip(names, keys) if not k]:
                unmapped_status(n, sc)
            return None   # a subtask status the kit does not know: guess nothing, say it
        frm = tracker_status_key(_s(p.get('status')), _s(p.get('list')))
        t = parent_status_target(frm, keys, new_child, reopen)
        if not t or tracker.status_off(t) or (_s(p.get('list')) and not role_names(t, _s(p.get('list')))):
            return None
        plan = f"parent {parent_id}: {p.get('status')} -> {tracker.resolve_status(t)} (follows its open subtasks)"
        if dry_run:
            return plan
        tracker.write('status', parent_id, t, lambda: tracker._set_status_raw(parent_id, t, _s(p.get('list'))))
        write_log('calls', 'parent-status', {'task': parent_id, 'from': _s(p.get('status')), 'to': t})
        print(f'tracker: {plan}')
        if p.get('parent'):
            sync_tracker_parent(parent_id, tracker.resolve_status(t), _s(p['parent']), depth=depth + 1)
        return plan
    except Exception as e:
        _warn(f"tracker: parent status of {parent_id} not synced: {_s(e).split(chr(10))[0]}")
        return None


# ---- task text: the task template's gaps, legacy fill
def task_text_gaps(name, text, subtask=False, bug=False):
    """Return required section labels missing from task description (keeping Bug section rules distinct)."""
    if not _s(text).strip():
        return ['a description']
    if bug or is_bug_name(name):
        return []
    out = []
    for sec in task_template():
        if _s(sec.get('required')).lower() == 'subtask' and not subtask:
            continue
        if _s(sec.get('required')).lower() == 'false':
            continue
        alt = sec.get('alt')
        lb = '|'.join(re.escape(_s(x)) for x in [sec.get('label')] + (alt if isinstance(alt, list) else [alt]) if x)
        if not re.search(rf'(?im)^(?:\s*\d+[.)])?\W{{0,6}}(?:{lb})\b(?:\s+\w+){{0,2}}(?:\s*\([^)\r\n]*\))?\W{{0,3}}(?::|\s+[-–—]|\s*$)', _s(text)):
            out.append(_s(sec.get('label')))
    return out


def legacy_fill(text, gaps):
    """Derive missing sections from legacy Background / Summary / doc link text -> {Fill, Done, Text}."""
    d, fill = _s(text).replace('\r\n', '\n'), {}

    def first(rx):
        m = re.search(rx, d)
        return re.sub(r'\s*\n\s*', ' ', re.split(r'\n\s*\n', m.group('b'))[0]).strip() if m else ''
    bg = first(r'(?im)^\W{0,4}Background\W{0,3}[:\s]+(?P<b>[^\n#].*(?:\n(?!\s*\n|#|\*\*).*)*)') or first(r'(?im)^#+\s*Background\s*\n+(?P<b>(?:.|\n)+)')
    sm = first(r'(?im)^#+\s*Summary\s*\n+(?P<b>(?:.|\n)+)') or first(r'(?im)^\W{0,4}Summary\W{0,3}[:\s]+(?P<b>[^\n#].*(?:\n(?!\s*\n|#|\*\*).*)*)')
    lk = [f"- {m.group('n').strip()}: {m.group('u')}" for m in re.finditer(r'(?im)^\W{0,4}(?P<n>(?!Testing)[A-Za-z][\w ()-]{0,30}?):\W{0,3}\s*\[[^\]]*\]\((?P<u>https?://[^)\s]+)\)', d)]
    lk += list(dict.fromkeys(f'- MR: {m.group(1)}' for m in re.finditer(r'(?<![\w/])([\w.-]+!\d+)(?!\d)', d)))
    lbl = {'problem': bg, 'goal': sm}
    for sec in task_template():
        k, lb = _s(sec.get('key')), _s(sec.get('label'))
        if lb not in gaps:
            continue
        if k in ('problem', 'goal') and lbl[k]:
            fill[lb] = f'**{lb}:** {lbl[k]}'
        elif k == 'links' and lk:
            fill[lb] = f'**{lb}:**\n' + '\n'.join(lk)
        elif k == 'items':
            fill[lb] = f'**{lb}:** MRs'
    itl = items_label()
    if len(fill) == 1 and itl in fill:
        fill.pop(itl)   # Items alone: an owner's plain task, not an old spec
    return {'Fill': fill, 'Done': list(fill), 'Text': '\n\n'.join(fill.values())}


def resolve_legacy_gap(id, t, gap, file=''):
    """Resolve-KitLegacyGap -> {Line, Gap, T}: the derived sections appended (file set: a dry run)."""
    t = _d(t)
    no = {'Line': [], 'Gap': list(gap or []), 'T': t}
    lg = legacy_fill(_s(t.get('description')), gap or [])
    if not lg['Done'] or any(g not in lg['Done'] for g in gap or []):
        return no
    if not file:
        try:
            tracker.set_description(id, f"{_s(t.get('description')).rstrip()}\n\n{lg['Text']}")
            tracker.clear_memo(id)
            no['T'] = tracker.get_task(id)
        except Exception as e:
            no['Line'] = f"TASKS LEGACY {id}: not written ({_s(e).split(chr(10))[0]})"
            return no
    no['Line'] = f"TASKS LEGACY {id}: {'would append' if file else 'appended'} {', '.join(lg['Done'])} derived from its Background / Summary / links (existing text kept)"
    no['Gap'] = []
    return no


# ---- track lines: ATTENTION / LAG lines a hold or a later status makes stale
def held_line(line, held):
    """Return True if text indicates a held subtask/item status line."""
    m = re.match(r'^(LAG|ATTENTION) (?P<tid>[^\s:]+):', _s(line), re.I)
    return bool(m and m.group('tid') in held and (re.match('^LAG', line, re.I) or re.search(r'no (testing-doc link)|task id not readable', line, re.I)))


def track_line_stale(line):
    """Return True if cached missing-doc ATTENTION notice is stale because task progressed."""
    m = re.match(r'^ATTENTION (?P<t>\S+): .*(no testing-doc link|task id not readable)', _s(line), re.I)
    if not m:
        return False
    try:
        st = _s(_d(tracker.get_task(m.group('t'))).get('status'))
    except Exception:
        st = ''
    return tracker.status_is(st, ['promoted', 'inTest', 'closed'])


# ---- task ids: a kit key -> the tracker's native id
_KEY_IDS = {}


def resolve_tracker_id(id, soft=False):
    """Resolve-TrackerId: a kit key -> the id a read of that keyed task recorded (cache task-keys.json), else refused."""
    ty = tracker.TYPE
    if ty in ('none', 'local') or not re.match(r'^[A-Z]{2,6}-[A-Z]{2,6}-\d{2,}$', _s(id)):
        return id
    m = _d(read_state(osp.join(kit_path('cache', create=True), 'task-keys.json')))
    if m.get(id):
        return _s(m[id])
    if soft:
        return id
    raise RuntimeError(f"tracker ({ty}): {id} is a kit key, not a {ty} task id: pass the native id (the task URL's id; its description's kit table names {id})")


def save_tracker_key(task):
    """Save-TrackerKey: a keyed task read -> key: native id (once per process)."""
    from _kit.log import write_log
    task = _d(task)
    ky = (task_meta(_s(task.get('description'))).get('key') or name_key(_s(task.get('name')))) if task.get('name') else ''
    tid = _s(task.get('id'))
    if not ky or not tid or tid == ky or _KEY_IDS.get(ky) == tid:
        return
    f = osp.join(kit_path('cache', create=True), 'task-keys.json')
    _KEY_IDS[ky] = tid
    try:
        with locked(f):
            m = _d(read_state(f))
            if m.get(ky) != tid:
                m[ky] = tid
                write_state(f, m)
    except Exception as e:
        write_log('calls', 'task-keys', {'key': ky, 'error': str(e)})


def clock_phase(script, verb, named=None):
    """Map verb name in vocab.json clockPhases -> {phase, task?} ('<script> <verb>:<step>' checked first)."""
    import subprocess
    from _kit.config import vocab
    named = named or {}
    mp = _d(vocab().get('clockPhases'))
    if not mp:
        return None
    key, step = f'{script} {verb}', _s(named.get('Step')).lower()
    ph = (mp.get(f'{key}:{step}') if step else None) or mp.get(key)
    if not ph:
        return None
    tk, br = _s(named.get('Task')), _s(named.get('Branch'))
    d = next((_s(x) for x in (named.get('Dir'), named.get('Worktree')) if x), '')
    if not tk and not br and d and osp.exists(d):
        br = subprocess.run(['git', '-C', d, 'branch', '--show-current'], capture_output=True, text=True).stdout.strip()
    rx = tracker.task_tag_rx()
    if not tk and br and rx:
        m = re.search(rx, br)
        if m:
            tk = (m.groupdict().get('id') if 'id' in m.groupdict() else None) or m.group(0)
    o = {'phase': _s(ph)}
    if tk:
        o['task'] = tk
    return o


# ---- order: waits-on links and wave tags (owner 2026-11-23)
def set_task_order(task, waits_on, wave=''):
    """Persist task dependencies/wave via native tracker order or `<!-- kit:order -->` section."""
    waits_on = list(dict.fromkeys(x for x in (_s(w).strip() for w in waits_on or []) if x and x != task))
    nat, wave = [], _s(wave).strip()
    m = re.search(r'(\d+)\s*$', wave)
    if naming_on() and m:
        wave = f'wave-{m.group(1)}'   # "<brief> wave 2" -> wave-2
    if waits_on and tracker.tr_can('dependencies'):
        try:
            tracker.tr_a('dependencies', {'id': task, 'on': waits_on})
            nat.append('links')
        except Exception as e:
            _warn(f'tracker dependencies on {task} failed ({e}): a Waits on line instead')
    if wave and naming_on():
        try:
            set_task_tags(task, [f'wave={wave}'])
            nat.append('tag')
        except Exception as e:
            _warn(f'tracker tags on {task} failed ({e}): a Wave line instead')
    elif wave and tracker.tr_can('labels'):
        try:
            tracker.tr_a('labels', {'id': task, 'add': [f'Wave: {wave}']})
            nat.append('tag')
        except Exception as e:
            _warn(f'tracker labels on {task} failed ({e}): a Wave line instead')
    ln = ([f"**Waits on:** {', '.join(waits_on)}"] if waits_on and 'links' not in nat else []) + ([f'**Wave:** {wave}'] if wave and 'tag' not in nat else [])
    if ln:
        tracker.clear_memo(task)
        tk = _d(tracker.get_task(task))
        if not tk.get('name'):
            raise RuntimeError(f'tracker read of {task} failed')
        nd = tracker.set_desc_section(tk.get('description'), 'order', '\n'.join(ln), '')
        if nd.lower() != _s(tk.get('description')).replace('\r\n', '\n').lower():
            tracker.set_description(task, nd)
    update_task_index(task, lambda x: x.__setitem__('order', {'waitsOn': waits_on, 'wave': wave}))
    how = ' + '.join(([f"native {', '.join(nat)}"] if nat else []) + (['description'] if ln else []))
    return f"order of {task}: waits on {', '.join(waits_on) if waits_on else 'nothing'}{f' · {wave}' if wave else ''} ({how})"


def task_waits_on(id, tk=None):
    """Read waitsOn list and wave tag for a task -> {waitsOn, wave}."""
    tk = _d(tk if tk is not None else tracker.get_task(id))
    ix = _d(_d(read_state(task_file(id))).get('order'))
    m = re.search(r'(?s)<!-- kit:order -->\n(.*?)\n<!-- /kit:order -->', _s(tk.get('description')).replace('\r\n', '\n'))
    sec = m.group(1) if m else ''
    w = list(tracker.tr_a('dependencies', {'id': id, 'on': []}) or []) if tracker.tr_can('dependencies') else []
    w += list(ix.get('waitsOn') or [])
    mw = re.search(r'(?m)^\*\*Waits on:\*\* (.+)$', sec, re.I)
    w += re.split(r',\s*', mw.group(1)) if mw else []
    mv = re.search(r'(?m)^\*\*Wave:\*\* (.+)$', sec, re.I)
    return {'waitsOn': list(dict.fromkeys(x for x in (_s(y).strip() for y in w) if x)),
            'wave': _s(ix['wave']) if ix.get('wave') else (mv.group(1).strip() if mv else '')}


def task_order(parent):
    """Compute topological wave groups for a parent's subtasks (Kahn) plus CYCLE/MISSING/OUTSIDE diagnostics."""
    tracker.clear_memo(parent)
    pt = _d(tracker.get_task(parent))
    if not pt.get('name'):
        raise RuntimeError(f'tracker read of {parent} failed')
    info = {}
    for k in dict.fromkeys(_s(_d(s).get('id')) for s in pt.get('subtasks') or []):
        if not k:
            continue
        tk = _d(tracker.get_task(k))
        o = task_waits_on(k, tk)
        info[k] = {'id': k, 'name': _s(tk.get('name')), 'waitsOn': o['waitsOn'], 'label': o['wave'], 'wave': 0}
    left, n = list(info), 0
    while left:
        ready = [t for t in left if not any(w in left for w in info[t]['waitsOn'])]
        if not ready:
            break
        n += 1
        for r in ready:
            info[r]['wave'] = n
            left.remove(r)
    flags = [f"CYCLE: {', '.join(left)} wait on each other: remove one link"] if left else []
    if len(info) > 1 and not any(t['waitsOn'] for t in info.values()):
        flags.append(f'MISSING: no task under {parent} waits on another: all {len(info)} look parallel (tracker order {parent} -Apply <brief>.order.json)')
    for t in info.values():
        flags += [f"OUTSIDE: {t['id']} waits on {d} (not under {parent})" for d in t['waitsOn'] if d not in info]
        m = re.search(r'(\d+)\s*$', t['label'])
        if m and int(m.group(1)) > 1 and not t['waitsOn']:
            flags.append(f"MISSING: {t['id']} is labelled {t['label']} but waits on nothing")
    return {'parent': parent, 'tasks': list(info.values()), 'waves': n, 'flags': flags}


def format_task_order(order):
    """Format-KitTaskOrder: one row per wave (its tasks run in parallel), then the flags -> lines."""
    from _kit.markdown import md_table
    groups = {}
    for t in order.get('tasks') or []:
        groups.setdefault(int(t.get('wave') or 0), []).append(t)
    rows = [[str(w) if w else 'cycle', '; '.join(f"{t['id']} {t['name']}".strip() for t in g), ', '.join(dict.fromkeys(x for t in g for x in t['waitsOn']))]
            for w, g in sorted(groups.items())]
    tb = md_table(['Wave', 'Tasks (parallel)', 'Waits on'], rows)
    return (tb.split('\n') if isinstance(tb, str) else list(tb)) + list(order.get('flags') or [])


# ---- files: code a task's text links (tracker attach), images its description holds (tracker images)
_CODE = {'ok': '', 'passed': set()}


def code_ok(why):
    """Validate owner's explicit 'paste it in' override token permitting raw code in a single post (logged)."""
    _CODE['ok'] = _s(why)


def assert_code(kind, text, ref='', target='tracker'):
    """Assert-KitCode: docs.<kind>.code on a tracker text (code lives in the repo or a linked file); raises on code."""
    from _kit.log import write_log
    from _kit.os_ import prose_check
    if not _s(text).strip():
        return
    ck = f'{kind}|{target}|{hash(text)}|{len(text)}'
    if ck in _CODE['passed']:
        return
    if _CODE['ok']:
        write_log('calls', 'code-override', {'kind': kind, 'target': target, 'ref': ref, 'why': _CODE['ok']})
        _CODE['ok'] = ''
        _CODE['passed'].add(ck)
        return
    with contextlib.redirect_stderr(io.StringIO()):
        cf = prose_check(kind or 'comment', text=text, target=target, code_only=True)
    if cf:
        raise RuntimeError(f"{target} text refused: {'; '.join(_s(x) for x in cf)} (an owner's explicit \"paste it in\": -CodeOk '<their words>', logged)")
    _CODE['passed'].add(ck)


def send_code_file(id, file, text=''):
    """Send-KitCodeFile: tracker attach <task> <file>: docs.codeSink attach | drive | none (Drive only per reports.share domain:<d>)."""
    import json
    from _kit.proc import python_exe, run_exe
    if not osp.isfile(file):
        raise RuntimeError(f'tracker attach: no such file {file}')
    sink, leaf, dry = _s((tracker.hook('get_step') or setting)('docs.codeSink')),osp.basename(file), bool(tracker.DRY)
    if sink == 'none':
        raise RuntimeError(f'tracker attach refused: docs.codeSink none: keep {leaf} in the repo and link it')
    if sink == 'attach' and tracker.tr_can('attach') and not dry:
        try:
            return tracker.add_attachment(id, file, text)
        except Exception as e:
            _warn(f'tracker attach: {leaf} not attached ({tracker.tr_short(str(e))}): Drive next (docs.codeSink)')
    sh = _s(setting('reports.share', ''))
    if not re.match(r'^domain:.', sh, re.I):
        raise RuntimeError(f"tracker attach: {leaf} not on Drive: reports.share is '{sh or 'anyone (default)'}'; code is shared only to the org domain: ASK set reports.share domain:<org domain>")
    r = run_exe(python_exe(), ['-X', 'utf8', osp.join(KITLIB, 'crafty', 'devtools.py'), 'evidence', f'code {id}', osp.abspath(file), '--type', 'gdocs',   # param-ok: hang bound
                               '--key', f'{id}:code'] + (['--dry-run'] if dry else []), timeout=300)
    dv = (_s(r.out) + _s(r.err)).strip()
    try:
        url = _s(_d(_d(json.loads(dv.splitlines()[-1]).get('files')).get(leaf)).get('link'))
    except (ValueError, IndexError, AttributeError):
        url = ''
    if not url:
        raise RuntimeError(f'tracker attach: {leaf} not on Drive either: {tracker.tr_short(dv)}')
    if dry:
        return f'dry run: would attach {leaf} to {id} via Drive ({url}), then comment its link; nothing uploaded'
    tracker.add_comment(id, f"{text + ' ' if text else ''}[{leaf}]({url})", 'comment-code')
    return f'attached {leaf} to {id} via Drive: {url}'


def tracker_image_file(url, file, auth=None, auth_rx='^$', follow_rx='^$'):
    """Get-TrackerImageFile: one image GET; auth only to an https host matching auth_rx; one redirect followed to follow_rx -> {code, type} / {why}."""
    import urllib.error, urllib.parse, urllib.request
    from _kit.net import net_timeout

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    def get(u, h):
        op = urllib.request.build_opener(_NoRedirect)
        try:
            w = op.open(urllib.request.Request(u, headers=h or {}), timeout=net_timeout())
        except urllib.error.HTTPError as e:
            w = e
        with open(file, 'wb') as fh:
            fh.write(w.read() or b'')
        return {'code': int(getattr(w, 'status', None) or getattr(w, 'code', None) or 0),'type': _s(w.headers.get('Content-Type')), 'to': _s(w.headers.get('Location'))}
    ux = urllib.parse.urlparse(_s(url))
    if ux.scheme not in ('http', 'https') or not ux.netloc:
        return {'why': f'a relative image path ({url}): the tracker adapter cannot resolve it; open the task in the tracker'}
    try:
        r = get(url, (auth or {}) if ux.scheme == 'https' and re.search(auth_rx, ux.netloc, re.I) else {})
        lx = urllib.parse.urlparse(urllib.parse.urljoin(url, r['to'])) if 300 <= r['code'] < 400 and r['to'] else None
        if lx and lx.scheme == 'https' and re.search(follow_rx, lx.netloc, re.I):
            r = get(lx.geturl(), {})
        return {'code': r['code'], 'type': r['type']}
    except Exception as e:
        return {'why': f'GET {ux.hostname} failed: {e}'}


def save_tracker_images(id):
    """Save-TrackerImages: tracker images <task>: inline images (+ the adapter's images verb) -> evidence/<task>/<task>-img-<n>.<ext> rows."""
    from _kit.paths import slug
    t = _d(tracker.get_task(id))
    if not t.get('name'):
        raise RuntimeError(f'tracker images: task {id} not found (UNKNOWN)')
    urls = [m.group(1) or m.group(2) for m in re.finditer(r'!\[[^\]]*\]\(((?:https?://|/)[^)\s]+)|<img[^>]+src="((?:https?://|/)[^"]+)"', _s(t.get('description')))]
    if tracker.tr_can('images'):
        try:
            urls += list(tracker.tr_a('images', {'id': id}) or [])
        except Exception as e:
            _warn(f'tracker images: {tracker.TYPE} attachment list failed ({e}); inline images only')
    d = osp.join(kit_path('evidence'), slug(id))
    os.makedirs(d, exist_ok=True)
    rows = []
    for n, u in enumerate(dict.fromkeys(x for x in urls if x), 1):
        m = re.search(r'\.(png|jpe?g|gif|webp)(?:\?|$)', u, re.I)
        f = osp.join(d, f"{slug(id)}-img-{n}{'.' + m.group(1) if m else '.png'}")
        if tracker.tr_can('image'):
            try:
                r = _d(tracker.tr_a('image', {'id': id, 'url': u, 'file': f}))
            except Exception as e:
                r = {'why': str(e)}
        else:
            r = tracker_image_file(u, f)
        hd = open(f, 'rb').read(12) if osp.isfile(f) else b''
        img = len(hd) >= 4 and (hd[:2] == b'\x89P' or hd[:2] == b'\xff\xd8' or hd[:2] == b'GI' or (len(hd) >= 12 and hd[8:10] == b'WE'))
        if not img and osp.isfile(f):
            os.remove(f)
        code = int(r.get('code') or 0)
        why = '' if img else r.get('why') or (f"the host answered a sign-in page (HTTP {r.get('code')}, {r.get('type')}): it does not accept the tracker's API token for {urllib_host(u)}; open the task in a browser logged in, or attach the image as a file"
                                               if 300 <= code < 400 or 'html' in _s(r.get('type')).lower() else f"no image (HTTP {r.get('code')}, {r.get('type')})")
        rows.append({'url': u, 'file': f if img else '', 'why': why})
    return rows


FILE_LINK = r'\[([^\]]*)\]\((https?://(?:[^)\s]*/(?:uploads|user-attachments/(?:files|assets))/|uploads\.linear\.app/|[\w.-]+\.githubusercontent\.com/)[^)\s]+)\)'   # an upload, never an MR / task / doc link


def tracker_files(id, save=False):
    """tracker files <task> [-Save]: comment attachments (the adapter's files verb; fallback: links in comment text) -> [{name, url, comment}],
    -Save: each into evidence/<task>/<task>-file-<n>-<name> (+ file / why; a sign-in page is never kept)."""
    from _kit.paths import slug
    if tracker.tr_can('files'):
        rows = [_d(r) for r in tracker.tr_a('files', {'id': id}) or []]
    else:
        rows = [{'name': m.group(1), 'url': m.group(2), 'comment': _s(c.get('id'))} for c in map(_d, tracker.get_comments(id) or [])
                for m in re.finditer(FILE_LINK, _s(c.get('text')))]
    if not save:
        return rows
    d = osp.join(kit_path('evidence'), slug(id))
    os.makedirs(d, exist_ok=True)
    for n, r in enumerate(rows, 1):
        f = osp.join(d, f"{slug(id)}-file-{n}-{re.sub(r'[^A-Za-z0-9._-]+', '-', _s(r.get('name')))[-60:] or 'x'}")
        try:
            g = _d(tracker.tr_a('image', {'id': id, 'url': r.get('url'), 'file': f})) if tracker.tr_can('image') else tracker_image_file(r.get('url'), f)
        except Exception as e:
            g = {'why': str(e)}
        page = 'html' in _s(g.get('type')).lower() and not re.search(r'\.html?$', _s(r.get('name')), re.I)
        ok = osp.isfile(f) and not g.get('why') and 200 <= int(g.get('code') or 0) < 300 and not page
        if not ok and osp.isfile(f):
            os.remove(f)
        r.update(file=f if ok else '', why='' if ok else g.get('why') or f"HTTP {g.get('code')} {g.get('type')}: open the task in a logged-in browser")
    return rows


def urllib_host(u):
    import urllib.parse
    return urllib.parse.urlparse(u).hostname or ''
