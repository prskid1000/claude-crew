"""Task items (port of crafty/lib/task_items.py): naming, the kit table, kind prefixes, task branches, tags; the _kit.tracker
hook() functions of area crafty live here (names = tracker.HOOK_DEFAULTS keys).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); a refusal raises RuntimeError.
Sections: L21-61 helpers · L64-175 kinds · L178-264 the kit table (dec-60) · L267-467 naming (owner 2026-11-24) ·
  L470-523 branches · L526-788 tags (kitbag.py naming tags) · L791-980 items · L983-1082 move · L1085-1089 scopes ·
  L1092-1113 moved
"""
import contextlib, glob, importlib, io, os, os.path as osp, re, sys

from _kit import tracker
from _kit.config import conf, setting, split_list
from _kit.fmt import text_of as _s
from _kit.jsonio import bak_name  # noqa: F401  re-exported
from _kit.jsonio import read_state, read_text, update_task_index, write_state
from _kit.locks import locked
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
BASE_KINDS = ('Feature', 'Bug', 'Chore', 'Spike')   # = kitbag_naming.TITLE_TYPES (not imported: kitbag is heavy); kindPrefixes adds more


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
    ks = [k for k in dict.fromkeys(list(BASE_KINDS) + list(kp)) if k.lower() != 'bug']
    n = _s(name).lstrip()
    return any(n.lower().startswith(kind_prefix(k).lower()) for k in ks)


def name_kind(name):
    """Extract {kind, rest} from a configured or '[Kind]' title prefix (skipping leading kit key), defaulting to Feature."""
    kp = _d(setting('tracker.kindPrefixes', None))
    n = remove_name_key(name)
    for k in dict.fromkeys(list(kp) + list(BASE_KINDS)):
        p = kind_prefix(k)
        if p and n.lower().startswith(p.lower()):
            return {'kind': k, 'rest': n[len(p):].strip()}
    m = re.match(r'^\[([^\]]+)\]\s*(.*)$', n)
    return {'kind': m.group(1), 'rest': m.group(2)} if m else {'kind': 'Feature', 'rest': n}


def group_parent(name):
    """True for a '[Category]' task: a group of features, never a feature (no delivery section, no status or text of the kit's)."""
    return name_kind(_s(name))['kind'].lower() == 'category'


def is_group(task):
    """True when the task id names a group; '', '-' or an unread task: False."""
    try:
        return bool(task) and task != '-' and group_parent(_d(tracker.get_task(task)).get('name'))
    except Exception:
        return False


def shape_parent(t):
    """The parent that shapes a task's kit table and tags: a group does not make a feature a subtask."""
    up = _s(_d(t).get('parent'))
    return '' if is_group(up) and not (_d(t).get('id') and feature_of(_s(t['id']))) else up


def feature_of(task, *hints):
    """The feature an area task under a group serves, by the kit's records only: its spec's parent, the task whose areaTasks name it,
    the parent a move left, the caller's hints (args task, order.json parent), the parent stored before; '' = unknown."""
    ix = _d(read_state(task_file(task)))

    def recorded():
        yield _d(ix.get('spec')).get('parent')
        for f in sorted(glob.glob(osp.join(glob.escape(kit_path('tasks')), '*.json'))):
            am = _d(read_state(f)).get('areaTasks') if f'"{task}"' in (read_text(f) or '') else None
            if isinstance(am, dict) and task in am.values():
                yield osp.splitext(osp.basename(f))[0]
        yield from (_d(m).get('from') for m in reversed(ix.get('moves') or []))
        yield from hints
        yield ix.get('parent')
    for c in recorded():
        c = _s(c)
        if c not in ('', '-', task):
            name = _s(_d(tracker.get_task(c)).get('name'))
            if name and not group_parent(name):
                return c
    return ''


