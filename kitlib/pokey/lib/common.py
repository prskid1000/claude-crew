"""pokey shared helpers: _kit / crafty adapter functions pokey calls (Get-KitMember, Get-FreeGB, Get-KitKeepFreeGB, Get-KitBirdName,
Get-KitTestMark, Update-KitLease, the secret store, $KitCmd). Each calls the _kit name once core fills it, else a local stand-in
(crafty/lib/kitx.py pattern); area refs drops the stand-ins. Usage: import from pokey.lib modules (no CLI). Exit codes: none (library).
Sections: L10 values · L38 machine · L83 leases · L101 secrets · L129 kit commands · L137 crafty hooks"""
import contextlib, importlib, os, os.path as osp, platform, re, sys

from _kit import paths


# ---- values: former-shell member access and number text on plain JSON data
def mem(o, name, default=None):
    """Get-KitMember: o.<name> on a dict (case-insensitive like a PSObject), else default."""
    if not isinstance(o, dict) or name is None:
        return default
    if name in o:
        return o[name]
    low = str(name).lower()
    return next((v for k, v in o.items() if str(k).lower() == low), default)


def num(v):
    """A double as the former shell prints it: 12.0 -> '12', 12.5 -> '12.5'."""
    if isinstance(v, bool) or v is None:
        return str(v)
    f = float(v)
    return str(int(f)) if f == int(f) else repr(round(f, 10)).rstrip('0').rstrip('.')


def core(mod, name):
    """The _kit function, or None while it is a stub (_todo) or missing."""
    with contextlib.suppress(Exception):
        fn = getattr(importlib.import_module(f'_kit.{mod}'), name)
        if '_todo' not in (fn.__code__.co_names or ()):
            return fn
    return None


# ---- machine: memory, gate floor, test traffic mark, lane birds
def free_gb():
    """Get-FreeGB: Windows free physical memory, else available, GB rounded to 0.1."""
    fn = core('gate', 'free_gb')
    if fn:
        return fn()
    import psutil
    return round(psutil.virtual_memory().available / 2 ** 30, 1)


def keep_free_gb():
    """Get-KitKeepFreeGB: CLAUDE_GATE_KEEP_FREE_GB, else gate.keepFreeGB, else max(6, 15% of RAM)."""
    if os.environ.get('CLAUDE_GATE_KEEP_FREE_GB'):
        return float(os.environ['CLAUDE_GATE_KEEP_FREE_GB'])
    from _kit.config import setting
    import psutil
    return float(setting('gate.keepFreeGB', max(6, round(psutil.virtual_memory().total / 2 ** 30 * 0.15))))


BIRDS = ['Falcon', 'Kestrel', 'Osprey', 'Heron', 'Merlin', 'Harrier', 'Kite', 'Swift', 'Raven', 'Wren', 'Egret', 'Ibis', 'Lark', 'Owl',
         'Petrel', 'Robin', 'Shrike', 'Tern', 'Finch', 'Plover']   # lib/wt_pool.py $KitBirds


def bird_name(n):
    """Get-KitBirdName: lane n's bird (pool.names), else 'Bird<n>'."""
    from _kit.config import setting
    b = list(setting('pool.names', BIRDS) or BIRDS)
    return str(b[n - 1]) if 1 <= n <= len(b) else f'Bird{n}'


def test_mark():
    """Get-KitTestMark: {id, headers, ua} every test call sends (testTraffic.*), None when testTraffic.mark is false."""
    fn = core('os_', 'test_mark')
    if fn:
        return fn()
    from _kit.config import setting
    if setting('testTraffic.mark', True) is False:
        return None
    ident = '/'.join(x for x in (os.environ.get('KIT_RUN'), os.environ.get('CLAUDE_AGENT') or os.environ.get('KIT_AGENT')) if x) or 'main'
    ident = re.sub(r'[^\w./-]', '-', ident)
    hn = str(setting('testTraffic.header', 'X-Kit-Test'))
    hn = hn if re.fullmatch(r'[A-Za-z0-9-]+', hn) else 'X-Kit-Test'
    return {'id': ident, 'headers': {hn: ident}, 'ua': f"Mozilla/5.0 Python/{platform.python_version()} {setting('testTraffic.userAgent', 'kit-test')} ({ident})"}