def bug_name(name):
    """a typed [Bug] / [Kind] prefix swapped for tracker.kindPrefixes.bug."""
    bp = kind_prefix('bug')
    ky = (name_key(name) + ' ').lstrip()
    n = remove_name_key(name).strip()
    if n.lower().startswith(bp.lower()):
        return ky + n
    nk = name_kind(n)
    known = [x.lower() for x in list(BASE_KINDS) + list(_d(setting('tracker.kindPrefixes', None)))]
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
    up = shape_parent(t)
    if up and up != '-':
        sm.update(product='-', parent=up, children='-')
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
    """one batch for a page's rows [kind, name, topic, role] -> memo (no python: the name as given)."""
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
        while not aid or (aid in live and int(x.get(k) or 0) < 999):   # a named id a live agent holds falls back to <role>-<n>
            x[k] = 1 + int(x.get(k) or 0)
            aid = f'{role}-{x[k]}'
        if legacy:
            if not isinstance(x.get('aliases'), dict):
                x['aliases'] = {}
            x['aliases'].setdefault(legacy, aid)
        write_state(f, x)
    return aid


def resolve_agent_alias(aid):
    """the agent id an old alias names (naming state aliases), else aid."""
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
    """dec-12 <-> dec-0012, whichever <id>[.json|.md] exists in dir; none: id as given."""
    def has(c):
        return any(osp.exists(osp.join(dir, x)) for x in (c, c + '.json', c + '.md'))
    m = re.match(r'^(?P<k>[a-z]+(?:-[a-z]+)*)-0*(?P<n>\d+)$', _s(id), re.I) if id and dir else None
    if not m or has(id):
        return id
    n = str(int(m.group('n')))
    return next((a for a in (f"{m.group('k')}-{n}", f"{m.group('k')}-{n.zfill(4)}") if a != id and has(a)), id)


def rename_name(id, name):
    """the new name plain; a typed or old-title key moves to the kit table first."""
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
    """the plain <outcome> (kitbag.py naming make title); a re-format keeps kind and key."""
    if not key:
        return name
    bare = remove_name_key(name).strip()
    nk = name_kind(bare)
    if nk['rest'] != bare:
        ty = _title(_s(nk['kind']).lower())
        ty = ty if ty in BASE_KINDS else 'Feature'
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


def save_keyed_task(file, key, id, text=''):
    """record key -> task id with the task's live name and the text the kit wrote ('' = as recorded)."""
    if tracker.DRY:
        return
    text = text or _d(read_state(file)).get('text')
    write_state(file, {'key': key, 'id': id, 'name': _s(_d(tracker.get_task(id)).get('name')), **({'text': text} if text else {})})


def update_keyed_task(file, old, live, name, key):
    """renamed while it holds the recorded name; an older record only learns the live name."""
    old = _d(old)
    if old.get('name') and live == _s(old['name']):
        tracker.set_name(old.get('id'), name)
    if not old.get('name') or live == _s(old['name']):
        save_keyed_task(file, key, old.get('id'))


def resolve_task_name(name, parent='', area='', no_allocate=False):
    """naming off -> the name as given; else keyed (name_meta() / name_tags() then hold its rows)."""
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
    """{tags, add, remove} onto the task: the labels verb, else its description line; the task index keeps the set."""
    if not (len(j.get('add') or []) + len(j.get('remove') or [])):
        return
    if tracker.tr_can('labels'):
        tracker.tr_a('labels', {'id': task, 'add': list(j.get('add') or []), 'remove': list(j.get('remove') or [])})
    elif t and not group_parent(t.get('name')):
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
    if not st.get('name') or group_parent(st['name']):
        return None
    sd = _s(st.get('description')).replace('\r\n', '\n').rstrip()
    if sk:
        sn = set_task_meta(sd, shape_meta(st, sk))
        if sd != sn and task_meta(sd):
            tracker.set_description(task, sn, resolved=True)
    level = 'sub' if shape_parent(st) else 'parent' if st.get('subtasks') else 'solo'
    return set_task_tags(task, ([f'key={sk}'] if sk else []) + [f'level={level}'], soft=True)


def new_task_tags(task, parent=''):
    """Apply initial kind + area/product tags when creating a subtask or parent task."""
    if task and _S['name_tags']:
        set_task_tags(task, _S['name_tags'] + [f"level={'sub' if parent else 'solo'}"], soft=True)
        if parent and not is_group(parent):
            set_task_tags(parent, ['level=parent'], soft=True)