# ---- leases: Update-KitLease on a seat / claim record
def update_lease(lease):
    """Update-KitLease: True while the holder lives (seen refreshed once a minute), else False (seen = first time dead)."""
    fn = core('leases', 'update_lease')
    if fn:
        return bool(fn(lease))
    from _kit import clock, leases
    alive = leases.holder_alive(lease)
    if alive is not False:
        seen = clock.parse(lease.get('seen'), naive=True)
        if not seen or (clock.now(naive=True) - seen).total_seconds() >= 60:
            lease['seen'] = paths.kit_stamp()
        return True
    if not lease.get('seen'):
        lease['seen'] = paths.kit_stamp()
    return False


# ---- secrets: _kit/vendors/secret_store.py (core vendors secret_store once ported)
def _store_mod():
    with contextlib.suppress(ImportError):
        return importlib.import_module('_kit.vendors.secret_store')
    return None


def secret_store():
    """Get-KitSecretStore: secrets.store, lower case ('file' = the logins file itself)."""
    from _kit.config import setting
    return str(setting('secrets.store', 'file')).lower()


def secret_op(verb, name, value=None):
    """Get-KitSecret / Set-KitSecret / Remove-KitSecret through the core secret_store vendor."""
    m = _store_mod()
    fn = m and getattr(m, {'set': 'set_', 'delete': 'remove'}.get(verb, verb), None)
    if not fn:
        raise NotImplementedError(f'area core: _kit.vendors.secret_store.{verb} (store {secret_store()})')
    return fn(name) if value is None else fn(name, value)


def resolve_secret_ref(v):
    """Resolve-KitSecretRef: 'secret:<name>' -> the stored value, anything else as is."""
    m = re.match(r'^secret:(.+)$', str(v)) if isinstance(v, str) else None
    return secret_op('get', m.group(1)) if m else v


# ---- kit commands: $KitCmd.<skill> (the .py entry)
def kit_cmd(skill, *args, timeout=900):
    """_kit.proc.kit_cmd -> (code, [lines of stdout + stderr]): the shape pokey's callers read."""
    from _kit import proc
    r = proc.kit_cmd(skill, *args, timeout=timeout)
    return r.code, [x for x in (r.out + '\n' + r.err).splitlines() if x != '']


# ---- crafty hooks: task-items / process-gates steps pokey calls (_kit.tracker.hook: the crafty port's function, else a stand-in here)
def _hook(name):
    from _kit import tracker
    return tracker.hook(name)


def kind_prefix(kind):
    """Get-KitKindPrefix: tracker.kindPrefixes.<kind>, bug: tracker.bugPrefix, else '[Kind]'."""
    if f := _hook('kind_prefix'):
        return f(kind)
    from _kit.config import setting
    kp = setting('tracker.kindPrefixes', None) or {}
    p = mem(kp, kind) if isinstance(kp, dict) else None
    if p:
        return str(p)
    if str(kind).lower() == 'bug':
        return str(setting('tracker.bugPrefix', '[Bug]'))
    return f'[{str(kind).lower().title()}]' if kind else ''


def remove_name_key(name):
    """Remove-KitNameKey: a task name without its leading '<KEY> ' naming key."""
    if f := _hook('remove_name_key'):
        return f(name)
    return re.sub(r'^[A-Z]{2,6}-[A-Z]{2,6}-\d{2,}(?:\.\d+)?\s+', '', str(name or '').lstrip())


def process_docs():
    """Get-KitProcessDocs: process.docs (an empty list = none), else vocab.json docs -> [{key, label, mrLabel, linkRx, headerRx, required}]."""
    if f := _hook('process_docs'):
        return f()
    from _kit.config import effective, vocab
    pr = (effective() or {}).get('process') or {}
    d = pr['docs'] if isinstance(pr, dict) and 'docs' in pr else (vocab() or {}).get('docs')
    return [{'key': str(x['key']), 'label': str(x['label']), 'mrLabel': str(x.get('mrLabel') or x['label']), 'linkRx': str(x.get('linkRx') or re.escape(str(x['label']))),
             'headerRx': str(x.get('headerRx') or ''), 'required': x.get('required') is not False}
            for x in (d or []) if isinstance(x, dict) and x.get('key') and x.get('label')]