def tag_verb(verb, id, rest, opt=None):
    """Execute `tracker tags ... | tags prune | retag ...` subcommands and return output lines."""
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
    try:
        return _retag(id, out_f, dry)
    finally:
        tracker.DRY = dry


def _retag(id, out_f, dry):
    """`tracker retag` body: plan every keyed task under the parents, then apply unless dry (tag_verb restores tracker.DRY)."""
    import json
    from _kit.jsonio import write_atomic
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

    def text_after(r, tk):
        nd = set_task_meta(_s(tk.get('description')).replace('\r\n', '\n').rstrip(), shape_meta(tk, _s(r.get('key'))))
        if r['title'] != _s(tk.get('name')) and '<!-- kit:was -->' not in nd:
            nd = tracker.set_desc_section(nd, 'was', f"**Old title:** {tk.get('name')}", '')
        return nd
    nds = {r['id']: text_after(r, seen[r['id']]) for r in ok}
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
        return lines + [f"DRY RUN: {len(rows)} keyed task(s){f', {n_done} done by an earlier apply (skipped)' if n_done else ''}, nothing changed; table: {out_f}; texts before / after: {re.sub(r'\.md$', '-texts.md', out_f)}"]
    for r in ok:
        if done.get(r['id']) == sig(r):
            lines.append(f"DONE {r['id']}: an earlier apply")
            continue
        try:
            tracker.clear_memo(r['id'])
            tk = _d(tracker.get_task(r['id']))   # as it is now: a person's edit since the plan stays
            if not tk.get('name'):
                raise RuntimeError('not readable')
            if _s(tk.get('name')) != _s(seen[r['id']].get('name')):
                raise RuntimeError('renamed since the plan')   # the rerun plans its new name
            nd, od = text_after(r, tk), _s(tk.get('description')).replace('\r\n', '\n').rstrip()
            if nd != od:
                tracker.set_description(r['id'], nd, resolved=True)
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
    if not unused:
        print('usage: tracker tags prune -Unused [-Name <tag,tag>] [-List <id>] [-DryRun] [-Json] (deletes only tags no task carries)')
        sys.exit(2)
    if not tracker.tr_can('tagPrune'):
        print(f'UNSUPPORTED tracker ({tracker.TYPE}) tags prune: no tag catalogue verb; delete the unused tags in the tool\'s label settings by hand (parity.json fallback tagPrune)')
        sys.exit(1)
    ls = [list_] if list_ else tracked_scopes()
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
        from bossy.lib.outcomes import planned_areas   # bossy may be absent: ImportError -> no planned areas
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
    """the spec's coded items as [{id, desc, text, done}], with holds when task is set."""
    its = [{'id': _s(i.get('code')), 'desc': _s(i.get('desc')), 'text': tracker.item_text(_s(i.get('code')), _s(i.get('desc')), list(i.get('mrs') or [])),
            'done': bool(i.get('done'))} for i in (_d(spec).get('items') or []) if _d(i).get('code')]
    return set_item_holds(its, item_holds(task, its)) if task and its else its


def update_parent_items(parent, pt=None, code_of=None):
    """spec items + one line per subtask, ticked once closed and not held -> 'parent items ...' or None."""
    from _kit.markdown import letters
    code_of = code_of or {}
    if not pt:
        tracker.clear_memo(parent)
        pt = tracker.get_task(parent)
    pt = _d(pt)
    subs = [s for s in pt.get('subtasks') or [] if _d(s).get('id')]
    if not subs or group_parent(pt.get('name')):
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
    if not tracker.DRY:
        update_task_index(parent, lambda x: x.update(parentItemsSig=sig, itemsFrom='subtasks'))
    return f"parent items {parent}: {len([i for i in items if i.get('done')])}/{len(items)} done"


def update_parent_meta(parent, pt=None):
    """a keyed parent's Children count and shape follow its subtasks."""
    if not pt:
        tracker.clear_memo(parent)
        pt = tracker.get_task(parent)
    pt = _d(pt)
    pm = task_meta(_s(pt.get('description')))
    if group_parent(pt.get('name')) or not pm.get('key') or _s(pm.get('children')) == str(len([s for s in pt.get('subtasks') or [] if _d(s).get('id')])):
        return
    tracker.clear_memo(parent)
    fp = _d(tracker.get_task(parent))
    tracker.set_description(parent, set_task_meta(_s(fp.get('description')), shape_meta(fp, pm['key'])))