def task_doc_link(task):
    """Test-KitTaskDocLink: every required doc linked in the task description: True / False / None (unread = unknown)."""
    if f := _hook('task_doc_link'):
        return f(task)
    from _kit import tracker
    try:
        tt = tracker.get_task(task)
    except Exception:
        return None
    if not tt or not tt.get('name'):
        return None
    d = str(tt.get('description') or '')
    return not [x for x in process_docs() if x['required'] and not re.search(rf"(?im)^\W{{0,3}}{re.escape(x['label'])}\W{{0,3}}:[ \t*_]*[^\s*_]", d)]


def add_qa_parent(parent):
    """Add-KitQaParent: the QA parents index (cache/qa-parents.json, qa.parentsKeepDays) gets the parent at now."""
    if f := _hook('add_qa_parent'):
        return f(parent)
    if not parent:
        return
    import datetime as dt, json
    from _kit.jsonio import locked, read_json, write_atomic
    from _kit.clock import parse as parse_time   # aware: compared with an aware now (a naive one raised TypeError)
    from _kit.params import param
    qf = osp.join(paths.kit_path('cache', create=True), 'qa-parents.json')
    with locked(qf):
        q = read_json(qf, {}) or {}
        o = q.get(parent) or {}
        at = parse_time(o.get('at'))
        now = dt.datetime.now(dt.timezone.utc)
        if not o or not at or at < now:
            q[parent] = {'at': paths.kit_stamp(), 'seen': o.get('seen')}
        keep = float(param('qa.parentsKeepDays') or 30)
        for k in list(q):
            t = parse_time((q[k] or {}).get('at'))
            if t and (now - t).total_seconds() / 86400 > keep:
                del q[k]
        write_atomic(qf, json.dumps(q, separators=(',', ':')))


def new_kit_name(kind, topic='', dir_='', cap=12):
    """New-KitName: kitbag.py naming next name <kind> <topic> -> '<kind>-<words>'."""
    if f := _hook('new_name'):
        return f(kind, topic, dir_, cap)
    from _kit.proc import python_exe, run_exe
    r = run_exe(python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'kitbag.py'), 'naming', 'next', 'name', kind, topic, '--cap', str(cap)]
                + (['--dir', dir_] if dir_ else []), timeout=60)
    lines = [x for x in (r.out or '').splitlines() if x.strip()]
    nid = lines[-1].strip() if lines else ''
    if r.code or not re.match(rf'^{re.escape(kind)}(?:-[a-z0-9]+)*$', nid):
        raise RuntimeError(f"kitbag.py naming next name {kind} gave '{nid or (r.err or '').strip()}'")
    return nid


def task_key(task_id):
    """Get-KitTaskKey: the kit key of a task (its kit:meta Code row, else the name's leading key), '' for none."""
    if f := _hook('task_key'):
        return f(task_id)
    if not task_id or task_id == '-':
        return ''
    from _kit import tracker
    try:
        t = tracker.get_task(task_id) or {}
    except Exception:
        return ''
    m = re.search(r'(?s)<!-- kit:meta -->.*?\|\s*Code\s*\|\s*([^|\s]+)\s*\|', str(t.get('description') or ''))
    if m:
        return m.group(1)
    m = re.match(r'^([A-Z]{2,6}-[A-Z]{2,6}-\d{2,}(?:\.\d+)?)\s', str(t.get('name') or '').lstrip())
    return m.group(1) if m else ''


def task_waits_on(tid, tk=None):
    """Get-KitTaskWaitsOn: the task ids it waits on (task index order.waitsOn + the description's kit:order block)."""
    if f := _hook('task_waits_on'):
        return f(tid, tk)
    from _kit.jsonio import read_state
    from _kit import tracker
    tk = tk if tk is not None else tracker.get_task(tid)
    ix = ((read_state(paths.task_file(tid)) or {}).get('order') or {})
    sec = re.search(r'(?s)<!-- kit:order -->\n(.*?)\n<!-- /kit:order -->', str((tk or {}).get('description') or '').replace('\r\n', '\n'))
    w = list(ix.get('waitsOn') or [])
    if sec and (m := re.search(r'(?m)^\*\*Waits on:\*\* (.+)$', sec.group(1))):
        w += re.split(r',\s*', m.group(1))
    return list(dict.fromkeys(str(x).strip() for x in w if str(x).strip()))


def say(*lines):
    """Write lines to stdout (a verb's output stream)."""
    for x in lines:
        if x is not None:
            print(x)
    sys.stdout.flush()