def merge_task_spec(old, new):
    """items / subtasks by code, decisions by id, docs by doc key; any other field replaces; an entry without its key is kept."""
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
    """the adapter's move, then the task state and both parents' Items and tags."""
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
    from crafty.lib.tracker_verb import publish_task_spec, task_text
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
    was = px.get('specText') or task_text(sp)   # the text now live, before the new items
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
    def join(s):   # onto the spec as it is at the write: an update that ran meanwhile stays
        left, new_items = dict(lk), []
        for i in [i for i in s.get('items') or [] if i]:
            if _s(i.get('code')) in sub_codes:
                continue
            if _s(i.get('code')) in left:
                i['mrs'] = list(dict.fromkeys(x for x in list(i.get('mrs') or []) + [left.pop(_s(i['code']))['url']] if x))
            new_items.append(i)
        s['items'] = new_items + [{'code': p['code'], 'desc': p['name'], 'mrs': [p['url']]} for p in left.values()]
        s['subtasks'] = [t for t in s.get('subtasks') or [] if t and _s(t.get('id')) not in sub_ids] + [{'code': p['code'], 'desc': p['name'], 'id': p['id']} for p in subs]
        return s
    update_task_index(parent, lambda x: x.update(spec=join(x['spec'] if isinstance(x.get('spec'), dict) else sp), parentItemsSig='', specText=was))
    try:
        pub = {} if group_parent(pt.get('name')) else _d(publish_task_spec({}, task=parent))
    except Exception as e:
        pub = {'parent': f'the moves stand; {parent} text not re-rendered: {e} -> tracker update {parent} -Spec <shorter items / subtasks desc>'}
    n = {h: len([p for p in plan if p['how'] == h]) for h in ('subtask', 'already', 'link')}
    bad = len([p for p in plan if p['how'] in ('missing', 'failed')])
    head = f"grouped under {parent} ({tracker.url(parent)}): {n['subtask']} moved, {n['already']} already, {n['link']} linked{f', {bad} not grouped' if bad else ''}"
    return [head] + lines + mv + ([_s(pub['parent'])] if pub.get('parent') else [])


# ---- scopes: the tracked lists (status roles: task_status.py)
def tracked_scopes():
    """The configured containers: tracker.list, then every trackerLists entry."""
    from _kit.config import value
    return list(dict.fromkeys(_s(x) for x in [setting('tracker.list', '')] + list(value('trackerLists', []) or []) if _s(x).strip()))


# ---- moved: names now in task_status.py and task_files.py, loaded on first use (no import cycle)
_MOVED = {
    'crafty.lib.task_status': ('STATUS_EDGES', 'STATUS_RANK', 'STATUS_ROLES', 'cached_scope_roles', 'complete_status_write', 'failed_live', 'in_test_write', 'label_live',
                               'missing_roles', 'open_subtasks', 'parent_hold', 'parent_status_target', 'promoted_live_check', 'role_names', 'scope_roles',
                               'scope_status', 'scope_watch', 'scopes_check', 'send_queued_status',
                               'show_scope_roles', 'status_edge', 'status_word', 'status_write', 'status_writer',
                               'sync_tracker_parent', 'task_merged_mrs', 'to_scope_roles', 'tracker_key',
                               'tracker_status_key', 'unmapped_status'),
    'crafty.lib.task_files': ('FILE_LINK', 'assert_code', 'code_ok', 'format_task_order', 'held_line', 'legacy_fill',
                              'resolve_legacy_gap',
                              'resolve_tracker_id', 'save_tracker_images', 'save_tracker_key', 'send_code_file',
                              'set_task_order', 'task_order', 'task_text_gaps', 'task_waits_on', 'track_line_stale',
                              'tracker_files', 'tracker_image_file', 'urllib_host'),
}


def __getattr__(name):
    """old `task_items.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
